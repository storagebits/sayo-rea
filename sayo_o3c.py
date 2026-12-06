#!/usr/bin/env python3
"""Minimal open driver for the SayoDevice O3C (8089:0009) lighting, written from
usb-rea's report plus one fix by hand: the checksum.

Frame (HID output report 0x22, 1024 bytes on the wire):
  0     report id 0x22
  1     0x12 (constant on every frame seen)
  2..3  checksum: u16le sum of every 16-bit LE word of the frame except this one
  4     length of the meaningful part, from byte 4 on (4 = a read, 52 = a lighting write)
  5..   command, then data; zero padding to 1024
Lighting record (as written by sayodevice.com when you edit Light):
  6 0x26, 8..10 effect colour R,G,B, 14 speed (0..100), 15 brightness (0..100)
The device echoes each frame back as input report 0x22: that is the ack.

Changes are live and kept in RAM only: nothing is saved to flash, a replug
restores the stored config. Usage:  python sayo_o3c.py --brightness 80 --speed 20 --color ff0000
"""
import argparse, struct, sys
import hid

VID, PID, RID = 0x8089, 0x0009, 0x22
# Lighting frame captured from the vendor page (colour #7300FF, speed 33, brightness 25)
TEMPLATE = bytes.fromhex(
    "2212" "0000" "34002600" "7300ff01" "05002119" + "00" * 32 + "ffff0000" "96729672")


def checksum(frame: bytes) -> int:
    body = frame[:2] + frame[4:]
    body += b"\x00" * (len(body) & 1)
    return sum(struct.unpack(f"<{len(body) // 2}H", body)) & 0xFFFF


def build(brightness: int, speed: int, rgb: bytes) -> bytes:
    f = bytearray(TEMPLATE)
    f[8:11] = rgb
    f[14], f[15] = speed, brightness
    struct.pack_into("<H", f, 2, checksum(f))
    return bytes(f)


def open_vendor() -> hid.device:
    for d in hid.enumerate(VID, PID):
        if d["usage_page"] == 0xFF12:  # the collection that carries report 0x22
            h = hid.device(); h.open_path(d["path"]); return h
    sys.exit("SayoDevice O3C not found")


def send(frame: bytes) -> bool:
    h = open_vendor()
    try:
        h.write(frame + b"\x00" * (1024 - len(frame)))
        for _ in range(20):  # skip the 0x21 status stream, wait for our echo
            r = bytes(h.read(1024, 200))
            if r[:1] == bytes([RID]):
                return r[:len(frame)] == frame
        return False
    finally:
        h.close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--brightness", type=int, default=25)
    ap.add_argument("--speed", type=int, default=33)
    ap.add_argument("--color", default="7300ff", help="RRGGBB")
    a = ap.parse_args()
    f = build(a.brightness, a.speed, bytes.fromhex(a.color))
    print("frame", f[:16].hex(" "), "...")
    print("acked" if send(f) else "no matching echo")
