"""Named seed presets retain custom settings and interoperate with the dev file."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import _src_path  # noqa: F401

from oot_rando.logic import rando_options
from oot_rando.randomizer.randomizer_core import Settings
from oot_rando.randomizer.seed_loadouts import SeedLoadoutStore


class SeedLoadoutTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / 'seed_loadouts.json'
        self.store = SeedLoadoutStore(self.path)
        self.settings = Settings(
            'Original seed', randomize_chests=False, open_forest=False,
            skip_auto_dialogues=False, skip_locked_cutscenes=True,
            economy_preset='custom', custom_rupee_replacements={'Rupee (1)': ['Bombs (5)']},
            full=dict(rando_options.preset('ap_defaults'), spiritual_stones='vanilla',
                      start_inventory_from_pool={'Hover Boots': 1}),
        ).validate()

    def test_create_load_update_and_delete(self):
        self.assertEqual(self.store.read()['loadouts'], {})
        name = self.store.save('  Mon réglage  ', self.settings)
        self.assertEqual(name, 'Mon réglage')
        record = self.store.read()['loadouts'][name]
        self.assertNotIn('seed', record)
        self.assertNotIn('archipelago', record)
        self.assertEqual(self.store.read()['active'], name)
        again = SeedLoadoutStore(self.path)
        restored, notes = again.load(name, 'A different seed')
        expected = self.settings.to_dict() | {'seed': 'A different seed'}
        self.assertEqual(restored.to_dict(), expected)
        self.assertEqual(restored.full, self.settings.full)
        self.assertFalse(notes)
        self.assertEqual(again.load(name, '')[0].seed, '')

        self.settings.open_forest = True
        with self.assertRaisesRegex(ValueError, 'already has this name'):
            again.save(name, self.settings)
        self.assertFalse(again.load(name, 'x')[0].open_forest)
        again.save(name, self.settings, overwrite=True)
        self.assertTrue(again.load(name, 'x')[0].open_forest)
        self.store.delete(name)
        self.assertEqual(again.read()['loadouts'], {})
        self.assertEqual(again.read()['active'], '')

    def test_dev_values_and_unknown_metadata_survive_a_main_update(self):
        name = 'Shared'
        self.path.write_text(json.dumps({
            'schema_version': 1, 'active': name, 'unknown_root': {'keep': True},
            'loadouts': {name: {
                'open_forest': False, 'linked_mod_loadout': 'Keep this pairing dormant',
                'in_game_toasts': True, 'full': {'dev_only': 'keep', 'starting_age': 'adult',
                                                'big_poe_random': True, 'shuffle_boss_rewards': False},
            }, 'Other': {'data': 'untouched'}},
        }), encoding='utf-8')
        current, notes = self.store.load(name, 'test')
        self.assertEqual(current.full['starting_age'], 'adult')
        self.assertEqual(current.full['big_poe_count'], 'random')
        self.assertTrue(current.full['open_door_of_time'])
        self.assertTrue(current.skip_chest_cutscenes)
        self.assertEqual(notes, ['Ignored obsolete/unknown option: dev_only'])
        self.store.save(name, current, overwrite=True)
        doc = self.store.read()
        shared = doc['loadouts'][name]
        self.assertEqual(shared['linked_mod_loadout'], 'Keep this pairing dormant')
        self.assertTrue(shared['in_game_toasts'])
        self.assertEqual(shared['full']['dev_only'], 'keep')
        self.assertEqual(doc['unknown_root'], {'keep': True})
        self.assertEqual(doc['loadouts']['Other'], {'data': 'untouched'})

    def test_preserves_corrupt_file_and_misnamed_directory(self):
        self.path.write_text('{...', encoding='utf-8')
        with self.assertRaises(ValueError):
            self.store.save('No overwrite', self.settings)
        self.assertEqual(self.path.read_text(encoding='utf-8'), '{...')
        self.path.unlink()
        self.path.mkdir()
        other = self.path / 'unrelated.txt'
        other.write_text('leave me alone', encoding='utf-8')
        store = SeedLoadoutStore(self.path)
        store.save('Nested', self.settings)
        self.assertEqual(store.path, self.path / 'seed_loadouts.json')
        self.assertEqual(other.read_text(encoding='utf-8'), 'leave me alone')

    def test_tk_handlers_restore_options_without_overwriting_seed_name(self):
        from oot_rando.gui.randomizer_gui import Application

        app = Application.__new__(Application)
        app.root = None
        app.saved_presets = self.store
        app.saved_preset_choice = Mock()
        app.saved_preset_choice.get.return_value = 'My preset'
        app.seed = Mock()
        app.seed.get.return_value = 'Keep seed'
        app.get_settings = Mock(return_value=self.settings)
        app.apply_settings = Mock()
        app.refresh_saved_presets = Mock()
        app.notify = Mock()
        app.show_notice = Mock()

        with patch('oot_rando.gui.randomizer_gui.simpledialog.askstring', return_value='My preset'):
            app.save_current_preset()
        app.get_settings.assert_called_once_with(for_preset=True)
        app.load_saved_preset()
        settings = app.apply_settings.call_args.args[0]
        self.assertEqual(settings.seed, 'Keep seed')
        self.assertEqual(settings.full, self.settings.full)
        self.assertFalse(settings.open_forest)
        self.assertEqual(app.saved_presets.read()['active'], 'My preset')
        app.show_notice.assert_not_called()
        with patch('oot_rando.gui.randomizer_gui.messagebox.askyesno', return_value=True):
            app.delete_saved_preset()
        self.assertEqual(self.store.read()['loadouts'], {})
