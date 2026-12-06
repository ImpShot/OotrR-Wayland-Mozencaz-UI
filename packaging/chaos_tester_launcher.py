"""PyInstaller entrypoint for standalone OoTR-Chaos-Studio (Linux binary / AppImage / Windows .exe)."""
import multiprocessing
import os
import sys
import types


def _entry() -> int:
    multiprocessing.freeze_support()

    if "--headless" not in sys.argv[1:] and sys.platform.startswith("linux"):
        if os.environ.get("QT_QPA_PLATFORM") == "offscreen":
            pass  # honor explicit offscreen test runs
        elif os.environ.get("WAYLAND_DISPLAY") and not os.environ.get("QT_QPA_PLATFORM"):
            os.environ["QT_QPA_PLATFORM"] = "wayland;xcb"

    try:
        import tkinter  # noqa: F401
    except ImportError:
        _tk_stub = types.ModuleType("tkinter")
        _tk_stub.TclError = Exception  # type: ignore[attr-defined]
        sys.modules["tkinter"] = _tk_stub

    from oot_rando.chaos_tester.__main__ import main  # noqa: E402
    return main(sys.argv[1:])


if __name__ == "__main__":
    raise SystemExit(_entry())
