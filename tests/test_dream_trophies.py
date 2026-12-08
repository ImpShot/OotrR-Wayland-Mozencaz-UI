"""Unit and integration tests for Dream World 'Hall of Fallen Foes' (84-statue) trophy tracking."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import _src_path  # noqa: F401
from oot_rando.tracker.auto_tracker import TrackerSession
from oot_rando.tracker.dream_trophies import (
    DREAM_TROPHY_CATALOG,
    LOCATION_LABELS,
    TOTAL_DREAM_TROPHIES,
    evaluate_dream_trophies,
)


class TestDreamTrophies(unittest.TestCase):
    def test_catalog_invariants_and_wing_totals(self) -> None:
        self.assertEqual(len(DREAM_TROPHY_CATALOG), TOTAL_DREAM_TROPHIES)
        self.assertEqual(TOTAL_DREAM_TROPHIES, 84)

        ids = [row[0] for row in DREAM_TROPHY_CATALOG]
        self.assertEqual(len(ids), len(set(ids)), "Duplicate trophy IDs in catalog")

        cat_counts = {"Monster": 0, "Miniboss": 0, "Boss": 0}
        wing_counts: dict[str, int] = {}
        seen_hashes: set[int] = set()
        for eid, name, cat, wing, int_hashes, req_bool, loc_keys in DREAM_TROPHY_CATALOG:
            self.assertTrue(eid)
            self.assertTrue(name)
            self.assertIn(cat, cat_counts)
            cat_counts[cat] += 1
            wing_counts[wing] = wing_counts.get(wing, 0) + 1
            self.assertGreaterEqual(len(int_hashes), 1)
            for h in int_hashes:
                self.assertNotIn(h, seen_hashes, f"Duplicate kill-counter hash {h:#x} on {eid}")
                seen_hashes.add(h)
            if req_bool is not None:
                self.assertIsInstance(req_bool, int)
            self.assertGreaterEqual(len(loc_keys), 1, f"{eid} missing main locations")
            for k in loc_keys:
                self.assertIn(k, LOCATION_LABELS, f"Unmapped location key {k!r} on {eid}")

        self.assertEqual(cat_counts, {"Monster": 59, "Miniboss": 15, "Boss": 10})
        self.assertEqual(
            wing_counts,
            {
                "Forest Gallery": 15,
                "Hyrule & Ganon Gallery": 12,
                "Graveyard & Shadow Gallery": 13,
                "Desert & Spirit Gallery": 13,
                "Water & Ice Gallery": 16,
                "Mountain & Fire Gallery": 15,
            },
        )

    def test_corrected_remake_banc_locations(self) -> None:
        res = evaluate_dream_trophies({})
        by_id = {e["id"]: e for e in res["entries"]}
        self.assertEqual(
            by_id["Enemy_TrickyDoor_SpiritTemple"]["locations"],
            ["Spirit Temple", "Gerudo Training Ground"],
        )
        self.assertEqual(
            by_id["Enemy_Bubble_Green_Big"]["locations"],
            ["Bottom of the Well"],
        )

    def test_empty_and_normal_monster_evaluation(self) -> None:
        empty = evaluate_dream_trophies(None)
        self.assertEqual(empty["unlocked"], 0)
        self.assertEqual(empty["missing"], 84)
        self.assertEqual(empty["total"], 84)

        # Queen Gohma (Boss: 0xEE850AD3) + Stalchild (Monster: 0x361B83AD)
        snap = {"int": {0xEE850AD3: 1, 0x361B83AD: 7}, "bool": {}}
        res = evaluate_dream_trophies(snap)
        self.assertEqual(res["unlocked"], 2)
        self.assertEqual(res["missing"], 82)
        self.assertEqual(res["by_category"]["Boss"]["unlocked"], 1)
        self.assertEqual(res["by_category"]["Monster"]["unlocked"], 1)
        self.assertEqual(res["by_category"]["Miniboss"]["unlocked"], 0)

        by_id = {e["id"]: e for e in res["entries"]}
        self.assertTrue(by_id["Enemy_DungeonBoss_Gohma"]["unlocked"])
        self.assertEqual(by_id["Enemy_DungeonBoss_Gohma"]["kills"], 1)
        self.assertTrue(by_id["Enemy_Stalchild"]["unlocked"])
        self.assertEqual(by_id["Enemy_Stalchild"]["kills"], 7)

    def test_twin_iron_knuckles_requires_both_black_and_white(self) -> None:
        # Only Black Iron Knuckle defeated
        only_black = evaluate_dream_trophies({"int": {0x41670C47: 2}, "bool": {}})
        entry_b = next(e for e in only_black["entries"] if e["id"] == "Enemy_IronKnuckle_Twin")
        self.assertFalse(entry_b["unlocked"])
        self.assertEqual(entry_b["kills"], 2)
        self.assertEqual(entry_b["partial_note"], "Need White")

        # Only White Iron Knuckle defeated
        only_white = evaluate_dream_trophies({"int": {0x7E07F076: 1}, "bool": {}})
        entry_w = next(e for e in only_white["entries"] if e["id"] == "Enemy_IronKnuckle_Twin")
        self.assertFalse(entry_w["unlocked"])
        self.assertEqual(entry_w["kills"], 1)
        self.assertEqual(entry_w["partial_note"], "Need Black")

        # Both Black and White defeated -> pedestal unlocked
        both = evaluate_dream_trophies({"int": {0x41670C47: 2, 0x7E07F076: 1}, "bool": {}})
        entry_both = next(e for e in both["entries"] if e["id"] == "Enemy_IronKnuckle_Twin")
        self.assertTrue(entry_both["unlocked"])
        self.assertEqual(entry_both["kills"], 3)
        self.assertEqual(entry_both["partial_note"], "")

    def test_shadow_spirit_stalfos_requires_bool_and_kill_count(self) -> None:
        # Kill count > 0 without bool 0xE3A931BD stays locked
        no_bool = evaluate_dream_trophies({"int": {0xC102AE96: 3}, "bool": {0xE3A931BD: False}})
        entry_nb = next(e for e in no_bool["entries"] if e["id"] == "Enemy_Stalfos_ShadowTemple")
        self.assertFalse(entry_nb["unlocked"])
        self.assertEqual(entry_nb["kills"], 3)

        # Bool true + kill count > 0 unlocks
        with_bool = evaluate_dream_trophies({"int": {0xC102AE96: 3}, "bool": {0xE3A931BD: True}})
        entry_wb = next(e for e in with_bool["entries"] if e["id"] == "Enemy_Stalfos_ShadowTemple")
        self.assertTrue(entry_wb["unlocked"])
        self.assertEqual(entry_wb["kills"], 3)

    def test_tracker_session_exposes_dream_trophies(self) -> None:
        from unittest import mock

        fake_manifest = {"seed_id": "test_seed_trophies", "tracking": True, "settings": {}}
        fake_catalogue = {"checks": []}
        with tempfile.TemporaryDirectory() as tmp:
            sdir = Path(tmp)
            (sdir / "tracking.json").write_text(
                json.dumps(
                    {
                        "seed_marker": 999,
                        "inventory": [],
                        "checks": {},
                    }
                ),
                encoding="utf-8",
            )
            fake_sav = sdir / "progress.sav"
            fake_sav.write_bytes(b"sav")
            with mock.patch(
                "oot_rando.tracker.auto_tracker.read_artifact",
                return_value=(fake_manifest, fake_catalogue),
            ):
                session = TrackerSession(sdir, slot="slot_00", save_path=str(fake_sav), manual_directory=sdir / "manual")
                trophies0 = session.dream_trophies()
                self.assertEqual(trophies0["total"], 84)
                self.assertEqual(trophies0["unlocked"], 0)

                fake_snap = {
                    "bool": {999: True},
                    "bool64": {},
                    "bool64_complete": True,
                    "int": {0xEE850AD3: 1, 0x361B83AD: 4},
                    "enum": {},
                    "strings": {},
                    "vectors": {},
                    "sha256": "abc123",
                    "mtime_ns": 1_000_000_000,
                }
                with mock.patch("oot_rando.tracker.auto_tracker.load_snapshot", return_value=fake_snap):
                    session.refresh()
                trophies1 = session.dream_trophies()
                self.assertEqual(trophies1["total"], 84)
                self.assertEqual(trophies1["unlocked"], 2)
                self.assertEqual(trophies1["by_category"]["Boss"]["unlocked"], 1)
                self.assertEqual(trophies1["by_category"]["Monster"]["unlocked"], 1)


if __name__ == "__main__":
    unittest.main()
