#!/usr/bin/env python3
"""App launcher for the Touch Bar: tap an app to start it on top. When it ends (DONE, BACK or Ctrl-C) you are back here.
Tap BACK on the launcher itself to return to the stock controls."""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, HERE)
from t1mux_client import run

APPS = [("monitor", "MONITOR", "green"), ("timer", "TIMER", "orange"), ("controls", "CONTROLS", "blue"),
        ("clock", "CLOCK", "purple")]
procs = {}


def layout():
    return [{"type": "key", "key": "esc", "text": "ESC", "w": 120}] + \
           [{"type": "button", "id": n, "text": t, "color": c, "w": 260} for n, t, c in APPS]


def on_event(ev):
    if ev.get("event") == "press" and ev["id"] in dict((a[0], 1) for a in APPS):
        n = ev["id"]
        p = procs.get(n)
        if p is None or p.poll() is not None:
            procs[n] = subprocess.Popen([sys.executable, os.path.join(HERE, "t1mux-%s.py" % n)])
    return False


try:
    run("Launcher", layout, on_event)
finally:
    for p in procs.values():
        if p.poll() is None:
            p.terminate()
