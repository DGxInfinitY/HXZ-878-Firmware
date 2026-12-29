# finevol mod — agent notes
Volume knob in 1 dB steps. User guide: `docs/features.md`. On hardware: fine level, 0-15 level and codec gain agree at one knob position; full sweep and listening test still open.

## Stock volume path
- PC2 pot → ADC DMA → `battery_monitor_step` (p14) averages 4 readings → `vol_knob_level` (0 below 0x79, 15 from 0xF60, 274 counts per level between; it subtracts 0x78 from `vol_knob_avg` in place) → `vol_level_set` (popup 1, `vol_level_cur`, `vol_level`) → `vol_level_apply` → `vol_codec_gain_send` → keyparam 0xD, sent by p8 → codec page 1 reg 0x10 (HPL driver gain, -6..+29 dB, 1 dB steps).
- Gain = `vol_gain_code[vol_gain_idx[max_vol*15 + level-1]]`. Max Vol = `radio_settings[0x3B]`, or `[0x52]` (Ear Max Vol) with `earphone_plugged`; 0 = Indoor, 1-8. Indoor also lowers the digital speaker gain (`digi_spk_gain_update`), which this mod leaves alone.
- Hysteresis exists only downwards: 50 counts below `vol_knob_last`. The finest step here is 106 counts.
- `vol_level_cur` = 0xFF asks for a re-apply without popup (Max Vol changed, earphone plugged, …).
- Mute is the speaker amp (`rx_audio_route_update`, `vol_level` = 0), not the codec.

## Design
- Knob travel is split evenly over all gains up to the setting's maximum (last table column + 1 = 21-36). Same minimum, maximum and mute as stock; the middle of the travel is quieter, since stock's curve rises steeply at first.
- `vol_level_cur` = fine level; `vol_level` stays 0-15 because its readers need that: FM chip (ORed into a 4-bit field), BT, beeps, bar painter's `< 15` test, amp mute. **Never store the fine level there.** So FM broadcast and Bluetooth keep 16 steps.
- `finevol_gain` hooks the dispatch inside `vol_codec_gain_send`, so baseband restarts (`sct_key_init`) resend the fine gain too.
- `finevol_init` (main, pre-OS) sets the fine level so the first poll doesn't pop up the bar at boot.
- `factory_test_mode`, `bt_factory_test`, `vol_pc_override`: all hooks pass through to stock.
- Steps finer than 1 dB would need the DAC digital volume (page 0 reg 0x41/0x42). Avoided: the DACs also make the TX modulation, so a leftover setting could change the deviation.
