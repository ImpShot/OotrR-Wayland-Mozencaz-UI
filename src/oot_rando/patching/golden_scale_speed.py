"""Golden Scale swim speed & Adult Bunny Hood land speed AINB patches."""
from __future__ import annotations

import ainb

from oot_rando.formats import byml_codec
from oot_rando.formats.inspect_resources import sarc
from oot_rando.patching.ap_mailbox import ainb_to_binary

PLAYER_PACKS = (
    'Pack/Actor/Player_Base.pack.zs',
    'Pack/Actor/Player_Adult.pack.zs',
    'Pack/Actor/Player_Child.pack.zs',
)
ADULT_PACK = 'Pack/Actor/Player_Adult.pack.zs'
SWIM_AINB = 'AI/Player.action.swim.module.ainb'
WALK_AINB = 'AI/Player.action.walk.module.ainb'
GOLD_SCALE_PACK = 'Pack/Actor/Item_Scale_Gold.pack.zs'
GOLD_SCALE_PARAM = 'GameParameter/ExpansionAbilityActor/Item_Scale_Gold.game__actor__ExpansionAbilityActor.bgyml'
GOLD_SCALE_DIVE_DEPTH = 9.0

GOLD_SCALE_FLAG = 'IsGet.Item_Scale_Gold'
BUNNY_HOOD_FLAG = 'RandoCraft.adult_bunny_hood'

SWIM_ACTIVE_NODES = (4, 14, 22)      # Move, Dive, Dash
SWIM_RESET_NODES = (1, 8, 18, 25)    # Wait, Clamber, Sink, StandUp
SWIM_BOOST_RATES = (1.5, 1.5, 1.35)
SWIM_NORMAL_RATES = (1.0, 1.0, 1.0)
WALK_BOOST_RATES = (1.18, 1.15, 1.0)
WALK_NORMAL_RATES = (1.0, 1.0, 1.0)


def _guid(prefix: int, index: int) -> str:
    return f'{prefix:08x}-0000-4000-8000-{index:012x}'


def _query_bool_node(index: int, guid_prefix: int, flag_name: str) -> dict:
    return {
        'Node Type': 'UserDefined',
        'Node Index': index,
        'Name': 'QueryGetNonStructGameDataBool',
        'GUID': _guid(guid_prefix, index),
        'Flags': ['Is Query'],
        'Queries': [],
        'Attachments': [],
        'Properties': {
            'Bool': [
                {'Name': 'DispError', 'Default Value': False, 'Flags': []},
                {'Name': 'OutputOnlyOnEnter', 'Default Value': False, 'Flags': []},
            ],
        },
        'Parameters': {
            'Inputs': {
                'Int': [{
                    'Name': 'GameDataIndex',
                    'Default Value': -1,
                    'Node Index': -1,
                    'Output Index': 0,
                    'Flags': ['Uses Default', 'Is Output'],
                }],
                'Bool': [{
                    'Name': 'IsDirect',
                    'Default Value': False,
                    'Node Index': -1,
                    'Output Index': 0,
                    'Flags': ['Uses Default', 'Is Output'],
                }],
                'String': [{
                    'Name': 'GameDataFullName',
                    'Default Value': flag_name,
                    'Node Index': -1,
                    'Output Index': 0,
                    'Flags': ['Uses Default'],
                }],
            },
            'Outputs': {'Bool': [{'Name': 'Value', 'Is Output': True}]},
        },
        'XLink Actions': [],
        'Plugs': {},
    }


def _bool_selector_node(index: int, guid_prefix: int, query_index: int, true_index: int, false_index: int) -> dict:
    return {
        'Node Type': 'Element_BoolSelector',
        'Node Index': index,
        'Name': '',
        'GUID': _guid(guid_prefix, index),
        'Flags': [],
        'Queries': [query_index],
        'Attachments': [],
        'Properties': {
            'Int': [{'Name': 'CalculateTiming', 'Default Value': 0, 'Flags': []}],
            'Bool': [
                {'Name': 'ChildFrameSync', 'Default Value': False, 'Flags': []},
                {'Name': 'InputValue', 'Default Value': False, 'Flags': []},
                {'Name': 'IsNoSelectWhenChildBusy', 'Default Value': False, 'Flags': []},
            ],
        },
        'Parameters': {
            'Inputs': {
                'Bool': [{
                    'Name': 'Input',
                    'Default Value': False,
                    'Node Index': query_index,
                    'Output Index': 0,
                    'Flags': [],
                }],
            },
            'Outputs': {},
        },
        'XLink Actions': [],
        'Plugs': {
            'Generic': [{'Node Index': query_index, 'Name': 'Input', 'Unknown 1': 0, 'Unknown 2': 0}],
            'Child': [
                {'Node Index': true_index, 'Name': 'True'},
                {'Node Index': false_index, 'Name': 'False'},
            ],
        },
    }


def _speed_rate_node(index: int, guid_prefix: int, rates: tuple[float, float, float]) -> dict:
    forward, side, vertical = rates
    return {
        'Node Type': 'UserDefined',
        'Node Index': index,
        'Name': 'ExecutePhysicsCctSetForwardAndSideAndVerticalSpeedRate',
        'GUID': _guid(guid_prefix, index),
        'Flags': [],
        'Queries': [],
        'Attachments': [],
        'Properties': {},
        'Parameters': {
            'Inputs': {
                'Float': [
                    {
                        'Name': 'ForwardSpeedRate',
                        'Default Value': float(forward),
                        'Node Index': -1,
                        'Output Index': 0,
                        'Flags': ['Uses Default'],
                    },
                    {
                        'Name': 'SideSpeedRate',
                        'Default Value': float(side),
                        'Node Index': -1,
                        'Output Index': 0,
                        'Flags': ['Uses Default', 'Is Output'],
                    },
                    {
                        'Name': 'VerticalSpeedRate',
                        'Default Value': float(vertical),
                        'Node Index': -1,
                        'Output Index': 0,
                        'Flags': ['Uses Default', 'Is Output'],
                    },
                ],
            },
            'Outputs': {},
        },
        'XLink Actions': [],
        'Plugs': {},
    }


def _float_inputs(node: dict) -> tuple[float, float, float] | None:
    floats = (node.get('Parameters') or {}).get('Inputs', {}).get('Float') or ()
    by_name = {p.get('Name'): p.get('Default Value') for p in floats}
    if not {'ForwardSpeedRate', 'SideSpeedRate', 'VerticalSpeedRate'} <= set(by_name):
        return None
    return (
        round(float(by_name['ForwardSpeedRate']), 4),
        round(float(by_name['SideSpeedRate']), 4),
        round(float(by_name['VerticalSpeedRate']), 4),
    )


def _query_flag(node: dict) -> str | None:
    strings = (node.get('Parameters') or {}).get('Inputs', {}).get('String') or ()
    for param in strings:
        if param.get('Name') == 'GameDataFullName':
            return param.get('Default Value')
    return None


def _validate_roundtrip_sections(original_doc: dict, checked_doc: dict, context: str) -> None:
    if checked_doc.get('Version') != original_doc.get('Version'):
        raise ValueError(f'{context}: AINB version changed during roundtrip')
    if ('Unknown Section 0x58' in original_doc) != ('Unknown Section 0x58' in checked_doc):
        raise ValueError(f'{context}: Unknown Section 0x58 dropped during roundtrip')
    if checked_doc.get('Has Section 0x6C') != original_doc.get('Has Section 0x6C'):
        raise ValueError(f'{context}: Has Section 0x6C changed during roundtrip')


def patch_swim_ainb(raw: bytes) -> bytes:
    """Patch ``AI/Player.action.swim.module.ainb`` for Golden Scale swim speed and exit resets."""
    document = ainb.AINB.from_binary(raw).as_dict()
    nodes = document.get('Nodes') or []
    if len(nodes) <= max(SWIM_ACTIVE_NODES + SWIM_RESET_NODES):
        raise ValueError('Unexpected Player.action.swim.module.ainb node count.')
    if nodes[2].get('Name') != 'SelectorPlayerSwimSelector':
        raise ValueError('Unexpected swim root selector node.')
    for idx in SWIM_ACTIVE_NODES + SWIM_RESET_NODES:
        if nodes[idx].get('Node Type') != 'Element_Simultaneous':
            raise ValueError(f'Swim node {idx} is not Element_Simultaneous.')
    if any(
        n.get('Name') == 'QueryGetNonStructGameDataBool' and _query_flag(n) == GOLD_SCALE_FLAG
        for n in nodes
    ):
        raise ValueError('Swim AINB already patched for Golden Scale speed.')

    guid_prefix = 0x0C9A9A00
    for idx in SWIM_ACTIVE_NODES:
        query_i, selector_i, fast_i, normal_i = range(len(nodes), len(nodes) + 4)
        nodes.extend([
            _query_bool_node(query_i, guid_prefix, GOLD_SCALE_FLAG),
            _bool_selector_node(selector_i, guid_prefix, query_i, fast_i, normal_i),
            _speed_rate_node(fast_i, guid_prefix, SWIM_BOOST_RATES),
            _speed_rate_node(normal_i, guid_prefix, SWIM_NORMAL_RATES),
        ])
        nodes[idx].setdefault('Plugs', {}).setdefault('Child', []).append({'Node Index': selector_i, 'Name': ''})

    for idx in SWIM_RESET_NODES:
        reset_i = len(nodes)
        nodes.append(_speed_rate_node(reset_i, guid_prefix, SWIM_NORMAL_RATES))
        nodes[idx].setdefault('Plugs', {}).setdefault('Child', []).append({'Node Index': reset_i, 'Name': ''})

    result = ainb_to_binary(document)
    checked = ainb.AINB.from_binary(result).as_dict()
    _validate_roundtrip_sections(document, checked, SWIM_AINB)
    cnodes = checked['Nodes']
    for idx in SWIM_ACTIVE_NODES:
        sel_idx = cnodes[idx]['Plugs']['Child'][-1]['Node Index']
        sel = cnodes[sel_idx]
        if sel.get('Node Type') != 'Element_BoolSelector':
            raise ValueError(f'Swim active hook missing selector on node {idx}')
        qnode = cnodes[sel['Queries'][0]]
        if _query_flag(qnode) != GOLD_SCALE_FLAG:
            raise ValueError(f'Swim query mismatch on node {idx}')
        true_rates = _float_inputs(cnodes[sel['Plugs']['Child'][0]['Node Index']])
        false_rates = _float_inputs(cnodes[sel['Plugs']['Child'][1]['Node Index']])
        if true_rates != SWIM_BOOST_RATES or false_rates != SWIM_NORMAL_RATES:
            raise ValueError(f'Swim speed rates mismatch on node {idx}: {true_rates} / {false_rates}')
    for idx in SWIM_RESET_NODES:
        reset_idx = cnodes[idx]['Plugs']['Child'][-1]['Node Index']
        if _float_inputs(cnodes[reset_idx]) != SWIM_NORMAL_RATES:
            raise ValueError(f'Swim reset node {idx} failed roundtrip validation')
    return result


def patch_walk_ainb(raw: bytes) -> bytes:
    """Patch ``Player_Adult`` ``AI/Player.action.walk.module.ainb`` for Adult Bunny Hood speed."""
    document = ainb.AINB.from_binary(raw).as_dict()
    nodes = document.get('Nodes') or []
    if len(nodes) < 2:
        raise ValueError('Unexpected Player.action.walk.module.ainb node count.')
    root = nodes[1]
    if root.get('Node Type') != 'Element_Simultaneous' or 'Is Root Node' not in root.get('Flags', ()):
        raise ValueError('Unexpected Player.action.walk.module.ainb root node.')
    if any(
        n.get('Name') == 'QueryGetNonStructGameDataBool' and _query_flag(n) == BUNNY_HOOD_FLAG
        for n in nodes
    ):
        raise ValueError('Walk AINB already patched for Adult Bunny Hood.')

    guid_prefix = 0x0C9A9B00
    query_i, selector_i, fast_i, normal_i = range(len(nodes), len(nodes) + 4)
    nodes.extend([
        _query_bool_node(query_i, guid_prefix, BUNNY_HOOD_FLAG),
        _bool_selector_node(selector_i, guid_prefix, query_i, fast_i, normal_i),
        _speed_rate_node(fast_i, guid_prefix, WALK_BOOST_RATES),
        _speed_rate_node(normal_i, guid_prefix, WALK_NORMAL_RATES),
    ])
    root.setdefault('Plugs', {}).setdefault('Child', []).append({'Node Index': selector_i, 'Name': ''})

    result = ainb_to_binary(document)
    checked = ainb.AINB.from_binary(result).as_dict()
    _validate_roundtrip_sections(document, checked, WALK_AINB)
    cnodes = checked['Nodes']
    sel_idx = cnodes[1]['Plugs']['Child'][-1]['Node Index']
    sel = cnodes[sel_idx]
    if sel.get('Node Type') != 'Element_BoolSelector':
        raise ValueError('Walk Bunny Hood selector missing.')
    if _query_flag(cnodes[sel['Queries'][0]]) != BUNNY_HOOD_FLAG:
        raise ValueError('Walk Bunny Hood query flag mismatch.')
    true_rates = _float_inputs(cnodes[sel['Plugs']['Child'][0]['Node Index']])
    false_rates = _float_inputs(cnodes[sel['Plugs']['Child'][1]['Node Index']])
    if true_rates != WALK_BOOST_RATES or false_rates != WALK_NORMAL_RATES:
        raise ValueError(f'Walk speed rates mismatch: {true_rates} / {false_rates}')
    return result


def check_gold_scale_dive_depth(pack_raw: bytes) -> float:
    files = sarc(pack_raw)
    if GOLD_SCALE_PARAM not in files:
        raise ValueError('Missing Item_Scale_Gold ExpansionAbilityActor parameter.')
    depth = float(byml_codec.load(files[GOLD_SCALE_PARAM])['root'].get('DiveDepth', 0.0))
    if abs(depth - GOLD_SCALE_DIVE_DEPTH) > 1e-4:
        raise ValueError(f'Unexpected Item_Scale_Gold DiveDepth: {depth}')
    return depth


def patch_player_pack(pack_raw: bytes, *, swim: bool = True, adult_walk: bool = False) -> bytes:
    files = dict(sarc(pack_raw))
    changed = False
    if swim:
        if SWIM_AINB not in files:
            raise ValueError('Missing swim module AINB in player pack.')
        files[SWIM_AINB] = patch_swim_ainb(files[SWIM_AINB])
        changed = True
    if adult_walk:
        if WALK_AINB not in files:
            raise ValueError('Missing walk module AINB in Player_Adult pack.')
        files[WALK_AINB] = patch_walk_ainb(files[WALK_AINB])
        changed = True
    return byml_codec.build_sarc(files) if changed else pack_raw


def apply(extra_raw: dict, read_raw, *, adult_bunny_hood: bool = False) -> dict:
    """Patch player packs in ``extra_raw`` for Golden Scale swim speed (and optional Adult Bunny Hood walk speed)."""
    dive_depth = check_gold_scale_dive_depth(
        extra_raw.get(GOLD_SCALE_PACK) or read_raw(GOLD_SCALE_PACK)
    )
    swim_packs = []
    walk_packs = []
    for pack_path in PLAYER_PACKS:
        do_walk = bool(adult_bunny_hood and pack_path == ADULT_PACK)
        raw = extra_raw.get(pack_path) or read_raw(pack_path)
        extra_raw[pack_path] = patch_player_pack(raw, swim=True, adult_walk=do_walk)
        swim_packs.append(pack_path)
        if do_walk:
            walk_packs.append(pack_path)
    return {
        'swim_packs': swim_packs,
        'walk_packs': walk_packs,
        'dive_depth': dive_depth,
    }
