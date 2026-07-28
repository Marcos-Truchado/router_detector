# RSSI Motion Detector — ZTE F6600P

**Status: early-stage / experimental.** This is the first working prototype of what is meant to eventually become one sensing node in a larger ubiquitous home-presence system. Right now it does exactly one thing: detect when a person moves or stands within ~2 meters of a WiFi router, using nothing but RSSI (signal strength) fluctuations from commodity hardware. No extra sensors, no money spent, no firmware unlocking required for the recommended mode.

## Why this exists

WiFi signals bend, scatter, and get absorbed by human bodies. That's physics, not magic — it's the same principle behind WiFi CSI-based sensing research (WiRSSI, RuView, UbiBreathe, and similar academic work). Full CSI (Channel State Information) sensing requires specific chipsets with community-reverse-engineered firmware (Intel 5300, Atheros, ESP32, Nexmon-supported Broadcom chips). A carrier-locked GPON ONT like the ZTE ZXHN F6600P exposes none of that.

This project deliberately drops down to the cruder but universally available signal: **RSSI only**. No CSI, no telnet exploits on the router required for daily use, no hardware purchase. Just the WiFi radio your laptop already has, reading its own signal strength to the router several times per second.

## How it works

```
Router (ZTE F6600P)  <---- ~1.5-2m, line of sight ---->  Laptop (anchor)
                                    ^
                          person crosses here, blocks/attenuates the path
```

The laptop continuously polls its own RSSI to the router. A human body crossing or standing in the direct path between them causes measurable attenuation (several dB) and, if moving, measurable variance in the signal over time. The detector distinguishes two signatures:

- **MOTION**: RSSI mean drops *and* variance spikes — someone walking through the path.
- **PRESENCE**: RSSI mean drops sharply and *stays* low with low variance — someone standing still, blocking line of sight.

Both are treated as valid detection triggers, gated by a small state machine with hysteresis (minimum sustained duration + cooldown) to avoid firing on single noisy samples.

### Why "anchor mode" and not talking to the router directly

An earlier design considered reading RSSI directly from the ZTE F6600P via telnet (after unlocking it with community tools like `ZTETelnet` or `ZTE_router_unlock_tool`). That path was abandoned for this phase:

- It requires exploiting `factory_mode_auth` on a carrier-owned/leased device, which may violate the ISP's terms of service for no real benefit.
- It's brittle — every firmware variant needs different parsing, and the exploit tooling isn't guaranteed to work on this exact model.
- It's *less* accurate than anchor mode in practice, since you're relying on the router's own reporting rather than a clean, controlled reading on a device you fully control.

The `telnet` mode still exists in the code as a secondary path for anyone who wants to experiment with it, but it is not the recommended or actively maintained path going forward.

## Platform notes (macOS specifically)

Apple removed the `airport` CLI utility in recent macOS versions. This project reads RSSI via `wdutil info`, which requires `sudo`. To avoid blocking on a password prompt inside a real-time polling loop, you need a passwordless sudo rule for this one specific command:

```bash
sudo visudo
# add at the end (replace with your username):
yourusername ALL=(root) NOPASSWD: /usr/bin/wdutil info
```

`system_profiler SPAirPortDataType` is used as a last-resort fallback, but it takes several seconds per call and is effectively useless for catching a 1-2 second walk-by — it only kicks in after several consecutive `wdutil` failures, not on a single transient one.

## Usage

```bash
# connect your laptop to the router's WiFi, place it ~1.5m from the router
# with a clear line of sight, then:
python3 main.py --mode anchor --iface en0 --rate 4 --calibrate 30 --verbose
```

Stay away from the router for the calibration window (establishes the noise-free baseline). After that, walking or standing near the router should log a `MOTION DETECTED` event.

Thresholds are environment-specific — this codebase does not ship with universal "correct" numbers, because background RSSI noise varies by apartment, router, and interference sources. Tune with:

```
--drop            minimum dB drop for the motion+variance path
--strong-drop     dB drop that alone counts as presence, regardless of variance
--var-factor      how many times baseline variance counts as "spiked"
--std-thresh      minimum standard deviation for the fluctuation-only path
--cooldown        seconds between allowed detections
```

## Known limitations (honest list)

- **Single point of coverage.** This detects presence in one ~2m radius around one anchor. It says nothing about the rest of the apartment.
- **RSSI-only, not CSI.** Coarser signal than what dedicated research setups use. Works well at close range specifically because attenuation is more pronounced close to the transmitter — it was not validated at longer distances and probably won't perform as well there.
- **Environment-specific calibration.** Move furniture, get a new roommate's phone competing for airtime, or change router channel, and the baseline may need recalibrating.
- **No person/pet/object discrimination.** It detects RF path disruption, not "a human." In an apartment with pets or moving objects (fans, curtains), false positives are more likely — this project assumes neither is present.
- **Not validated against a real intrusion scenario.** All testing so far has been the author manually walking past their own router. It has not been tested against varied walking speeds, angles, clothing, or adversarial evasion (e.g., someone deliberately moving slowly to stay under variance thresholds).
- **No persistence, no alerting integration yet.** Right now it prints to a terminal. There's a `--webhook` flag as a stub for pushing events elsewhere, but there is no notification pipeline built out (no phone push, no siren, no logging to disk).

## Where this is going

The end goal is **not** a single script watching one hallway. The intent is for this repository to become one node — the cheapest, zero-cost proof-of-concept node — in a broader **ubiquitous home presence/intrusion detection system**. Some of what's planned, roughly in order of how tractable it is:

### Near-term, realistic
- **Event pipeline**: push detections to MQTT / a local webhook / Home Assistant instead of printing to a terminal, so this can be consumed by other systems instead of being a standalone toy.
- **Persistent logging**: timestamp every event to disk/SQLite for later review (was there really an intrusion, or was it the cat you swore you didn't have).
- **Multi-anchor fusion**: more than one cheap WiFi anchor device (old phones, a Raspberry Pi if one is ever available) placed around the apartment, each reporting independently, combined into a single "is someone in the house" signal instead of "is someone near this one router."
- **Sensor fusion with what's already free**: combining this with laptop-webcam-based motion detection (OpenCV frame differencing) as a second, independent signal — different failure modes, so combining them (OR logic, or later a simple classifier) reduces both false positives and false negatives.

### Mid-term, harder but plausible
- **Room-level presence mapping**: not just "someone is home" but a rough sense of *where* — which requires multiple anchors with known relative positions and probably a lightweight ML model (Random Forest / small LSTM) trained on this apartment's specific RSSI patterns, since no generic pretrained model will transfer well to a new floor plan.
- **Adaptive baseline over time-of-day**: RSSI baselines drift with temperature, humidity, and interference from neighbors' WiFi. A system meant to run unattended for months needs to re-baseline itself gradually rather than relying on one 30-second calibration window from setup day.
- **Cheap hardware upgrade path, if budget ever allows**: an ESP32 (a few euros) running CSI extraction firmware (ESP32-CSI-Tool) would give a real jump in accuracy and range over RSSI-only sensing, without needing to unlock or replace the router. This is explicitly *not* required for the current phase but is the obvious next hardware step if/when there's budget for it.

### Long-term / aspirational, may not be realistic
- **Through-wall / multi-room CSI sensing** approaching what's shown in academic work like MIT's RF-Capture or WiSee — genuinely difficult with consumer hardware, likely requires CSI (not RSSI) and probably more antennas/anchors than a small apartment can reasonably host.
- **Person re-identification / gait-based fingerprinting** (distinguishing "resident walking in" from "unknown intruder") — an open research problem even in academic CSI work; treating this as a stretch goal, not a near-term feature.
- **Full "ubiquitous" ambient intelligence** — the system eventually being invisible infrastructure, always-on, self-calibrating, integrated with locks/lights/notifications — is the actual north star for this whole line of work. This single-anchor RSSI script is the first, smallest possible step toward it, not a claim that it's close to that yet.

## Repos referenced during development

- https://github.com/ruvnet/RuView
- https://github.com/wanrylin/Human-Motion-Detection-using-WiFi
- https://github.com/MikeWang000000/ZTETelnet (unused in the recommended path)
- https://github.com/SahilB69/ZTE_router_unlock_tool (unused in the recommended path)
- Papers: WiRSSI; *Detection of presence and number of persons by a Wi-Fi signal: a practical RSSI-based approach*