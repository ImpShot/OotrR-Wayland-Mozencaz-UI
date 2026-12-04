"""PyInstaller entrypoint for standalone OoTR-Logic-Debugger executable."""
import sys
import types

try:
    import tkinter  # noqa: F401
except ImportError:
    _tk_stub = types.ModuleType("tkinter")
    _tk_stub.TclError = Exception  # type: ignore[attr-defined]
    sys.modules["tkinter"] = _tk_stub

from oot_rando.debugger.gui_qt import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
