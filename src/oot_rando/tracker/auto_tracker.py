"""Save-driven tracker: observed collection, inventory and spoiler-safe availability."""
from collections import Counter
from datetime import datetime
import json
import os
from pathlib import Path
import threading

from oot_rando.logic.rules import split_age_member
from oot_rando.randomizer.artifact import read_artifact
from oot_rando.tracker.manual_tracker import ManualTracker
from oot_rando.formats.save_file import load_snapshot
from oot_rando.paths import state_dir
from oot_rando.pc_port import KNOWN_EXES, port_exe
from oot_rando.game.remake_world import ZONE_LABELS
from oot_rando.patching.key_adapter import dungeon_keys
from oot_rando.patching.soul_adapter import soul_name


NAND_SAVE = ('nand', 'user', 'save')

BOTTLE_ITEM_NAMES = (
    'Bottle',
    'Bottle with Milk',
    'Bottle with Red Potion',
    'Bottle with Green Potion',
    'Bottle with Blue Potion',
    'Bottle with Fairy',
    'Bottle with Fish',
    'Bottle with Blue Fire',
    'Bottle with Bugs',
    'Bottle with Big Poe',
    'Bottle with Poe',
    'Rutos Letter',
)

RUPEE_INT_HASH = 0xA77921D7  # murmur3('PlayerStatus.CurrentRupee')


def snapshot_rupees(snapshot):
    if not isinstance(snapshot, dict):
        return None
    ints = snapshot.get("int")
    if isinstance(ints, dict) and RUPEE_INT_HASH in ints:
        try:
            return max(0, int(ints[RUPEE_INT_HASH]))
        except (TypeError, ValueError):
            return 0
    return None


from oot_rando.catalog.hashing import murmur3

CURRENT_BANC_STR_HASH = murmur3('Sequence_CurrentBanc')
PLAYER_CURRENT_POS_VEC_HASH = murmur3('PlayerStatus.CurrentPos')

_SONG_STRING_TOKENS = {
    'Song_Lullaby': 'Zeldas Lullaby',
    'Song_Epona': 'Eponas Song',
    'Song_Saria': 'Sarias Song',
    'Song_Sun': 'Suns Song',
    'Song_Time': 'Song of Time',
    'Song_Storms': 'Song of Storms',
    'Song_Minuet': 'Minuet of Forest',
    'Song_Bolero': 'Bolero of Fire',
    'Song_Serenade': 'Serenade of Water',
    'Song_Requiem': 'Requiem of Spirit',
    'Song_Nocturne': 'Nocturne of Shadow',
    'Song_Prelude': 'Prelude of Light',
    'Song_Scarecrow': 'Scarecrows Song',
    'Item_Melody_Lullaby': 'Zeldas Lullaby',
    'Item_Melody_ZeldaLullaby': 'Zeldas Lullaby',
    'Item_Melody_EponaSong': 'Eponas Song',
    'Item_Melody_SariaSong': 'Sarias Song',
    'Item_Melody_SunSong': 'Suns Song',
    'Item_Melody_TimeSong': 'Song of Time',
    'Item_Melody_StormSong': 'Song of Storms',
    'Item_Melody_ForestMinuet': 'Minuet of Forest',
    'Item_Melody_FireBolero': 'Bolero of Fire',
    'Item_Melody_WaterSerenade': 'Serenade of Water',
    'Item_Melody_SpiritRequiem': 'Requiem of Spirit',
    'Item_Melody_ShadowNocturne': 'Nocturne of Shadow',
    'Item_Melody_LightPrelude': 'Prelude of Light',
    'Item_Melody_ScarecrowSong': 'Scarecrows Song',
}

_SONG_ISGET_HASHES = tuple(
    (song_name, murmur3('IsGet.' + actor))
    for song_name, actor in (
        ('Zeldas Lullaby', 'Item_Melody_ZeldaLullaby'),
        ('Eponas Song', 'Item_Melody_EponaSong'),
        ('Sarias Song', 'Item_Melody_SariaSong'),
        ('Suns Song', 'Item_Melody_SunSong'),
        ('Song of Time', 'Item_Melody_TimeSong'),
        ('Song of Storms', 'Item_Melody_StormSong'),
        ('Minuet of Forest', 'Item_Melody_ForestMinuet'),
        ('Bolero of Fire', 'Item_Melody_FireBolero'),
        ('Serenade of Water', 'Item_Melody_WaterSerenade'),
        ('Requiem of Spirit', 'Item_Melody_SpiritRequiem'),
        ('Nocturne of Shadow', 'Item_Melody_ShadowNocturne'),
        ('Prelude of Light', 'Item_Melody_LightPrelude'),
    )
)


def is_trap_check(item_name="", actor="", reward=""):
    """Return True when a check/item/actor represents an Ice Trap or Fake Item trap."""
    for raw in (item_name, reward):
        s = str(raw or "").strip()
        if not s:
            continue
        low = s.lower()
        if (
            low.startswith(("trap:", "ice trap", "fake item", "fake "))
            or low in ("ice trap", "trap", "fake item trap")
            or "ice trap" in low
            or "(trap)" in low
        ):
            return True
    act = str(actor or "").strip()
    if act:
        base = (
            act.removeprefix("Obj_RandoWaterDrop_")
            .removeprefix("Obj_RandoWater_")
            .removeprefix("Obj_RandoDrop_")
            .removeprefix("Obj_RandoOnce_")
            .removeprefix("Obj_Rando_")
            .removeprefix("Shop_RandoOnce_")
            .removeprefix("Shop_Rando_")
        )
        if base.startswith(("Item_Trap_", "RandoTrap")) or base == "Obj_TBox_A_04" or "Item_Trap_" in act:
            return True
    return False


# --- Bottle & PouchData GameData Int resolution helpers ---
POUCH_BOTTLE_INT_HASHES = (
    0xD53CE3A7,  # PouchData.BottleA
    0xFCA29A04,  # PouchData.BottleB
    0x893216A1,  # PouchData.BottleC
    0x5324F9D3,  # PouchData.BottleD
    0xC92B16BE,  # PouchData.BottleE
)
MAX_LIFE_INT_HASH = 0xFBE01DA1      # PlayerStatus.MaxLife (quarter-hearts; 12 = 3 hearts)
HEART_PIECE_INT_HASH = 0x51EC97B3   # PouchData.Obj_Heart_Piece (0..3)
GOLD_TOKEN_INT_HASH = 0x04735978    # PouchData.Item_Token_Gold
ITEM_ALIASES = {
    "Echo Gem": "Stone of Agony",
    "Goggles of Truth": "Lens of Truth",
}
POUCH_ITEM_INT_LEVELS = {
    "Kokiri Sword": ((0xEEB495B9, 1),),
    "Master Sword": ((0xF1C45294, 1),),
    "Biggoron Sword": ((0xB0B3E399, 1),),
    "Deku Shield": ((0x7CA64F23, 1),),
    "Hylian Shield": ((0x08BEFD3A, 1),),
    "Mirror Shield": ((0xF58E0E2F, 1),),
    "Goron Tunic": ((0x21ECBD19, 1),),
    "Zora Tunic": ((0xB816AF94, 1),),
    "Iron Boots": ((0x2BAD189A, 1),),
    "Hover Boots": ((0xC9220366, 1),),
    "Progressive Strength Upgrade": ((0xD1317941, 1), (0x0012B8C0, 2), (0x40AE1183, 3)),
    "Progressive Scale": ((0x1240044B, 1), (0x4AEB140A, 2)),
    "Progressive Wallet": ((0x2D2C874B, 1), (0xAFA4BB52, 2)),
    "Slingshot": ((0x80D34CE9, 1), (0x9A30A9E5, 2), (0x7B9673F5, 3)),
    "Bow": ((0x938D56BF, 1), (0x3BB370E1, 2), (0xD331C7DA, 3)),
    "Bomb Bag": ((0xB0A1BF51, 1), (0xE5FF45AA, 2), (0xBD3CA2C6, 3)),
    "Progressive Hookshot": ((0x8573D2CD, 1), (0x8499EA34, 2)),
    "Boomerang": ((0xA1D76D31, 1),),
    "Megaton Hammer": ((0x1AAFDB66, 1),),
    "Lens of Truth": ((0x49D1C374, 1),),
    "Ocarina": ((0xB7DF60F1, 1), (0x54E2A3D1, 2)),
    "Magic Meter": ((0x5E671D92, 1), (0x5F043856, 2)),
    "Double Defense": ((0x9A826FAB, 1),),
    "Dins Fire": ((0xB796C16D, 1),),
    "Farores Wind": ((0x47F2CA87, 1),),
    "Nayrus Love": ((0xF0828CD0, 1),),
    "Fire Arrows": ((0x5E529AB9, 1), (0xE32AD20F, 1)),
    "Ice Arrows": ((0x40735A8D, 1), (0x667C7BA3, 1)),
    "Light Arrows": ((0xBFB285C8, 1), (0x28298287, 1)),
    "Zeldas Letter": ((0x6BE5C3B0, 1),),
    "Stone of Agony": ((0xF3B14CE2, 1),),
    "Gerudo Membership Card": ((0xFEB4D56B, 1),),
    "Kokiri Emerald": ((0xCBD1E58C, 1),),
    "Goron Ruby": ((0x7D69AD47, 1),),
    "Zora Sapphire": ((0xB8E3BF45, 1),),
    "Forest Medallion": ((0x692D57CB, 1),),
    "Fire Medallion": ((0x5CE254A6, 1),),
    "Water Medallion": ((0x0151A68F, 1),),
    "Spirit Medallion": ((0x0C7A5FD0, 1),),
    "Shadow Medallion": ((0x204D2063, 1),),
    "Light Medallion": ((0x235C7D9A, 1),),
}
_BOTTLE_EQUIP_ENUM_KEYS = (0xBC32CE24, 0xA0029837, 0xA002A3B7, 0x6BEE602D, 0x76F85E6D)
_BOTTLE_EQUIP_ENUM_LEVELS = {
    583476108: 1,    # BottleA
    2894634965: 2,   # BottleB
    2816034321: 3,   # BottleC
    3042895075: 4,   # BottleD
    3637260296: 5,   # BottleE
}


BOMBCHU_STOCK_INT_HASH = 0xD2A9AE2B  # murmur3('Pouch.StockNum.Item_Bombchu')
BOMBCHU_ISGET_HASHES = (
    0x5AB49C8E,  # murmur3('IsGet.Item_Bombchu')
    0xE43374EB,  # murmur3('IsGet.Item_BombchuBundle_Medium')
)
BOMBCHU_ITEMS = (
    'Bombchus',
    'Bombchus (5)',
    'Bombchus (10)',
    'Bombchus (20)',
    'Buy Bombchu (5)',
    'Buy Bombchu (10)',
    'Buy Bombchu (20)',
    'Bombchu Drop',
)


def _enforce_bombchu_bomb_bag_gate(counts, known=None, snapshot=None):
    """In the 2026 remake, Link cannot hold or use Bombchus without a Bomb Bag (pouch capacity = 0)."""
    if int(counts.get('Bomb Bag', 0) or 0) >= 1:
        return
    had_chu_signal = any(item in counts for item in BOMBCHU_ITEMS)
    for item in BOMBCHU_ITEMS:
        counts.pop(item, None)
    if known is not None:
        bools_map = snapshot.get('bool') if isinstance(snapshot, dict) else None
        ints_map = snapshot.get('int') if isinstance(snapshot, dict) else None
        has_chu_flag = (
            had_chu_signal
            or 'Bomb Bag' in known
            or any(item in known for item in BOMBCHU_ITEMS)
            or (isinstance(bools_map, dict) and any(h in bools_map for h in BOMBCHU_ISGET_HASHES))
            or (isinstance(ints_map, dict) and BOMBCHU_STOCK_INT_HASH in ints_map)
        )
        if has_chu_flag:
            known.update(BOMBCHU_ITEMS)


def is_bottle_item_or_actor(item_name="", actor="", reward=""):
    """True when an item/actor/reward represents an actual bottle container (excluding shop refills)."""
    act = str(actor or "").strip()
    if act.startswith("Shop_Bottle_"):
        return False
    ruto_alt = "Ruto" + chr(39) + "s Letter"
    for raw in (item_name, reward):
        plain = str(raw or "").strip()
        if not plain or plain.startswith("Buy "):
            continue
        if plain in BOTTLE_ITEM_NAMES or plain in (ruto_alt, "Bottle with Letter"):
            return True
        if plain.startswith("Remake:"):
            rem = plain.removeprefix("Remake:").strip()
            if rem in BOTTLE_ITEM_NAMES or rem in (ruto_alt, "Bottle with Letter"):
                return True
            if rem.startswith("Item_Bottle") or rem in ("Obj_Bottle_Letter", "Pouch_Bottle"):
                return True
    if act:
        base = act.removeprefix("Obj_Rando_").removeprefix("Obj_RandoWater_").removeprefix("Shop_Rando_")
        if base.startswith("Item_Bottle") or base in ("Obj_Bottle_Letter", "Pouch_Bottle"):
            return True
    return False

def _manifest_starting_source(manifest):
    """Return starting inventory payload from either solo ``manifest['starting']`` or AP ``manifest['archipelago']['starting']``."""
    if not isinstance(manifest, dict):
        return None
    starting = manifest.get("starting")
    if starting is not None:
        return starting
    ap = manifest.get("archipelago")
    if isinstance(ap, dict):
        return ap.get("starting")
    return None


def count_starting_bottles(manifest):
    """Count starting bottle containers declared in seed manifest[starting] or archipelago[starting] (dict or list)."""
    starting = _manifest_starting_source(manifest)
    if isinstance(starting, dict):
        return sum(max(0, int(v or 0)) for k, v in starting.items() if is_bottle_item_or_actor(k))
    if not isinstance(starting, list):
        return 0
    total = 0
    for entry in starting:
        if isinstance(entry, str):
            if is_bottle_item_or_actor(entry):
                total += 1
        elif isinstance(entry, dict):
            if is_bottle_item_or_actor(entry.get("item", ""), entry.get("actor", ""), entry.get("reward", "")):
                total += max(1, int(entry.get("count", 1) or 1))
    return total


_HEART_CONTAINER_TOKENS = frozenset(("Heart Container", "Obj_Heart_Container"))
_HEART_PIECE_TOKENS = frozenset((
    "Piece of Heart",
    "Piece of Heart (Treasure Chest Game)",
    "Obj_Heart_Piece",
    "Obj_GerudoValley_Heart_Piece",
    "Obj_Heart_Piece_Digging_Hole",
    "Obj_Heart_Piece_MiniGame",
    "Pouch_Heart_Piece",
))


def count_starting_hearts(manifest):
    """Return ``(heart_containers, heart_pieces)`` declared in solo or AP seed starting inventory."""
    starting = _manifest_starting_source(manifest)
    containers = 0
    pieces = 0
    if isinstance(starting, dict):
        for k, v in starting.items():
            amt = max(0, int(v or 0))
            if k in _HEART_CONTAINER_TOKENS:
                containers += amt
            elif k in _HEART_PIECE_TOKENS:
                pieces += amt
        return containers, pieces
    if not isinstance(starting, list):
        return 0, 0
    for entry in starting:
        if isinstance(entry, str):
            if entry in _HEART_CONTAINER_TOKENS:
                containers += 1
            elif entry in _HEART_PIECE_TOKENS:
                pieces += 1
        elif isinstance(entry, dict):
            amt = max(1, int(entry.get("count", 1) or 1))
            tokens = (entry.get("item", ""), entry.get("actor", ""), entry.get("reward", ""))
            if any(t in _HEART_CONTAINER_TOKENS for t in tokens if t):
                containers += amt
            elif any(t in _HEART_PIECE_TOKENS for t in tokens if t):
                pieces += amt
    return containers, pieces

def resolve_bottle_count(snapshot, counts, observed_counts=None, max_bottles=5, starting_bottles=0, collected_bottles=None):
    """Compute unified bottle count (0..max_bottles) across PouchData.BottleA..E, starting items, checks, enums, and flags."""
    pouch_slot_count = 0
    ints_map = snapshot.get("int") if isinstance(snapshot, dict) else None
    if isinstance(ints_map, dict):
        pouch_slot_count = sum(1 for h in POUCH_BOTTLE_INT_HASHES if int(ints_map.get(h, 0) or 0) > 0)
    flag_count = int(counts.get("Bottle", 0))
    for alt in BOTTLE_ITEM_NAMES[1:]:
        if counts.get(alt, 0):
            flag_count = max(flag_count, 1)
    if collected_bottles is not None:
        check_count = max(0, int(collected_bottles))
    elif observed_counts:
        check_count = sum(int(observed_counts.get(name, 0)) for name in BOTTLE_ITEM_NAMES if is_bottle_item_or_actor(name))
    else:
        check_count = 0
    acquired = max(0, int(starting_bottles)) + check_count
    enum_min = 0
    enums_map = snapshot.get("enum") if isinstance(snapshot, dict) else None
    if isinstance(enums_map, dict):
        for ek in _BOTTLE_EQUIP_ENUM_KEYS:
            ev = enums_map.get(ek)
            if ev in _BOTTLE_EQUIP_ENUM_LEVELS:
                enum_min = max(enum_min, _BOTTLE_EQUIP_ENUM_LEVELS[ev])
    string_min = 0
    strings_map = snapshot.get("strings") if isinstance(snapshot, dict) else None
    if isinstance(strings_map, dict):
        if any(str(v).startswith("Item_Bottle") for v in strings_map.values() if v):
            string_min = 1
    return min(max_bottles, max(pouch_slot_count, flag_count, acquired, enum_min, string_min))


def apply_pouch_int_items(snapshot, counts, known=None):
    """Overlay PouchData Int item ownership onto counts (and optional known set) without false positives."""
    ints_map = snapshot.get("int") if isinstance(snapshot, dict) else None
    if not isinstance(ints_map, dict) or not ints_map:
        return
    for item_name, pairs in POUCH_ITEM_INT_LEVELS.items():
        if known is not None and any(h in ints_map for h, _lv in pairs):
            known.add(item_name)
        lvl = max((lv for h, lv in pairs if int(ints_map.get(h, 0) or 0) > 0), default=0)
        if lvl > 0:
            counts[item_name] = max(int(counts.get(item_name, 0)), lvl)
    if known is not None and any(h in ints_map for h in POUCH_BOTTLE_INT_HASHES):
        known.add("Bottle")


def normalize_item_aliases(counts, known=None):
    for src_name, canonical in ITEM_ALIASES.items():
        val = int(counts.get(src_name, 0) or 0)
        if val > 0:
            counts[canonical] = max(int(counts.get(canonical, 0) or 0), val)
        if known is not None and src_name in known:
            known.add(canonical)


def _apply_dungeon_keys(counts, known, metadata, snapshot, observed_checks=None):
    from oot_rando.patching.key_adapter import FOLDER_DUNGEON, RING_DUNGEONS, dungeon_keys
    apos = chr(39)
    ring_totals = {FOLDER_DUNGEON[f].replace(apos, ""): n for f, n in RING_DUNGEONS.items()}
    for dungeon, small, boss in dungeon_keys((metadata or {}).get("keys"), snapshot):
        norm = dungeon.replace(apos, "")
        if small is not None:
            sk = f"Small Key ({norm})"
            known.add(sk)
            counts[sk] = max(int(counts.get(sk, 0)), int(small[0]))
        if boss is not None:
            bk = f"Boss Key ({norm})"
            known.add(bk)
            if boss:
                counts[bk] = max(int(counts.get(bk, 0)), 1)
    for item_name, amt in (observed_checks or {}).items():
        if is_trap_check(item_name):
            continue
        if item_name.startswith("Small Key Ring (") and item_name.endswith(")"):
            norm = item_name[len("Small Key Ring ("):-1].replace(apos, "")
            counts[item_name] = max(int(counts.get(item_name, 0)), int(amt))
            sk = f"Small Key ({norm})"
            known.add(sk)
            counts[sk] = max(int(counts.get(sk, 0)), ring_totals.get(norm, int(amt)))

def resolve_snapshot_inventory(
    snapshot,
    metadata,
    manifest=None,
    *,
    automatic_checks=None,
    manual_checked=None,
    tracked_items=None,
):
    """Unified inventory, bottle, rupee, heart, skulltula, and song resolver shared by overlay and party save cards."""
    counts, known = TrackerSession.observed_inventory(snapshot, metadata or {})
    apply_pouch_int_items(snapshot, counts, known)
    from oot_rando.tracker.party_save_data import _apply_string_snapshot_items
    _apply_string_snapshot_items(snapshot, counts)
    strings_map = snapshot.get("strings") if isinstance(snapshot, dict) else None
    if isinstance(strings_map, dict):
        for val in strings_map.values():
            sg = _SONG_STRING_TOKENS.get(str(val))
            if sg:
                counts[sg] = max(int(counts.get(sg, 0)), 1)
    checks_map = (metadata or {}).get("checks") or {}
    if automatic_checks is None:
        automatic = {
            gid for gid, row in checks_map.items()
            if isinstance(row, dict) and row.get("collection") and TrackerSession._collected(row["collection"], snapshot, metadata) is True
        }
    else:
        automatic = set(automatic_checks)
    observed_checks = Counter()
    bottle_checks = 0
    for gid in automatic:
        row = checks_map.get(gid) or {}
        if not isinstance(row, dict):
            continue
        if is_trap_check(row.get("item", ""), row.get("actor", ""), row.get("reward", "")):
            continue
        raw_item = ITEM_ALIASES.get(row.get("item"), row.get("item"))
        if raw_item:
            observed_checks[raw_item] += 1
        if is_bottle_item_or_actor(raw_item or "", row.get("actor", ""), row.get("reward", "")) :
            bottle_checks += 1
    manual_extra = set()
    if isinstance(manual_checked, (set, frozenset, list, dict)):
        for gid in set(manual_checked) - automatic:
            row = checks_map.get(gid) or {}
            if isinstance(row, dict) and not row.get("collection"):
                manual_extra.add(gid)
                if is_bottle_item_or_actor(row.get("item", ""), row.get("actor", ""), row.get("reward", "")) :
                    bottle_checks += 1
    tracked_set = set(tracked_items or ())
    start_hc, start_hp = count_starting_hearts(manifest)
    for item_name, amt in observed_checks.items():
        if item_name in ("Heart Container", "Piece of Heart"):
            continue
        if item_name == "Gold Skulltula Token" or item_name.startswith(("Small Key (", "Small Key Ring (", "Boss Key (")) :
            counts[item_name] = max(int(counts.get(item_name, 0)), amt)
        elif (
            item_name in tracked_set
            or item_name in _SONG_STRING_TOKENS.values()
            or item_name.endswith("Song")
            or "Lullaby" in item_name
            or item_name.startswith(("Minuet ", "Bolero ", "Serenade ", "Requiem ", "Nocturne ", "Prelude "))
        ):
            counts[item_name] = max(int(counts.get(item_name, 0)), amt)
    total_hc = start_hc + int(observed_checks.get("Heart Container", 0))
    total_hp = start_hp + int(observed_checks.get("Piece of Heart", 0))
    if total_hc > 0:
        counts["Heart Container"] = max(int(counts.get("Heart Container", 0)), total_hc)
    if total_hp > 0:
        counts["Piece of Heart"] = max(int(counts.get("Piece of Heart", 0)), total_hp)
    bools_map = snapshot.get("bool") if isinstance(snapshot, dict) else None
    if isinstance(bools_map, dict):
        for song_name, song_hash in _SONG_ISGET_HASHES:
            if song_hash in bools_map:
                known.add(song_name)
                if bools_map.get(song_hash) is True:
                    counts[song_name] = max(int(counts.get(song_name, 0)), 1)
    _apply_dungeon_keys(counts, known, metadata, snapshot, observed_checks)
    b_cnt = resolve_bottle_count(
        snapshot,
        counts,
        observed_checks,
        max_bottles=5,
        starting_bottles=count_starting_bottles(manifest),
        collected_bottles=bottle_checks,
    )
    counts["Bottle"] = b_cnt
    ints_map = snapshot.get("int") if isinstance(snapshot, dict) else None
    if isinstance(ints_map, dict):
        pouch_gs = max(0, int(ints_map.get(GOLD_TOKEN_INT_HASH, 0) or 0))
        if pouch_gs > 0:
            counts["Gold Skulltula Token"] = max(int(counts.get("Gold Skulltula Token", 0)), pouch_gs)
        if GOLD_TOKEN_INT_HASH in ints_map:
            known.add("Gold Skulltula Token")
    check_hearts = 3 + int(counts.get("Heart Container", 0)) + (int(counts.get("Piece of Heart", 0)) // 4)
    max_life_raw = int(ints_map.get(MAX_LIFE_INT_HASH, 0) or 0) if isinstance(ints_map, dict) else 0
    life_hearts = (max_life_raw // 4) if max_life_raw >= 12 else 0
    counts["Hearts"] = max(check_hearts, life_hearts)
    if isinstance(ints_map, dict) and HEART_PIECE_INT_HASH in ints_map:
        try:
            hp_rem = max(0, int(ints_map[HEART_PIECE_INT_HASH])) % 4
        except (TypeError, ValueError):
            hp_rem = 0
        counts["Heart Pieces"] = hp_rem
        known.add("Heart Pieces")
    else:
        counts["Heart Pieces"] = max(0, int(counts.get("Piece of Heart", 0) or 0)) % 4
    rupee_val = snapshot_rupees(snapshot)
    if rupee_val is not None:
        counts["Rupees"] = rupee_val
        known.add("Rupees")
    normalize_item_aliases(counts, known)
    _enforce_bombchu_bomb_bag_gate(counts, known, snapshot)
    return counts, known, len(automatic) + len(manual_extra)


def _clone_snapshot(snapshot):
    if not isinstance(snapshot, dict):
        return snapshot
    out = dict(snapshot)
    for k in ("bool", "bool64", "int", "enum", "strings"):
        if isinstance(out.get(k), dict):
            out[k] = dict(out[k])
    return out


def emulator_save_root(path):
    """NAND save folder of a portable emulator whose mods folder holds ``path``, or None.

    Portable yuzu-family emulators (Ryuchii, Eden...) keep ``load/<title>`` (mods) and
    ``nand/user/save`` side by side in their ``user`` folder."""
    for folder in (Path(path), *Path(path).parents):
        if folder.name.lower() == 'load' and (folder.parent / 'nand').is_dir():
            return folder.parent.joinpath(*NAND_SAVE)
    return None


def port_appdata_names(root):
    """Names of the %APPDATA% folders a PC port may keep its saves in: its exe's, then the known ports'.

    Both spellings are kept (``longshot`` from the exe, ``Longshot`` as the port writes it): they
    are one folder on Windows (find_save_slots merges them) but two on case-sensitive systems."""
    exe = port_exe(root) if root.is_dir() else None
    names = [exe.stem] if exe else []
    for known in KNOWN_EXES:
        name = Path(known).stem.capitalize()
        if name not in names:
            names.append(name)
    return names


def linux_data_home():
    """``$XDG_DATA_HOME``, else ``~/.local/share`` (None on Windows)."""
    if os.name == 'nt':
        return None
    return Path(os.environ.get('XDG_DATA_HOME') or Path.home() / '.local' / 'share')


def macos_app_support():
    """~/Library/Application Support on macOS, else None."""
    import sys
    if sys.platform != 'darwin':
        return None
    return Path.home() / 'Library' / 'Application Support'


def save_roots(hookshot_root=None, mods=None):
    """Save folders of a PC port (``<game>/user/save``, or ``%APPDATA%/<Port>/save`` where Longshot
    moves them on import, renaming the old folder ``save.moved-<date>``; Longshot's Linux build:
    ``~/.local/share/longshot/save``), of a portable emulator holding ``mods`` (its mods folder or
    a seed in it), and of Eden in %APPDATA% (NAND user saves)."""
    roots = []
    appdata = os.environ.get('APPDATA')
    data = linux_data_home()
    if hookshot_root:
        root = Path(hookshot_root)
        if root.name.lower() == 'mods':
            root = root.parent
        roots.append(root / 'user' / 'save')
        roots.append(root / 'user' / 'save-work')
        try:
            from oot_rando import pc_port
            layout = pc_port.longshot_layout_root(root)
            if layout is not None:
                layout_root = layout[0] if isinstance(layout, tuple) else layout
                roots.append(Path(layout_root) / 'user_data' / 'save')
                roots.append(Path(layout_root) / 'user_data' / 'save-work')
        except Exception:
            pass
        if appdata:
            for name in port_appdata_names(root):
                roots.append(Path(appdata) / name / 'save')
                roots.append(Path(appdata) / name / 'save-work')
        if data:
            names = dict.fromkeys(name.lower() for name in port_appdata_names(root))
            for name in names:
                roots.append(data / name / 'save')
                roots.append(data / name / 'save-work')

    if hookshot_root or not mods:
        for std_root in default_port_save_roots():
            roots.append(std_root)

    portable = emulator_save_root(mods) if mods else None
    if portable:
        roots.append(portable)
    if appdata:
        roots.append(Path(appdata) / 'eden' / 'nand' / 'user' / 'save')
    if data:
        roots.append(data / 'eden' / 'nand' / 'user' / 'save')
    unique = []
    for root in roots:
        if root not in unique:
            unique.append(root)
    return unique


def find_save_slots(hookshot_root=None, title=None, mods=None):
    """Every slot_*/progress.sav below the known save folders (any depth)."""
    found = {}
    for save in save_roots(hookshot_root, mods):
        if not save.is_dir():
            continue
        # The emulator NAND holds every game: keep this title's folders only.
        emulator = tuple(part.lower() for part in save.parts[-3:]) == NAND_SAVE
        for path in save.rglob('progress.sav'):
            if not path.parent.name.startswith('slot_'):
                continue
            if emulator and title and title.upper() not in (part.upper() for part in path.parts):
                continue
            found.setdefault(path.resolve(), path)   # one entry when two roots reach the same save
    return sorted(found.values())


# Logic items bought in shops, and the inventory items of the save that prove Link has them.
STAND_INS = ((('Buy Deku Nut (5)', 'Buy Deku Nut (10)'), ('Deku Nuts (5)', 'Deku Nuts (10)', 'Deku Nut Capacity')),
             (('Buy Deku Stick (1)',), ('Deku Stick (1)', 'Deku Stick Capacity')),
             (('Buy Deku Shield',), ('Deku Shield',)))


def newest_save(hookshot_root=None, title=None, mods=None):
    """The progress.sav written most recently across every save and slot."""
    best, best_time = None, None
    for path in find_save_slots(hookshot_root, title, mods):
        try:
            written = path.stat().st_mtime
        except OSError:
            continue
        if best_time is None or written > best_time:
            best, best_time = path, written
    return best


def default_port_save_roots():
    """Standard OS save folders for known PC ports across Windows, Linux, and macOS."""
    roots = []
    names = port_appdata_names(Path("."))
    for env_key in ('APPDATA', 'LOCALAPPDATA'):
        base = os.environ.get(env_key)
        if base:
            for name in names:
                roots.append(Path(base) / name / 'save')
                roots.append(Path(base) / name / 'save-work')
    data = linux_data_home()
    if data:
        all_names = list(dict.fromkeys([n.lower() for n in names] + list(names)))
        for name in all_names:
            roots.append(data / name / 'save')
            roots.append(data / name / 'save-work')
    mac = macos_app_support()
    if mac:
        all_names = list(dict.fromkeys(list(names) + [n.lower() for n in names]))
        for name in all_names:
            roots.append(mac / name / 'save')
            roots.append(mac / name / 'save-work')
    unique = []
    for root in roots:
        if root not in unique:
            unique.append(root)
    return unique

def default_party_save_account(mods=None, save_path=None):
    """Find the canonical save/<account> folder for party creation without inferring from save mtimes."""
    from oot_rando.parties import normalize_save_account_path
    if save_path:
        sp = Path(save_path)
        acct = sp.parent.parent if sp.parent.name.startswith("slot_") else sp
        acct = normalize_save_account_path(acct)
        if acct.name and acct.name.lower() not in {"save", "saves", "save-work", "nand", "mods", "load", "user"}:
            return acct

    mods_p = Path(mods) if mods else None
    hookshot_root = (mods_p.parent if (mods_p and mods_p.name.lower() == "mods") else mods_p)
    search_roots = list(save_roots(hookshot_root, mods_p))
    for r in default_port_save_roots():
        if r not in search_roots:
            search_roots.append(r)

    for root in search_roots:
        if root.name.lower() == "save-work" or not root.is_dir():
            continue
        try:
            for child in sorted(root.iterdir()):
                if child.is_dir() and not child.name.startswith("slot_") and not child.name.startswith("."):
                    return normalize_save_account_path(child)
        except OSError:
            pass

    for root in search_roots:
        if root.name.lower() != "save-work" or not root.is_dir():
            continue
        save_sibling = root.parent / "save"
        try:
            for child in sorted(root.iterdir()):
                if child.is_dir() and not child.name.startswith("slot_") and not child.name.startswith("."):
                    return save_sibling / child.name
                if child.is_file() and child.name.endswith(".lock") and len(child.stem) >= 8:
                    return save_sibling / child.stem
        except OSError:
            pass
    return None


def resolve_party_save_root(recorded_saves, mods=None, fallback_saves=None):
    """Resolve a party save folder across PCs, usernames, and moved/extracted builds."""
    candidates = []
    if recorded_saves:
        rec = Path(recorded_saves)
        candidates.append(rec)
        if rec.name and not rec.name.startswith("slot_"):
            for root in save_roots(mods, mods):
                if root.is_dir():
                    account_cand = root / rec.name
                    if account_cand.is_dir() and any(account_cand.glob("slot_*/progress.sav")):
                        candidates.append(account_cand)
    search_roots = list(save_roots(mods, mods))
    for r in default_port_save_roots():
        if r not in search_roots:
            search_roots.append(r)
    for root in search_roots:
        if not root.is_dir():
            continue
        if any(root.glob("slot_*/progress.sav")):
            candidates.append(root)
        try:
            for child in sorted(root.iterdir()):
                if child.is_dir() and any(child.glob("slot_*/progress.sav")):
                    candidates.append(child)
        except OSError:
            pass
    if fallback_saves:
        candidates.append(Path(fallback_saves))
    def _newest_sav_mtime(folder):
        best = -1.0
        try:
            for sav in folder.rglob("progress.sav"):
                if sav.parent.name.startswith("slot_"):
                    mt = sav.stat().st_mtime
                    if mt > best:
                        best = mt
        except OSError:
            pass
        return best

    populated = []
    seen_res = set()
    for idx, cand in enumerate(candidates):
        if not cand.is_dir():
            continue
        try:
            key = str(cand.resolve())
        except OSError:
            key = str(cand)
        if key in seen_res:
            continue
        seen_res.add(key)
        mt = _newest_sav_mtime(cand)
        if mt >= 0:
            populated.append((mt, -idx, cand))
    if populated:
        populated.sort(key=lambda item: (item[0], item[1]), reverse=True)
        return populated[0][2]
    for cand in candidates:
        if cand.is_dir():
            return cand
    return Path(recorded_saves) if recorded_saves else Path(fallback_saves or ".")


def soul_zones(metadata, counts):
    """Souls of a seed by zone: ``[(zone label, [(soul name, owned)])]``, in map order.

    A family soul is listed in every zone where its enemies appear. Seeds tracked
    before the zones were recorded show their souls under a single group.
    """
    metadata = metadata or {}
    souls = metadata.get('souls')
    if souls is None:
        tracked = sorted({rule['item'] for rule in metadata.get('inventory', []) if rule['item'].startswith('Soul (')})
        souls = [{'item': item, 'zones': ['All zones']} for item in tracked]
    order = list(ZONE_LABELS)
    zones = {}
    for soul in souls:
        for zone in soul['zones'] or ['Other']:
            zones.setdefault(zone, []).append((soul_name(soul['item'], False), bool(counts.get(soul['item']))))
    return [(ZONE_LABELS.get(zone, zone), sorted(entries))
            for zone, entries in sorted(zones.items(), key=lambda z: (order.index(z[0]) if z[0] in order else -1, z[0]))]


ADULT_GEAR = ('Master', 'Biggoron', 'Giant', 'Mirror')     # only adult Link holds these
CHILD_GEAR = ('Kokiri', 'Deku')                            # only young Link holds these


def played_age(snapshot):
    """Link's age in a save or in the live game: the game's ``Sequence_IsChildhood`` flag, else
    the sword and shield he holds (PlayerStatus.EquipWeapon / EquipShield) or, failing those,
    the ones kept for the other age (AnotherEraEquip…).
    'child', 'adult' or None (the save does not tell)."""
    from oot_rando.catalog.hashing import murmur3
    childhood = ((snapshot or {}).get('bool') or {}).get(murmur3('Sequence_IsChildhood'))
    if childhood is not None:                 # the game's own flag: live from memory, or saved
        return 'child' if childhood else 'adult'
    strings = (snapshot or {}).get('strings') or {}

    def age_of(*names):
        for name in names:
            value = strings.get(murmur3(name)) or ''
            if any(word in value for word in ADULT_GEAR):
                return 'adult'
            if any(word in value for word in CHILD_GEAR):
                return 'child'
        return None
    held = age_of('PlayerStatus.EquipWeapon', 'PlayerStatus.EquipShield')
    if held:
        return held
    other = age_of('PlayerStatus.AnotherEraEquipWeapon', 'PlayerStatus.AnotherEraEquipShield')
    return {'adult': 'child', 'child': 'adult'}.get(other)


def played_map(snapshot):
    """The map Link is on in a save (``Sequence_CurrentBanc``: "KokiriForest_Child",
    "InsideTheDekuTree"…), its folder and file suffixes taken off; None if the save does not say."""
    import re
    from oot_rando.catalog.hashing import murmur3
    value = ((snapshot or {}).get('strings') or {}).get(murmur3('Sequence_CurrentBanc')) or ''
    name = re.sub(r'(?:_(?:Static|Dynamic))?(?:\..*)?$', '', value.replace('\\', '/').rsplit('/', 1)[-1])
    return name or None


class TrackerSession:
    """A session observes one selected save; rollbacks replace its automatic state."""
    def __init__(self, directory, slot, save_path='', live=None, manual_directory=None):
        self.directory = Path(directory)
        self.live, self.live_status = live, ''   # live_memory.LiveGameData, optional
        self.live_bool64 = False
        self.live_connected = False
        self.manifest, catalogue = read_artifact(directory)
        self.seed_id, self.slot = self.manifest['seed_id'], slot
        self.checks = catalogue['checks']
        self.save_path = '' if save_path is None else str(save_path)
        self.manual = ManualTracker(manual_directory if manual_directory is not None else state_dir() / 'tracker',
                                    self.seed_id, slot, [c['id'] for c in self.checks])
        self.metadata = None
        if self.manifest.get('tracking'):
            self.metadata = json.loads((self.directory / 'tracking.json').read_text(encoding='utf-8'))
            self.metadata['_known64'] = set(self.metadata.get('known_bool64', []))
        self._lock = threading.RLock()
        self._automatic, self._access = set(), {}
        self._soul_reasons = {}
        self.twins = {}                  # remake check id -> its logic row's id (tracker/check_twins)
        self.game_age = None             # 'child' or 'adult' in the latest save read, None until known
        self.game_map = None             # the map Link is on in the latest save read (Sequence_CurrentBanc)
        self._inventory = (Counter(), set())
        self._keys = dungeon_keys((self.metadata or {}).get('keys'), None)   # 0 found until a save is read
        self._fingerprint = None
        self._last_snapshot = None
        self._logic, self._logic_error, self._fixed, self._earned = None, '', {}, frozenset()
        self._observed, self._goal = False, False
        self._link = 'none'   # see ``link``
        self._source_path = ''
        self._good_summary = None
        self._summary = {'status': 'Choose a save to enable automatic tracking.',
                         'updated_at': '', 'automatic': 0, 'available': 0, 'blocked': 0,
                         'unknown': len(self.checks)}

    @property
    def link(self):
        """How the save relates to the seed at the latest read: 'linked' (a save of this seed),
        'other' (a save of another seed or of the vanilla game) or 'none' (no save read yet)."""
        with self._lock:
            return self._link

    @property
    def goal_reached(self):
        """Archipelago goal flag seen true (save or running game) for this save."""
        with self._lock:
            return self._goal

    @property
    def completed(self):
        with self._lock:
            return self._automatic | self.manual.completed

    def set_completed(self, ident, value):
        with self._lock:
            self.manual.set_completed(ident, value)

    def set_note(self, ident, item):
        """Note the item seen at a check (map tracker); empty text clears it."""
        with self._lock:
            self.manual.set_note(ident, item)

    def notes(self):
        with self._lock:
            return dict(self.manual.notes)

    def check_state(self, ident):
        with self._lock:
            automatic = ident in self._automatic
            completed = automatic or ident in self.manual.completed
            row = (self.metadata or {}).get('checks', {}).get(ident, {})
            # A manually checked row is not evidence that the planned reward was obtained.
            reward = row.get('reward', '') if automatic else ''
            # No saved flag to read (an NPC gift, a shop refill, a source left in place
            # that keeps no flag): only a manual tick completes the row.
            untracked = self.metadata is not None and not row.get('collection')
            access = self._access.get(ident, 'unknown')
            if ident in self.twins:                  # the logic row of the same place decides
                access = self._access.get(self.twins[ident], access)
            return {'completed': completed, 'access': access,
                    'reward': reward, 'source': 'save' if automatic else (
                        'manual' if completed else ''), 'observed': automatic,
                    'untracked': untracked, 'missing_souls': tuple(self._soul_reasons.get(ident, ()))}

    def add_collections(self, refs):
        """Save flags found after the seed was made ({check id: {'type', 'hash'}}), for checks
        that had none (Gold Skulltulas named in the Map Tracker's pin editor)."""
        with self._lock:
            rows = (self.metadata or {}).get('checks', {})
            for ident, ref in refs.items():
                if ident in rows and not rows[ident].get('collection'):
                    rows[ident]['collection'] = ref
            self._fingerprint = None
        self._last_snapshot = None             # read the save again with them

    def _get_logic(self):
        if self._logic is not None or self._logic_error:
            return self._logic
        graph = self.metadata.get('logic')
        if not graph:
            return None
        try:
            from oot_rando.logic.rules import Logic
            from oot_rando.logic.world import World
            data = World()
            if data.fingerprint() != self.metadata.get('logic_world_sha256'):
                raise ValueError('Seed generated with another logic version: regenerate it '
                                 'to filter accessibility.')
            exits = {(a, b): set(items) for a, b, items in graph['exits']}
            self._logic = Logic(data, graph['settings'], exits, graph['locations'])
            self._logic.virtual = graph['virtual']
            self._fixed = self.fixed_items(data, self._logic, checks_meta=(self.metadata or {}).get('checks'))
            self._earned = self.earned_items(data, self._fixed)
        except (OSError, ValueError, KeyError, ImportError) as error:
            self._logic_error = str(error)
        return self._logic

    def logic_ages(self):
        """{check id: {'child', 'adult'}}: the ages the logic lets get each check, with every item
        (one sweep, kept for the seed). The map uses it for checks on maps both ages share (a
        dungeon): the age switch then shows a check only for the ages that can get it. Remake
        events count by their own rule; souls never decide an age. {} without logic."""
        cached = getattr(self, '_logic_ages', None)
        if cached is not None:
            return cached
        result = {}
        logic = self._get_logic()
        if logic is not None:
            try:
                result = self._compute_logic_ages(logic)
            except Exception:                       # noqa: BLE001 - no ages: the map shows both
                result = {}
        self._logic_ages = result
        return result

    def _compute_logic_ages(self, logic):
        from oot_rando.logic.rules import age_member
        graph = (self.metadata or {}).get('logic') or {}
        souls = ({item for _, _, items in graph.get('exits', ()) for item in items}
                 | {item for items in (graph.get('locations') or {}).values() for item in items}
                 | {item for members in logic.virtual.values() for m in members if m.startswith('Souls|')
                    for item in m.split('|')[1:]})
        everything = {item: 9 for item in set(logic.data.item_table) | set(logic.referenced) | souls}
        everything['Gold Skulltula Token'] = 100
        placements = {location: None for location in logic.location_names()}
        placements.update({location: None for location in logic.virtual})
        placements.update(self._fixed or {})
        state, _, _ = logic.sweep(placements, logic.new_state(everything))
        events = {}
        for region_name, region in logic.regions.items():
            for event, rule in region['events']:
                for age in ('child', 'adult'):
                    if region_name in state.reached[age] and rule(state, state.counts, age):
                        events.setdefault(event, set()).add(age)

        def member_ok(member, age):
            if member.startswith('Souls|'):
                return True
            only, location = split_age_member(member)
            return (not only or only == age) and logic.accessible(state, age_member(age, location))
        result = {}
        for gid, row in (self.metadata or {}).get('checks', {}).items():
            location = self.logic_location(gid, row)
            if not location:
                continue
            members = logic.virtual.get(location)
            if members is None:
                ages = {age for age in ('child', 'adult') if logic.accessible(state, age_member(age, location))}
            else:
                others = [m for m in members if not m.startswith('Souls|')]
                if not others:                       # a remake event: its own rule's ages
                    named = [m.split('|', 1)[1] for m in members if not m.startswith('Souls|Soul (')]
                    if not named:
                        continue
                    ages = set.intersection(*(events.get(name, set()) for name in named))
                elif row.get('logic') in ('area', 'group'):
                    aged = [m for m in others if split_age_member(m)[0]] or others
                    ages = {age for age in ('child', 'adult') if any(member_ok(m, age) for m in aged)}
                else:
                    ages = {age for age in ('child', 'adult') if all(member_ok(m, age) for m in others)}
            if ages:
                result[gid] = ages
        return result

    def inventory(self):
        """Observed inventory: ({item: level}, items readable in the save, items the seed tracks)."""
        with self._lock:
            counts, known = self._inventory
            tracked = {rule['item'] for rule in (self.metadata or {}).get('inventory', [])}
            tracked |= (set(known) & set(POUCH_ITEM_INT_LEVELS.keys()))
            return dict(counts), set(known), tracked

    def keys(self):
        """``[(dungeon, (found, total) or None, boss key or None)]`` at the latest read."""
        with self._lock:
            return list(self._keys)

    def souls(self):
        """Souls of the seed by zone, with whether each one is owned (see :func:`soul_zones`)."""
        counts, _, _ = self.inventory()
        return soul_zones(self.metadata, counts)

    @staticmethod
    def observed_inventory(snapshot, metadata):
        counts, known = Counter(), set()
        for rule in metadata.get('inventory', []):
            key, item = int(rule['hash']), rule['item']
            if is_trap_check(item):
                continue
            if key in snapshot['bool']:
                known.add(item)
                if snapshot['bool'][key]:
                    counts[item] = max(counts[item], rule.get('count', 1))
            elif snapshot['bool'] and item.startswith('Soul ('):
                known.add(item)         # a save read without the soul's flag: not found yet (01/12)
        _enforce_bombchu_bomb_bag_gate(counts, known, snapshot)
        return counts, known

    # Locations whose item never moves with these settings, given to the logic as the N64
    # randomizer does: the shops' own wares, enemy drops (Deku Sticks, Nuts…) and the story
    # events (the Master Sword pedestal's "Time Travel", Ruto's letter delivered to King Zora,
    # Pierre's Scarecrow Song, the Bombchu Bowling bombchus). Left empty, the logic can never
    # prove a shield bought, a stick from a Deku Baba, adult Link or the way past King Zora, and
    # every check behind them shows "logic unknown".
    FIXED_TYPES = ('Shop', 'Drop', 'Event')
    FIXED_LOCATIONS = ('Master Sword Pedestal',)

    @classmethod
    def fixed_items(cls, data, logic, unshuffled_ids=None, checks_meta=None, options=None, active_ring_sk=None):
        """{location: vanilla item} for those locations, leaving out every one that a shuffled check
        of this seed stands for (including age-prefixed Child|/Adult| virtual members)."""
        if isinstance(unshuffled_ids, dict) and checks_meta is None:
            checks_meta = unshuffled_ids
            unshuffled_ids = None
        virtual = logic.virtual or {}
        unshuffled_set = set(unshuffled_ids) if unshuffled_ids is not None else None
        shuffled = set()
        for vkey, names in virtual.items():
            if vkey.startswith('Remake|'):
                gid = vkey[len('Remake|'):]
                if unshuffled_set is not None and gid in unshuffled_set:
                    continue
                if isinstance(checks_meta, dict) and (checks_meta.get(gid) or {}).get('logic') == 'area':
                    continue
            for name in names:
                if not str(name).startswith('Souls|'):
                    shuffled.add(split_age_member(str(name))[1])
        shops_mapped = any(
            '#shop#' in key and any(split_age_member(str(m))[1].startswith('Region|') for m in vals)
            for key, vals in virtual.items()
        )
        fixed = {}
        for location in logic.location_names():
            if location in shuffled:
                continue
            kind = data.location_type(location)
            if kind == 'Shop' and shops_mapped:
                continue
            if kind in cls.FIXED_TYPES or location in cls.FIXED_LOCATIONS:
                item = data.vanilla_item(location)
                if item:
                    fixed[location] = item
        for gid, row in (checks_meta or {}).items():
            if not isinstance(row, dict):
                continue
            location, item = row.get('location'), row.get('item') or ''
            if ('#shop#' in gid and location in virtual and item.startswith('Buy ')
                    and not (row.get('actor') or '').startswith('Shop_Rando')):
                fixed[location] = item
        if unshuffled_set and isinstance(checks_meta, dict):
            opts = options or {}
            skip_castle = bool(opts.get('skip_child_zelda'))
            castle_gifts = frozenset(('HC Malon Egg', 'HC Zeldas Letter', 'Song from Impa'))
            ring_sk = set(active_ring_sk or ())
            valid_locs = set(logic.location_names()) | set(logic.virtual or {})
            for gid in unshuffled_set:
                row = checks_meta.get(gid)
                if not isinstance(row, dict):
                    continue
                uloc = cls.logic_location(gid, row)
                if not uloc or uloc not in valid_locs or uloc in fixed:
                    continue
                if skip_castle:
                    if uloc in castle_gifts:
                        continue
                    members = (logic.virtual or {}).get(uloc, ())
                    if any(split_age_member(str(m))[1] in castle_gifts for m in members if not str(m).startswith('Souls|')):
                        continue
                item = (data.vanilla_item(uloc) or '') if gid.startswith('ap#') else str(row.get('item') or '')
                if not item or item.startswith('Remake:') or item in ring_sk:
                    continue
                fixed[uloc] = item
        return fixed

    @staticmethod
    def saved_counts(snapshot, metadata, referenced, counts, known):
        """Keys and tokens as the save counts them, as exact amounts: the logic then knows that
        a check needing one more key or token is blocked (red), not "logic unknown" (yellow).
        Small keys = found in the dungeon (DungeonInfo.<dungeon>.SmallKeyTotalNum, or all with
        a key ring or keys removed), boss key = IsGetBossKey, tokens = their pouch count. Only
        what the save really holds is counted; the rest stays unknown."""
        ints = (snapshot or {}).get('int', {})
        rows = metadata.get('keys') or []
        for row, (dungeon, small, boss) in zip(rows, dungeon_keys(rows, snapshot)):
            name = dungeon.replace("'", '')
            if small and row.get('small') and int(row['small']['found']) in ints:
                item = f'Small Key ({name})'
                if item in referenced:
                    counts[item] = max(counts[item], small[0])
                    known.add(item)
            if boss is not None and row.get('boss') and (row['boss'].get('all') or int(row['boss']['hash']) in (snapshot or {}).get('bool', {})):
                item = f'Boss Key ({name})'
                if item in referenced:
                    counts[item] = max(counts[item], 1 if boss else 0)
                    known.add(item)
        for rule in metadata.get('counters') or ():
            key = int(rule['hash'])
            if key in ints:
                counts[rule['item']] = max(counts[rule['item']], int(ints[key] or 0))
                known.add(rule['item'])
            elif ints:          # a save read, without the number: the game writes it at the first one
                counts[rule['item']] = max(counts[rule['item']], 0)
                known.add(rule['item'])

    @staticmethod
    def stand_ins(counts, known, referenced):
        """Deku Nuts, Deku Sticks and the Deku Shield as the logic names them: bought in a shop
        ("Buy Deku Nut (5)"…). With the shops' shelves shuffled the logic can never prove a
        purchase, so a check that only these open showed "logic unknown". The save's own flags
        say whether Link ever got them: got one, the logic has it; the flags read and none got,
        it has none (the check is blocked, red) unless the logic earns it another way."""
        for buys, held in STAND_INS:
            if not any(b in referenced for b in buys):
                continue
            if any(counts.get(item) for item in held):
                for buy in buys:
                    counts[buy] = max(counts[buy], 1)
                    known.add(buy)
            elif any(item in known for item in held):
                known.update(buys)

    @staticmethod
    def earned_items(data, fixed):
        """What the logic earns by itself as it goes: the story events of its regions ("Showed
        Mido Sword & Shield", "Deku Tree Clear", "Drain Well"…) and the fixed items above. They
        are never assumed as unknowns: the logic proves them from what the player has, so a
        check behind one that is not earned yet shows blocked, not "logic unknown"."""
        events = {name for region in data.regions for name in region.get('events', {})}
        # The remake's own events too (remake.json: "GC Lower Ledge Chests", "DMC Lower Grotto
        # Chest"…): a chest behind one that is not earned yet is blocked (red), not unknown.
        events |= {name for names in (getattr(data, 'remake', {}) or {}).get('events', {}).values() for name in names}
        return frozenset(events | set(fixed.values()))

    def _availability(self, snapshot, metadata):
        self._soul_reasons = {}
        logic = self._get_logic()
        if logic is None:
            return {}
        counts, known = self.observed_inventory(snapshot, metadata)
        # Observed, completed sources can confirm cumulative counts (e.g. keys already spent).
        # They must never add rewards from unchecked locations.
        observed_counts = Counter()
        for gid, row in metadata['checks'].items():
            ref = row.get('collection')
            if ref and self._collected(ref, snapshot, metadata) is True and row.get('item'):
                observed_counts[row['item']] += 1
        mf = getattr(self, "manifest", None)
        start_hc, start_hp = count_starting_hearts(mf)
        for item, amount in observed_counts.items():
            if item in ('Heart Container', 'Piece of Heart'):
                continue
            if item.startswith(('Small Key (', 'Small Key Ring (', 'Boss Key (')) or item == 'Gold Skulltula Token':
                counts[item] = max(counts[item], amount)
        total_hc = start_hc + int(observed_counts.get('Heart Container', 0)) + int(
            observed_counts.get('Piece of Heart (Treasure Chest Game)', 0) and 0
        )
        total_hp = (
            start_hp
            + int(observed_counts.get('Piece of Heart', 0))
            + int(observed_counts.get('Piece of Heart (Treasure Chest Game)', 0))
        )
        if total_hc > 0:
            counts['Heart Container'] = max(counts['Heart Container'], total_hc)
        if total_hp > 0:
            counts['Piece of Heart'] = max(counts['Piece of Heart'], total_hp)
        self.saved_counts(snapshot, metadata, logic.referenced, counts, known)
        _apply_dungeon_keys(counts, known, metadata, snapshot, observed_counts)
        apply_pouch_int_items(snapshot, counts, known)
        ints_map = snapshot.get("int") if isinstance(snapshot, dict) else None
        if isinstance(ints_map, dict):
            pouch_gs = max(0, int(ints_map.get(GOLD_TOKEN_INT_HASH, 0) or 0))
            if pouch_gs > 0:
                counts["Gold Skulltula Token"] = max(counts["Gold Skulltula Token"], pouch_gs)
            max_life_raw = int(ints_map.get(MAX_LIFE_INT_HASH, 0) or 0)
            if max_life_raw >= 12:
                known.add('Heart Container')
                known.add('Piece of Heart')
                known.add('Piece of Heart (Treasure Chest Game)')
                ram_extra_hearts = max(0, (max_life_raw - 12) // 4)
                modeled_extra = int(counts.get('Heart Container', 0)) + (
                    (int(counts.get('Piece of Heart', 0)) + int(counts.get('Piece of Heart (Treasure Chest Game)', 0))) // 4
                )
                if ram_extra_hearts > modeled_extra:
                    counts['Heart Container'] = int(counts.get('Heart Container', 0)) + (ram_extra_hearts - modeled_extra)
        b_cnt = resolve_bottle_count(
            snapshot, counts, observed_counts, starting_bottles=count_starting_bottles(mf)
        )
        if b_cnt > 0:
            counts["Bottle"] = max(counts["Bottle"], b_cnt)
        normalize_item_aliases(counts, known)
        _enforce_bombchu_bomb_bag_gate(counts, known, snapshot)
        self.stand_ins(counts, known, logic.referenced)
        placements = {location: None for location in logic.location_names()}
        placements.update({location: None for location in logic.virtual})
        placements.update(self._fixed)
        state, available, _ = logic.sweep(placements, logic.new_state(dict(counts)))
        # Missing counters/flags are uncertainty, not proof that a check is blocked.
        optimistic = dict(counts)
        for item in logic.referenced - known - self._earned:
            optimistic[item] = max(99, optimistic.get(item, 0))
        best, possible, _ = logic.sweep(placements, logic.new_state(optimistic))
        result = {}
        known_locations = set(placements)
        for gid, row in metadata['checks'].items():
            location = self.logic_location(gid, row)
            if location not in known_locations:
                result[gid] = 'unknown'
            elif location in available:
                result[gid] = 'available'
            elif row.get('logic') == 'area':
                # An area-wide source is proven only when its whole area is. When
                # part of the area is reachable now, the source may be: "partial".
                if self._partly_reachable(logic, state, location):
                    result[gid] = 'partial'
                elif not self._partly_reachable(logic, best, location):
                    result[gid] = 'blocked'
                else:
                    result[gid] = 'unknown'
            elif location not in possible:
                result[gid] = 'blocked'
            else:
                result[gid] = 'unknown'
        self._soul_reasons = self._missing_souls(logic, placements, counts, known, metadata, result)
        return result

    def _missing_souls(self, logic, placements, counts, known, metadata, access):
        """Check id → souls (items) still missing for a check the souls alone would open.

        Only checks reachable with the current inventory plus every missing soul are
        explained; a soul is named when that check stays closed without it. Cached by
        inventory: the result only depends on the counts.
        """
        souls = sorted({s['item'] for s in metadata.get('souls') or []}
                       | {i for i in logic.referenced if i.startswith('Soul (')})
        missing = [s for s in souls if not counts.get(s) and (s in known or not known)]
        if not missing:
            return {}
        key = (tuple(sorted(counts.items())), tuple(missing))
        cached = getattr(self, '_soul_cache', None)
        if cached and cached[0] == key:
            return cached[1]
        candidates = {gid: self.logic_location(gid, metadata['checks'][gid])
                      for gid, value in access.items() if value != 'available'}
        candidates = {gid: loc for gid, loc in candidates.items() if loc in placements}
        reasons = {}
        if candidates:
            def reachable(extra):
                with_souls = Counter(counts)
                with_souls.update({s: 1 for s in extra})
                return logic.sweep(placements, logic.new_state(dict(with_souls)))[1]
            opened = reachable(missing)
            candidates = {gid: loc for gid, loc in candidates.items() if loc in opened}
            for soul in missing if candidates else ():
                still = reachable([s for s in missing if s != soul])
                for gid, loc in candidates.items():
                    if loc not in still:
                        reasons.setdefault(gid, []).append(soul)
        self._soul_cache = (key, reasons)
        return reasons

    @staticmethod
    def _partly_reachable(logic, state, location):
        members = logic.virtual.get(location, [])
        guards = [m for m in members if m.startswith('Souls|')]
        others = [m for m in members if not m.startswith('Souls|')]
        # A source of one age's maps: only the part of the area done at that age counts.
        aged = [m for m in others if split_age_member(m)[0]]
        return (all(logic.accessible(state, g) for g in guards)
                and any(logic.accessible(state, m) for m in aged or others))

    @staticmethod
    def logic_location(gid, row):
        """Logic node answering 'can I do this check?'.

        Remake sources use their virtual location (exact, group or area-wide
        prudent conjunction); untouched AP checks use their AP name directly.
        """
        if gid.startswith('ap#'):
            return gid[3:]
        if row.get('logic') in ('exact', 'group', 'area'):
            return row.get('location')
        return None

    @staticmethod
    def _collected(ref, snapshot, metadata):
        key = int(ref['hash'])
        if ref['type'] == 'bool64':
            if not snapshot.get('bool64_complete') or str(key) not in metadata.get('_known64', metadata.get('known_bool64', [])):
                return None
            return bool(snapshot['bool64'].get(key, False))
        if ref['type'] == 'bool':
            return snapshot['bool'].get(key)
        return None

    def tracked_items(self):
        return {r["item"] for r in (self.metadata or {}).get("inventory", []) if isinstance(r, dict) and r.get("item")}

    def _live_only_snapshot(self, marker):
        """Build a snapshot directly from live memory when no matching progress.sav is on disk yet."""
        from oot_rando.tracker.live_memory import LiveUnavailable
        if self.live is None or not marker:
            return None, None
        try:
            live = self.live.snapshot()
        except LiveUnavailable as error:
            self.live_status = str(error)
            return None, None
        if live["bool"].get(int(marker)) is not True:
            self.live_status = "the running game is not this seed" + chr(39) + "s"
            return None, None
        self.live_connected = True
        self.live_bool64 = bool(live.get("bool64_complete", False))
        self.live_status = ""
        import time
        snap = {
            "bool": dict(live["bool"]),
            "bool64": dict(live.get("bool64") or {}),
            "bool64_complete": self.live_bool64,
            "int": dict(live.get("int") or {}),
            "enum": dict(live.get("enum") or {}),
            "strings": {},
            "sha256": live["sha256"],
            "mtime_ns": int(time.time() * 1e9),
        }
        if isinstance(live.get("hos_game"), dict):
            hos_g = live["hos_game"]
            snap["hos_game"] = dict(hos_g)
            if not snap["strings"].get(CURRENT_BANC_STR_HASH) and hos_g.get("map"):
                snap["strings"][CURRENT_BANC_STR_HASH] = str(hos_g["map"])
            if isinstance(hos_g.get("pos"), (list, tuple)) and len(hos_g["pos"]) == 3:
                snap.setdefault("vectors", {})[PLAYER_CURRENT_POS_VEC_HASH] = tuple(float(x) for x in hos_g["pos"])
        return snap, live["sha256"]

    def _manual_checked_ids(self):
        manual_obj = getattr(self, "manual", None)
        if manual_obj is None:
            return set()
        raw_manual = getattr(manual_obj, "checked", None)
        if callable(raw_manual):
            try:
                raw_manual = raw_manual()
            except Exception:
                raw_manual = None
        if isinstance(raw_manual, (set, frozenset, list, dict)):
            return set(raw_manual)
        return set()

    def party_card_summary(self):
        """Return a PartySaveCardWidget-compatible summary dict mirroring current tracker state."""
        from oot_rando.tracker.party_save_data import build_party_summary_from_counts
        tracked = self.tracked_items()
        with self._lock:
            counts, known = Counter(self._inventory[0]), set(self._inventory[1])
            auto_done = set(self._automatic)
            slot_name = getattr(self, "_last_slot_name", "Live") or "Live"
            mtime_ns = int(getattr(self, "_last_mtime_ns", 0) or 0)
            observed = bool(self._observed)
        manual_extra = {gid for gid in (self._manual_checked_ids() - auto_done) if gid in ((self.metadata or {}).get("checks") or {})}
        total = len((self.metadata or {}).get("checks") or {})
        return build_party_summary_from_counts(
            counts,
            known,
            tracked,
            done=len(auto_done) + len(manual_extra),
            total=total,
            slot=slot_name,
            saved_mtime_ns=mtime_ns,
            started=observed,
            base_save_mtime_ns=mtime_ns,
            live_active=bool(getattr(self, "live_connected", False)),
        )

    def refresh(self):
        """Called off the UI thread. Invalid reads retain the last good display."""
        path = str(self.save_path).strip()
        self.live_connected = False
        if not self.metadata:
            return self._failure('This old seed has no tracking data. Generate a new seed.')
        marker = self.metadata.get('seed_marker')
        live_digest, self.live_status = None, ''
        retained_end_of_run = False
        try:
            if not path:
                snapshot, live_digest = self._live_only_snapshot(marker)
                if snapshot is None:
                    prev_lo = getattr(self, "_last_live_only", None)
                    if prev_lo and marker and prev_lo[0] == int(marker):
                        snapshot = _clone_snapshot(prev_lo[1])
                        retained_end_of_run = True
                        token = ("live-only", snapshot["sha256"], "retained")
                    else:
                        with self._lock:
                            self._link = 'none'
                        return self._failure('Choose the progress.sav file of the game to track.')
                else:
                    self._last_live_only = (int(marker), _clone_snapshot(snapshot), live_digest)
                    token = ("live-only", snapshot["sha256"], live_digest)
                resolved_path = ""
            else:
                missing_disk_save = False
                try:
                    snapshot = load_snapshot(path)
                except FileNotFoundError:
                    if self.live is None:
                        raise
                    snapshot = {'bool': {}}
                    missing_disk_save = True
                if not marker or snapshot['bool'].get(int(marker)) is not True:
                    live_snap, live_digest = self._live_only_snapshot(marker)
                    if live_snap is None:
                        if missing_disk_save:
                            raise FileNotFoundError(path)
                        with self._lock:
                            self._link = 'other'
                        return self._failure('This save is not linked to this seed. Start a new game with this seed.', reset=True)
                    snapshot = live_snap
                    self._last_live_only = (int(marker), _clone_snapshot(snapshot), live_digest)
                    resolved_path = ""
                    token = ("live-only", snapshot["sha256"], live_digest)
                else:
                    resolved_path = str(Path(path).resolve())
                    disk_sha = snapshot["sha256"]
                    if self.live is not None:
                        live_digest = self._merge_live(snapshot, int(marker))
                    if live_digest:
                        self._last_live_run = (resolved_path, disk_sha, _clone_snapshot(snapshot), live_digest)
                        token = (resolved_path, disk_sha, live_digest)
                    else:
                        prev_run = getattr(self, "_last_live_run", None)
                        if prev_run and prev_run[0] == resolved_path and prev_run[1] == disk_sha:
                            snapshot = _clone_snapshot(prev_run[2])
                            retained_end_of_run = True
                            token = (resolved_path, disk_sha, ("retained", prev_run[3]))
                        else:
                            self._last_live_run = None
                            token = (resolved_path, disk_sha, None)
            manual_ids = self._manual_checked_ids()
            full_token = (token, tuple(sorted(manual_ids)))
            if full_token == self._fingerprint:
                if self._good_summary:
                    self._summary = dict(self._good_summary)
                return dict(self._summary)
            automatic = {gid for gid, row in self.metadata['checks'].items()
                         if row.get('collection') and self._collected(row['collection'], snapshot, self.metadata) is True}
            goal_key = self.metadata.get('goal_marker')
            goal = bool(goal_key) and snapshot['bool'].get(int(goal_key)) is True
            access = self._availability(snapshot, self.metadata)
            inv_counts, inv_known, _done_total = resolve_snapshot_inventory(
                snapshot,
                self.metadata,
                self.manifest,
                automatic_checks=automatic,
                manual_checked=manual_ids,
                tracked_items=self.tracked_items(),
            )
            inventory = (inv_counts, inv_known)
            from oot_rando.patching.key_adapter import dungeon_keys
            keys = dungeon_keys(self.metadata.get('keys'), snapshot)
            mtime_val = int(snapshot.get('mtime_ns') or 0)
            stamp = datetime.fromtimestamp(mtime_val / 1e9).strftime('%H:%M:%S') if mtime_val > 0 else datetime.now().strftime('%H:%M:%S')
            status = 'Synced with end-of-run snapshot' if retained_end_of_run else 'Synced with the latest save'
            if live_digest:
                stamp = datetime.now().strftime('%H:%M:%S')
                status = 'Real time (game memory)' + ('' if self.live_bool64 else ' · chests at the latest save')
            elif self.live_status:
                status += ' · real time unavailable: ' + self.live_status
            if self._logic_error:
                status += ' · accessibility unavailable: ' + self._logic_error
            elif not self.metadata.get('logic'):
                status += ' · accessibility not available for this seed'
            slot_lbl = Path(path).parent.name if (path and Path(path).parent.name.startswith("slot_")) else "Live"
            with self._lock:
                self._automatic, self._access = automatic, access
                self._goal = self._goal or goal
                self._inventory = inventory
                self._keys = keys
                self._last_slot_name = slot_lbl
                self._last_mtime_ns = mtime_val
                self.game_age = played_age(snapshot) or self.game_age
                self.game_map = played_map(snapshot) or self.game_map
                self._fingerprint, self._observed, self._source_path = full_token, True, path
                self._last_snapshot = _clone_snapshot(snapshot)
                self._link = 'linked'
                self._summary = {'status': status, 'updated_at': stamp, 'automatic': len(automatic),
                                 'available': sum(v == 'available' for v in access.values()),
                                 'blocked': sum(v == 'blocked' for v in access.values()),
                                 'unknown': sum(access.get(c['id'], 'unknown') == 'unknown' for c in self.checks)}
                self._good_summary = dict(self._summary)
                return dict(self._summary)
        except (OSError, ValueError, KeyError) as error:
            return self._failure('Lecture indisponible : ' + str(error))

    def _merge_live(self, snapshot, marker):
        """Overlay the running game bools/ints/enums on the save; None when not usable."""
        from oot_rando.tracker.live_memory import LiveUnavailable
        self.live_connected = False
        try:
            live = self.live.snapshot()
        except LiveUnavailable as error:
            self.live_status = str(error)
            return None
        if live['bool'].get(marker) is not True:
            self.live_status = "the running game is not this seed" + chr(39) + "s"
            return None
        snapshot['bool'] = {**snapshot['bool'], **live['bool']}
        self.live_bool64 = live.get('bool64_complete', False)
        if self.live_bool64:
            snapshot['bool64'] = live['bool64']
        if isinstance(live.get('int'), dict):
            snapshot['int'] = {**(snapshot.get('int') or {}), **live['int']}
        if isinstance(live.get('enum'), dict):
            snapshot['enum'] = {**(snapshot.get('enum') or {}), **live['enum']}
        if isinstance(live.get('hos_game'), dict):
            hos_g = live['hos_game']
            snapshot['hos_game'] = dict(hos_g)
            if hos_g.get('map') and not (snapshot.get('strings') or {}).get(CURRENT_BANC_STR_HASH):
                snapshot.setdefault('strings', {})[CURRENT_BANC_STR_HASH] = str(hos_g['map'])
            if isinstance(hos_g.get('pos'), (list, tuple)) and len(hos_g['pos']) == 3 and not (snapshot.get('vectors') or {}).get(PLAYER_CURRENT_POS_VEC_HASH):
                snapshot.setdefault('vectors', {})[PLAYER_CURRENT_POS_VEC_HASH] = tuple(float(x) for x in hos_g['pos'])
        self.live_connected = True
        return live['sha256']

    def _failure(self, message, reset=False):
        with self._lock:
            if reset or (self._source_path and str(self.save_path).strip() != self._source_path):
                self._automatic, self._access, self._soul_reasons = set(), {}, {}
                self._inventory = (Counter(), set())
                self._goal = False
                self._last_live_run = None
                self._last_live_only = None
                self._fingerprint, self._observed, self._source_path = None, False, ''
                self._good_summary = None
                self._summary.update(updated_at='', automatic=0, available=0, blocked=0, unknown=len(self.checks))
            self._summary['status'] = message + (' · last state kept' if self._observed else '')
            return dict(self._summary)
