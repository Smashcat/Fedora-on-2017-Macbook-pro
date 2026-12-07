#!/usr/bin/env python3
"""Convert Broadcom Intel-HEX firmware (as shipped in macOS /usr/share/firmware/bluetooth)
into the .hcd format Linux's btbcm driver loads.

An .hcd file is a stream of raw HCI command packets (no packet-type byte):
    opcode (2 bytes LE) | parameter length (1 byte) | parameters
Same conversion as BlueZ's hex2hcd:
    - each data record      -> Write_RAM  (opcode 0xFC4C), params = 4-byte LE address + data
    - end-of-file record    -> Launch_RAM (opcode 0xFC4E), params = 0xFFFFFFFF

Usage: hex2hcd.py OUT.hcd IN1.hex [IN2.hex ...]
With several inputs the commands are concatenated, each input ending in its own Launch_RAM.
"""
import struct
import sys

WRITE_RAM = 0xFC4C
LAUNCH_RAM = 0xFC4E


def hci_cmd(opcode, params):
    if len(params) > 255:
        raise ValueError("HCI parameter block too long")
    return struct.pack("<HB", opcode, len(params)) + params


def convert(path):
    out = bytearray()
    upper = 0          # extended linear address (upper 16 bits)
    seg = 0            # extended segment address (type 02), shifted
    nwrites = 0
    saw_eof = False
    with open(path, "r") as f:
        for lineno, line in enumerate(f, 1):
            line = line.strip()
            if not line or line == "$":   # Apple's MiniDriver .hex starts with a lone '$'
                continue
            if not line.startswith(":"):
                raise ValueError(f"{path}:{lineno}: not an Intel HEX record")
            raw = bytes.fromhex(line[1:])
            count, addr, rtype = raw[0], (raw[1] << 8) | raw[2], raw[3]
            data = raw[4:4 + count]
            if len(data) != count or len(raw) != count + 5:
                raise ValueError(f"{path}:{lineno}: bad record length")
            if sum(raw) & 0xFF:
                raise ValueError(f"{path}:{lineno}: checksum mismatch")
            if rtype == 0x00:                      # data
                full = (upper << 16) + seg + addr
                out += hci_cmd(WRITE_RAM, struct.pack("<I", full) + data)
                nwrites += 1
            elif rtype == 0x01:                    # EOF
                saw_eof = True
                break
            elif rtype == 0x02:                    # extended segment address
                seg = ((data[0] << 8) | data[1]) << 4
            elif rtype == 0x04:                    # extended linear address
                upper = (data[0] << 8) | data[1]
                seg = 0
            elif rtype in (0x03, 0x05):            # start addresses: ignored (Launch uses 0xFFFFFFFF)
                pass
            else:
                raise ValueError(f"{path}:{lineno}: unsupported record type {rtype:#x}")
    if not saw_eof:
        # Apple's BCM20703-Updater.hex ends without an EOF record; treat end of file as EOF.
        print(f"note: {path} has no end-of-file record; treating end of file as the end", file=sys.stderr)
    out += hci_cmd(LAUNCH_RAM, struct.pack("<I", 0xFFFFFFFF))
    return bytes(out), nwrites


def main():
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    outpath, inputs = sys.argv[1], sys.argv[2:]
    blob = bytearray()
    for p in inputs:
        part, n = convert(p)
        print(f"{p}: {n} Write_RAM commands, {len(part)} bytes")
        blob += part
    with open(outpath, "wb") as f:
        f.write(blob)
    print(f"wrote {outpath} ({len(blob)} bytes)")


if __name__ == "__main__":
    main()
