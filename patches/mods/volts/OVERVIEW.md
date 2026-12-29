# volts mod — agent notes
Battery voltage ("7.92") in the status row instead of the battery icon. User guide: `docs/features.md`. Confirmed on hardware (D878UV).

- Stock: `battery_monitor_step` (p14) averages PC1 into `battery_10mv` every 32 polls → `battery_icon_level_update` (0-3, hysteresis, frozen during TX) → `app_event_post(1)` on a level change → `status_bar_paint` bit 0 draws bitmap 0x14 + level at (0x8C, 2), in red at level 0.
- `volts_paint` replaces only the bitmap call, so stock's red and its paint conditions stay (screens < 0x0D). `volts_poll` posts the same event when the voltage is 20 mV or more from what's on screen, also during TX (the sag shows, unlike with the icon).
- Font 8 because there are only 20 px: the CTCSS/colour-code text ends at x 0x8B, and "7.9" in the row's usual font 10 is up to 23 px wide. Every digit is 5 px wide in font 8, so each paint covers the last one completely.
- `lcd_draw_text` width 19, not 20: it fills up to and including x + width, and x 0xA0 is off the screen.
- Mod RAM isn't cleared at boot; the first paint sets it.
