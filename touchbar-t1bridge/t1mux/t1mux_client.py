"""Client library for t1mux. An app takes the Touch Bar, shows a layout, gets touch events, and gives it back.

    from t1mux_client import TouchbarClient
    tb = TouchbarClient()
    tb.acquire("My app", [{"type": "button", "id": "go", "text": "GO", "color": "green"}])
    while True:
        ev = tb.next_event()                 # blocks; raises EOFError if t1mux goes away
        if ev["event"] == "press" and ev["id"] == "go": ...
    tb.release()                             # or just exit: a closed connection releases the Touch Bar

To draw your own pixels (graphs, animation) instead of using widgets:

    surface = tb.acquire_canvas("My app")            # surface.width, .height, .stride and shared .buffers
    i = surface.take()                                # a buffer you may draw into, or None: wait for an event
    ... write XRGB8888 pixels into surface.buffers[i] ...
    surface.submit(i)                                 # shown; the buffer is yours again after its "free" event

See t1mux.py for the message and widget reference."""
import json
import mmap
import os
import select
import socket


def default_path():
    return os.environ.get("T1MUX_SOCKET") or os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/tmp"), "t1mux.sock")


class Surface:
    """The shared frame buffers of a canvas app."""

    def __init__(self, client, width, height, stride, count):
        self.client, self.width, self.height, self.stride = client, width, height, stride
        self.fds, self.buffers = [], []
        for i in range(count):
            fd = os.memfd_create("t1canvas-%d" % i, os.MFD_CLOEXEC)
            os.ftruncate(fd, stride * height)
            self.fds.append(fd)
            self.buffers.append(mmap.mmap(fd, stride * height))
        self.free = list(range(count))

    def take(self):
        return self.free.pop(0) if self.free else None

    def submit(self, index):
        self.client._send({"op": "frame", "buffer": index})


class TouchbarClient:
    def __init__(self, path=None):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self.sock.connect(path or default_path())
        self.surface = None
        self.backlog = []

    def fileno(self):
        return self.sock.fileno()

    def _send(self, obj):
        self.sock.send(json.dumps(obj).encode())

    def acquire(self, name, layout, theme=None):
        self._send({"op": "acquire", "name": name, "layout": layout, "theme": theme})

    def acquire_canvas(self, name, buffers=2, theme=None, timeout=5.0):
        """Take the Touch Bar to draw on it yourself. Returns a Surface; raises OSError if t1mux refuses."""
        self._send({"op": "acquire", "name": name, "canvas": True, "theme": theme})
        early = []
        while True:
            ev = self.next_event(timeout)
            if ev is None or ev["event"] == "error":
                raise OSError("t1mux did not give a canvas: %s" % (ev or {}).get("msg", "no reply (is t1mux up to date?)"))
            if ev["event"] == "canvas":
                break
            early.append(ev)
        self.surface = Surface(self, ev["width"], ev["height"], ev["stride"], buffers)
        socket.send_fds(self.sock, [json.dumps({"op": "buffers"}).encode()], self.surface.fds)
        self.backlog = early
        return self.surface

    def update(self, layout, theme=None):
        self._send({"op": "update", "layout": layout, "theme": theme})

    def release(self):
        self._send({"op": "release"})

    def next_event(self, timeout=None):
        """The next event dict, or None if the timeout passes. Raises EOFError if t1mux has gone."""
        if self.backlog:
            return self.backlog.pop(0)
        if timeout is not None and not select.select([self.sock], [], [], timeout)[0]:
            return None
        data = self.sock.recv(16384)
        if not data:
            raise EOFError("t1mux closed the connection")
        ev = json.loads(data.decode())
        if ev.get("event") == "free" and self.surface:
            self.surface.free.append(ev["buffer"])
        return ev

    def close(self):
        self.sock.close()


def run(name, layout, on_event=None, tick=None, interval=1.0, path=None):
    """Run a simple app until the user taps BACK, the process is interrupted, or t1mux goes away.
    layout() returns the widget list; on_event(ev) and tick() return True when the layout should be redrawn."""
    import time
    tb = TouchbarClient(path)
    tb.acquire(name, layout())
    due = time.monotonic() + interval
    try:
        while True:
            ev = tb.next_event(timeout=max(0.0, due - time.monotonic()) if tick else None)
            dirty = False
            if ev:
                kind = ev.get("event")
                if kind == "dismissed":
                    return
                dirty = kind == "resumed" or bool(on_event and on_event(ev))
            if tick and time.monotonic() >= due:
                due = time.monotonic() + interval
                dirty = bool(tick()) or dirty
            if dirty:
                tb.update(layout())
    except (EOFError, KeyboardInterrupt, BrokenPipeError):
        pass
    finally:
        try:
            tb.release()
        except OSError:
            pass
