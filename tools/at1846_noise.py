#!/usr/bin/env python3
"""at1846_noise.py : what does an AT1846S receive register do? Measured with receiver noise, no signal needed.

  at1846_noise.py [--wide] [--runs N] SET [SET..]   SET = reg=value[,reg=value..] in hex; "58^80" flips bits instead,
                                                    p1.0f=3f44 is a page 1 register
  at1846_noise.py --state                           print the chip's registers as they are now

An open FM discriminator puts out noise over the whole audio band, so the spectrum of the noise at the MCU's audio input
(PC0, before squelch) shows filters, gains and bandwidth. Each SET is applied on top of the stock profile, receive is
restarted, noise is recorded at 38.4 kHz (tools/aiscap.py) and compared with the stock setting recorded just before.
Printed: change of the noise in dB per audio band, then audio DC level, RSSI and noise reading (reg 0x1B).
Tune to an empty frequency first. Receive only; pauses dual watch and power save (RAM) and restores the profile."""
import re
import signal
import sys
import time

import numpy as np

import aiscap as C
from radio import Radio

EDGES = 30, 100, 200, 300, 600, 1000, 2000, 3000, 4000, 6000, 9000, 13000, 19000
NOREAD = 0x70, 0x78, 0x7B                       # reading these stops the receiver
LIVE = 0x38,                                    # changes by itself: not compared after a restore


class Noise:
    def __init__(self, wide=False):
        self.r = Radio()
        self.c = c = C.Cap(self.r)
        if self.r.peek(C.SCREEN_ID, 1)[0] or self.r.peek(C.RF_TX_ACTIVE, 1)[0]: sys.exit("the radio isn't idle on the standby screen")
        if c.u32(C.PRIO_TBL + 4 * C.SCOPE_PRIO): sys.exit('the scope was opened since boot (its task lives in the buffer): restart the radio')
        self.wide = wide
        self.touched = []
        self.buf, n = C.buffer_for(self.r.mods())
        self.n = min(n // 2, 1400)
        self.apb2 = c.u32(C.RCC_APB2ENR)
        self.saved = {o: self.r.peek(C.SETTINGS + o, 1) for o in (0x0B, 0x2D)}

    def __enter__(self):
        for o in self.saved: self.r.poke(C.SETTINGS + o, b'\0', any_addr=True)
        self.stock()
        self.c.w32(C.RCC_APB2ENR, self.apb2 | 1 << 11)
        return self

    def __exit__(self, *a):
        self.undo()
        for reg in (C.TIM1, C.TIM1 + 0x0C, C.DMA1_CH5): self.c.w32(reg, 0)
        self.c.w32(C.RCC_APB2ENR, self.apb2)
        for o, v in self.saved.items(): self.r.poke(C.SETTINGS + o, v, any_addr=True)
        self.c.retune()

    def undo(self):
        """Put back every register apply() changed: a profile reload rewrites only some of them."""
        for page, reg, v in reversed(self.touched):
            with self.c.bus(page):
                self.c.call('at1846_write_reg', reg, v)
                now = self.c.call('at1846_read_reg', reg) & 0xffff
            if now != v and reg not in LIVE: print('WARNING: %d:%02x reads %04x after restoring %04x' % (page, reg, now, v), flush=True)
        self.touched = []

    def stock(self):
        self.undo()
        self.c.retune()
        with self.c.bus():
            if self.wide: self.c.call('at1846_profile_analog_25k')
            self.base30 = 0x7006 if self.wide else self.c.call('at1846_read_reg', 0x30) & 0xff1f | 6
            self.restart()

    def restart(self, r30=None):
        v = (self.base30 if r30 is None else r30) & ~0x60
        self.c.call('at1846_write_reg', 0x30, v); self.c.call('at1846_write_reg', 0x30, v | 0x20)

    def apply(self, regs):
        """regs: [(page, reg, value)]"""
        r30 = None
        for page, reg, v in regs:
            with self.c.bus(page):
                o = self.c.call('at1846_read_reg', reg) & 0xffff
                if callable(v): v = v(o)
                if (page, reg) == (0, 0x30): r30 = v
                else:
                    self.touched.append((page, reg, o))
                    self.c.call('at1846_write_reg', reg, v)
        with self.c.bus(): self.restart(r30)

    def record(self, runs):
        time.sleep(.12)
        psd, dc, rssi, noise = 0, [], [], []
        w = np.hanning(self.n)
        for _ in range(runs):
            s = np.array(self.c.snapshot(self.buf, self.n), float)
            v = self.c.chip('at1846_read_reg', 0x1b)
            dc.append(s.mean()); rssi.append(v >> 8); noise.append(v & 255)
            psd = psd + abs(np.fft.rfft((s - s.mean()) * w)) ** 2
        f = np.fft.rfftfreq(self.n, 1 / C.RATE)
        band = np.array([10 * np.log10(psd[(f >= a) & (f < b)].mean() + 1e-9) for a, b in zip(EDGES, EDGES[1:])])
        return band, np.mean(dc), int(np.median(rssi)), int(np.median(noise))


def parse(text):
    out = []
    for t in text.split(','):
        m = re.fullmatch(r'(p1\.)?([0-9a-f]{1,2})([=^])([0-9a-f]{1,4})', t.lower())
        if not m: sys.exit('bad setting %r' % t)
        reg, v = int(m[2], 16), int(m[4], 16)
        if not m[1] and reg in NOREAD: sys.exit('%02x cannot be read back, so not restored' % reg)
        if not m[1] and reg in (0x1f, 0x7f): sys.exit('%02x: not touched (front end switches, page select)' % reg)
        if reg == 0x30 and m[1] is None and v & 0x40: sys.exit('this tool does not transmit')
        out.append((1 if m[1] else 0, reg, v if m[3] == '=' else (lambda o, v=v: o ^ v)))
    return out


def main():
    a, runs = sys.argv[1:], 8
    wide = '--wide' in a
    if wide: a.remove('--wide')
    if '--runs' in a: i = a.index('--runs'); runs = int(a[i + 1]); del a[i:i + 2]
    if not a: sys.exit(__doc__)
    if a == ['--state']:
        c = C.Cap(Radio())
        for page, top in (0, 0x80), (1, 0x1e):
            v = {}
            for i in range(0, top, 16):
                with c.bus(page): v.update({k: c.call('at1846_read_reg', k) & 0xffff for k in range(i, min(i + 16, top)) if page or k not in NOREAD})
            for i in range(0, top, 8): print('p%d %02x: ' % (page, i) + ' '.join('%04x' % v[k] if k in v else '----' for k in range(i, min(i + 8, top))))
        return
    sets = [(t, parse(t)) for t in a]
    signal.signal(signal.SIGTERM, lambda *x: sys.exit(1))
    with Noise(wide) as n:
        base, dc, rssi, noise = n.record(runs)
        print('%-24s %s    dc rssi(stock) noise(stock)' % ('band from (Hz)', ' '.join('%5d' % e for e in EDGES[:-1])))
        print('%-24s %s  %4.0f %4d %4d' % ('stock (dB)', ' '.join('%5.0f' % b for b in base), dc, rssi, noise), flush=True)
        for t, regs in sets:
            ref = n.record(runs)
            n.apply(regs)
            got = n.record(runs)
            n.stock()
            print('%-24s %s  %4.0f %4d (%d) %4d (%d)' % (t, ' '.join('%+5.1f' % x for x in got[0] - ref[0]), got[1], got[2], ref[2], got[3], ref[3]), flush=True)


if __name__ == '__main__':
    main()
