"""Standalone / CLI entry point for Midna's Devotion mod manager inside ``oot_rando``."""
from __future__ import annotations

import sys
from pathlib import Path


def resolve_asset(rel_name: str) -> str:
    """Locate a bundled UI asset across PyInstaller ``_MEIPASS`` layouts and source trees."""
    meipass = getattr(sys, "_MEIPASS", None)
    candidates = []
    if meipass:
        # Support both package-prefixed and top-level frozen asset bundles.
        candidates.append(Path(meipass) / "oot_rando" / "midnas_devotion" / "assets" / rel_name)
        candidates.append(Path(meipass) / "midnas_devotion" / "assets" / rel_name)
    candidates.append(Path(__file__).resolve().parent / "assets" / rel_name)
    for c in candidates:
        if c.is_file():
            return str(c)
    return str(candidates[-1])


def main(argv: list[str] | None = None) -> int:
    """Launch Midna's Devotion as a top-level PySide6 window and return its exit code."""
    try:
        from PySide6.QtWidgets import QApplication
    except ImportError as exc:
        raise RuntimeError(
            "PySide6 is required to launch Midna's Devotion (install PySide6 or use the prebuilt release)."
        ) from exc
    import os
    from oot_rando.gui_qt.app_icon import (
        apply_qt_app_branding,
        build_triforce_qicon,
        configure_qt_highdpi_before_app,
    )
    from oot_rando.midnas_devotion.core.config import AppConfig
    from oot_rando.midnas_devotion.ui.main_window import MainWindow

    if sys.platform.startswith("linux") and not os.environ.get("QT_QPA_PLATFORM"):
        os.environ["QT_QPA_PLATFORM"] = "wayland;xcb"
    configure_qt_highdpi_before_app()
    args = list(sys.argv[:1] if argv is None else [sys.argv[0], *argv])
    app = QApplication.instance() or QApplication(args)
    app.setStyle("Fusion")
    apply_qt_app_branding(app)
    app.setApplicationName(
        "Midna's Devotion — Ocarina of Time Mod Manager & Merger (for Longshot + Mozencaz's Randomizer)"
    )
    cfg = AppConfig()
    win = MainWindow(cfg)
    ico = build_triforce_qicon()
    if not ico.isNull():
        win.setWindowIcon(ico)
    win.show()
    return int(app.exec())


if __name__ == "__main__":
    raise SystemExit(main())
