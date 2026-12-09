"""Free scarecrow: taking the ocarina out in a scarecrow area calls Pierre, no song needed.

Vanilla (``Dm_SY_Ocarina``): the player's own ocarina (entry ``EntryPoint0`` ->
``PlayOcarinaFree``) waits for a melody; Scarecrow's Song (melody type 12) played where
``EventQueryCheckContactAreaCanCallPierre`` names a spot goes, through
``AppearPierreEventTransition`` (event ``Event109``), to that spot's ``AppearPierre_*``
event, which resets every ``Appear_SCARECROW_*`` flag and sets the spot's own.

Patched: ``EntryPoint0`` first asks for the area. In one where Pierre does not stand yet
(its ``Appear_SCARECROW_*`` flag false), the spot's own transition is started at once,
without any melody; elsewhere, or once Pierre is there, the ocarina plays as before (so
the other songs can still be played next to a scarecrow). Melody recognition is untouched:
the learned song still works. NPC requests to play (other entries) are left alone.

Lake Hylia 01 (by the laboratory) is the one spot whose event is not named after it: its
area and event setting row are ``AppearPierre_ByScarecrowSong`` (entry
``AppearPierre_LakeHylia_01``). Not validated in game.
"""
from oot_rando.formats.evfl_tools import event_params_of

FLOW = 'Dm_SY_Ocarina'
FLOW_PATH = 'Event/EventFlow/Dm_SY_Ocarina.bfevfl.zs'
ENTRY = 'EntryPoint0'
PLAY_FREE = 'PlayOcarinaFree'
AREA_SWITCH = 'Event109'
AREA_QUERY = 'EventQueryCheckContactAreaCanCallPierre'
PREFIX = 'RandoFreePierre'
# Spot event -> flag its AppearPierre_ByScarecrowSong entry sets once Pierre stands there.
SPOTS = {
    'AppearPierre_ByScarecrowSong': 'Appear_SCARECROW_LAKE_HYLIA_01',
    'AppearPierre_GerudoTrainingGround_01': 'Appear_SCARECROW_GERUDO_TRAINING_GROUND_01',
    'AppearPierre_GerudoFortress_01': 'Appear_SCARECROW_GERUDO_FORTRESS_01',
    'AppearPierre_ZoraFountain_01': 'Appear_SCARECROW_ZORA_FOUNTAIN_01',
    'AppearPierre_DeathMountainCrater_01': 'Appear_SCARECROW_DEATH_MOUNTAIN_CRATER_01',
    'AppearPierre_DeathMountainCrater_02': 'Appear_SCARECROW_DEATH_MOUNTAIN_CRATER_02',
    'AppearPierre_DodongoCavern_01': 'Appear_SCARECROW_DODONGO_CAVERN_01',
    'AppearPierre_LakeHylia_02': 'Appear_SCARECROW_LAKE_HYLIA_02',
    'AppearPierre_LakeHylia_03': 'Appear_SCARECROW_LAKE_HYLIA_03',
    'AppearPierre_ForestTemple_01': 'Appear_SCARECROW_FOREST_TEMPLE_01',
    'AppearPierre_SacredForestMeadow_01': 'Appear_SCARECROW_SACRED_FOREST_MEADOW_01',
    'AppearPierre_WaterTemple_01': 'Appear_SCARECROW_WATER_TEMPLE_01',
    'AppearPierre_FireTemple_01': 'Appear_SCARECROW_FIRE_TEMPLE_01',
    'AppearPierre_ShadowTemple_01': 'Appear_SCARECROW_SHADOW_TEMPLE_01',
    'AppearPierre_ShadowTemple_02': 'Appear_SCARECROW_SHADOW_TEMPLE_02',
    'AppearPierre_SpiritTemple_01': 'Appear_SCARECROW_SPIRIT_TEMPLE_01',
}


def _native(chart):
    """(entry, its first event, {case: transition event}) of the vanilla flow; raises otherwise."""
    entry = next((e for e in chart.entry_points if e.name == ENTRY), None)
    if entry is None:
        raise ValueError(f'{FLOW} entry missing: {ENTRY}')
    first = entry.main_event.v
    if any(e.name.startswith(PREFIX) for e in chart.events):
        raise ValueError('Free scarecrow already applied.')
    if (type(first.data).__name__ != 'SubFlowEvent' or first.data.res_flowchart_name
            or first.data.entry_point_name != PLAY_FREE):
        raise ValueError(f'Unexpected {FLOW} {ENTRY} (already patched?).')
    area = next((e for e in chart.events if e.name == AREA_SWITCH), None)
    if (area is None or type(area.data).__name__ != 'SwitchEvent'
            or str(area.data.actor.v.identifier) != 'GameSystemActor'
            or area.data.actor_query.v.v != AREA_QUERY):
        raise ValueError('Unexpected scarecrow area switch.')
    transitions = {}
    for case, target in sorted(area.data.cases.items()):
        event = target.v
        name = event_params_of(event).get('EventName')
        if (type(event.data).__name__ != 'ActionEvent' or event.data.actor_action.v.v != 'EventTransition'
                or name not in SPOTS):
            raise ValueError(f'Unexpected scarecrow spot {case}: {name}')
        transitions[case] = event
    found = {event_params_of(e)['EventName'] for e in transitions.values()}
    if found != set(SPOTS):
        raise ValueError('Scarecrow spots differ from the game: ' + ', '.join(sorted(found ^ set(SPOTS))))
    return entry, first, transitions


def patch_flow(raw):
    """(``Dm_SY_Ocarina`` where the player's ocarina calls Pierre in his areas, report)."""
    from evfl.event import SwitchEvent
    from evfl.util import make_index, make_rindex
    from oot_rando.patching.progressive import FlowEditor
    editor = FlowEditor(raw, FLOW)
    entry, first, transitions = _native(editor.chart)
    cases = {0: make_index(first)}
    spots = {}
    for case, transition in transitions.items():
        name = event_params_of(transition)['EventName']
        # Pierre already there: the ocarina as usual; otherwise his spot's event.
        guard = editor.switch(f'{PREFIX}_Spot{case}', 'GameDataActor', 'EventQueryIsGameDataBool',
                              {'GameDataName': SPOTS[name], 'Index': -1}, first, transition)
        cases[case] = make_index(guard)
        spots[case] = name
    owner = editor.actor('GameSystemActor')
    switch = SwitchEvent()
    switch.actor = make_rindex(owner)
    switch.actor_query = make_rindex(editor._holder(owner.queries, AREA_QUERY))
    switch.cases = cases
    area = editor._event(PREFIX, switch, None)
    entry.main_event = make_index(area)
    result, checked = editor.write('Free scarecrow')
    produced = next(e for e in checked.flowchart.entry_points if e.name == ENTRY).main_event.v
    if produced.name != PREFIX:
        raise ValueError('Free scarecrow entry wrongly rewritten.')
    return result, {'flow': FLOW_PATH, 'entry': ENTRY, 'spots': spots}
