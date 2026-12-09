"""Mod archive inspection, RESTBL headroom preflight checks, and safe archive extraction.

Supports ``.zip``, ``.7z``, and ``.rar`` mod packages across Linux, Windows, and macOS,
normalizing ``RomFS/`` casing and checking loose files plus internal SARC subfiles
against both the active merged RESTBL and vanilla RESTBL headroom.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import zipfile
import zlib

import zstandard as zstd
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

import oead
import restbl

from oot_rando.midnas_devotion.core.config import (
    ACTOR_PACK_EXTS,
    AppConfig,
    RSTB_REL,
    StandaloneMod,
    UI_MERGE_EXTS,
    _is_within_dir,
    clean_subprocess_env,
)
from oot_rando.midnas_devotion.core.formats import (
    BARS_EXTS,
    CodecBundle,
    analyze_actor_pack_compatibility,
    analyze_bars_compatibility,
    read_bars_raw,
    read_maybe_zstd,
)

_LOG = logging.getLogger(__name__)

TAR_COMPOUND_EXTS = (".tar.gz", ".tar.xz", ".tar.bz2", ".tar.zst")
TAR_SINGLE_EXTS = (".tar", ".tgz", ".txz", ".tbz2", ".tzst")
SUPPORTED_ARCHIVE_EXTS = (
    ".zip",
    ".7z",
    ".rar",
    ".tar",
    ".tgz",
    ".txz",
    ".tbz2",
    ".tzst",
    ".tar.gz",
    ".tar.xz",
    ".tar.bz2",
    ".tar.zst",
)
MOD_ARCHIVE_QT_FILTER = (
    "Mod Archives (*.zip *.7z *.rar *.tar *.tar.gz *.tgz *.tar.xz *.txz *.tar.bz2 *.tbz2 *.tar.zst *.tzst);;"
    "ZIP (*.zip);;7-Zip (*.7z);;RAR (*.rar);;"
    "TAR / Compressed TAR (*.tar *.tar.gz *.tgz *.tar.xz *.txz *.tar.bz2 *.tbz2 *.tar.zst *.tzst)"
)
SARC_EXTS = (".pack.zs", ".sarc.zs", ".blarc.zs", ".pack", ".sarc", ".blarc")


def detect_archive_ext(archive_path: str) -> str:
    low = str(archive_path or "").strip().lower()
    for comp in TAR_COMPOUND_EXTS:
        if low.endswith(comp):
            return comp
    ext = os.path.splitext(low)[1]
    return ext if ext in SUPPORTED_ARCHIVE_EXTS else ""


def is_supported_archive_path(archive_path: str) -> bool:
    return bool(archive_path and os.path.isfile(archive_path) and detect_archive_ext(archive_path))


def strip_archive_ext(archive_path: str) -> str:
    """Return the filename stem of ``archive_path`` with compound ``.tar.*`` extensions stripped cleanly."""
    base = os.path.basename(str(archive_path or "").strip())
    ext = detect_archive_ext(base)
    if ext and base.lower().endswith(ext):
        return base[: -len(ext)]
    return os.path.splitext(base)[0]


def _rmtree_safe(path: str, *, ignore_errors: bool = False) -> None:
    """Remove a file, symlink, or directory safely, clearing Windows read-only flags and retrying brief locks."""
    from oot_rando.path_safety import fs_path

    fp = fs_path(path)
    if not (os.path.islink(path) or os.path.islink(fp) or os.path.exists(fp)):
        return

    def _clear_readonly(func, p, _exc):
        try:
            os.chmod(p, stat.S_IWRITE | stat.S_IREAD)
        except OSError:
            pass
        func(p)

    for attempt in range(5):
        try:
            if os.path.islink(path) or os.path.islink(fp) or os.path.isfile(fp):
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


def _atomic_replace(src: str, dst: str) -> None:
    """Replace ``dst`` with ``src``, retrying transient Windows sharing violations."""
    from oot_rando.path_safety import fs_path

    src_fp = fs_path(src)
    dst_fp = fs_path(dst)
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
    """Remove a file, symlink, or directory safely."""
    _rmtree_safe(path)


def _find_bundled_7zip() -> Optional[str]:
    """Return path to bundled 7-Zip CLI (7z.exe + 7z.dll on Windows) if shipped with the package."""
    exe_name = "7z.exe" if sys.platform == "win32" else "7zz"
    candidates: List[str] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(os.path.join(meipass, "oot_rando", "midnas_devotion", "vendor", "7zip", exe_name))
        candidates.append(os.path.join(meipass, "vendor", "7zip", exe_name))
    if getattr(sys, "frozen", False):
        exe_dir = os.path.dirname(os.path.abspath(sys.executable))
        candidates.append(os.path.join(exe_dir, "vendor", "7zip", exe_name))
        candidates.append(os.path.join(exe_dir, exe_name))
    pkg_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    candidates.append(os.path.join(pkg_root, "vendor", "7zip", exe_name))
    for cand in candidates:
        if os.path.isfile(cand):
            return cand
    return None


def _find_windows_system_tar() -> Optional[str]:
    """Locate Windows 11 native bsdtar (System32/tar.exe) which supports .7z and .rar via libarchive."""
    if sys.platform != "win32":
        return None
    sys_root = os.environ.get("SystemRoot") or os.environ.get("WINDIR") or ("C:" + os.sep + "Windows")
    cand = os.path.join(sys_root, "System32", "tar.exe")
    return cand if os.path.isfile(cand) else None


def _find_extractor_tool(name: str, clean_path: Optional[str]) -> Optional[str]:
    """Locate an external archive extractor: bundled 7-Zip, PATH, or Windows install folders."""
    if name == "7z":
        bundled = _find_bundled_7zip()
        if bundled:
            return bundled
    found = shutil.which(name, path=clean_path)
    if found:
        return found
    if sys.platform == "win32":
        prog_files = [
            os.environ.get("ProgramFiles", "C:" + os.sep + "Program Files"),
            os.environ.get("ProgramFiles(x86)", "C:" + os.sep + "Program Files (x86)"),
        ]
        win_candidates = {
            "7z": [os.path.join(pf, "7-Zip", "7z.exe") for pf in prog_files if pf],
            "7zz": [os.path.join(pf, "7-Zip", "7zz.exe") for pf in prog_files if pf],
            "unrar": [os.path.join(pf, "WinRAR", "UnRAR.exe") for pf in prog_files if pf],
        }
        for cand in win_candidates.get(name, ()):
            if os.path.isfile(cand):
                return cand
    return None


def _missing_extractor_hint(ext: str) -> str:
    """Return an OS-appropriate installation hint when no ``.7z``/``.rar`` CLI extractor is found."""
    if sys.platform == "win32":
        return "Install 7-Zip (https://www.7-zip.org/ or: winget install 7zip.7zip)"
    if sys.platform == "darwin":
        return "brew install p7zip" if ext == ".7z" else "brew install p7zip unrar"
    return "Install 7zip/p7zip (e.g. sudo pacman -S 7zip  or  sudo apt install p7zip-full)"


class ArchiveHandle:
    """Unified read-only interface for ``.zip``, ``.7z``, and ``.rar`` mod archives."""

    def __init__(self, archive_path: str) -> None:
        self.path = archive_path
        self.ext = detect_archive_ext(archive_path) or os.path.splitext(archive_path)[1].lower()
        self._zf: Optional[zipfile.ZipFile] = None
        self._tmpdir: Optional[str] = None
        self._zip_map: Dict[str, str] = {}
        self._disk_map: Dict[str, str] = {}
        self._open()

    def _open(self) -> None:
        if self.ext == ".zip":
            try:
                self._zf = zipfile.ZipFile(self.path, "r")
                for info in self._zf.infolist():
                    if info.is_dir():
                        continue
                    norm = info.filename.replace("\\", "/").lstrip("/")
                    if norm:
                        self._zip_map[norm] = info.filename
                return
            except (zipfile.BadZipFile, zlib.error, NotImplementedError, RuntimeError, EOFError):
                if self._zf is not None:
                    try:
                        self._zf.close()
                    except Exception:
                        pass
                    self._zf = None
                self._zip_map.clear()
                self._fallback_extract_to_disk()
                return

        if self.ext in TAR_COMPOUND_EXTS or self.ext in TAR_SINGLE_EXTS:
            self._tmpdir = tempfile.mkdtemp(prefix="midna_tar_")
            try:
                self._extract_tar_safe(self._tmpdir)
            except Exception:
                self.close()
                raise
            for root, _, files in os.walk(self._tmpdir):
                for fn in files:
                    full = os.path.join(root, fn)
                    rel = os.path.relpath(full, self._tmpdir).replace(chr(92), "/")
                    self._disk_map[rel] = full
            return

        if self.ext in (".7z", ".rar"):
            self._tmpdir = tempfile.mkdtemp(prefix="midna_arc_")
            try:
                self._extract_external(self._tmpdir)
            except Exception:
                self.close()
                raise
            for root, _, files in os.walk(self._tmpdir):
                for fn in files:
                    full = os.path.join(root, fn)
                    rel = os.path.relpath(full, self._tmpdir).replace(chr(92), "/")
                    self._disk_map[rel] = full
            return

        raise RuntimeError(
            f"Unsupported archive format: {self.ext} (supported: .zip, .7z, .rar, .tar, .tar.gz, .tar.xz, .tar.bz2, .tar.zst)"
        )

    def _extract_tar_safe(self, dst_dir: str) -> None:
        from oot_rando.path_safety import fs_path

        def _extract_members(tf: tarfile.TarFile) -> None:
            for member in tf:
                if not member.isfile():
                    continue
                raw_name = member.name.replace(chr(92), "/").lstrip("/")
                parts = [p for p in raw_name.split("/") if p]
                if not parts or any(p in (".", "..") or ":" in p for p in parts):
                    continue
                out_path = os.path.abspath(os.path.join(dst_dir, *parts))
                if not _is_within_dir(dst_dir, out_path):
                    continue
                src_f = tf.extractfile(member)
                if src_f is None:
                    continue
                os.makedirs(fs_path(os.path.dirname(out_path)), exist_ok=True)
                with src_f, open(fs_path(out_path), "wb") as out_f:
                    shutil.copyfileobj(src_f, out_f)

        if self.ext in (".tar.zst", ".tzst"):
            dctx = zstd.ZstdDecompressor()
            with open(self.path, "rb") as raw_fh:
                with dctx.stream_reader(raw_fh) as zreader:
                    with tarfile.open(fileobj=zreader, mode="r|") as tf:
                        _extract_members(tf)
        else:
            with tarfile.open(self.path, mode="r:*") as tf:
                _extract_members(tf)

    def _extract_external(self, dst_dir: str) -> None:
        clean_env = clean_subprocess_env()
        clean_path = clean_env.get("PATH")
        candidates: List[Tuple[str, List[str]]] = []

        seen_exes: set[str] = set()

        def _push(label: str, exe_path: Optional[str], cmd: List[str]) -> None:
            if not exe_path:
                return
            key = os.path.normcase(os.path.abspath(exe_path))
            if key in seen_exes:
                return
            seen_exes.add(key)
            candidates.append((label, cmd))

        bundled_7z = _find_bundled_7zip()
        if bundled_7z:
            _push("bundled-7z", bundled_7z, [bundled_7z, "x", "-y", f"-o{dst_dir}", self.path])

        if self.ext == ".7z":
            for tool in ("7z", "7zz"):
                exe = _find_extractor_tool(tool, clean_path)
                if exe:
                    _push(tool, exe, [exe, "x", "-y", f"-o{dst_dir}", self.path])
            bsdtar = _find_extractor_tool("bsdtar", clean_path)
            if bsdtar:
                _push("bsdtar", bsdtar, [bsdtar, "-xf", self.path, "-C", dst_dir])
        elif self.ext == ".rar":
            unrar = _find_extractor_tool("unrar", clean_path)
            if unrar:
                _push("unrar", unrar, [unrar, "x", "-y", "-o+", self.path, dst_dir + os.sep])
            bsdtar = _find_extractor_tool("bsdtar", clean_path)
            if bsdtar:
                _push("bsdtar", bsdtar, [bsdtar, "-xf", self.path, "-C", dst_dir])
            for tool in ("7z", "7zz"):
                exe = _find_extractor_tool(tool, clean_path)
                if exe:
                    _push(tool, exe, [exe, "x", "-y", f"-o{dst_dir}", self.path])
        elif self.ext == ".zip":
            bsdtar = _find_extractor_tool("bsdtar", clean_path)
            if bsdtar:
                _push("bsdtar", bsdtar, [bsdtar, "-xf", self.path, "-C", dst_dir])
            for tool in ("7z", "7zz"):
                exe = _find_extractor_tool(tool, clean_path)
                if exe:
                    _push(tool, exe, [exe, "x", "-y", f"-o{dst_dir}", self.path])
            unzip_exe = _find_extractor_tool("unzip", clean_path)
            if unzip_exe:
                _push("unzip", unzip_exe, [unzip_exe, "-oq", self.path, "-d", dst_dir])
            unrar = _find_extractor_tool("unrar", clean_path)
            if unrar:
                _push("unrar", unrar, [unrar, "x", "-y", "-o+", self.path, dst_dir + os.sep])

        win_tar = _find_windows_system_tar()
        if win_tar:
            _push("windows-tar", win_tar, [win_tar, "-xf", self.path, "-C", dst_dir])

        if not candidates:
            hint = _missing_extractor_hint(self.ext)
            raise RuntimeError(f"No extractor found for {self.ext} archives.\n{hint}")

        errors: List[str] = []
        for tool_name, cmd in candidates:
            for entry in os.listdir(dst_dir):
                _remove_path(os.path.join(dst_dir, entry))
            try:
                proc = subprocess.run(
                    cmd,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    env=clean_env,
                    timeout=120,
                )
            except subprocess.TimeoutExpired:
                errors.append(f"{tool_name}: timed out after 120s")
                continue
            if proc.returncode == 0:
                return
            err_msg = (proc.stderr or proc.stdout).strip().splitlines()[-1:] or ["unknown error"]
            errors.append(f"{tool_name}: {err_msg[0]}")

        raise RuntimeError(f"Failed to extract {os.path.basename(self.path)}:\n" + "\n".join(errors))

    def _fallback_extract_to_disk(self) -> None:
        self._tmpdir = tempfile.mkdtemp(prefix="midna_zipfb_")
        try:
            self._extract_external(self._tmpdir)
        except Exception:
            self.close()
            raise
        self._disk_map.clear()
        for root, _, files in os.walk(self._tmpdir):
            for fn in files:
                full = os.path.join(root, fn)
                rel = os.path.relpath(full, self._tmpdir).replace(chr(92), "/")
                self._disk_map[rel] = full

    def list_files(self) -> List[str]:
        """Return sorted POSIX ``/``-delimited file paths inside the archive."""
        if self._zf is not None:
            return sorted(self._zip_map.keys())
        return sorted(self._disk_map.keys())

    def read_bytes(self, norm_path: str) -> bytes:
        """Read the raw bytes of a normalized entry path from the archive."""
        if self._zf is not None:
            try:
                return self._zf.read(self._zip_map[norm_path])
            except (zlib.error, zipfile.BadZipFile, NotImplementedError, RuntimeError, EOFError):
                try:
                    self._zf.close()
                except Exception:
                    pass
                self._zf = None
                self._zip_map.clear()
                self._fallback_extract_to_disk()
        if norm_path in self._disk_map:
            with open(self._disk_map[norm_path], "rb") as f:
                return f.read()
        low = norm_path.lower()
        for k, full in self._disk_map.items():
            if k.lower() == low:
                with open(full, "rb") as f:
                    return f.read()
        raise KeyError(norm_path)

    def close(self) -> None:
        """Close any open archive handle and remove temporary extraction directories."""
        if self._zf is not None:
            try:
                self._zf.close()
            finally:
                self._zf = None
        if self._tmpdir and os.path.isdir(self._tmpdir):
            _rmtree_safe(self._tmpdir, ignore_errors=True)
            self._tmpdir = None

    def __enter__(self) -> "ArchiveHandle":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()


@dataclass
class FileCheckRow:
    """Per-file (or SARC subfile) preflight audit result."""

    status: str  # OK | OVERLAP | OVER_RESTBL | RESTBL_111 | RESTBL_OLD | DECOMPRESS_ERR | EXEFS | TIGHT_MARGIN | SUB_* | stacked
    rel_path: str
    mod_size: int
    van_size: int
    restbl_size: Optional[int]
    overlap_with: List[str] = field(default_factory=list)
    margin_mod: Optional[int] = None
    margin_van: Optional[int] = None
    is_subfile: bool = False


@dataclass
class PreflightReport:
    """Aggregated compatibility verdict, warnings, and per-file rows for an inspected archive variant."""

    archive_path: str
    variant_prefix: str
    verdict: str  # "DROP_IN_SAFE" | "NEEDS_ATTENTION" | "UNSUPPORTED"
    warnings: List[str] = field(default_factory=list)
    advanced_warnings: List[str] = field(default_factory=list)
    rows: List[FileCheckRow] = field(default_factory=list)
    advanced_ran: bool = False
    subfiles_scanned: int = 0


def list_archive_variants(archive: ArchiveHandle) -> Tuple[List[str], List[str]]:
    """Return ``(variant_prefixes, exefs_entries)``. Each variant prefix ends before ``romfs/`` or ``exefs/``."""
    variants = set()
    exefs_variants = set()
    exefs_hits: List[str] = []
    for name in archive.list_files():
        parts = name.split("/")
        for idx, part in enumerate(parts):
            low = part.lower()
            if low == "exefs" and idx + 1 < len(parts):
                exefs_hits.append(name)
                exefs_variants.add("/".join(parts[:idx]))
            if low == "romfs" and idx + 1 < len(parts):
                variants.add("/".join(parts[:idx]))
        if parts and parts[-1].lower() in ("mod.toml", "sites.toml"):
            exefs_variants.add("/".join(parts[:-1]))
    return sorted(variants or exefs_variants), sorted(set(exefs_hits))


def is_character_archive_variant(archive: ArchiveHandle, variant_prefix: str) -> bool:
    """Return True when ``variant_prefix`` contains playable character actor/model replacement files."""
    romfs_prefix = f"{variant_prefix}/romfs/" if variant_prefix else "romfs/"
    prefix_low = romfs_prefix.lower()
    for norm in archive.list_files():
        if not norm.lower().startswith(prefix_low):
            continue
        rel_low = norm[len(romfs_prefix) :].replace("\\", "/").lower()
        base = os.path.basename(rel_low)
        if (rel_low.startswith("pack/actor/") or rel_low.startswith("model/")) and (
            "player" in rel_low or base.startswith("link")
        ):
            return True
    return False


def _load_active_restbl(cfg: AppConfig, codecs: CodecBundle):
    """Load the highest-priority active ``ResourceSizeTable`` (Thin Overlay -> Merged -> Live -> Vanilla)."""
    candidates = []
    if cfg.target_mods_dir:
        candidates.append(os.path.join(cfg.target_mods_dir, "zz_Midna_Compat_Overlay", RSTB_REL))
        candidates.append(os.path.join(cfg.target_mods_dir, "Merged_Zelda_Rando", RSTB_REL))
    if cfg.live_mods_dir:
        candidates.append(os.path.join(cfg.live_mods_dir, "zz_Midna_Compat_Overlay", RSTB_REL))
        candidates.append(os.path.join(cfg.live_mods_dir, "Merged_Zelda_Rando", RSTB_REL))
    if cfg.romfs_dir:
        candidates.append(os.path.join(cfg.romfs_dir, RSTB_REL[len("romfs") + 1 :]))
    rstb_path = next((p for p in candidates if os.path.exists(p)), None)
    if not rstb_path:
        return None
    raw, _ = read_maybe_zstd(rstb_path, codecs)
    return restbl.ResourceSizeTable.from_binary(raw)


CODE_SWITCH_MAX = 8


def _parse_ips_ranges(data: bytes) -> List[Tuple[int, int]]:
    """Parse byte intervals ``(start, end)`` written by a standard ``PATCH`` or ``IPS32`` file."""
    ranges: List[Tuple[int, int]] = []
    if data.startswith(b"PATCH"):
        pos, off_len, eof_tag = 5, 3, b"EOF"
    elif data.startswith(b"IPS32"):
        pos, off_len, eof_tag = 5, 4, b"EEOF"
    else:
        return ranges
    n = len(data)
    while pos + len(eof_tag) <= n:
        if data[pos : pos + len(eof_tag)] == eof_tag:
            break
        if pos + off_len + 2 > n:
            break
        off = int.from_bytes(data[pos : pos + off_len], "big")
        sz = int.from_bytes(data[pos + off_len : pos + off_len + 2], "big")
        pos += off_len + 2
        if sz == 0:
            if pos + 3 > n:
                break
            rle_sz = int.from_bytes(data[pos : pos + 2], "big")
            pos += 3
            if rle_sz > 0:
                ranges.append((off, off + rle_sz))
        else:
            ranges.append((off, off + sz))
            pos += sz
    return ranges


def _parse_pchtxt_ranges(text: str) -> List[Tuple[int, int]]:
    """Parse byte intervals ``(start, end)`` written by active hunks in an IPSwitch ``.pchtxt`` file."""
    import re as _re
    ranges: List[Tuple[int, int]] = []
    enabled = True
    shift = 0
    hunk_re = _re.compile(r"^([0-9A-Fa-f]{6,8})\s+([0-9A-Fa-f]+)")
    for raw_line in text.splitlines():
        s = raw_line.strip()
        if not s or s.startswith(("//", "#")):
            continue
        low = s.lower()
        if low.startswith("@stop"):
            break
        if low.startswith("@enabled"):
            enabled = True
            continue
        if low.startswith("@disabled"):
            enabled = False
            continue
        if low.startswith("@flag"):
            toks = s.split()
            if len(toks) >= 3 and toks[1].lower() == "offset_shift":
                try:
                    shift = int(toks[2], 0)
                except ValueError:
                    pass
            continue
        if not enabled or s.startswith("@"):
            continue
        m = hunk_re.match(s)
        if m:
            off = int(m.group(1), 16) + shift
            byte_len = max(1, len(m.group(2)) // 2)
            ranges.append((off, off + byte_len))
    return ranges


def _extract_exefs_ranges_from_blob(filename: str, raw: bytes) -> List[Tuple[int, int]]:
    low = filename.lower()
    if low.endswith(".ips"):
        return _parse_ips_ranges(raw)
    if low.endswith(".pchtxt"):
        return _parse_pchtxt_ranges(raw.decode("utf-8", errors="ignore"))
    return []


def _ranges_overlap(a: List[Tuple[int, int]], b: List[Tuple[int, int]]) -> bool:
    for s1, e1 in a:
        for s2, e2 in b:
            if s1 < e2 and s2 < e1:
                return True
    return False


def _analyze_v4_exefs_entries(
    archive: ArchiveHandle,
    variant_prefix: str,
    exefs_hits: List[str],
    enabled_standalone: List[StandaloneMod],
) -> Tuple[bool, List[str], List[FileCheckRow]]:
    """Inspect ``exefs/`` & ``sites.toml`` entries under Longshot 4.0.0 rules.

    Returns ``(is_blocked_unsupported, warnings, rows)``.
    """
    prefix_with_slash = f"{variant_prefix}/" if variant_prefix else ""
    prefix_low = prefix_with_slash.lower()
    scoped_hits = [
        h for h in exefs_hits
        if not prefix_low or h.lower().startswith(prefix_low)
    ] or list(exefs_hits)

    # Check for incompatible Atmosphere exlaunch / rtld / main binary injectors.
    exefs_basenames = {os.path.basename(h).lower() for h in scoped_hits}
    blocked_reasons: List[str] = []
    if "rtld" in exefs_basenames or "sdk" in exefs_basenames:
        blocked_reasons.append("replaces Switch RTLD/SDK runtime loader (exlaunch/Skyline injector)")
    if "main" in exefs_basenames:
        blocked_reasons.append("replaces monolithic Switch exefs/main binary")
    if "subsdk9" in exefs_basenames and "main.npdm" in exefs_basenames:
        blocked_reasons.append("Atmosphere exlaunch injector (subsdk9 + main.npdm)")
    else:
        for h in scoped_hits:
            if os.path.basename(h).lower() == "subsdk9":
                try:
                    blob = archive.read_bytes(h)
                    if b"exlaunch" in blob.lower() or b"skyline" in blob.lower():
                        blocked_reasons.append("Atmosphere exlaunch/Skyline runtime in subsdk9")
                except Exception:
                    pass

    if blocked_reasons:
        rows = [FileCheckRow("EXEFS", h, 0, 0, None, []) for h in scoped_hits]
        return (
            True,
            [f"Unsupported Switch runtime injector ({'; '.join(blocked_reasons)}) — incompatible with Longshot 4.0.0."],
            rows,
        )

    # Collect existing enabled mods' ExeFS patch ranges and subsdk filenames.
    existing_patch_mods = 0
    existing_ranges: List[Tuple[str, List[Tuple[int, int]]]] = []
    existing_subsdks: Dict[str, List[str]] = {}
    for mod in enabled_standalone:
        ex_dir = os.path.join(mod.source_path, "exefs")
        if not os.path.isdir(ex_dir):
            continue
        mod_ranges: List[Tuple[int, int]] = []
        has_switch_patch = False
        try:
            for fn in sorted(os.listdir(ex_dir)):
                fp = os.path.join(ex_dir, fn)
                if not os.path.isfile(fp):
                    continue
                low_fn = fn.lower()
                if low_fn.endswith((".ips", ".pchtxt")):
                    has_switch_patch = True
                    with open(fp, "rb") as fh:
                        mod_ranges.extend(_extract_exefs_ranges_from_blob(fn, fh.read()))
                elif low_fn.startswith("subsdk"):
                    existing_subsdks.setdefault(low_fn, []).append(mod.name)
        except OSError:
            continue
        if has_switch_patch:
            existing_patch_mods += 1
        if mod_ranges:
            existing_ranges.append((mod.name, mod_ranges))

    warnings: List[str] = []
    rows: List[FileCheckRow] = []
    arc_has_switch_patch = False
    overlap_mods: set[str] = set()

    for h in scoped_hits:
        base_fn = os.path.basename(h)
        low_fn = base_fn.lower()
        try:
            raw_b = archive.read_bytes(h)
        except Exception:
            raw_b = b""
        if low_fn.endswith((".ips", ".pchtxt")):
            arc_has_switch_patch = True
            h_ranges = _extract_exefs_ranges_from_blob(base_fn, raw_b)
            hit_owners = [mname for mname, mr in existing_ranges if _ranges_overlap(h_ranges, mr)]
            if hit_owners:
                overlap_mods.update(hit_owners)
                rows.append(FileCheckRow("EXEFS_OVERLAP", h, len(raw_b), 0, None, hit_owners))
            else:
                rows.append(FileCheckRow("EXEFS_V4_OK", h, len(raw_b), 0, None, []))
        elif low_fn.startswith("subsdk") and low_fn[len("subsdk") :].isdigit():
            hit_owners = list(existing_subsdks.get(low_fn, []))
            if hit_owners:
                overlap_mods.update(hit_owners)
                rows.append(FileCheckRow("EXEFS_OVERLAP", h, len(raw_b), 0, None, hit_owners))
            else:
                rows.append(FileCheckRow("EXEFS_V4_OK", h, len(raw_b), 0, None, []))
        else:
            rows.append(FileCheckRow("EXEFS_V4_OK", h, len(raw_b), 0, None, []))

    # Also surface `sites.toml` if shipped in the archive root.
    sites_norm = f"{prefix_with_slash}sites.toml"
    for norm in archive.list_files():
        if norm.lower() == sites_norm.lower():
            rows.append(FileCheckRow("SITES_V4_OK", norm, len(archive.read_bytes(norm)), 0, None, []))

    if arc_has_switch_patch and (existing_patch_mods + 1) > CODE_SWITCH_MAX:
        warnings.append(
            f"Enabling this mod exceeds Longshot 4.0.0's limit of {CODE_SWITCH_MAX} active .ips/.pchtxt patch mods."
        )
    if overlap_mods:
        warnings.append(
            f"ExeFS code patch overlaps active mod(s): {', '.join(sorted(overlap_mods))} — enable only one at a time."
        )
    else:
        warnings.append(
            f"Contains {len(scoped_hits)} Longshot 4.0.0 ExeFS/code file(s) — supported on Longshot 4.0.0 (requires trust approval in Longshot)."
        )
    return False, warnings, rows


def _load_vanilla_restbl(cfg: AppConfig, codecs: CodecBundle):
    """Load the base game's vanilla ``ResourceSizeTable`` for baseline margin comparisons."""
    van_rstb = os.path.join(cfg.romfs_dir, RSTB_REL[len("romfs") + 1 :])
    if not os.path.exists(van_rstb):
        return None
    raw, _ = read_maybe_zstd(van_rstb, codecs)
    return restbl.ResourceSizeTable.from_binary(raw)


def _is_tight_margin(mod_sz: int, van_sz: int, margin_mod: Optional[int], margin_van: Optional[int]) -> bool:
    """Flag headroom tighter than vanilla when a file grows, without false-positiving exact-size swaps."""
    if margin_mod is None or margin_mod <= 0:
        return False
    if van_sz > 0 and mod_sz <= van_sz:
        return False
    if van_sz > 0 and margin_van is not None and margin_van > 0 and margin_mod < margin_van:
        return True
    if van_sz > 0 and mod_sz > int(van_sz * 1.5) and margin_mod < 512 * 1024:
        return True
    if (van_sz == 0 or mod_sz > van_sz) and margin_mod < 16 * 1024:
        return True
    return False


def inspect_archive(
    archive: ArchiveHandle,
    cfg: AppConfig,
    variant_prefix: str,
    enabled_standalone: List[StandaloneMod],
) -> PreflightReport:
    """Fast standard preflight check (exefs, versioned RESTBL, file overlaps, raw RESTBL overflow)."""
    _, exefs_hits = list_archive_variants(archive)
    report = PreflightReport(archive_path=archive.path, variant_prefix=variant_prefix, verdict="DROP_IN_SAFE")

    is_v4 = bool(hasattr(cfg, "is_longshot_v4_target") and cfg.is_longshot_v4_target())
    if exefs_hits:
        if is_v4:
            blocked, v4_warns, v4_rows = _analyze_v4_exefs_entries(
                archive, variant_prefix, exefs_hits, enabled_standalone
            )
            report.warnings.extend(v4_warns)
            report.rows.extend(v4_rows)
            if blocked:
                report.verdict = "UNSUPPORTED"
            else:
                report.verdict = "NEEDS_ATTENTION"
        else:
            report.verdict = "UNSUPPORTED"
            report.warnings.append(
                f"Contains {len(exefs_hits)} exefs/ file(s) (subsdk / IPS code mod) — unsupported on stock Longshot 3.x."
            )
            for hit in exefs_hits:
                report.rows.append(FileCheckRow("EXEFS", hit, 0, 0, None, []))
    elif is_v4:
        prefix_s = f"{variant_prefix}/" if variant_prefix else ""
        for norm in archive.list_files():
            if norm.lower() == f"{prefix_s}sites.toml".lower():
                report.rows.append(FileCheckRow("SITES_V4_OK", norm, len(archive.read_bytes(norm)), 0, None, []))
                report.warnings.append(
                    "Contains sites.toml declarative patch — supported on Longshot 4.0.0 (requires trust approval in Longshot)."
                )
                report.verdict = "NEEDS_ATTENTION"

    romfs_prefix = f"{variant_prefix}/romfs/" if variant_prefix else "romfs/"
    if hasattr(cfg, "ensure_base_romfs"):
        arc_rels = [
            norm[len(romfs_prefix) :]
            for norm in archive.list_files()
            if norm.lower().startswith(romfs_prefix.lower()) and norm[len(romfs_prefix) :]
        ]
        cfg.ensure_base_romfs(extra_rel_paths=arc_rels)

    if not cfg.is_configured:
        raise RuntimeError("Base game romfs/ folder is not configured yet. Click 'Configure Folders' first.")
    codecs = cfg.get_codecs() or CodecBundle(cfg.romfs_dir)
    t_active = _load_active_restbl(cfg, codecs)

    existing_owners: Dict[str, List[str]] = {}
    existing_paths: Dict[str, List[Tuple[str, str]]] = {}
    merged_cands = []
    if cfg.target_mods_dir:
        merged_cands.append(os.path.join(cfg.target_mods_dir, "Merged_Zelda_Rando"))
    if cfg.live_mods_dir:
        merged_cands.append(os.path.join(cfg.live_mods_dir, "Merged_Zelda_Rando"))
    merged_dir = next((d for d in merged_cands if os.path.isdir(os.path.join(d, "romfs"))), "")
    if merged_dir:
        auto_marker_p = os.path.join(merged_dir, ".ootmodman_merged_bars.json")
        auto_marked: set[str] = set()
        if os.path.isfile(auto_marker_p):
            try:
                with open(auto_marker_p, "r", encoding="utf-8") as mf:
                    loaded = json.load(mf)
                if isinstance(loaded, list):
                    auto_marked = {str(p).replace("\\", "/") for p in loaded}
            except Exception:
                _LOG.debug("Could not parse %s", auto_marker_p, exc_info=True)
                auto_marked = set()
        for rel in cfg._walk_romfs_rel(merged_dir):
            rel_norm = rel.replace("\\", "/")
            if rel_norm in auto_marked:
                continue
            existing_owners.setdefault(rel_norm, []).append("Merged_Zelda_Rando")
            existing_paths.setdefault(rel_norm, []).append(
                ("Merged_Zelda_Rando", os.path.join(merged_dir, "romfs", *rel_norm.split("/")))
            )
    for mod in enabled_standalone:
        for rel in mod.rel_files:
            rel_norm = rel.replace("\\", "/")
            existing_owners.setdefault(rel_norm, []).append(mod.name)
            existing_paths.setdefault(rel_norm, []).append((mod.name, cfg.resolve_mod_file_path(mod, rel_norm)))

    has_rstb_111 = False
    has_rstb_old = False
    has_overlap = False
    has_over_restbl = False
    has_dec_err = False

    for norm in archive.list_files():
        if not norm.lower().startswith(romfs_prefix.lower()):
            continue
        rel = norm[len(romfs_prefix) :]
        if not rel:
            continue

        raw_bytes = archive.read_bytes(norm)
        decompress_err = False
        dec_bytes = raw_bytes
        if rel.endswith(".zs"):
            try:
                dec_bytes, _ = codecs.decompress_bytes(raw_bytes)
                msz = len(dec_bytes)
            except Exception:
                msz = len(raw_bytes)
                decompress_err = True
            canon_key = rel[:-3]
        else:
            msz = len(raw_bytes)
            canon_key = rel

        van_p = os.path.join(cfg.romfs_dir, *rel.split("/"))
        vsz = 0
        if os.path.isfile(van_p):
            if van_p.endswith(".zs"):
                try:
                    vsz = len(codecs.detect_zstd(van_p)[0])
                except Exception:
                    vsz = os.path.getsize(van_p)
            else:
                vsz = os.path.getsize(van_p)

        rsz = t_active.get_size(canon_key) if t_active else None
        overlaps = list(existing_owners.get(rel, []))
        margin_mod = (rsz - msz) if (rsz is not None and not decompress_err) else None

        if "ResourceSizeTable" in rel:
            if "Product.111" in rel:
                status = "RESTBL_111"
                has_rstb_111 = True
            else:
                status = "RESTBL_OLD"
                has_rstb_old = True
        else:
            flags: List[str] = []
            bars_auto_mergeable = False
            pack_auto_mergeable = False
            mals_auto_mergeable = False
            ui_auto_mergeable = False
            low_rel = rel.replace("\\", "/").lower()
            if overlaps and low_rel.startswith("mals/") and low_rel.endswith((".sarc.zs", ".sarc")):
                mals_auto_mergeable = True
            elif overlaps and low_rel.endswith(UI_MERGE_EXTS):
                ui_auto_mergeable = True
            elif overlaps and (not decompress_err) and rel.endswith(BARS_EXTS) and os.path.isfile(van_p):
                try:
                    base_raw, _ = read_bars_raw(van_p, codecs)
                    cand_raw = dec_bytes if rel.endswith(".zs") else raw_bytes
                    blobs = [("This Archive", cand_raw)]
                    for owner_name, owner_p in existing_paths.get(rel, []):
                        if os.path.isfile(owner_p):
                            blobs.append((owner_name, read_bars_raw(owner_p, codecs)[0]))
                    if len(blobs) >= 2:
                        ok_merge, _, _ = analyze_bars_compatibility(base_raw, blobs)
                        bars_auto_mergeable = ok_merge
                except Exception:
                    bars_auto_mergeable = False
            elif (
                overlaps
                and (not decompress_err)
                and low_rel.startswith("pack/actor/")
                and low_rel.endswith(ACTOR_PACK_EXTS)
                and os.path.isfile(van_p)
            ):
                try:
                    base_raw, _ = read_maybe_zstd(van_p, codecs)
                    cand_raw = dec_bytes if rel.endswith(".zs") else raw_bytes
                    blobs = [("This Archive", cand_raw)]
                    for owner_name, owner_p in existing_paths.get(rel, []):
                        if os.path.isfile(owner_p):
                            blobs.append((owner_name, read_maybe_zstd(owner_p, codecs)[0]))
                    if len(blobs) >= 2:
                        ok_pack, _, _ = analyze_actor_pack_compatibility(base_raw, blobs)
                        pack_auto_mergeable = ok_pack
                except Exception:
                    pack_auto_mergeable = False

            if decompress_err:
                flags.append("DECOMPRESS_ERR")
                has_dec_err = True
            if overlaps:
                if bars_auto_mergeable:
                    flags.append("AUTO_MERGE_BARS")
                elif pack_auto_mergeable:
                    flags.append("AUTO_MERGE_PACK")
                elif mals_auto_mergeable:
                    flags.append("AUTO_MERGE_MALS")
                elif ui_auto_mergeable:
                    flags.append("AUTO_MERGE_UI")
                else:
                    flags.append("OVERLAP")
                    has_overlap = True
            if (not decompress_err) and rsz is not None and rsz <= msz:
                flags.append("OVER_RESTBL")
                has_over_restbl = True
            status = "+".join(flags) if flags else "OK"

        report.rows.append(
            FileCheckRow(
                status=status,
                rel_path=rel,
                mod_size=msz,
                van_size=vsz,
                restbl_size=rsz,
                overlap_with=overlaps,
                margin_mod=margin_mod,
                margin_van=None,
                is_subfile=False,
            )
        )

    if has_rstb_111:
        report.warnings.append(
            "Ships a v1.1.1 ResourceSizeTable — dropping directly into mods/ will clobber Merged_Zelda_Rando's RESTBL."
        )
    if has_rstb_old:
        report.warnings.append(
            "Ships a non-1.1.1 ResourceSizeTable (e.g. Product.100) — ignored by Longshot 1.1.1, so its size bumps will not apply."
        )
    if has_dec_err:
        report.warnings.append(
            "Failed to decompress one or more .zs files — reported size is raw compressed bytes and RESTBL checks are unreliable."
        )
    if has_overlap:
        report.warnings.append(
            "Overlaps one or more files in Merged_Zelda_Rando or an enabled standalone mod."
        )
    if has_over_restbl:
        report.warnings.append(
            "One or more files exceed the active RESTBL allocation and risk crashing without a RESTBL bump."
        )

    if report.verdict != "UNSUPPORTED":
        if has_rstb_111 or has_rstb_old or has_dec_err or has_overlap or has_over_restbl:
            report.verdict = "NEEDS_ATTENTION"
        elif not report.rows:
            report.verdict = "NEEDS_ATTENTION"
            report.warnings.append("No romfs/ files found under the selected variant.")

    return report


def run_advanced_checks(
    archive: ArchiveHandle,
    cfg: AppConfig,
    variant_prefix: str,
    report: PreflightReport,
) -> PreflightReport:
    """Deep preflight pass checking tight margins, internal SARC subfiles, and bundled v1.1.1 RESTBLs."""
    if report.advanced_ran:
        return report

    romfs_prefix = f"{variant_prefix}/romfs/" if variant_prefix else "romfs/"
    if hasattr(cfg, "ensure_base_romfs"):
        arc_rels = [
            norm[len(romfs_prefix) :]
            for norm in archive.list_files()
            if norm.lower().startswith(romfs_prefix.lower()) and norm[len(romfs_prefix) :]
        ]
        cfg.ensure_base_romfs(extra_rel_paths=arc_rels)

    if not cfg.is_configured:
        raise RuntimeError("Base game romfs/ folder is not configured yet. Click 'Configure Folders' first.")
    codecs = cfg.get_codecs() or CodecBundle(cfg.romfs_dir)
    t_active = _load_active_restbl(cfg, codecs)
    t_van = _load_vanilla_restbl(cfg, codecs)

    archive_rel_map: Dict[str, str] = {}
    bundled_rstb_entry: Optional[str] = None
    for norm in archive.list_files():
        if norm.lower().startswith(romfs_prefix.lower()):
            rel = norm[len(romfs_prefix) :]
            archive_rel_map[rel] = norm
            if "ResourceSizeTable.Product.111" in rel and rel.endswith(".rsizetable.zs"):
                bundled_rstb_entry = norm

    t_bundled = None
    if bundled_rstb_entry:
        try:
            t_bundled = restbl.ResourceSizeTable.from_binary(
                codecs.decompress_bytes(archive.read_bytes(bundled_rstb_entry))[0]
            )
        except Exception:
            _LOG.debug("Could not parse bundled RESTBL %s", bundled_rstb_entry, exc_info=True)
            t_bundled = None

    tight_loose = 0
    bundled_tight = 0
    sub_over = 0
    sub_tight = 0
    subfile_rows: List[FileCheckRow] = []

    for row in list(report.rows):
        if row.is_subfile or row.status in ("EXEFS", "EXEFS_V4_OK", "EXEFS_OVERLAP", "SITES_V4_OK", "RESTBL_111", "RESTBL_OLD") or "DECOMPRESS_ERR" in row.status:
            continue

        canon_key = row.rel_path[:-3] if row.rel_path.endswith(".zs") else row.rel_path
        van_rsz = t_van.get_size(canon_key) if t_van else None
        row.margin_van = (van_rsz - row.van_size) if (van_rsz is not None and row.van_size > 0) else None
        row.margin_mod = (row.restbl_size - row.mod_size) if row.restbl_size is not None else None

        # 1. Loose file tight-margin check (also stacks onto OVERLAP rows).
        if "OVER_RESTBL" not in row.status and _is_tight_margin(row.mod_size, row.van_size, row.margin_mod, row.margin_van):
            row.status = "TIGHT_MARGIN" if row.status == "OK" else f"{row.status}+TIGHT"
            tight_loose += 1

        if t_bundled is not None:
            b_rsz = t_bundled.get_size(canon_key)
            if b_rsz is not None:
                b_margin = b_rsz - row.mod_size
                if b_margin <= 0 or _is_tight_margin(row.mod_size, row.van_size, b_margin, row.margin_van):
                    bundled_tight += 1

        # 2. Deep SARC inspection for .pack / .sarc / .blarc containers.
        if row.rel_path.endswith(SARC_EXTS) and row.rel_path in archive_rel_map:
            try:
                raw_arc = archive.read_bytes(archive_rel_map[row.rel_path])
                if row.rel_path.endswith(".zs"):
                    sarc_bytes, _ = codecs.decompress_bytes(raw_arc)
                else:
                    sarc_bytes = raw_arc
                mod_sarc = oead.Sarc(sarc_bytes)
            except Exception:
                _LOG.debug("Could not inspect SARC %s", row.rel_path, exc_info=True)
                continue

            van_sub_sizes: Dict[str, int] = {}
            van_arc_p = os.path.join(cfg.romfs_dir, *row.rel_path.split("/"))
            if os.path.isfile(van_arc_p):
                try:
                    van_sarc_bytes, _ = read_maybe_zstd(van_arc_p, codecs)
                    for vf in oead.Sarc(van_sarc_bytes).get_files():
                        vdata = bytes(vf.data)
                        if vf.name.endswith(".zs"):
                            try:
                                vdata, _ = codecs.decompress_bytes(vdata)
                            except Exception:
                                _LOG.debug("Could not decompress vanilla subfile %s", vf.name, exc_info=True)
                        van_sub_sizes[vf.name] = len(vdata)
                except Exception:
                    _LOG.debug("Could not read vanilla SARC %s", van_arc_p, exc_info=True)

            for entry in mod_sarc.get_files():
                report.subfiles_scanned += 1
                mdata = bytes(entry.data)
                if entry.name.endswith(".zs"):
                    try:
                        mdata, _ = codecs.decompress_bytes(mdata)
                    except Exception:
                        _LOG.debug("Could not decompress mod subfile %s", entry.name, exc_info=True)
                    sub_key = entry.name[:-3]
                else:
                    sub_key = entry.name

                sub_msz = len(mdata)
                sub_vsz = van_sub_sizes.get(entry.name, 0)
                sub_rsz = t_active.get_size(sub_key) if t_active else None
                sub_v_rsz = t_van.get_size(sub_key) if t_van else None
                sub_m_mod = (sub_rsz - sub_msz) if sub_rsz is not None else None
                sub_m_van = (sub_v_rsz - sub_vsz) if (sub_v_rsz is not None and sub_vsz > 0) else None

                if sub_rsz is not None and sub_rsz <= sub_msz:
                    sub_status = "SUB_OVER"
                    sub_over += 1
                elif _is_tight_margin(sub_msz, sub_vsz, sub_m_mod, sub_m_van):
                    sub_status = "SUB_TIGHT"
                    sub_tight += 1
                else:
                    sub_status = "SUB_OK"

                if sub_status != "SUB_OK" or (sub_msz != sub_vsz and sub_rsz is not None):
                    subfile_rows.append(
                        FileCheckRow(
                            status=sub_status,
                            rel_path=f"{row.rel_path} :: {entry.name}",
                            mod_size=sub_msz,
                            van_size=sub_vsz,
                            restbl_size=sub_rsz,
                            overlap_with=[],
                            margin_mod=sub_m_mod,
                            margin_van=sub_m_van,
                            is_subfile=True,
                        )
                    )

    report.rows.extend(subfile_rows)

    if tight_loose:
        report.advanced_warnings.append(
            f"{tight_loose} loose file(s) have tighter RESTBL headroom than vanilla (risk of crash without headroom bump)."
        )
    if sub_over:
        report.advanced_warnings.append(
            f"{sub_over} SARC internal subfile(s) exceed active RESTBL limits."
        )
    if sub_tight:
        report.advanced_warnings.append(
            f"{sub_tight} SARC internal subfile(s) have tighter RESTBL headroom than vanilla."
        )
    if bundled_tight:
        report.advanced_warnings.append(
            f"Archive's own bundled v1.1.1 RESTBL under-allocates {bundled_tight} modified file(s) compared to vanilla headroom."
        )

    if report.verdict == "DROP_IN_SAFE" and (tight_loose or sub_over or sub_tight):
        report.verdict = "NEEDS_ATTENTION"

    report.advanced_ran = True
    return report


def sanitize_mod_name(raw_name: str, *, max_len: int = 64) -> str:
    "Sanitize an archive-derived mod name into a safe, bounded cross-platform folder name."
    from oot_rando.path_safety import sanitize_portable_name
    return sanitize_portable_name(raw_name, default="Imported_Mod", max_len=max_len)


def install_archive_to_dir(
    archive: ArchiveHandle,
    variant_prefix: str,
    mod_name: str,
    parent_dir: str,
) -> str:
    """Extract the chosen archive variant cleanly into ``parent_dir/<safe_name>/``.

    Normalizes any ``RomFS/`` casing to lowercase ``romfs/`` (preventing split folders
    on case-sensitive Linux filesystems) and rejects archive path-traversal entries.
    """
    from oot_rando.path_safety import MOD_ROMFS_HEADROOM, fs_path, validate_file_path, validate_path_headroom
    safe_name = sanitize_mod_name(mod_name)
    parent_base = os.path.basename(os.path.normpath(parent_dir)).lower()
    enforce_classic = parent_base == "mods"
    validate_path_headroom(
        parent_dir,
        max_relative_len=MOD_ROMFS_HEADROOM,
        label="Mod destination folder",
        enforce_win_classic=enforce_classic,
    )
    dst_root = os.path.abspath(os.path.join(parent_dir, safe_name))

    prefix_with_slash = f"{variant_prefix}/" if variant_prefix else ""
    prefix_low = prefix_with_slash.lower()

    planned_writes: List[Tuple[str, str]] = []
    for norm in archive.list_files():
        if prefix_low and not norm.lower().startswith(prefix_low):
            continue
        rel_inside = norm[len(prefix_with_slash) :]
        if not rel_inside:
            continue
        parts = [p for p in rel_inside.split("/") if p]
        if not parts or any(p in (".", "..") or ":" in p for p in parts):
            continue

        # Normalize RomFS/ExeFS top-level folder casing to lowercase and preserve Longshot 4.0.0 src/ & root manifests.
        top_low = parts[0].lower()
        if top_low in ("romfs", "exefs", "src") and len(parts) > 1:
            parts[0] = top_low
        elif len(parts) > 1:
            continue

        target = os.path.abspath(os.path.join(dst_root, *parts))
        if not _is_within_dir(dst_root, target):
            continue
        validate_file_path(target, label="Extracted mod file", enforce_win_classic=enforce_classic)
        planned_writes.append((norm, target))

    os.makedirs(fs_path(parent_dir), exist_ok=True)
    stage_root = tempfile.mkdtemp(prefix=f".{safe_name}.stage-", dir=fs_path(parent_dir))
    backup_root: Optional[str] = None
    try:
        os.makedirs(fs_path(os.path.join(stage_root, "romfs")), exist_ok=True)
        for norm, target in planned_writes:
            rel_to_dst = os.path.relpath(target, dst_root)
            staged_target = os.path.join(stage_root, rel_to_dst)
            os.makedirs(fs_path(os.path.dirname(staged_target)), exist_ok=True)
            with open(fs_path(staged_target), "wb") as f_out:
                f_out.write(archive.read_bytes(norm))
        if os.path.exists(fs_path(dst_root)):
            backup_root = os.path.join(parent_dir, f".{safe_name}.bak-{os.getpid()}-{id(stage_root)}")
            _rmtree_safe(backup_root, ignore_errors=True)
            _atomic_replace(dst_root, backup_root)
        _atomic_replace(stage_root, dst_root)
        if backup_root is not None:
            _rmtree_safe(backup_root, ignore_errors=True)
    except Exception:
        if backup_root is not None and os.path.exists(fs_path(backup_root)) and not os.path.exists(fs_path(dst_root)):
            try:
                _atomic_replace(backup_root, dst_root)
            except OSError:
                pass
        _rmtree_safe(stage_root, ignore_errors=True)
        raise
    return dst_root


def install_archive_variant(
    archive: ArchiveHandle,
    variant_prefix: str,
    mod_name: str,
    cfg: AppConfig,
) -> str:
    """Extract the chosen archive variant into ``cfg.staged_mods_dir/<safe_name>/``."""
    return install_archive_to_dir(archive, variant_prefix, mod_name, cfg.staged_mods_dir)
