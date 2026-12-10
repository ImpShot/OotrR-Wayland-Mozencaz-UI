"""Pop-out dialog for configuring in-game live HUD overlay elements, layout, and color themes."""

import re
from typing import Dict, List, Optional, Tuple

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QColorDialog,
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

from oot_rando.gui_qt.state import (
    OVERLAY_THEME_LABELS,
    OVERLAY_THEME_PRESETS,
    QtAppState,
    detect_hud_theme_preset,
    normalize_hud_hex_color,
)
from oot_rando.gui_qt.theme_qt import COLORS, FontsQt, build_shell_stylesheet, install_wheel_guard
from oot_rando.patching.item_toasts import (
    DEFAULT_TOAST_DURATION,
    TOAST_DURATION_LABELS,
    TOAST_PLACEMENT_LABELS,
    normalize_toast_duration,
    normalize_toast_placement,
)

_HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


def _rel_luma(c: QColor) -> float:
    return (0.2126 * c.red() + 0.7152 * c.green() + 0.0722 * c.blue()) / 255.0


OVERLAY_CATEGORIES: List[Tuple[str, List[Tuple[str, str, str]]]] = [
    (
        "Tracker Rows",
        [
            ("upgrades", "Upgrades & Passes (Strength, Scale, Wallet, Echo Gem, Letter, Card)", "Capacity upgrades, passes, and Echo Gem row"),
            ("fairy_rewards", "Great Fairy Rewards (Magic, 2x Def, Spells)", "Magic Meter, Double Defense, Din's Fire, Farore's Wind, and Nayru's Love row"),
            ("rewards", "Dungeon Rewards (Stones & Medallions)", "Spiritual Stones and Medallions row below base inventory"),
            ("songs", "Songs (incl. Scarecrow's Song)", "Standard, Warp, and Scarecrow's Song row"),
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
    """Searchable 2-column pop-out menu for HUD overlay rows, windows, opacity, and themes."""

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
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        scr = QApplication.primaryScreen()
        max_h = (scr.availableGeometry().height() - 48) if scr is not None else 700
        self.resize(720, max(500, min(680, max_h)))
        self.setMinimumSize(580, 440)
        self.setObjectName("ShellContent")
        self.setStyleSheet(build_shell_stylesheet(self._fonts))
        install_wheel_guard(self)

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
        self._initial_flyout_area_only: bool = bool(getattr(self.state, "hud_flyout_current_area_only", False))
        self._initial_sticky_opacity: int = int(getattr(self.state, "hud_sticky_bg_opacity", self._initial_opacity) or 0)
        self._initial_show_sticky_notes: bool = bool(getattr(self.state, "hud_show_sticky_notes", False))
        self._initial_smithing_opacity: int = int(getattr(self.state, "hud_smithing_bg_opacity", self._initial_opacity) or 0)
        self._initial_show_smithing: bool = getattr(self.state, "hud_show_smithing", True) is not False
        self._initial_smithing_vertical: bool = bool(getattr(self.state, "hud_smithing_vertical", False))
        self._initial_in_game_toasts: bool = getattr(self.state, "in_game_toasts", True) is not False
        self._initial_toast_placement: str = normalize_toast_placement(getattr(self.state, "toast_placement", "top_right"))
        self._initial_toast_duration: float = normalize_toast_duration(
            getattr(self.state, "toast_duration", DEFAULT_TOAST_DURATION)
        )

        self._initial_theme_preset: str = str(getattr(self.state, "hud_theme_preset", "default") or "default").strip().lower()
        self._initial_theme_bg: str = normalize_hud_hex_color(getattr(self.state, "hud_theme_bg_color", "#11161d"), "#11161d")
        self._initial_theme_border: str = normalize_hud_hex_color(getattr(self.state, "hud_theme_border_color", "#2b3748"), "#2b3748")
        self._initial_theme_accent: str = normalize_hud_hex_color(getattr(self.state, "hud_theme_accent_color", "#4fd1c5"), "#4fd1c5")
        self._initial_theme_text: str = normalize_hud_hex_color(getattr(self.state, "hud_theme_text_color", "#f3f6fa"), "#f3f6fa")

        self._controls: Dict[str, Tuple[QCheckBox, QWidget, str]] = {}
        self._section_headers: List[QLabel] = []
        self._preset_btns: Dict[str, QPushButton] = {}
        self._color_swatches: Dict[str, QPushButton] = {}
        self._color_inputs: Dict[str, QLineEdit] = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 16)
        root.setSpacing(12)

        hdr = QLabel("Customize in-game overlay", self)
        hdr.setObjectName("CardHeading")
        root.addWidget(hdr)

        sub = QLabel(
            "Base inventory items (equipment, items, and magic) are always displayed. "
            "Toggle any extra tracker rows, auxiliary windows, or color themes below — changes preview live on the overlay.",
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
                disp_label = label.replace("&", "&&") if ("&" in label and "&&" not in label) else label
                cb = QCheckBox(disp_label, cell)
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
        self.opacity_slider.setToolTip("0% = fully transparent floating icons; higher values draw a card behind the HUD")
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
        s_op_row.addWidget(QLabel("Vitals && counters window opacity", self._indiv_opacity_cell))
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
        sm_op_row = QHBoxLayout()
        sm_op_row.addWidget(QLabel("Smithing HUD window opacity", self._indiv_opacity_cell))
        self.smithing_opacity_slider = QSlider(Qt.Orientation.Horizontal, self._indiv_opacity_cell)
        self.smithing_opacity_slider.setRange(0, 90)
        self.smithing_opacity_slider.setSingleStep(5)
        self.smithing_opacity_slider.setValue(self._initial_smithing_opacity)
        self.smithing_opacity_slider.valueChanged.connect(self._on_smithing_opacity_changed)
        sm_op_row.addWidget(self.smithing_opacity_slider, 1)
        self.smithing_opacity_val_lbl = QLabel(f"{self._initial_smithing_opacity}%", self._indiv_opacity_cell)
        self.smithing_opacity_val_lbl.setObjectName("SmallLabel")
        self.smithing_opacity_val_lbl.setFixedWidth(36)
        sm_op_row.addWidget(self.smithing_opacity_val_lbl)
        io_lay.addLayout(sm_op_row)
        self._indiv_opacity_cell.setVisible(not self._initial_sync_opacity)
        grid.addWidget(self._indiv_opacity_cell, row_i, 0, 1, 2)
        row_i += 1

        # OVERLAY THEME & COLORS section
        self._theme_sec_hdr = QLabel("OVERLAY THEME & COLORS", page)
        self._theme_sec_hdr.setObjectName("FieldLabel")
        self._theme_sec_hdr.setStyleSheet(
            "padding-top: 10px; padding-bottom: 4px; "
            "border-bottom: 1px solid " + COLORS["line"] + "; color: " + COLORS["muted"] + ";"
        )
        grid.addWidget(self._theme_sec_hdr, row_i, 0, 1, 2)
        self._section_headers.append(self._theme_sec_hdr)
        row_i += 1

        self._theme_cell = QWidget(page)
        tc_lay = QVBoxLayout(self._theme_cell)
        tc_lay.setContentsMargins(2, 6, 2, 6)
        tc_lay.setSpacing(8)

        preset_row = QHBoxLayout()
        preset_row.setContentsMargins(0, 0, 0, 0)
        preset_row.setSpacing(6)
        p_lbl = QLabel("Preset", self._theme_cell)
        p_lbl.setToolTip("Select a built-in HUD color theme or customize individual colors below")
        preset_row.addWidget(p_lbl)

        for p_key, p_title in OVERLAY_THEME_LABELS:
            btn = QPushButton(p_title, self._theme_cell)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            pal = OVERLAY_THEME_PRESETS[p_key]
            btn.setToolTip(f"{p_title} theme ({pal[0]} / {pal[2]})")
            btn.clicked.connect(lambda _checked=False, k=p_key: self._on_preset_clicked(k))
            preset_row.addWidget(btn)
            self._preset_btns[p_key] = btn

        custom_btn = QPushButton("Custom", self._theme_cell)
        custom_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        custom_btn.setToolTip("Active when custom hex or color-picker values are used")
        custom_btn.clicked.connect(lambda: self._on_preset_clicked("custom"))
        preset_row.addWidget(custom_btn)
        self._preset_btns["custom"] = custom_btn

        preset_row.addStretch(1)

        self._theme_preview_frame = QFrame(self._theme_cell)
        self._theme_preview_frame.setObjectName("HudThemePreviewPill")
        pv_lay = QHBoxLayout(self._theme_preview_frame)
        pv_lay.setContentsMargins(10, 4, 10, 4)
        pv_lay.setSpacing(6)
        self._theme_preview_dot = QLabel("●", self._theme_preview_frame)
        pv_lay.addWidget(self._theme_preview_dot)
        self._theme_preview_lbl = QLabel("HUD Preview", self._theme_preview_frame)
        pv_lay.addWidget(self._theme_preview_lbl)
        preset_row.addWidget(self._theme_preview_frame)
        tc_lay.addLayout(preset_row)

        channels_row = QHBoxLayout()
        channels_row.setContentsMargins(0, 0, 0, 0)
        channels_row.setSpacing(10)
        channel_defs = (
            ("bg", "Background (#RRGGBB)", "Card background fill color behind HUD elements"),
            ("border", "Border (#RRGGBB)", "Card outline and section divider color"),
            ("accent", "Accent (#RRGGBB)", "Active counters, headers, and hover highlights"),
            ("text", "Text (#RRGGBB)", "Primary HUD labels and item counts"),
        )
        for ch_key, ch_label, ch_tip in channel_defs:
            col_w = QWidget(self._theme_cell)
            col_l = QVBoxLayout(col_w)
            col_l.setContentsMargins(0, 0, 0, 0)
            col_l.setSpacing(3)
            lbl = QLabel(ch_label, col_w)
            lbl.setObjectName("SmallLabel")
            lbl.setToolTip(ch_tip)
            col_l.addWidget(lbl)

            inp_row = QHBoxLayout()
            inp_row.setContentsMargins(0, 0, 0, 0)
            inp_row.setSpacing(5)
            sw_btn = QPushButton("", col_w)
            sw_btn.setFixedSize(26, 26)
            sw_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            sw_btn.setToolTip(f"Click to open color picker for {ch_label.split()[0]}")
            sw_btn.clicked.connect(lambda _checked=False, ck=ch_key: self._open_color_picker(ck))
            inp_row.addWidget(sw_btn)

            hex_edit = QLineEdit(col_w)
            hex_edit.setMaxLength(7)
            hex_edit.setPlaceholderText("#RRGGBB")
            hex_edit.setToolTip(ch_tip)
            hex_edit.textEdited.connect(lambda txt, ck=ch_key: self._on_hex_edited(ck, txt))
            hex_edit.editingFinished.connect(lambda ck=ch_key: self._on_hex_finished(ck))
            inp_row.addWidget(hex_edit, 1)
            col_l.addLayout(inp_row)

            self._color_swatches[ch_key] = sw_btn
            self._color_inputs[ch_key] = hex_edit
            channels_row.addWidget(col_w, 1)

        tc_lay.addLayout(channels_row)
        grid.addWidget(self._theme_cell, row_i, 0, 1, 2)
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
        sp_lay.addWidget(QLabel("Health, magic && counters placement", self._stats_place_cell))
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
        self.area_checks_cb = QCheckBox("Show Current Area Checks window (Now / Overall / Total)", self._area_checks_cell)
        self.area_checks_cb.setChecked(self._initial_show_area_checks)
        self.area_checks_cb.setCursor(Qt.CursorShape.PointingHandCursor)
        self.area_checks_cb.setToolTip("Show a compact separate overlay window displaying immediate age-available, overall available, and total checks for your current area")
        self.area_checks_cb.toggled.connect(self._on_area_checks_toggled)
        ac_lay.addWidget(self.area_checks_cb, 1)
        grid.addWidget(self._area_checks_cell, row_i, 0, 1, 2)
        row_i += 1

        self._flyout_scope_cell = QWidget(page)
        fs_lay = QHBoxLayout(self._flyout_scope_cell)
        fs_lay.setContentsMargins(2, 4, 2, 4)
        fs_lay.setSpacing(12)
        fs_lay.addWidget(QLabel("Tracker flyout check scope", self._flyout_scope_cell))
        self.flyout_scope_combo = QComboBox(self._flyout_scope_cell)
        self.flyout_scope_combo.addItem("All available checks (current area sorted first)", "all")
        self.flyout_scope_combo.addItem("Current area only (synced with Area Checks HUD)", "area")
        self.flyout_scope_combo.setCurrentIndex(1 if self._initial_flyout_area_only else 0)
        self.flyout_scope_combo.currentIndexChanged.connect(self._on_flyout_scope_changed)
        fs_lay.addWidget(self.flyout_scope_combo, 1)
        self._flyout_scope_cell.hide()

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

        self._smithing_hud_cell = QWidget(page)
        sm_lay = QHBoxLayout(self._smithing_hud_cell)
        sm_lay.setContentsMargins(2, 4, 2, 4)
        sm_lay.setSpacing(12)
        self.smithing_hud_cb = QCheckBox("Show Smithing HUD window (Ready / In-Progress / Forged)", self._smithing_hud_cell)
        self.smithing_hud_cb.setChecked(self._initial_show_smithing)
        self.smithing_hud_cb.setCursor(Qt.CursorShape.PointingHandCursor)
        self.smithing_hud_cb.setToolTip("Show a dedicated overlay window when Multi-Piece Forging is active, displaying Ready-to-Forge alerts, Medigoron/Biggoron component checklists, and forged count")
        self.smithing_hud_cb.toggled.connect(self._on_smithing_hud_toggled)
        sm_lay.addWidget(self.smithing_hud_cb, 1)
        sm_lay.addWidget(QLabel("Layout", self._smithing_hud_cell))
        self.smithing_layout_combo = QComboBox(self._smithing_hud_cell)
        self.smithing_layout_combo.addItem("Grid (auto columns)", "grid")
        self.smithing_layout_combo.addItem("Vertical strip (1 column)", "vertical")
        self.smithing_layout_combo.setCurrentIndex(1 if self._initial_smithing_vertical else 0)
        self.smithing_layout_combo.setToolTip("Choose between a multi-column grid or a slim 1-column vertical strip for the floating Smithing HUD")
        self.smithing_layout_combo.currentIndexChanged.connect(self._on_smithing_layout_changed)
        sm_lay.addWidget(self.smithing_layout_combo)
        grid.addWidget(self._smithing_hud_cell, row_i, 0, 1, 2)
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
        self._sync_theme_controls()
        self._update_summary()

    def _current_theme_values(self) -> Tuple[str, str, str, str, str]:
        preset = str(getattr(self.state, "hud_theme_preset", "default") or "default").strip().lower()
        bg = normalize_hud_hex_color(getattr(self.state, "hud_theme_bg_color", "#11161d"), "#11161d")
        bd = normalize_hud_hex_color(getattr(self.state, "hud_theme_border_color", "#2b3748"), "#2b3748")
        ac = normalize_hud_hex_color(getattr(self.state, "hud_theme_accent_color", "#4fd1c5"), "#4fd1c5")
        tx = normalize_hud_hex_color(getattr(self.state, "hud_theme_text_color", "#f3f6fa"), "#f3f6fa")
        if preset not in OVERLAY_THEME_PRESETS and preset != "custom":
            preset = detect_hud_theme_preset(bg, bd, ac, tx)
        return preset, bg, bd, ac, tx

    def _set_channel_color(self, ch_key: str, hex_val: str) -> None:
        if hasattr(self.state, "set_hud_theme"):
            self.state.set_hud_theme(None, **{ch_key: hex_val})

    def _on_preset_clicked(self, preset_key: str) -> None:
        if not hasattr(self.state, "set_hud_theme"):
            return
        if preset_key == "custom":
            _, bg, bd, ac, tx = self._current_theme_values()
            self.state.set_hud_theme("custom", bg=bg, border=bd, accent=ac, text=tx)
        else:
            self.state.set_hud_theme(preset_key)

    def _on_hex_edited(self, ch_key: str, raw_text: str) -> None:
        s = str(raw_text or "").strip()
        if len(s) == 6 and all(c in "0123456789abcdefABCDEF" for c in s):
            s = f"#{s}"
        if _HEX_COLOR_RE.match(s):
            self._set_channel_color(ch_key, s.lower())

    def _on_hex_finished(self, ch_key: str) -> None:
        inp = self._color_inputs.get(ch_key)
        if inp is None:
            return
        raw = inp.text().strip()
        _, bg, bd, ac, tx = self._current_theme_values()
        cur_map = {"bg": bg, "border": bd, "accent": ac, "text": tx}
        norm = normalize_hud_hex_color(raw, cur_map.get(ch_key, "#11161d"))
        inp.blockSignals(True)
        inp.setText(norm)
        inp.blockSignals(False)
        if norm != cur_map.get(ch_key):
            self._set_channel_color(ch_key, norm)

    def _open_color_picker(self, ch_key: str) -> None:
        prev_preset, bg, bd, ac, tx = self._current_theme_values()
        cur_map = {"bg": bg, "border": bd, "accent": ac, "text": tx}
        start_hex = cur_map.get(ch_key, "#11161d")
        title_map = {
            "bg": "Overlay Background Color",
            "border": "Overlay Border Color",
            "accent": "Overlay Accent Color",
            "text": "Overlay Text Color",
        }
        cdlg = QColorDialog(QColor(start_hex), self)
        cdlg.setWindowTitle(title_map.get(ch_key, "Pick Overlay Color"))
        cdlg.setOption(QColorDialog.ColorDialogOption.DontUseNativeDialog, True)
        cdlg.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)

        def _on_live_color(col: QColor) -> None:
            if col.isValid():
                self._set_channel_color(ch_key, col.name().lower())

        cdlg.currentColorChanged.connect(_on_live_color)
        if cdlg.exec() == QColorDialog.DialogCode.Accepted:
            chosen = cdlg.selectedColor()
            if chosen.isValid():
                self._set_channel_color(ch_key, chosen.name().lower())
        elif hasattr(self.state, "set_hud_theme"):
            self.state.set_hud_theme(prev_preset, bg=bg, border=bd, accent=ac, text=tx)

    def _sync_theme_controls(self) -> None:
        preset, bg, bd, ac, tx = self._current_theme_values()
        ac_qc = QColor(ac)
        ac_fg = "#0b1016" if _rel_luma(ac_qc) > 0.52 else "#f6f9fc"
        for p_key, btn in self._preset_btns.items():
            active = p_key == preset
            if active:
                btn.setStyleSheet(
                    f"QPushButton {{ background: {ac}; color: {ac_fg}; border: 1px solid {ac}; "
                    "border-radius: 6px; padding: 4px 10px; font-weight: 700; font-size: 9pt; }"
                )
            else:
                btn.setStyleSheet(
                    f"QPushButton {{ background: {COLORS['field']}; color: {COLORS['text']}; "
                    f"border: 1px solid {COLORS['line_strong']}; border-radius: 6px; "
                    "padding: 4px 10px; font-weight: 600; font-size: 9pt; }"
                    f"QPushButton:hover {{ border-color: {ac}; background: {COLORS['field_hover']}; }}"
                )

        val_map = {"bg": bg, "border": bd, "accent": ac, "text": tx}
        for ch_key, hex_val in val_map.items():
            sw = self._color_swatches.get(ch_key)
            if sw is not None:
                qc = QColor(hex_val)
                ring = "#ffffff" if _rel_luma(qc) < 0.45 else "#11161d"
                sw.setStyleSheet(
                    f"QPushButton {{ background-color: {hex_val}; border: 2px solid {ring}; border-radius: 5px; }}"
                    f"QPushButton:hover {{ border: 2px solid {ac}; }}"
                )
            inp = self._color_inputs.get(ch_key)
            if inp is not None and not inp.hasFocus():
                inp.blockSignals(True)
                inp.setText(hex_val)
                inp.blockSignals(False)

        op = max(0, min(90, int(getattr(self.state, "hud_bg_opacity", 75) or 0)))
        bg_qc = QColor(bg)
        bd_qc = QColor(bd)
        bg_alpha = max(180, int(round(op * 2.55))) if op > 0 else 210
        bd_alpha = max(140, min(230, int(round(op * 2.0)))) if op > 0 else 180
        self._theme_preview_frame.setStyleSheet(
            f"QFrame#HudThemePreviewPill {{ background-color: rgba({bg_qc.red()}, {bg_qc.green()}, {bg_qc.blue()}, {bg_alpha}); "
            f"border: 1px solid rgba({bd_qc.red()}, {bd_qc.green()}, {bd_qc.blue()}, {bd_alpha}); border-radius: 6px; }}"
        )
        self._theme_preview_dot.setStyleSheet(
            f"color: {ac}; font-size: 10pt; font-weight: 800; background: transparent; border: none;"
        )
        p_label = dict(OVERLAY_THEME_LABELS).get(preset, "Custom")
        self._theme_preview_lbl.setText(f"{p_label} · {op}%")
        self._theme_preview_lbl.setStyleSheet(
            f"color: {tx}; font-size: 8.8pt; font-weight: 700; background: transparent; border: none;"
        )

    def _on_key_toggled(self, key: str, checked: bool) -> None:
        self.state.set_hud_section(key, checked)
        self._update_summary()

    def _on_opacity_changed(self, value: int) -> None:
        val = max(0, min(90, int(value)))
        self.opacity_val_lbl.setText(f"{val}%")
        self.state.set_hud_bg_opacity(val)
        self._sync_theme_controls()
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

    def _on_flyout_scope_changed(self, _idx: int) -> None:
        area_only = str(self.flyout_scope_combo.currentData() or "all") == "area"
        if hasattr(self.state, "set_hud_flyout_current_area_only"):
            self.state.set_hud_flyout_current_area_only(area_only)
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

    def _on_smithing_hud_toggled(self, checked: bool) -> None:
        if hasattr(self.state, "set_hud_show_smithing"):
            self.state.set_hud_show_smithing(checked)
        self._update_summary()

    def _on_smithing_layout_changed(self, _idx: int) -> None:
        vertical = str(self.smithing_layout_combo.currentData() or "grid") == "vertical"
        if hasattr(self.state, "set_hud_smithing_vertical"):
            self.state.set_hud_smithing_vertical(vertical)
        self._update_summary()

    def _on_smithing_opacity_changed(self, value: int) -> None:
        val = max(0, min(90, int(value)))
        self.smithing_opacity_val_lbl.setText(f"{val}%")
        if hasattr(self.state, "set_hud_window_opacity"):
            self.state.set_hud_window_opacity("smithing", val)

    def _on_stats_opacity_changed(self, value: int) -> None:
        val = max(0, min(90, int(value)))
        self.stats_opacity_val_lbl.setText(f"{val}%")
        if hasattr(self.state, "set_hud_window_opacity"):
            self.state.set_hud_window_opacity("stats", val)

    def _on_auto_launch_toggled(self, checked: bool) -> None:
        if hasattr(self.state, "set_hud_auto_launch_with_longshot"):
            self.state.set_hud_auto_launch_with_longshot(checked)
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
        self.flyout_scope_combo.blockSignals(True)
        self.flyout_scope_combo.setCurrentIndex(
            1 if bool(getattr(self.state, "hud_flyout_current_area_only", False)) else 0
        )
        self.flyout_scope_combo.blockSignals(False)
        stop = max(0, min(90, int(getattr(self.state, "hud_sticky_bg_opacity", op) or 0)))
        self.sticky_opacity_slider.blockSignals(True)
        self.sticky_opacity_slider.setValue(stop)
        self.sticky_opacity_slider.blockSignals(False)
        self.sticky_opacity_val_lbl.setText(f"{stop}%")
        self.sticky_notes_cb.blockSignals(True)
        self.sticky_notes_cb.setChecked(bool(getattr(self.state, "hud_show_sticky_notes", False)))
        self.sticky_notes_cb.blockSignals(False)
        smop = max(0, min(90, int(getattr(self.state, "hud_smithing_bg_opacity", op) or 0)))
        self.smithing_opacity_slider.blockSignals(True)
        self.smithing_opacity_slider.setValue(smop)
        self.smithing_opacity_slider.blockSignals(False)
        self.smithing_opacity_val_lbl.setText(f"{smop}%")
        self.smithing_hud_cb.blockSignals(True)
        self.smithing_hud_cb.setChecked(getattr(self.state, "hud_show_smithing", True) is not False)
        self.smithing_hud_cb.blockSignals(False)
        self.smithing_layout_combo.blockSignals(True)
        self.smithing_layout_combo.setCurrentIndex(1 if bool(getattr(self.state, "hud_smithing_vertical", False)) else 0)
        self.smithing_layout_combo.blockSignals(False)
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
        self._sync_theme_controls()
        self._update_summary()

    def _apply_filter(self, text: str) -> None:
        q = text.strip().casefold()
        for sec in self._section_headers:
            sec.setVisible(not q)
        for key, (_cb, cell, label) in self._controls.items():
            cell.setVisible(not q or q in key.casefold() or q in label.casefold())
        self._opacity_cell.setVisible(not q or "opacity" in q or "background" in q or "appearance" in q)
        theme_terms = (
            "theme",
            "color",
            "colour",
            "preset",
            "background",
            "border",
            "accent",
            "text",
            "default",
            "twilight",
            "kokiri",
            "sheikah",
            "crimson",
            "custom",
            "appearance",
            "hex",
        )
        self._theme_cell.setVisible(not q or any(q in tok or tok in q for tok in theme_terms))
        self._dungeon_place_cell.setVisible(not q or "dungeon" in q or "window" in q or "placement" in q or "separate" in q or "key" in q)
        self._dungeon_orient_cell.setVisible(not q or "dungeon" in q or "vertical" in q or "horizontal" in q or "layout" in q or "orientation" in q)
        self._auto_launch_cell.setVisible(not q or "launch" in q or "longshot" in q or "auto" in q)
        self._stats_place_cell.setVisible(not q or "health" in q or "magic" in q or "counter" in q or "vital" in q or "separate" in q or "window" in q)
        self._stats_orient_cell.setVisible(not q or "health" in q or "vital" in q or "horizontal" in q or "vertical" in q or "layout" in q)
        self._health_style_cell.setVisible(not q or "health" in q or "heart" in q or "bar" in q or "style" in q)
        self._area_checks_cell.setVisible(not q or "area" in q or "check" in q or "zone" in q or "window" in q)
        self._flyout_scope_cell.hide()
        self._sticky_notes_cell.setVisible(not q or "sticky" in q or "note" in q or "save" in q or "window" in q)
        self._smithing_hud_cell.setVisible(not q or "smith" in q or "forg" in q or "craft" in q or "window" in q or "vertical" in q or "layout" in q)
        self._toasts_cell.setVisible(
            not q or "toast" in q or "placement" in q or "duration" in q or "time" in q or "second" in q or "notification" in q or "item" in q
        )
        self._sync_opacity_cell.setVisible(not q or "opacity" in q or "sync" in q)
        self._indiv_opacity_cell.setVisible((not self.sync_opacity_cb.isChecked()) and (not q or "opacity" in q))

    def _update_summary(self) -> None:
        enabled_labels = [lbl for _k, (cb, _cell, lbl) in self._controls.items() if cb.isChecked()]
        total = len(self._controls)
        op = self.opacity_slider.value()
        preset, *_ = self._current_theme_values()
        p_label = dict(OVERLAY_THEME_LABELS).get(preset, "Custom")
        if len(enabled_labels) == total:
            base_txt = f"Showing Base Inventory + all {total} optional overlay elements · Background {op}%"
        elif not enabled_labels:
            base_txt = f"Minimal HUD: showing Base Inventory only · Background {op}%"
        else:
            base_txt = f"Showing Base Inventory + {len(enabled_labels)}/{total} optional elements · Background {op}%"
        self.summary_lbl.setText(f"{base_txt} · Theme: {p_label}")

    def reject(self) -> None:
        self.state.set_hud_sections_bulk(
            self._initial_sections,
            bg_opacity=self._initial_opacity,
            dungeon_placement=self._initial_dungeon_placement,
            auto_launch_with_longshot=self._initial_auto_launch,
            dungeon_orientation=self._initial_dungeon_orientation,
            stats_placement=self._initial_stats_placement,
            sync_opacity=self._initial_sync_opacity,
            dungeon_bg_opacity=self._initial_dungeon_opacity,
            stats_bg_opacity=self._initial_stats_opacity,
            stats_orientation=self._initial_stats_orientation,
            health_style=self._initial_health_style,
            show_area_checks=self._initial_show_area_checks,
            area_bg_opacity=self._initial_area_opacity,
            show_sticky_notes=self._initial_show_sticky_notes,
            sticky_bg_opacity=self._initial_sticky_opacity,
            show_smithing=self._initial_show_smithing,
            smithing_bg_opacity=self._initial_smithing_opacity,
            smithing_vertical=self._initial_smithing_vertical,
            flyout_current_area_only=self._initial_flyout_area_only,
            theme_preset=self._initial_theme_preset,
            theme_bg_color=self._initial_theme_bg,
            theme_border_color=self._initial_theme_border,
            theme_accent_color=self._initial_theme_accent,
            theme_text_color=self._initial_theme_text,
            in_game_toasts=self._initial_in_game_toasts,
            toast_placement=self._initial_toast_placement,
            toast_duration=self._initial_toast_duration,
        )
        super().reject()
