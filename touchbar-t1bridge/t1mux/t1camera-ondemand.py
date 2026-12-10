#!/usr/bin/env python3
"""On-demand T1 camera bridge.

The T1 camera only offers H.264 in the Touch Bar configuration. This daemon owns the virtual camera /dev/video10
(v4l2loopback) for its whole life, so the device never disappears under an app. While nobody has the virtual camera
open it writes a black frame a few times a second and the real camera is OFF (indicator dark). When an app opens
the virtual camera, it starts ffmpeg (software H.264 decode of /dev/video0) and copies the frames in. A few seconds
after the last app closes it, the real camera is stopped again.

While idle it sleeps: an inotify watch on the virtual camera wakes it when an app opens or closes the device, and
it only does a slow safety scan (T1CAM_IDLE_SCAN) in case an event was missed. Walking /proc is the expensive part,
so it is never done on a short timer while nothing is happening.

Environment: T1CAM_WIDTH / T1CAM_HEIGHT (default 1280x720), T1CAM_GRACE seconds (default 4),
T1CAM_IDLE_SCAN seconds between safety scans while idle (default 5),
T1CAM_VIRTUAL (/dev/video10), T1CAM_SOURCE (/dev/video0).
"""
import ctypes
import fcntl
import os
import select
import signal
import socket
import struct
import subprocess
import sys
import time

W = int(os.environ.get("T1CAM_WIDTH", "1280"))
H = int(os.environ.get("T1CAM_HEIGHT", "720"))
GRACE = float(os.environ.get("T1CAM_GRACE", "4"))
IDLE_SCAN = float(os.environ.get("T1CAM_IDLE_SCAN", "5"))   # safety scan while idle (an inotify event also triggers one)
ACTIVE_SCAN = 1.0                                   # how often to look for readers while the camera is running
EVENT_DELAY = 0.3                                   # after an open/close event, scan once the dust has settled
IN_OPEN, IN_CLOSE = 0x20, 0x18                      # IN_CLOSE_WRITE | IN_CLOSE_NOWRITE
VIRTUAL = os.environ.get("T1CAM_VIRTUAL", "/dev/video10")
SOURCE = os.environ.get("T1CAM_SOURCE", "/dev/video0")
FRAME = W * H * 2                                   # YUYV
BLACK = b"\x10\x80" * (W * H)

VIDIOC_S_FMT = 0xC0D05605
V4L2_BUF_TYPE_VIDEO_OUTPUT = 2
V4L2_PIX_FMT_YUYV = 0x56595559                      # 'YUYV'
V4L2_FIELD_NONE = 1


def log(*a):
    print("t1camera:", *a, file=sys.stderr, flush=True)


def notify(msg):
    path = os.environ.get("NOTIFY_SOCKET")
    if not path:
        return
    s = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    try:
        s.connect("\0" + path[1:] if path.startswith("@") else path)
        s.send(msg.encode())
    except OSError:
        pass
    finally:
        s.close()


def set_format(fd):
    buf = bytearray(208)                            # struct v4l2_format on 64-bit
    struct.pack_into("<I", buf, 0, V4L2_BUF_TYPE_VIDEO_OUTPUT)
    # struct v4l2_pix_format at offset 8: width height pixelformat field bytesperline sizeimage colorspace
    struct.pack_into("<7I", buf, 8, W, H, V4L2_PIX_FMT_YUYV, V4L2_FIELD_NONE, W * 2, FRAME, 8)   # 8 = V4L2_COLORSPACE_REC709? use SRGB(8)
    fcntl.ioctl(fd, VIDIOC_S_FMT, buf)


def watch_opens(path):
    """A non-blocking inotify fd that becomes readable when `path` is opened or closed, or None if that fails."""
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        fd = libc.inotify_init1(os.O_NONBLOCK | os.O_CLOEXEC)
        if fd < 0:
            return None
        if libc.inotify_add_watch(fd, os.fsencode(path), IN_OPEN | IN_CLOSE) < 0:
            os.close(fd)
            return None
        return fd
    except (OSError, AttributeError):
        return None


def readers_of(path, own_pid):
    """Pids (of this user) that have `path` open, other than ourselves."""
    found = set()
    try:
        pids = [p for p in os.listdir("/proc") if p.isdigit()]
    except OSError:
        return found
    for p in pids:
        if int(p) == own_pid:
            continue
        try:
            for fdn in os.listdir("/proc/%s/fd" % p):
                try:
                    if os.readlink("/proc/%s/fd/%s" % (p, fdn)) == path:
                        found.add(int(p))
                        break
                except OSError:
                    continue
        except OSError:
            continue                                # not ours, or gone
    return found


class Bridge:
    def __init__(self):
        self.vfd = os.open(VIRTUAL, os.O_RDWR)
        set_format(self.vfd)
        self.child = None
        self.buf = bytearray()
        self.running = True
        self.last_reader = 0.0
        self.next_scan = 0.0
        self.next_black = 0.0
        self.child_started = 0.0
        self.retry_at = 0.0
        self.frames = 0
        self.ifd = watch_opens(VIRTUAL)             # after our own open, so we never see ourselves
        self.wake_r, self.wake_w = os.pipe()        # lets SIGTERM interrupt the idle sleep
        os.set_blocking(self.wake_r, False)
        os.set_blocking(self.wake_w, False)

    def poke(self, *_):
        self.running = False
        try:
            os.write(self.wake_w, b"x")
        except OSError:
            pass

    def drain_events(self):
        """True if the virtual camera was opened or closed since last time."""
        if self.ifd is None:
            return False
        got = False
        try:
            while os.read(self.ifd, 4096):
                got = True
        except BlockingIOError:
            pass
        except OSError:
            self.ifd = None                         # fall back to polling
        return got

    def write_frame(self, data):
        try:
            os.write(self.vfd, data)
        except BlockingIOError:
            pass

    def start_camera(self):
        now = time.monotonic()
        if now < self.retry_at:
            return
        self.retry_at = now + 3.0
        cmd = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-fflags", "nobuffer", "-flags", "low_delay",
               "-f", "v4l2", "-input_format", "h264", "-video_size", "%dx%d" % (W, H), "-framerate", "30", "-i", SOURCE,
               "-pix_fmt", "yuyv422", "-f", "rawvideo", "-"]
        self.child = subprocess.Popen(cmd, stdout=subprocess.PIPE, stdin=subprocess.DEVNULL, bufsize=0)
        self.buf = bytearray()
        self.child_started = now
        self.frames = 0
        log("camera started (pid %d)" % self.child.pid)

    def stop_camera(self):
        if not self.child:
            return
        self.child.terminate()
        try:
            self.child.wait(3)
        except subprocess.TimeoutExpired:
            self.child.kill()
            self.child.wait()
        self.child.stdout.close()
        self.child = None
        self.buf = bytearray()
        log("camera stopped")

    def run(self):
        signal.signal(signal.SIGTERM, self.poke)
        signal.signal(signal.SIGINT, self.poke)
        self.write_frame(BLACK)
        notify("READY=1")
        log("ready: %dx%d on %s, camera off until an app opens it (%s)"
            % (W, H, VIRTUAL, "inotify" if self.ifd is not None else "polling"))
        own = os.getpid()
        idle_scan = IDLE_SCAN if self.ifd is not None else 0.5
        try:
            while self.running:
                now = time.monotonic()
                if self.drain_events():
                    if not self.child:
                        self.write_frame(BLACK)     # an app just opened it: give it something to start with
                    self.next_scan = min(self.next_scan, now + EVENT_DELAY)
                scanned = False
                if now >= self.next_scan:
                    scanned = True
                    self.next_scan = now + (ACTIVE_SCAN if self.child else idle_scan)
                    if readers_of(VIRTUAL, own):
                        self.last_reader = now
                        if not self.child:
                            self.start_camera()
                    elif self.child and now - self.last_reader > GRACE:
                        self.stop_camera()
                if self.child and self.child.poll() is not None:
                    log("camera process ended (status %s)" % self.child.returncode)
                    self.stop_camera()
                if self.child:
                    ready, _, _ = select.select([self.child.stdout], [], [], 0.1)
                    if ready:
                        data = os.read(self.child.stdout.fileno(), 1 << 21)
                        if not data:
                            self.stop_camera()
                            continue
                        self.buf += data
                        while len(self.buf) >= FRAME:
                            self.write_frame(bytes(self.buf[:FRAME]))
                            del self.buf[:FRAME]
                            self.frames += 1
                    elif self.frames == 0 and now >= self.next_black:      # while the camera warms up
                        self.next_black = now + 0.2
                        self.write_frame(BLACK)
                else:
                    if scanned:
                        self.write_frame(BLACK)
                    timeout = max(0.0, self.next_scan - time.monotonic())
                    if self.ifd is not None:
                        select.select([self.ifd, self.wake_r], [], [], timeout)
                    else:
                        select.select([self.wake_r], [], [], min(timeout, 0.25))
        finally:
            self.stop_camera()
            os.close(self.vfd)
            log("exiting")


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        assert FRAME == W * H * 2 and len(BLACK) == FRAME
        buf = bytearray(208)
        struct.pack_into("<I", buf, 0, 2)
        struct.pack_into("<7I", buf, 8, 1280, 720, V4L2_PIX_FMT_YUYV, 1, 2560, FRAME, 8)
        assert struct.unpack_from("<I", buf, 8)[0] == 1280 and struct.unpack_from("<I", buf, 16)[0] == 0x56595559
        print("t1camera-ondemand selftest ok")
    else:
        Bridge().run()
