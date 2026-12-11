"""Tests for live D-pad quick-swap state extraction and overlay integration."""
import _src_path  # noqa: F401
import unittest

from oot_rando.catalog.hashing import murmur3
from oot_rando.tracker import dpad_state as ds
from oot_rando.tracker import game_overlay


class DpadStateTests(unittest.TestCase):
    def test_child_dpad_state_masks_ocarina_and_trade_cycle(self):
        snap = {
            'bool': {
                ds.AGE_HASH: True,
                murmur3('IsGet.Armor_Child_Mask_Keaton'): True,
                murmur3('IsGet.Armor_Child_Mask_Bunny'): True,
                murmur3('IsGet.Armor_GlassTruth'): True,
                murmur3('IsGet.Armor_Adult_HeavyBoot'): True,
                murmur3('IsGet.Item_Ocarina_Fairy'): True,
                ds.ACTIVE_HEAD_HASH: True,
                ds.ACTIVE_BOOT_HASH: True,
            },
            'int': {
                murmur3('PouchData.Item_AlarmCucco.StockNum'): 1,
                murmur3('PouchData.Item_WeirdEgg.StockNum'): 1,
                murmur3('PouchData.Item_ZeldaLetter.StockNum'): 1,
                murmur3('PouchData.Item_ClaimCheck.StockNum'): 1,
            },
            'enum': {
                ds.ASSIGN_CHILD_HASH: murmur3('WeirdEgg'),
                ds.ASSIGN_ADULT_HASH: murmur3('ClaimCheck'),
            },
            'strings': {
                ds.EQUIP_HEAD_HASH: 'Armor_Child_GlassTruth',
                ds.EQUIP_BOOT_HASH: 'Armor_Adult_HeavyBoot',
            },
        }
        st = ds.read_dpad_state(snap)
        self.assertEqual(st['age'], 'child')
        self.assertEqual(st['up']['actor'], 'Armor_GlassTruth')
        self.assertEqual(st['up']['label'], 'Lens')
        self.assertTrue(st['up']['active'])
        self.assertEqual(st['up']['owned'], 3)
        self.assertTrue(st['up']['dual'])
        # Boots unavailable as Child
        self.assertEqual(st['down']['owned'], 0)
        self.assertFalse(st['down']['active'])
        # Ocarina owned
        self.assertEqual(st['left']['actor'], 'Item_Ocarina_Fairy')
        self.assertEqual(st['left']['owned'], 1)
        # Child trade item actively equipped (WeirdEgg is 2/3)
        self.assertEqual(st['right']['actor'], 'Item_WeirdEgg')
        self.assertEqual(st['right']['label'], 'Egg')
        self.assertTrue(st['right']['active'])
        self.assertEqual(st['right']['index'], 2)
        self.assertEqual(st['right']['owned'], 3)
        self.assertTrue(st['right']['dual'])

        # Switching assigned trade item updates signature immediately
        sig1 = ds.dpad_signature(st)
        snap['enum'][ds.ASSIGN_CHILD_HASH] = murmur3('ZeldaLetter')
        st2 = ds.read_dpad_state(snap)
        self.assertEqual(st2['right']['actor'], 'Item_ZeldaLetter')
        self.assertEqual(st2['right']['index'], 3)
        self.assertNotEqual(sig1, ds.dpad_signature(st2))

        # Consuming AlarmCucco shrinks held count to 2 and shifts WeirdEgg to 1/2
        snap['int'][murmur3('PouchData.Item_AlarmCucco.StockNum')] = 0
        snap['enum'][ds.ASSIGN_CHILD_HASH] = murmur3('WeirdEgg')
        st3 = ds.read_dpad_state(snap)
        self.assertEqual(st3['right']['owned'], 2)
        self.assertEqual(st3['right']['index'], 1)

    def test_adult_dpad_state_boots_lens_and_adult_trades(self):
        snap = {
            'bool': {
                ds.AGE_HASH: False,
                murmur3('IsGet.Armor_GlassTruth'): True,
                murmur3('IsGet.Armor_Adult_HeavyBoot'): True,
                murmur3('IsGet.Armor_Adult_HoverBoot'): True,
                murmur3('IsGet.Item_Ocarina_Time'): True,
                ds.ACTIVE_HEAD_HASH: False,
                ds.ACTIVE_BOOT_HASH: True,
            },
            'int': {
                murmur3('PouchData.Item_PocketEgg.StockNum'): 1,
                murmur3('PouchData.Item_CojiroCucco.StockNum'): 1,
                murmur3('PouchData.Item_ClaimCheck.StockNum'): 1,
                murmur3('PouchData.Item_AlarmCucco.StockNum'): 1,
            },
            'enum': {
                ds.ASSIGN_ADULT_HASH: murmur3('ClaimCheck'),
            },
            'strings': {
                ds.EQUIP_BOOT_HASH: 'Armor_Adult_HoverBoot',
            },
        }
        st = ds.read_dpad_state(snap)
        self.assertEqual(st['age'], 'adult')
        self.assertEqual(st['up']['actor'], 'Armor_GlassTruth')
        self.assertEqual(st['up']['owned'], 1)
        self.assertFalse(st['up']['active'])
        self.assertEqual(st['down']['actor'], 'Armor_Adult_HoverBoot')
        self.assertTrue(st['down']['active'])
        self.assertEqual(st['down']['owned'], 2)
        self.assertEqual(st['left']['actor'], 'Item_Ocarina_Time')
        self.assertEqual(st['right']['actor'], 'Item_ClaimCheck')
        self.assertEqual(st['right']['label'], 'Claim')
        self.assertTrue(st['right']['active'])
        self.assertEqual(st['right']['index'], 3)
        self.assertEqual(st['right']['owned'], 3)

    def test_non_trade_assigned_falls_back_to_first_held_inactive(self):
        snap = {
            'bool': {ds.AGE_HASH: True},
            'int': {murmur3('PouchData.Item_ZeldaLetter.StockNum'): 1},
            'enum': {ds.ASSIGN_CHILD_HASH: murmur3('Bomb')},
            'strings': {},
        }
        st = ds.read_dpad_state(snap)
        self.assertEqual(st['right']['actor'], 'Item_ZeldaLetter')
        self.assertFalse(st['right']['active'])
        self.assertEqual(st['right']['index'], 0)
        self.assertEqual(st['right']['owned'], 1)

    def test_overlay_model_and_icons_include_dpad(self):
        icons = set(game_overlay.all_icon_names())
        for expected in ('Item_AlarmCucco', 'Item_WeirdEgg', 'Item_ZeldaLetter',
                         'Item_PocketEgg', 'Item_CojiroCucco', 'Item_ClaimCheck',
                         'Armor_Child_Mask_Keaton', 'Armor_Child_Mask_Truth'):
            self.assertIn(expected, icons)
        m = game_overlay.overlay_model({}, set(), set(), [], {})
        self.assertIn('dpad', m)
        self.assertTrue(m['dpad']['right']['dual'])
        self.assertTrue(m['dpad']['up']['dual'])
        self.assertTrue(m['dpad']['down']['dual'])


if __name__ == '__main__':
    unittest.main()
