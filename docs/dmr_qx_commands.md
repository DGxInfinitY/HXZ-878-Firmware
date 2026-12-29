# QX CMD — the D878UV's DMR remote-command system

AnyTone's radios carry a set of remote commands as **ordinary DMR text messages** (SMS over DMR
data) whose body begins with the ASCII prefix `QX CMD 0nn`. The system is undocumented by AnyTone.
It backs the GPS / distance ("Measure Period", ranging) and emergency-alarm features, where one
radio queries or commands another over the air by DMR ID.

Everything here was read from the stock D878UV V4.00 MCU firmware (decompile) and from running the
parser + dispatcher under emulation. Nothing was transmitted on a radio. Addresses are V4.00 MCU.

This is **DMR only.** The analog remote-command features (Call-all, Emergency Alarm, Remotely
Kill/Stun/Wake) are a separate subsystem carried by 5-Tone / DTMF / 2-Tone signalling (codeplug
block `0x024C0000`), not by QX text, and are not covered here. For the whole picture of what a
received signal can trigger — DMR CSBK control commands and the analog signalling decoder included —
see [remote_triggers.md](remote_triggers.md).

## Two roles

- **Responder (inbound):** a received DMR text is checked for the `QX CMD` prefix, acted on, and may
  trigger a reply.
- **Controller (outbound):** the radio sends a `QX CMD` text to a target DMR ID, from a menu, a
  PF key, or a periodic poll.

## Transport

A plain DMR SMS (data message). Outbound replies/commands are sent with `sct_op_dispatch(6, …)`
(message body) after `sct_op_dispatch(1, 0x04/0x13, …)` sets the destination ID. The body is ASCII
`QX CMD 0nn`, optionally followed by a payload (e.g. a position line, or alarm text).

## Command set

| Text | Meaning | Role | Notes |
|------|---------|------|-------|
| `QX CMD 002` | relay the received message out the PC / USB serial port | responder | only when no PC-programming session is active (`pc_session == 0`) |
| `QX CMD 003` | GPS position request | both | responder replies `QX CMD 009` + position; requires **Get GPS Positioning** on the responder (`radio_settings[0x3F]`) |
| `QX CMD 004` | distance / position request (Measure Period, ranging) | both | responder replies `QX CMD 009` + position |
| `QX CMD 008` | emergency alarm (optional text after a `\n`: the sender's position) | both | sent by digital Emergency Alarm types 2 and 3 (`alarm_sm_start_cycle`); the responder requires **Receive Alarm** (`alarm_cfg[0x15]`) |
| `QX CMD 009` | position reply (carries the position) | both | sent in answer to `003` / `004`; on the controller it is displayed |
| `QX CMD 00E/00F/010` | — | — | strings present in flash, unreferenced in V4.00 |

A received `QX CMD` is not acted on while the radio is remotely killed
(`region_info[0] != 0`). `003` and `004` additionally only match when the text is exactly the
command and nothing else (`dmr_sms_rx_len == 0x0B`: 10 characters + NUL).

**No sender authentication.** The inbound path (`dmr_rx_event_sm` → `dmr_rx_text_dispatch` →
`qx_cmd_parse`) does not check the source DMR ID: any SMS the radio accepts at the DMR layer
(addressed to its own DMR ID, or a group it monitors) is parsed and acted on, whoever sent it.
There is no password, whitelist or contact-list check — this matches the DMR remote-command model
generally (the analog Kill/Stun equivalents over 5-Tone/DTMF are likewise unauthenticated).

## The position reply

`003` and `004` are answered by the same builder, `qx_gps_reply_send` (`0805C574`). It assembles a
DMR text `QX CMD 009` followed by the position (latitude / longitude, built by `gps_fmt_latlon`; a
compact form is selected by `radio_settings[0xC3] == 3`) and sends it back to the requester. While
replying the screen shows **"Replying GPS"**; with GPS switched off it sends **"GPS No Open"**, and
with no fix **"No GPS Position"**.

## Where it lives (V4.00 MCU)

| Function | Addr | Role |
|----------|------|------|
| `qx_cmd_parse` | `0805D8F2` | received text body → command code (3/8/6/7/9, or 0 = plain SMS) |
| `dmr_rx_text_dispatch` | `0805B560` | command code → UI event; plain SMS → `0x1D` |
| `qx_gps_reply_send` | `0805C574` | builds and sends the `QX CMD 009` position reply (events `0x4F`/`0x50`) |
| `qx_distance_autopoll` | `0805BB5A` | periodic outbound `QX CMD 004` (Measure Period), from `task_p14` |
| `dmr_msg_start` | `0805D9FE` | outbound message starter; sends `QX CMD 003`/`004` for the ranging kinds |
| `gps_fmt_latlon` | `0801E372` | formats the latitude / longitude line |
| `task_p11_event_handler` | `0805C7EE` | consumes the events below |

Events raised by `dmr_rx_text_dispatch` and handled in `task_p11_event_handler`:

| Event | From | Action |
|-------|------|--------|
| `0x1D` | plain SMS | normal incoming-message handling |
| `0x4F` | `003` | send position reply (gated by Get GPS Positioning) |
| `0x50` | `004` | send position reply |
| `0x3C` | `008` | raise the emergency alarm |
| `0x51` | `009` | display the received position |
| `0x78` | `002` | copy the message to the PC / USB port |

Relevant globals: `radio_settings[0x3F]` Get GPS Positioning, `alarm_cfg[0x15]` Receive Alarm,
`pc_session`, `region_info`, `qx_cmd_text` (stored alarm text).
