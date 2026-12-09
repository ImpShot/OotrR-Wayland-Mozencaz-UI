# New seed page ported 1:1 to v0.8.5 Mock-up M2 (vertical group tabs, search, changed marks, sticky action bar).
import json
import secrets
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from PySide6.QtCore import QPoint, QPointF, QRect, QSize, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QKeySequence, QPainter, QPen, QPolygonF, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLayout,
    QLayoutItem,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from oot_rando import __version__, native_dialogs
from oot_rando.gui_qt.starting_items_dialog_qt import StartingItemsDialog
from oot_rando.gui_qt.state import ARCHIVE, QtAppState
from oot_rando.gui_qt.theme_qt import COLORS
from oot_rando.logic import rando_options
from oot_rando.patching.item_replacements import (
    DEFAULT_ECONOMY_PRESET,
    ECONOMY_PRESETS,
    economy_preset_tooltip,
)
from oot_rando.patching.item_toasts import TOAST_PLACEMENT_LABELS, normalize_toast_placement
from oot_rando.randomizer import mods_folder as randomizer_services, settings_string
from oot_rando.randomizer.randomizer_core import GENERATOR_VERSION, Settings
from oot_rando.seed_loadouts import (
    SeedLoadoutStore,
    apply_midna_preset_headless_or_live,
    coerce_full_options,
    list_available_midna_presets,
)
try:
    from oot_rando.seed_loadouts import extract_ap_yaml_open_forest
except ImportError:
    def extract_ap_yaml_open_forest(_text: str) -> Optional[bool]:
        return None

PRESET_CARDS = [
    ("prudent", "Chests only", "A gentle first run: chests are shuffled, keys and enemies stay as usual."),
    ("ap_defaults", "Classic", "The standard Archipelago rules. The recommended balance."),
    ("everything", "Everything", "Shops, songs, pots, crates, grass, rocks and enemy souls join in."),
]

SETTING_GROUPS = (
    ("Open world", "Zones and quests open from the start.",
     ["game:open_forest", "starting_age", "open_kakariko", "open_door_of_time", "door_of_time_requirement",
      "spiritual_stones", "zora_fountain", "gerudo_fortress", "open_gerudo_valley_bridge", "skip_child_zelda"]),
    ("Goal", "What opens the way to Ganon.",
     ["bridge", "bridge_stones", "bridge_medallions", "bridge_rewards", "bridge_tokens", "bridge_hearts",
      "shuffle_ganon_bosskey", "ganon_bosskey_stones", "ganon_bosskey_medallions", "ganon_bosskey_rewards",
      "ganon_bosskey_tokens", "ganon_bosskey_hearts", "ganon_trials", "trials", "medallion_locked_trials"]),
    ("Logic and accessibility", "",
     ["accessibility", "seed_pacing", "logic_no_night_tokens_without_suns_song",
      "game:skulltulas_always_present", "free_scarecrow"]),
    ("Item pool", "What is shuffled and what you start with.",
     ["item_pool_value", "game:economy_preset", "start_inventory_from_pool", "shuffle_kokiri_sword",
      "shuffle_master_sword", "shuffle_gerudo_card", "shuffle_remake_items", "blue_fire_arrows",
      "fake_item_traps", "fill_hardness"]),
    ("Shuffled locations", "Where items can be found.",
     ["shuffle_chests", "shuffle_boss_hearts", "shuffle_freestanding_hearts", "tokensanity",
      "shuffle_freestanding_items", "shuffle_npc_gifts", "shuffle_child_trade", "adult_trade",
      "adult_trade_count", "shuffle_biggoron_sword", "shuffle_quest_rewards", "shuffle_boss_rewards",
      "shuffle_great_fairies", "shuffle_song_items", "shopsanity", "shuffle_scrubs", "shuffle_cows"]),
    ("Pots, crates and scenery", "The first item of each source is shuffled, then the vanilla loot.",
     ["shuffle_pots", "shuffle_crates", "shuffle_beehives", "shuffle_bushes", "shuffle_rocks",
      "shuffle_trees", "shuffle_signs", "keep_minor_when_full"]),
    ("Dungeon contents", "",
     ["shuffle_mapcompass", "shuffle_smallkeys", "key_rings", "key_rings_list", "shuffle_bosskeys"]),
    ("Souls & languages", "", ["shuffle_enemy_spawns", "shuffle_npc_souls", "shuffle_languages"]),
    ("Minigames", "", ["big_poe_first_count", "big_poe_count", "chicken_count"]),
    ("Gossip Stone hints", "Dynamic progression hints when your run stalls.",
     ["gossip_stall_hints", "gossip_stall_minutes", "gossip_stall_followup", "gossip_stall_mask"]),
)

HIDDEN_OPTIONS = (
    "fast_chests",
    "auto_skip_cutscenes",
    "multi_piece_forging",
    "forging_bag_upgrades",
    "forging_scales",
    "forging_core_items",
    "forging_fairy_spells",
    "forging_elemental_arrows",
    "forging_membership_card",
    "forging_cost_tier",
)

GAME_OPTION_COPY = {
    "open_forest": "Open the way from Kokiri Forest to Hyrule Field",
    "economy_preset": "Rupee Mania",
    "skulltulas_always_present": "Night-only gold skulltulas present day and night",
}

GAME_OPTION_TIPS = {
    "open_forest": "Removes Mido from the Kokiri Forest exit so you can reach Hyrule Field immediately.",
    "economy_preset": economy_preset_tooltip(),
    "skulltulas_always_present": "Makes night-only Gold Skulltulas appear during the day too.",
}

SKIP_OPTIONS = [
    (
        "auto_skip_cutscenes",
        "Auto-skip all cutscenes and story dialogues (one-time scenes never trigger)",
    ),
    ("manual_skip", "Skip cutscenes and dialogue with + (story scenes, intro, credits, owl, Navi, minigames)"),
    ("skip_chest_cutscenes", "Fast chest animations (items granted immediately)"),
    ("in_game_toasts", "In-game item toasts (non-blocking HUD notifications offline & online)"),
]

# The single "manual_skip" checkbox drives both generator settings below. They stay
# separate Settings fields because they are part of seed identity.
MANUAL_SKIP_KEYS = ("skip_locked_cutscenes", "skip_auto_dialogues")

QT_OPTION_LABELS = {
    "accessibility": "Accessibility goal",
    "seed_pacing": "Seed pacing (sphere depth)",
    "logic_no_night_tokens_without_suns_song": "Night Skulltulas require Sun's Song",
    "free_scarecrow": "Free Scarecrows",
    "shuffle_ganon_bosskey": "Ganon's Castle Boss Key",
    "bridge_stones": "Spiritual Stones for bridge",
    "bridge_medallions": "Medallions for bridge",
    "bridge_rewards": "Dungeon rewards for bridge",
    "bridge_tokens": "Skulltula tokens for bridge",
    "bridge_hearts": "Hearts for bridge",
    "ganon_bosskey_stones": "Spiritual Stones for Boss Key",
    "ganon_bosskey_medallions": "Medallions for Boss Key",
    "ganon_bosskey_rewards": "Dungeon rewards for Boss Key",
    "ganon_bosskey_tokens": "Skulltula tokens for Boss Key",
    "ganon_bosskey_hearts": "Hearts for Boss Key",
    "fill_hardness": "Progression depth",
    "shuffle_chests": "Shuffle chest contents",
    "shuffle_boss_hearts": "Boss Heart Containers",
    "shuffle_freestanding_hearts": "Freestanding Pieces of Heart",
    "shuffle_kokiri_sword": "Shuffle Kokiri Sword",
    "shuffle_master_sword": "Shuffle Master Sword",
    "shuffle_gerudo_card": "Shuffle Gerudo Membership Card",
    "shuffle_remake_items": "Include remake-only items",
    "shopsanity": "Shops",
    "shuffle_freestanding_items": "Freestanding items",
    "shuffle_npc_gifts": "NPC gifts and minigames",
    "shuffle_child_trade": "Child trading sequence",
    "adult_trade": "Adult trading sequence",
    "adult_trade_count": "Trade item shuffled (from end)",
    "shuffle_biggoron_sword": "Shuffle Biggoron Sword",
    "shuffle_boss_rewards": "Boss and dungeon rewards",
    "shuffle_great_fairies": "Great Fairy rewards",
    "shuffle_quest_rewards": "Main quest rewards",
    "shuffle_pots": "Pots",
    "shuffle_crates": "Crates",
    "shuffle_bushes": "Bushes and grass",
    "shuffle_rocks": "Rocks and boulders",
    "shuffle_trees": "Trees",
    "shuffle_signs": "Wooden signs",
    "keep_minor_when_full": "Keep minor refills when full",
    "big_poe_first_count": "Big Poes for 1st reward",
    "big_poe_count": "Big Poes for 2nd reward",
    "chicken_count": "Cuccos to return in Kakariko",
}

_NAMED_INT_LABELS = {"random": "Random", "vanilla": "Vanilla"}
_GOAL_COUNT_KEYS = {
    name: (setting, goal)
    for goal, names in rando_options.GOAL_COUNTS.items()
    for setting, name in (("bridge", names[0]), ("shuffle_ganon_bosskey", names[1]))
}


class TriforceSpinnerWidget(QWidget):
    """Animated Triforce that highlights one piece at a time in a clockwise loop."""

    def __init__(self, size: int = 34, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._size = size
        self._active_idx = 0
        self.setFixedSize(size, size)
        self._timer = QTimer(self)
        self._timer.setInterval(260)
        self._timer.timeout.connect(self._advance)
        self.hide()

    def start(self) -> None:
        self._active_idx = 0
        self.show()
        self.update()
        if not self._timer.isActive():
            self._timer.start()

    def stop(self) -> None:
        self._timer.stop()
        self.hide()

    def _advance(self) -> None:
        self._active_idx = (self._active_idx + 1) % 3
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        s = float(self._size)
        pad = 2.0
        w = s - 2.0 * pad
        h = w * 0.8660254
        x0 = pad
        y0 = (s - h) / 2.0

        mx = x0 + w / 2.0
        my = y0 + h / 2.0
        q_w = w / 4.0

        tris = [
            QPolygonF([QPointF(mx, y0), QPointF(mx + q_w, my), QPointF(mx - q_w, my)]),
            QPolygonF([QPointF(mx + q_w, my), QPointF(x0 + w, y0 + h), QPointF(mx, y0 + h)]),
            QPolygonF([QPointF(mx - q_w, my), QPointF(mx, y0 + h), QPointF(x0, y0 + h)]),
        ]

        lit_fill = QColor(COLORS["gold"])
        lit_edge = QColor("#8f6717")
        dim_fill = QColor("#e3d8b8")
        dim_edge = QColor("#c5b790")

        for idx, poly in enumerate(tris):
            if idx == self._active_idx:
                p.setBrush(QBrush(lit_fill))
                p.setPen(QPen(lit_edge, 1.4))
            else:
                p.setBrush(QBrush(dim_fill))
                p.setPen(QPen(dim_edge, 1.0))
            p.drawPolygon(poly)
        p.end()


class _PresetCard(QFrame):
    clicked = Signal(str)

    def __init__(self, key: str, title: str, desc: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.key = key
        self._selected = False
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(8)

        self.banner = QFrame(self)
        self.banner.setFixedHeight(46)
        b_lay = QHBoxLayout(self.banner)
        b_lay.setContentsMargins(12, 0, 12, 0)
        badge_text = {"prudent": "Gentle", "ap_defaults": "Recommended", "everything": "Max Chaos"}.get(key, key)
        self.badge_lbl = QLabel(badge_text.upper(), self.banner)
        self.badge_lbl.setObjectName("FieldLabel")
        b_lay.addWidget(self.badge_lbl)
        b_lay.addStretch(1)
        lay.addWidget(self.banner)

        t_lbl = QLabel(title, self)
        t_lbl.setObjectName("CardHeading")
        lay.addWidget(t_lbl)

        d_lbl = QLabel(desc, self)
        d_lbl.setObjectName("SmallLabel")
        d_lbl.setWordWrap(True)
        lay.addWidget(d_lbl)
        lay.addStretch(1)

        self.set_selected(False)

    def set_selected(self, selected: bool) -> None:
        self._selected = bool(selected)
        border = COLORS["gold"] if selected else COLORS["line"]
        bw = "2px" if selected else "1px"
        banner_bg = COLORS["gold_soft"] if selected else COLORS["green_soft"]
        self.setStyleSheet(
            "_PresetCard { background-color: " + COLORS["surface"] + "; border: " + bw + " solid " + border + "; border-radius: 10px; }"
        )
        self.banner.setStyleSheet("background-color: " + banner_bg + "; border-radius: 6px; border: none;")

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.key)
        super().mousePressEvent(event)

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.clicked.emit(self.key)
            event.accept()
            return
        super().keyPressEvent(event)


class _FlowLayout(QLayout):
    """Wrapping horizontal flow layout so chip pills wrap onto multiple rows instead of overflowing."""

    def __init__(self, parent: Optional[QWidget] = None, h_spacing: int = 6, v_spacing: int = 6) -> None:
        super().__init__(parent)
        self._items: List[QLayoutItem] = []
        self._h_space = h_spacing
        self._v_space = v_spacing
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item: QLayoutItem) -> None:
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int) -> Optional[QLayoutItem]:
        if 0 <= index < len(self._items):
            return self._items[index]
        return None

    def takeAt(self, index: int) -> Optional[QLayoutItem]:
        if 0 <= index < len(self._items):
            return self._items.pop(index)
        return None

    def expandingDirections(self) -> Qt.Orientation:
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return self._do_layout(QRect(0, 0, max(1, width), 0), test_only=True)

    def setGeometry(self, rect: QRect) -> None:
        super().setGeometry(rect)
        self._do_layout(rect, test_only=False)

    def sizeHint(self) -> QSize:
        return self.minimumSize()

    def minimumSize(self) -> QSize:
        m = self.contentsMargins()
        max_h = 0
        min_w = 0
        for item in self._items:
            sz = item.minimumSize()
            max_h = max(max_h, sz.height())
            min_w = max(min_w, min(sz.width(), 160))
        return QSize(min_w + m.left() + m.right(), max_h + m.top() + m.bottom())

    def _do_layout(self, rect: QRect, *, test_only: bool) -> int:
        m = self.contentsMargins()
        eff = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        x = eff.x()
        y = eff.y()
        line_h = 0
        right_limit = eff.right()
        for item in self._items:
            sz = item.sizeHint()
            nxt_x = x + sz.width()
            if line_h > 0 and nxt_x > right_limit + 1:
                x = eff.x()
                y += line_h + self._v_space
                nxt_x = x + sz.width()
                line_h = 0
            if not test_only:
                item.setGeometry(QRect(QPoint(x, y), sz))
            x = nxt_x + self._h_space
            line_h = max(line_h, sz.height())
        return y + line_h - rect.y() + m.bottom()


class _RowLeader(QWidget):
    """Dotted horizontal leader line visually linking left setting text to right-hand controls."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._hovered = False
        self.setFixedHeight(16)
        self.setMinimumWidth(18)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    def set_hovered(self, hovered: bool) -> None:
        if self._hovered != bool(hovered):
            self._hovered = bool(hovered)
            self.update()

    def paintEvent(self, _event) -> None:
        w = self.width()
        if w < 10:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(Qt.PenStyle.NoPen)
        col = QColor(COLORS["green"]) if self._hovered else QColor("#c8be9f")
        if self._hovered:
            col.setAlpha(185)
        p.setBrush(QBrush(col))
        y = self.height() / 2.0
        radius = 1.15 if self._hovered else 1.0
        step = 6.0
        x = 4.0
        end_x = float(w) - 4.0
        while x <= end_x:
            p.drawEllipse(QPointF(x, y), radius, radius)
            x += step
        p.end()


class _SettingRowFrame(QFrame):
    """Striped, hover-highlighted setting row with optional full-row click-to-toggle for checkboxes."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._odd = False
        self._hovered = False
        self._leaders: List[_RowLeader] = []
        self._checkbox: Optional[QCheckBox] = None
        self.setObjectName("SettingRow")
        self._refresh_style()

    def add_leader(self, leader: _RowLeader) -> None:
        self._leaders.append(leader)

    def bind_checkbox(self, cb: QCheckBox, label_widget: Optional[QWidget] = None) -> None:
        self._checkbox = cb
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        cb.setCursor(Qt.CursorShape.PointingHandCursor)
        if label_widget is not None:
            label_widget.setCursor(Qt.CursorShape.PointingHandCursor)

    def set_striped(self, odd: bool) -> None:
        if self._odd != bool(odd):
            self._odd = bool(odd)
            self._refresh_style()

    def _refresh_style(self) -> None:
        if self._hovered:
            bg = COLORS["field_hover"]
            border = f"1px solid {COLORS['line_strong']}"
        elif self._odd:
            bg = "#f7f3e8"
            border = "1px solid #ece5d4"
        else:
            bg = COLORS["surface"]
            border = "1px solid transparent"
        self.setStyleSheet(
            f"QFrame#SettingRow {{ background-color: {bg}; border: {border}; border-radius: 6px; }}"
        )

    def enterEvent(self, event) -> None:
        self._hovered = True
        for ldr in self._leaders:
            ldr.set_hovered(True)
        self._refresh_style()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        for ldr in self._leaders:
            ldr.set_hovered(False)
        self._refresh_style()
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if (
            self._checkbox is not None
            and self._checkbox.isEnabled()
            and event.button() == Qt.MouseButton.LeftButton
            and self.rect().contains(event.position().toPoint())
        ):
            hit = self.childAt(event.position().toPoint())
            cur = hit
            blocked = False
            while cur is not None and cur is not self:
                if isinstance(cur, (QPushButton, QCheckBox, QComboBox, QSpinBox)):
                    blocked = True
                    break
                cur = cur.parentWidget()
            if not blocked:
                self._checkbox.toggle()
                event.accept()
                return
        super().mouseReleaseEvent(event)


class _GenerateThread(QThread):
    progress = Signal(str)
    finished_ok = Signal(str)
    finished_party = Signal(dict, str, str)
    finished_err = Signal(str)

    def __init__(
        self,
        nup: Path,
        mods: Path,
        settings: Settings,
        party_job: Optional[Callable[[Callable[[str], None]], Any]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._nup = nup
        self._mods = mods
        self._settings = settings
        self._party_job = party_job

    def run(self) -> None:
        try:
            if self._party_job is not None:
                party, seed_dir, note = self._party_job(lambda msg: self.progress.emit(str(msg)))
                self.finished_party.emit(party, str(seed_dir), str(note or ""))
                return
            from oot_rando.gui.generation_worker import generate_isolated
            self.progress.emit("Running upfront preflight checks…")
            randomizer_services.preflight_plain_generation(
                self._nup,
                self._mods,
                self._settings,
                archive=ARCHIVE,
                check_nup=True,
                check_game_closed=False,
            )
            self.progress.emit("Generating and installing seed into " + str(self._mods) + "…")
            result = generate_isolated(
                self._nup,
                self._mods,
                self._settings,
                ARCHIVE,
                lambda msg: self.progress.emit(str(msg)),
            )
            installed_dir = result[0] if isinstance(result, tuple) else result
            self.finished_ok.emit(str(installed_dir))
        except Exception as exc:
            self.finished_err.emit(str(exc))



class BouncingGoldBar(QWidget):
    """Mozencaz-styled gold indeterminate bouncing progress bar."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(8)
        self.setMinimumWidth(220)
        self.setMaximumWidth(280)
        self._pos = 0.0
        self._dir = 1.0
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._step)

    def start(self) -> None:
        if not self._timer.isActive():
            self._timer.start()
        self.update()

    def stop(self) -> None:
        if self._timer.isActive():
            self._timer.stop()

    def _step(self) -> None:
        self._pos += self._dir * 0.022
        if self._pos >= 1.0:
            self._pos = 1.0
            self._dir = -1.0
        elif self._pos <= 0.0:
            self._pos = 0.0
            self._dir = 1.0
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        w, h = self.width(), self.height()
        r = h / 2.0
        painter.setBrush(QColor(COLORS["track_off"]))
        painter.drawRoundedRect(0, 0, w, h, r, r)
        pill_w = max(44, int(w * 0.34))
        travel = max(0, w - pill_w)
        x = int(self._pos * travel)
        painter.setBrush(QColor(COLORS["gold"]))
        painter.drawRoundedRect(x, 0, pill_w, h, r, r)


class _GroupTabButton(QFrame):
    """Left-side M2 vertical group tab with optional change/search badge."""

    clicked = Signal(str)

    def __init__(self, title: str, on_step: Callable[[str, int], None], parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.title = title
        self._on_step = on_step
        self._active = False
        self._hovered = False
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 7, 10, 7)
        lay.setSpacing(6)

        self.lbl = QLabel(title, self)
        self.lbl.setWordWrap(True)
        lay.addWidget(self.lbl, 1)

        self.badge = QLabel("", self)
        self.badge.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        lay.addWidget(self.badge, 0)
        self._apply_style()

    def set_state(self, active: bool, badge_text: str = "", is_search_hit: bool = False) -> None:
        self._active = active
        self.badge.setText(badge_text)
        self._is_hit = is_search_hit
        self._apply_style()

    def _apply_style(self) -> None:
        if self._active:
            bg, fg, bfg = COLORS["sidebar"], "#f4eedc", COLORS["gold"]
            border = COLORS["gold"] if self.hasFocus() else COLORS["sidebar"]
        else:
            bg = COLORS["field_hover"] if self._hovered else COLORS["field"]
            fg = COLORS["text"] if self._hovered else COLORS["muted"]
            bfg = COLORS["green"] if getattr(self, "_is_hit", False) else COLORS["amber_text"]
            border = COLORS["gold"] if self.hasFocus() else COLORS["line"]
        self.setStyleSheet(f"_GroupTabButton {{ background-color: {bg}; border: 1px solid {border}; border-radius: 7px; }}")
        self.lbl.setStyleSheet(f"color: {fg}; font-weight: {600 if self._active else 500}; background: transparent;")
        self.badge.setStyleSheet(f"color: {bfg}; font-size: 8.5pt; font-weight: 600; background: transparent;")

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.title)
        super().mousePressEvent(event)

    def keyPressEvent(self, event) -> None:
        k = event.key()
        if k in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.clicked.emit(self.title)
            event.accept()
            return
        if k == Qt.Key.Key_Up:
            self._on_step(self.title, -1)
            event.accept()
            return
        if k == Qt.Key.Key_Down:
            self._on_step(self.title, 1)
            event.accept()
            return
        super().keyPressEvent(event)

    def enterEvent(self, event) -> None:
        self._hovered = True
        self._apply_style()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self._apply_style()
        super().leaveEvent(event)

    def focusInEvent(self, event) -> None:
        self._apply_style()
        super().focusInEvent(event)

    def focusOutEvent(self, event) -> None:
        self._apply_style()
        super().focusOutEvent(event)


class NewSeedPageQt(QWidget):
    seed_generated = Signal(str)
    party_generated = Signal(dict, str, str)

    def __init__(
        self,
        state: QtAppState,
        *,
        parties_page: Any = None,
        get_midna_window: Optional[Callable[[], Any]] = None,
        on_pause_services: Optional[Callable[[], None]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.state = state
        self._parties_page = parties_page
        self._get_midna_window = get_midna_window
        self._on_pause_services = on_pause_services
        self._worker: Optional[_GenerateThread] = None
        self._updating = False
        self._syncing_state = False
        self._is_generating = False
        self._base_preset: str = "ap_defaults"
        self._active_group: Optional[str] = None
        self._changed_count: Dict[str, int] = {}
        self._loadout_store = SeedLoadoutStore()
        self._active_seed_loadout: str = self._loadout_store.active_name()

        self._full_values: Dict[str, Any] = dict(rando_options.preset("ap_defaults"))
        self._option_widgets: Dict[str, Tuple[str, Any]] = {}
        self._setting_rows: Dict[str, Dict[str, Any]] = {}
        self._group_cards: Dict[str, QFrame] = {}
        self._group_tabs: Dict[str, _GroupTabButton] = {}
        self._group_order: List[str] = []
        self._game_cbs: Dict[str, QCheckBox] = {}
        self._game_combos: Dict[str, QComboBox] = {}
        self._custom_rupee_replacements: Dict[str, List[str]] = {}
        self._skip_cbs: Dict[str, QCheckBox] = {}
        # Exact (locked, auto) pair from a loaded seed/loadout whose two manual skips
        # differ; kept until the user touches the checkbox so seed identity survives.
        self._manual_skip_split: Optional[Tuple[bool, bool]] = None
        self._key_ring_cbs: Dict[str, QCheckBox] = {}
        self._key_rings_container: Optional[QWidget] = None
        self._start_tags_host: Optional[QWidget] = None
        self._start_tags_lay: Optional[_FlowLayout] = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(10)

        # Scrollable main body
        scroll = QScrollArea(self)
        scroll.setObjectName("PageScroll")
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        outer.addWidget(scroll, 1)

        body = QWidget(scroll)
        body.setObjectName("PageScrollBody")
        self._lay = QVBoxLayout(body)
        self._lay.setContentsMargins(0, 0, 6, 12)
        self._lay.setSpacing(12)
        scroll.setWidget(body)

        # 0. Seed Generation Loadouts & Mod Pairing Bar (compact, wrapping pills)
        loadout_card = QFrame(body)
        loadout_card.setObjectName("Card")
        lo_outer = QVBoxLayout(loadout_card)
        lo_outer.setContentsMargins(18, 12, 18, 12)
        lo_outer.setSpacing(6)

        lo_row = QHBoxLayout()
        lo_row.setSpacing(8)
        lo_hdr = QLabel("SEED LOADOUTS", loadout_card)
        lo_hdr.setObjectName("FieldLabel")
        lo_row.addWidget(lo_hdr)
        lo_row.addStretch(1)

        self.btn_save_seed_loadout = QPushButton("Save", loadout_card)
        self.btn_save_seed_loadout.setObjectName("SecondaryButton")
        self.btn_save_seed_loadout.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_save_seed_loadout.clicked.connect(self._save_or_update_seed_loadout)
        lo_row.addWidget(self.btn_save_seed_loadout)

        self.btn_new_seed_loadout = QPushButton("+ New Loadout…", loadout_card)
        self.btn_new_seed_loadout.setObjectName("SecondaryButton")
        self.btn_new_seed_loadout.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_new_seed_loadout.clicked.connect(self._prompt_new_seed_loadout)
        lo_row.addWidget(self.btn_new_seed_loadout)

        self.btn_manage_seed_loadouts = QPushButton("Manage ▾", loadout_card)
        self.btn_manage_seed_loadouts.setObjectName("SecondaryButton")
        self.btn_manage_seed_loadouts.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_manage_seed_loadouts.clicked.connect(self._open_seed_loadouts_menu)
        lo_row.addWidget(self.btn_manage_seed_loadouts)
        lo_outer.addLayout(lo_row)

        self._seed_loadout_pills_host = QWidget(loadout_card)
        self._seed_loadout_pills_host.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self._seed_loadout_pills_lay = _FlowLayout(self._seed_loadout_pills_host, h_spacing=6, v_spacing=5)
        lo_outer.addWidget(self._seed_loadout_pills_host)

        self.seed_loadout_pair_lbl = QLabel("", loadout_card)
        self.seed_loadout_pair_lbl.setObjectName("SmallLabel")
        self.seed_loadout_pair_lbl.setWordWrap(True)
        self.seed_loadout_pair_lbl.hide()
        lo_outer.addWidget(self.seed_loadout_pair_lbl)
        self._lay.addWidget(loadout_card)

        # 1. Preset Cards (3-column row)
        presets_grid = QGridLayout()
        presets_grid.setHorizontalSpacing(12)
        self._preset_cards: Dict[str, _PresetCard] = {}
        for col, (key, title, desc) in enumerate(PRESET_CARDS):
            presets_grid.setColumnStretch(col, 1)
            card = _PresetCard(key, title, desc, body)
            card.clicked.connect(self._apply_preset)
            presets_grid.addWidget(card, 0, col)
            self._preset_cards[key] = card
        self._lay.addLayout(presets_grid)

        # 2. Compact Seed Row (v0.8.5 M2)
        seed_card = QFrame(body)
        seed_card.setObjectName("Card")
        s_row = QHBoxLayout(seed_card)
        s_row.setContentsMargins(20, 12, 20, 12)
        s_row.setSpacing(10)

        seed_lbl = QLabel("SEED NAME", seed_card)
        seed_lbl.setObjectName("FieldLabel")
        s_row.addWidget(seed_lbl)

        self.seed_edit = QLineEdit(secrets.token_hex(8), seed_card)
        self.seed_edit.textChanged.connect(lambda _t: self._update_action_bar())
        s_row.addWidget(self.seed_edit, 1)

        rand_btn = QPushButton("Random", seed_card)
        rand_btn.setObjectName("SecondaryButton")
        rand_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        rand_btn.clicked.connect(lambda: self.seed_edit.setText(secrets.token_hex(8)))
        s_row.addWidget(rand_btn)

        paste_btn = QPushButton("Paste a seed string…", seed_card)
        paste_btn.setObjectName("SecondaryButton")
        paste_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        paste_btn.clicked.connect(self._import_seed_string)
        s_row.addWidget(paste_btn)
        self._lay.addWidget(seed_card)

        # 3. M2 Two-Column Settings Area (Left vertical group tabs + Right active group card)
        m2_area = QHBoxLayout()
        m2_area.setContentsMargins(0, 0, 0, 0)
        m2_area.setSpacing(14)

        nav_col = QWidget(body)
        nav_col.setFixedWidth(215)
        self._nav_lay = QVBoxLayout(nav_col)
        self._nav_lay.setContentsMargins(0, 0, 0, 0)
        self._nav_lay.setSpacing(4)

        self.setting_search = QLineEdit(nav_col)
        self.setting_search.setPlaceholderText("Find a setting   /")
        self.setting_search.setClearButtonEnabled(True)
        self.setting_search.textChanged.connect(lambda _t: self._show_setting_group())
        self._nav_lay.addWidget(self.setting_search)
        self._nav_lay.addSpacing(4)

        self._slash_sc = QShortcut(QKeySequence("/"), self)
        self._slash_sc.activated.connect(self._focus_setting_search)

        m2_area.addWidget(nav_col, 0, Qt.AlignmentFlag.AlignTop)

        self._groups_host = QWidget(body)
        self._groups_lay = QVBoxLayout(self._groups_host)
        self._groups_lay.setContentsMargins(0, 0, 0, 0)
        self._groups_lay.setSpacing(12)
        m2_area.addWidget(self._groups_host, 1)

        self._build_option_groups()
        self._lay.addLayout(m2_area)
        self._lay.addStretch(1)

        # 4. Sticky Bottom Action Bar (v0.8.5 M2: always visible under settings)
        action_bar = QFrame(self)
        action_bar.setObjectName("Card")
        ab_lay = QHBoxLayout(action_bar)
        ab_lay.setContentsMargins(20, 12, 20, 12)
        ab_lay.setSpacing(12)

        ab_left = QVBoxLayout()
        ab_left.setContentsMargins(0, 0, 0, 0)
        ab_left.setSpacing(3)

        ab_top = QHBoxLayout()
        ab_top.setContentsMargins(0, 0, 0, 0)
        ab_top.setSpacing(8)
        self._action_preset = QLabel("Classic", action_bar)
        self._action_preset.setObjectName("ValueLabel")
        ab_top.addWidget(self._action_preset)

        self._action_changes = QLabel("", action_bar)
        self._action_changes.setObjectName("ChangedBadge")
        self._action_changes.hide()
        ab_top.addWidget(self._action_changes)

        self._action_reset = QPushButton("Reset to Classic", action_bar)
        self._action_reset.setObjectName("LinkButton")
        self._action_reset.setCursor(Qt.CursorShape.PointingHandCursor)
        self._action_reset.clicked.connect(self._reset_to_preset)
        self._action_reset.hide()
        ab_top.addWidget(self._action_reset)
        ab_top.addStretch(1)
        ab_left.addLayout(ab_top)

        self._action_note = QLabel("", action_bar)
        self._action_note.setObjectName("SmallLabel")
        self._action_note.setWordWrap(True)
        ab_left.addWidget(self._action_note)


        ab_lay.addLayout(ab_left, 1)

        copy_btn = QPushButton("Copy seed string", action_bar)
        copy_btn.setObjectName("SecondaryButton")
        copy_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        copy_btn.clicked.connect(self._copy_seed_string)
        ab_lay.addWidget(copy_btn)

        self.gen_btn = QPushButton("Generate and install", action_bar)
        self.gen_btn.setObjectName("GoldButton")
        self.gen_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.gen_btn.clicked.connect(self._start_generate)
        ab_lay.addWidget(self.gen_btn)

        # Hidden job log kept for compatibility with diagnostics/tests
        self.log_box = QPlainTextEdit(action_bar)
        self.log_box.setReadOnly(True)
        self.log_box.hide()

        outer.addWidget(action_bar)

        if self._active_seed_loadout and self._loadout_store.get_loadout(self._active_seed_loadout):
            self._apply_seed_loadout(self._active_seed_loadout, apply_paired_mod=False, silent_status=True)
        else:
            self._apply_preset("ap_defaults")
        if self._group_order:
            self._show_setting_group(self._group_order[0])
        self._refresh_seed_loadout_pills()
        self._update_action_bar()
        self.state.set_full_options(self._full_values)
        self.state.full_options_changed.connect(self._on_state_full_options_changed)

    def _focus_setting_search(self) -> None:
        fw = QApplication.focusWidget()
        if isinstance(fw, (QLineEdit, QPlainTextEdit, QSpinBox)):
            return
        self.setting_search.setFocus()
        self.setting_search.selectAll()

    def _step_setting_group(self, title: str, step: int) -> None:
        if title not in self._group_order:
            return
        nxt = self._group_order[(self._group_order.index(title) + step) % len(self._group_order)]
        self._show_setting_group(nxt)
        self._group_tabs[nxt].setFocus()

    def _make_card(self, parent: QWidget, heading: str, subtitle: str):
        card = QFrame(parent)
        card.setObjectName("Card")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(4)
        h = QLabel(heading, card)
        h.setObjectName("CardHeading")
        lay.addWidget(h)
        if subtitle:
            sub = QLabel(subtitle, card)
            sub.setObjectName("MutedLabel")
            sub.setWordWrap(True)
            lay.addWidget(sub)
        lay.addSpacing(4)
        return card, lay

    def _add_group_tab(self, title: str) -> None:
        tab = _GroupTabButton(title, self._step_setting_group, self)
        tab.clicked.connect(self._show_setting_group)
        self._nav_lay.addWidget(tab)
        self._group_tabs[title] = tab
        self._group_order.append(title)

    def _make_info_toggle(self, parent: QWidget, tip_text: str) -> Tuple[QPushButton, QLabel]:
        help_lbl = QLabel(tip_text, parent)
        help_lbl.setObjectName("SmallLabel")
        help_lbl.setWordWrap(True)
        help_lbl.setStyleSheet(
            f"background-color: {COLORS['field']}; color: {COLORS['muted']}; "
            f"border-left: 3px solid {COLORS['line_strong']}; padding: 6px 10px; border-radius: 4px;"
        )
        help_lbl.hide()

        btn = QPushButton("i", parent)
        btn.setFixedSize(20, 20)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setToolTip("Show help")
        btn.setStyleSheet(
            f"QPushButton {{ background-color: {COLORS['field']}; color: {COLORS['muted']}; "
            f"border: 1px solid {COLORS['line_strong']}; border-radius: 10px; font-weight: 700; font-size: 8.5pt; padding: 0px; }}"
            f"QPushButton:hover {{ border-color: {COLORS['green']}; color: {COLORS['green']}; }}"
        )
        btn.clicked.connect(lambda _=False, h=help_lbl: h.setVisible(not h.isVisible()))
        return btn, help_lbl

    def _build_option_groups(self) -> None:
        visible: Dict[str, Any] = {}
        for opt in rando_options.OPTIONS:
            if opt.name in HIDDEN_OPTIONS:
                continue
            if opt.kind in ("items", "list"):
                visible[opt.name] = opt
            elif opt.kind == "bool":
                if len([v for v in (False, True) if opt.supported(v)]) > 1:
                    visible[opt.name] = opt
            elif opt.kind == "int":
                if len(list(opt.supported_ints)) > 1:
                    visible[opt.name] = opt
            else:
                sup = [v for v, _lbl, reason in opt.values if reason is None]
                if len(sup) > 1:
                    visible[opt.name] = opt

        placed = {n for _, _, names in SETTING_GROUPS for n in names}
        groups = [
            (title, note, [n for n in names if n.startswith("game:") or n in visible])
            for title, note, names in SETTING_GROUPS
        ]
        leftovers: Dict[str, List[str]] = {}
        for name, opt in visible.items():
            if name not in placed:
                leftovers.setdefault(opt.tab, []).append(name)
        for tab, names in leftovers.items():
            groups.append((tab, "", names))

        for title, note, names in groups:
            if not names:
                continue
            self._add_group_tab(title)
            card, c_lay = self._make_card(self._groups_host, title, note)
            for name in names:
                if name.startswith("game:"):
                    key = name[5:]
                    text = GAME_OPTION_COPY.get(key, key)
                    tip = GAME_OPTION_TIPS.get(key, "")
                    row_wrap = _SettingRowFrame(card)
                    rw_lay = QVBoxLayout(row_wrap)
                    rw_lay.setContentsMargins(10, 6, 10, 6)
                    rw_lay.setSpacing(4)
                    top = QHBoxLayout()
                    top.setSpacing(8)
                    lbl = QLabel(text, row_wrap)
                    lbl.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
                    leader = _RowLeader(row_wrap)
                    row_wrap.add_leader(leader)
                    if key == "economy_preset":
                        combo = QComboBox(row_wrap)
                        combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
                        combo.setMinimumContentsLength(14)
                        combo.setMinimumWidth(185)
                        combo.setMaximumWidth(275)
                        for p_key, preset in ECONOMY_PRESETS.items():
                            if p_key == "custom":
                                continue
                            combo.addItem(preset.label, p_key)
                        idx = combo.findData(DEFAULT_ECONOMY_PRESET)
                        if idx >= 0:
                            combo.setCurrentIndex(idx)
                        self._game_combos[key] = combo
                        top.addWidget(lbl)
                        top.addWidget(leader, 1)
                        if tip:
                            ib, hl = self._make_info_toggle(row_wrap, tip)
                            top.addWidget(ib)
                            top.addWidget(combo)
                            rw_lay.addLayout(top)
                            rw_lay.addWidget(hl)
                        else:
                            top.addWidget(combo)
                            rw_lay.addLayout(top)
                    else:
                        cb = QCheckBox("", row_wrap)
                        cb.setObjectName("RightCheckBox")
                        cb.setAccessibleName(text)
                        cb.setChecked(key == "open_forest" or (key == "skulltulas_always_present" and self.state.skulltulas_always_present))
                        if key == "skulltulas_always_present":
                            cb.toggled.connect(lambda v: self.state.write_app_state(skulltulas_always_present=bool(v)))
                        self._game_cbs[key] = cb
                        row_wrap.bind_checkbox(cb, lbl)
                        top.addWidget(lbl)
                        top.addWidget(leader, 1)
                        if tip:
                            ib, hl = self._make_info_toggle(row_wrap, tip)
                            top.addWidget(ib)
                            top.addWidget(cb)
                            rw_lay.addLayout(top)
                            rw_lay.addWidget(hl)
                        else:
                            top.addWidget(cb)
                            rw_lay.addLayout(top)
                    c_lay.addWidget(row_wrap)
                    self._setting_rows["game:" + key] = {
                        "group": title,
                        "widget": row_wrap,
                        "search": (text + " " + tip).casefold(),
                        "changed_wrap": None,
                    }
                else:
                    self._add_option_row(c_lay, card, title, visible[name])
            card.hide()
            self._group_cards[title] = card
            self._groups_lay.addWidget(card)

        # Divider before Quality of life & Share these settings
        div = QFrame(self)
        div.setObjectName("RuleLine")
        self._nav_lay.addSpacing(4)
        self._nav_lay.addWidget(div)
        self._nav_lay.addSpacing(4)

        # Quality of life group
        qol_title = "Quality of life"
        self._add_group_tab(qol_title)
        qol_card, q_lay = self._make_card(
            self._groups_host,
            qol_title,
            "Choose each option for your game. Turbo A applies to this app.",
        )
        for key, label in SKIP_OPTIONS:
            q_row = _SettingRowFrame(qol_card)
            qr_lay = QHBoxLayout(q_row)
            qr_lay.setContentsMargins(10, 6, 10, 6)
            qr_lay.setSpacing(8)
            q_lbl = QLabel(label, q_row)
            q_lbl.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
            q_leader = _RowLeader(q_row)
            q_row.add_leader(q_leader)
            cb = QCheckBox("", q_row)
            cb.setObjectName("RightCheckBox")
            cb.setAccessibleName(label)
            if key == "in_game_toasts":
                cb.setChecked(self.state.in_game_toasts)
                cb.toggled.connect(self.state.set_in_game_toasts)
            else:
                cb.setChecked(key != "auto_skip_cutscenes")
            if key == "manual_skip":
                cb.toggled.connect(self._clear_manual_skip_split)
            self._skip_cbs[key] = cb
            q_row.bind_checkbox(cb, q_lbl)
            qr_lay.addWidget(q_lbl)
            qr_lay.addWidget(q_leader, 1)
            qr_lay.addWidget(cb)
            q_lay.addWidget(q_row)
            self._setting_rows["skip:" + key] = {
                "group": qol_title,
                "widget": q_row,
                "search": label.casefold(),
                "changed_wrap": None,
            }
        tp_label = "Toast placement on screen"
        tp_row = _SettingRowFrame(qol_card)
        tpr_lay = QHBoxLayout(tp_row)
        tpr_lay.setContentsMargins(10, 6, 10, 6)
        tpr_lay.setSpacing(8)
        tp_lbl = QLabel(tp_label, tp_row)
        tp_lbl.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        tp_leader = _RowLeader(tp_row)
        tp_row.add_leader(tp_leader)
        self.toast_placement_combo = QComboBox(tp_row)
        for p_val, p_title in TOAST_PLACEMENT_LABELS:
            self.toast_placement_combo.addItem(p_title, p_val)
        cur_tp_idx = self.toast_placement_combo.findData(self.state.toast_placement)
        if cur_tp_idx >= 0:
            self.toast_placement_combo.setCurrentIndex(cur_tp_idx)
        self.toast_placement_combo.setEnabled(self.state.in_game_toasts)
        self.toast_placement_combo.currentIndexChanged.connect(
            lambda _idx: self.state.set_toast_placement(str(self.toast_placement_combo.currentData() or "top_right"))
        )
        if "in_game_toasts" in self._skip_cbs:
            self._skip_cbs["in_game_toasts"].toggled.connect(self.toast_placement_combo.setEnabled)
        self.state.state_changed.connect(self._sync_toast_qol)
        tpr_lay.addWidget(tp_lbl)
        tpr_lay.addWidget(tp_leader, 1)
        tpr_lay.addWidget(self.toast_placement_combo)
        q_lay.addWidget(tp_row)
        self._setting_rows["qol:toast_placement"] = {
            "group": qol_title,
            "widget": tp_row,
            "search": "toast placement screen position top bottom left right center",
            "changed_wrap": None,
        }
        turbo_tip = "While the app is open, holding A advances dialogue rapidly and pressing X skips cutscenes."
        turbo_label = "Turbo A: hold A in a dialogue"
        turbo_row = _SettingRowFrame(qol_card)
        tr_lay = QVBoxLayout(turbo_row)
        tr_lay.setContentsMargins(10, 6, 10, 6)
        tr_lay.setSpacing(4)
        tr_top = QHBoxLayout()
        tr_top.setSpacing(8)
        t_lbl = QLabel(turbo_label, turbo_row)
        t_lbl.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        t_leader = _RowLeader(turbo_row)
        turbo_row.add_leader(t_leader)
        t_ib, t_hl = self._make_info_toggle(turbo_row, turbo_tip)
        self.turbo_qol_cb = QCheckBox("", turbo_row)
        self.turbo_qol_cb.setObjectName("RightCheckBox")
        self.turbo_qol_cb.setAccessibleName(turbo_label)
        self.turbo_qol_cb.setToolTip(turbo_tip)
        self.turbo_qol_cb.setChecked(self.state.turbo_enabled)
        self.turbo_qol_cb.toggled.connect(self.state.set_turbo_enabled)
        self.state.state_changed.connect(self._sync_turbo_qol)
        turbo_row.bind_checkbox(self.turbo_qol_cb, t_lbl)
        tr_top.addWidget(t_lbl)
        tr_top.addWidget(t_leader, 1)
        tr_top.addWidget(t_ib)
        tr_top.addWidget(self.turbo_qol_cb)
        tr_lay.addLayout(tr_top)
        tr_lay.addWidget(t_hl)
        q_lay.addWidget(turbo_row)
        self._setting_rows["qol:turbo_a"] = {
            "group": qol_title,
            "widget": turbo_row,
            "search": "turbo a hold a dialogue cutscene skip",
            "changed_wrap": None,
        }
        qol_card.hide()
        self._group_cards[qol_title] = qol_card
        self._groups_lay.addWidget(qol_card)

        # Share these settings group (v0.8.5 M2)
        share_title = "Share these settings"
        self._add_group_tab(share_title)
        share_card, sh_lay = self._make_card(
            self._groups_host,
            share_title,
            "A file of these settings, or an Archipelago YAML.",
        )
        sh_row = QHBoxLayout()
        sh_row.setSpacing(8)
        self.btn_import_settings_file = QPushButton("Import file / YAML…", share_card)
        self.btn_import_settings_file.setObjectName("SecondaryButton")
        self.btn_import_settings_file.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_import_settings_file.clicked.connect(self._import_settings_or_yaml_file)
        sh_row.addWidget(self.btn_import_settings_file)

        self.btn_export_settings_file = QPushButton("Export file / YAML…", share_card)
        self.btn_export_settings_file.setObjectName("SecondaryButton")
        self.btn_export_settings_file.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_export_settings_file.clicked.connect(self._export_settings_or_yaml_file)
        sh_row.addWidget(self.btn_export_settings_file)
        sh_row.addStretch(1)
        sh_lay.addLayout(sh_row)
        share_card.hide()
        self._group_cards[share_title] = share_card
        self._groups_lay.addWidget(share_card)

        self._nav_lay.addStretch(1)

    def _make_changed_controls(self, parent: QWidget, opt_name: str) -> QWidget:
        wrap = QWidget(parent)
        w_lay = QHBoxLayout(wrap)
        w_lay.setContentsMargins(0, 0, 0, 0)
        w_lay.setSpacing(6)
        badge = QLabel("changed", wrap)
        badge.setObjectName("ChangedBadge")
        w_lay.addWidget(badge)
        rst = QPushButton("Reset", wrap)
        rst.setObjectName("LinkButton")
        rst.setCursor(Qt.CursorShape.PointingHandCursor)
        rst.clicked.connect(lambda _=False, n=opt_name: self._reset_option(n))
        w_lay.addWidget(rst)
        wrap.hide()
        return wrap

    def _add_option_row(self, parent_lay: QVBoxLayout, card: QWidget, group_title: str, opt: Any) -> None:
        row_wrap = _SettingRowFrame(card)
        rw_lay = QVBoxLayout(row_wrap)
        rw_lay.setContentsMargins(10, 6, 10, 6)
        rw_lay.setSpacing(5)

        changed_wrap = self._make_changed_controls(row_wrap, opt.name)
        disp_label = QT_OPTION_LABELS.get(opt.name, opt.label)
        tip = str(getattr(opt, "help", "") or "").strip()
        info_btn, help_lbl = self._make_info_toggle(row_wrap, tip) if tip else (None, None)

        if opt.kind == "items":
            top = QHBoxLayout()
            top.setSpacing(8)
            lbl = QLabel(disp_label, row_wrap)
            lbl.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
            if len(disp_label) > 34:
                lbl.setWordWrap(True)
                lbl.setMinimumWidth(135)
            leader = _RowLeader(row_wrap)
            row_wrap.add_leader(leader)
            top.addWidget(lbl)
            top.addWidget(leader, 1)
            top.addWidget(changed_wrap)
            if info_btn is not None:
                top.addWidget(info_btn)
            btn = QPushButton("Choose items…", row_wrap)
            btn.setObjectName("SecondaryButton")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(self._open_starting_items_dialog)
            top.addWidget(btn)
            rw_lay.addLayout(top)

            self._start_tags_host = QWidget(row_wrap)
            self._start_tags_host.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
            self._start_tags_lay = _FlowLayout(self._start_tags_host, h_spacing=6, v_spacing=5)
            rw_lay.addWidget(self._start_tags_host)

            preview = QLabel("None", row_wrap)
            preview.setObjectName("SmallLabel")
            preview.setWordWrap(True)
            rw_lay.addWidget(preview)
            if help_lbl is not None:
                rw_lay.addWidget(help_lbl)
            self._option_widgets[opt.name] = ("items", preview)
        elif opt.kind == "list":
            top = QHBoxLayout()
            top.setSpacing(8)
            lbl = QLabel(disp_label, row_wrap)
            lbl.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
            if len(disp_label) > 34:
                lbl.setWordWrap(True)
                lbl.setMinimumWidth(135)
            leader = _RowLeader(row_wrap)
            row_wrap.add_leader(leader)
            top.addWidget(lbl)
            top.addWidget(leader, 1)
            top.addWidget(changed_wrap)
            if info_btn is not None:
                top.addWidget(info_btn)
            rw_lay.addLayout(top)

            grid = QGridLayout()
            grid.setHorizontalSpacing(12)
            grid.setVerticalSpacing(4)
            cbs: Dict[str, QCheckBox] = {}
            vis_i = 0
            for _idx, (val, text, reason) in enumerate(opt.values):
                if reason is not None:
                    continue
                cell = _SettingRowFrame(row_wrap)
                cell.set_striped((vis_i // 2) % 2 == 1)
                c_lay = QHBoxLayout(cell)
                c_lay.setContentsMargins(8, 4, 8, 4)
                c_lay.setSpacing(6)
                c_lbl = QLabel(text, cell)
                c_lbl.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
                c_leader = _RowLeader(cell)
                cell.add_leader(c_leader)
                cb = QCheckBox("", cell)
                cb.setObjectName("RightCheckBox")
                cb.setAccessibleName(text)
                cb.toggled.connect(lambda _=False, n=opt.name: self._on_list_changed(n))
                cell.bind_checkbox(cb, c_lbl)
                c_lay.addWidget(c_lbl)
                c_lay.addWidget(c_leader, 1)
                c_lay.addWidget(cb)
                grid.addWidget(cell, vis_i // 2, vis_i % 2)
                cbs[val] = cb
                vis_i += 1
            rw_lay.addLayout(grid)
            if help_lbl is not None:
                rw_lay.addWidget(help_lbl)
            if opt.name == "key_rings_list":
                self._key_rings_container = row_wrap
            self._key_ring_cbs = cbs
            self._option_widgets[opt.name] = ("list", cbs)
        elif opt.kind == "bool":
            top = QHBoxLayout()
            top.setSpacing(8)
            lbl = QLabel(disp_label, row_wrap)
            lbl.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
            if len(disp_label) > 34:
                lbl.setWordWrap(True)
                lbl.setMinimumWidth(135)
            leader = _RowLeader(row_wrap)
            row_wrap.add_leader(leader)
            cb = QCheckBox("", row_wrap)
            cb.setObjectName("RightCheckBox")
            cb.setAccessibleName(disp_label)
            cb.toggled.connect(lambda v, n=opt.name: self._on_option_changed(n, bool(v)))
            row_wrap.bind_checkbox(cb, lbl)
            top.addWidget(lbl)
            top.addWidget(leader, 1)
            top.addWidget(changed_wrap)
            if info_btn is not None:
                top.addWidget(info_btn)
            top.addWidget(cb)
            rw_lay.addLayout(top)
            if help_lbl is not None:
                rw_lay.addWidget(help_lbl)
            self._option_widgets[opt.name] = ("bool", cb)
        else:
            top = QHBoxLayout()
            top.setSpacing(8)
            lbl = QLabel(disp_label, row_wrap)
            lbl.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
            if len(disp_label) > 34:
                lbl.setWordWrap(True)
                lbl.setMinimumWidth(135)
            leader = _RowLeader(row_wrap)
            row_wrap.add_leader(leader)
            top.addWidget(lbl)
            top.addWidget(leader, 1)
            top.addWidget(changed_wrap)
            if info_btn is not None:
                top.addWidget(info_btn)

            if opt.kind == "int" and (bool(getattr(opt, "random", False)) or bool(getattr(opt, "named", ()))):
                combo = QComboBox(row_wrap)
                combo.setMinimumWidth(110)
                seen_vals = set()
                for iv in (
                    list(opt.supported_ints)
                    if getattr(opt, "supported_ints", None)
                    else list(range(int(opt.minimum), int(opt.maximum) + 1))
                ):
                    if iv in seen_vals:
                        continue
                    seen_vals.add(iv)
                    if isinstance(iv, str):
                        combo.addItem(_NAMED_INT_LABELS.get(iv, iv.title()), iv)
                    else:
                        combo.addItem(str(iv), int(iv))
                if bool(getattr(opt, "random", False)) and "random" not in seen_vals:
                    combo.addItem("Random", "random")
                combo.currentIndexChanged.connect(
                    lambda _idx, n=opt.name, c=combo: self._on_option_changed(n, c.currentData())
                )
                top.addWidget(combo)
                self._option_widgets[opt.name] = ("int_or_random", combo)
            elif opt.kind == "int":
                spin = QSpinBox(row_wrap)
                min_v = max(1, int(opt.minimum)) if opt.name == "chicken_count" else int(opt.minimum)
                spin.setRange(min_v, int(opt.maximum))
                spin.setFixedWidth(90)
                spin.valueChanged.connect(lambda v, n=opt.name: self._on_option_changed(n, int(v)))
                top.addWidget(spin)
                self._option_widgets[opt.name] = ("int", spin)
            else:
                combo = QComboBox(row_wrap)
                combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
                combo.setMinimumContentsLength(14)
                combo.setMinimumWidth(185)
                combo.setMaximumWidth(275)
                for val, text, reason in opt.values:
                    if reason is not None:
                        continue
                    if opt.name == "spiritual_stones" and val == "door":
                        continue
                    combo.addItem(text, val)
                popup_w = max(230, combo.view().sizeHintForColumn(0) + 36)
                combo.view().setMinimumWidth(popup_w)
                combo.currentIndexChanged.connect(
                    lambda _idx, n=opt.name, c=combo: self._on_option_changed(n, c.currentData())
                )
                top.addWidget(combo)
                self._option_widgets[opt.name] = ("choice", combo)
            rw_lay.addLayout(top)
            if help_lbl is not None:
                rw_lay.addWidget(help_lbl)

        parent_lay.addWidget(row_wrap)
        self._setting_rows[opt.name] = {
            "group": group_title,
            "widget": row_wrap,
            "search": (opt.label + " " + opt.name + " " + tip).casefold(),
            "changed_wrap": changed_wrap,
        }

    def _show_setting_group(self, title: Optional[str] = None) -> None:
        if title is not None:
            self._active_group = title
            if self.setting_search.text():
                self.setting_search.blockSignals(True)
                self.setting_search.setText("")
                self.setting_search.blockSignals(False)

        query = self.setting_search.text().strip().casefold()
        hits: Dict[str, int] = {}
        for name, rec in self._setting_rows.items():
            match = (not query) or (query in rec["search"])
            if match:
                hits[rec["group"]] = hits.get(rec["group"], 0) + 1
            if name == "key_rings_list":
                val = str(self._full_values.get("key_rings") or "").strip().lower()
                rec["widget"].setVisible(match and val == "choose")
            elif name == "trials":
                val = str(self._full_values.get("ganon_trials") or "set").strip().lower()
                rec["widget"].setVisible(match and val == "set")
            elif name == "adult_trade_count":
                val = str(self._full_values.get("adult_trade") or "vanilla").strip().lower()
                rec["widget"].setVisible(match and val == "reduced")
            elif name in _GOAL_COUNT_KEYS:
                g_setting, g_mode = _GOAL_COUNT_KEYS[name]
                cur_mode = str(self._full_values.get(g_setting) or "vanilla").strip().lower()
                rec["widget"].setVisible(match and cur_mode == g_mode)
            elif name in ("gossip_stall_minutes", "gossip_stall_followup", "gossip_stall_mask"):
                val = str(self._full_values.get("gossip_stall_hints") or "off").strip().lower()
                rec["widget"].setVisible(match and val != "off")
            else:
                rec["widget"].setVisible(match)

        for g_title, card in self._group_cards.items():
            if query:
                shown = bool(hits.get(g_title)) or (query in g_title.casefold())
            else:
                shown = g_title == self._active_group
            card.setVisible(shown)

        vis_per_group: Dict[str, int] = {}
        for rec in self._setting_rows.values():
            w = rec["widget"]
            if isinstance(w, _SettingRowFrame) and not w.isHidden():
                grp = rec["group"]
                idx = vis_per_group.get(grp, 0)
                w.set_striped(idx % 2 == 1)
                vis_per_group[grp] = idx + 1

        for g_title, tab in self._group_tabs.items():
            on = (not query) and (g_title == self._active_group)
            if query:
                h = hits.get(g_title, 0)
                tab.set_state(on, str(h) if h else "", is_search_hit=True)
            else:
                ch = self._changed_count.get(g_title, 0)
                tab.set_state(on, f"{ch} changed" if ch else "", is_search_hit=False)

    def _open_starting_items_dialog(self) -> None:
        current = dict(self._full_values.get("start_inventory_from_pool") or {})
        dlg = StartingItemsDialog(current, parent=self)
        if dlg.exec() == StartingItemsDialog.DialogCode.Accepted:
            chosen = dlg.selected_items()
            self._full_values["start_inventory_from_pool"] = chosen
            self._refresh_starting_items_preview()
            self._update_changes_and_presets()
            self._push_full_options_to_state()

    def _remove_starting_item(self, item_name: str) -> None:
        items = dict(self._full_values.get("start_inventory_from_pool") or {})
        items.pop(item_name, None)
        self._full_values["start_inventory_from_pool"] = items
        self._refresh_starting_items_preview()
        self._update_changes_and_presets()
        self._push_full_options_to_state()

    def _refresh_starting_items_preview(self) -> None:
        entry = self._option_widgets.get("start_inventory_from_pool")
        if entry is None:
            return
        preview_lbl = entry[1]
        items = dict(self._full_values.get("start_inventory_from_pool") or {})
        if self._start_tags_lay is not None and self._start_tags_host is not None:
            while self._start_tags_lay.count():
                it = self._start_tags_lay.takeAt(0)
                w = it.widget()
                if w is not None:
                    w.hide()
                    w.setParent(None)
                    w.deleteLater()
            shown = list(items.items())[:24]
            for item_name, qty in shown:
                label = f"{item_name} ×{qty}" if int(qty) > 1 else str(item_name)
                chip = QPushButton(label + "  ×", self._start_tags_host)
                chip.setCursor(Qt.CursorShape.PointingHandCursor)
                chip.setStyleSheet(
                    f"QPushButton {{ background-color: {COLORS['green_soft']}; color: {COLORS['green_dark']}; "
                    f"border: 1px solid {COLORS['line_strong']}; border-radius: 10px; padding: 2px 9px; font-size: 8.5pt; font-weight: 600; }}"
                    f"QPushButton:hover {{ background-color: {COLORS['red_soft']}; color: {COLORS['red']}; }}"
                )
                chip.clicked.connect(lambda _=False, n=item_name: self._remove_starting_item(n))
                self._start_tags_lay.addWidget(chip)
            if len(items) > 24:
                more = QLabel(f"+{len(items) - 24} more", self._start_tags_host)
                more.setObjectName("SmallLabel")
                self._start_tags_lay.addWidget(more)
            self._start_tags_lay.invalidate()
            self._start_tags_host.setVisible(bool(items))
            self._start_tags_host.updateGeometry()
        summary = ", ".join(
            f"{k} ×{v}" if int(v) > 1 else str(k) for k, v in items.items()
        )
        preview_lbl.setText(summary if items else "None")
        preview_lbl.setVisible(not items)

    def _sync_key_rings_visibility(self) -> None:
        query = self.setting_search.text().strip().casefold()
        if self._key_rings_container is not None:
            val = str(self._full_values.get("key_rings") or "").strip().lower()
            self._key_rings_container.setVisible(val == "choose")
        trials_rec = self._setting_rows.get("trials")
        if trials_rec is not None:
            gt_val = str(self._full_values.get("ganon_trials") or "set").strip().lower()
            match = (not query) or (query in trials_rec["search"])
            trials_rec["widget"].setVisible(match and gt_val == "set")
        at_rec = self._setting_rows.get("adult_trade_count")
        if at_rec is not None:
            at_val = str(self._full_values.get("adult_trade") or "vanilla").strip().lower()
            match = (not query) or (query in at_rec["search"])
            at_rec["widget"].setVisible(match and at_val == "reduced")
        for g_name, (g_setting, g_mode) in _GOAL_COUNT_KEYS.items():
            g_rec = self._setting_rows.get(g_name)
            if g_rec is not None:
                cur_mode = str(self._full_values.get(g_setting) or "vanilla").strip().lower()
                match = (not query) or (query in g_rec["search"])
                g_rec["widget"].setVisible(match and cur_mode == g_mode)
        gh_val = str(self._full_values.get("gossip_stall_hints") or "off").strip().lower()
        for sub_name in ("gossip_stall_minutes", "gossip_stall_followup", "gossip_stall_mask"):
            sub_rec = self._setting_rows.get(sub_name)
            if sub_rec is not None:
                match = (not query) or (query in sub_rec["search"])
                sub_rec["widget"].setVisible(match and gh_val != "off")

    def _reconcile_dependent_options(self, changed_key: str = "") -> None:
        """Keep paired constraints valid (e.g. 1 <= big_poe_first_count < big_poe_count <= 10)."""
        if "big_poe_first_count" in self._full_values and "big_poe_count" in self._full_values:
            c1 = self._full_values.get("big_poe_first_count")
            c2 = self._full_values.get("big_poe_count")
            if type(c1) is int and type(c2) is int and c2 <= c1:
                if changed_key == "big_poe_first_count":
                    new_c2 = min(10, c1 + 1)
                    self._full_values["big_poe_count"] = new_c2
                    self._sync_single_option_widget("big_poe_count", new_c2)
                else:
                    new_c1 = max(1, c2 - 1)
                    self._full_values["big_poe_first_count"] = new_c1
                    self._sync_single_option_widget("big_poe_first_count", new_c1)

    def _sync_single_option_widget(self, name: str, val: Any) -> None:
        entry = self._option_widgets.get(name)
        if entry is None:
            return
        kind, widget = entry
        prev = self._updating
        self._updating = True
        try:
            if kind == "int":
                if str(val).lower() not in ("random", "randomized"):
                    clamped = max(widget.minimum(), min(widget.maximum(), int(val)))
                    widget.setValue(clamped)
            elif kind == "int_or_random":
                low = str(val).lower()
                if low in ("random", "randomized"):
                    target: Any = "random"
                elif low in _NAMED_INT_LABELS:
                    target = low
                else:
                    target = int(val)
                idx = widget.findData(target)
                if idx >= 0:
                    widget.setCurrentIndex(idx)
            elif kind == "choice":
                idx = widget.findData(val)
                if idx >= 0:
                    widget.setCurrentIndex(idx)
        finally:
            self._updating = prev

    _set_widget_value = _sync_single_option_widget

    def _push_full_options_to_state(self) -> None:
        if self._syncing_state:
            return
        self._syncing_state = True
        try:
            self.state.set_full_options(self._full_values)
        finally:
            self._syncing_state = False

    def _on_state_full_options_changed(self, values: Dict[str, Any]) -> None:
        if self._syncing_state:
            return
        self._syncing_state = True
        try:
            if values != self._full_values:
                self._apply_full_dict(values)
        finally:
            self._syncing_state = False

    def _on_option_changed(self, name: str, value: Any) -> None:
        if self._updating:
            return
        self._full_values[name] = value
        self._reconcile_dependent_options(changed_key=name)
        if name in ("key_rings", "ganon_trials", "gossip_stall_hints", "bridge", "shuffle_ganon_bosskey", "adult_trade"):
            self._sync_key_rings_visibility()
        self._update_changes_and_presets()
        self._push_full_options_to_state()

    def _on_list_changed(self, name: str) -> None:
        if self._updating:
            return
        entry = self._option_widgets.get(name)
        if entry is None:
            return
        cbs = entry[1]
        self._full_values[name] = tuple(val for val, cb in cbs.items() if cb.isChecked())
        self._update_changes_and_presets()
        self._push_full_options_to_state()

    def _apply_preset(self, key: str) -> None:
        self._base_preset = key
        self._active_seed_loadout = ""
        self._loadout_store.set_active_name("")
        self._apply_full_dict(rando_options.preset(key))
        self._refresh_seed_loadout_pills()

    def _reset_to_preset(self) -> None:
        self._apply_full_dict(rando_options.preset(self._base_preset))

    def _reset_option(self, name: str) -> None:
        base = rando_options.validate(rando_options.preset(self._base_preset))
        if name in base:
            vals = dict(self._full_values)
            vals[name] = base[name]
            if name in ("big_poe_first_count", "big_poe_count"):
                c1 = vals.get("big_poe_first_count")
                c2 = vals.get("big_poe_count")
                if type(c1) is int and type(c2) is int and c2 <= c1:
                    if name == "big_poe_first_count":
                        vals["big_poe_count"] = min(10, c1 + 1)
                    else:
                        vals["big_poe_first_count"] = max(1, c2 - 1)
            self._apply_full_dict(vals)

    def _apply_full_dict(self, values: Dict[str, Any]) -> None:
        self._updating = True
        try:
            self._full_values = dict(rando_options.validate(values))
            for name, (kind, widget) in self._option_widgets.items():
                val = self._full_values.get(name)
                if kind == "bool":
                    widget.setChecked(bool(val))
                elif kind == "int":
                    if str(val).lower() in ("random", "randomized"):
                        self._full_values[name] = "random"
                        continue
                    clamped = max(widget.minimum(), min(widget.maximum(), int(val)))
                    widget.setValue(clamped)
                    self._full_values[name] = clamped
                elif kind == "int_or_random":
                    low = str(val).lower()
                    if low in ("random", "randomized"):
                        idx = widget.findData("random")
                        if idx >= 0:
                            widget.setCurrentIndex(idx)
                        self._full_values[name] = "random"
                    elif low in _NAMED_INT_LABELS:
                        idx = widget.findData(low)
                        if idx >= 0:
                            widget.setCurrentIndex(idx)
                        self._full_values[name] = low
                    else:
                        opt = rando_options.BY_NAME.get(name)
                        iv = int(val)
                        if opt is not None:
                            iv = max(int(opt.minimum), min(int(opt.maximum), iv))
                        idx = widget.findData(iv)
                        if idx >= 0:
                            widget.setCurrentIndex(idx)
                        self._full_values[name] = iv
                elif kind == "choice":
                    idx = widget.findData(val)
                    if idx >= 0:
                        widget.setCurrentIndex(idx)
                elif kind == "list":
                    chosen = set(val or ())
                    for item_val, cb in widget.items():
                        cb.setChecked(item_val in chosen)
            self._refresh_starting_items_preview()
        finally:
            self._updating = False
        self._sync_key_rings_visibility()
        self._update_changes_and_presets()
        self._push_full_options_to_state()

    def _update_preset_highlight(self) -> None:
        self._update_changes_and_presets()

    def _update_changes_and_presets(self) -> None:
        try:
            current_vals = rando_options.validate(self._full_values)
        except Exception:
            return
        matched = None
        for key, _title, _desc in PRESET_CARDS:
            p_vals = dict(
                rando_options.validate(rando_options.preset(key)),
                fast_chests=current_vals["fast_chests"],
                auto_skip_cutscenes=current_vals["auto_skip_cutscenes"],
            )
            if p_vals == current_vals:
                matched = key
                break
        if matched:
            self._base_preset = matched
        for key, card in self._preset_cards.items():
            card.set_selected(key == self._base_preset)

        base = rando_options.validate(rando_options.preset(self._base_preset))
        counts: Dict[str, int] = {}
        for name, rec in self._setting_rows.items():
            cw = rec.get("changed_wrap")
            if cw is None or name not in base or name in ("fast_chests", "auto_skip_cutscenes"):
                continue
            changed = current_vals.get(name) != base.get(name)
            cw.setVisible(changed)
            if changed:
                counts[rec["group"]] = counts.get(rec["group"], 0) + 1
        self._changed_count = counts
        self._show_setting_group()
        self._update_action_bar()

    def _update_action_bar(self) -> None:
        if not hasattr(self, "_action_preset"):
            return
        names = {k: title for k, title, _ in PRESET_CARDS}
        base_title = names.get(self._base_preset, "Custom")
        changed = sum(self._changed_count.values())
        self._action_preset.setText(base_title)
        if changed:
            self._action_changes.setText(f"+ {changed} change" + ("s" if changed > 1 else ""))
            self._action_reset.setText(f"Reset to {base_title}")
            self._action_changes.show()
            self._action_reset.show()
        else:
            self._action_changes.hide()
            self._action_reset.hide()
        if not self._is_generating:
            seed = self.seed_edit.text().strip() or "?"
            self._action_note.setText(f"Seed {seed} · Close the game first; the previous seed is archived.")

    def build_settings(self) -> Settings:
        seed_text = self.seed_edit.text().strip() or secrets.token_hex(8)
        self.seed_edit.setText(seed_text)
        full = dict(rando_options.validate(self._full_values))
        auto_skip_cb = self._skip_cbs["auto_skip_cutscenes"].isChecked() if "auto_skip_cutscenes" in self._skip_cbs else False
        full["auto_skip_cutscenes"] = bool(auto_skip_cb)
        in_game_toasts_cb = (
            self._skip_cbs["in_game_toasts"].isChecked() if "in_game_toasts" in self._skip_cbs else True
        )
        econ_combo = self._game_combos.get("economy_preset")
        economy_preset = str(econ_combo.currentData() or DEFAULT_ECONOMY_PRESET) if econ_combo is not None else DEFAULT_ECONOMY_PRESET
        custom_rupees = dict(self._custom_rupee_replacements) if economy_preset == "custom" else {}
        return Settings(
            seed=seed_text,
            randomize_chests=False,
            avoid_vanilla=True,
            open_forest=self._game_cbs["open_forest"].isChecked() if "open_forest" in self._game_cbs else True,
            economy_preset=economy_preset,
            custom_rupee_replacements=custom_rupees,
            skip_locked_cutscenes=self._manual_skip_values()[0],
            skip_auto_dialogues=self._manual_skip_values()[1],
            skip_chest_cutscenes=self._skip_cbs["skip_chest_cutscenes"].isChecked(),
            auto_skip_cutscenes=bool(auto_skip_cb),
            skulltulas_always_present=self._game_cbs["skulltulas_always_present"].isChecked() if "skulltulas_always_present" in self._game_cbs else False,
            in_game_toasts=bool(in_game_toasts_cb),
            full=full,
        )

    def _copy_seed_string(self) -> None:
        try:
            text = settings_string.encode(self.build_settings())
            QApplication.clipboard().setText(text)
            self.state.status_changed.emit(
                "Seed string copied (" + str(len(text)) + " characters). Share it with version " + __version__ + "."
            )
        except Exception as exc:
            QMessageBox.warning(self, "Copy seed string", str(exc))

    def _import_seed_string(self) -> None:
        clip = (QApplication.clipboard().text() or "").strip()
        initial = clip if clip.upper().startswith(settings_string.PREFIX) else ""
        text, ok = QInputDialog.getText(
            self,
            "Paste a seed string",
            "Seed string (starts with " + settings_string.PREFIX + "):",
            text=initial,
        )
        if not ok or not text.strip():
            return
        try:
            settings, version = settings_string.decode(text)
            if version != GENERATOR_VERSION:
                ans = QMessageBox.question(
                    self,
                    "Other randomizer version",
                    "This seed string comes from generator " + str(version)
                    + "; this application uses " + str(GENERATOR_VERSION)
                    + ". Import anyway?",
                )
                if ans != QMessageBox.StandardButton.Yes:
                    return
            self.apply_settings(settings)
            self.state.status_changed.emit("Seed string imported: " + settings.seed)
        except Exception as exc:
            QMessageBox.warning(self, "Import seed string", str(exc))

    def _midna_win(self) -> Any:
        if self._get_midna_window is None:
            return None
        try:
            return self._get_midna_window()
        except Exception:
            return None

    def _refresh_seed_loadout_pills(self) -> None:
        if not hasattr(self, "_seed_loadout_pills_lay"):
            return
        while self._seed_loadout_pills_lay.count():
            child = self._seed_loadout_pills_lay.takeAt(0)
            w = child.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

        loadouts = self._loadout_store.list_loadouts()
        if self._active_seed_loadout and self._active_seed_loadout not in loadouts:
            self._active_seed_loadout = ""

        names = sorted(loadouts.keys(), key=str.casefold)
        for lname in names[:12]:
            is_cur = (lname == self._active_seed_loadout)
            pdata = loadouts.get(lname) or {}
            mod_link = str(pdata.get("linked_mod_loadout") or "").strip()
            lbl = ("★ " + lname) if is_cur else lname
            btn = QPushButton(lbl, self._seed_loadout_pills_host)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            tip = "Apply seed loadout: " + lname
            if mod_link:
                tip += " (Paired with Midna mod loadout: " + mod_link + ")"
            btn.setToolTip(tip)
            if is_cur:
                btn.setStyleSheet(
                    "QPushButton { background-color: " + COLORS["gold_soft"] + "; color: " + COLORS["gold_text"] + "; "
                    "border: 1px solid " + COLORS["gold"] + "; border-radius: 11px; padding: 3px 11px; font-weight: 700; }"
                )
            else:
                btn.setStyleSheet(
                    "QPushButton { background-color: " + COLORS["field"] + "; color: " + COLORS["text"] + "; "
                    "border: 1px solid " + COLORS["line_strong"] + "; border-radius: 11px; padding: 3px 11px; font-weight: 600; }"
                    "QPushButton:hover { background-color: " + COLORS["field_hover"] + "; border-color: " + COLORS["green"] + "; }"
                )
            btn.clicked.connect(lambda _c=False, n=lname: self._apply_seed_loadout(n))
            self._seed_loadout_pills_lay.addWidget(btn)

        if not names:
            empty_lbl = QLabel("(None saved yet)", self._seed_loadout_pills_host)
            empty_lbl.setObjectName("SmallLabel")
            self._seed_loadout_pills_lay.addWidget(empty_lbl)
        self._seed_loadout_pills_lay.invalidate()
        self._seed_loadout_pills_host.updateGeometry()

        self.btn_save_seed_loadout.setEnabled(bool(self._active_seed_loadout))
        if self._active_seed_loadout:
            short_n = self._active_seed_loadout[:14]
            self.btn_save_seed_loadout.setText("Save " + chr(39) + short_n + chr(39))
            cur_entry = loadouts.get(self._active_seed_loadout) or {}
            linked_mod = str(cur_entry.get("linked_mod_loadout") or "").strip()
            if linked_mod:
                self.seed_loadout_pair_lbl.setText(
                    "Paired with Midna Mod Loadout: " + linked_mod + " (applied automatically when this seed loadout is chosen)"
                )
                self.seed_loadout_pair_lbl.show()
            else:
                self.seed_loadout_pair_lbl.setText(
                    "Active seed loadout: " + self._active_seed_loadout + " · Mod loadout kept independent (use Manage ▾ to pair)"
                )
                self.seed_loadout_pair_lbl.show()
        else:
            self.btn_save_seed_loadout.setText("Save")
            self.seed_loadout_pair_lbl.hide()

    def _capture_seed_loadout_kwargs(self) -> Dict[str, Any]:
        coerced, _ = coerce_full_options(self._full_values)
        econ_combo = self._game_combos.get("economy_preset")
        economy_preset = str(econ_combo.currentData() or DEFAULT_ECONOMY_PRESET) if econ_combo is not None else DEFAULT_ECONOMY_PRESET
        return {
            "open_forest": self._game_cbs["open_forest"].isChecked() if "open_forest" in self._game_cbs else True,
            "skulltulas_always_present": self._game_cbs["skulltulas_always_present"].isChecked() if "skulltulas_always_present" in self._game_cbs else False,
            "economy_preset": economy_preset,
            "skip_locked_cutscenes": self._manual_skip_values()[0],
            "skip_auto_dialogues": self._manual_skip_values()[1],
            "skip_chest_cutscenes": self._skip_cbs["skip_chest_cutscenes"].isChecked(),
            "auto_skip_cutscenes": self._skip_cbs["auto_skip_cutscenes"].isChecked() if "auto_skip_cutscenes" in self._skip_cbs else False,
            "in_game_toasts": self._skip_cbs["in_game_toasts"].isChecked() if "in_game_toasts" in self._skip_cbs else True,
            "full_values": coerced,
        }

    def _save_or_update_seed_loadout(self) -> None:
        if self._active_seed_loadout and self._loadout_store.get_loadout(self._active_seed_loadout):
            try:
                self._loadout_store.save_loadout(self._active_seed_loadout, **self._capture_seed_loadout_kwargs())
                self._refresh_seed_loadout_pills()
                self.state.status_changed.emit("Updated seed loadout: " + self._active_seed_loadout)
            except Exception as exc:
                QMessageBox.warning(self, "Save seed loadout", str(exc))
        else:
            self._prompt_new_seed_loadout()

    def _prompt_new_seed_loadout(self) -> None:
        name, ok = QInputDialog.getText(
            self,
            "New Seed Loadout",
            "Seed loadout name (e.g. Fast Adult Keysanity, Chill Co-op):",
        )
        if not ok or not name.strip():
            return
        clean = name.strip()
        try:
            self._loadout_store.save_loadout(clean, **self._capture_seed_loadout_kwargs())
            self._active_seed_loadout = clean
            self._refresh_seed_loadout_pills()
            self.state.status_changed.emit("Saved seed loadout: " + clean)
        except Exception as exc:
            QMessageBox.warning(self, "New seed loadout", str(exc))

    def _apply_seed_loadout(
        self,
        name: str,
        *,
        apply_paired_mod: bool = True,
        silent_status: bool = False,
    ) -> bool:
        resolved = self._loadout_store.resolve_loadout_payload(name)
        if resolved is None:
            return False
        payload, notes = resolved
        self._active_seed_loadout = name
        self._loadout_store.set_active_name(name)

        if "open_forest" in self._game_cbs:
            self._game_cbs["open_forest"].setChecked(bool(payload["open_forest"]))
        if "skulltulas_always_present" in self._game_cbs:
            self._game_cbs["skulltulas_always_present"].setChecked(bool(payload["skulltulas_always_present"]))
        if "economy_preset" in self._game_combos:
            econ_combo = self._game_combos["economy_preset"]
            econ_idx = econ_combo.findData(str(payload.get("economy_preset") or DEFAULT_ECONOMY_PRESET))
            econ_combo.setCurrentIndex(econ_idx if econ_idx >= 0 else 0)
        self._set_manual_skip(
            bool(payload.get("skip_locked_cutscenes", True)),
            bool(payload.get("skip_auto_dialogues", True)),
        )
        for k in ("skip_chest_cutscenes", "auto_skip_cutscenes", "in_game_toasts"):
            if k in self._skip_cbs:
                self._skip_cbs[k].setChecked(bool(payload.get(k, k != "auto_skip_cutscenes")))
        self._apply_full_dict(payload["full"])

        paired_mod = str(payload.get("linked_mod_loadout") or "").strip()
        mod_applied = False
        if apply_paired_mod and paired_mod:
            mod_applied = apply_midna_preset_headless_or_live(paired_mod, self._midna_win())

        self._refresh_seed_loadout_pills()
        if not silent_status:
            msg = "Applied seed loadout: " + name
            if mod_applied:
                msg += " + Mod Loadout: " + paired_mod
            elif notes:
                msg += " (" + str(len(notes)) + " legacy option(s) updated)"
            self.state.status_changed.emit(msg)
        return True

    def _open_seed_loadouts_menu(self) -> None:
        menu = QMenu(self)
        act_new = menu.addAction("+ Save Current Settings as New Loadout…")
        act_new.triggered.connect(self._prompt_new_seed_loadout)

        loadouts = self._loadout_store.list_loadouts()
        if loadouts:
            menu.addSeparator()
            apply_m = menu.addMenu("Apply Seed Loadout")
            ren_m = menu.addMenu("Rename Seed Loadout")
            dup_m = menu.addMenu("Duplicate Seed Loadout")
            del_m = menu.addMenu("Delete Seed Loadout")

            for lname in sorted(loadouts.keys(), key=str.casefold):
                pdata = loadouts.get(lname) or {}
                linked_mod = str(pdata.get("linked_mod_loadout") or "").strip()
                disp = (lname + "  ·  Mods: " + linked_mod) if linked_mod else lname
                a = apply_m.addAction(disp)
                a.triggered.connect(lambda _c=False, n=lname: self._apply_seed_loadout(n))

                r = ren_m.addAction(lname + "…")
                def _do_ren(_c=False, n=lname):
                    nn, ok = QInputDialog.getText(self, "Rename Seed Loadout", "New name:", text=n)
                    if ok and nn.strip():
                        try:
                            self._loadout_store.rename_loadout(n, nn.strip())
                            if self._active_seed_loadout == n:
                                self._active_seed_loadout = nn.strip()
                            self._refresh_seed_loadout_pills()
                        except Exception as exc:
                            QMessageBox.warning(self, "Rename seed loadout", str(exc))
                r.triggered.connect(_do_ren)

                dup = dup_m.addAction(lname + "…")
                def _do_dup(_c=False, n=lname):
                    nn, ok = QInputDialog.getText(self, "Duplicate Seed Loadout", "Copy name:", text=n + " (Copy)")
                    if ok and nn.strip():
                        try:
                            self._loadout_store.duplicate_loadout(n, nn.strip())
                            self._active_seed_loadout = nn.strip()
                            self._refresh_seed_loadout_pills()
                        except Exception as exc:
                            QMessageBox.warning(self, "Duplicate seed loadout", str(exc))
                dup.triggered.connect(_do_dup)

                d = del_m.addAction(lname)
                def _do_del(_c=False, n=lname):
                    self._loadout_store.delete_loadout(n)
                    if self._active_seed_loadout == n:
                        self._active_seed_loadout = ""
                    self._refresh_seed_loadout_pills()
                    self.state.status_changed.emit("Deleted seed loadout: " + n)
                d.triggered.connect(_do_del)

            if self._active_seed_loadout and self._active_seed_loadout in loadouts:
                menu.addSeparator()
                pair_m = menu.addMenu("Pair " + chr(39) + self._active_seed_loadout[:18] + chr(39) + " with Midna Mod Loadout")
                cur_link = str((loadouts.get(self._active_seed_loadout) or {}).get("linked_mod_loadout") or "").strip()
                act_indep = pair_m.addAction(("✓ " if not cur_link else "") + "(None — Keep Mod Loadout Independent)")
                def _clear_pair(_c=False):
                    self._loadout_store.set_linked_mod_loadout(self._active_seed_loadout, "")
                    self._refresh_seed_loadout_pills()
                    self.state.status_changed.emit("Unpaired mod loadout from " + self._active_seed_loadout)
                act_indep.triggered.connect(_clear_pair)

                mod_names = list_available_midna_presets(self._midna_win())
                if mod_names:
                    pair_m.addSeparator()
                    for mname in mod_names:
                        ma = pair_m.addAction(("✓ " if cur_link == mname else "") + mname)
                        def _set_pair(_c=False, target_m=mname):
                            self._loadout_store.set_linked_mod_loadout(self._active_seed_loadout, target_m)
                            self._refresh_seed_loadout_pills()
                            self.state.status_changed.emit(
                                "Paired seed loadout " + chr(39) + self._active_seed_loadout + chr(39) + " with mod loadout " + chr(39) + target_m + chr(39)
                            )
                        ma.triggered.connect(_set_pair)
                else:
                    no_m = pair_m.addAction("(Save a Mod Loadout in Midna" + chr(39) + "s Devotion first)")
                    no_m.setEnabled(False)
        else:
            empty_act = menu.addAction("(No saved seed loadouts yet)")
            empty_act.setEnabled(False)

        menu.exec(self.btn_manage_seed_loadouts.mapToGlobal(self.btn_manage_seed_loadouts.rect().bottomLeft()))

    def _import_settings_or_yaml_file(self) -> None:
        chosen = native_dialogs.ask_open_file(
            title="Import settings (.json) or Archipelago YAML (.yaml / .yml)",
            initialdir="",
            filetypes=[
                ("Settings or YAML", "*.json *.yaml *.yml"),
                ("JSON settings", "*.json"),
                ("Archipelago YAML", "*.yaml *.yml"),
                ("All files", "*.*"),
            ],
            qt_parent=self,
        )
        if not chosen:
            return
        p = Path(chosen)
        try:
            text = p.read_text(encoding="utf-8")
            if p.suffix.lower() in (".yaml", ".yml"):
                vals, ignored = rando_options.from_ap_yaml(text)
                of_val = extract_ap_yaml_open_forest(text)
                if of_val is not None and "open_forest" in self._game_cbs:
                    self._game_cbs["open_forest"].setChecked(of_val)
                coerced, c_notes = coerce_full_options(vals)
                if "auto_skip_cutscenes" in vals and "auto_skip_cutscenes" in self._skip_cbs:
                    self._skip_cbs["auto_skip_cutscenes"].setChecked(bool(coerced.get("auto_skip_cutscenes")))
                self._active_seed_loadout = ""
                self._apply_full_dict(coerced)
                self._refresh_seed_loadout_pills()
                all_notes = list(ignored) + list(c_notes)
                if all_notes:
                    preview = chr(10).join("• " + n for n in all_notes[:10])
                    QMessageBox.information(
                        self,
                        "YAML imported with notes",
                        "Imported YAML settings." + chr(10) + chr(10) + preview,
                    )
                self.state.status_changed.emit("Imported Archipelago YAML: " + p.name)
            else:
                raw = json.loads(text)
                if not isinstance(raw, dict):
                    raise ValueError("Invalid JSON settings file.")
                s_dict = raw.get("settings") if isinstance(raw.get("settings"), dict) else raw
                if "full" in s_dict and isinstance(s_dict.get("full"), dict):
                    coerced, _ = coerce_full_options(s_dict["full"])
                    s_copy = dict(s_dict)
                    s_copy["full"] = coerced
                    settings = Settings.from_dict(s_copy)
                    self._active_seed_loadout = ""
                    self.apply_settings(settings)
                else:
                    coerced, _ = coerce_full_options(s_dict)
                    self._active_seed_loadout = ""
                    self._apply_full_dict(coerced)
                self._refresh_seed_loadout_pills()
                self.state.status_changed.emit("Imported settings file: " + p.name)
        except Exception as exc:
            QMessageBox.warning(self, "Import settings", str(exc))

    def _export_settings_or_yaml_file(self) -> None:
        chosen = native_dialogs.ask_save_file(
            title="Export settings (.json) or Archipelago YAML (.yaml)",
            initialdir="",
            initialfile="oot_rando_settings.json",
            defaultextension=".json",
            filetypes=[
                ("JSON settings", "*.json"),
                ("Archipelago YAML", "*.yaml"),
            ],
            qt_parent=self,
        )
        if not chosen:
            return
        p = Path(chosen)
        try:
            settings = self.build_settings()
            if p.suffix.lower() in (".yaml", ".yml"):
                from oot_rando.archipelago.bridge import to_ap_yaml

                yaml_txt = to_ap_yaml(
                    settings.full or rando_options.defaults(),
                    name=self.state.slot or "Player",
                    open_forest=settings.open_forest,
                )
                p.write_text(yaml_txt, encoding="utf-8")
                self.state.status_changed.emit("Exported Archipelago YAML: " + str(p))
            else:
                p.write_text(json.dumps(settings.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
                self.state.status_changed.emit("Exported settings JSON: " + str(p))
        except Exception as exc:
            QMessageBox.warning(self, "Export settings", str(exc))

    def _manual_skip_values(self) -> Tuple[bool, bool]:
        """(skip_locked_cutscenes, skip_auto_dialogues) for the single + skip toggle."""
        if self._manual_skip_split is not None:
            return self._manual_skip_split
        cb = self._skip_cbs.get("manual_skip")
        on = cb.isChecked() if cb is not None else True
        return on, on

    def _set_manual_skip(self, locked: bool, auto: bool) -> None:
        cb = self._skip_cbs.get("manual_skip")
        if cb is not None:
            cb.setChecked(locked and auto)
        self._manual_skip_split = None if locked == auto else (locked, auto)

    def _clear_manual_skip_split(self, _checked: bool = False) -> None:
        self._manual_skip_split = None

    def apply_settings(self, settings: Settings) -> None:
        self.seed_edit.setText(settings.seed)
        if "open_forest" in self._game_cbs:
            self._game_cbs["open_forest"].setChecked(bool(settings.open_forest))
        if "skulltulas_always_present" in self._game_cbs:
            self._game_cbs["skulltulas_always_present"].setChecked(bool(settings.skulltulas_always_present))
        self._custom_rupee_replacements = dict(getattr(settings, "custom_rupee_replacements", None) or {})
        if "economy_preset" in self._game_combos:
            econ_combo = self._game_combos["economy_preset"]
            econ_val = str(getattr(settings, "economy_preset", DEFAULT_ECONOMY_PRESET) or DEFAULT_ECONOMY_PRESET)
            if econ_val == "custom" and econ_combo.findData("custom") < 0:
                econ_combo.addItem(ECONOMY_PRESETS["custom"].label, "custom")
            econ_idx = econ_combo.findData(econ_val)
            econ_combo.setCurrentIndex(econ_idx if econ_idx >= 0 else 0)
        for key, cb in self._skip_cbs.items():
            if key == "manual_skip":
                continue
            cb.setChecked(bool(getattr(settings, key, False)))
        self._set_manual_skip(bool(settings.skip_locked_cutscenes), bool(settings.skip_auto_dialogues))
        if "auto_skip_cutscenes" in self._skip_cbs:
            self._skip_cbs["auto_skip_cutscenes"].setChecked(
                bool(settings.auto_skip_cutscenes or (settings.full or {}).get("auto_skip_cutscenes"))
            )
        if settings.full is not None:
            self._apply_full_dict(settings.full)

    def start_regeneration(
        self, settings: Settings, suggested_party_name: str = ""
    ) -> None:
        try:
            if settings.full is not None:
                self.apply_settings(settings)
            else:
                self.seed_edit.setText(settings.seed)
        except Exception:
            pass
        self._suggested_party_name = suggested_party_name.strip()
        try:
            self._start_generate(override_settings=settings, is_regeneration=True)
        finally:
            self._suggested_party_name = ""

    def _start_generate(
        self,
        _checked: bool = False,
        *,
        override_settings: Optional[Settings] = None,
        is_regeneration: bool = False,
    ) -> None:
        if self._worker is not None and self._worker.isRunning():
            return
        win = self.window()
        if not self.state.nup or not Path(self.state.nup).is_file():
            msg_nup = "Choose your OoT Remake .nup file in Setup first."
            if hasattr(win, "show_notice"):
                win.show_notice(
                    "warn",
                    "Game file missing",
                    msg_nup,
                    actions=[("Open Setup ›", lambda: win.show_page("setup"))],
                )
            else:
                QMessageBox.warning(self, "Game file missing", msg_nup)
            return
        ctx = self.state.party_context
        effective_mods = (
            str(ctx["mods"])
            if (is_regeneration and isinstance(ctx, dict) and ctx.get("mods"))
            else str(self.state.mods or "")
        )
        if not effective_mods or not Path(effective_mods).is_dir():
            msg_mods = "Choose your Mods folder in Setup first."
            if hasattr(win, "show_notice"):
                win.show_notice(
                    "warn",
                    "Mods folder missing",
                    msg_mods,
                    actions=[("Open Setup ›", lambda: win.show_page("setup"))],
                )
            else:
                QMessageBox.warning(self, "Mods folder missing", msg_mods)
            return
        try:
            settings = (
                override_settings
                if override_settings is not None
                else self.build_settings()
            )
            settings.validate_supported()
        except Exception as exc:
            QMessageBox.warning(self, "Invalid settings", str(exc))
            return

        party_job = None
        pp = self._parties_page
        parties_on = (
            pp is not None
            and getattr(pp, "_parties_enabled", False)
            and getattr(pp, "party_library", None) is not None
        )
        if parties_on:
            from PySide6.QtWidgets import QInputDialog
            from oot_rando.gui_qt.midna_bridge import generate_for_party

            default_party = (
                getattr(self, "_suggested_party_name", "") or settings.seed
            )
            party_name, ok = QInputDialog.getText(
                self, "New party", "Party name:", text=default_party
            )
            if not ok or not party_name.strip():
                return
            party_name = party_name.strip()
            lib = pp.party_library
            continuing = False
            tracker_path: Optional[Path] = None
            active_party: Optional[dict] = None
            if (
                is_regeneration
                and lib.active_id
                and isinstance(ctx, dict)
                and lib.active_id == ctx.get("id")
            ):
                try:
                    active_party = lib.get(lib.active_id)
                except Exception:
                    active_party = dict(ctx)
                if active_party is not None and active_party.get("saves"):
                    continuing = True
                    cand_trk = lib.tracker_dir(lib.active_id) / "tracker.json"
                    if cand_trk.is_file():
                        tracker_path = cand_trk
            if continuing and active_party is not None:
                saves_root = Path(active_party["saves"])
                mods_p = Path(active_party.get("mods") or effective_mods)
            else:
                mods_p = Path(effective_mods)
                saves_root = pp.resolve_save_destination(mods_p, parent=self)
                if saves_root is None:
                    return
            if self._on_pause_services is not None:
                try:
                    self._on_pause_services()
                except Exception:
                    pass
            ap_addr = self.state.ap_address
            out_addr = ap_addr if self.state.party_context else None
            midna_win = (
                self._get_midna_window()
                if self._get_midna_window is not None
                else None
            )
            nup_p = Path(self.state.nup)

            def _party_job(progress):
                return generate_for_party(
                    lib,
                    party_name,
                    nup_p,
                    mods_p,
                    saves_root,
                    settings,
                    progress,
                    ap_address=ap_addr,
                    outgoing_address=out_addr,
                    midna_window=midna_win,
                    continuing=continuing,
                    tracker=tracker_path,
                )

            party_job = _party_job

        self._is_generating = True
        self.log_box.clear()
        self.gen_btn.setEnabled(False)
        self.gen_btn.setText("Generating…")

        self.state.busy_changed.emit(True)
        self.state.status_changed.emit("Generating seed " + settings.seed + "…")

        self._worker = _GenerateThread(
            Path(self.state.nup),
            Path(effective_mods),
            settings,
            party_job=party_job,
            parent=self,
        )
        self._worker.progress.connect(self._on_generate_progress)
        self._worker.finished_ok.connect(self._on_generate_ok)
        self._worker.finished_party.connect(self._on_generate_party_ok)
        self._worker.finished_err.connect(self._on_generate_err)
        self._worker.start()

    def _on_generate_progress(self, line: str) -> None:
        text = str(line or "").strip()
        if not text:
            return
        self.log_box.appendPlainText(text)
        self.state.status_changed.emit(text)

    def _finish_generate_ui(self) -> None:
        self._is_generating = False
        self.state.busy_changed.emit(False)
        self.gen_btn.setEnabled(True)
        self.gen_btn.setText("Generate and install")
        self._update_action_bar()

    def _on_generate_ok(self, installed_dir: str) -> None:
        self._finish_generate_ui()
        self.log_box.appendPlainText("Done! Installed to: " + installed_dir)
        self.state.status_changed.emit("Seed generated and installed.")
        self.seed_generated.emit(installed_dir)

    def _on_generate_party_ok(self, party: dict, seed_dir: str, note: str) -> None:
        self._finish_generate_ui()
        self.log_box.appendPlainText("Done! Party ready: " + str(party.get("name", "")))
        self.party_generated.emit(party, seed_dir, note)

    def _on_generate_err(self, message: str) -> None:
        self._finish_generate_ui()
        self.log_box.appendPlainText("Error: " + message)
        self.state.status_changed.emit("Generation failed.")
        win = self.window()
        if hasattr(win, "show_notice"):
            win.show_notice("error", "Generation failed", message)
        else:
            QMessageBox.warning(self, "Generation failed", message)

    def _sync_turbo_qol(self) -> None:
        if hasattr(self, "turbo_qol_cb"):
            self.turbo_qol_cb.blockSignals(True)
            self.turbo_qol_cb.setChecked(self.state.turbo_enabled)
            self.turbo_qol_cb.blockSignals(False)

    def _sync_toast_qol(self) -> None:
        if "in_game_toasts" in self._skip_cbs and self._skip_cbs["in_game_toasts"].isChecked() != self.state.in_game_toasts:
            cb = self._skip_cbs["in_game_toasts"]
            cb.blockSignals(True)
            cb.setChecked(self.state.in_game_toasts)
            cb.blockSignals(False)
        if hasattr(self, "toast_placement_combo"):
            self.toast_placement_combo.setEnabled(self.state.in_game_toasts)
            want_tp = normalize_toast_placement(self.state.toast_placement)
            idx = self.toast_placement_combo.findData(want_tp)
            if idx >= 0 and self.toast_placement_combo.currentIndex() != idx:
                self.toast_placement_combo.blockSignals(True)
                self.toast_placement_combo.setCurrentIndex(idx)
                self.toast_placement_combo.blockSignals(False)
