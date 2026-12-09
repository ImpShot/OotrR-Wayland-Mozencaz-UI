"""Longshot 4/Launcher 2 profile installs, without a game/NUP dependency."""
import _src_path  # noqa: F401
import json
from pathlib import Path
import tempfile
import tomllib
import unittest
from unittest.mock import patch

from oot_rando.longshot_v4 import (COMPANION_MOD_FOLDER, COMPANION_MOD_ID, COMPANION_PERMISSIONS,
                                  make_mod_id, profile_edit_lock, read_profile_json, register_install)
from oot_rando.pc_port import normalize_port_mods_dir
from oot_rando.randomizer import mods_folder, qol_install
from oot_rando.randomizer.randomizer_core import Settings


def companion_row():
    return {'id': COMPANION_MOD_ID, 'path': 'mods/' + COMPANION_MOD_FOLDER, 'on': True,
            'granted': list(COMPANION_PERMISSIONS)}


class LongshotV4InstallTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.home = self.root / 'Longshot' / 'data'
        self.profile = self.home / 'profiles' / 'p-a123'
        self.profile.mkdir(parents=True)
        self.profile_file = self.profile / 'profile.json'
        self.mods = self.profile / 'mods'
        self.original = {'v': 1, 'name': 'Adventure', 'game': 'my-current-game.nup',
                         'future': {'things': [1, 2]},
                         'mods': [{'id': 'some/remote', 'version': '2.0.0', 'on': True,
                                   'granted': {'keep': True}}]}
        self.write_profile(self.original)

    def write_profile(self, data):
        self.profile_file.write_text(json.dumps(data), encoding='utf-8')

    def test_native_install_replaces_only_randomizer_activation(self):
        def generate(nup, dest, settings, report, **kwargs):
            (dest / 'romfs').mkdir(parents=True)
            (dest / 'romfs' / 'resource').write_text(settings.seed, encoding='utf-8')

        mode = Settings('v4-install')
        self.assertEqual(normalize_port_mods_dir(self.profile), str(self.mods))
        self.assertEqual(mods_folder.validate_mod_directory(self.mods), self.mods)
        self.assertEqual(mods_folder.validate_mod_directory(self.profile), self.mods)
        self.assertFalse(self.mods.exists(), 'browsing paths does not write anything')
        self.mods.mkdir()
        old = 'OoT_Randomizer_old'
        self.write_profile(dict(self.original, mods=[*self.original['mods'],
            {'id': 'local/oot_randomizer_old', 'path': 'mods/' + old, 'on': True},
            {'id': 'local/oot_qol', 'path': 'mods/OoT_QoL', 'on': True}]))
        with patch.object(mods_folder, 'read_artifact', return_value=({'files': {'resource': {}}}, {})):
            result = mods_folder.generate_in_mods('dummy.nup', self.profile, mode, generate=generate)
        actual = read_profile_json(self.profile)
        self.assertEqual({key: value for key, value in actual.items() if key != 'mods'},
                         {key: value for key, value in self.original.items() if key != 'mods'})
        self.assertEqual(actual['mods'], [
            companion_row(),
            self.original['mods'][0],
            {'id': 'local/oot_randomizer_old', 'path': 'mods/' + old, 'on': False},
            {'id': 'local/oot_qol', 'path': 'mods/OoT_QoL', 'on': False},
            {'id': make_mod_id(result.name), 'path': 'mods/' + result.name, 'on': True},
        ])
        self.assertTrue((self.mods / COMPANION_MOD_FOLDER / 'mod.toml').is_file())
        metadata = tomllib.loads((result / 'mod.toml').read_text(encoding='utf-8'))
        self.assertEqual(metadata, {'id': actual['mods'][-1]['id'], 'name': 'OoT Randomizer',
                                    'version': '1.0.0', 'order': 'last'})
        self.assertEqual((result / 'romfs' / 'resource').read_text(encoding='utf-8'), 'v4-install')

    def test_conflict_never_registers_generated_seed(self):
        foreign = self.mods / 'Foreign' / 'romfs'
        foreign.mkdir(parents=True)
        (foreign / 'same').write_text('keep', encoding='utf-8')
        original = self.profile_file.read_bytes()
        def gen(nup, destination, settings, report, **kwargs):
            (destination / 'romfs').mkdir(parents=True)
        with patch.object(mods_folder, 'read_artifact', return_value=({'files': {'same': {}}}, {})):
            with self.assertRaisesRegex(ValueError, 'Foreign'):
                mods_folder.generate_in_mods('dummy.nup', self.profile, Settings('conflict'),
                                             generate=gen, archive=self.root / 'archive')
        self.assertEqual(self.profile_file.read_bytes(), original)
        self.assertEqual((foreign / 'same').read_text(encoding='utf-8'), 'keep')

    def test_qol_registration_keeps_seed_enabled_and_qol_disabled(self):
        registered_seed = {'id': 'local/oot_randomizer_here', 'path': 'mods/OoT_Randomizer_here', 'on': True}
        self.write_profile(dict(self.original, mods=[companion_row(), registered_seed]))
        settings = self.profile / 'settings' / 'settings.toml'
        settings.parent.mkdir()
        original_settings = f'["{COMPANION_MOD_ID}"]\ntoasts_enabled = true\n'
        settings.write_text(original_settings, encoding='utf-8')
        with patch.object(qol_install, 'generate_qol_files', return_value=({}, {'files': {}})):
            result = qol_install.install_qol('dummy.nup', self.profile, in_game_toasts=False)
        metadata = tomllib.loads((result.folder / 'mod.toml').read_text(encoding='utf-8'))
        self.assertEqual(metadata['id'], 'local/oot_qol')
        rows = read_profile_json(self.profile)['mods']
        self.assertEqual(rows, [companion_row(), registered_seed,
                                {'id': 'local/oot_qol', 'path': 'mods/OoT_QoL', 'on': False}])
        self.assertEqual(settings.read_text(encoding='utf-8'), original_settings)

    def test_standalone_qol_enables_companion_with_the_same_toast_setting(self):
        with patch.object(qol_install, 'generate_qol_files', return_value=({}, {'files': {}})):
            qol_install.install_qol('dummy.nup', self.profile, in_game_toasts=True)
        self.assertEqual(read_profile_json(self.profile)['mods'], [
            companion_row(), self.original['mods'][0],
            {'id': 'local/oot_qol', 'path': 'mods/OoT_QoL', 'on': True},
        ])
        text = (self.profile / 'settings/settings.toml').read_text(encoding='utf-8')
        self.assertTrue(tomllib.loads(text)[COMPANION_MOD_ID]['toasts_enabled'])

    def test_schema_or_lock_errors_are_not_silently_overwritten(self):
        folder = self.mods / 'OoT_Randomizer_example'
        folder.mkdir(parents=True)
        self.profile_file.write_text('{"v":99,"untouched":true}', encoding='utf-8')
        before = self.profile_file.read_bytes()
        with self.assertRaisesRegex(ValueError, 'Unsupported'):
            register_install(folder)
        self.assertEqual(self.profile_file.read_bytes(), before)
        with profile_edit_lock(self.profile):
            with self.assertRaises(TimeoutError), profile_edit_lock(self.profile, timeout=.05):
                pass
        self.assertEqual((self.profile / '.longshot-edit.lock').read_bytes(), b'')

    def test_build_folder_never_guesses_another_launcher_profile(self):
        version = self.home / 'versions' / 'v4.1.0'
        target = version / 'builds' / 'stamp' / 'longshot-game.exe'
        target.parent.mkdir(parents=True)
        target.touch()
        (version / 'Longshot.exe').touch()
        self.assertEqual(normalize_port_mods_dir(version), str(version))
        with self.assertRaisesRegex(ValueError, 'Longshot 4 profile'):
            mods_folder.validate_mod_directory(version)
        self.assertFalse(self.mods.exists())
