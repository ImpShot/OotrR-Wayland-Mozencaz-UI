import _src_path  # noqa: F401
import copy
import os
import struct
import unittest

from oot_rando.formats import byml_codec as codec
from oot_rando.formats.inspect_resources import decompress, sarc
from oot_rando.patching import source_textures as textures


class TextureAssetTests(unittest.TestCase):
    def test_bundled_assets_keep_their_internal_names(self):
        for name in set(textures.REMAPS.values()):
            with self.subTest(name=name):
                raw = decompress((textures.ASSETS / (name + '.bntx.zstd')).read_bytes(), {})
                self.assertEqual(raw[:4], b'BNTX')
                self.assertIn(name.encode() + b'\0', raw)

    def test_shorter_pot_name_does_not_move_model_offsets(self):
        old = 'Rock_Pot_A_02_Alb'
        raw = b'FRES' + struct.pack('<H', len(old)) + old.encode() + b'\0unchanged'
        after, used = textures.gold_model(raw)
        self.assertEqual(len(after), len(raw))
        self.assertEqual(after[-9:], b'unchanged')
        self.assertEqual(used, {old: 'random_pot_Alb'})
        self.assertEqual(struct.unpack_from('<H', after, 4)[0], len('random_pot_Alb'))

    def test_unknown_models_remain_unchanged(self):
        raw = b'FRESunknown'
        self.assertEqual(textures.gold_model(raw), (raw, {}))


@unittest.skipUnless(os.environ.get('OOT_NUP'), 'OOT_NUP absent')
class NativeSourceTextureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from oot_rando.formats.inspect_nup import Nup
        from oot_rando.formats.inspect_resources import dictionaries
        from oot_rando.game.world_maps import effective_members
        from oot_rando.patching.soul_adapter import RSDB_FILES
        cls.nup = Nup(os.environ['OOT_NUP'])
        cls.dictionaries = dictionaries(cls.nup)
        cls.members = effective_members(cls.nup)
        cls.tables = {k: codec.load(cls.read(v))['root'] for k, v in RSDB_FILES.items()}

    @classmethod
    def tearDownClass(cls):
        cls.nup.stream.close()

    @classmethod
    def read(cls, path):
        return decompress(cls.nup.read(cls.members[path]), cls.dictionaries)

    @classmethod
    def pack(cls, actor):
        return sarc(cls.read(f'Pack/Actor/{actor}.pack.zs'))

    def test_all_shuffled_source_models_preserve_physical_state_and_switch_on_check(self):
        import ainb
        from oot_rando.game.item_forms import resolve_components, pack_path
        sources = ['Obj_BrokenBox_A_01', 'Obj_BrokenBox_A_03', 'Obj_BrokenRock_A_01',
                   'Obj_BrokenRock_A_02', 'Obj_Kokiri_Beehive_A_01', 'Obj_LiftRock_A_01',
                   'Obj_LiftRock_A_03', 'Obj_Plant_Grass_A_01', 'Obj_Plant_Grass_A_04',
                   *[f'Obj_Pot_A_{i:02}' for i in range(1, 9)],
                   'Obj_Tree_A_01', 'Obj_Tree_A_02', 'Obj_Tree_Tutorial_A_01']
        native = [{'Gyaml': source, 'Hash': codec.U64(100 + i), 'Translate': [1., 2., 3.],
                   'Dynamic': {'Drop__DropActor': 'Obj_RandoOnce_test'},
                   'Presence': {'FlagName': 'NativeCondition', 'IsNegation': True}}
                  for i, source in enumerate(sources)]
        raw = codec.dump({'endian': '<', 'version': 7, 'root': {'Actors': native}})
        maps = {'map': {'raw': raw}}
        records = [{'kind': 'pickup', 'flag': f'Rando.Check.test{i}', 'actor': f'Obj_RandoOnce_test{i}',
                    'variants': [{'resource': 'map', 'index': i, 'source': source}]}
                   for i, source in enumerate(sources)]
        tables, raw_maps = copy.deepcopy(self.tables), {}
        files = textures.build_files(records, maps, raw_maps, self.pack, self.read, tables)
        after = codec.load(raw_maps['map'])['root']['Actors']
        self.assertEqual(len(after), len(native))
        for i, record in enumerate(records):
            source = sources[i]
            with self.subTest(source=source):
                variant = record['variants'][0]
                self.assertNotIn('texture_skip', variant)
                actor = variant['textured_actor']
                expected = dict(native[i], Gyaml=actor)
                self.assertEqual(after[i], expected)  # hash, condition, drop and transform untouched
                pack = sarc(files[f'Pack/Actor/{actor}.pack.zs'][0])
                components = resolve_components(pack, actor, codec)
                original = resolve_components(self.pack(source), source, codec)
                is_tree = source.startswith(('Obj_Tree', 'Land_Tree'))
                overridden = ('ModelInfoRef', 'AIInfoRef', 'PreActorSettingRef', 'DropRef') if is_tree else (
                    'ModelInfoRef', 'AIInfoRef', 'PreActorSettingRef')
                for key, value in original.items():
                    if key not in overridden:
                        self.assertEqual(components[key], value)
                if is_tree:
                    drop_param = codec.load(pack[pack_path(components['DropRef'])])['root']
                    tbl_ref = drop_param['DropTableResourceList'][0]
                    tbl = codec.load(pack[pack_path(tbl_ref)])['root']
                    self.assertEqual(tbl['DropTableName'], '')
                    sub = codec.load(pack[pack_path(tbl['SubTableList'][0])])['root']
                    self.assertEqual(len(sub['Items']), 1)
                    self.assertEqual(sub['Items'][0]['DropActorName'],
                                     f"Work/Actor/{record['actor']}.engine__actor__ActorParam.gyml")
                    self.assertEqual(sub['Items'][0]['DropProbability'], 100)
                    self.assertFalse(sub['Items'][0]['IsReplace'])
                model = codec.load(pack[pack_path(components['ModelInfoRef'])])['root']
                self.assertEqual(model['SubModels'][0]['FmdbName'], model['FmdbName'])
                self.assertFalse(model['IsExclusiveControl'])
                nodes = ainb.AINB.from_binary(pack[f'AI/{actor}.root.ainb']).as_dict()['Nodes']
                query = next(n for n in nodes if n['Name'] == 'QueryGetNonStructGameDataBool'
                             and n['Parameters']['Inputs']['String'][0]['Default Value'] == record['flag'])
                actions = [n for n in nodes if n['Name'] == 'OneshotModelSetMaterialVisible']
                def value(index, checked):
                    node = nodes[index]
                    if index == query['Node Index']:
                        return checked
                    self.assertEqual(node['Name'], 'QueryInvertBool')
                    return not value(node['Parameters']['Inputs']['Bool'][0]['Node Index'], checked)
                # Simulate consecutive updates of the same live actor: no re-entry
                # into a selector or a scene reload may be needed to update a tree.
                for checked in (False, True, False):
                    visibility = {}
                    for action in actions:
                        every_frame = next(p['Default Value'] for p in action['Properties']['Bool']
                                           if p['Name'] == 'ExecuteEveryFrame')
                        self.assertTrue(every_frame, 'Live trees must update after collection without respawning')
                        inputs = action['Parameters']['Inputs']
                        access = inputs['Int'][0]['Default Value']
                        visibility.setdefault(access, set()).add(value(inputs['Bool'][0]['Node Index'], checked))
                    self.assertEqual(visibility, {0: {checked}, 1: {not checked}})
                for table in ('ActorInfo', 'GameActorInfo'):
                    self.assertEqual(sum(row['__RowId'] == actor for row in tables[table]), 1)
                actor_row = next(r for r in tables['ActorInfo'] if r['__RowId'] == actor)
                self.assertFalse(actor_row['UsePreActorRenderer'])
                game_row = next(r for r in tables['GameActorInfo'] if r['__RowId'] == actor)
                native_game_row = next(r for r in self.tables['GameActorInfo'] if r['__RowId'] == source)
                self.assertEqual(game_row.get('IsRespawn'), native_game_row.get('IsRespawn'))

    def test_skulltula_bonk_trees_and_bean_patches_modes_and_verify(self):
        import json
        import tempfile
        from pathlib import Path
        from oot_rando.game.item_forms import resolve_components
        from oot_rando.randomizer import randomizer_core
        from oot_rando.randomizer.verify import verify

        nup_path = os.environ['OOT_NUP']
        # Load all Banc/*_Static.bcett.byml.zs maps once to test collect_skulltula_source_records directly
        maps = {}
        for path in sorted(self.members):
            if path.startswith('Banc/') and path.endswith('.bcett.byml.zs'):
                raw = self.read(path)
                maps[path] = {'raw': raw, 'root': codec.load(raw)['root']}

        # 1. Standalone Forging returns []
        standalone_recs = textures.collect_skulltula_source_records(
            {}, maps, {}, options={'multi_piece_forging': True, 'shuffle_chests': False, 'tokensanity': 'off'}
        )
        self.assertEqual(standalone_recs, [])

        # 2. Full Randomizer with tokensanity='off', shuffle_trees=True:
        #    5 tree records / 7 Obj_Tree_A_01 instances, 0 bean patches
        tree_only_recs = textures.collect_skulltula_source_records(
            {}, maps, {}, options={'tokensanity': 'off', 'shuffle_trees': True}
        )
        self.assertEqual(len(tree_only_recs), 5)
        tree_variants = [v for r in tree_only_recs for v in r['variants']]
        self.assertEqual(len(tree_variants), 7)
        self.assertTrue(all(v['source'].startswith(('Obj_Tree', 'Land_Tree')) for v in tree_variants))
        self.assertTrue(all(r['actor'] is None for r in tree_only_recs))

        # Verify Skulltula bonk trees have neutered OneShotDropDrop AI + empty drop tables (never drop extra rupees),
        # and GameDataList grows by +40 bytes.
        import ainb as _ainb
        tables_copy = copy.deepcopy(self.tables)
        raw_maps = {}
        files = textures.build_files(tree_only_recs, maps, raw_maps, self.pack, self.read, tables_copy)
        for rec in tree_only_recs:
            actor_name = rec['variants'][0]['textured_actor']
            pack = sarc(files[f'Pack/Actor/{actor_name}.pack.zs'][0])
            components = resolve_components(pack, actor_name, codec)
            self.assertEqual(components['DropRef'], f'?Component/DropParam/{actor_name}.game__component__DropParam.bgyml')
            ai_doc = _ainb.AINB.from_binary(pack[f'AI/{actor_name}.root.ainb']).as_dict()
            self.assertFalse(
                any(n.get('Name') == 'OneShotDropDrop' for n in ai_doc['Nodes']),
                f'Skulltula bonk tree {actor_name} still invokes OneShotDropDrop',
            )
            res_sub = 'Drop/DropSubTable/DropTable_ResourceSupply_00.game__drop__DropSubTable.bgyml'
            if res_sub in pack:
                self.assertEqual(codec.load(pack[res_sub])['root'].get('Items'), [])

        gd_path = next(p for p in self.members if p.startswith('GameData/GameDataList.Product.') and p.endswith('.byml.zs'))
        gd_before = self.read(gd_path)
        meta_before = codec.load(gd_before)['root']['MetaData']
        gd_after = textures.persist_skulltula_dead_flags(gd_before, tree_only_recs)
        meta_after = codec.load(gd_after)['root']['MetaData']
        self.assertEqual(meta_after['SaveDataSize'][0] - meta_before['SaveDataSize'][0], 40)
        self.assertEqual(meta_after['SaveDataOffsetPos'][0] - meta_before['SaveDataOffsetPos'][0], 40)
        self.assertEqual(meta_after['AllDataSaveSize'] - meta_before['AllDataSaveSize'], 40)
        self.assertEqual(meta_after['AllDataSaveOffset'] - meta_before['AllDataSaveOffset'], 40)

        # 3. tokensanity='all': all 7 bonk-tree instances + all 10 Magic Bean soil patches (incl. DMC)
        all_recs = textures.collect_skulltula_source_records(
            {}, maps, {}, options={'tokensanity': 'all', 'shuffle_trees': True}
        )
        all_variants = [v for r in all_recs for v in r['variants']]
        tree_vars = [v for v in all_variants if v['source'].startswith(('Obj_Tree', 'Land_Tree'))]
        bean_vars = [v for v in all_variants if v['source'] in ('Obj_SmallFarm_A_01', 'Obj_SmallFarm_A_02')]
        self.assertEqual(len(tree_vars), 7)
        self.assertEqual(len(bean_vars), 10)
        self.assertTrue(
            any('DeathMountainCrater_Child_Static' in v['resource'] for v in bean_vars),
            'DMC GS Bean Patch must be included when tokensanity=all',
        )

        # 4. End-to-end generate + verify() for both tokensanity='off' and tokensanity='all'
        with tempfile.TemporaryDirectory() as td:
            out_off = Path(td) / 'seed_tokens_off'
            settings_off = randomizer_core.Settings(
                seed='BONKTREE1',
                randomize_chests=False,
                open_forest=True,
                categories=dict.fromkeys(randomizer_core.CATEGORIES, False),
                full={'tokensanity': 'off', 'shuffle_trees': True},
            )
            randomizer_core.generate(nup_path, out_off, settings_off)
            tracking_off = json.loads((out_off / 'tracking.json').read_text(encoding='utf-8'))
            self.assertEqual(len(tracking_off.get('skulltula_sources') or []), 5)
            self.assertEqual(
                sum(len(r['variants']) for r in tracking_off['skulltula_sources']),
                7,
            )
            rep_off = verify(nup_path, out_off)
            self.assertTrue(rep_off['beatable'])

            out_all = Path(td) / 'seed_tokens_all'
            settings_all = randomizer_core.Settings(
                seed='BONKTREE2',
                randomize_chests=False,
                open_forest=True,
                categories=dict.fromkeys(randomizer_core.CATEGORIES, False),
                full={'tokensanity': 'all', 'shuffle_trees': True},
            )
            randomizer_core.generate(nup_path, out_all, settings_all)
            tracking_all = json.loads((out_all / 'tracking.json').read_text(encoding='utf-8'))
            all_tr_vars = [v for r in tracking_all.get('skulltula_sources') or [] for v in r['variants']]
            self.assertEqual(sum(1 for v in all_tr_vars if v['source'].startswith(('Obj_Tree', 'Land_Tree'))), 7)
            self.assertEqual(sum(1 for v in all_tr_vars if v['source'] in ('Obj_SmallFarm_A_01', 'Obj_SmallFarm_A_02')), 10)
            rep_all = verify(nup_path, out_all)
            self.assertTrue(rep_all['beatable'])

            # 5. skip_child_zelda=True must NOT apply Triforce textures to HyruleCastle pots/crates/trees or HC GS Tree
            skip_recs = textures.collect_skulltula_source_records(
                {}, maps, {}, options={'tokensanity': 'off', 'shuffle_trees': True, 'skip_child_zelda': True}
            )
            self.assertFalse(
                any('/HyruleCastle/' in v['resource'] for r in skip_recs for v in r['variants']),
                'HyruleCastle GS Tree must not get Triforce banner when skip_child_zelda=True',
            )
            out_skip = Path(td) / 'seed_skip_zelda'
            settings_skip = randomizer_core.Settings(
                seed='SKIPZELDA1',
                randomize_chests=False,
                open_forest=True,
                categories=dict.fromkeys(randomizer_core.CATEGORIES, False),
                full={'tokensanity': 'off', 'shuffle_trees': True, 'shuffle_pots': 'all', 'skip_child_zelda': True},
            )
            randomizer_core.generate(nup_path, out_skip, settings_skip)
            tracking_skip = json.loads((out_skip / 'tracking.json').read_text(encoding='utf-8'))
            hc_textured = [
                v for r in (tracking_skip.get('repeatables') or []) + (tracking_skip.get('skulltula_sources') or [])
                for v in r.get('variants', ())
                if '/HyruleCastle/' in v.get('resource', '') and v.get('textured_actor')
            ]
            self.assertEqual(hc_textured, [], 'No HyruleCastle source should get a Triforce texture under skip_child_zelda')

    def test_cuttable_signs_drop_ai_and_drop_param_verified(self):
        import ainb
        import json
        import os
        import tempfile
        from pathlib import Path
        from oot_rando.formats import byml_codec as codec
        from oot_rando.randomizer import randomizer_core
        from oot_rando.randomizer.verify import verify

        nup_path = Path(os.environ['OOT_NUP'])
        with tempfile.TemporaryDirectory() as td:
            out_signs = Path(td) / 'seed_signs'
            settings_signs = randomizer_core.Settings(
                seed='SIGNSVERIFY1',
                randomize_chests=False,
                open_forest=True,
                categories=dict.fromkeys(randomizer_core.CATEGORIES, False),
                full={'shuffle_signs': True},
            )
            randomizer_core.generate(nup_path, out_signs, settings_signs)
            rep = verify(nup_path, out_signs)
            self.assertTrue(rep['beatable'])

            tracking = json.loads((out_signs / 'tracking.json').read_text(encoding='utf-8'))
            sign_recs = [r for r in (tracking.get('repeatables') or []) if '#signs#' in r.get('id', '')]
            self.assertGreater(len(sign_recs), 30)

            lon_lon_sign = next((r for r in sign_recs if r['id'] == 'HyruleField#signs#9944773521768662647'), None)
            self.assertIsNotNone(lon_lon_sign, 'Lon Lon Ranch outside sign must be present')

            checked_sources = set()
            for rec in [lon_lon_sign, *sign_recs]:
                v = rec['variants'][0]
                src_name = v['source']
                if src_name in checked_sources and rec is not lon_lon_sign:
                    continue
                checked_sources.add(src_name)
                actor = v['textured_actor']
                pack_path = out_signs / 'romfs' / 'Pack' / 'Actor' / f'{actor}.pack.zs'
                self.assertTrue(pack_path.is_file(), f'Missing sign pack for {rec["id"]}')
                pack = sarc(decompress(pack_path.read_bytes(), self.dictionaries))

                # 1. DropParam + Drop Blackboard wired
                self.assertIn('Component/DropParam/Default.game__component__DropParam.bgyml', pack)
                self.assertIn('Component/Blackboard/BlackboardParamTable/Drop.engine__component__BlackboardParamTable.bgyml', pack)
                ap = codec.load(pack[f'Actor/{actor}.engine__actor__ActorParam.bgyml'])['root']
                self.assertIn('DropRef', ap['Components'])
                self.assertIn('BlackboardRef', ap['Components'])
                bb_path = ap['Components']['BlackboardRef'].lstrip('?')
                bb = codec.load(pack[bb_path])['root']
                self.assertIn(
                    'Work/Component/Blackboard/BlackboardParamTable/Drop.engine__component__BlackboardParamTable.gyml',
                    bb['BlackboardParamTables'],
                )

                # 2. AINB drop pipeline uses real Is Query hit sensors, ReserveDropItemCreate, ForceDropPos, and OneShotDropDrop
                doc = ainb.AINB.from_binary(pack[f'AI/{actor}.root.ainb']).as_dict()
                nodes = doc['Nodes']
                names = {n.get('Name') for n in nodes}
                for req in (
                    'OneShotDropReserveDropItemCreate',
                    'OneShotDropSetForceDropPos',
                    'QueryActorGetHomePosition',
                    'QueryMathAddVector3f',
                    'QuerySensorHitIsHitTgExtention',
                    'QueryDamageCalculatorGetDamage',
                    'QueryLogicalDisjunction',
                    'ExecuteGenericBoolForceResult',
                    'OneShotDropDrop',
                ):
                    self.assertIn(req, names, f'{req} missing in {actor} ({src_name})')

                # ExecuteGenericBoolForceResult must query real Is Query hit disjunction
                force_nodes = [n for n in nodes if n.get('Name') == 'ExecuteGenericBoolForceResult']
                self.assertEqual(len(force_nodes), 1)
                for fn in force_nodes:
                    self.assertTrue(fn.get('Queries'), f'Empty Queries on {fn}')
                    for q_idx in fn['Queries']:
                        self.assertIn('Is Query', nodes[q_idx].get('Flags', []))
                        self.assertEqual(nodes[q_idx].get('Name'), 'QueryLogicalDisjunction')

                # ExecuteCuttableSignboardControl must NOT be wired as a BoolSelector input
                sign_ctrl_idx = next(n['Node Index'] for n in nodes if n.get('Name') == 'ExecuteCuttableSignboardControl')
                for n in nodes:
                    if n.get('Node Type') == 'Element_BoolSelector':
                        for inp in (n.get('Parameters') or {}).get('Inputs', {}).get('Bool', []):
                            self.assertNotEqual(inp.get('Node Index'), sign_ctrl_idx)

            self.assertIn('Obj_SignBoard_A_01', checked_sources)
            self.assertIn('Obj_Kokiri_Signboard_A_01', checked_sources)
            self.assertIn('Obj_Zora_SignBoard_A_01', checked_sources)


if __name__ == '__main__':
    unittest.main()
