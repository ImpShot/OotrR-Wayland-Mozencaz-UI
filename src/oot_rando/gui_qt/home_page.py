"""Classic Home dashboard ported 1:1 to v0.8.5 in native PySide6."""
from datetime import datetime
from pathlib import Path
from typing import Callable, Dict, Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from oot_rando import __version__
from oot_rando.gui_qt.state import QtAppState
from oot_rando.gui_qt.theme_qt import COLORS, grouped_hash

TRACKER_KINDS = {
    "full_chests": "Chest",
    "full_skulltula": "Gold Skulltula",
    "full_freestanding": "Freestanding item",
    "full_shop": "Shop",
    "full_pots": "Pot",
    "full_crates": "Crate",
    "full_beehives": "Beehive",
    "full_bushes": "Bush",
    "full_rocks": "Rock",
    "full_trees": "Tree",
    "full_npc": "NPC",
    "full_scrub": "Business scrub",
    "kokiri_chests": "Chest",
    "world_chests": "Chest",
    "vanilla_chest": "Chest",
    "vanilla_song": "Song",
    "full_boss": "Dungeon reward",
    "full_bossheart": "Boss heart container",
    "full_fairy": "Great fairy",
    "full_quest": "Quest reward",
    "full_master_sword": "Master Sword",
    "full_gerudo_card": "Gerudo Membership Card",
}


class StatusDot(QWidget):
    def __init__(self, state: str = "off", parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._color = QColor(COLORS["faint"])
        self.setFixedSize(10, 10)
        self.set_state(state)

    def set_state(self, state: str) -> None:
        palette = {"ok": COLORS["green"], "warn": COLORS["amber"], "off": COLORS["faint"]}
        self._color = QColor(palette.get(state, COLORS["faint"]))
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self._color)
        painter.drawEllipse(1, 1, 8, 8)


class HomePage(QWidget):
    def __init__(
        self,
        state: QtAppState,
        *,
        on_navigate: Callable[[str], None],
        on_open_seed: Callable[[], None],
        on_open_folder: Callable[[], None],
        on_regenerate: Callable[[], None],
        on_see_available: Optional[Callable[[], None]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.state = state
        self._on_navigate = on_navigate
        self._on_open_seed = on_open_seed
        self._on_open_folder = on_open_folder
        self._on_regenerate = on_regenerate
        self._on_see_available = on_see_available

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        self._scroll = QScrollArea(self)
        self._scroll.setObjectName("PageScroll")
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        outer.addWidget(self._scroll)

        body = QWidget(self._scroll)
        body.setObjectName("PageScrollBody")
        lay = QVBoxLayout(body)
        lay.setContentsMargins(0, 0, 6, 12)
        lay.setSpacing(12)
        self._scroll.setWidget(body)

        # Hero Card
        hero = QFrame(body)
        hero.setObjectName("HeroCard")
        h_lay = QVBoxLayout(hero)
        h_lay.setContentsMargins(28, 24, 28, 24)
        h_lay.setSpacing(0)

        lbl_kicker = QLabel("CURRENT ADVENTURE", hero)
        lbl_kicker.setObjectName("HeroField")
        h_lay.addWidget(lbl_kicker)

        self.seed_lbl = QLabel("No adventure yet", hero)
        self.seed_lbl.setObjectName("HeroTitle")
        self.seed_lbl.setWordWrap(True)
        self.seed_lbl.setContentsMargins(0, 4, 0, 0)
        h_lay.addWidget(self.seed_lbl)

        self.hash_lbl = QLabel("", hero)
        self.hash_lbl.setStyleSheet(
            f"color: {COLORS['sidebar_text']}; font-size: 9.5pt; background: transparent; padding-top: 2px;"
        )
        self.hash_lbl.hide()
        h_lay.addWidget(self.hash_lbl)

        h_lay.addSpacing(12)

        # In-hero regeneration banner (v0.8.5)
        self.regen_box = QFrame(hero)
        self.regen_box.setObjectName("HeroNotice")
        self.regen_box.setStyleSheet(
            f"QFrame#HeroNotice {{ background-color: {COLORS['sidebar_hover']}; border: 1px solid {COLORS['gold']}; border-radius: 8px; }}"
        )
        rg_lay = QVBoxLayout(self.regen_box)
        rg_lay.setContentsMargins(14, 10, 14, 10)
        rg_lay.setSpacing(4)

        rg_title = QLabel("A newer version of this seed can be made", self.regen_box)
        rg_title.setStyleSheet("color: #f4eedc; font-weight: 700; font-size: 10pt; background: transparent;")
        rg_lay.addWidget(rg_title)

        self.regen_text_lbl = QLabel("", self.regen_box)
        self.regen_text_lbl.setWordWrap(True)
        self.regen_text_lbl.setStyleSheet(f"color: {COLORS['sidebar_text']}; font-size: 9.5pt; background: transparent;")
        rg_lay.addWidget(self.regen_text_lbl)

        rg_btns = QHBoxLayout()
        rg_btns.setContentsMargins(0, 4, 0, 0)
        rg_btns.setSpacing(8)
        self.regen_btn = QPushButton("Regenerate", self.regen_box)
        self.regen_btn.setObjectName("GoldButton")
        self.regen_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.regen_btn.clicked.connect(self._on_regenerate)
        rg_btns.addWidget(self.regen_btn)

        self.regen_dismiss_btn = QPushButton("Not now", self.regen_box)
        self.regen_dismiss_btn.setObjectName("HeroSecondary")
        self.regen_dismiss_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.regen_dismiss_btn.clicked.connect(self._dismiss_regeneration)
        rg_btns.addWidget(self.regen_dismiss_btn)
        rg_btns.addStretch(1)
        rg_lay.addLayout(rg_btns)
        self.regen_box.hide()
        h_lay.addWidget(self.regen_box)
        h_lay.addSpacing(8)

        self.progress_bar = QProgressBar(hero)
        self.progress_bar.setObjectName("HeroBar")
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setRange(0, 1)
        self.progress_bar.setValue(0)
        h_lay.addWidget(self.progress_bar)

        self.hint_lbl = QLabel("", hero)
        self.hint_lbl.setObjectName("HeroMuted")
        self.hint_lbl.setWordWrap(True)
        self.hint_lbl.hide()
        h_lay.addWidget(self.hint_lbl)

        row = QHBoxLayout()
        row.setContentsMargins(0, 14, 0, 0)
        row.setSpacing(10)

        self.progress_lbl = QLabel("Create a seed to start playing.", hero)
        self.progress_lbl.setObjectName("HeroProgress")
        row.addWidget(self.progress_lbl)

        self.available_lbl = QLabel("", hero)
        self.available_lbl.setObjectName("HeroMuted")
        row.addWidget(self.available_lbl)

        row.addStretch(1)

        self.secondary_btn = QPushButton("Open a seed…", hero)
        self.secondary_btn.setObjectName("HeroSecondary")
        self.secondary_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        row.addWidget(self.secondary_btn)

        self.primary_btn = QPushButton("Create a seed", hero)
        self.primary_btn.setObjectName("GoldButton")
        self.primary_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        row.addWidget(self.primary_btn)

        h_lay.addLayout(row)
        lay.addWidget(hero)

        # Quick links row (v0.8.5: Spoiler removed from Home, Need help? on the right)
        links_row = QHBoxLayout()
        links_row.setContentsMargins(4, 0, 4, 4)
        links_row.setSpacing(18)
        for text, cb in (
            ("Open a seed…", self._on_open_seed),
            ("Open the folder", self._on_open_folder),
            ("Mod Manager", lambda: self._on_navigate("midnas_devotion")),
        ):
            btn = QPushButton(text, body)
            btn.setObjectName("LinkButton")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(cb)
            links_row.addWidget(btn)
        self.copy_seed_btn = QPushButton("Copy seed string", body)
        self.copy_seed_btn.setObjectName("LinkButton")
        self.copy_seed_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.copy_seed_btn.clicked.connect(self._copy_loaded_seed_string)
        self.copy_seed_btn.hide()
        links_row.addWidget(self.copy_seed_btn)
        links_row.addStretch(1)
        help_btn = QPushButton("Need help?  ›", body)
        help_btn.setObjectName("LinkButton")
        help_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        help_btn.clicked.connect(lambda: self._on_navigate("help"))
        links_row.addWidget(help_btn)
        lay.addLayout(links_row)

        # 4 Status Tiles
        tiles_grid = QGridLayout()
        tiles_grid.setContentsMargins(0, 0, 0, 2)
        tiles_grid.setHorizontalSpacing(12)
        self._tiles: Dict[str, Dict[str, QWidget]] = {}
        for col, (key, title) in enumerate((
            ("game", "GAME FILE"),
            ("mods", "MODS FOLDER"),
            ("save", "SAVE"),
            ("live", "LIVE TRACKING"),
        )):
            tiles_grid.setColumnStretch(col, 1)
            box = QFrame(body)
            box.setObjectName("Card")
            b_lay = QVBoxLayout(box)
            b_lay.setContentsMargins(18, 14, 18, 16)
            b_lay.setSpacing(4)

            t_lbl = QLabel(title, box)
            t_lbl.setObjectName("FieldLabel")
            b_lay.addWidget(t_lbl)

            val_row = QHBoxLayout()
            val_row.setContentsMargins(0, 4, 0, 0)
            val_row.setSpacing(7)
            dot = StatusDot("off", box)
            val_lbl = QLabel("—", box)
            val_lbl.setObjectName("ValueLabel")
            val_row.addWidget(dot)
            val_row.addWidget(val_lbl, 1)
            b_lay.addLayout(val_row)

            detail_lbl = QLabel("", box)
            detail_lbl.setObjectName("SmallLabel")
            detail_lbl.setWordWrap(True)
            detail_lbl.hide()
            b_lay.addWidget(detail_lbl)

            fix_btn = QPushButton("Fix ›", box)
            fix_btn.setObjectName("LinkButton")
            fix_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            fix_btn.hide()
            b_lay.addWidget(fix_btn, 0, Qt.AlignmentFlag.AlignLeft)
            b_lay.addStretch(1)

            tiles_grid.addWidget(box, 0, col)
            self._tiles[key] = {"dot": dot, "value": val_lbl, "detail": detail_lbl, "fix": fix_btn}
        lay.addLayout(tiles_grid)

        # Available Now Card (hidden when no seed is open so empty Home fits on one screen)
        self.avail_card = QFrame(body)
        self.avail_card.setObjectName("Card")
        a_lay = QVBoxLayout(self.avail_card)
        a_lay.setContentsMargins(24, 20, 24, 22)
        a_lay.setSpacing(8)

        a_hdr = QHBoxLayout()
        a_title = QLabel("Available now", self.avail_card)
        a_title.setObjectName("CardHeading")
        a_hdr.addWidget(a_title)
        a_hdr.addStretch(1)

        self.see_all_btn = QPushButton("Open the tracker ›", self.avail_card)
        self.see_all_btn.setObjectName("LinkButton")
        self.see_all_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.see_all_btn.clicked.connect(self._open_available)
        a_hdr.addWidget(self.see_all_btn)
        a_lay.addLayout(a_hdr)

        self._avail_list_host = QWidget(self.avail_card)
        self._avail_list_lay = QVBoxLayout(self._avail_list_host)
        self._avail_list_lay.setContentsMargins(0, 0, 0, 0)
        self._avail_list_lay.setSpacing(0)
        a_lay.addWidget(self._avail_list_host)

        lay.addWidget(self.avail_card)
        lay.addStretch(1)

        self.state.state_changed.connect(self.refresh)
        self.refresh()

    def _open_available(self) -> None:
        if self._on_see_available is not None:
            self._on_see_available()
        else:
            self._on_navigate("tracker")

    def _copy_loaded_seed_string(self) -> None:
        from PySide6.QtWidgets import QApplication, QMessageBox
        from oot_rando.randomizer import settings_string
        from oot_rando.randomizer.randomizer_core import Settings

        manifest = self.state.artifact_manifest or {}
        raw_settings = manifest.get("settings")
        if not isinstance(raw_settings, dict):
            return
        try:
            text = settings_string.encode(Settings.from_dict(raw_settings))
            QApplication.clipboard().setText(text)
            self.state.status_changed.emit(
                "Seed string copied (" + str(len(text)) + " characters)."
            )
        except Exception as exc:
            QMessageBox.warning(self, "Copy seed string", str(exc))

    def _dismiss_regeneration(self) -> None:
        manifest = self.state.artifact_manifest or {}
        sid = manifest.get("seed_id")
        if sid:
            self.state.write_app_state(regen_dismissed=sid)
        self.regen_box.hide()

    def _reconnect_btn(self, btn: QPushButton, callback: Callable[[], None]) -> None:
        prev = getattr(btn, "_bound_cb", None)
        if prev is not None:
            try:
                btn.clicked.disconnect(prev)
            except Exception:
                pass
        btn._bound_cb = callback
        btn.clicked.connect(callback)

    def _set_tile(
        self,
        key: str,
        status: str,
        text: str,
        fix: Optional[Callable[[], None]] = None,
        detail: str = "",
    ) -> None:
        tile = self._tiles[key]
        tile["dot"].set_state(status)
        val_lbl = tile["value"]
        val_lbl.setText(text)
        color = COLORS["amber_text"] if status == "warn" else COLORS["text"]
        val_lbl.setStyleSheet(f"color: {color}; font-weight: 600; background: transparent;")
        det_lbl = tile["detail"]
        det_lbl.setText(detail)
        det_lbl.setVisible(bool(detail))
        fix_btn = tile["fix"]
        if fix is not None:
            self._reconnect_btn(fix_btn, fix)
            fix_btn.show()
        else:
            fix_btn.hide()

    def _save_tile_verdict(self):
        st = self.state
        path = Path(st.save_path) if st.save_path else None
        found = bool(path) and path.is_file()
        detail = ""
        if found and path is not None:
            try:
                stamp = datetime.fromtimestamp(path.stat().st_mtime).strftime("%H:%M")
                detail = f"{path.parent.name} · saved at {stamp}"
            except OSError:
                pass
        if not found:
            return "warn", "Not found", "Start a game and save once.", lambda: self._on_navigate("setup")
        link = getattr(st.tracker, "link", None) if st.tracker else None
        if link == "other":
            return "warn", "Other seed", detail, lambda: self._on_navigate("tracker")
        if link == "linked":
            return "ok", "Linked", detail, None
        return "off", "Found", detail, None

    def refresh(self) -> None:
        st = self.state
        counts = st.tracker_counts if st.tracker else None
        name, seed_hash = st.adventure_name()
        self.seed_lbl.setText(name or "No adventure yet")
        if seed_hash:
            self.hash_lbl.setText("Seed " + grouped_hash(seed_hash))
            self.hash_lbl.show()
        else:
            self.hash_lbl.hide()

        manifest = st.artifact_manifest if isinstance(st.artifact_manifest, dict) else {}
        raw_settings = manifest.get("settings") if isinstance(manifest.get("settings"), dict) else None
        can_copy_seed_str = bool(raw_settings and not raw_settings.get("archipelago"))
        self.copy_seed_btn.setVisible(can_copy_seed_str)

        link = getattr(st.tracker, "link", None) if st.tracker else None
        other_save = bool(st.tracker) and link != "linked"

        if counts and not other_save:
            self.progress_bar.setRange(0, max(counts.get("total", 1), 1))
            self.progress_bar.setValue(counts.get("done", 0))
            self.progress_lbl.setText(str(counts.get("done", 0)) + " / " + str(counts.get("total", 0)) + " found")
            self.available_lbl.setText("·  " + str(counts.get("available", 0)) + " available now")
        else:
            self.progress_bar.setRange(0, 1)
            self.progress_bar.setValue(0)
            self.progress_lbl.setText("Seed installed" if st.artifact else "Create a seed to start playing.")
            self.available_lbl.setText("")

        if other_save:
            self.hint_lbl.setText(
                "Start a new game with this seed, then save once: the tracker links itself to that save."
                if link == "other"
                else "No save of this seed yet. Start a new game, then save once."
            )
            self.progress_bar.hide()
            self.hint_lbl.show()
        else:
            self.hint_lbl.hide()
            self.progress_bar.show()

        if st.artifact:
            self.primary_btn.setText("Continue")
            self._reconnect_btn(self.primary_btn, lambda: self._on_navigate("tracker"))
            self.secondary_btn.setText("New seed")
            self._reconnect_btn(self.secondary_btn, lambda: self._on_navigate("newseed"))
        else:
            self.primary_btn.setText("Create a seed")
            self._reconnect_btn(self.primary_btn, lambda: self._on_navigate("newseed"))
            self.secondary_btn.setText("Open a seed…")
            self._reconnect_btn(self.secondary_btn, self._on_open_seed)

        manifest = st.artifact_manifest or {}
        dismissed = manifest.get("seed_id") and st.app_state.get("regen_dismissed") == manifest.get("seed_id")
        if st.regen_settings is not None and not dismissed:
            made_by = manifest.get("app_version")
            if made_by and str(made_by) == str(__version__):
                lead = f"This seed was made before recent randomizer fixes in version {__version__}. "
            else:
                lead = f"This seed was made by version {made_by or 'older than 0.7.3'}; this is {__version__}. "
            self.regen_text_lbl.setText(
                lead
                + "Regenerating applies the fixes made since, with the same name and settings. Items may be "
                + "placed differently, so a new game may be needed"
                + ("; the original game stays in My Games." if st.party_context else ".")
            )
            self.regen_box.show()
        else:
            self.regen_box.hide()

        go_setup = lambda: self._on_navigate("setup")
        if st.nup and Path(st.nup).is_file():
            self._set_tile("game", "ok", "Found")
        else:
            self._set_tile("game", "warn", "Missing", go_setup)

        if st.mods and Path(st.mods).is_dir():
            self._set_tile("mods", "ok", "PC port" if st.hookshot_root() else "Emulator")
        else:
            self._set_tile("mods", "warn", "Missing", go_setup)

        s_state, s_val, s_det, s_fix = self._save_tile_verdict()
        self._set_tile("save", s_state, s_val, s_fix, s_det)

        if st.tracker and getattr(st.tracker, "live", False) and not getattr(st.tracker, "live_status", ""):
            self._set_tile("live", "ok", "On")
        else:
            self._set_tile("live", "off", "Game not running" if st.tracker else "Waiting for a seed")

        self.avail_card.setVisible(bool(st.artifact))
        if not st.artifact:
            self._scroll.verticalScrollBar().setValue(0)
        self._render_available_list()

    def _render_available_list(self) -> None:
        while self._avail_list_lay.count():
            item = self._avail_list_lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

        states = self.state.check_states
        reachable = [
            chk for chk in self.state.current_checks
            if not states.get(chk["id"], {}).get("completed")
            and states.get(chk["id"], {}).get("access") == "available"
        ]
        self.see_all_btn.setText(f"See all {len(reachable)} ›" if reachable else "Open the tracker ›")
        if not reachable:
            msg = "Nothing new in reach right now." if self.state.tracker else "Open or create a seed to see what you can reach."
            lbl = QLabel(msg, self._avail_list_host)
            lbl.setObjectName("MutedLabel")
            lbl.setContentsMargins(0, 6, 0, 0)
            self._avail_list_lay.addWidget(lbl)
            return

        for idx, chk in enumerate(reachable[:5]):
            if idx:
                line = QFrame(self._avail_list_host)
                line.setObjectName("RuleLine")
                self._avail_list_lay.addWidget(line)
            row_w = QWidget(self._avail_list_host)
            r_lay = QHBoxLayout(row_w)
            r_lay.setContentsMargins(0, 8, 0, 8)
            r_lay.setSpacing(10)
            r_lay.addWidget(StatusDot("ok", row_w))
            name = chk["name"] if chk.get("category") != "world_chests" else "Chest"
            r_lay.addWidget(QLabel(str(chk.get("region") or "Other") + " — " + str(name), row_w), 1)
            kind = QLabel(TRACKER_KINDS.get(chk.get("category", ""), ""), row_w)
            kind.setObjectName("SmallLabel")
            r_lay.addWidget(kind)
            self._avail_list_lay.addWidget(row_w)
