# Unit tests for Midna loadout presets, overlap breakdown, and party titles in seed labels.
import _src_path  # noqa: F401  (src on sys.path)
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from oot_rando.midnas_devotion.core.config import AppConfig, StandaloneMod
from oot_rando.midnas_devotion.ui.main_window import MainWindow


class Phase3MidnaTests(unittest.TestCase):
    def test_presets_crud_and_overlap_breakdown(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            cfg = AppConfig()
            cfg.workspace_dir = str(base / "ws")
            cfg.settings_path = str(base / "ws" / "settings.json")
            cfg.saved_state = {}

            cfg.save_preset("QoL Run", {"enabled_standalone": ["HUD"], "mod_order": ["HUD"], "prefer_rando_logo": True})
            self.assertIn("QoL Run", cfg.list_presets())
            self.assertEqual(cfg.get_preset("QoL Run")["enabled_standalone"], ["HUD"])
            self.assertTrue(cfg.delete_preset("QoL Run"))
            self.assertIsNone(cfg.get_preset("QoL Run"))

            m1 = base / "ModA"
            m2 = base / "ModB"
            (m1 / "romfs" / "UI").mkdir(parents=True)
            (m2 / "romfs" / "UI").mkdir(parents=True)
            (m1 / "romfs" / "UI" / "hud.blarc.zs").write_bytes(b"a")
            (m2 / "romfs" / "UI" / "hud.blarc.zs").write_bytes(b"b")
            (m1 / "romfs" / "Model.bfres.zs").write_bytes(b"1")
            (m2 / "romfs" / "Model.bfres.zs").write_bytes(b"2")

            mods = [
                StandaloneMod(name="ModA", source_path=str(m1), origin="library", file_count=2),
                StandaloneMod(name="ModB", source_path=str(m2), origin="library", file_count=2),
            ]
            with mock.patch.object(
                cfg,
                "classify_overlaps",
                return_value=(
                    {"romfs/Model.bfres.zs": ["ModA", "ModB"]},
                    {"romfs/UI/hud.blarc.zs": (["ModA", "ModB"], ["BLARC diff merge"])},
                ),
            ):
                rows = cfg.build_overlap_breakdown(mods)
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0]["status"], "Conflict")
            self.assertEqual(rows[0]["category"], "Model / Scene (.bfres)")
            self.assertEqual(rows[0]["winner"], "ModB")
            self.assertEqual(rows[1]["status"], "Auto-Merged")
            self.assertEqual(rows[1]["category"], "UI Layout (.blarc)")

    def test_party_title_lookup_matches_seed_manifest(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            pdir = base / "parties" / ("1" * 32)
            pdir.mkdir(parents=True)
            (pdir / "party.json").write_text(
                json.dumps({"id": "1" * 32, "name": "Co-op Hero Run", "seed_id": "abc123", "mod_name": "OoT_Rando_abc"}),
                encoding="utf-8",
            )
            seed_dir = base / "mods" / "OoT_Rando_abc"
            seed_dir.mkdir(parents=True)
            (seed_dir / "manifest.json").write_text(json.dumps({"seed_id": "abc123"}), encoding="utf-8")

            win = MainWindow.__new__(MainWindow)
            with mock.patch("oot_rando.paths.data_dir", return_value=base), mock.patch("oot_rando.paths.state_dir", return_value=base):
                title = win._party_title_for_seed(str(seed_dir))
            self.assertEqual(title, "Co-op Hero Run")


    def test_seed_combo_populates_active_and_parked_party_seed_names_and_onboarding_guards(self):
        from PySide6.QtWidgets import QApplication

        app = QApplication.instance() or QApplication([])
        app.setStyleSheet("QWidget#OuterShellMarker { color: #123456; }")
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            romfs = base / "port" / "romfs"
            live_mods = base / "port" / "mods"
            (romfs / "Pack").mkdir(parents=True)
            (romfs / "Pack" / "ZsDic.pack.zs").write_bytes(b"corrupt-ok")
            live_mods.mkdir(parents=True)

            parties_root = base / "Parties"
            p_act = parties_root / ("a" * 32)
            p_park = parties_root / ("b" * 32)
            (p_act / "snapshots" / "rev1" / "seed" / "romfs").mkdir(parents=True)
            (p_park / "snapshots" / "rev2" / "seed" / "romfs").mkdir(parents=True)

            act_live_seed = live_mods / "OoT_Randomizer_1111222233334444"
            (act_live_seed / "romfs").mkdir(parents=True)
            act_manifest = {
                "seed_id": "11112222333344445555666677778888",
                "settings": {"seed": "forest-sprint"},
            }
            (act_live_seed / "manifest.json").write_text(json.dumps(act_manifest), encoding="utf-8")
            (p_act / "snapshots" / "rev1" / "seed" / "manifest.json").write_text(
                json.dumps(act_manifest), encoding="utf-8"
            )

            park_manifest = {
                "seed_id": "9999aaaabbbbccccddddeeeeffff0000",
                "settings": {"seed": "water-gauntlet"},
            }
            (p_park / "snapshots" / "rev2" / "seed" / "manifest.json").write_text(
                json.dumps(park_manifest), encoding="utf-8"
            )

            (parties_root / "library.json").write_text(json.dumps({"active": "a" * 32}), encoding="utf-8")
            (p_act / "party.json").write_text(
                json.dumps({
                    "id": "a" * 32,
                    "name": "Friday Race Group",
                    "revision": "rev1",
                    "seed_id": act_manifest["seed_id"],
                    "mods": str(live_mods),
                    "mod_name": act_live_seed.name,
                    "updated": "2026-11-28T08:00:00+00:00",
                }),
                encoding="utf-8",
            )
            (p_park / "party.json").write_text(
                json.dumps({
                    "id": "b" * 32,
                    "name": "Casual Co-op",
                    "revision": "rev2",
                    "seed_id": park_manifest["seed_id"],
                    "mods": str(live_mods),
                    "mod_name": "OoT_Randomizer_9999aaaabbbbcccc",
                    "updated": "2026-11-27T08:00:00+00:00",
                }),
                encoding="utf-8",
            )

            rstate = {"parties_enabled": True, "parties_root": str(parties_root)}
            with mock.patch("oot_rando.midnas_devotion.core.config.read_randomizer_state", return_value=rstate):
                cfg = AppConfig(settings_path=str(base / "cfg" / "settings.json"))
                cfg.embedded_in_randomizer = True
                cfg.ui_theme = "araragi"
                cfg.romfs_dir = str(romfs)
                cfg.live_mods_dir = str(live_mods)
                cfg.backup_dir = str(base / "port" / "UserModLibrary")
                cfg.uninstalled_seeds_dir = str(base / "port" / "ArchivedSeeds")
                cfg.workspace_dir = str(base / "ws")
                cfg.migration_notices = ["Legacy folder migrated"]
                cfg.save_settings()

                win = MainWindow(cfg)
                try:
                    self.assertIn("OuterShellMarker", app.styleSheet())

                    labels = [win.seed_combo.itemText(i) for i in range(win.seed_combo.count())]
                    self.assertEqual(len(labels), 2)
                    self.assertIn("Active Party: Friday Race Group", labels[0])
                    self.assertIn("Seed: forest-sprint", labels[0])
                    self.assertIn("Party: Casual Co-op", labels[1])
                    self.assertIn("Seed: water-gauntlet", labels[1])
                    self.assertFalse(win.cb_vanilla_playthrough.isChecked())

                    win.cb_vanilla_playthrough.setChecked(True)
                    self.assertIsNone(win._effective_seed_path())
                    self.assertFalse(win.seed_combo.isEnabled())
                    self.assertIn("Vanilla Playthrough", win.summary_label.text())

                    snap_p = str(p_act / "snapshots" / "rev1" / "seed")
                    self.assertTrue(win.select_seed_for_artifact(snap_p))
                    self.assertFalse(win.cb_vanilla_playthrough.isChecked())
                    self.assertTrue(win.seed_combo.isEnabled())
                    self.assertEqual(win.seed_combo.currentIndex(), 0)
                    self.assertIn("Party: Friday Race Group", win.summary_label.text())

                    miss_target = "oot_rando.midnas_devotion.ui.main_window.prompt_create_missing_folders"
                    with (
                        mock.patch.object(win, "_show_migration_notice") as m_mig,
                        mock.patch(miss_target, return_value={}) as m_miss,
                    ):
                        win.run_startup_onboarding(force_headless=True)
                        m_mig.assert_called_once()
                        self.assertEqual(m_miss.call_count, 1)
                        reloaded = AppConfig(settings_path=str(base / "cfg" / "settings.json"))
                        self.assertEqual(reloaded.migration_notices, [])

                        cfg.backup_dir = str(base / "port2" / "UserModLibrary")
                        win.run_startup_onboarding(force_headless=True)
                        self.assertEqual(m_miss.call_count, 2)
                finally:
                    win.close()


if __name__ == "__main__":
    unittest.main()
