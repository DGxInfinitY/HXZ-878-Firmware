# Remote triggers — what a received signal can make the D878UV do

A map of everything the stock V4.00 firmware does in response to an over-the-air signal, with
no user action: DMR control commands, DMR text commands, DMR calls, and analog signalling. All of
it is from static RE (decompile + emulation); nothing was transmitted at a radio. Addresses are
V4.00 MCU. The QX text layer has its own detailed write-up in [dmr_qx_commands.md](dmr_qx_commands.md).

## DMR control commands (CSBK)

A CSBK is a single-burst DMR control message. `sct_data_rx_parse` copies the first 4 bytes into
`DAT_20012DA6` and calls `dmr_csbk_match` (`0808F446`), which compares them byte-for-byte against a
fixed template table at `0x080DE598` and returns an internal code; `dmr_rx_event_sm` (`080671F8`)
maps the code to an action.

| Template | Action | Gate (default) |
|----------|--------|----------------|
| `A4 10 00 7F` | **kill** — disables the radio | `radio_settings[0x3C]` Digital Remote Stun&Kill — **off** |
| `A4 10 00 7E` | wake / re-enable | ungated |
| `9D 10 00 01` | **remote monitor** — radio keys up and transmits live mic audio | `radio_settings[0x3E]` Remote Monitor — **off** |
| `9F 10 00 00` | radio check / call alert — beep + display | ungated |

All of the above are also disabled in region / professional-lock mode (`region_info[0] != 0`). The
match verifies only the command signature, not the sender's DMR ID.

## DMR text commands (QX CMD) and messages

See [dmr_qx_commands.md](dmr_qx_commands.md) for the full command set. In brief, a received DMR SMS
goes to `qx_cmd_parse` → `dmr_rx_text_dispatch`:

- `QX CMD 002` — relay the message out the USB/PC port (no PC session active).
- `QX CMD 003` / `004` — **transmit a GPS position reply** (`003` requires Get GPS Positioning).
- `QX CMD 008` — emergency-alarm display.
- `QX CMD 009` — display a received position.
- plain SMS — stored and displayed.

No sender authentication, and all disabled in region-lock mode.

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
`sigdec_period_classify` maps a period to a tone digit via the selected standard (`radio_settings[0x2C]`,
freq table `0809FDC8`). On a completed decode, `sigdec_match_action` (`0800A94C`) drives the channel's
**Decode Response**: an alert beep and the decoded ID on screen, and — only if the channel is set to
"Beep & Respond" (off by default) — an auto-ID transmit of the radio's *own* ID tones.

**The analog decoder reads no "Function Option" and has no path to stun/kill/monitor.** The
CPS exposes Remotely-Kill/Stun code fields and a Function-Option list in the signalling block
(`0x024C0000`), but those are used on the **encode** side — the codes this radio *sends* to command
another radio. On receive, analog decode is paging / alert / caller-ID only.

CTCSS / DCS sub-audible squelch is separate and handled in the AT1846S hardware.

## Summary — the sharp end

- **Can make the radio transmit:** remote monitor (live audio, off by default); GPS position reply
  (`QX CMD 003`/`004`); call-alert ack; analog auto-ID respond (off by default).
- **Can disable the radio:** DMR kill / stun only — off by default, DMR only.
- **Cannot:** be stunned, killed or monitored over analog; be reprogrammed over the air (no receive
  path writes settings or calibration to NAND).

The asymmetry is deliberate: the radio *encodes* the full Stun/Kill/Monitor/Call command set to
control other radios, but on receive it acts only on DMR control commands (all off by default), while
its analog decoder does paging/alert/caller-ID and nothing that changes radio state.
