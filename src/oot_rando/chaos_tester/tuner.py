"""6-Step Empty-Check Drop-Roll Simulator & Sphere-Depth Fine-Tuning Models.

Provides:
1. ``DropTuningConfig`` — parameterizes every probability & sub-tier weight in
   ``oot_rando.catalog.filler_drops.roll_synthetic_filler_item`` (defaulting 100%
   identically to the upstream Rev 17 6-step table so unmodified runs never drift),
   instant analytical + Monte-Carlo comparisons against baseline, Goron Smithing
   world-rupee economy coverage ratios, and ready-to-paste Python code generation.
2. ``SphereTuningConfig`` — parameterizes assumed-fill progression depth controls
   (deep-chest bias %, sphere routing mode [standard / flat-open / frontier-chain],
   witness bucket polarity, Sphere-0 progression cap, and Best-of-K target sphere
   selection) across both the RTX 5080 CUDA ``sm_120`` solver and Python workers.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass
import random
from typing import Any

from oot_rando.catalog import forging
from oot_rando.catalog.filler_drops import (
    ADULT_AMMO_TYPES,
    ARROW_BUNDLES,
    CHILD_AMMO,
    LARGE_MAGIC_JAR,
    NOTHING_ITEM,
    SHARED_AMMO,
    SMALL_MAGIC_JAR,
)


@dataclass
class DropTuningConfig:
    """Tunable parameters for the 6-step synthetic empty-check drop chain."""
    enabled: bool = False
    # Step 1: Extra Ice Trap chance when fake_item_traps != 'none' (default 5.0% = 1/20)
    step1_trap_pct: float = 5.0
    # Step 2: Non-Green Rupee roll chance on non-trap slots (default 25.0% = 1/4)
    step2_rupee_pct: float = 25.0
    # Step 2 sub-tiers (out of 100% of Rupee rolls; Blue 5r gets remaining share):
    rupee_gold_200_pct: float = 0.5
    rupee_purple_50_pct: float = 5.0
    rupee_red_20_pct: float = 10.0
    # Step 3: Conditional chance of Recovery Heart after Step 2 miss (default 50.0% -> 37.5% net)
    step3_heart_cond_pct: float = 50.0
    # Step 4: Conditional chance of Magic Jar after Step 3 miss (default 50.0% -> 18.75% net)
    step4_magic_cond_pct: float = 50.0
    magic_large_share_pct: float = 50.0
    # Step 5 receives (100% - step4_magic_cond_pct) -> Age-appropriate Ammo (default 18.75% net)
    # Step 6: Final override roll turning non-trap outcome into Remake: Nothing (default 0.5% = 1/200)
    step6_nothing_pct: float = 0.5
    # Forging rupee upgrade weights (20r : 50r : 200r when multi_piece_forging=True, default 11:7:2)
    forging_20r_weight: int = 11
    forging_50r_weight: int = 7
    forging_200r_weight: int = 2

    def rupee_blue_5_pct(self) -> float:
        used = self.rupee_gold_200_pct + self.rupee_purple_50_pct + self.rupee_red_20_pct
        return max(0.0, round(100.0 - used, 3))

    def is_baseline(self) -> bool:
        b = DropTuningConfig()
        return (
            abs(self.step1_trap_pct - b.step1_trap_pct) < 1e-6
            and abs(self.step2_rupee_pct - b.step2_rupee_pct) < 1e-6
            and abs(self.rupee_gold_200_pct - b.rupee_gold_200_pct) < 1e-6
            and abs(self.rupee_purple_50_pct - b.rupee_purple_50_pct) < 1e-6
            and abs(self.rupee_red_20_pct - b.rupee_red_20_pct) < 1e-6
            and abs(self.step3_heart_cond_pct - b.step3_heart_cond_pct) < 1e-6
            and abs(self.step4_magic_cond_pct - b.step4_magic_cond_pct) < 1e-6
            and abs(self.magic_large_share_pct - b.magic_large_share_pct) < 1e-6
            and abs(self.step6_nothing_pct - b.step6_nothing_pct) < 1e-6
            and self.forging_20r_weight == b.forging_20r_weight
            and self.forging_50r_weight == b.forging_50r_weight
            and self.forging_200r_weight == b.forging_200r_weight
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


DROP_PRESETS: dict[str, tuple[str, DropTuningConfig]] = {
    "baseline_rev17": (
        "Current Repo Baseline (Rev 17)",
        DropTuningConfig(enabled=False),
    ),
    "ammo_rich_combat": (
        "Ammo-Rich Combat (Less Heart Spam, +70% More Ammo)",
        DropTuningConfig(
            enabled=True,
            step1_trap_pct=5.0,
            step2_rupee_pct=25.0,
            rupee_gold_200_pct=0.8,
            rupee_purple_50_pct=6.2,
            rupee_red_20_pct=15.0,
            step3_heart_cond_pct=30.0,   # 22.5% net hearts instead of 37.5%
            step4_magic_cond_pct=38.0,   # ~20.0% net magic, leaving ~32.5% net ammo!
            magic_large_share_pct=55.0,
            step6_nothing_pct=0.5,
        ),
    ),
    "smithy_prosperity": (
        "Smithy & Shop Prosperity (Faster Wallet & Forging Flow)",
        DropTuningConfig(
            enabled=True,
            step1_trap_pct=4.0,
            step2_rupee_pct=35.0,
            rupee_gold_200_pct=1.5,
            rupee_purple_50_pct=10.0,
            rupee_red_20_pct=25.0,
            step3_heart_cond_pct=42.0,
            step4_magic_cond_pct=45.0,
            magic_large_share_pct=50.0,
            step6_nothing_pct=0.5,
            forging_20r_weight=8,
            forging_50r_weight=9,
            forging_200r_weight=3,
        ),
    ),
    "survival_hardcore": (
        "Survival Scarce Sustenance (Low Hearts, Higher Traps & Nothing)",
        DropTuningConfig(
            enabled=True,
            step1_trap_pct=10.0,
            step2_rupee_pct=22.0,
            rupee_gold_200_pct=0.5,
            rupee_purple_50_pct=4.5,
            rupee_red_20_pct=12.0,
            step3_heart_cond_pct=25.0,
            step4_magic_cond_pct=40.0,
            magic_large_share_pct=35.0,
            step6_nothing_pct=2.5,
        ),
    ),
}


# Routing mode codes shared with CUDA kernel (cuda_solver.cu):
SPHERE_MODE_STANDARD = 0       # Current behavior: prefer outside Sphere-0 base_collected
SPHERE_MODE_FLAT_OPEN = 1      # Prefer earliest sphere (Sphere 0 / low sphere) -> shallow open seeds
SPHERE_MODE_FRONTIER_DEEP = 2  # Prefer deepest currently reachable sphere -> long chain seeds

WITNESS_ALTERNATING = 0        # +1 even attempts, -1 odd attempts (default)
WITNESS_BOTTLENECK_FIRST = 1   # Always +1 (tight witness items placed first -> deeper chains)
WITNESS_BROAD_FIRST = 2        # Always -1 (broad items placed first -> wider early access)
WITNESS_RANDOM_FLAT = 3        # Unbucketed random shuffle


@dataclass
class SphereTuningConfig:
    """Tinker parameters for steering playthrough sphere depth during placement."""
    enabled: bool = False
    # 0..100: probability of applying the sphere-depth preference filter on each item (default 100)
    deep_bias_pct: int = 100
    # 0=standard (outside base_collected), 1=flat_open (prefer base_collected / shallow), 2=frontier_deep (prefer max sphere)
    routing_mode: int = SPHERE_MODE_STANDARD
    # 0=alternating, 1=bottleneck_first, 2=broad_first, 3=random_flat
    witness_mode: int = WITNESS_ALTERNATING
    # Max progression items allowed inside Sphere-0 (base_collected) before forcing deeper slots (0 = no explicit cap)
    sphere0_prog_cap: int = 0
    # Roll K internal candidate fills per seed (1..4) and keep the valid fill closest to target_spheres (0 = disabled)
    best_of_k: int = 1
    target_spheres: int = 0

    def is_baseline(self) -> bool:
        return (
            not self.enabled
            or (
                self.deep_bias_pct == 100
                and self.routing_mode == SPHERE_MODE_STANDARD
                and self.witness_mode == WITNESS_ALTERNATING
                and self.sphere0_prog_cap == 0
                and (self.best_of_k <= 1 or self.target_spheres <= 0)
            )
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


SPHERE_PRESETS: dict[str, tuple[str, SphereTuningConfig]] = {
    "baseline_default": (
        "Current Repo Default (~25 Spheres Avg)",
        SphereTuningConfig(enabled=False),
    ),
    "breezy_open_routing": (
        "Breezy / Open Routing (~12–17 Spheres, Fast Early Access)",
        SphereTuningConfig(
            enabled=True,
            deep_bias_pct=80,
            routing_mode=SPHERE_MODE_FLAT_OPEN,
            witness_mode=WITNESS_BROAD_FIRST,
            sphere0_prog_cap=0,
            best_of_k=2,
            target_spheres=14,
        ),
    ),
    "balanced_pacing": (
        "Balanced Mid-Chain Pacing (~17–23 Spheres, Capped Sphere-0)",
        SphereTuningConfig(
            enabled=True,
            deep_bias_pct=55,
            routing_mode=SPHERE_MODE_STANDARD,
            witness_mode=WITNESS_ALTERNATING,
            sphere0_prog_cap=4,
            best_of_k=2,
            target_spheres=21,
        ),
    ),
    "structured_deep_chain": (
        "Structured Deep Chain (~26–36 Spheres, Moderate Frontier)",
        SphereTuningConfig(
            enabled=True,
            deep_bias_pct=65,
            routing_mode=SPHERE_MODE_FRONTIER_DEEP,
            witness_mode=WITNESS_ALTERNATING,
            sphere0_prog_cap=3,
            best_of_k=2,
            target_spheres=30,
        ),
    ),
    "deep_marathon_chain": (
        "Deep Marathon Chain (~42–58+ Spheres, Max Frontier + Bottleneck First)",
        SphereTuningConfig(
            enabled=True,
            deep_bias_pct=100,
            routing_mode=SPHERE_MODE_FRONTIER_DEEP,
            witness_mode=WITNESS_BOTTLENECK_FIRST,
            sphere0_prog_cap=2,
            best_of_k=2,
            target_spheres=46,
        ),
    ),
}


def sphere_tuning_for_options(options: dict[str, Any], prog_count: int = 0) -> SphereTuningConfig:
    """Translate player ``seed_pacing`` option into a ``SphereTuningConfig`` for CUDA batches."""
    pacing = options.get("seed_pacing", "balanced")
    if pacing == "deep" or prog_count <= 0 or (options.get("multi_piece_forging") and not options.get("shuffle_chests", True)):
        return SphereTuningConfig(enabled=False)
    vanilla_key_offset = (
        10 if options.get("key_rings", "off") == "off" and options.get("shuffle_smallkeys", "vanilla") != "remove" else 0
    )
    forge_offset = 8 if options.get("multi_piece_forging") else 0
    if pacing == "breezy":
        return SphereTuningConfig(
            enabled=True,
            deep_bias_pct=85,
            routing_mode=SPHERE_MODE_FLAT_OPEN,
            witness_mode=WITNESS_BROAD_FIRST,
            best_of_k=2,
            target_spheres=12 + vanilla_key_offset + forge_offset // 2,
        )
    return SphereTuningConfig(
        enabled=True,
        deep_bias_pct=55,
        routing_mode=SPHERE_MODE_STANDARD,
        witness_mode=WITNESS_BROAD_FIRST,
        best_of_k=2,
        target_spheres=18 + vanilla_key_offset + forge_offset,
    )


def roll_custom_6step_one(
    rng: random.Random,
    cfg: DropTuningConfig,
    *,
    traps_on: bool,
    age: str | None,
) -> str:
    """Simulate one slot with ``DropTuningConfig`` (mirrors ``roll_synthetic_filler_item``)."""
    # Step 1: Extra Ice Trap
    if traps_on and cfg.step1_trap_pct > 0.0 and (rng.random() * 100.0) < cfg.step1_trap_pct:
        return "Ice Trap (Extra)"

    # Step 2: Non-Green Rupee
    if cfg.step2_rupee_pct > 0.0 and (rng.random() * 100.0) < cfg.step2_rupee_pct:
        u = rng.random() * 100.0
        g_cut = cfg.rupee_gold_200_pct
        p_cut = g_cut + cfg.rupee_purple_50_pct
        r_cut = p_cut + cfg.rupee_red_20_pct
        if u < g_cut:
            item = "Rupees (200)"
        elif u < p_cut:
            item = "Rupees (50)"
        elif u < r_cut:
            item = "Rupees (20)"
        else:
            item = "Rupees (5)"
    # Step 3: Recovery Heart
    elif (rng.random() * 100.0) < cfg.step3_heart_cond_pct:
        item = "Recovery Heart"
    # Step 4: Magic Jar
    elif (rng.random() * 100.0) < cfg.step4_magic_cond_pct:
        item = LARGE_MAGIC_JAR if (rng.random() * 100.0) < cfg.magic_large_share_pct else SMALL_MAGIC_JAR
    # Step 5: Age-Appropriate Ammo
    else:
        if age == "child":
            item = rng.choice(CHILD_AMMO)
        elif age == "adult":
            ammo = rng.choice(ADULT_AMMO_TYPES)
            item = rng.choice(ARROW_BUNDLES) if ammo == "Arrows" else ammo
        else:
            item = rng.choice(SHARED_AMMO)

    # Step 6: Nothing override on non-trap outcomes
    if cfg.step6_nothing_pct > 0.0 and (rng.random() * 100.0) < cfg.step6_nothing_pct:
        return NOTHING_ITEM
    return item


def simulate_6step_distribution(
    cfg: DropTuningConfig,
    *,
    slots_per_seed: int = 583,
    traps_on: bool = True,
    forging_on: bool = False,
    sample_slots: int = 60000,
) -> dict[str, Any]:
    """Run a fast deterministic Monte-Carlo over ``sample_slots`` synthetic checks + rupee economy audit."""
    rng = random.Random(20261206)
    ages = ("child", "adult", None)
    counts: Counter[str] = Counter()

    w20 = max(0, int(cfg.forging_20r_weight))
    w50 = max(0, int(cfg.forging_50r_weight))
    w200 = max(0, int(cfg.forging_200r_weight))
    forge_table = (["Rupees (20)"] * w20 + ["Rupees (50)"] * w50 + ["Rupees (200)"] * w200) or ["Rupees (20)"]

    for i in range(sample_slots):
        ag = ages[i % 3]
        it = roll_custom_6step_one(rng, cfg, traps_on=traps_on, age=ag)
        if forging_on and it == "Rupees (5)":
            it = rng.choice(forge_table)
        counts[it] += 1

    scale = slots_per_seed / float(max(1, sample_slots))
    per_seed = {k: round(v * scale, 2) for k, v in counts.items()}
    pct_of_slots = {k: round(100.0 * v / max(1, sample_slots), 2) for k, v in counts.items()}

    # Expected rupee value from synthetic checks + ~82 vanilla 5r + ~10 vanilla 200r + ~18 vanilla 50r/20r
    rupee_values = {"Rupees (5)": 5, "Rupees (20)": 20, "Rupees (50)": 50, "Rupees (200)": 200}
    syn_rupees = sum(per_seed.get(rk, 0.0) * rv for rk, rv in rupee_values.items())

    # Compare against total Goron Smithing recipe costs across Low / Normal / High tiers
    cost_low = sum(r.cost_low for r in forging.RECIPES)
    cost_normal = sum(r.cost_normal for r in forging.RECIPES)
    cost_high = sum(r.cost_high for r in forging.RECIPES)

    ammo_keys = (*CHILD_AMMO, *ARROW_BUNDLES)
    ammo_total_seed = round(sum(per_seed.get(k, 0.0) for k in set(ammo_keys)), 2)
    magic_total_seed = round(per_seed.get(SMALL_MAGIC_JAR, 0.0) + per_seed.get(LARGE_MAGIC_JAR, 0.0), 2)

    # Analytical net percentages (before Step 6 Nothing trim)
    non_trap = (1.0 - (cfg.step1_trap_pct / 100.0 if traps_on else 0.0))
    keep_non_nothing = 1.0 - (cfg.step6_nothing_pct / 100.0)
    net_trap = (cfg.step1_trap_pct if traps_on else 0.0)
    net_rupee = 100.0 * non_trap * (cfg.step2_rupee_pct / 100.0) * keep_non_nothing
    rem2 = non_trap * (1.0 - cfg.step2_rupee_pct / 100.0)
    net_heart = 100.0 * rem2 * (cfg.step3_heart_cond_pct / 100.0) * keep_non_nothing
    rem3 = rem2 * (1.0 - cfg.step3_heart_cond_pct / 100.0)
    net_magic = 100.0 * rem3 * (cfg.step4_magic_cond_pct / 100.0) * keep_non_nothing
    net_ammo = 100.0 * rem3 * (1.0 - cfg.step4_magic_cond_pct / 100.0) * keep_non_nothing
    net_nothing = 100.0 * non_trap * (cfg.step6_nothing_pct / 100.0)

    return {
        "slots_per_seed": slots_per_seed,
        "per_seed": per_seed,
        "pct_of_slots": pct_of_slots,
        "ammo_total_per_seed": ammo_total_seed,
        "magic_total_per_seed": magic_total_seed,
        "synthetic_rupee_value_per_seed": int(round(syn_rupees)),
        "smithy_total_costs": {
            "low": cost_low,
            "normal": cost_normal,
            "high": cost_high,
        },
        "smithy_coverage_ratio_normal": round(syn_rupees / max(1, cost_normal), 2),
        "net_step_Shares_pct": {
            "Step 1: Extra Ice Traps": round(net_trap, 2),
            "Step 2: Rupees (5r/20r/50r/200r)": round(net_rupee, 2),
            "Step 3: Recovery Hearts": round(net_heart, 2),
            "Step 4: Magic Jars (Small/Large)": round(net_magic, 2),
            "Step 5: Age-Appropriate Ammo": round(net_ammo, 2),
            "Step 6: Remake: Nothing": round(net_nothing, 3),
        },
    }


def generate_filler_drops_code_snippet(cfg: DropTuningConfig) -> str:
    """Render clean integer-threshold ``DetRandom.below(10000)`` code for ``filler_drops.py``."""
    t_ppm = int(round(cfg.step1_trap_pct * 100))
    r_ppm = int(round(cfg.step2_rupee_pct * 100))
    g_cut = int(round(cfg.rupee_gold_200_pct * 10))
    p_cut = g_cut + int(round(cfg.rupee_purple_50_pct * 10))
    red_cut = p_cut + int(round(cfg.rupee_red_20_pct * 10))
    h_ppm = int(round(cfg.step3_heart_cond_pct * 100))
    m_ppm = int(round(cfg.step4_magic_cond_pct * 100))
    ml_ppm = int(round(cfg.magic_large_share_pct * 100))
    n_ppm = int(round(cfg.step6_nothing_pct * 100))

    return f'''# Tuned 6-Step Synthetic Filler Drop Chain (for src/oot_rando/catalog/filler_drops.py)
def roll_synthetic_filler_item(
    rng,
    *,
    ice_traps_enabled: bool = False,
    age: str | None = None,
    form: str = 'world',
    next_trap_fn=None,
) -> str:
    # Step 1: {cfg.step1_trap_pct:.2f}% chance of extra Ice Trap when enabled
    if ice_traps_enabled and rng.below(10000) < {t_ppm}:
        if next_trap_fn is None:
            raise ValueError('next_trap_fn is required when ice_traps_enabled is True.')
        return next_trap_fn(rng)

    # Step 2: {cfg.step2_rupee_pct:.2f}% chance of non-Green Rupee ({cfg.rupee_gold_200_pct:.1f}% 200r, {cfg.rupee_purple_50_pct:.1f}% 50r, {cfg.rupee_red_20_pct:.1f}% 20r, {cfg.rupee_blue_5_pct():.1f}% 5r)
    if rng.below(10000) < {r_ppm}:
        u = rng.below(1000)
        if u < {g_cut}:
            item = 'Rupees (200)'
        elif u < {p_cut}:
            item = 'Rupees (50)'
        elif u < {red_cut}:
            item = 'Rupees (20)'
        else:
            item = 'Rupees (5)'
    # Step 3: {cfg.step3_heart_cond_pct:.1f}% conditional chance of Recovery Heart
    elif rng.below(10000) < {h_ppm}:
        item = 'Recovery Heart'
    # Step 4: {cfg.step4_magic_cond_pct:.1f}% conditional chance of Magic Jar ({cfg.magic_large_share_pct:.1f}% Large)
    elif rng.below(10000) < {m_ppm}:
        item = LARGE_MAGIC_JAR if rng.below(10000) < {ml_ppm} else SMALL_MAGIC_JAR
    # Step 5: Remainder across age-appropriate ammo replenishment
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

    # Step 6: Final {cfg.step6_nothing_pct:.2f}% chance that non-trap reward becomes Nothing
    if rng.below(10000) < {n_ppm}:
        return NOTHING_ITEM
    return item
'''
