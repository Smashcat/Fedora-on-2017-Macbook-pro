#!/usr/bin/env python3
"""A canvas app for the Touch Bar: graphs of processor load, memory, swap, temperature and network traffic, and how full the disk is.
It redraws once a second. Run it on its own, or open it from a TouchDeck button (see touchdeck_core.py, "app").

Needs python3-cairo and python3-gobject (Pango)."""
import glob
import os
import math
import shutil
import sys
import time

# t1mux_client.py lives in the folder above this one
sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), ".."))

import cairo                                       # noqa: E402
import gi                                          # noqa: E402

gi.require_version("Pango", "1.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Pango, PangoCairo        # noqa: E402

from t1mux_client import TouchbarClient            # noqa: E402

POINTS, EVERY = 60, 1.0
WHITE, GREY = (1, 1, 1), (0.6, 0.6, 0.66)
BLUE, ORANGE, GREEN, PURPLE = (0.45, 0.65, 1.0), (1.0, 0.62, 0.25), (0.35, 0.85, 0.4), (0.75, 0.5, 1.0)


BORDER = (90 / 255, 90 / 255, 105 / 255)          # the grey of t1mux's button borders


def box(cr, x, w, fill=None):
    """A bordered panel as tall as a button. Returns (x, y, width, height) for its content: inside the 2 pixel
    border and 1 pixel of padding."""
    r, y, h = 8, 4, 52
    cr.new_sub_path()
    for cx, cy, a in ((x + w - r, y + r, -1), (x + w - r, y + h - r, 0), (x + r, y + h - r, 1), (x + r, y + r, 2)):
        cr.arc(cx, cy, r - 1, a * math.pi / 2, (a + 1) * math.pi / 2)        # -1: the 2 pixel line stays inside
    cr.close_path()
    if fill:
        cr.set_source_rgb(*fill)
        cr.fill_preserve()
    cr.set_source_rgb(*BORDER)
    cr.set_line_width(2)
    cr.stroke()
    return x + 3, y + 3, w - 6, h - 6


def memory():
    """(memory used, memory total, swap used, swap total) in bytes."""
    info = dict(line.split(":", 1) for line in read("/proc/meminfo").splitlines() if ":" in line)
    kb = lambda name: int(info.get(name, "0").split()[0]) * 1024
    return (kb("MemTotal") - kb("MemAvailable"), kb("MemTotal"), kb("SwapTotal") - kb("SwapFree"), kb("SwapTotal"))


def read(path):
    try:
        with open(path) as f:
            return f.read()
    except OSError:
        return ""


def cpu_times():
    """(busy, total) processor time since start-up."""
    n = [int(v) for v in read("/proc/stat").split("\n")[0].split()[1:9]]
    return sum(n) - n[3] - n[4], sum(n)


def temperature_file():
    for hwmon in sorted(glob.glob("/sys/class/hwmon/hwmon*")):
        if read(hwmon + "/name").strip() == "coretemp":
            return hwmon + "/temp1_input"
    return None


def net_bytes():
    """(received, sent) over every interface but loopback."""
    down = up = 0
    for line in read("/proc/net/dev").split("\n")[2:]:
        name, _, rest = line.partition(":")
        if rest and name.strip() != "lo":
            n = rest.split()
            down, up = down + int(n[0]), up + int(n[8])
    return down, up


def rate(v):
    return "%.1f MB/s" % (v / 1e6) if v >= 1e6 else "%.0f kB/s" % (v / 1e3)


class Stats:
    def __init__(self):
        self.load, self.temp, self.down, self.up = [], [], [], []
        self.mem, self.swap = [], []
        self.mem_total = self.swap_total = 0
        self.disk = (0, 1)
        self.sensor = temperature_file()
        self.cpu, self.net, self.at = cpu_times(), net_bytes(), time.monotonic()

    def sample(self):
        cpu, net, at = cpu_times(), net_bytes(), time.monotonic()
        busy, total = cpu[0] - self.cpu[0], cpu[1] - self.cpu[1]
        seconds = max(0.1, at - self.at)
        self.load.append(100.0 * busy / total if total else 0.0)
        self.temp.append(int(read(self.sensor) or 0) / 1000.0 if self.sensor else 0.0)
        self.down.append(max(0, net[0] - self.net[0]) / seconds)
        self.up.append(max(0, net[1] - self.net[1]) / seconds)
        used, self.mem_total, swapped, self.swap_total = memory()
        self.mem.append(used)
        self.swap.append(swapped)
        for history in (self.load, self.mem, self.swap, self.temp, self.down, self.up):
            del history[:-POINTS]
        use = shutil.disk_usage("/")
        self.disk = (use.used, use.total)
        self.cpu, self.net, self.at = cpu, net, at


def text(cr, s, x, y, size, color, bold=False):
    layout = PangoCairo.create_layout(cr)
    desc = Pango.FontDescription()
    desc.set_family("Sans")
    desc.set_weight(Pango.Weight.BOLD if bold else Pango.Weight.NORMAL)
    desc.set_absolute_size(size * Pango.SCALE)
    layout.set_font_description(desc)
    layout.set_text(s, -1)
    cr.set_source_rgb(*color)
    cr.move_to(x, y)
    PangoCairo.show_layout(cr, layout)
    return layout.get_pixel_size()[0]


def graph(cr, x, width, values, top, color, fill=True):
    """The newest value is at the right-hand edge; the graph sits at the bottom of a box."""
    if len(values) < 2:
        return
    step = width / (POINTS - 1.0)
    start = x + width - step * (len(values) - 1)
    cr.move_to(start, 51 - 23 * min(1.0, values[0] / top))
    for n, v in enumerate(values[1:], 1):
        cr.line_to(start + n * step, 51 - 23 * min(1.0, v / top))
    cr.set_source_rgb(*color)
    cr.set_line_width(2)
    if fill:
        cr.stroke_preserve()
        cr.line_to(x + width, 53)
        cr.line_to(start, 53)
        cr.close_path()
        cr.set_source_rgba(*color, 0.2)
        cr.fill()
    else:
        cr.stroke()


def gigabytes(v):
    return "%.1f" % (v / 2.0 ** 30)


def draw(cr, width, stats):
    cr.set_source_rgb(0, 0, 0)
    cr.paint()
    shares = (1.0, 1.0, 1.0, 1.0, 1.25, 1.1)         # CPU, memory, swap, temperature, network, disk
    unit, at, panels = width / sum(shares), 0.0, []
    for share in shares:
        x, _y, w, _h = box(cr, int(at) + 2, int(share * unit) - 4)
        panels.append((x, w))
        at += share * unit

    def title(i, name, value):
        x = panels[i][0] + 3                          # clear of the rounded corners
        used = text(cr, name, x, 4, 17, GREY, True)
        if value:
            text(cr, value, x + used + 7, 4, 17, WHITE, True)
        return x + used + 7

    def plot(i, history, top, color, fill=True):
        graph(cr, panels[i][0], panels[i][1], history, top, color, fill)

    title(0, "CPU", "%.0f%%" % stats.load[-1] if stats.load else "")
    plot(0, stats.load, 100.0, BLUE)
    title(1, "MEM", "%s / %s GB" % (gigabytes(stats.mem[-1]), gigabytes(stats.mem_total)) if stats.mem else "")
    plot(1, stats.mem, stats.mem_total or 1, GREEN)
    title(2, "SWAP", ("%s / %s GB" % (gigabytes(stats.swap[-1]), gigabytes(stats.swap_total)) if stats.swap_total else "none")
          if stats.swap else "")
    plot(2, stats.swap, stats.swap_total or 1, PURPLE)
    title(3, "TEMP", "%.0f\u00b0C" % stats.temp[-1] if stats.temp else "")
    plot(3, stats.temp, 100.0, ORANGE)
    after = title(4, "NET", "")
    if stats.down:
        after += text(cr, "\u2193 " + rate(stats.down[-1]), after, 4, 17, GREEN, True) + 8
        text(cr, "\u2191 " + rate(stats.up[-1]), after, 4, 17, PURPLE, True)
        top = max(10e3, max(stats.down + stats.up))
        plot(4, stats.down, top, GREEN)
        plot(4, stats.up, top, PURPLE, fill=False)
    used_bytes, total = stats.disk
    title(5, "DISK", "%.0f GB free of %.0f" % ((total - used_bytes) / 1e9, total / 1e9))
    x, w = panels[5]
    cr.set_source_rgb(0.16, 0.16, 0.22)
    cr.rectangle(x, 30, w, 23)
    cr.fill()
    cr.set_source_rgb(*BLUE)
    cr.rectangle(x, 30, w * used_bytes / total, 23)
    cr.fill()


def main():
    tb = TouchbarClient()
    surface = tb.acquire_canvas("System graphs")
    images = [cairo.ImageSurface.create_for_data(b, cairo.FORMAT_RGB24, surface.width, surface.height, surface.stride)
              for b in surface.buffers]
    stats = Stats()
    visible, dirty, due = True, True, time.monotonic() + EVERY
    try:
        while True:
            ev = tb.next_event(timeout=max(0.0, due - time.monotonic()))
            if ev:
                if ev["event"] == "dismissed":
                    break
                if ev["event"] == "error":
                    raise SystemExit("t1mux: %s" % ev.get("msg"))
                if ev["event"] in ("suspended", "resumed"):
                    visible, dirty = ev["event"] == "resumed", True
            if time.monotonic() >= due:
                stats.sample()                  # keeps collecting while hidden, so the graphs have no gap
                due, dirty = time.monotonic() + EVERY, True
            if visible and dirty and surface.free:
                i = surface.take()
                draw(cairo.Context(images[i]), surface.width, stats)
                images[i].flush()
                surface.submit(i)
                dirty = False
        tb.release()
    except (EOFError, KeyboardInterrupt, BrokenPipeError):
        pass


if __name__ == "__main__":
    main()
