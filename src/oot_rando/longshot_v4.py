"""Longshot 4.x / Launcher 2.x mod metadata and profile compatibility.

Source contracts: Longshot's public mod.schema.json and its launcher-profile
crate; the player starts the game in the official Launcher, not this module.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import time
import tomllib
from typing import Iterator

MOD_SCHEMA_URL = "https://longshot.magicbean.dev/schemas/mod.schema.json"
EDIT_LOCK_FILENAME = ".longshot-edit.lock"
OLD_LOCK_HELD_SECS = 30
PROFILE_MAX_BYTES = 1 << 20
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


def _toml_quote(value: str) -> str:
    cleaned = "".join(ch for ch in str(value or "") if ord(ch) >= 32 and ord(ch) != 127)
    return json.dumps(cleaned, ensure_ascii=False)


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


def _atomic_profile_write(target: Path, data: bytes) -> None:
    """Match the official launcher's atomic JSON publishing inside its edit lock."""
    fd, filename = tempfile.mkstemp(prefix='.profile-', suffix='.json', dir=target.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(filename, target)
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(filename)


def profile_dir_for_mods(mods_dir: Path | str | None) -> Path | None:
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
    return profile_dir_for_mods(path.parent if path.parent.name.lower() == 'mods' else path)


def read_profile_json(profile: Path) -> dict:
    file = profile / 'profile.json'
    if not file.exists():
        return {'v': 1}
    with file.open('rb') as source:
        raw = source.read(PROFILE_MAX_BYTES + 1)
    if len(raw) > PROFILE_MAX_BYTES:
        raise ValueError('Longshot profile.json is too large.')

    def unique_keys(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError('Duplicate keys in Longshot profile.json.')
        return result

    doc = json.loads(raw.decode('utf-8-sig'), object_pairs_hook=unique_keys)
    if not isinstance(doc, dict) or type(doc.get('v', 1)) is not int or doc.get('v', 1) != 1:
        raise ValueError('Unsupported Longshot profile.json version.')
    return doc


def update_profile_json(profile: Path, change) -> dict:
    with profile_edit_lock(profile):
        doc = read_profile_json(profile)
        doc.setdefault('v', 1)
        change(doc)
        payload = (json.dumps(doc, ensure_ascii=False, indent=2) + '\n').encode('utf-8')
        _atomic_profile_write(profile / 'profile.json', payload)
        return doc


def register_install(folder: Path, nup=None, *, remove=False) -> bool:
    """Register or forget only this OotrR mod; leave existing mods and settings intact."""
    folder = Path(folder)
    if folder.parent.name.lower() != 'mods' or (profile := profile_dir_for_mods(folder.parent)) is None:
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
