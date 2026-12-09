"""Regression tests for Tier 4 Cow Shuffle Ocarina/Epona flow and duplicate Ocarina Pouch guards."""
import _src_path  # noqa: F401
import os
import tempfile
import unittest
from collections import Counter
from pathlib import Path

from oot_rando.formats import byml_codec
from oot_rando.formats.evfl_tools import parse_flow
from oot_rando.patching import ap_mailbox, cow_adapter, progressive, story_fixes

NUP = os.environ.get('OOT_NUP')


def _simulate_cow_entry(raw, entry_name, *, played_epona: bool, melody_type: int | None, flag_state: dict):
    """Execute a RandoCow_Give_<slug> entry point step-by-step and return recorded calls."""
    chart = parse_flow(raw).flowchart
    entries = {e.name: e for e in chart.entry_points}
    ep = entries[entry_name]
    sub_indices = set(ep._sub_flow_event_indices)
    ev = ep.main_event.v
    calls = []
    for _ in range(200):
        if ev is None:
            return calls
        idx = chart.events.index(ev)
        data = ev.data
        kind = type(data).__name__
        params_obj = getattr(data, 'params', None)
        params = dict(params_obj.data) if params_obj is not None else {}
        if kind == 'SubFlowEvent':
            assert idx in sub_indices, f'SubFlowEvent {ev.name} missing from _sub_flow_event_indices'
            calls.append(('subflow', data.res_flowchart_name, data.entry_point_name, params))
            ev = data.nxt.v if data.nxt is not None else None
        elif kind == 'ActionEvent':
            actor = str(data.actor.v.identifier)
            action = data.actor_action.v.v
            calls.append(('action', actor, action, params))
            if action == 'EventTriggerSetGameDataBool':
                flag_state[params['GameDataName']] = bool(params['Value'])
            ev = data.nxt.v if data.nxt is not None else None
        elif kind == 'SwitchEvent':
            query = data.actor_query.v.v
            if query == 'EventQueryIsRecommendedMelody':
                branch = 0 if played_epona else 1
            elif query == 'EventQueryMelodyTypeForNormal':
                branch = -1 if melody_type is None else melody_type
            elif query == 'EventQueryIsGameDataBool':
                branch = 0 if flag_state.get(params['GameDataName'], False) else 1
            else:
                raise AssertionError('Unexpected query: ' + query)
            target = data.cases.get(branch)
            ev = target.v if target is not None else None
        else:
            raise AssertionError('Unexpected event kind: ' + kind)
    raise AssertionError('Endless cow flow')


def _simulate_ocarina_cutscene_branch(raw, start_event_name, pouch: Counter):
    """Run a branch or chain starting at start_event_name and track PouchSystemActor additions."""
    chart = parse_flow(raw).flowchart
    events = {e.name: e for e in chart.events}
    ev = events[start_event_name]
    visited = []
    for _ in range(50):
        if ev is None:
            return visited
        visited.append(ev.name)
        data = ev.data
        kind = type(data).__name__
        params_obj = getattr(data, 'params', None)
        params = dict(params_obj.data) if params_obj is not None else {}
        if kind == 'SwitchEvent':
            assert data.actor_query.v.v == 'EventQueryIsExistInPouch'
            has = pouch[params['Actor']] >= params['Num']
            target = data.cases.get(0 if has else 1)
            ev = target.v if target is not None else None
        elif kind == 'ActionEvent':
            if data.actor_action.v.v == 'EventTriggerAddOrRemovePouchContent':
                pouch[params['Actor']] += params['Num']
            ev = data.nxt.v if data.nxt is not None else None
        elif kind == 'SubFlowEvent':
            ev = data.nxt.v if data.nxt is not None else None
        else:
            break
    return visited


@unittest.skipUnless(NUP, 'OOT_NUP not set')
class CowAndOcarinaFixesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from oot_rando.formats.inspect_nup import Nup
        from oot_rando.formats.inspect_resources import decompress, dictionaries, sarc
        from oot_rando.game.world_maps import effective_members
        cls.nup = Nup(NUP)
        cls.d = dictionaries(cls.nup)
        cls.m = effective_members(cls.nup)
        cls.read = lambda self, p: decompress(cls.nup.read(cls.m[p]), cls.d)
        cls.sarc = staticmethod(sarc)

    @classmethod
    def tearDownClass(cls):
        cls.nup.stream.close()

    def test_cow_flow_plays_ocarina_first_grants_reward_once_then_refills_milk(self):
        records_main = [
            {
                'id': 'cow#LLR Stables Left Cow',
                'slug': 'LLR_Stables_Left_Cow',
                'actor': 'Animal_Cow_Rando_LLR_Stables_Left_Cow',
                'base_actor': 'Animal_Cow',
                'reward_actor': 'Item_Prog_Sticks_1',
                'event': 'RandoCow_Give_LLR_Stables_Left_Cow',
                'base': 'Animal_Cow_GiveMilk',
                'entry': 'GiveMilk',
                'flow': 'Event/EventFlow/Animal_Cow.bfevfl.zs',
                'flag': 'RandoCow.testseed.LLR_Stables_Left_Cow',
                'flag_hash': 1,
                'variants': [],
            },
            {
                'id': 'cow#GV Cow',
                'slug': 'GV_Cow',
                'actor': 'Animal_Cow_Rando_GV_Cow',
                'base_actor': 'Animal_Cow_GerudoValley',
                'reward_actor': 'Obj_Heart_Piece',
                'event': 'RandoCow_Give_GV_Cow',
                'base': 'GiveMilk_GerudoValley',
                'entry': 'GiveMilk_GerudoValley',
                'flow': 'Event/EventFlow/Animal_Cow.bfevfl.zs',
                'flag': 'RandoCow.testseed.GV_Cow',
                'flag_hash': 2,
                'variants': [],
            },
            {
                'id': 'cow#GF Cow',
                'slug': 'GF_Cow',
                'actor': 'Animal_Cow_Rando_GF_Cow',
                'base_actor': 'Animal_Cow_GerudoFortress',
                'reward_actor': 'Item_Melody_SunSong',
                'event': 'RandoCow_Give_GF_Cow',
                'base': 'GiveMilk_GerudoFortress',
                'entry': 'GiveMilk_GerudoFortress',
                'flow': 'Event/EventFlow/Animal_Cow.bfevfl.zs',
                'flag': 'RandoCow.testseed.GF_Cow',
                'flag_hash': 3,
                'variants': [],
            },
        ]
        records_lh = [
            {
                'id': 'cow#KF Links House Cow',
                'slug': 'KF_Links_House_Cow',
                'actor': 'Animal_Cow_Rando_KF_Links_House_Cow',
                'base_actor': 'Animal_Cow_LinkHouse',
                'reward_actor': 'Item_Bottle',
                'event': 'RandoCow_Give_KF_Links_House_Cow',
                'base': 'Animal_Cow_LinkHouse_GiveMilk',
                'entry': 'GiveMilk_LinkHouse',
                'flow': 'Event/EventFlow/Animal_Cow_LinkHouse.bfevfl.zs',
                'flag': 'RandoCow.testseed.KF_Links_House_Cow',
                'flag_hash': 4,
                'variants': [],
            },
        ]

        patched_main = cow_adapter.add_entries(self.read('Event/EventFlow/Animal_Cow.bfevfl.zs'), records_main)
        patched_lh = cow_adapter.add_entries(self.read('Event/EventFlow/Animal_Cow_LinkHouse.bfevfl.zs'), records_lh)

        flags = {}
        # 1. Cancelling Ocarina with B near a cow: PlayOcarinaFree runs first, then exits without reward or milk
        cancel_calls = _simulate_cow_entry(
            patched_main,
            'RandoCow_Give_LLR_Stables_Left_Cow',
            played_epona=False,
            melody_type=None,
            flag_state=flags,
        )
        subflows = [(f, e) for k, f, e, _ in cancel_calls if k == 'subflow']
        self.assertEqual(subflows, [('Dm_SY_Ocarina', 'PlayOcarinaFree')])
        self.assertFalse(flags.get('RandoCow.testseed.LLR_Stables_Left_Cow', False))

        # 2. Playing a non-Epona song (Saria's Song = 3): cow moos Talk_06, still uncollected
        other_calls = _simulate_cow_entry(
            patched_main,
            'RandoCow_Give_LLR_Stables_Left_Cow',
            played_epona=False,
            melody_type=3,
            flag_state=flags,
        )
        self.assertIn(('action', 'Npc_EventStarter', 'EventTalk', cow_adapter._OTHER_SONG_TALK_PARAMS), other_calls)
        self.assertFalse(flags.get('RandoCow.testseed.LLR_Stables_Left_Cow', False))

        # 3. First Epona's Song: PlayOcarinaFree -> GetInEvent_NotTurn_NotNpc (no bottle needed) -> flag set True
        first_calls = _simulate_cow_entry(
            patched_main,
            'RandoCow_Give_LLR_Stables_Left_Cow',
            played_epona=True,
            melody_type=1,
            flag_state=flags,
        )
        first_subs = [(f, e, p) for k, f, e, p in first_calls if k == 'subflow']
        self.assertEqual(first_subs[0][:2], ('Dm_SY_Ocarina', 'PlayOcarinaFree'))
        self.assertIn(
            ('Dm_SY_GetInEvent', 'GetInEvent_NotTurn_NotNpc', {'ActorName': 'Item_Prog_Sticks_1', 'IsNpcEventStarter': False}),
            first_subs,
        )
        self.assertTrue(flags['RandoCow.testseed.LLR_Stables_Left_Cow'])

        # 4. Second Epona's Song: PlayOcarinaFree -> PushToBottleMilk_LinkHouse0 (milk refill)
        second_calls = _simulate_cow_entry(
            patched_main,
            'RandoCow_Give_LLR_Stables_Left_Cow',
            played_epona=True,
            melody_type=1,
            flag_state=flags,
        )
        second_subs = [(f, e) for k, f, e, _ in second_calls if k == 'subflow']
        self.assertIn(('', 'PushToBottleMilk_LinkHouse0'), second_subs)
        self.assertNotIn(('Dm_SY_GetInEvent', 'GetInEvent_NotTurn_NotNpc'), second_subs)

        # 5. Link's House cow calls external Animal_Cow/PushToBottleMilk_LinkHouse0 on repeat visits
        _simulate_cow_entry(patched_lh, 'RandoCow_Give_KF_Links_House_Cow', played_epona=True, melody_type=1, flag_state=flags)
        lh_repeat = _simulate_cow_entry(patched_lh, 'RandoCow_Give_KF_Links_House_Cow', played_epona=True, melody_type=1, flag_state=flags)
        self.assertIn(('Animal_Cow', 'PushToBottleMilk_LinkHouse0'), [(f, e) for k, f, e, _ in lh_repeat if k == 'subflow'])

        # 6. Gerudo Valley & Fortress cows include guard participation + display-only song support
        gv_calls = _simulate_cow_entry(patched_main, 'RandoCow_Give_GV_Cow', played_epona=True, melody_type=1, flag_state=flags)
        self.assertEqual(gv_calls[0][:3], ('action', 'Npc_Gerudo_003', 'EventTriggerParticipateEvent'))
        gf_calls = _simulate_cow_entry(patched_main, 'RandoCow_Give_GF_Cow', played_epona=True, melody_type=1, flag_state=flags)
        self.assertEqual(gf_calls[0][:3], ('action', 'Npc_Gerudo_003_Adult', 'EventTriggerParticipateEvent'))
        self.assertIn(('GetPouchContent', 'DisplayGetByActorName'), [(f, e) for k, f, e, _ in gf_calls if k == 'subflow'])

        # 7. GameAnalyzedEventInfo includes Dm_SY_Get, Dm_SY_GetInEvent, GetPouchContent, ActionGuide, and Dm_SY_Ocarina child event
        from oot_rando.patching.event_info import GAME_ANALYZED_EVENT_INFO, flow_path
        from oot_rando.patching.qol_patches import ACTION_GUIDE_FLOW, ocarina_guide_on_get
        ag_patched = ocarina_guide_on_get(self.read(ACTION_GUIDE_FLOW))[0]
        modified = {
            'Event/EventFlow/Animal_Cow.bfevfl.zs': patched_main,
            'Event/EventFlow/Animal_Cow_LinkHouse.bfevfl.zs': patched_lh,
            ACTION_GUIDE_FLOW: ag_patched,
        }
        current = lambda name: modified.get(flow_path(name)) or (self.read(flow_path(name)) if flow_path(name) in self.m else None)
        analyzed_raw, count = cow_adapter.add_analyzed_rows(self.read(GAME_ANALYZED_EVENT_INFO), records_main + records_lh, current)
        self.assertEqual(count, 4)
        rows = {r['__RowId']: r for r in byml_codec.load(analyzed_raw)['root']}
        for rec in records_main + records_lh:
            row = rows[rec['event']]
            for dep in ('ActionGuide', 'Dm_SY_Get', 'Dm_SY_GetInEvent', 'Dm_SY_Ocarina', 'GetPouchContent', 'InitTalk', 'NaviEventCommon'):
                self.assertIn(dep, row['SubFlowList'], f"{rec['event']} missing {dep}")
            self.assertIn('Dm_SY_Ocarina', row['ChildEventList'])

        # 8. Cow packs preserve base ActorParam via $parent and point EventRequestParam at Animal_Cow_GerudoValley_D_T
        from oot_rando.patching.soul_adapter import RSDB_FILES
        tables = {name: byml_codec.load(self.read(path))['root'] for name, path in RSDB_FILES.items()}
        packs = cow_adapter.build_cow_packs(
            records_main + records_lh,
            lambda base: self.sarc(self.read(f'Pack/Actor/{base}.pack.zs')),
            tables,
        )
        for rec in records_main + records_lh:
            pk = self.sarc(packs[f"Pack/Actor/{rec['actor']}.pack.zs"][0])
            self.assertIn(f"Actor/{rec['base_actor']}.engine__actor__ActorParam.bgyml", pk)
            ap = byml_codec.load(pk[f"Actor/{rec['actor']}.engine__actor__ActorParam.bgyml"])['root']
            self.assertEqual(ap['$parent'], f"Work/Actor/{rec['base_actor']}.engine__actor__ActorParam.gyml")
            erp = byml_codec.load(pk[f"GameParameter/EventRequestParam/{rec['actor']}.game__event__EventRequestParam.bgyml"])['root']
            self.assertEqual(erp['EventName'], 'Work/Event/EventSetting/Animal_Cow_GerudoValley_D_T.engine__event__EventSettingParam.gyml')

    def test_duplicate_ocarina_guards_skip_in_ram_readd(self):
        # 1. Unshuffled Saria (Event68 inside Fork Event26)
        saria_raw = self.read('Event/EventFlow/Dm_Kokiri_0155.bfevfl.zs')
        guarded_saria, details = story_fixes.guard_duplicate_ocarina(saria_raw, 'Event68')
        self.assertEqual(details, {'event': 'Event68', 'actor': 'Item_Ocarina_Fairy'})
        fork = next(e for e in parse_flow(guarded_saria).flowchart.events if e.name == 'Event26')
        fork_names = [f.v.name for f in fork.data.forks]
        self.assertIn('RandoOcarinaSkip_Event68', fork_names)
        self.assertNotIn('Event68', fork_names)

        pouch_empty = Counter()
        _simulate_ocarina_cutscene_branch(guarded_saria, 'RandoOcarinaSkip_Event68', pouch_empty)
        self.assertEqual(pouch_empty['Item_Ocarina_Fairy'], 1)

        pouch_has_fairy = Counter({'Item_Ocarina_Fairy': 1})
        _simulate_ocarina_cutscene_branch(guarded_saria, 'RandoOcarinaSkip_Event68', pouch_has_fairy)
        self.assertEqual(pouch_has_fairy['Item_Ocarina_Fairy'], 1)

        pouch_has_time = Counter({'Item_Ocarina_Time': 1})
        _simulate_ocarina_cutscene_branch(guarded_saria, 'RandoOcarinaSkip_Event68', pouch_has_time)
        self.assertEqual(pouch_has_time['Item_Ocarina_Fairy'], 0)
        self.assertEqual(pouch_has_time['Item_Ocarina_Time'], 1)

        # 2. Reordered Saria (saria_add_before_display + collection marker) still runs Event77 & marker when skipped
        from oot_rando.patching.event_patch import add_collection_markers
        from oot_rando.patching.qol_patches import saria_add_before_display
        reordered, _ = saria_add_before_display(saria_raw)
        reordered, _ = add_collection_markers(reordered, {'Event68': 'RandoCheck.test.saria'})
        guarded_reordered, _ = story_fixes.guard_duplicate_ocarina(reordered, 'Event68')
        pouch_held = Counter({'Item_Ocarina_Fairy': 1})
        visited = _simulate_ocarina_cutscene_branch(guarded_reordered, 'Event58', pouch_held)
        self.assertEqual(pouch_held['Item_Ocarina_Fairy'], 1)
        self.assertIn('RandoCollected_Event68', visited)
        self.assertIn('Event77', visited)
        self.assertNotIn('Event68', visited)

        # 3. Zelda's Ocarina of Time cutscene (Dm_MelodyGet_Time Event70)
        oot_raw = self.read('Event/EventFlow/Dm_MelodyGet_Time.bfevfl.zs')
        guarded_oot, oot_details = story_fixes.guard_duplicate_ocarina(oot_raw, 'Event70')
        self.assertEqual(oot_details, {'event': 'Event70', 'actor': 'Item_Ocarina_Time'})
        pouch_fairy = Counter({'Item_Ocarina_Fairy': 1})
        _simulate_ocarina_cutscene_branch(guarded_oot, 'RandoOcarinaSkip_Event70', pouch_fairy)
        self.assertEqual(pouch_fairy['Item_Ocarina_Time'], 1)  # upgrades Fairy -> Time
        _simulate_ocarina_cutscene_branch(guarded_oot, 'RandoOcarinaSkip_Event70', pouch_fairy)
        self.assertEqual(pouch_fairy['Item_Ocarina_Time'], 1)  # never adds duplicate Time

        # 4. Progressive converter & Archipelago mailbox never exceed StockNum = 1 for Ocarina of Time
        from test_progressive import FlowRun
        from oot_rando.patching.soul_adapter import RSDB_FILES
        names = {row['__RowId']: row.get('ActorName', row['__RowId'])
                 for row in byml_codec.load(self.read(RSDB_FILES['ActorInfo']))['root']}
        tokens = ['Item_Prog_Ocarina_1', 'Item_Prog_Ocarina_2']
        guide, _ = progressive.add_converter(self.read(progressive.ACTION_GUIDE_FLOW), tokens)
        game = FlowRun(guide, names)
        game.add('Item_Ocarina_Fairy')  # starting Ocarina
        game.add('Item_Prog_Ocarina_1')
        game.run(progressive.CONVERTER_ENTRY)
        self.assertEqual(game.pouch['Item_Ocarina_Time'], 1)
        game.add('Item_Prog_Ocarina_2')
        game.run(progressive.CONVERTER_ENTRY)
        self.assertEqual(game.pouch['Item_Ocarina_Time'], 1)
        self.assertEqual(game.windows, ['Item_Ocarina_Time', 'Item_Ocarina_Time'])

        items = ap_mailbox.records([{'item': 'Ocarina', 'location': f'O{i}', 'player': 'P'} for i in range(3)])
        mb = FlowRun(ap_mailbox.add_entries(self.read(ap_mailbox.FLOW_PATH), items), names)
        for rec in items:
            mb.run(rec['event'])
        self.assertEqual(mb.pouch['Item_Ocarina_Fairy'], 1)
        self.assertEqual(mb.pouch['Item_Ocarina_Time'], 1)
        self.assertEqual(mb.windows, ['Item_Ocarina_Fairy', 'Item_Ocarina_Time', 'Item_Ocarina_Time'])

    def test_end_to_end_seed_with_cows_and_starting_ocarina_verifies(self):
        from oot_rando.randomizer.randomizer_core import CATEGORIES, GENERATOR_VERSION, Settings, generate
        from oot_rando.randomizer.verify import verify

        settings = Settings(
            seed='tier4-cow-ocarina-e2e-check',
            randomize_chests=False,
            open_forest=True,
            skip_locked_cutscenes=True,
            skip_auto_dialogues=True,
            skip_chest_cutscenes=True,
            categories=dict.fromkeys(CATEGORIES, False),
            full={
                'shuffle_cows': True,
                'shuffle_scrubs': 'low',
                'open_kakariko': 'open',
                'open_door_of_time': True,
                'gerudo_fortress': 'fast',
                'start_inventory_from_pool': {
                    'Ocarina': 1,
                    'Eponas Song': 1,
                    'Zeldas Lullaby': 1,
                },
            },
        )
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / 'seed'
            manifest = generate(NUP, out_dir, settings)
            # Main versions patches via generator_version, not dev's patch_revision.
            self.assertEqual(manifest['generator_version'], GENERATOR_VERSION)
            self.assertEqual(len(manifest['skips']['cows']), 8)
            self.assertEqual(manifest['skips']['story_fixes']['ocarina_guards'], {
                path: {'event': event, 'actor': actor}
                for path, event, actor in story_fixes.OCARINA_CUTSCENE_ADDS
            })
            report = verify(NUP, out_dir)
            self.assertEqual(report['cows'], 8)
            self.assertTrue(report['beatable'])


if __name__ == '__main__':
    unittest.main()
