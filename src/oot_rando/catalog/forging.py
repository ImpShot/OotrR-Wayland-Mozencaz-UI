"""Multi-piece smithy forging catalog: recipes, components, costs, and tier hierarchy.

Pure-Python Layer 0 catalog (also vendored into the Archipelago ``.apworld``).
All ``Item_Part_*`` actor names satisfy ``len(actor) <= 25`` and ``[A-Za-z0-9_]+``.

Every crafted gear item, spell, scale, and bag/quiver tier takes 3 ingredients,
while the Fairy Bow has 4 total versions: Base Bow (3 parts) plus 3 single-Gemstone
elemental socket upgrades (Fire, Ice, Light) that socket into the Bow to unlock and
grant the corresponding Elemental Arrows.
"""
from dataclasses import dataclass

from oot_rando.catalog.tokens import PROGRESSIVE

MAX_ACTOR_NAME = 25
COST_TIERS = ('low', 'normal', 'high')
SMITHIES = ('medigoron', 'biggoron')
CATEGORY_OPTIONS = (
    'forging_bag_upgrades',
    'forging_scales',
    'forging_core_items',
    'forging_fairy_spells',
    'forging_elemental_arrows',
)

PROGRESSIVE_TIERS = {family: tuple(tiers) for family, tiers in PROGRESSIVE.items()}

BOW_SOCKET_RECIPE_IDS = frozenset(('fire_arrows', 'ice_arrows', 'light_arrows'))


@dataclass(frozen=True)
class ForgingComponent:
    name: str
    actor: str
    recipe_id: str
    crafted_item: str
    smithy: str


@dataclass(frozen=True)
class ForgingRecipe:
    id: str
    category: str
    label: str
    ap_item: str
    output_actor: str
    tier: int
    smithy: str
    prereq: tuple[str, int] | None
    prereq_actor: str | None
    cost_low: int
    cost_normal: int
    cost_high: int
    parts: tuple[ForgingComponent, ...]
    additive: bool = False

    @property
    def components(self) -> tuple[str, ...]:
        return tuple(part.name for part in self.parts)

    @property
    def component_actors(self) -> tuple[str, ...]:
        return tuple(part.actor for part in self.parts)

    @property
    def costs(self) -> dict[str, int]:
        return {'low': self.cost_low, 'normal': self.cost_normal, 'high': self.cost_high}

    @property
    def higher_actors(self) -> tuple[str, ...]:
        return higher_tier_actors(self)

    @property
    def same_or_higher_actors(self) -> tuple[str, ...]:
        return blocked_if_held_actors(self)


def _recipe(
    recipe_id: str,
    category: str,
    label: str,
    ap_item: str,
    output_actor: str,
    tier: int,
    smithy: str,
    prereq: tuple[str, int] | None,
    prereq_actor: str | None,
    costs: tuple[int, int, int],
    part_specs: tuple[tuple[str, str], ...],
    additive: bool = False,
) -> ForgingRecipe:
    parts = tuple(
        ForgingComponent(
            name=name,
            actor=actor,
            recipe_id=recipe_id,
            crafted_item=label,
            smithy=smithy,
        )
        for name, actor in part_specs
    )
    return ForgingRecipe(
        id=recipe_id,
        category=category,
        label=label,
        ap_item=ap_item,
        output_actor=output_actor,
        tier=tier,
        smithy=smithy,
        prereq=prereq,
        prereq_actor=prereq_actor,
        cost_low=costs[0],
        cost_normal=costs[1],
        cost_high=costs[2],
        parts=parts,
        additive=additive,
    )


RECIPES: tuple[ForgingRecipe, ...] = (
    # --- A. Progressive Bag & Quiver Capacity Upgrades (forging_bag_upgrades) ---
    _recipe(
        'bomb_bag_2', 'forging_bag_upgrades', 'Bomb Bag (Tier 2)',
        'Bomb Bag', 'Item_BombBag_Medium', 2, 'medigoron',
        ('Bomb Bag', 1), 'Item_BombBag_Small', (50, 100, 150),
        (
            ('Reinforced Bomb Lining', 'Item_Part_BombBag2A'),
            ('Goron Blast Powder', 'Item_Part_BombBag2B'),
            ('Brass Cinch Buckle', 'Item_Part_BombBag2C'),
        ),
    ),
    _recipe(
        'bomb_bag_3', 'forging_bag_upgrades', 'Bomb Bag (Tier 3)',
        'Bomb Bag', 'Item_BombBag_Large', 3, 'biggoron',
        ('Bomb Bag', 2), 'Item_BombBag_Medium', (250, 400, 600),
        (
            ('Blast-Proof Hide', 'Item_Part_BombBag3A'),
            ('Volcanic Ash Pouch', 'Item_Part_BombBag3B'),
            ('Ruby Spark Clasp', 'Item_Part_BombBag3C'),
        ),
    ),
    _recipe(
        'bow_2', 'forging_bag_upgrades', 'Quiver (Tier 2)',
        'Bow', 'Item_Quiver_Medium', 2, 'medigoron',
        ('Bow', 1), 'Weapon_Range_Bow', (50, 100, 150),
        (
            ('Stitched Quiver Tube', 'Item_Part_Quiver2A'),
            ('Tanned Bow Strap', 'Item_Part_Quiver2B'),
            ('Brass Rim Collar', 'Item_Part_Quiver2C'),
        ),
    ),
    _recipe(
        'bow_3', 'forging_bag_upgrades', 'Quiver (Tier 3)',
        'Bow', 'Item_Quiver_Large', 3, 'biggoron',
        ('Bow', 2), 'Item_Quiver_Medium', (250, 400, 600),
        (
            ('Deep-Forest Leather', 'Item_Part_Quiver3A'),
            ('Hardened Quiver Rim', 'Item_Part_Quiver3B'),
            ('Master Fletching Kit', 'Item_Part_Quiver3C'),
        ),
    ),
    _recipe(
        'slingshot_2', 'forging_bag_upgrades', 'Slingshot (Tier 2)',
        'Slingshot', 'Item_BulletBag_Medium', 2, 'medigoron',
        ('Slingshot', 1), 'Weapon_Range_SlingShot', (40, 80, 120),
        (
            ('Woven Seed Sack', 'Item_Part_Bullet2A'),
            ('Bronze Drawstring', 'Item_Part_Bullet2B'),
            ('Tanned Belt Loop', 'Item_Part_Bullet2C'),
        ),
    ),
    _recipe(
        'slingshot_3', 'forging_bag_upgrades', 'Slingshot (Tier 3)',
        'Slingshot', 'Item_BulletBag_Large', 3, 'biggoron',
        ('Slingshot', 2), 'Item_BulletBag_Medium', (200, 300, 500),
        (
            ('Gilded Seed Case', 'Item_Part_Bullet3A'),
            ('Elven Silk Lining', 'Item_Part_Bullet3B'),
            ('Emerald Clasp Pin', 'Item_Part_Bullet3C'),
        ),
    ),
    _recipe(
        'stick_2', 'forging_bag_upgrades', 'Deku Stick Capacity (Tier 2)',
        'Deku Stick Capacity', 'Item_StickBag_Medium', 1, 'medigoron',
        None, None, (30, 60, 100),
        (
            ('Oak Stick Harness', 'Item_Part_Stick2A'),
            ('Twin-Loop Strap', 'Item_Part_Stick2B'),
            ('Brass Harness Buckle', 'Item_Part_Stick2C'),
        ),
    ),
    _recipe(
        'stick_3', 'forging_bag_upgrades', 'Deku Stick Capacity (Tier 3)',
        'Deku Stick Capacity', 'Item_StickBag_Large', 2, 'biggoron',
        ('Deku Stick Capacity', 1), 'Item_StickBag_Medium', (150, 250, 400),
        (
            ('Ironwood Quiver Frame', 'Item_Part_Stick3A'),
            ('Goron Waxed Cord', 'Item_Part_Stick3B'),
            ('Hide Binding Wrap', 'Item_Part_Stick3C'),
        ),
    ),
    _recipe(
        'nut_2', 'forging_bag_upgrades', 'Deku Nut Capacity (Tier 2)',
        'Deku Nut Capacity', 'Item_NutBag_Medium', 1, 'medigoron',
        None, None, (30, 60, 100),
        (
            ('Felt Nut Satchel', 'Item_Part_Nut2A'),
            ('Brass Belt Buckle', 'Item_Part_Nut2B'),
            ('Waxed Drawstring', 'Item_Part_Nut2C'),
        ),
    ),
    _recipe(
        'nut_3', 'forging_bag_upgrades', 'Deku Nut Capacity (Tier 3)',
        'Deku Nut Capacity', 'Item_NutBag_Large', 2, 'biggoron',
        ('Deku Nut Capacity', 1), 'Item_NutBag_Medium', (150, 250, 400),
        (
            ('Padded Shell Case', 'Item_Part_Nut3A'),
            ('Obsidian Clasp', 'Item_Part_Nut3B'),
            ('Silk Cushion Lining', 'Item_Part_Nut3C'),
        ),
    ),
    # --- B. Zora Scales (forging_scales — 2 versions, 3 parts each) ---
    _recipe(
        'silver_scale', 'forging_scales', 'Silver Scale',
        'Progressive Scale', 'Item_Scale_Silver', 1, 'medigoron',
        None, None, (60, 120, 180),
        (
            ('Tarnished Silver Scale', 'Item_Part_SilverScA'),
            ('Polished Fin Backing', 'Item_Part_SilverScB'),
            ('River Shell Core', 'Item_Part_SilverScC'),
        ),
    ),
    _recipe(
        'golden_scale', 'forging_scales', 'Golden Scale',
        'Progressive Scale', 'Item_Scale_Gold', 2, 'biggoron',
        ('Progressive Scale', 1), 'Item_Scale_Silver', (300, 500, 800),
        (
            ('Gilded Scale Plate', 'Item_Part_GoldScA'),
            ('Zora River Pearl', 'Item_Part_GoldScB'),
            ('Abyssal Buoyancy Core', 'Item_Part_GoldScC'),
        ),
    ),
    # --- C. Core Progression Items (forging_core_items — 3 parts each) ---
    _recipe(
        'slingshot_1', 'forging_core_items', 'Slingshot (Tier 1)',
        'Slingshot', 'Item_Range_SlingShot', 1, 'medigoron',
        None, None, (30, 50, 80),
        (
            ('Forked Deku Yoke', 'Item_Part_Sling1A'),
            ('Elastic Vine Band', 'Item_Part_Sling1B'),
            ('Leather Seed Pocket', 'Item_Part_Sling1C'),
        ),
    ),
    _recipe(
        'boomerang', 'forging_core_items', 'Boomerang',
        'Boomerang', 'Item_Boomerang', 1, 'medigoron',
        None, None, (40, 80, 120),
        (
            ('Carved Crescent Wing', 'Item_Part_BoomA'),
            ('Emerald Balance Gem', 'Item_Part_BoomB'),
            ('Wind-Spiral Grip', 'Item_Part_BoomC'),
        ),
    ),
    _recipe(
        'bomb_bag_1', 'forging_core_items', 'Bomb Bag (Tier 1)',
        'Bomb Bag', 'Item_BombBag_Small', 1, 'medigoron',
        None, None, (50, 100, 150),
        (
            ('Dodongo Hide Pouch', 'Item_Part_BombBag1A'),
            ('Sulfur Igniter', 'Item_Part_BombBag1B'),
            ('Braided Fuse Cord', 'Item_Part_BombBag1C'),
        ),
    ),
    _recipe(
        'bow_1', 'forging_core_items', 'Bow (Base)',
        'Bow', 'Item_Range_Bow', 1, 'medigoron',
        None, None, (80, 150, 200),
        (
            ('Heartwood Bow Stave', 'Item_Part_Bow1A'),
            ('Fairy Sinew String', 'Item_Part_Bow1B'),
            ('Silver Sight Rest', 'Item_Part_Bow1C'),
        ),
    ),
    _recipe(
        'hookshot_1', 'forging_core_items', 'Hookshot',
        'Progressive Hookshot', 'Item_Hookshot', 1, 'medigoron',
        None, None, (80, 150, 200),
        (
            ('Grappling Claw', 'Item_Part_Hook1A'),
            ('Tempered Chain Coil', 'Item_Part_Hook1B'),
            ('Spring-Loaded Barrel', 'Item_Part_Hook1C'),
        ),
    ),
    _recipe(
        'lens', 'forging_core_items', 'Lens of Truth',
        'Lens of Truth', 'Item_GlassTruth', 1, 'medigoron',
        None, None, (50, 100, 150),
        (
            ('Moonlit Crystal Lens', 'Item_Part_LensA'),
            ('Sheikah Bronze Rim', 'Item_Part_LensB'),
            ('Turned Viewing Handle', 'Item_Part_LensC'),
        ),
    ),
    _recipe(
        'longshot', 'forging_core_items', 'Longshot',
        'Progressive Hookshot', 'Item_Longshot', 2, 'biggoron',
        ('Progressive Hookshot', 1), 'Item_Hookshot', (300, 450, 700),
        (
            ('Barbed Titanium Hook', 'Item_Part_Hook2A'),
            ('Extended Link Chain', 'Item_Part_Hook2B'),
            ('Hydraulic Recoil Spring', 'Item_Part_Hook2C'),
        ),
    ),
    _recipe(
        'hammer', 'forging_core_items', 'Megaton Hammer',
        'Megaton Hammer', 'Item_Hammer', 1, 'biggoron',
        None, None, (250, 400, 650),
        (
            ('Goron Meteorite Head', 'Item_Part_HammerA'),
            ('Ironwood Haft', 'Item_Part_HammerB'),
            ('Volcanic Forge Wedge', 'Item_Part_HammerC'),
        ),
    ),
    _recipe(
        'mirror_shield', 'forging_core_items', 'Mirror Shield',
        'Mirror Shield', 'Item_Shield_Mirror', 1, 'biggoron',
        None, None, (250, 400, 650),
        (
            ('Silvered Desert Glass', 'Item_Part_MirrorA'),
            ('Gerudo Sun Frame', 'Item_Part_MirrorB'),
            ('Riveted Grip Strap', 'Item_Part_MirrorC'),
        ),
    ),
    _recipe(
        'iron_boots', 'forging_core_items', 'Iron Boots',
        'Iron Boots', 'Item_HeavyBoot', 1, 'biggoron',
        None, None, (200, 350, 500),
        (
            ('Cast-Iron Boot Shells', 'Item_Part_IronBtA'),
            ('Lead Ballast Soles', 'Item_Part_IronBtB'),
            ('Ankle Lock Clasps', 'Item_Part_IronBtC'),
        ),
    ),
    _recipe(
        'hover_boots', 'forging_core_items', 'Hover Boots',
        'Hover Boots', 'Item_HoverBoot', 1, 'biggoron',
        None, None, (200, 350, 500),
        (
            ('Shadowfeather Insoles', 'Item_Part_HoverBtA'),
            ('Winged Anklet Trim', 'Item_Part_HoverBtB'),
            ('Levitation Heel Plates', 'Item_Part_HoverBtC'),
        ),
    ),
    _recipe(
        'adult_bunny_hood', 'forging_core_items', 'Bunny Hood (Adult Upgrade)',
        'Bunny Hood', 'Item_Mask_Bunny', 1, 'biggoron',
        None, None, (200, 350, 500),
        (
            ('Silky Bunny Ears', 'Item_Part_BunnyA'),
            ('Swift Wind Buckle', 'Item_Part_BunnyB'),
            ('Elven Silk Band', 'Item_Part_BunnyC'),
        ),
        additive=True,
    ),
    # --- D. Fairy Spells (forging_fairy_spells — 3 parts each) ---
    _recipe(
        'dins_fire', 'forging_fairy_spells', "Din's Fire",
        'Dins Fire', 'Item_DinFire', 1, 'medigoron',
        None, None, (60, 120, 180),
        (
            ('Ember Fairy Core', 'Item_Part_DinFireA'),
            ('Ruby Spell Seal', 'Item_Part_DinFireB'),
            ('Blaze Essence Vial', 'Item_Part_DinFireC'),
        ),
    ),
    _recipe(
        'farores_wind', 'forging_fairy_spells', "Farore's Wind",
        'Farores Wind', 'Item_FaroreWind', 1, 'medigoron',
        None, None, (60, 120, 180),
        (
            ('Gale Fairy Core', 'Item_Part_FaroreA'),
            ('Emerald Wind Sigil', 'Item_Part_FaroreB'),
            ('Zephyr Sage Plume', 'Item_Part_FaroreC'),
        ),
    ),
    _recipe(
        'nayrus_love', 'forging_fairy_spells', "Nayru's Love",
        'Nayrus Love', 'Item_NayruLove', 1, 'biggoron',
        None, None, (250, 400, 600),
        (
            ('Aegis Fairy Core', 'Item_Part_NayruA'),
            ('Sapphire Ward Sigil', 'Item_Part_NayruB'),
            ('Crystal Prism Halo', 'Item_Part_NayruC'),
        ),
    ),
    # --- E. Bow Elemental Gemstone Sockets (forging_elemental_arrows — Bow Versions 2..4, 1 Gemstone each) ---
    _recipe(
        'fire_arrows', 'forging_elemental_arrows', 'Bow (Fire Gem Socket)',
        'Fire Arrows', 'Item_Arrow_Fire', 1, 'medigoron',
        ('Bow', 1), 'Weapon_Range_Bow', (100, 180, 250),
        (('Solar Ruby Bow Gem', 'Item_Part_BowGemF'),),
    ),
    _recipe(
        'ice_arrows', 'forging_elemental_arrows', 'Bow (Ice Gem Socket)',
        'Ice Arrows', 'Item_Arrow_Ice', 1, 'biggoron',
        ('Bow', 1), 'Weapon_Range_Bow', (250, 350, 550),
        (('Glacial Sapphire Bow Gem', 'Item_Part_BowGemI'),),
    ),
    _recipe(
        'light_arrows', 'forging_elemental_arrows', 'Bow (Light Gem Socket)',
        'Light Arrows', 'Item_Arrow_Light', 1, 'biggoron',
        ('Bow', 1), 'Weapon_Range_Bow', (350, 500, 800),
        (('Radiant Sunstone Bow Gem', 'Item_Part_BowGemL'),),
    ),
)

COMPONENTS: tuple[ForgingComponent, ...] = tuple(part for r in RECIPES for part in r.parts)
RECIPES_BY_ID: dict[str, ForgingRecipe] = {r.id: r for r in RECIPES}
COMPONENTS_BY_NAME: dict[str, ForgingComponent] = {c.name: c for c in COMPONENTS}
COMPONENTS_BY_ACTOR: dict[str, ForgingComponent] = {c.actor: c for c in COMPONENTS}


def recipe_by_id(recipe_id: str) -> ForgingRecipe | None:
    return RECIPES_BY_ID.get(recipe_id)


def component_by_name(name: str) -> ForgingComponent | None:
    return COMPONENTS_BY_NAME.get(name)


def component_by_actor(actor: str) -> ForgingComponent | None:
    return COMPONENTS_BY_ACTOR.get(actor)


def is_forging_component(name: str) -> bool:
    return name in COMPONENTS_BY_NAME


def is_forging_actor(actor: str) -> bool:
    return actor in COMPONENTS_BY_ACTOR


def active_recipes(options) -> tuple[ForgingRecipe, ...]:
    """Recipes active for the given randomizer options dict."""
    if not options or not options.get('multi_piece_forging'):
        return ()
    return tuple(r for r in RECIPES if options.get(r.category, True))


def active_components(options) -> tuple[ForgingComponent, ...]:
    """Components belonging to all currently active recipes."""
    return tuple(part for r in active_recipes(options) for part in r.parts)


def recipe_cost(recipe: ForgingRecipe, tier: str = 'normal') -> int:
    """Rupee cost of ``recipe`` at ``tier`` (``'low'``, ``'normal'``, ``'high'``)."""
    if tier == 'low':
        return recipe.cost_low
    if tier == 'normal':
        return recipe.cost_normal
    if tier == 'high':
        return recipe.cost_high
    raise ValueError(f'Unknown forging cost tier: {tier!r}')


def wallet_tier(cost: int) -> int:
    """Progressive Wallet count needed to carry ``cost`` Rupees (0, 1, or 2)."""
    if cost <= 200:
        return 0
    if cost <= 500:
        return 1
    return 2


def higher_tier_actors(recipe: ForgingRecipe) -> tuple[str, ...]:
    """Output actors strictly above ``recipe.output_actor`` in its progressive family."""
    tiers = PROGRESSIVE_TIERS.get(recipe.ap_item)
    if not tiers or recipe.output_actor not in tiers:
        return ()
    idx = tiers.index(recipe.output_actor)
    return tiers[idx + 1:]


def blocked_if_held_actors(recipe: ForgingRecipe) -> tuple[str, ...]:
    """Output actors (same or higher tier) whose possession must block ``recipe``."""
    tiers = PROGRESSIVE_TIERS.get(recipe.ap_item)
    if not tiers or recipe.output_actor not in tiers:
        return ()
    idx = tiers.index(recipe.output_actor)
    return tiers[idx:]
