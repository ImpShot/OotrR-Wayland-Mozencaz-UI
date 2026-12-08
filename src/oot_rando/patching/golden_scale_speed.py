"""Golden Scale swim speed & Adult Bunny Hood land speed AINB patches.

Uses ``QueryPhysicsCctGetForwardSpeedMps`` -> ``QueryMathMulF32`` ->
``QueryMathClampUnderMax`` -> ``ExecutePhysicsCctSetForwardSpeedMps`` to scale
only the scalar forward speed magnitude (``CctController::mForwardSpeedMps`` at
``+0x1d8``) when the corresponding GameData flag is active, and runs
``ExecuteGenericDummyAction`` (a no-op) otherwise.

IMPORTANT: Never use ``ExecutePhysicsCctSetForwardAndSideAndVerticalSpeedRate``
here. In Phive CCT, ``ForwardSpeedRate`` / ``SideSpeedRate`` /
``VerticalSpeedRate`` are signed local direction components clamped to
``[-1.0, +1.0]``, NOT speed multipliers — writing ``SideSpeedRate = 1.0``
injects +100% leftward strafe velocity in deep-water 3D CCT mode (causing Link
to veer ~45 degrees left while swimming in open water like Lake Hylia).
"""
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

SWIM_ACTIVE_NODES = (4, 14, 22)  # Move, Dive, Dash
SWIM_SPEED_MULT = 1.5
SWIM_MAX_SPEED_MPS = {
    4: 5.0,   # Move (vanilla ~3.3 m/s * 1.5 = 4.95 m/s)
    14: 5.0,  # Dive (vanilla 3.0 m/s * 1.5 = 4.5 m/s)
    22: 7.5,  # Dash (vanilla 5.0 m/s * 1.5 = 7.5 m/s)
}
WALK_SPEED_MULT = 1.18
WALK_MAX_SPEED_MPS = 7.5

FORBIDDEN_SPEED_RATE_NODE = 'ExecutePhysicsCctSetForwardAndSideAndVerticalSpeedRate'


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


def _query_forward_speed_mps_node(index: int, guid_prefix: int) -> dict:
    return {
        'Node Type': 'UserDefined',
        'Node Index': index,
        'Name': 'QueryPhysicsCctGetForwardSpeedMps',
        'GUID': _guid(guid_prefix, index),
        'Flags': ['Is Query'],
        'Queries': [],
        'Attachments': [],
        'Properties': {
            'Bool': [
                {'Name': 'OutputOnlyOnEnter', 'Default Value': False, 'Flags': []},
            ],
        },
        'Parameters': {
            'Inputs': {},
            'Outputs': {'Float': [{'Name': 'SpeedMps', 'Is Output': True}]},
        },
        'XLink Actions': [],
        'Plugs': {},
    }


def _query_mul_f32_node(index: int, guid_prefix: int, input_a_idx: int, multiplier: float) -> dict:
    return {
        'Node Type': 'UserDefined',
        'Node Index': index,
        'Name': 'QueryMathMulF32',
        'GUID': _guid(guid_prefix, index),
        'Flags': ['Is Query'],
        'Queries': [input_a_idx],
        'Attachments': [],
        'Properties': {
            'Bool': [
                {'Name': 'OutputOnlyOnEnter', 'Default Value': False, 'Flags': []},
            ],
        },
        'Parameters': {
            'Inputs': {
                'Float': [
                    {
                        'Name': 'InputA',
                        'Default Value': 0.0,
                        'Node Index': input_a_idx,
                        'Output Index': 0,
                        'Flags': [],
                    },
                    {
                        'Name': 'InputB',
                        'Default Value': float(multiplier),
                        'Node Index': -1,
                        'Output Index': 0,
                        'Flags': ['Uses Default'],
                    },
                ],
            },
            'Outputs': {'Float': [{'Name': 'Result', 'Is Output': True}]},
        },
        'XLink Actions': [],
        'Plugs': {
            'Generic': [{'Node Index': input_a_idx, 'Name': 'InputA'}],
        },
    }


def _query_clamp_under_max_node(index: int, guid_prefix: int, value_idx: int, max_mps: float) -> dict:
    return {
        'Node Type': 'UserDefined',
        'Node Index': index,
        'Name': 'QueryMathClampUnderMax',
        'GUID': _guid(guid_prefix, index),
        'Flags': ['Is Query'],
        'Queries': [value_idx],
        'Attachments': [],
        'Properties': {
            'Bool': [
                {'Name': 'OutputOnlyOnEnter', 'Default Value': False, 'Flags': []},
            ],
        },
        'Parameters': {
            'Inputs': {
                'Float': [
                    {
                        'Name': 'F32',
                        'Default Value': 0.0,
                        'Node Index': value_idx,
                        'Output Index': 0,
                        'Flags': [],
                    },
                    {
                        'Name': 'Max',
                        'Default Value': float(max_mps),
                        'Node Index': -1,
                        'Output Index': 0,
                        'Flags': ['Uses Default'],
                    },
                ],
            },
            'Outputs': {'Float': [{'Name': 'F32', 'Is Output': True}]},
        },
        'XLink Actions': [],
        'Plugs': {
            'Generic': [{'Node Index': value_idx, 'Name': 'F32'}],
        },
    }


def _set_forward_speed_mps_node(index: int, guid_prefix: int, speed_idx: int) -> dict:
    return {
        'Node Type': 'UserDefined',
        'Node Index': index,
        'Name': 'ExecutePhysicsCctSetForwardSpeedMps',
        'GUID': _guid(guid_prefix, index),
        'Flags': [],
        'Queries': [speed_idx],
        'Attachments': [],
        'Properties': {},
        'Parameters': {
            'Inputs': {
                'Float': [{
                    'Name': 'SpeedMps',
                    'Default Value': 0.0,
                    'Node Index': speed_idx,
                    'Output Index': 0,
                    'Flags': [],
                }],
            },
            'Outputs': {},
        },
        'XLink Actions': [],
        'Plugs': {
            'Generic': [{'Node Index': speed_idx, 'Name': 'SpeedMps'}],
        },
    }


def _dummy_action_node(index: int, guid_prefix: int) -> dict:
    return {
        'Node Type': 'UserDefined',
        'Node Index': index,
        'Name': 'ExecuteGenericDummyAction',
        'GUID': _guid(guid_prefix, index),
        'Flags': [],
        'Queries': [],
        'Attachments': [],
        'Properties': {},
        'Parameters': {'Inputs': {}, 'Outputs': {}},
        'XLink Actions': [],
        'Plugs': {},
    }


def _append_speed_boost_selector(
    nodes: list[dict],
    guid_prefix: int,
    flag_name: str,
    multiplier: float,
    max_mps: float,
) -> int:
    """Append a flag-gated forward SpeedMps multiplier subgraph and return its selector node index."""
    query_i, selector_i, get_i, mul_i, clamp_i, set_i, dummy_i = range(len(nodes), len(nodes) + 7)
    nodes.extend([
        _query_bool_node(query_i, guid_prefix, flag_name),
        _bool_selector_node(selector_i, guid_prefix, query_i, set_i, dummy_i),
        _query_forward_speed_mps_node(get_i, guid_prefix),
        _query_mul_f32_node(mul_i, guid_prefix, get_i, multiplier),
        _query_clamp_under_max_node(clamp_i, guid_prefix, mul_i, max_mps),
        _set_forward_speed_mps_node(set_i, guid_prefix, clamp_i),
        _dummy_action_node(dummy_i, guid_prefix),
    ])
    return selector_i


def _query_flag(node: dict) -> str | None:
    strings = (node.get('Parameters') or {}).get('Inputs', {}).get('String') or ()
    for param in strings:
        if param.get('Name') == 'GameDataFullName':
            return param.get('Default Value')
    return None


def _float_param(node: dict, name: str) -> dict | None:
    floats = (node.get('Parameters') or {}).get('Inputs', {}).get('Float') or ()
    for param in floats:
        if param.get('Name') == name:
            return param
    return None


def _validate_speed_boost_selector(
    cnodes: list[dict],
    sel_idx: int,
    expected_flag: str,
    expected_mult: float,
    expected_max: float,
    context: str,
) -> None:
    sel = cnodes[sel_idx]
    if sel.get('Node Type') != 'Element_BoolSelector':
        raise ValueError(f'{context}: missing Element_BoolSelector')
    qnode = cnodes[sel['Queries'][0]]
    if _query_flag(qnode) != expected_flag:
        raise ValueError(f'{context}: query flag mismatch')

    true_node = cnodes[sel['Plugs']['Child'][0]['Node Index']]
    false_node = cnodes[sel['Plugs']['Child'][1]['Node Index']]
    if true_node.get('Name') != 'ExecutePhysicsCctSetForwardSpeedMps':
        raise ValueError(f'{context}: True branch is not ExecutePhysicsCctSetForwardSpeedMps')
    if false_node.get('Name') != 'ExecuteGenericDummyAction':
        raise ValueError(f'{context}: False branch is not ExecuteGenericDummyAction')

    speed_in = _float_param(true_node, 'SpeedMps')
    if not speed_in or speed_in.get('Node Index', -1) < 0:
        raise ValueError(f'{context}: SpeedMps input not linked')
    clamp_node = cnodes[speed_in['Node Index']]
    if clamp_node.get('Name') != 'QueryMathClampUnderMax':
        raise ValueError(f'{context}: SpeedMps source is not QueryMathClampUnderMax')
    max_in = _float_param(clamp_node, 'Max')
    f32_in = _float_param(clamp_node, 'F32')
    if not max_in or abs(float(max_in['Default Value']) - expected_max) > 1e-4:
        raise ValueError(f'{context}: clamp Max mismatch: {max_in}')
    if not f32_in or f32_in.get('Node Index', -1) < 0:
        raise ValueError(f'{context}: clamp F32 input not linked')

    mul_node = cnodes[f32_in['Node Index']]
    if mul_node.get('Name') != 'QueryMathMulF32':
        raise ValueError(f'{context}: clamp source is not QueryMathMulF32')
    in_a = _float_param(mul_node, 'InputA')
    in_b = _float_param(mul_node, 'InputB')
    if not in_b or abs(float(in_b['Default Value']) - expected_mult) > 1e-4:
        raise ValueError(f'{context}: multiplier mismatch: {in_b}')
    if not in_a or in_a.get('Node Index', -1) < 0:
        raise ValueError(f'{context}: InputA not linked')

    get_node = cnodes[in_a['Node Index']]
    if get_node.get('Name') != 'QueryPhysicsCctGetForwardSpeedMps':
        raise ValueError(f'{context}: InputA source is not QueryPhysicsCctGetForwardSpeedMps')


def _validate_roundtrip_sections(original_doc: dict, checked_doc: dict, context: str) -> None:
    if checked_doc.get('Version') != original_doc.get('Version'):
        raise ValueError(f'{context}: AINB version changed during roundtrip')
    if ('Unknown Section 0x58' in original_doc) != ('Unknown Section 0x58' in checked_doc):
        raise ValueError(f'{context}: Unknown Section 0x58 dropped during roundtrip')
    if checked_doc.get('Has Section 0x6C') != original_doc.get('Has Section 0x6C'):
        raise ValueError(f'{context}: Has Section 0x6C changed during roundtrip')
    if any(n.get('Name') == FORBIDDEN_SPEED_RATE_NODE for n in checked_doc.get('Nodes') or ()):
        raise ValueError(f'{context}: forbidden {FORBIDDEN_SPEED_RATE_NODE} node present')


def patch_swim_ainb(raw: bytes) -> bytes:
    """Patch ``AI/Player.action.swim.module.ainb`` for Golden Scale forward swim speed."""
    document = ainb.AINB.from_binary(raw).as_dict()
    nodes = document.get('Nodes') or []
    if len(nodes) <= max(SWIM_ACTIVE_NODES):
        raise ValueError('Unexpected Player.action.swim.module.ainb node count.')
    if nodes[2].get('Name') != 'SelectorPlayerSwimSelector':
        raise ValueError('Unexpected swim root selector node.')
    for idx in SWIM_ACTIVE_NODES:
        if nodes[idx].get('Node Type') != 'Element_Simultaneous':
            raise ValueError(f'Swim node {idx} is not Element_Simultaneous.')
    if any(
        n.get('Name') == 'QueryGetNonStructGameDataBool' and _query_flag(n) == GOLD_SCALE_FLAG
        for n in nodes
    ):
        raise ValueError('Swim AINB already patched for Golden Scale speed.')

    guid_prefix = 0x0C9A9A00
    for idx in SWIM_ACTIVE_NODES:
        selector_i = _append_speed_boost_selector(
            nodes,
            guid_prefix,
            GOLD_SCALE_FLAG,
            SWIM_SPEED_MULT,
            SWIM_MAX_SPEED_MPS[idx],
        )
        nodes[idx].setdefault('Plugs', {}).setdefault('Child', []).append({'Node Index': selector_i, 'Name': ''})

    result = ainb_to_binary(document)
    checked = ainb.AINB.from_binary(result).as_dict()
    _validate_roundtrip_sections(document, checked, SWIM_AINB)
    cnodes = checked['Nodes']
    for idx in SWIM_ACTIVE_NODES:
        sel_idx = cnodes[idx]['Plugs']['Child'][-1]['Node Index']
        _validate_speed_boost_selector(
            cnodes,
            sel_idx,
            GOLD_SCALE_FLAG,
            SWIM_SPEED_MULT,
            SWIM_MAX_SPEED_MPS[idx],
            f'{SWIM_AINB} node {idx}',
        )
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
    selector_i = _append_speed_boost_selector(
        nodes,
        guid_prefix,
        BUNNY_HOOD_FLAG,
        WALK_SPEED_MULT,
        WALK_MAX_SPEED_MPS,
    )
    root.setdefault('Plugs', {}).setdefault('Child', []).append({'Node Index': selector_i, 'Name': ''})

    result = ainb_to_binary(document)
    checked = ainb.AINB.from_binary(result).as_dict()
    _validate_roundtrip_sections(document, checked, WALK_AINB)
    cnodes = checked['Nodes']
    sel_idx = cnodes[1]['Plugs']['Child'][-1]['Node Index']
    _validate_speed_boost_selector(
        cnodes,
        sel_idx,
        BUNNY_HOOD_FLAG,
        WALK_SPEED_MULT,
        WALK_MAX_SPEED_MPS,
        WALK_AINB,
    )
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
