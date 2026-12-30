#!/usr/bin/env python3
"""A demo of t1mux's canvas mode: share prices with small graphs, and a scrolling news ticker.
EVERYTHING SHOWN IS MADE UP: the companies, the prices and the headlines.

Tap a company to see only its headlines (tap it again for all); tap the ticker to pause or restart it.

    python3 t1mux-stocks.py                  needs t1mux running as the Touch Bar renderer
    python3 t1mux-stocks.py --fps 60 --stats 10 --seconds 30     measure speed and CPU use

Needs python3-cairo and python3-gobject (Pango)."""
import argparse
import os
import math
import random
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

CARD_W, SPEED = 210, 90                            # pixels per company; ticker speed in pixels per second
PRICE_EVERY = 1.0                                  # seconds between made-up price changes
FONT = "Sans"
GREEN, RED, WHITE, GREY = (0.35, 0.85, 0.4), (1.0, 0.38, 0.35), (1, 1, 1), (0.6, 0.6, 0.66)

COMPANIES = {"ACME": 182.4, "ORBT": 47.1, "NIMB": 311.8, "QUOR": 12.9, "VLTX": 96.5}
NEWS = [("ACME", "Acme unveils a rocket skate with a brake"), ("ORBT", "Orbit Foods opens a bakery on a barge"),
        ("NIMB", "Nimbus Cloudworks says rain is up this quarter"), ("QUOR", "Quorum Ltd holds a meeting about meetings"),
        ("VLTX", "Voltaix battery lasts one day longer in tests"), ("ACME", "Acme recalls a very large magnet"),
        ("NIMB", "Nimbus hires its first full-time cloud watcher"), ("ORBT", "Orbit Foods: sourdough demand rises")]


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


def text(cr, s, x, y, size, color, bold=False):
    """Draw s with its top left at x, y and return its width."""
    layout = PangoCairo.create_layout(cr)
    desc = Pango.FontDescription()
    desc.set_family(FONT)
    desc.set_weight(Pango.Weight.BOLD if bold else Pango.Weight.NORMAL)
    desc.set_absolute_size(size * Pango.SCALE)
    layout.set_font_description(desc)
    layout.set_text(s, -1)
    cr.set_source_rgb(*color)
    cr.move_to(x, y)
    PangoCairo.show_layout(cr, layout)
    return layout.get_pixel_size()[0]


def make_strip(only):
    """The headlines drawn once as one long image; scrolling then only copies a slice of it."""
    items = [("DEMO", "made-up data")] + [n for n in NEWS if only in (None, n[0])]
    probe = cairo.Context(cairo.ImageSurface(cairo.FORMAT_RGB24, 1, 1))
    width = sum(text(probe, s, 0, 0, 24, WHITE, True) + text(probe, t, 0, 0, 24, WHITE) + 70 for s, t in items)
    strip = cairo.ImageSurface(cairo.FORMAT_RGB24, width, 60)
    cr, x = cairo.Context(strip), 0
    for symbol, headline in items:
        x += text(cr, symbol, x, 16, 24, (0.45, 0.65, 1.0), True) + 14
        x += text(cr, headline, x, 16, 24, WHITE) + 56
    return strip, width


class Demo:
    def __init__(self, seed=1):
        self.random = random.Random(seed)
        self.history = {}
        for symbol, price in COMPANIES.items():
            values = [price]
            for _ in range(79):
                values.append(values[-1] * (1 + self.random.gauss(0, 0.004)))
            self.history[symbol] = values
        self.only, self.paused, self.offset = None, False, 0.0
        self.cards = None           # the prices and graphs, drawn only when they change
        self.strip, self.strip_w = make_strip(None)

    def new_prices(self):
        for values in self.history.values():
            values.append(values[-1] * (1 + self.random.gauss(0, 0.004)))
            del values[0]
        self.cards = None

    def tap(self, x):
        symbols = list(self.history)
        if x < CARD_W * len(symbols):
            symbol = symbols[x // CARD_W]
            self.only = None if self.only == symbol else symbol
            self.strip, self.strip_w = make_strip(self.only)
            self.offset, self.cards = 0.0, None
        else:
            self.paused = not self.paused

    def draw_cards(self):
        self.cards = cairo.ImageSurface(cairo.FORMAT_RGB24, CARD_W * len(self.history), 60)
        cr = cairo.Context(self.cards)
        for i, (symbol, values) in enumerate(self.history.items()):
            up = values[-1] >= values[0]
            color = GREEN if up else RED
            x, y, inner, h = box(cr, i * CARD_W + 2, CARD_W - 4, (0.16, 0.16, 0.22) if symbol == self.only else None)
            x, inner = x + 3, inner - 6                  # clear of the rounded corners
            used = text(cr, symbol, x, y - 3, 18, GREY, True)
            used += text(cr, "%.2f" % values[-1], x + used + 6, y - 3, 18, WHITE, True) + 6
            text(cr, "%+.1f%%" % ((values[-1] / values[0] - 1) * 100), x + used + 6, y - 1, 15, color)
            low, high = min(values), max(values)
            span, gw, base = (high - low) or 1, inner, y + h
            points = [(x + n * gw / (len(values) - 1), base - 2 - 22 * (v - low) / span) for n, v in enumerate(values)]
            cr.move_to(*points[0])
            for p in points[1:]:
                cr.line_to(*p)
            cr.set_source_rgb(*color)
            cr.set_line_width(2)
            cr.stroke_preserve()
            cr.line_to(x + gw, base)
            cr.line_to(x, base)
            cr.close_path()
            cr.set_source_rgba(*color, 0.18)
            cr.fill()

    def draw(self, cr, width):
        """One frame: copy the ready-made cards, then the visible slice of the ticker."""
        if self.cards is None:
            self.draw_cards()
        cr.set_source_rgb(0, 0, 0)
        cr.paint()
        cr.set_source_surface(self.cards, 0, 0)
        cr.rectangle(0, 0, self.cards.get_width(), 60)
        cr.fill()
        start = CARD_W * len(self.history) + 2
        left, y, room, h = box(cr, start, width - start - 2)
        cr.save()
        cr.rectangle(left, y, room, h)
        cr.clip()
        x = left - math.floor(self.offset % self.strip_w)
        while x < left + room:
            cr.set_source_surface(self.strip, x, 0)
            cr.paint()
            x += self.strip_w
        cr.restore()


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--fps", type=float, default=30)
    ap.add_argument("--seconds", type=float, default=0, help="stop after this long (0: run until BACK)")
    ap.add_argument("--stats", type=float, default=0, help="print speed and CPU use every N seconds")
    args = ap.parse_args()

    tb = TouchbarClient()
    surface = tb.acquire_canvas("Stocks demo")
    images = [cairo.ImageSurface.create_for_data(b, cairo.FORMAT_RGB24, surface.width, surface.height, surface.stride)
              for b in surface.buffers]
    demo = Demo()
    period, visible, dirty = 1.0 / args.fps, True, True
    now = start = last_price = last_frame = since = time.monotonic()
    cpu, frames, drawing = time.process_time(), 0, 0.0
    due = now
    try:
        while not args.seconds or now - start < args.seconds:
            animating = visible and not demo.paused
            wake = [1.0]
            if animating or dirty:
                wake.append(max(0.0, due - now) if surface.free else 1.0)
            if visible:
                wake.append(max(0.0, last_price + PRICE_EVERY - now))
            ev = tb.next_event(timeout=min(wake))
            now = time.monotonic()
            if ev:
                kind = ev["event"]
                if kind == "dismissed":
                    break
                if kind == "error":
                    raise SystemExit("t1mux: %s" % ev.get("msg"))
                if kind in ("suspended", "resumed"):
                    visible, dirty = kind == "resumed", True
                elif kind == "touch" and ev["phase"] == "down":
                    demo.tap(ev["x"])
                    dirty = True
            if not visible:
                continue
            if now - last_price >= PRICE_EVERY:
                demo.new_prices()
                last_price, dirty = now, True
            if (dirty or not demo.paused) and now >= due and surface.free:
                if not demo.paused:
                    demo.offset += SPEED * min(now - last_frame, 0.2)
                last_frame = now
                i = surface.take()
                before = time.perf_counter()
                demo.draw(cairo.Context(images[i]), surface.width)
                images[i].flush()
                drawing += time.perf_counter() - before
                surface.submit(i)
                frames, dirty = frames + 1, False
                due = max(due + period, now)
            if args.stats and now - since >= args.stats:
                used = time.process_time() - cpu
                print("%.1f frames/s, drawing %.2f ms per frame, this app uses %.1f%% of one core"
                      % (frames / (now - since), drawing * 1000 / max(1, frames), used * 100 / (now - since)), flush=True)
                since, cpu, frames, drawing = now, time.process_time(), 0, 0.0
        tb.release()
    except (EOFError, KeyboardInterrupt, BrokenPipeError):
        pass


if __name__ == "__main__":
    main()
