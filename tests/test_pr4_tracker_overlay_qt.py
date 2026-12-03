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

    def test_monitor_pinning_wins_over_game_rect_and_survives_sync_visibility(self) -> None:
        from PySide6.QtCore import QRect
        from PySide6.QtGui import QGuiApplication
        from oot_rando.gui_qt import game_overlay_qt

        class _FakeScreen:
            def __init__(self, name: str, x: int, y: int, w: int = 1920, h: int = 1080) -> None:
                self._name = name
                self._rect = QRect(x, y, w, h)

            def name(self) -> str:
                return self._name

            def geometry(self) -> QRect:
                return self._rect

            def availableGeometry(self) -> QRect:
                return self._rect

        scr1 = _FakeScreen("DP-1", 0, 0)
        scr2 = _FakeScreen("HDMI-A-1", 1920, 0)

        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            st = self._make_state(base / "state")
            pos_file = base / "overlay_pos.json"
            aux_file = base / "dungeon_pos.json"
            hud = game_overlay_qt.QtGameHud(st, FontsQt(), position_file=pos_file)
            aux = game_overlay_qt.QtDungeonHud(st, FontsQt(), position_file=aux_file)
            hud.register_aux_hud(aux)
            self.addCleanup(aux.close)
            self.addCleanup(hud.close)

            # Game window sits on DP-1 (0..1920), while user cycles/pins HUD onto HDMI-A-1
            with (
                mock.patch.object(QGuiApplication, "screens", return_value=[scr1, scr2]),
                mock.patch.object(QGuiApplication, "primaryScreen", return_value=scr1),
                mock.patch.object(QGuiApplication, "screenAt", side_effect=lambda pt: scr1 if pt.x() < 1920 else scr2),
                mock.patch.object(game_overlay_qt, "_query_game_window_rect", return_value=(100, 100, 1280, 720)),
                mock.patch.object(game_overlay_qt, "_is_game_or_overlay_focused", return_value=True),
                mock.patch.object(hud, "_game_running_now", return_value=True),
            ):
                # Unpinned: follows game window on DP-1 and does NOT auto-pin _preferred_screen_name
                self.assertIsNone(hud._preferred_screen_name)
                self.assertIs(hud._resolve_target_screen(), scr1)
                hud.enabled = True
                hud._sync_visibility()
                self.assertIsNone(hud._preferred_screen_name)

                # Explicit monitor cycle pins HUD (and slaved aux HUD) to HDMI-A-1
                hud._cycle_screen()
                self.assertEqual(hud._preferred_screen_name, "HDMI-A-1")
                self.assertIs(hud._resolve_target_screen(), scr2)
                self.assertIs(aux._resolve_target_screen(), scr2)

                # Subsequent 500ms visibility ticks keep HDMI-A-1 instead of snapping back to DP-1
                hud._sync_visibility()
                self.assertEqual(hud._preferred_screen_name, "HDMI-A-1")
                self.assertIs(hud._resolve_target_screen(), scr2)

                saved = json.loads(pos_file.read_text(encoding="utf-8"))
                self.assertEqual(saved.get("preferred_screen"), "HDMI-A-1")
                self.assertEqual(saved.get("screen_name"), "HDMI-A-1")

    def test_sub_095_scale_hud_canvas_13_songs_and_embedded_dungeons_no_clipping(self) -> None:
        from PySide6.QtGui import QImage, QPainter
        from oot_rando.gui_qt import game_overlay_qt
        from oot_rando.tracker.dungeon_items import dungeon_items

        key_rows = [
            {"dungeon": "Deku Tree", "folder": "InsideTheDekuTree"},
            {"dungeon": "Dodongo's Cavern", "folder": "DodongoCavern"},
            {"dungeon": "Forest Temple", "folder": "ForestTemple", "small": {"found": 1, "held": 11, "total": 5}, "boss": {"hash": 2}},
            {"dungeon": "Fire Temple", "folder": "FireTemple", "small": {"found": 3, "held": 13, "total": 8}, "boss": {"hash": 4}},
            {"dungeon": "Water Temple", "folder": "WaterTemple", "small": {"found": 5, "held": 15, "total": 6}, "boss": {"hash": 6}},
        ]
        d_rows = dungeon_items(key_rows, {"int": {1: 2, 3: 8, 5: 0}, "bool": {2: True, 4: False, 6: False}})
        model = game_overlay.overlay_model(
            {"Scarecrows Song": 1, "Zeldas Lullaby": 1, "Prelude of Light": 1},
            set(),
            set(),
            [],
            {},
            dungeon_items=d_rows,
        )

        flat_songs, splits = game_overlay_qt._hud_two_split_songs(model["songs"])
        self.assertEqual(len(flat_songs), 13)
        self.assertEqual(flat_songs[-1]["item"], "Scarecrows Song")
        self.assertEqual(splits, {6})

        canvas = game_overlay_qt._HudCanvas()
        self.addCleanup(canvas.close)
        canvas.set_data(model, 0.82, [])

        spec = canvas._logical_draw_spec
        self.assertIsNotNone(spec)
        lw, lh, base_s, ratio = spec
        self.assertAlmostEqual(base_s, 0.95, places=3)
        self.assertAlmostEqual(ratio, 0.82 / 0.95, places=4)
        self.assertEqual(canvas.width(), round(lw * ratio))
        self.assertEqual(canvas.height(), round(lh * ratio))

        # Verify logical width accommodates 2-column embedded dungeons (>= 84px tiles) and 13 songs (>= 14px cells)
        _cell, _gap, pad, _line = canvas._metrics()
        avail_w = lw - 2 * pad
        dgap = max(2, round(3 * base_s))
        self.assertGreaterEqual((avail_w - dgap) // 2, 84)

        drawn_rects = []

        class _RectSpyPainter(QPainter):
            def drawText(self, *args, **kwargs):
                if len(args) >= 3 and isinstance(args[-1], str):
                    drawn_rects.append((args[0], args[-1]))
                return super().drawText(*args, **kwargs)

        img = QImage(canvas.size(), QImage.Format.Format_ARGB32_Premultiplied)
        img.fill(0)
        with mock.patch.object(game_overlay_qt, "QPainter", _RectSpyPainter):
            canvas.render(img)

        sc_rects = [r for r, txt in drawn_rects if txt == "Sc" and hasattr(r, "right") and r.width() >= 14]
        self.assertTrue(sc_rects, "Expected Scarecrows Song ('Sc') cell to be painted")
        # Outlined text translates up to +1px in logical space; logical right edge must stay inside lw
        for r in sc_rects:
            self.assertLessEqual(r.right(), lw + 1.0)

    def test_banc_to_region_dreamworld_boss_stages_and_path_prefixes(self) -> None:
        from oot_rando.game.tracking_metadata import ZONE_LABELS
        from oot_rando.tracker.auto_tracker import banc_to_region

        self.assertEqual(banc_to_region("DreamWorld/EnemyMuseum"), ZONE_LABELS["DreamWorld"])
        self.assertEqual(banc_to_region("BossRushIntervalRoom"), ZONE_LABELS["DreamWorld"])
        self.assertEqual(banc_to_region("StalfosStage"), ZONE_LABELS["DreamWorld"])
        self.assertEqual(banc_to_region("DodongoStage"), ZONE_LABELS["DodongoCavern"])
        self.assertEqual(banc_to_region("DeadHandStage"), ZONE_LABELS["BottomOfTheWell"])
        self.assertEqual(banc_to_region("GerudoThiefStage"), ZONE_LABELS["GerudoFortress"])
        self.assertEqual(banc_to_region("ThievesHideout"), ZONE_LABELS["GerudoFortress"])
        self.assertEqual(banc_to_region("GanonStage"), ZONE_LABELS["InsideGanonCastle"])
        self.assertEqual(banc_to_region("FinalBattleField"), ZONE_LABELS["GanonCastle"])

    def test_resolve_snapshot_inventory_hearts_reconcile_ap_options_and_rutos_letter(self) -> None:
        from oot_rando.tracker import party_save_data
        from oot_rando.tracker.auto_tracker import MAX_LIFE_INT_HASH, _extract_seed_options, resolve_snapshot_inventory

        # 1. Piece of Heart (Treasure Chest Game) + MAX_LIFE_INT_HASH reconciliation
        meta = {
            "inventory": [],
            "checks": {
                "c_poh1": {"item": "Piece of Heart", "collection": {"type": "bool", "hash": "101"}},
                "c_poh2": {"item": "Piece of Heart", "collection": {"type": "bool", "hash": "102"}},
                "c_poh3": {"item": "Piece of Heart", "collection": {"type": "bool", "hash": "103"}},
                "c_tcg": {"item": "Piece of Heart (Treasure Chest Game)", "collection": {"type": "bool", "hash": "104"}},
            },
        }
        # 4 PoHs (= 1 extra heart -> 4 hearts) from checks, while MAX_LIFE_INT_HASH = 28 (7 hearts = 4 extra hearts)
        snap = {
            "bool": {101: True, 102: True, 103: True, 104: True},
            "int": {MAX_LIFE_INT_HASH: 28},
            "enum": {},
            "strings": {},
        }
        counts, known, done = resolve_snapshot_inventory(snap, meta, manifest={})
        self.assertEqual(done, 4)
        self.assertEqual(counts["Piece of Heart"], 4)
        self.assertEqual(counts["Heart Container"], 3)
        self.assertEqual(counts["Hearts"], 7)
        self.assertIn("Heart Container", known)
        self.assertIn("Piece of Heart (Treasure Chest Game)", known)

        # 2. _extract_seed_options & party_save_data._compute_dungeon_items read manifest['archipelago']['options']
        ap_manifest = {
            "archipelago": {
                "options": {
                    "key_rings": "all",
                    "keyring_give_bk": True,
                    "shuffle_mapcompass": "startwith",
                }
            }
        }
        opts = _extract_seed_options(ap_manifest, {})
        self.assertEqual(opts.get("key_rings"), "all")
        self.assertTrue(opts.get("keyring_give_bk"))

        d_meta = {
            "keys": [{"dungeon": "Forest Temple", "folder": "ForestTemple", "small": {"found": 1, "held": 11, "total": 5}, "boss": {"hash": 2}}],
            "checks": {"c_ring": {"item": "Small Key Ring (Forest Temple)", "collection": {"type": "bool", "hash": "55"}}},
        }
        d_items = party_save_data._compute_dungeon_items(d_meta, ap_manifest, {"bool": {55: True}, "int": {}})
        forest = next(d for d in d_items if d.get("folder") == "ForestTemple")
        self.assertTrue(forest["keyring_enabled"])
        self.assertTrue(forest["keyring_collected"])
        self.assertTrue(forest["boss"])

        # 3. F-11 Ruto's Letter substitution guard
        ov_ruto = game_overlay.overlay_model({"Zeldas Letter": 0, "Rutos Letter": 1}, set(), set(), [], {})
        zl_cell = next(c for row in ov_ruto["cells"] for c in row if c["item"] == "Zeldas Letter")
        self.assertEqual(zl_cell["state"], "owned")
        self.assertEqual(zl_cell["label"], "Ruto's Letter")

    def test_seed_loadouts_random_ints_poe_clamp_and_yaml_open_forest_import(self) -> None:
        from oot_rando import native_dialogs
        from oot_rando.seed_loadouts import (
            SeedLoadoutStore,
            coerce_full_options,
            extract_ap_yaml_open_forest,
            loadouts_file_path,
        )

        # 1. coerce_full_options preserves 'random'/'randomized' ints and clamps partial big_poe_count: 3
        coerced_rand, _ = coerce_full_options({"big_poe_count": "randomized", "big_poe_first_count": "random"})
        self.assertEqual(coerced_rand["big_poe_count"], "random")
        self.assertEqual(coerced_rand["big_poe_first_count"], "random")

        coerced_poe3, _ = coerce_full_options({"big_poe_count": 3})
        self.assertEqual(coerced_poe3["big_poe_count"], 3)
        self.assertEqual(coerced_poe3["big_poe_first_count"], 2)

        # 2. extract_ap_yaml_open_forest supports bool, int, open/closed, and single-entry weighted dict
        self.assertIs(extract_ap_yaml_open_forest("game: OoT Remake\nOoT Remake:\n  open_forest: false\n"), False)
        self.assertIs(extract_ap_yaml_open_forest("game: OoT Remake\nOoT Remake:\n  open_forest: 1\n"), True)
        self.assertIs(extract_ap_yaml_open_forest("game: OoT Remake\nOoT Remake:\n  open_forest: closed\n"), False)
        self.assertIs(
            extract_ap_yaml_open_forest("game: OoT Remake\nOoT Remake:\n  open_forest:\n    open: 50\n    closed: 0\n"),
            True,
        )
        self.assertIsNone(extract_ap_yaml_open_forest("game: OoT Remake\nOoT Remake:\n  bridge: open\n"))

        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            # 3. loadouts_file_path accepts .json file path and migrates misnamed *.json directory
            json_target = base / "custom_loadouts.json"
            self.assertEqual(loadouts_file_path(json_target), json_target)
            json_target.mkdir(parents=True)
            (json_target / "seed_loadouts.json").write_text(
                json.dumps({"schema_version": 1, "active": "Race", "loadouts": {"Race": {"open_forest": False, "full": {}}}}),
                encoding="utf-8",
            )
            store = SeedLoadoutStore(json_target)
            self.assertEqual(store.active_name(), "Race")
            self.assertTrue(json_target.is_file())

            # 4. NewSeedPageQt YAML import applies open_forest to checkbox and clamps partial big_poe_count: 3
            st = self._make_state(base / "state")
            ns_page = NewSeedPageQt(st)
            self.addCleanup(ns_page.close)
            self.assertTrue(ns_page._game_cbs["open_forest"].isChecked())

            yaml_path = base / "player.yaml"
            yaml_path.write_text(
                "name: Link\ngame: OoT Remake\nOoT Remake:\n  open_forest: closed\n  big_poe_count: 3\n",
                encoding="utf-8",
            )
            with (
                mock.patch.object(native_dialogs, "ask_open_file", return_value=str(yaml_path)),
                mock.patch("oot_rando.gui_qt.new_seed_page_qt.QMessageBox.information"),
            ):
                ns_page._import_settings_or_yaml_file()
            self.assertFalse(ns_page._game_cbs["open_forest"].isChecked())
            self.assertEqual(ns_page._full_values["big_poe_count"], 3)
            self.assertEqual(ns_page._full_values["big_poe_first_count"], 2)


if __name__ == "__main__":
    unittest.main()
