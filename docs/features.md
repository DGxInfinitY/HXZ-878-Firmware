# Features: how to use them

All the mods below work together. Build the ones you want, always with `selfflash`
(e.g. `patches/modbuild.py tnc ais scope knobmenu fastscan scanstay selfflash`), and flash with
`tools/flash.py out/<build>`. `tnc` already contains `aprs_rx`, so pick one of those two.

## Signal scope

Flash an image with the `scope` mod (`patches/modbuild.py scope selfflash`). You can open it directly
from the **Main Menu → Scope** row (with its own spectrum/waterfall icon) — no hot button required —
or optionally bind a PF/P key:
Menu → Settings → Radio Set → Key Func → pick any PF1/PF2/PF3/P1/P2, short or long press → **Predicting**.
"Predicting" does nothing on V4.00, so the mod hijacks it. Yes, it still says Predicting in the menu.
Stock firmware hides it from the key lists; the mod puts it back, second from the bottom (just above Sq Level),
for short and long presses alike. Do this on the radio itself: the CPS key list stops at CDT Scan and doesn't offer it.

From the standby screen press that key. The scope sweeps a frequency range over and over, marks every signal it
hears and keeps them in a list, so you find the ones that only pop up now and then too.

**The screen**, top to bottom: the range; a mark over each signal (green = on the air, orange = gone quiet); live
levels with a yellow peak line that stays for at least 30 seconds; a frequency scale; the waterfall, newest on top;
the frequency under the cursor (a magenta line in a strip of smoked glass), its level above the noise (`--` = nothing there) and how often that signal came up. Dark grey in the waterfall means
"wasn't looking there then".

| Key | Scanning | Listening |
|---|---|---|
| Knob | move the cursor, faster if you spin it; lands on the signal in that column | 2.5 kHz up/down, faster if you spin it; stops at signals it has heard (keep spinning to go past) |
| Menu | jump to the next signal; hold = forget all signals | next signal |
| # | listen to the signal under the cursor | back to scanning |
| * | signal list, on the air and most recent first | |
| 0 | ignore this signal, or stop ignoring it | |
| Up / Down | change the range | other signal |
| P2 | zoom in, 1 MHz at the closest | put it in the VFO and leave |
| P1 | zoom out | back to scanning |
| Exit | leave | back to scanning |

It opens on the narrowest range that holds your frequency:

| Range | MHz | One pass |
|---|---|---|
| VHF | 131-178 | 11 s |
| 2M | 144-148 | 0.8 s |
| PS-V (public safety) | 150-162 | about 3 s |
| WX | 162-163 | 0.2 s |
| 220 | 200-286 | about 20 s |
| 1.25M | 222-225 | 0.6 s |
| UHF | 393-572 | about 40 s |
| 70CM | 420-450 | about 7 s |
| PS-U (public safety) | 450-470 | about 5 s |

- **To catch short transmissions, use a small range or zoom in.** With a pass of 1.3 s, all test transmissions of half a
  second were caught, and about half of those of 0.2 s. A signal heard lately is also looked at in between.
- Zooming keeps the signals, the peaks and the waterfall.
- Listening is plain narrow FM without tones, so not digital. The sweep stands still meanwhile.
- Left alone for 10 minutes it closes, because the radio can't save power while it is open. It stays open while you
  listen to something. The signals it heard are kept.
- **PTT does nothing in the scope.** Leave first, or press P2 while listening to take the frequency to the VFO.
- **It won't open while AIS is receiving or TNC mode is on** ("AIS is on: no scope"): change the channel or switch TNC
  off first. APRS isn't received while the scope is open.
- The list holds 40 signals until you switch the radio off; when full, the one silent longest goes. Some entries are
  the radio hearing itself: steady weak carriers on round frequencies such as 150.0 MHz. Ignore those with 0.

Leave without tuning and the radio is exactly as you left it. It measures one 12.5 kHz step at a time, so it's never going to be an SDR.

## Knob scrolls menus

Build the `knobmenu` mod into your image and flash it. Then the channel knob scrolls the menu and the quick pick lists like Up/Down:
clockwise moves down, counter-clockwise moves up. Everywhere else the knob does what it
always did (channel/VFO steps in standby, cursor in the scope). Nothing to set up on the radio. To flip the direction,
swap `KEY_DOWN`/`KEY_UP` in `patches/mods/knobmenu/knobmenu.c`.

## Fast scan

Build the `fastscan` mod into your image and flash it. Nothing to set up: memory scan and VFO scan just run faster. Start, stop and
resume a scan exactly as before.

- **How:** stock checks one channel every ~0.2 s because it fully switches to each one. The mod takes a quick
  signal-strength reading of the channels ahead (~16 ms each) and only lets the radio switch to ones that might
  hold a signal. The radio's own squelch, tone and resume settings still decide whether it stops.
- **Speed:** about 4x on a quiet memory list (a 50-channel lap in about 2.4 s instead of 10.5 s; the channel-name
  display costs a little, 1.5 s without it) and about 6x on a VFO range (600 kHz at 12.5 kHz in about 2.3 s instead
  of 15 s).
- **Display:** while it skips quiet channels the screen shows the channel being checked, about 10 a second
  (name or frequency, whichever your display mode is). With the backlight off it skips those updates and
  scans a bit faster.
- **Squelch level:** the cut-off was measured at the squelch level the radio had during testing (a channel
  must read 6 dB over the noise to be checked by the radio). At a much lower squelch level, very weak signals
  that would open your squelch can be skipped. If you run squelch wide open, lower `MARGIN` in
  `patches/mods/fastscan/fastscan.c` (re-measure with `patches/mods/fastscan/sqsweep.py`).
- With priority channels on, stock still checks the priority channel every other step, so expect about half
  the speedup.
- Not sped up: priority channel checks, and the one step where a VFO scan without a scan range jumps to the
  next band (stock speed).

## Stop a scan where it is

Build the `scanstay` mod into your image and flash it. Stock firmware returns to the channel the scan started from when
you stop a memory scan. With the mod, the radio stays on the channel the scan was on.

- It only works when that channel is in the zone you're in. A scan list member from another zone still goes back
  to the starting channel (staying on it would need a zone switch, which the mod doesn't do).
- VFO scan already stops on the frequency it was on in stock firmware.
- Transmitting during a scan is a codeplug setting, not this mod: the scan list's **Revert Channel**.
  The factory default, *Selected*, transmits on the starting channel. *Selected + TalkBack* transmits on the
  channel the scan is parked on. `tools/scanlist.py show` lists your scan lists with their setting, and
  `tools/scanlist.py revert 1 --yes` sets *Selected + TalkBack* on all of them (the radio reboots).

## Finer volume control

Build the `finevol` mod into your image and flash it. Stock firmware splits the volume knob into 15 steps plus mute,
and they are uneven: 1 dB apart near the top, up to 9 dB apart near the bottom. With the mod every step is 1 dB.

- The number of steps depends on **Max Vol Level** (or **Ear Max Vol** with an earphone plugged in):

  | Setting | Indoor, 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 |
  |---|---|---|---|---|---|---|---|---|
  | Steps | 21 | 24 | 26 | 28 | 30 | 32 | 34 | 36 |

- The quietest step, the loudest step and mute are the same as before. The middle of the knob's travel is quieter
  than it was, because the volume now rises evenly instead of mostly in the first part of the turn.
- FM broadcast radio and Bluetooth audio keep the stock steps.

## Battery voltage

Build the `volts` mod into your image and flash it. The upper right corner then shows the battery voltage, such as
`7.92`, instead of the battery icon.

- You can switch between voltage readout and the stock battery bars icon at any time in
  **Menu → Settings → Radio Set → Display Func → `Batt: Volts` / `Batt: Bars`** (press Enter to toggle; saved across reboots).
- In Volts mode it turns red at the same point where the stock icon would be empty, and updates while you transmit too so you can see how far the battery sags under load.

## APRS receive

Build the `aprs_rx` mod into your image and flash it (`tnc` includes it). Any 878UV then decodes analog APRS
itself, no Bluetooth module needed, on channels with **APRS Receive** on in the channel settings. Packets pop up
like stock APRS and land in the inbox: Menu → APRS → *Ana APRS Info*.

- **Each inbox entry has several pages.** Open an entry and press **Up/Down** to page through it. Nothing on
  the screen hints at this, so it's easy to miss.
- If nothing shows up, check the APRS *Info Filter* (it only lets listed callsigns through when on).

## KISS TNC

Build the `tnc` mod into your image and flash it. It includes the APRS decoder, so leave `aprs_rx` out. A new row appears in the
main menu, **TNC Mode: Off** (with its own icon); press Enter to toggle it. While it's on, **TNC** shows in the top status row
(replacing the Bluetooth icon area cleanly): **solid red** when Bluetooth is off (USB-only), **flashing blue** when Bluetooth is on and waiting for a client, and **solid blue** once a BLE KISS client connects. Turning it on switches dual watch off (the radio only has one receiver, so dual watch would drop incoming packets) and makes the main channel analog (a DMR channel or VFO keeps its frequency); turning it off puts both back exactly as they were.
TNC mode survives power cycles: it's saved with the radio's settings and comes back on at power-up.

While it's on, the USB serial port is a 1200 baud AFSK KISS TNC. Point any KISS application at
`/dev/ttyACM0` (the baud rate doesn't matter): APRS clients, BBS and Winlink clients, or anything
else that speaks KISS. (Mainline Linux dropped its kernel AX.25 stack in 2026, so `kissattach` is gone
from current kernels; userspace KISS clients are unaffected.) Full-length AX.25 frames work both ways, connected mode
included.

- **Receive:** decodes on the main channel (no need for "APRS Receive"). Frames also still go to the radio's own APRS inbox on channels with APRS Receive on.
  On a radio with the APRS board (every D878UVII, a few D878UVs: built with `--hw-aprs`), the
  frames come from the board instead, so the channel needs APRS Receive on, and a frame with a
  0x7E byte in its text is lost (the board's framing).
- **Transmit:** on the main channel's frequency, after waiting for the squelch to close (KISS P and
  SlotTime are honoured). TXDELAY from the host sets the preamble; until it sends one, the APRS
  setting's preamble is used. The radio **refuses to transmit** (drops the frame) while the channel
  has a repeater offset, so a +5 MHz offset can't send your packets off frequency: use a simplex
  channel or VFO.
- **Leaving TNC mode:** the menu row, or from the PC the KISS frame `C0 06 45 58 49 54 C0`
  (SetHardware "EXIT"; `tools/kiss.py off`). The usual KISS "return" command (0xFF) is ignored on
  purpose, since apps send it when they close.
- The CPS programming software doesn't work while TNC mode is on. The debug channel (`radio.py`,
  `flash.py`) does, but only one program can have the port open at a time.

`tools/kiss.py` drives it over USB without touching the radio: `on` (enter TNC mode over USB), `off`,
`status` (mode, counters, last TX frequency), `listen [seconds]` (received frames in TNC2 format),
`send N0CALL APZTNC -p WIDE1-1,WIDE2-1 ">hello"`.

- **Wireless Bluetooth BLE KISS (`tools/bt_kiss.py` & Android app):** on radios with the Bluetooth board (D878UVII Plus / D878UV Plus), turn Bluetooth on in the radio menu along with **TNC Mode: On** — no Bluetooth chip reflashing or pairing PIN required! The mod bridges KISS directly over the stock `ET12_AQQX` BLE GATT UART service (`0xFFE1`: `0xFFE2` Notify / `0xFFE3` Write) even with the USB cable unplugged.
  - **Linux / desktop:** use `tools/bt_kiss.py listen`, `send`, or `bridge --tcp 127.0.0.1:8001 [--pty /tmp/ttyBTKISS]` for Pat Winlink, YAAC, Xastir, or Direwolf.
  - **Android:** install **AnyTone KISS Bridge** (`android/anytone_kiss_bridge/README.md`) to bridge BLE `0xFFE1` to `127.0.0.1:8001` in the background for **APRS++** (*TNC on the network*), **APRSdroid** (*TNC (KISS) → TCP/IP*), and **WoAD** (*KISS over TCP/IP* for Winlink & Packet BBS).

## AIS ship receiver

See which ships are around you. Receive only, ships only.

Build the `ais` mod into your image and flash it.

### Listening

You can launch AIS straight from **Main Menu → `AIS: Ch A`** (with its own ship icon):
- Pressing Enter saves your current channel/VFO in RAM and tunes to **161.975 MHz** (AIS Ch A) in analog mode.
- Opening the menu again shows **`AIS: ->Ch B`** to switch to **162.025 MHz** (AIS Ch B), and then **`AIS: Exit`** to restore your previous channel verbatim (your stored memory channel in NAND is never overwritten).

Or simply tune any VFO or memory channel manually to **161.975** or **162.025 MHz** — AIS still activates automatically whenever you're on those frequencies:

- a red **AIS** shows at the top of the standby screen;
- dual watch is paused and the screen shows the one channel. Tune away and dual watch comes back;
- power save is held off, so expect the battery to drain faster;
- the radio refuses to transmit, whatever the channel's repeater offset says (that goes for the
  sub channel's PTT too, and for APRS beacons).

Ships send alternately on the two frequencies, so one channel hears about half of their reports.
Opening the scope stops AIS decoding until you close it.

### What you see

A ship pops up once it has been heard twice (to weed out false decodes), and again when its name
arrives:

| Line | Meaning |
|---|---|
| `Course:` | where the ship is heading |
| `Spd:` | speed in knots |
| `Dst:` and the compass | distance and direction from you (needs a GPS fix) |
| `MMSI:` | the ship's 9-digit identity (in place of altitude) |
| `ID:` | the ship's name, once heard |

Names are sent only about every 6 minutes, so a ship that passes quickly may show just its MMSI.

### Looking a ship up later

Ships are saved in the APRS inbox (Menu → APRS → *Ana APRS Info*), listed by the last 6 digits of the
MMSI, so you can leave the radio listening and check afterwards. A new entry is made when a ship first
appears and when its name arrives, then at most every 10 minutes while it is still heard (without a
popup). Press **Up/Down** inside an entry to see its other pages (see APRS receive). The inbox survives power-off and drops the oldest entries when it fills. If nothing shows up,
turn the APRS *Info Filter* off and make sure position reports are enabled.

The mod itself tracks the 16 most recently heard ships. In a busier spot, a ship that drops off that
list pops up again as new.

APRS decoding (`tnc`, `aprs_rx`) pauses while you're on an AIS frequency. Switch TNC mode on while you're
somewhere else, or it may not restore dual watch.

## Satellite tracker (`sat`)

Build the `sat` mod into your image (`patches/modbuild.py --model uvii ... sat selfflash`) and load live CelesTrak orbital elements over USB:

```bash
.venv/bin/python tools/sat_update.py write --lat 40.0150 --lon -105.2705 --alt 1655 --yes
```

By default `sat_update.py` loads active amateur FM voice and 1200-baud APRS satellites (`ISS (FM)`, `ISS (APRS)`, `SO-50`, `AO-91`, `PO-101`, `AO-123`, `CAS-3H`, `SONATE-2`, `TEVEL2-1`) into the unused SPI NAND slot `0x02EC0000` (pass `--all-modes` to also include SSB/CW linear and weather satellites, or `--custom FILE.json` for your own list).

Open **Main Menu → Satellite** (dish icon):
- **Observer location:** uses the radio's live GPS fix automatically when locked (green **`GPS`** badge in the header), falling back to your saved home QTH (yellow **`HOM`** badge) when indoors.
- **Pass list:** predicts passes over the next 24 hours on-device with near-Earth Vallado SGP4, sorted by live passes first then soonest AOS. Use the **knob / Up / Down** to scroll, **Menu** to track the selected bird, **P1** to rescan (refreshes GPS), and **Exit** to leave.
- **Live radar & Doppler tracker:** shows a polar sky radar (N/E/S/W horizon + pass track + live dot), azimuth/elevation, AOS/LOS countdown, and live Doppler-corrected RX/TX frequencies (RAM-only tuning — your stored channels in NAND are untouched and restored on Exit).
  - **Knob / Up / Down:** ±500 Hz manual fine-tune offset.
  - **`*`:** cycle TX power (`Lo` / `Mi` / `Hi` / `Turbo`).
  - **P1:** toggle arming CTCSS tone (e.g. `74.4 Hz` for SO-50).
  - **P2:** trigger an APRS TX beacon (on APRS-flagged satellites).
  - **PTT:** transmit on live Doppler-shifted uplink + CTCSS.
  - **Exit:** return to the pass list and restore your previous channel, dual watch, and power save.
