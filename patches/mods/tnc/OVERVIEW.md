# tnc mod — agent notes
KISS TNC on USB (`tools/kiss.py`) and wireless BLE (`tools/bt_kiss.py`, stock `ET12_AQQX` service `0xFFE1`); AFSK1200 RX via `aprs_rx.c`, TX through the stock APRS AFSK path. User/host side: `docs/aprs.md` "The tnc mod", `docs/features.md`.

## Structure
- `#include`s `../aprs_rx/aprs_rx.c` through its `APRS_DEMOD_ON` / `APRS_ON_FRAME` override points; `MAXF` raised to 332 (full-length AX.25). So it shares aprs_rx's hooks: either/or with `aprs_rx` and `capture`, chains with `ais`.
- RAM 2656 B (`BT_IN_SZ=64`); 1008 B with the APRS board (`RAM_HW_APRS`, `BT_IN_SZ=256`). Mod RAM survives warm resets (`flash.py reset`); detect a reboot as `OSTime` going backwards.

## Hooks
| Site | Call replaced | Purpose |
|---|---|---|
| 0x08081158 | `usb_pc_link_step` → `usb_cdc_rx_arm` | In TNC mode consume the packet as KISS, zero `usb_rx_pending_len` (no CPS dispatch), re-arm only when the decoder has room → host NAK flow control. `usb_rx_done` stays 1 so stock re-calls the hook every loop |
| 0x080813E4 | p3 → `radio_quiesce_for_pc` | 10 ms tick: KISS out ≤63 B/packet via `usb_ep_tx_start` (no ZLP; first packet copied at once) + CSMA/TX state machine |
| 0x0806ED56 | `aprs_tx_frame_prepare` → `aprs_build_tx_frame` | our frame when keyed |
| 0x08075176 / 0x0807518E | `bt_rx_line_at_byte` → `bt_parse_at_response` | chainable (IRQ): track `+CONN`/`+DISC`/`+BTOFF`/`+READY` for BLE badge state and copy `+DATA:00,<len>\r\n<payload>` BLE `0xFFE3` bytes into `bt_in[]` ring in TNC mode |
| 0x080452A8 | `menu_L1_show` → `menu_top_hide_count` | chainable: +1 top-menu row (`my_vis`/`my_id` dynamic) in a RAM copy of `list_items` |
| 0x08045A50 | `menu_L1_enter` → `menu_goto_node` | toggle mode; redraw event 0x607E5 |
| 0x08038C0A / 0x08038C34 | `menu_icon_row` | icon slot 11/12 is erased SPI flash: paint our 16×16 after the stock draw |
| 0x0803F8D8 | `paint_standby` → `status_bar_paint` | wipe full BT/P icon box (`x=0x56..0x76, y=0..13`) and draw `TNC` (solid red if BT off, flashing blue if BT on waiting, solid blue when BLE connected) |

## Mode and TX
- `tnc_mode_apply` runs in p3 only; menu and `kiss.py on` just post `req`. It turns dual watch off and clears main channel mode bits (RAM), storing originals + on-flag in spare `radio_settings` 0x54–0x56 persisted with `settings_save_nand` → survives power cycles, re-applied 100 p3 loops after boot.
- TX: `aprs_tx_freq_10hz` ← `tx_freq_a`, `rf_cmd_post(0x16)`, `aprs_tx_restore_after`=1. Refused unless main is pure analog with `tx_freq_a`==`rx_freq_a`.
- Turning TNC on while `ais` is active saves ais's paused dual-watch setting as the "original".

## BLE KISS transport (`ET12_AQQX`, no BT chip flashing)
- Verified live on `ET12_AQQX_V10036`: advertises `ELET_AGHF_LE*`, GATT service `0xFFE1` exposes `0xFFE2` (Notify, TX) and `0xFFE3` (Write/WriteNoResp, RX) with 20-byte MTU and 8-bit binary transparency, separate from BT-01 pipe `0xFF01` (`+ADATA:01,`).
- Active whenever TNC mode is ON, `bt_module_ok == 1`, and `radio_settings[0xB1] != 0` — works with USB unplugged (`usb_dev_state != 3`) or simultaneously with USB.
- RX: `tnc_bt_rx` pushes `+DATA:00,` payload bytes into SPSC ring `bt_in[]` from `UART4_IRQHandler`; `bt_drain` feeds `kiss_feed()` in `task_p3`.
- TX: `bt_kiss_out` drains `kraw[]` in ≤20-byte `AT+DATA=00,<2-digit len>\r\n<bytes>` bursts every 30 ms (`BT_PACE=3`) under `bt_uart4_tx_sem` (`0x20000EF0`).

## Gotchas
- The debug channel is served before the hook, so it coexists. A mid-frame 64-byte KISS chunk that is byte-identical to a D1 poke packet would be executed as a poke (~1e-7).
