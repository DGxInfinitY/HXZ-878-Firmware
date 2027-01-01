# HXZ 878 Firmware

**Custom V4.00 firmware, 1-click browser USB flasher, and AI-assisted mod kitchen for the AnyTone AT-D878UVII Plus & AT-D878UV.**

[![Web Patcher & Flasher](https://img.shields.io/badge/Web%20Flasher-Open%20in%20Chrome%2FEdge-0284c7?style=for-the-badge)](https://dgxinfinity.github.io/HXZ-878-Firmware/)
[![Latest Release](https://img.shields.io/github/v/release/DGxInfinitY/HXZ-878-Firmware?style=for-the-badge&color=16a34a)](https://github.com/DGxInfinitY/HXZ-878-Firmware/releases/latest)
[![License: MIT](https://img.shields.io/badge/License-MIT-64748b?style=for-the-badge)](LICENSE)

> **Just want to flash your radio?** You don't need Linux, Python, or coding tools. Open the **[Web Patcher & USB Flasher](https://dgxinfinity.github.io/HXZ-878-Firmware/)**, drop your official AnyTone V4.00 `.CDD` file, and flash directly over your standard USB programming cable in ~65 seconds (and ~4 seconds for future updates).

---

## Quick Install (Web Patcher & USB Flasher)

![HXZ 878 Firmware 1-Stop Web Patcher and Web Serial USB Flasher](docs/img/web_flasher.png)

### What You Need
1. An **AnyTone AT-D878UVII Plus** or **AT-D878UV** and its standard USB programming cable.
2. A desktop browser with Web Serial support (**Google Chrome**, **Microsoft Edge**, or **Brave** on Windows, macOS, or Linux).
3. Your own copy of the official **AnyTone V4.00 (`2025-07-25`)** stock firmware file (`D878UVII_V4.00_20250725.CDD` or `D878UV_V4.00_20250725.CDD` — see [firmware/README.md](firmware/README.md) for official distributor links).

### Step-by-Step
1. **Back up your codeplug first** using AnyTone CPS or `qdmr`. (Flashing firmware does not wipe your codeplug, and CPS/`qdmr` continue working normally whenever TNC mode is off.)
2. Open **[https://dgxinfinity.github.io/HXZ-878-Firmware/](https://dgxinfinity.github.io/HXZ-878-Firmware/)**.
3. **Step 1 — Pick a version:** Select the latest release (or pick any earlier release to roll back, or load a custom `.hxzp` / `.CDD` / `.bin` file).
4. **Step 2 — Drop your stock V4.00 `.CDD`:** The page auto-detects UVII vs UV by SHA-256 and patches the image **100% locally in your browser** (your file is never uploaded anywhere).
5. **Step 3 — Flash over USB:**
   - **First time (coming from stock firmware):** Power the radio **OFF**, hold **PTT + PF3** while turning it **ON** (red LED blinks), plug in the USB cable, and click **Connect & Flash Radio** (~65 seconds).
   - **Updating an existing HXZ / kitchen radio (`selfflash`):** Leave the radio powered **ON normally**, plug in the USB cable, and click **Connect & Flash Radio** — buttonless delta self-flash updates only changed blocks and verifies the full image in **~4 seconds**.

> **Safe & Unbrickable:** The radio's stock bootloader (`0x08000000`) is **never** modified, and the flasher refuses model mismatches (UVII vs UV) automatically. If USB is ever bumped mid-flash — or you ever want to go back to stock — power on holding **PTT + PF3** and flash your stock `.CDD` or any older release.

> **Why do I provide my own stock `.CDD`?** Official AnyTone firmware is copyrighted and is **not** distributed in this repository. HXZ releases ship tiny zero-vendor-byte binary patch files (`.hxzp`) that transform your own stock V4.00 `.CDD` locally in your browser.

---

## What's Inside HXZ 878 Firmware

![Signal scope waterfall, APRS receive, KISS TNC, AIS ship receiver, and battery voltage on the AnyTone 878 screen](docs/img/demo.gif)

HXZ 878 Firmware bundles all of our new HXZ features together with the complete set of battle-tested mods from upstream [`anytone878_kitchen`](https://github.com/madcamel/anytone878_kitchen):

### New in HXZ 878 Firmware
- **Wireless Bluetooth BLE KISS TNC + Android Bridge App:** Run **APRS++**, **APRSdroid**, **WoAD (Winlink / Packet BBS)**, or desktop KISS apps wirelessly over the radio's stock Bluetooth module — **no Bluetooth chip reflashing and no pairing PIN**.
- **Smart `TNC` Status Bar Badge:** Cleanly replaces the Bluetooth icon area while active — **solid red** (USB-only / BT off), **flashing blue** (BT on, waiting for a client), and **solid blue** (active BLE KISS link).
- **On-Device SGP4 Satellite Tracker & Polar Radar:** Brings back (and completely rebuilds) the satellite tracking feature dropped in V4.00 — 24-hour on-device Vallado SGP4 pass prediction, live GPS auto-location, polar sky radar, and live RX/TX Doppler tuning right on the radio.
- **Dedicated Main Menu Apps (No Hotkeys Required):** Launch **Satellite**, **Scope**, **AIS (`Ch A` / `→Ch B` / `Exit`)**, and **TNC Mode** directly from the Main Menu with custom icons.
- **Switchable Battery Readout:** Toggle between live decimal voltage (e.g. `8.14`) and the stock battery bars icon at any time under **Display Func → `Batt: Volts` / `Batt: Bars`**.
- **1-Stop Web Patcher & USB Flasher:** Browser-based patching, Web Serial flashing, 1-click rollback to earlier releases, and custom `.hxzp` support.

### Included Core Kitchen Features
- **Live Signal Scope & Waterfall (`scope`):** Sweeps VHF/UHF/public-safety/220 ranges, plots a live spectrum + waterfall, logs active signals, and lets you listen or send a frequency straight to VFO.
- **USB KISS TNC (`tnc`):** Full 1200-baud AFSK AX.25 KISS TNC (including connected-mode Packet BBS & Winlink) over the standard USB programming cable.
- **Software APRS Decoder (`aprs_rx`, built into `tnc`):** Adds analog APRS RX to *any* D878UV without needing an APRS hardware board.
- **AIS Marine Ship Receiver (`ais`):** Receive ship beacons on 161.975 / 162.025 MHz (name, MMSI, course, speed, distance/compass to the APRS inbox; TX strictly blocked).
- **Fast Scan (`fastscan`):** Speeds up memory scan (~4×) and VFO scan (~6×) using fast RSSI pre-checks.
- **Scan Stays Put (`scanstay`):** Stopping a memory scan leaves you parked on the active channel instead of snapping back to where you started.
- **Knob Scrolls Menus (`knobmenu`):** Spin the top channel knob to scroll menus and quick lists just like Up/Down.
- **1 dB Fine Volume Control (`finevol`):** Smooth 1 dB steps (up to 36 steps) instead of stock's 15 uneven jumps.
- **DMR Data Modem (`dmrmodem`):** Send DMR text messages or IP traffic from your PC (`tools/dmrmodem.py`).
- **Buttonless Self-Flash (`selfflash`) & Band Unlock (Region 1):** 4-second buttonless firmware updates + expanded RX/TX range (operate only within your license).

*(Full manuals for every feature live in [docs/features.md](docs/features.md).)*

---

## Using the New HXZ Features (Quick Start)

### 1. Wireless Bluetooth BLE KISS TNC & Android App

![Smart TNC status bar states on the AnyTone 878 and the AnyTone KISS Bridge Android companion app](docs/img/ble_tnc_bridge.png)

1. **Install the Android companion app:** Download **`AnyToneKissBridge-v*.apk`** from the [Releases page](https://github.com/DGxInfinitY/HXZ-878-Firmware/releases/latest) (or via the button in the Web Flasher) and install it on Android 8.0+.
2. **Prepare the radio:**
   - Select a **simplex analog channel** as your **MAIN** (highlighted) channel — e.g. `144.390 MHz` with `TX == RX` (no repeater offset) and **RX CTCSS/DCS OFF**. *(On UVII Plus, set **APRS Receive** to **On** or **On(Mute)** so the hardware modem decodes incoming RX frames.)*
   - Turn Bluetooth ON: **Menu → Bluetooth → BT On**.
   - Turn TNC ON: **Menu → `TNC Mode: On`**. The top status bar will show a **flashing blue `TNC`** badge waiting for your phone. *(Dual Watch automatically pauses while TNC is on — the 878 has one receiver chip — and restores automatically when you turn TNC off.)*
3. **Connect your phone:**
   - Open **AnyTone KISS**, tap **Scan BLE**, and tap your **`ELET_...`** radio.
   - As soon as it connects, the radio's `TNC` badge turns **solid blue** and the app starts a local TCP KISS server on **`127.0.0.1:8001`**.
4. **Point your favorite packet/APRS app at `127.0.0.1:8001`:**
   - **APRS++:** *Setup → Radio → `TNC on the network`* → `127.0.0.1:8001`
   - **APRSdroid:** *Preferences → Connection → `TNC (KISS)` → `TCP/IP`* → `127.0.0.1:8001`
   - **WoAD (Winlink / Packet BBS):** *Sessions → Packet → `KISS over TCP/IP`* → `127.0.0.1:8001`
   - **Linux / Desktop:** use [`tools/bt_kiss.py`](tools/bt_kiss.py) (`listen`, `send`, or `bridge --tcp 127.0.0.1:8001`) without any USB cable!

> **Deep dive & troubleshooting:** [Android BLE KISS Bridge Guide](android/anytone_kiss_bridge/README.md) · [KISS TNC Reference](docs/features.md#kiss-tnc)

---

### 2. On-Device SGP4 Satellite Tracker & Polar Radar

![Actual emulated AnyTone 878 LCD output of the HXZ Satellite Pass List and Live Polar Sky Radar with Doppler tracking](docs/img/sat_tracker.png)

1. **Load live orbital data (TLEs) once over USB** (updates every ~1–2 weeks keep passes accurate):
   ```bash
   .venv/bin/python tools/sat_update.py write --lat 40.0150 --lon -105.2705 --alt 1655 --yes
   ```
   By default this fetches fresh CelesTrak elements for active FM voice & APRS satellites (`ISS (FM)`, `ISS (APRS)`, `SO-50`, `AO-91`, `PO-101`, `AO-123`, `CAS-3H`, `SONATE-2`, `TEVEL2-1`) and stores them in unused SPI NAND slot `0x02EC0000`. Pass `--all-modes` to include linear/weather birds or `--custom FILE.json` for your own list.
2. **Open `Main Menu → Satellite`:**
   - Automatically uses your radio's live **GPS** fix when locked (green `GPS` badge), falling back to your saved **Home QTH** (`HOM` badge) indoors.
   - Computes 24-hour passes on-device with Vallado SGP4 and sorts **LIVE** passes to the top.
   - Press **Menu** on a bird to open the **Polar Sky Radar & Live Doppler Tracker** (RAM-only tuning — your saved channels in NAND are never modified and restore cleanly on **Exit**).
3. **Tracker controls:**
   - **Knob / Up / Down:** ±500 Hz manual fine-tune offset
   - **`*`:** cycle TX power (`LO` / `MI` / `HI` / `TB`)
   - **P1:** toggle arming CTCSS tone (e.g. `74.4 Hz` for SO-50)
   - **P2:** trigger an APRS beacon (on APRS birds like `ISS (APRS)`)
   - **PTT:** transmit on live Doppler-shifted uplink + CTCSS
   - **Exit:** leave tracker and restore your previous channel, Dual Watch, and Power Save

> **Deep dive:** [Satellite Tracker Guide](docs/features.md#satellite-tracker-sat)

---

### 3. Main Menu Launchers & Battery Voltage Toggle

- **Main Menu → `Scope`:** Opens the live Signal Scope & Waterfall directly (no need to remap a PF key, though PF-key binding still works too).
- **Main Menu → `AIS: Ch A`:** One click tunes to **161.975 MHz** (AIS Ch A) in RAM; opening the menu again offers **`AIS: ->Ch B`** (**162.025 MHz**) and **`AIS: Exit`** to jump right back to your previous channel untouched.
- **Battery Readout Toggle:** Go to **Menu → Settings → Radio Set → Display Func → `Batt: Volts` / `Batt: Bars`** and press Enter to switch between live decimal voltage (including under-load TX sag) and the stock battery bars icon.

> **Full control tables for Scope, AIS, Fast Scan, Scan Stay, Fine Volume, and Knob Scroll:** [docs/features.md](docs/features.md)

---

## Hardware Compatibility & Good-to-Know Notes

| Model | Firmware Base | Status | Notes |
|---|---|---|---|
| **AT-D878UVII Plus** | `D878UVII_V4.00_20250725.CDD` | **Field-tested on real hardware** | Uses stock hardware APRS board (`--hw-aprs`) + wireless BLE KISS TNC + SGP4 Sat Tracker + all mods. |
| **AT-D878UV / UV Plus** | `D878UV_V4.00_20250725.CDD` | **Builds & emulates cleanly** | Adds software AFSK1200 APRS RX (`aprs_rx`/`tnc`) even without an APRS hardware board. |

- **Stock Version Required:** Only official **V4.00 (`2025-07-25`)** is supported. Both the Web Flasher and CLI tools verify SHA-256 hashes before patching so mismatched firmware versions are rejected safely.
- **CPS / `qdmr` Compatibility:** Your codeplug format is unchanged. Just make sure **TNC Mode is Off** when reading or writing your codeplug with AnyTone CPS or `qdmr`.
- **Amateur Radio License & RF Responsibility:** Band unlock and custom TX features (KISS TNC, Satellite uplink) transmit real RF energy. You are solely responsible for operating legally under your callsign, license privileges, band plan, and power limits.

---

## Building From Source (Custom Mod Mixes)

Want to pick your own subset of mods, tweak defaults in C, or build custom `.hxzp` patch packages? You can build everything locally on **Linux** (or macOS / WSL2 with USB passthrough):

```bash
# 1. Clone and bootstrap Python venv, clang check, and hash-verified V4.00 stock firmware
git clone https://github.com/DGxInfinitY/HXZ-878-Firmware.git
cd HXZ-878-Firmware
scripts/setup.sh

# 2. Back up your radio's SPI NAND before your first flash (recommended!)
.venv/bin/python tools/radio.py dump

# 3. Build a custom firmware image (auto-compiles, links, and emulates every mod!)
.venv/bin/python -I patches/modbuild.py --model uvii \
  tnc ais scope knobmenu fastscan scanstay finevol volts dmrmodem sat selfflash

# 4. Flash directly from CLI (buttonless ~4 s once selfflash is installed)
.venv/bin/python tools/flash.py out/<build-folder>
```

Want to flash your custom build from the browser or share it legally without vendor bytes? Export a zero-vendor-byte `.hxzp` patch file and load it in **Step 1 → Local Custom Patch (`.hxzp`)** on the [Web Flasher](https://dgxinfinity.github.io/HXZ-878-Firmware/):

```bash
.venv/bin/python tools/hxz_patch.py create \
  --model uvii \
  --stock firmware/D878UVII_V4.00_20250725.CDD \
  --patched out/<build-folder>/D878UVII_V4.00_20250725.CDD \
  --out my_custom_build.hxzp
```

- **Build Android KISS Bridge APK from source** (zero Gradle required): `bash android/anytone_kiss_bridge/build.sh` (see [android/anytone_kiss_bridge/README.md](android/anytone_kiss_bridge/README.md#building-from-source)).
- **Linux serial permissions (`dialout` / `udev` rule) & full internals:** [docs/setup.md](docs/setup.md) · [docs/mods.md](docs/mods.md).

---

## AI-Agent-Assisted Modding Workflow (Build Your Own Features!)

Like the upstream `anytone878_kitchen` project it builds upon, this repository isn't just a static firmware — it is a **complete reverse-engineering map and AI firmware factory**.

Every part of the repo is structured so an AI coding agent (**Claude Code**, **OpenAI Codex**, **Google Antigravity**, etc.) can safely design, compile, emulate, and live-debug brand-new radio features from plain-English descriptions:

1. **Instant Radio Knowledge (`AGENTS.md` / `CLAUDE.md` + `OVERVIEW.md`):** Open your AI coding agent inside this repository and it immediately reads the complete architecture map — ~700 named firmware functions, typed RAM globals, RTOS tasks, LCD/menu engine (`docs/ui.md`), AT1846S RF transceiver registers (`docs/at1846s.md`), SCT3258 baseband DSP tooling (`docs/sct3258/`), and hardware safety rules.
2. **Emulate Before Flashing (`patches/modemu.py`):** Every mod is written in clean C under `patches/mods/<name>/`, compiled to ARM Thumb-2 with `clang`, hooked cleanly into stock ROM, and verified automatically inside a **Unicorn ARM emulator** before a single byte touches your radio.
3. **Optional Scripted Ghidra Reverse Engineering (`scripts/setup.sh --re`):** Bootstraps a headless Ghidra project with all shared community annotations (`annotations/`) and a local HTTP API so the agent can decompile stock routines, search xrefs, and save newly discovered symbol names as you go.
4. **Live Hardware Debug Channel (`tools/radio.py`):** The baseline debug patch adds a live USB RAM peek/poke, function-call, and virtual-key injection channel so you and your agent can test hooks interactively on a connected radio.

**Try asking your AI agent things like:**
- *"Build a UVII image with just `scope`, `fastscan`, `scanstay`, `volts`, and `selfflash`, then flash my radio."*
- *"Add a NOAA weather alert monitor that checks 162.400–162.550 MHz on a timer."*
- *"Customize `sat_update.py` with my favorite amateur satellites and write them to my radio."*

> **Bonus PC-driven tools** (work over USB on any HXZ/kitchen image):
> - `tools/scope.py` — Live terminal RF waterfall over the USB programming cable.
> - `tools/txaudio.py` — Transmit WAV audio or text-to-speech over the programming cable.
> - `tools/dmrmodem.py` — Text messaging and IP-over-DMR data link.

---

## Attribution & Upstream Credits

HXZ 878 Firmware is proudly built on top of **[anytone878_kitchen](https://github.com/madcamel/anytone878_kitchen)** by **MadCamel**.

All of the foundational reverse engineering, Ghidra symbol annotations, ARM Thumb-2 mod builder (`modbuild.py`), Unicorn emulation test harness (`modemu.py`), USB RAM debug channel, buttonless self-flasher (`selfflash`), band unlock, ZSP400/SCT3258 tooling, AT1846S documentation, and core firmware mods (`scope`, `tnc`, `aprs_rx`, `ais`, `fastscan`, `scanstay`, `knobmenu`, `finevol`, `volts`, `dmrmodem`, plus `docs/img/demo.gif`) come from **MadCamel's `anytone878_kitchen`**. This fork tracks upstream updates and adds the 1-stop Web Patcher & Web Serial USB Flasher, wireless BLE KISS TNC + Android companion app, on-device SGP4 Satellite Tracker & Doppler radar, Main Menu app launchers, and switchable Volts/Bars UI.

If you find this project awesome, please go star and support **[madcamel/anytone878_kitchen](https://github.com/madcamel/anytone878_kitchen)** as well!

---

## Documentation Map

- **[Web Patcher & USB Flasher](https://dgxinfinity.github.io/HXZ-878-Firmware/)** — 1-click browser patching, flashing, and rollback
- **[Features & Radio Controls](docs/features.md)** — Detailed usage guide for every mod
- **[Android BLE KISS Bridge Guide](android/anytone_kiss_bridge/README.md)** — Setup for APRS++, APRSdroid, and WoAD
- **[Setup, Linux udev & Internals](docs/setup.md)** — Full developer setup, serial port rules, and Ghidra workflow
- **[Writing Mods](docs/mods.md)** — How hooks, shared RAM, and Unicorn tests work
- **[Firmware Map (`OVERVIEW.md`)](OVERVIEW.md)** — Deep technical reference for developers & AI agents

---

## License

MIT ([LICENSE](LICENSE)), Copyright (c) 2026 MadCamel and HXZ 878 Firmware contributors.  
Official AnyTone firmware is not included in this repository and is not covered by this license — every user supplies and patches their own stock V4.00 copy.
