"""TouchDeck logic: follow the focused window, show its layout on the Touch Bar through t1mux, run button actions.
Nothing here knows about D-Bus or the main loop; the caller supplies them, so it can be tested directly:

  connect()         returns a connected TouchbarClient (or raises OSError)
  spawn(argv)       runs a command without waiting for it
  schedule(s, fn)   calls fn once, s seconds from now (and returns at once)
  start(argv)       runs an "app" button's program and returns a handle with poll() and terminate()
  resolve_icon(spec, style)   optional: the PNG file for a widget's icon (see touchdeck_icons.py)
"""
import time

import touchdeck_core as core
import touchdeck_theme as themes

DEBOUNCE = 0.15          # seconds to let rapid focus changes settle before touching the Touch Bar
SLIDER_EVERY = 0.12      # seconds between commands while a slider is being dragged
RETRY = 3.0              # seconds before trying to reach t1mux again
TICK = 1.0               # seconds between redraws of a row that shows live numbers
HANDS_OFF = 1.5          # seconds after a slider moves before its value is read back from the source


class Deck:
    def __init__(self, layouts_dir, connect, spawn, schedule, log=print, resolve_icon=None, sources=None,
                 clock=time.monotonic, start=None):
        self.dir, self.connect, self.spawn, self.schedule, self.log = layouts_dir, connect, spawn, schedule, log
        self.resolve_icon, self.sources, self.clock = resolve_icon, sources, clock
        self.ticking = False
        self.theme, self.shown_theme = dict(themes.DEFAULT), None
        self.last_slide = -1e9
        self.layouts, self.errors = [], []
        self.client = None
        self.held = False            # we hold the Touch Bar (acquired and not yet released or dismissed)
        self.window = ("", "", "")   # focused window: class, name, title
        self.started = False         # the first focus report is always acted on
        self.dismissed = None        # file of the layout the user hid with BACK
        self.layout = None
        self.trail = []              # folders opened, outermost first
        self.actions = {}
        self.shown = None            # the widgets last sent to the Touch Bar
        self.due = False             # a refresh is already scheduled
        self.start = start
        self.apps = []               # (argv, handle) of the apps we opened for the current window, and only those
        self.app_window = None       # class and name of the window they were opened in
        self.sliders = {}            # id -> latest value waiting to be sent
        self.slider_due = False
        self.reload()

    # ------------------------------------------------------------ layouts
    def reload(self):
        try:
            self.theme = themes.load(themes.theme_path(self.dir))
        except (OSError, ValueError) as e:
            self.log("theme ignored: %s" % e)
            self.theme = dict(themes.DEFAULT)
        self.layouts, self.errors = core.load_dir(self.dir)
        for e in self.errors:
            self.log("layout skipped: " + e)
        self.log("%d layout(s) loaded" % len(self.layouts))
        self.layout = None            # forces a fresh look at the focused window
        self.request_refresh()

    # ------------------------------------------------------------ focus
    def focus(self, window_class, window_name="", caption=""):
        new = (window_class, window_name, caption)
        if new == self.window and self.started:
            return
        self.started = True
        self.window = new
        self.request_refresh()

    def request_refresh(self):
        if not self.due:
            self.due = True
            self.schedule(DEBOUNCE, self.refresh)

    def refresh(self):
        self.due = False
        cls, name, caption = self.window
        if self.apps and self.app_window != (cls, name):
            self.close_apps()                     # another window: a new title alone is not
        found = core.find(self.layouts, cls, name, caption)
        if self.dismissed is not None:
            if found is not None and found.path == self.dismissed:
                found = None                      # hidden with BACK: stays hidden until focus goes somewhere else
            else:
                self.dismissed = None
        if found is not self.layout:
            self.layout, self.trail = found, []
        if found is None:
            self.release()
        elif self.ensure_client():
            self.draw()

    # ------------------------------------------------------------ Touch Bar
    def ensure_client(self):
        if self.client:
            return True
        try:
            self.client = self.connect()
        except OSError as e:
            self.log("t1mux not reachable (%s); retrying" % e)
            self.due = True
            self.schedule(RETRY, self.refresh)
            return False
        return True

    def draw(self, force=False):
        widgets, self.actions = core.build(self.layout.widgets, self.trail, self.resolve_icon,
                                           self.sources.read if self.sources else None,
                                           lambda text: themes.text_image(self.theme, text))
        look = themes.protocol(self.theme)
        self.start_ticking()
        if self.held and not force and widgets == self.shown and look == self.shown_theme:
            return                                    # nothing changed (for example only the window title)
        try:
            if self.held:
                self.client.update(widgets, look)
            else:
                self.client.acquire("TouchDeck: " + self.layout.name, widgets, look)
                self.held = True
            self.shown = widgets
            self.shown_theme = look
        except OSError:
            self.drop_client()

    def start_ticking(self):
        if self.sources and self.layout and not self.ticking and core.is_live(self.layout.widgets, self.trail):
            self.ticking = True
            self.schedule(TICK, self.tick)

    def tick(self):
        self.ticking = False
        if not (self.held and self.client and self.layout):
            return
        if self.clock() - self.last_slide < HANDS_OFF:
            self.start_ticking()                      # someone is dragging a slider; do not fight their hand
            return
        self.draw()

    def release(self):
        if self.held and self.client:
            try:
                self.client.release()
            except OSError:
                self.drop_client()
        self.held = False

    def drop_client(self):
        if self.client:
            try:
                self.client.close()
            except OSError:
                pass
        self.client, self.held = None, False
        self.request_refresh()

    def pump(self):
        """Read every waiting event from t1mux. Call when the client's socket is readable."""
        while self.client:
            try:
                ev = self.client.next_event(timeout=0)
            except (EOFError, OSError):
                self.log("t1mux went away")
                self.drop_client()
                return
            if ev is None:
                return
            self.on_event(ev)

    def on_event(self, ev):
        kind, ident = ev.get("event"), ev.get("id")
        if kind == "dismissed":
            self.held = False
            if self.layout:
                self.dismissed = self.layout.path
        elif kind == "resumed" and self.layout:
            self.draw(force=True)
        elif kind == "press":
            self.press(ident)
        elif kind == "slider":
            self.slide(ident, ev.get("value"))
        elif kind == "error":
            self.log("t1mux: %s" % ev.get("msg"))

    # ------------------------------------------------------------ actions
    def press(self, ident):
        act = self.actions.get(ident)
        if not act:
            return
        if act[0] == "app":
            self.open_app(act[1])
        elif act[0] == "run":
            self.run(act[1])
        elif act[0] == "folder":
            self.trail.append(act[1])
            self.draw()
        elif act[0] == "up" and self.trail:
            self.trail.pop()
            self.draw()

    def slide(self, ident, value):
        act = self.actions.get(ident)
        if not act or act[0] not in ("slider", "source") or not isinstance(value, int):
            return
        self.sliders[ident] = value
        self.last_slide = self.clock()
        if not self.slider_due:
            self.slider_due = True
            self.schedule(SLIDER_EVERY, self.send_sliders)

    def send_sliders(self):
        self.slider_due = False
        pending, self.sliders = self.sliders, {}
        for ident, value in pending.items():
            act = self.actions.get(ident)
            if act and act[0] == "slider":
                self.run([a.replace("{value}", str(value)) for a in act[1]])
            elif act and act[0] == "source" and self.sources:
                self.sources.write(act[1], value)

    # ------------------------------------------------------------ apps
    def open_app(self, argv):
        self.apps = [(a, h) for a, h in self.apps if h.poll() is None]
        if not self.start or any(a == argv for a, _h in self.apps):
            return                                # already open
        try:
            self.apps.append((argv, self.start(argv)))
            self.app_window = self.window[:2]
        except OSError as e:
            self.log("could not run %s: %s" % (argv[0], e))

    def close_apps(self):
        for _argv, handle in self.apps:
            if handle.poll() is None:
                handle.terminate()
        self.apps = []

    def run(self, argv):
        try:
            self.spawn(argv)
        except OSError as e:
            self.log("could not run %s: %s" % (argv[0], e))
