#!/usr/bin/env python3
"""at1846_survey.py [--pages V,V..] [--reps N] : read-only map of the AT1846S register space.

Reads every register of each page (0x7F value) N times in a row under the bus lock and reports which
change between reads, and how each page differs from pages 0 and 1. The only chip write is the 0x7F page
select, always put back to 0. Skips 0x70/0x78/0x7B (reading them wedges RX). Checks chip ID, PLL lock and
frequency readback after every page and stops at the first failure. Refuses while transmitting.
Dual watch and power save are paused (RAM only) and restored. Raw results: out/at1846_survey.json.
"""
import argparse
import json
import sys
import time

import aiscap as C
import hcfg
from radio import Radio

SKIP = {0x70, 0x78, 0x7B}
REGS = [r for r in range(0x80) if r not in SKIP]


class Survey:
    def __init__(self):
        self.r = Radio()
        self.c = C.Cap(self.r)

    def burst(self, page, regs, reps):
        """{reg: [values]} read with 0x7F=page, one bus-lock hold."""
        c = self.c
        sem = c.u32(C.BUS_SEM)
        for _ in range(200):
            if c.call("OSSemAccept", sem):
                break
            time.sleep(0.01)
        else:
            raise IOError("AT1846S bus busy")
        try:
            if page:
                c.call("at1846_write_reg", 0x7F, page)
            return {k: [c.call("at1846_read_reg", k) & 0xFFFF for _ in range(reps)] for k in regs}
        finally:
            try:
                if page:
                    c.call("at1846_write_reg", 0x7F, 0)
            finally:
                c.call("OSSemPost", sem)

    def page(self, page, reps):
        out = {}
        for i in range(0, len(REGS), 16):
            out.update(self.burst(page, REGS[i:i + 16], reps))
        return out

    def health(self):
        h = self.burst(0, (0x00, 0x0D, 0x29, 0x2A, 0x30, 0x7F), 1)
        return {k: v[0] for k, v in h.items()}

    def ok(self, h, ref):
        return (h[0] == 0x1846 and h[0x0D] & 0x8000 and h[0x7F] == ref[0x7F] and not h[0x30] & 0x40
                and (h[0x29], h[0x2A]) == (ref[0x29], ref[0x2A]))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pages", default="0,1")
    ap.add_argument("--reps", type=int, default=4)
    a = ap.parse_args()
    pages = [int(x, 0) for x in a.pages.split(",")]
    s = Survey()
    c, r = s.c, s.r
    if r.peek(C.RF_TX_ACTIVE, 1)[0]:
        sys.exit("radio is transmitting")
    saved = {o: r.peek(C.SETTINGS + o, 1) for o in (0x0B, 0x2D)}
    res = {}
    try:
        for o in saved:
            r.poke(C.SETTINGS + o, b"\0")
        c.retune()
        ref = s.health()
        print("start  " + " ".join("%02x=%04x" % kv for kv in ref.items()))
        if not s.ok(ref, ref):
            sys.exit("chip not healthy at start, nothing done")
        for p in pages:
            t = time.monotonic()
            res[p] = s.page(p, a.reps)
            h = s.health()
            good = s.ok(h, ref)
            print("\n== 0x7F=%04x  %.1f s  health %s" % (p, time.monotonic() - t, "ok" if good else "BAD %s" % h))
            for i in range(0, 0x80, 8):
                print("%02x: " % i + " ".join("%04x%s" % (res[p][k][0], "*" if len(set(res[p][k])) > 1 else " ")
                                              if k in res[p] else "---- " for k in range(i, i + 8)))
            for k, v in res[p].items():
                if len(set(v)) > 1:
                    print("  moves %02x: %s" % (k, " ".join("%04x" % x for x in v)))
            for q in (0, 1):
                if q in res and q != p:
                    d = [k for k in REGS if not set(res[p][k]) & set(res[q][k])]
                    print("  differs from page %d in %d regs: %s" % (q, len(d), " ".join("%02x" % k for k in d[:40])))
            if not good:
                print("stopping: chip health check failed")
                break
    finally:
        for o, v in saved.items():
            r.poke(C.SETTINGS + o, v)
        c.retune()
        print("\nend    " + " ".join("%02x=%04x" % kv for kv in s.health().items()))
        (hcfg.OUT / "at1846_survey.json").write_text(json.dumps(res))


if __name__ == "__main__":
    main()
