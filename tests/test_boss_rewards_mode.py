"""Dungeon rewards (``shuffle_boss_rewards``: where the stones and medallions go) and boss heart
containers (``shuffle_boss_hearts``, once part of the reward switch). NUP tests need OOT_NUP."""
import _src_path  # noqa: F401  (src on sys.path)
import os
import unittest

from oot_rando.logic import rando_options

NUP = os.environ.get('OOT_NUP')
REWARDS = {'Kokiri Emerald', 'Goron Ruby', 'Zora Sapphire', 'Forest Medallion', 'Fire Medallion',
           'Water Medallion', 'Shadow Medallion', 'Spirit Medallion', 'Light Medallion'}
MODES = ('vanilla', 'reward', 'dungeon', 'overworld', 'any_dungeon', 'anywhere')


class Options(unittest.TestCase):
    def test_modes(self):
        self.assertEqual(rando_options.BY_NAME['shuffle_boss_rewards'].allowed(), MODES)
        self.assertEqual(rando_options.defaults()['shuffle_boss_rewards'], 'vanilla')
        self.assertTrue(rando_options.defaults()['shuffle_boss_hearts'])

    def test_old_switch_values_still_mean_vanilla_and_anywhere(self):
        for old, mode in ((False, 'vanilla'), (True, 'anywhere')):
            options = rando_options.validate({'shuffle_boss_rewards': old})
            self.assertEqual(options['shuffle_boss_rewards'], mode)
            # Seeds made before the hearts had their own option: they followed the switch.
            self.assertIs(options['shuffle_boss_hearts'], old)

    def test_old_seeds_keep_what_they_stored(self):
        # The identity of every earlier seed stays the same: nothing new is recorded for them.
        for old in (False, True):
            stored = rando_options.recorded(rando_options.validate({'shuffle_boss_rewards': old}))
            self.assertIs(stored['shuffle_boss_rewards'], old)
            self.assertNotIn('shuffle_boss_hearts', stored)

    def test_new_values_round_trip(self):
        for mode in MODES:
            for hearts in (False, True):
                options = rando_options.validate({'shuffle_boss_rewards': mode, 'shuffle_boss_hearts': hearts})
                again = rando_options.validate(rando_options.recorded(options))
                self.assertEqual((again['shuffle_boss_rewards'], again['shuffle_boss_hearts']), (mode, hearts))

    def test_sources(self):
        from oot_rando.randomizer.full_randomizer import enabled_sources
        base = rando_options.defaults()
        for mode in MODES:
            for hearts in (False, True):
                found = enabled_sources(dict(base, shuffle_boss_rewards=mode, shuffle_boss_hearts=hearts))
                self.assertEqual(('boss' in found, 'bossheart' in found), (mode != 'vanilla', hearts), (mode, hearts))
        # An option set from before the hearts' option: the switch drives both.
        old = {k: v for k, v in base.items() if k != 'shuffle_boss_hearts'}
        self.assertIn('bossheart', enabled_sources(dict(old, shuffle_boss_rewards=True)))
        self.assertNotIn('bossheart', enabled_sources(dict(old, shuffle_boss_rewards=False)))

    def test_ap_yaml_switch_values(self):
        for raw, mode in (('true', 'anywhere'), ('false', 'vanilla'), ('dungeon', 'dungeon')):
            values, ignored = rando_options.from_ap_yaml(f'game: OoT Remake\nOoT Remake:\n  shuffle_boss_rewards: {raw}\n')
            self.assertEqual(values['shuffle_boss_rewards'], mode, ignored)

    def test_ap_choice_keeps_false_and_true_first(self):
        from oot_rando.archipelago import bridge
        spec = next(s for s in bridge.ap_option_specs() if s['name'] == 'shuffle_boss_rewards')
        self.assertEqual(spec['values'][:2], ['vanilla', 'anywhere'])
        self.assertEqual(sorted(spec['values']), sorted(MODES))


class Rules(unittest.TestCase):
    """reward_rule on a small model: two boss spots, a dungeon chest, a Temple of Time and a field chest."""
    shuffled = {
        'gohma': {'source': 'boss', 'vanilla': 'Kokiri Emerald', 'ap': ('Queen Gohma',)},
        'rauru': {'source': 'boss', 'vanilla': 'Light Medallion', 'ap': ('Links Pocket',)},
        'deku_chest': {'source': 'chest', 'vanilla': 'Deku Shield', 'ap': ('Deku Tree Map Chest',)},
        'fire_chest': {'source': 'chest', 'vanilla': 'Rupees (5)', 'ap': ('Fire Temple Map Chest',)},
        'tot': {'source': 'quest', 'vanilla': 'Light Arrows', 'ap': ('ToT Light Arrows Cutscene',)},
        'field': {'source': 'chest', 'vanilla': 'Rupees (20)', 'ap': ('HF Grotto Chest',)},
    }
    folders = {'gohma': None, 'rauru': None, 'deku_chest': 'Deku Tree', 'fire_chest': 'Fire Temple', 'tot': None,
               'field': None}

    def places(self, mode, item, junk=()):
        from oot_rando.randomizer.full_randomizer import reward_rule
        allowed = reward_rule(mode, self.shuffled, set(junk), self.folders)
        return sorted(g for g in self.shuffled if allowed(item, g))

    def test_reward_locations(self):
        self.assertEqual(self.places('reward', 'Kokiri Emerald'), ['gohma', 'rauru'])
        self.assertEqual(self.places('reward', 'Hookshot'), ['deku_chest', 'field', 'fire_chest', 'tot'])
        # Adult start: Rauru's spot is junk, his medallion goes to any other location.
        self.assertEqual(self.places('reward', 'Light Medallion', junk={'rauru'}),
                         ['deku_chest', 'field', 'fire_chest', 'tot'])

    def test_own_dungeon(self):
        self.assertEqual(self.places('dungeon', 'Kokiri Emerald'), ['deku_chest', 'gohma'])
        self.assertEqual(self.places('dungeon', 'Light Medallion'), ['rauru', 'tot'])
        self.assertEqual(self.places('dungeon', 'Hookshot'), sorted(self.shuffled))

    def test_overworld_and_any_dungeon(self):
        self.assertEqual(self.places('overworld', 'Kokiri Emerald'), ['field', 'rauru', 'tot'])
        self.assertEqual(self.places('any_dungeon', 'Kokiri Emerald'), ['deku_chest', 'fire_chest', 'gohma'])

    def test_vanilla_and_anywhere_restrict_nothing(self):
        for mode in ('vanilla', 'anywhere'):
            self.assertEqual(self.places(mode, 'Kokiri Emerald'), sorted(self.shuffled))


@unittest.skipUnless(NUP, 'OOT_NUP absent')
class Planning(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from oot_rando.logic.world import World
        from game_fixture import scan_world
        cls.data = World()
        _, cls.groups, cls.enemies, cls.extra = scan_world()

    def plan(self, seed, **overrides):
        from oot_rando.randomizer import full_randomizer
        options = rando_options.validate(dict(rando_options.preset('everything'), **overrides))
        return full_randomizer.plan(self.data, options, self.groups, self.enemies, seed, True, extra=self.extra)

    def rewards(self, result):
        return {p['item']: p for p in result['placements'] if p['item'] in REWARDS}

    def test_reward_locations(self):
        for seed in ('b1', 'b2'):
            result = self.plan(seed, shuffle_boss_rewards='reward')
            boss_spots = [p for p in result['placements'] if p['source'] == 'boss']
            self.assertEqual({p['item'] for p in boss_spots}, REWARDS, seed)

    def test_adult_start_sends_the_light_medallion_elsewhere(self):
        result = self.plan('b-adult', shuffle_boss_rewards='reward', starting_age='adult')
        boss_spots = {p['item'] for p in result['placements'] if p['source'] == 'boss'}
        self.assertTrue(REWARDS - {'Light Medallion'} <= boss_spots)

    def test_zone_modes_plan(self):
        from oot_rando.randomizer.full_randomizer import _dungeon_name
        for mode in ('dungeon', 'overworld', 'any_dungeon'):
            with self.subTest(mode):
                placed = self.rewards(self.plan('z-' + mode, shuffle_boss_rewards=mode))
                self.assertTrue(placed, mode)
                if mode == 'any_dungeon':
                    for item, p in placed.items():
                        self.assertTrue(p['source'] == 'boss' or _dungeon_name(p['folder']), (item, p['folder']))

    def test_hearts_off_leaves_the_boss_hearts(self):
        result = self.plan('h-off', shuffle_boss_hearts=False)
        self.assertFalse([p for p in result['placements'] if p['source'] == 'bossheart'])


if __name__ == '__main__':
    unittest.main()
