"""Free Epona (option ``free_epona``): Epona's Song alone makes Epona Link's horse.

In the remake, Epona's Song only calls an *owned* horse (``EventQueryHasOwnedHorse``), and a horse
becomes owned only through ``EventCopyAndRegisterOwnedHorse`` run on an Epona actor. The game runs
it once, when adult Link escapes Lon Lon Ranch on her after Ingo's race (``Get_Epona``, survey
11/12).

With this option, the first time adult Link plays Epona's Song without an owned horse, where
the game would call an owned horse (a map that allows riding, Event5, and a spot she can reach,
Link's state 39, Event9), the song starts a small event of our own (:data:`OWN_EVENT`). That event
creates its own Epona (event member create method 1, as the Ocarina event creates its camera
locator and lights), completes the ``Get_Epona`` quest, registers that Epona as Link's horse,
sends her offstage and moves Link's horse to a spot the game itself uses (Gerudo Valley, as the
Spirit quest does). The song then goes on to the game's own owned-horse call: she neighs but
cannot come yet, because the game only carries out the move once the whole Ocarina event has
ended. From the second song on she comes, everywhere. After that she is owned for good: no
ranch visit, no race, no rupees.

Why the move (Ryan, 11/12, Longshot 4.1): the horse is registered where the event's Epona stands;
by the castle bridge that spot has no ground for a horse, and the registered horse stayed stuck for
good (even with the event's Epona placed next to Link first, as OOTRR does). Tried and dropped:
calling her in the same song after a pause ("Epona can't come right now", then only a neigh), and
a call started by the global sequence once the Ocarina event was over (a neigh, then a crash once
it also prepared the call).

The Epona actor lives in its own event: the Ocarina event loads the Epona's Song flow every time
the Ocarina comes out, and an event creates every create-method-1 member of the flows it loads,
so an Epona member in the song flow would make a new Epona at every Ocarina use. The new event
is started by ``EventTransition``, like Pierre's appearance from the Ocarina, and its event table
rows copy Pierre's (``AppearPierre_ByScarecrowSong``).

Logic: ``can_ride_epona`` becomes "adult with Epona's Song" (``logic.rules``). The vanilla rule
already ignored Ingo's race and its rupees; it no longer needs the ranch visit either.
Validated in game on Longshot 4.1 (Ryan, 11/12): the first song claims her (castle bridge and open
field), the second calls her, anywhere, after a reload too.
"""
import copy
import io

from oot_rando.formats import byml_codec
from oot_rando.formats.evfl_tools import case_target, event_params_of, parse_flow

OPTION = 'free_epona'
SONG_FLOW = 'Event/EventFlow/Dm_SY_Ocarina_EponaSong.bfevfl.zs'
OWNED_SWITCH = 'Event1'           # EventQueryHasOwnedHorse: 0 owned (calls her), 1 not owned
OWNED_PATH = 'Event5'             # the owned-horse path: riding allowed here? then call her
UNOWNED_PATH = 'Event23'          # vanilla without a horse: the ranch's horse-call around
OWN_EVENT = 'RandoEponaOwn'
OWN_FLOW = 'Event/EventFlow/' + OWN_EVENT + '.bfevfl.zs'
PREFIX = 'RandoFreeEpona_'
RIDE_CHECK = PREFIX + 'CanRide'
SPOT_CHECK = PREFIX + 'CanCallHere'
START = PREFIX + 'Own'
PREPARE = PREFIX + 'Prepare'
CALL_SPOT = 'Event9'              # vanilla: player state 39 (a spot Epona can reach), then the call
PREPARE_EVENT = 'Event11'         # vanilla, Ocarina out with a horse owned: prepare her call
EVENT_SETTINGS = 'RSDB/EventSetting.Product.111.rstbl.byml.zs'
ANALYZED = 'RSDB/GameAnalyzedEventInfo.Product.111.rstbl.byml.zs'
TEMPLATE_ROW = 'AppearPierre_ByScarecrowSong'     # started from the Ocarina by EventTransition
PLAYER_BASE = ('Work/Event/EventSetting/EventSettingComponent/GameEventBaseSetting/'
               'PlayerPos.game__event__GameEventBaseSetting.gyml')   # Dm_SY_Ocarina's: around Link
EPONA = 'Animal_Epona_Adult'
QUEST = 'Get_Epona'
# Dm_SY_Ocarina's Pierre transition, parameter for parameter.
TRANSITION = {'EventName': OWN_EVENT, 'IsWaitEnd': True, 'SpecialEventActionType': 1, 'FadeInTypeEventEnd': 0}
SYSTEM_PARAMS = {'EventMemberCreateMethod': 0, 'IsBindNearestActor': False, 'IsGrounding': False,
                 'IsWorld': False, 'UseEventModelAnime': '使用しない', 'UseEventAS': '使用しない'}
# Get_Epona's Epona member (rows survey 11/12), created by the event itself (method 1).
EPONA_PARAMS = dict(SYSTEM_PARAMS, EventMemberCreateMethod=1, **{
    'EquipmentUser_Weapon': '', 'EquipmentUser_Weapon_EquipmentState': 0,
    'EquipmentUser_SubWeapon': '', 'EquipmentUser_SubWeapon_EquipmentState': 0,
    'EquipmentUser_Shield': '', 'EquipmentUser_Shield_EquipmentState': 0,
    'EquipmentUser_Bow': '', 'EquipmentUser_Bow_EquipmentState': 0,
    'EquipmentUser_Tool': '', 'EquipmentUser_SubTool': '', 'EquipmentUser_Accessory1': '',
    'EquipmentUser_Accessory2': '', 'EquipmentUser_Accessory3': '', 'EquipmentUser_Accessory4': ''})
# The new event, in order: (name, actor, action, parameters). Get_Epona's own completion
# (Event200 → Event202 → Event201: quest complete, register, offstage), the banner kept.
OWN_STEPS = (
    (OWN_EVENT + '_Quest', 'ChallengeSystemActor', 'EventExecuteProgressChallengeStep',
     {'ChallengeName': QUEST, 'StepName': 'Complete', 'IsWaitEnd': True,
      'IsIgnoreCompletedChallenge': True, 'IsIgnoreChallengeProgressUI': False}),
    (OWN_EVENT + '_Register', EPONA, 'EventCopyAndRegisterOwnedHorse', {'IsWaitEnd': True}),
    (OWN_EVENT + '_Offstage', EPONA, 'EventGoOffstageForUser',
     {'IsWaitEnd': True, 'IsSleepXLink': True, 'ExecuteSetSpeedZeroEveryFrame': False,
      'IsRidingTargetGoOffstage': False}),
    # The event's Epona appears at Link's feet: where a horse cannot stand (the castle side of
    # its bridge), the horse registered from her stayed stuck for good (Ryan, 11/12). Moved
    # at once where the game itself leaves her (SageOfSpirit Event60/Event236, Gerudo Valley),
    # the song's own call then brings her from there, as for a horse won at the ranch.
    (OWN_EVENT + '_SafeSpot', 'GameSystemActor', 'EventTriggerRequestOwnedHorseForceChangeBanc',
     {'Banc': 'GerudoValley', 'Position': [-46.12677001953125, 101.66840362548828, -9.52242374420166],
      'RotY': -31.0}),
)


def enabled(options):
    return bool((options or {}).get(OPTION))


def _actor(chart, name, params):
    from evfl.actor import Actor
    from evfl.common import ActorIdentifier
    from evfl.container import Container
    actor = next((a for a in chart.actors if str(a.identifier) == name), None)
    if actor is None:
        actor = Actor()
        actor.identifier = ActorIdentifier(name)
        actor.concurrent_clips = 1
        actor.params = Container()      # a named actor without parameters crashes the game
        actor.params.data = dict(params)
        chart.actors.append(actor)
    return actor


def song_owns_epona(raw):
    """``Dm_SY_Ocarina_EponaSong``: an adult song without an owned horse, where riding is allowed,
    starts :data:`OWN_EVENT`, then takes the owned-horse path (which calls her). Elsewhere, and
    once she is owned, the song is unchanged. Returns (bytes, report)."""
    from evfl.util import make_index
    from oot_rando.patching.story_fixes import _Chart
    flow = _Chart(raw)
    owned = flow.event(OWNED_SWITCH, 'SwitchEvent')
    has, lacks = case_target(owned, 0), case_target(owned, 1)
    query = owned.data.actor_query.v.v
    if (query != 'EventQueryHasOwnedHorse' or has is None or has.name != OWNED_PATH
            or lacks is None or lacks.name != UNOWNED_PATH):
        raise ValueError('Unexpected Epona\'s Song flow (already patched?).')
    ride = flow.event(OWNED_PATH, 'SwitchEvent')
    if ride.data.actor_query.v.v != 'EventQueryIsCurrentSceneEnableRide':
        raise ValueError('Unexpected owned-horse path in Epona\'s Song.')
    spot = flow.event(CALL_SPOT, 'SwitchEvent')
    prepare = flow.event(PREPARE_EVENT, 'ActionEvent')
    if (spot.data.actor_query.v.v != 'EventQueryCheckPlayerState' or case_target(spot, 0).name != 'Event8'
            or prepare.data.actor_action.v.v != 'EventTriggerStartToPrepareForCallOwnedHorse'):
        raise ValueError('Unexpected horse call in Epona\'s Song.')
    _actor(flow.chart, 'EventSystemActor', SYSTEM_PARAMS)
    # She is made Link's horse only where the game itself would call an owned horse: the map
    # allows riding (Event5) and Link stands where she can come (Event9). The Ocarina came out
    # before she was owned, so her call was never prepared (Event11): prepare it, then call.
    ready = flow.action(PREPARE, 'GameSystemActor', 'EventTriggerStartToPrepareForCallOwnedHorse',
                        event_params_of(prepare), has)
    start = flow.action(START, 'EventSystemActor', 'EventTransition', dict(TRANSITION), ready)
    here = flow.switch(SPOT_CHECK, 'EventQueryCheckPlayerState', event_params_of(spot), start, lacks,
                       actor='Player_Event')
    check = flow.switch(RIDE_CHECK, 'EventQueryIsCurrentSceneEnableRide', None, here, lacks,
                        actor='GameSystemActor')
    owned.data.cases[1] = make_index(check)
    result, events = flow.write()
    written = events[OWNED_SWITCH].data.cases
    if (written[0].v.name != OWNED_PATH or written[1].v.name != RIDE_CHECK
            or case_target(events[RIDE_CHECK], 0).name != SPOT_CHECK
            or case_target(events[RIDE_CHECK], 1).name != UNOWNED_PATH
            or case_target(events[SPOT_CHECK], 0).name != START
            or case_target(events[SPOT_CHECK], 1).name != UNOWNED_PATH
            or event_params_of(events[SPOT_CHECK]) != event_params_of(spot)
            or events[START].data.nxt.v.name != PREPARE
            or events[PREPARE].data.nxt.v.name != OWNED_PATH
            or event_params_of(events[START]) != TRANSITION):
        raise ValueError('Free Epona wrongly chained in Epona\'s Song.')
    return result, {'flow': SONG_FLOW, 'switch': OWNED_SWITCH, 'check': RIDE_CHECK, 'spot': SPOT_CHECK,
                    'prepare': PREPARE, 'event': OWN_EVENT}


def own_flow(template_raw):
    """The new event's flowchart (:data:`OWN_FLOW`), written in the container of ``template_raw``
    (any game flow: only its format version is kept)."""
    from evfl.container import Container
    from evfl.entry_point import EntryPoint
    from evfl.event import ActionEvent, Event
    from evfl.util import make_index, make_rindex
    flow = parse_flow(template_raw)
    chart = flow.flowchart
    flow.name = chart.name = OWN_EVENT
    flow.timeline = None
    chart.actors, chart.events, chart.entry_points = [], [], []
    events = []
    for name, actor_name, act, params in OWN_STEPS:
        actor = _actor(chart, actor_name, EPONA_PARAMS if actor_name == EPONA else SYSTEM_PARAMS)
        holder = next((h for h in actor.actions if h.v == act), None)
        if holder is None:
            from evfl.common import StringHolder
            holder = StringHolder(act)
            actor.actions.append(holder)
        data = ActionEvent()
        data.actor = make_rindex(actor)
        data.actor_action = make_rindex(holder)
        data.params = Container()
        data.params.data = dict(params)
        event = Event()
        event.name, event.data = name, data
        chart.events.append(event)
        events.append(event)
    for event, following in zip(events, events[1:] + [None]):
        event.data.nxt = make_index(following)
    entry = EntryPoint(OWN_EVENT)
    entry.main_event = make_index(events[0])
    chart.entry_points.append(entry)
    stream = io.BytesIO()
    flow.write(stream)
    result = stream.getvalue()
    check_own_flow(result)
    return result


def check_own_flow(raw):
    """Raise ValueError unless ``raw`` is exactly the event :func:`own_flow` builds."""
    chart = parse_flow(raw).flowchart
    if chart.name != OWN_EVENT or [e.name for e in chart.entry_points] != [OWN_EVENT]:
        raise ValueError('Free Epona event: wrong name or entry.')
    event = chart.entry_points[0].main_event.v
    for name, actor_name, act, params in OWN_STEPS:
        data = event.data if event is not None else None
        if (event is None or event.name != name or str(data.actor.v.identifier) != actor_name
                or data.actor_action.v.v != act or event_params_of(event) != params):
            raise ValueError('Free Epona event: unexpected step ' + name)
        event = data.nxt.v
    if event is not None or len(chart.events) != len(OWN_STEPS):
        raise ValueError('Free Epona event: unexpected extra events.')
    epona = next(a for a in chart.actors if str(a.identifier) == EPONA)
    if dict(epona.params.data) != EPONA_PARAMS:
        raise ValueError('Free Epona event: unexpected Epona member.')


def event_row(settings_raw):
    """The event table (``EventSetting``) with the row of :data:`OWN_EVENT` (Pierre's, around Link)."""
    document = byml_codec.load(settings_raw)
    rows = document['root']
    by_id = {row['__RowId']: row for row in rows}
    if OWN_EVENT in by_id:
        raise ValueError('EventSetting row already present: ' + OWN_EVENT)
    row = copy.deepcopy(by_id[TEMPLATE_ROW])
    row.update({'__RowId': OWN_EVENT, 'EntryPointName': OWN_EVENT, 'EventBaseSetting': PLAYER_BASE,
                'FlowchartFileName': f'Work/Event/EventFlow/{OWN_EVENT}.evfc'})
    rows.append(row)
    rows.sort(key=lambda r: r['__RowId'])
    return byml_codec.dump(document)


def analyzed_row(info_raw):
    """``GameAnalyzedEventInfo`` with the row of :data:`OWN_EVENT`: it calls no other flowchart
    and starts no other event."""
    document = byml_codec.load(info_raw)
    rows = document['root']
    by_id = {row['__RowId']: row for row in rows}
    if OWN_EVENT in by_id:
        raise ValueError('GameAnalyzedEventInfo row already present: ' + OWN_EVENT)
    row = copy.deepcopy(by_id[TEMPLATE_ROW])
    row.pop('SubFlowList', None)
    row.pop('ChildEventList', None)
    row['__RowId'] = OWN_EVENT
    rows.append(row)
    rows.sort(key=lambda r: r['__RowId'])
    return byml_codec.dump(document)


def expected_row(game_raw, analyzed=False):
    """The :data:`OWN_EVENT` row a seed's table must hold, from the game's own table ``game_raw``."""
    built = byml_codec.load((analyzed_row if analyzed else event_row)(game_raw))['root']
    return next(r for r in built if r['__RowId'] == OWN_EVENT)
