"""Comprehensive unit & integration tests for PR 4 tracker, overlay, and Qt GUI fixes."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import _src_path  # noqa: F401

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from oot_rando.gui_qt import state as state_mod
from oot_rando.gui_qt.multiworld_page_qt import MultiworldPageQt
from oot_rando.gui_qt.new_seed_page_qt import NewSeedPageQt, SETTING_GROUPS
from oot_rando.gui_qt.overlay_options_dialog_qt import OverlayOptionsDialog
from oot_rando.gui_qt.starting_items_dialog_qt import StartingItemsDialog
from oot_rando.gui_qt.theme_qt import FontsQt
from oot_rando.gui_qt.tracker_page_qt import TrackerPageQt, check_matches_search, effective_check_area
from oot_rando.logic.world import World
from oot_rando.patching.key_adapter import ring_item, small_key_item
from oot_rando.tracker import auto_tracker, game_overlay
from oot_rando.tracker.auto_tracker import (
    TrackerSession,
    _GOT_BLUE_FIRE_BOOL,
    _STONE_OF_FIRE_COMPLETE_VAL,
    _STONE_OF_FIRE_QUEST_ENUM,
    _resolve_shop_ware_label,
    _sanitize_seed_graph,
)
from oot_rando.tracker.party_save_data import clear_save_summary_cache, summarize_party_save


class TestPr4TrackerOverlayAndQt(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication([])

    def _make_state(self, tmpdir: Path) -> state_mod.QtAppState:
        p1 = mock.patch.object(state_mod, "state_dir", return_value=tmpdir)
        p2 = mock.patch.object(state_mod, "STATE", tmpdir)
        p3 = mock.patch.object(state_mod.QtAppState, "read_app_state", return_value={})
        p4 = mock.patch.object(state_mod.QtAppState, "write_app_state", return_value=None)
        p5 = mock.patch.object(state_mod.QtAppState, "auto_detect_missing_paths", return_value=None)
        for p in (p1, p2, p3, p4, p5):
            p.start()
            self.addCleanup(p.stop)
        return state_mod.QtAppState()

    def test_overlay_theme_presets_custom_hex_and_dialog_rollback(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            st = self._make_state(Path(td))
            self.assertEqual(st.hud_theme_preset, "default")
            self.assertEqual(
                (st.hud_theme_bg_color, st.hud_theme_border_color, st.hud_theme_accent_color, st.hud_theme_text_color),
                state_mod.OVERLAY_THEME_PRESETS["default"],
            )

            dlg = OverlayOptionsDialog(st)
            self.addCleanup(dlg.close)

            # Selecting Twilight preset updates all 4 theme channels immediately
            dlg._preset_btns["twilight"].click()
            self.assertEqual(st.hud_theme_preset, "twilight")
            self.assertEqual(st.hud_theme_accent_color, state_mod.OVERLAY_THEME_PRESETS["twilight"][2])

            # Editing accent hex switches preset to "custom"
            dlg._color_inputs["accent"].setText("#12AB34")
            dlg._on_hex_edited("accent", "#12AB34")
            self.assertEqual(st.hud_theme_preset, "custom")
            self.assertEqual(st.hud_theme_accent_color, "#12ab34")

            # Reject rolls back both preset and custom hex colors
            dlg.reject()
            self.assertEqual(st.hud_theme_preset, "default")
            self.assertEqual(
                (st.hud_theme_bg_color, st.hud_theme_border_color, st.hud_theme_accent_color, st.hud_theme_text_color),
                state_mod.OVERLAY_THEME_PRESETS["default"],
            )

    def test_keyring_self_lock_strip_soul_preservation_and_bundle_registration(self) -> None:
        data = World()
        forest_sk = small_key_item("ForestTemple")
        fire_sk = small_key_item("FireTemple")
        graph = {
            "settings": {},
            "exits": [["Forest Temple Lobby", "Forest Temple NW Outdoors", [forest_sk, "Soul (Stalfos)"]]],
            "locations": {
                "Forest Temple First Room Chest": [forest_sk, "Soul (Stalfos)", "Unknown_Future_Item_XYZ"],
                "Fire Temple Flare Dancer Chest": [fire_sk],
                "Fake Removed Location": [forest_sk],
            },
            "virtual": {
                "Remake|Forest#1": [
                    "Adult|Forest Temple First Room Chest",
                    "Region|Forest Temple Lobby",
                    "Souls|Soul (Stalfos)",
                    "Adult|Nonexistent Location",
                ]
            },
        }
        # Only ForestTemple is in active_ring_sk -> Forest SK stripped from locations (kept on exits!),
        # Soul (Stalfos) preserved, Fire SK preserved, Region| preserved, unknown items/locs dropped.
        exits, clean_locs, clean_virt = _sanitize_seed_graph(data, graph, {forest_sk})
        self.assertEqual(
            exits,
            {("Forest Temple Lobby", "Forest Temple NW Outdoors"): {forest_sk, "Soul (Stalfos)"}},
        )
        self.assertEqual(clean_locs["Forest Temple First Room Chest"], ["Soul (Stalfos)"])
        self.assertEqual(clean_locs["Fire Temple Flare Dancer Chest"], [fire_sk])
        self.assertNotIn("Fake Removed Location", clean_locs)
        self.assertEqual(
            clean_virt["Remake|Forest#1"],
            ["Adult|Forest Temple First Room Chest", "Region|Forest Temple Lobby", "Souls|Soul (Stalfos)"],
        )

        # Verify TrackerSession._get_logic() registers keyring bundles on Logic
        fake_manifest = {"seed_id": "s_ring", "tracking": True, "settings": {"key_rings": "all"}}
        fake_catalogue = {"checks": []}
        with tempfile.TemporaryDirectory() as tmp:
            sdir = Path(tmp)
            (sdir / "tracking.json").write_text(
                json.dumps({"seed_marker": 123, "inventory": [], "checks": {}, "logic": graph}),
                encoding="utf-8",
            )
            with mock.patch("oot_rando.tracker.auto_tracker.read_artifact", return_value=(fake_manifest, fake_catalogue)):
                sess = TrackerSession(sdir, slot="slot_00", save_path="", manual_directory=sdir / "m")
                logic = sess._get_logic()
                self.assertIsNotNone(logic)
                self.assertEqual(logic.bundles[ring_item("ForestTemple")], (forest_sk, 5))

    def test_fixed_items_strips_age_prefix_on_shuffled_shops_and_keeps_unshuffled_shelves(self) -> None:
        data = World()

        class _DummyLogic:
            def __init__(self, locs, virt):
                self._locs = locs
                self.virtual = virt

            def location_names(self):
                return self._locs

        # KF Shop Item 1 is a vanilla Shop location ("Buy Deku Shield")
        logic_shuffled = _DummyLogic(
            ["KF Shop Item 1", "KF Shop Item 2", "Master Sword Pedestal"],
            {
                "Remake|KokiriForest#shop#1": ["Child|KF Shop Item 1"],
                "Remake|KokiriForest#shop#2": ["Child|KF Shop Item 2"],
                "Remake|KokiriForest#area_fallback": ["Child|Master Sword Pedestal"],
            },
        )
        checks_meta = {
            "KokiriForest#shop#1": {"logic": "exact", "location": "Remake|KokiriForest#shop#1", "item": "Bow"},
            "KokiriForest#shop#2": {
                "logic": "exact",
                "location": "Remake|KokiriForest#shop#2",
                "item": "Buy Deku Nut (5)",
                "randomized": False,
            },
            "KokiriForest#area_fallback": {"logic": "area", "location": "Remake|KokiriForest#area_fallback", "item": "Bombs (5)"},
        }
        fixed = TrackerSession.fixed_items(
            data,
            logic_shuffled,
            unshuffled_ids={"KokiriForest#shop#2"},
            checks_meta=checks_meta,
        )
        # Shuffled Child|KF Shop Item 1 must NOT be granted free!
        self.assertNotIn("KF Shop Item 1", fixed)
        # Unshuffled KF Shop Item 2 and area-fallback Master Sword Pedestal keep their vanilla items
        self.assertIn("KF Shop Item 2", fixed)
        self.assertEqual(fixed.get("Master Sword Pedestal"), "Time Travel")

    def test_remake_shop_soldout_gates_and_shop_ware_label_fallback(self) -> None:
        self.assertEqual(_resolve_shop_ware_label("Shop_BombchuBundle_08"), "Bombchus (30)")
        self.assertEqual(_resolve_shop_ware_label("Shop_BombBundle_02"), "Bombs (10)")

        class _OpenLogic:
            referenced = set()
            virtual = {}

            def location_names(self):
                return ["BazaarBomb", "PotionBF"]

            def new_state(self, counts):
                return dict(counts)

            def sweep(self, placements, state):
                return state, {"BazaarBomb", "PotionBF"}, {}

        session = object.__new__(TrackerSession)
        session._soul_reasons = {}
        session._get_logic = lambda: _OpenLogic()
        session.observed_inventory = lambda snap, meta: (auto_tracker.Counter(), set())
        session.manifest = {}
        metadata = {
            "checks": {
                "Market#shop#Shop_BombBundle_01#4": {"logic": "exact", "location": "BazaarBomb"},
                "Market#shop#Shop_Bottle_BlueFire#4": {"logic": "exact", "location": "PotionBF"},
            }
        }
        # Before DC cleared and before Blue Fire obtained -> both gated to 'blocked'
        res_locked = session._availability({"bool": {1: True}, "int": {}, "enum": {}}, metadata)
        self.assertEqual(res_locked["Market#shop#Shop_BombBundle_01#4"], "blocked")
        self.assertEqual(res_locked["Market#shop#Shop_Bottle_BlueFire#4"], "blocked")

        # After DC cleared and Blue Fire obtained -> both 'available'
        res_open = session._availability(
            {
                "bool": {1: True, _GOT_BLUE_FIRE_BOOL: True},
                "int": {},
                "enum": {_STONE_OF_FIRE_QUEST_ENUM: _STONE_OF_FIRE_COMPLETE_VAL},
            },
            metadata,
        )
        self.assertEqual(res_open["Market#shop#Shop_BombBundle_01#4"], "available")
        self.assertEqual(res_open["Market#shop#Shop_Bottle_BlueFire#4"], "available")

    def test_minor_repeatable_bool64_promotion_persists_and_clears_on_wipe(self) -> None:
        fake_manifest = {"seed_id": "seed_minor", "tracking": True, "settings": {}}
        minor_gid = "KokiriForest#pots#555001"
        major_gid = "KokiriForest#pots#555002"
        fake_catalogue = {
            "checks": [
                {"id": minor_gid, "name": "KF Pot 1", "region": "Kokiri Forest"},
                {"id": major_gid, "name": "KF Pot 2", "region": "Kokiri Forest"},
            ]
        }
        tracking = {
            "seed_marker": 999,
            "inventory": [],
            "checks": {
                minor_gid: {
                    "item": "Bombs (5)",
                    "actor": "Obj_Rando_Item_Bomb_05",
                    "collection": {"type": "bool", "hash": "7001"},
                },
                major_gid: {
                    "item": "Progressive Hookshot",
                    "actor": "Obj_Rando_Item_Hookshot",
                    "collection": {"type": "bool", "hash": "7002"},
                },
            },
        }
        with tempfile.TemporaryDirectory() as tmp:
            sdir = Path(tmp)
            (sdir / "tracking.json").write_text(json.dumps(tracking), encoding="utf-8")
            sav = sdir / "slot_01" / "progress.sav"
            sav.parent.mkdir(parents=True, exist_ok=True)
            sav.write_bytes(b"sav")
            mdir = sdir / "manual"

            with mock.patch("oot_rando.tracker.auto_tracker.read_artifact", return_value=(fake_manifest, fake_catalogue)):
                sess = TrackerSession(sdir, slot="slot_01", save_path=str(sav), manual_directory=mdir)

                # Room-scoped bool64 fires for both pots while bool 7001/7002 stay False:
                # minor Bombs (5) promotes & persists; major Hookshot is NOT promoted via bool64!
                snap_room = {
                    "bool": {999: True, 7001: False, 7002: False},
                    "bool64": {555001: True, 555002: True},
                    "bool64_complete": True,
                    "int": {},
                    "enum": {},
                    "strings": {},
                    "sha256": "s1",
                    "mtime_ns": 100,
                }
                with mock.patch("oot_rando.tracker.auto_tracker.load_snapshot", side_effect=lambda _p: {k: (dict(v) if isinstance(v, dict) else v) for k, v in snap_room.items()}):
                    sess.refresh()
                self.assertTrue(sess.check_state(minor_gid)["completed"])
                self.assertFalse(sess.check_state(major_gid)["completed"])
                self.assertTrue((mdir / "minor_repeatables.json").is_file())

                # Leaving the room clears bool64 555001 in RAM while another native check (7002) is done -> minor stays completed!
                snap_left_room = {
                    "bool": {999: True, 7001: False, 7002: True},
                    "bool64": {},
                    "bool64_complete": True,
                    "int": {},
                    "enum": {},
                    "strings": {},
                    "sha256": "s2",
                    "mtime_ns": 200,
                }
                with mock.patch("oot_rando.tracker.auto_tracker.load_snapshot", side_effect=lambda _p: {k: (dict(v) if isinstance(v, dict) else v) for k, v in snap_left_room.items()}):
                    sess.refresh()
                self.assertTrue(sess.check_state(minor_gid)["completed"])

                # Fresh wiped save on same slot (no native checks done and no bool64 set) clears persisted minor repeatables
                snap_wiped = {
                    "bool": {999: True, 7001: False, 7002: False},
                    "bool64": {},
                    "bool64_complete": True,
                    "int": {},
                    "enum": {},
                    "strings": {},
                    "sha256": "s3",
                    "mtime_ns": 300,
                }
                with mock.patch("oot_rando.tracker.auto_tracker.load_snapshot", side_effect=lambda _p: {k: (dict(v) if isinstance(v, dict) else v) for k, v in snap_wiped.items()}):
                    sess.refresh()
                self.assertFalse(sess.check_state(minor_gid)["completed"])

    def test_unshuffled_exclusion_and_tracker_page_toggle_and_abbreviation_search(self) -> None:
        # Abbreviation search
        self.assertTrue(check_matches_search("llr poh", "LLR Tower Crawlspace PoH", "Lon Lon Ranch"))
        self.assertTrue(check_matches_search("botw gs", "BotW West Inner Room GS", "Bottom of the Well"))
        self.assertTrue(check_matches_search("sfm", "Wolfos Grotto Chest", "Sacred Forest Meadow"))
        self.assertEqual(
            effective_check_area({"id": "HyruleField#1", "region": "Hyrule Field", "name": "LLR Talons Chickens"}),
            "Lon Lon Ranch",
        )

        checks = [
            {"id": "c_shuf", "name": "KF Midos Top Left Chest", "region": "Kokiri Forest", "randomized": True},
            {"id": "c_unshuf", "name": "KF Shop Item 1", "region": "Kokiri Forest", "randomized": False},
        ]
        states = {
            "c_shuf": {"completed": True, "access": "available"},
            "c_unshuf": {"completed": True, "access": "available"},
        }
        ov = game_overlay.overlay_model({}, set(), set(), checks, states, current_area="Kokiri Forest")
        self.assertEqual((ov["done"], ov["total"]), (1, 1))
        self.assertEqual((ov["area_checks"]["done"], ov["area_checks"]["total"]), (1, 1))

        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            st = self._make_state(base / "state")
            seed_dir = base / "seed"
            seed_dir.mkdir(parents=True)
            manifest = {"seed_id": "s_unshuf", "tracking": True, "settings": {}}
            catalogue = {"checks": checks}
            (seed_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            (seed_dir / "checks.json").write_text(json.dumps(catalogue), encoding="utf-8")
            tracking = {
                "seed_marker": 444,
                "inventory": [],
                "checks": {
                    "c_shuf": {"item": "Bow", "collection": {"type": "bool", "hash": "11"}},
                    "c_unshuf": {"item": "Buy Deku Shield", "randomized": False, "collection": {"type": "bool", "hash": "12"}},
                },
            }
            (seed_dir / "tracking.json").write_text(json.dumps(tracking), encoding="utf-8")
            saves_dir = base / "saves"
            (saves_dir / "slot_00").mkdir(parents=True)
            (saves_dir / "slot_00" / "progress.sav").write_bytes(b"sav")
            fake_snap = {
                "bool": {444: True, 11: True, 12: True},
                "bool64": {},
                "bool64_complete": True,
                "int": {},
                "enum": {},
                "strings": {},
                "sha256": "u1",
                "mtime_ns": 500,
            }
            clear_save_summary_cache()
            with mock.patch("oot_rando.tracker.party_save_data.load_snapshot", return_value=fake_snap):
                card = summarize_party_save(seed_dir, saves_dir)
            self.assertEqual((card["done"], card["total"]), (1, 1))

            page = TrackerPageQt(st, FontsQt(), on_open_setup=lambda: None)
            self.addCleanup(page.close)
            self.assertFalse(page.show_unshuffled_cb.isChecked())
            self.assertEqual(page.keys_tree.columnCount(), 5)
            self.assertIsNotNone(page.trophies_tree)

            with mock.patch("oot_rando.tracker.auto_tracker.read_artifact", return_value=(manifest, catalogue)):
                sess = TrackerSession(seed_dir, slot="slot_00", save_path=str(saves_dir / "slot_00" / "progress.sav"), manual_directory=base / "m")
                with mock.patch("oot_rando.tracker.auto_tracker.load_snapshot", return_value=fake_snap):
                    sess.refresh()
                self.assertEqual((sess.party_card_summary()["done"], sess.party_card_summary()["total"]), (1, 1))
                st.tracker = sess
                page._all_checks = list(sess.checks)
                self.assertEqual(len(page._without_twins()), 1)
                page.show_unshuffled_cb.setChecked(True)
                self.assertEqual(len(page._without_twins()), 2)
                self.assertEqual(page.trophies_tree.topLevelItemCount(), 6)

    def test_new_seed_goal_random_ints_poe_reconcile_multiworld_slot_and_starting_caps(self) -> None:
        # 1. StartingItemsDialog caps
        dlg_items = StartingItemsDialog({"Progressive Wallet": 99, "Heart Container": 99, "Piece of Heart": 99})
        self.addCleanup(dlg_items.close)
        sel = dlg_items.selected_items()
        self.assertEqual(sel["Progressive Wallet"], 2)
        self.assertEqual(sel["Heart Container"], 8)
        self.assertEqual(sel["Piece of Heart"], 36)

        with tempfile.TemporaryDirectory() as td:
            st = self._make_state(Path(td))

            # 2. NewSeedPageQt Goal group, 'random' int combos, and Big Poe reconciliation
            group_names = [g[0] for g in SETTING_GROUPS]
            self.assertIn("Goal", group_names)
            ns_page = NewSeedPageQt(st)
            self.addCleanup(ns_page.close)

            # Selecting 'random' on big_poe_count / big_poe_first_count and ganon_trials must never crash int('random')
            kind_poe1, combo_poe1 = ns_page._option_widgets["big_poe_first_count"]
            self.assertEqual(kind_poe1, "int_or_random")
            idx_rand1 = combo_poe1.findData("random")
            self.assertGreaterEqual(idx_rand1, 0)
            combo_poe1.setCurrentIndex(idx_rand1)
            self.assertEqual(ns_page._full_values["big_poe_first_count"], "random")

            kind_poe, combo_poe = ns_page._option_widgets["big_poe_count"]
            self.assertEqual(kind_poe, "int_or_random")
            idx_rand2 = combo_poe.findData("random")
            self.assertGreaterEqual(idx_rand2, 0)
            combo_poe.setCurrentIndex(idx_rand2)
            self.assertEqual(ns_page._full_values["big_poe_count"], "random")

            # Raising first_count above big_poe_count bumps big_poe_count; lowering big_poe_count lowers first_count
            ns_page._on_option_changed("big_poe_count", 3)
            ns_page._on_option_changed("big_poe_first_count", 5)
            self.assertEqual((ns_page._full_values["big_poe_first_count"], ns_page._full_values["big_poe_count"]), (5, 6))
            ns_page._on_option_changed("big_poe_count", 3)
            self.assertEqual((ns_page._full_values["big_poe_first_count"], ns_page._full_values["big_poe_count"]), (2, 3))

            # Changing ganon_trials to 'random' hides trials row without error
            ns_page._show_setting_group("Goal")
            ns_page._on_option_changed("ganon_trials", "random")
            self.assertEqual(ns_page._full_values["ganon_trials"], "random")
            self.assertFalse(ns_page._setting_rows["trials"]["widget"].isVisible())

            # 3. MultiworldPageQt reads manifest['archipelago']['slot_name']
            mw_page = MultiworldPageQt(
                st,
                get_full_values=lambda: dict(ns_page._full_values),
                get_open_forest=lambda: True,
            )
            self.addCleanup(mw_page.close)
            mw_page.set_seed_manifest({"archipelago": {"slot_name": "LinkSlot42"}})
            self.assertEqual(mw_page.slot_edit.text(), "LinkSlot42")


if __name__ == "__main__":
    unittest.main()
