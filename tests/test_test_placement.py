"""Team test seeds (full_randomizer.OOTRR_TEST_PLACE): an item swapped onto a location."""
import _src_path  # noqa: F401
import unittest

from oot_rando.randomizer import full_randomizer as fr


class TestPlacement(unittest.TestCase):
    def setUp(self):
        self.shuffled = {'a': {'kind': 'exact', 'ap': ['DMT Great Fairy Reward']},
                         'b': {'kind': 'exact', 'ap': ['KF Midos Top Left Chest']}}

    def test_parse(self):
        self.assertEqual(fr.test_placements({}), [])
        self.assertEqual(fr.test_placements({fr.TEST_PLACE_ENV: 'X=Heart Container; Y = Bow'}),
                         [('X', 'Heart Container'), ('Y', 'Bow')])
        with self.assertRaises(fr.FillError):
            fr.test_placements({fr.TEST_PLACE_ENV: 'no item'})

    def test_swap(self):
        placed = {'a': 'Bow', 'b': 'Heart Container'}
        fr.apply_test_placements(placed, self.shuffled, [('DMT Great Fairy Reward', 'Heart Container')])
        self.assertEqual(placed, {'a': 'Heart Container', 'b': 'Bow'})

    def test_absent_item_replaces_a_minor_one(self):
        placed = {'a': 'Bow', 'b': 'Red Rupee'}
        fr.apply_test_placements(placed, self.shuffled, [('DMT Great Fairy Reward', 'Gold Rupee')])
        self.assertEqual(placed, {'a': 'Gold Rupee', 'b': 'Bow'})      # the Bow kept, the red rupee gone

    def test_missing(self):
        with self.assertRaises(fr.FillError):
            fr.apply_test_placements({'a': 'Bow', 'b': 'Bow'}, self.shuffled, [('DMT Great Fairy Reward', 'Heart Container')])
        with self.assertRaises(fr.FillError):
            fr.apply_test_placements({'a': 'Bow'}, self.shuffled, [('Nowhere', 'Bow')])


if __name__ == '__main__':
    unittest.main()
