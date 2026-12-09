"""Allow launching via ``python -m oot_rando.debugger``."""
from oot_rando.debugger.gui_qt import main

if __name__ == "__main__":
    raise SystemExit(main())
