#!/usr/bin/env python3
"""Passive DMR sniffer for HackRF captures: repeater downlink + uplink in one recording.

  dmrsniff.py capture OUT.iq SECONDS --center HZ [--lna 24] [--vga 20]
        record 8-bit IQ at 9.6 MS/s (RX only, amp off) with hackrf_transfer
  dmrsniff.py decode IN.iq --center HZ --freq HZ [--freq HZ ...]
        per channel: every DMR burst found -> time, sync type, timeslot (downlink CACH),
        colour code, data type, LC header/terminator talkgroup + source, carrier offset, level

Put --center halfway between a repeater's output and input: one 9.6 MS/s capture then holds both
(for a 5 MHz split) and the DC spike lands between them. Keep the HackRF >=10 m from a
radio transmitting at full power (or use Low power / no antenna): +10 dBm at the input damages it.

Decoding is hard-decision without FEC: fine at decent SNR, which is the point (we are checking what
the radio sends and whether the repeater answers, not range).
"""
import sys, os, argparse, subprocess
import numpy as np

FS = 9_600_000
DEC = 200                       # -> 48 kHz, 10 samples per 4800 Bd symbol
FS2 = FS // DEC
SPS = 10

SYNCS = {  # 48-bit sync words; the voice word's complement is the data word, so one template each
    "BS": 0x755FD7DF75F7,       # base station sourced (repeater downlink)
    "MS": 0x7F7D5DD57DFD,       # mobile sourced (uplink)
    "DM1": 0x5D577F7757FF,      # direct mode TS1
    "DM2": 0x7DFFD5F55D5F,      # direct mode TS2
}
DIBIT2SYM = {0b01: 3, 0b00: 1, 0b10: -1, 0b11: -3}
SYM2DIBIT = {3: 0b01, 1: 0b00, -1: 0b10, -3: 0b11}
DT = {0: "PI hdr", 1: "VLC hdr", 2: "TLC term", 3: "CSBK", 4: "MBC hdr", 5: "MBC cont", 6: "data hdr",
      7: "rate1/2", 8: "rate3/4", 9: "idle", 10: "rate1"}


def word_syms(w):
    return np.array([DIBIT2SYM[(w >> (46 - 2 * i)) & 3] for i in range(24)], float)


def lowpass(taps, cutoff, fs):
    h = np.sinc(2 * cutoff / fs * (np.arange(taps) - (taps - 1) / 2)) * np.hamming(taps)
    return (h / h.sum()).astype(np.float32)


class Decimator:
    """FIR low-pass, then every `step`-th sample; keeps its state between chunks."""
    def __init__(self, h, step):
        self.h, self.step = h, step
        self.tail = np.zeros(len(h) - 1, np.complex64)

    def __call__(self, x):                      # len(x) must be a multiple of step, except in the last chunk
        n = len(self.h)
        x = np.concatenate([self.tail, x]).astype(np.complex64)
        self.tail = x[len(x) - n + 1:]
        return np.lib.stride_tricks.sliding_window_view(x, n)[::self.step] @ self.h


def channelize(path, freq, center):
    """int8 IQ file -> complex baseband at 48 kHz around freq (chunked)."""
    n = os.path.getsize(path) // 2
    chunk = FS // 10
    d1 = Decimator(lowpass(161, 100e3, FS), 20)          # -> 480 kHz
    d2 = Decimator(lowpass(161, 7.0e3, FS / 20), 10)     # -> 48 kHz
    w = -2j * np.pi * (freq - center) / FS
    out = []
    with open(path, "rb") as f:
        for start in range(0, n, chunk):
            raw = np.frombuffer(f.read(2 * chunk), np.int8).astype(np.float32)
            x = (raw[0::2] + 1j * raw[1::2]) / 128.0
            out.append(d2(d1(x * np.exp(w * (start + np.arange(len(x)))))))
    return np.concatenate(out)


def bits_from_syms(s):
    b = []
    for v in s:
        d = SYM2DIBIT[v]
        b += [d >> 1, d & 1]
    return b


def bptc_196_96(bits196):
    deint = [bits196[(a * 181) % 196] for a in range(196)]
    idx = list(range(4, 12))
    for r in range(1, 9):
        idx += list(range(1 + 15 * r, 12 + 15 * r))
    return [deint[i] for i in idx]


def to_int(bits):
    v = 0
    for x in bits:
        v = (v << 1) | x
    return v


def decode(iq, freq, center, thresh=0.9, snr=10.0):
    x = channelize(iq, freq, center)
    lvl = 10 * np.log10(np.convolve(np.abs(x) ** 2, np.ones(240) / 240, "same") + 1e-12)
    fm = np.angle(x[1:] * np.conj(x[:-1])) * FS2 / (2 * np.pi)
    fm = np.convolve(fm, np.ones(3) / 3, "same")
    N = len(fm) - 24 * SPS
    taps = np.stack([fm[k * SPS:k * SPS + N] for k in range(24)])  # 24 x N
    tm = taps - taps.mean(0)
    tn = np.sqrt((tm ** 2).sum(0)) + 1e-9
    events = []
    for name, w in SYNCS.items():
        t = word_syms(w); tt = t - t.mean(); tt /= np.sqrt((tt ** 2).sum())
        c = (tt[:, None] * tm).sum(0) / tn
        for sign, kind in ((1, "voice"), (-1, "data")):
            cs = sign * c
            i = 0
            while True:
                hits = np.nonzero(cs[i:] > thresh)[0]
                if not len(hits):
                    break
                j = i + hits[0]
                j = j + int(np.argmax(cs[j:j + SPS]))
                events.append((j, name, kind, float(cs[j])))
                i = j + 100 * SPS
    events.sort()
    floor = float(np.percentile(lvl, 10))
    events = [e for e in events if lvl[e[0]] > floor + snr]  # noise makes random 0.8+ correlations
    res = []
    for j, name, kind, q in events:
        tpl = sign_t = word_syms(SYNCS[name]) * (1 if kind == "voice" else -1)
        seg = fm[j:j + 24 * SPS:SPS]
        A = np.vstack([tpl, np.ones(24)]).T
        (a, b), *_ = np.linalg.lstsq(A, seg, rcond=None)  # seg = a*sym + b: a = Hz per symbol unit (~648)
        start = j - 54 * SPS
        if start - 12 * SPS < 0 or start + 132 * SPS >= len(fm):
            continue
        def syms(s0, n):
            v = (fm[s0:s0 + n * SPS:SPS] - b) / a
            return [min((3, 1, -1, -3), key=lambda q_: abs(q_ - u)) for u in v]
        burst = bits_from_syms(syms(start, 132))
        ev = dict(t=j / FS2, chan=freq, sync=name, kind=kind, q=q, off=b, dev=a, lvl=float(lvl[j]))
        if name == "BS":
            cach = bits_from_syms(syms(start - 12 * SPS, 12))
            ev["ts"] = 1 + cach[4]  # TACT bits at 0,4,8,12,14,18,22: AT, TC, LCSS..; TC = timeslot
        elif name.startswith("DM"):
            ev["ts"] = int(name[2])
        if kind == "data":
            st = burst[98:108] + burst[156:166]
            ev["cc"] = to_int(st[0:4]); ev["dt"] = to_int(st[4:8])
            if ev["dt"] in (1, 2, 3):  # LC header / terminator / CSBK: all BPTC(196,96)
                lc = bptc_196_96(burst[0:98] + burst[166:264])
                lcb = [to_int(lc[8 * k:8 * k + 8]) for k in range(12)]
                ev["flco"] = lcb[0] & 0x3F; ev["fid"] = lcb[1]
                ev["dst"] = (lcb[3] << 16) | (lcb[4] << 8) | lcb[5]
                ev["src"] = (lcb[6] << 16) | (lcb[7] << 8) | lcb[8]
        else:  # voice A: embedded CC lives in the following B..F bursts (every 60 ms on this slot)
            ccs = []
            for k in range(1, 6):
                s0 = start + k * 6 * 480  # 60 ms at 48 kHz
                if s0 + 132 * SPS >= len(fm):
                    break
                bb = bits_from_syms(syms(s0, 132))
                ccs.append(to_int(bb[108:112]))
            if ccs:
                ev["cc"] = max(set(ccs), key=ccs.count); ev["ccs"] = ccs
        res.append(ev)
    return res


def fmt(ev):
    s = "%8.3f  %.4f  %-3s %-5s" % (ev["t"], ev["chan"] / 1e6, ev["sync"], ev["kind"])
    s += " TS%s" % ev["ts"] if "ts" in ev else "    "
    s += "  CC%-2s" % ev.get("cc", "?")
    if "dt" in ev:
        s += " %-8s" % DT.get(ev["dt"], "dt%d" % ev["dt"])
    else:
        s += " %-8s" % ("emb " + "".join("%x" % c for c in ev.get("ccs", [])))
    if ev.get("dt") == 3:
        s += " op%#04x %d <- %d fid%d" % (ev["flco"], ev["dst"], ev["src"], ev["fid"])
    elif "dst" in ev:
        s += " %s %d <- %d fid%d" % ("grp" if ev["flco"] == 0 else "flco%d" % ev["flco"], ev["dst"], ev["src"], ev["fid"])
    s += "   off %+5.0f Hz  dev %3.0f  q %.2f  %5.1f dB" % (ev["off"], ev["dev"], ev["q"], ev["lvl"])
    return s


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["capture", "decode"])
    ap.add_argument("path")
    ap.add_argument("seconds", nargs="?", type=float, default=20)
    ap.add_argument("--center", type=int, required=True, help="Hz")
    ap.add_argument("--freq", type=int, action="append", help="channel to decode, Hz (repeatable)")
    ap.add_argument("--lna", type=int, default=24)
    ap.add_argument("--vga", type=int, default=20)
    ap.add_argument("--thresh", type=float, default=0.9)
    ap.add_argument("--snr", type=float, default=10.0, help="dB above the channel noise floor (10th pct level)")
    a = ap.parse_args()
    if a.cmd == "capture":
        n = int(a.seconds * FS)
        sys.exit(subprocess.call(["hackrf_transfer", "-r", a.path, "-f", str(a.center), "-s", str(FS),
                                  "-n", str(n), "-a", "0", "-l", str(a.lna), "-g", str(a.vga)]))
    if not a.freq:
        ap.error("decode needs at least one --freq")
    evs = []
    for f in a.freq:
        evs += decode(a.path, f, a.center, a.thresh, a.snr)
    for ev in sorted(evs, key=lambda e: e["t"]):
        print(fmt(ev))
    if not evs:
        print("no DMR bursts found")


if __name__ == "__main__":
    main()
