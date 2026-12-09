#!/usr/bin/env python3
"""Demo app for t1mux: takes the Touch Bar, shows HELLO / COUNT / a slider / DONE, gives it back on DONE.
Run it twice in two terminals to see the stacking: the newer one is shown; when it finishes, the older returns."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
from t1mux_client import TouchbarClient

name = sys.argv[1] if len(sys.argv) > 1 else "DEMO"
state = {"msg": name, "count": 0, "level": 40}


def layout():
    return [{"type": "label", "text": state["msg"], "w": 330},
            {"type": "button", "id": "hello", "text": "HELLO", "color": "orange"},
            {"type": "button", "id": "count", "text": "COUNT %d" % state["count"], "color": "green"},
            {"type": "slider", "id": "level", "text": "LEVEL", "value": state["level"], "w": 480, "color": "blue"},
            {"type": "button", "id": "done", "text": "DONE", "color": "red"}]


tb = TouchbarClient()
tb.acquire(name, layout())
try:
    while True:
        ev = tb.next_event()
        kind = ev.get("event")
        print(ev, flush=True)
        if kind == "press":
            if ev["id"] == "hello":
                state["msg"] = "HELLO FROM " + name
            elif ev["id"] == "count":
                state["count"] += 1
            elif ev["id"] == "done":
                tb.release()
                break
            tb.update(layout())
        elif kind == "slider":
            state["level"] = ev["value"]
            state["msg"] = "LEVEL %d" % ev["value"]
            tb.update(layout())
        elif kind == "dismissed":
            print("dismissed with the BACK button; exiting")
            break
        elif kind == "resumed":
            tb.update(layout())
except (EOFError, KeyboardInterrupt):
    pass
