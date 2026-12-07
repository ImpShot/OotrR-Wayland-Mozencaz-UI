"""Fake item traps (``fake_item_traps``). NUP-dependent tests need OOT_NUP."""
import _src_path  # noqa: F401  (src on sys.path)
import os
import unittest
from collections import Counter

from oot_rando.catalog import traps as t
from oot_rando.logic import rando_options

NUP = os.environ.get('OOT_NUP')


class Units(unittest.TestCase):
    def test_names_round_trip_and_fit_the_game(self):
        from oot_rando.game.remake_world import actor_item, item_actor
        from oot_rando.patching.soul_adapter import MAX_ACTOR_NAME
        traps = [t.trap_item(item) for item in t.ALL_TRAPPED] + [t.trap_item(item, 2) for item in t.TRAPPED]
        actors = [t.trap_actor(trap) for trap in traps]
        self.assertEqual(len(set(actors)), len(actors))
        self.assertEqual([a for a in actors + [t.SENSOR_ACTOR] if len(a) > MAX_ACTOR_NAME], [])
        self.assertEqual(t.trap_actor('Trap: Bow #2'), 'Item_Trap_Bow2')
        for trap in traps:
            item = t.trapped_item(trap)
            self.assertIn(item, t.ALL_TRAPPED)
            self.assertEqual(item_actor(trap, 'KokiriForest'), t.trap_actor(trap))
            self.assertEqual(actor_item(t.trap_actor(trap), 'KokiriForest'), trap)
        self.assertFalse(t.is_trap_actor('Item_Trap_Unknown'))
        self.assertFalse(t.is_trap_actor('Item_Trap_ForestMedallion2'))     # extras: one copy
        for wrong in ('Trap: Rupees (5)', 'Trap: Bow #3', 'Trap: Forest Medallion #2', 'Bow'):
            with self.assertRaises(ValueError):
                t.trapped_item(wrong)
        with self.assertRaises(ValueError):
            t.trap_item('Rupees (5)')

    def test_traps_go_into_chests_and_pickups_only(self):
        from oot_rando.game.item_forms import can_take
        actor = t.trap_actor(t.trap_item('Progressive Hookshot'))
        self.assertTrue(can_take(actor, 'chest'))
        self.assertTrue(can_take(actor, 'world'))
        for form in ('shop', 'event'):
            self.assertFalse(can_take(actor, form), form)

    def test_placed_traps_include_pickups(self):
        from oot_rando.game.item_forms import WORLD_PREFIX
        from oot_rando.patching.fake_traps import placed_traps
        placements = [
            {'after': 'Item_Trap_Bow'},
            {'after': WORLD_PREFIX + 'Item_Trap_Hookshot2'},
            {'after': 'Obj_RandoOnce_0123456789abcdef', 'reward_actor': WORLD_PREFIX + 'Item_Trap_Scale'},
            {'after': 'Obj_RandoOnce_fedcba9876543210', 'reward_actor': 'Obj_RandoWater_Item_Trap_Ocarina'},
            {'after': WORLD_PREFIX + 'Item_Hookshot'},
            {'after': 'Item_Hookshot'},
        ]
        self.assertEqual(
            placed_traps(placements),
            ['Trap: Bow', 'Trap: Ocarina', 'Trap: Progressive Hookshot #2', 'Trap: Progressive Scale'],
        )

    def test_levels(self):
        pool = ['Bow', 'Progressive Hookshot', 'Rupees (5)']
        self.assertEqual(t.planned_traps(pool, 'none'), [])
        self.assertEqual(t.planned_traps(pool, 'some'), ['Trap: Progressive Hookshot', 'Trap: Bow'])
        plentiful = t.planned_traps(pool, 'plentiful')
        self.assertEqual(plentiful[:2], ['Trap: Progressive Hookshot', 'Trap: Bow'])
        self.assertEqual(plentiful[-2:], ['Trap: Progressive Hookshot #2', 'Trap: Bow #2'])
        # Every medallion, stone and song, in the pool or not.
        self.assertEqual(plentiful[2:-2], [t.trap_item(i) for i in t.EXTRA_TRAPPED])
        self.assertEqual(len(t.EXTRA_TRAPPED), 9 + 12)

    def test_each_trap_replaces_the_cheapest_filler(self):
        from oot_rando.randomizer.full_randomizer import add_fake_traps
        pool = ['Bow', 'Rupees (200)', 'Progressive Hookshot', 'Rupee (1)', 'Bow', 'Rupees (5)', 'Iron Boots']
        result = add_fake_traps(pool, Counter({'Rupee (1)': 1, 'Rupees (5)': 1, 'Rupees (200)': 1}))
        self.assertEqual(len(result), len(pool))
        self.assertEqual(sorted(i for i in result if t.is_trap_item(i)),
                         ['Trap: Bow', 'Trap: Iron Boots', 'Trap: Progressive Hookshot'])   # one per item
        self.assertNotIn('Rupee (1)', result)
        self.assertNotIn('Rupees (5)', result)
        self.assertNotIn('Rupees (200)', result)
        self.assertEqual(Counter(result)['Bow'], 2)      # real copies are kept

    def test_most_important_traps_first_when_filler_runs_out(self):
        from oot_rando.randomizer.full_randomizer import add_fake_traps
        pool = ['Iron Boots', 'Progressive Hookshot', 'Bow', 'Rupees (5)']
        result = add_fake_traps(pool, Counter({'Rupees (5)': 1}))
        self.assertEqual([i for i in result if t.is_trap_item(i)], ['Trap: Progressive Hookshot'])
        self.assertEqual(add_fake_traps(pool, Counter()), pool)

    def test_option_off_keeps_seed_identity(self):
        values = rando_options.defaults()
        self.assertEqual(values['fake_item_traps'], 'none')
        self.assertNotIn('fake_item_traps', rando_options.recorded(values))
        for level in ('some', 'plentiful'):
            self.assertIn('fake_item_traps', rando_options.recorded(dict(values, fake_item_traps=level)))

    def test_not_offered_to_archipelago(self):
        from oot_rando.archipelago.bridge import ap_option_specs, full_options
        self.assertNotIn('fake_item_traps', {spec['name'] for spec in ap_option_specs()})
        self.assertEqual(full_options({})[0]['fake_item_traps'], 'none')

    def test_texts(self):
        from oot_rando.patching.fake_traps import trap_texts
        self.assertIn('trap', trap_texts('USen')[0])
        self.assertIn('piège', trap_texts('EUfr')[0])

    def test_freestanding_traps_match_real_item_lift_and_scale(self):
        from oot_rando.game.item_forms import WORLD_PREFIX, ground_lift, model_of, world_scale
        self.assertEqual(model_of('Item_Trap_Bolero'), 'Dm_Item_Sheik_Harp')
        self.assertEqual(model_of('Item_Trap_Bow2'), 'Item_Range_Bow')
        self.assertEqual(
            ground_lift('Obj_Heart_Piece', WORLD_PREFIX + 'Item_Trap_NayrusLove'),
            ground_lift('Obj_Heart_Piece', WORLD_PREFIX + 'Item_NayruLove'),
        )
        self.assertEqual(
            ground_lift('Obj_Heart_Piece', WORLD_PREFIX + 'Item_Trap_Bolero'),
            ground_lift('Obj_Heart_Piece', WORLD_PREFIX + 'Item_Melody_FireBolero'),
        )
        self.assertEqual(
            world_scale(WORLD_PREFIX + 'Item_Trap_Agony'),
            world_scale(WORLD_PREFIX + 'Item_AgonyStone'),
        )
        self.assertGreater(world_scale(WORLD_PREFIX + 'Item_Trap_Agony'), 1.0)
        self.assertEqual(
            world_scale(WORLD_PREFIX + 'Item_Trap_Strength'),
            world_scale(WORLD_PREFIX + 'Item_Gauntlet_Goron'),
        )


@unittest.skipUnless(NUP, 'OOT_NUP absent')
class Game(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from oot_rando.formats.inspect_nup import Nup
        from oot_rando.formats.inspect_resources import decompress, dictionaries
        from oot_rando.game.world_maps import effective_members
        cls.nup = Nup(NUP)
        d = dictionaries(cls.nup)
        members = effective_members(cls.nup)
        cls.members = members
        cls.read = staticmethod(lambda path: decompress(cls.nup.read(members[path]), d))

    @classmethod
    def tearDownClass(cls):
        cls.nup.stream.close()

    def test_sensor_freezes_characters_around_link(self):
        from oot_rando.formats import byml_codec
        from oot_rando.formats.inspect_resources import sarc
        from oot_rando.patching import fake_traps as f
        pack = sarc(f.build_sensor_pack(self.read))
        name = t.SENSOR_ACTOR
        attack = byml_codec.load(pack[f.ATTACK_PARAM.format(name)])['root']['AttackParams']
        self.assertEqual([a['DamageElements'] for a in attack], [[f.FROZEN_ELEMENT]])
        sensor = byml_codec.load(pack[f.SENSOR_PARAM.format(name)])['root']
        # Hits the player as an enemy attack (the Sun's Song sensor hits enemies only).
        self.assertEqual(sensor['EnableLayerHitMask'], 'HitToPlayer')
        self.assertEqual(sensor['LayerSensor'], 'EnemyAttack')
        self.assertNotIn('SubLayerSensor', sensor)
        contacts = byml_codec.load(pack[f.CONTROLLER_SET.format(name)])['root']['CColSensorNamePathAry']
        self.assertEqual([c['FilePath'] for c in contacts],
                         ['Work/' + f.PLAYER_CONTACT[:-len('.bgyml')] + '.gyml'])
        self.assertEqual(byml_codec.load(pack[f.PLAYER_CONTACT])['root']['LayerHitMask'], 'EnemyAttackReceipt')
        # The same affiliation as the game's freezing objects (trap chest, Twinrova's ice field).
        chest = byml_codec.load(sarc(self.read(f'Pack/Actor/{f.TRAP_CHEST}.pack.zs'))[
            f'Actor/{f.TRAP_CHEST}.engine__actor__ActorParam.bgyml'])['root']['Components']
        components = byml_codec.load(pack[f'Actor/{name}.engine__actor__ActorParam.bgyml'])['root']['Components']
        self.assertEqual(components['AffiliationRef'], chest['AffiliationRef'])
        # Its own AI: wait for the end of the get event, attack for a while, then die.
        import ainb
        self.assertEqual(components['AIInfoRef'], '?' + f.SENSOR_AI_INFO.format(name))
        self.assertEqual(byml_codec.load(pack[f.SENSOR_AI_INFO.format(name)])['root'],
                         {'RootAIRef': f'Work/AI/Root/{name}.root.ain'})
        nodes = ainb.AINB.from_binary(pack[f.SENSOR_AI.format(name)]).as_dict()['Nodes']
        self.assertEqual([n['Name'] for n in nodes], ['', 'ExecuteGenericCounter', '', 'ExecuteGenericCounter',
                                                      'ExecuteSensorHitSetupAttack', 'OneShotDeathRequestDeath'])
        self.assertEqual([c['Node Index'] for c in nodes[0]['Plugs']['Child']], [1, 2, 5])
        self.assertEqual([c['Node Index'] for c in nodes[2]['Plugs']['Child']], [3, 4])
        frames = [next(p['Default Value'] for p in nodes[i]['Properties']['Float'] if p['Name'] == 'BaseFrameTime')
                  for i in (1, 3)]
        self.assertEqual(frames, [f.SENSOR_WAIT_FRAMES, f.SENSOR_ATTACK_FRAMES])
        self.assertEqual(components['DeathRef'], f.DEATH)
        # The Sun's Song keeps the shared condition sensor AI.
        self.assertEqual(pack[f.TEMPLATE_AI], sarc(self.read(f'Pack/Actor/{f.SENSOR_TEMPLATE}.pack.zs'))[f.TEMPLATE_AI])
        shape = byml_codec.load(pack[f.SHAPE_PARAM.format(name)])['root']['Cylinder'][0]
        self.assertEqual(shape['Radius'], f.SENSOR_RADIUS)
        # Nothing of the Sun's Song left: no effect link, no old name.
        self.assertFalse([k for k in pack if f.SENSOR_TEMPLATE in k])
        params = byml_codec.load(pack[f'Actor/{name}.engine__actor__ActorParam.bgyml'])['root']['Components']
        self.assertNotIn('ELinkRef', params)
        self.assertTrue(all(f.SENSOR_TEMPLATE not in str(v) for v in params.values()))

    def test_every_trap_builds_with_the_real_name(self):
        from oot_rando.formats import msbt
        from oot_rando.formats.inspect_resources import sarc
        from oot_rando.patching import fake_traps as f
        from oot_rando.patching.soul_adapter import MESSAGE_FILE, RSDB_FILES
        traps = [t.trap_item(item) for item in t.TRAPPED]
        archive = 'Mals/USen.Product.110.sarc.zs'
        modified, new = f.build_trap_files(self.read, traps, [archive])
        message = msbt.load(sarc(modified[archive])[MESSAGE_FILE])
        native = msbt.load(sarc(self.read(archive))[MESSAGE_FILE])
        for trap in traps:
            actor = t.trap_actor(trap)
            self.assertIn(f'Pack/Actor/{actor}.pack.zs', new)
            pouch = f.pouch_name(self.read, t.model_actor(trap))
            self.assertEqual(message.get(actor + '_Name'), native.get(pouch + '_Name'), trap)
            self.assertIn(b'trap', message.get(actor + '_GetMessage'))
        self.assertIn(f'Pack/Actor/{t.SENSOR_ACTOR}.pack.zs', new)
        # Child Link can be frozen (vanilla: adult only); nothing else in his pack changes.
        from oot_rando.formats import byml_codec
        child,native_child = sarc(modified[f.CHILD_PACK]), sarc(self.read(f.CHILD_PACK))
        self.assertEqual([k for k in native_child if child[k] != native_child[k]], [f.CHILD_CONDITION])
        self.assertTrue(byml_codec.load(child[f.CHILD_CONDITION])['root']['IsEnableFrozen'])
        self.assertFalse(byml_codec.load(native_child[f.CHILD_CONDITION])['root']['IsEnableFrozen'])
        # ... with a 0.75x child-scaled copy of adult Link's ice shell; adult Link and other users stay untouched.
        from oot_rando.formats import xlink
        native, shell = self.read(f.ELINK), modified[f.ELINK]
        for key, source in f.FROZEN_CALLS.items():
            adult_struct = xlink.call_structure(native, f.ADULT_EFFECTS, source)
            self.assertNotEqual(xlink.call_structure(native, f.CHILD_EFFECTS, (key,)), adult_struct)
            self.assertEqual(xlink.call_structure(shell, f.CHILD_EFFECTS, (key,)), adult_struct)
            for _leaf_key, sc in xlink.leaf_scales(shell, f.CHILD_EFFECTS, (key,)):
                self.assertAlmostEqual(sc, f.CHILD_FROZEN_SCALE, places=5)
        self.assertEqual(
            xlink.leaf_scales(shell, f.ADULT_EFFECTS, ('Condition_Frozen',)),
            xlink.leaf_scales(native, f.ADULT_EFFECTS, ('Condition_Frozen',)),
        )
        self.assertEqual(
            xlink.leaf_scales(shell, f.ADULT_EFFECTS, ('Condition_Frozen_End',)),
            xlink.leaf_scales(native, f.ADULT_EFFECTS, ('Condition_Frozen_End',)),
        )
        # Whole-body shell: 16 poses and the two cap pieces, under no grid.
        tree = xlink.call_tree(shell, f.CHILD_EFFECTS, ('Condition_Frozen',))
        self.assertEqual((len(tree), tree[0][5]), (20, xlink.BLEND))
        self.assertNotIn(xlink.GRID, [row[5] for row in tree])
        self.assertEqual(f.child_ice_shell(shell), shell)
        # Adult Nabooru 1.08x modifier composes cleanly with Child 0.75x in either order and is idempotent.
        nabooru_shell = f.adult_nabooru_ice_shell(shell)
        self.assertEqual(f.adult_nabooru_ice_shell(nabooru_shell), nabooru_shell)
        for _leaf_key, sc in xlink.leaf_scales(nabooru_shell, f.CHILD_EFFECTS, ('Condition_Frozen',)):
            self.assertAlmostEqual(sc, f.CHILD_FROZEN_SCALE, places=5)
        self.assertAlmostEqual(
            xlink.leaf_scales(nabooru_shell, f.ADULT_EFFECTS, ('Condition_Frozen_End',))[0][1],
            f.NABOORU_ADULT_FROZEN_SCALE,
            places=5,
        )
        base_adult_scales = [sc if sc is not None else 1.0 for _k, sc in xlink.leaf_scales(native, f.ADULT_EFFECTS, ('Condition_Frozen',))]
        nab_adult_scales = [sc for _k, sc in xlink.leaf_scales(nabooru_shell, f.ADULT_EFFECTS, ('Condition_Frozen',))]
        self.assertEqual(len(nab_adult_scales), 40)
        for base_s, nab_s in zip(base_adult_scales, nab_adult_scales):
            self.assertAlmostEqual(nab_s, base_s * f.NABOORU_ADULT_FROZEN_SCALE, places=5)
        reverse_shell = f.child_ice_shell(f.adult_nabooru_ice_shell(native))
        for _leaf_key, sc in xlink.leaf_scales(reverse_shell, f.CHILD_EFFECTS, ('Condition_Frozen',)):
            self.assertAlmostEqual(sc, f.CHILD_FROZEN_SCALE, places=5)
        self.assertAlmostEqual(
            xlink.leaf_scales(reverse_shell, f.ADULT_EFFECTS, ('Condition_Frozen_End',))[0][1],
            f.NABOORU_ADULT_FROZEN_SCALE,
            places=5,
        )
        before, after = xlink.Xlink(native), xlink.Xlink(shell)
        self.assertEqual(native[before.condition_pos:], shell[after.condition_pos:])
        child = before.user(f.CHILD_EFFECTS)
        self.assertEqual(child.build(), native[child.start:child.end])
        for name_hash, start in zip(before.hashes, before.offsets):
            moved = after.offsets[before.hashes.index(name_hash)]
            if start != child.start:
                self.assertEqual(native[start:before.ends[start]], shell[moved:after.ends[moved]])
        for table in f.RSDB_TABLES:
            rows = {r['__RowId'] for r in byml_codec.load(modified[RSDB_FILES[table]])['root']}
            self.assertIn(t.SENSOR_ACTOR, rows)

    def test_hook_freezes_once_per_trap(self):
        from oot_rando.formats.evfl_tools import params_by_event, parse_flow
        from oot_rando.patching.fake_traps import add_trap_hook, trap_records
        from oot_rando.patching.key_adapter import ACTION_GUIDE_FLOW
        raw = self.read(ACTION_GUIDE_FLOW)
        records = trap_records(['Trap: Bow', 'Trap: Progressive Hookshot'])
        patched, report = add_trap_hook(raw, records)
        flow = parse_flow(patched)
        params = params_by_event(flow)
        vanilla = params_by_event(parse_flow(raw))
        self.assertEqual({k: v for k, v in params.items() if k in vanilla}, vanilla)
        self.assertEqual(params['RandoTrapFreeze_Bow'], {'ActorName': t.SENSOR_ACTOR})
        self.assertEqual(params['RandoTrapGot_Bow'], {'GameDataName': 'IsGet.Item_Trap_Bow', 'Index': -1})
        self.assertEqual(params['RandoTrapSprung_Hookshot'],
                         {'GameDataName': 'RandoTrap.Hookshot', 'Value': True, 'Index': -1})
        events = {e.name: e for e in flow.flowchart.events}
        # Got and not sprung → sprung, then the sensor; sprung → the next check.
        done = events['RandoTrapDone_Bow'].data
        self.assertEqual(done.cases[0].v.name, 'RandoTrapGot_Hookshot')
        self.assertEqual(done.cases[1].v.name, 'RandoTrapSprung_Bow')
        self.assertEqual(events['RandoTrapSprung_Bow'].data.nxt.v.name, 'RandoTrapFreeze_Bow')
        self.assertEqual([r['start'] for r in report], ['RandoTrapGot_Bow', 'RandoTrapGot_Hookshot'])
        with self.assertRaises(ValueError):
            add_trap_hook(patched, records)

    def test_plan_places_one_trap_per_major_item_in_chests(self):
        from oot_rando.logic.world import World
        from oot_rando.randomizer import full_randomizer
        from game_fixture import scan_maps
        _, groups, enemies = scan_maps()
        options = dict(rando_options.defaults(), fake_item_traps='some')
        result = full_randomizer.plan(World(), options, groups, enemies, 'traps', True)
        placed = [p for p in result['placements'] if t.is_trap_item(p['item'])]
        self.assertTrue(placed)
        self.assertTrue(all(p['form'] == 'chest' and p['after'] == t.trap_actor(p['item']) for p in placed))
        items = Counter(p['item'] for p in result['placements'])
        for p in placed:
            self.assertEqual(items[p['item']], 1)
            self.assertGreaterEqual(items[t.trapped_item(p['item'])], 1)   # the real item is there too
        _, groups, enemies = scan_maps()
        plain = full_randomizer.plan(World(), rando_options.defaults(), groups, enemies, 'traps', True)
        self.assertEqual(len(plain['placements']), len(result['placements']))
        self.assertFalse([p for p in plain['placements'] if t.is_trap_item(p['item'])])


    def test_plentiful_plan_uses_pickups_too(self):
        from oot_rando.game.item_forms import canonical_of, is_derived
        from oot_rando.logic.world import World
        from oot_rando.randomizer import full_randomizer
        from game_fixture import scan_world
        _, groups, enemies, extra = scan_world()
        options = dict(rando_options.defaults(), fake_item_traps='plentiful', tokensanity='all',
                       shuffle_freestanding_items='all')
        result = full_randomizer.plan(World(), options, groups, enemies, 'traps', True, extra=extra)
        placed = [p for p in result['placements'] if t.is_trap_item(p['item'])]
        self.assertEqual(Counter(p['form'] for p in placed).keys() - {'chest', 'world'}, set())
        self.assertIn('world', {p['form'] for p in placed})
        for p in placed:
            after = canonical_of(p['after']) if is_derived(p['after']) else p['after']
            self.assertEqual(after, t.trap_actor(p['item']))
        items = Counter(p['item'] for p in placed)
        self.assertEqual(max(items.values()), 1)       # each copy is its own trap
        self.assertIn('Trap: Progressive Hookshot #2', items)
        self.assertIn('Trap: Forest Medallion', items)
        self.assertIn('Trap: Prelude of Light', items)


    def test_every_trap_builds_as_repeatable_drop_pack(self):
        from oot_rando.formats import byml_codec
        from oot_rando.formats.inspect_resources import sarc
        from oot_rando.game.item_forms import DROP_PREFIX, WATER_PREFIX, WORLD_PREFIX, build_pack
        from oot_rando.patching import fake_traps as f
        traps = [t.trap_item(item) for item in t.ALL_TRAPPED]
        _, new = f.build_trap_files(self.read, traps, [])
        packs = {}

        def read_pack(actor):
            if actor not in packs:
                path = f'Pack/Actor/{actor}.pack.zs'
                if path in new:
                    packs[actor] = sarc(new[path][0])
                elif path in self.members:
                    packs[actor] = sarc(self.read(path))
                else:
                    packs[actor] = None
            return packs[actor]

        for trap in traps:
            actor = t.trap_actor(trap)
            for prefix in (DROP_PREFIX, WORLD_PREFIX, WATER_PREFIX):
                derived = prefix + actor
                raw, _ = build_pack(derived, read_pack, byml_codec)
                files = sarc(raw)
                self.assertIn(t.trap_event_member(actor), files, derived)
                comps = byml_codec.load(files[f'Actor/{derived}.engine__actor__ActorParam.bgyml'])['root']['Components']
                ev_ref = comps.get('EventPerformerRef', '')
                self.assertTrue(ev_ref.startswith('?'), derived)
                ev_root = byml_codec.load(files[ev_ref[1:]])['root']
                self.assertEqual(ev_root.get('EventUniqueAin'), t.trap_event_ain(actor), derived)
                self.assertTrue(ev_root.get('UseEventUniqueAin'), derived)

    def test_traps_spread_across_non_chest_sources_and_skip_shops_events(self):
        from oot_rando.logic.world import World
        from oot_rando.randomizer import full_randomizer
        from game_fixture import scan_world
        _, groups, enemies, extra = scan_world()
        for level in ('some', 'plentiful'):
            options = dict(
                rando_options.defaults(),
                fake_item_traps=level,
                tokensanity='all',
                shopsanity='4',
                shuffle_scrubs='low',
                shuffle_pots='all',
                shuffle_crates='all',
                shuffle_freestanding_items='all',
            )
            plan = full_randomizer.plan(World(), options, groups, enemies, 'trap-spread', True, extra=extra)
            placed = [p for p in plan['placements'] if t.is_trap_item(p['item'])]
            self.assertTrue(placed, level)
            self.assertTrue(all(p['form'] in ('chest', 'world') for p in placed), level)
            non_chest = [p for p in placed if p['form'] == 'world']
            self.assertGreater(len(non_chest), len(placed) // 2, level)
            self.assertGreaterEqual(len({p['source'] for p in non_chest}), 2, level)

    def test_repeatable_drop_traps_build_and_verify(self):
        import ainb
        import json
        import tempfile
        from pathlib import Path
        from oot_rando.formats import byml_codec
        from oot_rando.formats.inspect_resources import decompress, dictionaries, sarc
        from oot_rando.patching import song_models
        from oot_rando.randomizer import verify
        from oot_rando.randomizer.randomizer_core import Settings, generate
        options = dict(
            rando_options.defaults(),
            fake_item_traps='plentiful',
            shuffle_crates='all',
        )
        dics = dictionaries(self.nup)
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / 'seed'
            generate(NUP, out, Settings('trap-drop-repro', randomize_chests=False, full=options))
            tracking = json.loads((out / 'tracking.json').read_text(encoding='utf-8'))
            spoiler = json.loads((out / 'spoiler.json').read_text(encoding='utf-8'))
            rep_traps = [
                r for r in tracking.get('repeatables', [])
                if t.is_trap_actor(r['canonical'])
            ]
            self.assertTrue(rep_traps, 'Expected at least one fake trap on a repeatable drop source')
            for rec in rep_traps:
                pack = sarc(decompress((out / 'romfs' / f"Pack/Actor/{rec['actor']}.pack.zs").read_bytes(), dics))
                ev_ainb = pack['AI/' + rec['event_filename'] + '.ainb']
                nodes = ainb.AINB.from_binary(ev_ainb).as_dict()['Nodes']
                written = {
                    inp['Default Value']
                    for n in nodes if n['Name'] == 'OneShotSetNonStructGameDataBool'
                    for inp in n.get('Parameters', {}).get('Inputs', {}).get('String', [])
                    if inp.get('Name') == 'GameDataFullName'
                }
                self.assertIn('IsGet.' + rec['canonical'], written, rec['actor'])
            song_traps = {
                t.trap_actor(p['ap_item']): t.model_actor(p['ap_item'])
                for p in spoiler['placements']
                if t.is_trap_item(p['ap_item']) and t.model_actor(p['ap_item']) in song_models.SONG_COLOURS
            }
            self.assertTrue(song_traps, 'Expected song traps on plentiful')
            for trap_act, melody_act in song_traps.items():
                pack = sarc(decompress((out / 'romfs' / f'Pack/Actor/{trap_act}.pack.zs').read_bytes(), dics))
                mi = byml_codec.load(pack[f'Component/ModelInfo/{trap_act}.engine__component__ModelInfo.bgyml'])['root']
                self.assertEqual(mi['FmdbName'], song_models.HARP_FMDB, trap_act)
                self.assertEqual(mi['ModelProjectName'], song_models.project_of(melody_act), trap_act)
                self.assertTrue((out / 'romfs' / song_models.model_path(melody_act)).exists(), melody_act)
            report = verify.verify(NUP, out)
            self.assertTrue(report['child_freeze'])

    def test_ice_traps_reach_freeze_across_all_sources_with_and_without_toasts(self):
        import json
        import tempfile
        from pathlib import Path
        from oot_rando.formats.evfl_tools import parse_flow
        from oot_rando.formats.inspect_resources import decompress, dictionaries
        from oot_rando.patching import event_info, fake_traps as f
        from oot_rando.randomizer.randomizer_core import Settings, generate

        self.assertLessEqual(f.SENSOR_WAIT_FRAMES, 10.0)
        self.assertGreaterEqual(f.SENSOR_RADIUS, 6.0)
        self.assertGreaterEqual(f.SENSOR_HALF_HEIGHT, 3.0)

        options = dict(
            rando_options.defaults(),
            fake_item_traps='plentiful',
            shuffle_crates='all',
            shuffle_freestanding_items='all',
        )
        dics = dictionaries(self.nup)
        for toasts in (True, False):
            with self.subTest(in_game_toasts=toasts):
                with tempfile.TemporaryDirectory() as directory:
                    out = Path(directory) / 'seed'
                    generate(
                        NUP,
                        out,
                        Settings(f'trap-all-sources-{toasts}', randomize_chests=False, in_game_toasts=toasts, full=options),
                    )
                    # ActionGuide AND ActionGuideForShop must both invoke RandoTraps -> RandoTrapFreeze_ForestMedallion.
                    ag = parse_flow(decompress((out / 'romfs/Event/EventFlow/ActionGuide.bfevfl.zs').read_bytes(), dics))
                    ag_eps = {e.name: e for e in ag.flowchart.entry_points}
                    self.assertIn('RandoTraps', ag_eps)
                    trap_names = {e.name for e in event_info.reachable(ag_eps['RandoTraps'].main_event.v)}
                    self.assertIn('RandoTrapFreeze_ForestMedallion', trap_names)
                    for guide_ep in ('ActionGuide', 'ActionGuideForShop'):
                        sub_targets = {
                            e.data.entry_point_name
                            for e in event_info.reachable(ag_eps[guide_ep].main_event.v)
                            if type(e.data).__name__ == 'SubFlowEvent'
                        }
                        self.assertIn('RandoTraps', sub_targets, f'{guide_ep} missing RandoTraps')

                    # Chests (big + small), freestanding/Obj_RandoOnce drops (Dm_SY_Get + Dm_SY_Get_WithoutPlayer),
                    # and shops (DisplayShop -> ActionGuideForShop) must all reach ActionGuide/ActionGuideForShop!
                    flow_checks = (
                        ('Dm_SY_Treasurebox.bfevfl.zs', 'Success_Leave', 'ActionGuide', 'ActionGuide'),
                        ('Dm_SY_TreasureboxSmall.bfevfl.zs', 'Success_', 'ActionGuide', 'ActionGuide'),
                        ('Dm_SY_Get.bfevfl.zs', 'Dm_SY_Get', 'ActionGuide', 'ActionGuide'),
                        ('Dm_SY_Get_WithoutPlayer.bfevfl.zs', 'Dm_SY_Get_WithoutPlayer', 'ActionGuide', 'ActionGuide'),
                        ('DisplayShop.bfevfl.zs', 'NormalFlow', 'ActionGuide', 'ActionGuideForShop'),
                    )
                    for fname, ep_name, target_flow, target_ep in flow_checks:
                        fp = out / 'romfs/Event/EventFlow' / fname
                        if fp.exists():
                            fl = parse_flow(decompress(fp.read_bytes(), dics))
                        else:
                            fl = parse_flow(self.read('Event/EventFlow/' + fname))
                        ep = {e.name: e for e in fl.flowchart.entry_points}[ep_name]
                        reached = list(event_info.reachable(ep.main_event.v))
                        called = {
                            (e.data.res_flowchart_name, e.data.entry_point_name)
                            for e in reached
                            if type(e.data).__name__ == 'SubFlowEvent'
                        }
                        self.assertIn((target_flow, target_ep), called, f'{fname}:{ep_name} (toasts={toasts})')
                        if toasts and fname in ('Dm_SY_Get.bfevfl.zs', 'Dm_SY_Get_WithoutPlayer.bfevfl.zs'):
                            names = [e.name for e in reached]
                            self.assertIn('RandoToast_WaitPouch', names, f'{fname} missing RandoToast_WaitPouch')
                            wait_idx = names.index('RandoToast_WaitPouch')
                            ag_idx = next(
                                i for i, e in enumerate(reached)
                                if type(e.data).__name__ == 'SubFlowEvent' and e.data.res_flowchart_name == 'ActionGuide'
                            )
                            self.assertLess(wait_idx, ag_idx, f'{fname} must wait before ActionGuide')


if __name__ == '__main__':
    unittest.main()
