from pathlib import Path as _BootPath
import sys as _boot_sys
for _boot_dir in (_BootPath(__file__).resolve().parent, _BootPath(__file__).resolve().parents[1] / "src"):
    if str(_boot_dir) not in _boot_sys.path:
        _boot_sys.path.insert(0, str(_boot_dir))
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from oot_rando.gui_qt.new_seed_page_qt import NewSeedPageQt
from oot_rando.gui_qt.state import QtAppState
from oot_rando.logic import rando_options
from oot_rando.midnas_devotion.core.config import AppConfig
from oot_rando.seed_loadouts import SeedLoadoutStore, coerce_full_options


class Batch3SeedLoadoutsAndPairingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = QApplication.instance() or QApplication([])

    def test_schema_safe_coercion_handles_json_lists_starting_items_and_obsolete_keys(self):
        raw = {
            "future_unknown_option": "warp_everywhere",
            "shuffle_smallkeys": "keysanity",
            "key_rings": "choose",
            "key_rings_list": ["Forest Temple", "Water Temple", "Bogus Dungeon"],
            "start_inventory_from_pool": {"Progressive Hookshot": 2, "RemovedItem": 1},
            "chicken_count": 3,
            "starting_age": "adult",
            "open_door_of_time": False,
        }
        coerced, notes = coerce_full_options(raw)
        self.assertEqual(coerced["key_rings_list"], ("Forest Temple", "Water Temple"))
        self.assertEqual(coerced["start_inventory_from_pool"], {"Progressive Hookshot": 2})
        self.assertEqual(coerced["chicken_count"], 3)
        self.assertTrue(coerced["open_door_of_time"])
        self.assertGreaterEqual(len(notes), 2)

    def test_seed_loadout_store_crud_and_persistence(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = SeedLoadoutStore(Path(tmp))
            full = dict(rando_options.preset("everything"))
            full["start_inventory_from_pool"] = {"Bow": 1, "Ocarina": 1}
            full.update(bridge="medallions", bridge_medallions="random")
            store.save_loadout(
                "Chaos Run",
                open_forest=False,
                skulltulas_always_present=True,
                skip_locked_cutscenes=True,
                skip_auto_dialogues=False,
                skip_chest_cutscenes=True,
                full_values=full,
                linked_mod_loadout="Playable Zelda Pack",
            )
            self.assertEqual(store.active_name(), "Chaos Run")
            store.rename_loadout("Chaos Run", "Max Chaos")
            self.assertEqual(store.active_name(), "Max Chaos")
            store.duplicate_loadout("Max Chaos", "Max Chaos Copy")
            self.assertIn("Max Chaos Copy", store.list_loadouts())

            resolved = store.resolve_loadout_payload("Max Chaos")
            self.assertIsNotNone(resolved)
            payload, notes = resolved
            self.assertEqual(notes, [])
            self.assertFalse(payload["open_forest"])
            self.assertTrue(payload["skulltulas_always_present"])
            self.assertEqual(payload["linked_mod_loadout"], "Playable Zelda Pack")
            self.assertEqual(payload["full"]["start_inventory_from_pool"], {"Bow": 1, "Ocarina": 1})
            self.assertEqual(payload["full"]["bridge_medallions"], "random")
            self.assertEqual(payload["full"]["big_poe_count"], "vanilla")

            self.assertTrue(store.delete_loadout("Max Chaos Copy"))
            self.assertNotIn("Max Chaos Copy", store.list_loadouts())

    def test_new_seed_page_loadouts_and_optional_midna_mod_pairing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            st_dir = root / "state"
            mcfg_dir = root / "midna_cfg"
            with (
                mock.patch("oot_rando.gui_qt.state.STATE", st_dir),
                mock.patch("oot_rando.seed_loadouts.state_dir", return_value=st_dir),
                mock.patch("oot_rando.midnas_devotion.core.config.default_config_dir", return_value=str(mcfg_dir)),
                mock.patch("oot_rando.midnas_devotion.core.config.read_randomizer_state", return_value={}),
            ):
                # Create a Midna mod loadout on disk
                mcfg = AppConfig()
                mcfg.workspace_dir = str(root / "ws")
                mcfg.save_preset(
                    "Twilight Cosmetics",
                    {
                        "selected_char_path": None,
                        "prefer_rando_logo": False,
                        "enabled_standalone": ["HD_UI"],
                        "mod_order": ["HD_UI"],
                    },
                )

                state = QtAppState()
                page = NewSeedPageQt(state)
                page._apply_preset("everything")
                page._full_values["start_inventory_from_pool"] = {"Progressive Hookshot": 1}
                page._refresh_starting_items_preview()
                page._game_cbs["open_forest"].setChecked(False)

                page._loadout_store.save_loadout(
                    "Paired Adventure",
                    **page._capture_seed_loadout_kwargs(),
                    linked_mod_loadout="Twilight Cosmetics",
                )
                page._active_seed_loadout = "Paired Adventure"
                page._refresh_seed_loadout_pills()

                # Switch away to gentle preset and flip open_forest ON, then apply Paired Adventure
                page._apply_preset("prudent")
                page._game_cbs["open_forest"].setChecked(True)
                self.assertTrue(page._game_cbs["open_forest"].isChecked())
                self.assertEqual(page._full_values["start_inventory_from_pool"], {})

                ok = page._apply_seed_loadout("Paired Adventure")
                self.assertTrue(ok)
                self.assertFalse(page._game_cbs["open_forest"].isChecked())
                self.assertEqual(page._full_values["start_inventory_from_pool"], {"Progressive Hookshot": 1})
                # Starting items preview label stays intact and updated
                preview_lbl = page._option_widgets["start_inventory_from_pool"][1]
                self.assertIn("Progressive Hookshot", preview_lbl.text())

                # Verify paired Midna mod loadout was applied on disk cleanly
                reloaded_mcfg = AppConfig()
                self.assertEqual(reloaded_mcfg.saved_state.get("active_preset_name"), "Twilight Cosmetics")
                self.assertEqual(reloaded_mcfg.saved_state.get("enabled_standalone"), ["HD_UI"])

                # JSON export & re-import roundtrip check
                exported = root / "exported_settings.json"
                exported.write_text(json.dumps(page.build_settings().to_dict(), indent=2), encoding="utf-8")
                page._apply_preset("prudent")
                with mock.patch("oot_rando.native_dialogs.ask_open_file", return_value=str(exported)):
                    page._import_settings_or_yaml_file()
                self.assertEqual(page._full_values["start_inventory_from_pool"], {"Progressive Hookshot": 1})


if __name__ == "__main__":
    unittest.main()
