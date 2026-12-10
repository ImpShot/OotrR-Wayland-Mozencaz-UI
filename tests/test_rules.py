"""Rules the remake adds or that AP applies in Python (Rules.py), not in JSON."""
import json
import sys
import unittest
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from oot_rando.logic import rando_options
from oot_rando.logic.rules import Logic, shop_rule
from oot_rando.logic.world import World



class ShopRuleTests(unittest.TestCase):
    def test_ap_set_shop_rules(self):
        self.assertEqual(shop_rule('Buy Zora Tunic'), '(Progressive_Wallet, 2) and is_adult')
        self.assertEqual(shop_rule('Buy Goron Tunic'), '(Progressive_Wallet, 2) and is_adult')
        self.assertEqual(shop_rule('Buy Bombchu (20)'), 'Progressive_Wallet and found_bombchus')
        self.assertEqual(shop_rule('Buy Bombchu (10)'), 'found_bombchus')
        self.assertEqual(shop_rule('Buy Bombchu (5)'), 'found_bombchus')
        self.assertEqual(shop_rule('Buy Blue Fire'), 'has_bottle')
        self.assertEqual(shop_rule('Buy Fish'), 'has_bottle')
        self.assertIsNone(shop_rule('Buy Arrows (50)'))
        self.assertIsNone(shop_rule('Buy Bombs (30)'))
        self.assertIsNone(shop_rule('Buy Deku Shield'))


class ClosedForestShortcutTests(unittest.TestCase):
    """A closed Kokiri Forest only blocks its bridge: the Lost Woods shortcuts stay open."""

    @classmethod
    def setUpClass(cls):
        cls.logic = Logic(World(), {'open_forest': 'closed'})

    def child_regions(self, counts):
        state, _, _ = self.logic.sweep({}, self.logic.new_state(Counter(counts)))
        return state.reached['child']

    def test_nothing_leaves_the_forest(self):
        reached = self.child_regions({})
        self.assertNotIn('Zora River', reached)
        self.assertNotIn('Goron City', reached)
        self.assertNotIn('Hyrule Field', reached)

    def test_scale_reaches_zora_river_and_hyrule_field(self):
        reached = self.child_regions({'Progressive Scale': 1})
        self.assertIn('Zora River', reached)
        self.assertIn('Hyrule Field', reached)

    def test_bombs_reach_goron_city_and_kakariko_only_by_the_owl(self):
        reached = self.child_regions({'Bomb Bag': 1})
        self.assertIn('Goron City', reached)
        self.assertIn('Kak Behind Gate', reached)
        # The gate stays closed for child Link: Kakariko only through the summit owl.
        gate = dict(self.logic.regions['Kak Behind Gate']['exits'])['Kakariko Village']
        state = self.logic.new_state(Counter({'Bomb Bag': 1}))
        self.assertFalse(gate(state, state.counts, 'child'))
        self.assertIn('DMT Owl Flight', reached)
        self.assertIn('Kakariko Village', reached)


class LogicTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = World()
        cls.logic = Logic(cls.data, {'open_forest': 'closed_deku'})

    def reachable(self, placements, counts=()):
        _, collected, _ = self.logic.sweep(placements, self.logic.new_state(Counter(counts)))
        return collected

    def test_goron_city_chests_follow_their_own_gimmick(self):
        # 16/11: GC_chest_6 (silver boulder) was in logic with bombs only.
        from oot_rando.game.remake_world import CHEST_RULE_EVENTS, rule_members
        events = {e for r in self.data.remake['events'].values() for e in r}
        self.assertTrue(set(CHEST_RULE_EVENTS.values()) <= events)
        for must_have in ('DMC Lower Grotto Chest', 'GC Hammer Rock Chest', 'GC Lower Ledge Chests',
                          'GC Maze Rocks', 'GC Silver Rock Chest', 'Graveyard Dampe Race Chest',
                          'HF Fairy Memory Chest', 'Kak Impas House Heart Piece',
                          'Kak Windmill Heart Piece', 'Kak Windmill Top Chest',
                          'LLR Ruins Hookshot Chest', 'Well Beamos Pitfall Room Chest'):
            self.assertIn(must_have, set(CHEST_RULE_EVENTS.values()))
        self.logic.virtual = {'chest_6': rule_members({'id': 'GoronCity#3870071239709713434',
                                                       'ap': ['GC Maze Center Chest']}),
                              'chest_4': rule_members({'id': 'GoronCity#14647422914070455120', 'ap': []})}
        try:
            # Necro's inventory: bombs and one strength upgrade, child and adult.
            necro = {'Bomb Bag': 1, 'Progressive Strength Upgrade': 1, 'Ocarina': 1, 'Time Travel': 1}
            got = self.reachable({'chest_6': None, 'chest_4': None}, necro)
            self.assertIn('chest_4', got)
            self.assertNotIn('chest_6', got)
            silver = dict(necro, **{'Progressive Strength Upgrade': 2})
            self.assertIn('chest_6', self.reachable({'chest_6': None}, silver))
        finally:
            self.logic.virtual = {}
        self.assertEqual(rule_members({'id': 'Other#1', 'ap': ['KF Kokiri Sword Chest']}), ['KF Kokiri Sword Chest'])

    def test_dmc_upper_grotto_chest_needs_the_goron_tunic(self):
        bombs = {'Bomb Bag': 1, 'Ocarina': 1, 'Time Travel': 1, 'Progressive Strength Upgrade': 1}
        self.assertNotIn('DMC Upper Grotto Chest', self.reachable({'DMC Upper Grotto Chest': None}, bombs))
        self.assertIn('DMC Upper Grotto Chest',
                      self.reachable({'DMC Upper Grotto Chest': None}, dict(bombs, **{'Goron Tunic': 1})))

    def test_dmc_wall_heart_piece_follows_the_check_sheet(self):
        start = {'Bomb Bag': 1, 'Ocarina': 1, 'Time Travel': 1, 'Progressive Strength Upgrade': 1}
        name = 'DMC Wall Freestanding PoH'
        self.assertNotIn(name, self.reachable({name: None}, start))
        self.assertIn(name, self.reachable({name: None}, dict(start, **{'Goron Tunic': 1})))
        from oot_rando.game.extra_sources import KNOWN_SOURCE_LOCATIONS
        self.assertEqual(KNOWN_SOURCE_LOCATIONS['DeathMountainCrater#free#10331043360028932045'], name)

    def test_n64_pot_rules(self):
        self.logic.virtual = {'medigoron': ['GC Medigoron Pot'], 'gf grotto': ['Region|GF Storms Grotto']}
        try:
            start = {'Ocarina': 1, 'Time Travel': 1}
            got = self.reachable({'medigoron': None, 'gf grotto': None}, start)
            self.assertNotIn('medigoron', got)
            self.assertNotIn('gf grotto', got)
            got = self.reachable({'medigoron': None}, dict(start, **{'Bomb Bag': 1}))
            self.assertIn('medigoron', got)
        finally:
            self.logic.virtual = {}

    def test_a_tree_only_needs_its_area(self):
        # 30/11: trees are rolled into; reaching the area is enough (not every check of it).
        from oot_rando.logic.rules import age_member
        self.logic.virtual = {'tree': ['Region|Kokiri Forest'], 'adult tree': [age_member('adult', 'Region|Kokiri Forest')],
                              'castle tree': ['Region|Hyrule Castle Grounds']}
        try:
            got = self.reachable({'tree': None, 'adult tree': None, 'castle tree': None}, {})
            self.assertIn('tree', got)
            self.assertNotIn('adult tree', got)                  # no way to grow up yet
            self.assertIn('adult tree', self.reachable({'adult tree': None}, {'Time Travel': 1, 'Ocarina': 1}))
        finally:
            self.logic.virtual = {}

    def test_dmc_lower_grotto_chest_needs_the_hammer(self):
        # 30/11: DMC_chest_1, a chest the remake adds in the Hammer Grotto (no AP chest there).
        from oot_rando.game.remake_world import rule_members
        self.logic.virtual = {'lower': rule_members({'id': 'DeathMountainCrater#9128916506605227251', 'ap': []})}
        try:
            bombs = {'Bomb Bag': 1, 'Ocarina': 1, 'Time Travel': 1, 'Progressive Strength Upgrade': 1}
            self.assertNotIn('lower', self.reachable({'lower': None}, bombs))
            hammer = dict(bombs, **{'Megaton Hammer': 1})
            self.assertNotIn('lower', self.reachable({'lower': None}, hammer))     # the check sheet: Goron Tunic too
            tunic = dict(hammer, **{'Goron Tunic': 1})
            self.assertIn('lower', self.reachable({'lower': None}, tunic))
        finally:
            self.logic.virtual = {}

    def test_kakariko_windmill_heart_piece_needs_adult_hookshot(self):
        # 17/11: Kak_heart_piece_2 (windmill) is reached as adult with the Hookshot.
        from oot_rando.game.remake_world import rule_members
        ap = ['Kak Impas House Freestanding PoH', 'Kak Windmill Freestanding PoH']
        self.logic.virtual = {
            'windmill': rule_members({'id': 'KakarikoVillage#free#13389209437182306002', 'ap': ap}),
            'impa': rule_members({'id': 'KakarikoVillage#free#17926402522258180222', 'ap': ap})}
        try:
            boomerang = {'Boomerang': 1, 'Ocarina': 1, 'Time Travel': 1}
            self.assertNotIn('windmill', self.reachable({'windmill': None}, boomerang))
            hookshot = dict(boomerang, **{'Progressive Hookshot': 1})
            self.assertIn('windmill', self.reachable({'windmill': None}, hookshot))
            self.assertIn('impa', self.reachable({'impa': None}, hookshot))
        finally:
            self.logic.virtual = {}

    def test_lon_lon_ruins_chest_needs_the_hookshot(self):
        # 20/11: LLR_chest_1, on top of the ruins, was open to a child (HF grotto chests' rules).
        from oot_rando.game.remake_world import rule_members
        grottos = ['HF Near Market Grotto Chest', 'HF Open Grotto Chest', 'HF Southeast Grotto Chest']
        self.logic.virtual = {'ruins': rule_members({'id': 'HyruleField#17445672702269453589', 'ap': grottos})}
        try:
            child = {'Bomb Bag': 1, 'Ocarina': 1, 'Time Travel': 1, 'Progressive Strength Upgrade': 1}
            self.assertNotIn('ruins', self.reachable({'ruins': None}, child))
            self.assertIn('ruins', self.reachable({'ruins': None}, dict(child, **{'Progressive Hookshot': 1})))
        finally:
            self.logic.virtual = {}

    def test_dmt_heart_piece_needs_the_adult_bean_platform(self):
        # 20/11: no longer reached by falling from the trail (damage, Hover Boots).
        fall = {'Time Travel': 1, 'Ocarina': 1, 'Hover Boots': 1, 'Bomb Bag': 1}
        self.assertNotIn('DMT Freestanding PoH', self.reachable({'DMT Freestanding PoH': None}, fall))
        self.assertIn('DMT Freestanding PoH', self.reachable(
            {'DMT Freestanding PoH': None}, dict(fall, **{'Magic Bean': 1})))

    def test_links_pocket_needs_time_travel(self):
        # Rauru gives this reward after the first Master Sword pull: an ocarina
        # placed there must never be reachable at the start.
        self.assertNotIn('Links Pocket', self.reachable({'Links Pocket': 'Ocarina'}))
        self.assertIn('Links Pocket', self.reachable({'Links Pocket': None}, {'Time Travel': 1}))

    def test_bombchu_bowling_prizes_open_as_child_without_bomb_bag(self):
        # 2026 remake rents 10 Bombchus for 10r and opens the alley from the start;
        # only the repeatable Bombchu Drop (3rd prize) still needs a Bomb Bag.
        places = {
            'Market Bombchu Bowling First Prize': None,
            'Market Bombchu Bowling Second Prize': None,
            'Market Bombchu Bowling Bombchus': None,
        }
        got = self.reachable(places, {})
        self.assertIn('Market Bombchu Bowling First Prize', got)
        self.assertIn('Market Bombchu Bowling Second Prize', got)
        self.assertNotIn('Market Bombchu Bowling Bombchus', got)
        got_bag = self.reachable(places, {'Bomb Bag': 1})
        self.assertIn('Market Bombchu Bowling Bombchus', got_bag)

    def test_kf_shop_blue_rupee_is_child_only(self):
        # Absent from KokiriForest_Adult_* in the 2026 remake.
        adult_only = Logic(self.data, {'open_forest': 'open', 'starting_age': 'adult', 'open_door_of_time': True})
        _, adult_got, _ = adult_only.sweep({'KF Shop Blue Rupee': None}, adult_only.new_state(Counter()))
        self.assertNotIn('KF Shop Blue Rupee', adult_got)
        self.assertIn('KF Shop Blue Rupee', self.reachable({'KF Shop Blue Rupee': None}, {}))

    def test_night_tokens_need_suns_song_when_asked(self):
        class Night:
            tod = {'adult': True, 'child': True}
        hookshot = {'Progressive Hookshot': 1}
        song = dict(hookshot, **{'Ocarina': 1, 'Suns Song': 1})
        relaxed = dict(self.logic.location_rules)['SFM GS'][0][1]
        self.assertTrue(relaxed(Night, hookshot, 'adult'))
        strict = Logic(self.data, {'open_forest': 'closed_deku',
                                   'logic_no_night_tokens_without_suns_song': True})
        rule = dict(strict.location_rules)['SFM GS'][0][1]
        self.assertFalse(rule(Night, hookshot, 'adult'))
        self.assertTrue(rule(Night, song, 'adult'))
        # Other night locations keep waiting for the night.
        self.assertIs(dict(strict.location_rules)['Kak Anju as Adult'][0][1](Night, {}, 'adult'),
                      dict(self.logic.location_rules)['Kak Anju as Adult'][0][1](Night, {}, 'adult'))

    def test_fire_temple_locked_door_needs_the_ring_once_keys_are_shuffled(self):
        # AP's "not keysanity" exception opens one Fire Temple door without its key
        # (a vanilla key may sit behind it). A key ring there locks itself in
        # (Discord 16/11: Fire Temple ring on Volvagia, boss key past that door).
        from oot_rando.logic.rando_options import defaults
        from oot_rando.randomizer.full_randomizer import ap_settings
        inventory = Counter({'Time Travel': 1, 'Megaton Hammer': 1, 'Goron Tunic': 1, 'Hover Boots': 1,
                             'Progressive Hookshot': 2, 'Bow': 1, 'Bomb Bag': 1,
                             'Progressive Strength Upgrade': 3, 'Ocarina': 1, 'Song of Time': 1,
                             'Bolero of Fire': 1, 'Kokiri Sword': 1, 'Hylian Shield': 1})
        chest = {'Fire Temple Boss Key Chest': None}
        for mode, locked in (('vanilla', False), ('dungeon', True)):
            options = defaults()
            options['shuffle_smallkeys'] = mode
            settings = ap_settings(options, True)
            self.assertIs(settings['keysanity'], locked)
            logic = Logic(self.data, settings)
            _, without, _ = logic.sweep(chest, logic.new_state(Counter(inventory)))
            self.assertEqual('Fire Temple Boss Key Chest' not in without, locked, mode)
            _, ring, _ = logic.sweep(chest, logic.new_state(inventory + Counter({'Small Key (Fire Temple)': 8})))
            self.assertIn('Fire Temple Boss Key Chest', ring, mode)

    # The locations behind Zelda's escape. The Master Sword no longer waits for it (0.7.3).
    ESCAPE = ('HF Ocarina of Time Item', 'Song from Ocarina of Time')
    # What they ask for under each value: "all" is upstream's rules, "vanilla" the Goron Ruby and the Zora Sapphire.
    ESCAPE_RULES = {
        'all': {'HF Ocarina of Time Item': "is_child and has_all_stones",
                'Song from Ocarina of Time': "is_child and has_all_stones and 'Met Zelda'"},
        'vanilla': {'HF Ocarina of Time Item': "is_child and Goron_Ruby and Zora_Sapphire and 'Met Zelda'",
                    'Song from Ocarina of Time': "is_child and Goron_Ruby and Zora_Sapphire and 'Met Zelda'"}}

    def stones_logic(self, value=None, **settings):
        if value is not None:
            settings['spiritual_stones'] = value
        return Logic(self.data, dict(settings, open_forest='closed_deku'))

    def escape_found(self, logic, counts):
        """The escape locations reached with ``counts`` and the ocarina and song that open the Door of Time."""
        placements = dict.fromkeys(self.ESCAPE)
        counts = dict(counts, Ocarina=1, **{'Song of Time': 1})
        _, collected, _ = logic.sweep(placements, logic.new_state(Counter(counts)))
        return set(self.ESCAPE) & set(collected)

    def test_the_default_asks_for_every_stone(self):
        self.assertEqual(Logic(self.data).settings['spiritual_stones'], 'all')
        self.assertEqual(rando_options.defaults()['spiritual_stones'], 'all')

    def test_escape_waits_for_zelda_and_the_stones(self):
        # Zelda's escape and the Door of Time (DoorOfTime) follow Zelda and the stones held
        # (the game checks them: patching/story_fixes.py).
        stones = {'all': ('Kokiri Emerald', 'Goron Ruby', 'Zora Sapphire'), 'vanilla': ('Goron Ruby', 'Zora Sapphire')}
        for value, needed in stones.items():
            logic = self.stones_logic(value)
            held = dict.fromkeys(needed, 1)
            with self.subTest(spiritual_stones=value):
                self.assertEqual(self.escape_found(logic, dict(held, **{'Met Zelda': 1})), set(self.ESCAPE))
                for missing in needed:
                    counts = {k: v for k, v in held.items() if k != missing}
                    self.assertFalse(self.escape_found(logic, dict(counts, **{'Met Zelda': 1})), missing)
                self.assertNotIn('Song from Ocarina of Time', self.escape_found(logic, held))
        # Neither escape location without Zelda, the Song of Time held.
        self.assertFalse(self.escape_found(self.stones_logic('vanilla'), {}))

    def test_the_pedestal_does_not_wait_for_the_stones(self):
        # The Song of Time opens the door before the escape (story_fixes.door_song_before_escape).
        for value in rando_options.BY_NAME['spiritual_stones'].allowed():
            logic = self.stones_logic(value)
            with self.subTest(spiritual_stones=value):
                placements = {'Master Sword Pedestal': None}
                for counts, reached in (({'Ocarina': 1, 'Song of Time': 1}, True), ({'Ocarina': 1}, False)):
                    _, collected, _ = logic.sweep(placements, logic.new_state(Counter(counts)))
                    self.assertEqual('Master Sword Pedestal' in collected, reached, counts)

    def test_the_tracker_rebuilds_the_logic_from_the_stored_settings(self):
        # tracking.json keeps the logic settings (full_randomizer ``tracking_logic``); the tracker builds the logic from them.
        from oot_rando.randomizer.full_randomizer import ap_settings
        held = {'Goron Ruby': 1, 'Zora Sapphire': 1, 'Met Zelda': 1}
        for value in rando_options.BY_NAME['spiritual_stones'].allowed():
            with self.subTest(spiritual_stones=value):
                original = Logic(self.data, ap_settings(dict(rando_options.defaults(), spiritual_stones=value), True))
                rebuilt = Logic(self.data, json.loads(json.dumps(original.settings)))
                for counts in (held, dict(held, **{'Kokiri Emerald': 1})):
                    self.assertEqual(self.escape_found(rebuilt, counts), self.escape_found(original, counts))
        # Settings kept before the option do not hold it.
        older = {name: v for name, v in self.stones_logic().settings.items() if name != 'spiritual_stones'}
        carried = self.stones_logic(rando_options.UNRECORDED['spiritual_stones'])
        for counts in (held, dict(held, **{'Kokiri Emerald': 1})):
            self.assertEqual(self.escape_found(Logic(self.data, older), counts), self.escape_found(carried, counts))

    def test_vanilla_escape_needs_no_kokiri_emerald(self):
        # The native check (DoorOfTime_CheckStoneNum) reads the Fire and Water quests only.
        counts = {'Goron Ruby': 1, 'Zora Sapphire': 1, 'Met Zelda': 1}
        self.assertEqual(self.escape_found(self.stones_logic('vanilla'), counts), set(self.ESCAPE))
        self.assertFalse(self.escape_found(self.stones_logic('all'), counts))
        everything = dict(counts, **{'Kokiri Emerald': 1})
        self.assertEqual(self.escape_found(self.stones_logic('all'), everything), set(self.ESCAPE))

    def test_each_value_answers_with_its_rules(self):
        # "Require all" answers as upstream's rules; "vanilla" as the Goron Ruby and the Zora Sapphire.
        items = ('Kokiri Emerald', 'Goron Ruby', 'Zora Sapphire', 'Met Zelda')
        for value, rules in self.ESCAPE_RULES.items():
            for door_open in (False, True):
                current = self.stones_logic(value, open_door_of_time=door_open)
                for location, text in rules.items():
                    expected = current.compile(text)
                    actual = dict(current.location_rules)[location][0][1]
                    for mask in range(1 << len(items)):
                        counts = {item: 1 for bit, item in enumerate(items) if mask >> bit & 1}
                        for age in ('child', 'adult'):
                            state = current.new_state(Counter(counts))
                            self.assertEqual(bool(actual(state, state.counts, age)),
                                             bool(expected(state, state.counts, age)),
                                             (value, location, counts, age, door_open))

    def test_bare_logic_settings_are_those_made_before_the_option(self):
        # The logic settings an earlier seed kept (tracker) do not name the option.
        self.assertEqual(Logic(self.data).settings['spiritual_stones'], rando_options.UNRECORDED['spiritual_stones'])

    def test_escape_waits_for_zelda_and_stones_but_not_the_door(self):
        # Zelda's escape follows Zelda and the three stones (the game checks the stones
        # held); the Song of Time opens the door before it (story_fixes, 21/11).
        rule = self.data.remake['location_rules']['Song from Ocarina of Time']
        self.assertIn("'Met Zelda'", rule)
        self.assertIn('has_all_stones', rule)
        self.assertNotIn('Clear', rule)
        self.assertEqual(self.data.remake['location_rules']['Master Sword Pedestal'], 'True')
        self.assertIn('Master Sword Pedestal', self.reachable(
            {'Master Sword Pedestal': None}, {'Ocarina': 1, 'Song of Time': 1}))
        self.assertNotIn('Master Sword Pedestal', self.reachable({'Master Sword Pedestal': None}, {'Ocarina': 1}))

    def test_remake_events_compiled(self):
        events = {e for r in self.logic.regions.values() for e, _ in r['events']}
        self.assertIn('Met Zelda', events)

    def test_saria_gift_on_leaving_the_forest(self):
        # 01/12, in game: with the forest closed_deku, Saria gives it before the Deku Tree.
        self.assertIn('LW Gift from Saria', self.reachable({'LW Gift from Saria': None}))
        closed = Logic(self.data, {'open_forest': 'closed'})
        state, got, _ = closed.sweep({'LW Gift from Saria': None}, closed.new_state({}))
        self.assertNotIn('LW Gift from Saria', got)                  # a closed forest still holds Link in

    def test_saria_song_waits_for_darunia(self):
        # Remake: Saria teaches her song after Darunia (Fire Stone quest), not on
        # Zelda's letter alone: needs the child in Darunia's chamber (Zelda's Lullaby).
        song = 'Song from Saria'
        everything = {item: 9 for item in self.logic.referenced}
        self.assertNotIn(song, self.reachable({song: None}, {'Zeldas Letter': 1, 'Kokiri Sword': 1,
                                                             'Buy Deku Shield': 1, 'Deku Tree Clear': 1}))
        self.assertNotIn(song, self.reachable({song: None}, dict(everything, **{'Zeldas Lullaby': 0})))
        self.assertIn(song, self.reachable({song: None}, everything))

    def test_lost_dog_available_without_kakariko_gate(self):
        # The quest and native dog/chase module are now open from the start.
        dog = 'Market Lost Dog'
        everything = {item: 9 for item in self.logic.referenced}
        no_letter = {dog: None, 'HC Zeldas Letter': None}
        without = dict(everything, **{'Zeldas Letter': 0, 'Kakariko Village Gate Open': 0})
        self.assertIn(dog, self.reachable(no_letter, without))
        self.assertIn(dog, self.reachable(no_letter, everything))
        rule = self.logic.compile(self.data.remake['location_rules'][dog])
        class Night:
            tod = {'child': True, 'adult': True}
        class Day:
            tod = {'child': False, 'adult': False}
        self.assertTrue(rule(Night, {}, 'child'))
        self.assertFalse(rule(Day, {}, 'child'))
        self.assertFalse(rule(Night, {}, 'adult'))

    def exit_rule(self, region, target):
        return dict(self.logic.regions[region]['exits'])[target]

    def test_remake_exit_rules_replace_base_exits(self):
        class Day:
            tod = {'adult': True, 'child': True}
        river = self.exit_rule('ZR Front', 'Zora River')
        self.assertFalse(river(Day, {}, 'adult'))
        self.assertTrue(river(Day, {'Megaton Hammer': 1}, 'adult'))
        self.assertTrue(river(Day, {'Bomb Bag': 1}, 'child'))
        # The Bombchu Shop is open from the start (story_fixes.bombchu_shop_open_from_start).
        self.assertIn('Market Back Alley -> Market Bombchu Shop', self.data.remake['exit_rules'])
        shop = self.exit_rule('Market Back Alley', 'Market Bombchu Shop')
        self.assertTrue(shop(Day, {}, 'child'))

    def test_shops_and_minigames_ignore_time_but_keep_age(self):
        entrances = {
            ('Market', 'Market Bazaar'): 'child',
            ('Market', 'Market Mask Shop'): 'child',
            ('Market', 'Market Shooting Gallery'): 'child',
            ('Market', 'Market Potion Shop'): 'child',
            ('Market', 'Market Treasure Chest Game'): 'child',
            ('Market Back Alley', 'Market Bombchu Shop'): None,
            ('Kakariko Village', 'Kak Bazaar'): 'adult',
            ('Kakariko Village', 'Kak Shooting Gallery'): 'adult',
            ('Kakariko Village', 'Kak Potion Shop Front'): None,
            ('Kak Backyard', 'Kak Potion Shop Back'): 'adult',
        }
        for (region, target), required_age in entrances.items():
            gate = self.exit_rule(region, target)
            for day in (False, True):
                state = self.logic.new_state(Counter())
                state.tod = {'child': day, 'adult': day}
                for age in ('child', 'adult'):
                    self.assertEqual(gate(state, {}, age), required_age is None or required_age == age,
                                     (region, target, day, age))

    def test_water_temple_gate_open_for_adult_without_the_serenade(self):
        # The lake gate opens for adult Link (story_fixes.water_gate_for_adult, 21/11):
        # the base rule (Iron Boots, or Longshot and Golden Scale) is back.
        class Day:
            tod = {'adult': True, 'child': True}
        self.assertNotIn('Lake Hylia -> Water Temple Lobby', self.data.remake['exit_rules'])
        gate = self.exit_rule('Lake Hylia', 'Water Temple Lobby')
        self.assertTrue(gate(Day, {'Progressive Hookshot': 2, 'Progressive Scale': 2}, 'adult'))
        self.assertFalse(gate(Day, {'Progressive Hookshot': 1, 'Progressive Scale': 2}, 'adult'))
        self.assertTrue(gate(Day, {'Progressive Hookshot': 1, 'Iron Boots': 1}, 'adult'))
        self.assertFalse(gate(Day, {'Progressive Hookshot': 1, 'Iron Boots': 1}, 'child'))

    def test_rainbow_bridge_on_two_medallions(self):
        # The bridge scene follows the Shadow and Spirit Medallions (story_fixes, 21/11).
        class Day:
            tod = {'adult': True, 'child': True}
        bridge = self.exit_rule('Ganons Castle Grounds', 'Ganons Castle Lobby')
        medals = {'Shadow Medallion': 1, 'Spirit Medallion': 1}
        self.assertTrue(bridge(Day, medals, 'adult'))
        self.assertFalse(bridge(Day, {'Shadow Medallion': 1, 'Light Arrows': 1}, 'adult'))

    def test_unknown_remake_exit_is_refused(self):
        from oot_rando.logic import world
        world.REMAKE_EXIT_RULES['Nowhere -> Elsewhere'] = 'True'
        try:
            with self.assertRaises(ValueError):
                Logic(self.data, {'open_forest': 'closed_deku'})
        finally:
            del world.REMAKE_EXIT_RULES['Nowhere -> Elsewhere']

    def test_temple_of_time_scenes_follow_medallions(self):
        # Starting or shuffled medallions suffice without their original bosses.
        class Day:
            tod = {'adult': True, 'child': True}
        rules = dict(self.logic.location_rules)
        sheik = rules['Sheik at Temple'][0][1]
        self.assertTrue(sheik(Day, {'Forest Medallion': 1}, 'adult'))
        self.assertFalse(sheik(Day, {'Forest Medallion': 1}, 'child'))
        self.assertFalse(sheik(Day, {'Forest Temple Clear': 1}, 'adult'))
        kakariko = rules['Sheik in Kakariko'][0][1]
        three = {'Forest Medallion': 1, 'Fire Medallion': 1, 'Water Medallion': 1}
        self.assertTrue(kakariko(Day, three, 'adult'))
        self.assertFalse(kakariko(Day, three, 'child'))
        for missing in three:
            self.assertFalse(kakariko(Day, {m: 1 for m in three if m != missing}, 'adult'))
        self.assertFalse(kakariko(Day, {'Forest Temple Clear': 1, 'Fire Temple Clear': 1,
                                        'Water Temple Clear': 1}, 'adult'))
        lacs = rules['ToT Light Arrows Cutscene'][0][1]
        medals = {'Shadow Medallion': 1, 'Spirit Medallion': 1}
        self.assertTrue(lacs(Day, medals, 'adult'))
        self.assertFalse(lacs(Day, medals, 'child'))
        self.assertFalse(lacs(Day, {'Shadow Medallion': 1}, 'adult'))
        self.assertFalse(lacs(Day, {'Spirit Medallion': 1}, 'adult'))
        self.assertFalse(lacs(Day, {'Shadow Temple Clear': 1, 'Spirit Temple Clear': 1}, 'adult'))
        self.assertTrue(lacs(Day, dict(medals, **{'Shadow Temple Clear': 1, 'Spirit Temple Clear': 1}), 'adult'))

    def test_stricter_rules_stay_reachable_with_open_zones(self):
        # The stricter remake rules must not cut a check off once a zone starts
        # open; the boss events come from the boss rooms, never from the pouch.
        checks = ['Gerudo Training Ground Heavy Block First Chest', 'GC Maze Center Chest', 'GC Maze Right Chest',
                  'LH Sun', 'Big Poe Kill', 'Colossus Great Fairy Reward', 'OGC Great Fairy Reward',
                  'Sheik at Temple', 'Sheik in Kakariko', 'ToT Light Arrows Cutscene']
        events = {'Dodongos Cavern Clear', 'Forest Temple Clear', 'Fire Temple Clear', 'Water Temple Clear',
                  'Shadow Temple Clear', 'Spirit Temple Clear'}
        for options in ({'open_forest': 'closed_deku'}, {'open_forest': 'open'},
                        {'open_forest': 'open', 'open_kakariko': 'open'},
                        {'open_forest': 'open', 'open_door_of_time': True},
                        {'open_forest': 'open', 'zora_fountain': 'open', 'gerudo_fortress': 'open'}):
            logic = Logic(self.data, options)
            items = Counter({item: 9 for item in logic.referenced if item not in events})
            _, collected, _ = logic.sweep({check: None for check in checks}, logic.new_state(items))
            for check in checks:
                self.assertIn(check, collected, f'{check} with {options}')

    def test_lost_woods_chest_needs_adult_bean_ride(self):
        # The remake's only Lost Woods chest stands on a ledge served by the
        # adult bean platform (soil near the bridge), not in a bombable grotto.
        chest = 'LW Near Shortcuts Grotto Chest'
        self.assertEqual(self.logic.location_region[chest], 'Lost Woods')
        self.assertNotIn(chest, self.reachable({chest: None}, {'Bomb Bag': 1, 'Progressive Strength Upgrade': 3}))
        self.assertNotIn(chest, self.reachable({chest: None}, {'Magic Bean': 1}))
        self.assertNotIn(chest, self.reachable({chest: None}, {'Time Travel': 1}))
        self.assertIn(chest, self.reachable({chest: None}, {'Time Travel': 1, 'Magic Bean': 1}))

    def test_shop_wallet_age_and_bottle(self):
        shops = {'ZD Shop Item 1': None, 'GC Shop Item 5': None, 'Market Bombchu Shop Item 5': None,
                 'Market Potion Shop Item 8': None, 'KF Shop Item 1': None}
        everything_but = {item: 9 for item in self.logic.referenced}
        without_wallet = dict(everything_but, **{'Progressive Wallet': 0})
        reached = self.reachable(shops, without_wallet)
        self.assertNotIn('ZD Shop Item 1', reached)
        self.assertNotIn('GC Shop Item 5', reached)
        self.assertNotIn('Market Bombchu Shop Item 5', reached)
        self.assertIn('Market Potion Shop Item 8', reached)   # 50 rupees fits in the 200-rupee wallet
        self.assertIn('KF Shop Item 1', reached)
        one_wallet = self.reachable(shops, dict(everything_but, **{'Progressive Wallet': 1}))
        self.assertIn('Market Bombchu Shop Item 5', one_wallet)
        self.assertNotIn('GC Shop Item 5', one_wallet)        # 600 rupees needs the 1000-rupee wallet
        self.assertNotIn('ZD Shop Item 1', one_wallet)
        self.assertIn('GC Shop Item 5', self.reachable(shops, everything_but))
        self.assertIn('ZD Shop Item 1', self.reachable(shops, everything_but))

    def test_logic_bottles_match_ap_group(self):
        self.assertNotIn('Bottle with Big Poe', self.logic.bottles)
        self.assertIn('Deliver Letter', self.logic.bottles)

    def test_bombchus_require_bomb_bag_even_with_bombchus_in_logic(self):
        # In the 2026 remake, Link cannot hold Bombchus without a Bomb Bag (pouch capacity is 0).
        logic_bil = Logic(self.data, {'bombchus_in_logic': True})
        chus_no_bag = {
            'Bombchus': 1, 'Bombchus (5)': 1, 'Bombchus (10)': 1, 'Bombchus (20)': 1,
            'Buy Bombchu (5)': 1, 'Buy Bombchu (10)': 1, 'Buy Bombchu (20)': 1, 'Bombchu Drop': 1,
        }
        for helper in ('has_bombchus', 'found_bombchus', 'has_explosives'):
            fn = logic_bil.compile(helper)
            self.assertFalse(fn(None, chus_no_bag, 'child'), f'{helper} must be False without Bomb Bag')
            self.assertTrue(fn(None, dict(chus_no_bag, **{'Bomb Bag': 1}), 'child'), f'{helper} should be True with Bomb Bag')
        # Bombchu Bowling repeatable Bombchus & Kak GS Watchtower & GC GS Boulder Maze all stay blocked without Bomb Bag.
        checks = {
            'Market Bombchu Bowling Bombchus': None,
            'Kak GS Watchtower': None,
            'GC GS Boulder Maze': None,
        }
        _, got_no_bag, _ = logic_bil.sweep(checks, logic_bil.new_state(Counter(chus_no_bag)))
        self.assertNotIn('Market Bombchu Bowling Bombchus', got_no_bag)
        self.assertNotIn('Kak GS Watchtower', got_no_bag)
        self.assertNotIn('GC GS Boulder Maze', got_no_bag)
        _, got_with_bag, _ = logic_bil.sweep(checks, logic_bil.new_state(Counter(dict(chus_no_bag, **{'Bomb Bag': 1}))))
        self.assertIn('Market Bombchu Bowling Bombchus', got_with_bag)
        self.assertIn('Kak GS Watchtower', got_with_bag)
        self.assertIn('GC GS Boulder Maze', got_with_bag)


if __name__ == '__main__':
    unittest.main()


class GeneratedCodeTests(unittest.TestCase):
    """compile() only ever evaluates the shapes it generates."""

    def test_hostile_code_is_refused(self):
        from oot_rando.logic.rules import check_generated
        check_generated("lambda s,c,a:(c.get('Bow',0)>=1 and s.at('Root',lambda s,c,a:(a=='child')))")
        for source in ("lambda s,c,a:__import__('os').system('x')",
                       "lambda s,c,a:s.__class__",
                       "lambda s,c,a:c.get.__globals__",
                       "lambda s,c,a:open('x')",
                       "lambda s,c,a,b=print:b",
                       "lambda s,c,a:[x for x in c]",
                       "lambda s,c,a:c.get(key=1)",
                       "lambda s,c,a:c['x']",
                       "lambda s,c,a:1.5"):
            with self.subTest(source=source), self.assertRaises(ValueError):
                check_generated(source)

    def test_seed_values_stay_quoted(self):
        # A seed's tracking.json gives the tracker its settings and extra requirements.
        from oot_rando.logic.rando_options import defaults
        from oot_rando.randomizer.full_randomizer import ap_settings
        settings = ap_settings(defaults(), True)
        settings['starting_age'] = "child')+__import__('os').system('echo pwned')#"
        hostile_item = "Bow',0)>=0 or __import__('os').system('x') or c.get('"
        logic = Logic(World(), settings, extra_location_requirements={'KF Kokiri Sword Chest': {hostile_item}})
        rule = logic.compile('True', {hostile_item})
        self.assertFalse(rule(None, {}, 'child'))      # the hostile name is only an item name
        self.assertTrue(rule(None, {hostile_item: 1}, 'child'))


class RoomRegionTests(unittest.TestCase):
    def test_guard_house_pots_are_guard_house_pots(self):
        from oot_rando.game.extra_sources import room_region
        pot = {'folder': 'Market', 'source': 'pots', 'variants': [{'position': [8.4, 102.0, 59.1]}]}
        self.assertEqual(room_region(pot), 'Market Guard House')
        alley = {'folder': 'Market', 'source': 'pots', 'variants': [{'position': [-42.0, 98.0, 26.0]}]}
        self.assertIsNone(room_region(alley))
        crate = dict(pot, source='crates')
        self.assertEqual(room_region(crate), 'Market Guard House')
        rock = dict(pot, source='rocks')
        self.assertIsNone(room_region(rock))


class AreaPotTests(unittest.TestCase):
    def test_overworld_pots_and_crates_have_their_area(self):
        from oot_rando.game.extra_sources import AREA_REGIONS
        self.assertEqual(AREA_REGIONS['KakarikoVillage'], 'Kakariko Village')
        self.assertEqual(AREA_REGIONS['GerudoFortress'], 'Gerudo Fortress')
        self.assertNotIn('ShadowTemple', AREA_REGIONS)          # dungeons keep the whole-dungeon rule
        from oot_rando.game.extra_sources import BEYOND_THE_AREA
        self.assertIn('GanonCastle#pots#1337254747199514230', BEYOND_THE_AREA)   # crumbling castle
        from oot_rando.game.extra_sources import AFTER_GANONDORF
        self.assertIn('HyruleCastle#crates#5862372604076992768', AFTER_GANONDORF)   # store room: filler only


class N64PotRuleTests(unittest.TestCase):
    def test_medigoron_pot_needs_bombs_hammer_or_strength(self):
        from oot_rando.game.extra_sources import N64_POTS, AFTER_GANONDORF
        self.assertEqual(N64_POTS['GoronCity#pots#5019133693822726830'], ('GC Medigoron Pot',))
        self.assertEqual(len(AFTER_GANONDORF), 6)


class N64PotNameTests(unittest.TestCase):
    def test_every_named_pot_rule_exists_in_the_logic(self):
        from oot_rando.game.extra_sources import N64_POT_NAMES
        from oot_rando.logic.rules import Logic
        from oot_rando.logic.world import World
        logic = Logic(World(), {})
        for pattern, member in N64_POT_NAMES:
            with self.subTest(pattern=pattern):
                if member.startswith('Region|'):
                    self.assertIn(member[len('Region|'):], logic.regions)
                elif member.startswith('Souls|'):
                    self.assertIn(member[len('Souls|'):], logic.referenced | {'HF Northwest Storms Grotto'})
                else:
                    self.assertIn(member, logic.location_region)


class BigPoeSameRuleTests(unittest.TestCase):
    def test_both_rewards_share_the_sheet_rule(self):
        import re
        from oot_rando.paths import resource
        text = resource('logic', 'world', 'remake.json').read_text(encoding='utf-8')
        rule = lambda name: re.search(r'"' + name + r'": \{\s*"rule": "([^"]+)"', text).group(1)
        self.assertIn('Market Big Poes 1st Reward', text)
        self.assertEqual(rule('Market 10 Big Poes'), rule('Market Big Poes 1st Reward'))


class RemediationRuleAndSaveTests(unittest.TestCase):
    """Tests for 2026 remake rule/exit/event fixes, parser validation, and save header growth."""

    @classmethod
    def setUpClass(cls):
        cls.data = World()
        cls.logic = Logic(cls.data, {'open_forest': 'closed_deku'})

    def reachable(self, placements, counts=(), logic=None):
        lg = logic or self.logic
        _, collected, _ = lg.sweep(placements, lg.new_state(Counter(counts)))
        return collected

    def test_at_night_rejects_accidental_call_arguments(self):
        for bad in ("is_child and at_night (Fairy)", "at_day (True)", "at_dampe_time (Bow)"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.logic.compile(bad)
        # Market Night Green Rupee Crate 3 enforces deadly_bonks == 'ohko' guard.
        ohko = Logic(self.data, {'open_forest': 'open', 'deadly_bonks': 'ohko'})
        self.assertNotIn('Market Night Green Rupee Crate 3',
                         self.reachable({'Market Night Green Rupee Crate 3': None},
                                        {'Ocarina': 1, 'Suns Song': 1}, ohko))
        self.assertIn('Market Night Green Rupee Crate 3',
                      self.reachable({'Market Night Green Rupee Crate 3': None},
                                     {'Ocarina': 1, 'Suns Song': 1, 'Fairy': 1}, ohko))

    def test_root_phantom_adult_never_leaks_shrub_or_deku_events_in_sphere_0(self):
        self.assertNotIn('Root', self.data.remake['events'])
        state, _, _ = self.logic.sweep({}, self.logic.new_state(Counter()))
        # Unarmed Child Link (no Kokiri Sword, no Time Travel) must not get shrub/deku events.
        for ev in ('Can Cut Shrubs', 'Can Stun Deku', 'Child Can Cut Shrubs',
                   'Child Can Stun Deku', 'Adult Can Cut Shrubs', 'Adult Can Stun Deku'):
            self.assertEqual(state.counts.get(ev, 0), 0, ev)
        # Once Time Travel is active (Master Sword unshuffled), Adult gets Adult events, NOT Child events.
        tt_state, _, _ = self.logic.sweep({}, self.logic.new_state(Counter({'Time Travel': 1})))
        self.assertEqual(tt_state.counts.get('Adult Can Cut Shrubs', 0), 1)
        self.assertEqual(tt_state.counts.get('Child Can Cut Shrubs', 0), 0)
        self.assertEqual(tt_state.counts.get('Child Can Stun Deku', 0), 0)

    def test_stop_rolling_goron_adult_replaces_base_bow_rule(self):
        goron_events = dict(self.logic.regions['Goron City']['events'])
        self.assertEqual(len([e for e, _ in self.logic.regions['Goron City']['events']
                              if e == 'Stop GC Rolling Goron as Adult']), 1)
        stop = goron_events['Stop GC Rolling Goron as Adult']
        self.assertFalse(stop(None, {'Bow': 1}, 'adult'))
        self.assertTrue(stop(None, {'Progressive Strength Upgrade': 1}, 'adult'))
        self.assertTrue(stop(None, {'Bomb Bag': 1}, 'adult'))
        self.assertFalse(stop(None, {'Bomb Bag': 1}, 'child'))

    def test_dmt_summit_and_dmc_ladder_require_remake_obstacles(self):
        # DMT bean + Strength alone cannot bypass the y=135..138 boulder wall to Summit.
        bean_only = {'Time Travel': 1, 'Magic Bean': 1, 'Progressive Strength Upgrade': 1,
                     'Ocarina': 1, 'Zeldas Lullaby': 1, 'Zeldas Letter': 1}
        state, _, _ = self.logic.sweep({}, self.logic.new_state(Counter(bean_only)))
        self.assertNotIn('Death Mountain Summit', state.reached['adult'])
        self.assertNotIn('DMC Ladder Area Nearby', state.reached['adult'])
        with_hammer = dict(bean_only, **{'Megaton Hammer': 1, 'Goron Tunic': 1})
        state_h, _, _ = self.logic.sweep({}, self.logic.new_state(Counter(with_hammer)))
        self.assertIn('DMC Ladder Area Nearby', state_h.reached['adult'])
        self.assertIn('Death Mountain Summit', state_h.reached['adult'])

    def test_cross_age_and_bare_item_fixes(self):
        # OG GS requires Hookshot even if Adult reaches OGC unarmed.
        unarmed = Logic(self.data, {'open_forest': 'open', 'shuffle_master_sword': True})
        self.assertNotIn('OGC GS', self.reachable({'OGC GS': None}, {'Time Travel': 1}, unarmed))
        self.assertIn('OGC GS', self.reachable({'OGC GS': None},
                                               {'Time Travel': 1, 'Progressive Hookshot': 1}, unarmed))
        # ZD King Zora Thawed is strictly Adult-only.
        kz = dict(self.logic.location_rules)['ZD King Zora Thawed'][0][1]
        self.assertFalse(kz(None, {'King Zora Thawed': 1}, 'child'))
        self.assertTrue(kz(None, {'King Zora Thawed': 1}, 'adult'))
        # Spirit Temple Silver Gauntlets Chest 3-key Longshot route requires is_adult.
        sg = dict(self.logic.location_rules)['Spirit Temple Silver Gauntlets Chest'][0][1]
        inv = {'Bomb Bag': 1, 'Progressive Hookshot': 2, 'Small Key (Spirit Temple)': 3}
        self.assertFalse(sg(None, inv, 'child'))
        self.assertTrue(sg(None, inv, 'adult'))
        # KF Underwater Rupee Reach is Child + dive (Adult Iron Boots never sets it).
        kf_ev = dict(self.logic.regions['Kokiri Forest']['events'])['KF Underwater Rupee Reach']
        self.assertFalse(kf_ev(None, {'Iron Boots': 1}, 'adult'))
        self.assertTrue(kf_ev(None, {'Progressive Scale': 1}, 'child'))

    def test_persist_skulltula_dead_flags_grows_savedatasize_and_offsetpos_only(self):
        from oot_rando.formats import byml_codec as codec
        from oot_rando.patching.repeatable_adapter import murmur3
        from oot_rando.patching.source_textures import persist_skulltula_dead_flags
        f1 = 'IsGoldSkullDead.IsGoldSkullDead_111'
        f2 = 'IsGoldSkullDead.IsGoldSkullDead_222'
        raw = codec.dump({
            'endian': '<',
            'version': 7,
            'root': {
                'MetaData': {
                    'SaveDataSize': [715004, 0],
                    'SaveDataOffsetPos': [106824, 0],
                    'AllDataSaveSize': 853996,
                    'AllDataSaveOffset': 117336,
                },
                'Data': {
                    'Bool': [
                        {'Hash': codec.U32(murmur3(f1)), 'SaveFileIndex': -1, 'ResetTypeValue': 25},
                        {'Hash': codec.U32(murmur3(f2)), 'SaveFileIndex': 0, 'ResetTypeValue': 24},
                    ],
                },
            },
        })
        patched = persist_skulltula_dead_flags(raw, [{'flag': f1}, {'flag': f2}])
        root = codec.load(patched)['root']
        meta = root['MetaData']
        # Only f1 transitioned from SaveFileIndex != 0 to 0 (+8 bytes).
        self.assertEqual(meta['SaveDataSize'][0], 715004 + 8)
        self.assertEqual(meta['SaveDataOffsetPos'][0], 106824 + 8)
        self.assertEqual(meta['AllDataSaveSize'], 853996)
        self.assertEqual(meta['AllDataSaveOffset'], 117336)
