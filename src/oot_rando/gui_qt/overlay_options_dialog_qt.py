"""Pop-out dialog for configuring in-game live HUD overlay elements and appearance."""

from typing import Dict, List, Optional, Tuple

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from oot_rando.gui_qt.state import QtAppState
from oot_rando.gui_qt.theme_qt import COLORS, FontsQt, build_shell_stylesheet
from oot_rando.patching.item_toasts import (
    DEFAULT_TOAST_DURATION,
    TOAST_DURATION_LABELS,
    TOAST_PLACEMENT_LABELS,
    normalize_toast_duration,
    normalize_toast_placement,
)

OVERLAY_CATEGORIES: List[Tuple[str, List[Tuple[str, str, str]]]] = [
    (
        "Tracker Rows",
        [
            ("rewards", "Dungeon Rewards (Stones & Medallions)", "Spiritual Stones and Medallions row below base inventory"),
            ("songs", "Songs", "Child and Adult warp songs row"),
            ("keys", "Dungeon Keys & Boss Keys", "Per-dungeon small key counts and boss key icons"),
            ("souls", "Enemy / NPC Souls", "Soul counter row (shown in Soul Shuffle seeds)"),
        ],
    ),
    (
        "Counters & Progress",
        [
            ("rupees", "Rupees", "Live / saved Rupee count"),
            ("skulltulas", "Gold Skulltula Tokens", "Collected Gold Skulltula token counter"),
            ("hearts", "Total Hearts", "Maximum heart container count (3–20)"),
            ("heart_pieces", "Heart Pieces (x/4)", "Fractional Piece of Heart progress toward the next heart"),
            ("checks", "Check Progress (Done / Total)", "Completed checks out of total seed locations"),
        ],
    ),
]


class OverlayOptionsDialog(QDialog):
    """Searchable 2-column pop-out menu modeled after StartingItemsDialog for HUD overlay toggles."""

    def __init__(
        self,
        state: QtAppState,
        fonts: Optional[FontsQt] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.state = state
        self._fonts = fonts or FontsQt()
        self.setWindowTitle("In-Game Overlay Options")
        self.resize(660, 490)
        self.setMinimumSize(560, 400)
        self.setObjectName("ShellContent")
        self.setStyleSheet(build_shell_stylesheet(self._fonts))

        self._initial_sections: Dict[str, bool] = self.state.hud_sections_dict()
        self._initial_opacity: int = int(getattr(self.state, "hud_bg_opacity", 0) or 0)
        self._initial_in_game_toasts: bool = getattr(self.state, "in_game_toasts", True) is not False
        self._initial_toast_placement: str = normalize_toast_placement(getattr(self.state, "toast_placement", "top_right"))
        self._initial_toast_duration: float = normalize_toast_duration(
            getattr(self.state, "toast_duration", DEFAULT_TOAST_DURATION)
        )
        self._controls: Dict[str, Tuple[QCheckBox, QWidget, str]] = {}
        self._section_headers: List[QLabel] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 16)
        root.setSpacing(12)

        hdr = QLabel("Customize in-game overlay", self)
        hdr.setObjectName("CardHeading")
        root.addWidget(hdr)

        sub = QLabel(
            "Base inventory items (equipment, items, and magic) are always displayed. "
            "Toggle any extra tracker rows or counters below — changes preview live on the overlay.",
            self,
        )
        sub.setObjectName("MutedLabel")
        sub.setWordWrap(True)
        root.addWidget(sub)

        top_row = QHBoxLayout()
        top_row.setSpacing(8)
        self.search_edit = QLineEdit(self)
        self.search_edit.setPlaceholderText("Filter overlay elements…")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(self._apply_filter)
        top_row.addWidget(self.search_edit, 1)

        self.enable_all_btn = QPushButton("Enable all", self)
        self.enable_all_btn.setObjectName("SecondaryButton")
        self.enable_all_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.enable_all_btn.clicked.connect(lambda: self._set_all(True))
        top_row.addWidget(self.enable_all_btn)

        self.minimal_btn = QPushButton("Minimal (Inventory only)", self)
        self.minimal_btn.setObjectName("SecondaryButton")
        self.minimal_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.minimal_btn.clicked.connect(lambda: self._set_all(False))
        top_row.addWidget(self.minimal_btn)
        root.addLayout(top_row)

        frame = QFrame(self)
        frame.setStyleSheet(
            f"QFrame#OverlayOptsFrame {{ border: 1px solid {COLORS['line']}; "
            f"background: {COLORS['surface']}; border-radius: 8px; }}"
        )
        frame.setObjectName("OverlayOptsFrame")
        f_lay = QVBoxLayout(frame)
        f_lay.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea(frame)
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
        for cat_title, items in OVERLAY_CATEGORIES:
            sec = QLabel(cat_title.upper(), page)
            sec.setObjectName("FieldLabel")
            sec.setStyleSheet(
                "padding-top: " + ("10px" if row_i > 0 else "2px") + "; padding-bottom: 4px; "
                "border-bottom: 1px solid " + COLORS["line"] + "; color: " + COLORS["muted"] + ";"
            )
            grid.addWidget(sec, row_i, 0, 1, 2)
            self._section_headers.append(sec)
            row_i += 1

            col_i = 0
            for key, label, tooltip in items:
                cell = QWidget(page)
                c_lay = QHBoxLayout(cell)
                c_lay.setContentsMargins(2, 3, 2, 3)
                c_lay.setSpacing(10)
                cb = QCheckBox(label, cell)
                cb.setChecked(bool(self._initial_sections.get(key, True)))
                cb.setToolTip(tooltip)
                cb.setCursor(Qt.CursorShape.PointingHandCursor)
                cb.toggled.connect(lambda checked, k=key: self._on_key_toggled(k, checked))
                c_lay.addWidget(cb, 1)
                self._controls[key] = (cb, cell, label)
                grid.addWidget(cell, row_i, col_i)
                col_i += 1
                if col_i >= 2:
                    col_i = 0
                    row_i += 1
            if col_i != 0:
                row_i += 1

        app_sec = QLabel("APPEARANCE", page)
        app_sec.setObjectName("FieldLabel")
        app_sec.setStyleSheet(
            "padding-top: 10px; padding-bottom: 4px; "
            "border-bottom: 1px solid " + COLORS["line"] + "; color: " + COLORS["muted"] + ";"
        )
        grid.addWidget(app_sec, row_i, 0, 1, 2)
        self._section_headers.append(app_sec)
        row_i += 1

        self._opacity_cell = QWidget(page)
        op_lay = QHBoxLayout(self._opacity_cell)
        op_lay.setContentsMargins(2, 6, 2, 4)
        op_lay.setSpacing(12)
        op_title = QLabel("Overlay background opacity", self._opacity_cell)
        op_lay.addWidget(op_title)

        self.opacity_slider = QSlider(Qt.Orientation.Horizontal, self._opacity_cell)
        self.opacity_slider.setRange(0, 90)
        self.opacity_slider.setSingleStep(5)
        self.opacity_slider.setPageStep(10)
        self.opacity_slider.setValue(self._initial_opacity)
        self.opacity_slider.setCursor(Qt.CursorShape.PointingHandCursor)
        self.opacity_slider.setToolTip("0% = fully transparent floating icons; higher values draw a dark card behind the HUD")
        self.opacity_slider.valueChanged.connect(self._on_opacity_changed)
        op_lay.addWidget(self.opacity_slider, 1)

        self.opacity_val_lbl = QLabel(f"{self._initial_opacity}%", self._opacity_cell)
        self.opacity_val_lbl.setObjectName("SmallLabel")
        self.opacity_val_lbl.setFixedWidth(36)
        op_lay.addWidget(self.opacity_val_lbl)
        grid.addWidget(self._opacity_cell, row_i, 0, 1, 2)
        row_i += 1

        self._toasts_cell = QWidget(page)
        to_lay = QHBoxLayout(self._toasts_cell)
        to_lay.setContentsMargins(2, 4, 2, 4)
        to_lay.setSpacing(12)
        self.in_game_toasts_cb = QCheckBox(
            "In-game item toasts (non-blocking HUD notifications)",
            self._toasts_cell,
        )
        self.in_game_toasts_cb.setChecked(self._initial_in_game_toasts)
        self.in_game_toasts_cb.setCursor(Qt.CursorShape.PointingHandCursor)
        self.in_game_toasts_cb.setToolTip(
            "When enabled, shows non-blocking HUD item & Archipelago notifications and suppresses first-time heart/magic jar freezes"
        )
        self.in_game_toasts_cb.toggled.connect(self._on_in_game_toasts_toggled)
        to_lay.addWidget(self.in_game_toasts_cb, 1)
        to_lay.addWidget(QLabel("Placement", self._toasts_cell))
        self.toast_placement_combo = QComboBox(self._toasts_cell)
        for p_val, p_title in TOAST_PLACEMENT_LABELS:
            self.toast_placement_combo.addItem(p_title, p_val)
        tp_idx = self.toast_placement_combo.findData(self._initial_toast_placement)
        if tp_idx >= 0:
            self.toast_placement_combo.setCurrentIndex(tp_idx)
        self.toast_placement_combo.setEnabled(self._initial_in_game_toasts)
        self.toast_placement_combo.setToolTip("Screen position for Longshot 4.0.0 in-game item & AP toast notifications")
        self.toast_placement_combo.currentIndexChanged.connect(self._on_toast_placement_changed)
        to_lay.addWidget(self.toast_placement_combo)
        to_lay.addWidget(QLabel("Duration", self._toasts_cell))
        self.toast_duration_combo = QComboBox(self._toasts_cell)
        for d_val, d_title in TOAST_DURATION_LABELS:
            self.toast_duration_combo.addItem(d_title, d_val)
        td_idx = self.toast_duration_combo.findData(self._initial_toast_duration)
        if td_idx >= 0:
            self.toast_duration_combo.setCurrentIndex(td_idx)
        self.toast_duration_combo.setEnabled(self._initial_in_game_toasts)
        self.toast_duration_combo.setToolTip("How long Longshot 4.0.0 in-game item & AP toast notifications stay visible")
        self.toast_duration_combo.currentIndexChanged.connect(self._on_toast_duration_changed)
        to_lay.addWidget(self.toast_duration_combo)
        grid.addWidget(self._toasts_cell, row_i, 0, 1, 2)
        row_i += 1

        grid.setRowStretch(row_i, 1)
        scroll.setWidget(page)
        f_lay.addWidget(scroll)
        root.addWidget(frame, 1)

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

        ok_btn = QPushButton("Apply overlay options", self)
        ok_btn.setObjectName("GoldButton")
        ok_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        ok_btn.clicked.connect(self.accept)
        btns.addWidget(ok_btn)
        root.addLayout(btns)

        self.state.hud_sections_changed.connect(self._sync_from_state)
        self._update_summary()

    def _on_key_toggled(self, key: str, checked: bool) -> None:
        self.state.set_hud_section(key, checked)
        self._update_summary()

    def _on_opacity_changed(self, value: int) -> None:
        val = max(0, min(90, int(value)))
        self.opacity_val_lbl.setText(f"{val}%")
        self.state.set_hud_bg_opacity(val)
        self._update_summary()

    def _on_in_game_toasts_toggled(self, checked: bool) -> None:
        self.toast_placement_combo.setEnabled(bool(checked))
        self.toast_duration_combo.setEnabled(bool(checked))
        if hasattr(self.state, "set_in_game_toasts"):
            self.state.set_in_game_toasts(bool(checked))
        self._update_summary()

    def _on_toast_placement_changed(self, _idx: int) -> None:
        val = str(self.toast_placement_combo.currentData() or "top_right")
        if hasattr(self.state, "set_toast_placement"):
            self.state.set_toast_placement(val)
        self._update_summary()

    def _on_toast_duration_changed(self, _idx: int) -> None:
        val = self.toast_duration_combo.currentData()
        if hasattr(self.state, "set_toast_duration"):
            self.state.set_toast_duration(val)
        self._update_summary()

    def _set_all(self, enabled: bool) -> None:
        bulk = {k: enabled for k in self._controls}
        for _k, (cb, _cell, _lbl) in self._controls.items():
            cb.blockSignals(True)
            cb.setChecked(enabled)
            cb.blockSignals(False)
        self.state.set_hud_sections_bulk(bulk)
        self._update_summary()

    def _sync_from_state(self) -> None:
        cur = self.state.hud_sections_dict()
        for k, (cb, _cell, _lbl) in self._controls.items():
            cb.blockSignals(True)
            cb.setChecked(bool(cur.get(k, True)))
            cb.blockSignals(False)
        op = max(0, min(90, int(getattr(self.state, "hud_bg_opacity", 0) or 0)))
        self.opacity_slider.blockSignals(True)
        self.opacity_slider.setValue(op)
        self.opacity_slider.blockSignals(False)
        self.opacity_val_lbl.setText(f"{op}%")
        igt = getattr(self.state, "in_game_toasts", True) is not False
        self.in_game_toasts_cb.blockSignals(True)
        self.in_game_toasts_cb.setChecked(igt)
        self.in_game_toasts_cb.blockSignals(False)
        self.toast_placement_combo.setEnabled(igt)
        self.toast_duration_combo.setEnabled(igt)
        tpl = normalize_toast_placement(getattr(self.state, "toast_placement", "top_right"))
        tp_idx = self.toast_placement_combo.findData(tpl)
        if tp_idx >= 0:
            self.toast_placement_combo.blockSignals(True)
            self.toast_placement_combo.setCurrentIndex(tp_idx)
            self.toast_placement_combo.blockSignals(False)
        tdur = normalize_toast_duration(getattr(self.state, "toast_duration", DEFAULT_TOAST_DURATION))
        td_idx = self.toast_duration_combo.findData(tdur)
        if td_idx >= 0:
            self.toast_duration_combo.blockSignals(True)
            self.toast_duration_combo.setCurrentIndex(td_idx)
            self.toast_duration_combo.blockSignals(False)
        self._update_summary()

    def _apply_filter(self, text: str) -> None:
        q = text.strip().casefold()
        for sec in self._section_headers:
            sec.setVisible(not q)
        for key, (_cb, cell, label) in self._controls.items():
            cell.setVisible(not q or q in key.casefold() or q in label.casefold())
        self._opacity_cell.setVisible(not q or "opacity" in q or "background" in q or "appearance" in q)
        self._toasts_cell.setVisible(
            not q or "toast" in q or "placement" in q or "duration" in q or "time" in q or "second" in q or "notification" in q or "item" in q
        )

    def _update_summary(self) -> None:
        enabled_labels = [lbl for _k, (cb, _cell, lbl) in self._controls.items() if cb.isChecked()]
        total = len(self._controls)
        op = self.opacity_slider.value()
        if len(enabled_labels) == total:
            self.summary_lbl.setText(f"Showing Base Inventory + all {total} optional overlay elements · Background {op}%")
        elif not enabled_labels:
            self.summary_lbl.setText(f"Minimal HUD: showing Base Inventory only · Background {op}%")
        else:
            self.summary_lbl.setText(
                f"Showing Base Inventory + {len(enabled_labels)}/{total} optional elements · Background {op}%"
            )

    def reject(self) -> None:
        self.state.set_hud_sections_bulk(
            self._initial_sections,
            bg_opacity=self._initial_opacity,
            in_game_toasts=self._initial_in_game_toasts,
            toast_placement=self._initial_toast_placement,
            toast_duration=self._initial_toast_duration,
        )
        super().reject()
