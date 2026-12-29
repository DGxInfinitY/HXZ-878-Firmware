#!/usr/bin/env python3
"""codec_probe.py [PAGE..] : read the audio codec's registers through the SCT3258 (I2C_OPERATION, FID 6A).

Works with baseband V2.01.05NJ only: V2.01.07BA refuses these reads. Default pages 0 1. The only codec write is the page select (reg 0), put back to 0 at the end; the stock
firmware selects its page before every codec write, so a collision can only spoil our read, and the page
is re-checked after each one. Never transmits. -v prints raw packets.
"""
import sys

from radio import Radio
import sct_peek as S

I2C_ADDR = 0x2191          # chip data word: codec I2C write address in use


class Codec:
    def __init__(self, r, verbose=False):
        self.p = S.Peeker(r, verbose)
        self.dev = self.p.read_word(I2C_ADDR)

    def read(self, reg, n, dev=None):
        """n (<=30) bytes from reg, or None on NAK / no answer."""
        def accept(rep):
            d = S.find_reply(rep, S.TYPE_READ, 0x6A, n)
            if d is not None:
                return d
            for t in (0x03, 0x23):
                if S.find_reply(rep, t, 0x17, 1) is not None:
                    return b''
            return None
        pkt = S.build_field(S.TYPE_READ, 0x6A, bytes([dev or self.dev, reg, n]))
        return self.p._transact(pkt, accept, 0.5) or None

    def page(self, n):
        return self.p.write_field(0x6A, bytes([self.dev, 0, 1, n]))

    def dump(self, page):
        for _ in range(4):
            self.page(page)
            out = b''
            for reg in range(0, 128, 16):
                d = self.read(reg, 16)
                if d is None:
                    break
                out += d
            else:
                chk = self.read(0, 1)
                if out[0] == page and chk and chk[0] == page:
                    return out
        return None


def main():
    a = sys.argv[1:]
    v = '-v' in a
    pages = [int(x, 0) for x in a if x != '-v'] or [0, 1]
    r = Radio()
    if r.peek(S.TX_FLAG, 1) != b'\0':
        raise SystemExit('radio is transmitting')
    c = Codec(r, v)
    print('baseband uses codec address', '----' if c.dev is None else '%02x' % c.dev)
    if not c.dev:
        raise SystemExit('no codec address')
    d = c.read(0, 4)
    print('reg 0-3:', d.hex(' ') if d else 'no answer')
    if d is None:
        raise SystemExit(1)
    try:
        for pg in pages:
            d = c.dump(pg)
            print('\npage %d%s' % (pg, '' if d else ': unreadable or page changed under us'))
            for i in range(0, 128 if d else 0, 16):
                print('  %02x: %s' % (i, d[i:i + 16].hex(' ')))
    finally:
        c.page(0)
        d = c.read(0, 1)
        print('\npage left at', d.hex() if d else '?')


if __name__ == '__main__':
    main()
