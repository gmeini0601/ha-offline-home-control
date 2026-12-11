#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
SDK_DIR="${ANDROID_SDK_ROOT:-/opt/android-sdk}"
BUILD_TOOLS="${SDK_DIR}/build-tools/35.0.0"
ANDROID_JAR="${SDK_DIR}/platforms/android-35/android.jar"

WORK_DIR="${SCRIPT_DIR}/build"
KEYSTORE_DIR="${HOME}/.offline_home_keys"
KEYSTORE_PATH="${KEYSTORE_DIR}/offline_home_release.jks"
KEY_ALIAS="offline_home"
KEY_PASS="${OHC_KEYSTORE_PASS:-offlinehome2026}"

OUT_APK="${REPO_ROOT}/offline_home/app/static/OfflineHome.apk"

rm -rf "${WORK_DIR}"
mkdir -p "${WORK_DIR}/gen" "${WORK_DIR}/obj" "${WORK_DIR}/dex" "${WORK_DIR}/res_compiled" "${KEYSTORE_DIR}"

echo "1) Generating crisp Android mipmap & adaptive icons..."
python3 - "${REPO_ROOT}/offline_home/app/static/icons/icon-512.png" "${SCRIPT_DIR}/res" <<'PY'
import os
import sys
from PIL import Image, ImageDraw

src_path, res_dir = sys.argv[1], sys.argv[2]
src = Image.open(src_path).convert("RGBA")

# Standard launcher sizes (dp -> px)
legacy_sizes = {
    "mdpi": 48,
    "hdpi": 72,
    "xhdpi": 96,
    "xxhdpi": 144,
    "xxxhdpi": 192,
}
# Adaptive foreground sizes (108dp -> px), icon scaled to ~66% centered safe zone
fg_sizes = {
    "mdpi": 108,
    "hdpi": 162,
    "xhdpi": 216,
    "xxhdpi": 324,
    "xxxhdpi": 432,
}

for density, sz in legacy_sizes.items():
    out_dir = os.path.join(res_dir, f"mipmap-{density}")
    os.makedirs(out_dir, exist_ok=True)

    # Square icon
    sq = src.resize((sz, sz), Image.Resampling.LANCZOS)
    sq.save(os.path.join(out_dir, "ic_launcher.png"), "PNG")

    # Round icon
    mask = Image.new("L", (sz, sz), 0)
    draw = ImageDraw.Draw(mask)
    draw.ellipse((0, 0, sz - 1, sz - 1), fill=255)
    rnd = Image.new("RGBA", (sz, sz), (0, 0, 0, 0))
    rnd.paste(sq, (0, 0), mask)
    rnd.save(os.path.join(out_dir, "ic_launcher_round.png"), "PNG")

    # Adaptive foreground (108dp canvas with centered ~68% artwork)
    fsz = fg_sizes[density]
    inner = int(round(fsz * 0.68))
    fg = Image.new("RGBA", (fsz, fsz), (15, 23, 42, 0))
    art = src.resize((inner, inner), Image.Resampling.LANCZOS)
    # Round corners softly on the inner artwork so it blends cleanly on #0F172A background
    rad = int(round(inner * 0.22))
    rmask = Image.new("L", (inner, inner), 0)
    rdraw = ImageDraw.Draw(rmask)
    rdraw.rounded_rectangle((0, 0, inner - 1, inner - 1), radius=rad, fill=255)
    offset = (fsz - inner) // 2
    fg.paste(art, (offset, offset), rmask)
    fg.save(os.path.join(out_dir, "ic_launcher_foreground.png"), "PNG")

print("Icons generated successfully.")
PY

echo "2) Compiling Android resources with aapt2..."
"${BUILD_TOOLS}/aapt2" compile --dir "${SCRIPT_DIR}/res" -o "${WORK_DIR}/res_compiled/resources.zip"

echo "3) Linking resources & generating R.java..."
"${BUILD_TOOLS}/aapt2" link \
  -o "${WORK_DIR}/base.apk" \
  -I "${ANDROID_JAR}" \
  --manifest "${SCRIPT_DIR}/AndroidManifest.xml" \
  --java "${WORK_DIR}/gen" \
  --auto-add-overlay \
  "${WORK_DIR}/res_compiled/resources.zip"

echo "4) Compiling Java sources (Java 11 bytecode for Android D8)..."
find "${SCRIPT_DIR}/src" "${WORK_DIR}/gen" -name "*.java" > "${WORK_DIR}/sources.txt"
javac \
  --release 11 \
  -classpath "${ANDROID_JAR}" \
  -d "${WORK_DIR}/obj" \
  @"${WORK_DIR}/sources.txt"

echo "5) Converting bytecode to classes.dex with d8..."
mapfile -t CLASS_FILES < <(find "${WORK_DIR}/obj" -name "*.class")
"${BUILD_TOOLS}/d8" \
  --release \
  --min-api 26 \
  --lib "${ANDROID_JAR}" \
  --output "${WORK_DIR}/dex" \
  "${CLASS_FILES[@]}"

echo "6) Packaging classes.dex into APK..."
cp "${WORK_DIR}/base.apk" "${WORK_DIR}/unsigned.apk"
(cd "${WORK_DIR}/dex" && zip -q -u "${WORK_DIR}/unsigned.apk" classes.dex)

echo "7) Zipaligning APK..."
"${BUILD_TOOLS}/zipalign" -f -p 4 "${WORK_DIR}/unsigned.apk" "${WORK_DIR}/aligned.apk"

echo "8) Signing APK..."
if [[ ! -f "${KEYSTORE_PATH}" ]]; then
  keytool -genkeypair -v \
    -keystore "${KEYSTORE_PATH}" \
    -storepass "${KEY_PASS}" \
    -keypass "${KEY_PASS}" \
    -alias "${KEY_ALIAS}" \
    -keyalg RSA \
    -keysize 2048 \
    -validity 10000 \
    -dname "CN=Offline Home Control, OU=SmartHome, O=Ralf, L=Home, C=DE" >/dev/null 2>&1
fi

"${BUILD_TOOLS}/apksigner" sign \
  --ks "${KEYSTORE_PATH}" \
  --ks-key-alias "${KEY_ALIAS}" \
  --ks-pass "pass:${KEY_PASS}" \
  --key-pass "pass:${KEY_PASS}" \
  --v1-signing-enabled true \
  --v2-signing-enabled true \
  --v3-signing-enabled true \
  --out "${OUT_APK}" \
  "${WORK_DIR}/aligned.apk"

"${BUILD_TOOLS}/apksigner" verify --verbose "${OUT_APK}"
ls -lh "${OUT_APK}"
rm -rf "${WORK_DIR}"
echo "DONE: ${OUT_APK}"
