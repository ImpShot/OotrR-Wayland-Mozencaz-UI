import _src_path  # noqa: F401
import os
import struct
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtWidgets import QApplication
except ImportError:
    QApplication = None

from oot_rando.tracker import auto_tracker, game_overlay, live_memory


class AreaChecksHudTests(unittest.TestCase):
    def test_parse_strings_reads_current_banc(self):
        esz = live_memory.STRING64_ENTRY_SIZE
        voff = live_memory.STRING64_VAL_OFFSET
        entries = bytearray(2 * esz)
        val = b"HyruleField_Child\x00"
        entries[esz + voff : esz + voff + len(val)] = val
        table = struct.pack("<IIII", 0, 0, live_memory.STRING64_PROBE, 1)
        parsed = live_memory.parse_strings(table, bytes(entries), 2)
        self.assertEqual(parsed[live_memory.STRING64_PROBE], "HyruleField_Child")

    def test_banc_to_region_maps_overworld_dungeons_and_paths(self):
        self.assertEqual(auto_tracker.banc_to_region("HyruleField_Child"), "Hyrule Field")
        self.assertEqual(auto_tracker.banc_to_region("KakarikoVillage/KakarikoVillage_Child"), "Kakariko Village")
        self.assertEqual(auto_tracker.banc_to_region("InsideTheDekuTree"), "Deku Tree")
        self.assertEqual(auto_tracker.banc_to_region("LostWood_Child"), "Lost Woods")
        self.assertEqual(auto_tracker.banc_to_region("HountedWasteland_Adult"), "Haunted Wasteland")
        self.assertEqual(auto_tracker.banc_to_region(""), "")

    def test_overlay_model_computes_current_area_available_and_total(self):
        checks = [
            {"id": "c1", "region": "Hyrule Field"},
            {"id": "c2", "region": "Hyrule Field"},
            {"id": "c3", "region": "Hyrule Field"},
            {"id": "c4", "region": "Hyrule Field"},
            {"id": "k1", "region": "Kokiri Forest"},
        ]
        states = {
            "c1": {"completed": True, "access": "available"},
            "c2": {"completed": False, "access": "available"},
            "c3": {"completed": False, "access": "available"},
            "c4": {"completed": False, "access": "blocked"},
            "k1": {"completed": False, "access": "available"},
        }
        m = game_overlay.overlay_model({}, set(), set(), checks, states, current_area="Hyrule Field")
        ac = m["area_checks"]
        self.assertEqual(ac, {"area": "Hyrule Field", "available": 2, "remaining": 3, "done": 1, "total": 4})

    @unittest.skipIf(QApplication is None, "PySide6 not installed")
    def test_area_hud_opacity_and_dialog_rollback(self):
        from oot_rando.gui_qt.game_overlay_qt import QtAreaChecksHud
        from oot_rando.gui_qt.overlay_options_dialog_qt import OverlayOptionsDialog
        from oot_rando.gui_qt.state import QtAppState
        from oot_rando.gui_qt.theme_qt import FontsQt

        _app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            with mock.patch("oot_rando.gui_qt.state.STATE", tmp_path):
                state = QtAppState()
                self.assertFalse(state.hud_show_area_checks)
                ahud = QtAreaChecksHud(state, FontsQt(), position_file=tmp_path / "area.json")
                try:
                    state.set_hud_bg_opacity(40)
                    self.assertEqual(ahud.canvas.bg_opacity, 40)
                    state.set_hud_sync_opacity(False)
                    state.set_hud_window_opacity("area", 70)
                    self.assertEqual(ahud.canvas.bg_opacity, 70)
                    self.assertEqual(state.hud_bg_opacity, 40)
                    dlg = OverlayOptionsDialog(state)
                    try:
                        dlg.area_checks_cb.setChecked(True)
                        self.assertTrue(state.hud_show_area_checks)
                        dlg.reject()
                        self.assertFalse(state.hud_show_area_checks)
                    finally:
                        dlg.close()
                finally:
                    ahud.close()


    def test_overlay_model_counts_partial_area_checks_as_available(self):
        checks = [
            {"id": "m1", "region": "Market"},
            {"id": "m2", "region": "Market"},
            {"id": "m3", "region": "Market"},
            {"id": "m4", "region": "Market"},
        ]
        states = {
            "m1": {"completed": True, "access": "available"},
            "m2": {"completed": False, "access": "available"},
            "m3": {"completed": False, "access": "partial"},
            "m4": {"completed": False, "access": "blocked"},
        }
        m = game_overlay.overlay_model({}, set(), set(), checks, states, current_area="Market")
        self.assertEqual(
            m["area_checks"],
            {"area": "Market", "available": 2, "remaining": 3, "done": 1, "total": 4},
        )

    def test_resolve_current_area_switches_to_lon_lon_ranch_via_bgm(self):
        area, banc = auto_tracker.resolve_current_area({
            auto_tracker.CURRENT_BANC_STR_HASH: "HyruleField_Child",
            auto_tracker.CURRENT_BGM_STR_HASH: "BGM_LonLonRanch_Child",
        })
        self.assertEqual(area, "Lon Lon Ranch")
        self.assertEqual(banc, "HyruleField_Child")

        area2, _ = auto_tracker.resolve_current_area({
            auto_tracker.CURRENT_BANC_STR_HASH: "HyruleField_Child",
            auto_tracker.CURRENT_BGM_STR_HASH: "BGM_HyruleField",
        })
        self.assertEqual(area2, "Hyrule Field")


    def test_grouped_shop_checks_mark_partial_when_subset_is_reachable(self):
        class _FakeLogic:
            referenced = set()
            virtual = {"Remake|Market#shop#Bazaar": ["Child|Bazaar 1", "Child|Potion 2"]}

            def location_names(self):
                return ["Child|Bazaar 1", "Child|Potion 2"]

            def new_state(self, counts):
                return dict(counts)

            def sweep(self, placements, state):
                # Virtual conjunction is NOT in available because Potion 2 is blocked
                return state, {"Child|Bazaar 1"}, {}

            def accessible(self, state, name):
                return name == "Child|Bazaar 1"

        session = object.__new__(auto_tracker.TrackerSession)
        session._soul_reasons = {}
        session._get_logic = lambda: _FakeLogic()
        session.observed_inventory = lambda snap, meta: (auto_tracker.Counter(), set())
        session.manifest = {}
        metadata = {
            "checks": {
                "shop1": {
                    "logic": "group",
                    "location": "Remake|Market#shop#Bazaar",
                }
            }
        }
        res = session._availability({"bool": {}, "int": {}, "strings": {}}, metadata)
        self.assertEqual(res["shop1"], "partial")


    def test_overlay_lon_lon_ranch_counts_llr_checks_without_affecting_hyrule_field(self):
        checks = [
            {"id": "hf1", "region": "Hyrule Field", "name": "HF Near Market Grotto Chest"},
            {"id": "llr1", "region": "Hyrule Field", "name": "LLR Tower Crawlspace PoH (child)"},
            {"id": "llr2", "region": "Hyrule Field", "name": "LLR Grotto Pot 1 (child)"},
            {"id": "llr3", "region": "Hyrule Field", "name": "LLR GS Tower"},
        ]
        states = {
            "hf1": {"completed": False, "access": "available"},
            "llr1": {"completed": False, "access": "available"},
            "llr2": {"completed": True, "access": "partial"},
            "llr3": {"completed": False, "access": "partial"},
        }
        m_llr = game_overlay.overlay_model({}, set(), set(), checks, states, current_area="Lon Lon Ranch")
        self.assertEqual(
            m_llr["area_checks"],
            {"area": "Lon Lon Ranch", "available": 2, "remaining": 2, "done": 1, "total": 3},
        )
        m_hf = game_overlay.overlay_model({}, set(), set(), checks, states, current_area="Hyrule Field")
        self.assertEqual(
            m_hf["area_checks"],
            {"area": "Hyrule Field", "available": 1, "remaining": 1, "done": 0, "total": 1},
        )

    def test_resolve_current_area_keeps_lon_lon_ranch_in_grotto_and_exits_to_field(self):
        # Brief empty BGM during grotto fade-out keeps Lon Lon Ranch
        area_fade, _ = auto_tracker.resolve_current_area(
            {
                auto_tracker.CURRENT_BANC_STR_HASH: "HyruleField_Child",
                auto_tracker.CURRENT_BGM_STR_HASH: "",
            },
            prev_area="Lon Lon Ranch",
        )
        self.assertEqual(area_fade, "Lon Lon Ranch")

        # Grotto BGM (BGM_Common_DekuTree) keeps Lon Lon Ranch when coming from Lon Lon Ranch
        area_deku_bgm, _ = auto_tracker.resolve_current_area(
            {
                auto_tracker.CURRENT_BANC_STR_HASH: "HyruleField_Child",
                auto_tracker.CURRENT_BGM_STR_HASH: "BGM_Common_DekuTree",
            },
            prev_area="Lon Lon Ranch",
        )
        self.assertEqual(area_deku_bgm, "Lon Lon Ranch")

        # Entering LLR grotto keeps Lon Lon Ranch when coming from Lon Lon Ranch
        area_grotto, _ = auto_tracker.resolve_current_area(
            {
                auto_tracker.CURRENT_BANC_STR_HASH: "HyruleField_Child",
                auto_tracker.CURRENT_BGM_STR_HASH: "BGM_Grotto",
            },
            prev_area="Lon Lon Ranch",
        )
        self.assertEqual(area_grotto, "Lon Lon Ranch")

        # Regular Hyrule Field grotto stays Hyrule Field
        area_hf_grotto, _ = auto_tracker.resolve_current_area(
            {
                auto_tracker.CURRENT_BANC_STR_HASH: "HyruleField_Child",
                auto_tracker.CURRENT_BGM_STR_HASH: "BGM_Grotto",
            },
            prev_area="Hyrule Field",
        )
        self.assertEqual(area_hf_grotto, "Hyrule Field")

        # Leaving LLR back to Hyrule Field switches back
        area_exit, _ = auto_tracker.resolve_current_area(
            {
                auto_tracker.CURRENT_BANC_STR_HASH: "HyruleField_Child",
                auto_tracker.CURRENT_BGM_STR_HASH: "BGM_HyruleField",
            },
            prev_area="Lon Lon Ranch",
        )
        self.assertEqual(area_exit, "Hyrule Field")


if __name__ == "__main__":
    unittest.main()
