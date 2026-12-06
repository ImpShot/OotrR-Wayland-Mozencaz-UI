#!/usr/bin/env bash
# Launches the OoTR Universal Chaos Seed & Logic Verification Studio (100% Offline).
# Pass --headless [options] for terminal CLI execution.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT"

if [[ "${1:-}" != "--headless" ]]; then
    if [[ "${QT_QPA_PLATFORM:-}" == "offscreen" ]]; then
        unset QT_QPA_PLATFORM
    fi
    if [[ -n "${WAYLAND_DISPLAY:-}" ]] && [[ -z "${QT_QPA_PLATFORM:-}" ]]; then
        export QT_QPA_PLATFORM="wayland;xcb"
    fi
fi

export PYTHONPATH="$ROOT/src${PYTHONPATH:+:$PYTHONPATH}"
for PY in "$ROOT/.venv/bin/python" "$HOME/.cache/oot-randomizer/venv-linux/bin/python" python3; do
    if command -v "$PY" >/dev/null 2>&1 || [[ -x "$PY" ]]; then
        exec "$PY" -m oot_rando.chaos_tester "$@"
    fi
done
echo "Error: python3 not found." >&2
exit 1
