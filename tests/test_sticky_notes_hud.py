import _src_path  # noqa: F401
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QKeyEvent, QMouseEvent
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

    def test_sticky_hud_switches_notes_and_gates_keyboard_focus(self):
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            st = self._make_state(tdp)
            st.party_context = {"id": "p1", "name": "Save One"}
            hud = QtStickyNotesHud(st, FontsQt(), position_file=tdp / "sticky_pos.json")
            self.addCleanup(hud.close)

            # Idle Wayland keyboard mode starts at 0 so mapping never steals focus
            self.assertEqual(hud._layer_keyboard_mode, 0)

            hud.canvas.editor.setPlainText("Song of Storms in windmill")
            hud.flush_note()
            self.assertEqual(st.load_sticky_note("party:p1"), "Song of Storms in windmill")

            # Switch save -> clears editor and loads second save independently
            st.party_context = {"id": "p2", "name": "Save Two"}
            hud.sync_save_context()
            self.assertEqual(hud.canvas.text(), "")
            self.assertIn("Save Two", hud.canvas.title_lbl.text())

            hud.canvas.editor.setPlainText("Hookshot in Dampes grave")
            st.party_context = {"id": "p1", "name": "Save One"}
            hud.sync_save_context()
            self.assertEqual(hud.canvas.text(), "Song of Storms in windmill")
            self.assertEqual(st.load_sticky_note("party:p2"), "Hookshot in Dampes grave")

            # Clicking inside the unlocked editor promotes Wayland keyboard mode to OnDemand (2)
            press_evt = QMouseEvent(
                QEvent.Type.MouseButtonPress,
                QPointF(10, 10),
                QPointF(10, 10),
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            )
            hud._focus_gate.eventFilter(hud.canvas.editor, press_evt)
            self.assertEqual(hud._layer_keyboard_mode, 2)

            # Escape releases keyboard focus back to None (0)
            esc_evt = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier)
            hud._focus_gate.eventFilter(hud.canvas.editor, esc_evt)
            self.assertEqual(hud._layer_keyboard_mode, 0)

            # Lock toggle makes editor read-only and blocks focus gate clicks
            hud.canvas.lock_btn.setChecked(True)
            self.assertTrue(hud.canvas.editor.isReadOnly())
            hud._focus_gate.eventFilter(hud.canvas.editor, press_evt)
            self.assertEqual(hud._layer_keyboard_mode, 0)
            hud.canvas.lock_btn.setChecked(False)
            self.assertFalse(hud.canvas.editor.isReadOnly())

    def test_non_default_theme_and_focus_gate_ignore_non_overlay_windows(self):
        from PySide6.QtWidgets import QWidget
        from oot_rando.gui_qt import game_overlay_qt as goq

        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            st = self._make_state(tdp)
            st.set_hud_theme("crimson")
            hud = QtStickyNotesHud(st, FontsQt(), position_file=tdp / "sticky_crimson.json")
            self.addCleanup(hud.close)
            self.assertEqual(hud.canvas.theme_bg.name().lower(), "#1f1014")

            non_overlay = QWidget()
            self.addCleanup(non_overlay.close)
            with mock.patch.object(QApplication, "activeWindow", return_value=non_overlay):
                self.assertFalse(goq._is_game_or_overlay_focused())
            with mock.patch.object(QApplication, "activeWindow", return_value=hud):
                self.assertTrue(goq._is_game_or_overlay_focused())


if __name__ == "__main__":
    unittest.main()
