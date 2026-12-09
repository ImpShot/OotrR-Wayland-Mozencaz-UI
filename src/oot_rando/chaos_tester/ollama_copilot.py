"""Strictly Loopback-Only (127.0.0.1) Local Ollama Co-Pilot Integration.

Connects ONLY to the user's local Ollama daemon (``127.0.0.1:11434`` / ``[::1]:11434``) —
explicitly refusing any non-loopback hostname or IP so the application never communicates
with Google or any external server.

Capabilities:
1. Auto-discovers locally installed Ollama models (prioritizing ``ootr-chaos-qwen3.8``,
   ``qwen3.8:27b``, ``qwen3-coder:30b``, ``qwen2.5-coder:14b``).
2. **Git-Diff Smart Option Targeting**: reads local ``git diff`` and suggests exact option
   pins to stress-test newly changed files.
3. **Offline Failure & Outlier Triage**: streams a structured root-cause engineering review
   of any failures, precheck rejections, and high-attempt near-deadlock seeds.
4. **Adaptive Adversarial Wave Synthesis**: generates targeted option-override dictionaries
   designed to break fragile bottlenecks discovered in the previous run.
"""
from __future__ import annotations

import json
from pathlib import Path
import re
import subprocess
from typing import Any, Callable
import urllib.request
from urllib.parse import urlparse

from oot_rando.chaos_tester.schema import discover_option_descriptors

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})

PREFERRED_MODEL_ORDER = (
    "ootr-chaos-qwen3.8:latest",
    "ootr-chaos-qwen3.8",
    "qwen3-coder:30b",
    "qwen3.8:27b",
    "qwen3.8:latest",
    "qwen2.5-coder:14b",
    "qwen2.5-coder:1.5b",
)


def _validate_loopback_endpoint(base_url: str) -> tuple[str, int]:
    """Enforce air-gapped local loopback policy: reject any non-local host."""
    parsed = urlparse(base_url if "://" in base_url else f"http://{base_url}")
    if parsed.scheme not in ("http",):
        raise ValueError(f"Only local HTTP loopback is permitted for Ollama (got scheme {parsed.scheme!r}).")
    host = (parsed.hostname or "").lower()
    if host not in LOOPBACK_HOSTS:
        raise ValueError(
            f"Refusing non-loopback host {host!r}: Chaos Studio is strictly offline/local-only."
        )
    port = parsed.port or 11434
    return ("127.0.0.1" if host == "localhost" else host), port


def list_local_ollama_models(base_url: str = "http://127.0.0.1:11434", timeout: float = 2.5) -> list[dict[str, Any]]:
    """Return locally installed Ollama models sorted with Qwen3.8 / Qwen3-Coder first."""
    host, port = _validate_loopback_endpoint(base_url)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    models: list[dict[str, Any]] = []
    try:
        url_host = f"[{host}]" if ":" in host else host
        with opener.open(f"http://{url_host}:{port}/api/tags", timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            if resp.status == 200:
                data = json.loads(raw)
                for m in data.get("models", ()):
                    name = m.get("name", "")
                    size_gb = round(float(m.get("size", 0)) / (1024**3), 1)
                    models.append({"name": name, "size_gb": size_gb})
    except Exception:
        # Fallback to local `ollama list` CLI if daemon hasn't been woken yet
        try:
            proc = subprocess.run(["ollama", "list"], capture_output=True, text=True, timeout=3.0, check=False)
            if proc.returncode == 0:
                for line in proc.stdout.splitlines()[1:]:
                    parts = line.split()
                    if parts:
                        models.append({"name": parts[0], "size_gb": 0.0})
        except Exception:
            pass

    def _rank(entry: dict[str, Any]) -> tuple[int, str]:
        name = entry["name"]
        for idx, pref in enumerate(PREFERRED_MODEL_ORDER):
            if name == pref or name.startswith(pref + ":"):
                return (idx, name)
        if "qwen3" in name.lower():
            return (len(PREFERRED_MODEL_ORDER), name)
        return (len(PREFERRED_MODEL_ORDER) + 1, name)

    models.sort(key=_rank)
    return models


def collect_local_git_context(repo_root: Path, max_diff_chars: int = 6000) -> dict[str, str]:
    """Read local git branch, HEAD commit, and working-tree / HEAD diff summary."""
    info = {"branch": "unknown", "commit": "unknown", "status": "", "diff_stat": "", "diff_excerpt": ""}
    try:
        br = subprocess.run(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            cwd=repo_root, capture_output=True, text=True, timeout=2.5, check=False,
        )
        if br.returncode == 0:
            info["branch"] = br.stdout.strip()
        sha = subprocess.run(
            ["git", "log", "-n", "1", "--pretty=format:%h %s (%cr)"],
            cwd=repo_root, capture_output=True, text=True, timeout=2.5, check=False,
        )
        if sha.returncode == 0:
            info["commit"] = sha.stdout.strip()
        st = subprocess.run(
            ["git", "status", "-sb"],
            cwd=repo_root, capture_output=True, text=True, timeout=2.5, check=False,
        )
        if st.returncode == 0:
            info["status"] = st.stdout.strip()

        # Check uncommitted diff first; if clean, show HEAD~1..HEAD diff so recent commits are testable!
        diff_stat = subprocess.run(
            ["git", "diff", "--stat"],
            cwd=repo_root, capture_output=True, text=True, timeout=3.0, check=False,
        )
        stat_txt = diff_stat.stdout.strip() if diff_stat.returncode == 0 else ""
        diff_cmd = ["git", "diff", "--unified=2", "--", "src/"]
        if not stat_txt:
            diff_stat = subprocess.run(
                ["git", "diff", "--stat", "HEAD~1", "HEAD"],
                cwd=repo_root, capture_output=True, text=True, timeout=3.0, check=False,
            )
            stat_txt = (diff_stat.stdout.strip() if diff_stat.returncode == 0 else "") + " (HEAD~1..HEAD)"
            diff_cmd = ["git", "diff", "--unified=2", "HEAD~1", "HEAD", "--", "src/"]

        info["diff_stat"] = stat_txt
        diff_body = subprocess.run(
            diff_cmd, cwd=repo_root, capture_output=True, text=True, timeout=3.5, check=False,
        )
        if diff_body.returncode == 0 and diff_body.stdout:
            info["diff_excerpt"] = diff_body.stdout[:max_diff_chars]
    except Exception:
        pass
    return info


def stream_local_ollama_generate(
    model: str,
    prompt: str,
    system: str = "",
    base_url: str = "http://127.0.0.1:11434",
    temperature: float = 0.15,
    num_ctx: int = 16384,
    think: bool | None = False,
    on_chunk: Callable[[str], None] | None = None,
    should_abort: Callable[[], bool] | None = None,
    timeout: float = 180.0,
) -> str:
    """Stream tokens from local ``127.0.0.1`` Ollama ``/api/generate`` endpoint."""
    host, port = _validate_loopback_endpoint(base_url)
    payload: dict[str, Any] = {
        "model": model,
        "prompt": prompt,
        "stream": True,
        "options": {
            "temperature": temperature,
            "num_ctx": num_ctx,
        },
    }
    if system:
        payload["system"] = system
    if think is not None:
        payload["think"] = think

    body = json.dumps(payload).encode("utf-8")
    url_host = f"[{host}]" if ":" in host else host
    req = urllib.request.Request(
        f"http://{url_host}:{port}/api/generate",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    chunks: list[str] = []
    with opener.open(req, timeout=timeout) as resp:
        for raw_line in resp:
            if should_abort and should_abort():
                break
            txt = raw_line.decode("utf-8", errors="replace").strip()
            if not txt:
                continue
            obj = json.loads(txt)
            if not isinstance(obj, dict):
                continue
            piece = obj.get("response") or ""
            if piece:
                chunks.append(piece)
                if on_chunk:
                    on_chunk(piece)
            if obj.get("done"):
                break
    return "".join(chunks)


def build_git_diff_targeting_prompt(repo_root: Path) -> str:
    """Construct a prompt asking local Qwen to map recent code changes to option pins."""
    git_ctx = collect_local_git_context(repo_root, max_diff_chars=5000)
    descs = discover_option_descriptors()
    schema_lines = [
        f"- {d.name} ({d.tab}): values={list(d.supported_values[:8])}, default={d.default!r}"
        for d in descs
        if d.kind != "items" and len(d.supported_values) > 1
    ]
    return (
        "Analyze the recent local git changes in this OoT Remake Randomizer repository and recommend:\n"
        "1. Which Chaos Profile to run (`universal_chaos`, `max_chaos`, `adversarial_bottlenecks`, `forging_focus`, `preset_regression`).\n"
        "2. Specific option pins (`pinned_options` JSON object using exact option names and valid values below) that directly exercise the modified logic/patching paths.\n"
        "3. Top 3 potential edge cases or invariants to watch for.\n\n"
        f"Git Branch: {git_ctx['branch']}\n"
        f"Latest Commit: {git_ctx['commit']}\n"
        f"Diff Stat:\n{git_ctx['diff_stat']}\n\n"
        f"Code Diff Excerpt:\n```diff\n{git_ctx['diff_excerpt'][:3800]}\n```\n\n"
        "Supported Fuzzable Options:\n"
        + "\n".join(schema_lines)
        + "\n\nInclude a fenced ```json block at the end with format:\n"
        '```json\n{"profile": "adversarial_bottlenecks", "open_forest": "fuzz", "pinned_options": {"option_name": "value"}}\n```'
    )


def parse_suggested_pins_json(llm_text: str) -> dict[str, Any] | None:
    """Extract and validate a JSON configuration block returned by local Ollama."""
    blocks = re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", llm_text, flags=re.S)
    candidates = blocks + re.findall(r'(\{"profile".*?\})', llm_text, flags=re.S)
    valid_map = {d.name: d for d in discover_option_descriptors()}
    for raw in reversed(candidates):
        try:
            obj = json.loads(raw)
            if not isinstance(obj, dict):
                continue
            raw_pins = obj.get("pinned_options")
            clean_pins: dict[str, Any] = {}
            if isinstance(raw_pins, dict):
                for k, v in raw_pins.items():
                    desc = valid_map.get(k)
                    if desc and v in desc.supported_values:
                        clean_pins[k] = v
            return {
                "profile": obj.get("profile", "adversarial_bottlenecks"),
                "open_forest": obj.get("open_forest", "fuzz"),
                "pinned_options": clean_pins,
            }
        except Exception:
            continue
    return None
