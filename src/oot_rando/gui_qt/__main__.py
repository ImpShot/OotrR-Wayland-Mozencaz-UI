"""Entry point for ``python -m oot_rando.gui_qt``."""
import sys


def main(argv=None):
    from PySide6.QtWidgets import QApplication
    from oot_rando.gui_qt import main_window as mw

    if hasattr(mw, "main"):
        return mw.main(argv)
    mw.configure_qt_highdpi_before_app()
    app = QApplication(sys.argv if argv is None else [sys.argv[0], *argv])
    mw.apply_qt_app_branding(app)
    win = mw.RandomizerWindow()
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
