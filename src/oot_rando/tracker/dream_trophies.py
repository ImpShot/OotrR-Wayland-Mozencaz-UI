"""2026 Ocarina of Time Remake — Dream World 'Hall of Fallen Foes' (EnemyMuseum) Trophy Tracker.

Canonical 84-pedestal catalog extracted from:
- ``Banc/DreamWorld/EnemyMuseum_Static.bcett.byml.zs`` (all 84 ``Land_Dream_EnemyPedestalPlate_*``
  and ``Enemy_*_Dictionary`` statue placements, ordered by gallery wing)
- ``GameData/GameDataList.Product.110.byml.zs`` (``HaveDefeatedEnemy_*`` BoolExp definitions and
  per-enemy ``Int`` kill-counter hashes, plus ``Bool`` ``0xE3A931BD`` for the Shadow/Spirit Stalfos pair)
- ``Pack/Actor/Enemy_*_Dictionary.pack.zs`` (``PictureBookParam`` ``HasTimeTrial`` & ``LocationShort``,
  cross-checked against actual ``Banc/`` actor spawns)
- ``Mals/USen.Product.110.sarc.zs`` (``ActorMsg/Enemy.msbt`` & ``Npc_Dream.msbt``)

Works purely from ``snapshot['int']`` and ``snapshot['bool']`` (both ``progress.sav`` and live
``LiveGameData`` RAM on Linux and Windows), with zero runtime ``.nup`` dependency.
"""
from __future__ import annotations

from typing import Any

DREAMWORLD_DEFEATED_ENEMY_NUM_HASH = 0xDCFCAC54  # DreamWorld_DefeatedEnemyNum
DREAMWORLD_UNOPENED_ENEMY_NUM_HASH = 0x45A18F7E  # DreamWorld_UnopendEnemyNum (DefaultValue = 84)
TOTAL_DREAM_TROPHIES = 84

LOCATION_LABELS: dict[str, str] = {
    "KokiriForest": "Kokiri Forest",
    "LostWood": "Lost Woods",
    "SacredForestMeadow": "Sacred Forest Meadow",
    "HyruleField": "Hyrule Field",
    "LonLonRanch": "Lon Lon Ranch",
    "Market": "Market",
    "TimeTemple": "Temple of Time",
    "HyruleCastle": "Hyrule Castle",
    "KakarikoVillage": "Kakariko Village",
    "Graveyard": "Graveyard",
    "DeathMountainTrail": "Death Mountain Trail",
    "GoronCity": "Goron City",
    "DeathMountainCrater": "Death Mountain Crater",
    "ZoraRiver": "Zora's River",
    "ZoraDomain": "Zora's Domain",
    "ZoraFountain": "Zora's Fountain",
    "LakeHylia": "Lake Hylia",
    "GerudoValley": "Gerudo Valley",
    "GerudoFortress": "Gerudo Fortress",
    "HountedWasteland": "Haunted Wasteland",
    "DesertColossus": "Desert Colossus",
    "GanonCastle": "Outside Ganon's Castle",
    "InsideTheDekuTree": "Deku Tree",
    "DodongoCavern": "Dodongo's Cavern",
    "InsideJabuJabuBelly": "Jabu-Jabu's Belly",
    "ForestTemple": "Forest Temple",
    "FireTemple": "Fire Temple",
    "WaterTemple": "Water Temple",
    "ShadowTemple": "Shadow Temple",
    "SpiritTemple": "Spirit Temple",
    "BottomOfTheWell": "Bottom of the Well",
    "IceCavern": "Ice Cavern",
    "GerudoTrainingGround": "Gerudo Training Ground",
    "InsideGanonCastle": "Ganon's Castle",
}

# Tuple schema:
# (id, display_name, category, gallery_wing, int_hashes, required_bool_hash, location_keys)
# Categories: "Monster" (59), "Miniboss" (15), "Boss" (10) -> 84 total pedestals.
DREAM_TROPHY_CATALOG: tuple[
    tuple[str, str, str, str, tuple[int, ...], int | None, tuple[str, ...]],
    ...,
] = (
    # --- 1. Forest Gallery (15) ---
    ("Enemy_Scrub_Mad", "Mad Scrub", "Monster", "Forest Gallery", (0xD1B8C5CD,), None, ("SacredForestMeadow", "KokiriForest")),
    ("Enemy_Dekubaba", "Deku Baba", "Monster", "Forest Gallery", (0x4A37FB5D,), None, ("InsideTheDekuTree", "KokiriForest")),
    ("Enemy_Gohma_Larva", "Gohma Larva", "Monster", "Forest Gallery", (0xC9FDD347,), None, ("InsideTheDekuTree",)),
    ("Enemy_Scrub_Deku", "Deku Scrub", "Monster", "Forest Gallery", (0xAE3DDB40,), None, ("InsideTheDekuTree",)),
    ("Enemy_SkullKid", "Skull Kid", "Monster", "Forest Gallery", (0x56AA5977,), None, ("LostWood",)),
    ("Enemy_Wolfos", "Wolfos", "Miniboss", "Forest Gallery", (0x8E7FA890,), None, ("SacredForestMeadow", "ForestTemple")),
    ("Enemy_MiddleBoss_Poe_Meg", "Meg, Firstborn", "Miniboss", "Forest Gallery", (0x1381A973,), None, ("ForestTemple",)),
    ("Enemy_Stalfos_Weak", "Stalfos", "Miniboss", "Forest Gallery", (0x8B5B9983,), None, ("ForestTemple",)),
    ("Enemy_DungeonBoss_Gohma", "Queen Gohma", "Boss", "Forest Gallery", (0xEE850AD3,), None, ("InsideTheDekuTree",)),
    ("Enemy_DungeonBoss_PhantomGanon", "Phantom Ganon", "Boss", "Forest Gallery", (0xC9175B2A,), None, ("ForestTemple",)),
    ("Enemy_Floormaster", "Floormaster", "Monster", "Forest Gallery", (0x49B2B9DB,), None, ("ForestTemple", "ShadowTemple")),
    ("Enemy_Poe_Joelle", "Jo, Second Born", "Monster", "Forest Gallery", (0xD6A7672B,), None, ("ForestTemple",)),
    ("Enemy_Poe_Beth", "Beth, Third Born", "Monster", "Forest Gallery", (0xE4E1E1A1,), None, ("ForestTemple",)),
    ("Enemy_Poe_Amy", "Amy, Fourth Born", "Monster", "Forest Gallery", (0xF0AD6EBF,), None, ("ForestTemple",)),
    ("Enemy_Wallmaster", "Wallmaster", "Monster", "Forest Gallery", (0xC5FBBDAA,), None, ("ForestTemple", "BottomOfTheWell")),

    # --- 2. Hyrule & Ganon's Castle Gallery (12) ---
    ("Enemy_Stalchild", "Stalchild", "Monster", "Hyrule & Ganon Gallery", (0x361B83AD,), None, ("HyruleField",)),
    ("Enemy_Skulltula", "Skulltula", "Monster", "Hyrule & Ganon Gallery", (0xDCCA4695,), None, ("InsideTheDekuTree", "ForestTemple")),
    ("Enemy_Skulltula_Gold", "Gold Skulltula", "Monster", "Hyrule & Ganon Gallery", (0x080C4764,), None, ("KakarikoVillage", "InsideTheDekuTree")),
    ("Enemy_Skullwalltula", "Skullwalltula", "Monster", "Hyrule & Ganon Gallery", (0xF061F15C,), None, ("InsideTheDekuTree", "DeathMountainTrail")),
    ("Enemy_Peahat_Larva", "Peahat Larva", "Monster", "Hyrule & Ganon Gallery", (0x6A7C6C29,), None, ("HyruleField",)),
    ("Enemy_Peahat", "Peahat", "Monster", "Hyrule & Ganon Gallery", (0x95276133,), None, ("HyruleField",)),
    ("Enemy_Moblin", "Moblin", "Monster", "Hyrule & Ganon Gallery", (0xDEF6E001,), None, ("SacredForestMeadow",)),
    ("Enemy_Moblin_Club", "Great Moblin", "Monster", "Hyrule & Ganon Gallery", (0x7FA0D226,), None, ("SacredForestMeadow",)),
    ("Enemy_Scrub_Business", "Business Scrub", "Monster", "Hyrule & Ganon Gallery", (0x16FA66F9,), None, ("LostWood", "LonLonRanch")),
    ("Enemy_IronKnuckle_Twin", "Iron Knuckles (Black & White)", "Miniboss", "Hyrule & Ganon Gallery", (0x41670C47, 0x7E07F076), None, ("InsideGanonCastle",)),
    ("Enemy_DungeonBoss_Ganondorf", "Ganondorf", "Boss", "Hyrule & Ganon Gallery", (0xE349F29F,), None, ("InsideGanonCastle",)),
    ("Enemy_DungeonBoss_Ganon", "Ganon", "Boss", "Hyrule & Ganon Gallery", (0x6D834709,), None, ("InsideGanonCastle",)),

    # --- 3. Graveyard & Shadow Gallery (13) ---
    ("Enemy_Poe_Flat", "Flat the Younger", "Monster", "Graveyard & Shadow Gallery", (0x4675978D,), None, ("Graveyard",)),
    ("Enemy_Poe_Hyrule", "Poe (Hyrule Field)", "Monster", "Graveyard & Shadow Gallery", (0x4735EF69,), None, ("HyruleField",)),
    ("Enemy_Poe_Big", "Big Poe", "Monster", "Graveyard & Shadow Gallery", (0x55D0A7A2,), None, ("HyruleField",)),
    ("Enemy_Poe", "Poe (Graveyard)", "Monster", "Graveyard & Shadow Gallery", (0xB14626BF,), None, ("Graveyard", "ShadowTemple")),
    ("Enemy_Poe_Sharp", "Sharp the Elder", "Monster", "Graveyard & Shadow Gallery", (0xC263500C,), None, ("Graveyard",)),
    ("Enemy_ReDead", "ReDead", "Monster", "Graveyard & Shadow Gallery", (0x5E40B3FB,), None, ("Market", "Graveyard")),
    ("Enemy_Keese", "Keese", "Monster", "Graveyard & Shadow Gallery", (0xBC42404C,), None, ("Graveyard", "DodongoCavern")),
    ("Enemy_Bubble_Green_Big", "Green Bubble (Large)", "Monster", "Graveyard & Shadow Gallery", (0xBB6515FD,), None, ("BottomOfTheWell",)),
    ("Enemy_Bubble_Blue", "Blue Bubble", "Monster", "Graveyard & Shadow Gallery", (0xC08A0BD6,), None, ("ForestTemple",)),
    ("Enemy_Gibdo", "Gibdo", "Monster", "Graveyard & Shadow Gallery", (0x5DC62B78,), None, ("BottomOfTheWell", "ShadowTemple")),
    ("Enemy_Stalfos_ShadowTemple", "Stalfos (Shadow / Spirit)", "Miniboss", "Graveyard & Shadow Gallery", (0xC102AE96,), 0xE3A931BD, ("ShadowTemple", "SpiritTemple")),
    ("Enemy_DeadHand", "Dead Hand", "Miniboss", "Graveyard & Shadow Gallery", (0x5E1801C3,), None, ("BottomOfTheWell", "ShadowTemple")),
    ("Enemy_DungeonBoss_BongoBongo", "Bongo Bongo", "Boss", "Graveyard & Shadow Gallery", (0xB4396BB4,), None, ("ShadowTemple",)),

    # --- 4. Desert & Spirit Gallery (13) ---
    ("Enemy_TrickyDoor_SpiritTemple", "False Door (Spirit)", "Monster", "Desert & Spirit Gallery", (0xA6CB460A,), None, ("SpiritTemple", "GerudoTrainingGround")),
    ("Enemy_Leever_Big", "Big Leever", "Monster", "Desert & Spirit Gallery", (0xF21B25E2,), None, ("HountedWasteland", "DesertColossus")),
    ("Enemy_Anubis", "Anubis", "Monster", "Desert & Spirit Gallery", (0x1F6CC8EC,), None, ("SpiritTemple",)),
    ("Enemy_LikeLike", "Like Like", "Monster", "Desert & Spirit Gallery", (0x3FC1CE29,), None, ("FireTemple", "WaterTemple")),
    ("Enemy_Bubble_Green", "Green Bubble", "Monster", "Desert & Spirit Gallery", (0x0882BFEE,), None, ("ForestTemple", "SpiritTemple")),
    ("Enemy_Leever", "Leever", "Monster", "Desert & Spirit Gallery", (0x5ED9D3A0,), None, ("HountedWasteland", "DesertColossus")),
    ("Enemy_Guay", "Guay", "Monster", "Desert & Spirit Gallery", (0x2D66B94D,), None, ("HyruleField", "DesertColossus")),
    ("Enemy_FlyingPot", "Flying Pot", "Monster", "Desert & Spirit Gallery", (0xE62BE826,), None, ("ShadowTemple", "SpiritTemple")),
    ("Enemy_Bubble_White", "White Bubble", "Monster", "Desert & Spirit Gallery", (0x2F78F392,), None, ("SpiritTemple",)),
    ("Enemy_MiddleBoss_GerudoThief", "Gerudo Thief", "Miniboss", "Desert & Spirit Gallery", (0x9C1A3136,), None, ("GerudoFortress",)),
    ("Enemy_IronKnuckle_Silver", "Iron Knuckle (Silver)", "Miniboss", "Desert & Spirit Gallery", (0xBABAA2D1,), None, ("SpiritTemple",)),
    ("Enemy_MiddleBoss_IronKnuckle_Nabooru", "Iron Knuckle (Nabooru)", "Miniboss", "Desert & Spirit Gallery", (0xA3490368,), None, ("SpiritTemple",)),
    ("Enemy_DungeonBoss_Twinrova", "Twinrova", "Boss", "Desert & Spirit Gallery", (0x76EB9D9E,), None, ("SpiritTemple",)),

    # --- 5. Water & Ice Gallery (16) ---
    ("Enemy_Tailpasaran", "Tailpasaran", "Monster", "Water & Ice Gallery", (0x122414F6,), None, ("InsideJabuJabuBelly",)),
    ("Enemy_Shabom", "Shabom", "Monster", "Water & Ice Gallery", (0xE489EB00,), None, ("InsideJabuJabuBelly",)),
    ("Enemy_Bari", "Bari", "Monster", "Water & Ice Gallery", (0xAC49EDDF,), None, ("InsideJabuJabuBelly",)),
    ("Enemy_Biri", "Biri", "Monster", "Water & Ice Gallery", (0x3874FCC4,), None, ("InsideJabuJabuBelly",)),
    ("Enemy_Stinger", "Stinger", "Monster", "Water & Ice Gallery", (0xADC31692,), None, ("InsideJabuJabuBelly", "WaterTemple")),
    ("Enemy_Keese_Ice", "Ice Keese", "Monster", "Water & Ice Gallery", (0xB39575EE,), None, ("IceCavern",)),
    ("Enemy_ShellBlade", "Shell Blade", "Monster", "Water & Ice Gallery", (0xD48AE7E8,), None, ("WaterTemple",)),
    ("Enemy_Tektite_Blue", "Blue Tektite", "Monster", "Water & Ice Gallery", (0x40E20D5F,), None, ("HyruleField", "ZoraRiver")),
    ("Enemy_Freezard", "Freezard", "Monster", "Water & Ice Gallery", (0x04BF3D6D,), None, ("IceCavern",)),
    ("Enemy_Spike", "Spike", "Monster", "Water & Ice Gallery", (0xC8660894,), None, ("WaterTemple",)),
    ("Enemy_Octorok", "Octorok", "Monster", "Water & Ice Gallery", (0xA6CE17F2,), None, ("ZoraRiver", "InsideJabuJabuBelly")),
    ("Enemy_MiddleBoss_BigOcto", "Big Octo", "Miniboss", "Water & Ice Gallery", (0x4F344BA7,), None, ("InsideJabuJabuBelly",)),
    ("Enemy_MiddleBoss_DarkLink", "Dark Link", "Miniboss", "Water & Ice Gallery", (0x892D68DE,), None, ("WaterTemple",)),
    ("Enemy_Wolfos_White", "White Wolfos", "Miniboss", "Water & Ice Gallery", (0x38B6203F,), None, ("IceCavern",)),
    ("Enemy_DungeonBoss_Barinade", "Barinade", "Boss", "Water & Ice Gallery", (0x725379E3,), None, ("InsideJabuJabuBelly",)),
    ("Enemy_DungeonBoss_Morpha", "Morpha", "Boss", "Water & Ice Gallery", (0x88461890,), None, ("WaterTemple",)),

    # --- 6. Mountain & Fire Gallery (15) ---
    ("Enemy_Beamos", "Beamos", "Monster", "Mountain & Fire Gallery", (0xF7CEFBF2,), None, ("DodongoCavern", "ShadowTemple")),
    ("Enemy_Amos", "Armos", "Monster", "Mountain & Fire Gallery", (0xFE25DFF2,), None, ("DodongoCavern", "SpiritTemple")),
    ("Enemy_TorchSlug", "Torch Slug", "Monster", "Mountain & Fire Gallery", (0xA839C6A9,), None, ("FireTemple", "SpiritTemple")),
    ("Enemy_BabyDodongo", "Baby Dodongo", "Monster", "Mountain & Fire Gallery", (0x2BF40C25,), None, ("DodongoCavern",)),
    ("Enemy_Keese_Fire", "Fire Keese", "Monster", "Mountain & Fire Gallery", (0xEE50ECB3,), None, ("DodongoCavern", "FireTemple")),
    ("Enemy_TrickyDoor", "False Door (Fire)", "Monster", "Mountain & Fire Gallery", (0xDCB9F374,), None, ("FireTemple",)),
    ("Enemy_CrazyFloorTile", "Flying Tile", "Monster", "Mountain & Fire Gallery", (0x7C087199,), None, ("FireTemple",)),
    ("Enemy_Dodongo", "Dodongo", "Monster", "Mountain & Fire Gallery", (0x5E838E7D,), None, ("DodongoCavern",)),
    ("Enemy_Tektite_Red", "Red Tektite", "Monster", "Mountain & Fire Gallery", (0xAD0C0B76,), None, ("DeathMountainTrail",)),
    ("Enemy_Bubble_Red", "Red Bubble", "Monster", "Mountain & Fire Gallery", (0x098213C6,), None, ("DeathMountainCrater", "FireTemple")),
    ("Enemy_MiddleBoss_Lizalfos", "Lizalfos", "Miniboss", "Mountain & Fire Gallery", (0x8B842556,), None, ("DodongoCavern", "SpiritTemple")),
    ("Enemy_MiddleBoss_FlareDancer", "Flare Dancer", "Miniboss", "Mountain & Fire Gallery", (0x8829B312,), None, ("FireTemple",)),
    ("Enemy_Dinolfos", "Dinolfos", "Miniboss", "Mountain & Fire Gallery", (0xFE8353AF,), None, ("SpiritTemple", "GerudoTrainingGround")),
    ("Enemy_DungeonBoss_Dodongo", "King Dodongo", "Boss", "Mountain & Fire Gallery", (0x1DA458D0,), None, ("DodongoCavern",)),
    ("Enemy_DungeonBoss_Volvagia", "Volvagia", "Boss", "Mountain & Fire Gallery", (0xF6BBB871,), None, ("FireTemple",)),
)


def evaluate_dream_trophies(snapshot: dict[str, Any] | None) -> dict[str, Any]:
    """Evaluate all 84 Hall of Fallen Foes statues from a save or live RAM snapshot."""
    ints_map = (snapshot or {}).get("int") if isinstance(snapshot, dict) else None
    bools_map = (snapshot or {}).get("bool") if isinstance(snapshot, dict) else None
    ints_map = ints_map if isinstance(ints_map, dict) else {}
    bools_map = bools_map if isinstance(bools_map, dict) else {}

    entries: list[dict[str, Any]] = []
    unlocked_total = 0
    counts_by_cat = {
        "Monster": [0, 0],
        "Miniboss": [0, 0],
        "Boss": [0, 0],
    }

    for eid, name, category, wing, int_hashes, req_bool, loc_keys in DREAM_TROPHY_CATALOG:
        per_hash_kills = [max(0, int(ints_map.get(h, 0) or 0)) for h in int_hashes]
        bool_ok = True if req_bool is None else (bools_map.get(req_bool) is True)
        partial_note = ""
        if len(per_hash_kills) == 2:
            # Twin Iron Knuckles (Black + White on one shared pedestal)
            b_kills, w_kills = per_hash_kills
            kills = b_kills + w_kills
            unlocked = bool_ok and b_kills > 0 and w_kills > 0
            if bool_ok and not unlocked and (b_kills > 0 or w_kills > 0):
                partial_note = "Need White" if b_kills > 0 else "Need Black"
        else:
            kills = per_hash_kills[0] if per_hash_kills else 0
            unlocked = bool_ok and kills > 0

        if unlocked:
            unlocked_total += 1
            counts_by_cat[category][0] += 1
        counts_by_cat[category][1] += 1

        locations = [LOCATION_LABELS.get(k, k) for k in loc_keys]
        entries.append(
            {
                "id": eid,
                "name": name,
                "category": category,
                "wing": wing,
                "unlocked": unlocked,
                "kills": kills,
                "partial_note": partial_note,
                "locations": locations,
                "locations_label": ", ".join(locations),
            }
        )

    return {
        "unlocked": unlocked_total,
        "missing": len(entries) - unlocked_total,
        "total": len(entries),
        "by_category": {
            cat: {"unlocked": pair[0], "total": pair[1]}
            for cat, pair in counts_by_cat.items()
        },
        "entries": entries,
    }
