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

def _resolve_theme_colors(state):
    def _qc(attr, fallback):
        raw = getattr(state, attr, None) if state is not None else None
        c = QColor(str(raw).strip()) if raw else QColor(fallback)
        return c if c.isValid() else QColor(fallback)
    return (
        _qc("hud_theme_bg_color", "#0c1612"),
        _qc("hud_theme_border_color", "#d9b13b"),
        _qc("hud_theme_accent_color", "#a2e2b8"),
        _qc("hud_theme_text_color", "#f5f5f5"),
    )
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QSlider, QVBoxLayout, QWidget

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


def _hud_base_width(scale: float) -> int:
    cell = max(16, int(round(26 * scale)))
    gap = max(2, int(round(2 * scale)))
    pad = max(2, int(round(3 * scale)))
    return max(160, 2 * pad + 9 * cell + 8 * gap)


def _dungeon_is_keyless(entry: Dict[str, Any]) -> bool:
    return entry.get("small") is None and entry.get("boss") is None


def _dungeon_is_compact_embedded(entry: Dict[str, Any]) -> bool:
    # Keyless dungeons, Well (no BK), and GTG (no M/C/BK) fit cleanly on one compact line.
    has_s = entry.get("small") is not None
    has_b = entry.get("boss") is not None
    has_mc = entry.get("map") is not None or entry.get("compass") is not None
    return not (has_s and has_b and has_mc)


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
    # Pair items into balanced 2-item rows with full temples first and compact/keyless items together.
    full = [d for d in group if not _dungeon_is_compact_embedded(d)]
    compact = [d for d in group if _dungeon_is_compact_embedded(d)]
    ordered = full + compact
    rows = []
    for idx in range(0, len(ordered), 2):
        pair = ordered[idx:idx + 2]
        is_compact_row = all(_dungeon_is_compact_embedded(item) for item in pair)
        rows.append((pair, is_compact_row))
    return rows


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
    compact_h = max(19, int(round(21 * scale)))
    full_h = max(32, int(round(36 * scale)))
    total_h = 0
    for g_idx, (_title, group) in enumerate(groups):
        if g_idx > 0:
            total_h += sec_gap
        if show_hdr:
            total_h += hdr_h + gap
        pairs = _embedded_pairs(group)
        for r_idx, (_pair, is_compact) in enumerate(pairs):
            if r_idx > 0:
                total_h += gap
            total_h += compact_h if is_compact else full_h
    tile_w = max(84, int((avail_w - gap) // 2))
    return (2, len(groups), tile_w, full_h, total_h)


def _dungeon_vertical_size(dungeons: List[Dict[str, Any]], scale: float) -> Tuple[int, int]:
    pad = max(3, int(round(4 * scale)))
    w = max(154, int(round(162 * scale)))
    if not dungeons:
        return (w, max(36, 2 * pad + 24))
    groups = _dungeon_era_groups(dungeons)
    show_hdr = len(groups) > 1
    hdr_h = max(12, int(round(14 * scale))) if show_hdr else 0
    row_h = max(18, int(round(20 * scale)))
    row_gap = max(1, int(round(2 * scale)))
    sec_gap = max(5, int(round(6 * scale)))
    h = 2 * pad
    for g_idx, (_title, group) in enumerate(groups):
        if g_idx > 0:
            h += sec_gap
        if show_hdr:
            h += hdr_h + row_gap
        h += len(group) * row_h + max(0, len(group) - 1) * row_gap
    return (w, max(36, h))


def _dungeon_horizontal_tile_w(entry: Dict[str, Any], scale: float) -> int:
    if _dungeon_is_keyless(entry):
        return max(44, int(round(48 * scale)))
    if entry.get("boss") is not None:
        return max(60, int(round(66 * scale)))
    return max(52, int(round(56 * scale)))


def _dungeon_horizontal_size(dungeons: List[Dict[str, Any]], scale: float) -> Tuple[int, int]:
    pad = max(3, int(round(4 * scale)))
    tile_h = max(34, int(round(38 * scale)))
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
    return (max(180, total_w), max(40, total_h))


def _draw_mc_icons(p: QPainter, entry: Dict[str, Any], rx_start: float, row_y: float, row_h: float, scale: float, search_dirs: List[Path], draw_text_fn, val_font: QFont) -> float:
    mc_sz = max(11, int(round(13 * scale)))
    shadow_c = QColor(getattr(game_overlay, "SHADOW", "#101010"))
    missing_c = QColor(getattr(game_overlay, "MISSING_FG", "#9aa4ad"))
    map_icon = getattr(game_overlay, "MAP_ICON", "Item_Dungeon_Map")
    cmp_icon = getattr(game_overlay, "COMPASS_ICON", "Item_Dungeon_Compass")
    rx = rx_start
    for flag_val, icon_tok, fallback_lbl, on_col in (
        (entry.get("compass"), cmp_icon, "C", QColor("#e07b5c")),
        (entry.get("map"), map_icon, "M", QColor("#68b5e8")),
    ):
        if flag_val is None:
            continue
        owned_f = bool(flag_val)
        pm = _resolve_hud_icon(icon_tok, search_dirs, mc_sz, owned_f)
        if not pm.isNull():
            rx -= pm.width()
            p.drawPixmap(int(round(rx)), int(round(row_y + (row_h - pm.height()) / 2.0)), pm)
            rx -= max(1.5, 2.0 * scale)
        else:
            bw = max(9.0, 10.5 * scale)
            rx -= bw
            draw_text_fn(p, QRectF(rx, row_y, bw, row_h), fallback_lbl, on_col if owned_f else missing_c, shadow_c, val_font, Qt.AlignmentFlag.AlignCenter)
            rx -= 1.5
    return rx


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
    # Balanced 2-column embedded layout (zero orphan boxes).
    if not dungeons:
        return 0
    groups = _dungeon_era_groups(dungeons)
    show_hdr = len(groups) > 1
    hdr_h = max(11, int(round(12 * scale))) if show_hdr else 0
    gap = max(2, int(round(3 * scale)))
    sec_gap = max(4, int(round(5 * scale)))
    compact_h = max(19, int(round(21 * scale)))
    full_h = max(32, int(round(36 * scale)))
    tile_w = max(84, int((avail_w - gap) // 2))
    text_c = QColor(getattr(game_overlay, "TEXT", "#f5f5f5"))
    shadow_c = QColor(getattr(game_overlay, "SHADOW", "#101010"))
    accent_c = QColor(getattr(game_overlay, "ACCENT", "#a2e2b8"))
    gold_c = QColor("#f0c850")
    child_c = QColor("#8ee0a8")
    adult_c = QColor("#e8c36b")
    missing_c = QColor(getattr(game_overlay, "MISSING_FG", "#9aa4ad"))
    sk_icon = getattr(game_overlay, "SMALL_KEY_ICON", "Item_Dungeon_SmallKey")
    bk_icon = getattr(game_overlay, "BOSS_KEY_ICON", "Item_Dungeon_BossKey")
    sec_font = QFont()
    sec_font.setPointSizeF(max(5.8, 6.5 * scale))
    sec_font.setBold(True)
    hdr_font = QFont()
    hdr_font.setPointSizeF(max(6.4, 7.3 * scale))
    hdr_font.setBold(True)
    val_font = QFont()
    val_font.setPointSizeF(max(6.2, 7.1 * scale))
    val_font.setBold(True)
    key_sz = max(12, int(round(14 * scale)))
    rad = max(3.0, 4.0 * scale)
    pad_x = max(4, int(round(5 * scale)))
    cur_y = y0
    for g_idx, (title, group) in enumerate(groups):
        if g_idx > 0:
            cur_y += sec_gap
        if show_hdr:
            hdr_col = child_c if title == "CHILD" else adult_c
            draw_text_fn(p, QRectF(x0 + 2, cur_y, 50 * scale, hdr_h), title, hdr_col, shadow_c, sec_font, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            p.save()
            p.setPen(QPen(QColor(hdr_col.red(), hdr_col.green(), hdr_col.blue(), 110), 1.0))
            lx1 = x0 + max(34.0, 38.0 * scale)
            ly = cur_y + hdr_h * 0.52
            p.drawLine(QPointF(lx1, ly), QPointF(x0 + avail_w - 2, ly))
            p.restore()
            cur_y += hdr_h + gap
        pairs = _embedded_pairs(group)
        for r_idx, (pair, is_compact) in enumerate(pairs):
            if r_idx > 0:
                cur_y += gap
            rh = compact_h if is_compact else full_h
            for c_idx, entry in enumerate(pair):
                w_here = avail_w if len(pair) == 1 else tile_w
                tx = x0 + c_idx * (tile_w + gap)
                ty = cur_y
                complete = bool(entry.get("complete"))
                ring_got = bool(entry.get("keyring_collected"))
                p.save()
                p.setBrush(QColor(16, 28, 23, 142))
                bd = QColor(162, 226, 184, 175) if complete else (QColor(240, 200, 80, 175) if ring_got else QColor(217, 177, 59, 85))
                p.setPen(QPen(bd, 1.0))
                p.drawRoundedRect(QRectF(tx + 0.5, ty + 0.5, w_here - 1.0, rh - 1.0), rad, rad)
                p.restore()
                name_txt = str(entry.get("label") or entry.get("abbr") or entry.get("dungeon") or "")
                if is_compact:
                    draw_text_fn(p, QRectF(tx + pad_x, ty, w_here * 0.48, rh), name_txt, accent_c if complete else text_c, shadow_c, hdr_font, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
                    rx = _draw_mc_icons(p, entry, float(tx + w_here - pad_x), float(ty), float(rh), scale, search_dirs, draw_text_fn, val_font)
                    boss_val = entry.get("boss")
                    if boss_val is not None:
                        b_owned = bool(boss_val)
                        b_pm = _resolve_hud_icon(bk_icon, search_dirs, key_sz, b_owned)
                        if not b_pm.isNull():
                            rx -= b_pm.width()
                            p.drawPixmap(int(round(rx)), int(round(ty + (rh - b_pm.height()) / 2.0)), b_pm)
                            rx -= 2.0
                        else:
                            bw = max(13.0, 15.0 * scale)
                            rx -= bw
                            draw_text_fn(p, QRectF(rx, ty, bw, rh), "BK", gold_c if b_owned else missing_c, shadow_c, val_font, Qt.AlignmentFlag.AlignCenter)
                            rx -= 2.0
                    small = entry.get("small")
                    if small is not None:
                        fk, tk = int(small[0]), int(small[1])
                        k_owned = fk > 0
                        k_col = gold_c if ring_got else (accent_c if fk >= tk else (text_c if k_owned else missing_c))
                        k_txt = f"{fk}/{tk}" + ("★" if ring_got else "")
                        k_pm = _resolve_hud_icon(sk_icon, search_dirs, key_sz, k_owned)
                        kw = max(24.0, 26.0 * scale)
                        rx -= kw
                        draw_text_fn(p, QRectF(rx, ty, kw, rh), k_txt, k_col, shadow_c, val_font, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                        if not k_pm.isNull():
                            rx -= k_pm.width() + 1.0
                            p.drawPixmap(int(round(rx)), int(round(ty + (rh - k_pm.height()) / 2.0)), k_pm)
                else:
                    top_h = rh * 0.48
                    p.save()
                    p.setPen(QPen(QColor(255, 255, 255, 22), 1.0))
                    p.drawLine(QPointF(tx + pad_x, ty + top_h), QPointF(tx + w_here - pad_x, ty + top_h))
                    p.restore()
                    draw_text_fn(p, QRectF(tx + pad_x, ty, w_here - 2 * pad_x, top_h), name_txt, accent_c if complete else text_c, shadow_c, hdr_font, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
                    _draw_mc_icons(p, entry, float(tx + w_here - pad_x), float(ty), float(top_h), scale, search_dirs, draw_text_fn, val_font)
                    by = ty + top_h + 0.5
                    bh = rh - top_h - 1.0
                    cx = float(tx + pad_x)
                    small = entry.get("small")
                    if small is not None:
                        fk, tk = int(small[0]), int(small[1])
                        k_owned = fk > 0
                        k_pm = _resolve_hud_icon(sk_icon, search_dirs, key_sz, k_owned)
                        if not k_pm.isNull():
                            p.drawPixmap(int(round(cx)), int(round(by + (bh - k_pm.height()) / 2.0)), k_pm)
                            cx += k_pm.width() + max(2.0, 2.5 * scale)
                        k_col = gold_c if ring_got else (accent_c if fk >= tk else (text_c if k_owned else missing_c))
                        k_txt = f"{fk}/{tk}" + ("★" if ring_got else "")
                        draw_text_fn(p, QRectF(cx, by, w_here * 0.60, bh), k_txt, k_col, shadow_c, val_font, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
                    boss_val = entry.get("boss")
                    if boss_val is not None:
                        b_owned = bool(boss_val)
                        b_pm = _resolve_hud_icon(bk_icon, search_dirs, key_sz, b_owned)
                        rx_bot = float(tx + w_here - pad_x)
                        if not b_pm.isNull():
                            rx_bot -= b_pm.width()
                            p.drawPixmap(int(round(rx_bot)), int(round(by + (bh - b_pm.height()) / 2.0)), b_pm)
                        else:
                            bw = max(13.0, 15.0 * scale)
                            rx_bot -= bw
                            draw_text_fn(p, QRectF(rx_bot, by, bw, bh), "BK", gold_c if b_owned else missing_c, shadow_c, val_font, Qt.AlignmentFlag.AlignCenter)
            cur_y += rh
    return cur_y - y0


def _paint_dungeons_vertical(p: QPainter, dungeons: List[Dict[str, Any]], w: int, scale: float, search_dirs: List[Path], draw_text_fn) -> None:
    if not dungeons:
        return
    pad = max(3, int(round(4 * scale)))
    groups = _dungeon_era_groups(dungeons)
    show_hdr = len(groups) > 1
    hdr_h = max(12, int(round(14 * scale))) if show_hdr else 0
    row_h = max(18, int(round(20 * scale)))
    row_gap = max(1, int(round(2 * scale)))
    sec_gap = max(5, int(round(6 * scale)))
    text_c = QColor(getattr(game_overlay, "TEXT", "#f5f5f5"))
    shadow_c = QColor(getattr(game_overlay, "SHADOW", "#101010"))
    accent_c = QColor(getattr(game_overlay, "ACCENT", "#a2e2b8"))
    gold_c = QColor("#f0c850")
    child_c = QColor("#8ee0a8")
    adult_c = QColor("#e8c36b")
    missing_c = QColor(getattr(game_overlay, "MISSING_FG", "#9aa4ad"))
    sk_icon = getattr(game_overlay, "SMALL_KEY_ICON", "Item_Dungeon_SmallKey")
    bk_icon = getattr(game_overlay, "BOSS_KEY_ICON", "Item_Dungeon_BossKey")
    sec_font = QFont()
    sec_font.setPointSizeF(max(5.8, 6.6 * scale))
    sec_font.setBold(True)
    name_font = QFont()
    name_font.setPointSizeF(max(6.6, 7.6 * scale))
    name_font.setBold(True)
    val_font = QFont()
    val_font.setPointSizeF(max(6.4, 7.3 * scale))
    val_font.setBold(True)
    ico_sz = max(11, int(round(13 * scale)))
    mc_sz = max(11, int(round(13 * scale)))
    mc_gap = max(2.0, 2.5 * scale)
    rad = max(3.0, 3.5 * scale)
    avail_w = w - 2 * pad
    col_mc_r = float(w - pad - 4)
    mc_block_w = 2.0 * mc_sz + mc_gap
    col_bk_x = col_mc_r - mc_block_w - max(4.0, 4.5 * scale) - ico_sz
    sk_block_w = ico_sz + 2.0 + max(22.0, 24.0 * scale)
    col_sk_x = col_bk_x - max(3.0, 4.0 * scale) - sk_block_w
    cur_y = pad
    for g_idx, (title, group) in enumerate(groups):
        if g_idx > 0:
            cur_y += sec_gap
        if show_hdr:
            hdr_col = child_c if title == "CHILD" else adult_c
            draw_text_fn(p, QRectF(pad + 2, cur_y, 54 * scale, hdr_h), title, hdr_col, shadow_c, sec_font, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            p.save()
            p.setPen(QPen(QColor(hdr_col.red(), hdr_col.green(), hdr_col.blue(), 115), 1.0))
            p.drawLine(QPointF(pad + max(36.0, 40.0 * scale), cur_y + hdr_h * 0.52), QPointF(w - pad - 2, cur_y + hdr_h * 0.52))
            p.restore()
            cur_y += hdr_h + row_gap
        for r_idx, entry in enumerate(group):
            ty = cur_y + r_idx * (row_h + row_gap)
            complete = bool(entry.get("complete"))
            ring_got = bool(entry.get("keyring_collected"))
            p.save()
            p.setBrush(QColor(18, 30, 25, 130 if r_idx % 2 == 0 else 95))
            bd = QColor(162, 226, 184, 150) if complete else (QColor(240, 200, 80, 150) if ring_got else QColor(255, 255, 255, 24))
            p.setPen(QPen(bd, 0.9))
            p.drawRoundedRect(QRectF(pad + 0.5, ty + 0.5, avail_w - 1.0, row_h - 1.0), rad, rad)
            p.restore()
            name_txt = str(entry.get("label") or entry.get("abbr") or entry.get("dungeon") or "")
            draw_text_fn(p, QRectF(pad + 4, ty, max(44.0, col_sk_x - pad - 6), row_h), name_txt, accent_c if complete else text_c, shadow_c, name_font, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            small = entry.get("small")
            if small is not None:
                fk, tk = int(small[0]), int(small[1])
                k_owned = fk > 0
                k_pm = _resolve_hud_icon(sk_icon, search_dirs, ico_sz, k_owned)
                sx = col_sk_x
                if not k_pm.isNull():
                    p.drawPixmap(int(round(sx)), int(round(ty + (row_h - k_pm.height()) / 2.0)), k_pm)
                    sx += k_pm.width() + 2.0
                k_col = gold_c if ring_got else (accent_c if fk >= tk else (text_c if k_owned else missing_c))
                k_txt = f"{fk}/{tk}" + ("★" if ring_got else "")
                draw_text_fn(p, QRectF(sx, ty, max(22.0, 26.0 * scale), row_h), k_txt, k_col, shadow_c, val_font, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            boss_val = entry.get("boss")
            if boss_val is not None:
                b_owned = bool(boss_val)
                b_pm = _resolve_hud_icon(bk_icon, search_dirs, ico_sz, b_owned)
                if not b_pm.isNull():
                    p.drawPixmap(int(round(col_bk_x)), int(round(ty + (row_h - b_pm.height()) / 2.0)), b_pm)
                else:
                    draw_text_fn(p, QRectF(col_bk_x, ty, 16.0 * scale, row_h), "BK", gold_c if b_owned else missing_c, shadow_c, val_font, Qt.AlignmentFlag.AlignCenter)
            _draw_mc_icons(p, entry, col_mc_r, float(ty), float(row_h), scale, search_dirs, draw_text_fn, val_font)
        cur_y += len(group) * row_h + max(0, len(group) - 1) * row_gap


def _paint_dungeons_horizontal(p: QPainter, dungeons: List[Dict[str, Any]], scale: float, search_dirs: List[Path], draw_text_fn) -> None:
    if not dungeons:
        return
    pad = max(3, int(round(4 * scale)))
    tile_h = max(34, int(round(38 * scale)))
    hdr_h = max(11, int(round(12 * scale)))
    gap = max(2, int(round(3 * scale)))
    sep_w = max(8, int(round(10 * scale)))
    groups = _dungeon_era_groups(dungeons)
    show_hdr = len(groups) > 1
    text_c = QColor(getattr(game_overlay, "TEXT", "#f5f5f5"))
    shadow_c = QColor(getattr(game_overlay, "SHADOW", "#101010"))
    accent_c = QColor(getattr(game_overlay, "ACCENT", "#a2e2b8"))
    gold_c = QColor("#f0c850")
    child_c = QColor("#8ee0a8")
    adult_c = QColor("#e8c36b")
    missing_c = QColor(getattr(game_overlay, "MISSING_FG", "#9aa4ad"))
    sk_icon = getattr(game_overlay, "SMALL_KEY_ICON", "Item_Dungeon_SmallKey")
    bk_icon = getattr(game_overlay, "BOSS_KEY_ICON", "Item_Dungeon_BossKey")
    sec_font = QFont()
    sec_font.setPointSizeF(max(5.6, 6.4 * scale))
    sec_font.setBold(True)
    hdr_font = QFont()
    hdr_font.setPointSizeF(max(6.2, 7.0 * scale))
    hdr_font.setBold(True)
    val_font = QFont()
    val_font.setPointSizeF(max(6.0, 6.8 * scale))
    val_font.setBold(True)
    key_sz = max(11, int(round(13 * scale)))
    rad = max(3.0, 4.0 * scale)
    cur_x = pad
    tile_y = pad + (hdr_h + gap if show_hdr else 0)
    for g_idx, (title, group) in enumerate(groups):
        if g_idx > 0:
            p.save()
            p.setPen(QPen(QColor(217, 177, 59, 115), 1.0))
            sx_line = cur_x + sep_w * 0.5
            p.drawLine(QPointF(sx_line, pad + 2), QPointF(sx_line, tile_y + tile_h - 2))
            p.restore()
            cur_x += sep_w
        gw = sum(_dungeon_horizontal_tile_w(d, scale) for d in group) + max(0, len(group) - 1) * gap
        if show_hdr:
            hdr_col = child_c if title == "CHILD" else adult_c
            draw_text_fn(p, QRectF(cur_x + 2, pad, gw - 4, hdr_h), title, hdr_col, shadow_c, sec_font, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        tx = cur_x
        for entry in group:
            tw = _dungeon_horizontal_tile_w(entry, scale)
            complete = bool(entry.get("complete"))
            ring_got = bool(entry.get("keyring_collected"))
            p.save()
            p.setBrush(QColor(16, 28, 23, 145))
            bd = QColor(162, 226, 184, 175) if complete else (QColor(240, 200, 80, 175) if ring_got else QColor(217, 177, 59, 85))
            p.setPen(QPen(bd, 1.0))
            p.drawRoundedRect(QRectF(tx + 0.5, tile_y + 0.5, tw - 1.0, tile_h - 1.0), rad, rad)
            p.restore()
            top_h = tile_h * 0.46
            by = tile_y + top_h
            bh = tile_h - top_h - 1.0
            name_txt = str(entry.get("label") or entry.get("abbr") or entry.get("dungeon") or "")
            if _dungeon_is_keyless(entry):
                draw_text_fn(p, QRectF(tx + 2, tile_y + 1, tw - 4, top_h), name_txt, accent_c if complete else text_c, shadow_c, hdr_font, Qt.AlignmentFlag.AlignCenter)
                _draw_mc_icons(p, entry, float(tx + tw - max(6.0, (tw - 28.0 * scale) * 0.5)), float(by), float(bh), scale, search_dirs, draw_text_fn, val_font)
            else:
                draw_text_fn(p, QRectF(tx + 3, tile_y + 1, tw - 6, top_h), name_txt, accent_c if complete else text_c, shadow_c, hdr_font, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
                _draw_mc_icons(p, entry, float(tx + tw - 3), float(tile_y + 1), float(top_h), scale, search_dirs, draw_text_fn, val_font)
                cx = float(tx + 3)
                small = entry.get("small")
                if small is not None:
                    fk, tk = int(small[0]), int(small[1])
                    k_owned = fk > 0
                    k_pm = _resolve_hud_icon(sk_icon, search_dirs, key_sz, k_owned)
                    if not k_pm.isNull():
                        p.drawPixmap(int(round(cx)), int(round(by + (bh - k_pm.height()) / 2.0)), k_pm)
                        cx += k_pm.width() + 1.5
                    k_col = gold_c if ring_got else (accent_c if fk >= tk else (text_c if k_owned else missing_c))
                    k_txt = f"{fk}/{tk}" + ("★" if ring_got else "")
                    draw_text_fn(p, QRectF(cx, by, tw * 0.62, bh), k_txt, k_col, shadow_c, val_font, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
                boss_val = entry.get("boss")
                if boss_val is not None:
                    b_owned = bool(boss_val)
                    b_pm = _resolve_hud_icon(bk_icon, search_dirs, key_sz, b_owned)
                    rx_b = float(tx + tw - 3)
                    if not b_pm.isNull():
                        rx_b -= b_pm.width()
                        p.drawPixmap(int(round(rx_b)), int(round(by + (bh - b_pm.height()) / 2.0)), b_pm)
                    else:
                        bw = max(12.0, 14.0 * scale)
                        rx_b -= bw
                        draw_text_fn(p, QRectF(rx_b, by, bw, bh), "BK", gold_c if b_owned else missing_c, shadow_c, val_font, Qt.AlignmentFlag.AlignCenter)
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
    if any(sections.get(k, True) for k in ("hearts", "magic", "skulltulas", "heart_pieces", "rupees", "checks")):
        return True
    return bool(model.get("souls")) and bool(sections.get("souls", True))


def _heart_grid_metrics(model: Dict[str, Any], avail_w: int, scale: float) -> Tuple[int, int, float, float, int]:
    hearts_n = max(3, min(20, int(model.get("hearts") or 3)))
    max_life = max(hearts_n * 4, int(model.get("max_life") or (hearts_n * 4)))
    n_hearts = max(3, min(20, max_life // 4))
    rows = 2 if n_hearts > 10 else 1
    gap = max(2.0, 2.5 * scale)
    sz = min(max(12.0, 17.0 * scale), max(10.0, (float(avail_w) - 9.0 * gap) / 10.0))
    total_h = int(round(rows * sz + (rows - 1) * gap))
    return (n_hearts, rows, sz, gap, max(12, total_h))


def _draw_dynamic_hearts(p: QPainter, model: Dict[str, Any], x0: float, y0: float, avail_w: int, scale: float) -> int:
    n_hearts, _rows, sz, gap, total_h = _heart_grid_metrics(model, avail_w, scale)
    max_life = max(n_hearts * 4, int(model.get("max_life") or (n_hearts * 4)))
    cur_life = max(0, min(max_life, int(model.get("life") if "life" in model else max_life)))
    dbl_def = bool(model.get("double_defense"))
    outline_col = QColor("#ffffff") if dbl_def else QColor("#f2b8c2")
    outline_w = max(1.2, 1.5 * scale) if dbl_def else max(0.8, 1.0 * scale)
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
    text_c = QColor(getattr(game_overlay, "TEXT", "#f5f5f5"))
    shadow_c = QColor(getattr(game_overlay, "SHADOW", "#101010"))
    ico_sz = max(11, int(round(13 * scale)))
    ico_gap = max(4.0, 4.5 * scale)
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
    bw = max(40.0, float(avail_w) - ico_sz - ico_gap)
    bh = max(9.0, bar_h - 3.0)
    by = y0 + (bar_h - bh) / 2.0
    rad = bh * 0.42
    p.save()
    p.setBrush(QColor(24, 18, 22, 185))
    p.setPen(QPen(QColor("#ffffff" if dbl_def else "#d98896"), max(1.3, 1.6 * scale) if dbl_def else 1.0))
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
    text_c = QColor(getattr(game_overlay, "TEXT", "#f5f5f5"))
    shadow_c = QColor(getattr(game_overlay, "SHADOW", "#101010"))
    missing_c = QColor(getattr(game_overlay, "MISSING_FG", "#9aa4ad"))
    ico_sz = max(11, int(round(13 * scale)))
    ico_gap = max(4.0, 4.5 * scale)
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
    full_bw = max(40.0, float(avail_w) - ico_sz - ico_gap)
    bw = full_bw if mlvl >= 2 else max(36.0, full_bw * 0.56)
    bh = max(9.0, bar_h - 3.0)
    by = y0 + (bar_h - bh) / 2.0
    rad = bh * 0.42
    p.save()
    p.setBrush(QColor(16, 24, 28, 185))
    if mlvl >= 2:
        p.setPen(QPen(QColor("#b8eeff"), max(1.4, 1.7 * scale)))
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
    stat_ico = max(11, int(round(13 * scale)))
    c_gap = max(3.0, 3.0 * scale)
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


def _vitals_section_height(model: Dict[str, Any], sections: Dict[str, bool], scale: float, line: int, avail_w: int = 240, health_style: str = "hearts") -> int:
    bar_h = max(13, int(round(15 * scale)))
    bar_gap = max(2, int(round(3 * scale)))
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
    text_c = QColor(getattr(game_overlay, "TEXT", "#f5f5f5"))
    shadow_c = QColor(getattr(game_overlay, "SHADOW", "#101010"))
    accent_c = QColor(getattr(game_overlay, "ACCENT", "#a2e2b8"))
    small_font = QFont()
    small_font.setPointSizeF(max(5.8, 6.6 * scale))
    small_font.setBold(True)
    val_font = QFont()
    val_font.setPointSizeF(max(6.4, 7.4 * scale))
    val_font.setBold(True)
    bold_font = QFont()
    bold_font.setPointSizeF(max(7.5, 9.0 * scale))
    bold_font.setBold(True)
    bar_h = max(13, int(round(15 * scale)))
    bar_gap = max(2, int(round(3 * scale)))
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
    return y - y0


def _stats_horizontal_size(model: Dict[str, Any], sections: Dict[str, bool], scale: float, health_style: str = "hearts") -> Tuple[int, int]:
    pad = max(4, int(round(5 * scale)))
    bar_h = max(13, int(round(15 * scale)))
    bar_gap = max(2, int(round(3 * scale)))
    line = max(13, int(round(16 * scale)))
    sep_w = max(10, int(round(12 * scale)))
    has_left = bool(sections.get("hearts", True) or sections.get("magic", True))
    has_cnt = any(sections.get(k, True) for k in ("skulltulas", "heart_pieces", "rupees"))
    has_prog = bool((model.get("souls") and sections.get("souls", True)) or sections.get("checks", True))
    has_right = has_cnt or has_prog
    left_w = max(175, int(round(196 * scale))) if has_left else 0
    right_w = max(175, int(round(196 * scale))) if has_right else 0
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
    w = 2 * pad + left_w + (sep_w if (has_left and has_right) else 0) + right_w
    h = 2 * pad + max(24, left_h, right_h)
    return (max(180, w), max(32, h))


def _paint_vitals_horizontal(p: QPainter, model: Dict[str, Any], sections: Dict[str, bool], w: int, h: int, scale: float, search_dirs: List[Path], draw_text_fn, health_style: str = "hearts") -> None:
    pad = max(4, int(round(5 * scale)))
    bar_h = max(13, int(round(15 * scale)))
    bar_gap = max(2, int(round(3 * scale)))
    line = max(13, int(round(16 * scale)))
    sep_w = max(10, int(round(12 * scale)))
    text_c = QColor(getattr(game_overlay, "TEXT", "#f5f5f5"))
    shadow_c = QColor(getattr(game_overlay, "SHADOW", "#101010"))
    accent_c = QColor(getattr(game_overlay, "ACCENT", "#a2e2b8"))
    small_font = QFont()
    small_font.setPointSizeF(max(5.8, 6.6 * scale))
    small_font.setBold(True)
    val_font = QFont()
    val_font.setPointSizeF(max(6.4, 7.4 * scale))
    val_font.setBold(True)
    bold_font = QFont()
    bold_font.setPointSizeF(max(7.2, 8.6 * scale))
    bold_font.setBold(True)
    has_left = bool(sections.get("hearts", True) or sections.get("magic", True))
    has_cnt = any(sections.get(k, True) for k in ("skulltulas", "heart_pieces", "rupees"))
    souls = model.get("souls") if sections.get("souls", True) else None
    show_checks = bool(sections.get("checks", True))
    has_prog = bool(souls or show_checks)
    has_right = has_cnt or has_prog
    left_w = max(175, int(round(196 * scale))) if has_left else 0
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
    if has_left and has_right:
        p.save()
        p.setPen(QPen(QColor(217, 177, 59, 115), 1.0))
        sx = cx + sep_w * 0.5
        p.drawLine(QPointF(sx, pad + 2), QPointF(sx, h - pad - 2))
        p.restore()
        cx += sep_w
    if has_right:
        rw = max(120, w - cx - pad)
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
            "magic": True,
            "heart_pieces": True,
            "checks": True,
        }
        self.bg_opacity: int = 0
        self.theme_bg: QColor = QColor(12, 22, 18)
        self.theme_border: QColor = QColor(217, 177, 59)
        self.theme_accent: QColor = QColor(162, 226, 184)
        self.theme_text: QColor = QColor(245, 245, 245)
        self.dungeon_placement: str = "embedded"
        self.stats_placement: str = "embedded"
        self.health_style: str = "hearts"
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
        dungeons = _dungeon_rows_from_model(self.model) if self._show_embedded_dungeons() else []
        cols = max([len(row) for row in cells] + [9])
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
        if dungeons:
            _dc, _dr, _dw, _dh, d_total_h = _dungeon_grid_layout(dungeons, w - 2 * pad, s)
            h += d_total_h + gap + max(2, int(round(2 * s)))
        if self._show_embedded_stats():
            vh = _vitals_section_height(self.model, self.sections, s, line, w - 2 * pad, self.health_style)
            if vh > 0:
                h += max(3, int(round(4 * s))) + vh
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
            p.setBrush(QColor(self.theme_bg.red(), self.theme_bg.green(), self.theme_bg.blue(), bg_alpha))
            p.setPen(QPen(QColor(self.theme_border.red(), self.theme_border.green(), self.theme_border.blue(), bd_alpha), 1.0))
            p.drawRoundedRect(QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0), rad, rad)

        text_c = QColor(getattr(game_overlay, "TEXT", "#f5f5f5"))
        shadow_c = QColor(getattr(game_overlay, "SHADOW", "#101010"))
        accent_c = QColor(getattr(game_overlay, "ACCENT", "#f0c850"))
        missing_c = QColor(getattr(game_overlay, "MISSING_FG", "#9aa4ad"))
        unknown_c = QColor(getattr(game_overlay, "UNKNOWN_FG", "#6e7780"))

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

        # Grouped dungeon items (small keys, keyring badge, boss key, map, compass)
        dungeons = _dungeon_rows_from_model(self.model) if self._show_embedded_dungeons() else []
        if dungeons:
            y += max(2, int(round(2 * s)))
            y += _paint_dungeon_groups(p, dungeons, pad, y, w - 2 * pad, s, self.search_dirs, self._draw_outlined_text) + gap
        if self._show_embedded_stats():
            y += max(3, int(round(4 * s)))
            _paint_vitals_section(p, self.model, self.sections, pad, y, w - 2 * pad, s, line, self.search_dirs, self._draw_outlined_text, self.health_style)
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
            if hasattr(self.canvas, chr(95) + chr(97) + chr(112) + chr(112) + chr(108) + chr(121) + chr(95) + chr(115) + chr(116) + chr(121) + chr(108) + chr(101)):
                self.canvas._apply_style()
            else:
                self.canvas.update()
        dp = str(getattr(self.state, "hud_dungeon_placement", "embedded") or "embedded") if self.state is not None else "embedded"
        self.canvas.set_dungeon_placement(dp)
        sp = str(getattr(self.state, "hud_stats_placement", "embedded") or "embedded") if self.state is not None else "embedded"
        self.canvas.set_stats_placement(sp)
        hs = str(getattr(self.state, "hud_health_style", "hearts") or "hearts") if self.state is not None else "hearts"
        self.canvas.set_health_style(hs)
        if self.state is not None and hasattr(self.state, "hud_scale"):
            st_sc = max(0.75, min(1.6, float(getattr(self.state, "hud_scale", self.scale_factor) or 1.0)))
            if abs(st_sc - self.scale_factor) >= 0.001:
                self.scale_factor = st_sc
                self.canvas.set_data(self.canvas.model, self.scale_factor, self.canvas.search_dirs)
        self.adjustSize()

    def _sync_mode_btn(self) -> None:
        self.mode_btn.setText("Auto" if self.auto_follow_game else "Pin")

    def _step_scale(self, delta: float) -> None:
        new_scale = max(0.75, min(1.6, round(self.scale_factor + delta, 2)))
        self.scale_factor = new_scale
        self._save_prefs()
        if self.state is not None and hasattr(self.state, "set_hud_scale"):
            self.state.set_hud_scale(new_scale)
        dirs = [Path(d) for d in _icon_search_dirs(state_dir() / "icons")]
        self.canvas.set_data(self.canvas.model, self.scale_factor, dirs)
        self.adjustSize()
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
        # Always bound against the native resolution of the active monitor (not the game window).
        if scr is not None:
            geo = scr.geometry()
            if geo.width() <= 0 or geo.height() <= 0:
                geo = scr.availableGeometry()
            if geo.width() > 0 and geo.height() > 0:
                return (geo.width(), geo.height(), geo.x(), geo.y())
        return (1920, 1080, 0, 0)

    def _ensure_within_screen_bounds(self, scr=None, pad: int = 8) -> Tuple[int, int]:
        self._load_multimon_state()
        target_scr = scr or getattr(self, "_bound_screen", None) or self._resolve_target_screen() or self.screen()
        self._bound_screen = target_scr
        _, _, ox, oy = self._screen_metrics(target_scr)
        if self._norm_pos is not None:
            lx, ly = self._pos_from_norm(self._norm_pos[0], self._norm_pos[1], target_scr, pad=max(pad, 8))
        elif self._saved_pos is not None:
            lx, ly = self._clamp_local_pos(self._saved_pos[0], self._saved_pos[1], target_scr, pad=pad)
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
        cw = self.canvas.width() + 4 if hasattr(self, "canvas") else 160
        ch = self.canvas.height() + 28 if hasattr(self, "canvas") else 64
        w = max(120, sh.width(), cw)
        h = max(48, sh.height(), ch)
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


class _DungeonCanvas(QWidget):
    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.model: Dict[str, Any] = game_overlay.overlay_model({}, set(), set(), [], {})
        self.scale_factor: float = 1.0
        self.search_dirs: List[Path] = [Path(d) for d in _icon_search_dirs(state_dir() / "icons")]
        self.bg_opacity: int = 0
        self.theme_bg: QColor = QColor(12, 22, 18)
        self.theme_border: QColor = QColor(217, 177, 59)
        self.theme_accent: QColor = QColor(162, 226, 184)
        self.theme_text: QColor = QColor(245, 245, 245)
        self.orientation: str = "vertical"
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
        dungeons = _dungeon_rows_from_model(self.model)
        if self.orientation == "horizontal":
            w, h = _dungeon_horizontal_size(dungeons, self.scale_factor)
        else:
            w, h = _dungeon_vertical_size(dungeons, self.scale_factor)
        self.setFixedSize(w, h)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        if self.bg_opacity > 0:
            bg_alpha = int(round(self.bg_opacity * 2.55))
            bd_alpha = min(130, int(round(self.bg_opacity * 1.6)))
            rad = max(4.0, 7.0 * self.scale_factor)
            p.setBrush(QColor(self.theme_bg.red(), self.theme_bg.green(), self.theme_bg.blue(), bg_alpha))
            p.setPen(QPen(QColor(self.theme_border.red(), self.theme_border.green(), self.theme_border.blue(), bd_alpha), 1.0))
            p.drawRoundedRect(QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0), rad, rad)
        dungeons = _dungeon_rows_from_model(self.model)
        if self.orientation == "horizontal":
            _paint_dungeons_horizontal(p, dungeons, self.scale_factor, self.search_dirs, _HudCanvas._draw_outlined_text)
        else:
            _paint_dungeons_vertical(p, dungeons, self.width(), self.scale_factor, self.search_dirs, _HudCanvas._draw_outlined_text)
        p.end()


class QtDungeonHud(QtGameHud):
    # Separate repositionable overlay window for grouped dungeon items (vertical side strip or horizontal bar).

    def __init__(self, state: QtAppState, fonts: FontsQt, position_file: Optional[Path] = None) -> None:
        pos_f = Path(position_file) if position_file else (state_dir() / "dungeon_overlay_position.json")
        super().__init__(state, fonts, position_file=pos_f)
        self.setWindowTitle("OoT Randomizer Dungeons HUD")
        self._opacity_key: str = "dungeon"
        self.panel.layout().removeWidget(self.canvas)
        self.canvas.deleteLater()
        self.canvas = _DungeonCanvas(self.panel)
        self.panel.layout().addWidget(self.canvas)
        self.opts_btn.setText("Dock")
        self.opts_btn.setToolTip("Embed dungeon items back into the main overlay window")
        self.opts_btn.clicked.disconnect()
        self.opts_btn.clicked.connect(self._dock_back)
        self.orient_btn = QPushButton("⇕", self.panel)
        self.orient_btn.setToolTip("Switch between Vertical (side edge) and Horizontal (top/bottom edge) layout")
        self.orient_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.orient_btn.clicked.connect(self._toggle_orientation)
        ctrl_lay = self._ctrl_bar.layout()
        idx_opts = ctrl_lay.indexOf(self.opts_btn)
        ctrl_lay.insertWidget(max(0, idx_opts), self.orient_btn)
        self._hover_controls.append(self.orient_btn)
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
            self.adjustSize()

    def _sync_sections_from_state(self) -> None:
        bg_op = self.state.effective_hud_opacity("dungeon") if (self.state is not None and hasattr(self.state, "effective_hud_opacity")) else (max(0, min(90, int(getattr(self.state, "hud_bg_opacity", 0) or 0))) if self.state is not None else 0)
        self.opacity_slider.blockSignals(True)
        self.opacity_slider.setValue(bg_op)
        self.opacity_slider.blockSignals(False)
        self.canvas.set_bg_opacity(bg_op)
        tb, tbd, ta, tt = _resolve_theme_colors(self.state)
        if (tb, tbd, ta, tt) != (self.canvas.theme_bg, self.canvas.theme_border, self.canvas.theme_accent, self.canvas.theme_text):
            self.canvas.theme_bg, self.canvas.theme_border, self.canvas.theme_accent, self.canvas.theme_text = tb, tbd, ta, tt
            if hasattr(self.canvas, chr(95) + chr(97) + chr(112) + chr(112) + chr(108) + chr(121) + chr(95) + chr(115) + chr(116) + chr(121) + chr(108) + chr(101)):
                self.canvas._apply_style()
            else:
                self.canvas.update()
        orient = str(getattr(self.state, "hud_dungeon_orientation", "vertical") or "vertical") if self.state is not None else "vertical"
        if hasattr(self, "orient_btn"):
            self.orient_btn.setText("⇔" if orient == "horizontal" else "⇕")
        if hasattr(self.canvas, "set_orientation"):
            self.canvas.set_orientation(orient)
        if self.state is not None and hasattr(self.state, "hud_scale"):
            st_sc = max(0.75, min(1.6, float(getattr(self.state, "hud_scale", self.scale_factor) or 1.0)))
            if abs(st_sc - self.scale_factor) >= 0.001 or abs(st_sc - self.canvas.scale_factor) >= 0.001:
                self.scale_factor = st_sc
                self.canvas.set_data(self.canvas.model, self.scale_factor, self.canvas.search_dirs)
        self.adjustSize()
        if self.isVisible():
            self._ensure_within_screen_bounds()

    def _load_multimon_state(self) -> None:
        if getattr(self, "_mm_state_loaded", False):
            return
        self._mm_state_loaded = True
        self._preferred_screen_name = None
        self._norm_pos = None
        self._bound_screen = None
        if self.position_file.is_file():
            try:
                raw = json.loads(self.position_file.read_text(encoding="utf-8"))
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
        try:
            data = json.loads(self.position_file.read_text(encoding="utf-8")) if self.position_file.is_file() else {}
            if not isinstance(data, dict):
                data = {}
            if getattr(self, "_preferred_screen_name", None):
                data["screen_name"] = self._preferred_screen_name
            if getattr(self, "_norm_pos", None) is not None:
                data["rx"] = round(float(self._norm_pos[0]), 4)
                data["ry"] = round(float(self._norm_pos[1]), 4)
            self.position_file.parent.mkdir(parents=True, exist_ok=True)
            self.position_file.write_text(json.dumps(data), encoding="utf-8")
        except Exception:
            pass


class _StatsCanvas(QWidget):
    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.model: Dict[str, Any] = game_overlay.overlay_model({}, set(), set(), [], {})
        self.scale_factor: float = 1.0
        self.search_dirs: List[Path] = [Path(d) for d in _icon_search_dirs(state_dir() / "icons")]
        self.sections: Dict[str, bool] = {"hearts": True, "magic": True, "skulltulas": True, "heart_pieces": True, "rupees": True, "souls": True, "checks": True}
        self.bg_opacity: int = 0
        self.theme_bg: QColor = QColor(12, 22, 18)
        self.theme_border: QColor = QColor(217, 177, 59)
        self.theme_accent: QColor = QColor(162, 226, 184)
        self.theme_text: QColor = QColor(245, 245, 245)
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
        s = self.scale_factor
        if self.orientation == "horizontal":
            w, h = _stats_horizontal_size(self.model, self.sections, s, self.health_style)
            self.setFixedSize(w, h)
            return
        pad = max(3, int(round(4 * s)))
        line = max(12, int(round(15 * s)))
        w = _hud_base_width(s)
        vh = _vitals_section_height(self.model, self.sections, s, line, w - 2 * pad, self.health_style)
        self.setFixedSize(w, max(28, 2 * pad + vh))

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        if self.bg_opacity > 0:
            bg_alpha = int(round(self.bg_opacity * 2.55))
            bd_alpha = min(130, int(round(self.bg_opacity * 1.6)))
            rad = max(4.0, 7.0 * self.scale_factor)
            p.setBrush(QColor(self.theme_bg.red(), self.theme_bg.green(), self.theme_bg.blue(), bg_alpha))
            p.setPen(QPen(QColor(self.theme_border.red(), self.theme_border.green(), self.theme_border.blue(), bd_alpha), 1.0))
            p.drawRoundedRect(QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0), rad, rad)
        s = self.scale_factor
        if self.orientation == "horizontal":
            _paint_vitals_horizontal(p, self.model, self.sections, self.width(), self.height(), s, self.search_dirs, _HudCanvas._draw_outlined_text, self.health_style)
        else:
            pad = max(3, int(round(4 * s)))
            line = max(12, int(round(15 * s)))
            _paint_vitals_section(p, self.model, self.sections, pad, pad, self.width() - 2 * pad, s, line, self.search_dirs, _HudCanvas._draw_outlined_text, self.health_style)
        p.end()


class QtStatsHud(QtGameHud):
    # Separate repositionable overlay window for Health, Dynamic Magic Meter, and Counters.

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
        self.opts_btn.setText("Dock")
        self.opts_btn.setToolTip("Embed health, magic, and counters back into the main overlay window")
        self.opts_btn.clicked.disconnect()
        self.opts_btn.clicked.connect(self._dock_back)
        self.orient_btn = QPushButton("⇕", self.panel)
        self.orient_btn.setToolTip("Switch between Stacked card and Horizontal edge bar layout")
        self.orient_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.orient_btn.clicked.connect(self._toggle_orientation)
        ctrl_lay = self._ctrl_bar.layout()
        idx_opts = ctrl_lay.indexOf(self.opts_btn)
        ctrl_lay.insertWidget(max(0, idx_opts), self.orient_btn)
        self._hover_controls.append(self.orient_btn)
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
            self.adjustSize()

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
            if hasattr(self.canvas, chr(95) + chr(97) + chr(112) + chr(112) + chr(108) + chr(121) + chr(95) + chr(115) + chr(116) + chr(121) + chr(108) + chr(101)):
                self.canvas._apply_style()
            else:
                self.canvas.update()
        orient = str(getattr(self.state, "hud_stats_orientation", "vertical") or "vertical") if self.state is not None else "vertical"
        if hasattr(self, "orient_btn"):
            self.orient_btn.setText("⇔" if orient == "horizontal" else "⇕")
        if hasattr(self.canvas, "set_orientation"):
            self.canvas.set_orientation(orient)
        hs = str(getattr(self.state, "hud_health_style", "hearts") or "hearts") if self.state is not None else "hearts"
        if hasattr(self.canvas, "set_health_style"):
            self.canvas.set_health_style(hs)
        if self.state is not None and hasattr(self.state, "hud_scale"):
            st_sc = max(0.75, min(1.6, float(getattr(self.state, "hud_scale", self.scale_factor) or 1.0)))
            if abs(st_sc - self.scale_factor) >= 0.001 or abs(st_sc - self.canvas.scale_factor) >= 0.001:
                self.scale_factor = st_sc
                self.canvas.set_data(self.canvas.model, self.scale_factor, self.canvas.search_dirs)
        self.adjustSize()
        if self.isVisible():
            self._ensure_within_screen_bounds()

    def _load_multimon_state(self) -> None:
        if getattr(self, "_mm_state_loaded", False):
            return
        self._mm_state_loaded = True
        self._preferred_screen_name = None
        self._norm_pos = None
        self._bound_screen = None
        if self.position_file.is_file():
            try:
                raw = json.loads(self.position_file.read_text(encoding="utf-8"))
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
        try:
            data = json.loads(self.position_file.read_text(encoding="utf-8")) if self.position_file.is_file() else {}
            if not isinstance(data, dict):
                data = {}
            if getattr(self, "_preferred_screen_name", None):
                data["screen_name"] = self._preferred_screen_name
            if getattr(self, "_norm_pos", None) is not None:
                data["rx"] = round(float(self._norm_pos[0]), 4)
                data["ry"] = round(float(self._norm_pos[1]), 4)
            self.position_file.parent.mkdir(parents=True, exist_ok=True)
            self.position_file.write_text(json.dumps(data), encoding="utf-8")
        except Exception:
            pass


class _AreaChecksCanvas(QWidget):
    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.model: Dict[str, Any] = game_overlay.overlay_model({}, set(), set(), [], {})
        self.scale_factor: float = 1.0
        self.search_dirs: List[Path] = []
        self.bg_opacity: int = 0
        self.theme_bg: QColor = QColor(12, 22, 18)
        self.theme_border: QColor = QColor(217, 177, 59)
        self.theme_accent: QColor = QColor(162, 226, 184)
        self.theme_text: QColor = QColor(245, 245, 245)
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
        s = self.scale_factor
        pad = max(5, int(round(6 * s)))
        hdr = max(16, int(round(18 * s)))
        line = max(14, int(round(16 * s)))
        w = max(168, int(round(192 * s)))
        h = 2 * pad + hdr + 2 * line + max(3, int(round(4 * s)))
        self.setFixedSize(w, h)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if self.bg_opacity > 0:
            bg_alpha = int(round(self.bg_opacity * 2.55))
            bd_alpha = min(130, int(round(self.bg_opacity * 1.6)))
            rad = max(4.0, 7.0 * self.scale_factor)
            p.setBrush(QColor(self.theme_bg.red(), self.theme_bg.green(), self.theme_bg.blue(), bg_alpha))
            p.setPen(QPen(QColor(self.theme_border.red(), self.theme_border.green(), self.theme_border.blue(), bd_alpha), 1.0))
            p.drawRoundedRect(QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0), rad, rad)
        s = self.scale_factor
        pad = max(5, int(round(6 * s)))
        hdr = max(16, int(round(18 * s)))
        line = max(14, int(round(16 * s)))
        avail_w = self.width() - 2 * pad
        text_c = QColor(getattr(game_overlay, "TEXT", "#f5f5f5"))
        shadow_c = QColor(getattr(game_overlay, "SHADOW", "#101010"))
        accent_c = QColor(getattr(game_overlay, "ACCENT", "#a2e2b8"))
        gold_c = QColor("#f2d06b")
        missing_c = QColor(getattr(game_overlay, "MISSING_FG", "#9aa4ad"))
        hdr_font = QFont()
        hdr_font.setPointSizeF(max(7.6, 9.2 * s))
        hdr_font.setBold(True)
        row_font = QFont()
        row_font.setPointSizeF(max(7.2, 8.6 * s))
        row_font.setBold(True)
        ac = self.model.get("area_checks") or {}
        area_name = str(ac.get("area") or "").strip()
        a_avail = int(ac.get("available") or 0)
        a_rem = int(ac.get("remaining") or 0)
        a_done = int(ac.get("done") or 0)
        a_total = int(ac.get("total") or 0)
        y = pad
        title = area_name if area_name else "Waiting for area..."
        _HudCanvas._draw_outlined_text(p, QRectF(pad, y, avail_w, hdr), title, gold_c if area_name else missing_c, shadow_c, hdr_font, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        y += hdr
        p.save()
        p.setPen(QPen(QColor(217, 177, 59, 95), 1.0))
        p.drawLine(QPointF(pad, y + 1.0), QPointF(self.width() - pad, y + 1.0))
        p.restore()
        y += max(3, int(round(4 * s)))
        avail_str = f"{a_avail}/{a_rem}" if area_name else "—"
        total_str = f"{a_done}/{a_total}" if area_name else "—"
        r1 = QRectF(pad, y, avail_w, line)
        _HudCanvas._draw_outlined_text(p, r1, "Available", text_c, shadow_c, row_font, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        _HudCanvas._draw_outlined_text(p, r1, avail_str, accent_c if a_avail > 0 else missing_c, shadow_c, row_font, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        y += line
        r2 = QRectF(pad, y, avail_w, line)
        _HudCanvas._draw_outlined_text(p, r2, "Total", text_c, shadow_c, row_font, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        _HudCanvas._draw_outlined_text(p, r2, total_str, gold_c if (a_total > 0 and a_done >= a_total) else text_c, shadow_c, row_font, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        p.end()


class QtAreaChecksHud(QtGameHud):
    # Compact repositionable overlay window showing Available & Total checks for the current area.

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
        self.opts_btn.setText("Hide")
        self.opts_btn.setToolTip("Hide the Current Area Checks window")
        self.opts_btn.clicked.disconnect()
        self.opts_btn.clicked.connect(self._hide_area_window)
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
            if hasattr(self.canvas, chr(95) + chr(97) + chr(112) + chr(112) + chr(108) + chr(121) + chr(95) + chr(115) + chr(116) + chr(121) + chr(108) + chr(101)):
                self.canvas._apply_style()
            else:
                self.canvas.update()
        if self.state is not None and hasattr(self.state, "hud_scale"):
            st_sc = max(0.75, min(1.6, float(getattr(self.state, "hud_scale", self.scale_factor) or 1.0)))
            if abs(st_sc - self.scale_factor) >= 0.001 or abs(st_sc - self.canvas.scale_factor) >= 0.001:
                self.scale_factor = st_sc
                self.canvas.set_data(self.canvas.model, self.scale_factor, self.canvas.search_dirs)
        self.adjustSize()
        if self.isVisible():
            self._ensure_within_screen_bounds()

    def _load_multimon_state(self) -> None:
        if getattr(self, "_mm_state_loaded", False):
            return
        self._mm_state_loaded = True
        self._preferred_screen_name = None
        self._norm_pos = None
        self._bound_screen = None
        if self.position_file.is_file():
            try:
                raw = json.loads(self.position_file.read_text(encoding="utf-8"))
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
        try:
            data = json.loads(self.position_file.read_text(encoding="utf-8")) if self.position_file.is_file() else {}
            if not isinstance(data, dict):
                data = {}
            if getattr(self, "_preferred_screen_name", None):
                data["screen_name"] = self._preferred_screen_name
            if getattr(self, "_norm_pos", None) is not None:
                data["rx"] = round(float(self._norm_pos[0]), 4)
                data["ry"] = round(float(self._norm_pos[1]), 4)
            self.position_file.parent.mkdir(parents=True, exist_ok=True)
            self.position_file.write_text(json.dumps(data), encoding="utf-8")
        except Exception:
            pass
class _StickyNotesCard(QFrame):
    note_changed = Signal()
    focus_lost = Signal()
    lock_toggled = Signal(bool)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("StickyNotesCard")
        self.model: Dict[str, Any] = {}
        self.scale_factor: float = 1.0
        self.search_dirs: List[Path] = []
        self.bg_opacity: int = 0
        self.theme_bg: QColor = QColor(12, 22, 18)
        self.theme_border: QColor = QColor(217, 177, 59)
        self.theme_accent: QColor = QColor(162, 226, 184)
        self.theme_text: QColor = QColor(245, 245, 245)
        self._locked: bool = False
        self._focused: bool = False

        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 6, 8, 8)
        lay.setSpacing(4)

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(6)
        self.title_lbl = QLabel("Sticky Notes", self)
        self.title_lbl.setStyleSheet("color: #e6c253; font-weight: 700; font-size: 8.5pt;")
        top.addWidget(self.title_lbl, 1)

        self.lock_btn = QPushButton("Lock", self)
        self.lock_btn.setCheckable(True)
        self.lock_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.lock_btn.setToolTip("Lock notes (read-only and ignore keyboard focus while playing)")
        self.lock_btn.toggled.connect(self._on_lock_toggled)
        top.addWidget(self.lock_btn)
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
        from PySide6.QtCore import QEvent
        if obj is self.editor:
            if event.type() == QEvent.Type.FocusIn:
                self._focused = True
                self._apply_visual_style()
            elif event.type() == QEvent.Type.FocusOut:
                self._focused = False
                self._apply_visual_style()
                self.focus_lost.emit()
        return super().eventFilter(obj, event)

    def _on_lock_toggled(self, checked: bool) -> None:
        self._locked = bool(checked)
        self.lock_btn.setText("Locked" if self._locked else "Lock")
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
        sc = max(0.75, min(1.6, float(scale or 1.0)))
        if abs(sc - self.scale_factor) >= 0.001:
            self.scale_factor = sc
            self._apply_scale()

    def _apply_scale(self) -> None:
        sc = self.scale_factor
        w = max(200, int(round(265 * sc)))
        h = max(120, int(round(165 * sc)))
        self.setFixedSize(w, h)
        pt = max(8, int(round(9.5 * sc)))
        f = self.editor.font()
        f.setPointSize(pt)
        self.editor.setFont(f)

    def _apply_visual_style(self) -> None:
        if self.bg_opacity > 0:
            bg_alpha = int(round(self.bg_opacity * 2.55))
            bd_alpha = min(160, int(round(self.bg_opacity * 1.8)))
        elif self._focused:
            bg_alpha = 155
            bd_alpha = 135
        else:
            bg_alpha = 0
            bd_alpha = 65
        bd_c = self.theme_border if not self._locked else self.theme_accent
        bd_color = f"rgba({bd_c.red()}, {bd_c.green()}, {bd_c.blue()}, {bd_alpha})"
        self.setStyleSheet(
            f"QFrame#StickyNotesCard {{ background-color: rgba({self.theme_bg.red()}, {self.theme_bg.green()}, {self.theme_bg.blue()}, {bg_alpha}); "
            f"border: 1px solid {bd_color}; border-radius: 8px; }}"
            f"QPlainTextEdit {{ background: transparent; color: {self.theme_text.name()}; border: none; selection-background-color: rgba({self.theme_accent.red()}, {self.theme_accent.green()}, {self.theme_accent.blue()}, 120); }}"
        )


class QtStickyNotesHud(QtGameHud):
    # Repositionable per-save sticky notes overlay window with Wayland on-demand keyboard focus.

    def __init__(self, state: QtAppState, fonts: FontsQt, position_file: Optional[Path] = None) -> None:
        pos_f = Path(position_file) if position_file else (state_dir() / "sticky_notes_position.json")
        self._layer_keyboard_mode: int = 2  # KeyboardInteractivityOnDemand when unlocked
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

        self.opts_btn.setText("Hide")
        self.opts_btn.setToolTip("Hide the Sticky Notes window")
        self.opts_btn.clicked.disconnect()
        self.opts_btn.clicked.connect(self._hide_sticky_window)

        self.sync_save_context()
        self._sync_sections_from_state()
        self._set_controls_hovered(False)

    def _hide_sticky_window(self) -> None:
        self.flush_note()
        if self.state is not None and hasattr(self.state, "set_hud_show_sticky_notes"):
            self.state.set_hud_show_sticky_notes(False)

    def _on_note_changed(self) -> None:
        self._dirty = True
        self._save_timer.start()

    def _on_lock_toggled(self, locked: bool) -> None:
        self._layer_keyboard_mode = 0 if locked else 2
        if self._layer_win:
            _LayerShellBridge.set_keyboard_interactivity(self._layer_win, self._layer_keyboard_mode)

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
            if hasattr(self.canvas, chr(95) + chr(97) + chr(112) + chr(112) + chr(108) + chr(121) + chr(95) + chr(115) + chr(116) + chr(121) + chr(108) + chr(101)):
                self.canvas._apply_style()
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
        if self.state is not None and hasattr(self.state, "hud_scale"):
            st_sc = max(0.75, min(1.6, float(getattr(self.state, "hud_scale", self.scale_factor) or 1.0)))
            if abs(st_sc - self.scale_factor) >= 0.001 or abs(st_sc - self.canvas.scale_factor) >= 0.001:
                self.scale_factor = st_sc
                self.canvas.set_data(self.canvas.model, self.scale_factor, self.canvas.search_dirs)
        self.adjustSize()
        if self.isVisible():
            self._ensure_within_screen_bounds()

    def _load_multimon_state(self) -> None:
        if getattr(self, "_mm_state_loaded", False):
            return
        self._mm_state_loaded = True
        self._preferred_screen_name = None
        self._norm_pos = None
        self._bound_screen = None
        if self.position_file.is_file():
            try:
                raw = json.loads(self.position_file.read_text(encoding="utf-8"))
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
        try:
            data = json.loads(self.position_file.read_text(encoding="utf-8")) if self.position_file.is_file() else {}
            if not isinstance(data, dict):
                data = {}
            if getattr(self, "_preferred_screen_name", None):
                data["screen_name"] = self._preferred_screen_name
            if getattr(self, "_norm_pos", None) is not None:
                data["rx"] = round(float(self._norm_pos[0]), 4)
                data["ry"] = round(float(self._norm_pos[1]), 4)
            self.position_file.parent.mkdir(parents=True, exist_ok=True)
            self.position_file.write_text(json.dumps(data), encoding="utf-8")
        except Exception:
            pass
