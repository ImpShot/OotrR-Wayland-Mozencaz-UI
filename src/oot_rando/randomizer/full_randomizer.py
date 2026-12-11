"""Complete glitchless randomizer: pool, assumed fill, verification, progressive tokens.

Placement only; writing game files is done by :func:`build` callers. The RNG is
SHA-256 counter based (rejection sampling), independent of Python's ``random``.
"""
from collections import Counter, defaultdict, deque
import hashlib
from dataclasses import dataclass
from typing import Callable

from oot_rando.logic.rules import TRIALS, Logic, age_member, shop_needs_wallet, shop_rule, vanilla_placements
from oot_rando.logic import rando_options
from oot_rando.logic.rando_options import ap_settings  # noqa: F401  (moved to logic, re-exported)
from oot_rando.game.remake_world import (PROGRESSIVE, BASE_REQUIRED, STATIC_TIER_SOURCES, static_tier_gid, item_actor,
                          match_locations, coverage_summary, FOLDER_DUNGEON, CHEST_RULE_EVENTS,
                          ZONE_LABELS, TRACKED_TYPES, location_zone, source_age, zone_label,
                          TREASURE_GAME_REWARD)
from oot_rando.game.item_forms import can_take, form_actor, underwater_actor
from oot_rando.game.extra_sources import match_sources, area_locations
from oot_rando.patching.soul_adapter import plan_souls, chest_requirements, soul_label
from oot_rando.patching.song_adapter import POSE_AFTER_CUTSCENE, is_song_actor, song_allowed
from oot_rando.game.extra_sources import BOSS_HEARTS
from oot_rando.game.extra_sources import CHILD_WALLET
from oot_rando.game.extra_sources import scrub_price
from oot_rando.game.remake_world import FOLDER_AP_DUNGEON as _AP_DUNGEON
from oot_rando.game.remake_world import rule_members
from oot_rando.patching.key_adapter import BOSS_KEY_DUNGEONS
from oot_rando.patching.key_adapter import RING_DUNGEONS
from oot_rando.patching.key_adapter import ring_item
from oot_rando.patching.key_adapter import small_key_item
from oot_rando.patching.key_adapter import small_key_item as _small_key
from oot_rando.patching.key_adapter import start_logic_items
from oot_rando.catalog import filler_drops as _filler_drops
from oot_rando.catalog.filler_drops import (
    LARGE_MAGIC_JAR,
    NOTHING_ITEM,
    SMALL_MAGIC_JAR,
    SYNTHETIC_FILLER,
    check_collection_age,
    is_synthetic_source_entry,
    roll_synthetic_filler_item,
)
from oot_rando.catalog.traps import is_trap_item, next_extra_trap, planned_traps

FILLER_PRIORITY = ('Rupee (1)', 'Rupees (5)', NOTHING_ITEM, 'Deku Nuts (5)', 'Deku Stick (1)',
                   'Arrows (5)', 'Bombs (5)', SMALL_MAGIC_JAR, 'Rupees (20)', 'Arrows (10)',
                   'Deku Seeds (30)', 'Bombchus (5)', 'Arrows (30)', 'Remake: Scrub Seed',
                   'Rupees (50)', LARGE_MAGIC_JAR, 'Rupees (200)')
MAX_ATTEMPTS = int(__import__("os").environ.get("OOT_MAX_ATTEMPTS", "25"))
# A crate deep under water (``underwater.mark_deep``): adult Link walks to it with
# the Iron Boots and breaks it with the Hookshot (AP's "LH GS Lab Crate" rule).
DEEP_GUARD = 'Souls|Iron Boots|Progressive Hookshot'
# A region every Link of that age reaches once he exists: an age member for sources whose
# other members never name the age (only "Souls|" ones). Adult Link starts at the Temple of Time.
AGE_GATES = {'child': 'Region|Root', 'adult': 'Region|Temple of Time'}
SHOP_FILLER = 'Rupees (5)'
POOL_FILLER = 'Rupees (5)'
EMPTY_BOTTLES = ('Bottle', 'Bottle with Milk')
HEARTS = ('Heart Container', 'Piece of Heart')
# Never needed to finish the game: removed by the minimal item pool.
MINIMAL_REMOVED = HEARTS + ('Double Defense', 'Deku Nut Capacity', 'Deku Stick Capacity')


def apply_item_pool(pool, value, relevant, never_extra=(), never_remove=(), filler_replacement=POOL_FILLER):
    """OoTR-style item pool on the shuffled locations (their number never changes).

    * plentiful: one extra copy of each major non-progressive item, replacing filler;
    * scarce: at most 3 empty bottles, half the hearts;
    * minimal: one empty bottle, no hearts, no double defense or capacity upgrades.
    Removed copies become ``filler_replacement``.
    """
    pool = list(pool)
    if value == 'plentiful':
        def _filler_rank(item):
            return -1 if item == SYNTHETIC_FILLER else FILLER_PRIORITY.index(item)

        for item in sorted(set(i for i in pool if i in relevant and i not in PROGRESSIVE and i not in never_extra)):
            fillers = [i for i in pool if i == SYNTHETIC_FILLER or i in FILLER_PRIORITY]
            if not fillers:
                break
            pool.remove(min(fillers, key=_filler_rank))
            pool.append(item)
        return pool

    def keep_at_most(items, limit):
        held = 0
        for index, item in enumerate(pool):
            if item in items:
                held += 1
                if held > limit:
                    pool[index] = filler_replacement

    if value == 'scarce':
        keep_at_most(EMPTY_BOTTLES, 3)
        for heart in HEARTS:
            keep_at_most((heart,), pool.count(heart) // 2)
    elif value == 'minimal':
        keep_at_most(EMPTY_BOTTLES, 1)
        removed = tuple(item for item in MINIMAL_REMOVED if item not in never_remove)
        keep_at_most(removed, 0)
    return pool


def add_fake_traps(pool, spare, level='some'):
    """The traps of option value ``level`` (``catalog.traps.planned_traps``) in ``pool``.

    ``spare``: filler item -> copies that may be replaced. Each trap takes the place of
    one of them, lowest value first, so the number of items never changes; without
    filler left, the remaining traps are not added. Traps are not progression: the
    logic ignores them.
    """
    pool, spare = list(pool), Counter(spare)
    rank = {name: index for index, name in enumerate((SYNTHETIC_FILLER, GREEN_RUPEE) + FILLER_PRIORITY)}
    for trap in planned_traps(pool, level):   # most important first, when filler runs out
        fillers = sorted(+spare, key=lambda i: (rank.get(i, len(rank)), i))
        if not fillers:
            break
        cheapest = fillers[0]
        spare[cheapest] -= 1
        # The last copy goes: the pool order stays stable (as in balance_pool).
        pool[len(pool) - 1 - pool[::-1].index(cheapest)] = trap
    return pool


GREEN_RUPEE = 'Rupee (1)'


def balance_pool(pool, slots, removable, keep=None, fill=GREEN_RUPEE):
    """Make the pool exactly ``slots`` items long (one per shuffled check).

    Too many items: synthetic filler and green rupees leave the pool first, then
    the other filler (``removable(item)``), lowest value first (FILLER_PRIORITY).
    Too few: ``fill`` items pad the free checks. ``keep``: item → copies that must
    stay (the green rupees reserved for the skipped castle checks).
    """
    pool = list(pool)
    keep = Counter(keep or {})
    excess = len(pool) - slots
    if excess > 0:
        held = Counter(pool)

        def rank(item):
            if item == SYNTHETIC_FILLER:
                return -2
            if item == GREEN_RUPEE:
                return -1
            return FILLER_PRIORITY.index(item) if item in FILLER_PRIORITY else len(FILLER_PRIORITY)

        candidates = sorted({i for i in pool if removable(i)}, key=rank)
        drop = Counter()
        for item in candidates:
            take = min(excess, held[item] - keep[item])
            if take > 0:
                drop[item] = take
                excess -= take
            if not excess:
                break
        if excess:
            raise FillError(f'{len(pool)} items for {slots} checks and only {len(pool) - slots - excess} '
                            'filler items to remove: enable more checks or reduce the options.')
        kept = []
        for item in reversed(pool):   # the last copies go: the pool order stays stable
            if drop[item]:
                drop[item] -= 1
            else:
                kept.append(item)
        pool = kept[::-1]
    elif excess < 0:
        pool.extend([fill] * -excess)
    return pool


# Junk reasons that still allow a source to receive filler.
SAFE_JUNK = ('no_reliable_ap_match', 'remake_only_area')


def enabled_sources(options):
    """Non-chest source families enabled by the options → scope (all/dungeons/overworld)."""
    result = {}
    for source, option, off in (('skulltula', 'tokensanity', 'off'), ('freestanding', 'shuffle_freestanding_items', 'off'),
                                ('shop', 'shopsanity', 'off'), ('pots', 'shuffle_pots', 'off'),
                                ('crates', 'shuffle_crates', 'off'), ('beehives', 'shuffle_beehives', False),
                                ('bushes', 'shuffle_bushes', False), ('rocks', 'shuffle_rocks', False),
                                ('trees', 'shuffle_trees', False),
                                ('signs', 'shuffle_signs', False),
                                ('npc', 'shuffle_npc_gifts', False), ('boss', 'shuffle_boss_rewards', False),
                                ('bossheart', 'shuffle_boss_rewards', False), ('fairy', 'shuffle_great_fairies', False),
                                ('quest', 'shuffle_quest_rewards', False), ('scrub', 'shuffle_scrubs', 'off'),
                                ('cow', 'shuffle_cows', False),
                                ('master_sword', 'shuffle_master_sword', False),
                                ('gerudo_card', 'shuffle_gerudo_card', False),
                                ('song', 'shuffle_song_items', 'song')):
        value = options.get(option, off)
        if source == 'boss':
            # Stones and medallions: shuffled unless vanilla (where they go: reward_allowed).
            value = off if rando_options.boss_rewards_mode(options) == 'vanilla' else True
        elif source == 'bossheart':
            # Boss heart containers: their own option (before it, the reward switch).
            value = rando_options.boss_hearts_shuffled(options) or off
        if value != off:
            result[source] = value if value in ('dungeons', 'overworld') else 'all'
    # Freestanding pieces of heart: their own option (before it, the freestanding items).
    if rando_options.freestanding_hearts_shuffled(options):
        result[FREESTANDING_HEART] = 'all'
    # Trade quests: their own options, whatever the NPC gifts and quest rewards switches.
    if options.get('shuffle_child_trade', 'vanilla') == 'shuffle':
        result['child_trade'] = 'all'
    if options.get('shuffle_child_trade', 'vanilla') == 'shuffle' or options.get('shuffle_quest_rewards'):
        # With the quest rewards (as before), kept at Zelda while Child Trading is vanilla and the
        # gate closed (kept_for_child_trade); shuffled with Child Trading or an open gate.
        result['zelda_letter'] = 'all'
    if options.get('adult_trade', 'vanilla') in rando_options.ADULT_TRADE_SHUFFLED:
        result['adult_trade'] = 'all'
    if options.get('adult_trade', 'vanilla') == 'shuffle':
        result['adult_trades'] = 'all'     # every trader's hand-over (extra_sources.TRADE_EVENTS)
    if rando_options.biggoron_sword_shuffled(options):
        result['biggoron'] = 'all'
    return result


# Trade quest checks (by their AP location): the family deciding whether they are shuffled.
TRADE_FAMILIES = {'HC Malon Egg': 'child_trade', 'HC Zeldas Letter': 'zelda_letter',
                  'Kak Anju as Adult': 'adult_trade', 'DMT Biggoron': 'biggoron'}


# Source key of the freestanding pieces of heart in :func:`enabled_sources` (their entries keep
# the source 'freestanding'; :func:`source_family` tells them apart by their vanilla item).
FREESTANDING_HEART = 'freestanding_heart'


def source_family(entry):
    source = entry.get('source', 'chest')
    ap = list(entry.get('ap') or ())
    if source in ('npc', 'quest') and len(ap) == 1 and ap[0] in TRADE_FAMILIES:
        return TRADE_FAMILIES[ap[0]]
    guards = list(entry.get('guards') or ())
    if source == 'npc' and not ap and guards and guards[0].startswith('Souls|'):
        from oot_rando.game.extra_sources import TRADE_EVENTS
        if guards[0][len('Souls|'):] in TRADE_EVENTS:
            return 'adult_trades'
    if source == 'freestanding' and entry.get('vanilla') == 'Piece of Heart':
        return FREESTANDING_HEART
    return source


def source_in_scope(entry, sources):
    scope = sources.get(source_family(entry))
    if scope is None:
        return False
    if scope == 'dungeons':
        return entry['folder'] in FOLDER_DUNGEON
    if scope == 'overworld':
        return entry['folder'] not in FOLDER_DUNGEON
    return True


STANDALONE_JUNK_PREFIXES = ('Rupee', 'Rupees', 'Recovery Heart', 'Arrows', 'Bombs',
                            'Deku Nuts', 'Deku Seeds', 'Deku Stick')
STANDALONE_MID_DUNGEONS = frozenset(('BottomOfTheWell', 'ForestTemple', 'IceCavern'))
STANDALONE_LATE_DUNGEONS = frozenset((
    'FireTemple', 'WaterTemple', 'ShadowTemple', 'SpiritTemple',
    'GerudoTrainingGround', 'InsideGanonCastle',
))


def forging_in_scope(entry, options, active=None):
    """True when ``entry``'s vanilla reward is replaced by an active forging recipe."""
    if active is None:
        from oot_rando.catalog.forging import active_recipes
        active = active_recipes(options)
    if not active:
        return False
    item = entry.get('vanilla')
    recipes = [r for r in active if not r.additive and r.ap_item == item]
    if not recipes:
        return False
    if item in ('Bomb Bag', 'Bow', 'Slingshot'):
        is_chest = entry.get('source', 'chest') == 'chest'
        return any((r.tier == 1) == is_chest for r in recipes)
    return True


def _standalone_junk_chests(matches, shuffled, logic, base, options, seed_key, count, forced=None):
    """Deterministically pick ``count`` in-logic vanilla junk chests, early-reachable first."""
    candidates = [
        gid for gid, entry in sorted(matches.items())
        if gid not in shuffled
        and entry.get('source', 'chest') == 'chest'
        and entry.get('kind') != 'junk'
        and vname(gid) in logic.virtual
        and entry.get('id') != TREASURE_GAME_REWARD
        and not (options.get('skip_child_zelda') and skipped_castle_check(entry))
        and not adult_start_check(entry, options)
        and entry.get('vanilla') not in logic.referenced
        and entry.get('vanilla', '').startswith(STANDALONE_JUNK_PREFIXES)
    ]
    if forced is not None:
        return [gid for gid in candidates if gid in forced]
    if len(candidates) < count:
        raise FillError(
            f'Standalone forging needs {count} vanilla junk chests, only {len(candidates)} available.'
        )
    no_craft_base = {k: (None if k.startswith('Craft|') else v) for k, v in base.items()}
    start_counts = Counter(options.get('start_inventory_from_pool', {}))
    _, early_col, _ = logic.sweep(no_craft_base, logic.new_state(start_counts))
    tier0a, tier0b, tier1, tier2 = [], [], [], []
    for gid in candidates:
        folder = matches[gid]['folder']
        if folder in STANDALONE_LATE_DUNGEONS:
            tier2.append(gid)
        elif folder in STANDALONE_MID_DUNGEONS:
            tier1.append(gid)
        elif vname(gid) in early_col:
            tier0a.append(gid)
        else:
            tier0b.append(gid)
    rng = DetRandom(hashlib.sha256((seed_key + '\0standalone-forging-v1').encode('utf-8')).digest())

    def _rupee_priority(gids):
        low = [g for g in gids if matches[g].get('vanilla') in (GREEN_RUPEE, 'Rupees (5)')]
        mid = [g for g in gids if matches[g].get('vanilla') not in (GREEN_RUPEE, 'Rupees (5)', 'Rupees (50)', 'Rupees (200)')]
        high = [g for g in gids if matches[g].get('vanilla') in ('Rupees (50)', 'Rupees (200)')]
        return rng.shuffle(low) + rng.shuffle(mid) + rng.shuffle(high)

    ordered = _rupee_priority(tier0a) + _rupee_priority(tier0b) + _rupee_priority(tier1) + _rupee_priority(tier2)
    return ordered[:count]


_ACTIVE_SPHERE_TUNING = None


@dataclass(frozen=True)
class _PacingSteering:
    deep_bias_pct: int = 100
    routing_mode: int = 0
    witness_mode: int = 0
    sphere0_prog_cap: int = 0


def seed_pacing_wave_cap(pacing: str, prog_count: int, forging_on: bool = False) -> int | None:
    """Target ceiling on shuffled progression waves for ``seed_pacing`` (``None`` = uncapped)."""
    if pacing == 'deep' or prog_count <= 0:
        return None
    scale = min(8, max(0, (prog_count - 25) // 32))
    if pacing == 'breezy':
        return 11 + (scale * 5) // 8 + (3 if forging_on else 0)
    return 15 + scale + (5 if forging_on else 0)


def _resolve_pacing_steering(options, prog_count: int, valid_seen: int = 0):
    """Return ``(steering_or_None, max_shuffled_waves_or_None, max_valid_candidates, raw_target)``."""
    if _ACTIVE_SPHERE_TUNING is not None:
        bok = max(1, min(4, int(getattr(_ACTIVE_SPHERE_TUNING, 'best_of_k', 1))))
        tgt = max(0, int(getattr(_ACTIVE_SPHERE_TUNING, 'target_spheres', 0)))
        return _ACTIVE_SPHERE_TUNING, None, (bok if tgt > 0 else 1), (tgt if bok > 1 else 0)
    pacing = options.get('seed_pacing', 'balanced')
    if pacing == 'deep' or prog_count <= 0 or rando_options.is_standalone_forging(options):
        return None, None, 1, 0
    forging_on = bool(options.get('multi_piece_forging'))
    wave_cap = seed_pacing_wave_cap(pacing, prog_count, forging_on=forging_on)
    if pacing == 'breezy':
        return _PacingSteering(deep_bias_pct=85, routing_mode=1, witness_mode=2), wave_cap, 2, 0
    bias = max(20, 55 - 20 * valid_seen)
    wm = 3 if valid_seen >= 2 else 2
    return _PacingSteering(deep_bias_pct=bias, routing_mode=0, witness_mode=wm), wave_cap, 3, 0


def set_active_sphere_tuning(tuning) -> None:
    """Install or clear an optional SphereTuningConfig for Chaos Studio experiments."""
    global _ACTIVE_SPHERE_TUNING  # noqa: PLW0603
    _ACTIVE_SPHERE_TUNING = tuning if (tuning is not None and getattr(tuning, 'enabled', False)) else None


_RUPEE_VALUES = {
    'Rupee (1)': 1,
    'Rupees (5)': 5,
    'Rupees (20)': 20,
    'Rupees (50)': 50,
    'Rupees (200)': 200,
}


def _upgrade_forging_rupees(pool, options, seed_key, keep_green=0, slot_ages=None):
    """Upgrade low-value 1r/5r Rupee filler slots proportionally to the active forging cost tier.

    Instead of converting 100% of 1r/5r slots into Red/Purple/Gold rupees (which floods
    early 200r-wallet checks with wasted 50r/200r drops), compute the active forging recipe
    budget and upgrade only enough slots to comfortably fund it, keeping Blue (5r) and Red
    (20r) rupees plentiful while making Gold (200r) rare on low/normal tiers.
    When ``slot_ages`` is supplied (per-index ``'child'`` / ``'adult'`` / ``None``), Gold
    Rupees (200r) are only rolled on ``'adult'`` slots (capped to 50r elsewhere).
    """
    if not options.get('multi_piece_forging') or rando_options.is_standalone_forging(options):
        return pool
    rng = DetRandom(hashlib.sha256((seed_key + '\0forging-rupees-v2').encode('utf-8')).digest())
    dt = getattr(_filler_drops, '_ACTIVE_DROP_TUNING', None)
    tier = str(options.get('forging_cost_tier', 'normal') or 'normal').strip().lower()
    if tier not in ('low', 'normal', 'high'):
        tier = 'normal'
    if dt is not None and getattr(dt, 'enabled', False):
        w20 = max(0, int(getattr(dt, 'forging_20r_weight', 11)))
        w50 = max(0, int(getattr(dt, 'forging_50r_weight', 7)))
        w200 = max(0, int(getattr(dt, 'forging_200r_weight', 2)))
        table = (('Rupees (20)',) * w20 + ('Rupees (50)',) * w50 + ('Rupees (200)',) * w200) or ('Rupees (20)',)
        reserved = keep_green
        upgraded = []
        for idx, item in enumerate(pool):
            if item == GREEN_RUPEE and reserved > 0:
                reserved -= 1
                upgraded.append(item)
            elif item in (GREEN_RUPEE, 'Rupees (5)'):
                picked = rng.choice(table)
                if picked == 'Rupees (200)' and slot_ages is not None and slot_ages[idx] != 'adult':
                    picked = 'Rupees (50)'
                upgraded.append(picked)
            else:
                upgraded.append(item)
        return upgraded

    from oot_rando.catalog.forging import active_recipes, recipe_cost
    forging_cost = sum(recipe_cost(r, tier) for r in active_recipes(options))
    if forging_cost <= 0:
        return pool

    scarce = options.get('item_pool_value') in ('scarce', 'minimal')
    if scarce:
        target_mult = {'low': 0.90, 'normal': 1.00, 'high': 1.10}[tier]
        table = ('Rupees (5)',) * 4 + ('Rupees (20)',) * 5 + ('Rupees (50)',)
    else:
        target_mult = {'low': 1.15, 'normal': 1.25, 'high': 1.35}[tier]
        tables = {
            'low': ('Rupees (5)',) * 6 + ('Rupees (20)',) * 10 + ('Rupees (50)',) * 3 + ('Rupees (200)',),
            'normal': ('Rupees (5)',) * 3 + ('Rupees (20)',) * 11 + ('Rupees (50)',) * 5 + ('Rupees (200)',),
            'high': ('Rupees (20)',) * 10 + ('Rupees (50)',) * 7 + ('Rupees (200)',) * 3,
        }
        table = tables[tier]

    target_rupees = int(round(forging_cost * target_mult))
    current_rupees = sum(_RUPEE_VALUES.get(item, 0) for item in pool)
    if current_rupees >= target_rupees:
        return list(pool)

    upgraded = list(pool)
    reserved = keep_green
    candidates = []
    for idx, item in enumerate(upgraded):
        if item == GREEN_RUPEE and reserved > 0:
            reserved -= 1
            continue
        if item in (GREEN_RUPEE, 'Rupees (5)'):
            candidates.append(idx)
    rng.shuffle(candidates)
    for idx in candidates:
        if current_rupees >= target_rupees:
            break
        old_val = _RUPEE_VALUES[upgraded[idx]]
        replacement = rng.choice(table)
        if replacement == 'Rupees (200)' and slot_ages is not None and slot_ages[idx] != 'adult':
            replacement = 'Rupees (50)'
        new_val = _RUPEE_VALUES[replacement]
        if new_val <= old_val:
            replacement = 'Rupees (20)'
            new_val = 20
        upgraded[idx] = replacement
        current_rupees += new_val - old_val
    return upgraded


# Zelda's Letter takes the pouch slot of the Weird Egg and the Cucco: found before
# Talon is woken, it replaces them and Zelda can never be reached. It stays
# Zelda's gift while the child trade quest is vanilla.
CHILD_TRADE_LOCKED = ('HC Zeldas Letter',)


def letter_removed(options):
    """With the Kakariko gate open the letter has no use left (only the gate guard
    reads it): it leaves the item pool and Zelda's gift is shuffled like the others."""
    return options.get('open_kakariko') == 'open'


def ruto_letter_removed(options):
    """With Zora's Fountain open King Zora already moved: Ruto's Letter can never be
    delivered and is never a bottle (patching/world_openings.py). It leaves the pool
    for an empty bottle, as OoTR/AP do (no Ruto bottle with the fountain open)."""
    return options.get('zora_fountain') == 'open'


# Child Hyrule Castle skipped (``skip_child_zelda``, patching/child_castle_skip.py):
# the castle's gifts never play, its shuffled checks hold this item (Great Fairy apart).
CASTLE_FOLDER = 'HyruleCastle'
CASTLE_GIFTS = ('HC Zeldas Letter', 'Song from Impa')
CASTLE_JUNK = 'Rupee (1)'
CASTLE_SONG = 'Zeldas Lullaby'


# Adult start (patching/adult_start.py): the first-adult cinematics never play (not at the start,
# nor when travelling back and forth later), so Rauru's Light Medallion and the Master Sword
# pull cannot be collected. Both checks hold a green rupee; their items are shuffled elsewhere
# (the Master Sword is the player's from the start unless it is shuffled).
ADULT_START_CHECKS = ('Links Pocket', 'ToT Master Sword')


def adult_start_check(entry, options):
    ap = list(entry.get('ap') or ())
    return (options.get('starting_age') == 'adult' and len(ap) == 1 and ap[0] in ADULT_START_CHECKS
            and entry.get('source') in ('boss', 'master_sword'))


def skipped_castle_check(entry):
    """True for a check of the child castle grounds or one of the castle's gifts."""
    ap = list(entry.get('ap') or ())
    return entry.get('folder') == CASTLE_FOLDER or (
        entry.get('source') in ('quest', 'song') and len(ap) == 1 and ap[0] in CASTLE_GIFTS)


def kept_for_child_trade(entry, options):
    return (options.get('shuffle_child_trade', 'vanilla') == 'vanilla' and not letter_removed(options)
            and entry.get('source') == 'quest' and entry.get('kind') == 'exact'
            and entry['ap'][0] in CHILD_TRADE_LOCKED)


class DetRandom:
    def __init__(self, key):
        self.key = key.encode('utf-8') if isinstance(key, str) else key
        self.counter = 0

    def below(self, n):
        if n <= 0:
            raise ValueError('Tirage vide.')
        limit = (1 << 256) - (1 << 256) % n
        while True:
            sample = int.from_bytes(hashlib.sha256(self.key + self.counter.to_bytes(8, 'big')).digest(), 'big')
            self.counter += 1
            if sample < limit:
                return sample % n

    def choice(self, values):
        return values[self.below(len(values))]

    def shuffle(self, values):
        values = list(values)
        for index in range(len(values) - 1, 0, -1):
            other = self.below(index + 1)
            values[index], values[other] = values[other], values[index]
        return values

    def weighted(self, values, weights):
        """One value, each with a chance proportional to its (positive, integer) weight."""
        pick = self.below(sum(weights))
        for value, weight in zip(values, weights):
            if pick < weight:
                return value
            pick -= weight
        raise ValueError('Tirage pondere vide.')


# ``fill_hardness``: (exponent of the depth weight, gating level a major item must exceed).
# Integers only: the weights stay exact whatever the platform. Measured on 20 seeds of the
# small presets: (2, 1) placed the major items no deeper than medium, (3, 2) about 10 %
# deeper; stronger settings gained little on small worlds and lost depth on large ones.
FILL_HARDNESS = {'medium': (1, 0), 'hard': (3, 2)}


def gating_profile(progression, logic_locations, sweep):
    """How much the world depends on each progression item.

    Returns ``(impact, requires, goal)``: ``impact[item]`` is the number of logic locations
    that become unreachable when every copy of the item is missing, ``requires[gid]`` the
    number of distinct progression items the location cannot be reached without (0: free
    from the start, higher: deeper in the game), ``goal`` the items the game cannot be
    finished without (Light Arrows, the bridge medallions…), whatever their impact.
    """
    everything = Counter(progression)
    _, full, _ = sweep({}, +everything)
    reachable = [g for g in logic_locations if vname(g) in full]
    impact, requires, goal = {}, Counter(), set()
    for item in sorted(set(progression)):
        state, got, _ = sweep({}, +Counter({i: n for i, n in everything.items() if i != item}))
        lost = [g for g in reachable if vname(g) not in got]
        impact[item] = len(lost)
        requires.update(lost)
        if not state.has('Triforce'):
            goal.add(item)
    return impact, requires, goal


def major_items(impact, goal):
    """``(major, rank)``: the items placed first and kept deep, and their placing weight.

    Major: the upper half of the items by impact, plus every item the goal needs. A goal
    item ranks at least as high as the threshold, so a low location count (Light Arrows
    only open Ganon's tower) does not send it to the end of the order.
    """
    positive = sorted(v for v in impact.values() if v > 0)
    threshold = positive[len(positive) // 2] if positive else 1
    major = {item for item, value in impact.items() if value > 0 and value >= threshold} | set(goal)
    rank = {item: max(value, threshold) if item in goal else value for item, value in impact.items()}
    return major, rank


def vname(group_id):
    return 'Remake|' + group_id


# Ring-dungeon spots verified in the remake maps (Banc/<Dungeon>/*_Static/Dynamic) as
# reachable from the dungeon entrance without opening any small-key chain lock.
KEY_FREE_SPOTS = frozenset({
    # Forest Temple (chain lock at room 0 -> 1 [0.0, 103.0, 44.6]):
    'Forest Temple First Room Chest',
    # Fire Temple (chain locks on right room 0 -> 1 and room 15 loop):
    'Fire Temple Near Boss Chest',
    # Water Temple (chain locks on West 2F/3F, Central Pillar 1F, North 1F):
    'Water Temple Map Chest',
    'Water Temple Compass Chest',
    'Water Temple Torches Chest',
    # Shadow Temple (first chain lock is down the pit in room 8 [96.0, 86.4, 1.4]):
    'Shadow Temple Map Chest',
    'Shadow Temple Hover Boots Chest',
    'Shadow Temple Compass Chest',
    'Shadow Temple Early Silver Rupee Chest',
    # Spirit Temple (first chain locks are child room 5 and adult room 17):
    'Spirit Temple Child Bridge Chest',
    'Spirit Temple Child Early Torches Chest',
    'Spirit Temple Compass Chest',
    'Spirit Temple Early Adult Right Chest',
    # Bottom of the Well (chain locks only on small side cells rooms 4 and 5):
    'Bottom of the Well Compass Chest',
    'Bottom of the Well Map Chest',
    'Bottom of the Well Lens of Truth Chest',
    # Gerudo Training Ground (chain locks only inside central maze room 8; right-side entry is unlocked):
    'Gerudo Training Ground Lobby Left Chest',
    'Gerudo Training Ground Heavy Block Second Chest',
    'Gerudo Training Ground Maze Right Side Chest',
    'Gerudo Training Ground Maze Right Central Chest',
    # Ganon's Castle (only small-key chain lock is Light Trial back room 14 [-56.5, 99.7, -21.0]):
    'Ganons Castle Forest Trial Chest',
    'Ganons Castle Water Trial Left Chest',
    'Ganons Castle Shadow Trial Front Chest',
    'Ganons Castle Shadow Trial Golden Gauntlets Chest',
    'Ganons Castle Spirit Trial Crystal Switch Chest',
    'Ganons Castle Light Trial First Left Chest',
    'Ganons Castle Light Trial First Right Chest',
    'Ganons Castle Light Trial Second Left Chest',
    'Ganons Castle Light Trial Second Right Chest',
    'Ganons Castle Light Trial Third Left Chest',
})


class FillError(ValueError):
    pass


@dataclass
class FillContext:
    """Everything :func:`prepare` derives from the options before a fill (read by ``plan``,
    ``plan_assigned``, the Archipelago bridge and the tests)."""
    data: object                  # logic.world.World
    options: dict                 # validated complete-mode options
    settings: dict                # settings of the AP rules (rando_options.ap_settings)
    logic: object                 # logic.rules.Logic, with the remake's extra requirements
    matches: dict                 # group id -> matched source entry (every source in scope)
    shuffled: dict                # group id -> entry of the sources that take a shuffled item
    pool: list                    # items to place, one per shuffled source
    relevant: set                 # items the logic can need
    progression: list             # relevant items of the pool, placed first
    logic_locations: list         # shuffled group ids that are locations of the logic (sorted)
    restricted_dungeon: dict      # dungeon-bound item -> (zone rule, dungeon)
    allowed: Callable             # allowed(item, group id): placement rule of a source
    sweep: Callable               # sweep(placements, extra items) -> (state, collected, spheres)
    base: dict                    # AP location -> vanilla item (logic.rules.vanilla_placements)
    souls: dict                   # soul plan (patching.soul_adapter.plan_souls)
    unmatched_ap: list            # AP locations without a remake source
    natives: dict                 # group id -> unshuffled source giving a fixed progressive level
    starting: object              # Counter of the items held at start (removed keys, starting items)
    report: Callable              # progress callback
    start_items: list
    start_actors: list
    castle_junk: list             # skipped child castle sources: always junk
    is_key: Callable
    is_mapcompass: Callable
    _pruned_elig: dict | None = None
    _witness_elig: dict | None = None
    _synthetic_filler_count: int = 0
    _synthetic_pool_items: tuple = ()
    _check_ages: dict | None = None


def _override_location_rule(logic, region_name, location, new_rule):
    compiled = logic.compile(new_rule, logic.extra_location_requirements.get(location))
    logic.regions[region_name]['locations'] = [
        (loc, compiled if loc == location else fn)
        for loc, fn in logic.regions[region_name]['locations']
    ]
    if location in logic.location_rules:
        logic.location_rules[location] = [
            (reg, compiled if reg == region_name else fn)
            for reg, fn in logic.location_rules[location]
        ]


def _override_exit_rule(logic, region_name, target, new_rule):
    compiled = logic.compile(new_rule, logic.extra_exit_requirements.get((region_name, target)))
    logic.regions[region_name]['exits'] = [
        (tgt, compiled if tgt == target else fn)
        for tgt, fn in logic.regions[region_name]['exits']
    ]


def _check_bipartite_sets(item_counts, elig_by_unique, locations,
                          label='progression items', loc_label='chests in logic'):
    """Exact Hall / Max-Flow capacity check and tight-subset pruning."""
    if not item_counts:
        return {}
    total_items = sum(item_counts.values())
    if total_items > len(locations):
        raise FillError(f'{total_items} {label} for {len(locations)} {loc_label}: '
                        'enable zone matching or reduce the options.')
    pruned = dict(elig_by_unique)
    for item, elig in pruned.items():
        if not elig:
            raise FillError(f'{item_counts[item]} {label} for 0 {loc_label} ({item}): '
                            'enable zone matching or reduce the options.')

    while True:
        set_counts = Counter()
        for item, cnt in item_counts.items():
            set_counts[pruned[item]] += cnt
        distinct_sets = sorted(set_counts, key=len)
        changed = False
        for s in distinct_sets:
            if not s:
                bad_item = next(i for i, e in pruned.items() if not e)
                raise FillError(f'{item_counts[bad_item]} {label} for 0 {loc_label} ({bad_item}): '
                                'enable zone matching or reduce the options.')
            sub_count = sum(cnt for e, cnt in set_counts.items() if e <= s)
            if sub_count > len(s):
                raise FillError(f'{sub_count} {label} for {len(s)} {loc_label}: '
                                'enable zone matching or reduce the options.')
            if sub_count == len(s):
                for item, e in list(pruned.items()):
                    if not (e <= s) and (e & s):
                        new_e = e - s
                        if not new_e:
                            raise FillError(
                                f'{sub_count + item_counts[item]} {label} for {len(s)} {loc_label}: '
                                'enable zone matching or reduce the options.'
                            )
                        pruned[item] = new_e
                        changed = True
                if changed:
                    break
        if not changed:
            break

    set_counts = Counter()
    for item, cnt in item_counts.items():
        set_counts[pruned[item]] += cnt
    distinct_sets = sorted(set_counts, key=len)
    k = len(distinct_sets)
    if k <= 1:
        return pruned

    loc_mask_counts = Counter()
    for g in locations:
        mask = 0
        for idx, s in enumerate(distinct_sets):
            if g in s:
                mask |= 1 << idx
        if mask:
            loc_mask_counts[mask] += 1

    masks = list(loc_mask_counts)
    src = 0
    item_base = 1
    loc_base = 1 + k
    sink = loc_base + len(masks)
    n_nodes = sink + 1
    cap = [defaultdict(int) for _ in range(n_nodes)]
    total_demand = 0
    for idx, s in enumerate(distinct_sets):
        c = set_counts[s]
        cap[src][item_base + idx] = c
        total_demand += c
    for m_idx, mask in enumerate(masks):
        cap[loc_base + m_idx][sink] = loc_mask_counts[mask]
        for idx in range(k):
            if (mask >> idx) & 1:
                cap[item_base + idx][loc_base + m_idx] = total_demand

    flow = 0
    while flow < total_demand:
        parent = [-1] * n_nodes
        parent[src] = src
        q = deque([src])
        while q and parent[sink] == -1:
            u = q.popleft()
            for v, rem in cap[u].items():
                if rem > 0 and parent[v] == -1:
                    parent[v] = u
                    if v == sink:
                        break
                    q.append(v)
        if parent[sink] == -1:
            vis_union = set()
            vis_items = 0
            for idx, s in enumerate(distinct_sets):
                if parent[item_base + idx] != -1:
                    vis_items += set_counts[s]
                    vis_union |= s
            raise FillError(f'{vis_items} {label} for {len(vis_union)} {loc_label}: '
                            'enable zone matching or reduce the options.')
        push = total_demand - flow
        v = sink
        while v != src:
            u = parent[v]
            if cap[u][v] < push:
                push = cap[u][v]
            v = u
        v = sink
        while v != src:
            u = parent[v]
            cap[u][v] -= push
            cap[v][u] += push
            v = u
        flow += push

    return pruned


def prepare(data, options, groups, enemies, seed_key, open_forest=True, progress=None, forced=None,
            extra=None, npcs=None):
    """Everything before the fill: matched sources, shuffled locations, item pool and rules.

    Shared by :func:`plan` (built-in fill) and the Archipelago world (AP fill).
    ``forced`` only selects the shop slots of a replay.
    """
    report = progress or (lambda message: None)
    options = rando_options.validate(options, supported_only=True)
    # The Poe collector's 2nd reward left vanilla (his gold rupee): not a shuffled check.
    poe_second_shuffled = rando_options.big_poe_second_shuffled(options)
    # Random Big Poe counts: drawn from the seed, the logic sees the counts.
    options = rando_options.with_big_poe_counts(options, seed_key)
    settings = ap_settings(options, open_forest)
    if not options['shuffle_chests'] and options.get('shuffle_smallkeys', 'vanilla') != 'remove':
        settings['keysanity'] = False
    trials = required_trials(options, seed_key)
    if trials != TRIALS:
        settings['required_trials'] = list(trials)   # absent for the six trials: same logic settings as before
    probe = Logic(data, settings)
    matches, unmatched_ap = match_locations(groups, data, probe)
    for entry in matches.values():
        entry.setdefault('source', 'chest')
        entry.setdefault('form', 'chest')
        entry.setdefault('guards', [])
    # Remake chests the matching left on the whole-area rule: their own rule, by label (01/12).
    from oot_rando.game.extra_sources import apply_label_rules
    apply_label_rules(matches, probe, unmatched=True)
    from oot_rando.catalog.forging import active_recipes
    active_forging = active_recipes(options)
    start_counts = options.get('start_inventory_from_pool', {})
    crafted_recipes = [r for r in active_forging if r.additive or start_counts.get(r.ap_item, 0) < r.tier]
    sources = enabled_sources(options)
    if extra:
        import copy as _copy
        chosen = {gid: _copy.deepcopy(e) for gid, e in extra.items()
                  if source_in_scope(e, sources) or adult_start_check(e, options)
                  or forging_in_scope(e, options, active_forging)}
        used = {l for e in matches.values() if e['kind'] in ('exact', 'group') for l in e['ap']}
        match_sources(chosen, data, probe, used)
        for gid, entry in chosen.items():
            if entry['kind'] == 'area' and not entry.get('spot'):
                entry['ap'] = area_locations(data, probe, entry['folder'])
                if not entry['ap']:
                    entry.update(kind='junk', reason='no_reliable_ap_match')
            if any(v.get('deep') for v in entry['variants']) and DEEP_GUARD not in entry['guards']:
                entry['guards'] = list(entry['guards']) + [DEEP_GUARD]
        matches.update(chosen)
    souls = plan_souls(options['shuffle_enemy_spawns'], enemies, data.regions)
    from oot_rando.patching.npc_soul_adapter import plan_languages, plan_npc_souls
    npc_souls = plan_npc_souls(
        options.get('shuffle_npc_souls', 'off'),
        npcs or (),
        skip_child_zelda=options['skip_child_zelda'],
        skip_intro_saria=bool(options.get('auto_skip_cutscenes') or options.get('starting_age') == 'adult'),
    )
    lang_plan = plan_languages(options.get('shuffle_languages', 'off'))
    if npc_souls['items'] or lang_plan['items']:
        souls['items'] = sorted(set(souls['items']) | set(npc_souls['items']) | set(lang_plan['items']))
        souls['edits'] = list(souls['edits']) + list(npc_souls['edits'])
        for loc, reqs in npc_souls['location_requirements'].items():
            souls['location_requirements'].setdefault(loc, [])
            for req in reqs:
                if req not in souls['location_requirements'][loc]:
                    souls['location_requirements'][loc].append(req)
        for loc, reqs in lang_plan['location_requirements'].items():
            souls['location_requirements'].setdefault(loc, [])
            for req in reqs:
                if req not in souls['location_requirements'][loc]:
                    souls['location_requirements'][loc].append(req)
    for edge, requirements in npc_souls['exit_requirements'].items():
        souls['exit_requirements'].setdefault(edge, set()).update(requirements)
    for edge, requirements in lang_plan['exit_requirements'].items():
        souls['exit_requirements'].setdefault(edge, set()).update(requirements)
    souls['languages'] = list(lang_plan['tribes'])
    location_requirements = {k: set(v) for k, v in souls['location_requirements'].items()}
    # Scrubs keep their remake price with 'regular': above the child wallet, buying
    # needs the first wallet upgrade (the AP rules do not know these prices).
    for gid, entry in matches.items():
        if entry['source'] == 'scrub' and entry['kind'] != 'junk':
            entry['price_after'] = scrub_price(options['shuffle_scrubs'], seed_key, entry)
            if entry['price_after'] > CHILD_WALLET:
                for location in entry['ap']:
                    location_requirements.setdefault(location, set()).add('Progressive Wallet')
    if options['shuffle_chests'] and not options.get('shuffle_npc_gifts'):
        # Unshuffled NPC upgrades outside STATIC_TIER_SOURCES (where progressive tokens
        # already handle tier 1) need the base item in the remake.
        intercepted_locs = {
            loc
            for e in matches.values()
            if e.get('source', 'chest') != 'chest' and forging_in_scope(e, options, active_forging)
            for loc in e.get('ap', ())
        }
        for family in BASE_REQUIRED:
            for location in sorted(probe.location_names()):
                if (data.vanilla_item(location) == family
                        and data.location_type(location) != 'Chest'
                        and location not in STATIC_TIER_SOURCES
                        and location not in intercepted_locs):
                    location_requirements.setdefault(location, set()).add(family)
    # A key ring may only land where its dungeon's doors cannot lock it in: the matching of
    # remake sources to AP locations never checked the remake's own chain locks, so every
    # location of a ring dungeon needs one key of it (the ring), except verified spots.
    for _folder in key_ring_folders(options, seed_key):
        for _region in data.regions:
            # Boss rooms carry no dungeon tag: they lie behind the dungeon's own doors too.
            if (_region.get('dungeon') == _AP_DUNGEON.get(_folder)
                    or (_region['region_name'].endswith('Boss Room')
                        and BOSS_HEARTS.get(_folder) in _region.get('locations', {}))):
                for _location in _region.get('locations', {}):
                    if _location not in KEY_FREE_SPOTS:
                        location_requirements.setdefault(_location, set()).add(_small_key(_folder))
    if options.get('adult_trade', 'vanilla') == 'shuffle':
        # Every trader gives a random item: the sword only comes for a found Claim Check (the AP
        # rule's vanilla trade path no longer exists).
        location_requirements.setdefault('DMT Biggoron', set()).add('Claim Check')
    logic = Logic(data, settings, souls['exit_requirements'], location_requirements)
    if crafted_recipes:
        from oot_rando.logic.rules import register_forging_rules
        register_forging_rules(logic, options, recipes=crafted_recipes, soul_items=set(souls['items']))

    def is_key(item):
        return item.startswith(('Small Key (', 'Boss Key ('))

    def is_mapcompass(item):
        return item.startswith(('Map (', 'Compass ('))

    ring_dungeon_keys = {small_key_item(folder) for folder in RING_DUNGEONS}
    # --- which dungeons can shuffle their keys inside themselves -----------
    key_dungeons = set()
    if options['shuffle_chests']:
        for kind_prefix, option in (('Small Key (', 'shuffle_smallkeys'), ('Boss Key (', 'shuffle_bosskeys')):
            if options[option] != 'dungeon':
                continue
            by_dungeon = defaultdict(list)
            for entry in matches.values():
                if entry['vanilla'].startswith(kind_prefix) and entry['vanilla'] not in ring_dungeon_keys:
                    by_dungeon[entry['vanilla']].append(entry)
            for item, entries in by_dungeon.items():
                ap_sources = [l for l in logic.location_names() if data.vanilla_item(l) == item]
                mapped = {l for e in entries for l in e['ap']}
                if all(e['kind'] != 'junk' for e in entries) and set(ap_sources) <= mapped:
                    key_dungeons.add(item)

    # --- key rings and dungeon-specific boss keys (key_adapter) ---------------
    ring_folders = key_ring_folders(options, seed_key)
    ring_keys = {small_key_item(folder): ring_item(folder) for folder in ring_folders}
    specific_boss = options['shuffle_chests'] and options['shuffle_bosskeys'] in ('any_dungeon', 'keysanity')
    boss_keys = ({f'Boss Key ({FOLDER_DUNGEON[f]})' for f in BOSS_KEY_DUNGEONS} if specific_boss else set())
    # Ganon's Boss Key has its own setting: shuffled (its own actor, placed by its zone rule) or
    # given on a counted goal (the AP "Gift from Sages" location; its chest holds filler).
    ganon_mode = options.get('shuffle_ganon_bosskey', 'vanilla')
    ganon_goal = rando_options.ganon_key_requirement(options) is not None
    if ganon_mode in rando_options.GANON_KEY_PLACED or ganon_goal:
        boss_keys.add(GANON_BOSS_KEY)
    # A ring counts as every small key of its dungeon (logic.bundles).
    logic.bundles.update({ring_item(f): (small_key_item(f), RING_DUNGEONS[f]) for f in ring_folders})
    # "Removed" keys: every key is held from the start (start_dungeon_values), the
    # key chests hold filler instead.
    removed_keys = start_logic_items(options)
    if not options['shuffle_chests']:
        # Remake Water Temple physically has 4 small-key doors total (and North 1F is
        # gated behind Longshot); when chests are unshuffled, Longshot is inside Dark Link
        # Region so only 3 keys are needed before Dark Link (Boss Key Chest keeps 5).
        if 'Small Key (Water Temple)' not in removed_keys:
            _override_exit_rule(
                logic, 'Water Temple Lobby', 'Water Temple Falling Platform Room',
                'Raise_Water_Level and (Small_Key_Water_Temple, 3)',
            )
            _override_exit_rule(
                logic, 'Water Temple Falling Platform Room', 'Water Temple Dark Link Region',
                'can_use(Hookshot) and (Small_Key_Water_Temple, 3)',
            )
        # When Spirit Temple chests are unshuffled, Sun Block Room Chest holds a vanilla key
        # and Adult cannot enter Adult Spirit before Silver Gauntlets Chest is opened as child.
        if 'Small Key (Spirit Temple)' not in removed_keys:
            _spirit_tail = (
                '((can_use(Dins_Fire) or (((Magic_Meter and Fire_Arrows) or {trick}) and Bow and Sticks)) '
                'and (has_explosives or ((Small_Key_Spirit_Temple, 2) and bombchus_in_logic '
                'and Bomb_Bag and not entrance_shuffle)))'
            )
            for _loc, _trick in (
                ('Spirit Temple Map Chest', 'logic_spirit_map_chest'),
                ('Spirit Temple Sun Block Room Chest', 'logic_spirit_sun_chest'),
            ):
                _override_location_rule(
                    logic, 'Spirit Temple Central Chamber', _loc,
                    f'(is_child and Sticks and (Small_Key_Spirit_Temple, 1)) '
                    f'or (is_adult and (has_fire_source or ({_trick} and Bow)) '
                    f'and ((Small_Key_Spirit_Temple, 3) or spirit_temple_shortcuts)) '
                    f'or {_spirit_tail.format(trick=_trick)}',
                )
            if options['start_inventory_from_pool'].get('Progressive Strength Upgrade', 0) < 2:
                _override_location_rule(
                    logic, 'Spirit Temple Central Chamber', 'Spirit Temple Silver Gauntlets Chest',
                    '(Small_Key_Spirit_Temple, 5) or (has_explosives and Longshot '
                    'and (Small_Key_Spirit_Temple, 3)) or (is_child and (Small_Key_Spirit_Temple, 2))',
                )
    relevant = set(logic.referenced) | set(souls['items']) | set(ring_keys.values())

    def in_scope(entry):
        item = entry['vanilla']
        if entry['source'] != 'chest':
            if kept_for_child_trade(entry, options):
                return False
            if not poe_second_shuffled and entry.get('ap') and entry['ap'][0] == BIG_POE_SECOND:
                return False      # vanilla: the gold rupee stays (logic: its virtual location keeps it)
            return entry['kind'] != 'junk' or entry['reason'] in SAFE_JUNK
        if not options['shuffle_chests']:
            return forging_in_scope(entry, options, active_forging)
        if entry['id'] == TREASURE_GAME_REWARD:
            if forced is not None and entry['id'] in forced:
                return True
            return bool(options.get('shuffle_npc_gifts'))
        if item in ring_keys:
            return True       # the ring replaces every small key of the dungeon
        if item in ring_dungeon_keys:
            return item in removed_keys   # no ring for this dungeon: generic keys stay in place
        if item.startswith('Small Key ('):
            return item in key_dungeons or item in removed_keys
        if item in boss_keys:
            return True
        if item.startswith('Boss Key ('):
            return (item in key_dungeons or item in removed_keys) and 'Ganons Castle' not in item
        if is_mapcompass(item):
            return options['shuffle_mapcompass'] in ('dungeon', 'remove', 'startwith', 'any_dungeon',
                                                     'overworld', 'keysanity')
        if item == 'Kokiri Sword':
            return (options['shuffle_kokiri_sword']
                    or 'Kokiri Sword' in options['start_inventory_from_pool'])
        if item.startswith('Remake: '):
            return options['shuffle_remake_items']
        return True

    shuffled = {gid: e for gid, e in matches.items() if in_scope(e)}
    # Shopsanity: N slots per shop; every purchase the logic uses keeps one vanilla copy
    # (a shuffled slot is sold once: refills such as Blue Fire must stay buyable), except
    # in the "all" mode, where the logic loses them and relies on their world sources.
    shop_rng = DetRandom(hashlib.sha256((seed_key + '\0shops-v2').encode()).digest())
    shop_slots = sorted(g for g in shuffled if shuffled[g]['source'] == 'shop')
    selected_shops = set()
    if shop_slots and forced is not None:
        selected_shops = {g for g in shop_slots if g in forced}  # replay: the spoiler decides
    elif shop_slots:
        keep_purchases = options['shopsanity'] != 'all'
        referenced = {shop_purchase(i) for i in probe.referenced}
        copies = Counter(shop_purchase(shuffled[g]['vanilla']) for g in shop_slots)
        free_copies = Counter(shop_purchase(shuffled[g]['vanilla']) for g in shop_slots
                              if not shop_needs_wallet(shuffled[g]['vanilla']))
        # Counted per shop, not per map folder (the Market has three shops).
        from oot_rando.game.extra_sources import shop_groups
        shop_of = shop_groups({gid: shuffled[gid] for gid in shop_slots})
        by_shop = defaultdict(list)
        for gid in shop_slots:
            by_shop[shop_of[gid]].append(gid)
        for shop, slots in sorted(by_shop.items()):
            wanted = shop_count(options['shopsanity'], shop_rng)
            for gid in shop_rng.shuffle(slots):
                if wanted <= 0:
                    break
                vanilla = shuffled[gid]['vanilla']
                purchase = shop_purchase(vanilla)
                if keep_purchases and purchase in referenced:
                    # Keep a copy priced <= 200 rupees when one exists (Bombchu 1/3/5/8/10
                    # vs the 210/240/300-rupee packs); else keep the last copy (600-rupee tunics).
                    if free_copies[purchase] > 0:
                        if not shop_needs_wallet(vanilla) and free_copies[purchase] <= 1:
                            continue
                    elif copies[purchase] <= 1:
                        continue
                copies[purchase] -= 1
                if not shop_needs_wallet(vanilla):
                    free_copies[purchase] -= 1
                selected_shops.add(gid)
                wanted -= 1
    for gid in shop_slots:
        if gid not in selected_shops:
            del shuffled[gid]
    report(f'Shuffled chests: {len(shuffled)} groups ({sum(e["kind"] != "junk" for e in shuffled.values())} in logic).')
    natives = native_sources(matches, shuffled, extra)

    # --- logic placements --------------------------------------------------
    base = vanilla_placements(data, logic)
    moved_boss = {e['vanilla'] for g, e in shuffled.items() if e['vanilla'] in boss_keys}
    for entry in matches.values():
        vanilla_key = is_key(entry['vanilla']) and entry['vanilla'] not in key_dungeons
        if entry['vanilla'] in ring_keys or entry['vanilla'] in moved_boss:
            vanilla_key = False   # mapped like any location: its key comes from the ring / own item
        if entry['kind'] == 'junk' or (vanilla_key and entry['kind'] == 'group'):
            continue  # invisible to the logic: the AP model keeps its own location(s)
        if entry['kind'] in ('exact', 'group'):
            for location in entry['ap']:
                base[location] = None
        members = (shop_virtual_members(entry, shuffled, data, logic)
                   if entry['source'] == 'shop' else rule_members(entry))
        ring_guard = ([] if (entry['folder'] not in ring_folders
                             or (entry['ap'] and entry['id'] not in CHEST_RULE_EVENTS
                                 and all(loc in KEY_FREE_SPOTS for loc in entry['ap'])))
                      else ['Souls|' + _small_key(entry['folder'])])
        logic.virtual[vname(entry['id'])] = members + list(entry.get('guards', [])) + ring_guard
        if entry['id'] not in shuffled:
            base[vname(entry['id'])] = entry['vanilla']
    for location in unmatched_ap:
        item = base.get(location)
        if item and item in relevant and not is_key(item):
            base[location] = None  # chest absent from the remake: no phantom progression
    for location in list(base):
        if base[location] in ring_keys or base[location] in moved_boss:
            # Rings: the remake's own small keys (unshuffled sources) only add spare keys.
            base[location] = None
    if ganon_goal:
        base[GANON_GIFT] = GANON_BOSS_KEY   # given at the goal (AP rule can_receive_ganon_bosskey)
    # Souls for conditional chests and named enemy checks.
    for gid, entry in matches.items():
        name = vname(gid)
        if name in logic.virtual:
            extra = chest_requirements(souls, entry, entry['ap'])
            if extra:
                logic.virtual[name] = logic.virtual[name] + ['Souls|' + '|'.join(sorted(extra))]

    # Area fallbacks only keep members the logic can reach with every item.
    everything = Counter({item: 9 for item in relevant})
    everything['Gold Skulltula Token'] = 100      # 9 never reached the 10-50 token rewards (01/12)
    everything_state, reachable_all, _ = logic.sweep({l: None for l in logic.location_names()},
                                                     logic.new_state(everything))
    for gid, entry in matches.items():
        if entry['kind'] == 'area':
            members = [l for l in entry['ap'] if l in reachable_all]
            if members:
                entry['ap'] = members
                logic.virtual[vname(gid)] = members + [m for m in logic.virtual.get(vname(gid), [])
                                                       if m.startswith('Souls|')]
            else:
                entry.update(kind='junk', ap=[], reason='no_reliable_ap_match')
                logic.virtual.pop(vname(gid), None)
                base.pop(vname(gid), None)
        elif entry['kind'] in ('exact', 'group') and entry['source'] != 'chest':
            # A conjunction holding a check the AP rules never reach (bean
            # planting through ``here()``…) can never be in logic: filler only.
            members = list(entry['ap']) + list(entry.get('guards', []))
            if not all(l in reachable_all or (l.startswith(('Region|', 'Souls|')) and logic.accessible(everything_state, l))
                       for l in members):
                # The AP members stay empty: the physical object is this remake
                # entry (filler once shuffled). Giving them back their vanilla
                # item credited phantom tokens/hearts (11/11: 2 Lost Woods
                # tokens made the 10-skulltula reward look reachable with 8).
                for location in entry['ap']:
                    base[location] = None
                entry.update(kind='junk', reason='no_reliable_ap_match')
                logic.virtual.pop(vname(gid), None)
                if gid not in shuffled:
                    base.pop(vname(gid), None)
    # A source found only on the child maps or only on the adult maps is collected at
    # that age: every member that age can ever do must be done at that age.
    for gid, entry in matches.items():
        age, name = source_age(entry['variants']), vname(gid)
        if age is None or name not in logic.virtual:
            continue
        members = [age_member(age, m) if not m.startswith('Souls|')
                   and logic.accessible(everything_state, age_member(age, m)) else m
                   for m in logic.virtual[name]]
        if members != logic.virtual[name]:
            logic.virtual[name] = members
            continue
        if all(m.startswith('Souls|') for m in members):
            # Remake events and item guards only (Hammer Grotto chest, deep crates…): "Souls|"
            # members count items, never the age, so the age itself is a member too.
            logic.virtual[name] = members + [age_member(age, AGE_GATES[age])]
            continue
        # Nothing of it is ever done at that age: no proof the age reaches it, filler only.
        if entry['kind'] == 'area':
            entry['ap'] = []
        else:
            for location in entry['ap']:
                base[location] = None
        entry.update(kind='junk', reason='no_reliable_ap_match')
        logic.virtual.pop(name, None)
        base.pop(name, None)
    # --- item pool ------------------------------------------------------------
    # Adult trade (Vanilla Reduced, Pocket Cucco and Claim Check): Anju's check stands for the
    # first shuffled trade item instead of the Pocket Egg (the quest picks up from it in game).
    trade_items = rando_options.adult_trade_items(options)
    anju_shuffled = False
    for gid, entry in shuffled.items():
        if trade_items and source_family(entry) == 'adult_trade':
            entry['vanilla'] = trade_items[0]
            anju_shuffled = True
    pool = []
    for gid, entry in shuffled.items():
        item = entry['vanilla']
        if is_synthetic_source_entry(entry):
            item = SYNTHETIC_FILLER
        if is_mapcompass(item) and options['shuffle_mapcompass'] in ('remove', 'startwith'):
            item = SYNTHETIC_FILLER
        if item in removed_keys or (item == GANON_BOSS_KEY and ganon_goal):
            item = SYNTHETIC_FILLER
        if entry['source'] == 'shop':
            item = SYNTHETIC_FILLER  # the displaced purchase stays sold in other slots
            # Full shopsanity removes even the last tunic shelf. Move those
            # equipment items into the pool instead of deleting their copies.
            if options['shopsanity'] == 'all':
                item = {'Buy Goron Tunic': 'Goron Tunic',
                        'Buy Zora Tunic': 'Zora Tunic'}.get(entry['vanilla'], SYNTHETIC_FILLER)
        if item in ring_keys:
            item = SYNTHETIC_FILLER
        if item == 'Zeldas Letter' and letter_removed(options):
            item = SYNTHETIC_FILLER
        if item == 'Rutos Letter' and ruto_letter_removed(options):
            item = 'Bottle'
        if item == 'Master Sword' and adult_start_check(entry, options) and not options.get('shuffle_master_sword'):
            item = SYNTHETIC_FILLER   # held from the start (randomizer_core.starting_pouch_items)
        pool.append(item)

    def removable(item):
        return item not in relevant and not is_mapcompass(item) and not is_key(item)

    # Key rings and souls are added on top; balance_pool (below) takes synthetic
    # filler / green rupees (then other filler) out so that the pool matches the shuffled checks.
    pool.extend(sorted(ring_keys.values()))
    pool.extend(souls['items'])
    # Adult trade start items beyond the one Anju's check stands for (Pocket Cucco and Claim Check).
    pool.extend(trade_items[1:] if anju_shuffled else [])
    standalone_forging = rando_options.is_standalone_forging(options)
    if not standalone_forging:
        pool = balance_pool(pool, len(shuffled), removable, fill=SYNTHETIC_FILLER)
    from oot_rando.catalog.songs import SONG_ACTOR_ITEMS
    craftable_ap_items = {r.ap_item for r in active_forging}
    never_extra = (set(ring_keys.values()) | set(souls['items']) | craftable_ap_items
                   | set(REWARD_DUNGEON) | set(trade_items)
                   | {i for i in pool if is_key(i)} | {'Gold Skulltula Token', 'Ocarina'})
    if options.get('shuffle_song_items', 'song') != 'everywhere':
        never_extra |= set(SONG_ACTOR_ITEMS.values())
    pool = apply_item_pool(pool, options['item_pool_value'], relevant,
                           never_extra=never_extra, never_remove=craftable_ap_items,
                           filler_replacement=SYNTHETIC_FILLER)
    # Starting inventory: each copy found in the pool is taken out of it (OoTR /
    # AP start_inventory_from_pool); progressive copies take the lowest levels.
    crafted_need = Counter(r.ap_item for r in crafted_recipes if not r.additive)
    start_items = []
    from_pool = Counter()
    for item, count in sorted(options['start_inventory_from_pool'].items()):
        for _ in range(count):
            start_items.append(item)
            if pool.count(item) > crafted_need[item]:
                pool[pool.index(item)] = SYNTHETIC_FILLER
                from_pool[item] += 1
    castle_junk = []
    if options.get('skip_child_zelda'):
        # The castle's gifts never play (patching/child_castle_skip.py): Zelda's Letter
        # and Lullaby leave their vanilla locations and are shuffled elsewhere.
        from oot_rando.patching.child_castle_skip import MOVED_ITEMS

        for location in CASTLE_GIFTS:
            base[location] = None
        for gid, entry in matches.items():
            if set(entry.get('ap', ())) & set(CASTLE_GIFTS):
                # Native quest rewards also have a virtual location, even when
                # child-trade protection keeps their source out of the shuffle.
                base[vname(gid)] = None
        for item in MOVED_ITEMS:
            if item == 'Zeldas Letter' and letter_removed(options):
                continue  # gate open: the letter left the pool, the skip must not add it back
            if item not in pool and item not in start_items:
                pool.append(item)
        # Every shuffled castle check holds a green rupee, reserved in the pool.
        castle_junk = sorted(g for g in shuffled if skipped_castle_check(shuffled[g]))
        pool.extend([CASTLE_JUNK] * len(castle_junk))
    adult_junk = sorted(g for g in shuffled if adult_start_check(shuffled[g], options))
    pool.extend([CASTLE_JUNK] * len(adult_junk))
    castle_junk = castle_junk + adult_junk
    if crafted_recipes:
        for r in crafted_recipes:
            if not r.additive and r.ap_item in pool:
                pool.remove(r.ap_item)
            pool.extend(r.components)
            base[f'Craft|{r.id}'] = r.ap_item
    if standalone_forging and crafted_recipes:
        held_before = Counter(pool)
        kept_before = Counter({CASTLE_JUNK: len(castle_junk)})
        removable_existing = sum(
            max(0, held_before[i] - kept_before[i])
            for i in held_before if removable(i)
        )
        needed_for_balance = len(pool) - len(shuffled) - removable_existing
        castle_set_pre = set(castle_junk)
        song_mode_pre = options.get('shuffle_song_items', 'song')
        castle_skip_pre = bool(options.get('skip_child_zelda'))
        non_song_logic = sum(
            1 for g in shuffled
            if g not in castle_set_pre and vname(g) in logic.virtual and shuffled[g]['source'] != 'song'
        )
        song_logic = sum(
            1 for g in shuffled
            if g not in castle_set_pre and vname(g) in logic.virtual and shuffled[g]['source'] == 'song'
        )
        songs_confined = (
            sum(
                1 for i in pool
                if i in SONG_ACTOR_ITEMS.values() and not (castle_skip_pre and i == CASTLE_SONG)
            )
            if song_mode_pre in ('shuffled', 'dungeon', 'any')
            else 0
        )
        non_song_prog = sum(
            1 for i in pool
            if i in relevant and (
                song_mode_pre not in ('shuffled', 'dungeon', 'any')
                or i not in SONG_ACTOR_ITEMS.values()
                or (castle_skip_pre and i == CASTLE_SONG)
            )
        )
        free_song_for_prog = 0 if song_mode_pre == 'shuffled' else max(0, song_logic - songs_confined)
        needed_for_logic = non_song_prog - (non_song_logic + free_song_for_prog)
        needed_junk = max(0, needed_for_balance, needed_for_logic)
        if needed_junk or forced is not None:
            for gid in _standalone_junk_chests(
                matches, shuffled, logic, base, options, seed_key, needed_junk, forced=forced,
            ):
                entry = matches[gid]
                shuffled[gid] = entry
                pool.append(entry['vanilla'])
                base.pop(vname(gid), None)
    # Whatever was added or replaced above: exactly one item per shuffled check.
    pool = balance_pool(pool, len(shuffled), removable, keep={CASTLE_JUNK: len(castle_junk)},
                        fill=SYNTHETIC_FILLER)
    pool = _upgrade_forging_rupees(pool, options, seed_key, keep_green=len(castle_junk))
    logic_locations = sorted(g for g in shuffled if vname(g) in logic.virtual)
    restricted_dungeon = {}   # item -> (zone rule, dungeon)
    for item in set(pool):
        if item in ring_keys.values():
            rule = options['shuffle_smallkeys']
        elif item == GANON_BOSS_KEY and item in moved_boss:
            rule = ganon_mode
        elif item in moved_boss:
            rule = options['shuffle_bosskeys']
        elif is_key(item) or (is_mapcompass(item) and options['shuffle_mapcompass'] == 'dungeon'):
            rule = 'dungeon'
        elif is_mapcompass(item) and options['shuffle_mapcompass'] in ('any_dungeon', 'overworld'):
            rule = options['shuffle_mapcompass']
        else:
            continue
        if rule != 'keysanity':
            restricted_dungeon[item] = (rule, item[item.index('(') + 1:-1])
    if rando_options.boss_rewards_mode(options) not in ('vanilla', 'anywhere'):
        # Stones and medallions bound to a zone (reward_rule): placed first, and kept in their own
        # world in a multiworld (bridge.PlayerWorld.local_only).
        for entry in shuffled.values():
            if entry['source'] == 'boss' and entry['vanilla'] in pool:
                restricted_dungeon[entry['vanilla']] = ('reward', REWARD_DUNGEON.get(entry['vanilla']))
    folder_dungeon = {gid: _dungeon_name(e['folder']) for gid, e in shuffled.items()}

    canonical_cache = {}

    def canonical(item, gid):
        key = (item, shuffled[gid]['folder'])
        if key not in canonical_cache:
            canonical_cache[key] = item_actor(item, shuffled[gid]['folder'])
        return canonical_cache[key]

    castle_junk_set = set(castle_junk)
    reward_allowed = reward_rule(rando_options.boss_rewards_mode(options), shuffled, castle_junk_set, folder_dungeon)
    castle_skipped = bool(options.get('skip_child_zelda'))
    song_loc_count = sum(1 for g in shuffled if g not in castle_junk_set and shuffled[g]['source'] == 'song')
    songs_for_song_locs = sum(
        1 for i in pool
        if i in SONG_ACTOR_ITEMS.values() and not (castle_skipped and i == CASTLE_SONG)
    )
    surplus_song_locs = (
        options.get('shuffle_song_items', 'song') == 'shuffled'
        and songs_for_song_locs < song_loc_count
    )

    def allowed(item, gid):
        if gid in castle_junk_set:
            return item == CASTLE_JUNK
        if not reward_allowed(item, gid):
            return False
        rule, dungeon = restricted_dungeon.get(item, (None, None))
        if rule == 'dungeon' and folder_dungeon[gid] != dungeon:
            return False
        if rule == 'any_dungeon' and folder_dungeon[gid] is None:
            return False
        if rule == 'overworld' and folder_dungeon[gid] is not None:
            return False
        actor = canonical(item, gid)
        song_mode = options.get('shuffle_song_items', 'song')
        if castle_skipped and item == CASTLE_SONG:
            # The castle skipped, Impa's song has no song location left: it goes
            # anywhere a song can be given, whatever the song mode.
            song_mode = 'everywhere'
        elif (surplus_song_locs and song_mode == 'shuffled'
                and shuffled[gid]['source'] == 'song' and not is_song_actor(actor)):
            if item in relevant or item in restricted_dungeon:
                return False
            song_mode = 'any'
        if not song_allowed(song_mode, shuffled[gid]['source'], actor, shuffled[gid]['form']):
            return False
        if is_song_actor(actor) and set(shuffled[gid].get('ap', ())) & set(POSE_AFTER_CUTSCENE):
            return False   # given back in game with a pose (qol_patches.give_gift_after), not text-only
        return can_take(actor, shuffled[gid]['form'], shuffled[gid].get('ap', ()),
                        shuffled[gid].get('actor', ''))

    progression = [i for i in pool if i in relevant]
    if len(progression) > len(logic_locations):
        raise FillError(f'{len(progression)} progression items for {len(logic_locations)} chests in logic: '
                        'enable zone matching or reduce the options.')

    non_prog_rd = [i for i in pool if i not in relevant and i in restricted_dungeon]
    forced_rd_in_logic = Counter()
    if non_prog_rd:
        for item, cnt in Counter(non_prog_rd).items():
            non_logic_slots = sum(
                1 for g in shuffled
                if g not in castle_junk_set and vname(g) not in logic.virtual and allowed(item, g)
            )
            if cnt > non_logic_slots:
                forced_rd_in_logic[item] = cnt - non_logic_slots

    if options.get('fake_item_traps', 'none') != 'none':
        # Only plain filler (synthetic filler, rupees, ammunition…) leaves; the castle junk stays reserved,
        # and traps never exceed the free chest/world slots left after mandatory items.
        junk = {SYNTHETIC_FILLER, GREEN_RUPEE, *FILLER_PRIORITY}
        spare = Counter(i for i in pool if i in junk and removable(i)) - Counter({CASTLE_JUNK: len(castle_junk)})
        trap_locs = {g for g in shuffled if g not in castle_junk_set
                     and shuffled[g]['form'] in ('chest', 'world') and shuffled[g]['source'] != 'song'}
        other_logic_locs = sum(1 for g in logic_locations if g not in trap_locs and g not in castle_junk_set)
        trap_only_prog = sum(1 for i in progression if all(g in trap_locs for g in logic_locations if allowed(i, g)))
        trap_only_non_prog = sum(
            1 for i in pool
            if i not in relevant and not removable(i) and all(g in trap_locs for g in shuffled if allowed(i, g))
        )
        rd_in_other_logic = sum(
            cnt for item, cnt in forced_rd_in_logic.items()
            if not all(g in trap_locs for g in logic_locations if allowed(item, g))
        )
        effective_prog_in_trap = max(trap_only_prog, len(progression) + rd_in_other_logic - other_logic_locs)
        max_traps = max(0, len(trap_locs) - trap_only_non_prog - effective_prog_in_trap)
        if sum(spare.values()) > max_traps:
            rank = {name: idx for idx, name in enumerate((SYNTHETIC_FILLER, GREEN_RUPEE) + FILLER_PRIORITY)}
            capped, budget = Counter(), max_traps
            for name in sorted(+spare, key=lambda i: (rank.get(i, len(rank)), i)):
                take = min(budget, spare[name])
                if take > 0:
                    capped[name] = take
                    budget -= take
                if budget <= 0:
                    break
            spare = capped
        pool = add_fake_traps(pool, spare, options['fake_item_traps'])
    check_ages = {
        gid: check_collection_age(entry, logic, everything_state, vname(gid))
        for gid, entry in shuffled.items()
    }
    synthetic_filler_count = pool.count(SYNTHETIC_FILLER)
    synthetic_pool_items = []
    if synthetic_filler_count:
        pool_rng = DetRandom(hashlib.sha256((seed_key + '\0synthetic-filler-pool-v1').encode()).digest())
        age_Pool = [check_ages[g] for g in sorted(shuffled) if g not in castle_junk_set] or [None]
        ice_level = options.get('fake_item_traps', 'none')
        ice_on = ice_level != 'none'
        used_pool_traps = {i for i in pool if is_trap_item(i)}
        trap_locs_pool = {g for g in shuffled if g not in castle_junk_set
                          and shuffled[g]['form'] in ('chest', 'world') and shuffled[g]['source'] != 'song'}
        trap_cap = max(
            0,
            len(trap_locs_pool)
            - sum(1 for i in pool if is_trap_item(i))
            - sum(1 for i in progression if all(g in trap_locs_pool for g in logic_locations if allowed(i, g))),
        )
        extra_traps_rolled = 0
        resolved_pool = []
        for item in pool:
            if item != SYNTHETIC_FILLER:
                resolved_pool.append(item)
                continue
            allow_trap_here = ice_on and extra_traps_rolled < trap_cap
            sampled_age = pool_rng.choice(age_Pool)
            rolled = roll_synthetic_filler_item(
                pool_rng,
                ice_traps_enabled=allow_trap_here,
                age=sampled_age,
                form='world',
                next_trap_fn=lambda r: next_extra_trap(r, used_pool_traps, ice_level),
            )
            if is_trap_item(rolled):
                extra_traps_rolled += 1
            synthetic_pool_items.append(rolled)
            resolved_pool.append(rolled)
        if options.get('multi_piece_forging') and not standalone_forging:
            upgraded_syn = _upgrade_forging_rupees(synthetic_pool_items, options, seed_key + '\0syn')
            it_up = iter(upgraded_syn)
            resolved_pool = [next(it_up) if orig == SYNTHETIC_FILLER else cur
                             for orig, cur in zip(pool, resolved_pool)]
            synthetic_pool_items = list(upgraded_syn)
        pool = resolved_pool
    start_actors = starting_actors(start_items)

    # OoTR/AP vanilla-key compensation: with vanilla Fire Temple keys the logic
    # starts with one extra key (the vanilla layout expects the hammer door order).
    starting = Counter(removed_keys) + Counter(start_items)
    if ('Small Key (Fire Temple)' not in key_dungeons and 'Small Key (Fire Temple)' not in ring_keys
            and 'Small Key (Fire Temple)' not in removed_keys):
        starting['Small Key (Fire Temple)'] += 1

    def sweep(placed, counts=None, before_adult=False):
        placements = dict(base)
        for gid in logic_locations:
            placements.setdefault(vname(gid), None)
        for gid, item in placed.items():
            if vname(gid) in logic.virtual:
                placements[vname(gid)] = item
        inventory = Counter(counts or {}) + starting
        if before_adult:
            # Prove a child route from actual pickups, never from a first trip
            # through the pedestal (or an assumed Time Travel item).
            placements = {loc: None if item == 'Time Travel' else item
                          for loc, item in placements.items()}
            inventory.pop('Time Travel', None)
        state = logic.new_state(inventory)
        return _sweep_with_requirements(logic, placements, state)

    pruned_elig = None
    witness_elig = None
    has_world_chests = bool(groups) and len(unmatched_ap) < 100
    if forced is None and (has_world_chests or not options['shuffle_chests']):
        prog_counts = Counter(progression)
        combined_logic_counts = prog_counts + forced_rd_in_logic
        if has_world_chests:
            max_state, max_collected, _ = sweep({}, prog_counts)
            reachable_logic = [g for g in logic_locations if vname(g) in max_collected]
            if (not max_state.has('Triforce')
                    or (options['accessibility'] == 'full' and len(reachable_logic) < len(logic_locations))):
                raise FillError(
                    f'{len(progression)} progression items for {len(reachable_logic)} chests in logic: '
                    'enable zone matching or reduce the options.'
                )
        else:
            reachable_logic = list(logic_locations)
        elig_all = {
            item: frozenset(g for g in reachable_logic if allowed(item, g))
            for item in combined_logic_counts
        }
        pruned_elig_all = _check_bipartite_sets(
            combined_logic_counts, elig_all, reachable_logic, 'progression items', 'chests in logic'
        )
        if prog_counts:
            pruned_elig = {k: pruned_elig_all[k] for k in prog_counts}
        if has_world_chests and prog_counts:
            witness_elig = {}
            for item, cnt in prog_counts.items():
                _, wo_collected, _ = sweep({}, prog_counts - Counter({item: cnt}))
                wit = frozenset(g for g in pruned_elig[item] if vname(g) in wo_collected)
                if not wit:
                    raise FillError(f'{cnt} progression items for 0 chests in logic ({item}): '
                                    'enable zone matching or reduce the options.')
                witness_elig[item] = wit
            _check_bipartite_sets(
                Counter({item: 1 for item in prog_counts}), witness_elig, reachable_logic,
                'progression items', 'chests in logic',
            )
            held_fp = Counter()
            while True:
                st_fp, col_fp, _ = sweep({}, held_fp)
                nxt_fp = Counter()
                for item, cnt in prog_counts.items():
                    avail_fp = min(cnt, sum(1 for g in pruned_elig[item] if vname(g) in col_fp))
                    if avail_fp > 0:
                        nxt_fp[item] = avail_fp
                if nxt_fp == held_fp:
                    break
                held_fp = nxt_fp
            fp_logic = [g for g in logic_locations if vname(g) in col_fp]
            if (not st_fp.has('Triforce') or any(not st_fp.has(s) for s in souls['items'])
                    or (options['accessibility'] == 'full' and len(fp_logic) < len(logic_locations))):
                raise FillError(f'{len(progression)} progression items for {len(fp_logic)} chests in logic: '
                                'enable zone matching or reduce the options.')
        constrained_non_prog = [i for i in pool if i not in relevant and (i in restricted_dungeon or is_trap_item(i))]
        if constrained_non_prog:
            all_shuf = list(shuffled)
            c_counts = prog_counts + Counter(constrained_non_prog)
            c_elig = {item: frozenset(g for g in all_shuf if allowed(item, g)) for item in c_counts}
            _check_bipartite_sets(c_counts, c_elig, all_shuf, 'progression items', 'chests in logic')
        if has_world_chests and progression and not settings['open_door_of_time'] and settings['starting_age'] == 'child':
            stones = {'song': (), 'vanilla': ('Goron Ruby', 'Zora Sapphire'),
                      'all': ('Kokiri Emerald', 'Goron Ruby', 'Zora Sapphire')}[settings['door_of_time_requirement']]
            door_goal = ('Ocarina', 'Song of Time') + stones
            st_ba, col_ba, _ = sweep({}, prog_counts, before_adult=True)
            child_locs = [g for g in logic_locations if vname(g) in col_ba]
            if any(not st_ba.has(req) for req in door_goal):
                raise FillError(f'{len(progression)} progression items for {len(child_locs)} chests in logic: '
                                'enable zone matching or reduce the options.')
            if len(child_locs) < len(progression):
                mandatory = {}
                for item, cnt in prog_counts.items():
                    st_wo, _, _ = sweep({}, prog_counts - Counter({item: cnt}), before_adult=True)
                    if any(not st_wo.has(req) for req in door_goal):
                        need = cnt
                        for k in range(1, cnt):
                            st_k, _, _ = sweep({}, prog_counts - Counter({item: cnt - k}), before_adult=True)
                            if all(st_k.has(req) for req in door_goal):
                                need = k
                                break
                        mandatory[item] = need
                mand_counter = Counter(mandatory)
                mand_total = sum(mand_counter.values())
                if mand_total > len(child_locs):
                    raise FillError(f'{mand_total} progression items for {len(child_locs)} chests in logic: '
                                    'enable zone matching or reduce the options.')
                child_elig = {item: frozenset(g for g in child_locs if allowed(item, g)) for item in mand_counter}
                _check_bipartite_sets(mand_counter, child_elig, child_locs, 'progression items', 'chests in logic')
                if mand_total >= len(child_locs) - 4:
                    st_m, col_m, _ = sweep({}, mand_counter, before_adult=True)
                    m_locs = sum(1 for g in child_locs if vname(g) in col_m)
                    if not all(st_m.has(req) for req in door_goal) or mand_total > m_locs:
                        if mand_total + 1 > len(child_locs):
                            raise FillError(
                                f'{mand_total + 1} progression items for {len(child_locs)} chests in logic: '
                                'enable zone matching or reduce the options.'
                            )
                        if mand_total + 2 > len(child_locs):
                            rem_pool = prog_counts - mand_counter
                            ok_one = False
                            for extra_item in rem_pool:
                                st_x, col_x, _ = sweep({}, mand_counter + Counter({extra_item: 1}), before_adult=True)
                                if all(st_x.has(req) for req in door_goal):
                                    if sum(1 for g in child_locs if vname(g) in col_x) >= mand_total + 1:
                                        ok_one = True
                                        break
                            if not ok_one:
                                raise FillError(
                                    f'{mand_total + 2} progression items for {len(child_locs)} chests in logic: '
                                    'enable zone matching or reduce the options.'
                                )

    return FillContext(
        data=data, options=options, settings=settings, logic=logic, matches=matches, shuffled=shuffled,
        pool=pool, relevant=relevant, progression=progression, logic_locations=logic_locations,
        restricted_dungeon=restricted_dungeon, allowed=allowed, sweep=sweep, base=base, souls=souls,
        unmatched_ap=unmatched_ap, natives=natives, starting=starting, report=report,
        start_items=start_items, start_actors=start_actors, castle_junk=castle_junk,
        is_key=is_key, is_mapcompass=is_mapcompass, _pruned_elig=pruned_elig, _witness_elig=witness_elig,
        _synthetic_filler_count=synthetic_filler_count, _synthetic_pool_items=tuple(synthetic_pool_items),
        _check_ages=check_ages)


def _forward_bootstrap_fill(c, placed, rng, elig, witness_sets, trap_locs, total_traps):
    """Constructive forward bootstrap fallback for tight multi-item bottleneck seeds."""
    unplaced = Counter(c.progression)
    raw_reqs = list(c.logic.extra_exit_requirements.values()) + list(c.logic.extra_location_requirements.values())
    bundles = [tuple(sorted(i for i in reqs if i in unplaced)) for reqs in raw_reqs]
    bundles = [b for b in bundles if 1 < len(b) <= 8]
    bundles.extend([
        ('Ocarina', 'Song of Time'),
        ('Ocarina', 'Zeldas Lullaby'),
        ('Soul (Beamos)', 'Soul (Lizalfos)', 'Soul (Dodongo)'),
        ('Kokiri Emerald', 'Goron Ruby', 'Zora Sapphire'),
        ('Goron Ruby', 'Zora Sapphire'),
        ('Shadow Medallion', 'Spirit Medallion'),
        ('Forest Medallion', 'Fire Medallion', 'Water Medallion'),
        ('Progressive Hookshot', 'Progressive Hookshot'),
        ('Progressive Strength Upgrade', 'Progressive Strength Upgrade'),
        ('Progressive Strength Upgrade', 'Progressive Strength Upgrade', 'Progressive Strength Upgrade'),
        ('Progressive Scale', 'Progressive Scale'),
    ])
    from oot_rando.catalog.forging import active_recipes
    for recipe in active_recipes(c.options):
        bundles.append(tuple(sorted(recipe.components)))
    bundles = sorted({b for b in bundles if all(i in unplaced for i in b)}, key=lambda b: (len(b), b))

    while sum(unplaced.values()) > 0:
        st, col, _ = c.sweep(placed)
        free_reach = [g for g in c.logic_locations if g not in placed and vname(g) in col]
        if not free_reach:
            return False
        cur_reach_cnt = sum(1 for g in c.logic_locations if vname(g) in col)
        cur_tl_cnt = sum(1 for g in c.logic_locations if g in trap_locs and vname(g) in col)
        free_tl = sum(1 for g in trap_locs if g not in placed)
        rem_tl_only = sum(cnt for it, cnt in unplaced.items() if elig[it] <= trap_locs)

        if cur_reach_cnt == len(c.logic_locations):
            by_t = defaultdict(list)
            for it in (+unplaced).elements():
                by_t[(0 if it in c.restricted_dungeon else 1, len(elig[it]))].append(it)
            for tk in sorted(by_t):
                for it in rng.shuffle(by_t[tk]):
                    free_now = [g for g in c.logic_locations if g not in placed and vname(g) in col]
                    free_tl = sum(1 for g in trap_locs if g not in placed)
                    rem_tl_only = sum(cnt for x, cnt in unplaced.items() if elig[x] <= trap_locs)
                    valid = [g for g in free_now if g in elig[it]]
                    if not (elig[it] <= trap_locs) and free_tl <= total_traps + rem_tl_only:
                        non_tl = [g for g in valid if g not in trap_locs]
                        if non_tl:
                            valid = non_tl
                    if not valid:
                        return False
                    placed[rng.choice(valid)] = it
                    unplaced[it] -= 1
            return True

        def pick_slot(item, pool_slots, forbid_tl_for_non_tl=False):
            valid = [g for g in pool_slots if g in elig[item]]
            if not valid:
                return None
            if not (elig[item] <= trap_locs):
                non_tl = [g for g in valid if g not in trap_locs]
                if non_tl and (rem_tl_only > 0 or (total_traps and free_tl <= total_traps + rem_tl_only)):
                    return rng.choice(non_tl)
                if forbid_tl_for_non_tl and rem_tl_only > 0:
                    return None
            return rng.choice(valid)

        best_loc = []
        best_reg = []
        base_reg_ev = (len(st.reached['child']) + len(st.reached['adult'])
                       + sum(1 for k, v in st.counts.items() if v > 0))
        for item in rng.shuffle([i for i, cnt in unplaced.items() if cnt > 0]):
            g_try = pick_slot(item, free_reach, forbid_tl_for_non_tl=False)
            if g_try is None:
                continue
            st2, col2, _ = c.sweep(placed, Counter({item: 1}))
            g_loc = sum(1 for g in c.logic_locations if vname(g) in col2) - cur_reach_cnt
            g_tl = sum(1 for g in c.logic_locations if g in trap_locs and vname(g) in col2) - cur_tl_cnt
            effective_ok = (g_tl > 0) if (g_try in trap_locs and rem_tl_only > 0) else (g_loc > 0)
            if effective_ok:
                uses_tl = 1 if (g_try in trap_locs and not (elig[item] <= trap_locs) and rem_tl_only > 0) else 0
                best_loc.append((-uses_tl, g_tl, g_loc, item, g_try))
            else:
                g_reg = ((len(st2.reached['child']) + len(st2.reached['adult'])
                          + sum(1 for k, v in st2.counts.items() if v > 0))
                         - base_reg_ev - (1 if not st.has(item) else 0))
                if g_loc > 0 or g_reg > 0:
                    g_safe = pick_slot(item, free_reach, forbid_tl_for_non_tl=True)
                    if g_safe is not None:
                        best_reg.append((g_loc, g_reg, item, g_safe))

        if best_loc:
            best_loc.sort(reverse=True)
            chosen_item, chosen_g = best_loc[0][3], best_loc[0][4]
            placed[chosen_g] = chosen_item
            unplaced[chosen_item] -= 1
            continue

        bundle_placed = False
        for b in rng.shuffle(bundles):
            need_cnt = Counter(b) - Counter({i: st.count(i) for i in set(b)})
            needed = list((+need_cnt).elements())
            if (not needed or any(unplaced[i] < need_cnt[i] for i in need_cnt)
                    or len(needed) > len(free_reach)):
                continue
            temp_slots = list(free_reach)
            assign = {}
            ok_b = True
            for it in sorted(needed, key=lambda x: len(elig[x])):
                g_it = pick_slot(it, temp_slots, forbid_tl_for_non_tl=False)
                if g_it is None:
                    ok_b = False
                    break
                assign[g_it] = it
                temp_slots.remove(g_it)
            if not ok_b:
                continue
            _, col_next, _ = c.sweep(placed, need_cnt)
            gain = sum(1 for g in c.logic_locations if vname(g) in col_next) - cur_reach_cnt
            tl_spent = sum(1 for g_it in assign if g_it in trap_locs)
            tl_gain = sum(1 for g in c.logic_locations if g in trap_locs and vname(g) in col_next) - cur_tl_cnt
            if gain > 0 and (tl_spent == 0 or tl_gain >= tl_spent or rem_tl_only == 0):
                for g_it, it in assign.items():
                    placed[g_it] = it
                    unplaced[it] -= 1
                bundle_placed = True
                break
        if bundle_placed:
            continue

        if best_reg:
            best_reg.sort(reverse=True)
            _, _, chosen_item, chosen_g = best_reg[0]
            placed[chosen_g] = chosen_item
            unplaced[chosen_item] -= 1
            continue

        fit_safe = rng.shuffle([i for i, cnt in unplaced.items()
                                if cnt > 0 and pick_slot(i, free_reach, forbid_tl_for_non_tl=True) is not None])
        if fit_safe:
            fit_safe.sort(key=lambda i: (0 if i in c.restricted_dungeon else 1, len(witness_sets[i]), len(elig[i])))
            chosen_item = fit_safe[0]
            placed[pick_slot(chosen_item, free_reach, forbid_tl_for_non_tl=True)] = chosen_item
            unplaced[chosen_item] -= 1
            continue
        fit_any = rng.shuffle([i for i, cnt in unplaced.items()
                               if cnt > 0 and pick_slot(i, free_reach, forbid_tl_for_non_tl=False) is not None])
        if not fit_any:
            return False
        fit_any.sort(key=lambda i: (0 if i in c.restricted_dungeon else 1, len(witness_sets[i]), len(elig[i])))
        chosen_item = fit_any[0]
        placed[pick_slot(chosen_item, free_reach, forbid_tl_for_non_tl=False)] = chosen_item
        unplaced[chosen_item] -= 1
    return True


def plan(data, options, groups, enemies, seed_key, open_forest=True, progress=None, forced=None, extra=None,
         substitute=None, npcs=None):
    """Return the complete placement plan. Raises if no beatable seed is found.

    With ``forced`` (group id → item), no fill is done: the given placements are
    swept from scratch and the sphere of every chest is returned (``replay``).

    ``substitute(item, accept=...)`` may exchange a filler item once placed (Rupee
    Mania); the beatability check below sees the result.
    """
    c = prepare(data, options, groups, enemies, seed_key, open_forest, progress, forced, extra, npcs=npcs)
    options, logic, matches, shuffled, pool = c.options, c.logic, c.matches, c.shuffled, c.pool
    relevant, progression, logic_locations = c.relevant, c.progression, c.logic_locations
    restricted_dungeon, allowed, sweep, base, souls = c.restricted_dungeon, c.allowed, c.sweep, c.base, c.souls
    unmatched_ap, report = c.unmatched_ap, c.report
    rng = DetRandom(hashlib.sha256((seed_key + '\0full-fill-v1').encode()).digest())
    if forced is not None:
        state, collected, spheres = sweep(forced)
        child_missing = child_door_missing(c, forced)
        soul_missing = sorted(item for item in souls['items'] if not state.has(item))
        sphere_of = {loc[len('Remake|'):]: index for index, sphere in enumerate(spheres)
                     for loc in sphere if loc.startswith('Remake|')}
        return {'beatable': state.has('Triforce') and not child_missing and not soul_missing,
                'before_adult_missing': child_missing, 'spheres': sphere_of, 'sphere_count': len(spheres),
                'unreachable_souls': soul_missing, 'souls': souls,
                'unreachable': sorted(g for g in logic_locations if vname(g) not in collected),
                'progressive': progressive_plan(forced, c.natives),
                # Read by verify: the chests left in place get their opening flag too.
                'matches': c.matches,
                'required_trials': list(logic.settings.get('required_trials', TRIALS))}

    elig_sets = c._pruned_elig or {
        item: frozenset(g for g in logic_locations if allowed(item, g)) for item in set(progression)
    }
    witness_sets = c._witness_elig or elig_sets
    max_elig = len(logic_locations)
    hardness = options.get('fill_hardness', 'easy')
    impact = requires = major = None
    if hardness in FILL_HARDNESS:
        impact, requires, goal = gating_profile(progression, logic_locations, sweep)
        major, impact = major_items(impact, goal)
    castle_junk_set = set(c.castle_junk)
    trap_locs = frozenset(
        g for g in shuffled
        if g not in castle_junk_set and shuffled[g]['form'] in ('chest', 'world') and shuffled[g]['source'] != 'song'
    )
    total_traps = sum(
        1 for i in (Counter(pool) - Counter(c._synthetic_pool_items)).elements()
        if i not in relevant and is_trap_item(i)
    )
    _, base_collected, _ = sweep({})
    prog_item_set = logic.referenced | set(souls['items']) | set(logic.bundles)
    solver_failures = 0
    valid_seen = 0
    best_valid = None

    last_error = 'no attempt'
    for attempt in range(MAX_ATTEMPTS):
        st, wave_cap, max_cands, raw_target = _resolve_pacing_steering(
            options, len(progression), valid_seen
        )
        placed = {gid: CASTLE_JUNK for gid in c.castle_junk}
        failed = False
        syn_pool_counter = Counter(c._synthetic_pool_items)
        rest_counter = Counter(i for i in pool if i not in relevant) - syn_pool_counter
        rest_counter[CASTLE_JUNK] -= len(c.castle_junk)
        rest = list((+rest_counter).elements())
        # Dungeon-bound items outside the logic (maps, compasses) first, in
        # chests the logic cannot use (or deep chests) whenever possible.
        for item in rng.shuffle([i for i in rest if i in restricted_dungeon]):
            free = [g for g in shuffled if g not in placed and allowed(item, g)]
            junk_free = [g for g in free if vname(g) not in logic.virtual]
            deep_free = [g for g in free if vname(g) not in base_collected]
            if not free:
                failed, last_error = True, f'no free dungeon chest for {item}'
                break
            placed[rng.choice(junk_free or deep_free or free)] = item
            rest_counter[item] -= 1
        if failed:
            solver_failures += 1
            continue
        if impact is not None:
            # Place tightly restricted items before unrestricted high-impact items,
            # tightest eligibility first, so wide dungeon items or unrestricted items
            # cannot starve narrow pools (e.g. dungeon boss rewards or shuffled songs).
            tight_cutoff = max(24, max_elig // 4)
            tier0_buckets = defaultdict(list)
            tier1_buckets = defaultdict(list)
            unrestricted = []
            for item in progression:
                e_len = len(elig_sets[item])
                if item in restricted_dungeon:
                    tier0_buckets[e_len // 4].append(item)
                elif e_len <= tight_cutoff:
                    tier1_buckets[e_len // 8].append(item)
                else:
                    unrestricted.append(item)
            ordered = []
            for bkey in sorted(tier0_buckets):
                ordered.extend(rng.shuffle(tier0_buckets[bkey]))
            for bkey in sorted(tier1_buckets):
                ordered.extend(rng.shuffle(tier1_buckets[bkey]))
            unrestricted = rng.shuffle(unrestricted)
            # The unrestricted items the world depends on most go first: placed first,
            # they see the widest choice and end up the deepest. The noise keeps the
            # order random.
            noisy = [impact.get(item, 0) * (500 + rng.below(1000)) for item in unrestricted]
            body = sorted(range(len(unrestricted)), key=lambda index: -noisy[index])
            ordered.extend(unrestricted[index] for index in body)
            todo = deque(ordered)
            remaining = Counter(todo)
            swaps = 0
            max_swaps = max(60, len(progression))
            last_evicted_gid = None
            exponent, free_level = FILL_HARDNESS[hardness]
            while todo:
                item = todo.popleft()
                remaining[item] -= 1
                state, collected, _ = sweep(placed, +remaining)
                options_here = [g for g in logic_locations if g not in placed and g in elig_sets[item]
                                and vname(g) in collected]
                if total_traps and options_here and not (elig_sets[item] <= trap_locs):
                    free_tl = sum(1 for g in trap_locs if g not in placed)
                    rem_tl_only = sum(cnt for it, cnt in remaining.items() if elig_sets[it] <= trap_locs)
                    if free_tl <= total_traps + rem_tl_only:
                        non_trap = [g for g in options_here if g not in trap_locs]
                        if non_trap:
                            options_here = non_trap
                if not options_here:
                    if swaps < max_swaps:
                        cands = rng.shuffle([
                            g for g in logic_locations
                            if g in placed and g not in castle_junk_set and g != last_evicted_gid
                            and placed[g] in relevant and placed[g] != item
                            and g in elig_sets[item] and vname(g) in collected
                        ])
                        cands.sort(key=lambda g: -len(witness_sets.get(placed[g], ())))
                        augmented = False
                        for g_swap in cands[:6]:
                            evicted = placed[g_swap]
                            placed[g_swap] = item
                            _, col2, _ = sweep(placed, +remaining)
                            oh_ev = [g2 for g2 in logic_locations if g2 not in placed and g2 in elig_sets[evicted]
                                     and vname(g2) in col2]
                            if oh_ev:
                                placed[rng.choice(oh_ev)] = evicted
                                swaps += 1
                                last_evicted_gid = g_swap
                                augmented = True
                                break
                            placed[g_swap] = evicted
                        if augmented:
                            continue
                        if not cands:
                            reloc = rng.shuffle([
                                g for g in logic_locations
                                if g in placed and g not in castle_junk_set and g != last_evicted_gid
                                and placed[g] in relevant and vname(g) not in collected
                            ])
                            reloc.sort(key=lambda g: len(witness_sets.get(placed[g], ())))
                            if reloc:
                                g_rel = reloc[0]
                                ev = placed.pop(g_rel)
                                remaining[item] += 1
                                remaining[ev] += 1
                                todo.appendleft(ev)
                                todo.append(item)
                                last_evicted_gid = g_rel
                                swaps += 1
                                continue
                        if cands:
                            g_swap = rng.choice(cands[:4])
                            evicted = placed[g_swap]
                            placed[g_swap] = item
                            remaining[evicted] += 1
                            todo.append(evicted)
                            last_evicted_gid = g_swap
                            swaps += 1
                            continue
                    failed, last_error = True, f'no reachable chest for {item}'
                    break
                if attempt % 4 != 3 and swaps == 0 and sum(remaining.values()):
                    _, early, _ = sweep(placed)
                    deep = [g for g in options_here if vname(g) not in early]
                    if deep:
                        options_here = deep
                if item in major and swaps == 0:
                    # Major items stay out of the shallow locations whenever the logic allows it.
                    options_here = [g for g in options_here if requires[g] > free_level] or options_here
                placed[rng.weighted(options_here, [(1 + requires[g]) ** exponent for g in options_here])] = item
            if failed:
                solver_failures += 1
                continue
        elif best_valid is None and attempt % 4 == 3 and progression:
            if not _forward_bootstrap_fill(c, placed, rng, elig_sets, witness_sets, trap_locs, total_traps):
                last_error = 'no forward bootstrap placement'
                solver_failures += 1
                continue
        else:
            sign = -1 if attempt % 2 == 1 else 1
            flat_witness = False
            if st is not None:
                wm = int(getattr(st, 'witness_mode', 0))
                if wm == 1:
                    sign = 1
                elif wm == 2:
                    sign = -1
                elif wm == 3:
                    flat_witness = True
            by_bucket = defaultdict(list)
            for item in progression:
                e_len = len(elig_sets[item])
                w_len = len(witness_sets[item])
                if flat_witness:
                    b = (0, e_len // 4, 0) if item in restricted_dungeon else (1, 0, 0)
                elif item in restricted_dungeon:
                    b = (0, e_len // 4, sign * (w_len // 2))
                elif e_len < max_elig - 2:
                    b = (1, e_len // 8, sign * (w_len // 6))
                else:
                    b = (2, sign * (w_len // 8), 0)
                by_bucket[b].append(item)
            todo = deque()
            for bkey in sorted(by_bucket):
                todo.extend(rng.shuffle(by_bucket[bkey]))

            remaining = Counter(todo)
            swaps = 0
            max_swaps = max(60, len(progression))
            last_evicted_gid = None

            while todo:
                item = todo.popleft()
                remaining[item] -= 1
                state, collected, spheres_rem = sweep(placed, +remaining)
                options_here = [g for g in logic_locations if g not in placed and g in elig_sets[item]
                                and vname(g) in collected]
                if total_traps and options_here and not (elig_sets[item] <= trap_locs):
                    free_tl = sum(1 for g in trap_locs if g not in placed)
                    rem_tl_only = sum(cnt for it, cnt in remaining.items() if elig_sets[it] <= trap_locs)
                    if free_tl <= total_traps + rem_tl_only:
                        non_trap = [g for g in options_here if g not in trap_locs]
                        if non_trap:
                            options_here = non_trap
                if not options_here:
                    if swaps < max_swaps:
                        cands = rng.shuffle([
                            g for g in logic_locations
                            if g in placed and g not in castle_junk_set and g != last_evicted_gid
                            and placed[g] in relevant and placed[g] != item
                            and g in elig_sets[item] and vname(g) in collected
                        ])
                        cands.sort(key=lambda g: -len(witness_sets.get(placed[g], ())))
                        augmented = False
                        for g_swap in cands[:6]:
                            evicted = placed[g_swap]
                            placed[g_swap] = item
                            _, col2, _ = sweep(placed, +remaining)
                            oh_ev = [g2 for g2 in logic_locations if g2 not in placed and g2 in elig_sets[evicted]
                                     and vname(g2) in col2]
                            if oh_ev:
                                placed[rng.choice(oh_ev)] = evicted
                                swaps += 1
                                last_evicted_gid = g_swap
                                augmented = True
                                break
                            placed[g_swap] = evicted
                        if augmented:
                            continue
                        if not cands:
                            reloc = rng.shuffle([
                                g for g in logic_locations
                                if g in placed and g not in castle_junk_set and g != last_evicted_gid
                                and placed[g] in relevant and vname(g) not in collected
                            ])
                            reloc.sort(key=lambda g: len(witness_sets.get(placed[g], ())))
                            if reloc:
                                g_rel = reloc[0]
                                ev = placed.pop(g_rel)
                                remaining[item] += 1
                                remaining[ev] += 1
                                todo.appendleft(ev)
                                todo.append(item)
                                last_evicted_gid = g_rel
                                swaps += 1
                                continue
                        if cands:
                            g_swap = rng.choice(cands[:4])
                            evicted = placed[g_swap]
                            placed[g_swap] = item
                            remaining[evicted] += 1
                            todo.append(evicted)
                            last_evicted_gid = g_swap
                            swaps += 1
                            continue
                    failed, last_error = True, f'no reachable chest for {item}'
                    break
                # Keep early chests for the last items: prefer chests that need
                # some of the still unplaced items, unless swaps have occurred.
                if st is None:
                    if sum(remaining.values()) and swaps == 0:
                        _, early, _ = sweep(placed)
                        deep = [g for g in options_here if vname(g) not in early]
                        if deep:
                            options_here = deep
                elif swaps == 0 and len(options_here) > 1:
                    s0_cap = int(getattr(st, 'sphere0_prog_cap', 0))
                    if s0_cap > 0 and sum(remaining.values()) > 0:
                        s0_used = sum(
                            1 for g0, it0 in placed.items()
                            if g0 not in castle_junk_set and it0 in relevant and vname(g0) in base_collected
                        )
                        if s0_used >= s0_cap:
                            non_s0 = [g for g in options_here if vname(g) not in base_collected]
                            if non_s0:
                                options_here = non_s0
                    bias = int(getattr(st, 'deep_bias_pct', 100))
                    if len(options_here) > 1 and (bias >= 100 or (bias > 0 and rng.below(100) < bias)):
                        rm = int(getattr(st, 'routing_mode', 0))
                        sp_map = {loc: idx for idx, sp_set in enumerate(spheres_rem) for loc in sp_set}
                        if rm == 1:
                            s0_free = sum(1 for g0 in logic_locations if g0 not in placed and vname(g0) in base_collected)
                            cand_pool = [g for g in options_here if s0_free > 6 or vname(g) not in base_collected] or options_here
                            min_sp = min((sp_map.get(vname(g), 999) for g in cand_pool), default=999)
                            flat_c = [g for g in cand_pool if sp_map.get(vname(g), 999) <= min_sp + 1]
                            if flat_c:
                                options_here = flat_c
                        elif rm == 2:
                            if sum(remaining.values()):
                                _, early, _ = sweep(placed)
                                deep = [g for g in options_here if vname(g) not in early]
                                if deep:
                                    options_here = deep
                            max_sp = max((sp_map.get(vname(g), 0) for g in options_here), default=0)
                            tip_c = [g for g in options_here if sp_map.get(vname(g), 0) >= max(0, max_sp - 1)]
                            if tip_c:
                                options_here = tip_c
                        elif sum(remaining.values()):
                            _, early, _ = sweep(placed)
                            deep = [g for g in options_here if vname(g) not in early]
                            if deep:
                                options_here = deep
                placed[rng.choice(options_here)] = item
            if failed:
                solver_failures += 1
                continue

        # Fake item traps (chests and ground checks, item_forms.can_take): placed
        # after progression across all remaining allowed spots so they are not
        # concentrated in non-logic chests while still avoiding NPC gifts and shops.
        for item in rng.shuffle([i for i in rest if is_trap_item(i)]):
            free = [g for g in shuffled if g not in placed and allowed(item, g)]
            if not free:
                failed, last_error = True, f'no free trap spot for {item}'
                break
            placed[rng.choice(free)] = item
            rest_counter[item] -= 1
        if failed:
            solver_failures += 1
            continue
        free_list = rng.shuffle([g for g in shuffled if g not in placed])
        vanilla_filler = rng.shuffle(sorted((+rest_counter).elements()))
        syn_count = c._synthetic_filler_count
        if len(free_list) != len(vanilla_filler) + syn_count:
            raise FillError('Item and chest counts do not match.')
        rem_free = list(free_list)
        check_ages = c._check_ages or {}
        if vanilla_filler:
            def _gold_rupee_slot_ok(g):
                return check_ages.get(g) == 'adult' or source_age(shuffled[g]['variants']) == 'adult'

            has_shops = any(shuffled[g]['form'] == 'shop' for g in rem_free)
            gold_f = [i for i in vanilla_filler if i == 'Rupees (200)']
            other_f = [i for i in vanilla_filler if i != 'Rupees (200)']
            # Gate Gold Rupees (200r) to Adult-era checks whenever Adult filler slots exist.
            for item in gold_f:
                valid_g = [g for g in rem_free if allowed(item, g) and _gold_rupee_slot_ok(g)]
                if not valid_g:
                    valid_g = [g for g in rem_free if allowed(item, g) and check_ages.get(g) != 'child']
                if not valid_g:
                    valid_g = [g for g in rem_free if allowed(item, g)]
                pick = valid_g[0] if valid_g else rem_free[0]
                placed[pick] = item
                rem_free.remove(pick)
            if has_shops:
                constrained_f = [i for i in other_f if not all(allowed(i, g) for g in rem_free)]
                universal_f = [i for i in other_f if all(allowed(i, g) for g in rem_free)]
                for item in constrained_f:
                    valid_g = [g for g in rem_free if allowed(item, g)]
                    pick = valid_g[0] if valid_g else rem_free[0]
                    placed[pick] = item
                    rem_free.remove(pick)
                for item in universal_f:
                    pick = rem_free.pop(0)
                    placed[pick] = item
            else:
                for item in other_f:
                    pick = rem_free.pop(0)
                    placed[pick] = item
        if rem_free:
            filler_rng = DetRandom(
                hashlib.sha256((seed_key + f'\0synthetic-filler-v1\0{attempt}').encode()).digest()
            )
            ice_level = options.get('fake_item_traps', 'none')
            ice_on = ice_level != 'none'
            used_traps = {i for i in placed.values() if is_trap_item(i)}
            check_ages = c._check_ages or {}
            # Step 1: 1 in 20 chance of extra Ice Trap per synthetic filler slot when enabled.
            trap_flags = [ice_on and filler_rng.below(20) == 0 for _ in rem_free]
            if any(trap_flags):
                non_trap_cap_indices = [
                    idx for idx, g in enumerate(rem_free)
                    if not trap_flags[idx] and g in trap_locs
                ]
                filler_rng.shuffle(non_trap_cap_indices)
                for idx, g in enumerate(rem_free):
                    if trap_flags[idx] and g not in trap_locs:
                        if non_trap_cap_indices:
                            swap_idx = non_trap_cap_indices.pop()
                            trap_flags[idx] = False
                            trap_flags[swap_idx] = True
                        else:
                            trap_flags[idx] = False
            syn_items = []
            for idx, g in enumerate(rem_free):
                if trap_flags[idx]:
                    syn_items.append(next_extra_trap(filler_rng, used_traps, ice_level))
                else:
                    syn_items.append(
                        roll_synthetic_filler_item(
                            filler_rng,
                            ice_traps_enabled=False,
                            age=check_ages.get(g),
                            form=shuffled[g]['form'],
                        )
                    )
            if options.get('multi_piece_forging') and not rando_options.is_standalone_forging(options):
                syn_ages = [check_ages.get(g) for g in rem_free]
                syn_items = _upgrade_forging_rupees(
                    syn_items, options, seed_key + f'\0syn-{attempt}', slot_ages=syn_ages,
                )
            for g, item in zip(rem_free, syn_items):
                placed[g] = item
        if substitute is not None:
            # After the fill: the random draws, so other seeds, are unaffected. The
            # junk reserved for checks that never play stays.
            for gid in sorted(g for g in placed if g not in c.castle_junk):
                target = substitute(placed[gid], accept=lambda item: allowed(item, gid))
                if target is not None:
                    placed[gid] = target
        wanted = test_placements()
        if wanted:
            for line in apply_test_placements(placed, shuffled, wanted):
                report(line)
        # --- independent verification -----------------------------------------
        child_missing = child_door_missing(c, placed)
        if child_missing:
            last_error = 'Door of Time items unavailable before adulthood: ' + ', '.join(child_missing)
            solver_failures += 1
            continue
        state, collected, spheres = sweep(placed)
        if not state.has('Triforce'):
            last_error = 'victory not guaranteed'
            solver_failures += 1
            continue
        soul_missing = sorted(item for item in souls['items'] if not state.has(item))
        if soul_missing:
            last_error = 'Unreachable enemy souls: ' + ', '.join(soul_missing)
            solver_failures += 1
            continue
        if options['accessibility'] == 'full':
            missing = [g for g in logic_locations if vname(g) not in collected]
            if missing:
                last_error = f'{len(missing)} unreachable chests: ' + ', '.join(
                    str(shuffled[g]['ap'][:1]) for g in missing[:3])
                solver_failures += 1
                continue
        shuffled_waves = sum(
            1 for sphere in spheres
            if any(loc.startswith('Remake|') and placed.get(loc[7:]) in prog_item_set for loc in sphere)
        )
        valid_seen += 1
        rep_attempts = solver_failures + 1
        if raw_target > 0:
            score = (abs(len(spheres) - raw_target), shuffled_waves)
            satisfied = score[0] == 0 or valid_seen >= max_cands
        else:
            score = (shuffled_waves, len(spheres))
            satisfied = wave_cap is None or shuffled_waves <= wave_cap or valid_seen >= max_cands
        if best_valid is None or score < best_valid[0]:
            best_valid = (score, dict(placed), spheres, rep_attempts)
        if satisfied:
            break
    if best_valid is not None:
        _, best_placed, best_spheres, best_attempts = best_valid
        sphere_of = {loc: index for index, sphere in enumerate(best_spheres) for loc in sphere}
        report(f'Beatable seed found (attempt {best_attempts}, {len(best_spheres)} spheres).')
        result = _result(data, logic, options, matches, shuffled, best_placed, c.natives, sphere_of,
                         best_spheres, souls, unmatched_ap, best_attempts, base)
        result['starting'] = [{'item': item, 'actor': actor} for item, actor in zip(c.start_items, c.start_actors)]
        return result
    raise FillError('No beatable seed in ' + str(MAX_ATTEMPTS) + ' attempts (' + last_error
                    + '). Change the seed or the options.')


def child_door_missing(c, placed):
    """Required door items the child cannot collect without ever becoming adult.

    One ocarina suffices; spare copies may remain on adult maps. A real sweep
    also rules out child pickups whose dependencies require an adult visit.
    """
    if c.settings['open_door_of_time'] or c.settings['starting_age'] != 'child':
        return []
    stones = {'song': (), 'vanilla': ('Goron Ruby', 'Zora Sapphire'),
              'all': ('Kokiri Emerald', 'Goron Ruby', 'Zora Sapphire')}
    required = ('Ocarina', 'Song of Time') + stones[c.settings['door_of_time_requirement']]
    state, _, _ = c.sweep(placed, before_adult=True)
    return [item for item in required if not state.has(item)]


# Starting items that cannot be handed over silently at the end of the opening:
# dungeon items (generic actors, or a key count only applied at the next item get).
STARTING_UNSUPPORTED = ('Map (', 'Compass (', 'Small Key (', 'Boss Key (', 'Small Key Ring (', 'Remake: ')


def key_ring_folders(options, seed_key):
    """Dungeon folders whose small keys become a key ring."""
    if not options.get('shuffle_chests', True):
        return []
    folders = sorted(RING_DUNGEONS)
    mode = options['key_rings']
    if mode == 'all':
        return folders
    if mode == 'choose':
        return [f for f in folders if FOLDER_DUNGEON[f] in options['key_rings_list']]
    if mode == 'random':
        # Same draw in the Archipelago generation and in the application (same seed key).
        rng = DetRandom(hashlib.sha256((seed_key + '\0key-rings-v1').encode()).digest())
        chosen = [f for f in folders if rng.below(2)]
        return chosen or [rng.choice(folders)]
    return []


def required_trials(options, seed_key):
    """Ganon's Castle trials to complete (``ganon_trials``, ``trials``), in :data:`TRIALS` order.

    Skip: none. Set number: ``trials`` of them, drawn from the seed key. Random number: how many
    (0 to 6) is drawn too. Same draw in the Archipelago generation and in the application.
    """
    mode = options.get('ganon_trials', 'set')
    if mode == 'skip':
        return ()
    rng = DetRandom(hashlib.sha256((seed_key + '\0trials-v1').encode()).digest())
    count = rng.below(len(TRIALS) + 1) if mode == 'random' else options['trials']
    if count >= len(TRIALS):
        return TRIALS
    chosen = set(rng.shuffle(TRIALS)[:count])
    return tuple(t for t in TRIALS if t in chosen)


def covered_by_start_values(item, options):
    if item.startswith(('Map (', 'Compass (')):
        return options['shuffle_mapcompass'] == 'startwith'
    if item.startswith('Small Key ('):
        return options['shuffle_smallkeys'] == 'remove'
    if item.startswith('Boss Key (') and 'Ganons Castle' not in item:
        return options['shuffle_bosskeys'] == 'remove'
    return False


def starting_unsupported(item):
    return item.startswith(STARTING_UNSUPPORTED)


def starting_actors(starting):
    """Pouch actors of Archipelago starting items (AP names).

    Copies of a progressive family take its lowest levels; the copies found later
    give the next ones (``patching.progressive``).
    """
    bad = sorted({item for item in starting if starting_unsupported(item)})
    if bad:
        raise FillError('Starting items that cannot be given at the start of the game: ' + ', '.join(bad))
    actors, taken = [], Counter()
    for item in starting:
        if item in PROGRESSIVE:
            if taken[item] >= len(PROGRESSIVE[item]):
                raise FillError(f'Too many {item} (starting items included).')
            actors.append(PROGRESSIVE[item][taken[item]])
            taken[item] += 1
        else:
            actors.append(item_actor(item, None))
    return actors


def plan_assigned(data, options, groups, enemies, seed_key, assigned, open_forest=True, progress=None,
                  extra=None, labels=None, starting=(), npcs=None):
    """Plan with placements chosen elsewhere (Archipelago): gid → item, every shuffled gid.

    Items of other players are given as a stand-in by the caller. Victory is not
    required here: items may come from other worlds. ``starting``: Archipelago
    starting items (AP names), collected from the start; progressive copies among
    them take the lowest levels.
    """
    c = prepare(data, options, groups, enemies, seed_key, open_forest, progress, extra=extra, npcs=npcs)
    if set(assigned) != set(c.shuffled):
        extra_ids = sorted(set(assigned) - set(c.shuffled))[:3]
        missing = sorted(set(c.shuffled) - set(assigned))[:3]
        raise FillError('The Archipelago placements do not match this game and options '
                        f'(unknown: {extra_ids}, missing: {missing}).')
    for gid, item in assigned.items():
        if not c.allowed(item, gid):
            raise FillError(f'{item} cannot be placed at {gid}.')
    placed = dict(assigned)
    # Maps, compasses and keys of the "start with" / "removed" modes are written at
    # the start (key_adapter.start_dungeon_values), not handed over as pouch items.
    starting = [item for item in starting if not covered_by_start_values(item, c.options)]
    start_actors = starting_actors(starting)
    state, collected, spheres = c.sweep(placed, Counter(starting))
    sphere_of = {loc: index for index, sphere in enumerate(spheres) for loc in sphere}
    c.report(f'Archipelago placements applied ({len(spheres)} local spheres).')
    result = _result(data, c.logic, c.options, c.matches, c.shuffled, placed, c.natives, sphere_of, spheres,
                     c.souls, c.unmatched_ap, 0, c.base)
    for row in result['spoiler']:
        if labels and row['id'] in labels:
            row['item'] = labels[row['id']]
    result['starting'] = [{'item': item, 'actor': actor} for item, actor in zip(starting, start_actors)]
    return result


# Dungeon rewards (``shuffle_boss_rewards``): each stone and medallion's own dungeon ("Own
# Dungeon"); the Light Medallion's is the Temple of Time (its ``ToT`` locations).
REWARD_DUNGEON = {'Kokiri Emerald': 'Deku Tree', 'Goron Ruby': 'Dodongos Cavern', 'Zora Sapphire': 'Jabu Jabus Belly',
                  'Forest Medallion': 'Forest Temple', 'Fire Medallion': 'Fire Temple',
                  'Water Medallion': 'Water Temple', 'Shadow Medallion': 'Shadow Temple',
                  'Spirit Medallion': 'Spirit Temple', 'Light Medallion': 'Temple of Time'}
TEMPLE_OF_TIME_PREFIX = 'ToT '


def reward_rule(mode, shuffled, junk, folder_dungeon):
    """``allowed(item, gid)`` for the stones and medallions of the shuffled reward spots.

    A reward spot (source ``boss``: the bosses, Rauru) counts as inside its dungeon, Rauru's as the
    Temple of Time. ``reward``: rewards and reward spots only together; with an adult start Rauru's
    spot holds junk, his Light Medallion then goes anywhere but a reward spot.
    """
    spots = {g: e for g, e in shuffled.items() if e['source'] == 'boss'}
    rewards = {e['vanilla'] for e in spots.values()}
    if mode in ('vanilla', 'anywhere') or not rewards:
        return lambda item, gid: True
    in_play = {e['vanilla'] for g, e in spots.items() if g not in junk}
    home = {e['vanilla']: g for g, e in spots.items()}

    def temple_of_time(gid):
        return any(name.startswith(TEMPLE_OF_TIME_PREFIX) for name in shuffled[gid].get('ap', ()))

    tot_spots = [g for g in shuffled if g not in junk and temple_of_time(g)]

    def dungeon_of(gid):
        if gid in spots:   # a boss room, or Rauru (Temple of Time)
            vanilla = spots[gid]['vanilla']
            return REWARD_DUNGEON.get(vanilla) or folder_dungeon.get(gid)
        return 'Temple of Time' if temple_of_time(gid) else folder_dungeon.get(gid)

    def allowed(item, gid):
        if mode == 'reward':
            if item in in_play:
                return gid in spots
            return gid not in spots
        if item not in rewards:
            return True
        place = dungeon_of(gid)
        if mode == 'dungeon':
            if item == 'Light Medallion' and home.get(item) in junk and not tot_spots:
                return True   # adult start, no Temple of Time location shuffled: anywhere
            return place == REWARD_DUNGEON[item]
        if mode == 'any_dungeon':
            return place is not None and place != 'Temple of Time'
        if mode == 'overworld':
            return place is None or place == 'Temple of Time'
        return True
    return allowed


def _dungeon_name(folder):
    return FOLDER_DUNGEON.get(folder)


def _sweep_with_requirements(logic, placements, state):
    return logic.sweep(placements, state)


# Native sources that keep a fixed level once unshuffled: chests and freestanding
# items (their actor), and the gifts of STATIC_TIER_SOURCES. The other native sources
# of a family already give the level above the one Link holds.
FIXED_LEVEL_SOURCES = ('chest', 'freestanding')


# Purchases the logic accepts in any size (helpers.json: Nuts = Buy_Deku_Nut_5 or
# Buy_Deku_Nut_10, has_bombchus = any Bombchu pack...): one kept copy of the group is enough.
SHOP_EQUIVALENTS = (
    ('Buy Deku Nut', ('Buy Deku Nut (5)', 'Buy Deku Nut (10)')),
    ('Buy Bombchu', ('Buy Bombchu (5)', 'Buy Bombchu (10)', 'Buy Bombchu (20)')),
    ('Buy Bombs', ('Buy Bombs (5)', 'Buy Bombs (10)', 'Buy Bombs (20)', 'Buy Bombs (30)')),
    ('Buy Arrows', ('Buy Arrows (10)', 'Buy Arrows (30)', 'Buy Arrows (50)')),
)
SHOP_PURCHASE = {item: group for group, items in SHOP_EQUIVALENTS for item in items}


def shop_purchase(item):
    """What a shop slot's purchase counts as for the keep-one-copy rule."""
    return SHOP_PURCHASE.get(item, item)


def shop_virtual_members(entry, shuffled, data, logic):
    """Entering the shop suffices for a 10-rupee shuffled slot (plus any NPC soul /
    language requirements on its shop locations); a kept shelf also needs the purchase
    rule of its vanilla ware (wallet, adult tunic, bottle, bag)."""
    region = logic.location_region[entry['ap'][0]]
    needed = None if entry['id'] in shuffled else shop_rule(entry['vanilla'])
    if needed is None:
        extra = set()
        for loc in entry['ap']:
            extra.update(logic.extra_location_requirements.get(loc, ()))
        members = ['Region|' + region]
        if extra:
            members.append('Souls|' + '|'.join(sorted(extra)))
        return members
    return [loc for loc in entry['ap'] if shop_rule(data.vanilla_item(loc)) == needed] or list(entry['ap'])


def shop_count(value, rng):
    """Slots to shuffle in one shop for the ``shopsanity`` value."""
    if value == 'random':
        return rng.below(4) + 1
    return 8 if value == 'all' else int(value)


def native_sources(matches, shuffled, extra=None):
    """{gid: entry} of the unshuffled sources giving a fixed level of a progressive family.

    They give a progressive token instead (:func:`progressive_plan`): found after a
    shuffled copy, their own level could be lower than the one Link holds.
    """
    natives = {}
    for gid, entry in matches.items():
        tiers = PROGRESSIVE.get(entry['vanilla'])
        if (gid not in shuffled and tiers and entry['before'] in tiers
                and entry.get('source', 'chest') in FIXED_LEVEL_SOURCES and entry['variants']):
            natives[gid] = entry
    for location, (family, tier) in STATIC_TIER_SOURCES.items():
        gid = static_tier_gid(location)
        entry = (extra or {}).get(gid)
        if gid in shuffled or entry is None or entry['kind'] == 'junk':
            continue   # a junk gift has no reliable event to change: it stays native
        if entry['vanilla'] != family or entry['before'] != PROGRESSIVE[family][tier]:
            raise ValueError('Unexpected fixed-level gift: ' + location)
        natives[gid] = entry
    return natives


def progressive_plan(placed, natives):
    """Tokens of the progressive copies placed in this world and of the native fixed-level sources.

    ``{'tokens': {gid: token}, 'natives': [placement-like records]}``; each token gives,
    once found, the level above the one Link holds (``patching.progressive``).
    """
    from oot_rando.patching.progressive import assign_tokens
    copies = [(gid, item) for gid, item in sorted(placed.items()) if item in PROGRESSIVE]
    copies += [(gid, natives[gid]['vanilla']) for gid in sorted(natives)]
    tokens = assign_tokens(copies)
    records = []
    for gid in sorted(natives):
        entry = natives[gid]
        form = entry.get('form', 'chest')
        records.append({'id': gid, 'folder': entry['folder'], 'source': entry.get('source', 'chest'), 'form': form,
                        'item': entry['vanilla'], 'before': entry['before'], 'token': tokens[gid],
                        'after': _spot_actor(form_actor(tokens[gid], form), entry), 'patches': _patches(entry),
                        'resources': sorted({v['resource'] for v in entry['variants']})})
    return {'tokens': {gid: tokens[gid] for gid, _ in copies if gid in placed}, 'natives': records}


def _underwater(entry):
    return any(v.get('underwater') for v in entry['variants'])


def _spot_actor(actor, entry):
    """``actor``, in its glowing form when the spot lies under water (``game/underwater.py``)."""
    return underwater_actor(actor) if _underwater(entry) else actor


# Team test seeds only: ``OOTRR_TEST_PLACE="DMT Great Fairy Reward=Heart Container"`` (several
# separated by ";") swaps each item onto that location after the fill, from wherever the fill
# put it; the seed is then verified as usual. Never set for a real seed.
TEST_PLACE_ENV = 'OOTRR_TEST_PLACE'
TEST_FILLER = __import__('re').compile(r'Rupee|Arrows|^Bombs \(|^Deku (Nuts|Seeds|Stick)')


def test_placements(environ=None):
    """[(location, item)] asked for in the environment ([] when unset)."""
    import os
    text = ((environ if environ is not None else os.environ).get(TEST_PLACE_ENV) or '').strip()
    wanted = []
    for part in filter(None, (p.strip() for p in text.split(';'))):
        location, sep, item = part.partition('=')
        if not sep or not location.strip() or not item.strip():
            raise FillError(f'{TEST_PLACE_ENV}: write "Location=Item"')
        wanted.append((location.strip(), item.strip()))
    return wanted


def apply_test_placements(placed, shuffled, wanted):
    """Swap each wanted item onto its location in ``placed``. Returns the lines to report."""
    lines = []
    for location, item in wanted:
        target = next((g for g in sorted(shuffled) if check_name(shuffled[g], g) == location), None)
        if target is None:
            raise FillError(f'Test placement: "{location}" is not a shuffled location with these options')
        if placed.get(target) != item:
            source = next((g for g in sorted(shuffled) if g != target and placed.get(g) == item), None)
            if source is None:
                # Not in this seed (a gold rupee…): it replaces a minor item elsewhere, which
                # takes the location's own item, so nothing that matters is lost.
                source = next((g for g in sorted(shuffled) if g != target
                               and TEST_FILLER.search(str(placed.get(g) or ''))), None)
                if source is None:
                    raise FillError(f'Test placement: no "{item}" in this seed and no minor item to replace')
                placed[source] = item
            placed[target], placed[source] = placed[source], placed[target]
        lines.append(f'TEST SEED: {item} placed at {location}.')
    return lines


def _result(data, logic, options, matches, shuffled, placed, natives, sphere_of, spheres, souls,
            unmatched_ap, attempts, base):
    placements, checks, spoiler = [], [], []
    progressive = progressive_plan(placed, natives)
    tokens = progressive['tokens']
    for gid in sorted(shuffled):
        entry = shuffled[gid]
        item = placed[gid]
        source = entry.get('source', 'chest')
        canonical = tokens[gid] if gid in tokens else item_actor(item, entry['folder'])
        if ((item.startswith('Boss Key (') and 'Ganons Castle' not in item
                and options['shuffle_bosskeys'] in ('any_dungeon', 'keysanity'))
                or (item == GANON_BOSS_KEY and options.get('shuffle_ganon_bosskey') in rando_options.GANON_KEY_PLACED)):
            from oot_rando.patching.key_adapter import boss_actor, item_folder
            canonical = boss_actor(item_folder(item))   # opens its own dungeon's boss door anywhere
        if (item.startswith(('Map (', 'Compass (')) and 'Ganons Castle' not in item
                and options['shuffle_mapcompass'] in ('any_dungeon', 'overworld', 'keysanity')):
            from oot_rando.patching.key_adapter import specific_actor
            canonical = specific_actor(item)   # sets its own dungeon's map / compass anywhere
        actor = _spot_actor(form_actor(canonical, entry.get('form', 'chest'), skulltula_drop=source == 'skulltula'),
                            entry)
        name = check_name(entry, gid)
        placements.append({'id': gid, 'folder': entry['folder'], 'hash': entry['hash'], 'kind': entry['kind'],
                           'source': source, 'form': entry.get('form', 'chest'),
                           'before': entry['before'], 'after': actor, 'item': item,
                           'resources': sorted({v['resource'] for v in entry['variants']}),
                           'variants': [(v['resource'], v['index']) for v in entry['variants'] if 'index' in v],
                           'patches': _patches(entry), 'ap_locations': entry['ap'],
                           'sphere': sphere_of.get(vname(gid)), 'event': entry['event'],
                           'underwater': _underwater(entry)})
        spoiler.append({'id': gid, 'location': name, 'item': soul_label(item) if item.startswith('Soul (') else item,
                        'ap_item': item, 'actor': actor, 'before': entry['before'], 'source': source,
                        'sphere': sphere_of.get(vname(gid)), 'ap_locations': entry['ap']})
    location_names = {row['id']: row['location'] for row in spoiler}
    playthrough = []
    for index, sphere in enumerate(spheres):
        names = []
        for location in sphere:
            if location.startswith('Remake|'):
                gid = location[len('Remake|'):]
                item = placed.get(gid)
                if item and (item in logic.referenced | set(souls['items']) or item in logic.bundles):
                    # Same name as the spoiler row: an approximate entry's AP names are
                    # only candidates (one pot name could stand for many pots).
                    names.append(f'{location_names.get(gid, gid)} : {item}')
        if names:
            playthrough.append({'sphere': index, 'items': sorted(names)})
    checks = tracker_checks(data, matches, shuffled)
    return {'placements': placements, 'checks': checks, 'spoiler': spoiler, 'playthrough': playthrough,
            'progressive': progressive,
            'souls': souls, 'matches': matches, 'unmatched_ap': unmatched_ap, 'attempts': attempts,
            'coverage': dict(coverage_summary(matches), shuffled=len(shuffled),
                             in_logic=sum(1 for g in shuffled if shuffled[g]['kind'] != 'junk'),
                             souls=len(souls['items']), soul_enemies=len(souls['edits']),
                             soul_doors=len(souls.get('door_edits', []))),
            'options': options,
            # Ganon's Castle trials left to complete (patching.ganon_trials).
            'required_trials': list(logic.settings.get('required_trials', TRIALS)),
            'tracking_logic': {
                'settings': logic.settings,
                'exits': [[a, b, sorted(items)] for (a, b), items in logic.extra_exit_requirements.items()],
                # Sorted: the requirements are gathered from sets (no stable order across processes).
                'locations': {name: sorted(items)
                              for name, items in sorted(logic.extra_location_requirements.items())},
                'virtual': {name: list(members) for name, members in logic.virtual.items()}}}


REPEATABLE = ('pots', 'bushes', 'rocks', 'crates', 'beehives', 'trees', 'signs')


def check_name(entry, gid, zone=None):
    """Name of a check: its AP location when it has its own, else where it stands
    (``game/check_names.py``: KF_sarias_house_heart_1), else its AP location (NPC gifts)."""
    from oot_rando.game.check_names import entry_label, _LABEL_OVERRIDES
    if entry['kind'] == 'exact' and entry['ap']:
        return _LABEL_OVERRIDES.get(entry['ap'][0], entry['ap'][0])
    label = entry_label(entry)
    if label:
        return label
    if gid.startswith('npc#'):
        return gid[len('npc#'):]
    if entry.get('hash'):
        kind = SOURCE_LABELS.get(entry.get('source', 'chest'), entry.get('source', 'chest'))
        return f'{zone or entry["folder"]} {kind} {str(entry["hash"])[-6:]}'
    return gid


def covered_locations(entry, gid):
    """AP locations a remake source stands for: its matched or candidate locations, and
    the AP location of an NPC gift (``npc#<location>``). They are not listed twice."""
    covered = set(entry['ap'] if entry['kind'] in ('exact', 'group', 'area') else ())
    if gid.startswith('npc#'):
        covered.add(gid[len('npc#'):])
    return covered


def entry_zone(data, entry, gid):
    if entry['ap'] and (entry['kind'] in ('exact', 'group') or entry['folder'] not in ZONE_LABELS):
        return location_zone(data, entry['ap'][0])
    if entry['folder'] in ZONE_LABELS:
        return entry['folder']
    return location_zone(data, gid.split('#', 1)[-1])  # npc#<AP location>


def tracker_checks(data, matches, shuffled):
    """Every check of the game for the manual tracker, with its zone.

    Remake sources known to this seed come first (shuffled or not), then every
    vanilla AP location none of them covers (songs, NPCs, skulltulas, pots…
    left in place). Rewards are never written here.
    """
    checks, covered = [], set()
    for gid in sorted(matches):
        entry = matches[gid]
        source = entry.get('source', 'chest')
        covered.update(covered_locations(entry, gid))
        zone = entry_zone(data, entry, gid)
        if entry['kind'] == 'exact' and entry['ap']:
            from oot_rando.game.check_names import _LABEL_OVERRIDES
            name = _LABEL_OVERRIDES.get(entry['ap'][0], entry['ap'][0])
        elif source == 'cow' and gid.startswith('cow#'):
            name = gid.split('#', 1)[1]
        else:
            name = check_name(entry, gid, zone_label(zone))
            age = source_age(entry['variants'])
            if age:
                name += f' ({age})'   # only on that age's maps
        checks.append({'id': gid, 'zone': zone, 'region': zone_label(zone),
                       'category': 'full_' + ('chests' if source == 'chest' else source), 'name': name,
                       'randomized': gid in shuffled, 'repeatable': source in REPEATABLE,
                       'collection_state': 'unverified', 'logic': entry['kind']})
    for location in sorted(data.location_table):
        areas = data.location_areas(location)
        if location in covered or location in UNTRACKED_LOCATIONS or data.location_type(location) not in TRACKED_TYPES:
            continue
        if data.location_type(location) in ORIGINAL_ONLY_TYPES and not _is_reward(data.vanilla_item(location)):
            # Rupees, hearts and ammo of the original game's pots, crates, beehives
            # and loose items: the remake places its own (tracked above by map hash
            # when shuffled), most original spots do not exist (e.g. "KF Links House
            # Pot") and none can be ticked automatically (Discord 13/11).
            continue
        if 'Master Quest' in areas and 'Vanilla' not in areas:
            continue
        zone = location_zone(data, location)
        checks.append({'id': 'ap#' + location, 'zone': zone, 'region': zone_label(zone),
                       'category': 'vanilla_' + data.location_type(location).lower().replace(' ', '_'),
                       'name': location, 'randomized': False,
                       'repeatable': False, 'collection_state': 'unverified', 'logic': 'vanilla'})
    order = list(ZONE_LABELS)
    checks.sort(key=lambda c: (order.index(c['zone']) if c['zone'] in order else len(order), c['name']))
    return checks


# AP locations with no readable trace in the remake (absent from the spoiler, unticked by the tracker).
UNTRACKED_LOCATIONS = frozenset({'Gift from Sages'})
GANON_BOSS_KEY, GANON_GIFT = 'Boss Key (Ganons Castle)', 'Gift from Sages'
BIG_POE_SECOND = 'Market 10 Big Poes'
ORIGINAL_ONLY_TYPES = {'Freestanding', 'Pot', 'FlyingPot', 'Crate', 'SmallCrate', 'Beehive', 'RupeeTower'}
_JUNK_PREFIXES = ('Rupee', 'Rupees', 'Recovery Heart', 'Deku Nuts', 'Deku Stick', 'Deku Seeds', 'Arrows',
                  'Bombs', 'Bombchus', 'Fairy', 'Magic Jar')


def _is_reward(item):
    """Whether a vanilla item of the original game is worth a tracker line (heart pieces…)."""
    return bool(item) and not item.startswith(_JUNK_PREFIXES)


SOURCE_LABELS = {'chest': 'chest', 'skulltula': 'skulltula', 'shop': 'shop', 'freestanding': 'freestanding',
                 'npc': 'NPC', 'boss': 'dungeon reward', 'bossheart': 'boss heart container',
                 'fairy': 'great fairy', 'quest': 'quest reward', 'scrub': 'business scrub', 'pots': 'pot', 'bushes': 'bush', 'rocks': 'rock', 'crates': 'crate',
                 'beehives': 'beehive', 'song': 'song', 'trees': 'tree', 'signs': 'sign', 'cow': 'cow'}


def _patches(entry):
    """Write targets of an entry: BYML map paths or event parameters."""
    if entry.get('source') == 'cow':
        return []
    result = []
    for variant in entry['variants']:
        if 'event' in variant:
            result.append({'resource': variant['resource'], 'event': variant['event'],
                           'param': variant['param'], 'before': variant['before']})
            if 'price' in variant and entry.get('price_after', variant['price']) != variant['price']:
                result.append({'resource': variant['resource'], 'event': variant['event'], 'param': 'Price',
                               'before': variant['price'], 'after': entry['price_after']})
        elif variant.get('field', 'Drop__DropActor') == 'Gyaml':
            result.append({'resource': variant['resource'], 'path': ['Actors', variant['index'], 'Gyaml'],
                           'before': variant['before']})
        else:
            result.append({'resource': variant['resource'],
                           'path': ['Actors', variant['index'], 'Dynamic', 'Drop__DropActor'],
                           'before': variant['before']})
            if entry['id'] == TREASURE_GAME_REWARD:
                result.append({'resource': variant['resource'],
                               'path': ['Actors', variant['index'], 'Dynamic', 'DropViewActor'],
                               'before': variant['dynamic']['DropViewActor']})
            if 'Drop__DropActor_Substitute' in (variant.get('dynamic') or {}):
                result.append({'resource': variant['resource'],
                               'path': ['Actors', variant['index'], 'Dynamic', 'Drop__DropActor_Substitute'],
                               'before': variant['dynamic']['Drop__DropActor_Substitute']})
            if variant.get('drop_table'):
                result.append({'resource': variant['resource'],
                               'path': ['Actors', variant['index'], 'Dynamic', 'Drop__DropTable'],
                               'before': variant['drop_table'], 'after': ''})
    return result


def replay(data, options, groups, enemies, placements, open_forest=True, extra=None, seed_key='replay', npcs=None):
    """Independent re-check of finished placements (used by verify_full).

    ``seed_key``: the generation's, when an option is drawn from it (random key rings).
    """
    return plan(data, options, groups, enemies, seed_key, open_forest, forced=placements, extra=extra, npcs=npcs)
