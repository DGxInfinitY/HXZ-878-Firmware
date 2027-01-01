# sat mod — agent notes
Full near-Earth Vallado SGP4 satellite tracker, polar sky radar, and live RX/TX Doppler controller
for AT-D878UV / AT-D878UVII V4.00. Restores and upgrades the Satellite feature removed after V3.08N.

## Structure
- `sat_sgp4.h`: IEEE-754 double-precision Vallado SGP4 (WGS72), IAU-82 GMST, WGS84 topocentric SEZ
  look angles (Az/El/Range/RangeRate), Doppler, and 60 s bracket + 7-step bisection pass predictor.
  Calls stock firmware's `sin`, `cos`, `sqrt`, `atan`, and `__aeabi_d*` (zero libm bloat; soft-float
  so uC/OS-II FPU context is never touched).
- `sat.c`: Main menu row `"Satellite"` + 16×16 dish icon (chained cleanly with `tnc`), pass list,
  polar sky radar + telemetry renderer (`screen_id` 0x22, chained with `scope` and `snake`), and
  RAM-only Doppler RX/TX + CTCSS/Arm/APRS controller (zero NAND wear; restores `cur_chan_rec`,
  Dual Watch, and Power Save verbatim on Exit).
- RAM 896 B (`struct sat_state`), 0 B boot RAM (runs via p10/p12/p14 hooks, no extra task stack).

## SPI NAND storage (`0x02EC0000` / `0x02EE0000` A/B pair)
- Reuses V3.08N's unused satellite A/B block (`docs/nand.md`).
- Header (`struct sat_nand_hdr`, 64 B): `"SAT2"` magic, version 1, count (1..64), fallback home
  lat/lon/alt (used when `gps_fix_valid == 0`), `min_el_deg`, `rx_deadband_10hz`, `updated_unix`,
  IEEE CRC32 over header[0..27] + all records.
- Records (`struct sat_rec`, 128 B × up to 64): pre-parsed binary SGP4 elements (`no_kozai`, `ecco`,
  `inclo`, `nodeo`, `argpo`, `mo`, `bstar`, UTC `epoch_unix` + `epoch_frac_us`), RX/TX/APRS base
  frequencies (10 Hz), RX/TX/Arm CTCSS (0.1 Hz), flags (`INVERT`, `WIDE25K`, `APRS`), default power.
- Uploaded from Linux with `tools/sat_update.py` (fetches live CelesTrak amateur + weather TLEs).

## Hooks (all chainable — coexists with every other mod)
| Site | Call replaced | Purpose |
|---|---|---|
| 0x080452A8 | `menu_L1_show` → `menu_top_hide_count` | +1 main-menu row `"Satellite"` (chains with `tnc`) |
| 0x08045A50 | `menu_L1_enter` → `menu_goto_node` | Enter on our row opens `sat` (`screen_id` 0x22) |
| 0x08038C0A / 0x08038C34 | `menu_icon_row` | 16×16 RGB565 dish icon on our slot |
| 0x080124E2 / 0x080124CE | p10 `ui_key_handler` / `ptt_press` | keys & live Doppler TX/Arm/RX-only block |
| 0x080427E4 | p12 `ui_render` | pass list + polar sky radar under `lcd_bus_sem` |
| 0x08029D64 | p14 `aprs_rx_frame_process` | deferred pass scan + 1 Hz live Doppler tick |
