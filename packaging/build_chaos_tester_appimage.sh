#!/usr/bin/env bash
# Builds a standalone, instant-launch Linux AppImage:
#   dist/OoTR-Chaos-Studio-x86_64.AppImage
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

# Ensure bundled multi-arch CUDA fatbin is up to date
NVCC_BIN=""
for CAND in "${CUDA_HOME:-}/bin/nvcc" /opt/cuda/bin/nvcc /usr/local/cuda/bin/nvcc "$(command -v nvcc || true)"; do
    if [[ -n "$CAND" && -x "$CAND" ]]; then
        NVCC_BIN="$CAND"
        break
    fi
done
if [[ -n "$NVCC_BIN" ]]; then
    echo "Compiling multi-arch CUDA fatbin with $NVCC_BIN..."
    "$NVCC_BIN" -O3 \
        -gencode arch=compute_86,code=sm_86 \
        -gencode arch=compute_89,code=sm_89 \
        -gencode arch=compute_120,code=sm_120 \
        -gencode arch=compute_120,code=compute_120 \
        -cudart static --shared -Xcompiler -fPIC \
        "$ROOT/src/oot_rando/chaos_tester/cuda_solver.cu" \
        -o "$ROOT/src/oot_rando/chaos_tester/libchaos_cuda_bundled.so"
fi

VENV="${OOT_LINUX_VENV:-$HOME/.cache/oot-randomizer/venv-linux}"
"$VENV/bin/python" -m PyInstaller --noconfirm --clean \
    --distpath "$ROOT/build/appimage-chaos-stage" \
    --workpath "$ROOT/build/pyinstaller-chaos-appimage" \
    packaging/chaos_tester_onedir.spec

APPDIR="$ROOT/build/AppDir-ChaosStudio"
rm -rf "$APPDIR"
mkdir -p "$APPDIR/usr/lib" "$APPDIR/usr/bin"
cp -a "$ROOT/build/appimage-chaos-stage/oot_rando_chaos_studio" "$APPDIR/usr/lib/oot_rando_chaos_studio"
ln -sf "../lib/oot_rando_chaos_studio/oot_rando_chaos_studio" "$APPDIR/usr/bin/oot_rando_chaos_studio"

# Generate 256x256 Cyber-Triforce Studio PNG Icon (pure stdlib zlib/struct fallback if PIL absent)
"$VENV/bin/python" -c "
import struct, zlib
w = h = 256
rows = []
for y in range(h):
    row = bytearray([0])
    for x in range(w):
        # Dark slate rounded card + teal border + gold Triforce
        in_card = (14 <= x < 242 and 14 <= y < 242)
        on_border = in_card and (x < 20 or x >= 236 or y < 20 or y >= 236)
        # Triforce geometry
        r, g, b, a = (11, 16, 23, 0)
        if in_card:
            r, g, b, a = (20, 184, 166, 255) if on_border else (18, 25, 36, 255)
            # Top triangle (128,44) -> (74,138)..(182,138)
            if 44 <= y <= 138:
                half = (y - 44) * 54.0 / 94.0
                if abs(x - 128.0) <= half:
                    r, g, b, a = (245, 158, 11, 255)
            elif 138 < y <= 208:
                half = (y - 138) * 38.0 / 70.0
                if abs(x - 74.0) <= half or abs(x - 182.0) <= half:
                    r, g, b, a = (245, 158, 11, 255)
        row.extend((r, g, b, a))
    rows.append(bytes(row))
raw = b''.join(rows)
def chunk(tag, data):
    return struct.pack('>I', len(data)) + tag + data + struct.pack('>I', zlib.crc32(tag + data) & 0xffffffff)
png = b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 6, 0, 0, 0)) + chunk(b'IDAT', zlib.compress(raw, 9)) + chunk(b'IEND', b'')
open('$APPDIR/oot_rando_chaos_studio.png', 'wb').write(png)
"
ln -sf "oot_rando_chaos_studio.png" "$APPDIR/.DirIcon"

cat > "$APPDIR/oot_rando_chaos_studio.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=OoTR Chaos Seed Studio
Comment=Hardware-accelerated offline randomizer chaos seed fuzzer and logic verifier
Exec=oot_rando_chaos_studio
Icon=oot_rando_chaos_studio
Categories=Development;Utility;
Terminal=false
StartupWMClass=oot_rando_chaos_studio
EOF

cat > "$APPDIR/AppRun" <<'EOF'
#!/bin/sh
HERE="$(dirname "$(readlink -f "$0")")"
exec "$HERE/usr/lib/oot_rando_chaos_studio/oot_rando_chaos_studio" "$@"
EOF
chmod 755 "$APPDIR/AppRun"

mkdir -p "$ROOT/dist"
OUT_APPIMAGE="$ROOT/dist/OoTR-Chaos-Studio-x86_64.AppImage"
TMP_APPIMAGE="$ROOT/dist/.OoTR-Chaos-Studio-x86_64.AppImage.tmp"
rm -f "$TMP_APPIMAGE"
ARCH=x86_64 APPIMAGE_EXTRACT_AND_RUN=1 "$CACHE/appimagetool-$APPIMAGETOOL_VERSION" \
    --runtime-file "$CACHE/runtime-x86_64-$APPIMAGE_RUNTIME_VERSION" \
    "$APPDIR" "$TMP_APPIMAGE"
chmod +x "$TMP_APPIMAGE"
mv -f "$TMP_APPIMAGE" "$OUT_APPIMAGE"
if [[ -d "/run/media/araragi/Storage 2/ImpShot/tools/chaos-studio" ]]; then
    cp -f "$OUT_APPIMAGE" "/run/media/araragi/Storage 2/ImpShot/tools/chaos-studio/OoTR-Chaos-Studio-x86_64.AppImage"
fi
echo "Built Linux AppImage: $OUT_APPIMAGE"
