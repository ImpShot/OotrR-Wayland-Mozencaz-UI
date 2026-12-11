// Verified Switch 2 OoT Remake (0400486024DEC000) item icon & label resolver.
// - Guarantees 0 missing-icon warnings by whitelisting all 129 UI/Tex/Icon/*.bntx.zs stems
// - Maps Item_Hammer -> Item_Hammer_PouchIcon (saves 6.43 MiB RGBA texture budget!)
// - Uses crisp 48x48 PNG badges in images/ for Stones, Medallions, Songs, Hearts, Magic, Forging, Souls, Traps, and AP items.

export type BuiltinToastIconName =
  | "heart"
  | "rupee"
  | "star"
  | "sword"
  | "shield"
  | "key"
  | "warning"
  | "circle";

export type ItemVisual =
  | { readonly kind: "bntx"; readonly item: string }
  | { readonly kind: "image"; readonly src: string }
  | { readonly kind: "builtin"; readonly name: BuiltinToastIconName; readonly tint?: string };

export interface SeedActorEntry {
  readonly actor: string;
  readonly label?: string;
}

export type SeedActorMap = { readonly [actor: string]: SeedActorEntry };

export const VALID_BNTX_ICONS: ReadonlySet<string> = new Set([
  "Animal_Fish_Bass",
  "Armor_Adult_Gauntlet_Gold",
  "Armor_Adult_Gauntlet_Silver",
  "Armor_Adult_Goron",
  "Armor_Adult_HeavyBoot",
  "Armor_Adult_HoverBoot",
  "Armor_Adult_Normal",
  "Armor_Adult_Zora",
  "Armor_Child_Gauntlet_Goron",
  "Armor_Child_Mask_Amiibo0",
  "Armor_Child_Mask_Amiibo1",
  "Armor_Child_Mask_Bunny",
  "Armor_Child_Mask_Gerudo",
  "Armor_Child_Mask_Goron",
  "Armor_Child_Mask_Keaton",
  "Armor_Child_Mask_Skull",
  "Armor_Child_Mask_Spooky",
  "Armor_Child_Mask_Truth",
  "Armor_Child_Mask_Zora",
  "Armor_GlassTruth",
  "Item_AgonyStone",
  "Item_AlarmCucco",
  "Item_Arrow_Fire",
  "Item_Arrow_Fire_PouchIcon",
  "Item_Arrow_Ice",
  "Item_Arrow_Ice_PouchIcon",
  "Item_Arrow_Light",
  "Item_Arrow_Light_PouchIcon",
  "Item_Arrow_Normal",
  "Item_Arrow_Normal_PouchIcon",
  "Item_Bomb",
  "Item_BombBag_Large",
  "Item_BombBag_Medium",
  "Item_BombBag_Small",
  "Item_Bombchu",
  "Item_Boomerang",
  "Item_Bottle",
  "Item_Bottle_BigPoe",
  "Item_Bottle_BlueFire",
  "Item_Bottle_BluePotion",
  "Item_Bottle_Bug",
  "Item_Bottle_Fairy",
  "Item_Bottle_Fish",
  "Item_Bottle_GreenPotion",
  "Item_Bottle_HalfMilk",
  "Item_Bottle_Letter",
  "Item_Bottle_Milk",
  "Item_Bottle_Poe",
  "Item_Bottle_RedPotion",
  "Item_BrokenSword",
  "Item_BulletBag_Large",
  "Item_BulletBag_Medium",
  "Item_BulletBag_Small",
  "Item_ClaimCheck",
  "Item_CojiroCucco",
  "Item_DekuNut",
  "Item_DekuSeed",
  "Item_DekuStick",
  "Item_DinFire",
  "Item_Dungeon_BossKey",
  "Item_Dungeon_Compass",
  "Item_Dungeon_Map",
  "Item_Dungeon_SmallKey",
  "Item_EyeDrop",
  "Item_EyeballFrog",
  "Item_FairyBless_DefenseDouble",
  "Item_FairyBless_MP",
  "Item_FairyBless_MPDouble",
  "Item_FaroreWind",
  "Item_FishingRod",
  "Item_Hammer",
  "Item_Hammer_PouchIcon",
  "Item_Hookshot",
  "Item_Longshot",
  "Item_MagicBean",
  "Item_NayruLove",
  "Item_NutBag_Large",
  "Item_NutBag_Medium",
  "Item_NutBag_Small",
  "Item_Ocarina_Fairy",
  "Item_Ocarina_Time",
  "Item_Ocarina_Time_PouchIcon",
  "Item_OddMushroom",
  "Item_OddPowder",
  "Item_PoacherSaw",
  "Item_PocketCucco",
  "Item_PocketEgg",
  "Item_Prescription",
  "Item_Quiver_Large",
  "Item_Quiver_Medium",
  "Item_Quiver_Small",
  "Item_Scale_Gold",
  "Item_Scale_Silver",
  "Item_ScrubBusinessSeed",
  "Item_StickBag_Large",
  "Item_StickBag_Medium",
  "Item_StickBag_Small",
  "Item_Token_Gerudo",
  "Item_Token_Gold",
  "Item_Wallet_Large",
  "Item_Wallet_Medium",
  "Item_Wallet_Small",
  "Item_WeirdEgg",
  "Item_ZeldaLetter",
  "Land_Gerudo_HorsebackArcheryTarget_A_01",
  "Obj_Armor_Child_Normal",
  "Obj_Rupee_Blue",
  "Obj_Rupee_Gold",
  "Obj_Rupee_Green",
  "Obj_Rupee_Purple",
  "Obj_Rupee_Red",
  "Obj_Shop_TargetPrize_A_01",
  "Obj_ZoraDomain_DivingGame_A_01",
  "Pouch_FishingRod_SinkingLure",
  "Pouch_Range_BowAndArrow_Fire",
  "Pouch_Range_BowAndArrow_Ice",
  "Pouch_Range_BowAndArrow_Light",
  "Weapon_Lure",
  "Weapon_Range_Bow",
  "Weapon_Range_SlingShot",
  "Weapon_Shield_Deku",
  "Weapon_Shield_Hylian",
  "Weapon_Shield_Mirror",
  "Weapon_SinkingLure",
  "Weapon_Sword_Biggoron",
  "Weapon_Sword_BrokenGiant",
  "Weapon_Sword_Giant",
  "Weapon_Sword_Kokiri",
  "Weapon_Sword_Master"
]);

const IMAGE_ICONS: { readonly [actor: string]: string } = {
  "Item_Stone_Forest": "images/Stone_Emerald.png",
  "Item_Stone_Fire": "images/Stone_Ruby.png",
  "Item_Stone_Water": "images/Stone_Sapphire.png",
  "Item_Medal_Forest": "images/Medal_Forest.png",
  "Item_Medal_Fire": "images/Medal_Fire.png",
  "Item_Medal_Water": "images/Medal_Water.png",
  "Item_Medal_Shadow": "images/Medal_Shadow.png",
  "Item_Medal_Spirit": "images/Medal_Spirit.png",
  "Item_Medal_Light": "images/Medal_Light.png",
  "Item_Melody_ZeldaLullaby": "images/Song_Lullaby.png",
  "Item_Melody_EponaSong": "images/Song_Epona.png",
  "Item_Melody_SariaSong": "images/Song_Saria.png",
  "Item_Melody_SunSong": "images/Song_Sun.png",
  "Item_Melody_TimeSong": "images/Song_Time.png",
  "Item_Melody_StormSong": "images/Song_Storms.png",
  "Item_Melody_ForestMinuet": "images/Song_Minuet.png",
  "Item_Melody_FireBolero": "images/Song_Bolero.png",
  "Item_Melody_WaterSerenade": "images/Song_Serenade.png",
  "Item_Melody_ShadowNocturne": "images/Song_Nocturne.png",
  "Item_Melody_SpiritRequiem": "images/Song_Requiem.png",
  "Item_Melody_LightPrelude": "images/Song_Prelude.png",
  "Item_Melody_Scarecrow": "images/Song_Scarecrow.png",
  "Item_Melody_ScarecrowSong": "images/Song_Scarecrow.png",
  "Obj_Heart": "images/Heart_Recovery.png",
  "Item_Heart": "images/Heart_Recovery.png",
  "Shop_Heart": "images/Heart_Recovery.png",
  "Shop_Heart_Bundle": "images/Heart_Recovery.png",
  "Obj_Heart_Piece": "images/Heart_Piece.png",
  "Item_Heart_Piece": "images/Heart_Piece.png",
  "Obj_Heart_Container": "images/Heart_Container.png",
  "Item_Heart_Container": "images/Heart_Container.png",
  "Obj_MagicJar_Small": "images/Magic_Small.png",
  "Tbox_MagicJar_Small": "images/Magic_Small.png",
  "Shop_MagicJar_Small": "images/Magic_Small.png",
  "Obj_MagicJar_Large": "images/Magic_Large.png",
  "Tbox_MagicJar_Large": "images/Magic_Large.png",
  "Shop_MagicJar_Large": "images/Magic_Large.png"
};

const BNTX_ALIASES: { readonly [actor: string]: string } = {
  "Item_Hammer": "Item_Hammer_PouchIcon",
  "Item_GlassTruth": "Armor_GlassTruth",
  "Item_Gauntlet_Goron": "Armor_Child_Gauntlet_Goron",
  "Item_Gauntlet_Silver": "Armor_Adult_Gauntlet_Silver",
  "Item_Gauntlet_Gold": "Armor_Adult_Gauntlet_Gold",
  "Item_Range_Bow": "Weapon_Range_Bow",
  "Item_Range_SlingShot": "Weapon_Range_SlingShot",
  "Item_HeavyBoot": "Armor_Adult_HeavyBoot",
  "Item_HoverBoot": "Armor_Adult_HoverBoot",
  "Item_Sword_Kokiri": "Weapon_Sword_Kokiri",
  "Item_Sword_Master": "Weapon_Sword_Master",
  "Item_Rando_MasterSword": "Weapon_Sword_Master",
  "Item_Sword_Giant": "Weapon_Sword_Giant",
  "Shop_Sword_Giant": "Weapon_Sword_Giant",
  "Item_Sword_Biggoron": "Weapon_Sword_Biggoron",
  "Item_Sword_BrokenGiant": "Weapon_Sword_BrokenGiant",
  "Item_BrokenSword": "Weapon_Sword_BrokenGiant",
  "Item_Shield_Deku": "Weapon_Shield_Deku",
  "TBox_Shield_Deku": "Weapon_Shield_Deku",
  "Obj_Shield_Deku": "Weapon_Shield_Deku",
  "Shop_Weapon_Shield_Deku": "Weapon_Shield_Deku",
  "Item_Shield_Hylian": "Weapon_Shield_Hylian",
  "TBox_Shield_Hylian": "Weapon_Shield_Hylian",
  "Obj_Shield_Hylian": "Weapon_Shield_Hylian",
  "Shop_Weapon_Shield_Hylian": "Weapon_Shield_Hylian",
  "Item_Shield_Mirror": "Weapon_Shield_Mirror",
  "Obj_Shield_Mirror": "Weapon_Shield_Mirror",
  "Obj_Armor_Goron": "Armor_Adult_Goron",
  "Shop_Armor_Goron": "Armor_Adult_Goron",
  "Obj_Armor_Zora": "Armor_Adult_Zora",
  "Shop_Armor_Zora": "Armor_Adult_Zora",
  "Item_Held_Fire": "Item_Arrow_Fire",
  "Item_Held_Ice": "Item_Arrow_Ice",
  "Item_Held_Light": "Item_Arrow_Light",
  "TBox_Rupee_Green": "Obj_Rupee_Green",
  "TBox_Rupee_Blue": "Obj_Rupee_Blue",
  "Obj_Rupee_Silver": "Obj_Rupee_Blue",
  "TBox_Rupee_Red": "Obj_Rupee_Red",
  "TBox_Rupee_Purple": "Obj_Rupee_Purple",
  "TBox_Rupee_Gold": "Obj_Rupee_Gold",
  "Obj_Token_Gold": "Item_Token_Gold",
  "TBox_DekuNutBundle": "Item_DekuNut",
  "Obj_DekuNut": "Item_DekuNut",
  "Shop_DekuNutBundle_01": "Item_DekuNut",
  "Shop_DekuNutBundle_02": "Item_DekuNut",
  "TBox_DekuSeedBundle": "Item_DekuSeed",
  "Obj_DekuSeed": "Item_DekuSeed",
  "Shop_DekuSeedBundle_01": "Item_DekuSeed",
  "Shop_DekuSeedBundle_02": "Item_DekuSeed",
  "Obj_ScrubBusinessSeed": "Item_DekuSeed",
  "Item_ScrubBusinessSeed": "Item_DekuSeed",
  "Item_DekuStickBundle_Small": "Item_DekuStick",
  "Obj_DekuStick": "Item_DekuStick",
  "Shop_DekuStick": "Item_DekuStick",
  "Shop_DekuStick_01": "Item_DekuStick",
  "Shop_DekuStickBundle_Medium": "Item_DekuStick",
  "Item_BombBundle_Small": "Item_Bomb",
  "Obj_Bomb": "Item_Bomb",
  "Shop_BombBundle_01": "Item_Bomb",
  "Shop_BombBundle_02": "Item_Bomb",
  "Shop_BombBundle_03": "Item_Bomb",
  "Shop_BombBundle_04": "Item_Bomb",
  "Item_BombchuBundle_Small": "Item_Bombchu",
  "Item_BombchuBundle_Medium": "Item_Bombchu",
  "Item_BombchuBundle_Large": "Item_Bombchu",
  "Obj_Bombchu": "Item_Bombchu",
  "Pouch_Bombchu": "Item_Bombchu",
  "Shop_BombchuBundle_01": "Item_Bombchu",
  "Shop_BombchuBundle_02": "Item_Bombchu",
  "Shop_BombchuBundle_03": "Item_Bombchu",
  "Shop_BombchuBundle_04": "Item_Bombchu",
  "Shop_BombchuBundle_05": "Item_Bombchu",
  "Shop_BombchuBundle_06": "Item_Bombchu",
  "Shop_BombchuBundle_07": "Item_Bombchu",
  "Shop_BombchuBundle_08": "Item_Bombchu",
  "TBox_ArrowBundle_Small": "Item_Arrow_Normal",
  "TBox_ArrowBundle_Medium": "Item_Arrow_Normal",
  "TBox_ArrowBundle_Large": "Item_Arrow_Normal",
  "Obj_ArrowBundle_Small": "Item_Arrow_Normal",
  "Obj_ArrowBundle_Medium": "Item_Arrow_Normal",
  "Obj_ArrowBundle_Large": "Item_Arrow_Normal",
  "Shop_ArrowBundle_01": "Item_Arrow_Normal",
  "Shop_ArrowBundle_02": "Item_Arrow_Normal",
  "Shop_ArrowBundle_03": "Item_Arrow_Normal"
};

const FORGING_PARTS: { readonly [actor: string]: { readonly label: string; readonly src: string } } = {
  "Item_Part_BombBag1A": {
    "label": "Dodongo Hide Pouch",
    "src": "images/Forge_HidePouch.png"
  },
  "Item_Part_BombBag1B": {
    "label": "Sulfur Igniter",
    "src": "images/Forge_BlastPowder.png"
  },
  "Item_Part_BombBag1C": {
    "label": "Braided Fuse Cord",
    "src": "images/Forge_SinewCord.png"
  },
  "Item_Part_BombBag2A": {
    "label": "Reinforced Bomb Lining",
    "src": "images/Forge_HidePouch.png"
  },
  "Item_Part_BombBag2B": {
    "label": "Goron Blast Powder",
    "src": "images/Forge_BlastPowder.png"
  },
  "Item_Part_BombBag2C": {
    "label": "Brass Cinch Buckle",
    "src": "images/Forge_BrassBuckle.png"
  },
  "Item_Part_BombBag3A": {
    "label": "Blast-Proof Hide",
    "src": "images/Forge_HidePouch.png"
  },
  "Item_Part_BombBag3B": {
    "label": "Volcanic Ash Pouch",
    "src": "images/Forge_BlastPowder.png"
  },
  "Item_Part_BombBag3C": {
    "label": "Ruby Spark Clasp",
    "src": "images/Forge_RubyClasp.png"
  },
  "Item_Part_BoomA": {
    "label": "Carved Crescent Wing",
    "src": "images/Forge_CrescentWing.png"
  },
  "Item_Part_BoomB": {
    "label": "Emerald Balance Gem",
    "src": "images/Forge_BalanceGem.png"
  },
  "Item_Part_BoomC": {
    "label": "Wind-Spiral Grip",
    "src": "images/Forge_BrassBuckle.png"
  },
  "Item_Part_Bow1A": {
    "label": "Heartwood Bow Stave",
    "src": "images/Forge_BowStave.png"
  },
  "Item_Part_Bow1B": {
    "label": "Fairy Sinew String",
    "src": "images/Forge_SinewCord.png"
  },
  "Item_Part_Bow1C": {
    "label": "Silver Sight Rest",
    "src": "images/Forge_BowSight.png"
  },
  "Item_Part_BowGemF": {
    "label": "Solar Ruby Bow Gem",
    "src": "images/Forge_BowGem_Fire.png"
  },
  "Item_Part_BowGemI": {
    "label": "Glacial Sapphire Bow Gem",
    "src": "images/Forge_BowGem_Ice.png"
  },
  "Item_Part_BowGemL": {
    "label": "Radiant Sunstone Bow Gem",
    "src": "images/Forge_BowGem_Light.png"
  },
  "Item_Part_Bullet2A": {
    "label": "Woven Seed Sack",
    "src": "images/Forge_WovenSack.png"
  },
  "Item_Part_Bullet2B": {
    "label": "Bronze Drawstring",
    "src": "images/Forge_SinewCord.png"
  },
  "Item_Part_Bullet2C": {
    "label": "Tanned Belt Loop",
    "src": "images/Forge_LeatherStrap.png"
  },
  "Item_Part_Bullet3A": {
    "label": "Gilded Seed Case",
    "src": "images/Forge_GoldScalePlate.png"
  },
  "Item_Part_Bullet3B": {
    "label": "Elven Silk Lining",
    "src": "images/Forge_ElvenSilk.png"
  },
  "Item_Part_Bullet3C": {
    "label": "Emerald Clasp Pin",
    "src": "images/Forge_BalanceGem.png"
  },
  "Item_Part_BunnyA": {
    "label": "Silky Bunny Ears",
    "src": "images/Forge_BunnyEars.png"
  },
  "Item_Part_BunnyB": {
    "label": "Swift Wind Buckle",
    "src": "images/Forge_ObsidianClasp.png"
  },
  "Item_Part_BunnyC": {
    "label": "Elven Silk Band",
    "src": "images/Forge_ElvenSilk.png"
  },
  "Item_Part_DinFireA": {
    "label": "Ember Fairy Core",
    "src": "images/Forge_FairyCore_Fire.png"
  },
  "Item_Part_DinFireB": {
    "label": "Ruby Spell Seal",
    "src": "images/Forge_SpellSeal_Ruby.png"
  },
  "Item_Part_DinFireC": {
    "label": "Blaze Essence Vial",
    "src": "images/Forge_FireOilVial.png"
  },
  "Item_Part_FaroreA": {
    "label": "Gale Fairy Core",
    "src": "images/Forge_FairyCore_Wind.png"
  },
  "Item_Part_FaroreB": {
    "label": "Emerald Wind Sigil",
    "src": "images/Forge_SpellSeal_Emerald.png"
  },
  "Item_Part_FaroreC": {
    "label": "Zephyr Sage Plume",
    "src": "images/Forge_SageFeather.png"
  },
  "Item_Part_GoldScA": {
    "label": "Gilded Scale Plate",
    "src": "images/Forge_GoldScalePlate.png"
  },
  "Item_Part_GoldScB": {
    "label": "Zora River Pearl",
    "src": "images/Forge_ZoraPearl.png"
  },
  "Item_Part_GoldScC": {
    "label": "Abyssal Buoyancy Core",
    "src": "images/Forge_FairyCore_Water.png"
  },
  "Item_Part_HammerA": {
    "label": "Goron Meteorite Head",
    "src": "images/Forge_MeteoriteHead.png"
  },
  "Item_Part_HammerB": {
    "label": "Ironwood Haft",
    "src": "images/Forge_IronwoodHaft.png"
  },
  "Item_Part_HammerC": {
    "label": "Volcanic Forge Wedge",
    "src": "images/Forge_DamascusWedge.png"
  },
  "Item_Part_Hook1A": {
    "label": "Grappling Claw",
    "src": "images/Forge_GrappleClaw.png"
  },
  "Item_Part_Hook1B": {
    "label": "Tempered Chain Coil",
    "src": "images/Forge_ChainCoil.png"
  },
  "Item_Part_Hook1C": {
    "label": "Spring-Loaded Barrel",
    "src": "images/Forge_RecoilSpring.png"
  },
  "Item_Part_Hook2A": {
    "label": "Barbed Titanium Hook",
    "src": "images/Forge_GrappleClaw.png"
  },
  "Item_Part_Hook2B": {
    "label": "Extended Link Chain",
    "src": "images/Forge_ChainCoil.png"
  },
  "Item_Part_Hook2C": {
    "label": "Hydraulic Recoil Spring",
    "src": "images/Forge_RecoilSpring.png"
  },
  "Item_Part_HoverBtA": {
    "label": "Shadowfeather Insoles",
    "src": "images/Forge_HoverInsole.png"
  },
  "Item_Part_HoverBtB": {
    "label": "Winged Anklet Trim",
    "src": "images/Forge_WingedAnklet.png"
  },
  "Item_Part_HoverBtC": {
    "label": "Levitation Heel Plates",
    "src": "images/Forge_HoverHeel.png"
  },
  "Item_Part_IronBtA": {
    "label": "Cast-Iron Boot Shells",
    "src": "images/Forge_IronBootsPlate.png"
  },
  "Item_Part_IronBtB": {
    "label": "Lead Ballast Soles",
    "src": "images/Forge_LeadSole.png"
  },
  "Item_Part_IronBtC": {
    "label": "Ankle Lock Clasps",
    "src": "images/Forge_BrassBuckle.png"
  },
  "Item_Part_LensA": {
    "label": "Moonlit Crystal Lens",
    "src": "images/Forge_CrystalLens.png"
  },
  "Item_Part_LensB": {
    "label": "Sheikah Bronze Rim",
    "src": "images/Forge_SpellSeal_Ruby.png"
  },
  "Item_Part_LensC": {
    "label": "Turned Viewing Handle",
    "src": "images/Forge_IronwoodHaft.png"
  },
  "Item_Part_MirrorA": {
    "label": "Silvered Desert Glass",
    "src": "images/Forge_MirrorGlass.png"
  },
  "Item_Part_MirrorB": {
    "label": "Gerudo Sun Frame",
    "src": "images/Forge_RubyClasp.png"
  },
  "Item_Part_MirrorC": {
    "label": "Riveted Grip Strap",
    "src": "images/Forge_LeatherStrap.png"
  },
  "Item_Part_NayruA": {
    "label": "Aegis Fairy Core",
    "src": "images/Forge_FairyCore_Water.png"
  },
  "Item_Part_NayruB": {
    "label": "Sapphire Ward Sigil",
    "src": "images/Forge_SpellSeal_Sapphire.png"
  },
  "Item_Part_NayruC": {
    "label": "Crystal Prism Halo",
    "src": "images/Forge_CrystalLens.png"
  },
  "Item_Part_Nut2A": {
    "label": "Felt Nut Satchel",
    "src": "images/Forge_WovenSack.png"
  },
  "Item_Part_Nut2B": {
    "label": "Brass Belt Buckle",
    "src": "images/Forge_BrassBuckle.png"
  },
  "Item_Part_Nut2C": {
    "label": "Waxed Drawstring",
    "src": "images/Forge_SinewCord.png"
  },
  "Item_Part_Nut3A": {
    "label": "Padded Shell Case",
    "src": "images/Forge_WovenSack.png"
  },
  "Item_Part_Nut3B": {
    "label": "Obsidian Clasp",
    "src": "images/Forge_ObsidianClasp.png"
  },
  "Item_Part_Nut3C": {
    "label": "Silk Cushion Lining",
    "src": "images/Forge_ElvenSilk.png"
  },
  "Item_Part_Quiver2A": {
    "label": "Stitched Quiver Tube",
    "src": "images/Forge_QuiverTube.png"
  },
  "Item_Part_Quiver2B": {
    "label": "Tanned Bow Strap",
    "src": "images/Forge_LeatherStrap.png"
  },
  "Item_Part_Quiver2C": {
    "label": "Brass Rim Collar",
    "src": "images/Forge_BrassBuckle.png"
  },
  "Item_Part_Quiver3A": {
    "label": "Deep-Forest Leather",
    "src": "images/Forge_ForestLeather.png"
  },
  "Item_Part_Quiver3B": {
    "label": "Hardened Quiver Rim",
    "src": "images/Forge_QuiverTube.png"
  },
  "Item_Part_Quiver3C": {
    "label": "Master Fletching Kit",
    "src": "images/Forge_SageFeather.png"
  },
  "Item_Part_SilverScA": {
    "label": "Tarnished Silver Scale",
    "src": "images/Forge_SilverScalePlate.png"
  },
  "Item_Part_SilverScB": {
    "label": "Polished Fin Backing",
    "src": "images/Forge_FinBacking.png"
  },
  "Item_Part_SilverScC": {
    "label": "River Shell Core",
    "src": "images/Forge_ZoraPearl.png"
  },
  "Item_Part_Sling1A": {
    "label": "Forked Deku Yoke",
    "src": "images/Forge_SlingshotYoke.png"
  },
  "Item_Part_Sling1B": {
    "label": "Elastic Vine Band",
    "src": "images/Forge_SinewCord.png"
  },
  "Item_Part_Sling1C": {
    "label": "Leather Seed Pocket",
    "src": "images/Forge_WovenSack.png"
  },
  "Item_Part_Stick2A": {
    "label": "Oak Stick Harness",
    "src": "images/Forge_SlingshotYoke.png"
  },
  "Item_Part_Stick2B": {
    "label": "Twin-Loop Strap",
    "src": "images/Forge_LeatherStrap.png"
  },
  "Item_Part_Stick2C": {
    "label": "Brass Harness Buckle",
    "src": "images/Forge_BrassBuckle.png"
  },
  "Item_Part_Stick3A": {
    "label": "Ironwood Quiver Frame",
    "src": "images/Forge_IronwoodHaft.png"
  },
  "Item_Part_Stick3B": {
    "label": "Goron Waxed Cord",
    "src": "images/Forge_SinewCord.png"
  },
  "Item_Part_Stick3C": {
    "label": "Hide Binding Wrap",
    "src": "images/Forge_HidePouch.png"
  }
};

export const ALL_FORGING_ACTORS: readonly string[] = Object.keys(FORGING_PARTS);

const SOUL_LABELS: { readonly [actor: string]: string } = {
  "Item_Soul_Stalfos": "Soul of Stalfos",
  "Item_Soul_Octorok": "Soul of Octorok",
  "Item_Soul_BigOcto": "Soul of Big Octo",
  "Item_Soul_Wallmaster": "Soul of Wallmaster",
  "Item_Soul_Floormaster": "Soul of Floormaster",
  "Item_Soul_Dodongo": "Soul of Dodongo",
  "Item_Soul_BabyDodongo": "Soul of Baby Dodongo",
  "Item_Soul_Keese": "Soul of Keese",
  "Item_Soul_Tektite": "Soul of Tektite",
  "Item_Soul_Peahat": "Soul of Peahat",
  "Item_Soul_Lizalfos": "Soul of Lizalfos and Dinolfos",
  "Item_Soul_GohmaLarva": "Soul of Gohma Larva",
  "Item_Soul_Shabom": "Soul of Shabom",
  "Item_Soul_BiriBari": "Soul of Biri and Bari",
  "Item_Soul_Tailpasaran": "Soul of Tailpasaran",
  "Item_Soul_TorchSlug": "Soul of Torch Slug",
  "Item_Soul_Skulltula": "Soul of Skulltula",
  "Item_Soul_Skullwalltula": "Soul of Skullwalltula",
  "Item_Soul_Moblin": "Soul of Moblin",
  "Item_Soul_Armos": "Soul of Armos",
  "Item_Soul_Beamos": "Soul of Beamos",
  "Item_Soul_DekuBaba": "Soul of Deku Baba",
  "Item_Soul_DekuScrub": "Soul of Deku Scrub",
  "Item_Soul_Bubble": "Soul of Bubble",
  "Item_Soul_ReDead": "Soul of ReDead and Gibdo",
  "Item_Soul_DeadHand": "Soul of Dead Hand",
  "Item_Soul_FlareDancer": "Soul of Flare Dancer",
  "Item_Soul_ShellBlade": "Soul of Shell Blade",
  "Item_Soul_LikeLike": "Soul of Like Like",
  "Item_Soul_Spike": "Soul of Spike",
  "Item_Soul_Anubis": "Soul of Anubis",
  "Item_Soul_IronKnuckle": "Soul of Iron Knuckle",
  "Item_Soul_FlyingPot": "Soul of Flying Pot",
  "Item_Soul_Freezard": "Soul of Freezard",
  "Item_Soul_Stinger": "Soul of Stinger",
  "Item_Soul_Wolfos": "Soul of Wolfos",
  "Item_Soul_Guay": "Soul of Guay",
  "Item_Soul_JabuTentacle": "Soul of Jabu-Jabu Tentacles",
  "Item_Soul_DarkLink": "Soul of Dark Link",
  "Item_Soul_Gohma": "Soul of Queen Gohma",
  "Item_Soul_KingDodongo": "Soul of King Dodongo",
  "Item_Soul_Barinade": "Soul of Barinade",
  "Item_Soul_PhantomGanon": "Soul of Phantom Ganon",
  "Item_Soul_Volvagia": "Soul of Volvagia",
  "Item_Soul_Morpha": "Soul of Morpha",
  "Item_Soul_BongoBongo": "Soul of Bongo Bongo",
  "Item_Soul_Twinrova": "Soul of Twinrova",
  "Item_Soul_R_Well": "Region Soul (Bottom of the Well)",
  "Item_Soul_NR_Well": "NPC Soul (Bottom of the Well)",
  "Item_Soul_R_DMCrater": "Region Soul (Death Mountain Crater)",
  "Item_Soul_NR_DMCrater": "NPC Soul (Death Mountain Crater)",
  "Item_Soul_R_DMTrail": "Region Soul (Death Mountain Trail)",
  "Item_Soul_NR_DMTrail": "NPC Soul (Death Mountain Trail)",
  "Item_Soul_R_Colossus": "Region Soul (Desert Colossus)",
  "Item_Soul_NR_Colossus": "NPC Soul (Desert Colossus)",
  "Item_Soul_R_GFortress": "Region Soul (Gerudo Fortress)",
  "Item_Soul_NR_GFortress": "NPC Soul (Gerudo Fortress)",
  "Item_Soul_R_GTG": "Region Soul (Gerudo Training Ground)",
  "Item_Soul_NR_GTG": "NPC Soul (Gerudo Training Ground)",
  "Item_Soul_R_GanonCastle": "Region Soul (Ganon's Castle)",
  "Item_Soul_NR_GanonCastle": "NPC Soul (Ganon's Castle)",
  "Item_Soul_R_JabuJabu": "Region Soul (Jabu-Jabu's Belly)",
  "Item_Soul_NR_JabuJabu": "NPC Soul (Jabu-Jabu's Belly)",
  "Item_Soul_R_DekuTree": "Region Soul (Deku Tree)",
  "Item_Soul_NR_DekuTree": "NPC Soul (Deku Tree)",
  "Item_Soul_R_SFMeadow": "Region Soul (Sacred Forest Meadow)",
  "Item_Soul_NR_SFMeadow": "NPC Soul (Sacred Forest Meadow)",
  "Item_Soul_R_Kakariko": "Region Soul (Kakariko Village)",
  "Item_Soul_NR_Kakariko": "NPC Soul (Kakariko Village)",
  "Item_Soul_R_Wasteland": "Region Soul (Haunted Wasteland)",
  "Item_Soul_NR_Wasteland": "NPC Soul (Haunted Wasteland)",
  "Item_Soul_R_Kokiri": "Region Soul (Kokiri Forest)",
  "Item_Soul_NR_Kokiri": "NPC Soul (Kokiri Forest)",
  "Item_Soul_R_HField": "Region Soul (Hyrule Field)",
  "Item_Soul_NR_HField": "NPC Soul (Hyrule Field)",
  "Item_Soul_R_HCastle": "Region Soul (Hyrule Castle)",
  "Item_Soul_NR_HCastle": "NPC Soul (Hyrule Castle)",
  "Item_Soul_R_GValley": "Region Soul (Gerudo Valley)",
  "Item_Soul_NR_GValley": "NPC Soul (Gerudo Valley)",
  "Item_Soul_R_LHylia": "Region Soul (Lake Hylia)",
  "Item_Soul_NR_LHylia": "NPC Soul (Lake Hylia)",
  "Item_Soul_R_GCity": "Region Soul (Goron City)",
  "Item_Soul_NR_GCity": "NPC Soul (Goron City)",
  "Item_Soul_R_ZDomain": "Region Soul (Zora's Domain)",
  "Item_Soul_NR_ZDomain": "NPC Soul (Zora's Domain)",
  "Item_Soul_R_ZRiver": "Region Soul (Zora's River)",
  "Item_Soul_NR_ZRiver": "NPC Soul (Zora's River)",
  "Item_Soul_R_ZFount": "Region Soul (Zora's Fountain)",
  "Item_Soul_NR_ZFount": "NPC Soul (Zora's Fountain)",
  "Item_Soul_R_LWoods": "Region Soul (Lost Woods)",
  "Item_Soul_NR_LWoods": "NPC Soul (Lost Woods)",
  "Item_Soul_R_Grave": "Region Soul (Graveyard)",
  "Item_Soul_NR_Grave": "NPC Soul (Graveyard)",
  "Item_Soul_N_Saria": "Soul of Saria",
  "Item_Soul_N_Malon": "Soul of Malon",
  "Item_Soul_N_Talon": "Soul of Talon",
  "Item_Soul_N_Ingo": "Soul of Ingo",
  "Item_Soul_N_Zelda": "Soul of Child Zelda",
  "Item_Soul_N_Impa": "Soul of Impa",
  "Item_Soul_N_Sheik": "Soul of Sheik",
  "Item_Soul_N_Darunia": "Soul of Darunia",
  "Item_Soul_N_DaruniaJr": "Soul of Darunia Jr.",
  "Item_Soul_N_Biggoron": "Soul of Biggoron",
  "Item_Soul_N_Medigoron": "Soul of Medigoron",
  "Item_Soul_N_KingZora": "Soul of King Zora",
  "Item_Soul_N_Ruto": "Soul of Princess Ruto",
  "Item_Soul_N_Dampe": "Soul of Dampe",
  "Item_Soul_N_Anju": "Soul of Anju",
  "Item_Soul_N_PoeCollector": "Soul of Poe Collector",
  "Item_Soul_N_Skulltula": "Soul of Skulltula Family",
  "Item_Soul_N_SkullKid": "Soul of Skull Kid",
  "Item_Soul_N_Fishman": "Soul of Fishing Owner",
  "Item_Soul_N_RunningMan": "Soul of Running Man",
  "Item_Soul_N_Nabooru": "Soul of Nabooru",
  "Item_Soul_N_Shopkeepers": "Soul of Shopkeepers",
  "Item_Soul_N_MaskSalesman": "Soul of Happy Mask Salesman",
  "Item_Soul_N_KokiriFolk": "Soul of Kokiri Townsfolk",
  "Item_Soul_N_HylianFolk": "Soul of Hylian Townsfolk",
  "Item_Soul_N_GoronFolk": "Soul of Goron Townsfolk",
  "Item_Soul_N_ZoraFolk": "Soul of Zora Townsfolk",
  "Item_Soul_N_GerudoFolk": "Soul of Gerudo Townsfolk",
  "Item_Soul_Lang_Hylian": "Hylian Language Soul",
  "Item_Soul_Lang_Gerudo": "Gerudo Language Soul",
  "Item_Soul_Lang_Zora": "Zora Language Soul",
  "Item_Soul_Lang_Goron": "Goron Language Soul",
  "Item_Soul_Lang_Kokiri": "Kokiri Language Soul"
};

export const ALL_SOUL_ACTORS: readonly string[] = Object.keys(SOUL_LABELS);

const TRAP_CODE_LABELS: { readonly [code: string]: string } = {
  "Hookshot": "Progressive Hookshot",
  "Bow": "Bow",
  "Slingshot": "Slingshot",
  "Boomerang": "Boomerang",
  "BombBag": "Bomb Bag",
  "Hammer": "Megaton Hammer",
  "IronBoots": "Iron Boots",
  "HoverBoots": "Hover Boots",
  "Strength": "Progressive Strength Upgrade",
  "Scale": "Progressive Scale",
  "Lens": "Lens of Truth",
  "Magic": "Magic Meter",
  "FireArrows": "Fire Arrows",
  "IceArrows": "Ice Arrows",
  "LightArrows": "Light Arrows",
  "DinsFire": "Dins Fire",
  "FaroresWind": "Farores Wind",
  "NayrusLove": "Nayrus Love",
  "Ocarina": "Ocarina",
  "KokiriSword": "Kokiri Sword",
  "MirrorShield": "Mirror Shield",
  "GoronTunic": "Goron Tunic",
  "ZoraTunic": "Zora Tunic",
  "Agony": "Stone of Agony",
  "KokiriEmerald": "Kokiri Emerald",
  "KokiriEm": "Kokiri Emerald",
  "KokiriEmrld": "Kokiri Emerald",
  "GoronRuby": "Goron Ruby",
  "ZoraSapphire": "Zora Sapphire",
  "ZoraSaph": "Zora Sapphire",
  "ZoraSapph": "Zora Sapphire",
  "ForestMedallion": "Forest Medallion",
  "ForestMed": "Forest Medallion",
  "FireMedallion": "Fire Medallion",
  "FireMed": "Fire Medallion",
  "WaterMedallion": "Water Medallion",
  "WaterMed": "Water Medallion",
  "ShadowMedallion": "Shadow Medallion",
  "ShadowMed": "Shadow Medallion",
  "SpiritMedallion": "Spirit Medallion",
  "SpiritMed": "Spirit Medallion",
  "LightMedallion": "Light Medallion",
  "LightMed": "Light Medallion",
  "MirrorSh": "Mirror Shield",
  "MirrorShld": "Mirror Shield",
  "KokiriSw": "Kokiri Sword",
  "FaroreWd": "Farores Wind",
  "LightArr": "Light Arrows",
  "HoverBoot": "Hover Boots",
  "Lullaby": "Zeldas Lullaby",
  "EponaSong": "Eponas Song",
  "SariaSong": "Sarias Song",
  "SunSong": "Suns Song",
  "TimeSong": "Song of Time",
  "StormSong": "Song of Storms",
  "Minuet": "Minuet of Forest",
  "Bolero": "Bolero of Fire",
  "Serenade": "Serenade of Water",
  "Requiem": "Requiem of Spirit",
  "Nocturne": "Nocturne of Shadow",
  "Prelude": "Prelude of Light"
};

const POUCH_LABELS: { readonly [actor: string]: string } = {
  "Animal_Fish_Blue": "Fish",
  "Animal_Insect": "Bug",
  "Armor_Adult_Gauntlet_Gold": "Golden Gauntlets",
  "Armor_Adult_Gauntlet_Silver": "Silver Gauntlets",
  "Armor_Adult_Goron": "Goron Tunic",
  "Armor_Adult_HeavyBoot": "Iron Boots",
  "Armor_Adult_HoverBoot": "Hover Boots",
  "Armor_Adult_Normal": "Hero's Clothes",
  "Armor_Adult_Zora": "Zora Tunic",
  "Armor_Child_Gauntlet_Goron": "Goron Bracelet",
  "Armor_Child_Mask_Amiibo0": "Fairy-Kid Mask",
  "Armor_Child_Mask_Amiibo1": "Princess Mask",
  "Armor_Child_Mask_Bunny": "Bunny Hood",
  "Armor_Child_Mask_Gerudo": "Gerudo Mask",
  "Armor_Child_Mask_Goron": "Goron Mask",
  "Armor_Child_Mask_Keaton": "Keaton Mask",
  "Armor_Child_Mask_Skull": "Skull Mask",
  "Armor_Child_Mask_Spooky": "Spooky Mask",
  "Armor_Child_Mask_Truth": "Mask of Truth",
  "Armor_Child_Mask_Zora": "Zora Mask",
  "Armor_GlassTruth": "Lenses of Truth",
  "Item_AgonyStone": "Echo Gem",
  "Item_AlarmCucco": "Wake-Up Cucco",
  "Item_Arrow_Fire": "Fire Arrow",
  "Item_Arrow_Ice": "Ice Arrow",
  "Item_Arrow_Light": "Light Arrow",
  "Item_Arrow_Normal": "Arrow",
  "Item_BombBag_Large": "Biggest Bomb Bag",
  "Item_BombBag_Medium": "Bigger Bomb Bag",
  "Item_BombBag_Small": "Bomb Bag",
  "Item_BombBundle_Small": "Five Bombs",
  "Item_Bomb": "Bomb",
  "Item_BombchuBundle_Large": "20 Bombchus",
  "Item_BombchuBundle_Medium": "10 Bombchus",
  "Item_BombchuBundle_Small": "Five Bombchus",
  "Item_Bombchu": "Bombchu",
  "Item_Boomerang": "Boomerang",
  "Item_Bottle_BigPoe": "Big Poe",
  "Item_Bottle_BlueFire": "Blue Fire",
  "Item_Bottle_BluePotion": "Blue Potion",
  "Item_Bottle_Bug": "Bug",
  "Item_Bottle_Fairy": "Fairy",
  "Item_Bottle_Fish": "Fish",
  "Item_Bottle_GreenPotion": "Green Potion",
  "Item_Bottle_HalfMilk": "Half-Full Lon Lon Milk",
  "Item_Bottle_Letter": "Bottle",
  "Item_Bottle_Milk": "Lon Lon Milk",
  "Item_Bottle": "Empty Bottle",
  "Item_Bottle_Poe": "Poe",
  "Item_Bottle_RedPotion": "Red Potion",
  "Item_BrokenSword": "Broken Goron Sword",
  "Item_BulletBag_Large": "Biggest Deku-Seed Bag",
  "Item_BulletBag_Medium": "Bigger Deku-Seed Bag",
  "Item_BulletBag_Small": "Deku-Seed Bag",
  "Item_ClaimCheck": "Biggoron Receipt",
  "Item_CojiroCucco": "Cojiro",
  "Item_DekuNut": "Deku Nut",
  "Item_DekuSeed": "Deku Seed",
  "Item_DekuStickBundle_Small": "Three Deku Sticks",
  "Item_DekuStick": "Deku Stick",
  "Item_DinFire": "Din's Fire",
  "Item_Dungeon_BossKey": "Boss Key",
  "Item_Dungeon_Compass": "Compass",
  "Item_Dungeon_Map": "Dungeon Map",
  "Item_Dungeon_SmallKey": "Small Key",
  "Item_EyeDrop": "Specialty Eye Drops",
  "Item_EyeballFrog": "Eyeball Frog",
  "Item_FairyBless_DefenseDouble": "Gift of Halved Damage",
  "Item_FairyBless_MPDouble": "Gift of Doubled Magic",
  "Item_FairyBless_MP": "Gift of Improved Spin",
  "Item_FaroreWind": "Farore's Wind",
  "Item_FishingRod": "Fishing Rod",
  "Item_Hammer": "Megaton Hammer",
  "Item_Hookshot": "Hookshot",
  "Item_Longshot": "Longshot",
  "Item_MagicBean": "Magic Beans",
  "Item_Medal_Fire": "Fire Medallion",
  "Item_Medal_Forest": "Forest Medallion",
  "Item_Medal_Light": "Light Medallion",
  "Item_Medal_Shadow": "Shadow Medallion",
  "Item_Medal_Spirit": "Spirit Medallion",
  "Item_Medal_Water": "Water Medallion",
  "Item_Melody_EponaSong": "Epona's Song",
  "Item_Melody_FireBolero": "Bolero of Fire",
  "Item_Melody_ForestMinuet": "Minuet of the Forest",
  "Item_Melody_LightPrelude": "Prelude of Light",
  "Item_Melody_SariaSong": "Saria's Song",
  "Item_Melody_ScarecrowSong": "Scarecrow Song",
  "Item_Melody_ShadowNocturne": "Nocturne of Shadow",
  "Item_Melody_SpiritRequiem": "Requiem of Spirit",
  "Item_Melody_StormSong": "Song of Storms",
  "Item_Melody_SunSong": "Sun's Song",
  "Item_Melody_TimeSong": "Song of Time",
  "Item_Melody_WaterSerenade": "Serenade of Water",
  "Item_Melody_ZeldaLullaby": "Zelda's Lullaby",
  "Item_NayruLove": "Nayru's Love",
  "Item_NutBag_Large": "Biggest Deku-Nut Bag",
  "Item_NutBag_Medium": "Bigger Deku-Nut Bag",
  "Item_NutBag_Small": "Deku-Nut Bag",
  "Item_Ocarina_Fairy": "Fairy Ocarina",
  "Item_Ocarina_Time": "Ocarina of Time",
  "Item_OddMushroom": "Odd Mushroom",
  "Item_OddPowder": "Odd Poultice",
  "Item_PoacherSaw": "Poacher's Saw",
  "Item_PocketCucco": "Pocket Cucco",
  "Item_PocketEgg": "Pocket Egg",
  "Item_Prescription": "Prescription",
  "Item_Quiver_Large": "Biggest Quiver",
  "Item_Quiver_Medium": "Bigger Quiver",
  "Item_Quiver_Small": "Quiver",
  "Item_Scale_Gold": "Golden Scale",
  "Item_Scale_Silver": "Silver Scale",
  "Item_ScrubBusinessSeed": "Deku Seeds",
  "Item_StickBag_Large": "Biggest Deku-Stick Bag",
  "Item_StickBag_Medium": "Bigger Deku-Stick Bag",
  "Item_StickBag_Small": "Deku-Stick Bag",
  "Item_Stone_Fire": "Goron's Ruby",
  "Item_Stone_Forest": "Kokiri's Emerald",
  "Item_Stone_Water": "Zora's Sapphire",
  "Item_Token_Gerudo": "Gerudo Pass",
  "Item_Token_Gold": "Gold Skulltula Token",
  "Item_Wallet_Large": "Giant's Wallet",
  "Item_Wallet_Medium": "Adult's Wallet",
  "Item_Wallet_Small": "Kokiri Wallet",
  "Item_WeirdEgg": "Weird Egg",
  "Item_ZeldaLetter": "Zelda's Letter",
  "Obj_Armor_Child_Normal": "Kokiri Tunic",
  "Obj_ArrowBundle_Large": "10 Arrows",
  "Obj_ArrowBundle_Medium": "Five Arrows",
  "Obj_ArrowBundle_Small": "Three Arrows",
  "Obj_BlueFire_A_01": "Blue Fire",
  "Obj_DekuSeed": "Three Deku Seeds",
  "Obj_FairySpirit": "Fairy Spirit",
  "Obj_Fairy": "Fairy",
  "Obj_Heart_Container": "Heart Container",
  "Obj_Heart": "Recovery Heart",
  "Obj_Heart_Piece": "Piece of Heart",
  "Obj_MagicJar_Large": "Large Magic Jar",
  "Obj_MagicJar_Small": "Small Magic Jar",
  "Obj_MiniGame_SmallKey": "Door Key",
  "Obj_Rupee_Blue": "Blue Rupee",
  "Obj_Rupee_Gold": "Gold Rupee",
  "Obj_Rupee_Green": "Green Rupee",
  "Obj_Rupee_Purple": "Purple Rupee",
  "Obj_Rupee_Red": "Red Rupee",
  "Obj_Spirit_Poe_Big": "Big Poe",
  "Obj_Spirit_Poe": "Poe",
  "Pouch_Amiibo": "amiibo",
  "Pouch_Range_BowAndArrow_Fire": "Bow + Fire Arrow",
  "Pouch_Range_BowAndArrow_Ice": "Bow + Ice Arrow",
  "Pouch_Range_BowAndArrow_Light": "Bow + Light Arrow",
  "Shop_ArrowBundle_01": "10 Arrows",
  "Shop_ArrowBundle_02": "30 Arrows",
  "Shop_ArrowBundle_03": "50 Arrows",
  "Shop_BombBundle_01": "Five Bombs",
  "Shop_BombBundle_02": "10 Bombs",
  "Shop_BombBundle_03": "20 Bombs",
  "Shop_BombBundle_04": "30 Bombs",
  "Shop_BombchuBundle_01": "10 Bombchus",
  "Shop_BombchuBundle_02": "20 Bombchus",
  "Shop_BombchuBundle_03": "Bombchu",
  "Shop_BombchuBundle_04": "Three Bombchus",
  "Shop_BombchuBundle_05": "Five Bombchus",
  "Shop_BombchuBundle_06": "Eight Bombchus",
  "Shop_BombchuBundle_07": "15 Bombchus",
  "Shop_BombchuBundle_08": "30 Bombchus",
  "Shop_DekuNutBundle_01": "Five Deku Nuts",
  "Shop_DekuNutBundle_02": "10 Deku Nuts",
  "Shop_DekuSeedBundle_01": "30 Deku Seeds",
  "Shop_DekuSeedBundle_02": "10 Deku Seeds",
  "Shop_DekuStick": "Deku Stick",
  "Shop_DekuStickBundle_Medium": "Five Deku Sticks",
  "Shop_Heart": "Recovery Heart",
  "Shop_Heart_Bundle": "Recovery Hearts (3)",
  "TBox_DekuNutBundle": "Three Deku Nuts",
  "TBox_DekuSeedBundle": "Five Deku Seeds",
  "Weapon_Range_Bow": "Fairy Bow",
  "Weapon_Range_SlingShot": "Fairy Slingshot",
  "Weapon_Shield_Deku": "Deku Shield",
  "Weapon_Shield_Hylian": "Hylian Shield",
  "Weapon_Shield_Mirror": "Mirror Shield",
  "Weapon_SinkingLure": "Sinking Lure",
  "Weapon_Sword_Biggoron": "Biggoron Sword",
  "Weapon_Sword_BrokenGiant": "Broken Giant's Knife",
  "Weapon_Sword_Giant": "Giant's Knife",
  "Weapon_Sword_Kokiri": "Kokiri Sword",
  "Weapon_Sword_Master": "Master Sword",
  "Item_Heart": "Recovery Heart",
  "Item_Heart_Piece": "Piece of Heart",
  "Item_Heart_Container": "Heart Container",
  "Tbox_MagicJar_Small": "Small Magic Jar",
  "Shop_MagicJar_Small": "Small Magic Jar",
  "Tbox_MagicJar_Large": "Large Magic Jar",
  "Shop_MagicJar_Large": "Large Magic Jar",
  "TBox_Rupee_Green": "Green Rupee",
  "TBox_Rupee_Blue": "Blue Rupee",
  "TBox_Rupee_Red": "Red Rupee",
  "TBox_Rupee_Purple": "Purple Rupee",
  "TBox_Rupee_Gold": "Gold Rupee",
  "Obj_Rupee_Silver": "Silver Rupee",
  "Obj_Token_Gold": "Gold Skulltula Token",
  "Item_Rando_MasterSword": "Master Sword",
  "Item_Rando_Nothing": "Nothing",
  "Obj_ScrubBusinessSeed": "Deku Seeds"
};

const DUNGEON_LABELS: { readonly [key: string]: string } = {
  DekuTree: "Inside the Deku Tree",
  InsideTheDekuTree: "Inside the Deku Tree",
  Deku: "Inside the Deku Tree",
  DodongoCavern: "Dodongo's Cavern",
  Dodongo: "Dodongo's Cavern",
  JabuJabu: "Jabu-Jabu's Belly",
  InsideJabuJabuBelly: "Jabu-Jabu's Belly",
  Jabu: "Jabu-Jabu's Belly",
  ForestTemple: "Forest Temple",
  FireTemple: "Fire Temple",
  WaterTemple: "Water Temple",
  ShadowTemple: "Shadow Temple",
  SpiritTemple: "Spirit Temple",
  UnderWell: "Bottom of the Well",
  BottomOfTheWell: "Bottom of the Well",
  Well: "Bottom of the Well",
  IceCavern: "Ice Cavern",
  GerudoTrainingGround: "Gerudo Training Ground",
  GTG: "Gerudo Training Ground",
  GanonCastle: "Ganon's Castle",
  InsideGanonCastle: "Ganon's Castle",
  Ganon: "Ganon's Castle",
};

const DUNGEON_CANONICAL_KEYS: { readonly [key: string]: string } = {
  DekuTree: "DekuTree",
  InsideTheDekuTree: "DekuTree",
  Deku: "DekuTree",
  DodongoCavern: "DodongoCavern",
  Dodongo: "DodongoCavern",
  JabuJabu: "JabuJabu",
  InsideJabuJabuBelly: "JabuJabu",
  Jabu: "JabuJabu",
  ForestTemple: "ForestTemple",
  FireTemple: "FireTemple",
  WaterTemple: "WaterTemple",
  ShadowTemple: "ShadowTemple",
  SpiritTemple: "SpiritTemple",
  UnderWell: "UnderWell",
  BottomOfTheWell: "UnderWell",
  Well: "UnderWell",
  IceCavern: "IceCavern",
  GerudoTrainingGround: "GerudoTrainingGround",
  GTG: "GerudoTrainingGround",
  GanonCastle: "GanonCastle",
  InsideGanonCastle: "GanonCastle",
  Ganon: "GanonCastle",
};

export function normalizeDungeonKey(suffix: string): string {
  return DUNGEON_CANONICAL_KEYS[suffix] ?? suffix;
}

export const SHUFFLED_DUNGEON_ITEM_ACTORS: readonly string[] = [
  "Item_Map_Deku",
  "Item_Map_Dodongo",
  "Item_Map_Jabu",
  "Item_Map_ForestTemple",
  "Item_Map_FireTemple",
  "Item_Map_WaterTemple",
  "Item_Map_ShadowTemple",
  "Item_Map_SpiritTemple",
  "Item_Map_Well",
  "Item_Map_IceCavern",
  "Item_Compass_Deku",
  "Item_Compass_Dodongo",
  "Item_Compass_Jabu",
  "Item_Compass_ForestTemple",
  "Item_Compass_FireTemple",
  "Item_Compass_WaterTemple",
  "Item_Compass_ShadowTemple",
  "Item_Compass_SpiritTemple",
  "Item_Compass_Well",
  "Item_Compass_IceCavern",
  "Item_BossKey_ForestTemple",
  "Item_BossKey_FireTemple",
  "Item_BossKey_WaterTemple",
  "Item_BossKey_ShadowTemple",
  "Item_BossKey_SpiritTemple",
  "Item_BossKey_Ganon",
  "Item_KeyRing_ForestTemple",
  "Item_KeyRing_FireTemple",
  "Item_KeyRing_WaterTemple",
  "Item_KeyRing_ShadowTemple",
  "Item_KeyRing_SpiritTemple",
  "Item_KeyRing_Well",
  "Item_KeyRing_GTG",
  "Item_KeyRing_Ganon",
];

/**
 * Bundle containers in PouchActorInfo that cause the engine to emit BOTH
 * the base BundleActor (with count = BundleActorNum) AND the container actor (count = 1)
 * on the same frame.
 */
export const BUNDLE_CONTAINERS: { readonly [actor: string]: { readonly baseActor: string; readonly amount: number } } = {
  TBox_Rupee_Green: { baseActor: "Obj_Rupee_Green", amount: 1 },
  Obj_Rupee_Blue: { baseActor: "Obj_Rupee_Green", amount: 5 },
  TBox_Rupee_Blue: { baseActor: "Obj_Rupee_Green", amount: 5 },
  Obj_Rupee_Red: { baseActor: "Obj_Rupee_Green", amount: 20 },
  TBox_Rupee_Red: { baseActor: "Obj_Rupee_Green", amount: 20 },
  Obj_Rupee_Purple: { baseActor: "Obj_Rupee_Green", amount: 50 },
  TBox_Rupee_Purple: { baseActor: "Obj_Rupee_Green", amount: 50 },
  Obj_Rupee_Gold: { baseActor: "Obj_Rupee_Green", amount: 200 },
  TBox_Rupee_Gold: { baseActor: "Obj_Rupee_Green", amount: 200 },
  Item_BombBundle_Small: { baseActor: "Item_Bomb", amount: 5 },
  Obj_Bomb: { baseActor: "Item_Bomb", amount: 5 },
  Shop_BombBundle_01: { baseActor: "Item_Bomb", amount: 5 },
  Shop_BombBundle_02: { baseActor: "Item_Bomb", amount: 10 },
  Shop_BombBundle_03: { baseActor: "Item_Bomb", amount: 20 },
  Shop_BombBundle_04: { baseActor: "Item_Bomb", amount: 30 },
  Item_BombchuBundle_Small: { baseActor: "Item_Bombchu", amount: 5 },
  Item_BombchuBundle_Medium: { baseActor: "Item_Bombchu", amount: 10 },
  Item_BombchuBundle_Large: { baseActor: "Item_Bombchu", amount: 20 },
  Obj_Bombchu: { baseActor: "Item_Bombchu", amount: 5 },
  Pouch_Bombchu: { baseActor: "Item_Bombchu", amount: 5 },
  Shop_BombchuBundle_01: { baseActor: "Item_Bombchu", amount: 10 },
  Shop_BombchuBundle_02: { baseActor: "Item_Bombchu", amount: 20 },
  Shop_BombchuBundle_03: { baseActor: "Item_Bombchu", amount: 1 },
  Shop_BombchuBundle_04: { baseActor: "Item_Bombchu", amount: 3 },
  Shop_BombchuBundle_05: { baseActor: "Item_Bombchu", amount: 5 },
  Shop_BombchuBundle_06: { baseActor: "Item_Bombchu", amount: 8 },
  Shop_BombchuBundle_07: { baseActor: "Item_Bombchu", amount: 15 },
  Shop_BombchuBundle_08: { baseActor: "Item_Bombchu", amount: 30 },
  Item_DekuStickBundle_Small: { baseActor: "Item_DekuStick", amount: 3 },
  Shop_DekuStickBundle_Medium: { baseActor: "Item_DekuStick", amount: 5 },
  Obj_ArrowBundle_Small: { baseActor: "Item_Arrow_Normal", amount: 3 },
  Obj_ArrowBundle_Medium: { baseActor: "Item_Arrow_Normal", amount: 5 },
  Obj_ArrowBundle_Large: { baseActor: "Item_Arrow_Normal", amount: 10 },
  TBox_ArrowBundle_Small: { baseActor: "Item_Arrow_Normal", amount: 3 },
  TBox_ArrowBundle_Medium: { baseActor: "Item_Arrow_Normal", amount: 5 },
  TBox_ArrowBundle_Large: { baseActor: "Item_Arrow_Normal", amount: 10 },
  Shop_ArrowBundle_01: { baseActor: "Item_Arrow_Normal", amount: 10 },
  Shop_ArrowBundle_02: { baseActor: "Item_Arrow_Normal", amount: 30 },
  Shop_ArrowBundle_03: { baseActor: "Item_Arrow_Normal", amount: 50 },
  TBox_DekuNutBundle: { baseActor: "Item_DekuNut", amount: 3 },
  Shop_DekuNutBundle_01: { baseActor: "Item_DekuNut", amount: 5 },
  Shop_DekuNutBundle_02: { baseActor: "Item_DekuNut", amount: 10 },
  Obj_DekuSeed: { baseActor: "Item_DekuSeed", amount: 3 },
  TBox_DekuSeedBundle: { baseActor: "Item_DekuSeed", amount: 5 },
  Shop_DekuSeedBundle_01: { baseActor: "Item_DekuSeed", amount: 30 },
  Shop_DekuSeedBundle_02: { baseActor: "Item_DekuSeed", amount: 10 },
  Shop_Heart_Bundle: { baseActor: "Obj_Heart", amount: 3 },
};

const DERIVED_PREFIXES = [
  "Obj_RandoWaterDrop_",
  "Obj_RandoWater_",
  "Obj_RandoDrop_",
  "Obj_Rando_",
  "Shop_Rando_",
] as const;

export function stripDerivedForm(actor: string): string {
  let cur = actor.trim();
  if (cur.endsWith("_GS") && cur.length > 3) {
    cur = cur.slice(0, -3);
  }
  for (const prefix of DERIVED_PREFIXES) {
    if (cur.startsWith(prefix) && cur.length > prefix.length) {
      cur = cur.slice(prefix.length);
      break;
    }
  }
  if (cur.endsWith("_GS") && cur.length > 3) {
    cur = cur.slice(0, -3);
  }
  return cur;
}

export function unwrapDerivedActor(
  rawActor: string,
  seedActors?: SeedActorMap,
): { canonical: string; seedLabel?: string; isBundleContainer: boolean; bundleBase?: string; bundleAmount?: number } {
  const trimmed = rawActor.trim();
  const seedHit = seedActors?.[trimmed];
  let seedLabel = seedHit?.label;
  let candidate = seedHit?.actor ? stripDerivedForm(seedHit.actor) : stripDerivedForm(trimmed);

  // Also check if stripped candidate itself is in seedActors (e.g. Obj_Rando_Item_AP_xxx -> Item_AP_xxx)
  if (!seedLabel && seedActors?.[candidate]?.label) {
    seedLabel = seedActors[candidate].label;
  }

  // Special case: Obj_Rando_Item_Bombchu / Shop_Rando_Item_Bombchu is a 20-pack bundle in OotrR
  if (
    (trimmed === "Obj_Rando_Item_Bombchu" || trimmed === "Shop_Rando_Item_Bombchu" || seedHit?.actor === "Obj_Rando_Item_Bombchu")
  ) {
    return { canonical: "Item_Bombchu", seedLabel, isBundleContainer: true, bundleBase: "Item_Bombchu", bundleAmount: 20 };
  }

  // Skulltula _GS native drops that have BundleActor in PouchActorInfo
  if (trimmed === "Obj_DekuNut_GS" || seedHit?.actor === "Obj_DekuNut_GS") {
    return { canonical: "Item_DekuNut", seedLabel, isBundleContainer: true, bundleBase: "Item_DekuNut", bundleAmount: 3 };
  }
  if (trimmed === "Obj_DekuSeed_GS" || seedHit?.actor === "Obj_DekuSeed_GS") {
    return { canonical: "Item_DekuSeed", seedLabel, isBundleContainer: true, bundleBase: "Item_DekuSeed", bundleAmount: 5 };
  }

  const bundle = BUNDLE_CONTAINERS[candidate];
  if (bundle) {
    return {
      canonical: candidate,
      seedLabel,
      isBundleContainer: true,
      bundleBase: bundle.baseActor,
      bundleAmount: bundle.amount,
    };
  }

  return { canonical: candidate, seedLabel, isBundleContainer: false };
}

export interface CoalesceSpec {
  readonly family: string;
  readonly unitSingular: string;
  readonly unitPlural: string;
  readonly visualForTotal: (total: number) => ItemVisual;
}

export function resolveCoalesceGroup(canonical: string): CoalesceSpec | null {
  if (
    canonical === "Obj_Rupee_Green" ||
    canonical === "Obj_Rupee_Blue" ||
    canonical === "Obj_Rupee_Red" ||
    canonical === "Obj_Rupee_Purple" ||
    canonical === "Obj_Rupee_Gold" ||
    canonical === "TBox_Rupee_Green" ||
    canonical === "TBox_Rupee_Blue" ||
    canonical === "TBox_Rupee_Red" ||
    canonical === "TBox_Rupee_Purple" ||
    canonical === "TBox_Rupee_Gold"
  ) {
    return {
      family: "rupee",
      unitSingular: "Rupee",
      unitPlural: "Rupees",
      visualForTotal: (total: number) => {
        if (total >= 200) return { kind: "bntx", item: "Obj_Rupee_Gold" };
        if (total >= 50) return { kind: "bntx", item: "Obj_Rupee_Purple" };
        if (total >= 20) return { kind: "bntx", item: "Obj_Rupee_Red" };
        if (total >= 5) return { kind: "bntx", item: "Obj_Rupee_Blue" };
        return { kind: "bntx", item: "Obj_Rupee_Green" };
      },
    };
  }
  if (
    canonical === "Obj_Heart" ||
    canonical === "Item_Heart" ||
    canonical === "Shop_Heart" ||
    canonical === "Shop_Heart_Bundle"
  ) {
    return {
      family: "heart",
      unitSingular: "Recovery Heart",
      unitPlural: "Recovery Hearts",
      visualForTotal: () => ({ kind: "image", src: "images/Heart_Recovery.png" }),
    };
  }
  if (canonical === "Obj_MagicJar_Small" || canonical === "Tbox_MagicJar_Small" || canonical === "Shop_MagicJar_Small") {
    return {
      family: "magic_small",
      unitSingular: "Small Magic Jar",
      unitPlural: "Small Magic Jars",
      visualForTotal: () => ({ kind: "image", src: "images/Magic_Small.png" }),
    };
  }
  if (canonical === "Obj_MagicJar_Large" || canonical === "Tbox_MagicJar_Large" || canonical === "Shop_MagicJar_Large") {
    return {
      family: "magic_large",
      unitSingular: "Large Magic Jar",
      unitPlural: "Large Magic Jars",
      visualForTotal: () => ({ kind: "image", src: "images/Magic_Large.png" }),
    };
  }
  if (
    canonical === "Item_Arrow_Normal" ||
    canonical.startsWith("Obj_ArrowBundle_") ||
    canonical.startsWith("TBox_ArrowBundle_") ||
    canonical.startsWith("Shop_ArrowBundle_")
  ) {
    return {
      family: "arrows",
      unitSingular: "Arrow",
      unitPlural: "Arrows",
      visualForTotal: () => ({ kind: "bntx", item: "Item_Arrow_Normal" }),
    };
  }
  if (
    canonical === "Item_Bomb" ||
    canonical === "Obj_Bomb" ||
    canonical.startsWith("Item_BombBundle_") ||
    canonical.startsWith("Shop_BombBundle_")
  ) {
    return {
      family: "bombs",
      unitSingular: "Bomb",
      unitPlural: "Bombs",
      visualForTotal: () => ({ kind: "bntx", item: "Item_Bomb" }),
    };
  }
  if (
    canonical === "Item_Bombchu" ||
    canonical === "Obj_Bombchu" ||
    canonical === "Pouch_Bombchu" ||
    canonical.startsWith("Item_BombchuBundle_") ||
    canonical.startsWith("Shop_BombchuBundle_")
  ) {
    return {
      family: "bombchus",
      unitSingular: "Bombchu",
      unitPlural: "Bombchus",
      visualForTotal: () => ({ kind: "bntx", item: "Item_Bombchu" }),
    };
  }
  if (
    canonical === "Item_DekuSeed" ||
    canonical === "Obj_DekuSeed" ||
    canonical === "TBox_DekuSeedBundle" ||
    canonical.startsWith("Shop_DekuSeedBundle_") ||
    canonical.endsWith("ScrubBusinessSeed")
  ) {
    return {
      family: "seeds",
      unitSingular: "Deku Seed",
      unitPlural: "Deku Seeds",
      visualForTotal: () => ({ kind: "bntx", item: "Item_DekuSeed" }),
    };
  }
  if (
    canonical === "Item_DekuNut" ||
    canonical === "Obj_DekuNut" ||
    canonical === "TBox_DekuNutBundle" ||
    canonical.startsWith("Shop_DekuNutBundle_")
  ) {
    return {
      family: "nuts",
      unitSingular: "Deku Nut",
      unitPlural: "Deku Nuts",
      visualForTotal: () => ({ kind: "bntx", item: "Item_DekuNut" }),
    };
  }
  if (
    canonical === "Item_DekuStick" ||
    canonical === "Obj_DekuStick" ||
    canonical.startsWith("Item_DekuStickBundle_") ||
    canonical.startsWith("Shop_DekuStick")
  ) {
    return {
      family: "sticks",
      unitSingular: "Deku Stick",
      unitPlural: "Deku Sticks",
      visualForTotal: () => ({ kind: "bntx", item: "Item_DekuStick" }),
    };
  }
  return null;
}

export function resolveItemVisual(rawActor: string, seedActors?: SeedActorMap): ItemVisual {
  const { canonical } = unwrapDerivedActor(rawActor, seedActors);

  if (IMAGE_ICONS[canonical]) {
    return { kind: "image", src: IMAGE_ICONS[canonical] };
  }
  if (FORGING_PARTS[canonical]) {
    return { kind: "image", src: FORGING_PARTS[canonical].src };
  }
  if (canonical.startsWith("Item_Part_")) {
    return { kind: "image", src: "images/Forge_DamascusWedge.png" };
  }
  if (canonical.startsWith("Item_Soul_")) {
    return { kind: "image", src: "images/Soul_Enemy.png" };
  }
  if (canonical.startsWith("Item_Trap_")) {
    return { kind: "image", src: "images/Ice_Trap.png" };
  }
  if (canonical.startsWith("Item_AP_")) {
    return { kind: "image", src: "images/AP_Item.png" };
  }
  if (canonical.startsWith("Item_Melody_")) {
    return { kind: "image", src: "images/Song_Lullaby.png" };
  }

  const aliased = BNTX_ALIASES[canonical] ?? canonical;
  if (VALID_BNTX_ICONS.has(aliased)) {
    return { kind: "bntx", item: aliased };
  }

  if (
    canonical.startsWith("Item_KeyRing_") ||
    canonical.startsWith("Item_SmallKey_") ||
    canonical.startsWith("Item_Dungeon_SmallKey")
  ) {
    return { kind: "bntx", item: "Item_Dungeon_SmallKey" };
  }
  if (canonical.startsWith("Item_BossKey_") || canonical.startsWith("Item_Dungeon_BossKey")) {
    return { kind: "bntx", item: "Item_Dungeon_BossKey" };
  }
  if (canonical.startsWith("Item_Map_") || canonical.startsWith("Item_Dungeon_Map")) {
    return { kind: "bntx", item: "Item_Dungeon_Map" };
  }
  if (canonical.startsWith("Item_Compass_") || canonical.startsWith("Item_Dungeon_Compass")) {
    return { kind: "bntx", item: "Item_Dungeon_Compass" };
  }
  if (canonical.startsWith("Item_Mask_") || canonical.startsWith("Shop_Mask_")) {
    const suffix = canonical.replace(/^(Item_Mask_|Shop_Mask_)/, "");
    const maskCandidate = `Armor_Child_Mask_${suffix}`;
    if (VALID_BNTX_ICONS.has(maskCandidate)) {
      return { kind: "bntx", item: maskCandidate };
    }
  }
  if (canonical.startsWith("Shop_Bottle_") || canonical.startsWith("Obj_Bottle_")) {
    const suffix = canonical.replace(/^(Shop_Bottle_|Obj_Bottle_)/, "");
    const bottleCandidate = `Item_Bottle_${suffix}`;
    if (VALID_BNTX_ICONS.has(bottleCandidate)) {
      return { kind: "bntx", item: bottleCandidate };
    }
    return { kind: "bntx", item: "Item_Bottle" };
  }

  return { kind: "builtin", name: "star", tint: "#facc15" };
}

function formatDungeonSuffix(suffix: string): string {
  return DUNGEON_LABELS[suffix] ?? suffix.replace(/([a-z])([A-Z])/g, "$1 $2");
}

export function resolveItemLabel(rawActor: string, count = 1, seedActors?: SeedActorMap): string {
  const { canonical, seedLabel } = unwrapDerivedActor(rawActor, seedActors);

  if (canonical.startsWith("Item_Trap_")) {
    if (seedLabel) {
      const low = seedLabel.toLowerCase();
      if (low.startsWith("ice trap")) {
        return seedLabel;
      }
      if (low.startsWith("trap:")) {
        const inner = seedLabel.slice(5).trim();
        return inner ? `Ice Trap (${inner})` : "Ice Trap";
      }
    }
    let code = canonical.slice("Item_Trap_".length);
    if (code.startsWith("X")) {
      code = code.replace(/^X\d+_/, "").replace(/_\d+$/, "");
    }
    const disguised = TRAP_CODE_LABELS[code];
    return disguised ? `Ice Trap (${disguised})` : "Ice Trap";
  }

  // Dungeon-specific items (shuffled & vanilla DungeonInfo) — formatted before seedLabel
  // so short-folder world pickups (e.g. "Map (Jabu Jabus Belly)") use consistent punctuated titles.
  if (canonical.startsWith("Item_KeyRing_")) {
    return `Key Ring (${formatDungeonSuffix(canonical.slice("Item_KeyRing_".length))})`;
  }
  if (canonical.startsWith("Item_SmallKey_")) {
    const d = formatDungeonSuffix(canonical.slice("Item_SmallKey_".length));
    return count > 1 ? `${count}x Small Key (${d})` : `Small Key (${d})`;
  }
  if (canonical.startsWith("Item_Dungeon_SmallKey_")) {
    const d = formatDungeonSuffix(canonical.slice("Item_Dungeon_SmallKey_".length));
    return count > 1 ? `${count}x Small Key (${d})` : `Small Key (${d})`;
  }
  if (canonical.startsWith("Item_BossKey_")) {
    return `Boss Key (${formatDungeonSuffix(canonical.slice("Item_BossKey_".length))})`;
  }
  if (canonical.startsWith("Item_Dungeon_BossKey_")) {
    return `Boss Key (${formatDungeonSuffix(canonical.slice("Item_Dungeon_BossKey_".length))})`;
  }
  if (canonical.startsWith("Item_Map_")) {
    return `Dungeon Map (${formatDungeonSuffix(canonical.slice("Item_Map_".length))})`;
  }
  if (canonical.startsWith("Item_Dungeon_Map_")) {
    return `Dungeon Map (${formatDungeonSuffix(canonical.slice("Item_Dungeon_Map_".length))})`;
  }
  if (canonical.startsWith("Item_Compass_")) {
    return `Compass (${formatDungeonSuffix(canonical.slice("Item_Compass_".length))})`;
  }
  if (canonical.startsWith("Item_Dungeon_Compass_")) {
    return `Compass (${formatDungeonSuffix(canonical.slice("Item_Dungeon_Compass_".length))})`;
  }

  if (seedLabel) {
    if (seedLabel.startsWith("Archipelago: ")) {
      return seedLabel.slice("Archipelago: ".length);
    }
    return seedLabel;
  }

  if (FORGING_PARTS[canonical]) {
    return FORGING_PARTS[canonical].label;
  }
  if (SOUL_LABELS[canonical]) {
    return SOUL_LABELS[canonical];
  }
  if (canonical.startsWith("Item_Soul_")) {
    const tail = canonical.slice("Item_Soul_".length).replace(/_/g, " ");
    return `Soul of ${tail}`;
  }
  if (canonical.startsWith("Item_AP_")) {
    return "Archipelago Item";
  }

  const aliased = BNTX_ALIASES[canonical];
  let baseLabel = POUCH_LABELS[canonical] ?? (aliased ? POUCH_LABELS[aliased] : undefined);
  if (!baseLabel && (canonical.startsWith("Item_Mask_") || canonical.startsWith("Shop_Mask_"))) {
    const suffix = canonical.replace(/^(Item_Mask_|Shop_Mask_)/, "");
    baseLabel = POUCH_LABELS[`Armor_Child_Mask_${suffix}`];
  }
  if (!baseLabel && (canonical.startsWith("Shop_Bottle_") || canonical.startsWith("Obj_Bottle_"))) {
    const suffix = canonical.replace(/^(Shop_Bottle_|Obj_Bottle_)/, "");
    baseLabel = POUCH_LABELS[`Item_Bottle_${suffix}`];
  }
  if (baseLabel) {
    return count > 1 ? `${count}x ${baseLabel}` : baseLabel;
  }

  const humanized = canonical
    .replace(/^(Item_|Obj_|Weapon_|Armor_Adult_|Armor_Child_|Armor_|TBox_|Shop_)/, "")
    .replace(/_/g, " ")
    .replace(/([a-z])([A-Z])/g, "$1 $2")
    .trim();
  const fallback = humanized || canonical;
  return count > 1 ? `${count}x ${fallback}` : fallback;
}

export function resolveCanonicalDedupKey(canonical: string): string {
  if (canonical.startsWith("Item_Trap_")) {
    return canonical;
  }
  if (canonical.startsWith("Item_Map_")) {
    return `Item_Dungeon_Map_${normalizeDungeonKey(canonical.slice("Item_Map_".length))}`;
  }
  if (canonical.startsWith("Item_Dungeon_Map_")) {
    return `Item_Dungeon_Map_${normalizeDungeonKey(canonical.slice("Item_Dungeon_Map_".length))}`;
  }
  if (canonical.startsWith("Item_Compass_")) {
    return `Item_Dungeon_Compass_${normalizeDungeonKey(canonical.slice("Item_Compass_".length))}`;
  }
  if (canonical.startsWith("Item_Dungeon_Compass_")) {
    return `Item_Dungeon_Compass_${normalizeDungeonKey(canonical.slice("Item_Dungeon_Compass_".length))}`;
  }
  if (canonical.startsWith("Item_BossKey_")) {
    return `Item_Dungeon_BossKey_${normalizeDungeonKey(canonical.slice("Item_BossKey_".length))}`;
  }
  if (canonical.startsWith("Item_Dungeon_BossKey_")) {
    return `Item_Dungeon_BossKey_${normalizeDungeonKey(canonical.slice("Item_Dungeon_BossKey_".length))}`;
  }
  if (canonical.startsWith("Item_KeyRing_")) {
    return `Item_Dungeon_SmallKey_${normalizeDungeonKey(canonical.slice("Item_KeyRing_".length))}`;
  }
  if (canonical.startsWith("Item_SmallKey_")) {
    return `Item_Dungeon_SmallKey_${normalizeDungeonKey(canonical.slice("Item_SmallKey_".length))}`;
  }
  if (canonical.startsWith("Item_Dungeon_SmallKey_")) {
    return `Item_Dungeon_SmallKey_${normalizeDungeonKey(canonical.slice("Item_Dungeon_SmallKey_".length))}`;
  }
  return BNTX_ALIASES[canonical] ?? canonical;
}

export function isUniqueBooleanDungeonDedupKey(dedupKey: string): boolean {
  return (
    dedupKey.startsWith("Item_Dungeon_Map_") ||
    dedupKey.startsWith("Item_Dungeon_Compass_") ||
    dedupKey.startsWith("Item_Dungeon_BossKey_")
  );
}
