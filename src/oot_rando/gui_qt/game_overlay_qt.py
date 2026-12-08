import ctypes
# Native PySide6 translucent in-game live item & check tracking HUD for Linux (Wayland/X11) and Windows.
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QImage, QPainter, QPainterPath, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QSlider, QVBoxLayout, QWidget

from oot_rando.gui.party_save_card import _icon_search_dirs
from oot_rando.gui_qt.state import QtAppState
from oot_rando.gui_qt.theme_qt import FontsQt
from oot_rando.paths import state_dir
from oot_rando.tracker import game_overlay, live_memory

_HUD_PIXMAP_CACHE: Dict[Tuple[str, int, bool, bool], QPixmap] = {}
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


class _LayerShellBridge:
    """Binds a QWindow to Wayland wlr-layer-shell OVERLAY layer via libLayerShellQtInterface.so.6."""

    _lib = None
    _checked = False
    _fn_screen_cfg = None
    _fn_set_screen = None
    _fn_active_scr = None
    _fn_close_dismissed = None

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
        if not sys.platform.startswith("linux"):
            return None
        for cand in ("/usr/lib/libLayerShellQtInterface.so.6", "libLayerShellQtInterface.so.6"):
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
    def configure(cls, widget: QWidget, left: int = 16, top: int = 16, target_screen=None) -> Optional[int]:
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
            lib._ZN12LayerShellQt6Window24setKeyboardInteractivityENS0_21KeyboardInteractivityE(lw_vp, 0)
            m = cls._QMargins(max(0, int(left)), max(0, int(top)), 0, 0)
            lib._ZN12LayerShellQt6Window10setMarginsERK8QMargins(lw_vp, ctypes.byref(m))
            return int(lw)
        except Exception:
            return None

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


def _win32_emulator_window_open(win: Any, emulators: Any) -> bool:
    wanted = {str(e).lower() for e in (emulators or ()) if e}
    if not wanted:
        return False
    matched = [False]
    names: Dict[int, bool] = {}

    def visit(hwnd: int, _lparam: int) -> bool:
        if win.user32.IsWindowVisible(hwnd):
            pid = win.pid(hwnd)
            if pid not in names:
                exe = win.exe(pid)
                names[pid] = bool(exe and Path(exe).name.lower() in wanted)
            if names[pid]:
                rect = win.client_rect(hwnd)
                if rect and rect[2] > 0 and rect[3] > 0:
                    matched[0] = True
                    return False
        return True

    win.user32.EnumWindows(win.enum_proc(visit), 0)
    return matched[0]


def _apply_kwin_keep_above(window_title: str, offset_x: int = 16, offset_y: int = 16) -> None:
    if not sys.platform.startswith("linux"):
        return
    if "KDE" not in (os.environ.get("XDG_CURRENT_DESKTOP") or "").upper():
        return
    qdbus_bin = shutil.which("qdbus6") or shutil.which("qdbus")
    if not qdbus_bin:
        return
    tokens_json = json.dumps(_kwin_game_tokens())
    js = (
        "var wins = workspace.windowList ? workspace.windowList() : workspace.clientList();"
        "var tokens = " + tokens_json + ";"
        "var hud = null, game = null;"
        "for (var i = 0; i < wins.length; ++i) {"
        "  var w = wins[i];"
        "  var cap = String(w.caption || '');"
        "  var capLow = cap.toLowerCase();"
        "  var cls = String(w.resourceClass || '').toLowerCase();"
        "  var rname = String(w.resourceName || '').toLowerCase();"
        "  if (cap.indexOf(" + json.dumps(window_title) + ") !== -1) { hud = w; continue; }"
        "  for (var t = 0; t < tokens.length; ++t) {"
        "    var tok = tokens[t];"
        "    if (cls.indexOf(tok) !== -1 || rname.indexOf(tok) !== -1 || capLow.indexOf(tok) !== -1) { game = w; break; }"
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
        subprocess.run([qdbus_bin, "org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting.unloadScript", "oot_hud_keepabove"], capture_output=True, timeout=1.0)
        out = subprocess.run(
            [qdbus_bin, "org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting.loadScript", tmp_path, "oot_hud_keepabove"],
            capture_output=True,
            text=True,
            timeout=1.5,
        )
        script_id = out.stdout.strip()
        if script_id.isdigit():
            for script_path in ("/Scripting/Script" + script_id, "/" + script_id):
                subprocess.run([qdbus_bin, "org.kde.KWin", script_path, "org.kde.kwin.Script.run"], capture_output=True, timeout=1.0)
            subprocess.run([qdbus_bin, "org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting.unloadScript", "oot_hud_keepabove"], capture_output=True, timeout=1.0)
    except Exception:
        pass
    finally:
        if tmp_path:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


class _HudCanvas(QWidget):
    """Mozencaz v0.8.5 borderless HUD renderer with outlined text and floating icons."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.model: Dict[str, Any] = game_overlay.overlay_model({}, set(), set(), [], {})
        self.scale_factor: float = 1.0
        self.search_dirs: List[Path] = [Path(d) for d in _icon_search_dirs(state_dir() / "icons")]
        self.sections: Dict[str, bool] = {
            "rewards": True,
            "songs": True,
            "keys": True,
            "souls": True,
            "rupees": True,
            "skulltulas": True,
            "hearts": True,
            "heart_pieces": True,
            "checks": True,
        }
        self.bg_opacity: int = 0
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._recompute_size()

    @property
    def show_songs(self) -> bool:
        return bool(self.sections.get("songs", True))

    @property
    def show_keys(self) -> bool:
        return bool(self.sections.get("keys", True))

    def _visible_cells(self) -> List[List[Dict[str, Any]]]:
        cells = self.model.get("cells") or []
        if self.sections.get("rewards", True):
            return list(cells)
        return list(cells[:3])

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

    def _metrics(self) -> Tuple[int, int, int, int]:
        s = self.scale_factor
        cell = max(16, int(round(26 * s)))
        gap = max(2, int(round(2 * s)))
        pad = max(2, int(round(3 * s)))
        line = max(12, int(round(15 * s)))
        return cell, gap, pad, line

    def _recompute_size(self) -> None:
        cell, gap, pad, line = self._metrics()
        s = self.scale_factor
        cells = self._visible_cells()
        songs = (self.model.get("songs") or []) if self.sections.get("songs", True) else []
        keys = (self.model.get("keys") or []) if self.sections.get("keys", True) else []
        cols = max([len(row) for row in cells] + [len(keys)] + [9])
        w = 2 * pad + cols * cell + max(0, cols - 1) * gap
        rows = len(cells)
        h = 2 * pad + rows * (cell + gap)
        if songs:
            flat_songs = [sg for srow in songs for sg in srow]
            n_songs = max(1, len(flat_songs))
            avail_w = w - 2 * pad
            sgap = max(2, int(round(2 * s)))
            ggap = max(4, int(round(6 * s))) if len(songs) > 1 and len(songs[0]) < n_songs else sgap
            total_gaps = max(0, n_songs - 1) * sgap + (ggap - sgap if len(songs) > 1 else 0)
            scell = max(14, int((avail_w - total_gaps) // n_songs))
            h += scell + gap + max(2, int(round(2 * s)))
        if keys:
            h += cell + gap
        text_lines = (
            int(self._has_counter_row())
            + int(bool(self.model.get("souls")) and bool(self.sections.get("souls", True)))
            + int(bool(self.sections.get("checks", True)))
        )
        if text_lines > 0:
            h += max(3, int(round(4 * s))) + text_lines * line
        self.setFixedSize(max(160, w), max(64, h))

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
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        if self.bg_opacity > 0:
            bg_alpha = int(round(self.bg_opacity * 2.55))
            bd_alpha = min(130, int(round(self.bg_opacity * 1.6)))
            rad = max(4.0, 7.0 * self.scale_factor)
            p.setBrush(QColor(12, 22, 18, bg_alpha))
            p.setPen(QPen(QColor(217, 177, 59, bd_alpha), 1.0))
            p.drawRoundedRect(QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0), rad, rad)

        text_c = QColor(getattr(game_overlay, "TEXT", "#f5f5f5"))
        shadow_c = QColor(getattr(game_overlay, "SHADOW", "#101010"))
        accent_c = QColor(getattr(game_overlay, "ACCENT", "#f0c850"))
        missing_c = QColor(getattr(game_overlay, "MISSING_FG", "#9aa4ad"))
        unknown_c = QColor(getattr(game_overlay, "UNKNOWN_FG", "#6e7780"))
        boss_icon_name = getattr(game_overlay, "BOSS_KEY_ICON", "Item_Dungeon_BossKey")

        cell, gap, pad, line = self._metrics()
        s = self.scale_factor
        w = self.width()

        abbr_font = QFont()
        abbr_font.setPointSizeF(max(6.5, 8.0 * s))
        abbr_font.setBold(True)

        level_font = QFont()
        level_font.setPointSizeF(max(6.0, 7.2 * s))
        level_font.setBold(True)

        small_font = QFont()
        small_font.setPointSizeF(max(5.8, 6.6 * s))
        small_font.setBold(True)

        bold_font = QFont()
        bold_font.setPointSizeF(max(7.5, 9.0 * s))
        bold_font.setBold(True)

        y = pad
        cells = self._visible_cells()
        for row in cells:
            x = pad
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
                        lrect = QRectF(x, y, cell - max(1.0, s), cell)
                        self._draw_outlined_text(
                            p, lrect, str(lvl), accent_c, shadow_c, level_font,
                            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom,
                        )
                elif shape and state != "unknown":
                    inset = max(3.0, 5.0 * s)
                    fill = QColor(col_hex) if owned else QColor(0, 0, 0, 0)
                    edge = text_c if owned else missing_c
                    p.setBrush(QBrush(fill) if owned else Qt.BrushStyle.NoBrush)
                    if shape == "stone":
                        p.setPen(QPen(edge, max(1.2, 1.6 * s)))
                        poly = QPolygonF([
                            QPointF(x + cell / 2.0, y + inset),
                            QPointF(x + cell - inset, y + cell / 2.0),
                            QPointF(x + cell / 2.0, y + cell - inset),
                            QPointF(x + inset, y + cell / 2.0),
                        ])
                        p.drawPolygon(poly)
                    else:
                        p.setPen(QPen(edge, max(1.4, 2.0 * s)))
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
                        lrect = QRectF(x, y, cell - max(1.0, s), cell)
                        self._draw_outlined_text(
                            p, lrect, str(lvl), accent_c, shadow_c, level_font,
                            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom,
                        )
                x += cell + gap
            y += cell + gap

        # Floating borderless songs row (preserves song tracking in Mozencaz style)
        songs = (self.model.get("songs") or []) if self.show_songs else []
        if songs:
            flat_songs = [sg for srow in songs for sg in srow]
            split_at = len(songs[0]) if len(songs) > 1 else -1
            n_songs = max(1, len(flat_songs))
            avail_w = w - 2 * pad
            sgap = max(2, int(round(2 * s)))
            ggap = max(4, int(round(6 * s))) if 0 < split_at < n_songs else sgap
            total_gaps = max(0, n_songs - 1) * sgap + (ggap - sgap if 0 < split_at < n_songs else 0)
            scell = max(14, int((avail_w - total_gaps) // n_songs))
            row_w = n_songs * scell + total_gaps
            sx = pad + (avail_w - row_w) / 2.0
            y += max(2, int(round(2 * s)))
            for s_idx, sg in enumerate(flat_songs):
                if s_idx == split_at and split_at > 0:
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

        # Dungeon keys row: abbr top-left, boss key icon top-right, small key count bottom-center
        keys = (self.model.get("keys") or []) if self.show_keys else []
        if keys:
            x = pad
            bk_sz = max(10, int(round(13 * s)))
            for entry in keys:
                small = entry.get("small")
                boss = entry.get("boss")
                if boss is not None:
                    mark = _resolve_hud_icon(boss_icon_name, self.search_dirs, bk_sz, bool(boss))
                    if not mark.isNull():
                        p.drawPixmap(
                            int(round(x + cell - mark.width())),
                            int(round(y)),
                            mark,
                        )
                    else:
                        d = max(5.0, 7.0 * s)
                        p.setPen(QPen(QColor("#d9b13b") if boss else missing_c, 1.2))
                        p.setBrush(QColor("#d9b13b") if boss else Qt.BrushStyle.NoBrush)
                        p.drawEllipse(QRectF(x + cell - d - 1, y + 1, d, d))
                abbr_r = QRectF(x + 1, y, cell, cell * 0.55)
                self._draw_outlined_text(
                    p, abbr_r, str(entry.get("abbr") or ""),
                    text_c if entry.get("complete") else missing_c,
                    shadow_c, small_font, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
                )
                if small:
                    fill = accent_c if small[0] >= small[1] else (text_c if small[0] else missing_c)
                    cnt_r = QRectF(x, y, cell, cell)
                    self._draw_outlined_text(
                        p, cnt_r, f"{small[0]}/{small[1]}", fill, shadow_c, level_font,
                        Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignBottom,
                    )
                x += cell + gap
            y += cell + gap

        y += max(3, int(round(4 * s)))

        def _draw_count(name: str, done_v: int, total_v: int) -> None:
            nonlocal y
            row_r = QRectF(pad, y, w - 2 * pad, line)
            self._draw_outlined_text(
                p, row_r, name, text_c, shadow_c, bold_font,
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            )
            self._draw_outlined_text(
                p, row_r, f"{done_v}/{total_v}", accent_c, shadow_c, bold_font,
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
            )
            y += line

        # Dynamic counters row: Gold Skulltulas, Total Hearts, Heart Pieces, and Rupees
        if self._has_counter_row():
            stat_ico = max(11, int(round(13 * s)))
            ico_gap = max(3.0, 3.0 * s)
            p.setFont(bold_font)
            fm_bold = p.fontMetrics()
            counter_widgets = []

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

            if self.sections.get("skulltulas", True):
                skulls = max(0, int(self.model.get("skulltulas") or 0))
                gs_txt = str(skulls)
                gs_tw = fm_bold.horizontalAdvance(gs_txt)
                gs_pm = _resolve_hud_icon("Item_Token_Gold", self.search_dirs, stat_ico, skulls > 0)
                gs_iw = float(gs_pm.width()) if not gs_pm.isNull() else float(16 * s)
                gs_w = gs_iw + ico_gap + gs_tw

                def _draw_gs(bx: float, _gs=skulls, _txt=gs_txt, _pm=gs_pm, _iw=gs_iw, _tw=gs_tw) -> None:
                    if not _pm.isNull():
                        p.drawPixmap(int(round(bx)), int(round(y + (line - _pm.height()) / 2.0)), _pm)
                    else:
                        self._draw_outlined_text(
                            p, QRectF(bx, y, _iw + 4, line), "GS", QColor("#e6c253"), shadow_c, small_font,
                            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                        )
                    self._draw_outlined_text(
                        p, QRectF(bx + _iw + ico_gap, y, _tw + 6.0, line), _txt,
                        QColor("#e6c253") if _gs > 0 else missing_c, shadow_c, bold_font,
                        Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                    )

                counter_widgets.append(("skulltulas", gs_w, _draw_gs))

            if self.sections.get("hearts", True):
                hearts_n = max(3, int(self.model.get("hearts") or 3))
                ht_txt = str(hearts_n)
                ht_tw = fm_bold.horizontalAdvance(ht_txt)
                ht_ico = float(stat_ico)
                ht_w = ht_ico + ico_gap + ht_tw

                def _draw_hearts(bx: float, _hn=hearts_n, _txt=ht_txt, _ico=ht_ico, _tw=ht_tw) -> None:
                    hy = y + (line - _ico) / 2.0
                    hpath = _make_heart_path(bx, hy, _ico)
                    p.save()
                    p.setBrush(QColor("#e03e52"))
                    p.setPen(QPen(QColor("#ffd6dc"), max(0.9, 1.0 * s)))
                    p.drawPath(hpath)
                    p.restore()
                    self._draw_outlined_text(
                        p, QRectF(bx + _ico + ico_gap, y, _tw + 6.0, line), _txt,
                        QColor("#ff8fa0") if _hn > 3 else text_c, shadow_c, bold_font,
                        Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                    )

                counter_widgets.append(("hearts", ht_w, _draw_hearts))

            if self.sections.get("heart_pieces", True):
                hp = max(0, int(self.model.get("heart_pieces") or 0)) % 4
                hp_txt = f"{hp}/4"
                hp_tw = fm_bold.horizontalAdvance(hp_txt)
                hp_ico = float(stat_ico)
                hp_w = hp_ico + ico_gap + hp_tw

                def _draw_hp(bx: float, _hp=hp, _txt=hp_txt, _ico=hp_ico, _tw=hp_tw) -> None:
                    hy = y + (line - _ico) / 2.0
                    cxh = bx + _ico * 0.5
                    hpath = _make_heart_path(bx, hy, _ico)
                    p.save()
                    p.setClipPath(hpath)
                    p.fillRect(QRectF(bx, hy, _ico, _ico), QColor(52, 58, 64, 195))
                    half_h = _ico * 0.5
                    quads = (
                        QRectF(bx + half_h, hy, half_h + 1.0, half_h),
                        QRectF(bx + half_h, hy + half_h, half_h + 1.0, half_h + 1.0),
                        QRectF(bx, hy + half_h, half_h, half_h + 1.0),
                        QRectF(bx, hy, half_h, half_h),
                    )
                    for q_idx in range(_hp):
                        p.fillRect(quads[q_idx], QColor("#e8566a"))
                    p.setPen(QPen(QColor(16, 16, 16, 180), max(0.8, 0.9 * s)))
                    p.drawLine(QPointF(cxh, hy), QPointF(cxh, hy + _ico))
                    p.drawLine(QPointF(bx, hy + half_h), QPointF(bx + _ico, hy + half_h))
                    p.restore()
                    p.setBrush(Qt.BrushStyle.NoBrush)
                    p.setPen(QPen(QColor("#f5d6db") if _hp > 0 else missing_c, max(1.0, 1.1 * s)))
                    p.drawPath(hpath)
                    self._draw_outlined_text(
                        p, QRectF(bx + _ico + ico_gap, y, _tw + 6.0, line), _txt,
                        QColor("#f2798a") if _hp > 0 else missing_c, shadow_c, bold_font,
                        Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                    )

                counter_widgets.append(("heart_pieces", hp_w, _draw_hp))

            if self.sections.get("rupees", True):
                rupees = max(0, int(self.model.get("rupees") or 0))
                rp_txt = str(rupees)
                rp_tw = fm_bold.horizontalAdvance(rp_txt)
                rp_pm = _resolve_hud_icon("Obj_Rupee_Green", self.search_dirs, stat_ico, rupees > 0)
                rp_iw = float(rp_pm.width()) if not rp_pm.isNull() else float(12 * s)
                rp_w = rp_iw + ico_gap + rp_tw

                def _draw_rp(bx: float, _rp=rupees, _txt=rp_txt, _pm=rp_pm, _iw=rp_iw, _tw=rp_tw) -> None:
                    if not _pm.isNull():
                        p.drawPixmap(int(round(bx)), int(round(y + (line - _pm.height()) / 2.0)), _pm)
                    else:
                        self._draw_outlined_text(
                            p, QRectF(bx, y, _iw + 2, line), "◆", QColor("#5ce08e"), shadow_c, small_font,
                            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                        )
                    self._draw_outlined_text(
                        p, QRectF(bx + _iw + ico_gap, y, _tw + 6.0, line), _txt,
                        QColor("#5ce08e") if _rp > 0 else missing_c, shadow_c, bold_font,
                        Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                    )

                counter_widgets.append(("rupees", rp_w, _draw_rp))

            avail_cw = max(1.0, float(w - 2 * pad))
            n_cw = len(counter_widgets)
            if n_cw == 1:
                cname, cw, cdraw = counter_widgets[0]
                if cname == "rupees":
                    cdraw(float(w - pad) - cw)
                elif cname in ("hearts", "heart_pieces"):
                    cdraw((w - cw) / 2.0)
                else:
                    cdraw(float(pad))
            else:
                total_cw = sum(cw for _, cw, _ in counter_widgets)
                step_gap = max(4.0, (avail_cw - total_cw) / float(n_cw - 1))
                cx_cur = float(pad)
                for idx_c, (_cname, cw, cdraw) in enumerate(counter_widgets):
                    if idx_c == n_cw - 1:
                        cx_cur = max(cx_cur, float(w - pad) - cw)
                    cdraw(cx_cur)
                    cx_cur += cw + step_gap
            y += line

        souls = self.model.get("souls")
        if souls and self.sections.get("souls", True):
            _draw_count("Souls", int(souls[0]), int(souls[1]))
        if self.sections.get("checks", True):
            _draw_count("Checks", int(self.model.get("done") or 0), int(self.model.get("total") or 0))
        p.end()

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
        self.panel.setStyleSheet(
            "QFrame#HudGlassPanel { background-color: transparent; border: none; }"
            "QFrame#HudHoverBar { background-color: rgba(22, 58, 45, 218); "
            "border: 1px solid rgba(217, 177, 59, 130); border-radius: 6px; }"
            "QFrame#HudHoverBar[idle='true'] { background-color: transparent; border: none; }"
            "QLabel { color: #f5f5f5; background: transparent; border: none; }"
            "QPushButton { color: #f4eedc; background: rgba(255, 255, 255, 18); "
            "border: 1px solid rgba(217, 177, 59, 80); border-radius: 4px; font-size: 8pt; font-weight: 700; padding: 1px 5px; }"
            "QPushButton:hover { background: rgba(217, 177, 59, 90); color: #ffffff; }"
            "QPushButton:checked { background: rgba(162, 226, 184, 55); color: #a2e2b8; border-color: rgba(162, 226, 184, 150); }"
            "QSlider::groove:horizontal { height: 4px; background: rgba(255, 255, 255, 45); border-radius: 2px; }"
            "QSlider::sub-page:horizontal { background: #d9b13b; border-radius: 2px; }"
            "QSlider::handle:horizontal { width: 10px; height: 10px; margin: -3px 0; border-radius: 5px; background: #f4eedc; border: 1px solid #d9b13b; }"
        )
        outer.addWidget(self.panel)

        p_lay = QVBoxLayout(self.panel)
        p_lay.setContentsMargins(2, 2, 2, 2)
        p_lay.setSpacing(2)

        # Hover-only control strip (fixed height so Wayland layer-shell never shifts on hover)
        self._ctrl_bar = QFrame(self.panel)
        self._ctrl_bar.setObjectName("HudHoverBar")
        self._ctrl_bar.setProperty("idle", "true")
        self._ctrl_bar.setFixedHeight(22)
        hdr = QHBoxLayout(self._ctrl_bar)
        hdr.setContentsMargins(5, 1, 4, 1)
        hdr.setSpacing(4)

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

        hdr.addStretch(1)

        self.opacity_slider = QSlider(Qt.Orientation.Horizontal, self.panel)
        self.opacity_slider.setRange(0, 90)
        self.opacity_slider.setSingleStep(5)
        self.opacity_slider.setPageStep(10)
        self.opacity_slider.setFixedWidth(48)
        self.opacity_slider.setCursor(Qt.CursorShape.PointingHandCursor)
        self.opacity_slider.setToolTip("Overlay background opacity (0% = fully transparent)")
        self.opacity_slider.valueChanged.connect(self._on_opacity_changed)
        hdr.addWidget(self.opacity_slider)

        self.opts_btn = QPushButton("Options…", self.panel)
        self.opts_btn.setToolTip("Customize visible overlay elements and background opacity")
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

        self._corner_idx: int = 3
        self.corner_btn = QPushButton("↘", self.panel)
        self.corner_btn.setToolTip("Snap overlay to Top-Left / Top-Right / Bottom-Left / Bottom-Right")
        self.corner_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.corner_btn.clicked.connect(self._cycle_corner)
        hdr.addWidget(self.corner_btn)

        minus_btn = QPushButton("−", self.panel)
        minus_btn.setToolTip("Shrink overlay")
        minus_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        minus_btn.clicked.connect(lambda: self._step_scale(-0.1))
        hdr.addWidget(minus_btn)

        plus_btn = QPushButton("+", self.panel)
        plus_btn.setToolTip("Enlarge overlay")
        plus_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        plus_btn.clicked.connect(lambda: self._step_scale(+0.1))
        hdr.addWidget(plus_btn)

        close_btn = QPushButton("×", self.panel)
        close_btn.setToolTip("Hide in-game overlay")
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.clicked.connect(self._close_clicked)
        hdr.addWidget(close_btn)

        p_lay.addWidget(self._ctrl_bar)

        self.canvas = _HudCanvas(self.panel)
        p_lay.addWidget(self.canvas)

        self._watch_timer = QTimer(self)
        self._watch_timer.setInterval(750)
        self._watch_timer.timeout.connect(self._sync_visibility)
        self._sync_mode_btn()
        self.checks_lbl.hide()
        self.gs_icon_lbl.hide()
        self.gs_val_lbl.hide()
        self.rupee_icon_lbl.hide()
        self.rupee_val_lbl.hide()
        self._hover_controls = [self.live_dot, self.opacity_slider, self.opts_btn, self.mode_btn, self.mon_btn, self.corner_btn, minus_btn, plus_btn, close_btn]
        if self.state is not None and hasattr(self.state, "hud_sections_changed"):
            self.state.hud_sections_changed.connect(self._sync_sections_from_state)
        self._sync_sections_from_state()
        self._set_controls_hovered(False)

    def _load_prefs(self) -> None:
        try:
            raw = json.loads(self.position_file.read_text(encoding="utf-8"))
            if "x" in raw and "y" in raw:
                self._saved_pos = (int(raw["x"]), int(raw["y"]))
            if "scale" in raw:
                self.scale_factor = max(0.75, min(1.6, float(raw["scale"])))
            if "pinned" in raw:
                self.auto_follow_game = not bool(raw["pinned"])
        except Exception:
            pass

    def _save_prefs(self) -> None:
        try:
            payload: Dict[str, Any] = {
                "scale": round(self.scale_factor, 2),
                "pinned": not self.auto_follow_game,
            }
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
        try:
            from PySide6.QtWidgets import QApplication
            app = QApplication.instance()
            return bool(app and "wayland" in app.platformName().lower())
        except Exception:
            return False

    def _game_running_now(self) -> bool:
        tracker = getattr(self.state, "tracker", None) if self.state is not None else None
        if tracker is not None and getattr(tracker, "live_connected", False):
            return True
        if sys.platform.startswith("linux"):
            try:
                own = os.getpid()
                if live_memory.linux_game_port_pids(own=own):
                    return True
                ignore = {own, os.getppid()} if hasattr(os, "getppid") else {own}
                emu_pids = [
                    p for p in live_memory.linux_emulator_pids(live_memory.emulator_exes(), own=own)
                    if p not in ignore
                ]
                return bool(emu_pids)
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
            self.adjustSize()

    def _on_keys_toggled(self, checked: bool) -> None:
        if self.state is not None and hasattr(self.state, "set_hud_show_keys"):
            self.state.set_hud_show_keys(checked)
        else:
            self.canvas.set_sections(self.canvas.show_songs, checked)
            self.adjustSize()

    def _on_opacity_changed(self, value: int) -> None:
        if self.state is not None and hasattr(self.state, "set_hud_bg_opacity"):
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
        self.adjustSize()

    def _sync_mode_btn(self) -> None:
        self.mode_btn.setText("Auto" if self.auto_follow_game else "Pin")

    def _step_scale(self, delta: float) -> None:
        self.scale_factor = max(0.75, min(1.6, round(self.scale_factor + delta, 2)))
        self._save_prefs()
        dirs = [Path(d) for d in _icon_search_dirs(state_dir() / "icons")]
        self.canvas.set_data(self.canvas.model, self.scale_factor, dirs)
        self.adjustSize()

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
        self._preferred_screen_name: Optional[str] = None
        self._norm_pos: Optional[Tuple[float, float]] = None
        self._bound_screen = None
        pos_path = state_dir() / "overlay_position.json"
        if pos_path.is_file():
            try:
                raw = json.loads(pos_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    sn = raw.get("screen_name")
                    if isinstance(sn, str) and sn.strip():
                        self._preferred_screen_name = sn.strip()
                    rx, ry = raw.get("rx"), raw.get("ry")
                    if isinstance(rx, (int, float)) and isinstance(ry, (int, float)):
                        self._norm_pos = (max(0.0, min(1.0, float(rx))), max(0.0, min(1.0, float(ry))))
            except Exception:
                pass

    def _save_multimon_state(self) -> None:
        self._save_prefs()
        pos_path = state_dir() / "overlay_position.json"
        try:
            data = json.loads(pos_path.read_text(encoding="utf-8")) if pos_path.is_file() else {}
            if not isinstance(data, dict):
                data = {}
            if getattr(self, "_preferred_screen_name", None):
                data["screen_name"] = self._preferred_screen_name
            if getattr(self, "_norm_pos", None) is not None:
                data["rx"] = round(float(self._norm_pos[0]), 4)
                data["ry"] = round(float(self._norm_pos[1]), 4)
            pos_path.parent.mkdir(parents=True, exist_ok=True)
            pos_path.write_text(json.dumps(data), encoding="utf-8")
        except Exception:
            pass

    def _screen_metrics(self, scr) -> Tuple[int, int, int, int]:
        if scr is not None:
            geo = scr.availableGeometry()
            if geo.width() <= 0 or geo.height() <= 0:
                geo = scr.geometry()
            if geo.width() > 0 and geo.height() > 0:
                return (geo.width(), geo.height(), geo.x(), geo.y())
        return (1920, 1080, 0, 0)

    def _effective_hud_size(self) -> Tuple[int, int]:
        sh = self.sizeHint()
        w = max(160, sh.width(), self.width())
        h = max(90, sh.height(), self.height())
        return (w, h)

    def _clamp_local_pos(self, lx: int, ly: int, scr, pad: int = 8) -> Tuple[int, int]:
        sw, sh, _, _ = self._screen_metrics(scr)
        w, h = self._effective_hud_size()
        max_x = max(0, sw - w - pad)
        max_y = max(0, sh - h - pad)
        min_x = min(pad, max_x)
        min_y = min(pad, max_y)
        return (max(min_x, min(int(lx), max_x)), max(min_y, min(int(ly), max_y)))

    def _pos_from_norm(self, rx: float, ry: float, scr, pad: int = 16) -> Tuple[int, int]:
        sw, sh, _, _ = self._screen_metrics(scr)
        w, h = self._effective_hud_size()
        span_x = max(0, sw - w - 2 * pad)
        span_y = max(0, sh - h - 2 * pad)
        lx = pad + int(round(max(0.0, min(1.0, float(rx))) * span_x))
        ly = pad + int(round(max(0.0, min(1.0, float(ry))) * span_y))
        return self._clamp_local_pos(lx, ly, scr, pad=min(8, pad))

    def _norm_from_pos(self, lx: int, ly: int, scr, pad: int = 16) -> Tuple[float, float]:
        sw, sh, _, _ = self._screen_metrics(scr)
        w, h = self._effective_hud_size()
        span_x = max(1, sw - w - 2 * pad)
        span_y = max(1, sh - h - 2 * pad)
        rx = max(0.0, min(1.0, (float(lx) - pad) / span_x))
        ry = max(0.0, min(1.0, (float(ly) - pad) / span_y))
        return (round(rx, 4), round(ry, 4))

    def _ensure_screen_controls(self) -> None:
        from PySide6.QtGui import QGuiApplication
        app = QGuiApplication.instance()
        if app is not None and not getattr(self, "_scr_signals_hooked", False):
            self._scr_signals_hooked = True
            app.screenAdded.connect(self._on_screens_changed)
            app.screenRemoved.connect(self._on_screens_changed)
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
        if self.isVisible():
            self.hide()
            self._layer_win = None
            self._ls_applied_pos = None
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

    def _resolve_target_screen(self):
        from PySide6.QtGui import QCursor, QGuiApplication
        self._load_multimon_state()
        screens = QGuiApplication.screens()
        if not screens:
            return None
        pref = getattr(self, "_preferred_screen_name", None)
        if pref:
            for s in screens:
                if s.name() == pref:
                    return s
        cur_scr = QGuiApplication.screenAt(QCursor.pos())
        if cur_scr is not None:
            return cur_scr
        return QGuiApplication.primaryScreen() or screens[0]

    def _cycle_monitor(self) -> None:
        self._cycle_screen()

    def _cycle_corner(self) -> None:
        self._load_multimon_state()
        self._corner_idx = (self._corner_idx + 1) % 4
        icons = ("↖", "↗", "↙", "↘")
        self.corner_btn.setText(icons[self._corner_idx])
        norms = ((0.0, 0.0), (1.0, 0.0), (0.0, 1.0), (1.0, 1.0))
        self._norm_pos = norms[self._corner_idx]
        scr = getattr(self, "_bound_screen", None) or self._resolve_target_screen() or self.screen()
        self._bound_screen = scr
        if scr is not None:
            self._preferred_screen_name = scr.name()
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

        if not self.isVisible():
            self.adjustSize()
            target_scr = self._resolve_target_screen()
            self._bound_screen = target_scr
            if target_scr is not None and not self._preferred_screen_name:
                self._preferred_screen_name = target_scr.name()
            _, _, ox, oy = self._screen_metrics(target_scr)
            if self._norm_pos is not None:
                sx, sy = self._pos_from_norm(self._norm_pos[0], self._norm_pos[1], target_scr, pad=16)
            elif self._saved_pos is not None:
                sx, sy = self._clamp_local_pos(self._saved_pos[0], self._saved_pos[1], target_scr, pad=16)
                self._norm_pos = self._norm_from_pos(sx, sy, target_scr, pad=16)
            else:
                self._norm_pos = (1.0, 1.0)
                sx, sy = self._pos_from_norm(1.0, 1.0, target_scr, pad=16)
            self._saved_pos = (sx, sy)
            if self._is_wayland():
                self._layer_win = _LayerShellBridge.configure(self, sx, sy, target_screen=target_scr)
                self._ls_applied_pos = (sx, sy)
                self._ls_pending_pos = (sx, sy)
            else:
                self.move(ox + sx, oy + sy)
            self.show()
            self.raise_()
            self._ensure_screen_controls()
            if self._is_wayland() and not self._layer_win:
                self._kwin_applied = True
                QTimer.singleShot(120, lambda: _apply_kwin_keep_above(self.windowTitle(), sx, sy))
        self.status = "Overlay on (drag header to position)" if game_up else "Overlay pinned (drag header to position)"

    def update_model(self, model: Dict[str, Any], live_active: bool = False) -> None:
        self._load_multimon_state()
        dirs = [Path(d) for d in _icon_search_dirs(state_dir() / "icons")]
        self.canvas.set_data(model, self.scale_factor, dirs)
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
        self.adjustSize()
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


    def _set_controls_hovered(self, hovered: bool) -> None:
        from PySide6.QtGui import QGuiApplication
        self._controls_hovered = bool(hovered)
        self._ctrl_bar.setProperty("idle", "false" if hovered else "true")
        self._ctrl_bar.style().unpolish(self._ctrl_bar)
        self._ctrl_bar.style().polish(self._ctrl_bar)
        app = QGuiApplication.instance()
        multi = len(QGuiApplication.screens()) > 1 if app is not None else False
        for w in self._hover_controls:
            w.setVisible(hovered and multi if w is self.mon_btn else hovered)

    def enterEvent(self, event) -> None:
        self._set_controls_hovered(True)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        if getattr(self, "_ls_drag_anchor", None) is None and getattr(self, "_drag_offset", None) is None:
            self._set_controls_hovered(False)
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            if self._layer_win:
                lp = event.position()
                self._ls_drag_anchor = (float(lp.x()), float(lp.y()))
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
            scr = getattr(self, "_bound_screen", None) or self._resolve_target_screen() or self.screen()
            lp = event.position()
            dx = float(lp.x()) - self._ls_drag_anchor[0]
            dy = float(lp.y()) - self._ls_drag_anchor[1]
            base = self._ls_applied_pos or self._saved_pos or (16, 16)
            nx, ny = self._clamp_local_pos(int(round(base[0] + dx)), int(round(base[1] + dy)), scr, pad=4)
            self._ls_pending_pos = (nx, ny)
            self._norm_pos = self._norm_from_pos(nx, ny, scr, pad=16)
            self._flush_ls_margins()
            event.accept()
            return
        if getattr(self, "_drag_offset", None) is not None:
            gp = event.globalPosition().toPoint()
            target = gp - self._drag_offset
            scr = QGuiApplication.screenAt(gp) or getattr(self, "_bound_screen", None) or self._resolve_target_screen()
            self._bound_screen = scr
            if scr is not None:
                self._preferred_screen_name = scr.name()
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

