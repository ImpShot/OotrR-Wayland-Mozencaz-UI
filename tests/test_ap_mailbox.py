"""Archipelago reception: non-blocking DefaultBootEvent, HUD toast chains, and full dispatch drain."""
import _src_path  # noqa: F401  (src on sys.path)
from collections import Counter
import os
import struct
import unittest

from oot_rando.formats.evfl_tools import parse_flow
from oot_rando.tracker.live_memory import bool_slot

NUP = os.environ.get('OOT_NUP')


class MailboxSimulator:
    """Executes Dm_SY_GetInEvent entries (including RandoAP_Dispatch and RandoAP_<key>) step by step."""

    def __init__(self, flow_raw, pouch_names):
        self.chart = parse_flow(flow_raw).flowchart
        self.entries = {e.name: e for e in self.chart.entry_points}
        self.pouch_names = pouch_names
        self.pouch = Counter()
        self.flags = {}
        self.toasts = []
        self.subflows = []
        self.recv_during_give = {}

    def add_pouch(self, actor, count=1):
        name = self.pouch_names.get(actor, actor)
        self.pouch[name] += count
        if count > 0:
            self.flags['IsGet.' + name] = True

    def run(self, entry_name, current_recv_flag=None):
        ep = self.entries[entry_name]
        ev = ep.main_event.v
        for _ in range(20000):
            if ev is None:
                return
            data = ev.data
            kind = type(data).__name__
            params = dict(data.params.data) if data.params is not None else {}
            if kind == 'SwitchEvent':
                query = data.actor_query.v.v
                if query == 'EventQueryIsExistInPouch':
                    cond = self.pouch[params['Actor']] >= params['Num']
                elif query == 'EventQueryIsGameDataBool':
                    cond = bool(self.flags.get(params['GameDataName'], False))
                else:
                    raise AssertionError('Unexpected query in mailbox flow: ' + query)
                edge = data.cases.get(0 if cond else 1)
                ev = edge.v if edge is not None else None
                continue
            if kind == 'ActionEvent':
                actor_id = str(data.actor.v.identifier)
                action = data.actor_action.v.v
                if (actor_id, action) == ('PouchSystemActor', 'EventTriggerAddOrRemovePouchContent'):
                    if current_recv_flag is not None:
                        self.recv_during_give[entry_name] = self.flags.get(current_recv_flag)
                    self.add_pouch(params['Actor'], params['Num'])
                elif (actor_id, action) == ('PouchSystemActor', 'EventTriggerSetForGetWindow'):
                    self.flags['UI_MessageTargetActorName'] = params['Actor']
                elif (actor_id, action) == ('UISystemActor', 'EventTriggerRequestOpenPickUpWindow'):
                    if current_recv_flag is not None and entry_name not in self.recv_during_give:
                        self.recv_during_give[entry_name] = self.flags.get(current_recv_flag)
                    if self.flags.get('UI_MessageTargetActorName') != params['ActorName']:
                        raise AssertionError('PickUpWindow called without matching UI_MessageTargetActorName')
                elif (actor_id, action) == ('UISystemActor', 'EventTriggerRequestOpenSimpleInfo'):
                    if params != {'Type': 27}:
                        raise AssertionError(f'Unexpected SimpleInfo params: {params}')
                    self.toasts.append(self.flags['UI_MessageTargetActorName'])
                elif (actor_id, action) == ('GameDataActor', 'EventTriggerSetGameDataBool'):
                    self.flags[params['GameDataName']] = bool(params['Value'])
                else:
                    raise AssertionError(f'Unexpected action in mailbox flow: {actor_id}:{action}')
            elif kind == 'SubFlowEvent':
                if data.res_flowchart_name == '':
                    sub_recv = None
                    if data.entry_point_name.startswith('RandoAP_'):
                        sub_recv = 'RandoAP.Recv.' + data.entry_point_name[len('RandoAP_'):]
                    self.run(data.entry_point_name, current_recv_flag=sub_recv)
                else:
                    self.subflows.append((data.res_flowchart_name, data.entry_point_name, params or None))
            else:
                raise AssertionError('Unexpected event kind in mailbox flow: ' + kind)
            ev = data.nxt.v if data.nxt is not None else None
        raise AssertionError('Endless loop in mailbox flow: ' + entry_name)


class Units(unittest.TestCase):
    def test_bool_slot_probes_like_the_game(self):
        size = 4
        table = bytearray(size * 8)
        struct.pack_into('<II', table, (9 % size) * 8, 5, 0)      # another key in 9's home slot
        struct.pack_into('<II', table, ((9 % size) + 1) * 8, 9, 7)
        self.assertEqual(bool_slot(bytes(table), size, 9), 7)
        self.assertIsNone(bool_slot(bytes(table), size, 13))      # empty slot reached

    def test_received_dungeon_keys_use_the_seed_key_actors(self):
        from oot_rando.patching.ap_mailbox import key_items, records
        items = records([{'item': 'Small Key Ring (Ganons Castle)', 'location': 'L1', 'player': 'Ami'},
                         {'item': 'Boss Key (Forest Temple)', 'location': 'L2', 'player': 'Ami'},
                         {'item': 'Kokiri Sword', 'location': 'L3', 'player': 'Ami'}])
        self.assertEqual([r['actor'] for r in items],
                         ['Item_KeyRing_Ganon', 'Item_BossKey_ForestTemple', 'Item_Sword_Kokiri'])
        self.assertEqual(key_items(items), ['Boss Key (Forest Temple)', 'Small Key Ring (Ganons Castle)'])
        self.assertEqual(records([{'item': 'Map (Fire Temple)', 'location': 'L4', 'player': 'Ami'}])[0]['actor'],
                         'Item_Map_FireTemple')
        for item in ('Small Key (Forest Temple)', 'Boss Key (Ganons Castle)', 'Small Key Ring (Thieves Hideout)'):
            with self.assertRaises(ValueError):
                records([{'item': item, 'location': 'L', 'player': 'Ami'}])


@unittest.skipUnless(NUP, 'OOT_NUP not set')
class WithGame(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from oot_rando.formats import byml_codec
        from oot_rando.formats.inspect_nup import Nup
        from oot_rando.formats.inspect_resources import decompress, dictionaries
        from oot_rando.game.world_maps import effective_members
        from oot_rando.patching.soul_adapter import RSDB_FILES
        cls.nup = Nup(NUP)
        cls.d, cls.m = dictionaries(cls.nup), effective_members(cls.nup)
        cls.read = lambda self, p, z=True: decompress(cls.nup.read(cls.m[p]), cls.d) if z else cls.nup.read(cls.m[p])
        cls.pouch_names = {
            row['__RowId']: row.get('ActorName', row['__RowId'])
            for row in byml_codec.load(decompress(cls.nup.read(cls.m[RSDB_FILES['ActorInfo']]), cls.d))['root']
        }

    @classmethod
    def tearDownClass(cls):
        cls.nup.stream.close()

    REMOTE = [{'item': 'Rupees (20)', 'location': 'Chest A', 'player': 'Ami'},
              {'item': 'Kokiri Sword', 'location': 'Chest B', 'player': 'Ami'}]

    def test_vanilla_sequence_rewritten_byte_for_byte(self):
        import ainb
        from oot_rando.patching.ap_mailbox import MAIN_UPDATE, ainb_to_binary, patch_main_update
        raw = self.read(MAIN_UPDATE, False)
        self.assertEqual(ainb_to_binary(ainb.AINB.from_binary(raw).as_dict()), raw)
        self.assertEqual(patch_main_update(raw, []), raw)

    def test_records(self):
        from oot_rando.patching.ap_mailbox import records
        items = records(self.REMOTE)
        self.assertEqual([r['actor'] for r in items], ['TBox_Rupee_Red', 'Item_Sword_Kokiri'])
        self.assertEqual(len({r['key'] for r in items}), 2)
        self.assertEqual([r['style'] for r in items], ['pickup', 'get'])
        with self.assertRaises(ValueError):
            records(self.REMOTE + self.REMOTE[:1])
        hookshot = records([{'item': 'Progressive Hookshot', 'location': 'X', 'player': 'Ami'}])[0]
        self.assertEqual(hookshot['style'], 'progressive')
        self.assertEqual(len(hookshot['tiers']), 2)

    def test_main_update_bounded_shared_watcher_and_round_trip(self):
        import ainb
        from oot_rando.patching.ap_mailbox import DISPATCH, MAIN_UPDATE, SIGNAL, ainb_to_binary, patch_main_update, records
        raw = self.read(MAIN_UPDATE, False)
        baseline = len(ainb.AINB.from_binary(raw).as_dict()['Nodes'])
        items = records([{'item': 'Rupees (5)', 'location': f'L{i}', 'player': 'Ami'} for i in range(300)])
        patched = patch_main_update(raw, items)
        doc = ainb.AINB.from_binary(patched).as_dict()
        nodes = doc['Nodes']
        self.assertEqual(len(nodes) - baseline, 7)
        self.assertEqual(ainb_to_binary(doc), patched)
        group = nodes[nodes[0]['Plugs']['Child'][-1]['Node Index']]
        self.assertEqual(group['Node Type'], 'Element_Simultaneous')
        selector = nodes[group['Plugs']['Child'][0]['Node Index']]
        query = nodes[selector['Queries'][0]]
        self.assertEqual(query['Parameters']['Inputs']['String'][0]['Default Value'], SIGNAL)
        both = nodes[selector['Plugs']['Child'][0]['Node Index']]
        by_name = {nodes[c['Node Index']]['Name']: nodes[c['Node Index']] for c in both['Plugs']['Child']}
        self.assertEqual(by_name['SeqOneShotRequestEvent']['Parameters']['Inputs']['String'][0]['Default Value'],
                         DISPATCH)
        self.assertEqual(by_name['SeqOneShotSetNonStructGameDataBool']['Parameters']['Inputs']['String'][0]
                         ['Default Value'], SIGNAL)

    def test_event_setting_uses_default_boot_non_blocking_template(self):
        from oot_rando.formats import byml_codec
        from oot_rando.patching import ap_mailbox
        raw_settings = self.read(ap_mailbox.EVENT_SETTINGS)
        self.assertEqual(ap_mailbox.TEMPLATE_ROW, 'DefaultBootEvent')
        items = ap_mailbox.records([{'item': 'Rupees (5)', 'location': f'L{i}', 'player': 'Ami'} for i in range(25)])
        patched = ap_mailbox.add_event_rows(raw_settings, items)
        rows = byml_codec.load(patched)['root']
        added = [r for r in rows if r['__RowId'].startswith(ap_mailbox.PREFIX)]
        self.assertEqual([r['__RowId'] for r in added], [ap_mailbox.DISPATCH])
        row = added[0]
        self.assertEqual(row['FlowchartFileName'], f'Work/Event/EventFlow/{ap_mailbox.FLOW}.evfc')
        self.assertEqual(row['EntryPointName'], ap_mailbox.DISPATCH)
        self.assertIn('NoPauseEventWithIgnoreDissentPlay.engine__event__EventSettingComponentList.gyml',
                      row['EventSettingComponentList'])
        self.assertIn('IgnoreDuckingOnFlowchart.game__event__GameEventSoundSetting.gyml',
                      row['EventSoundSetting'])
        self.assertIn('PlayerPos.game__event__GameEventBaseSetting.gyml',
                      row['EventBaseSetting'])
        self.assertNotIn('EventEffectSetting', row)
        with self.assertRaises(ValueError):
            ap_mailbox.add_event_rows(patched, items)

    def test_toast_grant_chains_across_all_item_categories(self):
        from evfl.event import SubFlowEvent
        from oot_rando.patching import ap_mailbox
        from oot_rando.patching.event_info import reachable
        remote = [
            {'item': 'Rupees (20)', 'location': 'C1', 'player': 'Ami'},
            {'item': 'Recovery Heart', 'location': 'C2', 'player': 'Ami'},
            {'item': 'Kokiri Sword', 'location': 'E1', 'player': 'Ami'},
            {'item': 'Zeldas Lullaby', 'location': 'S1', 'player': 'Ami'},
            {'item': 'Ocarina', 'location': 'O1', 'player': 'Ami'},
            {'item': 'Ocarina', 'location': 'O2', 'player': 'Ami'},
            {'item': 'Ocarina', 'location': 'O3', 'player': 'Ami'},
            {'item': 'Magic Meter', 'location': 'M1', 'player': 'Ami'},
            {'item': 'Magic Meter', 'location': 'M2', 'player': 'Ami'},
            {'item': 'Piece of Heart', 'location': 'H1', 'player': 'Ami'},
            {'item': 'Heart Container', 'location': 'H2', 'player': 'Ami'},
            {'item': 'Small Key Ring (Forest Temple)', 'location': 'K1', 'player': 'Ami'},
            {'item': 'Boss Key (Forest Temple)', 'location': 'K2', 'player': 'Ami'},
            {'item': 'Bomb Bag', 'location': 'P1', 'player': 'Ami'},
            {'item': 'Bomb Bag', 'location': 'P2', 'player': 'Ami'},
        ]
        items = ap_mailbox.records(remote)
        vanilla_raw = self.read(ap_mailbox.FLOW_PATH)
        vanilla_events = {e.name for e in parse_flow(vanilla_raw).flowchart.events}
        flow = ap_mailbox.add_entries(vanilla_raw, items)
        chart = parse_flow(flow).flowchart

        # Zero blocking poses, modal dialogs, or legacy item-get subflows in added events.
        for ev in chart.events:
            if ev.name in vanilla_events:
                continue
            kind = type(ev.data).__name__
            if kind == 'SubFlowEvent':
                self.assertNotIn(ev.data.entry_point_name,
                                 ('GetInEvent_NotTurn_NotNpc', 'DisplayGetByActorName', 'GetPouchContentByActorName'))
            elif kind == 'ActionEvent':
                actor_id = str(ev.data.actor.v.identifier)
                self.assertNotIn(actor_id, ('Player_Event', 'SystemTextNPC', 'EventCamera'))

        # Every added entry point lists its exact direct SubFlowEvent indices.
        by_entry = {e.name: e for e in chart.entry_points}
        for name in [r['event'] for r in items] + [ap_mailbox.DISPATCH]:
            ep = by_entry[name]
            direct = sorted(chart.events.index(ev) for ev in reachable(ep.main_event.v)
                            if isinstance(ev.data, SubFlowEvent))
            self.assertEqual(sorted(ep._sub_flow_event_indices), direct, name)

        # Simulate each item entry and verify pouch grants, subflow hooks, and HUD toasts.
        sim = MailboxSimulator(flow, self.pouch_names)

        # 1. Consumables: PouchAdd -> CheckHeart -> PickUpWindow (no ActionGuide)
        sim.subflows.clear()
        sim.run(items[0]['event'])  # Rupees (20) -> TBox_Rupee_Red
        self.assertEqual(sim.subflows, [('Dm_SY_Get', 'CheckHeart', {'ActorName': 'TBox_Rupee_Red'})])
        self.assertEqual(sim.toasts[-1], 'TBox_Rupee_Red')
        self.assertTrue(sim.flags[items[0]['got']])

        sim.subflows.clear()
        sim.run(items[1]['event'])  # Recovery Heart -> Obj_Heart
        self.assertEqual(sim.subflows, [('Dm_SY_Get', 'CheckHeart', {'ActorName': 'Obj_Heart'})])
        self.assertEqual(sim.toasts[-1], 'Obj_Heart')
        self.assertTrue(sim.flags[items[1]['got']])

        # 2. Equipment & Songs: PouchAdd -> CheckHeart -> ActionGuide -> PickUpWindow
        sim.subflows.clear()
        sim.run(items[2]['event'])  # Kokiri Sword
        self.assertEqual(sim.subflows, [
            ('Dm_SY_Get', 'CheckHeart', {'ActorName': 'Item_Sword_Kokiri'}),
            ('ActionGuide', 'ActionGuide', {'ActorName': 'Item_Sword_Kokiri'}),
        ])
        self.assertEqual(sim.pouch[self.pouch_names['Item_Sword_Kokiri']], 1)
        self.assertEqual(sim.toasts[-1], 'Item_Sword_Kokiri')

        sim.subflows.clear()
        sim.run(items[3]['event'])  # Zelda's Lullaby
        self.assertEqual(sim.subflows, [
            ('Dm_SY_Get', 'CheckHeart', {'ActorName': 'Item_Melody_ZeldaLullaby'}),
            ('ActionGuide', 'ActionGuide', {'ActorName': 'Item_Melody_ZeldaLullaby'}),
        ])
        self.assertEqual(sim.pouch[self.pouch_names['Item_Melody_ZeldaLullaby']], 1)
        self.assertEqual(sim.toasts[-1], 'Item_Melody_ZeldaLullaby')

        # 3. Progressive Ocarinas: Fairy -> Time -> already_held Time (skips duplicate PouchAdd!)
        sim.subflows.clear()
        sim.run(items[4]['event'])
        self.assertEqual(sim.pouch['Item_Ocarina_Fairy'], 1)
        self.assertEqual(sim.toasts[-1], 'Item_Ocarina_Fairy')

        sim.subflows.clear()
        sim.run(items[5]['event'])
        self.assertEqual(sim.pouch['Item_Ocarina_Time'], 1)
        self.assertEqual(sim.subflows, [
            ('Dm_SY_Get', 'CheckHeart', {'ActorName': 'Item_Ocarina_Time'}),
            ('ActionGuide', 'ActionGuide', {'ActorName': 'Item_Ocarina_Time'}),
        ])
        self.assertEqual(sim.toasts[-1], 'Item_Ocarina_Time')

        sim.subflows.clear()
        sim.run(items[6]['event'])  # 3rd copy: already_held=True on DISPLAY_ONLY
        self.assertEqual(sim.pouch['Item_Ocarina_Time'], 1)  # StockNum stays 1!
        self.assertEqual(sim.subflows, [
            ('ActionGuide', 'ActionGuide', {'ActorName': 'Item_Ocarina_Time'}),
        ])
        self.assertEqual(sim.toasts[-1], 'Item_Ocarina_Time')

        # 4. Progressive Magic Meter: includes Dm_SY_Get:MPOpen on both tiers!
        sim.subflows.clear()
        sim.run(items[7]['event'])
        self.assertEqual(sim.subflows, [
            ('Dm_SY_Get', 'MPOpen', None),
            ('Dm_SY_Get', 'CheckHeart', {'ActorName': 'Item_FairyBless_MP'}),
            ('ActionGuide', 'ActionGuide', {'ActorName': 'Item_FairyBless_MP'}),
        ])
        self.assertEqual(sim.toasts[-1], 'Item_FairyBless_MP')

        sim.subflows.clear()
        sim.run(items[8]['event'])
        self.assertEqual(sim.subflows, [
            ('Dm_SY_Get', 'MPOpen', None),
            ('Dm_SY_Get', 'CheckHeart', {'ActorName': 'Item_FairyBless_MPDouble'}),
            ('ActionGuide', 'ActionGuide', {'ActorName': 'Item_FairyBless_MPDouble'}),
        ])
        self.assertEqual(sim.toasts[-1], 'Item_FairyBless_MPDouble')

        # 5. Hearts & Keys & Progressive Bomb Bag
        for idx, expected_actor in (
            (9, 'Obj_Heart_Piece'),
            (10, 'Obj_Heart_Container'),
            (11, 'Item_KeyRing_ForestTemple'),
            (12, 'Item_BossKey_ForestTemple'),
            (13, 'Item_BombBag_Small'),
            (14, 'Item_BombBag_Medium'),
        ):
            sim.subflows.clear()
            sim.run(items[idx]['event'])
            self.assertEqual(sim.subflows, [
                ('Dm_SY_Get', 'CheckHeart', {'ActorName': expected_actor}),
                ('ActionGuide', 'ActionGuide', {'ActorName': expected_actor}),
            ])
            self.assertEqual(sim.toasts[-1], expected_actor)
            self.assertTrue(sim.flags[items[idx]['got']])

    def test_dispatch_drains_all_pending_clears_recv_after_give_and_is_idempotent(self):
        from oot_rando.patching import ap_mailbox
        remote = [
            {'item': 'Rupees (20)', 'location': 'L0', 'player': 'Ami'},
            {'item': 'Kokiri Sword', 'location': 'L1', 'player': 'Ami'},
            {'item': 'Magic Meter', 'location': 'L2', 'player': 'Ami'},
            {'item': 'Ocarina', 'location': 'L3', 'player': 'Ami'},
        ]
        items = ap_mailbox.records(remote)
        flow = ap_mailbox.add_entries(self.read(ap_mailbox.FLOW_PATH), items)
        sim = MailboxSimulator(flow, self.pouch_names)

        # Multi-item drain in one RandoAP_Dispatch pass + Pending safety-net clear + Recv cleared AFTER give!
        sim.flags[ap_mailbox.SIGNAL] = True
        for r in items:
            sim.flags[r['recv']] = True
            sim.flags[r['got']] = False

        sim.run(ap_mailbox.DISPATCH)

        self.assertFalse(sim.flags[ap_mailbox.SIGNAL])
        self.assertEqual(sim.toasts, ['TBox_Rupee_Red', 'Item_Sword_Kokiri', 'Item_FairyBless_MP', 'Item_Ocarina_Fairy'])
        for r in items:
            # During RandoAP_<key> execution, Recv.<key> was still True (cleared only AFTER give!).
            self.assertIs(sim.recv_during_give[r['event']], True)
            self.assertTrue(sim.flags[r['got']])
            self.assertFalse(sim.flags[r['recv']])

        # Got idempotency + continuing past already-Got items!
        # Suppose item 0 has a stale Recv=True with Got=True, item 1 has Recv=False,
        # and we add a fresh un-got item by resetting item 3's Got=False (e.g. older save state) with Recv=True.
        sim.toasts.clear()
        sim.flags[ap_mailbox.SIGNAL] = True
        sim.flags[items[0]['recv']] = True   # Got is True -> must NOT re-grant, MUST clear Recv and continue!
        sim.flags[items[2]['recv']] = True
        sim.flags[items[2]['got']] = False   # Now holds MP tier 0 -> grants MPDouble!

        sim.run(ap_mailbox.DISPATCH)

        self.assertFalse(sim.flags[ap_mailbox.SIGNAL])
        self.assertFalse(sim.flags[items[0]['recv']])
        self.assertFalse(sim.flags[items[2]['recv']])
        self.assertTrue(sim.flags[items[2]['got']])
        self.assertEqual(sim.toasts, ['Item_FairyBless_MPDouble'])

    def test_analyzed_rows_compute_transitive_subflows_and_child_events(self):
        from oot_rando.formats.byml_codec import load
        from oot_rando.patching import ap_mailbox
        from oot_rando.patching.event_info import closure, flow_path
        from oot_rando.patching.qol_patches import ocarina_guide_on_get

        # 1. Consumable-only seed still lists Dm_SY_Get (for CheckHeart)!
        consumables_only = ap_mailbox.records([{'item': 'Recovery Heart', 'location': 'H', 'player': 'Ami'}])
        c_flow = ap_mailbox.add_entries(self.read(ap_mailbox.FLOW_PATH), consumables_only)
        c_current = lambda name: c_flow if name == ap_mailbox.FLOW else (
            self.read(flow_path(name)) if flow_path(name) in self.m else None)
        c_info, c_report = ap_mailbox.add_analyzed_rows(self.read(ap_mailbox.ANALYZED), consumables_only, c_current)
        self.assertIn('Dm_SY_Get', c_report['subflows'])
        c_row = next(r for r in load(c_info)['root'] if r['__RowId'] == ap_mailbox.DISPATCH)
        self.assertEqual(c_row['SubFlowList'], c_report['subflows'])

        # 2. Mixed 300-item seed with patched ActionGuide (ocarina transition -> ChildEventList)!
        remote = [{'item': 'Rupees (5)', 'location': f'L{i}', 'player': 'Ami'} for i in range(298)]
        remote.append({'item': 'Magic Meter', 'location': 'M', 'player': 'Ami'})
        remote.append({'item': 'Ocarina', 'location': 'O', 'player': 'Ami'})
        items = ap_mailbox.records(remote)
        flow = ap_mailbox.add_entries(self.read(ap_mailbox.FLOW_PATH), items)
        patched_guide, _ = ocarina_guide_on_get(self.read(flow_path('ActionGuide')))

        def current(name):
            if name == ap_mailbox.FLOW:
                return flow
            if name == 'ActionGuide':
                return patched_guide
            return self.read(flow_path(name)) if flow_path(name) in self.m else None

        info, report = ap_mailbox.add_analyzed_rows(self.read(ap_mailbox.ANALYZED), items, current)
        row = next(r for r in load(info)['root'] if r['__RowId'] == ap_mailbox.DISPATCH)
        expected = closure({(ap_mailbox.FLOW, ap_mailbox.DISPATCH)}, current) - {ap_mailbox.FLOW}
        self.assertEqual(set(row['SubFlowList']), expected)
        self.assertIn('Dm_SY_Get', report['subflows'])
        self.assertIn('ActionGuide', report['subflows'])
        self.assertIn('Dm_SY_Ocarina', report['children'])
        self.assertEqual(row['ChildEventList'], report['children'])


if __name__ == '__main__':
    unittest.main()
