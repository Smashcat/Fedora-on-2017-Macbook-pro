"""Client library for t1mux. An app takes the Touch Bar, shows a layout, gets touch events, and gives it back.

    from t1mux_client import TouchbarClient
    tb = TouchbarClient()
    tb.acquire("My app", [{"type": "button", "id": "go", "text": "GO", "color": "green"}])
    while True:
        ev = tb.next_event()                 # blocks; raises EOFError if t1mux goes away
        if ev["event"] == "press" and ev["id"] == "go": ...
    tb.release()                             # or just exit: a closed connection releases the Touch Bar

See t1mux.py for the message and widget reference."""
import json
import os
import select
import socket


def default_path():
    return os.environ.get("T1MUX_SOCKET") or os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/tmp"), "t1mux.sock")


class TouchbarClient:
    def __init__(self, path=None):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self.sock.connect(path or default_path())

    def fileno(self):
        return self.sock.fileno()

    def _send(self, obj):
        self.sock.send(json.dumps(obj).encode())

    def acquire(self, name, layout, theme=None):
        self._send({"op": "acquire", "name": name, "layout": layout, "theme": theme})

    def update(self, layout, theme=None):
        self._send({"op": "update", "layout": layout, "theme": theme})

    def release(self):
        self._send({"op": "release"})

    def next_event(self, timeout=None):
        """The next event dict, or None if the timeout passes. Raises EOFError if t1mux has gone."""
        if timeout is not None and not select.select([self.sock], [], [], timeout)[0]:
            return None
        data = self.sock.recv(16384)
        if not data:
            raise EOFError("t1mux closed the connection")
        return json.loads(data.decode())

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
