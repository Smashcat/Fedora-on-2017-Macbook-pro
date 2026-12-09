#!/usr/bin/env python3
"""Renders every app's layout to a PNG and drives the launcher through t1mux + fake hardware. Usage: t1mux-apps-test.py OUTDIR"""
import importlib.util
import os
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, HERE)
os.environ.setdefault("XDG_RUNTIME_DIR", "/run/user/%d" % os.getuid())
import t1mux
from t1proto import Canvas, write_png
from t1mux_client import TouchbarClient

OUT = sys.argv[1] if len(sys.argv) > 1 else "/tmp"
results = []


def check(name, ok, detail=""):
    results.append(ok)
    print("%s  %s %s" % ("PASS" if ok else "FAIL", name, detail), flush=True)


def load(name):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), os.path.join(HERE, name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def render(name, widgets):
    lay = t1mux.normalize_layout(widgets)
    rects = t1mux.place(lay, 60)
    last = rects[-1][1]
    cv = Canvas(2170, 60)
    t1mux.draw(cv, lay, set())
    write_png("%s/app-%s.png" % (OUT, name), cv)
    return last[0] + last[2]


for app in ("timer", "controls", "clock"):
    mod = load("t1mux-" + app)
    if app == "controls":
        mod.refresh()
    end = render(app, mod.layout())
    check("%s layout is valid and fits (ends at x=%d of 2170)" % (app, end), end <= 2170)

timer = load("t1mux-timer")
timer.on_event({"event": "press", "id": "p5"})
timer.on_event({"event": "press", "id": "go"})
check("timer: preset and start", timer.s["running"] and timer.s["set"] == 300)
timer.s["t0"] -= 301
timer.tick()
check("timer: finishes at zero", timer.s["done"] and not timer.s["running"] and timer.clock(timer.now_value()) == "00:00")
timer.on_event({"event": "press", "id": "reset"})
timer.on_event({"event": "press", "id": "p1"})
check("timer: +1 minute", timer.s["set"] == 360)
timer.on_event({"event": "press", "id": "mode"})
timer.on_event({"event": "press", "id": "go"})
timer.s["t0"] -= 65
check("timer: stopwatch counts up", timer.clock(timer.now_value()) == "01:05", timer.clock(timer.now_value()))

# the launcher, with a real t1mux and fake hardware; app scripts are the real ones
tmp = tempfile.mkdtemp(prefix="t1muxapps-")
HW, APP = os.path.join(tmp, "hw.sock"), os.path.join(tmp, "app.sock")
fake = subprocess.Popen([sys.executable, os.path.join(HERE, "t1fakehw.py"), HW], stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE, text=True, bufsize=1)
fake.stdout.readline()


def hw(cmd):
    fake.stdin.write(cmd + "\n")
    fake.stdin.flush()
    return fake.stdout.readline().strip()


env = dict(os.environ, T1MUX_SOCKET=APP, T1MUX_HW_SOCKET=HW, T1MUX_BUILTIN="/bin/sleep")
mux = subprocess.Popen([sys.executable, os.path.join(HERE, "t1mux.py")], env=env)


def wait_for(cond, secs=6.0):
    end = time.time() + secs
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


def center_of(widgets, i):
    x, y, w, h = dict(t1mux.place(t1mux.normalize_layout(widgets), 60))[i]
    return x + w // 2, y + h // 2


try:
    time.sleep(1)
    launcher = subprocess.Popen([sys.executable, os.path.join(HERE, "t1mux-launcher.py")], env=env)
    check("launcher takes the Touch Bar", wait_for(lambda: hw("status").startswith("connected=1")))
    lay = load("t1mux-launcher").layout() if False else [{"type": "key", "key": "esc", "text": "ESC", "w": 120}] + \
        [{"type": "button", "id": n, "text": t, "color": c, "w": 260} for n, t, c in
         [("monitor", "MONITOR", "green"), ("timer", "TIMER", "orange"), ("controls", "CONTROLS", "blue"), ("clock", "CLOCK", "purple")]]
    time.sleep(0.5)
    hw("dump %s/app-launcher.png" % OUT)
    x, y = center_of(lay, 2)                         # TIMER
    hw("down 1 %d %d" % (x, y))
    hw("up 1")
    time.sleep(1.5)
    hw("dump %s/app-launcher-timer.png" % OUT)       # should now be the timer's layout
    ok = os.path.getsize("%s/app-launcher-timer.png" % OUT) != os.path.getsize("%s/app-launcher.png" % OUT)
    check("tapping TIMER shows a different layout", ok)
    hw("down 2 20 30")                               # BACK: dismisses the timer, launcher returns
    hw("up 2")
    time.sleep(1.2)
    hw("dump %s/app-launcher-again.png" % OUT)
    check("BACK on the timer returns to the launcher",
          open("%s/app-launcher-again.png" % OUT, "rb").read() == open("%s/app-launcher.png" % OUT, "rb").read())
    check("launcher still running", launcher.poll() is None)
    hw("down 3 20 30")                               # BACK on the launcher: Touch Bar released
    hw("up 3")
    check("BACK on the launcher exits it", wait_for(lambda: launcher.poll() is not None))
    check("t1mux hands the Touch Bar back", wait_for(lambda: hw("status").startswith("connected=0")))
finally:
    for p in (mux,):
        p.terminate()
        try:
            p.wait(5)
        except subprocess.TimeoutExpired:
            p.kill()
    fake.stdin.write("quit\n")
    fake.stdin.flush()
    time.sleep(0.2)
    fake.kill()
print("%d/%d passed" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
