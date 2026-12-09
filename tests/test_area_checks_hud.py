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

    def test_boss_and_miniboss_stages_preserve_or_map_dungeon_area(self):
        self.assertEqual(auto_tracker.banc_to_region("GohmaStage"), "Deku Tree")
        self.assertEqual(auto_tracker.banc_to_region("VolvagiaStage"), "Fire Temple")
        self.assertEqual(auto_tracker.banc_to_region("GanondorfStage"), "Ganon's Castle")
        # Shared miniboss / transition bancs preserve previous known ZONE_LABELS area
        area_stalfos, _ = auto_tracker.resolve_current_area(
            {auto_tracker.CURRENT_BANC_STR_HASH: "StalfosStage"},
            prev_area="Forest Temple",
        )
        self.assertEqual(area_stalfos, "Forest Temple")
        area_trans, _ = auto_tracker.resolve_current_area(
            {auto_tracker.CURRENT_BANC_STR_HASH: "Dm_SY_BancChange_01"},
            prev_area="Water Temple",
        )
        self.assertEqual(area_trans, "Water Temple")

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
        area_fade, _ = auto_tracker.resolve_current_area(
            {
                auto_tracker.CURRENT_BANC_STR_HASH: "HyruleField_Child",
                auto_tracker.CURRENT_BGM_STR_HASH: "",
            },
            prev_area="Lon Lon Ranch",
        )
        self.assertEqual(area_fade, "Lon Lon Ranch")

        area_deku_bgm, _ = auto_tracker.resolve_current_area(
            {
                auto_tracker.CURRENT_BANC_STR_HASH: "HyruleField_Child",
                auto_tracker.CURRENT_BGM_STR_HASH: "BGM_Common_DekuTree",
            },
            prev_area="Lon Lon Ranch",
        )
        self.assertEqual(area_deku_bgm, "Lon Lon Ranch")

        area_grotto, _ = auto_tracker.resolve_current_area(
            {
                auto_tracker.CURRENT_BANC_STR_HASH: "HyruleField_Child",
                auto_tracker.CURRENT_BGM_STR_HASH: "BGM_Grotto",
            },
            prev_area="Lon Lon Ranch",
        )
        self.assertEqual(area_grotto, "Lon Lon Ranch")

        area_hf_grotto, _ = auto_tracker.resolve_current_area(
            {
                auto_tracker.CURRENT_BANC_STR_HASH: "HyruleField_Child",
                auto_tracker.CURRENT_BGM_STR_HASH: "BGM_Grotto",
            },
            prev_area="Hyrule Field",
        )
        self.assertEqual(area_hf_grotto, "Hyrule Field")

        area_exit, _ = auto_tracker.resolve_current_area(
            {
                auto_tracker.CURRENT_BANC_STR_HASH: "HyruleField_Child",
                auto_tracker.CURRENT_BGM_STR_HASH: "BGM_HyruleField",
            },
            prev_area="Lon Lon Ranch",
        )
        self.assertEqual(area_exit, "Hyrule Field")

    def test_parse_vectors_and_3d_subarea_resolution_for_llr_grotto_lake_hylia_and_tot(self):
        esz = live_memory.VECTOR3_ENTRY_SIZE
        voff = live_memory.VECTOR3_VAL_OFFSET
        entries = bytearray(2 * esz)
        struct.pack_into("<fff", entries, 0 * esz + voff, 0.0, 0.0, 1.0)
        struct.pack_into("<fff", entries, 1 * esz + voff, -50.48, 132.66, 301.80)
        table = struct.pack(
            "<IIII",
            live_memory.VECTOR3_PROBE,
            0,
            auto_tracker.PLAYER_CURRENT_POS_VEC_HASH,
            1,
        )
        parsed = live_memory.parse_vectors(table, bytes(entries), 2)
        self.assertAlmostEqual(parsed[auto_tracker.PLAYER_CURRENT_POS_VEC_HASH][0], -50.48, places=2)

        for bgm in ("BGM_HyruleField", "BGM_Battle_Enemy", "BGM_Field_Night", ""):
            area_grotto, _ = auto_tracker.resolve_current_area(
                {
                    auto_tracker.CURRENT_BANC_STR_HASH: "HyruleField_Child",
                    auto_tracker.CURRENT_BGM_STR_HASH: bgm,
                },
                prev_area="",
                vectors_map={auto_tracker.PLAYER_CURRENT_POS_VEC_HASH: (-50.48, 132.66, 301.80)},
            )
            self.assertEqual(area_grotto, "Lon Lon Ranch")

        area_saved_grotto, _ = auto_tracker.resolve_current_area(
            {auto_tracker.CURRENT_BANC_STR_HASH: "HyruleField_Child"},
            prev_area="",
            vectors_map={
                auto_tracker.PLAYER_CURRENT_POS_VEC_HASH: (0.0, 0.0, 0.0),
                auto_tracker.PLAYER_SAVE_POS_VEC_HASH: (-50.31, 132.66, 302.37),
            },
        )
        self.assertEqual(area_saved_grotto, "Lon Lon Ranch")

        area_lh, _ = auto_tracker.resolve_current_area(
            {auto_tracker.CURRENT_BANC_STR_HASH: "HyruleField_Child"},
            vectors_map={auto_tracker.PLAYER_CURRENT_POS_VEC_HASH: (-214.9, 98.0, 449.1)},
        )
        self.assertEqual(area_lh, "Lake Hylia")

        area_hf_arch, _ = auto_tracker.resolve_current_area(
            {auto_tracker.CURRENT_BANC_STR_HASH: "HyruleField_Adult"},
            vectors_map={auto_tracker.PLAYER_CURRENT_POS_VEC_HASH: (-5.7, 146.2, 406.9)},
        )
        self.assertEqual(area_hf_arch, "Hyrule Field")

        area_tot, _ = auto_tracker.resolve_current_area(
            {auto_tracker.CURRENT_BANC_STR_HASH: "Market_Adult"},
            vectors_map={auto_tracker.PLAYER_CURRENT_POS_VEC_HASH: (127.71, 104.87, -32.82)},
        )
        self.assertEqual(area_tot, "Temple of Time")

    def test_overlay_partitions_hyrule_field_lon_lon_ranch_and_lake_hylia(self):
        checks = [
            {"id": "hf1", "region": "Hyrule Field", "name": "HF SE Arch Chest Near LH (adult)"},
            {"id": "llr1", "region": "Hyrule Field", "name": "LLR Grotto Pot 1 (child)"},
            {"id": "lh1", "region": "Hyrule Field", "name": "LH Grotto Chest"},
            {"id": "lh2", "region": "Lake Hylia", "name": "LH Shoot the Sun"},
        ]
        states = {c["id"]: {"completed": False, "access": "available"} for c in checks}
        self.assertEqual(
            game_overlay.overlay_model({}, set(), set(), checks, states, current_area="Hyrule Field")["area_checks"]["total"],
            1,
        )
        self.assertEqual(
            game_overlay.overlay_model({}, set(), set(), checks, states, current_area="Lon Lon Ranch")["area_checks"]["total"],
            1,
        )
        self.assertEqual(
            game_overlay.overlay_model({}, set(), set(), checks, states, current_area="Lake Hylia")["area_checks"]["total"],
            2,
        )

    def test_immediate_age_vs_overall_availability_for_llr_tower_chest(self):
        checks = [
            {"id": "llr_tower", "region": "Hyrule Field", "name": "LLR Tower Chest"},
            {"id": "llr_poh", "region": "Hyrule Field", "name": "LLR Tower Crawlspace PoH (child)"},
            {"id": "llr_gs", "region": "Hyrule Field", "name": "LLR GS Tower"},
            {"id": "llr_done", "region": "Hyrule Field", "name": "LLR Grotto Pot 1 (child)"},
        ]
        states = {
            "llr_tower": {"completed": False, "access": "available", "available_ages": ("adult",)},
            "llr_poh": {"completed": False, "access": "partial", "available_ages": ("child",)},
            "llr_gs": {"completed": False, "access": "partial", "available_ages": ("adult", "child")},
            "llr_done": {"completed": True, "access": "partial", "available_ages": ("child",)},
        }
        m_child = game_overlay.overlay_model(
            {}, set(), set(), checks, states, current_area="Lon Lon Ranch", current_age="child"
        )
        self.assertEqual(
            m_child["area_checks"],
            {
                "area": "Lon Lon Ranch",
                "age": "child",
                "available_now": 2,
                "available": 3,
                "remaining": 3,
                "done": 1,
                "total": 4,
            },
        )
        self.assertEqual(game_overlay.required_other_age(checks[0], states["llr_tower"], "child"), "adult")
        self.assertIsNone(game_overlay.required_other_age(checks[1], states["llr_poh"], "child"))

        m_adult = game_overlay.overlay_model(
            {}, set(), set(), checks, states, current_area="Lon Lon Ranch", current_age="adult"
        )
        self.assertEqual(
            m_adult["area_checks"],
            {
                "area": "Lon Lon Ranch",
                "age": "adult",
                "available_now": 2,
                "available": 3,
                "remaining": 3,
                "done": 1,
                "total": 4,
            },
        )
        self.assertIsNone(game_overlay.required_other_age(checks[0], states["llr_tower"], "adult"))
        self.assertEqual(game_overlay.required_other_age(checks[1], states["llr_poh"], "adult"), "child")

        if QApplication is not None:
            from PySide6.QtGui import QImage
            from oot_rando.gui_qt.game_overlay_qt import _AreaChecksCanvas

            _app = QApplication.instance() or QApplication([])
            canvas = _AreaChecksCanvas()
            h_two_row = canvas.height()
            canvas.set_data(m_child, 1.0, [])
            self.assertGreater(canvas.height(), h_two_row)
            img = QImage(canvas.size(), QImage.Format.Format_ARGB32_Premultiplied)
            canvas.render(img)

    @unittest.skipIf(QApplication is None, "PySide6 not installed")
    def test_flyout_scope_option_toggle_and_dialog_rollback(self):
        from oot_rando.gui_qt.overlay_options_dialog_qt import OverlayOptionsDialog
        from oot_rando.gui_qt.state import QtAppState

        _app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            with mock.patch("oot_rando.gui_qt.state.STATE", tmp_path):
                state = QtAppState()
                self.assertFalse(state.hud_flyout_current_area_only)
                dlg = OverlayOptionsDialog(state)
                try:
                    dlg.flyout_scope_combo.setCurrentIndex(1)
                    self.assertTrue(state.hud_flyout_current_area_only)
                    dlg.reject()
                    self.assertFalse(state.hud_flyout_current_area_only)
                finally:
                    dlg.close()

    def test_remapped_2026_shown_regions_match_unmapped_current_area(self):
        checks = [
            {"id": "dc_poh", "region": "Evil Desert Colossus", "name": "Colossus Freestanding PoH"},
            {"id": "dc_gs", "region": "Evil Desert Colossus", "name": "Colossus GS Adult"},
            {"id": "mkt_shop", "region": "Hyrule Castle Town", "name": "Market Bazaar Item 1"},
            {"id": "dt_compass", "region": "Great Deku Tree", "name": "Deku Tree Compass Chest"},
        ]
        states = {
            "dc_poh": {"completed": False, "access": "available", "available_ages": ("adult",)},
            "dc_gs": {"completed": True, "access": "available", "available_ages": ("adult", "child")},
            "mkt_shop": {"completed": False, "access": "available", "available_ages": ("child", "adult")},
            "dt_compass": {"completed": False, "access": "available", "available_ages": ("child",)},
        }
        m_dc = game_overlay.overlay_model(
            {}, set(), set(), checks, states, current_area="Desert Colossus", current_age="adult"
        )
        self.assertEqual(
            m_dc["area_checks"],
            {
                "area": "Desert Colossus",
                "age": "adult",
                "available_now": 1,
                "available": 1,
                "remaining": 1,
                "done": 1,
                "total": 2,
            },
        )
        m_mkt = game_overlay.overlay_model(
            {}, set(), set(), checks, states, current_area="Market", current_age="adult"
        )
        self.assertEqual(m_mkt["area_checks"]["available_now"], 1)
        self.assertEqual(m_mkt["area_checks"]["total"], 1)
        m_dt = game_overlay.overlay_model(
            {}, set(), set(), checks, states, current_area="Deku Tree", current_age="adult"
        )
        self.assertEqual(m_dt["area_checks"]["available_now"], 0)
        self.assertEqual(m_dt["area_checks"]["available"], 1)
        self.assertEqual(m_dt["area_checks"]["total"], 1)

    def test_starting_tunics_and_logic_upgrader_fire_temple_and_group_caps(self):
        from oot_rando.logic import rando_options
        from oot_rando.logic.rules import Logic
        from oot_rando.logic.world import World
        from oot_rando.randomizer.full_randomizer import starting_actors
        from oot_rando.randomizer.randomizer_core import starting_pouch_items
        from oot_rando.tracker.logic_upgrader import upgrade_tracker_logic

        self.assertIn("Goron Tunic", rando_options.STARTABLE_ITEMS)
        self.assertIn("Zora Tunic", rando_options.STARTABLE_ITEMS)
        validated = rando_options.validate({"start_inventory_from_pool": {"Goron Tunic": 1, "Zora Tunic": 1}})
        self.assertEqual(validated["start_inventory_from_pool"], {"Goron Tunic": 1, "Zora Tunic": 1})
        s_actors = starting_actors(["Goron Tunic", "Zora Tunic"])
        pouch = starting_pouch_items(
            {
                "starting": [
                    {"item": "Goron Tunic", "actor": s_actors[0]},
                    {"item": "Zora Tunic", "actor": s_actors[1]},
                ]
            }
        )
        self.assertIn("Armor_Adult_Goron", pouch)
        self.assertIn("Armor_Adult_Zora", pouch)

        # Verify legacy 0.12.23 Fire Temple 'area' pots/hearts upgrade to room rules (NOT Near Boss Chest!)
        w = World()
        lg = Logic(w, rando_options.ap_settings(rando_options.defaults(), True))
        lg.virtual = {
            "Remake|FireTemple#pots#13720": ["Fire Temple Near Boss Chest", "Fire Temple Big Lava Room Pot 1"],
            "Remake|FireTemple#free#10973": ["Fire Temple Near Boss Chest", "Fire Temple Megaton Hammer Chest"],
            "Remake|FireTemple#gs#1": ["Fire Temple GS Song of Time Room", "Fire Temple GS Scarecrow Top"],
            "Remake|FireTemple#gs#2": ["Fire Temple GS Song of Time Room", "Fire Temple GS Scarecrow Top"],
        }
        checks_list = [
            {"id": "FireTemple#pots#13720", "name": "FiT Big Lava Room Pot 1", "region": "Fire Temple"},
            {"id": "FireTemple#free#10973", "name": "FiT Fire Wall Chase Heart 1", "region": "Fire Temple"},
            {"id": "DodongoCavern#11582649900854566065", "name": "DC Bomb Flower Platform Chest", "region": "Dodongo's Cavern"},
            {"id": "FireTemple#gs#1", "name": "FiT GS Song of Time Room", "region": "Fire Temple"},
            {"id": "FireTemple#gs#2", "name": "FiT GS Mystery Climb", "region": "Fire Temple"},
        ]
        meta = {
            "checks": {
                "FireTemple#pots#13720": {"logic": "area", "location": "Remake|FireTemple#pots#13720"},
                "FireTemple#free#10973": {"logic": "area", "location": "Remake|FireTemple#free#10973"},
                "DodongoCavern#11582649900854566065": {"logic": "junk", "location": "Remake|DodongoCavern#11582649900854566065"},
                "FireTemple#gs#1": {"logic": "group", "location": "Remake|FireTemple#gs#1"},
                "FireTemple#gs#2": {"logic": "group", "location": "Remake|FireTemple#gs#2"},
            }
        }
        stats = upgrade_tracker_logic(checks_list, meta, lg)
        self.assertEqual(stats["area_upgraded"], 2)
        self.assertEqual(stats["junk_upgraded"], 1)
        self.assertEqual(lg.virtual["Remake|FireTemple#pots#13720"], ["Fire Temple Big Lava Room Pot 1"])
        self.assertEqual(lg.virtual["Remake|FireTemple#free#10973"], ["Region|Fire Temple Upper"])
        self.assertEqual(
            lg.virtual["Remake|DodongoCavern#11582649900854566065"],
            ["Dodongos Cavern Bomb Flower Platform Chest"],
        )
        # Direct 1-to-1 pin + bijection elimination on sibling GS!
        self.assertEqual(lg.virtual["Remake|FireTemple#gs#1"], ["Fire Temple GS Song of Time Room"])
        self.assertEqual(lg.virtual["Remake|FireTemple#gs#2"], ["Fire Temple GS Scarecrow Top"])

        # Verify group_cap prevents Area HUD overcounting partially-open bijection groups
        g_checks = [
            {"id": "g1", "region": "Bottom of the Well"},
            {"id": "g2", "region": "Bottom of the Well"},
            {"id": "g3", "region": "Bottom of the Well"},
        ]
        g_states = {
            "g1": {"completed": False, "access": "partial", "group_key": "Well#grp1", "group_cap": 1},
            "g2": {"completed": False, "access": "partial", "group_key": "Well#grp1", "group_cap": 1},
            "g3": {"completed": False, "access": "partial", "group_key": "Well#grp1", "group_cap": 1},
        }
        m_well = game_overlay.overlay_model({}, set(), set(), g_checks, g_states, current_area="Bottom of the Well", current_age="child")
        self.assertEqual(m_well["area_checks"]["available"], 1)
        self.assertEqual(m_well["area_checks"]["available_now"], 1)


if __name__ == "__main__":
    unittest.main()
