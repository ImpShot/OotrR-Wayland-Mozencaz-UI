# Native PySide6 4-column visual save card (progress, medallion/stone ring, 9/9/8 items + centered songs, centered bottles & single-row upgrades).
import math
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from PySide6.QtCore import QPoint, QPointF, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QImage, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from oot_rando.gui.party_save_card import _MEDALLION_TOKEN_MAP, _SONG_ICON_TOKENS, _STONE_TOKEN_MAP, _icon_search_dirs
from oot_rando.gui_qt.theme_qt import COLORS
from oot_rando.paths import state_dir
from oot_rando.tracker import game_overlay

_ICON_CACHE: Dict[Tuple[str, int, bool, bool], QPixmap] = {}


def _find_icon_file(token: str, search_dirs: List[Path]) -> Optional[Path]:
    if not token:
        return None
    tok = str(token)
    candidates = [tok] if tok.lower().endswith(".png") else [tok + ".png", tok]
    for folder in search_dirs:
        if not folder.is_dir():
            continue
        for cand in candidates:
            p = folder / cand
            if p.is_file():
                return p
    return None


def _load_qt_icon(icon_path: Path, size: int, owned: bool, ghost_unowned: bool = False) -> QPixmap:
    key = (str(icon_path), size, bool(owned), bool(ghost_unowned))
    cached = _ICON_CACHE.get(key)
    if cached is not None:
        return cached

    pm = QPixmap(str(icon_path))
    if pm.isNull():
        return QPixmap()
    pm = pm.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
    if not owned:
        img = pm.toImage().convertToFormat(QImage.Format.Format_RGBA8888)
        w, h, bpl = img.width(), img.height(), img.bytesPerLine()
        raw = bytearray(img.constBits())
        lum_scale = 0.42 if ghost_unowned else 0.55
        alpha_scale = 0.22 if ghost_unowned else 0.34
        for y in range(h):
            row_off = y * bpl
            for x in range(w):
                px = row_off + x * 4
                a = raw[px + 3]
                if a == 0:
                    continue
                g = int((0.299 * raw[px] + 0.587 * raw[px + 1] + 0.114 * raw[px + 2]) * lum_scale)
                raw[px] = g
                raw[px + 1] = g
                raw[px + 2] = g
                raw[px + 3] = int(a * alpha_scale)
        dimmed = QImage(bytes(raw), w, h, bpl, QImage.Format.Format_RGBA8888).copy()
        pm = QPixmap.fromImage(dimmed)
    _ICON_CACHE[key] = pm
    return pm


class _MedallionRingWidget(QWidget):
    def __init__(self, medallions: List[dict], stones: List[dict], search_dirs: List[Path], parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._medallions = medallions
        self._stones = stones
        self._search_dirs = search_dirs
        self.setFixedSize(134, 152)

    def _icon(self, item: str, owned: bool, size: int = 20, icon: str = "") -> Optional[QPixmap]:
        tokens: List[str] = []
        if icon:
            tokens.append(str(icon))
        mapped = game_overlay.icon_name(item, 1)
        if mapped:
            tokens.append(str(mapped))
        tokens.extend(
            [k for k, v in _STONE_TOKEN_MAP.items() if v == item]
            + [k for k, v in _MEDALLION_TOKEN_MAP.items() if v == item]
            + [item.replace(" ", "_"), "Item_" + item.replace(" ", "_")]
        )
        seen = set()
        for tok in tokens:
            if not tok or tok in seen:
                continue
            seen.add(tok)
            f = _find_icon_file(tok, self._search_dirs)
            if f is not None:
                pm = _load_qt_icon(f, size, owned)
                if not pm.isNull():
                    return pm
        return None

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        cx, cy, r = 67.0, 52.0, 36.0

        p.setPen(QPen(QColor("#ded6c1"), 1.2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(QPointF(cx, cy), r, r)

        font = QFont()
        font.setPointSize(7)
        font.setBold(True)
        p.setFont(font)

        for idx, med in enumerate(self._medallions):
            ang = math.radians(-90 + idx * 60)
            mx = cx + r * math.cos(ang)
            my = cy + r * math.sin(ang)
            owned = bool(med.get("owned"))
            pm = self._icon(str(med.get("item", "")), owned, 20, str(med.get("icon") or ""))
            if pm is not None:
                p.drawPixmap(int(mx - pm.width() / 2), int(my - pm.height() / 2), pm)
            else:
                fill = QColor(med["colour"]) if owned else QColor("#ebe5d5")
                out = QColor(med.get("border", med["colour"])) if owned else QColor("#c2b89f")
                p.setPen(QPen(out, 1.5))
                p.setBrush(QBrush(fill))
                p.drawEllipse(QPointF(mx, my), 11.0, 11.0)
                p.setPen(QColor("#ffffff") if owned else QColor("#8c826e"))
                p.drawText(int(mx - 11), int(my - 11), 22, 22, Qt.AlignmentFlag.AlignCenter, str(med.get("abbr", ""))[:2])

        p.setPen(QPen(QColor("#ded6c1"), 1.0))
        p.drawLine(18, 104, 116, 104)

        xs = (30.0, 67.0, 104.0)
        sy = 128.0
        for sx, st in zip(xs, self._stones):
            owned = bool(st.get("owned"))
            pm = self._icon(str(st.get("item", "")), owned, 20, str(st.get("icon") or ""))
            if pm is not None:
                p.drawPixmap(int(sx - pm.width() / 2), int(sy - pm.height() / 2), pm)
            else:
                fill = QColor(st["colour"]) if owned else QColor("#ebe5d5")
                out = QColor(st.get("border", st["colour"])) if owned else QColor("#c2b89f")
                p.setPen(QPen(out, 1.5))
                p.setBrush(QBrush(fill))
                gem = QPolygonF([
                    QPointF(sx, sy - 12.0),
                    QPointF(sx + 11.0, sy - 2.0),
                    QPointF(sx + 7.0, sy + 11.0),
                    QPointF(sx - 7.0, sy + 11.0),
                    QPointF(sx - 11.0, sy - 2.0),
                ])
                p.drawPolygon(gem)
                p.setPen(QColor("#ffffff") if owned else QColor("#8c826e"))
                p.drawText(int(sx - 11), int(sy - 10), 22, 22, Qt.AlignmentFlag.AlignCenter, str(st.get("abbr", ""))[:2])
        p.end()


class PartySaveCardWidget(QFrame):
    def __init__(self, summary: Dict[str, Any], icon_dir: Optional[Path] = None, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("SaveCardStrip")
        self.setStyleSheet(
            "QFrame#SaveCardStrip { background-color: #f7f3e8; "
            "border: 1px solid #d7cfb8; border-radius: 8px; }"
        )
        search_dirs = [Path(d) for d in _icon_search_dirs(icon_dir)]

        root = QHBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(14)

        if not summary or not summary.get("started"):
            empty = QLabel("No save file detected yet — start a new game in the port and save.", self)
            empty.setObjectName("MutedLabel")
            empty.setContentsMargins(8, 28, 8, 28)
            root.addWidget(empty)
            return

        # COLUMN 1: PROGRESS
        col1 = QVBoxLayout()
        col1.setSpacing(6)
        p_hdr = QLabel("PROGRESS", self)
        p_hdr.setObjectName("FieldLabel")
        col1.addWidget(p_hdr)

        hearts = int(summary.get("hearts", 3))
        skulls = int(summary.get("skulltulas", 0))
        rupees = int(summary.get("rupees", 0))
        done = int(summary.get("done", 0))
        total = int(summary.get("total", 0))
        chk_txt = (str(done) + "/" + str(total)) if total > 0 else "—"

        col1.addLayout(self._stat_row("♥", str(hearts), "#d13b47", None, True, search_dirs))
        col1.addLayout(self._stat_row("☠", str(skulls), "#c49421" if skulls > 0 else COLORS["muted"], "Item_Token_Gold", skulls > 0, search_dirs))
        col1.addLayout(self._stat_row("◆", str(rupees), "#2e9b5c" if rupees > 0 else COLORS["muted"], "Obj_Rupee_Green", rupees > 0, search_dirs))
        col1.addLayout(self._stat_row("✓", chk_txt, COLORS["text"], None, True, search_dirs))
        col1.addStretch(1)

        slot_badge = QLabel(str(summary.get("slot") or "New File"), self)
        slot_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        slot_badge.setStyleSheet(
            "background-color: #f2ede0; color: #736a58; font-size: 8pt; font-weight: 700; "
            "border: 1px solid #d4cbb4; border-radius: 4px; padding: 3px 8px;"
        )
        col1.addWidget(slot_badge)
        root.addLayout(col1)
        root.addWidget(self._vsep())

        # COLUMN 2: QUEST STATUS
        col2 = QVBoxLayout()
        col2.setSpacing(2)
        q_hdr = QLabel("QUEST STATUS", self)
        q_hdr.setObjectName("FieldLabel")
        q_hdr.setAlignment(Qt.AlignmentFlag.AlignCenter)
        col2.addWidget(q_hdr)
        col2.addWidget(
            _MedallionRingWidget(
                summary.get("medallions") or [],
                summary.get("stones") or [],
                search_dirs,
                self,
            ),
            0,
            Qt.AlignmentFlag.AlignCenter,
        )
        col2.addStretch(1)
        root.addLayout(col2)
        root.addWidget(self._vsep())

        # COLUMN 3: BALANCED INVENTORY ROWS (9 / 9 / 8) & 2x6 SONGS + OFFSET 13TH
        col3 = QVBoxLayout()
        col3.setSpacing(8)
        col3.addStretch(1)

        flat_items = [cell for row_items in (summary.get("items") or []) for cell in row_items]
        balanced_rows = [flat_items[i:i + 9] for i in range(0, len(flat_items), 9)]

        inv_rows = QVBoxLayout()
        inv_rows.setSpacing(4)
        for row_items in balanced_rows:
            r_lay = QHBoxLayout()
            r_lay.setSpacing(4)
            r_lay.addStretch(1)
            for cell in row_items:
                owned = cell.get("state") == "owned"
                lbl = QLabel(self)
                lbl.setFixedSize(30, 30)
                lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
                raw_tip = str(cell.get("label") or cell.get("item") or "")
                tip = {"Stone of Agony": "Echo Gem", "Lens of Truth": "Goggles of Truth"}.get(raw_tip, raw_tip)
                lvl = int(cell.get("level") or 0)
                if lvl > 1:
                    tip = tip + " (Lv " + str(lvl) + ")"
                lbl.setToolTip(tip)

                border_col = str(cell.get("colour") or "#d7cfb8") if owned else "#d4cbb4"
                bg_col = "#fffdf7" if owned else "#f2ede0"
                bw = "1.5px" if owned else "1px"
                lbl.setStyleSheet(
                    "background-color: " + bg_col + "; border: " + bw + " solid " + border_col + "; border-radius: 4px; "
                    "color: " + (border_col if owned else "#8c826e") + "; font-size: 7.5pt; font-weight: " + ("700" if owned else "400") + ";"
                )
                icon_file = _find_icon_file(str(cell.get("icon") or ""), search_dirs)
                if icon_file is not None:
                    pm = _load_qt_icon(icon_file, 22, owned)
                    if not pm.isNull():
                        lbl.setPixmap(pm)
                    else:
                        lbl.setText(str(cell.get("abbr") or "")[:3])
                else:
                    lbl.setText(str(cell.get("abbr") or "")[:3])
                r_lay.addWidget(lbl)
            r_lay.addStretch(1)
            inv_rows.addLayout(r_lay)
        col3.addLayout(inv_rows)

        hsep = QFrame(self)
        hsep.setFixedHeight(1)
        hsep.setStyleSheet("background-color: #d7cfb8; border: none;")
        col3.addWidget(hsep)

        songs_wrap = QHBoxLayout()
        songs_wrap.setContentsMargins(0, 2, 0, 0)
        songs_wrap.setSpacing(12)
        songs_wrap.addStretch(1)

        songs_grid = QVBoxLayout()
        songs_grid.setSpacing(5)
        for group_key in ("songs_top", "songs_warp"):
            group = summary.get(group_key) or []
            if not group:
                continue
            s_row = QHBoxLayout()
            s_row.setSpacing(6)
            for song in group:
                s_row.addWidget(self._song_badge(song, search_dirs))
            songs_grid.addLayout(s_row)
        songs_wrap.addLayout(songs_grid)

        songs_extra = summary.get("songs_extra") or []
        if songs_extra:
            extra_col = QVBoxLayout()
            extra_col.setContentsMargins(4, 0, 0, 0)
            extra_col.setSpacing(4)
            extra_col.addStretch(1)
            for song in songs_extra:
                extra_col.addWidget(self._song_badge(song, search_dirs), 0, Qt.AlignmentFlag.AlignCenter)
            extra_col.addStretch(1)
            songs_wrap.addLayout(extra_col)

        songs_wrap.addStretch(1)
        col3.addLayout(songs_wrap)
        col3.addStretch(1)
        root.addLayout(col3)
        root.addWidget(self._vsep())

        # COLUMN 4: CENTERED BOTTLES (5) & SINGLE-ROW UPGRADES (3)
        col4 = QVBoxLayout()
        col4.setSpacing(7)
        col4.addStretch(1)

        bottles = summary.get("bottles") or []
        b_owned = sum(1 for b in bottles if b.get("owned"))
        b_hdr = QLabel("BOTTLES (" + str(b_owned) + "/5)", self)
        b_hdr.setObjectName("FieldLabel")
        b_hdr.setAlignment(Qt.AlignmentFlag.AlignCenter)
        col4.addWidget(b_hdr)

        b_row = QHBoxLayout()
        b_row.setSpacing(6)
        b_row.addStretch(1)
        for b in bottles:
            owned = bool(b.get("owned"))
            box = QFrame(self)
            box.setFixedSize(36, 46)
            box.setStyleSheet(
                "QFrame { background-color: " + ("#fffdf7" if owned else "#f2ede0") + "; "
                "border: 1px solid " + ("#a9814a" if owned else "#d4cbb4") + "; border-radius: 4px; }"
            )
            bl = QVBoxLayout(box)
            bl.setContentsMargins(2, 3, 2, 2)
            bl.setSpacing(1)
            icon_lbl = QLabel(box)
            icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            icon_f = _find_icon_file(str(b.get("icon") or ""), search_dirs)
            if icon_f is not None:
                pm = _load_qt_icon(icon_f, 20, owned)
                if not pm.isNull():
                    icon_lbl.setPixmap(pm)
            bl.addWidget(icon_lbl)
            slot_t = QLabel(str(b.get("slot", "")), box)
            slot_t.setAlignment(Qt.AlignmentFlag.AlignCenter)
            slot_t.setStyleSheet("border: none; font-size: 7pt; font-weight: 700; color: " + ("#a9814a" if owned else "#8c826e") + ";")
            bl.addWidget(slot_t)
            b_row.addWidget(box)
        b_row.addStretch(1)
        col4.addLayout(b_row)

        hsep2 = QFrame(self)
        hsep2.setFixedHeight(1)
        hsep2.setStyleSheet("background-color: #d7cfb8; border: none;")
        col4.addWidget(hsep2)

        def _add_badge_row(target_lay: QVBoxLayout, header_txt: str, items_list: List[Dict[str, Any]]) -> None:
            hdr_l = QLabel(header_txt, self)
            hdr_l.setObjectName("FieldLabel")
            hdr_l.setAlignment(Qt.AlignmentFlag.AlignCenter)
            target_lay.addWidget(hdr_l)
            row_l = QHBoxLayout()
            row_l.setSpacing(6)
            row_l.addStretch(1)
            for q in items_list:
                lvl = int(q.get("level", 0))
                mx = int(q.get("levels") or q.get("max") or 1)
                owned = lvl > 0 or q.get("state") == "owned"
                q_col = str(q.get("colour") or COLORS["text"]) if owned else "#8c826e"
                box_w = QWidget(self)
                bl_q = QVBoxLayout(box_w)
                bl_q.setContentsMargins(2, 1, 2, 1)
                bl_q.setSpacing(1)
                qi = _find_icon_file(str(q.get("icon") or ""), search_dirs)
                il = QLabel(box_w)
                il.setAlignment(Qt.AlignmentFlag.AlignCenter)
                il.setStyleSheet("border: none; background: transparent;")
                if qi is not None:
                    pm = _load_qt_icon(qi, 20, owned)
                    if not pm.isNull():
                        il.setPixmap(pm)
                    else:
                        il.setText(str(q.get("abbr") or "")[:3])
                else:
                    il.setText(str(q.get("abbr") or "")[:3])
                bl_q.addWidget(il)
                cap_txt = f"{lvl}/{mx}" if mx > 1 else str(q.get("label") or q.get("abbr") or "")
                tl = QLabel(cap_txt, box_w)
                tl.setAlignment(Qt.AlignmentFlag.AlignCenter)
                tl.setStyleSheet("border: none; font-size: 7pt; font-weight: " + ("700" if owned else "500") + "; color: " + q_col + ";")
                bl_q.addWidget(tl)
                row_l.addWidget(box_w)
            row_l.addStretch(1)
            target_lay.addLayout(row_l)

        up_list = summary.get("upgrades") or summary.get("quest_items") or []
        if up_list:
            _add_badge_row(col4, "UPGRADES", up_list)
        fairy_list = summary.get("fairy_rewards") or []
        if fairy_list:
            hsep3 = QFrame(self)
            hsep3.setFixedHeight(1)
            hsep3.setStyleSheet("background-color: #d7cfb8; border: none;")
            col4.addWidget(hsep3)
            _add_badge_row(col4, "GREAT FAIRY", fairy_list)
        col4.addStretch(1)
        root.addLayout(col4, 1)

    def _stat_row(self, glyph: str, value: str, color: str, icon_tok: Optional[str], owned: bool, search_dirs: List[Path]) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(6)
        ico = QLabel(self)
        ico.setFixedSize(18, 18)
        ico.setAlignment(Qt.AlignmentFlag.AlignCenter)
        f = _find_icon_file(icon_tok, search_dirs) if icon_tok else None
        if f is not None:
            pm = _load_qt_icon(f, 16, owned)
            if not pm.isNull():
                ico.setPixmap(pm)
            else:
                ico.setText(glyph)
                ico.setStyleSheet("color: " + color + "; font-weight: 700;")
        else:
            ico.setText(glyph)
            ico.setStyleSheet("color: " + color + "; font-weight: 700;")
        row.addWidget(ico)
        val = QLabel(value, self)
        val.setStyleSheet("color: " + color + "; font-size: 9.5pt; font-weight: 700;")
        row.addWidget(val)
        row.addStretch(1)
        return row

    def _song_badge(self, song: dict, search_dirs: List[Path]) -> QLabel:
        owned = bool(song.get("owned"))
        name = str(song.get("item", ""))
        col = str(song.get("colour") or COLORS["blue"])
        token = _SONG_ICON_TOKENS.get(name) or _SONG_ICON_TOKENS.get(name.replace(chr(39), ""))
        lbl = QLabel(self)
        lbl.setFixedSize(28, 28)
        lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl.setToolTip(name + (" (Owned)" if owned else " (Not learned)"))
        f = _find_icon_file(token, search_dirs) if token else None
        if f is not None:
            pm = _load_qt_icon(f, 20, owned, ghost_unowned=True)
            if not pm.isNull():
                if owned:
                    lbl.setStyleSheet(
                        "background-color: #fffdf7; border: 1.5px solid " + col + "; border-radius: 6px;"
                    )
                else:
                    lbl.setStyleSheet(
                        "background-color: #ede7d8; border: 1px dashed #c8bfa8; border-radius: 6px;"
                    )
                lbl.setPixmap(pm)
                return lbl
        fg = col if owned else "#8c826e"
        lbl.setText(str(song.get("abbr") or "S")[:3])
        lbl.setStyleSheet(
            "background-color: " + ("#fffdf7" if owned else "#ede7d8") + "; "
            "color: " + fg + "; border: " + ("1.5px solid " + col if owned else "1px dashed #c8bfa8") + "; "
            "border-radius: 14px; font-size: 7pt; font-weight: " + ("700" if owned else "400") + ";"
        )
        return lbl

    def _vsep(self) -> QFrame:
        sep = QFrame(self)
        sep.setFixedWidth(1)
        sep.setStyleSheet("background-color: #d7cfb8; border: none;")
        return sep
class DungeonItemsFlyout(QFrame):
    # Compact popup flyout displaying per-dungeon Small Keys, Keyrings, Boss Keys, Maps, and Compasses.

    def __init__(
        self,
        summary: Optional[Dict[str, Any]],
        party_name: str = "",
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self.setObjectName("DungeonFlyoutCard")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self._summary: Dict[str, Any] = dict(summary or {})
        self._rows: List[Dict[str, Any]] = [
            dict(r) for r in (self._summary.get("dungeon_items") or ()) if isinstance(r, dict)
        ]
        self._search_dirs: List[Path] = [Path(d) for d in _icon_search_dirs(state_dir() / "icons")]
        self._collected_only: bool = False

        self.setStyleSheet(
            f"QFrame#DungeonFlyoutCard {{ background: {COLORS.get('card', '#fbf7ec')}; "
            f"border: 1px solid {COLORS.get('border', '#d6ccb4')}; border-radius: 10px; }}"
            f"QLabel {{ color: {COLORS.get('text', '#2d2a24')}; background: transparent; border: none; }}"
            f"QCheckBox {{ color: {COLORS.get('muted', '#6c6557')}; font-size: 8.5pt; }}"
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(8)

        hdr = QHBoxLayout()
        hdr.setSpacing(8)
        title_txt = f"Dungeon Items · {party_name}" if party_name else "Dungeon Items"
        title_lbl = QLabel(title_txt, self)
        title_lbl.setStyleSheet("font-size: 10pt; font-weight: 700;")
        hdr.addWidget(title_lbl, 1)

        self.filter_cb = QCheckBox("Collected only", self)
        self.filter_cb.setCursor(Qt.CursorShape.PointingHandCursor)
        self.filter_cb.toggled.connect(self._on_filter_toggled)
        hdr.addWidget(self.filter_cb)

        close_btn = QPushButton("×", self)
        close_btn.setFixedSize(22, 22)
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.clicked.connect(self.close)
        hdr.addWidget(close_btn)
        root.addLayout(hdr)

        self._grid_host = QWidget(self)
        self._grid = QGridLayout(self._grid_host)
        self._grid.setContentsMargins(0, 2, 0, 0)
        self._grid.setHorizontalSpacing(14)
        self._grid.setVerticalSpacing(5)
        root.addWidget(self._grid_host)

        self._empty_lbl = QLabel("No dungeon items collected yet.", self)
        self._empty_lbl.setStyleSheet(f"color: {COLORS.get('muted', '#6c6557')}; font-size: 9pt; padding: 6px 2px;")
        self._empty_lbl.hide()
        root.addWidget(self._empty_lbl)

        self._rebuild_rows()

    @staticmethod
    def _row_has_collected(row: Dict[str, Any]) -> bool:
        sm = row.get("small")
        if isinstance(sm, (list, tuple)) and len(sm) >= 2 and int(sm[0] or 0) > 0:
            return True
        return bool(row.get("keyring_collected") or row.get("boss") or row.get("map") or row.get("compass"))

    def _icon_label(self, token: str, owned: bool, tooltip: str, size: int = 16) -> QLabel:
        lbl = QLabel(self._grid_host)
        lbl.setFixedSize(size + 2, size + 2)
        lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl.setToolTip(tooltip)
        f = _find_icon_file(token, self._search_dirs)
        pm = _load_qt_icon(f, size, owned, ghost_unowned=not owned) if f is not None else QPixmap()
        if not pm.isNull():
            lbl.setPixmap(pm)
        else:
            short = {"Item_Dungeon_SmallKey": "K", "Item_Dungeon_BossKey": "BK", "Item_Dungeon_Map": "M", "Item_Dungeon_Compass": "C"}.get(token, "?")
            col = "#2b6b3f" if owned else "#a49c8c"
            lbl.setText(short)
            lbl.setStyleSheet(f"font-size: 7.5pt; font-weight: 700; color: {col};")
        return lbl

    def _on_filter_toggled(self, checked: bool) -> None:
        self._collected_only = bool(checked)
        self._rebuild_rows()

    def _rebuild_rows(self) -> None:
        while self._grid.count():
            item = self._grid.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

        rows = [r for r in self._rows if (not self._collected_only or self._row_has_collected(r))]
        if not rows:
            self._grid_host.hide()
            self._empty_lbl.setText(
                "No dungeon items collected yet." if self._rows else "Dungeon item details unavailable for this save."
            )
            self._empty_lbl.show()
            self.adjustSize()
            return

        self._empty_lbl.hide()
        self._grid_host.show()

        half = (len(rows) + 1) // 2
        for idx, row in enumerate(rows):
            col_block = 0 if idx < half else 1
            r_idx = idx if idx < half else (idx - half)
            cell = QFrame(self._grid_host)
            cell.setStyleSheet(
                "QFrame { background: rgba(214, 204, 180, 55); border: 1px solid rgba(180, 168, 140, 90); border-radius: 6px; }"
            )
            c_lay = QHBoxLayout(cell)
            c_lay.setContentsMargins(8, 4, 8, 4)
            c_lay.setSpacing(6)

            name_lbl = QLabel(str(row.get("label") or row.get("dungeon") or row.get("abbr") or "?"), cell)
            name_lbl.setStyleSheet("font-size: 8.5pt; font-weight: 700; min-width: 72px;")
            name_lbl.setToolTip(str(row.get("dungeon") or ""))
            c_lay.addWidget(name_lbl)

            sm = row.get("small")
            if isinstance(sm, (list, tuple)) and len(sm) >= 2:
                found, total = int(sm[0] or 0), int(sm[1] or 0)
                ring_on = bool(row.get("keyring_enabled"))
                ring_got = bool(row.get("keyring_collected"))
                c_lay.addWidget(self._icon_label("Item_Dungeon_SmallKey", found > 0 or ring_got, f"Small Keys: {found}/{total}"))
                k_txt = f"{found}/{total}" + (" ★" if ring_got else (" (Ring)" if ring_on else ""))
                k_lbl = QLabel(k_txt, cell)
                k_col = "#8c6514" if ring_got else ("#26683c" if found >= total and total > 0 else ("#2d2a24" if found > 0 else "#8a8272"))
                k_lbl.setStyleSheet(f"font-size: 8.5pt; font-weight: 700; color: {k_col};")
                k_lbl.setToolTip("Keyring collected" if ring_got else ("Keyring enabled" if ring_on else f"{found} of {total} small keys"))
                c_lay.addWidget(k_lbl)

            c_lay.addStretch(1)

            if row.get("boss") is not None:
                owned = bool(row.get("boss"))
                c_lay.addWidget(self._icon_label("Item_Dungeon_BossKey", owned, "Boss Key: Owned" if owned else "Boss Key: Missing"))
            if row.get("map") is not None:
                owned = bool(row.get("map"))
                c_lay.addWidget(self._icon_label("Item_Dungeon_Map", owned, "Map: Owned" if owned else "Map: Missing"))
            if row.get("compass") is not None:
                owned = bool(row.get("compass"))
                c_lay.addWidget(self._icon_label("Item_Dungeon_Compass", owned, "Compass: Owned" if owned else "Compass: Missing"))

            self._grid.addWidget(cell, r_idx, col_block)

        self.adjustSize()

    def popup_near(self, anchor: QWidget) -> None:
        self.adjustSize()
        pos = anchor.mapToGlobal(QPoint(0, anchor.height() + 4))
        self.move(pos)
        self.show()


class SaveNotesDialog(QDialog):
    # Compact editable sticky notes popout synced to the same per-save sticky_notes.json entry as QtStickyNotesHud.

    notes_saved = Signal(str)

    def __init__(
        self,
        state: Any,
        note_key: str,
        party_name: str = "",
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._state = state
        self._note_key = str(note_key)
        self._party_name = str(party_name or "").strip()
        self._dirty = False

        self.setWindowTitle(f"Sticky Notes · {self._party_name}" if self._party_name else "Sticky Notes")
        self.resize(420, 290)

        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(300)
        self._save_timer.timeout.connect(self.flush_note)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(8)

        hdr = QLabel(f"Sticky Notes · {self._party_name}" if self._party_name else "Sticky Notes", self)
        hdr.setObjectName("CardHeading")
        lay.addWidget(hdr)

        sub = QLabel("Saved per adventure and synced with the in-game Sticky Notes overlay.", self)
        sub.setObjectName("SmallLabel")
        sub.setWordWrap(True)
        lay.addWidget(sub)

        self.editor = QPlainTextEdit(self)
        self.editor.setPlaceholderText("Write hints, shop prices, or routing reminders for this save...")
        initial = self._state.load_sticky_note(self._note_key) if hasattr(self._state, "load_sticky_note") else ""
        self.editor.setPlainText(initial)
        self.editor.textChanged.connect(self._on_changed)
        lay.addWidget(self.editor, 1)

        btns = QHBoxLayout()
        clear_btn = QPushButton("Clear", self)
        clear_btn.setObjectName("SecondaryButton")
        clear_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        clear_btn.clicked.connect(self._clear_note)
        btns.addWidget(clear_btn)

        btns.addStretch(1)

        done_btn = QPushButton("Done", self)
        done_btn.setObjectName("GoldButton")
        done_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        done_btn.clicked.connect(self.accept)
        btns.addWidget(done_btn)
        lay.addLayout(btns)

    def _on_changed(self) -> None:
        self._dirty = True
        self._save_timer.start()

    def _clear_note(self) -> None:
        if self.editor.toPlainText():
            self.editor.setPlainText("")
            self.flush_note()

    def flush_note(self) -> None:
        if self._save_timer.isActive():
            self._save_timer.stop()
        if not self._dirty:
            return
        text = self.editor.toPlainText()
        if hasattr(self._state, "save_sticky_note"):
            self._state.save_sticky_note(text, note_key=self._note_key, label=self._party_name)
        if hasattr(self._state, "hud_sections_changed"):
            self._state.hud_sections_changed.emit()
        self._dirty = False
        self.notes_saved.emit(text)

    def accept(self) -> None:
        self.flush_note()
        super().accept()

    def reject(self) -> None:
        self.flush_note()
        super().reject()

    def closeEvent(self, event) -> None:
        self.flush_note()
        super().closeEvent(event)
