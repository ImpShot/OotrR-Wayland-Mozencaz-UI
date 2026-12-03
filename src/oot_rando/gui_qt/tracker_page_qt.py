# Tracker page ported 1:1 to v0.8.5 (mismatched-save banner, Locations/Keys/Souls/Trophies switch, zone bars, 1040px fit).
from pathlib import Path
import re
from typing import Any, Callable, Dict, List, Optional, Tuple

from PySide6.QtCore import Qt, QThread, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QIcon, QKeyEvent, QPainter, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from oot_rando import native_dialogs
from oot_rando.gui_qt.home_page import TRACKER_KINDS, StatusDot
from oot_rando.gui_qt.state import QtAppState
from oot_rando.gui_qt.theme_qt import (
    COLORS,
    STATE_COLORS,
    STATE_MARKS,
    FontsQt,
    Notice,
    Segmented,
    build_shell_stylesheet,
)
from oot_rando.randomizer.artifact import read_artifact
from oot_rando.tracker import check_twins, live_memory
from oot_rando.tracker.auto_tracker import TrackerSession
from oot_rando.tracker.map_model import shown_region

STATE_LABELS = {
    "available": "Available",
    "partial": "Partial",
    "blocked": "Blocked",
    "unknown": "Unknown",
    "done": "Done",
}

_CHECK_TOKEN_ALIASES: Dict[str, str] = {
    "llr": "lon lon ranch",
    "lh": "lake hylia",
    "hf": "hyrule field",
    "kf": "kokiri forest",
    "lw": "lost woods",
    "sfm": "sacred forest meadow",
    "kak": "kakariko village",
    "gy": "graveyard",
    "dmt": "death mountain trail",
    "dmc": "death mountain crater",
    "gc": "goron city",
    "zr": "zora river zoras river",
    "zd": "zora domain zoras domain",
    "zf": "zora fountain zoras fountain",
    "gv": "gerudo valley",
    "gf": "gerudo fortress thieves hideout",
    "gtg": "gerudo training ground",
    "hw": "haunted wasteland",
    "colossus": "desert colossus",
    "hc": "hyrule castle",
    "tot": "temple of time",
    "ogc": "outside ganon castle outside ganons castle",
    "dt": "deku tree",
    "dc": "dodongo cavern dodongos cavern",
    "jabu": "jabu jabu belly jabu jabus belly",
    "botw": "bottom of the well",
    "well": "bottom of the well",
    "fot": "forest temple",
    "fit": "fire temple",
    "wt": "water temple",
    "spt": "spirit temple",
    "sht": "shadow temple",
    "ic": "ice cavern",
    "gs": "gold skulltula token",
    "poh": "piece of heart heart piece",
}

_AREA_REVERSE_ALIASES: Dict[str, str] = {
    "lon lon ranch": "llr lonlon lonlonranch ranch",
    "lake hylia": "lh lakehylia",
    "hyrule field": "hf hyrulefield",
    "kokiri forest": "kf kokiriforest",
    "lost woods": "lw lostwoods",
    "sacred forest meadow": "sfm",
    "kakariko village": "kak kakariko",
    "graveyard": "gy",
    "death mountain trail": "dmt",
    "death mountain crater": "dmc",
    "goron city": "gc",
    "zora river": "zr zoras river",
    "zora domain": "zd zoras domain",
    "zora fountain": "zf zoras fountain",
    "gerudo valley": "gv",
    "gerudo fortress": "gf thieves hideout",
    "gerudo training ground": "gtg",
    "haunted wasteland": "hw wasteland",
    "desert colossus": "colossus",
    "hyrule castle": "hc",
    "temple of time": "tot",
    "outside ganon's castle": "ogc outside ganons castle",
    "deku tree": "dt",
    "dodongo's cavern": "dc dodongos cavern",
    "jabu-jabu's belly": "jabu jabu jabus belly",
    "bottom of the well": "botw well",
    "forest temple": "fot",
    "fire temple": "fit",
    "water temple": "wt",
    "spirit temple": "spt",
    "shadow temple": "sht",
    "ice cavern": "ic",
    "ganon's castle": "ganons castle",
}

_PUNCT_CLEAN_RE = re.compile(r"['’`_\-()/.,:\[\]]+")


def _norm_search_words(text: str) -> str:
    return " ".join(_PUNCT_CLEAN_RE.sub(" ", text.casefold()).split())


def effective_check_area(chk: Dict[str, Any]) -> str:
    """Resolve seamless 2026 remake sub-areas (Lon Lon Ranch / Lake Hylia inside HyruleField)."""
    raw_area = str(chk.get("area") or chk.get("region") or "").strip()
    mapped = shown_region(raw_area) if raw_area else ""
    if mapped and mapped != raw_area:
        raw_area = mapped
    low_area = raw_area.casefold()
    lbl = str(chk.get("label") or chk.get("name") or "").strip()
    low_lbl = lbl.casefold()
    cid = str(chk.get("id") or "").strip().casefold()
    if low_area == "hyrule field":
        if low_lbl.startswith(("llr ", "llr_", "lon lon ")) or "lonlon" in cid:
            return "Lon Lon Ranch"
        if low_lbl.startswith(("lh ", "lh_", "lake hylia")):
            return "Lake Hylia"
    return raw_area


def check_matches_search(
    query: str,
    label: str,
    area: str,
    check_id: str = "",
    extra_text: str = "",
) -> bool:
    """Match check search queries across full names, OoT abbreviations (LLR/LH/KF/SFM/GS/PoH…), and spacing."""
    q_norm = _norm_search_words(query)
    if not q_norm:
        return True
    lbl_norm = _norm_search_words(label)
    area_norm = _norm_search_words(area)
    extra_norm = _norm_search_words(extra_text)
    area_low = area.strip().casefold()
    raw_cid = str(check_id or "")
    if area_low != "hyrule field" and raw_cid.casefold().startswith("hyrulefield#"):
        raw_cid = raw_cid.split("#", 1)[1]
    cid_norm = _norm_search_words(raw_cid)

    extra_parts: List[str] = []
    if area_low in _AREA_REVERSE_ALIASES:
        extra_parts.append(_AREA_REVERSE_ALIASES[area_low])
    for w in lbl_norm.split():
        alias = _CHECK_TOKEN_ALIASES.get(w)
        if alias:
            extra_parts.append(alias)

    blob = " ".join(p for p in (lbl_norm, area_norm, extra_norm, cid_norm, *extra_parts) if p)
    if q_norm in blob:
        return True
    blob_words = blob.split()
    q_tokens = q_norm.split()
    used_indices: set[int] = set()
    all_matched = True
    for tok in q_tokens:
        hit_idx = next(
            (
                idx
                for idx, bw in enumerate(blob_words)
                if idx not in used_indices and (bw.startswith(tok) or (len(tok) >= 4 and tok in bw))
            ),
            None,
        )
        if hit_idx is None:
            all_matched = False
            break
        used_indices.add(hit_idx)
    if all_matched:
        return True
    q_compact = "".join(q_tokens)
    blob_compact = blob.replace(" ", "")
    return bool(q_compact and len(q_compact) >= 4 and q_compact in blob_compact)


_ZONE_BAR_CACHE: Dict[Tuple[int, int], QIcon] = {}


def _zone_bar_icon(done: int, total: int, width: int = 48, height: int = 8) -> QIcon:
    """Cached rounded progress bar drawn before each zone name."""
    filled = round(width * done / total) if total else 0
    if done and not filled:
        filled = 1
    key = (filled, width)
    cached = _ZONE_BAR_CACHE.get(key)
    if cached is not None:
        return cached
    pm = QPixmap(width, height)
    pm.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pm)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(COLORS["track_off"]))
    painter.drawRoundedRect(0, 0, width, height, 4, 4)
    if filled > 0:
        painter.setBrush(QColor(COLORS["green"]))
        painter.drawRoundedRect(0, 0, max(4, min(width, filled)), height, 4, 4)
    painter.end()
    icon = QIcon(pm)
    _ZONE_BAR_CACHE[key] = icon
    return icon


class _FilterChip(QFrame):
    clicked = Signal(str)

    def __init__(self, key: str, label: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.key = key
        self._active = False
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 7, 12, 8)
        lay.setSpacing(1)

        self.count_lbl = QLabel("–", self)
        self.count_lbl.setObjectName("CardHeading")
        lay.addWidget(self.count_lbl)

        mark = STATE_MARKS.get(key, "")
        display = f"{mark}  {label}" if mark else label
        self.name_lbl = QLabel(display, self)
        self.name_lbl.setObjectName("SmallLabel")
        if key in STATE_COLORS:
            self.name_lbl.setStyleSheet(f"color: {STATE_COLORS[key]}; font-size: 9pt; font-weight: 600; background: transparent;")
        lay.addWidget(self.name_lbl)

        self.set_active(False)

    def set_count(self, value: str) -> None:
        self.count_lbl.setText(value)

    def set_active(self, active: bool) -> None:
        self._active = bool(active)
        if active:
            self.setStyleSheet(
                "_FilterChip { background-color: " + COLORS["sidebar"] + "; "
                "border: 1px solid " + COLORS["sidebar"] + "; border-radius: 8px; }"
            )
            self.count_lbl.setStyleSheet("color: #f4eedc; font-size: 12pt; font-weight: 700; background: transparent;")
            self.name_lbl.setStyleSheet("color: " + COLORS["gold"] + "; font-size: 9pt; font-weight: 600; background: transparent;")
        else:
            self.setStyleSheet(
                "_FilterChip { background-color: " + COLORS["field"] + "; "
                "border: 1px solid " + COLORS["line"] + "; border-radius: 8px; }"
            )
            self.count_lbl.setStyleSheet("color: " + COLORS["text"] + "; font-size: 12pt; font-weight: 600; background: transparent;")
            fg = STATE_COLORS.get(self.key, COLORS["muted"])
            self.name_lbl.setStyleSheet(f"color: {fg}; font-size: 9pt; font-weight: 600; background: transparent;")

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.key)
        super().mousePressEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.clicked.emit(self.key)
            event.accept()
            return
        super().keyPressEvent(event)


class _TrackerRefreshThread(QThread):
    finished_refresh = Signal(object, object, str)

    def __init__(self, session: TrackerSession, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._session = session

    def run(self) -> None:
        try:
            details = self._session.refresh()
            self.finished_refresh.emit(self._session, details, "")
        except Exception as exc:
            self.finished_refresh.emit(self._session, None, str(exc))


class _TrackerPopoutDialog(QDialog):
    def __init__(self, fonts: FontsQt, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("OoT Randomizer — Tracker")
        self.resize(520, 620)
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        self.setObjectName("ShellContent")
        self.setStyleSheet(build_shell_stylesheet(fonts))

        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.setSpacing(8)

        self.header_lbl = QLabel("Available locations", self)
        self.header_lbl.setObjectName("CardHeading")
        lay.addWidget(self.header_lbl)

        self.tree = QTreeWidget(self)
        self.tree.setColumnCount(3)
        self.tree.setHeaderLabels(["Zone / location", "State", "Type"])
        self.tree.setAlternatingRowColors(True)
        self.tree.setTextElideMode(Qt.TextElideMode.ElideRight)
        hdr = self.tree.header()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        hdr.resizeSection(1, 90)
        hdr.resizeSection(2, 110)
        lay.addWidget(self.tree, 1)


class TrackerPageQt(QWidget):
    tracker_updated = Signal()
    live_party_snapshot = Signal(dict, str)

    def __init__(
        self,
        state: QtAppState,
        fonts: FontsQt,
        *,
        on_open_setup: Callable[[], None],
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.state = state
        self.fonts = fonts
        self._on_open_setup = on_open_setup
        self._filter = "all"
        self._view = "locations"
        self._all_checks: List[Dict[str, Any]] = []
        self._refresh_worker: Optional[_TrackerRefreshThread] = None
        self._last_signature: Any = None
        self._zone_open: Dict[str, bool] = {}
        self._souls_open: Dict[str, bool] = {}
        self._trophies_open: Dict[str, bool] = {}
        self._keys_shown: Any = None
        self._souls_shown: Any = None
        self._trophies_shown: Any = None
        self._notice_key: Optional[str] = None
        self._popout: Optional[_TrackerPopoutDialog] = None
        self._hud: Any = None
        self._dungeon_hud: Any = None
        self._stats_hud: Any = None
        self._area_hud: Any = None
        self._sticky_hud: Any = None
        self._last_hud_sig: Any = None

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)

        # Top connection bar
        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.sync_dot = StatusDot("off", self)
        bar.addWidget(self.sync_dot)

        self.conn_lbl = QLabel(self.state.connection_status, self)
        self.conn_lbl.setWordWrap(True)
        bar.addWidget(self.conn_lbl, 1)

        change_btn = QPushButton("Change", self)
        change_btn.setObjectName("LinkButton")
        change_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        change_btn.clicked.connect(self._on_open_setup)
        bar.addWidget(change_btn)

        self.hud_btn = QPushButton("In-game overlay", self)
        self.hud_btn.setObjectName("LinkButton")
        self.hud_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.hud_btn.clicked.connect(self._toggle_hud)
        bar.addWidget(self.hud_btn)

        pop_btn = QPushButton("Pop-out window", self)
        pop_btn.setObjectName("LinkButton")
        pop_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        pop_btn.clicked.connect(self._toggle_popout)
        bar.addWidget(pop_btn)
        lay.addLayout(bar)

        # Main card
        card = QFrame(self)
        card.setObjectName("Card")
        c_lay = QVBoxLayout(card)
        c_lay.setContentsMargins(20, 16, 20, 16)
        c_lay.setSpacing(10)

        # Mismatched-save / missing-save inline banner host (v0.8.5)
        self._notice_host = QWidget(card)
        self._notice_lay = QVBoxLayout(self._notice_host)
        self._notice_lay.setContentsMargins(0, 0, 0, 2)
        self._notice_lay.setSpacing(0)
        self._notice_host.hide()
        c_lay.addWidget(self._notice_host)

        # View switch (Locations / Keys / Souls / Trophies) + Search row
        top_row = QHBoxLayout()
        top_row.setSpacing(10)

        self.view_switch = Segmented(
            [
                ("locations", "Locations"),
                ("keys", "Keys"),
                ("souls", "Souls"),
                ("trophies", "Trophies"),
            ],
            self.set_tracker_view,
            value="locations",
            parent=card,
        )
        self.view_switch.set_choice_visible("keys", False)
        self.view_switch.set_choice_visible("souls", False)
        self.view_switch.set_choice_visible("trophies", False)
        top_row.addWidget(self.view_switch)
        top_row.addStretch(1)

        self.search_edit = QLineEdit(card)
        self.search_edit.setPlaceholderText("Search a location, a reward…")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setFixedWidth(240)
        self.search_edit.textChanged.connect(self.render_tracker)
        top_row.addWidget(self.search_edit)
        c_lay.addLayout(top_row)

        # 5 Filter counters + Show unshuffled toggle (visible in Locations view)
        self._filters_host = QWidget(card)
        self._filters_host.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        f_row = QHBoxLayout(self._filters_host)
        f_row.setContentsMargins(0, 0, 0, 0)
        f_row.setSpacing(6)
        self._chips: Dict[str, _FilterChip] = {}
        for key, label in (
            ("available", "Available"),
            ("blocked", "Blocked"),
            ("unknown", "Unknown"),
            ("done", "Done"),
            ("all", "All"),
        ):
            chip = _FilterChip(key, label, self._filters_host)
            chip.clicked.connect(self.set_filter)
            f_row.addWidget(chip)
            self._chips[key] = chip
        f_row.addStretch(1)

        self.show_unshuffled_cb = QCheckBox("Show unshuffled checks", self._filters_host)
        self.show_unshuffled_cb.setCursor(Qt.CursorShape.PointingHandCursor)
        self.show_unshuffled_cb.setToolTip(
            "Include checks that this seed left at their vanilla item (e.g. unshuffled shop shelves or NPC gifts)."
        )
        self.show_unshuffled_cb.setChecked(bool(getattr(self.state, "show_unshuffled", False)))
        self.show_unshuffled_cb.toggled.connect(self._on_toggle_unshuffled)
        f_row.addWidget(self.show_unshuffled_cb)
        c_lay.addWidget(self._filters_host)

        # Empty state label
        self.empty_lbl = QLabel(
            "No game open. Create a seed in New seed, or open one from Home.",
            card,
        )
        self.empty_lbl.setObjectName("MutedLabel")
        self.empty_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_lbl.setContentsMargins(20, 48, 20, 48)
        c_lay.addWidget(self.empty_lbl, 1)

        # Views stack: Locations, Keys, Souls, Trophies
        self._views_stack = QStackedWidget(card)

        # Locations Tree (1040px-fitted columns with ellipsis)
        self.tree = QTreeWidget(self._views_stack)
        self.tree.setColumnCount(4)
        self.tree.setHeaderLabels(["Zone / location", "State", "Reward", "Type"])
        self.tree.setAlternatingRowColors(True)
        self.tree.setRootIsDecorated(True)
        self.tree.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.tree.itemDoubleClicked.connect(self._on_item_double_clicked)
        hdr = self.tree.header()
        hdr.setStretchLastSection(False)
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.Interactive)
        hdr.resizeSection(1, 108)
        hdr.resizeSection(3, 118)
        self._views_stack.addWidget(self.tree)

        # Keys Tree
        self.keys_tree = QTreeWidget(self._views_stack)
        self.keys_tree.setColumnCount(5)
        self.keys_tree.setHeaderLabels(["Dungeon", "Small keys", "Boss key", "Map", "Compass"])
        self.keys_tree.setAlternatingRowColors(True)
        self.keys_tree.setRootIsDecorated(False)
        self.keys_tree.setTextElideMode(Qt.TextElideMode.ElideRight)
        khdr = self.keys_tree.header()
        khdr.setStretchLastSection(False)
        khdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        khdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        khdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Interactive)
        khdr.setSectionResizeMode(3, QHeaderView.ResizeMode.Interactive)
        khdr.setSectionResizeMode(4, QHeaderView.ResizeMode.Interactive)
        khdr.resizeSection(1, 130)
        khdr.resizeSection(2, 95)
        khdr.resizeSection(3, 80)
        khdr.resizeSection(4, 95)
        self._views_stack.addWidget(self.keys_tree)

        # Souls Tree
        self.souls_tree = QTreeWidget(self._views_stack)
        self.souls_tree.setColumnCount(2)
        self.souls_tree.setHeaderLabels(["Zone / soul", "State"])
        self.souls_tree.setAlternatingRowColors(True)
        self.souls_tree.setRootIsDecorated(True)
        self.souls_tree.setTextElideMode(Qt.TextElideMode.ElideRight)
        shdr = self.souls_tree.header()
        shdr.setStretchLastSection(False)
        shdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        shdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        shdr.resizeSection(1, 130)
        self._views_stack.addWidget(self.souls_tree)

        # Dream World Hall of Fallen Foes Trophies Tree
        self.trophies_tree = QTreeWidget(self._views_stack)
        self.trophies_tree.setColumnCount(4)
        self.trophies_tree.setHeaderLabels(["Gallery / statue", "State", "Kills", "Main locations"])
        self.trophies_tree.setAlternatingRowColors(True)
        self.trophies_tree.setRootIsDecorated(True)
        self.trophies_tree.setTextElideMode(Qt.TextElideMode.ElideRight)
        thdr = self.trophies_tree.header()
        thdr.setStretchLastSection(False)
        thdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        thdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        thdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Interactive)
        thdr.setSectionResizeMode(3, QHeaderView.ResizeMode.Interactive)
        thdr.resizeSection(1, 115)
        thdr.resizeSection(2, 75)
        thdr.resizeSection(3, 210)
        self._views_stack.addWidget(self.trophies_tree)

        self._views_stack.hide()
        c_lay.addWidget(self._views_stack, 1)

        # Footer row
        foot = QHBoxLayout()
        self.summary_lbl = QLabel("Open a seed to show its locations.", card)
        self.summary_lbl.setObjectName("SmallLabel")
        foot.addWidget(self.summary_lbl, 1)

        exp_btn = QPushButton("Expand all", card)
        exp_btn.setObjectName("LinkButton")
        exp_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        exp_btn.clicked.connect(lambda: self._set_all_expanded(True))
        foot.addWidget(exp_btn)

        col_btn = QPushButton("Collapse all", card)
        col_btn.setObjectName("LinkButton")
        col_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        col_btn.clicked.connect(lambda: self._set_all_expanded(False))
        foot.addWidget(col_btn)

        self.hud_options_btn = QPushButton("Overlay options…", card)
        self.hud_options_btn.setObjectName("LinkButton")
        self.hud_options_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.hud_options_btn.setToolTip("Choose which rows and counters appear on the in-game overlay")
        self.hud_options_btn.clicked.connect(self._open_overlay_options)
        foot.addWidget(self.hud_options_btn)

        self.state.hud_sections_changed.connect(self._sync_hud_section_cbs)
        self.state.hud_sections_changed.connect(self._sync_dungeon_hud_visibility)
        self._sync_hud_section_cbs()
        c_lay.addLayout(foot)

        status_row = QHBoxLayout()
        status_row.setContentsMargins(0, 0, 0, 0)
        self.hud_status_lbl = QLabel("", card)
        self.hud_status_lbl.setObjectName("SmallLabel")
        status_row.addWidget(self.hud_status_lbl, 1)
        self.hud_dot_legend_lbl = QLabel(
            "Overlay dot: <span style='color:#5ce08e;'>●</span> Green = live RAM (instant) "
            "· <span style='color:#e0b84c;'>●</span> Yellow = save file (updates on save)",
            card,
        )
        self.hud_dot_legend_lbl.setObjectName("SmallLabel")
        self.hud_dot_legend_lbl.setTextFormat(Qt.TextFormat.RichText)
        status_row.addWidget(self.hud_dot_legend_lbl)
        c_lay.addLayout(status_row)

        lay.addWidget(card, 1)

        self._last_mirror_sig = None
        self._was_live_connected = False
        self._last_disk_save_sig = None

        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(1500)
        self._poll_timer.timeout.connect(self._tick)
        self._poll_timer.start()

        self.set_filter("all")

    def _without_twins(self) -> List[Dict[str, Any]]:
        rows = list(self._all_checks or [])
        if not rows:
            return []
        merged = check_twins.same_rule(check_twins.merge(rows, check_twins.Twins().find(rows)))
        if not self.show_unshuffled_cb.isChecked():
            merged = [row for row in merged if row.get("randomized", True)]
        out: List[Dict[str, Any]] = []
        for row in merged:
            eff_reg = effective_check_area(row)
            if eff_reg and eff_reg != row.get("region"):
                out.append(dict(row, region=eff_reg))
            else:
                out.append(row)
        return out

    def _relink_twins(self) -> None:
        self.state.current_checks = self._without_twins()
        tracker = self.state.tracker
        if tracker is not None:
            tracker.twins = {row["id"]: row["twin"] for row in self.state.current_checks if row.get("twin")}
            self.state.check_states = {
                chk["id"]: tracker.check_state(chk["id"]) for chk in self.state.current_checks
            }
        self._last_hud_sig = None

    def _on_toggle_unshuffled(self, checked: bool) -> None:
        if hasattr(self.state, "set_show_unshuffled"):
            self.state.set_show_unshuffled(bool(checked))
        self._relink_twins()
        self.render_tracker()
        if self._hud is not None and self._hud.enabled:
            self._update_hud(self.state.check_states)

    def _open_overlay_options(self) -> None:
        from oot_rando.gui_qt.overlay_options_dialog_qt import OverlayOptionsDialog
        dlg = OverlayOptionsDialog(self.state, self.fonts, parent=self.window())
        dlg.exec()

    def _sync_hud_section_cbs(self) -> None:
        sec_map = self.state.hud_sections_dict() if hasattr(self.state, "hud_sections_dict") else {}
        total = len(sec_map)
        enabled_n = sum(1 for v in sec_map.values() if v)
        bg_op = max(0, min(90, int(getattr(self.state, "hud_bg_opacity", 0) or 0)))
        if total and enabled_n < total:
            self.hud_options_btn.setText(f"Overlay options ({enabled_n}/{total})…")
        else:
            self.hud_options_btn.setText("Overlay options…")
        self.hud_options_btn.setToolTip(
            f"Configure in-game overlay elements ({enabled_n}/{total} optional elements shown · Bg {bg_op}%)"
        )

    def set_filter(self, key: str) -> None:
        if key in ("keys", "souls", "trophies"):
            self.set_tracker_view(key)
            return
        if key not in self._chips:
            return
        self._filter = key
        for k, chip in self._chips.items():
            chip.set_active(k == key)
        self.set_tracker_view("locations")

    def set_tracker_view(self, view: str) -> None:
        self._view = view
        self.view_switch.set_value(view)
        self._filters_host.setVisible(view == "locations")
        if view == "keys":
            self._views_stack.setCurrentWidget(self.keys_tree)
        elif view == "souls":
            self._views_stack.setCurrentWidget(self.souls_tree)
        elif view == "trophies":
            self._views_stack.setCurrentWidget(self.trophies_tree)
        else:
            self._views_stack.setCurrentWidget(self.tree)
        self.render_tracker()

    def _pick_another_save(self) -> None:
        initial = str(Path(self.state.save_path).parent) if self.state.save_path else ""
        chosen = native_dialogs.ask_open_file(
            title="Choose a save file",
            initialdir=initial,
            filetypes=[("Save files", "*.sav *.bin *.*")],
            qt_parent=self,
        )
        if chosen:
            self.state.set_auto_save(False)
            self.state.set_save_path(chosen)
            self.load_tracker()

    def _clear_tracker_notice(self) -> None:
        while self._notice_lay.count():
            item = self._notice_lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        self._notice_host.hide()

    def _update_tracker_notice(self) -> None:
        tracker = self.state.tracker
        link = getattr(tracker, "link", None) if tracker is not None else None
        key = "other" if link == "other" else ("none" if link == "none" and not self.state.save_path else None)
        if key == self._notice_key:
            return
        self._notice_key = key
        self._clear_tracker_notice()
        if key is None:
            return
        if key == "other":
            title = "This save belongs to another seed"
            text = (
                "Every location stays Unknown until the tracker reads a save of this seed. "
                "Start a new game with this seed and save once, or pick the right save."
            )
        else:
            title = "No save of this seed yet"
            text = "Start a new game with this seed and save once: the tracker finds the save by itself."
        banner = Notice(
            "warn",
            title,
            text=text,
            actions=[
                ("Pick another save…", self._pick_another_save),
                ("Open Setup", self._on_open_setup),
            ],
            on_close=self._notice_host.hide,
            parent=self._notice_host,
        )
        self._notice_lay.addWidget(banner)
        self._notice_host.show()

    def load_tracker(self, manual_directory: Optional[Path] = None) -> None:
        self.state.tracker = None
        self._all_checks = []
        self.state.current_checks = []
        self.state.check_states = {}
        self.state.tracker_counts = None
        self._last_signature = None
        self._last_mirror_sig = None
        self._was_live_connected = False
        self._last_disk_save_sig = None
        self._keys_shown = None
        self._souls_shown = None
        self._trophies_shown = None
        self._notice_key = None
        self._clear_tracker_notice()
        if not self.state.artifact:
            self.state.connection_status = "Tracker not connected"
            self.conn_lbl.setText(self.state.connection_status)
            self.sync_dot.set_state("off")
            self.render_tracker()
            self.state.state_changed.emit()
            return
        try:
            _manifest, catalog = read_artifact(self.state.artifact)
            self._all_checks = list(catalog.get("checks") or [])
            live = live_memory.LiveGameData() if live_memory.supported() else None
            session = TrackerSession(
                self.state.artifact,
                self.state.slot or "My game",
                save_path=self.state.save_path or "",
                live=live,
                manual_directory=manual_directory,
            )
            self.state.tracker = session
            self._relink_twins()
            self.refresh_tracker()
        except Exception as exc:
            self.state.connection_status = "Tracker error: " + str(exc)
            self.conn_lbl.setText(self.state.connection_status)
            self.sync_dot.set_state("warn")
            self.render_tracker()
            self.state.state_changed.emit()

    def _tick(self) -> None:
        if self.state.tracker is None:
            if self._hud is not None and self._hud.enabled:
                self._update_hud()
            return
        if self.state.auto_save:
            self.state.follow_newest_save()
        cur_save = self.state.save_path or ""
        if str(self.state.tracker.save_path or "") != cur_save:
            self.state.tracker.save_path = Path(cur_save) if cur_save else ""
        self.refresh_tracker()

    def refresh_tracker(self) -> None:
        tracker = self.state.tracker
        if tracker is None:
            return
        if self._refresh_worker is not None and self._refresh_worker.isRunning():
            return
        self._refresh_worker = _TrackerRefreshThread(tracker, self)
        self._refresh_worker.finished_refresh.connect(self._on_refresh_done)
        self._refresh_worker.start()

    def _on_refresh_done(self, tracker: Any, details: Any, error: str) -> None:
        if tracker is not self.state.tracker:
            return
        if error:
            self.state.connection_status = "Reading paused: " + error + " — retrying automatically."
            self.conn_lbl.setText(self.state.connection_status)
            self.sync_dot.set_state("warn")
            return

        info = details or {}
        label = str(info.get("status") or "At the latest save")
        when = str(info.get("updated_at") or "")
        self.state.connection_status = label + (" · " + when if when else "")
        self.conn_lbl.setText(self.state.connection_status)
        live_ok = bool(getattr(tracker, "live_connected", False))
        link = getattr(tracker, "link", None)
        linked = link == "linked"
        self.sync_dot.set_state("ok" if (linked or live_ok) else "warn")
        self._update_tracker_notice()

        want_ms = 500 if ((self._hud is not None and self._hud.enabled) or live_ok) else 1500
        if self._poll_timer.interval() != want_ms:
            self._poll_timer.setInterval(want_ms)

        states = {chk["id"]: tracker.check_state(chk["id"]) for chk in self.state.current_checks}
        sig = (
            tuple((cid, tuple(sorted(st.items()))) for cid, st in states.items()),
            link,
        )
        if sig != self._last_signature:
            self._last_signature = sig
            self.state.check_states = states
            self.render_tracker()
            self.state.state_changed.emit()
        else:
            self._render_keys()
            self._render_souls()
            self._render_trophies()
            self._place_view_tabs()

        inv, _readable, _tracked = tracker.inventory()
        keys = tracker.keys()
        mirror_sig = (sig, tuple(sorted(inv.items())), tuple(str(k) for k in keys), live_ok)
        disk_sig = None
        if self.state.save_path and Path(self.state.save_path).is_file():
            try:
                sp = Path(self.state.save_path)
                st_info = sp.stat()
                disk_sig = (str(sp), st_info.st_mtime_ns, st_info.st_size)
            except OSError:
                disk_sig = None
        was_live = self._was_live_connected
        self._was_live_connected = live_ok
        prev_disk = self._last_disk_save_sig
        self._last_disk_save_sig = disk_sig
        if getattr(tracker, "_observed", False) and hasattr(tracker, "party_card_summary"):
            card_summary = tracker.party_card_summary()
            if disk_sig is not None:
                card_summary["base_save_mtime_ns"] = disk_sig[1]
            if was_live and not live_ok:
                self._last_mirror_sig = mirror_sig
                self.tracker_updated.emit()
                self.live_party_snapshot.emit(card_summary, "run_end")
                QTimer.singleShot(650, self._tick)
            elif prev_disk is not None and disk_sig is not None and disk_sig != prev_disk:
                self._last_mirror_sig = mirror_sig
                self.tracker_updated.emit()
                self.live_party_snapshot.emit(card_summary, "save")
            elif mirror_sig != self._last_mirror_sig:
                self._last_mirror_sig = mirror_sig
                self.tracker_updated.emit()
                self.live_party_snapshot.emit(card_summary, "live")
        elif mirror_sig != self._last_mirror_sig:
            self._last_mirror_sig = mirror_sig
            self.tracker_updated.emit()

        if self._hud is not None and self._hud.enabled:
            self._update_hud(states)

    def _save_expanded_zones(self) -> None:
        for i in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(i)
            reg = top.data(0, Qt.ItemDataRole.UserRole)
            if isinstance(reg, str):
                self._zone_open[reg] = top.isExpanded()
        for i in range(self.souls_tree.topLevelItemCount()):
            top = self.souls_tree.topLevelItem(i)
            reg = top.data(0, Qt.ItemDataRole.UserRole)
            if isinstance(reg, str):
                self._souls_open[reg] = top.isExpanded()
        for i in range(self.trophies_tree.topLevelItemCount()):
            top = self.trophies_tree.topLevelItem(i)
            reg = top.data(0, Qt.ItemDataRole.UserRole)
            if isinstance(reg, str):
                self._trophies_open[reg] = top.isExpanded()

    def _set_all_expanded(self, expanded: bool) -> None:
        if self._view == "souls":
            for i in range(self.souls_tree.topLevelItemCount()):
                top = self.souls_tree.topLevelItem(i)
                top.setExpanded(expanded)
                reg = top.data(0, Qt.ItemDataRole.UserRole)
                if isinstance(reg, str):
                    self._souls_open[reg] = expanded
            return
        if self._view == "trophies":
            for i in range(self.trophies_tree.topLevelItemCount()):
                top = self.trophies_tree.topLevelItem(i)
                top.setExpanded(expanded)
                reg = top.data(0, Qt.ItemDataRole.UserRole)
                if isinstance(reg, str):
                    self._trophies_open[reg] = expanded
            return
        for i in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(i)
            top.setExpanded(expanded)
            reg = top.data(0, Qt.ItemDataRole.UserRole)
            if isinstance(reg, str):
                self._zone_open[reg] = expanded

    def _render_keys(self) -> None:
        tracker = self.state.tracker
        dungeons = tracker.dungeon_items() if tracker and hasattr(tracker, "dungeon_items") else []
        if not dungeons and tracker and hasattr(tracker, "keys"):
            dungeons = [
                {"dungeon": d, "small": s, "boss": b, "map": None, "compass": None, "keyring_collected": False, "complete": (s is None or s[0] >= s[1]) and b is not False}
                for d, s, b in tracker.keys()
            ]
        small = [row["small"] for row in dungeons if row.get("small")]
        found, total = sum(s[0] for s in small), sum(s[1] for s in small)
        self.view_switch.set_choice_text("keys", f"Keys  {found}/{total}" if small else "Keys")
        if not dungeons:
            self._keys_shown = None
            self.keys_tree.clear()
            return
        if dungeons == self._keys_shown and self.keys_tree.topLevelItemCount() > 0:
            return
        self._keys_shown = dungeons
        self.keys_tree.clear()
        done_brush = QBrush(QColor(STATE_COLORS["available"]))
        for row in dungeons:
            sm = row.get("small")
            ring_tag = " (Ring)" if row.get("keyring_collected") else ""
            sm_txt = f"{sm[0]} / {sm[1]}{ring_tag}" if sm else "—"
            boss = row.get("boss")
            boss_txt = "—" if boss is None else ("Yes" if boss else "No")
            mp = row.get("map")
            mp_txt = "—" if mp is None else ("Yes" if mp else "No")
            cp = row.get("compass")
            cp_txt = "—" if cp is None else ("Yes" if cp else "No")
            item = QTreeWidgetItem([str(row.get("dungeon", "")), sm_txt, boss_txt, mp_txt, cp_txt])
            if row.get("complete"):
                for col in range(5):
                    item.setForeground(col, done_brush)
            self.keys_tree.addTopLevelItem(item)

    def _render_souls(self) -> None:
        tracker = self.state.tracker
        zones = tracker.souls() if tracker and hasattr(tracker, "souls") else []
        owned = {name for _, entries in zones for name, has in entries if has}
        names = {name for _, entries in zones for name, _ in entries}
        self.view_switch.set_choice_text("souls", f"Souls  {len(owned)}/{len(names)}" if names else "Souls")
        if not zones:
            self._souls_shown = None
            self.souls_tree.clear()
            return
        if zones == self._souls_shown and self.souls_tree.topLevelItemCount() > 0:
            return
        self._save_expanded_zones()
        self._souls_shown = zones
        self.souls_tree.clear()
        owned_brush = QBrush(QColor(STATE_COLORS["available"]))
        missing_brush = QBrush(QColor(STATE_COLORS["blocked"]))
        for zone, entries in zones:
            cnt = sum(1 for _, has in entries if has)
            node = QTreeWidgetItem([str(zone), f"{cnt} / {len(entries)}"])
            node.setData(0, Qt.ItemDataRole.UserRole, str(zone))
            node.setIcon(0, _zone_bar_icon(cnt, len(entries)))
            self.souls_tree.addTopLevelItem(node)
            node.setExpanded(self._souls_open.get(str(zone), False))
            for name, has in entries:
                child = QTreeWidgetItem([str(name), "Found" if has else "Missing"])
                brush = owned_brush if has else missing_brush
                child.setForeground(0, brush)
                child.setForeground(1, brush)
                node.addChild(child)

    def _render_trophies(self) -> None:
        tracker = self.state.tracker
        report = tracker.dream_trophies() if tracker and hasattr(tracker, "dream_trophies") else None
        if not isinstance(report, dict) or not report.get("total"):
            self._trophies_shown = None
            self.trophies_tree.clear()
            return
        unlocked = int(report.get("unlocked", 0) or 0)
        total = int(report.get("total", 0) or 0)
        self.view_switch.set_choice_text("trophies", f"Trophies  {unlocked}/{total}")
        query = self.search_edit.text().strip()
        entries = list(report.get("entries") or ())
        sig = (unlocked, total, tuple((e["id"], bool(e.get("unlocked")), int(e.get("kills", 0) or 0)) for e in entries), query)
        if sig == self._trophies_shown and self.trophies_tree.topLevelItemCount() > 0:
            return
        self._save_expanded_zones()
        self._trophies_shown = sig
        self.trophies_tree.clear()
        owned_brush = QBrush(QColor(STATE_COLORS["available"]))
        prog_brush = QBrush(QColor(STATE_COLORS.get("partial", COLORS["gold"])))
        missing_brush = QBrush(QColor(STATE_COLORS["blocked"]))

        wing_order: List[str] = []
        entries_by_wing: Dict[str, List[Dict[str, Any]]] = {}
        for entry in entries:
            wkey = str(entry.get("wing") or "Gallery")
            if wkey not in entries_by_wing:
                wing_order.append(wkey)
                entries_by_wing[wkey] = []
            entries_by_wing[wkey].append(entry)

        for wkey in wing_order:
            all_wing = entries_by_wing[wkey]
            w_unlocked = sum(1 for e in all_wing if e.get("unlocked"))
            w_total = len(all_wing)
            shown_wing = all_wing
            if query:
                shown_wing = [
                    e for e in all_wing
                    if check_matches_search(
                        query,
                        str(e.get("name") or ""),
                        wkey,
                        str(e.get("id") or ""),
                        f"{e.get('category', '')} {e.get('locations_label', '')}",
                    )
                ]
                if not shown_wing:
                    continue
            node = QTreeWidgetItem([wkey, f"{w_unlocked} / {w_total}", "", ""])
            node.setData(0, Qt.ItemDataRole.UserRole, wkey)
            node.setIcon(0, _zone_bar_icon(w_unlocked, w_total))
            self.trophies_tree.addTopLevelItem(node)
            node.setExpanded(bool(query) or self._trophies_open.get(wkey, False))
            for e in shown_wing:
                is_done = bool(e.get("unlocked"))
                kills = int(e.get("kills", 0) or 0)
                partial_note = str(e.get("partial_note") or "")
                state_str = "Unlocked" if is_done else (partial_note or ("In progress" if kills > 0 else "Locked"))
                cat = str(e.get("category") or "")
                nm = str(e.get("name") or "")
                title = f"{nm}  ({cat})" if cat and cat != "Monster" else nm
                locs_lbl = str(e.get("locations_label") or "")
                child = QTreeWidgetItem([title, state_str, str(kills), locs_lbl])
                if locs_lbl:
                    child.setToolTip(3, locs_lbl)
                brush = owned_brush if is_done else (prog_brush if (kills > 0 or partial_note) else missing_brush)
                for col in range(4):
                    child.setForeground(col, brush)
                node.addChild(child)

    def _place_view_tabs(self) -> None:
        has_keys = bool(self._keys_shown)
        has_souls = bool(self._souls_shown)
        has_trophies = bool(self._trophies_shown)
        self.view_switch.set_choice_visible("keys", has_keys)
        self.view_switch.set_choice_visible("souls", has_souls)
        self.view_switch.set_choice_visible("trophies", has_trophies)
        if (
            (self._view == "keys" and not has_keys)
            or (self._view == "souls" and not has_souls)
            or (self._view == "trophies" and not has_trophies)
        ):
            self.set_tracker_view("locations")

    def render_tracker(self) -> None:
        tracker = self.state.tracker
        if tracker is None:
            self.tree.clear()
            self.keys_tree.clear()
            self.souls_tree.clear()
            self.trophies_tree.clear()
            self._views_stack.hide()
            self.empty_lbl.show()
            for chip in self._chips.values():
                chip.set_count("–")
            self.view_switch.set_choice_visible("keys", False)
            self.view_switch.set_choice_visible("souls", False)
            self.view_switch.set_choice_visible("trophies", False)
            self.summary_lbl.setText("Open a seed to show its locations.")
            return

        self._save_expanded_zones()
        self.empty_lbl.hide()
        self._views_stack.show()
        self.tree.clear()

        states = self.state.check_states or {
            chk["id"]: tracker.check_state(chk["id"]) for chk in self.state.current_checks
        }
        self.state.check_states = states

        total = len(self.state.current_checks)
        done_n = 0
        avail_n = 0
        blocked_n = 0
        unknown_n = 0
        zone_totals: Dict[str, List[int]] = {}
        for chk in self.state.current_checks:
            reg = str(chk.get("region") or "Other")
            zt = zone_totals.setdefault(reg, [0, 0])
            zt[1] += 1
            st = states.get(chk["id"], {})
            if st.get("completed"):
                done_n += 1
                zt[0] += 1
            elif st.get("access") == "available":
                avail_n += 1
            elif st.get("access") == "unknown":
                unknown_n += 1
            else:
                blocked_n += 1

        self.state.tracker_counts = {
            "total": total,
            "done": done_n,
            "available": avail_n,
            "blocked": blocked_n,
            "unknown": unknown_n,
        }
        self._chips["available"].set_count(str(avail_n))
        self._chips["blocked"].set_count(str(blocked_n))
        self._chips["unknown"].set_count(str(unknown_n))
        self._chips["done"].set_count(str(done_n))
        self._chips["all"].set_count(str(total))

        query = self.search_edit.text().strip()
        zone_nodes: Dict[str, QTreeWidgetItem] = {}
        shown = 0

        for chk in self.state.current_checks:
            cid = chk["id"]
            st = states.get(cid, {})
            completed = bool(st.get("completed"))
            access = str(st.get("access") or "unknown")
            tag = "done" if completed else access

            if self._filter == "available" and not (not completed and access == "available"):
                continue
            if self._filter == "blocked" and (completed or access in ("available", "unknown")):
                continue
            if self._filter == "unknown" and (completed or access != "unknown"):
                continue
            if self._filter == "done" and not completed:
                continue

            region = str(chk.get("region") or "Other")
            name = str(chk.get("name") or "") if chk.get("category") != "world_chests" else "Chest"
            reward = str(st.get("reward") or "") if completed else ""
            kind = TRACKER_KINDS.get(str(chk.get("category") or ""), "")
            if query and not check_matches_search(query, name, region, cid, extra_text=f"{reward} {kind}"):
                continue

            if region not in zone_nodes:
                z_done, z_tot = zone_totals.get(region, [0, 0])
                node = QTreeWidgetItem([region, f"{z_done} / {z_tot}", "", ""])
                node.setData(0, Qt.ItemDataRole.UserRole, region)
                node.setIcon(0, _zone_bar_icon(z_done, z_tot))
                self.tree.addTopLevelItem(node)
                node.setExpanded(bool(query) or self._zone_open.get(region, False))
                zone_nodes[region] = node

            mark = STATE_MARKS.get(tag, "")
            state_txt = f"{mark}  {STATE_LABELS.get(tag, tag)}" if mark else STATE_LABELS.get(tag, tag)
            child = QTreeWidgetItem([name, state_txt, reward, kind])
            child.setData(0, Qt.ItemDataRole.UserRole, ("check", cid))
            brush = QBrush(QColor(STATE_COLORS.get(tag, COLORS["text"])))
            for col in range(4):
                child.setForeground(col, brush)
            zone_nodes[region].addChild(child)
            shown += 1

        self.summary_lbl.setText(
            f"{done_n} / {total} completed · {avail_n} available · {shown} shown (double-click to toggle manual checks)"
        )
        self._render_keys()
        self._render_souls()
        self._render_trophies()
        self._place_view_tabs()
        self._update_popout(states)

    def _on_item_double_clicked(self, item: QTreeWidgetItem, _col: int) -> None:
        data = item.data(0, Qt.ItemDataRole.UserRole)
        if not (isinstance(data, tuple) and len(data) == 2 and data[0] == "check"):
            return
        tracker = self.state.tracker
        if tracker is None:
            return
        cid = data[1]
        try:
            if cid in tracker.manual.allowed:
                cur = bool(self.state.check_states.get(cid, {}).get("completed"))
                tracker.manual.set_completed(cid, not cur)
                self.refresh_tracker()
        except Exception:
            pass

    def _toggle_popout(self) -> None:
        if self._popout is not None and self._popout.isVisible():
            self._popout.close()
            self._popout = None
            return
        self._popout = _TrackerPopoutDialog(self.fonts, parent=self)
        self._update_popout(self.state.check_states)
        self._popout.show()

    def _update_popout(self, states: Dict[str, Dict[str, Any]]) -> None:
        if self._popout is None or not self._popout.isVisible():
            return
        tree = self._popout.tree
        tree.clear()
        zones: Dict[str, QTreeWidgetItem] = {}
        avail_count = 0
        for chk in self.state.current_checks:
            st = states.get(chk["id"], {})
            if st.get("completed") or st.get("access") != "available":
                continue
            region = str(chk.get("region") or "Other")
            name = str(chk.get("name") or "") if chk.get("category") != "world_chests" else "Chest"
            kind = TRACKER_KINDS.get(str(chk.get("category") or ""), "")
            if region not in zones:
                n = QTreeWidgetItem([region, "", ""])
                tree.addTopLevelItem(n)
                n.setExpanded(True)
                zones[region] = n
            c = QTreeWidgetItem([name, f"{STATE_MARKS['available']}  Available", kind])
            brush = QBrush(QColor(STATE_COLORS["available"]))
            for col in range(3):
                c.setForeground(col, brush)
            zones[region].addChild(c)
            avail_count += 1
        self._popout.header_lbl.setText("Available locations (" + str(avail_count) + ")")

    def _update_hud(self, states: Optional[Dict[str, Dict[str, Any]]] = None) -> None:
        if self._hud is None:
            return
        from oot_rando.tracker import game_overlay
        tracker = self.state.tracker
        if tracker is None:
            self._hud.update_model(game_overlay.overlay_model({}, set(), set(), [], {}), live_active=False)
            extra_none = []
            if self._hud.icons and getattr(self._hud.icons, "status", ""):
                extra_none.append(self._hud.icons.status)
            self.hud_status_lbl.setText(" · ".join([self._hud.status] + extra_none))
            return
        if states is None:
            states = {chk["id"]: tracker.check_state(chk["id"]) for chk in self.state.current_checks}
            self.state.check_states = states
        inv, readable, tracked = tracker.inventory()
        keys = tracker.keys()
        dungeons = tracker.dungeon_items() if hasattr(tracker, "dungeon_items") else None
        live_ok = bool(getattr(tracker, "live_connected", False))
        cur_area = tracker.current_area()[0] if hasattr(tracker, "current_area") else ""
        cur_age = getattr(tracker, "game_age", None) or ""
        avail_cnt = sum(1 for v in states.values() if not v.get("completed") and v.get("access") in ("available", "partial"))
        hud_sig = (tuple(sorted(inv.items())), tuple(str(k) for k in keys), tuple(str(d) for d in (dungeons or ())), len(states), sum(1 for v in states.values() if v.get("completed")), avail_cnt, cur_area, cur_age, live_ok)
        if hud_sig != self._last_hud_sig:
            self._last_hud_sig = hud_sig
            model = game_overlay.overlay_model(inv, readable, tracked, self.state.current_checks, states, keys, dungeon_items=dungeons, current_area=cur_area, current_age=cur_age)
            self._hud.update_model(model, live_active=live_ok)
            if self._dungeon_hud is not None:
                self._dungeon_hud.update_model(model, live_active=live_ok)
            if self._stats_hud is not None:
                self._stats_hud.update_model(model, live_active=live_ok)
            if self._area_hud is not None:
                self._area_hud.update_model(model, live_active=live_ok)
            if self._sticky_hud is not None:
                self._sticky_hud.update_model(model, live_active=live_ok)
        extra = []
        if self._hud.icons and getattr(self._hud.icons, "status", ""):
            extra.append(self._hud.icons.status)
        if live_ok:
            extra.append("real time: connected")
        elif getattr(tracker, "live_status", ""):
            extra.append("real time unavailable: " + str(tracker.live_status))
        self.hud_status_lbl.setText(" · ".join([self._hud.status] + extra))

    def _bind_aux_hud_to_main(self, aux_hud: Any) -> None:
        if self._hud is None or aux_hud is None:
            return
        if hasattr(self._hud, "register_aux_hud"):
            self._hud.register_aux_hud(aux_hud)
        aux_hud.auto_follow_game = self._hud.auto_follow_game
        aux_hud._sync_mode_btn()
        aux_hud._load_multimon_state()
        if not getattr(aux_hud, "_preferred_screen_name", None):
            main_scr = getattr(self._hud, "_bound_screen", None) or getattr(self._hud, "_preferred_screen_name", None)
            if isinstance(main_scr, str):
                aux_hud._preferred_screen_name = main_scr
            elif main_scr is not None:
                aux_hud._preferred_screen_name = main_scr.name()
                aux_hud._bound_screen = main_scr

    def _sync_dungeon_hud_visibility(self) -> None:
        want = (
            self._hud is not None
            and bool(getattr(self._hud, "enabled", False))
            and bool(getattr(self.state, "hud_show_keys", True))
            and str(getattr(self.state, "hud_dungeon_placement", "embedded")) == "separate"
        )
        if want:
            if self._dungeon_hud is None:
                from oot_rando.gui_qt.game_overlay_qt import QtDungeonHud
                self._dungeon_hud = QtDungeonHud(self.state, self.fonts)
                self._dungeon_hud.closed_hud.connect(lambda: self.state.set_hud_dungeon_placement("embedded"))
            self._bind_aux_hud_to_main(self._dungeon_hud)
            self._last_hud_sig = None
            self._update_hud()
            if not self._dungeon_hud.enabled:
                self._dungeon_hud.toggle()
            self._dungeon_hud._ensure_within_screen_bounds()
        elif self._dungeon_hud is not None and self._dungeon_hud.enabled:
            self._dungeon_hud.toggle()

        want_stats = (
            self._hud is not None
            and bool(getattr(self._hud, "enabled", False))
            and str(getattr(self.state, "hud_stats_placement", "embedded")) == "separate"
        )
        if want_stats:
            if self._stats_hud is None:
                from oot_rando.gui_qt.game_overlay_qt import QtStatsHud
                self._stats_hud = QtStatsHud(self.state, self.fonts)
                self._stats_hud.closed_hud.connect(lambda: self.state.set_hud_stats_placement("embedded"))
            self._bind_aux_hud_to_main(self._stats_hud)
            self._last_hud_sig = None
            self._update_hud()
            if not self._stats_hud.enabled:
                self._stats_hud.toggle()
            self._stats_hud._ensure_within_screen_bounds()
        elif self._stats_hud is not None and self._stats_hud.enabled:
            self._stats_hud.toggle()

        want_area = (
            self._hud is not None
            and bool(getattr(self._hud, "enabled", False))
            and bool(getattr(self.state, "hud_show_area_checks", False))
        )
        if want_area:
            if self._area_hud is None:
                from oot_rando.gui_qt.game_overlay_qt import QtAreaChecksHud
                self._area_hud = QtAreaChecksHud(self.state, self.fonts)
                self._area_hud.closed_hud.connect(lambda: self.state.set_hud_show_area_checks(False))
            self._bind_aux_hud_to_main(self._area_hud)
            self._last_hud_sig = None
            self._update_hud()
            if not self._area_hud.enabled:
                self._area_hud.toggle()
            self._area_hud._ensure_within_screen_bounds()
        elif self._area_hud is not None and self._area_hud.enabled:
            self._area_hud.toggle()

        want_sticky = (
            self._hud is not None
            and bool(getattr(self._hud, "enabled", False))
            and bool(getattr(self.state, "hud_show_sticky_notes", False))
        )
        if want_sticky:
            if self._sticky_hud is None:
                from oot_rando.gui_qt.game_overlay_qt import QtStickyNotesHud
                self._sticky_hud = QtStickyNotesHud(self.state, self.fonts)
                self._sticky_hud.closed_hud.connect(lambda: self.state.set_hud_show_sticky_notes(False))
            self._bind_aux_hud_to_main(self._sticky_hud)
            self._sticky_hud.sync_save_context()
            self._last_hud_sig = None
            self._update_hud()
            if not self._sticky_hud.enabled:
                self._sticky_hud.toggle()
            self._sticky_hud._ensure_within_screen_bounds()
        elif self._sticky_hud is not None and self._sticky_hud.enabled:
            self._sticky_hud.flush_note()
            self._sticky_hud.toggle()

    def _on_hud_closed(self) -> None:
        if self._dungeon_hud is not None and self._dungeon_hud.enabled:
            self._dungeon_hud.toggle()
        if self._stats_hud is not None and self._stats_hud.enabled:
            self._stats_hud.toggle()
        if self._area_hud is not None and self._area_hud.enabled:
            self._area_hud.toggle()
        if self._sticky_hud is not None and self._sticky_hud.enabled:
            self._sticky_hud.flush_note()
            self._sticky_hud.toggle()
        self.hud_btn.setText("In-game overlay")
        self._poll_timer.setInterval(2000)
        self.hud_status_lbl.setText("Overlay hidden")

    def close_overlays(self) -> None:
        if self._hud is not None:
            if self._hud.enabled:
                self._hud.toggle()
            self._hud.close()
        if self._dungeon_hud is not None:
            if self._dungeon_hud.enabled:
                self._dungeon_hud.toggle()
            self._dungeon_hud.close()
        if self._stats_hud is not None:
            if self._stats_hud.enabled:
                self._stats_hud.toggle()
            self._stats_hud.close()
        if self._area_hud is not None:
            if self._area_hud.enabled:
                self._area_hud.toggle()
            self._area_hud.close()
        if self._sticky_hud is not None:
            self._sticky_hud.flush_note()
            if self._sticky_hud.enabled:
                self._sticky_hud.toggle()
            self._sticky_hud.close()
        if self._popout is not None:
            self._popout.close()

    def ensure_hud_enabled(self) -> None:
        if self._hud is None or not bool(getattr(self._hud, "enabled", False)):
            self._toggle_hud()
        else:
            self._sync_dungeon_hud_visibility()

    def _toggle_hud(self) -> None:
        from oot_rando.gui_qt.game_overlay_qt import _HUD_PIXMAP_CACHE, QtGameHud
        from oot_rando.paths import state_dir
        from oot_rando.pc_port import is_port_folder
        from oot_rando.tracker import game_overlay
        if self._hud is None:
            self._hud = QtGameHud(self.state, self.fonts)
            self._hud.closed_hud.connect(self._on_hud_closed)
            port = None
            if self.state.mods:
                mp = Path(self.state.mods)
                cand = mp.parent if mp.name.lower() == "mods" else mp
                if is_port_folder(cand):
                    port = cand
            romfs = (port / "romfs") if port else None
            icons = game_overlay.IconCache(state_dir() / "icons", romfs, self.state.nup or None)
            self._hud.icons = icons
            done_flag = [False]
            icons.ensure(done=lambda: done_flag.__setitem__(0, True))

            def _check_icons():
                if done_flag[0]:
                    _HUD_PIXMAP_CACHE.clear()
                    self._last_hud_sig = None
                    self._update_hud()
                elif getattr(icons, "_thread", None) and icons._thread.is_alive():
                    QTimer.singleShot(350, _check_icons)

            QTimer.singleShot(350, _check_icons)
        active = self._hud.toggle()
        self._sync_dungeon_hud_visibility()
        self.hud_btn.setText("Hide overlay" if active else "In-game overlay")
        self._poll_timer.setInterval(500 if active else 2000)
        if active:
            self._last_hud_sig = None
            self._update_hud()
            if self._hud.auto_follow_game and not self._hud._game_running_now():
                msg = "Overlay: game not found (Hookshot / Longshot / emulator)"
                win = self.window()
                toast = getattr(win, "toast", None)
                for meth_name in ("show_toast", "notify", "show_message", "popup"):
                    fn = getattr(toast, meth_name, None) if toast is not None else None
                    if callable(fn):
                        fn(msg)
                        break
                if hasattr(self.state, "status_changed"):
                    self.state.status_changed.emit(msg)
        else:
            self.hud_status_lbl.setText("Overlay hidden")
