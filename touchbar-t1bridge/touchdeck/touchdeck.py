#!/usr/bin/env python3
"""TouchDeck: show a custom Touch Bar layout for the window you are using.

It follows window focus (on KDE Plasma, through a small KWin script it loads itself). When the focused app has a layout in
~/.config/touchdeck/layouts/, TouchDeck takes the Touch Bar through t1mux and shows it. For any other app it lets go, so
the normal Touch Bar controls come back. Tap BACK (far left) to hide the layout for the window you are in; it returns
the next time you switch to the app.

Needs t1mux running as the selected renderer (t1mux.sh on), python3-dbus and python3-gobject.
Layout file format: see touchdeck_core.py.   Check what it sees:  busctl --user call org.touchdeck.Daemon \
  /org/touchdeck/Daemon org.touchdeck.Daemon Status
"""
import os
import signal
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.realpath(__file__))
for _p in (HERE, os.path.join(HERE, "..", "t1mux")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import dbus                                   # noqa: E402
import dbus.mainloop.glib                     # noqa: E402
import dbus.service                           # noqa: E402
from gi.repository import GLib                # noqa: E402

import touchdeck_core as core                 # noqa: E402
import touchdeck_icons                        # noqa: E402
import touchdeck_theme                        # noqa: E402
from touchdeck_sources import Sources         # noqa: E402
from t1mux_client import TouchbarClient       # noqa: E402
from touchdeck_deck import Deck               # noqa: E402

BUS_NAME, OBJ_PATH, IFACE = "org.touchdeck.Daemon", "/org/touchdeck/Daemon", "org.touchdeck.Daemon"
SCRIPT = os.path.join(HERE, "touchdeck-focus.js")
SCRIPT_NAME = "touchdeck"


def log(msg):
    print("touchdeck: " + msg, flush=True)


def spawn(argv):
    subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True)


def start(argv):
    """An "app" button's program. We keep the handle so that we can close it, and only it."""
    return subprocess.Popen(argv, stdin=subprocess.DEVNULL, start_new_session=True,
                            preexec_fn=lambda: signal.signal(signal.SIGCHLD, signal.SIG_DFL))


def schedule(seconds, fn):
    GLib.timeout_add(int(seconds * 1000), lambda: (fn(), False)[1])


class Service(dbus.service.Object):
    def __init__(self, bus, deck):
        dbus.service.Object.__init__(self, bus, OBJ_PATH)
        self.deck = deck

    @dbus.service.method(IFACE, in_signature="sss")
    def Focus(self, window_class, window_name, caption):
        self.deck.focus(str(window_class), str(window_name), str(caption))

    @dbus.service.method(IFACE, in_signature="sd")
    def Push(self, name, value):
        """Give a widget whose source is {"push": name} its number (see touchdeck-set)."""
        self.deck.sources.push(str(name), float(value))

    @dbus.service.method(IFACE)
    def Reload(self):
        self.deck.reload()

    @dbus.service.method(IFACE, out_signature="s")
    def Status(self):
        d = self.deck
        cls, name, caption = d.window
        return "window: %s / %s / %s\nlayout: %s\nholding the Touch Bar: %s\nlayouts loaded: %d\nproblems: %s" % (
            cls, name, caption, d.layout.name if d.layout else "none", d.held, len(d.layouts),
            "; ".join(d.errors) or "none")


class FocusScript:
    """Loads the KWin script that reports the active window. Plasma only; elsewhere TouchDeck simply has no focus feed."""

    def __init__(self, bus):
        self.bus, self.loaded = bus, False

    def load(self):
        try:
            scripting = dbus.Interface(self.bus.get_object("org.kde.KWin", "/Scripting"), "org.kde.kwin.Scripting")
            if scripting.isScriptLoaded(SCRIPT_NAME):
                scripting.unloadScript(SCRIPT_NAME)
            ident = int(scripting.loadScript(SCRIPT, SCRIPT_NAME, signature="ss"))
            for path in ("/Scripting/Script%d" % ident, "/%d" % ident):
                try:
                    dbus.Interface(self.bus.get_object("org.kde.KWin", path), "org.kde.kwin.Script").run()
                    self.loaded = True
                    log("following window focus through KWin")
                    return True
                except dbus.DBusException:
                    continue
            log("KWin loaded the focus script but would not run it")
        except dbus.DBusException as e:
            log("no KWin focus feed yet (%s)" % e.get_dbus_message())
        return False

    def unload(self):
        if self.loaded:
            try:
                dbus.Interface(self.bus.get_object("org.kde.KWin", "/Scripting"), "org.kde.kwin.Scripting").unloadScript(SCRIPT_NAME)
            except dbus.DBusException:
                pass


def main():
    dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
    signal.signal(signal.SIGCHLD, signal.SIG_IGN)            # commands we start are not waited for
    bus = dbus.SessionBus()
    if bus.name_has_owner(BUS_NAME):
        sys.exit("touchdeck is already running")
    bus_name = dbus.service.BusName(BUS_NAME, bus)            # noqa: F841 (keeps the name while we run)
    layouts_dir = os.environ.get("TOUCHDECK_LAYOUTS") or core.config_dir()
    os.makedirs(layouts_dir, exist_ok=True)

    watch = {"id": None}

    def connect():
        if watch["id"] is not None:
            GLib.source_remove(watch["id"])
            watch["id"] = None
        client = TouchbarClient()
        watch["id"] = GLib.io_add_watch(client.fileno(), GLib.IO_IN | GLib.IO_HUP | GLib.IO_ERR, on_readable)
        return client

    def on_readable(fd, cond):
        deck.pump()
        return deck.client is not None and deck.client.fileno() == fd

    deck = Deck(layouts_dir, connect, spawn, schedule, log, touchdeck_icons.resolve, Sources(spawn=spawn), start=start)
    service = Service(bus, deck)                              # noqa: F841
    script = FocusScript(bus)

    def retry_script():
        if not script.loaded and not script.load():
            return True                                       # try again in a few seconds (Plasma may still be starting)
        return False

    if not os.environ.get("TOUCHDECK_NO_KWIN"):
        if not script.load():
            GLib.timeout_add_seconds(5, retry_script)

    def signature():
        try:
            files = [os.path.join(layouts_dir, n) for n in os.listdir(layouts_dir) if n.endswith(".json")]
            files.append(touchdeck_theme.theme_path(layouts_dir))
            return tuple(sorted((f, os.stat(f).st_mtime_ns) for f in files if os.path.exists(f)))
        except OSError:
            return ()

    state = {"sig": signature()}

    def watch_files():
        sig = signature()
        if sig != state["sig"]:
            state["sig"] = sig
            deck.reload()
        return True

    GLib.timeout_add_seconds(2, watch_files)
    loop = GLib.MainLoop()
    try:
        from gi.repository import GLibUnix
        add_signal = GLibUnix.signal_add
    except ImportError:                                       # older PyGObject
        add_signal = GLib.unix_signal_add
    for sig in (signal.SIGTERM, signal.SIGINT):
        add_signal(GLib.PRIORITY_DEFAULT, sig, loop.quit)
    log("ready; layouts in %s" % layouts_dir)
    try:
        loop.run()
    finally:
        script.unload()
        deck.close_apps()
        deck.release()


if __name__ == "__main__":
    main()
