"""Tests for non-blocking HUD toast chest patches (Dm_SY_Treasurebox & Small)."""
import _src_path  # noqa: F401
import json
import os
import unittest

from oot_rando.formats.evfl_tools import next_events, params_by_event, parse_flow
from oot_rando.patching import chest_flags, event_info, qol_patches, toast_chests

NUP = os.environ.get('OOT_NUP')


def _walk_local(chart, entry_name):
    """All events transitively reachable from ``entry_name``, entering local sub-flows."""
    from evfl.event import SubFlowEvent
    entries = {e.name: e for e in chart.entry_points}
    seen, out = set(), []

    def visit(ev):
        if ev is None or id(ev) in seen:
            return
        seen.add(id(ev))
        out.append(ev)
        if isinstance(ev.data, SubFlowEvent) and not ev.data.res_flowchart_name:
            sub = entries.get(ev.data.entry_point_name)
            if sub is not None and sub.main_event is not None:
                visit(sub.main_event.v)
        for nxt in next_events(ev):
            visit(nxt)

    visit(entries[entry_name].main_event.v)
    return out


def _simulate(chart, entry_name, choices):
    """Simulate one deterministic path through ``chart`` (following local sub-flows).

    Returns list of ('action', actor, action, params) and ('subflow', res, ep, params).
    """
    from evfl.event import ActionEvent, ForkEvent, JoinEvent, SubFlowEvent, SwitchEvent
    entries = {e.name: e for e in chart.entry_points}
    trace = []

    def run_from(ev, stop_at=None):
        cur = ev
        while cur is not None and cur is not stop_at:
            d = cur.data
            if isinstance(d, ActionEvent):
                params = dict(d.params.data) if d.params is not None else None
                trace.append(('action', str(d.actor.v.identifier), d.actor_action.v.v, params))
                cur = d.nxt.v if d.nxt is not None else None
            elif isinstance(d, SwitchEvent):
                qname = d.actor_query.v.v
                key = choices.get((cur.name, qname), choices.get(qname))
                case = d.cases.get(key)
                cur = case.v if case is not None else None
            elif isinstance(d, ForkEvent):
                join = d.join.v if d.join is not None else None
                for fork in d.forks:
                    run_from(fork.v, stop_at=join)
                cur = join
            elif isinstance(d, JoinEvent):
                cur = d.nxt.v if d.nxt is not None else None
            elif isinstance(d, SubFlowEvent):
                params = dict(d.params.data) if d.params is not None else None
                if not d.res_flowchart_name:
                    sub = entries[d.entry_point_name]
                    run_from(sub.main_event.v)
                else:
                    trace.append(('subflow', d.res_flowchart_name, d.entry_point_name, params))
                cur = d.nxt.v if d.nxt is not None else None
            else:
                raise AssertionError(f'Unhandled event type: {type(d)}')

    run_from(entries[entry_name].main_event.v)
    return trace


def _count_toasts(trace):
    """Total HUD toasts emitted (direct PickUpWindow + patched GetPouchContent calls)."""
    pouch_toast_entries = {
        'GetPouchContent',
        'GetPouchContentByActorName',
        'GetPouchContentByActorNameForTreasureBox',
        'GetPouchContentByActorNameForShowPickUpWindow',
        'GetPouchContentByActorName_ForGetInEvent',
        'DisplayGetByActorName',
    }
    direct = sum(
        1 for kind, a, b, _ in trace
        if kind == 'action' and a == 'UISystemActor' and b == 'EventTriggerRequestOpenPickUpWindow'
    )
    via_pouch = sum(
        1 for kind, res, ep, _ in trace
        if kind == 'subflow' and res == 'GetPouchContent' and ep in pouch_toast_entries
    )
    return direct + via_pouch


@unittest.skipUnless(NUP, 'OOT_NUP absent')
class ToastChestsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from oot_rando.formats.inspect_nup import Nup
        from oot_rando.formats.inspect_resources import decompress, dictionaries
        from oot_rando.game.world_maps import effective_members
        cls.nup = Nup(NUP)
        cls.dicts = dictionaries(cls.nup)
        cls.members = effective_members(cls.nup)
        cls._decompress = staticmethod(decompress)

    @classmethod
    def tearDownClass(cls):
        cls.nup.stream.close()

    def _flow(self, path):
        return self._decompress(self.nup.read(self.members[path]), self.dicts)

    def test_big_chest_toasts_non_blocking_and_deduped(self):
        from evfl.common import Argument
        from evfl.event import ActionEvent, SubFlowEvent

        source = self._flow(toast_chests.BIG_CHEST_FLOW)
        patched, report = toast_chests.patch_big_chest_toasts(source)
        json.dumps(report)
        chart = parse_flow(patched).flowchart

        for ep_name in ('Success', 'SuccessForMiniGame', 'Success_'):
            events = _walk_local(chart, ep_name)
            for ev in events:
                if isinstance(ev.data, ActionEvent):
                    actor = str(ev.data.actor.v.identifier)
                    act = ev.data.actor_action.v.v
                    params = dict(ev.data.params.data) if ev.data.params is not None else {}
                    self.assertNotEqual(actor, 'Player_Event', f'Blocking player action {ev.name}:{act}')
                    self.assertNotEqual(actor, 'EventCamera', f'Camera hijack {ev.name}:{act}')
                    self.assertNotEqual(actor, 'Npc_Navi', f'Navi hijack {ev.name}:{act}')
                    self.assertNotEqual((actor, act), ('SystemTextNPC', 'EventTalk'))
                    self.assertNotEqual(act, 'EventTriggerModelBindForItemGetDemo')
                    if act == 'EventWait' and ev.name != 'Event1':
                        # Event1 is only the vanilla no-starter error branch (ExistEventStarter == False).
                        self.assertLessEqual(params.get('Frames', 0), 1, f'Long wait {ev.name}: {params}')
                elif isinstance(ev.data, SubFlowEvent):
                    self.assertNotEqual(ev.data.entry_point_name, 'Success_PlayerPerform')
                    self.assertNotEqual(ev.data.entry_point_name, 'OpenActionGuideSceen')

        # Lid animations are non-blocking and fanfare has no intro delay.
        lids = [e for e in chart.events if isinstance(e.data, ActionEvent)
                and e.data.actor_action.v.v == 'EventPlayAS' and e.data.params is not None
                and e.data.params.data.get('ASName') in toast_chests.CHEST_LID_ANIMATIONS]
        self.assertEqual(len(lids), 2)
        self.assertTrue(all(e.data.params.data['IsWaitEnd'] is False for e in lids))

        # 1. Native Dungeon Map (case 0): grants map, 1 toast, sets menu category, autosaves, no modal guide.
        map_trace = _simulate(chart, 'Success', {
            'EventQueryExistEventStarter': 0,
            'EventQueryPlayerIsChild': 0,
            'EventQueryTreasureBoxIsDungeonCommonItemInside': 0,
            'EventQueryTreasureBoxCheckActorName': 99,
            'EventQueryIsBool': 1,
        })
        self.assertEqual(_count_toasts(map_trace), 1)
        actions = [(a, b) for k, a, b, _ in map_trace if k == 'action']
        self.assertIn(('GameSystemActor', 'EventGetDungeonMap'), actions)
        self.assertIn(('TreasureBox_EventStarter', 'EventTriggerTreasureBoxOpened'), actions)
        self.assertIn(('UISystemActor', 'EventTriggerSetCurrentMenuCategory'), actions)
        self.assertIn(('GameSystemActor', 'EventTriggerRequestAutoSave'), actions)
        toast_params = next(p for k, a, b, p in map_trace if k == 'action' and b == 'EventTriggerRequestOpenPickUpWindow')
        self.assertIsInstance(toast_params['ActorName'], Argument)
        self.assertEqual(toast_params['ActorName'], 'ContentName')

        # 2. Native Boss Key (case 2): grants boss key + UI, 0-frame wait, 1 toast, CheckHeart, ActionGuide, autosave.
        bk_trace = _simulate(chart, 'Success', {
            'EventQueryExistEventStarter': 0,
            'EventQueryPlayerIsChild': 1,
            'EventQueryTreasureBoxIsDungeonCommonItemInside': 2,
            'EventQueryTreasureBoxCheckActorName': 99,
            'EventQueryIsBool': 1,
        })
        self.assertEqual(_count_toasts(bk_trace), 1)
        bk_actions = [(a, b) for k, a, b, _ in bk_trace if k == 'action']
        bk_subs = [(r, ep) for k, r, ep, _ in bk_trace if k == 'subflow']
        self.assertIn(('GameSystemActor', 'EventGetDungeonBossKey'), bk_actions)
        self.assertIn(('UISystemActor', 'EventTriggerSetDisplayBossKey'), bk_actions)
        self.assertIn(('Dm_SY_Get', 'CheckHeart'), bk_subs)
        self.assertIn(('ActionGuide', 'ActionGuide'), bk_subs)

        # 3. Pouch item (case 4) normal & minigame, magic (case 7) & non-magic (case 99): 1 toast, MPOpen on 7/8.
        for entry_name, is_mini_case in (('Success', 1), ('SuccessForMiniGame', 0)):
            for actor_case, want_mp in ((99, False), (7, True)):
                tr = _simulate(chart, entry_name, {
                    'EventQueryExistEventStarter': 0,
                    'EventQueryPlayerIsChild': 0,
                    'EventQueryTreasureBoxIsDungeonCommonItemInside': 4,
                    'EventQueryCanAddToPorch': 0,
                    'EventQueryIsBool': is_mini_case,
                    'EventQueryTreasureBoxCheckActorName': actor_case,
                })
                self.assertEqual(_count_toasts(tr), 1)
                subs = [(r, ep) for k, r, ep, _ in tr if k == 'subflow']
                self.assertEqual(('Dm_SY_Get', 'MPOpen') in subs, want_mp)
                self.assertIn(('Dm_SY_Get', 'CheckHeart'), subs)
                self.assertIn(('ActionGuide', 'ActionGuide'), subs)

        # 4. Pouch full (CanAddToPorch=2): 1 toast via DisplayGetByActorName.
        full_trace = _simulate(chart, 'Success', {
            'EventQueryExistEventStarter': 0,
            'EventQueryPlayerIsChild': 0,
            'EventQueryTreasureBoxIsDungeonCommonItemInside': 4,
            'EventQueryCanAddToPorch': 2,
            'EventQueryTreasureBoxCheckActorName': 99,
            'EventQueryIsBool': 1,
        })
        self.assertEqual(_count_toasts(full_trace), 1)

        with self.assertRaises(ValueError):
            toast_chests.patch_big_chest_toasts(patched)
        quick_raw, _ = qol_patches.quick_chest(source)
        with self.assertRaises(ValueError):
            toast_chests.patch_big_chest_toasts(quick_raw)

    def test_small_chest_toasts_non_blocking_and_deduped(self):
        from evfl.event import ActionEvent, SubFlowEvent

        source = self._flow(toast_chests.SMALL_CHEST_FLOW)
        patched, report = toast_chests.patch_small_chest_toasts(source)
        json.dumps(report)
        chart = parse_flow(patched).flowchart

        # Success_ starts with the 3 non-awaited lid steps directly into Pack_ItemDisplay (no GetAnimationAction).
        cur = next(e for e in chart.entry_points if e.name == 'Success_').main_event.v
        head = []
        while cur is not None and len(head) < 4:
            head.append(cur.data.entry_point_name if isinstance(cur.data, SubFlowEvent) else cur.data.actor_action.v.v)
            cur = cur.data.nxt.v if cur.data.nxt is not None else None
        self.assertEqual(head, list(toast_chests.SMALL_CHEST_STEPS) + ['Pack_ItemDisplay'])

        for ep_name in ('Success', 'Success_MidoHouse', 'SuccessForMiniGame', 'Success_'):
            events = _walk_local(chart, ep_name)
            for ev in events:
                if isinstance(ev.data, ActionEvent):
                    actor = str(ev.data.actor.v.identifier)
                    act = ev.data.actor_action.v.v
                    params = dict(ev.data.params.data) if ev.data.params is not None else {}
                    self.assertNotEqual(actor, 'Player_Event', f'Blocking player action {ev.name}:{act}')
                    self.assertNotEqual(actor, 'EventCamera', f'Camera hijack {ev.name}:{act}')
                    self.assertNotEqual(actor, 'Npc_Navi', f'Navi hijack {ev.name}:{act}')
                    self.assertNotEqual((actor, act), ('SystemTextNPC', 'EventTalk'))
                    self.assertNotEqual(act, 'EventTriggerModelBindForItemGetDemo')
                    if act == 'EventWait' and ev.name != 'Event1':
                        # Event1 is only the vanilla no-starter error branch (ExistEventStarter == False).
                        self.assertLessEqual(params.get('Frames', 0), 1, f'Long wait {ev.name}: {params}')
                elif isinstance(ev.data, SubFlowEvent):
                    self.assertNotIn(ev.data.entry_point_name,
                                     ('Open', 'GetAnimationAction', 'Dm_SY_Get_Camera', 'Navi_GetBig'))

        # Normal pouch item & native small key: 1 toast, SmallKey UI on key=0, chest flag, CheckHeart, ActionGuide, autosave.
        for key_case, want_key_ui in ((1, False), (0, True)):
            tr = _simulate(chart, 'Success', {
                'EventQueryCanAddToPorch': 0,
                'EventQueryIsBool': 1,
                'EventQueryIsSmallKey': key_case,
            })
            self.assertEqual(_count_toasts(tr), 1)
            actions = [(a, b) for k, a, b, _ in tr if k == 'action']
            subs = [(r, ep) for k, r, ep, _ in tr if k == 'subflow']
            self.assertEqual(('UISystemActor', 'EventTriggerSetDisplaySmallKey') in actions, want_key_ui)
            self.assertIn(('TreasureBox_EventStarter', 'EventTriggerTreasureBoxOpened'), actions)
            self.assertIn(('GameSystemActor', 'EventTriggerRequestAutoSave'), actions)
            self.assertIn(('Dm_SY_Get', 'CheckHeart'), subs)
            self.assertIn(('ActionGuide', 'ActionGuide'), subs)

        # Minigame & full-pouch paths also emit exactly 1 toast.
        mini_tr = _simulate(chart, 'SuccessForMiniGame', {
            'EventQueryCanAddToPorch': 0, 'EventQueryIsBool': 0, 'EventQueryIsSmallKey': 1,
        })
        self.assertEqual(_count_toasts(mini_tr), 1)
        full_tr = _simulate(chart, 'Success', {
            'EventQueryCanAddToPorch': 2, 'EventQueryIsBool': 1, 'EventQueryIsSmallKey': 1,
        })
        self.assertEqual(_count_toasts(full_tr), 1)

        # Existing event parameters untouched; only the 3 cloned lid actions added.
        orig_params = params_by_event(parse_flow(source))
        new_params = params_by_event(parse_flow(patched))
        self.assertEqual({k: v for k, v in new_params.items() if k in orig_params}, orig_params)
        self.assertEqual(sorted(set(new_params) - set(orig_params)), sorted(report['added']))

        with self.assertRaises(ValueError):
            toast_chests.patch_small_chest_toasts(patched)
        quick_raw, _ = qol_patches.quick_small_chest(source)
        with self.assertRaises(ValueError):
            toast_chests.patch_small_chest_toasts(quick_raw)

    def test_chest_flags_add_entries_composes_cleanly(self):
        for flow_path, patch_fn, ep_base in (
            (toast_chests.BIG_CHEST_FLOW, toast_chests.patch_big_chest_toasts, 'Success'),
            (toast_chests.SMALL_CHEST_FLOW, toast_chests.patch_small_chest_toasts, 'Success'),
            (toast_chests.SMALL_CHEST_FLOW, toast_chests.patch_small_chest_toasts, 'SuccessForMiniGame'),
        ):
            vanilla = self._flow(flow_path)
            vanilla_calls = {f for f, _ in event_info.entry_calls(vanilla, ep_base)}
            toasted, _ = patch_fn(vanilla)
            records = [{
                'event': 'RandoChest_Test01',
                'entry': ep_base,
                'flow': flow_path,
                'flag': 'RandoCheck.deadbeef01234567.Test#Chest',
            }]
            combined = chest_flags.add_entries(toasted, records)
            chart = parse_flow(combined).flowchart
            index_of = {ev: idx for idx, ev in enumerate(chart.events)}
            for ep in chart.entry_points:
                main = ep.main_event.v if ep.main_event is not None else None
                want = [index_of[ev] for ev in toast_chests._reachable_subflows(main)]
                self.assertEqual(list(ep._sub_flow_event_indices), want, f'Mismatch on {flow_path}:{ep.name}')

            # No new external flowchart dependencies introduced beyond vanilla.
            patched_calls = {f for f, _ in event_info.entry_calls(combined, 'RandoChest_Test01')}
            self.assertTrue(patched_calls <= vanilla_calls, f'{patched_calls} not subset of {vanilla_calls}')


if __name__ == '__main__':
    unittest.main()
