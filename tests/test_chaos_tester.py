"""Unit & Hardware Integration Tests for ``oot_rando.chaos_tester``."""
from __future__ import annotations

import _src_path  # noqa: F401
import ast
import hashlib
import os
from pathlib import Path
import tempfile
import unittest

from oot_rando.catalog import filler_drops
from oot_rando.chaos_tester import cpu_worker
from oot_rando.chaos_tester.__main__ import main as chaos_cli_main
from oot_rando.chaos_tester.bytecode import compile_fill_context, sweep_rpn_python
from oot_rando.chaos_tester.coordinator import ChaosConfig, ChaosCoordinator
from oot_rando.chaos_tester.exporter import generate_markdown_report, save_report_bundle
from oot_rando.chaos_tester.hardware import detect_hardware, discover_default_nup
from oot_rando.chaos_tester.ollama_copilot import (
    _validate_loopback_endpoint,
    parse_suggested_pins_json,
)
from oot_rando.chaos_tester.schema import (
    PROFILES,
    discover_option_descriptors,
    generate_chaos_options,
)
from oot_rando.chaos_tester.tuner import (
    DROP_PRESETS,
    SPHERE_PRESETS,
    DropTuningConfig,
    generate_filler_drops_code_snippet,
    simulate_6step_distribution,
)
from oot_rando.logic import rando_options
from oot_rando.randomizer import full_randomizer
from oot_rando.randomizer.full_randomizer import DetRandom


class ChaosTesterSuite(unittest.TestCase):
    def test_loopback_guard_blocks_external_hosts(self):
        self.assertEqual(_validate_loopback_endpoint("http://127.0.0.1:11434"), ("127.0.0.1", 11434))
        self.assertEqual(_validate_loopback_endpoint("http://localhost:11434"), ("127.0.0.1", 11434))
        for forbidden in (
            "https://generativelanguage.googleapis.com",
            "http://google.com:80",
            "http://192.168.1.50:11434",
            "https://127.0.0.1:11434",
        ):
            with self.assertRaises(ValueError):
                _validate_loopback_endpoint(forbidden)

    def test_dynamic_schema_and_all_profiles_validate(self):
        descs = discover_option_descriptors()
        self.assertGreaterEqual(len(descs), 40)
        for profile_key in PROFILES:
            for i in range(40):
                opts, open_forest, subtag = generate_chaos_options(
                    i, base_seed="unit-test", profile=profile_key
                )
                validated = rando_options.validate(opts, supported_only=True)
                self.assertEqual(validated, opts)
                self.assertIsInstance(open_forest, bool)
                self.assertTrue(subtag)

    def test_parse_suggested_pins_json_filters_invalid_values(self):
        sample = (
            "Recommended setup:\n```json\n"
            '{"profile": "forging_focus", "open_forest": "true", '
            '"pinned_options": {"multi_piece_forging": true, "forging_cost_tier": "high", "bogus_opt": 123}}\n```'
        )
        parsed = parse_suggested_pins_json(sample)
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["profile"], "forging_focus")
        self.assertEqual(parsed["pinned_options"], {"multi_piece_forging": True, "forging_cost_tier": "high"})

    def test_rpn_and_cuda_sweep_parity_and_hybrid_coordinator(self):
        nup = discover_default_nup()
        if not nup:
            self.skipTest("OOT_NUP absent")
        w_info = cpu_worker.load_world_into_globals(nup)
        self.assertIn(w_info["mode"], ("nup_full", "synthetic_no_nup"))

        prof = "max_chaos"
        opts, open_f, subtag = generate_chaos_options(1, base_seed="parity-test", profile=prof)
        c = full_randomizer.prepare(
            cpu_worker._WORLD, opts, cpu_worker._GROUPS, cpu_worker._ENEMIES,
            "parity-seed-1", open_f, extra=cpu_worker._EXTRA, npcs=cpu_worker._NPCS,
        )
        plan = full_randomizer.plan(
            cpu_worker._WORLD, opts, cpu_worker._GROUPS, cpu_worker._ENEMIES,
            "parity-seed-1", open_f, extra=cpu_worker._EXTRA, npcs=cpu_worker._NPCS,
        )
        placed_map = {p["id"]: p["item"] for p in plan["placements"]}

        arch = compile_fill_context(c, archetype_id=1, seed_key_template="parity-seed-1", subtag=subtag)
        py_state, py_col, py_spheres = c.sweep(placed_map)
        rpn_col, rpn_sph, rpn_tri = sweep_rpn_python(arch, placed_map, before_adult=False)
        self.assertEqual(py_col, rpn_col)
        self.assertEqual(len(py_spheres), rpn_sph)
        self.assertEqual(bool(py_state.has("Triforce")), rpn_tri)

        # Run coordinator end-to-end BEFORE standalone parent CUDA init so fork happens cleanly before CUDA
        hw = detect_hardware()
        coord = ChaosCoordinator()
        cfg = ChaosConfig(
            nup_path=str(nup or ""),
            target_seeds=120 if nup else 12,
            profile=prof,
            backend="hybrid" if (hw.gpu_available and nup) else "cpu_exact",
            cpu_workers=min(8, hw.logical_threads),
            ram_budget_gb=4,
            cuda_seeds_per_archetype=64,
            base_seed="coord-unit",
        )
        def stop_coordinator():
            if coord.is_running:
                coord.stop()
                coord.wait(timeout=30.0)

        self.addCleanup(stop_coordinator)
        coord.start_run(cfg)
        # This is a parity test, not a throughput benchmark. CPU workers may
        # share the host with the NUP suite and golden-seed verification.
        deadline = 420.0
        coord.wait(timeout=deadline)
        snap = coord.get_snapshot()
        completed = snap["stats"]["completed_seeds"]
        self.assertFalse(snap["running"], f"{cfg.backend} still running after {deadline:g}s "
                        f"({completed}/{cfg.target_seeds} seeds completed)")
        self.assertGreaterEqual(snap["stats"]["completed_seeds"], cfg.target_seeds)
        self.assertEqual(snap["stats"]["hard_failures"], 0)
        if hw.gpu_available and nup:
            self.assertIn("100% Bit-Exact", snap["cuda_parity_summary"])

        with tempfile.TemporaryDirectory() as tmp:
            md_p, js_p = save_report_bundle(Path(tmp), snap, coord.repo_root)
            self.assertTrue(md_p.is_file())
            self.assertTrue(js_p.is_file())
            md_txt = generate_markdown_report(snap, coord.repo_root)
            self.assertIn("Executive Telemetry Summary", md_txt)

        if hw.gpu_available:
            from oot_rando.chaos_tester.cuda_backend import ChaosCudaSolver
            solver = ChaosCudaSolver(max_threads=256, max_results=256)
            try:
                gpu_col, gpu_sph, gpu_tri = solver.verify_sweep_parity(arch, placed_map, before_adult=False)
                self.assertEqual(py_col, gpu_col)
                self.assertEqual(len(py_spheres), gpu_sph)
                self.assertEqual(bool(py_state.has("Triforce")), gpu_tri)

                if nup:
                    breezy_rows, _ = solver.run_archetype_batch(
                        arch, num_seeds=64, max_attempts=3, sphere_tuning=SPHERE_PRESETS["breezy_open_routing"][1]
                    )
                    base_rows, kms = solver.run_archetype_batch(
                        arch, num_seeds=64, max_attempts=3, sphere_tuning=SPHERE_PRESETS["baseline_default"][1]
                    )
                    deep_rows, _ = solver.run_archetype_batch(
                        arch, num_seeds=64, max_attempts=3, sphere_tuning=SPHERE_PRESETS["deep_marathon_chain"][1]
                    )
                    self.assertEqual(len(base_rows), 64)
                    self.assertGreaterEqual(kms, 0.0)
                    breezy_sph = [r["spheres"] for r in breezy_rows if r["ok"]]
                    base_sph = [r["spheres"] for r in base_rows if r["ok"]]
                    deep_sph = [r["spheres"] for r in deep_rows if r["ok"]]
                    self.assertGreaterEqual(len(breezy_sph), 60)
                    self.assertGreaterEqual(len(base_sph), 60)
                    self.assertGreaterEqual(len(deep_sph), 60)
                    self.assertLess(sum(breezy_sph) / len(breezy_sph), sum(base_sph) / len(base_sph))
                    self.assertLess(sum(base_sph) / len(base_sph), sum(deep_sph) / len(deep_sph))
            finally:
                solver.close()

    def test_6step_drop_balancer_simulation_hook_and_code_snippet(self):
        base_sim = simulate_6step_distribution(DROP_PRESETS["baseline_rev17"][1], traps_on=True, forging_on=False)
        ammo_sim = simulate_6step_distribution(DROP_PRESETS["ammo_rich_combat"][1], traps_on=True, forging_on=False)
        forge_sim = simulate_6step_distribution(DROP_PRESETS["smithy_prosperity"][1], traps_on=True, forging_on=True)

        self.assertGreater(ammo_sim["ammo_total_per_seed"], base_sim["ammo_total_per_seed"] * 1.45)
        self.assertLess(ammo_sim["per_seed"]["Recovery Heart"], base_sim["per_seed"]["Recovery Heart"])
        self.assertEqual(forge_sim["per_seed"].get("Rupees (5)", 0.0), 0.0)
        self.assertGreater(forge_sim["synthetic_rupee_value_per_seed"], base_sim["synthetic_rupee_value_per_seed"])

        for _, (_, cfg) in DROP_PRESETS.items():
            code = generate_filler_drops_code_snippet(cfg)
            ast.parse(code)

        # Verify live filler_drops hook and clean restoration
        seed_bytes = hashlib.sha256(b"drop-hook-check").digest()
        rng_a = DetRandom(seed_bytes)
        baseline_seq = [filler_drops.roll_synthetic_filler_item(rng_a, ice_traps_enabled=False, age="child") for _ in range(300)]

        try:
            filler_drops.set_active_drop_tuning(DropTuningConfig(enabled=True, step2_rupee_pct=0.0, step3_heart_cond_pct=0.0, step4_magic_cond_pct=0.0, step6_nothing_pct=0.0))
            rng_b = DetRandom(seed_bytes)
            all_ammo = [filler_drops.roll_synthetic_filler_item(rng_b, ice_traps_enabled=False, age="child") for _ in range(80)]
            self.assertTrue(all(it in filler_drops.CHILD_AMMO for it in all_ammo))
        finally:
            filler_drops.set_active_drop_tuning(None)

        rng_c = DetRandom(seed_bytes)
        restored_seq = [filler_drops.roll_synthetic_filler_item(rng_c, ice_traps_enabled=False, age="child") for _ in range(300)]
        self.assertEqual(baseline_seq, restored_seq)

    def test_debugger_bridge_flag_dispatch(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        rc = chaos_cli_main(["--debugger", "--selftest"])
        self.assertEqual(rc, 0)

    def test_offscreen_qt_window_instantiation(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance() or QApplication([])
        self.assertIsNotNone(app)
        # Verify compile & import of GUI module cleanly
        import oot_rando.chaos_tester.gui_qt as gui_mod
        self.assertTrue(callable(gui_mod.run_gui))

    def test_option_friction_telemetry_filters_qol_inactive_and_low_archetype_noise(self):
        coord = ChaosCoordinator()
        # Feed 4 distinct passing archetypes:
        # - shopsanity="all" appears in 3 distinct archetypes -> kept
        # - bridge_tokens=73 appears only in 1 archetype with bridge="stones" (inactive) -> excluded
        # - bridge_tokens=50 appears only in 1 archetype with bridge="tokens" (<3 archetypes, passing) -> excluded
        # - gossip_stall_minutes=39 / auto_skip_cutscenes=True -> non-logic QoL -> excluded
        # - forging_cost_tier="high" when multi_piece_forging=False -> inactive -> excluded
        # - fill_hardness="hard" fails on 1 archetype -> ALWAYS surfaced despite <3 archetypes
        samples = [
            ({"shopsanity": "all", "bridge": "stones", "bridge_tokens": 73, "gossip_stall_minutes": 39,
              "auto_skip_cutscenes": True, "multi_piece_forging": False, "forging_cost_tier": "high",
              "fill_hardness": "easy"}, True, "passed", 2, 24),
            ({"shopsanity": "all", "bridge": "medallions", "bridge_tokens": 73, "gossip_stall_minutes": 39,
              "auto_skip_cutscenes": True, "multi_piece_forging": False, "forging_cost_tier": "high",
              "fill_hardness": "medium"}, True, "passed", 1, 22),
            ({"shopsanity": "all", "bridge": "tokens", "bridge_tokens": 50, "gossip_stall_minutes": 39,
              "auto_skip_cutscenes": False, "multi_piece_forging": True, "forging_cost_tier": "normal",
              "fill_hardness": "easy"}, False, "passed", 2, 28),
            ({"shopsanity": "off", "bridge": "vanilla", "bridge_tokens": 73, "gossip_stall_minutes": 39,
              "auto_skip_cutscenes": True, "multi_piece_forging": False, "forging_cost_tier": "high",
              "fill_hardness": "hard"}, True, "solver_exhausted", 25, 0),
        ]
        for opts, of, status, att, sph in samples:
            coord._record_option_telemetry(opts, of, status, att, sph)

        snap = coord.get_snapshot()
        rows = {(r["option"], r["value"]): r for r in snap["option_risk_top"]}
        self.assertIn(("shopsanity", "all"), rows)
        self.assertEqual(rows[("shopsanity", "all")]["archetypes"], 3)
        self.assertIn(("fill_hardness", "hard"), rows)
        self.assertEqual(rows[("fill_hardness", "hard")]["hard_fail"], 1)
        # Non-logic QoL excluded
        self.assertNotIn(("gossip_stall_minutes", "39"), rows)
        self.assertNotIn(("auto_skip_cutscenes", "True"), rows)
        # Inactive conditional options excluded
        self.assertNotIn(("bridge_tokens", "73"), rows)
        self.assertNotIn(("forging_cost_tier", "high"), rows)
        # Passing single-archetype option filtered out (< 3 distinct archetypes)
        self.assertNotIn(("bridge_tokens", "50"), rows)


if __name__ == "__main__":
    unittest.main()
