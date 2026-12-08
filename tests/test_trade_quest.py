"""Trade quests: Child Trading, Adult Trading (patching/trade_quest.py) and Biggoron's Sword.
NUP tests need OOT_NUP."""
import _src_path  # noqa: F401
import os
import unittest

from oot_rando.catalog.hashing import murmur3
from oot_rando.logic import rando_options
from oot_rando.patching import trade_quest
from oot_rando.randomizer.full_randomizer import enabled_sources, source_family, source_in_scope

NUP = os.environ.get('OOT_NUP')


def options(**changes):
    return dict(rando_options.defaults(), **changes)


def timer_term(step):
    return [[1, 648208412], [2, murmur3(step)], [18, 1000 + len(step)], [16, 1], [5], [3]]


class Chain(unittest.TestCase):
    def test_counter(self):
        self.assertEqual(trade_quest.CHAIN_LENGTH, 10)
        self.assertEqual([trade_quest.counted_item(n) for n in (1, 2, 3, 9, 10)],
                         ['Claim Check', 'Eyedrops', 'Eyeball Frog', 'Cojiro', 'Pocket Egg'])
        for wrong in (0, 11):
            with self.assertRaises(ValueError):
                trade_quest.counted_item(wrong)

    def test_items_by_mode(self):
        self.assertEqual(rando_options.adult_trade_items(options()), [])
        self.assertEqual(rando_options.adult_trade_items(options(adult_trade='reduced', adult_trade_count=3)),
                         ['Eyeball Frog'])
        self.assertEqual(rando_options.adult_trade_items(options(adult_trade='cucco_claim')),
                         ['Pocket Cucco', 'Claim Check'])

    def test_record_and_condition(self):
        record = trade_quest.record('Claim Check')
        self.assertEqual((record['style'], record['steps'], record['event']),
                         ('steps', [[trade_quest.CHALLENGE, 'Step11']], 'RandoTrade_Item_ClaimCheck'))
        self.assertEqual(trade_quest.ready_program('Claim Check'), [[0, murmur3('IsGet.Item_ClaimCheck')]])
        # The cucco never moves the quest back once the Claim Check took it further.
        self.assertEqual(trade_quest.ready_program('Pocket Cucco')[1:],
                         [[10, murmur3(trade_quest.GUARDS['Pocket Cucco'])], [5], [3]])

    def test_timer_without_the_found_step(self):
        program = timer_term('Step04') + timer_term('Step09') + timer_term('Step10') + [[4], [4]]
        self.assertEqual(trade_quest.timer_program(program, ['Step09']),
                         timer_term('Step04') + timer_term('Step10') + [[4]])
        self.assertEqual(trade_quest.timer_steps(['Eyeball Frog', 'Claim Check']), ['Step09'])
        self.assertEqual(trade_quest.timer_steps(['Pocket Cucco', 'Claim Check']), [])
        with self.assertRaises(ValueError):
            trade_quest.timer_program(program[:-1], ['Step09'])
        with self.assertRaises(ValueError):
            trade_quest.timer_program(program, ['Step05'])


class Options(unittest.TestCase):
    def test_defaults(self):
        values = rando_options.defaults()
        self.assertEqual((values['shuffle_child_trade'], values['adult_trade'], values['shuffle_biggoron_sword']),
                         ('vanilla', 'vanilla', True))
        self.assertTrue(rando_options.BY_NAME['shuffle_child_trade'].supported('shuffle'))
        self.assertFalse(rando_options.BY_NAME['shuffle_child_trade'].supported('skip_child_zelda'))
        self.assertTrue(rando_options.BY_NAME['adult_trade'].supported('shuffle'))

    def test_sword_follows_the_quest_rewards_in_older_settings(self):
        for quest in (False, True):
            stored = rando_options.recorded(options(shuffle_quest_rewards=quest, shuffle_biggoron_sword=quest))
            self.assertNotIn('shuffle_biggoron_sword', stored)
            self.assertIs(rando_options.validate(stored)['shuffle_biggoron_sword'], quest)
        stored = rando_options.recorded(options())
        self.assertIs(stored['shuffle_biggoron_sword'], True)

    def test_trade_items_never_spoil_in_the_logic(self):
        self.assertNotIn('disable_trade_revert', rando_options.ap_settings(options(), True))
        self.assertIs(rando_options.ap_settings(options(adult_trade='reduced'), True)['disable_trade_revert'], True)

    def test_presets(self):
        everything = rando_options.preset('everything')
        self.assertEqual((everything['shuffle_child_trade'], everything['adult_trade'],
                          everything['shuffle_biggoron_sword']), ('shuffle', 'shuffle', True))
        classic = rando_options.preset('ap_defaults')
        self.assertEqual((classic['adult_trade'], classic['shuffle_biggoron_sword']), ('vanilla', True))


class Families(unittest.TestCase):
    def entry(self, ap, source='npc'):
        return {'source': source, 'ap': [ap], 'folder': 'KakarikoVillage'}

    def test_trade_checks_follow_their_options(self):
        malon, letter = self.entry('HC Malon Egg'), self.entry('HC Zeldas Letter', 'quest')
        anju, biggoron = self.entry('Kak Anju as Adult'), self.entry('DMT Biggoron', 'quest')
        self.assertEqual([source_family(e) for e in (malon, letter, anju, biggoron)],
                         ['child_trade', 'zelda_letter', 'adult_trade', 'biggoron'])
        vanilla = enabled_sources(options(shuffle_npc_gifts=True, shuffle_quest_rewards=True,
                                          shuffle_biggoron_sword=False))
        self.assertFalse(any(source_in_scope(e, vanilla) for e in (malon, anju, biggoron)))
        # Zelda's spot stays in play with the quest rewards (kept at Zelda: kept_for_child_trade).
        self.assertTrue(source_in_scope(letter, vanilla))
        self.assertFalse(source_in_scope(letter, enabled_sources(options(shuffle_quest_rewards=False))))
        shuffled = enabled_sources(options(shuffle_child_trade='shuffle', adult_trade='reduced'))
        self.assertTrue(all(source_in_scope(e, shuffled) for e in (malon, letter, anju, biggoron)))
        trade = {'source': 'npc', 'ap': [], 'guards': ['Souls|LW Grog Trade Cojiro'], 'folder': 'LostWood'}
        self.assertEqual(source_family(trade), 'adult_trades')
        self.assertFalse(source_in_scope(trade, shuffled))
        self.assertTrue(source_in_scope(trade, enabled_sources(options(adult_trade='shuffle'))))
        # An open Kakariko gate still shuffles Zelda's spot with the quest rewards, as before.
        gate = enabled_sources(options(open_kakariko='open', shuffle_quest_rewards=True))
        self.assertTrue(source_in_scope(letter, gate))


class Pins(unittest.TestCase):
    def test_trade_npcs_found_in_their_area(self):
        from oot_rando.game import map_places

        def actor(name, x):
            return {'Gyaml': name, 'Translate': [x, 1.0, 2.0]}
        maps = {'Banc/HyruleCastle/HyruleCastle_Child_Dynamic.bcett.byml.zs': {'root': {'Actors': [
                    actor('Npc_Hylia_Malon_Child', 4.0)]}},
                'Banc/LonLonRanch/LonLonRanch_Child_Dynamic.bcett.byml.zs': {'root': {'Actors': [
                    actor('Npc_Hylia_Malon_Child', 9.0)]}}}
        matches = {'npc#HC Malon Egg': {'source': 'npc', 'variants': [
            {'resource': 'EventFlow/Goto_HyruleCastle.bfevfl.zs', 'event': 'Event35'}]}}
        self.assertEqual(map_places.event_places(matches, maps),
                         {'npc#HC Malon Egg': [{'map': 'HyruleCastle_Child', 'area': 'HyruleCastle', 'age': 'child',
                                                'x': 4.0, 'y': 1.0, 'z': 2.0}]})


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
        values = rando_options.validate(dict(rando_options.preset('everything'), **overrides))
        return full_randomizer.plan(self.data, values, self.groups, self.enemies, seed, True, extra=self.extra)

    def items(self, result):
        return {p['item'] for p in result['placements']}

    def test_child_shuffled(self):
        placed = self.items(self.plan('t-child', shuffle_child_trade='shuffle'))
        self.assertTrue({'Weird Egg', 'Zeldas Letter'} <= placed)

    def test_adult_modes(self):
        for seed, overrides, wanted in (('t-red', {'adult_trade': 'reduced', 'adult_trade_count': 3}, {'Eyeball Frog'}),
                                        ('t-cc', {'adult_trade': 'cucco_claim'}, {'Pocket Cucco', 'Claim Check'})):
            with self.subTest(seed):
                placed = self.items(self.plan(seed, **overrides))
                self.assertTrue(wanted <= placed, placed & {'Pocket Egg', 'Pocket Cucco', 'Claim Check', 'Eyeball Frog'})
                self.assertNotIn('Pocket Egg', placed)

    def test_game_files(self):
        """The quest jumps written in the real item-get flow, the real GameData (timer included)."""
        from game_fixture import _open
        from oot_rando.formats.inspect_resources import decompress
        from oot_rando.patching import ap_mailbox
        from oot_rando.patching.event_info import flow_path
        from oot_rando.patching.soul_adapter import GAMEDATA
        nup, dic, members = _open()
        try:
            read = lambda path: decompress(nup.read(members[path]), dic)
            flow, donor, gamedata = read(ap_mailbox.FLOW_PATH), read(flow_path(trade_quest.DONOR_FLOW)), read(GAMEDATA)
        finally:
            nup.stream.close()
        for items in (['Eyeball Frog'], ['Pocket Cucco', 'Claim Check'], ['Pocket Egg']):
            with self.subTest(items):
                written = ap_mailbox.add_entries(flow, [trade_quest.record(i) for i in items], donor=donor)
                self.assertGreater(len(written), len(flow) // 2)
                patched = trade_quest.add_expressions(gamedata, items)
                self.assertTrue(trade_quest.expressions_applied(patched, gamedata, items))
                self.assertFalse(trade_quest.expressions_applied(gamedata, gamedata, items))

    def test_trade_checks_have_map_pins(self):
        from game_fixture import scan_maps
        from oot_rando.game import map_places
        result = self.plan('t-pins', shuffle_child_trade='shuffle', adult_trade='cucco_claim')
        places = map_places.event_places(result['matches'], scan_maps()[0])
        found = {result['matches'][gid]['ap'][0]: where for gid, where in places.items()
                 if result['matches'][gid].get('ap')}
        missing = {'HC Malon Egg', 'HC Zeldas Letter', 'Kak Anju as Adult', 'DMT Biggoron'} - set(found)
        self.assertFalse(missing, missing)

    def test_adult_shuffled(self):
        from oot_rando.game.extra_sources import TRADE_EVENTS
        result = self.plan('t-shuffle', adult_trade='shuffle')
        placed = self.items(result)
        self.assertTrue(set(rando_options.ADULT_TRADE_SEQUENCE) <= placed,
                        set(rando_options.ADULT_TRADE_SEQUENCE) - placed)
        checks = {p['id'] for p in result['placements']}
        self.assertTrue({'npc#' + name for name in TRADE_EVENTS} <= checks)

    def test_shuffled_game_files(self):
        from game_fixture import _open
        from oot_rando.formats.inspect_resources import decompress
        from oot_rando.patching.soul_adapter import GAMEDATA
        nup, dic, members = _open()
        try:
            anju, gamedata = (decompress(nup.read(members[p]), dic) for p in (trade_quest.ANJU_FLOW, GAMEDATA))
        finally:
            nup.stream.close()
        self.assertEqual(trade_quest.anju_any_order(anju)[1], 1)
        self.assertTrue(trade_quest.timer_off_applied(trade_quest.timer_off(gamedata)))
        self.assertFalse(trade_quest.timer_off_applied(gamedata))

    def test_vanilla_sword_stays(self):
        result = self.plan('t-sword', shuffle_biggoron_sword=False, adult_trade='vanilla')
        self.assertNotIn('Biggoron Sword', self.items(result))


if __name__ == '__main__':
    unittest.main()
