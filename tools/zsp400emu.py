"""ZSP400 (G1) interpreter, for running routines of the SCT3258 firmware on the host: every instruction of the
"ZSP400 Digital Signal Processor Architecture" manual (docs/ref/zsp400_manual.txt, scripts/fetch_refs.sh).
No interrupts (reti works), timers, peripherals, caches or cycle counts. Reserved opcodes raise.

Tests: tools/zsp400_test.py; tools/sct_compare.py runs every instruction here and on the chip.

Easy to get wrong (the Ghidra listing and older notes name some control registers differently):
- %c0 fmode: bit 0 mre rounds MAC/mul results, 1 sre rounds shra (index arithmetic must clear it), 2 q15 doubles
  products, 4 sat, 5 rez clears the low half of a rounded result (round.e: with mre off too). %c7 guard: low byte = bits 39:32 of r1r0, high = r3r2.
- %c1 tc, %c2 imask (bit 15 = global enable). %c3 %c4 priorities, %c8 hwflag, %c9 ireq,
  %c12 vitr, %c14 amode (reverse-carry addressing), %c30 tpc.
- %c25 %c26 are loop2 loop3 (agn2 agn3). The register field of movl/movh reaches them as 1 and 2, but in mov and the bit
  instructions 1 and 2 are tc and imask. agn runs a body count + 1 times.
- %c15 smode: bit 2/3 circular buffers, 4 stores and 5 loads go to code memory (all of them, the stack too), 12 swaps
  r2-r9 with the shadow set, 15:13 power level.
- Circular buffers: r14 in [%c19, %c21) while %c15 bit 3 is set, r15 in [%c20, %c22) with bit 2. Only +1 and +2
  updates wrap, and only from inside the ring; a pair at the last word takes its second word from the start.
- MAC and mul set ge (bit 31), v, gv and c but leave z and gt alone, so bz/bgt/ble after one test an older result.
- MAC overflow (v, and saturation with it) is that of the 32-bit sum; the guard bits don't count.
- bits/bitc/biti and revb set z. Register shift counts use only the low 4 (.e: 5) bits. norm of 0 is 0; neg and abs of 8000 are 7fff.
- min/max: c = the first operand was kept (min of equals: c = 0). The manual says the other flags come from the difference; here they
  come from the result, as max; ble in synth_unvoiced_fft needs.
- call displacement counts double; br and conditional branches count single. stu-1 / stddu-2 post-decrement; a pair
  with -2 is [p-1],[p]. ldx/stx index with the register after the base (r12: r13)."""
sx = lambda v, n: v - (1 << n) if v >> (n - 1) & 1 else v
clamp = lambda v, n: max(-1 << n - 1, min((1 << n - 1) - 1, v))
FMODE, IMASK, IP0, GUARD, HWFLAG, AMODE, SMODE, PC, RPC, TPC = 0, 2, 3, 7, 8, 14, 15, 16, 17, 30
LOOP = {12: 25, 13: 26, 14: 5, 15: 6}          # agn2 agn3 agn0 agn1 -> loop counter
SHORT = {0: 0, 1: 25, 2: 26, 5: 5, 6: 6, 7: 7}  # register field of movl/movh %c
MRE, SRE, Q15, SAT, REZ = 1, 2, 4, 16, 32       # %fmode
UPD = {8: 2, 9: 1, 10: 2, 11: -2, 14: -2, 15: -1}
CIRC = {14: (3, 19, 21), 15: (2, 20, 22)}      # pointer: enable bit in %smode, first word, end (exclusive)


class Zsp:
    def __init__(self, imem, dmem, hooks=None):
        self.i, self.d, self.hooks = imem, dmem, hooks or {}
        self.r, self.c, self.shadow = [0] * 16, [0] * 32, [0] * 8
        self.z = self.n = self.gt = self.cy = self.v = self.gv = False
        self.steps = 0

    def flags(self, v, bits=16):
        """z, ge, gt from a signed or unsigned result."""
        v = sx(v & (1 << bits) - 1, bits)
        self.z, self.n, self.gt = v == 0, v < 0, v > 0

    def compare(self, a, b, bits):
        x, y = sx(a, bits), sx(b, bits)
        self.z, self.n, self.gt, self.cy = x == y, x < y, x > y, a >= b
        self.v = False                         # also on overflow, by the manual's examples

    def getc(self, k):
        if k == HWFLAG:
            return (self.c[k] & 0xf987 | self.v << 10 | self.gv << 9 | self.cy << 6 | (not self.n) << 5
                    | self.gt << 4 | self.z << 3)
        return self.c[k]

    def setc(self, k, v):
        if k == HWFLAG:
            self.v, self.gv, self.cy, self.n = bool(v & 1024), bool(v & 512), bool(v & 64), not v & 32
            self.gt, self.z = bool(v & 16), bool(v & 8)
        elif k == SMODE and (v ^ self.c[k]) >> 12 & 1:
            self.r[2:10], self.shadow = self.shadow, self.r[2:10]
        self.c[k] = v

    def g32(self, a): return self.r[a & 14] | self.r[a | 1] << 16

    def p32(self, a, v): self.r[a & 14], self.r[a | 1] = v & 0xffff, v >> 16 & 0xffff

    def alu(self, o, a, b, n):
        """16- or 32-bit ALU operation (n = width) on unsigned a, b; the opcode order of the manual's op2/op3."""
        m, fm = (1 << n) - 1, self.c[FMODE]
        x, y = sx(a, n), sx(b, n)
        ov = lambda v: not -1 << n - 1 <= v < 1 << n - 1
        if o == 1: self.compare(a, b, n); return a
        if o in (13, 14):                      # min max
            t = x < y if o == 13 else x >= y
            v = x if t else y
            self.flags(v, n); self.cy, self.v = t, False
            return v & m
        cy = vf = False
        if o == 0: v = x + y; cy = a + b > m; vf = ov(v)
        elif o in (6, 15):
            if o == 15: x, a = 0, 0
            v = x - y; cy = a >= b; vf = ov(v)
            if o == 15: v, cy = clamp(v, n), False
        elif o in (2, 3, 4, 5):
            s = b & n - 1
            if o == 3: v = a >> s
            elif o == 5: v = (x >> s) + (s > 0 and fm & SRE and x >> s - 1 & 1)
            else: v = x << s; vf = o == 4 and ov(v)
        elif o == 7: v = 0 if y == 0 else n - 1 - (y if y >= 0 else ~y).bit_length()
        elif o == 8: v = a & b
        elif o == 9: v = a | b
        elif o == 10: v = a ^ b
        elif o == 11: v = ~b
        elif o == 12: v = clamp(abs(y), n); vf = y == -1 << n - 1
        if vf and fm & SAT and o in (0, 4, 6): v = clamp(v, n)
        self.flags(v, n); self.cy, self.v = cy, vf
        return v & m

    def carry32(self, a, b, sub):              # addc.e subc.e
        x, y, c = sx(a, 32), sx(b, 32), self.cy
        v = x - y - (not c) if sub else x + y + c
        self.cy = a >= b + (not c) if sub else a + b + c > 0xffffffff
        self.v = not -1 << 31 <= v < 1 << 31
        if self.v and self.c[FMODE] & SAT: v = clamp(v, 32)
        self.flags(v, 32)
        return v & 0xffffffff

    def mult(self, o, a, b):
        """MAC unit. o = the low 3 opcode bits of 5xxx (accumulate or mul), a, b register numbers -> the product, and
        its fraction bits below bit 0 for the 32 x 32 forms."""
        r, q = self.r, self.c[FMODE] & Q15
        def p(i, j, n=16, get=lambda k: r[k], neg=False):       # q15 8000 * 8000: saturated, but not if subtracted
            v = sx(get(i), n) * sx(get(j), n) << (1 if q else 0)
            if neg: return -v
            return min(v, (1 << 31) - 1) if n == 16 else min(v, (1 << 63) - (1 << 32) + 0xffffffff) if q else v
        if o in (0, 1, 2, 3): return p(a, b, neg=o in (1, 3))
        a0, a1, b0, b1 = a & 14, a | 1, b & 14, b | 1
        if o == 4: return p(a0, b0) + p(a1, b1)
        if o == 5: return p(a1, b1) + p(a0, b0, neg=True)
        if o == 7: return p(a0, b1) + p(a1, b0)
        return p(a, b, 32, self.g32)

    def mac(self, o, a, b, accumulate, d):
        """d = accumulator (0 a, 2 b). Changes ge, v, gv, c. The chip looks for overflow in the 32-bit sum, whatever the
        guard bits hold, and saturates by that sum's sign; the 32 x 32 forms are never cleared by rez."""
        fm, sh = self.c[FMODE], 32 if o == 6 else 0
        p = self.mult(o, a, b)
        g, acc, gu = 8 if d else 0, 0, 0
        if accumulate: acc, gu = self.g32(d), sx(self.c[GUARD] >> g & 255, 8)
        r = p + ((0x8000 << (16 if sh else 0)) if fm & MRE else 0) >> sh
        s = sx(acc, 32) + r
        v = (gu << 32) + acc + r if accumulate else s
        self.cy = accumulate and o in (0, 1, 6) and acc + (p >> sh & 0xffffffff) + r - (p >> sh) > 0xffffffff
        self.v = not -1 << 31 <= s < 1 << 31
        if accumulate: self.gv = not -1 << 39 <= v < 1 << 39
        if self.v and fm & SAT: v = clamp(s, 32)
        if fm & MRE and fm & REZ and not sh: v &= ~0xffff
        self.p32(d, v)
        if accumulate: self.c[GUARD] = self.c[GUARD] & 0xff00 >> g | (v >> 32 & 255) << g
        self.n = bool(v >> 31 & 1)

    def step(self, reg, p, n, store):
        """Pointer p, held in reg, after a post-update by n."""
        q = p + n
        if reg in CIRC:
            bit, beg, end = CIRC[reg]
            beg, end = self.c[beg], self.c[end]
            if self.c[SMODE] >> bit & 1 and n > 0 and beg <= p < end <= q: q -= end - beg
        elif reg < 13 and self.c[AMODE] >> store & 1:       # reverse carry
            w = (self.c[AMODE] >> 2 & 15) or 16
            rev = lambda v: int(format(v & (1 << w) - 1, '0%db' % w)[::-1], 2)
            q = p >> w << w | rev(rev(p) + n)
        return q & 0xffff

    def memory(self, w):
        store, o, a, b = w >> 12 == 6, w >> 8 & 15, w >> 4 & 15, w & 15
        r, p = self.r, self.r[b]
        mem = self.i if self.c[SMODE] >> (4 if store else 5) & 1 else self.d       # sis lis
        pair = o in (8, 11)
        ea = p + (sx(o, 3) if o < 8 else r[b | 1] if o in (12, 13)
                  else -1 if o == 11 else 0) & 0xffff
        if pair:
            e2 = self.step(b, p, 1, 0) if o == 8 and b > 13 else ea + 1 & 0xffff
        if store:
            mem[ea] = r[a & 14] if pair else r[a]
            if pair: mem[e2] = r[a | 1]
        if o in UPD: r[b] = self.step(b, p, UPD[o], store)
        elif o == 13: r[b] = ea
        if not store:
            if pair: r[a & 14], r[a | 1] = mem[ea], mem[e2]
            else: r[a] = mem[ea]

    def call(self, pc, *args, limit=20_000_000):
        """Run the function at pc with r4.. = args until it returns; result r4."""
        r, END = self.r, 0x1ffff
        for k, a in enumerate(args): r[4 + k] = a & 0xffff
        self.c[RPC] = END
        while pc != END:
            if pc in self.hooks:
                self.hooks[pc](self); pc = self.c[RPC]; continue
            self.steps += 1
            if self.steps > limit: raise RuntimeError('step limit at %04x' % pc)
            pc = self.execute(self.i[pc], pc)
        return self.r[4]

    def execute(self, w, pc):
        """One instruction word -> the next pc."""
        r, c, nx = self.r, self.c, pc + 1
        h, o, a, b, lo = w >> 12, w >> 8 & 15, w >> 4 & 15, w & 15, w & 255
        if h == 0: return pc + sx(w & 0xfff, 12) & 0xffff
        if h == 1: c[RPC] = nx; return pc + 2 * sx(w & 0xfff, 12) & 0xffff
        if h == 2: r[o] = r[o] & 0xff00 | lo
        elif h == 3: r[o] = r[o] & 0xff | lo << 8
        elif h == 4 and o not in (10, 11):
            if o in LOOP: k = LOOP[o]; t = c[k] != 0; c[k] = c[k] - 1 & 0xffff
            else: t = (self.z, not self.n, self.gt, self.v, self.cy)[o >> 1] ^ (o & 1)
            if t: return pc + sx(lo, 8) & 0xffff
        elif h == 5: self.mac(o & 7, a, b, o & 7 not in (2, 3), o >> 2 & 2)
        elif h in (6, 7): self.memory(w)
        elif h == 8: r[a] = self.alu(o, r[a], r[b], 16)
        elif h == 9:
            v = self.alu(o, self.g32(a), r[b] if o in (2, 3, 4, 5) else self.g32(b), 32)
            if o == 7: r[a] = v
            elif o != 1: self.p32(a, v)
        elif h == 10:
            if o in (0, 1): r[a] = self.alu(o, r[a], sx(b, 4) & 0xffff, 16)
            elif o < 6: r[a] = self.alu(o, r[a], b, 16)
            elif o == 6: r[a] = sx(b, 4) & 0xffff
            elif o == 7: c[RPC] = nx; return r[a]
            else:
                v = r[a] if o < 12 else self.getc(a)
                k = o & 3
                self.z = not (v >> b & 1 if k == 3 else (v & ~(1 << b), v | 1 << b, v ^ 1 << b)[k])
                if k < 3:
                    v = (v & ~(1 << b), v | 1 << b, v ^ 1 << b)[k]
                    if o < 12: r[a] = v
                    else: self.setc(a, v)
        elif h == 11 and o < 8:
            x = self.g32(a)
            if o == 0:
                v = sx(self.g32(b), 32) + 0x8000
                self.v = v >> 31 > 0; self.cy = self.g32(b) + 0x8000 > 0xffffffff
                if self.v and c[FMODE] & SAT: v = 0x7fffffff
                if c[FMODE] & REZ: v &= ~0xffff
                self.flags(v, 32); self.p32(a, v)
            elif o < 6:
                v = self.alu(o, x, sx(b, 4) & 0xffffffff if o == 1 else b, 32)
                if o != 1: self.p32(a, v)
            else: self.p32(a, self.carry32(x, self.g32(b), o == 7))
        elif w >> 9 == 0x5c: r[b] = self.getc(w >> 4 & 31)
        elif w >> 9 == 0x5d:
            if w >> 4 & 31 == PC: return r[b]
            self.setc(w >> 4 & 31, r[b])
        elif w >> 8 == 0xbc: r[a] = r[b]
        elif w == 0xbf01: return c[RPC]
        elif w == 0xbf02:
            self.c[IMASK] = c[IMASK] & 0x7fff | (c[IMASK] & 0x4000) << 1
            self.c[IP0] = c[IP0] & 0x3fff | (c[IP0] & 0x3000) << 2
            return c[TPC]
        elif h == 12 and o == 0:
            r[a] = int(format(r[a] & (2 << b) - 1, '0%db' % (b + 1))[::-1], 2)
            self.flags(r[a]); self.cy = self.v = False
        elif h == 12 and o == 15: pass
        elif h == 13 and o & 7 in SHORT:
            k = SHORT[o & 7]
            c[k] = c[k] & 0xff | lo << 8 if o & 8 else c[k] & 0xff00 | lo
        elif h == 14 and o not in (8, 9):
            d, k = o >> 2 & 2, o & 7
            if k < 2:                                       # vit_a vit_b
                u, v = r[b & 14], r[b | 1]
                s, t = sx(r[a & 14], 16) + sx(v if k else u, 16), sx(r[a | 1], 16) + sx(u if k else v, 16)
                r[k] = min(s, t) & 0xffff
                c[12] = (c[12] << 1 | (s < t)) & 0xffff
                w = min(s, t)
                self.n, self.cy, self.v = bool(w >> 15 & 1), s < t, not -0x8000 <= w < 0x8000
            elif k < 4:                                     # padd psub
                s = -1 if k == 3 else 1
                r[d], r[d + 1] = r[a & 14] + s * r[b & 14] & 0xffff, r[a | 1] + s * r[b | 1] & 0xffff
            elif k == 4:                                    # imul: ignores fmode
                v = sx(r[a], 16) * sx(r[b], 16)
                self.p32(d, v); self.n, self.v, self.cy = v < 0, False, False
            else: self.mac(k, a, b, False, d)
        else: raise NotImplementedError('%04x at %04x' % (w, pc))
        return nx
