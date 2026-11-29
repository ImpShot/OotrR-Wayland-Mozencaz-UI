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

OVERLAY_CATEGORIES: List[Tuple[str, List[Tuple[str, str, str]]]] = [
    (
        "Tracker Rows",
        [
            ("rewards", "Dungeon Rewards (Stones & Medallions)", "Spiritual Stones and Medallions row below base inventory"),
            ("songs", "Songs", "Child and Adult warp songs row"),
            ("keys", "Dungeon Items (Keys, Boss Keys, Maps & Compasses)", "Grouped per-dungeon small keys, boss keys, maps, and compasses"),
            ("souls", "Enemy / NPC Souls", "Soul counter row (shown in Soul Shuffle seeds)"),
        ],
    ),
    (
        "Counters & Progress",
        [
            ("rupees", "Rupees", "Live / saved Rupee count"),
            ("skulltulas", "Gold Skulltula Tokens", "Collected Gold Skulltula token counter"),
            ("hearts", "Health Bar", "Visual health bar showing current and maximum hearts (with Double Defense border)"),
            ("magic", "Dynamic Magic Meter", "Live magic bar that expands and shifts color/border when 2x Magic is obtained"),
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
        self._initial_dungeon_placement: str = str(getattr(self.state, "hud_dungeon_placement", "embedded") or "embedded")
        self._initial_dungeon_orientation: str = str(getattr(self.state, "hud_dungeon_orientation", "vertical") or "vertical")
        self._initial_auto_launch: bool = bool(getattr(self.state, "hud_auto_launch_with_longshot", False))
        self._initial_stats_placement: str = str(getattr(self.state, "hud_stats_placement", "embedded") or "embedded")
        self._initial_stats_orientation: str = str(getattr(self.state, "hud_stats_orientation", "vertical") or "vertical")
        self._initial_health_style: str = str(getattr(self.state, "hud_health_style", "hearts") or "hearts")
        self._initial_sync_opacity: bool = bool(getattr(self.state, "hud_sync_opacity", True))
        self._initial_dungeon_opacity: int = int(getattr(self.state, "hud_dungeon_bg_opacity", self._initial_opacity) or 0)
        self._initial_stats_opacity: int = int(getattr(self.state, "hud_stats_bg_opacity", self._initial_opacity) or 0)
        self._initial_area_opacity: int = int(getattr(self.state, "hud_area_bg_opacity", self._initial_opacity) or 0)
        self._initial_show_area_checks: bool = bool(getattr(self.state, "hud_show_area_checks", False))
        self._initial_sticky_opacity: int = int(getattr(self.state, "hud_sticky_bg_opacity", self._initial_opacity) or 0)
        self._initial_show_sticky_notes: bool = bool(getattr(self.state, "hud_show_sticky_notes", False))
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

        self._sync_opacity_cell = QWidget(page)
        so_lay = QHBoxLayout(self._sync_opacity_cell)
        so_lay.setContentsMargins(2, 2, 2, 2)
        self.sync_opacity_cb = QCheckBox("Sync background opacity across all overlay windows", self._sync_opacity_cell)
        self.sync_opacity_cb.setChecked(self._initial_sync_opacity)
        self.sync_opacity_cb.setCursor(Qt.CursorShape.PointingHandCursor)
        self.sync_opacity_cb.setToolTip("When unchecked, each separate overlay window keeps its own background opacity")
        self.sync_opacity_cb.toggled.connect(self._on_sync_opacity_toggled)
        so_lay.addWidget(self.sync_opacity_cb, 1)
        grid.addWidget(self._sync_opacity_cell, row_i, 0, 1, 2)
        row_i += 1

        self._indiv_opacity_cell = QWidget(page)
        io_lay = QVBoxLayout(self._indiv_opacity_cell)
        io_lay.setContentsMargins(16, 2, 2, 4)
        io_lay.setSpacing(4)
        d_op_row = QHBoxLayout()
        d_op_row.addWidget(QLabel("Dungeon window opacity", self._indiv_opacity_cell))
        self.dungeon_opacity_slider = QSlider(Qt.Orientation.Horizontal, self._indiv_opacity_cell)
        self.dungeon_opacity_slider.setRange(0, 90)
        self.dungeon_opacity_slider.setSingleStep(5)
        self.dungeon_opacity_slider.setValue(self._initial_dungeon_opacity)
        self.dungeon_opacity_slider.valueChanged.connect(self._on_dungeon_opacity_changed)
        d_op_row.addWidget(self.dungeon_opacity_slider, 1)
        self.dungeon_opacity_val_lbl = QLabel(f"{self._initial_dungeon_opacity}%", self._indiv_opacity_cell)
        self.dungeon_opacity_val_lbl.setObjectName("SmallLabel")
        self.dungeon_opacity_val_lbl.setFixedWidth(36)
        d_op_row.addWidget(self.dungeon_opacity_val_lbl)
        io_lay.addLayout(d_op_row)
        s_op_row = QHBoxLayout()
        s_op_row.addWidget(QLabel("Vitals & counters window opacity", self._indiv_opacity_cell))
        self.stats_opacity_slider = QSlider(Qt.Orientation.Horizontal, self._indiv_opacity_cell)
        self.stats_opacity_slider.setRange(0, 90)
        self.stats_opacity_slider.setSingleStep(5)
        self.stats_opacity_slider.setValue(self._initial_stats_opacity)
        self.stats_opacity_slider.valueChanged.connect(self._on_stats_opacity_changed)
        s_op_row.addWidget(self.stats_opacity_slider, 1)
        self.stats_opacity_val_lbl = QLabel(f"{self._initial_stats_opacity}%", self._indiv_opacity_cell)
        self.stats_opacity_val_lbl.setObjectName("SmallLabel")
        self.stats_opacity_val_lbl.setFixedWidth(36)
        s_op_row.addWidget(self.stats_opacity_val_lbl)
        io_lay.addLayout(s_op_row)
        a_op_row = QHBoxLayout()
        a_op_row.addWidget(QLabel("Current area checks window opacity", self._indiv_opacity_cell))
        self.area_opacity_slider = QSlider(Qt.Orientation.Horizontal, self._indiv_opacity_cell)
        self.area_opacity_slider.setRange(0, 90)
        self.area_opacity_slider.setSingleStep(5)
        self.area_opacity_slider.setValue(self._initial_area_opacity)
        self.area_opacity_slider.valueChanged.connect(self._on_area_opacity_changed)
        a_op_row.addWidget(self.area_opacity_slider, 1)
        self.area_opacity_val_lbl = QLabel(f"{self._initial_area_opacity}%", self._indiv_opacity_cell)
        self.area_opacity_val_lbl.setObjectName("SmallLabel")
        self.area_opacity_val_lbl.setFixedWidth(36)
        a_op_row.addWidget(self.area_opacity_val_lbl)
        io_lay.addLayout(a_op_row)
        st_op_row = QHBoxLayout()
        st_op_row.addWidget(QLabel("Sticky notes window opacity", self._indiv_opacity_cell))
        self.sticky_opacity_slider = QSlider(Qt.Orientation.Horizontal, self._indiv_opacity_cell)
        self.sticky_opacity_slider.setRange(0, 90)
        self.sticky_opacity_slider.setSingleStep(5)
        self.sticky_opacity_slider.setValue(self._initial_sticky_opacity)
        self.sticky_opacity_slider.valueChanged.connect(self._on_sticky_opacity_changed)
        st_op_row.addWidget(self.sticky_opacity_slider, 1)
        self.sticky_opacity_val_lbl = QLabel(f"{self._initial_sticky_opacity}%", self._indiv_opacity_cell)
        self.sticky_opacity_val_lbl.setObjectName("SmallLabel")
        self.sticky_opacity_val_lbl.setFixedWidth(36)
        st_op_row.addWidget(self.sticky_opacity_val_lbl)
        io_lay.addLayout(st_op_row)
        self._indiv_opacity_cell.setVisible(not self._initial_sync_opacity)
        grid.addWidget(self._indiv_opacity_cell, row_i, 0, 1, 2)
        row_i += 1

        self._dungeon_place_cell = QWidget(page)
        dp_lay = QHBoxLayout(self._dungeon_place_cell)
        dp_lay.setContentsMargins(2, 4, 2, 4)
        dp_lay.setSpacing(12)
        dp_lbl = QLabel("Dungeon items window placement", self._dungeon_place_cell)
        dp_lay.addWidget(dp_lbl)
        self.dungeon_placement_combo = QComboBox(self._dungeon_place_cell)
        self.dungeon_placement_combo.addItem("Embedded in main overlay", "embedded")
        self.dungeon_placement_combo.addItem("Separate repositionable window", "separate")
        self.dungeon_placement_combo.setCurrentIndex(1 if self._initial_dungeon_placement == "separate" else 0)
        self.dungeon_placement_combo.setToolTip("Show grouped dungeon keys/maps/compasses inside the main HUD or in their own movable overlay window")
        self.dungeon_placement_combo.currentIndexChanged.connect(self._on_dungeon_placement_changed)
        dp_lay.addWidget(self.dungeon_placement_combo, 1)
        grid.addWidget(self._dungeon_place_cell, row_i, 0, 1, 2)
        row_i += 1

        self._dungeon_orient_cell = QWidget(page)
        do_lay = QHBoxLayout(self._dungeon_orient_cell)
        do_lay.setContentsMargins(2, 4, 2, 4)
        do_lay.setSpacing(12)
        do_lbl = QLabel("Separate dungeon window layout", self._dungeon_orient_cell)
        do_lay.addWidget(do_lbl)
        self.dungeon_orientation_combo = QComboBox(self._dungeon_orient_cell)
        self.dungeon_orientation_combo.addItem("Vertical strip (side edge)", "vertical")
        self.dungeon_orientation_combo.addItem("Horizontal bar (top / bottom edge)", "horizontal")
        self.dungeon_orientation_combo.setCurrentIndex(1 if self._initial_dungeon_orientation == "horizontal" else 0)
        self.dungeon_orientation_combo.setToolTip("Orientation used when dungeon items are shown in their own separate window")
        self.dungeon_orientation_combo.currentIndexChanged.connect(self._on_dungeon_orientation_changed)
        do_lay.addWidget(self.dungeon_orientation_combo, 1)
        grid.addWidget(self._dungeon_orient_cell, row_i, 0, 1, 2)
        row_i += 1

        self._stats_place_cell = QWidget(page)
        sp_lay = QHBoxLayout(self._stats_place_cell)
        sp_lay.setContentsMargins(2, 4, 2, 4)
        sp_lay.setSpacing(12)
        sp_lay.addWidget(QLabel("Health, magic & counters placement", self._stats_place_cell))
        self.stats_placement_combo = QComboBox(self._stats_place_cell)
        self.stats_placement_combo.addItem("Embedded at bottom of main overlay", "embedded")
        self.stats_placement_combo.addItem("Separate repositionable window", "separate")
        self.stats_placement_combo.setCurrentIndex(1 if self._initial_stats_placement == "separate" else 0)
        self.stats_placement_combo.setToolTip("Keep health, magic, Skulltulas, Heart Pieces, Rupees, Souls, and Checks in the main overlay or detach them into their own movable window")
        self.stats_placement_combo.currentIndexChanged.connect(self._on_stats_placement_changed)
        sp_lay.addWidget(self.stats_placement_combo, 1)
        grid.addWidget(self._stats_place_cell, row_i, 0, 1, 2)
        row_i += 1

        self._stats_orient_cell = QWidget(page)
        sor_lay = QHBoxLayout(self._stats_orient_cell)
        sor_lay.setContentsMargins(2, 4, 2, 4)
        sor_lay.setSpacing(12)
        sor_lay.addWidget(QLabel("Separate vitals window layout", self._stats_orient_cell))
        self.stats_orientation_combo = QComboBox(self._stats_orient_cell)
        self.stats_orientation_combo.addItem("Stacked (compact card)", "vertical")
        self.stats_orientation_combo.addItem("Horizontal bar (top / bottom edge)", "horizontal")
        self.stats_orientation_combo.setCurrentIndex(1 if self._initial_stats_orientation == "horizontal" else 0)
        self.stats_orientation_combo.setToolTip("Orientation used when health, magic, and counters are in their own separate window")
        self.stats_orientation_combo.currentIndexChanged.connect(self._on_stats_orientation_changed)
        sor_lay.addWidget(self.stats_orientation_combo, 1)
        grid.addWidget(self._stats_orient_cell, row_i, 0, 1, 2)
        row_i += 1

        self._health_style_cell = QWidget(page)
        hs_lay = QHBoxLayout(self._health_style_cell)
        hs_lay.setContentsMargins(2, 4, 2, 4)
        hs_lay.setSpacing(12)
        hs_lay.addWidget(QLabel("Health display style", self._health_style_cell))
        self.health_style_combo = QComboBox(self._health_style_cell)
        self.health_style_combo.addItem("Dynamic Hearts (OoT style)", "hearts")
        self.health_style_combo.addItem("Health Bar (compact)", "bar")
        self.health_style_combo.setCurrentIndex(1 if self._initial_health_style == "bar" else 0)
        self.health_style_combo.setToolTip("Display health as dynamic heart containers (10 per row, up to 20) or a compact bar")
        self.health_style_combo.currentIndexChanged.connect(self._on_health_style_changed)
        hs_lay.addWidget(self.health_style_combo, 1)
        grid.addWidget(self._health_style_cell, row_i, 0, 1, 2)
        row_i += 1

        self._area_checks_cell = QWidget(page)
        ac_lay = QHBoxLayout(self._area_checks_cell)
        ac_lay.setContentsMargins(2, 4, 2, 4)
        self.area_checks_cb = QCheckBox("Show Current Area Checks window (Available & Total)", self._area_checks_cell)
        self.area_checks_cb.setChecked(self._initial_show_area_checks)
        self.area_checks_cb.setCursor(Qt.CursorShape.PointingHandCursor)
        self.area_checks_cb.setToolTip("Show a compact separate overlay window displaying available and total checks for the area you are currently in")
        self.area_checks_cb.toggled.connect(self._on_area_checks_toggled)
        ac_lay.addWidget(self.area_checks_cb, 1)
        grid.addWidget(self._area_checks_cell, row_i, 0, 1, 2)
        row_i += 1

        self._sticky_notes_cell = QWidget(page)
        sn_lay = QHBoxLayout(self._sticky_notes_cell)
        sn_lay.setContentsMargins(2, 4, 2, 4)
        self.sticky_notes_cb = QCheckBox("Show Sticky Notes window (per-save notes)", self._sticky_notes_cell)
        self.sticky_notes_cb.setChecked(self._initial_show_sticky_notes)
        self.sticky_notes_cb.setCursor(Qt.CursorShape.PointingHandCursor)
        self.sticky_notes_cb.setToolTip("Show a repositionable overlay notepad saved separately for each playthrough/save")
        self.sticky_notes_cb.toggled.connect(self._on_sticky_notes_toggled)
        sn_lay.addWidget(self.sticky_notes_cb, 1)
        grid.addWidget(self._sticky_notes_cell, row_i, 0, 1, 2)
        row_i += 1

        self._auto_launch_cell = QWidget(page)
        al_lay = QHBoxLayout(self._auto_launch_cell)
        al_lay.setContentsMargins(2, 4, 2, 4)
        self.auto_launch_cb = QCheckBox("Auto-launch in-game overlay when starting Longshot", self._auto_launch_cell)
        self.auto_launch_cb.setChecked(self._initial_auto_launch)
        self.auto_launch_cb.setCursor(Qt.CursorShape.PointingHandCursor)
        self.auto_launch_cb.setToolTip("Automatically enable the in-game HUD overlay whenever Longshot is launched from the app")
        self.auto_launch_cb.toggled.connect(self._on_auto_launch_toggled)
        al_lay.addWidget(self.auto_launch_cb, 1)
        grid.addWidget(self._auto_launch_cell, row_i, 0, 1, 2)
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

    def _on_dungeon_placement_changed(self, _idx: int) -> None:
        mode = str(self.dungeon_placement_combo.currentData() or "embedded")
        if hasattr(self.state, "set_hud_dungeon_placement"):
            self.state.set_hud_dungeon_placement(mode)
        self._update_summary()

    def _on_dungeon_orientation_changed(self, _idx: int) -> None:
        mode = str(self.dungeon_orientation_combo.currentData() or "vertical")
        if hasattr(self.state, "set_hud_dungeon_orientation"):
            self.state.set_hud_dungeon_orientation(mode)
        self._update_summary()
    def _on_stats_orientation_changed(self, _idx: int) -> None:
        mode = str(self.stats_orientation_combo.currentData() or "vertical")
        if hasattr(self.state, "set_hud_stats_orientation"):
            self.state.set_hud_stats_orientation(mode)
        self._update_summary()

    def _on_health_style_changed(self, _idx: int) -> None:
        style = str(self.health_style_combo.currentData() or "hearts")
        if hasattr(self.state, "set_hud_health_style"):
            self.state.set_hud_health_style(style)
        self._update_summary()
    def _on_stats_placement_changed(self, _idx: int) -> None:
        mode = str(self.stats_placement_combo.currentData() or "embedded")
        if hasattr(self.state, "set_hud_stats_placement"):
            self.state.set_hud_stats_placement(mode)
        self._update_summary()

    def _on_sync_opacity_toggled(self, checked: bool) -> None:
        self._indiv_opacity_cell.setVisible(not checked)
        if hasattr(self.state, "set_hud_sync_opacity"):
            self.state.set_hud_sync_opacity(checked)
        self._update_summary()

    def _on_dungeon_opacity_changed(self, value: int) -> None:
        val = max(0, min(90, int(value)))
        self.dungeon_opacity_val_lbl.setText(f"{val}%")
        if hasattr(self.state, "set_hud_window_opacity"):
            self.state.set_hud_window_opacity("dungeon", val)

    def _on_area_checks_toggled(self, checked: bool) -> None:
        if hasattr(self.state, "set_hud_show_area_checks"):
            self.state.set_hud_show_area_checks(checked)
        self._update_summary()

    def _on_area_opacity_changed(self, value: int) -> None:
        val = max(0, min(90, int(value)))
        self.area_opacity_val_lbl.setText(f"{val}%")
        if hasattr(self.state, "set_hud_window_opacity"):
            self.state.set_hud_window_opacity("area", val)

    def _on_sticky_notes_toggled(self, checked: bool) -> None:
        if hasattr(self.state, "set_hud_show_sticky_notes"):
            self.state.set_hud_show_sticky_notes(checked)
        self._update_summary()

    def _on_sticky_opacity_changed(self, value: int) -> None:
        val = max(0, min(90, int(value)))
        self.sticky_opacity_val_lbl.setText(f"{val}%")
        if hasattr(self.state, "set_hud_window_opacity"):
            self.state.set_hud_window_opacity("sticky", val)
    def _on_stats_opacity_changed(self, value: int) -> None:
        val = max(0, min(90, int(value)))
        self.stats_opacity_val_lbl.setText(f"{val}%")
        if hasattr(self.state, "set_hud_window_opacity"):
            self.state.set_hud_window_opacity("stats", val)
    def _on_auto_launch_toggled(self, checked: bool) -> None:
        if hasattr(self.state, "set_hud_auto_launch_with_longshot"):
            self.state.set_hud_auto_launch_with_longshot(checked)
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
        dp = str(getattr(self.state, "hud_dungeon_placement", "embedded") or "embedded")
        self.dungeon_placement_combo.blockSignals(True)
        self.dungeon_placement_combo.setCurrentIndex(1 if dp == "separate" else 0)
        self.dungeon_placement_combo.blockSignals(False)
        do_mode = str(getattr(self.state, "hud_dungeon_orientation", "vertical") or "vertical")
        self.dungeon_orientation_combo.blockSignals(True)
        self.dungeon_orientation_combo.setCurrentIndex(1 if do_mode == "horizontal" else 0)
        self.dungeon_orientation_combo.blockSignals(False)
        al = bool(getattr(self.state, "hud_auto_launch_with_longshot", False))
        self.auto_launch_cb.blockSignals(True)
        self.auto_launch_cb.setChecked(al)
        self.auto_launch_cb.blockSignals(False)
        sp_mode = str(getattr(self.state, "hud_stats_placement", "embedded") or "embedded")
        self.stats_placement_combo.blockSignals(True)
        self.stats_placement_combo.setCurrentIndex(1 if sp_mode == "separate" else 0)
        self.stats_placement_combo.blockSignals(False)
        so_mode = str(getattr(self.state, "hud_stats_orientation", "vertical") or "vertical")
        self.stats_orientation_combo.blockSignals(True)
        self.stats_orientation_combo.setCurrentIndex(1 if so_mode == "horizontal" else 0)
        self.stats_orientation_combo.blockSignals(False)
        hs_mode = str(getattr(self.state, "hud_health_style", "hearts") or "hearts")
        self.health_style_combo.blockSignals(True)
        self.health_style_combo.setCurrentIndex(1 if hs_mode == "bar" else 0)
        self.health_style_combo.blockSignals(False)
        sync_op = bool(getattr(self.state, "hud_sync_opacity", True))
        self.sync_opacity_cb.blockSignals(True)
        self.sync_opacity_cb.setChecked(sync_op)
        self.sync_opacity_cb.blockSignals(False)
        self._indiv_opacity_cell.setVisible(not sync_op)
        dop = max(0, min(90, int(getattr(self.state, "hud_dungeon_bg_opacity", op) or 0)))
        self.dungeon_opacity_slider.blockSignals(True)
        self.dungeon_opacity_slider.setValue(dop)
        self.dungeon_opacity_slider.blockSignals(False)
        self.dungeon_opacity_val_lbl.setText(f"{dop}%")
        sop = max(0, min(90, int(getattr(self.state, "hud_stats_bg_opacity", op) or 0)))
        self.stats_opacity_slider.blockSignals(True)
        self.stats_opacity_slider.setValue(sop)
        self.stats_opacity_slider.blockSignals(False)
        self.stats_opacity_val_lbl.setText(f"{sop}%")
        aop = max(0, min(90, int(getattr(self.state, "hud_area_bg_opacity", op) or 0)))
        self.area_opacity_slider.blockSignals(True)
        self.area_opacity_slider.setValue(aop)
        self.area_opacity_slider.blockSignals(False)
        self.area_opacity_val_lbl.setText(f"{aop}%")
        self.area_checks_cb.blockSignals(True)
        self.area_checks_cb.setChecked(bool(getattr(self.state, "hud_show_area_checks", False)))
        self.area_checks_cb.blockSignals(False)
        stop = max(0, min(90, int(getattr(self.state, "hud_sticky_bg_opacity", op) or 0)))
        self.sticky_opacity_slider.blockSignals(True)
        self.sticky_opacity_slider.setValue(stop)
        self.sticky_opacity_slider.blockSignals(False)
        self.sticky_opacity_val_lbl.setText(f"{stop}%")
        self.sticky_notes_cb.blockSignals(True)
        self.sticky_notes_cb.setChecked(bool(getattr(self.state, "hud_show_sticky_notes", False)))
        self.sticky_notes_cb.blockSignals(False)
        self._update_summary()

    def _apply_filter(self, text: str) -> None:
        q = text.strip().casefold()
        for sec in self._section_headers:
            sec.setVisible(not q)
        for key, (_cb, cell, label) in self._controls.items():
            cell.setVisible(not q or q in key.casefold() or q in label.casefold())
        self._opacity_cell.setVisible(not q or "opacity" in q or "background" in q or "appearance" in q)
        self._dungeon_place_cell.setVisible(not q or "dungeon" in q or "window" in q or "placement" in q or "separate" in q or "key" in q)
        self._dungeon_orient_cell.setVisible(not q or "dungeon" in q or "vertical" in q or "horizontal" in q or "layout" in q or "orientation" in q)
        self._auto_launch_cell.setVisible(not q or "launch" in q or "longshot" in q or "auto" in q)
        self._stats_place_cell.setVisible(not q or "health" in q or "magic" in q or "counter" in q or "vital" in q or "separate" in q or "window" in q)
        self._stats_orient_cell.setVisible(not q or "health" in q or "vital" in q or "horizontal" in q or "vertical" in q or "layout" in q)
        self._health_style_cell.setVisible(not q or "health" in q or "heart" in q or "bar" in q or "style" in q)
        self._area_checks_cell.setVisible(not q or "area" in q or "check" in q or "zone" in q or "window" in q)
        self._sticky_notes_cell.setVisible(not q or "sticky" in q or "note" in q or "save" in q or "window" in q)
        self._sync_opacity_cell.setVisible(not q or "opacity" in q or "sync" in q)
        self._indiv_opacity_cell.setVisible((not self.sync_opacity_cb.isChecked()) and (not q or "opacity" in q))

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
        self.state.set_hud_sections_bulk(self._initial_sections, bg_opacity=self._initial_opacity, dungeon_placement=self._initial_dungeon_placement, auto_launch_with_longshot=self._initial_auto_launch, dungeon_orientation=self._initial_dungeon_orientation, stats_placement=self._initial_stats_placement, sync_opacity=self._initial_sync_opacity, dungeon_bg_opacity=self._initial_dungeon_opacity, stats_bg_opacity=self._initial_stats_opacity, stats_orientation=self._initial_stats_orientation, health_style=self._initial_health_style, show_area_checks=self._initial_show_area_checks, area_bg_opacity=self._initial_area_opacity, show_sticky_notes=self._initial_show_sticky_notes, sticky_bg_opacity=self._initial_sticky_opacity)
        super().reject()
