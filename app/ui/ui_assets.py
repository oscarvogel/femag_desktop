"""Rutas de los assets de UI, para el repo y para el bundle de PyInstaller.

El QSS dibuja imágenes con ``url(...)`` y Qt resuelve esas rutas contra el
directorio de trabajo. En la app instalada eso no funciona: ``production_entrypoint``
hace ``chdir`` al directorio de runtime, así que una ruta relativa (``app/ui/assets/...``)
no encuentra el archivo y el control queda **sin dibujo** (las flechas del spinbox,
por ejemplo, se veían como un bloque vacío).

Acá la ruta se resuelve siempre en absoluto: en desarrollo, contra el repo; dentro
del bundle, contra ``sys._MEIPASS``.
"""

from __future__ import annotations

import sys
from pathlib import Path


UI_ASSETS_DIR = Path("app") / "ui" / "assets"


def ui_asset_path(name: str) -> Path:
    """Devuelve la ruta absoluta del asset pedido."""
    bundle_root = getattr(sys, "_MEIPASS", None)
    if bundle_root:
        return Path(bundle_root) / UI_ASSETS_DIR / name
    return Path(__file__).resolve().parent / "assets" / name


def ui_asset_url(name: str) -> str:
    """Devuelve la URL de stylesheet del asset, entre comillas.

    Las comillas importan: la app instalada vive en ``C:\\Program Files\\...`` y una
    URL sin comillas que tiene espacios no la parsea Qt.
    """
    return f'"{ui_asset_path(name).as_posix()}"'
