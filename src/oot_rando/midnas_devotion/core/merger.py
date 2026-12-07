"""Build orchestrator for assembling ``Merged_Zelda_Rando`` and syncing standalone mods.

Executes an 8-stage pipeline:
  1. Character mod base layer
  2. Randomizer seed overlay
  3. Ordered visual / UI / model integration (BLARC + BNTX N-way merges)
  4. Havok cloth stripping for character-swapped NPCs
  5. N-way Mals dialogue archive merging across all present locales
  6. RESTBL merging and safety headroom bumps (+20 MB for oversized BFRES models)
  7. Standalone drop-in mod sync (Sandbox copy vs. Live move)
  8. Shared BGM / ``.bars`` 3-way auto-merging with original-file stashing
"""
from __future__ import annotations
from pathlib import Path

import contextlib
import json
import logging
import os
from concurrent.futures import ThreadPoolExecutor
import shutil
import stat
import sys
import time
from oot_rando.parallel import io_workers, parallel_copy_tree
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple

import byml
import oead
import restbl

from oot_rando.midnas_devotion.core.config import (
    MIDNA_MERGE_META_FILENAME,
    MIDNA_MERGE_SCHEMA_VERSION,
    AppConfig,
    RSTB_REL,
    StandaloneMod,
    _norm_path_key,
)
from oot_rando.midnas_devotion.core.formats import (
    BARS_EXTS,
    EFFECT_FILE_INFO_REL,
    RSDB_EXTS,
    CodecBundle,
    ensure_mod_restbl_headroom,
    merge_actor_pack_layers,
    merge_bars_files,
    merge_blarc_layers,
    merge_bntx_layers,
    merge_effect_file_info_layers,
    merge_elink_layers,
    merge_mals_layers,
    merge_restbl_from_mod,
    merge_rsdb_layers,
    patch_npc_cloth,
    read_maybe_zstd,
    repair_xlink_call_hashes,
    write_maybe_zstd,
)

_LOG = logging.getLogger(__name__)


def _rmtree_safe(path: str | Path, *, ignore_errors: bool = False) -> None:
    """Remove a directory, file, or symlink safely, clearing Windows read-only flags and retrying transient locks."""
    from oot_rando.path_safety import fs_path

    raw_s = str(path)
    fp = fs_path(raw_s)
    if not (os.path.islink(raw_s) or os.path.islink(fp) or os.path.exists(fp)):
        return

    def _clear_readonly(func, p, _exc):
        try:
            os.chmod(p, stat.S_IWRITE | stat.S_IREAD)
        except OSError:
            pass
        func(p)

    for attempt in range(5):
        try:
            if os.path.islink(raw_s) or os.path.islink(fp) or os.path.isfile(fp):
                try:
                    os.unlink(fp)
                except PermissionError:
                    try:
                        os.chmod(fp, stat.S_IWRITE | stat.S_IREAD)
                    except OSError:
                        pass
                    os.unlink(fp)
            elif os.path.isdir(fp):
                if sys.version_info >= (3, 12):
                    shutil.rmtree(fp, onexc=_clear_readonly)
                else:
                    shutil.rmtree(fp, onerror=_clear_readonly)
            return
        except FileNotFoundError:
            return
        except PermissionError:
            if attempt < 4:
                time.sleep(0.04)
                continue
            if ignore_errors:
                return
            raise
        except OSError:
            if ignore_errors:
                return
            raise


def _atomic_replace(src: str | Path, dst: str | Path) -> None:
    """Replace ``dst`` with ``src``, retrying transient Windows sharing violations."""
    from oot_rando.path_safety import fs_path

    src_fp = fs_path(str(src))
    dst_fp = fs_path(str(dst))
    for attempt in range(6):
        try:
            os.replace(src_fp, dst_fp)
            return
        except PermissionError:
            if os.path.isfile(dst_fp):
                try:
                    os.chmod(dst_fp, stat.S_IWRITE | stat.S_IREAD)
                except OSError:
                    pass
            if attempt >= 5:
                raise
            time.sleep(0.04)


def _remove_path(path: str) -> None:
    "Remove a directory, file, or symlink (including broken symlinks) safely."
    _rmtree_safe(path)


@dataclass
class BuildOptions:
    """User-selected layers and feature toggles for a single ``run_build`` pass."""

    char_path: Optional[str] = None
    rando_path: Optional[str] = None
    prefer_rando_logo: bool = False
    enabled_standalone_names: List[str] = field(default_factory=list)
    auto_merge_bars: bool = True
    thin_overlay: Optional[bool] = None
    full_standalone_pack: Optional[bool] = None


def _sync_standalone_mods(
    cfg: AppConfig,
    all_mods: List[StandaloneMod],
    standalone_enabled_names: List[str],
    core_merged_names: set[str],
    log: Callable[[str], None],
) -> None:
    """Mirror enabled pure-standalone mods into Sandbox or move them between Live/Staged/Disabled."""
    enabled_set = set(standalone_enabled_names)
    os.makedirs(cfg.target_mods_dir, exist_ok=True)
    custom_target = (
        (not cfg.sandbox_mode)
        and bool(getattr(cfg, "custom_out_dir", ""))
        and (not cfg.live_mods_dir or _norm_path_key(cfg.target_mods_dir) != _norm_path_key(cfg.live_mods_dir))
    )

    if cfg.sandbox_mode or custom_target:
        out_root = cfg.sandbox_mods_dir if cfg.sandbox_mode else cfg.target_mods_dir
        tag = "sandbox" if cfg.sandbox_mode else "custom-out"
        for mod in all_mods:
            dst = os.path.join(out_root, mod.name)
            if mod.name in enabled_set and mod.name not in core_merged_names:
                if _norm_path_key(mod.source_path) != _norm_path_key(dst):
                    _remove_path(dst)
                    shutil.copytree(mod.source_path, dst)
                bkp_dir = os.path.join(cfg.bars_originals_dir, mod.name)
                if os.path.isdir(bkp_dir):
                    for root, _, files in os.walk(bkp_dir):
                        for fn in files:
                            src_b = os.path.join(root, fn)
                            rel_b = os.path.relpath(src_b, bkp_dir)
                            dst_b = os.path.join(dst, "romfs", rel_b)
                            os.makedirs(os.path.dirname(dst_b), exist_ok=True)
                            shutil.copy2(src_b, dst_b)
                log(f"   [{tag}] Enabled standalone mod: {mod.name}")
            else:
                if os.path.exists(dst) or os.path.islink(dst):
                    _remove_path(dst)
                    log(f"   [{tag}] Removed duplicate/disabled folder: {mod.name}")
        return

    os.makedirs(cfg.disabled_mods_dir, exist_ok=True)
    os.makedirs(cfg.staged_mods_dir, exist_ok=True)
    for mod in all_mods:
        if mod.origin == "linked":
            continue
        live_p = os.path.join(cfg.live_mods_dir, mod.name)
        dis_p = os.path.join(cfg.disabled_mods_dir, mod.name)

        # Core-merged mods live inside Merged_Zelda_Rando; don't leave a colliding duplicate folder in live mods/.
        if mod.name in core_merged_names:
            if os.path.isdir(live_p):
                staged_p = os.path.join(cfg.staged_mods_dir, mod.name)
                _remove_path(staged_p)
                shutil.move(live_p, staged_p)
                log(f"   [live] Moved core-merged mod out of live mods/ -> staged_mods/: {mod.name}")
            continue

        if mod.name in enabled_set:
            if os.path.isdir(live_p):
                log(f"   [live] Kept active standalone mod: {mod.name}")
            elif os.path.isdir(dis_p):
                shutil.move(dis_p, live_p)
                log(f"   [live] Re-enabled standalone mod: {mod.name}")
            else:
                shutil.copytree(mod.source_path, live_p)
                log(f"   [live] Installed staged standalone mod: {mod.name}")
        else:
            if os.path.isdir(live_p):
                _remove_path(dis_p)
                shutil.move(live_p, dis_p)
                log(f"   [live] Moved disabled standalone mod to disabled_mods/: {mod.name}")


def _auto_merge_shared_bars(
    cfg: AppConfig,
    merged_dir: str,
    enabled_standalone_names: List[str],
    codecs: CodecBundle,
    log: Callable[[str], None],
) -> List[str]:
    """3-way merge any ``.bars``/``.bars.zs`` files shared by 2+ active mods into ``Merged_Zelda_Rando``.

    Updates RESTBL headroom for each merged archive and stashes (Live) or removes (Sandbox)
    duplicate ``.bars`` files from individual standalone mods so the merged table takes effect.
    """
    bars_owners: Dict[str, List[Tuple[str, str]]] = {}

    merged_romfs = os.path.join(merged_dir, "romfs")
    if os.path.isdir(merged_romfs):
        for rel in cfg._walk_romfs_rel(merged_dir):
            if rel.endswith(BARS_EXTS):
                bars_owners.setdefault(rel, []).append(("Merged_Zelda_Rando", os.path.join(merged_romfs, *rel.split("/"))))

    for mod_name in enabled_standalone_names:
        mod_dir = os.path.join(cfg.target_mods_dir, mod_name)
        if not os.path.isdir(os.path.join(mod_dir, "romfs")):
            continue
        for rel in cfg._walk_romfs_rel(mod_dir):
            if rel.endswith(BARS_EXTS):
                bars_owners.setdefault(rel, []).append((mod_name, os.path.join(mod_dir, "romfs", *rel.split("/"))))

    merged_bars_rels: List[str] = []
    restbl_bumps: Dict[str, Tuple[int, int]] = {}

    for rel, sources in sorted(bars_owners.items()):
        if len(sources) < 2:
            continue
        rel_parts = rel.split("/")
        van_p = os.path.join(cfg.romfs_dir, *rel_parts)
        if not os.path.isfile(van_p):
            log(f"   - Skipping {rel} auto-merge (not found in vanilla romfs/)")
            continue

        out_p = os.path.join(merged_dir, "romfs", *rel_parts)
        os.makedirs(os.path.dirname(out_p), exist_ok=True)
        merged_sz, van_sz, applied, conflicts = merge_bars_files(van_p, sources, out_p, codecs)
        merged_bars_rels.append(rel)

        # Canonical RESTBL keys use forward slashes without the .zs suffix.
        canon_key = rel[:-3] if rel.endswith(".zs") else rel
        restbl_bumps[canon_key] = (merged_sz, van_sz)

        mod_list_str = " + ".join(name for name, _ in sources)
        log(f"   + Merged {os.path.basename(rel)} from [{mod_list_str}] ({len(applied)} track edit(s), {merged_sz:,} B)")
        if conflicts:
            log(f"     Note: overlapping track edit(s): {', '.join(conflicts[:5])}")

        for mod_name, src_p in sources:
            if mod_name == "Merged_Zelda_Rando":
                continue
            if not os.path.isfile(src_p):
                continue
            custom_target = (
                (not cfg.sandbox_mode)
                and bool(getattr(cfg, "custom_out_dir", ""))
                and (not cfg.live_mods_dir or _norm_path_key(cfg.target_mods_dir) != _norm_path_key(cfg.live_mods_dir))
            )
            if cfg.sandbox_mode or custom_target:
                os.remove(src_p)
            else:
                bkp_p = os.path.join(cfg.bars_originals_dir, mod_name, *rel_parts)
                os.makedirs(os.path.dirname(bkp_p), exist_ok=True)
                shutil.move(src_p, bkp_p)

    marker_p = os.path.join(merged_dir, ".ootmodman_merged_bars.json")
    if merged_bars_rels:
        with open(marker_p, "w", encoding="utf-8") as f:
            json.dump(merged_bars_rels, f, indent=2)

        out_rstb = os.path.join(merged_dir, RSTB_REL)
        van_rstb = os.path.join(cfg.romfs_dir, RSTB_REL[len("romfs") + 1 :])
        if os.path.isfile(van_rstb):
            van_raw, _ = read_maybe_zstd(van_rstb, codecs)
            t_van = restbl.ResourceSizeTable.from_binary(van_raw)
            rstb_src = out_rstb if os.path.isfile(out_rstb) else van_rstb
            dst_raw, dst_cctx = read_maybe_zstd(rstb_src, codecs)
            t_dst = restbl.ResourceSizeTable.from_binary(dst_raw)

            bumped = 0
            for canon_key, (m_sz, v_sz) in restbl_bumps.items():
                van_entry = t_van.get_size(canon_key)
                van_margin = max(8192, (van_entry - v_sz)) if (van_entry and van_entry > v_sz) else 8192
                cur = t_dst.get_size(canon_key) or 0
                needed = m_sz + van_margin
                if needed > cur:
                    t_dst.set_size(canon_key, needed)
                    bumped += 1

            if bumped > 0:
                write_maybe_zstd(out_rstb, t_dst.to_binary(), dst_cctx, codecs)
                log(f"   + Updated RESTBL headroom for {bumped} merged .bars archive(s)")
    elif os.path.isfile(marker_p):
        os.remove(marker_p)

    return merged_bars_rels


def _discover_swapped_npc_packs(char_src: Optional[str]) -> List[str]:
    """Return sorted ``Npc_*.pack*`` filenames bundled inside a playable character mod."""
    if not char_src:
        return []
    actor_dir = os.path.join(char_src, "romfs", "Pack", "Actor")
    if not os.path.isdir(actor_dir):
        return []
    return sorted(
        fn for fn in os.listdir(actor_dir)
        if fn.startswith("Npc_") and fn.lower().endswith((".pack.zs", ".pack"))
    )


def _bfres_max_vertex_y(data: bytes) -> Optional[float]:
    """Return the maximum ``_p0`` vertex Y coordinate across non-shadow shapes of a BFRES model."""
    import math
    import struct as _st

    if len(data) < 0x20 or data[:4] != b"FRES":
        return None
    rlt = _st.unpack_from("<I", data, 0x18)[0]
    if rlt + 40 > len(data) or data[rlt : rlt + 4] != b"_RLT":
        return None
    buffers = _st.unpack_from("<QI", data, rlt + 16 + 24)[1]

    def _bstr(off: int) -> str:
        if off <= 0 or off + 2 > len(data):
            return ""
        ln = _st.unpack_from("<H", data, off)[0]
        return data[off + 2 : off + 2 + ln].decode("utf-8", "replace")

    max_y = -math.inf
    at = data.find(b"FSHP")
    while 0 <= at < rlt:
        sname = _bstr(_st.unpack_from("<Q", data, at + 8)[0])
        if "shadow" not in sname.lower():
            fvtx = _st.unpack_from("<Q", data, at + 0x10)[0]
            if 0 < fvtx + 0x54 <= len(data) and data[fvtx : fvtx + 4] == b"FVTX":
                attrs = _st.unpack_from("<Q", data, fvtx + 8)[0]
                for i in range(data[fvtx + 0x4C]):
                    ent = attrs + i * 16
                    if _bstr(_st.unpack_from("<Q", data, ent)[0]) == "_p0":
                        pos_fmt = _st.unpack_from("<H", data, ent + 8)[0]
                        buf_idx = data[ent + 10]
                        v_off = _st.unpack_from("<H", data, ent + 12)[0]
                        strides_ptr = _st.unpack_from("<Q", data, fvtx + 0x38)[0]
                        sizes_ptr = _st.unpack_from("<Q", data, fvtx + 0x30)[0]
                        first_off = _st.unpack_from("<I", data, fvtx + 0x48)[0]
                        stride = _st.unpack_from("<I", data, strides_ptr + buf_idx * 16)[0]
                        v_cnt = _st.unpack_from("<I", data, fvtx + 0x50)[0]
                        cur_b = buffers + first_off
                        for bi in range(buf_idx):
                            bsz = _st.unpack_from("<I", data, sizes_ptr + bi * 16)[0]
                            cur_b = (cur_b + bsz + 7) & ~7
                        for v in range(v_cnt):
                            addr = cur_b + v * stride + v_off
                            if pos_fmt in (0x1805, 0x1705, 0x1809, 0x1709):
                                y = _st.unpack_from("<f", data, addr + 4)[0]
                            elif pos_fmt == 0x1505:
                                y = _st.unpack_from("<e", data, addr + 2)[0]
                            else:
                                break
                            if math.isfinite(y) and y > max_y:
                                max_y = y
                        break
        at = data.find(b"FSHP", at + 4)
    return max_y if math.isfinite(max_y) else None


def _is_adult_nabooru_mod(char_src: Optional[str], codecs: CodecBundle) -> bool:
    """Return True when ``char_src`` is Playable Nabooru (by name or >=1.82 m Gerudo Adult mesh)."""
    if not char_src:
        return False
    mod_base = os.path.basename(os.path.normpath(char_src)).lower()
    if "nabooru" in mod_base:
        return True
    adult_pack = os.path.join(char_src, "romfs", "Pack", "Actor", "Player_Adult.pack.zs")
    if not os.path.isfile(adult_pack):
        adult_pack = os.path.join(char_src, "romfs", "Pack", "Actor", "Player_Adult.pack")
    if not os.path.isfile(adult_pack):
        return False
    try:
        from oot_rando.formats import byml_codec

        raw_pack, _ = read_maybe_zstd(adult_pack, codecs)
        sarc_obj = oead.Sarc(raw_pack)
        ap_ent = next(
            (e for e in sarc_obj.get_files() if e.name.endswith(".engine__actor__ActorParam.bgyml")),
            None,
        )
        if ap_ent is None:
            return False
        ap_root = byml_codec.load(bytes(ap_ent.data))["root"]
        mi_ref = str(ap_root.get("Components", {}).get("ModelInfoRef", "")).lstrip("?")
        mi_ent = sarc_obj.get_file(mi_ref) if mi_ref else None
        if mi_ent is None:
            return False
        mi_root = byml_codec.load(bytes(mi_ent.data))["root"]
        proj = mi_root.get("ModelProjectName")
        fmdb = mi_root.get("FmdbName")
        if not proj or not fmdb:
            return False
        for ext in (".bfres.zs", ".bfres"):
            bf_p = os.path.join(char_src, "romfs", "Model", f"{proj}.{fmdb}{ext}")
            if os.path.isfile(bf_p):
                bf_raw, _ = read_maybe_zstd(bf_p, codecs)
                crown_y = _bfres_max_vertex_y(bf_raw)
                return bool(crown_y is not None and crown_y >= 1.82)
    except Exception:
        return False
    return False


def _discover_overlapping_actor_packs(
    char_src: Optional[str],
    core_merged_mods: List[StandaloneMod],
    rando_src: Optional[str],
) -> Dict[str, Tuple[List[str], Optional[str]]]:
    """Return Pack/Actor/*.pack* files touched by 2+ active core layers (including rando)."""
    return {
        rel[len("Pack/Actor/") :]: val
        for rel, val in _discover_overlapping_sarc_packs(char_src, core_merged_mods, rando_src).items()
        if rel.startswith("Pack/Actor/")
    }


def _discover_overlapping_sarc_packs(
    char_src: Optional[str],
    core_merged_mods: List[StandaloneMod],
    rando_src: Optional[str],
) -> Dict[str, Tuple[List[str], Optional[str]]]:
    """Return ``Pack/Actor/*.pack*`` and top-level ``Pack/*.pack*`` (excl. ``ZsDic``) touched by 2+ layers."""
    non_rando_roots: List[str] = []
    if char_src:
        non_rando_roots.append(char_src)
    non_rando_roots.extend(m.source_path for m in core_merged_mods)

    layers_by_rel: Dict[str, List[str]] = {}
    for root in non_rando_roots:
        for subdir_parts in (("Pack", "Actor"), ("Pack",)):
            pack_dir = os.path.join(root, "romfs", *subdir_parts)
            if not os.path.isdir(pack_dir):
                continue
            for fn in sorted(os.listdir(pack_dir)):
                low = fn.lower()
                if subdir_parts == ("Pack",) and low.startswith("zsdic."):
                    continue
                full_p = os.path.join(pack_dir, fn)
                if (low.endswith(".pack.zs") or low.endswith(".pack")) and os.path.isfile(full_p):
                    rel = "/".join((*subdir_parts, fn))
                    layers_by_rel.setdefault(rel, []).append(full_p)

    overlaps: Dict[str, Tuple[List[str], Optional[str]]] = {}
    for rel, mod_paths in sorted(layers_by_rel.items()):
        rando_p = os.path.join(rando_src, "romfs", *rel.split("/")) if rando_src else None
        has_rando = bool(rando_p and os.path.isfile(rando_p))
        if len(mod_paths) > 1 or has_rando:
            overlaps[rel] = (mod_paths, rando_p if has_rando else None)
    return overlaps


def _parse_rsdb_filename(fn: str) -> Optional[Tuple[str, str, str]]:
    """Parse ``<Table>.Product.<ver>.rstbl.byml(.zs)`` into ``(table_name, ver, suffix)``."""
    low = fn.lower()
    suffix = None
    stem = None
    for ext in RSDB_EXTS:
        if low.endswith(ext):
            suffix = fn[-len(ext) :]
            stem = fn[: -len(ext)]
            break
    if not suffix or not stem:
        return None
    parts = stem.split(".Product.")
    if len(parts) != 2 or not parts[0] or not parts[1]:
        return None
    return parts[0], parts[1], suffix


def _discover_rsdb_tables(
    char_src: Optional[str],
    mods: List[StandaloneMod],
    rando_src: Optional[str],
    romfs_dir: Optional[str] = None,
) -> List[str]:
    """Discover target ``RSDB/*.rstbl.byml*`` tables across active layers, promoting ``.100``/``.110`` to ``.111``."""
    raw_names: set[str] = set()
    roots: List[str] = []
    if char_src:
        roots.append(char_src)
    roots.extend(m.source_path for m in mods)
    if rando_src:
        roots.append(rando_src)
    for root in roots:
        rsdb_dir = os.path.join(root, "romfs", "RSDB")
        if not os.path.isdir(rsdb_dir):
            continue
        for fn in os.listdir(rsdb_dir):
            if fn.lower().endswith(RSDB_EXTS) and os.path.isfile(os.path.join(rsdb_dir, fn)):
                raw_names.add(fn)

    vers_by_table: Dict[str, set[str]] = {}
    for fn in raw_names:
        parsed = _parse_rsdb_filename(fn)
        if parsed:
            vers_by_table.setdefault(parsed[0].lower(), set()).add(parsed[1])
    if romfs_dir and os.path.isdir(os.path.join(romfs_dir, "RSDB")):
        for fn in os.listdir(os.path.join(romfs_dir, "RSDB")):
            parsed = _parse_rsdb_filename(fn)
            if parsed:
                vers_by_table.setdefault(parsed[0].lower(), set()).add(parsed[1])

    resolved: set[str] = set()
    for fn in raw_names:
        parsed = _parse_rsdb_filename(fn)
        if parsed:
            t_low = parsed[0].lower()
            known_vers = vers_by_table.get(t_low, set())
            if parsed[1] in ("100", "110") and "111" in known_vers:
                resolved.add(f"{parsed[0]}.Product.111{parsed[2]}")
                continue
            if parsed[1] == "100" and "110" in known_vers:
                resolved.add(f"{parsed[0]}.Product.110{parsed[2]}")
                continue
        resolved.add(fn)
    return sorted(resolved)


def _resolve_mod_rsdb_for_target(
    mod_root: Optional[str],
    target_rsdb_name: str,
    romfs_dir: str,
) -> Optional[Tuple[str, Optional[str]]]:
    """Locate a layer's ``RSDB`` file for ``target_rsdb_name``, allowing ``.100``/``.110`` promotion."""
    if not mod_root:
        return None
    rsdb_dir = os.path.join(mod_root, "romfs", "RSDB")
    if not os.path.isdir(rsdb_dir):
        return None

    exact = os.path.join(rsdb_dir, target_rsdb_name)
    target_base = os.path.join(romfs_dir, "RSDB", target_rsdb_name) if romfs_dir else None
    target_base_opt = target_base if (target_base and os.path.isfile(target_base)) else None
    if os.path.isfile(exact):
        return exact, target_base_opt

    parsed = _parse_rsdb_filename(target_rsdb_name)
    if not parsed:
        return None
    table_name, ver, suffix = parsed
    fallback_vers = ("110", "100") if ver == "111" else (("100",) if ver == "110" else ())
    for alt_ver in fallback_vers:
        cand_name = f"{table_name}.Product.{alt_ver}{suffix}"
        cand = os.path.join(rsdb_dir, cand_name)
        if os.path.isfile(cand):
            alt_base = os.path.join(romfs_dir, "RSDB", cand_name) if romfs_dir else None
            own_base = alt_base if (alt_base and os.path.isfile(alt_base)) else target_base_opt
            return cand, own_base
    return None


def _parse_mal_filename(fn: str) -> Optional[Tuple[str, str, str]]:
    """Parse ``<lang>.Product.<ver>.sarc(.zs)`` into ``(lang, ver, suffix)``."""
    low = fn.lower()
    if low.endswith(".sarc.zs"):
        suffix = fn[-len(".sarc.zs") :]
        stem = fn[: -len(".sarc.zs")]
    elif low.endswith(".sarc"):
        suffix = fn[-len(".sarc") :]
        stem = fn[: -len(".sarc")]
    else:
        return None
    parts = stem.split(".Product.")
    if len(parts) != 2 or not parts[0] or not parts[1]:
        return None
    return parts[0], parts[1], suffix


def _discover_mals_archives(
    char_src: Optional[str],
    core_merged_mods: List[StandaloneMod],
    rando_src: Optional[str],
    romfs_dir: Optional[str] = None,
) -> List[str]:
    """Discover target ``Mals/*.sarc*`` locale archives across active core layers.

    Promotes ``.Product.100``-only mod archives to ``.Product.110`` when the base
    game or randomizer uses ``110``, avoiding orphaned v1.0.0 dialogue archives.
    """
    raw_names: set[str] = set()
    roots = []
    if char_src:
        roots.append(char_src)
    roots.extend(m.source_path for m in core_merged_mods)
    if rando_src:
        roots.append(rando_src)
    for root in roots:
        mals_dir = os.path.join(root, "romfs", "Mals")
        if not os.path.isdir(mals_dir):
            continue
        for fn in os.listdir(mals_dir):
            low = fn.lower()
            if (low.endswith(".sarc.zs") or low.endswith(".sarc")) and os.path.isfile(os.path.join(mals_dir, fn)):
                raw_names.add(fn)

    has_110_langs = {
        parsed[0].lower()
        for fn in raw_names
        for parsed in (_parse_mal_filename(fn),)
        if parsed and parsed[1] == "110"
    }
    if romfs_dir and os.path.isdir(os.path.join(romfs_dir, "Mals")):
        for fn in os.listdir(os.path.join(romfs_dir, "Mals")):
            parsed = _parse_mal_filename(fn)
            if parsed and parsed[1] == "110":
                has_110_langs.add(parsed[0].lower())

    resolved: set[str] = set()
    for fn in raw_names:
        parsed = _parse_mal_filename(fn)
        if parsed and parsed[1] == "100" and parsed[0].lower() in has_110_langs:
            resolved.add(f"{parsed[0]}.Product.110{parsed[2]}")
        else:
            resolved.add(fn)
    return sorted(resolved)


def _resolve_mod_mal_for_target(
    mod_root: Optional[str],
    target_mal_name: str,
    romfs_dir: str,
) -> Optional[Tuple[str, Optional[str]]]:
    """Locate a mod's ``Mals`` archive for ``target_mal_name`` with ``.100`` and ``USen<->EUen`` fallbacks."""
    if not mod_root:
        return None
    mals_dir = os.path.join(mod_root, "romfs", "Mals")
    if not os.path.isdir(mals_dir):
        return None

    exact = os.path.join(mals_dir, target_mal_name)
    target_base = os.path.join(romfs_dir, "Mals", target_mal_name) if romfs_dir else None
    if os.path.isfile(exact):
        return exact, (target_base if target_base and os.path.isfile(target_base) else None)

    parsed = _parse_mal_filename(target_mal_name)
    if not parsed:
        return None
    lang, ver, suffix = parsed

    # Allow v1.0.0 (.Product.100) dialogue mods to merge cleanly onto v1.1.0 (.Product.110).
    if ver == "110":
        cand_100_name = f"{lang}.Product.100{suffix}"
        cand_100 = os.path.join(mals_dir, cand_100_name)
        if os.path.isfile(cand_100):
            base_100 = os.path.join(romfs_dir, "Mals", cand_100_name) if romfs_dir else None
            own_base = (
                base_100
                if (base_100 and os.path.isfile(base_100))
                else (target_base if target_base and os.path.isfile(target_base) else None)
            )
            return cand_100, own_base

    # If an English mod ships only USen or only EUen, carry its modified labels to the sibling English locale.
    if lang in ("USen", "EUen"):
        alt_lang = "USen" if lang == "EUen" else "EUen"
        for alt_ver in ([ver, "100"] if ver == "110" else [ver]):
            alt_name = f"{alt_lang}.Product.{alt_ver}{suffix}"
            alt_cand = os.path.join(mals_dir, alt_name)
            if os.path.isfile(alt_cand):
                alt_base = os.path.join(romfs_dir, "Mals", alt_name) if romfs_dir else None
                alt_base_110 = os.path.join(romfs_dir, "Mals", f"{alt_lang}.Product.110{suffix}") if romfs_dir else None
                own_base = (
                    alt_base
                    if (alt_base and os.path.isfile(alt_base))
                    else (
                        alt_base_110
                        if (alt_base_110 and os.path.isfile(alt_base_110))
                        else (target_base if target_base and os.path.isfile(target_base) else None)
                    )
                )
                return alt_cand, own_base
    return None


def _load_rando_actor_aliases(stage_dir: str, codecs: CodecBundle) -> Dict[str, str]:
    """Extract ``{__RowId: ActorName}`` from staged ``RSDB/ActorInfo*.rstbl.byml.zs`` if present."""
    rsdb_dir = os.path.join(stage_dir, "romfs", "RSDB")
    if not os.path.isdir(rsdb_dir):
        return {}
    for fn in sorted(os.listdir(rsdb_dir)):
        if fn.startswith("ActorInfo.") and fn.endswith((".byml.zs", ".byml")):
            try:
                raw, _ = read_maybe_zstd(os.path.join(rsdb_dir, fn), codecs)
                rows = byml.Byml(raw).parse()
                if isinstance(rows, list):
                    return {
                        str(r["__RowId"]): str(r.get("ActorName") or r["__RowId"])
                        for r in rows
                        if isinstance(r, dict) and r.get("__RowId")
                    }
            except Exception:
                return {}
    return {}


def _read_seed_id(rando_src: Optional[str]) -> str:
    if not rando_src:
        return ""
    mf_path = os.path.join(rando_src, "manifest.json")
    if not os.path.isfile(mf_path):
        return ""
    try:
        with open(mf_path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            return str(data.get("seed_id") or "").strip()
    except Exception:
        pass
    return ""


def _collect_needed_romfs_rels(
    char_src: Optional[str],
    rando_src: Optional[str],
    mods: List[StandaloneMod],
) -> List[str]:
    """Collect relative ``romfs/`` asset paths touched by active layers for on-demand NUP provisioning."""
    needed: List[str] = []
    seen: set[str] = set()

    def _add(rel: str) -> None:
        clean = rel.replace("\\", "/").lstrip("/")
        if clean and clean not in seen:
            seen.add(clean)
            needed.append(clean)

    for root in [p for p in (char_src, rando_src) if p] + [m.source_path for m in mods]:
        rdir = os.path.join(root, "romfs")
        if not os.path.isdir(rdir):
            continue
        for cur_root, _, files in os.walk(rdir):
            for fn in files:
                rel = os.path.relpath(os.path.join(cur_root, fn), rdir)
                _add(rel)

    has_mals = False
    extra_mals: List[str] = []
    extra_rsdbs: List[str] = []
    has_elink = False
    for rel in list(needed):
        if rel.startswith("Mals/"):
            has_mals = True
            parsed = _parse_mal_filename(os.path.basename(rel))
            if parsed and parsed[1] == "100":
                extra_mals.append(f"Mals/{parsed[0]}.Product.110{parsed[2]}")
        elif rel.startswith("RSDB/"):
            parsed_r = _parse_rsdb_filename(os.path.basename(rel))
            if parsed_r and parsed_r[1] in ("100", "110"):
                extra_rsdbs.append(f"RSDB/{parsed_r[0]}.Product.111{parsed_r[2]}")
        elif rel.lower() == "elink2/elink2.product.110.belnk.zs":
            has_elink = True
    if has_mals:
        for en_mal in ("Mals/USen.Product.110.sarc.zs", "Mals/EUen.Product.110.sarc.zs", *extra_mals):
            _add(en_mal)
    for ex_r in extra_rsdbs:
        _add(ex_r)
    if has_elink or char_src:
        _add("ELink2/elink2.Product.110.belnk.zs")
    if rando_src:
        _add("RSDB/ActorInfo.Product.111.rstbl.byml.zs")
    return needed


def _swap_in_directory(stage_dir: str, final_dir: str) -> None:
    """Atomically replace ``final_dir`` with ``stage_dir``, rolling back if the swap fails."""
    backup_dir = final_dir + ".old_backup"
    try:
        _rmtree_safe(backup_dir)
    except PermissionError as exc:
        raise RuntimeError(
            "Cannot update mod folder while the game is holding files open — please close the game first."
        ) from exc
    had_existing = os.path.exists(final_dir) or os.path.islink(final_dir)
    if had_existing:
        try:
            _atomic_replace(final_dir, backup_dir)
        except PermissionError as exc:
            raise RuntimeError(
                "Cannot update mod folder while the game is holding files open — please close the game first."
            ) from exc
    try:
        _atomic_replace(stage_dir, final_dir)
    except Exception as exc:
        if had_existing and os.path.exists(backup_dir) and not os.path.exists(final_dir):
            try:
                _atomic_replace(backup_dir, final_dir)
            except Exception:
                _LOG.error("Rollback failed restoring %s from %s", final_dir, backup_dir, exc_info=True)
        if isinstance(exc, PermissionError):
            raise RuntimeError(
                "Cannot update mod folder while the game is holding files open — please close the game first."
            ) from exc
        raise
    if had_existing:
        _rmtree_safe(backup_dir, ignore_errors=True)


def _run_thin_overlay_build(
    cfg: AppConfig,
    opts: BuildOptions,
    *,
    char_src: Optional[str],
    rando_src: Optional[str],
    all_list_mods: List[StandaloneMod],
    ordered_enabled: List[StandaloneMod],
    codecs: CodecBundle,
    log: Callable[[str], None],
    emit_progress: Callable[[int], None],
) -> None:
    """Build Longshot 4.0.0 ``zz_Midna_Compat_Overlay`` while keeping mods & seeds mounted read-only."""
    from oot_rando.longshot_v4 import (
        MIDNA_COMPAT_OVERLAY_FOLDER,
        MIDNA_COMPAT_OVERLAY_ID,
        MIDNA_OVERLAY_MANIFEST_FILENAME,
        ProfileModSpec,
        _link_or_mount_mod_dir,
        infer_mod_identity,
        make_mod_id,
        prepare_zero_copy_sandbox_profile,
        profile_dir_for_mods,
        read_mod_toml,
        sync_profile_mods,
        write_mod_toml,
    )
    from oot_rando.randomizer.artifact import is_randomizer_seed

    custom_target = (
        (not cfg.sandbox_mode)
        and bool(getattr(cfg, "custom_out_dir", ""))
        and (not cfg.live_mods_dir or _norm_path_key(cfg.target_mods_dir) != _norm_path_key(cfg.live_mods_dir))
    )
    mode_tag = "SANDBOX (ZERO-COPY V4)" if cfg.sandbox_mode else ("CUSTOM OUT (V4)" if custom_target else "LIVE (THIN OVERLAY)")

    if cfg.sandbox_mode:
        target_profile_dir: Optional[Path] = Path(cfg.sandbox_v4_profile_dir)
        target_mods_path = target_profile_dir / "mods"
        src_profile_dir = profile_dir_for_mods(cfg.live_mods_dir) if cfg.live_mods_dir else None
    else:
        target_mods_path = Path(cfg.target_mods_dir)
        target_profile_dir = profile_dir_for_mods(target_mods_path)
        src_profile_dir = target_profile_dir

    os.makedirs(target_mods_path, exist_ok=True)
    log(f"=== Starting {mode_tag} build ===")
    log(f"Base romfs/  : {cfg.romfs_dir}")
    log(f"Target mods/ : {target_mods_path}")

    if (not cfg.sandbox_mode) and (not custom_target):
        cfg.restore_bars_originals(log=log)

    active_mods: List[StandaloneMod] = []
    skipped_conflict_mods: List[Tuple[str, str]] = []
    for mod in ordered_enabled:
        sk_reason = (
            cfg.detect_skeleton_conflict(char_src, mod.source_path)
            if hasattr(cfg, "detect_skeleton_conflict")
            else ("incompatible with Playable Malon skeleton" if cfg.is_malon_skeleton_conflict(char_src, mod.source_path) else "")
        )
        if sk_reason:
            skipped_conflict_mods.append((mod.name, sk_reason))
            continue
        active_mods.append(mod)

    active_enabled_names = [m.name for m in active_mods]
    seed_id = _read_seed_id(rando_src)
    merge_sig = (
        cfg.compute_merge_signature(
            char_path=char_src,
            rando_path=rando_src,
            enabled_standalone_names=active_enabled_names,
            vanilla_playthrough=(rando_src is None),
            prefer_rando_logo=opts.prefer_rando_logo,
            auto_merge_bars=opts.auto_merge_bars,
            seed_id=seed_id,
            thin_overlay=True,
        )
        if hasattr(cfg, "compute_merge_signature")
        else ""
    )

    # Remove any legacy monolithic Merged_Zelda_Rando from target_mods_path when switching to Thin Overlay.
    stale_merged = target_mods_path / "Merged_Zelda_Rando"
    if stale_merged.exists() or stale_merged.is_symlink():
        _remove_path(str(stale_merged))
        log("Removed legacy Merged_Zelda_Rando (using Longshot 4.0.0 zz_Midna_Compat_Overlay).")

    overlay_dir = target_mods_path / MIDNA_COMPAT_OVERLAY_FOLDER
    char_name = os.path.basename(char_src) if char_src else "Vanilla Link"
    emit_progress(10)

    has_any_layer = any((char_src, rando_src, active_mods))
    if not has_any_layer:
        if overlay_dir.exists() or overlay_dir.is_symlink():
            _remove_path(str(overlay_dir))
            log(f"Removed {MIDNA_COMPAT_OVERLAY_FOLDER} (no active layers selected).")
    else:
        log(f"Character    : {char_name}")
        log(f"Randomizer   : {os.path.basename(rando_src) if rando_src else '(None)'}")
        log(f"Active Mods  : {active_enabled_names or '(None)'}")
        if skipped_conflict_mods:
            log(f"Skipped NPC  : {[n for n, _ in skipped_conflict_mods]} ({skipped_conflict_mods[0][1]})")

        stage_dir = str(target_mods_path / f".{MIDNA_COMPAT_OVERLAY_FOLDER}.building")
        _remove_path(stage_dir)
        os.makedirs(os.path.join(stage_dir, "romfs"), exist_ok=True)

        try:
            # 1. Multi-owner UI (.blarc / .bntx) synthesis across character + active mods + rando.
            blarc_headroom: Dict[str, Tuple[int, int]] = {}
            blarc_layers: Dict[str, List[str]] = {}
            bntx_layers: Dict[str, List[str]] = {}
            non_rando_layer_roots: List[Tuple[str, str]] = []
            if char_src:
                non_rando_layer_roots.append((char_name, char_src))
            for mod in active_mods:
                non_rando_layer_roots.append((mod.name, mod.source_path))

            for _lname, lroot in non_rando_layer_roots:
                lromfs = os.path.join(lroot, "romfs")
                if not os.path.isdir(lromfs):
                    continue
                for root, _, files in os.walk(lromfs):
                    for filename in files:
                        src_p = os.path.join(root, filename)
                        rel_norm = os.path.relpath(src_p, lromfs).replace("\\", "/")
                        low_norm = rel_norm.lower()
                        if low_norm.endswith((".blarc.zs", ".blarc")):
                            blarc_layers.setdefault(rel_norm, []).append(src_p)
                        elif low_norm.endswith((".bntx.zs", ".bntx")):
                            bntx_layers.setdefault(rel_norm, []).append(src_p)

            merged_ui_notes: List[str] = []
            for rel_norm, layer_paths in sorted(blarc_layers.items()):
                parts = rel_norm.split("/")
                base_p = os.path.join(cfg.romfs_dir, *parts)
                rando_p = os.path.join(rando_src, "romfs", *parts) if rando_src else None
                has_rando = bool(rando_p and os.path.exists(rando_p))
                if os.path.exists(base_p) and (len(layer_paths) > 1 or has_rando):
                    dst_p = os.path.join(stage_dir, "romfs", *parts)
                    m_sz, max_in, spliced = merge_blarc_layers(
                        base_p, layer_paths, rando_p if has_rando else None, dst_p, codecs
                    )
                    canon_blarc = rel_norm[:-3] if rel_norm.lower().endswith(".zs") else rel_norm
                    blarc_headroom[canon_blarc] = (m_sz, max(0, m_sz - max_in))
                    merged_ui_notes.append(f"{os.path.basename(rel_norm)} ({len(layer_paths)} layer(s), spliced {spliced}B)")

            for rel_norm, layer_paths in sorted(bntx_layers.items()):
                parts = rel_norm.split("/")
                base_p = os.path.join(cfg.romfs_dir, *parts)
                rando_p = os.path.join(rando_src, "romfs", *parts) if rando_src else None
                has_rando = bool(rando_p and os.path.exists(rando_p))
                if os.path.exists(base_p) and (len(layer_paths) > 1 or has_rando):
                    dst_p = os.path.join(stage_dir, "romfs", *parts)
                    _, patched_tex = merge_bntx_layers(
                        base_p,
                        layer_paths,
                        rando_p if has_rando else None,
                        dst_p,
                        codecs,
                        prefer_rando_logo=opts.prefer_rando_logo,
                    )
                    merged_ui_notes.append(
                        f"{os.path.basename(rel_norm)} ({len(layer_paths)} layer(s), rando tex: {patched_tex})"
                    )
            log(f"1. Synthesized overlapping UI archives: {merged_ui_notes or '(none needed)'}")
            emit_progress(30)

            # 2. Overlapping Pack/Actor & top-level Pack 3-way merge + Havok Phive cloth stripping on swapped Npc_* packs.
            merged_pack_sizes: Dict[str, int] = {}
            for _lname, lroot in non_rando_layer_roots:
                for subdir_parts in (("Pack", "Actor"), ("Pack",)):
                    mod_pack_dir = os.path.join(lroot, "romfs", *subdir_parts)
                    if not os.path.isdir(mod_pack_dir):
                        continue
                    for fn in os.listdir(mod_pack_dir):
                        low_fn = fn.lower()
                        if subdir_parts == ("Pack",) and low_fn.startswith("zsdic."):
                            continue
                        full_fn = os.path.join(mod_pack_dir, fn)
                        if (low_fn.endswith(".pack.zs") or low_fn.endswith(".pack")) and os.path.isfile(full_fn):
                            raw_p, _ = read_maybe_zstd(full_fn, codecs)
                            rel_pack = "/".join((*subdir_parts, fn))
                            canon_p = rel_pack[:-3] if low_fn.endswith(".zs") else rel_pack
                            merged_pack_sizes[canon_p] = max(merged_pack_sizes.get(canon_p, 0), len(raw_p) + 16384)

            for pack_rel, (pack_layers, pack_rando) in _discover_overlapping_sarc_packs(
                char_src, active_mods, rando_src
            ).items():
                pack_parts = pack_rel.split("/")
                base_pack = os.path.join(cfg.romfs_dir, *pack_parts)
                out_pack = os.path.join(stage_dir, "romfs", *pack_parts)
                canon_pack = pack_rel[:-3] if pack_rel.lower().endswith(".zs") else pack_rel
                if os.path.isfile(base_pack):
                    m_sz, applied = merge_actor_pack_layers(base_pack, pack_layers, pack_rando, out_pack, codecs)
                    merged_pack_sizes[canon_pack] = m_sz + 16384
                    log(f"   + 3-way merged {pack_rel} ({len(pack_layers)} layer(s), {applied} delta entry(ies))")
                elif pack_layers:
                    first_raw, first_cctx = read_maybe_zstd(pack_layers[0], codecs)
                    fb_writer = oead.SarcWriter.from_sarc(oead.Sarc(first_raw))
                    if hasattr(fb_writer, "set_min_alignment"):
                        fb_writer.set_min_alignment(8)
                    for extra_lp in pack_layers[1:]:
                        ex_raw, _ = read_maybe_zstd(extra_lp, codecs)
                        for ent in oead.Sarc(ex_raw).get_files():
                            fb_writer.files[ent.name] = bytes(ent.data)
                    if pack_rando and os.path.isfile(pack_rando):
                        rn_raw, _ = read_maybe_zstd(pack_rando, codecs)
                        for ent in oead.Sarc(rn_raw).get_files():
                            if ent.name not in fb_writer.files:
                                fb_writer.files[ent.name] = bytes(ent.data)
                    _, fb_bytes = fb_writer.write()
                    fb_raw = bytes(fb_bytes)
                    os.makedirs(os.path.dirname(out_pack), exist_ok=True)
                    write_maybe_zstd(out_pack, fb_raw, first_cctx or codecs.cctx_pack, codecs)
                    merged_pack_sizes[canon_pack] = len(fb_raw) + 16384

            patched_npcs: List[str] = []
            for pack_name in _discover_swapped_npc_packs(char_src):
                src_npc = os.path.join(char_src, "romfs", "Pack", "Actor", pack_name) if char_src else ""
                out_npc = os.path.join(stage_dir, "romfs", "Pack", "Actor", pack_name)
                already_staged = os.path.isfile(out_npc)
                if not already_staged and src_npc and os.path.isfile(src_npc):
                    os.makedirs(os.path.dirname(out_npc), exist_ok=True)
                    shutil.copy2(src_npc, out_npc)
                if os.path.isfile(out_npc):
                    if patch_npc_cloth(out_npc, codecs):
                        patched_npcs.append(pack_name)
                        raw_npc, _ = read_maybe_zstd(out_npc, codecs)
                        canon_npc = f"Pack/Actor/{pack_name[:-3]}" if pack_name.lower().endswith(".zs") else f"Pack/Actor/{pack_name}"
                        merged_pack_sizes[canon_npc] = max(merged_pack_sizes.get(canon_npc, 0), len(raw_npc) + 16384)
                    elif not already_staged:
                        _remove_path(out_npc)
            log(f"2. Patched Havok Cloth on {len(patched_npcs)} character-swapped NPC(s): {patched_npcs}")

            # 3. Unified ELink2 synthesis (CRC32 repair + rando glow/ice-trap grafting + Nabooru 1.08x scale).
            merged_elink_size: Optional[int] = None
            elink_rel = os.path.join("ELink2", "elink2.Product.110.belnk.zs")
            non_rando_elinks = [
                os.path.join(lroot, "romfs", elink_rel)
                for _lname, lroot in non_rando_layer_roots
                if os.path.isfile(os.path.join(lroot, "romfs", elink_rel))
            ]
            rando_elink = (
                os.path.join(rando_src, "romfs", elink_rel)
                if (rando_src and os.path.isfile(os.path.join(rando_src, "romfs", elink_rel)))
                else None
            )
            nabooru_scale: Optional[float] = None
            if char_src and _is_adult_nabooru_mod(char_src, codecs):
                from oot_rando.patching.fake_traps import NABOORU_ADULT_FROZEN_SCALE

                nabooru_scale = NABOORU_ADULT_FROZEN_SCALE

            needs_elink_synth = (
                nabooru_scale is not None
                or (len(non_rando_elinks) + (1 if rando_elink else 0) >= 2)
            )
            if not needs_elink_synth and len(non_rando_elinks) == 1:
                single_el_raw, _ = read_maybe_zstd(non_rando_elinks[0], codecs)
                if repair_xlink_call_hashes(single_el_raw) != single_el_raw:
                    needs_elink_synth = True

            if needs_elink_synth:
                base_elink = os.path.join(cfg.romfs_dir, elink_rel)
                base_elink_opt = base_elink if os.path.isfile(base_elink) else None
                if non_rando_elinks or rando_elink or base_elink_opt:
                    stage_elink = os.path.join(stage_dir, "romfs", elink_rel)
                    out_elink_len = merge_elink_layers(
                        base_elink_opt,
                        non_rando_elinks,
                        rando_elink,
                        stage_elink,
                        codecs,
                        nabooru_scale=nabooru_scale,
                    )
                    merged_elink_size = out_elink_len + 16384
                    log(
                        f"3. Synthesized ELink2 ({len(non_rando_elinks)} mod layer(s), "
                        f"rando={'yes' if rando_elink else 'no'}, nabooru={nabooru_scale is not None})"
                    )

            # 3b. Row-level 3-way RSDB table synthesis (e.g. ActorInfo & GameActorInfo for Playable Dark Link + seeds).
            rsdb_headroom: Dict[str, Tuple[int, int]] = {}
            target_rsdbs = _discover_rsdb_tables(char_src, active_mods, rando_src, romfs_dir=cfg.romfs_dir)
            for rsdb_name in target_rsdbs:
                base_rsdb = os.path.join(cfg.romfs_dir, "RSDB", rsdb_name)
                base_rsdb_opt = base_rsdb if os.path.isfile(base_rsdb) else None
                rsdb_entries: List[Tuple[str, Optional[str]]] = []
                char_rsdb = _resolve_mod_rsdb_for_target(char_src, rsdb_name, cfg.romfs_dir)
                if char_rsdb is not None:
                    rsdb_entries.append(char_rsdb)
                for m in active_mods:
                    mod_rsdb = _resolve_mod_rsdb_for_target(m.source_path, rsdb_name, cfg.romfs_dir)
                    if mod_rsdb is not None:
                        rsdb_entries.append(mod_rsdb)
                rand_rsdb = _resolve_mod_rsdb_for_target(rando_src, rsdb_name, cfg.romfs_dir)
                if rand_rsdb is not None:
                    rsdb_entries.append(rand_rsdb)
                if not rsdb_entries:
                    continue
                single_src, single_base = rsdb_entries[0]
                promoted_rsdb = (os.path.basename(single_src) != rsdb_name) or (single_base != base_rsdb_opt)
                if len(rsdb_entries) >= 2 or promoted_rsdb:
                    out_rsdb = os.path.join(stage_dir, "romfs", "RSDB", rsdb_name)
                    m_sz, max_in, applied_rows = merge_rsdb_layers(base_rsdb_opt, rsdb_entries, out_rsdb, codecs)
                    canon_rsdb = f"RSDB/{rsdb_name[:-3]}" if rsdb_name.lower().endswith(".zs") else f"RSDB/{rsdb_name}"
                    rsdb_headroom[canon_rsdb] = (m_sz, max(0, m_sz - max_in))
                    log(f"   + 3-way merged RSDB/{rsdb_name} ({len(rsdb_entries)} layer(s), {applied_rows} row delta(s))")

            # 3c. 3-way EffectFileInfo merge (e.g. Dark Link custom effects + Randomizer soul/item glow banks).
            efi_layers: List[str] = []
            for src_dir in ([char_src] + [m.source_path for m in active_mods] + [rando_src]):
                if not src_dir:
                    continue
                cand_efi = os.path.join(src_dir, "romfs", *EFFECT_FILE_INFO_REL.split("/"))
                if os.path.isfile(cand_efi):
                    efi_layers.append(cand_efi)
            if len(efi_layers) >= 2:
                base_efi = os.path.join(cfg.romfs_dir, *EFFECT_FILE_INFO_REL.split("/"))
                base_efi_opt = base_efi if os.path.isfile(base_efi) else None
                out_efi = os.path.join(stage_dir, "romfs", *EFFECT_FILE_INFO_REL.split("/"))
                efi_sz, efi_max_in, efi_deltas = merge_effect_file_info_layers(
                    base_efi_opt, efi_layers, out_efi, codecs
                )
                canon_efi = EFFECT_FILE_INFO_REL[:-3] if EFFECT_FILE_INFO_REL.lower().endswith(".zs") else EFFECT_FILE_INFO_REL
                rsdb_headroom[canon_efi] = (efi_sz, max(0, efi_sz - efi_max_in))
                log(f"   + 3-way merged {EFFECT_FILE_INFO_REL} ({len(efi_layers)} layer(s), {efi_deltas} delta(s))")
            emit_progress(50)

            # 4. 3-way Mals dialogue merge (.100 -> .110, USen <-> EUen, shop captions, QoL toasts).
            merged_mals_sizes: Dict[str, int] = {}
            qol_src: Optional[str] = None
            if not rando_src and target_profile_dir is not None:
                cand_qol = Path(target_profile_dir) / "mods" / "OoT_QoL"
                if (cand_qol / "romfs" / "Mals").is_dir():
                    qol_src = str(cand_qol)
            eff_rando_for_mals = rando_src or qol_src
            target_mals = _discover_mals_archives(char_src, active_mods, eff_rando_for_mals, romfs_dir=cfg.romfs_dir)
            actor_aliases = (
                (_load_rando_actor_aliases(stage_dir, codecs) or _load_rando_actor_aliases(rando_src, codecs))
                if rando_src
                else {}
            )
            rando_sample_derived = [
                k for k in sorted(actor_aliases)
                if k.startswith(("Obj_RandoOnce_", "Shop_RandoOnce_", "Obj_Rando_", "Shop_Rando_"))
            ][:3]
            rando_wants_toasts = False
            if rando_src and os.path.isfile(os.path.join(rando_src, "manifest.json")):
                try:
                    with open(os.path.join(rando_src, "manifest.json"), "r", encoding="utf-8") as _mfh:
                        _mdoc = json.load(_mfh)
                    if isinstance(_mdoc, dict):
                        rando_wants_toasts = bool((_mdoc.get("skips") or {}).get("item_toasts"))
                except Exception:
                    rando_wants_toasts = False
            dialogue_conflicts: Dict[str, List[str]] = {}
            synthesized_mals = 0

            for mal_name in target_mals:
                base_mal = os.path.join(cfg.romfs_dir, "Mals", mal_name)
                base_mal_opt = base_mal if os.path.isfile(base_mal) else None
                layer_entries: List[Tuple[str, Optional[str]]] = []

                char_entry = _resolve_mod_mal_for_target(char_src, mal_name, cfg.romfs_dir)
                if char_entry is not None:
                    layer_entries.append(char_entry)
                for m in active_mods:
                    mod_entry = _resolve_mod_mal_for_target(m.source_path, mal_name, cfg.romfs_dir)
                    if mod_entry is not None:
                        layer_entries.append(mod_entry)
                rand_entry = _resolve_mod_mal_for_target(eff_rando_for_mals, mal_name, cfg.romfs_dir)
                if rand_entry is not None:
                    layer_entries.append(rand_entry)
                if not layer_entries:
                    continue

                canon_mal = f"Mals/{mal_name[:-3]}" if mal_name.lower().endswith(".zs") else f"Mals/{mal_name}"
                if len(layer_entries) == 1:
                    single_src, single_base = layer_entries[0]
                    promoted = (os.path.basename(single_src) != mal_name) or (single_base != base_mal_opt)
                    if not promoted:
                        raw_m, _ = read_maybe_zstd(single_src, codecs)
                        if not eff_rando_for_mals:
                            merged_mals_sizes[canon_mal] = len(raw_m) + 8192
                            continue
                        s_check = oead.Sarc(raw_m)
                        p_entry = s_check.get_file("ActorMsg/PouchContent.msbt")
                        p_bytes = bytes(p_entry.data) if p_entry is not None else b""
                        has_shop_caps = b"TBox_Rupee_Green_ShopCaption" in p_bytes
                        has_derived_names = all(
                            f"{d_act}_Name".encode("utf-8") in p_bytes for d_act in rando_sample_derived
                        )
                        si_ok = True
                        if rando_wants_toasts:
                            si_entry = s_check.get_file("LayoutMsg/SimpleInfo_00.msbt")
                            si_ok = si_entry is not None and b"UI_MessageTargetActorName" in bytes(si_entry.data)
                        if has_shop_caps and has_derived_names and si_ok:
                            merged_mals_sizes[canon_mal] = len(raw_m) + 8192
                            continue

                out_mal = os.path.join(stage_dir, "romfs", "Mals", mal_name)
                os.makedirs(os.path.dirname(out_mal), exist_ok=True)
                job_conflicts: List[str] = []
                sarc_sz, _mcnt, _scnt = merge_mals_layers(
                    base_mal_opt,
                    layer_entries,
                    out_mal,
                    codecs,
                    synthesize_shop_captions=bool(rando_src),
                    actor_aliases=actor_aliases,
                    conflicts=job_conflicts,
                )
                if job_conflicts:
                    dialogue_conflicts[mal_name] = job_conflicts
                merged_mals_sizes[canon_mal] = sarc_sz + 8192
                synthesized_mals += 1

            log(f"4. Synthesized {synthesized_mals} overlapping/promoted Mals archive(s) ({len(merged_mals_sizes)} tracked in RESTBL)")
            emit_progress(68)

            # 5. Non-destructive 3-way .bars audio merge (zero bars_originals mutation!).
            bars_restbl_bumps: Dict[str, Tuple[int, int]] = {}
            merged_bars_rels: List[str] = []
            if opts.auto_merge_bars:
                bars_owners: Dict[str, List[Tuple[str, str]]] = {}
                if char_src and os.path.isdir(os.path.join(char_src, "romfs")):
                    for rel in cfg._walk_romfs_rel(char_src):
                        if rel.endswith(BARS_EXTS):
                            bars_owners.setdefault(rel, []).append((char_name, os.path.join(char_src, "romfs", *rel.split("/"))))
                if rando_src and os.path.isdir(os.path.join(rando_src, "romfs")):
                    for rel in cfg._walk_romfs_rel(rando_src):
                        if rel.endswith(BARS_EXTS):
                            bars_owners.setdefault(rel, []).append(("Randomizer Seed", os.path.join(rando_src, "romfs", *rel.split("/"))))
                for mod in active_mods:
                    for rel in mod.rel_files:
                        if rel.endswith(BARS_EXTS):
                            src_b = cfg.resolve_mod_file_path(mod, rel)
                            if os.path.isfile(src_b):
                                bars_owners.setdefault(rel, []).append((mod.name, src_b))

                for rel, sources in sorted(bars_owners.items()):
                    if len(sources) < 2:
                        continue
                    rel_parts = rel.split("/")
                    van_p = os.path.join(cfg.romfs_dir, *rel_parts)
                    if not os.path.isfile(van_p):
                        continue
                    out_p = os.path.join(stage_dir, "romfs", *rel_parts)
                    os.makedirs(os.path.dirname(out_p), exist_ok=True)
                    merged_sz, van_sz, applied, _bconf = merge_bars_files(van_p, sources, out_p, codecs)
                    merged_bars_rels.append(rel)
                    canon_key = rel[:-3] if rel.endswith(".zs") else rel
                    bars_restbl_bumps[canon_key] = (merged_sz, van_sz)
                    log(
                        f"   + Non-destructively merged {os.path.basename(rel)} from "
                        f"[{' + '.join(n for n, _ in sources)}] ({len(applied)} track edit(s))"
                    )
            emit_progress(80)

            # 6. Synthesize unified RESTBL (+20 MiB .bfres headroom + Mals/UI/Actor/ELink2/BARS bumps).
            def _find_any_rstb(mod_root: Optional[str]) -> Optional[str]:
                if not mod_root:
                    return None
                exact_111 = os.path.join(mod_root, RSTB_REL)
                if os.path.isfile(exact_111):
                    return exact_111
                res_dir = os.path.join(mod_root, "romfs", "System", "Resource")
                if not os.path.isdir(res_dir):
                    return None
                cands = sorted(
                    (
                        os.path.join(res_dir, fn)
                        for fn in os.listdir(res_dir)
                        if fn.startswith("ResourceSizeTable") and fn.endswith((".rsizetable.zs", ".rsizetable"))
                    ),
                    reverse=True,
                )
                return cands[0] if cands else None

            base_rstb_candidates = []
            if rando_src:
                base_rstb_candidates.append(os.path.join(rando_src, RSTB_REL))
            van_rstb_111 = os.path.join(cfg.romfs_dir, RSTB_REL[len("romfs") + 1 :])
            base_rstb_candidates.append(van_rstb_111)
            if os.path.isdir(os.path.join(cfg.romfs_dir, "System", "Resource")):
                for fn in sorted(os.listdir(cfg.romfs_dir, "System", "Resource") if False else os.listdir(os.path.join(cfg.romfs_dir, "System", "Resource")), reverse=True):
                    if fn.startswith("ResourceSizeTable") and fn.endswith((".rsizetable.zs", ".rsizetable")):
                        base_rstb_candidates.append(os.path.join(cfg.romfs_dir, "System", "Resource", fn))
            if char_src:
                any_c = _find_any_rstb(char_src)
                if any_c:
                    base_rstb_candidates.append(any_c)

            base_rstb_path = next((p for p in base_rstb_candidates if p and os.path.exists(p)), None)
            if not base_rstb_path:
                raise RuntimeError("Could not locate any ResourceSizeTable to use as base")

            base_rstb_raw, base_rstb_cctx = read_maybe_zstd(base_rstb_path, codecs)
            t_merged = restbl.ResourceSizeTable.from_binary(base_rstb_raw)
            t_van = (
                restbl.ResourceSizeTable.from_binary(read_maybe_zstd(van_rstb_111, codecs)[0])
                if os.path.isfile(van_rstb_111)
                else None
            )

            rstb_updates = 0
            for _lname, lroot in non_rando_layer_roots:
                lromfs = os.path.join(lroot, "romfs")
                if not os.path.isdir(lromfs):
                    continue
                lrstb = _find_any_rstb(lroot)
                if lrstb and os.path.exists(lrstb) and _norm_path_key(lrstb) != _norm_path_key(base_rstb_path):
                    lraw, _ = read_maybe_zstd(lrstb, codecs)
                    t_layer = restbl.ResourceSizeTable.from_binary(lraw)
                    rstb_updates += merge_restbl_from_mod(lromfs, t_layer, t_merged, codecs)
                rstb_updates += ensure_mod_restbl_headroom(lromfs, cfg.romfs_dir, t_merged, codecs)

            for canon_blarc, (m_sz, delta) in blarc_headroom.items():
                cur = t_merged.get_size(canon_blarc) or 0
                t_merged.set_size(canon_blarc, max(cur + delta + 4096, m_sz + 8192))
            for canon_mal, sz in merged_mals_sizes.items():
                cur = t_merged.get_size(canon_mal) or 0
                t_merged.set_size(canon_mal, max(cur, sz))
            for canon_pack, sz in merged_pack_sizes.items():
                cur = t_merged.get_size(canon_pack) or 0
                t_merged.set_size(canon_pack, max(cur, sz))
            if merged_elink_size is not None:
                canon_elink = "ELink2/elink2.Product.110.belnk"
                cur = t_merged.get_size(canon_elink) or 0
                t_merged.set_size(canon_elink, max(cur, merged_elink_size))
            for canon_rsdb, (m_sz, delta) in rsdb_headroom.items():
                cur = t_merged.get_size(canon_rsdb) or 0
                t_merged.set_size(canon_rsdb, min(256 * 1024 * 1024, max(cur + delta + 16384, m_sz + 32768)))
            for canon_bars, (m_sz, v_sz) in bars_restbl_bumps.items():
                van_entry = t_van.get_size(canon_bars) if t_van else None
                van_margin = max(8192, (van_entry - v_sz)) if (van_entry and van_entry > v_sz) else 8192
                cur = t_merged.get_size(canon_bars) or 0
                t_merged.set_size(canon_bars, max(cur, m_sz + van_margin))

            out_rstb = os.path.join(stage_dir, RSTB_REL)
            os.makedirs(os.path.dirname(out_rstb), exist_ok=True)
            write_maybe_zstd(out_rstb, t_merged.to_binary(), base_rstb_cctx, codecs)
            log(f"6. Synthesized unified RESTBL ({rstb_updates} mod headroom update(s))")

            write_mod_toml(
                stage_dir,
                mod_id=MIDNA_COMPAT_OVERLAY_ID,
                name="Midna Compatibility Overlay",
                version="1.0.0",
                order="last",
                description="Synthesized RESTBL, RSDB, Mals, UI, ActorPack, Cloth, ELink2 & BARS compatibility overlay",
            )
            synthesized_rels = cfg._walk_romfs_rel(stage_dir)
            meta_payload = {
                "schema": MIDNA_MERGE_SCHEMA_VERSION,
                "mode": "thin_overlay",
                "merge_signature": merge_sig,
                "seed_id": seed_id,
                "rando_path": os.path.abspath(rando_src) if rando_src else "",
                "char_path": os.path.abspath(char_src) if char_src else "",
                "enabled_standalone": list(active_enabled_names),
                "skipped_conflicts": [name for name, _ in skipped_conflict_mods],
                "prefer_rando_logo": bool(opts.prefer_rando_logo),
                "auto_merge_bars": bool(opts.auto_merge_bars),
                "synthesized_files": synthesized_rels,
                "merged_bars": merged_bars_rels,
            }
            for meta_fn in (MIDNA_OVERLAY_MANIFEST_FILENAME, MIDNA_MERGE_META_FILENAME):
                with open(os.path.join(stage_dir, meta_fn), "w", encoding="utf-8") as mf_out:
                    json.dump(meta_payload, mf_out, indent=2)

            _swap_in_directory(stage_dir, str(overlay_dir))
        except Exception:
            _remove_path(stage_dir)
            raise

    # 7. Mount read-only mod layers & synchronize profile.json["mods"] under .longshot-edit.lock
    emit_progress(90)
    log("7. Mounting read-only layers & syncing profile.json['mods']...")
    mount_entries: List[Tuple[str, Path, bool, str]] = []
    seen_folder_names: set[str] = set()

    def _push_mount(folder_name: str, src_path: Path, enabled: bool, order: str = "normal") -> None:
        if not folder_name or folder_name in seen_folder_names:
            return
        seen_folder_names.add(folder_name)
        mount_entries.append((folder_name, src_path, enabled, order))

    if char_src:
        c_folder = os.path.basename(os.path.normpath(char_src))
        _push_mount(c_folder, Path(char_src), True, "normal")

    active_mod_names_set = {m.name for m in active_mods}
    for mod in active_mods:
        _push_mount(mod.name, Path(mod.source_path), True, "normal")

    if rando_src:
        r_src_path = Path(rando_src)
        r_raw_folder = os.path.basename(os.path.normpath(rando_src))
        in_live_mods = _norm_path_key(str(r_src_path.parent)) in {
            _norm_path_key(str(target_mods_path)),
            _norm_path_key(cfg.live_mods_dir) if cfg.live_mods_dir else "",
        }
        is_impshot_seed = (
            r_raw_folder.lower() in ("impshot_seed", "seed")
            or (not in_live_mods and is_randomizer_seed(r_src_path))
        )
        r_folder = "ImpShot_Seed" if is_impshot_seed else r_raw_folder
        # Ensure seed mod.toml uses `order = "normal"` while Thin Overlay sits at `order = "last"`
        # (never modifies manifest.json or romfs/ SHA-256s!).
        if os.access(rando_src, os.W_OK):
            existing_mt = read_mod_toml(rando_src) or {}
            existing_id = str(existing_mt.get("id") or "")
            if is_impshot_seed and existing_id in ("", "local/seed", "local/impshot_seed"):
                r_id = "impshot/seed"
            else:
                r_id = existing_id or ("impshot/seed" if is_impshot_seed else make_mod_id(r_folder, owner="local"))
            r_title = str(existing_mt.get("name") or f"OoT Randomizer ({seed_id[:12] or r_folder})")
            with contextlib.suppress(OSError):
                write_mod_toml(rando_src, mod_id=r_id, name=r_title, order="normal")
        _push_mount(r_folder, r_src_path, True, "normal")

    # Keep unchecked / skeleton-conflicting mods in place with `on: false` (zero disabled_mods/ moves!)
    for mod in all_list_mods:
        if mod.name in active_mod_names_set:
            continue
        in_target = target_mods_path / mod.name
        if in_target.exists() or in_target.is_symlink():
            _push_mount(mod.name, in_target, False, "normal")
        elif cfg.sandbox_mode:
            _push_mount(mod.name, Path(mod.source_path), False, "normal")

    # Keep any inactive seed folders in target_mods_path in place with `on: false` (zero ArchivedSeeds/ eviction!)
    for entry_name in sorted(os.listdir(target_mods_path)):
        if entry_name in seen_folder_names or entry_name == MIDNA_COMPAT_OVERLAY_FOLDER or entry_name.startswith("."):
            continue
        cand_dir = target_mods_path / entry_name
        if cand_dir.is_dir() and (
            is_randomizer_seed(cand_dir)
            or entry_name.startswith("OoT_Randomizer_")
            or entry_name.lower() == "impshot_seed"
        ):
            _push_mount(entry_name, cand_dir, False, "normal")

    if overlay_dir.is_dir():
        _push_mount(MIDNA_COMPAT_OVERLAY_FOLDER, overlay_dir, True, "last")

    if cfg.sandbox_mode:
        prepare_zero_copy_sandbox_profile(
            workspace_dir=cfg.workspace_dir,
            source_profile_dir=src_profile_dir,
            nup_path=cfg.nup_path or None,
            mod_sources=mount_entries,
        )
    else:
        specs: List[ProfileModSpec] = []
        for folder_name, src_dir, enabled, order in mount_entries:
            dst_entry = target_mods_path / folder_name
            if enabled and (dst_entry.is_symlink() or _norm_path_key(str(src_dir)) != _norm_path_key(str(dst_entry))):
                _link_or_mount_mod_dir(src_dir.resolve(), dst_entry)
            eff_dir = dst_entry if (dst_entry.exists() or dst_entry.is_symlink()) else src_dir
            if eff_dir.is_dir() and not (eff_dir / "mod.toml").is_file() and os.access(eff_dir, os.W_OK):
                has_exefs = (eff_dir / "exefs").is_dir()
                with contextlib.suppress(OSError):
                    write_mod_toml(
                        eff_dir,
                        mod_id=MIDNA_COMPAT_OVERLAY_ID if folder_name == MIDNA_COMPAT_OVERLAY_FOLDER else make_mod_id(folder_name, owner="local"),
                        name=folder_name,
                        order=order,
                        permissions=["exefs"] if has_exefs else (),
                    )
            mod_id, _mname, inferred_order = infer_mod_identity(eff_dir, default_order=order)
            eff_order = "last" if order == "last" else ("normal" if folder_name != MIDNA_COMPAT_OVERLAY_FOLDER else inferred_order)
            specs.append(
                ProfileModSpec(
                    mod_id=mod_id,
                    rel_path=f"mods/{folder_name}",
                    enabled=bool(enabled),
                    order=eff_order,
                )
            )
        if target_profile_dir is not None:
            sync_profile_mods(
                target_profile_dir,
                specs,
                remove_ids=("local/merged_zelda_rando",),
                remove_paths=("mods/Merged_Zelda_Rando",),
                nup_path=cfg.nup_path or None,
            )

    if merge_sig and hasattr(cfg, "saved_state"):
        state_updates = {
            "last_merge_signature": merge_sig,
            "last_merged_seed_id": seed_id,
        }
        try:
            cfg.save_settings(state_updates)
        except Exception:
            cfg.saved_state.update(state_updates)

    emit_progress(100)
    log(f"Done! {mode_tag} ready in: {target_mods_path}")


def run_build(
    cfg: AppConfig,
    opts: BuildOptions,
    log: Callable[[str], None] = print,
    progress: Optional[Callable[[int], None]] = None,
) -> None:
    """Build ``zz_Midna_Compat_Overlay`` (Longshot 4.0.0) or ``Merged_Zelda_Rando`` (Full Standalone Pack)."""
    def emit_progress(pct: int) -> None:
        if progress:
            progress(pct)

    char_src = opts.char_path
    if char_src and not os.path.isdir(os.path.join(char_src, "romfs")):
        raise RuntimeError(f"Selected character mod not found: {char_src}")

    rando_src = opts.rando_path
    if rando_src and not os.path.isdir(os.path.join(rando_src, "romfs")):
        raise RuntimeError(f"Selected randomizer seed not found: {rando_src}")

    # Resolve checked mods from the right-hand list in exact user priority order.
    all_list_mods = cfg.find_standalone_mods()
    by_name = {m.name: m for m in all_list_mods}
    ordered_enabled = [by_name[n] for n in opts.enabled_standalone_names if n in by_name]

    if hasattr(cfg, "ensure_base_romfs"):
        needed_rels = _collect_needed_romfs_rels(char_src, rando_src, ordered_enabled)
        cfg.ensure_base_romfs(extra_rel_paths=needed_rels)

    ok, issues = cfg.validate_paths()
    if not ok:
        raise RuntimeError("Invalid folder configuration:\n• " + "\n• ".join(issues))

    if opts.thin_overlay is not None:
        use_thin_overlay = bool(opts.thin_overlay)
    elif opts.full_standalone_pack is not None:
        use_thin_overlay = (not bool(opts.full_standalone_pack)) and bool(
            hasattr(cfg, "is_longshot_v4_target") and cfg.is_longshot_v4_target()
        )
    else:
        use_thin_overlay = bool(
            hasattr(cfg, "effective_thin_overlay_mode") and cfg.effective_thin_overlay_mode()
        )

    if use_thin_overlay:
        codecs = cfg.get_codecs() or CodecBundle(cfg.romfs_dir)
        _run_thin_overlay_build(
            cfg,
            opts,
            char_src=char_src,
            rando_src=rando_src,
            all_list_mods=all_list_mods,
            ordered_enabled=ordered_enabled,
            codecs=codecs,
            log=log,
            emit_progress=emit_progress,
        )
        return

    custom_target = (
        (not cfg.sandbox_mode)
        and bool(getattr(cfg, "custom_out_dir", ""))
        and (not cfg.live_mods_dir or _norm_path_key(cfg.target_mods_dir) != _norm_path_key(cfg.live_mods_dir))
    )
    mode_tag = "SANDBOX" if cfg.sandbox_mode else ("CUSTOM OUT" if custom_target else "LIVE")
    log(f"=== Starting {mode_tag} build ===")
    log(f"Base romfs/  : {cfg.romfs_dir}")
    log(f"Target mods/ : {cfg.target_mods_dir}")

    if (not cfg.sandbox_mode) and (not custom_target):
        cfg.restore_bars_originals(log=log)

    core_merged_mods: List[StandaloneMod] = []
    pure_standalone_mods: List[StandaloneMod] = []
    skipped_conflict_mods: List[Tuple[str, str]] = []

    for mod in ordered_enabled:
        sk_reason = (
            cfg.detect_skeleton_conflict(char_src, mod.source_path)
            if hasattr(cfg, "detect_skeleton_conflict")
            else ("incompatible with Playable Malon skeleton" if cfg.is_malon_skeleton_conflict(char_src, mod.source_path) else "")
        )
        if sk_reason:
            skipped_conflict_mods.append((mod.name, sk_reason))
            continue
        if cfg.mod_merge_kind(mod) != "standalone":
            core_merged_mods.append(mod)
        else:
            pure_standalone_mods.append(mod)

    active_enabled_names = [m.name for m in core_merged_mods] + [m.name for m in pure_standalone_mods]
    seed_id = _read_seed_id(rando_src)
    merge_sig = (
        cfg.compute_merge_signature(
            char_path=char_src,
            rando_path=rando_src,
            enabled_standalone_names=active_enabled_names,
            vanilla_playthrough=(rando_src is None),
            prefer_rando_logo=opts.prefer_rando_logo,
            auto_merge_bars=opts.auto_merge_bars,
            seed_id=seed_id,
        )
        if hasattr(cfg, "compute_merge_signature")
        else ""
    )

    char_name = os.path.basename(char_src) if char_src else "Vanilla Link"
    codecs = cfg.get_codecs() or CodecBundle(cfg.romfs_dir)
    merged_dir = os.path.join(cfg.target_mods_dir, "Merged_Zelda_Rando")
    os.makedirs(cfg.target_mods_dir, exist_ok=True)
    stale_thin_overlay = os.path.join(cfg.target_mods_dir, "zz_Midna_Compat_Overlay")
    if os.path.exists(stale_thin_overlay) or os.path.islink(stale_thin_overlay):
        _remove_path(stale_thin_overlay)
        log("Removed zz_Midna_Compat_Overlay (building Full Standalone Pack Merged_Zelda_Rando).")
    emit_progress(5)

    has_core_layers = any((char_src, rando_src, core_merged_mods))
    if not has_core_layers:
        if os.path.exists(merged_dir) or os.path.islink(merged_dir):
            _remove_path(merged_dir)
            log("Removed Merged_Zelda_Rando (no core merge layers selected).")
    else:
        log(f"Character    : {char_name}")
        log(f"Randomizer   : {os.path.basename(rando_src) if rando_src else '(None)'}")
        log(f"Merged Visual: {[m.name for m in core_merged_mods] or '(None)'}")
        if skipped_conflict_mods:
            log(f"Skipped NPC  : {[n for n, _ in skipped_conflict_mods]} ({skipped_conflict_mods[0][1]})")

        # Stage the entire core merge into a sibling directory so mid-build failures never wipe a working build.
        stage_dir = os.path.join(cfg.target_mods_dir, ".Merged_Zelda_Rando.building")
        _remove_path(stage_dir)
        os.makedirs(os.path.join(stage_dir, "romfs"), exist_ok=True)

        try:
            if char_src:
                log(f"1. Copying character mod ({char_name})...")
                parallel_copy_tree(char_src, stage_dir)
            else:
                log("1. Skipping character mod (Vanilla Link)")
            emit_progress(18)

            if rando_src:
                log(f"2. Overlaying {os.path.basename(rando_src)}...")
                parallel_copy_tree(rando_src, stage_dir)
            else:
                log("2. Skipping randomizer overlay (No Randomizer)")
            emit_progress(30)

            # 3. Integrate all checked visual / UI / model mods in load order.
            blarc_headroom: Dict[str, Tuple[int, int]] = {}
            blarc_layers: Dict[str, List[str]] = {}
            bntx_layers: Dict[str, List[str]] = {}
            copied_visual = 0

            for mod in core_merged_mods:
                mod_romfs = os.path.join(mod.source_path, "romfs")
                for root, _, files in os.walk(mod_romfs):
                    for filename in files:
                        src_p = os.path.join(root, filename)
                        rel_p = os.path.relpath(src_p, mod_romfs)
                        rel_norm = rel_p.replace("\\", "/")
                        low_norm = rel_norm.lower()
                        if rel_norm.startswith(("Mals/", "System/Resource/")):
                            continue
                        if low_norm.startswith("rsdb/") and low_norm.endswith(RSDB_EXTS):
                            continue
                        if low_norm == "elink2/elink2.product.110.belnk.zs":
                            continue
                        if low_norm.endswith((".blarc.zs", ".blarc")):
                            blarc_layers.setdefault(rel_norm, []).append(src_p)
                            continue
                        if low_norm.endswith((".bntx.zs", ".bntx")):
                            bntx_layers.setdefault(rel_norm, []).append(src_p)
                            continue
                        dst_p = os.path.join(stage_dir, "romfs", *rel_norm.split("/"))
                        os.makedirs(os.path.dirname(dst_p), exist_ok=True)
                        shutil.copy2(src_p, dst_p)
                        copied_visual += 1

            merged_ui_notes: List[str] = []
            for rel_norm, layer_paths in sorted(blarc_layers.items()):
                parts = rel_norm.split("/")
                dst_p = os.path.join(stage_dir, "romfs", *parts)
                base_p = os.path.join(cfg.romfs_dir, *parts)
                rando_p = os.path.join(rando_src, "romfs", *parts) if rando_src else None
                has_rando = bool(rando_p and os.path.exists(rando_p))
                if os.path.exists(base_p) and (len(layer_paths) > 1 or has_rando):
                    m_sz, max_in, spliced = merge_blarc_layers(
                        base_p, layer_paths, rando_p if has_rando else None, dst_p, codecs
                    )
                    canon_blarc = rel_norm[:-3] if rel_norm.lower().endswith(".zs") else rel_norm
                    blarc_headroom[canon_blarc] = (m_sz, max(0, m_sz - max_in))
                    merged_ui_notes.append(f"{os.path.basename(rel_norm)} ({len(layer_paths)} layer(s), spliced {spliced}B)")
                else:
                    os.makedirs(os.path.dirname(dst_p), exist_ok=True)
                    shutil.copy2(layer_paths[-1], dst_p)
                    copied_visual += 1

            for rel_norm, layer_paths in sorted(bntx_layers.items()):
                parts = rel_norm.split("/")
                dst_p = os.path.join(stage_dir, "romfs", *parts)
                base_p = os.path.join(cfg.romfs_dir, *parts)
                rando_p = os.path.join(rando_src, "romfs", *parts) if rando_src else None
                has_rando = bool(rando_p and os.path.exists(rando_p))
                if os.path.exists(base_p) and (len(layer_paths) > 1 or has_rando):
                    _, patched_tex = merge_bntx_layers(
                        base_p,
                        layer_paths,
                        rando_p if has_rando else None,
                        dst_p,
                        codecs,
                        prefer_rando_logo=opts.prefer_rando_logo,
                    )
                    merged_ui_notes.append(
                        f"{os.path.basename(rel_norm)} ({len(layer_paths)} layer(s), rando tex: {patched_tex})"
                    )
                else:
                    os.makedirs(os.path.dirname(dst_p), exist_ok=True)
                    shutil.copy2(layer_paths[-1], dst_p)
                    copied_visual += 1

            if core_merged_mods:
                log(f"3. Integrated {len(core_merged_mods)} visual/model mod(s) ({copied_visual} copied, merged: {merged_ui_notes})")
            else:
                log("3. No visual/UI/model core layers to merge")
            emit_progress(50)

            # 3b. 3-way merge overlapping Pack/Actor & top-level Pack archives (e.g. Player_Child.pack.zs,
            # AI.Global.Product.111.pack.zs, Bootup.Nin_Ounce_NVN2.pack.zs) and size-bump single-layer packs.
            merged_pack_sizes: Dict[str, int] = {}
            actor_layer_roots = ([char_src] if char_src else []) + [m.source_path for m in core_merged_mods]
            for layer_root in actor_layer_roots:
                for subdir_parts in (("Pack", "Actor"), ("Pack",)):
                    mod_pack_dir = os.path.join(layer_root, "romfs", *subdir_parts)
                    if not os.path.isdir(mod_pack_dir):
                        continue
                    for fn in os.listdir(mod_pack_dir):
                        low_fn = fn.lower()
                        if subdir_parts == ("Pack",) and low_fn.startswith("zsdic."):
                            continue
                        full_fn = os.path.join(mod_pack_dir, fn)
                        if (low_fn.endswith(".pack.zs") or low_fn.endswith(".pack")) and os.path.isfile(full_fn):
                            raw_p, _ = read_maybe_zstd(full_fn, codecs)
                            rel_pack = "/".join((*subdir_parts, fn))
                            canon_p = rel_pack[:-3] if low_fn.endswith(".zs") else rel_pack
                            merged_pack_sizes[canon_p] = max(merged_pack_sizes.get(canon_p, 0), len(raw_p) + 16384)
            for pack_rel, (pack_layers, pack_rando) in _discover_overlapping_sarc_packs(
                char_src, core_merged_mods, rando_src
            ).items():
                pack_parts = pack_rel.split("/")
                base_pack = os.path.join(cfg.romfs_dir, *pack_parts)
                out_pack = os.path.join(stage_dir, "romfs", *pack_parts)
                canon_pack = pack_rel[:-3] if pack_rel.lower().endswith(".zs") else pack_rel
                if os.path.isfile(base_pack):
                    m_sz, applied = merge_actor_pack_layers(base_pack, pack_layers, pack_rando, out_pack, codecs)
                    merged_pack_sizes[canon_pack] = m_sz + 16384
                    log(f"   + 3-way merged {pack_rel} ({len(pack_layers)} layer(s), {applied} delta entry(ies))")
                elif pack_layers:
                    # Fallback if vanilla base_pack is unavailable: never let rando_src overwrite char_src's player pack!
                    first_raw, first_cctx = read_maybe_zstd(pack_layers[0], codecs)
                    fb_writer = oead.SarcWriter.from_sarc(oead.Sarc(first_raw))
                    if hasattr(fb_writer, "set_min_alignment"):
                        fb_writer.set_min_alignment(8)
                    for extra_lp in pack_layers[1:]:
                        ex_raw, _ = read_maybe_zstd(extra_lp, codecs)
                        for ent in oead.Sarc(ex_raw).get_files():
                            fb_writer.files[ent.name] = bytes(ent.data)
                    if pack_rando and os.path.isfile(pack_rando):
                        rn_raw, _ = read_maybe_zstd(pack_rando, codecs)
                        for ent in oead.Sarc(rn_raw).get_files():
                            if ent.name not in fb_writer.files:
                                fb_writer.files[ent.name] = bytes(ent.data)
                    _, fb_bytes = fb_writer.write()
                    fb_raw = bytes(fb_bytes)
                    os.makedirs(os.path.dirname(out_pack), exist_ok=True)
                    write_maybe_zstd(out_pack, fb_raw, first_cctx or codecs.cctx_pack, codecs)
                    merged_pack_sizes[canon_pack] = len(fb_raw) + 16384
                    log(f"   + Merged {pack_rel} without vanilla base (preserved character/mod entries)")

            # 3c. Synthesize ELink2 across character/visual mods, randomizer glow/ice-traps, and Adult Nabooru scale.
            merged_elink_size: Optional[int] = None
            elink_rel = os.path.join("ELink2", "elink2.Product.110.belnk.zs")
            non_rando_elinks = [
                os.path.join(lroot, "romfs", elink_rel)
                for lroot in actor_layer_roots
                if os.path.isfile(os.path.join(lroot, "romfs", elink_rel))
            ]
            rando_elink = (
                os.path.join(rando_src, "romfs", elink_rel)
                if (rando_src and os.path.isfile(os.path.join(rando_src, "romfs", elink_rel)))
                else None
            )
            nabooru_scale_full: Optional[float] = None
            if char_src and _is_adult_nabooru_mod(char_src, codecs):
                from oot_rando.patching.fake_traps import NABOORU_ADULT_FROZEN_SCALE

                nabooru_scale_full = NABOORU_ADULT_FROZEN_SCALE

            if non_rando_elinks or nabooru_scale_full is not None:
                base_elink = os.path.join(cfg.romfs_dir, elink_rel)
                base_elink_opt = base_elink if os.path.isfile(base_elink) else None
                if non_rando_elinks or rando_elink or base_elink_opt:
                    stage_elink = os.path.join(stage_dir, "romfs", elink_rel)
                    out_elink_len = merge_elink_layers(
                        base_elink_opt,
                        non_rando_elinks,
                        rando_elink,
                        stage_elink,
                        codecs,
                        nabooru_scale=nabooru_scale_full,
                    )
                    merged_elink_size = out_elink_len + 16384
                    log(
                        f"   + Synthesized ELink2 ({len(non_rando_elinks)} mod layer(s), "
                        f"rando={'yes' if rando_elink else 'no'}, nabooru={nabooru_scale_full is not None})"
                    )

            # 3d. Row-level 3-way merge RSDB tables before Stage 5 Mals shop-caption alias resolution.
            rsdb_headroom: Dict[str, Tuple[int, int]] = {}
            target_rsdbs = _discover_rsdb_tables(char_src, core_merged_mods, rando_src, romfs_dir=cfg.romfs_dir)
            stage_rsdb_dir = os.path.join(stage_dir, "romfs", "RSDB")
            if os.path.isdir(stage_rsdb_dir):
                target_rsdb_set = set(target_rsdbs)
                for fn in list(os.listdir(stage_rsdb_dir)):
                    if fn not in target_rsdb_set and _parse_rsdb_filename(fn) is not None:
                        _remove_path(os.path.join(stage_rsdb_dir, fn))
            for rsdb_name in target_rsdbs:
                base_rsdb = os.path.join(cfg.romfs_dir, "RSDB", rsdb_name)
                base_rsdb_opt = base_rsdb if os.path.isfile(base_rsdb) else None
                rsdb_entries = []
                char_rsdb = _resolve_mod_rsdb_for_target(char_src, rsdb_name, cfg.romfs_dir)
                if char_rsdb is not None:
                    rsdb_entries.append(char_rsdb)
                for m in core_merged_mods:
                    mod_rsdb = _resolve_mod_rsdb_for_target(m.source_path, rsdb_name, cfg.romfs_dir)
                    if mod_rsdb is not None:
                        rsdb_entries.append(mod_rsdb)
                rand_rsdb = _resolve_mod_rsdb_for_target(rando_src, rsdb_name, cfg.romfs_dir)
                if rand_rsdb is not None:
                    rsdb_entries.append(rand_rsdb)
                if not rsdb_entries:
                    continue
                out_rsdb = os.path.join(stage_dir, "romfs", "RSDB", rsdb_name)
                canon_rsdb = f"RSDB/{rsdb_name[:-3]}" if rsdb_name.lower().endswith(".zs") else f"RSDB/{rsdb_name}"
                single_src, single_base = rsdb_entries[0]
                promoted_rsdb = (os.path.basename(single_src) != rsdb_name) or (single_base != base_rsdb_opt)
                if len(rsdb_entries) == 1 and not promoted_rsdb:
                    os.makedirs(os.path.dirname(out_rsdb), exist_ok=True)
                    if os.path.abspath(single_src) != os.path.abspath(out_rsdb):
                        shutil.copy2(single_src, out_rsdb)
                    raw_r, _ = read_maybe_zstd(out_rsdb, codecs)
                    rsdb_headroom[canon_rsdb] = (len(raw_r), 0)
                else:
                    m_sz, max_in, applied_rows = merge_rsdb_layers(base_rsdb_opt, rsdb_entries, out_rsdb, codecs)
                    rsdb_headroom[canon_rsdb] = (m_sz, max(0, m_sz - max_in))
                    log(f"   + 3-way merged RSDB/{rsdb_name} ({len(rsdb_entries)} layer(s), {applied_rows} row delta(s))")

            # 3e. 3-way EffectFileInfo merge (e.g. Dark Link custom effects + Randomizer soul/item glow banks).
            efi_layers_full: List[str] = []
            for src_dir in ([char_src] + [m.source_path for m in core_merged_mods] + [rando_src]):
                if not src_dir:
                    continue
                cand_efi = os.path.join(src_dir, "romfs", *EFFECT_FILE_INFO_REL.split("/"))
                if os.path.isfile(cand_efi):
                    efi_layers_full.append(cand_efi)
            if len(efi_layers_full) >= 2:
                base_efi = os.path.join(cfg.romfs_dir, *EFFECT_FILE_INFO_REL.split("/"))
                base_efi_opt = base_efi if os.path.isfile(base_efi) else None
                out_efi = os.path.join(stage_dir, "romfs", *EFFECT_FILE_INFO_REL.split("/"))
                efi_sz, efi_max_in, efi_deltas = merge_effect_file_info_layers(
                    base_efi_opt, efi_layers_full, out_efi, codecs
                )
                canon_efi = EFFECT_FILE_INFO_REL[:-3] if EFFECT_FILE_INFO_REL.lower().endswith(".zs") else EFFECT_FILE_INFO_REL
                rsdb_headroom[canon_efi] = (efi_sz, max(0, efi_sz - efi_max_in))
                log(f"   + 3-way merged {EFFECT_FILE_INFO_REL} ({len(efi_layers_full)} layer(s), {efi_deltas} delta(s))")

            # 4. Patch Havok Cloth on swapped NPC packs from character mod.
            npc_packs = list(_discover_swapped_npc_packs(char_src))
            patched_npcs = []
            npc_workers = io_workers(len(npc_packs), min_tasks=2)
            if npc_workers > 1:
                def _patch_one(pack_name):
                    pack_path = os.path.join(stage_dir, "romfs", "Pack", "Actor", pack_name)
                    return pack_name if patch_npc_cloth(pack_path, codecs) else None
                with ThreadPoolExecutor(max_workers=npc_workers) as pool:
                    for res in pool.map(_patch_one, npc_packs):
                        if res is not None:
                            patched_npcs.append(res)
            else:
                for pack_name in npc_packs:
                    pack_path = os.path.join(stage_dir, "romfs", "Pack", "Actor", pack_name)
                    if patch_npc_cloth(pack_path, codecs):
                        patched_npcs.append(pack_name)
            log(f"4. Patched Havok Cloth on {len(patched_npcs)} character-swapped NPC(s): {patched_npcs}")
            emit_progress(60)

            # 5. N-way Mals dialogue merge across all present locale archives (per-label MSBT + 8B SARC alignment).
            merged_mals_sizes: Dict[str, int] = {}
            target_mals = _discover_mals_archives(char_src, core_merged_mods, rando_src, romfs_dir=cfg.romfs_dir)
            stage_mals_dir = os.path.join(stage_dir, "romfs", "Mals")
            if os.path.isdir(stage_mals_dir):
                target_mal_set = set(target_mals)
                for fn in list(os.listdir(stage_mals_dir)):
                    if fn not in target_mal_set and _parse_mal_filename(fn) is not None:
                        _remove_path(os.path.join(stage_mals_dir, fn))

            actor_aliases = _load_rando_actor_aliases(stage_dir, codecs) if rando_src else {}
            mal_jobs: List[Tuple[str, str, Optional[str], List[Tuple[str, Optional[str]]], str]] = []
            for mal_name in target_mals:
                base_mal = os.path.join(cfg.romfs_dir, "Mals", mal_name)
                base_mal_opt = base_mal if os.path.isfile(base_mal) else None
                layer_entries: List[Tuple[str, Optional[str]]] = []

                char_entry = _resolve_mod_mal_for_target(char_src, mal_name, cfg.romfs_dir)
                if char_entry is not None:
                    layer_entries.append(char_entry)

                for m in core_merged_mods:
                    mod_entry = _resolve_mod_mal_for_target(m.source_path, mal_name, cfg.romfs_dir)
                    if mod_entry is not None:
                        layer_entries.append(mod_entry)

                rand_entry = _resolve_mod_mal_for_target(rando_src, mal_name, cfg.romfs_dir)
                if rand_entry is not None:
                    layer_entries.append(rand_entry)

                if not layer_entries:
                    continue
                out_mal = os.path.join(stage_dir, "romfs", "Mals", mal_name)
                canon_mal = f"Mals/{mal_name[:-3]}" if mal_name.lower().endswith(".zs") else f"Mals/{mal_name}"
                mal_jobs.append((mal_name, canon_mal, base_mal_opt, layer_entries, out_mal))

            def _process_one_mal(job: Tuple[str, str, Optional[str], List[Tuple[str, Optional[str]]], str]):
                _mname, c_mal, b_opt, l_entries, o_mal = job
                os.makedirs(os.path.dirname(o_mal), exist_ok=True)
                if len(l_entries) == 1 and l_entries[0][1] == b_opt and not rando_src:
                    if os.path.abspath(l_entries[0][0]) != os.path.abspath(o_mal):
                        shutil.copy2(l_entries[0][0], o_mal)
                    raw_m, _ = read_maybe_zstd(o_mal, codecs)
                    return c_mal, len(raw_m) + 8192, 0, 0
                if len(l_entries) == 1 and l_entries[0][1] == b_opt and rando_src:
                    # Fast path if single-layer seed archive already contains synthesized shop captions.
                    raw_m, _ = read_maybe_zstd(l_entries[0][0], codecs)
                    s_check = oead.Sarc(raw_m)
                    p_entry = s_check.get_file("ActorMsg/PouchContent.msbt")
                    si_entry = s_check.get_file("LayoutMsg/SimpleInfo_00.msbt")
                    si_ok = si_entry is not None and b"UI_MessageTargetActorName" in bytes(si_entry.data)
                    if p_entry is not None and b"TBox_Rupee_Green_ShopCaption" in bytes(p_entry.data) and si_ok:
                        if os.path.abspath(l_entries[0][0]) != os.path.abspath(o_mal):
                            shutil.copy2(l_entries[0][0], o_mal)
                        return c_mal, len(raw_m) + 8192, 0, 0

                job_conflicts: List[str] = []
                sarc_sz, multi_cnt, shop_cnt = merge_mals_layers(
                    b_opt,
                    l_entries,
                    o_mal,
                    codecs,
                    synthesize_shop_captions=bool(rando_src),
                    actor_aliases=actor_aliases,
                    conflicts=job_conflicts,
                )
                if job_conflicts:
                    dialogue_conflicts[_mname] = job_conflicts
                return c_mal, sarc_sz + 8192, multi_cnt, shop_cnt

            dialogue_conflicts: Dict[str, List[str]] = {}
            total_multi_msbt = 0
            max_shop_caps = 0
            mal_workers = io_workers(len(mal_jobs), min_tasks=2)
            if mal_workers > 1:
                with ThreadPoolExecutor(max_workers=mal_workers) as pool:
                    for c_mal, sz_headroom, m_cnt, s_cnt in pool.map(_process_one_mal, mal_jobs):
                        merged_mals_sizes[c_mal] = sz_headroom
                        total_multi_msbt = max(total_multi_msbt, m_cnt)
                        max_shop_caps = max(max_shop_caps, s_cnt)
            else:
                for job in mal_jobs:
                    c_mal, sz_headroom, m_cnt, s_cnt = _process_one_mal(job)
                    merged_mals_sizes[c_mal] = sz_headroom
                    total_multi_msbt = max(total_multi_msbt, m_cnt)
                    max_shop_caps = max(max_shop_caps, s_cnt)

            log(
                f"5. Processed {len(merged_mals_sizes)} Mals dialogue archive(s) "
                f"(label-merged {total_multi_msbt} overlapping MSBT(s)/locale, +{max_shop_caps} shop caption(s))"
            )
            if dialogue_conflicts:
                worst_mal, worst = max(dialogue_conflicts.items(), key=lambda kv: len(kv[1]))
                log(
                    f"   ! {len(worst)} dialogue line(s) rewritten by more than one layer in the same words "
                    f"({worst_mal}); the later layer in load order kept those words: {worst[:6]}"
                    + (" ..." if len(worst) > 6 else "")
                )
            else:
                log("   Dialogue: every layer's edits merged with no overlapping word conflicts.")
            emit_progress(72)

            # 6. Merge RESTBL entries + headroom across character, all visual/model mods, and Mals/UI.
            def _find_any_rstb_file(mod_root: Optional[str]) -> Optional[str]:
                if not mod_root:
                    return None
                exact_111 = os.path.join(mod_root, RSTB_REL)
                if os.path.isfile(exact_111):
                    return exact_111
                res_dir = os.path.join(mod_root, "romfs", "System", "Resource")
                if not os.path.isdir(res_dir):
                    return None
                cands = sorted(
                    (
                        os.path.join(res_dir, fn)
                        for fn in os.listdir(res_dir)
                        if fn.startswith("ResourceSizeTable") and fn.endswith((".rsizetable.zs", ".rsizetable"))
                    ),
                    reverse=True,
                )
                return cands[0] if cands else None

            base_rstb_candidates = []
            if rando_src:
                base_rstb_candidates.append(os.path.join(rando_src, RSTB_REL))
            van_rstb_111 = os.path.join(cfg.romfs_dir, RSTB_REL[len("romfs") + 1 :])
            base_rstb_candidates.append(van_rstb_111)
            if os.path.isdir(os.path.join(cfg.romfs_dir, "System", "Resource")):
                for fn in sorted(os.listdir(os.path.join(cfg.romfs_dir, "System", "Resource")), reverse=True):
                    if fn.startswith("ResourceSizeTable") and fn.endswith((".rsizetable.zs", ".rsizetable")):
                        base_rstb_candidates.append(os.path.join(cfg.romfs_dir, "System", "Resource", fn))
            if char_src:
                any_char_rstb = _find_any_rstb_file(char_src)
                if any_char_rstb:
                    base_rstb_candidates.append(any_char_rstb)

            base_rstb_path = next((p for p in base_rstb_candidates if p and os.path.exists(p)), None)
            if not base_rstb_path:
                raise RuntimeError("Could not locate any ResourceSizeTable to use as base")

            base_rstb_raw, base_rstb_cctx = read_maybe_zstd(base_rstb_path, codecs)
            t_merged = restbl.ResourceSizeTable.from_binary(base_rstb_raw)

            char_count = 0
            if char_src:
                char_romfs = os.path.join(char_src, "romfs")
                char_rstb_path = _find_any_rstb_file(char_src)
                if char_rstb_path and os.path.exists(char_rstb_path) and _norm_path_key(char_rstb_path) != _norm_path_key(base_rstb_path):
                    char_rstb_raw, _ = read_maybe_zstd(char_rstb_path, codecs)
                    t_char = restbl.ResourceSizeTable.from_binary(char_rstb_raw)
                    char_count += merge_restbl_from_mod(char_romfs, t_char, t_merged, codecs)
                char_count += ensure_mod_restbl_headroom(char_romfs, cfg.romfs_dir, t_merged, codecs)

            visual_rstb_count = 0
            for mod in core_merged_mods:
                mod_rstb_path = _find_any_rstb_file(mod.source_path)
                mod_romfs = os.path.join(mod.source_path, "romfs")
                if mod_rstb_path and os.path.exists(mod_rstb_path):
                    mod_rstb_raw, _ = read_maybe_zstd(mod_rstb_path, codecs)
                    t_mod = restbl.ResourceSizeTable.from_binary(mod_rstb_raw)
                    visual_rstb_count += merge_restbl_from_mod(mod_romfs, t_mod, t_merged, codecs)
                visual_rstb_count += ensure_mod_restbl_headroom(mod_romfs, cfg.romfs_dir, t_merged, codecs)

            stage_res_dir = os.path.join(stage_dir, "romfs", "System", "Resource")
            if os.path.isdir(stage_res_dir):
                keep_rstb_name = os.path.basename(RSTB_REL)
                for fn in list(os.listdir(stage_res_dir)):
                    if fn.startswith("ResourceSizeTable") and fn != keep_rstb_name:
                        _remove_path(os.path.join(stage_res_dir, fn))

            for canon_blarc, (m_sz, delta) in blarc_headroom.items():
                cur = t_merged.get_size(canon_blarc) or 0
                t_merged.set_size(canon_blarc, max(cur + delta + 4096, m_sz + 8192))

            for canon_mal, sz in merged_mals_sizes.items():
                cur = t_merged.get_size(canon_mal) or 0
                t_merged.set_size(canon_mal, max(cur, sz))

            for canon_pack, sz in merged_pack_sizes.items():
                cur = t_merged.get_size(canon_pack) or 0
                t_merged.set_size(canon_pack, max(cur, sz))

            if merged_elink_size is not None:
                canon_elink = "ELink2/elink2.Product.110.belnk"
                cur = t_merged.get_size(canon_elink) or 0
                t_merged.set_size(canon_elink, max(cur, merged_elink_size))

            for canon_rsdb, (m_sz, delta) in rsdb_headroom.items():
                cur = t_merged.get_size(canon_rsdb) or 0
                t_merged.set_size(canon_rsdb, min(256 * 1024 * 1024, max(cur + delta + 16384, m_sz + 32768)))

            out_rstb = os.path.join(stage_dir, RSTB_REL)
            write_maybe_zstd(out_rstb, t_merged.to_binary(), base_rstb_cctx, codecs)

            meta_payload = {
                "schema": MIDNA_MERGE_SCHEMA_VERSION,
                "merge_signature": merge_sig,
                "seed_id": seed_id,
                "rando_path": os.path.abspath(rando_src) if rando_src else "",
                "char_path": os.path.abspath(char_src) if char_src else "",
                "enabled_standalone": list(active_enabled_names),
                "prefer_rando_logo": bool(opts.prefer_rando_logo),
                "auto_merge_bars": bool(opts.auto_merge_bars),
            }
            with open(os.path.join(stage_dir, MIDNA_MERGE_META_FILENAME), "w", encoding="utf-8") as mf_out:
                json.dump(meta_payload, mf_out, indent=2)
            from oot_rando.longshot_v4 import write_mod_toml
            write_mod_toml(
                stage_dir,
                mod_id="local/merged_zelda_rando",
                name="Midna Merged Zelda Rando",
                version="1.0.0",
                order="last",
            )

            _swap_in_directory(stage_dir, merged_dir)
        except Exception:
            _remove_path(stage_dir)
            raise

        log(
            f"6. Merged RESTBL ({char_name}: {char_count}, "
            f"Visual/Model mods: {visual_rstb_count}) + Mals/UI headroom"
        )

    if (not cfg.sandbox_mode) and (not custom_target) and cfg.live_mods_dir and os.path.isdir(cfg.live_mods_dir):
        from oot_rando.randomizer.artifact import is_randomizer_seed
        seed_archive_root = (
            cfg.uninstalled_seeds_dir
            or cfg.backup_dir
            or os.path.join(cfg.workspace_dir, "ArchivedSeeds")
        )
        os.makedirs(seed_archive_root, exist_ok=True)
        for entry_name in sorted(os.listdir(cfg.live_mods_dir)):
            if entry_name == "Merged_Zelda_Rando" or entry_name.startswith("."):
                continue
            cand_seed = os.path.join(cfg.live_mods_dir, entry_name)
            if os.path.isdir(cand_seed) and (
                is_randomizer_seed(Path(cand_seed)) or entry_name.startswith("OoT_Randomizer_")
            ):
                archived_rando = os.path.join(seed_archive_root, entry_name)
                _remove_path(archived_rando)
                shutil.move(cand_seed, archived_rando)
                log(f"   Parked standalone randomizer seed out of live mods/ -> {archived_rando}")

    emit_progress(82)
    log("7. Syncing standalone drop-in mods...")
    core_merged_names = {m.name for m in core_merged_mods}
    standalone_names = [m.name for m in pure_standalone_mods]
    _sync_standalone_mods(cfg, all_list_mods, standalone_names, core_merged_names, log)

    emit_progress(92)
    if opts.auto_merge_bars:
        log("8. Checking for shared BGM / .bars audio archives...")
        merged_bars = _auto_merge_shared_bars(cfg, merged_dir, standalone_names, codecs, log)
        if not merged_bars:
            log("   No shared .bars archives needed merging.")

    from oot_rando.longshot_v4 import (
        MIDNA_COMPAT_OVERLAY_FOLDER,
        MIDNA_COMPAT_OVERLAY_ID,
        ProfileModSpec,
        infer_mod_identity,
        profile_dir_for_mods,
        sync_profile_mods,
    )
    full_pack_prof = profile_dir_for_mods(cfg.target_mods_dir)
    if full_pack_prof is not None:
        fp_specs: List[ProfileModSpec] = []
        for sname in standalone_names:
            sdir = os.path.join(cfg.target_mods_dir, sname)
            if os.path.isdir(sdir):
                sid, _, sord = infer_mod_identity(sdir, default_order="normal")
                fp_specs.append(ProfileModSpec(mod_id=sid, rel_path=f"mods/{sname}", enabled=True, order=sord))
        if os.path.isdir(merged_dir):
            fp_specs.append(
                ProfileModSpec(
                    mod_id="local/merged_zelda_rando",
                    rel_path="mods/Merged_Zelda_Rando",
                    enabled=True,
                    order="last",
                )
            )
        sync_profile_mods(
            full_pack_prof,
            fp_specs,
            remove_ids=(MIDNA_COMPAT_OVERLAY_ID,),
            remove_paths=(f"mods/{MIDNA_COMPAT_OVERLAY_FOLDER}",),
            nup_path=cfg.nup_path or None,
        )

    if merge_sig and hasattr(cfg, "saved_state"):
        state_updates = {
            "last_merge_signature": merge_sig,
            "last_merged_seed_id": seed_id,
        }
        try:
            cfg.save_settings(state_updates)
        except Exception:
            cfg.saved_state.update(state_updates)

    emit_progress(100)
    log(f"Done! {mode_tag} build ready in: {cfg.target_mods_dir}")
