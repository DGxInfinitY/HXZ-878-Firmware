#!/usr/bin/env python3
"""dmrmodem.py : use the radio as a raw DMR modem (needs the dmrmodem mod; patches/mods/dmrmodem/OVERVIEW.md).

  dmrmodem.py monitor [--all] [--secs N]         print received bursts and reassembled packets (--all: idle too)
  dmrmodem.py smsrx [--secs N]                   print received text messages; the radio files and answers them as usual
  dmrmodem.py smsrx --hide [--id ID --tx]        same, but no popup and nothing in the radio's inbox; with --id --tx the
                                                 tool TRANSMITS the receipts, else nobody does
  dmrmodem.py sms DST TEXT --id ID --tx          TRANSMITS a text message, waits for the receipt (--group: DST is a talkgroup)
  dmrmodem.py udp DST PORT TEXT --id ID --tx     TRANSMITS one UDP packet to DMR ID DST
  dmrmodem.py ping DST --id ID --tx              TRANSMITS one ICMP echo request, waits for the answer
  dmrmodem.py tun DEV --peer ID --id ID --tx     network adapter on an existing TUN device (TRANSMITS)
  dmrmodem.py selftest                           host code only, no radio
CMD --help lists the options.

The radio stays on its current channel and slot; it must be a digital channel, dual watch off.
IP addresses: DMR ID as 12.a.b.c (ID = a.b.c). TUN set-up, once per boot:
  sudo ip tuntap add dev dmr0 mode tun user $USER
  sudo ip addr add 12.A.B.C peer 12.D.E.F dev dmr0; sudo ip link set dmr0 mtu 492 up   (492: longest the radio can receive as confirmed rate 3/4)
No default route through it: that would put the whole machine's traffic on the air. ping -I dmr0 -c 1 -W 15 HOST
Amateur radio: nothing encrypted (no ssh, no https) over this link.
"""
import argparse
import collections
import fcntl
import os
import select
import signal
import struct
import sys
import time

RATE = {"1/2": (7, 12), "3/4": (8, 18), "1": (10, 24)}
TYPES = {0: "PI", 1: "LC hdr", 2: "term", 3: "CSBK", 4: "MBC hdr", 5: "MBC", 6: "data hdr", 7: "1/2", 8: "3/4", 9: "idle",
         10: "rate 1", 15: "type 15"}
be24 = lambda n: int(n).to_bytes(3, "big")


# ---- packets <-> bursts ------------------------------------------------------------------------------
def crc32(b):
    """DMR data CRC-32 over data + padding (byte pairs swapped), as sent (little-endian)."""
    b = b + b"\0" * (len(b) & 1)
    c = 0
    for i in range(0, len(b), 2):
        for x in (b[i + 1], b[i]):
            c ^= x << 24
            for _ in range(8):
                c = ((c << 1) ^ 0x04C11DB7 if c & 0x80000000 else c << 1) & 0xFFFFFFFF
    return c.to_bytes(4, "little")


def bursts(pkt, dst, src, rate="1/2", group=False, preambles=4, sap=4):
    """One unconfirmed data packet -> [(type, payload)]."""
    t, n = RATE[rate]
    blocks = (len(pkt) + 4 + n - 1) // n
    if blocks > 127:
        raise ValueError("packet too long: %d blocks" % blocks)
    pad = blocks * n - 4 - len(pkt)
    body = pkt + bytes(pad)
    body += crc32(body)
    ids = be24(dst) + be24(src)
    out = [(3, bytes([0xBD, 0, 0x80 | (0x40 if group else 0), preambles - 1 - i + 1 + blocks]) + ids) for i in range(preambles)]
    out.append((6, bytes([(0x80 if group else 0) | (pad & 0x10) | 2, sap << 4 | (pad & 15)]) + ids + bytes([0x80 | blocks, 0])))
    return out + [(t, body[i * n:i * n + n]) for i in range(blocks)]


class Reassembler:
    """Bursts of one slot -> (header dict, payload). Unconfirmed and confirmed data."""

    def __init__(self):
        self.h = None

    def feed(self, typ, bad, data):
        if typ == 6:
            self.h = None
            if bad or len(data) < 10 or data[0] & 15 not in (2, 3):
                return None
            self.h = dict(conf=data[0] & 15 == 3, group=data[0] >> 7, sap=data[1] >> 4, pad=(data[0] & 0x10) | (data[1] & 15),
                          dst=int.from_bytes(data[2:5], "big"), src=int.from_bytes(data[5:8], "big"), blocks=data[8] & 127)
            self.got, self.n = {}, 0
            return None
        if typ not in (7, 8, 10) or not self.h or not self.h["blocks"]:
            return None
        h = self.h
        k = data[0] >> 1 if h["conf"] else self.n
        self.n += 1
        if not bad:
            self.got[k] = data[2:] if h["conf"] else data
        if self.n < h["blocks"]:
            return None
        self.h = None
        if len(self.got) != h["blocks"] or set(self.got) != set(range(h["blocks"])):
            return h, None
        b = b"".join(self.got[i] for i in range(h["blocks"]))
        end = len(b) - 4 - h["pad"]
        return h, (b[:end] if end > 0 and crc32(b[:-4]) == b[-4:] else None)


# ---- IP ----------------------------------------------------------------------------------------------
def csum(b):
    b += b"\0" * (len(b) & 1)
    t = sum(struct.unpack(">%dH" % (len(b) // 2), b))
    while t >> 16:
        t = (t & 0xFFFF) + (t >> 16)
    return ~t & 0xFFFF


ip_of = lambda dmr, group=False: (b"\xe1" if group else b"\x0c") + be24(dmr)
dotted = lambda b: ".".join(map(str, b))


def ipv4(src, dst, proto, body, ident=0, group=False):
    h = struct.pack(">BBHHHBBH4s4s", 0x45, 0, 20 + len(body), ident, 0, 64, proto, 0, ip_of(src), ip_of(dst, group))
    return h[:10] + struct.pack(">H", csum(h)) + h[12:] + body


def udp(src, dst, port, data, ident=0, group=False):
    u = struct.pack(">HHHH", port, port, 8 + len(data), 0) + data
    c = csum(ip_of(src) + ip_of(dst, group) + struct.pack(">BBH", 0, 17, len(u)) + u) or 0xFFFF
    return ipv4(src, dst, 17, u[:6] + struct.pack(">H", c) + u[8:], ident, group)


def echo(src, dst, ident, seq, data):
    b = struct.pack(">BBHHH", 8, 0, 0, ident, seq) + data
    return ipv4(src, dst, 1, b[:2] + struct.pack(">H", csum(b)) + b[4:], ident)


# ---- text messages -----------------------------------------------------------------------------------
# As the stock firmware builds them (dmr_data_ip_build): UDP 4007, [length, 2 B][flags][address length = 0][0x80 | serial]
# [encoding 4][CR LF + text, UTF-16LE]. Flags 0xE0 = receipt wanted, 0xA0 = not. Receipt: 00 03 BF 00 [serial], and its IP
# identification must repeat the text's, or the stock radio ignores it. "Short data" texts (no IP) aren't handled.
SMS_PORT, SMS_PORT2 = 4007, 5016                           # 5016: the radio's other IP format, CR LF + text in UTF-16BE
SMS_MAX = 146                                              # UTF-16 units: the stock receive buffer has 330 bytes
Sms = collections.namedtuple("Sms", "text serial ident want", defaults=(False,))   # text None = receipt; want = asks for one


def sms(src, dst, text, serial, ident, group=False):
    b = bytes([0xA0 if group else 0xE0, 0, 0x80 | serial & 31, 4]) + ("\r\n" + text).encode("utf-16-le")
    if len(b) > 8 + 2 * SMS_MAX:
        raise ValueError("text too long: %d characters, at most %d" % (len(b) // 2 - 4, SMS_MAX))
    return udp(src, dst, SMS_PORT, struct.pack(">H", len(b)) + b, ident, group)


def sms_receipt(src, dst, t):
    return udp(src, dst, SMS_PORT, bytes([0, 3, 0xBF, 0, t.serial]), t.ident)


def parse_sms(p):
    """Sms from an IP packet, else None."""
    if len(p) < 28 or p[0] >> 4 != 4 or p[9] != 17:
        return None
    o = (p[0] & 15) * 4
    port, d, ident = p[o + 2:o + 4], p[o + 8:], struct.unpack(">H", p[4:6])[0]
    if port == struct.pack(">H", SMS_PORT2) and d[:4] == b"\0\r\0\n":
        return Sms(d[4:].decode("utf-16-be", "replace"), None, ident)
    if port != struct.pack(">H", SMS_PORT) or len(d) < 5:
        return None
    d = d[2:2 + struct.unpack(">H", d[:2])[0]]
    if len(d) < 3 or len(d) < 3 + d[1]:
        return None
    kind, want, d = d[0] & 31, d[0] & 0x40 != 0, d[2 + d[1]:]    # d: serial on
    if kind == 31:
        return Sms(None, d[0] & 31, ident)
    if kind:
        return None
    t = d[2 if d[0] & 0x80 else 1:].decode("utf-16-le", "replace")
    return Sms(t[2:] if t[:2] == "\r\n" else t, d[0] & 31, ident, want)


def describe(p):
    if len(p) < 20 or p[0] >> 4 != 4:
        return p.hex(" ")
    o = (p[0] & 15) * 4
    s = "%s > %s " % (dotted(p[12:16]), dotted(p[16:20]))
    t = parse_sms(p)
    if t:
        return s + ("text #%s %r" % (t.serial, t.text) if t.text is not None else "text receipt #%d" % t.serial)
    if p[9] == 17 and len(p) >= o + 8:
        return s + "UDP %d>%d %r" % (*struct.unpack(">HH", p[o:o + 4]), p[o + 8:])
    if p[9] == 1 and len(p) >= o + 8:
        return s + "ICMP type %d id %#x seq %d %r" % (p[o], *struct.unpack(">HH", p[o + 4:o + 8]), p[o + 8:])
    if p[9] == 6 and len(p) >= o + 20:
        fl = p[o + 13]
        return s + "TCP %d>%d %s %d bytes %r" % (*struct.unpack(">HH", p[o:o + 4]), "".join(c for i, c in enumerate("FSRPAU") if fl >> i & 1),
                                                len(p), p[o + (p[o + 12] >> 4) * 4:])
    return s + "proto %d, %d bytes" % (p[9], len(p))


# ---- the radio ---------------------------------------------------------------------------------------
# struct dm in patches/mods/dmrmodem/dmrmodem.c: header, then one ring for both directions (byte offsets run free)
VERSION, MAGIC = 3, 0x314D4D44
LEASE, RX_WR, TX_RD, TX_WR, ARMED, ACTIVE, EOT, HIDE, TOTAL, TX_HOLD, UNDERRUNS, RINGO = 4, 8, 12, 16, 20, 21, 22, 24, 25, 26, 28, 32
RING, REC_MAX = 256, 27                                    # longest record: [cc][prop][len][24 bytes]

DATA_CLEANUP_TMR = 0x20001144                              # sct_data_cleanup_tmr
SKIP_WAKE_MAX = 13                                         # bursts; longer calls without a wake-up were cut after ~15 (cause unknown)
SKIP_WAKE_IDLE = 30                                        # s since our last call; longer: with wake-up (15 s is known to work)


class Refused(Exception):
    """The radio can't key right now; nothing was sent."""


class Modem:
    def __init__(self, hide=True, skip_wake=0.0):
        from radio import Radio, sym
        self.r, self.y = Radio(timeout=5), sym
        self.hold = hide                                   # keep the 3 s receiver reset away; stock text handling wants it
        self.skip_wake = skip_wake                         # no wake-up burst if the repeater was heard less than this ago
        self.usb_errors = self.seen = self.lost = 0        # seen: our place in the ring; lost: times it overran
        self.back = []                                     # received, not yet returned by poll()
        self.good_t = self.hold_t = self.t_lease = 0.0     # last valid burst; last timer hold; last lease
        self.t_first = self.t_last = 0.0                   # first and last burst of the latest call; 0 = none went out
        self.sent_t = 0.0                                  # end of our last complete call
        for n in ("peek", "poke"):                         # safe to repeat; call() isn't and stays as it is
            setattr(self.r, n, self.retrying(getattr(self.r, n)))
        m = self.r.mods().get("dmrmodem")
        if not m:
            raise SystemExit("the running image has no dmrmodem mod")
        if m["version"] != VERSION:
            raise SystemExit("the radio's dmrmodem mod is version %d, this tool needs %d: flash a new build" % (m["version"], VERSION))
        self.a, self.key_fn, self.v = m["ram"], m["code"], {}
        self.r.poke(self.a, bytes(RINGO))                  # magic off while the state is cleared
        self.r.poke(self.a + HIDE, bytes([hide]))
        self.r.poke(self.a, struct.pack("<I", MAGIC))
        self.lease()
        self.chan = self.channel()

    def retrying(self, f):
        def g(*a, **k):
            for i in range(5):
                try:
                    self.r.s.timeout = 0.5
                    return f(*a, **k)
                except IOError as e:                       # seen: zeros instead of a reply, once in ~8 minutes
                    if i == 4:
                        raise
                    self.usb_errors += 1
                    print("USB: %s, retrying" % str(e)[:60], file=sys.stderr, flush=True)
                    time.sleep(0.02 * 4 ** i)
                finally:
                    self.r.s.timeout = 5                   # call() can take that long
        return g

    def adr(self, n):
        if n not in self.v:
            self.v[n] = self.y(n)
        return self.v[n]

    def u8(self, n): return self.r.peek(self.adr(n), 1)[0]
    def u32(self, a): return struct.unpack("<I", self.r.peek(a, 4))[0]

    def channel(self):
        """(TX frequency in 10 Hz, colour code, slot) the radio is set to."""
        return self.u32(self.adr("tx_freq_a")), self.u8("dmr_cc_rx"), self.u8("dmr_slot")

    def lease(self):
        if time.time() - self.t_lease > 1:                 # the mod is stock again 5 s after the last one
            self.r.poke(self.a + LEASE, struct.pack("<I", self.u32(self.adr("OSTime")) + 1000))
            self.t_lease = time.time()

    def close(self):
        try:
            if self.hold:
                self.r.poke(DATA_CLEANUP_TMR, b"\1\0")     # let stock do its cleanup now
            self.r.poke(self.a + LEASE, bytes(4))
        finally:
            self.r.close()

    def poll(self):
        """New bursts since the last call: [(slot, type, crc_bad, colour code, payload)]"""
        self.lease()
        # Stock arms a 3 s countdown when a data TX starts or a data header arrives (10 ms ticks); at 1 it
        # resets the receiver, also in the middle of a packet.
        if self.hold and time.time() - self.hold_t > 0.2:
            self.r.poke(DATA_CLEANUP_TMR, bytes(2))
            self.hold_t = time.time()
        self._drain()
        out, self.back = self.back, []
        return out

    def _drain(self):
        """Take the records received since the last call out of the ring."""
        n = self.u32(self.a + RX_WR)
        if n - self.seen > RING - 2 * REC_MAX:             # overrun, or close: it moves on while we read
            self.lost += 1
            self.seen = n
        b, self.seen = self._get(self.seen, n - self.seen), n
        while b:
            cc, prop, ln = b[:3]
            self.back.append(((prop >> 7) + 1, prop & 15 if not prop & 0x20 else -1, bool(prop & 0x40), cc, b[3:3 + ln]))
            b = b[3 + ln:]

    def _get(self, off, n):
        o = off % RING
        k = min(n, RING - o)
        return (self.r.peek(self.a + RINGO + o, k) if k else b"") + (self.r.peek(self.a + RINGO, n - k) if n > k else b"")

    def _put(self, off, b):
        o = off % RING
        self.r.poke(self.a + RINGO + o, b[:RING - o])
        if len(b) > RING - o:
            self.r.poke(self.a + RINGO, b[RING - o:])

    def ready(self, own):
        """Why we must not key right now, or None."""
        if self.r.peek(self.adr("radio_settings") + 0x2D, 1)[0]: return "dual watch is on"
        if self.u8("scan_mode"): return "scanning"
        if self.channel() != self.chan: return "the radio's channel was changed"
        if self.r.peek(self.adr("dmr_own_id_be24"), 3) != be24(own): return "the radio's own DMR ID isn't %d" % own
        if self.u8("rf_tx_active"): return "transmitting"
        return None

    def send(self, frames, dst, group=False, tries=3, timeout=12):
        """Key up and send [(type, payload)]. True = every burst went to the baseband."""
        rec = [bytes([t, len(d)]) + d for t, d in frames]
        self.t_first = self.t_last = 0.0
        self.r.poke(self.a + TX_HOLD, b"\1")               # the ring is ours from here on
        try:
            self._drain()
            for i in range(tries):
                if i:
                    time.sleep(0.5)
                ok = self._call(rec, dst, group, timeout + 0.06 * len(rec))
                if ok is not None:
                    return ok
            return False
        finally:
            self.r.poke(self.a + TX_HOLD, b"\0")

    def _call(self, rec, dst, group, timeout):
        """One call. None = it never started."""
        size = sum(map(len, rec))
        under = self.u32(self.a + UNDERRUNS) & 0xFFFF
        left, wr = self._key(rec, dst, group)
        started = self._feed(left, wr, size, timeout)
        t = time.time()
        while self.u8("rf_tx_active") and time.time() - t < 2:
            time.sleep(0.02)
        rd = self.u32(self.a + TX_RD)
        self.r.poke(self.a + ARMED, bytes(3))              # armed, active, eot
        if self.u8("rf_tx_active"):
            self.r.call(self.adr("dmr_state_clear"))
            raise IOError("still transmitting after the last burst: stopped")
        if started:
            ok = rd == size and self.u32(self.a + UNDERRUNS) & 0xFFFF == under
            self.sent_t = time.time() if ok else 0.0
            return ok
        self.r.call(self.adr("dmr_state_clear"))           # as stock does when the repeater doesn't answer

    def _fill(self, rec, wr, rd):
        """Move records from the list to the ring while they fit. Returns the new write offset."""
        b = b""
        while rec and wr + len(b) + len(rec[0]) - rd <= RING:
            b += rec.pop(0)
        if b:
            self._put(wr, b)
            if not rec:
                self.r.poke(self.a + EOT, b"\1")
            self.r.poke(self.a + TX_WR, struct.pack("<I", wr + len(b)))
        return wr + len(b)

    def _key(self, rec, dst, group):
        """Fill the ring and queue the call. Returns (records left, write offset)."""
        self.r.poke(self.a + ARMED, bytes(4))              # armed, active, eot, mine
        self.r.poke(self.a + TX_RD, bytes(8))              # and TX_WR
        self.r.poke(self.a + TOTAL, bytes([len(rec)]))
        left = list(rec)
        wr = self._fill(left, 0, 0)
        self.lease()
        # Noise can leave "synced" set while the repeater sleeps; stock then skips the wake-up and the baseband
        # drops the call after ~100 ms. Cleared, stock always sends the wake-up burst first. Only a short call
        # right after a valid repeater burst goes without: then the sync is real. Not the first call of a session
        # though: without a wake-up it starts 0.14 s late and never reaches the repeater's network (seen 4 of 4).
        now = time.time()
        if len(rec) > SKIP_WAKE_MAX or now - self.good_t > self.skip_wake or now - self.sent_t > SKIP_WAKE_IDLE:
            self.r.poke(self.adr("dmr_bs_synced"), b"\0")
        self.r.poke(self.adr("dmr_tx_pending_type"), b"\0")
        rc = self.r.call(self.key_fn | 1, int.from_bytes(bytes.fromhex("%08d" % dst), "little"), int(group))[0]
        if rc:
            raise Refused({1: "no lease", 2: "busy", 3: "not a digital channel", 4: "empty"}.get(rc, "dm_key: %d" % rc))
        return left, wr

    def _feed(self, left, wr, size, timeout):
        """Keep the ring filled until the call ends. False = it never started."""
        t0, started = time.time(), False
        while time.time() - t0 < timeout:
            self.lease()
            # one read: a call that starts between two would look like one that is over
            rd, _, armed, active = struct.unpack("<IIBB", self.r.peek(self.a + TX_RD, 10))
            if rd and not self.t_first:
                self.t_first = time.time()
            if rd and (rd < size or not self.t_last):
                self.t_last = time.time()
            started |= bool(active) or rd > 0
            if started and left:
                wr = self._fill(left, wr, rd)
            if started and not active:
                break
            if armed and not started and time.time() - t0 > 2.5 and not self.u8("rf_tx_active"):
                break                                      # wake-up burst sent, repeater didn't answer
            time.sleep(0.01)
        return started


class Link:
    """Packets over a Modem: reassembly per slot, listen before talk."""
    ANSWER = 0.9                                           # s; how long the chance to answer a packet lasts

    def __init__(self, modem, own, rate, quiet, preambles=4, turnaround=0):
        self.m, self.own, self.rate, self.quiet, self.preambles, self.turnaround = modem, own, rate, quiet, preambles, turnaround
        self.asm = {1: Reassembler(), 2: Reassembler()}
        self.cc = modem.chan[1]
        self.busy_t = 0.0                                  # last burst with content, or end of our own call
        self.done_t = 0.0                                  # a packet for us just ended, whole; 0 = anything else since
        self.rx_first = 0.0                                # first burst of the current downlink
        self.part = collections.Counter()                  # data burst types since the last packet
        self.air = []                                      # (time, seconds) of our transmissions

    def poll(self, show=None):
        out = []
        for slot, t, bad, cc, d in self.m.poll():
            if show:
                show(slot, t, bad, cc, d)
            if not bad and cc == self.cc:                  # noise decodes as random types and colour codes
                now = self.m.good_t = time.time()
                if t != 9:
                    if now - self.busy_t > 0.7:
                        self.rx_first = now
                    self.busy_t = now
                    if t in (3, 6, 7, 8, 10):
                        self.part[t] += 1
                    if t != 2:                             # the packet's own terminators may follow it
                        self.done_t = 0.0
            p = self.asm[slot].feed(t, bad, d)
            if p:
                out.append(p)
                self.part.clear()
                if p[1] and p[0]["dst"] == self.own and not p[0]["group"]:
                    self.done_t = time.time()
        return out

    def partial(self):
        """Text about data bursts that ended without a packet, once; else None."""
        if self.part and time.time() - self.busy_t > 1:
            n, self.part = self.part, collections.Counter()
            return "%d preambles, %d headers, %d data blocks" % (n[3], n[6], n[7] + n[8] + n[10])

    def clear(self):
        """Silence for `quiet` s, or `turnaround` s after a whole packet for us: its header said where it
        ends. That chance passes: the peer may be sending its next packet by then."""
        now = time.time()
        return now - self.busy_t > self.quiet or \
            self.turnaround > 0 and self.turnaround < now - self.done_t < self.turnaround + self.ANSWER

    def may_send(self):
        return self.clear() and self.m.ready(self.own) is None

    def airtime(self):
        now = time.time()
        self.air = [x for x in self.air if now - x[0] < 3600]
        return sum(x[1] for x in self.air)

    def send(self, pkt, dst, group=False):
        f = bursts(pkt, dst, self.own, self.rate, group, self.preambles)
        ok = self.m.send(f, dst, group)
        self.busy_t, self.done_t = time.time(), 0.0
        self.air.append((self.busy_t, 0.06 * len(f) + 0.3))
        return ok


# ---- network adapter ---------------------------------------------------------------------------------
def routable(p, peer):
    """Unicast IPv4 for the peer itself or a public host."""
    a, b = p[16], p[17]
    if a == 12:
        return p[16:20] == ip_of(peer)
    return 0 < a < 224 and a not in (10, 127) and (a, b) not in ((192, 168), (169, 254)) and not (a == 172 and 16 <= b < 32) \
        and not (a == 100 and 64 <= b < 128)


Seg = collections.namedtuple("Seg", "flow seq end ack rst")    # ack None = none; seq == end: carries nothing but the ACK
reverse = lambda f: f[4:8] + f[:4] + f[10:12] + f[8:10]
reached = lambda a, b: (a - b) & 0xFFFFFFFF < 1 << 31          # sequence number a is at or past b


def tcp_seg(p):
    """Seg of an unfragmented IPv4 TCP packet, else None."""
    h = (p[0] & 15) * 4
    if p[9] != 6 or len(p) < h + 20 or struct.unpack(">H", p[6:8])[0] & 0x3FFF:
        return None
    seq, ack, off, fl = struct.unpack(">IIBB", p[h + 4:h + 14])
    n = struct.unpack(">H", p[2:4])[0] - h - (off >> 4) * 4 + bool(fl & 2) + (fl & 1)
    return Seg(p[12:20] + p[h:h + 4], seq, (seq + n) & 0xFFFFFFFF, ack if fl & 16 else None, bool(fl & 4))


class TcpFilter:
    """Linux resends too early (1 s) or far too late (backoff): keep its copies off the air, resend ourselves."""
    HOLD = 4.0                                             # a copy from Linux isn't sent this soon after the last one
    RESEND, TRIES = 5.0, 3                                 # not acknowledged after RESEND s: again, TRIES times in all

    def __init__(self):
        self.rx_t = -1e9                                   # last packet from the peer: its ACKs may still be queued there
        self.sent = {}                                     # (flow, seq, end) -> (time, packet, times sent)

    def forget(self, q, flow, upto=None):
        """The flow's segments up to `upto` (None = all) need no more sending."""
        done = lambda g: g and g.flow == flow and g.seq != g.end and (upto is None or reached(upto, g.end))
        self.sent = {k: e for k, e in self.sent.items() if not done(tcp_seg(e[1]))}
        q[:] = [o for o in q if not done(tcp_seg(o))]

    def add(self, q, p, now):
        """Our packet p from Linux. True = handled here (a needless copy, or it replaced a queued one); False = queue it."""
        g = tcp_seg(p)
        if not g:
            return False
        # Any newer segment of the flow carries the acknowledgement too: queued bare ACKs are obsolete.
        q[:] = [o for o in q if not ((s := tcp_seg(o)) and s.flow == g.flow and s.seq == s.end)]
        if g.rst:
            self.forget(q, g.flow)
        if g.seq == g.end:
            return False
        for i, o in enumerate(q):
            if (tcp_seg(o) or ())[:3] == g[:3]:
                q[i] = p
                return True
        return g[:3] in self.sent and now - self.sent[g[:3]][0] < self.HOLD

    def on_sent(self, p, now):
        """p was sent, or at least tried."""
        g = tcp_seg(p)
        self.sent = {k: e for k, e in self.sent.items() if now - e[0] < 60}
        if g and g.seq != g.end:
            self.sent[g[:3]] = now, p, self.sent.get(g[:3], (0, 0, 0))[2] + 1

    def due(self, now):
        """A sent segment that needs resending, or None."""
        return next((p for t, p, n in self.sent.values() if n < self.TRIES and now - max(t, self.rx_t) > self.RESEND), None)

    def on_rx(self, q, p, now):
        """A packet from the peer: drop whatever it acknowledges."""
        self.rx_t = now
        g = tcp_seg(p)
        if g and g.rst:
            self.forget(q, reverse(g.flow))
        elif g and g.ack is not None:
            self.forget(q, reverse(g.flow), g.ack)


def stamp(t=None):
    t = t or time.time()
    return time.strftime("%T", time.localtime(t)) + ".%02d" % (t % 1 * 100)


def log(*a):
    print(stamp(), *a, flush=True)


class Adapter:
    """IP packets between a TUN device and one peer, which forwards whatever isn't for itself."""
    QUEUE = 4

    def __init__(self, link, dev, peer, cap):
        self.link, self.peer, self.cap = link, peer, cap
        self.tun = os.open("/dev/net/tun", os.O_RDWR | os.O_NONBLOCK)
        fcntl.ioctl(self.tun, 0x400454CA, struct.pack("16sH22x", dev.encode(), 0x1001))   # TUNSETIFF, IFF_TUN | IFF_NO_PI
        self.q, self.tcp = [], TcpFilter()
        self.held = None                                   # why nothing is sent, as last logged
        self.fails, self.next_t = 0, 0.0                   # failed calls in a row; no call before next_t

    def run(self):
        while True:
            self.from_radio()
            self.from_linux()
            self.to_radio()
            time.sleep(0.03)

    def from_radio(self):
        for h, p in self.link.poll():
            log("rx (first burst %s) %s %s" % (stamp(self.link.rx_first), h["src"], describe(p)[:600] if p else "BAD (lost block or CRC)"))
            if p:
                self.fails, self.next_t = 0, 0.0           # the repeater is there
            if p and len(p) >= 20 and p[0] >> 4 == 4 and not h["group"] and h["dst"] == self.link.own and p[16:20] == ip_of(self.link.own):
                self.tcp.on_rx(self.q, p, time.time())
                try:
                    os.write(self.tun, p)
                except OSError as e:                       # malformed packet, or the interface is down
                    log("not delivered: %s" % e)
        x = self.link.partial()
        if x:
            log("rx INCOMPLETE (first burst %s): %s" % (stamp(self.link.rx_first), x))

    def from_linux(self):
        while select.select([self.tun], [], [], 0)[0]:
            p = os.read(self.tun, 2048)
            if len(p) < 20 or p[0] >> 4 != 4 or p[12:16] != ip_of(self.link.own) or not routable(p, self.peer):
                continue
            if self.tcp.add(self.q, p, time.time()):
                log("tx copy held back", describe(p)[:120])
            elif len(self.q) < self.QUEUE:
                self.q.append(p)
            else:
                log("queue full, dropped", describe(p)[:80])

    def hold(self, why):
        if why != self.held:
            log("holding: %s" % why if why else "sending again")
        self.held = why

    def to_radio(self):
        now = time.time()
        if not self.q:
            p = self.tcp.due(now)
            if not p:
                return
            self.q.append(p)
        if now < self.next_t or not self.link.clear():
            return
        why = self.link.m.ready(self.link.own) or (self.link.airtime() > self.cap and "airtime limit (%d s per hour) reached" % self.cap) or None
        self.hold(why)
        if why:
            self.next_t = now + 1
            return
        p = self.q[0]
        try:
            ok = self.link.send(p, self.peer)
        except Refused as e:                               # stays queued
            self.hold(str(e))
            self.next_t = time.time() + 1
            return
        del self.q[0]
        self.tcp.on_sent(p, time.time())                   # also after a failure: it counts as a try
        self.fails = 0 if ok else self.fails + 1
        self.next_t = 0.0 if ok else time.time() + min(60, 5 * 2 ** (self.fails - 1))
        m = self.link.m
        log("tx %s: %s; asked %s, %s" % (describe(p)[:300], "sent" if ok else "FAILED", stamp(now),
            "first burst +%.2f, last +%.2f" % (m.t_first - now, m.t_last - now) if m.t_first else "no answer from the repeater"))


def selftest():
    def seg(a, b, sp, dp, seq, ack, fl, n=0):
        return struct.pack(">BBHHHBBH4s4sHHIIBBHHH", 0x45, 0, 40 + n, 1, 0, 64, 6, 0, a, b, sp, dp, seq, ack, 0x50, fl, 999, 0, 0) + bytes(n)
    A, B, f, q = b"\1\2\3\4", b"\5\6\7\x08", TcpFilter(), []
    syn, dat = seg(A, B, 9, 80, 99, 0, 2), seg(A, B, 9, 80, 100, 501, 24, 50)
    assert not f.add(q, syn, 0); q.append(syn)
    assert f.add(q, syn, 1) and q == [syn]                                     # copy of a queued one
    f.on_sent(q.pop(), 2)
    assert f.add(q, syn, 3) and not q and not f.add(q, syn, 7)                # copy of a sent one; a real resend later
    assert f.due(5) is None and f.due(7.1) == syn
    f.rx_t = 4; assert f.due(7.1) is None and f.due(9.1) == syn
    q = [syn, dat, seg(A, B, 9, 80, 150, 501, 16)]
    f.on_rx(q, seg(B, A, 80, 9, 500, 100, 18), 4); assert q[0] == dat and len(q) == 2 and f.due(7.1) is None
    f.on_rx(q, seg(B, A, 80, 9, 501, 150, 16), 4); assert len(q) == 1             # the bare ACK stays
    q = [seg(A, B, 9, 80, 100, 501, 16)]; assert not f.add(q, dat, 0) and not q  # request replaces the bare ACK
    assert not f.add([], seg(A, B, 9, 80, 1, 1, 16), 0) and not f.add([], echo(1, 2, 1, 1, b"x"), 0)
    f = TcpFilter(); other = seg(A, B, 10, 80, 5, 1, 24, 9); f.on_sent(dat, 0); f.on_sent(other, 0); q = [dat, other]
    f.on_rx(q, seg(B, A, 80, 9, 501, 0, 4), 0); assert q == [other] and f.due(9) == other   # a reset ends its own flow only
    f.on_sent(other, 9); f.on_sent(other, 18); assert f.due(30) is None                      # three tries, answered or not
    selftest_adapter(syn)
    selftest_sms()
    selftest_receipts()
    import random
    rnd = random.Random(1)
    for rate, (t, n) in RATE.items():
        for size in (1, 2, 19, 46, 330, 1000, 1500):
            p = bytes(rnd.randrange(256) for _ in range(size))
            f = bursts(p, 1234567, 7654321, rate)
            assert all(len(d) == (10 if k in (3, 6) else n) for k, d in f)
            assert [d[3] for k, d in f if k == 3] == list(range(len(f) - 1, len(f) - 5, -1)), "preamble count"
            a = Reassembler()
            got = [x for x in (a.feed(k, False, d) for k, d in f) if x]
            assert len(got) == 1 and got[0][1] == p and got[0][0]["src"] == 7654321, (rate, size)
            f[-1] = (t, bytes([f[-1][1][0] ^ 1]) + f[-1][1][1:])
            assert [x for x in (a.feed(k, False, d) for k, d in f) if x][0][1] is None, "damage not noticed"
            assert [x for x in (a.feed(k, i == 6, d) for i, (k, d) in enumerate(f)) if x][0][1] is None if len(f) > 6 else True
    # confirmed: serial number in the first byte, blocks in any order
    p = udp(1234567, 7654321, 4001, b"hello"); pad = -(len(p) + 4) % 16
    b = p + bytes(pad); b += crc32(b); k = len(b) // 16
    a = Reassembler(); a.feed(6, False, bytes([0x43 | (pad & 16), 0x40 | pad & 15]) + be24(7654321) + be24(1234567) + bytes([0x80 | k, 0]))
    r = [a.feed(8, False, bytes([i << 1, 0]) + b[16 * i:16 * i + 16]) for i in reversed(range(k))]
    assert r[-1][1] == p and csum(p[:20]) == 0
    for d, ok in (("12.18.214.135", 1), ("12.0.0.0", 0), ("192.168.1.1", 0), ("8.8.8.8", 1), ("224.0.0.251", 0), ("255.255.255.255", 0)):
        assert routable(bytes(16) + bytes(map(int, d.split("."))), 1234567) == bool(ok), d
    print("selftest OK")


def selftest_sms():
    p = sms(1234567, 7654321, "Hi \u2713", 5, 0x1234)
    assert p[20:26] == struct.pack(">HHH", 4007, 4007, 26) and p[28:38] == bytes.fromhex("0010e00085040d000a00") and p[16] == 12
    assert parse_sms(p) == ("Hi \u2713", 5, 0x1234, True) and csum(p[:20]) == 0
    assert csum(p[12:20] + b"\0\x11" + p[24:26] + p[20:]) == 0
    g = sms(1234567, 91, "x", 5, 1, True); assert g[16:20] == b"\xe1\0\0\x5b" and g[30] == 0xA0
    assert parse_sms(sms_receipt(1, 2, Sms("x", 5, 7))) == (None, 5, 7, False)
    assert sms_receipt(1, 2, Sms("x", 5, 7))[28:] == bytes.fromhex("0003bf0005")
    assert parse_sms(udp(1, 2, 5016, "\r\nHi".encode("utf-16-be"), 7)) == ("Hi", None, 7, False)
    for d in (b"", b"\0\3\xbf\xff\0", b"\0\0\0\0\0", b"hello", b"\xff" * 9):
        assert parse_sms(udp(1, 2, 4007, d)) is None, d
    assert len(sms(1, 2, "x" * SMS_MAX, 0, 0)) == 330
    try: sms(1, 2, "x" * (SMS_MAX + 1), 0, 0)
    except ValueError: pass
    else: raise AssertionError("length limit")


def selftest_adapter(syn):
    """Sending rules against a fake link: refusal keeps the packet, failures back off and give up, the channel is pinned."""
    class Fake:
        own, m, res, n, why = 1, None, False, 0, None
        t_first = t_last = 0.0
        def clear(self): return True
        def airtime(self): return 0
        def ready(self, own): return self.why
        def send(self, p, dst):
            self.n += 1
            if isinstance(self.res, Exception): raise self.res
            return self.res
    global log
    real, log, said = log, lambda *a: said.append(" ".join(a)), []
    try:
        k = Fake(); k.m = k; ad = Adapter.__new__(Adapter)
        ad.link, ad.peer, ad.cap, ad.q, ad.tcp, ad.held, ad.fails, ad.next_t = k, 2, 360, [syn], TcpFilter(), None, 0, 0.0
        k.why = "scanning"; ad.to_radio(); assert k.n == 0 and ad.q and "scanning" in said[-1]
        k.why, k.res, ad.next_t = None, Refused("busy"), 0; ad.to_radio(); assert k.n == 1 and ad.q == [syn]
        k.res, waits = False, []
        for _ in range(9):
            ad.next_t = 0; ad.to_radio(); waits.append(round(ad.next_t - time.time()) if ad.next_t else 0)
            ad.tcp.sent = {a: (t - 10, p, n) for a, (t, p, n) in ad.tcp.sent.items()}
        assert k.n == 1 + TcpFilter.TRIES and waits[:3] == [5, 10, 20] and "no answer" in said[-1], (k.n, waits)
        k.res, ad.q, ad.next_t = True, [syn], 0; ad.to_radio(); assert not ad.q and ad.fails == 0 and ad.next_t == 0
    finally:
        log = real


def selftest_receipts():
    """sms_listen answers private texts for us that ask for it, only when allowed to, and survives a refusal."""
    class Fake:
        own = 2
        def __init__(self, res): self.m, self.res, self.sent, self.inbox = self, res, [], [
            [(dict(src=1, dst=d, group=g), sms(1, d, "hi", n, 100 + n, g))] for n, d, g in ((1, 2, False), (2, 91, True), (3, 3, False), (4, 2, False))]
        def poll(self): return self.inbox.pop(0) if self.inbox else []
        def may_send(self): return True
        def send(self, p, dst):
            r = self.res.pop(0) if self.res else True
            if isinstance(r, Exception): raise r
            self.sent.append((dst, parse_sms(p)))
            return r
    global log
    real, log = log, lambda *a: None
    try:
        k = Fake([Refused("busy")]); sms_listen(k, 1.0, answer=True)
        assert k.sent == [(1, (None, 1, 101, False)), (1, (None, 4, 104, False))], k.sent
        k = Fake([]); sms_listen(k, 0.3); assert not k.sent
    finally:
        log = real


HIDE_HELP = "keep received texts out of the radio: no popup, no inbox entry, no automatic receipt"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True, metavar="CMD")
    sub.add_parser("selftest", help="host code only, no radio")
    c = sub.add_parser("monitor", help="print received bursts and packets")
    c.add_argument("--secs", type=float, default=1e9)
    c.add_argument("--all", action="store_true", help="idle bursts too")
    c = sub.add_parser("smsrx", help="print received text messages")
    c.add_argument("--secs", type=float, default=1e9)
    c.add_argument("--hide", action="store_true", help=HIDE_HELP)
    c.add_argument("--id", type=int, help="own DMR ID; with --hide --tx: send receipts for private texts to it")
    c.add_argument("--tx", action="store_true", help="allow the receipts: this transmits")
    # quiet, turnaround, skip_wake: tun has the values measured with a peer that answers 0.3 s after a packet too
    for cmd, quiet, turnaround, skip in (("sms", 2.0, 0, 0), ("udp", 2.0, 0, 0), ("ping", 2.0, 0, 0), ("tun", 4.5, 0.3, 0.7)):
        c = sub.add_parser(cmd, help="TRANSMITS", formatter_class=argparse.ArgumentDefaultsHelpFormatter)
        if cmd == "tun":
            c.add_argument("dev", help="existing TUN device")
            c.add_argument("--peer", type=int, required=True, help="DMR ID every packet is sent to")
            c.add_argument("--cap", type=float, default=360, help="seconds of airtime per hour")
        else:
            c.add_argument("dst", type=int, help="DMR ID")
        if cmd == "sms":
            c.add_argument("text", help="up to %d characters" % SMS_MAX)
            c.add_argument("--group", action="store_true", help="DST is a talkgroup; no receipt")
            c.add_argument("--hide", action="store_true", help=HIDE_HELP)
        if cmd == "udp":
            c.add_argument("port", type=int)
            c.add_argument("text")
        if cmd == "ping":
            c.add_argument("--size", type=int, default=36, help="IP packet size in bytes")
        c.add_argument("--id", type=int, required=True, help="own DMR ID (must match the radio)")
        c.add_argument("--tx", action="store_true", required=True, help="required: this transmits")
        c.add_argument("--rate", choices=RATE, default="1/2", help="3/4 and 1 need a strong signal at the repeater")
        c.add_argument("--preambles", type=int, default=4, help="preamble CSBKs before each packet")
        c.add_argument("--quiet", type=float, default=quiet, metavar="S", help="seconds without traffic before keying")
        c.add_argument("--turnaround", type=float, default=turnaround, metavar="S", help="answer S seconds after a whole packet for us instead of waiting for --quiet; 0 = off")
        c.add_argument("--skip-wake", type=float, default=skip, metavar="S", help="no wake-up burst if the repeater was heard less than S seconds ago")
    a = ap.parse_args()
    if a.cmd == "selftest":
        return selftest()
    if a.cmd == "smsrx" and (a.tx or a.id is not None) and not (a.hide and a.tx and a.id is not None):
        ap.error("smsrx: receipts need --hide, --id and --tx together (without --hide the radio sends them)")
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))  # through the finally below: the radio is stock again
    m = None
    try:
        if a.cmd in ("monitor", "smsrx"):
            m = Modem(hide=a.cmd == "smsrx" and a.hide, skip_wake=0.7)
            link = Link(m, getattr(a, "id", None) or 0, "1/2", 4.5, turnaround=0.3)
            listen(link, a.secs, a.all) if a.cmd == "monitor" else sms_listen(link, a.secs, answer=a.tx)
            return
        m = Modem(hide=a.cmd != "sms" or a.hide, skip_wake=a.skip_wake)
        link = Link(m, a.id, a.rate, a.quiet, a.preambles, a.turnaround)
        if a.cmd == "tun":
            ad = Adapter(link, a.dev, a.peer, a.cap)
            print("%s up; Ctrl-C ends" % a.dev, flush=True)
            ad.run()
        elif a.cmd == "sms":
            sms_send(link, a)
        else:
            one_packet(link, a)
    except KeyboardInterrupt:
        pass
    except ValueError as e:
        raise SystemExit(str(e))
    except Refused as e:
        raise SystemExit("not keying: %s" % e)
    except OSError as e:                                   # USB (also SerialException) or the TUN device
        raise SystemExit("stopped: %s" % e)
    finally:
        if m:
            if m.lost:
                print("receive ring overran %d times" % m.lost)
            try:
                m.close()
            except OSError as e:
                print("radio not reachable (%s); the mod goes back to stock by itself within 5 s" % e, file=sys.stderr)


def listen(link, secs, idle=False, stop=lambda p: False):
    """Print what arrives for `secs` s. True = stop(packet) said so."""
    t0 = time.time()

    def show(slot, t, bad, cc, d):
        if idle or t != 9:
            log("TS%d cc%-2d %-8s%s %s" % (slot, cc, TYPES.get(t, "RC" if t < 0 else t), " BAD" if bad else "", d.hex(" ")))

    while time.time() - t0 < secs:
        for h, p in link.poll(show):
            print("   packet %d > %d: %s" % (h["src"], h["dst"], describe(p) if p else "BAD"), flush=True)
            if p and stop(p):
                return True
        time.sleep(0.03)
    return False


def wait_clear(link, wait):
    """Until we may key; `wait(s)` keeps receiving meanwhile."""
    for _ in range(10):
        wait(link.quiet)
        if link.may_send():
            return
    raise Refused(link.m.ready(link.own) or "channel busy")


def sms_listen(link, secs, stop=lambda h, t: False, answer=False):
    """Print text messages for `secs` s; answer: TRANSMIT receipts. True = stop(header, Sms) said so."""
    t0, seen, todo = time.time(), {}, []                   # todo: receipts to send, (time, dst, Sms)
    while time.time() - t0 < secs:
        for h, p in link.poll():
            t = parse_sms(p) if p else None
            if t and stop(h, t):
                return True
            if t and t.text is not None:
                k, now = (h["src"], h["dst"], t), time.time()
                again = now - seen.get(k, -1e9) < 60       # the sender repeats it until it gets a receipt
                seen[k] = now
                log("%d > %s%d: %s%s" % (h["src"], "TG " if h["group"] else "", h["dst"], t.text, "  (repeat)" if again else ""))
                if answer and t.want and not h["group"] and h["dst"] == link.own:
                    todo = [x for x in todo if x[1:] != (h["src"], t)] + [(now, h["src"], t)]
        if todo and time.time() - todo[0][0] > 30:
            log("no receipt to %d: %s" % (todo.pop(0)[1], link.m.ready(link.own) or "channel busy"))
        elif todo and link.may_send():
            _, dst, t = todo[0]
            try:
                ok = link.send(sms_receipt(link.own, dst, t), dst)
            except Refused:
                time.sleep(0.5)                            # stays in todo
                continue
            todo.pop(0)                                    # one try: the sender repeats a text it got no receipt for
            log("receipt #%d to %d: %s" % (t.serial, dst, "sent" if ok else "FAILED"))
        time.sleep(0.03)
    return False


def sms_send(link, a):
    serial, ident = int.from_bytes(os.urandom(1), "big") & 31, int.from_bytes(os.urandom(2), "big")
    pkt = sms(a.id, a.dst, a.text, serial, ident, a.group)
    wait_clear(link, lambda s: sms_listen(link, s))
    link.m.hold = True                                     # the receipt may come more than 3 s after key-up
    if not link.send(pkt, a.dst, a.group):
        raise SystemExit("FAILED: %s" % ("not every burst went out" if link.m.t_first else "no answer from the repeater"))
    print("sent", flush=True)
    if not a.group:
        ok = sms_listen(link, 15, lambda h, t: t.text is None and h["src"] == a.dst and h["dst"] == a.id and t.serial == serial)
        print("delivered" if ok else "no receipt within 15 s", flush=True)


def one_packet(link, a):
    ident = os.getpid() & 0xFFFF
    wait_clear(link, lambda s: listen(link, s))
    pkt = udp(a.id, a.dst, a.port, a.text.encode(), ident) if a.cmd == "udp" else \
        echo(a.id, a.dst, ident, 1, b"dmrmodem".ljust(a.size - 28, b"."))
    t0 = time.time()
    ok = link.send(pkt, a.dst)
    print("sent" if ok else "FAILED", "%d bytes in %.2f s" % (len(pkt), time.time() - t0), flush=True)
    if ok and a.cmd == "ping":
        ok = listen(link, 20, stop=lambda p: len(p) >= 28 and p[9] == 1 and p[20] == 0 and p[24:26] == struct.pack(">H", ident) and p[28:] == pkt[28:])
        print("reply after %.2f s" % (time.time() - t0) if ok else "no reply")
    if not ok:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
