"""Longshot 4.0.0+ & LongshotLauncher v2.0.0 integration primitives.

Implements the exact file, lock, manifest, settings, save-slot, and launch contracts
of Longshot 4.0.0 (`launcher-profile`, `mod-manifest`, `settings_file`, `save-slots`):

- `.longshot-edit.lock` OS advisory file lock + legacy `<pid> <epoch>` token compatibility
  and same-inode `write_file_in_place` (`profile.json.bak` -> `r+b` write + truncate + fsync)
  preserving all unknown keys (`"impshot"`, `"upscalers"`, `"licenses"`, `"granted"`, etc.).
- `.longshot-save-transfer.lock` acquisition around `saves/` / `save/` / `save-work/` swaps.
- `mod.toml` (`mod.schema.json`, strict `owner/name` IDs, `major.minor.patch` versions,
  `order = "normal" | "last"`, `permissions = ["exefs"]`, `api = "0.1"`) generation, parsing,
  and automatic sibling upgrade of legacy `mod.json` folders.
- Longshot 4.0.0 supervised builder launch resolution (`<Longshot> play --profile <dir>`)
  preventing direct execution of `longshot-game[.exe]` (which exits 1 without builder channel),
  plus zero-copy Midna Sandbox profile materialization (`profiles/midna-sandbox`).
- `<profile>/settings/settings.toml` (`[lines]`, `["system/graphics"]`, `["system/interface"]`)
  table-preserving reader/writer alongside legacy `settings.ini`.
- 50-slot `save-slots` (`slot_00..slot_99`) Normal vs Master Quest mapping and `modstore/` sync.
"""
from __future__ import annotations

import contextlib
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import time
import tomllib
from typing import Any, Callable, Dict, Iterable, Iterator, List, Mapping, Optional, Sequence, Tuple

MOD_SCHEMA_URL = "https://longshot.magicbean.dev/schemas/mod.schema.json"
EDIT_LOCK_FILENAME = ".longshot-edit.lock"
SAVE_TRANSFER_LOCK_FILENAME = ".longshot-save-transfer.lock"
OLD_LOCK_HELD_SECS = 30
PROFILE_MAX_BYTES = 1 << 20
DEFAULT_ACCOUNT_UID = "5a3c9e1f0b7d24680000000000000001"
MIDNA_COMPAT_OVERLAY_FOLDER = "zz_Midna_Compat_Overlay"
MIDNA_COMPAT_OVERLAY_ID = "impshot/zz_midna_compat_overlay"
MIDNA_COMPAT_OVERLAY_IDS = frozenset({"impshot/zz_midna_compat_overlay", "local/zz_midna_compat_overlay"})
MIDNA_OVERLAY_MANIFEST_FILENAME = "midna_overlay_manifest.json"

BUILDER_EXE_NAMES_WIN = (
    "Longshot.exe",
    "longshot.exe",
    "longshot-builder.exe",
    "ImpShot.exe",
)
BUILDER_EXE_NAMES_POSIX = (
    "Longshot",
    "Longshot.x86_64",
    "longshot.x86_64",
    "longshot-builder",
)

_ID_CLEAN_RE = re.compile(r"[^a-z0-9._-]+")
_ID_SEP_RUN_RE = re.compile(r"[._-]{2,}")
_RESERVED_OWNERS = {"longshot", "system"}


# ---------------------------------------------------------------------------
# Strict Longshot 4.0.0 mod IDs, versions, & mod.toml reading/writing
# ---------------------------------------------------------------------------

def sanitize_mod_id_segment(raw: str, default: str = "mod") -> str:
    """Normalize a string into a valid Longshot 4.0.0 `mod.toml` ID half (`1..64` chars).

    Rules (`docs/modding/manifest.md#ids`):
    - Lowercase `a-z`, `0-9`, `.`, `_`, `-` only.
    - Starts and ends with `[a-z0-9]`.
    - No two consecutive `.`, `_`, or `-` characters.
    - Length 1..64.
    """
    s = (raw or "").strip().lower()
    if s.startswith("local~"):
        s = s[len("local~"):]
    s = _ID_CLEAN_RE.sub("_", s)
    s = _ID_SEP_RUN_RE.sub("_", s)
    s = s.strip("._-")
    if not s:
        s = default
    if len(s) > 64:
        digest = hashlib.sha256(s.encode("utf-8")).hexdigest()[:8]
        head = s[:55].rstrip("._-") or default
        s = f"{head}_{digest}"
    s = _ID_SEP_RUN_RE.sub("_", s).strip("._-")
    return s or default


def is_valid_mod_id_segment(seg: str) -> bool:
    if not seg or len(seg) > 64:
        return False
    if seg != seg.lower():
        return False
    if not (seg[0].isalnum() and seg[-1].isalnum()):
        return False
    if any(ch not in "abcdefghijklmnopqrstuvwxyz0123456789._-" for ch in seg):
        return False
    if _ID_SEP_RUN_RE.search(seg):
        return False
    return True


def is_valid_mod_id(mod_id: str, *, allow_reserved: bool = False) -> bool:
    if not isinstance(mod_id, str) or mod_id.count("/") != 1:
        return False
    owner, name = mod_id.split("/", 1)
    if not allow_reserved and owner in _RESERVED_OWNERS:
        return False
    return is_valid_mod_id_segment(owner) and is_valid_mod_id_segment(name)


def make_mod_id(folder_or_name: str, *, owner: str = "local") -> str:
    clean_owner = sanitize_mod_id_segment(owner, default="local")
    if clean_owner in _RESERVED_OWNERS:
        clean_owner = "local"
    clean_name = sanitize_mod_id_segment(folder_or_name, default="mod")
    return f"{clean_owner}/{clean_name}"


def normalize_mod_version(version: str = "1.0.0") -> str:
    """Coerce any version string into strict `major.minor.patch` (`0..65535`, no prerelease)."""
    nums = [int(m) for m in re.findall(r"\d+", str(version or ""))[:3]]
    while len(nums) < 3:
        nums.append(0)
    clamped = [max(0, min(65535, n)) for n in nums[:3]]
    return f"{clamped[0]}.{clamped[1]}.{clamped[2]}"


def _toml_quote(value: str) -> str:
    cleaned = "".join(ch for ch in str(value or "") if ord(ch) >= 32 and ord(ch) != 127)
    return json.dumps(cleaned, ensure_ascii=False)


def format_mod_toml(
    *,
    mod_id: str,
    name: str,
    version: str = "1.0.0",
    order: str = "normal",
    description: str = "",
    author: str = "",
    license_spdx: str = "",
    api: Optional[str] = None,
    runtime: Optional[str] = None,
    entry: Optional[str] = None,
    content: Optional[str] = None,
    permissions: Sequence[str] = (),
    dependencies: Sequence[str] = (),
    saves: str = "shared",
) -> str:
    """Render a schema-valid Longshot 4.0.0 `mod.toml` document."""
    if not is_valid_mod_id(mod_id):
        owner, _, slug = str(mod_id or "").partition("/")
        mod_id = make_mod_id(slug or owner or name, owner=owner if owner else "local")
    clean_name = "".join(ch for ch in str(name or "").strip() if ord(ch) >= 32 and ord(ch) != 127)
    while len(clean_name.encode("utf-8")) > 128:
        clean_name = clean_name[:-1]
    if not clean_name:
        clean_name = mod_id.split("/", 1)[-1]
    clean_ver = normalize_mod_version(version)

    lines = [
        f"#:schema {MOD_SCHEMA_URL}",
        f"id = {_toml_quote(mod_id)}",
        f"name = {_toml_quote(clean_name)}",
        f"version = {_toml_quote(clean_ver)}",
    ]
    if author:
        lines.append(f"author = {_toml_quote(author[:128])}")
    if license_spdx:
        lines.append(f"license = {_toml_quote(license_spdx[:128])}")
    if description:
        clean_desc = "".join(ch for ch in description if ord(ch) >= 32 and ord(ch) != 127)[:1024]
        if clean_desc:
            lines.append(f"description = {_toml_quote(clean_desc)}")
    if api:
        lines.append(f"api = {_toml_quote(api)}")
    if runtime:
        lines.append(f"runtime = {_toml_quote(runtime)}")
    if entry:
        lines.append(f"entry = {_toml_quote(entry)}")
    if content:
        lines.append(f"content = {_toml_quote(content)}")
    if order == "last":
        lines.append('order = "last"')
    if saves == "separate":
        lines.append('saves = "separate"')
    if permissions:
        dedup_perms = list(dict.fromkeys(str(p) for p in permissions if p))
        if dedup_perms:
            rendered = ", ".join(_toml_quote(p) for p in dedup_perms)
            lines.append(f"permissions = [{rendered}]")
    if dependencies:
        dedup_deps = list(dict.fromkeys(str(d) for d in dependencies if d))
        if dedup_deps:
            rendered = ", ".join(_toml_quote(d) for d in dedup_deps)
            lines.append(f"dependencies = [{rendered}]")
    return "\n".join(lines) + "\n"


def read_mod_toml(mod_dir: Path | str) -> Optional[Dict[str, Any]]:
    p = Path(mod_dir) / "mod.toml"
    if not p.is_file():
        return None
    try:
        raw = p.read_text(encoding="utf-8-sig")
        data = tomllib.loads(raw)
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def write_mod_toml(
    mod_dir: Path | str,
    *,
    mod_id: str,
    name: str,
    version: str = "1.0.0",
    order: str = "normal",
    description: str = "",
    author: str = "",
    license_spdx: str = "",
    api: Optional[str] = None,
    permissions: Sequence[str] = (),
) -> Path:
    """Atomically write `mod.toml` inside `mod_dir` without touching `romfs/`."""
    d = Path(mod_dir)
    d.mkdir(parents=True, exist_ok=True)
    text = format_mod_toml(
        mod_id=mod_id,
        name=name,
        version=version,
        order=order,
        description=description,
        author=author,
        license_spdx=license_spdx,
        api=api,
        permissions=permissions,
    )
    target = d / "mod.toml"
    fd, tmp_name = tempfile.mkstemp(prefix=".mod_toml_", suffix=".tmp", dir=str(d))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, str(target))
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)
        raise
    return target


def infer_mod_identity(mod_dir: Path | str, *, default_order: str = "normal") -> Tuple[str, str, str]:
    """Return `(mod_id, display_name, order)` for a folder in `mods/`.

    Prefers an existing `mod.toml`; falls back to legacy `mod.json` (and upgrades it with a
    sibling `mod.toml` when safe); otherwise uses Longshot 4.0.0's bare emulator folder slug
    `local/<folder_name_lower_or_slug>`.
    """
    d = Path(mod_dir)
    folder_name = d.name
    manifest = read_mod_toml(d)
    if manifest and isinstance(manifest.get("id"), str) and is_valid_mod_id(manifest["id"]):
        m_name = str(manifest.get("name") or folder_name)
        m_order = "last" if manifest.get("order") == "last" else "normal"
        return manifest["id"], m_name, m_order

    legacy_json = d / "mod.json"
    if legacy_json.is_file():
        try:
            legacy = json.loads(legacy_json.read_text(encoding="utf-8-sig"))
            if isinstance(legacy, dict) and isinstance(legacy.get("id"), str) and is_valid_mod_id(legacy["id"]):
                l_id = legacy["id"]
                l_name = str(legacy.get("name") or folder_name)
                l_ver = normalize_mod_version(str(legacy.get("version") or "1.0.0"))
                has_exefs = (d / "exefs").is_dir()
                has_cheats = (d / "cheats").is_dir()
                low_fn = folder_name.lower()
                inferred_order = (
                    "last"
                    if (
                        default_order == "last"
                        or low_fn in ("merged_zelda_rando", "local~merged_zelda_rando", "impshot_seed", "zz_midna_compat_overlay")
                        or low_fn.startswith("oot_randomizer_")
                    )
                    else "normal"
                )
                if not has_cheats:
                    perms = ["exefs"] if has_exefs else []
                    with contextlib.suppress(OSError):
                        write_mod_toml(
                            d,
                            mod_id=l_id,
                            name=l_name,
                            version=l_ver,
                            order=inferred_order,
                            permissions=perms,
                        )
                    return l_id, l_name, inferred_order
        except Exception:
            pass

    return make_mod_id(folder_name, owner="local"), folder_name, default_order


def upgrade_legacy_mods_in_dir(mods_dir: Path | str) -> List[str]:
    """Ensure any legacy `mod.json` folders in `mods_dir` gain a valid sibling `mod.toml`."""
    mroot = Path(mods_dir)
    if not mroot.is_dir():
        return []
    upgraded: List[str] = []
    try:
        entries = sorted(mroot.iterdir(), key=lambda p: p.name.lower())
    except OSError:
        return []
    for entry in entries:
        if not entry.is_dir() or entry.name.startswith("."):
            continue
        if (entry / "mod.toml").is_file() or not (entry / "mod.json").is_file():
            continue
        infer_mod_identity(entry)
        if (entry / "mod.toml").is_file():
            upgraded.append(entry.name)
    return upgraded


# ---------------------------------------------------------------------------
# Advisory Locks (`.longshot-edit.lock` & `.longshot-save-transfer.lock`)
# & In-Place `profile.json` / `trust.json` Persistence
# ---------------------------------------------------------------------------

def _try_flock_exclusive(fd: int) -> bool:
    if os.name == "nt":
        import msvcrt
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            return True
        except OSError:
            return False
    else:
        import fcntl
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            return False


def _funlock(fd: int) -> None:
    if os.name == "nt":
        import msvcrt
        with contextlib.suppress(OSError):
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    else:
        import fcntl
        with contextlib.suppress(OSError):
            fcntl.flock(fd, fcntl.LOCK_UN)


def _old_style_lock_held(text: str, now_epoch: int) -> bool:
    parts = text.split()
    if len(parts) != 2:
        return False
    try:
        pid = int(parts[0])
        at = int(parts[1])
    except ValueError:
        return False
    if pid <= 0 or pid == os.getpid():
        return False
    age = now_epoch - at
    return 0 <= age <= OLD_LOCK_HELD_SECS


@contextlib.contextmanager
def profile_edit_lock(profile_dir: Path | str, timeout: float = 2.0) -> Iterator[Path]:
    """Acquire `<profile>/.longshot-edit.lock` identically to `LongshotLauncher` / `launcher-profile`."""
    pdir = Path(profile_dir)
    pdir.mkdir(parents=True, exist_ok=True)
    lock_path = pdir / EDIT_LOCK_FILENAME
    deadline = time.monotonic() + max(0.05, float(timeout))

    while True:
        flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0)
        fd = os.open(str(lock_path), flags, 0o600)
        acquired = False
        try:
            if _try_flock_exclusive(fd):
                os.lseek(fd, 0, os.SEEK_SET)
                held_raw = os.read(fd, 128).decode("utf-8", "ignore")
                now_sec = int(time.time())
                if not _old_style_lock_held(held_raw, now_sec):
                    token = f"{os.getpid()} {now_sec}"
                    os.lseek(fd, 0, os.SEEK_SET)
                    os.ftruncate(fd, 0)
                    os.write(fd, token.encode("ascii"))
                    if os.name == "nt":
                        acquired = True
                    else:
                        try:
                            disk_txt = lock_path.read_text(encoding="utf-8", errors="ignore")
                        except OSError:
                            disk_txt = ""
                        if disk_txt == token:
                            acquired = True
                        else:
                            with contextlib.suppress(OSError):
                                os.ftruncate(fd, 0)
            if acquired:
                try:
                    yield lock_path
                finally:
                    with contextlib.suppress(OSError):
                        os.lseek(fd, 0, os.SEEK_SET)
                        os.ftruncate(fd, 0)
                    _funlock(fd)
                    with contextlib.suppress(OSError):
                        os.close(fd)
                return
        finally:
            if not acquired:
                _funlock(fd)
                with contextlib.suppress(OSError):
                    os.close(fd)

        if time.monotonic() >= deadline:
            raise TimeoutError(f"Another process is editing Longshot profile: {pdir}")
        time.sleep(0.015)


def resolve_save_lock_owner_dir(save_or_profile_path: Path | str) -> Path:
    """Locate the profile/owner directory where `.longshot-save-transfer.lock` lives.

    Matches `LongshotLauncher/src/players/saves.rs:250-260`:
    walk ancestors for `saves`, else `save` or `save-work`, and take its parent.
    """
    target = Path(save_or_profile_path).resolve()
    if (target / "profile.json").is_file() or (target / "saves").is_dir():
        return target
    for anc in (target, *target.parents):
        if anc.name == "saves" and anc.parent != anc:
            return anc.parent
    for anc in (target, *target.parents):
        if anc.name.lower() in ("save", "save-work") and anc.parent != anc:
            if anc.parent.name == "saves" and anc.parent.parent != anc.parent:
                return anc.parent.parent
            return anc.parent
    return target if target.is_dir() else target.parent


@contextlib.contextmanager
def save_transfer_lock(save_or_profile_path: Path | str, timeout: float = 2.0) -> Iterator[Path]:
    """Acquire `<owner>/.longshot-save-transfer.lock` across staged save swaps."""
    owner = resolve_save_lock_owner_dir(save_or_profile_path)
    owner.mkdir(parents=True, exist_ok=True)
    lock_path = owner / SAVE_TRANSFER_LOCK_FILENAME
    if lock_path.is_symlink():
        raise RuntimeError(f"Refusing symlink save transfer lock: {lock_path}")

    deadline = time.monotonic() + max(0.05, float(timeout))
    while True:
        flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0)
        fd = os.open(str(lock_path), flags, 0o600)
        locked = _try_flock_exclusive(fd)
        if locked:
            try:
                yield lock_path
            finally:
                _funlock(fd)
                with contextlib.suppress(OSError):
                    os.close(fd)
            return
        with contextlib.suppress(OSError):
            os.close(fd)
        if time.monotonic() >= deadline:
            raise TimeoutError(f"Longshot saves are busy (locked at {lock_path}). Quit Longshot before switching saves.")
        time.sleep(0.02)


def write_file_in_place(path: Path | str, data: bytes) -> None:
    """Write `data` to `path` in-place (preserving inode!) with `<path>.bak` crash backup.

    Matches `launcher_profile::write_in_place` (`builder/crates/launcher-profile/src/file.rs:183-194`)
    so sandboxed `longshot-game` instances retain a valid inode handle on `profile.json`.
    """
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    bak = Path(str(target) + ".bak")

    with open(bak, "wb") as bf:
        bf.write(data)
        bf.flush()
        os.fsync(bf.fileno())

    flags = os.O_WRONLY | os.O_CREAT | getattr(os, "O_BINARY", 0)
    fd = os.open(str(target), flags, 0o644)
    try:
        os.lseek(fd, 0, os.SEEK_SET)
        view = memoryview(data)
        written = 0
        while written < len(data):
            written += os.write(fd, view[written:])
        os.ftruncate(fd, len(data))
        os.fsync(fd)
    finally:
        os.close(fd)

    with contextlib.suppress(OSError):
        bak.unlink()


def _parse_profile_json_strict(text: str) -> Dict[str, Any]:
    stripped = text.lstrip("\ufeff")
    seen_keys: set[str] = set()

    def _no_dupes(pairs: List[Tuple[str, Any]]) -> Dict[str, Any]:
        obj: Dict[str, Any] = {}
        for k, v in pairs:
            if k in seen_keys and len(obj) == len(seen_keys):
                pass
            obj[k] = v
        if len(obj) != len(pairs):
            raise ValueError("Duplicate keys in profile.json")
        return obj

    # Check top-level duplicate keys only (nested objects may reuse key names across objects).
    def _pairs_hook(pairs: List[Tuple[str, Any]]) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        for k, v in pairs:
            if k in out:
                raise ValueError(f"Duplicate key {k!r} in profile.json")
            out[k] = v
        return out

    doc = json.loads(stripped, object_pairs_hook=_pairs_hook)
    if not isinstance(doc, dict):
        raise ValueError("profile.json must contain a JSON object")
    v = doc.get("v")
    if v is not None:
        if type(v) is not int or v < 1:
            raise ValueError(f"Invalid profile.json version: {v!r}")
        if v > 1:
            raise ValueError(f"Unsupported newer profile.json version v={v}; refusing to overwrite")
    return doc


def read_profile_json(profile_dir: Path | str) -> Dict[str, Any]:
    p = Path(profile_dir) / "profile.json"
    if not p.is_file():
        return {"v": 1}
    raw_bytes = p.read_bytes()
    if len(raw_bytes) >= PROFILE_MAX_BYTES:
        raise ValueError("profile.json exceeds 1 MiB limit")
    return _parse_profile_json_strict(raw_bytes.decode("utf-8"))


def update_profile_json(
    profile_dir: Path | str,
    mutator: Callable[[Dict[str, Any]], None],
    *,
    timeout: float = 2.0,
) -> Dict[str, Any]:
    """Read-modify-write `<profile>/profile.json` under `.longshot-edit.lock` in-place.

    Preserves key order and every unknown key (`"impshot"`, `"upscalers"`, `"licenses"`,
    `"save_names"`, `"mods_recorded"`, per-mod `"granted"`, etc.).
    """
    pdir = Path(profile_dir)
    pfile = pdir / "profile.json"
    with profile_edit_lock(pdir, timeout=timeout):
        if pfile.is_file():
            raw_bytes = pfile.read_bytes()
            if len(raw_bytes) >= PROFILE_MAX_BYTES:
                raise ValueError("profile.json exceeds 1 MiB limit")
            doc = _parse_profile_json_strict(raw_bytes.decode("utf-8"))
        else:
            doc = {"v": 1}
        if "v" not in doc:
            doc = {"v": 1, **doc}
        mutator(doc)
        encoded = (json.dumps(doc, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
        write_file_in_place(pfile, encoded)
        return doc


@dataclass(frozen=True)
class ProfileModSpec:
    mod_id: str
    rel_path: str          # e.g. "mods/OoT_Randomizer_..."
    enabled: bool = True
    order: str = "normal"  # "normal" or "last"


def sync_profile_mods(
    profile_dir: Path | str,
    specs: Sequence[ProfileModSpec],
    *,
    remove_ids: Iterable[str] = (),
    remove_paths: Iterable[str] = (),
    nup_path: Optional[str] = None,
    timeout: float = 2.0,
) -> Dict[str, Any]:
    """Synchronize manual mod entries in `<profile>/profile.json["mods"]` safely.

    - Preserves source mods (`{"id", "version", "hash", "on"}`) and unknown entry keys (`"granted"`).
    - Removes any `"copied": true` marker on entries whose state we explicitly manage.
    - Enforces Longshot 4.0.0's `order = "last"` group boundary so all `order = "last"` mods
      sit at the bottom of `profile.json["mods"]` (where bottom wins VFS conflicts).
    """
    pdir = Path(profile_dir)
    rm_ids = {str(x) for x in remove_ids if x}
    rm_paths = {str(x).replace("\\", "/") for x in remove_paths if x}
    upgrade_legacy_mods_in_dir(pdir / "mods")

    def _mutate(doc: Dict[str, Any]) -> None:
        if nup_path and not doc.get("game") and Path(nup_path).is_file():
            doc["game"] = str(Path(nup_path).resolve())

        raw_mods = doc.get("mods")
        existing_list: List[Dict[str, Any]] = (
            [dict(item) for item in raw_mods if isinstance(item, dict) and isinstance(item.get("id"), str)]
            if isinstance(raw_mods, list)
            else []
        )

        by_id: Dict[str, Dict[str, Any]] = {}
        by_path: Dict[str, Dict[str, Any]] = {}
        for ent in existing_list:
            by_id[ent["id"]] = ent
            if isinstance(ent.get("path"), str):
                by_path[ent["path"].replace("\\", "/")] = ent

        spec_ids = {s.mod_id for s in specs}
        spec_paths = {s.rel_path.replace("\\", "/") for s in specs}

        kept_unmanaged_normal: List[Dict[str, Any]] = []
        kept_unmanaged_last: List[Dict[str, Any]] = []
        for ent in existing_list:
            eid = ent["id"]
            epath = ent.get("path", "").replace("\\", "/") if isinstance(ent.get("path"), str) else ""
            if eid in rm_ids or (epath and epath in rm_paths):
                continue
            if eid in spec_ids or (epath and epath in spec_paths):
                continue
            is_last = False
            if epath.startswith("mods/"):
                cand_dir = pdir / epath
                mt = read_mod_toml(cand_dir)
                if mt and mt.get("order") == "last":
                    is_last = True
            if is_last:
                kept_unmanaged_last.append(ent)
            else:
                kept_unmanaged_normal.append(ent)

        managed_normal: List[Dict[str, Any]] = []
        managed_last: List[Dict[str, Any]] = []
        for s in specs:
            norm_rel = s.rel_path.replace("\\", "/")
            prior = by_id.get(s.mod_id) or by_path.get(norm_rel) or {}
            merged = dict(prior)
            merged["id"] = s.mod_id
            merged["path"] = norm_rel
            merged["on"] = bool(s.enabled)
            merged.pop("copied", None)
            if s.order == "last":
                managed_last.append(merged)
            else:
                managed_normal.append(merged)

        doc["mods"] = kept_unmanaged_normal + managed_normal + kept_unmanaged_last + managed_last

    return update_profile_json(pdir, _mutate, timeout=timeout)


def register_single_mod_in_profile(
    mods_dir: Path | str,
    mod_folder_name: str,
    *,
    mod_id: str,
    name: str,
    order: str = "last",
    enabled: bool = True,
    disable_other_seeds: bool = False,
    nup_path: Optional[str] = None,
) -> Optional[Path]:
    """Write `mod.toml` inside `<mods_dir>/<mod_folder_name>` and, if inside a Longshot profile,
    register it in `<profile>/profile.json["mods"]` under `.longshot-edit.lock`.
    """
    mdir = Path(mods_dir)
    mod_dir = mdir / mod_folder_name
    if mod_dir.is_dir():
        write_mod_toml(mod_dir, mod_id=mod_id, name=name, order=order)

    profile_dir = profile_dir_for_mods(mdir)
    if profile_dir is None:
        return None

    def _mutate(doc: Dict[str, Any]) -> None:
        if nup_path and not doc.get("game") and Path(nup_path).is_file():
            doc["game"] = str(Path(nup_path).resolve())
        raw_mods = doc.get("mods")
        items: List[Dict[str, Any]] = (
            [dict(x) for x in raw_mods if isinstance(x, dict) and isinstance(x.get("id"), str)]
            if isinstance(raw_mods, list)
            else []
        )
        rel_path = f"mods/{mod_folder_name}"
        found = False
        normals: List[Dict[str, Any]] = []
        lasts: List[Dict[str, Any]] = []

        for ent in items:
            eid = ent["id"]
            epath = str(ent.get("path") or "").replace("\\", "/")
            if eid == mod_id or epath == rel_path:
                ent = dict(ent)
                ent["id"] = mod_id
                ent["path"] = rel_path
                ent["on"] = bool(enabled)
                ent.pop("copied", None)
                found = True
                (lasts if order == "last" else normals).append(ent)
                continue
            if disable_other_seeds and (
                eid.startswith("local/oot_randomizer_")
                or epath.startswith("mods/OoT_Randomizer_")
            ):
                ent = dict(ent)
                ent["on"] = False
            is_ent_last = False
            if epath.startswith("mods/"):
                mt = read_mod_toml(profile_dir / epath)
                if mt and mt.get("order") == "last":
                    is_ent_last = True
            (lasts if is_ent_last else normals).append(ent)

        if not found:
            new_ent = {"id": mod_id, "path": rel_path, "on": bool(enabled)}
            (lasts if order == "last" else normals).append(new_ent)

        doc["mods"] = normals + lasts

    update_profile_json(profile_dir, _mutate)
    return profile_dir


# ---------------------------------------------------------------------------
# Longshot 4.0.0 Port, Builder, Profile, & Sandbox Launch Resolution
# ---------------------------------------------------------------------------

def profile_dir_for_mods(mods_dir: Path | str | None) -> Optional[Path]:
    """Return `<profile>` when `mods_dir` is `<profile>/mods` of a Longshot profile."""
    if not mods_dir:
        return None
    p = Path(mods_dir)
    if p.name.lower() != "mods":
        if (p / "profile.json").is_file():
            return p
        return None
    parent = p.parent
    if (parent / "profile.json").is_file() or (parent / "settings" / "settings.toml").is_file():
        return parent
    if parent.parent.name.lower() == "profiles" and parent.is_dir():
        return parent
    return None


def _is_v4_version_dir(cand: Path) -> bool:
    """Pure, non-recursive check for a Longshot 4.0.0+ version/build directory."""
    if not cand.is_dir():
        return False
    if (cand / "longshot_build.json").is_file():
        return True
    if (cand / "longshot-game").is_file() or (cand / "longshot-game.exe").is_file():
        return True
    if (
        (cand / "data" / "image.bin").is_file()
        and not (cand / "bin" / "longshot").is_file()
        and not (cand / "bin" / "longshot.exe").is_file()
    ):
        return True
    builds_dir = cand / "builds"
    if builds_dir.is_dir():
        with contextlib.suppress(OSError):
            for sub in builds_dir.iterdir():
                if not sub.is_dir():
                    continue
                if (
                    (sub / "longshot_build.json").is_file()
                    or (sub / "longshot-game").is_file()
                    or (sub / "longshot-game.exe").is_file()
                    or (sub / "data" / "image.bin").is_file()
                ):
                    return True
            if any((cand / m).is_file() for m in ("version.json", "longshot_release.json", "source.json", "launcher-instance.json")):
                has_legacy_bin = any(
                    (sub / "bin" / n).is_file()
                    for sub in builds_dir.iterdir()
                    if sub.is_dir()
                    for n in ("longshot", "longshot.exe")
                )
                if not has_legacy_bin and _builder_in_version_dir(cand) is not None:
                    return True
    return False


def is_longshot_v4_port(folder: Path | str | None) -> bool:
    """True when `folder` belongs to a Longshot 4.0.0+ supervised build/version/profile layout.

    Distinguishes 4.0.0 (`longshot_build.json`, `builds/<stamp>/longshot-game[.exe]`,
    `builds/<stamp>/data/image.bin`, `<profile>/settings/settings.toml`, or a builder root
    without legacy `bin/longshot[.exe]`) from Legacy v3.2.0 (`bin/longshot[.exe]` + `image.bin` + `romfs/`).
    """
    if not folder:
        return False
    p = Path(folder)
    if not p.exists():
        return False
    if p.is_file():
        low_n = p.name.lower()
        if low_n in ("longshot-game", "longshot-game.exe", "longshot-builder", "longshot-builder.exe"):
            return True
        p = p.parent

    prof = profile_dir_for_mods(p) or (p if (p / "profile.json").is_file() else None)
    if prof is not None:
        if (prof / "settings" / "settings.toml").is_file() or (prof / EDIT_LOCK_FILENAME).exists():
            return True
        mods_sub = prof / "mods"
        if mods_sub.is_dir():
            with contextlib.suppress(OSError):
                if any((m / "mod.toml").is_file() for m in mods_sub.iterdir() if m.is_dir()):
                    return True
        pref_ver = ""
        with contextlib.suppress(Exception):
            pref_ver = str(read_profile_json(prof).get("version") or "")
        if prof.parent.name.lower() == "profiles":
            if _discover_builder_from_launcher_home(prof.parent.parent, pref_ver) is not None:
                return True
        if _is_v4_version_dir(prof.parent):
            return True

    for cand in (p, p.parent, p.parent.parent):
        if _is_v4_version_dir(cand):
            return True
    return False


def _builder_in_version_dir(ver_dir: Path) -> Optional[Path]:
    if not ver_dir.is_dir():
        return None
    names = BUILDER_EXE_NAMES_WIN if os.name == "nt" else (*BUILDER_EXE_NAMES_POSIX, *BUILDER_EXE_NAMES_WIN)
    for name in names:
        cand = ver_dir / name
        if cand.is_file():
            # Never mistake a legacy standalone port root (`longshot.exe` + `image.bin` + `romfs/`) for a 4.0 builder!
            if (ver_dir / "image.bin").is_file() and (ver_dir / "romfs").is_dir() and not (ver_dir / "builds").is_dir():
                continue
            return cand
    return None


def _discover_builder_from_launcher_home(data_home: Path, preferred_version: str = "") -> Optional[Path]:
    versions_dir = data_home / "versions"
    if not versions_dir.is_dir():
        return None
    try:
        subdirs = [d for d in versions_dir.iterdir() if d.is_dir() and not d.name.startswith(".")]
    except OSError:
        return None
    if preferred_version:
        for d in subdirs:
            if d.name == preferred_version and _is_v4_version_dir(d):
                hit = _builder_in_version_dir(d)
                if hit is not None:
                    return hit
            vjson = d / "version.json"
            if vjson.is_file() and _is_v4_version_dir(d):
                with contextlib.suppress(Exception):
                    vdoc = json.loads(vjson.read_text(encoding="utf-8"))
                    if preferred_version in (str(vdoc.get("name") or ""), str(vdoc.get("tag") or ""), str(vdoc.get("id") or "")):
                        hit = _builder_in_version_dir(d)
                        if hit is not None:
                            return hit
    subdirs.sort(key=lambda d: d.stat().st_mtime if d.exists() else 0.0, reverse=True)
    for d in subdirs:
        if _is_v4_version_dir(d):
            hit = _builder_in_version_dir(d)
            if hit is not None:
                return hit
    return None


def find_longshot_v4_builder(hint: Path | str | None) -> Optional[Path]:
    """Locate the Longshot 4.0.0 builder/supervisor binary (`Longshot[.exe]` / `Longshot.x86_64`)."""
    env_builder = (os.environ.get("LONGSHOT_BUILDER_EXE") or "").strip()
    if env_builder and Path(env_builder).is_file():
        return Path(env_builder).resolve()

    if hint is not None:
        raw_hint = str(hint).strip()
        if not raw_hint:
            return None
        p = Path(raw_hint)
        if p.is_file():
            low = p.name.lower()
            if low in ("longshot-game", "longshot-game.exe"):
                # Typical `<ver>/builds/<stamp>/longshot-game` -> `<ver>/Longshot`
                for anc in (p.parent, p.parent.parent, p.parent.parent.parent):
                    hit = _builder_in_version_dir(anc)
                    if hit is not None:
                        return hit
            elif _is_v4_version_dir(p.parent):
                hit = _builder_in_version_dir(p.parent)
                if hit is not None:
                    return hit
            p = p.parent

        prof = profile_dir_for_mods(p) or (p if (p / "profile.json").is_file() else None)
        if prof is not None:
            pref_ver = ""
            with contextlib.suppress(Exception):
                pref_ver = str(read_profile_json(prof).get("version") or "")
            # `<data_home>/profiles/<id>` -> `<data_home>/versions/<ver>`
            if prof.parent.name.lower() == "profiles":
                hit = _discover_builder_from_launcher_home(prof.parent.parent, pref_ver)
                if hit is not None:
                    return hit
            # Standalone `<version>/profile` -> `<version>/Longshot`
            hit = _builder_in_version_dir(prof.parent)
            if hit is not None and _is_v4_version_dir(prof.parent):
                return hit

        for anc in (p, p.parent, p.parent.parent, p.parent.parent.parent):
            if anc.is_dir() and _is_v4_version_dir(anc):
                hit = _builder_in_version_dir(anc)
                if hit is not None:
                    return hit
        return None

    # Standard XDG / AppData launcher homes (only when hint is None!)
    cand_homes: List[Path] = []
    if sys.platform.startswith("linux"):
        xdg = Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share"))
        cand_homes.extend([xdg / "impshot", xdg / "longshot"])
    elif os.name == "nt":
        for ev in ("LOCALAPPDATA", "APPDATA"):
            raw = os.environ.get(ev)
            if raw:
                cand_homes.extend([Path(raw) / "ImpShotLauncher", Path(raw) / "impshot", Path(raw) / "Longshot"])
    for home in cand_homes:
        hit = _discover_builder_from_launcher_home(home)
        if hit is not None:
            return hit
    return None


def resolve_longshot_profile_dir(
    hint: Path | str | None = None,
    *,
    builder_exe: Path | str | None = None,
    create_standalone: bool = False,
    nup_path: Optional[str] = None,
) -> Optional[Path]:
    """Resolve the active Longshot 4.0.0 profile folder for `hint` / `builder_exe`."""
    if hint:
        hp = Path(hint)
        prof = profile_dir_for_mods(hp) or (hp if (hp / "profile.json").is_file() else None)
        if prof is not None:
            return prof

    env_prof = (os.environ.get("LONGSHOT_PROFILE") or os.environ.get("LONGSHOT_PROFILE_DIR") or "").strip()
    if env_prof:
        ep = Path(env_prof).expanduser()
        if ep.is_dir():
            return ep

    if builder_exe:
        bp = Path(builder_exe).resolve()
        vdir = bp.parent
        # Check `launcher-instance.json` beside builder (written by LongshotLauncher v2 / ImpShot-Launcher)
        inst = vdir / "launcher-instance.json"
        if inst.is_file():
            with contextlib.suppress(Exception):
                idoc = json.loads(inst.read_text(encoding="utf-8"))
                profs_root = Path(str(idoc.get("profiles") or ""))
                if profs_root.is_dir():
                    cur_id = "default"
                    lset = profs_root.parent / "launcher" / "launcher-settings.json"
                    if lset.is_file():
                        with contextlib.suppress(Exception):
                            sdoc = json.loads(lset.read_text(encoding="utf-8"))
                            cur_id = str(sdoc.get("currentProfile") or sdoc.get("startupProfile") or "default")
                    if (profs_root / cur_id).is_dir():
                        return profs_root / cur_id
                    if (profs_root / "default").is_dir():
                        return profs_root / "default"
        # Check `<data_home>/versions/<id>` -> `<data_home>/profiles/default`
        if vdir.parent.name.lower() == "versions":
            profs_root = vdir.parent.parent / "profiles"
            if (profs_root / "default").is_dir():
                return profs_root / "default"
        # Standalone `<version>/profile` beside `builds/`
        standalone_prof = vdir / "profile"
        if standalone_prof.is_dir():
            return standalone_prof
        if create_standalone:
            (standalone_prof / "mods").mkdir(parents=True, exist_ok=True)
            (standalone_prof / "saves" / "save").mkdir(parents=True, exist_ok=True)
            (standalone_prof / "saves" / "save-work").mkdir(parents=True, exist_ok=True)
            update_profile_json(
                standalone_prof,
                lambda doc: doc.update({"name": doc.get("name") or "Default", **({"game": str(Path(nup_path).resolve())} if nup_path and Path(nup_path).is_file() else {})}),
            )
            return standalone_prof
    return None


@dataclass(frozen=True)
class LongshotLaunchPlan:
    argv: List[str]
    cwd: Path
    is_v4: bool
    binary: Path
    profile_dir: Optional[Path] = None


def build_launch_plan(
    binary_or_port: Path | str,
    *,
    mods_dir: Optional[Path | str] = None,
    profile_dir: Optional[Path | str] = None,
    nup_path: Optional[str] = None,
    extra_sets: Sequence[str] = (),
    safe_start: bool = False,
) -> LongshotLaunchPlan:
    """Construct the exact process launch plan for Longshot 4.0.0 (`play --profile`) or Legacy v3.x.

    On Longshot 4.0.0, NEVER invokes `longshot-game[.exe]` directly (which exits 1 without
    `LONGSHOT_BUILDER_CHANNEL`), instead invoking `<builder> play --profile <profile_dir>`.
    """
    target = Path(binary_or_port)
    hint_for_v4 = Path(profile_dir) if profile_dir else (Path(mods_dir) if mods_dir else target)

    if is_longshot_v4_port(target) or is_longshot_v4_port(hint_for_v4):
        builder = find_longshot_v4_builder(target) or find_longshot_v4_builder(hint_for_v4)
        if builder is None:
            raise FileNotFoundError(
                "Longshot 4.0.0 requires the top-level Longshot builder executable (Longshot / Longshot.exe) "
                "to supervise longshot-game, but no builder executable was found."
            )
        prof = (
            Path(profile_dir)
            if profile_dir
            else resolve_longshot_profile_dir(
                mods_dir or target,
                builder_exe=builder,
                create_standalone=True,
                nup_path=nup_path,
            )
        )
        argv = [str(builder), "play"]
        if prof is not None:
            argv.extend(["--profile", str(prof)])
        if safe_start:
            argv.append("--safe-start")
        for item in extra_sets:
            if item:
                argv.extend(["--set", str(item)])
        return LongshotLaunchPlan(
            argv=argv,
            cwd=builder.parent,
            is_v4=True,
            binary=builder,
            profile_dir=prof,
        )

    exe = target
    if exe.is_dir():
        from oot_rando.pc_port import port_exe
        resolved = port_exe(exe)
        if resolved is None:
            raise FileNotFoundError(f"No Longshot executable found in {exe}")
        exe = resolved
    launch_cwd = exe.parent.parent if exe.parent.name.lower() == "bin" else exe.parent
    return LongshotLaunchPlan(
        argv=[str(exe)],
        cwd=launch_cwd,
        is_v4=False,
        binary=exe,
        profile_dir=Path(profile_dir) if profile_dir else None,
    )


def prepare_zero_copy_sandbox_profile(
    *,
    workspace_dir: Path | str,
    source_profile_dir: Optional[Path | str] = None,
    nup_path: Optional[str] = None,
    mod_sources: Sequence[Tuple[str, Path, bool, str]] = (),
) -> Path:
    """Materialize a zero-copy Longshot 4.0.0 Sandbox ("Test Mode") profile.

    Creates `<data_or_workspace>/profiles/midna-sandbox/` linking each mod folder into
    `midna-sandbox/mods/<name>` via directory symlink (or Windows directory junction fallback)
    without duplicating multi-hundred-MB `romfs/` trees, and writes `profile.json["mods"]`
    under `.longshot-edit.lock`.

    `mod_sources` items are `(folder_name, source_dir_on_disk, enabled, order)`.
    """
    ws = Path(workspace_dir)
    if source_profile_dir and Path(source_profile_dir).parent.name.lower() == "profiles":
        sandbox_prof = Path(source_profile_dir).parent / "midna-sandbox"
    else:
        sandbox_prof = ws / "profiles" / "midna-sandbox"

    mods_root = sandbox_prof / "mods"
    mods_root.mkdir(parents=True, exist_ok=True)
    (sandbox_prof / "saves" / "save").mkdir(parents=True, exist_ok=True)
    (sandbox_prof / "saves" / "save-work").mkdir(parents=True, exist_ok=True)
    (sandbox_prof / "settings").mkdir(parents=True, exist_ok=True)

    src_prof = Path(source_profile_dir) if source_profile_dir and Path(source_profile_dir).is_dir() else None
    src_doc: Dict[str, Any] = {}
    if src_prof is not None and (src_prof / "profile.json").is_file():
        with contextlib.suppress(Exception):
            src_doc = read_profile_json(src_prof)
        for settings_rel in (("settings", "settings.toml"), ("settings", "settings.ini"), ("trust.json",)):
            sp = src_prof.joinpath(*settings_rel)
            dp = sandbox_prof.joinpath(*settings_rel)
            if sp.is_file() and not dp.exists():
                dp.parent.mkdir(parents=True, exist_ok=True)
                dp.write_bytes(sp.read_bytes())

    wanted_names = {name for name, _, _, _ in mod_sources}
    with contextlib.suppress(OSError):
        for child in list(mods_root.iterdir()):
            if child.name.startswith("."):
                continue
            if child.name not in wanted_names:
                _remove_link_or_dir(child)

    specs: List[ProfileModSpec] = []
    for folder_name, src_dir, enabled, order in mod_sources:
        src_abs = Path(src_dir).resolve()
        if not src_abs.is_dir():
            continue
        dst_entry = mods_root / folder_name
        if dst_entry.is_symlink() or dst_entry.resolve() != src_abs:
            _link_or_mount_mod_dir(src_abs, dst_entry)
        mod_id, _mname, eff_order = infer_mod_identity(src_abs, default_order=order)
        if order == "last":
            eff_order = "last"
        specs.append(
            ProfileModSpec(
                mod_id=mod_id,
                rel_path=f"mods/{folder_name}",
                enabled=bool(enabled),
                order=eff_order,
            )
        )

    eff_game = str(Path(nup_path).resolve()) if (nup_path and Path(nup_path).is_file()) else str(src_doc.get("game") or "")

    def _init_sandbox(doc: Dict[str, Any]) -> None:
        doc["name"] = "Midna Test Mode (Sandbox)"
        doc["copy_of"] = src_prof.name if src_prof is not None else "default"
        if eff_game:
            doc["game"] = eff_game
        for carry_key in ("version", "upscalers", "licenses", "language", "streamline"):
            if carry_key in src_doc and carry_key not in doc:
                doc[carry_key] = src_doc[carry_key]

    update_profile_json(sandbox_prof, _init_sandbox)
    sync_profile_mods(sandbox_prof, specs, nup_path=eff_game or None)
    return sandbox_prof


def _remove_link_or_dir(path: Path) -> None:
    try:
        st = os.lstat(path)
    except OSError:
        return
    is_reparse = bool(getattr(st, "st_file_attributes", 0) & 0x400)
    if os.path.islink(path) or is_reparse:
        with contextlib.suppress(OSError):
            if os.name == "nt" and path.is_dir():
                os.rmdir(path)
            else:
                path.unlink()
        return
    if path.is_dir():
        import shutil
        shutil.rmtree(path, ignore_errors=True)
    else:
        with contextlib.suppress(OSError):
            path.unlink()


def _hardlink_or_copy_file(src: str, dst: str) -> None:
    """Hardlink regular mod payload files (zero extra blocks on same drive); copy manifests independently."""
    import shutil

    base = os.path.basename(dst).lower()
    if base in ("mod.toml", "mod.json"):
        shutil.copy2(src, dst)
        return
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)


def _link_or_mount_mod_dir(src_dir: Path, dst_path: Path) -> None:
    """Materialize `src_dir` at `dst_path` as real directories + hardlinked files.

    Longshot 4.0.0's `OsDisk` (`DiskError::Link`, `symlink_metadata`) and Linux Landlock /
    Windows AppContainer sandboxes refuse directory symlinks and NTFS junctions inside
    `<profile>/mods/` (`state = "missing"`). Real directories with hardlinked payload files
    consume zero extra data blocks on the same filesystem while loading natively as regular
    directories and files in `longshot-builder` and `longshot-game`.
    """
    import shutil

    if dst_path.is_symlink() or dst_path.exists():
        if not dst_path.is_symlink():
            with contextlib.suppress(OSError):
                if os.path.samefile(dst_path, src_dir):
                    return
        _remove_link_or_dir(dst_path)

    shutil.copytree(src_dir, dst_path, symlinks=False, copy_function=_hardlink_or_copy_file)


# ---------------------------------------------------------------------------
# `<profile>/settings/settings.toml` Reader / Writer (`[lines]` & tables)
# ---------------------------------------------------------------------------

def is_settings_toml_path(path: Path | str | None) -> bool:
    return bool(path and str(path).lower().endswith(".toml"))


def parse_settings_toml_table(text: str, table_name: str = "lines") -> Dict[str, Any]:
    """Read key/values from `[lines]` or `["system/graphics"]` in `settings.toml`."""
    if not text.strip():
        return {}
    try:
        doc = tomllib.loads(text)
    except Exception:
        return {}
    val = doc.get(table_name)
    return dict(val) if isinstance(val, dict) else {}


def update_settings_toml_values(
    text: str,
    updates: Mapping[str, Optional[Any]],
    *,
    table_name: str = "lines",
) -> str:
    """Update or remove (`None`) keys inside `[table_name]` of `settings.toml`, preserving all other tables/lines."""
    if not updates:
        return text

    needs_quotes = any(ch in table_name for ch in ("/", ".", " ", "-"))
    canonical_hdr = f'["{table_name}"]' if needs_quotes else f"[{table_name}]"

    def _matches_table(header_line: str) -> bool:
        s = header_line.strip()
        if not (s.startswith("[") and s.endswith("]")) or s.startswith("[["):
            return False
        inner = s[1:-1].strip()
        if (inner.startswith('"') and inner.endswith('"')) or (inner.startswith("'") and inner.endswith("'")):
            inner = inner[1:-1]
        return inner == table_name

    def _format_toml_val(val: Any) -> str:
        if isinstance(val, bool):
            return "true" if val else "false"
        if isinstance(val, int):
            return str(val)
        if isinstance(val, float):
            return repr(val)
        return _toml_quote(str(val))

    lines = text.splitlines()
    out: List[str] = []
    in_target = False
    seen_target = False
    written_keys: set[str] = set()

    def _flush_remaining() -> None:
        for k, v in updates.items():
            if k not in written_keys and v is not None:
                out.append(f"{k} = {_format_toml_val(v)}")
                written_keys.add(k)

    for raw_line in lines:
        stripped = raw_line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            if in_target:
                _flush_remaining()
            in_target = _matches_table(stripped)
            if in_target:
                seen_target = True
            out.append(raw_line)
            continue

        if in_target and "=" in stripped and not stripped.startswith("#"):
            raw_k = stripped.split("=", 1)[0].strip().strip('"').strip("'")
            if raw_k in updates:
                new_v = updates[raw_k]
                written_keys.add(raw_k)
                if new_v is not None:
                    out.append(f"{raw_k} = {_format_toml_val(new_v)}")
                continue
        out.append(raw_line)

    if in_target:
        _flush_remaining()
    elif not seen_target and any(v is not None for v in updates.values()):
        if out and out[-1].strip() != "":
            out.append("")
        out.append(canonical_hdr)
        _flush_remaining()

    result = "\n".join(out)
    return (result + "\n") if result else ""


def write_settings_file_atomic(path: Path | str, text: str) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, str(target))
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)
        raise


# ---------------------------------------------------------------------------
# 50-Slot `save-slots` (`slot_00..slot_99`) Label Mapping
# ---------------------------------------------------------------------------

def parse_save_slot_number(slot_name: str) -> Optional[int]:
    """Return integer `0..99` for `slot_00..slot_99`, else `None`."""
    s = str(slot_name or "").strip()
    if not s.startswith("slot_"):
        return None
    tail = s[5:]
    if len(tail) not in (2, 3) or not tail.isdigit():
        return None
    num = int(tail)
    return num if 0 <= num <= 99 else None


def describe_save_slot(slot_name: str) -> Dict[str, Any]:
    """Decode Longshot 4.0.0's 50-slot `save-slots` convention (`#3205`):

    - `slot_00..05` -> Normal Quest File 1..6
    - `slot_06..11` -> Master Quest File 1..6
    - `slot_12..98` (even) -> Normal Quest File 7..50 (`7 + (n - 12) // 2`)
    - `slot_13..99` (odd)  -> Master Quest File 7..50 (`7 + (n - 13) // 2`)
    """
    num = parse_save_slot_number(slot_name)
    if num is None:
        return {
            "slot": str(slot_name or ""),
            "slot_index": None,
            "file_number": None,
            "quest": "unknown",
            "is_master_quest": False,
            "label": str(slot_name or "Unknown Slot"),
        }
    if num <= 5:
        file_no = num + 1
        is_mq = False
    elif num <= 11:
        file_no = num - 5
        is_mq = True
    elif num % 2 == 0:
        file_no = 7 + (num - 12) // 2
        is_mq = False
    else:
        file_no = 7 + (num - 13) // 2
        is_mq = True

    quest = "mq" if is_mq else "normal"
    label = f"MQ File {file_no}" if is_mq else f"File {file_no}"
    return {
        "slot": f"slot_{num:02d}",
        "slot_index": num,
        "file_number": file_no,
        "quest": quest,
        "is_master_quest": is_mq,
        "label": label,
    }


# ---------------------------------------------------------------------------
# Companion Mod (`impshot/companion`) Staging & Custom HUD Toast Sync
# ---------------------------------------------------------------------------

COMPANION_MOD_FOLDER = "impshot-companion"
COMPANION_MOD_ID = "impshot/companion"
COMPANION_PERMISSIONS: Tuple[str, ...] = (
    "state.read",
    "items.read",
    "items.grant",
    "ui.hud",
    "storage",
)


def bundled_companion_mod_dir() -> Optional[Path]:
    """Return the bundled Longshot 4.0.0 companion HUD toast mod directory, if present."""
    cand = Path(__file__).resolve().parent / "companion_mod"
    if (cand / "mod.toml").is_file() and (cand / "app" / "main.tsx").is_file():
        return cand
    return None


def _companion_tree_digest(root_dir: Path, exclude_rels: Sequence[str] = ()) -> str:
    skip = set(exclude_rels)
    h = hashlib.sha256()
    if not root_dir.is_dir():
        return ""
    for fp in sorted(root_dir.rglob("*")):
        if not fp.is_file():
            continue
        rel = fp.relative_to(root_dir).as_posix()
        if rel in skip or rel.startswith("."):
            continue
        h.update(rel.encode("utf-8"))
        h.update(b"\x00")
        with contextlib.suppress(OSError):
            h.update(fp.read_bytes())
        h.update(b"\x00")
    return h.hexdigest()


def build_seed_actors_map(seed_dir: Path | str) -> Dict[str, Dict[str, str]]:
    """Extract derived/hashed actor lookup ``{actor: {actor, label}}`` for companion HUD toasts."""
    sdir = Path(seed_dir)
    out: Dict[str, Dict[str, str]] = {}
    spoiler_p = sdir / "spoiler.json"
    if spoiler_p.is_file():
        with contextlib.suppress(OSError, ValueError, TypeError, KeyError):
            doc = json.loads(spoiler_p.read_text(encoding="utf-8"))
            for row in doc.get("placements") or ():
                if not isinstance(row, dict):
                    continue
                actor = str(row.get("actor") or "").strip()
                if not actor:
                    continue
                reward = str(row.get("reward_actor") or actor).strip()
                label = str(row.get("item") or row.get("ap_item") or "").strip()
                entry: Dict[str, str] = {"actor": reward}
                if label:
                    entry["label"] = label
                if (
                    actor != reward
                    or actor.startswith(("Obj_RandoOnce_", "Shop_RandoOnce_", "Item_AP_"))
                    or reward.startswith("Item_AP_")
                ):
                    out[actor] = entry
                    if reward.startswith("Item_AP_") and reward not in out and label:
                        out[reward] = {"actor": reward, "label": label}
                # Also index map-object placements (chests, freestanding pickups, Gold Skulltulas)
                # by their 64-bit placement hash (both decimal and hex) so Longshot's items.checked
                # can toast Ice Traps, full-wallet rupees, no-bag items, souls, and forging parts.
                row_id = str(row.get("id") or "").strip()
                if "#" in row_id:
                    tail = row_id.rsplit("#", 1)[-1]
                    if tail.isdigit():
                        dec_h = int(tail)
                        hex_full = f"{dec_h:016x}"
                        hex_short = f"{dec_h:x}"
                        out.setdefault(hex_full, entry)
                        if hex_short != hex_full:
                            out.setdefault(hex_short, entry)
                        out.setdefault(tail, entry)

    manifest_p = sdir / "manifest.json"
    if manifest_p.is_file():
        with contextlib.suppress(OSError, ValueError, TypeError, KeyError):
            mdoc = json.loads(manifest_p.read_text(encoding="utf-8"))
            ap_sec = mdoc.get("archipelago")
            if isinstance(ap_sec, dict):
                from oot_rando.catalog import ap_items

                for loc_row in (ap_sec.get("locations") or {}).values():
                    if not isinstance(loc_row, dict):
                        continue
                    it_name = str(loc_row.get("item") or "").strip()
                    player = str(loc_row.get("player") or "").strip()
                    if it_name and player and loc_row.get("foreign"):
                        lbl = f"{it_name} ({player})"
                        ap_act = ap_items.ap_actor(ap_items.ap_item(lbl))
                        out.setdefault(ap_act, {"actor": ap_act, "label": lbl})
    return out


def write_companion_seed_actors(profile_dir: Path | str, seed_dir: Path | str) -> int:
    """Atomically write ``<profile>/mods/impshot-companion/src/seed_actors.json``."""
    pdir = Path(profile_dir)
    comp_dir = pdir / "mods" / COMPANION_MOD_FOLDER
    if not comp_dir.is_dir():
        return 0
    sdir = Path(seed_dir)
    actor_map = build_seed_actors_map(sdir) if sdir.is_dir() else {}
    src_dir = comp_dir / "src"
    src_dir.mkdir(parents=True, exist_ok=True)
    dst_file = src_dir / "seed_actors.json"
    encoded = json.dumps(actor_map, ensure_ascii=False, separators=(",", ":"), sort_keys=True) + "\n"
    if dst_file.is_file():
        with contextlib.suppress(OSError):
            if dst_file.read_text(encoding="utf-8") == encoded:
                return len(actor_map)
    write_settings_file_atomic(dst_file, encoded)
    return len(actor_map)


TOAST_PLACEMENTS = (
    "top_right",
    "top_center",
    "top_left",
    "bottom_right",
    "bottom_center",
    "bottom_left",
)
TOAST_PLACEMENT_LABELS = (
    ("top_right", "Top Right"),
    ("top_center", "Top Center"),
    ("top_left", "Top Left"),
    ("bottom_right", "Bottom Right"),
    ("bottom_center", "Bottom Center"),
    ("bottom_left", "Bottom Left"),
)
TOAST_DURATIONS = (2.0, 3.0, 4.0, 5.0, 6.0, 8.0, 10.0)
TOAST_DURATION_LABELS = tuple((val, f"{int(val)}s") for val in TOAST_DURATIONS)
DEFAULT_TOAST_DURATION = 4.0


def normalize_toast_placement(value: object) -> str:
    raw = str(value or "").strip().lower().replace("-", "_").replace(" ", "_")
    return raw if raw in TOAST_PLACEMENTS else "top_right"


def normalize_toast_duration(value: object) -> float:
    if value is None or isinstance(value, bool):
        return DEFAULT_TOAST_DURATION
    raw = value
    if isinstance(raw, str):
        raw = raw.strip().lower()
        if raw.endswith("s"):
            raw = raw[:-1].strip()
    try:
        parsed = float(raw)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return DEFAULT_TOAST_DURATION
    if parsed != parsed or parsed in (float("inf"), float("-inf")):
        return DEFAULT_TOAST_DURATION
    return min(TOAST_DURATIONS, key=lambda preset: (abs(preset - parsed), preset))


def write_companion_bridge_state_file(
    profile_dir: Path | str,
    state_payload: Mapping[str, Any],
    *,
    mod_folder: str = COMPANION_MOD_FOLDER,
) -> Tuple[Path, int]:
    """Atomically write ``<profile>/mods/<mod_folder>/src/bridge_state.json``."""
    pdir = Path(profile_dir)
    src_dir = pdir / "mods" / mod_folder / "src"
    src_dir.mkdir(parents=True, exist_ok=True)
    target = src_dir / "bridge_state.json"

    existing: Dict[str, Any] = {}
    if target.is_file():
        with contextlib.suppress(Exception):
            old = json.loads(target.read_text(encoding="utf-8"))
            if isinstance(old, dict):
                existing = old

    doc = dict(existing)
    doc.update(state_payload)
    if "seq" not in state_payload:
        prev_seq = int(existing.get("seq") or 0)
        doc["seq"] = prev_seq + 1
    seq = int(doc["seq"])
    pad = " " if (seq % 2) else ""

    fd, tmp_name = tempfile.mkstemp(prefix=".bridge_state_", suffix=".tmp", dir=str(src_dir))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(doc, fh, indent=2, ensure_ascii=False)
            fh.write(pad + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, str(target))
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)
        raise
    return target, seq


def sync_companion_toast_settings(
    profile_dir: Path | str,
    *,
    enabled: Optional[bool] = None,
    placement: Optional[str] = None,
    duration: Optional[float] = None,
    notify_live: bool = True,
) -> Dict[str, Any]:
    """Sync custom HUD toast settings into ``settings.toml`` and ``bridge_state.json``."""
    pdir = Path(profile_dir)
    toml_updates: Dict[str, Any] = {}
    bridge_patch: Dict[str, Any] = {}

    if enabled is not None:
        bval = bool(enabled)
        toml_updates["toasts_enabled"] = bval
        bridge_patch["toasts_enabled"] = bval
    if placement is not None:
        slug = normalize_toast_placement(placement)
        pidx = TOAST_PLACEMENTS.index(slug)
        toml_updates["toast_placement"] = pidx
        bridge_patch["toast_placement"] = pidx
    if duration is not None:
        dval = normalize_toast_duration(duration)
        didx = TOAST_DURATIONS.index(dval)
        toml_updates["toast_duration"] = didx
        bridge_patch["toast_duration"] = dval
        bridge_patch["toast_duration_index"] = didx

    if toml_updates:
        settings_toml = pdir / "settings" / "settings.toml"
        existing = ""
        if settings_toml.is_file():
            with contextlib.suppress(OSError):
                existing = settings_toml.read_text(encoding="utf-8")
        updated = update_settings_toml_values(existing, toml_updates, table_name=COMPANION_MOD_ID)
        if updated != existing or not settings_toml.is_file():
            write_settings_file_atomic(settings_toml, updated)

    if bridge_patch and (pdir / "mods" / COMPANION_MOD_FOLDER).is_dir():
        with contextlib.suppress(Exception):
            write_companion_bridge_state_file(pdir, bridge_patch)

    return {"toml": toml_updates, "bridge": bridge_patch}


def ensure_companion_mod_staged(
    profile_dir: Path | str,
    *,
    seed_dir: Optional[Path | str] = None,
    toasts_enabled: Optional[bool] = None,
    toast_placement: Optional[str] = None,
    toast_duration: Optional[float] = None,
    notify_live: bool = False,
) -> Optional[Path]:
    """Stage & register the bundled custom HUD toast companion mod into a Longshot 4.0.0 profile."""
    src = bundled_companion_mod_dir()
    if src is None:
        return None
    pdir = Path(profile_dir)
    if not (pdir / "profile.json").is_file() and not (pdir / "mods").is_dir():
        return None
    mods_root = pdir / "mods"
    dst = mods_root / COMPANION_MOD_FOLDER
    runtime_rels = ("src/bridge_state.json", "src/seed_actors.json")
    expected_digest = _companion_tree_digest(src, exclude_rels=runtime_rels)
    cur_digest = _companion_tree_digest(dst, exclude_rels=runtime_rels) if (dst / "mod.toml").is_file() else ""
    if not (dst / "mod.toml").is_file() or (expected_digest and cur_digest != expected_digest):
        mods_root.mkdir(parents=True, exist_ok=True)
        preserved: Dict[str, bytes] = {}
        for rel in runtime_rels:
            cand = dst / rel
            if cand.is_file():
                with contextlib.suppress(OSError):
                    preserved[rel] = cand.read_bytes()
        for sub in ("app", "images"):
            sub_dst = dst / sub
            if sub_dst.is_dir():
                shutil.rmtree(sub_dst, ignore_errors=True)
        shutil.copytree(src, dst, dirs_exist_ok=True)
        for rel, data in preserved.items():
            out_p = dst / rel
            out_p.parent.mkdir(parents=True, exist_ok=True)
            with contextlib.suppress(OSError):
                out_p.write_bytes(data)

    # Register & enable `impshot/companion` with its HUD permissions in profile.json
    if (pdir / "profile.json").is_file():
        def _register_companion(data: Dict[str, Any]) -> None:
            raw_mods = data.get("mods")
            entries: List[Dict[str, Any]] = [dict(m) for m in raw_mods if isinstance(m, dict)] if isinstance(raw_mods, list) else []
            found = False
            for entry in entries:
                eid = str(entry.get("id") or "").strip().lower()
                epath = str(entry.get("path") or "").replace("\\", "/").strip().lower()
                if eid == COMPANION_MOD_ID or epath == f"mods/{COMPANION_MOD_FOLDER}":
                    entry["id"] = COMPANION_MOD_ID
                    entry["path"] = f"mods/{COMPANION_MOD_FOLDER}"
                    entry["on"] = True
                    granted = list(entry.get("granted") or []) if isinstance(entry.get("granted"), list) else []
                    for perm in COMPANION_PERMISSIONS:
                        if perm not in granted:
                            granted.append(perm)
                    entry["granted"] = granted
                    found = True
                    break
            if not found:
                entries.insert(
                    0,
                    {
                        "id": COMPANION_MOD_ID,
                        "path": f"mods/{COMPANION_MOD_FOLDER}",
                        "on": True,
                        "granted": list(COMPANION_PERMISSIONS),
                    },
                )
            data["mods"] = entries

        with contextlib.suppress(Exception):
            update_profile_json(pdir, _register_companion)

    if seed_dir is not None:
        with contextlib.suppress(Exception):
            write_companion_seed_actors(pdir, seed_dir)

    if toasts_enabled is not None or toast_placement is not None or toast_duration is not None:
        with contextlib.suppress(Exception):
            sync_companion_toast_settings(
                pdir,
                enabled=toasts_enabled,
                placement=toast_placement,
                duration=toast_duration,
                notify_live=notify_live,
            )
    return dst


def mod_toml(mod_id: str, name: str) -> bytes:
    """Launcher 2/Longshot 4 ROMFS-only mod; no runtime or permissions."""
    if not is_valid_mod_id(mod_id):
        raise ValueError(f'Invalid Longshot mod ID: {mod_id}')
    return (f'#:schema {MOD_SCHEMA_URL}\n'
            f'id = {_toml_quote(mod_id)}\nname = {_toml_quote(name)}\n'
            'version = "1.0.0"\norder = "last"\n').encode('utf-8')


def mod_document(folder: Path, seed_id=None) -> bytes:
    name = 'OoT Quality of Life' if folder.name == 'OoT_QoL' else 'OoT Randomizer'
    return mod_toml(make_mod_id(f'OoT_Randomizer_{seed_id[:16]}' if seed_id else folder.name), name)


def explicit_profile_dir(mods_dir: Path | str | None) -> Path | None:
    """Recognize the launcher profile itself or its direct mods directory."""
    if not mods_dir:
        return None
    p = Path(mods_dir)
    profile = p.parent if p.name.lower() == 'mods' else p
    if (profile / 'settings' / 'settings.toml').is_file():
        return profile
    if profile.parent.name.lower() == 'profiles' or profile.name.lower() == 'profile':
        if (profile / 'profile.json').is_file():
            return profile
    return None


def profile_for_save_discovery(path) -> Path | None:
    """An explicitly selected profile, mods folder, or child mod, never another profile."""
    if not path:
        return None
    path = Path(path)
    return explicit_profile_dir(path.parent if path.parent.name.lower() == 'mods' else path)


def register_install(folder: Path, nup=None, *, remove=False) -> bool:
    """Register or forget only this OotrR mod; leave existing mods and settings intact."""
    folder = Path(folder)
    if folder.parent.name.lower() != 'mods' or (profile := explicit_profile_dir(folder.parent)) is None:
        return False
    mod_id = make_mod_id(folder.name)
    if not remove:
        path = folder / 'mod.toml'
        if not path.is_file():
            path.write_bytes(mod_document(folder))
        mod_id = tomllib.loads(path.read_text(encoding='utf-8-sig')).get('id')
        if not is_valid_mod_id(mod_id):
            raise ValueError(f'Invalid Longshot manifest ID in {path}.')
    rel = 'mods/' + folder.name
    is_seed = mod_id.startswith('local/oot_randomizer_')

    def seed_row(row, path):
        return path.startswith('mods/OoT_Randomizer_') or str(row.get('id', '')).startswith('local/oot_randomizer_')

    def change(doc):
        rows = doc.get('mods', [])
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise ValueError('Longshot profile mods must be a list of objects.')
        previous, kept = None, []
        for row in rows:
            path = row.get('path')
            path = path.replace('\\', '/') if isinstance(path, str) else ''
            local = path.startswith('mods/')
            if path == rel:
                previous = row
                continue
            if row.get('id') == mod_id:
                raise ValueError('Another Longshot mod already uses ID ' + mod_id)
            if not remove and local and is_seed and (seed_row(row, path) or path == 'mods/OoT_QoL'):
                row = {**row, 'on': False}
            kept.append(row)
        if not remove:
            if nup and not doc.get('game') and Path(nup).is_file():
                doc['game'] = str(Path(nup).resolve())
            active_seed = any(isinstance(row.get('path'), str)
                              and seed_row(row, row['path'].replace('\\', '/'))
                              and row.get('on', True) for row in kept)
            value = {**(previous or {}), 'id': mod_id, 'path': rel, 'on': is_seed or not active_seed}
            value.pop('copied', None)
            kept.append(value)
        doc['mods'] = kept

    update_profile_json(profile, change)
    return True
