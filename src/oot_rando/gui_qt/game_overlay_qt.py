# Native PySide6 translucent in-game live item & check tracking HUD for Linux (Wayland/X11) and Windows.
import ctypes
import json
import math
import os
from pathlib import Path, PureWindowsPath
import re
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any, Dict, List, Optional, Tuple
import weakref

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontMetricsF,
    QImage,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
)
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from oot_rando.gui.party_save_card import _icon_search_dirs
from oot_rando.gui_qt.state import QtAppState
from oot_rando.gui_qt.theme_qt import FontsQt
from oot_rando.paths import state_dir
from oot_rando.tracker import game_overlay, live_memory


def _resolve_theme_colors(state: Any) -> Tuple[QColor, QColor, QColor, QColor]:
    def _qc(attr: str, fallback: str) -> QColor:
        raw = getattr(state, attr, None) if state is not None else None
        c = QColor(str(raw).strip()) if raw else QColor(fallback)
        return c if c.isValid() else QColor(fallback)

    return (
        _qc("hud_theme_bg_color", "#11161d"),
        _qc("hud_theme_border_color", "#2b3748"),
        _qc("hud_theme_accent_color", "#4fd1c5"),
        _qc("hud_theme_text_color", "#f3f6fa"),
    )


def _blend_tile_fill(tb: QColor, tbd: QColor, alpha: int) -> QColor:
    r = min(255, int(round(tb.red() * 0.80 + tbd.red() * 0.20)))
    g = min(255, int(round(tb.green() * 0.80 + tbd.green() * 0.20)))
    b = min(255, int(round(tb.blue() * 0.80 + tbd.blue() * 0.20)))
    return QColor(r, g, b, alpha)


_GAME_RECT_CACHE: List[Any] = [0.0, None, None]
_GAME_WIN32_SCREEN: List[Any] = [None]
_WIN32_SINGLETON: List[Any] = [None]
_KWIN_BRIDGE: List[Any] = [None]
_KWIN_WATCHDOG_TS: List[float] = [0.0]
_LIVE_HUDS: "weakref.WeakSet" = weakref.WeakSet()
_BOUNDS_SYNC_PENDING: List[bool] = [False]

_GAME_PID_CACHE_TTL_S = 1.0
_HUD_MOTION_QUIET_S = 0.4
_GAME_PID_CACHE: Dict[str, Any] = {"t": float("-inf"), "pids": set(), "sig": None}
_HUD_MOTION: Dict[str, Any] = {"t": float("-inf"), "rect": None}


def _hud_window_in_motion() -> bool:
    return (time.monotonic() - _HUD_MOTION["t"]) < _HUD_MOTION_QUIET_S


def _set_win32_noactivate(widget: Any, noactivate: bool) -> None:
    """Toggle Win32 ``WS_EX_NOACTIVATE`` on a top-level Qt HUD window so clicks don't steal game focus."""
    if os.name != "nt" or widget is None:
        return
    try:
        from ctypes import wintypes

        hwnd = int(widget.winId())
        if not hwnd:
            return
        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        gwl_exstyle = -20
        ws_ex_noactivate = 0x08000000
        get_long = getattr(user32, "GetWindowLongPtrW", None) or user32.GetWindowLongW
        set_long = getattr(user32, "SetWindowLongPtrW", None) or user32.SetWindowLongW
        if hasattr(get_long, "argtypes"):
            get_long.argtypes = [wintypes.HWND, ctypes.c_int]
            get_long.restype = ctypes.c_ssize_t
        if hasattr(set_long, "argtypes"):
            set_long.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
            set_long.restype = ctypes.c_ssize_t
        cur = int(get_long(wintypes.HWND(hwnd), gwl_exstyle))
        want = (cur | ws_ex_noactivate) if noactivate else (cur & ~ws_ex_noactivate)
        if cur != want:
            set_long(wintypes.HWND(hwnd), gwl_exstyle, want)
    except Exception:
        pass


def win32_physical_rect_to_qt_logical(
    hwnd: int,
    physical_rect: Tuple[int, int, int, int],
    screens: Optional[list] = None,
) -> Tuple[Any, Tuple[int, int, int, int]]:
    """Convert a Win32 physical pixel rect ``(gx, gy, gw, gh)`` to ``(QScreen, logical_rect)``."""
    gx, gy, gw, gh = (
        int(physical_rect[0]),
        int(physical_rect[1]),
        int(physical_rect[2]),
        int(physical_rect[3]),
    )
    if screens is None:
        try:
            from PySide6.QtGui import QGuiApplication

            app = QGuiApplication.instance()
            screens = list(QGuiApplication.screens()) if app is not None else []
        except Exception:
            screens = []
    else:
        screens = list(screens)

    if os.name != "nt":
        scr_fb = _screen_for_rect((gx, gy, gw, gh), screens) if screens else None
        if scr_fb is None and screens:
            scr_fb = screens[0]
        return (scr_fb, (gx, gy, max(1, gw), max(1, gh)))

    rc_left: Optional[int] = None
    rc_top: Optional[int] = None
    rc_w: int = 0
    rc_h: int = 0
    sz_device = ""

    try:
        from ctypes import wintypes

        class _MONITORINFOEXW(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.DWORD),
                ("rcMonitor", wintypes.RECT),
                ("rcWork", wintypes.RECT),
                ("dwFlags", wintypes.DWORD),
                ("szDevice", ctypes.c_wchar * 32),
            ]

        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        mon_from_win = user32.MonitorFromWindow
        if hasattr(mon_from_win, "argtypes"):
            mon_from_win.argtypes = [wintypes.HWND, wintypes.DWORD]
            mon_from_win.restype = wintypes.HMONITOR

        mon_from_pt = user32.MonitorFromPoint
        if hasattr(mon_from_pt, "argtypes"):
            mon_from_pt.argtypes = [wintypes.POINT, wintypes.DWORD]
            mon_from_pt.restype = wintypes.HMONITOR

        get_mon_info = user32.GetMonitorInfoW
        if hasattr(get_mon_info, "argtypes"):
            get_mon_info.argtypes = [wintypes.HMONITOR, ctypes.c_void_p]
            get_mon_info.restype = wintypes.BOOL

        monitor_default_nearest = 2
        hmon = mon_from_win(wintypes.HWND(int(hwnd)), monitor_default_nearest) if hwnd else None
        if not hmon:
            pt = wintypes.POINT(gx + gw // 2, gy + gh // 2)
            hmon = mon_from_pt(pt, monitor_default_nearest)
        if hmon:
            mi = _MONITORINFOEXW()
            mi.cbSize = ctypes.sizeof(_MONITORINFOEXW)
            if get_mon_info(wintypes.HMONITOR(hmon), ctypes.byref(mi)):
                rc_left = int(mi.rcMonitor.left)
                rc_top = int(mi.rcMonitor.top)
                rc_w = int(mi.rcMonitor.right - mi.rcMonitor.left)
                rc_h = int(mi.rcMonitor.bottom - mi.rcMonitor.top)
                sz_device = str(mi.szDevice or "").strip()
    except Exception:
        pass

    matched_scr = None
    if screens:
        if sz_device:
            for scr in screens:
                try:
                    if scr.name() == sz_device:
                        matched_scr = scr
                        break
                except Exception:
                    continue
            if matched_scr is None:
                dev_low = sz_device.lower()
                for scr in screens:
                    try:
                        if str(scr.name() or "").strip().lower() == dev_low:
                            matched_scr = scr
                            break
                    except Exception:
                        continue

        if matched_scr is None and rc_left is not None and rc_top is not None and rc_w > 0 and rc_h > 0:
            best_dist = float("inf")
            mon_cx = rc_left + rc_w * 0.5
            mon_cy = rc_top + rc_h * 0.5
            for scr in screens:
                try:
                    sg = scr.geometry()
                    dpr_c = max(float(scr.devicePixelRatio()), 1.0)
                    pw = round(sg.width() * dpr_c)
                    ph = round(sg.height() * dpr_c)
                    if abs(sg.x() - rc_left) <= 4 and abs(sg.y() - rc_top) <= 4 and abs(pw - rc_w) <= 8 and abs(ph - rc_h) <= 8:
                        matched_scr = scr
                        break
                    scx = sg.x() + pw * 0.5
                    scy = sg.y() + ph * 0.5
                    dist = math.hypot(scx - mon_cx, scy - mon_cy) + abs(pw - rc_w) + abs(ph - rc_h)
                    if dist < best_dist:
                        best_dist = dist
                        matched_scr = scr
                except Exception:
                    continue

        if matched_scr is None:
            matched_scr = _screen_for_rect((gx, gy, gw, gh), screens)
        if matched_scr is None:
            try:
                from PySide6.QtGui import QGuiApplication

                matched_scr = QGuiApplication.primaryScreen() or screens[0]
            except Exception:
                matched_scr = screens[0]

    if matched_scr is not None:
        try:
            dpr = max(float(matched_scr.devicePixelRatio()), 1.0)
            sg = matched_scr.geometry()
            mon_left = rc_left if rc_left is not None else int(sg.x())
            mon_top = rc_top if rc_top is not None else int(sg.y())
            lx = int(sg.x()) + round((gx - mon_left) / dpr)
            ly = int(sg.y()) + round((gy - mon_top) / dpr)
            lw = max(1, round(gw / dpr))
            lh = max(1, round(gh / dpr))
            return (matched_scr, (lx, ly, lw, lh))
        except Exception:
            pass

    return (matched_scr, (gx, gy, max(1, gw), max(1, gh)))


_QDBUS_CANDIDATES: Tuple[str, ...] = (
    "qdbus6",
    "qdbus-qt6",
    "/usr/lib/qt6/bin/qdbus",
    "/usr/lib64/qt6/bin/qdbus",
    "/usr/lib/x86_64-linux-gnu/qt6/bin/qdbus",
    "qdbus",
)


def _clean_host_env() -> dict:
    env = os.environ.copy()
    if (
        getattr(sys, "frozen", False)
        or os.environ.get("APPIMAGE")
        or os.environ.get("APPDIR")
        or "LD_LIBRARY_PATH_ORIG" in env
    ):
        for restore_key in ("LD_LIBRARY_PATH", "PATH", "XDG_DATA_DIRS"):
            orig_key = f"{restore_key}_ORIG"
            if orig_key in env:
                orig_val = env.get(orig_key, "")
                if orig_val:
                    env[restore_key] = orig_val
                else:
                    env.pop(restore_key, None)
        if "LD_LIBRARY_PATH_ORIG" not in env:
            mei = getattr(sys, "_MEIPASS", "") or ""
            appdir = os.environ.get("APPDIR", "") or ""
            ld = env.get("LD_LIBRARY_PATH", "")
            if ld:
                kept = [
                    p
                    for p in ld.split(":")
                    if p
                    and not (mei and p.startswith(mei))
                    and not (appdir and p.startswith(appdir))
                    and "/.mount_" not in p
                ]
                if kept:
                    env["LD_LIBRARY_PATH"] = ":".join(kept)
                else:
                    env.pop("LD_LIBRARY_PATH", None)
        if "PATH_ORIG" not in env and os.environ.get("APPDIR"):
            appdir = os.environ.get("APPDIR", "")
            raw_path = env.get("PATH", "")
            if raw_path:
                kept_p = [
                    p
                    for p in raw_path.split(":")
                    if p and not p.startswith(appdir) and "/.mount_" not in p
                ]
                if kept_p:
                    env["PATH"] = ":".join(kept_p)
        for bundled_qt_var in (
            "QT_PLUGIN_PATH",
            "QT_QPA_PLATFORM_PLUGIN_PATH",
            "QML2_IMPORT_PATH",
            "PYTHONHOME",
            "PYTHONPATH",
        ):
            orig_qt = env.get(f"{bundled_qt_var}_ORIG")
            if orig_qt:
                env[bundled_qt_var] = orig_qt
            else:
                env.pop(bundled_qt_var, None)
    return env


def _resolve_qdbus_bin() -> Optional[str]:
    host_path = _clean_host_env().get("PATH")
    for cand in _QDBUS_CANDIDATES:
        if "/" in cand:
            if os.path.isfile(cand) and os.access(cand, os.X_OK):
                return cand
        else:
            hit = shutil.which(cand, path=host_path) or shutil.which(cand)
            if hit:
                return hit
    return None


def _is_wayland() -> bool:
    if os.name == "nt":
        return False
    try:
        from PySide6.QtWidgets import QApplication

        app = QApplication.instance()
        if app is not None:
            return "wayland" in (app.platformName() or "").lower()
    except Exception:
        pass
    qpa = os.environ.get("QT_QPA_PLATFORM", "").strip().lower()
    if qpa:
        return "wayland" in qpa
    return bool(os.environ.get("WAYLAND_DISPLAY"))


def _kwin_scripting(*args: str, timeout: float = 0.6) -> Optional[subprocess.CompletedProcess]:
    qdbus = _resolve_qdbus_bin()
    if not qdbus:
        return None
    try:
        return subprocess.run(
            [qdbus, "org.kde.KWin", "/Scripting", *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            env=_clean_host_env(),
        )
    except Exception:
        return None


def _kick_kwin_tracker_if_silent() -> None:
    tracker = _KWIN_BRIDGE[0]
    if tracker and not tracker.windows and not tracker.active_pid:
        _kwin_scripting("org.kde.kwin.Scripting.start")


def _schedule_kwin_tracker_kick() -> None:
    QTimer.singleShot(1500, _kick_kwin_tracker_if_silent)


def _ensure_kwin_tracker_alive() -> None:
    """Re-attach KWin window tracker if its KWin script was unloaded underneath us."""
    if os.name == "nt" or _hud_window_in_motion():
        return
    now = time.monotonic()
    if now - _KWIN_WATCHDOG_TS[0] < 2.5:
        return
    _KWIN_WATCHDOG_TS[0] = now
    tracker = _KWIN_BRIDGE[0]
    if not tracker:
        return
    res = _kwin_scripting("org.kde.kwin.Scripting.isScriptLoaded", tracker._plugin_name)
    if res is None or res.returncode != 0 or res.stdout.strip().lower() != "false":
        return
    tracker.windows = {}
    tracker.active_pid = 0
    tracker.active_key = ""
    try:
        tracker.cleanup()
    except Exception:
        pass
    try:
        from PySide6.QtDBus import QDBusConnection
        QDBusConnection.sessionBus().unregisterObject("/Tracker")
    except Exception:
        pass
    _KWIN_BRIDGE[0] = None
    _GAME_RECT_CACHE[0] = 0.0
    if _get_kwin_tracker() is not None:
        _schedule_kwin_tracker_kick()


def _schedule_live_huds_clamp() -> None:
    tracker = _KWIN_BRIDGE[0]
    if tracker:
        hit = tracker.find_game_window(set(_GAME_PID_CACHE["pids"]))
        rect = (hit[1]["x"], hit[1]["y"], hit[1]["w"], hit[1]["h"]) if hit else None
        if rect != _HUD_MOTION["rect"]:
            if rect is not None and _HUD_MOTION["rect"] is not None:
                _HUD_MOTION["t"] = time.monotonic()
            _HUD_MOTION["rect"] = rect
    if _BOUNDS_SYNC_PENDING[0]:
        return
    _BOUNDS_SYNC_PENDING[0] = True

    def _run() -> None:
        _BOUNDS_SYNC_PENDING[0] = False
        for hud_inst in list(_LIVE_HUDS):
            try:
                if getattr(hud_inst, "enabled", False):
                    hud_inst._sync_visibility()
                if hud_inst.isVisible():
                    hud_inst._fast_clamp_to_game_window()
            except Exception:
                pass

    QTimer.singleShot(0, _run)


def _get_win32():
    if os.name != "nt":
        return None
    if _WIN32_SINGLETON[0] is None:
        try:
            _WIN32_SINGLETON[0] = game_overlay._Win32()
        except Exception:
            _WIN32_SINGLETON[0] = False
    return _WIN32_SINGLETON[0] or None


def _scan_linux_game_pids() -> set:
    own = os.getpid()
    pids = set()
    try:
        pids.update(int(x) for x in live_memory.linux_game_port_pids(own=own))
    except Exception:
        pass
    try:
        ignore = {own, os.getppid()} if hasattr(os, "getppid") else {own}
        for ep in live_memory.linux_emulator_pids(live_memory.emulator_exes(), own=own):
            if int(ep) not in ignore:
                pids.add(int(ep))
    except Exception:
        pass
    return pids


def _candidate_linux_game_pids() -> set:
    if not sys.platform.startswith("linux"):
        return set()
    now = time.monotonic()
    sig = (
        id(live_memory.linux_game_port_pids),
        id(live_memory.linux_emulator_pids),
        tuple(live_memory.emulator_exes()),
    )
    sig_changed = sig != _GAME_PID_CACHE.get("sig")
    stale = sig_changed or (now - _GAME_PID_CACHE["t"]) >= _GAME_PID_CACHE_TTL_S
    if stale and (sig_changed or not _GAME_PID_CACHE["pids"] or not _hud_window_in_motion()):
        _GAME_PID_CACHE["pids"] = _scan_linux_game_pids()
        _GAME_PID_CACHE["t"] = now
        _GAME_PID_CACHE["sig"] = sig
    return set(_GAME_PID_CACHE["pids"])


class _KWinWaylandTracker:
    """Zero-subprocess KWin 6 D-Bus window geometry & focus tracker for KDE Wayland."""

    def __init__(self) -> None:
        self.available = False
        self.windows: Dict[str, Dict[str, Any]] = {}
        self.active_pid = 0
        self.active_key = ""
        self._last_nonzero_active: Tuple[int, str, float] = (0, "", 0.0)
        self._plugin_name = f"ootr_overlay_tracker_{os.getpid()}"
        self._js_path: Optional[str] = None
        self._receiver: Any = None
        self._setup()

    def _setup(self) -> None:
        if os.name == "nt" or not _is_wayland():
            return
        import atexit
        qdbus_bin = _resolve_qdbus_bin()
        if not qdbus_bin:
            return
        try:
            from PySide6.QtCore import Slot
            from PySide6.QtDBus import QDBusConnection

            bus = QDBusConnection.sessionBus()
            if not bus.isConnected():
                return
            svc_name = f"org.ootr.OverlayPid{os.getpid()}"
            bus.registerService(svc_name)
            outer = self

            class _DBusReceiver(QObject):
                @Slot(str)
                def updateState(self, payload: str) -> None:
                    try:
                        data = json.loads(payload)
                        apid = int(data.get("activePid") or 0)
                        akey = str(data.get("activeKey") or "")
                        outer.active_pid = apid
                        outer.active_key = akey
                        if apid != 0 or akey:
                            outer._last_nonzero_active = (apid, akey, time.monotonic())
                        wins = {}
                        for item in data.get("windows") or []:
                            w = int(round(float(item.get("w") or 0)))
                            h = int(round(float(item.get("h") or 0)))
                            if w < 160 or h < 120:
                                continue
                            k = str(item.get("id") or "")
                            wins[k] = {
                                "pid": int(item.get("pid") or 0),
                                "x": int(round(float(item.get("x") or 0))),
                                "y": int(round(float(item.get("y") or 0))),
                                "w": w,
                                "h": h,
                                "caption": str(item.get("c") or ""),
                                "cls": str(item.get("rc") or ""),
                                "active": bool(item.get("a")),
                            }
                        outer.windows = wins
                        _GAME_RECT_CACHE[0] = 0.0
                        _schedule_live_huds_clamp()
                    except Exception:
                        pass

            self._receiver = _DBusReceiver()
            ExportOpt = getattr(
                QDBusConnection.RegisterOption,
                "ExportAllSlots",
                QDBusConnection.RegisterOption.ExportAllContents,
            )
            if not bus.registerObject("/Tracker", self._receiver, ExportOpt):
                return

            js_template = """
function sendSnapshot() {
    const wins = workspace.windowList ? workspace.windowList() : workspace.clientList();
    const act = workspace.activeWindow;
    const arr = [];
    for (let i = 0; i < wins.length; i++) {
        const w = wins[i];
        if (w.minimized || w.deleted) continue;
        const g = w.clientGeometry ? w.clientGeometry : w.frameGeometry;
        if (!g || g.width < 160 || g.height < 120) continue;
        const cls = String(w.resourceClass || "");
        if (cls === "plasmashell" || cls === "ksmserver" || cls === "krunner") continue;
        arr.push({
            id: String(w.internalId || i),
            pid: Number(w.pid || 0),
            x: Number(g.x || 0),
            y: Number(g.y || 0),
            w: Number(g.width || 0),
            h: Number(g.height || 0),
            c: String(w.caption || ""),
            rc: cls,
            a: (w === act)
        });
    }
    const payload = JSON.stringify({
        activePid: act ? Number(act.pid || 0) : 0,
        activeKey: act ? String(act.internalId || "") : "",
        windows: arr
    });
    callDBus("__SVC_NAME__", "/Tracker", "", "updateState", payload);
}

function hookWindow(w) {
    if (!w) return;
    try {
        let lastStepMs = 0;
        function onStep() {
            const now = Date.now();
            if (now - lastStepMs >= 40) {
                lastStepMs = now;
                sendSnapshot();
            }
        }
        if (w.frameGeometryChanged) w.frameGeometryChanged.connect(sendSnapshot);
        if (w.clientGeometryChanged) w.clientGeometryChanged.connect(sendSnapshot);
        if (w.interactiveMoveResizeStepped) w.interactiveMoveResizeStepped.connect(onStep);
        if (w.interactiveMoveResizeFinished) w.interactiveMoveResizeFinished.connect(sendSnapshot);
        if (w.fullScreenChanged) w.fullScreenChanged.connect(sendSnapshot);
        if (w.minimizedChanged) w.minimizedChanged.connect(sendSnapshot);
        if (w.captionChanged) w.captionChanged.connect(sendSnapshot);
    } catch (e) {}
}

const initial = workspace.windowList ? workspace.windowList() : workspace.clientList();
for (let i = 0; i < initial.length; i++) hookWindow(initial[i]);
if (workspace.windowAdded) {
    workspace.windowAdded.connect(function(w) { hookWindow(w); sendSnapshot(); });
}
if (workspace.windowRemoved) {
    workspace.windowRemoved.connect(function(_w) { sendSnapshot(); });
}
if (workspace.windowActivated) {
    workspace.windowActivated.connect(function(_w) { sendSnapshot(); });
}
sendSnapshot();
"""
            js = js_template.replace("__SVC_NAME__", svc_name)
            tf = tempfile.NamedTemporaryFile("w", suffix=".js", prefix="ootr_kwin_", delete=False)
            tf.write(js)
            tf.close()
            self._js_path = tf.name

            host_env = _clean_host_env()
            subprocess.run(
                [qdbus_bin, "org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting.unloadScript", self._plugin_name],
                capture_output=True,
                timeout=0.5,
                env=host_env,
            )
            sid = subprocess.check_output(
                [qdbus_bin, "org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting.loadScript", self._js_path, self._plugin_name],
                text=True,
                stderr=subprocess.DEVNULL,
                timeout=0.8,
                env=host_env,
            ).strip()
            ran = False
            for spath in (f"/Scripting/Script{sid}", f"/{sid}"):
                r = subprocess.run(
                    [qdbus_bin, "org.kde.KWin", spath, "org.kde.kwin.Script.run"],
                    capture_output=True,
                    timeout=0.5,
                    env=host_env,
                )
                if r.returncode == 0:
                    ran = True
                    break
            if not ran:
                start_res = _kwin_scripting("org.kde.kwin.Scripting.start")
                ran = bool(start_res is not None and start_res.returncode == 0)
            if ran:
                self.available = True
                atexit.register(self.cleanup)
                _schedule_kwin_tracker_kick()
            else:
                self.cleanup()
        except Exception:
            self.cleanup()

    def cleanup(self) -> None:
        qdbus_bin = _resolve_qdbus_bin()
        if qdbus_bin:
            try:
                subprocess.run(
                    [qdbus_bin, "org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting.unloadScript", self._plugin_name],
                    capture_output=True,
                    timeout=0.4,
                    env=_clean_host_env(),
                )
            except Exception:
                pass
        if self._js_path and os.path.exists(self._js_path):
            try:
                os.unlink(self._js_path)
            except OSError:
                pass
            self._js_path = None

    def find_game_window(self, game_pids: set):
        own_pid = os.getpid()
        host_pid = int(os.environ.get("OOTR_HOST_PID") or os.environ.get("IMPSHOT_LAUNCHER_PID") or 0)
        best = None
        best_rank = (-1, 0)
        for k, info in list(self.windows.items()):
            pid = info["pid"]
            if pid == own_pid or (host_pid > 0 and pid == host_pid):
                continue
            w, h = info["w"], info["h"]
            if w < 320 or h < 240:
                continue
            cap_low = info["caption"].lower()
            cls_low = info["cls"].lower()
            if any(
                skip in cap_low
                for skip in ("fullscreen tracker", "impshot tracker", "loading pipelines", "preparing shaders", "longshot builder")
            ) or "longshot-builder" in cls_low:
                continue
            is_known_game_pid = pid in game_pids
            if (
                "launcher" in cap_low
                or "launcher" in cls_low
                or "randomizer" in cap_low
                or "oot_rando" in cls_low
                or "builder" in cls_low
                or any(
                    non_game in cls_low
                    for non_game in (
                        "firefox", "firedragon", "librewolf", "waterfox", "floorp", "zen",
                        "chrome", "chromium", "brave", "vivaldi", "opera", "msedge",
                        "vesktop", "discord", "code", "antigravity", "konsole", "kitty",
                        "alacritty", "dolphin", "steam",
                    )
                )
            ) and not is_known_game_pid:
                continue
            matched = is_known_game_pid or any(
                tok in cap_low or tok in cls_low
                for tok in ("longshot", "hookshot", "ship of harkinian", "soh", "ocarina")
            )
            rank = (1 if is_known_game_pid else 0, w * h)
            if matched and rank > best_rank:
                best_rank = rank
                best = (k, info)
        return best


def _is_offscreen_qt() -> bool:
    if os.environ.get("QT_QPA_PLATFORM", "").strip().lower() == "offscreen":
        return True
    try:
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance()
        return bool(app and "offscreen" in app.platformName().lower())
    except Exception:
        return False


def _get_kwin_tracker() -> Optional[_KWinWaylandTracker]:
    if os.name == "nt" or _is_offscreen_qt():
        return None
    if _KWIN_BRIDGE[0] is None:
        t = _KWinWaylandTracker()
        _KWIN_BRIDGE[0] = t if t.available else False
    return _KWIN_BRIDGE[0] or None


def _window_backend_available() -> bool:
    if _is_offscreen_qt():
        return False
    if os.name == "nt":
        return _get_win32() is not None
    if _get_kwin_tracker() is not None:
        return True
    return bool(not _is_wayland() and shutil.which("xdotool", path=_clean_host_env().get("PATH")))


def _query_game_window_rect(ttl: float = 0.04):
    now = time.monotonic()
    if now - _GAME_RECT_CACHE[0] < ttl:
        return _GAME_RECT_CACHE[1]
    rect = None
    win_id = None
    win32_scr = None
    if os.name == "nt":
        w32 = _get_win32()
        if w32 is not None:
            try:
                hwnd, pid = w32.find_game()
                if not hwnd:
                    hwnd, pid = _win32_find_emulator_window(w32, live_memory.emulator_exes())
                if hwnd:
                    cr = w32.client_rect(hwnd)
                    if cr and cr[2] >= 320 and cr[3] >= 240:
                        win32_scr, rect = win32_physical_rect_to_qt_logical(int(hwnd), cr)
                        win_id = ("win32", hwnd, pid)
            except Exception:
                pass
    else:
        game_pids = _candidate_linux_game_pids()
        kwin = _get_kwin_tracker()
        if kwin is not None:
            hit = kwin.find_game_window(game_pids)
            if hit is not None:
                k, info = hit
                rect = (info["x"], info["y"], info["w"], info["h"])
                win_id = ("kwin", k, info["pid"])
        elif not _is_wayland() and shutil.which("xdotool"):
            host_env = _clean_host_env()
            own_pid = os.getpid()
            host_pid = int(os.environ.get("OOTR_HOST_PID") or os.environ.get("IMPSHOT_LAUNCHER_PID") or 0)
            wids = []
            for pid in sorted(game_pids):
                try:
                    out = subprocess.check_output(
                        ["xdotool", "search", "--onlyvisible", "--pid", str(pid)],
                        text=True,
                        stderr=subprocess.DEVNULL,
                        timeout=0.25,
                        env=host_env,
                    ).strip()
                    if out:
                        wids.extend((x.strip(), pid) for x in out.splitlines() if x.strip())
                except Exception:
                    pass
            if not wids and game_pids:
                for pat in ("Longshot", "Hookshot", "Ocarina"):
                    try:
                        out = subprocess.check_output(
                            ["xdotool", "search", "--onlyvisible", "--name", pat],
                            text=True,
                            stderr=subprocess.DEVNULL,
                            timeout=0.25,
                            env=host_env,
                        ).strip()
                        if out:
                            wids.extend((x.strip(), 0) for x in out.splitlines() if x.strip())
                    except Exception:
                        pass
            best_area = 0
            _x11_non_game = (
                "firefox", "firedragon", "librewolf", "waterfox", "floorp", "zen",
                "chrome", "chromium", "brave", "vivaldi", "opera", "msedge",
                "vesktop", "discord", "code", "antigravity", "konsole", "kitty",
                "alacritty", "dolphin", "steam", "launcher", "oot_rando", "builder",
            )
            _x11_skip_titles = (
                "fullscreen tracker", "impshot tracker", "loading pipelines",
                "preparing shaders", "longshot builder", "randomizer", "launcher",
            )
            for wid, wid_pid in wids:
                try:
                    if wid_pid == 0:
                        try:
                            w_pid_out = subprocess.check_output(
                                ["xdotool", "getwindowpid", wid],
                                text=True,
                                stderr=subprocess.DEVNULL,
                                timeout=0.2,
                                env=host_env,
                            ).strip()
                            w_pid = int(w_pid_out) if w_pid_out.isdigit() else 0
                        except Exception:
                            w_pid = 0
                        if w_pid == own_pid or (host_pid > 0 and w_pid == host_pid):
                            continue
                        try:
                            w_name = subprocess.check_output(
                                ["xdotool", "getwindowname", wid],
                                text=True,
                                stderr=subprocess.DEVNULL,
                                timeout=0.2,
                                env=host_env,
                            ).strip().lower()
                        except Exception:
                            w_name = ""
                        try:
                            w_cls = subprocess.check_output(
                                ["xdotool", "getwindowclassname", wid],
                                text=True,
                                stderr=subprocess.DEVNULL,
                                timeout=0.2,
                                env=host_env,
                            ).strip().lower()
                        except Exception:
                            w_cls = ""
                        if w_pid not in game_pids and (
                            any(t in w_name for t in _x11_skip_titles)
                            or any(c in w_cls for c in _x11_non_game)
                        ):
                            continue
                        wid_pid = w_pid
                    geo = subprocess.check_output(
                        ["xdotool", "getwindowgeometry", "--shell", wid],
                        text=True,
                        stderr=subprocess.DEVNULL,
                        timeout=0.25,
                        env=host_env,
                    )
                    vals = {}
                    for ln in geo.splitlines():
                        if "=" in ln:
                            k, v = ln.split("=", 1)
                            vals[k.strip()] = int(v.strip())
                    w = vals.get("WIDTH", 0)
                    h = vals.get("HEIGHT", 0)
                    if w >= 320 and h >= 240 and (w * h) > best_area:
                        best_area = w * h
                        rect = (vals["X"], vals["Y"], w, h)
                        win_id = ("x11", wid, wid_pid)
                except Exception:
                    continue
    _GAME_RECT_CACHE[0] = now
    _GAME_RECT_CACHE[1] = rect
    _GAME_RECT_CACHE[2] = win_id
    _GAME_WIN32_SCREEN[0] = win32_scr
    return rect


def _is_overlay_qt_widget(w: Any) -> bool:
    if w is None:
        return False
    if isinstance(w, QtGameHud):
        return True
    cls_name = type(w).__name__
    if cls_name in ("OverlayOptionsDialog", "_ImpShotOverlayOptionsDialog"):
        return True
    title = str(getattr(w, "windowTitle", lambda: "")() or "")
    return title.startswith("Overlay Options")


def _is_game_or_overlay_focused() -> bool:
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance()
    if app is not None:
        aw = app.activeWindow()
        if aw is not None:
            return _is_overlay_qt_widget(aw)
    _query_game_window_rect(ttl=0.04)
    win_id = _GAME_RECT_CACHE[2]
    if win_id is None:
        return False if _window_backend_available() else True
    kind = win_id[0]
    own_pid = os.getpid()
    host_pid = int(os.environ.get("OOTR_HOST_PID") or os.environ.get("IMPSHOT_LAUNCHER_PID") or 0)
    if kind == "win32":
        w32 = _get_win32()
        if w32 is None:
            return True
        try:
            fg = w32.user32.GetForegroundWindow()
            if not fg:
                return False
            _, hwnd, gpid = win_id
            allowed = {gpid} if gpid else set()
            if host_pid > 0 and host_pid != own_pid:
                allowed.add(host_pid)
            return fg == hwnd or (bool(allowed) and w32.pid(fg) in allowed)
        except Exception:
            return True
    if kind == "kwin":
        kwin = _get_kwin_tracker()
        if kwin is None:
            return True
        _, k, gpid = win_id
        allowed = {gpid} if gpid else set()
        apid = kwin.active_pid
        akey = kwin.active_key
        if apid == 0 and not akey:
            last_pid, last_key, last_ts = getattr(kwin, "_last_nonzero_active", (0, "", 0.0))
            if time.monotonic() - last_ts < 0.22:
                apid, akey = last_pid, last_key
        if host_pid > 0 and host_pid != own_pid and apid == host_pid:
            act_info = kwin.windows.get(akey) if akey else None
            act_cap = str(act_info.get("caption") or "").lower() if act_info else ""
            # Allow ImpShot host focus when on Docked Game (sidebar Check Tracker / HUD controls),
            # while immediately hiding when switched to non-game launcher tabs ("ImpShot").
            if not act_info or "docked game" in act_cap:
                allowed.add(host_pid)
        if apid in allowed and apid != 0:
            return True
        return bool(akey and akey == k)
    if kind == "x11":
        if shutil.which("xdotool"):
            host_env = _clean_host_env()
            try:
                active = subprocess.check_output(
                    ["xdotool", "getactivewindow"],
                    text=True,
                    stderr=subprocess.DEVNULL,
                    timeout=0.20,
                    env=host_env,
                ).strip()
                if not active:
                    return False
                if active == str(win_id[1]):
                    return True
                allowed = {win_id[2]} if win_id[2] else set()
                if host_pid > 0 and host_pid != own_pid:
                    allowed.add(host_pid)
                if allowed:
                    apid = int(
                        subprocess.check_output(
                            ["xdotool", "getwindowpid", active],
                            text=True,
                            stderr=subprocess.DEVNULL,
                            timeout=0.20,
                            env=host_env,
                        ).strip()
                        or "0"
                    )
                    return apid in allowed and apid != 0
                return False
            except Exception:
                return False
    return True


_HUD_PIXMAP_CACHE: Dict[Tuple[str, int, bool, bool], QPixmap] = {}
_SMALL_KEY_STATE_CACHE: Dict[Tuple[str, int, str], QPixmap] = {}
_DISPLAY_RENAMES = {
    "Stone of Agony": "Echo Gem",
    "Lens of Truth": "Goggles of Truth",
}


def _resolve_hud_icon(token: Optional[str], search_dirs: List[Path], size: int, owned: bool, ghost_unowned: bool = False) -> QPixmap:
    if not token:
        return QPixmap()
    cand_names = [token] if token.lower().endswith(".png") else [token + ".png", token]
    found: Optional[Path] = None
    for d in search_dirs:
        if not d.is_dir():
            continue
        for c in cand_names:
            p = d / c
            if p.is_file():
                found = p
                break
        if found is not None:
            break
    if found is None:
        return QPixmap()

    cache_key = (str(found), size, bool(owned), bool(ghost_unowned))
    cached = _HUD_PIXMAP_CACHE.get(cache_key)
    if cached is not None:
        return cached

    pm = QPixmap(str(found))
    if pm.isNull():
        return QPixmap()
    pm = pm.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
    if not owned:
        img = pm.toImage().convertToFormat(QImage.Format.Format_RGBA8888)
        w, h, bpl = img.width(), img.height(), img.bytesPerLine()
        raw = bytearray(img.constBits())
        lum_scale = 0.72 if ghost_unowned else 0.80
        alpha_scale = 0.42 if ghost_unowned else 0.50
        for y in range(h):
            row_off = y * bpl
            for x in range(w):
                px = row_off + x * 4
                a = raw[px + 3]
                if a == 0:
                    continue
                lum = int((0.299 * raw[px] + 0.587 * raw[px + 1] + 0.114 * raw[px + 2]) * lum_scale)
                raw[px] = lum
                raw[px + 1] = lum
                raw[px + 2] = lum
                raw[px + 3] = int(a * alpha_scale)
        dimmed = QImage(bytes(raw), w, h, bpl, QImage.Format.Format_RGBA8888).copy()
        pm = QPixmap.fromImage(dimmed)
    _HUD_PIXMAP_CACHE[cache_key] = pm
    return pm


def _resolve_hud_icon_candidates(
    tokens: Any,
    search_dirs: List[Path],
    size: int,
    owned: bool,
    ghost_unowned: bool = False,
) -> QPixmap:
    if isinstance(tokens, str):
        cands = (tokens,)
    else:
        cands = tuple(str(t) for t in (tokens or ()) if t)
    dirs = search_dirs or [Path(d) for d in _icon_search_dirs(state_dir() / "icons")]
    for tok in cands:
        pm = _resolve_hud_icon(tok, dirs, size, owned, ghost_unowned=ghost_unowned)
        if not pm.isNull():
            return pm
    return QPixmap()


def _resolve_small_key_icon(tok: str, search_dirs: List[Path], size: int, fk: int, tk: int) -> QPixmap:
    mode = "all" if (tk > 0 and fk >= tk) else ("partial" if fk > 0 else "none")
    dirs_key = "|".join(str(d) for d in (search_dirs or ()))
    ck = (f"{tok}@{dirs_key}", int(size), mode)
    cached = _SMALL_KEY_STATE_CACHE.get(ck)
    if cached is not None:
        return cached

    base_pm = _resolve_hud_icon(tok, search_dirs, size, True)
    if base_pm.isNull():
        return base_pm

    src = base_pm.toImage().convertToFormat(QImage.Format.Format_RGBA8888)
    w, h = src.width(), src.height()
    bpl = src.bytesPerLine()
    raw = bytearray(src.constBits())

    if mode == "none":
        for y in range(h):
            roff = y * bpl
            for x in range(w):
                px = roff + x * 4
                a = raw[px + 3]
                if a == 0:
                    continue
                lum = int((0.299 * raw[px] + 0.587 * raw[px + 1] + 0.114 * raw[px + 2]) * 0.45)
                raw[px] = lum
                raw[px + 1] = lum
                raw[px + 2] = lum
                raw[px + 3] = max(1, int(a * 0.30))
        out_img = QImage(bytes(raw), w, h, bpl, QImage.Format.Format_RGBA8888).copy()
        pm = QPixmap.fromImage(out_img)
        _SMALL_KEY_STATE_CACHE[ck] = pm
        return pm

    alpha_grid = [[raw[y * bpl + x * 4 + 3] for x in range(w)] for y in range(h)]
    out = bytearray(len(raw))
    for y in range(h):
        roff = y * bpl
        for x in range(w):
            px = roff + x * 4
            a = alpha_grid[y][x]
            if a > 12:
                lum_f = (0.299 * raw[px] + 0.587 * raw[px + 1] + 0.114 * raw[px + 2]) / 255.0
                nl = min(1.0, (lum_f ** 0.70) * 1.40 + 0.16)
                if mode == "all":
                    r = min(255, int(round(255.0 * min(1.0, nl * 1.10))))
                    g = min(255, int(round(212.0 * nl + 32.0 * (nl ** 3))))
                    b = min(255, int(round(36.0 * nl + 72.0 * (nl ** 4))))
                else:
                    r = min(255, int(round(238.0 * nl + 14.0)))
                    g = min(255, int(round(244.0 * nl + 11.0)))
                    b = min(255, int(round(255.0 * nl + 8.0)))
                out[px] = r
                out[px + 1] = g
                out[px + 2] = b
                out[px + 3] = min(255, int(round(a * 1.18)))
            else:
                max_nb = 0
                for dy in (-1, 0, 1):
                    ny = y + dy
                    if 0 <= ny < h:
                        for dx in (-1, 0, 1):
                            nx = x + dx
                            if 0 <= nx < w and alpha_grid[ny][nx] > max_nb:
                                max_nb = alpha_grid[ny][nx]
                if max_nb > 48:
                    out[px] = 10
                    out[px + 1] = 10
                    out[px + 2] = 12
                    out[px + 3] = min(195, int(round(max_nb * 0.68)))

    out_img = QImage(bytes(out), w, h, bpl, QImage.Format.Format_RGBA8888).copy()
    pm = QPixmap.fromImage(out_img)
    _SMALL_KEY_STATE_CACHE[ck] = pm
    return pm


_LAYERSHELL_MULTIARCH_DIRS: Tuple[str, ...] = (
    "/usr/lib",
    "/usr/lib64",
    "/usr/lib/x86_64-linux-gnu",
    "/usr/lib/aarch64-linux-gnu",
    "/lib/x86_64-linux-gnu",
    "/lib64",
)


def _is_non_layershell_desktop() -> bool:
    """Return True on GNOME / Ubuntu / Cinnamon desktops that do not implement wlr-layer-shell."""
    desk = f"{os.environ.get('XDG_CURRENT_DESKTOP', '')} {os.environ.get('DESKTOP_SESSION', '')}".lower()
    return any(tok in desk for tok in ("gnome", "ubuntu", "cinnamon"))


def _pyside_qt_major_minor() -> Optional[Tuple[int, int]]:
    try:
        from PySide6 import QtCore

        raw = str(getattr(QtCore, "__version__", "") or QtCore.qVersion() or "")
        parts = raw.split(".")
        if len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit():
            return (int(parts[0]), int(parts[1]))
    except Exception:
        pass
    return None


def _find_layershell_so_candidates() -> List[str]:
    host_env = _clean_host_env()
    search_dirs: List[str] = []
    for p in (host_env.get("LD_LIBRARY_PATH") or "").split(":"):
        if p and p not in search_dirs:
            search_dirs.append(p)
    for d in _LAYERSHELL_MULTIARCH_DIRS:
        if d not in search_dirs:
            search_dirs.append(d)
    found: List[str] = []
    for d in search_dirs:
        cand = os.path.join(d, "libLayerShellQtInterface.so.6")
        if os.path.isfile(cand):
            rp = os.path.realpath(cand)
            if cand not in found:
                found.append(cand)
            elif rp not in found:
                found.append(rp)
    return found


def _is_layershell_abi_compatible(so_path: str, expected_qt: Optional[Tuple[int, int]] = None) -> bool:
    """Safely verify that ``so_path`` links against the exact same Qt6 ``(major, minor)`` as PySide6 BEFORE dlopen."""
    if not so_path or not os.path.isfile(so_path):
        return False
    want = expected_qt if expected_qt is not None else _pyside_qt_major_minor()
    if want is None:
        return False

    host_env = _clean_host_env()
    host_path = host_env.get("PATH")
    detected_versions: List[Tuple[int, int]] = []

    readelf_bin = shutil.which("readelf", path=host_path) or shutil.which("readelf")
    if readelf_bin:
        try:
            out = subprocess.run(
                [readelf_bin, "-d", "-V", so_path],
                capture_output=True,
                text=True,
                timeout=1.5,
                env=host_env,
                check=False,
            )
            if out.returncode == 0 and out.stdout:
                vers = [(int(m.group(1)), int(m.group(2))) for m in re.finditer(r"\bQt_(\d+)\.(\d+)\b", out.stdout)]
                if vers:
                    detected_versions.append(max(vers))
        except Exception:
            pass

    ldd_bin = shutil.which("ldd", path=host_path) or shutil.which("ldd")
    if ldd_bin:
        try:
            out_ldd = subprocess.run(
                [ldd_bin, so_path],
                capture_output=True,
                text=True,
                timeout=1.5,
                env=host_env,
                check=False,
            )
            if out_ldd.returncode == 0 and out_ldd.stdout:
                for m in re.finditer(
                    r"libQt6(?:Core|Gui|WaylandClient)\.so\.6\s*=>\s*(\S+)",
                    out_ldd.stdout,
                ):
                    target = m.group(1).strip()
                    if target == "not" or not os.path.exists(target):
                        return False
                    rp = os.path.realpath(target)
                    vm = re.search(r"\.so\.(\d+)\.(\d+)(?:\.\d+)?$", os.path.basename(rp))
                    if vm:
                        detected_versions.append((int(vm.group(1)), int(vm.group(2))))
        except Exception:
            pass

    if not detected_versions:
        try:
            raw = Path(so_path).read_bytes()
            b_vers = [(int(m.group(1)), int(m.group(2))) for m in re.finditer(rb"Qt_(\d+)\.(\d+)\x00", raw)]
            if b_vers:
                detected_versions.append(max(b_vers))
            sib_qt = os.path.join(os.path.dirname(os.path.realpath(so_path)), "libQt6Core.so.6")
            if os.path.exists(sib_qt):
                vm2 = re.search(r"\.so\.(\d+)\.(\d+)(?:\.\d+)?$", os.path.basename(os.path.realpath(sib_qt)))
                if vm2:
                    detected_versions.append((int(vm2.group(1)), int(vm2.group(2))))
        except OSError:
            return False

    if not detected_versions:
        return False
    return all(v == want for v in detected_versions)


def _can_use_layershell_qt() -> bool:
    """Return True if wlr-layer-shell is supported by the session and an ABI-matching LayerShellQt exists."""
    if not sys.platform.startswith("linux") or _is_non_layershell_desktop():
        return False
    want = _pyside_qt_major_minor()
    if want is None:
        return False
    return any(_is_layershell_abi_compatible(cand, expected_qt=want) for cand in _find_layershell_so_candidates())


class _LayerShellBridge:
    """Binds a QWindow to Wayland wlr-layer-shell OVERLAY layer via libLayerShellQtInterface.so.6."""

    _lib = None
    _checked = False
    _fn_screen_cfg = None
    _fn_set_screen = None
    _fn_active_scr = None
    _fn_close_dismissed = None
    _fn_activate_on_show = None

    class _QMargins(ctypes.Structure):
        _fields_ = [
            ("left", ctypes.c_int),
            ("top", ctypes.c_int),
            ("right", ctypes.c_int),
            ("bottom", ctypes.c_int),
        ]

    @classmethod
    def _load(cls):
        if cls._checked:
            return cls._lib
        cls._checked = True
        if not sys.platform.startswith("linux") or not _is_wayland() or _is_non_layershell_desktop():
            return None
        want_qt = _pyside_qt_major_minor()
        if want_qt is None:
            return None
        for cand in _find_layershell_so_candidates():
            if not _is_layershell_abi_compatible(cand, expected_qt=want_qt):
                continue
            try:
                lib = ctypes.CDLL(cand)
                lib._ZN12LayerShellQt6Window3getEP7QWindow.argtypes = [ctypes.c_void_p]
                lib._ZN12LayerShellQt6Window3getEP7QWindow.restype = ctypes.c_void_p
                lib._ZN12LayerShellQt6Window8setLayerENS0_5LayerE.argtypes = [ctypes.c_void_p, ctypes.c_int]
                lib._ZN12LayerShellQt6Window10setAnchorsE6QFlagsINS0_6AnchorEE.argtypes = [ctypes.c_void_p, ctypes.c_int]
                lib._ZN12LayerShellQt6Window16setExclusiveZoneEi.argtypes = [ctypes.c_void_p, ctypes.c_int]
                lib._ZN12LayerShellQt6Window24setKeyboardInteractivityENS0_21KeyboardInteractivityE.argtypes = [ctypes.c_void_p, ctypes.c_int]
                lib._ZN12LayerShellQt6Window10setMarginsERK8QMargins.argtypes = [ctypes.c_void_p, ctypes.POINTER(cls._QMargins)]
                fn_set_scr = getattr(lib, "_ZN12LayerShellQt6Window9setScreenEP7QScreen", None)
                if fn_set_scr is not None:
                    fn_set_scr.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
                    cls._fn_set_screen = fn_set_scr
                fn_act = getattr(lib, "_ZN12LayerShellQt6Window26setWantsToBeOnActiveScreenEb", None)
                if fn_act is not None:
                    fn_act.argtypes = [ctypes.c_void_p, ctypes.c_bool]
                    cls._fn_active_scr = fn_act
                fn_cd = getattr(lib, "_ZN12LayerShellQt6Window19setCloseOnDismissedEb", None)
                if fn_cd is not None:
                    fn_cd.argtypes = [ctypes.c_void_p, ctypes.c_bool]
                    cls._fn_close_dismissed = fn_cd
                fn_aos = getattr(lib, "_ZN12LayerShellQt6Window17setActivateOnShowEb", None)
                if fn_aos is not None:
                    fn_aos.argtypes = [ctypes.c_void_p, ctypes.c_bool]
                    cls._fn_activate_on_show = fn_aos
                fn_sc = getattr(lib, "_ZN12LayerShellQt6Window22setScreenConfigurationENS0_19ScreenConfigurationE", None)
                if fn_sc is not None:
                    fn_sc.argtypes = [ctypes.c_void_p, ctypes.c_int]
                    cls._fn_screen_cfg = fn_sc
                cls._lib = lib
                return lib
            except OSError:
                continue
        return None

    @classmethod
    def configure(cls, widget: QWidget, left: int = 16, top: int = 16, target_screen=None, keyboard_interactivity: int = 0) -> Optional[int]:
        lib = cls._load()
        if lib is None:
            return None
        try:
            import shiboken6
            widget.winId()
            wh = widget.windowHandle()
            if wh is None:
                return None
            if target_screen is not None:
                wh.setScreen(target_screen)
            ptr = shiboken6.getCppPointer(wh)[0]
            lw = lib._ZN12LayerShellQt6Window3getEP7QWindow(ctypes.c_void_p(ptr))
            if not lw:
                return None
            lw_vp = ctypes.c_void_p(lw)
            if cls._fn_close_dismissed is not None:
                cls._fn_close_dismissed(lw_vp, False)
            if cls._fn_activate_on_show is not None:
                cls._fn_activate_on_show(lw_vp, False)
            if target_screen is not None:
                if cls._fn_active_scr is not None:
                    cls._fn_active_scr(lw_vp, False)
                if cls._fn_set_screen is not None:
                    scr_ptr = shiboken6.getCppPointer(target_screen)[0]
                    cls._fn_set_screen(lw_vp, ctypes.c_void_p(scr_ptr))
                elif cls._fn_screen_cfg is not None:
                    cls._fn_screen_cfg(lw_vp, 0)
            else:
                if cls._fn_active_scr is not None:
                    cls._fn_active_scr(lw_vp, True)
                elif cls._fn_screen_cfg is not None:
                    cls._fn_screen_cfg(lw_vp, 1)
            lib._ZN12LayerShellQt6Window8setLayerENS0_5LayerE(lw_vp, 3)
            lib._ZN12LayerShellQt6Window10setAnchorsE6QFlagsINS0_6AnchorEE(lw_vp, 5)
            lib._ZN12LayerShellQt6Window16setExclusiveZoneEi(lw_vp, -1)
            lib._ZN12LayerShellQt6Window24setKeyboardInteractivityENS0_21KeyboardInteractivityE(lw_vp, int(keyboard_interactivity))
            m = cls._QMargins(max(0, int(left)), max(0, int(top)), 0, 0)
            lib._ZN12LayerShellQt6Window10setMarginsERK8QMargins(lw_vp, ctypes.byref(m))
            return int(lw)
        except Exception:
            return None

    @classmethod
    def set_keyboard_interactivity(cls, lw_ptr: Optional[int], mode: int) -> None:
        if not lw_ptr or cls._lib is None:
            return
        try:
            cls._lib._ZN12LayerShellQt6Window24setKeyboardInteractivityENS0_21KeyboardInteractivityE(
                ctypes.c_void_p(lw_ptr), int(mode)
            )
        except Exception:
            pass

    @classmethod
    def set_margins(cls, lw_ptr: Optional[int], left: int, top: int) -> None:
        if not lw_ptr or cls._lib is None:
            return
        try:
            m = cls._QMargins(max(0, int(left)), max(0, int(top)), 0, 0)
            cls._lib._ZN12LayerShellQt6Window10setMarginsERK8QMargins(ctypes.c_void_p(lw_ptr), ctypes.byref(m))
        except Exception:
            pass


def _kwin_game_tokens() -> List[str]:
    from oot_rando.pc_port import KNOWN_NAMES
    from oot_rando.system import plain_name

    tokens = {"longshot", "hookshot", "ocarina"}
    for name in KNOWN_NAMES:
        pn = plain_name(name)
        if pn:
            tokens.add(pn)
    for exe in live_memory.emulator_exes():
        pn = plain_name(exe)
        if pn:
            tokens.add(pn)
    return sorted(tokens)


def _win32_find_emulator_window(
    win: Any,
    emulators: Any,
    *,
    min_w: int = 320,
    min_h: int = 240,
) -> Tuple[Optional[int], Optional[int]]:
    wanted = {str(e).lower() for e in (emulators or ()) if e}
    if not wanted:
        return (None, None)
    found: List[Tuple[int, int, int]] = []
    names: Dict[int, bool] = {}

    def visit(hwnd: int, _lparam: int) -> bool:
        if win.user32.IsWindowVisible(hwnd):
            pid = win.pid(hwnd)
            if pid not in names:
                exe = win.exe(pid)
                names[pid] = bool(exe and PureWindowsPath(exe).name.lower() in wanted)
            if names[pid]:
                title_fn = getattr(win, "_title", None)
                title_low = str(title_fn(hwnd) or "").lower() if callable(title_fn) else ""
                if any(
                    skip in title_low
                    for skip in ("loading pipelines", "preparing shaders", "fullscreen tracker")
                ):
                    return True
                rect = win.client_rect(hwnd)
                if rect and rect[2] >= min_w and rect[3] >= min_h:
                    found.append((rect[2] * rect[3], int(hwnd), int(pid)))
        return True

    win.user32.EnumWindows(win.enum_proc(visit), 0)
    if not found:
        return (None, None)
    best = max(found)
    return (best[1], best[2])


def _win32_emulator_window_open(win: Any, emulators: Any) -> bool:
    hwnd, _pid = _win32_find_emulator_window(win, emulators, min_w=1, min_h=1)
    return bool(hwnd)


def _apply_kwin_keep_above(window_title: str, offset_x: int = 16, offset_y: int = 16) -> None:
    if not sys.platform.startswith("linux"):
        return
    if "KDE" not in (os.environ.get("XDG_CURRENT_DESKTOP") or "").upper():
        return
    qdbus_bin = _resolve_qdbus_bin()
    if not qdbus_bin:
        return
    host_env = _clean_host_env()
    tokens_json = json.dumps(_kwin_game_tokens())
    own_pid = int(os.getpid())
    host_pid = int(os.environ.get("OOTR_HOST_PID") or os.environ.get("IMPSHOT_LAUNCHER_PID") or 0)
    non_game_json = json.dumps([
        "firefox", "firedragon", "librewolf", "waterfox", "floorp", "zen",
        "chrome", "chromium", "brave", "vivaldi", "opera", "msedge",
        "vesktop", "discord", "code", "antigravity", "konsole", "kitty",
        "alacritty", "dolphin", "steam", "launcher", "oot_rando", "builder",
    ])
    skip_titles_json = json.dumps([
        "fullscreen tracker", "impshot tracker", "loading pipelines",
        "preparing shaders", "longshot builder", "randomizer", "launcher",
    ])
    js = (
        "var wins = workspace.windowList ? workspace.windowList() : workspace.clientList();"
        "var tokens = " + tokens_json + ";"
        "var nonGame = " + non_game_json + ";"
        "var skipTitles = " + skip_titles_json + ";"
        "var ownPid = " + str(own_pid) + ", hostPid = " + str(host_pid) + ";"
        "var hud = null, game = null, bestClass = -1, bestArea = 0;"
        "for (var i = 0; i < wins.length; ++i) {"
        "  var w = wins[i];"
        "  if (w.minimized || w.deleted) continue;"
        "  var cap = String(w.caption || '');"
        "  var capLow = cap.toLowerCase();"
        "  var cls = String(w.resourceClass || '').toLowerCase();"
        "  var rname = String(w.resourceName || '').toLowerCase();"
        "  if (cap.indexOf(" + json.dumps(window_title) + ") !== -1) { hud = w; continue; }"
        "  var wpid = Number(w.pid || 0);"
        "  if (wpid === ownPid || (hostPid > 0 && wpid === hostPid)) continue;"
        "  var skip = false;"
        "  for (var s = 0; s < skipTitles.length; ++s) { if (capLow.indexOf(skipTitles[s]) !== -1) { skip = true; break; } }"
        "  if (!skip) { for (var n = 0; n < nonGame.length; ++n) { if (cls.indexOf(nonGame[n]) !== -1 || rname.indexOf(nonGame[n]) !== -1) { skip = true; break; } } }"
        "  if (skip) continue;"
        "  var g = w.clientGeometry ? w.clientGeometry : w.frameGeometry;"
        "  if (!g || g.width < 320 || g.height < 240) continue;"
        "  var clsMatch = 0, capMatch = 0;"
        "  for (var t = 0; t < tokens.length; ++t) {"
        "    var tok = tokens[t];"
        "    if (cls.indexOf(tok) !== -1 || rname.indexOf(tok) !== -1) { clsMatch = 1; break; }"
        "    if (capLow.indexOf(tok) !== -1) { capMatch = 1; }"
        "  }"
        "  if (clsMatch || capMatch) {"
        "    var area = g.width * g.height;"
        "    if (clsMatch > bestClass || (clsMatch === bestClass && area > bestArea)) {"
        "      bestClass = clsMatch; bestArea = area; game = w;"
        "    }"
        "  }"
        "}"
        "if (hud) {"
        "  hud.keepAbove = true;"
        "  hud.skipTaskbar = true;"
        "  hud.skipPager = true;"
        "  hud.onAllDesktops = true;"
        "  if (game) {"
        "    var g = game.frameGeometry;"
        "    var h = hud.frameGeometry;"
        "    hud.frameGeometry = { x: Math.round(g.x + " + str(int(offset_x)) + "), y: Math.round(g.y + " + str(int(offset_y)) + "), width: h.width, height: h.height };"
        "  }"
        "}"
    )
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as tf:
            tf.write(js)
            tmp_path = tf.name
        subprocess.run([qdbus_bin, "org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting.unloadScript", "oot_hud_keepabove"], capture_output=True, timeout=1.0, env=host_env)
        out = subprocess.run(
            [qdbus_bin, "org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting.loadScript", tmp_path, "oot_hud_keepabove"],
            capture_output=True,
            text=True,
            timeout=1.5,
            env=host_env,
        )
        script_id = out.stdout.strip()
        if script_id.isdigit():
            for script_path in ("/Scripting/Script" + script_id, "/" + script_id):
                subprocess.run([qdbus_bin, "org.kde.KWin", script_path, "org.kde.kwin.Script.run"], capture_output=True, timeout=1.0, env=host_env)
            subprocess.run([qdbus_bin, "org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting.unloadScript", "oot_hud_keepabove"], capture_output=True, timeout=1.0, env=host_env)
    except Exception:
        pass
    finally:
        if tmp_path:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def _dungeon_rows_from_model(model: Dict[str, Any]) -> List[Dict[str, Any]]:
    dungeons = model.get("dungeons")
    if isinstance(dungeons, list) and dungeons:
        return dungeons
    keys = model.get("keys") or []
    return [
        {
            "dungeon": k.get("dungeon", ""),
            "abbr": k.get("abbr", ""),
            "small": k.get("small"),
            "small_complete": (k.get("small") is None) or (k["small"][0] >= k["small"][1]),
            "keyring_enabled": False,
            "keyring_collected": False,
            "boss": k.get("boss"),
            "map": None,
            "compass": None,
            "complete": bool(k.get("complete")),
        }
        for k in keys
    ]


def _hud_two_split_songs(raw_songs: Any) -> Tuple[List[Dict[str, Any]], set]:
    """Group 13 Remake songs into 2 splits (6 standard + 7 warp/Scarecrow) so Scarecrows Song never clips."""
    non_empty = [list(srow) for srow in (raw_songs or ()) if srow]
    if not non_empty:
        return [], set()
    if len(non_empty) >= 2:
        grp0 = non_empty[0]
        grp1 = [sg for grp in non_empty[1:] for sg in grp]
        merged_groups = [grp0, grp1] if grp1 else [grp0]
    else:
        merged_groups = non_empty
    flat = [sg for grp in merged_groups for sg in grp]
    splits = set()
    if len(merged_groups) >= 2 and merged_groups[0] and merged_groups[1]:
        splits.add(len(merged_groups[0]))
    return flat, splits


def _hud_base_width(scale: float) -> int:
    s = max(0.25, min(3.50, float(scale or 1.0)))
    base_s = max(0.95, s)
    ratio = s / base_s
    cell = max(22, int(round(26 * base_s)))
    gap = max(2, int(round(2 * base_s)))
    pad = max(3, int(round(3 * base_s)))
    cols = max([len(row) for row in getattr(game_overlay, "GRID", ())] + [9])
    lw = 2 * pad + cols * cell + max(0, cols - 1) * gap
    return max(72, int(round(lw * ratio)))


def _dungeon_is_keyless(entry: Dict[str, Any]) -> bool:
    return entry.get("small") is None and entry.get("boss") is None


def _dungeon_is_compact_embedded(_entry: Dict[str, Any]) -> bool:
    return False


def _dungeon_era_groups(dungeons: List[Dict[str, Any]]) -> List[Tuple[str, List[Dict[str, Any]]]]:
    child = []
    adult = []
    for d in dungeons:
        era = str(d.get("era") or "").lower()
        if not era:
            era = "child" if str(d.get("abbr") or "") in ("DT", "DC", "JB", "BW") else "adult"
        (child if era == "child" else adult).append(d)
    out = []
    if child:
        out.append(("CHILD", child))
    if adult:
        out.append(("ADULT", adult))
    return out


def _dungeon_sections(dungeons: List[Dict[str, Any]]) -> List[Tuple[str, List[Dict[str, Any]], List[Dict[str, Any]]]]:
    sections = []
    for title, group in _dungeon_era_groups(dungeons):
        keyless = [d for d in group if _dungeon_is_keyless(d)]
        keyed = [d for d in group if not _dungeon_is_keyless(d)]
        sections.append((title, keyless, keyed))
    return sections


def _embedded_pairs(group: List[Dict[str, Any]]) -> List[Tuple[List[Dict[str, Any]], bool]]:
    full = [d for d in group if not _dungeon_is_compact_embedded(d)]
    compact = [d for d in group if _dungeon_is_compact_embedded(d)]
    ordered = full + compact
    rows = []
    for idx in range(0, len(ordered), 2):
        pair = ordered[idx:idx + 2]
        is_compact_row = all(_dungeon_is_compact_embedded(item) for item in pair)
        rows.append((pair, is_compact_row))
    return rows


def _dungeon_fonts_and_icon_sz(scale: float) -> Tuple[QFont, QFont, QFont, int]:
    sec_font = QFont()
    sec_font.setPointSizeF(max(5.6, 6.4 * scale))
    sec_font.setBold(True)
    hdr_font = QFont()
    hdr_font.setPointSizeF(max(6.2, 7.1 * scale))
    hdr_font.setBold(True)
    val_font = QFont()
    val_font.setPointSizeF(max(6.0, 6.9 * scale))
    val_font.setBold(True)
    ico_sz = max(11, int(round(13 * scale)))
    return sec_font, hdr_font, val_font, ico_sz


def _measure_dungeon_items_width(entry: Dict[str, Any], scale: float, val_font: QFont, ico_sz: int) -> float:
    fm = QFontMetricsF(val_font)
    seg_gap = max(3.5, 4.5 * scale)
    mc_gap = max(2.0, 2.5 * scale)
    widths: List[Tuple[str, float]] = []
    small = entry.get("small")
    if small is not None:
        fk, tk = int(small[0]), int(small[1])
        ring_got = bool(entry.get("keyring_collected"))
        k_txt = f"{fk}/{tk}" + ("★" if ring_got else "")
        kw = ico_sz + max(1.5, 2.0 * scale) + math.ceil(fm.horizontalAdvance(k_txt)) + 2.0
        widths.append(("small", kw))
    if entry.get("boss") is not None:
        widths.append(("boss", float(ico_sz)))
    if entry.get("map") is not None:
        widths.append(("map", float(ico_sz)))
    if entry.get("compass") is not None:
        widths.append(("compass", float(ico_sz)))
    if not widths:
        return 0.0
    total = widths[0][1]
    for idx in range(1, len(widths)):
        prev_kind = widths[idx - 1][0]
        cur_kind = widths[idx][0]
        total += (mc_gap if (prev_kind == "map" and cur_kind == "compass") else seg_gap) + widths[idx][1]
    return total


def _canvas_theme_tuple(painter: QPainter) -> Tuple[QColor, QColor, QColor, QColor]:
    dev = painter.device()
    if dev is not None and hasattr(dev, "theme_bg"):
        return (dev.theme_bg, dev.theme_border, dev.theme_accent, dev.theme_text)  # type: ignore[attr-defined]
    return _resolve_theme_colors(None)


def _draw_two_row_dungeon_tile(
    p: QPainter,
    entry: Dict[str, Any],
    tx: float,
    ty: float,
    tw: float,
    th: float,
    scale: float,
    search_dirs: List[Path],
    draw_text_fn: Any,
    tb: QColor,
    tbd: QColor,
    ta: QColor,
    tt: QColor,
    hdr_font: QFont,
    val_font: QFont,
    ico_sz: int,
    *,
    alt_alpha: Optional[int] = None,
) -> None:
    complete = bool(entry.get("complete"))
    ring_got = bool(entry.get("keyring_collected"))
    gold_c = QColor("#f0c850")
    shadow_c = QColor(getattr(game_overlay, "SHADOW", "#101010"))
    missing_c = QColor(getattr(game_overlay, "MISSING_FG", "#9aa4ad"))
    rad = max(3.0, 4.0 * scale)

    p.save()
    fill_alpha = alt_alpha if alt_alpha is not None else 145
    p.setBrush(_blend_tile_fill(tb, tbd, fill_alpha))
    if complete:
        bd = QColor(ta.red(), ta.green(), ta.blue(), 175)
    elif ring_got:
        bd = QColor(240, 200, 80, 175)
    else:
        bd = QColor(tbd.red(), tbd.green(), tbd.blue(), 150)
    p.setPen(QPen(bd, 1.0))
    p.drawRoundedRect(QRectF(tx + 0.5, ty + 0.5, tw - 1.0, th - 1.0), rad, rad)

    top_h = th * 0.45
    pad_div = max(3.0, 4.0 * scale)
    p.setPen(QPen(QColor(tbd.red(), tbd.green(), tbd.blue(), 80), 1.0))
    p.drawLine(QPointF(tx + pad_div, ty + top_h), QPointF(tx + tw - pad_div, ty + top_h))
    p.restore()

    name_txt = str(entry.get("label") or entry.get("abbr") or entry.get("dungeon") or "")
    draw_text_fn(
        p,
        QRectF(tx + 2.0, ty + 0.5, max(8.0, tw - 4.0), top_h - 0.5),
        name_txt,
        ta if complete else tt,
        shadow_c,
        hdr_font,
        Qt.AlignmentFlag.AlignCenter,
    )

    by = ty + top_h + 0.5
    bh = max(8.0, th - top_h - 1.0)
    total_w = _measure_dungeon_items_width(entry, scale, val_font, ico_sz)
    cx = tx + max(3.0, (tw - total_w) * 0.5)
    seg_gap = max(3.5, 4.5 * scale)
    mc_gap = max(2.0, 2.5 * scale)
    fm = QFontMetricsF(val_font)

    sk_icon = getattr(game_overlay, "SMALL_KEY_ICON", "Item_Dungeon_SmallKey")
    bk_icon = getattr(game_overlay, "BOSS_KEY_ICON", "Item_Dungeon_BossKey")
    map_icon = getattr(game_overlay, "MAP_ICON", "Item_Dungeon_Map")
    cmp_icon = getattr(game_overlay, "COMPASS_ICON", "Item_Dungeon_Compass")

    prev_kind: Optional[str] = None
    small = entry.get("small")
    if small is not None:
        fk, tk = int(small[0]), int(small[1])
        k_owned = fk > 0
        k_all = tk > 0 and fk >= tk
        k_txt = f"{fk}/{tk}" + ("★" if ring_got else "")
        tw_txt = math.ceil(fm.horizontalAdvance(k_txt)) + 2.0
        k_pm = _resolve_small_key_icon(sk_icon, search_dirs, ico_sz, fk, tk)
        if not k_pm.isNull():
            p.drawPixmap(int(round(cx)), int(round(by + (bh - k_pm.height()) * 0.5)), k_pm)
            cx += k_pm.width() + max(1.5, 2.0 * scale)
        else:
            cx += ico_sz + max(1.5, 2.0 * scale)
        k_col = QColor("#ffd24a") if (k_all or ring_got) else (tt if k_owned else missing_c)
        draw_text_fn(
            p,
            QRectF(cx, by, tw_txt, bh),
            k_txt,
            k_col,
            shadow_c,
            val_font,
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
        )
        cx += tw_txt
        prev_kind = "small"

    for kind, flag_val, tok, fb_lbl, fb_col in (
        ("boss", entry.get("boss"), bk_icon, "BK", gold_c),
        ("map", entry.get("map"), map_icon, "M", QColor("#68b5e8")),
        ("compass", entry.get("compass"), cmp_icon, "C", QColor("#e07b5c")),
    ):
        if flag_val is None:
            continue
        if prev_kind is not None:
            cx += mc_gap if (prev_kind == "map" and kind == "compass") else seg_gap
        owned_f = bool(flag_val)
        pm = _resolve_hud_icon(tok, search_dirs, ico_sz, owned_f)
        if not pm.isNull():
            p.drawPixmap(int(round(cx)), int(round(by + (bh - pm.height()) * 0.5)), pm)
            cx += pm.width()
        else:
            draw_text_fn(
                p,
                QRectF(cx, by, float(ico_sz), bh),
                fb_lbl,
                fb_col if owned_f else missing_c,
                shadow_c,
                val_font,
                Qt.AlignmentFlag.AlignCenter,
            )
            cx += float(ico_sz)
        prev_kind = kind


def _dungeon_grid_layout(dungeons: Any, avail_w: int, scale: float) -> Tuple[int, int, int, int, int]:
    if isinstance(dungeons, int):
        if dungeons <= 0:
            return (0, 0, 0, 0, 0)
        gap = max(2, int(round(3 * scale)))
        rows = (dungeons + 1) // 2
        tile_w = max(84, int((avail_w - gap) // 2))
        tile_h = max(32, int(round(36 * scale)))
        return (2, rows, tile_w, tile_h, rows * tile_h + max(0, rows - 1) * gap)
    if not dungeons:
        return (0, 0, 0, 0, 0)
    groups = _dungeon_era_groups(dungeons)
    show_hdr = len(groups) > 1
    hdr_h = max(11, int(round(12 * scale))) if show_hdr else 0
    gap = max(2, int(round(3 * scale)))
    sec_gap = max(4, int(round(5 * scale)))
    full_h = max(32, int(round(36 * scale)))
    total_h = 0
    for g_idx, (_title, group) in enumerate(groups):
        if g_idx > 0:
            total_h += sec_gap
        if show_hdr:
            total_h += hdr_h + gap
        pairs = _embedded_pairs(group)
        for r_idx, (_pair, _is_compact) in enumerate(pairs):
            if r_idx > 0:
                total_h += gap
            total_h += full_h
    tile_w = max(84, int((avail_w - gap) // 2))
    return (2, len(groups), tile_w, full_h, total_h)


def _dungeon_vertical_size(dungeons: List[Dict[str, Any]], scale: float) -> Tuple[int, int]:
    pad = max(3, int(round(4 * scale)))
    w = max(154, int(round(158 * scale)))
    if not dungeons:
        return (w, max(36, 2 * pad + 24))
    groups = _dungeon_era_groups(dungeons)
    show_hdr = len(groups) > 1
    hdr_h = max(12, int(round(14 * scale))) if show_hdr else 0
    row_h = max(34, int(round(38 * scale)))
    row_gap = max(2, int(round(3 * scale)))
    sec_gap = max(5, int(round(6 * scale)))
    h = 2 * pad
    for g_idx, (_title, group) in enumerate(groups):
        if g_idx > 0:
            h += sec_gap
        if show_hdr:
            h += hdr_h + row_gap
        h += len(group) * row_h + max(0, len(group) - 1) * row_gap
    return (w, max(38, h))


def _dungeon_horizontal_tile_w(entry: Dict[str, Any], scale: float) -> int:
    _sec_font, hdr_font, val_font, ico_sz = _dungeon_fonts_and_icon_sz(scale)
    name_txt = str(entry.get("label") or entry.get("abbr") or entry.get("dungeon") or "")
    title_w = math.ceil(QFontMetricsF(hdr_font).horizontalAdvance(name_txt)) + max(10.0, 12.0 * scale)
    items_w = _measure_dungeon_items_width(entry, scale, val_font, ico_sz) + max(10.0, 12.0 * scale)
    return max(int(round(46 * scale)), int(math.ceil(max(title_w, items_w))))


def _dungeon_horizontal_size(dungeons: List[Dict[str, Any]], scale: float) -> Tuple[int, int]:
    pad = max(3, int(round(4 * scale)))
    tile_h = max(36, int(round(40 * scale)))
    hdr_h = max(11, int(round(12 * scale)))
    gap = max(2, int(round(3 * scale)))
    sep_w = max(8, int(round(10 * scale)))
    if not dungeons:
        return (max(220, int(round(240 * scale))), 2 * pad + hdr_h + gap + tile_h)
    groups = _dungeon_era_groups(dungeons)
    total_w = 2 * pad
    for g_idx, (_title, group) in enumerate(groups):
        if g_idx > 0:
            total_w += sep_w
        gw = sum(_dungeon_horizontal_tile_w(d, scale) for d in group) + max(0, len(group) - 1) * gap
        total_w += gw
    total_h = 2 * pad + (hdr_h + gap if len(groups) > 1 else 0) + tile_h
    return (max(180, total_w), max(42, total_h))


def _paint_dungeon_groups(
    p: QPainter,
    dungeons: List[Dict[str, Any]],
    x0: int,
    y0: int,
    avail_w: int,
    scale: float,
    search_dirs: List[Path],
    draw_text_fn,
) -> int:
    if not dungeons:
        return 0
    tb, tbd, ta, tt = _canvas_theme_tuple(p)
    sec_font, hdr_font, val_font, ico_sz = _dungeon_fonts_and_icon_sz(scale)
    groups = _dungeon_era_groups(dungeons)
    show_hdr = len(groups) > 1
    hdr_h = max(11, int(round(12 * scale))) if show_hdr else 0
    gap = max(2, int(round(3 * scale)))
    sec_gap = max(4, int(round(5 * scale)))
    full_h = max(32, int(round(36 * scale)))
    tile_w = max(84, int((avail_w - gap) // 2))
    shadow_c = QColor(getattr(game_overlay, "SHADOW", "#101010"))
    adult_c = QColor("#e8c36b")
    cur_y = y0
    for g_idx, (title, group) in enumerate(groups):
        if g_idx > 0:
            cur_y += sec_gap
        if show_hdr:
            hdr_col = ta if title == "CHILD" else adult_c
            draw_text_fn(p, QRectF(x0 + 2, cur_y, 50 * scale, hdr_h), title, hdr_col, shadow_c, sec_font, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            p.save()
            p.setPen(QPen(QColor(hdr_col.red(), hdr_col.green(), hdr_col.blue(), 110), 1.0))
            lx1 = x0 + max(30.0, 38.0 * scale)
            ly = cur_y + hdr_h * 0.52
            p.drawLine(QPointF(lx1, ly), QPointF(x0 + avail_w - 2, ly))
            p.restore()
            cur_y += hdr_h + gap
        pairs = _embedded_pairs(group)
        for r_idx, (pair, _is_compact) in enumerate(pairs):
            if r_idx > 0:
                cur_y += gap
            for c_idx, entry in enumerate(pair):
                w_here = avail_w if len(pair) == 1 else tile_w
                tx = x0 + c_idx * (tile_w + gap)
                _draw_two_row_dungeon_tile(
                    p, entry, float(tx), float(cur_y), float(w_here), float(full_h),
                    scale, search_dirs, draw_text_fn, tb, tbd, ta, tt, hdr_font, val_font, ico_sz,
                )
            cur_y += full_h
    return cur_y - y0


def _paint_dungeons_vertical(p: QPainter, dungeons: List[Dict[str, Any]], w: int, scale: float, search_dirs: List[Path], draw_text_fn) -> None:
    if not dungeons:
        return
    tb, tbd, ta, tt = _canvas_theme_tuple(p)
    sec_font, hdr_font, val_font, ico_sz = _dungeon_fonts_and_icon_sz(scale)
    pad = max(3, int(round(4 * scale)))
    groups = _dungeon_era_groups(dungeons)
    show_hdr = len(groups) > 1
    hdr_h = max(12, int(round(14 * scale))) if show_hdr else 0
    row_h = max(34, int(round(38 * scale)))
    row_gap = max(2, int(round(3 * scale)))
    sec_gap = max(5, int(round(6 * scale)))
    avail_w = w - 2 * pad
    shadow_c = QColor(getattr(game_overlay, "SHADOW", "#101010"))
    adult_c = QColor("#e8c36b")
    cur_y = pad
    for g_idx, (title, group) in enumerate(groups):
        if g_idx > 0:
            cur_y += sec_gap
        if show_hdr:
            hdr_col = ta if title == "CHILD" else adult_c
            draw_text_fn(p, QRectF(pad + 2, cur_y, 54 * scale, hdr_h), title, hdr_col, shadow_c, sec_font, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            p.save()
            p.setPen(QPen(QColor(hdr_col.red(), hdr_col.green(), hdr_col.blue(), 115), 1.0))
            p.drawLine(QPointF(pad + max(36.0, 40.0 * scale), cur_y + hdr_h * 0.52), QPointF(w - pad - 2, cur_y + hdr_h * 0.52))
            p.restore()
            cur_y += hdr_h + row_gap
        for r_idx, entry in enumerate(group):
            ty = cur_y + r_idx * (row_h + row_gap)
            _draw_two_row_dungeon_tile(
                p, entry, float(pad), float(ty), float(avail_w), float(row_h),
                scale, search_dirs, draw_text_fn, tb, tbd, ta, tt, hdr_font, val_font, ico_sz,
                alt_alpha=140 if r_idx % 2 == 0 else 108,
            )
        cur_y += len(group) * row_h + max(0, len(group) - 1) * row_gap


def _paint_dungeons_horizontal(p: QPainter, dungeons: List[Dict[str, Any]], scale: float, search_dirs: List[Path], draw_text_fn) -> None:
    if not dungeons:
        return
    tb, tbd, ta, tt = _canvas_theme_tuple(p)
    sec_font, hdr_font, val_font, ico_sz = _dungeon_fonts_and_icon_sz(scale)
    pad = max(3, int(round(4 * scale)))
    tile_h = max(36, int(round(40 * scale)))
    hdr_h = max(11, int(round(12 * scale)))
    gap = max(2, int(round(3 * scale)))
    sep_w = max(8, int(round(10 * scale)))
    groups = _dungeon_era_groups(dungeons)
    show_hdr = len(groups) > 1
    shadow_c = QColor(getattr(game_overlay, "SHADOW", "#101010"))
    adult_c = QColor("#e8c36b")
    cur_x = pad
    tile_y = pad + (hdr_h + gap if show_hdr else 0)
    for g_idx, (title, group) in enumerate(groups):
        if g_idx > 0:
            p.save()
            p.setPen(QPen(QColor(tbd.red(), tbd.green(), tbd.blue(), 155), 1.0))
            sx_line = cur_x + sep_w * 0.5
            p.drawLine(QPointF(sx_line, pad + 2), QPointF(sx_line, tile_y + tile_h - 2))
            p.restore()
            cur_x += sep_w
        gw = sum(_dungeon_horizontal_tile_w(d, scale) for d in group) + max(0, len(group) - 1) * gap
        if show_hdr:
            hdr_col = ta if title == "CHILD" else adult_c
            draw_text_fn(p, QRectF(cur_x + 2, pad, gw - 4, hdr_h), title, hdr_col, shadow_c, sec_font, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        tx = cur_x
        for entry in group:
            tw = _dungeon_horizontal_tile_w(entry, scale)
            _draw_two_row_dungeon_tile(
                p, entry, float(tx), float(tile_y), float(tw), float(tile_h),
                scale, search_dirs, draw_text_fn, tb, tbd, ta, tt, hdr_font, val_font, ico_sz,
            )
            tx += tw + gap
        cur_x += gw


def _make_heart_path(hx: float, hy: float, hsz: float) -> QPainterPath:
    hpath = QPainterPath()
    cxh = hx + hsz * 0.5
    hpath.moveTo(cxh, hy + hsz * 0.92)
    hpath.cubicTo(hx + hsz * 0.02, hy + hsz * 0.58, hx, hy + hsz * 0.14, hx + hsz * 0.28, hy + hsz * 0.08)
    hpath.cubicTo(hx + hsz * 0.42, hy + hsz * 0.05, cxh, hy + hsz * 0.22, cxh, hy + hsz * 0.28)
    hpath.cubicTo(cxh, hy + hsz * 0.22, hx + hsz * 0.58, hy + hsz * 0.05, hx + hsz * 0.72, hy + hsz * 0.08)
    hpath.cubicTo(hx + hsz, hy + hsz * 0.14, hx + hsz * 0.98, hy + hsz * 0.58, cxh, hy + hsz * 0.92)
    hpath.closeSubpath()
    return hpath


def _has_vitals_content(model: Dict[str, Any], sections: Dict[str, bool]) -> bool:
    if any(sections.get(k, True) for k in ("hearts", "magic", "skulltulas", "heart_pieces", "rupees", "checks", "dpad")):
        return True
    return bool(model.get("souls")) and bool(sections.get("souls", True))


def _heart_grid_metrics(model: Dict[str, Any], avail_w: int, scale: float) -> Tuple[int, int, float, float, int]:
    hearts_n = max(3, min(20, int(model.get("hearts") or 3)))
    max_life = max(hearts_n * 4, int(model.get("max_life") or (hearts_n * 4)))
    n_hearts = max(3, min(20, max_life // 4))
    rows = 2 if n_hearts > 10 else 1
    gap = max(1.5, 2.5 * scale)
    sz = min(max(8.0, 17.0 * scale), max(6.0, (float(avail_w) - 9.0 * gap) / 10.0))
    total_h = int(round(rows * sz + (rows - 1) * gap))
    return (n_hearts, rows, sz, gap, max(8, total_h))


def _draw_dynamic_hearts(p: QPainter, model: Dict[str, Any], x0: float, y0: float, avail_w: int, scale: float) -> int:
    n_hearts, _rows, sz, gap, total_h = _heart_grid_metrics(model, avail_w, scale)
    max_life = max(n_hearts * 4, int(model.get("max_life") or (n_hearts * 4)))
    cur_life = max(0, min(max_life, int(model.get("life") if "life" in model else max_life)))
    dbl_def = bool(model.get("double_defense"))
    outline_col = QColor("#ffffff") if dbl_def else QColor("#f2b8c2")
    outline_w = max(1.1, 1.5 * scale) if dbl_def else max(0.8, 1.0 * scale)
    for i in range(n_hearts):
        r = i // 10
        c = i % 10
        hx = x0 + c * (sz + gap)
        hy = y0 + r * (sz + gap)
        q_val = max(0, min(4, cur_life - i * 4))
        hpath = _make_heart_path(hx, hy, sz)
        p.save()
        p.setClipPath(hpath)
        p.fillRect(QRectF(hx, hy, sz, sz), QColor(36, 26, 30, 195))
        if q_val >= 4:
            p.fillRect(QRectF(hx, hy, sz, sz), QColor("#e03e52"))
        elif q_val > 0:
            half = sz * 0.5
            quads = (
                QRectF(hx, hy, half, half),
                QRectF(hx, hy + half, half, half + 1.0),
                QRectF(hx + half, hy + half, half + 1.0, half + 1.0),
                QRectF(hx + half, hy, half + 1.0, half),
            )
            for qi in range(q_val):
                p.fillRect(quads[qi], QColor("#e03e52"))
        p.restore()
        p.save()
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(outline_col if q_val > 0 or dbl_def else QColor(125, 132, 140, 170), outline_w))
        p.drawPath(hpath)
        p.restore()
    return total_h


def _draw_health_bar(p: QPainter, model: Dict[str, Any], x0: float, y0: float, avail_w: int, bar_h: int, scale: float, draw_text_fn, val_font: QFont) -> int:
    _tb, _tbd, _ta, text_c = _canvas_theme_tuple(p)
    shadow_c = QColor(getattr(game_overlay, "SHADOW", "#101010"))
    ico_sz = max(8, int(round(13 * scale)))
    ico_gap = max(3.0, 4.5 * scale)
    hearts_n = max(3, int(model.get("hearts") or 3))
    max_life = max(hearts_n * 4, int(model.get("max_life") or (hearts_n * 4)))
    cur_life = max(0, min(max_life, int(model.get("life") if "life" in model else max_life)))
    dbl_def = bool(model.get("double_defense"))
    ratio = float(cur_life) / float(max(1, max_life))
    hy = y0 + (bar_h - ico_sz) / 2.0
    hpath = _make_heart_path(x0, hy, float(ico_sz))
    p.save()
    p.setBrush(QColor("#e03e52"))
    p.setPen(QPen(QColor("#ffffff" if dbl_def else "#ffd6dc"), max(1.1, 1.3 * scale) if dbl_def else max(0.9, 1.0 * scale)))
    p.drawPath(hpath)
    p.restore()
    bx = x0 + ico_sz + ico_gap
    bw = max(32.0, float(avail_w) - ico_sz - ico_gap)
    bh = max(7.0, bar_h - 3.0)
    by = y0 + (bar_h - bh) / 2.0
    rad = bh * 0.42
    p.save()
    p.setBrush(QColor(24, 18, 22, 185))
    p.setPen(QPen(QColor("#ffffff" if dbl_def else "#d98896"), max(1.2, 1.6 * scale) if dbl_def else 1.0))
    p.drawRoundedRect(QRectF(bx, by, bw, bh), rad, rad)
    if ratio > 0.0:
        fill_col = QColor("#e03e52" if ratio > 0.5 else ("#e8923a" if ratio > 0.25 else "#ff3b3b"))
        fw = max(bh * 0.6, (bw - 2.0) * ratio)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(fill_col)
        p.drawRoundedRect(QRectF(bx + 1.0, by + 1.0, min(bw - 2.0, fw), bh - 2.0), max(2.0, rad - 1.0), max(2.0, rad - 1.0))
    p.restore()
    cur_h = round(cur_life / 4.0, 2)
    max_h = max_life // 4
    cur_s = str(int(cur_h)) if abs(cur_h - round(cur_h)) < 0.01 else f"{cur_h:g}"
    hp_lbl = f"{cur_s}/{max_h}" + (" 2xDEF" if dbl_def else "")
    draw_text_fn(p, QRectF(bx + 4.0, y0, bw - 8.0, bar_h), hp_lbl, text_c, shadow_c, val_font, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    return bar_h


def _draw_magic_bar(p: QPainter, model: Dict[str, Any], x0: float, y0: float, avail_w: int, bar_h: int, scale: float, search_dirs: List[Path], draw_text_fn, small_font: QFont, val_font: QFont) -> int:
    _tb, _tbd, _ta, text_c = _canvas_theme_tuple(p)
    shadow_c = QColor(getattr(game_overlay, "SHADOW", "#101010"))
    missing_c = QColor(getattr(game_overlay, "MISSING_FG", "#9aa4ad"))
    ico_sz = max(8, int(round(13 * scale)))
    ico_gap = max(3.0, 4.5 * scale)
    mlvl = max(0, min(2, int(model.get("magic_level") or 0)))
    max_mp = int(model.get("max_magic") or (96 if mlvl >= 2 else (48 if mlvl == 1 else 0)))
    cur_mp = max(0, min(max_mp, int(model.get("magic") if "magic" in model else max_mp))) if max_mp > 0 else 0
    m_tok = "Item_FairyBless_MPDouble" if mlvl >= 2 else "Item_FairyBless_MP"
    m_pm = _resolve_hud_icon(m_tok, search_dirs, ico_sz, mlvl > 0)
    if not m_pm.isNull():
        p.drawPixmap(int(round(x0)), int(round(y0 + (bar_h - m_pm.height()) / 2.0)), m_pm)
    else:
        draw_text_fn(p, QRectF(x0, y0, ico_sz + 2, bar_h), "MP", QColor("#4fd1ff" if mlvl >= 2 else ("#46d67a" if mlvl == 1 else missing_c)), shadow_c, small_font, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    bx = x0 + ico_sz + ico_gap
    full_bw = max(32.0, float(avail_w) - ico_sz - ico_gap)
    bw = full_bw if mlvl >= 2 else max(28.0, full_bw * 0.56)
    bh = max(7.0, bar_h - 3.0)
    by = y0 + (bar_h - bh) / 2.0
    rad = bh * 0.42
    p.save()
    p.setBrush(QColor(16, 24, 28, 185))
    if mlvl >= 2:
        p.setPen(QPen(QColor("#b8eeff"), max(1.3, 1.7 * scale)))
    elif mlvl == 1:
        p.setPen(QPen(QColor("#8ee0a8"), 1.0))
    else:
        p.setPen(QPen(QColor(130, 140, 148, 120), 1.0))
    p.drawRoundedRect(QRectF(bx, by, bw, bh), rad, rad)
    if max_mp > 0 and cur_mp > 0:
        m_ratio = float(cur_mp) / float(max_mp)
        m_fill = QColor("#2eb8ff" if mlvl >= 2 else "#38c96b")
        fw = max(bh * 0.5, (bw - 2.0) * m_ratio)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(m_fill)
        p.drawRoundedRect(QRectF(bx + 1.0, by + 1.0, min(bw - 2.0, fw), bh - 2.0), max(2.0, rad - 1.0), max(2.0, rad - 1.0))
    p.restore()
    if mlvl >= 2:
        draw_text_fn(p, QRectF(bx + 4.0, y0, bw - 8.0, bar_h), "2x", QColor("#d4f4ff"), shadow_c, val_font, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        draw_text_fn(p, QRectF(bx + 4.0, y0, bw - 8.0, bar_h), f"{cur_mp}/{max_mp}", text_c, shadow_c, val_font, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    elif mlvl == 1:
        draw_text_fn(p, QRectF(bx + 4.0, y0, bw - 8.0, bar_h), f"{cur_mp}/{max_mp}", text_c, shadow_c, val_font, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    else:
        draw_text_fn(p, QRectF(bx + 4.0, y0, bw - 8.0, bar_h), "—", missing_c, shadow_c, val_font, Qt.AlignmentFlag.AlignCenter)
    return bar_h


def _draw_counters_row(p: QPainter, model: Dict[str, Any], sections: Dict[str, bool], x0: int, y: int, avail_w: int, line: int, scale: float, search_dirs: List[Path], draw_text_fn, small_font: QFont, bold_font: QFont) -> None:
    shadow_c = QColor(getattr(game_overlay, "SHADOW", "#101010"))
    missing_c = QColor(getattr(game_overlay, "MISSING_FG", "#9aa4ad"))
    stat_ico = max(8, int(round(13 * scale)))
    c_gap = max(2.0, 3.0 * scale)
    p.setFont(bold_font)
    fm_bold = p.fontMetrics()
    counter_widgets = []
    if sections.get("skulltulas", True):
        skulls = max(0, int(model.get("skulltulas") or 0))
        gs_txt = str(skulls)
        gs_tw = fm_bold.horizontalAdvance(gs_txt)
        gs_pm = _resolve_hud_icon("Item_Token_Gold", search_dirs, stat_ico, skulls > 0)
        gs_iw = float(gs_pm.width()) if not gs_pm.isNull() else float(16 * scale)

        def _draw_gs(bx: float, _gs=skulls, _txt=gs_txt, _pm=gs_pm, _iw=gs_iw, _tw=gs_tw, _y=y) -> None:
            if not _pm.isNull():
                p.drawPixmap(int(round(bx)), int(round(_y + (line - _pm.height()) / 2.0)), _pm)
            else:
                draw_text_fn(p, QRectF(bx, _y, _iw + 4, line), "GS", QColor("#e6c253"), shadow_c, small_font, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            draw_text_fn(p, QRectF(bx + _iw + c_gap, _y, _tw + 6.0, line), _txt, QColor("#e6c253") if _gs > 0 else missing_c, shadow_c, bold_font, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)

        counter_widgets.append(("skulltulas", gs_iw + c_gap + gs_tw, _draw_gs))
    if sections.get("heart_pieces", True):
        hp = max(0, int(model.get("heart_pieces") or 0)) % 4
        hp_txt = f"{hp}/4"
        hp_tw = fm_bold.horizontalAdvance(hp_txt)
        hp_ico = float(stat_ico)

        def _draw_hp(bx: float, _hp=hp, _txt=hp_txt, _ico=hp_ico, _tw=hp_tw, _y=y) -> None:
            hy = _y + (line - _ico) / 2.0
            cxh = bx + _ico * 0.5
            hpath = _make_heart_path(bx, hy, _ico)
            p.save()
            p.setClipPath(hpath)
            p.fillRect(QRectF(bx, hy, _ico, _ico), QColor(52, 58, 64, 195))
            half_h = _ico * 0.5
            quads = (QRectF(bx + half_h, hy, half_h + 1.0, half_h), QRectF(bx + half_h, hy + half_h, half_h + 1.0, half_h + 1.0), QRectF(bx, hy + half_h, half_h, half_h + 1.0), QRectF(bx, hy, half_h, half_h))
            for q_idx in range(_hp):
                p.fillRect(quads[q_idx], QColor("#e8566a"))
            p.setPen(QPen(QColor(16, 16, 16, 180), max(0.8, 0.9 * scale)))
            p.drawLine(QPointF(cxh, hy), QPointF(cxh, hy + _ico))
            p.drawLine(QPointF(bx, hy + half_h), QPointF(bx + _ico, hy + half_h))
            p.restore()
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor("#f5d6db") if _hp > 0 else missing_c, max(1.0, 1.1 * scale)))
            p.drawPath(hpath)
            draw_text_fn(p, QRectF(bx + _ico + c_gap, _y, _tw + 6.0, line), _txt, QColor("#f2798a") if _hp > 0 else missing_c, shadow_c, bold_font, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)

        counter_widgets.append(("heart_pieces", hp_ico + c_gap + hp_tw, _draw_hp))
    if sections.get("rupees", True):
        rupees = max(0, int(model.get("rupees") or 0))
        rp_txt = str(rupees)
        rp_tw = fm_bold.horizontalAdvance(rp_txt)
        rp_pm = _resolve_hud_icon("Obj_Rupee_Green", search_dirs, stat_ico, rupees > 0)
        rp_iw = float(rp_pm.width()) if not rp_pm.isNull() else float(12 * scale)

        def _draw_rp(bx: float, _rp=rupees, _txt=rp_txt, _pm=rp_pm, _iw=rp_iw, _tw=rp_tw, _y=y) -> None:
            if not _pm.isNull():
                p.drawPixmap(int(round(bx)), int(round(_y + (line - _pm.height()) / 2.0)), _pm)
            else:
                draw_text_fn(p, QRectF(bx, _y, _iw + 2, line), "◆", QColor("#5ce08e"), shadow_c, small_font, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            draw_text_fn(p, QRectF(bx + _iw + c_gap, _y, _tw + 6.0, line), _txt, QColor("#5ce08e") if _rp > 0 else missing_c, shadow_c, bold_font, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)

        counter_widgets.append(("rupees", rp_iw + c_gap + rp_tw, _draw_rp))
    n_cw = len(counter_widgets)
    if n_cw == 1:
        cname, cw, cdraw = counter_widgets[0]
        if cname == "rupees":
            cdraw(float(x0 + avail_w) - cw)
        elif cname == "heart_pieces":
            cdraw(float(x0) + (avail_w - cw) / 2.0)
        else:
            cdraw(float(x0))
    elif n_cw > 1:
        total_cw = sum(cw for _, cw, _ in counter_widgets)
        step_gap = max(4.0, (float(avail_w) - total_cw) / float(n_cw - 1))
        cx_cur = float(x0)
        for idx_c, (_cname, cw, cdraw) in enumerate(counter_widgets):
            if idx_c == n_cw - 1:
                cx_cur = max(cx_cur, float(x0 + avail_w) - cw)
            cdraw(cx_cur)
            cx_cur += cw + step_gap


def _dpad_widget_metrics(scale: float) -> Tuple[int, int, int, int, int]:
    """Return ``(tile, gap, caption_h, total_w, total_h)`` for the compact D-pad quick-swap cross."""
    tile = max(16, int(round(20 * scale)))
    gap = max(1, int(round(2 * scale)))
    cap_h = max(10, int(round(13 * scale)))
    cross_w = 3 * tile + 2 * gap
    total_w = max(cross_w, int(round(78 * scale)))
    total_h = cross_w + max(2, int(round(2 * scale))) + cap_h
    return (tile, gap, cap_h, total_w, total_h)


def _paint_dpad_widget(
    p: QPainter,
    model: Dict[str, Any],
    x0: float,
    y0: float,
    avail_w: int,
    scale: float,
    search_dirs: List[Path],
    draw_text_fn,
) -> int:
    """Draw the always-visible D-pad quick-swap cross with dual-purpose ``2x`` indicators."""
    _tb, border_c, accent_c, text_c = _canvas_theme_tuple(p)
    shadow_c = QColor(getattr(game_overlay, "SHADOW", "#101010"))
    missing_c = QColor(getattr(game_overlay, "MISSING_FG", "#64748b"))
    gold_c = QColor("#fcd34d")
    dpad = model.get("dpad") if isinstance(model, dict) and isinstance(model.get("dpad"), dict) else {}

    tile, gap, cap_h, _min_w, total_h = _dpad_widget_metrics(scale)
    cross_w = 3 * tile + 2 * gap
    cx0 = float(x0) + max(0.0, (float(avail_w) - cross_w) * 0.5)
    cy0 = float(y0)

    tiny_font = QFont()
    tiny_font.setPointSizeF(max(4.6, 5.8 * scale))
    tiny_font.setBold(True)
    cap_font = QFont()
    cap_font.setPointSizeF(max(5.0, 6.2 * scale))
    cap_font.setBold(True)

    # Center D-pad hub with subtle cross indicator
    hub_x = cx0 + tile + gap
    hub_y = cy0 + tile + gap
    hub_r = QRectF(hub_x, hub_y, tile, tile)
    p.save()
    p.setBrush(QColor(24, 32, 44, 215))
    p.setPen(QPen(QColor(border_c.red(), border_c.green(), border_c.blue(), 170), 1.0))
    p.drawRoundedRect(hub_r, max(2.0, 2.5 * scale), max(2.0, 2.5 * scale))
    p.restore()
    draw_text_fn(p, hub_r, "D", QColor(148, 163, 184), shadow_c, tiny_font, Qt.AlignmentFlag.AlignCenter)

    slot_specs = (
        ("up", hub_x, cy0, "↑", "Msk"),
        ("down", hub_x, cy0 + 2 * (tile + gap), "↓", "Bt"),
        ("left", cx0, hub_y, "←", "Oc"),
        ("right", cx0 + 2 * (tile + gap), hub_y, "→", "Trd"),
    )
    ic_sz = max(12, tile - max(3, int(round(4 * scale))))
    for side, sx, sy, arrow, fallback in slot_specs:
        info = dpad.get(side) if isinstance(dpad.get(side), dict) else {}
        owned = int(info.get("owned") or 0)
        active = bool(info.get("active"))
        actor = str(info.get("actor") or "")
        dual = bool(info.get("dual"))
        r = QRectF(sx, sy, tile, tile)

        p.save()
        if active:
            p.setBrush(QColor(accent_c.red(), accent_c.green(), accent_c.blue(), 58))
            p.setPen(QPen(accent_c, max(1.3, 1.6 * scale)))
        elif owned > 0:
            p.setBrush(QColor(18, 25, 35, 220))
            p.setPen(QPen(QColor(border_c.red(), border_c.green(), border_c.blue(), 220), 1.0))
        else:
            p.setBrush(QColor(14, 19, 27, 175))
            p.setPen(QPen(QColor(border_c.red(), border_c.green(), border_c.blue(), 125), 1.0))
        p.drawRoundedRect(r, max(2.0, 3.0 * scale), max(2.0, 3.0 * scale))
        p.restore()

        pm = _resolve_hud_icon_candidates((actor,), search_dirs, ic_sz, owned=(owned > 0)) if actor else QPixmap()
        if not pm.isNull():
            px = int(round(sx + (tile - pm.width()) * 0.5))
            py = int(round(sy + (tile - pm.height()) * 0.5))
            p.drawPixmap(px, py, pm)
        else:
            fg = text_c if owned > 0 else missing_c
            draw_text_fn(p, r, arrow if owned == 0 else fallback, fg, shadow_c, tiny_font, Qt.AlignmentFlag.AlignCenter)

        # Dual-purpose "2x" badge on Up, Down, Right (gold when multiple items / trade ready, muted otherwise)
        if dual:
            dual_ready = (owned >= 2) or (side == "right" and owned >= 1)
            badge_c = gold_c if dual_ready else QColor(148, 163, 184, 185)
            draw_text_fn(
                p,
                QRectF(sx + 1, sy - 1, tile - 2, max(8.0, tile * 0.55)),
                "2x",
                badge_c,
                shadow_c,
                tiny_font,
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop,
            )

        # Trade slot counter pip (e.g. 2/3) on Right
        if side == "right" and owned > 0:
            idx_v = int(info.get("index") or 0)
            cnt_txt = f"{idx_v}/{owned}" if idx_v > 0 else f"{owned}"
            draw_text_fn(
                p,
                QRectF(sx + 1, sy + tile * 0.42, tile - 2, tile * 0.58),
                cnt_txt,
                accent_c if active else text_c,
                shadow_c,
                tiny_font,
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom,
            )

    # Bottom caption: shows live equipped trade item (critical in Pro/Master UI where top-right button is hidden)
    right_info = dpad.get("right") if isinstance(dpad.get("right"), dict) else {}
    r_lbl = str(right_info.get("label") or "Trade")
    r_owned = int(right_info.get("owned") or 0)
    r_idx = int(right_info.get("index") or 0)
    if right_info.get("active") and r_owned > 0:
        cap_txt = f"→ {r_lbl} ({r_idx}/{r_owned})" if r_owned > 1 else f"→ {r_lbl}"
        cap_col = accent_c
    elif r_owned > 0:
        cap_txt = f"→2x {r_lbl} ({r_owned})"
        cap_col = gold_c
    else:
        cap_txt = "↑↓→ 2x swap"
        cap_col = QColor(148, 163, 184)
    cap_r = QRectF(x0, cy0 + cross_w + max(1.0, 2.0 * scale), avail_w, cap_h)
    draw_text_fn(p, cap_r, cap_txt, cap_col, shadow_c, cap_font, Qt.AlignmentFlag.AlignCenter)
    return total_h


def _vitals_section_height(model: Dict[str, Any], sections: Dict[str, bool], scale: float, line: int, avail_w: int = 240, health_style: str = "hearts") -> int:
    bar_h = max(8, int(round(15 * scale)))
    bar_gap = max(1, int(round(3 * scale)))
    h = 0
    if sections.get("hearts", True):
        if health_style == "hearts":
            _n, _r, _sz, _g, hh = _heart_grid_metrics(model, avail_w, scale)
            h += hh + bar_gap
        else:
            h += bar_h + bar_gap
    if sections.get("magic", True):
        h += bar_h + bar_gap
    if any(sections.get(k, True) for k in ("skulltulas", "heart_pieces", "rupees")):
        h += line
    if model.get("souls") and sections.get("souls", True):
        h += line
    if sections.get("checks", True):
        h += line
    fg = model.get("forging") if isinstance(model, dict) else None
    if isinstance(fg, dict) and fg.get("enabled"):
        h += line
    if sections.get("dpad", True):
        h += bar_gap + _dpad_widget_metrics(scale)[4]
    return h


def _paint_vitals_section(
    p: QPainter,
    model: Dict[str, Any],
    sections: Dict[str, bool],
    x0: int,
    y0: int,
    avail_w: int,
    scale: float,
    line: int,
    search_dirs: List[Path],
    draw_text_fn,
    health_style: str = "hearts",
) -> int:
    _tb, _tbd, accent_c, text_c = _canvas_theme_tuple(p)
    shadow_c = QColor(getattr(game_overlay, "SHADOW", "#101010"))
    small_font = QFont()
    small_font.setPointSizeF(max(5.2, 6.6 * scale))
    small_font.setBold(True)
    val_font = QFont()
    val_font.setPointSizeF(max(5.6, 7.4 * scale))
    val_font.setBold(True)
    bold_font = QFont()
    bold_font.setPointSizeF(max(6.0, 9.0 * scale))
    bold_font.setBold(True)
    bar_h = max(8, int(round(15 * scale)))
    bar_gap = max(1, int(round(3 * scale)))
    y = y0
    if sections.get("hearts", True):
        if health_style == "hearts":
            y += _draw_dynamic_hearts(p, model, float(x0), float(y), avail_w, scale) + bar_gap
        else:
            y += _draw_health_bar(p, model, float(x0), float(y), avail_w, bar_h, scale, draw_text_fn, val_font) + bar_gap
    if sections.get("magic", True):
        y += _draw_magic_bar(p, model, float(x0), float(y), avail_w, bar_h, scale, search_dirs, draw_text_fn, small_font, val_font) + bar_gap
    if any(sections.get(k, True) for k in ("skulltulas", "heart_pieces", "rupees")):
        _draw_counters_row(p, model, sections, x0, y, avail_w, line, scale, search_dirs, draw_text_fn, small_font, bold_font)
        y += line

    def _draw_count(name: str, done_v: int, total_v: int) -> None:
        nonlocal y
        row_r = QRectF(x0, y, avail_w, line)
        draw_text_fn(p, row_r, name, text_c, shadow_c, bold_font, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        draw_text_fn(p, row_r, f"{done_v}/{total_v}", accent_c, shadow_c, bold_font, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        y += line

    souls = model.get("souls")
    if souls and sections.get("souls", True):
        _draw_count("Souls", int(souls[0]), int(souls[1]))
    if sections.get("checks", True):
        _draw_count("Checks", int(model.get("done") or 0), int(model.get("total") or 0))
    fg = model.get("forging") if isinstance(model, dict) else None
    if isinstance(fg, dict) and fg.get("enabled"):
        crafted_n = int(fg.get("crafted_count") or 0)
        total_n = int(fg.get("total_recipes") or 0)
        ready_now_n = int(fg.get("ready_now_count") or 0)
        waiting_n = int(fg.get("waiting_ready_count") or 0)
        held_n = int(fg.get("held_count") or 0)
        ic_sz = max(10, line - 2)
        fg_pm = _resolve_hud_icon_candidates(
            ("Forge_Biggoron", "Forge_Medigoron"),
            search_dirs,
            ic_sz,
            owned=bool(ready_now_n > 0 or crafted_n > 0 or held_n > 0),
        )
        txt_x = float(x0)
        txt_w = float(avail_w)
        if not fg_pm.isNull():
            p.drawPixmap(int(round(x0)), int(round(y + (line - fg_pm.height()) * 0.5)), fg_pm)
            shift = fg_pm.width() + max(3, int(round(4 * scale)))
            txt_x += shift
            txt_w = max(20.0, avail_w - shift)
        row_r = QRectF(txt_x, y, txt_w, line)
        if ready_now_n > 0:
            draw_text_fn(p, row_r, "Forge Ready", QColor("#4ade80"), shadow_c, bold_font, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            draw_text_fn(p, row_r, f"{ready_now_n} ready · {crafted_n}/{total_n}", QColor("#4ade80"), shadow_c, bold_font, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        elif waiting_n > 0:
            draw_text_fn(p, row_r, "Forge Wait", QColor("#fcd34d"), shadow_c, bold_font, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            draw_text_fn(p, row_r, f"{waiting_n} need fee/card · {crafted_n}/{total_n}", QColor("#fcd34d"), shadow_c, bold_font, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        else:
            draw_text_fn(p, row_r, "Forge", text_c, shadow_c, bold_font, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            draw_text_fn(p, row_r, f"{crafted_n}/{total_n} · {held_n}p", accent_c, shadow_c, bold_font, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        y += line
    if sections.get("dpad", True):
        y += bar_gap
        y += _paint_dpad_widget(p, model, float(x0), float(y), avail_w, scale, search_dirs, draw_text_fn)
    return y - y0


def _stats_horizontal_size(model: Dict[str, Any], sections: Dict[str, bool], scale: float, health_style: str = "hearts") -> Tuple[int, int]:
    pad = max(3, int(round(5 * scale)))
    bar_h = max(8, int(round(15 * scale)))
    bar_gap = max(1, int(round(3 * scale)))
    line = max(9, int(round(16 * scale)))
    sep_w = max(6, int(round(12 * scale)))
    has_left = bool(sections.get("hearts", True) or sections.get("magic", True))
    has_cnt = any(sections.get(k, True) for k in ("skulltulas", "heart_pieces", "rupees"))
    has_prog = bool((model.get("souls") and sections.get("souls", True)) or sections.get("checks", True))
    has_right = has_cnt or has_prog
    has_dpad = bool(sections.get("dpad", True))
    left_w = max(96, int(round(196 * scale))) if has_left else 0
    right_w = max(96, int(round(196 * scale))) if has_right else 0
    _dt, _dg, _dc, dpad_w, dpad_h = _dpad_widget_metrics(scale) if has_dpad else (0, 0, 0, 0, 0)
    left_h = 0
    if sections.get("hearts", True):
        if health_style == "hearts":
            _n, _r, _sz, _g, hh = _heart_grid_metrics(model, left_w, scale)
            left_h += hh
        else:
            left_h += bar_h
    if sections.get("magic", True):
        left_h += (bar_gap if left_h > 0 else 0) + bar_h
    right_h = (line if has_cnt else 0) + ((bar_gap if has_cnt else 0) + line if has_prog else 0)
    cols = [cw for cw in (left_w, right_w, dpad_w) if cw > 0]
    w = 2 * pad + sum(cols) + sep_w * max(0, len(cols) - 1)
    h = 2 * pad + max(16, left_h, right_h, dpad_h)
    return (max(120, w), max(22, h))


def _paint_vitals_horizontal(p: QPainter, model: Dict[str, Any], sections: Dict[str, bool], w: int, h: int, scale: float, search_dirs: List[Path], draw_text_fn, health_style: str = "hearts") -> None:
    _tb, border_c, accent_c, text_c = _canvas_theme_tuple(p)
    pad = max(3, int(round(5 * scale)))
    bar_h = max(8, int(round(15 * scale)))
    bar_gap = max(1, int(round(3 * scale)))
    line = max(9, int(round(16 * scale)))
    sep_w = max(6, int(round(12 * scale)))
    shadow_c = QColor(getattr(game_overlay, "SHADOW", "#101010"))
    small_font = QFont()
    small_font.setPointSizeF(max(5.2, 6.6 * scale))
    small_font.setBold(True)
    val_font = QFont()
    val_font.setPointSizeF(max(5.6, 7.4 * scale))
    val_font.setBold(True)
    bold_font = QFont()
    bold_font.setPointSizeF(max(5.8, 8.6 * scale))
    bold_font.setBold(True)
    has_left = bool(sections.get("hearts", True) or sections.get("magic", True))
    has_cnt = any(sections.get(k, True) for k in ("skulltulas", "heart_pieces", "rupees"))
    souls = model.get("souls") if sections.get("souls", True) else None
    show_checks = bool(sections.get("checks", True))
    has_prog = bool(souls or show_checks)
    has_right = has_cnt or has_prog
    has_dpad = bool(sections.get("dpad", True))
    left_w = max(96, int(round(196 * scale))) if has_left else 0
    _dt, _dg, _dc, dpad_w, dpad_h = _dpad_widget_metrics(scale) if has_dpad else (0, 0, 0, 0, 0)
    cx = pad
    if has_left:
        lh = 0
        if sections.get("hearts", True):
            lh += _heart_grid_metrics(model, left_w, scale)[4] if health_style == "hearts" else bar_h
        if sections.get("magic", True):
            lh += (bar_gap if lh > 0 else 0) + bar_h
        ly = int(round((h - lh) / 2.0))
        if sections.get("hearts", True):
            if health_style == "hearts":
                ly += _draw_dynamic_hearts(p, model, float(cx), float(ly), left_w, scale) + bar_gap
            else:
                ly += _draw_health_bar(p, model, float(cx), float(ly), left_w, bar_h, scale, draw_text_fn, val_font) + bar_gap
        if sections.get("magic", True):
            _draw_magic_bar(p, model, float(cx), float(ly), left_w, bar_h, scale, search_dirs, draw_text_fn, small_font, val_font)
        cx += left_w
    if has_left and (has_right or has_dpad):
        p.save()
        p.setPen(QPen(QColor(border_c.red(), border_c.green(), border_c.blue(), 145), 1.0))
        sx = cx + sep_w * 0.5
        p.drawLine(QPointF(sx, pad + 2), QPointF(sx, h - pad - 2))
        p.restore()
        cx += sep_w
    if has_right:
        rw = max(80, w - cx - pad - ((sep_w + dpad_w) if has_dpad else 0))
        rh = (line if has_cnt else 0) + ((bar_gap if has_cnt else 0) + line if has_prog else 0)
        ry = int(round((h - rh) / 2.0))
        if has_cnt:
            _draw_counters_row(p, model, sections, cx, ry, rw, line, scale, search_dirs, draw_text_fn, small_font, bold_font)
            ry += line + bar_gap
        if has_prog:
            if souls and show_checks:
                half_w = rw * 0.46
                draw_text_fn(p, QRectF(cx, ry, half_w, line), f"Souls {int(souls[0])}/{int(souls[1])}", accent_c, shadow_c, bold_font, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
                draw_text_fn(p, QRectF(cx + rw * 0.48, ry, rw * 0.52, line), f"Checks {int(model.get('done') or 0)}/{int(model.get('total') or 0)}", text_c, shadow_c, bold_font, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            elif souls:
                draw_text_fn(p, QRectF(cx, ry, rw, line), "Souls", text_c, shadow_c, bold_font, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
                draw_text_fn(p, QRectF(cx, ry, rw, line), f"{int(souls[0])}/{int(souls[1])}", accent_c, shadow_c, bold_font, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            elif show_checks:
                draw_text_fn(p, QRectF(cx, ry, rw, line), "Checks", text_c, shadow_c, bold_font, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
                draw_text_fn(p, QRectF(cx, ry, rw, line), f"{int(model.get('done') or 0)}/{int(model.get('total') or 0)}", accent_c, shadow_c, bold_font, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        cx += rw
        if has_dpad:
            p.save()
            p.setPen(QPen(QColor(border_c.red(), border_c.green(), border_c.blue(), 145), 1.0))
            sx = cx + sep_w * 0.5
            p.drawLine(QPointF(sx, pad + 2), QPointF(sx, h - pad - 2))
            p.restore()
            cx += sep_w
    if has_dpad:
        dy = max(float(pad), (h - dpad_h) * 0.5)
        _paint_dpad_widget(p, model, float(cx), dy, max(dpad_w, w - cx - pad), scale, search_dirs, draw_text_fn)


class _HudCanvas(QWidget):
    """Mozencaz v0.8.5 borderless HUD renderer with outlined text and floating icons."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.model: Dict[str, Any] = game_overlay.overlay_model({}, set(), set(), [], {})
        self.scale_factor: float = 1.0
        self.search_dirs: List[Path] = [Path(d) for d in _icon_search_dirs(state_dir() / "icons")]
        self.sections: Dict[str, bool] = {
            "upgrades": True,
            "fairy_rewards": True,
            "rewards": True,
            "songs": True,
            "keys": True,
            "souls": True,
            "rupees": True,
            "skulltulas": True,
            "hearts": True,
            "magic": True,
            "heart_pieces": True,
            "checks": True,
        }
        self.bg_opacity: int = 0
        self.theme_bg: QColor = QColor("#11161d")
        self.theme_border: QColor = QColor("#2b3748")
        self.theme_accent: QColor = QColor("#4fd1c5")
        self.theme_text: QColor = QColor("#f3f6fa")
        self.dungeon_placement: str = "embedded"
        self.stats_placement: str = "embedded"
        self.health_style: str = "hearts"
        self._logical_draw_spec: Optional[Tuple[int, int, float, float]] = None
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._recompute_size()

    @property
    def show_songs(self) -> bool:
        return bool(self.sections.get("songs", True))

    @property
    def show_keys(self) -> bool:
        return bool(self.sections.get("keys", True))

    def _visible_cells(self) -> List[List[Dict[str, Any]]]:
        cells = list(self.model.get("cells") or [])
        if len(cells) < 5:
            if self.sections.get("rewards", True):
                return cells
            return cells[:3]
        out: List[List[Dict[str, Any]]] = list(cells[:2])
        if self.sections.get("upgrades", True):
            out.append(cells[2])
        if self.sections.get("fairy_rewards", True):
            out.append(cells[3])
        if self.sections.get("rewards", True):
            out.append(cells[4])
        return out

    def _has_counter_row(self) -> bool:
        return any(
            self.sections.get(k, True)
            for k in ("skulltulas", "hearts", "heart_pieces", "rupees")
        )

    def set_data(self, model: Dict[str, Any], scale: float, search_dirs: List[Path]) -> None:
        self.model = model
        self.scale_factor = scale
        self.search_dirs = search_dirs
        self._recompute_size()
        self.update()

    def set_sections(self, show_songs=True, show_keys: bool = True, **extra: bool) -> None:
        if isinstance(show_songs, dict):
            for k, v in show_songs.items():
                if k in self.sections:
                    self.sections[k] = bool(v)
        else:
            self.sections["songs"] = bool(show_songs)
            self.sections["keys"] = bool(show_keys)
            for k, v in extra.items():
                if k in self.sections:
                    self.sections[k] = bool(v)
        self._recompute_size()
        self.update()

    def set_bg_opacity(self, pct: int) -> None:
        val = max(0, min(90, int(pct)))
        if val != self.bg_opacity:
            self.bg_opacity = val
            self.update()

    def set_dungeon_placement(self, mode: str) -> None:
        val = mode if mode in ("embedded", "separate") else "embedded"
        if val != self.dungeon_placement:
            self.dungeon_placement = val
            self._recompute_size()
            self.update()

    def _show_embedded_dungeons(self) -> bool:
        return bool(self.sections.get("keys", True)) and self.dungeon_placement == "embedded"

    def set_stats_placement(self, mode: str) -> None:
        val = mode if mode in ("embedded", "separate") else "embedded"
        if val != self.stats_placement:
            self.stats_placement = val
            self._recompute_size()
            self.update()

    def set_health_style(self, style: str) -> None:
        val = style if style in ("hearts", "bar") else "hearts"
        if val != self.health_style:
            self.health_style = val
            self._recompute_size()
            self.update()

    def _show_embedded_stats(self) -> bool:
        return self.stats_placement == "embedded" and _has_vitals_content(self.model, self.sections)

    def _metrics(self) -> Tuple[int, int, int, int]:
        s = max(0.25, min(3.50, float(self.scale_factor or 1.0)))
        base_s = max(0.95, s)
        cell = max(22, int(round(26 * base_s)))
        gap = max(2, int(round(2 * base_s)))
        pad = max(3, int(round(3 * base_s)))
        line = max(12, int(round(15 * base_s)))
        return cell, gap, pad, line

    def _recompute_size(self) -> None:
        s = max(0.25, min(3.50, float(self.scale_factor or 1.0)))
        base_s = max(0.95, s)
        ratio = s / base_s
        cell, gap, pad, line = self._metrics()
        cells = self._visible_cells()
        raw_songs = (self.model.get("songs") or []) if self.sections.get("songs", True) else []
        flat_songs, split_indices = _hud_two_split_songs(raw_songs)
        dungeons = _dungeon_rows_from_model(self.model) if self._show_embedded_dungeons() else []
        cols = max([len(row) for row in cells] + [9])
        lw = 2 * pad + cols * cell + max(0, cols - 1) * gap
        if flat_songs:
            n_songs = len(flat_songs)
            sgap = max(2, int(round(2 * base_s)))
            ggap = max(4, int(round(6 * base_s))) if split_indices else sgap
            total_gaps = max(0, n_songs - 1) * sgap + len(split_indices) * (ggap - sgap)
            min_scell = max(14, int(round(15 * base_s)))
            lw = max(lw, 2 * pad + n_songs * min_scell + total_gaps)
        if dungeons:
            dgap = max(2, int(round(3 * base_s)))
            min_tile_w = max(84, int(round(88 * base_s)))
            lw = max(lw, 2 * pad + 2 * min_tile_w + dgap)
        rows = len(cells)
        lh = 2 * pad + rows * (cell + gap)
        if flat_songs:
            n_songs = len(flat_songs)
            avail_w = lw - 2 * pad
            sgap = max(2, int(round(2 * base_s)))
            ggap = max(4, int(round(6 * base_s))) if split_indices else sgap
            total_gaps = max(0, n_songs - 1) * sgap + len(split_indices) * (ggap - sgap)
            scell = max(14, int((avail_w - total_gaps) // n_songs))
            lh += scell + gap + max(2, int(round(2 * base_s)))
        if dungeons:
            _dc, _dr, _dw, _dh, d_total_h = _dungeon_grid_layout(dungeons, lw - 2 * pad, base_s)
            lh += d_total_h + gap + max(2, int(round(2 * base_s)))
        if self._show_embedded_stats():
            vh = _vitals_section_height(self.model, self.sections, base_s, line, lw - 2 * pad, self.health_style)
            if vh > 0:
                lh += max(3, int(round(4 * base_s))) + vh
        self._logical_draw_spec = (lw, lh, base_s, ratio)
        self.setFixedSize(max(72, int(round(lw * ratio))), max(32, int(round(lh * ratio))))

    @staticmethod
    def _draw_outlined_text(
        p: QPainter,
        rect: QRectF,
        text: str,
        color: QColor,
        shadow: QColor,
        font: QFont,
        flags: Qt.AlignmentFlag,
    ) -> None:
        p.setFont(font)
        p.setPen(shadow)
        for ox, oy in ((-1, 0), (1, 0), (0, -1), (0, 1), (1, 1)):
            p.drawText(rect.translated(ox, oy), flags, text)
        p.setPen(color)
        p.drawText(rect, flags, text)

    def paintEvent(self, _event) -> None:
        spec = self._logical_draw_spec
        if spec is None:
            self._recompute_size()
            spec = self._logical_draw_spec or (self.width(), self.height(), max(0.95, float(self.scale_factor or 1.0)), 1.0)
        lw, _lh, base_s, ratio = spec
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        if self.bg_opacity > 0:
            bg_alpha = int(round(self.bg_opacity * 2.55))
            bd_alpha = min(145, int(round(self.bg_opacity * 1.75)))
            rad = max(3.5, 7.0 * float(self.scale_factor))
            p.setBrush(QColor(self.theme_bg.red(), self.theme_bg.green(), self.theme_bg.blue(), bg_alpha))
            p.setPen(QPen(QColor(self.theme_border.red(), self.theme_border.green(), self.theme_border.blue(), bd_alpha), 1.0))
            p.drawRoundedRect(QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0), rad, rad)
        if ratio < 0.999:
            p.scale(ratio, ratio)

        text_c = self.theme_text
        shadow_c = QColor(getattr(game_overlay, "SHADOW", "#101010"))
        accent_c = self.theme_accent
        missing_c = QColor(getattr(game_overlay, "MISSING_FG", "#9aa4ad"))
        unknown_c = QColor(getattr(game_overlay, "UNKNOWN_FG", "#6e7780"))

        cell, gap, pad, line = self._metrics()
        avail_w = lw - 2 * pad

        abbr_font = QFont()
        abbr_font.setPointSizeF(max(6.5, 8.0 * base_s))
        abbr_font.setBold(True)

        level_font = QFont()
        level_font.setPointSizeF(max(6.0, 7.2 * base_s))
        level_font.setBold(True)

        small_font = QFont()
        small_font.setPointSizeF(max(5.8, 6.6 * base_s))
        small_font.setBold(True)

        y = pad
        cells = self._visible_cells()
        for row in cells:
            row_w = len(row) * cell + max(0, len(row) - 1) * gap
            x = pad + max(0.0, (avail_w - row_w) / 2.0)
            for entry in row:
                state = str(entry.get("state") or "missing")
                owned = state == "owned"
                col_hex = str(entry.get("colour") or "#7da6d8")
                shape = entry.get("shape")
                rect = QRectF(x, y, cell, cell)

                pm = (
                    _resolve_hud_icon(entry.get("icon"), self.search_dirs, cell, owned)
                    if entry.get("icon") and state != "unknown"
                    else QPixmap()
                )
                if not pm.isNull():
                    p.drawPixmap(
                        int(round(x + (cell - pm.width()) / 2.0)),
                        int(round(y + (cell - pm.height()) / 2.0)),
                        pm,
                    )
                    lvl = int(entry.get("level") or 0)
                    max_lvls = int(entry.get("levels") or 1)
                    if owned and max_lvls > 1 and lvl >= 1:
                        lrect = QRectF(x, y, cell - max(1.0, base_s), cell)
                        self._draw_outlined_text(
                            p, lrect, str(lvl), accent_c, shadow_c, level_font,
                            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom,
                        )
                elif shape and state != "unknown":
                    inset = max(3.0, 5.0 * base_s)
                    fill = QColor(col_hex) if owned else QColor(0, 0, 0, 0)
                    edge = text_c if owned else missing_c
                    p.setBrush(QBrush(fill) if owned else Qt.BrushStyle.NoBrush)
                    if shape == "stone":
                        p.setPen(QPen(edge, max(1.2, 1.6 * base_s)))
                        poly = QPolygonF([
                            QPointF(x + cell / 2.0, y + inset),
                            QPointF(x + cell - inset, y + cell / 2.0),
                            QPointF(x + cell / 2.0, y + cell - inset),
                            QPointF(x + inset, y + cell / 2.0),
                        ])
                        p.drawPolygon(poly)
                    else:
                        p.setPen(QPen(edge, max(1.4, 2.0 * base_s)))
                        p.drawEllipse(QRectF(x + inset, y + inset, cell - 2.0 * inset, cell - 2.0 * inset))
                else:
                    if owned:
                        p.setPen(Qt.PenStyle.NoPen)
                        p.setBrush(QColor(col_hex))
                        p.drawRect(rect)
                    fg = text_c if owned else (missing_c if state == "missing" else unknown_c)
                    txt = "?" if state == "unknown" else str(entry.get("abbr") or "")
                    self._draw_outlined_text(p, rect, txt, fg, shadow_c, abbr_font, Qt.AlignmentFlag.AlignCenter)
                    lvl = int(entry.get("level") or 0)
                    max_lvls = int(entry.get("levels") or 1)
                    if max_lvls > 1 and lvl >= 1:
                        lrect = QRectF(x, y, cell - max(1.0, base_s), cell)
                        self._draw_outlined_text(
                            p, lrect, str(lvl), accent_c, shadow_c, level_font,
                            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom,
                        )
                x += cell + gap
            y += cell + gap

        raw_songs = (self.model.get("songs") or []) if self.show_songs else []
        flat_songs, split_indices = _hud_two_split_songs(raw_songs)
        if flat_songs:
            n_songs = len(flat_songs)
            sgap = max(2, int(round(2 * base_s)))
            ggap = max(4, int(round(6 * base_s))) if split_indices else sgap
            total_gaps = max(0, n_songs - 1) * sgap + len(split_indices) * (ggap - sgap)
            scell = max(14, int((avail_w - total_gaps) // n_songs))
            row_w = n_songs * scell + total_gaps
            sx = pad + max(0.0, (avail_w - row_w) / 2.0)
            y += max(2, int(round(2 * base_s)))
            for s_idx, sg in enumerate(flat_songs):
                if s_idx in split_indices:
                    sx += (ggap - sgap)
                owned = bool(sg.get("owned"))
                spm = _resolve_hud_icon(sg.get("icon"), self.search_dirs, scell, owned, ghost_unowned=True)
                if not spm.isNull():
                    p.drawPixmap(
                        int(round(sx + (scell - spm.width()) / 2.0)),
                        int(round(y + (scell - spm.height()) / 2.0)),
                        spm,
                    )
                else:
                    srect = QRectF(sx, y, scell, scell)
                    scol = QColor(str(sg.get("colour") or "#d8c448")) if owned else missing_c
                    self._draw_outlined_text(
                        p, srect, str(sg.get("abbr") or "")[:3], scol, shadow_c, small_font, Qt.AlignmentFlag.AlignCenter,
                    )
                sx += scell + sgap
            y += scell + gap

        dungeons = _dungeon_rows_from_model(self.model) if self._show_embedded_dungeons() else []
        if dungeons:
            y += max(2, int(round(2 * base_s)))
            y += _paint_dungeon_groups(p, dungeons, pad, y, avail_w, base_s, self.search_dirs, self._draw_outlined_text) + gap
        if self._show_embedded_stats():
            y += max(3, int(round(4 * base_s)))
            _paint_vitals_section(p, self.model, self.sections, pad, y, avail_w, base_s, line, self.search_dirs, self._draw_outlined_text, self.health_style)
        p.end()


def _screen_for_rect(grect: Tuple[int, int, int, int], screens: list):
    from PySide6.QtCore import QRect
    from PySide6.QtGui import QGuiApplication
    gx, gy, gw, gh = grect
    cx = gx + gw // 2
    cy = gy + gh // 2
    hit = QGuiApplication.screenAt(QPoint(cx, cy))
    if hit is not None:
        return hit
    wrect = QRect(gx, gy, gw, gh)
    best_scr = None
    best_area = 0
    for s in screens:
        inter = s.geometry().intersected(wrect)
        if not inter.isEmpty():
            area = inter.width() * inter.height()
            if area > best_area:
                best_area = area
                best_scr = s
    return best_scr


def _apply_panel_hover_theme(hud_self: Any) -> None:
    if not hasattr(hud_self, "panel") or not hasattr(hud_self, "canvas"):
        return
    tb = getattr(hud_self.canvas, "theme_bg", QColor("#11161d"))
    tbd = getattr(hud_self.canvas, "theme_border", QColor("#2b3748"))
    ta = getattr(hud_self.canvas, "theme_accent", QColor("#4fd1c5"))
    tt = getattr(hud_self.canvas, "theme_text", QColor("#f3f6fa"))
    key = (tb.rgba(), tbd.rgba(), ta.rgba(), tt.rgba())
    if getattr(hud_self, "_panel_theme_key", None) == key:
        return
    hud_self._panel_theme_key = key
    hud_self.panel.setStyleSheet(
        "QFrame#HudGlassPanel { background-color: transparent; border: none; }"
        f"QFrame#HudHoverBar {{ background-color: rgba({tb.red()}, {tb.green()}, {tb.blue()}, 226); "
        f"border: 1px solid rgba({tbd.red()}, {tbd.green()}, {tbd.blue()}, 175); border-radius: 6px; }}"
        "QFrame#HudHoverBar[idle='true'] { background-color: transparent; border: none; }"
        f"QLabel {{ color: {tt.name()}; background: transparent; border: none; }}"
        f"QPushButton {{ color: {tt.name()}; background: rgba(255, 255, 255, 18); "
        f"border: 1px solid rgba({tbd.red()}, {tbd.green()}, {tbd.blue()}, 135); border-radius: 4px; "
        "font-size: 7.5pt; font-weight: 700; padding: 0px 3px; min-width: 0px; }"
        f"QPushButton:hover {{ background: rgba({ta.red()}, {ta.green()}, {ta.blue()}, 90); color: #ffffff; }}"
        f"QPushButton:checked {{ background: rgba({ta.red()}, {ta.green()}, {ta.blue()}, 55); color: {ta.name()}; "
        f"border-color: rgba({ta.red()}, {ta.green()}, {ta.blue()}, 165); }}"
        "QSlider::groove:horizontal { height: 4px; background: rgba(255, 255, 255, 45); border-radius: 2px; }"
        f"QSlider::sub-page:horizontal {{ background: {ta.name()}; border-radius: 2px; }}"
        f"QSlider::handle:horizontal {{ width: 10px; height: 10px; margin: -3px 0; border-radius: 5px; background: {tt.name()}; border: 1px solid {tbd.name()}; }}"
    )


class QtGameHud(QWidget):
    closed_hud = Signal()

    def __init__(self, state: QtAppState, fonts: FontsQt, position_file: Optional[Path] = None) -> None:
        super().__init__(None)
        self.state = state
        self.fonts = fonts
        self.position_file = Path(position_file) if position_file else (state_dir() / "overlay_position.json")
        self.setWindowTitle("OoT Randomizer HUD")
        flags = Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
        if not self._is_wayland():
            flags |= Qt.WindowType.Tool
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)

        self.enabled: bool = False
        self.auto_follow_game: bool = True
        self.scale_factor: float = 1.0
        self._saved_pos: Optional[Tuple[int, int]] = None
        self._norm_pos: Optional[Tuple[float, float]] = None
        self._preferred_screen_name: Optional[str] = None
        self._bound_screen: Any = None
        self._drag_offset: Optional[QPoint] = None
        self._kwin_applied: bool = False
        self._layer_win: Optional[int] = None
        self._target_screen_idx: int = 0
        self._ls_drag_anchor: Optional[Tuple[float, float]] = None
        self._ls_pending_pos: Optional[Tuple[int, int]] = None
        self._ls_applied_pos: Optional[Tuple[int, int]] = None
        self._ls_drag_timer = QTimer(self)
        self._ls_drag_timer.setSingleShot(True)
        self._ls_drag_timer.setInterval(40)
        self._ls_drag_timer.timeout.connect(self._flush_ls_margins)
        self.status: str = "Overlay hidden"
        self.icons: Optional[game_overlay.IconCache] = None
        self._load_prefs()

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        self.panel = QFrame(self)
        self.panel.setObjectName("HudGlassPanel")
        outer.addWidget(self.panel)

        from PySide6.QtWidgets import QLayout, QSizePolicy
        outer.setSizeConstraint(QLayout.SizeConstraint.SetFixedSize)
        p_lay = QVBoxLayout(self.panel)
        p_lay.setSizeConstraint(QLayout.SizeConstraint.SetFixedSize)
        p_lay.setContentsMargins(2, 2, 2, 2)
        p_lay.setSpacing(2)

        self._ctrl_bar = QFrame(self.panel)
        self._ctrl_bar.setObjectName("HudHoverBar")
        self._ctrl_bar.setProperty("idle", "true")
        self._ctrl_bar.setFixedHeight(22)
        hdr = QHBoxLayout(self._ctrl_bar)
        hdr.setContentsMargins(3, 1, 3, 1)
        hdr.setSpacing(2)

        self.live_dot = QLabel("●", self.panel)
        self.live_dot.setStyleSheet("color: #6bd490; font-size: 9pt;")
        hdr.addWidget(self.live_dot)

        self.checks_lbl = QLabel("0 / 0 checks", self.panel)
        self.checks_lbl.setStyleSheet("font-size: 8.5pt; font-weight: 700; color: #e8edf2;")
        hdr.addWidget(self.checks_lbl)

        self.gs_icon_lbl = QLabel("GS", self.panel)
        self.gs_icon_lbl.setStyleSheet("font-size: 7.5pt; font-weight: 700; color: #e6c253; padding-left: 4px;")
        self.gs_icon_lbl.setToolTip("Gold Skulltula Tokens")
        hdr.addWidget(self.gs_icon_lbl)

        self.gs_val_lbl = QLabel("0", self.panel)
        self.gs_val_lbl.setStyleSheet("font-size: 8.5pt; font-weight: 700; color: #9aa5b1;")
        self.gs_val_lbl.setToolTip("Gold Skulltula Tokens")
        hdr.addWidget(self.gs_val_lbl)

        self.rupee_icon_lbl = QLabel("◆", self.panel)
        self.rupee_icon_lbl.setStyleSheet("font-size: 8pt; font-weight: 700; color: #5ce08e; padding-left: 4px;")
        self.rupee_icon_lbl.setToolTip("Current Rupees")
        hdr.addWidget(self.rupee_icon_lbl)

        self.rupee_val_lbl = QLabel("0", self.panel)
        self.rupee_val_lbl.setStyleSheet("font-size: 8.5pt; font-weight: 700; color: #9aa5b1;")
        self.rupee_val_lbl.setToolTip("Current Rupees")
        hdr.addWidget(self.rupee_val_lbl)

        self.opacity_slider = QSlider(Qt.Orientation.Horizontal, self.panel)
        self.opacity_slider.setRange(0, 90)
        self.opacity_slider.setSingleStep(5)
        self.opacity_slider.setPageStep(10)
        self.opacity_slider.setFixedWidth(44)
        self.opacity_slider.setCursor(Qt.CursorShape.PointingHandCursor)
        self.opacity_slider.setToolTip("Overlay background opacity (0% = fully transparent)")
        self.opacity_slider.valueChanged.connect(self._on_opacity_changed)
        hdr.addWidget(self.opacity_slider)

        hdr.addStretch(1)

        self.opts_btn = QPushButton("Opts", self.panel)
        self.opts_btn.setToolTip("Customize visible overlay elements, themes, and background opacity")
        self.opts_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.opts_btn.clicked.connect(self._open_options_dialog)
        hdr.addWidget(self.opts_btn)

        self.mode_btn = QPushButton("Pin", self.panel)
        self.mode_btn.setToolTip("Toggle Pin (always visible) vs Auto (only visible while the game or emulator is running)")
        self.mode_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.mode_btn.clicked.connect(self._toggle_auto_mode)
        hdr.addWidget(self.mode_btn)

        self.mon_btn = QPushButton("M1", self.panel)
        self.mon_btn.setToolTip("Switch overlay monitor (defaults to Primary monitor)")
        self.mon_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.mon_btn.clicked.connect(self._cycle_monitor)
        hdr.addWidget(self.mon_btn)

        self._layout_locked: bool = False
        self.layout_lock_btn = QPushButton("🔓", self.panel)
        self.layout_lock_btn.setCheckable(True)
        self.layout_lock_btn.setToolTip("Lock all overlay windows in place (blocks manual move/resize; still follows game window & dynamic scaling)")
        self.layout_lock_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.layout_lock_btn.toggled.connect(self._on_layout_lock_toggled)
        hdr.addWidget(self.layout_lock_btn)

        self._corner_idx: int = 3
        self.corner_btn = QPushButton("↘", self.panel)
        self.corner_btn.setToolTip("Snap overlay to Top-Left / Top-Right / Bottom-Left / Bottom-Right")
        self.corner_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.corner_btn.clicked.connect(self._cycle_corner)
        hdr.addWidget(self.corner_btn)

        self.minus_btn = QPushButton("−", self.panel)
        self.minus_btn.setToolTip("Shrink this overlay window")
        self.minus_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.minus_btn.clicked.connect(lambda: self._step_scale(-0.1))
        hdr.addWidget(self.minus_btn)

        self.plus_btn = QPushButton("+", self.panel)
        self.plus_btn.setToolTip("Enlarge this overlay window")
        self.plus_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.plus_btn.clicked.connect(lambda: self._step_scale(+0.1))
        hdr.addWidget(self.plus_btn)

        self.close_btn = QPushButton("×", self.panel)
        self.close_btn.setToolTip("Close / hide this overlay window")
        self.close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_btn.clicked.connect(self._close_clicked)
        hdr.addWidget(self.close_btn)

        self.opacity_slider.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        for _b in (self.opts_btn, self.mode_btn, self.mon_btn, self.layout_lock_btn, self.corner_btn, self.minus_btn, self.plus_btn, self.close_btn):
            _b.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        for _sq in (self.layout_lock_btn, self.corner_btn, self.minus_btn, self.plus_btn, self.close_btn):
            _sq.setFixedWidth(20)

        p_lay.addWidget(self._ctrl_bar)

        self.canvas = _HudCanvas(self.panel)
        p_lay.addWidget(self.canvas)

        _LIVE_HUDS.add(self)
        self._hover_leave_timer = QTimer(self)
        self._hover_leave_timer.setSingleShot(True)
        self._hover_leave_timer.setInterval(220)
        self._hover_leave_timer.timeout.connect(self._on_hover_leave_timeout)

        self._watch_timer = QTimer(self)
        self._watch_timer.setInterval(350)
        self._watch_timer.timeout.connect(self._sync_visibility)
        self._sync_mode_btn()
        self.layout_lock_btn.blockSignals(True)
        self.layout_lock_btn.setChecked(bool(getattr(self, "_layout_locked", False)))
        self.layout_lock_btn.blockSignals(False)
        self._apply_layout_lock_ui()
        self.checks_lbl.hide()
        self.gs_icon_lbl.hide()
        self.gs_val_lbl.hide()
        self.rupee_icon_lbl.hide()
        self.rupee_val_lbl.hide()
        self._is_aux_hud: bool = False
        self._master_hud: Optional["QtGameHud"] = None
        self._aux_huds: "weakref.WeakSet" = weakref.WeakSet()
        self._hover_controls = [self.live_dot, self.opacity_slider, self.opts_btn, self.mode_btn, self.mon_btn, self.layout_lock_btn, self.corner_btn, self.minus_btn, self.plus_btn, self.close_btn]
        try:
            from PySide6.QtGui import QGuiApplication as _QGuiApp
            gapp = _QGuiApp.instance()
            if gapp is not None and not getattr(gapp, "_ootr_hud_focus_hooked", False):
                gapp._ootr_hud_focus_hooked = True
                gapp.focusWindowChanged.connect(lambda _fw: _schedule_live_huds_clamp())
        except Exception:
            pass
        if self.state is not None and hasattr(self.state, "hud_sections_changed"):
            self.state.hud_sections_changed.connect(self._sync_sections_from_state)
        if type(self) is QtGameHud:
            self._sync_sections_from_state()
            self._set_controls_hovered(False)

    def raise_(self) -> None:
        if getattr(self, "_layer_win", None) or os.name == "nt":
            return
        super().raise_()

    def _refresh_hud_geometry(self) -> None:
        self._sync_ctrl_bar_width()
        self.adjustSize()
        wh = self.windowHandle()
        if wh is not None:
            try:
                wh.resize(self.size())
            except Exception:
                pass

    def _load_prefs(self) -> None:
        try:
            raw = json.loads(self.position_file.read_text(encoding="utf-8"))
            if "x" in raw and "y" in raw:
                self._saved_pos = (int(raw["x"]), int(raw["y"]))
            if isinstance(raw.get("rx"), (int, float)) and isinstance(raw.get("ry"), (int, float)):
                self._norm_pos = (max(0.0, min(1.0, float(raw["rx"]))), max(0.0, min(1.0, float(raw["ry"]))))
            pref_scr = raw.get("preferred_screen") or raw.get("screen_name")
            if isinstance(pref_scr, str) and pref_scr.strip():
                self._preferred_screen_name = pref_scr.strip()
            if "scale" in raw:
                self.scale_factor = max(0.50, min(2.00, float(raw["scale"])))
            if "pinned" in raw:
                self.auto_follow_game = not bool(raw["pinned"])
            if "layout_locked" in raw:
                self._layout_locked = bool(raw["layout_locked"])
        except Exception:
            pass

    def _save_prefs(self) -> None:
        try:
            payload: Dict[str, Any] = {
                "scale": round(self.scale_factor, 2),
                "pinned": not self.auto_follow_game,
                "layout_locked": bool(getattr(self, "_layout_locked", False)),
            }
            if getattr(self, "_preferred_screen_name", None):
                payload["preferred_screen"] = self._preferred_screen_name
                payload["screen_name"] = self._preferred_screen_name
            if getattr(self, "_norm_pos", None) is not None:
                payload["rx"] = round(float(self._norm_pos[0]), 4)
                payload["ry"] = round(float(self._norm_pos[1]), 4)
            if not self._is_wayland():
                payload["x"] = int(self.x())
                payload["y"] = int(self.y())
            elif self._saved_pos is not None:
                payload["x"] = self._saved_pos[0]
                payload["y"] = self._saved_pos[1]
            self.position_file.parent.mkdir(parents=True, exist_ok=True)
            self.position_file.write_text(json.dumps(payload), encoding="utf-8")
        except OSError:
            pass

    @staticmethod
    def _is_wayland() -> bool:
        return _is_wayland()

    def _game_running_now(self) -> bool:
        tracker = getattr(self.state, "tracker", None) if self.state is not None else None
        if tracker is not None and getattr(tracker, "live_connected", False):
            return True
        if sys.platform.startswith("linux"):
            try:
                pids = _candidate_linux_game_pids()
                if not pids:
                    return False
                if _window_backend_available():
                    return _query_game_window_rect(ttl=0.04) is not None
                return True
            except Exception:
                return False
        if os.name == "nt":
            try:
                win = game_overlay._Win32()
                hwnd, _pid = win.find_game()
                if hwnd:
                    return True
                return _win32_emulator_window_open(win, live_memory.emulator_exes())
            except Exception:
                return False
        return False

    def _toggle_auto_mode(self) -> None:
        self.auto_follow_game = not self.auto_follow_game
        self._sync_mode_btn()
        self._save_prefs()
        self._sync_visibility()

    def _on_songs_toggled(self, checked: bool) -> None:
        if self.state is not None and hasattr(self.state, "set_hud_show_songs"):
            self.state.set_hud_show_songs(checked)
        else:
            self.canvas.set_sections(checked, self.canvas.show_keys)
            self._refresh_hud_geometry()

    def _on_keys_toggled(self, checked: bool) -> None:
        if self.state is not None and hasattr(self.state, "set_hud_show_keys"):
            self.state.set_hud_show_keys(checked)
        else:
            self.canvas.set_sections(self.canvas.show_songs, checked)
            self._refresh_hud_geometry()

    def _on_opacity_changed(self, value: int) -> None:
        wkey = getattr(self, "_opacity_key", "main")
        if self.state is not None and hasattr(self.state, "set_hud_window_opacity"):
            self.state.set_hud_window_opacity(wkey, value)
        elif self.state is not None and hasattr(self.state, "set_hud_bg_opacity"):
            self.state.set_hud_bg_opacity(value)
        else:
            self.canvas.set_bg_opacity(value)

    def _open_options_dialog(self) -> None:
        if self.state is None:
            return
        from oot_rando.gui_qt.overlay_options_dialog_qt import OverlayOptionsDialog
        dlg = OverlayOptionsDialog(self.state, self.fonts, parent=None)
        dlg.exec()

    def _sync_sections_from_state(self) -> None:
        if self.state is not None and hasattr(self.state, "hud_sections_dict"):
            sec_map = self.state.hud_sections_dict()
        else:
            sec_map = {
                "songs": bool(getattr(self.state, "hud_show_songs", True)) if self.state is not None else True,
                "keys": bool(getattr(self.state, "hud_show_keys", True)) if self.state is not None else True,
            }
        bg_op = max(0, min(90, int(getattr(self.state, "hud_bg_opacity", 0) or 0))) if self.state is not None else 0
        self.opacity_slider.blockSignals(True)
        self.opacity_slider.setValue(bg_op)
        self.opacity_slider.blockSignals(False)
        self.canvas.set_sections(sec_map)
        self.canvas.set_bg_opacity(bg_op)
        tb, tbd, ta, tt = _resolve_theme_colors(self.state)
        if (tb, tbd, ta, tt) != (self.canvas.theme_bg, self.canvas.theme_border, self.canvas.theme_accent, self.canvas.theme_text):
            self.canvas.theme_bg, self.canvas.theme_border, self.canvas.theme_accent, self.canvas.theme_text = tb, tbd, ta, tt
            if hasattr(self.canvas, "_apply_visual_style"):
                self.canvas._apply_visual_style()
            else:
                self.canvas.update()
        dp = str(getattr(self.state, "hud_dungeon_placement", "embedded") or "embedded") if self.state is not None else "embedded"
        self.canvas.set_dungeon_placement(dp)
        sp = str(getattr(self.state, "hud_stats_placement", "embedded") or "embedded") if self.state is not None else "embedded"
        self.canvas.set_stats_placement(sp)
        hs = str(getattr(self.state, "hud_health_style", "hearts") or "hearts") if self.state is not None else "hearts"
        self.canvas.set_health_style(hs)
        eff_sc = self._effective_scale()
        if hasattr(self.canvas, "scale_factor") and abs(self.canvas.scale_factor - eff_sc) >= 0.005:
            self.canvas.set_data(self.canvas.model, eff_sc, getattr(self.canvas, "search_dirs", []))
        _apply_panel_hover_theme(self)
        self._refresh_hud_geometry()

    def _sync_mode_btn(self) -> None:
        self.mode_btn.setText("Auto" if self.auto_follow_game else "Pin")
        for aux in list(getattr(self, "_aux_huds", ())):
            try:
                aux.auto_follow_game = self.auto_follow_game
                aux._sync_visibility()
            except Exception:
                pass

    def _step_scale(self, delta: float) -> None:
        if self._is_layout_locked():
            return
        new_scale = max(0.50, min(2.00, round(float(self.scale_factor) + float(delta), 2)))
        self.scale_factor = new_scale
        self._save_prefs()
        dirs = getattr(self.canvas, "search_dirs", None) or [Path(d) for d in _icon_search_dirs(state_dir() / "icons")]
        self.canvas.set_data(self.canvas.model, self._effective_scale(), dirs)
        self._refresh_hud_geometry()
        self._ensure_within_screen_bounds()

    def _close_clicked(self) -> None:
        if self.enabled:
            self.toggle()
        self.closed_hud.emit()

    def toggle(self) -> bool:
        self.enabled = not self.enabled
        if self.enabled:
            self._watch_timer.start()
            self._sync_visibility()
        else:
            self._watch_timer.stop()
            self.hide()
            self.status = "Overlay hidden"
        return self.enabled

    def _load_multimon_state(self) -> None:
        if getattr(self, "_mm_state_loaded", False):
            return
        self._mm_state_loaded = True
        if not hasattr(self, "_preferred_screen_name"):
            self._preferred_screen_name = None
        if not hasattr(self, "_norm_pos"):
            self._norm_pos = None
        if not hasattr(self, "_bound_screen"):
            self._bound_screen = None
        pos_path = getattr(self, "position_file", None) or (state_dir() / "overlay_position.json")
        if Path(pos_path).is_file():
            try:
                raw = json.loads(Path(pos_path).read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    sn = raw.get("preferred_screen") or raw.get("screen_name")
                    if isinstance(sn, str) and sn.strip() and not self._preferred_screen_name:
                        self._preferred_screen_name = sn.strip()
                    rx, ry = raw.get("rx"), raw.get("ry")
                    if isinstance(rx, (int, float)) and isinstance(ry, (int, float)) and self._norm_pos is None:
                        self._norm_pos = (max(0.0, min(1.0, float(rx))), max(0.0, min(1.0, float(ry))))
            except Exception:
                pass

    def _save_multimon_state(self) -> None:
        self._save_prefs()
        pos_path = getattr(self, "position_file", None) or (state_dir() / "overlay_position.json")
        try:
            p = Path(pos_path)
            data = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
            if not isinstance(data, dict):
                data = {}
            if getattr(self, "_preferred_screen_name", None):
                data["preferred_screen"] = self._preferred_screen_name
                data["screen_name"] = self._preferred_screen_name
            if getattr(self, "_norm_pos", None) is not None:
                data["rx"] = round(float(self._norm_pos[0]), 4)
                data["ry"] = round(float(self._norm_pos[1]), 4)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(data), encoding="utf-8")
        except Exception:
            pass

    def _screen_metrics(self, scr) -> Tuple[int, int, int, int]:
        if scr is not None:
            geo = scr.geometry()
            if geo.width() <= 0 or geo.height() <= 0:
                geo = scr.availableGeometry()
            if geo.width() > 0 and geo.height() > 0:
                return (geo.width(), geo.height(), geo.x(), geo.y())
        return (1920, 1080, 0, 0)

    def _effective_scale(self, scr=None) -> float:
        grect = _query_game_window_rect()
        if grect is not None:
            target_scr = scr or getattr(self, "_bound_screen", None) or self._resolve_target_screen() or self.screen()
            _, _, bw, bh = self._active_local_bounds(target_scr)
            ratio = min(float(bh) / 1080.0, float(bw) / 1600.0)
            ratio = max(0.45, min(1.85, ratio))
            return round(max(0.25, min(3.50, float(getattr(self, "scale_factor", 1.0) or 1.0) * ratio)), 3)
        return round(max(0.50, min(2.00, float(getattr(self, "scale_factor", 1.0) or 1.0))), 3)

    def _ensure_within_screen_bounds(self, scr=None, pad: int = 8) -> Tuple[int, int]:
        self._load_multimon_state()
        target_scr = scr or getattr(self, "_bound_screen", None) or self._resolve_target_screen() or self.screen()
        self._bound_screen = target_scr
        _, _, ox, oy = self._screen_metrics(target_scr)
        if self._norm_pos is not None:
            lx, ly = self._pos_from_norm(self._norm_pos[0], self._norm_pos[1], target_scr, pad=max(pad, 8))
        elif self._saved_pos is not None:
            lx, ly = self._clamp_local_pos(self._saved_pos[0], self._saved_pos[1], target_scr, pad=pad)
            self._norm_pos = self._norm_from_pos(lx, ly, target_scr, pad=16)
        else:
            default_norm = getattr(self, "_default_norm_pos", (1.0, 1.0))
            self._norm_pos = default_norm
            lx, ly = self._pos_from_norm(default_norm[0], default_norm[1], target_scr, pad=max(pad, 16))
        lx, ly = self._clamp_local_pos(lx, ly, target_scr, pad=pad)
        self._saved_pos = (lx, ly)
        if self.isVisible():
            if self._layer_win:
                if self._ls_applied_pos != (lx, ly):
                    self._ls_pending_pos = (lx, ly)
                    self._flush_ls_margins()
            else:
                self.move(ox + lx, oy + ly)
        return (lx, ly)

    def _effective_hud_size(self) -> Tuple[int, int]:
        sh = self.sizeHint()
        cw = self.canvas.width() + 4 if hasattr(self, "canvas") else 84
        ch = self.canvas.height() + 28 if hasattr(self, "canvas") else 40
        return (max(68, sh.width(), cw), max(34, sh.height(), ch))

    def _active_local_bounds(self, scr) -> Tuple[int, int, int, int]:
        sw, sh, ox, oy = self._screen_metrics(scr)
        grect = _query_game_window_rect()
        if grect is not None:
            gx, gy, gw, gh = grect
            x0 = max(0, gx - ox)
            y0 = max(0, gy - oy)
            x1 = min(sw, (gx + gw) - ox)
            y1 = min(sh, (gy + gh) - oy)
            if (x1 - x0) >= 320 and (y1 - y0) >= 240:
                return (x0, y0, x1 - x0, y1 - y0)
        return (0, 0, sw, sh)

    def _clamp_local_pos(self, lx: int, ly: int, scr, pad: int = 8) -> Tuple[int, int]:
        bx, by, bw, bh = self._active_local_bounds(scr)
        w, h = self._effective_hud_size()
        max_x = max(bx, bx + bw - w - pad)
        max_y = max(by, by + bh - h - pad)
        min_x = min(bx + pad, max_x)
        min_y = min(by + pad, max_y)
        return (max(min_x, min(int(lx), max_x)), max(min_y, min(int(ly), max_y)))

    def _pos_from_norm(self, rx: float, ry: float, scr, pad: int = 16) -> Tuple[int, int]:
        bx, by, bw, bh = self._active_local_bounds(scr)
        w, h = self._effective_hud_size()
        span_x = max(0, bw - w - 2 * pad)
        span_y = max(0, bh - h - 2 * pad)
        lx = bx + pad + int(round(max(0.0, min(1.0, float(rx))) * span_x))
        ly = by + pad + int(round(max(0.0, min(1.0, float(ry))) * span_y))
        return self._clamp_local_pos(lx, ly, scr, pad=min(8, pad))

    def _norm_from_pos(self, lx: int, ly: int, scr, pad: int = 16) -> Tuple[float, float]:
        bx, by, bw, bh = self._active_local_bounds(scr)
        w, h = self._effective_hud_size()
        span_x = max(1, bw - w - 2 * pad)
        span_y = max(1, bh - h - 2 * pad)
        rx = max(0.0, min(1.0, (float(lx) - bx - pad) / span_x))
        ry = max(0.0, min(1.0, (float(ly) - by - pad) / span_y))
        return (round(rx, 4), round(ry, 4))

    def _ensure_screen_controls(self) -> None:
        from PySide6.QtGui import QGuiApplication
        app = QGuiApplication.instance()
        if app is not None and not getattr(self, "_scr_signals_hooked", False):
            self._scr_signals_hooked = True
            app.screenAdded.connect(self._on_screens_changed)
            app.screenRemoved.connect(self._on_screens_changed)
        if getattr(self, "_is_aux_hud", False):
            if hasattr(self, "mon_btn"):
                self.mon_btn.setVisible(False)
            return
        screens = QGuiApplication.screens() if app is not None else []
        if hasattr(self, "mon_btn"):
            self.mon_btn.setVisible(bool(getattr(self, "_controls_hovered", False)) and len(screens) > 1)
            cur = getattr(self, "_bound_screen", None) or self._resolve_target_screen()
            if cur is not None and screens:
                try:
                    idx = screens.index(cur)
                except ValueError:
                    idx = 0
                self._target_screen_idx = idx
                self.mon_btn.setText(f"M{idx + 1}")
                g = cur.geometry()
                self.mon_btn.setToolTip(f"Monitor M{idx + 1}: {cur.name()} ({g.width()}x{g.height()}) — click to switch monitor")

    def _on_screens_changed(self, _scr=None) -> None:
        self._ensure_screen_controls()
        was_vis = self.isVisible()
        if was_vis:
            self.hide()
        wh = self.windowHandle()
        if wh is not None and self._is_wayland():
            try:
                wh.destroy()
            except Exception:
                pass
        self._bound_screen = None
        self._layer_win = None
        self._ls_applied_pos = None
        if was_vis or self.enabled:
            self._sync_visibility()

    def _cycle_screen(self) -> None:
        from PySide6.QtGui import QGuiApplication
        self._load_multimon_state()
        screens = QGuiApplication.screens()
        if len(screens) <= 1:
            return
        cur = getattr(self, "_bound_screen", None) or self._resolve_target_screen()
        try:
            idx = screens.index(cur)
        except ValueError:
            idx = 0
        next_idx = (idx + 1) % len(screens)
        nxt = screens[next_idx]
        if self._norm_pos is None and self._saved_pos is not None and cur is not None:
            self._norm_pos = self._norm_from_pos(self._saved_pos[0], self._saved_pos[1], cur)
        self._target_screen_idx = next_idx
        self._preferred_screen_name = nxt.name()
        self._bound_screen = nxt
        if hasattr(self, "mon_btn"):
            self.mon_btn.setText(f"M{next_idx + 1}")
        if self.isVisible():
            self.hide()
        wh = self.windowHandle()
        if wh is not None and self._is_wayland():
            try:
                wh.destroy()
            except Exception:
                pass
        self._layer_win = None
        self._ls_applied_pos = None
        self._sync_visibility()
        self._ensure_screen_controls()
        self._save_multimon_state()
        for aux in list(getattr(self, "_aux_huds", ())):
            try:
                aux._rebind_to_screen(nxt)
            except Exception:
                pass

    def _resolve_target_screen(self):
        from PySide6.QtGui import QGuiApplication
        master = self._get_master_hud()
        if master is not None:
            return master._resolve_target_screen()
        self._load_multimon_state()
        screens = QGuiApplication.screens()
        if not screens:
            return None
        pref = getattr(self, "_preferred_screen_name", None)
        if pref:
            for s in screens:
                if s.name() == pref:
                    return s
        grect = _query_game_window_rect()
        if grect is not None:
            if os.name == "nt" and _GAME_WIN32_SCREEN[0] in screens:
                return _GAME_WIN32_SCREEN[0]
            g_scr = _screen_for_rect(grect, screens)
            if g_scr is not None:
                return g_scr
        return QGuiApplication.primaryScreen() or screens[0]

    def _cycle_monitor(self) -> None:
        self._cycle_screen()

    def _cycle_corner(self) -> None:
        if self._is_layout_locked():
            return
        self._load_multimon_state()
        self._corner_idx = (self._corner_idx + 1) % 4
        icons = ("↖", "↗", "↙", "↘")
        self.corner_btn.setText(icons[self._corner_idx])
        norms = ((0.0, 0.0), (1.0, 0.0), (0.0, 1.0), (1.0, 1.0))
        self._norm_pos = norms[self._corner_idx]
        scr = getattr(self, "_bound_screen", None) or self._resolve_target_screen() or self.screen()
        self._bound_screen = scr
        nx, ny = self._pos_from_norm(self._norm_pos[0], self._norm_pos[1], scr, pad=16)
        _, _, ox, oy = self._screen_metrics(scr)
        self._saved_pos = (nx, ny)
        self._ls_pending_pos = (nx, ny)
        if self._layer_win:
            self._ls_applied_pos = None
            self._flush_ls_margins()
        else:
            self.move(ox + nx, oy + ny)
        self._save_multimon_state()

    def _sync_visibility(self) -> None:
        self._load_multimon_state()
        if not getattr(self, "_is_aux_hud", False):
            _ensure_kwin_tracker_alive()
        master = self._get_master_hud()
        if master is not None:
            self.auto_follow_game = master.auto_follow_game
            if not master.enabled:
                if self.isVisible():
                    self.hide()
                return
        self._ensure_screen_controls()
        if not self.enabled:
            if self.isVisible():
                self.hide()
            self.status = "Overlay hidden"
            return

        game_up = self._game_running_now()
        if self.auto_follow_game and not game_up:
            if self.isVisible():
                self.hide()
            self.status = "Overlay: game not found (Hookshot / Longshot / emulator)"
            return

        if self.auto_follow_game and game_up and not _is_game_or_overlay_focused():
            if self.isVisible():
                self.hide()
            self.status = "Overlay paused (game unfocused)"
            return

        if self.isVisible() and getattr(self, "_ls_drag_anchor", None) is None and getattr(self, "_drag_offset", None) is None:
            target_scr = self._resolve_target_screen() or getattr(self, "_bound_screen", None) or self.screen()
            cur_scr = getattr(self, "_bound_screen", None) or self.screen()
            if target_scr is not None and cur_scr is not None and target_scr.name() != cur_scr.name():
                self._rebind_to_screen(target_scr)
                return
            cur_bounds = self._active_local_bounds(target_scr)
            eff_sc = self._effective_scale(target_scr)
            if getattr(self, "_last_game_bounds", None) != cur_bounds or abs(getattr(self.canvas, "scale_factor", eff_sc) - eff_sc) >= 0.01:
                self._last_game_bounds = cur_bounds
                self._bound_screen = target_scr
                if hasattr(self.canvas, "set_data") and hasattr(self.canvas, "model"):
                    self.canvas.set_data(self.canvas.model, eff_sc, getattr(self.canvas, "search_dirs", []))
                self._refresh_hud_geometry()
                self._ensure_within_screen_bounds(target_scr)

        if not self.isVisible():
            self._refresh_hud_geometry()
            target_scr = self._resolve_target_screen()
            self._bound_screen = target_scr
            _, _, ox, oy = self._screen_metrics(target_scr)
            if self._norm_pos is not None:
                sx, sy = self._pos_from_norm(self._norm_pos[0], self._norm_pos[1], target_scr, pad=16)
            elif self._saved_pos is not None:
                sx, sy = self._clamp_local_pos(self._saved_pos[0], self._saved_pos[1], target_scr, pad=16)
                self._norm_pos = self._norm_from_pos(sx, sy, target_scr, pad=16)
            else:
                dn = getattr(self, "_default_norm_pos", (1.0, 1.0))
                self._norm_pos = dn
                sx, sy = self._pos_from_norm(dn[0], dn[1], target_scr, pad=16)
            self._saved_pos = (sx, sy)
            if self._is_wayland():
                self._layer_win = _LayerShellBridge.configure(self, sx, sy, target_screen=target_scr, keyboard_interactivity=int(getattr(self, "_layer_keyboard_mode", 0)))
                self._ls_applied_pos = (sx, sy)
                self._ls_pending_pos = (sx, sy)
            else:
                self.move(ox + sx, oy + sy)
            self.show()
            if not (self._is_wayland() and self._layer_win) and os.name != "nt":
                self.raise_()
            self._ensure_screen_controls()
            if self._is_wayland() and not self._layer_win:
                self._kwin_applied = True
                QTimer.singleShot(120, lambda: _apply_kwin_keep_above(self.windowTitle(), sx, sy))
        self.status = "Overlay on (drag header to position)" if game_up else "Overlay pinned (drag header to position)"

    def update_model(self, model: Dict[str, Any], live_active: bool = False) -> None:
        self._load_multimon_state()
        dirs = [Path(d) for d in _icon_search_dirs(state_dir() / "icons")]
        self.canvas.set_data(model, self._effective_scale(), dirs)
        done = int(model.get("done") or 0)
        total = int(model.get("total") or 0)
        souls = model.get("souls")
        txt = str(done) + " / " + str(total) + " checks"
        if souls:
            txt += " · Souls " + str(souls[0]) + "/" + str(souls[1])
        self.checks_lbl.setText(txt)
        skulls = max(0, int(model.get("skulltulas") or 0))
        rupees = max(0, int(model.get("rupees") or 0))
        gs_pm = _resolve_hud_icon("Item_Token_Gold", dirs, 14, skulls > 0)
        if not gs_pm.isNull():
            self.gs_icon_lbl.setText("")
            self.gs_icon_lbl.setPixmap(gs_pm)
        else:
            self.gs_icon_lbl.setPixmap(QPixmap())
            self.gs_icon_lbl.setText("GS")
        self.gs_val_lbl.setText(str(skulls))
        self.gs_val_lbl.setStyleSheet(
            "font-size: 8.5pt; font-weight: 700; color: " + ("#e6c253" if skulls > 0 else "#9aa5b1") + ";"
        )
        rp_pm = _resolve_hud_icon("Obj_Rupee_Green", dirs, 14, rupees > 0)
        if not rp_pm.isNull():
            self.rupee_icon_lbl.setText("")
            self.rupee_icon_lbl.setPixmap(rp_pm)
        else:
            self.rupee_icon_lbl.setPixmap(QPixmap())
            self.rupee_icon_lbl.setText("◆")
        self.rupee_val_lbl.setText(str(rupees))
        self.rupee_val_lbl.setStyleSheet(
            "font-size: 8.5pt; font-weight: 700; color: " + ("#5ce08e" if rupees > 0 else "#9aa5b1") + ";"
        )
        self.live_dot.setStyleSheet("color: " + ("#5ce08e" if live_active else "#e0b84c") + "; font-size: 9pt;")
        self.live_dot.setToolTip("Real-time RAM connected" if live_active else "Tracking from progress.sav")
        self._refresh_hud_geometry()
        if self.isVisible() and getattr(self, "_ls_drag_anchor", None) is None and getattr(self, "_drag_offset", None) is None:
            scr = getattr(self, "_bound_screen", None) or self._resolve_target_screen() or self.screen()
            if self._norm_pos is not None:
                sx, sy = self._pos_from_norm(self._norm_pos[0], self._norm_pos[1], scr, pad=16)
            elif self._saved_pos is not None:
                sx, sy = self._clamp_local_pos(self._saved_pos[0], self._saved_pos[1], scr, pad=8)
            else:
                sx, sy = self._pos_from_norm(1.0, 1.0, scr, pad=16)
            if self._layer_win:
                if self._ls_applied_pos != (sx, sy):
                    self._ls_pending_pos = (sx, sy)
                    self._flush_ls_margins()
            else:
                _, _, ox, oy = self._screen_metrics(scr)
                self._saved_pos = (sx, sy)
                self.move(ox + sx, oy + sy)

    def _flush_ls_margins(self) -> None:
        if not self._layer_win or self._ls_pending_pos is None:
            return
        nx, ny = self._ls_pending_pos
        if self._ls_applied_pos == (nx, ny):
            return
        self._ls_applied_pos = (nx, ny)
        self._saved_pos = (nx, ny)
        _LayerShellBridge.set_margins(self._layer_win, nx, ny)
        wh = self.windowHandle()
        if wh is not None:
            wh.requestUpdate()
        self.update()

    def _is_layout_locked(self) -> bool:
        master = self._get_master_hud()
        if master is not None:
            return bool(getattr(master, "_layout_locked", False))
        return bool(getattr(self, "_layout_locked", False))

    def _apply_layout_lock_ui(self) -> None:
        locked = self._is_layout_locked()
        if hasattr(self, "layout_lock_btn") and not getattr(self, "_is_aux_hud", False):
            self.layout_lock_btn.setFixedWidth(22)
            self.layout_lock_btn.setText("🔒" if locked else "🔓")
            if locked:
                self.layout_lock_btn.setStyleSheet(
                    "QPushButton { background-color: rgba(215, 58, 73, 200); color: #ffffff; "
                    "border: 1px solid #ff8a94; border-radius: 4px; padding: 0px 2px; "
                    "min-width: 0px; min-height: 16px; max-height: 16px; font-size: 8.5pt; } "
                    "QPushButton:hover { background-color: rgba(235, 72, 88, 230); }"
                )
            else:
                self.layout_lock_btn.setStyleSheet(
                    "QPushButton { background-color: rgba(46, 160, 67, 175); color: #ffffff; "
                    "border: 1px solid #7ee787; border-radius: 4px; padding: 0px 2px; "
                    "min-width: 0px; min-height: 16px; max-height: 16px; font-size: 8.5pt; } "
                    "QPushButton:hover { background-color: rgba(56, 185, 80, 215); }"
                )
            self.layout_lock_btn.setToolTip(
                "Overlay layout locked (click to unlock manual moving & resizing)"
                if locked
                else "Lock all overlay windows in place (blocks manual move/resize; still follows game window & dynamic scaling)"
            )
        for btn_name in ("corner_btn", "minus_btn", "plus_btn"):
            btn = getattr(self, btn_name, None)
            if btn is not None:
                btn.setEnabled(not locked)

    def _on_layout_lock_toggled(self, checked: bool) -> None:
        self._layout_locked = bool(checked)
        self._apply_layout_lock_ui()
        self._save_prefs()
        for aux in list(getattr(self, "_aux_huds", ())):
            try:
                aux._apply_layout_lock_ui()
            except Exception:
                pass

    def register_aux_hud(self, aux: "QtGameHud") -> None:
        aux._master_hud = self
        self._aux_huds.add(aux)
        aux._apply_layout_lock_ui()

    def _get_master_hud(self) -> Optional["QtGameHud"]:
        if not getattr(self, "_is_aux_hud", False):
            return None
        m = getattr(self, "_master_hud", None)
        if m is not None:
            return m
        for h in list(_LIVE_HUDS):
            if not getattr(h, "_is_aux_hud", False):
                self._master_hud = h
                h._aux_huds.add(self)
                return h
        return None

    def _configure_aux_hover_bar(self, close_tooltip: str = "Hide this overlay window") -> None:
        self._is_aux_hud = True
        for unused in (self.live_dot, self.opts_btn, self.mode_btn, self.mon_btn, self.layout_lock_btn, self.corner_btn):
            unused.hide()
        if hasattr(self, "orient_btn"):
            self.orient_btn.hide()
        self.opacity_slider.setFixedWidth(48)
        self.close_btn.setToolTip(close_tooltip)
        self._hover_controls = [self.opacity_slider, self.minus_btn, self.plus_btn, self.close_btn]

    def _rebind_to_screen(self, target_scr) -> None:
        if target_scr is None or getattr(self, "_rebinding_screen", False):
            return
        self._rebinding_screen = True
        try:
            was_vis = self.isVisible()
            self._bound_screen = target_scr
            self._last_game_bounds = None
            if was_vis:
                self.hide()
            wh = self.windowHandle()
            if wh is not None and self._is_wayland():
                try:
                    wh.destroy()
                except Exception:
                    pass
            self._layer_win = None
            self._ls_applied_pos = None
            if was_vis:
                self._sync_visibility()
            self._ensure_screen_controls()
        finally:
            self._rebinding_screen = False

    def _sync_ctrl_bar_width(self) -> None:
        from PySide6.QtGui import QGuiApplication
        if not hasattr(self, "_ctrl_bar") or not hasattr(self, "canvas"):
            return
        cw = max(self.canvas.width(), self.canvas.sizeHint().width(), self.canvas.minimumWidth())
        if getattr(self, "_is_aux_hud", False):
            self._ctrl_bar.setFixedWidth(max(84, cw))
        else:
            app = QGuiApplication.instance()
            multi = len(QGuiApplication.screens()) > 1 if app is not None else False
            min_main_w = 180 if cw < 220 else (258 if multi else 230)
            target_w = max(96, min_main_w if cw >= min_main_w else cw)
            self._ctrl_bar.setFixedWidth(target_w)
            self.opts_btn.setText("Options…" if target_w >= 272 else "Opts")
        if hasattr(self, "panel") and self.panel.layout() is not None:
            self.panel.layout().activate()
        if self.layout() is not None:
            self.layout().activate()

    def _set_controls_hovered(self, hovered: bool) -> None:
        from PySide6.QtGui import QGuiApplication
        self._controls_hovered = bool(hovered)
        self._ctrl_bar.setProperty("idle", "false" if hovered else "true")
        self._ctrl_bar.style().unpolish(self._ctrl_bar)
        self._ctrl_bar.style().polish(self._ctrl_bar)
        _apply_panel_hover_theme(self)
        app = QGuiApplication.instance()
        multi = len(QGuiApplication.screens()) > 1 if app is not None else False
        self._sync_ctrl_bar_width()
        for w in self._hover_controls:
            if not hovered:
                w.setVisible(False)
            elif w is self.mon_btn:
                w.setVisible((not getattr(self, "_is_aux_hud", False)) and multi)
            else:
                w.setVisible(True)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if os.name == "nt" and type(self) is not QtStickyNotesHud:
            _set_win32_noactivate(self, True)
        if hasattr(self, "_ctrl_bar") and hasattr(self, "_hover_controls"):
            self._set_controls_hovered(False)

    def _fast_clamp_to_game_window(self) -> None:
        if not self.isVisible() or getattr(self, "_ls_drag_anchor", None) is not None or getattr(self, "_drag_offset", None) is not None:
            return
        target_scr = self._resolve_target_screen() or getattr(self, "_bound_screen", None) or self.screen()
        cur_scr = getattr(self, "_bound_screen", None) or self.screen()
        if target_scr is not None and cur_scr is not None and target_scr.name() != cur_scr.name():
            self._rebind_to_screen(target_scr)
            return
        cur_bounds = self._active_local_bounds(target_scr)
        eff_sc = self._effective_scale(target_scr)
        if getattr(self, "_last_game_bounds", None) != cur_bounds or abs(getattr(self.canvas, "scale_factor", eff_sc) - eff_sc) >= 0.01:
            self._last_game_bounds = cur_bounds
            self._bound_screen = target_scr
            if hasattr(self.canvas, "set_data") and hasattr(self.canvas, "model") and abs(getattr(self.canvas, "scale_factor", eff_sc) - eff_sc) >= 0.01:
                self.canvas.set_data(self.canvas.model, eff_sc, getattr(self.canvas, "search_dirs", []))
                self._refresh_hud_geometry()
            self._ensure_within_screen_bounds(target_scr)

    def _on_hover_leave_timeout(self) -> None:
        if getattr(self, "_ls_drag_anchor", None) is not None or getattr(self, "_drag_offset", None) is not None:
            return
        if self.underMouse() or (hasattr(self, "_ctrl_bar") and self._ctrl_bar.underMouse()):
            return
        self._set_controls_hovered(False)

    def enterEvent(self, event) -> None:
        if hasattr(self, "_hover_leave_timer"):
            self._hover_leave_timer.stop()
        if not getattr(self, "_controls_hovered", False):
            self._set_controls_hovered(True)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        if getattr(self, "_ls_drag_anchor", None) is None and getattr(self, "_drag_offset", None) is None:
            if hasattr(self, "_hover_leave_timer"):
                self._hover_leave_timer.start(320)
            else:
                self._set_controls_hovered(False)
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            if self._is_layout_locked():
                event.accept()
                return
            if self._layer_win:
                lp = event.position()
                self._ls_drag_anchor = (float(lp.x()), float(lp.y()))
                self._ls_last_drag_commit = 0.0
                if self._ls_applied_pos is None:
                    self._ls_applied_pos = self._saved_pos if self._saved_pos is not None else (16, 16)
                self._ls_pending_pos = self._ls_applied_pos
                event.accept()
                return
            wh = self.windowHandle()
            if wh is not None and self._is_wayland():
                wh.startSystemMove()
                event.accept()
                return
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        from PySide6.QtGui import QGuiApplication
        self._load_multimon_state()
        if self._layer_win and getattr(self, "_ls_drag_anchor", None) is not None:
            now_t = time.monotonic()
            if now_t - getattr(self, "_ls_last_drag_commit", 0.0) < 0.022:
                event.accept()
                return
            scr = getattr(self, "_bound_screen", None) or self._resolve_target_screen() or self.screen()
            lp = event.position()
            dx = float(lp.x()) - self._ls_drag_anchor[0]
            dy = float(lp.y()) - self._ls_drag_anchor[1]
            if abs(dx) < 1.5 and abs(dy) < 1.5:
                event.accept()
                return
            self._ls_last_drag_commit = now_t
            base = self._ls_applied_pos or self._saved_pos or (16, 16)
            step_x = int(round(dx * 0.85))
            step_y = int(round(dy * 0.85))
            if step_x == 0 and step_y == 0:
                event.accept()
                return
            nx, ny = self._clamp_local_pos(base[0] + step_x, base[1] + step_y, scr, pad=4)
            self._ls_pending_pos = (nx, ny)
            self._norm_pos = self._norm_from_pos(nx, ny, scr, pad=16)
            self._flush_ls_margins()
            event.accept()
            return
        if getattr(self, "_drag_offset", None) is not None:
            gp = event.globalPosition().toPoint()
            target = gp - self._drag_offset
            hit_scr = QGuiApplication.screenAt(gp)
            scr = hit_scr or getattr(self, "_bound_screen", None) or self._resolve_target_screen()
            self._bound_screen = scr
            if hit_scr is not None and not getattr(self, "_is_aux_hud", False):
                self._preferred_screen_name = hit_scr.name()
            _, _, ox, oy = self._screen_metrics(scr)
            lx, ly = self._clamp_local_pos(target.x() - ox, target.y() - oy, scr, pad=4)
            self._saved_pos = (lx, ly)
            self._norm_pos = self._norm_from_pos(lx, ly, scr, pad=16)
            self.move(ox + lx, oy + ly)
            event.accept()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            had_drag = getattr(self, "_ls_drag_anchor", None) is not None or getattr(self, "_drag_offset", None) is not None
            self._ls_drag_anchor = None
            self._drag_offset = None
            if self._layer_win and self._ls_pending_pos is not None:
                self._flush_ls_margins()
            if had_drag:
                scr = getattr(self, "_bound_screen", None) or self._resolve_target_screen() or self.screen()
                if self._saved_pos is not None:
                    self._norm_pos = self._norm_from_pos(self._saved_pos[0], self._saved_pos[1], scr, pad=16)
                self._save_multimon_state()
            event.accept()


class _DungeonCanvas(QWidget):
    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.model: Dict[str, Any] = game_overlay.overlay_model({}, set(), set(), [], {})
        self.scale_factor: float = 1.0
        self.search_dirs: List[Path] = [Path(d) for d in _icon_search_dirs(state_dir() / "icons")]
        self.bg_opacity: int = 0
        self.theme_bg: QColor = QColor("#11161d")
        self.theme_border: QColor = QColor("#2b3748")
        self.theme_accent: QColor = QColor("#4fd1c5")
        self.theme_text: QColor = QColor("#f3f6fa")
        self.orientation: str = "vertical"
        self._logical_draw_spec: Optional[Tuple[int, int, float, float]] = None
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._recompute_size()

    def set_data(self, model: Dict[str, Any], scale: float, search_dirs: List[Path]) -> None:
        self.model = model
        self.scale_factor = scale
        self.search_dirs = search_dirs
        self._recompute_size()
        self.update()

    def set_bg_opacity(self, pct: int) -> None:
        val = max(0, min(90, int(pct)))
        if val != self.bg_opacity:
            self.bg_opacity = val
            self.update()

    def set_orientation(self, mode: str) -> None:
        val = mode if mode in ("vertical", "horizontal") else "vertical"
        if val != self.orientation:
            self.orientation = val
            self._recompute_size()
            self.update()

    def _recompute_size(self) -> None:
        s = max(0.25, min(3.50, float(self.scale_factor or 1.0)))
        base_s = max(0.95, s)
        ratio = s / base_s
        dungeons = _dungeon_rows_from_model(self.model)
        if self.orientation == "horizontal":
            lw, lh = _dungeon_horizontal_size(dungeons, base_s)
        else:
            lw, lh = _dungeon_vertical_size(dungeons, base_s)
        self._logical_draw_spec = (lw, lh, base_s, ratio)
        self.setFixedSize(max(64, int(round(lw * ratio))), max(18, int(round(lh * ratio))))

    def paintEvent(self, _event) -> None:
        spec = self._logical_draw_spec
        if spec is None:
            self._recompute_size()
            spec = self._logical_draw_spec or (self.width(), self.height(), self.scale_factor, 1.0)
        lw, _lh, base_s, ratio = spec
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        if self.bg_opacity > 0:
            bg_alpha = int(round(self.bg_opacity * 2.55))
            bd_alpha = min(145, int(round(self.bg_opacity * 1.75)))
            rad = max(3.5, 7.0 * float(self.scale_factor))
            p.setBrush(QColor(self.theme_bg.red(), self.theme_bg.green(), self.theme_bg.blue(), bg_alpha))
            p.setPen(QPen(QColor(self.theme_border.red(), self.theme_border.green(), self.theme_border.blue(), bd_alpha), 1.0))
            p.drawRoundedRect(QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0), rad, rad)
        if ratio < 0.999:
            p.scale(ratio, ratio)
        dungeons = _dungeon_rows_from_model(self.model)
        if self.orientation == "horizontal":
            _paint_dungeons_horizontal(p, dungeons, base_s, self.search_dirs, _HudCanvas._draw_outlined_text)
        else:
            _paint_dungeons_vertical(p, dungeons, lw, base_s, self.search_dirs, _HudCanvas._draw_outlined_text)
        p.end()


class QtDungeonHud(QtGameHud):
    def __init__(self, state: QtAppState, fonts: FontsQt, position_file: Optional[Path] = None) -> None:
        pos_f = Path(position_file) if position_file else (state_dir() / "dungeon_overlay_position.json")
        super().__init__(state, fonts, position_file=pos_f)
        self.setWindowTitle("OoT Randomizer Dungeons HUD")
        self._opacity_key: str = "dungeon"
        self.panel.layout().removeWidget(self.canvas)
        self.canvas.deleteLater()
        self.canvas = _DungeonCanvas(self.panel)
        self.panel.layout().addWidget(self.canvas)
        self._configure_aux_hover_bar("Dock dungeon items back into main tracker")
        self._sync_sections_from_state()
        self._set_controls_hovered(False)

    def _dock_back(self) -> None:
        if self.state is not None and hasattr(self.state, "set_hud_dungeon_placement"):
            self.state.set_hud_dungeon_placement("embedded")

    def _toggle_orientation(self) -> None:
        cur = str(getattr(self.state, "hud_dungeon_orientation", self.canvas.orientation) or "vertical")
        nxt = "horizontal" if cur == "vertical" else "vertical"
        if self.state is not None and hasattr(self.state, "set_hud_dungeon_orientation"):
            self.state.set_hud_dungeon_orientation(nxt)
        else:
            self.canvas.set_orientation(nxt)
            self._refresh_hud_geometry()

    def _sync_sections_from_state(self) -> None:
        bg_op = self.state.effective_hud_opacity("dungeon") if (self.state is not None and hasattr(self.state, "effective_hud_opacity")) else (max(0, min(90, int(getattr(self.state, "hud_bg_opacity", 0) or 0))) if self.state is not None else 0)
        self.opacity_slider.blockSignals(True)
        self.opacity_slider.setValue(bg_op)
        self.opacity_slider.blockSignals(False)
        self.canvas.set_bg_opacity(bg_op)
        tb, tbd, ta, tt = _resolve_theme_colors(self.state)
        if (tb, tbd, ta, tt) != (self.canvas.theme_bg, self.canvas.theme_border, self.canvas.theme_accent, self.canvas.theme_text):
            self.canvas.theme_bg, self.canvas.theme_border, self.canvas.theme_accent, self.canvas.theme_text = tb, tbd, ta, tt
            self.canvas.update()
        orient = str(getattr(self.state, "hud_dungeon_orientation", "vertical") or "vertical") if self.state is not None else "vertical"
        if hasattr(self, "orient_btn"):
            self.orient_btn.setText("⇔" if orient == "horizontal" else "⇕")
        if hasattr(self.canvas, "set_orientation"):
            self.canvas.set_orientation(orient)
        eff_sc = self._effective_scale()
        if hasattr(self.canvas, "scale_factor") and abs(self.canvas.scale_factor - eff_sc) >= 0.005:
            self.canvas.set_data(self.canvas.model, eff_sc, getattr(self.canvas, "search_dirs", []))
        _apply_panel_hover_theme(self)
        self._refresh_hud_geometry()
        if self.isVisible():
            self._ensure_within_screen_bounds()


class _StatsCanvas(QWidget):
    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.model: Dict[str, Any] = game_overlay.overlay_model({}, set(), set(), [], {})
        self.scale_factor: float = 1.0
        self.search_dirs: List[Path] = [Path(d) for d in _icon_search_dirs(state_dir() / "icons")]
        self.sections: Dict[str, bool] = {"hearts": True, "magic": True, "skulltulas": True, "heart_pieces": True, "rupees": True, "souls": True, "checks": True}
        self.bg_opacity: int = 0
        self.theme_bg: QColor = QColor("#11161d")
        self.theme_border: QColor = QColor("#2b3748")
        self.theme_accent: QColor = QColor("#4fd1c5")
        self.theme_text: QColor = QColor("#f3f6fa")
        self.orientation: str = "vertical"
        self.health_style: str = "hearts"
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._recompute_size()

    def set_data(self, model: Dict[str, Any], scale: float, search_dirs: List[Path]) -> None:
        self.model = model
        self.scale_factor = scale
        self.search_dirs = search_dirs
        self._recompute_size()
        self.update()

    def set_sections(self, sec_map: Dict[str, bool]) -> None:
        if isinstance(sec_map, dict):
            for k, v in sec_map.items():
                if k in self.sections:
                    self.sections[k] = bool(v)
        self._recompute_size()
        self.update()

    def set_bg_opacity(self, pct: int) -> None:
        val = max(0, min(90, int(pct)))
        if val != self.bg_opacity:
            self.bg_opacity = val
            self.update()

    def set_orientation(self, mode: str) -> None:
        val = mode if mode in ("vertical", "horizontal") else "vertical"
        if val != self.orientation:
            self.orientation = val
            self._recompute_size()
            self.update()

    def set_health_style(self, style: str) -> None:
        val = style if style in ("hearts", "bar") else "hearts"
        if val != self.health_style:
            self.health_style = val
            self._recompute_size()
            self.update()

    def _recompute_size(self) -> None:
        s = max(0.25, min(3.50, float(self.scale_factor or 1.0)))
        if self.orientation == "horizontal":
            w, h = _stats_horizontal_size(self.model, self.sections, s, self.health_style)
            self.setFixedSize(w, h)
            return
        pad = max(2, int(round(4 * s)))
        line = max(6, int(round(15 * s)))
        w = _hud_base_width(s)
        vh = _vitals_section_height(self.model, self.sections, s, line, w - 2 * pad, self.health_style)
        self.setFixedSize(w, max(20, 2 * pad + vh))

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        if self.bg_opacity > 0:
            bg_alpha = int(round(self.bg_opacity * 2.55))
            bd_alpha = min(145, int(round(self.bg_opacity * 1.75)))
            rad = max(3.5, 7.0 * float(self.scale_factor))
            p.setBrush(QColor(self.theme_bg.red(), self.theme_bg.green(), self.theme_bg.blue(), bg_alpha))
            p.setPen(QPen(QColor(self.theme_border.red(), self.theme_border.green(), self.theme_border.blue(), bd_alpha), 1.0))
            p.drawRoundedRect(QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0), rad, rad)
        s = max(0.25, min(3.50, float(self.scale_factor or 1.0)))
        if self.orientation == "horizontal":
            _paint_vitals_horizontal(p, self.model, self.sections, self.width(), self.height(), s, self.search_dirs, _HudCanvas._draw_outlined_text, self.health_style)
        else:
            pad = max(2, int(round(4 * s)))
            line = max(6, int(round(15 * s)))
            _paint_vitals_section(p, self.model, self.sections, pad, pad, self.width() - 2 * pad, s, line, self.search_dirs, _HudCanvas._draw_outlined_text, self.health_style)
        p.end()


class QtStatsHud(QtGameHud):
    def __init__(self, state: QtAppState, fonts: FontsQt, position_file: Optional[Path] = None) -> None:
        pos_f = Path(position_file) if position_file else (state_dir() / "stats_overlay_position.json")
        super().__init__(state, fonts, position_file=pos_f)
        self.setWindowTitle("OoT Randomizer Vitals & Counters HUD")
        self._opacity_key: str = "stats"
        self._default_norm_pos: Tuple[float, float] = (1.0, 0.08)
        self.panel.layout().removeWidget(self.canvas)
        self.canvas.deleteLater()
        self.canvas = _StatsCanvas(self.panel)
        self.panel.layout().addWidget(self.canvas)
        self._configure_aux_hover_bar("Dock vitals & counters back into main tracker")
        self._sync_sections_from_state()
        self._set_controls_hovered(False)

    def _dock_back(self) -> None:
        if self.state is not None and hasattr(self.state, "set_hud_stats_placement"):
            self.state.set_hud_stats_placement("embedded")

    def _toggle_orientation(self) -> None:
        cur = str(getattr(self.state, "hud_stats_orientation", getattr(self.canvas, "orientation", "vertical")) or "vertical")
        nxt = "horizontal" if cur == "vertical" else "vertical"
        if self.state is not None and hasattr(self.state, "set_hud_stats_orientation"):
            self.state.set_hud_stats_orientation(nxt)
        elif hasattr(self.canvas, "set_orientation"):
            self.canvas.set_orientation(nxt)
            self._refresh_hud_geometry()

    def _sync_sections_from_state(self) -> None:
        sec_map = self.state.hud_sections_dict() if (self.state is not None and hasattr(self.state, "hud_sections_dict")) else {}
        bg_op = self.state.effective_hud_opacity("stats") if (self.state is not None and hasattr(self.state, "effective_hud_opacity")) else (max(0, min(90, int(getattr(self.state, "hud_bg_opacity", 0) or 0))) if self.state is not None else 0)
        self.opacity_slider.blockSignals(True)
        self.opacity_slider.setValue(bg_op)
        self.opacity_slider.blockSignals(False)
        self.canvas.set_sections(sec_map)
        self.canvas.set_bg_opacity(bg_op)
        tb, tbd, ta, tt = _resolve_theme_colors(self.state)
        if (tb, tbd, ta, tt) != (self.canvas.theme_bg, self.canvas.theme_border, self.canvas.theme_accent, self.canvas.theme_text):
            self.canvas.theme_bg, self.canvas.theme_border, self.canvas.theme_accent, self.canvas.theme_text = tb, tbd, ta, tt
            self.canvas.update()
        orient = str(getattr(self.state, "hud_stats_orientation", "vertical") or "vertical") if self.state is not None else "vertical"
        if hasattr(self, "orient_btn"):
            self.orient_btn.setText("⇔" if orient == "horizontal" else "⇕")
        if hasattr(self.canvas, "set_orientation"):
            self.canvas.set_orientation(orient)
        hs = str(getattr(self.state, "hud_health_style", "hearts") or "hearts") if self.state is not None else "hearts"
        if hasattr(self.canvas, "set_health_style"):
            self.canvas.set_health_style(hs)
        eff_sc = self._effective_scale()
        if hasattr(self.canvas, "scale_factor") and abs(self.canvas.scale_factor - eff_sc) >= 0.005:
            self.canvas.set_data(self.canvas.model, eff_sc, getattr(self.canvas, "search_dirs", []))
        _apply_panel_hover_theme(self)
        self._refresh_hud_geometry()
        if self.isVisible():
            self._ensure_within_screen_bounds()


class _AreaChecksCanvas(QWidget):
    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.model: Dict[str, Any] = game_overlay.overlay_model({}, set(), set(), [], {})
        self.scale_factor: float = 1.0
        self.search_dirs: List[Path] = []
        self.bg_opacity: int = 0
        self.theme_bg: QColor = QColor("#11161d")
        self.theme_border: QColor = QColor("#2b3748")
        self.theme_accent: QColor = QColor("#4fd1c5")
        self.theme_text: QColor = QColor("#f3f6fa")
        self._logical_draw_spec: Optional[Tuple[int, int, float, float]] = None
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._recompute_size()

    def set_data(self, model: Dict[str, Any], scale: float, search_dirs: List[Path]) -> None:
        self.model = model
        self.scale_factor = scale
        self.search_dirs = search_dirs
        self._recompute_size()
        self.update()

    def set_bg_opacity(self, pct: int) -> None:
        val = max(0, min(90, int(pct)))
        if val != self.bg_opacity:
            self.bg_opacity = val
            self.update()

    def _recompute_size(self) -> None:
        s = max(0.25, min(3.50, float(self.scale_factor or 1.0)))
        base_s = max(0.95, s)
        ratio = s / base_s
        pad = max(5, int(round(6 * base_s)))
        hdr = max(16, int(round(18 * base_s)))
        line = max(14, int(round(16 * base_s)))
        ac = (self.model or {}).get("area_checks") if isinstance(self.model, dict) else None
        age_key = str((ac or {}).get("age") or "").strip().casefold()
        rows_n = 3 if age_key in ("child", "adult") else 2
        lw = max(176, int(round(202 * base_s)))
        lh = 2 * pad + hdr + rows_n * line + max(3, int(round(4 * base_s)))
        self._logical_draw_spec = (lw, lh, base_s, ratio)
        self.setFixedSize(max(72, int(round(lw * ratio))), max(24, int(round(lh * ratio))))

    def paintEvent(self, _event) -> None:
        spec = self._logical_draw_spec
        if spec is None:
            self._recompute_size()
            spec = self._logical_draw_spec or (self.width(), self.height(), self.scale_factor, 1.0)
        lw, _lh, base_s, ratio = spec
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if self.bg_opacity > 0:
            bg_alpha = int(round(self.bg_opacity * 2.55))
            bd_alpha = min(145, int(round(self.bg_opacity * 1.75)))
            rad = max(3.5, 7.0 * float(self.scale_factor))
            p.setBrush(QColor(self.theme_bg.red(), self.theme_bg.green(), self.theme_bg.blue(), bg_alpha))
            p.setPen(QPen(QColor(self.theme_border.red(), self.theme_border.green(), self.theme_border.blue(), bd_alpha), 1.0))
            p.drawRoundedRect(QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0), rad, rad)
        if ratio < 0.999:
            p.scale(ratio, ratio)
        pad = max(5, int(round(6 * base_s)))
        hdr = max(16, int(round(18 * base_s)))
        line = max(14, int(round(16 * base_s)))
        avail_w = lw - 2 * pad
        text_c = self.theme_text
        shadow_c = QColor(getattr(game_overlay, "SHADOW", "#101010"))
        accent_c = self.theme_accent
        avail_c = QColor("#4ade80")
        amber_c = QColor("#fcd34d")
        gold_c = QColor("#f2d06b")
        missing_c = QColor(getattr(game_overlay, "MISSING_FG", "#9aa4ad"))
        hdr_font = QFont()
        hdr_font.setPointSizeF(max(7.6, 9.2 * base_s))
        hdr_font.setBold(True)
        row_font = QFont()
        row_font.setPointSizeF(max(7.2, 8.6 * base_s))
        row_font.setBold(True)
        ac = self.model.get("area_checks") or {}
        area_name = str(ac.get("area") or "").strip()
        age_key = str(ac.get("age") or "").strip().casefold()
        has_age = age_key in ("child", "adult")
        a_avail = int(ac.get("available") or 0)
        a_now = int(ac.get("available_now", a_avail) or 0)
        a_rem = int(ac.get("remaining") or 0)
        a_done = int(ac.get("done") or 0)
        a_total = int(ac.get("total") or 0)
        y = pad
        title = area_name if area_name else "Waiting for area..."
        _HudCanvas._draw_outlined_text(p, QRectF(pad, y, avail_w, hdr), title, accent_c if area_name else missing_c, shadow_c, hdr_font, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        y += hdr
        p.save()
        p.setPen(QPen(QColor(self.theme_border.red(), self.theme_border.green(), self.theme_border.blue(), 145), 1.0))
        p.drawLine(QPointF(pad, y + 1.0), QPointF(lw - pad, y + 1.0))
        p.restore()
        y += max(3, int(round(4 * base_s)))
        avail_str = f"{a_avail}/{a_rem}" if area_name else "—"
        total_str = f"{a_done}/{a_total}" if area_name else "—"
        if has_age:
            now_lbl = f"Now ({age_key.capitalize()})"
            now_str = f"{a_now}/{a_rem}" if area_name else "—"
            r_now = QRectF(pad, y, avail_w, line)
            _HudCanvas._draw_outlined_text(p, r_now, now_lbl, text_c, shadow_c, row_font, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            _HudCanvas._draw_outlined_text(p, r_now, now_str, avail_c if a_now > 0 else missing_c, shadow_c, row_font, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            y += line
            r_all = QRectF(pad, y, avail_w, line)
            overall_c = amber_c if a_avail > a_now else (avail_c if a_avail > 0 else missing_c)
            _HudCanvas._draw_outlined_text(p, r_all, "Overall", text_c, shadow_c, row_font, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            _HudCanvas._draw_outlined_text(p, r_all, avail_str, overall_c, shadow_c, row_font, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            y += line
        else:
            r1 = QRectF(pad, y, avail_w, line)
            _HudCanvas._draw_outlined_text(p, r1, "Available", text_c, shadow_c, row_font, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            _HudCanvas._draw_outlined_text(p, r1, avail_str, avail_c if a_avail > 0 else missing_c, shadow_c, row_font, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            y += line
        r2 = QRectF(pad, y, avail_w, line)
        _HudCanvas._draw_outlined_text(p, r2, "Total", text_c, shadow_c, row_font, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        _HudCanvas._draw_outlined_text(p, r2, total_str, gold_c if (a_total > 0 and a_done >= a_total) else text_c, shadow_c, row_font, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        p.end()


class QtAreaChecksHud(QtGameHud):
    def __init__(self, state: QtAppState, fonts: FontsQt, position_file: Optional[Path] = None) -> None:
        pos_f = Path(position_file) if position_file else (state_dir() / "area_overlay_position.json")
        super().__init__(state, fonts, position_file=pos_f)
        self.setWindowTitle("OoT Randomizer Current Area Checks HUD")
        self._opacity_key: str = "area"
        self._default_norm_pos: Tuple[float, float] = (0.5, 0.04)
        self.panel.layout().removeWidget(self.canvas)
        self.canvas.deleteLater()
        self.canvas = _AreaChecksCanvas(self.panel)
        self.panel.layout().addWidget(self.canvas)
        self._configure_aux_hover_bar("Hide Current Area Checks window")
        self._sync_sections_from_state()
        self._set_controls_hovered(False)

    def _hide_area_window(self) -> None:
        if self.state is not None and hasattr(self.state, "set_hud_show_area_checks"):
            self.state.set_hud_show_area_checks(False)

    def _sync_sections_from_state(self) -> None:
        bg_op = self.state.effective_hud_opacity("area") if (self.state is not None and hasattr(self.state, "effective_hud_opacity")) else (max(0, min(90, int(getattr(self.state, "hud_bg_opacity", 0) or 0))) if self.state is not None else 0)
        self.opacity_slider.blockSignals(True)
        self.opacity_slider.setValue(bg_op)
        self.opacity_slider.blockSignals(False)
        self.canvas.set_bg_opacity(bg_op)
        tb, tbd, ta, tt = _resolve_theme_colors(self.state)
        if (tb, tbd, ta, tt) != (self.canvas.theme_bg, self.canvas.theme_border, self.canvas.theme_accent, self.canvas.theme_text):
            self.canvas.theme_bg, self.canvas.theme_border, self.canvas.theme_accent, self.canvas.theme_text = tb, tbd, ta, tt
            self.canvas.update()
        eff_sc = self._effective_scale()
        if hasattr(self.canvas, "scale_factor") and abs(self.canvas.scale_factor - eff_sc) >= 0.005:
            self.canvas.set_data(self.canvas.model, eff_sc, getattr(self.canvas, "search_dirs", []))
        _apply_panel_hover_theme(self)
        self._refresh_hud_geometry()
        if self.isVisible():
            self._ensure_within_screen_bounds()


class _StickyNotesCard(QFrame):
    note_changed = Signal()
    focus_lost = Signal()
    lock_toggled = Signal(bool)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("StickyNotesCard")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.model: Dict[str, Any] = {}
        self.scale_factor: float = 1.0
        self.search_dirs: List[Path] = []
        self.bg_opacity: int = 33
        self.theme_bg: QColor = QColor("#11161d")
        self.theme_border: QColor = QColor("#2b3748")
        self.theme_accent: QColor = QColor("#4fd1c5")
        self.theme_text: QColor = QColor("#f3f6fa")
        self._locked: bool = False
        self._focused: bool = False
        self.lock_btn: Optional[QPushButton] = None

        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 6, 8, 8)
        lay.setSpacing(4)

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(6)
        self.title_lbl = QLabel("Sticky Notes", self)
        top.addWidget(self.title_lbl, 1)
        lay.addLayout(top)

        self.editor = QPlainTextEdit(self)
        self.editor.setPlaceholderText("Notes for this save (hints, routing, shop prices)...")
        self.editor.setFrameShape(QFrame.Shape.NoFrame)
        self.editor.setTabChangesFocus(False)
        self.editor.textChanged.connect(self.note_changed.emit)
        self.editor.installEventFilter(self)
        lay.addWidget(self.editor, 1)

        self._apply_visual_style()
        self._apply_scale()

    def eventFilter(self, obj, event) -> bool:
        if obj is self.editor:
            if event.type() == QEvent.Type.FocusIn:
                self._focused = True
                self._apply_visual_style()
            elif event.type() == QEvent.Type.FocusOut:
                self._focused = False
                self._apply_visual_style()
                self.focus_lost.emit()
        return super().eventFilter(obj, event)

    def set_locked(self, checked: bool) -> None:
        self._locked = bool(checked)
        self.editor.setReadOnly(self._locked)
        self.editor.setFocusPolicy(
            Qt.FocusPolicy.NoFocus if self._locked else Qt.FocusPolicy.StrongFocus
        )
        if self._locked:
            self.editor.clearFocus()
            self._focused = False
        self._apply_visual_style()
        self.lock_toggled.emit(self._locked)

    def set_note_label(self, label: str) -> None:
        clean = str(label or "").strip()
        self.title_lbl.setText(f"Notes · {clean}" if clean else "Sticky Notes")

    def set_text(self, text: str) -> None:
        self.editor.blockSignals(True)
        self.editor.setPlainText(str(text or ""))
        self.editor.blockSignals(False)

    def text(self) -> str:
        return self.editor.toPlainText()

    def set_bg_opacity(self, pct: int) -> None:
        val = max(0, min(90, int(pct)))
        if val != self.bg_opacity:
            self.bg_opacity = val
            self._apply_visual_style()

    def set_data(self, model: Dict[str, Any], scale: float, search_dirs: List[Path]) -> None:
        self.model = model
        self.search_dirs = search_dirs
        sc = max(0.25, min(3.50, float(scale or 1.0)))
        if abs(sc - self.scale_factor) >= 0.001:
            self.scale_factor = sc
            self._apply_scale()

    def _apply_scale(self) -> None:
        sc = max(0.25, min(3.50, float(self.scale_factor or 1.0)))
        w = max(84, int(round(265 * sc)))
        h = max(54, int(round(165 * sc)))
        self.setFixedSize(w, h)
        pt = max(5, int(round(9.5 * sc)))
        f = self.editor.font()
        f.setPointSize(pt)
        self.editor.setFont(f)
        hdr_pt = max(5.0, round(8.5 * sc, 1))
        self.title_lbl.setStyleSheet(f"color: {self.theme_accent.name()}; font-weight: 700; font-size: {hdr_pt}pt;")

    def _apply_visual_style(self) -> None:
        self.setStyleSheet(
            "QFrame#StickyNotesCard { background: transparent; border: none; }"
            f"QPlainTextEdit {{ background: transparent; color: {self.theme_text.name()}; border: none; "
            f"selection-background-color: rgba({self.theme_accent.red()}, {self.theme_accent.green()}, {self.theme_accent.blue()}, 120); }}"
        )
        hdr_pt = max(5.0, round(8.5 * max(0.25, min(3.50, float(self.scale_factor or 1.0))), 1))
        self.title_lbl.setStyleSheet(f"color: {self.theme_accent.name()}; font-weight: 700; font-size: {hdr_pt}pt; background: transparent;")
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if self._focused:
            bg_alpha = max(155, int(round(self.bg_opacity * 2.55)))
            bd_alpha = max(150, int(round(self.bg_opacity * 1.85)))
        elif self.bg_opacity > 0:
            bg_alpha = int(round(self.bg_opacity * 2.55))
            bd_alpha = min(175, max(95, int(round(self.bg_opacity * 1.85))))
        else:
            bg_alpha = 52
            bd_alpha = 110
        bd_c = self.theme_border if not self._locked else self.theme_accent
        rad = max(4.0, 7.5 * float(self.scale_factor or 1.0))
        p.setBrush(QColor(self.theme_bg.red(), self.theme_bg.green(), self.theme_bg.blue(), bg_alpha))
        p.setPen(QPen(QColor(bd_c.red(), bd_c.green(), bd_c.blue(), bd_alpha), 1.1))
        p.drawRoundedRect(QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0), rad, rad)
        p.end()


class _StickyEditorFocusGate(QObject):
    """Promotes Wayland keyboard_interactivity / Win32 activation only while editing unlocked Sticky Notes."""

    def __init__(self, sticky_hud: "QtStickyNotesHud") -> None:
        super().__init__(sticky_hud)
        self._hud = sticky_hud

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        et = event.type()
        card = getattr(self._hud, "canvas", None)
        editor = getattr(card, "editor", None) if card is not None else None
        if et == QEvent.Type.MouseButtonPress and not bool(getattr(card, "_locked", False)):
            self._hud._layer_keyboard_mode = 2
            if getattr(self._hud, "_layer_win", None):
                _LayerShellBridge.set_keyboard_interactivity(self._hud._layer_win, 2)
            if os.name == "nt":
                _set_win32_noactivate(self._hud, False)
                self._hud.activateWindow()
            if editor is not None and not editor.hasFocus():
                editor.setFocus(Qt.FocusReason.MouseFocusReason)
        elif et == QEvent.Type.FocusOut and obj is editor:
            self._hud._layer_keyboard_mode = 0
            if getattr(self._hud, "_layer_win", None):
                _LayerShellBridge.set_keyboard_interactivity(self._hud._layer_win, 0)
            if os.name == "nt":
                _set_win32_noactivate(self._hud, True)
        elif et == QEvent.Type.KeyPress and obj is editor:
            if getattr(event, "key", lambda: 0)() == Qt.Key.Key_Escape:
                editor.clearFocus()
                self._hud._layer_keyboard_mode = 0
                if getattr(self._hud, "_layer_win", None):
                    _LayerShellBridge.set_keyboard_interactivity(self._hud._layer_win, 0)
                if os.name == "nt":
                    _set_win32_noactivate(self._hud, True)
                return True
        return False


class QtStickyNotesHud(QtGameHud):
    def __init__(self, state: QtAppState, fonts: FontsQt, position_file: Optional[Path] = None) -> None:
        pos_f = Path(position_file) if position_file else (state_dir() / "sticky_notes_position.json")
        self._layer_keyboard_mode: int = 0  # None while idle; promoted to OnDemand (2) on unlocked click
        super().__init__(state, fonts, position_file=pos_f)
        self.setWindowTitle("OoT Randomizer Sticky Notes HUD")
        self._opacity_key: str = "sticky"
        self._default_norm_pos: Tuple[float, float] = (0.04, 0.72)
        self._active_note_key: str = ""
        self._active_note_label: str = ""
        self._dirty: bool = False

        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(350)
        self._save_timer.timeout.connect(self.flush_note)

        self.panel.layout().removeWidget(self.canvas)
        self.canvas.deleteLater()
        self.canvas = _StickyNotesCard(self.panel)
        self.canvas.note_changed.connect(self._on_note_changed)
        self.canvas.focus_lost.connect(self.flush_note)
        self.canvas.lock_toggled.connect(self._on_lock_toggled)
        self.panel.layout().addWidget(self.canvas)

        self._configure_aux_hover_bar("Hide Sticky Notes window")

        from PySide6.QtWidgets import QSizePolicy
        self.lock_btn = QPushButton("Lock", self.panel)
        self.lock_btn.setCheckable(True)
        self.lock_btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.lock_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.lock_btn.setToolTip("Lock notes (read-only and ignore keyboard focus while playing)")
        self.lock_btn.toggled.connect(self._on_lock_btn_toggled)
        self.canvas.lock_btn = self.lock_btn
        ctrl_lay = self._ctrl_bar.layout()
        idx_minus = ctrl_lay.indexOf(self.minus_btn)
        ctrl_lay.insertWidget(max(0, idx_minus), self.lock_btn)
        self._hover_controls = [self.opacity_slider, self.lock_btn, self.minus_btn, self.plus_btn, self.close_btn]

        gate = _StickyEditorFocusGate(self)
        self._focus_gate = gate
        self.canvas.editor.installEventFilter(gate)
        vp = self.canvas.editor.viewport()
        if vp is not None:
            vp.installEventFilter(gate)
        if os.name == "nt":
            _set_win32_noactivate(self, True)

        self.sync_save_context()
        self._sync_sections_from_state()
        self._set_controls_hovered(False)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if os.name == "nt" and (self.canvas._locked or not self.canvas._focused):
            _set_win32_noactivate(self, True)

    def _hide_sticky_window(self) -> None:
        self.flush_note()
        if self.state is not None and hasattr(self.state, "set_hud_show_sticky_notes"):
            self.state.set_hud_show_sticky_notes(False)

    def _on_note_changed(self) -> None:
        self._dirty = True
        self._save_timer.start()

    def _on_lock_btn_toggled(self, checked: bool) -> None:
        self.lock_btn.setText("Locked" if checked else "Lock")
        self.canvas.set_locked(checked)

    def _on_lock_toggled(self, locked: bool) -> None:
        if locked or not getattr(self.canvas, "_focused", False):
            self._layer_keyboard_mode = 0
            if self._layer_win:
                _LayerShellBridge.set_keyboard_interactivity(self._layer_win, 0)
            if os.name == "nt":
                _set_win32_noactivate(self, True)
        else:
            self._layer_keyboard_mode = 2
            if self._layer_win:
                _LayerShellBridge.set_keyboard_interactivity(self._layer_win, 2)

    def flush_note(self) -> None:
        if self._save_timer.isActive():
            self._save_timer.stop()
        if not self._dirty or self.state is None or not hasattr(self.state, "save_sticky_note"):
            return
        key = self._active_note_key or self.state.sticky_note_context()[0]
        lbl = self._active_note_label or self.state.sticky_note_context()[1]
        self.state.save_sticky_note(self.canvas.text(), note_key=key, label=lbl)
        self._dirty = False

    def sync_save_context(self) -> None:
        if self.state is None or not hasattr(self.state, "sticky_note_context"):
            return
        new_key, new_lbl = self.state.sticky_note_context()
        if new_key != self._active_note_key:
            if self._active_note_key and self._dirty:
                self.flush_note()
            self._active_note_key = new_key
            self._active_note_label = new_lbl
            self.canvas.set_note_label(new_lbl)
            self.canvas.set_text(self.state.load_sticky_note(new_key))
            self._dirty = False
        elif new_lbl != self._active_note_label:
            self._active_note_label = new_lbl
            self.canvas.set_note_label(new_lbl)

    def update_model(self, model: Dict[str, Any], live_active: bool = False) -> None:
        self.sync_save_context()
        super().update_model(model, live_active=live_active)

    def hideEvent(self, event) -> None:
        self._layer_keyboard_mode = 0
        if self._layer_win:
            _LayerShellBridge.set_keyboard_interactivity(self._layer_win, 0)
        if os.name == "nt":
            _set_win32_noactivate(self, True)
        self.flush_note()
        super().hideEvent(event)

    def closeEvent(self, event) -> None:
        self.flush_note()
        super().closeEvent(event)

    def _sync_sections_from_state(self) -> None:
        bg_op = (
            self.state.effective_hud_opacity("sticky")
            if (self.state is not None and hasattr(self.state, "effective_hud_opacity"))
            else (max(0, min(90, int(getattr(self.state, "hud_bg_opacity", 0) or 0))) if self.state is not None else 0)
        )
        self.opacity_slider.blockSignals(True)
        self.opacity_slider.setValue(bg_op)
        self.opacity_slider.blockSignals(False)
        self.canvas.set_bg_opacity(bg_op)
        tb, tbd, ta, tt = _resolve_theme_colors(self.state)
        if (tb, tbd, ta, tt) != (self.canvas.theme_bg, self.canvas.theme_border, self.canvas.theme_accent, self.canvas.theme_text):
            self.canvas.theme_bg, self.canvas.theme_border, self.canvas.theme_accent, self.canvas.theme_text = tb, tbd, ta, tt
            if hasattr(self.canvas, "_apply_visual_style"):
                self.canvas._apply_visual_style()
            else:
                self.canvas.update()
        if (
            not getattr(self, "_dirty", False)
            and self.state is not None
            and hasattr(self.state, "load_sticky_note")
            and getattr(self, "_active_note_key", "")
            and hasattr(self.canvas, "text")
            and hasattr(self.canvas, "set_text")
        ):
            disk_txt = self.state.load_sticky_note(self._active_note_key)
            if disk_txt != self.canvas.text():
                self.canvas.set_text(disk_txt)
        eff_sc = self._effective_scale()
        if hasattr(self.canvas, "scale_factor") and abs(self.canvas.scale_factor - eff_sc) >= 0.005:
            self.canvas.set_data(self.canvas.model, eff_sc, getattr(self.canvas, "search_dirs", []))
        _apply_panel_hover_theme(self)
        self._refresh_hud_geometry()
        if self.isVisible():
            self._ensure_within_screen_bounds()


_SMITHING_HUD_ORDER: Tuple[str, ...] = (
    "bomb_bag_1", "bomb_bag_2", "bomb_bag_3",
    "bow_1", "bow_2", "bow_3",
    "slingshot_1", "slingshot_2", "slingshot_3",
    "stick_2", "stick_3", "adult_bunny_hood",
    "nut_2", "nut_3", "boomerang",
    "silver_scale", "golden_scale", "lens",
    "hookshot_1", "longshot", "hammer",
    "mirror_shield", "iron_boots", "hover_boots",
    "dins_fire", "farores_wind", "nayrus_love",
    "fire_arrows", "ice_arrows", "light_arrows",
)
_SMITHING_HUD_RANK: Dict[str, int] = {rid: idx for idx, rid in enumerate(_SMITHING_HUD_ORDER)}
_SMITHING_TIER_BADGE: Dict[str, str] = {
    "bomb_bag_1": "1",
    "bomb_bag_2": "2",
    "bomb_bag_3": "3",
    "bow_2": "2",
    "bow_3": "3",
    "slingshot_2": "2",
    "slingshot_3": "3",
    "stick_2": "2",
    "stick_3": "3",
    "nut_2": "2",
    "nut_3": "3",
}


def _smithing_hud_recipes(fg: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Collect and canonically order all active forging recipes for the icon-only HUD."""
    if not isinstance(fg, dict) or not fg.get("enabled"):
        return []
    raw_list = list(fg.get("recipes") or ())
    if not raw_list:
        in_prog = fg.get("in_progress") if isinstance(fg.get("in_progress"), dict) else {}
        seen: set = set()
        for bucket in (
            fg.get("ready_to_forge") or (),
            fg.get("ready_list") or (),
            in_prog.get("medigoron") or (),
            in_prog.get("biggoron") or (),
            fg.get("in_progress_medigoron") or (),
            fg.get("in_progress_biggoron") or (),
            fg.get("forged_recipes") or (),
            fg.get("forged_list") or (),
            fg.get("medigoron_recipes") or (),
            fg.get("biggoron_recipes") or (),
        ):
            for row in bucket:
                if not isinstance(row, dict):
                    continue
                rid = str(row.get("id") or row.get("label") or "")
                if rid and rid not in seen:
                    seen.add(rid)
                    raw_list.append(row)

    out: List[Dict[str, Any]] = []
    for idx, r in enumerate(raw_list):
        if not isinstance(r, dict):
            continue
        rid = str(r.get("id") or "")
        raw_cands = r.get("icon_candidates")
        if raw_cands:
            base_icons = tuple(str(x) for x in raw_cands if x)
        elif hasattr(game_overlay, "forging_recipe_icons") and rid:
            base_icons = tuple(game_overlay.forging_recipe_icons(rid))
        else:
            ic = str(r.get("icon") or "")
            base_icons = (ic,) if ic else ()

        comps_out: List[Dict[str, Any]] = []
        for comp in (r.get("components") or ()):
            if not isinstance(comp, dict):
                continue
            cic = str(comp.get("icon") or "")
            if not cic and hasattr(game_overlay, "forging_component_icon"):
                cic = game_overlay.forging_component_icon(str(comp.get("actor") or comp.get("name") or ""))
            comps_out.append({
                "name": str(comp.get("name") or comp.get("actor") or ""),
                "owned": bool(comp.get("owned")),
                "icons": (cic,) if cic else (),
            })

        owned_cnt = sum(1 for c in comps_out if c["owned"])
        total_cnt = len(comps_out)
        forged = bool(r.get("forged")) or str(r.get("status") or "") == "forged"
        all_parts = bool(r.get("all_parts")) or (total_cnt > 0 and owned_cnt >= total_cnt)
        ready = (not forged) and (all_parts or str(r.get("status") or "") == "ready")
        ready_now = ready and bool(r.get("ready_now", r.get("readiness_ok", False)))
        status = "forged" if forged else ("ready" if ready else ("in_progress" if owned_cnt > 0 else "unstarted"))

        label = str(r.get("label") or rid)
        smithy = str(r.get("smithy_label") or r.get("smithy") or "").strip()
        cost = int(r.get("cost") or 0)
        note = str(r.get("status_note") or r.get("readiness_label") or "").strip()
        tip_lines = [label]
        meta_parts = [p for p in (smithy, f"{cost}R" if cost > 0 else "", note) if p]
        if meta_parts:
            tip_lines.append(" · ".join(meta_parts))
        if comps_out:
            tip_lines.append(
                "Parts: " + ", ".join(f"{'✔' if c['owned'] else '○'} {c['name']}" for c in comps_out)
            )

        out.append({
            "id": rid,
            "label": label,
            "status": status,
            "forged": forged,
            "ready": ready,
            "ready_now": ready_now,
            "owned_count": owned_cnt,
            "total_count": total_cnt,
            "base_icons": base_icons,
            "tier_badge": _SMITHING_TIER_BADGE.get(rid, ""),
            "components": comps_out,
            "tooltip": "\n".join(tip_lines),
            "_sort_key": (_SMITHING_HUD_RANK.get(rid, 1000 + idx), idx),
        })

    out.sort(key=lambda item: item["_sort_key"])
    return out


def _smithing_hud_entries(fg: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Build structured icon-equation entries for ``_SmithingCanvas``."""
    recipes = _smithing_hud_recipes(fg)
    if not recipes:
        return [{"left": "Smithy off", "right": "", "tone": "muted", "icons": (), "owned": False, "indent": 0}]
    entries: List[Dict[str, Any]] = []
    for r in recipes:
        tone = "forged" if r["forged"] else ("ready" if r["ready_now"] else ("wait" if r["ready"] else ("recipe" if r["owned_count"] > 0 else "muted")))
        entries.append({
            "id": r["id"],
            "left": r["label"],
            "right": f"{r['owned_count']}/{r['total_count']}",
            "tone": tone,
            "icons": r["base_icons"],
            "owned": r["forged"],
            "components": r["components"],
            "indent": 0,
        })
    return entries


def _smithing_hud_lines(fg: Dict[str, Any]) -> List[Tuple[str, str, str]]:
    """Build compact structured lines ``(left_text, right_text, tone)`` for ``_SmithingCanvas``."""
    return [
        (str(ent.get("left") or ""), str(ent.get("right") or ""), str(ent.get("tone") or "muted"))
        for ent in _smithing_hud_entries(fg)
    ]


class _SmithingCanvas(QWidget):
    """TV-readable icon-only Smithing HUD: ``[BASE ITEM] ← [PART 1] + [PART 2] + [PART 3]``."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.model: Dict[str, Any] = game_overlay.overlay_model({}, set(), set(), [], {})
        self.scale_factor: float = 1.0
        self.search_dirs: List[Path] = [Path(d) for d in _icon_search_dirs(state_dir() / "icons")]
        self.bg_opacity: int = 0
        self.vertical_layout: bool = False
        self.theme_bg: QColor = QColor("#11161d")
        self.theme_border: QColor = QColor("#2b3748")
        self.theme_accent: QColor = QColor("#4fd1c5")
        self.theme_text: QColor = QColor("#f3f6fa")
        self._logical_draw_spec: Optional[Tuple[int, int, float, float]] = None
        self._hit_rects: List[Tuple[QRectF, str]] = []
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._recompute_size()

    def set_data(self, model: Dict[str, Any], scale: float, search_dirs: List[Path]) -> None:
        self.model = model
        self.scale_factor = scale
        if search_dirs:
            merged_dirs = list(search_dirs)
            for d in _icon_search_dirs(state_dir() / "icons"):
                dp = Path(d)
                if dp not in merged_dirs:
                    merged_dirs.append(dp)
            self.search_dirs = merged_dirs
        self._recompute_size()
        self.update()

    def set_bg_opacity(self, pct: int) -> None:
        val = max(0, min(90, int(pct)))
        if val != self.bg_opacity:
            self.bg_opacity = val
            self.update()

    def set_vertical_layout(self, vertical: bool) -> None:
        val = bool(vertical)
        if val != self.vertical_layout:
            self.vertical_layout = val
            self._recompute_size()
            self.update()

    def tooltip_at(self, pt: QPointF) -> str:
        spec = self._logical_draw_spec
        ratio = spec[3] if spec and spec[3] > 0.0 else 1.0
        lx = pt.x() / ratio
        ly = pt.y() / ratio
        for rect, tip in self._hit_rects:
            if rect.contains(lx, ly):
                return tip
        return ""

    def _grid_metrics(self, recipes: List[Dict[str, Any]], base_s: float) -> Tuple[int, int, int, int, int, int, int, int, int, int, int, int]:
        pad = max(6, int(round(7 * base_s)))
        hdr = max(20, int(round(22 * base_s)))
        base_sz = max(24, int(round(28 * base_s)))
        part_sz = max(20, int(round(24 * base_s)))
        arrow_w = max(14, int(round(16 * base_s)))
        plus_w = max(9, int(round(11 * base_s)))
        pill_pad_x = max(5, int(round(6 * base_s)))
        pill_pad_y = max(3, int(round(4 * base_s)))
        col_gap = max(5, int(round(6 * base_s)))
        row_gap = max(4, int(round(5 * base_s)))
        max_parts = max([len(r.get("components") or ()) for r in recipes] + [3])
        max_parts = max(1, min(4, max_parts))
        cell_w = pill_pad_x * 2 + base_sz + arrow_w + max_parts * part_sz + max(0, max_parts - 1) * plus_w
        cell_h = base_sz + pill_pad_y * 2
        n_rec = len(recipes)
        if self.vertical_layout:
            cols = 1
        elif n_rec >= 19:
            cols = 3
        elif n_rec >= 7:
            cols = 2
        else:
            cols = 1
        return pad, hdr, base_sz, part_sz, arrow_w, plus_w, pill_pad_x, col_gap, row_gap, cell_w, cell_h, cols

    def _recompute_size(self) -> None:
        s = max(0.25, min(3.50, float(self.scale_factor or 1.0)))
        base_s = max(0.95, s)
        ratio = s / base_s
        fg = (self.model or {}).get("forging") if isinstance(self.model, dict) else {}
        recipes = _smithing_hud_recipes(fg if isinstance(fg, dict) else {})
        pad, hdr, _bs, _ps, _aw, _pw, _px, col_gap, row_gap, cell_w, cell_h, cols = self._grid_metrics(recipes, base_s)
        if not recipes:
            lw = max(168, int(round(180 * base_s)))
            lh = 2 * pad + hdr + max(24, int(round(28 * base_s)))
        else:
            rows = (len(recipes) + cols - 1) // cols
            lw = 2 * pad + cols * cell_w + max(0, cols - 1) * col_gap
            lh = 2 * pad + hdr + max(4, int(round(5 * base_s))) + rows * cell_h + max(0, rows - 1) * row_gap
        self._logical_draw_spec = (lw, lh, base_s, ratio)
        self.setFixedSize(max(120, int(round(lw * ratio))), max(44, int(round(lh * ratio))))

    def paintEvent(self, _event) -> None:
        spec = self._logical_draw_spec
        if spec is None:
            self._recompute_size()
            spec = self._logical_draw_spec or (self.width(), self.height(), self.scale_factor, 1.0)
        lw, _lh, base_s, ratio = spec
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        if self.bg_opacity > 0:
            bg_alpha = int(round(self.bg_opacity * 2.55))
            bd_alpha = min(145, int(round(self.bg_opacity * 1.75)))
            rad = max(3.5, 7.0 * float(self.scale_factor))
            p.setBrush(QColor(self.theme_bg.red(), self.theme_bg.green(), self.theme_bg.blue(), bg_alpha))
            p.setPen(QPen(QColor(self.theme_border.red(), self.theme_border.green(), self.theme_border.blue(), bd_alpha), 1.0))
            p.drawRoundedRect(QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0), rad, rad)
        if ratio < 0.999:
            p.scale(ratio, ratio)

        fg = (self.model or {}).get("forging") if isinstance(self.model, dict) else {}
        fg_d = fg if isinstance(fg, dict) else {}
        recipes = _smithing_hud_recipes(fg_d)
        pad, hdr, base_sz, part_sz, arrow_w, plus_w, pill_pad_x, col_gap, row_gap, cell_w, cell_h, cols = self._grid_metrics(recipes, base_s)
        dirs = self.search_dirs or [Path(d) for d in _icon_search_dirs(state_dir() / "icons")]

        shadow_c = QColor(getattr(game_overlay, "SHADOW", "#101010"))
        avail_c = QColor("#4ade80")
        gold_c = QColor("#fbbf24")
        missing_c = QColor(getattr(game_overlay, "MISSING_FG", "#9aa4ad"))
        accent_c = self.theme_accent

        hdr_font = QFont()
        hdr_font.setPointSizeF(max(8.0, 9.5 * base_s))
        hdr_font.setBold(True)
        sym_font = QFont()
        sym_font.setPointSizeF(max(9.0, 11.0 * base_s))
        sym_font.setBold(True)
        plus_font = QFont()
        plus_font.setPointSizeF(max(8.0, 9.5 * base_s))
        plus_font.setBold(True)
        badge_font = QFont()
        badge_font.setPointSizeF(max(6.2, 7.4 * base_s))
        badge_font.setBold(True)

        hit_rects: List[Tuple[QRectF, str]] = []
        enabled = bool(fg_d.get("enabled"))
        crafted_n = sum(1 for r in recipes if r["forged"])
        total_n = len(recipes) or int(fg_d.get("total_recipes") or 0)
        ready_n = sum(1 for r in recipes if r["ready"])

        # Ultra-compact header: [Anvil] 2/30  ★2          [Membership Card icon]
        y = float(pad)
        hdr_ic_sz = max(16, hdr - 2)
        hdr_pm = _resolve_hud_icon_candidates(("Forge_Biggoron", "Forge_Medigoron"), dirs, hdr_ic_sz, owned=enabled)
        hx = float(pad)
        if not hdr_pm.isNull():
            p.drawPixmap(int(round(hx)), int(round(y + (hdr - hdr_pm.height()) * 0.5)), hdr_pm)
            hx += hdr_pm.width() + max(5, int(round(6 * base_s)))

        cnt_txt = f"{crafted_n}/{total_n}" if enabled else "Off"
        _HudCanvas._draw_outlined_text(
            p,
            QRectF(hx, y, max(48.0, 64.0 * base_s), hdr),
            cnt_txt,
            self.theme_text if enabled else missing_c,
            shadow_c,
            hdr_font,
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
        )
        fm_hdr = QFontMetricsF(hdr_font)
        hx += fm_hdr.horizontalAdvance(cnt_txt) + max(8, int(round(10 * base_s)))
        if enabled and ready_n > 0:
            _HudCanvas._draw_outlined_text(
                p,
                QRectF(hx, y, max(42.0, 56.0 * base_s), hdr),
                f"★ {ready_n}",
                avail_c,
                shadow_c,
                hdr_font,
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            )

        need_card = bool(fg_d.get("membership_required", True))
        if enabled and need_card:
            has_card = bool(fg_d.get("membership_card"))
            card_cands = fg_d.get("membership_icon_candidates") or ("Item_ClaimCheck", "Forge_MembershipCard")
            c_pm = _resolve_hud_icon_candidates(card_cands, dirs, hdr_ic_sz, owned=has_card, ghost_unowned=not has_card)
            if not c_pm.isNull():
                cx_ic = lw - pad - c_pm.width()
                cy_ic = y + (hdr - c_pm.height()) * 0.5
                p.drawPixmap(int(round(cx_ic)), int(round(cy_ic)), c_pm)
                hit_rects.append((
                    QRectF(cx_ic, cy_ic, c_pm.width(), c_pm.height()),
                    "Biggoron Membership Card (Owned)" if has_card else "Biggoron Membership Card (Not acquired)",
                ))

        y += hdr + max(4, int(round(5 * base_s)))

        if not recipes:
            _HudCanvas._draw_outlined_text(
                p,
                QRectF(pad, y, lw - 2 * pad, max(20, int(round(24 * base_s)))),
                "Forging disabled" if not enabled else "No active recipes",
                missing_c,
                shadow_c,
                plus_font,
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            )
            self._hit_rects = hit_rects
            p.end()
            return

        pill_rad = max(5.0, 6.0 * base_s)
        for idx, rec in enumerate(recipes):
            col_i = idx % cols
            row_i = idx // cols
            rx = float(pad + col_i * (cell_w + col_gap))
            ry = float(y + row_i * (cell_h + row_gap))
            pill_rect = QRectF(rx, ry, cell_w, cell_h)
            hit_rects.append((pill_rect, rec["tooltip"]))

            is_forged = bool(rec["forged"])
            is_ready = bool(rec["ready"])
            is_ready_now = bool(rec["ready_now"])
            has_any = int(rec["owned_count"]) > 0

            if is_ready_now:
                bg_c = QColor(28, 110, 64, 96)
                bd_c = QColor("#4ade80")
                bd_w = max(1.6, 1.9 * base_s)
                arrow_c = avail_c
            elif is_ready:
                bg_c = QColor(145, 98, 18, 92)
                bd_c = QColor("#fbbf24")
                bd_w = max(1.5, 1.8 * base_s)
                arrow_c = gold_c
            elif is_forged:
                bg_c = QColor(14, 24, 22, 78)
                bd_c = QColor(100, 116, 139, 68)
                bd_w = 1.0
                arrow_c = QColor(148, 163, 184, 135)
            elif has_any:
                bg_c = QColor(255, 255, 255, 18)
                bd_c = QColor(148, 163, 184, 72)
                bd_w = 1.0
                arrow_c = QColor(203, 213, 225, 180)
            else:
                bg_c = QColor(0, 0, 0, 38)
                bd_c = QColor(148, 163, 184, 34)
                bd_w = 1.0
                arrow_c = QColor(148, 163, 184, 110)

            p.save()
            p.setBrush(bg_c)
            p.setPen(QPen(bd_c, bd_w))
            p.drawRoundedRect(pill_rect.adjusted(0.5, 0.5, -0.5, -0.5), pill_rad, pill_rad)
            p.restore()

            # 1. Base item icon (greyed out when unforged, full color when forged)
            bx = rx + pill_pad_x
            by = ry + (cell_h - base_sz) * 0.5
            base_pm = _resolve_hud_icon_candidates(
                rec["base_icons"],
                dirs,
                base_sz,
                owned=is_forged,
                ghost_unowned=False,
            )
            if not base_pm.isNull():
                p.drawPixmap(
                    int(round(bx + (base_sz - base_pm.width()) * 0.5)),
                    int(round(by + (base_sz - base_pm.height()) * 0.5)),
                    base_pm,
                )
            else:
                _HudCanvas._draw_outlined_text(
                    p,
                    QRectF(bx, by, base_sz, base_sz),
                    rec["label"][:2].upper(),
                    self.theme_text if is_forged else missing_c,
                    shadow_c,
                    badge_font,
                    Qt.AlignmentFlag.AlignCenter,
                )

            tier_txt = str(rec.get("tier_badge") or "")
            if tier_txt:
                _HudCanvas._draw_outlined_text(
                    p,
                    QRectF(bx, by, base_sz, base_sz),
                    tier_txt,
                    accent_c if is_forged else (gold_c if is_ready else QColor("#cbd5e1")),
                    shadow_c,
                    badge_font,
                    Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom,
                )

            if is_forged:
                _HudCanvas._draw_outlined_text(
                    p,
                    QRectF(bx, by - 1.0, base_sz + 1.0, base_sz),
                    "✓",
                    avail_c,
                    shadow_c,
                    badge_font,
                    Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop,
                )

            # 2. Arrow: Base ← Part 1 + Part 2 + Part 3
            ax = bx + base_sz
            _HudCanvas._draw_outlined_text(
                p,
                QRectF(ax, ry, arrow_w, cell_h),
                "←",
                arrow_c,
                shadow_c,
                sym_font,
                Qt.AlignmentFlag.AlignCenter,
            )

            # 3. Component part icons separated by '+'
            cx = ax + arrow_w
            comps = rec.get("components") or ()
            for ci, comp in enumerate(comps):
                c_owned = bool(comp.get("owned")) or is_forged
                cy = ry + (cell_h - part_sz) * 0.5
                c_pm = _resolve_hud_icon_candidates(
                    comp.get("icons") or (),
                    dirs,
                    part_sz,
                    owned=c_owned,
                    ghost_unowned=False,
                )
                if not c_pm.isNull():
                    if is_forged:
                        p.save()
                        p.setOpacity(0.72)
                        p.drawPixmap(
                            int(round(cx + (part_sz - c_pm.width()) * 0.5)),
                            int(round(cy + (part_sz - c_pm.height()) * 0.5)),
                            c_pm,
                        )
                        p.restore()
                    else:
                        p.drawPixmap(
                            int(round(cx + (part_sz - c_pm.width()) * 0.5)),
                            int(round(cy + (part_sz - c_pm.height()) * 0.5)),
                            c_pm,
                        )
                else:
                    _HudCanvas._draw_outlined_text(
                        p,
                        QRectF(cx, cy, part_sz, part_sz),
                        "●" if c_owned else "○",
                        avail_c if c_owned else missing_c,
                        shadow_c,
                        badge_font,
                        Qt.AlignmentFlag.AlignCenter,
                    )
                cx += part_sz
                if ci + 1 < len(comps):
                    plus_col = arrow_c if is_ready else QColor(148, 163, 184, 150)
                    _HudCanvas._draw_outlined_text(
                        p,
                        QRectF(cx, ry, plus_w, cell_h),
                        "+",
                        plus_col,
                        shadow_c,
                        plus_font,
                        Qt.AlignmentFlag.AlignCenter,
                    )
                    cx += plus_w

        self._hit_rects = hit_rects
        p.end()


class QtSmithingHud(QtGameHud):
    """Dedicated translucent in-game HUD window showing icon-only Smithing equations."""

    def __init__(self, state: QtAppState, fonts: FontsQt, position_file: Optional[Path] = None) -> None:
        pos_f = Path(position_file) if position_file else (state_dir() / "smithing_pos.json")
        super().__init__(state, fonts, position_file=pos_f)
        self.setWindowTitle("OoT Randomizer Smithing HUD")
        self._opacity_key: str = "smithing"
        self._default_norm_pos: Tuple[float, float] = (0.04, 0.48)
        self.panel.layout().removeWidget(self.canvas)
        self.canvas.deleteLater()
        self.canvas = _SmithingCanvas(self.panel)
        self.panel.layout().addWidget(self.canvas)
        self._configure_aux_hover_bar("Hide Smithing HUD window")
        self.smithing_layout_btn = QPushButton("⇕", self.panel)
        self.smithing_layout_btn.setSizePolicy(self.close_btn.sizePolicy())
        self.smithing_layout_btn.setFixedWidth(20)
        self.smithing_layout_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.smithing_layout_btn.setToolTip("Switch Smithing HUD between Grid and Vertical 1-column strip")
        self.smithing_layout_btn.clicked.connect(self._toggle_smithing_layout)
        pl = self.panel.layout()
        hl = pl.itemAt(0).layout() if (pl is not None and pl.count() > 0 and pl.itemAt(0) is not None) else None
        if hl is not None:
            idx = hl.indexOf(self.close_btn)
            if idx >= 0:
                hl.insertWidget(idx, self.smithing_layout_btn)
            else:
                hl.addWidget(self.smithing_layout_btn)
        self._hover_controls = [self.opacity_slider, self.minus_btn, self.plus_btn, self.smithing_layout_btn, self.close_btn]
        self._sync_sections_from_state()
        self._set_controls_hovered(False)

    def _toggle_smithing_layout(self) -> None:
        cur = bool(getattr(self.state, "hud_smithing_vertical", self.canvas.vertical_layout))
        nxt = not cur
        if self.state is not None and hasattr(self.state, "set_hud_smithing_vertical"):
            self.state.set_hud_smithing_vertical(nxt)
        else:
            self.canvas.set_vertical_layout(nxt)
            self.smithing_layout_btn.setText("⊞" if nxt else "⇕")
            self._refresh_hud_geometry()

    def event(self, event) -> bool:
        if event.type() == QEvent.Type.ToolTip and hasattr(self, "canvas") and hasattr(self.canvas, "tooltip_at"):
            from PySide6.QtWidgets import QToolTip
            local_pt = self.canvas.mapFrom(self, event.pos())
            tip = self.canvas.tooltip_at(QPointF(local_pt))
            if tip:
                QToolTip.showText(event.globalPos(), tip, self)
            else:
                QToolTip.hideText()
            return True
        return super().event(event)

    def _sync_sections_from_state(self) -> None:
        bg_op = (
            self.state.effective_hud_opacity("smithing")
            if (self.state is not None and hasattr(self.state, "effective_hud_opacity"))
            else (max(0, min(90, int(getattr(self.state, "hud_bg_opacity", 0) or 0))) if self.state is not None else 0)
        )
        self.opacity_slider.blockSignals(True)
        self.opacity_slider.setValue(bg_op)
        self.opacity_slider.blockSignals(False)
        self.canvas.set_bg_opacity(bg_op)
        vertical = bool(getattr(self.state, "hud_smithing_vertical", False)) if self.state is not None else False
        if hasattr(self.canvas, "set_vertical_layout"):
            self.canvas.set_vertical_layout(vertical)
        if hasattr(self, "smithing_layout_btn"):
            self.smithing_layout_btn.setText("⊞" if vertical else "⇕")
            self.smithing_layout_btn.setToolTip(
                "Switch Smithing HUD to Grid layout" if vertical else "Switch Smithing HUD to Vertical 1-column strip"
            )
        tb, tbd, ta, tt = _resolve_theme_colors(self.state)
        if (tb, tbd, ta, tt) != (self.canvas.theme_bg, self.canvas.theme_border, self.canvas.theme_accent, self.canvas.theme_text):
            self.canvas.theme_bg, self.canvas.theme_border, self.canvas.theme_accent, self.canvas.theme_text = tb, tbd, ta, tt
            self.canvas.update()
        eff_sc = self._effective_scale()
        if hasattr(self.canvas, "scale_factor") and abs(self.canvas.scale_factor - eff_sc) >= 0.005:
            self.canvas.set_data(self.canvas.model, eff_sc, getattr(self.canvas, "search_dirs", []))
        _apply_panel_hover_theme(self)
        self._refresh_hud_geometry()
        if self.isVisible():
            self._ensure_within_screen_bounds()
