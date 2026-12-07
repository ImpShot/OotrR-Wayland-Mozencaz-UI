"""Grouped per-dungeon item tracking (Small Keys, Key Rings, Boss Keys, Maps, and Compasses).

Lives in ``oot_rando.tracker`` (Layer 7) so ``patching/key_adapter.py`` and the shipped
``apworld/oot_remake.apworld`` remain untouched by UI/tracker display improvements.
"""
from __future__ import annotations

from oot_rando.catalog.hashing import murmur3
from oot_rando.patching.key_adapter import (
    DUNGEON_FOLDER,
    ENGLISH_DUNGEONS,
    FOLDER_DUNGEON,
    MAP_DUNGEONS,
    RING_DUNGEONS,
    boss_actor,
    compass_actor,
    got_flag,
    map_actor,
    ring_actor,
)

DUNGEON_ORDER = (
    'InsideTheDekuTree', 'DodongoCavern', 'InsideJabuJabuBelly',
    'ForestTemple', 'FireTemple', 'WaterTemple',
    'ShadowTemple', 'SpiritTemple', 'BottomOfTheWell',
    'IceCavern', 'GerudoTrainingGround', 'InsideGanonCastle',
)
DUNGEON_ABBR = {
    'InsideTheDekuTree': 'DT', 'DodongoCavern': 'DC',
    'InsideJabuJabuBelly': 'JB', 'ForestTemple': 'FO',
    'FireTemple': 'FI', 'WaterTemple': 'WA',
    'ShadowTemple': 'SH', 'SpiritTemple': 'SP',
    'BottomOfTheWell': 'BW', 'IceCavern': 'IC',
    'GerudoTrainingGround': 'GTG', 'InsideGanonCastle': 'GC',
}
DUNGEON_LABEL = {
    'InsideTheDekuTree': 'Deku', 'DodongoCavern': 'Dodongo',
    'InsideJabuJabuBelly': 'Jabu', 'BottomOfTheWell': 'Well',
    'ForestTemple': 'Forest', 'FireTemple': 'Fire',
    'WaterTemple': 'Water', 'ShadowTemple': 'Shadow',
    'SpiritTemple': 'Spirit', 'IceCavern': 'Ice',
    'GerudoTrainingGround': 'GTG', 'InsideGanonCastle': 'Ganon',
}
CHILD_DUNGEON_FOLDERS = frozenset((
    'InsideTheDekuTree', 'DodongoCavern', 'InsideJabuJabuBelly', 'BottomOfTheWell',
))


def keyring_gives_boss_key(options) -> bool:
    opts = options if isinstance(options, dict) else {}
    return bool(opts.get('keyring_give_bk') or opts.get('boss_key_rings'))


def _keyring_option_enabled(folder: str, options) -> bool:
    opts = options if isinstance(options, dict) else {}
    kr = opts.get('key_rings')
    if kr is True or str(kr).lower() in ('all', 'true', 'on'):
        return True
    if str(kr).lower() == 'choose':
        chosen = opts.get('key_rings_list')
        if isinstance(chosen, (list, tuple, set, frozenset)):
            ap_name = FOLDER_DUNGEON.get(folder, '')
            en_name = ENGLISH_DUNGEONS.get(folder, '')
            return folder in chosen or ap_name in chosen or en_name in chosen
    if isinstance(kr, (list, tuple, set, frozenset)):
        ap_name = FOLDER_DUNGEON.get(folder, '')
        en_name = ENGLISH_DUNGEONS.get(folder, '')
        return folder in kr or ap_name in kr or en_name in kr
    return False


def _is_trap_name(name: object) -> bool:
    low = str(name or '').strip().lower()
    return bool(
        low
        and (
            low.startswith(('trap:', 'ice trap', 'fake item', 'fake '))
            or low in ('ice trap', 'trap', 'fake item trap')
            or 'ice trap' in low
            or '(trap)' in low
            or 'item_trap_' in low
        )
    )


def dungeon_items(rows, snapshot, options=None, observed_checks=None):
    """Grouped per-dungeon small keys, keyring state, boss key, map, and compass."""
    ints = (snapshot or {}).get('int', {}) or {}
    bools = (snapshot or {}).get('bool', {}) or {}
    opts = options if isinstance(options, dict) else {}
    obs = {
        k: v
        for k, v in (observed_checks or {}).items()
        if not _is_trap_name(k)
    }
    start_mc = opts.get('shuffle_mapcompass') == 'startwith'
    ring_bk = keyring_gives_boss_key(opts)
    by_folder = {}
    for row in rows or ():
        folder = row.get('folder') or DUNGEON_FOLDER.get(str(row.get('dungeon', '')).replace("'", ''))
        if folder:
            by_folder[folder] = row
    folders = [f for f in DUNGEON_ORDER if f in by_folder or f in MAP_DUNGEONS]
    for f in by_folder:
        if f not in folders:
            folders.append(f)
    result = []
    for folder in folders:
        row = by_folder.get(folder) or {}
        ap_name = FOLDER_DUNGEON.get(folder, str(row.get('dungeon', folder)))
        display_name = row.get('dungeon') or ENGLISH_DUNGEONS.get(folder, ap_name)
        small_cfg = row.get('small')
        keyring_enabled = False
        keyring_collected = False
        small_val = None
        if small_cfg:
            total = int(small_cfg.get('total', RING_DUNGEONS.get(folder, 0)) or 0)
            found = max(
                int(ints.get(int(small_cfg['found']), 0) or 0),
                int(ints.get(int(small_cfg['held']), 0) or 0),
            )
            obs_sk = int(obs.get(f'Small Key ({ap_name})', 0) or 0)
            if obs_sk > found:
                found = obs_sk
            ring_hash = small_cfg.get('ring')
            keyring_enabled = bool(ring_hash) or _keyring_option_enabled(folder, opts)
            ring_flag = bool(ring_hash and bools.get(int(ring_hash)))
            ring_actor_got = bool(bools.get(murmur3(got_flag(ring_actor(folder)))))
            ring_obs = int(obs.get(f'Small Key Ring ({ap_name})', 0) or 0) > 0
            keyring_collected = ring_flag or ring_actor_got or ring_obs
            if keyring_collected:
                keyring_enabled = True
            if small_cfg.get('all') or (keyring_enabled and keyring_collected):
                found = max(found, total)
            small_val = (found, max(total, found))
        boss_cfg = row.get('boss')
        boss_val = None
        if boss_cfg:
            boss_got = bool(bools.get(murmur3(got_flag(boss_actor(folder)))))
            boss_obs = int(obs.get(f'Boss Key ({ap_name})', 0) or 0) > 0
            boss_val = bool(
                boss_cfg.get('all')
                or bools.get(int(boss_cfg['hash']))
                or boss_got
                or boss_obs
            )
            if ring_bk and keyring_enabled and keyring_collected:
                boss_val = True
        map_val = None
        compass_val = None
        if folder in MAP_DUNGEONS:
            map_gd = bool(bools.get(murmur3(f'DungeonInfo.{folder}.IsGetMap')))
            map_act = bool(bools.get(murmur3(got_flag(map_actor(folder)))))
            map_obs = int(obs.get(f'Map ({ap_name})', 0) or 0) > 0
            map_val = bool(start_mc or map_gd or map_act or map_obs)
            cmp_gd = bool(bools.get(murmur3(f'DungeonInfo.{folder}.IsGetCompass')))
            cmp_act = bool(bools.get(murmur3(got_flag(compass_actor(folder)))))
            cmp_obs = int(obs.get(f'Compass ({ap_name})', 0) or 0) > 0
            compass_val = bool(start_mc or cmp_gd or cmp_act or cmp_obs)
        small_done = (small_val is None) or (small_val[0] >= small_val[1])
        boss_done = boss_val is not False
        map_done = map_val is not False
        compass_done = compass_val is not False
        result.append({
            'folder': folder,
            'dungeon': display_name,
            'abbr': DUNGEON_ABBR.get(folder, display_name[:2].upper()),
            'label': DUNGEON_LABEL.get(folder, display_name),
            'era': 'child' if folder in CHILD_DUNGEON_FOLDERS else 'adult',
            'small': small_val,
            'small_complete': small_done,
            'keyring_enabled': keyring_enabled,
            'keyring_collected': keyring_collected,
            'boss': boss_val,
            'map': map_val,
            'compass': compass_val,
            'complete': small_done and boss_done and map_done and compass_done,
        })
    return result
