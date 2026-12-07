"""Tests for toast_duration option, Ice Trap/Fake Item tracker isolation, and all 12 Song Harps."""
from __future__ import annotations

import _src_path  # noqa: F401
from collections import Counter
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from oot_rando.catalog.hashing import murmur3
from oot_rando.catalog.songs import SONGS
from oot_rando.patching.item_toasts import (
    DEFAULT_TOAST_DURATION,
    TOAST_DURATION_LABELS,
    TOAST_DURATIONS,
    normalize_toast_duration,
)
from oot_rando.tracker.auto_tracker import (
    _apply_dungeon_keys,
    is_trap_check,
    resolve_snapshot_inventory,
)
from oot_rando.tracker.party_save_data import _apply_string_snapshot_items


class ToastDurationTrapsSongsTests(unittest.TestCase):
    # -----------------------------------------------------------------------
    # 1. Toast Duration normalization, QtAppState, and OverlayOptionsDialogQt
    # -----------------------------------------------------------------------

    def test_normalize_toast_duration_presets_and_edge_cases(self):
        self.assertEqual(DEFAULT_TOAST_DURATION, 4.0)
        self.assertEqual(TOAST_DURATIONS, (2.0, 3.0, 4.0, 5.0, 6.0, 8.0, 10.0))
        self.assertEqual(
            dict(TOAST_DURATION_LABELS),
            {
                2.0: "2s",
                3.0: "3s",
                4.0: "4s",
                5.0: "5s",
                6.0: "6s",
                8.0: "8s",
                10.0: "10s",
            },
        )
        self.assertEqual(normalize_toast_duration(None), 4.0)
        self.assertEqual(normalize_toast_duration(""), 4.0)
        self.assertEqual(normalize_toast_duration("bogus"), 4.0)
        self.assertEqual(normalize_toast_duration(True), 4.0)
        self.assertEqual(normalize_toast_duration(float("nan")), 4.0)
        self.assertEqual(normalize_toast_duration(float("inf")), 4.0)
        self.assertEqual(normalize_toast_duration(2), 2.0)
        self.assertEqual(normalize_toast_duration("6s"), 6.0)
        self.assertEqual(normalize_toast_duration(" 8.0s "), 8.0)
        self.assertEqual(normalize_toast_duration(3.8), 4.0)
        self.assertEqual(normalize_toast_duration(0.5), 2.0)
        self.assertEqual(normalize_toast_duration(99), 10.0)

    def test_overlay_options_dialog_toast_duration_and_cancel_rollback(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        from oot_rando.gui_qt import state as state_mod
        from oot_rando.gui_qt.overlay_options_dialog_qt import OverlayOptionsDialog

        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(state_mod, "STATE", Path(tmp)):
                app = QApplication.instance() or QApplication([])
                self.assertIsNotNone(app)

                st = state_mod.QtAppState()
                self.assertEqual(st.toast_duration, 4.0)

                dlg = OverlayOptionsDialog(st)
                try:
                    self.assertEqual(dlg.toast_duration_combo.currentData(), 4.0)
                    idx8 = dlg.toast_duration_combo.findData(8.0)
                    self.assertGreaterEqual(idx8, 0)
                    dlg.toast_duration_combo.setCurrentIndex(idx8)
                    self.assertEqual(st.toast_duration, 8.0)
                    self.assertEqual(st.read_app_state().get("toast_duration"), 8.0)

                    # Toggling toasts off disables both placement & duration combos
                    dlg.in_game_toasts_cb.setChecked(False)
                    self.assertFalse(dlg.toast_placement_combo.isEnabled())
                    self.assertFalse(dlg.toast_duration_combo.isEnabled())

                    # Cancel rolls back both in_game_toasts and toast_duration
                    dlg.reject()
                    self.assertIs(st.in_game_toasts, True)
                    self.assertEqual(st.toast_duration, 4.0)
                    self.assertEqual(st.read_app_state().get("toast_duration"), 4.0)
                finally:
                    dlg.close()

    # -----------------------------------------------------------------------
    # 2. Ice Trap / Fake Item tracker isolation (#129)
    # -----------------------------------------------------------------------

    def test_is_trap_check_catches_all_fake_item_and_ice_trap_forms(self):
        self.assertTrue(is_trap_check("Trap: Map (Shadow Temple)"))
        self.assertTrue(is_trap_check("Ice Trap (Shadow Temple Map)"))
        self.assertTrue(is_trap_check("Fake Shadow Temple Map"))
        self.assertTrue(is_trap_check("Shadow Temple Map (Trap)"))
        self.assertTrue(is_trap_check(actor="Item_Trap_ForestMedallion"))
        self.assertTrue(is_trap_check(actor="Obj_Rando_Item_Trap_X1_ZoraTunic"))
        self.assertTrue(is_trap_check(actor="Obj_RandoDrop_Item_Trap_MirrorShield"))
        self.assertTrue(is_trap_check(actor="Obj_RandoWaterDrop_Item_Trap_X2_Nocturne"))
        self.assertTrue(is_trap_check(actor="Obj_TBox_A_04"))
        self.assertTrue(is_trap_check(reward="Trap: Goron Tunic"))
        self.assertFalse(is_trap_check("Map (Shadow Temple)", actor="Item_Map_ShadowTemple"))
        self.assertFalse(is_trap_check("Forest Medallion", actor="Item_Medal_Forest"))

    def test_shadow_temple_map_ice_trap_never_marks_real_map_or_items_owned(self):
        trap_flag_hash = murmur3("Rando.Check.deadbeef12345678")
        equip_trap_hash = murmur3("Rando.Check.cafebabe87654321")
        bk_trap_hash = murmur3("Rando.Check.1122334455667788")
        cmp_trap_hash = murmur3("Rando.Check.8877665544332211")
        key_trap_hash = murmur3("Rando.Check.aabbccddeeff0011")

        metadata = {
            "checks": {
                "chk_map_trap": {
                    "collection": {"type": "bool", "hash": str(trap_flag_hash)},
                    "item": "Map (Shadow Temple)",
                    "actor": "Obj_Rando_Item_Trap_ShadowMap",
                    "reward": "Trap: Map (Shadow Temple)",
                },
                "chk_equip_trap": {
                    "collection": {"type": "bool", "hash": str(equip_trap_hash)},
                    "item": "Trap: Goron Tunic",
                    "actor": "Item_Trap_GoronTunic",
                    "reward": "Trap: Goron Tunic",
                },
                "chk_bk_trap": {
                    "collection": {"type": "bool", "hash": str(bk_trap_hash)},
                    "item": "Trap: Boss Key (Shadow Temple)",
                    "actor": "Item_Trap_ShadowBK",
                    "reward": "Trap: Boss Key (Shadow Temple)",
                },
                "chk_cmp_trap": {
                    "collection": {"type": "bool", "hash": str(cmp_trap_hash)},
                    "item": "Ice Trap (Compass (Shadow Temple))",
                    "actor": "Item_Trap_ShadowCompass",
                    "reward": "Ice Trap",
                },
                "chk_key_trap": {
                    "collection": {"type": "bool", "hash": str(key_trap_hash)},
                    "item": "Trap: Small Key Ring (Shadow Temple)",
                    "actor": "Item_Trap_ShadowKeyRing",
                    "reward": "Trap: Small Key Ring (Shadow Temple)",
                },
            },
            "inventory": [
                {"item": "Trap: Forest Medallion", "hash": str(murmur3("IsGet.Item_Trap_ForestMedallion")), "count": 1},
            ],
            "keys": [
                {
                    "folder": "ShadowTemple",
                    "dungeon": "Shadow Temple",
                    "small": {
                        "total": 5,
                        "found": str(murmur3("DungeonInfo.ShadowTemple.SmallKeyTotalNum")),
                        "held": str(murmur3("DungeonInfo.ShadowTemple.SmallKeyNum")),
                        "ring": str(murmur3("RandoKeyRing.ShadowTemple")),
                        "all": False,
                    },
                    "boss": {
                        "hash": str(murmur3("DungeonInfo.ShadowTemple.IsGetBossKey")),
                        "all": False,
                    },
                }
            ],
        }

        snapshot = {
            "bool": {
                trap_flag_hash: True,
                equip_trap_hash: True,
                bk_trap_hash: True,
                cmp_trap_hash: True,
                key_trap_hash: True,
                murmur3("IsGet.Item_Trap_ForestMedallion"): True,
            },
            "int": {},
            "strings": {
                0x12345678: "Item_Trap_GoronTunic",
                0x12345679: "Trap: Map (Shadow Temple)",
                0x1234567A: "Ice Trap (Forest Medallion)",
            },
            "bool64": {},
            "bool64_complete": True,
        }

        counts, known, _done = resolve_snapshot_inventory(
            snapshot,
            metadata,
            automatic_checks={"chk_map_trap", "chk_equip_trap", "chk_bk_trap", "chk_cmp_trap", "chk_key_trap"},
        )
        self.assertEqual(counts.get("Map (Shadow Temple)", 0), 0)
        self.assertEqual(counts.get("Goron Tunic", 0), 0)
        self.assertEqual(counts.get("Forest Medallion", 0), 0)
        self.assertEqual(counts.get("Boss Key (Shadow Temple)", 0), 0)
        self.assertEqual(counts.get("Small Key (Shadow Temple)", 0), 0)
        self.assertFalse(any(is_trap_check(k) for k in counts))

        # _apply_dungeon_keys must ignore trap entries
        dk_counts: Counter = Counter()
        dk_known: set[str] = set()
        _apply_dungeon_keys(
            dk_counts,
            dk_known,
            metadata,
            snapshot,
            observed_checks={"Trap: Small Key Ring (Shadow Temple)": 1},
        )
        self.assertEqual(dk_counts.get("Small Key (Shadow Temple)", 0), 0)

        # _apply_string_snapshot_items must ignore trap strings
        str_counts: Counter = Counter()
        _apply_string_snapshot_items(snapshot, str_counts)
        self.assertFalse(str_counts)

    # -----------------------------------------------------------------------
    # 3. All 12 Randomized Song Harps (#130)
    # -----------------------------------------------------------------------

    def test_all_12_songs_detected_from_isget_bool_even_without_inventory_metadata(self):
        for song_name, spec in SONGS.items():
            actor = spec[0]
            with self.subTest(song=song_name, actor=actor):
                flag_hash = murmur3("IsGet." + actor)
                snapshot = {
                    "bool": {flag_hash: True},
                    "int": {},
                    "strings": {},
                    "bool64": {},
                    "bool64_complete": True,
                }
                counts, known, _done = resolve_snapshot_inventory(snapshot, metadata={})
                self.assertGreaterEqual(counts.get(song_name, 0), 1, f"{song_name} ({actor}) not detected from IsGet bool")
                self.assertIn(song_name, known)

    def test_all_12_songs_detected_from_string_tokens(self):
        for song_name, spec in SONGS.items():
            actor = spec[0]
            with self.subTest(song=song_name, actor=actor):
                snapshot = {
                    "bool": {},
                    "int": {},
                    "strings": {0x11112222: actor},
                    "bool64": {},
                    "bool64_complete": True,
                }
                counts, _known, _done = resolve_snapshot_inventory(snapshot, metadata={})
                self.assertGreaterEqual(counts.get(song_name, 0), 1, f"{song_name} ({actor}) not detected from string snapshot")

                party_counts: Counter = Counter()
                _apply_string_snapshot_items(snapshot, party_counts)
                self.assertGreaterEqual(party_counts.get(song_name, 0), 1, f"{song_name} ({actor}) not detected in party_save_data")


if __name__ == "__main__":
    unittest.main()
