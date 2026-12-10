"""Shared pieces for the t1bridge Touch Bar tools: hardware IPC v1 packets, a tiny canvas with a bitmap font,
a memfd frame buffer, and a hardware-service client. Standard library only."""
import array
import fcntl
import mmap
import os
import socket
import struct
import sys
import time
import zlib

HW_SOCKET_PATH = "/run/t1bridge/touchbar.sock"
MAGIC = b"T1HW"
HEADER = struct.Struct("<4sHHII")          # magic, major, type, payload length, request id
MAJOR, MINOR = 1, 1

HELLO, REGISTER, SUBMIT, TAPKEYS = 0x0001, 0x0002, 0x0003, 0x0004
HELLO_ACK, ACK, ERROR = 0x8001, 0x8002, 0x8003
RELEASED, INPUT = 0x9001, 0x9002
FEATURE_MEMFD, FEATURE_INPUT, FEATURE_KEYS = 0x01, 0x02, 0x04
KEYCODES = {"esc": 1, **{"f%d" % i: 58 + i for i in range(1, 11)}, "f11": 87, "f12": 88}   # all that minor 0 allows
ERRORS = {1: "unsupported message", 2: "unsupported feature", 3: "resource limit", 4: "invalid buffer",
          5: "unknown buffer", 6: "buffer busy", 7: "action denied", 8: "device unavailable",
          9: "I/O failure", 10: "internal failure"}
F_ADD_SEALS = 1033
F_SEAL_SEAL, F_SEAL_SHRINK, F_SEAL_GROW = 0x1, 0x2, 0x4


def log(*a):
    print("t1:", *a, file=sys.stderr, flush=True)


# ---------------------------------------------------------------- packets
def pack(ptype, rid, payload=b""):
    return HEADER.pack(MAGIC, MAJOR, ptype, len(payload), rid) + payload


def unpack(data):
    if len(data) < HEADER.size:
        raise ValueError("short packet")
    magic, major, ptype, length, rid = HEADER.unpack_from(data)
    if magic != MAGIC or major != MAJOR or length != len(data) - HEADER.size:
        raise ValueError("bad header")
    return ptype, rid, data[HEADER.size:]


def pack_input(ns, fn, contacts):
    body = struct.pack("<QBBH", ns, 1 if fn else 0, len(contacts), 0)
    for cid, tip, in_range, x, y in contacts:
        body += struct.pack("<BBBBII", cid, 1 if tip else 0, 1 if in_range else 0, 0, x, y)
    return body


def parse_input(payload):
    ns, fn, count, _ = struct.unpack_from("<QBBH", payload)
    contacts = []
    for i in range(count):
        cid, tip, in_range, _r, x, y = struct.unpack_from("<BBBBII", payload, 12 + 12 * i)
        contacts.append((cid, bool(tip), bool(in_range), x, y))
    return ns, bool(fn), contacts


# ---------------------------------------------------------------- font and canvas
_G = {
    "0": "01110 10001 10011 10101 11001 10001 01110", "1": "00100 01100 00100 00100 00100 00100 01110",
    "2": "01110 10001 00001 00010 00100 01000 11111", "3": "11110 00001 00001 01110 00001 00001 11110",
    "4": "00010 00110 01010 10010 11111 00010 00010", "5": "11111 10000 11110 00001 00001 10001 01110",
    "6": "00110 01000 10000 11110 10001 10001 01110", "7": "11111 00001 00010 00100 01000 01000 01000",
    "8": "01110 10001 10001 01110 10001 10001 01110", "9": "01110 10001 10001 01111 00001 00010 01100",
    "A": "01110 10001 10001 11111 10001 10001 10001", "B": "11110 10001 10001 11110 10001 10001 11110",
    "C": "01110 10001 10000 10000 10000 10001 01110", "D": "11110 10001 10001 10001 10001 10001 11110",
    "E": "11111 10000 10000 11110 10000 10000 11111", "F": "11111 10000 10000 11110 10000 10000 10000",
    "G": "01110 10001 10000 10111 10001 10001 01111", "H": "10001 10001 10001 11111 10001 10001 10001",
    "I": "01110 00100 00100 00100 00100 00100 01110", "J": "00111 00010 00010 00010 00010 10010 01100",
    "K": "10001 10010 10100 11000 10100 10010 10001", "L": "10000 10000 10000 10000 10000 10000 11111",
    "M": "10001 11011 10101 10101 10001 10001 10001", "N": "10001 11001 10101 10011 10001 10001 10001",
    "O": "01110 10001 10001 10001 10001 10001 01110", "P": "11110 10001 10001 11110 10000 10000 10000",
    "Q": "01110 10001 10001 10001 10101 10010 01101", "R": "11110 10001 10001 11110 10100 10010 10001",
    "S": "01111 10000 10000 01110 00001 00001 11110", "T": "11111 00100 00100 00100 00100 00100 00100",
    "U": "10001 10001 10001 10001 10001 10001 01110", "V": "10001 10001 10001 10001 10001 01010 00100",
    "W": "10001 10001 10001 10101 10101 11011 10001", "X": "10001 10001 01010 00100 01010 10001 10001",
    "Y": "10001 10001 01010 00100 00100 00100 00100", "Z": "11111 00001 00010 00100 01000 10000 11111",
    ":": "00000 00100 00000 00000 00000 00100 00000", "-": "00000 00000 00000 11111 00000 00000 00000",
    ".": "00000 00000 00000 00000 00000 01100 01100", "+": "00000 00100 00100 11111 00100 00100 00000",
    "%": "11001 11010 00010 00100 01000 01011 10011", "/": "00001 00010 00010 00100 01000 01000 10000",
    "!": "00100 00100 00100 00100 00100 00000 00100", "?": "01110 10001 00001 00010 00100 00000 00100",
    "_": "00000 00000 00000 00000 00000 00000 11111", "=": "00000 00000 11111 00000 11111 00000 00000",
    "<": "00010 00100 01000 10000 01000 00100 00010", ">": "01000 00100 00010 00001 00010 00100 01000",
    " ": "00000 00000 00000 00000 00000 00000 00000",
}
GLYPHS = {k: v.split() for k, v in _G.items()}


def color(r, g, b):
    return bytes((b, g, r, 0))             # XRGB8888 little-endian: B, G, R, ignored


BLACK, WHITE = color(0, 0, 0), color(255, 255, 255)


class Canvas:
    def __init__(self, width, height, buffer=None):
        self.w, self.h = width, height
        self.px = buffer if buffer is not None else bytearray(width * height * 4)

    def rect(self, x, y, w, h, c):
        x0, y0, x1, y1 = max(x, 0), max(y, 0), min(x + w, self.w), min(y + h, self.h)
        if x1 <= x0 or y1 <= y0:
            return
        row = c * (x1 - x0)
        for yy in range(y0, y1):
            off = (yy * self.w + x0) * 4
            self.px[off:off + len(row)] = row

    def text(self, x, y, s, scale, c):
        for ch in s.upper():
            for gy, line in enumerate(GLYPHS.get(ch, GLYPHS["?"])):
                for gx, bit in enumerate(line):
                    if bit == "1":
                        self.rect(x + gx * scale, y + gy * scale, scale, scale, c)
            x += 6 * scale

    @staticmethod
    def text_width(s, scale):
        return max(0, 6 * scale * len(s) - scale)

    def rrect(self, x, y, w, h, r, c):
        """A filled rectangle with corners rounded to radius r (pixels)."""
        r = max(0, min(r, w // 2, h // 2))
        if r == 0:
            self.rect(x, y, w, h, c)
            return
        for dy in range(h):
            edge = dy if dy < r else (h - 1 - dy if dy >= h - r else r)
            if edge < r:
                d = r - edge - 0.5
                inset = r - int((r * r - d * d) ** 0.5 + 0.5)
            else:
                inset = 0
            self.rect(x + inset, y + dy, w - 2 * inset, 1, c)

    def blit(self, x, y, icon, tint=None):
        """Draw an icon (w, h, RGBA bytes) with alpha blending. Parts outside the canvas are skipped.
        With tint=(r, g, b) only the icon's alpha is used and it is drawn in that colour (for text images)."""
        w, h, rgba = icon
        for iy in range(h):
            yy = y + iy
            if not 0 <= yy < self.h:
                continue
            for ix in range(w):
                xx = x + ix
                if not 0 <= xx < self.w:
                    continue
                s = (iy * w + ix) * 4
                a = rgba[s + 3]
                if a == 0:
                    continue
                d = (yy * self.w + xx) * 4
                sr, sg, sb = tint if tint else (rgba[s], rgba[s + 1], rgba[s + 2])
                if a == 255:
                    self.px[d:d + 3] = bytes((sb, sg, sr))
                else:
                    for k, src in ((0, sb), (1, sg), (2, sr)):
                        self.px[d + k] = (src * a + self.px[d + k] * (255 - a)) // 255


MAX_ICON_BYTES, MAX_ICON_SIDE = 256 * 1024, 128


def read_png_rgba(path, max_w=MAX_ICON_SIDE, max_h=MAX_ICON_SIDE):
    """(width, height, RGBA bytes) from an 8-bit RGBA, non-interlaced PNG, or None if it is anything else or too big.
    TouchDeck writes its icons in exactly this form; this keeps the renderer free of image libraries."""
    try:
        if os.path.getsize(path) > MAX_ICON_BYTES:
            return None
        with open(path, "rb") as f:
            data = f.read()
        if data[:8] != b"\x89PNG\r\n\x1a\n":
            return None
        pos, idat, hdr = 8, [], None
        while pos + 8 <= len(data):
            n, tag = struct.unpack(">I4s", data[pos:pos + 8])
            body = data[pos + 8:pos + 8 + n]
            pos += 12 + n
            if tag == b"IHDR":
                hdr = struct.unpack(">IIBBBBB", body)
            elif tag == b"IDAT":
                idat.append(body)
            elif tag == b"IEND":
                break
        if not hdr or hdr[2:] != (8, 6, 0, 0, 0):
            return None
        w, h = hdr[0], hdr[1]
        if not 0 < w <= max_w or not 0 < h <= max_h:
            return None
        raw = zlib.decompress(b"".join(idat))
        stride, bpp = w * 4, 4
        if len(raw) != h * (stride + 1):
            return None
        out, prev = bytearray(), bytearray(stride)
        for y in range(h):
            ft = raw[y * (stride + 1)]
            line = bytearray(raw[y * (stride + 1) + 1:(y + 1) * (stride + 1)])
            if ft == 1:
                for i in range(bpp, stride):
                    line[i] = (line[i] + line[i - bpp]) & 255
            elif ft == 2:
                for i in range(stride):
                    line[i] = (line[i] + prev[i]) & 255
            elif ft == 3:
                for i in range(stride):
                    left = line[i - bpp] if i >= bpp else 0
                    line[i] = (line[i] + ((left + prev[i]) >> 1)) & 255
            elif ft == 4:
                for i in range(stride):
                    a = line[i - bpp] if i >= bpp else 0
                    b = prev[i]
                    c = prev[i - bpp] if i >= bpp else 0
                    p = a + b - c
                    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                    pred = a if pa <= pb and pa <= pc else (b if pb <= pc else c)
                    line[i] = (line[i] + pred) & 255
            elif ft != 0:
                return None
            out += line
            prev = line
        return w, h, bytes(out)
    except (OSError, zlib.error, struct.error, IndexError):
        return None


def write_png(path, canvas):
    stride = canvas.w * 4
    raw = bytearray()
    for y in range(canvas.h):
        row = bytes(canvas.px[y * stride:(y + 1) * stride])
        rgb = bytearray(3 * canvas.w)
        rgb[0::3], rgb[1::3], rgb[2::3] = row[2::4], row[1::4], row[0::4]
        raw += b"\x00" + rgb

    def chunk(tag, data):
        body = tag + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)

    with open(path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", canvas.w, canvas.h, 8, 2, 0, 0, 0))
                + chunk(b"IDAT", zlib.compress(bytes(raw), 6)) + chunk(b"IEND", b""))


# ---------------------------------------------------------------- hardware client
class Closed(Exception):
    pass


class Frame:
    def __init__(self, buffer_id, width, height):
        self.id = buffer_id
        self.size = width * height * 4
        self.fd = os.memfd_create("t1frame-%d" % buffer_id, os.MFD_ALLOW_SEALING | os.MFD_CLOEXEC)
        os.ftruncate(self.fd, self.size)
        self.map = mmap.mmap(self.fd, self.size)
        fcntl.fcntl(self.fd, F_ADD_SEALS, F_SEAL_SHRINK | F_SEAL_GROW | F_SEAL_SEAL)
        self.canvas = Canvas(width, height, buffer=memoryview(self.map))     # draw straight into shared memory

    def close(self):
        self.canvas.px.release()
        self.map.close()
        os.close(self.fd)


class HwClient:
    """One connection to the root hardware service. Call connect(), then pump with poll()."""
    def __init__(self, path=HW_SOCKET_PATH):
        self.path = path
        self.sock = None
        self.rid = 0
        self.free = []
        self.frames = {}
        self.in_flight = {}          # submit request id -> buffer id
        self.frame_id = 0
        self.dirty = True
        self.on_input = lambda fn, contacts: None
        self.width = self.height = 0

    def connect(self, timeout=5.0):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        s.settimeout(timeout)
        s.connect(self.path)
        self.sock = s
        p = self.request(HELLO, struct.pack("<HHQ", MINOR, 0, FEATURE_MEMFD | FEATURE_INPUT | FEATURE_KEYS), expect=HELLO_ACK)
        minor, _r, self.width, self.height, pixfmt, max_buffers = struct.unpack("<HHIIII", p)
        log("hardware connected: minor %d, %dx%d, format %d, %d buffers" % (minor, self.width, self.height, pixfmt, max_buffers))
        if pixfmt != 1:
            raise RuntimeError("unexpected pixel format")
        for bid in range(1, min(max_buffers, 3) + 1):
            f = Frame(bid, self.width, self.height)
            self.request(REGISTER, struct.pack("<IIQ", bid, self.width * 4, f.size), fd=f.fd)
            self.frames[bid] = f
            self.free.append(bid)
        s.setblocking(False)
        self.dirty = True

    def close(self):
        if self.sock:
            self.sock.close()
            self.sock = None
        for f in self.frames.values():
            f.close()
        self.frames, self.free, self.in_flight = {}, [], {}

    def next_rid(self):
        self.rid += 1
        return self.rid

    def send(self, ptype, payload=b"", fd=None):
        rid = self.next_rid()
        data = pack(ptype, rid, payload)
        if fd is None:
            self.sock.send(data)
        else:
            self.sock.sendmsg([data], [(socket.SOL_SOCKET, socket.SCM_RIGHTS, array.array("i", [fd]))])
        return rid

    def recv(self):
        data, _anc, _flags, _ = self.sock.recvmsg(65536, 256)
        if not data:
            raise Closed()
        return unpack(data)

    def request(self, ptype, payload=b"", fd=None, expect=ACK):
        rid = self.send(ptype, payload, fd)
        while True:
            t, r, p = self.recv()
            if r == rid and t == ERROR:
                raise RuntimeError("service error: %s" % ERRORS.get(struct.unpack("<I", p)[0], p))
            if r == rid and t == expect:
                return p
            self.handle(t, r, p)

    def handle(self, ptype, rid, payload):
        if ptype == RELEASED:
            bid, _fid = struct.unpack("<IQ", payload)
            self.free.append(bid)
        elif ptype == INPUT:
            _ns, fn, contacts = parse_input(payload)
            self.on_input(fn, contacts)
        elif ptype == ERROR:
            log("hardware error for request", rid, ERRORS.get(struct.unpack("<I", payload)[0], "?"))
            if rid in self.in_flight:                       # not accepted, so the buffer is still ours
                self.free.append(self.in_flight.pop(rid))
        elif ptype == ACK:
            self.in_flight.pop(rid, None)

    def poll(self):
        """Handle every packet that is waiting. Raises Closed if the service dropped us."""
        while True:
            try:
                self.handle(*self.recv())
            except BlockingIOError:
                return

    def submit(self, bid):
        self.frame_id += 1
        rid = self.send(SUBMIT, struct.pack("<IQI", bid, self.frame_id, 0))     # empty damage = whole frame
        self.in_flight[rid] = bid

    def tap_key(self, name):
        """Press and release one allowed key (Esc, F1-F12) through the root service."""
        self.send(TAPKEYS, struct.pack("<B3xHHHH", 1, KEYCODES[name], 0, 0, 0))

    def present(self, painter):
        """If a frame is waiting to be drawn and a buffer is free: paint into it and submit."""
        if self.dirty and self.free:
            bid = self.free.pop(0)
            painter(self.frames[bid].canvas)
            self.submit(bid)
            self.dirty = False
