#!/usr/bin/env python3
"""nandmap.py [END] : read the NAND block marks and the bad-block table from a running radio (debug
firmware, read-only, ~10 s). Use it to check docs/nand.md on another radio, model or firmware version.
END defaults to 0x8000000. Marks: V = valid (PC write), S = stale, A = active; `used` = first 16 bytes not blank.
The one RAM buffer it borrows (dead AppTaskStart stack) is restored."""
import struct
import sys

import radio

BUF, READ, BBT = 0x20001F80, 0x0807B0B6, 0x200058B0
BLOCK = 0x20000
MARKS = {"22334455": "V", "aaaa5555": "S", "5555aaaa": "A", "ffffffff": "-"}


def main():
    end = int(sys.argv[1], 0) if len(sys.argv) > 1 else 0x8000000
    r = radio.Radio()
    saved = r.peek(BUF, 32)

    def rd(addr, n):
        r.call(READ, addr, BUF, n)
        return r.peek(BUF, n)

    try:
        n = r.peek(BBT + 0x1F6, 1)[0]
        bad = struct.unpack("<%dH" % n, r.peek(BBT, 2 * n)) if n else ()
        new = struct.unpack("<%dH" % n, r.peek(BBT + 0xFA, 2 * n)) if n else ()
        print("bad blocks:", ", ".join("%07x -> %07x" % (b * BLOCK, s * BLOCK) for b, s in zip(bad, new)) or "none")
        rows = []
        for a in range(0, end, BLOCK):
            m = rd(a + BLOCK - 12, 12).hex()
            used = rd(a, 16) != b"\xff" * 16
            rows.append((a, "".join(MARKS.get(m[i:i + 8], "?") for i in (0, 8, 16)) + (" used" if used else "")))
    finally:
        r.poke(BUF, saved)
    # one line per pair, runs of equal pairs merged
    pairs = [(rows[i][0], rows[i][1], rows[i + 1][1]) for i in range(0, len(rows) - 1, 2)]
    start = pairs[0]
    for p in pairs[1:] + [(end, None, None)]:
        if p[1:] != start[1:]:
            print("%07x-%07x  A: %-9s B: %s" % (start[0], p[0] - 1, start[1], start[2]))
            start = p


if __name__ == "__main__":
    main()
