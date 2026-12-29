#!/bin/sh
# Create .venv with everything the harness needs.
#   scripts/setup_venv.sh     build/flash/debug tools, + pyghidra (RE service) if Ghidra is installed
#                             (scripts/get_ghidra.sh, or GHIDRA_INSTALL_DIR)
# Without Ghidra everything except scripts/bootstrap.sh and scripts/ghidractl works: patch and mod
# builds, flashing, radio.py, kiss.py, selftest's offline checks. Rerun with Ghidra later to add it.
set -e
ROOT=$(cd "$(dirname "$0")/.." && pwd)
G=${GHIDRA_INSTALL_DIR:-$ROOT/vendor/ghidra}
python3 -m venv "$ROOT/.venv"
"$ROOT/.venv/bin/pip" install -q --upgrade pip
"$ROOT/.venv/bin/pip" install -q -r "$ROOT/requirements.txt"
if [ -d "$G/Ghidra" ]; then
	W=$(ls "$G"/Ghidra/Features/PyGhidra/pypkg/dist/pyghidra-*.whl 2>/dev/null | head -1)
	if [ -n "$W" ]; then "$ROOT/.venv/bin/pip" install -q "$W"; else "$ROOT/.venv/bin/pip" install -q pyghidra; fi
	echo "ok: $ROOT/.venv ($("$ROOT/.venv/bin/python" -c 'import pyghidra,capstone,keystone,unicorn,serial;print("pyghidra",pyghidra.__version__)'))"
else
	"$ROOT/.venv/bin/python" -c 'import capstone,keystone,unicorn,serial'
	echo "ok: $ROOT/.venv without pyghidra (no Ghidra at $G; for the RE service run scripts/get_ghidra.sh, then this again)"
fi
