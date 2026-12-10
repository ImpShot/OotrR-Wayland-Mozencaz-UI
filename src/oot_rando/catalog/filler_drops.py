"""Deterministic 6-step synthetic filler drop logic for hardcoded extra 1r/5r Rupees.

Replaces synthetic extra Green (``Rupee (1)``) and Blue (``Rupees (5)``) Rupee
placeholders (empty world props, non-reset ``Drop__DropTable`` props without an
explicit drop, shuffled cows, shop filler, removed dungeon items, compressed
Small Key Ring slots, and pool deficit padding) while leaving genuine vanilla
Green/Blue Rupee placements untouched.

Decision chain per synthetic filler slot:
1. If ``fake_item_traps != 'none'``: ``1/20`` (``5%``) chance to roll an extra
   Ice Trap. Short-circuits immediately if rolled (never overridden by Step 6).
2. Else ``25%`` (``1/4``) chance to roll a non-Green Rupee:
   - ``0.5%`` Gold Rupee (``Rupees (200)``),
   - ``5.0%`` Purple Rupee (``Rupees (50)``),
   - ``10.0%`` Red Rupee (``Rupees (20)``),
   - ``84.5%`` Blue Rupee (``Rupees (5)``).
3. Else ``32%`` (``8/25``) conditional chance (``24.0%`` net) to roll
   ``Recovery Heart``.
4. Else ``40%`` (``2/5``) conditional chance (``20.4%`` net) to roll a Magic Jar,
   with ``50/50`` chance of Small Magic Jar (``Remake: Small Magic Jar``) vs
   Large Magic Jar (``Remake: Magic Jar``).
5. Else (``30.6%`` net) equal chance across age-appropriate non-progression ammo
   replenishment items for the check's collection age (Child: Bombs, Deku Nuts,
   Deku Seeds, Deku Stick; Adult: Arrows, Bombs, Deku Nuts; Shared: Bombs,
   Deku Nuts; shop shelves draw from shop-buyable ammo for that age).
6. Final roll on non-trap outcomes: ``0.5%`` (``1/200``) chance that the final
   reward becomes ``Remake: Nothing``.
"""
from __future__ import annotations

SYNTHETIC_FILLER = '__synthetic_filler__'

SMALL_MAGIC_JAR = 'Remake: Small Magic Jar'
LARGE_MAGIC_JAR = 'Remake: Magic Jar'
NOTHING_ITEM = 'Remake: Nothing'
NOTHING_ACTOR = 'Item_Rando_Nothing'

CHILD_AMMO = ('Bombs (5)', 'Deku Nuts (5)', 'Deku Seeds (30)', 'Deku Stick (1)')
ADULT_AMMO_TYPES = ('Arrows', 'Bombs (5)', 'Deku Nuts (5)')
ARROW_BUNDLES = ('Arrows (5)', 'Arrows (10)', 'Arrows (30)')
SHARED_AMMO = ('Bombs (5)', 'Deku Nuts (5)')

CHILD_SHOP_AMMO = ('Deku Nuts (5)', 'Deku Stick (1)')
SHARED_SHOP_AMMO = ('Deku Nuts (5)',)

SYNTHETIC_CATALOG_ITEMS = (
    'Rupees (5)',
    'Rupees (20)',
    'Rupees (50)',
    'Rupees (200)',
    'Recovery Heart',
    SMALL_MAGIC_JAR,
    LARGE_MAGIC_JAR,
    NOTHING_ITEM,
    *CHILD_AMMO,
    *ARROW_BUNDLES,
)

CHILD_ONLY_FOLDERS = frozenset((
    'InsideTheDekuTree',
    'InsideJabuJabuBelly',
    'BottomOfTheWell',
    'HyruleCastle',
))

ADULT_ONLY_FOLDERS = frozenset((
    'ForestTemple',
    'FireTemple',
    'WaterTemple',
    'ShadowTemple',
    'IceCavern',
    'GerudoTrainingGround',
    'InsideGanonCastle',
    'GanonCastle',
))


def is_synthetic_source_entry(entry: dict) -> bool:
    """True when ``entry``'s vanilla item is a hardcoded synthetic placeholder rather than a real vanilla Rupee."""
    if entry.get('before') is None and entry.get('vanilla') == 'Rupee (1)':
        return True
    if entry.get('source') == 'cow' and entry.get('vanilla') == 'Rupees (5)':
        return True
    return False


def _variant_source_age(variants) -> str | None:
    ages = {
        ('child' if '_Child_' in v['resource'] else 'adult' if '_Adult_' in v['resource'] else None)
        if v.get('resource', '').startswith('Banc/') else None
        for v in variants
    }
    return ages.pop() if len(ages) == 1 else None


def check_collection_age(entry: dict, logic=None, everything_state=None, vname_str: str | None = None) -> str | None:
    """Return ``'child'``, ``'adult'``, or ``None`` (reachable by both ages)."""
    age = _variant_source_age(entry.get('variants', ()))
    if age in ('child', 'adult'):
        return age
    folder = entry.get('folder', '')
    if folder in CHILD_ONLY_FOLDERS:
        return 'child'
    if folder in ADULT_ONLY_FOLDERS:
        return 'adult'
    if logic is not None and everything_state is not None and vname_str and vname_str in logic.virtual:
        members = [m for m in logic.virtual[vname_str] if not m.startswith('Souls|')]
        if members:
            if any(m.startswith('Child|') for m in members) and not any(m.startswith('Adult|') for m in members):
                return 'child'
            if any(m.startswith('Adult|') for m in members) and not any(m.startswith('Child|') for m in members):
                return 'adult'
            c_ok = all(logic.accessible(everything_state, 'Child|' + m) for m in members)
            a_ok = all(logic.accessible(everything_state, 'Adult|' + m) for m in members)
            if c_ok and not a_ok:
                return 'child'
            if a_ok and not c_ok:
                return 'adult'
    return None


# Optional thread/process-local override hook used ONLY by Chaos Seed Studio's
# 6-Step Drop Lab when testing experimental drop distributions (None in normal gameplay!).
_ACTIVE_DROP_TUNING = None


def set_active_drop_tuning(tuning) -> None:
    """Set or clear (``None``) an experimental ``DropTuningConfig`` for Chaos Studio runs."""
    global _ACTIVE_DROP_TUNING  # noqa: PLW0603
    _ACTIVE_DROP_TUNING = tuning


def roll_synthetic_filler_item(
    rng,
    *,
    ice_traps_enabled: bool = False,
    age: str | None = None,
    form: str = 'world',
    next_trap_fn=None,
) -> str:
    """Roll one synthetic filler reward using the 6-step probability chain."""
    if _ACTIVE_DROP_TUNING is not None and getattr(_ACTIVE_DROP_TUNING, 'enabled', False):
        cfg = _ACTIVE_DROP_TUNING
        t_ppm = int(round(cfg.step1_trap_pct * 100))
        if ice_traps_enabled and t_ppm > 0 and rng.below(10000) < t_ppm:
            if next_trap_fn is None:
                raise ValueError('next_trap_fn is required when ice_traps_enabled is True.')
            return next_trap_fn(rng)
        r_ppm = int(round(cfg.step2_rupee_pct * 100))
        h_ppm = int(round(cfg.step3_heart_cond_pct * 100))
        m_ppm = int(round(cfg.step4_magic_cond_pct * 100))
        ml_ppm = int(round(cfg.magic_large_share_pct * 100))
        n_ppm = int(round(cfg.step6_nothing_pct * 100))
        if r_ppm > 0 and rng.below(10000) < r_ppm:
            u = rng.below(1000)
            g_cut = int(round(cfg.rupee_gold_200_pct * 10))
            p_cut = g_cut + int(round(cfg.rupee_purple_50_pct * 10))
            red_cut = p_cut + int(round(cfg.rupee_red_20_pct * 10))
            if u < g_cut:
                item = 'Rupees (200)' if age == 'adult' else 'Rupees (50)'
            elif u < p_cut:
                item = 'Rupees (50)'
            elif u < red_cut:
                item = 'Rupees (20)'
            else:
                item = 'Rupees (5)'
        elif rng.below(10000) < h_ppm:
            item = 'Recovery Heart'
        elif rng.below(10000) < m_ppm:
            item = LARGE_MAGIC_JAR if rng.below(10000) < ml_ppm else SMALL_MAGIC_JAR
        else:
            if form == 'shop':
                choices = CHILD_SHOP_AMMO if age == 'child' else SHARED_SHOP_AMMO
                item = rng.choice(choices)
            elif age == 'child':
                item = rng.choice(CHILD_AMMO)
            elif age == 'adult':
                ammo = rng.choice(ADULT_AMMO_TYPES)
                item = rng.choice(ARROW_BUNDLES) if ammo == 'Arrows' else ammo
            else:
                item = rng.choice(SHARED_AMMO)
        if n_ppm > 0 and rng.below(10000) < n_ppm:
            return NOTHING_ITEM
        return item

    # Step 1: 1 in 20 (5%) chance of Ice Trap if ice traps are enabled; proceed only if not ice trap.
    if ice_traps_enabled and rng.below(20) == 0:
        if next_trap_fn is None:
            raise ValueError('next_trap_fn is required when ice_traps_enabled is True.')
        return next_trap_fn(rng)

    # Step 2: 25% chance of non-Green Rupee (0.5% Gold, 5% Purple, 10% Red, 84.5% Blue).
    if rng.below(4) == 0:
        u = rng.below(1000)
        if u < 5:
            item = 'Rupees (200)' if age == 'adult' else 'Rupees (50)'
        elif u < 55:
            item = 'Rupees (50)'
        elif u < 155:
            item = 'Rupees (20)'
        else:
            item = 'Rupees (5)'
    # Step 3: 32% (8/25) conditional chance of Recovery Heart (24.0% net).
    elif rng.below(25) < 8:
        item = 'Recovery Heart'
    # Step 4: 40% (2/5) conditional chance of Magic Jar (20.4% net) -> 50/50 Small vs Large.
    elif rng.below(5) < 2:
        item = SMALL_MAGIC_JAR if rng.below(2) == 0 else LARGE_MAGIC_JAR
    # Step 5: Remainder (30.6% net) -> equal chance across age-appropriate ammo replenishment items.
    else:
        if form == 'shop':
            choices = CHILD_SHOP_AMMO if age == 'child' else SHARED_SHOP_AMMO
            item = rng.choice(choices)
        elif age == 'child':
            item = rng.choice(CHILD_AMMO)
        elif age == 'adult':
            ammo = rng.choice(ADULT_AMMO_TYPES)
            item = rng.choice(ARROW_BUNDLES) if ammo == 'Arrows' else ammo
        else:
            item = rng.choice(SHARED_AMMO)

    # Step 6: Final 0.5% (1 in 200) roll that the reward is Nothing.
    if rng.below(200) == 0:
        return NOTHING_ITEM
    return item
