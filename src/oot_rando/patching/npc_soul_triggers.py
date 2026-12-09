"""Gate automatic NPC scenes at their native trigger, before they can be used up.

The world can request these scenes independently of a visible NPC. Checking
inside the reward cutscene is too late: the caller may mark it played,
advance a quest, or warp Link even when the reward was not granted.
"""

from oot_rando.catalog.souls import FLAG_PREFIX, soul_actor, soul_item
from oot_rando.patching.npc_soul_adapter import NPC_LOCATION_GATES

# (AP location or None, vanilla AND index, vanilla BoolMulti sources).
# These output to the trigger area or the request, never just to the NPC.
GATES = {
    'SacredForestMeadow_Child_Prefab_bbc3': ('Song from Saria', 5, ((3, 0), (4, 1))),
    'SacredForestMeadow_Adult_Prefab_03df': ('Sheik in Forest', 5, ((2, 0), (4, 1))),
    'DeathMountainCrater_Adult_Prefab_e63c': ('Sheik in Crater', 4, ((7, 0), (6, 1))),
    'DesertColossus_Common_665d': ('Sheik at Colossus', 3, ((2, 0), (6, 0))),
    'Market_Adult_Prefab_edc2': ('Sheik at Temple', 4, ((2, 0), (3, 0))),
    'HyruleCastle_Prefab_941f': ('HC Zeldas Letter', 3, ((4, 0), (2, 2))),
    # The second, optional audience with Impa uses its own proximity areas.
    'HyruleCastle_Prefab_b02d': ('Song from Impa', 3, ((2, 2), (4, 2), (11, 1))),
    # The first Saria actor is required by the house exit; her separate ladder
    # encounter must still be silent until the player has the soul.
    'KokiriForest_Child_Level_Npc_Kokiri_Saria_Child_a766': (None, 18, ((11, 5), (24, 1), (32, 1))),
    # Ocarina gift at the bridge. Request node 2 reads the observer directly.
    'KokiriForest_Child_Level_All_02_ddcd': ('LW Gift from Saria', 2, ((1, 0),)),
}


def flag_for(mode, items, family, folder):
    if mode == 'regional':
        key = 'NPC:Region:' + folder
    elif mode in ('named', 'all'):
        key = 'NPC:' + family
    else:
        return None
    item = soul_item(key)
    return FLAG_PREFIX + soul_actor(item) if item in items else None


def nocturne_flag(options, items):
    """Kakariko's optional burning scene can be requested directly on arrival."""
    family, _, folder = NPC_LOCATION_GATES['Sheik in Kakariko']
    return flag_for(options.get('shuffle_npc_souls', 'off'), items, family, folder)


def trigger_plan(options, items):
    """Module path -> required soul flag, using the same families as the solver."""
    mode = options.get('shuffle_npc_souls', 'off')
    result = {}
    for stem, (location, _, _) in GATES.items():
        if location == 'HC Zeldas Letter' and options.get('skip_child_zelda'):
            continue
        family, _, folder = NPC_LOCATION_GATES[location] if location else ('Saria', None, 'KokiriForest')
        flag = flag_for(mode, items, family, folder)
        if flag:
            result[f'Logic/{stem}.logic.module.ainb'] = flag
    return result


def patch_trigger(raw, module, flag):
    """Require the flag in addition to the original live sensor/quest conditions."""
    import copy

    import ainb

    from oot_rando.patching.ap_mailbox import ainb_input, ainb_to_binary
    from oot_rando.patching.repeatable_adapter import stable_guid

    stem = module.split('/')[-1].removesuffix('.logic.module.ainb')
    _, index, original = GATES[stem]
    document = ainb.AINB.from_binary(raw).as_dict()
    nodes = document['Nodes']
    if document['Category'] != 'Logic' or [node['Node Index'] for node in nodes] != list(range(len(nodes))):
        raise ValueError(f'Unexpected NPC trigger module: {module}')
    flag_index = len(nodes)

    def source(i, output):
        return {'Node Index': i, 'Output Index': output, 'Flags': []}

    def query(i, name, inputs, outputs, sources=(), plugs=None):
        return {'Node Type': 'UserDefined', 'Node Index': i, 'Name': name,
                'GUID': stable_guid(f'npc-soul/{stem}/{name}'), 'Flags': ['Is Query'],
                'Queries': list(sources), 'Attachments': [], 'Properties': {},
                'Parameters': {'Inputs': inputs, 'Outputs': outputs},
                'XLink Actions': [], 'Plugs': plugs or {}}

    nodes.append(query(flag_index, 'HoldGameDataGetBoolSimple', {
        'Int': [ainb_input('GameDataArrayIndex', -1, output=True)],
        'String': [ainb_input('GameDataNameBool', flag)],
    }, {'Bool': [{'Name': 'Bool', 'Is Output': True}]}))
    gate = nodes[index]
    inputs = gate['Parameters']['Inputs']['Bool']
    if len(original) == 1:   # Ocarina gift: insert an AND before the native request.
        old, output = original[0]
        trigger = next(entry for entry in inputs if entry['Name'] == 'EventRequestTrigger')
        plugs = gate['Plugs']['Generic']
        if (gate['Name'] != 'ActorLogicEventRequestActor' or gate['Queries'] != [old]
                or (trigger['Node Index'], trigger['Output Index']) != (old, output)
                or plugs != [{'Node Index': old, 'Name': 'EventRequestTrigger'}]):
            raise ValueError(f'Unexpected direct NPC trigger: {module}')
        and_index = len(nodes)
        nodes.append(query(and_index, 'OperateAND', {'Bool': [
            {'Name': 'BoolMulti', 'Default Value': False, 'Sources': [source(old, output), source(flag_index, 0)]},
            ainb_input('UpdateOnce', False, output=True),
        ]}, {'Bool': [{'Name': 'False', 'Is Output': False}, {'Name': 'True', 'Is Output': True}]},
            (old, flag_index), {'Generic': [{'Node Index': old, 'Name': 'BoolMulti'}]}))
        trigger.update({'Node Index': and_index, 'Output Index': 1})
        gate['Queries'] = [and_index]
        plugs[0]['Node Index'] = and_index
    else:
        multi = inputs[0]
        if (gate['Name'] != 'OperateAND' or multi['Name'] != 'BoolMulti'
                or tuple((s['Node Index'], s['Output Index']) for s in multi.get('Sources', ())) != original
                or gate['Queries'] != [i for i, _ in original]):
            raise ValueError(f'Unexpected NPC trigger gate: {module}')
        # The Generic plug names the multi-input port, not each of its sources.
        multi['Sources'].append(source(flag_index, 0))
        gate['Queries'].append(flag_index)
    result = ainb_to_binary(copy.deepcopy(document))
    if ainb.AINB.from_binary(result).as_dict() != document:
        raise ValueError(f'NPC trigger changed outside its soul gate: {module}')
    return result
