from pathlib import Path as _BootPath
import sys as _boot_sys
for _boot_dir in (_BootPath(__file__).resolve().parent, _BootPath(__file__).resolve().parents[1] / "src"):
    if str(_boot_dir) not in _boot_sys.path:
        _boot_sys.path.insert(0, str(_boot_dir))
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from oot_rando.gui_qt.multiworld_page_qt import MultiworldPageQt
from test_archipelago import sample_patch


class MultiworldPatchInstallTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = QApplication.instance() or QApplication([])

    def test_generate_from_patch_reads_the_patch_settings(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            nup = root / "game.nup"
            nup.write_bytes(b"")
            mods = root / "mods"
            mods.mkdir()
            page = SimpleNamespace(
                state=SimpleNamespace(nup=str(nup), mods=str(mods), skulltulas_always_present=False),
                _parties_page=None,
                _run_bg=mock.Mock(),
            )
            with (
                mock.patch("oot_rando.gui_qt.multiworld_page_qt.native_dialogs.ask_open_file",
                           return_value=str(root / "seed.aprmk")),
                mock.patch("oot_rando.archipelago.bridge.load_patch", return_value=sample_patch()),
                mock.patch("oot_rando.gui_qt.multiworld_page_qt.QMessageBox.warning") as warning,
            ):
                MultiworldPageQt._generate_from_patch(page)
            warning.assert_not_called()
            page._run_bg.assert_called_once()


if __name__ == "__main__":
    unittest.main()
