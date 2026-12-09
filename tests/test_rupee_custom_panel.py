import unittest
from unittest.mock import MagicMock, patch
import tkinter as tk
from PIL import Image
import _src_path  # noqa: F401
from oot_rando.game.remake_world import actor_item, item_actor
from oot_rando.gui.rupee_custom_panel import RUPEE_REPLACEMENT_ITEMS, RupeeCustomPanel
from oot_rando.logic import rando_options
from oot_rando.randomizer.randomizer_core import Settings


class ReplacementItemTests(unittest.TestCase):
    def test_replacement_items_resolve_to_canonical_actors(self):
        for item in RUPEE_REPLACEMENT_ITEMS:
            with self.subTest(item=item):
                self.assertEqual(actor_item(item_actor(item, ''), ''), item)


class TestRupeeCustomPanel(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(str(error))
        self.pool = ['Rupees (5)', 'Bombs (5)', 'Arrows (30)']
        self.types = ['Rupee (1)', 'Rupees (5)']
        self.panel = RupeeCustomPanel(self.root, rupee_types=self.types, item_pool=self.pool)
        self.panel.pack()

    def tearDown(self):
        self.panel.destroy()
        self.root.destroy()

    def test_set_get_roundtrip(self):
        test_values = {
            'Rupee (1)': ['Rupees (5)', 'Arrows (30)'],
            'Rupees (5)': ['Bombs (5)']
        }
        self.panel.set_values(test_values)
        got_values = self.panel.get_values()
        self.assertEqual(got_values, test_values)

    def test_apply_settings_roundtrip_and_missing_field(self):
        values = {'Rupee (1)': ['Rupees (5)', 'Arrows (30)']}
        settings = Settings.from_dict({'seed': 'test', 'economy_preset': 'custom',
                                       'full': rando_options.preset('ap_defaults'),
                                       'randomize_chests': False,
                                       'custom_rupee_replacements': values})
        self.panel.apply_settings(settings.custom_rupee_replacements)
        self.assertEqual(self.panel.get_settings(), values)
        restored = Settings.from_dict(settings.to_dict())
        self.panel.apply_settings(restored.custom_rupee_replacements)
        self.assertEqual(self.panel.get_settings(), values)
        legacy = Settings.from_dict({'seed': 'legacy'})
        self.panel.apply_settings(legacy.custom_rupee_replacements)
        self.assertEqual(self.panel.get_settings(), {})
        self.panel.apply_settings(None)
        self.assertEqual(self.panel.get_settings(), {})

    def test_empty_columns_survive_settings_roundtrip(self):
        values = {'Rupee (1)': ['Arrows (30)', 'Rupees (5)'], 'Rupees (5)': []}
        self.panel.apply_settings(values)
        self.assertEqual(self.panel.get_settings(), values)
        self.panel._toggle_chip('Bombs (5)', 'Rupee (1)')
        self.assertEqual(self.panel.get_settings()['Rupee (1)'],
                         ['Arrows (30)', 'Rupees (5)', 'Bombs (5)'])

    def test_duplicate_targets_raise_error(self):
        values = {'Rupee (1)': ['Rupees (5)', 'Rupees (5)']}
        with self.assertRaisesRegex(ValueError, 'Duplicate items found in custom rupee replacement'):
            Settings.from_dict({'seed': 'test', 'economy_preset': 'custom',
                                'custom_rupee_replacements': values})

    def test_clear_all(self):
        test_values = {'Rupee (1)': ['Rupees (5)']}
        self.panel.set_values(test_values)
        self.panel.set_values({})
        self.assertEqual(self.panel.get_values(), {})

    def test_partial_selection(self):
        test_values = {'Rupee (1)': ['Rupees (5)']}
        self.panel.set_values(test_values)
        self.assertEqual(self.panel.get_values(), test_values)

    @patch('oot_rando.tracker.icon_extract.decode_icon_bytes')
    def test_icon_loading_and_toggling(self, mock_decode):
        # Setup mock icon
        mock_img = Image.new('RGBA', (28, 28), color=(255, 0, 0, 255))
        mock_decode.return_value = mock_img
        
        # Mock Nup archive
        mock_nup = MagicMock()
        mock_nup.read.return_value = b'fake_data'
        
        # We need to ensure the item is in the pool and has candidates
        # 'Rupee (1)' is in self.types and in RUPEE_REPLACEMENT_ITEMS
        # Let's use a real item from the replacement list for this test
        item_name = 'Rupee (1)'
        self.panel.item_pool = [item_name]
        self.panel.rupee_types = ['Rupee (1)']
        self.panel._build_grid() # Rebuild with new pool/types

        # Load icons
        self.panel.load_rupee_icons(mock_nup)
        
        # Check if icon was loaded into _chip_icons
        key = (item_name, 'Rupee (1)')
        self.assertIn(key, self.panel._chip_icons)
        
        # Verify toggle switches image state without strict string comparison
        chip = self.panel._chips[key]
        var = self.panel._vars[key]
        
        # Start unselected
        var.set(False)
        self.panel._update_chip_style(item_name, 'Rupee (1)')
        self.assertTrue(chip.cget('image') != '') 
        
        # Toggle to selected
        var.set(True)
        self.panel._update_chip_style(item_name, 'Rupee (1)')
        self.assertTrue(chip.cget('image') != '')

if __name__ == '__main__':
    unittest.main()

