#!/usr/bin/env python3
"""End-to-end test of t1mux against a fake hardware service and a dummy "stock renderer". Touches nothing real.
Run:  python3 t1mux-test.py [outdir]     (writes frame PNGs to outdir, default /tmp)"""
import os
import socket
import subprocess
import sys
import tempfile
import time
import zlib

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

    D = TouchbarClient(APP)
    surface = D.acquire_canvas("D")
    check("canvas: size is the bar without BACK", (surface.width, surface.height) == (2170 - SYS_W, 60), (surface.width, surface.height))
    check("canvas: hardware connected", wait_for(lambda: hw("status").startswith("connected=1")))
    i = surface.take()
    surface.buffers[i][:] = bytes((0, 0, 255, 0)) * (surface.width * surface.height)       # red
    surface.submit(i)
    check("canvas: buffer comes back after it is shown", events(D, {"event": "free", "buffer": i})[0])
    time.sleep(0.3)
    hw("dump %s/mux-canvas.png" % OUT)
    with open("%s/mux-canvas.png" % OUT, "rb") as f:
        data = f.read()
    at = data.index(b"IDAT")
    rows = zlib.decompress(data[at + 4:at + 4 + int.from_bytes(data[at - 4:at], "big")])
    pixel = lambda x, y: tuple(rows[y * (1 + 2170 * 3) + 1 + x * 3:][:3])
    check("canvas: the frame is right of BACK", pixel(SYS_W, 30) == (255, 0, 0) and pixel(2169, 59) == (255, 0, 0),
          (pixel(SYS_W, 30), pixel(2169, 59)))
    check("canvas: BACK is still drawn by t1mux", pixel(5, 5) != (255, 0, 0), pixel(5, 5))
    hw("down 8 %d 20" % (SYS_W + 300))
    check("canvas: touch down", events(D, {"event": "touch", "phase": "down", "slot": 8, "x": 300, "y": 20})[0])
    hw("move 8 %d 25" % (SYS_W + 400))
    check("canvas: touch move", events(D, {"event": "touch", "phase": "move", "slot": 8, "x": 400, "y": 25})[0])
    hw("up 8")
    check("canvas: touch up", events(D, {"event": "touch", "phase": "up", "slot": 8, "x": 400, "y": 25})[0])

    E = TouchbarClient(APP)
    E.acquire("E", LB)
    check("canvas: suspended by a newer app", events(D, {"event": "suspended"})[0])
    i = surface.take()
    surface.submit(i)
    check("canvas: a hidden app gets its buffer back", events(D, {"event": "free", "buffer": i})[0])
    E.release()
    check("canvas: resumed", events(D, {"event": "resumed"})[0])

    D._send({"op": "frame", "buffer": 7})
    check("canvas: a bad buffer number is refused", any(e.get("event") == "error" for e in events(D, None, 0.6)[1]))
    r, w = os.pipe()
    socket.send_fds(D.sock, [b'{"op":"buffers"}'], [r])
    check("canvas: a pipe is refused as a buffer", any(e.get("event") == "error" for e in events(D, None, 0.6)[1]))
    small = os.memfd_create("small")
    socket.send_fds(D.sock, [b'{"op":"buffers"}'], [small])
    check("canvas: a too-small buffer is refused", any(e.get("event") == "error" for e in events(D, None, 0.6)[1]))
    for fd in (r, w, small):
        os.close(fd)
    hw("down 9 20 30")
    check("canvas: BACK dismisses it", events(D, {"event": "dismissed"})[0])
    hw("up 9")
    D.close()
    E.close()
    check("canvas: stock renderer returns", wait_for(lambda: os.path.exists(MARK)))

    T, U = TouchbarClient(APP), TouchbarClient(APP)
    T.acquire("T", LB, {"colors": {"back": "#ff0000"}})
    events(T, {"event": "acquired"})
    U.acquire_canvas("U")
    time.sleep(0.4)
    hw("dump %s/mux-inherit.png" % OUT)
    with open("%s/mux-inherit.png" % OUT, "rb") as f:
        data = f.read()
    at = data.index(b"IDAT")
    rows = zlib.decompress(data[at + 4:at + 4 + int.from_bytes(data[at - 4:at], "big")])
    back = tuple(rows[5 * (1 + 2170 * 3) + 1 + 5 * 3:][:3])
    check("theme: an app without one takes the BACK style of the holder below", back == (255, 0, 0), back)
    U.close()
    T.close()
    check("theme: stock renderer returns", wait_for(lambda: os.path.exists(MARK)))

    # the apps in apps/ start, draw, take a touch and leave on BACK
    try:
        import cairo, gi                                     # noqa: F401,E401
        have_cairo = True
    except ImportError:
        have_cairo = False
        print("SKIP  apps: no cairo or gi")
    for name in ("t1mux-touch.py", "t1mux-stocks.py", "t1mux-system.py") if have_cairo else ():
        before = int(hw("status").split("frames=")[1].split()[0])
        app = subprocess.Popen([sys.executable, os.path.join(HERE, "apps", name)], env=dict(env, T1MUX_SOCKET=APP))
        drew = wait_for(lambda: hw("status").startswith("connected=1") and int(hw("status").split("frames=")[1].split()[0]) > before + 1)
        check("app %s: draws" % name, drew, hw("status"))
        hw("down 12 1500 30")
        time.sleep(0.2)
        hw("move 12 1600 30")
        time.sleep(0.3)
        hw("dump %s/app-%s.png" % (OUT, name[6:-3]))
        hw("up 12")
        time.sleep(0.2)
        check("app %s: still running after a touch" % name, app.poll() is None)
        hw("down 13 20 30")
        hw("up 13")
        check("app %s: BACK ends it cleanly" % name, wait_for(lambda: app.poll() is not None) and app.returncode == 0, app.returncode)
        if app.poll() is None:
            app.kill()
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
