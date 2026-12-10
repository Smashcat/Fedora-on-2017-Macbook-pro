"""Data sources for TouchDeck bars, sliders and labels: where a widget's number comes from.

A widget gets one with "source". It is either the name of a built-in, or an object that names exactly one of:

    "source": "cpu"                                         built-in (see BUILTINS)
    "source": {"command": "cat /run/user/1000/kps"}         run it about once a second; it prints a number
    "source": {"file": "~/.cache/kps"}                      read a number from a file
    "source": {"push": "keys"}                              any program sets it:  touchdeck-set keys 42

and may add "min" and "max" (the raw number that fills 0% and 100%; built-ins have their own) and "interval"
(seconds between runs of a command or reads of a file; default 1). Text can use {value} (the percentage, 0 to 100)
and {raw} (the number as measured, with the unit where there is one) wherever the widget shows text:

    {"type": "bar", "text": "KEYS {raw}/s", "source": {"push": "keys", "max": 15}}

On a slider the source is where the handle sits; moving it runs the slider's "run" command, or, for the built-ins that
can be set (volume, mic, brightness, kbd_backlight, media_position), changes that setting directly.
"""
import glob
import json
import os
import re
import shlex
import subprocess
import threading
import time
from collections import namedtuple
from concurrent.futures import ThreadPoolExecutor

Reading = namedtuple("Reading", "pct raw shown")
NUMBER = re.compile(r"-?\d+(?:\.\d+)?")
SYS = "/sys/class"


def _read(path, default=None):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return default


def _num(text):
    m = NUMBER.search(text or "")
    return float(m.group()) if m else None


def _hwmon(name):
    for d in glob.glob(SYS + "/hwmon/hwmon*"):
        if _read(d + "/name") == name:
            return d
    return None


def _temp(driver, label=None):
    d = _hwmon(driver)
    if not d:
        return None
    for lf in sorted(glob.glob(d + "/temp*_label")):
        if label is None or _read(lf) == label:
            v = _read(lf.replace("_label", "_input"))
            if v is not None:
                return int(v) / 1000
    v = _read(d + "/temp1_input")
    return int(v) / 1000 if v is not None else None


def _meminfo():
    m = {}
    for line in (_read("/proc/meminfo", "") or "").splitlines():
        k, _, v = line.partition(":")
        if v:
            m[k] = int(v.split()[0])
    return m


def _fan_max():
    d = _hwmon("applesmc")
    return float(_read(d + "/fan1_max", 6000) or 6000) if d else 6000.0


def _backlight():
    for d in sorted(glob.glob(SYS + "/backlight/*")):
        cur, top = _read(d + "/brightness"), _read(d + "/max_brightness")
        if cur and top:
            return "backlight", os.path.basename(d), float(cur), float(top)
    return None


def _kbd_led():
    for d in sorted(glob.glob(SYS + "/leds/*kbd_backlight*")):
        cur, top = _read(d + "/brightness"), _read(d + "/max_brightness")
        if cur and top:
            return "leds", os.path.basename(d), float(cur), float(top)
    return None


def _session_path():
    """The D-Bus object of this user's graphical login session (logind lets it set brightness without root)."""
    try:                       # the graphical session; XDG_SESSION_ID in a user service can be some other login
        sid = subprocess.run(["loginctl", "show-user", str(os.getuid()), "-p", "Display", "--value"],
                             capture_output=True, text=True, timeout=3).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        sid = ""
    sid = sid or os.environ.get("XDG_SESSION_ID", "")
    if not sid:
        return "/org/freedesktop/login1/session/auto"
    esc = "".join(c if (c.isalnum() and not (i == 0 and c.isdigit())) else "_%02x" % ord(c) for i, c in enumerate(sid))
    return "/org/freedesktop/login1/session/" + esc


def _wpctl_volume(target):
    out = subprocess.run(["wpctl", "get-volume", target], capture_output=True, text=True, timeout=3).stdout
    v = _num(out)
    return None if v is None else (0.0 if "MUTED" in out else v * 100)


def _busctl(*args):
    return subprocess.run(["busctl", "--user", "--no-pager"] + list(args), capture_output=True, text=True, timeout=3)


def _mpris_player():
    """(bus name, status) of the player to follow: one that is playing, else one that is paused."""
    names = [l.split()[0] for l in _busctl("--no-legend", "list").stdout.splitlines() if l.startswith("org.mpris.MediaPlayer2.")]
    best = None
    for n in names:
        out = _busctl("--json=short", "get-property", n, "/org/mpris/MediaPlayer2", "org.mpris.MediaPlayer2.Player", "PlaybackStatus").stdout
        try:
            status = json.loads(out)["data"]
        except (ValueError, KeyError):
            continue
        if status == "Playing":
            return n, status
        if status == "Paused" and best is None:
            best = (n, status)
    return best


def _mpris_info():
    """(player, track id, length in microseconds, position in microseconds), or None when nothing is loaded."""
    found = _mpris_player()
    if not found:
        return None
    n = found[0]
    meta = json.loads(_busctl("--json=short", "get-property", n, "/org/mpris/MediaPlayer2", "org.mpris.MediaPlayer2.Player", "Metadata").stdout)["data"]
    pos = json.loads(_busctl("--json=short", "get-property", n, "/org/mpris/MediaPlayer2", "org.mpris.MediaPlayer2.Player", "Position").stdout)["data"]
    length = meta.get("mpris:length", {}).get("data")
    track = meta.get("mpris:trackid", {}).get("data")
    return (n, track, length, pos) if length else None


# name -> (label, low, high (number or function), shown, unit)
BUILTINS = {
    "cpu": ("CPU load", 0, 100, "%d", "%"),
    "memory": ("Memory used", 0, 100, "%d", "%"),
    "swap": ("Swap used", 0, 100, "%d", "%"),
    "battery": ("Battery charge", 0, 100, "%d", "%"),
    "cpu_temp": ("CPU temperature", 30, 100, "%d", "°C"),
    "gpu_temp": ("GPU temperature", 30, 100, "%d", "°C"),
    "fan": ("Fan speed", 0, _fan_max, "%d", " rpm"),
    "net_down": ("Network download", 0, 12_500_000, "%.1f", " MB/s"),
    "net_up": ("Network upload", 0, 12_500_000, "%.1f", " MB/s"),
    "volume": ("Speaker volume", 0, 100, "%d", "%"),
    "mic": ("Microphone volume", 0, 100, "%d", "%"),
    "brightness": ("Screen brightness", 0, 100, "%d", "%"),
    "kbd_backlight": ("Keyboard backlight", 0, 100, "%d", "%"),
    "media_position": ("Playing track position", 0, 100, "%d", "%"),
}
SETTABLE = ("volume", "mic", "brightness", "kbd_backlight", "media_position")
SLOW = ("volume", "mic", "media_position")          # these run a program, so they are read in the background


def check_source(src):
    """Raise ValueError if a widget's "source" is not usable."""
    if isinstance(src, str):
        if src not in BUILTINS:
            raise ValueError("unknown source %r; the built-ins are: %s" % (src, ", ".join(BUILTINS)))
        return
    if not isinstance(src, dict):
        raise ValueError("source must be a name or an object")
    kinds = [k for k in ("name", "command", "file", "push") if k in src]
    if len(kinds) != 1:
        raise ValueError("source needs exactly one of name, command, file or push")
    kind = kinds[0]
    if not isinstance(src[kind], str) or not src[kind].strip():
        raise ValueError("source %s must be text" % kind)
    if kind == "name" and src["name"] not in BUILTINS:
        raise ValueError("unknown source %r" % src["name"])
    if kind == "command":
        try:
            if not shlex.split(src["command"]):
                raise ValueError("the source command is empty")
        except ValueError as e:
            raise ValueError("cannot read the source command: %s" % e)
    if kind == "push" and len(src["push"]) > 40:
        raise ValueError("push names are at most 40 characters")
    for k in ("min", "max", "interval"):
        if k in src and (isinstance(src[k], bool) or not isinstance(src[k], (int, float))):
            raise ValueError("source %s must be a number" % k)
    if "min" in src and "max" in src and src["max"] <= src["min"]:
        raise ValueError("source max must be larger than min")
    if "interval" in src and not 0.2 <= src["interval"] <= 3600:
        raise ValueError("source interval must be between 0.2 and 3600 seconds")


def normalize(src):
    """(kind, key, low, high, interval, shown, unit)"""
    if isinstance(src, str):
        src = {"name": src}
    kind = next(k for k in ("name", "command", "file", "push") if k in src)
    key = src[kind]
    if kind == "name":
        _label, lo, hi, shown, unit = BUILTINS[key]
    else:
        lo, hi, shown, unit = 0, 100, None, ""
    lo = src.get("min", lo)
    hi = src.get("max", hi)
    return kind, key, lo, hi, float(src.get("interval", 1.0)), shown, unit


def can_write(src):
    """True for a built-in that a slider can set directly."""
    return isinstance(src, (str, dict)) and normalize(src)[0] == "name" and normalize(src)[1] in SETTABLE


def fmt_raw(raw, shown=None, unit=""):
    if shown == "%.1f":
        return "%.1f%s" % (raw / 1e6, unit)
    if shown:
        return (shown % (round(raw) if shown == "%d" else raw)) + unit
    return ("%d" % raw if abs(raw - round(raw)) < 0.05 else "%.1f" % raw) + unit


def apply_text(text, reading):
    """Fill {value} and {raw} in a widget's text; with no reading yet they show as dashes."""
    if "{" not in text:
        return text
    if reading is None:
        return text.replace("{value}", "--").replace("{raw}", "--")
    return text.replace("{value}", str(reading.pct)).replace("{raw}", reading.shown)


class Sources:
    """Reads the numbers. sync=True makes commands and the like run in place (for tests); otherwise they run in the
    background and the last answer is used until the next one arrives."""

    def __init__(self, spawn=None, sync=False, clock=time.monotonic):
        self.spawn, self.sync, self.clock = spawn, sync, clock
        self.cache = {}                    # key -> (time of the answer, raw or None)
        self.pending = set()
        self.pushed = {}
        self.lock = threading.Lock()
        self.pool = None if sync else ThreadPoolExecutor(max_workers=3)
        self.cpu_prev = None
        self.net_prev = None
        self.media = None                  # last (player, track id, length) seen, for setting the position

    # ------------------------------------------------------------ reading
    def read(self, src, preview=False):
        """A Reading, or None when there is no number yet. preview=True never runs a command or reads a file,
        so an editor can show a widget without executing what the user is still typing."""
        kind, key, lo, hi, interval, shown, unit = normalize(src)
        hi = hi() if callable(hi) else hi
        if preview and kind != "name":
            raw = lo + (hi - lo) / 2
        elif kind == "name":
            raw = self.builtin(key, interval)
        elif kind == "push":
            raw = self.pushed.get(key)
        elif kind == "file":
            raw = self.cached("file:" + key, interval, lambda: _num(_read(os.path.expanduser(key))))
        else:
            raw = self.cached("cmd:" + key, max(interval, 0.5), lambda: self.run_number(key))
        if raw is None:
            return None
        pct = int(max(0, min(100, round(100 * (raw - lo) / (hi - lo))))) if hi > lo else 0
        return Reading(pct, raw, fmt_raw(raw, shown, unit))

    def push(self, name, value):
        self.pushed[name] = float(value)

    def cached(self, key, interval, fetch):
        now = self.clock()
        stamp, raw = self.cache.get(key, (None, None))
        if stamp is None or now - stamp >= interval:
            if self.sync:
                try:
                    raw = fetch()
                except (OSError, subprocess.SubprocessError, ValueError, KeyError):
                    raw = None
                self.cache[key] = (now, raw)
            elif key not in self.pending:
                self.pending.add(key)
                self.pool.submit(self.refresh, key, fetch)
        return raw

    def refresh(self, key, fetch):
        try:
            raw = fetch()
        except (OSError, subprocess.SubprocessError, ValueError, KeyError):
            raw = None
        with self.lock:
            self.cache[key] = (self.clock(), raw)
            self.pending.discard(key)

    def run_number(self, command):
        out = subprocess.run(shlex.split(command), capture_output=True, text=True, timeout=3, stdin=subprocess.DEVNULL).stdout
        return _num(out)

    def builtin(self, name, interval):
        if name == "cpu":
            f = [int(x) for x in (_read("/proc/stat", "cpu 0 0 0 0 0 0 0 0") or "").splitlines()[0].split()[1:9]]
            now = (f[3] + f[4], sum(f))
            prev, self.cpu_prev = self.cpu_prev, now
            return 100.0 * (1 - (now[0] - prev[0]) / (now[1] - prev[1])) if prev and now[1] > prev[1] else None
        if name in ("memory", "swap"):
            m = _meminfo()
            if name == "memory":
                return 100.0 - 100.0 * m["MemAvailable"] / m["MemTotal"] if m.get("MemTotal") else None
            return 100.0 * (1 - m["SwapFree"] / m["SwapTotal"]) if m.get("SwapTotal") else 0.0
        if name == "battery":
            v = _read("/sys/class/power_supply/BAT0/capacity")
            return float(v) if v is not None else None
        if name == "cpu_temp":
            return _temp("coretemp", "Package id 0") or _temp("coretemp")
        if name == "gpu_temp":
            return _temp("amdgpu")
        if name == "fan":
            d = _hwmon("applesmc")
            v = _read(d + "/fan1_input") if d else None
            return float(v) if v is not None else None
        if name in ("net_down", "net_up"):
            return self.network(name == "net_down")
        if name in ("brightness", "kbd_backlight"):
            dev = _backlight() if name == "brightness" else _kbd_led()
            return 100.0 * dev[2] / dev[3] if dev else None
        if name == "volume":
            return self.cached("volume", interval, lambda: _wpctl_volume("@DEFAULT_AUDIO_SINK@"))
        if name == "mic":
            return self.cached("mic", interval, lambda: _wpctl_volume("@DEFAULT_AUDIO_SOURCE@"))
        if name == "media_position":
            return self.cached("media", max(interval, 0.5), self.media_percent)
        return None

    def network(self, down):
        total = [0, 0]
        for line in (_read("/proc/net/dev", "") or "").splitlines()[2:]:
            iface, _, rest = line.partition(":")
            if iface.strip() != "lo" and rest:
                f = rest.split()
                total[0] += int(f[0])
                total[1] += int(f[8])
        now = (self.clock(), total)
        prev, self.net_prev = self.net_prev, now
        if not prev or now[0] <= prev[0]:
            return None
        return max(0.0, (total[0 if down else 1] - prev[1][0 if down else 1]) / (now[0] - prev[0]))

    def media_percent(self):
        info = _mpris_info()
        self.media = info[:3] if info else None
        return 100.0 * info[3] / info[2] if info else None

    # ------------------------------------------------------------ setting (sliders)
    def can_write(self, src):
        return can_write(src)

    def write(self, src, pct):
        """Set a settable built-in to pct (0 to 100). Returns False if the source cannot be set."""
        if not self.can_write(src):
            return False
        name, pct = normalize(src)[1], max(0, min(100, int(pct)))
        if name in ("volume", "mic"):
            target = "@DEFAULT_AUDIO_SINK@" if name == "volume" else "@DEFAULT_AUDIO_SOURCE@"
            self.spawn(["wpctl", "set-volume", target, "%d%%" % pct])
        elif name in ("brightness", "kbd_backlight"):
            dev = _backlight() if name == "brightness" else _kbd_led()
            if dev:
                value = max(1, round(dev[3] * pct / 100)) if name == "brightness" else round(dev[3] * pct / 100)
                self.spawn(["busctl", "call", "org.freedesktop.login1", _session_path(), "org.freedesktop.login1.Session",
                            "SetBrightness", "ssu", dev[0], dev[1], str(value)])
        elif name == "media_position" and self.media:
            player, track, length = self.media
            self.spawn(["busctl", "--user", "call", player, "/org/mpris/MediaPlayer2", "org.mpris.MediaPlayer2.Player",
                        "SetPosition", "ox", track, str(int(length * pct / 100))])
        return True
