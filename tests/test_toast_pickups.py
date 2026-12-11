"""Tests for non-blocking HUD toast item pickups (freestanding, event, and shop gets)."""
import _src_path  # noqa: F401
import inspect
import os
import unittest

from evfl.common import Argument
from evfl.event import ActionEvent, SubFlowEvent, SwitchEvent

from oot_rando.formats.evfl_tools import parse_flow
from oot_rando.patching import ap_mailbox, event_info, shop_bottles, toast_pickups

NUP = os.environ.get('OOT_NUP')


def _assert_clean_subflow_indices(testcase, chart, entry):
    actual = entry._sub_flow_event_indices
    expected = {
        chart.events.index(ev)
        for ev in event_info.reachable(entry.main_event.v)
        if isinstance(ev.data, SubFlowEvent) or type(ev.data).__name__ == 'SubFlowSwitchEvent'
    }
    testcase.assertEqual(len(actual), len(set(actual)))
    testcase.assertEqual(set(actual), expected)


def _full_walk(chart, entry_name):
    """Walk an entry point including internal (same-flowchart) sub-flows."""
    entries = {e.name: e for e in chart.entry_points}
    seen_events, seen_entries, result = set(), {entry_name}, []
    stack = [entries[entry_name].main_event.v]
    while stack:
        for ev in event_info.reachable(stack.pop()):
            if ev.name in seen_events:
                continue
            seen_events.add(ev.name)
            result.append(ev)
            if isinstance(ev.data, SubFlowEvent) and not ev.data.res_flowchart_name:
                target = ev.data.entry_point_name
                if target in entries and target not in seen_entries:
                    seen_entries.add(target)
                    stack.append(entries[target].main_event.v)
    return result


def _actions_of(events):
    return [
        (str(ev.data.actor.v.identifier), ev.data.actor_action.v.v, dict(ev.data.params.data) if ev.data.params else None)
        for ev in events
        if isinstance(ev.data, ActionEvent)
    ]


def _subflows_of(events):
    return [
        (ev.data.res_flowchart_name, ev.data.entry_point_name, dict(ev.data.params.data) if ev.data.params else None)
        for ev in events
        if isinstance(ev.data, SubFlowEvent)
    ]


@unittest.skipUnless(NUP, 'OOT_NUP not set')
class ToastPickupsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from oot_rando.formats.inspect_nup import Nup
        from oot_rando.formats.inspect_resources import decompress, dictionaries
        from oot_rando.game.world_maps import effective_members

        nup = Nup(NUP)
        try:
            dicts = dictionaries(nup)
            members = effective_members(nup)
            cls.raw = {
                path: decompress(nup.read(members[path]), dicts)
                for path in (
                    toast_pickups.DM_SY_GET_FLOW,
                    toast_pickups.DM_SY_GET_WITHOUT_PLAYER_FLOW,
                    toast_pickups.DM_SY_GET_IN_EVENT_FLOW,
                    toast_pickups.DM_SY_SHOP_GET_FLOW,
                    shop_bottles.DISPLAY_SHOP_FLOW,
                    'Event/EventFlow/ActionGuide.bfevfl.zs',
                    'Event/EventFlow/Dm_SY_Ocarina.bfevfl.zs',
                    'Event/EventFlow/GetPouchContent.bfevfl.zs',
                    ap_mailbox.EVENT_SETTINGS,
                    ap_mailbox.ANALYZED,
                )
            }
        finally:
            nup.stream.close()

    def test_dm_sy_get_non_blocking_toast_and_preserved_hooks(self):
        patched, report = toast_pickups.patch_dm_sy_get(self.raw[toast_pickups.DM_SY_GET_FLOW])
        self.assertEqual(report['flow'], 'Dm_SY_Get')
        with self.assertRaises(ValueError):
            toast_pickups.patch_dm_sy_get(patched)

        chart = parse_flow(patched).flowchart
        entries = {e.name: e for e in chart.entry_points}
        for keep in ('CheckHeart', 'CheckHeart_Shop', 'MPOpen'):
            self.assertIn(keep, entries)
        for ep_name in ('Dm_SY_Get', 'PouchAddItem', 'CheckHeart', 'CheckHeart_Shop', 'MPOpen'):
            _assert_clean_subflow_indices(self, chart, entries[ep_name])

        # Walk CheckHeart, CheckHeart_Shop, and MPOpen: only tiny 2f/3f UI reserve/commit
        # settle waits are allowed (no 30f/100f/120f freezes), and gauge animations wait to commit.
        main_events = event_info.reachable(entries['Dm_SY_Get'].main_event.v) + event_info.reachable(entries['PouchAddItem'].main_event.v)
        for sub_ep in ('CheckHeart', 'CheckHeart_Shop', 'MPOpen'):
            sub_reached = event_info.reachable(entries[sub_ep].main_event.v)
            sub_waits = [params.get('Frames', 0) for _, act, params in _actions_of(sub_reached) if act == 'EventWait']
            self.assertTrue(sub_waits, f'Missing UI settle EventWait in {sub_ep}')
            self.assertTrue(
                all(1 <= int(frames) <= 3 for frames in sub_waits),
                f'Unexpected long EventWait {sub_waits} in {sub_ep}',
            )
            for _, act, params in _actions_of(sub_reached):
                if act == 'EventStartRecoverOrAddHeartGauge':
                    self.assertIs(params.get('IsWaitEnd'), False, f'{sub_ep}:{act} must stay non-blocking')
                elif act == 'EventBornMPGauge':
                    self.assertIs(params.get('IsWaitEnd'), True, f'{sub_ep}:{act} must commit MP HUD')
        actors_used = {a for a, _, _ in _actions_of(main_events)}
        self.assertNotIn('Player_Event', actors_used)
        self.assertNotIn('EventCamera', actors_used)
        # Only the 2-frame RandoToast_WaitPouch settle wait before ActionGuide is allowed (no blocking waits).
        waits = [(ev.name, dict(ev.data.params.data)) for ev in main_events
                 if isinstance(ev.data, ActionEvent) and ev.data.actor_action.v.v == 'EventWait']
        self.assertEqual(waits, [('RandoToast_WaitPouch', {'Frames': 2, 'IsWaitEnd': True})])
        self.assertFalse(any(act == 'EventTriggerModelBindForItemGetDemo' for _, act, _ in _actions_of(main_events)))

        actions = _actions_of(main_events)
        subs = _subflows_of(main_events)
        self.assertIn(('PouchContentGuestPerformer', 'EventGoOffstageForUser', {
            'IsSleepXLink': True, 'ExecuteSetSpeedZeroEveryFrame': False, 'IsRidingTargetGoOffstage': False, 'IsWaitEnd': False,
        }), actions)
        self.assertIn(('PouchContentGuestPerformer', 'EventTriggerGetFirstExpansionMaxNumActor', None), actions)
        self.assertIn(('PouchContentGuestPerformer', 'EventTriggerAddOwnToPouch', None), actions)
        self.assertIn(('PouchContentGuestPerformer', 'EventTriggerRequestDeath', {'DeathReason': 10}), actions)
        self.assertIn(('GameSystemActor', 'EventTriggerRequestAutoSave', None), actions)

        self.assertIn(('PouchContentGuestPerformer', 'EventTriggerSetOwnNameToMessage', None), actions)
        self.assertIn(('PouchSystemActor', 'EventTriggerSetHavePlayedGetEvent', None), actions)
        toasts = [p for a, act, p in actions if a == 'UISystemActor' and act == 'EventTriggerRequestOpenPickUpWindow']
        self.assertEqual(toasts, [])
        banners = [p for a, act, p in actions if a == 'UISystemActor' and act == 'EventTriggerRequestOpenSimpleInfo']
        self.assertEqual(banners, [])
        self.assertNotIn(('GetPouchContent', 'OpenGetWindow', None), subs)
        self.assertIn(('Get_StoneOfWater', 'StoneOfWater_GetRutoletter', None), subs)
        self.assertIn(('SubEvent_GetFireArrow', 'GetFireArrow', None), subs)
        self.assertIn(('', 'MPOpen', None), subs)
        self.assertIn(('', 'CheckHeart', {'ActorName': Argument('ActorName')}), subs)
        self.assertIn(('ActionGuide', 'ActionGuide', {'ActorName': Argument('ActorName')}), subs)

    def test_dm_sy_get_without_player_non_blocking_toast(self):
        patched, report = toast_pickups.patch_dm_sy_get_without_player(self.raw[toast_pickups.DM_SY_GET_WITHOUT_PLAYER_FLOW])
        self.assertEqual(report['flow'], 'Dm_SY_Get_WithoutPlayer')
        with self.assertRaises(ValueError):
            toast_pickups.patch_dm_sy_get_without_player(patched)

        chart = parse_flow(patched).flowchart
        entry = chart.entry_points[0]
        _assert_clean_subflow_indices(self, chart, entry)

        walked = _full_walk(chart, 'Dm_SY_Get_WithoutPlayer')
        actions = _actions_of(walked)
        subs = _subflows_of(walked)
        self.assertFalse(any(a == 'EventCamera' for a, _, _ in actions))
        waits = [(ev.name, dict(ev.data.params.data)) for ev in walked
                 if isinstance(ev.data, ActionEvent) and ev.data.actor_action.v.v == 'EventWait']
        self.assertEqual(waits, [('RandoToast_WaitPouch', {'Frames': 2, 'IsWaitEnd': True})])
        self.assertNotIn(('GetPouchContent', 'OpenGetWindow', None), subs)

        self.assertIn(('PouchContentGuestPerformer', 'EventTriggerSetOwnNameToMessage', None), actions)
        self.assertIn(('PouchSystemActor', 'EventTriggerSetHavePlayedGetEvent', None), actions)
        toasts = [p for a, act, p in actions if a == 'UISystemActor' and act == 'EventTriggerRequestOpenPickUpWindow']
        self.assertEqual(toasts, [])
        banners = [p for a, act, p in actions if a == 'UISystemActor' and act == 'EventTriggerRequestOpenSimpleInfo']
        self.assertEqual(banners, [])
        self.assertIn(('PouchContentGuestPerformer', 'EventTriggerGetFirstExpansionMaxNumActor', None), actions)
        self.assertIn(('PouchContentGuestPerformer', 'EventTriggerAddOwnToPouch', None), actions)
        self.assertIn(('PouchContentGuestPerformer', 'EventGoOffstageForUser', {
            'IsWaitEnd': False, 'IsSleepXLink': True, 'ExecuteSetSpeedZeroEveryFrame': False, 'IsRidingTargetGoOffstage': False,
        }), actions)
        self.assertIn(('PouchContentGuestPerformer', 'EventTriggerRequestDeath', {'DeathReason': 10}), actions)
        self.assertIn(('GameSystemActor', 'EventTriggerRequestAutoSave', None), actions)
        self.assertIn(('Dm_SY_Get', 'MPOpen', None), subs)
        self.assertIn(('Dm_SY_Get', 'CheckHeart', {'ActorName': Argument('ActorName')}), subs)
        self.assertIn(('ActionGuide', 'ActionGuide', {'ActorName': Argument('ActorName')}), subs)

    def test_dm_sy_get_in_event_all_entries_and_ap_mailbox_composition(self):
        orig_raw = self.raw[toast_pickups.DM_SY_GET_IN_EVENT_FLOW]
        orig_entries = [e.name for e in parse_flow(orig_raw).flowchart.entry_points]
        patched, report = toast_pickups.patch_dm_sy_get_in_event(orig_raw)
        self.assertEqual(report['flow'], 'Dm_SY_GetInEvent')
        with self.assertRaises(ValueError):
            toast_pickups.patch_dm_sy_get_in_event(patched)

        chart = parse_flow(patched).flowchart
        entries = {e.name: e for e in chart.entry_points}
        self.assertEqual([e.name for e in chart.entry_points], orig_entries)

        pose_entries = {'GetInEvent_Animation', 'TurnGetAnimation', 'SimpleShop_GetBottle', 'MaskGet', 'GetItemSwordBiggoron'}
        for ep_name in report['entries']:
            with self.subTest(entry=ep_name):
                _assert_clean_subflow_indices(self, chart, entries[ep_name])
                walked = _full_walk(chart, ep_name)
                actions = _actions_of(walked)
                subs = _subflows_of(walked)
                self.assertFalse(any(act == 'EventCreateShowItemFromActorFileName' for _, act, _ in actions))
                self.assertFalse(any(a == 'EventCamera' for a, _, _ in actions))
                fairy_gauge_eps = {'GetInEvent_GreatFairyDin', 'GetInEvent_GreatFairyCourge', 'GetInEvent_GreatFairyWisdom'}
                waits = [params.get('Frames', 0) for _, act, params in actions if act == 'EventWait']
                if ep_name in fairy_gauge_eps:
                    self.assertEqual(waits, [3])
                else:
                    self.assertEqual(waits, [])
                self.assertFalse(any(fc == 'GetPouchContent' and sub_ep.startswith('OpenGetWindow') for fc, sub_ep, _ in subs))
                toasts = [p for a, act, p in actions if a == 'UISystemActor' and act == 'EventTriggerRequestOpenPickUpWindow']
                self.assertEqual(toasts, [])
                self.assertFalse(any(fc == '' and sub_ep in pose_entries for fc, sub_ep, _ in subs))
                self.assertTrue(any(fc == 'GetPouchContent' for fc, _, _ in subs))
                if ep_name not in ('GetInEvent_FishingRod', 'GetInEvent_DemoNotLookAtTurnOff'):
                    self.assertTrue(any(fc == 'ActionGuide' and sub_ep == 'ActionGuide' for fc, sub_ep, _ in subs))

        # Verify specific critical sub-hooks in special entries.
        scrub_actions = _actions_of(_full_walk(chart, 'GetInEvent_NotTurn_2DShop'))
        self.assertTrue(any(act == 'EventTriggerAddGameDataIntToRupee' for _, act, _ in scrub_actions))
        self.assertTrue(any(act == 'EventTriggerAddOrRemovePouchContent' for _, act, _ in scrub_actions))
        chest_key_subs = _subflows_of(_full_walk(chart, 'GetInEvent_NotTurn_DisplayGet'))
        self.assertIn(('MiniGame_SequentialChoiceTreasure', 'MiniGame_SequentialChoiceTreasure_GetKey_Shop', None), chest_key_subs)
        for fade_ep in ('GetInEvent_Goron', 'GetInEvent_Zeldaletter'):
            fade_actions = _actions_of(_full_walk(chart, fade_ep))
            self.assertTrue(any(act == 'EventEventFadeOut' for _, act, _ in fade_actions))

        # Compose cleanly with ap_mailbox.add_entries and cow/verify closure requirements.
        remote = ap_mailbox.records([
            {'player': 'P2', 'location': 'Loc1', 'item': 'Boomerang'},
            {'player': 'P2', 'location': 'Loc2', 'item': 'Progressive Hookshot'},
            {'player': 'P2', 'location': 'Loc3', 'item': 'Rupees (50)'},
        ])
        add_kwargs = {'dispatch': True} if 'dispatch' in inspect.signature(ap_mailbox.add_entries).parameters else {}
        composed = ap_mailbox.add_entries(patched, remote, **add_kwargs)
        composed_entries = {e.name for e in parse_flow(composed).flowchart.entry_points}
        if hasattr(ap_mailbox, 'DISPATCH') and add_kwargs:
            self.assertIn(ap_mailbox.DISPATCH, composed_entries)
        for rec in remote:
            self.assertIn(rec['event'], composed_entries)

        flow_lookup = {
            'Dm_SY_GetInEvent': composed,
            'Dm_SY_Get': toast_pickups.patch_dm_sy_get(self.raw[toast_pickups.DM_SY_GET_FLOW])[0],
            'GetPouchContent': self.raw['Event/EventFlow/GetPouchContent.bfevfl.zs'],
            'ActionGuide': self.raw['Event/EventFlow/ActionGuide.bfevfl.zs'],
            'Dm_SY_Ocarina': self.raw['Event/EventFlow/Dm_SY_Ocarina.bfevfl.zs'],
        }
        cow_closure = event_info.closure({('Dm_SY_GetInEvent', 'GetInEvent_NotTurn_NotNpc')}, flow_lookup.get)
        for req in ('ActionGuide', 'Dm_SY_Get', 'Dm_SY_GetInEvent', 'GetPouchContent'):
            self.assertIn(req, cow_closure)

    def test_dm_sy_shop_get_and_display_shop_composition(self):
        patched_shop_get, report = toast_pickups.patch_dm_sy_shop_get(
            self.raw[toast_pickups.DM_SY_SHOP_GET_FLOW],
            extra_actors=['Item_AP_001', 'Item_Prog_Bow_1', ''],
        )
        self.assertEqual(report['flow'], 'Dm_SY_ShopGet')
        self.assertEqual(report['extra_actors'], ['Item_AP_001'])
        with self.assertRaises(ValueError):
            toast_pickups.patch_dm_sy_shop_get(patched_shop_get)

        chart = parse_flow(patched_shop_get).flowchart
        entries = {e.name: e for e in chart.entry_points}
        self.assertEqual(entries['ShopGet_Common'].main_event.v.name, 'Event9')
        for ep_name in ('ShopGet', 'ShopGet_HappyMaskShopOnly', 'ShopGet_SoldOut', 'ShopGet_Common'):
            _assert_clean_subflow_indices(self, chart, entries[ep_name])
            walked = _full_walk(chart, ep_name)
            actions = _actions_of(walked)
            self.assertFalse(any(a == 'Player_Event' for a, _, _ in actions))
            self.assertFalse(any(a == 'EventCamera' for a, _, _ in actions))
            self.assertFalse(any(act == 'EventWait' for _, act, _ in actions))
            self.assertFalse(any(act == 'EventTriggerShopItemGetDemoStart' for _, act, _ in actions))

        walked_shop = _full_walk(chart, 'ShopGet')
        actions = _actions_of(walked_shop)
        subs = _subflows_of(walked_shop)
        self.assertIn(('Npc_EventStarter', 'EventTriggerUnvisibleItemAtShop', None), actions)
        self.assertIn(('SoundSystemActor', 'EventTriggerSoundStartFanfare', {
            'GameDataName': 'Shop_SelectItemName', 'ActorName': '', 'IsEnableIntro': False,
        }), actions)
        self.assertIn(('GameDataActor', 'EventTriggerCopyGameDataString64', {
            'SrcGameDataName': 'Shop_SelectItemName', 'DstGameDataName': 'UI_MessageTargetActorName', 'Index': -1, 'SrcIndex': -1,
        }), actions)
        self.assertIn(('PouchSystemActor', 'EventTriggerSetHavePlayedGetEvent', None), actions)
        self.assertIn(('Npc_EventStarter', 'EventTriggerSetHavePlayedGetEventAtShopFlag', None), actions)
        self.assertFalse(any(fc == 'GetPouchContent' and sub_ep.startswith('OpenGetWindow') for fc, sub_ep, _ in subs))
        for expected_actor in (
            'Armor_Adult_Goron', 'Item_Boomerang', 'Item_Melody_ZeldaLullaby',
            'Item_KeyRing_ForestTemple', 'Item_BossKey_FireTemple', 'Item_Map_Deku', 'Item_Compass_Well',
            toast_pickups.forging.RECIPES[0].parts[0].actor, 'Item_Rando_MasterSword',
            'Shop_ArrowBundle_01', 'Weapon_Range_Bow', 'Item_AP_001',
        ):
            self.assertIn(('GetPouchContent', 'DisplayGetByActorName', {'ActorName': expected_actor}), subs)
        self.assertNotIn(('GetPouchContent', 'DisplayGetByActorName', {'ActorName': 'Item_Prog_Bow_1'}), subs)
        self.assertIn(('Dm_SY_Get', 'MPOpen', None), subs)
        shop_switches = {
            ev.data.params.data['Value']
            for ev in walked_shop
            if isinstance(ev.data, SwitchEvent) and ev.data.actor_query.v.v == 'EventQueryIsGameDataString64'
        }
        self.assertEqual(shop_switches, set(toast_pickups.SHOP_TOAST_ACTORS) | {'Item_AP_001'})
        self.assertNotIn('Item_Prog_Bow_1', shop_switches)

        # Verify DisplayShop composes cleanly with shop_bottles and retains pouch/heart/guide hooks.
        patched_display_shop, _ = shop_bottles.patch_display_shop(self.raw[shop_bottles.DISPLAY_SHOP_FLOW])
        ds_chart = parse_flow(patched_display_shop).flowchart
        ds_actions = _actions_of(ds_chart.events)
        ds_subs = _subflows_of(ds_chart.events)
        self.assertFalse(any(a == 'Player_Event' and act in ('EventPlayerPlayASForFlowchart', 'EventPlayerDisplayBottleInShop') for a, act, _ in ds_actions))
        self.assertTrue(any(act == 'EventTriggerGetItemAtShop' for _, act, _ in ds_actions))
        self.assertIn(('Dm_SY_Get', 'CheckHeart_Shop', {'GameDataName': 'Shop_SelectItemName'}), ds_subs)
        self.assertIn(('ActionGuide', 'ActionGuideForShop', None), ds_subs)

    def test_event_info_subflow_analysis_clean(self):
        from oot_rando.formats import byml_codec

        modified = {
            'Dm_SY_Get': toast_pickups.patch_dm_sy_get(self.raw[toast_pickups.DM_SY_GET_FLOW])[0],
            'Dm_SY_Get_WithoutPlayer': toast_pickups.patch_dm_sy_get_without_player(self.raw[toast_pickups.DM_SY_GET_WITHOUT_PLAYER_FLOW])[0],
            'Dm_SY_GetInEvent': toast_pickups.patch_dm_sy_get_in_event(self.raw[toast_pickups.DM_SY_GET_IN_EVENT_FLOW])[0],
            'Dm_SY_ShopGet': toast_pickups.patch_dm_sy_shop_get(self.raw[toast_pickups.DM_SY_SHOP_GET_FLOW])[0],
        }
        originals = {
            'Dm_SY_Get': self.raw[toast_pickups.DM_SY_GET_FLOW],
            'Dm_SY_Get_WithoutPlayer': self.raw[toast_pickups.DM_SY_GET_WITHOUT_PLAYER_FLOW],
            'Dm_SY_GetInEvent': self.raw[toast_pickups.DM_SY_GET_IN_EVENT_FLOW],
            'Dm_SY_ShopGet': self.raw[toast_pickups.DM_SY_SHOP_GET_FLOW],
            'ActionGuide': self.raw['Event/EventFlow/ActionGuide.bfevfl.zs'],
            'Dm_SY_Ocarina': self.raw['Event/EventFlow/Dm_SY_Ocarina.bfevfl.zs'],
            'GetPouchContent': self.raw['Event/EventFlow/GetPouchContent.bfevfl.zs'],
        }
        added = event_info.new_subflows(modified, originals.get)
        current = lambda name: modified.get(name) or originals.get(name)
        settings_root = byml_codec.load(self.raw[ap_mailbox.EVENT_SETTINGS])['root']
        patched_info, _ = event_info.add_subflow_dependencies(self.raw[ap_mailbox.ANALYZED], settings_root, added, current)
        self.assertIsInstance(patched_info, bytes)


if __name__ == '__main__':
    unittest.main()
