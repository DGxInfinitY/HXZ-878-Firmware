#!/usr/bin/env python3
"""Update the SCT3258 baseband firmware over the USB cable (what the vendor's SCT_PORT.exe does, plus a
backup and a read-back check). How it works: docs/sct3258/README.md, "Updating the chip's firmware".

  sct_flash.py probe                 is the radio in baseband update mode? Reads only
  sct_flash.py backup [OUT.bin]      read the chip's whole flash (default out/sct_flash_<time>.bin)
  sct_flash.py verify [IMG.hex]      compare the chip with an image
  sct_flash.py flash [IMG.hex] --yes backup, erase + write, verify. Only known images (tools/hcfg.py SCT_FW)
  sct_flash.py selftest [IMG.hex]    the whole sequence against a simulated chip, no radio
IMG.hex defaults to the version BridgeCom ships (scripts/get_firmware.py --download sct).

Update mode: radio off, hold # and the orange key (top), switch on: "WARNING This is Boot Mode for Sct!!!".
Never transmits. The updater itself is not in the images and is never erased, so after a failed or
interrupted update re-enter update mode and flash again. Battery charged; don't unplug while it writes."""
import argparse
import fcntl
import hashlib
import sys
import time
from pathlib import Path

import hcfg

HEAD = b'\x84\xa9\x61'
FLASH_SIZE = 0x80000
UPDATER = (0x39000, 0x40000)            # the program update mode runs from; no image may touch it
# region start -> erase type, SCT_PORT's table for the SCT3258
ERASE = {0x00100: 1, 0x18000: 5, 0x40000: 6, 0x2c000: 10, 0x68000: 15, 0x51000: 12}
READ_N = 128
READ_LO = 0x100                         # the updater refuses (17 06) reads below this; backups hold FF there


def load_hex(path):
    """-> [(chip address, bytes)] in file order. Bank record: length 0, type 4, bank in the address field."""
    out, bank, end = [], 0, False
    for line in open(path):
        if not line.startswith(':'):
            continue
        d = bytes.fromhex(line.strip()[1:])
        if sum(d) & 255 or len(d) != d[0] + 5:
            raise SystemExit('damaged hex file: %s' % line[:20])
        a = d[1] << 8 | d[2]
        if d[3] == 4 and not d[0]: bank = a
        elif d[3] == 1: end = True; break
        elif d[3] == 0: out.append((bank << 16 | a, d[4:4 + d[0]]))
        else: raise SystemExit('unexpected hex record type %d' % d[3])
    if not end:
        raise SystemExit('hex file is cut short')
    return out


def regions(recs):
    """Contiguous runs -> [(start, [(addr, bytes)])]; refuses anything the erase table doesn't describe."""
    out, nxt = [], None
    for a, d in recs:
        if a in ERASE: out.append((a, []))
        elif a != nxt: raise SystemExit('data at %05x is not in a known region' % a)
        if a < UPDATER[1] and a + len(d) > UPDATER[0]: raise SystemExit('image would overwrite the updater')
        if a + len(d) > FLASH_SIZE or len(d) > 254 or len(d) & 1: raise SystemExit('bad record at %05x' % a)
        out[-1][1].append((a, d))
        nxt = a + len(d)
    if not out or sorted(s for s, _ in out) != sorted({s for s, _ in out}): raise SystemExit('bad region list')
    return out


def packet(typ, body, parity):
    if parity:
        body += b'\x2f'
        n = len(body) + 1
        p = n >> 8 ^ n & 255 ^ typ
        for b in body: p ^= b
        body += bytes([p])
    d = HEAD + len(body).to_bytes(2, 'big') + bytes([typ]) + body
    return d + b'\0' * (len(d) & 1)


class Link:
    def __init__(self, port, verbose=False):
        self.s, self.parity, self.v, self.buf = port, False, verbose, b''

    def recv(self, timeout):
        """Next packet -> (type, body) without parity, or None"""
        end = time.time() + timeout
        while True:
            i = self.buf.find(HEAD)
            if i >= 0 and len(self.buf) >= i + 6:
                n = int.from_bytes(self.buf[i + 3:i + 5], 'big')
                if n > 600:                                     # not a header
                    self.buf = self.buf[i + 3:]
                    continue
                if len(self.buf) >= i + 6 + n:
                    p = self.buf[i:i + 6 + n]
                    self.buf = self.buf[i + 6 + n:]
                    if self.v: print('   rx', p[:40].hex(' '))
                    typ, body = p[5], p[6:]
                    if self.parity:
                        x = 0
                        for b in p[3:]: x ^= b
                        if n < 3 or body[-2] != 0x2f or x: return typ, b''    # damaged
                        body = body[:-2]
                    return typ, body
            if time.time() > end: return None
            self.buf += self.s.read(max(1, self.s.in_waiting))

    def ask(self, typ, body, timeout, match=None):
        """Send one packet, return the reply body for its field, b'' for an error or damaged reply, None if silent."""
        self.s.reset_input_buffer(); self.buf = b''
        pkt = packet(typ, body, self.parity)
        if self.v: print('   tx', pkt[:40].hex(' '))
        self.s.write(pkt)
        end = time.time() + timeout
        while (left := end - time.time()) > 0:
            r = self.recv(left)
            if r is None: return None
            if r[1][:1] == body[:1]: return r[1][1:]
            if r[1][:1] == b'\x17' or not r[1]: return b''
        return None

    def set_parity(self, on):
        self.ask(0, bytes([0x16, on]), .5)
        self.parity = bool(on)

    def read(self, addr, n):
        for _ in range(4):
            r = self.ask(0x23, b'\x94' + addr.to_bytes(3, 'big') + bytes([n]), 1)
            if r is not None and len(r) == n: return r
        raise IOError('no valid reply reading chip flash at %05x (last: %s)' % (addr, r if r is None else r.hex()))

    def ctrl(self, arg, timeout):
        r = self.ask(0, bytes([0x93, arg]), timeout)
        if r != b'\0': raise IOError('flash control %02x: %s' % (arg, 'no reply' if r is None else 'refused ' + r.hex()))

    def write(self, addr, data):
        for _ in range(3):              # rewriting the same bytes is harmless
            r = self.ask(3, b'\x94' + addr.to_bytes(3, 'big') + bytes([len(data)]) + data, 2)
            if r == b'\0': return
        raise IOError('write at %05x: %s' % (addr, 'no reply' if r is None else 'refused ' + r.hex()))


def progress(what, i, n, t0):
    if sys.stdout.isatty() or i == n:
        print('\r%s %3d%%  %.0f s' % (what, 100 * i // n, time.time() - t0), end='\n' if i == n else '', flush=True)


def probe(l):
    """The updater answers a flash read; the normal firmware doesn't speak this protocol on USB at all."""
    try:
        l.ctrl(1, 5)                    # open a flash session with erase type 0 = none; SCT_PORT does it before reads too
        up = l.read(UPDATER[0], READ_N)
        app = l.read(0x100, READ_N)
    except IOError as e:
        raise SystemExit('not in baseband update mode (%s).\nRadio off, hold # and the orange key, switch on.' % e)
    if up == b'\xff' * READ_N or up == b'\0' * READ_N:
        raise SystemExit('the updater area reads empty: stopping, an update could not be recovered')
    print('update mode OK. updater %s..., app %s...' % (up[:8].hex(), app[:8].hex()))


def read_all(l):
    t0, b = time.time(), bytearray(b'\xff' * READ_LO)
    while len(b) < FLASH_SIZE:
        b += l.read(len(b), READ_N)
        if not len(b) & 0x3fff: progress('read', len(b), FLASH_SIZE, t0)
    return bytes(b)


def backup(l, out):
    out = Path(out) if out else hcfg.OUT / time.strftime('sct_flash_%Y%m%d_%H%M%S.bin')
    if out.exists(): raise SystemExit('%s exists' % out)
    b = read_all(l)
    if len(set(b)) < 16: raise SystemExit('chip flash reads as constant data: not a usable backup')
    out.parent.mkdir(exist_ok=True)
    out.write_bytes(b)
    print('backup: %s  sha256 %s' % (out, hashlib.sha256(b).hexdigest()[:16]))
    return b


def verify(l, regs):
    total, done, bad, t0 = sum(len(d) for _, r in regs for _, d in r), 0, [], time.time()
    for _, recs in regs:
        for a, d in recs:
            for i in range(0, len(d), READ_N):
                w = d[i:i + READ_N]
                if l.read(a + i, len(w)) != w: bad.append(a + i)
            done += len(d)
            progress('verify', done, total, t0)
    print('verify: %s' % ('chip matches the image' if not bad else '%d blocks differ, first %05x' % (len(bad), bad[0])))
    return not bad


def updater_intact(l, saved):
    lo, hi = UPDATER
    ok = b''.join(l.read(a, READ_N) for a in range(lo, hi, READ_N)) == saved[lo:hi]
    print('updater: %s' % ('unchanged' if ok else 'DIFFERS from the backup: leave the radio ON and in update mode'))
    return ok


def flash(l, regs):
    total, done, t0 = sum(len(d) for _, r in regs for _, d in r), 0, time.time()
    l.set_parity(1)
    try:
        for start, recs in regs:
            print('erase + write region %05x (%d bytes)' % (start, sum(len(d) for _, d in recs)))
            l.ctrl(1 | ERASE[start] << 1, 20)
            for a, d in recs:
                l.write(a, d)
                done += len(d)
                progress('write', done, total, t0)
    finally:
        l.set_parity(0)


class FakeChip:
    """Serial-port stand-in: enough of the updater to run every command, with NOR write semantics."""
    SIZE = {1: (0x100, 0x18000), 5: (0x18000, 0x29000), 6: (0x40000, 0x45000), 10: (0x2c000, 0x32000),
            15: (0x68000, 0x7e000), 12: (0x51000, 0x52000)}

    def __init__(self):
        self.m, self.out, self.par, self.open, self.n = bytearray(b'\x5a\xa5' + bytes(range(254))) * (FLASH_SIZE // 256), b'', False, False, 0

    in_waiting = property(lambda s: len(s.out))
    def reset_input_buffer(self): self.out = b''

    def read(self, n):
        r, self.out = self.out[:n], self.out[n:]
        return r

    def write(self, p):
        assert not len(p) & 1 and p[:3] == HEAD
        n = p[3] << 8 | p[4]
        typ, b = p[5], p[6:6 + n]
        if self.par:
            x = 0
            for c in p[3:6 + n]: x ^= c
            assert b[-2] == 0x2f and x == 0
            b = b[:-2]
        self.n += 1
        was = self.par
        if b[0] == 0x16: self.par, r = bool(b[1]), b'\x16\0'
        elif self.n % 97 == 0: r = b'\x17\x03'          # an occasional "resend"
        elif b[0] == 0x93:
            self.open = bool(b[1])
            if b[1] >> 1: lo, hi = self.SIZE[b[1] >> 1]; self.m[lo:hi] = b'\xff' * (hi - lo)
            r = b'\x93\0'
        else:
            a, k = int.from_bytes(b[1:4], 'big'), b[4]
            if not self.open: r = b'\x17\x06'
            elif a < READ_LO: r = b'\x17\x06'
            elif typ & 0x20: r = b'\x94' + bytes(self.m[a:a + k])
            else:
                for i in range(k): self.m[a + i] &= b[5 + i]
                r = b'\x94\0'
        self.out += packet(typ, r, was) if len(r) else b''


def selftest(path):
    c = FakeChip()
    before = bytes(c.m)
    l, regs = Link(c), regions(load_hex(path))
    probe(l)
    assert read_all(l)[READ_LO:] == before[READ_LO:]
    assert not verify(l, regs)
    c.n = 0                                             # keep the injected error off the erase packets
    flash(l, regs)
    assert verify(l, regs)
    assert updater_intact(l, before)
    assert c.m[UPDATER[0]:UPDATER[1]] == before[UPDATER[0]:UPDATER[1]]
    a = regs[0][1][5][0]
    c.m[a] ^= 1
    assert not verify(l, regs)
    print('ok')


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('cmd', choices='probe backup verify flash selftest'.split())
    p.add_argument('file', nargs='?')
    p.add_argument('--yes', action='store_true', help='really write the chip')
    p.add_argument('--backup', metavar='BIN', help='flash: use this earlier backup of this chip instead of a new one')
    p.add_argument('-v', action='store_true', help='print packets')
    o = p.parse_args()
    regs = None
    if o.cmd in ('verify', 'flash', 'selftest'):
        img = Path(o.file) if o.file else hcfg.sct_fw_path()
        if not img.exists(): raise SystemExit('missing %s: run scripts/get_firmware.py --download sct' % img)
        h = hashlib.sha256(img.read_bytes()).hexdigest()
        ver = next((v for v, m in hcfg.SCT_FW.items() if m['sha256'] == h), None)
        if ver is None: raise SystemExit('%s is not a known D878UV baseband image (tools/hcfg.py SCT_FW)' % img)
        regs = regions(load_hex(img))
        print('image: V2.01.%s, %s' % (ver, img))
    if o.cmd == 'selftest': return selftest(img)
    if o.cmd == 'flash' and not o.yes: raise SystemExit('this rewrites the baseband chip: add --yes')
    import serial
    hcfg.OUT.mkdir(exist_ok=True)
    lock = open(hcfg.OUT / '.radio.lock', 'w')          # same lock as tools/radio.py
    try: fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError: raise SystemExit('radio port busy (out/.radio.lock held)')
    l = Link(serial.Serial(hcfg.PORT, 115200, timeout=.05, write_timeout=5), o.v)
    probe(l)
    if o.cmd == 'backup': backup(l, o.file)
    elif o.cmd == 'verify':
        ok = verify(l, regs)
        l.ctrl(0, 5)
        sys.exit(not ok)
    elif o.cmd == 'flash':
        if o.backup:
            saved = Path(o.backup).read_bytes()
            if len(saved) != FLASH_SIZE or not updater_intact(l, saved): raise SystemExit('not a backup of this chip')
        else: saved = backup(l, None)
        try:
            flash(l, regs)
            ok = verify(l, regs) & updater_intact(l, saved)
            l.ctrl(0, 5)
        except (IOError, serial.SerialException) as e:
            ok = False
            print('\nFAILED: %s' % e)
        if not ok: raise SystemExit('NOT updated correctly. Radio off, back into update mode, run this again.')
        print('done: switch the radio off and on, then check the version with tools/sctprobe.py or sct_peek.py')


if __name__ == '__main__':
    main()
