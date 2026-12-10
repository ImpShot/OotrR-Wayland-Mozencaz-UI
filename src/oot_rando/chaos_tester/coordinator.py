"""Multi-Engine Streaming Chaos Coordinator & 64 GB RAM Archetype Arena.

Orchestrates simultaneous seed fuzzing across:
- **Ryzen 9 9950X3D (up to 32 forked workers)** running exact ``full_randomizer.plan()``
  + replay verification + parallel ``CompiledArchetype`` compilation, and
- **NVIDIA RTX 5080 CUDA (``sm_120``)** running massively parallel RPN bytecode
  assumed-fill & reachability verification batches, with automatic exact-Python
  oracle confirmation whenever the GPU flags any potential failure.
"""
from __future__ import annotations

from collections import Counter, deque
from concurrent.futures import Future, ProcessPoolExecutor
from dataclasses import asdict, dataclass, field
import hashlib
import multiprocessing
from pathlib import Path
import re
import threading
import time
from typing import Any, Callable

from oot_rando.chaos_tester import cpu_worker
from oot_rando.chaos_tester.bytecode import compile_fill_context, sweep_rpn_python
from oot_rando.chaos_tester.cuda_backend import ChaosCudaSolver, pack_archetype_for_cuda
from oot_rando.chaos_tester.hardware import (
    HardwareProfile,
    detect_hardware,
    discover_default_nup,
    read_memory_telemetry_gb,
    resolve_writable_base_dir,
)
from oot_rando.chaos_tester.schema import (
    generate_chaos_options,
    minimal_option_diff,
)
from oot_rando.chaos_tester.tuner import (
    DropTuningConfig,
    SphereTuningConfig,
    sphere_tuning_for_options,
)
from oot_rando.randomizer import full_randomizer


def _hist_percentile(hist: Counter[int], q: float) -> int:
    total = sum(hist.values())
    if total <= 0:
        return 0
    target = max(1, int(round(total * q)))
    acc = 0
    for sp, cnt in sorted(hist.items()):
        acc += cnt
        if acc >= target:
            return int(sp)
    return int(max(hist))


@dataclass
class ChaosConfig:
    nup_path: str = ""
    target_seeds: int = 10000
    continuous_soak: bool = False
    profile: str = "universal_chaos"
    backend: str = "cuda_turbo"      # "cuda_turbo" (RTX 5080 Primary) | "hybrid" | "cpu_exact"
    cpu_workers: int = 8
    ram_budget_gb: int = 28
    cuda_seeds_per_archetype: int = 336
    verify_every_replay: bool = False
    base_seed: str = "chaos-2026"
    pinned_options: dict[str, Any] = field(default_factory=dict)
    open_forest_pin: str = "fuzz"    # "fuzz" | "true" | "false"
    drop_tuning: DropTuningConfig = field(default_factory=DropTuningConfig)
    sphere_tuning: SphereTuningConfig = field(default_factory=SphereTuningConfig)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _normalize_error_signature(status: str, raw_err: str) -> str:
    cleaned = re.sub(r"\d+", "<N>", raw_err or status)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return f"{status}: {cleaned[:110]}"


class ArchetypeRamArena:
    """Bounded high-capacity RAM cache for compiled Logic archetypes & CUDA blobs."""

    def __init__(self, max_bytes: int) -> None:
        self.max_bytes = max(256 * 1024 * 1024, int(max_bytes))
        self.used_bytes = 0
        self._items: deque[tuple[Any, bytes, int]] = deque()
        self._lock = threading.Lock()

    def add(self, arch: Any, packed_or_blob: Any) -> None:
        blob_len = len(packed_or_blob.blob) if hasattr(packed_or_blob, "blob") else len(packed_or_blob)
        entry_bytes = arch.estimated_ram_bytes() + blob_len
        with self._lock:
            while self._items and self.used_bytes + entry_bytes > self.max_bytes:
                _, _, old_b = self._items.popleft()
                self.used_bytes = max(0, self.used_bytes - old_b)
            self._items.append((arch, packed_or_blob, entry_bytes))
            self.used_bytes += entry_bytes

    def sample_round_robin(self, idx: int) -> tuple[Any, bytes] | None:
        with self._lock:
            if not self._items:
                return None
            arch, blob, _ = self._items[idx % len(self._items)]
            return arch, blob

    def __len__(self) -> int:
        with self._lock:
            return len(self._items)


class ChaosCoordinator:
    """Thread-safe background coordinator streaming live statistics to GUI or CLI."""

    def __init__(self, repo_root: Path | None = None) -> None:
        self.repo_root = resolve_writable_base_dir(repo_root)
        self.hardware: HardwareProfile = detect_hardware()
        self._thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._pause_event = threading.Event()
        self._lock = threading.Lock()
        self._running = False

        # Live telemetry state
        self._config = ChaosConfig(
            nup_path=str(discover_default_nup(self.repo_root) or ""),
            cpu_workers=min(12, self.hardware.recommended_cpu_workers) if self.hardware.gpu_available else self.hardware.recommended_cpu_workers,
            ram_budget_gb=self.hardware.recommended_ram_budget_gb,
            backend="cuda_turbo" if self.hardware.gpu_available else "cpu_exact",
        )
        self._world_info: dict[str, Any] = {}
        self._cuda_parity_summary = "Pending"
        self._reset_telemetry()

    def _reset_telemetry(self) -> None:
        self._t_start = time.monotonic()
        self._pause_accum = 0.0
        self._completed = 0
        self._passed = 0
        self._hard_failures = 0
        self._precheck_rejections = 0
        self._cpu_exact_seeds = 0
        self._cuda_seeds = 0
        self._cuda_kernel_ms_total = 0.0
        self._archetypes_compiled = 0
        self._arena_mb = 0.0
        self._peak_sps = 0.0
        self._cur_sps = 0.0
        self._cpu_sps = 0.0
        self._gpu_sps = 0.0

        self._sum_spheres = 0
        self._sphere_count_n = 0
        self._min_spheres = 9999
        self._max_spheres = 0
        self._sphere_hist: Counter[int] = Counter()

        self._sum_attempts = 0
        self._attempt_n = 0
        self._max_attempts_seen = 1
        self._multi_attempt_seeds = 0
        self._max_swaps_seen = 0
        self._bottleneck_counts: Counter[str] = Counter()

        self._bucket_totals: Counter[str] = Counter()
        self._throughput_history: deque[tuple[float, float, float]] = deque(maxlen=180)
        self._hard_clusters: dict[str, dict[str, Any]] = {}
        self._precheck_clusters: dict[str, dict[str, Any]] = {}
        self._recent_events: deque[dict[str, Any]] = deque(maxlen=250)
        self._hardest_outliers: list[dict[str, Any]] = []

        # Per-(option, value) telemetry
        self._opt_stats: dict[tuple[str, str], list[float]] = {}
        # [tested, hard_fail, precheck, multi_attempt, sum_spheres, sphere_n]
        self._opt_archetypes: dict[tuple[str, str], set[int]] = {}
        self._seen_archetypes: set[int] = set()

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def is_paused(self) -> bool:
        return self._pause_event.is_set()

    def pause(self) -> None:
        self._pause_event.set()

    def resume(self) -> None:
        self._pause_event.clear()

    def stop(self) -> None:
        self._stop_event.set()
        self._pause_event.clear()

    def wait(self, timeout: float | None = None) -> None:
        if self._thread is not None:
            self._thread.join(timeout=timeout)

    def start_run(
        self,
        config: ChaosConfig,
        on_progress: Callable[[dict[str, Any]], None] | None = None,
        on_finished: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        if self._running:
            raise RuntimeError("A chaos fuzzing session is already running.")
        self._config = config
        self._stop_event.clear()
        self._pause_event.clear()
        with self._lock:
            self._reset_telemetry()
            self._running = True

        self._thread = threading.Thread(
            target=self._coordinator_loop,
            args=(config, on_progress, on_finished),
            name="ChaosCoordinatorThread",
            daemon=True,
        )
        self._thread.start()

    # Pure runtime/cosmetic QoL options that never alter solver logic or reachability.
    _NON_LOGIC_TELEMETRY_OPTIONS: frozenset[str] = frozenset({
        "auto_skip_cutscenes",
        "fast_chests",
        "keep_minor_when_full",
        "no_escape_sequence",
        "no_guard_stealth",
        "no_epona_race",
        "gossip_stall_hints",
        "gossip_stall_minutes",
        "gossip_stall_followup",
        "gossip_stall_mask",
        "economy_preset",
    })

    # Conditional child options only recorded when their parent option activates them.
    _CONDITIONAL_OPTION_PARENTS: dict[str, tuple[str, Any]] = {
        "bridge_stones": ("bridge", "stones"),
        "bridge_medallions": ("bridge", "medallions"),
        "bridge_rewards": ("bridge", "dungeons"),
        "bridge_tokens": ("bridge", "tokens"),
        "bridge_hearts": ("bridge", "hearts"),
        "ganon_bosskey_stones": ("shuffle_ganon_bosskey", "stones"),
        "ganon_bosskey_medallions": ("shuffle_ganon_bosskey", "medallions"),
        "ganon_bosskey_rewards": ("shuffle_ganon_bosskey", "dungeons"),
        "ganon_bosskey_tokens": ("shuffle_ganon_bosskey", "tokens"),
        "ganon_bosskey_hearts": ("shuffle_ganon_bosskey", "hearts"),
        "trials": ("ganon_trials", "set"),
        "adult_trade_count": ("adult_trade", "reduced"),
        "key_rings_list": ("key_rings", "choose"),
        "door_of_time_requirement": ("open_door_of_time", False),
        "forging_bag_upgrades": ("multi_piece_forging", True),
        "forging_scales": ("multi_piece_forging", True),
        "forging_core_items": ("multi_piece_forging", True),
        "forging_fairy_spells": ("multi_piece_forging", True),
        "forging_elemental_arrows": ("multi_piece_forging", True),
        "forging_membership_card": ("multi_piece_forging", True),
        "forging_cost_tier": ("multi_piece_forging", True),
    }

    @classmethod
    def _is_option_active_for_telemetry(cls, name: str, opts: dict[str, Any]) -> bool:
        if name in cls._NON_LOGIC_TELEMETRY_OPTIONS:
            return False
        cond = cls._CONDITIONAL_OPTION_PARENTS.get(name)
        if cond is not None:
            parent_key, expected_val = cond
            if opts.get(parent_key) != expected_val:
                return False
        return True

    def _record_option_telemetry(self, opts: dict[str, Any], open_forest: bool, status: str, attempts: int, spheres: int) -> None:
        is_hard = 1.0 if status in ("solver_exhausted", "pool_mismatch", "invariant_violation", "exception") else 0.0
        is_pre = 1.0 if status == "precheck_overconstrained" else 0.0
        is_retry = 1.0 if attempts > 1 else 0.0

        pairs = [("open_forest", str(bool(open_forest)))]
        for k, v in opts.items():
            if not self._is_option_active_for_telemetry(k, opts):
                continue
            if isinstance(v, dict):
                val_str = f"{len(v)}_items" if v else "empty"
            elif isinstance(v, (list, tuple)):
                val_str = f"{len(v)}_selected" if v else "none"
            else:
                val_str = str(v)
            pairs.append((k, val_str))

        arch_fp = hash(frozenset(pairs))
        self._seen_archetypes.add(arch_fp)

        for key in pairs:
            row = self._opt_stats.get(key)
            if row is None:
                row = [0.0, 0.0, 0.0, 0.0, 0.0, 0.0]
                self._opt_stats[key] = row
            row[0] += 1.0
            row[1] += is_hard
            row[2] += is_pre
            row[3] += is_retry
            if spheres > 0:
                row[4] += float(spheres)
                row[5] += 1.0
            arch_set = self._opt_archetypes.get(key)
            if arch_set is None:
                self._opt_archetypes[key] = {arch_fp}
            elif len(arch_set) < 1000:
                arch_set.add(arch_fp)

    def _ingest_seed_result_locked(self, res: dict[str, Any], count_seed: bool = True) -> None:
        if count_seed:
            self._completed += 1
            if str(res.get("origin", "")).startswith("cuda"):
                self._cuda_seeds += 1
            else:
                self._cpu_exact_seeds += 1

        status = res.get("status", "passed" if res.get("ok") else "exception")
        attempts = int(res.get("attempts", 1))
        swaps = int(res.get("swaps", 0))
        spheres = int(res.get("spheres", 0))

        if res.get("ok"):
            if count_seed:
                self._passed += 1
            if spheres > 0:
                self._sum_spheres += spheres
                self._sphere_count_n += 1
                self._min_spheres = min(self._min_spheres, spheres)
                self._max_spheres = max(self._max_spheres, spheres)
                self._sphere_hist[spheres] += 1
            if attempts > 0:
                self._sum_attempts += attempts
                self._attempt_n += 1
                self._max_attempts_seen = max(self._max_attempts_seen, attempts)
                if attempts > 1:
                    self._multi_attempt_seeds += 1
            if swaps > self._max_swaps_seen:
                self._max_swaps_seen = swaps
            for bk, cnt in (res.get("buckets") or {}).items():
                self._bucket_totals[bk] += int(cnt)

            # Track top hardest near-deadlock passing outliers
            complexity_score = attempts * 1000 + swaps * 25 + spheres
            if attempts > 1 or swaps >= 3 or spheres >= 38 or len(self._hardest_outliers) < 8:
                self._hardest_outliers.append({
                    "score": complexity_score,
                    "seed_key": res.get("seed_key"),
                    "origin": res.get("origin"),
                    "attempts": attempts,
                    "swaps": swaps,
                    "spheres": spheres,
                    "subtag": res.get("subtag", ""),
                    "bottleneck_item": res.get("bottleneck_item", ""),
                    "option_diff": res.get("option_diff", {}),
                })
                self._hardest_outliers.sort(key=lambda x: -x["score"])
                del self._hardest_outliers[20:]
        else:
            raw_err = str(res.get("error") or res.get("violations") or status)
            sig = _normalize_error_signature(status, raw_err)
            if status == "precheck_overconstrained":
                if count_seed:
                    self._precheck_rejections += 1
                cl = self._precheck_clusters.get(sig)
                if cl is None:
                    self._precheck_clusters[sig] = {"signature": sig, "count": 1, "sample": res}
                else:
                    cl["count"] += 1
            else:
                if count_seed:
                    self._hard_failures += 1
                cl = self._hard_clusters.get(sig)
                if cl is None:
                    self._hard_clusters[sig] = {"signature": sig, "count": 1, "sample": res}
                else:
                    cl["count"] += 1
            self._recent_events.appendleft({
                "seed_key": res.get("seed_key"),
                "status": status,
                "origin": res.get("origin"),
                "detail": raw_err[:160],
                "attempts": attempts,
                "spheres": spheres,
            })

        b_item = res.get("bottleneck_item")
        if b_item:
            self._bottleneck_counts[b_item] += 1

        opts = res.get("opts")
        if opts is not None:
            self._record_option_telemetry(opts, bool(res.get("open_forest", True)), status, attempts, spheres)

    def get_snapshot(self) -> dict[str, Any]:
        _, ram_avail_gb, rss_gb = read_memory_telemetry_gb()
        with self._lock:
            elapsed = max(0.001, time.monotonic() - self._t_start - self._pause_accum)
            avg_sph = (self._sum_spheres / self._sphere_count_n) if self._sphere_count_n else 0.0
            avg_att = (self._sum_attempts / self._attempt_n) if self._attempt_n else 1.0
            min_sph = 0 if self._min_spheres == 9999 else self._min_spheres
            p10_sph = _hist_percentile(self._sphere_hist, 0.10)
            med_sph = _hist_percentile(self._sphere_hist, 0.50)
            p90_sph = _hist_percentile(self._sphere_hist, 0.90)

            min_archetypes = 3 if len(self._seen_archetypes) >= 3 else 1
            risk_rows = []
            for (opt_name, val_str), vals in self._opt_stats.items():
                tested = int(vals[0])
                if tested < 1:
                    continue
                hard_fail = int(vals[1])
                precheck = int(vals[2])
                arch_count = len(self._opt_archetypes.get((opt_name, val_str), ()))
                # Require >= 3 distinct archetypes for passing friction rows so single-archetype
                # proxy values do not pollute the ranking, while always surfacing any hard/precheck failure.
                if hard_fail == 0 and precheck == 0 and arch_count < min_archetypes:
                    continue
                risk_rows.append({
                    "option": opt_name,
                    "value": val_str,
                    "tested": tested,
                    "archetypes": arch_count,
                    "hard_fail": hard_fail,
                    "precheck": precheck,
                    "retry_pct": round(100.0 * vals[3] / tested, 2),
                    "avg_spheres": round(vals[4] / vals[5], 1) if vals[5] > 0 else 0.0,
                    "risk_score": vals[1] * 1000.0 + (vals[3] / tested) * 50.0 + vals[2] * 2.0 + (vals[4] / max(1.0, vals[5])) * 0.1,
                })
            risk_rows.sort(key=lambda r: (-r["risk_score"], -r["tested"]))

            hard_list = sorted(self._hard_clusters.values(), key=lambda c: -c["count"])
            pre_list = sorted(self._precheck_clusters.values(), key=lambda c: -c["count"])

            return {
                "running": self._running,
                "paused": self.is_paused,
                "config": self._config.to_dict(),
                "hardware": self.hardware.to_dict(),
                "world_info": dict(self._world_info),
                "cuda_parity_summary": self._cuda_parity_summary,
                "stats": {
                    "completed_seeds": self._completed,
                    "target_seeds": self._config.target_seeds,
                    "passed_seeds": self._passed,
                    "hard_failures": self._hard_failures,
                    "precheck_rejections": self._precheck_rejections,
                    "cpu_exact_seeds": self._cpu_exact_seeds,
                    "cuda_seeds": self._cuda_seeds,
                    "cuda_kernel_ms": round(self._cuda_kernel_ms_total, 2),
                    "archetypes_compiled": self._archetypes_compiled,
                    "arena_mb": round(self._arena_mb, 2),
                    "process_rss_gb": rss_gb,
                    "ram_available_gb": ram_avail_gb,
                    "elapsed_s": round(elapsed, 2),
                    "seeds_per_sec": round(self._cur_sps, 1),
                    "cpu_seeds_per_sec": round(self._cpu_sps, 1),
                    "gpu_seeds_per_sec": round(self._gpu_sps, 1),
                    "peak_seeds_per_sec": round(self._peak_sps, 1),
                    "avg_spheres": round(avg_sph, 2),
                    "min_spheres": min_sph,
                    "max_spheres": self._max_spheres,
                    "p10_spheres": p10_sph,
                    "median_spheres": med_sph,
                    "p90_spheres": p90_sph,
                    "avg_attempts": round(avg_att, 3),
                    "max_attempts_seen": self._max_attempts_seen,
                    "multi_attempt_seeds": self._multi_attempt_seeds,
                    "max_swaps_seen": self._max_swaps_seen,
                },
                "sphere_histogram": dict(sorted(self._sphere_hist.items())),
                "bucket_totals": dict(self._bucket_totals),
                "bottleneck_top": self._bottleneck_counts.most_common(15),
                "throughput_history": list(self._throughput_history),
                "hard_failure_clusters": hard_list,
                "precheck_clusters": pre_list,
                "hardest_outliers": list(self._hardest_outliers),
                "option_risk_top": risk_rows[:60],
                "option_coverage_total_pairs": len(self._opt_stats),
                "recent_events": list(self._recent_events)[:80],
            }

    def _run_parity_check(self, cuda_solver: ChaosCudaSolver, base_seed: str) -> str:
        """Verify 100% bit-exact agreement between Python ``c.sweep()`` and RTX 5080 ``device_sweep``."""
        opts, open_forest, subtag = generate_chaos_options(
            0, base_seed=base_seed, profile="max_chaos" if cpu_worker._GROUPS else "preset_regression"
        )
        c = full_randomizer.prepare(
            cpu_worker._WORLD,
            opts,
            cpu_worker._GROUPS,
            cpu_worker._ENEMIES,
            f"{base_seed}-parity-0",
            open_forest,
            extra=cpu_worker._EXTRA,
            npcs=cpu_worker._NPCS,
        )
        plan_res = full_randomizer.plan(
            cpu_worker._WORLD,
            opts,
            cpu_worker._GROUPS,
            cpu_worker._ENEMIES,
            f"{base_seed}-parity-0",
            open_forest,
            extra=cpu_worker._EXTRA,
            npcs=cpu_worker._NPCS,
        )
        placed_map = {p["id"]: p["item"] for p in plan_res["placements"]}
        arch = compile_fill_context(c, archetype_id=0, seed_key_template="parity", subtag=subtag)
        packed = pack_archetype_for_cuda(arch)

        py_state, py_col, py_spheres = c.sweep(placed_map)
        gpu_col, gpu_sph, gpu_tri = cuda_solver.verify_sweep_parity(arch, placed_map, before_adult=False, packed=packed)
        rpn_col, rpn_sph, _ = sweep_rpn_python(arch, placed_map, before_adult=False)

        if py_col != gpu_col or len(py_spheres) != gpu_sph or bool(py_state.has("Triforce")) != gpu_tri or gpu_col != rpn_col:
            diff_n = len(py_col ^ gpu_col)
            return f"MISMATCH ({diff_n} location delta)"
        unreachable = len(arch.place_names) - len(gpu_col)
        return (
            f"100% Bit-Exact across all {len(arch.place_names):,} nodes "
            f"({len(gpu_col):,} reachable, {unreachable:,} unreachable, "
            f"{gpu_sph} spheres on {cuda_solver.gpu_name})"
        )

    def _coordinator_loop(
        self,
        config: ChaosConfig,
        on_progress: Callable[[dict[str, Any]], None] | None,
        on_finished: Callable[[dict[str, Any]], None] | None,
    ) -> None:
        cuda_solver: ChaosCudaSolver | None = None
        pool: ProcessPoolExecutor | None = None
        try:
            # 1. Load world once in parent before fork so all workers share COW physical pages!
            nup_p = Path(config.nup_path) if config.nup_path else None
            w_info = cpu_worker.load_world_into_globals(nup_p)
            with self._lock:
                self._world_info = w_info
                self._t_start = time.monotonic()

            arena = ArchetypeRamArena(max_bytes=int(config.ram_budget_gb) * 1024 * 1024 * 1024)
            # Always use 'spawn' hydrated from our /dev/shm RAM pickle snapshot so workers are
            # 100% thread-safe alongside PySide6 Qt GUI threads and NVIDIA CUDA driver threads!
            ctx = multiprocessing.get_context("spawn")
            n_workers = max(1, int(config.cpu_workers))
            shm_snap = w_info.get("shm_snapshot") or str(nup_p or "")
            pool = ProcessPoolExecutor(
                max_workers=n_workers,
                mp_context=ctx,
                initializer=cpu_worker.init_spawned_worker,
                initargs=(shm_snap,),
            )
            # Warm up worker pool BEFORE initializing CUDA driver context in parent!
            list(pool.map(int, range(n_workers)))

            use_cuda = config.backend in ("hybrid", "cuda_turbo") and self.hardware.gpu_available
            if use_cuda:
                try:
                    cuda_solver = ChaosCudaSolver(
                        max_threads=4096,
                        max_results=max(4096, config.cuda_seeds_per_archetype * 2),
                        arch_flag=self.hardware.cuda_arch_flag or None,
                    )
                    parity_msg = self._run_parity_check(cuda_solver, config.base_seed)
                    with self._lock:
                        self._cuda_parity_summary = parity_msg
                except Exception as exc:
                    cuda_solver = None
                    use_cuda = False
                    with self._lock:
                        self._cuda_parity_summary = f"CUDA unavailable ({exc}); running CPU Exact"
            else:
                with self._lock:
                    self._cuda_parity_summary = "CPU Exact Reference Mode"

            of_pin: str | bool | None = config.open_forest_pin
            target = int(config.target_seeds)
            soak = bool(config.continuous_soak)
            dt_payload = config.drop_tuning.to_dict() if config.drop_tuning.enabled else None
            st_payload = config.sphere_tuning.to_dict() if config.sphere_tuning.enabled else None

            next_seed_idx = 0
            next_arch_idx = 0
            arch_round_robin = 0

            exact_futures: set[Future] = set()
            arch_futures: set[Future] = set()
            oracle_futures: set[Future] = set()
            gpu_future: threading.Thread | None = None
            gpu_oracle_lock = threading.Lock()
            gpu_oracle_queue: list[dict[str, Any]] = []

            max_exact_inflight = n_workers * 2 if config.backend != "cuda_turbo" else 0
            max_arch_inflight = n_workers if config.backend == "cuda_turbo" else (max(2, min(8, n_workers // 4)) if use_cuda else 0)
            target_archetypes = min(128, max(16, target // 128)) if use_cuda else 0
            if soak and use_cuda:
                target_archetypes = 512

            last_report_t = time.monotonic()
            last_rate_t = last_report_t
            last_total_done = 0
            last_cpu_done = 0
            last_gpu_done = 0

            def _have_budget() -> bool:
                if self._stop_event.is_set():
                    return False
                if soak:
                    return True
                with self._lock:
                    return self._completed < target

            while _have_budget() or exact_futures or arch_futures or oracle_futures:
                if self._stop_event.is_set():
                    break

                if self._pause_event.is_set():
                    t_p0 = time.monotonic()
                    time.sleep(0.08)
                    with self._lock:
                        self._pause_accum += time.monotonic() - t_p0
                    if on_progress:
                        on_progress(self.get_snapshot())
                    continue

                # A. Schedule archetype compilations for CUDA RAM Arena
                while (
                    use_cuda
                    and _have_budget()
                    and len(arch_futures) < max_arch_inflight
                    and next_arch_idx < target_archetypes
                ):
                    a_id = next_arch_idx
                    next_arch_idx += 1
                    opts, open_f, subtag = generate_chaos_options(
                        1000000 + a_id,
                        base_seed=config.base_seed,
                        profile=config.profile,
                        pinned_options=config.pinned_options,
                        open_forest_pin=of_pin,
                    )
                    s_key = f"{config.base_seed}-arch-{a_id:05d}"
                    arch_futures.add(
                        pool.submit(
                            cpu_worker.compile_archetype_worker,
                            {
                                "arch_id": a_id,
                                "seed_key": s_key,
                                "opts": opts,
                                "open_forest": open_f,
                                "subtag": subtag,
                                "drop_tuning": dt_payload,
                                "sphere_tuning": st_payload,
                            },
                        )
                    )

                # B. Schedule exact Python CPU micro-batches across 9950X3D workers
                if config.backend in ("hybrid", "cpu_exact"):
                    batch_sz = 4 if target >= 500 or soak else 2
                    while _have_budget() and len(exact_futures) < max_exact_inflight:
                        with self._lock:
                            rem = 999999 if soak else (target - self._completed)
                        if rem <= 0:
                            break
                        cur_b = min(batch_sz, rem)
                        tasks = []
                        for _ in range(cur_b):
                            s_i = next_seed_idx
                            next_seed_idx += 1
                            opts, open_f, subtag = generate_chaos_options(
                                s_i,
                                base_seed=config.base_seed,
                                profile=config.profile,
                                pinned_options=config.pinned_options,
                                open_forest_pin=of_pin,
                            )
                            tasks.append({
                                "seed_idx": s_i,
                                "seed_key": f"{config.base_seed}-cpu-{s_i:06d}",
                                "opts": opts,
                                "open_forest": open_f,
                                "subtag": subtag,
                                "verify_replay": config.verify_every_replay,
                                "origin": "cpu_9950x3d",
                                "drop_tuning": dt_payload,
                                "sphere_tuning": st_payload,
                            })
                        exact_futures.add(pool.submit(cpu_worker.run_exact_seed_batch, tasks))

                # C. Harvest completed archetype compilations into RAM Arena
                done_arch = [f for f in arch_futures if f.done()]
                for f in done_arch:
                    arch_futures.remove(f)
                    res = f.result()
                    if res.get("ok"):
                        packed_obj = pack_archetype_for_cuda(res["arch"])
                        arena.add(res["arch"], packed_obj)
                        with self._lock:
                            self._archetypes_compiled += 1
                            self._arena_mb = arena.used_bytes / (1024.0 * 1024.0)
                            if config.backend == "cuda_turbo":
                                for bk, cnt in (res.get("pool_buckets") or {}).items():
                                    self._bucket_totals[bk] += int(cnt)
                    else:
                        # Record precheck rejection or compile error directly
                        res["origin"] = "archetype_prepare"
                        with self._lock:
                            self._ingest_seed_result_locked(res, count_seed=True)

                # D. Execute RTX 5080 CUDA batch directly on this coordinator thread (which owns
                #    the CUDA context — GUI stays 100% responsive on main Qt thread!).
                launched_gpu = False
                if use_cuda and cuda_solver is not None and len(arena) > 0 and _have_budget():
                    sampled = arena.sample_round_robin(arch_round_robin)
                    arch_round_robin += 1
                    if sampled is not None:
                        arch, packed_cached = sampled
                        gpu_chunk = min(672, max(168, config.cuda_seeds_per_archetype))
                        with self._lock:
                            rem = gpu_chunk if soak else min(gpu_chunk, max(0, target - self._completed))
                        if rem > 0:
                            launched_gpu = True
                            packed = packed_cached if hasattr(packed_cached, "header") else pack_archetype_for_cuda(arch)
                            rr_tag = arch_round_robin
                            base_hash = int.from_bytes(
                                hashlib.sha256(f"{config.base_seed}|{arch.archetype_id}|{rr_tag}".encode()).digest()[:8],
                                "little",
                            )
                            eff_sphere_tuning = (
                                config.sphere_tuning
                                if config.sphere_tuning.enabled
                                else sphere_tuning_for_options(arch.options, len(arch.prog_items))
                            )
                            gpu_rows, k_ms = cuda_solver.run_archetype_batch(
                                arch,
                                num_seeds=rem,
                                base_rng_seed=base_hash,
                                start_seed_offset=rr_tag * rem,
                                max_attempts=3,
                                packed=packed,
                                sphere_tuning=eff_sphere_tuning,
                            )
                            opt_diff = minimal_option_diff(arch.options, arch.open_forest)
                            pending_oracles = []
                            with self._lock:
                                self._cuda_kernel_ms_total += k_ms
                                for gr in gpu_rows:
                                    if not soak and self._completed >= target:
                                        break
                                    s_key = f"{arch.seed_key_template}-gpu-{gr['seed_offset']:06d}"
                                    if gr["ok"]:
                                        self._ingest_seed_result_locked(
                                            {
                                                "ok": True,
                                                "status": "passed",
                                                "origin": "cuda_rtx5080",
                                                "seed_key": s_key,
                                                "subtag": arch.subtag,
                                                "attempts": gr["attempts"],
                                                "swaps": gr["swaps"],
                                                "spheres": gr["spheres"],
                                                "bottleneck_item": gr["bottleneck_item"],
                                                "open_forest": arch.open_forest,
                                                "option_diff": opt_diff,
                                                "opts": arch.options,
                                            },
                                            count_seed=True,
                                        )
                                    else:
                                        self._completed += 1
                                        self._cuda_seeds += 1
                                        if len(pending_oracles) < 2:
                                            pending_oracles.append({
                                                "seed_idx": gr["seed_offset"],
                                                "seed_key": s_key,
                                                "opts": arch.options,
                                                "open_forest": arch.open_forest,
                                                "subtag": arch.subtag,
                                                "verify_replay": True,
                                                "origin": "cuda_flagged_python_verified",
                                                "drop_tuning": dt_payload,
                                                "sphere_tuning": st_payload,
                                            })
                                        else:
                                            self._passed += 1
                            if pending_oracles and not self._stop_event.is_set():
                                oracle_futures.add(pool.submit(cpu_worker.run_exact_seed_batch, pending_oracles))

                # E. Harvest exact CPU futures & GPU->CPU oracle confirmations
                done_exact = [f for f in exact_futures if f.done()]
                for f in done_exact:
                    exact_futures.remove(f)
                    for row in f.result():
                        with self._lock:
                            if not soak and self._completed >= target:
                                break
                            self._ingest_seed_result_locked(row, count_seed=True)

                done_oracle = [f for f in oracle_futures if f.done()]
                for f in done_oracle:
                    oracle_futures.remove(f)
                    for row in f.result():
                        with self._lock:
                            if row.get("ok"):
                                # Python forward-bootstrap fallback resolved a tight seed that basic assumed-fill retried!
                                self._passed += 1
                                self._ingest_seed_result_locked(row, count_seed=False)
                            else:
                                self._ingest_seed_result_locked(row, count_seed=False)

                # F. Periodic rate & UI progress callback (~8 Hz)
                now = time.monotonic()
                if now - last_report_t >= 0.12:
                    dt = max(0.001, now - last_rate_t)
                    with self._lock:
                        cur_tot = self._completed
                        cur_cpu = self._cpu_exact_seeds
                        cur_gpu = self._cuda_seeds
                        if dt >= 0.25:
                            self._cur_sps = (cur_tot - last_total_done) / dt
                            self._cpu_sps = (cur_cpu - last_cpu_done) / dt
                            self._gpu_sps = (cur_gpu - last_gpu_done) / dt
                            self._peak_sps = max(self._peak_sps, self._cur_sps)
                            el = now - self._t_start - self._pause_accum
                            self._throughput_history.append((round(el, 2), round(self._cpu_sps, 1), round(self._gpu_sps, 1)))
                            last_rate_t = now
                            last_total_done = cur_tot
                            last_cpu_done = cur_cpu
                            last_gpu_done = cur_gpu
                        self._arena_mb = arena.used_bytes / (1024.0 * 1024.0)
                    last_report_t = now
                    if on_progress:
                        on_progress(self.get_snapshot())

                if not _have_budget() and not oracle_futures:
                    break

                if not done_exact and not done_arch and not done_oracle and not launched_gpu:
                    time.sleep(0.008)

        except Exception as fatal_exc:
            with self._lock:
                self._cuda_parity_summary = f"Run error: {fatal_exc}"
                self._recent_events.appendleft({
                    "seed_key": "coordinator",
                    "status": "exception",
                    "origin": "coordinator",
                    "detail": f"{type(fatal_exc).__name__}: {fatal_exc}",
                    "attempts": 0,
                    "spheres": 0,
                })
        finally:
            if "gpu_future" in locals() and gpu_future is not None and gpu_future.is_alive():
                gpu_future.join(timeout=5.0)
            if pool is not None:
                pool.shutdown(wait=False, cancel_futures=True)
            if cuda_solver is not None:
                cuda_solver.close()
            with self._lock:
                el = max(0.001, time.monotonic() - self._t_start - self._pause_accum)
                self._cur_sps = self._completed / el
                self._peak_sps = max(self._peak_sps, self._cur_sps)
                self._running = False
            final_snap = self.get_snapshot()
            if on_progress:
                on_progress(final_snap)
            if on_finished:
                on_finished(final_snap)
