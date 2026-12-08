# Native PySide6 4-column visual save card (progress, medallion/stone ring, 9/9/8 items + centered songs, centered bottles & single-row upgrades).
import math
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QImage, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from oot_rando.gui.party_save_card import _MEDALLION_TOKEN_MAP, _SONG_ICON_TOKENS, _STONE_TOKEN_MAP, _icon_search_dirs
from oot_rando.gui_qt.theme_qt import COLORS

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

    def _icon(self, item: str, owned: bool, size: int = 20) -> Optional[QPixmap]:
        tokens = (
            [k for k, v in _STONE_TOKEN_MAP.items() if v == item]
            + [k for k, v in _MEDALLION_TOKEN_MAP.items() if v == item]
            + [item.replace(" ", "_"), "Item_" + item.replace(" ", "_")]
        )
        for tok in tokens:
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
            pm = self._icon(str(med.get("item", "")), owned, 20)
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
            pm = self._icon(str(st.get("item", "")), owned, 20)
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

        u_hdr = QLabel("UPGRADES", self)
        u_hdr.setObjectName("FieldLabel")
        u_hdr.setAlignment(Qt.AlignmentFlag.AlignCenter)
        col4.addWidget(u_hdr)

        u_row = QHBoxLayout()
        u_row.setSpacing(6)
        u_row.addStretch(1)
        for q in summary.get("quest_items") or []:
            lvl = int(q.get("level", 0))
            mx = int(q.get("max", 1))
            owned = lvl > 0
            q_col = str(q.get("colour") or COLORS["text"]) if owned else "#8c826e"
            q_out = str(q.get("colour") or "#d7cfb8") if owned else "#d4cbb4"
            pill = QFrame(self)
            pill.setStyleSheet(
                "QFrame { background-color: " + ("#fffdf7" if owned else "#f2ede0") + "; "
                "border: 1px solid " + q_out + "; border-radius: 5px; }"
            )
            pl = QHBoxLayout(pill)
            pl.setContentsMargins(7, 5, 9, 5)
            pl.setSpacing(5)
            qi = _find_icon_file(str(q.get("icon") or ""), search_dirs)
            if qi is not None:
                pm = _load_qt_icon(qi, 18, owned)
                if not pm.isNull():
                    il = QLabel(pill)
                    il.setStyleSheet("border: none;")
                    il.setPixmap(pm)
                    pl.addWidget(il)
            txt = (str(q.get("label", "")) + " " + str(lvl) + "/" + str(mx)) if mx > 1 else str(q.get("label", ""))
            tl = QLabel(txt, pill)
            tl.setStyleSheet("border: none; font-size: 7.5pt; font-weight: " + ("700" if owned else "500") + "; color: " + q_col + ";")
            pl.addWidget(tl)
            u_row.addWidget(pill)
        u_row.addStretch(1)
        col4.addLayout(u_row)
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
