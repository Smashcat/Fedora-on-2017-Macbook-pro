#!/usr/bin/env python3
"""t1mux: a Touch Bar multiplexer for t1bridge. Install it as the selected renderer
(~/.config/t1bridge/renderer). Apps take the Touch Bar over a user socket and give it back.

Idle (no app holds the Touch Bar): t1mux is NOT connected to the hardware service. It runs the stock
t1bridge renderer as a child, so you keep the normal Esc / brightness / volume controls.
Active (at least one app holds it): t1mux stops that child, connects to the hardware service, and draws the
top app's layout. When the last holder releases it or exits, t1mux disconnects and restarts the stock renderer.

App protocol (JSON, one message per datagram) on $XDG_RUNTIME_DIR/t1mux.sock, SOCK_SEQPACKET:
  app -> mux   {"op":"acquire","name":"App","layout":[...]}   take the Touch Bar (newest holder is shown)
               {"op":"update","layout":[...]}                   replace the layout (labels, slider values, ...)
               {"op":"release"}                                 give it back (the previous holder returns)
  mux -> app   {"event":"acquired"} {"event":"suspended"} {"event":"resumed"} {"event":"dismissed"}
               {"event":"press","id":ID} {"event":"release","id":ID} {"event":"slider","id":ID,"value":0-100}
               {"event":"error","msg":TEXT}
  widgets      {"type":"key","key":"esc"|"f1".."f12","text":TEXT}   taps that key itself; the app gets no event
               {"type":"bar","value":0-100,"text":FULL LABEL,"color":NAME,"w":PX}   read-only scale
               {"type":"button","id":ID,"text":TEXT,"color":NAME,"w":PX}
               {"type":"label","text":TEXT,"color":NAME,"w":PX}
               {"type":"slider","id":ID,"value":0-100,"text":TEXT,"color":NAME,"w":PX}
  icons       a button, key or label may add "icon":PATH, an 8-bit RGBA PNG up to 128x128 (TouchDeck makes these);
               it is drawn before the text, and a widget with an icon and no text is an icon-only button
A BACK button at the far left is always drawn by t1mux. Tapping it takes the Touch Bar away from the top app
({"event":"dismissed"}), so you can always get back to the stock controls.
Disconnecting, or crashing, releases the Touch Bar automatically.
"""
import ctypes
import json
import os
import select
import signal
import socket
import subprocess
import sys
import time

from t1proto import (BLACK, KEYCODES, WHITE, Canvas, Closed, HwClient, color, log, read_png_rgba, write_png)

APP_SOCKET = os.environ.get("T1MUX_SOCKET") or os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/tmp"), "t1mux.sock")
HW_SOCKET = os.environ.get("T1MUX_HW_SOCKET", "/run/t1bridge/touchbar.sock")
BUILTIN = os.environ.get("T1MUX_BUILTIN", "/usr/local/sbin/t1-touchbar")

SYS_W = 110
MAX_WIDGETS = 24
COLORS = {"red": (200, 40, 40), "orange": (230, 120, 30), "yellow": (230, 200, 30), "green": (80, 190, 70),
          "blue": (70, 90, 230), "cyan": (40, 170, 200), "purple": (170, 80, 220), "gray": (90, 90, 105)}
DARK, GRID = color(34, 34, 40), color(90, 90, 105)
LIBC = ctypes.CDLL("libc.so.6", use_errno=True)


def die_with_parent():
    LIBC.prctl(1, signal.SIGTERM)          # PR_SET_PDEATHSIG: the stock renderer never outlives us


# ---------------------------------------------------------------- layouts
def _int(v, lo, hi, what):
    if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
        raise ValueError("%s must be an integer from %d to %d" % (what, lo, hi))
    return v


_ICONS = {}
ICON_GAP = 10


def icon_of(widget):
    """(w, h, RGBA bytes) for a widget's icon file, or None (no icon, or a file that is missing or not usable)."""
    path = widget.get("icon")
    if not path:
        return None
    try:
        key = (path, os.stat(path).st_mtime_ns)
    except OSError:
        return None
    if key not in _ICONS:
        if len(_ICONS) > 64:
            _ICONS.clear()
        _ICONS[key] = read_png_rgba(path)
    return _ICONS[key]


def normalize_layout(obj):
    if not isinstance(obj, list) or len(obj) > MAX_WIDGETS:
        raise ValueError("layout must be a list of at most %d widgets" % MAX_WIDGETS)
    out = []
    for w in obj:
        if not isinstance(w, dict) or w.get("type") not in ("button", "label", "slider", "bar", "key"):
            raise ValueError("each widget needs type button, label, slider, bar or key")
        n = {"type": w["type"], "text": "", "color": None, "w": None}
        if n["type"] == "key":
            if w.get("key") not in KEYCODES:
                raise ValueError("key must be one of: " + ", ".join(KEYCODES))
            n["key"] = w["key"]
        if n["type"] in ("button", "slider"):
            i = w.get("id")
            if not isinstance(i, str) or not 1 <= len(i) <= 32:
                raise ValueError("buttons and sliders need an id of 1 to 32 characters")
            n["id"] = i
        text = w.get("text", "")
        if not isinstance(text, str) or len(text) > 64:
            raise ValueError("text must be a string of at most 64 characters")
        n["text"] = text
        if w.get("icon") is not None:
            if n["type"] not in ("button", "key", "label") or not isinstance(w["icon"], str) or not 1 <= len(w["icon"]) <= 300:
                raise ValueError("icon must be a PNG file path, on a button, key or label")
            n["icon"] = w["icon"]
        if w.get("color") is not None:
            if w["color"] not in COLORS:
                raise ValueError("color must be one of: " + ", ".join(sorted(COLORS)))
            n["color"] = w["color"]
        if w.get("w") is not None:
            n["w"] = _int(w["w"], 40, 1500, "w")
        if n["type"] in ("slider", "bar"):
            n["value"] = _int(w.get("value", 0), 0, 100, "value")
        out.append(n)
    return out


def place(layout, height):
    """Left to right after the BACK button. Returns [(index, (x, y, w, h))]."""
    x, rects = SYS_W + 12, []
    for i, w in enumerate(layout):
        tw = Canvas.text_width(w["text"], 4)
        icon = icon_of(w)
        iw = (icon[0] + (ICON_GAP if tw else 0)) if icon else 0
        least = 120 if tw or not icon else 90
        width = w["w"] or {"button": max(least, tw + iw + 40), "label": tw + iw + 24, "slider": 360, "bar": 300,
                           "key": max(least, tw + iw + 40)}[w["type"]]
        rects.append((i, (x, 4, width, height - 8)))
        x += width + 12
    return rects


def hit(rect, x, y):
    return rect[0] <= x < rect[0] + rect[2] and rect[1] <= y < rect[1] + rect[3]


def widget_id(wd):
    return wd["id"] if wd["type"] != "key" else "key:" + wd["key"]


def draw_content(canvas, wd, x, y, w, h, ty, fg, centered):
    """An optional icon, then the text, centered in the widget (or from its left edge, for labels)."""
    text = wd["text"]
    tw = Canvas.text_width(text, 4)
    icon = icon_of(wd)
    iw = (icon[0] + (ICON_GAP if tw else 0)) if icon else 0
    cx = x + ((w - tw - iw) // 2 if centered else 12)
    if icon:
        canvas.blit(cx, y + (h - icon[1]) // 2, icon)
        cx += iw
    if text:
        canvas.text(cx, ty, text, 4, fg)


def draw(canvas, layout, pressed):
    canvas.rect(0, 0, canvas.w, canvas.h, BLACK)
    ty = (canvas.h - 28) // 2
    canvas.rect(0, 0, SYS_W, canvas.h, GRID)
    canvas.text((SYS_W - Canvas.text_width("BACK", 4)) // 2, ty, "BACK", 4, WHITE)
    for i, (x, y, w, h) in place(layout, canvas.h):
        wd = layout[i]
        base = color(*COLORS[wd["color"]]) if wd["color"] else DARK
        if wd["type"] == "label":
            draw_content(canvas, wd, x, y, w, h, ty, color(210, 210, 220), centered=False)
        elif wd["type"] in ("button", "key"):
            on = widget_id(wd) in pressed
            canvas.rect(x, y, w, h, GRID)
            flash = not icon_of(wd)               # icons are light, so a pressed button with one is shaded, not inverted
            canvas.rect(x + 2, y + 2, w - 4, h - 4, (color(235, 235, 235) if flash else color(130, 130, 150)) if on else base)
            draw_content(canvas, wd, x, y, w, h, ty, BLACK if on and flash else WHITE, centered=True)
        else:
            canvas.rect(x, y, w, h, GRID)
            canvas.rect(x + 2, y + 2, w - 4, h - 4, DARK)
            fill = (w - 4) * wd["value"] // 100
            canvas.rect(x + 2, y + 2, fill, h - 4, color(*COLORS[wd["color"]]) if wd["color"] else color(70, 90, 230))
            label = wd["text"] if wd["type"] == "bar" else (wd["text"] + " " if wd["text"] else "") + str(wd["value"])
            canvas.text(x + (w - Canvas.text_width(label, 4)) // 2, ty, label, 4, WHITE)


# ---------------------------------------------------------------- the multiplexer
class AppConn:
    def __init__(self, sock):
        self.sock = sock
        self.name = "?"
        self.layout = []


class Mux:
    def __init__(self):
        self.listener = None
        self.conns = {}               # socket -> AppConn
        self.stack = []               # AppConns; the last one is shown
        self.hw = None
        self.child = None
        self.grab = {}                # contact id -> ("sys",) | ("w", index) | None
        self.pressed = set()
        self.next_try = 0.0
        self.next_child = 0.0
        self.running = True

    # -- apps
    def start_listener(self):
        if os.path.exists(APP_SOCKET):
            probe = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
            try:
                probe.connect(APP_SOCKET)
                sys.exit("t1mux: another t1mux is already running on " + APP_SOCKET)
            except OSError:
                os.unlink(APP_SOCKET)          # stale socket from a crash
            finally:
                probe.close()
        self.listener = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self.listener.bind(APP_SOCKET)
        os.chmod(APP_SOCKET, 0o600)
        self.listener.listen(8)
        self.listener.setblocking(False)
        log("t1mux listening on", APP_SOCKET)

    def tell(self, c, obj):
        try:
            c.sock.send(json.dumps(obj).encode())
        except OSError:
            self.drop_conn(c)

    def drop_conn(self, c):
        if c.sock not in self.conns:
            return
        self.remove_from_stack(c)
        del self.conns[c.sock]
        c.sock.close()
        log("app disconnected:", c.name)

    def remove_from_stack(self, c):
        if c not in self.stack:
            return
        was_top = self.stack[-1] is c
        self.stack.remove(c)
        if was_top:
            self.grab, self.pressed = {}, set()
            if self.hw:
                self.hw.dirty = True
            if self.stack:
                self.tell(self.stack[-1], {"event": "resumed"})

    def on_app_message(self, c, data):
        try:
            msg = json.loads(data.decode())
            op = msg["op"]
            if op == "acquire":
                layout = normalize_layout(msg.get("layout", []))
                c.name = str(msg.get("name", "?"))[:32]
                prev = self.stack[-1] if self.stack else None
                if c in self.stack:
                    self.stack.remove(c)
                self.stack.append(c)
                c.layout = layout
                self.grab, self.pressed = {}, set()
                if prev is not None and prev is not c:
                    self.tell(prev, {"event": "suspended"})
                self.tell(c, {"event": "acquired"})
                log("acquired by", c.name)
            elif op == "update":
                c.layout = normalize_layout(msg.get("layout", []))
            elif op == "release":
                self.remove_from_stack(c)
                log("released by", c.name)
            else:
                raise ValueError("unknown op")
        except (ValueError, KeyError, TypeError, UnicodeDecodeError) as e:
            self.tell(c, {"event": "error", "msg": str(e)[:100]})
        if self.hw and self.stack and self.stack[-1] is c:
            self.hw.dirty = True

    # -- touch
    def on_touch(self, fn, contacts):
        if not self.stack:
            return
        top = self.stack[-1]
        rects = place(top.layout, self.hw.height)
        active = set()
        for cid, tip, _in_range, x, y in contacts:
            if not tip:
                continue
            active.add(cid)
            if cid not in self.grab:                                   # touch-down
                target = None
                if x < SYS_W:
                    target = ("sys",)
                else:
                    for i, rect in rects:
                        if hit(rect, x, y):
                            target = ("w", i, top.layout[i])      # remember the widget itself: the layout may be replaced under a held finger
                self.grab[cid] = target
                if target == ("sys",):
                    log("BACK pressed: dismissing", top.name)
                    self.tell(top, {"event": "dismissed"})
                    self.remove_from_stack(top)
                    self.grab = {cid: None}          # this finger is used up: it must not dismiss the next app too
                    return
                if target and target[0] == "w":
                    wd = target[2]
                    if wd["type"] == "button":
                        self.pressed.add(wd["id"])
                        self.tell(top, {"event": "press", "id": wd["id"]})
                    elif wd["type"] == "key":
                        self.pressed.add(widget_id(wd))
                        try:
                            self.hw.tap_key(wd["key"])
                        except OSError as e:
                            log("key tap failed:", e)
            g = self.grab.get(cid)
            wd = g[2] if g and g[0] == "w" else None
            rect = dict(rects).get(g[1]) if wd else None
            if wd and wd["type"] == "slider" and rect and g[1] < len(top.layout) and top.layout[g[1]].get("id") == wd["id"]:
                wd = top.layout[g[1]]          # the app may have redrawn since touch-down; follow the current widget
                v = max(0, min(100, (x - rect[0]) * 100 // max(1, rect[2])))
                if v != wd["value"]:
                    wd["value"] = v
                    self.tell(top, {"event": "slider", "id": wd["id"], "value": v})
        for cid in [c for c in self.grab if c not in active]:         # touch-up
            g = self.grab.pop(cid)
            if g and g[0] == "w" and g[2]["type"] == "button":
                bid = g[2]["id"]
                self.pressed.discard(bid)
                self.tell(top, {"event": "release", "id": bid})
            elif g and g[0] == "w" and g[2]["type"] == "key":
                self.pressed.discard(widget_id(g[2]))
        self.hw.dirty = True

    def paint(self, canvas):
        draw(canvas, self.stack[-1].layout if self.stack else [], self.pressed)

    # -- the stock renderer and the hardware connection
    def spawn_child(self):
        now = time.monotonic()
        if (self.child and self.child.poll() is None) or now < self.next_child:
            return
        self.next_child = now + 2.0
        env = dict(os.environ, XDG_CONFIG_HOME="/nonexistent-t1mux")      # no selected renderer: run the stock one
        try:
            self.child = subprocess.Popen([BUILTIN], env=env, stdin=subprocess.DEVNULL, preexec_fn=die_with_parent)
            log("stock renderer started (pid %d)" % self.child.pid)
        except OSError as e:
            log("cannot start the stock renderer:", e)

    def stop_child(self):
        if self.child and self.child.poll() is None:
            self.child.terminate()
            try:
                self.child.wait(3)
            except subprocess.TimeoutExpired:
                self.child.kill()
                self.child.wait()
            log("stock renderer stopped")
        self.child = None

    def enter_active(self):
        self.stop_child()
        hw = HwClient(HW_SOCKET)
        hw.on_input = self.on_touch
        try:
            hw.connect(timeout=5.0)
        except (OSError, RuntimeError, Closed) as e:
            log("cannot connect to the hardware service:", e)
            hw.close()
            self.next_try = time.monotonic() + 1.0
            return
        self.hw = hw

    def leave_active(self):
        if self.hw:
            self.hw.close()
            self.hw = None
        self.grab, self.pressed = {}, set()
        self.next_child = 0.0

    def reconcile(self):
        if self.stack:
            if not self.hw and time.monotonic() >= self.next_try:
                self.enter_active()
        else:
            if self.hw:
                self.leave_active()
            self.spawn_child()

    # -- main loop
    def run(self):
        self.start_listener()
        signal.signal(signal.SIGTERM, lambda *_: setattr(self, "running", False))
        signal.signal(signal.SIGINT, lambda *_: setattr(self, "running", False))
        try:
            while self.running:
                self.reconcile()
                watch = [self.listener] + list(self.conns) + ([self.hw.sock] if self.hw else [])
                wait = 0.016 if (self.hw and self.hw.dirty and self.hw.free) else 0.5
                ready, _, _ = select.select(watch, [], [], wait)
                for s in ready:
                    if s is self.listener:
                        try:
                            while True:
                                conn, _ = self.listener.accept()
                                conn.setblocking(False)
                                self.conns[conn] = AppConn(conn)
                        except BlockingIOError:
                            pass
                    elif self.hw and s is self.hw.sock:
                        try:
                            self.hw.poll()
                        except (Closed, OSError) as e:
                            log("hardware connection lost:", e)
                            self.leave_active()
                            self.next_try = time.monotonic() + 1.0
                    elif s in self.conns:
                        c = self.conns[s]
                        try:
                            data = s.recv(16384)
                        except BlockingIOError:
                            continue
                        except OSError:
                            data = b""
                        if data:
                            self.on_app_message(c, data)
                        else:
                            self.drop_conn(c)
                if self.hw:
                    try:
                        self.hw.present(self.paint)
                    except (Closed, OSError) as e:
                        log("hardware connection lost:", e)
                        self.leave_active()
                        self.next_try = time.monotonic() + 1.0
        finally:
            self.stop_child()
            if self.hw:
                self.hw.close()
            for s in list(self.conns):
                s.close()
            if self.listener:
                self.listener.close()
            try:
                os.unlink(APP_SOCKET)
            except OSError:
                pass
            log("t1mux exiting")


SAMPLE = [{"type": "label", "text": "DEMO APP", "w": 230},
          {"type": "button", "id": "a", "text": "HELLO", "color": "orange"},
          {"type": "button", "id": "b", "text": "COUNT 3", "color": "green"},
          {"type": "slider", "id": "s", "text": "LEVEL", "value": 62, "w": 420, "color": "blue"},
          {"type": "button", "id": "d", "text": "DONE", "color": "red"}]


def selftest():
    n = normalize_layout(SAMPLE)
    assert len(n) == 5 and n[3]["value"] == 62
    for bad in ([{"type": "x"}], [{"type": "button"}], [{"type": "button", "id": ""}],
                [{"type": "label", "text": "x" * 65}], [{"type": "slider", "id": "s", "value": 101}],
                [{"type": "label", "color": "pink"}], "nope", [{"type": "label", "w": True}], [{}] * 25):
        try:
            normalize_layout(bad)
        except ValueError:
            continue
        raise AssertionError("accepted %r" % (bad,))
    rects = dict(place(n, 60))
    assert rects[0][0] == SYS_W + 12 and rects[1][0] > rects[0][0] + rects[0][2]
    c = Canvas(2170, 60)
    draw(c, n, {"a"})
    assert any(c.px)
    print("t1mux selftest ok")


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        selftest()
    elif "--png" in sys.argv:
        cv = Canvas(2170, 60)
        draw(cv, normalize_layout(SAMPLE), {"a"})
        write_png(sys.argv[sys.argv.index("--png") + 1], cv)
    else:
        Mux().run()
