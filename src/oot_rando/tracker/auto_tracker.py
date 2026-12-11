"""Save-driven tracker: observed collection, inventory and spoiler-safe availability."""
from collections import Counter
from datetime import datetime
import json
import os
from pathlib import Path
import threading

from oot_rando.catalog import forging
from oot_rando.catalog.hashing import murmur3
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
BOMBCHU_STOCK_INT_HASH = 0xDF7C517A  # murmur3('PouchData.Item_Bombchu.StockNum')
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


KING_ZORA_MOVED_BOOL_HASH = 0xBF9DFC7E  # murmur3('HavePlayedEvent.Dm_Zora_0010')
RUTOS_LETTER_ISGET_HASH = 0x170B5DF2    # murmur3('IsGet.Item_Bottle_Letter')


def _enforce_rutos_letter_bottle_gate(counts, known=None, snapshot=None):
    """Do not count an undelivered Ruto's Letter bottle as a usable empty bottle in logic.

    In OoT / AP logic, ``Bottle with Letter`` (``Rutos Letter``) occupies a bottle slot
    but cannot hold bugs, fish, or fire until delivered to King Zora (``Deliver Letter``).
    Keeping ``Rutos Letter = 1`` while deducting its occupied bottle slot from ``Bottle``
    lets ``rules.py`` unlock ``has_bottle`` automatically once King Zora is reachable,
    and stops deducting once ``HavePlayedEvent.Dm_Zora_0010`` is set in memory/save.
    """
    bools_map = snapshot.get("bool") if isinstance(snapshot, dict) else None
    has_letter = int(counts.get("Rutos Letter", 0)) > 0 or bool(
        isinstance(bools_map, dict) and bools_map.get(RUTOS_LETTER_ISGET_HASH) is True
    )
    if not has_letter:
        return
    delivered = bool(isinstance(bools_map, dict) and bools_map.get(KING_ZORA_MOVED_BOOL_HASH) is True)
    if delivered:
        return
    counts["Rutos Letter"] = max(1, int(counts.get("Rutos Letter", 0)))
    counts["Bottle"] = max(0, int(counts.get("Bottle", 0)) - 1)
    if known is not None:
        known.add("Rutos Letter")
        known.add("Bottle")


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

_FALLBACK_SHOP_BUNDLES = {
    'Shop_ArrowBundle_01': ('Arrows', 10),
    'Shop_ArrowBundle_02': ('Arrows', 30),
    'Shop_ArrowBundle_03': ('Arrows', 50),
    'Shop_BombBundle_01': ('Bombs', 5),
    'Shop_BombBundle_02': ('Bombs', 10),
    'Shop_BombBundle_03': ('Bombs', 20),
    'Shop_BombBundle_04': ('Bombs', 30),
    'Shop_BombchuBundle_01': ('Bombchus', 10),
    'Shop_BombchuBundle_02': ('Bombchus', 20),
    'Shop_BombchuBundle_03': ('Bombchus', 1),
    'Shop_BombchuBundle_04': ('Bombchus', 3),
    'Shop_BombchuBundle_05': ('Bombchus', 5),
    'Shop_BombchuBundle_06': ('Bombchus', 8),
    'Shop_BombchuBundle_07': ('Bombchus', 15),
    'Shop_BombchuBundle_08': ('Bombchus', 30),
    'Shop_DekuNutBundle_01': ('Deku Nuts', 5),
    'Shop_DekuNutBundle_02': ('Deku Nuts', 10),
    'Shop_DekuSeedBundle_01': ('Deku Seeds', 30),
    'Shop_DekuSeedBundle_02': ('Deku Seeds', 10),
    'Shop_DekuStickBundle_Medium': ('Deku Sticks', 5),
}


def _resolve_shop_ware_label(actor):
    act = str(actor or '').strip()
    if not act:
        return None
    try:
        from oot_rando.game.extra_sources import shop_ware_label
        return shop_ware_label(act)
    except ImportError:
        ware = _FALLBACK_SHOP_BUNDLES.get(act)
        return f'{ware[0]} ({ware[1]})' if ware else None


# --- Bottle & PouchData GameData Int resolution helpers ---
POUCH_BOTTLE_INT_HASHES = (
    0xD53CE3A7,  # PouchData.BottleA
    0xFCA29A04,  # PouchData.BottleB
    0x893216A1,  # PouchData.BottleC
    0x5324F9D3,  # PouchData.BottleD
    0xC92B16BE,  # PouchData.BottleE
)
MAX_LIFE_INT_HASH = 0xFBE01DA1      # PlayerStatus.MaxLife (quarter-hearts; 12 = 3 hearts)
CURRENT_LIFE_INT_HASH = 0x31AB5580  # PlayerStatus.Life (current quarter-hearts)
CURRENT_MP_INT_HASH = 0x76B18200    # PlayerStatus.MP (0..240 single, 0..480 double in Remake; 0..48/96 N64)
MAX_MP_INT_HASH = 0x12D63A97        # PlayerStatus max MP (240 single, 480 double in Remake)
CURRENT_BANC_STR_HASH = 0x1D6189DA  # Sequence_CurrentBanc (active scene/area string)
CURRENT_BGM_STR_HASH = 0xCAD3FFE5   # Active area BGM (distinguishes seamless sub-areas like Lon Lon Ranch)
PLAYER_CURRENT_POS_VEC_HASH = 0x307D7D97  # PlayerStatus.CurrentPos (live runtime Vector3)
PLAYER_SAVE_POS_VEC_HASH = 0xC884818D     # PlayerStatus.SavePos (saved & runtime Vector3)

_SHARED_MINIBOSS_BANC_TOKENS = (
    "dinolfosstage",
    "ironknuckleblackstage",
    "ironknucklewhitestage",
    "lizalfosstage",
    "stalfosstage",
    "stalfosweakstage",
    "wolfosstage",
    "wolfoswhitestage",
)

_BOSS_BANC_ZONE_KEYS = (
    ("enemymuseum", "DreamWorld"),
    ("bossrushintervalroom", "DreamWorld"),
    ("bossrush", "DreamWorld"),
    ("gohmastage", "InsideTheDekuTree"),
    ("kingdodongostage", "DodongoCavern"),
    ("dodongostage", "DodongoCavern"),
    ("barinadestage", "InsideJabuJabuBelly"),
    ("bigoctostage", "InsideJabuJabuBelly"),
    ("phantomganonstage", "ForestTemple"),
    ("megstage", "ForestTemple"),
    ("volvagiastage", "FireTemple"),
    ("flaredancerstage", "FireTemple"),
    ("morphastage", "WaterTemple"),
    ("darklinkstage", "WaterTemple"),
    ("bongobongostage", "ShadowTemple"),
    ("deadhandstage", "BottomOfTheWell"),
    ("twinrovastage", "SpiritTemple"),
    ("naborustage", "SpiritTemple"),
    ("gerudothiefstage", "GerudoFortress"),
    ("ganondorfstage", "InsideGanonCastle"),
    ("ganonstage", "InsideGanonCastle"),
    ("ganonbattle", "GanonCastle"),
    ("finalbattlefield", "GanonCastle"),
    *((tok, "DreamWorld") for tok in _SHARED_MINIBOSS_BANC_TOKENS),
)

# 2026 remake ShopParam ``SoldOutGameData`` gates:
# - ``Npc_Hylia_018_Shop_Child`` slot 4 (``Market#shop#Shop_BombBundle_01#4``) displays "Sold out"
#   until Dodongo's Cavern completion (``Get_StoneOfFire_IsCompleted_Exp``).
# - ``Npc_Hylia_020_Shop_{Child,Adult}`` slot 4 (``*#shop#Shop_Bottle_BlueFire#4``) displays "Sold out"
#   until ``IsGet.Item_Bottle_BlueFire``.
_STONE_OF_FIRE_QUEST_ENUM = 268612710
_STONE_OF_FIRE_COMPLETE_VAL = 1275749364
_STONE_OF_FIRE_EXP_BOOL = 2466661925
_GOT_BLUE_FIRE_BOOL = 1406867110

_REPEATABLE_TAGS = ("#pots#", "#crates#", "#bushes#", "#rocks#", "#beehives#", "#trees#")
_MINOR_REPEATABLE_EXACT = frozenset((
    "Recovery Heart", "Magic Jar", "Large Magic Jar", "Small Magic Jar", "Scrub Seed", "Nothing",
    "Remake: Magic Jar", "Remake: Small Magic Jar", "Remake: Scrub Seed", "Remake: Nothing",
))
_MINOR_REPEATABLE_PREFIXES = (
    "Rupee (",
    "Rupees (",
    "Arrows (",
    "Bombs (",
    "Bombchus (",
    "Deku Seeds (",
    "Deku Nuts (",
    "Deku Stick (",
)


def banc_to_region(banc_name: str) -> str:
    """Map a Sequence_CurrentBanc value (e.g. HyruleField_Child) to a tracker ZONE_LABELS region."""
    raw = str(banc_name or "").strip()
    if not raw:
        return ""
    from oot_rando.game.tracking_metadata import ZONE_LABELS as _ZLABELS
    # Normalize path-like bancs (e.g. KakarikoVillage/KakarikoVillage_Child, DreamWorld/EnemyMuseum)
    parts = [p for p in raw.replace(chr(92), "/").split("/") if p]
    if len(parts) > 1 and parts[0] in _ZLABELS:
        return _ZLABELS[parts[0]]
    compact = raw.lower().replace("_", "").replace("-", "").replace(" ", "")
    for token, zkey in _BOSS_BANC_ZONE_KEYS:
        if token in compact and zkey in _ZLABELS:
            return _ZLABELS[zkey]
    cands = [parts[0], parts[-1]] if len(parts) > 1 else [raw]
    for cand in cands:
        base = cand.split("_", 1)[0]
        if base in _ZLABELS:
            return _ZLABELS[base]
    low = raw.lower()
    # Longest prefix/substring match against ZONE_LABELS keys
    for k in sorted(_ZLABELS.keys(), key=len, reverse=True):
        if k != "Other" and k.lower() in low:
            return _ZLABELS[k]
    # Fallback aliases for interior / boss / sub-stage banc names
    aliases = (
        ("enemymuseum", "DreamWorld"),
        ("bossrushintervalroom", "DreamWorld"),
        ("dekutree", "InsideTheDekuTree"),
        ("dodongo", "DodongoCavern"),
        ("jabujabu", "InsideJabuJabuBelly"),
        ("jabu", "InsideJabuJabuBelly"),
        ("foresttemple", "ForestTemple"),
        ("firetemple", "FireTemple"),
        ("watertemple", "WaterTemple"),
        ("shadowtemple", "ShadowTemple"),
        ("spirittemple", "SpiritTemple"),
        ("bottomofthewell", "BottomOfTheWell"),
        ("well", "BottomOfTheWell"),
        ("icecavern", "IceCavern"),
        ("gerudotraining", "GerudoTrainingGround"),
        ("insideganon", "InsideGanonCastle"),
        ("ganonstower", "InsideGanonCastle"),
        ("ganontower", "InsideGanonCastle"),
        ("ganoncastle", "GanonCastle"),
        ("hyrulecastle", "HyruleCastle"),
        ("hyrulefield", "HyruleField"),
        ("kokiri", "KokiriForest"),
        ("linkshouse", "KokiriForest"),
        ("lostwood", "LostWood"),
        ("sacredforest", "SacredForestMeadow"),
        ("templeoftime", "TempleOfTime"),
        ("market", "Market"),
        ("kakariko", "KakarikoVillage"),
        ("windmill", "KakarikoVillage"),
        ("graveyard", "Graveyard"),
        ("dampe", "Graveyard"),
        ("deathmountaincrater", "DeathMountainCrater"),
        ("deathmountaintrail", "DeathMountainTrail"),
        ("goron", "GoronCity"),
        ("zorariver", "ZoraRiver"),
        ("zoradomain", "ZoraDomain"),
        ("zorafountain", "ZoraFountain"),
        ("lakehylia", "LakeHylia"),
        ("fishingpond", "LakeHylia"),
        ("lonlon", "LonLonRanch"),
        ("gerudovalley", "GerudoValley"),
        ("gerudofortress", "GerudoFortress"),
        ("thieveshideout", "GerudoFortress"),
        ("hideout", "GerudoFortress"),
        ("wasteland", "HountedWasteland"),
        ("colossus", "DesertColossus"),
        ("dreamworld", "DreamWorld"),
    )
    for token, zkey in aliases:
        if (token in low or token in compact) and zkey in _ZLABELS:
            return _ZLABELS[zkey]
    return raw.split("_", 1)[0]


_LLR_CENTER_X = -83.9327
_LLR_CENTER_Z = 233.1313
_LLR_COS_NEG_YAW = 0.9810828098
_LLR_SIN_NEG_YAW = -0.1935833677


def _extract_player_pos(vectors_map) -> tuple[float, float, float] | None:
    """Return active (x, y, z) player position from live or saved GameData Vector3 entries."""
    if not isinstance(vectors_map, dict):
        return None
    import math
    for key in (PLAYER_CURRENT_POS_VEC_HASH, PLAYER_SAVE_POS_VEC_HASH):
        vec = vectors_map.get(key)
        if isinstance(vec, (tuple, list)) and len(vec) >= 3:
            try:
                x, y, z = float(vec[0]), float(vec[1]), float(vec[2])
            except (TypeError, ValueError):
                continue
            if math.isfinite(x) and math.isfinite(y) and math.isfinite(z) and (
                abs(x) > 1e-4 or abs(y) > 1e-4 or abs(z) > 1e-4
            ):
                return (x, y, z)
    return None


def _classify_hyrule_field_pos(x: float, y: float, z: float, llr_label: str, lh_label: str) -> str:
    """Classify 3D coordinates inside seamless HyruleField_* bancs (Ranch, Ranch Grotto, Lake Hylia, Field)."""
    import math
    # 1. Lon Lon Ranch underground grotto + vertical entrance shaft
    if -58.0 <= x <= -28.0 and 282.0 <= z <= 312.0 and 128.0 <= y <= 153.0:
        return llr_label
    # 2. Lon Lon Ranch raised plateau, houses, stables, and silo/tower (in ranch-aligned local coords).
    # North gate (Land_LonLon_Gate_B_01) sits at lz ≈ -52.29; the wooden sign outside the ranch
    # (HF_talon_house_sign_1) sits at lz ≈ -56.06 in Hyrule Field, while the first interior actor
    # starts at lz ≈ -45.32. Keep lz >= -52.0 so standing outside the gate stays in Hyrule Field.
    dx, dz = x - _LLR_CENTER_X, z - _LLR_CENTER_Z
    lx = dx * _LLR_COS_NEG_YAW - dz * _LLR_SIN_NEG_YAW
    lz = dx * _LLR_SIN_NEG_YAW + dz * _LLR_COS_NEG_YAW
    if -78.0 <= lx <= 72.0 and -52.0 <= lz <= 66.0 and y >= 149.5 and not (lx >= 45.5 and lz <= -5.0):
        return llr_label
    # 3. Lake Hylia (LocationArea cylinder + lakeside lab/gate + fishing pond + lake grotto)
    if math.hypot(x - (-205.4), z - 559.2) <= 199.5:
        return lh_label
    if (x <= -85.0 and z >= 395.0) or (x <= -40.0 and z >= 470.0):
        return lh_label
    return "Hyrule Field"


def resolve_current_area(strings_map, prev_area: str = "", vectors_map=None) -> tuple[str, str]:
    """Return (area_label, raw_banc) from snapshot strings/vectors, handling seamless 2026 remake sub-areas."""
    if not isinstance(strings_map, dict):
        return ("", "")
    raw_banc = str(strings_map.get(CURRENT_BANC_STR_HASH) or "").strip()
    if not raw_banc:
        return ("", "")
    from oot_rando.game.tracking_metadata import ZONE_LABELS as _ZLABELS
    valid_zone_labels = set(_ZLABELS.values())
    compact_banc = raw_banc.lower().replace("_", "").replace("-", "").replace(" ", "")
    if "dreamworld" not in compact_banc and any(tok in compact_banc for tok in _SHARED_MINIBOSS_BANC_TOKENS):
        prev_clean = str(prev_area or "").strip()
        if prev_clean in valid_zone_labels:
            return (prev_clean, raw_banc)
    area_label = banc_to_region(raw_banc)
    pos = _extract_player_pos(vectors_map)
    if area_label == "Hyrule Field":
        llr_label = _ZLABELS.get("LonLonRanch", "Lon Lon Ranch")
        lh_label = _ZLABELS.get("LakeHylia", "Lake Hylia")
        bgm = str(strings_map.get(CURRENT_BGM_STR_HASH) or "").strip().lower()
        if any(tok in bgm for tok in ("lonlon", "malon")):
            area_label = llr_label
        elif any(tok in bgm for tok in ("lakehylia", "fishingpond", "drugstore")):
            area_label = lh_label
        elif pos is not None:
            area_label = _classify_hyrule_field_pos(pos[0], pos[1], pos[2], llr_label, lh_label)
        else:
            prev_clean = str(prev_area or "").strip()
            if prev_clean == llr_label and not any(tok in bgm for tok in ("hyrule", "field")):
                area_label = llr_label
            elif prev_clean == lh_label and not any(tok in bgm for tok in ("hyrule", "field", "lonlon")):
                area_label = lh_label
    elif area_label == "Market":
        tot_label = _ZLABELS.get("TempleOfTime", "Temple of Time")
        bgm = str(strings_map.get(CURRENT_BGM_STR_HASH) or "").strip().lower()
        if (pos is not None and pos[0] >= 55.0) or any(
            tok in bgm for tok in ("shrineoftime", "templeoftime", "timetemple")
        ):
            area_label = tot_label
    elif area_label == "Desert Colossus":
        # Spirit Temple's two exterior hand chests (Mirror Shield & Silver Gauntlets) sit on the
        # DesertColossus statue hands (x ≈ -168.6, y ≈ 113.25) reached only from inside Spirit Temple.
        if pos is not None and pos[0] <= -160.0 and pos[1] >= 110.0:
            area_label = _ZLABELS.get("SpiritTemple", "Spirit Temple")
    if area_label not in valid_zone_labels:
        prev_clean = str(prev_area or "").strip()
        if prev_clean in valid_zone_labels:
            return (prev_clean, raw_banc)
        return ("", raw_banc)
    return (area_label, raw_banc)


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
    "Fire Arrows": ((0x5E529AB9, 1), (0xE32AD20F, 1), (0xD06607F4, 1)),
    "Ice Arrows": ((0x40735A8D, 1), (0x667C7BA3, 1), (0x21C87A3E, 1)),
    "Light Arrows": ((0xBFB285C8, 1), (0x28298287, 1), (0x5F7A81EB, 1)),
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


def is_trap_check(item_name="", actor="", reward=""):
    """True when a check/item/actor is an Ice Trap or Fake Item Trap (never a real inventory item)."""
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


def is_bottle_item_or_actor(item_name="", actor="", reward=""):
    """True when an item/actor/reward represents an actual bottle container (excluding shop refills & traps)."""
    if is_trap_check(item_name, actor, reward):
        return False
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
        from oot_rando.tracker.party_save_data import TRANSIENT_STRING_HASHES
        for h, v in strings_map.items():
            if not v:
                continue
            try:
                if int(h) in TRANSIENT_STRING_HASHES:
                    continue
            except (TypeError, ValueError):
                pass
            if str(v).startswith("Item_Bottle"):
                string_min = 1
                break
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


_FORGING_STOCK_HASHES = {comp: murmur3(f"PouchData.{comp.actor}.StockNum") for comp in forging.COMPONENTS}
_FORGING_ISGET_HASHES = {comp: murmur3(f"IsGet.{comp.actor}") for comp in forging.COMPONENTS}
_FORGING_CRAFT_HASHES = {recipe: murmur3(f"RandoCraft.{recipe.id}") for recipe in forging.RECIPES}
_CLAIM_CHECK_ISGET_HASH = murmur3("IsGet.Item_ClaimCheck")
_CLAIM_CHECK_STOCK_HASH = murmur3("PouchData.Item_ClaimCheck.StockNum")


def apply_forging_snapshot_items(snapshot, counts, known=None, options=None):
    """Overlay ``Item_Part_*`` pouch stocks, ``IsGet`` flags, Claim Check, and ``RandoCraft.*`` flags."""
    if not isinstance(snapshot, dict):
        return
    ints_map = snapshot.get("int")
    bools_map = snapshot.get("bool")
    has_ints = isinstance(ints_map, dict)
    has_bools = isinstance(bools_map, dict)
    for comp in forging.COMPONENTS:
        stock_h = _FORGING_STOCK_HASHES[comp]
        isget_h = _FORGING_ISGET_HASHES[comp]
        if has_ints and stock_h in ints_map:
            if known is not None:
                known.add(comp.name)
            qty = max(0, int(ints_map.get(stock_h, 0) or 0))
            if qty > 0:
                counts[comp.name] = max(int(counts.get(comp.name, 0)), qty)
            else:
                counts.pop(comp.name, None)
        elif has_bools and isget_h in bools_map:
            if known is not None:
                known.add(comp.name)
            if bools_map.get(isget_h) is True:
                counts[comp.name] = max(int(counts.get(comp.name, 0)), 1)
    if (has_bools and _CLAIM_CHECK_ISGET_HASH in bools_map) or (has_ints and _CLAIM_CHECK_STOCK_HASH in ints_map):
        if known is not None:
            known.add("Claim Check")
        held_claim = (
            (has_bools and bools_map.get(_CLAIM_CHECK_ISGET_HASH) is True)
            or (has_ints and int(ints_map.get(_CLAIM_CHECK_STOCK_HASH, 0) or 0) > 0)
        )
        if held_claim:
            counts["Claim Check"] = max(int(counts.get("Claim Check", 0)), 1)
            if options and options.get("forging_membership_card", True):
                counts["Biggoron Membership Card"] = max(int(counts.get("Biggoron Membership Card", 0)), 1)
                if known is not None:
                    known.add("Biggoron Membership Card")
    if has_bools:
        for recipe, craft_h in _FORGING_CRAFT_HASHES.items():
            if craft_h in bools_map:
                flag_key = f"RandoCraft.{recipe.id}"
                if known is not None:
                    known.add(flag_key)
                if bools_map.get(craft_h) is True:
                    counts[flag_key] = 1


def resolve_forging_progress(snapshot=None, options=None, counts=None, tracked=None):
    """Return structured Multi-Piece Forging progress from a save/RAM snapshot and/or inventory counts."""
    from oot_rando.tracker.game_overlay import forging_overlay_summary

    merged_counts = dict(counts or {})
    if isinstance(snapshot, dict):
        apply_forging_snapshot_items(snapshot, merged_counts, options=options)
    held_components = {}
    held_actors = {}
    for comp in forging.COMPONENTS:
        qty = int(merged_counts.get(comp.name, 0) or merged_counts.get(comp.actor, 0) or 0)
        if qty > 0:
            held_components[comp.name] = qty
            held_actors[comp.actor] = qty
    summary = forging_overlay_summary(merged_counts, tracked or (), options=options)
    result = dict(summary)
    result["held_components"] = held_components
    result["held_actors"] = held_actors
    return result


def normalize_item_aliases(counts, known=None):
    for src_name, canonical in ITEM_ALIASES.items():
        val = int(counts.get(src_name, 0) or 0)
        if val > 0:
            counts[canonical] = max(int(counts.get(canonical, 0) or 0), val)
        if known is not None and src_name in known:
            known.add(canonical)


def _extract_seed_options(manifest=None, metadata=None):
    opts = {}
    if isinstance(manifest, dict):
        opts.update(manifest.get("options") or {})
        settings_blk = manifest.get("settings") or {}
        if isinstance(settings_blk, dict):
            full_opts = settings_blk.get("full") or {}
            if isinstance(full_opts, dict):
                for k, v in full_opts.items():
                    opts.setdefault(k, v)
            for k, v in settings_blk.items():
                if k != "full" and not isinstance(v, dict):
                    opts.setdefault(k, v)
        ap_blk = manifest.get("archipelago") or {}
        if isinstance(ap_blk, dict):
            ap_opts = ap_blk.get("options") or {}
            if isinstance(ap_opts, dict):
                for k, v in ap_opts.items():
                    opts.setdefault(k, v)
    if isinstance(metadata, dict):
        logic_cfg = metadata.get("logic") or {}
        if isinstance(logic_cfg, dict):
            for k, v in (logic_cfg.get("settings") or {}).items():
                opts.setdefault(k, v)
    return opts


def _apply_dungeon_keys(counts, known, metadata, snapshot, observed_checks=None, options=None):
    from oot_rando.patching.key_adapter import FOLDER_DUNGEON, RING_DUNGEONS, dungeon_keys
    from oot_rando.tracker.dungeon_items import keyring_gives_boss_key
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
            if keyring_gives_boss_key(options):
                bk = f"Boss Key ({norm})"
                known.add(bk)
                counts[bk] = max(int(counts.get(bk, 0)), 1)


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
    bools_map = snapshot.get("bool") if isinstance(snapshot, dict) else None
    if isinstance(bools_map, dict) and bools_map:
        for h_w2 in (0xB5031190, 0xAFA4BB52):
            if h_w2 in bools_map:
                known.add("Progressive Wallet")
                if bools_map[h_w2] is True:
                    counts["Progressive Wallet"] = max(int(counts.get("Progressive Wallet", 0)), 2)
        for h_w1 in (0xD1360DE8, 0x2D2C874B):
            if h_w1 in bools_map:
                known.add("Progressive Wallet")
                if bools_map[h_w1] is True:
                    counts["Progressive Wallet"] = max(int(counts.get("Progressive Wallet", 0)), 1)
        for h_gc in (0x0E6264C7, 0xFEB4D56B):
            if h_gc in bools_map:
                known.add("Gerudo Membership Card")
                if bools_map[h_gc] is True:
                    counts["Gerudo Membership Card"] = max(int(counts.get("Gerudo Membership Card", 0)), 1)
        if 0x944B78BE in bools_map:
            known.add("Double Defense")
            if bools_map[0x944B78BE] is True:
                counts["Double Defense"] = max(int(counts.get("Double Defense", 0)), 1)
        if 0x170B5DF2 in bools_map:
            known.add("Rutos Letter")
            if bools_map[0x170B5DF2] is True:
                counts["Rutos Letter"] = max(int(counts.get("Rutos Letter", 0)), 1)
        for song_name, song_hash in _SONG_ISGET_HASHES:
            if song_hash in bools_map:
                known.add(song_name)
                if bools_map.get(song_hash) is True:
                    counts[song_name] = max(int(counts.get(song_name, 0)), 1)
        if 0x5E86FB4D in bools_map:
            known.add("Scarecrow Song")
            if bools_map[0x5E86FB4D] is True:
                counts["Scarecrow Song"] = max(int(counts.get("Scarecrow Song", 0)), 1)
                counts["Scarecrows Song"] = max(int(counts.get("Scarecrows Song", 0)), 1)
        if 0x69EC28BE in bools_map:
            known.add("Bow")
            if bools_map[0x69EC28BE] is True:
                counts["Bow"] = max(int(counts.get("Bow", 0)), 1)
        for arrow_item, arrow_hashes in (
            ("Fire Arrows", (0x4DB7EAE0, 0x936068B2, 0xD9561910)),
            ("Ice Arrows", (0x5C8F3099, 0x415BEBBE, 0xE0057EF6)),
            ("Light Arrows", (0x8637BAB4, 0x5DC7055D, 0xC9FD4A75)),
        ):
            if any(h in bools_map for h in arrow_hashes):
                known.add(arrow_item)
                if any(bools_map.get(h) is True for h in arrow_hashes):
                    counts[arrow_item] = max(int(counts.get(arrow_item, 0)), 1)
    apply_pouch_int_items(snapshot, counts, known)
    from oot_rando.tracker.party_save_data import TRANSIENT_STRING_HASHES, _apply_string_snapshot_items
    _apply_string_snapshot_items(snapshot, counts)
    strings_map = snapshot.get("strings") if isinstance(snapshot, dict) else None
    if isinstance(strings_map, dict):
        for h, val in strings_map.items():
            if not val:
                continue
            try:
                if int(h) in TRANSIENT_STRING_HASHES:
                    continue
            except (TypeError, ValueError):
                pass
            sg = _SONG_STRING_TOKENS.get(str(val))
            if sg:
                counts[sg] = max(int(counts.get(sg, 0)), 1)
    checks_map = (metadata or {}).get("checks") or {}
    unshuffled = (metadata or {}).get("_unshuffled") or frozenset()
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
        if raw_item and not is_trap_check(raw_item):
            observed_checks[raw_item] += 1
        if is_bottle_item_or_actor(raw_item or "", row.get("actor", ""), row.get("reward", "")):
            bottle_checks += 1
    manual_extra = set()
    if isinstance(manual_checked, (set, frozenset, list, dict)):
        for gid in set(manual_checked) - automatic:
            row = checks_map.get(gid) or {}
            if isinstance(row, dict) and not row.get("collection"):
                manual_extra.add(gid)
                if is_trap_check(row.get("item", ""), row.get("actor", ""), row.get("reward", "")):
                    continue
                if is_bottle_item_or_actor(row.get("item", ""), row.get("actor", ""), row.get("reward", "")):
                    bottle_checks += 1
    tracked_set = set(tracked_items or ())
    start_hc, start_hp = count_starting_hearts(manifest)
    for item_name, amt in observed_checks.items():
        if is_trap_check(item_name) or item_name in ("Heart Container", "Piece of Heart", "Piece of Heart (Treasure Chest Game)"):
            continue
        if item_name == "Gold Skulltula Token" or item_name.startswith(("Small Key (", "Small Key Ring (", "Boss Key (")):
            counts[item_name] = max(int(counts.get(item_name, 0)), amt)
        elif (
            (item_name in tracked_set and item_name not in known)
            or item_name in _SONG_STRING_TOKENS.values()
            or item_name.endswith("Song")
            or "Lullaby" in item_name
            or item_name.startswith(("Minuet ", "Bolero ", "Serenade ", "Requiem ", "Nocturne ", "Prelude "))
        ):
            counts[item_name] = max(int(counts.get(item_name, 0)), amt)
    total_hc = start_hc + int(observed_checks.get("Heart Container", 0))
    total_hp = (
        start_hp
        + int(observed_checks.get("Piece of Heart", 0))
        + int(observed_checks.get("Piece of Heart (Treasure Chest Game)", 0))
    )
    if total_hc > 0:
        counts["Heart Container"] = max(int(counts.get("Heart Container", 0)), total_hc)
    if total_hp > 0:
        counts["Piece of Heart"] = max(int(counts.get("Piece of Heart", 0)), total_hp)
    opts = _extract_seed_options(manifest, metadata)
    apply_forging_snapshot_items(snapshot, counts, known, options=opts)
    _apply_dungeon_keys(counts, known, metadata, snapshot, observed_checks, options=opts)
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
    max_life_raw = int(ints_map.get(MAX_LIFE_INT_HASH, 0) or 0) if isinstance(ints_map, dict) else 0
    if max_life_raw >= 12:
        known.add("Heart Container")
        known.add("Piece of Heart")
        known.add("Piece of Heart (Treasure Chest Game)")
        ram_extra_hearts = max(0, (max_life_raw - 12) // 4)
        modeled_extra = int(counts.get("Heart Container", 0)) + (
            (int(counts.get("Piece of Heart", 0)) + int(counts.get("Piece of Heart (Treasure Chest Game)", 0))) // 4
        )
        if ram_extra_hearts > modeled_extra:
            counts["Heart Container"] = int(counts.get("Heart Container", 0)) + (ram_extra_hearts - modeled_extra)
    check_hearts = 3 + int(counts.get("Heart Container", 0)) + (
        (int(counts.get("Piece of Heart", 0)) + int(counts.get("Piece of Heart (Treasure Chest Game)", 0))) // 4
    )
    life_hearts = (max_life_raw // 4) if max_life_raw >= 12 else 0
    max_hearts = max(check_hearts, life_hearts)
    counts["Hearts"] = max_hearts
    max_life_q = max(max_hearts * 4, max_life_raw)
    counts["MaxLife"] = max_life_q
    if isinstance(ints_map, dict) and CURRENT_LIFE_INT_HASH in ints_map:
        cur_life_raw = max(0, int(ints_map.get(CURRENT_LIFE_INT_HASH, 0) or 0))
        counts["CurrentLife"] = min(max_life_q, cur_life_raw)
        known.add("CurrentLife")
    else:
        counts["CurrentLife"] = max_life_q
    magic_lvl = max(0, min(2, int(counts.get("Magic Meter", 0) or 0)))
    raw_mp = int(ints_map.get(CURRENT_MP_INT_HASH, 0) or 0) if (isinstance(ints_map, dict) and CURRENT_MP_INT_HASH in ints_map) else None
    raw_max_mp = int(ints_map.get(MAX_MP_INT_HASH, 0) or 0) if (isinstance(ints_map, dict) and MAX_MP_INT_HASH in ints_map) else None
    if raw_max_mp is not None and raw_max_mp > 0:
        if raw_max_mp > 240 and magic_lvl < 2:
            magic_lvl = 2
        elif magic_lvl < 1:
            magic_lvl = 1
        max_mp = raw_max_mp
        if raw_mp is not None:
            known.add("CurrentMP")
    elif raw_mp is not None:
        if raw_mp > 240:
            magic_lvl = max(magic_lvl, 2)
            max_mp = 480
        elif raw_mp > 96:
            magic_lvl = max(magic_lvl, 1)
            max_mp = 480 if magic_lvl >= 2 else 240
        else:
            if raw_mp > 48 and magic_lvl < 2:
                magic_lvl = 2
            elif raw_mp > 0 and magic_lvl < 1:
                magic_lvl = 1
            max_mp = 96 if magic_lvl >= 2 else (48 if magic_lvl == 1 else 0)
        known.add("CurrentMP")
    else:
        max_mp = 96 if magic_lvl >= 2 else (48 if magic_lvl == 1 else 0)
    cur_mp = max(0, min(max_mp, raw_mp)) if (raw_mp is not None and max_mp > 0) else max_mp
    counts["Magic Meter"] = max(int(counts.get("Magic Meter", 0) or 0), magic_lvl)
    counts["CurrentMP"] = cur_mp
    counts["MaxMP"] = max_mp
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
    done_auto = automatic - set(unshuffled) if unshuffled else automatic
    done_manual = manual_extra - set(unshuffled) if unshuffled else manual_extra
    return counts, known, len(done_auto) + len(done_manual)


def _clone_snapshot(snapshot):
    if not isinstance(snapshot, dict):
        return snapshot
    out = dict(snapshot)
    for k in ("bool", "bool64", "int", "enum", "strings", "vectors"):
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
    names = [port_save_name(exe.stem)] if exe else []
    for known in KNOWN_EXES:
        name = port_save_name(Path(known).stem).capitalize()
        if name not in names:
            names.append(name)
    return names


def port_save_name(stem):
    """The save folder name of a port exe: Longshot 4.x's game (``longshot-game``) saves as ``Longshot``."""
    return stem[:-len('-game')] if stem.lower().endswith('-game') else stem


LONGSHOT4_PROFILES = ('Longshot', 'data', 'profiles')   # below %LOCALAPPDATA%


def macos_app_support():
    """~/Library/Application Support on macOS, else None."""
    import sys
    if sys.platform != 'darwin':
        return None
    return Path.home() / 'Library' / 'Application Support'


def longshot4_save_roots():
    """Save folders of Longshot 4.x: ``%LOCALAPPDATA%/Longshot/data/profiles/<profile>/saves``,
    one per profile (``default`` unless the player made others). Empty off Windows or without 4.x."""
    local = os.environ.get('LOCALAPPDATA')
    if not local:
        return []
    profiles = Path(local).joinpath(*LONGSHOT4_PROFILES)
    try:
        folders = sorted(p for p in profiles.iterdir() if p.is_dir())
    except OSError:
        return []
    return [folder / 'saves' for folder in folders]


def linux_data_home():
    """``$XDG_DATA_HOME``, else ``~/.local/share`` (None on Windows)."""
    if os.name == 'nt':
        return None
    return Path(os.environ.get('XDG_DATA_HOME') or Path.home() / '.local' / 'share')


def save_roots(hookshot_root=None, mods=None):
    """Save folders of a PC port (``<game>/user/save``, or ``%APPDATA%/<Port>/save`` where Longshot
    moves them on import, renaming the old folder ``save.moved-<date>``; Longshot's Linux build:
    ``~/.local/share/longshot/save``), of a portable emulator holding ``mods`` (its mods folder or
    a seed in it), of Longshot 4.x's profiles (always: they don't depend on the game folder), and
    of Eden in %APPDATA% (NAND user saves)."""
    from oot_rando.longshot_v4 import profile_for_save_discovery
    if profile := profile_for_save_discovery(mods or hookshot_root):
        return [profile / 'saves']
    roots = []
    appdata = os.environ.get('APPDATA')
    if hookshot_root:
        root = Path(hookshot_root)
        if root.name.lower() == 'mods':
            root = root.parent
        roots.append(root / 'saves' / 'save-work')
        roots.append(root / 'saves' / 'save')
        roots.append(root / 'user' / 'save')
        roots.append(root / 'user' / 'save-work')
        if (root / 'profiles').is_dir():
            for prof in sorted((root / 'profiles').iterdir()):
                if prof.is_dir():
                    roots.append(prof / 'saves' / 'save-work')
                    roots.append(prof / 'saves' / 'save')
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
            roots.extend(Path(appdata) / name / 'save' for name in port_appdata_names(root))
        data = linux_data_home()
        if data:
            names = dict.fromkeys(name.lower() for name in port_appdata_names(root))
            roots.extend(data / name / 'save' for name in names)

    portable = emulator_save_root(mods) if mods else None
    if portable:
        roots.append(portable)
    if not hookshot_root and not mods:
        roots.extend(default_port_save_roots())
    roots.extend(longshot4_save_roots())   # 4.x keeps its saves in a profile, whatever the game folder
    if appdata:
        roots.append(Path(appdata) / 'eden' / 'nand' / 'user' / 'save')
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
STAND_INS = (
    (('Buy Deku Nut (5)', 'Buy Deku Nut (10)'), ('Deku Nuts (5)', 'Deku Nuts (10)', 'Deku Nut Capacity')),
    (('Buy Deku Stick (1)',), ('Deku Stick (1)', 'Deku Stick Capacity')),
    (('Buy Deku Shield',), ('Deku Shield',)),
    (('Buy Hylian Shield',), ('Hylian Shield',)),
    (('Buy Bombchu (5)', 'Buy Bombchu (10)', 'Buy Bombchu (20)', 'Bombchu Drop'),
     ('Bombchus', 'Bombchus (5)', 'Bombchus (10)', 'Bombchus (20)')),
)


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
    """Standard OS save folders for known PC ports when no port root is specified."""
    roots = []
    names = list(dict.fromkeys(port_appdata_names(Path(".")) + ['ImpShot', 'impshot']))
    def _add_base_roots(base_path, dir_names):
        for name in dir_names:
            p = Path(base_path) / name
            roots.append(p / 'save')
            roots.append(p / 'save-work')
            profs = p / 'profiles'
            if profs.is_dir():
                for prof in sorted(profs.iterdir()):
                    if prof.is_dir():
                        roots.append(prof / 'saves' / 'save-work')
                        roots.append(prof / 'saves' / 'save')
    for env_key in ('APPDATA', 'LOCALAPPDATA'):
        base = os.environ.get(env_key)
        if base:
            _add_base_roots(base, names)
    data = linux_data_home()
    if data:
        all_names = list(dict.fromkeys([n.lower() for n in names] + list(names)))
        _add_base_roots(data, all_names)
    mac = macos_app_support()
    if mac:
        all_names = list(dict.fromkeys(list(names) + [n.lower() for n in names]))
        _add_base_roots(mac, all_names)
    roots.extend(longshot4_save_roots())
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
    from oot_rando.longshot_v4 import profile_for_save_discovery
    profile = profile_for_save_discovery(mods)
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
    search_roots = [profile / 'saves' / 'save'] if profile else list(save_roots(mods, mods))
    if profile is None:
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
    if profile is not None:
        root = (profile / 'saves').resolve()
        candidates = [candidate for candidate in candidates if candidate.resolve().is_relative_to(root)]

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
    if profile is not None:
        return profile / 'saves' / 'save'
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


def _sanitize_seed_graph(wdata, graph, active_ring_sk):
    """Strip fill-time keyring self-lock guards and filter removed symbols when World updated."""
    known_regions = {r.get('region_name') for r in getattr(wdata, 'regions', ()) if isinstance(r, dict)}
    known_locations = set(getattr(wdata, 'location_table', {}).keys())
    known_items = set(getattr(wdata, 'item_table', {}).keys())
    known_events = set()
    for r in getattr(wdata, 'regions', ()):
        if isinstance(r, dict):
            known_events.update((r.get('events') or {}).keys())
    remake = getattr(wdata, 'remake', None) or {}
    for ev_map in (remake.get('events') or {}).values():
        if isinstance(ev_map, dict):
            known_events.update(ev_map.keys())
    valid_tokens = known_items | known_events

    def _valid_item_token(tok):
        return (
            tok.startswith('Soul (')
            or tok.startswith('Item_Part_')
            or forging.is_forging_component(tok)
            or forging.is_forging_actor(tok)
            or (not valid_tokens)
            or (tok in valid_tokens)
        )

    exits = {}
    for row in (graph.get('exits') or ()):
        if not isinstance(row, (list, tuple)) or len(row) != 3:
            continue
        a, b, items = row
        if a in known_regions and b in known_regions:
            exits[(str(a), str(b))] = {str(it) for it in (items or ()) if _valid_item_token(str(it))}

    # Upgrade legacy conservative Deku Tree dungeon-entrance soul gates to the
    # exact 2-3-1 Deku Scrub Brothers door so Lobby/Slingshot/Compass/Basement
    # checks are in logic as soon as the player can enter Deku Tree.
    dt_entry = exits.get(('KF Outside Deku Tree', 'Deku Tree Lobby'))
    if dt_entry:
        dt_souls = {s for s in dt_entry if s in (
            'Soul (DekuScrub)', 'Soul (Skulltula)', 'Soul (Skullwalltula)',
            'Soul (Region:InsideTheDekuTree)',
        )}
        if dt_souls:
            remaining = dt_entry - dt_souls
            if remaining:
                exits[('KF Outside Deku Tree', 'Deku Tree Lobby')] = remaining
            else:
                exits.pop(('KF Outside Deku Tree', 'Deku Tree Lobby'), None)
            boss_back = exits.get(('Queen Gohma Boss Room', 'Deku Tree Boss Door'))
            if boss_back:
                rem_back = boss_back - dt_souls
                if rem_back:
                    exits[('Queen Gohma Boss Room', 'Deku Tree Boss Door')] = rem_back
                else:
                    exits.pop(('Queen Gohma Boss Room', 'Deku Tree Boss Door'), None)
            scrub_gate = {s for s in dt_souls if s in ('Soul (DekuScrub)', 'Soul (Region:InsideTheDekuTree)')}
            if scrub_gate and 'Deku Tree Before Boss' in known_regions and 'Deku Tree Boss Door' in known_regions:
                exits.setdefault(('Deku Tree Before Boss', 'Deku Tree Boss Door'), set()).update(scrub_gate)

    # Upgrade legacy conservative Dodongo's Cavern dungeon-entrance soul gates
    # to the Upper Lizalfos room so Lobby/Lower Right/Staircase/Climb checks
    # are in logic as soon as the player can enter Dodongo's Cavern.
    dc_entry = exits.get(('Death Mountain', 'Dodongos Cavern Beginning'))
    if dc_entry:
        dc_souls = {s for s in dc_entry if s in (
            'Soul (Beamos)', 'Soul (Lizalfos)', 'Soul (Region:DodongoCavern)',
        )}
        if dc_souls:
            rem_dc = dc_entry - dc_souls
            if rem_dc:
                exits[('Death Mountain', 'Dodongos Cavern Beginning')] = rem_dc
            else:
                exits.pop(('Death Mountain', 'Dodongos Cavern Beginning'), None)
            kd_back = exits.get(('King Dodongo Boss Room', 'Dodongos Cavern Boss Door'))
            if kd_back:
                rem_kd = kd_back - dc_souls
                if rem_kd:
                    exits[('King Dodongo Boss Room', 'Dodongos Cavern Boss Door')] = rem_kd
                else:
                    exits.pop(('King Dodongo Boss Room', 'Dodongos Cavern Boss Door'), None)
            liz_gate = {s for s in dc_souls if s in ('Soul (Lizalfos)', 'Soul (Region:DodongoCavern)')}
            if (
                liz_gate
                and 'Dodongos Cavern Before Upper Lizalfos' in known_regions
                and 'Dodongos Cavern Upper Lizalfos' in known_regions
            ):
                exits.setdefault(
                    ('Dodongos Cavern Before Upper Lizalfos', 'Dodongos Cavern Upper Lizalfos'), set()
                ).update(liz_gate)
                if 'Dodongos Cavern Far Bridge' in known_regions:
                    exits.setdefault(
                        ('Dodongos Cavern Far Bridge', 'Dodongos Cavern Upper Lizalfos'), set()
                    ).update(liz_gate)

    clean_locs = {}
    raw_loc_reqs = graph.get('locations') or {}
    if isinstance(raw_loc_reqs, dict):
        for loc_name, reqs in raw_loc_reqs.items():
            if loc_name not in known_locations and not str(loc_name).startswith('Craft|'):
                continue
            kept = [
                str(it)
                for it in (reqs or ())
                if str(it) not in active_ring_sk and _valid_item_token(str(it))
            ]
            if kept:
                clean_locs[str(loc_name)] = kept

    clean_virtual = {}
    raw_virtual = graph.get('virtual') or {}
    if isinstance(raw_virtual, dict):
        for vkey, members in raw_virtual.items():
            if not isinstance(members, list):
                continue
            is_craft_node = str(vkey).startswith('Craft|')
            kept_m = []
            for m in members:
                ms = str(m)
                if ms.startswith('Souls|'):
                    parts = [p for p in ms.split('|')[1:] if _valid_item_token(p)]
                    if parts:
                        kept_m.append('Souls|' + '|'.join(parts))
                    continue
                _age, base_loc = split_age_member(ms)
                if base_loc.startswith('Region|'):
                    if base_loc[len('Region|'):] in known_regions:
                        kept_m.append(ms)
                elif (
                    base_loc.startswith(('Craft|', 'Item_Part_'))
                    or forging.is_forging_component(base_loc)
                    or forging.is_forging_actor(base_loc)
                    or base_loc in known_locations
                    or base_loc in valid_tokens
                    or (base_loc.startswith('Soul (') and base_loc.endswith(')'))
                ):
                    kept_m.append(ms)
            if is_craft_node or kept_m or not members:
                clean_virtual[str(vkey)] = kept_m
    return exits, clean_locs, clean_virtual


_BANC_ADULT_ZONES = frozenset({'GerudoTrainingGround', 'InsideGanonCastle'})
_BANC_CHILD_ZONES = frozenset({'InsideTheDekuTree', 'DekuTree', 'InsideJabuJabuBelly', 'JabuJabu', 'BottomOfTheWell'})


def infer_banc_age_only(chk=None, meta_row=None, cid=''):
    """Infer strict single-age physical Banc placement ('child' or 'adult'), else None."""
    chk_d = chk if isinstance(chk, dict) else {}
    row_d = meta_row if isinstance(meta_row, dict) else {}
    ident = str(cid or chk_d.get('id') or '').strip()
    nm = str(chk_d.get('name') or chk_d.get('label') or row_d.get('name') or '').strip().lower()
    if nm.endswith('(child)'):
        return 'child'
    if nm.endswith('(adult)'):
        return 'adult'
    for places in (chk_d.get('places'), row_d.get('places')):
        if isinstance(places, list) and places:
            ages = set()
            all_aged = True
            for p in places:
                if not isinstance(p, dict):
                    all_aged = False
                    break
                age = str(p.get('age') or '').strip().lower()
                if age in ('child', 'adult'):
                    ages.add(age)
                else:
                    all_aged = False
                    break
            if all_aged and len(ages) == 1:
                return next(iter(ages))
    folder = ident.split('#', 1)[0] if '#' in ident else ''
    for zone in (folder, str(chk_d.get('zone') or ''), str(row_d.get('zone') or '')):
        if zone in _BANC_ADULT_ZONES:
            return 'adult'
        if zone in _BANC_CHILD_ZONES:
            return 'child'
    return None


def _is_minor_repeatable_row(gid, row):
    if not any(t in gid for t in _REPEATABLE_TAGS):
        return False
    item = str(row.get("item") or "")
    actor = str(row.get("actor") or "")
    return item in _MINOR_REPEATABLE_EXACT or item.startswith(_MINOR_REPEATABLE_PREFIXES) or actor == "Obj_Heart"


class TrackerSession:
    """A session observes one selected save; rollbacks replace its automatic state."""
    def __init__(self, directory, slot, save_path='', live=None, manual_directory=None):
        self.directory = Path(directory)
        self.live, self.live_status = live, ''   # live_memory.LiveGameData, optional
        self.live_bool64 = False
        self.manifest, catalogue = read_artifact(directory)
        self.seed_id, self.slot = self.manifest['seed_id'], slot
        self.checks = catalogue['checks']
        self._unshuffled_ids = frozenset(
            str(c['id'])
            for c in self.checks
            if isinstance(c, dict) and c.get('id') and c.get('randomized') is False
        )
        self.save_path = '' if save_path is None else str(save_path)
        self.manual = ManualTracker(manual_directory if manual_directory is not None else state_dir() / 'tracker',
                                    self.seed_id, slot, [c['id'] for c in self.checks])
        self.metadata = None
        if self.manifest.get('tracking'):
            self.metadata = json.loads((self.directory / 'tracking.json').read_text(encoding='utf-8'))
            self.metadata['_known64'] = set(self.metadata.get('known_bool64', []))
            if self._unshuffled_ids:
                self.metadata['_unshuffled'] = self._unshuffled_ids
        self._lock = threading.RLock()
        self._current_banc = ""
        self._current_area = ""
        self._automatic, self._access = set(), {}
        self._available_ages = {}
        self._dream_trophies = None
        self._minor_b64_map = None
        self._minor_persisted_cache = {}
        self._banc_age_only = {}
        _meta_checks = (self.metadata or {}).get('checks') if isinstance(self.metadata, dict) else None
        _meta_checks = _meta_checks if isinstance(_meta_checks, dict) else {}
        _by_chk_id = {}
        for _chk in self.checks:
            if isinstance(_chk, dict) and _chk.get('id'):
                _cid = str(_chk['id'])
                _by_chk_id[_cid] = _chk
                _inferred = infer_banc_age_only(_chk, _meta_checks.get(_cid), _cid)
                if _inferred:
                    self._banc_age_only[_cid] = _inferred
        for _cid, _mrow in _meta_checks.items():
            if _cid not in self._banc_age_only:
                _inferred = infer_banc_age_only(_by_chk_id.get(_cid), _mrow, _cid)
                if _inferred:
                    self._banc_age_only[_cid] = _inferred
        self._soul_reasons = {}
        self.twins = {}                  # remake check id -> its logic row's id (tracker/check_twins)
        self.game_age = None             # 'child' or 'adult' in the latest save read, None until known
        self.game_map = None             # the map Link is on in the latest save read (Sequence_CurrentBanc)
        self._inventory = (Counter(), set())
        from oot_rando.tracker.dpad_state import default_dpad_state
        self._dpad = default_dpad_state()
        self._keys = dungeon_keys((self.metadata or {}).get('keys'), None)   # 0 found until a save is read
        self._dungeon_items = self._build_dungeon_items(None)
        self._fingerprint = None
        self._last_snapshot = None
        self._logic, self._logic_error, self._fixed, self._earned = None, '', {}, frozenset()
        self._observed, self._goal = False, False
        self._link = 'none'   # see ``link``
        # A rupee or heart kept for later (full wallet or hearts) checks its row off anyway.
        self._check_off_saved = True
        self._source_path = ''
        self._good_summary = None
        active_count = sum(1 for c in self.checks if c.get('id') not in self._unshuffled_ids)
        self._summary = {'status': 'Choose a save to enable automatic tracking.',
                         'updated_at': '', 'automatic': 0, 'available': 0, 'blocked': 0,
                         'unknown': active_count}

    @property
    def check_off_saved(self):
        return self._check_off_saved

    @check_off_saved.setter
    def check_off_saved(self, value):
        with self._lock:
            self._check_off_saved = bool(value)
            self._fingerprint = None             # read the save again

    def _row_collected(self, row, snapshot):
        """A row's own flag, or (check off saved) the flag of its minor reward having dropped."""
        if row.get('collection') and self._collected(row['collection'], snapshot, self.metadata) is True:
            return True
        return bool(self._check_off_saved and row.get('seen')
                    and self._collected(row['seen'], snapshot, self.metadata) is True)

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

    def dpad_state(self):
        """Latest live D-pad equipment & trade-cycle state."""
        with self._lock:
            return dict(self._dpad)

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
            if reward and isinstance(row, dict):
                ware = _resolve_shop_ware_label(row.get('actor'))
                if ware and reward.startswith('Buy '):
                    reward = ware
            # No saved flag to read (an NPC gift, a shop refill, a source left in place
            # that keeps no flag): only a manual tick completes the row.
            untracked = self.metadata is not None and not row.get('collection')
            access = self._access.get(ident, 'unknown')
            target_ident = self.twins.get(ident, ident)
            if ident in self.twins:                  # the logic row of the same place decides
                access = self._access.get(target_ident, access)
            avail_ages = tuple((getattr(self, '_available_ages', None) or {}).get(target_ident, ()))
            banc_only = (getattr(self, '_banc_age_only', None) or {}).get(ident)
            if banc_only and avail_ages:
                avail_ages = tuple(a for a in avail_ages if a == banc_only)
            out = {'completed': completed, 'access': access,
                   'available_ages': avail_ages,
                   'reward': reward, 'source': 'save' if automatic else (
                       'manual' if completed else ''), 'observed': automatic,
                   'untracked': untracked, 'missing_souls': tuple(self._soul_reasons.get(ident, ()))}
            gcap = (getattr(self, '_group_caps', None) or {}).get(target_ident)
            if gcap is not None:
                out['group_key'] = gcap[0]
                out['group_cap'] = gcap[1]
            return out

    def add_collections(self, refs):
        """Save flags found after the seed was made ({check id: {'type', 'hash'}}), for checks
        that had none (Gold Skulltulas named in the Map Tracker's pin editor)."""
        with self._lock:
            rows = (self.metadata or {}).get('checks', {})
            for ident, ref in refs.items():
                if ident in rows and not rows[ident].get('collection'):
                    rows[ident]['collection'] = ref
            self._fingerprint = None             # read the save again with them

    def _get_logic(self):
        if self._logic is not None or self._logic_error:
            return self._logic
        graph = (self.metadata or {}).get('logic')
        if not graph:
            return None
        try:
            from oot_rando.logic.rules import Logic
            from oot_rando.logic.world import World
            from oot_rando.patching.key_adapter import RING_DUNGEONS, ring_item, small_key_item
            from oot_rando.randomizer.full_randomizer import key_ring_folders
            data = World()
            opts = self._dungeon_options()
            seed_key = str(
                (((getattr(self, 'manifest', None) or {}).get('settings') or {}).get('seed'))
                or getattr(self, 'seed_id', '')
                or ''
            )
            ring_folders = set(key_ring_folders(opts, seed_key)) if opts.get('key_rings') else set()
            raw_loc_reqs = graph.get('locations') or {}
            if isinstance(raw_loc_reqs, dict):
                for folder in RING_DUNGEONS:
                    sk = small_key_item(folder)
                    if sum(1 for reqs in raw_loc_reqs.values() if sk in (reqs or ())) >= 15:
                        ring_folders.add(folder)
            active_ring_sk = {small_key_item(f) for f in ring_folders}
            exits, clean_locs, clean_virtual = _sanitize_seed_graph(data, graph, active_ring_sk)
            built = Logic(data, graph.get('settings'), exits, clean_locs)
            built.virtual = clean_virtual
            built.bundles.update({ring_item(f): (small_key_item(f), RING_DUNGEONS[f]) for f in ring_folders})
            if opts.get('multi_piece_forging'):
                from oot_rando.logic.rules import register_forging_rules
                register_forging_rules(built, opts)
            from oot_rando.tracker.logic_upgrader import upgrade_tracker_logic
            upgrade_tracker_logic(getattr(self, 'checks', None), self.metadata, built)
            self._logic = built
            self._fixed = self.fixed_items(
                data,
                self._logic,
                unshuffled_ids=getattr(self, '_unshuffled_ids', None),
                checks_meta=(self.metadata or {}).get('checks'),
                options=opts,
                active_ring_sk=active_ring_sk,
            )
            self._earned = self.earned_items(data, {k: v for k, v in self._fixed.items() if not str(k).startswith('Craft|')})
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

        all_event_names = {
            event
            for region in logic.regions.values()
            for event, _ in region.get('events', ())
        }

        def member_ok(member, age):
            if member.startswith('Souls|'):
                return True
            only, location = split_age_member(member)
            return (not only or only == age) and logic.accessible(state, age_member(age, location))
        result = {}
        banc_only_map = getattr(self, '_banc_age_only', None) or {}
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
                    raw_tokens = [
                        tok
                        for m in members
                        if m.startswith('Souls|')
                        for tok in m.split('|')[1:]
                        if tok
                    ]
                    named = [ev for ev in raw_tokens if ev in all_event_names]
                    if not named:
                        ages = {'child', 'adult'}
                    else:
                        ages = set.intersection(*(events.get(name, set()) for name in named))
                elif row.get('logic') in ('area', 'group'):
                    aged = [m for m in others if split_age_member(m)[0]] or others
                    ages = {age for age in ('child', 'adult') if any(member_ok(m, age) for m in aged)}
                else:
                    ages = {age for age in ('child', 'adult') if all(member_ok(m, age) for m in others)}
            banc_only = banc_only_map.get(gid)
            if banc_only:
                ages &= {banc_only}
            if ages:
                result[gid] = ages
        return result

    def inventory(self):
        """Observed inventory: ({item: level}, items readable in the save, items the seed tracks)."""
        with self._lock:
            counts, known = self._inventory
            tracked = {rule['item'] for rule in (self.metadata or {}).get('inventory', [])}
            tracked |= (set(known) & set(POUCH_ITEM_INT_LEVELS.keys()))
            opts = self._dungeon_options()
            if opts.get('multi_piece_forging'):
                tracked.update(comp.name for comp in forging.active_components(opts))
                tracked.update(f'RandoCraft.{r.id}' for r in forging.active_recipes(opts))
            return dict(counts), set(known), tracked

    def keys(self):
        """``[(dungeon, (found, total) or None, boss key or None)]`` at the latest read."""
        with self._lock:
            return list(self._keys)

    def _dungeon_options(self):
        return _extract_seed_options(getattr(self, 'manifest', None), getattr(self, 'metadata', None))

    def _build_dungeon_items(self, snapshot, observed_checks=None):
        from oot_rando.tracker.dungeon_items import dungeon_items
        return dungeon_items((self.metadata or {}).get('keys'), snapshot, options=self._dungeon_options(), observed_checks=observed_checks)

    def current_area(self):
        """Return (area_label, raw_banc) for the player's current area, or ('', '')."""
        with self._lock:
            return (getattr(self, '_current_area', ''), getattr(self, '_current_banc', ''))

    def dungeon_items(self):
        with self._lock:
            return [dict(row) for row in self._dungeon_items]

    def souls(self):
        """Souls of the seed by zone, with whether each one is owned (see :func:`soul_zones`)."""
        counts, _, _ = self.inventory()
        return soul_zones(self.metadata, counts)

    def dream_trophies(self):
        """Hall of Fallen Foes (Dream World) monster statue progress from the latest save/RAM read."""
        from oot_rando.tracker.dream_trophies import evaluate_dream_trophies
        with self._lock:
            cached = getattr(self, '_dream_trophies', None)
        if isinstance(cached, dict):
            return dict(cached)
        return evaluate_dream_trophies(None)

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
    # The bean salesman is never shuffled: reached as child, the logic has the beans (Ryan, 07/12).
    FIXED_LOCATIONS = ('Master Sword Pedestal', 'ZR Magic Bean Salesman')
    # Beans the logic may also name but no seed places (beans are not shuffled): with the
    # salesman fixed they are never assumed, so a bean spot is red until he is reachable.
    UNPLACED_BEANS = ('Magic Bean', 'Magic Bean Pack')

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
        if (options or {}).get('multi_piece_forging'):
            for rec in forging.active_recipes(options):
                fixed.setdefault(f'Craft|{rec.id}', rec.ap_item)
        from oot_rando.logic.rando_options import GANON_KEY_GOALS
        if (getattr(logic, 'settings', None) or {}).get('shuffle_ganon_bosskey') in GANON_KEY_GOALS:
            # Ganon's Boss Key given on its goal: the logic gets it there (full_randomizer).
            fixed['Gift from Sages'] = 'Boss Key (Ganons Castle)'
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
        """Deku Nuts, Deku Sticks, Shields, and Bombchus as the logic names them: bought in a shop
        ("Buy Deku Nut (5)"…). With the shops' shelves shuffled the logic can never prove a
        purchase, so a check that only these open showed "logic unknown". The save's own flags
        say whether Link ever got them: got one, the logic has it; the flags read and none got,
        it has none (the check is blocked, red) unless the logic earns it another way."""
        for buys, held in STAND_INS:
            if not any(b in referenced for b in buys):
                continue
            # In the 2026 remake, Link cannot hold Bombchus without a Bomb Bag (capacity is 0).
            if 'Bombchu Drop' in buys and not counts.get('Bomb Bag'):
                if 'Bomb Bag' in known or any(item in known for item in held):
                    known.update(buys)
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
        if 'Buy Magic Bean' in fixed.values():
            events |= set(TrackerSession.UNPLACED_BEANS)
        return frozenset(events | set(fixed.values()))

    def _availability(self, snapshot, metadata, *, automatic=None):
        soul_reasons = {}
        logic = self._get_logic()
        lock = getattr(self, '_lock', None)
        if logic is None:
            if lock is not None:
                with lock:
                    self._soul_reasons = {}
            else:
                self._soul_reasons = {}
            return {}
        counts, known = self.observed_inventory(snapshot, metadata)
        bools_map = snapshot.get("bool") if isinstance(snapshot, dict) else None
        if isinstance(bools_map, dict) and bools_map:
            for h_w2 in (0xB5031190, 0xAFA4BB52):
                if h_w2 in bools_map:
                    known.add("Progressive Wallet")
                    if bools_map[h_w2] is True:
                        counts["Progressive Wallet"] = max(int(counts.get("Progressive Wallet", 0)), 2)
            for h_w1 in (0xD1360DE8, 0x2D2C874B):
                if h_w1 in bools_map:
                    known.add("Progressive Wallet")
                    if bools_map[h_w1] is True:
                        counts["Progressive Wallet"] = max(int(counts.get("Progressive Wallet", 0)), 1)
            for h_gc in (0x0E6264C7, 0xFEB4D56B):
                if h_gc in bools_map:
                    known.add("Gerudo Membership Card")
                    if bools_map[h_gc] is True:
                        counts["Gerudo Membership Card"] = max(int(counts.get("Gerudo Membership Card", 0)), 1)
            if 0x170B5DF2 in bools_map:
                known.add("Rutos Letter")
                if bools_map[0x170B5DF2] is True:
                    counts["Rutos Letter"] = max(int(counts.get("Rutos Letter", 0)), 1)
            for song_name, song_hash in _SONG_ISGET_HASHES:
                if song_hash in bools_map:
                    known.add(song_name)
                    if bools_map.get(song_hash) is True:
                        counts[song_name] = max(int(counts.get(song_name, 0)), 1)
            if 0x5E86FB4D in bools_map:
                known.add("Scarecrow Song")
                if bools_map[0x5E86FB4D] is True:
                    counts["Scarecrow Song"] = max(int(counts.get("Scarecrow Song", 0)), 1)
            if 0x69EC28BE in bools_map:
                known.add("Bow")
                if bools_map[0x69EC28BE] is True:
                    counts["Bow"] = max(int(counts.get("Bow", 0)), 1)
            for arrow_item, arrow_hashes in (
                ("Fire Arrows", (0x4DB7EAE0, 0x936068B2, 0xD9561910)),
                ("Ice Arrows", (0x5C8F3099, 0x415BEBBE, 0xE0057EF6)),
                ("Light Arrows", (0x8637BAB4, 0x5DC7055D, 0xC9FD4A75)),
            ):
                if any(h in bools_map for h in arrow_hashes):
                    known.add(arrow_item)
                    if any(bools_map.get(h) is True for h in arrow_hashes):
                        counts[arrow_item] = max(int(counts.get(arrow_item, 0)), 1)
        # Observed, completed sources can confirm cumulative counts (e.g. keys already spent).
        # They must never add rewards from unchecked locations.
        observed_counts = Counter()
        if automatic is not None:
            checks_map = metadata['checks']
            for gid in automatic:
                row = checks_map.get(gid)
                if isinstance(row, dict) and row.get('item'):
                    observed_counts[row['item']] += 1
        else:
            for gid, row in metadata['checks'].items():
                ref = row.get('collection')
                if ref and self._collected(ref, snapshot, metadata) is True and row.get('item'):
                    observed_counts[row['item']] += 1
        mf = getattr(self, "manifest", None)
        start_hc, start_hp = count_starting_hearts(mf)
        for item, amount in observed_counts.items():
            if item.startswith(('Small Key (', 'Small Key Ring (', 'Boss Key (')) or item in (
                    'Gold Skulltula Token', 'Heart Container', 'Piece of Heart'):
                counts[item] = max(counts[item], amount)
        self.saved_counts(snapshot, metadata, logic.referenced, counts, known)
        opts_cur = self._dungeon_options()
        _apply_dungeon_keys(counts, known, metadata, snapshot, observed_counts, options=opts_cur)
        apply_pouch_int_items(snapshot, counts, known)
        apply_forging_snapshot_items(snapshot, counts, known, options=opts_cur)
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
        _enforce_rutos_letter_bottle_gate(counts, known, snapshot)
        self.stand_ins(counts, known, logic.referenced)
        _apply_dungeon_keys(counts, known, metadata, snapshot, observed_counts)
        placements = {location: None for location in logic.location_names()}
        placements.update({location: None for location in logic.virtual})
        placements.update(getattr(self, '_fixed', None) or {})
        state, available, _ = logic.sweep(placements, logic.new_state(dict(counts)))
        # Missing counters/flags are uncertainty, not proof that a check is blocked.
        optimistic = dict(counts)
        for item in logic.referenced - known - (getattr(self, '_earned', None) or frozenset()):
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
            elif row.get('logic') in ('area', 'group'):
                # An area-wide or grouped source is proven only when its whole set is.
                # When part of the set is reachable now, the source may be: "partial".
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
        has_real_regions = isinstance(getattr(logic, 'regions', None), dict)
        ages_by_gid = {}
        if has_real_regions:
            reachable_gids = {gid for gid, val in result.items() if val in ('available', 'partial')}
            ages_by_gid = self._ages_in_state(logic, state, metadata, only_gids=reachable_gids)
            banc_only_map = getattr(self, '_banc_age_only', None) or {}
            suspect_banc_gids = {
                gid for gid, banc_only in banc_only_map.items()
                if banc_only
                and gid in result
                and self.logic_location(gid, metadata['checks'][gid]) in known_locations
                and (
                    (result[gid] in ('available', 'partial') and banc_only not in ages_by_gid.get(gid, ()))
                    or result[gid] == 'unknown'
                )
            }
            if suspect_banc_gids:
                ages_best_by_gid = self._ages_in_state(logic, best, metadata, only_gids=suspect_banc_gids)
                for gid in suspect_banc_gids:
                    banc_only = banc_only_map[gid]
                    result[gid] = 'unknown' if banc_only in ages_best_by_gid.get(gid, ()) else 'blocked'
        from oot_rando.tracker.logic_upgrader import compute_group_cardinality_caps
        if automatic is not None:
            auto_done_ids = set(automatic)
        else:
            auto_done_ids = {
                gid for gid, row in metadata['checks'].items()
                if row.get('collection') and self._collected(row['collection'], snapshot, metadata) is True
            }
        manual_done_ids = set(getattr(getattr(self, 'manual', None), 'completed', ()) or ())
        group_caps = compute_group_cardinality_caps(
            logic, state, best, metadata, auto_done_ids | manual_done_ids, result
        )
        soul_reasons = self._missing_souls(logic, placements, counts, known, metadata, result)
        bools = (snapshot.get('bool') or {}) if isinstance(snapshot, dict) else {}
        enums = (snapshot.get('enum') or {}) if isinstance(snapshot, dict) else {}
        if enums or bools:
            dc_cleared = (
                enums.get(_STONE_OF_FIRE_QUEST_ENUM) == _STONE_OF_FIRE_COMPLETE_VAL
                or bools.get(_STONE_OF_FIRE_EXP_BOOL) is True
            )
            if not dc_cleared and 'Market#shop#Shop_BombBundle_01#4' in result:
                result['Market#shop#Shop_BombBundle_01#4'] = 'blocked'
            if bools.get(_GOT_BLUE_FIRE_BOOL) is not True:
                for bf_gid in (
                    'Market#shop#Shop_Bottle_BlueFire#4',
                    'KakarikoVillage#shop#Shop_Bottle_BlueFire#4',
                ):
                    if bf_gid in result:
                        result[bf_gid] = 'blocked'
        latest_avail_ages = {
            gid: tuple(sorted(ages))
            for gid, ages in ages_by_gid.items()
            if result.get(gid) in ('available', 'partial')
        }
        if lock is not None:
            with lock:
                self._group_caps = group_caps
                self._soul_reasons = soul_reasons
                self._latest_avail_ages = latest_avail_ages
                self._available_ages = dict(latest_avail_ages)
        else:
            self._group_caps = group_caps
            self._soul_reasons = soul_reasons
            self._latest_avail_ages = latest_avail_ages
            self._available_ages = dict(latest_avail_ages)
        return result

    def _ages_in_state(self, logic, state, metadata, only_gids=None):
        """Return {check id: {'child', 'adult'}} reachable in ``state`` with current items."""
        from oot_rando.logic.rules import age_member, split_age_member
        regions_map = getattr(logic, 'regions', None)
        if not isinstance(regions_map, dict):
            return {}
        all_event_names = {
            event
            for region in regions_map.values()
            for event, _ in region.get('events', ())
        }
        events = {}
        for region_name, region in regions_map.items():
            for event, rule in region['events']:
                for age in ('child', 'adult'):
                    if region_name in state.reached[age] and rule(state, state.counts, age):
                        events.setdefault(event, set()).add(age)
        mem_cache = {}

        def member_ok(member, age):
            key = (member, age)
            if key not in mem_cache:
                if member.startswith('Souls|'):
                    mem_cache[key] = all(state.counts.get(item, 0) >= 1 for item in member.split('|')[1:])
                else:
                    only, loc_name = split_age_member(member)
                    mem_cache[key] = (not only or only == age) and logic.accessible(state, age_member(age, loc_name))
            return mem_cache[key]

        result = {}
        banc_only_map = getattr(self, '_banc_age_only', None) or {}
        for gid, row in ((metadata or {}).get('checks') or {}).items():
            if only_gids is not None and gid not in only_gids:
                continue
            location = self.logic_location(gid, row)
            if not location:
                continue
            members = logic.virtual.get(location)
            if members is None:
                ages = {age for age in ('child', 'adult') if logic.accessible(state, age_member(age, location))}
            else:
                guards = [m for m in members if m.startswith('Souls|')]
                others = [m for m in members if not m.startswith('Souls|')]
                if not others:
                    if not all(member_ok(g, 'child') for g in guards):
                        ages = set()
                    else:
                        raw_tokens = [tok for m in guards for tok in m.split('|')[1:] if tok]
                        named = [ev for ev in raw_tokens if ev in all_event_names]
                        if not named:
                            ages = {'child', 'adult'}
                        else:
                            ages = set.intersection(*(events.get(name, set()) for name in named))
                elif not all(member_ok(g, 'child') for g in guards):
                    ages = set()
                elif row.get('logic') in ('area', 'group'):
                    aged = [m for m in others if split_age_member(m)[0]] or others
                    ages = {age for age in ('child', 'adult') if any(member_ok(m, age) for m in aged)}
                else:
                    ages = {age for age in ('child', 'adult') if all(member_ok(m, age) for m in others)}
            banc_only = banc_only_map.get(gid)
            if banc_only:
                ages &= {banc_only}
            if ages:
                result[gid] = ages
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
        if row.get('logic') == 'junk':
            from oot_rando.game.extra_sources import KNOWN_SOURCE_LOCATIONS
            from oot_rando.game.remake_world import CHEST_RULE_EVENTS, KNOWN_CHEST_LOCATIONS, REMAKE_ONLY_CHESTS
            mapped = KNOWN_SOURCE_LOCATIONS.get(gid) or KNOWN_CHEST_LOCATIONS.get(gid)
            if mapped:
                return mapped
            if gid in REMAKE_ONLY_CHESTS and gid in CHEST_RULE_EVENTS:
                return row.get('location') or f'Remake|{gid}'
            if gid.startswith('scrub#'):
                return gid[6:]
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

    def _minor_repeatable_map(self):
        cached = getattr(self, '_minor_b64_map', None)
        if cached is not None:
            return cached
        out = {}
        checks_meta = ((getattr(self, 'metadata', None) or {}).get('checks') or {})
        for gid, row in checks_meta.items():
            if not isinstance(row, dict) or not _is_minor_repeatable_row(gid, row):
                continue
            col = row.get('collection')
            ident = gid.rsplit('#', 1)[-1] if '#' in gid else ''
            if isinstance(col, dict) and col.get('type') == 'bool' and col.get('hash') and ident.isdigit():
                try:
                    out[gid] = (int(ident), int(col['hash']))
                except (TypeError, ValueError):
                    pass
        self._minor_b64_map = out
        return out

    def _minor_persist_path(self):
        man = getattr(self, 'manual', None)
        mpath = getattr(man, 'path', None)
        if mpath is not None:
            return Path(mpath).parent / 'minor_repeatables.json'
        mdir = getattr(man, 'directory', None) or getattr(man, '_directory', None)
        if mdir:
            return Path(mdir) / 'minor_repeatables.json'
        return None

    def _minor_bucket_key(self):
        seed = str(getattr(self, 'seed_id', '') or 'seed')
        sp = str(getattr(self, 'save_path', '') or '').strip()
        if sp:
            p = Path(sp)
            slot_key = p.parent.name if p.parent.name.startswith('slot_') else p.name
        else:
            slot_key = str(getattr(self, 'slot', 'live') or 'live')
        return f'{seed}:{slot_key}'

    def _load_persisted_minor(self, bucket_key):
        cache = getattr(self, '_minor_persisted_cache', None)
        if not isinstance(cache, dict):
            cache = {}
            self._minor_persisted_cache = cache
        if bucket_key in cache:
            return cache[bucket_key]
        pf = self._minor_persist_path()
        loaded = set()
        if pf is not None and pf.is_file():
            try:
                raw = json.loads(pf.read_text(encoding='utf-8'))
                if isinstance(raw, dict):
                    vals = raw.get(bucket_key)
                    if vals is None:
                        vals = raw.get(str(getattr(self, 'seed_id', '') or ''))
                    if isinstance(vals, list):
                        loaded = {str(x) for x in vals if x}
            except Exception:
                loaded = set()
        cache[bucket_key] = loaded
        return loaded

    def _save_persisted_minor(self, bucket_key, values):
        pf = self._minor_persist_path()
        if pf is None:
            return
        try:
            pf.parent.mkdir(parents=True, exist_ok=True)
            doc = {}
            if pf.is_file():
                raw = json.loads(pf.read_text(encoding='utf-8'))
                if isinstance(raw, dict):
                    doc = raw
            doc[bucket_key] = sorted(values)
            tmp = pf.with_suffix('.tmp')
            tmp.write_text(json.dumps(doc, indent=2), encoding='utf-8')
            tmp.replace(pf)
        except Exception:
            pass

    def _promote_minor_repeatables(self, snapshot):
        """Promote room-scoped bool64 hits for minor repeatable consumables into Rando.Check bools."""
        if not isinstance(snapshot, dict) or not getattr(self, 'metadata', None):
            return ''
        minor_map = self._minor_repeatable_map()
        if not minor_map:
            return ''
        bool_dict = snapshot.setdefault('bool', {})
        b64_dict = snapshot.get('bool64') or {}
        bucket_key = self._minor_bucket_key()
        persisted = self._load_persisted_minor(bucket_key)
        if persisted:
            checks_meta = self.metadata.get('checks') or {}
            any_native_done = any(
                isinstance(r.get('collection'), dict)
                and r['collection'].get('type') == 'bool'
                and bool_dict.get(int(r['collection']['hash'])) is True
                for r in checks_meta.values()
                if isinstance(r, dict) and r.get('collection')
            )
            any_b64_now = any(b64_dict.get(b64_h) is True for b64_h, _ in minor_map.values())
            if not any_native_done and not any_b64_now:
                persisted.clear()
                self._save_persisted_minor(bucket_key, persisted)
        dirty = False
        for gid, (b64_h, bool_h) in minor_map.items():
            if bool_dict.get(bool_h) is True:
                continue
            if b64_dict.get(b64_h) is True or gid in persisted:
                bool_dict[bool_h] = True
                if gid not in persisted:
                    persisted.add(gid)
                    dirty = True
        if dirty:
            self._save_persisted_minor(bucket_key, persisted)
        return f':m{len(persisted)}' if persisted else ''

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
            "strings": dict(live.get("strings") or {}),
            "vectors": dict(live.get("vectors") or {}),
            "sha256": live["sha256"],
            "mtime_ns": int(time.time() * 1e9),
        }
        if isinstance(live.get("hos_game"), dict):
            hos_g = live["hos_game"]
            snap["hos_game"] = dict(hos_g)
            if not snap["strings"].get(CURRENT_BANC_STR_HASH) and hos_g.get("map"):
                snap["strings"][CURRENT_BANC_STR_HASH] = str(hos_g["map"])
            if not snap["vectors"].get(PLAYER_CURRENT_POS_VEC_HASH) and isinstance(hos_g.get("pos"), (list, tuple)) and len(hos_g["pos"]) == 3:
                snap["vectors"][PLAYER_CURRENT_POS_VEC_HASH] = tuple(float(x) for x in hos_g["pos"])
        extra = self._promote_minor_repeatables(snap)
        digest = live["sha256"]
        if extra:
            snap["sha256"] = f"{digest}{extra}"
            digest = f"{digest}{extra}"
        return snap, digest

    def _manual_checked_ids(self):
        manual_obj = getattr(self, "manual", None)
        if manual_obj is None:
            return set()
        for attr in ("completed", "checked"):
            raw_manual = getattr(manual_obj, attr, None)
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
        unshuffled = getattr(self, "_unshuffled_ids", frozenset()) or frozenset()
        with self._lock:
            counts, known = Counter(self._inventory[0]), set(self._inventory[1])
            auto_done = set(self._automatic) - unshuffled
            slot_name = getattr(self, "_last_slot_name", "Live") or "Live"
            mtime_ns = int(getattr(self, "_last_mtime_ns", 0) or 0)
            observed = bool(self._observed)
            dungeons = [dict(row) for row in self._dungeon_items]
        checks_map = (self.metadata or {}).get("checks") or {}
        manual_extra = {
            gid for gid in (self._manual_checked_ids() - auto_done)
            if gid in checks_map and gid not in unshuffled
        }
        total = sum(1 for gid in checks_map if gid not in unshuffled)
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
            dungeon_items=dungeons,
        )

    def _load_disk_snapshot_cached(self, path):
        """Read ``progress.sav`` from disk only when its ``(resolved_path, mtime_ns, size, ino)`` changes."""
        p = Path(path)
        try:
            st = p.stat()
        except OSError:
            self._disk_snapshot_cache = None
            return load_snapshot(path)
        key = (str(p.resolve()), st.st_mtime_ns, st.st_size, getattr(st, 'st_ino', 0), id(load_snapshot))
        cached = getattr(self, '_disk_snapshot_cache', None)
        if cached is not None and cached[0] == key:
            return _clone_snapshot(cached[1])
        snap = load_snapshot(path)
        self._disk_snapshot_cache = (key, _clone_snapshot(snap))
        return snap

    def refresh(self):
        """Called off the Tk thread. Invalid reads retain the last good display."""
        path = str(self.save_path).strip()
        if not self.metadata:
            with self._lock:
                self.live_connected = False
            return self._failure('This old seed has no tracking data. Generate a new seed.')
        marker = self.metadata.get('seed_marker')
        live_digest, self.live_status = None, ''
        live_now = False
        retained_end_of_run = False
        try:
            if not path:
                snapshot, live_digest = self._live_only_snapshot(marker)
                live_now = bool(live_digest)
                if snapshot is None:
                    prev_lo = getattr(self, "_last_live_only", None)
                    if prev_lo and marker and prev_lo[0] == int(marker):
                        snapshot = _clone_snapshot(prev_lo[1])
                        retained_end_of_run = True
                        token = ("live-only", snapshot["sha256"], "retained")
                    else:
                        with self._lock:
                            self.live_connected = False
                            self._link = 'none'
                        return self._failure('Choose the progress.sav file of the game to track.')
                else:
                    self._last_live_only = (int(marker), _clone_snapshot(snapshot), live_digest)
                    token = ("live-only", snapshot["sha256"], live_digest)
                resolved_path = ""
            else:
                missing_disk_save = False
                disk_save_error = None
                try:
                    snapshot = self._load_disk_snapshot_cached(path)
                except (FileNotFoundError, OSError, ValueError) as exc:
                    if self.live is None:
                        raise
                    snapshot = {'bool': {}}
                    missing_disk_save = True
                    disk_save_error = exc
                if not marker or snapshot['bool'].get(int(marker)) is not True:
                    live_snap, live_digest = self._live_only_snapshot(marker)
                    live_now = bool(live_digest)
                    if live_snap is None:
                        if missing_disk_save:
                            raise disk_save_error
                        with self._lock:
                            self.live_connected = False
                            self._link = 'other'
                        return self._failure('This save is not linked to this seed. Start a new game with this seed.', reset=True)
                    snapshot = live_snap
                    self._last_live_only = (int(marker), _clone_snapshot(snapshot), live_digest)
                    resolved_path = ""
                    token = ("live-only", snapshot["sha256"], live_digest)
                else:
                    resolved_path = str(Path(path).resolve())
                    disk_extra = self._promote_minor_repeatables(snapshot)
                    disk_sha = f"{snapshot['sha256']}{disk_extra}" if disk_extra else snapshot["sha256"]
                    if self.live is not None:
                        live_digest = self._merge_live(snapshot, int(marker))
                        live_now = bool(live_digest)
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
            with self._lock:
                self.live_connected = live_now
                prev_area = getattr(self, "_current_area", "")
            area_label, raw_banc = resolve_current_area(
                snapshot.get('strings') or {},
                prev_area=prev_area,
                vectors_map=snapshot.get('vectors'),
            )
            with self._lock:
                self._current_banc = raw_banc
                self._current_area = area_label
                self.game_age = played_age(snapshot) or self.game_age
            manual_ids = self._manual_checked_ids()
            full_token = (token, tuple(sorted(manual_ids)))
            with self._lock:
                if full_token == self._fingerprint:
                    if self._good_summary:
                        self._summary = dict(self._good_summary)
                    return dict(self._summary)
            from oot_rando.tracker.dream_trophies import evaluate_dream_trophies
            dream_trophies = evaluate_dream_trophies(snapshot)
            automatic = {gid for gid, row in self.metadata['checks'].items() if self._row_collected(row, snapshot)}
            goal_key = self.metadata.get('goal_marker')
            goal = bool(goal_key) and snapshot['bool'].get(int(goal_key)) is True
            access = self._availability(snapshot, self.metadata, automatic=automatic)
            inv_counts, inv_known, _done_total = resolve_snapshot_inventory(
                snapshot,
                self.metadata,
                self.manifest,
                automatic_checks=automatic,
                manual_checked=manual_ids,
                tracked_items=self.tracked_items(),
            )
            inventory = (inv_counts, inv_known)
            keys = dungeon_keys(self.metadata.get('keys'), snapshot)
            obs_for_dungeons = Counter()
            for gid in automatic:
                row = (self.metadata.get('checks') or {}).get(gid) or {}
                if not isinstance(row, dict):
                    continue
                if is_trap_check(row.get('item', ''), row.get('actor', ''), row.get('reward', '')):
                    continue
                if row.get('item'):
                    obs_for_dungeons[row['item']] += 1
            dungeons = self._build_dungeon_items(snapshot, obs_for_dungeons)
            mtime_val = int(snapshot.get('mtime_ns') or 0)
            stamp = datetime.fromtimestamp(mtime_val / 1e9).strftime('%H:%M:%S') if mtime_val > 0 else datetime.now().strftime('%H:%M:%S')
            status = 'Synced with end-of-run snapshot' if retained_end_of_run else 'Synced with the latest save'
            if live_digest:
                stamp = datetime.now().strftime('%H:%M:%S')
                status = 'Real time (game memory)' + ('' if self.live_bool64 else ' • chests at the latest save')
            elif self.live_status:
                status += ' • real time unavailable: ' + self.live_status
            if self._logic_error:
                status += ' • accessibility unavailable: ' + self._logic_error
            elif not self.metadata.get('logic'):
                status += ' · accessibility not available for this seed'
            slot_lbl = Path(path).parent.name if (path and Path(path).parent.name.startswith("slot_")) else "Live"
            unshuffled = getattr(self, '_unshuffled_ids', frozenset()) or frozenset()
            active_ids = [c['id'] for c in self.checks if c.get('id') not in unshuffled]
            from oot_rando.tracker.dpad_state import read_dpad_state
            dpad_info = read_dpad_state(snapshot)
            with self._lock:
                self._automatic, self._access = automatic, access
                self._goal = self._goal or goal
                self._dream_trophies = dream_trophies
                self._dpad = dpad_info
                self._inventory = inventory
                self._keys = keys
                self._dungeon_items = dungeons
                self._last_slot_name = slot_lbl
                self._last_mtime_ns = mtime_val
                self.game_age = played_age(snapshot) or self.game_age
                self.game_map = played_map(snapshot) or self.game_map
                self._fingerprint, self._observed, self._source_path = full_token, True, path
                self._last_snapshot = _clone_snapshot(snapshot)
                self._link = 'linked'
                self._summary = {
                    'status': status,
                    'updated_at': stamp,
                    'automatic': len(automatic - unshuffled) if unshuffled else len(automatic),
                    'available': sum(v == 'available' for k, v in access.items() if k not in unshuffled),
                    'blocked': sum(v == 'blocked' for k, v in access.items() if k not in unshuffled),
                    'unknown': sum(access.get(cid, 'unknown') == 'unknown' for cid in active_ids),
                }
                self._good_summary = dict(self._summary)
                return dict(self._summary)
        except (OSError, ValueError, KeyError) as error:
            return self._failure('Lecture indisponible : ' + str(error))

    def _merge_live(self, snapshot, marker):
        """Overlay the running game's bools on the save's; None when not usable.

        Live bools are used only when the running game also carries this seed's marker
        (title screen, another seed or a game not started: save only). The live Bool64bitKey
        flags replace the save's when they could be read; otherwise they stay from the save.
        """
        from oot_rando.tracker.live_memory import LiveUnavailable
        try:
            live = self.live.snapshot()
        except LiveUnavailable as error:
            self.live_status = str(error)
            return None
        if live['bool'].get(marker) is not True:
            self.live_status = 'the running game is not this seed\'s'
            return None
        snapshot['bool'] = {**snapshot['bool'], **live['bool']}
        self.live_bool64 = live.get('bool64_complete', False)
        if self.live_bool64:
            snapshot['bool64'] = live['bool64']
        if isinstance(live.get('int'), dict):
            snapshot['int'] = {**(snapshot.get('int') or {}), **live['int']}
        if isinstance(live.get('enum'), dict):
            snapshot['enum'] = {**(snapshot.get('enum') or {}), **live['enum']}
        if live.get('strings'):
            snapshot.setdefault('strings', {}).update(live['strings'])
        if isinstance(live.get('vectors'), dict):
            snapshot['vectors'] = {**(snapshot.get('vectors') or {}), **live['vectors']}
        if isinstance(live.get('hos_game'), dict):
            hos_g = live['hos_game']
            snapshot['hos_game'] = dict(hos_g)
            if hos_g.get('map') and not (snapshot.get('strings') or {}).get(CURRENT_BANC_STR_HASH):
                snapshot.setdefault('strings', {})[CURRENT_BANC_STR_HASH] = str(hos_g['map'])
            if isinstance(hos_g.get('pos'), (list, tuple)) and len(hos_g['pos']) == 3 and not (snapshot.get('vectors') or {}).get(PLAYER_CURRENT_POS_VEC_HASH):
                snapshot.setdefault('vectors', {})[PLAYER_CURRENT_POS_VEC_HASH] = tuple(float(x) for x in hos_g['pos'])
        extra = self._promote_minor_repeatables(snapshot)
        digest = live['sha256']
        return f"{digest}{extra}" if extra else digest

    def _failure(self, message, reset=False):
        unshuffled = getattr(self, '_unshuffled_ids', frozenset()) or frozenset()
        active_count = sum(1 for c in self.checks if c.get('id') not in unshuffled)
        with self._lock:
            # A different slot must never inherit collection from the previous one.
            if reset or (self._source_path and str(self.save_path).strip() != self._source_path):
                self._automatic, self._access, self._soul_reasons = set(), {}, {}
                self._available_ages = {}
                self._dream_trophies = None
                self._inventory = (Counter(), set())
                self._keys = {}
                self._dungeon_items = []
                self._current_area = ''
                self._current_banc = ''
                self.game_age = ''
                self.game_map = ''
                self._last_snapshot = None
                from oot_rando.tracker.dpad_state import default_dpad_state
                self._dpad = default_dpad_state()
                self._goal = False
                self._fingerprint, self._observed, self._source_path = None, False, ''
                self._good_summary = None
                self._summary.update(updated_at='', automatic=0, available=0, blocked=0, unknown=active_count)
            self._summary['status'] = message + (' · last state kept' if self._observed else '')
            return dict(self._summary)
