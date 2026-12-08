# Multi-size Triforce application icon and High-DPI / Wayland branding helpers.
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QPointF, QSize, Qt
from PySide6.QtGui import QColor, QGuiApplication, QIcon, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QApplication

from oot_rando.gui_qt.theme_qt import COLORS
from oot_rando.paths import resource

DESKTOP_APP_ID = "oot-randomizer"
APP_DISPLAY_NAME = "OoT Randomizer"
ICON_SIZES = (16, 24, 32, 48, 64, 128, 256, 512)


def icon_asset_path(filename: str = "triforce.png") -> Path:
    cand = resource("gui_qt", "icons", filename)
    if cand.is_file():
        return cand
    local = Path(__file__).resolve().parent / "icons" / filename
    return local


def _paint_fallback_pixmap(px: int) -> QPixmap:
    pm = QPixmap(px, px)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    pad = max(1.0, px * 0.06)
    rad = px * 0.21
    p.setPen(QPen(QColor(COLORS["hero_line"]), max(1.0, px * 0.03)))
    p.setBrush(QColor(COLORS["sidebar"]))
    p.drawRoundedRect(pad, pad, px - 2.0 * pad, px - 2.0 * pad, rad, rad)

    w = px * 0.66
    h = w * 0.8660254
    ox = (px - w) / 2.0
    oy = (px - h) / 2.0
    half = w / 2.0
    mid_y = oy + h / 2.0
    tris = (
        ((ox + half, oy), (ox + w * 0.25, mid_y), (ox + w * 0.75, mid_y)),
        ((ox + w * 0.25, mid_y), (ox, oy + h), (ox + half, oy + h)),
        ((ox + w * 0.75, mid_y), (ox + half, oy + h), (ox + w, oy + h)),
    )
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(COLORS["gold"]))
    for pts in tris:
        p.drawPolygon(QPolygonF([QPointF(x, y) for x, y in pts]))
    p.end()
    return pm


def build_triforce_qicon() -> QIcon:
    icon = QIcon()
    loaded_any = False
    for sz in ICON_SIZES:
        p = icon_asset_path(f"triforce_{sz}.png")
        if p.is_file():
            pm = QPixmap(str(p))
            if not pm.isNull():
                icon.addPixmap(pm)
                loaded_any = True
    if not loaded_any:
        master = icon_asset_path("triforce.png")
        if master.is_file():
            pm = QPixmap(str(master))
            if not pm.isNull():
                for sz in ICON_SIZES:
                    icon.addPixmap(
                        pm.scaled(
                            QSize(sz, sz),
                            Qt.AspectRatioMode.KeepAspectRatio,
                            Qt.TransformationMode.SmoothTransformation,
                        )
                    )
                loaded_any = True
    if not loaded_any:
        for sz in (16, 32, 48, 128, 256):
            icon.addPixmap(_paint_fallback_pixmap(sz))
    return icon


def configure_qt_highdpi_before_app() -> None:
    if QApplication.instance() is not None:
        return
    try:
        QApplication.setHighDpiScaleFactorRoundingPolicy(
            Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
        )
    except Exception:
        pass


def apply_qt_app_branding(app: Optional[QApplication] = None) -> QIcon:
    qapp = app or QApplication.instance()
    icon = build_triforce_qicon()
    if qapp is not None:
        qapp.setApplicationName(APP_DISPLAY_NAME)
        try:
            QGuiApplication.setApplicationDisplayName(APP_DISPLAY_NAME)
            QGuiApplication.setDesktopFileName(DESKTOP_APP_ID)
        except Exception:
            pass
        if not icon.isNull():
            qapp.setWindowIcon(icon)
    return icon
