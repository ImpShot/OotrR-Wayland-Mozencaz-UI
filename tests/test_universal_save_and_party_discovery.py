import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_SRC = str(Path(__file__).resolve().parents[1] / "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

from oot_rando.tracker import auto_tracker  # noqa: E402


class UniversalSaveRootsTests(unittest.TestCase):
    def test_save_roots_includes_windows_appdata_and_localappdata_without_port_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            roaming = Path(tmp) / "Roaming"
            local = Path(tmp) / "Local"
            env = {"APPDATA": str(roaming), "LOCALAPPDATA": str(local)}
            with mock.patch.dict(os.environ, env, clear=False), mock.patch.object(auto_tracker, "linux_data_home", return_value=None), mock.patch.object(auto_tracker, "macos_app_support", return_value=None):
                roots = auto_tracker.save_roots(None, None)
            self.assertIn(roaming / "Longshot" / "save", roots)
            self.assertIn(local / "Longshot" / "save", roots)

    def test_save_roots_includes_linux_xdg_data_home_without_port_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            xdg = Path(tmp) / "share"
            with mock.patch.dict(os.environ, {"APPDATA": "", "LOCALAPPDATA": ""}, clear=False), mock.patch.object(auto_tracker, "linux_data_home", return_value=xdg), mock.patch.object(auto_tracker, "macos_app_support", return_value=None):
                roots = auto_tracker.save_roots(None, None)
            self.assertIn(xdg / "longshot" / "save", roots)
            self.assertIn(xdg / "Longshot" / "save", roots)

    def test_save_roots_includes_macos_app_support_without_port_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            app_sup = Path(tmp) / "AppSupport"
            with mock.patch.dict(os.environ, {"APPDATA": "", "LOCALAPPDATA": ""}, clear=False), mock.patch.object(auto_tracker, "linux_data_home", return_value=None), mock.patch.object(auto_tracker, "macos_app_support", return_value=app_sup):
                roots = auto_tracker.save_roots(None, None)
            self.assertIn(app_sup / "Longshot" / "save", roots)
            self.assertIn(app_sup / "longshot" / "save", roots)


class PartyAutoEnableAndMergedSeedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        cls._app = QApplication.instance() or QApplication(sys.argv[:1])

    def test_parties_auto_enabled_when_key_missing_and_library_populated(self):
        from oot_rando.gui_qt.parties_page_qt import PartiesPageQt
        from oot_rando.gui_qt.state import QtAppState
        from oot_rando.parties import PartyLibrary

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Parties"
            root.mkdir(parents=True)
            pdir = root / "p1"
            pdir.mkdir()
            (pdir / "party.json").write_text(json.dumps({"id": "p1", "name": "Run 1", "mods": tmp, "saves": tmp, "mod_name": "OoT_Randomizer_1234", "seed_id": "1234"}), encoding="utf-8")
            (root / "library.json").write_text(json.dumps({"version": 1, "active": "p1"}), encoding="utf-8")
            written = {}
            with mock.patch.object(QtAppState, "read_app_state", return_value={"parties_root": str(root)}), mock.patch.object(QtAppState, "write_app_state", side_effect=lambda **kw: written.update(kw)):
                st = QtAppState()
                page = PartiesPageQt(st, on_new_party=lambda: None)
                self.assertTrue(page._parties_enabled)
                self.assertIsInstance(page.party_library, PartyLibrary)
                self.assertTrue(written.get("parties_enabled"))
                page.deleteLater()

    def test_parties_respects_explicit_false(self):
        from oot_rando.gui_qt.parties_page_qt import PartiesPageQt
        from oot_rando.gui_qt.state import QtAppState

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Parties"
            root.mkdir(parents=True)
            pdir = root / "p1"
            pdir.mkdir()
            (pdir / "party.json").write_text(json.dumps({"id": "p1", "name": "Run 1", "mods": tmp, "saves": tmp, "mod_name": "OoT_Randomizer_1234", "seed_id": "1234"}), encoding="utf-8")
            (root / "library.json").write_text(json.dumps({"version": 1, "active": "p1"}), encoding="utf-8")
            with mock.patch.object(QtAppState, "read_app_state", return_value={"parties_root": str(root), "parties_enabled": False}), mock.patch.object(QtAppState, "write_app_state"):
                st = QtAppState()
                page = PartiesPageQt(st, on_new_party=lambda: None)
                self.assertFalse(page._parties_enabled)
                page.deleteLater()

    def test_parties_enabled_by_default_on_fresh_install_even_when_library_empty(self):
        from oot_rando.gui_qt.parties_page_qt import PartiesPageQt
        from oot_rando.gui_qt.setup_page import SetupPage
        from oot_rando.gui_qt.state import QtAppState

        with tempfile.TemporaryDirectory() as tmp:
            empty_root = Path(tmp) / "Parties"
            empty_root.mkdir(parents=True)
            written = {}
            with mock.patch.object(QtAppState, "read_app_state", return_value={"parties_root": str(empty_root)}), mock.patch.object(QtAppState, "write_app_state", side_effect=lambda **kw: written.update(kw)):
                st = QtAppState()
                page = PartiesPageQt(st, on_new_party=lambda: None)
                setup = SetupPage(st)
                self.assertTrue(page._parties_enabled)
                self.assertTrue(setup.parties_cb.isChecked())
                self.assertTrue(written.get("parties_enabled"))
                setup.deleteLater()
                page.deleteLater()

    def test_discover_parties_root_searches_parent_workspace_when_running_inside_dist(self):
        from oot_rando.gui_qt.state import discover_parties_root

        with tempfile.TemporaryDirectory() as tmp:
            workspace = Path(tmp)
            dist_app = workspace / "repo" / "dist" / "OoT-Randomizer-linux"
            dist_app.mkdir(parents=True)
            sib_parties = workspace / "OoT-Randomizer-linux" / "Parties"
            pdir = sib_parties / "p1"
            pdir.mkdir(parents=True)
            (pdir / "party.json").write_text(json.dumps({"id": "p1", "name": "Run 1"}), encoding="utf-8")
            (sib_parties / "library.json").write_text(json.dumps({"version": 1, "active": "p1"}), encoding="utf-8")
            with mock.patch("oot_rando.paths.app_dir", return_value=dist_app):
                found = discover_parties_root("")
            self.assertEqual(found.resolve(), sib_parties.resolve())



class PatchRevisionRegenTests(unittest.TestCase):
    def test_missing_patch_revision_on_current_app_version_triggers_regeneration(self):
        from oot_rando import __version__ as APP_VERSION
        from oot_rando.randomizer.artifact import regeneration_settings
        from oot_rando.randomizer.randomizer_core import PATCH_REVISION, Settings

        settings = Settings("bombchu-fix-seed")
        pre_fix_manifest = {
            "app_version": APP_VERSION,
            "settings": settings.to_dict(),
        }
        rebuilt = regeneration_settings(pre_fix_manifest)
        self.assertIsNotNone(rebuilt)
        self.assertEqual(rebuilt.seed, "bombchu-fix-seed")

        up_to_date_manifest = dict(pre_fix_manifest, patch_revision=PATCH_REVISION)
        self.assertIsNone(regeneration_settings(up_to_date_manifest))

        older_rev_manifest = dict(pre_fix_manifest, patch_revision=PATCH_REVISION - 1)
        self.assertIsNotNone(regeneration_settings(older_rev_manifest))

    def test_seeds_prior_to_0_8_5_are_never_regenerated(self):
        from oot_rando.randomizer.artifact import MIN_REGENERATION_VERSION, regeneration_settings
        from oot_rando.randomizer.randomizer_core import Settings

        self.assertEqual(MIN_REGENERATION_VERSION, "0.8.5")
        base = {"settings": Settings("legacy").to_dict()}
        self.assertIsNone(regeneration_settings(base))
        for old_ver in ("0.7.0", "0.7.3", "0.8.0", "0.8.4", "0.8.5-beta.1"):
            mf = dict(base, app_version=old_ver, patch_revision=0)
            self.assertIsNone(regeneration_settings(mf))
            self.assertIsNone(regeneration_settings(mf, current_version="0.8.6"))
            self.assertIsNone(regeneration_settings(mf, current_version="0.9.0"))
    def test_newer_app_version_never_offers_downgrade_regen_even_without_patch_revision(self):
        from oot_rando.randomizer.artifact import regeneration_settings
        from oot_rando.randomizer.randomizer_core import Settings

        manifest = {
            "app_version": "99.0.0",
            "settings": Settings("future-seed").to_dict(),
        }
        self.assertIsNone(regeneration_settings(manifest))

if __name__ == "__main__":
    unittest.main()
