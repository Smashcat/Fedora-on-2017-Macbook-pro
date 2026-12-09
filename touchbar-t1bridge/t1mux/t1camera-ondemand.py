#!/usr/bin/env python3
"""On-demand T1 camera bridge.

The T1 camera only offers H.264 in the Touch Bar configuration. This daemon owns the virtual camera /dev/video10
(v4l2loopback) for its whole life, so the device never disappears under an app. While nobody has the virtual camera
open it writes a black frame a few times a second and the real camera is OFF (indicator dark). When an app opens
the virtual camera, it starts ffmpeg (software H.264 decode of /dev/video0) and copies the frames in. A few seconds
after the last app closes it, the real camera is stopped again.

Environment: T1CAM_WIDTH / T1CAM_HEIGHT (default 1280x720), T1CAM_GRACE seconds (default 4),
T1CAM_VIRTUAL (/dev/video10), T1CAM_SOURCE (/dev/video0).
"""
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
        signal.signal(signal.SIGTERM, lambda *_: setattr(self, "running", False))
        signal.signal(signal.SIGINT, lambda *_: setattr(self, "running", False))
        self.write_frame(BLACK)
        notify("READY=1")
        log("ready: %dx%d on %s, camera off until an app opens it" % (W, H, VIRTUAL))
        own = os.getpid()
        try:
            while self.running:
                now = time.monotonic()
                if now >= self.next_scan:
                    self.next_scan = now + 0.25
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
                    if now >= self.next_black:
                        self.next_black = now + 0.25
                        self.write_frame(BLACK)
                    time.sleep(0.05)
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
