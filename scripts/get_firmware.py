#!/usr/bin/env python3
"""Copy the stock firmware files the harness expects into firmware/, verifying sha256.

    python3 scripts/get_firmware.py --download [uv|uvii]          fetch from the distributor (default: both)
    python3 scripts/get_firmware.py <vendor .zip or extracted folder> [...]
    python3 scripts/get_firmware.py --check [uv|uvii]             what's there? exit 1 if incomplete

The firmware is not distributed with this repo. The official D878UV / D878UVII V4.00 (2025-07-25)
packages come from BridgeCom, an AnyTone distributor (URLs in tools/hcfg.py MODELS). If the
download stops working, get the packages by hand and pass them here. Any file
named like <stem>.CDD/.CDI/.spi inside the given zips or folders is checked against
tools/hcfg.py MODELS and copied if it matches. Files with other hashes are reported and skipped.
"""
import hashlib
import io
import sys
import urllib.request
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import hcfg  # noqa: E402

WANT = {}
for model, m in hcfg.MODELS.items():
    for ext, h in m["sha256"].items():
        WANT[h] = (model, "%s.%s" % (m["stem"], ext))


def candidates(src):
    p = Path(src)
    if p.is_dir():
        for f in p.rglob("*"):
            if f.is_file() and f.suffix.lower() in (".cdd", ".cdi", ".spi"):
                yield str(f), f.read_bytes()
    elif zipfile.is_zipfile(p):
        with zipfile.ZipFile(p) as z:
            for n in z.namelist():
                if Path(n).suffix.lower() in (".cdd", ".cdi", ".spi"):
                    yield "%s:%s" % (p.name, n), z.read(n)
    else:
        raise SystemExit("%s: not a folder or zip" % src)


def download(model):
    m = hcfg.MODELS[model]
    print("fetch %s" % m["url"], flush=True)
    try:
        req = urllib.request.Request(m["url"], headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=60) as f:
            z = zipfile.ZipFile(io.BytesIO(f.read()))
        for n in z.namelist():
            if Path(n).suffix.lower() in (".cdd", ".cdi", ".spi"):
                yield Path(n).name, z.read(n)
    except (OSError, zipfile.BadZipFile) as e:
        print("  download failed: %s" % e)


def missing(model):
    m = hcfg.MODELS[model]
    out = []
    for e, h in m["sha256"].items():
        p = hcfg.fw_path(model, e)
        if not p.exists() or hashlib.sha256(p.read_bytes()).hexdigest() != h:
            out.append(e)
    return out


def main():
    args = sys.argv[1:]
    if not args or args[0] in ("-h", "--help"):
        raise SystemExit(__doc__)
    models = list(hcfg.MODELS)
    if args[0] in ("--download", "--check"):
        if args[1:]:
            models = args[1:]
            if set(models) - set(hcfg.MODELS):
                raise SystemExit("models: " + " ".join(hcfg.MODELS))
        sources = [download(m) for m in models if missing(m)] if args[0] == "--download" else []
    else:
        sources = [candidates(a) for a in args]
    hcfg.FW_DIR.mkdir(parents=True, exist_ok=True)
    for src in sources:
        for name, data in src:
            h = hashlib.sha256(data).hexdigest()
            if h in WANT:
                model, fn = WANT[h]
                (hcfg.FW_DIR / fn).write_bytes(data)
                print("ok   %-28s <- %s" % (fn, name))
            elif "V4.00" in name:
                print("skip %s (unknown sha256 %s...)" % (name, h[:12]))
    bad = [m for m in models if missing(m)]
    for m in models:
        print("%-5s %s" % (m, "complete" if m not in bad else "missing " + ", ".join(missing(m))))
    if bad and args[0] != "--check":
        print("To get a package by hand, download V4.00 here, then run scripts/get_firmware.py FILE.zip:")
        for m in bad:
            print("  %-5s %s" % (m, hcfg.MODELS[m]["page"]))
    if args[0].startswith("--"):
        sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
