import _src_path  # noqa: F401  (src on sys.path)
import json
import os
import struct
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from oot_rando.gui.party_save_card import (
    clear_save_summary_cache,
    load_party_card_snapshot,
    reconcile_party_card_summary,
    save_party_card_snapshot,
    summarize_party_save,
)
from oot_rando.parties import PartyLibrary
from oot_rando.randomizer.randomizer_core import Settings
from oot_rando.tracker import game_overlay
from oot_rando.tracker.auto_tracker import (
    GOLD_TOKEN_INT_HASH,
    MAX_LIFE_INT_HASH,
    POUCH_BOTTLE_INT_HASHES,
    TrackerSession,
    resolve_bottle_count,
)
from oot_rando.tracker.live_memory import (
    ENUM_ENTRY_SIZE,
    ENUM_MGR_OFFSET,
    ENUM_PROBE,
    ENUM_VAL_OFFSET,
    GAMEDATA_SLOT,
    INT_ENTRY_SIZE,
    INT_MGR_OFFSET,
    INT_PROBE,
    INT_VAL_OFFSET,
    LiveGameData,
    LiveUnavailable,
    SEQUENCE_IS_CHILDHOOD,
)
from test_preflight_paths_and_onboarding import _make_fake_seed


def _pack_scalar_table(values, *, size=16, entry_size=40, val_offset=28, signed=True):
    table = bytearray(size * 8)
    entries = bytearray(len(values) * entry_size)
    fmt = "<i" if signed else "<I"
    for idx, (key, val) in enumerate(values.items()):
        slot = key % size
        while struct.unpack_from("<I", table, slot * 8)[0]:
            slot = (slot + 1) % size
        struct.pack_into("<II", table, slot * 8, key, idx)
        struct.pack_into(fmt, entries, idx * entry_size + val_offset, val)
    return bytes(table), bytes(entries)


class _FakeRegionMemory:
    def __init__(self, regions):
        self.regions = regions

    def attach(self):
        pass

    def close(self):
        pass

    def read(self, guest, size):
        for start, data in self.regions.items():
            if start <= guest and guest + size <= start + len(data):
                return data[guest - start : guest - start + size]
        raise LiveUnavailable(hex(guest))


class TestLiveOverlayAndSaveCardSync(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_live_gamedata_reads_ints_and_enums_and_updates_digest(self):
        bools = {SEQUENCE_IS_CHILDHOOD: True, 777: True}
        ints = {
            INT_PROBE: 116,
            POUCH_BOTTLE_INT_HASHES[0]: 1,
            POUCH_BOTTLE_INT_HASHES[1]: 1,
            GOLD_TOKEN_INT_HASH: 6,
            MAX_LIFE_INT_HASH: 20,
        }
        enums = {ENUM_PROBE: 3194609225, 0xA0029837: 2894634965}

        def build_img(rupees_val):
            cur_ints = {**ints, INT_PROBE: rupees_val}
            b_tbl = bytearray(16 * 8)
            b_ent = bytearray(len(bools) * 24)
            for i, (k, v) in enumerate(bools.items()):
                s = k % 16
                while struct.unpack_from("<I", b_tbl, s * 8)[0]:
                    s = (s + 1) % 16
                struct.pack_into("<II", b_tbl, s * 8, k, i)
                b_ent[i * 24 + 22] = int(v)
            i_tbl, i_ent = _pack_scalar_table(cur_ints, entry_size=INT_ENTRY_SIZE, val_offset=INT_VAL_OFFSET, signed=True)
            e_tbl, e_ent = _pack_scalar_table(enums, entry_size=ENUM_ENTRY_SIZE, val_offset=ENUM_VAL_OFFSET, signed=False)
            holder, mgr = 0x1000, 0x2000
            hdr = bytearray(0x400)
            struct.pack_into("<I", hdr, 16, len(bools))
            struct.pack_into("<Q", hdr, 24, 0x5000)
            struct.pack_into("<Q", hdr, 32, 0x4000)
            struct.pack_into("<I", hdr, 44, 16)
            struct.pack_into("<I", hdr, INT_MGR_OFFSET + 0x08, len(cur_ints))
            struct.pack_into("<Q", hdr, INT_MGR_OFFSET + 0x10, 0x7000)
            struct.pack_into("<Q", hdr, INT_MGR_OFFSET + 0x18, 0x6000)
            struct.pack_into("<I", hdr, INT_MGR_OFFSET + 0x24, 16)
            struct.pack_into("<I", hdr, ENUM_MGR_OFFSET + 0x08, len(enums))
            struct.pack_into("<Q", hdr, ENUM_MGR_OFFSET + 0x10, 0x9000)
            struct.pack_into("<Q", hdr, ENUM_MGR_OFFSET + 0x18, 0x8000)
            struct.pack_into("<I", hdr, ENUM_MGR_OFFSET + 0x24, 16)
            return {
                GAMEDATA_SLOT: struct.pack("<Q", holder),
                holder: struct.pack("<Q", mgr),
                mgr: bytes(hdr),
                0x4000: bytes(b_tbl),
                0x5000: bytes(b_ent),
                0x6000: i_tbl,
                0x7000: i_ent,
                0x8000: e_tbl,
                0x9000: e_ent,
            }

        snap1 = LiveGameData(_FakeRegionMemory(build_img(116))).snapshot()
        snap2 = LiveGameData(_FakeRegionMemory(build_img(136))).snapshot()
        self.assertEqual(snap1["int"][INT_PROBE], 116)
        self.assertEqual(snap2["int"][INT_PROBE], 136)
        self.assertEqual(snap1["int"][POUCH_BOTTLE_INT_HASHES[1]], 1)
        self.assertEqual(snap1["enum"][0xA0029837], 2894634965)
        self.assertNotEqual(snap1["sha256"], snap2["sha256"])

    def test_unequipped_two_bottles_and_echo_gem_resolve_identically_across_overlay_and_save_card(self):
        snap_unequipped = {
            "bool": {999: True, 101: True},
            "bool64": {},
            "bool64_complete": True,
            "int": {
                POUCH_BOTTLE_INT_HASHES[0]: 1,
                POUCH_BOTTLE_INT_HASHES[1]: 1,
                POUCH_BOTTLE_INT_HASHES[2]: 0,
                INT_PROBE: 116,
                GOLD_TOKEN_INT_HASH: 6,
                MAX_LIFE_INT_HASH: 16,
                0xF3B14CE2: 1,
            },
            "enum": {0xBC32CE24: 583476108, 0xA0029837: 583476108, 0x6BEE602D: 3194609225},
            "strings": {},
            "sha256": "disk-sha",
            "mtime_ns": 1_700_000_000_000_000_000,
        }
        self.assertEqual(resolve_bottle_count(snap_unequipped, Counter({"Bottle": 1}), starting_bottles=1, collected_bottles=0), 2)
        snap_enum_only = {"bool": {}, "enum": {0xA0029837: 2894634965}, "strings": {}}
        self.assertEqual(resolve_bottle_count(snap_enum_only, Counter(), starting_bottles=0, collected_bottles=0), 2)

        ov = game_overlay.overlay_model({"Echo Gem": 1, "Bottle": 2}, {"Stone of Agony", "Bottle"}, {"Stone of Agony", "Bottle"}, [], {})
        ov_echo = next(c for r in ov["cells"] for c in r if c["item"] == "Stone of Agony")
        self.assertEqual(ov_echo["state"], "owned")
        self.assertEqual(ov_echo["label"], "Echo Gem")

        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            seed_dir = _make_fake_seed(base / "seed", Settings("seed-echo"))
            mf = json.loads((seed_dir / "manifest.json").read_text(encoding="utf-8"))
            mf["starting"] = [{"item": "Bottle", "actor": "Item_Bottle"}]
            (seed_dir / "manifest.json").write_text(json.dumps(mf), encoding="utf-8")
            saves_dir = base / "saves"
            (saves_dir / "slot_01").mkdir(parents=True)
            (saves_dir / "slot_01" / "progress.sav").write_bytes(b"sav")
            tracking = {
                "seed_marker": 999,
                "inventory": [{"hash": "101", "item": "Bottle", "count": 1}],
                "checks": {"c1": {"item": "Hover Boots", "collection": {"type": "bool", "hash": "201"}}},
            }
            (seed_dir / "tracking.json").write_text(json.dumps(tracking), encoding="utf-8")
            clear_save_summary_cache()
            with mock.patch("oot_rando.tracker.party_save_data.load_snapshot", return_value=snap_unequipped):
                card = summarize_party_save(seed_dir, saves_dir)
            self.assertEqual(sum(1 for b in card["bottles"] if b["owned"]), 2)
            self.assertEqual(card["rupees"], 116)
            self.assertEqual(card["skulltulas"], 6)
            self.assertEqual(card["hearts"], 4)
            # Echo Gem lives exclusively in card["upgrades"] (no duplicate in base card["items"])
            self.assertFalse(any(c["item"] == "Stone of Agony" for row in card["items"] for c in row))
            echo_cells = [c for c in card["upgrades"] if c["item"] == "Stone of Agony"]
            self.assertTrue(echo_cells and echo_cells[0]["state"] == "owned")

    @mock.patch("oot_rando.parties.running_game", return_value=None)
    def test_live_session_mirrors_to_party_card_and_snapshots_on_longshot_close(self, _mock_game):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            import hashlib
            seed_dir = _make_fake_seed(base / "seed", Settings("seed-live"))
            mf = json.loads((seed_dir / "manifest.json").read_text(encoding="utf-8"))
            seed_id = str(mf["seed_id"])
            tracking = {
                "schema_version": 1,
                "seed_id": seed_id,
                "seed_marker": 555,
                "inventory": [{"hash": "101", "item": "Bottle", "count": 1}, {"hash": "102", "item": "Hover Boots", "count": 1}],
                "checks": {"c1": {"item": "Hover Boots", "collection": {"type": "bool", "hash": "201"}}},
            }
            raw_tracking = json.dumps(tracking).encode("utf-8")
            (seed_dir / "tracking.json").write_bytes(raw_tracking)
            mf["tracking"] = {"sha256": hashlib.sha256(raw_tracking).hexdigest(), "size": len(raw_tracking)}
            mf["starting"] = [{"item": "Bottle", "actor": "Item_Bottle"}]
            (seed_dir / "manifest.json").write_text(json.dumps(mf), encoding="utf-8")
            mods = base / "Longshot" / "mods"
            mods.mkdir(parents=True)
            (base / "Longshot" / "romfs").mkdir(parents=True)
            (base / "Longshot" / "image.bin").write_bytes(b"port")
            save_acct = base / "xdg" / "longshot" / "save" / "5a3c9e1f0b7d24680000000000000001"
            lib = PartyLibrary(base / "Parties")
            party = lib.create("LiveRun", seed_dir, mods, save_acct)
            lib.activate(party["id"])
            sav = save_acct / "slot_01" / "progress.sav"
            sav.parent.mkdir(parents=True, exist_ok=True)
            sav.write_bytes(b"sav")

            disk_snap = {
                "bool": {555: True, 101: True, 102: False, 201: False},
                "bool64": {},
                "bool64_complete": True,
                "int": {POUCH_BOTTLE_INT_HASHES[0]: 1, POUCH_BOTTLE_INT_HASHES[1]: 0, INT_PROBE: 25},
                "enum": {},
                "strings": {},
                "sha256": "disk-v1",
                "mtime_ns": 1_700_000_000_000_000_000,
            }
            live_state = {"running": True}

            class _ToggleLive:
                def snapshot(self):
                    if not live_state["running"]:
                        raise LiveUnavailable("game not running")
                    return {
                        "bool": {555: True, 101: True, 102: True, 201: True},
                        "bool64": {},
                        "bool64_complete": True,
                        "int": {POUCH_BOTTLE_INT_HASHES[0]: 1, POUCH_BOTTLE_INT_HASHES[1]: 1, INT_PROBE: 185},
                        "enum": {},
                        "sha256": "live-v2",
                    }

            with mock.patch("oot_rando.tracker.auto_tracker.load_snapshot", side_effect=lambda _p: {k: (dict(v) if isinstance(v, dict) else v) for k, v in disk_snap.items()}):
                sess = TrackerSession(seed_dir, "slot_01", save_path=str(sav), live=_ToggleLive(), manual_directory=lib.tracker_dir(party["id"]))
                sess.refresh()
                self.assertTrue(sess.live_connected)
                inv_live, _, _ = sess.inventory()
                self.assertEqual(inv_live["Bottle"], 2)
                self.assertEqual(inv_live["Rupees"], 185)
                self.assertEqual(inv_live["Hover Boots"], 1)
                live_card = sess.party_card_summary()
                self.assertTrue(live_card["live_active"])
                self.assertEqual(sum(1 for b in live_card["bottles"] if b["owned"]), 2)
                self.assertEqual(live_card["rupees"], 185)
                self.assertEqual(live_card["done"], 1)

                # Simulate Longshot closing: both overlay inventory and party card keep the end-of-run snapshot
                live_state["running"] = False
                sess.refresh()
                self.assertFalse(sess.live_connected)
                inv_closed, _, _ = sess.inventory()
                self.assertEqual(inv_closed["Bottle"], 2)
                self.assertEqual(inv_closed["Rupees"], 185)
                self.assertEqual(inv_closed["Hover Boots"], 1)
                closed_card = sess.party_card_summary()
                self.assertFalse(closed_card["live_active"])
                self.assertEqual(sum(1 for b in closed_card["bottles"] if b["owned"]), 2)
                self.assertEqual(closed_card["rupees"], 185)
                self.assertEqual(closed_card["done"], 1)

                tdir = lib.tracker_dir(party["id"])
                save_party_card_snapshot(tdir, seed_id, closed_card)
                loaded_snap = load_party_card_snapshot(tdir, seed_id)
                reconciled = reconcile_party_card_summary(
                    {"started": True, "saved_mtime_ns": disk_snap["mtime_ns"], "bottles": [], "rupees": 25, "done": 0},
                    loaded_snap,
                )
                self.assertEqual(reconciled["rupees"], 185)
                self.assertEqual(sum(1 for b in reconciled["bottles"] if b["owned"]), 2)
                # Once a newer save is written on disk (mtime > base_save_mtime_ns), disk save wins
                newer_disk = {"started": True, "saved_mtime_ns": disk_snap["mtime_ns"] + 5_000_000_000, "bottles": [{"owned": True}] * 3, "rupees": 250, "done": 2}
                reconciled_newer = reconcile_party_card_summary(newer_disk, loaded_snap)
                self.assertEqual(reconciled_newer["rupees"], 250)

                # Also verify live-only tracking when no progress.sav exists on disk yet
                live_state["running"] = True
                sess_no_sav = TrackerSession(seed_dir, "slot_00", save_path="", live=_ToggleLive(), manual_directory=tdir)
                sess_no_sav.refresh()
                self.assertTrue(sess_no_sav.live_connected)
                self.assertEqual(sess_no_sav.inventory()[0]["Bottle"], 2)
                self.assertEqual(sess_no_sav.inventory()[0]["Rupees"], 185)
                live_state["running"] = False
                sess_no_sav.refresh()
                self.assertFalse(sess_no_sav.live_connected)
                self.assertEqual(sess_no_sav.inventory()[0]["Bottle"], 2)
                self.assertEqual(sess_no_sav.inventory()[0]["Rupees"], 185)

                # Verify PartiesPageQt live mirroring and run_end snapshotting
                from oot_rando.gui_qt.parties_page_qt import PartiesPageQt
                from oot_rando.gui_qt.state import QtAppState
                with (
                    mock.patch.object(QtAppState, "read_app_state", return_value={"parties_enabled": True, "parties_root": str(lib.root)}),
                    mock.patch.object(QtAppState, "write_app_state", lambda *_a, **_kw: None),
                    mock.patch.object(QtAppState, "auto_detect_missing_paths", lambda _self: None),
                    mock.patch.object(QtAppState, "follow_newest_save", lambda _self: False),
                ):
                    st = QtAppState()
                    st.party_context = dict(party)
                    st.artifact = seed_dir
                    st.mods = str(mods)
                    st.save_path = str(sav)
                    page = PartiesPageQt(st, on_new_party=lambda: None)
                    page.party_library = lib
                    page._parties_enabled = True
                    page.on_tracker_party_snapshot(live_card, "live")
                    _sk, _p, live_prep, err1 = page._prepare_party_entry(lib.get(party["id"]))
                    self.assertEqual(err1, "")
                    self.assertTrue(live_prep["live_active"])
                    self.assertEqual(live_prep["rupees"], 185)
                    self.assertEqual(sum(1 for b in live_prep["bottles"] if b["owned"]), 2)
                    page.on_tracker_party_snapshot(closed_card, "run_end")
                    _sk2, _p2, closed_prep, err2 = page._prepare_party_entry(lib.get(party["id"]))
                    self.assertEqual(err2, "")
                    self.assertFalse(closed_prep["live_active"])
                    self.assertEqual(closed_prep["rupees"], 185)
                    self.assertEqual(sum(1 for b in closed_prep["bottles"] if b["owned"]), 2)
                    page.close()


if __name__ == "__main__":
    unittest.main()
