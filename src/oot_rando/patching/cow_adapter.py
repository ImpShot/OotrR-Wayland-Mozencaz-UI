"""Tier 4 Cow Shuffle adapter (``shuffle_cows``).

Each physical cow in the 2026 remake (8 distinct cows across 14 banc actor
instances) gets:

* its own saved Bool flag (``RandoCow.<id>`` in ``GameDataList``),
* a cloned cow actor pack (``Animal_Cow_Rando_<slug>``) inheriting from its
  base cow ``ActorParam``, with ``EventRequestParam`` pointed to
  ``Animal_Cow_GerudoValley_D_T`` (``Npc_EventStarter`` talk) and
  ``ReplaceEventParam`` pointed to a dedicated ``EventSetting`` row
  (``RandoCow_Give_<slug>``),
* a new entry point ``RandoCow_Give_<slug>`` in ``Animal_Cow.bfevfl.zs`` (or
  ``Animal_Cow_LinkHouse.bfevfl.zs`` for Link's House) that first runs the
  native Ocarina listening flow (``Dm_SY_Ocarina/PlayOcarinaFree`` for Epona's
  Song) and, when Epona's Song is played:
  - if ``RandoCow.<id>`` is False (first collection — **no empty bottle
    required**): runs ``Dm_SY_GetInEvent/GetInEvent_NotTurn_NotNpc`` for the
    shuffled reward (converting progressive tokens via ``ActionGuide``) and
    sets ``RandoCow.<id> = True``;
  - if ``RandoCow.<id>`` is True (already collected): runs
    ``PushToBottleMilk_LinkHouse0`` with ``Npc_EventStarter`` so repeat visits
    refill milk into an empty bottle,
* a ``GameAnalyzedEventInfo`` row listing every transitive sub-flow and child
  event (including ``Dm_SY_Get``, ``Dm_SY_GetInEvent``, ``GetPouchContent``,
  ``ActionGuide``, and ``Dm_SY_Ocarina``) so Ocarina input starts cleanly near
  any cow.
"""
from __future__ import annotations

import copy
import io
import re

from oot_rando.formats import byml_codec
from oot_rando.formats.evfl_tools import params_by_event, parse_flow
from oot_rando.game.item_forms import pack_path
from oot_rando.patching.chest_flags import ANALYZED, EVENT_SETTINGS, FLOWS
from oot_rando.patching.soul_adapter import murmur3

PREFIX = 'RandoCow_Give_'
ACTOR_PREFIX = 'Animal_Cow_Rando_'

BASE_GIVE_EVENT = {
    'Animal_Cow': 'Animal_Cow_GiveMilk',
    'Animal_Cow_LinkHouse': 'Animal_Cow_LinkHouse_GiveMilk',
    'Animal_Cow_GerudoValley': 'GiveMilk_GerudoValley',
    'Animal_Cow_GerudoFortress': 'GiveMilk_GerudoFortress',
}


def slug_of(gid: str) -> str:
    raw = gid.split('#', 1)[-1]
    return re.sub(r'[^A-Za-z0-9]+', '_', raw).strip('_')


def flag_name(identity: str, gid: str) -> str:
    return 'RandoCow.' + identity[:16] + '.' + slug_of(gid)


def plan_records(placements, extra, map_root, identity, settings_rows):
    """Build deterministic records for all shuffled ``cow`` placements."""
    records = []
    for placement in placements:
        if placement.get('source') != 'cow':
            continue
        gid = placement['id']
        entry = extra.get(gid)
        if not entry or not entry.get('variants'):
            raise ValueError('Cow placement without map variants: ' + gid)
        bases = set()
        variants = []
        for v in entry['variants']:
            actor_obj = map_root(v['resource'])['Actors'][v['index']]
            gyaml = actor_obj.get('Gyaml', '')
            if gyaml not in BASE_GIVE_EVENT:
                raise ValueError(f'Unexpected cow actor {gyaml!r} for {gid}')
            bases.add(gyaml)
            variants.append({'resource': v['resource'], 'index': v['index'], 'before': gyaml})
        if len(bases) != 1:
            raise ValueError(f'Cow variants have mixed base actors for {gid}: {sorted(bases)}')
        base_actor = bases.pop()
        base_event = BASE_GIVE_EVENT[base_actor]
        row = settings_rows.get(base_event)
        if row is None or not str(row.get('FlowchartFileName', '')).endswith('.evfc'):
            raise ValueError('Missing cow EventSetting row: ' + base_event)
        flow_stem = row['FlowchartFileName'].rsplit('/', 1)[-1][:-len('.evfc')]
        slug = slug_of(gid)
        event = PREFIX + slug
        flag = flag_name(identity, gid)
        records.append({
            'id': gid,
            'slug': slug,
            'actor': ACTOR_PREFIX + slug,
            'base_actor': base_actor,
            'reward_actor': placement.get('reward_actor', placement.get('after', placement.get('actor'))),
            'event': event,
            'base': base_event,
            'entry': row['EntryPointName'],
            'flow': FLOWS + flow_stem + '.bfevfl.zs',
            'flag': flag,
            'flag_hash': murmur3(flag),
            'variants': variants,
        })
    names = [r['event'] for r in records]
    if len(names) != len(set(names)) or set(names) & set(settings_rows):
        raise ValueError('Cow event name collision.')
    return records


def map_edits(records):
    """resource -> patch_strings edits swapping each cow actor's Gyaml."""
    edits = {}
    for record in records:
        for v in record['variants']:
            edits.setdefault(v['resource'], []).append({
                'path': ('Actors', v['index'], 'Gyaml'),
                'before': v['before'],
                'after': record['actor'],
            })
    return edits


def _alias_cow_rows(tables, base: str, target: str) -> None:
    """Copy every RSDB row keyed by ``base`` (ActorInfo, GameActorInfo, …) to ``target``."""
    for rows in tables.values():
        template = next((r for r in rows if isinstance(r, dict) and r.get('__RowId') == base), None)
        if template is None:
            continue
        if any(isinstance(r, dict) and r.get('__RowId') == target for r in rows):
            continue
        clone = copy.deepcopy(template)
        clone['__RowId'] = target
        rows.append(clone)
        rows.sort(key=lambda r: r['__RowId'])


def build_cow_packs(records, read_pack, tables):
    """Clone each cow's base pack, pointing ReplaceEventParam at its RandoCow event
    and EventRequestParam at Animal_Cow_GerudoValley_D_T (Npc_EventStarter talk)."""
    new = {}
    for record in records:
        base = record['base_actor']
        target = record['actor']
        src_files = read_pack(base)
        if src_files is None:
            raise ValueError('Base cow pack missing: ' + base)
        files = dict(src_files)
        actor_param_path = f'Actor/{base}.engine__actor__ActorParam.bgyml'
        if actor_param_path not in files:
            raise ValueError('ActorParam missing in cow pack: ' + base)
        ap_doc = byml_codec.load(files[actor_param_path])
        comps = ap_doc['root'].get('Components') or {}

        # Clone GameParameterTable, EventRequestParam, and ReplaceEventParam for this cow actor
        gpt_ref = comps.get('GameParameterTableRef')
        if not isinstance(gpt_ref, str) or pack_path(gpt_ref) not in files:
            raise ValueError('GameParameterTableRef missing in cow pack: ' + base)
        gpt_doc = byml_codec.load(files[pack_path(gpt_ref)])
        gpt_comps = gpt_doc['root'].setdefault('Components', {})

        erp_path = f'GameParameter/EventRequestParam/{target}.game__event__EventRequestParam.bgyml'
        files[erp_path] = byml_codec.dump({
            'endian': '<',
            'version': 7,
            'root': {
                'EventName': 'Work/Event/EventSetting/Animal_Cow_GerudoValley_D_T.engine__event__EventSettingParam.gyml',
            },
        })
        rep_path = f'GameParameter/ReplaceEventParam/{target}.game__ocarina__ReplaceEventParam.bgyml'
        files[rep_path] = byml_codec.dump({
            'endian': '<',
            'version': 7,
            'root': {
                'EventName': f"Work/Event/EventSetting/{record['event']}.engine__event__EventSettingParam.gyml",
            },
        })
        gpt_comps['EventRequestParam'] = '?' + erp_path
        gpt_comps['ReplaceEventParam'] = '?' + rep_path
        new_gpt_path = f'GameParameter/GameParameterTable/{target}.engine__actor__GameParameterTable.bgyml'
        files[new_gpt_path] = byml_codec.dump(gpt_doc)
        files[f'Actor/{target}.engine__actor__ActorParam.bgyml'] = byml_codec.dump({
            'endian': '<',
            'version': 7,
            'root': {
                '$parent': f'Work/Actor/{base}.engine__actor__ActorParam.gyml',
                'Components': {'GameParameterTableRef': '?' + new_gpt_path},
            },
        })

        template = f'Pack/Actor/{base}.pack.zs'
        new[f'Pack/Actor/{target}.pack.zs'] = (byml_codec.build_sarc(files), template)
        _alias_cow_rows(tables, base, target)
    return new


_ROAR_PARAMS = {
    'ASName': 'Roar',
    'IsWaitEnd': True,
    'Partial': '',
    'IsAllSlot': False,
    'ForceFadeInFrame': -1.0,
    'IsAnimeDriven': False,
}

_OTHER_SONG_TALK_PARAMS = {
    'IsWaitEnd': True,
    'IsCloseDialog': True,
    'EndDialogOption': 0,
    'IsAnimeDriven': False,
    'IsPlayASAllSlot': False,
    'ChoiceNumber': 0,
    'ChoiceLabel1': 0,
    'ChoiceLabel2': 0,
    'ChoiceLabel3': 0,
    'ChoiceLabel4': 0,
    'ChoiceDefaultNo': 0,
    'ChoiceCancelNo': 0,
    'IsNotBecomeSpeaker': False,
    'ChangeMstxtForActor': False,
    'IsAnonymous': False,
    'NotPlayLipSyncAnim': False,
    'IsOverrideStyle': False,
    'OverrideStyle': 0,
    'IsNotOpenIfSkipedMostRecent': False,
    'ASName': 'Talk',
    'MessageId': 'EventFlowMsg/Animal_Cow:Talk_06',
    'MaintainPerformanceState': 0,
}


def add_entries(raw, records):
    """Add ``RandoCow_Give_<slug>`` entry points to a cow flowchart.

    Link pulls out the Ocarina via ``Dm_SY_Ocarina/PlayOcarinaFree`` (with
    Epona's Song as recommended melody). When Epona's Song is played:
    * First time (``flag == False``, case 1): grants ``reward_actor`` via
      ``Dm_SY_GetInEvent/GetInEvent_NotTurn_NotNpc`` (or text-only get for
      display-only actors) with no empty bottle required, then sets ``flag = True``.
    * Subsequent times (``flag == True``, case 0): calls
      ``PushToBottleMilk_LinkHouse0`` with ``Npc_EventStarter`` to refill milk.
    """
    from evfl.actor import Actor
    from evfl.common import ActorIdentifier, StringHolder
    from evfl.container import Container
    from evfl.entry_point import EntryPoint
    from evfl.event import ActionEvent, Event, SubFlowEvent, SwitchEvent
    from evfl.util import make_index, make_rindex
    from oot_rando.patching.ap_mailbox import DISPLAY_ENTRY, DISPLAY_FLOW, is_display_only
    from oot_rando.patching.event_patch import GAMEDATA_ACTOR_PARAMS, POUCH_ACTOR_PARAMS

    flow = parse_flow(raw)
    chart = flow.flowchart
    expected = params_by_event(flow)
    entries = {e.name for e in chart.entry_points}
    events = {e.name for e in chart.events}
    local_milk = 'PushToBottleMilk_LinkHouse0' in entries

    actor_defaults = {
        'GameDataActor': GAMEDATA_ACTOR_PARAMS,
        'GameSystemActor': GAMEDATA_ACTOR_PARAMS,
        'EventSystemActor': GAMEDATA_ACTOR_PARAMS,
        'PouchSystemActor': POUCH_ACTOR_PARAMS,
        'Npc_EventStarter': {**GAMEDATA_ACTOR_PARAMS, 'ExceptionalBindType': 1},
    }

    def get_actor(actor_name: str):
        found = next(
            (a for a in chart.actors if a.identifier.name == actor_name and a.identifier.sub_name == ''),
            None,
        )
        if found is None:
            params = actor_defaults.get(actor_name)
            if params is None:
                raise ValueError(f'Cow flowchart missing actor {actor_name}')
            found = Actor()
            found.identifier = ActorIdentifier(actor_name)
            found.concurrent_clips = 1
            found.params = Container()
            found.params.data = dict(params)
            chart.actors.append(found)
        return found

    def holder(collection, member: str):
        found = next((x for x in collection if x.v == member), None)
        if found is None:
            found = StringHolder(member)
            collection.append(found)
        return found

    def add_action(ev_name: str, actor_name: str, action_name: str, params_dict: dict | None):
        owner = get_actor(actor_name)
        ev = Event()
        ev.name, ev.data = ev_name, ActionEvent()
        ev.data.actor = make_rindex(owner)
        ev.data.actor_action = make_rindex(holder(owner.actions, action_name))
        if params_dict is not None:
            ev.data.params = Container()
            ev.data.params.data = dict(params_dict)
        chart.events.append(ev)
        events.add(ev_name)
        expected[ev_name] = None if params_dict is None else dict(params_dict)
        return ev

    def add_switch(ev_name: str, actor_name: str, query_name: str, params_dict: dict | None, cases_map: dict):
        owner = get_actor(actor_name)
        ev = Event()
        ev.name, ev.data = ev_name, SwitchEvent()
        ev.data.actor = make_rindex(owner)
        ev.data.actor_query = make_rindex(holder(owner.queries, query_name))
        if params_dict is not None:
            ev.data.params = Container()
            ev.data.params.data = dict(params_dict)
        ev.data.cases = {k: make_index(v) for k, v in cases_map.items() if v is not None}
        chart.events.append(ev)
        events.add(ev_name)
        expected[ev_name] = None if params_dict is None else dict(params_dict)
        return ev

    def add_subflow(ev_name: str, res_flow: str, ep_name: str, params_dict: dict | None, subflow_list: list):
        ev = Event()
        ev.name, ev.data = ev_name, SubFlowEvent()
        ev.data.res_flowchart_name = res_flow
        ev.data.entry_point_name = ep_name
        if params_dict is not None:
            ev.data.params = Container()
            ev.data.params.data = dict(params_dict)
        idx = len(chart.events)
        chart.events.append(ev)
        events.add(ev_name)
        expected[ev_name] = None if params_dict is None else dict(params_dict)
        subflow_list.append(idx)
        return ev

    # Ensure top-level Npc_EventStarter exists before constructing ActorIdentifier references to it
    get_actor('Npc_EventStarter')

    for record in records:
        name = record['event']
        base_entry = record['entry']
        if base_entry not in entries:
            raise ValueError(f"Cow base entry missing: {record['flow']}/{base_entry}")
        if name in entries or any(e.startswith(name + '_') for e in events):
            raise ValueError('Cow entry/event already present: ' + name)

        sub_indices: list[int] = []
        reward_actor = record['reward_actor']

        talked = add_action(
            name + '_Talked',
            'GameDataActor',
            'EventTriggerSetGameDataBool',
            {'GameDataName': 'Animal_Cow_HaveTalked', 'Index': -1, 'Value': True},
        )

        # Repeat visits (flag == True, case 0): refill milk into empty bottle via Npc_EventStarter
        milk = add_subflow(
            name + '_Milk',
            '' if local_milk else 'Animal_Cow',
            'PushToBottleMilk_LinkHouse0',
            {'Animal_Cow': ActorIdentifier(name='Npc_EventStarter')},
            sub_indices,
        )
        milk.data.nxt = make_index(talked)

        # First collection (flag == False, case 1): grant shuffled reward, then set saved flag
        mark = add_action(
            name + '_Mark',
            'GameDataActor',
            'EventTriggerSetGameDataBool',
            {'GameDataName': record['flag'], 'Index': -1, 'Value': True},
        )
        mark.data.nxt = make_index(talked)

        if is_display_only(reward_actor):
            give_first = add_action(
                name + '_Give',
                'PouchSystemActor',
                'EventTriggerAddOrRemovePouchContent',
                {
                    'Num': 1,
                    'IsEquipDIrect': False,
                    'IsSetMessageTargetActorName': True,
                    'Actor': reward_actor,
                    'IsGetEvent': False,
                },
            )
            show = add_subflow(
                name + '_Show',
                DISPLAY_FLOW,
                DISPLAY_ENTRY,
                {'ActorName': reward_actor},
                sub_indices,
            )
            give_first.data.nxt = make_index(show)
            show.data.nxt = make_index(mark)
        else:
            give_first = add_subflow(
                name + '_Give',
                'Dm_SY_GetInEvent',
                'GetInEvent_NotTurn_NotNpc',
                {'ActorName': reward_actor, 'IsNpcEventStarter': False},
                sub_indices,
            )
            give_first.data.nxt = make_index(mark)

        # case 0 = True (already collected -> milk refill), case 1 = False (first time -> shuffled item)
        chk = add_switch(
            name + '_Check',
            'GameDataActor',
            'EventQueryIsGameDataBool',
            {'GameDataName': record['flag'], 'Index': -1},
            {0: milk, 1: give_first},
        )

        # Epona's Song reaction: turn toward cow + moo, then check flag
        turn = add_subflow(
            name + '_Turn',
            'InitTalk',
            'InitTalk_OnEvent_NoCamera_NoTalk',
            {
                'Arg_Turn': 0,
                'Arg_Greeting': 3,
                'InstanceName': '',
                'Arg_Actor': ActorIdentifier(name='Npc_EventStarter'),
                'ActorName': 'Npc_EventStarter',
            },
            sub_indices,
        )
        roar = add_action(name + '_Roar', 'Npc_EventStarter', 'EventPlayAS', _ROAR_PARAMS)
        turn.data.nxt = make_index(roar)
        roar.data.nxt = make_index(chk)

        # Non-Epona melody reaction (canceling Ocarina with B exits immediately)
        other_turn = add_subflow(
            name + '_OtherTurn',
            'InitTalk',
            'InitTalk_OnEvent_NoCamera_NoTalk',
            {
                'Arg_Turn': 0,
                'Arg_Greeting': 3,
                'InstanceName': '',
                'Arg_Actor': ActorIdentifier(name='Npc_EventStarter'),
                'ActorName': 'Npc_EventStarter',
            },
            sub_indices,
        )
        other_roar = add_action(name + '_OtherRoar', 'Npc_EventStarter', 'EventPlayAS', _ROAR_PARAMS)
        other_talk = add_action(name + '_OtherTalk', 'Npc_EventStarter', 'EventTalk', _OTHER_SONG_TALK_PARAMS)
        other_turn.data.nxt = make_index(other_roar)
        other_roar.data.nxt = make_index(other_talk)
        other_talk.data.nxt = make_index(talked)

        other_song = add_switch(
            name + '_OtherSong',
            'GameSystemActor',
            'EventQueryMelodyTypeForNormal',
            None,
            {m: other_turn for m in (0, 3, 4, 5, 12)},
        )

        # Ocarina listening sequence (MelodyType=1 = Epona's Song)
        is_epona = add_switch(
            name + '_IsEpona',
            'GameSystemActor',
            'EventQueryIsRecommendedMelody',
            None,
            {0: turn, 1: other_song},
        )
        oca_off = add_action(
            name + '_OcaOff',
            'GameDataActor',
            'EventTriggerSetGameDataBool',
            {'GameDataName': 'IsOcarinaEvent_Cow_GiveMilk_Ocarina', 'Index': -1, 'Value': False},
        )
        oca_off.data.nxt = make_index(is_epona)

        play = add_subflow(
            name + '_Play',
            'Dm_SY_Ocarina',
            'PlayOcarinaFree',
            {'MelodyType': 1, 'HasRecommendedMelody': True},
            sub_indices,
        )
        play.data.nxt = make_index(oca_off)

        wait = add_action(
            name + '_Wait',
            'EventSystemActor',
            'EventWait',
            {'Frames': 1, 'IsWaitEnd': True},
        )
        wait.data.nxt = make_index(play)

        oca_on = add_action(
            name + '_OcaOn',
            'GameDataActor',
            'EventTriggerSetGameDataBool',
            {'GameDataName': 'IsOcarinaEvent_Cow_GiveMilk_Ocarina', 'Index': -1, 'Value': True},
        )
        oca_on.data.nxt = make_index(wait)

        start = oca_on
        if record['base_actor'] == 'Animal_Cow_GerudoValley':
            guard0 = add_action(name + '_Guard0', 'Npc_Gerudo_003', 'EventTriggerParticipateEvent', None)
            terror = add_action(
                name + '_Terror',
                'GameDataActor',
                'EventTriggerSetGameDataBool',
                {'Index': -1, 'Value': True, 'GameDataName': 'GerudoValley_Npc_Gerudo_003_Terror'},
            )
            guard0.data.nxt = make_index(terror)
            terror.data.nxt = make_index(oca_on)
            start = guard0
        elif record['base_actor'] == 'Animal_Cow_GerudoFortress':
            guard0 = add_action(name + '_Guard0', 'Npc_Gerudo_003_Adult', 'EventTriggerParticipateEvent', None)
            guard1 = add_action(name + '_Guard1', 'Npc_Gerudo_008', 'EventTriggerParticipateEvent', None)
            guard0.data.nxt = make_index(guard1)
            guard1.data.nxt = make_index(oca_on)
            start = guard0

        entry = EntryPoint(name)
        entry.main_event = make_index(start)
        entry._sub_flow_event_indices = sub_indices
        chart.entry_points.append(entry)
        entries.add(name)

    stream = io.BytesIO()
    flow.write(stream)
    result = stream.getvalue()
    checked = parse_flow(result)
    if params_by_event(checked) != expected:
        raise ValueError('Cow adapter changed unrelated flowchart parameters.')
    return result


_STATIC_COW_SUBFLOWS = (
    'ActionGuide',
    'Animal_Cow',
    'Common_Camera_Pln',
    'Dm_SY_Get',
    'Dm_SY_GetInEvent',
    'Dm_SY_Ocarina',
    'GetPouchContent',
    'InitTalk',
    'NaviEventCommon',
)


def add_analyzed_rows(raw, records, current=None):
    """Copy GameAnalyzedEventInfo rows for each cow with full transitive SubFlowList & ChildEventList."""
    from oot_rando.patching.event_info import SWITCH_CALL, cached_charts, closure, flow_name, reachable_transitions

    document = byml_codec.load(raw)
    rows = document['root']
    by_id = {row['__RowId']: row for row in rows}
    charts = cached_charts(current) if current is not None else None
    memo_flows, memo_trans = {}, {}
    added = 0
    for record in records:
        if record['event'] in by_id:
            raise ValueError('GameAnalyzedEventInfo row already present: ' + record['event'])
        base = by_id.get(record['base'])
        if base is None:
            continue
        row = copy.deepcopy(base)
        row['__RowId'] = record['event']
        own_flow = flow_name(record['flow'])
        subflows = set(row.get('SubFlowList') or []) | set(_STATIC_COW_SUBFLOWS)
        children = set(row.get('ChildEventList') or [])
        if charts is not None and own_flow:
            call = (own_flow, record['event'])
            subflows |= closure({call}, charts, memo_flows)
            children |= set(reachable_transitions(call, charts, memo_trans))
        subflows -= {own_flow, SWITCH_CALL[0], None, ''}
        for child in list(children):
            children.update((by_id.get(child) or {}).get('ChildEventList') or [])
        children.discard(record['event'])
        row['SubFlowList'] = sorted(subflows, key=str.lower)
        if children:
            row['ChildEventList'] = sorted(children, key=str.lower)
        rows.append(row)
        by_id[record['event']] = row
        added += 1
    rows.sort(key=lambda row: row['__RowId'])
    return byml_codec.dump(document), added


def by_flow(records):
    flows = {}
    for record in records:
        flows.setdefault(record['flow'], []).append(record)
    return flows
