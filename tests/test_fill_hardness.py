"""Placement difficulty (``fill_hardness``): units without the game, a full plan with OOT_NUP."""
import _src_path  # noqa: F401
from collections import Counter
import copy
import os
import unittest
from unittest.mock import patch

from oot_rando.archipelago import bridge
from oot_rando.logic import rando_options
from oot_rando.randomizer import full_randomizer
from oot_rando.randomizer.full_randomizer import FILL_HARDNESS, DetRandom, gating_profile, major_items, vname

NUP = os.environ.get('OOT_NUP')


class ToyState:
    def __init__(self, have):
        self.have = have

    def has(self, item):
        return item == 'Triforce' and bool(self.have['arrows'])


def toy_sweep(placed, counts=None):
    """Toy world: a, b free; c needs hook; d needs hook and boots; e needs boots.
    The goal needs only the arrows, which open no location."""
    have = Counter(counts or {})
    rules = {'a': (), 'b': (), 'c': ('hook',), 'd': ('hook', 'boots'), 'e': ('boots',)}
    got = {vname(g) for g, need in rules.items() if all(have[i] for i in need)}
    return ToyState(have), got, []


class Units(unittest.TestCase):
    def test_option_defaults_to_the_standard_fill_and_keeps_seed_identity(self):
        option = rando_options.BY_NAME['fill_hardness']
        self.assertEqual(option.default, 'easy')
        self.assertEqual([value for value, _, _ in option.values], ['easy', 'medium', 'hard'])
        self.assertEqual(set(FILL_HARDNESS), {'medium', 'hard'})
        values = rando_options.defaults()
        self.assertNotIn('fill_hardness', rando_options.recorded(values))
        self.assertIn('fill_hardness', rando_options.recorded(dict(values, fill_hardness='hard')))
        self.assertEqual(rando_options.stored_value({}, 'fill_hardness'), 'easy')
        for level in ('medium', 'hard'):
            rando_options.validate(dict(values, fill_hardness=level), supported_only=True)

    def test_not_an_archipelago_option(self):
        self.assertIn('fill_hardness', bridge.AP_SKIPPED)

    def test_weighted_choice_is_deterministic_and_proportional(self):
        first, second = DetRandom('w'), DetRandom('w')
        picks = [first.weighted('abc', [1, 1, 8]) for _ in range(400)]
        self.assertEqual(picks, [second.weighted('abc', [1, 1, 8]) for _ in range(400)])
        counts = Counter(picks)
        self.assertGreater(counts['c'], 5 * max(counts['a'], counts['b']))
        self.assertEqual({DetRandom('z').weighted('x', [3]) for _ in range(3)}, {'x'})

    def test_gating_profile(self):
        progression = ['hook', 'boots', 'boots', 'arrows', 'stick']
        impact, requires, goal = gating_profile(progression, list('abcde'), toy_sweep)
        self.assertEqual(impact, {'arrows': 0, 'boots': 2, 'hook': 2, 'stick': 0})   # boots: d, e. hook: c, d
        self.assertEqual({g: requires[g] for g in 'abcde'}, {'a': 0, 'b': 0, 'c': 1, 'd': 2, 'e': 1})
        self.assertEqual(goal, {'arrows'})

    def test_goal_items_are_major_whatever_their_impact(self):
        impact = {'hook': 40, 'boots': 30, 'slingshot': 5, 'arrows': 2, 'medallion': 0, 'stick': 0}
        major, rank = major_items(impact, {'arrows', 'medallion'})
        self.assertEqual(major, {'hook', 'boots', 'arrows', 'medallion'})
        self.assertEqual(rank, {'hook': 40, 'boots': 30, 'slingshot': 5, 'arrows': 30, 'medallion': 30, 'stick': 0})
        self.assertEqual(major_items({'stick': 0}, set()), (set(), {'stick': 0}))


@unittest.skipUnless(NUP, 'OOT_NUP not set')
class WithGame(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from game_fixture import scan_world
        cls.scan = scan_world()

    def plan(self, key, **options):
        from oot_rando.logic.world import World
        _, groups, enemies, extra = copy.deepcopy(self.scan)
        values = dict(rando_options.preset('everything'), **options)
        return full_randomizer.plan(World(), values, groups, enemies, key, extra=extra)

    def test_easy_is_the_standard_fill(self):
        standard = self.plan('hardness-a')
        easy = self.plan('hardness-a', fill_hardness='easy')
        self.assertEqual(standard['placements'], easy['placements'])

    def test_every_level_gives_a_beatable_seed_with_every_location_reachable(self):
        for level in ('easy', 'medium', 'hard'):
            for key in ('hardness-a', 'hardness-b'):
                with self.subTest(level=level, key=key):
                    result = self.plan(key, fill_hardness=level)   # raises unless beatable and fully reachable
                    self.assertTrue(result['placements'])

    def test_weighted_levels_place_major_items_deeper_than_easy(self):
        """A small native sample checks the user-visible effect, not a strict ordering of weighted modes."""
        from oot_rando.logic.world import World
        _, groups, enemies, extra = copy.deepcopy(self.scan)
        context = full_randomizer.prepare(World(), rando_options.preset('ap_defaults'), groups, enemies,
                                          'depth', extra=extra)
        impact, _, goal = gating_profile(context.progression, context.logic_locations, context.sweep)
        major, _ = major_items(impact, goal)
        depth = {}
        for level in ('easy', 'medium', 'hard'):
            spheres = []
            for index in range(3):
                _, groups, enemies, extra = copy.deepcopy(self.scan)
                values = dict(rando_options.preset('ap_defaults'), fill_hardness=level)
                result = full_randomizer.plan(World(), values, groups, enemies, f'depth-{index}', extra=extra)
                spheres += [p['sphere'] for p in result['placements'] if p['item'] in major]
            depth[level] = sum(spheres) / len(spheres)
        # Retries, fallback and what else unlocks in a sphere can change
        # medium/hard ordering even when hard applies a stronger depth bias.
        for level in ('medium', 'hard'):
            self.assertGreater(depth[level], depth['easy'] + 1, depth)

    def test_weighted_fill_uses_its_native_depth_filter_and_weights(self):
        from oot_rando.logic.world import World

        original_weighted = DetRandom.weighted
        for level, floor, exponent in (('medium', 0, 1), ('hard', 2, 3)):
            with self.subTest(level=level):
                gates, filtered, nonuniform = [], [], []
                depths = Counter()

                class Depth(int):
                    def __new__(cls, gid, value):
                        depth = super().__new__(cls, value)
                        depth.gid = gid
                        return depth

                    def __gt__(self, limit):
                        self_outer.assertEqual(limit, floor)
                        accepted = int(self) > limit
                        gates.append((self.gid, accepted))
                        return accepted

                class TracedDepths(Counter):
                    def __getitem__(self, gid):
                        return Depth(gid, super().__getitem__(gid))

                def trace_profile(progression, logic_locations, sweep):
                    impact, requirements, goal = gating_profile(progression, logic_locations, sweep)
                    depths.clear()
                    depths.update(requirements)
                    return impact, TracedDepths(requirements), goal

                def trace_weighted(rng, candidates, weights):
                    if gates:
                        deep = [g for g, accepted in gates if accepted]
                        self.assertEqual(candidates, deep or [g for g, _ in gates])
                        filtered.append(len(candidates) < len(gates))
                        gates.clear()
                    self.assertEqual(weights, [(1 + depths[g]) ** exponent for g in candidates])
                    nonuniform.append(len(set(weights)) > 1)
                    return original_weighted(rng, candidates, weights)

                self_outer = self
                _, groups, enemies, extra = copy.deepcopy(self.scan)
                values = dict(rando_options.preset('ap_defaults'), fill_hardness=level)
                with patch.object(full_randomizer, 'gating_profile', trace_profile), \
                        patch.object(DetRandom, 'weighted', trace_weighted):
                    full_randomizer.plan(World(), values, groups, enemies, 'depth-0', extra=extra)
                self.assertTrue(any(filtered), 'Fixture never exercised the shallow candidate filter')
                self.assertTrue(any(nonuniform), 'Fixture never exercised different depth weights')

    def test_same_seed_same_plan(self):
        self.assertEqual(self.plan('hardness-c', fill_hardness='hard')['placements'],
                         self.plan('hardness-c', fill_hardness='hard')['placements'])

    def test_tightly_restricted_pools_do_not_starve_under_medium_or_hard(self):
        """Regression: shuffled songs + dungeon boss rewards + plentiful traps on medium/hard."""
        from oot_rando.logic.world import World
        base = dict(
            rando_options.defaults(),
            item_pool_value='minimal',
            fake_item_traps='plentiful',
            accessibility='minimal',
            shuffle_smallkeys='keysanity',
            key_rings='random',
            multi_piece_forging=True,
            forging_cost_tier='high',
            shuffle_song_items='shuffled',
            shuffle_boss_rewards='dungeon',
            shuffle_cows=True,
            skip_child_zelda=True,
        )
        for level in ('medium', 'hard'):
            with self.subTest(level=level):
                _, groups, enemies, extra = copy.deepcopy(self.scan)
                result = full_randomizer.plan(
                    World(), dict(base, fill_hardness=level), groups, enemies,
                    'chaos-2026-arch-00125-gpu-170482', extra=extra,
                )
                self.assertTrue(result['placements'])
                self.assertLessEqual(result['attempts'], 5)

    def test_shopsanity_forging_souls_deep_pacing_solves_cleanly(self):
        """Regression (arch-00083 shape): shopsanity='all' + forging + enemy souls + deep pacing."""
        from oot_rando.logic.world import World
        base = dict(
            rando_options.defaults(),
            shopsanity='all',
            multi_piece_forging=True,
            forging_cost_tier='low',
            shuffle_enemy_spawns='all',
            seed_pacing='deep',
            adult_trade='reduced',
            adult_trade_count=6,
            bridge='dungeons',
            shuffle_smallkeys='dungeon',
            shuffle_bosskeys='keysanity',
            shuffle_boss_rewards='anywhere',
            shuffle_song_items='any',
            shuffle_signs=True,
            key_rings='all',
            item_pool_value='plentiful',
            fake_item_traps='some',
        )
        for level in ('easy', 'medium'):
            with self.subTest(level=level):
                _, groups, enemies, extra = copy.deepcopy(self.scan)
                result = full_randomizer.plan(
                    World(), dict(base, fill_hardness=level), groups, enemies,
                    'chaos-2026-arch-00083-gpu-155812', extra=extra,
                )
                self.assertTrue(result['placements'])
                self.assertLessEqual(result['attempts'], 5)


if __name__ == '__main__':
    unittest.main()
