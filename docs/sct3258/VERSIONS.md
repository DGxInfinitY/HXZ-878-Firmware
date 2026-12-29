# SCT3258 firmware: V2.01.07BA against V2.01.05NJ

What differs in the DMR app (`main`) and its overlays, read out of both images. Nothing here has been tried on
hardware unless it says so. Addresses are 07BA's, 05NJ's in brackets where useful.

## Changes that matter to the MCU

| what | 05NJ | 07BA |
|---|---|---|
| **PCM through FID 00** | no-op | decoded speech out and encoder input in, 8 kHz 16-bit, switched by `VOCODER_IO_SET` b1:0 / b7 (INTERFACE §5) |
| **Encrypted-voice signalling** | rejects `43 00 0A` (PI header) and `43 1F 02` (key ID / algorithm), both sent by stock MCU firmware | accepts both; the second goes into voice burst F |
| **More than one embedded LC** | one LC per call | LCs with FLCO 4 and up are kept beside the call's LC and sent in turn |
| **Reverse channel** | standalone bursts (`43 20 02`), sent and received | embedded in voice burst F only; `43 20` is a no-op and the standalone sync pattern is gone |
| **Data types** | 15 (CSBK coding) accepted; 0 and 11 rejected | 0 and 11 accepted; 15 rejected |
| **CALL_OPTION o4** | b1 reports reverse channel | b3 reports reverse channel, b5 turns on a voice burst relay, b1 does nothing |
| **I2C_OPERATION 6A read** | reads codec registers | **always rejected**, so `tools/codec_probe.py` cannot read the codec; writes still work |
| **CHAN_D** | `[FF][opt]` b0, b1 | also b7:0 frame queue, and `[FE]` = tone generator reset |
| **ID / group fields 50 51** | accepted and discarded | rejected |
| **Voice delay (CALL_OPTION o1)** | applied by the 20 ms transmit task | stored, not applied |
| **ANALOG_TONE 1F** | handler always in memory | handler in the analog overlay and not gated: **must not be sent with AMBE+2 loaded** |
| **Error replies** | almost every rejected field answers `17 06` | the handler's own code: stub `17 01`, too short `17 05`; gated fields answer `17 06` instead of `17 0E`. Hardware confirms the first two |

## Inside the chip

- **New overlay** at flash 5:1000 (trailer type `17`, code `f800`–`fb0f`): the BPTC / Hamming coder that was in `main`,
  loaded once at the first `VOCODER_SEL`.
- **Digital squelch** opens after 12 good readings instead of 60. The conditions changed too: 07BA compares the noise level
  alone, 05NJ also wanted in-band level and DC offset.
- **Reception while transmitting:** the audio interrupt (`audio_block_32`) has new slot timers, can start a transmission at a
  slot time taken from reception (`43 F3 0A`), and several receive resets are skipped during duplex work when `d3d18` b13 is set.
  Together with the burst ring at `d1166` this looks like single-frequency relaying; the sequence that uses it is unknown.
- **AMBE FEC off** (`VOCODER_CMODE` b4 = 1): the frame routines now call the voice-ID insert and check themselves in this mode.
- **Voice ID** is otherwise unchanged: same pattern (`chip_id ^ C6B8E294h`, one bit every 16 frames), same check, same
  30 s (1500 frames) before its effect starts.
- **`VOCODER_CMODE`** no longer looks at b5 and licence bit 23 before turning on the feature behind licence bit 28.
  The analog-call options that licence bit 14 allowed (voice
  to and from the host in analog mode) are no longer set up.
- `VOCODER_SEL` lets type `0D` through as is; no overlay in the image carries that type.

## The same in both

- Field descriptor table (`d16d8`), handler table addresses (`d15d8`, `d1658`), gate table (`d1858`), overlay flash map.
- Both AMBE+2 overlays (types `04`, `0C`), word for word, so every `voc` name and address.
- The boot loader's DES and LFSR parts.
- The receive prefilter and the 51 root-raised-cosine taps.

## Moved addresses

`main` was relinked and partly recompiled: almost nothing outside the tables above stays put, and there is no constant
offset. The ones notes and tools use most:

Code: `sched_run_one_task` 1ef2 (1e2a), `poll_host_events` 140a (1390), `isr_audio_sample` 02fc (02de), `isr_host_rx` 056a
(059e), `isr_host_tx` 03fe (0432), `host_packet_parse` 7aca (7aaa), `host_send_field` 77ec (77ac), `field_dispatch`
79c6 (79a6), `fid01_chan_d_write` 4c74 (4b72), `fid43_data_frame_write` 4e18 (4cb6), `dmr_tx_frame_submit` 4164
(405a), `fid79_dmr_call_option` 403a (3f34), `fid3f_poke_data` 2d62 (2d9c), `field_read_common` 2d74 (2dae),
`fid38_accept_nop` 2654 (26b2), `vocoder_sel_set` 2aee (2b4a), `vocoder_overlay_load` 2a3c (2a98), `overlay_load_core`
29c0 (2a22), `overlay_copy_from_flash` 28ea (2944), `ram_write_words` 2a4e (2aaa), `modem_rx_demod_20ms` 18e8 (18be),
`modem_rx_sync_correlate` 152c (1548), `modem_tx_modulate_20ms` 1c00 (1b32), `dmr_rx_burst_poll` 3bce (39f4),
`dmr_rx_voice_embedded` 3a0e (8252), `dmr_rx_data_decode` 48a0 (4748), `dmr_tx_burst_poll` 5978 (58a6),
`dmr_vbptc_encode` f8d4 (69aa), `hamming_product_decode` f99e (6a66), `voice_id_insert_bit` 26ba (2718),
`voice_id_check_bit` 26f6 (2754), `license_check` 25fa (2658).

Data: `task_table` d2f3b (d3022), `vocoder_io_set` d3f7f (d4024), `chan_d_opts` d3f7c (d4021), `chan_d_frames` d3f7d
(d4022), `report_field_mask` d3f80 (d4025), `voice_delay` d2746 (d27c6), `license_word` d3a94 (d3da2), `chip_id` d2a3e
(d2abe), `modem_rrc_taps` d2e9b (d2f83), `modem_rx_prefilter` d2e91 (d2f79), `modem_sync_ms_bs` d2e1d (d2e85),
`modem_sync_state` d4006 (d4071), `dmr_tx_lc` d3d17 (d3fa5), `dmr_rx_slot_number` d3bd1 (d3eb5),
`frame_ticks_decode_max` d32ac (d3538).

05NJ functions with no counterpart in 07BA (merged into their callers or gone): `voice_delay_exchange`, `task16`,
`clear_mic_frame`, `clear_rx_frame`, `modem_rx_slot_windows`, `squelch_dc_track`, `dmr_rx_embedded_rc_check`,
`dmr_rx_rc_burst`, `dmr_rc_burst_build`, `dmr_burst_put_rc_bits`, `dmr_burst_put_emb`, `dmr_burst_get_rc_bits`,
`dmr_burst_get_emb`, `dmr_burst_get_embedded_rc_bits`, `hamming7_4_encode_to`, `hamming16_11_encode`,
`voice_delay_set_read_ptr`, `i2c_read`.
