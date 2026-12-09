"""Real-time GameData bools from a running game: Hookshot / Longshot (Windows, or Longshot's native
Linux build), or a yuzu-family emulator (Windows, or native Linux).

Layout, as Hookshot v2.1.0's own cheat menu reads it (tools/host/hos_main.c, oot_gamedata_set_bool):
- guest memory is one window at the fixed host address A64_HOST_BASE = 0x100000000000
  (rt/a64.h; nx2 builds use 64-bit guest addresses: host = base + guest);
- the guest pointer at OOT_GAMEDATA_SLOT (0x84c9e180) points to a holder whose first word is
  the GameDataMgr;
- GameDataMgr+32: (hash u32, index u32) open-addressing table, its size u32 at +44, probe
  start hash % size, key 0 = empty slot;
- GameDataMgr+24: Bool entries, 24 bytes each, value byte at +22; their count u32 at +16.

Emulators (Eden, Lichii, yuzu and forks) run the same game code, so the structures are the
same; only two addresses differ, and change at every boot:
- guest memory is a window of the emulator process ("fastmem"): host = base + guest;
- the main module is loaded at a random page near 0x80000000 (Hookshot keeps it at
  0x80020000); the GameData slot sits at GAMEDATA_SLOT - HOOKSHOT_MAIN from its start.
``emulator_layout`` finds the modules by their MOD0 header in the process, then tries the
possible guest addresses of each, keeping the one where the slot leads to a GameData table
holding a known key.

Bool64bitKey flags (keyed by a placed actor's u64 instance hash: Gold Skulltulas, heart
containers, free-standing items...) are not in Hookshot's menu. Their layout comes from the
sloperina practice menu (PracticeROM/sloperina, docs/FINDINGS.md "Bool64bitKey", update
v131072): a u32 count at GameDataMgr+0xC58 and, at the pointer in +0xC60, records sorted by
key, 16 bytes each (u64 key, u32 reset type, u8 value at +0xC). The game binary-searches them
for its Gold Skulltula count. When they cannot be read they keep coming from progress.sav.
The only write is ``LiveGameData.set_bool`` (the Archipelago
client's reception signal, ``patching.ap_mailbox``): one value byte, as the cheat menu does.

Process access: ``ProcessMemory`` (Windows: ReadProcessMemory / WriteProcessMemory) or
``LinuxProcessMemory`` (Longshot's Linux build, or a native Linux emulator such as Ryuchii's
Linux build: its guest memory file, else ``/proc/<pid>/mem``); :func:`process_memory` picks the
system's. A port keeps the fixed layout above; for an emulator both list the process's regions and
hand them to the same :func:`emulator_layout`. A Windows copy of this application under
Wine/Proton cannot read a native Linux process.
"""
import bisect
import ctypes
import hashlib
import math
import os
import struct
import sys
import time
from pathlib import Path, PureWindowsPath

from oot_rando.pc_port import KNOWN_NAMES, is_port_process

HOST_BASE = 0x100000000000
GAMEDATA_SLOT = 0x84C9E180
SEQUENCE_IS_CHILDHOOD = 0xCEA220D3   # murmur3('Sequence_IsChildhood'), always present
MAX_TABLE, MAX_BOOLS = 1 << 20, 1 << 20
BOOL64_TYPE = 0xC58                       # GameDataMgr offset of the Bool64bitKey entry (v131072)
BOOL64_SCAN = range(0xC08, 0xD08, 8)      # other offsets tried if the game's layout moved
BOOL64_RECORD = 16
BOOL64_PROBE = 0xECDC46B409ED7D38         # the game's first Gold Skulltula: every save knows it
INT_MGR_OFFSET = 0xC8
INT_ENTRY_SIZE = 40
INT_VAL_OFFSET = 28
INT_PROBE = 0xA77921D7
ENUM_MGR_OFFSET = 0x248
ENUM_ENTRY_SIZE = 56
ENUM_VAL_OFFSET = 28
ENUM_PROBE = 0xBC32CE24
VECTOR3_MGR_OFFSET = 0x3C8
VECTOR3_ENTRY_SIZE = 64
VECTOR3_VAL_OFFSET = 36
VECTOR3_PROBE = 0xDEBA7EAA  # unit forward vector (0, 0, 1)
STRING64_MGR_OFFSET = 0x608
STRING64_ENTRY_SIZE = 264
STRING64_VAL_OFFSET = 116
STRING64_PROBE = 0x1D6189DA  # Sequence_CurrentBanc
from oot_rando.system import (  # noqa: F401  (moved to oot_rando.system, re-exported)
    EMULATOR_EXES,
    EXTRA_EMULATORS_KEY,
    parse_exe_names,
    set_extra_emulators,
    emulator_exes,
    plain_name,
)


def supported():
    """True where the running game's memory can be read: Windows, and Linux (native Longshot, native emulators)."""
    return os.name == 'nt' or sys.platform.startswith('linux')


HOOKSHOT_MAIN = 0x80020000                 # where Hookshot keeps the main module
MEM_COMMIT = 0x1000
MAX_MODULE = 0x10000000                              # MOD0 may sit past the first region (main: +0x3c4705c)
GUEST_CODE = range(0x80000000, 0x84000000, 0x1000)   # where emulators load the main module


class LiveUnavailable(Exception):
    pass


def parse_scalars(table, entries, count, entry_size, val_offset, signed=True):
    """{hash: int} from a GameDataMgr open-addressing (hash, index) table and typed entries."""
    fmt = "<i" if signed else "<I"
    result = {}
    max_entries = (len(entries) // entry_size) if entry_size > 0 else 0
    limit = min(count, max_entries)
    usable = len(table) - (len(table) % 8)
    for offset in range(0, usable, 8):
        key, index = struct.unpack_from("<II", table, offset)
        if key and index < limit:
            result[key] = struct.unpack_from(fmt, entries, index * entry_size + val_offset)[0]
    return result


def parse_ints(table, entries, count):
    """{hash: int} from GameDataMgr Int table (40-byte entries, signed s32 at +28)."""
    return parse_scalars(table, entries, count, INT_ENTRY_SIZE, INT_VAL_OFFSET, signed=True)


def parse_strings(table, entries, count, entry_size=STRING64_ENTRY_SIZE, val_offset=STRING64_VAL_OFFSET, max_len=64):
    """{hash: str} from a GameDataMgr open-addressing String table."""
    result = {}
    usable = len(table) - (len(table) % 8)
    for offset in range(0, usable, 8):
        key, index = struct.unpack_from('<II', table, offset)
        if key != 0 and index < count:
            start = index * entry_size + val_offset
            chunk = entries[start : start + max_len]
            raw = chunk.split(b'\x00', 1)[0]
            result[key] = raw.decode('utf-8', 'replace')
    return result


def parse_enums(table, entries, count):
    """{hash: int} from GameDataMgr Enum table (56-byte entries, unsigned u32 at +28)."""
    return parse_scalars(table, entries, count, ENUM_ENTRY_SIZE, ENUM_VAL_OFFSET, signed=False)


def parse_vectors(table, entries, count, entry_size=VECTOR3_ENTRY_SIZE, val_offset=VECTOR3_VAL_OFFSET):
    """{hash: (x, y, z)} from GameDataMgr Vector3 table (64-byte entries, 3x float32 at +36)."""
    result = {}
    max_entries = (len(entries) // entry_size) if entry_size > 0 else 0
    limit = min(count, max_entries)
    usable = len(table) - (len(table) % 8)
    for offset in range(0, usable, 8):
        key, index = struct.unpack_from('<II', table, offset)
        if key and index < limit:
            result[key] = struct.unpack_from('<fff', entries, index * entry_size + val_offset)
    return result


def parse_bools(table, entries, count):
    """{hash: bool} from the raw hash table and Bool entries (pure: tested without a game)."""
    result = {}
    limit = min(int(count), len(entries) // 24)
    for slot in range(len(table) // 8):
        key, index = struct.unpack_from('<II', table, slot * 8)
        if key and index < limit:
            result[key] = bool(entries[index * 24 + 22] & 1)
    return result


def parse_bool64(records, count):
    """{key: True} of the set Bool64bitKey flags, or None when ``records`` is not the table
    whose sorted part knows :data:`BOOL64_PROBE` (pure: tested without a game).

    The game's own keys come first, sorted. A seed's GameData adds keys of its own
    (chest opening flags, repeatable pickups...): the game appends their records
    after the sorted ones (11657 sorted + 303 appended in a full seed, Hookshot).
    """
    keys, flags, sorted_end = [], {}, None
    limit = min(int(count), len(records) // BOOL64_RECORD)
    for index in range(limit):
        key, value = struct.unpack_from('<Q4xB', records, index * BOOL64_RECORD)
        if sorted_end is None and keys and key <= keys[-1]:
            sorted_end = index
        keys.append(key)
        if value == 1:
            flags[key] = True
    head = keys[:sorted_end]
    position = bisect.bisect_left(head, BOOL64_PROBE)
    return flags if position < len(head) and head[position] == BOOL64_PROBE else None


def valid_slot(read, slot):
    """True when guest ``slot`` leads to a GameData manager whose table knows a vanilla key.

    ``read(guest, size)`` returns bytes or None. Pure: tested without a game.
    """
    def pointer(address):
        raw = read(address, 8)
        value = struct.unpack('<Q', raw)[0] if raw else 0
        return value if 0x10000 <= value < 1 << 48 and not value & 7 else 0

    holder = pointer(slot)
    manager = pointer(holder) if holder else 0
    header = read(manager, 48) if manager else None
    if not header:
        return False
    count, size = struct.unpack_from('<I', header, 16)[0], struct.unpack_from('<I', header, 44)[0]
    entries, table = struct.unpack_from('<QQ', header, 24)
    if not (table and entries and 0 < size <= MAX_TABLE and 0 < count <= MAX_BOOLS):
        return False
    raw = read(table, size * 8)
    index = bool_slot(raw, size, SEQUENCE_IS_CHILDHOOD) if raw else None
    return index is not None and index < count


def module_starts(regions, read):
    """Host addresses of the loaded NSO modules (committed regions starting with a MOD0 pointer)."""
    result = []
    for address, size, state in regions:
        if state != MEM_COMMIT or size < 0x1000:
            continue
        head = read(address, 8)
        offset = struct.unpack_from('<I', head, 4)[0] if head else 0
        if 8 <= offset < MAX_MODULE and not offset & 3 and read(address + offset, 4) == b'MOD0':
            result.append(address)
    return result


def emulator_layout(regions, read):
    """(host base of guest memory, guest GameData slot) in an emulator process, or None.

    ``regions``: (address, size, state) of the process, in address order; ``read(host, size)``
    returns bytes or None. Pure: tested without a game.
    """
    offset = GAMEDATA_SLOT - HOOKSHOT_MAIN
    for module in module_starts(regions, read):
        raw = read(module + offset, 8)
        if not raw or not struct.unpack('<Q', raw)[0]:
            continue   # not main, or the game has not loaded its data yet
        for guest in GUEST_CODE:
            base = module - guest
            if valid_slot(lambda address, length: read(base + address, length), guest + offset):
                return base, guest + offset
    return None


class MemoryRegion(ctypes.Structure):
    _fields_ = [('BaseAddress', ctypes.c_ulonglong), ('AllocationBase', ctypes.c_ulonglong),
                ('AllocationProtect', ctypes.c_ulong), ('PartitionId', ctypes.c_ushort),
                ('RegionSize', ctypes.c_ulonglong), ('State', ctypes.c_ulong),
                ('Protect', ctypes.c_ulong), ('Type', ctypes.c_ulong)]


class ProcessMemory:
    """ReadProcessMemory on the running game: Hookshot, else an emulator that has the game loaded.

    ``base``: host address of guest address 0; ``slot``: guest address of the GameData slot.
    """
    def __init__(self):
        from ctypes import wintypes
        self.wt = wintypes
        self.k32 = ctypes.WinDLL('kernel32', use_last_error=True)
        self.k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        self.k32.OpenProcess.restype = wintypes.HANDLE
        self.k32.CloseHandle.argtypes = [wintypes.HANDLE]
        self.k32.CloseHandle.restype = wintypes.BOOL
        self.k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        self.k32.GetExitCodeProcess.restype = wintypes.BOOL
        self.k32.QueryFullProcessImageNameW.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            wintypes.LPWSTR,
            ctypes.POINTER(wintypes.DWORD),
        ]
        self.k32.QueryFullProcessImageNameW.restype = wintypes.BOOL
        self.k32.ReadProcessMemory.argtypes = [
            wintypes.HANDLE,
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_size_t,
            ctypes.POINTER(ctypes.c_size_t),
        ]
        self.k32.ReadProcessMemory.restype = wintypes.BOOL
        self.k32.WriteProcessMemory.argtypes = [
            wintypes.HANDLE,
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_size_t,
            ctypes.POINTER(ctypes.c_size_t),
        ]
        self.k32.WriteProcessMemory.restype = wintypes.BOOL
        self.k32.VirtualQueryEx.argtypes = [
            wintypes.HANDLE,
            ctypes.c_void_p,
            ctypes.POINTER(MemoryRegion),
            ctypes.c_size_t,
        ]
        self.k32.VirtualQueryEx.restype = ctypes.c_size_t
        self.handle, self.pid, self.next_scan = None, None, 0.0
        self.image = ''   # full path of the attached game's exe
        self.base, self.slot = HOST_BASE, GAMEDATA_SLOT

    def _pids(self):
        from ctypes import wintypes
        psapi = ctypes.WinDLL('psapi', use_last_error=True)
        psapi.EnumProcesses.argtypes = [
            ctypes.POINTER(wintypes.DWORD),
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
        ]
        psapi.EnumProcesses.restype = wintypes.BOOL
        array = (wintypes.DWORD * 4096)()
        needed = wintypes.DWORD()
        if not psapi.EnumProcesses(array, ctypes.sizeof(array), ctypes.byref(needed)):
            return []
        return list(array[:needed.value // 4])

    def _h(self, handle):
        return handle if isinstance(handle, ctypes.c_void_p) else self.wt.HANDLE(handle)

    def _exe(self, handle):
        size = self.wt.DWORD(520)
        buffer = ctypes.create_unicode_buffer(size.value)
        if self.k32.QueryFullProcessImageNameW(self._h(handle), 0, buffer, ctypes.byref(size)):
            return buffer.value
        return ''

    def attach(self):
        if self.handle:
            code = self.wt.DWORD()
            if self.k32.GetExitCodeProcess(self._h(self.handle), ctypes.byref(code)) and code.value == 259:  # STILL_ACTIVE
                return
            self.close()
        now = time.monotonic()
        if now < self.next_scan:
            raise LiveUnavailable('game not running')
        self.next_scan = now + 5   # scanning every process each second would be wasteful
        emulators = emulator_exes()
        for pid in self._pids():
            handle = self.k32.OpenProcess(0x0010 | 0x0400, False, self.wt.DWORD(int(pid)))   # VM_READ | QUERY_INFORMATION
            if not handle:
                continue
            h = self._h(handle)
            try:
                image = self._exe(h)
                name = PureWindowsPath(image).name.lower()
                layout = None
                if name not in emulators and is_port_process(image) and self._probe(h):
                    layout = HOST_BASE, GAMEDATA_SLOT
                elif name in emulators:
                    layout = emulator_layout(self._regions(h), lambda host, size, _h=h: self._read(_h, host, size))
                if layout:
                    self.handle, self.pid, self.image = h, pid, image
                    self.base, self.slot = layout
                    return
            except Exception:
                self.k32.CloseHandle(h)
                raise
            self.k32.CloseHandle(h)
        raise LiveUnavailable('game not running')

    def _regions(self, handle):
        """(address, size, state) of every region of the process, in address order."""
        result, address, region = [], 0, MemoryRegion()
        h = self._h(handle)
        while self.k32.VirtualQueryEx(h, ctypes.c_void_p(address), ctypes.byref(region), ctypes.sizeof(region)):
            if region.RegionSize <= 0:
                break
            result.append((region.BaseAddress, region.RegionSize, region.State))
            next_addr = region.BaseAddress + region.RegionSize
            if next_addr <= address:
                break
            address = next_addr
        return result

    def _read(self, handle, host, size):
        buffer, done = ctypes.create_string_buffer(size), ctypes.c_size_t()
        if not self.k32.ReadProcessMemory(self._h(handle), ctypes.c_void_p(host), buffer, size, ctypes.byref(done)) \
                or done.value != size:
            return None
        return buffer.raw

    def _probe(self, handle):
        """The launcher is also the port's exe: keep the process whose guest window is mapped."""
        buffer, done = ctypes.create_string_buffer(8), ctypes.c_size_t()
        return bool(self.k32.ReadProcessMemory(self._h(handle), ctypes.c_void_p(HOST_BASE + GAMEDATA_SLOT), buffer, 8,
                                               ctypes.byref(done)))

    def read(self, guest, size):
        data = self._read(self.handle, self.base + guest, size)
        if data is None:
            raise LiveUnavailable(f'cannot read at {guest:#x}')
        return data

    def write(self, guest, data):
        """WriteProcessMemory through a handle opened for this write only."""
        handle = self.k32.OpenProcess(0x0008 | 0x0020 | 0x0010, False, self.wt.DWORD(int(self.pid)))   # VM_OPERATION|VM_WRITE|VM_READ
        if not handle:
            raise LiveUnavailable('cannot open the game for writing')
        h = self._h(handle)
        try:
            buf = ctypes.create_string_buffer(bytes(data), len(data))
            done = ctypes.c_size_t()
            if not self.k32.WriteProcessMemory(h, ctypes.c_void_p(self.base + guest), buf, len(data),
                                               ctypes.byref(done)) or done.value != len(data):
                raise LiveUnavailable(f'cannot write at {guest:#x}')
        finally:
            self.k32.CloseHandle(h)

    def close(self):
        if self.handle:
            self.k32.CloseHandle(self._h(self.handle))
        self.handle, self.pid, self.image = None, None, ''


# /proc/<pid>/maps rows never read: kernel pages /proc/<pid>/mem refuses, and device mappings
# (GPU memory). Guest memory is the emulator's memfd ("/memfd:HostMemory") or anonymous.
SKIPPED_MAPPINGS = ('[vvar]', '[vvar_vclock]', '[vsyscall]')
COMM_LENGTH = 15   # /proc/<pid>/comm keeps the first 15 bytes of the name


def parse_maps(text):
    """(start, size, permissions, path) of each /proc/<pid>/maps row (pure)."""
    rows = []
    for line in text.splitlines():
        fields = line.split(None, 5)
        if len(fields) < 5 or '-' not in fields[0]:
            continue
        try:
            start, end = (int(value, 16) for value in fields[0].split('-', 1))
        except ValueError:
            continue
        rows.append((start, end - start, fields[1], fields[5].strip() if len(fields) > 5 else ''))
    return rows


def readable_regions(rows):
    """(address, size, MEM_COMMIT) of the readable mappings, as :func:`emulator_layout` takes them (pure)."""
    return [(start, size, MEM_COMMIT) for start, size, permissions, path in rows
            if permissions.startswith('r') and path not in SKIPPED_MAPPINGS
            and not (path.startswith('/dev/') and not path.startswith('/dev/shm/'))]


MEMFD_NAME = '/memfd:HostMemory'   # the yuzu-family emulators' guest memory file (memfd_create)
PORT_MEMFD_NAME = '/memfd:longshot-guest'   # native Linux Longshot: its guest window, mapped at HOST_BASE
MEMFD_NAMES = (MEMFD_NAME, PORT_MEMFD_NAME)


def is_guest_memfd(path):
    """True for the link name or maps path of a guest memory file: an emulator's or Longshot's (pure)."""
    if path.endswith(' (deleted)'):
        path = path[:-len(' (deleted)')]
    return path in MEMFD_NAMES


def port_layout(read):
    """(HOST_BASE, GAMEDATA_SLOT) when the native port's fixed layout holds the GameData, else None.

    ``read(host, size)`` returns bytes or None (pure)."""
    if valid_slot(lambda guest, size: read(HOST_BASE + guest, size), GAMEDATA_SLOT):
        return HOST_BASE, GAMEDATA_SLOT
    return None


def covers(regions, host):
    """True when one of ``regions`` ((address, size, state)) holds ``host`` (pure)."""
    return any(address <= host < address + size for address, size, _ in regions)


def memfd_mappings(text):
    """(start, size, file offset, inode) of each /proc/<pid>/maps row of a guest memory file,
    whatever its protection (pure)."""
    rows = []
    for line in text.splitlines():
        fields = line.split(None, 5)
        if len(fields) < 6 or not is_guest_memfd(fields[5].strip()):
            continue
        try:
            start, end = (int(value, 16) for value in fields[0].split('-', 1))
            rows.append((start, end - start, int(fields[2], 16), int(fields[4])))
        except ValueError:
            continue
    return rows


class MemfdWindows:
    """Host addresses to offsets in the guest memory file, from its mappings (pure).

    Mappings that continue each other in both the address space and the file are joined; the
    emulator changes page protections often, never which file page an address shows.
    """
    def __init__(self, mappings):
        self.windows = []
        for start, size, offset, _ in sorted(mappings):
            last = self.windows[-1] if self.windows else None
            if last and last[0] + last[1] == start and last[2] + last[1] == offset:
                self.windows[-1] = (last[0], last[1] + size, last[2])
            else:
                self.windows.append((start, size, offset))
        self.starts = [window[0] for window in self.windows]

    def pieces(self, host, size):
        """[(file offset, length)] covering host..host+size, or None when part of it is not in the file."""
        result = []
        while size > 0:
            index = bisect.bisect_right(self.starts, host) - 1
            if index < 0:
                return None
            start, length, offset = self.windows[index]
            if host >= start + length:
                return None
            part = min(size, start + length - host)
            result.append((offset + host - start, part))
            host, size = host + part, size - part
        return result


def exe_link_name(target):
    """Name of the /proc/<pid>/exe target; an executable replaced on disk ends in ' (deleted)' (pure)."""
    if target.endswith(' (deleted)'):
        target = target[:-len(' (deleted)')]
    return plain_name(target.replace('\\', '/').rsplit('/', 1)[-1])


def names_match(names, wanted):
    """True when a process name is a wanted emulator's (``wanted``: plain names); a 15-character
    name may be a truncated /proc/<pid>/comm (pure)."""
    return any(name and (name in wanted or (len(name) == COMM_LENGTH and any(w.startswith(name) for w in wanted)))
               for name in names)


def linux_process_names(proc, pid):
    """Plain names of a process: its comm and the file name of its executable (when readable)."""
    names = set()
    try:
        names.add(plain_name(Path(proc, str(pid), 'comm').read_text(encoding='utf-8', errors='replace').strip()))
    except OSError:
        pass
    try:
        names.add(exe_link_name(os.readlink(os.path.join(proc, str(pid), 'exe'))))
    except (OSError, NotImplementedError, ValueError):
        pass
    return names


def linux_emulator_pids(emulators, proc='/proc', own=None):
    """Process ids whose comm or executable name is one of ``emulators`` (with or without '.exe')."""
    wanted = {plain_name(name) for name in emulators}
    try:
        entries = os.listdir(proc)
    except OSError:
        return []
    pids = sorted(int(entry) for entry in entries if entry.isdigit() and int(entry) != own)
    return [pid for pid in pids if names_match(linux_process_names(proc, pid), wanted)]


def linux_exe_path(proc, pid):
    """Full path of a process's executable ('' when unreadable), without a ' (deleted)' mark."""
    try:
        target = os.readlink(os.path.join(proc, str(pid), 'exe'))
    except (OSError, NotImplementedError, ValueError):
        return ''
    return target[:-len(' (deleted)')] if target.endswith(' (deleted)') else target


def linux_port_pids(proc='/proc', own=None):
    """Process ids of a native PC port (Longshot's Linux build): a known name, or an executable in
    a port folder. Its launcher and crash watcher match too; they have no guest window."""
    try:
        entries = os.listdir(proc)
    except OSError:
        return []
    pids = sorted(int(entry) for entry in entries if entry.isdigit() and int(entry) != own)
    return [pid for pid in pids if names_match(linux_process_names(proc, pid), set(KNOWN_NAMES))
            or is_port_process(linux_exe_path(proc, pid))]


def linux_game_port_pids(proc='/proc', own=None):
    """Native port PIDs that have a guest memory window mapped (excludes launchers, crash
    watchers, and PyInstaller wrapper processes)."""
    ignore = {os.getpid()}
    if own is not None:
        ignore.add(own)
    if hasattr(os, 'getppid'):
        ignore.add(os.getppid())
    self_exe = linux_exe_path(proc, os.getpid())
    active = []
    for pid in linux_port_pids(proc, own=own):
        if pid in ignore:
            continue
        pid_dir = Path(proc, str(pid))
        if not pid_dir.is_dir():
            continue
        exe = linux_exe_path(proc, pid)
        if self_exe and exe and exe == self_exe:
            continue
        fd_dir = pid_dir / 'fd'
        has_guest = False
        try:
            for entry in os.listdir(fd_dir):
                if entry.isdigit() and is_guest_memfd(os.readlink(str(fd_dir / entry))):
                    has_guest = True
                    break
        except OSError:
            pass
        if has_guest:
            active.append(pid)
            continue
        try:
            maps_text = (pid_dir / 'maps').read_text(encoding='utf-8', errors='replace')
        except OSError:
            maps_text = ''
        if maps_text and (
            memfd_mappings(maps_text)
            or covers(readable_regions(parse_maps(maps_text)), HOST_BASE + GAMEDATA_SLOT)
        ):
            active.append(pid)
    return active


def ptrace_scope(proc='/proc'):
    """Yama's kernel.yama.ptrace_scope (0 to 3), or None without Yama."""
    try:
        return int(Path(proc, 'sys', 'kernel', 'yama', 'ptrace_scope').read_text(encoding='ascii').strip())
    except (OSError, ValueError):
        return None


def denied_message(scope):
    """Why Linux refused to open the game's memory, and the fix (pure)."""
    if scope == 1:
        return ('Linux refused to read the game\'s memory: kernel.yama.ptrace_scope is 1 (only a parent '
                'process may read it). Fix: the game can allow it with prctl(PR_SET_PTRACER, '
                'PR_SET_PTRACER_ANY), or set kernel.yama.ptrace_scope to 0 (sysctl, as root).')
    if scope == 2:
        return ('Linux refused to read the game\'s memory: kernel.yama.ptrace_scope is 2 (administrators '
                'only). Fix: set kernel.yama.ptrace_scope to 0 (sysctl, as root).')
    if scope == 3:
        return ('Linux refused to read the game\'s memory: kernel.yama.ptrace_scope is 3 (no process may, '
                'and it stays so until a restart). Fix: set it to 0 in the boot settings (sysctl.d), then restart.')
    return ('Linux refused to read the game\'s memory' + (f' (kernel.yama.ptrace_scope is {scope})'
            if scope is not None else '') + ': run this application as the user who runs the game.')


class LinuxProcessMemory:
    """Memory of a native Linux game: Longshot's Linux build, or an emulator that has the game
    loaded (same interface as :class:`ProcessMemory`).

    Longshot keeps Hookshot's fixed layout (guest window at HOST_BASE, ``/memfd:longshot-guest``);
    an emulator's is found by :func:`emulator_layout`.

    First the game's guest memory file (``/memfd:HostMemory``, ``/memfd:longshot-guest``), opened again through
    ``/proc/<pid>/fd`` and read at the offsets ``/proc/<pid>/maps`` gives: both need only read
    access to the process, which kernel.yama.ptrace_scope 1 (SteamOS, Ubuntu) allows. Else
    ``/proc/<pid>/mem``, which needs ptrace access.

    Plain os.pread/os.pwrite (no libc through ctypes): the permission check happens once when the
    file is opened, and a read past the data just comes back short.
    """
    def __init__(self, proc='/proc'):
        self.proc, self.fd, self.pid, self.next_scan = proc, None, None, 0.0
        self.base, self.slot = HOST_BASE, GAMEDATA_SLOT
        self.failure = 'game not running'   # the last scan's answer, repeated until the next scan
        self.image = ''   # full path of the attached game's executable
        self.windows, self.memfd, self.inode, self.next_maps = None, None, None, 0.0   # memory file only
        self._pid_starttime = ''

    def _read_pid_state_and_starttime(self, pid):
        try:
            stat_txt = Path(self.proc, str(pid), 'stat').read_text(encoding='utf-8', errors='replace')
        except OSError:
            return None, ''
        rparen = stat_txt.rfind(')')
        if rparen < 0:
            return None, ''
        fields = stat_txt[rparen + 2:].split()
        if len(fields) < 20:
            return None, ''
        return fields[0], fields[19]

    def _open(self, pid, flags):
        return os.open(os.path.join(self.proc, str(pid), 'mem'), flags)

    def _maps(self, pid):
        try:
            return Path(self.proc, str(pid), 'maps').read_text(encoding='utf-8', errors='replace')
        except OSError:
            return ''

    def _regions(self, pid):
        return readable_regions(parse_maps(self._maps(pid)))

    def _guest_memfds(self, pid):
        """``/proc/<pid>/fd`` entries of the process's guest memory files, found by link name."""
        folder = os.path.join(self.proc, str(pid), 'fd')
        try:
            entries = sorted((entry for entry in os.listdir(folder) if entry.isdigit()), key=int)
        except OSError:
            return []
        paths = []
        for entry in entries:
            try:
                if is_guest_memfd(os.readlink(os.path.join(folder, entry))):
                    paths.append(os.path.join(folder, entry))
            except OSError:
                continue
        return paths

    @staticmethod
    def _read(fd, host, size):
        try:
            data = os.pread(fd, size, host)
        except (OSError, OverflowError):
            return None
        return data if len(data) == size else None

    @staticmethod
    def _read_file(fd, windows, host, size):
        pieces = windows.pieces(host, size)
        if pieces is None:
            return None
        data = b''
        for offset, length in pieces:
            try:
                part = os.pread(fd, length, offset)
            except (OSError, OverflowError):
                return None
            if len(part) != length:
                return None
            data += part
        return data

    @staticmethod
    def _layout(port, regions, read):
        return port_layout(read) if port else emulator_layout(regions, read)

    def _attach_memfd(self, pid, port=False):
        """(fd, path, inode, windows, layout) through a guest memory file of ``pid``, or None."""
        text = self._maps(pid)
        for path in self._guest_memfds(pid):
            try:
                fd = os.open(path, os.O_RDONLY)
            except OSError:
                continue
            try:
                inode = os.fstat(fd).st_ino
                mappings = [row for row in memfd_mappings(text) if row[3] == inode]
                windows = MemfdWindows(mappings)
                regions = [(start, size, MEM_COMMIT) for start, size, _, _ in mappings]
                layout = self._layout(port, regions, lambda host, size: self._read_file(fd, windows, host, size))
                if layout:
                    return fd, path, inode, windows, layout
            except Exception:
                os.close(fd)
                raise
            os.close(fd)
        return None

    def _read_attached(self, host, size):
        if self.fd is None:
            return None
        if self.windows is None:
            return self._read(self.fd, host, size)
        data = self._read_file(self.fd, self.windows, host, size)
        if data is None and time.monotonic() >= self.next_maps:
            # the game may have mapped more memory since: read the mappings again, at most once a second
            self.next_maps = time.monotonic() + 1
            self.windows = MemfdWindows([row for row in memfd_mappings(self._maps(self.pid)) if row[3] == self.inode])
            data = self._read_file(self.fd, self.windows, host, size)
        return data

    def attach(self):
        if self.fd is not None:
            pid_dir = Path(self.proc, str(self.pid))
            if pid_dir.is_dir():
                st_state, st_start = self._read_pid_state_and_starttime(self.pid)
                if st_state is None or (st_state not in ('Z', 'X', 'x') and (not self._pid_starttime or st_start == self._pid_starttime)):
                    return
            self.close()
        now = time.monotonic()
        if now < self.next_scan:
            raise LiveUnavailable(self.failure)
        self.next_scan = now + 5   # same pace as the Windows scan
        denied = False
        ports = set(linux_port_pids(self.proc, os.getpid()))
        emulators = set(linux_emulator_pids(emulator_exes(), self.proc, os.getpid())) - ports
        for pid in sorted(ports | emulators):
            port = pid in ports
            found = self._attach_memfd(pid, port)
            if found:
                self.fd, self.memfd, self.inode, self.windows, (self.base, self.slot) = found
                self.pid, self.image = pid, linux_exe_path(self.proc, pid)
                _, self._pid_starttime = self._read_pid_state_and_starttime(pid)
                return
            regions = self._regions(pid)
            if port and not covers(regions, HOST_BASE + GAMEDATA_SLOT):
                continue   # the port's launcher or crash watcher: no guest window
            try:
                fd = self._open(pid, os.O_RDONLY)
            except PermissionError:
                denied = True
                continue
            except OSError:
                continue
            try:
                layout = self._layout(port, regions, lambda host, size: self._read(fd, host, size))
                if layout:
                    self.fd, self.pid, self.image = fd, pid, linux_exe_path(self.proc, pid)
                    self.base, self.slot = layout
                    _, self._pid_starttime = self._read_pid_state_and_starttime(pid)
                    return
            except Exception:
                os.close(fd)
                raise
            os.close(fd)
        self.failure = denied_message(ptrace_scope(self.proc)) if denied else 'game not running'
        raise LiveUnavailable(self.failure)

    def read(self, guest, size):
        data = self._read_attached(self.base + guest, size)
        if data is None:
            raise LiveUnavailable(f'cannot read at {guest:#x}')
        return data

    def write(self, guest, data):
        """pwrite through a file opened for this write only."""
        if self.windows is not None:
            self._write_file(guest, data)
            return
        try:
            fd = self._open(self.pid, os.O_RDWR)
        except PermissionError:
            raise LiveUnavailable(denied_message(ptrace_scope(self.proc))) from None
        except OSError:
            raise LiveUnavailable('cannot open the game for writing') from None
        try:
            done = os.pwrite(fd, data, self.base + guest)
        except (OSError, OverflowError):
            done = -1
        finally:
            os.close(fd)
        if done != len(data):
            raise LiveUnavailable(f'cannot write at {guest:#x}')

    def _write_file(self, guest, data):
        pieces = self.windows.pieces(self.base + guest, len(data))
        if pieces is None:
            raise LiveUnavailable(f'cannot write at {guest:#x}')
        try:
            fd = os.open(self.memfd, os.O_RDWR)
        except OSError:
            raise LiveUnavailable('cannot open the game for writing') from None
        done = 0
        try:
            for offset, length in pieces:
                if os.pwrite(fd, data[done:done + length], offset) != length:
                    break
                done += length
        except (OSError, OverflowError):
            pass
        finally:
            os.close(fd)
        if done != len(data):
            raise LiveUnavailable(f'cannot write at {guest:#x}')

    def close(self):
        if self.fd is not None:
            try:
                os.close(self.fd)
            except OSError:
                pass
        self.fd, self.pid, self.image = None, None, ''
        self.windows, self.memfd, self.inode = None, None, None


class NoProcessMemory:
    """Systems without a memory reader: always unavailable."""
    def attach(self):
        raise LiveUnavailable('live memory reading needs Windows or Linux')

    def read(self, guest, size):
        raise LiveUnavailable('live memory reading needs Windows or Linux')

    def close(self):
        pass


class HosControlProcessMemory:
    """Official Longshot 4.0.0 `HOS_CONTROL` guest memory & game-state adapter.

    Matches the `ProcessMemory` / `LinuxProcessMemory` interface (`attach`, `read`, `write`, `close`),
    plus `read_many` batch snapshots and `status_game()` for sandbox-safe event/map/pos queries.
    """
    def __init__(self, endpoint=None):
        from oot_rando.tracker.hos_control import HosControlClient
        self.client = HosControlClient(endpoint)
        self.base, self.slot = 0, GAMEDATA_SLOT
        self.pid = None
        self.image = 'hos_control'
        self._last_game_status = None

    def attach(self):
        from oot_rando.tracker.hos_control import HosControlError
        ep = self.client.endpoint
        if not ep:
            raise LiveUnavailable('HOS_CONTROL not configured')
        if self.client.is_connected and self.client._connected_endpoint == ep:
            return
        try:
            st = self.client.status(timeout=1.0)
            self._last_game_status = st.get('game') if isinstance(st.get('game'), dict) else None
            if isinstance(st.get('pid'), int):
                self.pid = st['pid']
        except HosControlError as exc:
            self.client.close()
            raise LiveUnavailable(str(exc)) from exc

    def status_game(self):
        from oot_rando.tracker.hos_control import HosControlError
        try:
            st = self.client.status(timeout=1.0)
            game = st.get('game')
            self._last_game_status = dict(game) if isinstance(game, dict) else None
            return self._last_game_status
        except HosControlError as exc:
            self.client.close()
            raise LiveUnavailable(str(exc)) from exc

    def read(self, guest, size):
        from oot_rando.tracker.hos_control import HosControlError
        try:
            return self.client.mem_read(guest, size)
        except HosControlError as exc:
            if exc.code in ('closed', 'eof', 'io_error', 'connect_failed'):
                self.client.close()
            raise LiveUnavailable(f'cannot read at {guest:#x}: {exc}') from exc

    def read_many(self, ranges):
        from oot_rando.tracker.hos_control import HosControlError
        try:
            return self.client.mem_read_many(ranges)
        except HosControlError as exc:
            if exc.code in ('closed', 'eof', 'io_error', 'connect_failed'):
                self.client.close()
            raise LiveUnavailable(f'cannot batch-read via HOS_CONTROL: {exc}') from exc

    def write(self, guest, data):
        from oot_rando.tracker.hos_control import HosControlError
        try:
            self.client.mem_write(guest, data)
        except HosControlError as exc:
            if exc.code in ('closed', 'eof', 'io_error', 'connect_failed'):
                self.client.close()
            raise LiveUnavailable(f'cannot write at {guest:#x}: {exc}') from exc

    def close(self):
        self._last_game_status = None
        self.client.close()


def process_memory():
    """This system's process memory reader."""
    if os.name == 'nt':
        return ProcessMemory()
    if sys.platform.startswith('linux'):
        return LinuxProcessMemory()
    return NoProcessMemory()


class LiveGameData:
    """snapshot() -> {'bool': {hash: bool}, 'sha256': ...} or raises LiveUnavailable."""
    def __init__(self, memory=None):
        self._auto_hos = memory is None
        self._hos_memory = HosControlProcessMemory() if self._auto_hos else None
        self._fallback_memory = memory or process_memory()
        self.memory = self._fallback_memory
        self.transport = 'hos_control' if isinstance(memory, HosControlProcessMemory) else 'process_memory'

    def u64(self, guest):
        return struct.unpack('<Q', self.memory.read(guest, 8))[0]

    def u32(self, guest):
        return struct.unpack('<I', self.memory.read(guest, 4))[0]

    def _read_pair(self, addr_a, size_a, addr_b, size_b):
        batch_fn = getattr(self.memory, 'read_many', None)
        if callable(batch_fn):
            blobs = batch_fn([(addr_a, size_a), (addr_b, size_b)])
            return blobs[0], blobs[1]
        return self.memory.read(addr_a, size_a), self.memory.read(addr_b, size_b)

    def close(self):
        if self._hos_memory is not None:
            self._hos_memory.close()
        self._fallback_memory.close()

    def snapshot(self):
        from oot_rando.tracker.hos_control import resolve_hos_control_endpoint
        if not self._auto_hos:
            self.transport = 'hos_control' if isinstance(self.memory, HosControlProcessMemory) else 'process_memory'
            snap = self._snapshot_with_current_memory()
            if isinstance(self.memory, HosControlProcessMemory) and isinstance(self.memory._last_game_status, dict):
                snap['hos_game'] = dict(self.memory._last_game_status)
            return snap
        # Prefer fast local process memory (/memfd:longshot-guest or ReadProcessMemory, <0.5ms)
        # to avoid frame-synced HOS_CONTROL IPC stalls on the GUI thread.
        try:
            self.memory = self._fallback_memory
            snap = self._snapshot_with_current_memory()
            self.transport = 'process_memory'
            return snap
        except LiveUnavailable as local_err:
            if self._hos_memory is not None and resolve_hos_control_endpoint():
                try:
                    self.memory = self._hos_memory
                    snap = self._snapshot_with_current_memory()
                    self.transport = 'hos_control'
                    if isinstance(self._hos_memory._last_game_status, dict):
                        snap['hos_game'] = dict(self._hos_memory._last_game_status)
                    return snap
                except LiveUnavailable as hos_err:
                    self.memory = self._fallback_memory
                    if 'not loaded yet' in str(hos_err):
                        raise hos_err
                    raise local_err from hos_err
            raise

    @staticmethod
    def _unpack_table_header(blob):
        count = struct.unpack_from('<I', blob, 0)[0]
        entries = struct.unpack_from('<Q', blob, 8)[0]
        table = struct.unpack_from('<Q', blob, 16)[0]
        size = struct.unpack_from('<I', blob, 28)[0]
        return count, entries, table, size

    def _snapshot_with_current_memory(self):
        batch_fn = getattr(self.memory, 'read_many', None)
        prefetched_hdrs = None
        try:
            self.memory.attach()
            holder = self.u64(getattr(self.memory, 'slot', GAMEDATA_SLOT))
            manager = self.u64(holder) if holder else 0
            if not manager:
                raise LiveUnavailable('game data not loaded yet')
            if callable(batch_fn):
                b64_off = getattr(self, '_bool64_offset', None) or BOOL64_TYPE
                try:
                    hdr_blobs = batch_fn([
                        (manager + 16, 32),
                        (manager + b64_off, 16),
                        (manager + INT_MGR_OFFSET + 0x08, 32),
                        (manager + ENUM_MGR_OFFSET + 0x08, 32),
                        (manager + STRING64_MGR_OFFSET + 0x08, 32),
                        (manager + VECTOR3_MGR_OFFSET + 0x08, 32),
                    ])
                    prefetched_hdrs = {
                        'bool': self._unpack_table_header(hdr_blobs[0]),
                        'bool64': (b64_off, struct.unpack_from('<I', hdr_blobs[1], 0)[0], struct.unpack_from('<Q', hdr_blobs[1], 8)[0]),
                        'int': self._unpack_table_header(hdr_blobs[2]),
                        'enum': self._unpack_table_header(hdr_blobs[3]),
                        'strings': self._unpack_table_header(hdr_blobs[4]),
                        'vectors': self._unpack_table_header(hdr_blobs[5]),
                    }
                    count, entries, table, size = prefetched_hdrs['bool']
                except LiveUnavailable:
                    prefetched_hdrs = None
            if prefetched_hdrs is None:
                table, size = self.u64(manager + 32), self.u32(manager + 44)
                entries, count = self.u64(manager + 24), self.u32(manager + 16)
            if not (table and entries and 0 < size <= MAX_TABLE and 0 < count <= MAX_BOOLS):
                raise LiveUnavailable('unexpected GameData structure (game version?)')
            prefetched_data = {}
            if prefetched_hdrs is not None and callable(batch_fn):
                req_keys = []
                req_ranges = []
                req_keys.append(('bool', 'table'))
                req_ranges.append((table, size * 8))
                req_keys.append(('bool', 'entries'))
                req_ranges.append((entries, count * 24))
                b64_off, b64_cnt, b64_rec = prefetched_hdrs['bool64']
                if 0 < b64_cnt <= MAX_BOOLS and b64_rec and not (b64_rec & 7):
                    req_keys.append(('bool64', 'records'))
                    req_ranges.append((b64_rec, b64_cnt * BOOL64_RECORD))
                for tkey, esz in (
                    ('int', INT_ENTRY_SIZE),
                    ('enum', ENUM_ENTRY_SIZE),
                    ('strings', STRING64_ENTRY_SIZE),
                    ('vectors', VECTOR3_ENTRY_SIZE),
                ):
                    tc, te, tt, ts = prefetched_hdrs[tkey]
                    if tt and te and 0 < ts <= MAX_TABLE and 0 < tc <= MAX_BOOLS:
                        req_keys.append((tkey, 'table'))
                        req_ranges.append((tt, ts * 8))
                        req_keys.append((tkey, 'entries'))
                        req_ranges.append((te, tc * esz))
                total_bytes = sum(sz for _, sz in req_ranges)
                if total_bytes <= 512 * 1024:
                    blobs = batch_fn(req_ranges)
                    for k, blob in zip(req_keys, blobs):
                        prefetched_data[k] = blob
            if ('bool', 'table') in prefetched_data and ('bool', 'entries') in prefetched_data:
                raw_table = prefetched_data[('bool', 'table')]
                raw_entries = prefetched_data[('bool', 'entries')]
            else:
                raw_table, raw_entries = self._read_pair(table, size * 8, entries, count * 24)
        except LiveUnavailable as error:
            if 'not loaded yet' not in str(error):
                self.memory.close()
            raise
        except OSError as error:
            self.memory.close()
            raise LiveUnavailable(str(error)) from error
        self._layout = (table, size, entries, count)
        bools = parse_bools(raw_table, raw_entries, count)
        if SEQUENCE_IS_CHILDHOOD not in bools:
            self.memory.close()
            raise LiveUnavailable('GameData table not recognised')
        digest = hashlib.sha256(raw_entries)
        snapshot = {'bool': bools, 'bool64_complete': False}
        try:
            if ('bool64', 'records') in prefetched_data:
                b64_off, b64_cnt, _ = prefetched_hdrs['bool64']
                raw_records = prefetched_data[('bool64', 'records')]
                flags = parse_bool64(raw_records, b64_cnt)
                if flags is not None:
                    self._bool64_offset = b64_off
                    snapshot['bool64'] = flags
                    snapshot['bool64_complete'] = True
                    digest.update(raw_records)
            if not snapshot['bool64_complete']:
                snapshot['bool64'], raw_records = self._bool64(manager)
                snapshot['bool64_complete'] = True
                digest.update(raw_records)
        except LiveUnavailable as error:
            snapshot['bool64_status'] = str(error)
        try:
            snapshot['int'], raw_ints = self._scalar_table(
                manager, INT_MGR_OFFSET, INT_ENTRY_SIZE, INT_VAL_OFFSET, signed=True, probe=INT_PROBE,
                header=prefetched_hdrs['int'] if prefetched_hdrs else None,
                raw_pair=(prefetched_data[('int', 'table')], prefetched_data[('int', 'entries')])
                if ('int', 'table') in prefetched_data else None,
            )
            digest.update(raw_ints)
        except (LiveUnavailable, OverflowError) as error:
            snapshot['int_status'] = str(error)
        try:
            snapshot['enum'], raw_enums = self._scalar_table(
                manager, ENUM_MGR_OFFSET, ENUM_ENTRY_SIZE, ENUM_VAL_OFFSET, signed=False, probe=ENUM_PROBE,
                header=prefetched_hdrs['enum'] if prefetched_hdrs else None,
                raw_pair=(prefetched_data[('enum', 'table')], prefetched_data[('enum', 'entries')])
                if ('enum', 'table') in prefetched_data else None,
            )
            digest.update(raw_enums)
        except (LiveUnavailable, OverflowError) as error:
            snapshot['enum_status'] = str(error)
        try:
            snapshot['strings'], raw_strings = self._string_table(
                manager, STRING64_MGR_OFFSET, STRING64_ENTRY_SIZE, STRING64_VAL_OFFSET, probe=STRING64_PROBE,
                header=prefetched_hdrs['strings'] if prefetched_hdrs else None,
                raw_pair=(prefetched_data[('strings', 'table')], prefetched_data[('strings', 'entries')])
                if ('strings', 'table') in prefetched_data else None,
            )
            digest.update(raw_strings)
        except (LiveUnavailable, OverflowError) as error:
            snapshot['strings_status'] = str(error)
        try:
            snapshot['vectors'] = self._vector_table(
                manager, VECTOR3_MGR_OFFSET, VECTOR3_ENTRY_SIZE, VECTOR3_VAL_OFFSET, probe=VECTOR3_PROBE,
                header=prefetched_hdrs['vectors'] if prefetched_hdrs else None,
                raw_pair=(prefetched_data[('vectors', 'table')], prefetched_data[('vectors', 'entries')])
                if ('vectors', 'table') in prefetched_data else None,
            )
        except (LiveUnavailable, OverflowError) as error:
            snapshot['vectors_status'] = str(error)
        snapshot['sha256'] = digest.hexdigest()
        return snapshot

    def _scalar_table(self, manager, mgr_offset, entry_size, val_offset, *, signed, probe=None, header=None, raw_pair=None):
        if header is not None:
            count, entries, table, size = header
        else:
            count = self.u32(manager + mgr_offset + 0x08)
            entries = self.u64(manager + mgr_offset + 0x10)
            table = self.u64(manager + mgr_offset + 0x18)
            size = self.u32(manager + mgr_offset + 0x24)
        if not (table and entries and 0 < size <= MAX_TABLE and 0 < count <= MAX_BOOLS):
            raise LiveUnavailable('unexpected GameData scalar table')
        if raw_pair is not None:
            raw_table, raw_entries = raw_pair
        else:
            raw_table, raw_entries = self._read_pair(table, size * 8, entries, count * entry_size)
        values = parse_scalars(raw_table, raw_entries, count, entry_size, val_offset, signed=signed)
        if probe is not None and probe not in values:
            raise LiveUnavailable('GameData scalar probe not found')
        pack_fmt = "<Ii" if signed else "<II"
        packed = b"".join(struct.pack(pack_fmt, k, values[k]) for k in sorted(values))
        return values, packed

    def where(self):
        """Link's live position, facing and map (see :func:`parse_where`); LiveUnavailable when
        the game cannot be read. Reads only."""
        try:
            self.memory.attach()
            holder = self.u64(getattr(self.memory, 'slot', GAMEDATA_SLOT))
            manager = self.u64(holder) if holder else 0
            if not manager:
                raise LiveUnavailable('game data not loaded yet')
            headers = getattr(self, '_where_headers', None)
            if headers is None or headers[0] != manager:
                headers = (manager, type_headers(self.memory.read(manager, HEADER_AREA)), {})
                self._where_headers = headers
            values = {}
            for key, (stride, offset) in WHERE_ENTRIES.items():
                place = self._where_entry(headers, key)
                if place is not None:
                    values[key] = self.memory.read(place + offset, 64 if key == CURRENT_BANC else 12)
        except LiveUnavailable:
            self.memory.close()
            raise
        except OSError as error:
            self.memory.close()
            raise LiveUnavailable(str(error)) from error
        return parse_where(values)

    def _where_entry(self, headers, key, stride=None):
        """Guest address of ``key``'s entry, found in the type whose table knows it (cached)."""
        manager, found, cache = headers
        if key in cache:
            return cache[key]
        stride = stride or WHERE_ENTRIES[key][0]
        for offset, count, entries, table, size in found:
            try:
                index = probe_index(lambda n: self.memory.read(table + n * 8, 8), size, key)
            except (LiveUnavailable, OSError):
                continue
            if index is not None and index < count and offset != 16:   # +16: the Bools
                cache[key] = entries + index * stride
                return cache[key]
        cache[key] = None
        return None

    def strings(self, keys):
        """{hash: text or None} of String64 entries (diagnostic; reads only)."""
        try:
            self.memory.attach()
            holder = self.u64(getattr(self.memory, 'slot', GAMEDATA_SLOT))
            manager = self.u64(holder) if holder else 0
            if not manager:
                raise LiveUnavailable('game data not loaded yet')
            headers = getattr(self, '_where_headers', None)
            if headers is None or headers[0] != manager:
                headers = (manager, type_headers(self.memory.read(manager, HEADER_AREA)), {})
                self._where_headers = headers
            result = {}
            for key in keys:
                place = self._where_entry(headers, key, STRING64_ENTRY[0])
                raw = self.memory.read(place + STRING64_ENTRY[1], 64) if place is not None else None
                result[key] = raw.split(b'\0', 1)[0].decode('utf-8', 'replace') if raw is not None else None
        except LiveUnavailable:
            self.memory.close()
            raise
        except OSError as error:
            self.memory.close()
            raise LiveUnavailable(str(error)) from error
        return result

    def _string_table(self, manager, mgr_offset, entry_size, val_offset, *, max_len=64, probe=None, header=None, raw_pair=None):
        if header is not None:
            count, entries, table, size = header
        else:
            count = self.u32(manager + mgr_offset + 0x08)
            entries = self.u64(manager + mgr_offset + 0x10)
            table = self.u64(manager + mgr_offset + 0x18)
            size = self.u32(manager + mgr_offset + 0x24)
        if not (table and entries and 0 < size <= MAX_TABLE and 0 < count <= MAX_BOOLS):
            raise LiveUnavailable('unexpected GameData string table')
        if raw_pair is not None:
            raw_table, raw_entries = raw_pair
        else:
            raw_table, raw_entries = self._read_pair(table, size * 8, entries, count * entry_size)
        values = parse_strings(raw_table, raw_entries, count, entry_size, val_offset, max_len=max_len)
        if probe is not None and probe not in values:
            raise LiveUnavailable('GameData string probe not found')
        packed = b''.join(struct.pack('<I', k) + values[k].encode('utf-8') + b'\x00' for k in sorted(values))
        return values, packed

    def _vector_table(self, manager, mgr_offset, entry_size, val_offset, *, probe=None, header=None, raw_pair=None):
        if header is not None:
            count, entries, table, size = header
        else:
            count = self.u32(manager + mgr_offset + 0x08)
            entries = self.u64(manager + mgr_offset + 0x10)
            table = self.u64(manager + mgr_offset + 0x18)
            size = self.u32(manager + mgr_offset + 0x24)
        if not (table and entries and 0 < size <= MAX_TABLE and 0 < count <= MAX_BOOLS):
            raise LiveUnavailable('unexpected GameData vector table')
        if raw_pair is not None:
            raw_table, raw_entries = raw_pair
        else:
            raw_table, raw_entries = self._read_pair(table, size * 8, entries, count * entry_size)
        values = parse_vectors(raw_table, raw_entries, count, entry_size, val_offset)
        if probe is not None and probe not in values:
            raise LiveUnavailable('GameData vector probe not found')
        return values

    def _bool64(self, manager):
        """({key: True} of the set Bool64bitKey flags, raw records), or LiveUnavailable."""
        offsets = [self._bool64_offset] if getattr(self, '_bool64_offset', None) else []
        candidates = offsets + [BOOL64_TYPE] + [o for o in BOOL64_SCAN if o != BOOL64_TYPE]
        batch_fn = getattr(self.memory, 'read_many', None)
        if callable(batch_fn):
            try:
                blobs = batch_fn([(manager + off, 16) for off in candidates])
            except LiveUnavailable:
                blobs = None
            if blobs is not None:
                for offset, blob in zip(candidates, blobs):
                    count = struct.unpack_from('<I', blob, 0)[0]
                    records = struct.unpack_from('<Q', blob, 8)[0]
                    if not (0 < count <= MAX_BOOLS and records and not (records & 7)):
                        continue
                    try:
                        raw = self.memory.read(records, count * BOOL64_RECORD)
                    except LiveUnavailable:
                        continue
                    flags = parse_bool64(raw, count)
                    if flags is not None:
                        self._bool64_offset = offset
                        return flags, raw
                self._bool64_offset = None
                raise LiveUnavailable('Bool64bitKey flags not found (game version?)')
        for offset in candidates:
            try:
                count, records = self.u32(manager + offset), self.u64(manager + offset + 8)
                if not (0 < count <= MAX_BOOLS and records and not records & 7):
                    continue
                raw = self.memory.read(records, count * BOOL64_RECORD)
            except LiveUnavailable:
                continue
            flags = parse_bool64(raw, count)
            if flags is not None:
                self._bool64_offset = offset
                return flags, raw
        self._bool64_offset = None
        raise LiveUnavailable('Bool64bitKey flags not found (game version?)')


# Where Link is (read only). GameData keeps its other types the way it keeps the Bools: per
# type a header (u32 count, u64 entries at +8, u64 (hash, index) table at +16, its u32 size at
# +28) somewhere in the GameDataMgr's first 0x1000 bytes; the Bool header is the one at +16.
# Three of these entries are never saved and follow Link as he moves (names murmur3-hashed;
# all three are in our GameData survey, types and default values matching):
PLAYER_POS = 0x960AD56A     # Player_Pos_For_Map, Vector3: x, y, z in metres (actors' Translate)
PLAYER_ROT = 0xA4AEE8CD     # Player_Rot_For_Map, Float: facing
CURRENT_BANC = 0x1D6189DA   # Sequence_CurrentBanc, String64: 'Area/Map', e.g. 'LostWood/LostWood_Child'
WHERE_ENTRIES = {           # hash: (entry size, value offset)
    PLAYER_POS: (64, 36),
    PLAYER_ROT: (40, 28),
    CURRENT_BANC: (264, 116),
}
HEADER_AREA = 0x1000
STRING64_ENTRY = (264, 116)   # any String64: entry size, text offset
BANC_CHARS = frozenset('abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_/')


def type_headers(raw):
    """[(offset, count, entries, table, size)] of the plausible type headers in the manager's
    first bytes ``raw`` (pure)."""
    found = []
    for offset in range(0, len(raw) - 32 + 1, 8):
        count, entries, table, size = (struct.unpack_from('<I', raw, offset)[0],
                                       *struct.unpack_from('<QQ', raw, offset + 8),
                                       struct.unpack_from('<I', raw, offset + 28)[0])
        if (0 < count <= MAX_BOOLS and 0 < size <= MAX_TABLE and entries and table
                and not entries & 3 and not table & 3):
            found.append((offset, count, entries, table, size))
    return found


def probe_index(read_slot, size, key):
    """Index of ``key`` in an open-addressing (hash, index) table, or None. ``read_slot(n)``:
    the 8 bytes of slot n (pure)."""
    for probe in range(size):
        found, index = struct.unpack('<II', read_slot((key + probe) % size))
        if not found:
            return None
        if found == key:
            return index
    return None


def parse_banc(raw):
    """'Area/Map' from a String64's bytes, or None when it is not a map name (pure)."""
    text = raw.split(b'\0', 1)[0].decode('ascii', 'replace')
    return text if text and set(text) <= BANC_CHARS else None


def parse_where(values):
    """{'pos': (x, y, z) | None, 'rot': float | None, 'banc': str | None, 'map': str | None}
    from the raw values read (pure)."""
    pos = rot = None
    raw = values.get(PLAYER_POS)
    if raw is not None:
        xyz = struct.unpack_from('<3f', raw)
        pos = xyz if all(math.isfinite(v) and abs(v) < 1e6 for v in xyz) else None
    raw = values.get(PLAYER_ROT)
    if raw is not None:
        value = struct.unpack_from('<f', raw)[0]
        rot = value if math.isfinite(value) else None
    banc = parse_banc(values[CURRENT_BANC]) if values.get(CURRENT_BANC) is not None else None
    return {'pos': pos, 'rot': rot, 'banc': banc, 'map': banc.rsplit('/', 1)[-1] if banc else None}


def bool_slot(table, size, key):
    """Index of Bool ``key`` in the raw (hash, index) table, or None (pure)."""
    for probe in range(size):
        slot = (key + probe) % size
        found, index = struct.unpack_from('<II', table, slot * 8)
        if not found:
            return None
        if found == key:
            return index
    return None


def set_bool_in(data, key, value):
    """``data``: a LiveGameData. Writes Bool ``key`` (hash); False when the game does not know it."""
    data.snapshot()   # attach and check the structure
    table, size, entries, count = data._layout
    index = bool_slot(data.memory.read(table, size * 8), size, key)
    if index is None or index >= count:
        return False
    position = entries + index * 24 + 22
    current = data.memory.read(position, 1)[0]
    data.memory.write(position, bytes([(current & ~1) | int(bool(value))]))
    return True


# EventMgr, as Hookshot's teleport cheat reads it (hos_main.c, OOT_EVENTMGR_SLOT): a guest
# pointer to a holder whose first word is the manager; its u64 at +104 is non-zero while an
# event plays ("the Main sequence's 'Event' test"). Talks, cutscenes, chests are all events.
EVENTMGR_SLOT = 0x84C9E090
EVENT_PLAYING_OFFSET = 104


def event_playing_from(holder, manager, word):
    """Pure decision from the three words read (tested without a game)."""
    if not holder or not manager:
        raise LiveUnavailable('event manager not loaded yet')
    return word != 0


class LiveEventState:
    """``playing()`` -> bool, or raises LiveUnavailable. Uses HOS_CONTROL status when available, else reads 24 bytes."""
    def __init__(self, memory=None):
        self._auto_hos = memory is None
        self._hos_memory = HosControlProcessMemory() if self._auto_hos else None
        self._fallback_memory = memory or process_memory()
        self.memory = self._fallback_memory

    def u64(self, guest):
        return struct.unpack('<Q', self.memory.read(guest, 8))[0]

    def playing(self):
        from oot_rando.tracker.hos_control import resolve_hos_control_endpoint
        if self._auto_hos and self._hos_memory is not None and resolve_hos_control_endpoint():
            try:
                game = self._hos_memory.status_game()
                if isinstance(game, dict) and isinstance(game.get('event'), bool):
                    return bool(game['event'])
                self.memory = self._hos_memory
                return self._playing_from_memory()
            except LiveUnavailable:
                self._hos_memory.close()
                self.memory = self._fallback_memory
        if isinstance(self.memory, HosControlProcessMemory):
            game = self.memory.status_game()
            if isinstance(game, dict) and isinstance(game.get('event'), bool):
                return bool(game['event'])
        return self._playing_from_memory()

    def _playing_from_memory(self):
        try:
            self.memory.attach()
            holder = self.u64(getattr(self.memory, 'slot', GAMEDATA_SLOT) - GAMEDATA_SLOT + EVENTMGR_SLOT)
            manager = self.u64(holder) if holder else 0
            word = self.u64(manager + EVENT_PLAYING_OFFSET) if manager else 0
        except LiveUnavailable:
            self.memory.close()
            raise
        except OSError as error:
            self.memory.close()
            raise LiveUnavailable(str(error)) from error
        return event_playing_from(holder, manager, word)

    def close(self):
        if self._hos_memory is not None:
            try:
                self._hos_memory.close()
            except Exception:
                pass
        if self._fallback_memory is not None:
            try:
                self._fallback_memory.close()
            except Exception:
                pass

    def __del__(self):
        self.close()


def where_main(seconds=40.0, interval=1.0):
    """``python -m oot_rando memory --where``: Link's position, facing and map, once a second
    while you walk around (reads only)."""
    data, last = LiveGameData(), None
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            where = data.where()
        except LiveUnavailable as error:
            line = f'Cannot read the game: {error}'
        else:
            pos = where['pos'] and ', '.join(f'{v:.2f}' for v in where['pos'])
            rot = None if where['rot'] is None else f"{where['rot']:.3f}"
            line = f"map={where['banc']}  pos=({pos})  rot={rot}"
        if line != last:
            print(time.strftime('%H:%M:%S'), line, flush=True)
            last = line
        time.sleep(interval)


def watch_main(names, seconds=30.0, interval=0.05):
    """``python -m oot_rando memory --watch NAME…``: String64 game data (``PlayerStatus.EquipBoot``…)
    printed each time one changes, 20 times a second (reads only)."""
    from oot_rando.catalog.hashing import murmur3
    keys = {murmur3(name): name for name in names}
    data, last = LiveGameData(), None
    start = time.monotonic()
    while time.monotonic() - start < seconds:
        try:
            values = data.strings(list(keys))
            line = '  '.join(f'{keys[k]}={values[k]!r}' for k in keys)
        except LiveUnavailable as error:
            line = f'Cannot read the game: {error}'
        if line != last:
            print(f'{time.monotonic() - start:6.2f}s  {line}', flush=True)
            last = line
        time.sleep(interval)


def changes_main(seconds=30.0, interval=0.05):
    """``python -m oot_rando memory --changes``: every Bool of the game data that changes, as it
    changes (hash and new value), 20 times a second, plus PlayerStatus.EquipBoot (reads only)."""
    from oot_rando.catalog.hashing import murmur3
    boot = murmur3('PlayerStatus.EquipBoot')
    data, before, start = LiveGameData(), None, time.monotonic()
    while time.monotonic() - start < seconds:
        try:
            now = dict(data.snapshot()['bool'])
            now['EquipBoot'] = data.strings([boot])[boot]
        except LiveUnavailable as error:
            print(f'Cannot read the game: {error}', flush=True)
            time.sleep(1.0)
            continue
        if before is not None:
            changed = sorted((k for k in now if before.get(k) != now[k]), key=str)
            if changed:
                print(f'{time.monotonic() - start:6.2f}s  ' + '  '.join(f'{k}={now[k]}' for k in changed), flush=True)
        before = now
        time.sleep(interval)


def main(argv=()):
    """Diagnostic (game running; reads only): ``python -m oot_rando memory``."""
    argv = list(argv)
    if '--changes' in argv:
        return changes_main()
    if '--where' in argv:
        return where_main()
    if '--watch' in argv:
        return watch_main(argv[argv.index('--watch') + 1:] or ['PlayerStatus.EquipBoot'])
    try:
        data = LiveGameData().snapshot()
    except LiveUnavailable as error:
        print('Cannot read the game:', error)
    else:
        print(f"{len(data['bool'])} booleans read; Sequence_IsChildhood = {data['bool'][SEQUENCE_IS_CHILDHOOD]}")
    try:
        print('Event playing (dialogue, cutscene…):', LiveEventState().playing())
    except LiveUnavailable as error:
        print('Event state unreadable:', error)


if __name__ == '__main__':
    main()
