"""Non-blocking HUD toast patches for big and small treasure chests.

Supersedes ``quick_chest`` and ``quick_small_chest`` starting from vanilla chest EventFlows:
* ``patch_big_chest_toasts`` (``Dm_SY_Treasurebox.bfevfl.zs``): cuts fanfare intro, opens lid
  with ``IsWaitEnd=False``, routes ``Success_`` through ``Open -> Success_AddContent ->
  Success_Leave`` (no ``Success_PlayerPerform`` / ``CHEST_SHOW_ITEM`` / 90f wait), drops
  modal/duplicate ``DisplayGetByActorName`` & ``Event15`` toasts and 50f boss-key wait, and
  bypasses ``OpenActionGuideSceen(11)`` on dungeon maps.
* ``patch_small_chest_toasts`` (``Dm_SY_TreasureboxSmall.bfevfl.zs``): clones non-awaited lid
  actions without ``GetAnimationAction``, routes ``ItemDisplay`` from fanfare straight to
  ``EventQueryCanAddToPorch`` (no floating item model bind), unlinks duplicate ``Event38``
  toasts after ``GetPouchContent``, and removes 30f+50f small-key UI waits.
"""
from collections import deque
import copy
import io

from oot_rando.formats.evfl_tools import params_by_event, parse_flow

BIG_CHEST_FLOW = 'Event/EventFlow/Dm_SY_Treasurebox.bfevfl.zs'
SMALL_CHEST_FLOW = 'Event/EventFlow/Dm_SY_TreasureboxSmall.bfevfl.zs'
CHEST_LID_ANIMATIONS = ('FrontOpen', 'FrontOpen_Adult')
SMALL_CHEST_LID = 'FrontOpenSmall'
SMALL_CHEST_STEPS = ('EventTriggerTBoxPushPoseMask', 'EventPlayAS', 'EventTreasureBoxSetRigLightIntensityScale')


def _reachable_subflows(main_event):
    """Ordered unique SubFlowEvents reachable from ``main_event`` (matching evfl order)."""
    from evfl.event import ActionEvent, ForkEvent, JoinEvent, SubFlowEvent, SubFlowSwitchEvent, SwitchEvent
    found, seen = {}, set()

    def walk(start):
        queue = deque([start] if start is not None else ())
        while queue:
            ev = queue.popleft()
            if ev in seen:
                continue
            seen.add(ev)
            d = ev.data
            if isinstance(d, (ActionEvent, JoinEvent)):
                if d.nxt.v:
                    queue.append(d.nxt.v)
            elif isinstance(d, SwitchEvent):
                for case in d.cases.values():
                    walk(case.v)
            elif isinstance(d, ForkEvent):
                for fork in d.forks:
                    walk(fork.v)
                if d.join.v:
                    queue.append(d.join.v)
            elif isinstance(d, SubFlowEvent):
                found[ev] = None
                if d.nxt.v:
                    queue.append(d.nxt.v)
            elif isinstance(d, SubFlowSwitchEvent):
                found[ev] = None
                for case in d.cases.values():
                    walk(case.v)

    walk(main_event)
    return list(found)


def _serialize_and_check(flow, expected, label):
    idx_of = {ev: idx for idx, ev in enumerate(flow.flowchart.events)}
    for ep in flow.flowchart.entry_points:
        ep._sub_flow_event_indices = [idx_of[ev] for ev in _reachable_subflows(ep.main_event.v if ep.main_event else None)]
    stream = io.BytesIO()
    flow.write(stream)
    result = stream.getvalue()
    checked = parse_flow(result)
    if params_by_event(checked) != expected:
        raise ValueError(f'{label} changed unrelated event parameters.')
    chk_idx = {ev: idx for idx, ev in enumerate(checked.flowchart.events)}
    for ep in checked.flowchart.entry_points:
        want = [chk_idx[ev] for ev in _reachable_subflows(ep.main_event.v if ep.main_event else None)]
        if list(ep._sub_flow_event_indices) != want:
            raise ValueError(f'{label} produced stale _sub_flow_event_indices on {ep.name}.')
    return result


def patch_big_chest_toasts(raw: bytes) -> tuple[bytes, dict]:
    from evfl.common import Argument, Index
    from evfl.event import ActionEvent, SubFlowEvent, SwitchEvent
    from evfl.util import make_index

    flow = parse_flow(raw)
    chart, expected = flow.flowchart, params_by_event(flow)
    entries = {e.name: e for e in chart.entry_points}
    if not {'Success_', 'Open', 'Success_AddContent', 'Success_Leave'} <= set(entries):
        raise ValueError('Big chest entry points missing.')

    fanfare = entries['Success_'].main_event.v.data.cases[0].v
    perform = fanfare.data.nxt.v
    if (not isinstance(perform.data, SubFlowEvent) or perform.data.entry_point_name != 'Success_PlayerPerform'
            or fanfare.data.actor_action.v.v != 'EventTriggerSoundStartFanfare'
            or fanfare.data.params.data.get('IsEnableIntro') is not True):
        raise ValueError('Big chest flow already modified or unexpected.')
    wait = perform.data.nxt.v
    add = wait.data.nxt.v
    leave = add.data.nxt.v if add.data.nxt is not None else None
    content = perform.data.params.data.get('ContentName') if perform.data.params is not None else None
    if (wait.data.actor_action.v.v != 'EventWait' or not isinstance(content, Argument) or content != 'ContentName'
            or not isinstance(add.data, SubFlowEvent) or add.data.entry_point_name != 'Success_AddContent'
            or not isinstance(getattr(leave, 'data', None), SubFlowEvent) or leave.data.entry_point_name != 'Success_Leave'):
        raise ValueError('Unexpected big chest Success_ chain.')

    fanfare.data.params.data['IsEnableIntro'] = expected[fanfare.name]['IsEnableIntro'] = False
    perform.data.entry_point_name, perform.data.params, expected[perform.name] = 'Open', None, None
    perform.data.nxt = make_index(add)

    lids = [e for e in chart.events if isinstance(e.data, ActionEvent) and e.data.actor_action.v.v == 'EventPlayAS'
            and e.data.params is not None and e.data.params.data.get('ASName') in CHEST_LID_ANIMATIONS]
    if sorted(e.data.params.data['ASName'] for e in lids) != sorted(CHEST_LID_ANIMATIONS):
        raise ValueError('Unexpected big chest lid animations.')
    for lid in lids:
        if lid.data.params.data.get('IsWaitEnd') is not True:
            raise ValueError('Big chest lid already modified.')
        lid.data.params.data['IsWaitEnd'] = expected[lid.name]['IsWaitEnd'] = False

    add_switch = entries['Success_AddContent'].main_event.v
    display_dungeon = add_switch.data.cases[0].v
    dungeon_switch = display_dungeon.data.nxt.v
    if (not isinstance(add_switch.data, SwitchEvent) or display_dungeon.data.entry_point_name != 'DisplayGetByActorName'
            or not isinstance(dungeon_switch.data, SwitchEvent)):
        raise ValueError('Unexpected big chest Success_AddContent dungeon branch.')
    map_get = dungeon_switch.data.cases[0].v
    compass_get = dungeon_switch.data.cases[1].v
    boss_key_ui = dungeon_switch.data.cases[2].v.data.nxt.v
    boss_key_wait = boss_key_ui.data.nxt.v
    pickup_toast = boss_key_wait.data.nxt.v
    small_key_get = dungeon_switch.data.cases[3].v
    map_dup_toast = map_get.data.nxt.v
    if (map_get.data.actor_action.v.v != 'EventGetDungeonMap'
            or compass_get.data.actor_action.v.v != 'EventGetDungeonCompass'
            or small_key_get.data.actor_action.v.v != 'EventGetDungeonSmallKey'
            or map_dup_toast.data.actor_action.v.v != 'EventTriggerRequestOpenPickUpWindow'
            or boss_key_ui.data.actor_action.v.v != 'EventTriggerSetDisplayBossKey'
            or boss_key_wait.data.actor_action.v.v != 'EventWait'
            or pickup_toast.data.actor_action.v.v != 'EventTriggerRequestOpenPickUpWindow'):
        raise ValueError('Unexpected big chest dungeon item branches.')
    # Keep display_dungeon (DisplayGetByActorName -> non-blocking SimpleInfo + PickUpWindow toast)
    # and drop the 50f wait + duplicate trailing PickUpWindow calls on cases 0..3.
    map_get.data.nxt = Index()
    compass_get.data.nxt = Index()
    boss_key_ui.data.nxt = Index()
    small_key_get.data.nxt = Index()

    mini_switch = add_switch.data.cases[4].v.data.cases[0].v
    tbox_get, pickup_get = mini_switch.data.cases[0].v, mini_switch.data.cases[1].v
    mp_check = pickup_get.data.nxt.v
    mp_open = mp_check.data.cases[7].v
    if (tbox_get.data.entry_point_name != 'GetPouchContentByActorNameForTreasureBox'
            or pickup_get.data.entry_point_name != 'GetPouchContentByActorNameForShowPickUpWindow'
            or mp_open.data.entry_point_name != 'MPOpen'):
        raise ValueError('Unexpected big chest pouch branch.')
    tbox_get.data.nxt = make_index(mp_check)
    mp_check.data.cases = {k: make_index(mp_open) for k in (7, 8)}
    mp_open.data.nxt = Index()

    leave_switch = entries['Success_Leave'].main_event.v.data.nxt.v.data.nxt.v.data.nxt.v
    map_guide, menu_cat = leave_switch.data.cases[0].v, leave_switch.data.cases[1].v
    if (map_guide.data.entry_point_name != 'OpenActionGuideSceen'
            or menu_cat.data.actor_action.v.v != 'EventTriggerSetCurrentMenuCategory'):
        raise ValueError('Unexpected big chest Success_Leave branch.')
    leave_switch.data.cases[0] = make_index(menu_cat)

    return _serialize_and_check(flow, expected, 'patch_big_chest_toasts'), {
        'entry': 'Success_', 'replaced': 'Success_PlayerPerform',
        'skipped_waits': [wait.name, boss_key_wait.name], 'fanfare_without_intro': fanfare.name,
        'lid_not_awaited': sorted(e.name for e in lids),
        'bypassed_modals': [map_guide.name], 'deduped_toasts': [pickup_toast.name, map_dup_toast.name],
    }


def patch_small_chest_toasts(raw: bytes) -> tuple[bytes, dict]:
    from evfl.common import Index
    from evfl.event import ActionEvent, Event, SubFlowEvent, SwitchEvent
    from evfl.util import make_index, make_rindex

    flow = parse_flow(raw)
    chart, expected = flow.flowchart, params_by_event(flow)
    if any(e.name.startswith(('RandoQuickChest', 'RandoToastChest')) for e in chart.events):
        raise ValueError('Small chest flow already modified.')
    entries = {e.name: e for e in chart.entry_points}
    if not {'Success_', 'Open', 'Pack_ItemDisplay', 'ItemDisplay', 'TresureboxSmall_Animation'} <= set(entries):
        raise ValueError('Small chest entries missing.')
    entry = entries['Success_']
    opened = entry.main_event.v
    if (not isinstance(opened.data, SubFlowEvent) or opened.data.entry_point_name != 'Open'
            or opened.data.res_flowchart_name or opened.data.params is None
            or opened.data.params.data.get('ContentName') != 'ContentName'
            or 'IsMiniGame' not in opened.data.params.data):
        raise ValueError('Unexpected small chest Success_ flow.')

    def actions(act):
        return [e for e in chart.events if isinstance(e.data, ActionEvent) and e.data.actor_action.v.v == act]

    push = actions('EventTriggerTBoxPushPoseMask')
    lids = [e for e in actions('EventPlayAS') if e.data.params and e.data.params.data.get('ASName') == SMALL_CHEST_LID]
    lights = actions('EventTreasureBoxSetRigLightIntensityScale')
    if len(push) != 1 or len(lids) != 1 or len(lights) != 1:
        raise ValueError('Unexpected small chest lid actions.')

    def clone_action(name, source, **changes):
        ev = Event()
        ev.name, ev.data = name, ActionEvent()
        ev.data.actor, ev.data.actor_action = make_rindex(source.data.actor.v), make_rindex(source.data.actor_action.v)
        ev.data.params = copy.deepcopy(source.data.params)
        if ev.data.params is not None:
            ev.data.params.data.update(changes)
        chart.events.append(ev)
        expected[name] = dict(ev.data.params.data) if ev.data.params is not None else None
        return ev

    steps = [
        clone_action('RandoToastChestPose', push[0]),
        clone_action('RandoToastChestLid', lids[0], IsWaitEnd=False),
        clone_action('RandoToastChestLight', lights[0], IsWaitEnd=False),
    ]
    for a, b in zip(steps, steps[1:]):
        a.data.nxt = make_index(b)
    opened.data.entry_point_name = 'Pack_ItemDisplay'
    steps[-1].data.nxt = make_index(opened)
    entry.main_event = make_index(steps[0])

    item_display = entries['ItemDisplay']
    fanfare = item_display.main_event.v.data.nxt.v.data.nxt.v.data.nxt.v
    can_add = fanfare.data.nxt.v.data.nxt.v.data.nxt.v.data.nxt.v.data.nxt.v.data.nxt.v
    if (fanfare.data.actor_action.v.v != 'EventTriggerSoundStartFanfare'
            or not isinstance(can_add.data, SwitchEvent) or can_add.data.actor_query.v.v != 'EventQueryCanAddToPorch'):
        raise ValueError('Unexpected small chest ItemDisplay chain.')
    item_display.main_event, fanfare.data.nxt = make_index(fanfare), make_index(can_add)

    pickup_get = can_add.data.cases[0].v.data.cases[1].v
    full_display = can_add.data.cases[2].v
    dup_toast = pickup_get.data.nxt.v
    if (pickup_get.data.entry_point_name != 'GetPouchContentByActorNameForShowPickUpWindow'
            or full_display.data.entry_point_name != 'DisplayGetByActorName'
            or dup_toast.data.actor_action.v.v != 'EventTriggerRequestOpenPickUpWindow'):
        raise ValueError('Unexpected small chest pouch branches.')
    pickup_get.data.nxt, full_display.data.nxt = Index(), Index()

    key_switch = entries['Pack_ItemDisplay'].main_event.v.data.nxt.v
    wait_before = key_switch.data.cases[0].v
    show_key = wait_before.data.nxt.v
    wait_after = show_key.data.nxt.v
    if (key_switch.data.actor_query.v.v != 'EventQueryIsSmallKey'
            or show_key.data.actor_action.v.v != 'EventTriggerSetDisplaySmallKey'
            or wait_before.data.actor_action.v.v != 'EventWait' or wait_after.data.actor_action.v.v != 'EventWait'):
        raise ValueError('Unexpected small chest Pack_ItemDisplay small-key branch.')
    key_switch.data.cases[0], show_key.data.nxt = make_index(show_key), Index()

    return _serialize_and_check(flow, expected, 'patch_small_chest_toasts'), {
        'entry': 'Success_', 'replaced': 'Open', 'by': 'Pack_ItemDisplay',
        'added': [s.name for s in steps], 'item_display_start': fanfare.name,
        'skipped_waits': [wait_before.name, wait_after.name], 'deduped_toast': dup_toast.name,
    }
