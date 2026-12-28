# dmrmodem

Raw DMR bursts between baseband and host. The radio does no IP: `tools/dmrmodem.py` builds headers, preamble
CSBKs, padding and CRC-32, reassembles and paces. The DMR ID in every header identifies the station.

- **Burst = `[type][len][payload]`** as in SCT3258 field 0x43 (`docs/sct3258/INTERFACE.md` §4): 1/2 LC 9 B, 3/4/6
  10 B, 5/9 12 B, 7/8/10 12/18/24 B. The chip does FEC, CRC-CCITT, CRC-9 and slot timing, so corrupt or raw bursts
  can't be sent; PI (0) and 11-14 are rejected by the chip. Voice (AMBE) isn't handled.
- **Host access = USB debug channel** (peek/poke/call on the mod's RAM slice), so it coexists with `tnc`. Layout =
  `struct dm` in `dmrmodem.c`, mirrored by the offsets at the top of the host tool's radio section; raise `VERSION`
  on both sides when it changes.
- **One 256-byte ring for both directions** (half duplex): variable-length records, free-running byte offsets. The
  host sets `tx_hold` before it fills in a call, and nothing received is recorded until it clears it. Read `tx_rd` and
  `armed`/`active` in one peek: a call that starts between two looks like one that is over.
- **Lease:** all hooks are stock unless the host keeps `lease` up to 10 s ahead of `OSTime` (survives a dead host,
  garbage RAM and warm reboots).
- **RX** `dm_rx_store`: both slots, idle included but without its constant content (a burst per 30 ms). The ring
  holds ~0.5 s of rate 3/4, longer for the rest; after an overrun the host skips to the newest record.
  `hide`=1 keeps types 6/7/8/10 from the stock parser, so no text popup, L2 ack or automatic text receipt; the
  host then has to ack confirmed data itself (not implemented). CSBK/LC always reach stock (sync, calls).
- **TX** `dm_key` (must stay the first function: the host calls the mod's code start) queues a stock type-4 data
  call, so stock does PTT, repeater wake-up and slot sync. `dm_tx_start` replaces the stock packet build,
  `dm_tx_next` answers each `20 43` with the next record. Empty ring = end of call: the chip drains, reports
  idle, stock unkeys. An empty ring without `eot` counts as an underrun. Packets longer than the ring are
  streamed while transmitting (one burst per 60 ms).
- **Burst count:** `total` must be the exact number of bursts of the call. It goes to `dmr_tx_bursts`; the TX slot
  interrupt (EXTI0) counts slots and drops the carrier there. A stale count (1 after a wake-up) cuts the call short.
- **False sync:** noise sets `dmr_bs_synced` while the repeater sleeps; stock then skips the wake-up and the carrier
  goes out without repeater timing. The host clears the flag before every `dm_key`, which forces the wake-up burst.
- **Receive limit 31 blocks per packet:** the SCT3258 masks the header's block count with 0x1F
  (`dmr_rx_data_decode`, chip 4748), takes a wrong block for the last one, fails its CRC-32 and reports nothing
  more (37 blocks: 4 arrive). Longest IP packet: 492 bytes confirmed 3/4, 368 unconfirmed 1/2, 554 unconfirmed 3/4.
  Sending isn't affected (49 blocks tested).
- `dm_sent` turns the end-of-call event 0x59/0x5B (popup, channel reload) into 0x5A (state clear only).
- Dual watch must be off: the RF hops to the other side otherwise.
- **3 s cleanup timer:** stock arms `sct_data_cleanup_tmr` when a data TX starts and on received data headers; when it
  runs out the receiver is reset, even mid-packet, so replies arriving about 3 s after key-up were lost. The host
  zeroes it on every poll (0.2 s) and sets it to 1 on exit, which runs the stock cleanup.
- **Text messages** (`sms`, `smsrx`): UDP 4007, byte-identical to the stock builder `dmr_data_ip_build`. A receipt must
  repeat the text's IP identification, or a stock radio ignores it. Stock asks for one (flags 0xE0) only in confirmed
  packets; the tool sends unconfirmed ones with 0xE0, which not every radio answers. Both commands run with `hide`=0:
  the stock code keeps filing texts and sending receipts. With `tun` running texts go to Linux as IP and the radio
  doesn't answer them. `--hide` (either command) sets `hide`=1: no popup, inbox entry or stock receipt; `smsrx --hide
  --id ID --tx` sends the receipts from the host. The DMR-level ack of confirmed packets is then missing, so a handheld
  may resend its text. Only while the tool runs (`lease`). "Short data" texts (no IP) aren't handled.
  Stock receipts carry the radio's own packet counter as IP identification and go to 12.0.0.0: match them by serial.
  Stock also answers any other confirmed IP packet (a ping) with such a receipt, serial garbage.
- **Channel pinned:** the host notes TX frequency, colour code and slot at start and doesn't key on any other.
- **Link timing (repeater, handheld):** `--turnaround 0.3 --skip-wake 0.7` with a peer that does the same gives ~2.6 s
  for an 84-byte ping back to back, ~2.9 s from idle. Without a wake-up the first burst leaves 0.05 s after the
  request instead of ~0.5 s; only skip it when a valid repeater burst was decoded moments ago. Never skip it on
  the first call after the host attaches: the radio keys, but nothing reaches the network (4 of 4 lost, cause unknown);
  the tool wakes the repeater unless its last call was under 30 s ago. Keep `--quiet` well above the peer's silence
  wait (about 1 s of path delay), or both key up together.
- **Uplink margin:** keep 4 preambles (with 1, the blocks arrive with bit errors) and rate 1/2; 3/4 needs a strong
  signal at the repeater (marginal: about a quarter of the packets fail their CRC-32).
