#!/usr/bin/env python3
"""Quick controls for the Touch Bar: volume slider, mute, mic mute and Wi-Fi on any desktop, plus night light and
do-not-disturb where the desktop allows them:
  GNOME: night light and do-not-disturb through gsettings.
  KDE Plasma: do-not-disturb (a background helper holds a notification inhibit); no night-light button, because
              Plasma gives scripts no reliable way to switch it.
  other desktops: neither button."""
import os
import signal
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
from t1mux_client import run

NIGHT = ["org.gnome.settings-daemon.plugins.color", "night-light-enabled"]
BANNERS = ["org.gnome.desktop.notifications", "show-banners"]


def sh(*cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=2).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def detect_desktop():
    names = (os.environ.get("XDG_CURRENT_DESKTOP", "") + ":" + os.environ.get("XDG_SESSION_DESKTOP", "")).upper()
    if "KDE" in names or "PLASMA" in names:
        return "kde"
    if "GNOME" in names:
        return "gnome"
    running = sh("ps", "-u", str(os.getuid()), "-o", "comm=")          # the service environment may lack the variables
    if "plasmashell" in running:
        return "kde"
    return "gnome" if "gnome-shell" in running else "other"


DESKTOP = detect_desktop()
DND_PID = os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/tmp"), "t1mux-dnd.pid")


def dnd_helper_pid():
    try:
        with open(DND_PID) as f:
            pid = int(f.read())
        os.kill(pid, 0)
        return pid
    except (OSError, ValueError):
        return None


def hold_dnd():
    """Helper process: holds a freedesktop notification inhibit (Plasma's do-not-disturb) until it is told to stop."""
    import dbus
    iface = dbus.Interface(dbus.SessionBus().get_object("org.freedesktop.Notifications", "/org/freedesktop/Notifications"),
                           "org.freedesktop.Notifications")
    iface.Inhibit("t1mux", "Do not disturb (Touch Bar)", {})
    with open(DND_PID, "w") as f:
        f.write(str(os.getpid()))
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    while True:
        time.sleep(3600)


def kde_dnd_set(on):
    pid = dnd_helper_pid()
    if on and pid is None:
        subprocess.Popen([sys.executable, os.path.realpath(__file__), "--hold-dnd"], start_new_session=True,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(0.4)
    elif not on and pid is not None:
        os.kill(pid, signal.SIGTERM)
        time.sleep(0.2)


def volume(src=False):
    out = sh("wpctl", "get-volume", "@DEFAULT_AUDIO_%s@" % ("SOURCE" if src else "SINK")).split()
    try:
        return round(float(out[1]) * 100), "[MUTED]" in out
    except (IndexError, ValueError):
        return 0, False


s = {}


def refresh():
    old = dict(s)
    s["vol"], s["mute"] = volume()
    s["mic"] = volume(True)[1]
    s["wifi"] = sh("nmcli", "radio", "wifi") == "enabled"
    if DESKTOP == "gnome":
        s["night"] = sh("gsettings", "get", *NIGHT) == "true"
        s["dnd"] = sh("gsettings", "get", *BANNERS) == "false"
    elif DESKTOP == "kde":
        s["dnd"] = dnd_helper_pid() is not None
    return s != old


def layout():
    def tog(i, text, on, color="green"):
        return {"type": "button", "id": i, "text": text, "color": color if on else None, "w": 240}
    return [{"type": "key", "key": "esc", "text": "ESC", "w": 120},
            {"type": "slider", "id": "vol", "text": "VOLUME", "value": min(100, s["vol"]), "w": 520, "color": "red" if s["mute"] else "blue"},
            tog("mute", "MUTED" if s["mute"] else "MUTE", s["mute"], "red"),
            tog("mic", "MIC OFF" if s["mic"] else "MIC ON", s["mic"], "red"),
            tog("wifi", "WIFI ON" if s["wifi"] else "WIFI OFF", s["wifi"]),
            ] + ([tog("night", "NIGHT", s["night"], "orange")] if DESKTOP == "gnome" else []) +            ([tog("dnd", "NO ALERTS" if s["dnd"] else "ALERTS", s["dnd"], "purple")] if DESKTOP in ("gnome", "kde") else [])


def on_event(ev):
    k, i = ev.get("event"), ev.get("id")
    if k == "slider" and i == "vol":
        sh("wpctl", "set-volume", "--limit", "1.0", "@DEFAULT_AUDIO_SINK@", "%d%%" % ev["value"])
        s["vol"] = ev["value"]
        return False                                   # the slider is already showing the new value
    if k != "press":
        return False
    if i == "mute":
        sh("wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "toggle")
    elif i == "mic":
        sh("wpctl", "set-mute", "@DEFAULT_AUDIO_SOURCE@", "toggle")
    elif i == "wifi":
        sh("nmcli", "radio", "wifi", "off" if s["wifi"] else "on")
    elif i == "night" and DESKTOP == "gnome":
        sh("gsettings", "set", *NIGHT, "false" if s["night"] else "true")
    elif i == "dnd" and DESKTOP == "gnome":
        sh("gsettings", "set", *BANNERS, "true" if s["dnd"] else "false")
    elif i == "dnd" and DESKTOP == "kde":
        kde_dnd_set(not s["dnd"])
    refresh()
    return True


if __name__ == "__main__":
    if "--hold-dnd" in sys.argv:
        hold_dnd()
    refresh()
    run("Controls", layout, on_event, refresh, interval=2.0)
