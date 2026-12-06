"""Tests for non-blocking HUD pickup toasts in ``GetPouchContent`` and ``ActionGuide``."""
from __future__ import annotations

import _src_path  # noqa: F401
import functools
import json
import os
import unittest

from evfl.common import Argument
from evfl.event import ActionEvent, SubFlowEvent

from oot_rando.formats.evfl_tools import case_target, event_params_of, links_to, parse_flow
from oot_rando.patching import bow_gated_arrows, fake_traps, key_adapter, progressive, qol_patches, story_fixes
from oot_rando.patching.event_info import entry_calls, entry_transitions, reachable
from oot_rando.patching.toast_pouch_guide import (
    ACTION_GUIDE_FLOW,
    GET_POUCH_CONTENT_FLOW,
    GUIDE_ENTRIES,
    MODAL_GUIDE_TAILS,
    OCARINA_GUIDE_ENTRY,
    POUCH_TOAST_ENTRIES,
    patch_action_guide_toasts,
    patch_get_pouch_content,
)

NUP = os.environ.get('OOT_NUP')


@functools.cache
def _flow_raw(path: str) -> bytes:
    from oot_rando.formats.inspect_nup import Nup
    from oot_rando.formats.inspect_resources import decompress, dictionaries
    from oot_rando.game.world_maps import effective_members

    nup = Nup(NUP)
    try:
        dicts = dictionaries(nup)
        members = effective_members(nup)
        return decompress(nup.read(members[path]), dicts)
    finally:
        nup.stream.close()


def _intra_flow_events(chart, entry_name: str, stop_entries: set[str] = frozenset()) -> list:
    """All events reachable from ``entry_name``, following same-flowchart subflows unless in ``stop_entries``."""
    entries = {e.name: e for e in chart.entry_points}
    seen_entries: set[str] = set()
    seen_events: set[int] = set()
    out = []
    stack = [entries[entry_name]]
    while stack:
        ep = stack.pop()
        if ep.name in seen_entries or ep.main_event.v is None:
            continue
        seen_entries.add(ep.name)
        for ev in reachable(ep.main_event.v):
            if id(ev) not in seen_events:
                seen_events.add(id(ev))
                out.append(ev)
            if isinstance(ev.data, SubFlowEvent) and not ev.data.res_flowchart_name:
                sub = ev.data.entry_point_name
                if sub in entries and sub not in stop_entries:
                    stack.append(entries[sub])
    return out


def _expected_subflow_indices(chart, entry) -> list[int]:
    if entry.main_event.v is None:
        return []
    reached = {id(ev) for ev in reachable(entry.main_event.v)}
    return [i for i, ev in enumerate(chart.events) if id(ev) in reached and isinstance(ev.data, SubFlowEvent)]


@unittest.skipUnless(NUP, 'OOT_NUP is required for event flow inspection tests')
class TestToastPouchGuide(unittest.TestCase):
    def test_patch_get_pouch_content(self):
        raw = _flow_raw(GET_POUCH_CONTENT_FLOW)
        patched, report = patch_get_pouch_content(raw)
        self.assertEqual(json.loads(json.dumps(report))['flow'], GET_POUCH_CONTENT_FLOW)
        with self.assertRaises(ValueError):
            patch_get_pouch_content(patched)

        chart = parse_flow(patched).flowchart
        entries = {e.name: e for e in chart.entry_points}
        events = {e.name: e for e in chart.events}

        # GetPouchContent: Event11 -> Toast -> Banner -> SetHavePlayedGetEvent -> Event82 -> Event0 -> Event83 -> Event67 -> Event68
        toast_get = events['Event11'].data.nxt.v
        banner_get = toast_get.data.nxt.v
        played_get = banner_get.data.nxt.v
        self.assertEqual(toast_get.name, 'RandoToast_GetPouchContent')
        self.assertEqual(toast_get.data.actor.v.identifier.name, 'UISystemActor')
        self.assertEqual(toast_get.data.actor_action.v.v, 'EventTriggerRequestOpenPickUpWindow')
        self.assertEqual(event_params_of(toast_get), {'ActorName': Argument('ActorName')})
        self.assertEqual(banner_get.name, 'RandoBanner_GetPouchContent')
        self.assertEqual(banner_get.data.actor_action.v.v, 'EventTriggerRequestOpenSimpleInfo')
        self.assertEqual(event_params_of(banner_get), {'Type': 27})
        self.assertEqual(played_get.name, 'RandoPlayed_GetPouchContent')
        self.assertEqual(played_get.data.actor_action.v.v, 'EventTriggerSetHavePlayedGetEvent')
        self.assertIsNone(played_get.data.params)
        self.assertIs(played_get.data.nxt.v, events['Event82'])
        self.assertIs(events['Event82'].data.nxt.v, events['Event0'])
        self.assertEqual(events['Event0'].data.actor_action.v.v, 'EventTriggerAddOrRemovePouchContent')
        self.assertIs(events['Event0'].data.nxt.v, events['Event83'])
        self.assertIs(events['Event83'].data.nxt.v, events['Event67'])
        self.assertIs(case_target(events['Event67'], 0), events['Event68'])
        self.assertEqual(events['Event68'].data.actor_action.v.v, 'EventTriggerRequestAutoSave')

        # DisplayGetByActorName & DisplayRutoGetByActorName: toast + banner + played -> None
        for ep_name, head_name, toast_name, banner_name, played_name in (
            ('DisplayGetByActorName', 'Event15', 'RandoToast_DisplayGet', 'RandoBanner_DisplayGet', 'RandoPlayed_DisplayGet'),
            ('DisplayRutoGetByActorName', 'Event31', 'RandoToast_DisplayRuto', 'RandoBanner_DisplayRuto', 'RandoPlayed_DisplayRuto'),
        ):
            self.assertIs(entries[ep_name].main_event.v, events[head_name])
            toast_ev = events[head_name].data.nxt.v
            banner_ev = toast_ev.data.nxt.v
            played_ev = banner_ev.data.nxt.v
            self.assertEqual((toast_ev.name, banner_ev.name, played_ev.name), (toast_name, banner_name, played_name))
            self.assertEqual(toast_ev.data.actor_action.v.v, 'EventTriggerRequestOpenPickUpWindow')
            self.assertEqual(event_params_of(toast_ev), {'ActorName': Argument('ActorName')})
            self.assertEqual(banner_ev.data.actor_action.v.v, 'EventTriggerRequestOpenSimpleInfo')
            self.assertEqual(event_params_of(banner_ev), {'Type': 27})
            self.assertEqual(played_ev.data.actor_action.v.v, 'EventTriggerSetHavePlayedGetEvent')
            self.assertIsNone(played_ev.data.nxt.v)

        # Bottle refills: Event12/20 set bottle target -> SimpleInfo(27) + Played -> Event3 / None!
        banner_empty = events['Event12'].data.nxt.v
        played_empty = banner_empty.data.nxt.v
        self.assertEqual(banner_empty.name, 'RandoBanner_PushEmptyBottle')
        self.assertEqual(banner_empty.data.actor_action.v.v, 'EventTriggerRequestOpenSimpleInfo')
        self.assertEqual(event_params_of(banner_empty), {'Type': 27})
        self.assertEqual(played_empty.name, 'RandoPlayed_PushEmptyBottle')
        self.assertEqual(played_empty.data.actor_action.v.v, 'EventTriggerSetHavePlayedGetEvent')
        self.assertIs(played_empty.data.nxt.v, events['Event3'])
        self.assertEqual(events['Event3'].data.actor_action.v.v, 'EventTriggerPushToEmptyBottle')

        banner_sel = events['Event20'].data.nxt.v
        played_sel = banner_sel.data.nxt.v
        self.assertEqual(banner_sel.name, 'RandoBanner_PushSelectedBottle')
        self.assertEqual(banner_sel.data.actor_action.v.v, 'EventTriggerRequestOpenSimpleInfo')
        self.assertEqual(event_params_of(banner_sel), {'Type': 27})
        self.assertEqual(played_sel.name, 'RandoPlayed_PushSelectedBottle')
        self.assertEqual(played_sel.data.actor_action.v.v, 'EventTriggerSetHavePlayedGetEvent')
        self.assertIsNone(played_sel.data.nxt.v)

        # CloseRupeeUIIfNeed: 60-frame Event100 bypassed to 1-frame Event61 -> Event81
        self.assertIs(case_target(events['Event99'], 0), events['Event61'])
        self.assertIs(case_target(events['Event99'], 1), events['Event61'])
        self.assertEqual(event_params_of(events['Event61'])['Frames'], 1)

        # Zero modal dialogs, zero OpenGetWindow* subflows, and zero >1-frame waits across all active entries
        checked_entries = (
            *POUCH_TOAST_ENTRIES,
            'GetPouchContentByActorName',
            'GetPouchContentByActorNameForTreasureBox',
            'GetPouchContentByActorName_ForGetInEvent',
            'GetPouchContentByActorNameForShowPickUpWindow',
            'OpenRupeeUIIfNeed',
            'CloseRupeeUIIfNeed',
        )
        for ep_name in checked_entries:
            walked = _intra_flow_events(chart, ep_name)
            for ev in walked:
                if isinstance(ev.data, ActionEvent):
                    act = ev.data.actor_action.v.v
                    self.assertNotIn(
                        act,
                        {'EventTalk', 'EventCloseMessageDialog', 'EventManualRequestAutoSaveCaption'},
                        f'{ep_name} still reaches modal action {ev.name}:{act}',
                    )
                    if act == 'EventWait':
                        self.assertLessEqual(event_params_of(ev).get('Frames', 0), 1, f'{ep_name} stalls at {ev.name}')
                elif isinstance(ev.data, SubFlowEvent):
                    self.assertFalse(
                        ev.data.entry_point_name.startswith('OpenGetWindow'),
                        f'{ep_name} still calls {ev.data.entry_point_name}',
                    )

        # Every entry point has clean, duplicate-free _sub_flow_event_indices
        for ep in chart.entry_points:
            actual = list(ep._sub_flow_event_indices)
            expected = _expected_subflow_indices(chart, ep)
            self.assertEqual(len(actual), len(set(actual)), f'Duplicate _sub_flow_event_indices on {ep.name}')
            self.assertEqual(set(actual), set(expected), f'Stale _sub_flow_event_indices on {ep.name}')

    def test_action_guide_converter_bow_gate_and_toasts(self):
        raw = _flow_raw(ACTION_GUIDE_FLOW)
        tokens = ['Item_Prog_Bow_1', 'Item_Prog_Hookshot_1', 'Item_Prog_Strength_1']
        raw, _ = qol_patches.ocarina_guide_on_get(raw)
        raw, _ = progressive.add_converter(raw, tokens)
        raw, _ = bow_gated_arrows.add_bow_gate(raw)
        patched, report = patch_action_guide_toasts(raw)
        self.assertEqual(json.loads(json.dumps(report))['flow'], ACTION_GUIDE_FLOW)
        with self.assertRaises(ValueError):
            patch_action_guide_toasts(patched)

        chart = parse_flow(patched).flowchart
        entries = {e.name: e for e in chart.entry_points}
        events = {e.name: e for e in chart.events}

        for tail in MODAL_GUIDE_TAILS:
            self.assertEqual(links_to(chart, events[tail]), [])

        progressive.check_converter(entries[progressive.CONVERTER_ENTRY], tokens)
        self.assertIn(bow_gated_arrows.GATE_ENTRY, entries)
        self.assertIs(entries[OCARINA_GUIDE_ENTRY].main_event.v, events['Event53'])
        self.assertIn('Dm_SY_Ocarina', entry_transitions(patched, 'ActionGuide'))
        self.assertIn(('GetPouchContent', 'GetPouchContentByActorName'), entry_calls(patched, 'ActionGuide'))
        self.assertIn(('GetPouchContent', 'GetPouchContentByActorName'), entry_calls(patched, 'ActionGuideForShop'))

        for ep_name in GUIDE_ENTRIES:
            walked = _intra_flow_events(chart, ep_name, stop_entries={OCARINA_GUIDE_ENTRY})
            walked_names = {ev.name for ev in walked}
            self.assertFalse(walked_names & set(MODAL_GUIDE_TAILS))
            for ev in walked:
                if isinstance(ev.data, SubFlowEvent) and not ev.data.res_flowchart_name:
                    self.assertNotIn(
                        ev.data.entry_point_name,
                        {'OpenActionGuideSceen', 'OpenActionGuideSceenForce'},
                        f'{ep_name} still opens generic modal guide via {ev.name}',
                    )
            actual = list(entries[ep_name]._sub_flow_event_indices)
            self.assertEqual(len(actual), len(set(actual)))
            self.assertEqual(set(actual), set(_expected_subflow_indices(chart, entries[ep_name])))

        # Execute ActionGuide and ActionGuideForShop via FlowRun to prove hooks run and terminate cleanly at None
        from tests.test_progressive import FlowRun

        pouch_names = {actor: progressive.pouch_name(actor) for tiers in progressive.PROGRESSIVE.values() for actor in tiers}
        runner = FlowRun(patched, pouch_names)
        runner.add('Item_Arrow_Fire')
        runner.run('ActionGuide')
        self.assertEqual(runner.pouch['Item_Held_Fire'], 1)
        self.assertEqual(runner.pouch['Item_Arrow_Fire'], 0)
        runner.add('Item_Prog_Bow_1')
        runner.run('ActionGuideForShop')
        self.assertEqual(runner.level('Bow'), 0)
        self.assertEqual(runner.windows, ['Item_Range_Bow'])
        self.assertEqual(runner.pouch['Item_Held_Fire'], 0)
        self.assertEqual(runner.pouch['Item_Arrow_Fire'], 1)

    def test_action_guide_full_six_hook_pipeline(self):
        raw = _flow_raw(ACTION_GUIDE_FLOW)
        tokens = ['Item_Prog_Slingshot_1', 'Item_Prog_Wallet_1']
        keys = [
            {
                'actor': 'Item_KeyRing_Forest',
                'kind': 'ring',
                'count': 5,
                'gamedata': 'DungeonInfo.ForestTemple.SmallKeyNum',
                'applied': 'RandoKeyRing.ForestTemple',
            }
        ]
        traps = [{'actor': 'Item_Trap_Bow', 'flag': 'RandoTrap.Bow'}]

        raw, _ = qol_patches.ocarina_guide_on_get(raw)
        raw, _ = key_adapter.add_key_hook(raw, keys)
        raw, _ = fake_traps.add_trap_hook(raw, traps)
        raw, _ = progressive.add_converter(raw, tokens)
        raw, _ = bow_gated_arrows.add_bow_gate(raw)
        raw, _ = story_fixes.zelda_escape_on_item_get(raw, story_fixes.STONE_SETS['all'])
        patched, _ = patch_action_guide_toasts(raw)

        chart = parse_flow(patched).flowchart
        entries = {e.name: e for e in chart.entry_points}
        events = {e.name: e for e in chart.events}
        for tail in MODAL_GUIDE_TAILS:
            self.assertEqual(links_to(chart, events[tail]), [])

        ag_walked = {ev.name for ev in _intra_flow_events(chart, 'ActionGuide', stop_entries={OCARINA_GUIDE_ENTRY})}
        for expected_hook in (
            'RandoDoorStonesStarted',
            'RandoBowGateRun_ActionGuide',
            'RandoProgRun_ActionGuide',
            'RandoTrapGot_Bow',
            'RandoKeyHeld_KeyRing_Forest',
            'RandoOcarinaHeld',
            'RandoOcarinaTimeHeld',
            'RandoOcarinaGuide',
        ):
            self.assertIn(expected_hook, ag_walked)
        self.assertNotIn('Event44', ag_walked)
        self.assertNotIn('Event88', ag_walked)

        shop_walked = {ev.name for ev in _intra_flow_events(chart, 'ActionGuideForShop')}
        self.assertIn('RandoBowGateRun_ActionGuideForShop', shop_walked)
        self.assertIn('RandoProgRun_ActionGuideForShop', shop_walked)
        self.assertNotIn('Event88', shop_walked)

        for ep_name in GUIDE_ENTRIES:
            actual = list(entries[ep_name]._sub_flow_event_indices)
            self.assertEqual(len(actual), len(set(actual)))
            self.assertEqual(set(actual), set(_expected_subflow_indices(chart, entries[ep_name])))

    def test_action_guide_direct_entry_noop_fallback(self):
        # Covers standalone QoL / vanilla where ActionGuideForShop (or both) still points directly to Event88/Event44.
        for prep in (lambda r: r, lambda r: qol_patches.ocarina_guide_on_get(r)[0]):
            raw = prep(_flow_raw(ACTION_GUIDE_FLOW))
            patched, report = patch_action_guide_toasts(raw)
            self.assertEqual(json.loads(json.dumps(report))['guides'], list(GUIDE_ENTRIES))
            chart = parse_flow(patched).flowchart
            entries = {e.name: e for e in chart.entry_points}
            events = {e.name: e for e in chart.events}
            for tail in MODAL_GUIDE_TAILS:
                self.assertEqual(links_to(chart, events[tail]), [])
            for ep_name in GUIDE_ENTRIES:
                self.assertIsNotNone(entries[ep_name].main_event.v)
                actual = list(entries[ep_name]._sub_flow_event_indices)
                self.assertEqual(len(actual), len(set(actual)))
                self.assertEqual(set(actual), set(_expected_subflow_indices(chart, entries[ep_name])))
            self.assertIs(entries[OCARINA_GUIDE_ENTRY].main_event.v, events['Event53'])


if __name__ == '__main__':
    unittest.main()
