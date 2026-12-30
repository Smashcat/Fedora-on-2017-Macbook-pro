#!/usr/bin/env python3
"""The smallest useful Touch Bar canvas app: it draws where you touch, and counts seconds. Copy it to start your own.
Every event t1mux can send is handled here. The full guide is README.md in this folder.

    python3 t1mux-touch.py          needs t1mux running as the Touch Bar renderer; BACK ends it

Needs python3-cairo."""
import math
import os
import sys
import time

# t1mux_client.py lives in the folder above this one
sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), ".."))

import cairo                                       # noqa: E402

from t1mux_client import TouchbarClient            # noqa: E402

COLORS = [(0.45, 0.65, 1.0), (1.0, 0.62, 0.25), (0.35, 0.85, 0.4), (0.75, 0.5, 1.0), (1.0, 0.38, 0.35)]
TRAIL = 40          # how many positions of each finger to keep


class App:
    """What the app knows. Events and the timer change it; draw() shows it."""

    def __init__(self):
        self.seconds = 0
        self.taps = 0
        self.fingers = {}           # slot -> list of (x, y), newest last. A slot is one finger while it stays down.
        self.last = "touch me"

    def touch(self, phase, slot, x, y):
        if phase == "down":
            self.taps += 1
            self.fingers[slot] = [(x, y)]
        elif phase == "move" and slot in self.fingers:
            self.fingers[slot] = (self.fingers[slot] + [(x, y)])[-TRAIL:]
        elif phase == "up":
            self.fingers.pop(slot, None)
        self.last = "%s  finger %d  x %d  y %d" % (phase, slot, x, y)

    def draw(self, cr, width, height):
        cr.set_source_rgb(0, 0, 0)
        cr.paint()
        cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        cr.set_font_size(22)
        cr.set_source_rgb(1, 1, 1)
        cr.move_to(16, 38)
        cr.show_text("seconds: %d     taps: %d     %s" % (self.seconds, self.taps, self.last))
        for slot, trail in self.fingers.items():
            color = COLORS[slot % len(COLORS)]
            cr.set_source_rgb(*color)
            cr.set_line_width(4)
            cr.set_line_cap(cairo.LINE_CAP_ROUND)
            cr.move_to(*trail[0])
            for point in trail[1:]:
                cr.line_to(*point)
            cr.stroke()
            x, y = trail[-1]
            cr.arc(x, y, 14, 0, 2 * math.pi)
            cr.stroke()


def main():
    # 1. Connect and ask for the Touch Bar. The "surface" is our canvas: width, height, stride and shared buffers.
    tb = TouchbarClient()
    surface = tb.acquire_canvas("Touch demo")
    # One Cairo image per buffer. XRGB8888 pixels are Cairo's FORMAT_RGB24.
    images = [cairo.ImageSurface.create_for_data(b, cairo.FORMAT_RGB24, surface.width, surface.height, surface.stride)
              for b in surface.buffers]

    app = App()
    visible = True                  # False while another app or layout is over us
    dirty = True                    # True when the picture needs drawing again
    next_tick = time.monotonic() + 1.0
    try:
        while True:
            # 2. Wait for an event, but no longer than the next timer tick. No busy loop, so no wasted battery.
            event = tb.next_event(timeout=max(0.0, next_tick - time.monotonic()))

            # 3. React to it.
            if event:
                kind = event["event"]
                if kind == "touch":
                    app.touch(event["phase"], event["slot"], event["x"], event["y"])
                    dirty = True
                elif kind == "suspended":
                    visible = False
                    app.fingers.clear()         # we will not hear about these fingers lifting
                elif kind == "resumed":
                    visible, dirty = True, True
                elif kind == "dismissed":       # BACK was tapped
                    break
                elif kind == "error":
                    raise SystemExit("t1mux: %s" % event["msg"])
                # "free" events need nothing here: the client library has already put the buffer back in surface.free

            # 4. The timer.
            if time.monotonic() >= next_tick:
                next_tick += 1.0
                app.seconds += 1
                dirty = True

            # 5. Draw, only if something changed, we are on screen and a buffer is ours to draw in.
            #    With no free buffer, dirty stays True and we try again after the next "free" event.
            if dirty and visible and surface.free:
                i = surface.take()
                app.draw(cairo.Context(images[i]), surface.width, surface.height)
                images[i].flush()
                surface.submit(i)       # it is t1mux's until its "free" event
                dirty = False
        tb.release()
    except (EOFError, KeyboardInterrupt, BrokenPipeError):
        pass                        # t1mux went away, or Ctrl+C


if __name__ == "__main__":
    main()
