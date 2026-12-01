import _src_path  # noqa: F401
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtWidgets import QApplication
except ImportError:
    QApplication = None

from oot_rando.tracker import auto_tracker, game_overlay


class HealthMagicAndStatsHudTests(unittest.TestCase):
    def test_snapshot_resolves_live_health_and_dynamic_2x_magic(self):
        snap_1x = {
            "bool": {},
            "int": {
                auto_tracker.MAX_LIFE_INT_HASH: 24,
                auto_tracker.CURRENT_LIFE_INT_HASH: 14,
                auto_tracker.CURRENT_MP_INT_HASH: 32,
                0x5E671D92: 1,
            },
        }
        counts, known, _ = auto_tracker.resolve_snapshot_inventory(snap_1x, {"inventory": [], "checks": {}})
        self.assertEqual(counts["Hearts"], 6)
        self.assertEqual(counts["MaxLife"], 24)
        self.assertEqual(counts["CurrentLife"], 14)
        self.assertEqual(counts["Magic Meter"], 1)
        self.assertEqual(counts["CurrentMP"], 32)
        self.assertEqual(counts["MaxMP"], 48)
        self.assertIn("CurrentLife", known)
        self.assertIn("CurrentMP", known)

        m1 = game_overlay.overlay_model(counts, known, set(), [], {})
        self.assertEqual((m1["life"], m1["max_life"]), (14, 24))
        self.assertEqual((m1["magic"], m1["max_magic"], m1["magic_level"]), (32, 48, 1))
        self.assertFalse(m1["double_defense"])

        snap_2x = {
            "bool": {},
            "int": {
                auto_tracker.MAX_LIFE_INT_HASH: 40,
                auto_tracker.CURRENT_LIFE_INT_HASH: 40,
                auto_tracker.CURRENT_MP_INT_HASH: 84,
                0x5F043856: 1,
                0x9A826FAB: 1,
            },
        }
        c2, k2, _ = auto_tracker.resolve_snapshot_inventory(snap_2x, {"inventory": [], "checks": {}})
        m2 = game_overlay.overlay_model(c2, k2, set(), [], {})
        self.assertEqual((m2["magic"], m2["max_magic"], m2["magic_level"]), (84, 96, 2))
        self.assertTrue(m2["double_defense"])

    def test_remake_240_mp_stays_single_magic_and_480_is_double(self):
        snap_1x_remake = {
            "bool": {2972749939: True, 2278180902: False},
            "int": {
                auto_tracker.CURRENT_MP_INT_HASH: 240,
                auto_tracker.MAX_MP_INT_HASH: 240,
            },
        }
        meta = {
            "inventory": [
                {"item": "Magic Meter", "hash": "2972749939", "count": 1},
                {"item": "Magic Meter", "hash": "2278180902", "count": 2},
            ],
            "checks": {},
        }
        c1, k1, _ = auto_tracker.resolve_snapshot_inventory(snap_1x_remake, meta)
        self.assertEqual((c1["Magic Meter"], c1["CurrentMP"], c1["MaxMP"]), (1, 240, 240))
        m1 = game_overlay.overlay_model(c1, k1, set(), [], {})
        self.assertEqual((m1["magic"], m1["max_magic"], m1["magic_level"]), (240, 240, 1))

        snap_2x_remake = {
            "bool": {2972749939: True, 2278180902: True},
            "int": {
                auto_tracker.CURRENT_MP_INT_HASH: 360,
                auto_tracker.MAX_MP_INT_HASH: 480,
            },
        }
        c2, k2, _ = auto_tracker.resolve_snapshot_inventory(snap_2x_remake, meta)
        self.assertEqual((c2["Magic Meter"], c2["CurrentMP"], c2["MaxMP"]), (2, 360, 480))
        m2 = game_overlay.overlay_model(c2, k2, set(), [], {})
        self.assertEqual((m2["magic"], m2["max_magic"], m2["magic_level"]), (360, 480, 2))

    @unittest.skipIf(QApplication is None, "PySide6 not installed")
    def test_stats_hud_placement_and_sync_vs_individual_opacity(self):
        from oot_rando.gui_qt.game_overlay_qt import QtDungeonHud, QtGameHud, QtStatsHud
        from oot_rando.gui_qt.overlay_options_dialog_qt import OverlayOptionsDialog
        from oot_rando.gui_qt.state import QtAppState
        from oot_rando.gui_qt.theme_qt import FontsQt

        _app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            with mock.patch("oot_rando.gui_qt.state.STATE", tmp_path):
                state = QtAppState()
                self.assertTrue(state.hud_sync_opacity)
                self.assertEqual(state.hud_stats_placement, "embedded")
                hud = QtGameHud(state, FontsQt(), position_file=tmp_path / "main.json")
                dhud = QtDungeonHud(state, FontsQt(), position_file=tmp_path / "dung.json")
                shud = QtStatsHud(state, FontsQt(), position_file=tmp_path / "stats.json")
                try:
                    h_emb = hud.canvas.height()
                    state.set_hud_stats_placement("separate")
                    self.assertLess(hud.canvas.height(), h_emb)
                    self.assertEqual(shud.canvas.width(), hud.canvas.width())

                    # Synced opacity updates all three windows together
                    state.set_hud_window_opacity("stats", 55)
                    self.assertEqual(hud.canvas.bg_opacity, 55)
                    self.assertEqual(dhud.canvas.bg_opacity, 55)
                    self.assertEqual(shud.canvas.bg_opacity, 55)

                    # Individual opacity lets each window diverge cleanly
                    state.set_hud_sync_opacity(False)
                    state.set_hud_window_opacity("dungeon", 25)
                    state.set_hud_window_opacity("stats", 80)
                    self.assertEqual(hud.canvas.bg_opacity, 55)
                    self.assertEqual(dhud.canvas.bg_opacity, 25)
                    self.assertEqual(shud.canvas.bg_opacity, 80)

                    # Dialog rollback restores placement and opacity settings
                    dlg = OverlayOptionsDialog(state)
                    try:
                        dlg.stats_placement_combo.setCurrentIndex(0)
                        dlg.sync_opacity_cb.setChecked(True)
                        self.assertEqual(state.hud_stats_placement, "embedded")
                        self.assertTrue(state.hud_sync_opacity)
                        dlg.reject()
                        self.assertEqual(state.hud_stats_placement, "separate")
                        self.assertFalse(state.hud_sync_opacity)
                    finally:
                        dlg.close()
                finally:
                    shud.close()
                    dhud.close()
                    hud.close()


    @unittest.skipIf(QApplication is None, "PySide6 not installed")
    def test_dynamic_hearts_and_horizontal_stats_bar(self):
        from oot_rando.gui_qt.game_overlay_qt import QtStatsHud
        from oot_rando.gui_qt.overlay_options_dialog_qt import OverlayOptionsDialog
        from oot_rando.gui_qt.state import QtAppState
        from oot_rando.gui_qt.theme_qt import FontsQt

        _app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            with mock.patch("oot_rando.gui_qt.state.STATE", tmp_path):
                state = QtAppState()
                self.assertEqual(state.hud_health_style, "hearts")
                self.assertEqual(state.hud_stats_orientation, "vertical")
                shud = QtStatsHud(state, FontsQt(), position_file=tmp_path / "stats_h.json")
                try:
                    m_small = game_overlay.overlay_model({"Hearts": 8, "Magic Meter": 1}, set(), set(), [], {})
                    shud.update_model(m_small, live_active=True)
                    h_8 = shud.canvas.height()
                    m_big = game_overlay.overlay_model({"Hearts": 15, "Magic Meter": 2, "Double Defense": 1}, set(), set(), [], {})
                    shud.update_model(m_big, live_active=True)
                    h_15 = shud.canvas.height()
                    # Dynamic hearts expand from 1 row (<=10) to 2 rows (>10)
                    self.assertGreater(h_15, h_8)
                    # Switching to bar restores single-row height
                    state.set_hud_health_style("bar")
                    self.assertLess(shud.canvas.height(), h_15)
                    # Horizontal bar mode widens and flattens the separate window
                    w_vert = shud.canvas.width()
                    h_vert = shud.canvas.height()
                    state.set_hud_stats_orientation("horizontal")
                    self.assertGreater(shud.canvas.width(), w_vert)
                    self.assertLess(shud.canvas.height(), h_vert)
                    dlg = OverlayOptionsDialog(state)
                    try:
                        dlg.stats_orientation_combo.setCurrentIndex(0)
                        dlg.health_style_combo.setCurrentIndex(0)
                        self.assertEqual(state.hud_stats_orientation, "vertical")
                        self.assertEqual(state.hud_health_style, "hearts")
                        dlg.reject()
                        self.assertEqual(state.hud_stats_orientation, "horizontal")
                        self.assertEqual(state.hud_health_style, "bar")
                    finally:
                        dlg.close()
                finally:
                    shud.close()

if __name__ == "__main__":
    unittest.main()
