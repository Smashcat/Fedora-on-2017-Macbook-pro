#!/usr/bin/env python3
"""Tests for TouchDeck. Touch nothing real: the end-to-end part runs t1mux against the fake hardware service.
Run:  python3 touchdeck-test.py"""
import json
import os
import select
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "t1mux"))
import touchdeck_core as core                      # noqa: E402
from touchdeck_deck import Deck                    # noqa: E402
from t1mux import SYS_W, draw, normalize_layout, place   # noqa: E402
from t1proto import Canvas, read_png_rgba, write_png      # noqa: E402
import touchdeck_icons                              # noqa: E402
from t1mux_client import TouchbarClient            # noqa: E402

results = []


def _accepts(layout):
    try:
        normalize_layout(layout)
        return True
    except ValueError:
        return False



def check(name, ok, detail=""):
    results.append(bool(ok))
    print("%s  %s %s" % ("PASS" if ok else "FAIL", name, detail if not ok else ""), flush=True)


tmp = tempfile.mkdtemp(prefix="touchdeck-test-")
LAYOUTS = os.path.join(tmp, "layouts")
os.makedirs(LAYOUTS)


def write(name, obj):
    with open(os.path.join(LAYOUTS, name), "w") as f:
        f.write(obj if isinstance(obj, str) else json.dumps(obj))


GOOD = {"name": "Demo", "match": ["org.test.app", "TestApp"], "widgets": [
    {"type": "key", "key": "esc"},
    {"type": "button", "text": "GO", "color": "blue", "run": ["touch", "/tmp/go"]},
    {"type": "button", "text": "MORE", "folder": [
        {"type": "button", "text": "DEEP", "run": "echo deep"}]},
    {"type": "slider", "text": "VOL", "value": 40, "run": "setvol {value}"},
    {"type": "label", "text": "HI"}]}
write("demo.json", GOOD)
write("titled.json", {"match": "org.test.app", "title_contains": "special", "widgets": [{"type": "label", "text": "SPECIAL"}]})
write("broken.json", "{not json")
write("nomatch.json", {"widgets": [{"type": "label", "text": "X"}]})
write("badcolor.json", {"match": "x", "widgets": [{"type": "label", "text": "X", "color": "pink"}]})
write("labelrun.json", {"match": "x", "widgets": [{"type": "label", "text": "X", "run": "ls"}]})
write("deep.json", {"match": "x", "widgets": [{"type": "button", "text": "1", "folder": [
    {"type": "button", "text": "2", "folder": [{"type": "button", "text": "3", "folder": [{"type": "label", "text": "4"}]}]}]}]})
write("both.json", {"match": "x", "widgets": [{"type": "button", "text": "B", "run": "ls", "folder": [{"type": "label", "text": "x"}]}]})

# ------------------------------------------------------------------ core
layouts, errors = core.load_dir(LAYOUTS)
check("core: good layouts load", sorted(l.name for l in layouts) == ["Demo", "titled"], [l.name for l in layouts])
check("core: each bad file is reported and skipped", len(errors) == 6, errors)
check("core: error text names the file", all(":" in e for e in errors))
check("core: match is case-insensitive and uses class or name",
      core.find(layouts, "ORG.TEST.APP").name == "Demo" and core.find(layouts, "x", "testapp").name == "Demo")
write("desk.json", {"match": "desktop", "widgets": [{"type": "label", "text": "DESK"}]})
layouts, _ = core.load_dir(LAYOUTS)
check("core: \"desktop\" matches an empty window, plasmashell and the panel", all(core.find(layouts, c).name == "desk" for c in ("", "plasmashell", "org.kde.plasmashell")), [core.find(layouts, c) for c in ("", "plasmashell")])
check("core: \"desktop\" does not match a real app", core.find(layouts, "org.kde.dolphin") is None)
os.unlink(os.path.join(LAYOUTS, "desk.json"))
layouts, _ = core.load_dir(LAYOUTS)
check("core: unknown app has no layout", core.find(layouts, "org.other") is None)
check("core: title filter wins when it matches", core.find(layouts, "org.test.app", "", "A Special doc").name == "titled")
check("core: title filter ignored when it does not", core.find(layouts, "org.test.app", "", "plain").name == "Demo")
widgets, actions = core.build(GOOD["widgets"])
check("core: widgets keep their look and drop run/folder", all("run" not in w and "folder" not in w for w in widgets))
check("core: buttons and sliders get ids, keys do not need one", [w.get("id") for w in widgets] == [None, "0.1", "0.2", "0.3", None], widgets)
check("core: actions map by id", actions["0.1"] == ("run", ["touch", "/tmp/go"]) and actions["0.2"][0] == "folder"
      and actions["0.3"] == ("slider", ["setvol", "{value}"]), actions)
inner, inner_actions = core.build(GOOD["widgets"], [GOOD["widgets"][2]["folder"]])
check("core: a folder gets an up button first", inner[0]["id"] == "up" and inner_actions["up"] == ("up",) and inner[1]["text"] == "DEEP", inner)

ex, ex_errors = core.load_dir(os.path.join(HERE, "examples"))
check("core: the example layouts load without problems", len(ex) == 9 and not ex_errors, ex_errors)

# ------------------------------------------------------------------ icons
if touchdeck_icons.GdkPixbuf is None:
    print("SKIP  icons: python3-gobject is not installed")
else:
    play = touchdeck_icons.resolve("media-playback-start")
    ic = read_png_rgba(play) if play else None
    check("icons: a theme icon becomes a small PNG that t1mux can read", ic is not None and 8 <= ic[0] <= 36 and 8 <= ic[1] <= 36, play)
    seen = [ic[2][i:i + 3] for i in range(0, len(ic[2]), 4) if ic[2][i + 3] > 200] if ic else []
    check("icons: action icons are turned white", seen and all(p == bytes((255, 255, 255)) for p in seen))
    check("icons: an unknown name has no icon", touchdeck_icons.resolve("no-such-icon-anywhere") is None)
    check("icons: the same icon is only made once", touchdeck_icons.resolve("media-playback-start") == play)
    other = touchdeck_icons.resolve(play, "original")
    check("icons: a file path works too", other and read_png_rgba(other) is not None, other)
    wid, _ = core.build([{"type": "button", "text": "", "icon": "media-playback-start", "run": "true"},
                         {"type": "button", "text": "NO ICON", "icon": "no-such-icon-anywhere", "run": "true"}], (), touchdeck_icons.resolve)
    check("icons: build puts the PNG path in the widget, and drops an icon it cannot find", wid[0].get("icon") == play and "icon" not in wid[1], wid)
    cv = Canvas(2170, 60)
    draw(cv, normalize_layout([{"type": "button", "id": "a", "text": "", "icon": play}, {"type": "button", "id": "b", "text": "TEXT"}]), set())
    x, y, w, h = dict(place(normalize_layout([{"type": "button", "id": "a", "text": "", "icon": play}]), 60))[0]
    lit = sum(1 for yy in range(y + 2, y + h - 2) for xx in range(x + 2, x + w - 2) if cv.px[(yy * 2170 + xx) * 4 + 1] > 200)
    check("icons: t1mux draws the icon (light pixels inside an icon-only button)", lit > 40, lit)
    check("icons: an icon-only button is narrow", w == 90, w)
    check("icons: t1mux refuses an icon on a slider", not _accepts([{"type": "slider", "id": "s", "icon": play}]))
    check("icons: a missing icon file just draws no icon", normalize_layout([{"type": "button", "id": "a", "text": "X", "icon": "/nope.png"}]) and True)
    os.makedirs("/tmp/td-preview", exist_ok=True)
    pv = Canvas(2170, 60)
    pl = [{"type": "key", "key": "esc", "text": "ESC"}]
    for spec, label in (("media-playback-start", ""), ("media-skip-forward", "NEXT"), ("audio-volume-high", ""), ("folder", "OPEN"), ("utilities-terminal", "")):
        p = touchdeck_icons.resolve(spec)
        if p:
            pl.append({"type": "button", "id": spec[:20], "text": label, "icon": p, "color": "blue" if label else None})
    draw(pv, normalize_layout(pl), set())
    write_png("/tmp/td-preview/icons.png", pv)

# ------------------------------------------------------------------ the deck, with a fake Touch Bar
class FakeClient:
    def __init__(self, log):
        self.log, self.events = log, []

    def acquire(self, name, layout, theme=None):
        self.log.append(("acquire", name, layout))

    def update(self, layout, theme=None):
        self.log.append(("update", layout))

    def release(self):
        self.log.append(("release",))

    def close(self):
        self.log.append(("close",))

    def fileno(self):
        return -1

    def next_event(self, timeout=None):
        if not self.events:
            return None
        ev = self.events.pop(0)
        if ev == "EOF":
            raise EOFError
        return ev


class Env:
    def __init__(self, directory):
        self.log, self.spawned, self.queue, self.fail_connect, self.clients, self.messages = [], [], [], False, [], []
        self.deck = Deck(directory, self.connect, self.spawned.append, lambda s, fn: self.queue.append((s, fn)), self.messages.append)
        self.tick()

    def connect(self):
        if self.fail_connect:
            raise OSError("no socket")
        c = FakeClient(self.log)
        self.clients.append(c)
        return c

    def tick(self):
        while self.queue:
            _, fn = self.queue.pop(0)
            fn()

    def kinds(self):
        return [e[0] for e in self.log]


e = Env(LAYOUTS)
e.deck.focus("org.other")
e.tick()
check("deck: an app without a layout leaves the Touch Bar alone", e.log == [] and not e.deck.held)
e.deck.focus("org.test.app", "", "x")
check("deck: focus changes wait a moment (debounce)", e.log == [] and e.queue and e.queue[0][0] > 0)
e.tick()
check("deck: an app with a layout takes the Touch Bar", e.kinds() == ["acquire"] and e.log[0][1] == "TouchDeck: Demo", e.log)
e.deck.focus("org.test.app", "", "y")
e.tick()
check("deck: a title change in the same app does not redraw", e.kinds() == ["acquire"])
e.deck.focus("org.other")
e.tick()
check("deck: switching to an app without a layout lets go", e.kinds() == ["acquire", "release"] and not e.deck.held, e.log)

e.deck.focus("org.test.app")
e.tick()
e.deck.press("0.1")
check("deck: a button runs its command", e.spawned == [["touch", "/tmp/go"]], e.spawned)
e.deck.press("0.2")
check("deck: a folder button shows the folder row", e.log[-1][0] == "update" and e.log[-1][1][0]["id"] == "up", e.log[-1])
e.deck.press("1.0")
check("deck: a button inside the folder runs", e.spawned[-1] == ["echo", "deep"], e.spawned)
e.deck.press("up")
check("deck: the up button goes back", e.log[-1][1][0]["type"] == "key", e.log[-1])
before = len(e.spawned)
for v in (10, 20, 30, 55):
    e.deck.on_event({"event": "slider", "id": "0.3", "value": v})
check("deck: slider drags are coalesced, nothing runs yet", len(e.spawned) == before and len(e.queue) == 1)
e.tick()
check("deck: the slider command runs once with the latest value", e.spawned[before:] == [["setvol", "55"]], e.spawned)
e.deck.press("nonsense")
check("deck: an unknown id does nothing", e.spawned[-1] == ["setvol", "55"])

n = len(e.log)
e.deck.on_event({"event": "dismissed"})
e.deck.focus("org.test.app", "", "same app, new title")
e.tick()
check("deck: after BACK the same app stays dismissed", e.deck.dismissed and len(e.log) == n, e.log[n:])
e.deck.focus("org.other")
e.tick()
e.deck.focus("org.test.app")
e.tick()
check("deck: coming back to the app shows its layout again", e.log[-1][0] == "acquire", e.log[-3:])

write("desk.json", {"match": "desktop", "widgets": [{"type": "label", "text": "DESK"}]})
e.deck.reload()
e.tick()
e.deck.focus("plasmashell")
e.tick()
check("deck: the desktop layout shows", e.deck.layout is not None and e.deck.layout.name == "desk" and e.deck.held)
e.deck.on_event({"event": "dismissed"})
n = len(e.log)
for cls in ("", "plasmashell", "org.kde.plasmashell", "", "plasmashell"):       # the desktop reports itself under several names
    e.deck.focus(cls, "", "t")
    e.tick()
check("deck: BACK on the desktop sticks while focus only flips between its names", len(e.log) == n and not e.deck.held and e.deck.dismissed, e.log[n:])
e.deck.on_event({"event": "dismissed"})                                           # a stray repeat changes nothing
e.deck.reload()
e.tick()
check("deck: a layout reload does not bring a hidden layout back", len(e.log) == n and not e.deck.held, e.log[n:])
e.deck.focus("org.other")
e.tick()
check("deck: focus on an app with no layout ends the hiding", e.deck.dismissed is None)
e.deck.focus("plasmashell")
e.tick()
check("deck: and the desktop layout returns when focus comes back", e.deck.held and e.log[-1][0] == "acquire", e.log[-2:])
os.unlink(os.path.join(LAYOUTS, "desk.json"))
e.deck.reload()
e.deck.focus("org.test.app", "", "x")
e.tick()

e.deck.on_event({"event": "suspended"})
e.deck.on_event({"event": "resumed"})
check("deck: redraws when it gets the Touch Bar back", e.log[-1][0] == "update", e.log[-1])

e.clients[-1].events = ["EOF"]
e.deck.pump()
check("deck: t1mux going away is survived", e.deck.client is None and not e.deck.held)
e.tick()
check("deck: and it reconnects and shows the layout", e.deck.held and e.log[-1][0] == "acquire", e.log[-2:])

e2 = Env(LAYOUTS)
e2.fail_connect = True
e2.deck.focus("org.test.app")
_, fn = e2.queue.pop(0)
fn()
check("deck: with t1mux missing it retries later", e2.queue and e2.queue[0][0] >= 1 and not e2.deck.held, e2.queue)
e2.fail_connect = False
e2.tick()
check("deck: and works once t1mux is there", e2.deck.held)

write("late.json", {"match": "org.late", "widgets": [{"type": "label", "text": "LATE"}]})
e.deck.reload()
e.tick()
e.deck.focus("org.late")
e.tick()
check("deck: a new layout file is picked up on reload", e.log[-1][0] in ("update", "acquire") and e.log[-1][-1][0]["text"] == "LATE", e.log[-1])
os.unlink(os.path.join(LAYOUTS, "late.json"))

# ------------------------------------------------------------------ data sources for bars and sliders
import touchdeck_sources as tsrc                     # noqa: E402

def ok_source(s):
    try:
        tsrc.check_source(s)
        return True
    except ValueError:
        return False

check("sources: built-in names and the three custom kinds are accepted",
      all(ok_source(s) for s in ("cpu", {"name": "volume"}, {"command": "echo 3"}, {"file": "~/x"}, {"push": "keys", "max": 15})))
check("sources: unknown names, two kinds at once, empty text and a bad range are refused",
      not any(ok_source(s) for s in ("nope", {"command": "x", "file": "y"}, {"command": ""}, {"push": "k", "min": 5, "max": 5}, {"push": "k", "interval": 0}, 5)))
clock = [100.0]
S = tsrc.Sources(sync=True, clock=lambda: clock[0])
S.push("keys", 7.5)
r = S.read({"push": "keys", "max": 15})
check("sources: a pushed number becomes a percentage", r and r.pct == 50 and r.raw == 7.5, r)
check("sources: nothing pushed yet means no reading", S.read({"push": "other"}) is None)
check("sources: a command's number is read", S.read({"command": "echo 42 widgets"}).raw == 42)
check("sources: a failing command means no reading, not a crash", S.read({"command": "false"}) is None and S.read({"command": "/no/such/prog"}) is None)
numfile = os.path.join(tmp, "num")
with open(numfile, "w") as f:
    f.write("30\n")
check("sources: a file's number is read", S.read({"file": numfile}).pct == 30)
with open(numfile, "w") as f:
    f.write("60\n")
check("sources: the file is not re-read before its interval", S.read({"file": numfile}).pct == 30)
clock[0] += 1.5
check("sources: and is re-read after it", S.read({"file": numfile}).pct == 60)
check("sources: values are clamped to 0..100", S.read({"file": numfile, "max": 20}).pct == 100 and S.read({"push": "keys", "min": 10, "max": 20}).pct == 0)
check("sources: the preview never runs a command", S.read({"command": "touch " + os.path.join(tmp, "ran")}, preview=True).pct == 50
      and not os.path.exists(os.path.join(tmp, "ran")))
check("sources: {value} and {raw} fill the text", tsrc.apply_text("K {raw}/s {value}%", tsrc.Reading(50, 7.5, "7.5")) == "K 7.5/s 50%"
      and tsrc.apply_text("K {value}", None) == "K --")
for name in ("memory", "battery", "cpu_temp", "volume", "brightness", "net_down"):
    try:
        v = S.read(name)
        good = v is None or 0 <= v.pct <= 100          # a machine without that hardware just has no reading
    except Exception as ex:                               # noqa: BLE001
        good, v = False, repr(ex)
    check("sources: built-in %s reads or is absent, never crashes" % name, good, v)
cpu1 = S.read("cpu")
for _ in range(300000):
    pass
clock[0] += 1
cpu2 = S.read("cpu")
check("sources: cpu needs two samples, then gives a percentage", cpu1 is None and cpu2 is not None and 0 <= cpu2.pct <= 100, (cpu1, cpu2))
check("sources: only some built-ins can be set by a slider", tsrc.can_write("volume") and tsrc.can_write({"name": "brightness"})
      and not tsrc.can_write("cpu") and not tsrc.can_write({"command": "x"}))
done = []
W = tsrc.Sources(sync=True, spawn=done.append)
W.write("volume", 40)
W.write({"name": "brightness"}, 50)
check("sources: setting volume runs wpctl", done and done[0] == ["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", "40%"], done)
check("sources: setting brightness goes through logind (no root needed) when there is a backlight",
      len(done) == 1 or (done[1][:5] == ["busctl", "call", "org.freedesktop.login1", done[1][3], "org.freedesktop.login1.Session"] and done[1][-1].isdigit()), done)
check("sources: writing to a source that cannot be set does nothing", W.write("cpu", 10) is False)

widgets = [{"type": "bar", "text": "KEYS {raw}", "source": {"push": "keys", "max": 15}},
           {"type": "slider", "text": "VOL", "source": "volume"},
           {"type": "slider", "text": "X", "source": "cpu"},
           {"type": "label", "text": "L {value}", "source": {"push": "keys"}}]
core.check_widgets(widgets)
built, acts = core.build(widgets, (), None, S.read)
check("core: a source sets the bar's value and fills its text", built[0]["value"] == 50 and built[0]["text"] == "KEYS 7.5" and "source" not in built[0], built[0])
check("core: a slider on a settable built-in sets it itself; one on a read-only source has no action",
      acts.get("0.1") == ("source", "volume") and "0.2" not in acts, acts)
check("core: a label can show a number in its text", built[3]["text"] == "L 8", built[3])      # 7.5 on the default 0-100 scale
try:
    core.check_widgets([{"type": "button", "text": "B", "source": "cpu", "run": "ls"}])
    refused = False
except ValueError:
    refused = True
check("core: only bars, sliders and labels can have a source", refused)
write("badsrc.json", {"match": "x", "widgets": [{"type": "bar", "text": "B", "source": "nonsense"}]})
check("core: a bad source is reported by file", any(m.startswith("badsrc.json") and "nonsense" in m for m in core.load_dir(LAYOUTS)[1]))
os.unlink(os.path.join(LAYOUTS, "badsrc.json"))

# the deck redraws a live row every second, and a drag on a settable slider sets it
write("live.json", {"match": "org.live", "widgets": [{"type": "bar", "text": "K {raw}", "source": {"push": "keys", "max": 100}},
                                                        {"type": "slider", "text": "VOL", "source": "volume"}]})
class Clock:
    t = 0.0
fc = Clock()
LS = tsrc.Sources(sync=True, spawn=lambda a: None)
env = Env.__new__(Env)
env.log, env.spawned, env.queue, env.fail_connect, env.clients, env.messages = [], [], [], False, [], []
env.deck = Deck(LAYOUTS, env.connect, env.spawned.append, lambda s, fn: env.queue.append((s, fn)), env.messages.append,
                None, LS, lambda: fc.t)
def settle():
    """Run what is waiting except the once-a-second refresh (which would reschedule itself for ever)."""
    while True:
        due = [q for q in env.queue if q[1].__name__ != "tick"]
        if not due:
            return
        for q in due:
            env.queue.remove(q)
            q[1]()


settle()
LS.push("keys", 10)
env.deck.focus("org.live")
settle()
shown = [x for x in env.log if x[0] == "acquire"][-1][2]
check("live: the first draw has the number", shown[0]["text"] == "K 10" and shown[0]["value"] == 10, shown[0])
n0 = len(env.log)
env.deck.sources.push("keys", 30)
fc.t += 1.2
for _ in range(2):
    env.queue.sort(key=lambda q: q[0])
    due = [q for q in env.queue if q[0] >= 1.0 or q[1].__name__ == "tick"]
    for q in due:
        env.queue.remove(q)
        q[1]()
last = env.log[-1]
check("live: a second later the new number is drawn without any focus change", len(env.log) > n0 and last[0] == "update" and last[1][0]["text"] == "K 30", env.log[n0:])
n1 = len(env.log)
for q in [q for q in env.queue if q[1].__name__ == "tick"]:
    env.queue.remove(q)
    q[1]()
check("live: nothing is sent when the numbers have not changed", len(env.log) == n1, env.log[n1:])
env.deck.sources.push("keys", 50)
sl =[w for w in last[1] if w["type"] == "slider"][0]["id"]
env.clients[-1].events.append({"event": "slider", "id": sl, "value": 33})
env.deck.pump()
fc.t += 0.2
for q in [q for q in env.queue if q[1].__name__ == "send_sliders"]:
    env.queue.remove(q)
    q[1]()
check("live: dragging a slider on a built-in does not spawn a user command", env.spawned == [], env.spawned)
n2 = len(env.log)
for q in [q for q in env.queue if q[1].__name__ == "tick"]:
    env.queue.remove(q)
    q[1]()
check("live: the row is not redrawn under the user's finger", len(env.log) == n2, env.log[n2:])
os.unlink(os.path.join(LAYOUTS, "live.json"))

# ------------------------------------------------------------------ the theme: font, rounding, default colours
import touchdeck_theme as themes                     # noqa: E402
from t1mux import normalize_theme                    # noqa: E402
from t1proto import color                            # noqa: E402

def bad_theme(obj):
    try:
        themes.check(obj)
        return False
    except ValueError:
        return True

check("theme: an empty theme is the default", themes.check({}) == themes.DEFAULT and themes.protocol(themes.check({})) is None)
check("theme: bad values are refused", all(bad_theme(t) for t in (
    [], {"colour": 1}, {"radius": 31}, {"radius": "5"}, {"font_size": 5}, {"font": ""}, {"bold": 1},
    {"colors": {"nope": "#000000"}}, {"colors": {"button": "red"}}, {"palette": {"pink": "#ffffff"}})))
tpath = os.path.join(tmp, "theme.json")
themes.save(tpath, {"radius": 9, "colors": {"button": "#102030"}, "font": "Test Sans"})
check("theme: saves and loads", themes.load(tpath)["radius"] == 9 and themes.load(tpath)["colors"] == {"button": "#102030"})
check("theme: a missing file is the default", themes.load(os.path.join(tmp, "none.json")) == themes.DEFAULT)
pr = themes.protocol(themes.load(tpath))
check("theme: rounding and colours are what t1mux is sent", pr["radius"] == 9 and pr["colors"] == {"button": "#102030"} and pr["palette"] == {})
try:
    normalize_theme({"radius": 99})
    refused = False
except ValueError:
    refused = True
check("theme: t1mux refuses a radius out of range", refused)

btn = normalize_layout([{"type": "button", "id": "a", "text": "GO"}])
def pixel(cv, x, y):
    return bytes(cv.px[(y * cv.w + x) * 4:(y * cv.w + x) * 4 + 3])
cv = Canvas(2170, 60)
draw(cv, btn, set())
bx, by, bw, bh = dict(place(btn, 60))[0]
square = pixel(cv, bx, by)
draw(cv, btn, set(), normalize_theme({"radius": 14}))
check("theme: with a radius the corners are cut away, the middle is not", pixel(cv, bx, by) != square and pixel(cv, bx + bw // 2, by + bh // 2) != pixel(cv, bx, by)
      and pixel(cv, bx, by) == color(0, 0, 0)[:3], (pixel(cv, bx, by), square))
draw(cv, btn, set(), normalize_theme({"colors": {"button": "#ff0000", "background": "#00ff00"}}))
check("theme: default colours apply to widgets without their own", pixel(cv, bx + 6, by + 6) == color(255, 0, 0)[:3] and pixel(cv, 2000, 30) == color(0, 255, 0)[:3])
blue = normalize_layout([{"type": "button", "id": "a", "text": "GO", "color": "blue"}])
draw(cv, blue, set(), normalize_theme({"palette": {"blue": "#00ff00"}}))
check("theme: the palette changes what a named colour looks like", pixel(cv, bx + 6, by + 6) == color(0, 255, 0)[:3])
draw(cv, normalize_layout([{"type": "bar", "text": "B", "value": 100}]), set(), normalize_theme({"colors": {"bar_fill": "#ff00ff"}, "radius": 8}))
check("theme: the bar fill colour applies", pixel(cv, bx + 40, 12) == color(255, 0, 255)[:3])

fam = themes.fonts()
if fam:
    th = themes.check({"font": fam[0], "font_size": 24})
    png = themes.text_image(th, "Hello 42")
    img = png and read_png_rgba(png, 1500, 56)
    check("theme: a system font becomes a text image t1mux can read", img and 20 < img[0] <= 1500 and img[1] <= 56, (png, img and img[:2]))
    check("theme: the image has lit pixels (alpha) and is white", img and sum(1 for i in range(3, len(img[2]), 4) if img[2][i] > 200) > 40
          and img[2][0:3] in (b"\xff\xff\xff", b"\x00\x00\x00") )
    check("theme: the pixel font and empty text need no image", themes.text_image(themes.DEFAULT, "X") is None and themes.text_image(th, "") is None)
    check("theme: the same text is made once", themes.text_image(th, "Hello 42") == png)
    tw, _ = core.build([{"type": "button", "text": "HELLO", "run": "true"}], (), None, None, lambda t: themes.text_image(th, t))
    check("theme: build puts the image in the widget and t1mux sizes it by the image", tw[0]["text_img"].endswith(".png")
          and dict(place(normalize_layout(tw), 60))[0][2] != dict(place(normalize_layout([dict(tw[0], text_img=None)]), 60))[0][2], tw)
    tcv = Canvas(2170, 60)
    draw(tcv, normalize_layout(tw), set(), normalize_theme({"radius": 6}))
    tx, ty_, tw_, _th = dict(place(normalize_layout(tw), 60))[0]
    lit = sum(1 for y in range(10, 50) for x in range(tx, tx + tw_) if pixel(tcv, x, y) == color(255, 255, 255)[:3])
    check("theme: t1mux draws the text image in the text colour", lit > 20, lit)
    bk = themes.protocol(th)
    check("theme: BACK follows the font", bk and bk.get("back_img") and themes.protocol(themes.DEFAULT) is None, bk)
    rcv = Canvas(2170, 60)
    draw(rcv, [], set(), normalize_theme({"radius": 14, "colors": {"back": "#ff0000", "back_text": "#00ff00", "background": "#0000ff"}}))
    check("theme: BACK takes the theme colours and is rounded", pixel(rcv, 4, 5) == color(0, 0, 255)[:3] and pixel(rcv, 55, 8) == color(255, 0, 0)[:3])
    bcv, pcv = Canvas(2170, 60), Canvas(2170, 60)
    draw(bcv, [], set(), normalize_theme(bk))
    draw(pcv, [], set())
    check("theme: t1mux draws BACK from the image, not the pixel font", [pixel(bcv, x, y) for y in range(60) for x in range(110)] != [pixel(pcv, x, y) for y in range(60) for x in range(110)] and normalize_theme(bk)["back_img"] == bk["back_img"])
    write("themed.json", {"match": "org.themed", "widgets": [{"type": "button", "text": "GO", "run": "true"}]})
    themes.save(tpath, {"font": fam[0], "radius": 6})
    e.deck.reload()
    e.tick()
    e.deck.focus("org.themed")
    e.tick()
    check("theme: the deck draws with the theme file next to the layouts", e.log and e.log[-1][-1][-1].get("text_img") if e.log[-1][0] == "update" else e.log[-1][2][-1].get("text_img"), e.log[-1])
    os.unlink(os.path.join(LAYOUTS, "themed.json"))
else:
    print("SKIP  theme: no system fonts or no PangoCairo; text images not tested")
os.unlink(tpath)
e.deck.reload()
e.tick()

# ------------------------------------------------------------------ "app" buttons
class Handle:
    def __init__(self, argv):
        self.argv, self.ended = argv, False

    def poll(self):
        return 0 if self.ended else None

    def terminate(self):
        self.ended = True


APPS = tempfile.mkdtemp(prefix="touchdeckapps-")
with open(os.path.join(APPS, "desk.json"), "w") as f:
    json.dump({"match": "desktop", "widgets": [{"type": "button", "text": "STOCKS", "app": "stocks ~/x"},
                                              {"type": "button", "text": "TERM", "run": "term"}]}, f)
started = []
a = Env(APPS)
a.deck.start = lambda argv: (started.append(Handle(argv)), started[-1])[1]
a.deck.focus("desktop")
a.tick()
a.deck.press("0.0")
a.deck.press("0.0")
check("apps: the button opens the app once, with ~ expanded", len(started) == 1 and started[0].argv == ["stocks", os.path.expanduser("~/x")],
      [h.argv for h in started])
a.deck.press("0.1")
check("apps: an ordinary run button is not tracked", a.spawned == [["term"]] and len(a.deck.apps) == 1)
a.deck.focus("desktop", "", "a new title")
a.tick()
check("apps: a title change leaves it open", not started[0].ended)
a.deck.focus("org.other")
a.tick()
check("apps: switching window closes it", started[0].ended and not a.deck.apps)
try:
    core.check_widgets([{"type": "button", "text": "X", "app": "a", "run": "b"}])
    both = False
except ValueError:
    both = True
check("apps: a button cannot have app and run", both)

# ------------------------------------------------------------------ end to end against t1mux and the fake hardware
HW, APP, MARK, DUMMY = (os.path.join(tmp, n) for n in ("hw.sock", "app.sock", "builtin.pid", "builtin.sh"))
with open(DUMMY, "w") as f:
    f.write("#!/bin/sh\necho $$ > %s\ntrap 'rm -f %s; exit 0' TERM\nwhile :; do sleep 0.1; done\n" % (MARK, MARK))
os.chmod(DUMMY, 0o755)
fake = subprocess.Popen([sys.executable, os.path.join(HERE, "..", "t1mux", "t1fakehw.py"), HW], stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE, text=True, bufsize=1)
assert fake.stdout.readline().strip() == "ready"


def hw(cmd):
    fake.stdin.write(cmd + "\n")
    fake.stdin.flush()
    return fake.stdout.readline().strip()


env = dict(os.environ, T1MUX_SOCKET=APP, T1MUX_HW_SOCKET=HW, T1MUX_BUILTIN=DUMMY)
mux = subprocess.Popen([sys.executable, os.path.join(HERE, "..", "t1mux", "t1mux.py")], env=env)


def until(cond, secs=6.0):
    end = time.time() + secs
    while time.time() < end:
        if deck.client:
            if select.select([deck.client], [], [], 0.05)[0]:
                deck.pump()
        else:
            time.sleep(0.05)
        if cond():
            return True
    return False


try:
    end = time.time() + 6
    while not os.path.exists(APP) and time.time() < end:
        time.sleep(0.05)
    marker = os.path.join(tmp, "ran")
    write("demo.json", dict(GOOD, widgets=[
        {"type": "button", "text": "GO", "color": "blue", "run": ["touch", marker]},
        {"type": "slider", "text": "VOL", "value": 40, "w": 400, "run": ["sh", "-c", "echo {value} > " + marker + ".vol"]}]))
    queue = []
    deck = Deck(LAYOUTS, lambda: TouchbarClient(APP),
                lambda argv: subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL),
                lambda s, fn: queue.append((time.time() + s, fn)), lambda m: None)

    def run_due():
        now = time.time()
        for item in [q for q in queue if q[0] <= now]:
            queue.remove(item)
            item[1]()

    def until_due(cond, secs=6.0):
        end = time.time() + secs
        while time.time() < end:
            run_due()
            if until(cond, 0.1):
                return True
        return False

    deck.focus("org.test.app")
    check("e2e: idle, the stock renderer runs", until_due(lambda: os.path.exists(MARK)))
    check("e2e: focusing an app with a layout draws it on the hardware",
          until_due(lambda: hw("status").startswith("connected=1") and "frames=0 " not in hw("status")), hw("status"))
    check("e2e: the stock renderer stopped", until_due(lambda: not os.path.exists(MARK)))
    widgets, _ = core.build(deck.layout.widgets)
    rects = dict(place(normalize_layout(widgets), 60))
    x, y, w, h = rects[0]
    hw("down 1 %d %d" % (x + w // 2, y + h // 2))
    check("e2e: tapping the button runs its command", until_due(lambda: os.path.exists(marker)))
    hw("up 1")
    sx, sy, sw, sh = rects[1]
    hw("down 2 %d %d" % (sx + sw // 4, sy + 10))
    hw("move 2 %d %d" % (sx + 3 * sw // 4, sy + 10))
    ok = until_due(lambda: os.path.exists(marker + ".vol") and open(marker + ".vol").read().strip() == "75", 4)
    hw("up 2")
    check("e2e: dragging the slider sends its value", ok)
    deck.focus("org.other")
    check("e2e: an app without a layout gives the Touch Bar back", until_due(lambda: hw("status").startswith("connected=0") and os.path.exists(MARK)), hw("status"))
    deck.focus("org.test.app")
    until_due(lambda: hw("status").startswith("connected=1"))
    # a finger on the second widget while the app swaps in a shorter row (a folder opening) must not crash t1mux
    deck.draw(force=True)
    widgets, _ = core.build(deck.layout.widgets)
    rects = dict(place(normalize_layout(widgets), 60))
    bx, by, bw, bh = rects[1]
    hw("down 4 %d %d" % (bx + bw // 2, by + bh // 2))
    until_due(lambda: False, 0.5)                    # let t1mux see the touch before the row changes
    deck.client.update([{"type": "label", "text": "SHORT"}])
    until_due(lambda: False, 0.5)
    hw("move 4 %d %d" % (bx + bw // 4, by + 10))
    hw("up 4")
    until_due(lambda: False, 0.5)
    check("e2e: replacing the row under a held finger does not crash t1mux", mux.poll() is None, mux.poll())
    deck.draw(force=True)
    hw("down 3 20 30")
    check("e2e: BACK hides the layout", until_due(lambda: deck.dismissed is not None and not deck.held), (deck.dismissed, deck.held))
    hw("up 3")
    check("e2e: and the stock controls return", until_due(lambda: os.path.exists(MARK) and hw("status").startswith("connected=0")))
finally:
    mux.terminate()
    hw("quit")
    mux.wait(5)
    fake.wait(5)

print("\n%d of %d passed" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
