#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
APP="$ROOT/android/anytone_kiss_bridge"
TOOLS="$ROOT/work/android-tools"
SDK="$TOOLS/sdk"
BT="$SDK/build-tools/34.0.0"
PLATFORM="$SDK/platforms/android-34/android.jar"
ECJ="$TOOLS/ecj.jar"
JAVA_HOME="${JAVA_HOME:-/usr/lib/jvm/java-21-openjdk-amd64}"
export PATH="$JAVA_HOME/bin:$PATH"

BUILD="$ROOT/work/android-build"
OUT_APK="$ROOT/out/AnyToneKissBridge.apk"
KS="$TOOLS/anytone_kiss_debug.jks"

rm -rf "$BUILD"
mkdir -p "$BUILD/res_flat" "$BUILD/gen" "$BUILD/classes" "$BUILD/dex" "$ROOT/out"

# 1. Compile resources & link manifest
"$BT/aapt2" compile --dir "$APP/res" -o "$BUILD/res_flat/res.zip"
"$BT/aapt2" link \
    -o "$BUILD/unaligned.apk" \
    -I "$PLATFORM" \
    --manifest "$APP/AndroidManifest.xml" \
    --java "$BUILD/gen" \
    --min-sdk-version 26 \
    --target-sdk-version 34 \
    "$BUILD/res_flat/res.zip"

# 2. Compile Java sources with ecj (no full JDK required)
java -jar "$ECJ" \
    -source 1.8 -target 1.8 \
    -bootclasspath "$PLATFORM:$BT/core-lambda-stubs.jar" \
    -d "$BUILD/classes" \
    "$BUILD/gen/com/anytone878/kissbridge/R.java" \
    "$APP/src/com/anytone878/kissbridge/KissCodec.java" \
    "$APP/src/com/anytone878/kissbridge/KissBridgeService.java" \
    "$APP/src/com/anytone878/kissbridge/MainActivity.java"

# 3. Convert bytecode to DEX
"$BT/d8" --min-api 26 --lib "$PLATFORM" --output "$BUILD/dex" \
    $(find "$BUILD/classes" -name '*.class')

# 4. Pack classes.dex into APK, zipalign, and sign
cp "$BUILD/unaligned.apk" "$BUILD/unsigned.apk"
(cd "$BUILD/dex" && zip -q -j "$BUILD/unsigned.apk" classes.dex)
"$BT/zipalign" -f -p 4 "$BUILD/unsigned.apk" "$BUILD/aligned.apk"

if [ ! -f "$KS" ]; then
    keytool -genkeypair -noprompt \
        -keystore "$KS" -storepass anytone878 -keypass anytone878 \
        -alias anytonekiss -keyalg RSA -keysize 2048 -validity 10000 \
        -dname "CN=AnyTone KISS Bridge, O=anytone878_kitchen"
fi

"$BT/apksigner" sign \
    --ks "$KS" --ks-pass pass:anytone878 --key-pass pass:anytone878 \
    --ks-key-alias anytonekiss \
    --out "$OUT_APK" "$BUILD/aligned.apk"

"$BT/apksigner" verify --verbose "$OUT_APK"
"$BT/aapt2" dump badging "$OUT_APK" | head -n 25
ls -lh "$OUT_APK"
