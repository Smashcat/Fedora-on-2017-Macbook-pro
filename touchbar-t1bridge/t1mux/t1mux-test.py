#!/usr/bin/env python3
"""End-to-end test of t1mux against a fake hardware service and a dummy "stock renderer". Touches nothing real.
Run:  python3 t1mux-test.py [outdir]     (writes frame PNGs to outdir, default /tmp)"""
import os
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, HERE)
from t1mux import SYS_W, normalize_layout, place
from t1mux_client import TouchbarClient

OUT = sys.argv[1] if len(sys.argv) > 1 else "/tmp"
tmp = tempfile.mkdtemp(prefix="t1muxtest-")
HW, APP, MARK, DUMMY = (os.path.join(tmp, n) for n in ("hw.sock", "app.sock", "builtin.pid", "builtin.sh"))
with open(DUMMY, "w") as f:
    f.write("#!/bin/sh\necho $$ > %s\ntrap 'rm -f %s; exit 0' TERM\nwhile :; do sleep 0.1; done\n" % (MARK, MARK))
os.chmod(DUMMY, 0o755)

results = []


def check(name, ok, detail=""):
    results.append(ok)
    print("%s  %s %s" % ("PASS" if ok else "FAIL", name, detail), flush=True)


def wait_for(cond, secs=6.0):
    end = time.time() + secs
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


fake = subprocess.Popen([sys.executable, os.path.join(HERE, "t1fakehw.py"), HW], stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE, text=True, bufsize=1)
assert fake.stdout.readline().strip() == "ready"


def hw(cmd):
    fake.stdin.write(cmd + "\n")
    fake.stdin.flush()
    return fake.stdout.readline().strip()


env = dict(os.environ, T1MUX_SOCKET=APP, T1MUX_HW_SOCKET=HW, T1MUX_BUILTIN=DUMMY)
mux = subprocess.Popen([sys.executable, os.path.join(HERE, "t1mux.py")], env=env)


def events(client, want, secs=4.0):
    """Collect events until one equal to `want` arrives or time runs out; returns (found, all)."""
    got, end = [], time.time() + secs
    while time.time() < end:
        ev = client.next_event(timeout=0.2)
        if ev:
            got.append(ev)
            if ev == want:
                return True, got
    return False, got


def center(layout, widx):
    rects = dict(place(normalize_layout(layout), 60))
    x, y, w, h = rects[widx]
    return x + w // 2, y + h // 2


try:
    check("idle: stock renderer is running", wait_for(lambda: os.path.exists(MARK) and os.path.exists(APP)))
    check("idle: t1mux is not connected to the hardware", hw("status").startswith("connected=0"))

    LA = [{"type": "label", "text": "APP A", "w": 200},
          {"type": "button", "id": "a1", "text": "ONE", "color": "orange"},
          {"type": "slider", "id": "s", "text": "LEVEL", "value": 50, "w": 400, "color": "blue"},
          {"type": "button", "id": "a2", "text": "TWO", "color": "green"}]
    A = TouchbarClient(APP)
    A.acquire("A", LA)
    ok, got = events(A, {"event": "acquired"})
    check("A acquires", ok, got)
    check("stock renderer stopped", wait_for(lambda: not os.path.exists(MARK)))
    check("t1mux connected to hardware and drew", wait_for(lambda: hw("status").startswith("connected=1") and "frames=0 " not in hw("status")), hw("status"))
    hw("dump %s/mux-a.png" % OUT)

    x, y = center(LA, 1)
    hw("down 1 %d %d" % (x, y))
    check("button press reaches A", events(A, {"event": "press", "id": "a1"})[0])
    hw("up 1")
    check("button release reaches A", events(A, {"event": "release", "id": "a1"})[0])

    rects = dict(place(normalize_layout(LA), 60))
    sx, sy, sw, sh = rects[2]
    hw("down 2 %d %d" % (sx + sw // 4, sy + 10))
    ok1, g1 = events(A, {"event": "slider", "id": "s", "value": 25}, 2)
    hw("move 2 %d %d" % (sx + 3 * sw // 4, sy + 10))
    ok2, g2 = events(A, {"event": "slider", "id": "s", "value": 75}, 2)
    hw("up 2")
    check("slider drag reaches A (25 then 75)", ok1 and ok2, (g1 + g2)[-3:])

    hw("down 3 %d %d" % (SYS_W + 1, 5))                      # empty space just right of BACK: nothing happens
    hw("up 3")
    check("touch on empty space does nothing", not any(e.get("event") == "press" for e in events(A, None, 0.6)[1]))

    LB = [{"type": "label", "text": "APP B", "w": 200}, {"type": "button", "id": "b1", "text": "BEE", "color": "purple"}]
    B = TouchbarClient(APP)
    B.acquire("B", LB)
    check("B acquires", events(B, {"event": "acquired"})[0])
    check("A is suspended", events(A, {"event": "suspended"})[0])
    hw("dump %s/mux-b.png" % OUT)
    x, y = center(LB, 1)
    hw("down 4 %d %d" % (x, y))
    check("press goes to B", events(B, {"event": "press", "id": "b1"})[0])
    hw("up 4")
    check("A got nothing while suspended", not any(e.get("event") == "press" for e in events(A, None, 0.5)[1]))
    B.release()
    check("A resumed after B releases", events(A, {"event": "resumed"})[0])

    hw("down 5 20 30")                                       # inside BACK
    check("BACK dismisses A", events(A, {"event": "dismissed"})[0])
    hw("up 5")
    check("stock renderer is back after BACK", wait_for(lambda: os.path.exists(MARK)))
    check("t1mux disconnected from hardware", wait_for(lambda: hw("status").startswith("connected=0")))

    A.acquire("A2", LA)
    check("A can acquire again", events(A, {"event": "acquired"})[0])
    check("stock renderer stopped again", wait_for(lambda: not os.path.exists(MARK)))
    A.close()                                                # crash / exit without release
    check("stock renderer returns when the holder disappears", wait_for(lambda: os.path.exists(MARK)))

    LM = [{"type": "key", "key": "esc", "text": "ESC", "w": 120},
          {"type": "bar", "text": "CPU 40%", "value": 40, "color": "green", "w": 285},
          {"type": "bar", "text": "BAT 10%", "value": 10, "color": "red", "w": 285}]
    M = TouchbarClient(APP)
    M.acquire("M", LM)
    check("monitor layout (key + bars) acquires", events(M, {"event": "acquired"})[0])
    check("hardware connected for monitor", wait_for(lambda: hw("status").startswith("connected=1")))
    x, y = center(LM, 0)
    hw("down 6 %d %d" % (x, y))
    check("ESC key widget taps Esc (code 1) in the hardware", wait_for(lambda: hw("status").endswith("taps=1")), hw("status"))
    hw("up 6")
    check("key widget sends the app no event", not any(e.get("event") in ("press", "release") for e in events(M, None, 0.5)[1]))
    x, y = center(LM, 1)
    hw("down 7 %d %d" % (x, y))
    hw("up 7")
    check("tapping a bar does nothing", not any(e.get("event") for e in events(M, None, 0.5)[1]) and hw("status").endswith("taps=1"))
    M.update([dict(w, value=70) if w["type"] == "bar" else w for w in LM])
    time.sleep(0.4)
    hw("dump %s/mux-monitor.png" % OUT)
    M.close()
    check("stock renderer returns after monitor exits", wait_for(lambda: os.path.exists(MARK)))

    C = TouchbarClient(APP)
    C.acquire("C", [{"type": "button", "text": "NO ID"}])
    ok, got = events(C, {"event": "error"}, 2)
    check("invalid layout is refused with an error", any(e.get("event") == "error" for e in got), got)
    check("refused layout does not take the Touch Bar", os.path.exists(MARK))
    C.close()
    B.close()
finally:
    mux.terminate()
    try:
        mux.wait(5)
    except subprocess.TimeoutExpired:
        mux.kill()
    fake.stdin.write("quit\n")
    fake.stdin.flush()
    time.sleep(0.2)
    fake.kill()

check("t1mux removed the stock renderer on exit", not os.path.exists(MARK))
check("t1mux removed its socket on exit", not os.path.exists(APP))
print("%d/%d passed" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
