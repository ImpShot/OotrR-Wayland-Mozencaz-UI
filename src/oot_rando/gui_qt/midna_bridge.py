"""Rollback-safe Midna Merged_Zelda_Rando bridge shared by My Games, New Seed, and Multiworld."""
import json
import logging
import os
import shutil
import uuid
from pathlib import Path
from typing import Any, Callable, Optional, Tuple

from oot_rando.paths import data_dir

_LOG = logging.getLogger(__name__)
_INITIAL_DATA_DIR = data_dir()


def midna_stage_root(midna_window: Any = None) -> Path:
    """Return Midna staged_for_generation directory or a safe data_dir fallback."""
    if midna_window is not None:
        cfg = getattr(midna_window, "cfg", None)
        staged = (
            (getattr(cfg, "staged_for_generation_dir", "") or getattr(cfg, "staged_mods_dir", ""))
            if cfg is not None
            else ""
        )
        if staged:
            return Path(staged)
    try:
        from oot_rando.midnas_devotion.core.config import AppConfig
        app_cfg = AppConfig()
        staged = getattr(app_cfg, "staged_for_generation_dir", "") or getattr(app_cfg, "staged_mods_dir", "")
        if staged:
            return Path(staged)
    except Exception:
        pass
    return data_dir() / "party-midna-staging"


def party_seed_dir(party_library: Any, party: dict) -> Path:
    """Return the live seed directory, falling back to its party snapshot if merged or migrated."""
    live_seed = Path(party["mods"]) / party["mod_name"]
    if live_seed.is_dir():
        return live_seed
    snapshot_seed = party_library.bundle(party) / "seed"
    if snapshot_seed.is_dir():
        return snapshot_seed
    return live_seed


def party_merged_archive_dir(party_library: Any, party: dict) -> Path:
    """Return per-party archive directory storing Merged_Zelda_Rando while inactive."""
    return party_library.folder(party["id"]) / "midna_merged"


def archive_party_merged_mod(party_library: Any, party: dict, parked_merged_dir: Path, *, folder_name: str = "Merged_Zelda_Rando") -> None:
    """Archive a parked Merged_Zelda_Rando or zz_Midna_Compat_Overlay alongside its owning party folder."""
    archive_root = party_merged_archive_dir(party_library, party)
    archive_root.mkdir(parents=True, exist_ok=True)
    dst_merged = archive_root / folder_name
    for other_name in ("Merged_Zelda_Rando", "zz_Midna_Compat_Overlay"):
        if other_name != folder_name and (archive_root / other_name).exists():
            shutil.rmtree(archive_root / other_name, ignore_errors=True)
    prev_backup = None
    if dst_merged.exists() or dst_merged.is_symlink():
        prev_backup = archive_root / (".prev-merged-" + uuid.uuid4().hex)
        shutil.move(str(dst_merged), str(prev_backup))
    try:
        shutil.move(str(parked_merged_dir), str(dst_merged))
        meta = {
            "seed_id": party.get("seed_id") or "",
            "mod_name": party.get("mod_name") or "",
            "folder_name": folder_name,
        }
        midna_meta_path = dst_merged / ".midna_merge_meta.json"
        if midna_meta_path.is_file():
            try:
                mdata = json.loads(midna_meta_path.read_text(encoding="utf-8"))
                if isinstance(mdata, dict) and mdata.get("merge_signature"):
                    meta["merge_signature"] = str(mdata["merge_signature"])
            except Exception:
                pass
        meta_tmp = archive_root / (".meta-" + uuid.uuid4().hex + ".tmp")
        meta_tmp.write_text(json.dumps(meta, indent=2), encoding="utf-8")
        os.replace(str(meta_tmp), str(archive_root / "meta.json"))
    except Exception:
        if prev_backup is not None and prev_backup.exists() and not dst_merged.exists():
            try:
                shutil.move(str(prev_backup), str(dst_merged))
            except Exception:
                _LOG.debug("Failed restoring previous archived merge for %s", party.get("id"), exc_info=True)
        raise
    if prev_backup is not None and prev_backup.exists():
        shutil.rmtree(prev_backup, ignore_errors=True)


def restore_party_merged_mod(party_library: Any, party: dict) -> bool:
    """Restore a party archived zz_Midna_Compat_Overlay or Merged_Zelda_Rando into mods/ when its seed_id matches."""
    archive_root = party_merged_archive_dir(party_library, party)
    meta_path = archive_root / "meta.json"
    if not meta_path.is_file():
        return False
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except Exception:
        return False
    expected_seed = party.get("seed_id") or ""
    if not expected_seed or meta.get("seed_id") != expected_seed:
        return False
    folder_name = str(meta.get("folder_name") or "Merged_Zelda_Rando")
    if folder_name not in ("Merged_Zelda_Rando", "zz_Midna_Compat_Overlay"):
        folder_name = "Merged_Zelda_Rando"
    archived_merged = archive_root / folder_name
    if not archived_merged.is_dir():
        for alt in ("zz_Midna_Compat_Overlay", "Merged_Zelda_Rando"):
            if (archive_root / alt).is_dir():
                folder_name = alt
                archived_merged = archive_root / alt
                break
        else:
            return False
    target_mods = Path(party["mods"])
    live_merged = target_mods / folder_name
    live_seed = target_mods / party["mod_name"]
    if not target_mods.is_dir() or live_merged.exists():
        return False
    shutil.move(str(archived_merged), str(live_merged))
    if folder_name == "Merged_Zelda_Rando":
        if live_seed.is_dir():
            shutil.rmtree(live_seed, ignore_errors=True)
    else:
        from oot_rando.longshot_v4 import MIDNA_COMPAT_OVERLAY_ID, register_single_mod_in_profile
        try:
            register_single_mod_in_profile(
                target_mods,
                folder_name,
                mod_id=MIDNA_COMPAT_OVERLAY_ID,
                name="Midna Compatibility Overlay",
                order="last",
                enabled=True,
            )
        except Exception:
            _LOG.debug("Could not sync restored thin overlay in profile.json", exc_info=True)
    return True


def run_with_midna_bridge(
    party_library: Any,
    target_mods: Any,
    target_manifest: Any,
    action: Callable[[], Any],
    *,
    outgoing: Optional[dict] = None,
    midna_window: Any = None,
) -> Tuple[Any, str]:
    """Prepare live mods/ for a party switch or generation when Midna merged mods exist."""
    from oot_rando.parties import _copy
    from oot_rando.party_health import preflight_mods_operation
    from oot_rando.randomizer.mods_folder import conflicting_mods

    party_library._closed()
    target_mods = Path(target_mods)
    pf = preflight_mods_operation(target_mods)
    if not pf["ok"]:
        raise RuntimeError("; ".join(pf["errors"]))
    if outgoing is None and party_library.active_id:
        outgoing = party_library.get(party_library.active_id)

    restored_outgoing = None
    parked_merged = []
    staged_moves = []

    try:
        # 1. Restore a clean outgoing seed copy if Midna folded it into Merged_Zelda_Rando
        if outgoing:
            out_mods = Path(outgoing["mods"])
            out_seed = out_mods / outgoing["mod_name"]
            if out_mods.is_dir() and not out_seed.exists():
                snap_seed = party_library.bundle(outgoing) / "seed"
                if snap_seed.is_dir():
                    _copy(snap_seed, out_seed)
                    restored_outgoing = out_seed

        # 2. Park Merged_Zelda_Rando / zz_Midna_Compat_Overlay outside mods/ (instant rollback-safe rename)
        mods_dirs = []
        if outgoing:
            mods_dirs.append(Path(outgoing["mods"]))
        if target_mods not in mods_dirs:
            mods_dirs.append(target_mods)
        for mdir in mods_dirs:
            for mfolder_name in ("zz_Midna_Compat_Overlay", "Merged_Zelda_Rando"):
                merged = mdir / mfolder_name
                if merged.is_dir():
                    park_parent = mdir.parent if mdir.parent != mdir else data_dir() / "party-midna-staging"
                    park_parent.mkdir(parents=True, exist_ok=True)
                    parked = park_parent / (".midna-merged-tmp-" + uuid.uuid4().hex)
                    shutil.move(str(merged), str(parked))
                    parked_merged.append((mdir, merged, parked))

        # 3. Auto-stage any remaining conflicting live mods so Midna can re-merge them cleanly
        if target_mods.is_dir() and target_manifest is not None:
            skip = outgoing["mod_name"] if outgoing and Path(outgoing["mods"]) == target_mods else ""
            conflicts = conflicting_mods(target_mods, target_manifest, skip)
            if conflicts:
                stage_root = midna_stage_root(midna_window)
                stage_root.mkdir(parents=True, exist_ok=True)
                for mod_name in conflicts:
                    src_mod = target_mods / mod_name
                    if src_mod.is_dir():
                        dst_mod = stage_root / mod_name
                        prev_backup = None
                        if dst_mod.exists() or dst_mod.is_symlink():
                            prev_backup = stage_root / (".midna-stage-prev-" + uuid.uuid4().hex)
                            shutil.move(str(dst_mod), str(prev_backup))
                        shutil.move(str(src_mod), str(dst_mod))
                        staged_moves.append((src_mod, dst_mod, prev_backup))

        result = action()
    except Exception:
        for src_mod, dst_mod, prev_backup in reversed(staged_moves):
            try:
                if (dst_mod.exists() or dst_mod.is_symlink()) and not (src_mod.exists() or src_mod.is_symlink()):
                    shutil.move(str(dst_mod), str(src_mod))
            except Exception:
                _LOG.debug("Rollback failed restoring staged mod %s", src_mod, exc_info=True)
            try:
                if prev_backup is not None and (prev_backup.exists() or prev_backup.is_symlink()) and not (dst_mod.exists() or dst_mod.is_symlink()):
                    shutil.move(str(prev_backup), str(dst_mod))
            except Exception:
                _LOG.debug("Rollback failed restoring previous staged copy %s", dst_mod, exc_info=True)
        if restored_outgoing is not None and restored_outgoing.exists():
            shutil.rmtree(restored_outgoing, ignore_errors=True)
        for _, orig_merged, parked in reversed(parked_merged):
            try:
                if parked.exists() and not orig_merged.exists():
                    shutil.move(str(parked), str(orig_merged))
            except Exception:
                _LOG.debug("Rollback failed restoring parked merged mod %s", orig_merged, exc_info=True)
        raise

    # Commit: archive outgoing Merged_Zelda_Rando and restore incoming if available
    outgoing_mods_res = Path(outgoing["mods"]).resolve() if outgoing else None
    archived_outgoing = False
    for mdir, orig_merged, parked in parked_merged:
        if not parked.exists():
            continue
        if outgoing and not archived_outgoing and mdir.resolve() == outgoing_mods_res:
            try:
                archive_party_merged_mod(party_library, outgoing, parked, folder_name=orig_merged.name)
                archived_outgoing = True
                continue
            except Exception:
                _LOG.warning("Failed archiving %s for party %s", orig_merged.name, outgoing.get("id"), exc_info=True)
        shutil.rmtree(parked, ignore_errors=True)
    for _, _, prev_backup in staged_moves:
        if prev_backup is not None:
            if prev_backup.is_symlink() or prev_backup.is_file():
                prev_backup.unlink(missing_ok=True)
            elif prev_backup.exists():
                shutil.rmtree(prev_backup, ignore_errors=True)

    is_active_target = (
        isinstance(result, dict)
        and bool(result.get("id"))
        and result.get("id") == getattr(party_library, "active_id", None)
        and bool(result.get("mods"))
    )
    restored_target_merged = False
    if is_active_target:
        try:
            restored_target_merged = restore_party_merged_mod(party_library, result)
        except Exception:
            _LOG.warning("Failed restoring Merged_Zelda_Rando for party %s", result.get("id"), exc_info=True)

    notes = []
    if archived_outgoing:
        notes.append("Archived previous Merged_Zelda_Rando")
    elif parked_merged:
        notes.append("Cleared previous Merged_Zelda_Rando")
    if restored_target_merged:
        notes.append("restored Merged_Zelda_Rando for this party")
    if staged_moves:
        names = ", ".join(src.name for src, _, _ in staged_moves)
        notes.append("staged conflicting mods (" + names + ")")

    switch_note = ""
    if notes:
        if not is_active_target:
            switch_note = "; ".join(notes) + "."
        elif restored_target_merged and not staged_moves:
            switch_note = "; ".join(notes) + ". You can start the game."
        else:
            midna_label = "Midna" + chr(39) + "s Devotion"
            switch_note = "; ".join(notes) + " — open " + midna_label + " and click Apply & Build to re-merge for this game."
    return result, switch_note


def generate_for_party(
    party_library: Any,
    party_name: str,
    nup: Path,
    mods: Path,
    saves: Path,
    settings: Any,
    progress: Callable[[str], None],
    *,
    ap_address: str = "",
    outgoing_address: Optional[str] = None,
    midna_window: Any = None,
    continuing: bool = False,
    tracker: Optional[Path] = None,
) -> Tuple[dict, str, str]:
    "Generate a seed in staging, preserve spoiler, and activate its party."
    import tempfile
    from oot_rando.gui.generation_worker import generate_isolated
    from oot_rando.gui_qt import state as _qt_state
    from oot_rando.path_safety import fs_path
    from oot_rando.party_health import preflight_mods_operation
    from oot_rando.randomizer.artifact import read_artifact
    from oot_rando.randomizer.mods_folder import validate_nup_file

    settings.validate_supported()
    party_library._name(party_name)
    validate_nup_file(nup)
    mods_p, saves_p = party_library.preflight_generation(
        party_name, mods, saves, settings, continuing=continuing
    )
    pf_mods = preflight_mods_operation(
        mods_p, source_paths=[nup], allow_missing_parents=True
    )
    if not pf_mods["ok"]:
        raise ValueError("; ".join(pf_mods["errors"]))
    staging = data_dir() / "party-generation"
    staging.mkdir(parents=True, exist_ok=True)
    pf_stage = preflight_mods_operation(staging, allow_missing_parents=True)
    if not pf_stage["ok"]:
        raise ValueError("; ".join(pf_stage["errors"]))
    cur_data_gen = data_dir() / "generated"
    if cur_data_gen != (_INITIAL_DATA_DIR / "generated"):
        archive_root = cur_data_gen
    else:
        archive_root = Path(_qt_state.ARCHIVE)
    archive_root.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="g-", dir=fs_path(staging)) as temporary:
        temp_path = Path(temporary)
        from oot_rando.patching.randomize_kokiri import TITLE
        staging_mods = temp_path / TITLE
        installed = generate_isolated(
            nup, staging_mods, settings, archive_root, progress
        )
        installed_dir = Path(
            installed[0] if isinstance(installed, tuple) else installed
        )
        manifest, _ = read_artifact(installed_dir)
        meta_names = ("spoiler.json", "spoiler.txt", "checks.json", "manifest.json")
        has_sp = any(
            (installed_dir / fn).is_file() for fn in ("spoiler.json", "spoiler.txt")
        )
        if has_sp:
            archive_seed = archive_root / installed_dir.name
            archive_seed.mkdir(parents=True, exist_ok=True)
            for fn in meta_names:
                src_f = installed_dir / fn
                if src_f.is_file():
                    shutil.copy2(src_f, archive_seed / fn)

        def commit():
            party = party_library.create(
                party_name,
                installed_dir,
                mods_p,
                saves_p,
                tracker=tracker,
                ap_address=ap_address,
                continue_active=continuing,
            )
            return party_library.activate(party["id"], outgoing_address)

        party, switch_note = run_with_midna_bridge(
            party_library,
            mods_p,
            manifest,
            commit,
            midna_window=midna_window,
        )
        return party, str(party_seed_dir(party_library, party)), switch_note
