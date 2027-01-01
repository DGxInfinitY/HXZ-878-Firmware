#!/usr/bin/env python3
"""Fetch satellite TLEs and build/upload the binary SAT2 database for the `sat` mod (NAND 0x02EC0000).

  sat_update.py selftest
  sat_update.py build [--lat DEG --lon DEG --alt M] [--tle FILE ...] [--custom JSON] [-o out/sat_db.bin]
  sat_update.py show [FILE]
  sat_update.py write [--lat DEG --lon DEG --alt M] [--tle FILE ...] [--custom JSON] --yes

Without --tle, fetches fresh amateur + weather TLEs from CelesTrak. Writes to SPI NAND A/B slot
0x02EC0000 (the unused V3.08N satellite slot) via the stock PC-link W path, backing up the existing
slot to out/sat/ first and verifying after reboot.
"""
import argparse
import json
import math
import struct
import sys
import time
import urllib.request
import zlib
from datetime import datetime, timezone
from pathlib import Path

from sgp4.api import Satrec, WGS72

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hcfg  # noqa: E402

SAT_NAND = 0x02EC0000
SLOT, PAGE, MARK = 0x20000, 0x800, 12
SAT_MAGIC = 0x32544153  # "SAT2"
SAT_VER = 1
SAT_MAX = 64

FLAG_INVERT  = 0x01
FLAG_WIDE25K = 0x02
FLAG_APRS    = 0x04

CELESTRAK_URLS = [
    "https://celestrak.org/NORAD/elements/gp.php?GROUP=amateur&FORMAT=tle",
    "https://celestrak.org/NORAD/elements/gp.php?GROUP=weather&FORMAT=tle",
]

# Curated active FM voice & 1200-baud APRS satellites usable directly on the AT-D878UV/UVII:
# (norad_id, name, rx_mhz, tx_mhz, aprs_mhz, rx_ctcss_hz, tx_ctcss_hz, arm_ctcss_hz, flags, pwr)
# pwr: 0=Lo, 1=Mi, 2=Hi, 3=Turbo
PRESETS = [
    (25544, "ISS (FM)",    437.8000, 145.9900, 145.8250, 0.0,  67.0,  0.0, FLAG_APRS,               2),
    (25544, "ISS (APRS)",  145.8250, 145.8250, 145.8250, 0.0,   0.0,  0.0, FLAG_APRS,               2),
    (27607, "SO-50",       436.7950, 145.8500,   0.0000, 0.0,  67.0, 74.4, 0,                       2),
    (43017, "AO-91",       145.9600, 435.2500,   0.0000, 0.0,  67.0,  0.0, 0,                       2),
    (43678, "PO-101",      145.9000, 437.5000,   0.0000, 0.0, 141.3,  0.0, 0,                       2),
    (61781, "AO-123",      435.4000, 145.8500,   0.0000, 0.0,  67.0,  0.0, 0,                       2),
    (40908, "CAS-3H",      437.2000, 144.3500,   0.0000, 0.0,   0.0,  0.0, 0,                       2),
    (59112, "SONATE-2",    145.8250, 145.8250, 145.8250, 0.0,   0.0,  0.0, FLAG_APRS,               2),
    (63217, "TEVEL2-1",    436.4000, 145.9700,   0.0000, 0.0,   0.0,  0.0, 0,                       2),
]

# Non-FM satellites (SSB/CW linear transponders & digital weather downlinks); opt-in via --all-modes
EXTRA_PRESETS = [
    (44909, "RS-44",       435.6400, 145.9650,   0.0000, 0.0,   0.0,  0.0, FLAG_INVERT,             2),
    ( 7530, "AO-7",        145.9500, 432.1500,   0.0000, 0.0,   0.0,  0.0, FLAG_INVERT,             2),
    (57166, "METEOR-M23",  137.9000,   0.0000,   0.0000, 0.0,   0.0,  0.0, FLAG_WIDE25K,            0),
    (59051, "METEOR-M24",  137.9000,   0.0000,   0.0000, 0.0,   0.0,  0.0, FLAG_WIDE25K,            0),
]

HDR_FMT = "<IHHii2hBBHII32s"
REC_FMT = "<12sIII7d3I3HBB28s"
assert struct.calcsize(HDR_FMT) == 64
assert struct.calcsize(REC_FMT) == 128


def parse_tle_text(text):
    """Parse 2-line or 3-line TLE text -> {norad_id: (tle_name, line1, line2)}."""
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    out = {}
    i = 0
    while i < len(lines):
        if lines[i].startswith("1 ") and i + 1 < len(lines) and lines[i + 1].startswith("2 "):
            name, l1, l2 = "", lines[i], lines[i + 1]
            i += 2
        elif (i + 2 < len(lines) and lines[i + 1].startswith("1 ") and lines[i + 2].startswith("2 ")):
            name, l1, l2 = lines[i], lines[i + 1], lines[i + 2]
            i += 3
        else:
            i += 1
            continue
        try:
            norad = int(l1[2:7])
            out[norad] = (name, l1, l2)
        except ValueError:
            continue
    return out


def fetch_tles(urls=CELESTRAK_URLS):
    merged = {}
    for u in urls:
        req = urllib.request.Request(u, headers={"User-Agent": "anytone878-sat/1"})
        with urllib.request.urlopen(req, timeout=20) as resp:
            merged.update(parse_tle_text(resp.read().decode("ascii", "replace")))
    return merged


def pack_sat_rec(name, l1, l2, rx_mhz=0.0, tx_mhz=0.0, aprs_mhz=0.0,
                 rx_ctcss=0.0, tx_ctcss=0.0, arm_ctcss=0.0, flags=0, pwr=2):
    sat = Satrec.twoline2rv(l1, l2, WGS72)
    ep_sec = (sat.jdsatepoch - 2440587.5) * 86400.0 + sat.jdsatepochF * 86400.0
    ep_u = int(math.floor(ep_sec))
    ep_us = int(round((ep_sec - ep_u) * 1e6))
    if ep_us >= 1_000_000:
        ep_u += 1
        ep_us -= 1_000_000
    nm = name.encode("ascii", "replace")[:11]
    return struct.pack(
        REC_FMT,
        nm, sat.satnum, ep_u, ep_us,
        sat.no_kozai, sat.ecco, sat.inclo, sat.nodeo, sat.argpo, sat.mo, sat.bstar,
        int(round(rx_mhz * 1e5)),
        int(round(tx_mhz * 1e5)),
        int(round(aprs_mhz * 1e5)),
        int(round(rx_ctcss * 10)),
        int(round(tx_ctcss * 10)),
        int(round(arm_ctcss * 10)),
        flags & 0xFF,
        pwr & 0x03,
        b"\x00" * 28,
    )


def build_db(tles, presets=PRESETS, lat=40.0150, lon=-105.2705, alt=1655,
             tz_min=0, min_el=5, rx_deadband_hz=300, updated_unix=None):
    recs = bytearray()
    names = []
    for entry in presets:
        norad, name, rx_m, tx_m, aprs_m, rxc, txc, armc, flg, pwr = entry
        if norad not in tles:
            continue
        if len(names) >= SAT_MAX:
            break
        _, l1, l2 = tles[norad]
        recs += pack_sat_rec(name, l1, l2, rx_m, tx_m, aprs_m, rxc, txc, armc, flg, pwr)
        names.append(name)
    now_u = int(time.time()) if updated_unix is None else int(updated_unix)
    hdr0 = struct.pack(
        HDR_FMT,
        SAT_MAGIC, SAT_VER, len(names),
        int(round(lat * 1e6)), int(round(lon * 1e6)),
        int(round(alt)), int(tz_min),
        int(min_el), int(round(rx_deadband_hz / 10)),
        0, now_u, 0, b"\x00" * 32,
    )
    crc = zlib.crc32(hdr0[:28] + recs) & 0xFFFFFFFF
    hdr = struct.pack(
        HDR_FMT,
        SAT_MAGIC, SAT_VER, len(names),
        int(round(lat * 1e6)), int(round(lon * 1e6)),
        int(round(alt)), int(tz_min),
        int(min_el), int(round(rx_deadband_hz / 10)),
        0, now_u, crc, b"\x00" * 32,
    )
    return bytes(hdr + recs), names


def parse_db(blob):
    if len(blob) < 64:
        raise ValueError("SAT2 blob too short")
    magic, ver, count, lat, lon, alt, tz, min_el, dead, _, upd, crc, _ = struct.unpack_from(HDR_FMT, blob, 0)
    if magic != SAT_MAGIC or ver != SAT_VER or count > SAT_MAX:
        raise ValueError("invalid SAT2 header (magic=%#x ver=%d count=%d)" % (magic, ver, count))
    need = 64 + count * 128
    if len(blob) < need:
        raise ValueError("truncated SAT2 blob (%d < %d)" % (len(blob), need))
    want = zlib.crc32(blob[:28] + blob[64:need]) & 0xFFFFFFFF
    if want != crc:
        raise ValueError("SAT2 CRC32 mismatch (got %#010x, want %#010x)" % (crc, want))
    recs = []
    for i in range(count):
        r = struct.unpack_from(REC_FMT, blob, 64 + i * 128)
        recs.append(dict(
            name=r[0].split(b"\0")[0].decode("ascii", "replace"),
            norad=r[1], epoch_unix=r[2], epoch_frac_us=r[3],
            no_kozai=r[4], ecco=r[5], inclo=r[6], nodeo=r[7], argpo=r[8], mo=r[9], bstar=r[10],
            rx_mhz=r[11] / 1e5, tx_mhz=r[12] / 1e5, aprs_mhz=r[13] / 1e5,
            rx_ctcss=r[14] / 10.0, tx_ctcss=r[15] / 10.0, arm_ctcss=r[16] / 10.0,
            flags=r[17], pwr=r[18],
        ))
    return dict(lat=lat / 1e6, lon=lon / 1e6, alt=alt, tz_min=tz, min_el=min_el,
                rx_deadband_hz=dead * 10, updated_unix=upd, crc=crc, recs=recs)


def print_db(info):
    ts = datetime.fromtimestamp(info["updated_unix"], tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    print("SAT2: %d satellites | home %.4f, %.4f (%dm) | minEl %d deg | deadband %d Hz | updated %s" % (
        len(info["recs"]), info["lat"], info["lon"], info["alt"], info["min_el"], info["rx_deadband_hz"], ts))
    for i, r in enumerate(info["recs"]):
        ep = datetime.fromtimestamp(r["epoch_unix"], tz=timezone.utc).strftime("%Y-%m-%d")
        fl = ("I" if r["flags"] & FLAG_INVERT else "-") + ("W" if r["flags"] & FLAG_WIDE25K else "N") + ("A" if r["flags"] & FLAG_APRS else "-")
        print("  %2d %-11s #%05d ep %s  RX %8.4f  TX %8.4f  CT %.1f/%.1f  arm %.1f  [%s]" % (
            i, r["name"], r["norad"], ep, r["rx_mhz"], r["tx_mhz"], r["rx_ctcss"], r["tx_ctcss"], r["arm_ctcss"], fl))


def load_presets(custom_json, all_modes=False):
    if not custom_json:
        return PRESETS + EXTRA_PRESETS if all_modes else PRESETS
    raw = json.loads(Path(custom_json).read_text())
    out = []
    for x in raw:
        fl = (FLAG_INVERT if x.get("invert") else 0) | (FLAG_WIDE25K if x.get("wide") else 0) | (FLAG_APRS if x.get("aprs_mhz") else 0)
        out.append((int(x["norad"]), str(x["name"]), float(x.get("rx_mhz", 0)), float(x.get("tx_mhz", 0)),
                    float(x.get("aprs_mhz", 0)), float(x.get("rx_ctcss", 0)), float(x.get("tx_ctcss", 0)),
                    float(x.get("arm_ctcss", 0)), fl, int(x.get("pwr", 2))))
    return out


def write_to_radio(blob):
    from radio import Radio, ACK
    r = Radio()
    try:
        r.program()
        bak = hcfg.OUT / "sat"
        bak.mkdir(parents=True, exist_ok=True)
        old = b"".join(r.read(SAT_NAND + o, min(255, PAGE - o)) for o in range(0, PAGE, 255))
        (bak / ("slot_02ec0000_head_%d.bin" % int(time.time()))).write_bytes(old)
        # Pad payload to 2 KB page boundary inside the 128 KB A/B slot (leave tail markers 0xFF)
        padded = bytearray(b"\xFF" * SLOT)
        padded[:len(blob)] = blob
        n_pages = (len(blob) + PAGE - 1) // PAGE
        for p in range(n_pages):
            pg = padded[p * PAGE:(p + 1) * PAGE]
            for o in range(0, PAGE, 16):
                addr = SAT_NAND + p * PAGE + o
                body = struct.pack(">IB", addr, 16) + pg[o:o + 16]
                pkt = b"W" + body + bytes([sum(body) & 0xFF, ACK])
                for _ in range(3):
                    if r.xfer(pkt, 1) == b"\x06":
                        break
                    time.sleep(0.05)
                else:
                    raise IOError("W %08x not acked" % addr)
        print("wrote %d bytes (%d pages) to NAND %#09x; sending END..." % (len(blob), n_pages, SAT_NAND), flush=True)
        r.end()
    finally:
        r.s.close()


def read_from_radio():
    from radio import Radio
    r = Radio()
    try:
        r.program()
        hdr = r.read(SAT_NAND, 64)
        magic, ver, count = struct.unpack_from("<IHH", hdr, 0)
        if magic != SAT_MAGIC or ver != SAT_VER or count > SAT_MAX:
            raise SystemExit("no SAT2 database in radio NAND %#x (magic=%#x)" % (SAT_NAND, magic))
        need = 64 + count * 128
        body = b"".join(r.read(SAT_NAND + o, min(255, need - o)) for o in range(64, need, 255))
        r.end()
        return hdr + body
    finally:
        r.s.close()


def selftest():
    sample = """
ISS (ZARYA)
1 25544U 98067A   25200.51234567  .00016717  00000-0  29845-3 0  9995
2 25544  51.6416 247.4627 0006703 130.5360 325.0288 15.49815350467891
SO-50
1 27607U 02058C   25200.25000000  .00000512  00000-0  82341-4 0  9991
2 27607  64.5582 112.3456 0081234  85.1234 275.8765 14.75612345212345
RS-44
1 44909U 19096E   25200.40000000  .00000045  00000-0  34567-4 0  9994
2 44909  82.5210 190.2345 0215432  42.1234 319.8765 12.79654321256789
"""
    tles = parse_tle_text(sample)
    assert set(tles) == {25544, 27607, 44909}
    blob, names = build_db(tles, presets=PRESETS + EXTRA_PRESETS, lat=40.015, lon=-105.2705, alt=1655, updated_unix=1753000000)
    assert names == ["ISS (FM)", "ISS (APRS)", "SO-50", "RS-44"], names
    info = parse_db(blob)
    assert len(info["recs"]) == 4
    assert abs(info["recs"][0]["rx_mhz"] - 437.800) < 1e-4 and abs(info["recs"][0]["tx_mhz"] - 145.990) < 1e-4
    assert abs(info["lat"] - 40.015) < 1e-6 and abs(info["lon"] + 105.2705) < 1e-6
    assert info["recs"][2]["arm_ctcss"] == 74.4 and (info["recs"][3]["flags"] & FLAG_INVERT)
    # Corrupt one byte -> CRC32 must catch it
    bad = bytearray(blob)
    bad[80] ^= 1
    try:
        parse_db(bytes(bad))
        raise AssertionError("corrupt CRC passed")
    except ValueError:
        pass
    print("sat_update selftest OK (%d records, %d bytes, CRC verified)" % (len(names), len(blob)))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["selftest", "build", "show", "write"])
    ap.add_argument("file", nargs="?")
    ap.add_argument("--lat", type=float, default=40.0150, help="fallback observer latitude (deg, N positive)")
    ap.add_argument("--lon", type=float, default=-105.2705, help="fallback observer longitude (deg, E positive)")
    ap.add_argument("--alt", type=int, default=1655, help="fallback observer altitude (meters)")
    ap.add_argument("--min-el", type=int, default=5, help="minimum peak elevation for pass list (deg)")
    ap.add_argument("--deadband", type=int, default=300, help="RX Doppler retune hysteresis (Hz)")
    ap.add_argument("--tle", action="append", default=[], help="local TLE file(s) instead of fetching CelesTrak")
    ap.add_argument("--all-modes", action="store_true", help="also include non-FM (SSB/CW linear & weather) satellites")
    ap.add_argument("--custom", help="custom satellite preset JSON")
    ap.add_argument("-o", "--out", default=str(hcfg.OUT / "sat_db.bin"))
    ap.add_argument("--yes", action="store_true")
    a = ap.parse_args()

    if a.cmd == "selftest":
        return selftest()
    if a.cmd == "show":
        blob = Path(a.file).read_bytes() if a.file else read_from_radio()
        return print_db(parse_db(blob))

    tles = {}
    if a.tle:
        for p in a.tle:
            tles.update(parse_tle_text(Path(p).read_text()))
    else:
        tles = fetch_tles()
    blob, names = build_db(tles, load_presets(a.custom, a.all_modes), a.lat, a.lon, a.alt,
                           min_el=a.min_el, rx_deadband_hz=a.deadband)
    if not names:
        raise SystemExit("no preset satellites matched the TLEs")
    print_db(parse_db(blob))
    if a.cmd == "build":
        out = Path(a.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(blob)
        print("wrote %s (%d bytes)" % (out, len(blob)))
    else:
        if not a.yes:
            ap.error("write rewrites NAND 0x02EC0000 and reboots the radio; pass --yes")
        write_to_radio(blob)


if __name__ == "__main__":
    main()
