"""Longshot 4.0.0 `HOS_CONTROL` NDJSON protocol-1 client & Companion Mod bridge helpers.

Implements the official Longshot 4.0.0 control bridge contract (`host/control.c`,
`docs/dev/reference/control-bridge.md`):

- Local transport ONLY (never TCP):
  - POSIX `AF_UNIX` stream sockets (`<= 104` byte path check + `0700` private dir helper).
  - Windows named pipes (`\\\\.\\pipe\\<name>` with `ERROR_PIPE_BUSY == 231` retry and
    `PeekNamedPipe` non-blocking read polling so writes never deadlock).
- Multiplexed NDJSON framing:
  - Matches command replies by `"id"` (preserving out-of-order replies in a pending table).
  - Buffers asynchronous subscription events (`"event": "game" | "map" | "state" | "log" | "present"`)
    on the same connection without dropping frames.
- Guest memory operations (`HOS_CONTROL_MEM=ro|rw`):
  - Normalizes host-shifted addresses (`>= 0x100000000000`) to guest virtual addresses
    (since `host/control.c` adds `hos_guest_base()` internally) and encodes addresses as
    `"0x<hex>"` strings so 64-bit pointers past `2^53` never lose precision in JSON numbers.
  - Automatically chunks reads (`<= 512 KiB`) and writes (`<= 32 KiB`) under `CTL_MEM_CAP`
    (`1 MiB`) and `CTL_LINE_MAX` (`64 KiB`).
  - Normalizes `mem_read_many`'s 1-range flat reply quirk (`control.c:1941`).
- ImpShot Companion Mod (`impshot/companion`) helpers:
  - Atomic `src/bridge_state.json` writer + `option_set("impshot_bridge_seq", int(seq))`.
  - `[IMPSHOT_EVENT]` JSON log parser.
"""
from __future__ import annotations

import base64
from collections import deque
import contextlib
import errno
import json
import os
from pathlib import Path
import select
import socket
import tempfile
import threading
import time
from typing import Any, Callable, Deque, Dict, List, Mapping, Optional, Sequence, Tuple

HOST_BASE = 0x100000000000
CTL_MEM_CAP = 1 << 20              # 1 MiB hard cap in host/control.c
CTL_MEM_RANGES = 64                # max ranges per mem_read_many in host/control.c
MAX_SINGLE_MEM_READ = 512 * 1024   # 512 KiB per chunk (comfortably below 1 MiB & output buffer)
MAX_SINGLE_MEM_WRITE = 32 * 1024   # 32 KiB raw (~44 KiB base64, comfortably below 64 KiB CTL_LINE_MAX)
UNIX_SUN_PATH_LIMIT = 104          # safe margin below 108-byte sockaddr_un.sun_path
IMPSHOT_EVENT_PREFIX = "[IMPSHOT_EVENT]"


class HosControlError(RuntimeError):
    """Raised when `HOS_CONTROL` is unreachable, times out, or returns `ok: false`."""

    def __init__(self, message: str, *, code: str = "control_error", frame: Optional[int] = None) -> None:
        super().__init__(message)
        self.code = code
        self.frame = frame


def resolve_hos_control_endpoint(explicit: Optional[str | Path] = None) -> str:
    """Resolve the active `HOS_CONTROL` socket or named-pipe endpoint, or `''` if unset."""
    if explicit is not None and str(explicit).strip():
        raw = str(explicit).strip()
    else:
        raw = (os.environ.get("IMPSHOT_HOS_CONTROL") or os.environ.get("HOS_CONTROL") or "").strip()
        if not raw:
            for env_prof in ("IMPSHOT_PROFILE_DIR", "LONGSHOT_PROFILE"):
                pdir = (os.environ.get(env_prof) or "").strip()
                if pdir:
                    marker = Path(pdir) / ".impshot_hos_control"
                    try:
                        if marker.is_file():
                            cand = marker.read_text(encoding="utf-8", errors="replace").strip()
                            if cand:
                                raw = cand
                                break
                    except OSError:
                        pass
    if not raw:
        return ""
    if os.name == "nt" and not raw.startswith("\\\\.\\pipe\\") and "\\" not in raw and "/" not in raw:
        return f"\\\\.\\pipe\\{raw}"
    return raw


def ensure_private_control_dir(subname: str = "impshot") -> Path:
    """Create and return a mode-`0700` private runtime directory suitable for `AF_UNIX` control sockets."""
    candidates: List[Path] = []
    xdg_rt = (os.environ.get("XDG_RUNTIME_DIR") or "").strip()
    if xdg_rt:
        candidates.append(Path(xdg_rt) / subname)
    candidates.append(Path.home() / ".cache" / subname / "run")
    uid_suffix = str(os.getuid()) if hasattr(os, "getuid") else str(os.getpid())
    candidates.append(Path(tempfile.gettempdir()) / f"{subname}-{uid_suffix}")

    for cand in candidates:
        test_sock = str(cand / "ctl-999999.sock")
        if os.name != "nt" and len(test_sock.encode("utf-8")) > UNIX_SUN_PATH_LIMIT:
            continue
        try:
            cand.mkdir(parents=True, exist_ok=True)
            if os.name != "nt":
                os.chmod(cand, 0o700)
            return cand
        except OSError:
            continue
    fallback = Path(tempfile.gettempdir()) / f"imp-{uid_suffix}"
    fallback.mkdir(parents=True, exist_ok=True)
    if os.name != "nt":
        with contextlib.suppress(OSError):
            os.chmod(fallback, 0o700)
    return fallback


def normalize_guest_addr(addr: int) -> int:
    """Convert either a guest VA or a `HOST_BASE`-shifted host VA into a pure guest VA."""
    val = int(addr)
    if val < 0:
        raise ValueError(f"Negative guest address: {addr!r}")
    if val >= HOST_BASE:
        val -= HOST_BASE
    return val


def format_guest_addr(addr: int) -> str:
    """Encode a 64-bit guest VA as `'0x<hex>'` so JSON `double` parsing never loses low bits."""
    return f"0x{normalize_guest_addr(addr):x}"


_PATH_FIELD_KEYS = frozenset((
    "save_root",
    "save_dir",
    "save_path",
    "save_file",
    "saves_dir",
    "profile_dir",
    "profile_root",
    "mod_dir",
    "mods_dir",
    "romfs_dir",
    "path",
    "file",
    "dir",
    "cwd",
))


def normalize_hos_path(value: Any) -> Any:
    """Normalize Longshot's Win32-style backslash path separators (``\\`` -> ``/``)."""
    if not isinstance(value, str) or "\\" not in value:
        return value
    if value.startswith("\\\\.\\pipe\\"):
        return value
    return value.replace("\\", "/")


def _normalize_reply_paths(obj: Any) -> Any:
    if isinstance(obj, dict):
        for k, v in list(obj.items()):
            if isinstance(v, str):
                if k in _PATH_FIELD_KEYS or k.endswith(("_path", "_dir", "_root", "_file")):
                    obj[k] = normalize_hos_path(v)
            elif isinstance(v, (dict, list)):
                _normalize_reply_paths(v)
    elif isinstance(obj, list):
        for item in obj:
            if isinstance(item, (dict, list)):
                _normalize_reply_paths(item)
    return obj


def parse_companion_log_event(line: str) -> Optional[Dict[str, Any]]:
    """Extract the JSON payload from an `[IMPSHOT_EVENT] {...}` companion mod log line."""
    if not line or IMPSHOT_EVENT_PREFIX not in line:
        return None
    idx = line.find(IMPSHOT_EVENT_PREFIX)
    payload_txt = line[idx + len(IMPSHOT_EVENT_PREFIX) :].strip()
    if not payload_txt.startswith("{"):
        return None
    try:
        parsed = json.loads(payload_txt)
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Platform Transports (AF_UNIX socket & Win32 Named Pipe)
# ---------------------------------------------------------------------------

class _UnixSocketTransport:
    def __init__(self, path: str, connect_timeout: float = 1.5) -> None:
        encoded = path.encode("utf-8")
        if len(encoded) > 107:
            raise HosControlError(
                f"Unix control socket path exceeds 107 bytes ({len(encoded)} B): {path}",
                code="path_too_long",
            )
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(max(0.05, float(connect_timeout)))
        try:
            sock.connect(path)
            sock.setblocking(False)
        except OSError as exc:
            sock.close()
            raise HosControlError(f"Cannot connect to HOS_CONTROL socket {path}: {exc}", code="connect_failed") from exc
        self._sock: Optional[socket.socket] = sock

    @property
    def is_open(self) -> bool:
        return self._sock is not None

    @staticmethod
    def _wait_ready(sock: socket.socket, *, want_write: bool, timeout: float) -> bool:
        wait = max(0.0, float(timeout))
        if hasattr(select, "poll"):
            poller = select.poll()
            poller.register(sock.fileno(), select.POLLOUT if want_write else select.POLLIN)
            return bool(poller.poll(int(wait * 1000)))
        rlist, wlist = ([], [sock]) if want_write else ([sock], [])
        r, w, _ = select.select(rlist, wlist, [], wait)
        return bool(w if want_write else r)

    def send_all(self, data: bytes, timeout: float) -> None:
        if self._sock is None:
            raise HosControlError("HOS_CONTROL socket is closed", code="closed")
        deadline = time.monotonic() + max(0.05, float(timeout))
        view = memoryview(data)
        sent = 0
        while sent < len(data):
            rem = deadline - time.monotonic()
            if rem <= 0:
                if sent > 0:
                    self.close()
                raise HosControlError("Timed out writing to HOS_CONTROL socket", code="timeout")
            if not self._wait_ready(self._sock, want_write=True, timeout=min(0.25, rem)):
                continue
            try:
                n = self._sock.send(view[sent:])
            except BlockingIOError:
                continue
            except OSError as exc:
                self.close()
                raise HosControlError(f"HOS_CONTROL socket write failed: {exc}", code="io_error") from exc
            if n <= 0:
                self.close()
                raise HosControlError("HOS_CONTROL socket closed during write", code="eof")
            sent += n

    def recv_some(self, timeout: float) -> bytes:
        if self._sock is None:
            raise HosControlError("HOS_CONTROL socket is closed", code="closed")
        if not self._wait_ready(self._sock, want_write=False, timeout=timeout):
            return b""
        try:
            chunk = self._sock.recv(65536)
        except BlockingIOError:
            return b""
        except OSError as exc:
            if exc.errno in (errno.EAGAIN, errno.EWOULDBLOCK, errno.EINTR):
                return b""
            self.close()
            raise HosControlError(f"HOS_CONTROL socket read failed: {exc}", code="io_error") from exc
        if chunk == b"":
            self.close()
            raise HosControlError("HOS_CONTROL socket closed by peer", code="eof")
        return chunk

    def close(self) -> None:
        sock, self._sock = self._sock, None
        if sock is not None:
            with contextlib.suppress(OSError):
                sock.close()


class _WinNamedPipeTransport:
    ERROR_PIPE_BUSY = 231
    GENERIC_READ = 0x80000000
    GENERIC_WRITE = 0x40000000
    OPEN_EXISTING = 3
    INVALID_HANDLE_VALUE = -1

    def __init__(self, pipe_path: str, connect_timeout: float = 1.5) -> None:
        import ctypes
        from ctypes import wintypes

        self._ctypes = ctypes
        self._wt = wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateFileW.argtypes = [
            wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
            wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
        ]
        k32.CreateFileW.restype = wintypes.HANDLE
        k32.WaitNamedPipeW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD]
        k32.WaitNamedPipeW.restype = wintypes.BOOL
        k32.PeekNamedPipe.argtypes = [
            wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD),
        ]
        k32.PeekNamedPipe.restype = wintypes.BOOL
        k32.ReadFile.argtypes = [
            wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p,
        ]
        k32.ReadFile.restype = wintypes.BOOL
        k32.WriteFile.argtypes = [
            wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p,
        ]
        k32.WriteFile.restype = wintypes.BOOL
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        k32.CloseHandle.restype = wintypes.BOOL
        self._k32 = k32
        self._handle = None

        norm_pipe = pipe_path if pipe_path.startswith("\\\\.\\pipe\\") else f"\\\\.\\pipe\\{pipe_path}"
        deadline = time.monotonic() + max(0.05, float(connect_timeout))
        while True:
            h = k32.CreateFileW(
                norm_pipe,
                self.GENERIC_READ | self.GENERIC_WRITE,
                0,
                None,
                self.OPEN_EXISTING,
                0,
                None,
            )
            invalid = h is None or int(ctypes.cast(h, ctypes.c_void_p).value or -1) in (-1, 0xFFFFFFFFFFFFFFFF)
            if not invalid:
                self._handle = h
                return
            err = ctypes.get_last_error()
            if err == self.ERROR_PIPE_BUSY and time.monotonic() < deadline:
                wait_ms = max(10, int((deadline - time.monotonic()) * 1000))
                k32.WaitNamedPipeW(norm_pipe, min(250, wait_ms))
                continue
            raise HosControlError(
                f"Cannot connect to HOS_CONTROL named pipe {norm_pipe} (WinError {err})",
                code="connect_failed",
            )

    def send_all(self, data: bytes, timeout: float) -> None:
        if self._handle is None:
            raise HosControlError("HOS_CONTROL pipe is closed", code="closed")
        ctypes = self._ctypes
        done = self._wt.DWORD(0)
        buf = ctypes.create_string_buffer(data, len(data))
        if not self._k32.WriteFile(self._handle, buf, len(data), ctypes.byref(done), None) or done.value != len(data):
            err = ctypes.get_last_error()
            self.close()
            raise HosControlError(f"HOS_CONTROL pipe write failed (WinError {err})", code="io_error")

    def recv_some(self, timeout: float) -> bytes:
        if self._handle is None:
            raise HosControlError("HOS_CONTROL pipe is closed", code="closed")
        ctypes = self._ctypes
        avail = self._wt.DWORD(0)
        deadline = time.monotonic() + max(0.0, float(timeout))
        while True:
            if not self._k32.PeekNamedPipe(self._handle, None, 0, None, ctypes.byref(avail), None):
                err = ctypes.get_last_error()
                self.close()
                raise HosControlError(f"HOS_CONTROL pipe closed (WinError {err})", code="eof")
            if avail.value > 0:
                to_read = min(65536, int(avail.value))
                buf = ctypes.create_string_buffer(to_read)
                got = self._wt.DWORD(0)
                if not self._k32.ReadFile(self._handle, buf, to_read, ctypes.byref(got), None):
                    err = ctypes.get_last_error()
                    self.close()
                    raise HosControlError(f"HOS_CONTROL pipe read failed (WinError {err})", code="io_error")
                return buf.raw[: got.value]
            if time.monotonic() >= deadline:
                return b""
            time.sleep(0.004)

    @property
    def is_open(self) -> bool:
        return self._handle is not None

    def close(self) -> None:
        h, self._handle = self._handle, None
        if h is not None:
            with contextlib.suppress(Exception):
                self._k32.CloseHandle(h)


# ---------------------------------------------------------------------------
# High-Level Protocol-1 `HosControlClient`
# ---------------------------------------------------------------------------

class HosControlClient:
    """Thread-safe NDJSON client for Longshot 4.0.0's `HOS_CONTROL` bridge."""

    def __init__(
        self,
        endpoint: Optional[str | Path] = None,
        *,
        connect_timeout: float = 1.5,
        default_timeout: float = 3.0,
        max_buffered_events: int = 4096,
    ) -> None:
        self._explicit_endpoint = str(endpoint).strip() if endpoint is not None else None
        self.connect_timeout = float(connect_timeout)
        self.default_timeout = float(default_timeout)
        self._lock = threading.RLock()
        self._transport: Optional[_UnixSocketTransport | _WinNamedPipeTransport] = None
        self._connected_endpoint: str = ""
        self._rx_buf = bytearray()
        self._next_id = 1
        self._active_req_ids: set[Any] = set()
        self._pending_replies: Dict[Any, Dict[str, Any]] = {}
        self._events: Deque[Dict[str, Any]] = deque(maxlen=max_buffered_events)
        self._companion_events: Deque[Dict[str, Any]] = deque(maxlen=max_buffered_events)
        self._listeners: List[Callable[[Dict[str, Any]], None]] = []

    @property
    def endpoint(self) -> str:
        return resolve_hos_control_endpoint(self._explicit_endpoint)

    @property
    def is_connected(self) -> bool:
        tr = self._transport
        return bool(tr is not None and getattr(tr, "is_open", True))

    def add_event_listener(self, callback: Callable[[Dict[str, Any]], None]) -> None:
        with self._lock:
            if callback not in self._listeners:
                self._listeners.append(callback)

    def connect(self) -> None:
        with self._lock:
            ep = self.endpoint
            if not ep:
                raise HosControlError("HOS_CONTROL is not set", code="not_configured")
            if self.is_connected and self._connected_endpoint == ep:
                return
            self.close()
            if os.name == "nt" and ep.startswith("\\\\.\\pipe\\"):
                self._transport = _WinNamedPipeTransport(ep, connect_timeout=self.connect_timeout)
            else:
                self._transport = _UnixSocketTransport(ep, connect_timeout=self.connect_timeout)
            self._connected_endpoint = ep

    def close(self) -> None:
        with self._lock:
            tr, self._transport = self._transport, None
            self._connected_endpoint = ""
            self._rx_buf.clear()
            self._active_req_ids.clear()
            self._pending_replies.clear()
            if tr is not None:
                tr.close()

    def __enter__(self) -> "HosControlClient":
        self.connect()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def _ingest_line(self, raw_line: bytes, dispatched: Optional[List[Dict[str, Any]]] = None) -> None:
        line_str = raw_line.decode("utf-8", errors="replace").strip()
        if not line_str:
            return
        try:
            msg = json.loads(line_str)
        except json.JSONDecodeError:
            return
        if not isinstance(msg, dict):
            return
        _normalize_reply_paths(msg)
        if "event" in msg and "ok" not in msg:
            if msg.get("event") == "log":
                log_txt = str(msg.get("line") or msg.get("text") or msg.get("message") or "")
                imp_ev = parse_companion_log_event(log_txt)
                if imp_ev is not None:
                    msg["impshot_event"] = imp_ev
                    self._companion_events.append(imp_ev)
            self._events.append(msg)
            if dispatched is not None:
                dispatched.append(msg)
            else:
                for cb in list(self._listeners):
                    with contextlib.suppress(Exception):
                        cb(msg)
            return
        if "id" in msg and msg["id"] in self._active_req_ids:
            self._pending_replies[msg["id"]] = msg

    def _dispatch_events(self, events: List[Dict[str, Any]], listeners: List[Callable[[Dict[str, Any]], None]]) -> None:
        for msg in events:
            for cb in listeners:
                with contextlib.suppress(Exception):
                    cb(msg)

    def _pump_once(self, wait_timeout: float, dispatched: Optional[List[Dict[str, Any]]] = None) -> None:
        if not self.is_connected or self._transport is None:
            self.close()
            raise HosControlError("HOS_CONTROL is not connected", code="closed")
        try:
            chunk = self._transport.recv_some(wait_timeout)
        except HosControlError as exc:
            if exc.code in ("closed", "eof", "io_error"):
                self.close()
            raise
        if not chunk:
            return
        self._rx_buf.extend(chunk)
        while True:
            nl = self._rx_buf.find(b"\n")
            if nl < 0:
                break
            raw_line = bytes(self._rx_buf[:nl])
            del self._rx_buf[: nl + 1]
            self._ingest_line(raw_line, dispatched=dispatched)

    def request(self, cmd: str, *, timeout: Optional[float] = None, **params: Any) -> Dict[str, Any]:
        """Send one NDJSON command and return its matching reply dict (raising `HosControlError` on `ok: false`)."""
        eff_timeout = float(self.default_timeout if timeout is None else timeout)
        dispatched: List[Dict[str, Any]] = []
        listeners: List[Callable[[Dict[str, Any]], None]] = []
        try:
            with self._lock:
                self.connect()
                assert self._transport is not None
                req_id = self._next_id
                self._next_id += 1
                self._active_req_ids.add(req_id)
                try:
                    payload: Dict[str, Any] = {"id": req_id, "cmd": cmd}
                    for k, v in params.items():
                        if v is not None:
                            payload[k] = v
                    wire = (json.dumps(payload, separators=(",", ":"), ensure_ascii=False) + "\n").encode("utf-8")
                    try:
                        self._transport.send_all(wire, eff_timeout)
                    except HosControlError as exc:
                        if exc.code in ("closed", "eof", "io_error", "timeout"):
                            self.close()
                        raise

                    deadline = time.monotonic() + max(0.05, eff_timeout)
                    while req_id not in self._pending_replies:
                        rem = deadline - time.monotonic()
                        if rem <= 0:
                            raise HosControlError(f"Timed out waiting for HOS_CONTROL '{cmd}' reply", code="timeout")
                        self._pump_once(min(0.1, rem), dispatched=dispatched)

                    reply = self._pending_replies.pop(req_id)
                finally:
                    self._active_req_ids.discard(req_id)
                    self._pending_replies.pop(req_id, None)
                    listeners = list(self._listeners)
            if dispatched and listeners:
                self._dispatch_events(dispatched, listeners)
            if not reply.get("ok", False):
                err_code = str(reply.get("error") or "command_failed")
                err_msg = str(reply.get("message") or f"{cmd} failed ({err_code})")
                raise HosControlError(err_msg, code=err_code, frame=reply.get("frame"))
            return reply
        finally:
            if dispatched and listeners:
                pass

    def poll_events(self, *, wait: float = 0.0, max_events: Optional[int] = None) -> List[Dict[str, Any]]:
        """Drain buffered subscription events (pumping the socket briefly if connected)."""
        dispatched: List[Dict[str, Any]] = []
        with self._lock:
            if self.is_connected:
                with contextlib.suppress(HosControlError):
                    self._pump_once(max(0.0, float(wait)), dispatched=dispatched)
            listeners = list(self._listeners)
            out: List[Dict[str, Any]] = []
            limit = len(self._events) if max_events is None else max(0, int(max_events))
            while self._events and len(out) < limit:
                out.append(self._events.popleft())
        if dispatched and listeners:
            self._dispatch_events(dispatched, listeners)
        return out

    def pop_companion_events(self) -> List[Dict[str, Any]]:
        """Drain parsed `[IMPSHOT_EVENT]` dicts emitted by the `impshot/companion` mod."""
        dispatched: List[Dict[str, Any]] = []
        with self._lock:
            if self.is_connected:
                with contextlib.suppress(HosControlError):
                    self._pump_once(0.0, dispatched=dispatched)
            listeners = list(self._listeners)
            out = list(self._companion_events)
            self._companion_events.clear()
        if dispatched and listeners:
            self._dispatch_events(dispatched, listeners)
        return out

    # --- High-level commands ---

    def status(self, *, timeout: Optional[float] = None) -> Dict[str, Any]:
        return self.request("status", timeout=timeout)

    def subscribe(
        self,
        *,
        events: Sequence[str] = ("game", "map", "state", "log"),
        every: int = 15,
        flags: Sequence[Any] = (),
        changes: bool = True,
        log_filter: Optional[str] = None,
        timeout: Optional[float] = None,
    ) -> Dict[str, Any]:
        params: Dict[str, Any] = {
            "events": list(events),
            "every": max(1, int(every)),
            "changes": bool(changes),
        }
        if flags:
            params["flags"] = list(flags)
        if log_filter is not None:
            params["log"] = str(log_filter)
        return self.request("subscribe", timeout=timeout, **params)

    def unsubscribe(self, *, timeout: Optional[float] = None) -> Dict[str, Any]:
        return self.request("unsubscribe", timeout=timeout)

    def option_get(self, name: Optional[str] = None, *, timeout: Optional[float] = None) -> Dict[str, Any]:
        return self.request("option_get", timeout=timeout, name=name)

    def option_set(self, name: str, value: int | bool, *, timeout: Optional[float] = None) -> Dict[str, Any]:
        if isinstance(value, bool):
            wire_val: int | bool = value
        else:
            wire_val = int(value)
        return self.request("option_set", timeout=timeout, name=str(name), value=wire_val)

    @staticmethod
    def _decode_mem_blob(raw_data: Any, fmt: str) -> bytes:
        s = str(raw_data or "")
        if fmt == "base64":
            return base64.b64decode(s)
        return bytes.fromhex(s)

    def mem_read(
        self,
        addr: int,
        size: int,
        *,
        fmt: str = "base64",
        timeout: Optional[float] = None,
    ) -> bytes:
        """Read `size` bytes at `addr` (guest VA or `HOST_BASE + guest`), chunking past `MAX_SINGLE_MEM_READ`."""
        total = int(size)
        if total <= 0:
            return b""
        guest_start = normalize_guest_addr(addr)
        if total <= MAX_SINGLE_MEM_READ:
            reply = self.request(
                "mem_read",
                timeout=timeout,
                addr=format_guest_addr(guest_start),
                size=total,
                format=fmt,
            )
            rep_fmt = str(reply.get("format") or fmt)
            data = self._decode_mem_blob(reply.get("data", ""), rep_fmt)
            if len(data) != total:
                raise HosControlError(
                    f"Short mem_read at {guest_start:#x}: expected {total} B, got {len(data)} B",
                    code="short_read",
                )
            return data

        parts: List[bytes] = []
        offset = 0
        while offset < total:
            step = min(MAX_SINGLE_MEM_READ, total - offset)
            parts.append(self.mem_read(guest_start + offset, step, fmt=fmt, timeout=timeout))
            offset += step
        return b"".join(parts)

    def mem_read_many(
        self,
        ranges: Sequence[Tuple[int, int]],
        *,
        fmt: str = "base64",
        timeout: Optional[float] = None,
    ) -> List[bytes]:
        """Batch-read `(addr, size)` ranges in one game-frame snapshot, normalizing `control.c`'s 1-range flat reply."""
        if not ranges:
            return []

        # Split oversized ranges or batches exceeding CTL_MEM_RANGES (64) or CTL_MEM_CAP (1 MiB).
        needs_split = len(ranges) > CTL_MEM_RANGES or sum(max(0, int(sz)) for _, sz in ranges) > MAX_SINGLE_MEM_READ
        if any(int(sz) <= 0 or int(sz) > MAX_SINGLE_MEM_READ for _, sz in ranges):
            needs_split = True
        if needs_split:
            return [self.mem_read(a, sz, fmt=fmt, timeout=timeout) for a, sz in ranges]

        wire_ranges = [
            {"addr": format_guest_addr(a), "size": int(sz)}
            for a, sz in ranges
        ]
        reply = self.request("mem_read_many", timeout=timeout, ranges=wire_ranges, format=fmt)
        rep_fmt = str(reply.get("format") or fmt)

        # Normalize `host/control.c:1941`: when `nranges == 1`, reply omits `"ranges"` and emits flat `addr`/`size`/`data`!
        raw_ranges = reply.get("ranges")
        if raw_ranges is None:
            raw_ranges = [
                {
                    "addr": reply.get("addr"),
                    "size": reply.get("size"),
                    "data": reply.get("data", ""),
                }
            ]

        if not isinstance(raw_ranges, list) or len(raw_ranges) != len(ranges):
            raise HosControlError(
                f"Unexpected mem_read_many reply shape (expected {len(ranges)} range(s))",
                code="protocol_error",
            )
        blobs: List[bytes] = []
        for idx, item in enumerate(raw_ranges):
            exp_sz = int(ranges[idx][1])
            blob = self._decode_mem_blob((item or {}).get("data", ""), rep_fmt)
            if len(blob) != exp_sz:
                raise HosControlError(
                    f"Short mem_read_many[{idx}]: expected {exp_sz} B, got {len(blob)} B",
                    code="short_read",
                )
            blobs.append(blob)
        return blobs

    def mem_write(
        self,
        addr: int,
        data: bytes | bytearray | memoryview,
        *,
        fmt: str = "base64",
        timeout: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Write `data` to guest memory at `addr` (triggers Longshot's soft GPU write-watch)."""
        raw = bytes(data)
        if not raw:
            raise ValueError("mem_write requires at least 1 byte")
        guest_start = normalize_guest_addr(addr)
        last_reply: Dict[str, Any] = {}
        offset = 0
        while offset < len(raw):
            chunk = raw[offset : offset + MAX_SINGLE_MEM_WRITE]
            kw: Dict[str, Any] = {"addr": format_guest_addr(guest_start + offset)}
            if fmt == "hex":
                kw["hex"] = chunk.hex()
            else:
                kw["base64"] = base64.b64encode(chunk).decode("ascii")
            last_reply = self.request("mem_write", timeout=timeout, **kw)
            offset += len(chunk)
        return last_reply


def write_companion_bridge_state(
    profile_dir: Path | str,
    state_payload: Mapping[str, Any],
    *,
    client: Optional[HosControlClient] = None,
    mod_folder: str = "impshot-companion",
) -> Tuple[Path, int]:
    """Atomically write `<profile>/mods/<mod_folder>/src/bridge_state.json` and notify `impshot_bridge_seq`."""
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

    if client is not None:
        with contextlib.suppress(HosControlError):
            client.option_set("impshot_bridge_seq", seq)
    return target, seq

