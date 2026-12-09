"""Fake item traps: planner names, pouch actors and saved flags.

With the ``fake_item_traps`` option, fake copies of items join the pool: each looks
like its item (model and name), its get text says it is a trap, and Link is frozen
once it is got. ``some``: one copy of each major progression item of the pool;
``plentiful``: two of them, plus one of each dungeon reward and song. Every copy has
its own actor (``Item_Trap_<code>``, ``<code>2`` for a second copy), so each freezes
once. The actors, texts and freeze are built by ``patching/fake_traps.py``.
"""
from oot_rando.catalog.souls import MAX_ACTOR_NAME

PREFIX = 'Trap: '
ACTOR_PREFIX = 'Item_Trap_'
# Saved Bool set once a trap has frozen Link (each trap freezes once).
SPRUNG_PREFIX = 'RandoTrap.'
# Sensor actor spawned around Link by the trap's hook (clone of the Sun's Song sensor
# carrying the vanilla ice-trap chest attack).
SENSOR_ACTOR = 'RandoIceTrapSensor'

# AP item -> (actor code, item actor lending its model, pose and name). Major items the
# logic needs; keys and souls are left out.
TRAPPED = {
    'Progressive Hookshot': ('Hookshot', 'Item_Hookshot'),
    'Bow': ('Bow', 'Item_Range_Bow'),
    'Slingshot': ('Slingshot', 'Item_Range_SlingShot'),
    'Boomerang': ('Boomerang', 'Item_Boomerang'),
    'Bomb Bag': ('BombBag', 'Item_BombBag_Small'),
    'Megaton Hammer': ('Hammer', 'Item_Hammer'),
    'Iron Boots': ('IronBoots', 'Item_HeavyBoot'),
    'Hover Boots': ('HoverBoots', 'Item_HoverBoot'),
    'Progressive Strength Upgrade': ('Strength', 'Item_Gauntlet_Goron'),
    'Progressive Scale': ('Scale', 'Item_Scale_Silver'),
    'Lens of Truth': ('Lens', 'Item_GlassTruth'),
    'Magic Meter': ('Magic', 'Item_FairyBless_MP'),
    'Fire Arrows': ('FireArrows', 'Item_Arrow_Fire'),
    'Ice Arrows': ('IceArrows', 'Item_Arrow_Ice'),
    'Light Arrows': ('LightArrows', 'Item_Arrow_Light'),
    'Dins Fire': ('DinsFire', 'Item_DinFire'),
    'Farores Wind': ('FaroresWind', 'Item_FaroreWind'),
    'Nayrus Love': ('NayrusLove', 'Item_NayruLove'),
    'Ocarina': ('Ocarina', 'Item_Ocarina_Fairy'),
    'Kokiri Sword': ('KokiriSword', 'Item_Sword_Kokiri'),
    'Mirror Shield': ('MirrorShield', 'Item_Shield_Mirror'),
    'Goron Tunic': ('GoronTunic', 'Obj_Armor_Goron'),
    'Zora Tunic': ('ZoraTunic', 'Obj_Armor_Zora'),
    'Stone of Agony': ('Agony', 'Item_AgonyStone'),
}
# ``plentiful`` only: dungeon rewards and songs (their models come from their pouch actors).
EXTRA_TRAPPED = {
    'Kokiri Emerald': ('KokiriEmerald', 'Item_Stone_Forest'),
    'Goron Ruby': ('GoronRuby', 'Item_Stone_Fire'),
    'Zora Sapphire': ('ZoraSapphire', 'Item_Stone_Water'),
    'Forest Medallion': ('ForestMedallion', 'Item_Medal_Forest'),
    'Fire Medallion': ('FireMedallion', 'Item_Medal_Fire'),
    'Water Medallion': ('WaterMedallion', 'Item_Medal_Water'),
    'Shadow Medallion': ('ShadowMedallion', 'Item_Medal_Shadow'),
    'Spirit Medallion': ('SpiritMedallion', 'Item_Medal_Spirit'),
    'Light Medallion': ('LightMedallion', 'Item_Medal_Light'),
    'Zeldas Lullaby': ('Lullaby', 'Item_Melody_ZeldaLullaby'),
    'Eponas Song': ('EponaSong', 'Item_Melody_EponaSong'),
    'Sarias Song': ('SariaSong', 'Item_Melody_SariaSong'),
    'Suns Song': ('SunSong', 'Item_Melody_SunSong'),
    'Song of Time': ('TimeSong', 'Item_Melody_TimeSong'),
    'Song of Storms': ('StormSong', 'Item_Melody_StormSong'),
    'Minuet of Forest': ('Minuet', 'Item_Melody_ForestMinuet'),
    'Bolero of Fire': ('Bolero', 'Item_Melody_FireBolero'),
    'Serenade of Water': ('Serenade', 'Item_Melody_WaterSerenade'),
    'Requiem of Spirit': ('Requiem', 'Item_Melody_SpiritRequiem'),
    'Nocturne of Shadow': ('Nocturne', 'Item_Melody_ShadowNocturne'),
    'Prelude of Light': ('Prelude', 'Item_Melody_LightPrelude'),
}
ALL_TRAPPED = {**TRAPPED, **EXTRA_TRAPPED}
# Option ``fake_item_traps`` -> copies of each major item; the extras come with ``plentiful``.
LEVELS = {'none': 0, 'some': 1, 'plentiful': 2}
COPY_MARK = ' #'
EXTRA_PREFIX = ' (Extra #'
EXTRA_SUFFIX = ')'
EXTRA_ACTOR_PREFIX = 'Item_Trap_X'
MAX_EXTRA_COPIES = 99
# Compact <=11-char codes for extra copies (Item_Trap_X99_<code> <= 25 chars).
EXTRA_SHORT_CODES = {
    'MirrorShield': 'MirrorShld',
    'KokiriEmerald': 'KokiriEmrld',
    'ZoraSapphire': 'ZoraSapph',
    'ForestMedallion': 'ForestMed',
    'FireMedallion': 'FireMed',
    'WaterMedallion': 'WaterMed',
    'ShadowMedallion': 'ShadowMed',
    'SpiritMedallion': 'SpiritMed',
    'LightMedallion': 'LightMed',
}
# Compact spelling emitted by stable when the ordinary code exceeds its native cap.
STABLE_EXTRA_ALIASES = {'MirrorShield': 'MirrorSh', 'KokiriEmerald': 'KEmerald', 'ZoraSapphire': 'ZSapphire'}


def trap_item(item, copy=1):
    """Planner name of fake copy number ``copy`` of ``item``."""
    if item not in ALL_TRAPPED or copy not in (1, 2) or (copy == 2 and item not in TRAPPED):
        raise ValueError(f'No trap for: {item} (copy {copy})')
    return PREFIX + item + ('' if copy == 1 else f'{COPY_MARK}{copy}')


def extra_trap_item(item, index=1):
    """Planner name of synthetic filler Ice Trap copy ``index`` (1..99) imitating ``item``."""
    if item not in ALL_TRAPPED or type(index) is not int or not (1 <= index <= MAX_EXTRA_COPIES):
        raise ValueError(f'No extra trap for: {item} (index {index})')
    return f'{PREFIX}{item}{EXTRA_PREFIX}{index}{EXTRA_SUFFIX}'


def is_trap_item(item):
    return isinstance(item, str) and item.startswith(PREFIX)


def _split(trap):
    """(imitated item, copy_or_extra) of a planner trap name.

    Standard copies return ``(item, 1 | 2)``; extra filler traps return
    ``(item, ('extra', index))``.
    """
    name = trap[len(PREFIX):] if is_trap_item(trap) else None
    if name and EXTRA_PREFIX in name and name.endswith(EXTRA_SUFFIX):
        base, _, idx_str = name[:-len(EXTRA_SUFFIX)].rpartition(EXTRA_PREFIX)
        if idx_str.isdigit():
            idx = int(idx_str)
            if base in ALL_TRAPPED and 1 <= idx <= MAX_EXTRA_COPIES and trap == extra_trap_item(base, idx):
                return base, ('extra', idx)
    copy = 1
    if name and name[-3:-1] == COPY_MARK and name[-1].isdigit():
        name, copy = name[:-3], int(name[-1])
    if name not in ALL_TRAPPED or trap != trap_item(name, copy):
        raise ValueError('Not a trap: ' + str(trap))
    return name, copy


def trapped_item(trap):
    """The item a trap imitates."""
    return _split(trap)[0]


def trap_actor(trap):
    item, copy = _split(trap)
    code = ALL_TRAPPED[item][0]
    if isinstance(copy, tuple) and copy[0] == 'extra':
        short = EXTRA_SHORT_CODES.get(code, code)
        return f'{EXTRA_ACTOR_PREFIX}{copy[1]}_{short}'
    return ACTOR_PREFIX + code + ('' if copy == 1 else str(copy))


CODE_TRAP = {trap_actor(trap)[len(ACTOR_PREFIX):]: trap
             for trap in [trap_item(i) for i in ALL_TRAPPED] + [trap_item(i, 2) for i in TRAPPED]}
ACTOR_CODE_ITEM = {code: item for item, (code, _) in ALL_TRAPPED.items()}
EXTRA_CODE_ITEM = ACTOR_CODE_ITEM | {
    alias: ACTOR_CODE_ITEM[code]
    for aliases in (EXTRA_SHORT_CODES, STABLE_EXTRA_ALIASES)
    for code, alias in aliases.items()
}


def _extra_actor_trap(actor):
    if not isinstance(actor, str) or not actor.startswith(EXTRA_ACTOR_PREFIX):
        return None
    rest = actor[len(EXTRA_ACTOR_PREFIX):]
    idx_str, sep, code = rest.partition('_')
    if not sep or not idx_str.isascii() or not idx_str.isdigit() or code not in EXTRA_CODE_ITEM:
        return None
    idx = int(idx_str)
    if not (1 <= idx <= MAX_EXTRA_COPIES) or idx_str != str(idx):
        return None
    trap = extra_trap_item(EXTRA_CODE_ITEM[code], idx)
    # Also recognize the stable spelling, without accepting overlength native names.
    full_code = ALL_TRAPPED[EXTRA_CODE_ITEM[code]][0]
    prefix = f'{EXTRA_ACTOR_PREFIX}{idx}_'
    stable_code = full_code if len(prefix) + len(full_code) <= MAX_ACTOR_NAME else (
        STABLE_EXTRA_ALIASES.get(full_code, EXTRA_SHORT_CODES.get(full_code)))
    return trap if actor in (trap_actor(trap), prefix + (stable_code or '')) else None


def is_trap_actor(actor):
    if not isinstance(actor, str) or not actor.startswith(ACTOR_PREFIX):
        return False
    return actor[len(ACTOR_PREFIX):] in CODE_TRAP or _extra_actor_trap(actor) is not None


def actor_trap(actor):
    """Planner name of a trap actor."""
    if not is_trap_actor(actor):
        raise ValueError('Not a trap actor: ' + str(actor))
    stem = actor[len(ACTOR_PREFIX):]
    if stem in CODE_TRAP:
        return CODE_TRAP[stem]
    return _extra_actor_trap(actor)


def next_extra_trap(rng, used_traps: set[str], level: str = 'some') -> str:
    """Pick a deterministic unused extra Ice Trap imitating a random item for ``level``."""
    items = list(ALL_TRAPPED) if level == 'plentiful' else list(TRAPPED)
    available = []
    for item in items:
        for idx in range(1, MAX_EXTRA_COPIES + 1):
            cand = extra_trap_item(item, idx)
            if cand not in used_traps:
                available.append((item, idx, cand))
                break
    if not available:
        raise ValueError('Exhausted extra Ice Trap actors.')
    _, _, chosen = rng.choice(available)
    used_traps.add(chosen)
    return chosen


def model_actor(trap):
    """Native item actor lending the trap its model, pose and name."""
    return ALL_TRAPPED[trapped_item(trap)][1]


def planned_traps(pool, level):
    """Traps of option value ``level`` for ``pool``, most important first.

    Major items need a real copy in the pool; dungeon rewards and songs do not (they
    may stay vanilla)."""
    copies = LEVELS[level]
    majors = [i for i in TRAPPED if i in pool]
    traps = [trap_item(i) for i in majors] if copies else []
    if copies >= 2:
        traps += [trap_item(i) for i in EXTRA_TRAPPED] + [trap_item(i, 2) for i in majors]
    return traps


def sprung_flag(actor):
    return SPRUNG_PREFIX + actor[len(ACTOR_PREFIX):]


EVENT_PREFIX = 'RandoTrap'


def trap_event_name(actor):
    return EVENT_PREFIX + '_' + actor[len(ACTOR_PREFIX):] + '.event.root'


def trap_event_member(actor):
    return 'AI/' + trap_event_name(actor) + '.ainb'


def trap_event_ain(actor):
    return 'Work/AI/Root/Event/' + trap_event_name(actor) + '.ain'
