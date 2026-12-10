"""Live D-pad quick-swap state decoded from GameData (live memory or progress.sav).

Provides a single pure data model shared by the Qt overlay (``game_overlay_qt.py``),
ImpShot overlay runner, and vanilla Tk overlay (``game_overlay.py``) so players —
especially in Pro / Master UI mode where the game hides the top-right item button and
bottom-left D-pad — always see D-pad dual-purpose hints (single tap vs. ``2x`` double
tap) and the live equipped Mask/Lens, Boots, Ocarina, and Trade item.
"""
from __future__ import annotations

from typing import Any, Dict, Mapping, Tuple

from oot_rando.catalog.hashing import murmur3

AGE_HASH = murmur3('Sequence_IsChildhood')
EQUIP_HEAD_HASH = murmur3('PlayerStatus.EquipHeadArmor')
EQUIP_BOOT_HASH = murmur3('PlayerStatus.EquipBoot')
ACTIVE_HEAD_HASH = murmur3('PlayerStatus.IsActiveHeadArmor')
ACTIVE_BOOT_HASH = murmur3('PlayerStatus.IsActiveBoot')
ASSIGN_CHILD_HASH = murmur3('PlayerStatus.AssignableItem.Child')
ASSIGN_ADULT_HASH = murmur3('PlayerStatus.AssignableItem.Adult')

OCARINA_FAIRY_HASH = murmur3('IsGet.Item_Ocarina_Fairy')
OCARINA_TIME_HASH = murmur3('IsGet.Item_Ocarina_Time')

# (icon_actor, owned_flag, short_label, equip_aliases)
CHILD_HEAD_ITEMS: Tuple[Tuple[str, str, str, Tuple[str, ...]], ...] = (
    ('Armor_Child_Mask_Keaton', 'IsGet.Armor_Child_Mask_Keaton', 'Keaton', ('Armor_Child_Mask_Keaton',)),
    ('Armor_Child_Mask_Skull', 'IsGet.Armor_Child_Mask_Skull', 'Skull', ('Armor_Child_Mask_Skull',)),
    ('Armor_Child_Mask_Spooky', 'IsGet.Armor_Child_Mask_Spooky', 'Spooky', ('Armor_Child_Mask_Spooky',)),
    ('Armor_Child_Mask_Bunny', 'IsGet.Armor_Child_Mask_Bunny', 'Bunny', ('Armor_Child_Mask_Bunny',)),
    ('Armor_Child_Mask_Goron', 'IsGet.Armor_Child_Mask_Goron', 'Goron', ('Armor_Child_Mask_Goron',)),
    ('Armor_Child_Mask_Zora', 'IsGet.Armor_Child_Mask_Zora', 'Zora', ('Armor_Child_Mask_Zora',)),
    ('Armor_Child_Mask_Gerudo', 'IsGet.Armor_Child_Mask_Gerudo', 'Gerudo', ('Armor_Child_Mask_Gerudo',)),
    ('Armor_Child_Mask_Truth', 'IsGet.Armor_Child_Mask_Truth', 'Truth', ('Armor_Child_Mask_Truth',)),
    ('Armor_GlassTruth', 'IsGet.Armor_GlassTruth', 'Lens', ('Armor_Child_GlassTruth', 'Armor_Adult_GlassTruth', 'Armor_GlassTruth')),
)
ADULT_HEAD_ITEMS: Tuple[Tuple[str, str, str, Tuple[str, ...]], ...] = (
    ('Armor_GlassTruth', 'IsGet.Armor_GlassTruth', 'Lens', ('Armor_Adult_GlassTruth', 'Armor_Child_GlassTruth', 'Armor_GlassTruth')),
)
BOOT_ITEMS: Tuple[Tuple[str, str, str, Tuple[str, ...]], ...] = (
    ('Armor_Adult_HeavyBoot', 'IsGet.Armor_Adult_HeavyBoot', 'Iron', ('Armor_Adult_HeavyBoot',)),
    ('Armor_Adult_HoverBoot', 'IsGet.Armor_Adult_HoverBoot', 'Hover', ('Armor_Adult_HoverBoot',)),
)

# (enum_name, actor_name, short_label) — order matches gear_cycle.py
CHILD_TRADE_ITEMS: Tuple[Tuple[str, str, str], ...] = (
    ('AlarmCucco', 'Item_AlarmCucco', 'Cucco'),
    ('WeirdEgg', 'Item_WeirdEgg', 'Egg'),
    ('ZeldaLetter', 'Item_ZeldaLetter', 'Letter'),
)
ADULT_TRADE_ITEMS: Tuple[Tuple[str, str, str], ...] = (
    ('PocketEgg', 'Item_PocketEgg', 'P. Egg'),
    ('PocketCucco', 'Item_PocketCucco', 'P. Cucco'),
    ('CojiroCucco', 'Item_CojiroCucco', 'Cojiro'),
    ('OddMushroom', 'Item_OddMushroom', 'Mushroom'),
    ('OddPowder', 'Item_OddPowder', 'Potion'),
    ('PoacherSaw', 'Item_PoacherSaw', 'Saw'),
    ('BrokenSword', 'Item_BrokenSword', 'Sword'),
    ('Prescription', 'Item_Prescription', 'Rx'),
    ('EyeballFrog', 'Item_EyeballFrog', 'Frog'),
    ('EyeDrop', 'Item_EyeDrop', 'Eyedrops'),
    ('ClaimCheck', 'Item_ClaimCheck', 'Claim'),
)

_CHILD_HEAD_HASHES = tuple((actor, murmur3(flag), label, aliases) for actor, flag, label, aliases in CHILD_HEAD_ITEMS)
_ADULT_HEAD_HASHES = tuple((actor, murmur3(flag), label, aliases) for actor, flag, label, aliases in ADULT_HEAD_ITEMS)
_BOOT_HASHES = tuple((actor, murmur3(flag), label, aliases) for actor, flag, label, aliases in BOOT_ITEMS)
_CHILD_TRADE_HASHES = tuple((murmur3(en), actor, label, murmur3(f'PouchData.{actor}.StockNum')) for en, actor, label in CHILD_TRADE_ITEMS)
_ADULT_TRADE_HASHES = tuple((murmur3(en), actor, label, murmur3(f'PouchData.{actor}.StockNum')) for en, actor, label in ADULT_TRADE_ITEMS)

DPAD_ICON_NAMES: Tuple[str, ...] = tuple(sorted(
    {actor for actor, _, _, _ in CHILD_HEAD_ITEMS}
    | {actor for actor, _, _, _ in BOOT_ITEMS}
    | {actor for _, actor, _ in CHILD_TRADE_ITEMS}
    | {actor for _, actor, _ in ADULT_TRADE_ITEMS}
    | {'Item_Ocarina_Fairy', 'Item_Ocarina_Time'}
))


def default_dpad_state(age: str = 'child') -> Dict[str, Any]:
    """Always-visible default D-pad state (shown even before a save is linked)."""
    age_clean = 'adult' if str(age or '').strip().casefold() == 'adult' else 'child'
    return {
        'age': age_clean,
        'up': {'actor': '', 'label': 'Masks' if age_clean == 'child' else 'Lens', 'active': False, 'owned': 0, 'dual': True},
        'down': {'actor': '', 'label': 'Boots', 'active': False, 'owned': 0, 'dual': True},
        'left': {'actor': '', 'label': 'Ocarina', 'active': False, 'owned': 0, 'dual': False},
        'right': {'actor': '', 'label': 'Trade', 'active': False, 'owned': 0, 'index': 0, 'held': (), 'dual': True},
    }


def _match_gear(equipped_str: str, items, bools: Mapping[int, Any], active_flag: bool, fallback_label: str) -> Dict[str, Any]:
    owned_list = [(actor, label, aliases) for actor, h_flag, label, aliases in items if bools.get(h_flag) is True]
    owned_count = len(owned_list)
    chosen_actor, chosen_label = '', fallback_label
    if equipped_str:
        for actor, label, aliases in owned_list:
            if equipped_str in aliases:
                chosen_actor, chosen_label = actor, label
                break
    if not chosen_actor and owned_list:
        chosen_actor, chosen_label = owned_list[0][0], owned_list[0][1]
    return {
        'actor': chosen_actor,
        'label': chosen_label,
        'active': bool(active_flag and chosen_actor),
        'owned': owned_count,
        'dual': True,
    }


def read_dpad_state(snapshot: Mapping[str, Any] | None) -> Dict[str, Any]:
    """Decode live D-pad equipment and trade-cycle state from a GameData snapshot."""
    if not isinstance(snapshot, Mapping):
        return default_dpad_state('child')
    bools = snapshot.get('bool') if isinstance(snapshot.get('bool'), Mapping) else {}
    ints = snapshot.get('int') if isinstance(snapshot.get('int'), Mapping) else {}
    enums = snapshot.get('enum') if isinstance(snapshot.get('enum'), Mapping) else {}
    strings = snapshot.get('strings') if isinstance(snapshot.get('strings'), Mapping) else {}

    is_child = bool(bools.get(AGE_HASH, True))
    age = 'child' if is_child else 'adult'

    equip_head = str(strings.get(EQUIP_HEAD_HASH) or '')
    equip_boot = str(strings.get(EQUIP_BOOT_HASH) or '')
    active_head = bool(bools.get(ACTIVE_HEAD_HASH, False))
    active_boot = bool(bools.get(ACTIVE_BOOT_HASH, False))

    up = _match_gear(
        equip_head,
        _CHILD_HEAD_HASHES if is_child else _ADULT_HEAD_HASHES,
        bools,
        active_head,
        'Masks' if is_child else 'Lens',
    )
    if is_child:
        down = {'actor': '', 'label': 'Boots', 'active': False, 'owned': 0, 'dual': True}
    else:
        down = _match_gear(equip_boot, _BOOT_HASHES, bools, active_boot, 'Boots')

    has_oot = bools.get(OCARINA_TIME_HASH) is True
    has_fairy = bools.get(OCARINA_FAIRY_HASH) is True
    if has_oot:
        left = {'actor': 'Item_Ocarina_Time', 'label': 'Ocarina', 'active': False, 'owned': 1, 'dual': False}
    elif has_fairy:
        left = {'actor': 'Item_Ocarina_Fairy', 'label': 'Ocarina', 'active': False, 'owned': 1, 'dual': False}
    else:
        left = {'actor': '', 'label': 'Ocarina', 'active': False, 'owned': 0, 'dual': False}

    trade_spec = _CHILD_TRADE_HASHES if is_child else _ADULT_TRADE_HASHES
    assign_val = enums.get(ASSIGN_CHILD_HASH if is_child else ASSIGN_ADULT_HASH)
    held = []
    assigned_idx = 0
    assigned_actor = ''
    assigned_label = ''
    for enum_hash, actor, label, stock_hash in trade_spec:
        if int(ints.get(stock_hash) or 0) > 0:
            held.append((actor, label))
            if assign_val == enum_hash:
                assigned_idx = len(held)
                assigned_actor = actor
                assigned_label = label

    if assigned_actor:
        right = {
            'actor': assigned_actor,
            'label': assigned_label,
            'active': True,
            'owned': len(held),
            'index': assigned_idx,
            'held': tuple(held),
            'dual': True,
        }
    elif held:
        right = {
            'actor': held[0][0],
            'label': held[0][1],
            'active': False,
            'owned': len(held),
            'index': 0,
            'held': tuple(held),
            'dual': True,
        }
    else:
        right = {
            'actor': '',
            'label': 'Trade',
            'active': False,
            'owned': 0,
            'index': 0,
            'held': (),
            'dual': True,
        }

    return {'age': age, 'up': up, 'down': down, 'left': left, 'right': right}


def dpad_signature(dpad: Mapping[str, Any] | None) -> Tuple[Any, ...]:
    """Compact hashable signature for instant overlay repaint detection."""
    if not isinstance(dpad, Mapping):
        return ()
    parts = [dpad.get('age', '')]
    for side in ('up', 'down', 'left', 'right'):
        entry = dpad.get(side) if isinstance(dpad.get(side), Mapping) else {}
        parts.append((
            entry.get('actor', ''),
            entry.get('label', ''),
            bool(entry.get('active', False)),
            int(entry.get('owned', 0) or 0),
            int(entry.get('index', 0) or 0),
        ))
    return tuple(parts)
