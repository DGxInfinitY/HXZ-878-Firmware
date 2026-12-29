# Remote triggers — what a received signal can make the D878UV do

A map of everything the stock V4.00 firmware does in response to an over-the-air signal, with
no user action: DMR control commands, DMR text commands, DMR calls, and analog signalling. All of
it is from static RE (decompile + emulation); nothing was transmitted at a radio. Addresses are
V4.00 MCU. The QX text layer has its own detailed write-up in [dmr_qx_commands.md](dmr_qx_commands.md).

## DMR control commands (CSBK)

A CSBK is a single-burst DMR control message. `sct_data_rx_parse` copies the first 4 bytes into
`dmr_csbk_buf` and calls `dmr_csbk_match` (`0808F446`), which compares them byte-for-byte against a
fixed template table at `0x080DE598` and returns an internal code; `dmr_rx_event_sm` (`080671F8`)
maps the code to an action.

| Template | Action | Gate (default) |
|----------|--------|----------------|
| `A4 10 00 7F` | **kill** — disables the radio | `radio_settings[0x3C]` Digital Remote Stun&Kill — **off** |
| `A4 10 00 7E` | wake / re-enable | ungated |
| `9D 10 00 01` | **remote monitor** — radio keys up and transmits live mic audio | `radio_settings[0x3E]` Remote Monitor — **off** |
| `9F 10 00 00` | radio check / call alert — beep + display | ungated |

Kill is stored in `region_info[0]` (factory block, survives a reboot). The
match verifies only the command signature, not the sender's DMR ID.

## DMR text commands (QX CMD) and messages

See [dmr_qx_commands.md](dmr_qx_commands.md) for the full command set. In brief, a received DMR SMS
goes to `qx_cmd_parse` → `dmr_rx_text_dispatch`:

- `QX CMD 002` — relay the message out the USB/PC port (no PC session active).
- `QX CMD 003` / `004` — **transmit a GPS position reply** (`003` requires Get GPS Positioning).
- `QX CMD 008` — emergency-alarm display.
- `QX CMD 009` — display a received position.
- plain SMS — stored and displayed.

No sender authentication. A killed radio (`region_info[0]`) ignores all of them.

## DMR calls

A received voice or data call unmutes audio, shows the caller ID and talkgroup, and auto-records if
channel recording is enabled. No action beyond display / unmute.

## Analog signalling (DTMF / 2-Tone / 5-Tone)

Decoded in **software** — there is no hardware 5-tone/2-tone decoder. `sigdec_select_for_channel`
(`0800DE8C`) reads the channel's decode type from the high nibble of `rf_chan_rec[0x1A]` and starts
one of three TIM6/ADC sampling modes:

| `rf_chan_rec[0x1A] >> 4` | mode | front end |
|---|---|---|
| 0 / ≥4 | off | — |
| 1 | 9k capture | `sigdec_start_9k_capture` |
| 2 | tone sampling | `sigdec_start_tone_sampling` → `sigdec_tone_sampling_step` |
| 3 | zero-cross period | `sigdec_start_period_count` → `sigdec_poll` → `sigdec_period_analyze` / `_classify` / `_accumulate` / `_finalize` / `sigdec_seq_complete` |

`tim6_audio_zero_cross_period` (in `TIM6_IRQHandler`) measures audio periods into `audio_zc_periods`;
`sigdec_period_classify` maps a period to a tone digit via the 5-tone standard of the selected side
(`tone5_std_get`, period table `0809FDC8`). A call to the radio's own ID alerts and shows the ID and, if
the Decode Response is "Beep & Respond", sends its own ID back (`sigdec_seq_complete` → `tone5_send_start`).

**DTMF and 5-tone can kill, stun and wake the radio**, if the codes are programmed. The same codes are
used for sending and for receiving:

| Signalling | Handler | Code |
|---|---|---|
| DTMF | `dtmf_rx_done` → `dtmf_rx_kill_check`, `dtmf_rx_stun_check` | `dtmf_kill_code`, `dtmf_stun_code` (NAND `0x24C10B0` / `0x24C10C0`); either code + `#` wakes |
| 5-tone | `tone5_rx_done` → `tone5_rx_function` | the 16 information IDs at NAND `0x24C0D00` (`tone5_info`); the entry's Function Option picks squelch off, call all, alarm, **kill**, **stun**, **wake** or message group |

- **Kill** sets `region_info[0]`, **stun** sets `region_info[1]` (PTT blocked). Both are saved to the factory
  block, so they survive a reboot. Wake clears both; so does ending a PC read or write session.
- Conditions: an analog channel whose optional signalling is DTMF / 5-tone, and a matching code. The factory
  default has none (DTMF codes empty, 5-tone entries zero). On a channel whose squelch mode is 3
  (`rf_chan_rec[0x19] >> 4`), `sig_rx_accept` also wants the CTCSS/DCS match.
- The Remote Stun&Kill setting (`radio_settings[0x3C]`) is **not** checked on this path. To be safe, leave the
  codes empty.
- No analog remote monitor. 2-tone was not traced for these functions.

CTCSS / DCS sub-audible squelch is separate and handled in the AT1846S hardware.

## Summary — the sharp end

- **Can make the radio transmit:** remote monitor (live audio, off by default); GPS position reply
  (`QX CMD 003`/`004`); call-alert ack; analog auto-ID respond.
- **Can disable the radio:** DMR kill (off by default), and DTMF / 5-tone kill and stun (no setting, but only
  with codes programmed).
- **Cannot:** be monitored over analog; have its codeplug rewritten over the air. The only thing a received
  command was seen to save is the kill / stun state in the factory block.
