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

from oot_rando.patching.key_adapter import (
    boss_actor,
    compass_actor,
    dungeon_items,
    got_flag,
    map_actor,
    ring_actor,
)
from oot_rando.patching.soul_adapter import murmur3
from oot_rando.tracker import game_overlay


def _sample_key_rows():
    return [
        {
            "folder": "ForestTemple",
            "dungeon": "Forest Temple",
            "small": {
                "found": murmur3("DungeonInfo.ForestTemple.SmallKeyTotalNum"),
                "held": murmur3("DungeonInfo.ForestTemple.SmallKeyNum"),
                "total": 5,
                "all": False,
                "ring": murmur3("RandoKeyRing.ForestTemple"),
            },
            "boss": {
                "hash": murmur3("DungeonInfo.ForestTemple.IsGetBossKey"),
                "all": False,
            },
        },
        {
            "folder": "FireTemple",
            "dungeon": "Fire Temple",
            "small": {
                "found": murmur3("DungeonInfo.FireTemple.SmallKeyTotalNum"),
                "held": murmur3("DungeonInfo.FireTemple.SmallKeyNum"),
                "total": 8,
                "all": False,
                "ring": None,
            },
            "boss": {
                "hash": murmur3("DungeonInfo.FireTemple.IsGetBossKey"),
                "all": False,
            },
        },
    ]


class GroupedDungeonTrackingTests(unittest.TestCase):
    def test_incremental_keys_vs_keyring_and_boss_key_parity(self):
        rows = _sample_key_rows()
        # Incremental update without keyring
        snap = {
            "int": {murmur3("DungeonInfo.FireTemple.SmallKeyTotalNum"): 3},
            "bool": {murmur3("DungeonInfo.FireTemple.IsGetBossKey"): True},
        }
        items = {r["folder"]: r for r in dungeon_items(rows, snap)}
        self.assertEqual(items["FireTemple"]["small"], (3, 8))
        self.assertFalse(items["FireTemple"]["keyring_enabled"])
        self.assertTrue(items["FireTemple"]["boss"])
        self.assertEqual(items["ForestTemple"]["small"], (0, 5))
        self.assertTrue(items["ForestTemple"]["keyring_enabled"])
        self.assertFalse(items["ForestTemple"]["keyring_collected"])
        self.assertFalse(items["ForestTemple"]["boss"])

        # Picking up Forest keyring marks all 5 small keys collected; boss key stays False unless keyring_give_bk
        snap_ring = {"int": {}, "bool": {murmur3(got_flag(ring_actor("ForestTemple"))): True}}
        items_ring = {r["folder"]: r for r in dungeon_items(rows, snap_ring, options={"keyring_give_bk": False})}
        self.assertEqual(items_ring["ForestTemple"]["small"], (5, 5))
        self.assertTrue(items_ring["ForestTemple"]["keyring_collected"])
        self.assertFalse(items_ring["ForestTemple"]["boss"])

        # With keyring_give_bk enabled, keyring also flags boss key collected
        items_ring_bk = {r["folder"]: r for r in dungeon_items(rows, snap_ring, options={"keyring_give_bk": True})}
        self.assertEqual(items_ring_bk["ForestTemple"]["small"], (5, 5))
        self.assertTrue(items_ring_bk["ForestTemple"]["boss"])

    def test_maps_and_compasses_tracking_and_startwith(self):
        rows = _sample_key_rows()
        snap = {
            "int": {},
            "bool": {
                murmur3("DungeonInfo.InsideTheDekuTree.IsGetMap"): True,
                murmur3(got_flag(compass_actor("InsideTheDekuTree"))): True,
                murmur3(got_flag(map_actor("ForestTemple"))): True,
                murmur3(got_flag(boss_actor("ForestTemple"))): True,
            },
        }
        items = {r["folder"]: r for r in dungeon_items(rows, snap)}
        self.assertTrue(items["InsideTheDekuTree"]["map"])
        self.assertTrue(items["InsideTheDekuTree"]["compass"])
        self.assertTrue(items["InsideTheDekuTree"]["complete"])
        self.assertTrue(items["ForestTemple"]["map"])
        self.assertFalse(items["ForestTemple"]["compass"])
        self.assertTrue(items["ForestTemple"]["boss"])

        # Start-with maps & compasses marks all map dungeons owned
        items_sw = {r["folder"]: r for r in dungeon_items(rows, {"int": {}, "bool": {}}, options={"shuffle_mapcompass": "startwith"})}
        self.assertTrue(items_sw["IceCavern"]["map"])
        self.assertTrue(items_sw["IceCavern"]["compass"])

    def test_overlay_model_includes_grouped_dungeons_and_icons(self):
        names = game_overlay.all_icon_names()
        self.assertIn(game_overlay.SMALL_KEY_ICON, names)
        self.assertIn(game_overlay.MAP_ICON, names)
        self.assertIn(game_overlay.COMPASS_ICON, names)
        d_rows = dungeon_items(_sample_key_rows(), {"int": {}, "bool": {}})
        model = game_overlay.overlay_model({}, set(), set(), [], {}, dungeon_items=d_rows)
        self.assertEqual(len(model["dungeons"]), len(d_rows))
        self.assertEqual(model["dungeons"][0]["abbr"], "DT")

    @unittest.skipIf(QApplication is None, "PySide6 not installed")
    def test_dungeon_placement_mode_embedded_vs_separate_and_rollback(self):
        from oot_rando.gui_qt.game_overlay_qt import QtDungeonHud, _HudCanvas
        from oot_rando.gui_qt.overlay_options_dialog_qt import OverlayOptionsDialog
        from oot_rando.gui_qt.state import QtAppState
        from oot_rando.gui_qt.theme_qt import FontsQt

        _app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            with mock.patch("oot_rando.gui_qt.state.STATE", tmp_path):
                state = QtAppState()
                self.assertEqual(state.hud_dungeon_placement, "embedded")
                d_rows = dungeon_items(_sample_key_rows(), {"int": {}, "bool": {}})
                model = game_overlay.overlay_model({}, set(), set(), [], {}, dungeon_items=d_rows)

                canvas = _HudCanvas()
                canvas.set_data(model, 1.0, [])
                embedded_h = canvas.height()
                canvas.set_dungeon_placement("separate")
                separate_h = canvas.height()
                self.assertLess(separate_h, embedded_h)

                dhud = QtDungeonHud(state, FontsQt(), position_file=tmp_path / "dungeon_pos.json")
                dhud.update_model(model, live_active=True)
                self.assertGreater(dhud.canvas.width(), 150)
                self.assertGreater(dhud.canvas.height(), 32)

                dlg = OverlayOptionsDialog(state)
                try:
                    dlg.dungeon_placement_combo.setCurrentIndex(1)
                    self.assertEqual(state.hud_dungeon_placement, "separate")
                    dlg.reject()
                    self.assertEqual(state.hud_dungeon_placement, "embedded")
                finally:
                    dlg.close()
                    dhud.close()
                    canvas.close()


    @unittest.skipIf(QApplication is None, "PySide6 not installed")
    def test_child_adult_separation_clear_names_scaling_and_autolaunch(self):
        from oot_rando.gui_qt.game_overlay_qt import QtDungeonHud, QtGameHud, _dungeon_is_keyless, _dungeon_sections
        from oot_rando.gui_qt.overlay_options_dialog_qt import OverlayOptionsDialog
        from oot_rando.gui_qt.state import QtAppState
        from oot_rando.gui_qt.theme_qt import FontsQt

        _app = QApplication.instance() or QApplication([])
        d_rows = dungeon_items(_sample_key_rows(), {"int": {}, "bool": {}})
        by_f = {r["folder"]: r for r in d_rows}
        self.assertEqual(by_f["InsideTheDekuTree"]["label"], "Deku")
        self.assertEqual(by_f["InsideTheDekuTree"]["era"], "child")
        self.assertTrue(_dungeon_is_keyless(by_f["InsideTheDekuTree"]))
        self.assertEqual(by_f["ForestTemple"]["label"], "Forest")
        self.assertEqual(by_f["ForestTemple"]["era"], "adult")
        self.assertFalse(_dungeon_is_keyless(by_f["ForestTemple"]))
        secs = _dungeon_sections(d_rows)
        self.assertEqual([s[0] for s in secs], ["CHILD", "ADULT"])

        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            with mock.patch("oot_rando.gui_qt.state.STATE", tmp_path):
                state = QtAppState()
                self.assertFalse(state.hud_auto_launch_with_longshot)
                hud = QtGameHud(state, FontsQt(), position_file=tmp_path / "main_pos.json")
                dhud = QtDungeonHud(state, FontsQt(), position_file=tmp_path / "dung_pos.json")
                try:
                    model = game_overlay.overlay_model({}, set(), set(), [], {}, dungeon_items=d_rows)
                    dhud.update_model(model, live_active=True)
                    # Vertical side strip is taller than wide; horizontal bar is wider than tall
                    self.assertGreater(dhud.canvas.height(), dhud.canvas.width())
                    state.set_hud_dungeon_orientation("horizontal")
                    self.assertGreater(dhud.canvas.width(), dhud.canvas.height())
                    w_before = dhud.canvas.width()
                    hud._step_scale(0.2)
                    self.assertAlmostEqual(dhud.scale_factor, hud.scale_factor, places=2)
                    self.assertGreater(dhud.canvas.width(), w_before)
                    state.set_hud_dungeon_orientation("vertical")
                    dlg = OverlayOptionsDialog(state)
                    try:
                        dlg.auto_launch_cb.setChecked(True)
                        self.assertTrue(state.hud_auto_launch_with_longshot)
                        dlg.dungeon_orientation_combo.setCurrentIndex(1)
                        self.assertEqual(state.hud_dungeon_orientation, "horizontal")
                        dlg.reject()
                        self.assertEqual(state.hud_dungeon_orientation, "vertical")
                        self.assertFalse(state.hud_auto_launch_with_longshot)
                    finally:
                        dlg.close()
                finally:
                    dhud.close()
                    hud.close()

    @unittest.skipIf(QApplication is None, "PySide6 not installed")
    def test_native_monitor_bounds_sanity_check(self):
        from PySide6.QtCore import QRect
        from oot_rando.gui_qt.game_overlay_qt import QtDungeonHud
        from oot_rando.gui_qt.state import QtAppState
        from oot_rando.gui_qt.theme_qt import FontsQt

        class _FakeScreen:
            def name(self): return "DP-1"
            def geometry(self): return QRect(1920, 0, 2560, 1440)
            def availableGeometry(self): return QRect(1920, 0, 2560, 1400)

        _app = QApplication.instance() or QApplication([])
        d_rows = dungeon_items(_sample_key_rows(), {"int": {}, "bool": {}})
        model = game_overlay.overlay_model({}, set(), set(), [], {}, dungeon_items=d_rows)
        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            with mock.patch("oot_rando.gui_qt.state.STATE", tmp_path):
                state = QtAppState()
                state.set_hud_dungeon_orientation("horizontal")
                dhud = QtDungeonHud(state, FontsQt(), position_file=tmp_path / "d_pos.json")
                try:
                    dhud.update_model(model, live_active=True)
                    scr = _FakeScreen()
                    self.assertEqual(dhud._screen_metrics(scr), (2560, 1440, 1920, 0))
                    w, h = dhud._effective_hud_size()
                    # Off-screen right/bottom and negative coords clamp strictly inside native 2560x1440
                    cx, cy = dhud._clamp_local_pos(9999, 9999, scr, pad=8)
                    self.assertLessEqual(cx + w, 2560)
                    self.assertLessEqual(cy + h, 1440)
                    nx, ny = dhud._clamp_local_pos(-500, -500, scr, pad=8)
                    self.assertGreaterEqual(nx, 0)
                    self.assertGreaterEqual(ny, 0)
                finally:
                    dhud.close()

if __name__ == "__main__":
    unittest.main()
