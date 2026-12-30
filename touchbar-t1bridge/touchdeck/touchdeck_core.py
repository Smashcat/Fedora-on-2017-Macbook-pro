"""TouchDeck core: layout files, matching a layout to the focused window, and turning a layout into t1mux widgets
plus the action behind each button. No D-Bus, no GTK, so it can be tested anywhere.

A layout file lives in $XDG_CONFIG_HOME/touchdeck/layouts/NAME.json (default ~/.config/touchdeck/layouts):

    {
      "name": "Kate",
      "match": ["org.kde.kate", "kate"],            # the window's class or name; case does not matter
                                                     # "desktop" matches when no app window has focus
      "title_contains": "readme",                    # optional: also require this text in the window title
      "widgets": [
        {"type": "key", "key": "esc"},               # taps Esc itself (also f1 .. f12)
        {"type": "button", "text": "SAVE", "color": "blue", "run": ["xdotool", "key", "ctrl+s"]},
        {"type": "button", "text": "MORE", "folder": [ ...widgets... ]},     # opens a row of more buttons
        {"type": "slider", "text": "VOL", "value": 50, "run": "wpctl set-volume @DEFAULT_AUDIO_SINK@ {value}%"},
        {"type": "label", "text": "NOTES"},
        {"type": "bar", "text": "CPU", "value": 40}                          # a fixed scale
      ]
    }

"run" is a list (exact arguments) or a string (split like a shell would, but no shell is used: no pipes,
no variables). In a slider's command, {value} is replaced with the slider position, 0 to 100.
Widgets accept the same text, color and w (width in pixels) as t1mux; see t1mux.py. A button, key or label may also have
"icon": a theme icon name ("media-playback-start") or the path of an image, drawn before the text (leave the text
empty for an icon-only button), and "icon_style": "white", "original" or "auto" (see touchdeck_icons.py).

A button that opens a program for the Touch Bar (like t1mux-stocks.py) uses "app" in place of "run":
    {"type": "button", "text": "STOCKS", "app": ["python3", "~/t1mux/apps/t1mux-stocks.py"]}
TouchDeck closes it again when you switch to another window. ("~" is your home folder here.)
"""
import glob
import json
import os
import shlex
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
for _p in (HERE, os.path.join(HERE, "..", "t1mux")):        # works from the repo layout and from one flat directory
    if _p not in sys.path:
        sys.path.insert(0, _p)
from t1mux import MAX_WIDGETS, normalize_layout            # noqa: E402
import touchdeck_sources as sources                         # noqa: E402

MAX_DEPTH = 3
DESKTOP = {"", "plasmashell", "org.kde.plasmashell"}      # what has focus when you click the desktop or a panel
EXTRA_KEYS = ("run", "folder", "icon_style", "source", "app")
UP = "up"


def config_dir():
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "touchdeck", "layouts")


def parse_command(value):
    """argv list from a list of strings or a string. Raises ValueError."""
    if isinstance(value, str):
        try:
            value = shlex.split(value)
        except ValueError as e:
            raise ValueError("cannot read the command: %s" % e)
    if not isinstance(value, list) or not value or not all(isinstance(a, str) for a in value) or not value[0]:
        raise ValueError("run must be a non-empty command, as a string or a list of strings")
    return value


def check_widgets(widgets, depth=0):
    """Validate a widget list (recursively through folders). Raises ValueError."""
    if not isinstance(widgets, list) or not widgets:
        raise ValueError("widgets must be a non-empty list")
    if len(widgets) + (1 if depth else 0) > MAX_WIDGETS:
        raise ValueError("too many widgets in one row (at most %d)" % MAX_WIDGETS)
    for n, w in enumerate(widgets, 1):
        if not isinstance(w, dict):
            raise ValueError("widget %d is not an object" % n)
        probe = {k: v for k, v in w.items() if k not in EXTRA_KEYS}
        if probe.get("type") in ("button", "slider"):
            probe["id"] = "x"
        try:
            normalize_layout([probe])
        except ValueError as e:
            raise ValueError("widget %d: %s" % (n, e))
        kind = w.get("type")
        if "run" in w:
            if kind not in ("button", "slider"):
                raise ValueError("widget %d: only buttons and sliders can have run" % n)
            parse_command(w["run"])
        if "app" in w:
            if kind != "button" or "run" in w or "folder" in w:
                raise ValueError("widget %d: app goes on a button without run or folder" % n)
            parse_command(w["app"])
        if "source" in w:
            if kind not in ("bar", "slider", "label"):
                raise ValueError("widget %d: only bars, sliders and labels can have a source" % n)
            try:
                sources.check_source(w["source"])
            except ValueError as e:
                raise ValueError("widget %d: %s" % (n, e))
        if "folder" in w:
            if kind != "button":
                raise ValueError("widget %d: only buttons can open a folder" % n)
            if "run" in w:
                raise ValueError("widget %d: a button has run or folder, not both" % n)
            if depth + 1 >= MAX_DEPTH:
                raise ValueError("widget %d: folders go at most %d deep" % (n, MAX_DEPTH))
            check_widgets(w["folder"], depth + 1)


class Layout:
    def __init__(self, name, match, widgets, title_contains="", path=""):
        self.name, self.match, self.widgets = name, match, widgets
        self.title_contains, self.path = title_contains, path

    def matches(self, window_class, window_name, caption):
        names = {window_class.lower(), window_name.lower()}
        if not (names & self.match or ("desktop" in self.match and window_class.lower() in DESKTOP)):
            return False
        return self.title_contains.lower() in caption.lower() if self.title_contains else True


def load_file(path):
    with open(path, encoding="utf-8") as f:
        try:
            obj = json.load(f)
        except json.JSONDecodeError as e:
            raise ValueError("not valid JSON: %s" % e)
    if not isinstance(obj, dict):
        raise ValueError("the file must hold one JSON object")
    match = obj.get("match")
    if isinstance(match, str):
        match = [match]
    if not isinstance(match, list) or not match or not all(isinstance(m, str) and m for m in match):
        raise ValueError("match must be a window class (or a list of them)")
    title = obj.get("title_contains", "")
    if not isinstance(title, str):
        raise ValueError("title_contains must be text")
    check_widgets(obj.get("widgets"))
    name = obj.get("name")
    if not isinstance(name, str) or not name:
        name = os.path.splitext(os.path.basename(path))[0]
    return Layout(name[:40], {m.lower() for m in match}, obj["widgets"], title, path)


def load_dir(directory=None):
    """(layouts, errors). A broken file is reported and skipped; it never stops the others."""
    layouts, errors = [], []
    for path in sorted(glob.glob(os.path.join(directory or config_dir(), "*.json"))):
        try:
            layouts.append(load_file(path))
        except (OSError, ValueError) as e:
            errors.append("%s: %s" % (os.path.basename(path), e))
    return layouts, errors


def find(layouts, window_class, window_name="", caption=""):
    """The best layout for a window: one with a title filter beats one without."""
    hits = [l for l in layouts if l.matches(window_class or "", window_name or "", caption or "")]
    hits.sort(key=lambda l: not l.title_contains)
    return hits[0] if hits else None


def is_live(widgets, trail=()):
    """True if the row being shown has a widget fed by a source, so it needs redrawing as the numbers change."""
    row = widgets
    for folder in trail:
        row = folder
    return any("source" in w for w in row)


def build(widgets, trail=(), resolve_icon=None, read=None, text_image=None):
    """t1mux widgets and {id: action} for the current row. trail is the list of folders opened, outermost first.
    resolve_icon(spec, style) turns a widget's "icon" (a theme name or an image path) into a PNG path for t1mux;
    without it, or when it returns None, the widget is drawn without an icon.
    read(source) gives a touchdeck_sources.Reading (or None) for a widget with a "source"; its percentage becomes the bar or
    slider value and {value} and {raw} in the text are filled in.
    text_image(text) gives the PNG of that text in the theme's font (touchdeck_theme.text_image), or None for the pixel font.
    Actions: ("run", argv), ("app", argv), ("slider", argv), ("source", source) for a slider that sets a built-in, ("folder", widgets), ("up",)."""
    row = widgets
    for folder in trail:
        row = folder
    depth = len(trail)
    out, actions = [], {}
    if depth:
        out.append({"type": "button", "id": UP, "text": "<", "w": 70})
        actions[UP] = ("up",)
    for i, w in enumerate(row):
        item = {k: v for k, v in w.items() if k not in EXTRA_KEYS and k != "icon"}
        if w.get("icon"):
            png = resolve_icon(w["icon"], w.get("icon_style", "auto")) if resolve_icon else None
            if png:
                item["icon"] = png
        if "source" in w:
            reading = read(w["source"]) if read else None
            if reading is not None and item["type"] != "label":
                item["value"] = reading.pct
            if item.get("text"):
                item["text"] = sources.apply_text(item["text"], reading)
        elif "{" in item.get("text", ""):
            item["text"] = sources.apply_text(item["text"], None)
        if item["type"] == "key" and not item.get("text"):
            item["text"] = item["key"].upper()          # an Esc key with no text still says ESC
        if item["type"] in ("button", "slider"):
            ident = "%d.%d" % (depth, i)
            item["id"] = ident
            if "app" in w:
                actions[ident] = ("app", [os.path.expanduser(a) for a in parse_command(w["app"])])
            elif "folder" in w:
                actions[ident] = ("folder", w["folder"])
            elif "run" in w:
                actions[ident] = ("slider" if item["type"] == "slider" else "run", parse_command(w["run"]))
            elif item["type"] == "slider" and "source" in w and sources.can_write(w["source"]):
                actions[ident] = ("source", w["source"])
        out.append(item)
    if text_image:
        for item in out:
            png = text_image(item["text"]) if item.get("text") else None
            if png:
                item["text_img"] = png
    normalize_layout(out)                 # raises ValueError if a row is too long or a value is out of range
    return out, actions
