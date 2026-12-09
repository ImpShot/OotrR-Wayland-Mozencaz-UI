"""Archipelago reception through one non-blocking global watcher and event dispatcher.

The game re-reads none of its files during a session, so the instant signal from outside
is a GameData Bool written in the game's memory by the client. Everything else is in the
mod, identical on Hookshot and on emulators.

The items other worlds can send are known when the mod is built (the patch's
``remote`` list; a progressive one gives the level above the one Link holds). Each
one, a *record*:

* ``RandoAP.Recv.<key>``: the client's per-item signal (written in memory);
* ``RandoAP.Got.<key>``: saved, set once the item was handed over. The client reads it
  to know what the game already has (a reload of an older save gives it again);
* the client sets the record's Recv before pulsing shared ``RandoAP.Pending``;
* ``Sequence/MainUpdate.module.ainb`` uses the native request-and-clear pattern
  for Pending, adding seven nodes regardless of the number of remote items;
* one ``EventSetting`` row derived from ``DefaultBootEvent``
  (``NoPauseEventWithIgnoreDissentPlay`` + ``IgnoreDuckingOnFlowchart`` + ``PlayerPos``)
  requests ``RandoAP_Dispatch`` without pausing Link or getting rejected while climbing,
  swimming, in dialogue, or in another event;
* ``RandoAP_Dispatch`` clears ``RandoAP.Pending`` as an idempotent safety net and walks
  every record in one pass: when ``Recv`` is true, it calls ``RandoAP_<key>`` if ``Got``
  is still false, clears ``Recv`` *after* the hand-over, and continues to the next record;
* each ``RandoAP_<key>`` entry in ``Dm_SY_GetInEvent`` silently grants the item to the
  pouch, runs ``Dm_SY_Get:MPOpen`` (when magic), ``Dm_SY_Get:CheckHeart``, and
  ``ActionGuide:ActionGuide`` (for non-consumable items), opens the non-blocking HUD
  pick-up toast (``UISystemActor:EventTriggerRequestOpenPickUpWindow``), and sets
  ``Got = True``;
* ``RandoAP_Dispatch``'s ``GameAnalyzedEventInfo`` row lists all transitive sub-flows and
  child events across the dispatcher and every ``RandoAP_<key>`` entry.
"""
import copy
import hashlib
import io
from oot_rando.game.item_forms import form_actor
from oot_rando.game.remake_world import PROGRESSIVE
from oot_rando.game.remake_world import item_actor
from oot_rando.patching.song_adapter import is_song_actor

PREFIX = 'RandoAP_'
RECV, GOT = 'RandoAP.Recv.', 'RandoAP.Got.'
FLOW = 'Dm_SY_GetInEvent'
FLOW_PATH = 'Event/EventFlow/Dm_SY_GetInEvent.bfevfl.zs'
GET_ENTRY = 'GetInEvent_NotTurn_NotNpc'
MAIN_UPDATE = 'Sequence/MainUpdate.module.ainb'
EVENT_SETTINGS = 'RSDB/EventSetting.Product.111.rstbl.byml.zs'
ANALYZED = 'RSDB/GameAnalyzedEventInfo.Product.111.rstbl.byml.zs'
TEMPLATE_ROW = 'DefaultBootEvent'                # PlayerPos + NoPauseEventWithIgnoreDissentPlay
TEMPLATE_ANALYZED = 'NaviLockOnHint'             # requested by the sequence, no recorded camera
DISPATCH = PREFIX + 'Dispatch'
SIGNAL = 'RandoAP.Pending'

DISPLAY_ONLY = ('Item_Ocarina_Fairy', 'Item_Ocarina_Time')
DISPLAY_FLOW, DISPLAY_ENTRY = 'GetPouchContent', 'DisplayGetByActorName'
MAGIC_ACTORS = ('Item_FairyBless_MP', 'Item_FairyBless_MPDouble')
DM_SY_GET = 'Dm_SY_Get'
MP_OPEN = 'MPOpen'
CHECK_HEART = 'CheckHeart'
ACTION_GUIDE = 'ActionGuide'
POUCH_ADD_ACTION = 'EventTriggerAddOrRemovePouchContent'
SET_TARGET_ACTION = 'EventTriggerSetForGetWindow'
PICKUP_TOAST_ACTION = 'EventTriggerRequestOpenPickUpWindow'
SIMPLE_INFO_ACTION = 'EventTriggerRequestOpenSimpleInfo'
SIMPLE_INFO_TOAST_TYPE = 27


def record_key(player, location):
    """Stable key of an item found by ``player`` at ``location`` (their names)."""
    return hashlib.sha256(f'{player}\0{location}'.encode('utf-8')).hexdigest()[:12]


def records(remote):
    """One record per item of this game found in another world (the patch's ``remote``)."""
    result, seen = [], set()
    for entry in remote:
        key = record_key(entry['player'], entry['location'])
        if key in seen:
            raise ValueError('Two remote items share a key: ' + key)
        seen.add(key)
        if entry['item'] in PROGRESSIVE:
            # Tier chosen in game: the one above the highest Link holds (see add_entries).
            tiers = list(PROGRESSIVE[entry['item']])
            result.append({'key': key, 'item': entry['item'], 'player': entry['player'],
                           'location': entry['location'], 'actor': tiers[0], 'tiers': tiers, 'style': 'progressive',
                           'event': PREFIX + key, 'recv': RECV + key, 'got': GOT + key})
            continue
        actor = form_actor(remote_actor(entry['item']), 'chest')
        result.append({'key': key, 'item': entry['item'], 'player': entry['player'], 'location': entry['location'],
                       'actor': actor, 'style': 'pickup' if is_consumable(entry['item']) else 'get',
                       'event': PREFIX + key, 'recv': RECV + key, 'got': GOT + key})
    return result


def is_display_only(actor):
    """Songs and ocarinas have no holdable get model (duplicate pouch add skipped when held)."""
    return actor in DISPLAY_ONLY or is_song_actor(actor)


def _next_event(event):
    nxt = getattr(event.data, 'nxt', None) if event is not None else None
    return nxt.v if nxt is not None else None


def _is_subflow(event, flowchart, entry, params):
    if event is None or type(event.data).__name__ != 'SubFlowEvent':
        return False
    actual = dict(event.data.params.data) if event.data.params is not None else None
    return (event.data.res_flowchart_name, event.data.entry_point_name, actual) == (flowchart, entry, params)


def _is_action(event, actor_id, action, params):
    if event is None or type(event.data).__name__ != 'ActionEvent':
        return False
    actual = dict(event.data.params.data) if event.data.params is not None else None
    return (str(event.data.actor.v.identifier), event.data.actor_action.v.v, actual) == (actor_id, action, params)


def _toast_tail(event, actor):
    if not _is_action(event, 'PouchSystemActor', SET_TARGET_ACTION, {'Actor': actor}):
        return None
    show = _next_event(event)
    if not _is_action(show, 'UISystemActor', PICKUP_TOAST_ACTION, {'ActorName': actor}):
        return None
    banner = _next_event(show)
    if not _is_action(banner, 'UISystemActor', SIMPLE_INFO_ACTION, {'Type': SIMPLE_INFO_TOAST_TYPE}):
        return None
    return _next_event(banner)


def _given_chain(event, require_guide=False, toasts=True):
    if event is None or event.data.params is None:
        return None, None
    params = dict(event.data.params.data)
    if type(event.data).__name__ == 'SubFlowEvent':
        actor = params.get('ActorName')
        if not actor or not is_display_only(actor):
            return None, None
        if not _is_subflow(event, ACTION_GUIDE, ACTION_GUIDE, {'ActorName': actor}):
            return None, None
        after = _toast_tail(_next_event(event), actor) if toasts else _next_event(event)
        if after is None:
            return None, None
        return actor, after
    actor = params.get('Actor')
    if not actor or not _is_action(event, 'PouchSystemActor', POUCH_ADD_ACTION, {
            'Num': 1, 'IsEquipDIrect': False, 'IsSetMessageTargetActorName': False,
            'Actor': actor, 'IsGetEvent': False}):
        return None, None
    cur = _next_event(event)
    if actor in MAGIC_ACTORS:
        if not _is_subflow(cur, DM_SY_GET, MP_OPEN, None):
            return None, None
        cur = _next_event(cur)
    if not _is_subflow(cur, DM_SY_GET, CHECK_HEART, {'ActorName': actor}):
        return None, None
    cur = _next_event(cur)
    has_guide = _is_subflow(cur, ACTION_GUIDE, ACTION_GUIDE, {'ActorName': actor})
    if require_guide and not has_guide:
        return None, None
    if has_guide:
        cur = _next_event(cur)
    after = _toast_tail(cur, actor) if toasts else cur
    if after is None:
        return None, None
    return actor, after


def given_actor(event, toasts=True):
    """(actor, event after the hand-over) of a toast hand-over written by add_entries, or (None, None)."""
    return _given_chain(event, require_guide=False, toasts=toasts)


def remote_actor(item):
    """Actor handed over for an item received from another world.

    Dungeon keys there are the seed's own key actors (``key_adapter``: built for the
    received ones too, see :func:`key_items`), never the generic remake keys, which the
    game credits to the dungeon Link stands in (none outside a dungeon).
    """
    from oot_rando.patching.key_adapter import BOSS_KEY_DUNGEONS, DUNGEON_FOLDER, boss_actor
    if item.startswith('Boss Key ('):
        folder = DUNGEON_FOLDER.get(item[len('Boss Key ('):-1])
        if folder in BOSS_KEY_DUNGEONS:
            return boss_actor(folder)
    try:
        actor = item_actor(item, None)
    except KeyError as error:   # a key ring of a dungeon without one in the remake
        raise ValueError('No remake actor for: ' + item) from error
    if actor.startswith('Item_Dungeon_'):
        raise ValueError('A dungeon item tied to its dungeon cannot come from another world: ' + item)
    return actor


def key_items(items):
    """AP names of the dungeon-specific keys among reception records (their actors must be built)."""
    from oot_rando.patching.key_adapter import is_key_actor
    return sorted({record['item'] for record in items if is_key_actor(record['actor'])})


CONSUMABLE_PREFIXES = ('Rupee (', 'Rupees (', 'Deku Nuts (', 'Deku Stick (', 'Deku Seeds (', 'Bombs (',
                       'Bombchus (', 'Arrows (')
CONSUMABLES = ('Recovery Heart', 'Remake: Magic Jar', 'Remake: Small Magic Jar',
               'Remake: Scrub Seed', 'Remake: Nothing')


def is_consumable(item):
    return item.startswith(CONSUMABLE_PREFIXES) or item in CONSUMABLES


CHALLENGE_ACTOR = 'ChallengeSystemActor'


def _ensure_actor(editor, identifier, donor):
    """``identifier`` in the edited flow: copied, with its parameters, from the flow ``donor``."""
    if any(str(a.identifier) == identifier for a in editor.chart.actors):
        return
    if donor is None:
        raise ValueError(f'{editor.name} has no {identifier} and no flow to copy it from.')
    from evfl.actor import Actor
    from evfl.common import ActorIdentifier
    from evfl.container import Container
    from oot_rando.patching.progressive import FlowEditor
    source = next((a for a in FlowEditor(donor, 'donor').chart.actors if str(a.identifier) == identifier), None)
    if source is None:
        raise ValueError(f'The donor flow has no {identifier}.')
    owner = Actor()
    owner.identifier = ActorIdentifier(identifier)
    owner.concurrent_clips = getattr(source, 'concurrent_clips', 1)
    owner.params = Container()
    owner.params.data = dict(source.params.data) if getattr(source, 'params', None) is not None else {}
    editor.chart.actors.append(owner)


def add_entries(raw, items, dispatch=None, donor=None, *, toasts=True):
    """Non-blocking entries per record (+ shared ``RandoAP_Dispatch`` for mailbox items) in Dm_SY_GetInEvent."""
    from evfl.entry_point import EntryPoint
    from evfl.event import SubFlowEvent
    from evfl.util import make_index
    from oot_rando.patching.event_info import reachable
    from oot_rando.patching.progressive import FlowEditor, add_tier_chain, link
    toasts = bool(toasts)
    use_dispatch = (bool(items) and all('recv' in r for r in items)) if dispatch is None else bool(dispatch)
    editor = FlowEditor(raw, FLOW)
    chart = editor.chart
    entries = {e.name for e in chart.entry_points}
    events = {e.name for e in chart.events}
    if GET_ENTRY not in entries:
        raise ValueError('Item get entry point missing: ' + GET_ENTRY)

    def pouch_add(name, actor):
        return editor.action(name, 'PouchSystemActor', POUCH_ADD_ACTION, {
            'Num': 1, 'IsEquipDIrect': False, 'IsSetMessageTargetActorName': False,
            'Actor': actor, 'IsGetEvent': False})

    def add_toast_actions(name, actor):
        target = editor.action(name + '_Target', 'PouchSystemActor', SET_TARGET_ACTION, {'Actor': actor})
        show = editor.action(name + '_Show', 'UISystemActor', PICKUP_TOAST_ACTION, {'ActorName': actor})
        banner = editor.action(name + '_Banner', 'UISystemActor', SIMPLE_INFO_ACTION, {'Type': SIMPLE_INFO_TOAST_TYPE})
        link(target, show)
        link(show, banner)
        return target, banner

    def give_events(name, actor, already_held=False):
        """(first event, last event, sub-flow events) granting ``actor`` with hooks (+ HUD toast when enabled)."""
        if already_held and is_display_only(actor):
            guide = editor.subflow(name, ACTION_GUIDE, ACTION_GUIDE, {'ActorName': actor})
            if not toasts:
                return guide, guide, [guide]
            t_first, t_last = add_toast_actions(name, actor)
            link(guide, t_first)
            return guide, t_last, [guide]
        add = pouch_add(name, actor)
        prev, subs = add, []
        if actor in MAGIC_ACTORS:
            mp = editor.subflow(name + '_MP', DM_SY_GET, MP_OPEN, None)
            link(prev, mp)
            prev = mp
            subs.append(mp)
        heart = editor.subflow(name + '_Heart', DM_SY_GET, CHECK_HEART, {'ActorName': actor})
        link(prev, heart)
        subs.append(heart)
        guide = editor.subflow(name + '_Guide', ACTION_GUIDE, ACTION_GUIDE, {'ActorName': actor})
        link(heart, guide)
        subs.append(guide)
        if not toasts:
            return add, guide, subs
        t_first, t_last = add_toast_actions(name, actor)
        link(guide, t_first)
        return add, t_last, subs

    def got_event(record):
        return editor.action(record['event'] + '_Got', 'GameDataActor', 'EventTriggerSetGameDataBool',
                             {'GameDataName': record['got'], 'Index': -1, 'Value': True})

    def add_entry(name, first, sub_flows):
        entry = EntryPoint(name)
        entry.main_event = make_index(first)
        entry._sub_flow_event_indices = sorted(chart.events.index(e) for e in sub_flows)
        chart.entry_points.append(entry)

    for record in items:
        name = record['event']
        if name in entries or any(e == name or e.startswith(name + '_') for e in events):
            raise ValueError('Reception entry point already present: ' + name)
        if record['style'] == 'progressive':
            got = got_event(record)
            first, sub_flows = add_tier_chain(editor, name, record['tiers'], give_events, got)
            add_entry(name, first, sub_flows)
            continue
        if record['style'] == 'steps':
            # A quest moved to a step (patching/trade_quest.py): no item, no window.
            _ensure_actor(editor, CHALLENGE_ACTOR, donor)
            chain = [editor.action(name if index == 0 else f'{name}_Step{index}', CHALLENGE_ACTOR,
                                   'EventExecuteProgressChallengeStep',
                                   {'ChallengeName': challenge, 'StepName': step, 'IsIgnoreCompletedChallenge': True,
                                    'IsWaitEnd': True, 'IsIgnoreChallengeProgressUI': True})
                     for index, (challenge, step) in enumerate(record['steps'])]
            for before, after in zip(chain, chain[1:]):
                link(before, after)
            link(chain[-1], got_event(record))
            add_entry(name, chain[0], [])
            continue
        if record['style'] == 'pickup':
            actor = record['actor']
            first = pouch_add(name, actor)
            heart = editor.subflow(name + '_Heart', DM_SY_GET, CHECK_HEART, {'ActorName': actor})
            link(first, heart)
            if toasts:
                t_first, t_last = add_toast_actions(name, actor)
                link(heart, t_first)
                last = t_last
            else:
                last = heart
            sub_flows = [heart]
        else:
            first, last, sub_flows = give_events(name, record['actor'])
        link(last, got_event(record))
        add_entry(name, first, sub_flows)
    if items and use_dispatch:
        if DISPATCH in entries or any(e == DISPATCH or e.startswith(DISPATCH + '_') for e in events):
            raise ValueError('Reception dispatcher already present: ' + DISPATCH)
        next_record = None
        calls = []
        for record in reversed(items):
            name = record['event']
            clear = editor.action(name + '_DispatchClear', 'GameDataActor', 'EventTriggerSetGameDataBool',
                                  {'GameDataName': record['recv'], 'Index': -1, 'Value': False})
            link(clear, next_record)
            give = editor.subflow(name + '_DispatchGive', '', name, None)
            link(give, clear)
            calls.append(give)
            held = editor.switch(name + '_DispatchGot', 'GameDataActor', 'EventQueryIsGameDataBool',
                                 {'GameDataName': record['got'], 'Index': -1}, clear, give)
            next_record = editor.switch(name + '_DispatchRecv', 'GameDataActor', 'EventQueryIsGameDataBool',
                                        {'GameDataName': record['recv'], 'Index': -1}, held, next_record)
        pending_clear = editor.action(DISPATCH + '_ClearPending', 'GameDataActor', 'EventTriggerSetGameDataBool',
                                      {'GameDataName': SIGNAL, 'Index': -1, 'Value': False})
        link(pending_clear, next_record)
        add_entry(DISPATCH, pending_clear, calls)
    result, checked = editor.write('The reception entries')
    written = {e.name: e for e in checked.flowchart.entry_points}
    added_names = [r['event'] for r in items] + ([DISPATCH] if items and use_dispatch else [])
    for entry_name in added_names:
        ep = written[entry_name]
        direct = sorted(checked.flowchart.events.index(ev)
                        for ev in reachable(ep.main_event.v) if isinstance(ev.data, SubFlowEvent))
        if sorted(ep._sub_flow_event_indices) != direct:
            raise ValueError('Sub-flow event indices mismatch on reception entry: ' + entry_name)
    toast_names = lambda base: ([base + '_Target', base + '_Show', base + '_Banner'] if toasts else [])
    for record in items:
        if record['style'] == 'progressive':
            _check_tiers(written[record['event']], record, toasts=toasts)
            continue
        chain, event = [], written[record['event']].main_event.v
        while event is not None:
            chain.append(event.name)
            event = _next_event(event)
        name = record['event']
        if record['style'] == 'steps':
            wanted = [name] + [f'{name}_Step{i}' for i in range(1, len(record['steps']))] + [name + '_Got']
            if chain != wanted:
                raise ValueError('Reception entry wrongly chained: ' + name)
            continue
        actor = record['actor']
        if record['style'] == 'pickup':
            wanted = [name, name + '_Heart'] + toast_names(name) + [name + '_Got']
            parsed_actor, after = _given_chain(written[name].main_event.v, require_guide=False, toasts=toasts)
        else:
            wanted = ([name] + ([name + '_MP'] if actor in MAGIC_ACTORS else [])
                      + [name + '_Heart', name + '_Guide'] + toast_names(name) + [name + '_Got'])
            parsed_actor, after = _given_chain(written[name].main_event.v, require_guide=True, toasts=toasts)
        if chain != wanted or parsed_actor != actor or after is None or after.name != name + '_Got':
            raise ValueError('Reception entry wrongly chained: ' + name)
    if items and use_dispatch:
        _check_dispatch(written[DISPATCH], items)
    return result


def _check_tiers(entry, record, *, toasts=True):
    """The written chain of a progressive record: each check, the tier it gives, then Got."""
    from oot_rando.patching.progressive import check_tier_chain
    name = record['event']
    check_tier_chain(entry.main_event.v, name, record['tiers'],
                     lambda ev: _given_chain(ev, require_guide=True, toasts=toasts), name + '_Got')


def _check_dispatch(entry, items):
    """Verify RandoAP_Dispatch clears Pending first, then drains every record safely."""
    from oot_rando.formats.evfl_tools import case_target
    start = entry.main_event.v
    if not _is_action(start, 'GameDataActor', 'EventTriggerSetGameDataBool',
                      {'GameDataName': SIGNAL, 'Index': -1, 'Value': False}):
        raise ValueError('RandoAP_Dispatch does not clear Pending first.')
    cur = _next_event(start)
    for index, record in enumerate(items):
        name = record['event']
        expected_next = items[index + 1]['event'] + '_DispatchRecv' if index + 1 < len(items) else None
        if cur is None or cur.name != name + '_DispatchRecv':
            raise ValueError('RandoAP_Dispatch missing recv switch: ' + name)
        held = case_target(cur, 0)
        skipped = case_target(cur, 1)
        if (skipped.name if skipped else None) != expected_next:
            raise ValueError('RandoAP_Dispatch false branch does not continue: ' + name)
        if held is None or held.name != name + '_DispatchGot':
            raise ValueError('RandoAP_Dispatch missing got switch: ' + name)
        clear_if_got = case_target(held, 0)
        give = case_target(held, 1)
        if (give is None or not _is_subflow(give, '', name, None)
                or clear_if_got is None or _next_event(give) != clear_if_got
                or not _is_action(clear_if_got, 'GameDataActor', 'EventTriggerSetGameDataBool',
                                  {'GameDataName': record['recv'], 'Index': -1, 'Value': False})
                or (_next_event(clear_if_got).name if _next_event(clear_if_got) else None) != expected_next):
            raise ValueError('RandoAP_Dispatch record chain broken: ' + name)
        cur = skipped


def add_event_rows(settings_raw, items, dispatch=None):
    """Non-blocking EventSetting row(s) from ``DefaultBootEvent``."""
    from oot_rando.formats import byml_codec
    document = byml_codec.load(settings_raw)
    if not items:
        return byml_codec.dump(document)
    use_dispatch = all('recv' in r for r in items) if dispatch is None else bool(dispatch)
    rows = document['root']
    by_id = {row['__RowId']: row for row in rows}
    names = [DISPATCH] if use_dispatch else [record['event'] for record in items]
    for event_name in names:
        if event_name in by_id:
            raise ValueError('EventSetting row already present: ' + event_name)
        row = copy.deepcopy(by_id[TEMPLATE_ROW])
        row.pop('EventEffectSetting', None)
        row['__RowId'] = event_name
        row['FlowchartFileName'] = f'Work/Event/EventFlow/{FLOW}.evfc'
        row['EntryPointName'] = event_name
        rows.append(row)
        by_id[event_name] = row
    rows.sort(key=lambda r: r['__RowId'])
    return byml_codec.dump(document)


def add_analyzed_rows(info_raw, items, current, dispatch=None):
    """GameAnalyzedEventInfo row(s): transitive sub-flows & child events."""
    from oot_rando.formats import byml_codec
    from oot_rando.patching.event_info import SWITCH_CALL, cached_charts, closure, reachable_transitions
    document = byml_codec.load(info_raw)
    if not items:
        return byml_codec.dump(document), {'subflows': [], 'children': []}
    use_dispatch = all('recv' in r for r in items) if dispatch is None else bool(dispatch)
    rows = document['root']
    by_id = {row['__RowId']: row for row in rows}
    current = cached_charts(current)
    if use_dispatch:
        if DISPATCH in by_id:
            raise ValueError('GameAnalyzedEventInfo row already present: ' + DISPATCH)
        row = copy.deepcopy(by_id[TEMPLATE_ANALYZED])
        roots = {(FLOW, DISPATCH)} | {(FLOW, record['event']) for record in items}
        flows = closure(roots, current) - {FLOW}
        if SWITCH_CALL[0] in flows:
            raise ValueError('Reception sub-flow reaches a message sub-flow switch.')
        if flows:
            row['SubFlowList'] = sorted(flows, key=str.lower)
        memo = {}
        children = set()
        for call in roots:
            children.update(reachable_transitions(call, current, memo))
        stack = list(children)
        while stack:
            child = stack.pop()
            for sub in (by_id.get(child) or {}).get('ChildEventList') or []:
                if sub not in children:
                    children.add(sub)
                    stack.append(sub)
        children.discard(DISPATCH)
        if children:
            row['ChildEventList'] = sorted(children, key=str.lower)
        row['__RowId'] = DISPATCH
        rows.append(row)
        by_id[DISPATCH] = row
        last_row = row
    else:
        memo = {}
        last_row = {}
        for record in items:
            event_name = record['event']
            if event_name in by_id:
                raise ValueError('GameAnalyzedEventInfo row already present: ' + event_name)
            row = copy.deepcopy(by_id[TEMPLATE_ANALYZED])
            if record.get('style') != 'steps':
                roots = {(FLOW, event_name)}
                flows = closure(roots, current) - {FLOW}
                if SWITCH_CALL[0] in flows:
                    raise ValueError('Reception sub-flow reaches a message sub-flow switch.')
                if flows:
                    row['SubFlowList'] = sorted(flows, key=str.lower)
                children = set(reachable_transitions((FLOW, event_name), current, memo))
                stack = list(children)
                while stack:
                    child = stack.pop()
                    for sub in (by_id.get(child) or {}).get('ChildEventList') or []:
                        if sub not in children:
                            children.add(sub)
                            stack.append(sub)
                children.discard(event_name)
                if children:
                    row['ChildEventList'] = sorted(children, key=str.lower)
            row['__RowId'] = event_name
            rows.append(row)
            by_id[event_name] = row
            last_row = row
    rows.sort(key=lambda r: r['__RowId'])
    return byml_codec.dump(document), {'subflows': last_row.get('SubFlowList', []),
                                       'children': last_row.get('ChildEventList', [])}


def __getattr__(name):
    if name == 'ainb':
        import ainb
        return ainb
    raise AttributeError(name)


def ainb_to_binary(document):
    """Serialize with ``ainb`` 0.2.17, whose writer pads an empty blackboard to 0x30
    bytes (``AINB.write``) while format 0x408 needs 0x38, as its own offsets count:
    that one write is widened (checked: vanilla sequence modules come back byte for byte)."""
    import ainb
    from ainb.common import AINBWriter
    script = ainb.AINB.from_dict(document)
    writer = AINBWriter(io.BytesIO(), name='AINB Writer')
    plain, widened = writer.write, []

    def write(data):
        if not widened and not script.blackboard and script.version >= 0x408 and data == bytes(0x30):
            widened.append(True)
            data = bytes(0x38)
        return plain(data)
    writer.write = write
    script.write(writer)
    result = writer.get_buffer()
    ainb.AINB.from_binary(result)
    return result


def ainb_input(name, value, output=False):
    return {'Name': name, 'Default Value': value, 'Node Index': -1, 'Output Index': 0,
            'Flags': ['Uses Default', 'Is Output'] if output else ['Uses Default']}


# Kept for sequence-watcher modules (progressive, gossip_hints) that group watchers
# under Element_Simultaneous nodes (u8 child count <= 255).
WATCHER_GROUP = 64
WATCHER = ['SeqQueryGetNonStructGameDataBool', 'Element_BoolSelector', 'Element_Simultaneous',
           'SeqOneShotRequestEvent', 'SeqOneShotSetNonStructGameDataBool', 'SeqExecuteGenericDummyAction']


def patch_main_update(raw, items):
    """Attach one bounded 7-node shared ``RandoAP.Pending`` -> ``RandoAP_Dispatch`` watcher."""
    import ainb
    document = ainb.AINB.from_binary(raw).as_dict()
    if not items:
        return ainb_to_binary(document)
    nodes = document['Nodes']
    root = nodes[0]
    if root['Node Type'] != 'Element_Simultaneous' or 'Is Root Node' not in root['Flags']:
        raise ValueError('Unexpected MainUpdate root.')
    dummy = next(n for n in nodes if n['Name'] == 'SeqExecuteGenericDummyAction')
    selector_model = next(n for n in nodes if n['Node Type'] == 'Element_BoolSelector')
    first = len(nodes)
    once = {'Bool': [{'Name': 'ExecuteEveryFrame', 'Default Value': False, 'Flags': []}]}

    def guid(index):
        return f'0a9a9a00-0000-4000-8000-{index:012x}'

    def user(index, name, inputs, outputs=None, flags=(), properties=None):
        return {'Node Type': 'UserDefined', 'Node Index': index, 'Name': name, 'GUID': guid(index),
                'Flags': list(flags), 'Queries': [], 'Attachments': [], 'Properties': properties or {},
                'Parameters': {'Inputs': inputs, 'Outputs': outputs or {}}, 'XLink Actions': [], 'Plugs': {}}

    group = copy.deepcopy(root)
    group.update({'Node Index': first, 'GUID': guid(first), 'Flags': [], 'Plugs': {'Child': []}})
    nodes.append(group)
    root['Plugs']['Child'].append({'Node Index': first, 'Name': ''})

    query_i, selector_i, both_i, request_i, clear_i, idle_i = range(len(nodes), len(nodes) + 6)
    query = user(query_i, 'SeqQueryGetNonStructGameDataBool', {
        'Int': [ainb_input('GameDataIndex', -1, True)], 'Bool': [ainb_input('IsDirect', True)],
        'String': [ainb_input('GameDataFullName', SIGNAL)]},
        {'Bool': [{'Name': 'Value', 'Is Output': True}]}, ['Is Query'],
        {'Bool': [{'Name': 'OutputOnlyOnEnter', 'Default Value': False, 'Flags': []}]})
    selector = copy.deepcopy(selector_model)
    selector.update({'Node Index': selector_i, 'GUID': guid(selector_i), 'Queries': [query_i],
                     'Flags': [f for f in selector['Flags'] if f != 'Is Root Node']})
    selector['Parameters'] = {'Inputs': {'Bool': [{'Name': 'Input', 'Default Value': False, 'Node Index': query_i,
                                                    'Output Index': 0, 'Flags': []}]}, 'Outputs': {}}
    selector['Plugs'] = {'Generic': [{'Node Index': query_i, 'Name': 'Input', 'Unknown 1': 0, 'Unknown 2': 0}],
                         'Child': [{'Node Index': both_i, 'Name': 'True'}, {'Node Index': idle_i, 'Name': 'False'}]}
    both = copy.deepcopy(root)
    both.update({'Node Index': both_i, 'GUID': guid(both_i), 'Flags': [],
                 'Plugs': {'Child': [{'Node Index': request_i, 'Name': ''}, {'Node Index': clear_i, 'Name': ''}]}})
    request = user(request_i, 'SeqOneShotRequestEvent', {
        'Bool': [ainb_input('IsBancParamValue', False, True)], 'String': [ainb_input('EventName', DISPATCH)]},
        properties=once)
    clear = user(clear_i, 'SeqOneShotSetNonStructGameDataBool', {
        'Int': [ainb_input('GameDataIndex', -1, True)], 'Bool': [ainb_input('Value', False)],
        'String': [ainb_input('GameDataFullName', SIGNAL)]}, properties=once)
    idle = copy.deepcopy(dummy)
    idle.update({'Node Index': idle_i, 'GUID': guid(idle_i)})
    nodes.extend([query, selector, both, request, clear, idle])
    group['Plugs']['Child'].append({'Node Index': selector_i, 'Name': ''})

    result = ainb_to_binary(document)
    check = ainb.AINB.from_binary(result).as_dict()['Nodes']
    base = first + 1
    if (len(check) != first + 7
            or check[0]['Plugs']['Child'][-1]['Node Index'] != first
            or check[first]['Node Type'] != 'Element_Simultaneous'
            or [n['Name'] or n['Node Type'] for n in check[base:base + 6]] != WATCHER
            or check[base]['Parameters']['Inputs']['String'][0]['Default Value'] != SIGNAL
            or check[base + 3]['Parameters']['Inputs']['String'][0]['Default Value'] != DISPATCH
            or check[base + 4]['Parameters']['Inputs']['String'][0]['Default Value'] != SIGNAL
            or check[first]['Plugs']['Child'] != [{'Node Index': base + 1, 'Name': ''}]):
        raise ValueError('MainUpdate shared mailbox watcher not written as expected.')
    return result
