#!/usr/bin/env bash
# Builds the standalone single-file portable Linux executable:
#   dist/OoTR-Chaos-Studio-linux/OoTR-Chaos-Studio
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

# Pre-compile multi-architecture CUDA fatbin (RTX 30 sm_86, RTX 40 sm_89, RTX 50 sm_120 + forward PTX)
# statically linked against cudart so end-users do NOT need nvcc or CUDA toolkit installed!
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
if [[ ! -x "$VENV/bin/python" ]]; then
    python3 -m venv "$VENV"
fi
if ! "$VENV/bin/python" -c "import PyInstaller, PySide6, oead, byml, evfl" >/dev/null 2>&1; then
    "$VENV/bin/python" -m pip install --disable-pip-version-check -q -c packaging/constraints.txt -r requirements.txt PyYAML pyinstaller
fi

"$VENV/bin/python" -m PyInstaller --noconfirm --clean \
    --distpath "$ROOT/dist/OoTR-Chaos-Studio-linux" \
    --workpath "$ROOT/build/pyinstaller-chaos-linux" \
    packaging/chaos_tester.spec

chmod +x "$ROOT/dist/OoTR-Chaos-Studio-linux/OoTR-Chaos-Studio"
if [[ -d "/run/media/araragi/Storage 2/ImpShot/tools/chaos-studio" ]]; then
    cp -f "$ROOT/dist/OoTR-Chaos-Studio-linux/OoTR-Chaos-Studio" "/run/media/araragi/Storage 2/ImpShot/tools/chaos-studio/OoTR-Chaos-Studio"
fi
echo "Built standalone Linux binary: $ROOT/dist/OoTR-Chaos-Studio-linux/OoTR-Chaos-Studio"
