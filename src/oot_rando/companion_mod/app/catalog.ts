// Switch 2 Remake (0400486024DEC000) canonical item & dungeon definitions,
// verified against Longshot 4.0.0's game/mods/cheats/debug.json & items.md.

export interface TrackedItemSpec {
  readonly id: string;
  readonly label: string;
  /** Progressive or single item actor names, ordered lowest tier -> highest tier. */
  readonly actors: readonly string[];
  /** Whether to display the held count badge (ammo, bottles, tokens). */
  readonly countable?: boolean;
}

export interface DungeonSpec {
  readonly id: string;
  readonly label: string;
  readonly short: string;
  readonly dungeonKey: string;
  readonly maxKeys: number;
  readonly hasBossKey: boolean;
  readonly hasMapCompass: boolean;
}

export const STONES: readonly TrackedItemSpec[] = [
  { id: "emerald", label: "Kokiri's Emerald", actors: ["Item_Stone_Forest"] },
  { id: "ruby", label: "Goron's Ruby", actors: ["Item_Stone_Fire"] },
  { id: "sapphire", label: "Zora's Sapphire", actors: ["Item_Stone_Water"] },
];

export const MEDALLIONS: readonly TrackedItemSpec[] = [
  { id: "forest", label: "Forest Medallion", actors: ["Item_Medal_Forest"] },
  { id: "fire", label: "Fire Medallion", actors: ["Item_Medal_Fire"] },
  { id: "water", label: "Water Medallion", actors: ["Item_Medal_Water"] },
  { id: "shadow", label: "Shadow Medallion", actors: ["Item_Medal_Shadow"] },
  { id: "spirit", label: "Spirit Medallion", actors: ["Item_Medal_Spirit"] },
  { id: "light", label: "Light Medallion", actors: ["Item_Medal_Light"] },
];

export const CORE_ITEMS: readonly TrackedItemSpec[] = [
  { id: "slingshot", label: "Slingshot", actors: ["Weapon_Range_SlingShot"] },
  { id: "boomerang", label: "Boomerang", actors: ["Item_Boomerang"] },
  { id: "bombs", label: "Bombs", actors: ["Item_Bomb"], countable: true },
  { id: "bombchu", label: "Bombchus", actors: ["Item_Bombchu"], countable: true },
  { id: "bow", label: "Fairy Bow", actors: ["Weapon_Range_Bow"] },
  { id: "hookshot", label: "Hookshot / Longshot", actors: ["Item_Hookshot", "Item_Longshot"] },
  { id: "hammer", label: "Megaton Hammer", actors: ["Item_Hammer"] },
  { id: "lens", label: "Lens of Truth", actors: ["Item_GlassTruth", "Armor_GlassTruth"] },
  { id: "ocarina", label: "Ocarina", actors: ["Item_Ocarina_Fairy", "Item_Ocarina_Time"] },
  { id: "fire_arrow", label: "Fire Arrow", actors: ["Item_Arrow_Fire", "Item_Held_Fire"] },
  { id: "ice_arrow", label: "Ice Arrow", actors: ["Item_Arrow_Ice", "Item_Held_Ice"] },
  { id: "light_arrow", label: "Light Arrow", actors: ["Item_Arrow_Light", "Item_Held_Light"] },
  { id: "dins", label: "Din's Fire", actors: ["Item_DinFire"] },
  { id: "farores", label: "Farore's Wind", actors: ["Item_FaroreWind"] },
  { id: "nayrus", label: "Nayru's Love", actors: ["Item_NayruLove"] },
  { id: "bottles", label: "Bottles", actors: ["Item_Bottle"], countable: true },
  {
    id: "strength",
    label: "Strength",
    actors: [
      "Item_Gauntlet_Goron",
      "Armor_Child_Gauntlet_Goron",
      "Armor_Adult_Gauntlet_Silver",
      "Armor_Adult_Gauntlet_Gold",
    ],
  },
  { id: "scale", label: "Scale", actors: ["Item_Scale_Silver", "Item_Scale_Gold"] },
  { id: "magic", label: "Magic Meter", actors: ["Item_FairyBless_MP", "Item_FairyBless_MPDouble"] },
  { id: "wallet", label: "Wallet", actors: ["Item_Wallet_Medium", "Item_Wallet_Large"] },
  { id: "letter", label: "Zelda's Letter", actors: ["Item_ZeldaLetter"] },
  { id: "card", label: "Gerudo's Card", actors: ["Item_Token_Gerudo"] },
  { id: "agony", label: "Stone of Agony", actors: ["Item_AgonyStone"] },
  { id: "tokens", label: "Gold Skulltulas", actors: ["Item_Token_Gold"], countable: true },
];

export const TOOLS_ITEMS: readonly TrackedItemSpec[] = CORE_ITEMS.slice(0, 12);
export const QUEST_SPELLS_ITEMS: readonly TrackedItemSpec[] = CORE_ITEMS.slice(12);

export const EQUIPMENT_ITEMS: readonly TrackedItemSpec[] = [
  { id: "kokiri_sword", label: "Kokiri Sword", actors: ["Weapon_Sword_Kokiri"] },
  { id: "master_sword", label: "Master Sword", actors: ["Weapon_Sword_Master"] },
  { id: "biggoron_sword", label: "Biggoron's Sword", actors: ["Weapon_Sword_Biggoron"] },
  { id: "deku_shield", label: "Deku Shield", actors: ["Weapon_Shield_Deku"] },
  { id: "hylian_shield", label: "Hylian Shield", actors: ["Weapon_Shield_Hylian"] },
  { id: "mirror_shield", label: "Mirror Shield", actors: ["Weapon_Shield_Mirror"] },
  { id: "goron_tunic", label: "Goron Tunic", actors: ["Armor_Adult_Goron"] },
  { id: "zora_tunic", label: "Zora Tunic", actors: ["Armor_Adult_Zora"] },
  { id: "iron_boots", label: "Iron Boots", actors: ["Armor_Adult_HeavyBoot"] },
  { id: "hover_boots", label: "Hover Boots", actors: ["Armor_Adult_HoverBoot"] },
];

export const SONGS: readonly TrackedItemSpec[] = [
  { id: "lullaby", label: "Zelda's Lullaby", actors: ["Item_Melody_ZeldaLullaby"] },
  { id: "epona", label: "Epona's Song", actors: ["Item_Melody_EponaSong"] },
  { id: "saria", label: "Saria's Song", actors: ["Item_Melody_SariaSong"] },
  { id: "sun", label: "Sun's Song", actors: ["Item_Melody_SunSong"] },
  { id: "time", label: "Song of Time", actors: ["Item_Melody_TimeSong"] },
  { id: "storms", label: "Song of Storms", actors: ["Item_Melody_StormSong"] },
  { id: "minuet", label: "Minuet of Forest", actors: ["Item_Melody_ForestMinuet"] },
  { id: "bolero", label: "Bolero of Fire", actors: ["Item_Melody_FireBolero"] },
  { id: "serenade", label: "Serenade of Water", actors: ["Item_Melody_WaterSerenade"] },
  { id: "nocturne", label: "Nocturne of Shadow", actors: ["Item_Melody_ShadowNocturne"] },
  { id: "requiem", label: "Requiem of Spirit", actors: ["Item_Melody_SpiritRequiem"] },
  { id: "prelude", label: "Prelude of Light", actors: ["Item_Melody_LightPrelude"] },
];

export const DUNGEONS: readonly DungeonSpec[] = [
  {
    id: "deku",
    label: "Inside the Deku Tree",
    short: "Deku",
    dungeonKey: "DekuTree",
    maxKeys: 0,
    hasBossKey: false,
    hasMapCompass: true,
  },
  {
    id: "dodongo",
    label: "Dodongo's Cavern",
    short: "DC",
    dungeonKey: "DodongoCavern",
    maxKeys: 0,
    hasBossKey: false,
    hasMapCompass: true,
  },
  {
    id: "jabu",
    label: "Inside Jabu-Jabu's Belly",
    short: "Jabu",
    dungeonKey: "JabuJabu",
    maxKeys: 0,
    hasBossKey: false,
    hasMapCompass: true,
  },
  {
    id: "forest",
    label: "Forest Temple",
    short: "Forest",
    dungeonKey: "ForestTemple",
    maxKeys: 5,
    hasBossKey: true,
    hasMapCompass: true,
  },
  {
    id: "fire",
    label: "Fire Temple",
    short: "Fire",
    dungeonKey: "FireTemple",
    maxKeys: 8,
    hasBossKey: true,
    hasMapCompass: true,
  },
  {
    id: "water",
    label: "Water Temple",
    short: "Water",
    dungeonKey: "WaterTemple",
    maxKeys: 6,
    hasBossKey: true,
    hasMapCompass: true,
  },
  {
    id: "shadow",
    label: "Shadow Temple",
    short: "Shadow",
    dungeonKey: "ShadowTemple",
    maxKeys: 5,
    hasBossKey: true,
    hasMapCompass: true,
  },
  {
    id: "spirit",
    label: "Spirit Temple",
    short: "Spirit",
    dungeonKey: "SpiritTemple",
    maxKeys: 5,
    hasBossKey: true,
    hasMapCompass: true,
  },
  {
    id: "botw",
    label: "Bottom of the Well",
    short: "BotW",
    dungeonKey: "UnderWell",
    maxKeys: 3,
    hasBossKey: false,
    hasMapCompass: true,
  },
  {
    id: "ice",
    label: "Ice Cavern",
    short: "Ice",
    dungeonKey: "IceCavern",
    maxKeys: 0,
    hasBossKey: false,
    hasMapCompass: true,
  },
  {
    id: "gtg",
    label: "Gerudo Training Ground",
    short: "GTG",
    dungeonKey: "GerudoTrainingGround",
    maxKeys: 9,
    hasBossKey: false,
    hasMapCompass: false,
  },
  {
    id: "ganon",
    label: "Ganon's Castle",
    short: "Ganon",
    dungeonKey: "GanonCastle",
    maxKeys: 2,
    hasBossKey: true,
    hasMapCompass: false,
  },
];

export const EXTRA_EQUIPMENT_ACTORS: readonly string[] = [
  "Item_BombBag_Small",
  "Item_BombBag_Medium",
  "Item_BombBag_Large",
  "Item_Quiver_Medium",
  "Item_Quiver_Large",
  "Item_BulletBag_Medium",
  "Item_BulletBag_Large",
  "Item_StickBag_Small",
  "Item_StickBag_Medium",
  "Item_StickBag_Large",
  "Item_NutBag_Small",
  "Item_NutBag_Medium",
  "Item_NutBag_Large",
  "Item_FairyBless_DefenseDouble",
  "Item_MagicBean",
  "Weapon_Sword_Giant",
  "Weapon_Sword_BrokenGiant",
  "Obj_Armor_Goron",
  "Obj_Armor_Zora",
  "Item_HeavyBoot",
  "Item_HoverBoot",
  "Armor_Child_Mask_Keaton",
  "Armor_Child_Mask_Skull",
  "Armor_Child_Mask_Spooky",
  "Armor_Child_Mask_Bunny",
  "Armor_Child_Mask_Truth",
  "Armor_Child_Mask_Goron",
  "Armor_Child_Mask_Zora",
  "Armor_Child_Mask_Gerudo",
  "Item_WeirdEgg",
  "Item_AlarmCucco",
  "Item_PocketEgg",
  "Item_PocketCucco",
  "Item_CojiroCucco",
  "Item_OddMushroom",
  "Item_OddPowder",
  "Item_PoacherSaw",
  "Item_BrokenSword",
  "Item_Prescription",
  "Item_EyeballFrog",
  "Item_EyeDrop",
  "Item_ClaimCheck",
  "Item_Bottle_Letter",
];

const CONSUMABLE_POLL_EXCLUDES: ReadonlySet<string> = new Set([
  "Item_Bomb",
  "Item_Bombchu",
  "Item_Arrow_Normal",
  "Item_DekuSeed",
  "Item_DekuStick",
  "Item_DekuNut",
  "Item_Held_Fire",
  "Item_Held_Ice",
  "Item_Held_Light",
]);

export const ALL_TRACKED_ACTORS: readonly string[] = Array.from(
  new Set([...STONES, ...MEDALLIONS, ...CORE_ITEMS, ...EQUIPMENT_ITEMS, ...SONGS].flatMap((spec) => spec.actors)),
);

export const POLL_TOAST_ACTORS: readonly string[] = Array.from(
  new Set([...ALL_TRACKED_ACTORS, ...EXTRA_EQUIPMENT_ACTORS]),
).filter((actor) => !CONSUMABLE_POLL_EXCLUDES.has(actor));
