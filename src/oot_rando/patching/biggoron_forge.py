"""Biggoron's sword without the three-day wait (always on, as in the original randomizer).

After the Claim Check, Biggoron forges his sword for three days: every talk in
``Npc_Goron_Biggoron_Adult`` asks ``EventQueryCheckElapsedTime`` whether 72 hours have passed
since ``GetSwordBigGoron_ElapsedTime`` (set by the Claim Check scene, ``Dm_DeathMtTrail_0050``),
case 0 when they have (Biggoron survey 10/12). Four switches ask it:

* ``Event71``: the Claim Check shown, then the sword (``Event123``, the "DMT Biggoron" check);
* ``Event115`` / ``Event116``: the Broken Giant's Knife / Giant's Knife shown, the same hand-over;
* ``Event82``: a plain talk, his "come back in N days" lines while waiting.

Each switch now takes its "time has passed" branch either way, so the sword (or the random item
in its place) comes as soon as the Claim Check is shown. The 60/36/12-hour switches behind the
waiting branch are left, unreachable. Not validated in game.
"""
FLOW = 'Event/EventFlow/Npc_Goron_Biggoron_Adult.bfevfl.zs'
ELAPSED = 'GetSwordBigGoron_ElapsedTime'
QUERY = 'EventQueryCheckElapsedTime'
WAIT = {'ElapsedMinute': 0, 'ElapsedHour': 72, 'GameDataName': ELAPSED}
# Switch: (target once the days have passed, target while waiting).
GATES = {'Event71': ('Event85', 'Event136'), 'Event115': ('Event60', 'Event136'),
         'Event116': ('Event65', 'Event136'), 'Event82': ('Event110', 'Event120')}


def gates(raw):
    """``{switch: (ready, waiting)}`` of the flow's three-day switches, as they stand."""
    from oot_rando.formats.evfl_tools import case_target, event_params_of, parse_flow
    found = {}
    for event in parse_flow(raw).flowchart.events:
        data = event.data
        query = getattr(getattr(getattr(data, 'actor_query', None), 'v', None), 'v', None)
        if query == QUERY and event_params_of(event) == WAIT:
            found[event.name] = tuple(getattr(case_target(event, k), 'name', None) for k in (0, 1))
    return found


def skip_forge_wait(raw):
    """The Biggoron flow with the sword ready at once. Returns (bytes, report). Raises ValueError."""
    from evfl.util import make_index
    from oot_rando.formats.evfl_tools import case_target
    from oot_rando.patching.story_fixes import _Chart
    if gates(raw) != GATES:
        raise ValueError("Unexpected Biggoron forge wait (already patched?).")
    flow = _Chart(raw)
    for name, (ready, _) in GATES.items():
        switch = flow.event(name, 'SwitchEvent')
        switch.data.cases[1] = make_index(case_target(switch, 0))
    raw, _ = flow.write()
    if gates(raw) != {name: (ready, ready) for name, (ready, _) in GATES.items()}:
        raise ValueError('Biggoron forge wait not written as expected.')
    return raw, {'flow': FLOW, 'switches': sorted(GATES), 'hours': 0}


def flow_fixes():
    return ((FLOW, 'biggoron_no_wait', skip_forge_wait),)
