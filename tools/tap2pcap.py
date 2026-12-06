#!/usr/bin/env python3
"""tap2pcap: turn a webhid-tap.js log into a usbmon pcap that usb-rea can read.

macOS on Apple Silicon has no usbmon and no USBPcap, but a vendor configurator
that runs in Chrome talks WebHID, and WebHID can be tapped from the page. Each
report becomes one usbmon record (LINKTYPE_USB_LINUX_MMAPPED, 64-byte header):
output reports as interrupt OUT submissions, input reports as interrupt IN
completions, with the report ID as the first byte as on the wire. The HID
report descriptor, if given, goes in first as a GET_DESCRIPTOR(0x22) control
transfer so `usb-rea hid` and the report can name each report.

Endpoint numbers and bus/device addresses are made up: WebHID does not expose
them. Everything else (bytes, order, timing) is what the page sent and got.

  tap2pcap.py webhid-tap.json out.pcap [--descriptor if1.bin --interface 1]
              [--redact TEXT ...] [--redact-hex HEX ...]
Writes out.pcap and out.pcap.actions.json (the marks, for usb-rea --actions).
"""
import argparse, json, struct

BUS, DEV, EP_OUT, EP_IN = 1, 5, 0x02, 0x82
_seq = 0


def record(ts, ev, xtype, ep, data, setup=None):
    global _seq
    _seq += 1
    sec, usec = int(ts), int(round((ts - int(ts)) * 1e6))
    flag_setup = b"\x00" if setup else b"-"
    hdr = struct.pack("<QcBBBHccqiiII8s", _seq, ev, xtype, ep, DEV, BUS, flag_setup,
                      b"\x00" if data else b"<", sec, usec, 0, len(data), len(data),
                      setup or b"\x00" * 8)
    hdr += struct.pack("<iiII", 0, 0, 0, 0)  # interval, start_frame, xfer_flags, ndesc
    rec = hdr + data
    return struct.pack("<IIII", sec, usec, len(rec), len(rec)) + rec


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("log"); ap.add_argument("out")
    ap.add_argument("--descriptor"); ap.add_argument("--interface", type=int, default=1)
    ap.add_argument("--redact", action="append", default=[], help="text to mask (ASCII and UTF-16LE)")
    ap.add_argument("--redact-hex", action="append", default=[], help="raw bytes to mask")
    a = ap.parse_args()

    d = json.load(open(a.log))
    log, marks = d["log"], [m for m in d["marks"] if m.get("end")]
    secrets = [bytes.fromhex(h) for h in a.redact_hex]
    for t in a.redact:
        secrets += [t.encode(), t.encode("utf-16le")]

    def scrub(b):
        for s in secrets:  # same length, so offsets and lengths stay valid
            b = b.replace(s, (b"X" * len(s)) if s.isascii() and b"\x00" not in s
                          else b"X\x00" * (len(s) // 2))
        return b

    out = [struct.pack("<IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, 65535, 220)]
    t0 = log[0]["t"] - 0.5 if log else 0.0
    if a.descriptor:
        desc = open(a.descriptor, "rb").read()
        setup = struct.pack("<BBHHH", 0x81, 0x06, 0x2200, a.interface, len(desc))
        out.append(record(t0, b"S", 2, 0x80, b"", setup))
        out.append(record(t0 + 0.001, b"C", 2, 0x80, desc))
    hits = 0
    for e in log:
        raw = bytes([e["id"]]) + bytes.fromhex(e["data"])
        clean = scrub(raw); hits += clean != raw
        if e["dir"] == "out":
            out.append(record(e["t"], b"S", 1, EP_OUT, clean))
        else:
            out.append(record(e["t"], b"C", 1, EP_IN, clean))
    open(a.out, "wb").write(b"".join(out))
    json.dump([{"label": m["label"], "start": m["start"], "end": m["end"]} for m in marks],
              open(a.out + ".actions.json", "w"), indent=1)
    print(f"{len(log)} reports -> {a.out} ({hits} redacted), {len(marks)} actions")


if __name__ == "__main__":
    main()
