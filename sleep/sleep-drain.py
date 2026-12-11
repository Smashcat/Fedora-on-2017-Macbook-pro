#!/usr/bin/env python3
"""Measure how much the battery drains while the laptop is asleep.

  sleep-drain.py log [seconds]    run in the background; appends a row every `seconds` (default 10) to
                                  ~/sleep-tests/drain.csv. While the machine is suspended nothing runs, so a
                                  jump between two rows that is longer in CLOCK_BOOTTIME than in CLOCK_MONOTONIC
                                  is a sleep.
  sleep-drain.py report [file]    list each sleep found: when, how long, battery used and %/hour.

Read-only apart from the log file. The battery is read from /sys/class/power_supply/BAT0.
"""
import os
import sys
import time

BAT = "/sys/class/power_supply/BAT0"
AC = "/sys/class/power_supply/ADP1/online"
DEFAULT_LOG = os.path.expanduser("~/sleep-tests/drain.csv")
HEADER = "realtime,boottime,monotonic,ac,status,charge_now_uah,charge_full_uah,capacity_pct"
MIN_SLEEP = 120.0          # seconds of suspended time that count as a sleep


def read(path, default=""):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return default


def row():
    return "%.1f,%.1f,%.1f,%s,%s,%s,%s,%s" % (
        time.time(), time.clock_gettime(time.CLOCK_BOOTTIME), time.monotonic(),
        read(AC, "?"), read(BAT + "/status", "?"), read(BAT + "/charge_now", "0"),
        read(BAT + "/charge_full", "0"), read(BAT + "/capacity", "0"))


def log(interval, path=DEFAULT_LOG):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    new = not os.path.exists(path) or os.path.getsize(path) == 0
    with open(path, "a", buffering=1) as f:
        if new:
            f.write(HEADER + "\n")
        f.write("# start %s\n" % time.strftime("%F %T"))
        while True:
            f.write(row() + "\n")
            time.sleep(interval)


def parse(path):
    rows = []
    with open(path) as f:
        for line in f:
            if line.startswith(("#", "realtime")) or not line.strip():
                continue
            p = line.strip().split(",")
            try:
                rows.append({"rt": float(p[0]), "bt": float(p[1]), "mono": float(p[2]), "ac": p[3], "status": p[4],
                             "charge": int(p[5]), "full": int(p[6]), "pct": int(p[7])})
            except (ValueError, IndexError):
                continue
    return rows


def episodes(rows):
    out = []
    for a, b in zip(rows, rows[1:]):
        asleep = (b["bt"] - a["bt"]) - (b["mono"] - a["mono"])
        if asleep < MIN_SLEEP:
            continue
        awake = (b["mono"] - a["mono"])
        used = a["charge"] - b["charge"]
        hours = asleep / 3600.0
        pct = 100.0 * used / a["full"] if a["full"] else 0.0
        out.append({"start": a["rt"], "end": b["rt"], "asleep": asleep, "awake_gap": awake, "used": used, "pct": pct,
                    "per_hour": pct / hours if hours else 0.0, "ac": a["ac"] == "1" or b["ac"] == "1",
                    "p0": a["pct"], "p1": b["pct"]})
    return out


def report(path):
    rows = parse(path)
    if len(rows) < 2:
        print("not enough rows in %s" % path)
        return
    eps = episodes(rows)
    if not eps:
        print("no sleep found in %d rows (%s to %s)" % (len(rows), time.strftime("%F %T", time.localtime(rows[0]["rt"])),
                                                         time.strftime("%F %T", time.localtime(rows[-1]["rt"]))))
        return
    print("%-19s %-19s %8s %8s %8s %7s  %s" % ("went to sleep", "woke", "asleep", "used", "% full", "%/hour", "notes"))
    tot_s = tot_pct = 0.0
    for e in eps:
        notes = []
        if e["ac"]:
            notes.append("ON AC: ignore")
        if e["awake_gap"] > 60:
            notes.append("%.0fs awake time inside the gap" % e["awake_gap"])
        print("%-19s %-19s %7.2fh %6.0fmAh %7.2f%% %6.2f%%  %s" % (
            time.strftime("%F %T", time.localtime(e["start"])), time.strftime("%F %T", time.localtime(e["end"])),
            e["asleep"] / 3600.0, e["used"] / 1000.0, e["pct"], e["per_hour"], "; ".join(notes)))
        if not e["ac"]:
            tot_s += e["asleep"]
            tot_pct += e["pct"]
    if tot_s:
        print("\nbattery-only total: %.2f h asleep, %.2f%% of a full battery used, %.2f%%/hour"
              % (tot_s / 3600.0, tot_pct, tot_pct / (tot_s / 3600.0)))
        print("(each end can include up to one log interval of awake time, so very short sleeps are rough)")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "log":
        log(float(sys.argv[2]) if len(sys.argv) > 2 else 10.0)
    elif cmd == "report":
        report(sys.argv[2] if len(sys.argv) > 2 else DEFAULT_LOG)
    else:
        print(__doc__)
        sys.exit(1)
