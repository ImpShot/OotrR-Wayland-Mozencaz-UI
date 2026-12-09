#!/usr/bin/env bash
# Cross-builds the standalone single-file Windows executable from Linux via Wine + official Windows Python 3.12 NuGet zip:
#   dist/OoTR-Logic-Debugger-windows-x64.exe
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

CACHE="${HOME}/.cache/impshot-toolchains/win-py312"
export WINEPREFIX="$CACHE/wineprefix"
export WINEDEBUG="-all"
export DISPLAY=""
mkdir -p "$CACHE" "$WINEPREFIX"

PYDIR="$CACHE/python"
if [[ ! -f "$PYDIR/tools/python.exe" ]]; then
    curl -fsSL --retry 5 "https://globalcdn.nuget.org/packages/python.3.12.9.nupkg" -o "$CACHE/python.3.12.9.nupkg"
    rm -rf "$PYDIR"
    mkdir -p "$PYDIR"
    python3 -m zipfile -e "$CACHE/python.3.12.9.nupkg" "$PYDIR"
fi

WINPY="$PYDIR/tools/python.exe"

if ! wine "$WINPY" -c "import PyInstaller, PySide6, oead, byml, evfl, zstandard" >/dev/null 2>&1; then
    wine "$WINPY" -m pip install --disable-pip-version-check --upgrade pip
    wine "$WINPY" -m pip install --disable-pip-version-check \
        -c packaging/constraints.txt \
        PySide6 oead byml evfl zstandard Pillow PyYAML certifi pyinstaller
fi

wine "$WINPY" -m PyInstaller --noconfirm --clean \
    --distpath "dist/OoTR-Logic-Debugger-windows" \
    --workpath "build/pyinstaller-debugger-win" \
    packaging/logic_debugger.spec

cp -f "$ROOT/dist/OoTR-Logic-Debugger-windows/OoTR-Logic-Debugger.exe" "$ROOT/dist/OoTR-Logic-Debugger-windows-x64.exe"
ls -lh "$ROOT/dist/OoTR-Logic-Debugger-windows-x64.exe"
echo "Built standalone Windows executable: $ROOT/dist/OoTR-Logic-Debugger-windows-x64.exe"
