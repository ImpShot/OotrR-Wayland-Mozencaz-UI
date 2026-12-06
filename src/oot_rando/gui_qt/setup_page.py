"""Setup page ported 1:1 to v0.8.5 (inline path checks, Advanced, My Games switch, unified Updates card)."""
import sys
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from oot_rando import __version__, desktop_shortcuts, native_dialogs, updater
from oot_rando.gui_qt.state import QtAppState
from oot_rando.gui_qt.theme_qt import COLORS
from oot_rando.randomizer.mods_folder import validate_mod_directory
from oot_rando.randomizer.randomizer_core import GENERATOR_VERSION

TITLE = "0400486024DEC000"


class _UpdateCheckThread(QThread):
    finished_ok = Signal(object)
    finished_err = Signal(str)

    def __init__(self, experimental: bool, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._experimental = bool(experimental)

    def run(self) -> None:
        try:
            rel = updater.latest_release(experimental=self._experimental)
            self.finished_ok.emit(rel)
        except Exception as exc:
            self.finished_err.emit(str(exc))


class SetupPage(QWidget):
    def __init__(
        self,
        state: QtAppState,
        *,
        on_reload_tracker: Optional[Callable[[], None]] = None,
        on_install_qol: Optional[Callable[..., None]] = None,
        normalize_mods_dir: Optional[Callable[[str], str]] = None,
        on_toggle_parties: Optional[Callable[[bool], None]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.state = state
        self._on_reload_tracker = on_reload_tracker
        self._on_install_qol = on_install_qol
        self._normalize_mods_dir = normalize_mods_dir
        self._on_toggle_parties = on_toggle_parties
        self._update_worker: Optional[_UpdateCheckThread] = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea(self)
        scroll.setObjectName("PageScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        outer.addWidget(scroll)

        body = QWidget(scroll)
        body.setObjectName("PageScrollBody")
        lay = QVBoxLayout(body)
        lay.setContentsMargins(0, 0, 6, 16)
        lay.setSpacing(14)
        scroll.setWidget(body)

        # 1. Game files card with inline path checks & collapsible Advanced section
        game_card, g_lay = self._make_card(
            body,
            "Game files",
            "Seeds are generated straight into the mods folder. The original files stay in place.",
        )
        self.nup_edit, self.nup_check = self._add_path_row(g_lay, "GAME FILE (.NUP)", self._choose_nup)
        self.nup_edit.editingFinished.connect(lambda: self.state.set_nup(self.nup_edit.text()))
        self.nup_edit.textChanged.connect(lambda _t: self.check_paths())

        self.mods_edit, self.mods_check = self._add_path_row(g_lay, "MODS FOLDER", self._choose_mods)
        self.mods_edit.editingFinished.connect(self._commit_mods_edit)
        self.mods_edit.textChanged.connect(lambda _t: self.check_paths())

        self.advanced_btn = QPushButton("Advanced  ▸", game_card)
        self.advanced_btn.setObjectName("LinkButton")
        self.advanced_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.advanced_btn.clicked.connect(self._toggle_advanced)
        g_lay.addWidget(self.advanced_btn, 0, Qt.AlignmentFlag.AlignLeft)

        self.advanced_box = QWidget(game_card)
        adv_lay = QVBoxLayout(self.advanced_box)
        adv_lay.setContentsMargins(0, 4, 0, 0)
        adv_lay.setSpacing(6)

        emu_lbl = QLabel("OTHER EMULATOR EXECUTABLES (OPTIONAL)", self.advanced_box)
        emu_lbl.setObjectName("FieldLabel")
        adv_lay.addWidget(emu_lbl)

        self.emu_edit = QLineEdit(self.advanced_box)
        self.emu_edit.editingFinished.connect(lambda: self.state.set_extra_emulators(self.emu_edit.text()))
        adv_lay.addWidget(self.emu_edit)

        emu_hint = QLabel(
            "Live tracking finds Hookshot, Longshot, Lichii, Ryuchii, Eden, yuzu, suyu, citron and sudachi. "
            "Another yuzu-based emulator? Add its executable name here (comma-separated; on Linux, with or without .exe).",
            self.advanced_box,
        )
        emu_hint.setObjectName("SmallLabel")
        emu_hint.setWordWrap(True)
        adv_lay.addWidget(emu_hint)
        self.advanced_box.hide()
        g_lay.addWidget(self.advanced_box)
        lay.addWidget(game_card)

        # 2. Quality of life only card
        qol_card, q_lay = self._make_card(
            body,
            "Quality of life only",
            "No randomization: only the options below, in their own folder (OoT_QoL).",
        )
        self.qol_intro_cb = QCheckBox("Skip the introduction cutscene", qol_card)
        self.qol_intro_cb.setChecked(self.state.qol_intro_skip)
        self.qol_intro_cb.toggled.connect(self._on_qol_toggled)
        q_lay.addWidget(self.qol_intro_cb)

        self.qol_chests_cb = QCheckBox("Chests (big and small) without cutscene", qol_card)
        self.qol_chests_cb.setChecked(self.state.qol_fast_chests)
        self.qol_chests_cb.toggled.connect(self._on_qol_toggled)
        q_lay.addWidget(self.qol_chests_cb)

        self.qol_toasts_cb = QCheckBox(
            "In-game item toasts (non-blocking HUD notifications && heart/magic freeze fix)",
            qol_card,
        )
        self.qol_toasts_cb.setChecked(self.state.qol_in_game_toasts)
        self.qol_toasts_cb.toggled.connect(self._on_qol_toggled)
        q_lay.addWidget(self.qol_toasts_cb)

        qol_row = QHBoxLayout()
        qol_row.setContentsMargins(0, 6, 0, 0)
        qol_row.addStretch(1)
        qol_note = QLabel("Close the game first. A randomizer seed in the same folder turns it off.", qol_card)
        qol_note.setObjectName("MutedLabel")
        qol_row.addWidget(qol_note)
        self.qol_btn = QPushButton("Install quality of life only", qol_card)
        self.qol_btn.setObjectName("SecondaryButton")
        self.qol_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.qol_btn.clicked.connect(self._handle_qol_click)
        qol_row.addWidget(self.qol_btn)
        q_lay.addLayout(qol_row)
        lay.addWidget(qol_card)

        # 3. Save card
        save_card, s_lay = self._make_card(
            body,
            "Save",
            "The tracker reads your progress.sav. It is found automatically; pick it by hand only if needed.",
        )
        self.auto_save_cb = QCheckBox("Follow the most recent save (every slot)", save_card)
        self.auto_save_cb.toggled.connect(self.state.set_auto_save)
        s_lay.addWidget(self.auto_save_cb)

        sf_lbl = QLabel("SAVE FILE", save_card)
        sf_lbl.setObjectName("FieldLabel")
        sf_lbl.setContentsMargins(0, 6, 0, 0)
        s_lay.addWidget(sf_lbl)

        sf_row = QHBoxLayout()
        sf_row.setSpacing(8)
        self.save_edit = QLineEdit(save_card)
        self.save_edit.editingFinished.connect(lambda: self.state.set_save_path(self.save_edit.text()))
        sf_row.addWidget(self.save_edit, 1)

        choose_save_btn = QPushButton("Choose…", save_card)
        choose_save_btn.setObjectName("SecondaryButton")
        choose_save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        choose_save_btn.clicked.connect(self._choose_save)
        sf_row.addWidget(choose_save_btn)

        detect_btn = QPushButton("Detect", save_card)
        detect_btn.setObjectName("SecondaryButton")
        detect_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        detect_btn.clicked.connect(self.state.detect_save)
        sf_row.addWidget(detect_btn)
        s_lay.addLayout(sf_row)

        prof_lbl = QLabel("PROFILE", save_card)
        prof_lbl.setObjectName("FieldLabel")
        prof_lbl.setContentsMargins(0, 6, 0, 0)
        s_lay.addWidget(prof_lbl)

        prof_row = QHBoxLayout()
        prof_row.setSpacing(8)
        self.slot_edit = QLineEdit(save_card)
        self.slot_edit.setMaximumWidth(220)
        self.slot_edit.editingFinished.connect(lambda: self.state.set_slot(self.slot_edit.text()))
        prof_row.addWidget(self.slot_edit)

        reload_btn = QPushButton("Reload the tracker", save_card)
        reload_btn.setObjectName("SecondaryButton")
        reload_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        reload_btn.clicked.connect(self._handle_reload_tracker)
        prof_row.addWidget(reload_btn)
        prof_row.addStretch(1)
        s_lay.addLayout(prof_row)

        self.conn_status_lbl = QLabel("", save_card)
        self.conn_status_lbl.setObjectName("SmallLabel")
        self.conn_status_lbl.setWordWrap(True)
        s_lay.addWidget(self.conn_status_lbl)

        self.turbo_cb = QCheckBox("Turbo A: hold A in dialogue && press X to skip cutscenes", save_card)
        self.turbo_cb.setChecked(self.state.turbo_enabled)
        self.turbo_cb.toggled.connect(self.state.set_turbo_enabled)
        s_lay.addWidget(self.turbo_cb)

        self.turbo_status_lbl = QLabel("", save_card)
        self.turbo_status_lbl.setObjectName("SmallLabel")
        s_lay.addWidget(self.turbo_status_lbl)
        lay.addWidget(save_card)

        # 4. My Games switch card (v0.8.5)
        mg_card, mg_lay = self._make_card(
            body,
            "My Games",
            "Optional. When on, every generated seed is kept with its own save in a named game that you can "
            "switch between. When off, seeds are installed directly in the mods folder.",
        )
        self.parties_cb = QCheckBox(
            "Keep each adventure with its save (adds My Games to the menu)",
            mg_card,
        )
        self.parties_cb.setChecked(self.state.app_state.get("parties_enabled", True) is not False)
        self.parties_cb.toggled.connect(self._handle_parties_toggled)
        mg_lay.addWidget(self.parties_cb)
        lay.addWidget(mg_card)

        # 5. Unified Updates card (v0.8.5)
        ver_note = (
            f"Installed version: {__version__}"
            + (" (experimental)" if updater.is_prerelease(__version__) else "")
            + f" · generator {GENERATOR_VERSION}."
        )
        upd_card, u_lay = self._make_card(body, "Updates", ver_note)

        upd_row = QHBoxLayout()
        upd_row.setSpacing(14)
        self.check_upd_btn = QPushButton("Check now", upd_card)
        self.check_upd_btn.setObjectName("SecondaryButton")
        self.check_upd_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.check_upd_btn.clicked.connect(self._handle_check_updates)
        upd_row.addWidget(self.check_upd_btn)

        self.startup_upd_cb = QCheckBox("Check at start-up", upd_card)
        self.startup_upd_cb.setChecked(self.state.check_updates)
        self.startup_upd_cb.toggled.connect(self._toggle_startup_check)
        upd_row.addWidget(self.startup_upd_cb)
        upd_row.addStretch(1)
        u_lay.addLayout(upd_row)

        self.exp_cb = QCheckBox("Use experimental versions (pre-releases)", upd_card)
        self.exp_cb.toggled.connect(self.state.set_experimental_updates)
        u_lay.addWidget(self.exp_cb)

        upd_hint = QLabel(
            "Experimental versions get new features first, but may contain bugs or break a seed in progress. "
            "Untick to go back to the latest stable version: it is offered for download, then the application restarts.",
            upd_card,
        )
        upd_hint.setObjectName("SmallLabel")
        upd_hint.setWordWrap(True)
        u_lay.addWidget(upd_hint)
        lay.addWidget(upd_card)

        # 6. Start Menu & App Launcher shortcut card
        sc_sub = (
            "Add OoT Randomizer with its Triforce icon to your Windows Start Menu so you can launch it from anywhere."
            if sys.platform == "win32"
            else "Add OoT Randomizer with its Triforce icon to your Linux application menu and Wayland dock/taskbar."
        )
        sc_card, sc_lay = self._make_card(body, "Start Menu & app launcher", sc_sub)
        self.shortcut_status_lbl = QLabel("", sc_card)
        self.shortcut_status_lbl.setObjectName("SmallLabel")
        self.shortcut_status_lbl.setWordWrap(True)
        sc_lay.addWidget(self.shortcut_status_lbl)

        sc_btn_row = QHBoxLayout()
        sc_btn_row.setContentsMargins(0, 4, 0, 0)
        sc_btn_row.setSpacing(8)

        self.shortcut_install_btn = QPushButton("Create shortcut", sc_card)
        self.shortcut_install_btn.setObjectName("SecondaryButton")
        self.shortcut_install_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.shortcut_install_btn.clicked.connect(self._handle_install_shortcut)
        sc_btn_row.addWidget(self.shortcut_install_btn)

        self.shortcut_remove_btn = QPushButton("Remove shortcut", sc_card)
        self.shortcut_remove_btn.setObjectName("SecondaryButton")
        self.shortcut_remove_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.shortcut_remove_btn.clicked.connect(self._handle_remove_shortcut)
        sc_btn_row.addWidget(self.shortcut_remove_btn)

        sc_btn_row.addStretch(1)
        sc_lay.addLayout(sc_btn_row)
        lay.addWidget(sc_card)

        lay.addStretch(1)
        self.state.state_changed.connect(self.refresh)
        self.refresh()

    def _make_card(self, parent: QWidget, heading: str, subtitle: str):
        card = QFrame(parent)
        card.setObjectName("Card")
        c_lay = QVBoxLayout(card)
        c_lay.setContentsMargins(24, 20, 24, 22)
        c_lay.setSpacing(8)
        h = QLabel(heading, card)
        h.setObjectName("CardHeading")
        c_lay.addWidget(h)
        if subtitle:
            sub = QLabel(subtitle, card)
            sub.setObjectName("MutedLabel")
            sub.setWordWrap(True)
            c_lay.addWidget(sub)
        return card, c_lay

    def _add_path_row(self, parent_lay: QVBoxLayout, label: str, on_choose: Callable[[], None]):
        lbl = QLabel(label)
        lbl.setObjectName("FieldLabel")
        lbl.setContentsMargins(0, 4, 0, 0)
        parent_lay.addWidget(lbl)
        row = QHBoxLayout()
        row.setSpacing(8)
        edit = QLineEdit()
        row.addWidget(edit, 1)
        btn = QPushButton("Browse…")
        btn.setObjectName("SecondaryButton")
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.clicked.connect(on_choose)
        row.addWidget(btn)
        parent_lay.addLayout(row)

        check_lbl = QLabel("")
        check_lbl.setObjectName("SmallLabel")
        check_lbl.setWordWrap(True)
        parent_lay.addWidget(check_lbl)
        return edit, check_lbl

    def _toggle_advanced(self) -> None:
        showing = not self.advanced_box.isVisible()
        self.advanced_box.setVisible(showing)
        self.advanced_btn.setText("Advanced  ▾" if showing else "Advanced  ▸")

    def check_paths(self) -> None:
        """Inline ✓/✕ check under Game file and Mods folder matching v0.8.5."""
        nup = self.nup_edit.text().strip()
        if not nup:
            ok, text = False, "Choose your game file (.nup)."
        elif not Path(nup).is_file():
            ok, text = False, "No file at this path. Choose the .nup file of the game."
        elif Path(nup).suffix.lower() != ".nup":
            ok, text = False, "This is not a .nup file. Choose the .nup file of the game."
        else:
            size = Path(nup).stat().st_size / 1e9
            ok, text = True, f"Game file found ({size:.1f} GB)."
        self.nup_check.setText(("✓ " if ok else "✕ ") + text)
        self.nup_check.setStyleSheet(
            f"color: {COLORS['green'] if ok else COLORS['red']}; font-size: 9pt; background: transparent;"
        )

        mods = self.mods_edit.text().strip()
        where = (
            "PC port: the mods folder next to the game exe (Hookshot, Longshot…). "
            f"Emulator: the title folder {TITLE} in its load folder."
        )
        if not mods:
            ok, text = False, "Choose where seeds go. " + where
        else:
            try:
                folder = validate_mod_directory(mods)
                ok = True
                text = (
                    f"PC port: {folder.parent.name}/mods. Each seed gets its own sub-folder."
                    if folder.name.lower() == "mods"
                    else f"Emulator title folder ({TITLE})."
                )
                if not folder.exists():
                    text += " The folder is created at the first installation."
            except ValueError:
                ok, text = False, "Not a mods folder. " + where
        self.mods_check.setText(("✓ " if ok else "✕ ") + text)
        self.mods_check.setStyleSheet(
            f"color: {COLORS['green'] if ok else COLORS['red']}; font-size: 9pt; background: transparent;"
        )

    def _choose_nup(self) -> None:
        start = str(Path(self.state.nup).parent) if self.state.nup else ""
        chosen = native_dialogs.ask_open_file(
            title="Select OoT Remake game file (.nup)",
            initialdir=start,
            filetypes=[("Game file", "*.nup"), ("All files", "*.*")],
            qt_parent=self,
        )
        if chosen:
            self.state.set_nup(chosen)

    def _commit_mods_edit(self) -> None:
        raw = self.mods_edit.text().strip()
        if not raw:
            self.state.set_mods("")
            return
        if self._normalize_mods_dir is not None:
            resolved = self._normalize_mods_dir(raw)
            if not resolved:
                self.mods_edit.setText(self.state.mods)
                return
            self.state.set_mods(resolved)
        else:
            self.state.set_mods(raw)

    def _on_qol_toggled(self) -> None:
        self.state.qol_intro_skip = bool(self.qol_intro_cb.isChecked())
        self.state.qol_fast_chests = bool(self.qol_chests_cb.isChecked())
        self.state.qol_in_game_toasts = bool(self.qol_toasts_cb.isChecked())
        self.state.write_app_state(
            qol_intro_skip=self.state.qol_intro_skip,
            qol_fast_chests=self.state.qol_fast_chests,
            qol_in_game_toasts=self.state.qol_in_game_toasts,
        )

    def _choose_mods(self) -> None:
        chosen = native_dialogs.ask_directory(
            title="Select Mods folder",
            initialdir=self.state.mods or "",
            qt_parent=self,
        )
        if chosen:
            if self._normalize_mods_dir is not None:
                resolved = self._normalize_mods_dir(chosen)
                if resolved:
                    self.state.set_mods(resolved)
            else:
                self.state.set_mods(chosen)

    def _choose_save(self) -> None:
        start = str(Path(self.state.save_path).parent) if self.state.save_path else ""
        chosen = native_dialogs.ask_open_file(
            title="Select progress.sav",
            initialdir=start,
            filetypes=[("Save file", "*.sav"), ("All files", "*.*")],
            qt_parent=self,
        )
        if chosen:
            self.state.set_auto_save(False)
            self.state.set_save_path(chosen)

    def _handle_reload_tracker(self) -> None:
        if self._on_reload_tracker is not None:
            self._on_reload_tracker()

    def _handle_qol_click(self) -> None:
        if self._on_install_qol is not None:
            self._on_install_qol(
                self.qol_intro_cb.isChecked(),
                self.qol_chests_cb.isChecked(),
                self.qol_toasts_cb.isChecked(),
            )

    def _handle_parties_toggled(self, checked: bool) -> None:
        if self._on_toggle_parties is not None:
            self._on_toggle_parties(bool(checked))

    def _toggle_startup_check(self, checked: bool) -> None:
        self.state.check_updates = bool(checked)
        self.state.write_app_state(check_updates=bool(checked))

    def _handle_check_updates(self) -> None:
        if self._update_worker is not None and self._update_worker.isRunning():
            return
        self.check_upd_btn.setEnabled(False)
        self.state.status_changed.emit("Checking for updates…")
        self._update_worker = _UpdateCheckThread(self.state.experimental_updates, self)
        self._update_worker.finished_ok.connect(self._on_update_ok)
        self._update_worker.finished_err.connect(self._on_update_err)
        self._update_worker.start()

    def _on_update_ok(self, release) -> None:
        self.check_upd_btn.setEnabled(True)
        win = self.window()
        if release is None:
            self.state.status_changed.emit("Up to date (" + __version__ + ").")
            if hasattr(win, "show_toast"):
                win.show_toast(f"You are up to date ({__version__}).")
            return
        ver = str(getattr(release, "version", release))
        self.state.status_changed.emit("Update available: " + ver)
        if hasattr(win, "show_notice"):
            win.show_notice("info", f"Version {ver} is available", f"Installed version is {__version__}.")
        else:
            QMessageBox.information(self, "Update available", "A newer version is available: " + ver)

    def _on_update_err(self, message: str) -> None:
        self.check_upd_btn.setEnabled(True)
        self.state.status_changed.emit("Update check failed.")
        win = self.window()
        if hasattr(win, "show_notice"):
            win.show_notice("warn", "Could not check for updates", message)

    def _refresh_shortcut_card(self) -> None:
        if not hasattr(self, "shortcut_status_lbl"):
            return
        st_info = desktop_shortcuts.shortcut_status()
        supported = bool(st_info.get("supported"))
        exists = bool(st_info.get("exists"))
        kind = str(st_info.get("kind_label") or "Shortcut")
        spath = str(st_info.get("path") or "")
        if not supported:
            self.shortcut_status_lbl.setText("Application menu shortcuts are only supported on Windows and Linux.")
            self.shortcut_install_btn.setEnabled(False)
            self.shortcut_remove_btn.setVisible(False)
            return
        if exists:
            self.shortcut_status_lbl.setText(kind + " installed: " + spath)
            self.shortcut_install_btn.setText("Update " + kind.lower())
            self.shortcut_remove_btn.setVisible(True)
            self.shortcut_remove_btn.setEnabled(True)
        else:
            self.shortcut_status_lbl.setText("Not installed yet (" + spath + ")")
            self.shortcut_install_btn.setText("Create " + kind.lower())
            self.shortcut_remove_btn.setVisible(False)
        self.shortcut_install_btn.setEnabled(True)

    def _handle_install_shortcut(self) -> None:
        try:
            res = desktop_shortcuts.install_start_menu_shortcut()
            self._refresh_shortcut_card()
            self.state.status_changed.emit("Shortcut ready: " + str(res.get("path", "")))
            win = self.window()
            if hasattr(win, "show_toast"):
                win.show_toast("Application menu shortcut created.")
        except Exception as exc:
            win = self.window()
            if hasattr(win, "show_notice"):
                win.show_notice("error", "Could not create shortcut", str(exc))
            else:
                QMessageBox.warning(self, "Could not create shortcut", str(exc))

    def _handle_remove_shortcut(self) -> None:
        try:
            removed = desktop_shortcuts.remove_start_menu_shortcut()
            self._refresh_shortcut_card()
            if removed:
                self.state.status_changed.emit("Application menu shortcut removed.")
                win = self.window()
                if hasattr(win, "show_toast"):
                    win.show_toast("Application menu shortcut removed.")
        except Exception as exc:
            win = self.window()
            if hasattr(win, "show_notice"):
                win.show_notice("error", "Could not remove shortcut", str(exc))
            else:
                QMessageBox.warning(self, "Could not remove shortcut", str(exc))

    def refresh(self) -> None:
        st = self.state
        if self.nup_edit.text() != st.nup:
            self.nup_edit.setText(st.nup)
        if self.mods_edit.text() != st.mods:
            self.mods_edit.setText(st.mods)
        if self.emu_edit.text() != st.extra_emulators:
            self.emu_edit.setText(st.extra_emulators)
        if self.save_edit.text() != st.save_path:
            self.save_edit.setText(st.save_path)
        if self.slot_edit.text() != st.slot:
            self.slot_edit.setText(st.slot)
        self.auto_save_cb.blockSignals(True)
        self.auto_save_cb.setChecked(st.auto_save)
        self.auto_save_cb.blockSignals(False)
        self.exp_cb.blockSignals(True)
        self.exp_cb.setChecked(st.experimental_updates)
        self.exp_cb.blockSignals(False)
        self.startup_upd_cb.blockSignals(True)
        self.startup_upd_cb.setChecked(st.check_updates)
        self.startup_upd_cb.blockSignals(False)
        self.parties_cb.blockSignals(True)
        self.parties_cb.setChecked(st.app_state.get("parties_enabled", True) is not False)
        self.parties_cb.blockSignals(False)
        self.conn_status_lbl.setText(st.connection_status)
        self.turbo_cb.blockSignals(True)
        self.turbo_cb.setChecked(st.turbo_enabled)
        self.turbo_cb.blockSignals(False)
        self.turbo_status_lbl.setText(st.turbo_status)
        self.turbo_status_lbl.setVisible(bool(st.turbo_status))
        self.check_paths()
        self._refresh_shortcut_card()
