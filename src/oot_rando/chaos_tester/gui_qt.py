"""PySide6 Desktop Studio for Universal Chaos Seed Fuzzing & Logic Verification.

100% offline/local GUI with:
- Real-time QPainter charts (CPU+CUDA stacked throughput curve, sphere depth histogram,
  placed-item category distribution bars — zero external plotting libraries required)
- Dynamic option matrix auto-populated from ``rando_options.OPTIONS`` with per-option pinning
- Clustered failure, precheck rejection, and near-deadlock outlier forensic inspector
- Strictly loopback-only (``127.0.0.1``) RTX 5080 Ollama Co-Pilot (``ootr-chaos-qwen3.8`` / ``qwen3-coder:30b``)
- One-click Markdown + JSON diagnostic bundle exporter tailored for **Gemini Carbon / Neon**
"""
from __future__ import annotations

import importlib
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
from typing import Any

from oot_rando.chaos_tester import cpu_worker
from oot_rando.chaos_tester.coordinator import ChaosConfig, ChaosCoordinator
from oot_rando.chaos_tester.exporter import (
    PROMPT_HEADERS,
    format_repro_command,
    generate_markdown_report,
    save_report_bundle,
)
from oot_rando.chaos_tester.ollama_copilot import (
    build_git_diff_targeting_prompt,
    list_local_ollama_models,
    parse_suggested_pins_json,
    stream_local_ollama_generate,
)
from oot_rando.chaos_tester.schema import PROFILES, discover_option_descriptors
from oot_rando.chaos_tester.tuner import (
    DROP_PRESETS,
    SPHERE_MODE_FLAT_OPEN,
    SPHERE_MODE_FRONTIER_DEEP,
    SPHERE_MODE_STANDARD,
    SPHERE_PRESETS,
    WITNESS_ALTERNATING,
    WITNESS_BOTTLENECK_FIRST,
    WITNESS_BROAD_FIRST,
    WITNESS_RANDOM_FLAT,
    DropTuningConfig,
    SphereTuningConfig,
    generate_filler_drops_code_snippet,
    simulate_6step_distribution,
)

STUDIO_STYLESHEET = """
QMainWindow, QWidget {
    background-color: #0b1017;
    color: #e6edf3;
    font-family: "Inter", "Segoe UI", "Noto Sans", sans-serif;
    font-size: 9.5pt;
}
QFrame#BannerFrame {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #101926, stop:0.6 #122229, stop:1 #182232);
    border: 1px solid #243649;
    border-radius: 8px;
}
QFrame#ControlCard, QFrame#ChartCard, QFrame#InspectorCard {
    background-color: #121924;
    border: 1px solid #223042;
    border-radius: 8px;
}
QFrame#KpiCard {
    background-color: #131c28;
    border: 1px solid #243347;
    border-radius: 8px;
}
QLabel#ChipGood {
    background-color: #0d2e2a;
    color: #5eead4;
    border: 1px solid #14b8a6;
    border-radius: 10px;
    padding: 3px 10px;
    font-weight: 700;
    font-size: 8.5pt;
}
QLabel#ChipCpu {
    background-color: #17253b;
    color: #93c5fd;
    border: 1px solid #3b82f6;
    border-radius: 10px;
    padding: 3px 10px;
    font-weight: 700;
    font-size: 8.5pt;
}
QLabel#ChipGold {
    background-color: #2c220e;
    color: #fcd34d;
    border: 1px solid #d97706;
    border-radius: 10px;
    padding: 3px 10px;
    font-weight: 700;
    font-size: 8.5pt;
}
QPushButton {
    background-color: #1c2736;
    color: #e6edf3;
    border: 1px solid #31435b;
    border-radius: 6px;
    padding: 6px 12px;
    font-weight: 600;
}
QPushButton:hover {
    background-color: #253447;
    border-color: #38bdf8;
}
QPushButton:disabled {
    background-color: #141b24;
    color: #596778;
    border-color: #1f2937;
}
QPushButton#StartBtn {
    background-color: #0f766e;
    border: 1px solid #2dd4bf;
    color: #f0fdfa;
    font-weight: 700;
    padding: 7px 18px;
}
QPushButton#StartBtn:hover {
    background-color: #115e59;
    border-color: #5eead4;
}
QPushButton#StopBtn {
    background-color: #7f1d1d;
    border: 1px solid #f87171;
    color: #fef2f2;
    font-weight: 700;
}
QPushButton#StopBtn:hover {
    background-color: #991b1b;
}
QPushButton#GoldBtn {
    background-color: #422d0b;
    border: 1px solid #f59e0b;
    color: #fef3c7;
    font-weight: 700;
}
QPushButton#GoldBtn:hover {
    background-color: #5c3f0e;
}
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QPlainTextEdit {
    background-color: #0e141d;
    color: #e6edf3;
    border: 1px solid #2a394d;
    border-radius: 5px;
    padding: 4px 8px;
}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QPlainTextEdit:focus {
    border-color: #2dd4bf;
}
QProgressBar {
    background-color: #0e151f;
    border: 1px solid #263548;
    border-radius: 6px;
    text-align: center;
    color: #f8fafc;
    font-weight: 700;
    min-height: 22px;
}
QProgressBar::chunk {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #0d9488, stop:0.6 #14b8a6, stop:1 #38bdf8);
    border-radius: 5px;
}
QTableWidget {
    background-color: #0f1620;
    alternate-background-color: #131c28;
    color: #e6edf3;
    gridline-color: #1e2a3a;
    border: 1px solid #223042;
    border-radius: 6px;
    selection-background-color: #1e3a5f;
    selection-color: #ffffff;
}
QHeaderView::section {
    background-color: #172130;
    color: #9fb2c8;
    font-weight: 700;
    padding: 6px;
    border: none;
    border-bottom: 1px solid #2a394d;
}
QTabWidget::pane {
    border: 1px solid #223042;
    border-radius: 7px;
    background-color: #0f1620;
}
QTabBar::tab {
    background-color: #131c27;
    color: #94a3b8;
    padding: 8px 15px;
    border: 1px solid #223042;
    border-bottom: none;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    margin-right: 3px;
    font-weight: 600;
}
QTabBar::tab:selected {
    background-color: #1a2838;
    color: #5eead4;
    border-color: #2dd4bf;
}
"""


def _open_folder(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    if sys.platform.startswith("win"):
        os.startfile(str(folder))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(folder)])
    else:
        subprocess.Popen(["xdg-open", str(folder)])


def _reload_oot_rando_modules() -> int:
    """Hot-reload ``oot_rando`` logic/randomizer/patching/catalog modules from disk."""
    prefixes = (
        "oot_rando.catalog",
        "oot_rando.logic",
        "oot_rando.game",
        "oot_rando.patching",
        "oot_rando.randomizer",
    )
    targets = [
        name
        for name in list(sys.modules.keys())
        if any(name == p or name.startswith(p + ".") for p in prefixes)
    ]
    # Reload leaf modules first, then higher-level orchestrators
    targets.sort(key=lambda n: (-n.count("."), n))
    reloaded = 0
    for mod_name in targets:
        mod = sys.modules.get(mod_name)
        if mod is not None:
            try:
                importlib.reload(mod)
                reloaded += 1
            except Exception:
                pass
    cpu_worker._WORLD = None
    return reloaded


def run_gui(initial_nup: Path | None = None) -> int:
    from PySide6.QtCore import QRectF, Qt, QTimer, Signal, QObject
    from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen
    from PySide6.QtWidgets import (
        QAbstractItemView,
        QApplication,
        QCheckBox,
        QComboBox,
        QDoubleSpinBox,
        QFileDialog,
        QFrame,
        QGridLayout,
        QHBoxLayout,
        QHeaderView,
        QLabel,
        QLineEdit,
        QMainWindow,
        QMessageBox,
        QPlainTextEdit,
        QProgressBar,
        QPushButton,
        QSlider,
        QSpinBox,
        QSplitter,
        QTabWidget,
        QTableWidget,
        QTableWidgetItem,
        QVBoxLayout,
        QWidget,
    )

    class UiBridge(QObject):
        snapshot_ready = Signal(dict)
        run_finished = Signal(dict)
        ollama_chunk = Signal(str)
        ollama_done = Signal(str, str)
        ollama_error = Signal(str)

    class ThroughputChartWidget(QWidget):
        """Custom antialiased QPainter stacked area chart for CPU + CUDA throughput."""

        def __init__(self) -> None:
            super().__init__()
            self.setMinimumHeight(185)
            self._points: list[tuple[float, float, float]] = []

        def set_points(self, pts: list[tuple[float, float, float]]) -> None:
            self._points = pts
            self.update()

        def paintEvent(self, _event: Any) -> None:
            p = QPainter(self)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            rect = self.rect().adjusted(8, 8, -8, -8)
            p.fillRect(rect, QColor("#0d131c"))
            p.setPen(QPen(QColor("#223042"), 1))
            p.drawRoundedRect(rect, 6, 6)

            title_font = QFont(self.font())
            title_font.setBold(True)
            p.setFont(title_font)
            p.setPen(QColor("#cbd5e1"))
            p.drawText(rect.adjusted(12, 8, -12, -8), Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft,
                       "Live Velocity Curve — 9950X3D Exact (Blue) + RTX 5080 CUDA (Teal)")

            plot = QRectF(rect.left() + 54, rect.top() + 34, rect.width() - 68, rect.height() - 52)
            if plot.width() < 40 or plot.height() < 30:
                return

            max_y = max((cpu + gpu for _, cpu, gpu in self._points), default=100.0)
            max_y = max(10.0, max_y * 1.15)

            # Horizontal gridlines
            small_font = QFont(self.font())
            small_font.setPointSizeF(8.0)
            p.setFont(small_font)
            for i in range(5):
                frac = i / 4.0
                y = plot.bottom() - frac * plot.height()
                p.setPen(QPen(QColor("#1a2534"), 1, Qt.PenStyle.DashLine))
                p.drawLine(int(plot.left()), int(y), int(plot.right()), int(y))
                val = max_y * frac
                p.setPen(QColor("#64748b"))
                p.drawText(
                    QRectF(rect.left() + 4, y - 8, 46, 16),
                    Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                    f"{int(val):,}",
                )

            if len(self._points) < 2:
                p.setPen(QColor("#64748b"))
                p.drawText(plot, Qt.AlignmentFlag.AlignCenter, "Waiting for live seed telemetry…")
                return

            n = len(self._points)
            tot_path = QPainterPath()
            cpu_path = QPainterPath()
            for idx, (_, cpu_v, gpu_v) in enumerate(self._points):
                x = plot.left() + (idx / max(1, n - 1)) * plot.width()
                y_tot = plot.bottom() - min(1.0, (cpu_v + gpu_v) / max_y) * plot.height()
                y_cpu = plot.bottom() - min(1.0, cpu_v / max_y) * plot.height()
                if idx == 0:
                    tot_path.moveTo(x, y_tot)
                    cpu_path.moveTo(x, y_cpu)
                else:
                    tot_path.lineTo(x, y_tot)
                    cpu_path.lineTo(x, y_cpu)

            fill_tot = QPainterPath(tot_path)
            fill_tot.lineTo(plot.right(), plot.bottom())
            fill_tot.lineTo(plot.left(), plot.bottom())
            fill_tot.closeSubpath()
            grad_tot = QLinearGradient(0, plot.top(), 0, plot.bottom())
            grad_tot.setColorAt(0.0, QColor(20, 184, 166, 110))
            grad_tot.setColorAt(1.0, QColor(20, 184, 166, 10))
            p.fillPath(fill_tot, grad_tot)
            p.setPen(QPen(QColor("#2dd4bf"), 2.0))
            p.drawPath(tot_path)

            p.setPen(QPen(QColor("#60a5fa"), 1.8))
            p.drawPath(cpu_path)

    class SphereHistogramWidget(QWidget):
        """Custom antialiased QPainter histogram for playthrough sphere depths (+ baseline overlay)."""

        def __init__(self, title: str = "Playthrough Sphere Depth Distribution (Progression Complexity)") -> None:
            super().__init__()
            self.setMinimumHeight(185)
            self._title = title
            self._hist: dict[int, int] = {}
            self._base_hist: dict[int, int] = {}
            self._base_label: str = ""

        def set_histogram(self, hist: dict[int, int]) -> None:
            self._hist = {int(k): int(v) for k, v in hist.items() if int(v) > 0}
            self.update()

        def set_baseline(self, hist: dict[int, int], label: str = "Pinned Baseline") -> None:
            self._base_hist = {int(k): int(v) for k, v in hist.items() if int(v) > 0}
            self._base_label = label if self._base_hist else ""
            self.update()

        @staticmethod
        def _hist_summary(h: dict[int, int]) -> tuple[float, int, int]:
            tot = sum(h.values())
            if tot <= 0:
                return 0.0, 0, 0
            mean = sum(k * v for k, v in h.items()) / tot
            acc = 0
            med = 0
            p90 = 0
            for k, v in sorted(h.items()):
                acc += v
                if med == 0 and acc >= max(1, round(tot * 0.5)):
                    med = k
                if p90 == 0 and acc >= max(1, round(tot * 0.9)):
                    p90 = k
            return mean, med, p90

        def paintEvent(self, _event: Any) -> None:
            p = QPainter(self)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            rect = self.rect().adjusted(8, 8, -8, -8)
            p.fillRect(rect, QColor("#0d131c"))
            p.setPen(QPen(QColor("#223042"), 1))
            p.drawRoundedRect(rect, 6, 6)

            title_font = QFont(self.font())
            title_font.setBold(True)
            p.setFont(title_font)
            p.setPen(QColor("#cbd5e1"))
            p.drawText(rect.adjusted(12, 8, -12, -8), Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft, self._title)

            if self._hist or self._base_hist:
                badge_font = QFont(self.font())
                badge_font.setPointSizeF(8.0)
                p.setFont(badge_font)
                parts = []
                if self._hist:
                    mu, med, p90 = self._hist_summary(self._hist)
                    parts.append(f"Active μ={mu:.1f} (P50={med}, P90={p90})")
                if self._base_hist:
                    bmu, bmed, _ = self._hist_summary(self._base_hist)
                    parts.append(f"Baseline μ={bmu:.1f} (P50={bmed})")
                p.setPen(QColor("#5eead4") if self._base_hist else QColor("#94a3b8"))
                p.drawText(
                    rect.adjusted(12, 8, -12, -8),
                    Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignRight,
                    "  •  ".join(parts),
                )

            plot = QRectF(rect.left() + 18, rect.top() + 34, rect.width() - 32, rect.height() - 54)
            if not self._hist and not self._base_hist:
                p.setPen(QColor("#64748b"))
                p.drawText(plot, Qt.AlignmentFlag.AlignCenter, "No passing seeds recorded yet.")
                return

            all_keys = list(self._hist.keys()) + list(self._base_hist.keys())
            min_s = min(all_keys)
            max_s = max(all_keys)
            keys = list(range(min_s, max_s + 1))

            tot_cur = max(1, sum(self._hist.values()))
            tot_base = max(1, sum(self._base_hist.values()))
            max_frac = max(
                max((v / tot_cur for v in self._hist.values()), default=0.01),
                max((v / tot_base for v in self._base_hist.values()), default=0.01),
                0.01,
            )
            slot_w = plot.width() / max(1, len(keys))
            bar_w = max(2.0, slot_w - 2.0)

            small_font = QFont(self.font())
            small_font.setPointSizeF(7.8)
            p.setFont(small_font)

            # 1. Draw translucent amber ghost bars for pinned baseline first
            if self._base_hist:
                for i, s_val in enumerate(keys):
                    bcnt = self._base_hist.get(s_val, 0)
                    if bcnt <= 0:
                        continue
                    x = plot.left() + i * slot_w
                    bh = ((bcnt / tot_base) / max_frac) * plot.height()
                    brect = QRectF(x + 1, plot.bottom() - bh, bar_w, bh)
                    p.fillRect(brect, QColor(245, 158, 11, 75))
                    p.setPen(QPen(QColor(251, 191, 36, 155), 1.0))
                    p.drawRect(brect)

            # 2. Draw active run bars on top
            for i, s_val in enumerate(keys):
                cnt = self._hist.get(s_val, 0)
                x = plot.left() + i * slot_w
                if cnt > 0:
                    h = ((cnt / tot_cur) / max_frac) * plot.height()
                    bar_rect = QRectF(x + 1.5, plot.bottom() - h, max(1.5, bar_w - 1.0), h)
                    color = QColor(245, 158, 11, 215) if s_val >= 38 else QColor(56, 189, 248, 210)
                    p.fillRect(bar_rect, color)
                if len(keys) <= 24 or i % max(1, len(keys) // 10) == 0:
                    p.setPen(QColor("#94a3b8"))
                    p.drawText(QRectF(x - 6, plot.bottom() + 3, 28, 14), Qt.AlignmentFlag.AlignCenter, str(s_val))

    class DropComparisonChartWidget(QWidget):
        """Side-by-side QPainter bar chart comparing Baseline Rev 17 vs Tuned 6-Step Empty-Check Drops."""

        def __init__(self) -> None:
            super().__init__()
            self.setMinimumHeight(215)
            self._rows: list[tuple[str, float, float]] = []

        def set_comparison(self, base_sim: dict[str, Any], tuned_sim: dict[str, Any]) -> None:
            bp = base_sim.get("per_seed", {})
            tp = tuned_sim.get("per_seed", {})

            def _high_r(d: dict[str, float]) -> float:
                return d.get("Rupees (20)", 0.0) + d.get("Rupees (50)", 0.0) + d.get("Rupees (200)", 0.0)

            self._rows = [
                ("Step 1 • Extra Ice Traps", bp.get("Ice Trap (Extra)", 0.0), tp.get("Ice Trap (Extra)", 0.0)),
                ("Step 2a • Blue Rupees (5r)", bp.get("Rupees (5)", 0.0), tp.get("Rupees (5)", 0.0)),
                ("Step 2b • 20r / 50r / 200r", _high_r(bp), _high_r(tp)),
                ("Step 3 • Recovery Hearts", bp.get("Recovery Heart", 0.0), tp.get("Recovery Heart", 0.0)),
                ("Step 4 • Magic Jars (S+L)", base_sim.get("magic_total_per_seed", 0.0), tuned_sim.get("magic_total_per_seed", 0.0)),
                ("Step 5 • Age Ammo Bundles", base_sim.get("ammo_total_per_seed", 0.0), tuned_sim.get("ammo_total_per_seed", 0.0)),
                ("Step 6 • Remake: Nothing", bp.get("Remake: Nothing", 0.0), tp.get("Remake: Nothing", 0.0)),
            ]
            self.update()

        def paintEvent(self, _event: Any) -> None:
            p = QPainter(self)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            rect = self.rect().adjusted(6, 6, -6, -6)
            p.fillRect(rect, QColor("#0d131c"))
            p.setPen(QPen(QColor("#223042"), 1))
            p.drawRoundedRect(rect, 6, 6)

            title_font = QFont(self.font())
            title_font.setBold(True)
            p.setFont(title_font)
            p.setPen(QColor("#cbd5e1"))
            p.drawText(
                rect.adjusted(10, 6, -10, -6),
                Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft,
                "Expected Checks / Seed (~583 Empty Slots) — Gray: Repo Baseline  |  Teal: Tuned",
            )

            if not self._rows:
                return

            max_v = max(max(b, t) for _, b, t in self._rows)
            max_v = max(10.0, max_v * 1.12)
            top_y = rect.top() + 30
            row_h = max(21.0, (rect.height() - 36) / len(self._rows))
            lbl_w = 172
            bar_max_w = max(40.0, rect.width() - lbl_w - 135)

            sfont = QFont(self.font())
            sfont.setPointSizeF(8.1)
            p.setFont(sfont)

            for i, (label, b_val, t_val) in enumerate(self._rows):
                y = top_y + i * row_h
                p.setPen(QColor("#cbd5e1"))
                p.drawText(QRectF(rect.left() + 10, y, lbl_w - 6, row_h), Qt.AlignmentFlag.AlignVCenter, label)

                bw = (b_val / max_v) * bar_max_w
                tw = (t_val / max_v) * bar_max_w
                half_h = max(5.0, (row_h - 7.0) / 2.0)

                p.fillRect(QRectF(rect.left() + lbl_w, y + 2.5, max(1.5, bw), half_h), QColor("#475569"))
                t_col = QColor("#2dd4bf") if abs(t_val - b_val) >= 0.3 else QColor("#38bdf8")
                p.fillRect(QRectF(rect.left() + lbl_w, y + 3.5 + half_h, max(1.5, tw), half_h), t_col)

                delta = t_val - b_val
                sign_s = f"+{delta:.1f}" if delta > 0.05 else (f"{delta:.1f}" if delta < -0.05 else "±0.0")
                p.setPen(QColor("#5eead4") if abs(delta) > 0.25 else QColor("#94a3b8"))
                p.drawText(
                    QRectF(rect.left() + lbl_w + max(bw, tw) + 7, y, 122, row_h),
                    Qt.AlignmentFlag.AlignVCenter,
                    f"{t_val:.1f} ({sign_s})",
                )

    class CategoryBarsWidget(QWidget):
        """Horizontal bar chart of placed item categories across exact seeds."""

        def __init__(self) -> None:
            super().__init__()
            self.setMinimumHeight(210)
            self._buckets: dict[str, int] = {}

        def set_buckets(self, buckets: dict[str, int]) -> None:
            self._buckets = buckets
            self.update()

        def paintEvent(self, _event: Any) -> None:
            p = QPainter(self)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            rect = self.rect().adjusted(8, 8, -8, -8)
            p.fillRect(rect, QColor("#0d131c"))
            p.setPen(QPen(QColor("#223042"), 1))
            p.drawRoundedRect(rect, 6, 6)

            title_font = QFont(self.font())
            title_font.setBold(True)
            p.setFont(title_font)
            p.setPen(QColor("#cbd5e1"))
            p.drawText(rect.adjusted(12, 8, -12, -8), Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft,
                       "Exact Item Pool Placement Distribution (Top Categories)")

            if not self._buckets:
                p.setPen(QColor("#64748b"))
                p.drawText(rect, Qt.AlignmentFlag.AlignCenter, "Run CPU Exact or Hybrid mode to populate pool breakdown.")
                return

            items = sorted(self._buckets.items(), key=lambda kv: -kv[1])[:8]
            tot = max(1, sum(self._buckets.values()))
            max_v = max(v for _, v in items) or 1

            small_font = QFont(self.font())
            small_font.setPointSizeF(8.3)
            p.setFont(small_font)

            top_y = rect.top() + 34
            row_h = max(18.0, (rect.height() - 42) / max(1, len(items)))
            label_w = 175
            bar_max_w = max(40.0, rect.width() - label_w - 115)

            for idx, (cat, val) in enumerate(items):
                y = top_y + idx * row_h
                p.setPen(QColor("#cbd5e1"))
                clean_lbl = cat.replace("logic_", "★ ").replace("filler_", "• ").replace("_", " ")
                p.drawText(QRectF(rect.left() + 12, y, label_w - 8, row_h), Qt.AlignmentFlag.AlignVCenter, clean_lbl)
                bw = (val / max_v) * bar_max_w
                bar_col = QColor("#14b8a6") if cat.startswith("logic_") else QColor("#6366f1")
                p.fillRect(QRectF(rect.left() + label_w, y + 3, bw, max(8.0, row_h - 7)), bar_col)
                pct = 100.0 * val / tot
                p.setPen(QColor("#94a3b8"))
                p.drawText(
                    QRectF(rect.left() + label_w + bw + 8, y, 98, row_h),
                    Qt.AlignmentFlag.AlignVCenter,
                    f"{val:,} ({pct:.1f}%)",
                )

    class KpiCard(QFrame):
        def __init__(self, title: str, initial: str = "0", subtitle: str = "") -> None:
            super().__init__()
            self.setObjectName("KpiCard")
            lay = QVBoxLayout(self)
            lay.setContentsMargins(12, 9, 12, 9)
            lay.setSpacing(2)
            self.title_lbl = QLabel(title)
            self.title_lbl.setStyleSheet("color: #8b9eb7; font-size: 8.3pt; font-weight: 700;")
            self.val_lbl = QLabel(initial)
            self.val_lbl.setStyleSheet("color: #f8fafc; font-size: 15pt; font-weight: 800;")
            self.sub_lbl = QLabel(subtitle)
            self.sub_lbl.setStyleSheet("color: #64748b; font-size: 8pt;")
            lay.addWidget(self.title_lbl)
            lay.addWidget(self.val_lbl)
            lay.addWidget(self.sub_lbl)

        def set_values(self, val: str, sub: str, color: str = "#f8fafc") -> None:
            self.val_lbl.setText(val)
            self.val_lbl.setStyleSheet(f"color: {color}; font-size: 15pt; font-weight: 800;")
            self.sub_lbl.setText(sub)

    class ChaosStudioWindow(QMainWindow):
        def __init__(self) -> None:
            super().__init__()
            self.coordinator = ChaosCoordinator()
            self.hw = self.coordinator.hardware
            self.bridge = UiBridge()
            self._last_snapshot: dict[str, Any] = self.coordinator.get_snapshot()
            self._displayed_cluster_samples: list[dict[str, Any]] = []
            self._option_combos: dict[str, tuple[Any, QComboBox]] = {}
            self._ollama_abort = False
            self._local_ai_notes = ""
            self._last_suggested_pins: dict[str, Any] | None = None
            self._updating_lab_controls = False

            # IMPORTANT: Never include "Longshot", "Hookshot", "Ocarina of Time", or "Zelda" in windowTitle
            # so ImpShot's PlayDock window matcher never confuses Chaos Studio with the game window!
            self.setWindowTitle("OoTR — Universal Chaos Seed & Logic Verification Studio (100% Local)")
            self.resize(1500, 940)
            self.setStyleSheet(STUDIO_STYLESHEET)

            central = QWidget()
            self.setCentralWidget(central)
            root = QVBoxLayout(central)
            root.setContentsMargins(12, 10, 12, 10)
            root.setSpacing(8)

            self._build_banner(root)
            self._build_controls(root)
            self._build_kpi_strip(root)
            self._build_tabs(root)

            if initial_nup and initial_nup.is_file():
                self.nup_edit.setText(str(initial_nup.resolve()))

            self.bridge.snapshot_ready.connect(self._on_snapshot)
            self.bridge.run_finished.connect(self._on_run_finished)
            self.bridge.ollama_chunk.connect(self._on_ollama_chunk)
            self.bridge.ollama_done.connect(self._on_ollama_done)
            self.bridge.ollama_error.connect(self._on_ollama_error)

            self._refresh_ollama_models()
            self._refresh_export_preview()

        def _build_banner(self, root: QVBoxLayout) -> None:
            banner = QFrame()
            banner.setObjectName("BannerFrame")
            blay = QHBoxLayout(banner)
            blay.setContentsMargins(14, 9, 14, 9)

            title_col = QVBoxLayout()
            t_lbl = QLabel("Universal Chaos Seed & Logic Verification Studio")
            t_lbl.setStyleSheet("font-size: 13.5pt; font-weight: 800; color: #f8fafc;")
            s_lbl = QLabel(
                "Offline Hardware-Accelerated Randomizer Logic Fuzzer • Zero Cloud Traffic • "
                "Dynamic Option Discovery + RTX 5080 CUDA Bytecode + 9950X3D Fork Pool"
            )
            s_lbl.setStyleSheet("color: #94a3b8; font-size: 8.5pt;")
            title_col.addWidget(t_lbl)
            title_col.addWidget(s_lbl)
            blay.addLayout(title_col, 1)

            cpu_chip = QLabel(f"CPU: {self.hw.cpu_model} ({self.hw.logical_threads}T)")
            cpu_chip.setObjectName("ChipCpu")
            blay.addWidget(cpu_chip)

            if self.hw.gpu_available:
                gpu_chip = QLabel(f"GPU: {self.hw.gpu_name} ({self.hw.gpu_vram_gb:.1f} GB • {self.hw.cuda_arch_flag})")
                gpu_chip.setObjectName("ChipGood")
            else:
                gpu_chip = QLabel("GPU: CPU Reference Only")
                gpu_chip.setObjectName("ChipGold")
            blay.addWidget(gpu_chip)

            ram_chip = QLabel(f"RAM: {self.hw.ram_total_gb:.0f} GB System")
            ram_chip.setObjectName("ChipGold")
            blay.addWidget(ram_chip)

            self.parity_chip = QLabel("CUDA Parity: Standby")
            self.parity_chip.setObjectName("ChipGood")
            blay.addWidget(self.parity_chip)

            dbg_btn = QPushButton("🛰 Live Logic Debugger")
            dbg_btn.setObjectName("GoldBtn")
            dbg_btn.setToolTip(
                "Launch the real-time in-game Memory & Logic Telemetry Inspector in an independent window "
                "(shares this unified standalone executable)."
            )
            dbg_btn.clicked.connect(self._launch_logic_debugger)
            blay.addWidget(dbg_btn)

            root.addWidget(banner)

        def _build_controls(self, root: QVBoxLayout) -> None:
            card = QFrame()
            card.setObjectName("ControlCard")
            grid = QGridLayout(card)
            grid.setContentsMargins(12, 10, 12, 10)
            grid.setHorizontalSpacing(10)
            grid.setVerticalSpacing(7)

            # Row 0: NUP + Profile + Backend + Reload Logic
            grid.addWidget(QLabel("Game .nup:"), 0, 0)
            self.nup_edit = QLineEdit(self.coordinator._config.nup_path)
            self.nup_edit.setPlaceholderText("Auto-discovered local .nup path (or leave blank for synthetic World mode)")
            grid.addWidget(self.nup_edit, 0, 1, 1, 3)

            browse_btn = QPushButton("Browse…")
            browse_btn.clicked.connect(self._browse_nup)
            grid.addWidget(browse_btn, 0, 4)

            grid.addWidget(QLabel("Chaos Profile:"), 0, 5)
            self.profile_combo = QComboBox()
            for key, meta in PROFILES.items():
                self.profile_combo.addItem(meta["label"], key)
            grid.addWidget(self.profile_combo, 0, 6, 1, 2)

            grid.addWidget(QLabel("Compute Engine:"), 0, 8)
            self.backend_combo = QComboBox()
            self.backend_combo.addItem("RTX 5080 CUDA Primary (CPU = Archetype Compiler & Bug Oracle)", "cuda_turbo")
            self.backend_combo.addItem("Hybrid: RTX 5080 CUDA + 9950X3D Co-Solving", "hybrid")
            self.backend_combo.addItem("CPU Exact Reference Only (No GPU)", "cpu_exact")
            if not self.hw.gpu_available:
                self.backend_combo.setCurrentIndex(2)
            grid.addWidget(self.backend_combo, 0, 9, 1, 2)

            # Row 1: Seed count, workers, RAM budget, CUDA batch, Base Seed, Buttons
            grid.addWidget(QLabel("Target Seeds:"), 1, 0)
            self.seeds_spin = QSpinBox()
            self.seeds_spin.setRange(10, 10_000_000)
            self.seeds_spin.setSingleStep(1000)
            self.seeds_spin.setValue(10000)
            grid.addWidget(self.seeds_spin, 1, 1)

            preset_seeds = QComboBox()
            for label, val in (
                ("Quick 250", 250),
                ("1,000 Seeds", 1000),
                ("10,000 Seeds", 10000),
                ("50,000 Seeds", 50000),
                ("100,000 Seeds", 100000),
                ("500,000 Seeds", 500000),
            ):
                preset_seeds.addItem(label, val)
            preset_seeds.setCurrentIndex(2)
            preset_seeds.currentIndexChanged.connect(
                lambda _: self.seeds_spin.setValue(int(preset_seeds.currentData()))
            )
            grid.addWidget(preset_seeds, 1, 2)

            self.soak_chk = QCheckBox("Continuous Soak")
            self.soak_chk.setToolTip("Run indefinitely overnight until stopped.")
            grid.addWidget(self.soak_chk, 1, 3)

            grid.addWidget(QLabel("CPU Workers:"), 1, 4)
            self.workers_spin = QSpinBox()
            self.workers_spin.setRange(1, max(64, self.hw.logical_threads))
            self.workers_spin.setValue(min(12, self.hw.recommended_cpu_workers) if self.hw.gpu_available else self.hw.recommended_cpu_workers)
            grid.addWidget(self.workers_spin, 1, 5)

            grid.addWidget(QLabel("RAM Arena (GB):"), 1, 6)
            self.ram_spin = QSpinBox()
            self.ram_spin.setRange(2, max(8, int(self.hw.ram_total_gb) - 4))
            self.ram_spin.setValue(self.hw.recommended_ram_budget_gb)
            grid.addWidget(self.ram_spin, 1, 7)

            grid.addWidget(QLabel("Base Seed:"), 1, 8)
            self.base_seed_edit = QLineEdit("chaos-2026")
            grid.addWidget(self.base_seed_edit, 1, 9)

            self.replay_chk = QCheckBox("Full 2nd Replay")
            self.replay_chk.setToolTip("Run a second independent forced Logic replay on every CPU seed (slower, ultra-strict).")
            grid.addWidget(self.replay_chk, 1, 10)

            # Row 2: Action buttons + Progress Bar
            btn_row = QHBoxLayout()
            self.start_btn = QPushButton("▶ Start Chaos Fuzzing")
            self.start_btn.setObjectName("StartBtn")
            self.start_btn.clicked.connect(self._start_run)
            btn_row.addWidget(self.start_btn)

            self.pause_btn = QPushButton("⏸ Pause")
            self.pause_btn.setEnabled(False)
            self.pause_btn.clicked.connect(self._toggle_pause)
            btn_row.addWidget(self.pause_btn)

            self.stop_btn = QPushButton("⏹ Stop")
            self.stop_btn.setObjectName("StopBtn")
            self.stop_btn.setEnabled(False)
            self.stop_btn.clicked.connect(self._stop_run)
            btn_row.addWidget(self.stop_btn)

            self.reload_btn = QPushButton("↻ Hot-Reload Repo Logic")
            self.reload_btn.setToolTip("Reload edited Python files in src/oot_rando without restarting the GUI.")
            self.reload_btn.clicked.connect(self._hot_reload_logic)
            btn_row.addWidget(self.reload_btn)

            self.pin_badge_lbl = QLabel("Pinned Overrides: None (Full Dynamic Fuzz)")
            self.pin_badge_lbl.setStyleSheet("color: #38bdf8; font-weight: 600; padding-left: 8px;")
            btn_row.addWidget(self.pin_badge_lbl)

            self.progress_bar = QProgressBar()
            self.progress_bar.setRange(0, 1000)
            self.progress_bar.setValue(0)
            self.progress_bar.setFormat("Ready — Select target seeds and click Start")
            btn_row.addWidget(self.progress_bar, 1)

            grid.addLayout(btn_row, 2, 0, 1, 11)
            root.addWidget(card)

        def _build_kpi_strip(self, root: QVBoxLayout) -> None:
            strip = QHBoxLayout()
            strip.setSpacing(8)
            self.kpi_done = KpiCard("SEEDS EVALUATED", "0", "CPU: 0 | CUDA: 0")
            self.kpi_speed = KpiCard("THROUGHPUT", "0.0 /s", "Peak: 0.0 /s")
            self.kpi_pass = KpiCard("PASSED BEATABLE", "0 (100%)", "All invariants clean")
            self.kpi_bugs = KpiCard("HARD BUGS / CRASHES", "0", "Deadlocks / Violations")
            self.kpi_pre = KpiCard("PRECHECK REJECTS", "0", "Capacity / Bipartite")
            self.kpi_spheres = KpiCard("SPHERE DEPTH", "0.0", "Range: 0 .. 0")
            self.kpi_mem = KpiCard("64GB RAM ARENA", "0 MB", f"Free Sys RAM: {self.hw.ram_available_gb:.1f} GB")
            for kpi in (
                self.kpi_done,
                self.kpi_speed,
                self.kpi_pass,
                self.kpi_bugs,
                self.kpi_pre,
                self.kpi_spheres,
                self.kpi_mem,
            ):
                strip.addWidget(kpi, 1)
            root.addLayout(strip)

        def _build_tabs(self, root: QVBoxLayout) -> None:
            self.tabs = QTabWidget()
            root.addWidget(self.tabs, 1)

            # --- Tab 1: Live Dashboard & Visual Charts ---
            dash = QWidget()
            dlay = QVBoxLayout(dash)
            top_charts = QHBoxLayout()
            self.tp_chart = ThroughputChartWidget()
            self.sph_chart = SphereHistogramWidget()
            top_charts.addWidget(self.tp_chart, 3)
            top_charts.addWidget(self.sph_chart, 2)
            dlay.addLayout(top_charts, 1)

            bot_row = QHBoxLayout()
            self.cat_chart = CategoryBarsWidget()
            bot_row.addWidget(self.cat_chart, 3)

            ev_card = QFrame()
            ev_card.setObjectName("ChartCard")
            ev_lay = QVBoxLayout(ev_card)
            ev_hdr = QLabel("Live Anomaly & Precheck Feed (Most Recent First)")
            ev_hdr.setStyleSheet("font-weight: 700; color: #cbd5e1;")
            ev_lay.addWidget(ev_hdr)
            self.events_table = QTableWidget(0, 4)
            self.events_table.setHorizontalHeaderLabels(["Seed Key", "Status", "Engine", "Detail"])
            self.events_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
            self.events_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
            self.events_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
            self.events_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
            self.events_table.setAlternatingRowColors(True)
            self.events_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
            ev_lay.addWidget(self.events_table, 1)
            bot_row.addWidget(ev_card, 2)
            dlay.addLayout(bot_row, 1)
            self.tabs.addTab(dash, "📊 Live Telemetry & Charts")

            # --- Tab 2: Dynamic Option Space & Pinning Matrix ---
            opt_tab = QWidget()
            olay = QVBoxLayout(opt_tab)
            otop = QHBoxLayout()
            otop.addWidget(QLabel("Filter Option:"))
            self.opt_filter_edit = QLineEdit()
            self.opt_filter_edit.setPlaceholderText("Search option name, tab, or description (e.g. forging, keys, souls, song)…")
            self.opt_filter_edit.textChanged.connect(self._filter_option_table)
            otop.addWidget(self.opt_filter_edit, 1)

            otop.addWidget(QLabel("Open Forest Gate:"))
            self.open_forest_combo = QComboBox()
            self.open_forest_combo.addItem("🎲 Fuzz Both (Open & Closed)", "fuzz")
            self.open_forest_combo.addItem("📌 Pin: Open Forest (True)", "true")
            self.open_forest_combo.addItem("📌 Pin: Closed Forest (False)", "false")
            self.open_forest_combo.currentIndexChanged.connect(self._update_pin_summary)
            otop.addWidget(self.open_forest_combo)

            reset_pins_btn = QPushButton("Reset All Pins to Fuzz")
            reset_pins_btn.clicked.connect(self._reset_all_pins)
            otop.addWidget(reset_pins_btn)
            olay.addLayout(otop)

            descs = discover_option_descriptors()
            self.opt_table = QTableWidget(len(descs), 5)
            self.opt_table.setHorizontalHeaderLabels(["Tab", "Option Key", "Label", "Supported Values", "Fuzz / Pin Override"])
            self.opt_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
            self.opt_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
            self.opt_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
            self.opt_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
            self.opt_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
            self.opt_table.setAlternatingRowColors(True)
            self.opt_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)

            for row_i, d in enumerate(descs):
                self.opt_table.setItem(row_i, 0, QTableWidgetItem(d.tab))
                self.opt_table.setItem(row_i, 1, QTableWidgetItem(d.name))
                lbl_item = QTableWidgetItem(d.label)
                lbl_item.setToolTip(d.help)
                self.opt_table.setItem(row_i, 2, lbl_item)
                self.opt_table.setItem(row_i, 3, QTableWidgetItem(", ".join(str(v) for v in d.supported_values[:10])))

                combo = QComboBox()
                combo.addItem("🎲 Fuzz (Dynamic)", "__FUZZ__")
                if d.kind not in ("items", "list"):
                    for sv in d.supported_values:
                        combo.addItem(f"📌 Pin = {sv!r}", sv)
                else:
                    combo.setEnabled(False)
                combo.currentIndexChanged.connect(self._update_pin_summary)
                self._option_combos[d.name] = (d, combo)
                self.opt_table.setCellWidget(row_i, 4, combo)

            olay.addWidget(self.opt_table, 1)
            self.tabs.addTab(opt_tab, f"🎛 Option Matrix & Pins ({len(descs)} Discovered)")

            # --- Tab 3: 6-Step Empty-Check Drop Balance & Sphere-Depth Fine-Tuning Lab ---
            self._build_drop_and_sphere_lab_tab()

            # --- Tab 4: Forensic Failure & Near-Deadlock Inspector ---
            insp_tab = QWidget()
            ilay = QVBoxLayout(insp_tab)
            itop = QHBoxLayout()
            itop.addWidget(QLabel("Inspect View:"))
            self.cluster_mode_combo = QComboBox()
            self.cluster_mode_combo.addItem("All Clusters & Hardest Near-Deadlock Outliers", "all")
            self.cluster_mode_combo.addItem("Hard Bugs Only (Deadlocks / Violations / Exceptions)", "hard")
            self.cluster_mode_combo.addItem("Precheck Capacity Rejections Only", "precheck")
            self.cluster_mode_combo.addItem("Hardest Passing Seeds (High Attempts / Swaps / Spheres)", "outliers")
            self.cluster_mode_combo.currentIndexChanged.connect(lambda _: self._populate_inspector_table())
            itop.addWidget(self.cluster_mode_combo)
            itop.addStretch(1)

            reverify_btn = QPushButton("▶ Re-Verify Selected Seed in Exact Python Now")
            reverify_btn.clicked.connect(self._reverify_selected_seed)
            itop.addWidget(reverify_btn)

            copy_repro_btn = QPushButton("📋 Copy 1-Line CLI Reproducer")
            copy_repro_btn.clicked.connect(self._copy_selected_repro)
            itop.addWidget(copy_repro_btn)
            ilay.addLayout(itop)

            splitter = QSplitter(Qt.Orientation.Vertical)
            self.cluster_table = QTableWidget(0, 5)
            self.cluster_table.setHorizontalHeaderLabels(["Category", "Count / Score", "Sample Seed", "Origin", "Signature / Bottleneck"])
            self.cluster_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
            self.cluster_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
            self.cluster_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
            self.cluster_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
            self.cluster_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
            self.cluster_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
            self.cluster_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
            self.cluster_table.itemSelectionChanged.connect(self._on_cluster_selected)
            splitter.addWidget(self.cluster_table)

            self.forensic_detail = QPlainTextEdit()
            self.forensic_detail.setReadOnly(True)
            self.forensic_detail.setFont(QFont("JetBrains Mono", 9))
            self.forensic_detail.setPlaceholderText("Select any failure cluster or near-deadlock seed above to inspect its exact option diff, violations, traceback, and CLI reproducer.")
            splitter.addWidget(self.forensic_detail)
            ilay.addWidget(splitter, 1)
            self.tabs.addTab(insp_tab, "🔬 Bugs & Outlier Inspector")

            # --- Tab 4: Option Risk & Space Coverage ---
            cov_tab = QWidget()
            clay = QVBoxLayout(cov_tab)
            self.cov_summary_lbl = QLabel("Option-Value Pairs Exercised: 0")
            self.cov_summary_lbl.setStyleSheet("font-weight: 700; color: #5eead4;")
            clay.addWidget(self.cov_summary_lbl)
            self.risk_table = QTableWidget(0, 6)
            self.risk_table.setHorizontalHeaderLabels([
                "Option", "Value", "Seeds Tested", "Hard Failures", "Precheck Rejects", "Multi-Attempt % / Avg Spheres"
            ])
            self.risk_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
            self.risk_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
            self.risk_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
            self.risk_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
            self.risk_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
            self.risk_table.horizontalHeader().setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
            self.risk_table.setAlternatingRowColors(True)
            self.risk_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
            clay.addWidget(self.risk_table, 1)
            self.tabs.addTab(cov_tab, "🛡 Coverage & Option Friction")

            # --- Tab 5: Local RTX 5080 Ollama Co-Pilot (Qwen3.8 / Qwen3-Coder) ---
            ai_tab = QWidget()
            alay = QVBoxLayout(ai_tab)
            abar = QHBoxLayout()
            loop_chip = QLabel("🔒 127.0.0.1 Loopback Only (Zero Internet / Zero Cloud)")
            loop_chip.setObjectName("ChipGood")
            abar.addWidget(loop_chip)

            abar.addWidget(QLabel("Local Ollama Model:"))
            self.ollama_model_combo = QComboBox()
            self.ollama_model_combo.setMinimumWidth(230)
            abar.addWidget(self.ollama_model_combo)

            ref_m_btn = QPushButton("↻ Refresh")
            ref_m_btn.clicked.connect(self._refresh_ollama_models)
            abar.addWidget(ref_m_btn)

            self.ollama_think_chk = QCheckBox("Deep Thinking (Qwen3.8)")
            self.ollama_think_chk.setChecked(False)
            abar.addWidget(self.ollama_think_chk)
            abar.addStretch(1)
            alay.addLayout(abar)

            abtn_row = QHBoxLayout()
            self.btn_ai_diff = QPushButton("🔍 1. Target Options from Local Git Diff")
            self.btn_ai_diff.clicked.connect(self._run_ollama_git_diff_targeting)
            abtn_row.addWidget(self.btn_ai_diff)

            self.btn_ai_triage = QPushButton("🧠 2. Triage Current Run Telemetry Locally")
            self.btn_ai_triage.setObjectName("StartBtn")
            self.btn_ai_triage.clicked.connect(self._run_ollama_triage)
            abtn_row.addWidget(self.btn_ai_triage)

            self.btn_ai_adv = QPushButton("⚔ 3. Synthesize Adversarial Pins from Friction")
            self.btn_ai_adv.setObjectName("GoldBtn")
            self.btn_ai_adv.clicked.connect(self._run_ollama_adversarial)
            abtn_row.addWidget(self.btn_ai_adv)

            self.btn_apply_ai_pins = QPushButton("⚡ Apply Suggested Option Pins")
            self.btn_apply_ai_pins.setEnabled(False)
            self.btn_apply_ai_pins.clicked.connect(self._apply_ai_suggested_pins)
            abtn_row.addWidget(self.btn_apply_ai_pins)

            self.btn_ai_stop = QPushButton("Stop LLM")
            self.btn_ai_stop.setEnabled(False)
            self.btn_ai_stop.clicked.connect(self._abort_ollama)
            abtn_row.addWidget(self.btn_ai_stop)
            alay.addLayout(abtn_row)

            self.ollama_output = QPlainTextEdit()
            self.ollama_output.setReadOnly(True)
            self.ollama_output.setFont(QFont("JetBrains Mono", 9.5))
            self.ollama_output.setPlaceholderText(
                "Local RTX 5080 Ollama Co-Pilot ready (ootr-chaos-qwen3.8 / qwen3-coder:30b).\n"
                "• Click 'Target Options from Local Git Diff' before a run to auto-pin options around your code edits.\n"
                "• Click 'Triage Current Run Telemetry Locally' after or during a run for instant offline root-cause analysis."
            )
            alay.addWidget(self.ollama_output, 1)
            self.tabs.addTab(ai_tab, "🤖 Local Ollama Co-Pilot (Qwen3.8)")

            # --- Tab 6: Gemini Carbon / Neon Export ---
            exp_tab = QWidget()
            elay = QVBoxLayout(exp_tab)
            ebar = QHBoxLayout()
            ebar.addWidget(QLabel("Analysis Prompt Header:"))
            self.export_focus_combo = QComboBox()
            self.export_focus_combo.addItem("Root-Cause Logic & Bug Triage", "bug_triage")
            self.export_focus_combo.addItem("Logic Fragility & Near-Deadlock Audit", "fragility_audit")
            self.export_focus_combo.addItem("Item Pool & Economy Balance Review", "economy_balance")
            self.export_focus_combo.currentIndexChanged.connect(lambda _: self._refresh_export_preview())
            ebar.addWidget(self.export_focus_combo)

            self.include_local_ai_chk = QCheckBox("Append Local Qwen Co-Pilot Notes")
            self.include_local_ai_chk.setChecked(True)
            self.include_local_ai_chk.toggled.connect(lambda _: self._refresh_export_preview())
            ebar.addWidget(self.include_local_ai_chk)

            regen_btn = QPushButton("🔄 Refresh Report")
            regen_btn.clicked.connect(self._refresh_export_preview)
            ebar.addWidget(regen_btn)

            copy_md_btn = QPushButton("📋 Copy Markdown for Gemini Carbon / Neon")
            copy_md_btn.setObjectName("StartBtn")
            copy_md_btn.clicked.connect(self._copy_markdown_export)
            ebar.addWidget(copy_md_btn)

            save_bundle_btn = QPushButton("💾 Save Bundle (.md + .json)")
            save_bundle_btn.setObjectName("GoldBtn")
            save_bundle_btn.clicked.connect(self._save_export_bundle)
            ebar.addWidget(save_bundle_btn)

            open_rep_btn = QPushButton("📂 Reports Folder")
            open_rep_btn.clicked.connect(lambda: _open_folder(self.coordinator.repo_root / "chaos_reports"))
            ebar.addWidget(open_rep_btn)
            elay.addLayout(ebar)

            self.export_preview = QPlainTextEdit()
            self.export_preview.setReadOnly(True)
            self.export_preview.setFont(QFont("JetBrains Mono", 9))
            elay.addWidget(self.export_preview, 1)
            self.tabs.addTab(exp_tab, "📤 Gemini Carbon / Neon Export")

        def _build_drop_and_sphere_lab_tab(self) -> None:
            lab_tab = QWidget()
            h_split = QHBoxLayout(lab_tab)
            h_split.setSpacing(10)

            # ================ LEFT HALF: 6-Step Empty-Check Drop Balancer ================
            drop_card = QFrame()
            drop_card.setObjectName("ControlCard")
            dlay = QVBoxLayout(drop_card)
            dlay.setContentsMargins(12, 10, 12, 10)
            dlay.setSpacing(7)

            dhdr = QHBoxLayout()
            dlbl = QLabel("⚖ 6-Step Synthetic Empty-Check Drop Balancer (filler_drops.py)")
            dlbl.setStyleSheet("font-size: 10.5pt; font-weight: 800; color: #5eead4;")
            dhdr.addWidget(dlbl, 1)
            self.drop_enable_chk = QCheckBox("Apply Drop Tuning to Runs")
            self.drop_enable_chk.setStyleSheet("font-weight: 700; color: #fcd34d;")
            self.drop_enable_chk.toggled.connect(self._on_drop_controls_changed)
            dhdr.addWidget(self.drop_enable_chk)
            dlay.addLayout(dhdr)

            dp_row = QHBoxLayout()
            dp_row.addWidget(QLabel("Drop Preset:"))
            self.drop_preset_combo = QComboBox()
            for p_key, (p_lbl, _) in DROP_PRESETS.items():
                self.drop_preset_combo.addItem(p_lbl, p_key)
            self.drop_preset_combo.currentIndexChanged.connect(self._on_drop_preset_selected)
            dp_row.addWidget(self.drop_preset_combo, 1)

            self.drop_sim_traps_chk = QCheckBox("Preview: Traps On")
            self.drop_sim_traps_chk.setChecked(True)
            self.drop_sim_traps_chk.toggled.connect(self._refresh_drop_simulation)
            dp_row.addWidget(self.drop_sim_traps_chk)

            self.drop_sim_forge_chk = QCheckBox("Preview: Goron Smithing On")
            self.drop_sim_forge_chk.setChecked(False)
            self.drop_sim_forge_chk.toggled.connect(self._refresh_drop_simulation)
            dp_row.addWidget(self.drop_sim_forge_chk)
            dlay.addLayout(dp_row)

            dgrid = QGridLayout()
            dgrid.setHorizontalSpacing(8)
            dgrid.setVerticalSpacing(5)

            def _dspin(lo: float, hi: float, val: float, step: float = 0.5, suffix: str = "%") -> QDoubleSpinBox:
                sp = QDoubleSpinBox()
                sp.setRange(lo, hi)
                sp.setDecimals(2 if step < 0.25 else 1)
                sp.setSingleStep(step)
                sp.setSuffix(suffix)
                sp.setValue(val)
                sp.valueChanged.connect(self._on_drop_controls_changed)
                return sp

            dgrid.addWidget(QLabel("Step 1 • Extra Ice Trap %:"), 0, 0)
            self.sp_trap_pct = _dspin(0.0, 50.0, 5.0, 0.5)
            dgrid.addWidget(self.sp_trap_pct, 0, 1)

            dgrid.addWidget(QLabel("Step 2 • Non-Green Rupee %:"), 0, 2)
            self.sp_rupee_pct = _dspin(0.0, 85.0, 25.0, 1.0)
            dgrid.addWidget(self.sp_rupee_pct, 0, 3)

            dgrid.addWidget(QLabel("  ↳ Gold 200r / Purple 50r %:"), 1, 0)
            r_sub1 = QHBoxLayout()
            self.sp_r200_pct = _dspin(0.0, 30.0, 0.5, 0.1)
            self.sp_r50_pct = _dspin(0.0, 50.0, 5.0, 0.5)
            r_sub1.addWidget(self.sp_r200_pct)
            r_sub1.addWidget(self.sp_r50_pct)
            dgrid.addLayout(r_sub1, 1, 1)

            dgrid.addWidget(QLabel("  ↳ Red 20r % / Blue 5r Rem:"), 1, 2)
            r_sub2 = QHBoxLayout()
            self.sp_r20_pct = _dspin(0.0, 70.0, 10.0, 1.0)
            self.lbl_r5_rem = QLabel("5r = 84.5%")
            self.lbl_r5_rem.setStyleSheet("color: #93c5fd; font-weight: 700;")
            r_sub2.addWidget(self.sp_r20_pct)
            r_sub2.addWidget(self.lbl_r5_rem)
            dgrid.addLayout(r_sub2, 1, 3)

            dgrid.addWidget(QLabel("Step 3 • Heart Cond %:"), 2, 0)
            self.sp_heart_pct = _dspin(0.0, 95.0, 50.0, 2.0)
            dgrid.addWidget(self.sp_heart_pct, 2, 1)

            dgrid.addWidget(QLabel("Step 4 • Magic Cond % (vs Ammo):"), 2, 2)
            self.sp_magic_pct = _dspin(0.0, 95.0, 50.0, 2.0)
            dgrid.addWidget(self.sp_magic_pct, 2, 3)

            dgrid.addWidget(QLabel("  ↳ Large Magic Jar Share %:"), 3, 0)
            self.sp_magic_lg_pct = _dspin(0.0, 100.0, 50.0, 5.0)
            dgrid.addWidget(self.sp_magic_lg_pct, 3, 1)

            dgrid.addWidget(QLabel("Step 6 • Remake: Nothing %:"), 3, 2)
            self.sp_nothing_pct = _dspin(0.0, 25.0, 0.5, 0.1)
            dgrid.addWidget(self.sp_nothing_pct, 3, 3)

            dgrid.addWidget(QLabel("Smithy Upgrade (20r:50r:200r):"), 4, 0)
            fg_box = QHBoxLayout()
            self.sp_fg20 = QSpinBox()
            self.sp_fg20.setRange(0, 50)
            self.sp_fg20.setValue(11)
            self.sp_fg20.setPrefix("20r:")
            self.sp_fg50 = QSpinBox()
            self.sp_fg50.setRange(0, 50)
            self.sp_fg50.setValue(7)
            self.sp_fg50.setPrefix("50r:")
            self.sp_fg200 = QSpinBox()
            self.sp_fg200.setRange(0, 50)
            self.sp_fg200.setValue(2)
            self.sp_fg200.setPrefix("200r:")
            for w_sp in (self.sp_fg20, self.sp_fg50, self.sp_fg200):
                w_sp.valueChanged.connect(self._on_drop_controls_changed)
                fg_box.addWidget(w_sp)
            dgrid.addLayout(fg_box, 4, 1, 1, 3)
            dlay.addLayout(dgrid)

            self.drop_comp_chart = DropComparisonChartWidget()
            dlay.addWidget(self.drop_comp_chart, 1)

            self.drop_econ_lbl = QLabel("")
            self.drop_econ_lbl.setWordWrap(True)
            self.drop_econ_lbl.setStyleSheet(
                "background-color: #0e151f; border: 1px solid #223042; border-radius: 5px; padding: 6px 9px; color: #cbd5e1; font-size: 8.6pt;"
            )
            dlay.addWidget(self.drop_econ_lbl)

            dbtn_row = QHBoxLayout()
            rst_drop_btn = QPushButton("↺ Reset to Rev 17 Baseline")
            rst_drop_btn.clicked.connect(lambda: self.drop_preset_combo.setCurrentIndex(0))
            dbtn_row.addWidget(rst_drop_btn)

            copy_drop_code_btn = QPushButton("📋 Copy Ready-to-Paste filler_drops.py Code")
            copy_drop_code_btn.setObjectName("StartBtn")
            copy_drop_code_btn.clicked.connect(self._copy_tuned_drop_code)
            dbtn_row.addWidget(copy_drop_code_btn, 1)
            dlay.addLayout(dbtn_row)

            # ================ RIGHT HALF: Sphere-Depth Fine-Tuning Lab ================
            sph_card = QFrame()
            sph_card.setObjectName("ControlCard")
            slay = QVBoxLayout(sph_card)
            slay.setContentsMargins(12, 10, 12, 10)
            slay.setSpacing(7)

            shdr = QHBoxLayout()
            slbl = QLabel("🧭 Sphere-Depth Fine-Tuning Lab (RTX 5080 CUDA + Python)")
            slbl.setStyleSheet("font-size: 10.5pt; font-weight: 800; color: #38bdf8;")
            shdr.addWidget(slbl, 1)
            self.sph_enable_chk = QCheckBox("Apply Sphere Tinker to Runs")
            self.sph_enable_chk.setStyleSheet("font-weight: 700; color: #fcd34d;")
            self.sph_enable_chk.toggled.connect(self._on_sphere_controls_changed)
            shdr.addWidget(self.sph_enable_chk)
            slay.addLayout(shdr)

            sp_row = QHBoxLayout()
            sp_row.addWidget(QLabel("Sphere Preset:"))
            self.sph_preset_combo = QComboBox()
            for s_key, (s_lbl, _) in SPHERE_PRESETS.items():
                self.sph_preset_combo.addItem(s_lbl, s_key)
            self.sph_preset_combo.currentIndexChanged.connect(self._on_sphere_preset_selected)
            sp_row.addWidget(self.sph_preset_combo, 1)
            slay.addLayout(sp_row)

            sgrid = QGridLayout()
            sgrid.setHorizontalSpacing(10)
            sgrid.setVerticalSpacing(6)

            sgrid.addWidget(QLabel("Sphere Routing Policy:"), 0, 0)
            self.sph_mode_combo = QComboBox()
            self.sph_mode_combo.addItem("Standard (!Sphere-0 Base Collected — Default)", SPHERE_MODE_STANDARD)
            self.sph_mode_combo.addItem("Flat / Open Routing (Prefer Earliest Reachable Sphere)", SPHERE_MODE_FLAT_OPEN)
            self.sph_mode_combo.addItem("Frontier Deep Chain (Prefer Highest Reachable Sphere)", SPHERE_MODE_FRONTIER_DEEP)
            self.sph_mode_combo.currentIndexChanged.connect(self._on_sphere_controls_changed)
            sgrid.addWidget(self.sph_mode_combo, 0, 1, 1, 3)

            sgrid.addWidget(QLabel("Routing Bias Probability:"), 1, 0)
            bias_row = QHBoxLayout()
            self.sph_bias_slider = QSlider(Qt.Orientation.Horizontal)
            self.sph_bias_slider.setRange(0, 100)
            self.sph_bias_slider.setValue(100)
            self.sph_bias_spin = QSpinBox()
            self.sph_bias_spin.setRange(0, 100)
            self.sph_bias_spin.setSuffix("%")
            self.sph_bias_spin.setValue(100)
            self.sph_bias_slider.valueChanged.connect(self.sph_bias_spin.setValue)
            self.sph_bias_spin.valueChanged.connect(self.sph_bias_slider.setValue)
            self.sph_bias_spin.valueChanged.connect(self._on_sphere_controls_changed)
            bias_row.addWidget(self.sph_bias_slider, 1)
            bias_row.addWidget(self.sph_bias_spin)
            sgrid.addLayout(bias_row, 1, 1, 1, 3)

            sgrid.addWidget(QLabel("Witness Bucket Order:"), 2, 0)
            self.sph_witness_combo = QComboBox()
            self.sph_witness_combo.addItem("Alternating (+1 Even / -1 Odd Attempts — Default)", WITNESS_ALTERNATING)
            self.sph_witness_combo.addItem("Bottleneck-First (+1 Tight Witness First → Deeper Chains)", WITNESS_BOTTLENECK_FIRST)
            self.sph_witness_combo.addItem("Broad-Access First (-1 Wide Items First → Open World)", WITNESS_BROAD_FIRST)
            self.sph_witness_combo.addItem("Unbucketed Flat Shuffle (Dungeon-Safe Random Order)", WITNESS_RANDOM_FLAT)
            self.sph_witness_combo.currentIndexChanged.connect(self._on_sphere_controls_changed)
            sgrid.addWidget(self.sph_witness_combo, 2, 1, 1, 3)

            sgrid.addWidget(QLabel("Sphere-0 Prog Cap:"), 3, 0)
            self.sph_s0_cap_spin = QSpinBox()
            self.sph_s0_cap_spin.setRange(0, 50)
            self.sph_s0_cap_spin.setSpecialValueText("0 (No Explicit Cap)")
            self.sph_s0_cap_spin.setValue(0)
            self.sph_s0_cap_spin.valueChanged.connect(self._on_sphere_controls_changed)
            sgrid.addWidget(self.sph_s0_cap_spin, 3, 1)

            sgrid.addWidget(QLabel("Best-of-K Candidates:"), 3, 2)
            self.sph_bestk_spin = QSpinBox()
            self.sph_bestk_spin.setRange(1, 4)
            self.sph_bestk_spin.setValue(1)
            self.sph_bestk_spin.setToolTip("Evaluate K candidate fills per seed on RTX 5080 and keep the valid fill closest to Target Spheres.")
            self.sph_bestk_spin.valueChanged.connect(self._on_sphere_controls_changed)
            sgrid.addWidget(self.sph_bestk_spin, 3, 3)

            sgrid.addWidget(QLabel("Target Sphere Depth:"), 4, 0)
            self.sph_target_spin = QSpinBox()
            self.sph_target_spin.setRange(0, 80)
            self.sph_target_spin.setSpecialValueText("0 (Off — Free Depth)")
            self.sph_target_spin.setValue(0)
            self.sph_target_spin.valueChanged.connect(self._on_sphere_controls_changed)
            sgrid.addWidget(self.sph_target_spin, 4, 1)

            self.sph_explain_lbl = QLabel("Tip: Pin a baseline curve first, tweak controls, then click Quick 336-Seed Probe!")
            self.sph_explain_lbl.setStyleSheet("color: #94a3b8; font-size: 8.3pt;")
            sgrid.addWidget(self.sph_explain_lbl, 4, 2, 1, 2)
            slay.addLayout(sgrid)

            self.lab_sph_chart = SphereHistogramWidget("Live Sphere Curve vs Pinned Baseline (Amber = Baseline, Cyan = Active)")
            slay.addWidget(self.lab_sph_chart, 1)

            sbtn_row = QHBoxLayout()
            pin_base_btn = QPushButton("📌 Pin Current Curve as Baseline")
            pin_base_btn.clicked.connect(self._pin_sphere_baseline)
            sbtn_row.addWidget(pin_base_btn)

            clr_base_btn = QPushButton("✖ Clear Baseline")
            clr_base_btn.clicked.connect(self._clear_sphere_baseline)
            sbtn_row.addWidget(clr_base_btn)

            probe_btn = QPushButton("⚡ Quick 336-Seed Sphere Probe")
            probe_btn.setObjectName("GoldBtn")
            probe_btn.clicked.connect(self._run_quick_sphere_probe)
            sbtn_row.addWidget(probe_btn, 1)
            slay.addLayout(sbtn_row)

            h_split.addWidget(drop_card, 1)
            h_split.addWidget(sph_card, 1)
            self.tabs.addTab(lab_tab, "⚖ Drop Balance & Sphere Lab")
            self._refresh_drop_simulation()

        # ---------------- Lab & Unified Debugger Helpers ----------------

        def _launch_logic_debugger(self) -> None:
            nup_txt = self.nup_edit.text().strip()
            extra_args: list[str] = ["--debugger"]
            if nup_txt and Path(nup_txt).is_file():
                extra_args.extend(["--nup", nup_txt])
            appimage_env = os.environ.get("APPIMAGE")
            if getattr(sys, "frozen", False):
                exe = appimage_env if (appimage_env and Path(appimage_env).is_file()) else sys.executable
                cmd = [exe, *extra_args]
            else:
                cmd = [sys.executable, "-m", "oot_rando.chaos_tester", *extra_args]
            subprocess.Popen(cmd, start_new_session=True)
            self.progress_bar.setFormat("Launched Live Logic & Telemetry Inspector window.")

        def _collect_drop_tuning(self) -> DropTuningConfig:
            return DropTuningConfig(
                enabled=self.drop_enable_chk.isChecked(),
                step1_trap_pct=float(self.sp_trap_pct.value()),
                step2_rupee_pct=float(self.sp_rupee_pct.value()),
                rupee_gold_200_pct=float(self.sp_r200_pct.value()),
                rupee_purple_50_pct=float(self.sp_r50_pct.value()),
                rupee_red_20_pct=float(self.sp_r20_pct.value()),
                step3_heart_cond_pct=float(self.sp_heart_pct.value()),
                step4_magic_cond_pct=float(self.sp_magic_pct.value()),
                magic_large_share_pct=float(self.sp_magic_lg_pct.value()),
                step6_nothing_pct=float(self.sp_nothing_pct.value()),
                forging_20r_weight=int(self.sp_fg20.value()),
                forging_50r_weight=int(self.sp_fg50.value()),
                forging_200r_weight=int(self.sp_fg200.value()),
            )

        def _collect_sphere_tuning(self) -> SphereTuningConfig:
            return SphereTuningConfig(
                enabled=self.sph_enable_chk.isChecked(),
                deep_bias_pct=int(self.sph_bias_spin.value()),
                routing_mode=int(self.sph_mode_combo.currentData()),
                witness_mode=int(self.sph_witness_combo.currentData()),
                sphere0_prog_cap=int(self.sph_s0_cap_spin.value()),
                best_of_k=int(self.sph_bestk_spin.value()),
                target_spheres=int(self.sph_target_spin.value()),
            )

        def _on_drop_preset_selected(self) -> None:
            key = str(self.drop_preset_combo.currentData() or "baseline_rev17")
            _, cfg = DROP_PRESETS[key]
            self._updating_lab_controls = True
            try:
                self.drop_enable_chk.setChecked(cfg.enabled)
                self.sp_trap_pct.setValue(cfg.step1_trap_pct)
                self.sp_rupee_pct.setValue(cfg.step2_rupee_pct)
                self.sp_r200_pct.setValue(cfg.rupee_gold_200_pct)
                self.sp_r50_pct.setValue(cfg.rupee_purple_50_pct)
                self.sp_r20_pct.setValue(cfg.rupee_red_20_pct)
                self.sp_heart_pct.setValue(cfg.step3_heart_cond_pct)
                self.sp_magic_pct.setValue(cfg.step4_magic_cond_pct)
                self.sp_magic_lg_pct.setValue(cfg.magic_large_share_pct)
                self.sp_nothing_pct.setValue(cfg.step6_nothing_pct)
                self.sp_fg20.setValue(cfg.forging_20r_weight)
                self.sp_fg50.setValue(cfg.forging_50r_weight)
                self.sp_fg200.setValue(cfg.forging_200r_weight)
            finally:
                self._updating_lab_controls = False
            self._refresh_drop_simulation()
            self._update_pin_summary()

        def _on_drop_controls_changed(self) -> None:
            if self._updating_lab_controls:
                return
            cfg = self._collect_drop_tuning()
            if not cfg.is_baseline() and not self.drop_enable_chk.isChecked():
                self._updating_lab_controls = True
                self.drop_enable_chk.setChecked(True)
                self._updating_lab_controls = False
            self._refresh_drop_simulation()
            self._update_pin_summary()

        def _refresh_drop_simulation(self) -> None:
            cfg = self._collect_drop_tuning()
            rem_5r = cfg.rupee_blue_5_pct()
            used_sub = cfg.rupee_gold_200_pct + cfg.rupee_purple_50_pct + cfg.rupee_red_20_pct
            if used_sub > 100.0:
                self.lbl_r5_rem.setText(f"⚠ Over 100% ({used_sub:.1f}%)")
                self.lbl_r5_rem.setStyleSheet("color: #f87171; font-weight: 700;")
            else:
                self.lbl_r5_rem.setText(f"5r = {rem_5r:.1f}%")
                self.lbl_r5_rem.setStyleSheet("color: #93c5fd; font-weight: 700;")

            traps_on = self.drop_sim_traps_chk.isChecked()
            forge_on = self.drop_sim_forge_chk.isChecked()
            base_sim = simulate_6step_distribution(DropTuningConfig(enabled=False), traps_on=traps_on, forging_on=forge_on)
            tuned_sim = simulate_6step_distribution(cfg, traps_on=traps_on, forging_on=forge_on)
            self.drop_comp_chart.set_comparison(base_sim, tuned_sim)

            b_rup = base_sim["synthetic_rupee_value_per_seed"]
            t_rup = tuned_sim["synthetic_rupee_value_per_seed"]
            sc = tuned_sim["smithy_total_costs"]
            shares = tuned_sim["net_step_Shares_pct"]
            self.drop_econ_lbl.setText(
                f"Net Shares: Traps {shares['Step 1: Extra Ice Traps']:.1f}% • Rupees {shares['Step 2: Rupees (5r/20r/50r/200r)']:.1f}% • "
                f"Hearts {shares['Step 3: Recovery Hearts']:.1f}% • Magic {shares['Step 4: Magic Jars (Small/Large)']:.1f}% • "
                f"Ammo {shares['Step 5: Age-Appropriate Ammo']:.1f}% • Nothing {shares['Step 6: Remake: Nothing']:.2f}%\n"
                f"Expected Synthetic Rupees/Seed: {t_rup:,} r (Baseline: {b_rup:,} r)  |  "
                f"Goron Smithing Total All-Recipe Cost: Low {sc['low']:,} r • Normal {sc['normal']:,} r • High {sc['high']:,} r "
                f"({tuned_sim['smithy_coverage_ratio_normal']:.2f}× Normal coverage)"
            )

        def _copy_tuned_drop_code(self) -> None:
            snippet = generate_filler_drops_code_snippet(self._collect_drop_tuning())
            QApplication.clipboard().setText(snippet)
            self.progress_bar.setFormat("Copied ready-to-paste DetRandom.below(10000) 6-step code for filler_drops.py!")

        def _on_sphere_preset_selected(self) -> None:
            key = str(self.sph_preset_combo.currentData() or "baseline_default")
            _, cfg = SPHERE_PRESETS[key]
            self._updating_lab_controls = True
            try:
                self.sph_enable_chk.setChecked(cfg.enabled)
                self.sph_bias_spin.setValue(cfg.deep_bias_pct)
                for idx in range(self.sph_mode_combo.count()):
                    if self.sph_mode_combo.itemData(idx) == cfg.routing_mode:
                        self.sph_mode_combo.setCurrentIndex(idx)
                        break
                for idx in range(self.sph_witness_combo.count()):
                    if self.sph_witness_combo.itemData(idx) == cfg.witness_mode:
                        self.sph_witness_combo.setCurrentIndex(idx)
                        break
                self.sph_s0_cap_spin.setValue(cfg.sphere0_prog_cap)
                self.sph_bestk_spin.setValue(cfg.best_of_k)
                self.sph_target_spin.setValue(cfg.target_spheres)
            finally:
                self._updating_lab_controls = False
            self._update_pin_summary()

        def _on_sphere_controls_changed(self) -> None:
            if self._updating_lab_controls:
                return
            probe = SphereTuningConfig(
                enabled=True,
                deep_bias_pct=int(self.sph_bias_spin.value()),
                routing_mode=int(self.sph_mode_combo.currentData()),
                witness_mode=int(self.sph_witness_combo.currentData()),
                sphere0_prog_cap=int(self.sph_s0_cap_spin.value()),
                best_of_k=int(self.sph_bestk_spin.value()),
                target_spheres=int(self.sph_target_spin.value()),
            )
            if not probe.is_baseline() and not self.sph_enable_chk.isChecked():
                self._updating_lab_controls = True
                self.sph_enable_chk.setChecked(True)
                self._updating_lab_controls = False
            self._update_pin_summary()

        def _pin_sphere_baseline(self) -> None:
            hist = self._last_snapshot.get("sphere_histogram", {})
            if not hist:
                QMessageBox.information(self, "Pin Baseline", "Run at least one seed batch first so there is a sphere distribution curve to pin.")
                return
            self.sph_chart.set_baseline(hist, "Pinned Baseline")
            self.lab_sph_chart.set_baseline(hist, "Pinned Baseline")
            self.progress_bar.setFormat("Pinned current sphere distribution as amber ghost baseline overlay!")

        def _clear_sphere_baseline(self) -> None:
            self.sph_chart.set_baseline({}, "")
            self.lab_sph_chart.set_baseline({}, "")

        def _run_quick_sphere_probe(self) -> None:
            if self.coordinator.is_running:
                QMessageBox.information(self, "Run Active", "A chaos run is already in progress.")
                return
            old_seeds = self.seeds_spin.value()
            old_soak = self.soak_chk.isChecked()
            self.soak_chk.setChecked(False)
            self.seeds_spin.setValue(336)
            self._start_run()
            self.seeds_spin.setValue(old_seeds)
            self.soak_chk.setChecked(old_soak)

        # ---------------- Actions & Event Handlers ----------------

        def _browse_nup(self) -> None:
            path, _ = QFileDialog.getOpenFileName(
                self, "Select OoT Remake .nup Archive", str(self.coordinator.repo_root.parent), "NUP Archive (*.nup);;All Files (*)"
            )
            if path:
                self.nup_edit.setText(path)

        def _collect_pinned_options(self) -> dict[str, Any]:
            pins: dict[str, Any] = {}
            for name, (_, combo) in self._option_combos.items():
                val = combo.currentData()
                if val != "__FUZZ__":
                    pins[name] = val
            return pins

        def _update_pin_summary(self) -> None:
            pins = self._collect_pinned_options()
            of_val = self.open_forest_combo.currentData()
            parts = [f"{k}={v!r}" for k, v in list(pins.items())[:4]]
            if len(pins) > 4:
                parts.append(f"+{len(pins) - 4} more")
            if of_val != "fuzz":
                parts.insert(0, f"open_forest={of_val}")
            if hasattr(self, "drop_enable_chk") and self.drop_enable_chk.isChecked():
                parts.append("[6-Step Drop Lab ON]")
            if hasattr(self, "sph_enable_chk") and self.sph_enable_chk.isChecked():
                parts.append("[Sphere Lab ON]")
            if parts:
                self.pin_badge_lbl.setText("Active Overrides: " + ", ".join(parts))
            else:
                self.pin_badge_lbl.setText("Pinned Overrides: None (Full Dynamic Fuzz)")

        def _reset_all_pins(self) -> None:
            self.open_forest_combo.setCurrentIndex(0)
            for _, combo in self._option_combos.values():
                combo.setCurrentIndex(0)
            self._update_pin_summary()

        def _filter_option_table(self, query: str) -> None:
            q = query.strip().lower()
            for r in range(self.opt_table.rowCount()):
                match = not q or any(
                    q in (self.opt_table.item(r, col).text().lower() if self.opt_table.item(r, col) else "")
                    for col in (0, 1, 2, 3)
                )
                self.opt_table.setRowHidden(r, not match)

        def _hot_reload_logic(self) -> None:
            if self.coordinator.is_running:
                QMessageBox.warning(self, "Run Active", "Stop the active chaos run before hot-reloading repository modules.")
                return
            cnt = _reload_oot_rando_modules()
            self.progress_bar.setFormat(f"Hot-reloaded {cnt} oot_rando modules from disk — ready for next run.")

        def _start_run(self) -> None:
            if self.coordinator.is_running:
                return
            cfg = ChaosConfig(
                nup_path=self.nup_edit.text().strip(),
                target_seeds=int(self.seeds_spin.value()),
                continuous_soak=self.soak_chk.isChecked(),
                profile=str(self.profile_combo.currentData()),
                backend=str(self.backend_combo.currentData()),
                cpu_workers=int(self.workers_spin.value()),
                ram_budget_gb=int(self.ram_spin.value()),
                cuda_seeds_per_archetype=336 if int(self.seeds_spin.value()) >= 2000 else 168,
                verify_every_replay=self.replay_chk.isChecked(),
                base_seed=self.base_seed_edit.text().strip() or "chaos-2026",
                pinned_options=self._collect_pinned_options(),
                open_forest_pin=str(self.open_forest_combo.currentData()),
                drop_tuning=self._collect_drop_tuning(),
                sphere_tuning=self._collect_sphere_tuning(),
            )
            self.start_btn.setEnabled(False)
            self.pause_btn.setEnabled(True)
            self.pause_btn.setText("⏸ Pause")
            self.stop_btn.setEnabled(True)
            self.reload_btn.setEnabled(False)
            self.progress_bar.setValue(0)
            self.progress_bar.setFormat("Scanning .nup world & initializing workers / CUDA sm_120…")

            self.coordinator.start_run(
                cfg,
                on_progress=lambda snap: self.bridge.snapshot_ready.emit(snap),
                on_finished=lambda snap: self.bridge.run_finished.emit(snap),
            )

        def _toggle_pause(self) -> None:
            if not self.coordinator.is_running:
                return
            if self.coordinator.is_paused:
                self.coordinator.resume()
                self.pause_btn.setText("⏸ Pause")
            else:
                self.coordinator.pause()
                self.pause_btn.setText("▶ Resume")

        def _stop_run(self) -> None:
            self.coordinator.stop()
            self.progress_bar.setFormat("Stopping workers cleanly…")

        def _on_snapshot(self, snap: dict[str, Any]) -> None:
            self._last_snapshot = snap
            st = snap["stats"]
            cfg = snap["config"]
            done = st["completed_seeds"]
            target = max(1, st["target_seeds"])
            soak = cfg.get("continuous_soak", False)

            if soak:
                self.progress_bar.setRange(0, 0)
            else:
                self.progress_bar.setRange(0, 1000)
                pct_mille = min(1000, int(1000.0 * done / target))
                self.progress_bar.setValue(pct_mille)
                sps = max(0.1, st["seeds_per_sec"])
                eta_s = max(0.0, (target - done) / sps) if snap["running"] else 0.0
                status_word = "PAUSED" if snap["paused"] else ("RUNNING" if snap["running"] else "COMPLETE")
                self.progress_bar.setFormat(
                    f"{status_word} — {done:,} / {target:,} seeds ({100.0 * done / target:.1f}%) "
                    f"• {st['seeds_per_sec']:,.1f} seeds/s • Elapsed {st['elapsed_s']:.1f}s"
                    + (f" • ETA {eta_s:.1f}s" if snap["running"] and done < target else "")
                )

            parity = snap.get("cuda_parity_summary", "")
            self.parity_chip.setText(f"Parity: {parity[:48]}")

            pass_pct = (100.0 * st["passed_seeds"] / max(1, done)) if done else 100.0
            self.kpi_done.set_values(
                f"{done:,}",
                f"CPU: {st['cpu_exact_seeds']:,} | CUDA: {st['cuda_seeds']:,}",
            )
            self.kpi_speed.set_values(
                f"{st['seeds_per_sec']:,.1f} /s",
                f"Peak {st['peak_seeds_per_sec']:,.0f}/s | GPU {st['cuda_kernel_ms']:.0f} ms",
                "#5eead4",
            )
            self.kpi_pass.set_values(
                f"{st['passed_seeds']:,} ({pass_pct:.1f}%)",
                f"Retries: {st['multi_attempt_seeds']:,} | Max Att: {st['max_attempts_seen']}",
                "#34d399" if st["hard_failures"] == 0 else "#fbbf24",
            )
            self.kpi_bugs.set_values(
                f"{st['hard_failures']:,}",
                "Zero deadlocks/crashes" if st["hard_failures"] == 0 else "INSPECT BUGS TAB!",
                "#f8fafc" if st["hard_failures"] == 0 else "#f87171",
            )
            self.kpi_pre.set_values(
                f"{st['precheck_rejections']:,}",
                f"{len(snap.get('precheck_clusters', ())) } distinct clusters",
                "#fbbf24" if st["precheck_rejections"] > 0 else "#f8fafc",
            )
            self.kpi_spheres.set_values(
                f"{st['avg_spheres']:.1f}",
                f"P50={st.get('median_spheres', 0)} P90={st.get('p90_spheres', 0)} | {st['min_spheres']}..{st['max_spheres']}",
            )
            self.kpi_mem.set_values(
                f"{st['arena_mb']:.0f} MB",
                f"{st['archetypes_compiled']} archetypes | Sys Free {st['ram_available_gb']:.1f} GB",
            )

            self.tp_chart.set_points(snap.get("throughput_history", []))
            sph_h = snap.get("sphere_histogram", {})
            self.sph_chart.set_histogram(sph_h)
            self.lab_sph_chart.set_histogram(sph_h)
            self.cat_chart.set_buckets(snap.get("bucket_totals", {}))
            self._update_events_table(snap.get("recent_events", []))
            self._update_risk_table(snap.get("option_risk_top", []), snap.get("option_coverage_total_pairs", 0))

        def _on_run_finished(self, snap: dict[str, Any]) -> None:
            self._on_snapshot(snap)
            self.progress_bar.setRange(0, 1000)
            self.progress_bar.setValue(1000)
            self.start_btn.setEnabled(True)
            self.pause_btn.setEnabled(False)
            self.stop_btn.setEnabled(False)
            self.reload_btn.setEnabled(True)
            self._populate_inspector_table()
            self._refresh_export_preview()

        def _update_events_table(self, events: list[dict[str, Any]]) -> None:
            self.events_table.setRowCount(len(events))
            for i, ev in enumerate(events):
                self.events_table.setItem(i, 0, QTableWidgetItem(str(ev.get("seed_key", ""))))
                st_it = QTableWidgetItem(str(ev.get("status", "")))
                st_it.setForeground(
                    QColor("#fbbf24") if ev.get("status") == "precheck_overconstrained" else QColor("#f87171")
                )
                self.events_table.setItem(i, 1, st_it)
                self.events_table.setItem(i, 2, QTableWidgetItem(str(ev.get("origin", ""))))
                self.events_table.setItem(i, 3, QTableWidgetItem(str(ev.get("detail", ""))))

        def _update_risk_table(self, rows: list[dict[str, Any]], total_pairs: int) -> None:
            self.cov_summary_lbl.setText(
                f"Distinct (Option, Value) Pairs Exercised: {total_pairs:,} — Ranked by Solver Friction & Failure Rate"
            )
            self.risk_table.setRowCount(len(rows))
            for i, r in enumerate(rows):
                self.risk_table.setItem(i, 0, QTableWidgetItem(r["option"]))
                self.risk_table.setItem(i, 1, QTableWidgetItem(r["value"]))
                self.risk_table.setItem(i, 2, QTableWidgetItem(f"{r['tested']:,}"))
                hf_it = QTableWidgetItem(str(r["hard_fail"]))
                if r["hard_fail"] > 0:
                    hf_it.setForeground(QColor("#f87171"))
                self.risk_table.setItem(i, 3, hf_it)
                self.risk_table.setItem(i, 4, QTableWidgetItem(str(r["precheck"])))
                self.risk_table.setItem(
                    i, 5, QTableWidgetItem(f"{r['retry_pct']:.2f}% retries  |  {r['avg_spheres']:.1f} avg spheres")
                )

        def _populate_inspector_table(self) -> None:
            snap = self._last_snapshot
            mode = str(self.cluster_mode_combo.currentData())
            rows: list[tuple[str, str, str, str, str, dict[str, Any]]] = []

            if mode in ("all", "hard"):
                for cl in snap.get("hard_failure_clusters", ()):
                    s = cl["sample"]
                    rows.append((
                        "HARD BUG",
                        f"{cl['count']} seeds",
                        str(s.get("seed_key", "")),
                        str(s.get("origin", "")),
                        cl["signature"],
                        s,
                    ))
            if mode in ("all", "precheck"):
                for cl in snap.get("precheck_clusters", ()):
                    s = cl["sample"]
                    rows.append((
                        "PRECHECK",
                        f"{cl['count']} seeds",
                        str(s.get("seed_key", "")),
                        str(s.get("origin", "")),
                        cl["signature"],
                        s,
                    ))
            if mode in ("all", "outliers"):
                for o in snap.get("hardest_outliers", ()):
                    rows.append((
                        "OUTLIER",
                        f"att={o.get('attempts')} swp={o.get('swaps')} sph={o.get('spheres')}",
                        str(o.get("seed_key", "")),
                        str(o.get("origin", "")),
                        str(o.get("bottleneck_item") or o.get("subtag", "")),
                        o,
                    ))

            self._displayed_cluster_samples = [r[5] for r in rows]
            self.cluster_table.setRowCount(len(rows))
            for i, (cat, cnt_s, skey, orig, sig, _) in enumerate(rows):
                c_it = QTableWidgetItem(cat)
                if cat == "HARD BUG":
                    c_it.setForeground(QColor("#f87171"))
                elif cat == "PRECHECK":
                    c_it.setForeground(QColor("#fbbf24"))
                else:
                    c_it.setForeground(QColor("#38bdf8"))
                self.cluster_table.setItem(i, 0, c_it)
                self.cluster_table.setItem(i, 1, QTableWidgetItem(cnt_s))
                self.cluster_table.setItem(i, 2, QTableWidgetItem(skey))
                self.cluster_table.setItem(i, 3, QTableWidgetItem(orig))
                self.cluster_table.setItem(i, 4, QTableWidgetItem(sig))

        def _selected_sample(self) -> dict[str, Any] | None:
            idxs = self.cluster_table.selectionModel().selectedRows()
            if not idxs:
                return None
            row = idxs[0].row()
            if 0 <= row < len(self._displayed_cluster_samples):
                return self._displayed_cluster_samples[row]
            return None

        def _on_cluster_selected(self) -> None:
            sample = self._selected_sample()
            if not sample:
                return
            lines = [
                f"Seed Key    : {sample.get('seed_key')}",
                f"Status      : {sample.get('status', 'passed_outlier')}   (Origin: {sample.get('origin')})",
                f"Complexity  : attempts={sample.get('attempts', 1)}, swaps={sample.get('swaps', 0)}, spheres={sample.get('spheres', 0)}",
                "",
                "=== Minimal Option Diff from Defaults ===",
                json.dumps(sample.get("option_diff", {}), indent=2, sort_keys=True),
            ]
            if sample.get("error") or sample.get("violations"):
                lines.extend([
                    "",
                    "=== Error / Invariant Violations ===",
                    str(sample.get("error") or sample.get("violations")),
                ])
            if sample.get("traceback"):
                lines.extend(["", "=== Python Traceback ===", sample["traceback"]])
            lines.extend([
                "",
                "=== Deterministic 1-Line CLI Reproducer ===",
                format_repro_command(sample),
            ])
            self.forensic_detail.setPlainText("\n".join(lines))

        def _reverify_selected_seed(self) -> None:
            sample = self._selected_sample()
            if not sample:
                return
            from oot_rando.logic import rando_options
            nup_txt = self.nup_edit.text().strip()
            if cpu_worker._WORLD is None:
                cpu_worker.load_world_into_globals(Path(nup_txt) if nup_txt else None)
            diff = dict(sample.get("option_diff", {}))
            open_f = bool(diff.pop("open_forest", sample.get("open_forest", True)))
            opts = rando_options.defaults()
            opts.update(diff)
            if isinstance(opts.get("key_rings_list"), list):
                opts["key_rings_list"] = tuple(opts["key_rings_list"])
            res = cpu_worker.run_exact_seed_one({
                "seed_idx": 0,
                "seed_key": sample.get("seed_key", "manual-reverify"),
                "opts": opts,
                "open_forest": open_f,
                "verify_replay": True,
                "origin": "manual_exact_reverify",
            })
            self.forensic_detail.appendPlainText(
                "\n=== Live Exact Python Re-Verification Result ===\n"
                + json.dumps({k: v for k, v in res.items() if k != "opts"}, indent=2, default=str)
            )

        def _copy_selected_repro(self) -> None:
            sample = self._selected_sample()
            if sample:
                QApplication.clipboard().setText(format_repro_command(sample))

        # ---------------- Local Ollama Co-Pilot ----------------

        def _refresh_ollama_models(self) -> None:
            self.ollama_model_combo.clear()
            models = list_local_ollama_models()
            if not models:
                self.ollama_model_combo.addItem("No local Ollama models detected", "")
                return
            for m in models:
                sz = f" ({m['size_gb']} GB)" if m.get("size_gb") else ""
                self.ollama_model_combo.addItem(f"{m['name']}{sz}", m["name"])

        def _start_ollama_task(self, mode_tag: str, prompt: str) -> None:
            model = str(self.ollama_model_combo.currentData() or "")
            if not model:
                QMessageBox.information(self, "Local Ollama", "Select or refresh a local Ollama model first.")
                return
            self._ollama_abort = False
            self.btn_ai_diff.setEnabled(False)
            self.btn_ai_triage.setEnabled(False)
            self.btn_ai_adv.setEnabled(False)
            self.btn_ai_stop.setEnabled(True)
            self.ollama_output.setPlainText(f"[Local 127.0.0.1 Ollama • {model}] Generating…\n\n")
            think_on = self.ollama_think_chk.isChecked()

            def _worker() -> None:
                try:
                    full_txt = stream_local_ollama_generate(
                        model=model,
                        prompt=prompt,
                        think=think_on if "qwen3" in model.lower() else None,
                        on_chunk=lambda c: self.bridge.ollama_chunk.emit(c),
                        should_abort=lambda: self._ollama_abort,
                    )
                    self.bridge.ollama_done.emit(mode_tag, full_txt)
                except Exception as exc:
                    self.bridge.ollama_error.emit(str(exc))

            threading.Thread(target=_worker, daemon=True).start()

        def _run_ollama_git_diff_targeting(self) -> None:
            prompt = build_git_diff_targeting_prompt(self.coordinator.repo_root)
            self._start_ollama_task("git_diff", prompt)

        def _run_ollama_triage(self) -> None:
            md = generate_markdown_report(self._last_snapshot, self.coordinator.repo_root, focus_mode="bug_triage")
            prompt = (
                "Perform a concise, actionable local engineering triage on this OoT Remake chaos run report. "
                "Highlight: (1) whether any genuine bugs occurred vs expected capacity prechecks, "
                "(2) what the hardest outlier seeds and option friction ranking reveal, and "
                "(3) exact files/functions to inspect if anything looks risky.\n\n" + md[:22000]
            )
            self._start_ollama_task("triage", prompt)

        def _run_ollama_adversarial(self) -> None:
            md = generate_markdown_report(self._last_snapshot, self.coordinator.repo_root, focus_mode="fragility_audit")
            descs = [
                f"{d.name}: {list(d.supported_values[:8])}"
                for d in discover_option_descriptors()
                if d.kind not in ("items", "list") and len(d.supported_values) > 1
            ]
            prompt = (
                "Based on the option friction ranking, precheck clusters, and near-deadlock outliers below, "
                "design a nasty adversarial option-pin set (2 to 5 pinned options) to stress-test the tightest "
                "bottleneck in the next 10,000-seed wave. Explain why in 4 bullet points, then end with a JSON block:\n"
                '```json\n{"profile": "adversarial_bottlenecks", "open_forest": "fuzz", "pinned_options": {"option_name": "value"}}\n```\n\n'
                "Valid option names & values:\n" + "\n".join(descs) + "\n\nRun Summary:\n" + md[:14000]
            )
            self._start_ollama_task("adversarial", prompt)

        def _abort_ollama(self) -> None:
            self._ollama_abort = True

        def _on_ollama_chunk(self, chunk: str) -> None:
            cursor = self.ollama_output.textCursor()
            cursor.movePosition(cursor.MoveOperation.End)
            cursor.insertText(chunk)
            self.ollama_output.setTextCursor(cursor)

        def _on_ollama_done(self, mode_tag: str, full_txt: str) -> None:
            self.btn_ai_diff.setEnabled(True)
            self.btn_ai_triage.setEnabled(True)
            self.btn_ai_adv.setEnabled(True)
            self.btn_ai_stop.setEnabled(False)
            if mode_tag == "triage":
                self._local_ai_notes = full_txt
                self._refresh_export_preview()
            parsed = parse_suggested_pins_json(full_txt)
            if parsed and parsed.get("pinned_options"):
                self._last_suggested_pins = parsed
                self.btn_apply_ai_pins.setEnabled(True)

        def _on_ollama_error(self, err: str) -> None:
            self.btn_ai_diff.setEnabled(True)
            self.btn_ai_triage.setEnabled(True)
            self.btn_ai_adv.setEnabled(True)
            self.btn_ai_stop.setEnabled(False)
            self.ollama_output.appendPlainText(f"\n[Local Ollama Error]: {err}")

        def _apply_ai_suggested_pins(self) -> None:
            if not self._last_suggested_pins:
                return
            self._reset_all_pins()
            prof = self._last_suggested_pins.get("profile")
            for idx in range(self.profile_combo.count()):
                if self.profile_combo.itemData(idx) == prof:
                    self.profile_combo.setCurrentIndex(idx)
                    break
            of_val = str(self._last_suggested_pins.get("open_forest", "fuzz")).lower()
            for idx in range(self.open_forest_combo.count()):
                if self.open_forest_combo.itemData(idx) == of_val:
                    self.open_forest_combo.setCurrentIndex(idx)
                    break
            for k, v in self._last_suggested_pins.get("pinned_options", {}).items():
                pair = self._option_combos.get(k)
                if not pair:
                    continue
                _, combo = pair
                for idx in range(combo.count()):
                    if combo.itemData(idx) == v:
                        combo.setCurrentIndex(idx)
                        break
            self._update_pin_summary()
            self.tabs.setCurrentIndex(1)

        # ---------------- Gemini Carbon / Neon Export ----------------

        def _refresh_export_preview(self) -> None:
            focus = str(self.export_focus_combo.currentData() or "bug_triage")
            notes = self._local_ai_notes if self.include_local_ai_chk.isChecked() else ""
            md = generate_markdown_report(self._last_snapshot, self.coordinator.repo_root, focus_mode=focus, local_ai_notes=notes)
            self.export_preview.setPlainText(md)

        def _copy_markdown_export(self) -> None:
            self._refresh_export_preview()
            QApplication.clipboard().setText(self.export_preview.toPlainText())
            self.progress_bar.setFormat("Copied structured diagnostic Markdown to clipboard — ready for Gemini Carbon / Neon!")

        def _save_export_bundle(self) -> None:
            focus = str(self.export_focus_combo.currentData() or "bug_triage")
            notes = self._local_ai_notes if self.include_local_ai_chk.isChecked() else ""
            out_dir = self.coordinator.repo_root / "chaos_reports"
            md_p, js_p = save_report_bundle(out_dir, self._last_snapshot, self.coordinator.repo_root, focus_mode=focus, local_ai_notes=notes)
            self.progress_bar.setFormat(f"Saved report bundle: {md_p.name} + {js_p.name}")

        def closeEvent(self, event: Any) -> None:
            self._ollama_abort = True
            if self.coordinator.is_running:
                self.coordinator.stop()
                self.coordinator.wait(timeout=3.0)
            super().closeEvent(event)

    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName("oot_rando_chaos_studio")
    app.setApplicationDisplayName("OoTR Chaos Seed & Logic Studio")
    if hasattr(app, "setDesktopFileName"):
        app.setDesktopFileName("oot_rando_chaos_studio")
    win = ChaosStudioWindow()
    win.show()
    return app.exec()
