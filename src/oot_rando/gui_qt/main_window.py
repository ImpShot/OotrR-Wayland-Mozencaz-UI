# Pure PySide6 main window preserving the classic OoT Randomizer shell on Wayland/X11/Windows.
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from PySide6.QtCore import Qt, QThread, QTimer, Signal
from PySide6.QtGui import QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from oot_rando import __version__, native_dialogs
from oot_rando.gui_qt.app_icon import (
    apply_qt_app_branding,
    build_triforce_qicon,
    configure_qt_highdpi_before_app,
)
from oot_rando.gui_qt.forging_page_qt import ForgingPageQt
from oot_rando.gui_qt.help_page_qt import HelpPageQt
from oot_rando.gui_qt.home_page import HomePage
from oot_rando.gui_qt.multiworld_page_qt import MultiworldPageQt
from oot_rando.gui_qt.new_seed_page_qt import BouncingGoldBar, NewSeedPageQt, TriforceSpinnerWidget
from oot_rando.gui_qt.parties_page_qt import PartiesPageQt
from oot_rando.gui_qt.setup_page import SetupPage
from oot_rando.gui_qt.sidebar import Sidebar
from oot_rando.gui_qt.spoiler_page_qt import SpoilerPageQt
from oot_rando.gui_qt.state import QtAppState, find_installed_seed_dir
from oot_rando.gui_qt.theme_qt import FontsQt, Notice, Toast, build_shell_stylesheet, grouped_hash, install_wheel_guard
from oot_rando.gui_qt.tracker_page_qt import TrackerPageQt
from oot_rando.native_dialogs import open_in_file_manager
from oot_rando.randomizer.artifact import MIN_REGENERATION_VERSION, read_artifact, regeneration_settings


class _QolInstallThread(QThread):
    progress = Signal(str)
    finished_ok = Signal(object)
    finished_err = Signal(str)

    def __init__(
        self,
        nup: Path,
        mods: Path,
        intro_skip: bool,
        fast_chests: bool,
        parent: Optional[QWidget] = None,
        *,
        in_game_toasts: Optional[bool] = None,
    ) -> None:
        super().__init__(parent)
        self._nup = nup
        self._mods = mods
        self._intro_skip = bool(intro_skip)
        self._fast_chests = bool(fast_chests)
        self._in_game_toasts = in_game_toasts

    def run(self) -> None:
        try:
            from oot_rando.randomizer.qol_install import install_qol
            res = install_qol(
                self._nup,
                self._mods,
                intro_skip=self._intro_skip,
                fast_chests=self._fast_chests,
                progress=lambda msg: self.progress.emit(str(msg)),
                in_game_toasts=self._in_game_toasts,
            )
            self.finished_ok.emit(res)
        except Exception as exc:
            self.finished_err.emit(str(exc))


class RandomizerWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.fonts = FontsQt()
        self.state = QtAppState(self)

        self.setWindowTitle("OoT Randomizer " + __version__)
        app_ico = build_triforce_qicon()
        if not app_ico.isNull():
            self.setWindowIcon(app_ico)
        self.resize(1320, 860)
        self.setMinimumSize(1020, 680)

        root = QWidget(self)
        self.setCentralWidget(root)
        root_lay = QHBoxLayout(root)
        root_lay.setContentsMargins(0, 0, 0, 0)
        root_lay.setSpacing(0)

        self.sidebar = Sidebar(
            self.fonts,
            on_select=self.show_page,
            footer="Version " + __version__,
            parent=root,
        )
        root_lay.addWidget(self.sidebar)

        # Outer mode stack keeps Mozencaz Light QSS 100% isolated from Midna Devotion
        self._mode_stack = QStackedWidget(root)
        root_lay.addWidget(self._mode_stack, 1)

        self._content = QWidget(self._mode_stack)
        self._content.setObjectName("ShellContent")
        self._content.setStyleSheet(build_shell_stylesheet(self.fonts))
        self._content_lay = QVBoxLayout(self._content)
        self._content_lay.setContentsMargins(34, 26, 34, 18)
        self._content_lay.setSpacing(0)
        self._mode_stack.addWidget(self._content)

        self._midna_host = QWidget(self._mode_stack)
        self._midna_host_lay = QVBoxLayout(self._midna_host)
        self._midna_host_lay.setContentsMargins(0, 0, 0, 0)
        self._midna_host_lay.setSpacing(0)
        self._mode_stack.addWidget(self._midna_host)

        # Classic Randomizer header
        self._header = QWidget(self._content)
        hdr_lay = QHBoxLayout(self._header)
        hdr_lay.setContentsMargins(0, 0, 0, 18)
        hdr_lay.setSpacing(12)

        titles = QWidget(self._header)
        t_lay = QVBoxLayout(titles)
        t_lay.setContentsMargins(0, 0, 0, 0)
        t_lay.setSpacing(2)

        self._title_lbl = QLabel("Welcome", titles)
        self._title_lbl.setObjectName("PageTitle")
        t_lay.addWidget(self._title_lbl)

        self._subtitle_lbl = QLabel("Your adventure at a glance.", titles)
        self._subtitle_lbl.setObjectName("PageSubtitle")
        t_lay.addWidget(self._subtitle_lbl)
        hdr_lay.addWidget(titles, 1)

        self._seed_chip = QLabel("No seed open", self._header)
        self._seed_chip.setObjectName("SeedChip")
        self._seed_chip.hide()
        hdr_lay.addWidget(self._seed_chip, 0, Qt.AlignmentFlag.AlignTop)
        self._content_lay.addWidget(self._header)

        # Inline notice banner strip (v0.8.5: replaces modal error/warn popups)
        self._notice_host = QWidget(self._content)
        self._notice_lay = QVBoxLayout(self._notice_host)
        self._notice_lay.setContentsMargins(0, 0, 0, 12)
        self._notice_lay.setSpacing(8)
        self._notice_host.hide()
        self._content_lay.addWidget(self._notice_host)

        # Classic Randomizer stacked pages
        self.stack = QStackedWidget(self._content)
        self._content_lay.addWidget(self.stack, 1)

        # Classic Randomizer bottom bar (left: Launch Longshot, right: status + Triforce)
        self._bottom = QWidget(self._content)
        b_lay = QHBoxLayout(self._bottom)
        b_lay.setContentsMargins(0, 12, 0, 0)
        b_lay.setSpacing(10)
        self._launch_longshot_btn = QPushButton("▶  Launch Longshot", self._bottom)
        self._launch_longshot_btn.setObjectName("GoldButton")
        self._launch_longshot_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._launch_longshot_btn.setToolTip("Launch Longshot directly from any tab.")
        self._launch_longshot_btn.clicked.connect(self._launch_longshot)
        b_lay.addWidget(self._launch_longshot_btn)

        # Static progress & Triforce strip right beside Launch Longshot
        self._footer_progress_wrap = QWidget(self._bottom)
        fp_lay = QHBoxLayout(self._footer_progress_wrap)
        fp_lay.setContentsMargins(6, 0, 0, 0)
        fp_lay.setSpacing(10)
        self._footer_progress = BouncingGoldBar(self._footer_progress_wrap)
        fp_lay.addWidget(self._footer_progress)
        self._triforce_spinner = TriforceSpinnerWidget(22, self._footer_progress_wrap)
        fp_lay.addWidget(self._triforce_spinner)
        self._footer_progress_wrap.hide()
        b_lay.addWidget(self._footer_progress_wrap)

        b_lay.addStretch(1)
        self._status_lbl = QLabel("Choose your game, then prepare your run.", self._bottom)
        self._status_lbl.setObjectName("StatusLabel")
        self._status_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        b_lay.addWidget(self._status_lbl)
        self._content_lay.addWidget(self._bottom)

        self._is_busy = False
        self._pages: Dict[str, Tuple[QWidget, str, str]] = {}
        self._midna_window = None
        self._midna_theme_id = "mozencaz"
        self._turbo: Any = None
        self._qol_worker: Optional[_QolInstallThread] = None

        self.state.mods_dir_changed.connect(self._on_mods_dir_changed)
        self.state.status_changed.connect(self._status_lbl.setText)
        self.state.busy_changed.connect(self._on_busy_changed)
        self.state.turbo_toggled.connect(self._on_turbo_toggled)
        self._turbo_timer = QTimer(self)
        self._turbo_timer.setInterval(1500)
        self._turbo_timer.timeout.connect(self._sync_turbo_status)
        self._turbo_timer.start()

        self._wheel_guard = install_wheel_guard(self)
        self.toast = Toast(self, self.fonts)
        self._register_pages()
        self._bind_nav_shortcuts()
        self._update_adventure_card()
        self.show_page("home")
        QTimer.singleShot(80, self._restore_last_artifact)
        QTimer.singleShot(140, self._start_turbo)

    @staticmethod
    def _prefer_direct_game_binary(cand: Path) -> Path:
        # On Linux/Windows Longshot layouts, <game>/longshot is a wrapper that opens
        # the Longshot Launcher AppImage, while <game>/bin/longshot is the actual game.
        if cand.parent.name.lower() != "bin":
            direct = cand.parent / "bin" / cand.name
            if direct.is_file() and os.access(direct, os.X_OK):
                return direct
        return cand

    def _resolve_longshot_binary(self) -> Optional[Path]:
        from oot_rando.longshot_v4 import find_longshot_v4_builder, is_longshot_v4_port

        # 1. If Midna tab is open with a configured binary, prefer its direct game binary (or 4.0 builder)
        midna_win = getattr(self, "_midna_window", None)
        if midna_win is not None:
            cfg = getattr(midna_win, "cfg", None)
            resolved = cfg.resolve_game_binary() if (cfg is not None and hasattr(cfg, "resolve_game_binary")) else None
            if resolved and os.path.isfile(resolved):
                rp = Path(resolved)
                if is_longshot_v4_port(rp):
                    v4_builder = find_longshot_v4_builder(rp)
                    if v4_builder is not None:
                        return v4_builder
                return rp

        # 2. Auto-detect from active mods_dir / Longshot installation
        try:
            from oot_rando import pc_port
            mods_dir = getattr(self.state, "mods_dir", None) or getattr(self.state, "mods", None)
            if mods_dir and is_longshot_v4_port(mods_dir):
                v4_builder = find_longshot_v4_builder(mods_dir)
                if v4_builder is not None:
                    return v4_builder
            roots = []
            if mods_dir:
                mp = Path(mods_dir)
                roots.extend([mp, mp.parent, mp.parent.parent])
                try:
                    info = pc_port.resolve_longshot_update(mp)
                    if info.get("root"):
                        roots.append(Path(info["root"]))
                except Exception:
                    pass
            seen = set()
            for r in roots:
                try:
                    rp = str(r.resolve())
                except OSError:
                    rp = str(r)
                if rp in seen:
                    continue
                seen.add(rp)
                if is_longshot_v4_port(r):
                    v4_builder = find_longshot_v4_builder(r)
                    if v4_builder is not None:
                        return v4_builder
                exe = pc_port.port_exe(r)
                if exe is not None and exe.is_file():
                    return self._prefer_direct_game_binary(exe)
        except Exception:
            pass

        # 3. Fallback: saved Midna config
        try:
            from oot_rando.midnas_devotion.core.config import AppConfig
            cfg = AppConfig()
            resolved = cfg.resolve_game_binary()
            if resolved and os.path.isfile(resolved):
                rp = Path(resolved)
                if is_longshot_v4_port(rp):
                    v4_builder = find_longshot_v4_builder(rp)
                    if v4_builder is not None:
                        return v4_builder
                return rp
        except Exception:
            pass

        return None

    def _maybe_auto_launch_overlay(self) -> None:
        if bool(getattr(self.state, "hud_auto_launch_with_longshot", False)) and hasattr(self, "tracker_page"):
            self.tracker_page.ensure_hud_enabled()

    def _launch_longshot(self) -> None:
        from oot_rando.longshot_v4 import build_launch_plan

        binary = self._resolve_longshot_binary()
        if binary is None or not binary.is_file():
            QMessageBox.warning(
                self,
                "Longshot Not Found",
                "Could not find the Longshot game executable." + chr(10) + chr(10)
                + "Make sure your game folder is set in Setup (or set the Longshot binary in Midna" + chr(39) + "s Devotion).",
            )
            return
        try:
            from oot_rando.midnas_devotion.core.config import clean_subprocess_env
            env = clean_subprocess_env()
        except Exception:
            env = os.environ.copy()
        mods_hint = getattr(self.state, "mods_dir", None) or getattr(self.state, "mods", None)
        try:
            plan = build_launch_plan(binary, mods_dir=mods_hint)
            subprocess.Popen(plan.argv, cwd=str(plan.cwd), env=env, close_fds=True)
            self._maybe_auto_launch_overlay()
        except (OSError, FileNotFoundError) as exc:
            QMessageBox.critical(
                self,
                "Launch Failed",
                "Could not start Longshot:" + chr(10) + str(binary) + chr(10) + chr(10) + str(exc),
            )
            return
        self._status_lbl.setText("Launched Longshot.")

    def _add_page(self, key: str, nav: str, title: str, subtitle: str, widget: QWidget) -> None:
        self.stack.addWidget(widget)
        self._pages[key] = (widget, title, subtitle)
        self.sidebar.add(key, nav)

    def _load_midna_icon(self) -> Optional[QPixmap]:
        try:
            from oot_rando.midnas_devotion.launcher import resolve_asset
            icon_path = resolve_asset("icon.png")
            if icon_path and Path(icon_path).is_file():
                pm = QPixmap(str(icon_path))
                if not pm.isNull():
                    return pm.scaled(18, 18, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        except Exception:
            pass
        return None

    def _open_seed_folder_dialog(self) -> None:
        chosen = native_dialogs.ask_directory(
            title="Open a seed folder",
            initialdir=self.state.mods or "",
            qt_parent=self,
        )
        if chosen:
            self.use_artifact(Path(chosen))

    def _open_current_folder(self) -> None:
        target = self.state.artifact or (Path(self.state.mods) if self.state.mods else None)
        if target and Path(target).exists():
            open_in_file_manager(target)
        else:
            self._status_lbl.setText("No seed or mods folder configured yet.")

    def _register_pages(self) -> None:
        self.home_page = HomePage(
            self.state,
            on_navigate=self.show_page,
            on_open_seed=self._open_seed_folder_dialog,
            on_open_folder=self._open_current_folder,
            on_regenerate=self._handle_regenerate,
            on_see_available=lambda: (self.tracker_page.set_filter("available"), self.show_page("tracker")),
            parent=self.stack,
        )
        self._add_page("home", "Home", "Welcome", "Your adventure at a glance.", self.home_page)

        self.parties_page = PartiesPageQt(
            self.state,
            on_new_party=lambda: self.show_page("newseed"),
            get_midna_window=lambda: self._midna_window,
            on_pause_services=self._pause_party_services,
            parent=self.stack,
        )
        self.parties_page.party_activated.connect(self._on_party_activated)
        self.parties_page.party_deactivated.connect(self._on_party_deactivated)
        self._add_page("parties", "My Games", "My Games", "Find each adventure with its seed and its save.", self.parties_page)
        self.sidebar.set_visible("parties", bool(self.parties_page._parties_enabled))

        self.new_seed_page = NewSeedPageQt(
            self.state,
            parties_page=self.parties_page,
            get_midna_window=lambda: self._midna_window,
            on_pause_services=self._pause_party_services,
            parent=self.stack,
        )
        self.new_seed_page.seed_generated.connect(self._on_seed_generated)
        self.new_seed_page.party_generated.connect(self._on_party_generated)
        self._add_page("newseed", "New seed", "New seed", "Pick an adventure, then generate it.", self.new_seed_page)

        self.forging_page = ForgingPageQt(
            self.state,
            on_generate=self.new_seed_page._start_generate,
            parent=self.stack,
        )
        self._add_page(
            "forging",
            "Forging",
            "Forging",
            "Multi-piece smithy crafting at Medigoron and Biggoron.",
            self.forging_page,
        )

        self.tracker_page = TrackerPageQt(
            self.state,
            self.fonts,
            on_open_setup=lambda: self.show_page("setup"),
            parent=self.stack,
        )
        self._add_page("tracker", "Tracker", "Tracker", "What you found, and what you can reach now.", self.tracker_page)

        self.multiworld_page = MultiworldPageQt(
            self.state,
            get_full_values=lambda: dict(self.new_seed_page._full_values),
            get_open_forest=lambda: self.new_seed_page._game_cbs["open_forest"].isChecked() if "open_forest" in self.new_seed_page._game_cbs else True,
            parties_page=self.parties_page,
            get_midna_window=lambda: self._midna_window,
            on_pause_services=self._pause_party_services,
            parent=self.stack,
        )
        self.multiworld_page.patch_installed.connect(self._on_seed_generated)
        self.multiworld_page.party_generated.connect(self._on_party_generated)
        self.tracker_page.tracker_updated.connect(self.multiworld_page.push_tracker_progress)
        self.tracker_page.live_party_snapshot.connect(self.parties_page.on_tracker_party_snapshot)
        self._add_page("multiworld", "Multiworld", "Multiworld", "Play with friends through Archipelago. Three steps.", self.multiworld_page)

        midna_title = "Midna" + chr(39) + "s Devotion (Mods)"
        self._pages["midnas_devotion"] = (self._midna_host, midna_title, "")
        self.sidebar.add_action(
            "midnas_devotion",
            midna_title,
            lambda: self.show_page("midnas_devotion"),
            icon_pixmap=self._load_midna_icon(),
        )

        self.sidebar.gap()
        self.setup_page = SetupPage(
            self.state,
            on_reload_tracker=lambda: self.tracker_page.load_tracker(),
            on_install_qol=self._install_qol_only,
            normalize_mods_dir=self._normalize_chosen_mods_dir,
            on_toggle_parties=self._on_parties_enabled_changed,
            parent=self.stack,
        )
        self._add_page("setup", "Setup", "Setup", "Where your game lives. Set once.", self.setup_page)

        self.spoiler_page = SpoilerPageQt(self.state, parent=self.stack)
        self._add_page("spoiler", "Spoiler", "Spoiler", "Every reward of the open seed. Reveal only if you want to know.", self.spoiler_page)

        self.help_page = HelpPageQt(self.state, on_navigate=self.show_page, parent=self.stack)
        self._add_page("help", "Help", "Help", "How the application works, step by step.", self.help_page)


    def _bind_nav_shortcuts(self) -> None:
        self._nav_shortcuts = []
        for idx in range(1, 10):
            sc = QShortcut(QKeySequence(f"Ctrl+{idx}"), self)
            sc.activated.connect(lambda i=idx - 1: self._jump_to_visible_page(i))
            self._nav_shortcuts.append(sc)

    def _jump_to_visible_page(self, index: int) -> None:
        keys = self.sidebar.visible_keys()
        if 0 <= index < len(keys):
            self.show_page(keys[index])

    def show_notice(self, kind: str, title: str, text: str = "", actions=()) -> None:
        self.clear_notices()
        banner = Notice(kind, title, text=text, actions=actions, on_close=self.clear_notices, parent=self._notice_host)
        self._notice_lay.addWidget(banner)
        self._notice_host.show()

    def clear_notices(self) -> None:
        while self._notice_lay.count():
            item = self._notice_lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        self._notice_host.hide()

    def show_toast(self, text: str, action=None, delay: int = 6000) -> None:
        self.toast.show_message(text, action=action, delay=delay)

    def _update_adventure_card(self) -> None:
        name, seed_hash = self.state.adventure_name()
        if name:
            self.sidebar.set_adventure("Current adventure", name, detail=grouped_hash(seed_hash), action=lambda: self.show_page("home"))
        else:
            self.sidebar.set_adventure("No adventure yet", "Create a seed to start", detail="", action=lambda: self.show_page("newseed"))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if hasattr(self, "toast") and self.toast.isVisible():
            self.toast.reposition()

    def _on_parties_enabled_changed(self, enabled: bool) -> None:
        self.parties_page._toggle_parties(bool(enabled))
        self.sidebar.set_visible("parties", bool(enabled))
        if not enabled and self.sidebar.current == "parties":
            self.show_page("home")

    def _sync_footer_status(self) -> None:
        self._status_lbl.show()
        if self._is_busy:
            self._footer_progress_wrap.show()
            self._footer_progress.start()
            self._triforce_spinner.start()
        else:
            self._footer_progress.stop()
            self._triforce_spinner.stop()
            self._footer_progress_wrap.hide()

    def _on_busy_changed(self, busy: bool) -> None:
        self._is_busy = bool(busy)
        self._sync_footer_status()

    def _prompt_longshot_channel(self, channels: list, default_channel: Optional[str] = None) -> Optional[dict]:
        if not channels:
            return None
        dlg = QDialog(self)
        dlg.setWindowTitle("Choose Longshot Channel")
        dlg.setModal(True)
        dlg.setMinimumWidth(480)
        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(22, 18, 22, 18)
        lay.setSpacing(10)

        hdr = QLabel("Multiple Longshot channels detected", dlg)
        hdr.setObjectName("CardHeading")
        lay.addWidget(hdr)

        sub = QLabel(
            "Choose which Longshot installation OoT Randomizer and Midna" + chr(39) + "s Devotion should use:",
            dlg,
        )
        sub.setWordWrap(True)
        sub.setObjectName("MutedLabel")
        lay.addWidget(sub)

        default_key = default_channel if any(c["channel"] == default_channel for c in channels) else channels[0]["channel"]
        radios = []
        for ch in channels:
            rb = QRadioButton(str(ch["label"]) + "  —  " + str(ch["version_name"]), dlg)
            rb.setChecked(ch["channel"] == default_key)
            lay.addWidget(rb)
            p_lbl = QLabel("    " + str(ch["mods_dir"]), dlg)
            p_lbl.setObjectName("SmallLabel")
            p_lbl.setWordWrap(True)
            lay.addWidget(p_lbl)
            radios.append((rb, ch))

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        cancel_btn = QPushButton("Cancel", dlg)
        ok_btn = QPushButton("Use Selected Channel", dlg)
        ok_btn.setDefault(True)
        cancel_btn.clicked.connect(dlg.reject)
        ok_btn.clicked.connect(dlg.accept)
        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(ok_btn)
        lay.addLayout(btn_row)

        if dlg.exec() != QDialog.DialogCode.Accepted:
            return None
        for rb, ch in radios:
            if rb.isChecked():
                return ch
        return channels[0]

    def _normalize_chosen_mods_dir(self, raw_path: str) -> str:
        from oot_rando import pc_port
        from oot_rando.patching.randomize_kokiri import TITLE

        norm = pc_port.normalize_port_mods_dir(raw_path)
        if not norm:
            return ""
        p = Path(norm)
        if p.name.upper() == TITLE or (p.name.lower() == "mods" and pc_port.is_port_folder(p.parent)):
            return norm
        info = pc_port.resolve_longshot_update(norm)
        if info["status"] == "choose_channel":
            chosen = self._prompt_longshot_channel(info["channels"], default_channel=info.get("current_channel"))
            return str(chosen["mods_dir"]) if chosen is not None else ""
        if info.get("recommended") is not None:
            return str(info["recommended"]["mods_dir"])
        return norm

    def _reconcile_longshot_installation(self) -> str:
        from oot_rando import pc_port

        lib = self.parties_page.party_library
        candidates = []
        if self.state.mods:
            candidates.append(self.state.mods)
        if lib is not None and lib.active_id:
            try:
                active = lib.get(lib.active_id)
                if active.get("mods") and active["mods"] not in candidates:
                    candidates.append(str(active["mods"]))
            except Exception:
                pass

        info = None
        source_mods = ""
        for cand in candidates:
            probe = pc_port.resolve_longshot_update(cand)
            if probe["status"] != "not_longshot":
                info = probe
                source_mods = cand
                break
        if info is None:
            return ""

        chosen = None
        if info["status"] == "choose_channel":
            chosen = self._prompt_longshot_channel(info["channels"], default_channel=info.get("current_channel"))
            if chosen is None:
                return ""
        elif info["status"] == "upgraded":
            chosen = info.get("recommended")
        else:
            if lib is not None and info.get("recommended") is not None:
                try:
                    migrated_idle = lib.migrate_mods_directory(str(info["recommended"]["mods_dir"]), root=info.get("root"))
                    if migrated_idle:
                        self.parties_page.render_parties()
                except Exception:
                    pass
            return ""

        if chosen is None:
            return ""

        new_mods = str(chosen["mods_dir"])
        migrated = []
        if lib is not None:
            try:
                migrated = lib.migrate_mods_directory(new_mods, old_mods=source_mods, root=info.get("root"))
            except Exception:
                migrated = []

        self.state.set_mods(new_mods)
        if self.state.nup and not Path(self.state.nup).is_file():
            found_nup = pc_port.resolve_stale_nup_path(self.state.nup, new_mods, longshot_root=info.get("root"))
            if found_nup is not None:
                self.state.set_nup(str(found_nup))
        if self.state.save_path and not Path(self.state.save_path).exists():
            found_save = pc_port.resolve_stale_port_subpath(self.state.save_path, source_mods, new_mods)
            if found_save is not None:
                self.state.set_save_path(str(found_save))
            elif self.state.auto_save:
                self.state.set_save_path("")
        try:
            from oot_rando.midnas_devotion.core.config import AppConfig
            AppConfig().sync_from_randomizer(new_mods, persist=True)
        except Exception:
            pass
        if self._midna_window is not None:
            try:
                self._midna_window.cfg.sync_from_randomizer(new_mods, persist=True)
                self._midna_window.refresh_all()
            except Exception:
                pass
        if migrated:
            self.parties_page.render_parties()

        old_ver = Path(source_mods).parent.name if source_mods else ""
        old_chan = str(info.get("current_channel") or "")
        old_desc = (old_chan + "/" + old_ver).strip("/") if old_ver else source_mods
        new_desc = str(chosen["channel"]) + "/" + str(chosen["version_name"])
        noun = "party" if len(migrated) == 1 else "parties"
        extra = (" (migrated " + str(len(migrated)) + " " + noun + ")") if migrated else ""
        return "Longshot updated: " + old_desc + " → " + new_desc + extra + "."

    def _restore_last_artifact(self) -> None:
        # 1. Reconcile Longshot channel/version updates & party paths
        reconcile_note = ""
        try:
            reconcile_note = self._reconcile_longshot_installation()
        except Exception:
            reconcile_note = ""

        lib = self.parties_page.party_library
        if lib is not None and self.state.mods:
            try:
                lib.migrate_saves_directory(self.state.mods)
                self.parties_page.render_parties()
            except Exception:
                pass

        def _finish_note() -> None:
            if reconcile_note:
                self._status_lbl.setText(reconcile_note)

        # 2. Restore active party if My Games is enabled
        if self.parties_page._parties_enabled and lib is not None and lib.active_id:
            try:
                party = lib.get(lib.active_id)
                live_seed = Path(party["mods"]) / party["mod_name"]
                bundle_seed = lib.bundle(party) / "seed"
                for cand in (live_seed, bundle_seed):
                    if cand.is_dir():
                        self.use_artifact(cand, party=party, silent=True)
                        if self.state.artifact is not None:
                            _finish_note()
                            return
            except Exception:
                pass

        # 3. Restore last_artifact if valid
        last = self.state.app_state.get("last_artifact")
        if last and (Path(last) / "manifest.json").is_file():
            try:
                self.use_artifact(Path(last), silent=True)
                _finish_note()
                return
            except Exception:
                pass

        # 4. Fallback: auto-detect any installed seed (or Merged_Zelda_Rando) inside mods_dir
        installed = find_installed_seed_dir(self.state.mods)
        if installed is not None:
            self.use_artifact(installed, silent=True)
        _finish_note()

    def use_artifact(self, directory: Path, *, party: Optional[dict] = None, silent: bool = False) -> None:
        try:
            manifest, _cat = read_artifact(directory)
        except Exception as exc:
            resolved_dir = Path(directory)
            recovered = False
            from oot_rando.longshot_v4 import MIDNA_COMPAT_OVERLAY_FOLDER, MIDNA_OVERLAY_MANIFEST_FILENAME
            if resolved_dir.name == MIDNA_COMPAT_OVERLAY_FOLDER and (resolved_dir / MIDNA_OVERLAY_MANIFEST_FILENAME).is_file():
                try:
                    import json as _json
                    ov_meta = _json.loads((resolved_dir / MIDNA_OVERLAY_MANIFEST_FILENAME).read_text(encoding="utf-8"))
                    rando_src = str(ov_meta.get("rando_path") or "")
                    if rando_src and Path(rando_src).is_dir():
                        manifest, _cat = read_artifact(Path(rando_src))
                        directory = Path(rando_src)
                        recovered = True
                except Exception:
                    recovered = False
            if not recovered and resolved_dir.name == "Merged_Zelda_Rando" and (resolved_dir / "manifest.json").is_file():
                try:
                    import json as _json
                    raw_manifest = _json.loads((resolved_dir / "manifest.json").read_text(encoding="utf-8"))
                    seed_id = str(raw_manifest.get("seed_id") or "")
                    lib = getattr(self.parties_page, "party_library", None)
                    if seed_id and lib is not None:
                        for cand_party in lib.list():
                            if str(cand_party.get("seed_id") or "") == seed_id:
                                bseed = lib.bundle(cand_party) / "seed"
                                if bseed.is_dir():
                                    manifest, _cat = read_artifact(bseed)
                                    directory = bseed
                                    if party is None:
                                        party = cand_party
                                    recovered = True
                                    break
                    if not recovered and (resolved_dir / "checks.json").is_file():
                        raw_checks = _json.loads((resolved_dir / "checks.json").read_text(encoding="utf-8"))
                        if isinstance(raw_manifest, dict) and isinstance(raw_checks, dict) and raw_checks.get("seed_id") == seed_id:
                            manifest, _cat = raw_manifest, raw_checks
                            recovered = True
                except Exception:
                    recovered = False
            if not recovered:
                if not silent:
                    self.show_notice("error", "Could not open seed", str(exc))
                return

        self.state.party_context = dict(party) if party else None
        self.state.artifact = Path(directory)
        self.state.artifact_manifest = dict(manifest)
        seed_txt = str(manifest.get("settings", {}).get("seed") or str(manifest.get("seed_id", ""))[:12])
        self.state.seed_name = seed_txt[:28]
        self.state.regen_settings = regeneration_settings(manifest)

        chip_text = str(party["name"]) if party else ("Seed  " + self.state.seed_name)
        self._seed_chip.setText(chip_text)
        self.state.write_app_state(last_artifact=str(Path(directory).resolve()))

        if self.state.auto_save:
            self.state.follow_newest_save()

        manual_dir = None
        if party and self.parties_page.party_library is not None:
            self.state.slot = "party-" + str(party["id"])
            manual_dir = self.parties_page.party_library.tracker_dir(party["id"])
            imp_trk = (
                self.parties_page.party_library.folder(party["id"])
                / "imported-tracker.json"
            )
            if imp_trk.is_file():
                import shutil as _shutil
                manual_dir.mkdir(parents=True, exist_ok=True)
                dst_trk = manual_dir / "tracker.json"
                if not dst_trk.is_file():
                    _shutil.copy2(imp_trk, dst_trk)
                try:
                    imp_trk.unlink()
                except OSError:
                    pass

        self.tracker_page.load_tracker(manual_directory=manual_dir)
        self.multiworld_page.set_seed_manifest(manifest)
        self.spoiler_page.reset_spoiler()
        self._update_adventure_card()
        self.state.state_changed.emit()

        if self.sidebar.current == "home":
            self._title_lbl.setText("Welcome back")
        self._status_lbl.setText("Seed opened: " + self.state.seed_name)

    def _ensure_midna_mounted(self) -> None:
        if self._midna_window is not None:
            return
        from oot_rando.midnas_devotion.core.config import AppConfig
        from oot_rando.midnas_devotion.ui.main_window import MainWindow as MidnaMainWindow

        cfg = AppConfig()
        cfg.embedded_in_randomizer = True
        if self.state.mods:
            cfg.sync_from_randomizer(self.state.mods, persist=True)
        win = MidnaMainWindow(cfg)
        win._on_jump_to_setup = lambda: self.show_page("setup")
        win.setWindowFlags(Qt.WindowType.Widget)
        win.set_theme_change_callback(self._on_midna_theme_changed)
        self._midna_window = win
        self._midna_theme_id = str(getattr(cfg, "effective_ui_theme", "mozencaz") or "mozencaz").strip().lower()
        if self.state.artifact and hasattr(win, "select_seed_for_artifact"):
            win.select_seed_for_artifact(str(self.state.artifact), respect_vanilla=True)
        self._midna_host_lay.addWidget(win)
        win.show()

    def _install_qol_only(
        self,
        intro_skip: bool,
        fast_chests: bool,
        in_game_toasts: Optional[bool] = None,
    ) -> None:
        if self._qol_worker is not None and self._qol_worker.isRunning():
            return
        use_toasts = bool(fast_chests) if in_game_toasts is None else bool(in_game_toasts)
        try:
            if not self.state.nup or not Path(self.state.nup).is_file():
                raise ValueError("Select your local .nup file in Setup first.")
            from oot_rando.randomizer.mods_folder import validate_mod_directory
            mods = validate_mod_directory(self.state.mods)
            if not (intro_skip or fast_chests or use_toasts):
                raise ValueError("Tick at least one quality-of-life option.")
        except Exception as exc:
            QMessageBox.warning(self, "Quality of life", str(exc))
            return

        self.setup_page.qol_btn.setEnabled(False)
        self.state.busy_changed.emit(True)
        self.state.status_changed.emit("Installing OoT_QoL…")
        worker = _QolInstallThread(
            Path(self.state.nup),
            mods,
            intro_skip,
            fast_chests,
            self,
            in_game_toasts=in_game_toasts,
        )
        self._qol_worker = worker
        worker.progress.connect(self.state.status_changed.emit)
        worker.finished_ok.connect(self._on_qol_installed)
        worker.finished_err.connect(self._on_qol_failed)
        worker.finished.connect(worker.deleteLater)
        worker.start()

    def _on_qol_installed(self, result: Any) -> None:
        self._qol_worker = None
        self.state.busy_changed.emit(False)
        self.setup_page.qol_btn.setEnabled(True)
        folder_str = str(result.folder)
        self.state.status_changed.emit("Quality of life installed: " + folder_str)
        extra_warns = ""
        for w in (result.warnings or []):
            extra_warns = extra_warns + chr(10) + chr(10) + str(w)
        QMessageBox.information(self, "Quality of life installed", "Installed in:" + chr(10) + folder_str + extra_warns)

    def _on_qol_failed(self, message: str) -> None:
        self._qol_worker = None
        self.state.busy_changed.emit(False)
        self.setup_page.qol_btn.setEnabled(True)
        self.state.status_changed.emit("Quality-of-life installation failed.")
        QMessageBox.warning(self, "Quality of life", message)

    def _handle_regenerate(self) -> None:
        settings = self.state.regen_settings
        if settings is None or self.state.artifact is None:
            QMessageBox.information(self, "Regenerate seed", "This seed is already up to date.")
            return
        try:
            settings.validate_supported()
            if not self.state.nup or not Path(self.state.nup).is_file():
                raise ValueError("Select the local .nup file in Setup first.")
            from oot_rando.randomizer.mods_folder import validate_mod_directory, validate_nup_file
            validate_nup_file(Path(self.state.nup))
            target_mods = self.state.party_context["mods"] if self.state.party_context else str(Path(self.state.artifact).parent)
            validate_mod_directory(target_mods)
        except Exception as exc:
            QMessageBox.warning(self, "Regenerate seed", str(exc))
            return

        made_by = (self.state.artifact_manifest or {}).get("app_version")
        if made_by is not None:
            from oot_rando.versions import is_newer, version_key
            if version_key(str(made_by)) is None or is_newer(MIN_REGENERATION_VERSION, str(made_by)):
                QMessageBox.warning(
                    self,
                    "Regenerate seed",
                    f"Seeds made prior to version {MIN_REGENERATION_VERSION} cannot be regenerated. Create a new seed instead.",
                )
                return
        if made_by and str(made_by) == str(__version__):
            reason = "Seed " + str(settings.seed) + " was made before recent randomizer fixes in version " + __version__ + ". "
        else:
            reason = "Seed " + str(settings.seed) + " was made by an older version of the randomizer. "
        ans = QMessageBox.question(
            self,
            "Regenerate the seed",
            reason
            + "Generate it again with version " + __version__ + ", with the same name and settings?"
            + chr(10) + chr(10)
            + "A named updated party keeps a copy of your progress; the original party is preserved. "
            "The new version may place items differently: a new game may be needed.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if ans != QMessageBox.StandardButton.Yes:
            return

        suggested_party = ""
        if self.state.party_context and self.state.party_context.get("name"):
            from oot_rando.randomizer.randomizer_core import PATCH_REVISION
            base_name = str(self.state.party_context["name"])
            ver_tag = " (" + __version__ + ")"
            cand = (base_name + ver_tag) if not base_name.endswith(ver_tag) else (base_name + f" (rev {PATCH_REVISION})")
            pp = getattr(self, "parties_page", None)
            lib = getattr(pp, "party_library", None)
            list_fn = getattr(lib, "list", None)
            existing = {str(p.get("name", "")).casefold() for p in (list_fn() if callable(list_fn) else [])}
            if cand.casefold() in existing:
                idx = 2
                while f"{cand} #{idx}".casefold() in existing:
                    idx += 1
                cand = f"{cand} #{idx}"
            suggested_party = cand[:100]
        self._regen_prev_manifest = (
            dict(self.state.artifact_manifest)
            if isinstance(self.state.artifact_manifest, dict)
            else None
        )
        self.show_page("newseed")
        self.new_seed_page.start_regeneration(
            settings, suggested_party_name=suggested_party
        )

    regenerate_current_seed = _handle_regenerate

    def _offer_save_migration(self, manifest: dict, previous: Optional[dict] = None) -> None:
        from oot_rando.patching.randomize_kokiri import TITLE
        from oot_rando.randomizer import save_patch
        from oot_rando.tracker.auto_tracker import find_save_slots, resolve_party_save_root

        try:
            party_saves = None
            if self.state.party_context and self.state.party_context.get("saves"):
                rec_saves = Path(self.state.party_context["saves"])
                party_saves = (
                    rec_saves
                    if rec_saves.is_dir()
                    else resolve_party_save_root(rec_saves, mods=self.state.party_context.get("mods"))
                )
            paths = (
                list(party_saves.glob("slot_*/progress.sav"))
                if party_saves is not None
                else list(find_save_slots(self.state.hookshot_root(), TITLE, self.state.mods or None))
            )
            candidates = save_patch.migration_candidates(paths, manifest, previous)
        except Exception as exc:
            self._status_lbl.setText("Saves not checked: " + str(exc))
            return
        if not candidates:
            return

        names = sorted({name for _, changed in candidates for name in changed})
        listing = chr(10).join("• " + str(path) for path, _ in candidates[:6])
        if len(candidates) > 6:
            listing = listing + chr(10) + "• … and " + str(len(candidates) - 6) + " more"
        preview_names = ", ".join(names[:4]) + (", …" if len(names) > 4 else "")
        prompt = (
            str(len(candidates)) + " save(s) of this seed were started before some fixes of this version and miss "
            + str(len(names)) + " start value(s) (" + preview_names + ")."
            + chr(10) + chr(10) + listing + chr(10) + chr(10)
            + "Update them now? Close the game first. Each save is backed up next to it (progress.sav"
            + save_patch.BACKUP_SUFFIX + "<date>) and only flags it already holds are changed."
        )
        ans = QMessageBox.question(
            self,
            "Update the saves of this seed",
            prompt,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if ans != QMessageBox.StandardButton.Yes:
            return

        markers = save_patch.migration_markers(manifest, previous)
        values = save_patch.migration_values(manifest, previous)
        done, failed = [], []
        for path, _ in candidates:
            try:
                done.append(save_patch.patch_save(path, values, markers))
            except save_patch.GameRunning as exc:
                failed.append(str(exc))
                break
            except Exception as exc:
                failed.append(str(path) + ": " + str(exc))
        text = str(len(done)) + " save(s) updated."
        backups = [str(r["backup"]) for r in done if r.get("backup")]
        if backups:
            text = text + chr(10) + "Backups:" + chr(10) + chr(10).join(backups)
        if failed:
            text = text + chr(10) + chr(10) + "Not updated:" + chr(10) + chr(10).join(failed)
            QMessageBox.warning(self, "Saves of this seed", text)
        else:
            QMessageBox.information(self, "Saves of this seed", text)
        self._status_lbl.setText(text.splitlines()[0])

    def _pause_party_services(self) -> None:
        try:
            self.multiworld_page.stop_client()
        except Exception:
            pass
        if self._turbo is not None:
            try:
                self._turbo.stop()
            except Exception:
                pass

    def _clear_midna_vanilla_mode_if_unmounted(self) -> None:
        if self._midna_window is not None:
            return
        try:
            from oot_rando.midnas_devotion.core.config import AppConfig
            cfg = AppConfig()
            if cfg.saved_state.get("vanilla_playthrough"):
                cfg.save_settings({"vanilla_playthrough": False})
        except Exception:
            pass

    def _on_seed_generated(self, installed_dir: str) -> None:
        prev_manifest = getattr(self, "_regen_prev_manifest", None)
        self._regen_prev_manifest = None
        has_art = (
            self.state.artifact
            and (Path(self.state.artifact) / "manifest.json").is_file()
        )
        if prev_manifest is None and has_art:
            try:
                prev_manifest, _ = read_artifact(self.state.artifact)
            except Exception:
                prev_manifest = None
        self.use_artifact(Path(installed_dir))
        try:
            new_manifest, _ = read_artifact(Path(installed_dir))
            self._offer_save_migration(new_manifest, previous=prev_manifest)
        except Exception:
            pass
        if self._midna_window is not None and self.state.mods:
            try:
                self._midna_window.cfg.sync_from_randomizer(self.state.mods, persist=True)
                self._midna_window.refresh_all()
                if self.state.artifact and hasattr(self._midna_window, "select_seed_for_artifact"):
                    self._midna_window.select_seed_for_artifact(str(self.state.artifact), respect_vanilla=False)
            except Exception:
                pass
        else:
            self._clear_midna_vanilla_mode_if_unmounted()
        self.show_page("home")

    def _on_party_generated(self, party: dict, seed_dir: str, note: str) -> None:
        prev_manifest = getattr(self, "_regen_prev_manifest", None)
        self._regen_prev_manifest = None
        if prev_manifest is None and isinstance(self.state.artifact_manifest, dict):
            prev_manifest = dict(self.state.artifact_manifest)
        self.parties_page.last_switch_note = note
        self.parties_page.render_parties()
        self._on_party_activated(party, seed_dir)
        try:
            new_manifest = (
                dict(self.state.artifact_manifest)
                if isinstance(self.state.artifact_manifest, dict)
                else read_artifact(Path(seed_dir))[0]
            )
            self._offer_save_migration(new_manifest, previous=prev_manifest)
        except Exception:
            pass
        self.show_page("parties")
        msg = "Party installed: " + str(party.get("name", "")) + chr(10) + chr(10) + "Start a new save in the game."
        if note:
            msg = msg + chr(10) + chr(10) + note
        QMessageBox.information(self, "Party ready", msg)

    def _on_party_deactivated(self, _ident: str) -> None:
        self.state.party_context = None
        self.state.artifact = None
        self.state.artifact_manifest = None
        self.state.seed_name = ""
        self.state.regen_settings = None
        self.state.tracker = None
        self.state.tracker_counts = {}
        self.state.current_checks = []
        self.state.check_states = {}
        self.state.write_app_state(last_artifact="")
        self.state.state_changed.emit()
        installed = find_installed_seed_dir(self.state.mods)
        if installed is not None:
            try:
                self.use_artifact(installed, silent=True)
            except Exception:
                pass
        if self._midna_window is not None:
            try:
                if self.state.mods:
                    self._midna_window.cfg.sync_from_randomizer(self.state.mods, persist=True)
                self._midna_window.refresh_all()
            except Exception:
                pass

    def _on_party_activated(self, party: dict, seed_dir: str) -> None:
        self.use_artifact(Path(seed_dir), party=party)
        self._start_turbo()
        note = getattr(self.parties_page, "last_switch_note", "") or ""
        if note:
            self._status_lbl.setText("Active party: " + str(party.get("name", "")) + ". " + note)
        else:
            self._status_lbl.setText("Active party: " + str(party.get("name", "")) + ". You can start the game.")
        if self._midna_window is not None and self.state.mods:
            try:
                self._midna_window.cfg.sync_from_randomizer(self.state.mods, persist=True)
                self._midna_window.refresh_all()
                if self.state.artifact and hasattr(self._midna_window, "select_seed_for_artifact"):
                    self._midna_window.select_seed_for_artifact(str(self.state.artifact), respect_vanilla=False)
                if hasattr(self._midna_window, "set_party_banner"):
                    self._midna_window.set_party_banner(
                        note,
                        show_remerge=("Apply & Build" in note),
                        party_name=str(party.get("name", "")),
                        stage_dir=str(self.parties_page.stage_root()),
                    )
            except Exception:
                pass
        else:
            self._clear_midna_vanilla_mode_if_unmounted()

    def _port_root_dir(self) -> Optional[Path]:
        if not self.state.mods:
            return None
        from oot_rando.pc_port import is_port_folder
        mp = Path(self.state.mods)
        for cand in (mp.parent if mp.name.lower() == "mods" else mp, mp):
            if is_port_folder(cand):
                return cand
        return mp.parent if mp.name.lower() == "mods" else None

    def _start_turbo(self) -> None:
        from oot_rando.tracker import turbo_a
        if self._turbo is not None:
            try:
                self._turbo.stop()
            except Exception:
                pass
        root = self._port_root_dir()
        from PySide6.QtGui import QGuiApplication as _QGuiApp
        self._turbo = turbo_a.TurboA(root or "")
        gapp = _QGuiApp.instance()
        fw = _QGuiApp.focusWindow() if gapp is not None else None
        self._turbo.ui_window_active = bool(fw is not None and fw.title() != "OoT Randomizer HUD")
        if gapp is not None and not getattr(self, "_turbo_focus_hooked", False):
            self._turbo_focus_hooked = True
            gapp.focusWindowChanged.connect(self._on_app_focus_window_changed)
        self._turbo.enabled = self.state.turbo_enabled
        self._turbo.start()
        self._sync_turbo_status()

    def _on_turbo_toggled(self, enabled: bool) -> None:
        if self._turbo is None:
            self._start_turbo()
            return
        self._turbo.enabled = bool(enabled)
        if self._turbo.running:
            self._turbo.status = ("Turbo A on: hold A in a dialogue (events only)" if enabled else "Turbo A off") + "; press X to skip a cutscene"
        else:
            self._turbo.status = "Turbo A on" if enabled else "Turbo A off"
        self._sync_turbo_status()

    def _on_app_focus_window_changed(self, focus_win: Any = None) -> None:
        if self._turbo is not None:
            title = focus_win.title() if focus_win is not None else ""
            self._turbo.ui_window_active = bool(focus_win is not None and title != "OoT Randomizer HUD")

    def _sync_turbo_status(self) -> None:
        if self._turbo is None:
            return
        from PySide6.QtGui import QGuiApplication as _QGuiApp
        fw = _QGuiApp.focusWindow() if _QGuiApp.instance() is not None else None
        self._turbo.ui_window_active = bool(fw is not None and fw.title() != "OoT Randomizer HUD")
        txt = str(self._turbo.status or "")
        if getattr(self._turbo, "last_hold", ""):
            txt = txt + " — last: " + str(self._turbo.last_hold)
        if txt != self.state.turbo_status:
            self.state.turbo_status = txt
            self.state.state_changed.emit()

    def _on_mods_dir_changed(self, new_mods: str) -> None:
        self._start_turbo()
        if self._midna_window is not None:
            try:
                if self._midna_window.cfg.sync_from_randomizer(new_mods, persist=True):
                    self._midna_window.refresh_all()
                if self.state.artifact and hasattr(self._midna_window, "select_seed_for_artifact"):
                    self._midna_window.select_seed_for_artifact(str(self.state.artifact), respect_vanilla=True)
            except Exception:
                pass

    def _on_midna_theme_changed(self, theme_id: str) -> None:
        self._midna_theme_id = str(theme_id or "").strip().lower()
        if self.sidebar.current == "midnas_devotion":
            self.sidebar.set_midna_style(self._midna_theme_id == "araragi")

    def show_page(self, key: str) -> None:
        if key not in self._pages:
            return
        if key == "midnas_devotion":
            self._ensure_midna_mounted()
            if self._midna_window is not None:
                try:
                    if self.state.mods:
                        self._midna_window.cfg.sync_from_randomizer(self.state.mods, persist=True)
                    self._midna_window.refresh_all()
                    if self.state.artifact and hasattr(self._midna_window, "select_seed_for_artifact"):
                        self._midna_window.select_seed_for_artifact(str(self.state.artifact), respect_vanilla=True)
                except Exception:
                    pass
            self._mode_stack.setCurrentWidget(self._midna_host)
            self.sidebar.select(key)
            self.sidebar.set_midna_style(self._midna_theme_id == "araragi")
            if self._midna_window is not None and hasattr(self._midna_window, "schedule_startup_onboarding"):
                self._midna_window.schedule_startup_onboarding(delay_ms=120)
            return

        self.clear_notices()
        widget, title, subtitle = self._pages[key]
        self._mode_stack.setCurrentWidget(self._content)
        self.stack.setCurrentWidget(widget)
        self.sidebar.set_midna_style(False)
        self.sidebar.select(key)
        if key == "home":
            title = "Welcome back" if self.state.artifact else "Welcome"
        elif key == "multiworld":
            self.multiworld_page._update_controls()
        self._title_lbl.setText(title)
        self._subtitle_lbl.setText(subtitle)
        self._sync_footer_status()

    def closeEvent(self, event) -> None:
        if self._midna_window is not None and getattr(self._midna_window, "worker", None) is not None:
            if self._midna_window.worker.isRunning():
                QMessageBox.information(
                    self,
                    "Operation running",
                    "Wait for Midna" + chr(39) + "s Devotion to finish applying mods before closing.",
                )
                event.ignore()
                return
        if self._qol_worker is not None and self._qol_worker.isRunning():
            QMessageBox.information(
                self,
                "Operation running",
                "Wait for Quality of Life installation to finish before closing.",
            )
            event.ignore()
            return
        seed_worker = getattr(self.new_seed_page, "_worker", None)
        if seed_worker is not None and seed_worker.isRunning():
            QMessageBox.information(
                self,
                "Operation running",
                "Wait for seed generation to finish before closing.",
            )
            event.ignore()
            return
        party_worker = getattr(self.parties_page, "_worker", None)
        if party_worker is not None and party_worker.isRunning():
            QMessageBox.information(
                self,
                "Operation running",
                "Wait for the current game operation to finish before closing.",
            )
            event.ignore()
            return
        ap_worker = getattr(self.multiworld_page, "_worker", None)
        if ap_worker is not None and ap_worker.isRunning():
            QMessageBox.information(
                self,
                "Operation running",
                "Wait for the Multiworld operation to finish before closing.",
            )
            event.ignore()
            return
        if self._turbo is not None:
            if getattr(self._turbo, "remapped", False) and self._turbo.game_is_running():
                ans = QMessageBox.question(
                    self,
                    "Turbo A active",
                    "The game is still running with Turbo A active. Closing now disables Turbo A until you restart the game. Close anyway?",
                )
                if ans != QMessageBox.StandardButton.Yes:
                    event.ignore()
                    return
            try:
                self._turbo.stop()
            except Exception:
                pass
        self.tracker_page.close_overlays()
        self.multiworld_page.stop_client()
        for bg_worker in (
            getattr(self.tracker_page, "_refresh_worker", None),
            getattr(self.setup_page, "_update_worker", None),
        ):
            if bg_worker is not None and bg_worker.isRunning():
                bg_worker.wait(2000)
        super().closeEvent(event)


def main(argv=None) -> int:
    if sys.platform.startswith("linux") and not os.environ.get("QT_QPA_PLATFORM"):
        os.environ["QT_QPA_PLATFORM"] = "wayland;xcb"
    configure_qt_highdpi_before_app()
    qt_argv = [sys.argv[0], *list(argv)] if argv is not None else sys.argv
    app = QApplication(qt_argv)
    apply_qt_app_branding(app)
    print("Qt platform:", app.platformName(), flush=True)
    win = RandomizerWindow()
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
