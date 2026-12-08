import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from oot_rando.gui.party_save_card import _SONG_ICON_TOKENS
from oot_rando.parties import PartyLibrary, normalize_save_account_path, validate_save_root
from oot_rando.paths import resource
from oot_rando.randomizer.randomizer_core import Settings
SEED_KIND = "oot_randomizer_seed"
from oot_rando.tracker.auto_tracker import default_party_save_account


from test_preflight_paths_and_onboarding import _make_fake_seed


class PartySavesAndSongIconsTests(unittest.TestCase):
    def test_all_13_song_icons_exist_including_scarecrow(self):
        icons_dir = resource("gui", "icons")
        self.assertTrue((icons_dir / "Song_Scarecrow_Empty.png").is_file())
        tokens = set(_SONG_ICON_TOKENS.values())
        self.assertEqual(len(tokens), 13)
        for tok in sorted(tokens):
            icon_path = icons_dir / (tok + ".png")
            self.assertTrue(icon_path.is_file(), f"Missing song icon: {icon_path}")
            self.assertGreater(icon_path.stat().st_size, 1000)

    def test_save_work_normalizes_to_save_account(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            work_acct = base / "longshot" / "save-work" / "5a3c9e1f0b7d24680000000000000001"
            expected = (base / "longshot" / "save" / "5a3c9e1f0b7d24680000000000000001").resolve()
            self.assertEqual(normalize_save_account_path(work_acct).resolve(), expected)
            self.assertEqual(validate_save_root(work_acct), expected)

    @mock.patch("oot_rando.parties.running_game", return_value=None)
    def test_active_and_parked_preflight_ignore_save_work_mirror(self, _mock_game):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            lib = PartyLibrary(base / "Parties")
            mods = base / "Longshot" / "mods"
            mods.mkdir(parents=True)
            (base / "Longshot" / "romfs").mkdir(parents=True)
            (base / "Longshot" / "image.bin").write_bytes(b"port")
            save_acct = base / "xdg" / "longshot" / "save" / "5a3c9e1f0b7d24680000000000000001"
            work_acct = base / "xdg" / "longshot" / "save-work" / "5a3c9e1f0b7d24680000000000000001"
            (work_acct / "slot_00").mkdir(parents=True)
            (work_acct / "slot_00" / "progress.sav").write_bytes(b"work-sav")
            (work_acct.parent / "5a3c9e1f0b7d24680000000000000001.lock").write_bytes(b"")

            s1 = Settings("seed-alpha")
            seed1 = _make_fake_seed(base / "staged1", s1)
            p1 = lib.create("Alpha", seed1, mods, save_acct)
            lib.activate(p1["id"])
            (save_acct / "slot_00").mkdir(parents=True, exist_ok=True)
            (save_acct / "slot_00" / "progress.sav").write_bytes(b"live-sav")

            s2 = Settings("seed-beta")
            active = lib.get(lib.active_id)
            lib.preflight_generation("Beta", mods, Path(active["saves"]), s2)

            lib.deactivate()
            self.assertFalse(save_acct.exists())
            self.assertFalse((work_acct / "slot_00").exists())

            other_work = save_acct.parent.parent / "save-work" / save_acct.name
            (other_work / "slot_00").mkdir(parents=True)
            (other_work / "slot_00" / "progress.sav").write_bytes(b"stale")
            healed = lib.migrate_saves_directory(mods)
            self.assertEqual(healed, [])
            self.assertEqual(Path(lib.get(p1["id"])["saves"]), save_acct.resolve())

            old_xdg = os.environ.get("XDG_DATA_HOME")
            try:
                os.environ["XDG_DATA_HOME"] = str(base / "xdg")
                with mock.patch("oot_rando.tracker.auto_tracker.default_port_save_roots", return_value=[other_work.parent]),                      mock.patch("oot_rando.tracker.auto_tracker.save_roots", return_value=[other_work.parent]):
                    inferred = default_party_save_account(mods)
                self.assertIsNotNone(inferred)
                self.assertEqual(inferred.resolve(), save_acct.resolve())
            finally:
                if old_xdg is None:
                    os.environ.pop("XDG_DATA_HOME", None)
                else:
                    os.environ["XDG_DATA_HOME"] = old_xdg
            lib.preflight_generation("Gamma", mods, save_acct, Settings("seed-gamma"))




    def test_clear_save_summary_cache_reflects_modified_save(self):
        from oot_rando.gui.party_save_card import clear_save_summary_cache, summarize_party_save
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            seed_dir = base / "seed"
            seed_dir.mkdir(parents=True)
            saves_dir = base / "saves"
            slot_dir = saves_dir / "slot_00"
            slot_dir.mkdir(parents=True)
            sav = slot_dir / "progress.sav"
            sav.write_bytes(b"v1")
            with mock.patch("oot_rando.tracker.party_save_data.load_snapshot", return_value={"strings": {"0": "Zeldas Lullaby"}}) as mock_load:
                s1 = summarize_party_save(seed_dir, saves_dir)
                self.assertTrue(s1["started"])
                self.assertEqual(mock_load.call_count, 1)
                sav.write_bytes(b"v2-longer")
                st = sav.stat()
                os.utime(sav, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))
                s2 = summarize_party_save(seed_dir, saves_dir)
                self.assertNotEqual(s2["saved_mtime_ns"], s1["saved_mtime_ns"])
                self.assertEqual(mock_load.call_count, 2)
                summarize_party_save(seed_dir, saves_dir)
                self.assertEqual(mock_load.call_count, 2)
                clear_save_summary_cache()
                s3 = summarize_party_save(seed_dir, saves_dir)
                self.assertEqual(s3["saved_mtime_ns"], s2["saved_mtime_ns"])
                self.assertEqual(mock_load.call_count, 3)


if __name__ == "__main__":
    unittest.main()
