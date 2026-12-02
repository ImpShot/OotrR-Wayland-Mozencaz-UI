# Classic My Games page ported 1:1 to native PySide6 with 4-column visual save cards and Midna bridge.
import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional

from PySide6.QtCore import QTimer, Qt, QThread, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from oot_rando import native_dialogs
from oot_rando.gui.party_save_card import summarize_party_save
from oot_rando.gui_qt.midna_bridge import midna_stage_root, party_seed_dir, run_with_midna_bridge
from oot_rando.gui_qt.party_save_card_qt import DungeonItemsFlyout, PartySaveCardWidget, SaveNotesDialog
from oot_rando.gui_qt.state import QtAppState, discover_parties_root
from oot_rando.parties import PartyLibrary
from oot_rando.party_health import check_party_health, format_party_health_plain
from oot_rando.native_dialogs import open_in_file_manager
from oot_rando.randomizer.artifact import is_randomizer_seed, read_artifact
from oot_rando.tracker.auto_tracker import resolve_party_save_root

_LOG = logging.getLogger(__name__)


class _PartyJobThread(QThread):
    finished_ok = Signal(object)
    finished_err = Signal(str)

    def __init__(self, fn: Callable[[], Any], parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._fn = fn

    def run(self) -> None:
        try:
            res = self._fn()
            self.finished_ok.emit(res)
        except Exception as exc:
            self.finished_err.emit(str(exc))


class PartiesPageQt(QWidget):
    party_activated = Signal(dict, str)
    party_deactivated = Signal(str)

    def __init__(
        self,
        state: QtAppState,
        *,
        on_new_party: Callable[[], None],
        get_midna_window: Optional[Callable[[], Any]] = None,
        on_pause_services: Optional[Callable[[], None]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.state = state
        self._on_new_party = on_new_party
        self._get_midna_window = get_midna_window
        self._on_pause_services = on_pause_services
        self._worker: Optional[_PartyJobThread] = None
        self.party_library: Optional[PartyLibrary] = None
        self.party_library_error: str = ""
        self.last_switch_note: str = ""

        self._parties_enabled: bool = bool(self.state.app_state.get("parties_enabled", False))
        self._open_library()
        if (
            "parties_enabled" not in self.state.app_state
            and self.party_library is not None
            and (self.party_library.active_id or bool(self.party_library.list()))
        ):
            self._parties_enabled = True
            self.state.write_app_state(parties_enabled=True)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea(self)
        scroll.setObjectName("PageScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        outer.addWidget(scroll)

        body = QWidget(scroll)
        body.setObjectName("PageScrollBody")
        self._body_lay = QVBoxLayout(body)
        self._body_lay.setContentsMargins(0, 0, 6, 16)
        self._body_lay.setSpacing(12)
        scroll.setWidget(body)


        # Actions bar
        self.actions_bar = QWidget(body)
        a_lay = QHBoxLayout(self.actions_bar)
        a_lay.setContentsMargins(0, 2, 0, 2)
        a_lay.setSpacing(8)

        new_btn = QPushButton("+ New party", self.actions_bar)
        new_btn.setObjectName("GoldButton")
        new_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        new_btn.clicked.connect(self._on_new_party)
        a_lay.addWidget(new_btn)

        imp_btn = QPushButton("Import a seed…", self.actions_bar)
        imp_btn.setObjectName("SecondaryButton")
        imp_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        imp_btn.clicked.connect(self._import_party)
        a_lay.addWidget(imp_btn)

        cap_btn = QPushButton("Keep the installed party…", self.actions_bar)
        cap_btn.setObjectName("SecondaryButton")
        cap_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        cap_btn.clicked.connect(self._capture_party)
        a_lay.addWidget(cap_btn)
        a_lay.addStretch(1)

        refresh_btn = QPushButton("Refresh", self.actions_bar)
        refresh_btn.setObjectName("SecondaryButton")
        refresh_btn.setToolTip("Re-scan save files and refresh adventure cards")
        refresh_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        refresh_btn.clicked.connect(self.refresh_saves)
        a_lay.addWidget(refresh_btn)

        lib_btn = QPushButton("Library folder…", self.actions_bar)
        lib_btn.setObjectName("SecondaryButton")
        lib_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        lib_btn.clicked.connect(self._choose_library_folder)
        a_lay.addWidget(lib_btn)
        self._body_lay.addWidget(self.actions_bar)

        self._last_save_sig = None
        self._live_active_summary = None
        self._active_card_widget = None
        self._dirty_while_hidden = False
        self._live_card_timer = QTimer(self)
        self._live_card_timer.setSingleShot(True)
        self._live_card_timer.setInterval(250)
        self._live_card_timer.timeout.connect(self._apply_live_active_card_update)
        self._save_watch_timer = QTimer(self)
        self._save_watch_timer.setInterval(300_000)
        self._save_watch_timer.timeout.connect(self._poll_save_changes)

        self.lib_path_lbl = QLabel("", body)
        self.lib_path_lbl.setObjectName("SmallLabel")
        self.lib_path_lbl.setWordWrap(True)
        self._body_lay.addWidget(self.lib_path_lbl)

        self.refresh_note_lbl = QLabel(
            "Active adventure mirrors live gameplay automatically and snapshots on save or game exit (click Refresh anytime).",
            body,
        )
        self.refresh_note_lbl.setObjectName("MutedLabel")
        self.refresh_note_lbl.setWordWrap(True)
        self._body_lay.addWidget(self.refresh_note_lbl)

        # Search row
        self.search_bar = QWidget(body)
        s_lay = QHBoxLayout(self.search_bar)
        s_lay.setContentsMargins(0, 0, 0, 0)
        s_lay.setSpacing(10)
        s_lbl = QLabel("Search by name", self.search_bar)
        s_lay.addWidget(s_lbl)
        self.search_edit = QLineEdit(self.search_bar)
        self.search_edit.setPlaceholderText("Filter saved adventures…")
        self.search_edit.textChanged.connect(self.render_parties)
        s_lay.addWidget(self.search_edit, 1)
        self._body_lay.addWidget(self.search_bar)

        # Cards container
        self.cards_host = QWidget(body)
        self.cards_lay = QVBoxLayout(self.cards_host)
        self.cards_lay.setContentsMargins(0, 0, 0, 0)
        self.cards_lay.setSpacing(12)
        self._body_lay.addWidget(self.cards_host)
        self._body_lay.addStretch(1)

        self._sync_visibility()
        self.render_parties()

    def _midna_window(self) -> Any:
        if self._get_midna_window is None:
            return None
        try:
            return self._get_midna_window()
        except Exception:
            return None

    def stage_root(self) -> Path:
        return midna_stage_root(self._midna_window())

    def _prompt_save_account_dir(self, mods_p: Path, parent: QWidget) -> Optional[Path]:
        from oot_rando.parties import validate_save_root
        from oot_rando.tracker.auto_tracker import default_port_save_roots, save_roots
        initial = None
        if self.state.save_path:
            sp = Path(self.state.save_path)
            cand_init = sp.parent.parent if sp.parent.name.startswith("slot_") else sp
            if cand_init.is_dir():
                initial = cand_init
        if initial is None:
            hookshot_root = mods_p.parent if mods_p.name.lower() == "mods" else mods_p
            for cand in list(save_roots(hookshot_root, mods_p)) + list(default_port_save_roots()):
                if cand.name.lower() != "save-work" and cand.is_dir():
                    initial = cand
                    break
        chosen = native_dialogs.ask_directory(
            title="Save account folder: the one directly containing slot_00, slot_01…",
            initialdir=str(initial) if initial else str(mods_p.parent),
            qt_parent=parent,
        )
        if not chosen:
            return None
        try:
            return validate_save_root(chosen)
        except Exception as exc:
            QMessageBox.warning(parent, "Invalid save account folder", str(exc))
            return None

    def resolve_save_destination(
        self,
        mods_p: Path,
        *,
        parent: Optional[QWidget] = None,
        capture: bool = False,
        target_saves: Optional[Path] = None,
    ) -> Optional[Path]:
        """Bind the exact save account folder for party generation, import, capture, or activation."""
        import shutil
        from oot_rando.parties import _clear_sibling_save_work_slots, _copy, normalize_save_account_path, validate_save_root
        from oot_rando.paths import data_dir
        from oot_rando.tracker.auto_tracker import default_party_save_account

        ui_parent = parent or self
        lib = self.party_library
        if lib is None:
            return None

        mods_resolved = mods_p.resolve()

        if not capture and target_saves is None and lib.active_id:
            active = lib.get(lib.active_id)
            if Path(active["mods"]).resolve() == mods_resolved:
                return validate_save_root(normalize_save_account_path(active["saves"]))

        cand: Optional[Path] = None
        if target_saves is not None:
            cand = normalize_save_account_path(target_saves)
        elif capture:
            cand = default_party_save_account(mods_p, self.state.save_path)
            if cand is not None:
                cand = normalize_save_account_path(cand)
        else:
            matching = []
            for p in lib.list():
                try:
                    if Path(p["mods"]).resolve() == mods_resolved and p.get("saves"):
                        matching.append((str(p.get("updated") or ""), normalize_save_account_path(p["saves"])))
                except OSError:
                    continue
            if matching:
                matching.sort(key=lambda item: item[0], reverse=True)
                cand = matching[0][1]
            if cand is None:
                cand = default_party_save_account(mods_p, self.state.save_path)

        if cand is not None:
            try:
                saves = validate_save_root(cand)
            except Exception:
                saves = None
        else:
            saves = None

        if saves is None:
            saves = self._prompt_save_account_dir(mods_p, ui_parent)
            if saves is None:
                return None

        if not capture and not lib.active_id:
            has_unmanaged_seed = mods_p.is_dir() and any(
                p.is_dir() and is_randomizer_seed(p) for p in mods_p.iterdir()
            )
            if has_unmanaged_seed:
                QMessageBox.information(
                    ui_parent,
                    "Keep your installed party first",
                    "An unmanaged randomizer seed is currently installed in your Mods folder."
                    + chr(10) + chr(10)
                    + "Open My Games and click Keep installed to preserve its seed and save first.",
                )
                return None

            if saves.is_dir() and any(saves.iterdir()):
                box = QMessageBox(ui_parent)
                box.setIcon(QMessageBox.Icon.Question)
                box.setWindowTitle("Existing saves in destination")
                box.setText(
                    "Save files were found in:"
                    + chr(10) + str(saves)
                    + chr(10) + chr(10)
                    + "No active adventure or installed seed currently owns them. "
                    + "Back up these files and clear the folder so your adventure can use it?"
                )
                backup_btn = box.addButton("Back Up && Continue", QMessageBox.ButtonRole.AcceptRole)
                choose_btn = (
                    box.addButton("Choose Empty Folder…", QMessageBox.ButtonRole.ActionRole)
                    if target_saves is None
                    else None
                )
                box.addButton(QMessageBox.StandardButton.Cancel)
                box.setDefaultButton(backup_btn)
                box.exec()
                clicked = box.clickedButton()
                if clicked == backup_btn:
                    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
                    backup_dest = data_dir() / "saves-backups" / (stamp + "_" + saves.name)
                    backup_dest.parent.mkdir(parents=True, exist_ok=True)
                    _copy(saves, backup_dest)
                    shutil.rmtree(saves)
                    _clear_sibling_save_work_slots(saves)
                    self.state.status_changed.emit("Backed up unattached saves to: " + str(backup_dest))
                elif choose_btn is not None and clicked == choose_btn:
                    chosen_alt = self._prompt_save_account_dir(mods_p, ui_parent)
                    if chosen_alt is None:
                        return None
                    return chosen_alt
                else:
                    return None

        return saves

    def _open_library(self) -> None:
        try:
            root = discover_parties_root(str(self.state.app_state.get("parties_root") or ""))
            self.party_library = PartyLibrary(root)
            self.party_library_error = ""
            if str(root) != str(self.state.app_state.get("parties_root") or ""):
                self.state.write_app_state(parties_root=str(root))
            try:
                self.party_library.migrate_saves_directory(self.state.mods or None)
            except Exception:
                pass
        except Exception as exc:
            self.party_library = None
            self.party_library_error = str(exc)

    def _choose_library_folder(self) -> None:
        cur = str(self.party_library.root) if self.party_library is not None else ""
        chosen = native_dialogs.ask_directory(
            title="Select Parties library folder",
            initialdir=cur,
            qt_parent=self,
        )
        if not chosen:
            return
        self.state.write_app_state(parties_root=str(Path(chosen)))
        self._open_library()
        self.render_parties()
        self.state.status_changed.emit("Switched My Games library to: " + str(chosen))

    def _ensure_party_icons(self) -> None:
        if getattr(self, "_party_icons_started", False):
            return
        try:
            from PySide6.QtCore import QTimer
            from oot_rando.paths import state_dir
            from oot_rando.pc_port import is_port_folder
            from oot_rando.tracker.game_overlay import IconCache
            port = None
            if self.state.mods:
                mp = Path(self.state.mods)
                cand = mp.parent if mp.name.lower() == "mods" else mp
                if is_port_folder(cand):
                    port = cand
            romfs = (port / "romfs") if port else None
            cache = IconCache(state_dir() / "icons", romfs, self.state.nup or None)
            if not cache.missing():
                self._party_icons_started = True
                return
            self._party_icons_started = True
            done_flag = [False]
            cache.ensure(done=lambda: done_flag.__setitem__(0, True))
            def _poll():
                if done_flag[0]:
                    self.render_parties()
                elif getattr(cache, "_thread", None) and cache._thread.is_alive():
                    QTimer.singleShot(350, _poll)
            QTimer.singleShot(350, _poll)
        except Exception:
            pass

    def _toggle_parties(self, checked: bool) -> None:
        self._parties_enabled = bool(checked)
        self.state.write_app_state(parties_enabled=self._parties_enabled)
        if self._parties_enabled and self.party_library is None:
            self._open_library()
        self._sync_visibility()
        self.render_parties()

    def _sync_visibility(self) -> None:
        self.actions_bar.setVisible(self._parties_enabled)
        self.search_bar.setVisible(self._parties_enabled)
        self.lib_path_lbl.setVisible(self._parties_enabled)

    def _clear_cards(self) -> None:
        while self.cards_lay.count():
            item = self.cards_lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

    def _add_empty_card(self, title: str, body: str) -> None:
        card = QFrame(self.cards_host)
        card.setObjectName("Card")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(24, 20, 24, 22)
        lay.setSpacing(6)
        h = QLabel(title, card)
        h.setObjectName("CardHeading")
        lay.addWidget(h)
        b = QLabel(body, card)
        b.setObjectName("MutedLabel")
        b.setWordWrap(True)
        lay.addWidget(b)
        self.cards_lay.addWidget(card)

    def render_parties(self) -> None:
        self._clear_cards()
        if hasattr(self, "_last_save_sig"):
            self._last_save_sig = self._compute_save_signature()
        if self.party_library is not None:
            self.lib_path_lbl.setText("Library: " + str(self.party_library.root))
        else:
            self.lib_path_lbl.setText("")
        if not self._parties_enabled:
            return
        if self.party_library is None:
            self._add_empty_card("Library unavailable", self.party_library_error or "Could not open party library.")
            return
        try:
            parties = self.party_library.list()
        except Exception as exc:
            self._add_empty_card("Library unavailable", str(exc))
            return

        query = self.search_edit.text().strip().casefold()
        shown = [p for p in parties if query in str(p.get("name", "")).casefold()]
        if not shown:
            self._add_empty_card(
                "No party found" if parties else "Your next adventure starts here",
                "Try another name." if parties else "Create a party, import a seed or keep the one already installed.",
            )
            return

        self._ensure_party_icons()
        prepared = [self._prepare_party_entry(p) for p in shown]
        prepared.sort(key=lambda item: item[0])
        self._active_card_widget = None
        for _sort_key, party, pre_summary, pre_err in prepared:
            card_w = self._build_party_card(party, pre_summary, pre_err)
            if self.party_library and party.get("id") == self.party_library.active_id:
                self._active_card_widget = card_w
            self.cards_lay.addWidget(card_w)

    def _compute_save_signature(self):
        """Fingerprint slot progress.sav files across library save roots and sibling save-work."""
        if self.party_library is None:
            return ()
        roots = []
        seen = set()
        for party in self.party_library.list():
            raw = str(party.get("saves") or "")
            if not raw:
                continue
            p = Path(raw)
            for cand in (p, p.parent.parent / "save-work" / p.name if p.name and p.parent.name.lower() == "save" else None):
                if cand is None:
                    continue
                key = str(cand)
                if key not in seen:
                    seen.add(key)
                    roots.append(cand)
        entries = []
        for r in roots:
            if not r.is_dir():
                continue
            try:
                for sav in sorted(r.glob("slot_*/progress.sav")):
                    try:
                        st = sav.stat()
                        entries.append((str(sav), st.st_mtime_ns, st.st_size))
                    except OSError:
                        pass
            except OSError:
                pass
        return tuple(entries)

    def _poll_save_changes(self) -> None:
        if not self._parties_enabled or not self.isVisible() or self.party_library is None:
            return
        sig = self._compute_save_signature()
        if sig != self._last_save_sig:
            self._last_save_sig = sig
            from oot_rando.gui.party_save_card import clear_save_summary_cache
            clear_save_summary_cache()
            self.render_parties()

    def refresh_saves(self) -> None:
        """Force-clear summary cache and re-render save cards immediately."""
        from oot_rando.gui.party_save_card import clear_save_summary_cache
        clear_save_summary_cache()
        self._last_save_sig = self._compute_save_signature()
        self.render_parties()
        self.state.status_changed.emit("Refreshed save cards.")

    def on_tracker_party_snapshot(self, summary: dict, event_kind: str = "live") -> None:
        if not self._parties_enabled or self.party_library is None or not isinstance(summary, dict):
            return
        active_id = self.party_library.active_id
        if not active_id:
            return
        ctx_id = (self.state.party_context or {}).get("id") if isinstance(self.state.party_context, dict) else None
        if ctx_id and ctx_id != active_id:
            return
        try:
            party = self.party_library.get(active_id)
        except Exception:
            return
        seed_id = str(party.get("seed_id") or "")
        self._live_active_summary = (active_id, dict(summary))
        if event_kind in ("save", "run_end"):
            from oot_rando.gui.party_save_card import clear_save_summary_cache, save_party_card_snapshot
            save_party_card_snapshot(self.party_library.tracker_dir(active_id), seed_id, summary)
            clear_save_summary_cache()
            if event_kind == "run_end":
                QTimer.singleShot(750, lambda aid=active_id, sid=seed_id: self._finalize_run_end_snapshot(aid, sid))
        if self.isVisible():
            if not self._live_card_timer.isActive():
                self._live_card_timer.start()
        else:
            self._dirty_while_hidden = True

    def _finalize_run_end_snapshot(self, party_id: str, seed_id: str) -> None:
        if self.party_library is None or self.party_library.active_id != party_id:
            return
        try:
            from oot_rando.parties import running_game
            if running_game() is None:
                self.party_library.refresh()
        except Exception:
            pass
        from oot_rando.gui.party_save_card import clear_save_summary_cache
        clear_save_summary_cache()
        self._last_save_sig = self._compute_save_signature()
        if self.isVisible():
            self._apply_live_active_card_update()
        else:
            self._dirty_while_hidden = True

    def _apply_live_active_card_update(self) -> None:
        if not self._parties_enabled or self.party_library is None:
            return
        active_id = self.party_library.active_id
        if not active_id:
            return
        if self._active_card_widget is not None:
            idx = self.cards_lay.indexOf(self._active_card_widget)
            if idx >= 0:
                try:
                    party = self.party_library.get(active_id)
                    _sk, _p, pre_summary, pre_err = self._prepare_party_entry(party)
                    new_card = self._build_party_card(party, pre_summary, pre_err)
                    old_card = self._active_card_widget
                    self.cards_lay.insertWidget(idx, new_card)
                    self.cards_lay.removeWidget(old_card)
                    old_card.deleteLater()
                    self._active_card_widget = new_card
                    return
                except Exception:
                    pass
        self.render_parties()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self._parties_enabled and not self._save_watch_timer.isActive():
            self._save_watch_timer.start()
        if self._dirty_while_hidden:
            self._dirty_while_hidden = False
            self._apply_live_active_card_update()
        self._poll_save_changes()

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        if self._save_watch_timer.isActive():
            self._save_watch_timer.stop()

    def _prepare_party_entry(self, party: dict):
        from oot_rando.gui.party_save_card import load_party_card_snapshot, reconcile_party_card_summary
        ident = party["id"]
        active = bool(self.party_library and ident == self.party_library.active_id)
        bundle = self.party_library.bundle(party)
        live_saves = resolve_party_save_root(party.get("saves"), party.get("mods"), bundle / "save")
        snap_saves = bundle / "save"
        summary = None
        summary_err = ""
        try:
            if active and self._live_active_summary and self._live_active_summary[0] == ident and self._live_active_summary[1].get("live_active"):
                summary = dict(self._live_active_summary[1])
            else:
                if active and live_saves.is_dir():
                    summary = summarize_party_save(bundle / "seed", live_saves)
                if (not summary or not summary.get("started")) and snap_saves.is_dir():
                    snap_summary = summarize_party_save(bundle / "seed", snap_saves)
                    if snap_summary and snap_summary.get("started"):
                        summary = snap_summary
                if summary is None:
                    summary = summarize_party_save(bundle / "seed", live_saves if active else snap_saves)
                snap_card = load_party_card_snapshot(self.party_library.tracker_dir(ident), str(party.get("seed_id") or ""))
                summary = reconcile_party_card_summary(summary, snap_card)
                if active and self._live_active_summary and self._live_active_summary[0] == ident:
                    summary = reconcile_party_card_summary(summary, self._live_active_summary[1])
        except Exception as exc:
            _LOG.warning("Failed rendering save card for party %s", ident, exc_info=True)
            summary_err = str(exc)
        started = bool(summary and summary.get("started"))
        mtime_ns = int((summary or {}).get("saved_mtime_ns") or 0)
        try:
            upd_ts = datetime.fromisoformat(str(party.get("updated") or "")).timestamp()
        except Exception:
            upd_ts = 0.0
        rank = 0 if active else (1 if started else 2)
        sort_key = (rank, -(mtime_ns if started else int(upd_ts * 1e9)), str(party.get("name", "")).casefold())
        return sort_key, party, summary, summary_err

    def _build_party_card(self, party: dict, summary=None, summary_err: str = "") -> QFrame:
        ident = party["id"]
        active = bool(self.party_library and ident == self.party_library.active_id)
        bundle = self.party_library.bundle(party)
        manifest_path = bundle / "seed" / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.is_file() else {}
        settings = manifest.get("settings", {}) if isinstance(manifest, dict) else {}
        mode = "Archipelago" if settings.get("archipelago") else "Solo"
        if summary is None and not summary_err:
            _sk, _p, summary, summary_err = self._prepare_party_entry(party)
        started = bool(summary and summary.get("started"))
        status_text = "ACTIVE · LIVE" if (active and bool((summary or {}).get("live_active"))) else ("ACTIVE" if active else ("In progress" if started else "Not started yet"))

        card = QFrame(self.cards_host)
        card.setObjectName("Card")
        c_lay = QVBoxLayout(card)
        c_lay.setContentsMargins(24, 18, 24, 20)
        c_lay.setSpacing(8)

        hdr = QHBoxLayout()
        name_lbl = QLabel(str(party.get("name", "Unnamed")), card)
        name_lbl.setObjectName("CardHeading")
        name_lbl.setWordWrap(True)
        hdr.addWidget(name_lbl, 1)

        chip = QLabel(status_text, card)
        chip.setObjectName("SeedChip")
        hdr.addWidget(chip, 0, Qt.AlignmentFlag.AlignRight)
        c_lay.addLayout(hdr)

        mods_p = Path(str(party.get("mods", "")))
        dest = ("Recomp (" + mods_p.parent.name + ")") if mods_p.name.lower() == "mods" else "Emulator"
        meta_lbl = QLabel(mode + " · " + dest + " · Seed " + str(settings.get("seed", "")), card)
        meta_lbl.setObjectName("MutedLabel")
        meta_lbl.setWordWrap(True)
        c_lay.addWidget(meta_lbl)

        saved_ns = int((summary or {}).get("saved_mtime_ns") or 0)
        updated_raw = str(party.get("updated") or "")
        if started and saved_ns > 0:
            saved_str = datetime.fromtimestamp(saved_ns / 1_000_000_000).strftime("%Y-%m-%d %H:%M")
            upd_lbl = QLabel("Last saved: " + saved_str, card)
            upd_lbl.setObjectName("SmallLabel")
            c_lay.addWidget(upd_lbl)
        elif updated_raw:
            try:
                added_str = datetime.fromisoformat(updated_raw).astimezone().strftime("%Y-%m-%d %H:%M")
                upd_lbl = QLabel("Added: " + added_str, card)
                upd_lbl.setObjectName("SmallLabel")
                c_lay.addWidget(upd_lbl)
            except Exception:
                pass

        if summary_err:
            err_lbl = QLabel("Save summary unavailable: " + summary_err, card)
            err_lbl.setObjectName("MutedLabel")
            err_lbl.setWordWrap(True)
            c_lay.addWidget(err_lbl)
        else:
            c_lay.addWidget(PartySaveCardWidget(summary))

        btn_row = QHBoxLayout()
        btn_row.setContentsMargins(0, 4, 0, 0)
        btn_row.setSpacing(8)

        act_btn = QPushButton("Continue" if active else "Activate", card)
        act_btn.setObjectName("GoldButton")
        act_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        act_btn.clicked.connect(lambda _=False, k=ident: self._activate_party(k))
        btn_row.addWidget(act_btn)

        if active:
            park_btn = QPushButton("Park", card)
            park_btn.setObjectName("SecondaryButton")
            park_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            park_btn.setToolTip(
                "Save current progress into My Games and remove this seed from your live mods/ folder without deleting it."
            )
            park_btn.clicked.connect(lambda _=False, k=ident: self._deactivate_party(k))
            btn_row.addWidget(park_btn)

        ren_btn = QPushButton("Rename", card)
        ren_btn.setObjectName("SecondaryButton")
        ren_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        ren_btn.clicked.connect(lambda _=False, k=ident: self._rename_party(k))
        btn_row.addWidget(ren_btn)

        fld_btn = QPushButton("Folder", card)
        fld_btn.setObjectName("SecondaryButton")
        fld_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        fld_btn.clicked.connect(lambda _=False, k=ident: self._open_party_folder(k))
        btn_row.addWidget(fld_btn)

        hlth_btn = QPushButton("Health", card)
        hlth_btn.setObjectName("SecondaryButton")
        hlth_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        hlth_btn.clicked.connect(lambda _=False, k=ident: self._health_check(k))
        btn_row.addWidget(hlth_btn)

        party_name = str(party.get("name", "Unnamed"))
        dng_btn = QPushButton("Dungeons", card)
        dng_btn.setObjectName("SecondaryButton")
        dng_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        dng_btn.setToolTip("Show Small Keys, Boss Keys, Maps, and Compasses for this save")
        dng_btn.clicked.connect(
            lambda _=False, s=summary, nm=party_name, b=dng_btn: self._open_dungeon_flyout(s, nm, b)
        )
        btn_row.addWidget(dng_btn)

        note_key = f"party:{ident}"
        note_txt = self.state.load_sticky_note(note_key) if hasattr(self.state, "load_sticky_note") else ""
        notes_btn = QPushButton("Notes ●" if note_txt.strip() else "Notes", card)
        notes_btn.setObjectName("SecondaryButton")
        notes_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        notes_btn.setToolTip(self._format_note_tooltip(note_txt))
        notes_btn.clicked.connect(
            lambda _=False, nk=note_key, nm=party_name, b=notes_btn: self._open_party_notes(nk, nm, b)
        )
        btn_row.addWidget(notes_btn)

        btn_row.addStretch(1)

        del_btn = QPushButton("Delete", card)
        del_btn.setObjectName("SecondaryButton")
        del_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        del_btn.setToolTip("Remove this adventure (moves its seed and save snapshot to the reversible .deleted backup folder).")
        del_btn.clicked.connect(lambda _=False, k=ident: self._delete_party(k))
        btn_row.addWidget(del_btn)

        c_lay.addLayout(btn_row)
        return card

    @staticmethod
    def _format_note_tooltip(text: str) -> str:
        clean = str(text or "").strip()
        if not clean:
            return "View or edit sticky notes for this save"
        preview = clean if len(clean) <= 160 else (clean[:157] + "...")
        return "Sticky Note:\n" + preview

    def _open_dungeon_flyout(self, summary: Any, party_name: str, anchor: QPushButton) -> None:
        fly = DungeonItemsFlyout(summary if isinstance(summary, dict) else {}, party_name=party_name, parent=anchor)
        fly.popup_near(anchor)

    def _open_party_notes(self, note_key: str, party_name: str, btn: QPushButton) -> None:
        dlg = SaveNotesDialog(self.state, note_key, party_name=party_name, parent=self)

        def _sync_btn(txt: str) -> None:
            btn.setText("Notes ●" if str(txt or "").strip() else "Notes")
            btn.setToolTip(self._format_note_tooltip(txt))

        dlg.notes_saved.connect(_sync_btn)
        dlg.exec()

    def _run_job(self, status_msg: str, fn: Callable[[], Any], on_done: Callable[[Any], None]) -> None:
        if self._worker is not None and self._worker.isRunning():
            self.state.status_changed.emit("An operation is already running.")
            return
        self.state.busy_changed.emit(True)
        self.state.status_changed.emit(status_msg)
        self._worker = _PartyJobThread(fn, self)
        self._worker.finished_ok.connect(lambda res: self._on_job_ok(res, on_done))
        self._worker.finished_err.connect(self._on_job_error)
        self._worker.start()

    def _on_job_ok(self, res: Any, on_done: Callable[[Any], None]) -> None:
        self.state.busy_changed.emit(False)
        on_done(res)

    def _on_job_error(self, message: str) -> None:
        self.state.busy_changed.emit(False)
        self.state.status_changed.emit("Operation failed.")
        QMessageBox.warning(self, "My Games", message)

    def _activate_party(self, ident: str) -> None:
        if self.party_library is None:
            return
        if ident == self.party_library.active_id:
            party = self.party_library.get(ident)
            seed_dir = str(party_seed_dir(self.party_library, party))
            self.last_switch_note = ""
            self.party_activated.emit(party, seed_dir)
            return

        target_pre = self.party_library.get(ident)
        if not self.party_library.active_id:
            resolved_act_saves = self.resolve_save_destination(
                Path(target_pre["mods"]),
                parent=self,
                target_saves=Path(target_pre["saves"]),
            )
            if resolved_act_saves is None:
                return

        if self._on_pause_services is not None:
            try:
                self._on_pause_services()
            except Exception:
                pass

        address = self.state.ap_address if self.state.party_context else None
        midna_win = self._midna_window()

        def job():
            target = self.party_library.get(ident)
            manifest, _ = read_artifact(self.party_library.bundle(target) / "seed")
            return run_with_midna_bridge(
                self.party_library,
                target["mods"],
                manifest,
                lambda: self.party_library.activate(ident, address),
                midna_window=midna_win,
            )

        def done(payload):
            party, note = payload
            self.last_switch_note = note
            seed_dir = str(party_seed_dir(self.party_library, party))
            self.render_parties()
            self.party_activated.emit(party, seed_dir)

        self._run_job("Saving outgoing party and installing the chosen one…", job, done)

    def _rename_party(self, ident: str) -> None:
        if self.party_library is None:
            return
        party = self.party_library.get(ident)
        new_name, ok = QInputDialog.getText(self, "Rename party", "New name:", text=str(party.get("name", "")))
        if not ok or not new_name.strip():
            return
        try:
            self.party_library.rename(ident, new_name.strip())
            self.render_parties()
            self.state.status_changed.emit("Renamed party to " + new_name.strip() + ".")
        except Exception as exc:
            QMessageBox.warning(self, "Rename failed", str(exc))

    def _open_party_folder(self, ident: str) -> None:
        if self.party_library is None:
            return
        open_in_file_manager(self.party_library.folder(ident))

    def _deactivate_party(self, ident: str) -> None:
        if self.party_library is None or self.party_library.active_id != ident:
            return
        if self._on_pause_services is not None:
            try:
                self._on_pause_services()
            except Exception:
                pass
        outgoing = self.party_library.get(ident)
        address = self.state.ap_address if self.state.party_context else None
        midna_win = self._midna_window()

        def job():
            return run_with_midna_bridge(
                self.party_library,
                outgoing["mods"],
                None,
                lambda: self.party_library.deactivate(address),
                outgoing=outgoing,
                midna_window=midna_win,
            )

        def done(payload):
            _parked, note = payload
            self.last_switch_note = note
            self.render_parties()
            self.party_deactivated.emit(ident)
            msg = "Parked adventure: " + str(outgoing.get("name", "")) + " (progress saved)."
            self.state.status_changed.emit(msg)

        self._run_job("Saving progress and parking active adventure…", job, done)

    def _health_check(self, ident: str) -> None:
        if self.party_library is None:
            return
        try:
            report = check_party_health(self.party_library, ident, stage_root=self.stage_root())
            title, body = format_party_health_plain(report)
            if report.get("ok"):
                QMessageBox.information(self, title, body)
            else:
                QMessageBox.warning(self, title, body)
        except Exception as exc:
            QMessageBox.warning(self, "Adventure Check", str(exc))

    def _delete_party(self, ident: str) -> None:
        if self.party_library is None:
            return
        party = self.party_library.get(ident)
        pname = str(party.get("name", "this adventure"))
        is_active = (self.party_library.active_id == ident)
        prompt = (
            "Park and delete " + pname + "?" + chr(10) + chr(10)
            + "This adventure is currently active. Its installed seed and saves will be removed from your live game folder, "
            "and a reversible backup copy will be kept in My Games (.deleted)."
            if is_active
            else "Delete " + pname + "?" + chr(10) + chr(10)
            + "Its stored seed and save snapshot will be moved to the reversible .deleted backup folder."
        )
        win = self.window()
        if hasattr(win, "show_notice"):
            win.show_notice(
                "warn",
                f"Delete {pname}?",
                prompt,
                actions=[
                    ("Delete", lambda: (win.clear_notices(), self._confirm_delete_party(ident, pname, is_active, party))),
                    ("Cancel", win.clear_notices),
                ],
            )
            return
        reply = QMessageBox.question(
            self,
            "Delete adventure",
            prompt,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        self._confirm_delete_party(ident, pname, is_active, party)

    def _confirm_delete_party(self, ident: str, pname: str, is_active: bool, party: dict) -> None:
        if self.party_library is None:
            return

        if not is_active:
            try:
                self.party_library.delete(ident)
                self.render_parties()
                self.state.status_changed.emit("Deleted adventure " + pname + " (backup kept in .deleted).")
            except Exception as exc:
                QMessageBox.warning(self, "Delete failed", str(exc))
            return

        if self._on_pause_services is not None:
            try:
                self._on_pause_services()
            except Exception:
                pass
        address = self.state.ap_address if self.state.party_context else None
        midna_win = self._midna_window()

        def job():
            run_with_midna_bridge(
                self.party_library,
                party["mods"],
                None,
                lambda: self.party_library.deactivate(address),
                outgoing=party,
                midna_window=midna_win,
            )
            self.party_library.delete(ident)
            return pname

        def done(deleted_name):
            self.render_parties()
            self.party_deactivated.emit(ident)
            self.state.status_changed.emit("Deleted active adventure " + str(deleted_name) + " (backup kept in .deleted).")

        self._run_job("Parking and deleting active adventure…", job, done)

    def _import_party(self) -> None:
        if self.party_library is None:
            return
        chosen = native_dialogs.ask_directory(
            title="Select a seed folder to import",
            initialdir=self.state.mods or "",
            qt_parent=self,
        )
        if not chosen:
            return
        seed_path = Path(chosen)
        name, ok = QInputDialog.getText(self, "Import seed", "Party name:", text=seed_path.name)
        if not ok or not name.strip():
            return
        if not self.state.mods or not Path(self.state.mods).is_dir():
            QMessageBox.warning(self, "Setup needed", "Choose your Mods folder in Setup first.")
            return
        saves_root = self.resolve_save_destination(Path(self.state.mods), parent=self)
        if saves_root is None:
            return

        def job():
            return self.party_library.create(name.strip(), seed_path, Path(self.state.mods), saves_root)

        def done(party):
            self.render_parties()
            self.state.status_changed.emit("Imported party: " + str(party.get("name", "")))

        self._run_job("Importing seed into My Games…", job, done)

    def _capture_party(self) -> None:
        if self.party_library is None:
            return
        if self.party_library.active_id:
            QMessageBox.warning(
                self,
                "My Games",
                "A party is already managed. It is saved automatically at the next switch.",
            )
            return
        if not self.state.mods or not Path(self.state.mods).is_dir():
            QMessageBox.warning(self, "Setup needed", "Choose your Mods folder in Setup first.")
            return
        mods_p = Path(self.state.mods)
        seeds = [p for p in mods_p.iterdir() if p.is_dir() and is_randomizer_seed(p)]
        if not seeds:
            QMessageBox.warning(self, "No installed seed", "No randomizer seed was found in your Mods folder.")
            return
        if len(seeds) > 1:
            QMessageBox.warning(self, "Multiple seeds found", "More than one randomizer seed is in your Mods folder. Remove extras first.")
            return
        seed_path = seeds[0]
        name, ok = QInputDialog.getText(self, "Keep installed party", "Party name:", text="Current Adventure")
        if not ok or not name.strip():
            return
        saves_root = self.resolve_save_destination(mods_p, parent=self, capture=True)
        if saves_root is None:
            return
        ap_addr = self.state.ap_address

        def job():
            return self.party_library.create(
                name.strip(),
                seed_path,
                mods_p,
                saves_root,
                capture=True,
                ap_address=ap_addr,
            )

        def done(party):
            self.render_parties()
            self.state.status_changed.emit("Captured installed party: " + str(party.get("name", "")))

        self._run_job("Capturing currently installed seed and save…", job, done)
