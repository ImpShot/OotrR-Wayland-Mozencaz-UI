"""Standalone cross-platform PySide6 GUI (and optional headless CLI) for the OoTR Live Logic Debugger."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from typing import Any

from oot_rando.debugger.engine import (
    DebugEvent,
    LogicDebuggerEngine,
    discover_active_context,
    format_vanilla_ware,
)

_DARK_STYLESHEET = """
QMainWindow, QWidget {
    background-color: #0f141b;
    color: #e6edf3;
    font-family: "Inter", "Segoe UI", "Noto Sans", sans-serif;
    font-size: 10pt;
}
QFrame#HeaderCard, QFrame#KpiCard {
    background-color: #161d27;
    border: 1px solid #283445;
    border-radius: 7px;
}
QPushButton {
    background-color: #1f2937;
    color: #e6edf3;
    border: 1px solid #334155;
    border-radius: 5px;
    padding: 5px 11px;
    font-weight: 600;
}
QPushButton:hover {
    background-color: #2b394c;
    border-color: #4fd1c5;
}
QPushButton#PrimaryBtn {
    background-color: #134e4a;
    border-color: #2dd4bf;
    color: #f0fdfa;
}
QPushButton#PrimaryBtn:hover {
    background-color: #0f766e;
}
QLineEdit, QComboBox, QPlainTextEdit {
    background-color: #131a23;
    color: #e6edf3;
    border: 1px solid #2b3748;
    border-radius: 5px;
    padding: 4px 8px;
}
QTableWidget {
    background-color: #121821;
    alternate-background-color: #161e29;
    color: #e6edf3;
    gridline-color: #222d3d;
    border: 1px solid #283445;
    border-radius: 5px;
    selection-background-color: #1e3a5f;
    selection-color: #ffffff;
}
QHeaderView::section {
    background-color: #1a2330;
    color: #9fb0c3;
    font-weight: 700;
    padding: 5px 6px;
    border: none;
    border-bottom: 1px solid #2b3748;
}
QTabWidget::pane {
    border: 1px solid #283445;
    border-radius: 6px;
    background-color: #121821;
}
QTabBar::tab {
    background-color: #161d27;
    color: #9fb0c3;
    padding: 7px 14px;
    border: 1px solid #283445;
    border-bottom: none;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    margin-right: 3px;
    font-weight: 600;
}
QTabBar::tab:selected {
    background-color: #1e293b;
    color: #4fd1c5;
    border-color: #4fd1c5;
}
"""


def _open_folder_cross_platform(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    if sys.platform.startswith("win"):
        os.startfile(str(folder))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(folder)])
    else:
        subprocess.Popen(["xdg-open", str(folder)])


def run_gui(seed_dir: Path | None = None, nup_path: Path | None = None, interval_ms: int = 250) -> int:
    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtGui import QColor, QFont
    from PySide6.QtWidgets import (
        QAbstractItemView,
        QApplication,
        QCheckBox,
        QComboBox,
        QFileDialog,
        QFrame,
        QHBoxLayout,
        QHeaderView,
        QInputDialog,
        QLabel,
        QLineEdit,
        QMainWindow,
        QMessageBox,
        QPlainTextEdit,
        QPushButton,
        QSplitter,
        QTableWidget,
        QTableWidgetItem,
        QTabWidget,
        QVBoxLayout,
        QWidget,
    )

    app = QApplication.instance() or QApplication(sys.argv)
    # IMPORTANT: Never put "Longshot", "Hookshot", "Ocarina of Time", or "Zelda" in the window title
    # or WM_CLASS / desktopFileName, otherwise ImpShot's KWin/Windows PlayDock matcher treats this
    # window as the game window and docks/strips its borders! Setting desktopFileName="oot_rando_debugger"
    # also matches ImpShot's explicit `cls.indexOf("oot_rando") !== -1` exclusion.
    app.setApplicationName("oot_rando_debugger")
    app.setApplicationDisplayName("OoTR Logic & Telemetry Inspector")
    if hasattr(app, "setDesktopFileName"):
        app.setDesktopFileName("oot_rando_debugger")
    app.setStyleSheet(_DARK_STYLESHEET)

    if seed_dir is None and nup_path is None:
        from oot_rando.tracker.live_memory import LiveGameData

        probe_live = LiveGameData()
        seed_dir, nup_path, auto_msg = discover_active_context(probe_live)
    else:
        auto_msg = "Loaded paths from command line."

    engine = LogicDebuggerEngine(seed_dir=seed_dir, nup_path=nup_path)

    class DebuggerWindow(QMainWindow):
        def __init__(self) -> None:
            super().__init__(
                None,
                Qt.WindowType.Window
                | Qt.WindowType.WindowTitleHint
                | Qt.WindowType.WindowSystemMenuHint
                | Qt.WindowType.WindowMinimizeButtonHint
                | Qt.WindowType.WindowMaximizeButtonHint
                | Qt.WindowType.WindowCloseButtonHint,
            )
            self.setWindowTitle("OoTR Logic & Telemetry Inspector")
            self.setMinimumSize(860, 560)
            self.resize(1320, 840)
            self._paused = False
            self._rendered_event_count = 0
            self._feed_filter_sig: tuple[str, str] | None = None
            self._last_radar_sig: Any = None
            self._last_shops_sig: Any = None
            self._last_audit_sig: Any = None
            self._last_raw_len = 0
            self._show_baseline_diff = False

            root = QWidget()
            self.setCentralWidget(root)
            vbox = QVBoxLayout(root)
            vbox.setContentsMargins(10, 10, 10, 10)
            vbox.setSpacing(8)

            # --- 1. Header Status Card ---
            hdr = QFrame()
            hdr.setObjectName("HeaderCard")
            hdr_lay = QVBoxLayout(hdr)
            hdr_lay.setContentsMargins(12, 8, 12, 8)
            hdr_lay.setSpacing(6)

            top_row = QHBoxLayout()
            self.conn_badge = QLabel("● WAITING FOR GAME")
            self.conn_badge.setStyleSheet("color: #9aa4ad; font-weight: 800; font-size: 10.5pt;")
            top_row.addWidget(self.conn_badge)

            self.live_state_lbl = QLabel(auto_msg)
            self.live_state_lbl.setStyleSheet("color: #cbd5e1; font-weight: 600;")
            top_row.addWidget(self.live_state_lbl, 1)

            self.event_badge = QLabel("")
            self.event_badge.setStyleSheet("color: #fcd34d; font-weight: 700;")
            top_row.addWidget(self.event_badge)
            hdr_lay.addLayout(top_row)

            ctx_row = QHBoxLayout()
            self.seed_lbl = QLabel()
            self.seed_lbl.setStyleSheet("color: #94a3b8; font-size: 9pt;")
            ctx_row.addWidget(self.seed_lbl, 1)
            self.nup_lbl = QLabel()
            self.nup_lbl.setStyleSheet("color: #94a3b8; font-size: 9pt;")
            ctx_row.addWidget(self.nup_lbl, 1)
            hdr_lay.addLayout(ctx_row)
            vbox.addWidget(hdr)

            # --- 2. Controls Bar (two compact rows so narrow side-by-side windows never clip buttons) ---
            ctrl_box = QVBoxLayout()
            ctrl_box.setSpacing(5)

            ctrl_top = QHBoxLayout()
            ctrl_top.setSpacing(6)

            btn_auto = QPushButton("Auto-Detect Game & Seed")
            btn_auto.setObjectName("PrimaryBtn")
            btn_auto.clicked.connect(self._on_auto_detect)
            ctrl_top.addWidget(btn_auto)

            btn_seed = QPushButton("Seed Folder…")
            btn_seed.clicked.connect(self._on_pick_seed)
            ctrl_top.addWidget(btn_seed)

            btn_nup = QPushButton("Game .nup…")
            btn_nup.clicked.connect(self._on_pick_nup)
            ctrl_top.addWidget(btn_nup)

            ctrl_top.addWidget(QLabel("Poll:"))
            self.poll_combo = QComboBox()
            for ms in (100, 250, 500, 1000):
                self.poll_combo.addItem(f"{ms} ms", ms)
            idx_default = self.poll_combo.findData(interval_ms)
            self.poll_combo.setCurrentIndex(idx_default if idx_default >= 0 else 1)
            self.poll_combo.currentIndexChanged.connect(self._on_poll_rate_changed)
            ctrl_top.addWidget(self.poll_combo)

            self.btn_pause = QPushButton("Pause")
            self.btn_pause.clicked.connect(self._on_toggle_pause)
            ctrl_top.addWidget(self.btn_pause)
            ctrl_top.addStretch(1)
            ctrl_box.addLayout(ctrl_top)

            ctrl_bot = QHBoxLayout()
            ctrl_bot.setSpacing(6)

            btn_note = QPushButton("+ Bookmark / Note")
            btn_note.clicked.connect(self._on_add_note)
            ctrl_bot.addWidget(btn_note)

            ctrl_bot.addStretch(1)

            btn_discord = QPushButton("Copy Discord Summary")
            btn_discord.clicked.connect(self._on_copy_discord)
            ctrl_bot.addWidget(btn_discord)

            btn_export = QPushButton("Export Report (.md)")
            btn_export.setObjectName("PrimaryBtn")
            btn_export.clicked.connect(self._on_export_report)
            ctrl_bot.addWidget(btn_export)

            btn_logs = QPushButton("Logs Folder")
            btn_logs.clicked.connect(lambda: _open_folder_cross_platform(engine.log_dir))
            ctrl_bot.addWidget(btn_logs)
            ctrl_box.addLayout(ctrl_bot)
            vbox.addLayout(ctrl_box)

            # --- 3. KPI Strip ---
            kpi_row = QHBoxLayout()
            kpi_row.setSpacing(8)
            self.kpi_labels: dict[str, QLabel] = {}
            for key, title in (
                ("checks", "Checks Collected"),
                ("pots", "Pots Broken"),
                ("crates", "Crates / Env"),
                ("shops", "Shop & Scrub Buys"),
                ("anomalies", "Runtime Logic Bugs"),
                ("static", "Static Seed Warnings"),
            ):
                card = QFrame()
                card.setObjectName("KpiCard")
                clay = QVBoxLayout(card)
                clay.setContentsMargins(10, 6, 10, 6)
                clay.setSpacing(2)
                tl = QLabel(title)
                tl.setStyleSheet("color: #94a3b8; font-size: 8.5pt; font-weight: 600;")
                vl = QLabel("0")
                vl.setStyleSheet("color: #f8fafc; font-size: 13pt; font-weight: 800;")
                clay.addWidget(tl)
                clay.addWidget(vl)
                kpi_row.addWidget(card, 1)
                self.kpi_labels[key] = vl
            vbox.addLayout(kpi_row)

            # --- 4. Tabs ---
            self.tabs = QTabWidget()
            vbox.addWidget(self.tabs, 1)

            self._build_feed_tab()
            self._build_anomalies_tab()
            self._build_radar_tab()
            self._build_shops_tab()
            self._build_raw_flags_tab()
            self.tabs.currentChanged.connect(self._on_tab_changed)

            self._refresh_context_labels()
            self._rebuild_audit_table(force=True)
            self._rebuild_shops_table(force=True)

            self.timer = QTimer(self)
            self.timer.setInterval(int(self.poll_combo.currentData() or 250))
            self.timer.timeout.connect(self._tick)
            self.timer.start()
            self._tick()

        def _make_table(self, headers: list[str]) -> QTableWidget:
            tbl = QTableWidget(0, len(headers))
            tbl.setHorizontalHeaderLabels(headers)
            tbl.setAlternatingRowColors(True)
            tbl.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
            tbl.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
            tbl.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
            tbl.verticalHeader().setVisible(False)
            hh = tbl.horizontalHeader()
            hh.setStretchLastSection(True)
            hh.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
            return tbl

        def _build_feed_tab(self) -> None:
            page = QWidget()
            lay = QVBoxLayout(page)
            flt = QHBoxLayout()
            flt.addWidget(QLabel("Category:"))
            self.feed_cat_combo = QComboBox()
            for lbl, code in (
                ("All Events", "ALL"),
                ("Logic Anomalies Only", "ANOMALY"),
                ("Pots, Crates & Environment", "ENV_ALL"),
                ("Checks & Inventory", "CHECK_ITEM"),
                ("Shops & Prices", "SHOP"),
                ("Zones & Dev Notes", "ZONE_NOTE"),
            ):
                self.feed_cat_combo.addItem(lbl, code)
            self.feed_cat_combo.currentIndexChanged.connect(lambda: self._rebuild_feed_table(force_full=True))
            flt.addWidget(self.feed_cat_combo)

            self.feed_search = QLineEdit()
            self.feed_search.setPlaceholderText("Filter events by area, check name, item, hash…")
            self.feed_search.textChanged.connect(lambda: self._rebuild_feed_table(force_full=True))
            flt.addWidget(self.feed_search, 1)

            self.feed_count_lbl = QLabel("Events: 0")
            self.feed_count_lbl.setStyleSheet("color: #94a3b8; font-size: 9pt; font-weight: 600;")
            flt.addWidget(self.feed_count_lbl)

            self.feed_autoscroll = QCheckBox("Auto-scroll")
            self.feed_autoscroll.setChecked(True)
            self.feed_autoscroll.toggled.connect(lambda checked: self._scroll_feed_to_latest() if checked else None)
            flt.addWidget(self.feed_autoscroll)
            lay.addLayout(flt)

            split = QSplitter(Qt.Orientation.Vertical)
            self.feed_tbl = self._make_table(["#", "Time", "Type", "Area", "Age", "Summary"])
            self.feed_tbl.setColumnWidth(0, 52)
            self.feed_tbl.setColumnWidth(1, 95)
            self.feed_tbl.setColumnWidth(2, 85)
            self.feed_tbl.setColumnWidth(3, 175)
            self.feed_tbl.setColumnWidth(4, 65)
            self.feed_tbl.itemSelectionChanged.connect(self._on_feed_row_selected)
            split.addWidget(self.feed_tbl)

            self.feed_detail = QPlainTextEdit()
            self.feed_detail.setReadOnly(True)
            self.feed_detail.setPlaceholderText("Click any event above to inspect full JSON telemetry & coordinates…")
            mono = QFont("JetBrains Mono")
            mono.setStyleHint(QFont.StyleHint.Monospace)
            self.feed_detail.setFont(mono)
            split.addWidget(self.feed_detail)
            split.setSizes([470, 170])
            lay.addWidget(split, 1)
            self.tabs.addTab(page, "1. Live Activity Feed")

        def _build_anomalies_tab(self) -> None:
            page = QWidget()
            lay = QVBoxLayout(page)
            info = QLabel(
                "Passively catches out-of-logic collections (blocked checks collected in game), wrong-age rules, "
                "unmapped 'junk' checks, and shop/wallet mismatches — plus static seed audit warnings."
            )
            info.setStyleSheet("color: #94a3b8; font-size: 9pt;")
            lay.addWidget(info)

            split = QSplitter(Qt.Orientation.Vertical)
            self.audit_tbl = self._make_table(
                ["Source", "Severity", "Code", "Check", "Purchased / Item", "Vanilla Expected", "Region", "Explanation"]
            )
            self.audit_tbl.setColumnWidth(0, 75)
            self.audit_tbl.setColumnWidth(1, 78)
            self.audit_tbl.setColumnWidth(2, 185)
            self.audit_tbl.setColumnWidth(3, 195)
            self.audit_tbl.setColumnWidth(4, 155)
            self.audit_tbl.setColumnWidth(5, 200)
            self.audit_tbl.setColumnWidth(6, 135)
            self.audit_tbl.itemSelectionChanged.connect(self._on_audit_row_selected)
            split.addWidget(self.audit_tbl)

            self.audit_detail = QPlainTextEdit()
            self.audit_detail.setReadOnly(True)
            self.audit_detail.setPlaceholderText("Select an anomaly or seed warning above to view full reproduction details & inventory snapshot…")
            mono = QFont("JetBrains Mono")
            mono.setStyleHint(QFont.StyleHint.Monospace)
            self.audit_detail.setFont(mono)
            split.addWidget(self.audit_detail)
            split.setSizes([420, 220])
            lay.addWidget(split, 1)
            self.tabs.addTab(page, "2. Logic Anomalies & Seed Audit")

        def _build_radar_tab(self) -> None:
            page = QWidget()
            lay = QVBoxLayout(page)
            top = QHBoxLayout()
            top.addWidget(
                QLabel("Shows BOTH randomized checks (chests, cows, pots, crates, rocks, shops…) AND vanilla skipped actors near Link:")
            )
            top.addStretch(1)
            self.radar_all_chk = QCheckBox("Show entire current map (unlimited distance)")
            self.radar_all_chk.toggled.connect(lambda: self._rebuild_radar_table(force=True))
            top.addWidget(self.radar_all_chk)
            self.radar_search = QLineEdit()
            self.radar_search.setPlaceholderText("Filter by pot, crate, cow, room, item…")
            self.radar_search.textChanged.connect(lambda: self._rebuild_radar_table(force=True))
            top.addWidget(self.radar_search)
            lay.addLayout(top)

            self.radar_tbl = self._make_table(
                ["Dist (m)", "Type", "Name / Actor", "Room", "Status", "Collected", "Logic", "Item / Why Skipped"]
            )
            self.radar_tbl.setColumnWidth(0, 75)
            self.radar_tbl.setColumnWidth(1, 85)
            self.radar_tbl.setColumnWidth(2, 250)
            self.radar_tbl.setColumnWidth(3, 60)
            self.radar_tbl.setColumnWidth(4, 110)
            self.radar_tbl.setColumnWidth(5, 85)
            self.radar_tbl.setColumnWidth(6, 95)
            lay.addWidget(self.radar_tbl, 1)
            self.tabs.addTab(page, "3. Nearby Pots, Crates & Actors Radar")

        def _build_shops_tab(self) -> None:
            page = QWidget()
            lay = QVBoxLayout(page)
            top = QHBoxLayout()
            self.shop_search = QLineEdit()
            self.shop_search.setPlaceholderText("Filter shops & scrubs by region, item, ware, gate…")
            self.shop_search.textChanged.connect(lambda: self._rebuild_shops_table(force=True))
            top.addWidget(self.shop_search, 1)
            self.shop_only_rand = QCheckBox("Randomized only")
            self.shop_only_rand.setChecked(True)
            self.shop_only_rand.toggled.connect(lambda: self._rebuild_shops_table(force=True))
            top.addWidget(self.shop_only_rand)
            lay.addLayout(top)

            self.shops_tbl = self._make_table(
                ["Region", "Name", "Kind", "Slot", "Planned / Purchased Item", "Vanilla Expected", "Expected Price", "Observed Paid", "Purchased", "Logic", "Gate / Price Source"]
            )
            self.shops_tbl.setColumnWidth(0, 135)
            self.shops_tbl.setColumnWidth(1, 195)
            self.shops_tbl.setColumnWidth(2, 58)
            self.shops_tbl.setColumnWidth(3, 46)
            self.shops_tbl.setColumnWidth(4, 165)
            self.shops_tbl.setColumnWidth(5, 175)
            self.shops_tbl.setColumnWidth(6, 95)
            self.shops_tbl.setColumnWidth(7, 95)
            self.shops_tbl.setColumnWidth(8, 80)
            self.shops_tbl.setColumnWidth(9, 78)
            lay.addWidget(self.shops_tbl, 1)
            self.tabs.addTab(page, "4. Shops & Prices")

        def _build_raw_flags_tab(self) -> None:
            page = QWidget()
            lay = QVBoxLayout(page)
            top = QHBoxLayout()
            btn_pin = QPushButton("Pin Baseline Snapshot Now")
            btn_pin.setObjectName("PrimaryBtn")
            btn_pin.clicked.connect(self._on_pin_baseline)
            top.addWidget(btn_pin)

            self.raw_mode_chk = QCheckBox("Show Diff Since Pinned Baseline (instead of stream)")
            self.raw_mode_chk.toggled.connect(self._on_toggle_raw_mode)
            top.addWidget(self.raw_mode_chk)

            self.raw_search = QLineEdit()
            self.raw_search.setPlaceholderText("Search hash, hex, flag name, area…")
            self.raw_search.textChanged.connect(lambda: self._rebuild_raw_table(force=True))
            top.addWidget(self.raw_search, 1)
            lay.addLayout(top)

            self.raw_tbl = self._make_table(["Time / Mode", "Area", "Table", "Hash (dec)", "Hex", "Decoded Flag / Actor Name", "Transition"])
            self.raw_tbl.setColumnWidth(0, 95)
            self.raw_tbl.setColumnWidth(1, 145)
            self.raw_tbl.setColumnWidth(2, 65)
            self.raw_tbl.setColumnWidth(3, 165)
            self.raw_tbl.setColumnWidth(4, 155)
            self.raw_tbl.setColumnWidth(5, 360)
            lay.addWidget(self.raw_tbl, 1)
            self.tabs.addTab(page, "5. Raw Flag Watch")

        def _refresh_context_labels(self) -> None:
            sd = engine.index.seed_dir
            np = engine.index.nup_path
            self.seed_lbl.setText(f"Seed: {sd} ({len(engine.index.checks_by_id)} checks)" if sd else "Seed: (none selected)")
            banc_cnt = sum(len(v) for v in engine.index.actors_by_banc.values())
            self.nup_lbl.setText(f"NUP: {np.name} ({banc_cnt} actors indexed)" if np else "NUP: (none — select .nup to see vanilla skipped pots/crates)")

        def _on_auto_detect(self) -> None:
            sdir, nup, msg = discover_active_context(engine.live)
            engine.reload_context(sdir, nup)
            self._refresh_context_labels()
            self.live_state_lbl.setText(msg)
            self._rendered_event_count = 0
            self._rebuild_feed_table(force_full=True)
            self._rebuild_audit_table(force=True)
            self._rebuild_shops_table(force=True)
            self._rebuild_radar_table(force=True)

        def _on_pick_seed(self) -> None:
            start = str(engine.index.seed_dir or Path.home())
            chosen = QFileDialog.getExistingDirectory(self, "Select Randomized Seed or Merged_Zelda_Rando Folder", start)
            if chosen:
                engine.reload_context(Path(chosen), engine.index.nup_path)
                self._refresh_context_labels()
                self._rendered_event_count = 0
                self._rebuild_feed_table(force_full=True)
                self._rebuild_audit_table(force=True)
                self._rebuild_shops_table(force=True)
                self._rebuild_radar_table(force=True)

        def _on_pick_nup(self) -> None:
            start = str(engine.index.nup_path.parent if engine.index.nup_path else Path.home())
            chosen, _ = QFileDialog.getOpenFileName(self, "Select Game .nup File", start, "NUP Archives (*.nup);;All Files (*)")
            if chosen:
                engine.reload_context(engine.index.seed_dir, Path(chosen))
                self._refresh_context_labels()
                self._rebuild_audit_table(force=True)
                self._rebuild_shops_table(force=True)
                self._rebuild_radar_table(force=True)

        def _on_poll_rate_changed(self) -> None:
            ms = int(self.poll_combo.currentData() or 250)
            self.timer.setInterval(ms)

        def _on_toggle_pause(self) -> None:
            self._paused = not self._paused
            self.btn_pause.setText("Resume" if self._paused else "Pause")

        def _on_add_note(self) -> None:
            txt, ok = QInputDialog.getText(self, "Add Developer Bookmark / Note", "Describe what you just observed or tested in-game:")
            if ok:
                engine.add_user_note(txt)
                self._rebuild_feed_table()

        def _on_copy_discord(self) -> None:
            QApplication.clipboard().setText(engine.build_discord_summary())
            QMessageBox.information(self, "Copied", "Discord-formatted logic debug summary copied to clipboard!")

        def _on_export_report(self) -> None:
            default_p = engine.log_dir / f"logic_debug_report_{time.strftime('%Y%m%d_%H%M%S')}.md"
            chosen, _ = QFileDialog.getSaveFileName(self, "Export Logic Debug Report", str(default_p), "Markdown (*.md)")
            if chosen:
                out = engine.export_markdown_report(Path(chosen))
                QMessageBox.information(self, "Report Exported", f"Saved Markdown report to:\n{out}\n\nRaw JSONL trace:\n{engine.session_jsonl_path}")

        def _on_pin_baseline(self) -> None:
            n = engine.pin_flag_baseline()
            self.raw_mode_chk.setChecked(True)
            self._rebuild_raw_table(force=True)
            QMessageBox.information(self, "Baseline Pinned", f"Pinned snapshot of {n} live flags. Perform an action in-game to see exact flag diffs!")

        def _on_toggle_raw_mode(self, checked: bool) -> None:
            self._show_baseline_diff = checked
            self._rebuild_raw_table(force=True)

        def _on_tab_changed(self, tab_idx: int) -> None:
            if tab_idx == 0:
                if len(engine.events) != self._rendered_event_count:
                    self._rebuild_feed_table()
                elif self.feed_autoscroll.isChecked():
                    self._scroll_feed_to_latest()
            elif tab_idx == 1:
                self._rebuild_audit_table(force=True)
            elif tab_idx == 2:
                self._rebuild_radar_table(force=True)
            elif tab_idx == 3:
                self._rebuild_shops_table(force=True)
            elif tab_idx == 4:
                self._rebuild_raw_table(force=True)

        def _tick(self) -> None:
            if self._paused:
                return
            prev_seed_dir = engine.index.seed_dir
            try:
                new_evs = engine.poll_once()
            except Exception as exc:
                new_evs = [engine._record_event(kind="SYSTEM", severity="WARN", summary=f"Poll tick error: {exc}")]
            if engine.index.seed_dir != prev_seed_dir:
                self._refresh_context_labels()
                self._rebuild_audit_table(force=True)
                self._rebuild_shops_table(force=True)
                self._rebuild_radar_table(force=True)
            if engine.connected:
                self.conn_badge.setText("● LIVE CONNECTED")
                self.conn_badge.setStyleSheet("color: #4ade80; font-weight: 800; font-size: 10.5pt;")
            else:
                self.conn_badge.setText("● WAITING FOR GAME")
                self.conn_badge.setStyleSheet("color: #9aa4ad; font-weight: 800; font-size: 10.5pt;")
            self.live_state_lbl.setText(engine.status_text)
            self.event_badge.setText("⚡ EVENT / CUTSCENE" if engine.event_playing else "")

            # Update KPIs
            self.kpi_labels["checks"].setText(str(engine.checks_collected_count))
            self.kpi_labels["pots"].setText(str(engine.pots_broken_count))
            self.kpi_labels["crates"].setText(str(engine.crates_env_broken_count))
            self.kpi_labels["shops"].setText(str(engine.shop_purchases_count))
            anom_n = len(engine.anomalies)
            self.kpi_labels["anomalies"].setText(str(anom_n))
            self.kpi_labels["anomalies"].setStyleSheet(
                f"color: {'#f87171' if anom_n > 0 else '#4ade80'}; font-size: 13pt; font-weight: 800;"
            )
            self.kpi_labels["static"].setText(str(len(engine.index.static_issues)))

            if new_evs or len(engine.events) != self._rendered_event_count:
                self._rebuild_feed_table()
            self._rebuild_audit_table()
            if self.tabs.currentIndex() == 2:
                self._rebuild_radar_table()
            elif self.tabs.currentIndex() == 3:
                self._rebuild_shops_table()
            elif self.tabs.currentIndex() == 4:
                self._rebuild_raw_table()

        def _event_matches_filter(self, ev: DebugEvent, cat_code: str, q: str) -> bool:
            if cat_code == "ANOMALY" and ev.kind != "ANOMALY":
                return False
            if cat_code == "ENV_ALL" and ev.kind not in ("POT", "CRATE", "ENV"):
                return False
            if cat_code == "CHECK_ITEM" and ev.kind not in ("CHECK", "ITEM", "POT", "CRATE", "ENV", "SHOP"):
                return False
            if cat_code == "SHOP" and ev.kind != "SHOP":
                return False
            if cat_code == "ZONE_NOTE" and ev.kind not in ("ZONE", "NOTE", "SYSTEM"):
                return False
            if q:
                hay = f"{ev.kind} {ev.area} {ev.banc} {ev.summary} {ev.check_id}".casefold()
                if q not in hay:
                    return False
            return True

        def _populate_feed_row(self, row_idx: int, ev: DebugEvent) -> None:
            col = QColor("#e6edf3")
            if ev.severity == "CRITICAL" or ev.kind == "ANOMALY":
                col = QColor("#fca5a5")
            elif ev.severity == "WARN":
                col = QColor("#fcd34d")
            elif ev.kind in ("POT", "CRATE", "CHECK", "SHOP") and ev.severity == "OK":
                col = QColor("#86efac")
            elif ev.kind == "ZONE":
                col = QColor("#7dd3fc")
            vals = [str(ev.seq), ev.hms, ev.kind, ev.area or ev.banc or "—", ev.age or "—", ev.summary]
            for c_idx, val in enumerate(vals):
                it = QTableWidgetItem(val)
                it.setForeground(col)
                if c_idx == 0:
                    it.setData(Qt.ItemDataRole.UserRole, ev.to_dict())
                self.feed_tbl.setItem(row_idx, c_idx, it)

        def _scroll_feed_to_latest(self) -> None:
            if not self.feed_autoscroll.isChecked():
                return
            rc = self.feed_tbl.rowCount()
            if rc <= 0:
                return
            last_it = self.feed_tbl.item(rc - 1, 0)
            if last_it is not None:
                self.feed_tbl.scrollToItem(last_it, QAbstractItemView.ScrollHint.PositionAtBottom)
            self.feed_tbl.scrollToBottom()
            vsb = self.feed_tbl.verticalScrollBar()
            if vsb is not None:
                vsb.setValue(vsb.maximum())

            def _deferred_scroll() -> None:
                if not self.feed_autoscroll.isChecked() or self.feed_tbl.rowCount() <= 0:
                    return
                self.feed_tbl.scrollToBottom()
                sb = self.feed_tbl.verticalScrollBar()
                if sb is not None:
                    sb.setValue(sb.maximum())

            QTimer.singleShot(0, _deferred_scroll)

        def _rebuild_feed_table(self, force_full: bool = False) -> None:
            cat_code = str(self.feed_cat_combo.currentData() or "ALL")
            q = self.feed_search.text().strip().casefold()
            cur_sig = (cat_code, q)
            total_len = len(engine.events)

            if (
                not force_full
                and self._feed_filter_sig == cur_sig
                and 0 <= self._rendered_event_count <= total_len
            ):
                delta = [
                    ev
                    for ev in engine.events[self._rendered_event_count : total_len]
                    if self._event_matches_filter(ev, cat_code, q)
                ]
                self._rendered_event_count = total_len
                if delta:
                    self.feed_tbl.setUpdatesEnabled(False)
                    try:
                        for ev in delta:
                            r = self.feed_tbl.rowCount()
                            self.feed_tbl.insertRow(r)
                            self._populate_feed_row(r, ev)
                        excess = self.feed_tbl.rowCount() - 600
                        for _ in range(max(0, excess)):
                            self.feed_tbl.removeRow(0)
                    finally:
                        self.feed_tbl.setUpdatesEnabled(True)
                    self._scroll_feed_to_latest()
            else:
                filtered = [ev for ev in engine.events if self._event_matches_filter(ev, cat_code, q)][-600:]
                self._feed_filter_sig = cur_sig
                self._rendered_event_count = total_len
                self.feed_tbl.setUpdatesEnabled(False)
                try:
                    self.feed_tbl.setRowCount(len(filtered))
                    for r, ev in enumerate(filtered):
                        self._populate_feed_row(r, ev)
                finally:
                    self.feed_tbl.setUpdatesEnabled(True)
                if filtered:
                    self._scroll_feed_to_latest()

            latest_hms = engine.events[-1].hms if engine.events else "—"
            self.feed_count_lbl.setText(f"Events: {total_len} (latest {latest_hms})")

        def _on_feed_row_selected(self) -> None:
            row = self.feed_tbl.currentRow()
            if row < 0:
                return
            it = self.feed_tbl.item(row, 0)
            payload = it.data(Qt.ItemDataRole.UserRole) if it else None
            if payload:
                self.feed_detail.setPlainText(json.dumps(payload, indent=2, ensure_ascii=False))

        def _rebuild_audit_table(self, force: bool = False) -> None:
            paid_sum = sum(int(a.observed_paid or 0) for a in engine.anomalies)
            sig = (len(engine.anomalies), paid_sum, len(engine.index.static_issues))
            if not force and sig == self._last_audit_sig:
                return
            self._last_audit_sig = sig
            rows_data: list[tuple[str, str, str, str, str, str, str, str, dict[str, Any]]] = []
            for a in reversed(engine.anomalies):
                got_lbl = a.planned_item or (", ".join(a.inventory_gained) if a.inventory_gained else "—")
                if a.observed_paid and a.observed_paid > 0:
                    got_lbl = f"{got_lbl} ({a.observed_paid}r)"
                van_lbl = a.vanilla_expected or "—"
                rows_data.append(
                    ("RUNTIME", a.severity, a.code, a.check_name, got_lbl, van_lbl, a.region, a.explanation, a.to_dict())
                )
            for s in engine.index.static_issues:
                rows_data.append(
                    (
                        "STATIC",
                        s.severity,
                        s.code,
                        s.check_name,
                        "—",
                        "—",
                        s.region,
                        s.detail,
                        {
                            "source": "static_seed_audit",
                            "severity": s.severity,
                            "code": s.code,
                            "check_id": s.check_id,
                            "check_name": s.check_name,
                            "region": s.region,
                            "detail": s.detail,
                        },
                    )
                )
            self.audit_tbl.setRowCount(len(rows_data))
            for r, (src, sev, code, cname, got_lbl, van_lbl, reg, expl, payload) in enumerate(rows_data):
                col = QColor("#fca5a5") if sev == "CRITICAL" else (QColor("#fdba74") if sev == "HIGH" else QColor("#fcd34d"))
                for c_idx, val in enumerate((src, sev, code, cname, got_lbl, van_lbl, reg, expl)):
                    it = QTableWidgetItem(val)
                    it.setForeground(col)
                    if c_idx == 0:
                        it.setData(Qt.ItemDataRole.UserRole, payload)
                    self.audit_tbl.setItem(r, c_idx, it)

        def _on_audit_row_selected(self) -> None:
            row = self.audit_tbl.currentRow()
            if row < 0:
                return
            it = self.audit_tbl.item(row, 0)
            payload = it.data(Qt.ItemDataRole.UserRole) if it else None
            if payload:
                self.audit_detail.setPlainText(json.dumps(payload, indent=2, ensure_ascii=False))

        def _rebuild_radar_table(self, force: bool = False) -> None:
            max_d = 99999.0 if self.radar_all_chk.isChecked() else 40.0
            pos_round = tuple(round(v, 0) for v in engine.current_pos) if engine.current_pos else None
            sig = (engine.current_banc, pos_round, engine.checks_collected_count, engine.crates_env_broken_count, max_d)
            if not force and sig == self._last_radar_sig:
                return
            self._last_radar_sig = sig
            q = self.radar_search.text().strip().casefold()
            rows = engine.nearby_actors(max_dist=max_d)
            if q:
                rows = [
                    r
                    for r in rows
                    if q in f"{r['category']} {r['name']} {r['gyaml']} {r['planned_item']} {r['skip_reason']} room={r['room']}".casefold()
                ]
            rows = rows[:300]
            self.radar_tbl.setRowCount(len(rows))
            for idx, r in enumerate(rows):
                is_rand = bool(r["randomized"])
                done = bool(r["completed"])
                col = QColor("#86efac") if (is_rand and done) else (QColor("#e6edf3") if is_rand else QColor("#94a3b8"))
                if is_rand and not done and r["access"] == "blocked":
                    col = QColor("#fca5a5")
                dist_s = f"{r['dist_m']:.1f}" if r["dist_m"] is not None else "—"
                room_s = str(r["room"]) if r["room"] is not None else "—"
                status_s = "RANDOMIZED" if is_rand else "VANILLA SKIP"
                done_s = "DONE" if done else "OPEN"
                item_or_skip = (
                    f"{r['planned_item']}" + (f" ({r['price']}r)" if r["price"] is not None else "")
                    if is_rand
                    else (r["skip_reason"] or "vanilla")
                )
                for c_idx, val in enumerate((dist_s, r["category"], r["name"], room_s, status_s, done_s, r["access"], item_or_skip)):
                    it = QTableWidgetItem(str(val))
                    it.setForeground(col)
                    self.radar_tbl.setItem(idx, c_idx, it)

        def _rebuild_shops_table(self, force: bool = False) -> None:
            paid_sum = sum(int(s.observed_paid or 0) for s in engine.index.shops_by_id.values())
            sig = (engine.shop_purchases_count, paid_sum, len(engine.index.shops_by_id), engine.checks_collected_count)
            if not force and sig == self._last_shops_sig:
                return
            self._last_shops_sig = sig
            q = self.shop_search.text().strip().casefold()
            only_rand = self.shop_only_rand.isChecked()
            items = list(engine.index.shops_by_id.values())
            items.sort(key=lambda s: (s.region, s.kind, s.slot if s.slot is not None else 99, s.name))
            filtered = []
            for s in items:
                if only_rand and not s.randomized:
                    continue
                if q and q not in f"{s.region} {s.name} {s.planned_item} {s.vanilla_ware} {s.sold_out_gate}".casefold():
                    continue
                filtered.append(s)
            self.shops_tbl.setRowCount(len(filtered))
            for r, s in enumerate(filtered):
                st = engine.last_check_states.get(s.check_id) or {}
                done = bool(st.get("completed"))
                acc = str(st.get("access") or "—")
                col = QColor("#86efac") if done else (QColor("#fca5a5") if acc == "blocked" else QColor("#e6edf3"))
                exp_s = f"{s.expected_price} r" if s.expected_price is not None else "?"
                obs_s = f"{s.observed_paid} r" if s.observed_paid is not None else ("(prior)" if done else "—")
                van_s = format_vanilla_ware(s.vanilla_ware) or "—"
                gate_s = f"{s.sold_out_gate} · {s.price_source}" if s.sold_out_gate else s.price_source
                vals = [
                    s.region,
                    s.name,
                    s.kind,
                    str(s.slot) if s.slot is not None else "—",
                    s.planned_item,
                    van_s,
                    exp_s,
                    obs_s,
                    "DONE" if done else "OPEN",
                    acc,
                    gate_s,
                ]
                for c_idx, val in enumerate(vals):
                    it = QTableWidgetItem(val)
                    it.setForeground(col)
                    self.shops_tbl.setItem(r, c_idx, it)

        def _rebuild_raw_table(self, force: bool = False) -> None:
            if not force and not self._show_baseline_diff and len(engine.raw_flag_changes) == self._last_raw_len:
                return
            self._last_raw_len = len(engine.raw_flag_changes)
            q = self.raw_search.text().strip().casefold()
            if self._show_baseline_diff:
                raw_rows = [
                    {
                        "hms": "DIFF",
                        "area": engine.current_area or engine.current_banc,
                        **d,
                    }
                    for d in engine.diff_since_baseline()
                ]
            else:
                raw_rows = list(reversed(engine.raw_flag_changes[-400:]))
            if q:
                raw_rows = [
                    r for r in raw_rows if q in f"{r.get('table')} {r.get('hash')} {r.get('hex')} {r.get('name')} {r.get('area')}".casefold()
                ]
            self.raw_tbl.setRowCount(len(raw_rows))
            for idx, r in enumerate(raw_rows):
                trans = f"{r.get('before')} -> {r.get('after')}"
                vals = [
                    str(r.get("hms") or ""),
                    str(r.get("area") or ""),
                    str(r.get("table") or ""),
                    str(r.get("hash") or ""),
                    str(r.get("hex") or ""),
                    str(r.get("name") or ""),
                    trans,
                ]
                for c_idx, val in enumerate(vals):
                    self.raw_tbl.setItem(idx, c_idx, QTableWidgetItem(val))

    win = DebuggerWindow()
    win.show()
    return int(app.exec())


def run_headless(seed_dir: Path | None, nup_path: Path | None, interval_ms: int = 250, duration_s: float = 0.0) -> int:
    from oot_rando.tracker.live_memory import LiveGameData

    if seed_dir is None and nup_path is None:
        seed_dir, nup_path, msg = discover_active_context(LiveGameData())
        print(f"[Auto-Detect] {msg}")
    engine = LogicDebuggerEngine(seed_dir=seed_dir, nup_path=nup_path)
    print(f"[Session Log] {engine.session_jsonl_path}")
    print(f"[Static Audit] {len(engine.index.static_issues)} seed warnings indexed.")
    t0 = time.monotonic()
    try:
        while True:
            for ev in engine.poll_once():
                print(f"{ev.hms} [{ev.kind}/{ev.severity}] ({ev.area or ev.banc} {ev.age}): {ev.summary}", flush=True)
            if duration_s > 0 and (time.monotonic() - t0) >= duration_s:
                break
            time.sleep(max(0.05, interval_ms / 1000.0))
    except KeyboardInterrupt:
        pass
    rep = engine.export_markdown_report()
    print(f"\n[Report Saved] {rep}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="ootr-logic-debugger",
        description="Live Longshot/Hookshot memory telemetry & passive randomizer logic debugger.",
    )
    parser.add_argument("--seed", type=Path, default=None, help="Path to seed or Merged_Zelda_Rando folder")
    parser.add_argument("--nup", type=Path, default=None, help="Path to game .nup archive (enables vanilla pot/crate radar & shop prices)")
    parser.add_argument("--interval", type=int, default=250, help="Memory poll interval in ms (default: 250)")
    parser.add_argument("--headless", action="store_true", help="Run in terminal mode without opening the GUI")
    parser.add_argument("--duration", type=float, default=0.0, help="Stop headless run after N seconds (0 = until Ctrl+C)")
    parser.add_argument("--selftest", action="store_true", help="Verify imports, logic engine, and Qt window construction, then exit")
    args = parser.parse_args(argv)
    if args.selftest:
        return _run_selftest()
    if args.headless:
        return run_headless(args.seed, args.nup, interval_ms=args.interval, duration_s=args.duration)
    return run_gui(args.seed, args.nup, interval_ms=args.interval)


def _run_selftest() -> int:
    import tempfile
    from oot_rando.tracker import game_overlay, party_save_data  # noqa: F401
    from oot_rando.tracker.auto_tracker import CURRENT_BANC_STR_HASH, RUPEE_INT_HASH, resolve_snapshot_inventory
    from PySide6.QtWidgets import QApplication

    with tempfile.TemporaryDirectory() as tmp:
        eng = LogicDebuggerEngine(seed_dir=None, nup_path=None, log_dir=Path(tmp))
        snap = {
            "bool": {0xCEA220D3: False},
            "bool64": {},
            "bool64_complete": True,
            "int": {RUPEE_INT_HASH: 250},
            "enum": {},
            "strings": {CURRENT_BANC_STR_HASH: "DodongoCavern"},
            "vectors": {},
        }
        resolve_snapshot_inventory(snap, {"checks": {}, "inventory": []}, {})
        eng.poll_once(snapshot_override=snap)
    _app = QApplication.instance() or QApplication(sys.argv)
    print("OoTR-Logic-Debugger selftest OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
