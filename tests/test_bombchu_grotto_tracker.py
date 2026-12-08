"""Regression tests for Bombchu Bomb Bag gating, remake grotto covers, and tracker parity."""
import _src_path  # noqa: F401
import re
import unittest

from oot_rando.game.extra_sources import LABEL_RULES
from oot_rando.game.remake_world import inaccessible_child_actor
from oot_rando.logic.rules import Logic
from oot_rando.logic.world import World
from oot_rando.tracker.auto_tracker import (
    BOMBCHU_ISGET_HASHES,
    BOMBCHU_STOCK_INT_HASH,
    TrackerSession,
    resolve_snapshot_inventory,
)


class BombchuAndGrottoTrackerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.world = World()

    def test_solver_gates_bombchus_behind_bomb_bag_even_when_bombchus_in_logic(self):
        logic = Logic(self.world, {'bombchus_in_logic': True, 'open_forest': 'open'})
        placements = {loc: None for loc in logic.location_names()}
        for loc in logic.location_names():
            if self.world.location_type(loc) in ('Shop', 'Drop', 'Event'):
                v = self.world.vanilla_item(loc)
                if v:
                    placements[loc] = v

        # Having Bombchus without a Bomb Bag cannot open LLR Grotto (sealed by bombable cover).
        _, avail_no_bag, _ = logic.sweep(
            placements,
            logic.new_state({'Bombchus (10)': 1, 'Bombchus': 1, 'Boomerang': 1}),
        )
        self.assertNotIn('LLR Grotto Beehive', avail_no_bag)

        # Adding a Bomb Bag unlocks explosives and LLR Grotto.
        _, avail_with_bag, _ = logic.sweep(
            placements,
            logic.new_state({'Bomb Bag': 1, 'Bombchus (10)': 1, 'Boomerang': 1}),
        )
        self.assertIn('LLR Grotto Beehive', avail_with_bag)

    def test_remake_grotto_exit_rules_match_game_covers(self):
        exits = self.world.remake['exit_rules']
        self.assertEqual(exits['Lon Lon Ranch -> LLR Grotto'], 'is_child and has_explosives')
        self.assertEqual(exits['Sacred Forest Meadow -> SFM Storms Grotto'], 'can_open_bomb_grotto')
        self.assertEqual(exits['Hyrule Field -> HF Near Kak Grotto'], 'can_open_storm_grotto')
        self.assertEqual(exits['Hyrule Field -> HF Tektite Grotto'], 'can_open_storm_grotto')
        self.assertEqual(exits['Zoras Domain -> ZD Storms Grotto'], 'can_open_bomb_grotto')

    def test_tracker_strips_bombchus_without_bomb_bag_and_marks_them_known(self):
        chu_hash = BOMBCHU_ISGET_HASHES[0]
        metadata = {
            'inventory': [
                {'hash': chu_hash, 'item': 'Bombchus (10)', 'count': 1},
                {'hash': 0x11111111, 'item': 'Bomb Bag', 'count': 1},
            ],
            'checks': {},
        }
        snapshot_no_bag = {
            'bool': {chu_hash: True, 0x11111111: False},
            'int': {BOMBCHU_STOCK_INT_HASH: 0},
        }
        counts, known = TrackerSession.observed_inventory(snapshot_no_bag, metadata)
        self.assertNotIn('Bombchus (10)', counts)
        self.assertNotIn('Bombchus', counts)
        self.assertIn('Bombchus (10)', known)

        rcounts, rknown, _ = resolve_snapshot_inventory(snapshot_no_bag, metadata)
        self.assertNotIn('Bombchus (10)', rcounts)
        self.assertIn('Bombchus (10)', rknown)

        # Once Bomb Bag is owned, Bombchus remain in inventory counts.
        snapshot_with_bag = {
            'bool': {chu_hash: True, 0x11111111: True},
            'int': {BOMBCHU_STOCK_INT_HASH: 10},
        }
        counts_ok, _ = TrackerSession.observed_inventory(snapshot_with_bag, metadata)
        self.assertEqual(counts_ok.get('Bomb Bag'), 1)
        self.assertEqual(counts_ok.get('Bombchus (10)'), 1)

    def test_kak_skullhouse_grotto_hives_and_haunted_wasteland_child_exclusion(self):
        for label in ('KaK Skullhouse Grotto Hive 1', 'KaK Skullhouse Grotto Hive 3'):
            matched = next(
                ((region, event) for pattern, region, event in LABEL_RULES if re.match(pattern, label)),
                None,
            )
            self.assertEqual(matched, ('Kak Redead Grotto', 'Kak Grotto Beehives Breakable'))
        self.assertTrue(inaccessible_child_actor('Banc/HountedWasteland/HountedWasteland_Child_Dynamic.bcett.byml.zs', {}))
        self.assertFalse(inaccessible_child_actor('Banc/HountedWasteland/HountedWasteland_Adult_Dynamic.bcett.byml.zs', {}))


if __name__ == '__main__':
    unittest.main()
