import _src_path  # noqa: F401
import json
from pathlib import Path
import tempfile
import unittest

from oot_rando.debugger.engine import (
    ActorEntry,
    LogicDebuggerEngine,
)
from oot_rando.tracker.auto_tracker import (
    CURRENT_BANC_STR_HASH,
    PLAYER_CURRENT_POS_VEC_HASH,
    RUPEE_INT_HASH,
)

SEQUENCE_IS_CHILDHOOD = 0xCEA220D3


class LogicDebuggerTests(unittest.TestCase):
    def _make_seed(self, root: Path) -> Path:
        sdir = root / "seed"
        sdir.mkdir(parents=True, exist_ok=True)
        manifest = {
            "schema_version": 1,
            "generator_version": "0.12.28",
            "app_version": "0.8.8-beta.1",
            "seed_id": "deadbeef1234567890abcdef1234567890abcdef1234567890abcdef12345678",
            "tracking": True,
            "settings": {"full": {"shuffle_scrubs": "low"}},
        }
        checks = {
            "schema_version": 1,
            "seed_id": manifest["seed_id"],
            "checks": [
                {"id": "DodongoCavern#pots#111", "name": "DC Torch Room Pot 1", "region": "Dodongo's Cavern", "randomized": True},
                {"id": "HountedWasteland#crates#222", "name": "Wasteland Crate (adult)", "region": "Haunted Wasteland", "randomized": True},
                {"id": "GoronCity#shop#Shop_BombBundle_01#4", "name": "Goron City Shop Item 1", "region": "Goron City", "randomized": True},
                {"id": "DodongoCavern#999", "name": "DC End of Bridge Chest", "region": "Dodongo's Cavern", "randomized": True},
                {"id": "Market#untracked#777", "name": "Untracked Test Gift", "region": "Market", "randomized": True},
            ],
        }
        tracking = {
            "schema_version": 1,
            "seed_id": manifest["seed_id"],
            "seed_marker": 900001,
            "known_bool64": ["222"],
            "inventory": [
                {"item": "Progressive Wallet", "type": "bool", "hash": "800001"},
            ],
            "souls": [],
            "keys": [],
            "checks": {
                "DodongoCavern#pots#111": {
                    "collection": {"type": "bool", "hash": "700111"},
                    "reward": "Piece of Heart",
                    "item": "Piece of Heart",
                    "actor": "Obj_Heart_Piece",
                    "logic": "exact",
                    "location": "DC Bomb Bag Chest",
                },
                "HountedWasteland#crates#222": {
                    "collection": {"type": "bool64", "hash": "222"},
                    "reward": "Gold Skulltula Token",
                    "item": "Gold Skulltula Token",
                    "actor": "Obj_Token_Gold",
                    "logic": "exact",
                    "location": "Wasteland Chest",
                },
                "GoronCity#shop#Shop_BombBundle_01#4": {
                    "collection": {"type": "bool", "hash": "700333"},
                    "reward": "Progressive Hookshot",
                    "item": "Progressive Hookshot",
                    "actor": "Shop_Rando_Hookshot",
                    "logic": "exact",
                    "location": "GC Shop Item 1",
                },
                "DodongoCavern#999": {
                    "collection": {"type": "bool", "hash": "700999"},
                    "reward": "Rupees (5)",
                    "item": "Rupees (5)",
                    "actor": "TBox_Rupee_Blue",
                    "logic": "junk",
                    "location": None,
                },
                "Market#untracked#777": {
                    "collection": None,
                    "reward": "Rupee (1)",
                    "item": "Rupee (1)",
                    "actor": "Obj_Rupee_Green",
                    "logic": "exact",
                    "location": "Market Lost Dog",
                },
            },
        }
        (sdir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        (sdir / "checks.json").write_text(json.dumps(checks), encoding="utf-8")
        (sdir / "tracking.json").write_text(json.dumps(tracking), encoding="utf-8")
        return sdir

    def test_pots_crates_shops_anomalies_and_reports(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            sdir = self._make_seed(tmp_p)
            eng = LogicDebuggerEngine(seed_dir=sdir, nup_path=None, log_dir=tmp_p / "logs")

            # Verify static seed audit catches unmapped junk and untracked check
            static_codes = {s.code for s in eng.index.static_issues}
            self.assertIn("JUNK_UNMAPPED_LOGIC", static_codes)
            self.assertIn("UNTRACKED_RANDOMIZED_CHECK", static_codes)

            # Inject a vanilla skipped pot into Banc actor index to verify radar & bool64 vanilla tracking
            vanilla_pot = ActorEntry(
                banc_stem="DodongoCavern",
                map_file="DodongoCavern_Static.bcett.byml.zs",
                hash_u64=555555,
                vanilla_gyaml="Obj_Pot_A_03",
                modded_gyaml="Obj_Pot_A_03",
                category="pots",
                x=10.0,
                y=100.0,
                z=20.0,
                room=5,
                randomized=False,
                skip_reason="vanilla_drop_table (DropTable_Obj_Heart)",
            )
            eng.index.actors_by_banc["DodongoCavern"] = [vanilla_pot]
            eng.index.actors_by_hash[555555] = [vanilla_pot]

            # Tick 1: Baseline attach in DodongoCavern as Adult
            snap1 = {
                "bool": {900001: True, SEQUENCE_IS_CHILDHOOD: False, 700111: False, 700333: False, 700999: False},
                "bool64": {},
                "bool64_complete": True,
                "int": {RUPEE_INT_HASH: 150},
                "enum": {},
                "strings": {CURRENT_BANC_STR_HASH: "DodongoCavern"},
                "vectors": {PLAYER_CURRENT_POS_VEC_HASH: (11.0, 100.0, 21.0)},
            }
            evs1 = eng.poll_once(snapshot_override=snap1)
            self.assertTrue(eng.connected)
            self.assertEqual(evs1[-1].kind, "SYSTEM")

            # Verify nearby radar finds the vanilla skipped pot at ~1.4m
            radar = eng.nearby_actors(max_dist=10.0)
            self.assertEqual(len(radar), 1)
            self.assertFalse(radar[0]["randomized"])
            self.assertIn("DropTable_Obj_Heart", radar[0]["skip_reason"])

            # Pin baseline for raw flag watch
            eng.pin_flag_baseline()

            # Force pre-collection states to simulate:
            # - DodongoCavern#pots#111 is BLOCKED (triggers OUT_OF_LOGIC_COLLECTION!)
            # - HountedWasteland#crates#222 is available ONLY as child (triggers WRONG_AGE_COLLECTION as adult!)
            # - GoronCity#shop#Shop_BombBundle_01#4 is available (expected 10r, spend 25r -> SHOP_PRICE_MISMATCH!)
            # - DodongoCavern#999 is UNKNOWN (triggers UNKNOWN_LOGIC_COLLECTED!)
            eng.last_check_states = {
                "DodongoCavern#pots#111": {"completed": False, "access": "blocked", "available_ages": (), "missing_souls": ()},
                "HountedWasteland#crates#222": {"completed": False, "access": "available", "available_ages": ("child",), "missing_souls": ()},
                "GoronCity#shop#Shop_BombBundle_01#4": {"completed": False, "access": "available", "available_ages": ("adult",), "missing_souls": ()},
                "DodongoCavern#999": {"completed": False, "access": "unknown", "available_ages": (), "missing_souls": ()},
            }

            snap2 = {
                "bool": {
                    900001: True,
                    SEQUENCE_IS_CHILDHOOD: False,
                    700111: True,
                    700333: True,
                    700999: True,
                    424242: True,  # unknown raw bool flag
                },
                "bool64": {222: True, 555555: True},
                "bool64_complete": True,
                "int": {RUPEE_INT_HASH: 125},  # spent 25r instead of 10r
                "enum": {},
                "strings": {CURRENT_BANC_STR_HASH: "DodongoCavern"},
                "vectors": {PLAYER_CURRENT_POS_VEC_HASH: (11.0, 100.0, 21.0)},
            }
            eng.poll_once(snapshot_override=snap2)

            self.assertEqual(eng.pots_broken_count, 1)
            self.assertEqual(eng.crates_env_broken_count, 2)  # 1 randomized crate + 1 vanilla pot bool64
            self.assertEqual(eng.shop_purchases_count, 1)
            self.assertEqual(eng.checks_collected_count, 4)

            anom_codes = {a.code for a in eng.anomalies}
            self.assertIn("OUT_OF_LOGIC_COLLECTION", anom_codes)
            self.assertIn("WRONG_AGE_COLLECTION", anom_codes)
            self.assertIn("UNKNOWN_LOGIC_COLLECTED", anom_codes)
            self.assertIn("SHOP_PRICE_MISMATCH", anom_codes)

            # Verify baseline diff catches raw bool 424242
            diffs = eng.diff_since_baseline()
            self.assertTrue(any(d["hash"] == "424242" for d in diffs))

            # Verify Markdown report & Discord summary
            md_path = eng.export_markdown_report()
            self.assertTrue(md_path.is_file())
            md_txt = md_path.read_text(encoding="utf-8")
            self.assertIn("OUT_OF_LOGIC_COLLECTION", md_txt)
            self.assertIn("SHOP_PRICE_MISMATCH", md_txt)

            discord_txt = eng.build_discord_summary()
            self.assertLessEqual(len(discord_txt), 2000)
            self.assertIn("OUT_OF_LOGIC_COLLECTION", discord_txt)

    def test_title_screen_auto_rebind_and_save_load_burst_suppression(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            wrong_sdir = self._make_seed(tmp_p / "wrong")
            # Active profile seed with a different seed_id & seed_marker=900002, plus DreamWorld filler
            active_sdir = self._make_seed(tmp_p / "active")
            tr = json.loads((active_sdir / "tracking.json").read_text(encoding="utf-8"))
            ch = json.loads((active_sdir / "checks.json").read_text(encoding="utf-8"))
            mf = json.loads((active_sdir / "manifest.json").read_text(encoding="utf-8"))
            mf["seed_id"] = "activeprofile99999999999999999999"
            tr["seed_id"] = mf["seed_id"]
            tr["seed_marker"] = 900002
            ch["checks"].append(
                {"id": "DreamWorld#15858708076894317041", "name": "DreamWorld Chest 1", "region": "Dream World (remake)", "randomized": True}
            )
            tr["checks"]["DreamWorld#15858708076894317041"] = {
                "collection": {"type": "bool", "hash": "700888"},
                "reward": "Blue Rupee",
                "item": "Rupees (5)",
                "actor": "TBox_Rupee_Blue",
                "logic": "junk",
                "location": None,
            }
            (active_sdir / "manifest.json").write_text(json.dumps(mf), encoding="utf-8")
            (active_sdir / "checks.json").write_text(json.dumps(ch), encoding="utf-8")
            (active_sdir / "tracking.json").write_text(json.dumps(tr), encoding="utf-8")

            eng = LogicDebuggerEngine(seed_dir=wrong_sdir, nup_path=None, log_dir=tmp_p / "logs")
            eng.extra_candidate_seeds = [active_sdir]

            # 1) Launch at Title Screen (banc="", no seed_marker True yet)
            snap_title = {
                "bool": {SEQUENCE_IS_CHILDHOOD: False},
                "bool64": {},
                "bool64_complete": True,
                "int": {RUPEE_INT_HASH: 0},
                "enum": {},
                "strings": {CURRENT_BANC_STR_HASH: ""},
                "vectors": {},
            }
            eng.poll_once(snapshot_override=snap_title)
            self.assertEqual(eng.index.seed_marker, 900001)

            # 2) Load active profile save into DodongoCavern with 3 already-completed checks -> auto-rebinds & ZERO anomalies!
            snap_loaded = {
                "bool": {
                    900002: True,
                    SEQUENCE_IS_CHILDHOOD: False,
                    700111: True,
                    700333: True,
                    700999: True,
                },
                "bool64": {},
                "bool64_complete": True,
                "int": {RUPEE_INT_HASH: 250},
                "enum": {},
                "strings": {CURRENT_BANC_STR_HASH: "DodongoCavern"},
                "vectors": {PLAYER_CURRENT_POS_VEC_HASH: (-25.0, 97.0, -90.0)},
            }
            eng.poll_once(snapshot_override=snap_loaded)
            self.assertEqual(eng.index.seed_marker, 900002)
            self.assertEqual(len(eng.anomalies), 0)
            self.assertEqual(eng.checks_collected_count, 3)
            # DreamWorld intentional filler must NOT trigger JUNK_UNMAPPED_LOGIC
            junk_ids = {s.check_id for s in eng.index.static_issues if s.code == "JUNK_UNMAPPED_LOGIC"}
            self.assertNotIn("DreamWorld#15858708076894317041", junk_ids)
            self.assertIn("DodongoCavern#999", junk_ids)

            # 3) Return to Title Screen (flags cleared) and reload same save -> [SAVE LOAD SYNC] suppresses burst!
            eng.poll_once(snapshot_override=snap_title)
            evs_reload = eng.poll_once(snapshot_override=snap_loaded)
            self.assertEqual(len(eng.anomalies), 0)
            self.assertTrue(any("[SAVE LOAD SYNC]" in e.summary for e in evs_reload))

            # 4) Shattering a randomized pot (bool64[111]=True before bool[700111] pickup) logs SHATTERED, not VANILLA
            snap_unbroken = dict(snap_loaded, bool=(snap_loaded["bool"] | {700111: False}))
            eng.poll_once(snapshot_override=snap_unbroken)
            snap_shattered = dict(snap_unbroken, bool64={111: True}, int={RUPEE_INT_HASH: 50})
            evs_shatter = eng.poll_once(snapshot_override=snap_shattered)
            summaries = [e.summary for e in evs_shatter]
            self.assertTrue(any("[POTS SHATTERED]" in s for s in summaries))
            self.assertTrue(any("Rupees -200" in s for s in summaries))

    def test_shop_conflict_lists_purchased_and_vanilla_item_with_delayed_payment(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            sdir = self._make_seed(tmp_p)
            ch = json.loads((sdir / "checks.json").read_text(encoding="utf-8"))
            tr = json.loads((sdir / "tracking.json").read_text(encoding="utf-8"))
            ch["checks"].append(
                {
                    "id": "Market#shop#Shop_BombBundle_01#4",
                    "name": "Market Bazaar Item 2 (child)",
                    "region": "Market",
                    "randomized": True,
                }
            )
            tr["checks"]["Market#shop#Shop_BombBundle_01#4"] = {
                "collection": {"type": "bool", "hash": "700444"},
                "reward": "Blue Rupee",
                "item": "Rupees (5)",
                "actor": "Shop_Rando_TBox_Rupee_Blue",
                "logic": "group",
                "location": "Remake|Market#shop#Shop_BombBundle_01#4",
            }
            (sdir / "checks.json").write_text(json.dumps(ch), encoding="utf-8")
            (sdir / "tracking.json").write_text(json.dumps(tr), encoding="utf-8")

            eng = LogicDebuggerEngine(seed_dir=sdir, nup_path=None, log_dir=tmp_p / "logs")

            # Tick 1: Attach in Market as Child with 106 Rupees
            snap1 = {
                "bool": {900001: True, SEQUENCE_IS_CHILDHOOD: True, 700444: False},
                "bool64": {},
                "bool64_complete": True,
                "int": {RUPEE_INT_HASH: 106},
                "enum": {},
                "strings": {CURRENT_BANC_STR_HASH: "Market_Child"},
                "vectors": {PLAYER_CURRENT_POS_VEC_HASH: (20.1, 100.4, 16.1)},
            }
            eng.poll_once(snapshot_override=snap1)
            eng.last_check_states["Market#shop#Shop_BombBundle_01#4"] = {
                "completed": False,
                "access": "blocked",
                "available_ages": (),
                "missing_souls": (),
            }

            # Tick 2: Buy Market Bazaar Item 2 while solver marks it BLOCKED; Rupees have not deducted yet (106 -> 106)
            snap2 = dict(snap1, bool=(snap1["bool"] | {700444: True}))
            eng.poll_once(snapshot_override=snap2)
            self.assertEqual(len(eng.anomalies), 1)
            anom = eng.anomalies[0]
            self.assertEqual(anom.code, "OUT_OF_LOGIC_COLLECTION")
            self.assertEqual(anom.planned_item, "Rupees (5)")
            self.assertIn("Bombs (5)", anom.vanilla_expected)
            self.assertIn("Shop_BombBundle_01", anom.vanilla_expected)
            # Shuffled shop slots have vanilla SoldOutGameData cleared by limit_shop_stock.
            self.assertEqual(eng.index.shops_by_id["Market#shop#Shop_BombBundle_01#4"].sold_out_gate, "")
            self.assertIn("Purchased item='Rupees (5)'", anom.explanation)
            self.assertIn("Shop_Rando_TBox_Rupee_Blue", anom.explanation)
            self.assertIn("Bombs (5)", anom.explanation)

            # Tick 3: 2 seconds later dialogue closes and Rupees drop 106 -> 71 (-35r net = 40r gross minus +5r reward!)
            snap3 = dict(snap2, int={RUPEE_INT_HASH: 71})
            evs3 = eng.poll_once(snapshot_override=snap3)
            self.assertTrue(any("[SHOP PAYMENT]" in e.summary and "paid=40r" in e.summary for e in evs3))
            self.assertEqual(eng.index.shops_by_id["Market#shop#Shop_BombBundle_01#4"].observed_paid, 40)
            self.assertEqual(anom.observed_paid, 40)
            self.assertTrue(any(a.code == "SHOP_PRICE_MISMATCH" and "Rupees (5)" in a.explanation for a in eng.anomalies))

            discord = eng.build_discord_summary()
            self.assertIn("got='Rupees (5)'", discord)
            self.assertIn("Bombs (5)", discord)
            self.assertIn("paid=40r", discord)

    def test_fake_traps_and_transient_strings_not_counted_as_inventory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            sdir = self._make_seed(tmp_p)
            ch = json.loads((sdir / "checks.json").read_text(encoding="utf-8"))
            tr = json.loads((sdir / "tracking.json").read_text(encoding="utf-8"))
            ch["checks"].extend(
                [
                    {"id": "Market#pots#801", "name": "Market Pot Trap Shield", "region": "Market", "randomized": True},
                    {"id": "Market#pots#802", "name": "Market Pot Trap Lullaby", "region": "Market", "randomized": True},
                    {"id": "Market#pots#803", "name": "Market Pot Ice Trap", "region": "Market", "randomized": True},
                ]
            )
            tr["checks"]["Market#pots#801"] = {
                "collection": {"type": "bool", "hash": "700801"},
                "reward": "Trap: Mirror Shield #2",
                "item": "Trap: Mirror Shield #2",
                "actor": "Obj_Rando_Item_Trap_MirrorShield2",
                "logic": "group",
                "location": "Remake|Market#pots#801",
            }
            tr["checks"]["Market#pots#802"] = {
                "collection": {"type": "bool", "hash": "700802"},
                "reward": "Trap: Zeldas Lullaby",
                "item": "Trap: Zeldas Lullaby",
                "actor": "Obj_RandoWater_Item_Trap_Lullaby",
                "logic": "group",
                "location": "Remake|Market#pots#802",
            }
            tr["checks"]["Market#pots#803"] = {
                "collection": {"type": "bool", "hash": "700803"},
                "reward": "Ice Trap",
                "item": "Ice Trap",
                "actor": "Obj_TBox_A_04",
                "logic": "group",
                "location": "Remake|Market#pots#803",
            }
            (sdir / "checks.json").write_text(json.dumps(ch), encoding="utf-8")
            (sdir / "tracking.json").write_text(json.dumps(tr), encoding="utf-8")

            eng = LogicDebuggerEngine(seed_dir=sdir, nup_path=None, log_dir=tmp_p / "logs")
            snap1 = {
                "bool": {900001: True, SEQUENCE_IS_CHILDHOOD: True, 700801: False, 700802: False, 700803: False},
                "bool64": {},
                "bool64_complete": True,
                "int": {RUPEE_INT_HASH: 20},
                "enum": {},
                "strings": {CURRENT_BANC_STR_HASH: "Market_Child"},
                "vectors": {PLAYER_CURRENT_POS_VEC_HASH: (12.0, 102.0, 55.0)},
            }
            eng.poll_once(snapshot_override=snap1)
            for cid in ("Market#pots#801", "Market#pots#802", "Market#pots#803"):
                eng.last_check_states[cid] = {"completed": False, "access": "available", "available_ages": ("child",), "missing_souls": ()}

            # Pick up all 3 traps while transient UI/Shop strings hold Weapon_Shield_Mirror & Item_Bottle_RedPotion & Song_Lullaby
            snap2 = {
                "bool": {900001: True, SEQUENCE_IS_CHILDHOOD: True, 700801: True, 700802: True, 700803: True},
                "bool64": {},
                "bool64_complete": True,
                "int": {RUPEE_INT_HASH: 20},
                "enum": {},
                "strings": {
                    CURRENT_BANC_STR_HASH: "Market_Child",
                    0x58E02405: "Weapon_Shield_Mirror",   # UI_MessageTargetActorName (transient)
                    0x7620EAF1: "Item_Bottle_RedPotion",  # Shop_SelectItemName (transient)
                    0x63BB68B9: "Song_Lullaby",           # Scrub_Business_TempItemName_00 (transient)
                },
                "vectors": {PLAYER_CURRENT_POS_VEC_HASH: (12.0, 102.0, 55.0)},
            }
            evs2 = eng.poll_once(snapshot_override=snap2)

            # None of the fake traps or transient strings may appear in inventory or emit Inventory updated
            self.assertNotIn("Mirror Shield", eng.current_inventory)
            self.assertNotIn("Zeldas Lullaby", eng.current_inventory)
            self.assertNotIn("Trap: Zeldas Lullaby", eng.current_inventory)
            self.assertNotIn("Ice Trap", eng.current_inventory)
            self.assertEqual(eng.current_inventory.get("Bottle", 0), 0)
            self.assertFalse(any(e.kind == "ITEM" and "Inventory updated:" in e.summary for e in evs2))
            trap_evs = [e for e in evs2 if e.details.get("is_trap")]
            self.assertEqual(len(trap_evs), 3)
            self.assertTrue(all("[TRAP]" in e.summary for e in trap_evs))

            # Meanwhile, a real saved equipment slot string (PlayerStatus.EquipShield = 0xEE463235) DOES count!
            snap3 = dict(snap2, strings={CURRENT_BANC_STR_HASH: "Market_Child", 0xEE463235: "Weapon_Shield_Mirror"})
            evs3 = eng.poll_once(snapshot_override=snap3)
            self.assertEqual(eng.current_inventory.get("Mirror Shield"), 1)
            self.assertTrue(any(e.kind == "ITEM" and "Mirror Shield: 0->1" in e.summary for e in evs3))

    def test_multi_prize_minigame_auto_win_logic(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            sdir = self._make_seed(tmp_p)
            ch = json.loads((sdir / "checks.json").read_text(encoding="utf-8"))
            tr = json.loads((sdir / "tracking.json").read_text(encoding="utf-8"))
            ch["checks"].extend(
                [
                    {"id": "npc#Market Bombchu Bowling First Prize", "name": "Market Bombchu Bowling First Prize", "region": "Market", "randomized": True},
                    {"id": "npc#Market Bombchu Bowling Second Prize", "name": "Market Bombchu Bowling Second Prize", "region": "Market", "randomized": True},
                    {"id": "npc#GF HBA 1000 Points", "name": "GF HBA 1000 Points", "region": "Gerudo's Fortress", "randomized": True},
                    {"id": "npc#GF HBA 1500 Points", "name": "GF HBA 1500 Points", "region": "Gerudo's Fortress", "randomized": True},
                ]
            )
            tr["checks"]["npc#Market Bombchu Bowling First Prize"] = {
                "collection": {"type": "bool", "hash": "700901"},
                "reward": "Green Rupee",
                "item": "Rupee (1)",
                "actor": "TBox_Rupee_Green",
                "logic": "exact",
                "location": "Remake|npc#Market Bombchu Bowling First Prize",
            }
            tr["checks"]["npc#Market Bombchu Bowling Second Prize"] = {
                "collection": {"type": "bool", "hash": "700902"},
                "reward": "Blue Rupee",
                "item": "Rupees (5)",
                "actor": "TBox_Rupee_Blue",
                "logic": "exact",
                "location": "Remake|npc#Market Bombchu Bowling Second Prize",
            }
            tr["checks"]["npc#GF HBA 1000 Points"] = {
                "collection": {"type": "bool", "hash": "700903"},
                "reward": "Piece of Heart",
                "item": "Piece of Heart",
                "actor": "Obj_Heart_Piece",
                "logic": "exact",
                "location": "Remake|npc#GF HBA 1000 Points",
            }
            tr["checks"]["npc#GF HBA 1500 Points"] = {
                "collection": {"type": "bool", "hash": "700904"},
                "reward": "Bow",
                "item": "Bow",
                "actor": "Item_Quiver_Medium",
                "logic": "exact",
                "location": "Remake|npc#GF HBA 1500 Points",
            }
            (sdir / "checks.json").write_text(json.dumps(ch), encoding="utf-8")
            (sdir / "tracking.json").write_text(json.dumps(tr), encoding="utf-8")

            eng = LogicDebuggerEngine(seed_dir=sdir, nup_path=None, log_dir=tmp_p / "logs")
            snap1 = {
                "bool": {900001: True, SEQUENCE_IS_CHILDHOOD: True, 700901: False, 700902: False, 700903: False, 700904: False},
                "bool64": {},
                "bool64_complete": True,
                "int": {RUPEE_INT_HASH: 100},
                "enum": {},
                "strings": {CURRENT_BANC_STR_HASH: "Market_Child"},
                "vectors": {PLAYER_CURRENT_POS_VEC_HASH: (-25.0, 100.0, 9.5)},
            }
            eng.poll_once(snapshot_override=snap1)

            # 1) Child wins Bombchu Bowling without Bomb Bag (both prizes marked blocked by N64 rule) -> ZERO anomalies!
            eng.last_check_states["npc#Market Bombchu Bowling First Prize"] = {"completed": False, "access": "blocked", "available_ages": (), "missing_souls": ()}
            eng.last_check_states["npc#Market Bombchu Bowling Second Prize"] = {"completed": False, "access": "blocked", "available_ages": (), "missing_souls": ()}
            snap2 = dict(snap1, bool=(snap1["bool"] | {700901: True, 700902: True}))
            evs2 = eng.poll_once(snapshot_override=snap2)
            self.assertEqual(len(eng.anomalies), 0)
            self.assertEqual(sum(1 for e in evs2 if "[MINIGAME AUTO-WIN:" in e.summary), 2)

            # 2) Adult wins HBA 1000 Points (available) -> chained 1500 Points (even if blocked) produces ZERO anomalies!
            snap3 = dict(
                snap2,
                bool=(snap2["bool"] | {SEQUENCE_IS_CHILDHOOD: False}),
                strings={CURRENT_BANC_STR_HASH: "GerudoFortress_Adult"},
            )
            eng.poll_once(snapshot_override=snap3)
            eng.last_check_states["npc#GF HBA 1000 Points"] = {"completed": False, "access": "available", "available_ages": ("adult",), "missing_souls": ()}
            eng.last_check_states["npc#GF HBA 1500 Points"] = {"completed": False, "access": "blocked", "available_ages": (), "missing_souls": ()}
            snap4 = dict(snap3, bool=(snap3["bool"] | {700903: True}))
            eng.poll_once(snapshot_override=snap4)
            eng.last_check_states["npc#GF HBA 1500 Points"] = {"completed": False, "access": "blocked", "available_ages": (), "missing_souls": ()}
            snap5 = dict(snap4, bool=(snap4["bool"] | {700904: True}))
            evs5 = eng.poll_once(snapshot_override=snap5)
            self.assertEqual(len(eng.anomalies), 0)
            self.assertTrue(any("[MINIGAME AUTO-WIN:" in e.summary for e in evs5))

            # 3) Wrong age on Bombchu Bowling (Adult collecting Child-only minigame) MUST STILL trigger anomaly!
            eng2 = LogicDebuggerEngine(seed_dir=sdir, nup_path=None, log_dir=tmp_p / "logs2")
            snap_adult = dict(snap1, bool=(snap1["bool"] | {SEQUENCE_IS_CHILDHOOD: False}))
            eng2.poll_once(snapshot_override=snap_adult)
            eng2.last_check_states["npc#Market Bombchu Bowling First Prize"] = {"completed": False, "access": "blocked", "available_ages": (), "missing_souls": ()}
            eng2.poll_once(snapshot_override=dict(snap_adult, bool=(snap_adult["bool"] | {700901: True})))
            self.assertEqual(len(eng2.anomalies), 1)
            self.assertEqual(eng2.anomalies[0].code, "OUT_OF_LOGIC_COLLECTION")

    def test_tier4_cows_once_shops_and_epona_flags(self) -> None:
        from oot_rando.catalog.hashing import murmur3
        from oot_rando.debugger.engine import _actor_broad_category, check_category_from_id
        from oot_rando.game.item_forms import SHOP_PRICE

        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            sdir = self._make_seed(tmp_p)
            ch = json.loads((sdir / "checks.json").read_text(encoding="utf-8"))
            tr = json.loads((sdir / "tracking.json").read_text(encoding="utf-8"))
            cow_flag_hash = murmur3("IsGet.RandoCow_KF_Links_House_Cow")
            ch["checks"].extend(
                [
                    {"id": "cow#KF Links House Cow", "name": "KF Links House Cow", "region": "Kokiri Forest", "randomized": True},
                    {"id": "KakarikoVillage#shop#Shop_ArrowBundle_01#2", "name": "Kakariko Bazaar Item 2", "region": "Kakariko Village", "randomized": True},
                ]
            )
            tr["checks"]["cow#KF Links House Cow"] = {
                "collection": {"type": "bool", "hash": str(cow_flag_hash)},
                "reward": "Bottle with Milk",
                "item": "Bottle with Milk",
                "actor": "Item_Bottle_Milk",
                "logic": "exact",
                "location": "KF Links House Cow",
            }
            tr["checks"]["KakarikoVillage#shop#Shop_ArrowBundle_01#2"] = {
                "collection": {"type": "bool", "hash": "700444"},
                "reward": "Progressive Strength Upgrade",
                "item": "Progressive Strength Upgrade",
                "actor": "Shop_RandoOnce_Strength",
                "logic": "exact",
                "location": "Kak Bazaar Item 2",
            }
            (sdir / "checks.json").write_text(json.dumps(ch), encoding="utf-8")
            (sdir / "tracking.json").write_text(json.dumps(tr), encoding="utf-8")

            eng = LogicDebuggerEngine(seed_dir=sdir, nup_path=None, log_dir=tmp_p / "logs")
            self.assertEqual(check_category_from_id("cow#KF Links House Cow"), "cow")
            self.assertEqual(_actor_broad_category({"Gyaml": "Animal_Cow"}), "cow")
            # Shop_RandoOnce_* must resolve fallback SHOP_PRICE
            self.assertEqual(
                eng.index.shops_by_id["KakarikoVillage#shop#Shop_ArrowBundle_01#2"].expected_price,
                SHOP_PRICE,
            )
            # Vanilla v1.1.1 Epona softlock fix flags must decode cleanly in flag_names
            for flag_str in ("ForbidEponaSong", "Goto_HyruleCastle_IsAfter_Step03_02_Exp", "RandoEponaSong_Ready"):
                self.assertEqual(eng.index.flag_names.get(murmur3(flag_str)), flag_str)

            # Collecting cow#KF Links House Cow while available emits [COW] check event with zero anomalies
            snap1 = {
                "bool": {900001: True, SEQUENCE_IS_CHILDHOOD: True, cow_flag_hash: False},
                "bool64": {},
                "bool64_complete": True,
                "int": {RUPEE_INT_HASH: 50},
                "enum": {},
                "strings": {CURRENT_BANC_STR_HASH: "KokiriForest_Child"},
                "vectors": {PLAYER_CURRENT_POS_VEC_HASH: (-44.5, 118.4, 16.6)},
            }
            eng.poll_once(snapshot_override=snap1)
            eng.last_check_states["cow#KF Links House Cow"] = {
                "completed": False,
                "access": "available",
                "available_ages": ("child", "adult"),
                "missing_souls": (),
            }
            snap2 = dict(snap1, bool=(snap1["bool"] | {cow_flag_hash: True, murmur3("ForbidEponaSong"): False}))
            evs = eng.poll_once(snapshot_override=snap2)
            self.assertEqual(len(eng.anomalies), 0)
            self.assertTrue(any("[COW]" in e.summary and "KF Links House Cow" in e.summary for e in evs))

    def test_bow_gated_arrows_and_patch_revision_audit(self) -> None:
        from oot_rando.catalog.hashing import murmur3

        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            sdir = self._make_seed(tmp_p)
            mf = json.loads((sdir / "manifest.json").read_text(encoding="utf-8"))
            mf["patch_revision"] = 3
            (sdir / "manifest.json").write_text(json.dumps(mf), encoding="utf-8")

            eng_old = LogicDebuggerEngine(seed_dir=sdir, nup_path=None, log_dir=tmp_p / "logs_old")
            self.assertTrue(any(iss.code == "LEGACY_PATCH_REVISION" for iss in eng_old.index.static_issues))

            from oot_rando.randomizer.randomizer_core import PATCH_REVISION
            mf["patch_revision"] = PATCH_REVISION
            mf["skips"] = {
                "bow_gated_arrows": {"gate": {"entry": "RandoBowGate"}},
                "cows": [{"flag": "RandoCow.s1.LLR_Cow"}],
                "auto_skip_cutscenes": {"bypassed_timelines": ["Dm_Kokiri_0075", "Dm_Hylia_0040"]},
            }
            (sdir / "manifest.json").write_text(json.dumps(mf), encoding="utf-8")

            eng = LogicDebuggerEngine(seed_dir=sdir, nup_path=None, log_dir=tmp_p / "logs_new")
            self.assertFalse(any(iss.code == "LEGACY_PATCH_REVISION" for iss in eng.index.static_issues))
            for flag_str in (
                "RandoHeldArrow.Fire",
                "IsGet.Item_Held_Fire",
                "PouchData.Item_Held_Fire.StockNum",
                "Forbid_MelodyGet_Epona",
                "RandoCow.s1.LLR_Cow",
                "HavePlayedEvent.Dm_Kokiri_0075",
                "HavePlayedEvent.Dm_Hylia_0040",
            ):
                self.assertEqual(eng.index.flag_names.get(murmur3(flag_str)), flag_str)

            # Baseline tick as Adult without Bow or Fire Arrows
            snap1 = {
                "bool": {
                    900001: True,
                    SEQUENCE_IS_CHILDHOOD: False,
                    0x69EC28BE: False,  # IsGet.Weapon_Range_Bow
                    0x936068B2: False,  # RandoHeldArrow.Fire
                    0xD9561910: False,  # IsGet.Item_Held_Fire
                },
                "bool64": {},
                "bool64_complete": True,
                "int": {RUPEE_INT_HASH: 50},
                "enum": {},
                "strings": {CURRENT_BANC_STR_HASH: "LakeHylia_Adult"},
                "vectors": {PLAYER_CURRENT_POS_VEC_HASH: (0.0, 0.0, 0.0)},
            }
            eng.poll_once(snapshot_override=snap1)
            self.assertEqual(eng.parked_arrows, [])

            # Acquire Fire Arrows WITHOUT Bow -> parked in RandoHeldArrow.Fire, annotated unstrung
            snap2 = dict(
                snap1,
                bool=(snap1["bool"] | {0x936068B2: True, 0xD9561910: True}),
            )
            evs_divert = eng.poll_once(snapshot_override=snap2)
            self.assertEqual(eng.parked_arrows, ["Fire Arrows"])
            self.assertEqual(eng.current_inventory.get("Fire Arrows"), 1)
            self.assertEqual(eng.current_inventory.get("Bow", 0), 0)
            self.assertTrue(
                any("Fire Arrows: 0->1 [unstrung" in e.summary for e in evs_divert if e.kind == "ITEM")
            )

            # Acquire Fairy Bow -> RandoHeldArrow.Fire clears, parked_arrows becomes empty
            snap3 = dict(
                snap2,
                bool=(snap2["bool"] | {0x69EC28BE: True, 0x936068B2: False}),
                int=(snap2["int"] | {0x938D56BF: 1}),
            )
            eng.poll_once(snapshot_override=snap3)
            self.assertEqual(eng.parked_arrows, [])
            self.assertEqual(eng.current_inventory.get("Bow"), 1)
            self.assertEqual(eng.current_inventory.get("Fire Arrows"), 1)


if __name__ == "__main__":
    unittest.main()
