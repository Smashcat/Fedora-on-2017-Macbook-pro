#!/usr/bin/env python3
"""Fake t1bridge hardware service for testing t1mux without touching the real Touch Bar.
Speaks hardware IPC v1 on the socket given as argv[1]; accepts one client at a time, like the real one.
Commands on stdin (each answered by one line):
  status              -> "connected=0|1 frames=N"
  down CID X Y | move CID X Y | up CID   -> sends an input frame to the client
  dump FILE.png       -> writes the last submitted frame
  quit"""
import array
import mmap
import os
import select
import socket
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
from t1proto import (ACK, ERROR, HELLO, TAPKEYS, HELLO_ACK, INPUT, REGISTER, RELEASED, SUBMIT, Canvas, pack, pack_input,
                     unpack, write_png)

W, H = 2170, 60
path = sys.argv[1]
if os.path.exists(path):
    os.unlink(path)
lst = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
lst.bind(path)
lst.listen(1)
lst.setblocking(False)

client = None
buffers = {}
latest = None
frames = 0
taps = []
contacts = {}


def drop():
    global client, buffers, contacts
    if client:
        client.close()
    client, buffers, contacts = None, {}, {}


def send_input():
    flat = [(cid, True, True, x, y) for cid, (x, y) in sorted(contacts.items())]
    client.send(pack(INPUT, 0, pack_input(0, False, flat)))


def handle_packet():
    global latest, frames
    data, anc, _flags, _ = client.recvmsg(65536, 256)
    if not data:
        return drop()
    ptype, rid, payload = unpack(data)
    fds = [a for lvl, typ, a in anc if lvl == socket.SOL_SOCKET and typ == socket.SCM_RIGHTS]
    if ptype == HELLO:
        minor = min(struct.unpack_from("<H", payload)[0], 1)
        client.send(pack(HELLO_ACK, rid, struct.pack("<HHIIII", minor, 0, W, H, 1, 3)))
    elif ptype == REGISTER:
        bid, stride, length = struct.unpack("<IIQ", payload)
        fd = array.array("i", fds[0][:4])[0]
        buffers[bid] = mmap.mmap(fd, length, prot=mmap.PROT_READ)
        os.close(fd)
        client.send(pack(ACK, rid))
    elif ptype == SUBMIT:
        bid, fid, _n = struct.unpack_from("<IQI", payload)
        if bid not in buffers:
            return client.send(pack(ERROR, rid, struct.pack("<I", 5)))
        client.send(pack(ACK, rid))
        latest = bytes(buffers[bid][:])
        frames += 1
        client.send(pack(RELEASED, 0, struct.pack("<IQ", bid, fid)))
    elif ptype == TAPKEYS:
        taps.append(struct.unpack("<B3xHHHH", payload)[1])
        client.send(pack(ACK, rid))
    else:
        client.send(pack(ERROR, rid, struct.pack("<I", 1)))


def command(line):
    global contacts
    parts = line.split()
    if not parts:
        return "ok"
    op = parts[0]
    if op == "status":
        return "connected=%d frames=%d taps=%s" % (1 if client else 0, frames, ",".join(map(str, taps)))
    if op == "quit":
        raise SystemExit
    if op == "dump":
        cv = Canvas(W, H, buffer=bytearray(latest or bytes(W * H * 4)))
        write_png(parts[1], cv)
        return "ok"
    if not client:
        return "no client"
    if op in ("down", "move"):
        contacts[int(parts[1])] = (int(parts[2]), int(parts[3]))
    elif op == "up":
        contacts.pop(int(parts[1]), None)
    else:
        return "unknown"
    send_input()
    return "ok"


print("ready", flush=True)
while True:
    # Like the real service: new connections are only accepted while nobody is connected.
    watch = [sys.stdin] + ([client] if client else [lst])
    ready, _, _ = select.select(watch, [], [], 1.0)
    for s in ready:
        if s is sys.stdin:
            line = sys.stdin.readline()
            if not line:
                raise SystemExit
            print(command(line), flush=True)
        elif s is lst:
            client, _ = lst.accept()
        elif s is client:
            try:
                handle_packet()
            except (ValueError, OSError):
                drop()
