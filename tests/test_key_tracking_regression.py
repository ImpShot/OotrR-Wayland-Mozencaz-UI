from collections import Counter
import unittest

import _src_path  # noqa: F401
from oot_rando.patching.key_adapter import boss_actor, dungeon_keys, got_flag, ring_actor
from oot_rando.patching.soul_adapter import murmur3
from oot_rando.tracker.auto_tracker import _apply_dungeon_keys


class TestKeyTrackingRegression(unittest.TestCase):
    def test_dungeon_keys_live_isget_fallback(self):
        rows = [
            {
                'folder': 'ForestTemple',
                'dungeon': 'Forest Temple',
                'small': {'total': 5, 'found': '101', 'held': '102', 'ring': '103', 'all': False},
                'boss': {'hash': '104', 'all': False},
            }
        ]
        snap = {
            'int': {},
            'bool': {
                murmur3(got_flag(ring_actor('ForestTemple'))): True,
                murmur3(got_flag(boss_actor('ForestTemple'))): True,
            },
        }
        result = dungeon_keys(rows, snap)
        self.assertEqual(result, [('Forest Temple', (5, 5), True)])

    def test_apply_dungeon_keys_normalizes_ganons_castle_and_rings(self):
        metadata = {
            'keys': [
                {
                    'folder': 'GanonsCastle',
                    'dungeon': 'Ganon' + chr(39) + 's Castle',
                    'small': {'total': 2, 'found': '201', 'held': '202', 'ring': '203', 'all': False},
                    'boss': {'hash': '204', 'all': False},
                }
            ]
        }
        snap = {'int': {201: 2}, 'bool': {204: True}}
        counts = Counter()
        known = set()
        _apply_dungeon_keys(
            counts,
            known,
            metadata,
            snap,
            observed_checks={'Small Key Ring (Forest Temple)': 1},
        )
        self.assertEqual(counts['Small Key (Ganons Castle)'], 2)
        self.assertIn('Small Key (Ganons Castle)', known)
        self.assertEqual(counts['Boss Key (Ganons Castle)'], 1)
        self.assertIn('Boss Key (Ganons Castle)', known)
        self.assertEqual(counts['Small Key (Forest Temple)'], 5)
        self.assertIn('Small Key (Forest Temple)', known)


if __name__ == '__main__':
    unittest.main()
