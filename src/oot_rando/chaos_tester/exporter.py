"""Structured AI Diagnostic Report & Telemetry Bundle Exporter.

Produces clean, token-efficient Markdown and JSON reports specifically engineered for
feeding directly into **Gemini Carbon**, **Gemini Neon**, or the built-in local Ollama
Qwen3.8 / Qwen3-Coder co-pilot for deep root-cause logic and balance analysis.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any

from oot_rando.chaos_tester.ollama_copilot import collect_local_git_context

PROMPT_HEADERS = {
    "bug_triage": (
        "### Analysis Request (Gemini Carbon / Neon — Root-Cause Logic Triage)\n"
        "Review this OoT Remake Randomizer chaos-fuzzing diagnostic report. Prioritize:\n"
        "1. Any **Hard Failures** (solver deadlocks, invariant violations, exceptions): identify the exact interacting rules/adapters in `rules.py`, `full_randomizer.py`, `forging.py`, or `soul_adapter.py` and propose minimal fixes.\n"
        "2. **Near-Deadlock Outliers** (high solver attempts/swaps or extreme sphere depth): explain why assumed fill struggled and whether a bipartite/witness precheck or rule guard is missing.\n"
        "3. **Precheck Rejections**: confirm whether each cluster is an expected mathematical slot-capacity limit or an unintended false-positive rejection."
    ),
    "fragility_audit": (
        "### Analysis Request (Gemini Carbon / Neon — Logic Fragility & Edge-Case Audit)\n"
        "Audit the option-correlation lift table, sphere distribution, and hardest-seed outliers below. "
        "Identify subtle multi-option interactions (e.g. starting age + closed gates + key rings + forging + song slots + minimal pools) "
        "that create narrow 1-chest progression bottlenecks, and suggest targeted regression tests."
    ),
    "economy_balance": (
        "### Analysis Request (Gemini Carbon / Neon — Pool & Economy Balance Review)\n"
        "Evaluate the item placement breakdown across progression items, smithy forging components, souls, "
        "rupee tiers, ice traps, magic jars, and ammo bundles. Flag any starvation or over-saturation anomalies."
    ),
}


def format_repro_command(failure: dict[str, Any]) -> str:
    """Build a self-contained one-liner Python snippet reproducing a specific seed."""
    seed_key = failure.get("seed_key", "repro-seed")
    diff = failure.get("option_diff", {})
    open_forest = bool(diff.get("open_forest", failure.get("open_forest", True)))
    clean_diff = {k: v for k, v in diff.items() if k != "open_forest"}
    diff_json = json.dumps(clean_diff, sort_keys=True)
    return (
        "PYTHONPATH=src .venv/bin/python -c '"
        "import json; from oot_rando.chaos_tester.cpu_worker import load_world_into_globals, run_exact_seed_one; "
        "from oot_rando.logic import rando_options; "
        "from oot_rando.chaos_tester.hardware import discover_default_nup; "
        "load_world_into_globals(discover_default_nup()); "
        f"opts = rando_options.defaults(); opts.update(json.loads({diff_json!r})); "
        "opts[\"key_rings_list\"] = tuple(opts.get(\"key_rings_list\", ())); "
        f"res = run_exact_seed_one({{\"seed_idx\": 0, \"seed_key\": {seed_key!r}, \"opts\": opts, "
        f"\"open_forest\": {open_forest!r}, \"verify_replay\": True}}); "
        "print(json.dumps(res, indent=2, default=str))'"
    )


def generate_markdown_report(
    snapshot: dict[str, Any],
    repo_root: Path,
    focus_mode: str = "bug_triage",
    local_ai_notes: str = "",
) -> str:
    """Render a comprehensive, high-signal Markdown report ready for Gemini Carbon / Neon."""
    git_ctx = collect_local_git_context(repo_root, max_diff_chars=2500)
    ts = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    cfg = snapshot.get("config", {})
    hw = snapshot.get("hardware", {})
    stats = snapshot.get("stats", {})

    total_done = max(1, int(stats.get("completed_seeds", 0)))
    passed = int(stats.get("passed_seeds", 0))
    hard_bugs = int(stats.get("hard_failures", 0))
    prechecks = int(stats.get("precheck_rejections", 0))
    cpu_done = int(stats.get("cpu_exact_seeds", 0))
    gpu_done = int(stats.get("cuda_seeds", 0))
    pass_pct = 100.0 * passed / total_done

    lines: list[str] = [
        "# OoT Remake Universal Chaos Seed Diagnostic Report",
        "",
        PROMPT_HEADERS.get(focus_mode, PROMPT_HEADERS["bug_triage"]),
        "",
        "---",
        "",
        "## 1. Run & Hardware Context",
        f"- **Timestamp:** `{ts}`",
        f"- **Git Branch / HEAD:** `{git_ctx['branch']}` — `{git_ctx['commit']}`",
        f"- **Profile & Backend:** `{cfg.get('profile', 'universal_chaos')}` | Backend `{cfg.get('backend', 'hybrid')}` | Base Seed `{cfg.get('base_seed', '')}`",
        f"- **Hardware:** `{hw.get('cpu_model', 'CPU')}` (`{cfg.get('cpu_workers', 0)}` workers) + `{hw.get('gpu_name') or 'No CUDA GPU'}` (`{hw.get('cuda_arch_flag', 'CPU')}`) | RAM Arena `{stats.get('arena_mb', 0):.1f} MB` / `{cfg.get('ram_budget_gb', 0)} GB`",
        f"- **CUDA <-> Python Sweep Parity:** `{snapshot.get('cuda_parity_summary', 'Not run / CPU mode')}`",
    ]
    if cfg.get("pinned_options") or cfg.get("open_forest_pin") not in (None, "fuzz"):
        lines.append(
            f"- **Pinned Overrides:** `open_forest={cfg.get('open_forest_pin', 'fuzz')}`, "
            f"`{json.dumps(cfg.get('pinned_options', {}), sort_keys=True)}`"
        )
    dt_cfg = cfg.get("drop_tuning") or {}
    if dt_cfg.get("enabled"):
        lines.append(f"- **6-Step Empty-Check Drop Tuning:** `{json.dumps(dt_cfg, sort_keys=True)}`")
    st_cfg = cfg.get("sphere_tuning") or {}
    if st_cfg.get("enabled"):
        lines.append(f"- **Sphere-Depth Tinker Config:** `{json.dumps(st_cfg, sort_keys=True)}`")
    if git_ctx["diff_stat"]:
        lines.extend([
            "",
            "**Recent Git Diff Stat:**",
            "```text",
            git_ctx["diff_stat"][:1200],
            "```",
        ])

    lines.extend([
        "",
        "## 2. Executive Telemetry Summary",
        "",
        "| Metric | Value | Notes |",
        "| :--- | ---: | :--- |",
        f"| **Total Seeds Evaluated** | `{stats.get('completed_seeds', 0):,}` | `{cpu_done:,}` CPU Exact + `{gpu_done:,}` RTX 5080 CUDA |",
        f"| **Elapsed / Throughput** | `{stats.get('elapsed_s', 0.0):.2f}s` (`{stats.get('seeds_per_sec', 0.0):,.1f} seeds/s`) | Peak `{stats.get('peak_seeds_per_sec', 0.0):,.1f} seeds/s` |",
        f"| **Passed Beatable & Valid** | `{passed:,}` (`{pass_pct:.2f}%`) | Zero reachability, Triforce, soul, or child-door violations |",
        f"| **Hard Failures (Bugs)** | **`{hard_bugs:,}`** | Solver deadlocks, replay mismatches, or uncaught exceptions |",
        f"| **Overconstrained Prechecks** | `{prechecks:,}` | `FillError` capacity/bipartite precheck rejections in `prepare()` |",
        f"| **Playthrough Spheres** | avg `{stats.get('avg_spheres', 0.0):.1f}` (`{stats.get('min_spheres', 0)}..{stats.get('max_spheres', 0)}`) | P10 `{stats.get('p10_spheres', 0)}` \\| Median `{stats.get('median_spheres', 0)}` \\| P90 `{stats.get('p90_spheres', 0)}` |",
        f"| **Solver Attempts / Swaps** | avg `{stats.get('avg_attempts', 1.0):.3f}` (max `{stats.get('max_attempts_seen', 1)}`) | Multi-attempt seeds: `{stats.get('multi_attempt_seeds', 0):,}` \\| Max swaps: `{stats.get('max_swaps_seen', 0)}` |",
        f"| **Compiled Logic Archetypes** | `{stats.get('archetypes_compiled', 0):,}` | Cached in RAM Arena (`{stats.get('arena_mb', 0.0):.1f} MB`) |",
    ])

    # 3. Hard failure clusters (highest priority for AI review)
    hard_clusters: list[dict[str, Any]] = snapshot.get("hard_failure_clusters", [])
    lines.extend(["", "## 3. Hard Failure Clusters (Confirmed Bugs / Solver Deadlocks)"])
    if not hard_clusters:
        lines.append("\nZero hard failures, solver deadlocks, invariant violations, or exceptions occurred across the entire run.")
    else:
        for idx, cl in enumerate(hard_clusters[:15], 1):
            rep = cl["sample"]
            lines.extend([
                "",
                f"### 3.{idx} `{cl['signature']}` — Count: `{cl['count']}`",
                f"- **Status / Origin:** `{rep.get('status')}` (`{rep.get('origin')}`) | Seed Key: `{rep.get('seed_key')}`",
                f"- **Error / Violations:** `{rep.get('error') or rep.get('violations')}`",
                f"- **Minimal Option Diff:** `{json.dumps(rep.get('option_diff', {}), sort_keys=True)}`",
            ])
            if rep.get("traceback"):
                lines.extend(["```python", rep["traceback"].strip(), "```"])
            lines.extend([
                "- **Deterministic 1-Line Reproducer:**",
                "```bash",
                format_repro_command(rep),
                "```",
            ])

    # 4. Precheck Overconstrained Clusters
    pre_clusters: list[dict[str, Any]] = snapshot.get("precheck_clusters", [])
    lines.extend(["", "## 4. Precheck Capacity / Bipartite Rejection Clusters (`prepare()`)"])
    if not pre_clusters:
        lines.append("\nZero precheck rejections encountered.")
    else:
        lines.extend([
            "",
            "| Signature | Count | Sample Seed | Key Option Diff |",
            "| :--- | ---: | :--- | :--- |",
        ])
        for cl in pre_clusters[:12]:
            rep = cl["sample"]
            diff_short = json.dumps(rep.get("option_diff", {}), sort_keys=True)[:140]
            sig_clean = str(cl["signature"]).replace("|", "\\|")
            lines.append(f"| `{sig_clean}` | `{cl['count']}` | `{rep.get('seed_key')}` | `{diff_short}` |")

    # 5. Near-Deadlock Outliers (hardest passing seeds!)
    outliers: list[dict[str, Any]] = snapshot.get("hardest_outliers", [])
    lines.extend(["", "## 5. Top Near-Deadlock / High-Complexity Passing Seeds"])
    if not outliers:
        lines.append("\nAll passing seeds solved cleanly on attempt 1 with normal sphere depth.")
    else:
        lines.extend([
            "",
            "| Seed Key | Origin | Attempts | Swaps | Spheres | Bottleneck / Subtag | Minimal Option Diff |",
            "| :--- | :---: | ---: | ---: | ---: | :--- | :--- |",
        ])
        for o in outliers[:12]:
            diff_s = json.dumps(o.get("option_diff", {}), sort_keys=True)[:120]
            bneck = o.get("bottleneck_item") or o.get("subtag", "")
            lines.append(
                f"| `{o.get('seed_key')}` | `{o.get('origin')}` | `{o.get('attempts', 1)}` | "
                f"`{o.get('swaps', 0)}` | `{o.get('spheres', 0)}` | `{bneck}` | `{diff_s}` |"
            )

    # 6. Option Risk & Complexity Correlations
    risk_rows: list[dict[str, Any]] = snapshot.get("option_risk_top", [])
    if risk_rows:
        lines.extend([
            "",
            "## 6. Option-Value Stress & Friction Ranking",
            "",
            "| Option = Value | Tested | Hard Fail | Precheck | Multi-Attempt % | Avg Spheres |",
            "| :--- | ---: | ---: | ---: | ---: | ---: |",
        ])
        for r in risk_rows[:18]:
            lines.append(
                f"| `{r['option']} = {r['value']}` | `{r['tested']:,}` | `{r['hard_fail']}` | "
                f"`{r['precheck']}` | `{r['retry_pct']:.2f}%` | `{r['avg_spheres']:.1f}` |"
            )

    # 7. Placed Item Category Distribution
    buckets: dict[str, int] = snapshot.get("bucket_totals", {})
    if buckets:
        tot_items = max(1, sum(buckets.values()))
        arch_done = int(stats.get("archetypes_compiled", 0))
        sample_n = max(1, arch_done if (cfg.get("backend") == "cuda_turbo" and cpu_done == 0) else cpu_done)
        sample_lbl = f"`{arch_done:,}` Compiled Archetype Pools" if (cfg.get("backend") == "cuda_turbo" and cpu_done == 0) else f"`{cpu_done:,}` Exact CPU Seeds"
        lines.extend([
            "",
            f"## 7. Placed Item Distribution ({sample_lbl}, `{tot_items:,}` Checks)",
            "",
            "| Category | Total Placed | % of Pool | Avg / Seed |",
            "| :--- | ---: | ---: | ---: |",
        ])
        for cat, cnt in sorted(buckets.items(), key=lambda kv: (-kv[1], kv[0])):
            pct = 100.0 * cnt / tot_items
            avg_s = cnt / sample_n
            lines.append(f"| `{cat}` | `{cnt:,}` | `{pct:.2f}%` | `{avg_s:.2f}` |")

    if local_ai_notes.strip():
        lines.extend([
            "",
            "## 8. Local RTX 5080 Ollama Co-Pilot Preliminary Triage",
            "",
            local_ai_notes.strip(),
        ])

    lines.append("")
    return "\n".join(lines)


def save_report_bundle(
    output_dir: Path,
    snapshot: dict[str, Any],
    repo_root: Path,
    focus_mode: str = "bug_triage",
    local_ai_notes: str = "",
) -> tuple[Path, Path]:
    """Write both ``.md`` (for Gemini Carbon/Neon paste/upload) and ``.json`` (raw telemetry)."""
    output_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    prof = snapshot.get("config", {}).get("profile", "chaos")
    n_seeds = snapshot.get("stats", {}).get("completed_seeds", 0)
    md_path = output_dir / f"chaos_report_{prof}_{n_seeds}seeds_{stamp}.md"
    json_path = output_dir / f"chaos_report_{prof}_{n_seeds}seeds_{stamp}.json"

    md_text = generate_markdown_report(snapshot, repo_root, focus_mode=focus_mode, local_ai_notes=local_ai_notes)
    md_path.write_text(md_text, encoding="utf-8")
    json_path.write_text(json.dumps(snapshot, indent=2, default=str), encoding="utf-8")
    return md_path, json_path
