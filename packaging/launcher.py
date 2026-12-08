"""Entry script of the portable executables (see oot_rando.spec)."""
from pathlib import Path
import sys

if not getattr(sys, "frozen", False):
    _src = Path(__file__).resolve().parent.parent / "src"
    if _src.is_dir() and str(_src) not in sys.path:
        sys.path.insert(0, str(_src))

from oot_rando.__main__ import main

if __name__ == '__main__':
    from multiprocessing import freeze_support
    freeze_support()
    sys.exit(main())
