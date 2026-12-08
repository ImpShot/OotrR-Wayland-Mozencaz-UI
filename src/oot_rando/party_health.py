"""Seed/party health diagnostics and non-destructive preflight checks for mods/ operations."""
import json
import logging
import os
from pathlib import Path
import shutil
import uuid

from oot_rando.randomizer.artifact import read_artifact

_LOG = logging.getLogger(__name__)


def preflight_mods_operation(
    target_mods,
    *,
    required_bytes=256 * 1024 * 1024,
    min_error_bytes=32 * 1024 * 1024,
    source_paths=(),
    allow_missing_parents=False,
):
    "Verify write access, free disk space, source archives, and read-only locks before modifying mods/."
    target = Path(target_mods)
    warnings = []
    errors = []
    free_bytes = None

    check_dir = target if target.exists() else target.parent
    if allow_missing_parents and not check_dir.exists():
        probe_anc = check_dir
        while probe_anc != probe_anc.parent and not probe_anc.exists():
            probe_anc = probe_anc.parent
        if probe_anc.exists():
            check_dir = probe_anc
    if not check_dir.exists():
        errors.append("Target directory does not exist: " + str(target))
    else:
        try:
            usage = shutil.disk_usage(check_dir)
            free_bytes = int(usage.free)
            if free_bytes < min_error_bytes:
                errors.append(
                    "Critically low disk space (" + str(free_bytes // (1024 * 1024)) + " MB free) at " + str(check_dir)
                )
            elif free_bytes < required_bytes:
                warnings.append(
                    "Low disk space (" + str(free_bytes // (1024 * 1024)) + " MB free; recommended "
                    + str(required_bytes // (1024 * 1024)) + " MB)"
                )
        except OSError as exc:
            warnings.append("Unable to check disk space: " + str(exc))

        if target.is_dir():
            probe = target / (".oot-preflight-" + uuid.uuid4().hex + ".tmp")
            try:
                probe.write_bytes(b"ok")
                probe.unlink(missing_ok=True)
            except OSError as exc:
                errors.append("Mods directory is not writable: " + str(exc))

            merged = target / "Merged_Zelda_Rando"
            if merged.is_dir():
                try:
                    for entry in list(merged.iterdir())[:20]:
                        if not os.access(entry, os.W_OK):
                            warnings.append("Read-only item inside Merged_Zelda_Rando: " + entry.name)
                            break
                except OSError as exc:
                    warnings.append("Cannot inspect Merged_Zelda_Rando: " + str(exc))

    for src in source_paths:
        p = Path(src)
        if not p.exists():
            errors.append("Missing source archive or folder: " + str(p))
        elif not os.access(p, os.R_OK):
            errors.append("Unreadable source archive or folder: " + str(p))

    ok = len(errors) == 0
    summary = (
        "Preflight " + ("OK" if ok else "FAILED")
        + " for " + str(target)
        + " (errors=" + str(len(errors))
        + ", warnings=" + str(len(warnings))
        + (", free_mb=" + str(free_bytes // (1024 * 1024)) if free_bytes is not None else "")
        + ")"
    )
    _LOG.info("%s", summary)
    return {
        "ok": ok,
        "errors": errors,
        "warnings": warnings,
        "free_bytes": free_bytes,
        "summary": summary,
    }


def check_party_health(library, ident, *, stage_root=None):
    """Inspect a party bundle, manifest, checks, saves, archived merge, and live mods state."""
    checks = []

    def add(level, code, message):
        checks.append({"level": level, "code": code, "message": message})

    try:
        party = library.get(ident)
    except Exception as exc:
        add("error", "party_meta", "Cannot load party metadata: " + str(exc))
        return {"ok": False, "party_id": ident, "name": "", "active": False, "checks": checks}

    active = getattr(library, "active_id", None) == ident
    seed_dir = library.bundle(party) / "seed"
    if not seed_dir.is_dir():
        add("error", "seed_missing", "Party seed snapshot folder is missing.")
    else:
        try:
            manifest, _ = read_artifact(seed_dir)
            if manifest.get("seed_id") != party.get("seed_id"):
                add("error", "seed_mismatch", "Snapshot manifest seed_id does not match party.json.")
            else:
                add("ok", "manifest", "Manifest verified (" + str(party.get("seed_id"))[:12] + ").")
        except Exception as exc:
            add("error", "manifest_invalid", "Invalid seed manifest: " + str(exc))
        if (seed_dir / "tracking.json").is_file():
            add("ok", "tracking_file", "tracking.json present.")
        elif (seed_dir / "checks.json").is_file():
            add("ok", "checks_file", "checks.json present.")
        else:
            add("warn", "checks_missing", "tracking.json / checks.json missing from seed snapshot.")

    mods_dir = Path(party["mods"])
    if not mods_dir.is_dir():
        add("warn", "mods_missing", "Target mods folder not found: " + str(mods_dir))
    elif not os.access(mods_dir, os.W_OK):
        add("error", "mods_readonly", "Target mods folder is not writable: " + str(mods_dir))
    else:
        add("ok", "mods_dir", "Target mods folder available.")
        if active:
            live_overlay = mods_dir / "zz_Midna_Compat_Overlay"
            live_merged = mods_dir / "Merged_Zelda_Rando"
            live_seed = mods_dir / party["mod_name"]
            if live_overlay.is_dir():
                overlay_meta_path = live_overlay / "midna_overlay_manifest.json"
                if not overlay_meta_path.is_file():
                    overlay_meta_path = live_overlay / ".midna_merge_meta.json"
                overlay_seed_id = ""
                if overlay_meta_path.is_file():
                    try:
                        mdata = json.loads(overlay_meta_path.read_text(encoding="utf-8"))
                        if isinstance(mdata, dict):
                            overlay_seed_id = str(mdata.get("seed_id") or "")
                    except Exception:
                        overlay_seed_id = ""
                expected_seed_id = str(party.get("seed_id") or "")
                if overlay_seed_id and expected_seed_id and overlay_seed_id != expected_seed_id:
                    add(
                        "warn",
                        "merge_stale_seed",
                        "zz_Midna_Compat_Overlay in mods/ was built for a different seed (" + overlay_seed_id[:12] + ").",
                    )
                else:
                    add("ok", "live_merged", "zz_Midna_Compat_Overlay is active in mods/.")
                if live_seed.is_dir():
                    add("ok", "live_seed", "Raw seed folder is mounted alongside zz_Midna_Compat_Overlay.")
                else:
                    add("warn", "live_missing", "zz_Midna_Compat_Overlay is present, but raw seed folder is missing from mods/.")
            elif live_merged.is_dir():
                merge_meta_path = live_merged / ".midna_merge_meta.json"
                merged_seed_id = ""
                if merge_meta_path.is_file():
                    try:
                        mdata = json.loads(merge_meta_path.read_text(encoding="utf-8"))
                        if isinstance(mdata, dict):
                            merged_seed_id = str(mdata.get("seed_id") or "")
                    except Exception:
                        merged_seed_id = ""
                expected_seed_id = str(party.get("seed_id") or "")
                if merged_seed_id and expected_seed_id and merged_seed_id != expected_seed_id:
                    add(
                        "warn",
                        "merge_stale_seed",
                        "Merged_Zelda_Rando in mods/ was built for a different seed (" + merged_seed_id[:12] + ").",
                    )
                else:
                    add("ok", "live_merged", "Merged_Zelda_Rando is active in mods/.")
                if live_seed.is_dir():
                    add("warn", "dual_seed_enabled", "Both Merged_Zelda_Rando and raw seed folder exist in mods/.")
            elif live_seed.is_dir():
                add("ok", "live_seed", "Raw seed folder is active in mods/.")
            else:
                add("warn", "live_missing", "Neither Merged_Zelda_Rando nor raw seed folder is in mods/.")

    from oot_rando.path_safety import SAVE_ACCOUNT_HEADROOM, SEED_ROMFS_HEADROOM, validate_path_headroom
    for p_val, p_lbl, p_head in ((mods_dir, "Mods folder", SEED_ROMFS_HEADROOM), (Path(party["saves"]), "Save folder", SAVE_ACCOUNT_HEADROOM)):
        try:
            validate_path_headroom(p_val, max_relative_len=p_head, label=p_lbl)
        except ValueError as exc:
            add("warn", "path_length", str(exc))
    live_saves = Path(party["saves"])
    snap_saves = library.bundle(party) / "save"
    if active:
        if not live_saves.is_dir():
            add("warn", "saves_missing", "Active save folder not found: " + str(live_saves))
        else:
            sav_files = list(live_saves.rglob("*.sav"))
            if sav_files:
                add("ok", "saves_present", "Found " + str(len(sav_files)) + " live save file(s).")
            elif snap_saves.is_dir() and list(snap_saves.rglob("*.sav")):
                add("warn", "saves_snapshot_only", "Live save folder is empty (snapshot backup still has saves).")
            else:
                add("ok", "saves_empty", "Live save folder exists (no .sav written yet).")
    else:
        if not snap_saves.is_dir():
            add("warn", "saves_missing", "Party snapshot save folder missing.")
        else:
            sav_files = list(snap_saves.rglob("*.sav"))
            if sav_files:
                add("ok", "saves_present", "Found " + str(len(sav_files)) + " archived save file(s).")
            else:
                add("ok", "saves_empty", "Archived save folder exists (not started yet).")

    arch_root = library.folder(ident) / "midna_merged"
    arch_overlay = arch_root / "zz_Midna_Compat_Overlay"
    arch_merged = arch_root / "Merged_Zelda_Rando"
    arch_meta = arch_root / "meta.json"
    if arch_overlay.is_dir() or arch_merged.is_dir():
        arch_label = "zz_Midna_Compat_Overlay" if arch_overlay.is_dir() else "Merged_Zelda_Rando"
        try:
            meta = json.loads(arch_meta.read_text(encoding="utf-8")) if arch_meta.is_file() else {}
            if meta.get("seed_id") == party.get("seed_id"):
                add("ok", "archived_merge", f"Archived {arch_label} ready for auto-restore.")
            else:
                add("warn", "archived_merge_stale", f"Archived {arch_label} seed_id does not match party.")
        except Exception:
            add("warn", "archived_merge_corrupt", f"Archived {arch_label} metadata is unreadable.")

    if stage_root is not None:
        sr = Path(stage_root)
        if sr.is_dir():
            leftover = [p.name for p in sr.iterdir() if p.is_dir() and not p.name.startswith(".")]
            if leftover:
                add("warn", "staged_leftovers", "Staged mods awaiting re-merge: " + ", ".join(sorted(leftover)))

    ok = not any(c["level"] == "error" for c in checks)
    return {
        "ok": ok,
        "party_id": ident,
        "name": party.get("name") or "",
        "active": active,
        "checks": checks,
    }


_PLAIN_CHECK_EXPLANATIONS = {
    "party_meta": (
        "Could not read this adventure's saved metadata.",
        "Check that the My Games library folder is still accessible on disk.",
    ),
    "seed_missing": (
        "The stored randomizer seed backup for this adventure is missing.",
        "Re-import the seed folder or regenerate this adventure from Home / New seed.",
    ),
    "seed_mismatch": (
        "The stored seed files do not match this adventure's ID.",
        "Activate another adventure or re-import the matching seed folder.",
    ),
    "manifest_invalid": (
        "The seed's manifest.json file could not be read.",
        "Regenerate the seed so a clean manifest is written.",
    ),
    "manifest": ("Seed files and randomizer rules are intact.", ""),
    "tracking_file": ("Location tracker data is ready.", ""),
    "checks_file": ("Location check list is ready.", ""),
    "checks_missing": (
        "Tracker location file is missing from this seed backup.",
        "The game will still run, or you can regenerate the seed to restore live tracking.",
    ),
    "mods_missing": (
        "The game's mods folder could not be found at its previous location.",
        "Open Setup and re-select your Longshot or emulator mods folder.",
    ),
    "mods_readonly": (
        "The game's mods folder is read-only or locked by another program.",
        "Close the game and check folder permissions.",
    ),
    "mods_dir": ("Game mods folder is reachable and writable.", ""),
    "live_merged": ("Installed in game mods/ (merged with Midna's Devotion).", ""),
    "merge_stale_seed": (
        "Merged_Zelda_Rando in mods/ was built from an older or different seed.",
        "Open Midna's Devotion and click Apply & Build to refresh Merged_Zelda_Rando for this adventure.",
    ),
    "dual_seed_enabled": (
        "Both Merged_Zelda_Rando and a raw OoT_Randomizer_* seed folder are inside mods/ at the same time.",
        "Open Midna's Devotion and click Apply & Build so only Merged_Zelda_Rando stays active in mods/.",
    ),
    "live_seed": ("Installed in game mods/ and ready to launch.", ""),
    "live_missing": (
        "This adventure is marked Active, but its seed folder is not currently inside mods/.",
        "Click Park, then Activate again (or click MERGE NOW in Midna's Devotion) to put it back.",
    ),
    "path_length": (
        "One of your game or save folder paths is very deep and close to Windows path limits.",
        "Move your Longshot folder closer to the drive root (for example C:/Games/Longshot) or enable Windows Long Paths.",
    ),
    "saves_missing": (
        "Save folder was not found yet.",
        "Launch the game once and save after the opening cutscene so the folder is created.",
    ),
    "saves_present": ("Save progress files are present and linked.", ""),
    "saves_snapshot_only": (
        "The live save folder is currently empty, though your backup snapshot still has saves.",
        "Park and Activate this adventure again to restore its backed-up save files.",
    ),
    "saves_empty": ("Save folder is ready (no in-game save written yet).", ""),
    "archived_merge": ("Saved Midna's Devotion mod merge is ready for automatic restore.", ""),
    "archived_merge_stale": (
        "An older Midna mod merge was saved from a previous seed.",
        "Open Midna's Devotion and click MERGE NOW to refresh your mods for this seed.",
    ),
    "archived_merge_corrupt": (
        "The saved Midna mod merge metadata could not be read.",
        "Open Midna's Devotion and click MERGE NOW to rebuild cleanly.",
    ),
    "staged_leftovers": (
        "Extra mods were temporarily parked during seed setup and are waiting to be re-merged.",
        "Open Midna's Devotion and click MERGE NOW before starting the game.",
    ),
}


def format_party_health_plain(report: dict) -> tuple[str, str]:
    nl = chr(10)
    party_name = str(report.get("name") or "Adventure").strip()
    is_active = bool(report.get("active"))
    checks = list(report.get("checks") or [])

    errors = [c for c in checks if c.get("level") == "error"]
    warns = [c for c in checks if c.get("level") == "warn"]
    oks = [c for c in checks if c.get("level") == "ok"]

    if errors:
        title = "Adventure Check — Needs Attention"
        headline = f"{party_name}: {len(errors)} problem(s) need to be fixed before playing."
    elif warns:
        title = "Adventure Check — Playable with Notes"
        headline = f"{party_name}: playable, with {len(warns)} helpful note(s) below."
    else:
        title = "Adventure Check — Healthy & Ready"
        state_lbl = "currently installed and ready to play" if is_active else "safely stored and ready whenever you activate it"
        headline = f"{party_name} is {state_lbl}."

    sections = [headline]

    if errors or warns:
        issue_lines = []
        for item in errors + warns:
            code = str(item.get("code") or "")
            raw_msg = str(item.get("message") or "")
            icon = "✕" if item.get("level") == "error" else "⚠"
            friendly, fix_tip = _PLAIN_CHECK_EXPLANATIONS.get(code, (raw_msg, ""))
            line = f"{icon} {friendly}"
            if code in ("staged_leftovers", "path_length") and raw_msg:
                line += f" ({raw_msg})"
            if fix_tip:
                line += f"{nl}   How to fix: {fix_tip}"
            issue_lines.append(line)
        sections.append("What to check:" + nl + nl.join(issue_lines))

    if oks:
        ok_lines = []
        for item in oks:
            code = str(item.get("code") or "")
            raw_msg = str(item.get("message") or "")
            friendly, _ = _PLAIN_CHECK_EXPLANATIONS.get(code, (raw_msg, ""))
            ok_lines.append(f"✓ {friendly}")
        sections.append("Verified:" + nl + nl.join(ok_lines))

    return title, (nl + nl).join(sections)
