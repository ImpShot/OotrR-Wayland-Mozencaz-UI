import _src_path  # noqa: F401  (src on sys.path)
import copy
import math
import os
import unittest

from oot_rando.formats import byml_codec
from oot_rando.patching.repeatable_adapter import (prepare_repeatables, patch_repeatable_sources,
                                instrument_pickup_event, register_repeatable_flags,
                                add_sold_out_board, limit_shop_stock, shop_stock_edits)
from oot_rando.formats.inspect_resources import sarc, decompress


class RepeatableSourceTests(unittest.TestCase):
    def fixtures(self, original_presence=None, explicit=True):
        actor = {'Hash': byml_codec.U64(98765432123456789), 'Gyaml': 'Obj_Pot_A_01',
                 'Translate': [1., 2., 3.], 'Dynamic': {'Drop__DropTable': 'original-table'}}
        if explicit:
            actor['Dynamic']['Drop__DropActor'] = 'Obj_Rupee_Green'
        if original_presence:
            actor['Presence'] = original_presence
        original = {'Actors': [actor], 'AiGroups': []}
        raw = byml_codec.dump({'root': original, 'endian': '<', 'version': 7})
        maps = {'map': {'root': original, 'raw': raw}}
        plan = {'placements': [{'id': 'zone#pots#98765432123456789', 'source': 'pots',
                'after': 'Obj_Rando_Item_BombBag_Small', 'before': 'Obj_Rupee_Green',
                'patches': [{'resource': 'map', 'path': ['Actors', 0, 'Dynamic', 'Drop__DropActor']}]}],
                'matches': {}}
        return plan, maps

    def test_shuffled_source_keeps_its_map_entry_but_for_its_drop(self):
        """No Presence and no vanilla copy: the game remembers a broken source by its
        hash until the scene changes, as for the vanilla one."""
        for explicit in (True, False):
            with self.subTest(explicit=explicit):
                plan, maps = self.fixtures(explicit=explicit)
                actor = maps['map']['root']['Actors'][0]
                actor['Links'] = [{'Name': 'Cut', 'Src': actor['Hash'], 'Dst': byml_codec.U64(2**63+3)}]
                actor['Phive'] = {'Placement': {'ID': actor['Hash']}}
                maps['map']['raw'] = byml_codec.dump({'root': maps['map']['root'], 'endian': '<', 'version': 7})
                records = prepare_repeatables(plan, maps)
                # With the source's vanilla drop, which the pickup hands over to once collected.
                self.assertEqual(records[0]['variants'], [{'resource': 'map', 'index': 0, 'native_once': False,
                                                           'source': 'Obj_Pot_A_01', 'drop_table': 'original-table',
                                                           'drop_actor': 'Obj_Rupee_Green' if explicit else None}])
                patched = copy.deepcopy(maps['map']['root'])
                patched['Actors'][0]['Dynamic']['Drop__DropActor'] = records[0]['actor']
                raw_maps = {'map': byml_codec.dump({'root': patched, 'endian': '<', 'version': 7})}
                self.assertEqual(patch_repeatable_sources(records, maps, raw_maps), [])
                result = byml_codec.load(raw_maps['map'])['root']['Actors']
                self.assertEqual(len(result), 1)
                self.assertNotIn('Presence', result[0])
                self.assertEqual(result[0]['Dynamic']['Drop__DropActor'], records[0]['actor'])
                expected = copy.deepcopy(maps['map']['root']['Actors'][0])
                expected['Dynamic']['Drop__DropActor'] = records[0]['actor']
                self.assertEqual(result[0], expected)
                self.assertEqual(plan['placements'][0]['reward_actor'], 'Obj_Rando_Item_BombBag_Small')

    def test_minor_rewards_use_the_short_get(self):
        from oot_rando.patching.repeatable_adapter import LARGE_GET_TYPE, MEDIUM_GET_TYPE, get_type
        from oot_rando.patching.soul_adapter import murmur3
        self.assertEqual((LARGE_GET_TYPE, MEDIUM_GET_TYPE), (murmur3('Large'), murmur3('Medium')))
        # Their native pickup (no GetType): Medium still posed (Discord 15/11, 0.6.1).
        for actor in ('TBox_Rupee_Green', 'TBox_Rupee_Gold', 'TBox_ArrowBundle_Large', 'TBox_DekuNutBundle',
                      'Item_BombBundle_Small', 'Item_DekuStickBundle_Small', 'Obj_Heart', 'Tbox_MagicJar_Large'):
            self.assertIsNone(get_type(actor), actor)
        self.assertEqual(get_type('Item_BombchuBundle_Small'), MEDIUM_GET_TYPE)   # Large natively
        for actor in ('Item_Hookshot', 'Obj_Heart_Piece', 'Obj_Heart_Container', 'Item_Token_Gold',
                      'Item_Soul_Keese', 'TBox_Shield_Deku'):
            self.assertEqual(get_type(actor), LARGE_GET_TYPE, actor)

    def test_minor_rewards_keep_the_native_pickup_window(self):
        # Discord 17/11: every pot rupee showed "You got a Green Rupee!".
        from oot_rando.patching.repeatable_adapter import LARGE_GET_TYPE, MEDIUM_GET_TYPE, pickup_pouch_settings
        for actor in ('TBox_Rupee_Green', 'Item_BombBundle_Small', 'Obj_Heart'):
            self.assertEqual(pickup_pouch_settings(actor), {'PlayGetEventManyTimes': False,
                                                            'IsAutoSaveAfterPlayGet': True}, actor)
        self.assertEqual(pickup_pouch_settings('Item_BombchuBundle_Large')['GetType'], MEDIUM_GET_TYPE)
        key = pickup_pouch_settings('Item_Hookshot')
        self.assertEqual((key['PlayGetEventManyTimes'], key['GetType']), (True, LARGE_GET_TYPE))

    def test_native_once_pot_keeps_presence_without_a_second_source(self):
        presence = {'FlagName': 'IceCavern_Room07_RedRupeePot_IsCrushed', 'IsNegation': True, 'IsCheckLazy': True}
        plan, maps = self.fixtures(presence)
        records = prepare_repeatables(plan, maps)
        self.assertTrue(records[0]['variants'][0]['native_once'])
        raw_maps = {}
        self.assertEqual(patch_repeatable_sources(records, maps, raw_maps), [])
        self.assertEqual(maps['map']['root']['Actors'][0]['Presence'], presence)

    def test_saved_bool_is_the_only_save_data_added(self):
        plan, maps = self.fixtures()
        records = prepare_repeatables(plan, maps)
        schema = {'Data': {'Bool': [{'Hash': byml_codec.U32(123), 'DefaultValue': False,
                    'SaveFileIndex': 0, 'ResetTypeValue': 8}],
                    'Bool64bitKey': [{'Hash': byml_codec.U64(98765432123456789),
                    'SaveFileIndex': 0, 'ResetTypeValue': 88}]},
                  'MetaData': {'SaveDataSize': [100], 'SaveDataOffsetPos': [80],
                               'AllDataSaveSize': 100, 'AllDataSaveOffset': 80}}
        raw = byml_codec.dump({'root': schema, 'endian': '<', 'version': 7})
        after, report = register_repeatable_flags(raw, records)
        result = byml_codec.load(after)['root']
        self.assertEqual(result['MetaData']['SaveDataSize'], [108])
        self.assertEqual(result['MetaData']['SaveDataOffsetPos'], [88])
        self.assertEqual(result['MetaData']['AllDataSaveOffset'], 88)
        self.assertEqual(report['saved_bytes_added'], 8)
        self.assertEqual(len(result['Data']['Bool']), 2)
        # The source's own broken-state key is the vanilla one, untouched.
        self.assertEqual(result['Data']['Bool64bitKey'], schema['Data']['Bool64bitKey'])
        with self.assertRaisesRegex(ValueError, '(?i)collision'):
            register_repeatable_flags(after, records)

    def test_shuffled_shop_item_gets_its_own_once_actor(self):
        shelf = {'id': 'Market#shop#Shop_Bottle_Fish#3', 'source': 'shop', 'after': 'Shop_Rando_Item_Hookshot',
                 'before': 'Shop_Bottle_Fish', 'patches': [{'resource': 'map', 'path': ['Actors', 0, 'Gyaml']}]}
        refill = {'id': 'Market#shop#Shop_ArrowBundle_01#0', 'source': 'shop', 'after': 'Shop_DekuNutBundle_01',
                  'before': 'Shop_ArrowBundle_01', 'patches': [{'resource': 'map', 'path': ['Actors', 1, 'Gyaml']}]}
        plan = {'placements': [shelf, refill], 'matches': {shelf['id']: {}}}
        records = prepare_repeatables(plan, {})
        self.assertEqual(len(records), 1)            # a native refill stays as it is
        record = records[0]
        self.assertEqual(record['kind'], 'shop')
        self.assertTrue(record['actor'].startswith('Shop_RandoOnce_'))
        self.assertEqual((record['canonical'], record['original_reward_actor']), ('Item_Hookshot', 'Shop_Rando_Item_Hookshot'))
        self.assertEqual(record['variants'], [])     # the shelf keeps its Presence: none added
        self.assertEqual(shelf['after'], record['actor'])
        self.assertEqual(plan['matches'][shelf['id']]['first_collect_flag'], record['flag'])
        self.assertEqual([(s['resource'], s['index'], s['shelf']) for s in record['shelves']],
                         [('map', 0, 'Shop_Bottle_Fish')])
        seller = {'Gyaml': 'Npc_Shop', 'Hash': 7, 'Links': [{'Dst': 100, 'Name': 'ForSale', 'Src': 7}]}
        actors = [{'Gyaml': 'Shop_Bottle_Fish', 'Hash': 100, 'Dynamic': {'ShopItemIndex': 3},
                   'Translate': [1.0, 2.0, 3.0], 'Rotate': [0.0, math.pi / 2, 0.0], 'SRTHash': 9},
                  {'Gyaml': 'Shop_ArrowBundle_01', 'Hash': 101}, seller]
        maps = {'map': {'raw': byml_codec.dump({'endian': '<', 'version': 7, 'root': {'Actors': actors}}),
                        'root': {'Actors': actors}}}
        self.assertEqual(shop_stock_edits(records, maps), {'Npc_Shop': {3: 'Shop_Bottle_Fish'}})
        output = {}
        self.assertEqual(patch_repeatable_sources(records, maps, output), ['map'])
        result = byml_codec.load(output['map'])['root']['Actors']
        board = result[-1]
        self.assertEqual(board['Gyaml'], 'Shop_Board_SoldOut')
        self.assertEqual(int(board['Hash']), record['shelves'][0]['board_hash'])
        self.assertAlmostEqual(board['Translate'][0], 1.0 - 0.25)   # behind the shelf
        self.assertAlmostEqual(board['Translate'][2], 3.0)
        self.assertEqual(board['SRTHash'], 9)
        self.assertEqual([(int(l['Dst']), l['Name']) for l in result[0]['Links']],
                         [(record['shelves'][0]['board_hash'], 'Reference')])

    def test_native_sold_out_board_is_not_doubled(self):
        actors = [{'Gyaml': 'Shop_DekuStick', 'Hash': 1, 'Translate': [0.0, 0.0, 0.0],
                   'Links': [{'Dst': 2, 'Name': 'Reference', 'Src': 1}]},
                  {'Gyaml': 'Shop_Board_SoldOut', 'Hash': 2}]
        self.assertIsNone(add_sold_out_board(actors, 0, 3))
        self.assertEqual(len(actors), 2)

    def test_sold_out_board_stays_on_the_shelf_under_a_raised_item(self):
        # A shelf whose item was raised off the board (item_forms.ground_lift, 04/12).
        actors = [{'Gyaml': 'Shop_Rando_Item_Medal_Light', 'Hash': 1, 'Translate': [0.0, 2.193, 0.0]}]
        board = add_sold_out_board(actors, 0, 5, y=2.0)
        self.assertEqual(board['Translate'][1], 2.0)
        self.assertEqual(add_sold_out_board([dict(actors[0], Links=[])], 0, 6)['Translate'][1], 2.193)

    def test_shop_goods_of_shuffled_slots_are_sold_once(self):
        def good(actor):
            return {'Actor': f'Work/Actor/{actor}.engine__actor__ActorParam.gyml', 'StockNum': -1}
        param = {'GoodsList': [good('Shop_Heart'), good('Shop_DekuStick'), good('Shop_DekuNutBundle_01')]}
        pack = byml_codec.build_sarc({
            'Component/ShopParam/Npc.game__component__ShopParam.bgyml':
                byml_codec.dump({'endian': '<', 'version': 7, 'root': param}),
            'Actor/Npc.engine__actor__ActorParam.bgyml': b'other'})
        raw, changed = limit_shop_stock(pack, {1: 'Shop_DekuStick'})
        self.assertEqual(changed, [1])
        files = sarc(raw)
        goods = byml_codec.load(files['Component/ShopParam/Npc.game__component__ShopParam.bgyml'])['root']['GoodsList']
        self.assertEqual([g['StockNum'] for g in goods], [-1, 1, -1])
        self.assertEqual(files['Actor/Npc.engine__actor__ActorParam.bgyml'], b'other')
        with self.assertRaisesRegex(ValueError, 'not found'):
            limit_shop_stock(pack, {2: 'Shop_DekuStick'})   # another shelf in that slot

    def test_uncombinable_presence_fails_instead_of_bypassing_original_requirement(self):
        plan, maps = self.fixtures({'FlagName': 'QuestGate', 'IsNegation': False})
        with self.assertRaisesRegex(ValueError, 'Conditional presence'):
            prepare_repeatables(plan, maps)

    def test_collected_pickup_gets_the_source_vanilla_drop(self):
        from oot_rando.patching.repeatable_adapter import (ACTOR_DROP_TYPE, DROP_BLACKBOARD, RUPEE_DROP_TYPE,
                                                           vanilla_drop_files)

        def doc(root):
            return byml_codec.dump({'endian': '<', 'version': 7, 'root': root})
        default = 'Component/DropParam/Default.game__component__DropParam.bgyml'
        pot = {'Actor/Obj_Pot_A_01.engine__actor__ActorParam.bgyml': doc(
                   {'Components': {'DropRef': '?Component/DropParam/Supply.game__component__DropParam.bgyml'}}),
               'Component/DropParam/Supply.game__component__DropParam.bgyml': doc(
                   {'$parent': 'Work/Component/DropParam/Default.game__component__DropParam.gyml',
                    'DropTableResourceList': ['Work/Drop/DropTable/Supply.game__drop__DropTable.gyml']}),
               default: doc({'BlackboardTableRef': 'Work/' + DROP_BLACKBOARD[:-len('.bgyml')] + '.gyml'}),
               'Drop/DropTable/Supply.game__drop__DropTable.bgyml': doc(
                   {'DropTableName': '', 'SubTableList': ['Work/Drop/DropSubTable/Supply.game__drop__DropSubTable.gyml']}),
               'Drop/DropSubTable/Supply.game__drop__DropSubTable.bgyml': doc({'Items': []}),
               DROP_BLACKBOARD: doc({}), 'Other.bgyml': doc({})}

        def record(**vanilla):
            return {'variants': [{'resource': 'map', 'index': 0, 'native_once': False, 'source': 'Obj_Pot_A_01',
                                  'drop_actor': None, 'drop_table': None, **vanilla}]}
        # No drop of its own in the map: the source's lottery, copied from its pack.
        files, ref = vanilla_drop_files(record(), {'Obj_Pot_A_01': pot}.get)
        self.assertEqual(ref, '?Component/DropParam/Supply.game__component__DropParam.bgyml')
        self.assertEqual(files, {k: v for k, v in pot.items() if not k.startswith(('Actor/', 'Other'))})
        # A drop named by the map: a table of that one actor, of its kind.
        for actor, kind in (('Obj_Rupee_Green', RUPEE_DROP_TYPE), ('Obj_Heart', ACTOR_DROP_TYPE)):
            files, ref = vanilla_drop_files(record(drop_actor=actor), {'Obj_Pot_A_01': pot}.get)
            param = byml_codec.load(files[ref[1:]])['root']
            self.assertEqual(param['$parent'], 'Work/Component/DropParam/Default.game__component__DropParam.gyml')
            table = byml_codec.load(files[param['DropTableResourceList'][0][len('Work/'):-len('.gyml')] + '.bgyml'])
            sub = table['root']['SubTableList'][0]
            item, = byml_codec.load(files[sub[len('Work/'):-len('.gyml')] + '.bgyml'])['root']['Items']
            self.assertEqual((table['root']['DropTableName'], item['DropActorName'], item['DropCreateCount'],
                              item['DropProbability'], item['Type']),
                             ('', f'Work/Actor/{actor}.engine__actor__ActorParam.gyml', 1, 100, kind))
            self.assertIn(default, files)
            self.assertIn(DROP_BLACKBOARD, files)
        # A named table ("None" drops nothing), an unknown source: the pickup deletes itself.
        self.assertEqual(vanilla_drop_files(record(drop_table='None'), {'Obj_Pot_A_01': pot}.get), ({}, None))
        self.assertEqual(vanilla_drop_files(record(), {}.get), ({}, None))
        self.assertEqual(vanilla_drop_files({'variants': []}, {'Obj_Pot_A_01': pot}.get), ({}, None))


@unittest.skipUnless(os.environ.get('OOT_NUP'), 'OOT_NUP absent')
class LocalGraphTests(unittest.TestCase):
    def test_shop_item_ai_sets_and_reads_its_own_sold_out_flag(self):
        import ainb
        from oot_rando.formats.inspect_nup import Nup
        from oot_rando.formats.inspect_resources import dictionaries
        from oot_rando.game.world_maps import effective_members
        from oot_rando.patching.repeatable_adapter import (SHOP_AI_MEMBER, SHOP_EVENT_MEMBER, EVENT_PACK,
                                                          as_command, instrument_shop_ai, _refers)
        nup = Nup(os.environ['OOT_NUP'])
        try:
            dic, members = dictionaries(nup), effective_members(nup)
            raw = sarc(decompress(nup.read(members['Pack/Actor/Shop_ArrowBundle_01.pack.zs']), dic))[SHOP_AI_MEMBER]
            shop_event = sarc(decompress(nup.read(members[EVENT_PACK]), dic))[SHOP_EVENT_MEMBER]
        finally:
            nup.stream.close()
        before = ainb.AINB.from_binary(raw).as_dict()
        after = ainb.AINB.from_binary(instrument_shop_ai(raw, 'Rando.Check.test', 'Shop_RandoOnce_test.root', shop_event)).as_dict()
        self.assertEqual(before['Commands'], after['Commands'])
        nodes = {n['Node Index']: n for n in after['Nodes']}
        self.assertNotIn('OneShotGenericDeleteThisActor', {n['Name'] for n in nodes.values()},
                         'Bought shelves must remain as navigation slots after re-entry')
        setter, query, native = after['Nodes'][len(before['Nodes']):len(before['Nodes']) + 3]
        self.assertEqual((setter['Name'], query['Name']),
                         ('OneShotSetNonStructGameDataBool', 'QueryGetNonStructGameDataBool'))
        visibility = next(n for n in after['Nodes'] if n['Node Type'] == 'Element_BoolSelector'
                          and _refers(n.get('Parameters'), query['Node Index']))
        self.assertEqual({p['Name']: p['Node Index'] for p in visibility['Plugs']['Child']}['True'], native['Node Index'])
        # Bought: retain the navigation slot, restoring its native sold counter on re-entry.
        sold_out = next(n['Node Index'] for n in after['Nodes'] if n['Name'] == 'QueryShopItemIsSoldOut')
        self.assertEqual(native['Queries'], [sold_out])
        branches = {p['Name']: nodes[p['Node Index']] for p in native['Plugs']['Child']}
        self.assertEqual(branches['True']['Name'], 'OneShotGameModelControllerSetVisible')
        self.assertIs(branches['True']['Parameters']['Inputs']['Bool'][0]['Default Value'], False)
        sequence = branches['False']
        self.assertEqual(sequence['Node Type'], 'Element_Sequential')
        restore, hidden = [nodes[p['Node Index']] for p in sequence['Plugs']['Child']]
        self.assertEqual(hidden['Node Index'], branches['True']['Node Index'])
        self.assertEqual(restore['Name'], 'OneShotAddGameDataInt')
        self.assertEqual(next(p['Default Value'] for p in restore['Parameters']['Inputs']['Int']
                              if p['Name'] == 'Value'), 1)
        # Resolve the real native counter address: Shop_SoldNum.<ForSale seller>.<own slot>.
        def input_node(node, kind, name):
            return nodes[next(p['Node Index'] for p in node['Parameters']['Inputs'][kind] if p['Name'] == name)]
        stock = input_node(restore, 'Pointer', 'ParentStruct')
        shop = input_node(stock, 'String', 'GameDataName')
        self.assertEqual(input_node(shop, 'Pointer', 'Actor')['Name'], 'QueryActorGetReferenceLinkSrcActor')
        root = input_node(stock, 'Pointer', 'ParentStruct')
        self.assertEqual(root['Parameters']['Inputs']['String'][0]['Default Value'], 'Shop_SoldNum')
        slot = input_node(restore, 'String', 'GameDataName')
        self.assertEqual(input_node(slot, 'Int', 'S32')['Name'], 'QueryBlackboardGetS32')
        # Replay the emitted visibility graph, including its counter-address queries.
        # After leaving, all native counters are zero again, but saved checks remain.
        counters = {}
        seller, shelf_slot, bought = 'KokiriShop', 0, False
        visible = True
        increments = []

        def value(node, kind, name):
            param = next(p for p in node['Parameters']['Inputs'][kind] if p['Name'] == name)
            return evaluate(nodes[param['Node Index']]) if param.get('Node Index', -1) >= 0 else param['Default Value']

        def evaluate(node):
            nonlocal visible
            name = node['Name']
            if name == 'QueryGetNonStructGameDataBool':
                return bought
            if name == 'QueryActorGetReferenceLinkSrcActor':
                return seller
            if name == 'QueryBlackboardGetS32':
                return shelf_slot
            if name == 'QueryGenericGetActorName':
                return value(node, 'Pointer', 'Actor')
            if name == 'QueryGetNonStructGameDataStruct':
                return (value(node, 'String', 'GameDataFullName'),)
            if name == 'QueryGetGameDataStruct':
                return value(node, 'Pointer', 'ParentStruct') + (value(node, 'String', 'GameDataName'),)
            if name == 'QueryFormatStringFromInt':
                return value(node, 'String', 'Formatter') % value(node, 'Int', 'S32')
            if name == 'QueryShopItemIsSoldOut':
                return counters.get(('Shop_SoldNum', seller, str(shelf_slot)), 0) >= 1
            if name == 'OneShotAddGameDataInt':
                key = value(node, 'Pointer', 'ParentStruct') + (value(node, 'String', 'GameDataName'),)
                counters[key] = counters.get(key, 0) + value(node, 'Int', 'Value')
                increments.append(key)
            elif name == 'OneShotGameModelControllerSetVisible':
                visible = value(node, 'Bool', 'IsVisible')
            elif node['Node Type'] == 'Element_BoolSelector':
                branch = 'True' if value(node, 'Bool', 'Input') else 'False'
                child, = [p for p in node['Plugs']['Child'] if p['Name'] == branch]
                evaluate(nodes[child['Node Index']])
            elif node['Node Type'] == 'Element_Sequential':
                for child in node['Plugs']['Child']:
                    evaluate(nodes[child['Node Index']])
            else:
                self.fail('Unexpected navigation branch: ' + name)

        for seller in ('KokiriShop', 'MarketShop'):
            for shelf_slot in range(8):
                bought = shelf_slot in (0, 1)  # adjacent bought slots, all other slots still for sale
                for _ in range(3):
                    evaluate(visibility)
                    self.assertEqual(visible, not bought)
                self.assertEqual(counters.get(('Shop_SoldNum', seller, str(shelf_slot)), 0), int(bought))
        self.assertEqual(len(increments), 4)  # one restoration per bought slot, never every frame
        # Already sold during this visit: no restoration or duplicate increments.
        shelf_slot, bought = 0, True
        evaluate(visibility)
        self.assertEqual(len(increments), 4)
        # Another visit resets native stock again, and repairs just this shelf.
        counters.clear()
        evaluate(visibility)
        self.assertEqual(counters, {('Shop_SoldNum', 'MarketShop', '0'): 1})
        self.assertFalse(visible)
        put = next(n['Node Index'] for n in after['Nodes'] if n['Name'] == 'ExecuteShopItemPutInPouch')
        put_parent = next(n for n in after['Nodes'] if any(p['Node Index'] == put for p in n['Plugs'].get('Child', [])))
        self.assertNotIn(visibility['Node Index'], [p['Node Index'] for p in put_parent['Plugs']['Child']])
        for node in (setter, query):
            self.assertEqual(node['Parameters']['Inputs']['String'][0]['Default Value'], 'Rando.Check.test')
        parents = [n for n in after['Nodes'] if any(p['Node Index'] == setter['Node Index']
                                                     for p in n['Plugs'].get('Child', []))]
        steps = {(nodes[p['Node Index']]['Name'], as_command(nodes[p['Node Index']]))
                 for parent in parents for p in parent['Plugs']['Child']}
        self.assertEqual(len(parents), 2)   # bought with a get demo, or put in the pouch
        self.assertIn(('ExecuteASPlay', 'Rotate_GetDemo'), steps)
        self.assertIn(('ExecuteShopItemPutInPouch', None), steps)
        readers = [i for i, n in nodes.items() if _refers(n.get('Parameters'), query['Node Index'])]
        self.assertEqual(len(readers), 2)   # model visibility and sold out message
        self.assertEqual([i for i, n in nodes.items() if i != sold_out and _refers(n.get('Parameters'), sold_out)],
                         [native['Node Index']])

    def test_native_pickup_graph_adds_flag_after_pouch_action_and_preserves_commands(self):
        import ainb
        from oot_rando.formats.inspect_nup import Nup
        from oot_rando.formats.inspect_resources import dictionaries
        from oot_rando.game.world_maps import effective_members
        nup = Nup(os.environ['OOT_NUP'])
        try:
            dic = dictionaries(nup)
            members = effective_members(nup)
            pack = sarc(decompress(nup.read(members['Pack/AI.Global.Product.111.pack.zs']), dic))
            raw = pack['AI/PouchContent.event.root.ainb']
            before = ainb.AINB.from_binary(raw).as_dict()
            after = ainb.AINB.from_binary(instrument_pickup_event(raw, 'Rando.Check.test', 'RandoOnce_test.event.root')).as_dict()
            self.assertEqual(before['Commands'], after['Commands'])
            self.assertEqual(len(after['Nodes']), len(before['Nodes']) + 4)
            seq, setter = after['Nodes'][len(before['Nodes']):len(before['Nodes']) + 2]
            self.assertEqual(after['Nodes'][seq['Plugs']['Child'][0]['Node Index']]['Name'], 'OneShotPouchContentPushToPouchOwnInEvent')
            self.assertEqual(seq['Plugs']['Child'][1]['Node Index'], setter['Node Index'])
            self.assertEqual(setter['Parameters']['Inputs']['String'][0]['Default Value'], 'Rando.Check.test')
            guarded = ainb.AINB.from_binary(instrument_pickup_event(raw, 'Rando.Check.test',
                       'RandoOnce_test.event.root', 'Item_BombBag_Small')).as_dict()
            sequence, saved, can_add, selector = guarded['Nodes'][len(before['Nodes']):len(before['Nodes']) + 4]
            self.assertEqual(can_add['Name'], 'QueryPouchMgrIsEnablePushToPouch')
            self.assertEqual(can_add['Parameters']['Inputs']['String'][0]['Default Value'], 'Item_BombBag_Small')
            branches = {x['Name']: x['Node Index'] for x in selector['Plugs']['Child']}
            self.assertEqual(branches['True'], sequence['Node Index'])
            self.assertEqual(guarded['Nodes'][branches['False']]['Name'], 'OneshotDoNothing')
            self.assertEqual(sequence['Plugs']['Child'][1]['Node Index'], saved['Node Index'])
            flag_query, flag_selector = guarded['Nodes'][-2:]
            self.assertEqual(flag_query['Name'], 'QueryGetNonStructGameDataBool')
            self.assertEqual(flag_query['Parameters']['Inputs']['String'][0]['Default Value'], 'Rando.Check.test')
            flag_branches = {p['Name']: p['Node Index'] for p in flag_selector['Plugs']['Child']}
            self.assertEqual(guarded['Nodes'][flag_branches['True']]['Name'], 'OneshotDoNothing')
            self.assertEqual(flag_branches['False'], selector['Node Index'])
            original_push = sequence['Plugs']['Child'][0]['Node Index']
            incoming = [p['Node Index'] for n in guarded['Nodes'][:len(before['Nodes'])]
                        for p in n.get('Plugs', {}).get('Child', []) if p['Node Index'] == original_push]
            self.assertEqual(incoming, [])
            # A minor reward's drop sets the flag when it spawns: its get event (the first
            # one of its kind ever) must still put the item in the pouch.
            unguarded = instrument_pickup_event(raw, 'Rando.Check.test', 'RandoOnce_test.event.root',
                                                'TBox_Rupee_Red', skip_if_collected=False)
            minor = ainb.AINB.from_binary(unguarded).as_dict()
            self.assertEqual(minor['Commands'], before['Commands'])
            sequence, saved, can_add, selector = minor['Nodes'][len(before['Nodes']):]
            self.assertEqual((can_add['Name'], saved['Name']),
                             ('QueryPouchMgrIsEnablePushToPouch', 'OneShotSetNonStructGameDataBool'))
            self.assertEqual(_flag_nodes(unguarded, 'QueryGetNonStructGameDataBool', 'Rando.Check.test'), [])
            push_parents = {n['Node Index'] for n in minor['Nodes'][:len(before['Nodes'])]
                            for p in n.get('Plugs', {}).get('Child', []) if p['Node Index'] == selector['Node Index']}
            self.assertTrue(push_parents)

        finally:
            nup.stream.close()

    def test_repeatable_pickups_fall_like_native_drops(self):
        """Pots, trees, rocks...: the first-collection pickup is built on a falling drop."""
        from oot_rando.formats.inspect_nup import Nup
        from oot_rando.formats.inspect_resources import dictionaries
        from oot_rando.game.item_forms import DROP_TEMPLATE, resolve_components
        from oot_rando.game.world_maps import effective_members
        from oot_rando.patching.repeatable_adapter import build_repeatable_packs
        from oot_rando.patching.soul_adapter import RSDB_FILES
        nup = Nup(os.environ['OOT_NUP'])
        try:
            dic, members = dictionaries(nup), effective_members(nup)

            def read_raw(path):
                return decompress(nup.read(members[path]), dic)

            def read_pack(actor):
                path = f'Pack/Actor/{actor}.pack.zs'
                return sarc(read_raw(path)) if path in members else None

            tables = {name: byml_codec.load(read_raw(path))['root'] for name, path in RSDB_FILES.items()}
            # Sources: a tree and a pot without a drop of their own (their pack's lottery), a
            # rock dropping a green rupee, and a crate of unknown vanilla drop.
            vanilla = {'trees': ('Obj_Tree_A_01', None), 'pots': ('Obj_Pot_A_01', None),
                       'rocks': ('Obj_BrokenRock_A_01', 'Obj_Rupee_Green')}
            records = [{'id': f'zone#{source}#{i}', 'actor': f'Obj_RandoOnce_{i:016x}', 'canonical': canonical,
                        'kind': 'pickup', 'flag': f'Rando.Check.{i:016x}',
                        'event_filename': f'RandoOnce_{i:016x}.event.root',
                        'variants': [{'resource': 'map', 'index': i, 'native_once': False, 'source': vanilla[source][0],
                                      'drop_actor': vanilla[source][1], 'drop_table': None}]
                        if source in vanilla else []}
                       for i, (source, canonical) in enumerate((('trees', 'Item_Hookshot'), ('pots', 'TBox_Rupee_Red'),
                                                                ('crates', 'Item_Dungeon_SmallKey'),
                                                                ('rocks', 'TBox_ArrowBundle_Small')))]
            new = build_repeatable_packs(records, read_pack, read_raw, tables)
            source_drops = {name: resolve_components(read_pack(name), name, byml_codec)['DropRef']
                            for name in ('Obj_Tree_A_01', 'Obj_Pot_A_01')}
            rupee = resolve_components(read_pack('Obj_Rupee_Green'), 'Obj_Rupee_Green', byml_codec)
            nut = resolve_components(read_pack(DROP_TEMPLATE), DROP_TEMPLATE, byml_codec)
        finally:
            nup.stream.close()
        for record in records:
            actor = record['actor']
            with self.subTest(canonical=record['canonical']):
                raw, template = new[f'Pack/Actor/{actor}.pack.zs']
                self.assertEqual(template, f'Pack/Actor/{DROP_TEMPLATE}.pack.zs')
                files = sarc(raw)
                components = resolve_components(files, actor, byml_codec)
                for key in ('BlackboardRef', 'DeathRef', 'AttentionSenderRef'):
                    self.assertEqual(components[key], rupee[key], key)
                self.assertEqual(components['PhysicsRef'], nut['PhysicsRef'])
                self.assertNotIn('GameLifeConditionRef', components)
                # The first-collection event and pouch settings stay the pickup's own.
                event = byml_codec.load(files[components['EventPerformerRef'][1:]])['root']
                self.assertEqual(event['EventUniqueAin'], f'Work/AI/Root/Event/{record["event_filename"]}.ain')
                self.assertIn(f'AI/{record["event_filename"]}.ainb', files)
                pouch = byml_codec.load(files[components['PouchContentRef'][1:]])['root']
                from oot_rando.patching.repeatable_adapter import is_minor_reward
                # Minor rewards: the get window only for the first item of its kind ever got.
                self.assertIs(pouch['PlayGetEventManyTimes'], not is_minor_reward(record['canonical']))
                self.assertEqual(pouch['PouchActor'], f'Work/Actor/{record["canonical"]}.engine__actor__ActorParam.gyml')
                for rows in tables.values():
                    self.assertEqual(sum(1 for row in rows if row['__RowId'] == actor), 1)
                # Its own drop AI: deleted on spawn once the check is collected.
                info = byml_codec.load(files[components['AIInfoRef'][1:]])['root']
                self.assertEqual(info['RootAIRef'], f'Work/AI/Root/{actor}.root.ain')
                self.assertIn(f'AI/{actor}.root.ainb', files)
                # Who records the check: the drop when it spawns (minor reward, no get
                # event after the first of its kind), else the get event after the push.
                minor = is_minor_reward(record['canonical'])
                drop_setters = _flag_nodes(files[f'AI/{actor}.root.ainb'], 'OneShotSetNonStructGameDataBool',
                                           record['flag'])
                self.assertEqual(len(drop_setters), 1 if minor else 0)
                event_guards = _flag_nodes(files[f'AI/{record["event_filename"]}.ainb'],
                                           'QueryGetNonStructGameDataBool', record['flag'])
                self.assertEqual(len(event_guards), 0 if minor else 1)
                # Once collected: the source's vanilla drop, where it is known.
                names = [n['Name'] for n in _nodes(files[f'AI/{actor}.root.ainb'])]
                if record['variants']:
                    self.assertIn('DropRef', components)
                    self.assertEqual(names.count('OneShotDropReserveDropItemCreate'), 1)
                    self.assertNotIn('OneShotGenericDeleteThisActor', names)
                    param = components['DropRef'][1:]
                    self.assertIn(param, files)
                    if record['variants'][0]['drop_actor'] is None:   # the source's own drop component
                        self.assertEqual(components['DropRef'], source_drops[record['variants'][0]['source']])
                else:
                    self.assertNotIn('DropRef', components)
                    self.assertEqual(names.count('OneShotGenericDeleteThisActor'), 1)

    def test_respawned_drop_deletes_itself_once_collected(self):
        import ainb
        from oot_rando.formats.inspect_nup import Nup
        from oot_rando.formats.inspect_resources import dictionaries
        from oot_rando.game.world_maps import effective_members
        from oot_rando.patching.repeatable_adapter import (DROP_AI_MEMBER, EVENT_MEMBER, EVENT_PACK,
                                                           instrument_drop_ai)
        nup = Nup(os.environ['OOT_NUP'])
        try:
            dic, members = dictionaries(nup), effective_members(nup)
            pack = sarc(decompress(nup.read(members[EVENT_PACK]), dic))
        finally:
            nup.stream.close()
        raw = pack[DROP_AI_MEMBER]
        before = ainb.AINB.from_binary(raw).as_dict()
        after = ainb.AINB.from_binary(instrument_drop_ai(raw, 'Rando.Check.test', 'Obj_RandoOnce_test.root',
                                                         pack[EVENT_MEMBER])).as_dict()
        self.assertEqual(before['Commands'], after['Commands'])
        self.assertEqual(after['Filename'], 'Obj_RandoOnce_test.root')
        # Every native node is kept as it was, but for the start-up sequence's first step.
        count = len(before['Nodes'])
        query, delete, keep, selector = after['Nodes'][count:]
        changed = [i for i in range(count) if before['Nodes'][i] != after['Nodes'][i]]
        self.assertEqual(len(changed), 1)
        start = after['Nodes'][changed[0]]
        self.assertEqual(start['Node Type'], 'Element_Sequential')
        self.assertEqual(start['Plugs']['Child'][0]['Node Index'], selector['Node Index'])
        self.assertEqual(start['Plugs']['Child'][1:], before['Nodes'][changed[0]]['Plugs']['Child'])
        root = after['Nodes'][after['Commands'][0]['Root Node Index']]
        self.assertIn(start['Node Index'], [p['Node Index'] for p in root['Plugs']['Child']])
        self.assertEqual(query['Name'], 'QueryGetNonStructGameDataBool')
        self.assertEqual(query['Parameters']['Inputs']['String'][0]['Default Value'], 'Rando.Check.test')
        self.assertIs({p['Name']: p['Default Value'] for p in query['Properties']['Bool']}['OutputOnlyOnEnter'], True)
        self.assertEqual(selector['Queries'], [query['Node Index']])
        branches = {p['Name']: p['Node Index'] for p in selector['Plugs']['Child']}
        self.assertEqual(branches, {'True': delete['Node Index'], 'False': keep['Node Index']})
        self.assertEqual(delete['Name'], 'OneShotGenericDeleteThisActor')
        self.assertIs({p['Name']: p['Default Value'] for p in delete['Properties']['Bool']}['IsFade'], False)
        self.assertEqual(keep['Name'], 'OneshotDoNothing')

    def test_collected_drop_hands_over_to_the_vanilla_drop(self):
        """Once its check is collected, the pickup reserves its own drop (the source's
        vanilla one) and requests its death, as the Poe's lantern does."""
        import ainb
        from oot_rando.formats.inspect_nup import Nup
        from oot_rando.formats.inspect_resources import dictionaries
        from oot_rando.game.world_maps import effective_members
        from oot_rando.patching.repeatable_adapter import (DROP_AI_MEMBER, EVENT_MEMBER, EVENT_PACK,
                                                           HANDOVER_AI_MEMBER, instrument_drop_ai)
        nup = Nup(os.environ['OOT_NUP'])
        try:
            dic, members = dictionaries(nup), effective_members(nup)
            pack = sarc(decompress(nup.read(members[EVENT_PACK]), dic))
        finally:
            nup.stream.close()
        raw = pack[DROP_AI_MEMBER]
        before = ainb.AINB.from_binary(raw).as_dict()
        after = ainb.AINB.from_binary(instrument_drop_ai(raw, 'Rando.Check.test', 'Obj_RandoOnce_test.root',
                                                         pack[EVENT_MEMBER],
                                                         restore_raw=pack[HANDOVER_AI_MEMBER])).as_dict()
        self.assertEqual(before['Commands'], after['Commands'])
        count = len(before['Nodes'])
        query, vanilla, keep, selector, reserve, death = after['Nodes'][count:]
        self.assertEqual(len([i for i in range(count) if before['Nodes'][i] != after['Nodes'][i]]), 1)
        branches = {p['Name']: p['Node Index'] for p in selector['Plugs']['Child']}
        self.assertEqual(branches, {'True': vanilla['Node Index'], 'False': keep['Node Index']})
        self.assertEqual(vanilla['Node Type'], 'Element_Sequential')
        self.assertEqual([p['Node Index'] for p in vanilla['Plugs']['Child']], [reserve['Node Index'], death['Node Index']])
        self.assertEqual((reserve['Name'], death['Name']), ('OneShotDropReserveDropItemCreate', 'OneShotDeathRequestDeath'))
        self.assertEqual(death['Parameters']['Inputs']['Int'][0]['Default Value'], 10)   # the lantern's reason
        self.assertNotIn('OneShotGenericDeleteThisActor', [n['Name'] for n in after['Nodes']])

    def test_first_pickup_cannot_emit_vanilla_drop_on_collection(self):
        """Replay the emitted startup actions before pickup death or later respawn."""
        from oot_rando.formats.inspect_nup import Nup
        from oot_rando.formats.inspect_resources import dictionaries
        from oot_rando.game.world_maps import effective_members
        from oot_rando.patching.repeatable_adapter import (DROP_AI_MEMBER, EVENT_MEMBER, EVENT_PACK,
                                                           HANDOVER_AI_MEMBER, instrument_drop_ai)
        nup = Nup(os.environ['OOT_NUP'])
        try:
            dic, members = dictionaries(nup), effective_members(nup)
            pack = sarc(decompress(nup.read(members[EVENT_PACK]), dic))
        finally:
            nup.stream.close()
        for minor in (None, 'TBox_Rupee_Red'):
            raw = instrument_drop_ai(pack[DROP_AI_MEMBER], 'Rando.Check.test', 'Obj_RandoOnce_test.root',
                                     pack[EVENT_MEMBER], mark_on_spawn=minor,
                                     restore_raw=pack[HANDOVER_AI_MEMBER])
            nodes = _nodes(raw)
            # Match the native action's schema; only its input is now constant.
            native = next(n for n in _nodes(pack['AI/Enemy_Leever.brain.root.ainb'])
                          if n['Name'] == 'OneShotDropSetDropValid')
            disable, = [n for n in nodes if n['Name'] == native['Name']]
            for key in ('Node Type', 'Flags', 'Attachments', 'Properties', 'XLink Actions'):
                self.assertEqual(disable[key], native[key])
            self.assertEqual(disable['Parameters']['Inputs']['Bool'][0]['Name'],
                             native['Parameters']['Inputs']['Bool'][0]['Name'])
            start = next(n for n in nodes if n['Node Type'] == 'Element_Sequential'
                         and n['Node Index'] < len(_nodes(pack[DROP_AI_MEMBER])))
            for collected, room in ((False, True), (False, False), (True, True)):
                with self.subTest(minor=minor, collected=collected, room=room):
                    state = {'flag': collected, 'valid': True, 'reserved': False, 'dead': False}
                    drops = []

                    def execute(index):
                        node = nodes[index]
                        name = node['Name']
                        if node['Node Type'] == 'Element_Sequential':
                            for plug in node['Plugs']['Child']:
                                execute(plug['Node Index'])
                                if state['dead']:
                                    break
                        elif node['Node Type'] == 'Element_BoolSelector':
                            query = nodes[node['Queries'][0]]
                            if query['Name'] == 'QueryGetNonStructGameDataBool':
                                value = state['flag']
                            elif query['Name'] == 'QueryPouchMgrIsEnablePushToPouch':
                                value = room
                            else:
                                return  # native rotation selector
                            branch = 'True' if value else 'False'
                            execute(next(p['Node Index'] for p in node['Plugs']['Child'] if p['Name'] == branch))
                        elif name == 'OneShotDropSetDropValid':
                            state['valid'] = node['Parameters']['Inputs']['Bool'][0]['Default Value']
                        elif name == 'OneShotSetNonStructGameDataBool':
                            state['flag'] = True
                        elif name == 'OneShotDropReserveDropItemCreate':
                            state['reserved'] = True
                        elif name == 'OneShotDeathRequestDeath':
                            state['dead'] = True
                            if state['valid'] and state['reserved']:
                                drops.append('vanilla')
                        elif name != 'OneshotDoNothing':
                            self.fail('Unexpected startup action: ' + name)

                    execute(start['Node Index'])
                    if not collected:
                        self.assertFalse(state['dead'], 'The shuffled reward must stay collectable')
                        # Normal pickup removal must not use the attached vanilla DropRef.
                        if state['valid']:
                            drops.append('vanilla')
                        self.assertEqual(drops, [], 'Collecting the shuffled reward emits a second, vanilla drop')
                        self.assertEqual(state['flag'], bool(minor and room))
                    else:
                        self.assertEqual(drops, ['vanilla'], 'Later source respawns retain the vanilla refill')

    def test_minor_drop_marks_its_check_on_spawn(self):
        """A minor reward's short pick-up runs no get event: its drop sets the check flag
        when it spawns, after the test that removes an already collected one, if the
        pouch can take the reward then."""
        import ainb
        from oot_rando.formats.inspect_nup import Nup
        from oot_rando.formats.inspect_resources import dictionaries
        from oot_rando.game.world_maps import effective_members
        from oot_rando.patching.repeatable_adapter import (DROP_AI_MEMBER, EVENT_MEMBER, EVENT_PACK,
                                                           instrument_drop_ai)
        nup = Nup(os.environ['OOT_NUP'])
        try:
            dic, members = dictionaries(nup), effective_members(nup)
            pack = sarc(decompress(nup.read(members[EVENT_PACK]), dic))
        finally:
            nup.stream.close()
        raw = pack[DROP_AI_MEMBER]
        before = ainb.AINB.from_binary(raw).as_dict()
        after = ainb.AINB.from_binary(instrument_drop_ai(raw, 'Rando.Check.test', 'Obj_RandoOnce_test.root',
                                                         pack[EVENT_MEMBER], mark_on_spawn='TBox_Rupee_Red')).as_dict()
        self.assertEqual(before['Commands'], after['Commands'])
        count = len(before['Nodes'])
        query, delete, keep, selector, can_add, setter, later, mark = after['Nodes'][count:]
        changed = [i for i in range(count) if before['Nodes'][i] != after['Nodes'][i]]
        self.assertEqual(len(changed), 1)
        start = after['Nodes'][changed[0]]
        self.assertEqual([p['Node Index'] for p in start['Plugs']['Child'][:2]],
                         [selector['Node Index'], mark['Node Index']])
        self.assertEqual(start['Plugs']['Child'][2:], before['Nodes'][changed[0]]['Plugs']['Child'])
        self.assertEqual(setter['Name'], 'OneShotSetNonStructGameDataBool')
        inputs = setter['Parameters']['Inputs']
        self.assertEqual((inputs['String'][0]['Default Value'], inputs['Bool'][0]['Default Value']),
                         ('Rando.Check.test', True))
        # Only when the pouch can take the reward then: a full wallet keeps the check.
        self.assertEqual(can_add['Name'], 'QueryPouchMgrIsEnablePushToPouch')
        self.assertEqual(can_add['Parameters']['Inputs']['String'][0]['Default Value'], 'TBox_Rupee_Red')
        self.assertEqual(mark['Queries'], [can_add['Node Index']])
        self.assertEqual({p['Name']: p['Node Index'] for p in mark['Plugs']['Child']},
                         {'True': setter['Node Index'], 'False': later['Node Index']})
        self.assertEqual(later['Name'], 'OneshotDoNothing')
        # The test before it reads the flag once, on entering: setting it does not
        # delete the pickup that has just spawned.
        self.assertIs({p['Name']: p['Default Value'] for p in query['Properties']['Bool']}['OutputOnlyOnEnter'], True)


class SavedForLaterTests(unittest.TestCase):
    """Rupees and hearts of pots, rocks... kept while the pouch is full (keep_minor_when_full),
    and the seen flag that lets the tracker check them off anyway (Discord 03/12, Mikus64)."""

    def fixtures(self, after):
        actor = {'Hash': byml_codec.U64(98765432123456789), 'Gyaml': 'Obj_Pot_A_01',
                 'Translate': [1., 2., 3.], 'Dynamic': {'Drop__DropTable': 'original-table'}}
        original = {'Actors': [actor], 'AiGroups': []}
        maps = {'map': {'root': original, 'raw': byml_codec.dump({'root': original, 'endian': '<', 'version': 7})}}
        plan = {'placements': [{'id': 'zone#pots#98765432123456789', 'source': 'pots', 'after': after,
                'before': 'Obj_Rupee_Green',
                'patches': [{'resource': 'map', 'path': ['Actors', 0, 'Dynamic', 'Drop__DropActor']}]}],
                'matches': {}}
        return plan, maps

    def test_a_kept_rupee_gets_a_seen_flag(self):
        from oot_rando.patching.repeatable_adapter import SEEN_PREFIX
        from oot_rando.patching.soul_adapter import murmur3
        record, = prepare_repeatables(*self.fixtures('Obj_Rando_TBox_Rupee_Blue'))
        self.assertTrue(record['seen_flag'].startswith(SEEN_PREFIX))
        self.assertEqual(record['seen_flag'][len(SEEN_PREFIX):], record['flag'].rsplit('.', 1)[-1])
        self.assertEqual(record['seen_flag_hash'], murmur3(record['seen_flag']))
        self.assertNotIn('keep_when_full', record)

    def test_not_kept_rupee_is_done_when_it_drops(self):
        record, = prepare_repeatables(*self.fixtures('Obj_Rando_TBox_Rupee_Blue'), keep_when_full=False)
        self.assertIs(record['keep_when_full'], False)
        self.assertNotIn('seen_flag', record)

    def test_key_items_have_no_seen_flag(self):
        for keep in (True, False):
            record, = prepare_repeatables(*self.fixtures('Obj_Rando_Item_BombBag_Small'), keep_when_full=keep)
            self.assertNotIn('seen_flag', record)
            self.assertNotIn('keep_when_full', record)

    def test_seen_flag_is_saved_too(self):
        records = prepare_repeatables(*self.fixtures('Obj_Rando_TBox_Rupee_Blue'))
        schema = {'Data': {'Bool': [{'Hash': byml_codec.U32(123), 'DefaultValue': False,
                                     'SaveFileIndex': 0, 'ResetTypeValue': 8}]},
                  'MetaData': {'SaveDataSize': [100], 'SaveDataOffsetPos': [80],
                               'AllDataSaveSize': 100, 'AllDataSaveOffset': 80}}
        raw = byml_codec.dump({'root': schema, 'endian': '<', 'version': 7})
        after, report = register_repeatable_flags(raw, records)
        self.assertEqual(report['saved_bytes_added'], 16)
        hashes = {int(e['Hash']) for e in byml_codec.load(after)['root']['Data']['Bool']}
        self.assertEqual(hashes, {123, records[0]['flag_hash'], records[0]['seen_flag_hash']})

    def test_option_is_off_for_new_settings_and_on_for_older_seeds(self):
        from oot_rando.logic import rando_options
        self.assertIs(rando_options.BY_NAME['keep_minor_when_full'].default, False)
        self.assertIs(rando_options.preset('ap_defaults')['keep_minor_when_full'], False)
        # New settings store it; settings stored before it existed keep the reward, and their identity.
        self.assertIs(rando_options.recorded(rando_options.validate(rando_options.defaults()))
                      ['keep_minor_when_full'], False)
        old = rando_options.recorded(rando_options.validate({}))
        old.pop('keep_minor_when_full', None)
        self.assertIs(rando_options.validate(old)['keep_minor_when_full'], True)
        self.assertEqual(rando_options.recorded(rando_options.validate(old)), old)
        self.assertIs(rando_options.stored_value({}, 'keep_minor_when_full'), True)

    @unittest.skipUnless(os.environ.get('OOT_NUP'), 'OOT_NUP absent')
    def test_drop_ai_marks_and_sees_as_chosen(self):
        """Replay the start-up sequence: the seen flag at every spawn, the check flag with
        room only when kept for later, always when not."""
        from oot_rando.formats.inspect_nup import Nup
        from oot_rando.formats.inspect_resources import dictionaries
        from oot_rando.game.world_maps import effective_members
        from oot_rando.patching.repeatable_adapter import (DROP_AI_MEMBER, EVENT_MEMBER, EVENT_PACK,
                                                           HANDOVER_AI_MEMBER, instrument_drop_ai)
        nup = Nup(os.environ['OOT_NUP'])
        try:
            dic, members = dictionaries(nup), effective_members(nup)
            pack = sarc(decompress(nup.read(members[EVENT_PACK]), dic))
        finally:
            nup.stream.close()
        check, seen = 'Rando.Check.test', 'Rando.Seen.test'
        for keep, restore in ((True, None), (False, None), (True, HANDOVER_AI_MEMBER), (False, HANDOVER_AI_MEMBER)):
            raw = instrument_drop_ai(pack[DROP_AI_MEMBER], check, 'Obj_RandoOnce_test.root', pack[EVENT_MEMBER],
                                     mark_on_spawn='TBox_Rupee_Red', keep_when_full=keep,
                                     seen_flag=seen if keep else None,
                                     restore_raw=pack[restore] if restore else None)
            nodes = _nodes(raw)
            self.assertEqual(len(_flag_nodes(raw, 'OneShotSetNonStructGameDataBool', seen)), 1 if keep else 0)
            self.assertEqual(len([n for n in nodes if n['Name'] == 'QueryPouchMgrIsEnablePushToPouch']), 1 if keep else 0)
            start = next(n for n in nodes if n['Node Type'] == 'Element_Sequential'
                         and n['Node Index'] < len(_nodes(pack[DROP_AI_MEMBER])))
            for room in (True, False):
                with self.subTest(keep=keep, restore=bool(restore), room=room):
                    flags = {check: False, seen: False}

                    def execute(index):
                        node = nodes[index]
                        if node['Node Type'] == 'Element_Sequential':
                            for plug in node['Plugs']['Child']:
                                execute(plug['Node Index'])
                        elif node['Node Type'] == 'Element_BoolSelector':
                            query = nodes[node['Queries'][0]]
                            if query['Name'] == 'QueryGetNonStructGameDataBool':
                                value = flags[query['Parameters']['Inputs']['String'][0]['Default Value']]
                            elif query['Name'] == 'QueryPouchMgrIsEnablePushToPouch':
                                value = room
                            else:
                                return
                            execute(next(p['Node Index'] for p in node['Plugs']['Child']
                                         if p['Name'] == ('True' if value else 'False')))
                        elif node['Name'] == 'OneShotSetNonStructGameDataBool':
                            flags[node['Parameters']['Inputs']['String'][0]['Default Value']] = True

                    execute(start['Node Index'])
                    self.assertEqual(flags[check], room or not keep)
                    self.assertEqual(flags[seen], keep)

    @unittest.skipUnless(os.environ.get('OOT_NUP'), 'OOT_NUP absent')
    def test_pot_drop_table_trim_heap_floor_and_stick_nut_event_expansion(self):
        from oot_rando.formats.inspect_nup import Nup
        from oot_rando.formats.inspect_resources import dictionaries
        from oot_rando.game.world_maps import effective_members
        from oot_rando.patching import ammo_refills, fake_traps
        from oot_rando.patching.repeatable_adapter import build_repeatable_packs, vanilla_drop_files
        from oot_rando.patching.soul_adapter import RSDB_FILES, build_item_files

        nup = Nup(os.environ['OOT_NUP'])
        try:
            dic, members = dictionaries(nup), effective_members(nup)

            def read_raw(path):
                return decompress(nup.read(members[path]), dic)

            trap_mod, trap_new = build_item_files(
                read_raw, fake_traps.trap_specs(read_raw, ['Trap: Progressive Hookshot']),
            )

            def read_pack(actor):
                path = f'Pack/Actor/{actor}.pack.zs'
                if path in trap_new:
                    return sarc(trap_new[path][0])
                return sarc(read_raw(path)) if path in members else None

            tables = {
                name: byml_codec.load(trap_mod[path] if path in trap_mod else read_raw(path))['root']
                for name, path in RSDB_FILES.items()
            }

            # 1. Dynamic: None pots & crates trim unused boss DropTables
            for src_actor in ('Obj_Pot_A_01', 'Obj_BrokenBox_A_01'):
                drop_files, drop_ref = vanilla_drop_files(
                    {'variants': [{'source': src_actor, 'drop_actor': None, 'drop_table': None}]},
                    read_pack,
                )
                self.assertIsNotNone(drop_ref)
                self.assertLessEqual(len(drop_files), 8, f'{src_actor} copied bloated unused boss DropTables')
                self.assertFalse(any('Gohma' in k or 'BeforeBoss' in k for k in drop_files), src_actor)

            # 2. Heap margin >= 2 * decomp_pack + 256 KB across Ice Trap (drop_ref=None), Pot, Stick, Nut, and Shop packs
            records = [
                {
                    'id': 'zone#pots#101',
                    'actor': 'Obj_RandoOnce_0000000000000101',
                    'canonical': 'Item_DekuStickBundle_Small',
                    'kind': 'pickup',
                    'flag': 'Rando.Check.0000000000000101',
                    'event_filename': 'RandoOnce_0000000000000101.event.root',
                    'variants': [{'resource': 'map', 'index': 0, 'native_once': False, 'source': 'Obj_Pot_A_01', 'drop_actor': None, 'drop_table': None}],
                },
                {
                    'id': 'zone#crates#102',
                    'actor': 'Obj_RandoOnce_0000000000000102',
                    'canonical': 'TBox_DekuNutBundle',
                    'kind': 'pickup',
                    'flag': 'Rando.Check.0000000000000102',
                    'event_filename': 'RandoOnce_0000000000000102.event.root',
                    'variants': [{'resource': 'map', 'index': 1, 'native_once': False, 'source': 'Obj_BrokenBox_A_01', 'drop_actor': None, 'drop_table': None}],
                },
                {
                    'id': 'zone#grass#103',
                    'actor': 'Obj_RandoOnce_0000000000000103',
                    'canonical': 'Item_Trap_Hookshot',
                    'original_reward_actor': 'Obj_Rando_Item_Trap_Hookshot',
                    'kind': 'pickup',
                    'flag': 'Rando.Check.0000000000000103',
                    'event_filename': 'RandoOnce_0000000000000103.event.root',
                    'variants': [],
                },
                {
                    'id': 'Market#shop#Shop_Bottle_Fish#0',
                    'actor': 'Shop_RandoOnce_0000000000000104',
                    'canonical': 'Item_Hookshot',
                    'original_reward_actor': 'Shop_Rando_Item_Hookshot',
                    'kind': 'shop',
                    'flag': 'Rando.Check.0000000000000104',
                    'variants': [],
                    'shelves': [],
                },
            ]
            generated = build_repeatable_packs(records, read_pack, read_raw, tables)
        finally:
            nup.stream.close()

        actor_rows = {r['__RowId']: r for r in tables['ActorInfo']}
        for rec in records:
            actor = rec['actor']
            pack_bytes, _ = generated[f'Pack/Actor/{actor}.pack.zs']
            self.assertGreaterEqual(
                actor_rows[actor]['InstanceHeapSize'],
                len(pack_bytes) * 2 + 0x40000,
                f'{actor} InstanceHeapSize below 2x pack + 256 KB safety floor',
            )
            if rec['kind'] == 'pickup' and rec['variants']:
                self.assertLessEqual(len(sarc(pack_bytes)), 70, f'{actor} pack still bloated')

        # 3. Stick/Nut Obj_RandoOnce_* event AINBs route EventTriggerGetFirstExpansionMaxNumActor directly to 3-tier bag guard
        for rec, want_flag, want_bag in (
            (records[0], 'IsGet.Item_StickBag_Small', ammo_refills.STICK_BAG_ACTOR),
            (records[1], 'IsGet.Item_NutBag_Small', ammo_refills.NUT_BAG_ACTOR),
        ):
            pack_files = sarc(generated[f'Pack/Actor/{rec["actor"]}.pack.zs'][0])
            ev_nodes = {n['Node Index']: n for n in _nodes(pack_files[f'AI/{rec["event_filename"]}.ainb'])}
            entry = next(n for n in ev_nodes.values() if n.get('Name') == 'EventTriggerGetFirstExpansionMaxNumActor')
            head = ev_nodes[entry['Plugs']['Child'][0]['Node Index']]
            self.assertEqual(head['Node Type'], 'Element_BoolSelector')
            head_q = ev_nodes[head['Queries'][0]]
            self.assertEqual(head_q['Parameters']['Inputs']['String'][0]['Default Value'], want_flag)
            cur = head
            for _ in range(3):
                false_idx = next(p['Node Index'] for p in cur['Plugs']['Child'] if p['Name'] == 'False')
                cur = ev_nodes[false_idx]
            self.assertEqual(cur['Name'], 'OneShotAddOrRemovePouchContent')
            self.assertEqual(
                next(p['Default Value'] for p in cur['Parameters']['Inputs']['String'] if p['Name'] == 'Actor'),
                want_bag,
            )


def _nodes(raw):
    import ainb
    return ainb.AINB.from_binary(raw).as_dict()['Nodes']


def _flag_nodes(raw, name, flag):
    """Nodes called ``name`` of an AINB whose GameData name is ``flag``."""
    return [n for n in _nodes(raw) if n['Name'] == name
            and any(p['Default Value'] == flag for p in n.get('Parameters', {}).get('Inputs', {}).get('String', []))]


if __name__ == '__main__':
    unittest.main()
