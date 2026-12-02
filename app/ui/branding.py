from __future__ import annotations

from pathlib import Path

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QIcon, QPixmap

from app.ui.ui_assets import ui_asset_path


BRANDING_DIR = Path("app") / "ui" / "assets" / "branding"


def branding_asset_path(name: str) -> Path:
    return ui_asset_path(f"branding/{name}")


def load_brand_pixmap(name: str, *, width: int, height: int) -> QPixmap:
    pixmap = QPixmap(str(branding_asset_path(name)))
    if pixmap.isNull():
        return pixmap
    return pixmap.scaled(width, height, Qt.KeepAspectRatio, Qt.SmoothTransformation)


def femag_icon() -> QIcon:
    return QIcon(str(branding_asset_path("femag.ico")))
