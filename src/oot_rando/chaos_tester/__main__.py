"""Entrypoint for ``python -m oot_rando.chaos_tester`` (PySide6 GUI by default, or ``--headless`` CLI)."""
from __future__ import annotations

import argparse
import ast
from pathlib import Path
import sys
import time
from typing import Any

from oot_rando.chaos_tester.coordinator import ChaosConfig, ChaosCoordinator
from oot_rando.chaos_tester.exporter import generate_markdown_report, save_report_bundle
from oot_rando.chaos_tester.hardware import detect_hardware, discover_default_nup
from oot_rando.chaos_tester.ollama_copilot import list_local_ollama_models, stream_local_ollama_generate
from oot_rando.chaos_tester.schema import PROFILES
from oot_rando.chaos_tester.tuner import DROP_PRESETS, SPHERE_PRESETS, DropTuningConfig, SphereTuningConfig


def _parse_pin(raw: str) -> tuple[str, Any]:
    if "=" not in raw:
        raise ValueError(f"Expected KEY=VALUE for --pin, got {raw!r}")
    k, v_str = raw.split("=", 1)
    k = k.strip()
    v_str = v_str.strip()
    if v_str.lower() == "true":
        return k, True
    if v_str.lower() == "false":
        return k, False
    try:
        return k, ast.literal_eval(v_str)
    except Exception:
        return k, v_str


def run_headless(args: argparse.Namespace) -> int:
    coord = ChaosCoordinator()
    hw = coord.hardware
    nup_str = str(args.nup.resolve()) if args.nup else str(discover_default_nup(coord.repo_root) or "")

    pins: dict[str, Any] = {}
    for p_raw in args.pin or ():
        k, v = _parse_pin(p_raw)
        pins[k] = v

    drop_cfg = DropTuningConfig(**DROP_PRESETS[args.drop_preset][1].to_dict())
    sphere_cfg = SphereTuningConfig(**SPHERE_PRESETS[args.sphere_preset][1].to_dict())
    if args.target_spheres is not None and args.target_spheres > 0:
        sphere_cfg.enabled = True
        sphere_cfg.target_spheres = int(args.target_spheres)
        if sphere_cfg.best_of_k < 2:
            sphere_cfg.best_of_k = 2

    cfg = ChaosConfig(
        nup_path=nup_str,
        target_seeds=args.seeds,
        continuous_soak=args.soak,
        profile=args.profile,
        backend=args.backend,
        cpu_workers=args.workers or hw.recommended_cpu_workers,
        ram_budget_gb=args.ram_gb or hw.recommended_ram_budget_gb,
        cuda_seeds_per_archetype=args.cuda_batch,
        verify_every_replay=args.verify_replay,
        base_seed=args.base_seed,
        pinned_options=pins,
        open_forest_pin=args.open_forest,
        drop_tuning=drop_cfg,
        sphere_tuning=sphere_cfg,
    )

    print(
        f"=== OoT Remake Universal Chaos Studio (Headless) ===\n"
        f"  CPU     : {hw.cpu_model} ({cfg.cpu_workers}/{hw.logical_threads} workers)\n"
        f"  GPU     : {hw.gpu_name or 'None'} ({hw.cuda_arch_flag or 'CPU'}) | Backend: {cfg.backend}\n"
        f"  RAM Cap : {cfg.ram_budget_gb} GB Arena (System Total: {hw.ram_total_gb:.1f} GB)\n"
        f"  Target  : {'Continuous Soak' if cfg.continuous_soak else f'{cfg.target_seeds:,} seeds'} ({cfg.profile})\n"
        f"  NUP     : {cfg.nup_path or '<synthetic no-nup mode>'}\n",
        flush=True,
    )

    last_print = [0.0]

    def _on_prog(snap: dict[str, Any]) -> None:
        now = time.monotonic()
        if now - last_print[0] < 0.75 and snap["running"]:
            return
        last_print[0] = now
        st = snap["stats"]
        done = st["completed_seeds"]
        tgt = max(1, st["target_seeds"])
        print(
            f"  [{100.0 * done / tgt:5.1f}%] {done:7,}/{tgt:,} seeds | "
            f"{st['seeds_per_sec']:7,.1f} seeds/s (CPU:{st['cpu_exact_seeds']:,} CUDA:{st['cuda_seeds']:,}) | "
            f"Pass:{st['passed_seeds']:,} Bug:{st['hard_failures']} Pre:{st['precheck_rejections']} | "
            f"Arena:{st['arena_mb']:.0f}MB",
            flush=True,
        )

    coord.start_run(cfg, on_progress=_on_prog)
    try:
        while coord.is_running:
            time.sleep(0.1)
    except KeyboardInterrupt:
        print("\nStopping cleanly on Ctrl+C…", flush=True)
        coord.stop()
        coord.wait(timeout=5.0)

    final_snap = coord.get_snapshot()
    st = final_snap["stats"]
    print(
        f"\n=== Run Complete in {st['elapsed_s']:.2f}s ({st['seeds_per_sec']:,.1f} seeds/s, peak {st['peak_seeds_per_sec']:,.1f}/s) ===\n"
        f"  CUDA Parity : {final_snap.get('cuda_parity_summary')}\n"
        f"  Passed      : {st['passed_seeds']:,} / {st['completed_seeds']:,}\n"
        f"  Hard Bugs   : {st['hard_failures']:,}\n"
        f"  Prechecks   : {st['precheck_rejections']:,}\n"
        f"  Spheres     : avg {st['avg_spheres']:.1f} ({st['min_spheres']}..{st['max_spheres']})",
        flush=True,
    )

    ai_notes = ""
    if args.ollama_triage:
        models = list_local_ollama_models()
        chosen_model = args.ollama_model or (models[0]["name"] if models else "")
        if chosen_model:
            print(f"\nRunning local 127.0.0.1 Ollama triage with {chosen_model}…\n", flush=True)
            base_md = generate_markdown_report(final_snap, coord.repo_root, focus_mode="bug_triage")
            prompt = (
                "Give a concise 6-bullet engineering triage of this OoT Remake chaos run report "
                "(hard bugs vs capacity prechecks, tightest option friction, and recommended next tests):\n\n"
                + base_md[:18000]
            )
            ai_notes = stream_local_ollama_generate(
                model=chosen_model,
                prompt=prompt,
                think=False,
                on_chunk=lambda c: print(c, end="", flush=True),
            )
            print("\n", flush=True)

    out_dir = args.out_dir or (coord.repo_root / "chaos_reports")
    md_p, js_p = save_report_bundle(out_dir, final_snap, coord.repo_root, local_ai_notes=ai_notes)
    print(f"Saved Gemini Carbon / Neon diagnostic bundle:\n  Markdown : {md_p}\n  JSON     : {js_p}", flush=True)
    return 1 if st["hard_failures"] > 0 else 0


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    if "--debugger" in raw_argv:
        rest = [a for a in raw_argv if a != "--debugger"]
        from oot_rando.debugger.gui_qt import main as debugger_main
        return debugger_main(rest)

    hw = detect_hardware()
    parser = argparse.ArgumentParser(
        description="OoT Remake Universal Chaos Seed & Logic Verification Studio (100% Local/Offline)."
    )
    parser.add_argument("--debugger", action="store_true", help="Launch the Live Logic & Telemetry Inspector window")
    parser.add_argument("--headless", action="store_true", help="Run in terminal CLI mode without launching Qt GUI")
    parser.add_argument("--nup", type=Path, help="Path to local OoT Remake .nup archive (auto-discovered if omitted)")
    parser.add_argument("--seeds", type=int, default=10000, help="Number of chaos seeds to evaluate (default: 10000)")
    parser.add_argument("--soak", action="store_true", help="Run continuously until interrupted")
    parser.add_argument("--profile", choices=list(PROFILES.keys()), default="universal_chaos")
    parser.add_argument(
        "--backend",
        choices=("cuda_turbo", "hybrid", "cpu_exact"),
        default="cuda_turbo" if hw.gpu_available else "cpu_exact",
    )
    parser.add_argument("--workers", type=int, default=min(12, hw.recommended_cpu_workers) if hw.gpu_available else hw.recommended_cpu_workers)
    parser.add_argument("--ram-gb", type=int, default=hw.recommended_ram_budget_gb)
    parser.add_argument("--cuda-batch", type=int, default=512)
    parser.add_argument("--verify-replay", action="store_true", help="Run 2nd forced replay on every CPU seed")
    parser.add_argument("--base-seed", default="chaos-2026")
    parser.add_argument("--open-forest", choices=("fuzz", "true", "false"), default="fuzz")
    parser.add_argument("--pin", action="append", help="Pin option KEY=VALUE (repeatable)")
    parser.add_argument("--drop-preset", choices=list(DROP_PRESETS.keys()), default="baseline_rev17", help="6-step empty-check drop preset")
    parser.add_argument("--sphere-preset", choices=list(SPHERE_PRESETS.keys()), default="baseline_default", help="Sphere-depth routing preset")
    parser.add_argument("--target-spheres", type=int, default=None, help="Target sphere depth for Best-of-K selection")
    parser.add_argument("--ollama-triage", action="store_true", help="Run local 127.0.0.1 Ollama summary at end of headless run")
    parser.add_argument("--ollama-model", default="", help="Specific local Ollama model tag for --ollama-triage")
    parser.add_argument("--out-dir", type=Path, help="Output directory for .md/.json diagnostic bundle")

    args = parser.parse_args(raw_argv)
    if args.headless:
        return run_headless(args)

    from oot_rando.chaos_tester.gui_qt import run_gui
    return run_gui(initial_nup=args.nup)


if __name__ == "__main__":
    raise SystemExit(main())
