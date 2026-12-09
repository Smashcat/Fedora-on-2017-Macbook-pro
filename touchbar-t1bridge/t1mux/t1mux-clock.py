#!/usr/bin/env python3
"""Clock for the Touch Bar: time with seconds, the date, and battery."""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
from t1mux_client import run


def battery():
    try:
        with open("/sys/class/power_supply/BAT0/capacity") as f:
            cap = int(f.read())
        with open("/sys/class/power_supply/BAT0/status") as f:
            st = f.read().strip()
        return cap, st == "Charging"
    except (OSError, ValueError):
        return None, False


def layout():
    t = time.localtime()
    out = [{"type": "key", "key": "esc", "text": "ESC", "w": 120},
           {"type": "button", "id": "t", "text": time.strftime("%H:%M:%S", t), "w": 270, "color": "blue"},
           {"type": "label", "text": time.strftime("%a %d %b %Y", t), "w": 420}]
    cap, chg = battery()
    if cap is not None:
        out.append({"type": "bar", "text": "BAT %d%%%s" % (cap, "+" if chg else ""), "value": cap, "w": 285,
                    "color": "red" if cap < 15 else "yellow" if cap < 35 else "green"})
    return out


if __name__ == "__main__":
    run("Clock", layout, None, lambda: True, interval=1.0)
