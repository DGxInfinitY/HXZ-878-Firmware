# volts mod — agent notes
Battery voltage ("7.92") in the status row, switchable back to stock battery bars from **Menu → Settings → Radio Set → Display Func** (`Batt: Volts` / `Batt: Bars`). User guide: `docs/features.md`. Confirmed on hardware (D878UV).

- Stock: `battery_monitor_step` (p14) averages PC1 into `battery_10mv` every 32 polls → `battery_icon_level_update` (0-3, hysteresis, frozen during TX) → `app_event_post(1)` on a level change → `status_bar_paint` bit 0 draws bitmap 0x14 + level at (0x8C, 2), in red at level 0.
- Mode byte: `radio_settings[0x40]` (free byte saved by `settings_save_nand()`): `1` = stock bars, anything else (`0`, default) = voltage text.
- `volts_paint` wraps the bitmap call: in Bars mode it forwards to `lcd_draw_bitmap_1bpp(x, y, icon)`; in Volts mode it draws the voltage text with stock's fg color (red at level 0) and paint conditions (screens < 0x0D). `volts_poll` posts the 20 mV repaint event only in Volts mode.
- Display Func menu hooks (chainable): `0x0804A310` (`menu_L4_show` Radio Set common tail → `menu_list_top_update`, matching `menu_path[2] == 1` in both Amateur and Commercial mode) appends `"Batt: Volts"` / `"Batt: Bars"`, and `0x0804BF32` (`menu_L4_enter` → `menu_goto_node`) toggles `radio_settings[0x40]`, saves via `settings_save_nand()`, and posts `0x607E5` to redraw in place.
- Font 8 because there are only 20 px: the CTCSS/colour-code text ends at x 0x8B, and "7.9" in the row's usual font 10 is up to 23 px wide. Every digit is 5 px wide in font 8, so each paint covers the last one completely.
- `lcd_draw_text` width 19, not 20: it fills up to and including x + width, and x 0xA0 is off the screen.
- Mod RAM isn't cleared at boot; the first paint sets `shown`, and `volts_l4_top` writes `items[]`/`my_row` on every menu open.
