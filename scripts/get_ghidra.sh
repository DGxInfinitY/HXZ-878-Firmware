#!/bin/sh
# Download the Ghidra release this harness is built against into vendor/ghidra (git-ignored),
# checked by SHA-256. Safe to re-run. To upgrade, change the three values below and run it again:
# the previous install is kept as vendor/ghidra-<version>.
# Every script uses vendor/ghidra unless GHIDRA_INSTALL_DIR points at another install.
# Not included: a JDK (21 or later), and extensions such as GhidraMCP.
set -e
VERSION=12.1.4
DATE=20260921
SHA256=ddac49f903da9d5bac833e5cc79395098b9c33cfd3279be5f31bd00387d2d4db

ROOT=$(cd "$(dirname "$0")/.." && pwd)
DEST=$ROOT/vendor/ghidra
ZIP=$ROOT/vendor/ghidra_${VERSION}_PUBLIC_$DATE.zip
URL=https://github.com/NationalSecurityAgency/ghidra/releases/download/Ghidra_${VERSION}_build/${ZIP##*/}

version_of() { sed -n 's/^application\.version=//p' "$1/Ghidra/application.properties" 2>/dev/null || true; }
verified() { [ -f "$ZIP" ] && echo "$SHA256  $ZIP" | sha256sum -c --status; }

command -v java >/dev/null || echo "note: no java found; Ghidra needs a JDK, version 21 or later"
command -v unzip >/dev/null || { echo "unzip not found"; exit 1; }
have=$(version_of "$DEST")
[ "$have" = "$VERSION" ] && { echo "Ghidra $VERSION is already in $DEST"; exit 0; }
[ -e "$DEST" ] && [ -z "$have" ] && { echo "$DEST exists but isn't a Ghidra install; move it away first"; exit 1; }
[ -n "$have" ] && [ -e "$DEST-$have" ] && { echo "$DEST-$have exists; move it away first"; exit 1; }

mkdir -p "$ROOT/vendor"
if ! verified; then
	echo "fetch $URL"
	curl -fL --retry 3 -o "$ZIP" "$URL"
	verified || { echo "SHA-256 mismatch: $ZIP"; exit 1; }
fi
TMP=$(mktemp -d "$ROOT/vendor/ghidra-unpack.XXXXXX")
trap 'rm -rf "$TMP"' EXIT
unzip -q "$ZIP" -d "$TMP"
NEW=$TMP/ghidra_${VERSION}_PUBLIC
[ "$(version_of "$NEW")" = "$VERSION" ] || { echo "unexpected archive layout in $ZIP"; exit 1; }
[ -n "$have" ] && mv "$DEST" "$DEST-$have"
mv "$NEW" "$DEST"
rm -f "$ZIP"
echo "ok: Ghidra $VERSION in $DEST; now run scripts/setup_venv.sh to add pyghidra"
