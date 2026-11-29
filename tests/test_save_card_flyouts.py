import _src_path  # noqa: F401
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from oot_rando.gui_qt import state as state_mod
from oot_rando.gui_qt.game_overlay_qt import QtStickyNotesHud
from oot_rando.gui_qt.party_save_card_qt import DungeonItemsFlyout, SaveNotesDialog
from oot_rando.gui_qt.theme_qt import FontsQt
from oot_rando.tracker.party_save_data import build_party_summary_from_counts, reconcile_party_card_summary


class TestSaveCardFlyouts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = QApplication.instance() or QApplication([])

    def _make_state(self, tmpdir: Path):
        p1 = mock.patch.object(state_mod, "state_dir", return_value=tmpdir)
        p2 = mock.patch.object(state_mod, "STATE", tmpdir)
        p3 = mock.patch.object(state_mod.QtAppState, "read_app_state", return_value={})
        p4 = mock.patch.object(state_mod.QtAppState, "write_app_state", return_value=None)
        p5 = mock.patch.object(state_mod.QtAppState, "auto_detect_missing_paths", return_value=None)
        for p in (p1, p2, p3, p4, p5):
            p.start()
            self.addCleanup(p.stop)
        return state_mod.QtAppState()

    def test_summary_carries_and_backfills_dungeon_items(self):
        rows = [
            {
                "folder": "ForestTemple",
                "dungeon": "Forest Temple",
                "label": "Forest",
                "abbr": "Fo",
                "small": (3, 5),
                "boss": True,
                "map": True,
                "compass": False,
                "keyring_enabled": False,
                "keyring_collected": False,
            },
            {
                "folder": "FireTemple",
                "dungeon": "Fire Temple",
                "label": "Fire",
                "abbr": "Fi",
                "small": (0, 8),
                "boss": False,
                "map": False,
                "compass": False,
                "keyring_enabled": True,
                "keyring_collected": False,
            },
        ]
        disk = build_party_summary_from_counts({}, set(), set(), done=5, total=100, saved_mtime_ns=1000, dungeon_items=rows)
        self.assertEqual(len(disk["dungeon_items"]), 2)

        # Older snapshot lacking dungeon_items backfills from disk summary
        old_snap = dict(disk)
        old_snap.pop("dungeon_items")
        merged = reconcile_party_card_summary(disk, old_snap)
        self.assertEqual(len(merged["dungeon_items"]), 2)

        fly = DungeonItemsFlyout(merged, party_name="Test Run")
        self.addCleanup(fly.close)
        self.assertEqual(fly._grid.count(), 2)
        fly.filter_cb.setChecked(True)
        self.assertEqual(fly._grid.count(), 1)

    def test_save_notes_dialog_persists_and_syncs_sticky_hud(self):
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            st = self._make_state(tdp)
            st.party_context = {"id": "abc123", "name": "All Play No Work"}

            hud = QtStickyNotesHud(st, FontsQt(), position_file=tdp / "sticky_pos.json")
            self.addCleanup(hud.close)
            self.assertEqual(hud.canvas.text(), "")

            dlg = SaveNotesDialog(st, "party:abc123", party_name="All Play No Work")
            self.addCleanup(dlg.close)
            dlg.editor.setPlainText("Forest Boss Key in basement\nCheck LLR tower")
            dlg.accept()

            self.assertEqual(st.load_sticky_note("party:abc123"), "Forest Boss Key in basement\nCheck LLR tower")
            self.assertEqual(hud.canvas.text(), "Forest Boss Key in basement\nCheck LLR tower")


if __name__ == "__main__":
    unittest.main()
