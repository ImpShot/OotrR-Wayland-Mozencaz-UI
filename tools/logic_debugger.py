#!/usr/bin/env python3
"""Standalone launcher for the OoTR Live Logic & Memory Debugger (GUI by default, or --headless)."""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from oot_rando.debugger.gui_qt import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
