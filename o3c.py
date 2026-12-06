"""o3c: live control of the SayoDevice O3C, RAM only (a replug restores the saved config).

Everything here was learnt from captures of sayodevice.com (see README):
  frame   = 0x22 | 0x12 | checksum u16le | length u16le | cmd | index | record
  checksum = u16le sum of every 16-bit word of the frame except itself
  cmd 0x10 = key binding (index 0..5: three keys, knob press, knob left, knob right)
  cmd 0x22 = screen layer of the Main page (index 0..15), 160x80 OLED
  cmd 0x26 = lighting (colour, speed, brightness)
  cmd 0x0d = save to flash (never sent here)
"""
import struct
import hid

VID, PID = 0x8089, 0x0009
_dev = None

# Records as read from my unit; only the bytes we change are patched.
KEYS_ORIG = {
    0: "01000000e803b80b080708076400000000000000005200000000000000500000",
    1: "01000000b80bb80b080708076400000000000000002c00000000000000520000",
    2: "010000008813b80b0807080764000000000000000052000000000000004f0000",
    3: "01000000b603b603f401f401fa00000003000000160000003f00000004000000",
    4: "01010000f401b6038403080784030000030000000a000000030000000a000000",
    5: "010200007805b6038403080784030000030000000b000000030000000b000000",
}
# HID usages; F14/F15 are avoided because macOS maps them to display brightness.
F = {13: 0x68, 16: 0x6B, 17: 0x6C, 18: 0x6D, 19: 0x6E, 20: 0x6F}
STUDIO_MAP = {0: F[13], 1: F[16], 2: F[17], 3: F[20], 4: F[18], 5: F[19]}  # keys 1-3, press, left, right


def checksum(frame: bytes) -> int:
    body = frame[:2] + frame[4:]
    body += b"\x00" * (len(body) & 1)
    return sum(struct.unpack(f"<{len(body) // 2}H", body)) & 0xFFFF


def frame(cmd: int, index: int, record: bytes) -> bytes:
    f = bytearray(b"\x22\x12\x00\x00" + struct.pack("<H", 4 + len(record)) + bytes([cmd, index]) + record)
    struct.pack_into("<H", f, 2, checksum(f))
    return bytes(f)


def _open():
    global _dev
    if _dev is None:
        for d in hid.enumerate(VID, PID):
            if d["usage_page"] == 0xFF12:
                _dev = hid.device(); _dev.open_path(d["path"]); _dev.set_nonblocking(1)
                break
        else:
            raise RuntimeError("SayoDevice O3C not found")
    return _dev


def send(f: bytes):
    dev = _open()
    dev.write(f + b"\x00" * (1024 - len(f)))
    while dev.read(1024):  # drain echoes and the 0x21 stream so the queue never fills
        pass


def bind(index: int, usage: int):
    """Turn key `index` into a plain keyboard key sending HID `usage`."""
    rec = bytearray(bytes.fromhex(KEYS_ORIG[index]).ljust(56, b"\x00"))
    rec[16:20] = b"\x00\x00\x00\x00"      # mode: default (keyboard)
    rec[20:24] = bytes([0, usage, 0, 0])  # modifiers, usage
    send(frame(0x10, index, bytes(rec)))


def studio_keys():
    for i, u in STUDIO_MAP.items():
        bind(i, u)


def restore_keys():
    for i, rec in KEYS_ORIG.items():
        send(frame(0x10, i, bytes.fromhex(rec).ljust(56, b"\x00")))


def rgb565(rgb: str) -> int:
    r, g, b = (int(rgb[i:i + 2], 16) for i in (0, 2, 4))
    return (r >> 3) << 11 | (g >> 2) << 5 | b >> 3


def text_layer(index: int, text: str, x=0, y=0, color="ffffff") -> bytes:
    t = text.encode("ascii", "replace")[:35].ljust(36, b"\x00")
    rec = bytes([4, 0, 0, 0, 1, 1, 0, 0]) + struct.pack("<HHH", x, y, rgb565(color)) + b"\x00" * 6 + t
    return frame(0x22, index, rec)


def empty_layer(index: int) -> bytes:
    return frame(0x22, index, b"\x00" * 56)


def screen(lines, colors=None):
    """Up to 4 lines of ~20 characters on the OLED (layers 1-4; 5-7 cleared)."""
    colors = colors or ["ffffff"] * 4
    for i in range(4):
        line = lines[i] if i < len(lines) else ""
        send(text_layer(1 + i, line, 2, i * 20, colors[i % len(colors)]) if line else empty_layer(1 + i))
    for i in (5, 6, 7):
        send(empty_layer(i))


def light(rgb="7300ff", brightness=25, speed=33):
    # lighting record as sayodevice.com writes it (frame bytes 8..55)
    rec = bytearray(bytes.fromhex("7300ff0105002119" + "00" * 32 + "ffff000096729672"))
    rec[0:3] = bytes.fromhex(rgb)
    rec[6], rec[7] = speed, brightness
    send(frame(0x26, 0, bytes(rec)))


# Main screen layers 1-7 as read from my unit: text, three key-state widgets, three press counters.
SCREEN_ORIG = {
    1: "04000000010100000c00020019fe0000000000005361796f446576696365204f334320763100",
    2: "02000000010100001300140019fe",
    3: "02010000010100004500140019fe",
    4: "02020000010100007700140019fe",
    5: "030000000001060000003c0019fe",
    6: "030100000001060038003c0019fe",
    7: "030200000001060070003c0019fe",
}


def restore_screen():
    for i, rec in SCREEN_ORIG.items():
        send(frame(0x22, i, bytes.fromhex(rec).ljust(56, b"\x00")))


def restore_all():
    restore_keys(); restore_screen(); light()
