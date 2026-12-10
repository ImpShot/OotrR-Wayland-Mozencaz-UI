"""Automatic skip of gameplay cutscenes and forced story dialogues.

When ``auto_skip_cutscenes`` is enabled, two deterministic passes run over the
game's ``EventFlow`` resources (after story/song/item patches and before
``complete_event_info``):

1. **Timeline movies (85 gameplay ``Dm_*`` ``TimelineEvent``s)**:
   Every ``EventSystemActor.EventTransition`` to a non-ending ``Dm_*`` timeline
   movie (leaving ``Dm_Ending_*``, ``Dm_StaffCredit_*``, and ``Dm_Title_*``
   intact) is replaced in place by ``GameDataActor.EventTriggerSetGameDataBool``
   setting ``HavePlayedEvent.<EventName> = True``. Any downstream
   ``EventQueryIsEventSkipedMostRecent`` switch for that transition is routed to
   ``case 0`` (Nintendo's hand-authored skip setup: ``BossAppearSkip_*``, boss
   BGM start/stop, ``OpeningEvent`` Navi warp, camera resets), and transitions
   with ``FadeInTypeEventEnd != 0`` (except ``OpeningEvent::Event3`` prior to
   initial load fade close) chain a 1-frame ``UISystemActor.EventEventFadeIn``
   so callers that faded out beforehand never stay on a black screen.

2. **Flow-driven story cutscenes and forced interruptions**:
   In story ``Dm_*`` cutscene flows, forced Navi/story flows, and cutscene-only
   branches of mixed quest flows, non-choice ``DIALOGUE_ACTIONS`` are replaced
   in place with a non-blocking 1-frame ``EventSystemActor.EventWait``. The six
   pure story fake-choice cutscenes (Zelda window/courtyard, Saria's Song,
   King Zora scoot, Nabooru, Gerudo jail pass) also resolve their ``TalkChoice``
   switches directly to the non-looping progression branch. Non-physical story
   cutscene flows additionally clamp cosmetic waits, camera pans, and blocking
   actor poses while keeping every item grant, ``Rando*`` marker/hook, quest
   step, ``GameData`` write, map warp, and ``EventRequestActor`` world gimmick
   intact.
"""
from __future__ import annotations

import io
from typing import Iterable

from oot_rando.formats.evfl_tools import links_to, next_events, params_by_event, parse_flow
from oot_rando.formats.inspect_resources import Byml
from oot_rando.patching.event_patch import GAMEDATA_ACTOR_PARAMS
from oot_rando.patching.qol_patches import AREA_PRESENTATIONS, DIALOGUE_ACTIONS, LINK_HOUSE_EXIT, SKIP_FADE_IN_PARAMS

FLOW_PREFIX = 'Event/EventFlow/'
FLOW_SUFFIX = '.bfevfl.zs'
WORK_FLOW_PREFIX = 'Work/Event/EventFlow/'
WORK_FLOW_SUFFIX = '.evfc'

EXCLUDED_TIMELINE_PREFIXES = (
    'Dm_Ending_',
    'Dm_StaffCredit_',
    'Dm_Title_',
)

EXCLUDED_DM_FLOW_PREFIXES = (
    'Dm_SY_',
    'Dm_Ending_',
    'Dm_StaffCredit_',
    'Dm_Title_',
)

# System arrival/escape flows whose embedded Sheik/Deku Tree dialogue is forced story text,
# while their loading/banc/item-get timings stay untouched.
SYSTEM_DIALOGUE_ONLY_FLOWS = frozenset((
    'Dm_SY_BancChangeArrive',
    'Dm_SY_BancChange_EscapeDungeon',
))

# Forced story / Navi interruption flows outside the ``Dm_*`` namespace whose entrypoints
# are automatic cutscenes or forced prompts (never voluntary NPC shop/minigame menus).
FULL_STORY_NON_DM_FLOWS = frozenset((
    'AllSage',
    'Defeat_Ganon',
    'LostWood_ScrubForestStageElder_SkullMaskFirst',
    'LostWood_ScrubForestStageElder_TrueMaskFirst',
    'Market_Adult_Field_AdultToChild',
    'Market_Child_Field_ChildToAdult',
    'Meet_DekuTree',
    'NaviChat',
    'NaviHint',
    'NaviTips',
    'PoeSpiritTalkEvent',
    'SacredForestMeadow',
    'SageOfForest',
    'SageOfShadow',
    'SageOfSpirit_RescueCarpenter',
    'SubEvent_GetEponaSong',
    'SubEvent_HitTargetOfDekuScrub',
))

# Flows excluded from mixed-quest auto-dialogue stripping (shops, minigames, signs,
# gossip stones, cows/dogs, mask lending, boss rush, system helpers).
EXCLUDED_QUEST_PREFIXES = (
    'ActionGuide',
    'Animal_',
    'Common_',
    'Default',
    'Diary_',
    'DisplayShop',
    'DmF_',
    'DreamBossStage',
    'Enemy_Dictionary',
    'Enemy_Scrub_Business',
    'Field_PlantMagicBean',
    'GossipStone',
    'HrlField_Note_',
    'LinkLendMask',
    'LinkSleepInBed',
    'MiniGame',
    'Minigame',
    'NPC_',
    'Navi_EnemyHint_',
    'Npc',
    'Obj_',
    'OpenActionGuide',
    'OpeningEvent',
    'RepairCuttableSignboard',
    'ShieldHylianNaviHintBootEvent',
    'ShowItem',
    'Signboard',
    'SimpleShop',
    'StoneBirdStatue',
    'SubEvent_AllBossBattle',
    'SubEvent_FindRichard',
    'SubEvent_MaskSalesman',
    'TitleEvent',
    'TriForcePoint',
    'TriggerSongOfTimeBlock',
    'WarpEvent',
)

VOLUNTARY_COMPONENT_LISTS = frozenset((
    'NPCTalk',
    'NPCTalkNoPause',
    'NPCNear',
    'NPCGatherNear',
    'NPCGatherTalkNoPause',
    'NPCEachFrame',
    'EnemyScrubBusinessTalk',
    'FlowchartEventNpcNoPause',
    'FlowchartEvent_GossipStoneAT',
))

# Six pure story cutscenes with fake dialogue choices (no gameplay branch / shop / trade):
# map flow name -> {SwitchEvent name: non-looping progression case index}.
CHOICE_OVERRIDES: dict[str, dict[str, int]] = {
    'Dm_DesertColossus_0025': {'Event69': 0},
    'Dm_Gerudo_0025': {'Event297': 0, 'Event28': 0},
    'Dm_HrlCastle_0035': {'Event58': 0},
    'Dm_HrlCastle_0050': {'Event17': 3, 'Event53': 2, 'Event15': 2, 'Event100': 0},
    'Dm_MelodyGet_Saria': {'Event81': 0},
    'Dm_Zora_0010': {'Event56': 0},
}

# Cutscene flows that drive physical actors/spawns (Poe Sisters, Goron pot drops,
# Biggoron trade, Great Fairies, Jabu blue-warp prompt): strip non-choice text only,
# preserving physical actor timings and camera/wait synchronization.
DIALOGUE_ONLY_DM_FLOWS = frozenset((
    'Dm_DeathMtTrail_0010',
    'Dm_DeathMtTrail_0050',
    'Dm_FairyFountain_Courage',
    'Dm_FairyFountain_Din',
    'Dm_FairyFountain_Frore',
    'Dm_FairyFountain_Nayru',
    'Dm_FairyFountain_Power',
    'Dm_FairyFountain_Wisdom',
    'Dm_ForestTemple_0010',
    'Dm_ForestTemple_0011',
    'Dm_ForestTemple_0012',
    'Dm_ForestTemple_0015',
    'Dm_ForestTemple_0017',
    'Dm_ForestTemple_0021',
    'Dm_ForestTemple_0022',
    'Dm_ForestTemple_0031',
    'Dm_ForestTemple_0032',
    'Dm_Goron_0040',
    'Dm_Goron_0045',
    'Dm_InsideJabu_Jabu_0050',
))

WORLD_REQUEST_ACTORS = frozenset((
    'EventRequestActor',
    'EventProxyRequestActor',
))

COSMETIC_FAST_ACTIONS = frozenset((
    'EventDemoProductSupportComment',
    'EventNaviMoveToTargetActor',
    'EventNaviMoveToTargetPos',
    'EventNPCTurnToTarget',
    'EventPlayAS',
    'EventPlayerPlayASForFlowchart',
    'EventPlayerTurnAndLook',
    'EventSetAdvancedDoFForFlowchart',
))

# One-time map-triggered scenes whose trigger never arms when these saved flags are already set at
# the start of a new game (written by the opening, like the area presentation pre-marks):
#
# * Child Master Sword discovery (``DoorOfTime/DoorOfTime_DiscoverySword``, map logic
#   ``Logic/Market_Child_Prefab_0fe5``): its sensor area exists only while
#   ``Market_Child_FoundMasterSword`` is false and the request only while ``Dm_TimeTemple_0020``
#   is unplayed. A child back from the pedestal (adult start, or any return trip before the first
#   child visit) was stopped mid-walk, faded out and warped back in front of the pedestal (09/12).
#   The scene's own writes are kept: the first-time light shaft flag. Nothing else in the game
#   reads the three flags (scan of 1.1.1, 09/12).
START_VALUES = {
    'HavePlayedEvent.Dm_TimeTemple_0020': True,
    'Market_Child_FoundMasterSword': True,
    'Market_Child_TimeTemple_DeleteLightShaft_FirstTime_00': True,
    # First-visit area mini-cutscenes / name cards (Lon Lon Ranch, Lake Hylia, Inside Deku Tree):
    # none advance quest steps; pre-marking their HavePlayedEvent + IsVisitLocation flags skips
    # the unskippable camera pan / name frame while keeping map locations revealed.
    'HavePlayedEvent.Dm_LonLon_0010': True,
    'LonLonRanch_IsVisited_Child': True,
    'IsVisitLocation.LonLonRanch': True,
    'HavePlayedEvent.Dm_LakeHrl_0000': True,
    'HavePlayedEvent.Dm_LakeHrl_0003': True,
    'HavePlayedEvent.Dm_LakeHrl_0005': True,
    'IsVisitLocation.LakeHylia': True,
    'HavePlayedEvent.Dm_Deku_0000': True,
    'IsVisitLocation.InsideTheDekuTree': True,
    'HavePlayedEvent.Dm_Kokiri_0000': True,
    'HavePlayedEvent.Dm_HrlCastle_0005': True,
    'IsVisitLocation.Market': True,
    'HavePlayedEvent.Dm_Kakariko_0000': True,
    'IsVisitLocation.KakarikoVillage': True,
    # Kokiri Forest first-time Z-target / basic tutorial prompts (prevents phantom camera pan
    # to the missing Kokiri NPC when NPC Souls are active; Node 7 of Kokiri_011_Child_20f6 reads
    # HavePlayedEvent.KokiriForest_Kokiri_011_StopInFrontOfShop_00).
    'KokiriForest_Kokiri_011_NaviAttentionFirstZL': True,
    'KokiriForest_Kokiri_011_StopInFrontOfShop_00': True,
    'HavePlayedEvent.KokiriForest_Kokiri_011_StopInFrontOfShop_00': True,
    'HavePlayedEvent.SubEvent_Kokiri_011_FocusOnNPC': True,
    'KokiriForest_Npc_Kokiri_011_Child_LockOnAttentionFlag': True,
    'Area_InterestDisplay_01': True,
    'KokiriForest_Tutorial_BasicGuide': True,
}

# The house already has a static open door. Its map logic creates it once
# Dm_Kokiri_0050 is played, and removes the interactive door on that flag or
# LinkHouseDoor_Open. Mark 0045 too so the later ladder encounter is eligible.
# Leave 0050_After_Near_End false: that flag requests the post-movie warp.
LINK_HOUSE_START_VALUES = {
    'HavePlayedEvent.' + LINK_HOUSE_EXIT: True,
    'HavePlayedEvent.Dm_Kokiri_0050': True,
    'KokiriForest_LinkHouseDoor_Open': True,
    'IsVisitLocation.KokiriForest': True,
}


def start_values():
    """GameData values the new-game opening writes when auto-skip is on (full mode)."""
    return dict(START_VALUES)


def flow_path(name: str) -> str:
    return FLOW_PREFIX + name + FLOW_SUFFIX


def flow_name_from_path(path: str) -> str | None:
    if path.startswith(FLOW_PREFIX) and path.endswith(FLOW_SUFFIX):
        return path[len(FLOW_PREFIX):-len(FLOW_SUFFIX)]
    return None


def timeline_cutscene_ids(event_settings_raw: bytes) -> tuple[str, ...]:
    """Sorted gameplay ``Dm_*`` ``TimelineEvent`` row IDs (excluding ending/credits/title)."""
    found = set()
    for row in Byml(event_settings_raw).root:
        row_id = row.get('__RowId', '')
        if (row_id.startswith('Dm_')
                and row.get('TimelineFileName')
                and not row_id.startswith(EXCLUDED_TIMELINE_PREFIXES)):
            found.add(row_id)
    return tuple(sorted(found))


def _component_list_name(row: dict) -> str:
    raw = row.get('EventSettingComponentList') or ''
    return raw.rsplit('/', 1)[-1].split('.', 1)[0]


def mixed_quest_entry_map(event_settings_raw: bytes) -> dict[str, tuple[tuple[str, ...], tuple[str, ...]]]:
    """Map mixed quest flow name -> ``(auto_entries, voluntary_entries)``.

    Only flows outside ``Dm_*`` and ``FULL_STORY_NON_DM_FLOWS`` that are not in
    ``EXCLUDED_QUEST_PREFIXES`` are included. Flows with ``NaviHint``'s single
    shop-talk entry (``NaviHint_Shield_Hylian_BuyShop``) are also separated here
    if present.
    """
    auto_by_flow: dict[str, set[str]] = {}
    voluntary_by_flow: dict[str, set[str]] = {}
    for row in Byml(event_settings_raw).root:
        fl = row.get('FlowchartFileName') or ''
        if not (fl.startswith(WORK_FLOW_PREFIX) and fl.endswith(WORK_FLOW_SUFFIX)):
            continue
        fname = fl[len(WORK_FLOW_PREFIX):-len(WORK_FLOW_SUFFIX)]
        if fname.startswith('Dm_') or fname in AREA_PRESENTATIONS or fname.startswith(EXCLUDED_QUEST_PREFIXES):
            continue
        if fname in FULL_STORY_NON_DM_FLOWS and fname != 'NaviHint':
            continue
        entry = row.get('EntryPointName') or fname
        comp = _component_list_name(row)
        if comp in VOLUNTARY_COMPONENT_LISTS:
            voluntary_by_flow.setdefault(fname, set()).add(entry)
        else:
            auto_by_flow.setdefault(fname, set()).add(entry)
    result: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {}
    for fname, auto_eps in sorted(auto_by_flow.items()):
        vol_eps = voluntary_by_flow.get(fname, set())
        if fname == 'NaviHint':
            # NaviHint is a full Navi hint flow except for NaviHint_Shield_Hylian_BuyShop.
            result[fname] = (tuple(sorted(auto_eps)), tuple(sorted(vol_eps)))
        elif auto_eps:
            result[fname] = (tuple(sorted(auto_eps)), tuple(sorted(vol_eps)))
    return result


def is_full_story_flow(name: str) -> bool:
    if name in AREA_PRESENTATIONS:
        return False
    if name in SYSTEM_DIALOGUE_ONLY_FLOWS:
        return True
    if name in FULL_STORY_NON_DM_FLOWS and name != 'NaviHint':
        return True
    if name.startswith('Dm_') and not name.startswith(EXCLUDED_DM_FLOW_PREFIXES):
        return True
    return False


def _allows_fast_forward(name: str, chart) -> bool:
    """Whether cosmetic waits, camera pans, and blocking poses may be fast-forwarded."""
    if name == 'OpeningEvent' or name in ('NaviChat', 'NaviHint', 'NaviTips'):
        return True
    if not (name.startswith('Dm_') and not name.startswith(EXCLUDED_DM_FLOW_PREFIXES)):
        return False
    if name in AREA_PRESENTATIONS or name in DIALOGUE_ONLY_DM_FLOWS:
        return False
    actor_names = {a.identifier.name for a in chart.actors}
    if actor_names & WORLD_REQUEST_ACTORS:
        return False
    return True


def _reachable_event_names(chart, entry_names: Iterable[str]) -> set[str]:
    """Events reachable within ``chart`` (expanding local sub-flows) from ``entry_names``."""
    from evfl.event import SubFlowEvent
    entries = {e.name: e for e in chart.entry_points}
    seen: set[str] = set()
    seen_entries: set[str] = set()
    stack = []
    for ep_name in entry_names:
        ep = entries.get(ep_name)
        if ep is not None and ep.main_event.v is not None:
            seen_entries.add(ep_name)
            stack.append(ep.main_event.v)
    while stack:
        ev = stack.pop()
        if ev is None or ev.name in seen:
            continue
        seen.add(ev.name)
        if isinstance(ev.data, SubFlowEvent) and not ev.data.res_flowchart_name:
            sub_name = ev.data.entry_point_name
            if sub_name not in seen_entries:
                seen_entries.add(sub_name)
                sub_ep = entries.get(sub_name)
                if sub_ep is not None and sub_ep.main_event.v is not None:
                    stack.append(sub_ep.main_event.v)
        stack.extend(next_events(ev))
    return seen


def _redirect_incoming(chart, target_event, replacement_event) -> int:
    from evfl.util import make_index
    links = links_to(chart, target_event)
    for owner, kind, key in links:
        if kind == 'nxt':
            owner.data.nxt = make_index(replacement_event)
        elif kind == 'case':
            owner.data.cases[key] = make_index(replacement_event)
        elif kind == 'fork':
            owner.data.forks[key] = make_index(replacement_event)
        else:
            owner.main_event = make_index(replacement_event)
    return len(links)


def _downstream_skip_switches(start_event, stop_timeline_transitions: set[str]):
    """Find ``EventQueryIsEventSkipedMostRecent`` switches belonging to a bypassed transition."""
    from evfl.event import ActionEvent, SwitchEvent
    found = []
    seen = set()
    stack = [start_event]
    while stack:
        ev = stack.pop()
        if ev is None or ev.name in seen:
            continue
        seen.add(ev.name)
        if ev.name in stop_timeline_transitions:
            continue
        if isinstance(ev.data, ActionEvent):
            act = ev.data.actor_action.v.v if ev.data.actor_action and ev.data.actor_action.v else ''
            if act in ('EventTransition', 'EventTriggerSkipEnd', 'EventTriggerSkipAcceptStart'):
                continue
        elif isinstance(ev.data, SwitchEvent):
            query = ev.data.actor_query.v.v if ev.data.actor_query and ev.data.actor_query.v else ''
            if query == 'EventQueryIsEventSkipedMostRecent':
                if 0 in ev.data.cases and ev.data.cases[0] is not None and ev.data.cases[0].v is not None:
                    found.append(ev)
                continue
        stack.extend(next_events(ev))
    return found


def _zero_like(val):
    if isinstance(val, float):
        return 0.0
    return 0


def patch_flow(
    name: str,
    raw: bytes,
    timeline_ids: set[str] | frozenset[str],
    mixed_entries: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] | None = None,
) -> tuple[bytes, dict | None]:
    """Apply Auto-Skip All Cutscenes passes to one decompressed ``.bfevfl`` resource.

    Returns ``(patched_bytes, report_dict)`` if anything changed, else ``(raw, None)``.
    """
    from evfl.actor import Actor
    from evfl.common import ActorIdentifier, StringHolder
    from evfl.container import Container
    from evfl.event import ActionEvent, Event, SwitchEvent
    from evfl.util import make_index, make_rindex

    base_name = name.removesuffix('.110')
    # The real door requests this flow on interaction. Keep its blocking animation,
    # the door-flag polling loop and the Dm_Kokiri_0050 handoff (with its own fade).
    if base_name == LINK_HOUSE_EXIT:
        return raw, None

    try:
        flow = parse_flow(raw)
    except ValueError:
        return raw, None
    chart = flow.flowchart
    if chart is None:
        return raw, None

    expected = params_by_event(flow)
    events_by_name = {e.name: e for e in chart.events}

    def ensure_actor(actor_name: str):
        actor = next(
            (a for a in chart.actors if a.identifier.name == actor_name and a.identifier.sub_name == ''),
            None,
        )
        if actor is None:
            actor = Actor()
            actor.identifier = ActorIdentifier(actor_name)
            actor.concurrent_clips = 1
            actor.params = Container()
            actor.params.data = dict(GAMEDATA_ACTOR_PARAMS)
            chart.actors.append(actor)
        return actor

    def ensure_action(actor, action_name: str):
        found = next((a for a in actor.actions if a.v == action_name), None)
        if found is None:
            found = StringHolder(action_name)
            actor.actions.append(found)
        return found

    bypassed_timelines: list[str] = []
    routed_skip_checks: list[str] = []
    added_fade_ins: list[str] = []
    neutralized_dialogues = 0
    resolved_choices: list[str] = []
    fast_forwarded = 0

    # ------------------------------------------------------------------ Pass A: TimelineEvent bypass
    tl_events = []
    for ev in chart.events:
        if ev.name.startswith('Rando') or not isinstance(ev.data, ActionEvent):
            continue
        act = ev.data.actor_action.v.v if ev.data.actor_action and ev.data.actor_action.v else ''
        if act != 'EventTransition' or ev.data.params is None:
            continue
        ev_target = ev.data.params.data.get('EventName')
        if isinstance(ev_target, str) and ev_target in timeline_ids:
            tl_events.append((ev, ev_target, ev.data.params.data.get('FadeInTypeEventEnd', 0)))

    tl_event_names = {ev.name for ev, _, _ in tl_events}
    for ev, tl_name, fade_end in tl_events:
        # First route downstream EventQueryIsEventSkipedMostRecent switches for this transition to case 0.
        nxt_ev = ev.data.nxt.v if ev.data.nxt is not None else None
        for sw in _downstream_skip_switches(nxt_ev, tl_event_names):
            if _redirect_incoming(chart, sw, sw.data.cases[0].v):
                routed_skip_checks.append(sw.name)

        gd_actor = ensure_actor('GameDataActor')
        gd_set = ensure_action(gd_actor, 'EventTriggerSetGameDataBool')
        new_params = {'GameDataName': f'HavePlayedEvent.{tl_name}', 'Index': -1, 'Value': True}
        ev.data.actor = make_rindex(gd_actor)
        ev.data.actor_action = make_rindex(gd_set)
        ev.data.params = Container()
        ev.data.params.data = dict(new_params)
        expected[ev.name] = dict(new_params)
        bypassed_timelines.append(f'{ev.name}:{tl_name}')

        # Emit 1-frame fade-in if the bypassed timeline transition was responsible for fading in at end.
        # OpeningEvent::Event3 runs before initial loading screen fade closes (Event14 -> Event4) and
        # has RandoCollected_Event3 chained directly after Event3.
        if fade_end and not (base_name == 'OpeningEvent' and ev.name == 'Event3'):
            fade_name = f'RandoAutoFadeIn_{ev.name}'
            if fade_name not in events_by_name:
                ui_actor = ensure_actor('UISystemActor')
                ui_fade = ensure_action(ui_actor, 'EventEventFadeIn')
                fade_ev = Event()
                fade_ev.name, fade_ev.data = fade_name, ActionEvent()
                fade_ev.data.actor = make_rindex(ui_actor)
                fade_ev.data.actor_action = make_rindex(ui_fade)
                fade_ev.data.params = Container()
                fade_ev.data.params.data = dict(SKIP_FADE_IN_PARAMS)
                fade_ev.data.nxt = ev.data.nxt
                ev.data.nxt = make_index(fade_ev)
                chart.events.append(fade_ev)
                events_by_name[fade_name] = fade_ev
                expected[fade_name] = dict(SKIP_FADE_IN_PARAMS)
                added_fade_ins.append(fade_name)

    # ------------------------------------------------- Pass B: Story dialogue & cosmetic fast-forward
    full_story = is_full_story_flow(base_name)
    mixed = (mixed_entries or {}).get(base_name)
    allowed_dialogue_events: set[str] | None = None
    if full_story:
        allowed_dialogue_events = {e.name for e in chart.events}
    elif mixed is not None:
        auto_eps, vol_eps = mixed
        auto_reach = _reachable_event_names(chart, auto_eps)
        vol_reach = _reachable_event_names(chart, vol_eps)
        only_auto = auto_reach - vol_reach
        if only_auto:
            allowed_dialogue_events = only_auto

    choice_map = CHOICE_OVERRIDES.get(base_name, {})
    if choice_map:
        for sw_name, case_idx in sorted(choice_map.items()):
            sw = events_by_name.get(sw_name)
            if sw is None or not isinstance(sw.data, SwitchEvent):
                raise ValueError(f'Missing expected TalkChoice switch {name}::{sw_name}')
            if case_idx not in sw.data.cases or sw.data.cases[case_idx].v is None:
                raise ValueError(f'Missing expected case {case_idx} on {name}::{sw_name}')
            if _redirect_incoming(chart, sw, sw.data.cases[case_idx].v):
                resolved_choices.append(f'{sw_name}->{case_idx}')

    if allowed_dialogue_events:
        # Check whether any interactive choice talk remains in the targeted region so we
        # preserve EventCloseMessageDialog when an actual choice dialog can open.
        keeps_interactive_choice = False
        if not choice_map:
            for ev in chart.events:
                if ev.name not in allowed_dialogue_events or not isinstance(ev.data, ActionEvent):
                    continue
                act = ev.data.actor_action.v.v if ev.data.actor_action and ev.data.actor_action.v else ''
                pr = ev.data.params.data if ev.data.params is not None else {}
                if act in DIALOGUE_ACTIONS and pr.get('ChoiceNumber', 0):
                    keeps_interactive_choice = True
                    break

        for ev in chart.events:
            if (ev.name.startswith('Rando')
                    or ev.name not in allowed_dialogue_events
                    or not isinstance(ev.data, ActionEvent)):
                continue
            act = ev.data.actor_action.v.v if ev.data.actor_action and ev.data.actor_action.v else ''
            if act not in DIALOGUE_ACTIONS:
                continue
            pr = ev.data.params.data if ev.data.params is not None else {}
            if pr.get('ChoiceNumber', 0) and not choice_map:
                continue
            if act == 'EventCloseMessageDialog' and keeps_interactive_choice:
                continue
            sys_actor = ensure_actor('EventSystemActor')
            wait_act = ensure_action(sys_actor, 'EventWait')
            wait_params = {'Frames': 1, 'IsWaitEnd': False}
            ev.data.actor = make_rindex(sys_actor)
            ev.data.actor_action = make_rindex(wait_act)
            ev.data.params = Container()
            ev.data.params.data = dict(wait_params)
            expected[ev.name] = dict(wait_params)
            neutralized_dialogues += 1

    if _allows_fast_forward(base_name, chart):
        fast_region = allowed_dialogue_events if (base_name == 'NaviHint' and allowed_dialogue_events is not None) else None
        for ev in chart.events:
            if ev.name.startswith('Rando') or not isinstance(ev.data, ActionEvent):
                continue
            if fast_region is not None and ev.name not in fast_region:
                continue
            if ev.data.params is None:
                continue
            actor_name = ev.data.actor.v.identifier.name if ev.data.actor and ev.data.actor.v else ''
            act = ev.data.actor_action.v.v if ev.data.actor_action and ev.data.actor_action.v else ''
            pdata = ev.data.params.data
            changed_ev = False

            if act == 'EventWait' and actor_name in ('EventSystemActor', 'GameSystemActor'):
                if 'Frames' in pdata and isinstance(pdata['Frames'], int) and pdata['Frames'] > 1:
                    pdata['Frames'] = 1
                    changed_ev = True
                if pdata.get('IsWaitEnd') is True:
                    pdata['IsWaitEnd'] = False
                    changed_ev = True
            elif act == 'EventMoveCameraAnimationInstructionsForFlowchart':
                if pdata.get('IsWaitEnd') is True:
                    pdata['IsWaitEnd'] = False
                    changed_ev = True
            elif act == 'EventMoveToTargetPosCamera':
                for k in ('MoveTime', 'MoveTimeLater', 'DelayLater'):
                    if k in pdata and pdata[k] != 0:
                        pdata[k] = _zero_like(pdata[k])
                        changed_ev = True
                if pdata.get('IsWaitEnd') is True:
                    pdata['IsWaitEnd'] = False
                    changed_ev = True
            elif act in COSMETIC_FAST_ACTIONS:
                if (base_name == 'Dm_Zora_0010' and ev.name == 'Event67'
                        and actor_name == 'Npc_Zora_KingZora_child'
                        and act == 'EventPlayAS' and pdata.get('ASName') == 'C10'):
                    # King Zora's root-motion C10 scoot physically slides him off the
                    # Zora's Fountain passage from AnchorAction1 to AnchorAction2.
                    # Clearing IsWaitEnd would leave him sitting in the middle until a
                    # room reload (e.g. diving minigame); warp him directly to AnchorAction2.
                    warp_act = ensure_action(ev.data.actor.v, 'EventAIScheduleWarpToAnchor')
                    warp_params = {
                        'AnchorType': 2,
                        'ArrivalState': 1,
                        'ClothWarpMode': -1,
                        'ForceGetUpDuringSleep': True,
                        'InstanceName': '',
                        'IsWaitEnd': True,
                    }
                    ev.data.actor_action = make_rindex(warp_act)
                    ev.data.params = Container()
                    ev.data.params.data = dict(warp_params)
                    pdata = ev.data.params.data
                    changed_ev = True
                else:
                    if pdata.get('ASCommand') == 'DemoGet':
                        continue
                    if 'DispTime' in pdata and pdata['DispTime'] != 0:
                        pdata['DispTime'] = _zero_like(pdata['DispTime'])
                        changed_ev = True
                    if pdata.get('IsWaitEnd') is True:
                        pdata['IsWaitEnd'] = False
                        changed_ev = True

            if changed_ev:
                expected[ev.name] = dict(pdata)
                fast_forwarded += 1

    if not (bypassed_timelines or routed_skip_checks or added_fade_ins
            or neutralized_dialogues or resolved_choices or fast_forwarded):
        return raw, None

    stream = io.BytesIO()
    flow.write(stream)
    result = stream.getvalue()
    if params_by_event(parse_flow(result)) != expected:
        raise ValueError(f'Auto-skip cutscene patch altered unexpected parameters in {name}.')

    report: dict = {}
    if bypassed_timelines:
        report['timelines'] = bypassed_timelines
    if routed_skip_checks:
        report['skip_checks'] = routed_skip_checks
    if added_fade_ins:
        report['fade_ins'] = added_fade_ins
    if neutralized_dialogues:
        report['dialogues'] = neutralized_dialogues
    if resolved_choices:
        report['choices'] = resolved_choices
    if fast_forwarded:
        report['fast'] = fast_forwarded
    return result, report


def auto_skip_files(
    current_flow,
    flow_paths: Iterable[str],
    event_settings_raw: bytes,
) -> tuple[dict[str, bytes], dict[str, dict]]:
    """Patch all eligible ``EventFlow`` resources for ``auto_skip_cutscenes``.

    ``current_flow(path)`` returns the current decompressed flow bytes (after
    earlier story/item/song patches). Returns ``({path: bytes}, {flow_name: report})``.
    """
    tl_ids = frozenset(timeline_cutscene_ids(event_settings_raw))
    mixed = mixed_quest_entry_map(event_settings_raw)
    patched_files: dict[str, bytes] = {}
    reports: dict[str, dict] = {}
    for path in sorted(flow_paths):
        fname = flow_name_from_path(path)
        if not fname:
            continue
        patched, rep = patch_flow(fname, current_flow(path), tl_ids, mixed)
        if rep is not None:
            patched_files[path] = patched
            reports[fname] = rep
    return patched_files, reports
