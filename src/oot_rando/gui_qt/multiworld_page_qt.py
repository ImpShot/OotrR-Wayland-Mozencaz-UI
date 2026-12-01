from oot_rando.gui_qt.state import ARCHIVE
from oot_rando.randomizer import mods_folder as randomizer_services
# Multiworld page ported 1:1 to v0.8.5 (locked step 3, post-connect log, settings-tied YAML export, step badges).
import hashlib
import json
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, List, Optional, Tuple

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from oot_rando import native_dialogs
from oot_rando.gui_qt.help_page_qt import StepBadge
from oot_rando.gui_qt.home_page import StatusDot
from oot_rando.gui_qt.state import QtAppState
from oot_rando.gui_qt.theme_qt import COLORS
from oot_rando.logic import rando_options


class _ApTaskThread(QThread):
    progress = Signal(str)
    finished_ok = Signal(object)
    finished_err = Signal(str)

    def __init__(self, fn: Callable[[Callable[[str], None]], Any], parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._fn = fn

    def run(self) -> None:
        try:
            res = self._fn(lambda msg: self.progress.emit(str(msg)))
            self.finished_ok.emit(res)
        except Exception as exc:
            self.finished_err.emit(str(exc))


class MultiworldPageQt(QWidget):
    ap_changed = Signal()
    patch_installed = Signal(str)
    party_generated = Signal(dict, str, str)

    def __init__(
        self,
        state: QtAppState,
        *,
        get_full_values: Callable[[], dict],
        get_open_forest: Callable[[], bool],
        parties_page: Any = None,
        get_midna_window: Optional[Callable[[], Any]] = None,
        on_pause_services: Optional[Callable[[], None]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.state = state
        self._get_full_values = get_full_values
        self._get_open_forest = get_open_forest
        self._parties_page = parties_page
        self._get_midna_window = get_midna_window
        self._on_pause_services = on_pause_services
        self._ap_manifest: Optional[dict] = None
        self._ap_client: Any = None
        self._ap_log_seen: int = 0
        self._worker: Optional[_ApTaskThread] = None
        self._step_cards: List[Tuple[QFrame, StepBadge]] = []

        self.ap_changed.connect(self._render_client)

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
        lay.setSpacing(12)
        scroll.setWidget(body)

        # Step 1
        s1_lay = self._add_step_card(
            lay,
            body,
            "1",
            "Send your settings to the host",
            "Export your YAML and send it to whoever hosts the multiworld.",
        )
        s1_row = QHBoxLayout()
        s1_row.setSpacing(14)
        self.export_btn = QPushButton("Export my YAML…", body)
        self.export_btn.setObjectName("SecondaryButton")
        self.export_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.export_btn.clicked.connect(self._export_yaml)
        s1_row.addWidget(self.export_btn)

        apw_btn = QPushButton("Host needs the apworld?", body)
        apw_btn.setObjectName("LinkButton")
        apw_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        apw_btn.clicked.connect(self._build_apworld)
        s1_row.addWidget(apw_btn)
        s1_row.addStretch(1)
        s1_lay.addLayout(s1_row)

        self.export_info_lbl = QLabel("", body)
        self.export_info_lbl.setWordWrap(True)
        self.export_info_lbl.hide()
        s1_lay.addWidget(self.export_info_lbl)

        # Step 2
        s2_lay = self._add_step_card(
            lay,
            body,
            "2",
            "Add the patch the host sent back",
            "The .aprmk file from the zip Archipelago produced. The seed is generated and installed right away.",
        )
        self.patch_btn = QPushButton("Choose the patch…", body)
        self.patch_btn.setObjectName("SecondaryButton")
        self.patch_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.patch_btn.clicked.connect(self._generate_from_patch)
        s2_lay.addWidget(self.patch_btn, 0, Qt.AlignmentFlag.AlignLeft)

        # Step 3
        s3_lay = self._add_step_card(
            lay,
            body,
            "3",
            "Connect to the server",
            "Checks you find in game are sent to the server.",
        )
        self.ap_lock_lbl = QLabel("Locked until the seed of the patch is installed (step 2).", body)
        self.ap_lock_lbl.setObjectName("MutedLabel")
        self.ap_lock_lbl.setWordWrap(True)
        s3_lay.addWidget(self.ap_lock_lbl)

        self.ap_connect_host = QWidget(body)
        c_lay = QVBoxLayout(self.ap_connect_host)
        c_lay.setContentsMargins(0, 0, 0, 0)
        c_lay.setSpacing(10)

        st_row = QHBoxLayout()
        st_row.setSpacing(8)
        self.ap_dot = StatusDot("off", self.ap_connect_host)
        st_row.addWidget(self.ap_dot)
        self.status_lbl = QLabel("Ready to connect: checks found in game are sent to the server.", self.ap_connect_host)
        self.status_lbl.setObjectName("ValueLabel")
        self.status_lbl.setWordWrap(True)
        st_row.addWidget(self.status_lbl, 1)
        c_lay.addLayout(st_row)

        conn_row = QHBoxLayout()
        conn_row.setSpacing(10)
        self.addr_edit = self._add_labeled_edit(conn_row, "SERVER", self.state.ap_address, stretch=2)
        self.slot_edit = self._add_labeled_edit(conn_row, "SLOT", "", stretch=1)
        self.pass_edit = self._add_labeled_edit(conn_row, "PASSWORD", "", stretch=1, password=True)

        self.connect_btn = QPushButton("Connect", self.ap_connect_host)
        self.connect_btn.setObjectName("GoldButton")
        self.connect_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.connect_btn.clicked.connect(self._toggle_connect)
        conn_row.addWidget(self.connect_btn, 0, Qt.AlignmentFlag.AlignBottom)
        c_lay.addLayout(conn_row)

        # Log and chat appear only once connected (v0.8.5)
        self.ap_live_host = QWidget(self.ap_connect_host)
        live_lay = QVBoxLayout(self.ap_live_host)
        live_lay.setContentsMargins(0, 4, 0, 0)
        live_lay.setSpacing(8)

        self.log_box = QPlainTextEdit(self.ap_live_host)
        self.log_box.setReadOnly(True)
        self.log_box.setMinimumHeight(150)
        live_lay.addWidget(self.log_box)

        chat_row = QHBoxLayout()
        chat_row.setSpacing(8)
        self.chat_edit = QLineEdit(self.ap_live_host)
        self.chat_edit.setPlaceholderText("Send a chat message or !hint…")
        self.chat_edit.returnPressed.connect(self._send_chat)
        chat_row.addWidget(self.chat_edit, 1)

        send_btn = QPushButton("Send", self.ap_live_host)
        send_btn.setObjectName("SecondaryButton")
        send_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        send_btn.clicked.connect(self._send_chat)
        chat_row.addWidget(send_btn)
        live_lay.addLayout(chat_row)
        self.ap_live_host.hide()
        c_lay.addWidget(self.ap_live_host)

        self.ap_connect_host.hide()
        s3_lay.addWidget(self.ap_connect_host)

        lay.addStretch(1)
        self._update_controls()

    def _add_step_card(self, parent_lay: QVBoxLayout, parent: QWidget, num: str, title: str, subtitle: str) -> QVBoxLayout:
        card = QFrame(parent)
        card.setObjectName("Card")
        outer = QHBoxLayout(card)
        outer.setContentsMargins(24, 18, 24, 20)
        outer.setSpacing(16)

        badge = StepBadge(num, card)
        outer.addWidget(badge, 0, Qt.AlignmentFlag.AlignTop)
        self._step_cards.append((card, badge))

        col = QVBoxLayout()
        col.setSpacing(8)
        h = QLabel(title, card)
        h.setObjectName("CardHeading")
        col.addWidget(h)
        s = QLabel(subtitle, card)
        s.setObjectName("MutedLabel")
        s.setWordWrap(True)
        col.addWidget(s)
        outer.addLayout(col, 1)

        parent_lay.addWidget(card)
        return col

    def _add_labeled_edit(self, row: QHBoxLayout, label: str, initial: str, stretch: int = 1, password: bool = False) -> QLineEdit:
        col = QVBoxLayout()
        col.setSpacing(4)
        lbl = QLabel(label)
        lbl.setObjectName("FieldLabel")
        col.addWidget(lbl)
        edit = QLineEdit(initial)
        if password:
            edit.setEchoMode(QLineEdit.EchoMode.Password)
        col.addWidget(edit)
        row.addLayout(col, stretch)
        return edit

    def _multiworld_signature(self) -> Optional[str]:
        try:
            values = rando_options.validate(self._get_full_values())
        except Exception:
            return None
        text = json.dumps([values, bool(self._get_open_forest())], sort_keys=True, default=str)
        return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]

    def set_seed_manifest(self, manifest: Optional[dict]) -> None:
        self.stop_client()
        info = manifest.get("archipelago") if isinstance(manifest, dict) else None
        ap = (manifest.get("settings") or {}).get("archipelago") if isinstance(manifest, dict) else None
        if isinstance(info, dict) or isinstance(ap, dict):
            self._ap_manifest = manifest
            slot = str(
                (info.get("slot_name") if isinstance(info, dict) else None)
                or (ap.get("slot_name") if isinstance(ap, dict) else None)
                or (ap.get("player_name") if isinstance(ap, dict) else None)
                or (ap.get("slot") if isinstance(ap, dict) else None)
                or ""
            )
            if slot:
                self.slot_edit.setText(slot)
            self.status_lbl.setText("Ready to connect: checks found in game are sent to the server.")
        else:
            self._ap_manifest = None
            self.status_lbl.setText("Open a seed generated from an Archipelago patch to connect.")
        self._update_controls()

    def push_tracker_progress(self) -> None:
        if self._ap_client is not None and self.state.tracker is not None:
            try:
                self._ap_client.update(self.state.tracker.completed, self.state.tracker.goal_reached)
            except Exception:
                pass

    def stop_client(self) -> None:
        if self._ap_client is not None:
            try:
                self._ap_client.stop()
            except Exception:
                pass
            self._ap_client = None
        self._update_controls()

    def _update_controls(self) -> None:
        connected = self._ap_client is not None
        unlocked = bool(self._ap_manifest or connected)
        self.connect_btn.setText("Disconnect" if connected else "Connect")
        self.connect_btn.setEnabled(unlocked)

        record = self.state.app_state.get("ap_yaml_export")
        record = record if isinstance(record, dict) else None
        sig = self._multiworld_signature()
        exported = bool(record) and sig is not None and record.get("settings") == sig
        if record:
            if exported:
                self.export_info_lbl.setText(
                    f"✓ Exported for {record.get('player', '?')} · {record.get('date', '')}"
                )
                self.export_info_lbl.setStyleSheet(f"color: {COLORS['green']}; font-size: 9pt; background: transparent;")
            else:
                self.export_info_lbl.setText(
                    f"Settings changed since the export of {record.get('date', '')}: export again."
                )
                self.export_info_lbl.setStyleSheet(f"color: {COLORS['muted']}; font-size: 9pt; background: transparent;")
            self.export_info_lbl.show()
        elif self.state.app_state.get("ap_yaml_exported"):
            self.export_info_lbl.setText(
                "A YAML was exported before this version, without a record of its settings: "
                "export again to keep track of them."
            )
            self.export_info_lbl.setStyleSheet(f"color: {COLORS['muted']}; font-size: 9pt; background: transparent;")
            self.export_info_lbl.show()
        else:
            self.export_info_lbl.hide()

        done = [exported or bool(self._ap_manifest), bool(self._ap_manifest), connected]
        current = next((i for i, v in enumerate(done) if not v), None)
        for idx, (_card, badge) in enumerate(self._step_cards):
            badge.set_state("done" if done[idx] else ("on" if idx == current else "off"), str(idx + 1))

        self.export_btn.setObjectName("GoldButton" if current == 0 else "SecondaryButton")
        self.export_btn.style().unpolish(self.export_btn)
        self.export_btn.style().polish(self.export_btn)
        self.patch_btn.setObjectName("GoldButton" if current == 1 else "SecondaryButton")
        self.patch_btn.style().unpolish(self.patch_btn)
        self.patch_btn.style().polish(self.patch_btn)

        self.ap_lock_lbl.setVisible(not unlocked)
        self.ap_connect_host.setVisible(unlocked)
        self.ap_live_host.setVisible(connected)
        self.ap_dot.set_state("ok" if connected else "off")

    def _toggle_connect(self) -> None:
        if self._ap_client is not None:
            self.stop_client()
            self.status_lbl.setText("Disconnected.")
            return
        if not self._ap_manifest:
            return
        from oot_rando.archipelago.client import ArchipelagoClient, ClientError

        addr = self.addr_edit.text().strip()
        try:
            client = ArchipelagoClient(
                self._ap_manifest,
                addr,
                self.pass_edit.text(),
                self.slot_edit.text().strip(),
                on_change=lambda: self.ap_changed.emit(),
            )
        except ClientError as exc:
            self.status_lbl.setText(str(exc))
            return

        self.state.ap_address = addr
        self.state.write_app_state(ap_address=addr)
        self._ap_client = client
        self._ap_log_seen = 0
        self.log_box.clear()
        self.push_tracker_progress()
        client.start()
        self._update_controls()

    def _render_client(self) -> None:
        client = self._ap_client
        if client is None:
            return
        info = client.summary()
        txt = str(info.get("status", "")) + " • " + str(info.get("checks", 0)) + "/" + str(info.get("total", 0)) + " checks known to the server"
        if info.get("received"):
            txt += " • " + str(info["received"]) + " items received"
            if info.get("from_other_worlds"):
                txt += " • in game: " + str(info.get("delivery", ""))
        if info.get("goal"):
            txt += " • goal sent"
        self.status_lbl.setText(txt)

        lines = list(client.log)
        count = int(client.log_count)
        new_lines = lines[max(0, len(lines) - (count - self._ap_log_seen)):]
        self._ap_log_seen = count
        for line in new_lines:
            self.log_box.appendPlainText(str(line))

        if getattr(client, "fatal", False):
            self._ap_client = None
            self._update_controls()

    def _send_chat(self) -> None:
        text = self.chat_edit.text().strip()
        if not text or self._ap_client is None:
            return
        try:
            self._ap_client.say(text)
            self.chat_edit.clear()
        except Exception as exc:
            self.status_lbl.setText(str(exc))

    def _export_yaml(self) -> None:
        from oot_rando.archipelago import bridge
        try:
            player, ok = QInputDialog.getText(
                self,
                "Multiworld YAML",
                "Your player name in the multiworld (16 characters):",
            )
            if not ok or not player.strip():
                return
            player = player.strip()
            text = bridge.player_yaml(self._get_full_values(), self._get_open_forest(), player)
            chosen = native_dialogs.ask_save_file(
                title="Export Multiworld YAML",
                initialfile=player + ".yaml",
                defaultextension=".yaml",
                filetypes=[("Archipelago YAML", "*.yaml")],
                qt_parent=self,
            )
            if chosen:
                Path(chosen).write_text(text, encoding="utf-8")
                self.state.write_app_state(
                    ap_yaml_exported=True,
                    ap_yaml_export={
                        "player": player,
                        "date": datetime.now().strftime("%Y-%m-%d %H:%M"),
                        "settings": self._multiworld_signature(),
                    },
                )
                self._update_controls()
                self.state.status_changed.emit("Multiworld YAML exported.")
                win = self.window()
                if hasattr(win, "show_toast"):
                    win.show_toast("Multiworld YAML exported.")
        except Exception as exc:
            win = self.window()
            if hasattr(win, "show_notice"):
                win.show_notice("error", "Export YAML failed", str(exc))
            else:
                QMessageBox.warning(self, "Export YAML", str(exc))

    def _build_apworld(self) -> None:
        from oot_rando.archipelago.apworld_build import build_apworld
        nup = Path(self.state.nup) if self.state.nup else None
        if nup is None or not nup.is_file():
            QMessageBox.warning(self, "Game file missing", "Select your local .nup file in Setup first.")
            return
        chosen = native_dialogs.ask_save_file(
            title="Export Archipelago World",
            initialfile="oot_remake.apworld",
            defaultextension=".apworld",
            filetypes=[("Archipelago world", "*.apworld")],
            qt_parent=self,
        )
        if not chosen:
            return

        def job(progress):
            return build_apworld(nup, chosen, progress)

        def done(path):
            self.state.status_changed.emit("apworld written: " + str(path))
            QMessageBox.information(
                self,
                "apworld ready",
                str(path) + chr(10) + chr(10) + "Copy it into the custom_worlds folder of Archipelago on the host computer.",
            )

        self._run_bg("Building oot_remake.apworld…", job, done)

    def _generate_from_patch(self) -> None:
        from oot_rando.archipelago import bridge
        if not self.state.nup or not Path(self.state.nup).is_file():
            QMessageBox.warning(self, "Game file missing", "Select your local .nup file in Setup first.")
            return
        if not self.state.mods or not Path(self.state.mods).is_dir():
            QMessageBox.warning(self, "Mods folder missing", "Select your Mods folder in Setup first.")
            return
        chosen = native_dialogs.ask_open_file(
            title="Choose Archipelago Patch",
            filetypes=[("Archipelago patch", "*" + bridge.PATCH_SUFFIX)],
            qt_parent=self,
        )
        if not chosen:
            return
        try:
            settings = bridge.settings_from_patch(
                bridge.load_patch(chosen),
                self.state.skulltulas_always_present,
            ).validate_supported()
        except Exception as exc:
            QMessageBox.warning(self, "Invalid patch", str(exc))
            return

        nup = Path(self.state.nup)
        mods = Path(self.state.mods)
        pp = self._parties_page
        if pp is not None and getattr(pp, "_parties_enabled", False) and getattr(pp, "party_library", None) is not None:
            from PySide6.QtWidgets import QInputDialog
            from oot_rando.gui_qt.midna_bridge import generate_for_party

            party_name, ok = QInputDialog.getText(self, "New Archipelago party", "Party name:", text=settings.seed)
            if not ok or not party_name.strip():
                return
            party_name = party_name.strip()
            saves_root = pp.resolve_save_destination(mods, parent=self)
            if saves_root is None:
                return
            if self._on_pause_services is not None:
                try:
                    self._on_pause_services()
                except Exception:
                    pass
            lib = pp.party_library
            ap_addr = self.state.ap_address
            out_addr = ap_addr if self.state.party_context else None
            midna_win = self._get_midna_window() if self._get_midna_window is not None else None

            def job(progress):
                return generate_for_party(
                    lib,
                    party_name,
                    nup,
                    mods,
                    saves_root,
                    settings,
                    progress,
                    ap_address=ap_addr,
                    outgoing_address=out_addr,
                    midna_window=midna_win,
                )

            def done(payload):
                party, seed_dir, note = payload
                self.state.status_changed.emit("Archipelago party installed: " + str(party.get("name", "")))
                self.party_generated.emit(party, seed_dir, note)

            self._run_bg("Generating Archipelago party…", job, done)
            return

        def job(progress):
            res = randomizer_services.generate_in_mods(nup, mods, settings, progress=progress, archive=ARCHIVE)
            return str(res[0] if isinstance(res, tuple) else res)

        def done(installed_dir):
            self.state.status_changed.emit("Archipelago seed installed.")
            self.patch_installed.emit(str(installed_dir))

        self._run_bg("Generating Archipelago seed…", job, done)

    def _run_bg(self, msg: str, fn: Callable[[Callable[[str], None]], Any], on_done: Callable[[Any], None]) -> None:
        if self._worker is not None and self._worker.isRunning():
            return
        self.state.busy_changed.emit(True)
        self.state.status_changed.emit(msg)
        self._worker = _ApTaskThread(fn, self)
        self._worker.progress.connect(self.state.status_changed.emit)
        self._worker.finished_ok.connect(lambda res: self._on_bg_ok(res, on_done))
        self._worker.finished_err.connect(self._on_bg_err)
        self._worker.start()

    def _on_bg_ok(self, res: Any, on_done: Callable[[Any], None]) -> None:
        self.state.busy_changed.emit(False)
        on_done(res)

    def _on_bg_err(self, err: str) -> None:
        self.state.busy_changed.emit(False)
        self.state.status_changed.emit("Multiworld operation failed.")
        QMessageBox.warning(self, "Multiworld", err)
