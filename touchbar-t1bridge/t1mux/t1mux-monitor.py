#!/usr/bin/env python3
"""System monitor for the Touch Bar, built on t1mux: ESC key, then scales for CPU %, memory %, CPU temp,
GPU temp, fan speed and battery. Updates once a second. Tap BACK (far left) for the stock controls, or Ctrl-C.
Bars turn yellow, then red, as values get high (battery: as it gets low)."""
import glob
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
from t1mux_client import TouchbarClient


def read(path, default=None):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return default


def hwmon(name):
    for d in glob.glob("/sys/class/hwmon/hwmon*"):
        if read(d + "/name") == name:
            return d
    return None


def temp_of(driver, label=None):
    d = hwmon(driver)
    if not d:
        return None
    for lf in sorted(glob.glob(d + "/temp*_label")):
        if label is None or read(lf) == label:
            v = read(lf.replace("_label", "_input"))
            if v is not None:
                return int(v) / 1000
    return None


def cpu_times():
    f = [int(x) for x in read("/proc/stat").splitlines()[0].split()[1:]]
    return f[3] + f[4], sum(f[:8])                 # idle + iowait, total


def mem_percent():
    m = {}
    for line in read("/proc/meminfo").splitlines():
        k, v = line.split(":")
        m[k] = int(v.split()[0])
    return 100 - 100 * m["MemAvailable"] // m["MemTotal"]


def fan_rpm():
    d = hwmon("applesmc")
    if not d:
        return None, None
    vals = [(int(read(d + "/fan%d_input" % i, 0)), int(read(d + "/fan%d_max" % i, 0))) for i in (1, 2)
            if read(d + "/fan%d_input" % i) is not None]
    if not vals:
        return None, None
    return max(v for v, _ in vals), max(m for _, m in vals) or 6000


def level(pct, invert=False):
    if invert:
        pct = 100 - pct
    return "red" if pct >= 85 else "yellow" if pct >= 65 else "green"


def bar(text, pct, invert=False):
    pct = max(0, min(100, int(pct)))
    return {"type": "bar", "text": text, "value": pct, "color": level(pct, invert), "w": 285}


prev = cpu_times()


def build():
    global prev
    now = cpu_times()
    di, dt = now[0] - prev[0], now[1] - prev[1]
    prev = now
    cpu = 100 * (dt - di) // dt if dt else 0
    widgets = [{"type": "key", "key": "esc", "text": "ESC", "w": 120},
               bar("CPU %d%%" % cpu, cpu), bar("MEM %d%%" % mem_percent(), mem_percent())]
    t = temp_of("coretemp", "Package id 0") or temp_of("coretemp")
    if t is not None:
        widgets.append(bar("CPU %dC" % t, (t - 30) * 100 / 70))              # scale 30C..100C
    g = temp_of("amdgpu")
    if g is not None:
        widgets.append(bar("GPU %dC" % g, (g - 30) * 100 / 70))
    rpm, top = fan_rpm()
    if rpm is not None:
        widgets.append(bar("FAN %d" % rpm, 100 * rpm / top))
    cap = read("/sys/class/power_supply/BAT0/capacity")
    if cap is not None:
        st = read("/sys/class/power_supply/BAT0/status", "")
        widgets.append(bar("BAT %s%%%s" % (cap, "+" if st == "Charging" else ""), int(cap), invert=True))
    return widgets


def main():
    tb = TouchbarClient()
    tb.acquire("Monitor", build())
    next_t = time.monotonic() + 1
    try:
        while True:
            ev = tb.next_event(timeout=max(0, next_t - time.monotonic()))
            if ev:
                if ev.get("event") == "dismissed":
                    print("dismissed with BACK")
                    return
                if ev.get("event") == "resumed":
                    tb.update(build())
            if time.monotonic() >= next_t:
                next_t += 1
                tb.update(build())
    except (EOFError, KeyboardInterrupt, BrokenPipeError):
        pass
    finally:
        try:
            tb.release()
        except OSError:
            pass


if __name__ == "__main__":
    if "--print" in sys.argv:                                  # no Touch Bar needed: show what it would display
        build()
        time.sleep(0.5)
        for w in build():
            print(w["text"], w.get("value", ""), w.get("color", ""))
    else:
        main()
