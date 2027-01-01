#!/usr/bin/env python3
"""Zero-vendor-byte binary delta patcher (.hxzp) for HXZ 878 Firmware.

Creates and applies strict sparse binary patches containing ONLY changed bytes
(zero unmodified vendor bytes) with SHA-256 verification on both input stock
V4.00 .CDD and output patched .CDD.

Usage:
  tools/hxz_patch.py make --model uvii PATCHED_CDD -o docs/patches/HXZ_D878UVII_V4.00_v1.3.hxzp
  tools/hxz_patch.py apply PATCH_HXZP STOCK_CDD -o out/patched_dir
  tools/hxz_patch.py verify PATCH_HXZP STOCK_CDD EXPECTED_PATCHED_CDD
"""
import argparse
import gzip
import hashlib
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hcfg  # noqa: E402

MAGIC = b"HXZP"
VERSION = 1
FLAG_GZIP = 1
HDR_FMT = "<4sHHII32s32sI12s"
HDR_LEN = struct.calcsize(HDR_FMT)
assert HDR_LEN == 96
APP_BASE = 0x08004000


def make_cdi(size):
    buf = bytearray(b" " * 278)
    buf[0:14] = b"D878UV_1G.bin\x00"
    struct.pack_into("<II", buf, 256, APP_BASE, size)
    buf[264:278] = b"\x00" * 14
    buf[270] = 1
    return bytes(buf)


def make_spi(model_tag, size):
    buf = bytearray(51)
    buf[0] = 0x20
    buf[4] = 0x01
    struct.pack_into("<I", buf, 6, size)
    tag8 = (model_tag.encode("ascii") + b"        ")[:8]
    tag16 = (model_tag.encode("ascii") + b"                ")[:16]
    buf[14:22] = tag8
    buf[22:26] = b"V100"
    buf[26:42] = tag16
    buf[42:50] = b"V100    "
    buf[50] = 0x00
    return bytes(buf)


def create_patch(stock: bytes, patched: bytes, model_tag: str) -> bytes:
    """Emit strict sparse hunks (ONLY bytes where patched[i] != stock_padded[i])."""
    st_pad = stock + b"\xff" * max(0, len(patched) - len(stock))
    hunks = []
    i = 0
    n = len(patched)
    while i < n:
        if patched[i] != st_pad[i]:
            j = i + 1
            while j < n and patched[j] != st_pad[j]:
                j += 1
            hunks.append((i, patched[i:j]))
            i = j
        else:
            i += 1

    raw = bytearray()
    for off, data in hunks:
        raw += struct.pack("<II", off, len(data))
        raw += data

    gz = gzip.compress(bytes(raw), compresslevel=9, mtime=0)
    hdr = struct.pack(
        HDR_FMT,
        MAGIC,
        VERSION,
        FLAG_GZIP,
        len(stock),
        len(patched),
        hashlib.sha256(stock).digest(),
        hashlib.sha256(patched).digest(),
        len(hunks),
        model_tag.encode("ascii")[:12].ljust(12, b"\x00"),
    )
    return hdr + gz


def parse_patch(blob: bytes):
    if len(blob) < HDR_LEN:
        raise ValueError("patch too short")
    magic, ver, flags, stock_len, out_len, stock_sha, out_sha, nhunks, mtag = struct.unpack_from(HDR_FMT, blob, 0)
    if magic != MAGIC or ver != VERSION:
        raise ValueError("bad HXZP header")
    payload = gzip.decompress(blob[HDR_LEN:]) if (flags & FLAG_GZIP) else blob[HDR_LEN:]
    hunks = []
    pos = 0
    for _ in range(nhunks):
        off, length = struct.unpack_from("<II", payload, pos)
        pos += 8
        hunks.append((off, payload[pos:pos + length]))
        pos += length
    if pos != len(payload):
        raise ValueError("trailing payload bytes in patch")
    return dict(
        stock_len=stock_len,
        out_len=out_len,
        stock_sha=stock_sha,
        out_sha=out_sha,
        model_tag=mtag.split(b"\x00")[0].decode("ascii"),
        hunks=hunks,
    )


def apply_patch(patch_blob: bytes, stock: bytes) -> tuple[bytes, dict]:
    info = parse_patch(patch_blob)
    if len(stock) != info["stock_len"] or hashlib.sha256(stock).digest() != info["stock_sha"]:
        raise ValueError(
            "stock .CDD mismatch (got %d bytes sha256=%s, expected %s %d bytes sha256=%s)"
            % (len(stock), hashlib.sha256(stock).hexdigest()[:12],
               info["model_tag"], info["stock_len"], info["stock_sha"].hex()[:12])
        )
    out = bytearray(stock)
    if info["out_len"] > len(out):
        out.extend(b"\xff" * (info["out_len"] - len(out)))
    else:
        del out[info["out_len"]:]
    for off, data in info["hunks"]:
        out[off:off + len(data)] = data
    res = bytes(out)
    if hashlib.sha256(res).digest() != info["out_sha"]:
        raise ValueError("patched output SHA-256 verification failed!")
    return res, info


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    pm = sub.add_parser("make", help="generate an .hxzp patch from stock + built .CDD")
    pm.add_argument("--model", choices=["uv", "uvii"], required=True)
    pm.add_argument("patched_cdd", type=Path)
    pm.add_argument("-o", "--out", type=Path, required=True)

    pa = sub.add_parser("apply", help="apply an .hxzp patch to a stock V4.00 .CDD")
    pa.add_argument("patch", type=Path)
    pa.add_argument("stock_cdd", type=Path)
    pa.add_argument("-o", "--out", type=Path, required=True, help="output directory for .CDD/.CDI/.spi")

    pv = sub.add_parser("verify", help="verify patch produces bit-exact match with expected .CDD")
    pv.add_argument("patch", type=Path)
    pv.add_argument("stock_cdd", type=Path)
    pv.add_argument("expected_cdd", type=Path)

    a = ap.parse_args()
    if a.cmd == "make":
        stock = hcfg.load_fw(a.model)
        patched = a.patched_cdd.read_bytes()
        tag = "D878UV2" if a.model == "uvii" else "D878UV"
        blob = create_patch(stock, patched, tag)
        a.out.parent.mkdir(parents=True, exist_ok=True)
        a.out.write_bytes(blob)
        info = parse_patch(blob)
        print("wrote %s (%d bytes, %d strict hunks, model=%s, out_sha=%s)" % (
            a.out, len(blob), len(info["hunks"]), tag, info["out_sha"].hex()[:16]))
    elif a.cmd == "apply":
        res, info = apply_patch(a.patch.read_bytes(), a.stock_cdd.read_bytes())
        a.out.mkdir(parents=True, exist_ok=True)
        stem = "D878UVII_V4.00_20250725" if info["model_tag"] == "D878UV2" else "D878UV_V4.00_20250725"
        (a.out / (stem + ".CDD")).write_bytes(res)
        (a.out / (stem + ".CDI")).write_bytes(make_cdi(len(res)))
        (a.out / (stem + ".spi")).write_bytes(make_spi(info["model_tag"], len(res)))
        print("patched %s (%d bytes, sha256=%s) -> %s" % (
            stem, len(res), hashlib.sha256(res).hexdigest()[:16], a.out))
    elif a.cmd == "verify":
        res, info = apply_patch(a.patch.read_bytes(), a.stock_cdd.read_bytes())
        exp = a.expected_cdd.read_bytes()
        assert res == exp, "patched bytes differ from expected!"
        # Also verify generated .CDI and .spi match the real build directory if present
        exp_cdi = a.expected_cdd.with_suffix(".CDI")
        exp_spi = a.expected_cdd.with_suffix(".spi")
        if exp_cdi.exists():
            assert make_cdi(len(res)) == exp_cdi.read_bytes(), "CDI mismatch"
        if exp_spi.exists():
            assert make_spi(info["model_tag"], len(res)) == exp_spi.read_bytes(), "spi mismatch"
        print("VERIFY OK: %s bit-exact match (%d bytes, sha256=%s, CDI+spi exact)" % (
            info["model_tag"], len(res), hashlib.sha256(res).hexdigest()[:16]))


if __name__ == "__main__":
    main()
