# Factory test mode (AT-D878UV V4.00)

From the code; only the band selection screen has been used on a radio. The mode is for alignment on a bench.

> **Every knob step on a calibration item writes the calibration to NAND at once** (`cal_save_nand`).
> There is no undo or confirmation. Keep a dump, and note the value before touching anything.
> PTT really transmits, on fixed test frequencies, some outside the ham bands: dummy load only.

## Getting in

Hold PTT and the key while switching on, until the screen shows the mode. Leave by switching off.

| Keys | Screen | What it does |
|---|---|---|
| PTT + 1 | TEST MODE | Needs factory byte +2 ≠ 0 or option bit 0 of +6. **With byte +2 = 0 (the test radio) only the MODE item, the band selection, is available**; otherwise all items |
| PTT + Menu | TEST STANDARD | Fixed item DIGIU TEST on 435.000 MHz, turbo power |
| PTT + Exit | TEST STANDARD | Fixed item DIGIU BER on 435.000 MHz: bit error rate receive test |
| PTT + 4 | TEST BHT | Needs byte +2 ≠ 0 and a working Bluetooth board |
| PC command `FALTORY` | | All items, whatever byte +2 says |

`factory_test_mode_enter` sets the flag 0x20000D9B, which also stops settings from being saved, fixes the band
limits and makes `scan_idx` the item number.

## Keys

- Up / Down: previous / next item (0x00–0x45).
- Knob: change the value and save. The step is 1, 10, 100, 1000 or 10000.
- P1: next step size (`test_step_digit_next`).
- `#`: on F1-A0… and REG0…, next coefficient / register.
- MODE item: the knob picks the region. Typing 4 characters stores them in the factory block (+0xB).

## Items

| Item | Label | What it is |
|---|---|---|
| 00–02 | | VHF receive on the low / middle / high test frequency |
| 03–05 | | UHF, the same |
| 06 | FQCU | Frequency trim (DAC ch2) |
| 07–0A | PATU PAHU PAMU PALU | UHF TX power, turbo to low |
| 0B–0E | MODU TONEU CTCW DCSW | UHF deviation, tone, CTCSS and DCS deviation |
| 0F–11 | RXVLU RXVMU RXVHU | UHF receive filter tuning, low / middle / high |
| 12, 13 | SQTHU RSSIU | UHF squelch threshold (60–134). RSSIU: a knob step stores the RSSI being received now |
| 14–17 | A OBHU A OBLU D OBHU D OBLU | UHF analog / digital band-edge values sent to the DSP. Meaning not confirmed |
| 18, 19 | D CTCW, D DCSW | CTCSS / DCS deviation made by the DSP |
| 1A–1C | DIGIU FSKL/M/H | DMR modulation at 400 / 460 / 520 MHz |
| 1D–1F | DIGIU 600Hz 300Hz 1031 | DMR test patterns |
| 20, 21 | DIGIU BER, TEST | Bit error rate; plain DMR |
| 22–25, 26 | PATV PAHV PAMV PALV, PAMV_2 | VHF TX power; 223 MHz power |
| 27–33 | MODV … D OBLV | VHF versions of 0B–17 |
| 34–37 | DIGIV FSKL/M/H, FSKH2 | DMR modulation at 136 / 155 / 174 / 225 MHz |
| 38–3C | DIGIV … | VHF versions of 1D–21 |
| 3D | VBAT | Battery voltage offset |
| 3E | F1-A0 … F3-B2 | DSP equaliser coefficients; `#` steps through the 15 |
| 3F | REG0 … REG15 | 16 raw values in hex, applied with an RF reload. Purpose unknown |
| 40, 41 | MIC, AGC | Written to the **same bytes** as F1-A0 (0x2000F4BC / BD), so changing one spoils the other |
| 42 | MODE | Region / band selection |
| 43–45 | | FM broadcast receive on 87.5, 97.5 and 108.0 MHz |

MODV, CTCWV and DCSWV change the same bytes as their UHF versions.

## From a PC

After `FALTORY` (session 2): `T` + parameter number + u16 (big-endian) sets a value, jumps to its item and saves;
`G` reads it back (reply `T`). `D` (set without applying) and `q` (reply `D`) are the plain versions, and 0xA4
writes the tables. Handlers: `pc_cal_set_live` 0x0807DA86, `pc_cal_get_live` 0x0807EAD2, `pc_cal_set` 0x0807D4BA,
`pc_cal_get` 0x0807E484. Parameter numbers are not item numbers: see the switch in each handler.
