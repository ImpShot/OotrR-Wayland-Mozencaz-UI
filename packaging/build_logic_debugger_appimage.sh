#!/usr/bin/env bash
# Builds a standalone, instant-launch Linux AppImage:
#   dist/OoTR-Logic-Debugger-x86_64.AppImage
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

APPIMAGETOOL_VERSION=1.9.1
APPIMAGETOOL_SHA256=ed4ce84f0d9caff66f50bcca6ff6f35aae54ce8135408b3fa33abfc3cb384eb0
APPIMAGE_RUNTIME_VERSION=20251108
APPIMAGE_RUNTIME_SHA256=2fca8b443c92510f1483a883f60061ad09b46b978b2631c807cd873a47ec260d

CACHE="${HOME}/.cache/impshot-toolchains"
mkdir -p "$CACHE"

verified_download() {
    local name="$1" url="$2" sha="$3"
    if [[ ! -f "$CACHE/$name" ]] || ! echo "$sha  $CACHE/$name" | sha256sum --quiet -c -; then
        curl -fsSL --retry 5 "$url" -o "$CACHE/$name.part"
        echo "$sha  $CACHE/$name.part" | sha256sum -c - >&2
        mv "$CACHE/$name.part" "$CACHE/$name"
    fi
}

verified_download "appimagetool-$APPIMAGETOOL_VERSION" \
    "https://github.com/AppImage/appimagetool/releases/download/$APPIMAGETOOL_VERSION/appimagetool-x86_64.AppImage" \
    "$APPIMAGETOOL_SHA256"
verified_download "runtime-x86_64-$APPIMAGE_RUNTIME_VERSION" \
    "https://github.com/AppImage/type2-runtime/releases/download/$APPIMAGE_RUNTIME_VERSION/runtime-x86_64" \
    "$APPIMAGE_RUNTIME_SHA256"
chmod +x "$CACHE/appimagetool-$APPIMAGETOOL_VERSION"

VENV="${OOT_LINUX_VENV:-$HOME/.cache/oot-randomizer/venv-linux}"
"$VENV/bin/python" -m PyInstaller --noconfirm --clean \
    --distpath "$ROOT/build/appimage-stage" \
    --workpath "$ROOT/build/pyinstaller-appimage" \
    packaging/logic_debugger_onedir.spec

APPDIR="$ROOT/build/AppDir-LogicDebugger"
rm -rf "$APPDIR"
mkdir -p "$APPDIR/usr/lib" "$APPDIR/usr/bin"
cp -a "$ROOT/build/appimage-stage/oot_rando_debugger" "$APPDIR/usr/lib/oot_rando_debugger"
ln -sf "../lib/oot_rando_debugger/oot_rando_debugger" "$APPDIR/usr/bin/oot_rando_debugger"

# Icon (256x256 PNG)
"$VENV/bin/python" -c "
from PIL import Image, ImageDraw
img = Image.new('RGBA', (256, 256), (15, 20, 27, 255))
d = ImageDraw.Draw(img)
d.rounded_rectangle((12, 12, 244, 244), radius=36, fill=(22, 29, 39, 255), outline=(79, 209, 197, 255), width=6)
d.polygon([(128, 44), (74, 138), (182, 138)], fill=(242, 208, 107, 255))
d.polygon([(74, 138), (38, 204), (110, 204)], fill=(242, 208, 107, 255))
d.polygon([(182, 138), (146, 204), (218, 204)], fill=(242, 208, 107, 255))
img.save('$APPDIR/oot_rando_debugger.png')
"
ln -sf "oot_rando_debugger.png" "$APPDIR/.DirIcon"

cat > "$APPDIR/oot_rando_debugger.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=OoTR Logic Inspector
Comment=Standalone live telemetry and randomizer logic debugger
Exec=oot_rando_debugger
Icon=oot_rando_debugger
Categories=Development;Utility;
Terminal=false
StartupWMClass=oot_rando_debugger
EOF

cat > "$APPDIR/AppRun" <<'EOF'
#!/bin/sh
HERE="$(dirname "$(readlink -f "$0")")"
exec "$HERE/usr/lib/oot_rando_debugger/oot_rando_debugger" "$@"
EOF
chmod 755 "$APPDIR/AppRun"

mkdir -p "$ROOT/dist"
OUT_APPIMAGE="$ROOT/dist/OoTR-Logic-Debugger-x86_64.AppImage"
TMP_APPIMAGE="$ROOT/dist/.OoTR-Logic-Debugger-x86_64.AppImage.tmp"
rm -f "$TMP_APPIMAGE"
ARCH=x86_64 APPIMAGE_EXTRACT_AND_RUN=1 "$CACHE/appimagetool-$APPIMAGETOOL_VERSION" \
    --runtime-file "$CACHE/runtime-x86_64-$APPIMAGE_RUNTIME_VERSION" \
    "$APPDIR" "$TMP_APPIMAGE"
chmod +x "$TMP_APPIMAGE"
mv -f "$TMP_APPIMAGE" "$OUT_APPIMAGE"
if [[ -x "$ROOT/packaging/publish_to_impshot.sh" ]]; then
    "$ROOT/packaging/publish_to_impshot.sh" "$OUT_APPIMAGE" \
        "OoTR-Logic-Debugger-x86_64.AppImage"
fi
echo "Built Linux AppImage: $OUT_APPIMAGE"
