"""Configuration, path discovery, migration, and mod-overlap classification for Midna's Devotion."""
from __future__ import annotations

from pathlib import Path

import glob
import hashlib
import json
import logging
import os
import re
import shutil
import sys
import tempfile
from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from oot_rando.midnas_devotion.core.formats import (
    BARS_EXTS,
    RSDB_EXTS,
    CodecBundle,
    analyze_actor_pack_compatibility,
    analyze_bars_compatibility,
    analyze_rsdb_compatibility,
    read_bars_raw,
    read_maybe_zstd,
)

_LOG = logging.getLogger(__name__)

RSTB_REL = os.path.join(
    "romfs", "System", "Resource",
    "ResourceSizeTable.Product.111.Nin_Ounce_NVN2.rsizetable.zs",
)

MANAGED_MOD_NAMES = {
    "Merged_Zelda_Rando",
    "zz_Midna_Compat_Overlay",
    "OoT_QoL",
    "impshot_seed",
    "ImpShot_Seed",
    "impshot-companion",
}


def _is_reserved_mod_entry(entry_name: str) -> bool:
    low = str(entry_name or "").strip().lower()
    if not low or low.startswith("."):
        return True
    if entry_name in MANAGED_MOD_NAMES or low in (
        "merged_zelda_rando",
        "zz_midna_compat_overlay",
        "oot_qol",
        "impshot_seed",
        "impshot-companion",
    ):
        return True
    return low.startswith(("oot_randomizer_", "local~"))

MIDNA_MERGE_META_FILENAME = ".midna_merge_meta.json"
MIDNA_MERGE_SCHEMA_VERSION = 3

UI_MERGE_EXTS = (".blarc.zs", ".blarc", ".bntx.zs", ".bntx")
ACTOR_PACK_EXTS = (".pack.zs", ".pack")


def _is_mergeable_pack_rel(rel_path: str) -> bool:
    """Return True for ``Pack/Actor/*.pack*`` and top-level ``Pack/*.pack*`` (excluding ``ZsDic``)."""
    rl = rel_path.replace("\\", "/").lower()
    if not rl.endswith(ACTOR_PACK_EXTS):
        return False
    if rl.startswith("pack/actor/"):
        return True
    return rl.startswith("pack/") and rl.count("/") == 1 and not rl.startswith("pack/zsdic.")


def _norm_path_key(path: str) -> str:
    """Normalize a filesystem path for cross-platform equality checks (case-insensitive on Windows)."""
    return os.path.normcase(os.path.abspath(os.path.expanduser(path)))


_NUP_ROMFS_INDEX_CACHE: Dict[Tuple[str, int, int], frozenset] = {}


def _get_nup_romfs_rels(nup_abs: str) -> Optional[frozenset]:
    try:
        st = os.stat(nup_abs)
        sig = (nup_abs, st.st_mtime_ns, st.st_size)
    except OSError:
        return None
    cached = _NUP_ROMFS_INDEX_CACHE.get(sig)
    if cached is not None:
        return cached
    try:
        from oot_rando.formats.inspect_nup import Nup

        nup = Nup(nup_abs)
        try:
            rels = set()
            for key in nup.entries.keys():
                stripped = key.split("/", 1)[1] if "/" in key else key
                if stripped.startswith("romfs/"):
                    rels.add(stripped[len("romfs/") :])
            frozen = frozenset(rels)
            if len(_NUP_ROMFS_INDEX_CACHE) >= 8:
                _NUP_ROMFS_INDEX_CACHE.clear()
            _NUP_ROMFS_INDEX_CACHE[sig] = frozen
            return frozen
        finally:
            try:
                nup.stream.close()
            except Exception:
                pass
    except Exception:
        return None


def _is_within_dir(parent_dir: str, child_path: str) -> bool:
    """Return True when ``child_path`` resides inside ``parent_dir`` (safe across Windows drive letters)."""
    parent_key = _norm_path_key(parent_dir)
    child_key = _norm_path_key(child_path)
    try:
        return os.path.commonpath([parent_key, child_key]) == parent_key
    except ValueError:
        return False


def _version_sort_key(path: str) -> Tuple[Tuple[int, ...], str]:
    """Natural numeric sort key for ``vX.Y.Z`` release folders so ``v0.10`` sorts after ``v0.9``."""
    base = os.path.basename(path)
    nums = tuple(int(tok) for tok in re.findall(r"\d+", base))
    return (nums, base.lower())


def sanitize_folder_name(raw_name: str) -> str:
    """Convert an arbitrary mod name into a safe single-segment directory name."""
    s = re.sub(r"\s+[-–—]\s+", "_", raw_name.strip())
    s = re.sub(r"[^A-Za-z0-9._-]+", "_", s)
    s = re.sub(r"_+", "_", s).strip("_.-")
    return s


def clean_subprocess_env() -> Dict[str, str]:
    """Return a sanitized environment safe for spawning external system executables.

    Delegates to ``oot_rando.native_dialogs._clean_native_env()`` so PyInstaller,
    AppImage, and embedded-Qt overrides (``LD_LIBRARY_PATH``, ``QT_QPA_PLATFORM``,
    ``QT_ENABLE_HIGHDPI_SCALING``, etc.) never leak into ``longshot``, ``xdg-open``,
    ``7z``, ``unrar``, or ``bsdtar``.
    """
    try:
        from oot_rando.native_dialogs import _clean_native_env
        return _clean_native_env()
    except Exception:
        env = os.environ.copy()
        orig_ld = env.get("LD_LIBRARY_PATH_ORIG")
        if orig_ld is not None:
            env["LD_LIBRARY_PATH"] = orig_ld
        elif getattr(sys, "frozen", False):
            env.pop("LD_LIBRARY_PATH", None)
        for var in (
            "QT_QPA_PLATFORM",
            "QT_ENABLE_HIGHDPI_SCALING",
            "QT_PLUGIN_PATH",
            "QML2_IMPORT_PATH",
            "QML_IMPORT_PATH",
            "PYTHONHOME",
            "PYTHONPATH",
        ):
            env.pop(var, None)
        return env


_STARTUP_MIGRATION_NOTICES: List[str] = []


def _try_migrate_dir(old_path: str, new_path: str, label: str) -> str:
    """Rename a legacy directory to its new name if safe; return the active path."""
    old_abs = os.path.abspath(os.path.expanduser(old_path))
    new_abs = os.path.abspath(os.path.expanduser(new_path))
    if os.path.normcase(old_abs) == os.path.normcase(new_abs):
        return new_abs
    if os.path.isdir(new_abs):
        return new_abs
    if os.path.isdir(old_abs):
        try:
            os.makedirs(os.path.dirname(new_abs), exist_ok=True)
            shutil.move(old_abs, new_abs)
            msg = f"{label}: {old_abs}  →  {new_abs}"
            if msg not in _STARTUP_MIGRATION_NOTICES:
                _STARTUP_MIGRATION_NOTICES.append(msg)
            return new_abs
        except Exception:
            return old_abs
    return new_abs


def default_config_dir() -> str:
    """Return the OS-appropriate config directory, migrating legacy ``ootmodman`` folders if found."""
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
        new_dir = os.path.join(base, "midnas_devotion")
        for legacy in (
            os.path.join(base, "ootmodman"),
            os.path.join(os.path.expanduser("~"), ".config", "ootmodman"),
        ):
            if os.path.isdir(legacy) and not os.path.isdir(new_dir):
                return _try_migrate_dir(legacy, new_dir, "Settings Folder")
        return new_dir
    xdg = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    new_dir = os.path.join(xdg, "midnas_devotion")
    legacy = os.path.join(xdg, "ootmodman")
    return _try_migrate_dir(legacy, new_dir, "Settings Folder")


def default_workspace_dir() -> str:
    """Return the OS-appropriate workspace directory for sandbox/staged/disabled mod folders."""
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA") or os.path.expanduser("~")
        new_dir = os.path.join(base, "midnas_devotion")
        for legacy in (
            os.path.join(base, "ootmodman"),
            os.path.join(os.path.expanduser("~"), ".local", "share", "ootmodman"),
        ):
            if os.path.isdir(legacy) and not os.path.isdir(new_dir):
                return _try_migrate_dir(legacy, new_dir, "Midna's Devotion Workspace")
        return new_dir
    xdg = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    new_dir = os.path.join(xdg, "midnas_devotion")
    legacy = os.path.join(xdg, "ootmodman")
    return _try_migrate_dir(legacy, new_dir, "Midna's Devotion Workspace")


def read_randomizer_state() -> Dict:
    """Read the main randomizer GUI state (gui_state.json) if present."""
    try:
        from oot_rando.paths import state_dir as _rando_state_dir
        st_file = _rando_state_dir() / "gui_state.json"
        if st_file.is_file():
            data = json.loads(st_file.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except Exception:
        _LOG.debug("Could not read randomizer gui_state.json", exc_info=True)
    return {}


def auto_detect_from_folder(folder: str) -> Dict[str, str]:
    """Infer romfs, live mods, library, archived seeds, and port executable from any port subfolder."""
    folder = os.path.abspath(os.path.expanduser(folder))
    root_dir = folder
    ver_dir = folder

    # If pointed directly at a mods/ or romfs/ subfolder, step up to the port root
    base_low = os.path.basename(folder).lower()
    if base_low == "mods":
        parent = os.path.dirname(folder)
        if os.path.isdir(os.path.join(parent, "romfs")) or os.path.isfile(os.path.join(parent, "image.bin")):
            ver_dir = parent
            root_dir = parent
    elif base_low == "romfs" and os.path.isdir(os.path.join(folder, "Pack")):
        ver_dir = os.path.dirname(folder)
        root_dir = ver_dir

    try:
        from oot_rando.pc_port import canonical_channel_name, discover_longshot_channels, is_port_folder
        parent_chan = canonical_channel_name(os.path.basename(os.path.dirname(ver_dir)))
        if parent_chan is not None:
            root_dir = os.path.dirname(os.path.dirname(ver_dir))
        elif not is_port_folder(ver_dir):
            channels = discover_longshot_channels(ver_dir) or discover_longshot_channels(ver_dir, require_image_bin=False)
            if channels:
                ver_dir = str(channels[0]["port_dir"])
                root_dir = folder
            else:
                self_chan = canonical_channel_name(os.path.basename(ver_dir))
                if self_chan is not None:
                    root_dir = os.path.dirname(ver_dir)
                    all_ch = discover_longshot_channels(root_dir) or discover_longshot_channels(root_dir, require_image_bin=False)
                    chans = [c for c in all_ch if c["channel"] == self_chan]
                    if chans:
                        ver_dir = str(chans[0]["port_dir"])
    except Exception:
        stable_dir = os.path.join(ver_dir, "stable")
        if os.path.isdir(stable_dir):
            ver_dirs = sorted(glob.glob(os.path.join(stable_dir, "v*")), key=_version_sort_key)
            valid_vers = [d for d in ver_dirs if os.path.isdir(d)]
            if valid_vers:
                ver_dir = valid_vers[-1]
        elif os.path.basename(os.path.dirname(ver_dir)) == "stable":
            root_dir = os.path.dirname(os.path.dirname(ver_dir))

    result: Dict[str, str] = {
        "romfs_dir": "",
        "live_mods_dir": "",
        "backup_dir": "",
        "uninstalled_seeds_dir": "",
        "longshot_binary": "",
    }

    cand_romfs = os.path.join(ver_dir, "romfs")
    if os.path.isdir(cand_romfs):
        result["romfs_dir"] = cand_romfs
    elif os.path.isdir(os.path.join(folder, "Pack")):
        result["romfs_dir"] = folder
        ver_dir = os.path.dirname(folder)

    cand_mods = os.path.join(ver_dir, "mods")
    if os.path.isdir(cand_mods) or os.path.isdir(result["romfs_dir"]):
        result["live_mods_dir"] = cand_mods

    cand_lib = os.path.join(ver_dir, "UserModLibrary")
    cand_legacy_backup = os.path.join(ver_dir, "mods_backup")
    if os.path.isdir(cand_lib):
        result["backup_dir"] = cand_lib
    elif os.path.isdir(cand_legacy_backup):
        result["backup_dir"] = cand_legacy_backup
    elif os.path.isdir(result["romfs_dir"]):
        result["backup_dir"] = cand_lib

    for seeds_cand in (
        os.path.join(ver_dir, "ArchivedSeeds"),
        os.path.join(root_dir, "OoT-Randomizer-linux", "data", "seeds-uninstalled"),
        os.path.join(ver_dir, "seeds-uninstalled"),
    ):
        if os.path.isdir(seeds_cand):
            result["uninstalled_seeds_dir"] = seeds_cand
            break

    # Cross-platform direct game binary detection (or Longshot 4.0.0 supervised builder)
    try:
        from oot_rando.longshot_v4 import find_longshot_v4_builder, is_longshot_v4_port
        from oot_rando.pc_port import is_port_folder, port_exe
        for cand_root in (folder, ver_dir, root_dir):
            if cand_root and is_longshot_v4_port(cand_root):
                v4_builder = find_longshot_v4_builder(cand_root)
                if v4_builder is not None and v4_builder.is_file():
                    result["longshot_binary"] = str(v4_builder)
                    break
        if not result.get("longshot_binary"):
            for cand_root in (ver_dir, root_dir):
                if not cand_root or not is_port_folder(cand_root):
                    continue
                exe = port_exe(cand_root)
                if exe is not None and exe.is_file():
                    result["longshot_binary"] = str(_prefer_direct_port_binary(Path(exe)))
                    break
    except Exception:
        _LOG.debug("Failed to detect port executable under %s", folder, exc_info=True)

    return result


def _is_launcher_or_updater_binary(path: Path) -> bool:
    name_low = path.name.lower()
    if any(tok in name_low for tok in ("launcher", "updater", "installer", "setup", "unins")):
        return True
    if name_low.endswith(".appimage"):
        return True
    return False


def _prefer_direct_port_binary(exe: Path) -> Path:
    """Prefer <port>/bin/<name> over <port>/<name> launcher wrappers on Linux/Windows Longshot layouts."""
    if exe.parent.name.lower() != "bin":
        bin_cand = exe.parent / "bin" / exe.name
        if bin_cand.is_file() and os.access(bin_cand, os.X_OK):
            return bin_cand
    return exe


def pretty_mod_name(raw_name: str) -> str:
    """Format a raw mod folder name into a readable title by splitting underscores, dashes, and CamelCase."""
    cleaned = raw_name.replace("_", " ").replace("-", " ").strip()
    cleaned = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", cleaned)
    cleaned = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1 \2", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip() or raw_name


@dataclass
class SeedInfo:
    name: str
    path: str
    source_label: str
    mtime: float

    @property
    def display_label(self) -> str:
        ts = datetime.fromtimestamp(self.mtime).strftime("%Y-%m-%d %H:%M")
        return f"{self.name}  [{self.source_label} · {ts}]"


@dataclass
class CoreModEntry:
    name: str
    path: str
    slot: str          # "character" | "visual"
    source_label: str  # "Library" | "Imported" | "Custom"

    @property
    def display_label(self) -> str:
        return f"{pretty_mod_name(self.name)}   [{self.source_label}]"


@dataclass
class StandaloneMod:
    name: str
    source_path: str
    origin: str  # "live" | "staged" | "disabled" | "linked"
    file_count: int
    rel_files: List[str] = field(default_factory=list)


def _locate_mod_romfs_dir(mod_dir: str) -> Optional[str]:
    """Locate ``romfs/`` inside ``mod_dir`` case-insensitively."""
    direct = os.path.join(mod_dir, "romfs")
    if os.path.isdir(direct):
        return direct
    if not os.path.isdir(mod_dir):
        return None
    try:
        for entry in os.listdir(mod_dir):
            if entry.lower() == "romfs":
                cand = os.path.join(mod_dir, entry)
                if os.path.isdir(cand):
                    return cand
    except OSError:
        return None
    return None


def _resolve_scanned_mod_dir(entry_dir: str) -> Optional[str]:
    """Resolve an externally placed mod directory, normalizing ``RomFS/`` casing and unwrapping a single wrapper folder."""
    if not entry_dir or not os.path.isdir(entry_dir):
        return None

    def _check_and_normalize(cand: str) -> bool:
        exact = os.path.join(cand, "romfs")
        if os.path.isdir(exact):
            return True
        found = _locate_mod_romfs_dir(cand)
        if not found:
            return False
        if found != exact:
            try:
                os.rename(found, exact)
            except OSError:
                pass
        return os.path.isdir(exact) or os.path.isdir(found)

    if _check_and_normalize(entry_dir):
        return os.path.abspath(entry_dir)
    try:
        subdirs = [
            os.path.join(entry_dir, child)
            for child in sorted(os.listdir(entry_dir))
            if not child.startswith(".") and os.path.isdir(os.path.join(entry_dir, child))
        ]
    except OSError:
        subdirs = []
    if len(subdirs) == 1 and not _is_reserved_mod_entry(os.path.basename(subdirs[0])) and _check_and_normalize(subdirs[0]):
        return os.path.abspath(subdirs[0])
    return None


def resolve_mod_folder_input(folder_path: str, *, kind_label: str = "mod") -> str:
    """Resolve a user-chosen mod/seed folder, unwrapping a single wrapper folder and normalizing ``RomFS/`` casing."""
    p = os.path.abspath(os.path.expanduser(folder_path))
    if os.path.basename(p).lower() == "romfs":
        p = os.path.dirname(p)

    def _normalize_root(candidate: str) -> bool:
        exact = os.path.join(candidate, "romfs")
        if os.path.isdir(exact):
            return True
        found = _locate_mod_romfs_dir(candidate)
        if not found:
            return False
        if found != exact:
            try:
                os.rename(found, exact)
            except OSError:
                pass
        return os.path.isdir(exact) or os.path.isdir(found)

    if os.path.isdir(p):
        if _normalize_root(p):
            return p
        try:
            subdirs = [
                os.path.join(p, entry)
                for entry in sorted(os.listdir(p))
                if not entry.startswith(".") and os.path.isdir(os.path.join(p, entry))
            ]
        except OSError:
            subdirs = []
        if len(subdirs) == 1 and _normalize_root(subdirs[0]):
            return os.path.abspath(subdirs[0])

    if kind_label == "seed":
        raise RuntimeError(f"Selected seed folder does not contain a 'romfs' subfolder:\n{p}")
    raise RuntimeError(
        f"Selected folder does not contain a 'romfs' subfolder:\n{p}\n\n"
        "Choose the mod's main folder (the one right above romfs/)."
    )


def _is_character_mod_dir(mod_dir: str) -> bool:
    """Heuristic check for playable character replacement mods (player actor/model files)."""
    romfs = _locate_mod_romfs_dir(mod_dir)
    if not romfs:
        return False
    for root, _, files in os.walk(romfs):
        for fn in files:
            rel = os.path.relpath(os.path.join(root, fn), romfs).replace("\\", "/").lower()
            base = os.path.basename(rel)
            if (rel.startswith("pack/actor/") or rel.startswith("model/")) and (
                "player" in rel or base.startswith("link")
            ):
                return True
    return False


class AppConfig:
    """Persistent settings, folder discovery, library management, and overlap engine for Midna's Devotion."""

    def __init__(self, settings_path: Optional[str] = None) -> None:
        """Load saved settings, run legacy folder migrations, and sync active paths from the randomizer."""
        self.config_dir = default_config_dir()
        self.settings_path = settings_path or os.path.join(self.config_dir, "settings.json")

        self.romfs_dir: str = ""
        self.nup_path: str = ""
        self.live_mods_dir: str = ""
        self.backup_dir: str = ""
        self.uninstalled_seeds_dir: str = ""
        self.longshot_binary: str = ""
        self.custom_out_dir: str = ""
        self.workspace_dir: str = default_workspace_dir()

        self.ui_theme: str = ""
        self.sandbox_mode: bool = True
        self.full_standalone_pack: bool = False
        self.saved_state: Dict = {}
        self.rando_synced_keys: set[str] = set()
        self.migration_notices: List[str] = list(_STARTUP_MIGRATION_NOTICES)
        self.longshot_relocation_info: Optional[Dict] = None
        _STARTUP_MIGRATION_NOTICES.clear()
        self._codec_cache: Tuple[str, Optional[CodecBundle]] = ("", None)
        self.load_settings()

    @property
    def base_romfs_cache_dir(self) -> str:
        return os.path.join(self.workspace_dir, "base_romfs")

    @property
    def sandbox_mods_dir(self) -> str:
        return os.path.join(self.workspace_dir, "sandbox", "mods")

    @property
    def staged_mods_dir(self) -> str:
        return os.path.join(self.workspace_dir, "staged_mods")

    @property
    def staged_for_generation_dir(self) -> str:
        return self.staged_mods_dir

    @property
    def custom_seed_folders(self) -> List[str]:
        raw = self.saved_state.get("custom_seed_paths")
        if not isinstance(raw, list):
            return []
        return [str(x) for x in raw if isinstance(x, str) and str(x).strip()]

    @property
    def disabled_mods_dir(self) -> str:
        return os.path.join(self.workspace_dir, "disabled_mods")

    @property
    def bars_originals_dir(self) -> str:
        return os.path.join(self.workspace_dir, "bars_originals")

    @property
    def core_mods_dir(self) -> str:
        return os.path.join(self.workspace_dir, "core_mods")

    def core_slot_dir(self, slot: str) -> str:
        return os.path.join(self.core_mods_dir, slot)

    @property
    def active_out_mode(self) -> str:
        if self.sandbox_mode:
            return "sandbox"
        if self.custom_out_dir:
            return "custom"
        return "live"

    @property
    def sandbox_v4_profile_dir(self) -> str:
        from oot_rando.longshot_v4 import profile_dir_for_mods
        src_prof = profile_dir_for_mods(self.live_mods_dir) if self.live_mods_dir else None
        if src_prof is not None and src_prof.parent.name.lower() == "profiles":
            return str(src_prof.parent / "midna-sandbox")
        return os.path.join(self.workspace_dir, "profiles", "midna-sandbox")

    def is_longshot_v4_target(self) -> bool:
        """True when Midna's active target belongs to a Longshot 4.0.0+ profile/port."""
        from oot_rando.longshot_v4 import is_longshot_v4_port
        if (not self.sandbox_mode) and self.custom_out_dir:
            return is_longshot_v4_port(self.custom_out_dir)
        for hint in (self.live_mods_dir, self.longshot_binary, self.romfs_dir):
            if hint and is_longshot_v4_port(hint):
                return True
        return False

    def effective_thin_overlay_mode(self) -> bool:
        """True when builds should emit ``zz_Midna_Compat_Overlay`` instead of ``Merged_Zelda_Rando``."""
        return (not bool(self.full_standalone_pack)) and self.is_longshot_v4_target()

    @property
    def target_mods_dir(self) -> str:
        if self.sandbox_mode:
            if self.effective_thin_overlay_mode():
                return os.path.join(self.sandbox_v4_profile_dir, "mods")
            return self.sandbox_mods_dir
        if self.custom_out_dir:
            return self.custom_out_dir
        return self.live_mods_dir

    def resolve_game_binary(self) -> Optional[str]:
        """Resolve the direct Longshot/Hookshot game executable (or Longshot 4.0.0 builder), bypassing wrappers."""
        from oot_rando import pc_port
        from oot_rando.longshot_v4 import find_longshot_v4_builder, is_longshot_v4_port

        for v4_hint in (self.live_mods_dir, self.longshot_binary, self.romfs_dir):
            if v4_hint and is_longshot_v4_port(v4_hint):
                v4_builder = find_longshot_v4_builder(v4_hint)
                if v4_builder is not None and v4_builder.is_file():
                    return str(v4_builder)

        seen: set[str] = set()
        port_roots: List[Path] = []
        if self.romfs_dir:
            rp = Path(self.romfs_dir)
            port_roots.append(rp.parent if rp.name.lower() == "romfs" else rp)
        if self.live_mods_dir:
            mp = Path(self.live_mods_dir)
            port_roots.append(mp.parent if mp.name.lower() == "mods" else mp)
        if self.longshot_binary:
            bp = Path(self.longshot_binary)
            gf = pc_port.game_folder(bp)
            if gf is not None:
                port_roots.append(Path(gf))

        for root in port_roots:
            key = _norm_path_key(str(root))
            if key in seen:
                continue
            seen.add(key)
            if pc_port.is_port_folder(root):
                exe = pc_port.port_exe(root)
                if exe is not None and exe.is_file():
                    direct = _prefer_direct_port_binary(Path(exe))
                    if direct.is_file() and not _is_launcher_or_updater_binary(direct):
                        return str(direct)

        for hint in (self.live_mods_dir, self.romfs_dir, self.longshot_binary):
            if not hint:
                continue
            layout = pc_port.longshot_layout_root(hint)
            cand_roots = []
            if layout is not None:
                cand_roots.append(layout[0])
            hp = Path(hint)
            if hp.is_file():
                cand_roots.append(hp.parent)
            for lroot in cand_roots:
                chans = pc_port.discover_longshot_channels(lroot)
                for ch in chans:
                    exe = pc_port.port_exe(ch["port_dir"])
                    if exe is not None and exe.is_file():
                        direct = _prefer_direct_port_binary(Path(exe))
                        if direct.is_file() and not _is_launcher_or_updater_binary(direct):
                            return str(direct)

        if self.longshot_binary and os.path.isfile(self.longshot_binary):
            bp = Path(self.longshot_binary)
            if not _is_launcher_or_updater_binary(bp):
                return str(_prefer_direct_port_binary(bp))
        return None

    @property
    def launch_cwd(self) -> str:
        resolved = self.resolve_game_binary() or self.longshot_binary
        if resolved:
            bin_dir = os.path.dirname(resolved)
            if os.path.basename(bin_dir).lower() == "bin":
                return os.path.dirname(bin_dir)
            return bin_dir
        if self.romfs_dir:
            return os.path.dirname(self.romfs_dir)
        return os.path.expanduser("~")

    @property
    def has_ui_theme_choice(self) -> bool:
        return self.ui_theme in ("mozencaz", "araragi")

    @property
    def effective_ui_theme(self) -> str:
        return self.ui_theme if self.ui_theme in ("mozencaz", "araragi") else "mozencaz"

    @property
    def is_configured(self) -> bool:
        return bool(
            self.romfs_dir
            and os.path.isfile(os.path.join(self.romfs_dir, "Pack", "ZsDic.pack.zs"))
            and self.workspace_dir
        )

    def ensure_base_romfs(
        self,
        rel_paths: Iterable[str] = (),
        log: Optional[object] = None,
        *,
        extra_rel_paths: Iterable[str] = (),
    ) -> str:
        """Provision needed vanilla ``romfs/`` files on-demand into ``workspace_dir/base_romfs`` from ``nup_path``."""
        existing = str(self.romfs_dir or "").strip()
        cache_dir = os.path.abspath(os.path.expanduser(self.base_romfs_cache_dir)) if self.workspace_dir else ""

        wanted: List[str] = ["Pack/ZsDic.pack.zs"]
        wanted_set = {"Pack/ZsDic.pack.zs"}
        combined_rels = list(rel_paths) + list(extra_rel_paths)
        for rel in combined_rels:
            clean = str(rel or "").replace("\\", "/").lstrip("/")
            if clean.lower().startswith("romfs/"):
                clean = clean[len("romfs/") :]
            if clean and clean not in wanted_set:
                wanted_set.add(clean)
                wanted.append(clean)
            if clean.startswith("Mals/") and ".Product.100" in clean:
                alt_110 = clean.replace(".Product.100", ".Product.110", 1)
                if alt_110 not in wanted_set:
                    wanted_set.add(alt_110)
                    wanted.append(alt_110)

        def _dir_has_base_core(root_p: str) -> bool:
            if not root_p or not os.path.isfile(os.path.join(root_p, "Pack", "ZsDic.pack.zs")):
                return False
            r_dir = os.path.join(root_p, "System", "Resource")
            return os.path.isdir(r_dir) and any(
                fn.startswith("ResourceSizeTable") and fn.endswith(".rsizetable.zs")
                for fn in os.listdir(r_dir)
            )

        def _dir_has_all_wanted(root_p: str) -> bool:
            if not _dir_has_base_core(root_p):
                return False
            return all(os.path.isfile(os.path.join(root_p, *w.split("/"))) for w in wanted)

        ex_abs = os.path.abspath(os.path.expanduser(existing)) if existing else ""
        ex_has_base = bool(ex_abs and _dir_has_base_core(ex_abs))
        if ex_abs and _dir_has_all_wanted(ex_abs):
            return existing

        nup_raw = str(self.nup_path or "").strip()
        if not nup_raw:
            rstate = read_randomizer_state()
            nup_raw = str(rstate.get("game_file") or rstate.get("nup") or "").strip()
            if nup_raw and os.path.isfile(os.path.expanduser(nup_raw)):
                self.nup_path = os.path.abspath(os.path.expanduser(nup_raw))
        nup_abs = os.path.abspath(os.path.expanduser(nup_raw)) if nup_raw else ""
        if not nup_abs or not os.path.isfile(nup_abs) or not cache_dir:
            if cache_dir and os.path.isfile(os.path.join(cache_dir, "Pack", "ZsDic.pack.zs")):
                if not ex_abs or not os.path.isfile(os.path.join(ex_abs, "Pack", "ZsDic.pack.zs")):
                    self.romfs_dir = cache_dir
                    return cache_dir
            return existing

        # If existing romfs already has ZsDic + RSTB and every missing path is mod-added (absent from NUP),
        # keep existing romfs intact instead of clobbering self.romfs_dir with sparse cache_dir.
        nup_rels = _get_nup_romfs_rels(nup_abs)
        if ex_has_base and nup_rels is not None:
            missing_from_ex_in_nup = [
                rel for rel in wanted
                if rel in nup_rels and not os.path.isfile(os.path.join(ex_abs, *rel.split("/")))
            ]
            if not missing_from_ex_in_nup:
                return existing

        os.makedirs(cache_dir, exist_ok=True)
        # Seed ZsDic.pack.zs from existing sparse Longshot romfs/ if already present on disk
        cache_zsdic = os.path.join(cache_dir, "Pack", "ZsDic.pack.zs")
        ex_zsdic = os.path.join(ex_abs, "Pack", "ZsDic.pack.zs") if ex_abs else ""
        if not os.path.isfile(cache_zsdic) and ex_zsdic and os.path.isfile(ex_zsdic):
            try:
                os.makedirs(os.path.dirname(cache_zsdic), exist_ok=True)
                shutil.copy2(ex_zsdic, cache_zsdic)
            except OSError:
                pass

        missing = [
            rel for rel in wanted
            if (nup_rels is None or rel in nup_rels)
            and not os.path.isfile(os.path.join(cache_dir, *rel.split("/")))
        ]
        missing_set = set(missing)
        rstb_dir = os.path.join(cache_dir, "System", "Resource")
        need_rstb = not (
            os.path.isdir(rstb_dir)
            and any(
                fn.startswith("ResourceSizeTable") and fn.endswith(".rsizetable.zs")
                for fn in os.listdir(rstb_dir)
            )
        )

        extracted_any = False
        if missing or need_rstb:
            try:
                from oot_rando.formats.inspect_nup import Nup

                nup = Nup(nup_abs)
                try:
                    if need_rstb:
                        for key in list(nup.entries.keys()):
                            stripped = key.split("/", 1)[1] if "/" in key else key
                            if (
                                stripped.startswith("romfs/System/Resource/ResourceSizeTable")
                                and stripped.endswith(".rsizetable.zs")
                            ):
                                rel = stripped[len("romfs/") :]
                                if rel not in missing_set:
                                    missing_set.add(rel)
                                    missing.append(rel)
                    for rel in missing:
                        nup_key = f"romfs/{rel}"
                        try:
                            member_key = nup.latest(nup_key)
                        except KeyError:
                            continue
                        data = nup.read(member_key)
                        dst = os.path.join(cache_dir, *rel.split("/"))
                        os.makedirs(os.path.dirname(dst), exist_ok=True)
                        fd, tmp_p = tempfile.mkstemp(prefix=".nup_romfs_", suffix=".tmp", dir=os.path.dirname(dst))
                        try:
                            with os.fdopen(fd, "wb") as fh:
                                fh.write(data)
                            os.replace(tmp_p, dst)
                            extracted_any = True
                        except Exception:
                            try:
                                if os.path.exists(tmp_p):
                                    os.remove(tmp_p)
                            except OSError:
                                pass
                            raise
                finally:
                    try:
                        nup.stream.close()
                    except Exception:
                        pass
            except Exception:
                _LOG.debug("On-demand NUP romfs provisioning skipped/failed for %s", nup_abs, exc_info=True)

        if os.path.isfile(os.path.join(cache_dir, "Pack", "ZsDic.pack.zs")) and (not ex_has_base or extracted_any):
            self.romfs_dir = cache_dir
            return cache_dir
        return existing

    def get_codecs(self) -> Optional[CodecBundle]:
        if not self.is_configured:
            return None
        if self._codec_cache[0] != self.romfs_dir or self._codec_cache[1] is None:
            try:
                self._codec_cache = (self.romfs_dir, CodecBundle(self.romfs_dir))
            except Exception:
                _LOG.warning("Could not load ZsDic.pack.zs from %s", self.romfs_dir, exc_info=True)
                return None
        return self._codec_cache[1]

    def validate_paths(self) -> Tuple[bool, List[str]]:
        from oot_rando.path_safety import MOD_ROMFS_HEADROOM, SEED_ROMFS_HEADROOM, validate_path_headroom
        issues: List[str] = []
        if not self.romfs_dir or not os.path.isdir(self.romfs_dir):
            issues.append("Base game romfs/ folder is not set or does not exist.")
        elif not os.path.isfile(os.path.join(self.romfs_dir, "Pack", "ZsDic.pack.zs")):
            issues.append("Selected romfs/ folder is missing Pack/ZsDic.pack.zs.")
        if not self.sandbox_mode and not self.custom_out_dir and not self.live_mods_dir:
            issues.append("Live mods/ folder is not set.")
        if not self.workspace_dir:
            issues.append("Manager workspace folder is not set.")
        path_checks = []
        if self.sandbox_mode and self.workspace_dir:
            path_checks.append((self.sandbox_mods_dir, SEED_ROMFS_HEADROOM, "Test Mode mods folder", False))
        elif not self.sandbox_mode and self.custom_out_dir:
            path_checks.append((self.custom_out_dir, SEED_ROMFS_HEADROOM, "Custom output mods folder", True))
        elif not self.sandbox_mode and self.live_mods_dir:
            path_checks.append((self.live_mods_dir, SEED_ROMFS_HEADROOM, "Live mods folder", True))
        if self.workspace_dir:
            path_checks.append((self.staged_mods_dir, MOD_ROMFS_HEADROOM, "Workspace staged mods folder", False))
        if self.backup_dir:
            path_checks.append((self.backup_dir, MOD_ROMFS_HEADROOM, "User Mod Library folder", False))
        for p_val, headroom, lbl, win_classic in path_checks:
            try:
                validate_path_headroom(p_val, max_relative_len=headroom, label=lbl, enforce_win_classic=win_classic)
            except ValueError as exc:
                issues.append(str(exc))
        return (len(issues) == 0), issues

    def load_settings(self) -> None:
        if not os.path.isfile(self.settings_path):
            self.sync_from_randomizer(persist=False)
            return
        try:
            with open(self.settings_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                return
            self.saved_state = data
            self.romfs_dir = str(data.get("romfs_dir", "") or "")
            self.nup_path = str(data.get("nup_path", "") or "")
            self.live_mods_dir = str(data.get("live_mods_dir", "") or "")
            self.backup_dir = str(data.get("backup_dir", "") or "")
            self.uninstalled_seeds_dir = str(data.get("uninstalled_seeds_dir", "") or "")
            self.longshot_binary = str(data.get("longshot_binary", "") or "")
            self.custom_out_dir = str(data.get("custom_out_dir", "") or "")
            ws = str(data.get("workspace_dir", "") or "")
            self.workspace_dir = ws if ws else default_workspace_dir()
            raw_theme = str(data.get("ui_theme", "") or "").strip().lower()
            self.ui_theme = raw_theme if raw_theme in ("mozencaz", "araragi") else ""
            if "sandbox_mode" in data:
                self.sandbox_mode = bool(data.get("sandbox_mode"))
            if "full_standalone_pack" in data:
                self.full_standalone_pack = bool(data.get("full_standalone_pack"))
            pend_mig = data.get("pending_migration_notices")
            if isinstance(pend_mig, list):
                for item in pend_mig:
                    if isinstance(item, str) and item and item not in self.migration_notices:
                        self.migration_notices.append(item)
            pend_reloc = data.get("pending_longshot_relocation")
            handled_relocs = set(data.get("handled_longshot_relocations") or []) if isinstance(data.get("handled_longshot_relocations"), list) else set()
            if isinstance(pend_reloc, dict):
                rkey = str(pend_reloc.get("key") or "")
                old_mods_p = str(pend_reloc.get("old_mods") or "")
                new_mods_p = str(pend_reloc.get("new_mods") or "")
                rem_mods = [
                    m for m in (pend_reloc.get("standalone_mods") or [])
                    if isinstance(m, str)
                    and old_mods_p
                    and os.path.isdir(os.path.join(old_mods_p, m, "romfs"))
                    and (not new_mods_p or not os.path.exists(os.path.join(new_mods_p, m)))
                ]
                old_lib_p = str(pend_reloc.get("old_library") or "")
                new_lib_p = str(pend_reloc.get("new_library") or "")
                keep_lib = bool(old_lib_p and os.path.isdir(old_lib_p) and (not new_lib_p or not os.path.exists(new_lib_p)))
                if rkey and rkey not in handled_relocs and (rem_mods or keep_lib):
                    restored = dict(pend_reloc)
                    restored["standalone_mods"] = rem_mods
                    restored["old_library"] = old_lib_p if keep_lib else ""
                    restored["new_library"] = new_lib_p if keep_lib else ""
                    self.longshot_relocation_info = restored
        except Exception:
            self.saved_state = {}
        self._migrate_legacy_folders()
        self.sync_from_randomizer(persist=False)

    @staticmethod
    def _rewrite_path_prefix(value, old_prefix: str, new_prefix: str):
        """Recursively rewrite saved path strings that begin with ``old_prefix`` to ``new_prefix``."""
        old_abs = os.path.abspath(os.path.expanduser(old_prefix))
        new_abs = os.path.abspath(os.path.expanduser(new_prefix))
        old_norm = os.path.normcase(old_abs)
        if isinstance(value, str) and value:
            cand = os.path.abspath(os.path.expanduser(value))
            cand_norm = os.path.normcase(cand)
            if cand_norm == old_norm:
                return new_abs
            if cand_norm.startswith(old_norm + os.sep):
                return new_abs + cand[len(old_abs):]
            return value
        if isinstance(value, list):
            return [AppConfig._rewrite_path_prefix(v, old_prefix, new_prefix) for v in value]
        if isinstance(value, dict):
            return {k: AppConfig._rewrite_path_prefix(v, old_prefix, new_prefix) for k, v in value.items()}
        return value

    def _migrate_legacy_folders(self) -> None:
        """Gracefully rename legacy ootmodman / mods_backup folders and update saved references."""
        migrated_pairs: List[Tuple[str, str, str]] = []

        if self.workspace_dir:
            ws_abs = os.path.abspath(os.path.expanduser(self.workspace_dir))
            if os.path.basename(ws_abs).lower() == "ootmodman":
                new_ws = os.path.join(os.path.dirname(ws_abs), "midnas_devotion")
                if os.path.isdir(ws_abs) and not os.path.isdir(new_ws):
                    try:
                        shutil.move(ws_abs, new_ws)
                        migrated_pairs.append(("Midna's Devotion Workspace", ws_abs, new_ws))
                        self.workspace_dir = new_ws
                    except Exception:
                        _LOG.debug("Could not migrate legacy workspace %s -> %s", ws_abs, new_ws, exc_info=True)
                elif os.path.isdir(new_ws) and not os.path.isdir(ws_abs):
                    self.workspace_dir = new_ws
                    migrated_pairs.append(("Midna's Devotion Workspace", ws_abs, new_ws))

        if self.backup_dir:
            bk_abs = os.path.abspath(os.path.expanduser(self.backup_dir))
            if os.path.basename(bk_abs).lower() == "mods_backup":
                new_bk = os.path.join(os.path.dirname(bk_abs), "UserModLibrary")
                if os.path.isdir(bk_abs) and not os.path.isdir(new_bk):
                    try:
                        shutil.move(bk_abs, new_bk)
                        migrated_pairs.append(("User Mod Library", bk_abs, new_bk))
                        self.backup_dir = new_bk
                    except Exception:
                        _LOG.debug("Could not migrate legacy library %s -> %s", bk_abs, new_bk, exc_info=True)
                elif os.path.isdir(new_bk) and not os.path.isdir(bk_abs):
                    self.backup_dir = new_bk
                    migrated_pairs.append(("User Mod Library", bk_abs, new_bk))

        if not migrated_pairs:
            return

        for label, old_p, new_p in migrated_pairs:
            msg = f"{label}: {old_p}  →  {new_p}"
            if msg not in self.migration_notices:
                self.migration_notices.append(msg)
            self.saved_state = self._rewrite_path_prefix(self.saved_state, old_p, new_p)
            if self.uninstalled_seeds_dir:
                self.uninstalled_seeds_dir = self._rewrite_path_prefix(self.uninstalled_seeds_dir, old_p, new_p)
        try:
            self.save_settings()
        except Exception:
            _LOG.debug("Could not persist migrated settings to %s", self.settings_path, exc_info=True)

    def sync_from_randomizer(self, mods_dir: Optional[str] = None, *, persist: bool = False) -> bool:
        """Prioritize the main randomizer's Setup mods/port paths over Midna's local settings."""
        rstate = read_randomizer_state()
        if mods_dir is None:
            rando_mods = str(rstate.get("mods_dir") or "").strip()
        else:
            rando_mods = str(mods_dir or "").strip()

        self.rando_synced_keys = set()
        changed = False
        rando_nup = str(rstate.get("game_file") or rstate.get("nup") or "").strip()
        if rando_nup:
            abs_nup = os.path.abspath(os.path.expanduser(rando_nup))
            if os.path.isfile(abs_nup):
                if self.nup_path != abs_nup:
                    self.nup_path = abs_nup
                    changed = True
                self.rando_synced_keys.add("nup_path")

        if not rando_mods:
            if persist and changed:
                self.save_settings()
            return changed

        abs_mods = os.path.abspath(os.path.expanduser(rando_mods))
        prev_mods = os.path.abspath(os.path.expanduser(self.live_mods_dir)) if self.live_mods_dir else ""
        prev_port = os.path.dirname(prev_mods) if prev_mods and os.path.basename(prev_mods).lower() == "mods" else ""
        new_port = os.path.dirname(abs_mods) if abs_mods and os.path.basename(abs_mods).lower() == "mods" else ""

        if abs_mods and self.live_mods_dir != abs_mods:
            self.live_mods_dir = abs_mods
            changed = True
        self.rando_synced_keys.add("live_mods_dir")

        detected = auto_detect_from_folder(abs_mods)

        det_romfs = detected.get("romfs_dir") or ""
        if det_romfs and os.path.isfile(os.path.join(det_romfs, "Pack", "ZsDic.pack.zs")):
            if self.romfs_dir != det_romfs:
                self.romfs_dir = det_romfs
                changed = True
            self.rando_synced_keys.add("romfs_dir")

        det_bin = detected.get("longshot_binary") or ""
        if det_bin and os.path.isfile(det_bin):
            if self.longshot_binary != det_bin:
                self.longshot_binary = det_bin
                changed = True
            self.rando_synced_keys.add("longshot_binary")

        # Update UserModLibrary when blank/missing OR when switching Longshot port versions.
        det_bkp = detected.get("backup_dir") or ""
        bkp_in_prev_port = bool(prev_port and self.backup_dir and _is_within_dir(prev_port, self.backup_dir))
        if not bkp_in_prev_port and self.backup_dir and new_port:
            try:
                from oot_rando.pc_port import longshot_layout_root
                new_lay = longshot_layout_root(new_port)
                bkp_lay = longshot_layout_root(self.backup_dir)
                if new_lay and bkp_lay and new_lay[0].resolve() == bkp_lay[0].resolve():
                    bkp_in_prev_port = True
            except Exception:
                pass
        if det_bkp and (not self.backup_dir or not os.path.isdir(self.backup_dir) or bkp_in_prev_port):
            if os.path.isdir(det_bkp) and self.backup_dir != det_bkp:
                self.backup_dir = det_bkp
                changed = True

        det_seeds = detected.get("uninstalled_seeds_dir") or ""
        if det_seeds and not self.uninstalled_seeds_dir and os.path.isdir(det_seeds):
            self.uninstalled_seeds_dir = det_seeds
            changed = True

        # Rewrite saved mod paths from old port folder to new port folder when target exists,
        # and detect any standalone mods / UserModLibrary left in the previous Longshot version folder.
        if prev_port and new_port and os.path.normcase(prev_port) != os.path.normcase(new_port):
            rewritten = self._rewrite_path_prefix(self.saved_state, prev_port, new_port)
            if rewritten != self.saved_state:
                self.saved_state = rewritten
                changed = True
            same_root = False
            try:
                from oot_rando.pc_port import longshot_layout_root
                prev_lay = longshot_layout_root(prev_port)
                new_lay = longshot_layout_root(new_port)
                if prev_lay is not None and new_lay is not None and prev_lay[0].resolve() == new_lay[0].resolve():
                    same_root = True
                else:
                    prev_parent = Path(prev_port).resolve().parent
                    new_parent = Path(new_port).resolve().parent
                    if prev_parent == new_parent and prev_parent != prev_parent.parent:
                        same_root = True
            except Exception:
                same_root = False
            reloc_key = os.path.normcase(prev_port) + "->" + os.path.normcase(new_port)
            handled_relocs = self.saved_state.get("handled_longshot_relocations")
            handled_set = set(handled_relocs) if isinstance(handled_relocs, list) else set()
            if same_root and reloc_key not in handled_set and os.path.isdir(prev_port):
                leftover_mods: List[str] = []
                if prev_mods and os.path.isdir(prev_mods):
                    for entry in sorted(os.listdir(prev_mods)):
                        if entry in MANAGED_MOD_NAMES or entry == "OoT_QoL" or entry.startswith("OoT_Randomizer_") or entry.startswith("."):
                            continue
                        old_m = os.path.join(prev_mods, entry)
                        new_m = os.path.join(abs_mods, entry)
                        if os.path.isdir(os.path.join(old_m, "romfs")) and not os.path.exists(new_m):
                            leftover_mods.append(entry)
                old_lib = os.path.join(prev_port, "UserModLibrary")
                new_lib = os.path.join(new_port, "UserModLibrary")
                has_old_lib = False
                if os.path.isdir(old_lib) and not os.path.isdir(new_lib):
                    with os.scandir(old_lib) as scan_it:
                        has_old_lib = any(True for _ in scan_it)
                if leftover_mods or has_old_lib:
                    self.longshot_relocation_info = {
                        "key": reloc_key,
                        "old_port": prev_port,
                        "new_port": new_port,
                        "old_mods": prev_mods,
                        "new_mods": abs_mods,
                        "standalone_mods": leftover_mods,
                        "old_library": old_lib if has_old_lib else "",
                        "new_library": new_lib if has_old_lib else "",
                    }
                    self.saved_state["pending_longshot_relocation"] = dict(self.longshot_relocation_info)
                    changed = True

        if persist and changed:
            self.save_settings()
        return changed

    def list_presets(self) -> Dict[str, Dict]:
        raw = self.saved_state.get("mod_presets")
        if not isinstance(raw, dict):
            return {}
        return {str(k): dict(v) for k, v in raw.items() if isinstance(v, dict)}

    def get_preset(self, name: str) -> Optional[Dict]:
        return self.list_presets().get(str(name))

    def save_preset(self, name: str, preset_data: Dict) -> None:
        key = str(name).strip()
        if not key or len(key) > 80:
            raise ValueError("Preset name must be 1–80 characters.")
        presets = self.list_presets()
        presets[key] = dict(preset_data)
        self.save_settings({"mod_presets": presets})

    def rename_preset(self, old_name: str, new_name: str) -> None:
        old_k = str(old_name).strip()
        new_k = str(new_name).strip()
        if not new_k or len(new_k) > 80:
            raise ValueError("Preset name must be 1–80 characters.")
        presets = self.list_presets()
        if old_k not in presets:
            raise KeyError(f"Loadout '{old_k}' not found.")
        if old_k == new_k:
            return
        payload = presets.pop(old_k)
        presets[new_k] = payload
        updates: Dict = {"mod_presets": presets}
        if self.saved_state.get("active_preset_name") == old_k:
            updates["active_preset_name"] = new_k
        self.save_settings(updates)

    def delete_preset(self, name: str) -> bool:
        key = str(name).strip()
        presets = self.list_presets()
        if key not in presets:
            return False
        del presets[key]
        self.save_settings({"mod_presets": presets})
        return True

    def list_out_folder_presets(self) -> Dict[str, Dict]:
        raw = self.saved_state.get("out_folder_presets")
        if not isinstance(raw, dict):
            return {}
        return {str(k): dict(v) for k, v in raw.items() if isinstance(v, dict)}

    def get_out_folder_preset(self, name: str) -> Optional[Dict]:
        return self.list_out_folder_presets().get(str(name).strip())

    def capture_out_folder_preset(self) -> Dict:
        return {
            "mode": self.active_out_mode,
            "target_mods_dir": self.target_mods_dir,
            "custom_out_dir": self.custom_out_dir,
            "live_mods_dir": self.live_mods_dir,
            "romfs_dir": self.romfs_dir,
            "backup_dir": self.backup_dir,
            "uninstalled_seeds_dir": self.uninstalled_seeds_dir,
            "longshot_binary": self.longshot_binary,
            "workspace_dir": self.workspace_dir,
        }

    def save_out_folder_preset(self, name: str, preset_data: Optional[Dict] = None) -> None:
        key = str(name).strip()
        if not key or len(key) > 80:
            raise ValueError("Out Folder Loadout name must be 1–80 characters.")
        presets = self.list_out_folder_presets()
        presets[key] = dict(preset_data if preset_data is not None else self.capture_out_folder_preset())
        self.save_settings({"out_folder_presets": presets, "active_out_preset_name": key})

    def rename_out_folder_preset(self, old_name: str, new_name: str) -> None:
        old_k = str(old_name).strip()
        new_k = str(new_name).strip()
        if not new_k or len(new_k) > 80:
            raise ValueError("Out Folder Loadout name must be 1–80 characters.")
        presets = self.list_out_folder_presets()
        if old_k not in presets:
            raise KeyError(f"Out Folder Loadout '{old_k}' not found.")
        if old_k == new_k:
            return
        presets[new_k] = presets.pop(old_k)
        updates: Dict = {"out_folder_presets": presets}
        if self.saved_state.get("active_out_preset_name") == old_k:
            updates["active_out_preset_name"] = new_k
        self.save_settings(updates)

    def delete_out_folder_preset(self, name: str) -> bool:
        key = str(name).strip()
        presets = self.list_out_folder_presets()
        if key not in presets:
            return False
        del presets[key]
        updates: Dict = {"out_folder_presets": presets}
        if self.saved_state.get("active_out_preset_name") == key:
            updates["active_out_preset_name"] = ""
        self.save_settings(updates)
        return True

    def apply_out_folder_preset(self, name: str) -> Optional[Dict]:
        key = str(name).strip()
        preset = self.get_out_folder_preset(key)
        if not preset:
            return None
        embedded = bool(getattr(self, "embedded_in_randomizer", False))
        synced = set(getattr(self, "rando_synced_keys", set()))
        mode = str(preset.get("mode") or "live").strip().lower()
        if mode == "sandbox":
            self.sandbox_mode = True
            self.custom_out_dir = ""
        elif mode == "custom":
            self.sandbox_mode = False
            cdir = str(preset.get("custom_out_dir") or preset.get("target_mods_dir") or "").strip()
            self.custom_out_dir = os.path.abspath(os.path.expanduser(cdir)) if cdir else ""
        else:
            self.sandbox_mode = False
            saved_live = str(preset.get("live_mods_dir") or preset.get("target_mods_dir") or "").strip()
            if embedded and saved_live and self.live_mods_dir and _norm_path_key(saved_live) != _norm_path_key(self.live_mods_dir):
                self.custom_out_dir = os.path.abspath(os.path.expanduser(saved_live))
            else:
                self.custom_out_dir = ""
                if not embedded and saved_live:
                    self.live_mods_dir = os.path.abspath(os.path.expanduser(saved_live))
        for field_key in ("backup_dir", "uninstalled_seeds_dir", "workspace_dir", "romfs_dir", "longshot_binary"):
            if embedded and field_key in synced:
                continue
            val = str(preset.get(field_key) or "").strip()
            if val:
                setattr(self, field_key, os.path.abspath(os.path.expanduser(val)))
        self.save_settings({"active_out_preset_name": key})
        return preset

    def acknowledge_migration_notices(self) -> None:
        self.migration_notices.clear()
        if "pending_migration_notices" in self.saved_state:
            self.saved_state.pop("pending_migration_notices", None)
            try:
                self.save_settings()
            except OSError:
                pass

    def acknowledge_relocation_notice(self, reloc_key: str = "") -> None:
        handled = list(self.saved_state.get("handled_longshot_relocations") or [])
        if reloc_key and reloc_key not in handled:
            handled.append(reloc_key)
        self.longshot_relocation_info = None
        self.saved_state.pop("pending_longshot_relocation", None)
        try:
            self.save_settings({"handled_longshot_relocations": handled})
        except OSError:
            pass

    @staticmethod
    def _classify_asset_kind(rel_path: str) -> str:
        low = rel_path.replace(chr(92), "/").lower()
        if low.startswith("rsdb/") and low.endswith(RSDB_EXTS):
            return "Game Database (RSDB)"
        if low.startswith("elink2/") and low.endswith((".belnk.zs", ".belnk")):
            return "Effect Table (ELink2)"
        if low.endswith((".bfres.zs", ".bfres")):
            return "Model / Scene (.bfres)"
        if low.endswith((".blarc.zs", ".blarc")):
            return "UI Layout (.blarc)"
        if low.endswith((".bntx.zs", ".bntx")):
            return "Texture (.bntx)"
        if low.endswith((".bars.zs", ".bars")):
            return "Audio Table (.bars)"
        if low.startswith("pack/actor/") and low.endswith(ACTOR_PACK_EXTS):
            return "Actor Pack (.pack)"
        if _is_mergeable_pack_rel(low):
            return "System Pack (.pack)"
        if "message" in low or "mals" in low or low.endswith((".msbt", ".msbt.zs")):
            return "Message / Mals"
        if (
            "restbl" in low
            or "resourcesizetable" in low
            or low.endswith((".rstbl", ".rstbl.zs", ".rsizetable", ".rsizetable.zs"))
        ):
            return "Resource Table (RESTBL)"
        return "Other Asset"

    def build_overlap_breakdown(
        self,
        enabled_mods: List[StandaloneMod],
        *,
        char_path: Optional[str] = None,
        rando_path: Optional[str] = None,
    ) -> List[Dict]:
        overlaps, auto_merged = self.classify_overlaps(
            enabled_mods,
            char_path=char_path,
            rando_path=rando_path,
        )
        priority_rank = {m.name: idx + 10 for idx, m in enumerate(enabled_mods)}
        rows: List[Dict] = []

        def pick_winner(owners: List[str]) -> str:
            if not owners:
                return ""
            best = owners[-1]
            best_rank = -1
            for o in owners:
                r = priority_rank.get(o, 0)
                if r >= best_rank:
                    best_rank = r
                    best = o
            return best

        for rel, owners in overlaps.items():
            rows.append({
                "path": rel,
                "category": self._classify_asset_kind(rel),
                "status": "Conflict",
                "owners": list(owners),
                "winner": pick_winner(owners),
                "detail": "Last in load order overwrites earlier mod(s).",
            })
        for rel, payload in auto_merged.items():
            owners, reasons = payload
            rows.append({
                "path": rel,
                "category": self._classify_asset_kind(rel),
                "status": "Auto-Merged",
                "owners": list(owners),
                "winner": "Auto-Merged",
                "detail": "; ".join(reasons) if reasons else "Compatible layers merged automatically.",
            })
        rows.sort(key=lambda r: (0 if r["status"] == "Conflict" else 1, r["category"], r["path"].lower()))
        return rows

    def save_settings(self, state_updates: Optional[Dict] = None) -> None:
        """Atomically persist configuration and UI state to ``settings.json``."""
        if state_updates:
            self.saved_state.update(state_updates)
        self.saved_state["romfs_dir"] = self.romfs_dir
        if self.nup_path:
            self.saved_state["nup_path"] = self.nup_path
        self.saved_state["live_mods_dir"] = self.live_mods_dir
        self.saved_state["backup_dir"] = self.backup_dir
        self.saved_state["uninstalled_seeds_dir"] = self.uninstalled_seeds_dir
        self.saved_state["longshot_binary"] = self.longshot_binary
        self.saved_state["custom_out_dir"] = self.custom_out_dir
        self.saved_state["workspace_dir"] = self.workspace_dir
        self.saved_state["sandbox_mode"] = bool(self.sandbox_mode)
        self.saved_state["full_standalone_pack"] = bool(self.full_standalone_pack)
        if self.migration_notices:
            self.saved_state["pending_migration_notices"] = list(self.migration_notices)
        if self.ui_theme in ("mozencaz", "araragi"):
            self.saved_state["ui_theme"] = self.ui_theme
        settings_dir = os.path.dirname(os.path.abspath(self.settings_path))
        os.makedirs(settings_dir, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(prefix=".settings_", suffix=".tmp", dir=settings_dir)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(self.saved_state, f, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_path, self.settings_path)
        except Exception:
            try:
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)
            except OSError:
                pass
            raise

    # --- Character Slot Discovery & Management ---
    def _custom_core_map(self) -> Dict[str, List[str]]:
        raw = self.saved_state.get("custom_core_paths")
        if not isinstance(raw, dict):
            return {"character": []}
        vals = raw.get("character", [])
        return {"character": [str(p) for p in vals if isinstance(p, str)] if isinstance(vals, list) else []}

    def auto_unpack_external_archives(
        self,
        extra_dirs: Iterable[Tuple[str, str]] = (),
    ) -> List[str]:
        """Auto-extract single-variant mod archives dropped manually into library/mods folders."""
        if getattr(self, "_unpacking_archives", False):
            return []
        if not (self.romfs_dir or self.live_mods_dir or extra_dirs):
            return []
        self._unpacking_archives = True
        unpacked: List[str] = []
        try:
            from oot_rando.midnas_devotion.core.preflight import (
                ArchiveHandle,
                install_archive_to_dir,
                is_character_archive_variant,
                is_supported_archive_path,
                list_archive_variants,
                sanitize_mod_name,
                strip_archive_ext,
            )

            raw_seen = self.saved_state.get("auto_unpacked_archives")
            seen_sigs: Dict[str, str] = (
                {str(k): str(v) for k, v in raw_seen.items() if isinstance(k, str) and isinstance(v, str)}
                if isinstance(raw_seen, dict)
                else {}
            )
            mem_seen: Dict[str, str] = getattr(self, "_mem_archive_sigs", {})
            seen_sigs.update(mem_seen)

            scan_targets: List[Tuple[str, str]] = []
            seen_dirs: set[str] = set()
            for raw_dir, kind in [
                *list(extra_dirs),
                (self.backup_dir, "library"),
                (self.live_mods_dir, "live"),
                (self.staged_mods_dir, "staged"),
            ]:
                if not raw_dir:
                    continue
                abs_dir = os.path.abspath(os.path.expanduser(raw_dir))
                if not os.path.isdir(abs_dir):
                    continue
                dk = _norm_path_key(abs_dir)
                if dk not in seen_dirs:
                    seen_dirs.add(dk)
                    scan_targets.append((abs_dir, kind))

            dirty = False
            for scan_dir, kind in scan_targets:
                try:
                    entries = sorted(os.listdir(scan_dir))
                except OSError:
                    continue
                for entry in entries:
                    if entry.startswith("."):
                        continue
                    full_p = os.path.join(scan_dir, entry)
                    if not os.path.isfile(full_p) or not is_supported_archive_path(full_p):
                        continue
                    try:
                        st = os.stat(full_p)
                    except OSError:
                        continue
                    if st.st_size <= 0:
                        continue
                    norm_k = _norm_path_key(full_p)
                    sig = f"{st.st_size}:{st.st_mtime_ns}"
                    if seen_sigs.get(norm_k) == sig:
                        continue

                    try:
                        with ArchiveHandle(full_p) as arc:
                            variants, exefs_hits = list_archive_variants(arc)
                            if exefs_hits or len(variants) != 1:
                                seen_sigs[norm_k] = sig
                                dirty = True
                                continue
                            v_prefix = variants[0]
                            raw_label = v_prefix.split("/")[-1] if v_prefix else strip_archive_ext(entry)
                            mod_name = sanitize_mod_name(raw_label)
                            if kind == "character_dir":
                                dest_parent = scan_dir
                            elif kind == "library":
                                dest_parent = scan_dir
                            elif is_character_archive_variant(arc, v_prefix) and self.workspace_dir:
                                dest_parent = self.core_slot_dir("character")
                            else:
                                dest_parent = scan_dir

                            os.makedirs(dest_parent, exist_ok=True)
                            dst_mod_dir = os.path.join(dest_parent, mod_name)
                            if not os.path.exists(dst_mod_dir):
                                install_archive_to_dir(arc, v_prefix, mod_name, dest_parent)
                                unpacked.append(mod_name)
                    except Exception:
                        _LOG.debug("Skipping auto-unpack for %s", full_p, exc_info=True)
                        seen_sigs[norm_k] = sig
                        dirty = True
                        continue

                    if kind == "live" and self.backup_dir:
                        bkp_abs = os.path.abspath(os.path.expanduser(self.backup_dir))
                        if _norm_path_key(bkp_abs) != _norm_path_key(scan_dir):
                            try:
                                os.makedirs(bkp_abs, exist_ok=True)
                                bkp_arc = os.path.join(bkp_abs, entry)
                                if not os.path.exists(bkp_arc):
                                    shutil.move(full_p, bkp_arc)
                                    try:
                                        bst = os.stat(bkp_arc)
                                        seen_sigs[_norm_path_key(bkp_arc)] = f"{bst.st_size}:{bst.st_mtime_ns}"
                                    except OSError:
                                        pass
                            except OSError:
                                pass

                    seen_sigs[norm_k] = sig
                    dirty = True

            self._mem_archive_sigs = dict(seen_sigs)
            if dirty:
                self.saved_state["auto_unpacked_archives"] = seen_sigs
                if os.path.isfile(self.settings_path) or self.romfs_dir:
                    try:
                        self.save_settings({"auto_unpacked_archives": seen_sigs})
                    except OSError:
                        pass
        finally:
            self._unpacking_archives = False
        return unpacked

    def find_core_mods(self, slot: str = "character") -> List[CoreModEntry]:
        """Lists all available Playable Character mods."""
        self.auto_unpack_external_archives()
        entries: List[CoreModEntry] = []
        seen_paths: set[str] = set()

        def add_entry(path: str, source_label: str, display_name: Optional[str] = None) -> None:
            resolved = _resolve_scanned_mod_dir(path)
            if not resolved:
                return
            norm_k = os.path.normcase(resolved)
            if norm_k in seen_paths:
                return
            seen_paths.add(norm_k)
            entries.append(
                CoreModEntry(
                    name=display_name or os.path.basename(resolved),
                    path=resolved,
                    slot=slot,
                    source_label=source_label,
                )
            )

        if self.backup_dir and os.path.isdir(self.backup_dir):
            for entry in sorted(os.listdir(self.backup_dir)):
                if _is_reserved_mod_entry(entry):
                    continue
                resolved = _resolve_scanned_mod_dir(os.path.join(self.backup_dir, entry))
                if resolved and _is_character_mod_dir(resolved):
                    add_entry(resolved, "Library", display_name=entry)

        slot_dir = self.core_slot_dir(slot)
        if os.path.isdir(slot_dir):
            for entry in sorted(os.listdir(slot_dir)):
                if _is_reserved_mod_entry(entry):
                    continue
                resolved = _resolve_scanned_mod_dir(os.path.join(slot_dir, entry))
                if resolved:
                    add_entry(resolved, "Imported", display_name=entry)

        if self.live_mods_dir and os.path.isdir(self.live_mods_dir):
            for entry in sorted(os.listdir(self.live_mods_dir)):
                if _is_reserved_mod_entry(entry):
                    continue
                resolved = _resolve_scanned_mod_dir(os.path.join(self.live_mods_dir, entry))
                if resolved and _is_character_mod_dir(resolved):
                    add_entry(resolved, "Mods Folder", display_name=entry)

        for custom_p in self._custom_core_map().get(slot, []):
            resolved = _resolve_scanned_mod_dir(custom_p)
            if resolved:
                add_entry(resolved, "Custom")

        entries.sort(key=lambda e: e.display_label.lower())
        return entries

    def link_custom_core_mod(self, slot: str, folder_path: str) -> CoreModEntry:
        p = resolve_mod_folder_input(folder_path, kind_label="mod")
        cmap = self._custom_core_map()
        existing_keys = {_norm_path_key(x) for x in cmap[slot]}
        if _norm_path_key(p) not in existing_keys:
            cmap[slot].append(p)
            self.save_settings({"custom_core_paths": cmap})
        return CoreModEntry(name=os.path.basename(p), path=p, slot=slot, source_label="Custom")

    def remove_core_mod(self, entry: CoreModEntry) -> None:
        """Unlink a custom character mod or delete an imported workspace character mod."""
        if entry.source_label == "Library":
            raise RuntimeError(
                f"'{entry.name}' comes from your User Mod Library (UserModLibrary/) and is protected from deletion here."
            )
        if entry.source_label == "Custom":
            cmap = self._custom_core_map()
            target_key = _norm_path_key(entry.path)
            cmap[entry.slot] = [p for p in cmap[entry.slot] if _norm_path_key(p) != target_key]
            self.save_settings({"custom_core_paths": cmap})
            return
        if entry.source_label == "Imported":
            slot_root = os.path.abspath(self.core_slot_dir(entry.slot))
            target = os.path.abspath(entry.path)
            # Guard against cross-drive ValueError on Windows and prevent deleting outside core_slot_dir.
            if _is_within_dir(slot_root, target) and _norm_path_key(target) != _norm_path_key(slot_root) and os.path.isdir(target):
                shutil.rmtree(target)

    # --- Step 2 Visual Mod Library Picker + Linked Mods for the Right-Hand List ---
    def find_library_visual_mods(self) -> List[CoreModEntry]:
        """List non-character visual/UI/model mods available in ``UserModLibrary``."""
        self.auto_unpack_external_archives()
        entries: List[CoreModEntry] = []
        if not self.backup_dir or not os.path.isdir(self.backup_dir):
            return entries
        for entry in sorted(os.listdir(self.backup_dir)):
            if _is_reserved_mod_entry(entry):
                continue
            resolved = _resolve_scanned_mod_dir(os.path.join(self.backup_dir, entry))
            if not resolved:
                continue
            if _is_character_mod_dir(resolved):
                continue
            entries.append(CoreModEntry(name=entry, path=resolved, slot="visual", source_label="Library"))
        entries.sort(key=lambda e: e.name.lower())
        return entries

    def _migrate_legacy_visual_mods(self) -> List[str]:
        """One-time migration so previously enabled Classic_UI / Malon_N64 / custom UI/NPC slots appear in the right list."""
        if "added_list_mod_paths" in self.saved_state:
            raw = self.saved_state.get("added_list_mod_paths")
            return [str(p) for p in raw if isinstance(p, str)] if isinstance(raw, list) else []

        migrated: List[str] = []
        auto_enable_names: List[str] = []
        st = self.saved_state

        def maybe_add(path: Optional[str], enable: bool = True) -> None:
            if not path:
                return
            abs_p = os.path.abspath(path)
            if os.path.isdir(os.path.join(abs_p, "romfs")) and abs_p not in migrated:
                migrated.append(abs_p)
                if enable:
                    auto_enable_names.append(os.path.basename(abs_p))

        if "selected_ui_path" in st:
            maybe_add(st.get("selected_ui_path"), enable=True)

        if "selected_npc_path" in st:
            maybe_add(st.get("selected_npc_path"), enable=True)

        # Also preserve any previously linked custom UI/NPC paths or imported workspace core_mods
        raw_core = st.get("custom_core_paths")
        if isinstance(raw_core, dict):
            for old_slot in ("ui", "npc"):
                for p in raw_core.get(old_slot, []) or []:
                    if isinstance(p, str):
                        maybe_add(p, enable=False)

        for old_slot in ("ui", "npc"):
            sdir = self.core_slot_dir(old_slot)
            if os.path.isdir(sdir):
                for name in sorted(os.listdir(sdir)):
                    maybe_add(os.path.join(sdir, name), enable=False)

        updates: Dict = {"added_list_mod_paths": migrated}
        saved_en = st.get("enabled_standalone")
        if isinstance(saved_en, list):
            merged_en = list(saved_en)
            for n in auto_enable_names:
                if n not in merged_en:
                    merged_en.append(n)
            updates["enabled_standalone"] = merged_en

        if self.romfs_dir or migrated:
            self.save_settings(updates)
        else:
            self.saved_state.update(updates)
        return migrated

    def add_mod_folder_to_list(self, folder_path: str) -> str:
        """Link any visual/UI/model mod folder (from ``UserModLibrary`` or elsewhere) into the right-hand list."""
        p = resolve_mod_folder_input(folder_path, kind_label="mod")
        paths = self._migrate_legacy_visual_mods()
        if _norm_path_key(p) not in {_norm_path_key(x) for x in paths}:
            paths.append(p)
            self.save_settings({"added_list_mod_paths": paths})
        return os.path.basename(p)

    def set_mod_order(self, ordered_names: List[str]) -> None:
        """Persist the user-defined priority order for the right-hand mod list."""
        self.save_settings({"mod_order": list(ordered_names)})

    def add_custom_seed_folder(self, folder_path: str) -> str:
        """Register an external randomizer seed folder containing ``romfs/``."""
        p = resolve_mod_folder_input(folder_path, kind_label="seed")
        raw = self.saved_state.get("custom_seed_paths")
        seeds = [str(x) for x in raw if isinstance(x, str)] if isinstance(raw, list) else []
        if _norm_path_key(p) not in {_norm_path_key(x) for x in seeds}:
            seeds.append(p)
            self.save_settings({"custom_seed_paths": seeds})
        return p

    @staticmethod
    def detect_skeleton_conflict(char_path: Optional[str], mod_path: Optional[str]) -> str:
        """Return a human-readable incompatibility reason when ``mod_path`` conflicts with ``char_path``'s swapped NPC skeleton/Havok physics, or ``""``."""
        if not char_path or not mod_path:
            return ""
        c_name = os.path.basename(char_path).lower()
        m_name = os.path.basename(mod_path).lower()
        mod_romfs = _locate_mod_romfs_dir(mod_path)
        char_actor_dir = os.path.join(_locate_mod_romfs_dir(char_path) or os.path.join(char_path, "romfs"), "Pack", "Actor")

        swapped_npc_tokens: List[str] = []
        if os.path.isdir(char_actor_dir):
            try:
                for fn in os.listdir(char_actor_dir):
                    low = fn.lower()
                    if low.startswith("npc_") and low.endswith(ACTOR_PACK_EXTS):
                        ext_len = len(".pack.zs") if low.endswith(".pack.zs") else len(".pack")
                        tok = low[len("npc_") : -ext_len]
                        if tok and tok not in ("link", "player"):
                            swapped_npc_tokens.append(tok)
            except OSError:
                pass

        is_malon_char = ("malon" in c_name) or any(t.startswith("malon") for t in swapped_npc_tokens)
        if is_malon_char:
            if "malon" in m_name and any(k in m_name for k in ("n64", "proportion", "skeleton", "havok")):
                return "Incompatible bone/Havok skeleton with Playable Malon"
            if mod_romfs and os.path.isdir(mod_romfs):
                for _root, _, files in os.walk(mod_romfs):
                    for fn in files:
                        low_fn = fn.lower()
                        if "malon_adult" in low_fn and low_fn.endswith((".bfres.zs", ".bfres")):
                            return "Incompatible Adult Malon model/skeleton with Playable Malon"

        skeleton_keywords = ("n64", "proportion", "skeleton", "havok")
        for tok in swapped_npc_tokens:
            base_tok = tok.split("_")[0]
            if base_tok and base_tok in m_name and any(k in m_name for k in skeleton_keywords):
                return f"Incompatible {base_tok.title()} skeleton/Havok physics with selected playable character"
        return ""

    @staticmethod
    def is_malon_skeleton_conflict(char_path: Optional[str], mod_path: Optional[str]) -> bool:
        """Detects incompatible Playable Character + swapped NPC skeleton/Havok conflicts (including Playable Malon)."""
        return bool(AppConfig.detect_skeleton_conflict(char_path, mod_path))

    @staticmethod
    def compute_merge_signature(
        *,
        char_path: Optional[str] = None,
        rando_path: Optional[str] = None,
        enabled_standalone_names: Sequence[str] = (),
        enabled_standalone: Optional[Sequence[StandaloneMod]] = None,
        vanilla_playthrough: bool = False,
        prefer_rando_logo: bool = False,
        auto_merge_bars: bool = True,
        seed_id: str = "",
        thin_overlay: bool = False,
        in_game_toasts: Optional[bool] = None,
    ) -> str:
        """Compute a deterministic SHA-256 signature of all inputs affecting Midna's build."""
        is_vanilla = bool(vanilla_playthrough) or not bool(rando_path)
        char_norm = _norm_path_key(char_path) if char_path else ""
        rando_norm = "" if is_vanilla else (_norm_path_key(rando_path) if rando_path else "")
        eff_seed_id = "" if is_vanilla else str(seed_id or "").strip()
        eff_patch_rev: Optional[int] = None
        eff_toasts: Optional[bool] = None if in_game_toasts is None else bool(in_game_toasts)
        if not is_vanilla and rando_path:
            mf = os.path.join(rando_path, "manifest.json")
            if os.path.isfile(mf):
                try:
                    with open(mf, "r", encoding="utf-8") as fh:
                        doc = json.load(fh)
                    if isinstance(doc, dict):
                        if not eff_seed_id:
                            eff_seed_id = str(doc.get("seed_id") or "").strip()
                        if doc.get("patch_revision") is not None:
                            eff_patch_rev = int(doc["patch_revision"])
                        if eff_toasts is None:
                            if isinstance(doc.get("skips"), dict):
                                eff_toasts = bool(doc["skips"].get("item_toasts"))
                            elif isinstance(doc.get("settings"), dict):
                                eff_toasts = doc["settings"].get("in_game_toasts", True) is not False
                except Exception:
                    pass
        raw_names: List[str] = list(enabled_standalone_names)
        if enabled_standalone is not None and not raw_names:
            raw_names = [m.name if hasattr(m, "name") else str(m) for m in enabled_standalone]
        ordered_clean: List[str] = []
        seen_names: set[str] = set()
        for raw_n in raw_names:
            clean_n = str(raw_n or "").strip()
            if clean_n and clean_n not in seen_names:
                seen_names.add(clean_n)
                ordered_clean.append(clean_n)
        payload: Dict[str, object] = {
            "schema": MIDNA_MERGE_SCHEMA_VERSION,
            "vanilla": is_vanilla,
            "seed_id": eff_seed_id,
            "rando_path": rando_norm,
            "char_path": char_norm,
            "enabled_standalone": ordered_clean,
            "prefer_rando_logo": bool(prefer_rando_logo),
            "auto_merge_bars": bool(auto_merge_bars),
        }
        if eff_patch_rev is not None:
            payload["patch_revision"] = eff_patch_rev
        if eff_toasts is not None:
            payload["in_game_toasts"] = eff_toasts
        if thin_overlay:
            payload["thin_overlay"] = True
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()

    def read_active_merge_meta(self) -> Optional[Dict]:
        """Read ``.midna_merge_meta.json`` from the active ``Merged_Zelda_Rando`` directory if present."""
        merged_dir = self._active_merged_dir()
        if not merged_dir:
            return None
        meta_p = os.path.join(merged_dir, MIDNA_MERGE_META_FILENAME)
        if not os.path.isfile(meta_p):
            return None
        try:
            with open(meta_p, "r", encoding="utf-8") as fh:
                doc = json.load(fh)
            return doc if isinstance(doc, dict) else None
        except Exception:
            return None

    def mod_merge_kind(self, mod: StandaloneMod) -> str:
        """
        Determines how a checked mod in the right-hand list should be integrated:
        - 'ui_merge': touches .blarc/.bntx or Mals/ (3-way merged into Merged_Zelda_Rando)
        - 'model_merge': ships RESTBL, is linked from Library/custom folder, or has oversized .bfres.zs
        - 'standalone': clean drop-in folder in mods/ (still participates in .bars auto-merging)
        """
        has_ui_or_mals = False
        has_actor_pack = False
        has_rstb = False
        has_bfres = False
        for rel in mod.rel_files:
            low = rel.replace("\\", "/").lower()
            if low.endswith(UI_MERGE_EXTS) or low.startswith("mals/"):
                has_ui_or_mals = True
            if (
                _is_mergeable_pack_rel(low)
                or (low.startswith("rsdb/") and low.endswith(RSDB_EXTS))
                or low == "elink2/elink2.product.110.belnk.zs"
            ):
                has_actor_pack = True
            if "resourcesizetable" in low:
                has_rstb = True
            if low.endswith(".bfres.zs"):
                has_bfres = True

        if has_ui_or_mals:
            return "ui_merge"
        if has_actor_pack:
            return "actor_merge"
        if has_rstb or mod.origin == "linked":
            return "model_merge"
        if has_bfres and self.romfs_dir:
            # Check if any .bfres.zs grew larger than vanilla (needs RESTBL headroom inside Merged_Zelda_Rando)
            for rel in mod.rel_files:
                if rel.lower().endswith(".bfres.zs"):
                    mod_p = os.path.join(mod.source_path, "romfs", rel)
                    van_p = os.path.join(self.romfs_dir, rel)
                    if os.path.isfile(mod_p) and os.path.isfile(van_p):
                        if os.path.getsize(mod_p) > int(os.path.getsize(van_p) * 1.15):
                            return "model_merge"
        return "standalone"

    def find_seeds(self) -> List[SeedInfo]:
        seeds: List[SeedInfo] = []
        rando_seeds_dir = ''
        rando_archive_dir = ''
        try:
            from oot_rando.paths import data_dir as _rando_data_dir, seeds_dir as _rando_seeds_dir
            rando_seeds_dir = str(_rando_seeds_dir())
            rando_archive_dir = str(_rando_data_dir() / 'seeds-uninstalled')
        except Exception:
            _LOG.debug("Could not query randomizer seed/archive paths", exc_info=True)
        sources = (
            (self.live_mods_dir, 'mods'),
            (rando_seeds_dir, 'randomizer seeds'),
            (rando_archive_dir, 'uninstalled'),
            (self.uninstalled_seeds_dir, 'uninstalled'),
            (self.backup_dir, 'backup'),
        )
        seen_paths = set()
        for root_dir, label in sources:
            if not root_dir or not os.path.isdir(root_dir):
                continue
            seed_globs = [
                *glob.glob(os.path.join(root_dir, 'OoT_Randomizer_*')),
                os.path.join(root_dir, 'ImpShot_Seed'),
                os.path.join(root_dir, 'impshot_seed'),
            ]
            for cand in seed_globs:
                if not os.path.isdir(cand):
                    continue
                abs_c = os.path.abspath(cand)
                norm_k = os.path.normcase(abs_c)
                if norm_k in seen_paths:
                    continue
                if os.path.isdir(os.path.join(cand, 'romfs')):
                    seen_paths.add(norm_k)
                    seeds.append(
                        SeedInfo(
                            name=os.path.basename(cand),
                            path=abs_c,
                            source_label=label,
                            mtime=os.path.getmtime(cand),
                        )
                    )

        raw_custom = self.saved_state.get('custom_seed_paths')
        if isinstance(raw_custom, list):
            for cand in raw_custom:
                if not isinstance(cand, str):
                    continue
                abs_c = os.path.abspath(cand)
                norm_k = os.path.normcase(abs_c)
                if norm_k not in seen_paths and os.path.isdir(os.path.join(abs_c, 'romfs')):
                    seen_paths.add(norm_k)
                    seeds.append(
                        SeedInfo(
                            name=os.path.basename(cand),
                            path=abs_c,
                            source_label='custom',
                            mtime=os.path.getmtime(abs_c),
                        )
                    )
        seeds.sort(key=lambda s: s.mtime, reverse=True)
        return seeds

    @staticmethod
    def _walk_romfs_rel(mod_dir: str) -> List[str]:
        """Return sorted POSIX ``/``-delimited paths of all files under ``mod_dir/romfs``."""
        romfs = _locate_mod_romfs_dir(mod_dir) or os.path.join(mod_dir, "romfs")
        rels: List[str] = []
        if not os.path.isdir(romfs):
            return rels
        for root, _, files in os.walk(romfs):
            for fn in files:
                # Always normalize to forward slashes so RESTBL keys and archive overlap checks match on Windows.
                rels.append(os.path.relpath(os.path.join(root, fn), romfs).replace("\\", "/"))
        rels.sort()
        return rels

    def _walk_bars_backup_rel(self, mod_name: str) -> List[str]:
        """Return POSIX ``/``-delimited paths of stashed original ``.bars`` files for ``mod_name``."""
        bdir = os.path.join(self.bars_originals_dir, mod_name)
        if not os.path.isdir(bdir):
            return []
        rels: List[str] = []
        for root, _, files in os.walk(bdir):
            for fn in files:
                rels.append(os.path.relpath(os.path.join(root, fn), bdir).replace("\\", "/"))
        return rels

    def resolve_mod_file_path(self, mod: StandaloneMod, rel_path: str) -> str:
        """Resolve a mod's canonical relative path to disk, preferring stashed original ``.bars`` copies."""
        parts = rel_path.replace("\\", "/").split("/")
        bkp = os.path.join(self.bars_originals_dir, mod.name, *parts)
        if os.path.isfile(bkp):
            return bkp
        return os.path.join(mod.source_path, "romfs", *parts)

    def restore_bars_originals(self, log=None) -> int:
        if not os.path.isdir(self.bars_originals_dir):
            return 0
        restored = 0
        for mod_name in sorted(os.listdir(self.bars_originals_dir)):
            mod_bkp_dir = os.path.join(self.bars_originals_dir, mod_name)
            if not os.path.isdir(mod_bkp_dir):
                continue
            dest_mod_root = None
            for cand_root in (self.live_mods_dir, self.disabled_mods_dir, self.staged_mods_dir):
                if cand_root and os.path.isdir(os.path.join(cand_root, mod_name)):
                    dest_mod_root = os.path.join(cand_root, mod_name)
                    break
            if not dest_mod_root:
                continue
            for root, _, files in os.walk(mod_bkp_dir):
                for fn in files:
                    src = os.path.join(root, fn)
                    rel = os.path.relpath(src, mod_bkp_dir)
                    dst = os.path.join(dest_mod_root, "romfs", rel)
                    os.makedirs(os.path.dirname(dst), exist_ok=True)
                    shutil.move(src, dst)
                    restored += 1
            shutil.rmtree(mod_bkp_dir, ignore_errors=True)
            if log:
                log(f"   Restored original .bars file(s) for {mod_name}")
        return restored

    def find_standalone_mods(self) -> List[StandaloneMod]:
        """Returns all mods managed in the unified right-hand list (live, staged, disabled, and linked visuals)."""
        self.auto_unpack_external_archives()
        found: Dict[str, StandaloneMod] = {}

        # 1. Linked visual/UI/model mods added via Step 2 (e.g., Classic_UI, Malon_N64_Proportions, custom folders)
        selected_char_norm = _norm_path_key(str(self.saved_state.get("selected_char_path") or "")) if self.saved_state.get("selected_char_path") else ""
        seen_source_norms: set[str] = set()
        for linked_p in self._migrate_legacy_visual_mods():
            resolved = _resolve_scanned_mod_dir(linked_p)
            if not resolved:
                continue
            name = os.path.basename(resolved)
            norm_r = _norm_path_key(resolved)
            if _is_reserved_mod_entry(name) or name in found or norm_r in seen_source_norms:
                continue
            seen_source_norms.add(norm_r)
            rels = self._walk_romfs_rel(resolved)
            found[name] = StandaloneMod(
                name=name,
                source_path=resolved,
                origin="linked",
                file_count=len(rels),
                rel_files=rels,
            )

        # 2. Live, staged, and disabled mods (including manually extracted wrapper folders in mods/)
        scan_order = (
            (self.live_mods_dir, "live"),
            (self.staged_mods_dir, "staged"),
            (self.disabled_mods_dir, "disabled"),
        )
        for directory, origin in scan_order:
            if not directory or not os.path.isdir(directory):
                continue
            for entry in sorted(os.listdir(directory)):
                if _is_reserved_mod_entry(entry) or entry in found:
                    continue
                resolved = _resolve_scanned_mod_dir(os.path.join(directory, entry))
                if not resolved:
                    continue
                norm_r = _norm_path_key(resolved)
                if norm_r in seen_source_norms or (selected_char_norm and norm_r == selected_char_norm):
                    continue
                seen_source_norms.add(norm_r)
                rels = sorted(set(self._walk_romfs_rel(resolved) + self._walk_bars_backup_rel(entry)))
                found[entry] = StandaloneMod(
                    name=entry,
                    source_path=resolved,
                    origin=origin,
                    file_count=len(rels),
                    rel_files=rels,
                )

        # Respect saved user load order
        saved_order = self.saved_state.get("mod_order")
        order_idx = {name: i for i, name in enumerate(saved_order)} if isinstance(saved_order, list) else {}
        return sorted(
            found.values(),
            key=lambda m: (order_idx.get(m.name, 10000), 0 if m.origin == "linked" else 1, m.name.lower()),
        )

    def _active_merged_dir(self) -> Optional[str]:
        cands = []
        for base in (self.target_mods_dir, self.live_mods_dir):
            if base:
                cands.append(os.path.join(base, "zz_Midna_Compat_Overlay"))
                cands.append(os.path.join(base, "Merged_Zelda_Rando"))
        return next((p for p in cands if os.path.isdir(os.path.join(p, "romfs"))), None)

    def classify_overlaps(
        self,
        enabled_mods: List[StandaloneMod],
        char_path: Optional[str] = None,
        rando_path: Optional[str] = None,
    ) -> Tuple[Dict[str, List[str]], Dict[str, Tuple[List[str], List[str]]]]:
        """
        Separates overlapping files into:
          - real_conflicts: {rel: [owners]} (true file conflicts or same-track BARS edits)
          - auto_merged: {rel: ([owners], [reason_tags])} (UI .blarc/.bntx, Mals, RESTBL, or disjoint .bars)
        """
        file_owners: Dict[str, List[str]] = {}
        bars_sources_by_rel: Dict[str, List[Tuple[str, str]]] = {}
        pack_sources_by_rel: Dict[str, List[Tuple[str, str]]] = {}
        rsdb_sources_by_rel: Dict[str, List[Tuple[str, str]]] = {}

        def _is_rsdb_rel(r: str) -> bool:
            rl = r.replace("\\", "/").lower()
            return rl.startswith("rsdb/") and rl.endswith(RSDB_EXTS)

        # Compare against the currently selected Step 1 Character + Randomizer seed directly
        if char_path and os.path.isdir(os.path.join(char_path, "romfs")):
            c_label = pretty_mod_name(os.path.basename(char_path))
            for rel in self._walk_romfs_rel(char_path):
                file_owners.setdefault(rel, []).append(c_label)
                full_cp = os.path.join(char_path, "romfs", *rel.split("/"))
                if rel.endswith(BARS_EXTS):
                    bars_sources_by_rel.setdefault(rel, []).append((c_label, full_cp))
                elif _is_mergeable_pack_rel(rel):
                    pack_sources_by_rel.setdefault(rel, []).append((c_label, full_cp))
                elif _is_rsdb_rel(rel):
                    rsdb_sources_by_rel.setdefault(rel, []).append((c_label, full_cp))

        if rando_path and os.path.isdir(os.path.join(rando_path, "romfs")):
            r_label = "Randomizer Seed"
            for rel in self._walk_romfs_rel(rando_path):
                file_owners.setdefault(rel, []).append(r_label)
                full_rp = os.path.join(rando_path, "romfs", *rel.split("/"))
                if rel.endswith(BARS_EXTS):
                    bars_sources_by_rel.setdefault(rel, []).append((r_label, full_rp))
                elif _is_mergeable_pack_rel(rel):
                    pack_sources_by_rel.setdefault(rel, []).append((r_label, full_rp))
                elif _is_rsdb_rel(rel):
                    rsdb_sources_by_rel.setdefault(rel, []).append((r_label, full_rp))

        for mod in enabled_mods:
            if self.is_malon_skeleton_conflict(char_path, mod.source_path):
                continue
            for rel in mod.rel_files:
                file_owners.setdefault(rel, []).append(mod.name)
                if rel.endswith(BARS_EXTS) or _is_mergeable_pack_rel(rel) or _is_rsdb_rel(rel):
                    p = self.resolve_mod_file_path(mod, rel)
                    if os.path.isfile(p):
                        if rel.endswith(BARS_EXTS):
                            bars_sources_by_rel.setdefault(rel, []).append((mod.name, p))
                        elif _is_mergeable_pack_rel(rel):
                            pack_sources_by_rel.setdefault(rel, []).append((mod.name, p))
                        else:
                            rsdb_sources_by_rel.setdefault(rel, []).append((mod.name, p))

        real_conflicts: Dict[str, List[str]] = {}
        auto_merged: Dict[str, Tuple[List[str], List[str]]] = {}
        codecs: Optional[CodecBundle] = None
        codecs_checked = False

        if (
            (self.romfs_dir or self.live_mods_dir)
            and self.nup_path
            and (pack_sources_by_rel or bars_sources_by_rel or rsdb_sources_by_rel)
        ):
            overlap_rels = [
                r
                for r in (*pack_sources_by_rel.keys(), *bars_sources_by_rel.keys(), *rsdb_sources_by_rel.keys())
                if len(file_owners.get(r, ())) >= 2
            ]
            if overlap_rels:
                self.ensure_base_romfs(extra_rel_paths=overlap_rels)

        for rel, owners in sorted(file_owners.items()):
            if len(owners) < 2:
                continue
            low = rel.replace("\\", "/").lower()

            if "resourcesizetable" in low:
                auto_merged[rel] = (owners, ["Memory table (RESTBL)"])
                continue
            if low.startswith("mals/") and low.endswith((".sarc.zs", ".sarc")):
                auto_merged[rel] = (owners, ["Dialogue (Mals)"])
                continue
            if low.endswith(UI_MERGE_EXTS):
                auto_merged[rel] = (owners, ["UI archive"])
                continue
            if low == "elink2/elink2.product.110.belnk.zs":
                auto_merged[rel] = (owners, ["Effect table (ELink2)"])
                continue
            if _is_rsdb_rel(low):
                van_rsdb = os.path.join(self.romfs_dir, *rel.split("/")) if self.romfs_dir else ""
                rsources = rsdb_sources_by_rel.get(rel, [])
                if van_rsdb and os.path.isfile(van_rsdb) and len(rsources) >= 2:
                    if not codecs_checked:
                        codecs = self.get_codecs()
                        codecs_checked = True
                    if codecs is not None:
                        try:
                            base_raw, _ = read_maybe_zstd(van_rsdb, codecs)
                            blobs = [(name, read_maybe_zstd(p, codecs)[0]) for name, p in rsources]
                            ok_rsdb, rsdb_reasons, _ = analyze_rsdb_compatibility(base_raw, blobs)
                            if ok_rsdb:
                                auto_merged[rel] = (
                                    [n for n, _ in blobs],
                                    rsdb_reasons or ["RSDB table (row-level 3-way BYML)"],
                                )
                                continue
                        except Exception:
                            _LOG.debug("RSDB compatibility analysis failed for %s", rel, exc_info=True)
            if _is_mergeable_pack_rel(low):
                van_pack = os.path.join(self.romfs_dir, *rel.split("/")) if self.romfs_dir else ""
                psources = pack_sources_by_rel.get(rel, [])
                if van_pack and os.path.isfile(van_pack) and len(psources) >= 2:
                    if not codecs_checked:
                        codecs = self.get_codecs()
                        codecs_checked = True
                    if codecs is not None:
                        try:
                            base_raw, _ = read_maybe_zstd(van_pack, codecs)
                            blobs = [(name, read_maybe_zstd(p, codecs)[0]) for name, p in psources]
                            ok_pack, pack_reasons, _ = analyze_actor_pack_compatibility(base_raw, blobs)
                            if ok_pack:
                                auto_merged[rel] = ([n for n, _ in blobs], pack_reasons or ["Actor pack (3-way SARC)"])
                                continue
                        except Exception:
                            _LOG.debug("Pack compatibility analysis failed for %s", rel, exc_info=True)
            if rel.endswith(BARS_EXTS):
                van_p = os.path.join(self.romfs_dir, rel)
                sources = bars_sources_by_rel.get(rel, [])
                if os.path.isfile(van_p) and len(sources) >= 2:
                    if not codecs_checked:
                        codecs = self.get_codecs()
                        codecs_checked = True
                if codecs is not None and os.path.isfile(van_p) and len(sources) >= 2:
                    try:
                        base_raw, _ = read_bars_raw(van_p, codecs)
                        blobs = [(name, read_bars_raw(p, codecs)[0]) for name, p in sources]
                        ok, merged_tracks, _conf_tracks = analyze_bars_compatibility(base_raw, blobs)
                        if ok:
                            auto_merged[rel] = ([n for n, _ in blobs], merged_tracks or ["Audio table"])
                            continue
                    except Exception:
                        _LOG.debug("BARS compatibility analysis failed for %s", rel, exc_info=True)

            real_conflicts[rel] = owners

        return real_conflicts, auto_merged

    def detect_overlaps(
        self,
        enabled_mods: List[StandaloneMod],
        char_path: Optional[str] = None,
        rando_path: Optional[str] = None,
    ) -> Dict[str, List[str]]:
        real_conflicts, _ = self.classify_overlaps(enabled_mods, char_path=char_path, rando_path=rando_path)
        return real_conflicts

    def mod_conflict_map(
        self,
        target_mod: StandaloneMod,
        enabled_mods: List[StandaloneMod],
        char_path: Optional[str] = None,
        rando_path: Optional[str] = None,
    ) -> Tuple[Dict[str, List[str]], Dict[str, List[str]]]:
        check_list = list(enabled_mods)
        if all(m.name != target_mod.name for m in check_list):
            check_list.append(target_mod)
        real_conflicts, auto_merge = self.classify_overlaps(check_list, char_path=char_path, rando_path=rando_path)

        conflicts_out: Dict[str, List[str]] = {}
        auto_out: Dict[str, List[str]] = {}
        for rel in target_mod.rel_files:
            if rel in real_conflicts and target_mod.name in real_conflicts[rel]:
                conflicts_out[rel] = [o for o in real_conflicts[rel] if o != target_mod.name]
            elif rel in auto_merge and target_mod.name in auto_merge[rel][0]:
                auto_out[rel] = [o for o in auto_merge[rel][0] if o != target_mod.name]
        return conflicts_out, auto_out

    def rename_standalone_mod(self, mod: StandaloneMod, raw_new_name: str) -> str:
        if mod.origin == "linked":
            raise RuntimeError(
                f"'{mod.name}' is linked from an external or Mod Library folder and cannot be renamed on disk from here."
            )
        if mod.origin == "live" and self.sandbox_mode:
            raise RuntimeError(
                f"'{mod.name}' is in your live game folder.\n\n"
                "Test Mode never modifies your live game. Switch to Live Mode at the top to rename it."
            )

        new_name = sanitize_folder_name(raw_new_name)
        if not new_name:
            raise RuntimeError("Please enter a valid folder name (letters, numbers, dashes, or underscores).")
        if new_name in MANAGED_MOD_NAMES or new_name.startswith("OoT_Randomizer_"):
            raise RuntimeError(f"'{new_name}' is a reserved system mod name. Please pick a different name.")
        if new_name == mod.name:
            return new_name

        check_dirs = [self.staged_mods_dir, self.disabled_mods_dir]
        if self.live_mods_dir:
            check_dirs.append(self.live_mods_dir)
        for d in check_dirs:
            if d and os.path.exists(os.path.join(d, new_name)):
                raise RuntimeError(f"A mod named '{new_name}' already exists in:\n{d}")

        rename_roots = [self.staged_mods_dir, self.disabled_mods_dir, self.sandbox_mods_dir, self.bars_originals_dir]
        if not self.sandbox_mode and self.live_mods_dir:
            rename_roots.append(self.live_mods_dir)

        renamed_any = False
        seen_parents = set()
        for root_dir in rename_roots:
            if not root_dir:
                continue
            abs_root = os.path.abspath(root_dir)
            if abs_root in seen_parents:
                continue
            seen_parents.add(abs_root)
            old_p = os.path.join(root_dir, mod.name)
            new_p = os.path.join(root_dir, new_name)
            if os.path.isdir(old_p):
                if os.path.exists(new_p):
                    shutil.rmtree(new_p)
                os.rename(old_p, new_p)
                renamed_any = True

        if not renamed_any:
            raise RuntimeError(f"Could not find mod folder to rename: {mod.source_path}")

        updates: Dict = {}
        saved_enabled = self.saved_state.get("enabled_standalone")
        if isinstance(saved_enabled, list):
            updates["enabled_standalone"] = [new_name if n == mod.name else n for n in saved_enabled]
        saved_order = self.saved_state.get("mod_order")
        if isinstance(saved_order, list):
            updates["mod_order"] = [new_name if n == mod.name else n for n in saved_order]
        if updates:
            self.save_settings(updates)

        return new_name

    def delete_standalone_mod(self, mod: StandaloneMod) -> List[str]:
        """Unlink a library/external mod or delete a workspace/live standalone mod folder."""
        if mod.origin == "linked":
            # Only unlink from the right-hand list; never delete files in UserModLibrary/ or user folders.
            paths = self._migrate_legacy_visual_mods()
            target_key = _norm_path_key(mod.source_path)
            new_paths = [p for p in paths if _norm_path_key(p) != target_key]
            updates: Dict = {"added_list_mod_paths": new_paths}
            saved_enabled = self.saved_state.get("enabled_standalone")
            if isinstance(saved_enabled, list) and mod.name in saved_enabled:
                updates["enabled_standalone"] = [n for n in saved_enabled if n != mod.name]
            saved_order = self.saved_state.get("mod_order")
            if isinstance(saved_order, list) and mod.name in saved_order:
                updates["mod_order"] = [n for n in saved_order if n != mod.name]
            self.save_settings(updates)
            return []

        if mod.origin == "live" and self.sandbox_mode:
            raise RuntimeError(
                f"'{mod.name}' is in your live game folder.\n\n"
                "Test Mode never modifies your live game. Uncheck it to test without it, "
                "or switch to Live Mode at the top to permanently delete it."
            )

        remove_roots = [self.staged_mods_dir, self.disabled_mods_dir, self.sandbox_mods_dir, self.bars_originals_dir]
        if not self.sandbox_mode and self.live_mods_dir:
            remove_roots.append(self.live_mods_dir)

        removed: List[str] = []
        seen_paths = set()
        for root_dir in remove_roots:
            if not root_dir:
                continue
            cand = os.path.abspath(os.path.join(root_dir, mod.name))
            norm_k = os.path.normcase(cand)
            if norm_k in seen_paths:
                continue
            if os.path.isdir(cand):
                seen_paths.add(norm_k)
                shutil.rmtree(cand)
                removed.append(cand)

        updates: Dict = {}
        saved_enabled = self.saved_state.get("enabled_standalone")
        if isinstance(saved_enabled, list) and mod.name in saved_enabled:
            updates["enabled_standalone"] = [n for n in saved_enabled if n != mod.name]
        saved_order = self.saved_state.get("mod_order")
        if isinstance(saved_order, list) and mod.name in saved_order:
            updates["mod_order"] = [n for n in saved_order if n != mod.name]
        if updates:
            self.save_settings(updates)

        return removed
