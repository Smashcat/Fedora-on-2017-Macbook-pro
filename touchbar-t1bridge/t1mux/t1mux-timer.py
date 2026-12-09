#!/usr/bin/env python3
"""Timer for the Touch Bar: countdown with presets and -/+ one minute, or a stopwatch. Sends a notification at zero."""
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
from t1mux_client import run

s = {"mode": "down", "set": 300, "left": 300.0, "up": 0.0, "running": False, "t0": 0.0, "done": False}


def now_value():
    if not s["running"]:
        return s["left"] if s["mode"] == "down" else s["up"]
    el = time.monotonic() - s["t0"]
    return max(0.0, s["left"] - el) if s["mode"] == "down" else s["up"] + el


def settle():
    """Fold elapsed time into the stored value (call before changing anything)."""
    v = now_value()
    if s["mode"] == "down":
        s["left"] = v
    else:
        s["up"] = v
    s["t0"] = time.monotonic()


def clock(v):
    v = int(v + (0.999 if s["mode"] == "down" else 0))       # a countdown shows 00:01 until it really reaches zero
    return "%02d:%02d" % (v // 60, v % 60) if v < 3600 else "%d:%02d:%02d" % (v // 3600, v // 60 % 60, v % 60)


def layout():
    v = now_value()
    flash = s["done"] and int(time.monotonic() * 2) % 2 == 0
    return [{"type": "key", "key": "esc", "text": "ESC", "w": 120},
            {"type": "button", "id": "time", "text": clock(v), "w": 250, "color": "red" if flash else "blue"},
            {"type": "button", "id": "go", "text": "PAUSE" if s["running"] else "START", "color": "green", "w": 170},
            {"type": "button", "id": "reset", "text": "RESET", "w": 150},
            {"type": "button", "id": "mode", "text": "DOWN" if s["mode"] == "down" else "STOPWATCH", "color": "purple",
             "w": 220}] + ([] if s["mode"] != "down" else [
            {"type": "button", "id": "m1", "text": "-1", "w": 90}, {"type": "button", "id": "p1", "text": "+1", "w": 90},
            {"type": "button", "id": "p5", "text": "5 MIN", "w": 150}, {"type": "button", "id": "p10", "text": "10 MIN", "w": 170},
            {"type": "button", "id": "p25", "text": "25 MIN", "w": 170}])


def on_event(ev):
    if ev.get("event") != "press":
        return False
    b = ev["id"]
    settle()
    if b == "go":
        if s["done"]:
            s["done"], s["left"] = False, float(s["set"])
        s["running"] = not s["running"]
        s["t0"] = time.monotonic()
    elif b == "reset":
        s["running"], s["done"], s["left"], s["up"] = False, False, float(s["set"]), 0.0
    elif b == "mode":
        s["mode"] = "up" if s["mode"] == "down" else "down"
        s["running"], s["done"] = False, False
    elif b in ("m1", "p1", "p5", "p10", "p25") and s["mode"] == "down":
        if b in ("m1", "p1"):
            s["set"] = max(60, s["set"] + (60 if b == "p1" else -60))
        else:
            s["set"] = int(b[1:]) * 60
        s["left"], s["running"], s["done"] = float(s["set"]), False, False
    return True


def tick():
    if s["mode"] == "down" and s["running"] and now_value() <= 0 and not s["done"]:
        s["running"], s["done"], s["left"] = False, True, 0.0
        try:
            subprocess.Popen(["notify-send", "-u", "critical", "Timer finished", clock(s["set"])],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            pass
    return s["running"] or s["done"]


if __name__ == "__main__":
    run("Timer", layout, on_event, tick, interval=0.5)
