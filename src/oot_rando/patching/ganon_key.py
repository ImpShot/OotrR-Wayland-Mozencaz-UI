"""Ganon's Boss Key given on a counted goal (``shuffle_ganon_bosskey``: stones, medallions,
dungeon rewards, Gold Skulltula Tokens or hearts).

As OoTR's "Gift from Sages", the key is handed over by itself once the goal is reached:

* GameData BoolExp :data:`READY`: "at least N" of the goal (``goal_conditions.at_least``);
* the global sequence ``Sequence/MainUpdate`` watches it every frame: while it is true and the
  saved Bool :data:`GIVEN` is not, it requests the event :data:`EVENT` (the request pattern of the
  progressive tokens' safety net). The BoolExp is read by the native sequence query
  ``SeqQueryGetNonStructGameDataBoolExp`` (used by ``Sequence/_LocalModule_120e5b3ceb1b``, a
  module of MainUpdate itself, ainb_survey 05/12), copied from that module;
* :data:`EVENT`: an entry of ``Dm_SY_GetInEvent`` written as the Archipelago reception does
  (``ap_mailbox.add_entries``): the item get of the seed's own boss key actor
  (``Item_BossKey_Ganon``, ``key_adapter``; its get ends in ActionGuide, which sets
  ``DungeonInfo.InsideGanonCastle.IsGetBossKey``), then :data:`GIVEN` = true.

The key chest of Ganon's Tower holds another item (``full_randomizer``). Not validated in game.
"""
import copy

from oot_rando.catalog.hashing import murmur3
from oot_rando.catalog.keys import boss_actor
from oot_rando.formats import byml_codec

KEY_ITEM = 'Boss Key (Ganons Castle)'
KEY_ACTOR = boss_actor('InsideGanonCastle')
READY = 'RandoGanonBossKey_Ready'
HELPER_PREFIX = 'RandoGanonKey_AtLeast_'
GIVEN = 'RandoGanonBossKey.Given'
EVENT = 'RandoGanonKey_Give'
MAIN_UPDATE = 'Sequence/MainUpdate.module.ainb'
QUERY_MODULE = 'Sequence/_LocalModule_120e5b3ceb1b.module.ainb'
QUERY_NODE = 'SeqQueryGetNonStructGameDataBoolExp'
WATCH_NODES = [QUERY_NODE, 'Element_BoolSelector', 'SeqQueryGetNonStructGameDataBool', 'Element_BoolSelector',
               'SeqOneShotRequestEvent', 'SeqExecuteGenericDummyAction', 'SeqExecuteGenericDummyAction']


def record():
    """The hand-over, as an ``ap_mailbox`` reception record (entry, event rows)."""
    return {'key': 'ganon_key', 'event': EVENT, 'actor': KEY_ACTOR, 'style': 'get', 'got': GIVEN,
            'item': KEY_ITEM}


def programs(mode, count):
    """{BoolExp name: program}: :data:`READY` and its helpers."""
    from oot_rando.patching.goal_conditions import at_least
    ready, helpers = at_least(HELPER_PREFIX, mode, count)
    return {READY: ready, **helpers}


def add_expressions(gamedata_raw, mode, count):
    """GameData with :data:`READY` (and helpers) and the saved :data:`GIVEN`. Returns bytes."""
    from oot_rando.patching.goal_conditions import check_names
    from oot_rando.game.tracking_metadata import add_saved_flags
    document = byml_codec.load(gamedata_raw)
    data = document['root']['Data']
    check_names(data, mode)
    known = {int(e['Hash']) for entries in data.values() for e in entries if 'Hash' in e}
    found = programs(mode, count)
    if any(murmur3(name) in known for name in found):
        raise ValueError("Ganon's Boss Key condition already present.")
    for name, program in found.items():
        data['BoolExp'].append({'Hash': byml_codec.U32(murmur3(name)), 'ResetTypeValue': 0, 'SaveFileIndex': -1,
                                'Values': [[byml_codec.U64(v) for v in step] for step in program]})
    return add_saved_flags(byml_codec.dump(document), {GIVEN: False})


def expressions_applied(gamedata_raw, mode, count):
    data = byml_codec.load(gamedata_raw)['root']['Data']
    entries = {int(e['Hash']): e for e in data['BoolExp']}
    saved = {int(e['Hash']) for e in data['Bool'] if e.get('SaveFileIndex') == 0}
    return murmur3(GIVEN) in saved and all(
        murmur3(name) in entries and [[int(v) for v in s] for s in entries[murmur3(name)]['Values']] == program
        for name, program in programs(mode, count).items())


def _query_template(module_raw):
    """The native BoolExp query node of :data:`QUERY_MODULE`, with fixed inputs only."""
    import ainb
    nodes = ainb.AINB.from_binary(module_raw).as_dict()['Nodes']
    found = [n for n in nodes if n['Name'] == QUERY_NODE]
    if not found:
        raise ValueError('BoolExp query node not found in ' + QUERY_MODULE)
    node = copy.deepcopy(found[0])
    inputs = node.get('Parameters', {}).get('Inputs', {})
    texts = inputs.get('String', [])
    if len(texts) != 1 or not isinstance(texts[0].get('Default Value'), str):
        raise ValueError('Unexpected BoolExp query inputs.')
    for values in inputs.values():
        for value in values:
            if value.get('Node Index', -1) != -1:
                raise ValueError('The BoolExp query template reads another node.')
    return node


def patch_main_update(raw, module_raw):
    """MainUpdate with the watcher of :data:`READY` (7 nodes under the root). Returns bytes."""
    return add_watcher(raw, module_raw, READY, GIVEN, EVENT, '0a9a9c00-0000-4000-8000-', "Ganon's Boss Key")


def add_watcher(raw, module_raw, ready_name, given_name, event_name, guid_prefix, label):
    """MainUpdate with a watcher (7 nodes under the root): while the BoolExp ``ready_name`` is
    true and the Bool ``given_name`` is not, request the event ``event_name``. Returns bytes."""
    import ainb
    from oot_rando.patching.ap_mailbox import ainb_input, ainb_to_binary
    document = ainb.AINB.from_binary(raw).as_dict()
    nodes = document['Nodes']
    root = nodes[0]
    if root['Node Type'] != 'Element_Simultaneous' or 'Is Root Node' not in root['Flags']:
        raise ValueError('Unexpected MainUpdate root.')
    dummy = next(n for n in nodes if n['Name'] == 'SeqExecuteGenericDummyAction')
    selector_model = next(n for n in nodes if n['Node Type'] == 'Element_BoolSelector')
    once = {'Bool': [{'Name': 'ExecuteEveryFrame', 'Default Value': False, 'Flags': []}]}

    def guid(index):
        return f'{guid_prefix}{index:012x}'

    def user(index, name, inputs, outputs=None, flags=(), properties=None):
        return {'Node Type': 'UserDefined', 'Node Index': index, 'Name': name, 'GUID': guid(index),
                'Flags': list(flags), 'Queries': [], 'Attachments': [], 'Properties': properties or {},
                'Parameters': {'Inputs': inputs, 'Outputs': outputs or {}}, 'XLink Actions': [], 'Plugs': {}}

    def selector(index, query_index, true_index, false_index):
        node = copy.deepcopy(selector_model)
        node.update({'Node Index': index, 'GUID': guid(index), 'Queries': [query_index],
                     'Flags': [f for f in node['Flags'] if f != 'Is Root Node']})
        node['Parameters'] = {'Inputs': {'Bool': [{'Name': 'Input', 'Default Value': False, 'Node Index': query_index,
                                                    'Output Index': 0, 'Flags': []}]}, 'Outputs': {}}
        node['Plugs'] = {'Generic': [{'Node Index': query_index, 'Name': 'Input', 'Unknown 1': 0, 'Unknown 2': 0}],
                         'Child': [{'Node Index': true_index, 'Name': 'True'}, {'Node Index': false_index, 'Name': 'False'}]}
        return node

    ready_q, ready_s, given_q, given_s, request_i, idle_a, idle_b = range(len(nodes), len(nodes) + 7)
    ready = _query_template(module_raw)
    ready.update({'Node Index': ready_q, 'GUID': guid(ready_q), 'Queries': [], 'Plugs': {}, 'Attachments': []})
    ready['Parameters']['Inputs']['String'][0]['Default Value'] = ready_name
    for prop in ready.get('Properties', {}).get('Bool', []):
        if prop['Name'] == 'OutputOnlyOnEnter':
            prop['Default Value'] = False     # read every frame, as the token watchers
    given = user(given_q, 'SeqQueryGetNonStructGameDataBool', {
        'Int': [ainb_input('GameDataIndex', -1, True)], 'Bool': [ainb_input('IsDirect', True)],
        'String': [ainb_input('GameDataFullName', given_name)]},
        {'Bool': [{'Name': 'Value', 'Is Output': True}]}, ['Is Query'],
        {'Bool': [{'Name': 'OutputOnlyOnEnter', 'Default Value': False, 'Flags': []}]})
    request = user(request_i, 'SeqOneShotRequestEvent', {
        'Bool': [ainb_input('IsBancParamValue', False, True)], 'String': [ainb_input('EventName', event_name)]},
        properties=once)
    idle = []
    for index in (idle_a, idle_b):
        node = copy.deepcopy(dummy)
        node.update({'Node Index': index, 'GUID': guid(index)})
        idle.append(node)
    # Ready and not given yet: request the event; any other state does nothing.
    nodes.extend([ready, selector(ready_s, ready_q, given_s, idle_a), given,
                  selector(given_s, given_q, idle_b, request_i), request, idle[0], idle[1]])
    root['Plugs']['Child'].append({'Node Index': ready_s, 'Name': ''})
    result = ainb_to_binary(document)
    check = ainb.AINB.from_binary(result).as_dict()['Nodes']
    if [n['Name'] or n['Node Type'] for n in check[ready_q:ready_q + 7]] != WATCH_NODES:
        raise ValueError(label + ' watcher not written as expected.')
    names = [check[ready_q + k]['Parameters']['Inputs']['String'][0]['Default Value'] for k in (0, 2, 4)]
    if names != [ready_name, given_name, event_name] or check[0]['Plugs']['Child'][-1]['Node Index'] != ready_s:
        raise ValueError(label + ' watcher misread.')
    return result


def sign_line(mode, count):
    from oot_rando.patching.goal_conditions import goal_text
    return f"Ganon's Boss Key: {goal_text(mode, count)}"
