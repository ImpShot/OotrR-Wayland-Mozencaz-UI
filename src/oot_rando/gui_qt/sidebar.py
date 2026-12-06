"""Classic fixed-width vertical left sidebar matching OoT Randomizer v0.8.5 1:1."""
from typing import Callable, Dict, List, Optional, Set

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QKeyEvent, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from oot_rando.gui_qt.theme_qt import COLORS, MIDNA_DARK_SIDEBAR, NAV_ICONS, FontsQt


class TriforceMark(QWidget):
    def __init__(self, color: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._color = QColor(color)
        self.setFixedSize(30, 27)

    def set_color(self, color: str) -> None:
        self._color = QColor(color)
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self._color)
        w, h = 28.0, 24.5
        ox, oy = 1.0, 1.0
        half = w / 2.0
        mid_y = oy + h / 2.0
        tris = (
            ((ox + half, oy), (ox + w * 0.25, mid_y), (ox + w * 0.75, mid_y)),
            ((ox + w * 0.25, mid_y), (ox, oy + h), (ox + half, oy + h)),
            ((ox + w * 0.75, mid_y), (ox + half, oy + h), (ox + w, oy + h)),
        )
        for pts in tris:
            poly = QPolygonF([QPointF(x, y) for x, y in pts])
            painter.drawPolygon(poly)



class _NavGlyph(QWidget):
    """Vector menu icon matching upstream theme.nav_glyph 1:1 for Linux/Wayland."""

    def __init__(self, key: str, color: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.key = key
        self._color = QColor(color)
        self.setFixedSize(28, 22)

    def set_color(self, color: str) -> None:
        c = QColor(color)
        if c != self._color:
            self._color = c
            self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.translate(5.0, 2.0)
        pen = QPen(self._color, 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)

        k = self.key
        if k == "home":
            p.drawPolygon(QPolygonF([
                QPointF(2, 8), QPointF(9, 2), QPointF(16, 8), QPointF(16, 16), QPointF(2, 16),
            ]))
        elif k == "parties":
            for y in (3.0, 8.0, 13.0):
                p.drawRect(QRectF(3.0, y, 12.0, 3.0))
        elif k == "newseed":
            pen.setWidthF(1.8)
            p.setPen(pen)
            p.drawLine(QPointF(9, 2), QPointF(9, 16))
            p.drawLine(QPointF(2, 9), QPointF(16, 9))
        elif k == "forging":
            pen.setWidthF(1.5)
            p.setPen(pen)
            p.drawPolygon(QPolygonF([
                QPointF(2.0, 10.5), QPointF(15.0, 10.5), QPointF(12.5, 13.0),
                QPointF(13.5, 16.0), QPointF(4.5, 16.0), QPointF(5.5, 13.0),
                QPointF(3.5, 12.0),
            ]))
            p.drawRect(QRectF(5.0, 2.5, 6.5, 3.5))
            p.drawLine(QPointF(8.2, 6.0), QPointF(13.5, 9.2))
        elif k == "tracker":
            pen.setWidthF(1.8)
            p.setPen(pen)
            p.drawPolyline(QPolygonF([QPointF(2, 9), QPointF(6, 13), QPointF(15, 4)]))
        elif k == "multiworld":
            p.drawEllipse(QRectF(2.0, 2.0, 14.0, 14.0))
            p.drawEllipse(QRectF(6.0, 2.0, 6.0, 14.0))
            pen.setWidthF(1.2)
            p.setPen(pen)
            p.drawLine(QPointF(2, 9), QPointF(16, 9))
        elif k == "setup":
            p.drawEllipse(QRectF(4.0, 4.0, 10.0, 10.0))
            p.setBrush(self._color)
            p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(QRectF(7.0, 7.0, 4.0, 4.0))
        elif k == "spoiler":
            p.drawEllipse(QRectF(1.0, 5.0, 16.0, 8.0))
            p.setBrush(self._color)
            p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(QRectF(7.0, 7.0, 4.0, 4.0))
        else:
            p.drawEllipse(QRectF(2.0, 2.0, 14.0, 14.0))
            f = QFont(self.font())
            f.setPointSize(8)
            f.setBold(True)
            p.setFont(f)
            p.drawText(QRectF(2.0, 2.0, 14.0, 14.0), Qt.AlignmentFlag.AlignCenter, "?")


class SidebarRow(QFrame):
    def __init__(
        self,
        key: str,
        text: str,
        fonts: FontsQt,
        on_click: Callable[[], None],
        on_move: Optional[Callable[[str, int], None]] = None,
        is_action: bool = False,
        icon_pixmap: Optional[QPixmap] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.key = key
        self.is_action = is_action
        self._fonts = fonts
        self._on_click = on_click
        self._on_move = on_move
        self._hovered = False
        self._selected = False
        self._last_palette: Dict[str, str] = {}
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 8, 0)
        lay.setSpacing(0)

        self.bar = QFrame(self)
        self.bar.setFixedWidth(3)
        self.bar.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
        lay.addWidget(self.bar)

        self._nav_glyph: Optional[_NavGlyph] = None
        self.icon_lbl: Optional[QLabel] = None
        if icon_pixmap is not None and not icon_pixmap.isNull():
            self.icon_lbl = QLabel(self)
            self.icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.icon_lbl.setPixmap(icon_pixmap)
            self.icon_lbl.setContentsMargins(8, 7, 5, 7)
            lay.addWidget(self.icon_lbl)
        elif fonts.has_icons and NAV_ICONS.get(key):
            self.icon_lbl = QLabel(NAV_ICONS[key], self)
            self.icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.icon_lbl.setFont(fonts.make(fonts.icons, 12))
            self.icon_lbl.setFixedWidth(32)
            self.icon_lbl.setContentsMargins(8, 8, 4, 8)
            lay.addWidget(self.icon_lbl)
        else:
            self._nav_glyph = _NavGlyph(key, COLORS["sidebar_text"], self)
            lay.addSpacing(6)
            lay.addWidget(self._nav_glyph, 0, Qt.AlignmentFlag.AlignVCenter)
            lay.addSpacing(2)

        self.text_lbl = QLabel(text, self)
        self.text_lbl.setContentsMargins(2, 9, 4, 9)
        lay.addWidget(self.text_lbl, 1)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._on_click()
        super().mousePressEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        k = event.key()
        if k in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self._on_click()
            event.accept()
            return
        if k == Qt.Key.Key_Down and self._on_move is not None:
            self._on_move(self.key, 1)
            event.accept()
            return
        if k == Qt.Key.Key_Up and self._on_move is not None:
            self._on_move(self.key, -1)
            event.accept()
            return
        super().keyPressEvent(event)

    def focusInEvent(self, event) -> None:
        if self._last_palette:
            self.apply_palette(self._last_palette)
        super().focusInEvent(event)

    def focusOutEvent(self, event) -> None:
        if self._last_palette:
            self.apply_palette(self._last_palette)
        super().focusOutEvent(event)

    def enterEvent(self, event) -> None:
        self._hovered = True
        if self._last_palette:
            self.apply_palette(self._last_palette)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        if self._last_palette:
            self.apply_palette(self._last_palette)
        super().leaveEvent(event)

    def set_selected(self, selected: bool, palette: Dict[str, str]) -> None:
        self._selected = selected
        self.apply_palette(palette)

    def apply_palette(self, p: Dict[str, str]) -> None:
        self._last_palette = p
        if self.is_action:
            bg = p["active_bg"] if self._selected else (p["hover_bg"] if self._hovered else p["bg"])
            fg = "#ffffff" if (self._selected or self._hovered) else p["action_fg"]
            bar_color = p["accent"] if self._selected else bg
            font = self._fonts.make(self._fonts.strong if self._selected else self._fonts.ui, 10, bold=self._selected)
        else:
            bg = p["active_bg"] if self._selected else (p["hover_bg"] if self._hovered else p["bg"])
            fg = "#fbf6e6" if self._selected else p["fg"]
            bar_color = p["accent"] if self._selected else bg
            font = self._fonts.make(self._fonts.strong if self._selected else self._fonts.ui, 10, bold=self._selected)

        border = p["accent"] if self.hasFocus() else bg
        self.setStyleSheet(f"SidebarRow {{ background-color: {bg}; border: 2px solid {border}; border-radius: 5px; }}")
        self.bar.setStyleSheet(f"background-color: {bar_color}; margin-top: 5px; margin-bottom: 5px; border: none;")
        icon_fg = p["accent"] if (self._selected or self.is_action) else fg
        if self._nav_glyph is not None:
            self._nav_glyph.set_color(icon_fg)
        elif self.icon_lbl is not None:
            self.icon_lbl.setStyleSheet(f"background: transparent; color: {icon_fg}; border: none;")
        self.text_lbl.setFont(font)
        self.text_lbl.setStyleSheet(f"background: transparent; color: {fg}; border: none;")


class AdventureCard(QFrame):
    """Bottom sidebar card showing the current adventure and grouped seed hash."""

    def __init__(self, fonts: FontsQt, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._fonts = fonts
        self._action: Optional[Callable[[], None]] = None
        self._palette: Dict[str, str] = {}
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(2)

        self.title_lbl = QLabel("NO ADVENTURE YET", self)
        self.title_lbl.setFont(fonts.make(fonts.strong, 8, bold=True))
        lay.addWidget(self.title_lbl)

        self.name_lbl = QLabel("Create a seed to start", self)
        self.name_lbl.setFont(fonts.make(fonts.strong, 10, bold=True))
        self.name_lbl.setWordWrap(True)
        lay.addWidget(self.name_lbl)

        self.detail_lbl = QLabel("", self)
        self.detail_lbl.setFont(fonts.make(fonts.mono, 9))
        self.detail_lbl.hide()
        lay.addWidget(self.detail_lbl)

    def set_adventure(self, title: str, name: str, detail: str = "", action: Optional[Callable[[], None]] = None) -> None:
        self.title_lbl.setText(str(title or "").upper())
        self.name_lbl.setText(str(name or ""))
        d = str(detail or "").strip()
        self.detail_lbl.setText(d)
        self.detail_lbl.setVisible(bool(d))
        self._action = action

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._action is not None:
            self._action()
        super().mousePressEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space) and self._action is not None:
            self._action()
            event.accept()
            return
        super().keyPressEvent(event)

    def focusInEvent(self, event) -> None:
        if self._palette:
            self.apply_palette(self._palette)
        super().focusInEvent(event)

    def focusOutEvent(self, event) -> None:
        if self._palette:
            self.apply_palette(self._palette)
        super().focusOutEvent(event)

    def apply_palette(self, p: Dict[str, str]) -> None:
        self._palette = p
        border = p["accent"] if self.hasFocus() else p["hover_bg"]
        self.setStyleSheet(
            f"AdventureCard {{ background-color: {p['hover_bg']}; border: 2px solid {border}; border-radius: 6px; }}"
        )
        self.title_lbl.setStyleSheet(f"background: transparent; color: {p['muted']}; border: none;")
        self.name_lbl.setStyleSheet(f"background: transparent; color: {p['brand_fg']}; border: none;")
        self.detail_lbl.setStyleSheet(f"background: transparent; color: {p['fg']}; border: none;")


class Sidebar(QFrame):
    """Dark green navigation column with Triforce mark, focusable menu, and Adventure Card."""

    def __init__(
        self,
        fonts: FontsQt,
        on_select: Callable[[str], None],
        footer: str = "",
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.fonts = fonts
        self.on_select = on_select
        self.items: Dict[str, SidebarRow] = {}
        self.order: List[str] = []
        self.hidden: Set[str] = set()
        self.current: Optional[str] = None
        self._midna_active = False
        self._action_keys: Set[str] = set()

        self.setFixedWidth(230)
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(2)

        brand = QWidget(self)
        brand_lay = QHBoxLayout(brand)
        brand_lay.setContentsMargins(20, 26, 20, 24)
        brand_lay.setSpacing(12)

        self._mark = TriforceMark(COLORS["gold"], brand)
        brand_lay.addWidget(self._mark, 0, Qt.AlignmentFlag.AlignVCenter)

        names = QWidget(brand)
        names_lay = QVBoxLayout(names)
        names_lay.setContentsMargins(0, 0, 0, 0)
        names_lay.setSpacing(1)

        self._brand_title = QLabel("OoT Randomizer", names)
        self._brand_title.setFont(fonts.make(fonts.display, 12, bold=True))
        names_lay.addWidget(self._brand_title)

        self._brand_sub = QLabel("Remake edition", names)
        self._brand_sub.setFont(fonts.make(fonts.ui, 9))
        names_lay.addWidget(self._brand_sub)

        brand_lay.addWidget(names, 1)
        self._layout.addWidget(brand)

        self._menu_lbl = QLabel("MENU", self)
        self._menu_lbl.setFont(fonts.make(fonts.strong, 8, bold=True))
        self._menu_lbl.setContentsMargins(26, 0, 12, 6)
        self._layout.addWidget(self._menu_lbl)

        self._nav_container = QWidget(self)
        self._nav_layout = QVBoxLayout(self._nav_container)
        self._nav_layout.setContentsMargins(12, 0, 12, 0)
        self._nav_layout.setSpacing(1)
        self._layout.addWidget(self._nav_container, 1)

        adv_wrap = QWidget(self)
        adv_lay = QVBoxLayout(adv_wrap)
        adv_lay.setContentsMargins(14, 10, 14, 0)
        self.adventure = AdventureCard(fonts, adv_wrap)
        adv_lay.addWidget(self.adventure)
        self._layout.addWidget(adv_wrap)

        self.footer = QLabel(footer, self)
        self.footer.setFont(fonts.make(fonts.ui, 9))
        self.footer.setWordWrap(True)
        self.footer.setStyleSheet("padding: 8px 20px 18px 26px;")
        self._layout.addWidget(self.footer)

        self._apply_theme()

    def _palette(self) -> Dict[str, str]:
        if self._midna_active:
            return MIDNA_DARK_SIDEBAR
        c = COLORS
        return {
            "bg": c["sidebar"],
            "fg": c["sidebar_text"],
            "muted": c["sidebar_muted"],
            "hover_bg": c["sidebar_hover"],
            "active_bg": c["sidebar_active"],
            "accent": c["gold"],
            "action_bg": c["sidebar_hover"],
            "action_fg": "#fbf6e6",
            "brand_fg": "#f4eedc",
        }

    def set_adventure(self, title: str, name: str, detail: str = "", action: Optional[Callable[[], None]] = None) -> None:
        self.adventure.set_adventure(title, name, detail=detail, action=action)

    def add(self, key: str, text: str) -> None:
        row = SidebarRow(
            key, text, self.fonts,
            on_click=lambda k=key: self.on_select(k),
            on_move=self.move_focus,
            is_action=False,
            parent=self._nav_container,
        )
        row.apply_palette(self._palette())
        self._nav_layout.addWidget(row)
        self.items[key] = row
        self.order.append(key)

    def add_action(self, key: str, text: str, command: Callable[[], None], icon_pixmap: Optional[QPixmap] = None) -> None:
        row = SidebarRow(
            key, text, self.fonts,
            on_click=command,
            on_move=self.move_focus,
            is_action=True,
            icon_pixmap=icon_pixmap,
            parent=self._nav_container,
        )
        row.apply_palette(self._palette())
        self._nav_layout.addSpacing(4)
        self._nav_layout.addWidget(row)
        self._nav_layout.addSpacing(2)
        self.items[key] = row
        self.order.append(key)
        self._action_keys.add(key)

    def visible_keys(self) -> List[str]:
        return [k for k in self.order if k not in self.hidden]

    def move_focus(self, key: str, step: int) -> None:
        shown = self.visible_keys()
        if key not in shown or not shown:
            return
        nxt = shown[(shown.index(key) + step) % len(shown)]
        self.items[nxt].setFocus()

    def set_visible(self, key: str, visible: bool) -> None:
        row = self.items.get(key)
        if row is None:
            return
        if visible:
            self.hidden.discard(key)
            row.setVisible(True)
        else:
            self.hidden.add(key)
            row.setVisible(False)

    def gap(self) -> None:
        self._nav_layout.addStretch(1)

    def select(self, key: str) -> None:
        p = self._palette()
        if self.current in self.items:
            self.items[self.current].set_selected(False, p)
        self.current = key
        if key in self.items:
            self.items[key].set_selected(True, p)

    def set_midna_style(self, active: bool) -> None:
        active = bool(active)
        if self._midna_active == active:
            return
        self._midna_active = active
        self._apply_theme()

    def _apply_theme(self) -> None:
        p = self._palette()
        self.setStyleSheet("Sidebar { background-color: " + p["bg"] + "; border: none; }")
        self._mark.set_color(p["accent"])
        self._brand_title.setStyleSheet("background: transparent; color: " + p["brand_fg"] + ";")
        self._brand_sub.setStyleSheet("background: transparent; color: " + p["muted"] + ";")
        self._menu_lbl.setStyleSheet("background: transparent; color: " + p["muted"] + ";")
        self.adventure.apply_palette(p)
        self.footer.setStyleSheet("background: transparent; color: " + p["muted"] + "; padding: 8px 20px 18px 26px;")
        for key, row in self.items.items():
            row.set_selected(key == self.current, p)
