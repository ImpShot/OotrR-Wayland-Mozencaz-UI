#!/usr/bin/env bash
# Builds the standalone portable Linux executable:
#   dist/OoTR-Logic-Debugger-linux/OoTR-Logic-Debugger
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
VENV="${OOT_LINUX_VENV:-$HOME/.cache/oot-randomizer/venv-linux}"
if [[ ! -x "$VENV/bin/python" ]]; then
    python3 -m venv "$VENV"
fi
if ! "$VENV/bin/python" -c "import PyInstaller, PySide6, oead, byml, evfl" >/dev/null 2>&1; then
    "$VENV/bin/python" -m pip install --disable-pip-version-check -q -c packaging/constraints.txt -r requirements.txt PyYAML pyinstaller
fi
"$VENV/bin/python" -m PyInstaller --noconfirm --clean \
    --distpath "$ROOT/dist/OoTR-Logic-Debugger-linux" \
    --workpath "$ROOT/build/pyinstaller-debugger-linux" \
    packaging/logic_debugger.spec
chmod +x "$ROOT/dist/OoTR-Logic-Debugger-linux/OoTR-Logic-Debugger"
echo "Portable Linux Logic Debugger: $ROOT/dist/OoTR-Logic-Debugger-linux/OoTR-Logic-Debugger"
