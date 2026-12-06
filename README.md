# Taking apart a 3-key macropad with usb-rea, on a Mac

![SayoDevice O3C: three Hall-effect keys, a knob and a small OLED screen](img/device.jpg)

I have a SayoDevice O3C on my desk: three magnetic (Hall-effect) keys, a metal knob, a small OLED screen and blue LEDs under the keycaps. It is configured from a web page, [sayodevice.com](https://sayodevice.com), and that's it: no documentation of the protocol, no SDK.

[usb-rea](https://github.com/emirmrkaljevic/usb-rea) promises to do "the step after Wireshark": you capture the vendor app's USB traffic, label what you clicked, and it infers the protocol and writes a driver. I gave myself one hour and one rule: plug the device in, point the agent at usb-rea, give no other hints.

Here is what came out.

## Problem one: there is no usbmon on a Mac

usb-rea reads captures from **usbmon** (Linux) or **USBPcap** (Windows). An Apple Silicon Mac has neither.

But the vendor app is a web page, and a web page talks to the device over **WebHID**. So instead of sniffing the bus, we sniff the page: [`tools/webhid-tap.js`](tools/webhid-tap.js) wraps `HIDDevice.prototype.sendReport` and friends, plus the `inputreport` events, and logs every report with a timestamp. `__tap.mark("brightness 75")` brackets each action, like `usb-rea mark` does.

Then [`tools/tap2pcap.py`](tools/tap2pcap.py) writes those reports as a real usbmon pcap (`LINKTYPE_USB_LINUX_MMAPPED`): output reports become interrupt OUT transfers, input reports interrupt IN completions, report ID first as on the wire. It also writes the HID report descriptor in as a `GET_DESCRIPTOR` transfer, so usb-rea can name each report. Endpoint numbers and addresses are made up; bytes, order and timing are real.

usb-rea doesn't know any of this happened. It just gets a pcap.

## What the device is

Before capturing anything, the descriptors already say a lot (`usb-rea hid capture/report-descriptor-if1.bin`):

- **VID:PID 8089:0009**, unknown to `usb-rea lookup`. Firmware 1.4.12, 8000 Hz polling.
- Interface 0: a plain boot keyboard.
- Interface 1, one descriptor with six collections:
  - report `0x01`: an NKRO keyboard (a 232-bit bitmap)
  - `0x03`: a mouse, `0x04`: consumer keys (the knob is volume −/+ and a press opens the calculator)
  - `0x02` (64 bytes), `0x21` (64 bytes) and `0x22` (**1024 bytes**): vendor pages `0xFF00`, `0xFF11`, `0xFF12`.

So one little macropad is three keyboards, a mouse and a media remote, plus a private channel.

## The capture

Connecting in the web app sends 25 short requests on report `0x22` and gets 25 answers: the page reads the whole configuration. Meanwhile report `0x21` streams in by itself, about 100 times in the capture, with two counters ticking: a status heartbeat.

Then I let the agent drive the Light page: brightness 10, 75, 90, 3, then speed 10, 60, 95, 4. Settings apply **live**, one report per keystroke, and the device echoes every frame back as its acknowledgement.

## What usb-rea found

From those eight actions, [`out/report.md`](out/report.md):

| Setting | Byte | usb-rea says |
|---|---|---|
| brightness | 15 | `round(value * 1 + 0)` ✔ |
| brightness | 3 | lookup `3→0xfd, 10→0x04, 75→0x45, 90→0x54` |
| speed | 14 | `round(value * 1 + 0)` ✔ |
| speed | 2 | `round(value * 1 + 30)` |

It also lifted the 32 connect-time requests into a **handshake** to replay before talking to the device, and generated a working-looking pyusb driver ([`out/o3c_driver_usbrea.py`](out/o3c_driver_usbrea.py)).

The value bytes are right. The other two rows are where it got interesting: byte 3 "changes with brightness" and byte 2 "is speed plus 30". Both are true for the captures and both are wrong. They are the two halves of a **checksum**.

## The missing piece: a 16-bit word sum

Bytes 2–3 are the little-endian sum of every 16-bit word of the frame, skipping themselves. Brightness sits at an odd offset (15), so it lands in the high byte of its word and moves byte 3; speed sits at an even offset (14) and moves byte 2. Each test only changed one byte, so each looked like its own simple function.

I checked it against all 116 frames of the capture, in both directions: 116 out of 116.

usb-rea knows CRCs and XORs; it does not try a word sum, and since every action in my capture moved one byte only, it had no reason to look for one. Its driver would send correct frames for the brightness values I clicked, and the device would reject the rest. That's exactly what its README warns about: a lookup table only covers what was captured. The report says so too.

## The driver

[`sayo_o3c.py`](sayo_o3c.py) is under 70 lines: usb-rea's field map, the checksum by hand, and hidapi instead of pyusb (macOS won't let pyusb claim a HID interface).

```sh
python sayo_o3c.py --brightness 100 --color ff0000
```

![The same O3C, keys glowing bright red after the open driver sent a frame the vendor page never sent](img/red.jpg)

Brightness 100 and pure red are values the vendor page never sent. The frame was built from scratch, the device echoed it back, and the keys went bright red. The frame it builds for the stored settings is byte-identical to the one the vendor page sent.

Changes stay in RAM: unplug the device and it goes back to its saved config.

## What it is good for

Three keys you can light in any colour, from a script, on a Mac, with no vendor app running:

- **An agent status light.** Blue while an AI agent works, amber when it waits for me, red when the build breaks. A hook calls `sayo_o3c.py`, and that's it.
- **A focus timer.** Fading from green to red over 25 minutes, using the effect speed the device already has.
- **A three-button AI remote.** I'm building a small toy with my son where you steer a generative world with three keys and a knob. Now the keys can answer back.
- **Analog input, next.** The keys are Hall-effect: the screen shows what look like raw magnetic readings, the device polls at 8 kHz, and report `0x21` streams on its own. Decoding it would turn three keys into three pressure pedals.

## What's left

- The connect sequence reads at least six config tables (`00`, `0c`, `10`, `12`, `1d`, ...); only the lighting record is mapped.
- Key bindings, the screen (that 1024-byte report smells like images) and the `0x21` stream are not decoded yet.
- Small usb-rea paper cut: `usb-rea hid <long hex>` crashes with `File name too long` on macOS because the hex is tested as a path first. Passing a `.bin` file works.

## Reproduce

```sh
uv venv && uv pip install usb-rea hidapi
.venv/bin/usb-rea report capture/o3c.pcap -m capture/o3c.settings.actions.json -o report.md
.venv/bin/usb-rea scaffold capture/o3c.pcap -m capture/o3c.settings.actions.json -o driver.py
```

The capture is in `capture/` (the device's name and serial number are masked in it at the same length, so offsets don't move). To tap your own WebHID device, paste `tools/webhid-tap.js` into the DevTools console of its configurator, use `__tap.mark(...)` before each action, save `__tap.dump()` to a file and run `tools/tap2pcap.py` on it.

Reverse engineered on hardware I own, for interoperability; no vendor code here.

---

*Built and written with Claude Opus 5.5 in one session, from my brief; I drove the hardware and checked the LEDs. MIT licensed.*
