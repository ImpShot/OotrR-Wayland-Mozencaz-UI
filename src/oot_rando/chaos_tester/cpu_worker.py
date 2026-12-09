"""Ryzen 9 9950X3D Multi-Process Zero-Copy Worker Pool & World Loader.

Scans the ``.nup`` archive once in the parent process before ``fork`` on Linux (so all 32
workers share the immutable scanned Hyrule maps via OS Copy-on-Write pages with zero
per-seed ``copy.deepcopy`` overhead). Falls back cleanly to ``spawn`` initializer on
Windows/macOS and supports a synthetic NUP-less ``World()`` mode for CI/unit testing.
"""
from __future__ import annotations

import atexit
from collections import Counter
import os
from pathlib import Path
import pickle
import tempfile
import time
import traceback
from typing import Any

from oot_rando.catalog import filler_drops, forging, traps as trap_cat
from oot_rando.catalog.filler_drops import LARGE_MAGIC_JAR, NOTHING_ITEM, SMALL_MAGIC_JAR
from oot_rando.chaos_tester.bytecode import CompiledArchetype, compile_fill_context
from oot_rando.chaos_tester.cuda_backend import PackedArchetypeBlob, pack_archetype_for_cuda
from oot_rando.chaos_tester.schema import minimal_option_diff
from oot_rando.chaos_tester.tuner import DropTuningConfig, SphereTuningConfig
from oot_rando.formats.inspect_nup import Nup
from oot_rando.formats.inspect_resources import dictionaries
from oot_rando.game.extra_sources import scan_world
from oot_rando.game.world_maps import effective_members
from oot_rando.logic.world import World
from oot_rando.patching import npc_soul_adapter
from oot_rando.randomizer import full_randomizer
from oot_rando.randomizer.full_randomizer import FillError

# Shared read-only globals inherited via fork COW (or loaded once per spawned worker)
_WORLD: World | None = None
_GROUPS: dict[str, Any] | None = None
_ENEMIES: list[dict[str, Any]] | None = None
_EXTRA: dict[str, Any] | None = None
_NPCS: list[dict[str, Any]] | None = None
_WORLD_MODE: str = "uninitialized"
_LOADED_NUP_KEY: str | None = None
_SHM_SNAPSHOT_PATH: str | None = None


def load_world_into_globals(nup_path: str | Path | None, force_reload: bool = False) -> dict[str, Any]:
    """Load ``World()`` + ``.nup`` scan once and cache a fast RAM snapshot for ``spawn`` workers."""
    global _WORLD, _GROUPS, _ENEMIES, _EXTRA, _NPCS, _WORLD_MODE, _LOADED_NUP_KEY, _SHM_SNAPSHOT_PATH  # noqa: PLW0603
    resolved_key = str(Path(nup_path).resolve()) if (nup_path and Path(nup_path).is_file()) else "__NO_NUP__"
    if not force_reload and _WORLD is not None and _LOADED_NUP_KEY == resolved_key:
        return {
            "mode": _WORLD_MODE,
            "scan_seconds": 0.0,
            "chest_groups": len(_GROUPS or {}),
            "enemies": len(_ENEMIES or ()),
            "extra_sources": len(_EXTRA or {}),
            "npcs": len(_NPCS or ()),
            "shm_snapshot": _SHM_SNAPSHOT_PATH or "",
        }

    t0 = time.monotonic()
    _WORLD = World()
    if resolved_key != "__NO_NUP__":
        nup = Nup(Path(resolved_key))
        try:
            d = dictionaries(nup)
            members = effective_members(nup)
            maps, _GROUPS, _ENEMIES, _EXTRA = scan_world(nup, d, members)
            _NPCS = npc_soul_adapter.scan_npcs(maps)
        finally:
            nup.stream.close()
        _WORLD_MODE = "nup_full"
    else:
        _GROUPS = {}
        _ENEMIES = []
        _EXTRA = {}
        _NPCS = []
        _WORLD_MODE = "synthetic_no_nup"

    _LOADED_NUP_KEY = resolved_key

    # Write a fast pickle snapshot of ONLY built-in dicts/lists into /dev/shm (never custom classes,
    # so module reloads and frozen PyInstaller executables never hit class-identity PicklingErrors!).
    shm_dir = Path("/dev/shm") if Path("/dev/shm").is_dir() and os.access("/dev/shm", os.W_OK) else Path(tempfile.gettempdir())
    snap_file = shm_dir / f"ootr_chaos_world_{os.getpid()}.pkl"
    payload = (_GROUPS, _ENEMIES, _EXTRA, _NPCS, _WORLD_MODE, _LOADED_NUP_KEY)
    snap_file.write_bytes(pickle.dumps(payload, protocol=pickle.HIGHEST_PROTOCOL))
    _SHM_SNAPSHOT_PATH = str(snap_file)

    def _cleanup_shm(p_str: str = _SHM_SNAPSHOT_PATH) -> None:
        try:
            Path(p_str).unlink(missing_ok=True)
        except OSError:
            pass

    atexit.register(_cleanup_shm)

    elapsed = round(time.monotonic() - t0, 2)
    return {
        "mode": _WORLD_MODE,
        "scan_seconds": elapsed,
        "chest_groups": len(_GROUPS or {}),
        "enemies": len(_ENEMIES or ()),
        "extra_sources": len(_EXTRA or {}),
        "npcs": len(_NPCS or ()),
        "shm_snapshot": _SHM_SNAPSHOT_PATH,
    }


def init_spawned_worker(snapshot_or_nup: str) -> None:
    """Fast worker initializer loading pre-scanned Hyrule world from ``/dev/shm`` RAM snapshot."""
    global _WORLD, _GROUPS, _ENEMIES, _EXTRA, _NPCS, _WORLD_MODE, _LOADED_NUP_KEY  # noqa: PLW0603
    if _WORLD is not None:
        return
    p = Path(snapshot_or_nup) if snapshot_or_nup else None
    if p is not None and p.suffix == ".pkl" and p.is_file():
        _WORLD = World()
        _GROUPS, _ENEMIES, _EXTRA, _NPCS, _WORLD_MODE, _LOADED_NUP_KEY = pickle.loads(p.read_bytes())
    else:
        load_world_into_globals(snapshot_or_nup if snapshot_or_nup else None)


def classify_placed_item(item: str, relevant_hint: set[str] | None = None) -> str:
    if item.startswith("Small Key Ring ("):
        return "logic_key_rings"
    if item.startswith("Boss Key ("):
        return "logic_boss_keys"
    if item.startswith("Small Key ("):
        return "logic_small_keys"
    if item.startswith(("Map (", "Compass (")):
        return "dungeon_map_compass"
    if item.startswith("Soul (Lang:"):
        return "logic_languages"
    if item.startswith("Soul (NPC:"):
        return "logic_npc_souls"
    if item.startswith("Soul ("):
        return "logic_enemy_souls"
    if forging.component_by_name(item) is not None:
        return "logic_forging_parts"
    if item == "Gold Skulltula Token":
        return "logic_skulltula_tokens"
    if item in ("Heart Container", "Piece of Heart", "Double Defense", "Deku Stick Capacity", "Deku Nut Capacity"):
        return "useful_upgrades_hearts"
    if trap_cat.is_trap_item(item):
        return "filler_extra_ice_traps" if "(Extra #" in item else "filler_planned_ice_traps"
    if item == "Rupee (1)":
        return "filler_rupee_green_1"
    if item == "Rupees (5)":
        return "filler_rupee_blue_5"
    if item == "Rupees (20)":
        return "filler_rupee_red_20"
    if item == "Rupees (50)":
        return "filler_rupee_purple_50"
    if item == "Rupees (200)":
        return "filler_rupee_gold_200"
    if item == "Recovery Heart":
        return "filler_recovery_heart"
    if item == SMALL_MAGIC_JAR:
        return "filler_magic_jar_small"
    if item == LARGE_MAGIC_JAR:
        return "filler_magic_jar_large"
    if item == NOTHING_ITEM:
        return "filler_nothing"
    if item.startswith(("Bombs (", "Deku Nuts (", "Deku Seeds (", "Deku Stick (", "Arrows (", "Bombchus (")):
        return "filler_ammo_bundles"
    if relevant_hint and item in relevant_hint:
        return "logic_major_progression"
    if item.startswith("Remake: "):
        return "filler_other"
    return "logic_major_progression"


def _install_task_tunings(task: dict[str, Any]) -> None:
    dt = task.get("drop_tuning")
    st = task.get("sphere_tuning")
    filler_drops.set_active_drop_tuning(DropTuningConfig(**dt) if (isinstance(dt, dict) and dt.get("enabled")) else None)
    full_randomizer.set_active_sphere_tuning(SphereTuningConfig(**st) if (isinstance(st, dict) and st.get("enabled")) else None)


def _clear_task_tunings() -> None:
    filler_drops.set_active_drop_tuning(None)
    full_randomizer.set_active_sphere_tuning(None)


def run_exact_seed_one(task: dict[str, Any]) -> dict[str, Any]:
    """Execute one exact ``full_randomizer.plan()`` (+ optional ``forced`` replay audit)."""
    seed_idx: int = task["seed_idx"]
    seed_key: str = task["seed_key"]
    opts: dict[str, Any] = task["opts"]
    open_forest: bool = task["open_forest"]
    subtag: str = task.get("subtag", "universal")
    verify_replay: bool = bool(task.get("verify_replay", False))
    origin: str = task.get("origin", "cpu_exact")

    t0 = time.monotonic()
    _install_task_tunings(task)
    try:
        plan_res = full_randomizer.plan(
            _WORLD,
            opts,
            _GROUPS,
            _ENEMIES,
            seed_key,
            open_forest,
            extra=_EXTRA,
            npcs=_NPCS,
        )
        placements = plan_res["placements"]
        placed_map = {p["id"]: p["item"] for p in placements}
        attempts = int(plan_res.get("attempts", 1))
        spheres_list = plan_res.get("playthrough", ())
        max_sphere = max((p["sphere"] for p in placements if p.get("sphere") is not None), default=len(spheres_list))
        sphere_count = int(max_sphere) + 1 if placements else 0

        violations: list[str] = []
        for p in placements:
            if not p.get("after"):
                violations.append(f"empty_actor:{p['id']}:{p['item']}")
                if len(violations) >= 5:
                    break

        # Run second-pass independent forced replay when requested OR whenever solver took > 1 attempt
        if verify_replay or attempts > 1:
            rep = full_randomizer.plan(
                _WORLD,
                opts,
                _GROUPS,
                _ENEMIES,
                seed_key,
                open_forest,
                forced=placed_map,
                extra=_EXTRA,
                npcs=_NPCS,
            )
            sphere_count = int(rep["sphere_count"])
            if not rep["beatable"]:
                violations.append("replay_not_beatable")
            if rep["before_adult_missing"]:
                violations.append(f"before_adult_missing:{rep['before_adult_missing']}")
            if rep["unreachable_souls"]:
                violations.append(f"unreachable_souls:{rep['unreachable_souls'][:4]}")
            if opts.get("accessibility") == "full" and rep["unreachable"]:
                violations.append(f"unreachable_locations:{len(rep['unreachable'])}:{rep['unreachable'][:3]}")

        buckets = Counter()
        for it in placed_map.values():
            buckets[classify_placed_item(it)] += 1

        elapsed = round(time.monotonic() - t0, 4)
        status = "invariant_violation" if violations else "passed"
        cov = plan_res.get("coverage", {})

        out: dict[str, Any] = {
            "ok": not violations,
            "status": status,
            "origin": origin,
            "seed_idx": seed_idx,
            "seed_key": seed_key,
            "subtag": subtag,
            "elapsed_s": elapsed,
            "attempts": attempts,
            "swaps": 0,
            "spheres": sphere_count,
            "shuffled_total": int(cov.get("shuffled", len(placements))),
            "in_logic_locations": int(cov.get("in_logic", 0)),
            "souls_count": int(cov.get("souls", 0)),
            "forging_on": bool(opts.get("multi_piece_forging")),
            "standalone_forging": bool(opts.get("multi_piece_forging") and not opts.get("shuffle_chests", True)),
            "item_pool_value": opts.get("item_pool_value", "balanced"),
            "fake_item_traps": opts.get("fake_item_traps", "none"),
            "starting_age": opts.get("starting_age", "child"),
            "open_forest": open_forest,
            "buckets": dict(buckets),
            "violations": violations,
            "option_diff": minimal_option_diff(opts, open_forest),
        }
        if violations or attempts >= 2 or sphere_count >= 42:
            out["opts"] = opts
        return out

    except FillError as exc:
        elapsed = round(time.monotonic() - t0, 4)
        msg = str(exc)
        if "No beatable seed in " in msg:
            status = "solver_exhausted"
            is_hard_bug = True
        elif "Item and chest counts do not match" in msg:
            status = "pool_mismatch"
            is_hard_bug = True
        else:
            status = "precheck_overconstrained"
            is_hard_bug = False
        return {
            "ok": False,
            "is_hard_bug": is_hard_bug,
            "status": status,
            "origin": origin,
            "seed_idx": seed_idx,
            "seed_key": seed_key,
            "subtag": subtag,
            "elapsed_s": elapsed,
            "attempts": 25 if status == "solver_exhausted" else 0,
            "swaps": 0,
            "spheres": 0,
            "forging_on": bool(opts.get("multi_piece_forging")),
            "standalone_forging": bool(opts.get("multi_piece_forging") and not opts.get("shuffle_chests", True)),
            "item_pool_value": opts.get("item_pool_value", "balanced"),
            "fake_item_traps": opts.get("fake_item_traps", "none"),
            "starting_age": opts.get("starting_age", "child"),
            "open_forest": open_forest,
            "error_type": "FillError",
            "error": msg,
            "option_diff": minimal_option_diff(opts, open_forest),
            "opts": opts,
        }
    except Exception as exc:
        elapsed = round(time.monotonic() - t0, 4)
        return {
            "ok": False,
            "is_hard_bug": True,
            "status": "exception",
            "origin": origin,
            "seed_idx": seed_idx,
            "seed_key": seed_key,
            "subtag": subtag,
            "elapsed_s": elapsed,
            "attempts": 0,
            "swaps": 0,
            "spheres": 0,
            "forging_on": bool(opts.get("multi_piece_forging")),
            "standalone_forging": bool(opts.get("multi_piece_forging") and not opts.get("shuffle_chests", True)),
            "item_pool_value": opts.get("item_pool_value", "balanced"),
            "fake_item_traps": opts.get("fake_item_traps", "none"),
            "starting_age": opts.get("starting_age", "child"),
            "open_forest": open_forest,
            "error_type": type(exc).__name__,
            "error": f"{type(exc).__name__}: {exc}",
            "traceback": traceback.format_exc(limit=8),
            "option_diff": minimal_option_diff(opts, open_forest),
            "opts": opts,
        }
    finally:
        _clear_task_tunings()


def run_exact_seed_batch(tasks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Run a micro-batch of exact Python seeds inside a worker process."""
    return [run_exact_seed_one(t) for t in tasks]


def compile_archetype_worker(task: dict[str, Any]) -> dict[str, Any]:
    """Prepare a ``FillContext`` and compile its RPN bytecode + CUDA binary blob in a worker."""
    arch_id: int = task["arch_id"]
    seed_key: str = task["seed_key"]
    opts: dict[str, Any] = task["opts"]
    open_forest: bool = task["open_forest"]
    subtag: str = task.get("subtag", "universal")
    t0 = time.monotonic()
    _install_task_tunings(task)
    try:
        c = full_randomizer.prepare(
            _WORLD,
            opts,
            _GROUPS,
            _ENEMIES,
            seed_key,
            open_forest,
            extra=_EXTRA,
            npcs=_NPCS,
        )
        arch: CompiledArchetype = compile_fill_context(
            c,
            archetype_id=arch_id,
            seed_key_template=seed_key,
            subtag=subtag,
        )
        packed: PackedArchetypeBlob = pack_archetype_for_cuda(arch)
        pool_buckets = Counter(classify_placed_item(it, c.relevant) for it in c.pool)
        return {
            "ok": True,
            "arch_id": arch_id,
            "compile_s": round(time.monotonic() - t0, 4),
            "arch": arch,
            "blob": packed.blob,
            "pool_buckets": dict(pool_buckets),
            "shuffled_total": len(c.shuffled),
            "in_logic_locations": len(c.logic_locations),
            "souls_count": len(c.souls["items"]),
        }
    except FillError as exc:
        msg = str(exc)
        return {
            "ok": False,
            "status": "precheck_overconstrained" if "No beatable seed" not in msg else "solver_exhausted",
            "arch_id": arch_id,
            "seed_key": seed_key,
            "subtag": subtag,
            "compile_s": round(time.monotonic() - t0, 4),
            "error_type": "FillError",
            "error": msg,
            "opts": opts,
            "open_forest": open_forest,
            "option_diff": minimal_option_diff(opts, open_forest),
        }
    except Exception as exc:
        return {
            "ok": False,
            "status": "exception",
            "arch_id": arch_id,
            "seed_key": seed_key,
            "subtag": subtag,
            "compile_s": round(time.monotonic() - t0, 4),
            "error_type": type(exc).__name__,
            "error": f"{type(exc).__name__}: {exc}",
            "traceback": traceback.format_exc(limit=8),
            "opts": opts,
            "open_forest": open_forest,
            "option_diff": minimal_option_diff(opts, open_forest),
        }
    finally:
        _clear_task_tunings()
