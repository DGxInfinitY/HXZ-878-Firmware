# AnyTone KISS Bridge (Android)

Android companion app for the `tnc` v2+ wireless Bluetooth BLE KISS TNC mod on the **AnyTone AT-D878UVII Plus** (and D878UV Plus with the stock `ET12_AQQX` Bluetooth/APRS daughterboard).

It bridges the radio's stock BLE GATT UART service (`0xFFE1`: `0xFFE2` Notify / `0xFFE3` Write) to a local **TCP KISS server (`127.0.0.1:8001`)** inside an Android Foreground Service, so any Android APRS, Winlink, or Packet BBS app that speaks KISS over TCP/IP works wirelessly with **no pairing PIN** and **no Bluetooth chip reflashing**.

## Features

- **Zero-config BLE discovery:** scans for `ELET_*` / `0xFFE1` radios (with an optional *All BLE* toggle) and remembers your last radio for 1-tap reconnect.
- **Reliable RF-hardened BLE transport:** sends KISS frames in ACKed 8-byte `WRITE_TYPE_DEFAULT` chunks with automatic retry and 2.5 s inter-frame pacing so multi-part split messages transmit cleanly back-to-back without overrunning UART4 or colliding with RF TX.
- **Background Foreground Service:** stays connected with auto-reconnect and a persistent status notification while you switch to APRS++, APRSdroid, or WoAD.
- **Live color-coded AX.25 packet monitor:** decodes KISS frames to TNC2 format right in the app (**bold cyan** `RX:`, **green** `TX`, **soft green** ACKs, **amber/red** warnings/errors), keeps 1,000 lines of history, and includes an **`RX only`** filter toggle.
- **Quick radio controls:**
  - **Test Link:** sends a silent KISS `TXDELAY=350ms` frame (no RF TX) and confirms `TEST OK: Radio BLE ACKed` in the log.
  - **Radio TNC Off:** wirelessly sends `C0 06 45 58 49 54 C0` (`SetHardware "EXIT"`) to turn TNC mode off on the radio.

## Quick Start

### 1. Install the APK
Download the latest `AnyToneKissBridge-v*.apk` from the GitHub Releases page (or build it yourself below), open it on your Android phone (Android 8.0+ / API 26+), and allow installing from your browser/Files app if prompted.

### 2. Prepare the AnyTone Radio
1. Flash a firmware image built with `tnc` v2+ (`patches/modbuild.py --model uvii tnc ... selfflash`).
2. Select an **Analog simplex channel** as your **MAIN** (highlighted) channel — e.g. `144.390 MHz` with `TX == RX` (no repeater offset) and **RX CTCSS/DCS OFF**.
   - On UVII Plus (`--hw-aprs`), enable **APRS Receive: On** or **On(Mute)** on that channel so the hardware APRS modem decodes incoming RX packets (`On(Mute)` keeps the speaker silent while decoding normally).
3. Turn Bluetooth ON: **Menu → Bluetooth → BT On**.
4. Enable TNC mode: **Menu → `TNC Mode: On`** (a red **`TNC`** badge appears in the status bar).

### 3. Connect the Bridge
1. Open **AnyTone KISS** and grant Bluetooth & notification permissions.
2. Tap **Scan BLE** and tap your **`ELET_AGHF_LE...`** radio.
3. Wait for the top banner to turn green:
   - `BLE: Connected (ELET_AGHF_LE...)`
   - `TCP: 127.0.0.1:8001 (0 app)`
4. Optional: tap **Test Link** to confirm `TEST OK: Radio BLE ACKed TXDELAY (link good!)` (no RF transmission).

### 4. Configure Your Packet / APRS App

#### APRS++
1. Go to **Setup → Radio → Connection** and tap **`TNC on the network`**.
2. Set **Host:** `127.0.0.1`, **Port:** `8001`.
3. Turn **Connect to the radio** ON.
4. AnyTone KISS will show `(1 app)` connected. Incoming packets appear in **bold cyan** in the bridge log and live on APRS++'s Map/Stations/Messages; outbound beacons and messages transmit over RF via BLE.

#### APRSdroid
1. Go to **Preferences → Connection Preferences**:
   - **Connection Protocol:** `TNC (KISS)`
   - **Connection Type:** `TCP/IP`
   - **Host:** `127.0.0.1`
   - **Port:** `8001`
2. Tap **Start Tracking**.

#### WoAD (Winlink / Packet BBS)
1. Go to **Sessions → Packet** (or **Winlink Packet**):
   - **TNC Type:** `KISS over TCP/IP`
   - **Host / Address:** `127.0.0.1`
   - **Port:** `8001`
2. Connect to your local Winlink RMS or AX.25 Packet BBS gateway (full-length AX.25 connected-mode frames are supported both ways).

## Troubleshooting

- **Bridge connects, `Radio TNC Off` works, but outbound packets don't key up:**
  - Verify the **MAIN** (highlighted) channel is a **simplex analog** channel (`TX freq == RX freq`) with TX allowed (`tnc` drops TX on repeater-offset channels to prevent transmitting off-frequency).
  - Verify squelch isn't stuck open (CSMA waits while the green RX LED is lit).
- **TX works, but `RX 0`:**
  - Make sure the highlighted MAIN channel has **APRS Receive: On** or **On(Mute)** enabled and **RX CTCSS/DCS OFF**.
- **Want to verify the link without transmitting RF:**
  - Tap **Test Link** (verifies BLE GATT write + ACK) or **Radio TNC Off** (verifies `tnc_bt_rx` on the radio's MCU by clearing the red `TNC` badge).

## Building from Source

Zero Gradle required — `build.sh` compiles directly with `aapt2`, `ecj`, `d8`, `zipalign`, and `apksigner` into a ~33 KB signed APK at `out/AnyToneKissBridge.apk`:

```bash
# Prerequisites in work/android-tools/ (user-space, no sudo):
#   work/android-tools/ecj.jar
#   work/android-tools/sdk/platforms/android-34/android.jar
#   work/android-tools/sdk/build-tools/34.0.0/{aapt2,d8,zipalign,apksigner,core-lambda-stubs.jar}
# Plus Java 21 JRE (java + keytool).

bash android/anytone_kiss_bridge/build.sh
```

## Protocol Notes

| BLE GATT UUID | Direction | Radio UART4 Framing |
|---|---|---|
| `0000ffe1-0000-1000-8000-00805f9b34fb` | Service | Stock `ET12_AQQX` BLE UART |
| `0000ffe2-0000-1000-8000-00805f9b34fb` | Radio → Phone (Notify, ≤20 B) | `AT+DATA=00,<len>\r\n<KISS>` |
| `0000ffe3-0000-1000-8000-00805f9b34fb` | Phone → Radio (Write, 8 B ACKed) | `+DATA:00,<len>\r\n<KISS>` |
