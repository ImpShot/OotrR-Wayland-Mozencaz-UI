"""Tests for Milestone M3: Dedicated Forging Qt/Tk UI, Tracker, Overlay, and Logic Debugger."""
import _src_path  # noqa: F401
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from oot_rando.catalog import forging
from oot_rando.catalog.hashing import murmur3
from oot_rando.debugger.engine import LogicDebuggerEngine, WorldDebugIndex
from oot_rando.gui_qt.forging_page_qt import (
    ForgingPageQt,
    forging_digest_rows,
    forging_mode,
    forging_mode_label,
    forging_summary_counts,
)
from oot_rando.logic import rando_options
from oot_rando.logic.world import World
from oot_rando.tracker import auto_tracker, game_overlay

FORGING_OPTION_NAMES = (
    "multi_piece_forging",
    "forging_bag_upgrades",
    "forging_scales",
    "forging_core_items",
    "forging_fairy_spells",
    "forging_elemental_arrows",
    "forging_membership_card",
    "forging_cost_tier",
)


class ForgingUiHelpersTests(unittest.TestCase):
    def test_hidden_options_registered_in_qt_and_tk(self):
        from oot_rando.gui import randomizer_gui as tk_gui
        from oot_rando.gui_qt import new_seed_page_qt as qt_new_seed

        for name in FORGING_OPTION_NAMES:
            self.assertIn(name, tk_gui.HIDDEN_OPTIONS, name)
            self.assertIn(name, qt_new_seed.HIDDEN_OPTIONS, name)

    def test_mode_counts_and_digest_rows(self):
        defaults = rando_options.defaults()
        self.assertEqual(forging_mode(defaults), "off")
        self.assertEqual(forging_mode_label(defaults), "Off")
        self.assertEqual(forging_summary_counts(defaults), (0, 0))

        standalone = dict(defaults, **rando_options.standalone_forging_overrides())
        self.assertEqual(forging_mode(standalone), "standalone")
        self.assertEqual(forging_mode_label(standalone), "Standalone (Vanilla World)")
        self.assertEqual(forging_summary_counts(standalone), (30, 84))

        integrated = dict(defaults, multi_piece_forging=True, shuffle_chests=True)
        self.assertEqual(forging_mode(integrated), "integrated")
        self.assertEqual(forging_mode_label(integrated), "Integrated with Randomizer")
        self.assertEqual(forging_summary_counts(integrated), (30, 84))

        medi = forging_digest_rows(integrated, smithy="medigoron")
        big = forging_digest_rows(integrated, smithy="biggoron")
        self.assertEqual(len(medi) + len(big), 30)
        self.assertTrue(all(r["active"] for r in medi + big))

        golden_row = next(r for r in big if r["id"] == "golden_scale")
        self.assertIn("Golden Scale Swim Speed", golden_row["bonus_badges"])
        self.assertIn("Membership Card", golden_row["prereq"])
        self.assertEqual(golden_row["cost"], 500)
        self.assertEqual(golden_row["wallet_badge"], "Adult Wallet (500)")

        bunny_row = next(r for r in big if r["id"] == "adult_bunny_hood")
        self.assertIn("Adult Bunny Hood (+18% Land Speed)", bunny_row["bonus_badges"])

        high_opts = dict(integrated, forging_cost_tier="high", forging_membership_card=False)
        high_big = forging_digest_rows(high_opts, smithy="biggoron")
        golden_high = next(r for r in high_big if r["id"] == "golden_scale")
        self.assertEqual(golden_high["cost"], 800)
        self.assertEqual(golden_high["wallet_badge"], "Giant's Wallet (1000)")
        self.assertNotIn("Membership Card", golden_high["prereq"])


class ForgingQtWidgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])
        cls._tmp_dir = tempfile.TemporaryDirectory()
        cls._prev_data_dir = os.environ.get("OOTR_DATA_DIR")
        os.environ["OOTR_DATA_DIR"] = cls._tmp_dir.name
        from oot_rando.gui_qt import state as qt_state
        cls._orig_state_dir = qt_state.STATE
        cls._orig_archive_dir = qt_state.ARCHIVE
        qt_state.STATE = Path(cls._tmp_dir.name) / "app"
        qt_state.ARCHIVE = Path(cls._tmp_dir.name) / "seeds-uninstalled"

    @classmethod
    def tearDownClass(cls):
        from oot_rando.gui_qt import state as qt_state
        qt_state.STATE = cls._orig_state_dir
        qt_state.ARCHIVE = cls._orig_archive_dir
        if cls._prev_data_dir is None:
            os.environ.pop("OOTR_DATA_DIR", None)
        else:
            os.environ["OOTR_DATA_DIR"] = cls._prev_data_dir
        cls._tmp_dir.cleanup()

    def test_forging_page_modes_counts_and_cta(self):
        from oot_rando.gui_qt.state import QtAppState

        state = QtAppState()
        gen_calls = []
        page = ForgingPageQt(state, on_generate=lambda: gen_calls.append(True))

        self.assertFalse(page.master_cb.isChecked())
        self.assertEqual(page.mode_pill.text(), "Off")
        self.assertIn("0 recipes / 0 components active", page.counts_lbl.text())

        # Enable master toggle -> Integrated (default shuffle_chests=True)
        page.master_cb.setChecked(True)
        self.assertEqual(page.mode_pill.text(), "Integrated with Randomizer")
        self.assertIn("30 recipes / 84 components active", page.counts_lbl.text())
        self.assertEqual(len(page._medigoron_rows) + len(page._biggoron_rows), 30)

        # Switch to Standalone -> applies standalone_forging_overrides
        page.btn_standalone.click()
        self.assertEqual(page.mode_pill.text(), "Standalone (Vanilla World)")
        self.assertTrue(rando_options.is_standalone_forging(state.get_full_options()))
        self.assertFalse(state.get_full_options()["shuffle_chests"])

        # Toggle a category off -> counts update live
        page.category_cbs["forging_scales"].setChecked(False)
        self.assertIn("28 recipes / 78 components active", page.counts_lbl.text())

        # Cost tier high & Membership Card off
        idx_high = page.cost_tier_combo.findData("high")
        page.cost_tier_combo.setCurrentIndex(idx_high)
        self.assertEqual(state.get_full_options()["forging_cost_tier"], "high")
        page.membership_cb.setChecked(False)
        self.assertEqual(page.biggoron_card_badge.text(), "Open (No Membership Card)")

        # Switch back to Integrated
        page.btn_integrated.click()
        self.assertEqual(page.mode_pill.text(), "Integrated with Randomizer")
        self.assertTrue(state.get_full_options()["shuffle_chests"])

        # CTA invokes generation
        page.generate_btn.click()
        self.assertEqual(len(gen_calls), 1)

    def test_bidirectional_sync_with_new_seed_page_and_sidebar_order(self):
        from PySide6.QtGui import QPixmap
        from oot_rando.gui_qt.main_window import RandomizerWindow
        from oot_rando.gui_qt.new_seed_page_qt import NewSeedPageQt
        from oot_rando.gui_qt.sidebar import _NavGlyph
        from oot_rando.gui_qt.state import QtAppState

        state = QtAppState()
        new_seed = NewSeedPageQt(state)
        forging_page = ForgingPageQt(state, on_generate=new_seed._start_generate)

        # Forging -> NewSeedPageQt
        forging_page.btn_standalone.click()
        self.assertTrue(new_seed._full_values["multi_piece_forging"])
        self.assertFalse(new_seed._full_values["shuffle_chests"])

        # NewSeedPageQt -> Forging
        new_seed._apply_preset("ap_defaults")
        self.assertFalse(forging_page.master_cb.isChecked())
        self.assertEqual(forging_page.mode_pill.text(), "Off")

        # Vector glyph renders cleanly
        glyph = _NavGlyph("forging", "#d5a62b")
        pm = QPixmap(28, 22)
        glyph.render(pm)
        self.assertFalse(pm.isNull())

        # RandomizerWindow places 'forging' right after 'newseed'
        win = RandomizerWindow()
        try:
            idx_new = win.sidebar.order.index("newseed")
            self.assertEqual(win.sidebar.order[idx_new + 1], "forging")
            self.assertIn("forging", win._pages)
        finally:
            win._turbo_timer.stop()
            win.close()


class ForgingTrackerOverlayDebuggerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.world = World()
        cls._tmp_dir = tempfile.TemporaryDirectory()
        cls._prev_data_dir = os.environ.get("OOTR_DATA_DIR")
        os.environ["OOTR_DATA_DIR"] = cls._tmp_dir.name
        from oot_rando.gui_qt import state as qt_state
        cls._orig_state_dir = qt_state.STATE
        cls._orig_archive_dir = qt_state.ARCHIVE
        qt_state.STATE = Path(cls._tmp_dir.name) / "app"
        qt_state.ARCHIVE = Path(cls._tmp_dir.name) / "seeds-uninstalled"

    @classmethod
    def tearDownClass(cls):
        from oot_rando.gui_qt import state as qt_state
        qt_state.STATE = cls._orig_state_dir
        qt_state.ARCHIVE = cls._orig_archive_dir
        if cls._prev_data_dir is None:
            os.environ.pop("OOTR_DATA_DIR", None)
        else:
            os.environ["OOTR_DATA_DIR"] = cls._prev_data_dir
        cls._tmp_dir.cleanup()

    def test_sanitize_seed_graph_preserves_forging_components_and_craft_nodes(self):
        graph = {
            "exits": [
                ["Kokiri Forest", "Goron City", ["Reinforced Bomb Lining", "Item_Part_SilverScA", "InvalidToken"]],
            ],
            "locations": {
                "KF Midos Top Left Chest": ["Item_Part_Bow1A", "Stitched Quiver Tube", "InvalidToken"],
                "Craft|silver_scale": ["Tarnished Silver Scale", "Polished Fin Backing"],
            },
            "virtual": {
                "Craft|silver_scale": ["Souls|Tarnished Silver Scale|Item_Part_SilverScB", "Craft|silver_scale"],
                "Remake|TestCheck": ["Craft|silver_scale", "Reinforced Bomb Lining", "Item_Part_GoldScA", "BogusLoc"],
            },
        }
        exits, clean_locs, clean_virtual = auto_tracker._sanitize_seed_graph(self.world, graph, set())

        self.assertEqual(exits[("Kokiri Forest", "Goron City")], {"Reinforced Bomb Lining", "Item_Part_SilverScA"})
        self.assertEqual(clean_locs["KF Midos Top Left Chest"], ["Item_Part_Bow1A", "Stitched Quiver Tube"])
        self.assertEqual(clean_locs["Craft|silver_scale"], ["Tarnished Silver Scale", "Polished Fin Backing"])
        self.assertIn("Craft|silver_scale", clean_virtual)
        self.assertEqual(
            clean_virtual["Craft|silver_scale"],
            ["Souls|Tarnished Silver Scale|Item_Part_SilverScB", "Craft|silver_scale"],
        )
        self.assertEqual(
            clean_virtual["Remake|TestCheck"],
            ["Craft|silver_scale", "Reinforced Bomb Lining", "Item_Part_GoldScA"],
        )

    def test_snapshot_forging_stocks_craft_flags_and_overlay(self):
        silver = forging.recipe_by_id("silver_scale")
        snap = {
            "bool": {
                murmur3("IsGet.Item_Part_SilverScA"): True,
                murmur3("IsGet.Item_Part_SilverScB"): True,
                murmur3("IsGet.Item_Part_SilverScC"): True,
                murmur3("IsGet.Item_Part_BombBag2A"): True,  # consumed after craft (StockNum=0)
                murmur3("RandoCraft.bomb_bag_2"): True,
                murmur3("IsGet.Item_ClaimCheck"): True,
            },
            "int": {
                murmur3("PouchData.Item_Part_SilverScA.StockNum"): 1,
                murmur3("PouchData.Item_Part_SilverScB.StockNum"): 1,
                murmur3("PouchData.Item_Part_SilverScC.StockNum"): 1,
                murmur3("PouchData.Item_Part_BombBag2A.StockNum"): 0,
            },
        }
        opts = dict(rando_options.defaults(), multi_piece_forging=True, forging_membership_card=True)
        counts, known, _ = auto_tracker.resolve_snapshot_inventory(
            snap, {"checks": {}, "inventory": []}, manifest={"options": opts}
        )
        self.assertEqual(counts.get("Tarnished Silver Scale"), 1)
        self.assertEqual(counts.get("Polished Fin Backing"), 1)
        self.assertNotIn("Reinforced Bomb Lining", counts)
        self.assertEqual(counts.get("RandoCraft.bomb_bag_2"), 1)
        self.assertEqual(counts.get("Biggoron Membership Card"), 1)
        self.assertIn("Reinforced Bomb Lining", known)

        prog = auto_tracker.resolve_forging_progress(snap, options=opts, counts=counts)
        self.assertTrue(prog["enabled"])
        self.assertTrue(prog["membership_card"])
        self.assertEqual(prog["crafted_recipes"], ["bomb_bag_2"])
        self.assertIn(silver.label, prog["ready_recipes"])

        tracked = {c.name for c in forging.COMPONENTS} | {f"RandoCraft.{r.id}" for r in forging.RECIPES}
        model = game_overlay.overlay_model(counts, known, tracked, [], {})
        self.assertTrue(model["forging"]["enabled"])
        self.assertEqual(model["forging"]["held_count"], 3)
        self.assertEqual(model["forging"]["crafted_count"], 1)
        self.assertEqual(model["forging"]["total_recipes"], 30)
        self.assertIn(silver.label, model["forging"]["ready_recipes"])
        self.assertTrue(model["forging"]["membership_card"])

        # Non-forging seeds keep forging overlay disabled and omit 'forging' key
        plain_model = game_overlay.overlay_model({}, set(), set(), [], {})
        self.assertNotIn("forging", plain_model)
        self.assertFalse(game_overlay.forging_overlay_summary({}, set())["enabled"])

    def test_debugger_engine_recognizes_forging_flags_and_events(self):
        idx = WorldDebugIndex()
        self.assertEqual(idx.flag_names.get(murmur3("IsGet.Item_Part_GoldScA")), "IsGet.Item_Part_GoldScA")
        self.assertEqual(
            idx.flag_names.get(murmur3("PouchData.Item_Part_GoldScA.StockNum")),
            "PouchData.Item_Part_GoldScA.StockNum",
        )
        self.assertEqual(idx.flag_names.get(murmur3("RandoCraft.golden_scale")), "RandoCraft.golden_scale")

        with tempfile.TemporaryDirectory() as tmp:
            engine = LogicDebuggerEngine(log_dir=Path(tmp))
            engine.index.manifest = {"options": {"multi_piece_forging": True}}
            base_snap = {
                "bool": {murmur3("RandoCraft.silver_scale"): False},
                "bool64": {},
                "int": {murmur3("PouchData.Item_Part_SilverScA.StockNum"): 1},
                "enum": {},
                "strings": {},
                "vectors": {},
                "sha256": "tick1",
            }
            engine.poll_once(snapshot_override=base_snap)
            self.assertTrue(engine.forging_progress["enabled"])
            self.assertEqual(engine.forging_progress["held_components"].get("Tarnished Silver Scale"), 1)

            forged_snap = {
                "bool": {
                    murmur3("RandoCraft.silver_scale"): True,
                    murmur3("IsGet.Item_ClaimCheck"): True,
                },
                "bool64": {},
                "int": {murmur3("PouchData.Item_Part_SilverScA.StockNum"): 0},
                "enum": {},
                "strings": {},
                "vectors": {},
                "sha256": "tick2",
            }
            events = engine.poll_once(snapshot_override=forged_snap)
            self.assertTrue(any("[FORGED] Silver Scale" in ev.summary for ev in events))
            self.assertIn("Forging: 1/30 crafted", engine.build_discord_summary())

    def test_forging_overlay_summary_ready_in_progress_and_forged_details(self):
        silver = forging.recipe_by_id("silver_scale")
        gold = forging.recipe_by_id("golden_scale")
        bomb3 = forging.recipe_by_id("bomb_bag_3")
        self.assertIsNotNone(silver)
        self.assertIsNotNone(gold)
        self.assertIsNotNone(bomb3)

        opts = dict(
            rando_options.defaults(),
            multi_piece_forging=True,
            forging_membership_card=True,
            forging_cost_tier="high",
        )
        counts = {
            # Medigoron: Silver Scale ready_now (cost high = 180 -> Child Wallet 0 OK)
            silver.components[0]: 1,
            silver.components[1]: 1,
            silver.components[2]: 1,
            # Biggoron: Giant Bomb Bag (bomb_bag_3) has all parts, needs prereq + Membership Card + Adult Wallet
            bomb3.components[0]: 1,
            bomb3.components[1]: 1,
            bomb3.components[2]: 1,
            # Biggoron: Golden Scale partial (1 of 2 parts held)
            gold.components[0]: 1,
            # Completed recipe: Big Bomb Bag
            "RandoCraft.bomb_bag_2": 1,
            "Rupees": 350,
            "Progressive Wallet": 0,
        }
        tracked = {c.name for c in forging.COMPONENTS} | {f"RandoCraft.{r.id}" for r in forging.RECIPES}
        summary = game_overlay.forging_overlay_summary(counts, tracked, options=opts)
        self.assertTrue(summary["enabled"])
        self.assertEqual(summary["crafted_count"], 1)
        self.assertEqual(summary["total_recipes"], 30)
        self.assertEqual(summary["ready_now_count"], 1)
        self.assertEqual(summary["waiting_ready_count"], 1)
        self.assertFalse(summary["membership_card"])

        by_id_ready = {r["id"]: r for r in summary["ready_to_forge"]}
        self.assertIn("silver_scale", by_id_ready)
        self.assertTrue(by_id_ready["silver_scale"]["ready_now"])
        self.assertIn("bomb_bag_3", by_id_ready)
        self.assertFalse(by_id_ready["bomb_bag_3"]["ready_now"])
        self.assertIn("Membership Card", by_id_ready["bomb_bag_3"]["waiting_reasons"])

        big_ip = {r["id"]: r for r in summary["in_progress"]["biggoron"]}
        self.assertIn("golden_scale", big_ip)
        self.assertEqual(big_ip["golden_scale"]["owned_count"], 1)
        self.assertEqual(big_ip["golden_scale"]["total_count"], len(gold.components))
        self.assertTrue(big_ip["golden_scale"]["components"][0]["owned"])
        self.assertFalse(big_ip["golden_scale"]["components"][1]["owned"])

        model = game_overlay.overlay_model(counts, set(), tracked, [], {}, options=opts)
        self.assertIn("forging", model)
        self.assertEqual(model["forging"]["ready_now_count"], 1)

        # Explicit Rupees below cost marks recipe waiting with 'Need <cost>r (have <rupees>r)'
        low_rupee_counts = dict(counts, Rupees=50)
        low_summary = game_overlay.forging_overlay_summary(low_rupee_counts, tracked, options=opts)
        low_silver = {r["id"]: r for r in low_summary["ready_to_forge"]}["silver_scale"]
        expected_cost = forging.recipe_cost(silver, "high")
        self.assertFalse(low_silver["ready_now"])
        self.assertTrue(any(f"Need {expected_cost}r (have 50r)" in w for w in low_silver["waiting_reasons"]))

    def test_smithing_hud_tracker_window_and_overlay_options_qt(self):
        from PySide6.QtGui import QPixmap
        from oot_rando.gui_qt.game_overlay_qt import QtGameHud, QtSmithingHud
        from oot_rando.gui_qt.overlay_options_dialog_qt import OverlayOptionsDialog
        from oot_rando.gui_qt.state import QtAppState
        from oot_rando.gui_qt.theme_qt import FontsQt
        from PySide6.QtWidgets import QApplication
        from oot_rando.gui_qt.tracker_page_qt import SmithingTrackerWindow, TrackerPageQt

        app = QApplication.instance() or QApplication([])
        self.assertIsNotNone(app)
        state = QtAppState()
        state.write_app_state = lambda **_kw: None  # keep host ~/.local/share untouched
        fonts = FontsQt()

        silver = forging.recipe_by_id("silver_scale")
        gold = forging.recipe_by_id("golden_scale")
        opts = dict(rando_options.defaults(), multi_piece_forging=True, forging_membership_card=True)
        counts = {
            silver.components[0]: 1,
            silver.components[1]: 1,
            silver.components[2]: 1,
            gold.components[0]: 1,
            "RandoCraft.bomb_bag_2": 1,
            "Claim Check": 1,
            "Biggoron Membership Card": 1,
            "Progressive Wallet": 1,
        }
        tracked = {c.name for c in forging.COMPONENTS} | {f"RandoCraft.{r.id}" for r in forging.RECIPES}
        model = game_overlay.overlay_model(counts, set(), tracked, [], {}, options=opts)

        # 1. OverlayOptionsDialog exposes hud_show_smithing & smithing opacity (and syncs smithing opacity)
        state.hud_sync_opacity = True
        state.set_hud_bg_opacity(35)
        self.assertEqual(state.hud_smithing_bg_opacity, 35)
        self.assertEqual(state.effective_hud_opacity("smithing"), 35)
        state.set_hud_show_smithing(True)
        dlg = OverlayOptionsDialog(state, fonts)
        try:
            self.assertTrue(dlg.smithing_hud_cb.isChecked())
            dlg.smithing_hud_cb.setChecked(False)
            self.assertFalse(state.hud_show_smithing)
            dlg.search_edit.setText("smithing")
            self.assertFalse(dlg._smithing_hud_cell.isHidden())
            dlg.reject()  # rolls back to initial True
            self.assertTrue(state.hud_show_smithing)
        finally:
            dlg.close()

        # 2. QtGameHud + QtSmithingHud render cleanly and stay registered
        with tempfile.TemporaryDirectory() as tmp:
            main_pos = Path(tmp) / "main_pos.json"
            sm_pos = Path(tmp) / "smithing_pos.json"
            main_hud = QtGameHud(state, fonts, position_file=main_pos)
            smith_hud = QtSmithingHud(state, fonts, position_file=sm_pos)
            try:
                main_hud.register_aux_hud(smith_hud)
                main_hud.update_model(model, live_active=True)
                smith_hud.update_model(model, live_active=True)

                main_pm = QPixmap(main_hud.canvas.size())
                main_hud.canvas.render(main_pm)
                self.assertFalse(main_pm.isNull())

                sm_pm = QPixmap(smith_hud.canvas.size())
                smith_hud.canvas.render(sm_pm)
                self.assertFalse(sm_pm.isNull())
                self.assertIn(smith_hud, main_hud._aux_huds)
                # Verify icon-only HUD renders all 30 recipes with hit-testable tooltips and zero truncation
                from oot_rando.gui_qt.game_overlay_qt import _smithing_hud_recipes
                hud_recs = _smithing_hud_recipes(model["forging"])
                self.assertEqual(len(hud_recs), 30)
                rec_map = {r["id"]: r for r in hud_recs}
                self.assertTrue(rec_map["silver_scale"]["ready"])
                self.assertTrue(rec_map["bomb_bag_2"]["forged"])
                self.assertGreaterEqual(len(smith_hud.canvas._hit_rects), 30)
                first_rect, first_tip = smith_hud.canvas._hit_rects[0]
                self.assertTrue(bool(first_tip))
                self.assertEqual(smith_hud.canvas.tooltip_at(first_rect.center()), first_tip)
            finally:
                smith_hud.close()
                main_hud.close()

        # 3. SmithingTrackerWindow displays Ready/Medigoron/Biggoron/Membership Card
        win = SmithingTrackerWindow(state, fonts)
        try:
            win.update_summary(model["forging"])
            self.assertIn("Active", win.card_badge_lbl.text())
            self.assertIn("Ready to Forge", win.ready_banner_lbl.text())
            self.assertGreaterEqual(win.tree.topLevelItemCount(), 3)
            win.search_edit.setText("Golden Scale")
            self.assertGreaterEqual(win.tree.topLevelItemCount(), 1)
        finally:
            win.close()

        # 4. TrackerPageQt exposes 'smithing' sub-tab & pop-out Smithing window action
        page = TrackerPageQt(state, fonts, on_open_setup=lambda: None)
        try:
            self.assertIsNotNone(page.smithing_tree)
            self.assertIsNotNone(page.smithing_btn)
            page.set_tracker_view("smithing")
            self.assertIs(page._views_stack.currentWidget(), page.smithing_tree)
        finally:
            page._poll_timer.stop()
            page.close_overlays()
            page.close()


if __name__ == "__main__":
    unittest.main()
