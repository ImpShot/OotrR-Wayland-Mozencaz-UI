import sys
"""Turbo A and skipping with X, by key presses sent to the game (nothing in the game changes).

Turbo A: hold A, A is pressed repeatedly (dialogues scroll fast). A short press stays
one press (an ocarina note, opening a door…); the taps start once A has been held
``HOLD_DELAY_S``, and only while the game plays an event (``live_memory.LiveEventState``,
seen within ``TURBO_EVENT_GRACE_S``: the state flickers); in free play (and memory
unreadable) a held A stays held (diving: the turbo without the memory, 11/11, broke
it, user test 12/11). Once the left stick moves during a hold, that hold stays a
plain held A (grabbing and pulling a block).

Hookshot (tools/host/nn_hid.c) reads the pads (XInput) and the keyboard
(``GetAsyncKeyState``) itself and ORs them: while the pad's A is held, the game sees
A held whatever is sent. So A is taken away from Hookshot: in hookshot_options.ini,
``pad_a=-1`` (no pad button) and ``key_a`` = ``VIRTUAL_A`` (F24, a key no keyboard
has); the A the player presses (the ini's former ``pad_a`` / ``key_a``, kept in
``turbo_binds.json``) is read here and played on F24. Hookshot reads the ini once,
when the game starts: a game started before the turbo keeps its A (no turbo until
it restarts). ``restore()`` (the app closing) writes the former A back, so a game
started without the app has its A; a game still running then has no A until it
restarts (the app warns).

Skip with X: a press of X while the game plays an event (cutscene, dialogue…,
``live_memory.LiveEventState``) is followed, ``SKIP_PLUS_DELAY_S`` later, by a press
of Plus (held ``SKIP_PLUS_HOLD_S``): the X itself reaches the game and brings up the
skip prompt, Plus confirms it, as the player did by hand (user request 12/11: X then
Plus worked, X alone should do it). The former version wanted X *held* 0.4 s and no
long hold was ever logged in the next test: the player taps X. Only during an event
(Plus in free play opens the pause menu); memory unreadable: no skip. Ocarina: Y
pressed during an event (a note; no item in a cutscene) cancels a waiting Plus and no
skip is sent until the event has ended or no note (A, X, Y) has been pressed for
``SKIP_LATCH_IDLE_S``. Pressing X again or A does not latch (the 12/11 version latched
on X X or X A: the player's repeated X then never skipped, "ocarina notes" in the log). Each X press during play is logged (``turbo.log``)
with what the memory said and whether Plus was sent.

``parse_binds``, ``remap_ini``, ``TurboClock``, ``ATurbo`` and ``SkipWithX`` are pure
(testable anywhere); ``TurboA`` is Windows-only.
"""
import ctypes
import json
import os
import threading
import time
from pathlib import Path

from oot_rando.pc_port import (
    KNOWN_EXES,
    is_longshot_profile_folder,
    is_port_folder,
    is_port_process,
    options_ini,
    port_exe,
)
from oot_rando.paths import data_dir

# Hookshot's pad codes (gpu/vk/vk_api.h HOS_PAD_*) -> XInput wButtons masks.
# Triggers are axes (bLeftTrigger / bRightTrigger > 64 in Hookshot).
PAD_LTRIGGER, PAD_RTRIGGER = 15, 16
PAD_TO_XINPUT = {
    0: 0x1000,   # SOUTH  (Xbox A)
    1: 0x2000,   # EAST   (Xbox B)
    2: 0x4000,   # WEST   (Xbox X)
    3: 0x8000,   # NORTH  (Xbox Y)
    4: 0x0020,   # BACK
    6: 0x0010,   # START
    7: 0x0040,   # LSTICK
    8: 0x0080,   # RSTICK
    9: 0x0100,   # LSHOULDER
    10: 0x0200,  # RSHOULDER
    11: 0x0001,  # UP
    12: 0x0002,  # DOWN
    13: 0x0004,  # LEFT
    14: 0x0008,  # RIGHT
}
# Hookshot's defaults (nn_hid.c pad_default / key_default) when the ini has no line.
DEFAULTS = {'pad_a': 1, 'key_a': (ord('E'), 0), 'pad_x': 3, 'key_x': (0x20, 0), 'pad_y': 2, 'key_y': (0, 0),
            'key_plus': (0x09, 0x0D),
            'key_move_up': (ord('W'), 0), 'key_move_down': (ord('S'), 0),
            'key_move_left': (ord('A'), 0), 'key_move_right': (ord('D'), 0)}
MOVE_KEYS = ('key_move_up', 'key_move_down', 'key_move_left', 'key_move_right')
VIRTUAL_A = 0x87   # VK_F24: the key Hookshot reads as A while the turbo runs
# One tap: held and released long enough for the game to see both (60 fps frames).
PRESS_S, RELEASE_S = 0.05, 0.05
# A held this long before the first tap: a short press is one press.
HOLD_DELAY_S = 0.3
# X pressed during an event: Plus this long after the press (the skip prompt is up),
# held this long (several frames at 60 fps).
SKIP_PLUS_DELAY_S = 0.25
SKIP_PLUS_HOLD_S = 0.12
# The event is looked for this long after the press (the memory state flickers).
SKIP_DECIDE_S = 0.25
# An event is over once not seen this long (ends the ocarina latch).
SKIP_END_GRACE_S = 0.5
# The turbo runs while an event was seen this recently (the memory state flickers).
TURBO_EVENT_GRACE_S = 0.5
# The ocarina latch ends once no note has been pressed this long (the event state can stay up).
SKIP_LATCH_IDLE_S = 4.0
# Left stick: moved past this (of 32767) = Link walks, pulls…
STICK_DEAD = 12000
LOG_MAX_BYTES = 256 * 1024


def parse_binds(text):
    """The bindings of hookshot_options.ini or Longshot 4.0.0 settings.toml: ``pad_*`` int or None, ``key_*`` (vk, vk)."""
    binds = dict(DEFAULTS)
    in_other_toml_table = False
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith('[') and stripped.endswith(']') and not stripped.startswith('[['):
            sec = stripped[1:-1].strip().strip('"').strip("'")
            # In Longshot 4.0.0 settings.toml, bindings live in `[lines]`; skip `["system/..."]` / mod tables.
            in_other_toml_table = ('/' in sec or '.' in sec) and sec != 'lines'
            continue
        if in_other_toml_table or stripped.startswith('#'):
            continue
        name, sep, value = line.partition('=')
        name = name.strip().strip('"').strip("'")
        if not sep or name not in DEFAULTS:
            continue
        raw_val = value.strip()
        if len(raw_val) >= 2 and raw_val[0] == raw_val[-1] and raw_val[0] in ('"', "'"):
            raw_val = raw_val[1:-1].strip()
        try:
            if name.startswith('pad_'):
                code = int(raw_val)
                binds[name] = code if code >= 0 else None
            else:
                parts = [int(p) for p in raw_val.split(',')[:2]] + [0, 0]
                binds[name] = tuple(v if 0 < v < 256 else 0 for v in parts[:2])
        except ValueError:
            continue
    return binds


def ini_a(binds):
    """The ini lines of an A binding: {'pad_a': '0', 'key_a': '69,0'}."""
    pad, keys = binds['pad_a'], binds['key_a']
    return {'pad_a': str(-1 if pad is None else pad), 'key_a': f'{keys[0]},{keys[1]}'}


TURBO_LINES = {'pad_a': '-1', 'key_a': f'{VIRTUAL_A},0'}


def is_remapped(text):
    """The ini already gives A to the turbo (``TURBO_LINES``)."""
    binds = parse_binds(text)
    return binds['pad_a'] is None and binds['key_a'] == (VIRTUAL_A, 0)


def _write_text_atomic(path, content):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f'.{path.name}.{os.getpid()}.turbo-tmp')
    try:
        tmp.write_text(content, encoding='utf-8')
        for attempt in range(5):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                if os.name != 'nt' or attempt >= 4:
                    raise
                time.sleep(0.03 * (attempt + 1))
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def set_ini_lines(text, lines):
    """``text`` with ``name=value`` for each of ``lines`` (replaced, or added at the end)."""
    out, done = [], set()
    for line in text.splitlines():
        name = line.partition('=')[0].strip()
        if name in lines and '=' in line:
            if name not in done:
                out.append(f'{name}={lines[name]}')
                done.add(name)
            continue
        out.append(line)
    out += [f'{name}={value}' for name, value in lines.items() if name not in done]
    return '\n'.join(out) + '\n'


def set_bind_lines_for_path(path, text, lines):
    """Update ``lines`` in either Longshot 4.0.0 ``settings/settings.toml`` (``[lines]``) or legacy ``.ini``."""
    from oot_rando.longshot_v4 import is_settings_toml_path, update_settings_toml_values
    if is_settings_toml_path(path):
        return update_settings_toml_values(text, {k: str(v) for k, v in lines.items()}, table_name='lines')
    return set_ini_lines(text, lines)


def _write_settings_atomic(path, content):
    """Write ``path`` atomically, holding ``.longshot-edit.lock`` when ``path`` belongs to a Longshot profile."""
    p = Path(path)
    prof_dir = None
    if p.parent.name.lower() == 'settings' and (p.parent.parent / 'profile.json').is_file():
        prof_dir = p.parent.parent
    elif (p.parent / 'profile.json').is_file():
        prof_dir = p.parent
    if prof_dir is not None:
        from oot_rando.longshot_v4 import profile_edit_lock
        with profile_edit_lock(prof_dir):
            _write_text_atomic(p, content)
    else:
        _write_text_atomic(p, content)


def remap_ini(text, saved=None):
    """(new ini/toml text, the player's A as ini lines) for the turbo.

    ``saved``: the A kept by an earlier run (used when the ini is already remapped,
    e.g. the app did not close normally). Remapped without anything saved: Hookshot's
    default A.
    """
    if is_remapped(text):
        player = dict(saved) if saved else ini_a(DEFAULTS)
    else:
        player = ini_a(parse_binds(text))
    if '[lines]' in text or '["' in text:
        from oot_rando.longshot_v4 import update_settings_toml_values
        return update_settings_toml_values(text, TURBO_LINES, table_name='lines'), player
    return set_ini_lines(text, TURBO_LINES), player


class TurboClock:
    """A's state from whether the player holds A and the time: held, then taps."""

    def __init__(self, press=PRESS_S, release=RELEASE_S, delay=HOLD_DELAY_S):
        self.press, self.release, self.delay = press, release, delay
        self.started = None

    def a_down(self, held, now, turbo=True):
        if not held:
            self.started = None
            return False
        if self.started is None:
            self.started = now
        elapsed = now - self.started - self.delay
        if elapsed < 0 or not turbo:
            return True   # (a short press, or a plain hold)
        return elapsed % (self.press + self.release) < self.press


class ATurbo:
    """One decision per poll (pure): the A the game sees, from the player's A and stick."""

    def __init__(self, delay=HOLD_DELAY_S, grace=TURBO_EVENT_GRACE_S):
        self.clock = TurboClock(delay=delay)
        self.grace, self.last_event = grace, None
        self.moved = False   # the stick moved during this hold
        self.hold = None     # {'start', 'taps', 'moved'} while A is held
        self.finished = []
        self.down = False

    def step(self, a, stick, now, event=True, enabled=True):
        """``event``: True / False / None (unreadable): the game plays an event."""
        if event is True:
            self.last_event = now
        in_event = self.last_event is not None and now - self.last_event < self.grace
        if a:
            if self.hold is None:
                self.hold, self.moved = {'start': now, 'taps': 0, 'moved': False, 'event': False}, False
            self.moved = self.moved or stick
            self.hold['moved'] = self.moved
            self.hold['event'] = self.hold['event'] or in_event
        elif self.hold is not None:
            self.hold['end'] = now
            self.finished.append(self.hold)
            self.hold = None
        want = self.clock.a_down(a, now, turbo=enabled and not self.moved and in_event)
        if want and not self.down and self.hold is not None and now - self.hold['start'] > 0:
            self.hold['taps'] += 1
        self.down = want
        return want


class SkipWithX:
    """A press of X during an event: Plus pressed ``delay`` later, held ``hold`` (pure).

    ``step(x, note, event, now, y=False)`` -> plus_down. ``x``: X held; ``note``:
    another note button held (A, Y); ``y``: Y held; ``event``: True / False / None
    (unreadable), read only when ``needs_event`` says so. One Plus per X press (X
    again while a Plus waits: the same Plus); Y pressed during an event cancels it and
    latches (no skip) until the event has ended or no note came for ``idle``.
    """

    def __init__(self, delay=SKIP_PLUS_DELAY_S, hold=SKIP_PLUS_HOLD_S, decide=SKIP_DECIDE_S,
                 grace=SKIP_END_GRACE_S, idle=SKIP_LATCH_IDLE_S):
        self.delay, self.hold, self.decide, self.grace, self.idle = delay, hold, decide, grace, idle
        self.prev_x = self.prev_note = self.prev_y = False
        self.last_note = None
        self.pending = None      # the X press waiting for its Plus: record
        self.plus_until = None
        self.latched, self.last_event = False, None
        self.finished = []

    def needs_event(self, x, now, y=False):
        return (x and not self.prev_x) or (y and not self.prev_y) or self.pending is not None or self.latched

    def ready_to_send(self, now):
        return (
            self.pending is not None
            and True in self.pending['events']
            and now - self.pending['start'] >= self.delay
        )

    def _finish(self, why):
        self.pending['result'] = why
        self.finished.append(self.pending)
        self.pending = None

    def step(self, x, note, event, now, y=False):
        x_down, note_down, y_down = x and not self.prev_x, note and not self.prev_note, y and not self.prev_y
        self.prev_x, self.prev_note, self.prev_y = x, note, y
        if event is True:
            self.last_event = now
        if self.latched and (self.last_event is None or now - self.last_event >= self.grace
                             or now - self.last_note >= self.idle):
            self.latched = False   # (the melody's event is over)
        if x_down or note_down or y_down:
            self.last_note = now
        if y_down and event is True:
            if self.pending is not None:
                self._finish('cancelled (Y: ocarina)')
            self.latched = True
        if x_down and self.pending is not None:
            x_down = False   # (X again: the Plus already waiting)
        if x_down:
            self.pending = {'start': now, 'events': set(), 'result': None}
            if self.latched:
                self._finish('no skip (ocarina notes in this event)')
        if self.pending is not None:
            self.pending['events'].add(event)
            seen = True in self.pending['events']
            if not seen and now - self.pending['start'] >= self.decide:
                self._finish('no skip (no event seen)')
            elif seen and now - self.pending['start'] >= self.delay:
                if event is True:
                    self._finish('Plus sent')
                    self.plus_until = now + self.hold
                else:
                    self._finish('no skip (event ended before Plus)')
        if self.plus_until is not None:
            if now < self.plus_until:
                return True
            self.plus_until = None
        return False


def describe_skip(record):
    """One log line for an X press during play."""
    events = record['events']
    seen = '/'.join(name for value, name in ((True, 'yes'), (False, 'no'), (None, 'unreadable')) if value in events)
    return f"X pressed: event {seen or '?'}, {record['result']}"


class EventGate:
    """The game's event state: ``open(now)`` -> True / False, or None when unreadable.

    ``playing()`` is cached ``ttl`` seconds.
    """

    def __init__(self, playing, ttl=0.1):
        self.playing, self.ttl = playing, ttl
        self.checked, self.value, self.error = None, None, None

    def open(self, now, force=False):
        if force or self.checked is None or now - self.checked >= self.ttl:
            self.checked = now
            try:
                self.value, self.error = bool(self.playing()), None
            except Exception as error:   # LiveUnavailable, or anything from the reader
                self.value, self.error = None, str(error)
        return self.value


def describe_hold(hold):
    """One log line for a finished A hold."""
    line = f"A held {hold['end'] - hold['start']:.2f} s: {hold['taps']} taps"
    if hold['moved']:
        line += ' (stick moved: plain hold)'
    elif not hold.get('event', True):
        line += ' (no event: plain hold)'
    return line


class TurboA:
    """Background thread; ``start()`` / ``stop()`` / ``restore()``. ``status`` describes its state."""

    def __init__(self, hookshot_root, poll=0.01, playing=None, log_path=None, state_path=None,
                 game_running=None):
        self.root, self.poll = Path(hookshot_root), poll
        self.playing = playing   # () -> bool; default: the game's event state in memory
        self.thread, self.running = None, False
        self.enabled = True
        self.status = 'Turbo A off'
        self.presses = 0
        self.last_hold = ''
        self.remapped = False
        self.log_path = Path(log_path) if log_path else data_dir() / 'turbo.log'
        self.state_path = Path(state_path) if state_path else data_dir() / 'app' / 'turbo_binds.json'
        self.game_running = game_running   # () -> bool; default: a PC port process (Hookshot, Longshot...)

    @property
    def ini(self):
        return options_ini(self.root)

    def _log(self, line):
        self.last_hold = line
        try:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            if self.log_path.exists() and self.log_path.stat().st_size > LOG_MAX_BYTES:
                self.log_path.replace(self.log_path.with_suffix('.old.log'))
            with self.log_path.open('a', encoding='utf-8') as stream:
                stream.write(time.strftime('%Y-%m-%d %H:%M:%S ') + line + '\n')
        except OSError:
            pass

    # ------------------------------------------------------- the ini
    def _saved(self):
        return _load_saved_player_binds(self.state_path)

    def remap(self):
        """Gives A to the turbo in the ini; returns the player's A bindings, or None."""
        try:
            text = self.ini.read_text(encoding='utf-8', errors='replace')
        except OSError:
            text = ''
        saved = self._saved()
        if is_any_remapped(text):
            player = dict(saved) if saved else ini_a(DEFAULTS)
        else:
            player = ini_a(parse_binds(text))
        new = set_bind_lines_for_path(self.ini, text, TURBO_LINES)
        try:
            _write_text_atomic(self.state_path, json.dumps(player))
            if new != text:
                _write_settings_atomic(self.ini, new)
        except (OSError, TimeoutError) as error:
            self.status = 'Turbo A: cannot write ' + self.ini.name + ' (' + str(error) + ')'
            return None
        self.remapped = True
        return parse_binds('\n'.join(f'{k}={v}' for k, v in player.items()))

    def restore(self):
        """Writes the player's A back in the ini (a game started without the app keeps its A)."""
        if not self.remapped and not (self.ini.is_file() and heal_remapped_ini(self.ini, self.state_path)):
            return
        heal_remapped_ini(self.ini, self.state_path)
        self.remapped = False

    def game_is_running(self):
        if self.game_running is not None:
            return self.game_running()
        if sys.platform.startswith("linux"):
            now = time.monotonic()
            cached_pid = getattr(self, "_cached_linux_game_pid", None)
            if cached_pid is not None:
                try:
                    stat_txt = Path("/proc", str(cached_pid), "stat").read_text(encoding="utf-8", errors="replace")
                    rparen = stat_txt.rfind(")")
                    if rparen >= 0 and stat_txt[rparen + 2 : rparen + 3] not in ("Z", "X", "x"):
                        return True
                except OSError:
                    pass
                self._cached_linux_game_pid = None
            last_scan = getattr(self, "_last_linux_proc_scan", 0.0)
            if now - last_scan < 2.0:
                return False
            self._last_linux_proc_scan = now
            try:
                from oot_rando.tracker.live_memory import linux_game_port_pids
                pids = linux_game_port_pids(own=os.getpid())
                self._cached_linux_game_pid = pids[0] if pids else None
                return bool(pids)
            except Exception:
                return False
        if os.name != 'nt':
            return False
        try:
            from oot_rando.tracker.game_overlay import _Win32
            hwnd, _pid = _Win32().find_game()
            if hwnd:
                return True
        except Exception:
            pass
        import subprocess
        exe = port_exe(self.root) if self.root.is_dir() else None
        names = [exe.name] if exe else list(KNOWN_EXES)
        for name in names:
            try:
                out = subprocess.run(
                    ['tasklist', '/FI', 'IMAGENAME eq ' + name, '/NH'],
                    capture_output=True,
                    text=True,
                    encoding='utf-8',
                    errors='replace',
                    timeout=5,
                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0x08000000),
                ).stdout
                if name.lower() in (out or '').lower():
                    return True
            except (OSError, subprocess.SubprocessError):
                continue
        return False

    # ---------------------------------------------------------- windows
    def _setup(self):
        from ctypes import wintypes
        from oot_rando.tracker.game_overlay import _Win32
        self.win = _Win32()
        self.user32 = ctypes.windll.user32
        self.user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
        self.user32.GetAsyncKeyState.restype = ctypes.c_short
        self.user32.GetForegroundWindow.argtypes = []
        self.user32.GetForegroundWindow.restype = wintypes.HWND
        self.user32.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]
        self.user32.MapVirtualKeyW.restype = wintypes.UINT
        self.user32.SendInput.argtypes = [wintypes.UINT, ctypes.c_void_p, ctypes.c_int]
        self.user32.SendInput.restype = wintypes.UINT
        self.xinput = None
        for name in ('xinput1_4.dll', 'xinput9_1_0.dll'):
            try:
                xi = getattr(ctypes.windll, name.replace('.dll', ''))
                xi.XInputGetState.argtypes = [wintypes.DWORD, ctypes.c_void_p]
                xi.XInputGetState.restype = wintypes.DWORD
                self.xinput = xi
                break
            except OSError:
                continue

        class GAMEPAD(ctypes.Structure):
            _fields_ = [('wButtons', wintypes.WORD), ('bLeftTrigger', ctypes.c_ubyte),
                        ('bRightTrigger', ctypes.c_ubyte), ('sThumbLX', ctypes.c_short),
                        ('sThumbLY', ctypes.c_short), ('sThumbRX', ctypes.c_short), ('sThumbRY', ctypes.c_short)]

        class STATE(ctypes.Structure):
            _fields_ = [('dwPacketNumber', wintypes.DWORD), ('Gamepad', GAMEPAD)]

        class KEYBDINPUT(ctypes.Structure):
            _fields_ = [('wVk', wintypes.WORD), ('wScan', wintypes.WORD), ('dwFlags', wintypes.DWORD),
                        ('time', wintypes.DWORD), ('dwExtraInfo', ctypes.c_size_t)]

        class _UNION(ctypes.Union):
            # MOUSEINPUT is the largest member: keep INPUT's size right for SendInput.
            _fields_ = [('ki', KEYBDINPUT), ('pad', ctypes.c_byte * 32)]

        class INPUT(ctypes.Structure):
            _fields_ = [('type', wintypes.DWORD), ('u', _UNION)]

        self.STATE, self.INPUT = STATE, INPUT
        self.pad_retry = [0.0] * 4

    def _pads(self):
        """The connected pads' states (absent pad: as Hookshot, retried once a second)."""
        if self.xinput is None:
            return []
        now, pads = time.monotonic(), []
        for index in range(4):
            if now < self.pad_retry[index]:
                continue
            state = self.STATE()
            if self.xinput.XInputGetState(index, ctypes.byref(state)) != 0:
                self.pad_retry[index] = now + 1.0
                continue
            pads.append(state.Gamepad)
        return pads

    @staticmethod
    def _pad_held(pads, code):
        if code is None:
            return False
        for pad in pads:
            if code == PAD_LTRIGGER and pad.bLeftTrigger > 64 or code == PAD_RTRIGGER and pad.bRightTrigger > 64:
                return True
            if pad.wButtons & PAD_TO_XINPUT.get(code, 0):
                return True
        return False

    def _key_held(self, keys):
        return any(vk and self.user32.GetAsyncKeyState(vk) & 0x8000 for vk in keys)

    def _game_in_front(self):
        hwnd = self.user32.GetForegroundWindow()
        return bool(hwnd) and is_port_process(self.win.exe(self.win.pid(hwnd)))

    def _send(self, vk, down):
        event = self.INPUT(type=1)   # INPUT_KEYBOARD
        event.u.ki.wVk = vk
        event.u.ki.wScan = self.user32.MapVirtualKeyW(vk, 0)
        event.u.ki.dwFlags = 0 if down else 0x0002   # KEYEVENTF_KEYUP
        self.user32.SendInput(1, ctypes.byref(event), ctypes.sizeof(self.INPUT))

    # ------------------------------------------------------------ loop
    def start(self):
        if sys.platform.startswith("linux"):
            return self._start_linux()
        if os.name != 'nt':
            self.status = 'Turbo A: Windows and Linux only'
            return False
        if self.running:
            return True
        if not is_port_folder(self.root) and not is_longshot_profile_folder(self.root) and not self.ini.exists():
            self.status = 'Turbo A: game folder not found (Hookshot / Longshot)'
            return False
        running_before = self.game_is_running()
        player = self.remap()
        if player is None:
            return False
        if not getattr(self, '_restore_at_exit', False):
            # The app ending another way than its window (exception, sys.exit) still gives
            # the game its A back; a killed process is mended by remap_ini at the next start.
            import atexit
            atexit.register(self.restore)
            self._restore_at_exit = True
        self._setup()
        binds = read_binds(self.root)
        plus = binds['key_plus'][0] or binds['key_plus'][1]
        self.player, self.binds, self.plus = player, binds, plus
        if self.playing is None:
            from oot_rando.tracker.live_memory import LiveEventState
            self._live_event_state = LiveEventState()
            self.playing = self._live_event_state.playing
        self.gate = EventGate(self.playing)
        self.running = True
        self.status = (('Turbo A on: hold A in a dialogue (events only)' if self.enabled else 'Turbo A off')
                       + '; press X to skip a cutscene'
                       + (' (restart the game for turbo A)' if running_before else ''))
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()
        return True

    def stop(self):
        self.running = False
        les = getattr(self, '_live_event_state', None)
        if les is not None:
            try:
                les.close()
            except Exception:
                pass
            self._live_event_state = None
        if self.thread:
            self.thread.join(timeout=1.5)
            self.thread = None
        self.restore()
        self.status = 'Turbo A off'

    def _run(self):
        turbo, skip = ATurbo(), SkipWithX()
        a_down = plus_down = False
        front_checked, front = 0.0, False
        player_keys, move_keys = self.player['key_a'], tuple(vk for n in MOVE_KEYS for vk in self.binds[n])
        try:
            while self.running:
                now = time.monotonic()
                if now - front_checked > 0.25:
                    front, front_checked = self._game_in_front(), now
                pads = self._pads() if front else []
                a = front and (self._pad_held(pads, self.player['pad_a']) or self._key_held(player_keys))
                stick = front and (any(abs(p.sThumbLX) > STICK_DEAD or abs(p.sThumbLY) > STICK_DEAD for p in pads)
                                   or self._key_held(move_keys))
                x = front and (self._pad_held(pads, self.binds['pad_x']) or self._key_held(self.binds['key_x']))
                y = front and (self._pad_held(pads, self.binds['pad_y']) or self._key_held(self.binds['key_y']))
                # (memory read only while A is held or around an X/Y press; force fresh check right before Plus)
                event = (
                    self.gate.open(now, force=skip.ready_to_send(now))
                    if a or skip.needs_event(x, now, y=y)
                    else False
                )
                want_a = turbo.step(a, stick, now, event, enabled=self.enabled)
                want_plus = bool(self.plus) and skip.step(x, a or y, event, now, y=y)
                if want_a != a_down:
                    self._send(VIRTUAL_A, want_a)
                    a_down = want_a
                    self.presses += want_a
                if want_plus != plus_down:
                    self._send(self.plus, want_plus)
                    plus_down = want_plus
                while skip.finished:
                    record = skip.finished.pop(0)
                    if record['events'] != {False}:   # (X in free play: an item, not logged)
                        self._log(describe_skip(record))
                while turbo.finished:
                    hold = turbo.finished.pop(0)
                    if hold['end'] - hold['start'] >= HOLD_DELAY_S:
                        self._log(describe_hold(hold))
                time.sleep(self.poll)
        finally:
            if a_down:
                self._send(VIRTUAL_A, False)
            if plus_down:
                self._send(self.plus, False)


def read_binds(hookshot_root):
    try:
        text = options_ini(hookshot_root).read_text(encoding='utf-8', errors='replace')
    except OSError:
        text = ''
    return parse_binds(text)


# --- Linux uinput + evdev backend ---
try:
    import fcntl
except ImportError:
    fcntl = None  # type: ignore[assignment]
import struct

_EV_SYN = 0x00
_EV_KEY = 0x01
_EV_ABS = 0x03
_SYN_REPORT = 0x00

_UI_SET_EVBIT = 0x40045564
_UI_SET_KEYBIT = 0x40045565
_UI_DEV_SETUP = 0x405C5503
_UI_DEV_CREATE = 0x5501
_UI_DEV_DESTROY = 0x5502

_LINUX_TURBO_CANDIDATES = (
    (48, 11),   # VK_0 -> KEY_0
    (57, 10),   # VK_9 -> KEY_9
    (56, 9),    # VK_8 -> KEY_8
    (55, 8),    # VK_7 -> KEY_7
)

_VK_TO_EVKEY = {
    0x09: 15, 0x0D: 28, 0x10: 42, 0x11: 29, 0x12: 56, 0x1B: 1, 0x20: 57,
    48: 11, 49: 2, 50: 3, 51: 4, 52: 5, 53: 6, 54: 7, 55: 8, 56: 9, 57: 10,
    65: 30, 66: 48, 67: 46, 68: 32, 69: 18, 70: 33, 71: 34, 72: 35, 73: 23,
    74: 36, 75: 37, 76: 38, 77: 50, 78: 49, 79: 24, 80: 25, 81: 16, 82: 19,
    83: 31, 84: 20, 85: 22, 86: 47, 87: 17, 88: 45, 89: 21, 90: 44,
    0x87: 194,
}

_PAD_TO_EVBTN = {
    0: 0x130,   # SOUTH
    1: 0x131,   # EAST
    2: 0x134,   # WEST
    3: 0x133,   # NORTH
    4: 0x13A,   # BACK / SELECT
    6: 0x13B,   # START
    7: 0x13D,   # THUMBL
    8: 0x13E,   # THUMBR
    9: 0x136,   # TL
    10: 0x137,  # TR
    11: 0x220,  # DPAD_UP
    12: 0x221,  # DPAD_DOWN
    13: 0x222,  # DPAD_LEFT
    14: 0x223,  # DPAD_RIGHT
}


def _is_linux_remapped(text):
    binds = parse_binds(text)
    if binds["pad_a"] is not None:
        return False
    cand_vks = {vk for vk, _ev in _LINUX_TURBO_CANDIDATES}
    k0, k1 = binds["key_a"]
    return k0 in cand_vks or k1 in cand_vks


def is_any_remapped(text):
    """True when ``text`` holds a TurboA sentinel remap (Windows F24/135 or Linux uinput key with pad_a=-1)."""
    if is_remapped(text) or _is_linux_remapped(text):
        return True
    binds = parse_binds(text)
    return binds["pad_a"] is None and VIRTUAL_A in binds["key_a"]


def _load_saved_player_binds(state_path):
    if not state_path:
        return None
    try:
        data = json.loads(Path(state_path).read_text(encoding="utf-8"))
        cand = {k: str(data[k]) for k in ("pad_a", "key_a")}
        cand_txt = f"pad_a={cand['pad_a']}\nkey_a={cand['key_a']}\n"
        if is_any_remapped(cand_txt):
            return None
        return cand
    except (OSError, ValueError, KeyError, TypeError):
        return None


def heal_remapped_ini(ini_path, state_path=None):
    """If ``ini_path`` still holds TurboA's remapped sentinel, restore the player's saved (or default) A binding."""
    p = Path(ini_path)
    if not p.is_file():
        return False
    try:
        text = p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    if not is_any_remapped(text):
        return False
    player = _load_saved_player_binds(state_path) or ini_a(DEFAULTS)
    try:
        _write_settings_atomic(p, set_bind_lines_for_path(p, text, player))
        return True
    except (OSError, TimeoutError):
        return False


def _eviocgbit(ev_type, length):
    return 0x80004520 | ((length & 0x1FFF) << 16) | (ev_type & 0xFF)


def _eviocgabs(axis):
    return 0x80184540 + (axis & 0x3F)


def _eviocgname(length):
    return 0x80004506 | ((length & 0x1FFF) << 16)


def _test_bit(buf, bit):
    idx = bit >> 3
    return idx < len(buf) and bool(buf[idx] & (1 << (bit & 7)))


class _LinuxInputHub:
    EVENT_STRUCT = struct.Struct("<qqHHi")
    UINPUT_NAME = b"OoT-Randomizer-TurboA"

    def __init__(self):
        self.uinput_fd = None
        self.devices = {}
        self._ignored_devices = set()
        self.last_scan = 0.0

    def open_uinput(self, keycodes):
        fd = os.open("/dev/uinput", os.O_WRONLY | os.O_NONBLOCK)
        try:
            fcntl.ioctl(fd, _UI_SET_EVBIT, _EV_KEY)
            for code in set(keycodes):
                if code > 0:
                    fcntl.ioctl(fd, _UI_SET_KEYBIT, int(code))
            name_padded = self.UINPUT_NAME.ljust(80, bytes([0]))[:80]
            setup_pkt = struct.pack("<HHHH80sI", 0x03, 0x1209, 0x5472, 1, name_padded, 0)
            fcntl.ioctl(fd, _UI_DEV_SETUP, setup_pkt)
            fcntl.ioctl(fd, _UI_DEV_CREATE)
            self.uinput_fd = fd
        except Exception:
            os.close(fd)
            raise

    def send_evkey(self, ev_code, down):
        if self.uinput_fd is None or not ev_code:
            return
        try:
            pkt = (
                self.EVENT_STRUCT.pack(0, 0, _EV_KEY, int(ev_code), 1 if down else 0)
                + self.EVENT_STRUCT.pack(0, 0, _EV_SYN, _SYN_REPORT, 0)
            )
            os.write(self.uinput_fd, pkt)
        except OSError:
            pass

    def scan_devices(self):
        dev_dir = Path("/dev/input")
        if not dev_dir.is_dir():
            return False, False
        seen = set()
        for ev_path in sorted(dev_dir.glob("event*")):
            p_str = str(ev_path)
            seen.add(p_str)
            if p_str in self.devices or p_str in self._ignored_devices:
                continue
            if not os.access(ev_path, os.R_OK):
                continue
            try:
                fd = os.open(p_str, os.O_RDONLY | os.O_NONBLOCK)
            except OSError:
                continue
            try:
                raw_name = fcntl.ioctl(fd, _eviocgname(128), bytes(128))
                dev_name = raw_name.split(bytes([0]), 1)[0].decode("utf-8", errors="ignore")
                if dev_name == "OoT-Randomizer-TurboA" or "ydotoold" in dev_name.lower():
                    os.close(fd)
                    self._ignored_devices.add(p_str)
                    continue
                key_bits = bytearray(96)
                try:
                    fcntl.ioctl(fd, _eviocgbit(_EV_KEY, 96), key_bits)
                except OSError:
                    pass
                abs_bits = bytearray(8)
                try:
                    fcntl.ioctl(fd, _eviocgbit(_EV_ABS, 8), abs_bits)
                except OSError:
                    pass
                is_pad = _test_bit(key_bits, 0x130) or _test_bit(key_bits, 0x131)
                is_kbd = _test_bit(key_bits, 18) and _test_bit(key_bits, 57) and _test_bit(key_bits, 30)
                if not is_pad and not is_kbd:
                    os.close(fd)
                    self._ignored_devices.add(p_str)
                    continue
                abs_bounds = {}
                if is_pad:
                    for ax in (0x00, 0x01, 0x02, 0x05, 0x09, 0x0A, 0x10, 0x11):
                        if _test_bit(abs_bits, ax):
                            try:
                                raw_abs = fcntl.ioctl(fd, _eviocgabs(ax), bytes(24))
                                val, mn, mx, _fz, _fl, _rs = struct.unpack("<iiiiii", raw_abs)
                                abs_bounds[ax] = (mn, mx, val)
                            except OSError:
                                pass
                self.devices[p_str] = {
                    "fd": fd,
                    "is_pad": is_pad,
                    "is_kbd": is_kbd,
                    "keys": set(),
                    "abs": {ax: b[2] for ax, b in abs_bounds.items()},
                    "bounds": {ax: (b[0], b[1]) for ax, b in abs_bounds.items()},
                }
            except Exception:
                try:
                    os.close(fd)
                except OSError:
                    pass

        for dead in [p for p in self.devices if p not in seen]:
            self._close_dev(dead)
        self._ignored_devices.intersection_update(seen)
        return self.capabilities()

    def capabilities(self):
        has_pad = any(d["is_pad"] for d in self.devices.values())
        has_kbd = any(d["is_kbd"] for d in self.devices.values())
        return has_pad, has_kbd

    def _close_dev(self, key):
        info = self.devices.pop(key, None)
        if info is not None:
            try:
                os.close(info["fd"])
            except OSError:
                pass

    def poll_events(self):
        sz = self.EVENT_STRUCT.size
        for key in list(self.devices.keys()):
            info = self.devices.get(key)
            if info is None:
                continue
            fd = info["fd"]
            while True:
                try:
                    buf = os.read(fd, sz * 64)
                except BlockingIOError:
                    break
                except OSError:
                    self._close_dev(key)
                    break
                if not buf:
                    break
                n = len(buf) // sz
                for i in range(n):
                    _s, _u, ev_t, code, val = self.EVENT_STRUCT.unpack_from(buf, i * sz)
                    if ev_t == _EV_KEY:
                        if val:
                            info["keys"].add(code)
                        else:
                            info["keys"].discard(code)
                    elif ev_t == _EV_ABS:
                        info["abs"][code] = val

    def _norm_stick(self, info, ax):
        if ax not in info["abs"] or ax not in info["bounds"]:
            return 0
        mn, mx = info["bounds"][ax]
        if mx <= mn:
            return 0
        mid = (mn + mx) / 2.0
        half = (mx - mn) / 2.0
        return int(round(((info["abs"][ax] - mid) / half) * 32767.0))

    def _norm_trig(self, info, axes):
        best = 0
        for ax in axes:
            if ax in info["abs"] and ax in info["bounds"]:
                mn, mx = info["bounds"][ax]
                if mx > mn:
                    v = int(round(((info["abs"][ax] - mn) / float(mx - mn)) * 255.0))
                    if v > best:
                        best = v
        return best

    def pad_held(self, pad_code):
        if pad_code is None:
            return False
        ev_btn = _PAD_TO_EVBTN.get(pad_code)
        for info in self.devices.values():
            if not info["is_pad"]:
                continue
            if ev_btn and ev_btn in info["keys"]:
                return True
            if pad_code == PAD_LTRIGGER and (0x138 in info["keys"] or self._norm_trig(info, (0x02, 0x0A)) > 64):
                return True
            if pad_code == PAD_RTRIGGER and (0x139 in info["keys"] or self._norm_trig(info, (0x05, 0x09)) > 64):
                return True
            if pad_code == 11 and info["abs"].get(0x11, 0) < 0:
                return True
            if pad_code == 12 and info["abs"].get(0x11, 0) > 0:
                return True
            if pad_code == 13 and info["abs"].get(0x10, 0) < 0:
                return True
            if pad_code == 14 and info["abs"].get(0x10, 0) > 0:
                return True
        return False

    def stick_moved(self):
        for info in self.devices.values():
            if not info["is_pad"]:
                continue
            if abs(self._norm_stick(info, 0x00)) > STICK_DEAD or abs(self._norm_stick(info, 0x01)) > STICK_DEAD:
                return True
        return False

    def key_held(self, vks):
        ev_targets = {_VK_TO_EVKEY.get(vk) for vk in vks if vk and _VK_TO_EVKEY.get(vk)}
        if not ev_targets:
            return False
        for info in self.devices.values():
            if info["is_kbd"] and (info["keys"] & ev_targets):
                return True
        return False

    def close(self):
        for key in list(self.devices.keys()):
            self._close_dev(key)
        if self.uinput_fd is not None:
            try:
                fcntl.ioctl(self.uinput_fd, _UI_DEV_DESTROY)
            except OSError:
                pass
            try:
                os.close(self.uinput_fd)
            except OSError:
                pass
            self.uinput_fd = None


def _turbo_start_linux(self):
    if self.running:
        return True
    if not is_port_folder(self.root) and not is_longshot_profile_folder(self.root) and not self.ini.exists():
        self.status = "Turbo A: game folder not found (Hookshot / Longshot)"
        return False
    if not os.access("/dev/uinput", os.W_OK):
        self.status = "Turbo A: /dev/uinput is not writable"
        return False

    # Heal any leftover remap from an unclean exit before inspecting binds
    heal_remapped_ini(self.ini, self.state_path)

    binds = read_binds(self.root)
    used_vks = set()
    for k, v in binds.items():
        if k.startswith("key_") and isinstance(v, tuple):
            used_vks.update(v)
    chosen_vk, chosen_ev = 48, 11
    for vk_cand, ev_cand in _LINUX_TURBO_CANDIDATES:
        if vk_cand not in used_vks:
            chosen_vk, chosen_ev = vk_cand, ev_cand
            break

    plus_vk = binds["key_plus"][0] or binds["key_plus"][1] or 0x09
    plus_ev = _VK_TO_EVKEY.get(plus_vk, 15)

    hub = _LinuxInputHub()
    try:
        hub.open_uinput([chosen_ev, plus_ev])
    except Exception as exc:
        hub.close()
        self.status = "Turbo A: uinput setup failed (" + str(exc) + ")"
        return False

    self._linux_hub = hub
    self._linux_vk = chosen_vk
    self._linux_ev = chosen_ev
    self._linux_plus_ev = plus_ev
    self.binds = binds
    self.plus = plus_vk

    if not getattr(self, "_restore_at_exit", False):
        import atexit
        atexit.register(self.restore)
        self._restore_at_exit = True

    if self.playing is None:
        from oot_rando.tracker.live_memory import LiveEventState
        self._live_event_state = LiveEventState()
        self.playing = self._live_event_state.playing
    self.gate = EventGate(self.playing)
    self.running = True

    has_pad, has_kbd = hub.scan_devices()
    if has_pad or has_kbd:
        self._apply_linux_remap(has_kbd)
    else:
        self.status = (
            ("Turbo A waiting for controller" if self.enabled else "Turbo A off")
            + " (plug in a gamepad, or grant /dev/input keyboard read access)"
        )

    self.thread = threading.Thread(target=self._run_linux, daemon=True)
    self.thread.start()
    return True


def _turbo_apply_linux_remap(self, has_kbd):
    if not self.running:
        return False
    running_before = self.game_is_running()
    try:
        text = self.ini.read_text(encoding="utf-8", errors="replace")
    except OSError:
        text = ""
    saved = self._saved()
    if is_any_remapped(text):
        player_lines = dict(saved) if saved else ini_a(DEFAULTS)
    else:
        player_lines = ini_a(parse_binds(text))
    player_parsed = parse_binds(chr(10).join(f"{k}={v}" for k, v in player_lines.items()))
    k1 = player_parsed["key_a"][0] or ord("E")
    target_key_a = f"{self._linux_vk},0" if has_kbd else f"{k1},{self._linux_vk}"
    new_text = set_bind_lines_for_path(self.ini, text, {"pad_a": "-1", "key_a": target_key_a})
    try:
        _write_text_atomic(self.state_path, json.dumps(player_lines))
        if new_text != text:
            _write_settings_atomic(self.ini, new_text)
    except (OSError, TimeoutError) as exc:
        self.status = "Turbo A: cannot write " + self.ini.name + " (" + str(exc) + ")"
        return False
    self.player = player_parsed
    self.remapped = True
    self.status = (
        ("Turbo A on: hold A in a dialogue (events only)" if self.enabled else "Turbo A off")
        + "; press X to skip a cutscene"
        + (" (restart the game for turbo A)" if running_before else "")
    )
    return True


def _turbo_linux_game_active(self):
    if not self.game_is_running():
        return False
    if getattr(self, "ui_window_active", False):
        return False
    return True


def _turbo_run_linux(self):
    hub = self._linux_hub
    turbo, skip = ATurbo(), SkipWithX()
    a_down = plus_down = False
    front_checked, front = 0.0, False
    scan_checked = time.monotonic()
    move_keys = tuple(vk for n in MOVE_KEYS for vk in self.binds[n])
    try:
        while self.running:
            now = time.monotonic()
            if now - scan_checked > 1.5:
                scan_checked = now
                has_pad, has_kbd = hub.scan_devices()
                if (has_pad or has_kbd) and not self.remapped:
                    self._apply_linux_remap(has_kbd)
                elif not has_pad and not has_kbd and self.remapped and not self.game_is_running():
                    self.restore()
                    self.status = "Turbo A waiting for controller"

            if not self.remapped:
                if a_down:
                    hub.send_evkey(self._linux_ev, False)
                    a_down = False
                if plus_down and self._linux_plus_ev:
                    hub.send_evkey(self._linux_plus_ev, False)
                    plus_down = False
                time.sleep(0.1)
                continue

            if now - front_checked > 0.25:
                front, front_checked = self._linux_game_active(), now

            hub.poll_events()
            player_keys = self.player["key_a"]
            a = front and (hub.pad_held(self.player["pad_a"]) or hub.key_held(player_keys))
            stick = front and (hub.stick_moved() or hub.key_held(move_keys))
            x = front and (hub.pad_held(self.binds["pad_x"]) or hub.key_held(self.binds["key_x"]))
            y = front and (hub.pad_held(self.binds["pad_y"]) or hub.key_held(self.binds["key_y"]))

            event = self.gate.open(now) if a or skip.needs_event(x, now) else False
            want_a = turbo.step(a, stick, now, event, enabled=self.enabled)
            want_plus = bool(self._linux_plus_ev) and skip.step(x, a or y, event, now, y=y)

            if want_a != a_down:
                hub.send_evkey(self._linux_ev, want_a)
                a_down = want_a
                self.presses += int(want_a)
            if want_plus != plus_down:
                hub.send_evkey(self._linux_plus_ev, want_plus)
                plus_down = want_plus

            while skip.finished:
                record = skip.finished.pop(0)
                if record["events"] != {False}:
                    self._log(describe_skip(record))
            while turbo.finished:
                hold = turbo.finished.pop(0)
                if hold["end"] - hold["start"] >= HOLD_DELAY_S:
                    self._log(describe_hold(hold))
            time.sleep(self.poll)
    finally:
        if a_down:
            hub.send_evkey(self._linux_ev, False)
        if plus_down:
            hub.send_evkey(self._linux_plus_ev, False)
        hub.close()


TurboA._start_linux = _turbo_start_linux
TurboA._apply_linux_remap = _turbo_apply_linux_remap
TurboA._linux_game_active = _turbo_linux_game_active
TurboA._run_linux = _turbo_run_linux
