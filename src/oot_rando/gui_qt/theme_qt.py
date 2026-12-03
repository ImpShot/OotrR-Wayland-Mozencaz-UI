# Hyrule parchment and forest-green Qt theme matching OoT Randomizer v0.8.5 (WCAG AA).
from pathlib import Path
from typing import Callable, Optional, Sequence, Tuple

from PySide6.QtCore import QDir, QEvent, QObject, QPointF, QTimer, Qt
from PySide6.QtGui import QFont, QFontDatabase, QWheelEvent
from PySide6.QtWidgets import (
    QAbstractScrollArea,
    QAbstractSpinBox,
    QApplication,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QSlider,
    QVBoxLayout,
    QWidget,
)

# Forest green, Triforce gold, Hylian blue, on parchment (v0.8.5 WCAG AA palette).
COLORS = {
    "page": "#f2eee3",
    "surface": "#fffdf8",
    "field": "#f7f3ea",
    "field_hover": "#efe9db",
    "line": "#e3dccb",
    "line_strong": "#cfc5ad",
    "border_control": "#8a806d",
    "text": "#1f2a24",
    "muted": "#5f6960",
    "faint": "#a3a99f",
    "green": "#2f7a55",
    "green_dark": "#245a45",
    "green_soft": "#e4efe7",
    "gold": "#d5a62b",
    "gold_hover": "#e2b746",
    "gold_pressed": "#c0921c",
    "gold_text": "#2b2108",
    "blue": "#2f5f8f",
    "sidebar": "#163a2d",
    "sidebar_hover": "#1e4a3a",
    "sidebar_active": "#245a45",
    "sidebar_text": "#b9d2c2",
    "sidebar_muted": "#7f9e8d",
    "track_off": "#d8d0bd",
    "amber": "#b3741a",
    "amber_text": "#8a5a12",
    "amber_soft": "#fbf1dc",
    "red": "#a3412e",
    "red_soft": "#f8e6e1",
    "gold_soft": "#f8eecf",
    "hero_line": "#2c5a48",
}

MIDNA_DARK_SIDEBAR = {
    "bg": "#121824",
    "fg": "#dce8f5",
    "muted": "#8da4be",
    "hover_bg": "#1b2538",
    "active_bg": "#233552",
    "accent": "#64b5f6",
    "action_bg": "#172030",
    "action_fg": "#90caf9",
    "brand_fg": "#eef5fc",
}

# Each state is told by its shape and its word too, never by colour alone.
STATE_COLORS = {
    "done": "#6b7368",
    "available": "#2f7a55",
    "partial": "#86691a",
    "blocked": "#a3562e",
    "unknown": "#4d6c8c",
}
STATE_MARKS = {
    "done": "✓",
    "available": "●",
    "partial": "◐",
    "blocked": "◆",
    "unknown": "?",
}

NAV_ICONS = {
    "home": chr(0xE80F),
    "parties": chr(0xE8F1),
    "newseed": chr(0xE710),
    "setup": chr(0xE713),
    "tracker": chr(0xE707),
    "multiworld": chr(0xE774),
    "spoiler": chr(0xE890),
    "help": chr(0xE897),
}


def grouped_hash(value: str, group: int = 4) -> str:
    """Format a seed hash or ID in readable groups (e.g. ABCD 1234 EF56)."""
    raw = str(value or "").strip()
    if not raw or " " in raw or len(raw) <= group:
        return raw
    return " ".join(raw[i : i + group] for i in range(0, len(raw), group))


def register_theme_assets() -> None:
    asset_dir = str(Path(__file__).resolve().parent)
    if asset_dir not in QDir.searchPaths("guiqt"):
        QDir.addSearchPath("guiqt", asset_dir)


def _q(value: str) -> str:
    return chr(34) + value + chr(34)


def pick_font_family(*candidates: str) -> str:
    available = set(QFontDatabase.families())
    for name in candidates:
        if name in available:
            return name
    return QFont().defaultFamily()


class FontsQt:
    def __init__(self) -> None:
        register_theme_assets()
        self.ui = pick_font_family("Segoe UI", "Noto Sans", "DejaVu Sans", "Helvetica")
        self.strong = pick_font_family("Segoe UI Semibold", self.ui)
        self.display = pick_font_family("Georgia", "Cambria", "DejaVu Serif", "Times New Roman", self.ui)
        self.mono = pick_font_family("Cascadia Mono", "Consolas", "DejaVu Sans Mono", "Courier New")
        available = set(QFontDatabase.families())
        self.icons = next((n for n in ("Segoe Fluent Icons", "Segoe MDL2 Assets") if n in available), "")
        self.has_icons = bool(self.icons)

    def make(self, family: str, point_size: int, bold: bool = False) -> QFont:
        font = QFont(family, point_size)
        font.setBold(bold)
        return font


class WheelGuardFilter(QObject):
    """Mouse wheel scrolls the page, never a closed combobox, spinbox, or scroll-area slider under the pointer."""

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._forwarding: bool = False

    @staticmethod
    def _enclosing_scroll_area(widget: Optional[QWidget]) -> Optional[QAbstractScrollArea]:
        cur = widget.parentWidget() if isinstance(widget, QWidget) else None
        while cur is not None:
            if isinstance(cur, QAbstractScrollArea):
                return cur
            cur = cur.parentWidget()
        return None

    def _forward_to_scroll_area(self, widget: Optional[QWidget], event: QWheelEvent) -> None:
        scroll = self._enclosing_scroll_area(widget)
        vp = scroll.viewport() if scroll is not None else None
        if vp is not None:
            self._forwarding = True
            try:
                gpos = event.globalPosition()
                lpos = QPointF(vp.mapFromGlobal(gpos.toPoint()))
                fwd = QWheelEvent(
                    lpos,
                    gpos,
                    event.pixelDelta(),
                    event.angleDelta(),
                    event.buttons(),
                    event.modifiers(),
                    event.phase(),
                    event.isInverted(),
                    event.source(),
                )
                QApplication.sendEvent(vp, fwd)
            finally:
                self._forwarding = False
        else:
            event.ignore()

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        if event.type() != QEvent.Type.Wheel or self._forwarding or not isinstance(event, QWheelEvent):
            return False
        combo: Optional[QComboBox] = None
        if isinstance(obj, QComboBox):
            combo = obj
        elif isinstance(obj, QWidget) and isinstance(obj.parentWidget(), QComboBox):
            combo = obj.parentWidget()
        if combo is not None:
            view = combo.view()
            if view is not None and view.isVisible():
                return False
            self._forward_to_scroll_area(combo, event)
            return True
        if isinstance(obj, QAbstractSpinBox):
            self._forward_to_scroll_area(obj, event)
            return True
        if isinstance(obj, QSlider) and self._enclosing_scroll_area(obj) is not None:
            self._forward_to_scroll_area(obj, event)
            return True
        return False


def install_wheel_guard(target: Optional[QObject] = None) -> WheelGuardFilter:
    host = QApplication.instance() or target
    if host is not None:
        existing = getattr(host, "_ootr_wheel_guard", None)
        if isinstance(existing, WheelGuardFilter):
            return existing
    flt = WheelGuardFilter(host)
    if host is not None:
        host.installEventFilter(flt)
        host._ootr_wheel_guard = flt  # type: ignore[attr-defined]
    return flt


class Notice(QFrame):
    """Inline banner inside a page: kind is error | warn | info, with optional actions."""

    MARKS = {"error": "✕", "warn": "!", "info": "i"}

    def __init__(
        self,
        kind: str,
        title: str,
        text: str = "",
        actions: Sequence[Tuple[str, Callable[[], None]]] = (),
        on_close: Optional[Callable[[], None]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.kind = kind if kind in self.MARKS else "info"
        palette = {
            "error": (COLORS["red_soft"], COLORS["red"], COLORS["red"]),
            "warn": (COLORS["amber_soft"], COLORS["amber_text"], COLORS["amber"]),
            "info": (COLORS["green_soft"], COLORS["green_dark"], COLORS["green"]),
        }[self.kind]
        bg, fg, border = palette
        self.setObjectName("InlineNotice")
        self.setStyleSheet(
            f"QFrame#InlineNotice {{ background-color: {bg}; border: 1px solid {border}; border-radius: 8px; }}"
        )

        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 10, 10, 10)
        lay.setSpacing(10)

        mark = QLabel(self.MARKS[self.kind], self)
        mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        mark.setFixedWidth(18)
        mark.setStyleSheet(f"color: {fg}; font-weight: 700; font-size: 11pt; background: transparent;")
        lay.addWidget(mark, 0, Qt.AlignmentFlag.AlignTop)

        body = QVBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(3)

        title_lbl = QLabel(title, self)
        title_lbl.setWordWrap(True)
        title_lbl.setStyleSheet(f"color: {fg}; font-weight: 600; font-size: 10pt; background: transparent;")
        body.addWidget(title_lbl)

        if text:
            body_lbl = QLabel(text, self)
            body_lbl.setWordWrap(True)
            body_lbl.setStyleSheet(f"color: {COLORS['text']}; font-size: 9.5pt; background: transparent;")
            body.addWidget(body_lbl)

        if actions:
            act_row = QHBoxLayout()
            act_row.setContentsMargins(0, 4, 0, 0)
            act_row.setSpacing(14)
            for label, cmd in actions:
                btn = QPushButton(label, self)
                btn.setCursor(Qt.CursorShape.PointingHandCursor)
                btn.setFlat(True)
                btn.setStyleSheet(
                    f"QPushButton {{ background: transparent; border: none; color: {fg}; font-weight: 700; padding: 2px 0px; text-align: left; }}"
                    f"QPushButton:hover {{ text-decoration: underline; }}"
                )
                btn.clicked.connect(cmd)
                act_row.addWidget(btn)
            act_row.addStretch(1)
            body.addLayout(act_row)

        lay.addLayout(body, 1)

        close_btn = QPushButton("×", self)
        close_btn.setFixedSize(22, 22)
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.setFlat(True)
        close_btn.setStyleSheet(
            f"QPushButton {{ background: transparent; border: none; color: {fg}; font-size: 12pt; font-weight: 700; }}"
            f"QPushButton:hover {{ color: {COLORS['text']}; }}"
        )
        close_btn.clicked.connect(on_close if on_close is not None else self.deleteLater)
        lay.addWidget(close_btn, 0, Qt.AlignmentFlag.AlignTop)


class Toast(QFrame):
    """Short floating message at bottom-right of the main window, auto-closed after delay."""

    def __init__(self, parent: QWidget, fonts: FontsQt) -> None:
        super().__init__(parent)
        self._fonts = fonts
        self._action_cb: Optional[Callable[[], None]] = None
        self.setObjectName("FloatingToast")
        self.setStyleSheet(
            f"QFrame#FloatingToast {{ background-color: {COLORS['sidebar']}; border: 1px solid {COLORS['hero_line']}; border-radius: 8px; }}"
        )
        lay = QHBoxLayout(self)
        lay.setContentsMargins(16, 11, 12, 11)
        lay.setSpacing(12)

        self._lbl = QLabel("", self)
        self._lbl.setWordWrap(True)
        self._lbl.setMaximumWidth(440)
        self._lbl.setStyleSheet("color: #f4eedc; font-size: 10pt; background: transparent;")
        lay.addWidget(self._lbl)

        self._act_btn = QPushButton("", self)
        self._act_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._act_btn.setFlat(True)
        self._act_btn.setStyleSheet(
            f"QPushButton {{ background: transparent; border: none; color: {COLORS['gold']}; font-weight: 700; padding: 2px 4px; }}"
            f"QPushButton:hover {{ color: {COLORS['gold_hover']}; text-decoration: underline; }}"
        )
        self._act_btn.clicked.connect(self._trigger_action)
        self._act_btn.hide()
        lay.addWidget(self._act_btn)

        close_btn = QPushButton("×", self)
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.setFlat(True)
        close_btn.setStyleSheet(
            f"QPushButton {{ background: transparent; border: none; color: {COLORS['sidebar_text']}; font-weight: 700; font-size: 11pt; padding: 0px 4px; }}"
            f"QPushButton:hover {{ color: #ffffff; }}"
        )
        close_btn.clicked.connect(self.hide_toast)
        lay.addWidget(close_btn)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide_toast)
        self.hide()

    def _trigger_action(self) -> None:
        cb = self._action_cb
        self.hide_toast()
        if cb is not None:
            cb()

    def show_message(
        self,
        text: str,
        action: Optional[Tuple[str, Callable[[], None]]] = None,
        delay: int = 6000,
    ) -> None:
        self._timer.stop()
        self._lbl.setText(str(text))
        if action:
            label, cb = action
            self._action_cb = cb
            self._act_btn.setText(label)
            self._act_btn.show()
        else:
            self._action_cb = None
            self._act_btn.hide()
        self.adjustSize()
        self.reposition()
        self.show()
        self.raise_()
        if delay > 0:
            self._timer.start(delay)

    def reposition(self) -> None:
        parent = self.parentWidget()
        if parent is None:
            return
        self.adjustSize()
        x = max(16, parent.width() - self.width() - 24)
        y = max(16, parent.height() - self.height() - 20)
        self.move(x, y)

    def hide_toast(self) -> None:
        self._timer.stop()
        self.hide()


class Segmented(QFrame):
    """Row of mutually exclusive view switches matching v0.8.5 tracker/page tabs."""

    def __init__(
        self,
        choices: Sequence[Tuple[str, str]],
        command: Callable[[str], None],
        value: Optional[str] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._command = command
        self._buttons: dict[str, QPushButton] = {}
        self._current: Optional[str] = None
        self.setObjectName("SegmentedBar")
        self.setStyleSheet("QFrame#SegmentedBar { background: transparent; border: none; }")

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)

        for key, text in choices:
            btn = QPushButton(text, self)
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setObjectName("SegmentTab")
            btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            btn.clicked.connect(lambda _checked=False, k=key: self._on_click(k))
            lay.addWidget(btn)
            self._buttons[key] = btn

        if choices:
            self.set_value(value or choices[0][0])

    def _on_click(self, key: str) -> None:
        self.set_value(key)
        self._command(key)

    def set_value(self, key: str) -> None:
        self._current = key
        for k, btn in self._buttons.items():
            active = k == key
            btn.setChecked(active)
            btn.setProperty("active", active)
            btn.style().unpolish(btn)
            btn.style().polish(btn)

    def set_choice_visible(self, key: str, visible: bool) -> None:
        btn = self._buttons.get(key)
        if btn is not None:
            btn.setVisible(bool(visible))

    def set_choice_text(self, key: str, text: str) -> None:
        btn = self._buttons.get(key)
        if btn is not None:
            btn.setText(text)


def build_shell_stylesheet(fonts: FontsQt) -> str:
    register_theme_assets()
    c = COLORS
    ui = _q(fonts.ui)
    strong = _q(fonts.strong)
    display = _q(fonts.display)
    rules = [
        "QWidget#ShellContent { background-color: " + c["page"] + "; color: " + c["text"] + "; font-family: " + ui + "; font-size: 10pt; }",
        "QScrollArea#PageScroll, QWidget#PageScrollBody { background: transparent; border: none; }",
        "QLabel { color: " + c["text"] + "; background: transparent; }",
        "QLabel#PageTitle { font-family: " + display + "; font-size: 22pt; font-weight: 700; color: " + c["text"] + "; }",
        "QLabel#PageSubtitle { font-family: " + ui + "; font-size: 10pt; color: " + c["muted"] + "; }",
        "QLabel#SeedChip { font-family: " + strong + "; font-size: 9pt; color: " + c["green"] + "; background-color: " + c["green_soft"] + "; border: 1px solid " + c["line"] + "; border-radius: 12px; padding: 4px 12px; }",
        "QFrame#HeroCard { background-color: " + c["sidebar"] + "; border: 1px solid " + c["hero_line"] + "; border-radius: 12px; }",
        "QLabel#HeroField { font-family: " + strong + "; font-size: 8.5pt; font-weight: 600; color: " + c["sidebar_text"] + "; letter-spacing: 0.5px; }",
        "QLabel#HeroTitle { font-family: " + display + "; font-size: 19pt; font-weight: 700; color: #f4eedc; }",
        "QLabel#HeroProgress { font-family: " + strong + "; font-size: 10pt; font-weight: 600; color: #f4eedc; }",
        "QLabel#HeroMuted { font-family: " + ui + "; font-size: 10pt; color: " + c["sidebar_text"] + "; }",
        "QProgressBar { background-color: " + c["track_off"] + "; border: none; border-radius: 4px; min-height: 7px; max-height: 7px; }",
        "QProgressBar::chunk { background-color: " + c["gold"] + "; border-radius: 4px; }",
        "QProgressBar#HeroBar { background-color: " + c["hero_line"] + "; border: none; border-radius: 4px; min-height: 8px; max-height: 8px; }",
        "QProgressBar#HeroBar::chunk { background-color: " + c["gold"] + "; border-radius: 4px; }",
        "QPushButton#HeroSecondary { background-color: " + c["sidebar_hover"] + "; color: #f4eedc; font-family: " + strong + "; font-weight: 600; border: 1px solid " + c["hero_line"] + "; border-radius: 8px; padding: 8px 16px; }",
        "QPushButton#HeroSecondary:hover { background-color: " + c["sidebar_active"] + "; }",
        "QFrame#Card { background-color: " + c["surface"] + "; border: 1px solid " + c["line"] + "; border-radius: 10px; }",
        "QLabel#CardHeading { font-family: " + strong + "; font-size: 12pt; font-weight: 600; color: " + c["text"] + "; }",
        "QLabel#FieldLabel { font-family: " + strong + "; font-size: 8.5pt; font-weight: 600; color: " + c["muted"] + "; letter-spacing: 0.4px; }",
        "QLabel#ValueLabel { font-family: " + strong + "; font-size: 10pt; font-weight: 600; color: " + c["text"] + "; }",
        "QLabel#MutedLabel { color: " + c["muted"] + "; }",
        "QLabel#SmallLabel { color: " + c["muted"] + "; font-size: 9pt; }",
        "QLabel#StatusLabel { color: " + c["muted"] + "; font-size: 9pt; }",
        "QLabel#ChangedBadge { font-family: " + strong + "; font-size: 8pt; font-weight: 600; color: " + c["amber_text"] + "; background-color: " + c["amber_soft"] + "; border: 1px solid " + c["amber"] + "; border-radius: 8px; padding: 1px 7px; }",
        "QFrame#RuleLine { background-color: " + c["line"] + "; max-height: 1px; min-height: 1px; border: none; }",
        "QLineEdit, QSpinBox, QComboBox { background-color: " + c["field"] + "; color: " + c["text"] + "; border: 1px solid " + c["line_strong"] + "; border-radius: 6px; padding: 6px 10px; selection-background-color: " + c["green"] + "; selection-color: #ffffff; }",
        "QLineEdit:focus, QSpinBox:focus, QComboBox:focus { border: 1px solid " + c["green"] + "; background-color: " + c["surface"] + "; }",
        "QComboBox::drop-down { border: none; width: 24px; }",
        "QComboBox::down-arrow { image: url(guiqt:chevron_down.svg); width: 14px; height: 14px; }",
        "QComboBox QAbstractItemView { background-color: " + c["surface"] + "; color: " + c["text"] + "; border: 1px solid " + c["line_strong"] + "; selection-background-color: " + c["green_soft"] + "; selection-color: " + c["text"] + "; }",
        "QCheckBox, QRadioButton { color: " + c["text"] + "; spacing: 9px; background: transparent; padding: 2px 0px; }",
        "QCheckBox#RightCheckBox { spacing: 0px; padding: 2px 0px; margin: 0px; }",
        "QCheckBox::indicator { width: 18px; height: 18px; border-radius: 5px; background-color: " + c["field"] + "; border: 2px solid " + c["border_control"] + "; }",
        "QCheckBox#RightCheckBox::indicator { width: 20px; height: 20px; border-radius: 5px; }",
        "QCheckBox::indicator:hover { background-color: " + c["field_hover"] + "; border: 2px solid " + c["green"] + "; }",
        "QCheckBox::indicator:checked { background-color: " + c["green"] + "; border: 2px solid " + c["green_dark"] + "; image: url(guiqt:check_mark.svg); }",
        "QCheckBox::indicator:checked:hover { background-color: " + c["green_dark"] + "; border: 2px solid " + c["sidebar"] + "; }",
        "QCheckBox::indicator:disabled { background-color: " + c["line"] + "; border: 2px solid " + c["line_strong"] + "; }",
        "QRadioButton::indicator { width: 18px; height: 18px; border-radius: 9px; background-color: " + c["field"] + "; border: 2px solid " + c["border_control"] + "; }",
        "QRadioButton::indicator:hover { background-color: " + c["field_hover"] + "; border: 2px solid " + c["green"] + "; }",
        "QRadioButton::indicator:checked { background-color: " + c["green"] + "; border: 2px solid " + c["green_dark"] + "; image: url(guiqt:radio_dot.svg); }",
        "QScrollBar:vertical { background: transparent; width: 10px; margin: 2px 0px; }",
        "QScrollBar::handle:vertical { background: " + c["line_strong"] + "; border-radius: 5px; min-height: 28px; }",
        "QScrollBar::handle:vertical:hover { background: " + c["border_control"] + "; }",
        "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; }",
        "QScrollBar:horizontal { background: transparent; height: 10px; margin: 0px 2px; }",
        "QScrollBar::handle:horizontal { background: " + c["line_strong"] + "; border-radius: 5px; min-width: 28px; }",
        "QScrollBar::handle:horizontal:hover { background: " + c["border_control"] + "; }",
        "QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0px; }",
        "QPushButton#GoldButton { background-color: " + c["gold"] + "; color: " + c["gold_text"] + "; font-family: " + strong + "; font-weight: 600; border: none; border-radius: 8px; padding: 8px 20px; }",
        "QPushButton#GoldButton:hover { background-color: " + c["gold_hover"] + "; }",
        "QPushButton#GoldButton:pressed { background-color: " + c["gold_pressed"] + "; }",
        "QPushButton#GoldButton:disabled { background-color: " + c["track_off"] + "; color: " + c["muted"] + "; }",
        "QPushButton#SecondaryButton { background-color: " + c["field"] + "; color: " + c["text"] + "; border: 1px solid " + c["line_strong"] + "; border-radius: 8px; padding: 7px 14px; }",
        "QPushButton#SecondaryButton:hover { background-color: " + c["field_hover"] + "; }",
        "QPushButton#SecondaryButton:disabled { color: " + c["faint"] + "; border-color: " + c["line"] + "; }",
        "QPushButton#LinkButton { background: transparent; border: none; color: " + c["blue"] + "; font-family: " + strong + "; font-weight: 600; padding: 2px 4px; text-align: left; }",
        "QPushButton#LinkButton:hover { color: " + c["green"] + "; text-decoration: underline; }",
        "QPushButton#SegmentTab { background-color: " + c["field"] + "; color: " + c["muted"] + "; border: 1px solid " + c["line"] + "; border-radius: 7px; padding: 5px 12px; font-family: " + strong + "; font-weight: 600; }",
        "QPushButton#SegmentTab:hover { background-color: " + c["field_hover"] + "; color: " + c["text"] + "; }",
        "QPushButton#SegmentTab[active=true] { background-color: " + c["sidebar"] + "; color: #f4eedc; border: 1px solid " + c["sidebar"] + "; }",
        "QTreeWidget { background-color: " + c["surface"] + "; color: " + c["text"] + "; border: 1px solid " + c["line"] + "; border-radius: 6px; alternate-background-color: " + c["field"] + "; outline: none; }",
        "QTreeWidget::item { padding: 4px 6px; }",
        "QTreeWidget::item:selected { background-color: " + c["green_soft"] + "; color: " + c["text"] + "; }",
        "QHeaderView::section { background-color: " + c["field"] + "; color: " + c["muted"] + "; font-family: " + strong + "; font-size: 8.5pt; font-weight: 600; border: none; border-bottom: 1px solid " + c["line"] + "; padding: 6px 8px; }",
        "QTabWidget::pane { border: 1px solid " + c["line"] + "; background: " + c["surface"] + "; border-radius: 8px; }",
        "QTabBar::tab { background: " + c["field"] + "; color: " + c["muted"] + "; border: 1px solid " + c["line"] + "; border-bottom: none; border-top-left-radius: 6px; border-top-right-radius: 6px; padding: 7px 14px; margin-right: 3px; }",
        "QTabBar::tab:selected { background: " + c["surface"] + "; color: " + c["text"] + "; font-weight: 600; }",
        "QPlainTextEdit { background-color: " + c["field"] + "; color: " + c["text"] + "; border: 1px solid " + c["line"] + "; border-radius: 6px; padding: 8px; }",
        "QComboBox { combobox-popup: 0; }",
        "QComboBoxPrivateContainer { background-color: " + c["surface"] + "; border: 1px solid " + c["line_strong"] + "; padding: 0px; margin: 0px; }",
        "QComboBox QAbstractItemView { background-color: " + c["surface"] + "; color: " + c["text"] + "; border: none; outline: none; selection-background-color: " + c["green"] + "; selection-color: #ffffff; padding: 2px 0px; }",
        "QComboBox QAbstractItemView::item { padding: 5px 10px; min-height: 22px; }",
        "QMessageBox, QInputDialog { background-color: " + c["page"] + "; color: " + c["text"] + "; }",
        "QMessageBox QLabel, QInputDialog QLabel { color: " + c["text"] + "; background: transparent; }",
        "QMessageBox QPushButton, QInputDialog QPushButton { background-color: " + c["field"] + "; color: " + c["text"] + "; border: 1px solid " + c["line_strong"] + "; border-radius: 7px; padding: 6px 16px; min-width: 72px; }",
        "QMessageBox QPushButton:hover, QInputDialog QPushButton:hover { background-color: " + c["field_hover"] + "; }",
        "QMessageBox QPushButton:default, QInputDialog QPushButton:default { background-color: " + c["gold"] + "; color: " + c["gold_text"] + "; border: none; font-weight: 600; }",
    ]
    return chr(10).join(rules)
