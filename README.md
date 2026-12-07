# 3-Key Studio: create apps and games with AI, three keys and a knob

The idea: a new way to create apps and games with AI, from a tiny device with a few keys. Claude asks, three keys answer, Claude Code builds, and you play with the same keys. **Part one** teaches the macropad to talk (usb-rea, a WebHID tap, a checksum). **[Part two](#part-two-building-an-app-with-three-keys-and-a-knob)** is the studio.

![SayoDevice O3C: three Hall-effect keys, a knob and a small OLED screen](img/device.jpg)

I have a SayoDevice O3C on my desk: three magnetic (Hall-effect) keys, a metal knob, a small OLED screen and blue LEDs under the keycaps. It is configured from a web page, [sayodevice.com](https://sayodevice.com), and that's it: no documentation of the protocol, no SDK.

[usb-rea](https://github.com/emirmrkaljevic/usb-rea) promises to do "the step after Wireshark": you capture the vendor app's USB traffic, label what you clicked, and it infers the protocol and writes a driver. I gave myself one hour and one rule: plug the device in, point the agent at usb-rea, give no other hints.

Here is what came out.

## Listening to the web page instead of the bus

usb-rea reads captures from **usbmon** (Linux) or **USBPcap** (Windows), and neither was set up on the Mac I had at hand. But the vendor app is a web page, and a web page talks to the device over **WebHID**. So instead of sniffing the bus, we listen to the page: [`tools/webhid-tap.js`](tools/webhid-tap.js) wraps `HIDDevice.prototype.sendReport` and friends, plus the `inputreport` events, and logs every report with a timestamp. `__tap.mark("brightness 75")` brackets each action, like `usb-rea mark` does.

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
- **Analog input, next.** The keys are Hall-effect, the device polls at 8 kHz, and report `0x21` streams on its own. Decoding it would turn three keys into three pressure pedals. (The numbers on the screen in the photo are not sensor readings, as I first guessed: they are per-key press counters, one of the screen's widgets.)

## What's left

- The connect sequence reads at least six config tables (`00`, `0c`, `10`, `12`, `1d`, ...); only the lighting record is mapped.
- The `0x21` stream is not decoded yet. Key bindings and the screen are: see part two.
- Small usb-rea paper cut: `usb-rea hid <long hex>` crashes with `File name too long` on macOS because the hex is tested as a path first. Passing a `.bin` file works.

---

# Part two: building an app with three keys and a knob

Taking the pad apart was half the fun. The other half: can you build software with nothing but three keys and a knob? No typing at all. Claude proposes; you pick.

## Three more things to learn first

The light record wasn't enough. I went back to the configurator with the WebHID tap running, and three captures later:

- **Screen.** The 160×80 OLED is a stack of 16 layers per page (boot, main, sleep). A text layer is a 56-byte record holding position, an RGB565 colour and up to 35 ASCII characters, written with command `0x22`. The "Save" button sends a separate command (`0x0d`) that writes to flash. Without that command, the write still shows at once: RAM only, so no flash wear.
- **Keys.** Each of the six inputs (three keys, knob left, right, press) has a 56-byte binding record (command `0x10`). Swapping one byte turns key 1 from ↑ into F13. Another byte switches the knob from "media" (volume, calculator) to "keyboard".
- **The checksum** from part one covers all of it. [`o3c.py`](o3c.py) writes frames that are byte-identical to the vendor page's.

So at startup the studio remaps the pad in RAM: the keys send F13, F16 and F17, and the knob sends F18, F19 and F20. F14 and F15 are skipped because macOS turns them into display brightness. When the studio exits, it writes the original records back. A replug would do the same.

## 3-Key Studio

![3-Key Studio: the first question, three answers on three keys](img/studio/01-first-question.jpg)

[`studio/`](studio/) is a local web page and a small Python server:

- **Questions** come from `claude -p` with a JSON schema. Each one has six answers, each with an emoji, two colours and a 16-character version for the OLED. Keys 1, 2 and 3 pick an answer. Turning the knob flips to the other three. Pressing it means "surprise me".
- **The pad mirrors the page.** The OLED shows the question and the three answers in front of the three keys. The LEDs say who is waiting: amber for you, blue for Claude thinking, cyan for building, green when the app is ready.
- **Building** is Claude Code in a fresh folder, writing one self-contained `index.html`. It is told the app will be played with the same pad.
- **Iterating:** once the app exists, every question is "what should change?", and every answer is a rebuild. Pressing the knob switches to the app, so you play it with the same three keys, and pressing it again comes back.

![Turning the knob flips to three other answers](img/studio/02-knob-flip.jpg)

## Making it fast

The first version used Sonnet for questions and Opus for builds. It worked, but every answer meant a wait. Measured on the API side, for one question with six answers:

| Model | with an SVG drawing per answer | emoji + two colours |
|---|---|---|
| Haiku | 16–28 s (it rambles: 4–7k tokens) | **2.4 s** |
| Sonnet | 11 s | 3.6 s |

So the visuals are drawn locally, as a gradient from the two colours with a big emoji. Questions run on Haiku at low effort, with a three-line system prompt instead of Claude Code's.

The real trick is **speculative prefetch**. While you look at a question, the server is already asking the next one for each of the three answers on screen (and the other three when you turn the knob). Most of the time the next question is "ready before you were", and the page says so. An answer nobody anticipated still costs 6 to 8 seconds, most of it starting the CLI.

Builds use Sonnet: the first version took 90 s ($0.23). After that, changes are edits in the same Claude Code session, not rewrites: version 2 took **13 s**.

## A frog, five keypresses later

Pocket arcade game (key 1) → turn the knob → frog hop across the river (key 3) → neon night river (key 2) → hops that sync to the beat (key 1) → build it now (key 1):

![Ready to build](img/studio/04-ready-to-build.jpg)

![Claude Code writing the app](img/studio/05-building.jpg)

![Neon Beat Frog, version 1](img/studio/06-v1-built.jpg)

Then press the knob and play it with the same three keys:

![Playing it with the pad](img/studio/07-playing-v1.jpg)

Then one more key for "combo multiplier", and 13 seconds later it is version 2. That's six choices, zero characters typed. The whole session is in [`studio/sessions/`](studio/sessions/), both versions included.

## Replay mode

Every session is recorded: questions, keypresses, knob turns, build times, and a copy of each version. `http://127.0.0.1:8781/?replay=<id>&speed=2` plays it back with no API calls: the on-screen pad presses its own keys. Add `&pad=1` and the real OLED and LEDs follow along, which is what you want when filming the desk.

## Ideas it opened

- Kids can build their own games without knowing how to type.
- The same loop could steer a real project: Claude Code on a repository, three answers per decision, the knob for "show me alternatives".
- Accessibility: three big keys and a knob are a lot easier to use than a keyboard for some people.


## Reproduce

```sh
uv venv && uv pip install usb-rea hidapi
.venv/bin/usb-rea report capture/o3c.pcap -m capture/o3c.settings.actions.json -o report.md
.venv/bin/usb-rea scaffold capture/o3c.pcap -m capture/o3c.settings.actions.json -o driver.py
```

Part two:

```sh
.venv/bin/python studio/server.py     # remaps the pad in RAM, restores it on exit
open http://127.0.0.1:8781            # or ?replay=20261206-183046&speed=2
```

It needs the Claude Code CLI, signed in. `STUDIO_ASK_MODEL` and `STUDIO_BUILD_MODEL` pick the models (defaults: haiku and sonnet).

The capture is in `capture/` (the device's name and serial number are masked in it at the same length, so offsets don't move). To tap your own WebHID device, paste `tools/webhid-tap.js` into the DevTools console of its configurator, use `__tap.mark(...)` before each action, save `__tap.dump()` to a file and run `tools/tap2pcap.py` on it.

Reverse engineered on hardware I own, for interoperability; no vendor code here.

---

*Built and written with Claude Opus 5.5 in one session, from my brief; I drove the hardware and checked the LEDs. MIT licensed.*
