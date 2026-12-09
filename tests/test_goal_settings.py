"""Counted rainbow bridges, Ganon's Boss Key modes and the bridge sign (Thonius, #suggestions 05/12)."""
import _src_path  # noqa: F401  (src on sys.path)
import itertools
import os
import unittest
from collections import Counter

from oot_rando.catalog.hashing import murmur3
from oot_rando.logic import rando_options
from oot_rando.patching import goal_conditions as g

NUP = os.environ.get('OOT_NUP')


def evaluate(program, helpers, bools=(), ints=None):
    """Run a BoolExp program: Bools held (names), Ints ({name: value}), helpers by name."""
    by_hash = {murmur3(name): body for name, body in helpers.items()}
    held = {murmur3(name) for name in bools}
    values = {murmur3(name): value for name, value in (ints or {}).items()}
    stack = []
    for step in program:
        op = step[0]
        if op == 0:
            stack.append(step[1] in held)
        elif op == 10:
            stack.append(evaluate(by_hash[step[1]], helpers, bools, ints))
        elif op == 8:
            stack.append(values.get(step[1], 0) == step[2])
        elif op in (3, 4):
            b, a = stack.pop(), stack.pop()
            stack.append((a and b) if op == 3 else (a or b))
        elif op == 5:
            stack.append(not stack.pop())
        else:
            raise AssertionError(step)
    assert len(stack) == 1
    return stack[0]


class GoalConditions(unittest.TestCase):
    def test_at_least_rewards(self):
        for mode, names in g.REWARD_FLAGS.items():
            for count in range(1, len(names) + 1):
                program, helpers = g.at_least('T_', mode, count)
                for bits in itertools.product((False, True), repeat=len(names)):
                    held = [n for n, bit in zip(names, bits) if bit]
                    self.assertEqual(evaluate(program, helpers, held), len(held) >= count, (mode, count, held))

    def test_full_counts_keep_the_older_programs(self):
        """All medallions / all rewards: the plain AND chain of the seeds made before the counts."""
        from oot_rando.patching import story_fixes as s
        for mode, flags in s.BRIDGE_REWARDS.items():
            self.assertEqual(s._bridge_program(mode), s._bridge_program((mode, len(flags))))
            self.assertEqual(g.at_least('T_', mode, len(flags))[1], {})

    def test_tokens_and_hearts(self):
        tokens, helpers = g.at_least('T_', 'tokens', 30)
        self.assertEqual(helpers, {})
        for held, expected in ((0, False), (29, False), (30, True), (100, True)):
            self.assertEqual(evaluate(tokens, {}, ints={g.TOKENS: held}), expected, held)
        hearts, _ = g.at_least('T_', 'hearts', 5)
        # MaxLife counts quarter hearts: 12 at the start (3 hearts).
        for quarters, expected in ((12, False), (19, False), (20, True), (23, True), (80, True)):
            self.assertEqual(evaluate(hearts, {}, ints={g.MAX_LIFE: quarters}), expected, quarters)
        with self.assertRaises(ValueError):
            g.at_least('T_', 'hearts', 21)

    def test_texts(self):
        from oot_rando.patching import bridge_sign
        self.assertEqual(g.goal_text('medallions', 6), '6 Medallions')
        self.assertEqual(g.goal_text('hearts', 1), '1 Heart')
        text = bridge_sign.sign_text(('tokens', 40), ('medallions', 3))
        flat = ' '.join(text.split())
        self.assertIn('40 Gold Skulltula Tokens', flat)
        self.assertIn("Ganon's Boss Key comes to those who hold 3 Medallions", flat)
        self.assertIn('Shadow and Spirit', ' '.join(bridge_sign.sign_text('vanilla').split()))
        # 07/12: a 70-character line ran past the box. Short lines, three per page.
        for sign in (text, bridge_sign.sign_text('vanilla'), bridge_sign.sign_text(('hearts', 20), ('tokens', 100))):
            pages = sign.split(bridge_sign.PAGE)
            self.assertLessEqual(len(pages), 2)
            for page in pages:
                lines = page.split('\n')
                self.assertLessEqual(len(lines), 3, page)
                self.assertLessEqual(max(len(line) for line in lines), bridge_sign.LINE, page)


class GoalOptions(unittest.TestCase):
    def test_defaults_are_the_maximum_and_unrecorded(self):
        defaults = rando_options.defaults()
        for mode, (bridge, key, top) in rando_options.GOAL_COUNTS.items():
            self.assertEqual((defaults[bridge], defaults[key]), (top, top), mode)
            self.assertNotIn(bridge, rando_options.recorded(rando_options.validate({})))
        self.assertTrue(rando_options.BY_NAME['bridge_tokens'].supported('random'))
        self.assertFalse(rando_options.BY_NAME['ganon_bosskey_tokens'].supported('random'))
        for value in ('vanilla', 'dungeon', 'overworld', 'any_dungeon', 'keysanity', 'stones', 'medallions',
                      'dungeons', 'tokens', 'hearts'):
            self.assertTrue(rando_options.BY_NAME['shuffle_ganon_bosskey'].supported(value), value)
        for value in ('stones', 'medallions', 'dungeons', 'tokens', 'hearts', 'random'):
            self.assertTrue(rando_options.BY_NAME['bridge'].supported(value), value)

    def test_random_bridge_is_drawn_once_per_seed(self):
        options = rando_options.validate({'bridge': 'random'})
        seen = set()
        for key in ('a', 'b', 'c', 'd', 'e', 'f', 'g', 'h'):
            mode, count = rando_options.bridge_requirement(options, key)
            self.assertEqual((mode, count), rando_options.bridge_requirement(options, key))
            self.assertIn(mode, rando_options.GOAL_COUNTS)
            self.assertTrue(1 <= count <= rando_options.GOAL_COUNTS[mode][2])
            drawn = rando_options.with_drawn(options, key)
            self.assertEqual(rando_options.drawn_bridge(drawn), (mode, count))
            seen.add(mode)
        self.assertGreater(len(seen), 1)
        counted = rando_options.validate({'bridge': 'hearts', 'bridge_hearts': 'random'})
        mode, count = rando_options.bridge_requirement(counted, 'x')
        self.assertEqual(mode, 'hearts')
        self.assertTrue(1 <= count <= 20)

    def test_logic_settings(self):
        plain = rando_options.ap_settings(rando_options.validate({}), True)
        self.assertFalse([k for k in plain if k.startswith(('bridge_', 'ganon_bosskey_'))])
        counted = rando_options.ap_settings(rando_options.validate(
            {'bridge': 'stones', 'bridge_stones': 2, 'shuffle_ganon_bosskey': 'hearts', 'ganon_bosskey_hearts': 9}), True)
        self.assertEqual((counted['bridge_stones'], counted['ganon_bosskey_hearts']), (2, 9))
        self.assertEqual(rando_options.ganon_key_requirement(rando_options.validate(
            {'shuffle_ganon_bosskey': 'hearts', 'ganon_bosskey_hearts': 9})), ('hearts', 9))
        self.assertIsNone(rando_options.ganon_key_requirement(rando_options.validate(
            {'shuffle_ganon_bosskey': 'overworld'})))

    def test_token_goals_stop_at_the_native_remake_maximum(self):
        from oot_rando.archipelago import bridge

        specs = {spec['name']: spec for spec in bridge.ap_option_specs()}
        for count, mode in rando_options.TOKEN_GOAL_MODES.items():
            with self.subTest(count=count):
                top = rando_options.MAX_GOAL_TOKENS
                self.assertEqual(top, 98)
                self.assertEqual(specs[count]['default'], top)
                self.assertIn(top, specs[count]['values'])
                self.assertNotIn(top + 1, specs[count]['values'])
                self.assertNotIn(100, specs[count]['values'])
                for legacy in (99, 100):
                    saved = rando_options.validate({count: legacy})
                    self.assertEqual(saved[count], top)
                    self.assertNotIn(count, rando_options.recorded(saved))
                    with self.assertRaisesRegex(ValueError, 'choose at most 98'):
                        rando_options.validate({mode: 'tokens', count: legacy}, supported_only=True)
                active = rando_options.validate({mode: 'tokens'}, supported_only=True)
                self.assertEqual(rando_options.recorded(active)[count], top)
                self.assertEqual(rando_options.ap_settings(active, True)[count], top)

    def test_import_of_legacy_yaml_reports_only_an_active_unreachable_goal(self):
        old = "game: OoT Remake\nOoT Remake:\n  bridge_tokens: '100'\n  ganon_bosskey_tokens: '99'\n"
        values, ignored = rando_options.from_ap_yaml(old)
        self.assertFalse(ignored)
        self.assertEqual(values['bridge_tokens'], 98)
        self.assertEqual(values['ganon_bosskey_tokens'], 98)
        values, ignored = rando_options.from_ap_yaml(old + "  bridge: {tokens: 1}\n")
        self.assertEqual(values['bridge'], 'tokens')
        self.assertEqual(values['bridge_tokens'], 98)
        self.assertEqual(len(ignored), 1)
        self.assertIn('bridge_tokens: 100 is not reachable', ignored[0])

    def test_archipelago_ice_arrows_reach_the_blue_fire_logic(self):
        from oot_rando.archipelago.bridge import full_options
        from oot_rando.logic.rules import Logic
        from oot_rando.logic.world import World

        data = World()
        inventory = {'Bow': 1, 'Ice Arrows': 1, 'Magic Meter': 1}
        for enabled in (False, True):
            with self.subTest(enabled=enabled):
                options, open_forest = full_options({'blue_fire_arrows': enabled})
                settings = rando_options.ap_settings(options, open_forest)
                self.assertEqual('blue_fire_arrows' in settings, enabled)
                logic = Logic(data, settings)
                state = logic.new_state(inventory)
                blue_fire = logic.compile('Blue_Fire')
                self.assertEqual(bool(blue_fire(state, state.counts, 'adult')), enabled)
                self.assertFalse(blue_fire(state, state.counts, 'child'))

    def test_logic_gates_the_castle_and_the_key(self):
        from oot_rando.logic.rules import MEDALLIONS, STONES, Logic
        from oot_rando.logic.world import World
        world = World()
        base = ('Ocarina', 'Song of Time', 'Light Arrows', 'Hover Boots', 'Longshot', 'Progressive Hookshot', 'Bow',
                'Progressive Strength Upgrade', 'Zeldas Lullaby', 'Eponas Song', 'Suns Song', 'Sarias Song',
                'Song of Storms', 'Progressive Scale', 'Iron Boots', 'Megaton Hammer', 'Bomb Bag')

        def logic(**settings):
            return Logic(world, dict({'open_forest': 'open', 'starting_age': 'adult', 'open_door_of_time': True},
                                     **settings))

        def reaches(settings, rewards, where='Ganons Castle Lobby'):
            rules = logic(**settings)
            state, _, _ = rules.sweep({}, rules.new_state(Counter(dict.fromkeys(base + tuple(rewards), 1))))
            return where in state.reached['adult']
        self.assertTrue(reaches({'bridge': 'stones', 'bridge_stones': 2}, STONES[:2]))
        self.assertFalse(reaches({'bridge': 'stones', 'bridge_stones': 2}, STONES[:1]))
        self.assertTrue(reaches({'bridge': 'dungeons', 'bridge_rewards': 4}, MEDALLIONS[:2] + STONES[:2]))
        self.assertFalse(reaches({'bridge': 'dungeons', 'bridge_rewards': 4}, MEDALLIONS[:3]))
        rules = logic(shuffle_ganon_bosskey='medallions', ganon_bosskey_medallions=3)
        three = rules.new_state(Counter(dict.fromkeys(base + MEDALLIONS[:3], 1)))
        two = rules.new_state(Counter(dict.fromkeys(base + MEDALLIONS[:2], 1)))
        self.assertTrue(rules.accessible(rules.sweep({}, three)[0], 'Gift from Sages'))
        self.assertFalse(rules.accessible(rules.sweep({}, two)[0], 'Gift from Sages'))


class GanonKey(unittest.TestCase):
    def test_programs_and_record(self):
        from oot_rando.patching import ganon_key
        found = ganon_key.programs('medallions', 3)
        self.assertIn(ganon_key.READY, found)
        self.assertTrue(all(name.startswith(ganon_key.HELPER_PREFIX) for name in found if name != ganon_key.READY))
        record = ganon_key.record()
        self.assertEqual((record['actor'], record['got'], record['style']),
                         ('Item_BossKey_Ganon', ganon_key.GIVEN, 'get'))


class BridgeSign(unittest.TestCase):
    def test_sign_actor_is_a_renamed_copy(self):
        from oot_rando.patching import bridge_sign
        template = {'Gyaml': bridge_sign.SIGN, 'Hash': 5, 'Name': 'DeathMountainTrail_001', 'Translate': [1., 2., 3.],
                    'Rotate': [0., 1., 0.], 'Phive': {'Placement': {'ID': 5}}, 'SRTHash': 9}
        actor = bridge_sign.sign_actor(template)
        self.assertEqual((actor['Name'], int(actor['Hash']), int(actor['Phive']['Placement']['ID'])),
                         (bridge_sign.NAME, bridge_sign.SIGN_HASH, bridge_sign.SIGN_HASH))
        self.assertEqual(actor['Translate'], list(bridge_sign.POSITION))
        self.assertNotIn('SRTHash', actor)
        self.assertEqual(template['Name'], 'DeathMountainTrail_001')    # the template is untouched


@unittest.skipUnless(NUP, 'OOT_NUP absent')
class InTheGame(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from game_fixture import _open
        cls.nup, cls.dic, cls.members = _open()

    @classmethod
    def tearDownClass(cls):
        cls.nup.stream.close()

    def raw(self, path):
        from oot_rando.formats.inspect_resources import decompress
        data = self.nup.read(self.members[path])
        return decompress(data, self.dic) if path.endswith('.zs') else data

    def test_every_goal_reads_saved_game_data(self):
        from oot_rando.patching import story_fixes as s
        from oot_rando.patching.soul_adapter import GAMEDATA
        source = self.raw(GAMEDATA)
        for mode, (_, _, top) in rando_options.GOAL_COUNTS.items():
            for count in (1, top):
                raw, report = s.scene_expressions(source, (mode, count))
                self.assertTrue(s.scene_expressions_applied(raw, (mode, count)), (mode, count))

    def test_ganon_key_expressions_and_watcher(self):
        import ainb
        from oot_rando.patching import ganon_key
        from oot_rando.patching.soul_adapter import GAMEDATA
        raw = ganon_key.add_expressions(self.raw(GAMEDATA), 'tokens', 50)
        self.assertTrue(ganon_key.expressions_applied(raw, 'tokens', 50))
        self.assertFalse(ganon_key.expressions_applied(raw, 'tokens', 49))
        main = ganon_key.patch_main_update(self.raw(ganon_key.MAIN_UPDATE), self.raw(ganon_key.QUERY_MODULE))
        nodes = ainb.AINB.from_binary(main).as_dict()['Nodes']
        self.assertEqual([n['Name'] or n['Node Type'] for n in nodes[-7:]], ganon_key.WATCH_NODES)

    def test_ganon_key_entry(self):
        from oot_rando.patching import ap_mailbox, ganon_key
        raw = ap_mailbox.add_entries(self.raw(ap_mailbox.FLOW_PATH), [ganon_key.record()])
        self.assertIn(ganon_key.EVENT.encode(), raw)

    def test_sign_and_its_message(self):
        from oot_rando.formats import byml_codec, msbt
        from oot_rando.formats.inspect_resources import sarc
        from oot_rando.patching import bridge_sign
        map_raw, report = bridge_sign.add_sign(self.raw(bridge_sign.MAP), self.raw(bridge_sign.TEMPLATE_MAP))
        before = byml_codec.load(self.raw(bridge_sign.MAP))['root']['Actors']
        after = byml_codec.load(map_raw)['root']['Actors']
        self.assertEqual(len(after), len(before) + 1)
        self.assertEqual((after[-1]['Gyaml'], after[-1]['Name']), (bridge_sign.SIGN, bridge_sign.NAME))
        archives = sorted(m for m in self.members if m.startswith('Mals/') and '.Product.110.' in m)
        self.assertTrue(archives)
        for archive in archives:
            added = bridge_sign.add_message(self.raw(archive), 'Rainbow Bridge\nTest')
            message = msbt.load(dict(sarc(added))[bridge_sign.MESSAGE_FILE])
            self.assertEqual(message.get(bridge_sign.NAME), b'Rainbow Bridge\nTest\0')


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
        options = dict(rando_options.defaults(), **overrides)
        result = full_randomizer.plan(self.data, options, self.groups, self.enemies, seed, True, extra=self.extra)
        items = {p['id']: p['item'] for p in result['placements']}
        replay = full_randomizer.replay(self.data, options, self.groups, self.enemies, items, True, extra=self.extra,
                                        seed_key=seed)
        self.assertTrue(replay['beatable'])
        return result

    def test_all_native_tokens_open_both_goals_with_and_without_tokensanity(self):
        from oot_rando.archipelago.bridge import full_options
        from oot_rando.randomizer.full_randomizer import prepare

        for tokensanity, pool_count in (('off', 0), ('all', 98)):
            with self.subTest(tokensanity=tokensanity):
                options, open_forest = full_options(dict(bridge='tokens', shuffle_ganon_bosskey='tokens',
                                                         tokensanity=tokensanity))
                run = prepare(self.data, options, self.groups, self.enemies, 'ap-token-goals',
                              open_forest, extra=self.extra)
                pool = Counter(run.pool)
                self.assertEqual(pool['Gold Skulltula Token'], pool_count)
                state, collected, _ = run.sweep({}, pool)
                self.assertEqual(state.counts['Gold Skulltula Token'], 98)
                self.assertNotIn('DMC GS Crate', collected)
                self.assertNotIn('DMC GS Bean Patch', collected)
                self.assertTrue(state.has('Triforce'))

    def test_key_given_on_its_goal_leaves_the_pool(self):
        result = self.plan('goal-1', bridge='tokens', bridge_tokens=20, tokensanity='all',
                           shuffle_ganon_bosskey='medallions', ganon_bosskey_medallions=3)
        self.assertFalse([p for p in result['placements'] if p['item'] == 'Boss Key (Ganons Castle)'])
        self.assertEqual(rando_options.drawn_bridge(result['options']), ('tokens', 20))

    def test_vanilla_2nd_big_poe_reward_is_not_shuffled(self):
        gid = 'npc#Market 10 Big Poes'
        kept = self.plan('poe-vanilla', shuffle_npc_gifts=True, big_poe_count='vanilla')
        self.assertNotIn(gid, {p['id'] for p in kept['placements']})
        shuffled = self.plan('poe-ten', shuffle_npc_gifts=True, big_poe_count=10)
        self.assertIn(gid, {p['id'] for p in shuffled['placements']})

    def test_key_placed_by_its_zone(self):
        from oot_rando.randomizer.full_randomizer import _dungeon_name
        for mode in ('dungeon', 'overworld', 'any_dungeon', 'keysanity'):
            with self.subTest(mode=mode):
                result = self.plan('zone-' + mode, shuffle_ganon_bosskey=mode)
                keys = [p for p in result['placements'] if p['item'] == 'Boss Key (Ganons Castle)']
                self.assertEqual(len(keys), 1)
                self.assertIn('Item_BossKey_Ganon', keys[0]['after'])
                dungeon = _dungeon_name(keys[0]['folder'])
                if mode == 'dungeon':
                    self.assertEqual(dungeon, 'Ganons Castle')
                if mode == 'overworld':
                    self.assertIsNone(dungeon)
                if mode == 'any_dungeon':
                    self.assertIsNotNone(dungeon)


if __name__ == '__main__':
    unittest.main()
