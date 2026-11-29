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
from oot_rando.gui_qt.theme_qt import FontsQt


class TestStickyNotesHud(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = QApplication.instance() or QApplication([])

    def _make_state(self, tmpdir: Path):
        app_state_file = tmpdir / "app_state.json"
        p1 = mock.patch.object(state_mod, "state_dir", return_value=tmpdir)
        p2 = mock.patch.object(state_mod, "STATE", tmpdir)
        p3 = mock.patch.object(state_mod.QtAppState, "read_app_state", return_value={})
        p4 = mock.patch.object(state_mod.QtAppState, "write_app_state", return_value=None)
        p5 = mock.patch.object(state_mod.QtAppState, "auto_detect_missing_paths", return_value=None)
        for p in (p1, p2, p3, p4, p5):
            p.start()
            self.addCleanup(p.stop)
        st = state_mod.QtAppState()
        st._app_state_file = app_state_file
        return st

    def test_per_save_context_and_isolated_storage(self):
        with tempfile.TemporaryDirectory() as td:
            st = self._make_state(Path(td))
            st.party_context = {"id": "party_a", "name": "Run Alpha"}
            self.assertEqual(st.sticky_note_context(), ("party:party_a", "Run Alpha"))
            st.save_sticky_note("Check LLR tower later")

            st.party_context = {"id": "party_b", "name": "Run Beta"}
            self.assertEqual(st.load_sticky_note(), "")
            st.save_sticky_note("Buy shield in Market")

            st.party_context = {"id": "party_a", "name": "Run Alpha"}
            self.assertEqual(st.load_sticky_note(), "Check LLR tower later")
            st.party_context = {"id": "party_b", "name": "Run Beta"}
            self.assertEqual(st.load_sticky_note(), "Buy shield in Market")

            # Fallback to save_path when no party_context
            st.party_context = None
            st.save_path = str(Path(td) / "slot_02" / "progress.sav")
            key, lbl = st.sticky_note_context()
            self.assertTrue(key.startswith("save:"))
            self.assertEqual(lbl, "slot_02")

    def test_opacity_sync_and_independent_override(self):
        with tempfile.TemporaryDirectory() as td:
            st = self._make_state(Path(td))
            st.set_hud_sync_opacity(True)
            st.set_hud_bg_opacity(45)
            self.assertEqual(st.effective_hud_opacity("sticky"), 45)

            st.set_hud_sync_opacity(False)
            st.set_hud_window_opacity("sticky", 70)
            self.assertEqual(st.effective_hud_opacity("sticky"), 70)
            self.assertEqual(st.effective_hud_opacity("main"), 45)

    def test_sticky_hud_switches_notes_and_toggles_lock(self):
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            st = self._make_state(tdp)
            st.party_context = {"id": "p1", "name": "Save One"}
            hud = QtStickyNotesHud(st, FontsQt(), position_file=tdp / "sticky_pos.json")
            self.addCleanup(hud.close)

            hud.canvas.editor.setPlainText("Song of Storms in windmill")
            hud.flush_note()
            self.assertEqual(st.load_sticky_note("party:p1"), "Song of Storms in windmill")

            # Switch save -> clears editor and loads second save independently
            st.party_context = {"id": "p2", "name": "Save Two"}
            hud.sync_save_context()
            self.assertEqual(hud.canvas.text(), "")
            self.assertIn("Save Two", hud.canvas.title_lbl.text())

            hud.canvas.editor.setPlainText("Hookshot in Dampes grave")
            # Switching back auto-flushes dirty text before swapping
            st.party_context = {"id": "p1", "name": "Save One"}
            hud.sync_save_context()
            self.assertEqual(hud.canvas.text(), "Song of Storms in windmill")
            self.assertEqual(st.load_sticky_note("party:p2"), "Hookshot in Dampes grave")

            # Lock toggle disables editing and sets Wayland keyboard mode to None (0)
            hud.canvas.lock_btn.setChecked(True)
            self.assertTrue(hud.canvas.editor.isReadOnly())
            self.assertEqual(hud._layer_keyboard_mode, 0)
            hud.canvas.lock_btn.setChecked(False)
            self.assertFalse(hud.canvas.editor.isReadOnly())
            self.assertEqual(hud._layer_keyboard_mode, 2)


if __name__ == "__main__":
    unittest.main()
