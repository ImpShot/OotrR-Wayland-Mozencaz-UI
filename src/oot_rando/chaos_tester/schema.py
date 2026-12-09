"""Dynamic Option Schema Introspector & Universal Chaos Option Generator.

Automatically discovers every supported option in ``oot_rando.logic.rando_options.OPTIONS``
at runtime so newly added randomizer features, tabs, or values are immediately fuzzed
without hardcoding.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import random
from typing import Any

from oot_rando.logic import rando_options


@dataclass(frozen=True)
class OptionDescriptor:
    name: str
    tab: str
    label: str
    kind: str
    default: Any
    supported_values: tuple[Any, ...]
    help: str


PROFILES: dict[str, dict[str, str]] = {
    "universal_chaos": {
        "label": "Universal Chaos (All Supported Options)",
        "description": (
            "Explores every supported option in rando_options.OPTIONS uniformly across "
            "World, Logic, Goal, Items, Keys, Souls, Traps, Starting Inventory, and Forging."
        ),
    },
    "max_chaos": {
        "label": "Max Chaos (1,200+ Checks & Full Permutations)",
        "description": (
            "Enables dense check shuffling (chests, pots, crates, bushes, rocks, trees, signs, "
            "beehives, cows, scrubs, shops, tokens, gifts) while fuzzing gates, souls, keys, and forging."
        ),
    },
    "goals_and_trades": {
        "label": "0.12.35 Goals, Trades & Boss Rewards",
        "description": (
            "Stresses Rainbow Bridge & Ganon's Boss Key goal modes (stones/medallions/dungeons/tokens/hearts), "
            "Adult & Child Trading, Biggoron Sword, choice-mode Boss Rewards, Boss/Freestanding Hearts, "
            "Free Scarecrows, Progression Depth, and Seed Pacing."
        ),
    },
    "signs_focus": {
        "label": "Wooden Signs Stress (Child & Adult Cuttable Signs)",
        "description": (
            "Always enables shuffle_signs=True (separate Child/Adult cuttable wooden signs) "
            "while fuzzing Kokiri Sword shuffle, starting age, open/closed forest, Bombchus, grottos, souls, and forging."
        ),
    },
    "adversarial_bottlenecks": {
        "label": "Adversarial Bottlenecks (Tight Pools & Locks)",
        "description": (
            "Concentrates stress on scarce/minimal pools, closed gates, child Door of Time stones, "
            "medallion-locked trials, plentiful traps, song-slot edge cases, and dungeon-restricted keys."
        ),
    },
    "forging_focus": {
        "label": "Smithy Forging Stress (Multi-Piece & Standalone)",
        "description": (
            "Tests Multi-Piece Smithy Forging (80%) and Standalone Forging (20%) across "
            "randomized recipe subsets, cost tiers, membership cards, and NPC/language souls."
        ),
    },
    "preset_regression": {
        "label": "Preset Regression (Prudent / Defaults / Everything)",
        "description": (
            "Cycles cleanly through standard player presets (Prudent, AP Defaults, Everything, "
            "and Everything + Forging) across thousands of deterministic seeds."
        ),
    },
}


# Curated pool of safe starting items for fuzzing start_inventory_from_pool without overflowing slots.
_SAFE_START_POOL: tuple[str, ...] = tuple(
    item
    for item in rando_options.STARTABLE_ITEMS
    if item not in ("Piece of Heart", "Heart Container", "Gold Skulltula Token")
)


def discover_option_descriptors() -> list[OptionDescriptor]:
    """Introspect ``rando_options.OPTIONS`` dynamically."""
    descriptors: list[OptionDescriptor] = []
    for opt in rando_options.OPTIONS:
        if opt.kind == "items":
            sup: tuple[Any, ...] = ("empty_or_sampled",)
        elif opt.kind == "list":
            sup = tuple(v for v, _, _ in opt.values)
        elif opt.kind == "bool":
            sup = tuple(b for b in (False, True) if opt.supported(b))
        elif opt.kind == "int":
            ints = list(opt.supported_ints)
            if opt.random and opt.supported("random") and "random" not in ints:
                ints.append("random")
            sup = tuple(ints)
        else:
            sup = tuple(v for v, _, reason in opt.values if reason is rando_options.OK)
        descriptors.append(
            OptionDescriptor(
                name=opt.name,
                tab=opt.tab,
                label=opt.label,
                kind=opt.kind,
                default=opt.default,
                supported_values=sup,
                help=opt.help,
            )
        )
    return descriptors


def _seed_rng(base_seed: str, seed_idx: int) -> random.Random:
    digest = hashlib.sha256(f"{base_seed}\0chaos-opt-v2\0{seed_idx}".encode("utf-8")).digest()
    return random.Random(int.from_bytes(digest[:16], "big"))


def _reconcile_constraints(
    opts: dict[str, Any],
    rng: random.Random,
    pinned: dict[str, Any],
    open_forest_pin: str | bool | None,
) -> tuple[dict[str, Any], bool]:
    """Repair interdependent option constraints while respecting explicit user pins."""
    # 1. Starting age adult forces open_door_of_time = True in rando_options.validate
    if opts.get("starting_age") == "adult" and "open_door_of_time" not in pinned:
        opts["open_door_of_time"] = True

    # 2. Small keys <-> Key rings consistency
    sk = opts.get("shuffle_smallkeys", "vanilla")
    moved = sk not in ("vanilla", "remove")
    if "key_rings" not in pinned:
        if moved and opts.get("key_rings") == "off":
            opts["key_rings"] = rng.choice(["all", "all", "random", "choose"])
        elif not moved and opts.get("key_rings") != "off":
            opts["key_rings"] = "off"
    elif pinned.get("key_rings") == "off" and "shuffle_smallkeys" not in pinned and moved:
        opts["shuffle_smallkeys"] = rng.choice(["vanilla", "remove"])
        moved = False
    elif pinned.get("key_rings") != "off" and "shuffle_smallkeys" not in pinned and not moved:
        opts["shuffle_smallkeys"] = rng.choice(["keysanity", "any_dungeon", "dungeon"])
        moved = True

    if opts.get("key_rings") == "choose":
        if "key_rings_list" not in pinned or not opts.get("key_rings_list"):
            dungeons = list(rando_options.KEY_RING_DUNGEONS)
            k = rng.randint(1, len(dungeons))
            picked = set(rng.sample(dungeons, k=k))
            opts["key_rings_list"] = tuple(d for d in dungeons if d in picked)
    elif "key_rings_list" not in pinned:
        opts["key_rings_list"] = ()

    # 3. Big Poe 1st < 2nd count constraint
    p1 = opts.get("big_poe_first_count", 5)
    p2 = opts.get("big_poe_count", "vanilla")
    if isinstance(p1, int) and not isinstance(p1, bool) and isinstance(p2, int) and not isinstance(p2, bool) and p2 <= p1:
        if "big_poe_count" not in pinned and p1 < 10:
            sup2 = [x for x in rando_options.BY_NAME["big_poe_count"].supported_ints if isinstance(x, int) and x > p1]
            opts["big_poe_count"] = rng.choice(sup2) if sup2 else 10
        elif "big_poe_first_count" not in pinned and p2 > 1:
            sup1 = [x for x in rando_options.BY_NAME["big_poe_first_count"].supported_ints if isinstance(x, int) and x < p2]
            opts["big_poe_first_count"] = rng.choice(sup1) if sup1 else 1
        else:
            opts["big_poe_first_count"] = 1
            opts["big_poe_count"] = 10

    # 3b. Keep unpinned heart-count goals achievable on minimal/scarce pools
    pool_val = opts.get("item_pool_value", "balanced")
    if pool_val in ("minimal", "scarce"):
        max_h = 3 if pool_val == "minimal" else 10
        for h_key in ("bridge_hearts", "ganon_bosskey_hearts"):
            if h_key not in pinned and isinstance(opts.get(h_key), int) and opts[h_key] > max_h:
                opts[h_key] = rng.randint(1, max_h)

    # 4. Unshuffled chests capacity safety (unless user explicitly pins shuffle_chests=False)
    if not opts.get("shuffle_chests", True):
        if not opts.get("multi_piece_forging"):
            if "shuffle_chests" not in pinned:
                opts["shuffle_chests"] = True
        else:
            # Standalone forging mode: apply standalone overrides for non-pinned options
            for k, v in rando_options.STANDALONE_FORGING_OVERRIDES.items():
                if k not in pinned:
                    opts[k] = v

    # 5. Open forest selection & known child closed-forest slingshot forging guard:
    # Medigoron is in Goron City (outside Kokiri Forest), so closed forest as Child
    # with forged Slingshot and no starting Slingshot cannot beat Deku Tree to leave forest.
    if isinstance(open_forest_pin, bool):
        open_forest = open_forest_pin
    elif open_forest_pin in ("true", "open", "True"):
        open_forest = True
    elif open_forest_pin in ("false", "closed", "False"):
        open_forest = False
    else:
        open_forest = rng.random() < 0.72

    start_inv = dict(opts.get("start_inventory_from_pool") or {})
    needs_open_forest_for_slingshot = (
        bool(opts.get("multi_piece_forging"))
        and bool(opts.get("forging_core_items", True))
        and opts.get("starting_age") == "child"
        and start_inv.get("Slingshot", 0) < 1
    )
    if needs_open_forest_for_slingshot and open_forest_pin not in (False, "false", "closed", "False"):
        open_forest = True

    # Also ensure closed-forest child start has enoughshuffled sources if chests are shuffled
    if not open_forest and opts.get("starting_age") == "child" and not opts.get("shuffle_kokiri_sword", True):
        # Vanilla Kokiri Sword chest stays sword, which is fine, or shuffled chests covers Deku Tree.
        pass

    validated = rando_options.validate(opts, supported_only=True)
    return validated, open_forest


def generate_chaos_options(
    seed_idx: int,
    base_seed: str = "chaos-studio-v1",
    profile: str = "universal_chaos",
    pinned_options: dict[str, Any] | None = None,
    open_forest_pin: str | bool | None = None,
) -> tuple[dict[str, Any], bool, str]:
    """Generate a valid ``(options_dict, open_forest, profile_subtag)`` for ``seed_idx``."""
    pinned = dict(pinned_options or {})
    rng = _seed_rng(base_seed, seed_idx)
    descriptors = discover_option_descriptors()
    opts = rando_options.defaults()
    subtag = profile

    if profile == "preset_regression":
        bucket = seed_idx % 4
        if bucket == 0:
            opts = rando_options.preset("prudent")
            subtag = "preset:prudent"
        elif bucket == 1:
            opts = rando_options.preset("ap_defaults")
            subtag = "preset:ap_defaults"
        elif bucket == 2:
            opts = rando_options.preset("everything")
            subtag = "preset:everything"
        else:
            opts = rando_options.preset("everything")
            opts["multi_piece_forging"] = True
            opts["forging_cost_tier"] = rng.choice(["low", "normal", "high"])
            subtag = "preset:everything+forging"
        opts.update(pinned)
        opts, open_forest = _reconcile_constraints(opts, rng, pinned, open_forest_pin)
        return opts, open_forest, subtag

    # Dynamic universal sampling across all discovered options
    for desc in descriptors:
        if desc.name in pinned:
            continue
        if desc.kind == "items":
            start_inv: dict[str, int] = {}
            prob = 0.45 if profile == "adversarial_bottlenecks" else 0.30
            if rng.random() < prob and _SAFE_START_POOL:
                k = rng.randint(1, 4)
                for item in rng.sample(_SAFE_START_POOL, k=min(k, len(_SAFE_START_POOL))):
                    start_inv[item] = 1
            opts[desc.name] = dict(sorted(start_inv.items()))
            continue
        if desc.kind == "list":
            continue  # populated in _reconcile_constraints when needed
        if not desc.supported_values:
            continue
        if len(desc.supported_values) == 1:
            opts[desc.name] = desc.supported_values[0]
            continue
        opts[desc.name] = rng.choice(desc.supported_values)

    # Profile-specific shaping before applying explicit user pins
    if profile == "universal_chaos":
        roll = rng.random()
        if roll < 0.07:
            # Standalone Smithy Forging slice
            opts.update(rando_options.STANDALONE_FORGING_OVERRIDES)
            opts["forging_cost_tier"] = rng.choice(["low", "normal", "high"])
            subtag = "universal:standalone_forging"
        else:
            opts["shuffle_chests"] = True
            # Ensure rich pool capacity when many progression items (souls/forging/rings) are active
            if rng.random() < 0.75:
                opts["tokensanity"] = rng.choice(["all", "dungeons", "overworld"]) if "dungeons" in rando_options.BY_NAME["tokensanity"].allowed() and rando_options.BY_NAME["tokensanity"].supported("dungeons") else "all"
                opts["shuffle_pots"] = rng.choice(["all", "off"])
                opts["shuffle_crates"] = rng.choice(["all", "off"])
            subtag = "universal:forging" if opts.get("multi_piece_forging") else "universal:standard"

    elif profile == "max_chaos":
        opts.update(
            shuffle_chests=True,
            shuffle_boss_hearts=True,
            shuffle_freestanding_hearts=True,
            shuffle_remake_items=True,
            tokensanity="all",
            shuffle_cows=True,
            shuffle_npc_gifts=True,
            shuffle_child_trade=rng.choice(["shuffle", "vanilla"]),
            adult_trade=rng.choice(["shuffle", "reduced", "cucco_claim"]),
            shuffle_biggoron_sword=True,
            shuffle_boss_rewards=rng.choice(["anywhere", "any_dungeon", "overworld", "dungeon", "reward"]),
            shuffle_great_fairies=True,
            shuffle_quest_rewards=True,
            shuffle_freestanding_items="all",
            shuffle_pots="all",
            shuffle_crates="all",
            shuffle_beehives=True,
            shuffle_bushes=True,
            shuffle_rocks=True,
            shuffle_trees=True,
            shuffle_signs=True,
            keep_minor_when_full=rng.choice([True, False]),
            free_scarecrow=rng.choice([True, False]),
            fill_hardness=rng.choice(["easy", "medium", "hard"]),
            seed_pacing=rng.choice(["breezy", "balanced", "deep"]),
            multi_piece_forging=(seed_idx % 2 == 1),
        )
        subtag = "max_chaos:forging" if opts["multi_piece_forging"] else "max_chaos:non_forging"

    elif profile == "goals_and_trades":
        opts["shuffle_chests"] = True
        opts["bridge"] = rng.choice(["stones", "medallions", "dungeons", "tokens", "hearts", "random", "vanilla"])
        opts["shuffle_ganon_bosskey"] = rng.choice(
            ["dungeon", "overworld", "any_dungeon", "keysanity", "stones", "medallions", "dungeons", "tokens", "hearts"]
        )
        opts["adult_trade"] = rng.choice(["shuffle", "reduced", "cucco_claim"])
        opts["shuffle_child_trade"] = rng.choice(["shuffle", "vanilla"])
        opts["shuffle_biggoron_sword"] = rng.choice([True, False])
        opts["shuffle_boss_rewards"] = rng.choice(["anywhere", "any_dungeon", "overworld", "dungeon", "reward"])
        opts["shuffle_boss_hearts"] = rng.choice([True, False])
        opts["shuffle_freestanding_hearts"] = rng.choice([True, False])
        opts["free_scarecrow"] = rng.choice([True, False])
        opts["keep_minor_when_full"] = rng.choice([True, False])
        opts["fill_hardness"] = rng.choice(["easy", "medium", "hard"])
        opts["seed_pacing"] = rng.choice(["breezy", "balanced", "deep"])
        opts["tokensanity"] = "all" if (opts["bridge"] == "tokens" or opts["shuffle_ganon_bosskey"] == "tokens") else rng.choice(["all", "dungeons", "overworld", "off"])
        subtag = f"goals_trades:{opts['bridge']}+{opts['adult_trade']}"

    elif profile == "signs_focus":
        opts["shuffle_signs"] = True
        opts["shuffle_chests"] = True
        opts["shuffle_kokiri_sword"] = rng.choice([True, True, False])
        opts["starting_age"] = rng.choice(["child", "adult"])
        subtag = "signs:forging" if opts.get("multi_piece_forging") else "signs:standard"

    elif profile == "adversarial_bottlenecks":
        opts["shuffle_chests"] = True
        opts["item_pool_value"] = rng.choice(["minimal", "minimal", "scarce", "balanced"])
        opts["fake_item_traps"] = rng.choice(["plentiful", "plentiful", "some", "none"])
        opts["open_kakariko"] = rng.choice(["closed", "closed", "open"])
        opts["zora_fountain"] = rng.choice(["closed", "closed", "open"])
        opts["medallion_locked_trials"] = rng.random() < 0.65
        opts["door_of_time_requirement"] = rng.choice(["all", "all", "vanilla", "song"])
        opts["shuffle_song_items"] = rng.choice(["shuffled", "shuffled", "dungeon", "any", "everywhere"])
        # Ensure enough check locations so minimal/scarce + souls + forging tests real solver tightness
        # rather than trivial 60-chest overflow
        if rng.random() < 0.85:
            opts["tokensanity"] = "all"
            opts["shuffle_freestanding_items"] = "all"
            opts["shuffle_npc_gifts"] = True
            opts["shuffle_quest_rewards"] = True
            opts["shuffle_boss_rewards"] = rng.choice(["anywhere", "any_dungeon", "overworld", "dungeon", "reward"])
            opts["shuffle_great_fairies"] = True
            opts["adult_trade"] = rng.choice(["shuffle", "reduced", "cucco_claim", "vanilla"])
            opts["fill_hardness"] = rng.choice(["medium", "hard", "hard"])
        if rng.random() < 0.60:
            opts["shuffle_pots"] = "all"
            opts["shuffle_crates"] = "all"
        subtag = "adversarial:tight"

    elif profile == "forging_focus":
        if seed_idx % 5 == 0:
            opts.update(rando_options.STANDALONE_FORGING_OVERRIDES)
            subtag = "forging:standalone"
        else:
            opts["shuffle_chests"] = True
            opts["multi_piece_forging"] = True
            opts["tokensanity"] = "all"
            opts["shuffle_pots"] = rng.choice(["all", "off"])
            opts["shuffle_crates"] = rng.choice(["all", "off"])
            subtag = "forging:multi_piece"
        # Ensure at least one forging group is enabled
        f_groups = [
            "forging_bag_upgrades",
            "forging_scales",
            "forging_core_items",
            "forging_fairy_spells",
            "forging_elemental_arrows",
        ]
        if not any(opts.get(g) for g in f_groups):
            opts[rng.choice(f_groups)] = True

    # Prevent accidental massive progression-vs-slot overflow in random universal draws unless pinned:
    # if enemy/npc souls or forging are active with almost all sources off, enable enough world sources.
    heavy_prog = (
        opts.get("shuffle_enemy_spawns", "off") != "off"
        or opts.get("shuffle_npc_souls", "off") != "off"
        or bool(opts.get("multi_piece_forging"))
    )
    if heavy_prog and opts.get("shuffle_chests", True):
        extra_on = sum([
            opts.get("tokensanity") == "all",
            opts.get("shuffle_pots") == "all",
            opts.get("shuffle_crates") == "all",
            bool(opts.get("shuffle_bushes")),
            bool(opts.get("shuffle_rocks")),
        ])
        if extra_on == 0:
            for k_enable, v_enable in (("tokensanity", "all"), ("shuffle_freestanding_items", "all")):
                if k_enable not in pinned:
                    opts[k_enable] = v_enable

    opts.update(pinned)
    opts, open_forest = _reconcile_constraints(opts, rng, pinned, open_forest_pin)
    return opts, open_forest, subtag


def minimal_option_diff(opts: dict[str, Any], open_forest: bool) -> dict[str, Any]:
    """Return only options that differ from ``rando_options.defaults()`` plus ``open_forest``."""
    base = rando_options.defaults()
    diff: dict[str, Any] = {"open_forest": bool(open_forest)}
    for k, v in sorted(opts.items()):
        if base.get(k) != v:
            diff[k] = list(v) if isinstance(v, tuple) else v
    return diff
