# Categorized Starting Items pop-out dialog for start_inventory_from_pool.
from typing import Dict, List, Optional, Tuple

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from oot_rando.gui_qt.theme_qt import COLORS, FontsQt, build_shell_stylesheet
from oot_rando.logic import rando_options

DISPLAY_LABELS: Dict[str, str] = {
    "Stone of Agony": "Echo Gem",
    "Lens of Truth": "Goggles of Truth",
}

ITEM_CATEGORIES: List[Tuple[str, List[Tuple[str, object]]]] = [
    ("Weapons & Gear", [
        ("Kokiri Sword", 1),
        ("Biggoron Sword", 1),
        ("Deku Shield", 1),
        ("Hylian Shield", 1),
        ("Mirror Shield", 1),
        ("Goron Tunic", 1),
        ("Zora Tunic", 1),
        ("Iron Boots", 1),
        ("Hover Boots", 1),
        ("Double Defense", 1),
        ("Stone of Agony", 1),
        ("Zeldas Letter", 1),
    ]),
    ("Items & Magic", [
        ("__HEADER__", "Progressive & Stackable"),
        ("Slingshot", 3),
        ("Bow", 3),
        ("Bomb Bag", 3),
        ("Bombchus (10)", 5),
        ("Progressive Hookshot", 2),
        ("Ocarina", 2),
        ("Magic Meter", 2),
        ("__HEADER__", "Equipment"),
        ("Boomerang", 1),
        ("Megaton Hammer", 1),
        ("Lens of Truth", 1),
        ("__HEADER__", "Magic & Arrows"),
        ("Fire Arrows", 1),
        ("Ice Arrows", 1),
        ("Light Arrows", 1),
        ("Dins Fire", 1),
        ("Farores Wind", 1),
        ("Nayrus Love", 1),
    ]),
    ("Upgrades & Bottles", [
        ("__HEADER__", "Capacity & Upgrades"),
        ("Progressive Strength Upgrade", 3),
        ("Progressive Scale", 2),
        ("Progressive Wallet", 2),
        ("Deku Nut Capacity", 2),
        ("Deku Stick Capacity", 2),
        ("__HEADER__", "Bottles"),
        ("Bottle", 5),
        ("__HEADER__", "Hearts & Tokens"),
        ("Heart Container", 8),
        ("Piece of Heart", 36),
        ("Gold Skulltula Token", 100),
    ]),
    ("Stones & Medallions", [
        ("__HEADER__", "Spiritual Stones"),
        ("Kokiri Emerald", 1),
        ("Goron Ruby", 1),
        ("Zora Sapphire", 1),
        ("__HEADER__", "Medallions"),
        ("Light Medallion", 1),
        ("Forest Medallion", 1),
        ("Fire Medallion", 1),
        ("Water Medallion", 1),
        ("Spirit Medallion", 1),
        ("Shadow Medallion", 1),
    ]),
    ("Songs", [
        ("__HEADER__", "Standard Songs"),
        ("Zeldas Lullaby", 1),
        ("Eponas Song", 1),
        ("Sarias Song", 1),
        ("Suns Song", 1),
        ("Song of Time", 1),
        ("Song of Storms", 1),
        ("__HEADER__", "Warp Songs"),
        ("Minuet of Forest", 1),
        ("Bolero of Fire", 1),
        ("Serenade of Water", 1),
        ("Requiem of Spirit", 1),
        ("Nocturne of Shadow", 1),
        ("Prelude of Light", 1),
    ]),
]


class _CountStepper(QFrame):
    valueChanged = Signal(int)

    def __init__(self, max_val: int, initial: int = 0, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._max = max(1, int(max_val))
        self._val = max(0, min(int(initial), self._max))
        self.setFixedSize(92, 28)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        self.minus_btn = QPushButton("−", self)
        self.minus_btn.setFixedSize(26, 26)
        self.minus_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.minus_btn.clicked.connect(self._dec)

        self.val_lbl = QLabel(self)
        self.val_lbl.setFixedSize(38, 26)
        self.val_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.plus_btn = QPushButton("+", self)
        self.plus_btn.setFixedSize(26, 26)
        self.plus_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.plus_btn.clicked.connect(self._inc)

        lay.addWidget(self.minus_btn)
        lay.addWidget(self.val_lbl)
        lay.addWidget(self.plus_btn)
        self._sync_ui()

    def value(self) -> int:
        return self._val

    def setValue(self, val: int) -> None:
        clamped = max(0, min(int(val), self._max))
        if clamped == self._val:
            return
        self._val = clamped
        self._sync_ui()
        self.valueChanged.emit(self._val)

    def _dec(self) -> None:
        self.setValue(self._val - 1)

    def _inc(self) -> None:
        self.setValue(self._val + 1)

    def _sync_ui(self) -> None:
        active = self._val > 0
        border = COLORS["green"] if active else COLORS["line_strong"]
        bg = COLORS["green_soft"] if active else COLORS["field"]
        fg = COLORS["text"] if active else COLORS["muted"]
        self.setStyleSheet(
            "QFrame { background-color: " + bg + "; border: 1px solid " + border + "; border-radius: 6px; }"
        )
        btn_style = (
            "QPushButton { background: transparent; border: none; font-weight: 700; font-size: 11pt; color: " + COLORS["text"] + "; padding: 0px; }"
            "QPushButton:hover { background-color: " + COLORS["field_hover"] + "; }"
            "QPushButton:disabled { color: " + COLORS["line_strong"] + "; }"
        )
        self.minus_btn.setStyleSheet(btn_style)
        self.plus_btn.setStyleSheet(btn_style)
        self.val_lbl.setStyleSheet(
            "border-left: 1px solid " + COLORS["line"] + "; border-right: 1px solid " + COLORS["line"] + "; "
            "border-top: none; border-bottom: none; border-radius: 0px; "
            "font-size: 9.5pt; font-weight: " + ("700" if active else "500") + "; color: " + fg + ";"
        )
        self.val_lbl.setText(str(self._val))
        self.minus_btn.setEnabled(self._val > 0)
        self.plus_btn.setEnabled(self._val < self._max)


class StartingItemsDialog(QDialog):
    def __init__(self, initial: Optional[Dict[str, int]] = None, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Starting Inventory")
        self.resize(760, 580)
        self.setMinimumSize(640, 480)
        self.setObjectName("ShellContent")

        fonts = FontsQt()
        extra_qss = (
            "QTabWidget::pane { border: 1px solid " + COLORS["line"] + "; background: " + COLORS["surface"] + "; border-radius: 8px; }"
            "QTabBar::tab { background: " + COLORS["field"] + "; color: " + COLORS["muted"] + "; border: 1px solid " + COLORS["line"] + "; "
            "border-bottom: none; border-top-left-radius: 6px; border-top-right-radius: 6px; padding: 7px 14px; margin-right: 3px; }"
            "QTabBar::tab:selected { background: " + COLORS["surface"] + "; color: " + COLORS["text"] + "; font-weight: 600; }"
        )
        self.setStyleSheet(build_shell_stylesheet(fonts) + chr(10) + extra_qss)

        self._initial: Dict[str, int] = dict(initial or {})
        self._controls: Dict[str, Tuple[str, QWidget, QWidget, str]] = {}
        self._section_headers: List[QLabel] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 16)
        root.setSpacing(12)

        hdr = QLabel("Choose starting items", self)
        hdr.setObjectName("CardHeading")
        root.addWidget(hdr)

        sub = QLabel(
            "Selected items are held from the start and removed from the item pool. "
            "Progressive and stackable items use a count stepper.",
            self,
        )
        sub.setObjectName("MutedLabel")
        sub.setWordWrap(True)
        root.addWidget(sub)

        search_row = QHBoxLayout()
        self.search_edit = QLineEdit(self)
        self.search_edit.setPlaceholderText("Filter items by name…")
        self.search_edit.textChanged.connect(self._apply_filter)
        search_row.addWidget(self.search_edit, 1)

        clear_btn = QPushButton("Clear all", self)
        clear_btn.setObjectName("SecondaryButton")
        clear_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        clear_btn.clicked.connect(self._clear_all)
        search_row.addWidget(clear_btn)
        root.addLayout(search_row)

        self.tabs = QTabWidget(self)
        root.addWidget(self.tabs, 1)

        allowed = set(rando_options.STARTABLE_ITEMS)
        for cat_name, entries in ITEM_CATEGORIES:
            scroll = QScrollArea(self.tabs)
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.Shape.NoFrame)
            page = QWidget(scroll)
            page.setStyleSheet("background: " + COLORS["surface"] + ";")
            grid = QGridLayout(page)
            grid.setContentsMargins(18, 14, 18, 14)
            grid.setHorizontalSpacing(22)
            grid.setVerticalSpacing(6)
            grid.setColumnStretch(0, 1)
            grid.setColumnStretch(1, 1)

            row_i = 0
            col_i = 0
            for item_name, max_cnt in entries:
                if item_name == "__HEADER__":
                    if col_i != 0:
                        col_i = 0
                        row_i += 1
                    sec = QLabel(str(max_cnt).upper(), page)
                    sec.setObjectName("FieldLabel")
                    sec.setStyleSheet(
                        "padding-top: " + ("10px" if row_i > 0 else "2px") + "; padding-bottom: 4px; "
                        "border-bottom: 1px solid " + COLORS["line"] + "; color: " + COLORS["muted"] + ";"
                    )
                    grid.addWidget(sec, row_i, 0, 1, 2)
                    self._section_headers.append(sec)
                    row_i += 1
                    continue

                if item_name not in allowed:
                    continue
                display_name = DISPLAY_LABELS.get(item_name, item_name)
                val = int(self._initial.get(item_name, 0))
                cell = QWidget(page)
                c_lay = QHBoxLayout(cell)
                c_lay.setContentsMargins(2, 3, 2, 3)
                c_lay.setSpacing(10)
                max_n = int(max_cnt)
                if max_n <= 1:
                    cb = QCheckBox(display_name, cell)
                    cb.setChecked(val > 0)
                    cb.toggled.connect(self._update_summary)
                    c_lay.addWidget(cb, 1)
                    self._controls[item_name] = ("bool", cb, cell, display_name)
                else:
                    lbl = QLabel(display_name, cell)
                    stepper = _CountStepper(min(max_n, rando_options.MAX_START_COUNT), val, cell)
                    stepper.valueChanged.connect(self._update_summary)
                    c_lay.addWidget(lbl, 1)
                    c_lay.addWidget(stepper)
                    self._controls[item_name] = ("int", stepper, cell, display_name)

                grid.addWidget(cell, row_i, col_i)
                col_i += 1
                if col_i >= 2:
                    col_i = 0
                    row_i += 1

            grid.setRowStretch(row_i + 1, 1)
            scroll.setWidget(page)
            self.tabs.addTab(scroll, cat_name.replace("&", "&&"))

        self.summary_lbl = QLabel("", self)
        self.summary_lbl.setObjectName("SmallLabel")
        self.summary_lbl.setWordWrap(True)
        root.addWidget(self.summary_lbl)

        btns = QHBoxLayout()
        btns.addStretch(1)
        cancel_btn = QPushButton("Cancel", self)
        cancel_btn.setObjectName("SecondaryButton")
        cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel_btn.clicked.connect(self.reject)
        btns.addWidget(cancel_btn)

        ok_btn = QPushButton("Apply starting items", self)
        ok_btn.setObjectName("GoldButton")
        ok_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        ok_btn.clicked.connect(self.accept)
        btns.addWidget(ok_btn)
        root.addLayout(btns)

        self._update_summary()

    def _apply_filter(self, text: str) -> None:
        q = text.strip().casefold()
        for sec in self._section_headers:
            sec.setVisible(not q)
        for item_name, (_kind, _ctrl, cell, display_name) in self._controls.items():
            matched = not q or q in item_name.casefold() or q in display_name.casefold()
            cell.setVisible(matched)

    def _clear_all(self) -> None:
        for _item_name, (kind, ctrl, _cell, _disp) in self._controls.items():
            if kind == "bool":
                ctrl.setChecked(False)
            else:
                ctrl.setValue(0)
        self._update_summary()

    def selected_items(self) -> Dict[str, int]:
        out: Dict[str, int] = {}
        for item_name, (kind, ctrl, _cell, _disp) in self._controls.items():
            if kind == "bool":
                if ctrl.isChecked():
                    out[item_name] = 1
            else:
                v = int(ctrl.value())
                if v > 0:
                    out[item_name] = v
        return dict(sorted(out.items()))

    def _update_summary(self) -> None:
        items = self.selected_items()
        if not items:
            self.summary_lbl.setText("Selected: None")
        else:
            shown = {DISPLAY_LABELS.get(k, k): v for k, v in items.items()}
            self.summary_lbl.setText("Selected (" + str(len(items)) + "): " + rando_options.format_items(shown))
