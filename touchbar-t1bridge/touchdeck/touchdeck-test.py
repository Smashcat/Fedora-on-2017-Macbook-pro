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
check("core: the example layouts load without problems", len(ex) == 3 and not ex_errors, ex_errors)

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

    def acquire(self, name, layout):
        self.log.append(("acquire", name, layout))

    def update(self, layout):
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
