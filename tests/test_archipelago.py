"""Archipelago bridge: options, IDs, patches; with OOT_NUP, the catalog, the
apworld contents and applying Archipelago placements."""
import _src_path  # noqa: F401  (src on sys.path)
import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from collections import Counter
from pathlib import Path

from oot_rando.archipelago import bridge
from oot_rando.randomizer.randomizer_core import settings_from_patch
from oot_rando.logic import rando_options

NUP = os.environ.get('OOT_NUP')


def sample_patch(**changes):
    patch = {'format': bridge.PATCH_FORMAT, 'version': bridge.PATCH_VERSION, 'game_build': 'b', 'world': 'w',
             'scan': 's', 'seed_key': 'k', 'options': rando_options.defaults(), 'open_forest': True,
             'placements': {'A#1': {'item': 'Bow', 'own': True, 'sphere': 2},
                            'A#2': {'item': 'Sword', 'own': False, 'player': 'Ami', 'sphere': 1}},
             'remote': [], 'seed_name': '123', 'slot_name': 'Moi'}
    patch.update(changes)
    return patch


class Units(unittest.TestCase):
    def test_option_specs(self):
        specs = {spec['name']: spec for spec in bridge.ap_option_specs()}
        self.assertEqual(next(iter(specs)), 'open_forest')
        self.assertNotIn('accessibility', specs)
        self.assertNotIn('logic_rules', specs)          # a single supported value: not exposed
        for spec in specs.values():
            self.assertGreaterEqual(len(spec['values']), 2)
            if spec['kind'] == 'list':
                self.assertLessEqual(set(spec['default']), set(spec['values']))
            else:
                self.assertIn(spec['default'], spec['values'])
        self.assertIn('random', specs['shopsanity']['values'])

    def test_random_value_is_renamed(self):
        self.assertEqual(bridge.ap_value_name('random'), 'randomized')
        self.assertEqual(bridge.ap_value_name('4'), '4')

    def test_full_options_roundtrip(self):
        values = {'open_forest': False, 'shopsanity': '2', 'tokensanity': 'all'}
        options, open_forest = bridge.full_options(values)
        self.assertFalse(open_forest)
        self.assertEqual((options['shopsanity'], options['tokensanity'], options['accessibility']),
                         ('2', 'all', 'minimal'))
        with self.assertRaises(ValueError):
            bridge.full_options({'shuffle_smallkeys': 'keysanity'})   # needs key rings

    def test_player_yaml_quotes_choices(self):
        values = dict(rando_options.defaults(), shopsanity='random', key_rings='off')
        text = bridge.player_yaml(values, True, 'Moi !')
        self.assertIn('name: Moi\n', text)
        self.assertIn(f'game: {bridge.GAME}\n', text)
        self.assertIn("  shopsanity: 'randomized'\n", text)
        self.assertIn("  key_rings: 'off'\n", text)
        self.assertIn('  open_forest: true\n', text)

    def test_stable_ids(self):
        first = bridge.stable_id('location', 'KF Midos Top Left Chest')
        self.assertEqual(first, bridge.stable_id('location', 'KF Midos Top Left Chest'))
        self.assertNotEqual(first, bridge.stable_id('item', 'KF Midos Top Left Chest'))
        self.assertTrue(0 < first < 2 ** 53)

    def test_patch_helpers(self):
        patch = bridge.check_patch(sample_patch())
        self.assertEqual(bridge.assigned_items(patch), {'A#1': 'Bow', 'A#2': 'Archipelago: Sword (Ami)'})
        self.assertEqual(bridge.foreign_items(patch), {'Archipelago: Sword (Ami)': ('Sword', 'Ami')})
        self.assertEqual(bridge.foreign_labels(patch), {'A#2': 'Sword (Ami)'})
        self.assertEqual(bridge.patch_spheres(patch), {'A#1': 2, 'A#2': 1})
        old = sample_patch(placements={'A#1': {'item': 'Bow', 'own': True}})
        self.assertIsNone(bridge.patch_spheres(old))

    def test_patch_refused(self):
        for broken in (sample_patch(format='other'), sample_patch(version=99),
                       sample_patch(placements={'A#1': {'item': 'Bow'}})):
            with self.assertRaises(ValueError):
                bridge.check_patch(broken)
        broken = sample_patch()
        del broken['seed_key']
        with self.assertRaises(ValueError):
            bridge.check_patch(broken)

    def test_load_patch_container_and_legacy_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            container = Path(tmp) / ('slot' + bridge.PATCH_SUFFIX)
            with zipfile.ZipFile(container, 'w') as archive:
                archive.writestr('archipelago.json', json.dumps({'game': bridge.GAME, 'player': 1}))
                archive.writestr(bridge.PATCH_MEMBER, json.dumps(sample_patch()))
            self.assertEqual(bridge.load_patch(container)['slot_name'], 'Moi')
            legacy = Path(tmp) / ('legacy' + bridge.PATCH_SUFFIX)
            legacy.write_text(json.dumps(sample_patch()), encoding='utf-8')
            self.assertEqual(bridge.load_patch(legacy)['slot_name'], 'Moi')
            empty = Path(tmp) / ('empty' + bridge.PATCH_SUFFIX)
            with zipfile.ZipFile(empty, 'w') as archive:
                archive.writestr('archipelago.json', '{}')
            with self.assertRaises(ValueError):
                bridge.load_patch(empty)

    def test_patch_shape_is_checked_in_full(self):
        good = {'item': 'Sword', 'location': 'Somewhere', 'player': 'Ami'}
        bridge.check_patch(sample_patch(remote=[good], precollected=['Bow'], location_ids={'A#1': 5}, player=2))
        hostile = (
            sample_patch(open_forest='yes'), sample_patch(options=[]), sample_patch(player='2'),
            sample_patch(game='Other Game'), sample_patch(seed_key=7),
            sample_patch(placements={'A#1': {'item': 'Bow\x0e\x00', 'own': True}}),     # control codes
            sample_patch(placements={'A#1': {'item': 'B' * 5000, 'own': True}}),         # oversized name
            sample_patch(placements={'A#1': {'item': 'Bow', 'own': True, 'sphere': '2'}}),
            sample_patch(placements={'A#1': {'item': 'Bow', 'own': False, 'player': ['x']}}),
            sample_patch(remote={'item': 'Sword'}), sample_patch(remote=[dict(good, location=None)]),
            sample_patch(remote=[dict(good, player='Ami\nRoot')]),
            sample_patch(precollected='Bow'), sample_patch(precollected=[1]),
            sample_patch(location_ids={'A#1': '5'}), sample_patch(location_ids={'A#1': -1}),
            sample_patch(slot_name='x' * 1000))
        for patch in hostile:
            with self.subTest(patch={k: v for k, v in patch.items() if k != 'options'}), self.assertRaises(ValueError):
                bridge.check_patch(patch)

    def test_settings_must_match_patch(self):
        from oot_rando.randomizer.randomizer_core import Settings
        settings = settings_from_patch(sample_patch())
        self.assertIsNotNone(settings.archipelago)
        self.assertIn('archipelago', settings.to_dict())
        self.assertNotIn('archipelago', Settings('x').to_dict())   # earlier seeds keep their identity
        with self.assertRaises(ValueError):
            Settings.from_dict(dict(settings.to_dict(), open_forest=False))
        with self.assertRaises(ValueError):
            Settings.from_dict(dict(settings.to_dict(), full=dict(settings.full, tokensanity='all')))

    def test_starting_actors(self):
        from oot_rando.randomizer.full_randomizer import FillError, starting_actors
        from oot_rando.patching.event_patch import starting_item_events
        self.assertEqual(starting_actors(['Progressive Hookshot', 'Hover Boots']), ['Item_Hookshot', 'Item_HoverBoot'])
        self.assertEqual(starting_actors(['Progressive Hookshot'] * 2), ['Item_Hookshot', 'Item_Longshot'])
        with self.assertRaises(FillError):
            starting_actors(['Progressive Hookshot'] * 3)
        with self.assertRaises(FillError):
            starting_actors(['Small Key (Forest Temple)'])
        self.assertEqual(starting_item_events(['Item_Bottle', 'Obj_Heart_Piece', 'Item_Bottle']),
                         ['RandoStartItem_Item_Bottle', 'RandoStartItem_Obj_Heart_Piece', 'RandoStartItem_Item_Bottle_2'])

    def test_adult_start_master_sword_only_when_not_shuffled(self):
        from oot_rando.randomizer.randomizer_core import STARTING_ITEMS, starting_pouch_items
        adult = {'starting_age': 'adult'}
        self.assertEqual(starting_pouch_items({'options': adult}),
                         list(STARTING_ITEMS) + ['Weapon_Sword_Master'])
        self.assertEqual(starting_pouch_items({'options': dict(adult, shuffle_master_sword=True)}),
                         list(STARTING_ITEMS))

    def test_starting_pouch_items(self):
        from oot_rando.randomizer.randomizer_core import STARTING_ITEMS, starting_pouch_items
        self.assertEqual(starting_pouch_items(None), list(STARTING_ITEMS))
        full = {'archipelago': {'starting': [{'item': 'Hover Boots', 'actor': 'Item_HoverBoot'}]}}
        self.assertEqual(starting_pouch_items(full), list(STARTING_ITEMS) + ['Item_HoverBoot'])

    def test_template_is_not_a_module(self):
        from oot_rando.archipelago import apworld_build
        from oot_rando.paths import resource
        self.assertTrue(resource(apworld_build.TEMPLATE).is_file())
        self.assertFalse(apworld_build.TEMPLATE.endswith('.py'))   # selftest imports every module
        for name, source in apworld_build.vendored_files():
            self.assertTrue(source.is_file(), name)


@unittest.skipUnless(NUP, 'OOT_NUP not set')
class WithGame(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from oot_rando.archipelago.apworld_build import scan_game
        from oot_rando.logic.world import World
        cls.build, cls.groups, cls.enemies, cls.extra, cls.npcs = scan_game(NUP)
        cls.catalog = bridge.build_catalog(World(), cls.groups, cls.enemies, cls.extra, cls.build, npcs=cls.npcs)
        cls.values = {'open_forest': True, 'tokensanity': 'all', 'shuffle_enemy_spawns': 'regional',
                      'shuffle_npc_gifts': True}

    def player(self, key='archipelago|test|1'):
        return bridge.PlayerWorld(self.catalog, self.values, key)

    def test_catalog_covers_player_worlds(self):
        world = self.player()
        self.assertTrue(set(world.names) <= set(self.catalog['locations']))
        self.assertTrue(set(world.pool) <= set(self.catalog['items']))
        self.assertEqual(len(world.pool), len(world.names))   # one item per location
        self.assertEqual(len(set(bridge.location_ids(self.catalog).values())), len(self.catalog['locations']))
        self.assertEqual(self.catalog['scan'], bridge.scan_fingerprint(self.groups, self.enemies, self.extra))

    def test_catalog_covers_cows_languages_and_big_poe_rewards(self):
        for opts in ({'shuffle_cows': True}, {'shuffle_languages': 'four'}, {'shuffle_languages': 'all'},
                     {'shuffle_npc_gifts': True, 'big_poe_count': 6},
                     {'shuffle_npc_gifts': True, 'big_poe_count': 'random'}):
            with self.subTest(opts=opts):
                world = bridge.PlayerWorld(self.catalog, opts, 'archipelago|test|1')
                if opts.get('shuffle_cows'):
                    self.assertEqual(sum(g.startswith('cow#') for g in world.names), 8)
                if (mode := opts.get('shuffle_languages')):
                    self.assertEqual(sum(i.startswith('Soul (Lang:') for i in world.pool), 4 if mode == 'four' else 5)
                if opts.get('big_poe_count'):
                    self.assertIn('Remake: Obj_Rupee_Gold', world.pool)

    def test_npc_soul_catalog_matches_native_world_and_rejects_stale_catalog(self):
        from oot_rando.logic.world import World
        from oot_rando.randomizer.full_randomizer import prepare
        key = 'archipelago|test|1'
        old_catalog = {k: v for k, v in self.catalog.items() if k not in ('npcs', 'npc_scan')}
        self.assertTrue(self.npcs)
        self.assertNotEqual(self.catalog['scan'], self.catalog['npc_scan'])
        self.assertEqual(self.catalog['npc_scan'], bridge.scan_fingerprint(self.groups, self.enemies, self.extra,
                                                                         self.npcs))
        for mode in ('regional', 'named', 'all'):
            with self.subTest(mode=mode):
                opts = {'shuffle_npc_souls': mode, 'chest_matching': 'scene'}
                world = bridge.PlayerWorld(self.catalog, opts, key)
                native = prepare(World(), world.options, copy.deepcopy(self.groups), copy.deepcopy(self.enemies),
                                 key, True, extra=copy.deepcopy(self.extra), npcs=self.npcs)
                self.assertEqual(world.c.souls, native.souls)
                self.assertTrue(native.souls['location_requirements'])
                npc_items = {i for i in native.souls['items'] if i.startswith('Soul (NPC:')}
                self.assertTrue(npc_items)
                self.assertLessEqual(npc_items, set(world.pool))
                self.assertLessEqual(npc_items, world.progression)
                placements = {gid: {'item': 'Rupee (1)', 'own': True, 'sphere': None} for gid in world.c.shuffled}
                patch = world.patch(placements, [], '1', 'Moi', 1, self.build)
                self.assertEqual(patch['scan'], self.catalog['npc_scan'])
                with self.assertRaisesRegex(ValueError, 'lacks the native NPC catalog'):
                    bridge.PlayerWorld(old_catalog, opts, key)
        legacy = bridge.PlayerWorld(old_catalog, {}, key)
        self.assertEqual(legacy.scan, self.catalog['scan'])

    def test_catalog_covers_song_shuffle(self):
        # The beta's song shuffle adds the song locations; an apworld without them refused to generate.
        for songs in ('shuffled', 'dungeon'):
            world = bridge.PlayerWorld(self.catalog, dict(self.values, shuffle_song_items=songs), 'archipelago|test|3')
            self.assertTrue(any(g.startswith('song#') for g in world.names), songs)
            self.assertTrue(set(world.names) <= set(self.catalog['locations']), songs)

    def test_both_stone_values_keep_the_world_fingerprint(self):
        # The option varies the rules in Python: a patch made before it (or with either value) loads.
        from oot_rando.logic.world import World
        for value in rando_options.BY_NAME['spiritual_stones'].allowed():
            with self.subTest(spiritual_stones=value):
                world = bridge.PlayerWorld(self.catalog, dict(self.values, spiritual_stones=value), 'archipelago|test|4')
                placements = {gid: {'item': 'Rupee (1)', 'own': True, 'sphere': None} for gid in world.c.shuffled}
                patch = json.loads(json.dumps(world.patch(placements, [], '1', 'Moi', 1, self.build)))
                self.assertEqual(patch['world'], World().fingerprint())
                self.assertEqual(settings_from_patch(patch).full['spiritual_stones'], value)
                if value == 'all':
                    del patch['options']['spiritual_stones']
                    self.assertEqual(settings_from_patch(patch).full['spiritual_stones'], 'all')

    def test_rules_and_victory(self):
        world = self.player()
        nothing, beaten = world.reach(Counter())
        self.assertFalse(beaten)
        everything, beaten = world.reach(Counter(i for i in world.pool if i in world.progression))
        self.assertTrue(beaten)
        self.assertLess(len(nothing), len(everything))
        logic = [g for g, inside in world.in_logic.items() if inside]
        self.assertTrue(any(world.reachable(g, Counter()) for g in logic))
        self.assertIs(world.reach(Counter()), world.reach(Counter()))   # cached

    def test_external_tracker_rules_cover_default_excluded_chests(self):
        world = bridge.PlayerWorld(self.catalog, {'open_forest': True}, 'issue-83')
        full = Counter(world.pool)
        dream = [gid for gid in world.names if gid.startswith('DreamWorld#')]
        self.assertEqual(len(dream), 10)
        for gid in dream:
            entry = world.c.shuffled[gid]
            self.assertTrue(all('/BossRushIntervalRoom_' in v['resource']
                                and v['dynamic']['IsEnableRepeatOpen'] for v in entry['variants']))
        for gid, inside in world.in_logic.items():
            with self.subTest(gid=gid):
                if not inside:
                    self.assertIn(gid, world.tracker_members)
                    if world.c.shuffled[gid]['folder'] in ('ShadowTemple', 'SpiritTemple', 'DreamWorld'):
                        self.assertFalse(world.reachable(gid, Counter()))
                # Full accessibility can still reach every default check.
                self.assertTrue(world.reachable(gid, full))
        for counts in (Counter(), full):
            state, native, _ = world.c.sweep({}, counts)
            self.assertEqual(world.reach(counts)[1], state.has('Triforce'))
            for gid, inside in world.in_logic.items():
                if inside:
                    self.assertEqual(world.reachable(gid, counts), world.vnames[gid] in native)

    def test_local_only_items(self):
        world = self.player()
        from oot_rando.game.remake_world import PROGRESSIVE
        # Dungeon-bound items stay here; progressive copies can go to any world: each one,
        # found here (a token) or received (the mailbox), gives the next level.
        self.assertEqual(world.local_only, world.restricted)
        self.assertTrue(set(PROGRESSIVE) & set(world.pool))
        self.assertFalse(set(PROGRESSIVE) & world.local_only)

    def test_assigned_plan_with_foreign_items(self):
        """Placements of the built-in fill, a few given to another player, rebuilt as a plan."""
        from oot_rando.logic.world import World
        from oot_rando.randomizer import full_randomizer
        key = 'archipelago|test|2'
        world = bridge.PlayerWorld(self.catalog, {'open_forest': True}, key)   # defaults: the built-in fill is quick
        reference = full_randomizer.plan(World(), world.options, copy.deepcopy(self.groups),
                                         copy.deepcopy(self.enemies), key, True, extra=copy.deepcopy(self.extra))
        placed = {p['id']: p['item'] for p in reference['placements']}
        self.assertEqual(set(placed), set(world.names))
        foreign = [g for g, item in sorted(placed.items())
                   if world.classification(item) == 'filler' and world.can_hold(g)
                   and item not in world.local_only][:3]
        placements = {g: {'item': 'Sword' if g in foreign else item, 'own': g not in foreign,
                          'player': 'Ami' if g in foreign else 'Moi', 'sphere': None}
                      for g, item in placed.items()}
        remote = [{'item': placed[g], 'location': f'Somewhere {i}', 'player': 'Ami'} for i, g in enumerate(foreign)]
        patch = world.patch(placements, remote, '1', 'Moi', 1, self.build)
        bridge.check_patch(json.loads(json.dumps(patch)))
        result = full_randomizer.plan_assigned(World(), world.options, copy.deepcopy(self.groups),
                                               copy.deepcopy(self.enemies), key, bridge.assigned_items(patch),
                                               True, extra=copy.deepcopy(self.extra),
                                               labels=bridge.foreign_labels(patch))
        by_id = {p['id']: p for p in result['placements']}
        from oot_rando.patching.ap_item import ap_actor
        for gid in foreign:
            self.assertEqual(by_id[gid]['item'], 'Archipelago: Sword (Ami)')
            self.assertEqual(by_id[gid]['after'], ap_actor('Archipelago: Sword (Ami)'))
        labels = {row['id']: row['item'] for row in result['spoiler']}
        self.assertEqual(labels[foreign[0]], 'Sword (Ami)')
        with self.assertRaises(full_randomizer.FillError):
            full_randomizer.plan_assigned(World(), world.options, copy.deepcopy(self.groups),
                                          copy.deepcopy(self.enemies), key, dict(list(placed.items())[1:]),
                                          True, extra=copy.deepcopy(self.extra))

    def test_starting_error(self):
        world = self.player()
        self.assertIsNone(world.starting_error({'Hover Boots': 1}, {'Progressive Hookshot': 1}))
        self.assertIn('start_inventory_from_pool', world.starting_error({'Progressive Hookshot': 1}, {}))
        self.assertIn('dungeon', world.starting_error({}, {'Boss Key (Forest Temple)': 1}))
        self.assertIn('more starting copies', world.starting_error({}, {'Progressive Hookshot': 9}))

    def test_assigned_plan_with_starting_items(self):
        """A progressive copy moved to the starting items takes the lowest level."""
        from oot_rando.logic.world import World
        from oot_rando.randomizer import full_randomizer
        key = 'archipelago|test|3'
        world = bridge.PlayerWorld(self.catalog, {'open_forest': True}, key)
        reference = full_randomizer.plan(World(), world.options, copy.deepcopy(self.groups),
                                         copy.deepcopy(self.enemies), key, True, extra=copy.deepcopy(self.extra))
        placed = {p['id']: p['item'] for p in reference['placements']}
        hookshots = sorted(g for g, item in placed.items() if item == 'Progressive Hookshot')
        self.assertEqual(len(hookshots), 2)
        placed[hookshots[0]] = 'Rupees (5)'
        result = full_randomizer.plan_assigned(World(), world.options, copy.deepcopy(self.groups),
                                               copy.deepcopy(self.enemies), key, placed, True,
                                               extra=copy.deepcopy(self.extra),
                                               starting=['Progressive Hookshot', 'Hover Boots'])
        self.assertEqual(result['starting'], [{'item': 'Progressive Hookshot', 'actor': 'Item_Hookshot'},
                                              {'item': 'Hover Boots', 'actor': 'Item_HoverBoot'}])
        # The copy left in the world is a token: the level above the starting hookshot.
        from oot_rando.game.item_forms import canonical_of, is_derived
        after = {p['id']: p['after'] for p in result['placements']}[hookshots[1]]
        self.assertEqual(canonical_of(after) if is_derived(after) else after, 'Item_Prog_Hookshot_1')
        with self.assertRaises(full_randomizer.FillError):   # more copies than levels
            full_randomizer.plan_assigned(World(), world.options, copy.deepcopy(self.groups),
                                          copy.deepcopy(self.enemies), key, placed, True,
                                          extra=copy.deepcopy(self.extra),
                                          starting=['Progressive Hookshot'] * 3)

    def test_reload_test_variants(self):
        """Both board variants: one more event, same size once compressed."""
        from oot_rando.archipelago import reload_test
        from oot_rando.formats.inspect_nup import Nup
        from oot_rando.formats.inspect_resources import decompress, dictionaries
        from oot_rando.game.world_maps import effective_members
        nup = Nup(NUP)
        try:
            dicts, members = dictionaries(nup), effective_members(nup)
            source = nup.read(members[reload_test.FLOW])
            vanilla = decompress(source, dicts)
            sizes = {len(reload_test._compress(reload_test.variant_flow(vanilla, v), source, dicts, reload_test.LEVEL))
                     for v in reload_test.VARIANTS}
        finally:
            nup.stream.close()
        self.assertEqual(len(sizes), 1)

    def test_apworld_runs_without_the_application(self):
        """The vendored part imports and prepares a world with nothing but the standard library."""
        from oot_rando.archipelago.apworld_build import write_apworld
        with tempfile.TemporaryDirectory() as folder:
            path = write_apworld(self.catalog, Path(folder) / 'oot_remake.apworld')
            with zipfile.ZipFile(path) as archive:
                names = set(archive.namelist())
                manifest = json.loads(archive.read('oot_remake/archipelago.json'))
            self.assertIn('oot_remake/__init__.py', names)
            self.assertIn('oot_remake/vendor/oot_rando/logic/world/items.json', names)
            self.assertIn('oot_remake/docs/setup_en.md', names)
            self.assertIn('oot_remake/docs/en_OoT Remake.md', names)
            self.assertFalse(any(name.startswith('oot_remake/docs/archipelago/') for name in names))
            self.assertNotIn('oot_remake/vendor/oot_rando/formats/inspect_resources.py', names)
            self.assertEqual(manifest['game'], bridge.GAME)
            script = (
                'import json, sys, zipfile\n'
                f'path = {str(path)!r}\n'
                "sys.path.insert(0, path + '/oot_remake/vendor')\n"
                'from oot_rando.archipelago import bridge\n'
                "catalog = json.loads(zipfile.ZipFile(path).read('oot_remake/catalog.json'))\n"
                f"world = bridge.PlayerWorld(catalog, {self.values!r}, 'k')\n"
                "assert world.reach({})[0] is not None\n"
                f"values = dict({self.values!r}, skip_child_zelda=True, shuffle_enemy_spawns='off')\n"
                "skipped = bridge.PlayerWorld(catalog, values, 'castle-skip')\n"
                "assert 'Zeldas Letter' in skipped.pool and 'Zeldas Lullaby' in skipped.pool\n"
                "assert skipped.reach({})[0] is not None\n"
                "assert 'zstandard' not in sys.modules and 'evfl' not in sys.modules\n"
                "print(len(world.names))\n")
            done = subprocess.run([sys.executable, '-I', '-c', script], capture_output=True, text=True,
                                  timeout=300, cwd=folder)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertEqual(int(done.stdout.strip()), len(self.player('k').names))


    def test_apworld_module_loads_in_archipelago_and_refuses_another_copy(self):
        """Its __init__ imported as Archipelago does, with stand-ins for Archipelago's modules."""
        from oot_rando.archipelago.apworld_build import write_apworld
        stubs = {
            'BaseClasses.py': (
                'class Item:\n    def __init__(self, *a): pass\n'
                'class Location:\n    def __init__(self, *a): pass\n'
                'class Region:\n    def __init__(self, *a): pass\n'
                'class ItemClassification:\n    progression = useful = filler = 0\n'
                'class LocationProgressType:\n    EXCLUDED = 0\n'
                'class Tutorial:\n    def __init__(self, *a, **k): pass\n'),
            'Options.py': (
                'class Toggle: pass\nclass DefaultOnToggle(Toggle): pass\nclass Choice: pass\n'
                'class OptionError(Exception): pass\nclass StartInventoryPool: pass\n'
                'class PerGameCommonOptions: pass\nclass OptionSet: pass\n'),
            'worlds/__init__.py': '',
            'worlds/AutoWorld.py': 'class World: pass\nclass WebWorld: pass\n',
            # Archipelago's container classes, reduced to what the world uses.
            'worlds/Files.py': (
                'import abc, json, zipfile\n'
                'class AutoPatchRegister(abc.ABCMeta):\n'
                '    file_endings = {}\n'
                '    def __new__(mcs, name, bases, dct):\n'
                '        cls = super().__new__(mcs, name, bases, dct)\n'
                "        if 'game' in dct:\n"
                "            assert callable(getattr(cls, 'patch', None))\n"
                "            AutoPatchRegister.file_endings[dct['patch_file_ending']] = cls\n"
                '        return cls\n'
                'class APPlayerContainer:\n'
                '    def __init__(self, path=None, player=None, player_name="", server=""):\n'
                '        self.path, self.player, self.player_name, self.server = path, player, player_name, server\n'
                '    def write(self):\n'
                "        with zipfile.ZipFile(self.path, 'w') as zf:\n"
                '            self.write_contents(zf)\n'
                '    def write_contents(self, zf):\n'
                "        zf.writestr('archipelago.json', json.dumps({'game': self.game, 'player': self.player}))\n"),
        }
        with tempfile.TemporaryDirectory() as folder:
            path = write_apworld(self.catalog, Path(folder) / 'oot_remake.apworld')
            for name, text in stubs.items():
                target = Path(folder) / 'ap' / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(text)
            other = Path(folder) / 'other' / 'oot_rando'
            other.mkdir(parents=True)
            (other / '__init__.py').write_text('')
            vendor = str(path).replace('\\', '/') + '/oot_remake/vendor/'
            script = (
                'import sys\n'
                f"sys.path[:0] = [{str(Path(folder) / 'ap')!r}, {str(path)!r}] + sys.argv[1:]\n"
                'import oot_remake, oot_rando\n'
                f"assert oot_rando.__file__.replace(chr(92), '/').startswith({vendor!r}), oot_rando.__file__\n"
                'from worlds.Files import AutoPatchRegister\n'
                'from oot_rando.archipelago import bridge\n'
                'assert AutoPatchRegister.file_endings[bridge.PATCH_SUFFIX] is oot_remake.RemakePatch\n'
                "target = 'slot' + bridge.PATCH_SUFFIX\n"
                "oot_remake.RemakePatch(target, 1, 'Moi', data={'x': 1}).write()\n"
                'import zipfile, json\n'
                "assert json.loads(zipfile.ZipFile(target).read(bridge.PATCH_MEMBER)) == {'x': 1}\n"
                'from types import SimpleNamespace\n'
                'world = oot_remake.OoTRemakeWorld()\n'
                'world.player = 1\n'
                'rupee = oot_remake.CASTLE_JUNK\n'
                "world.remake = SimpleNamespace(pool=[rupee, 'Bow', rupee], "
                "names={'pocket': 'Rauru', 'letter': 'Zelda'}, "
                "c=SimpleNamespace(castle_junk=['pocket', 'letter']))\n"
                'world.create_item = lambda name: name\n'
                'locked = []\n'
                'world.multiworld = SimpleNamespace(itempool=[], get_location=lambda name, player: '
                'SimpleNamespace(place_locked_item=lambda item: locked.append((name, player, item))))\n'
                'world.create_items()\n'
                "assert locked == [('Rauru', 1, rupee), ('Zelda', 1, rupee)]\n"
                "assert world.multiworld.itempool == ['Bow']\n"
                "assert world.remake.pool == [rupee, 'Bow', rupee]\n"
                'print(len(oot_remake.OoTRemakeWorld.location_name_to_id))\n')
            done = subprocess.run([sys.executable, '-I', '-c', script], capture_output=True, text=True,
                                  timeout=300, cwd=folder)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertGreater(int(done.stdout.strip()), 0)
            # Another oot_rando earlier on the path: the world refuses to load.
            done = subprocess.run([sys.executable, '-I', '-c', script, str(Path(folder) / 'other')],
                                  capture_output=True, text=True, timeout=300, cwd=folder)
            self.assertNotEqual(done.returncode, 0)
            self.assertIn('another copy of oot_rando', done.stderr)

class ReloadTestIntegrity(unittest.TestCase):
    def test_backup_stands_only_for_the_table_the_test_installed(self):
        import hashlib
        import tempfile
        from pathlib import Path
        from oot_rando.archipelago.reload_test import RESTBL, STATE, seed_original
        with tempfile.TemporaryDirectory() as folder:
            seed = Path(folder)
            installed = b'table written by the test'
            (seed / (STATE + '.restbl')).write_bytes(b'seed table')
            (seed / STATE).write_text(json.dumps({'restbl_sha256': hashlib.sha256(installed).hexdigest()}))
            self.assertEqual(seed_original(seed, RESTBL, installed), b'seed table')
            self.assertEqual(seed_original(seed, RESTBL, b'anything else'), b'anything else')
            self.assertEqual(seed_original(seed, 'other/file', installed), installed)
            (seed / STATE).write_text(json.dumps({'variant': 'a'}))      # older state: no hash
            self.assertEqual(seed_original(seed, RESTBL, installed), installed)


if __name__ == '__main__':
    unittest.main()
