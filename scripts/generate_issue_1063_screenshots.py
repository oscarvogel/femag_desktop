"""Genera la evidencia visual del issue #1063 (lista de precios en Cargar WhatsApp).

Usa solo datos ficticios en una base SQLite en memoria y captura la pantalla
completa en 1366x768 para verificar que la columna Lista y los botones entren.
"""

import argparse
import os
import sys
from datetime import date
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "windows" if os.name == "nt" else "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from peewee import SqliteDatabase
from PyQt5.QtGui import QImage
from PyQt5.QtWidgets import QApplication

from app.config.database import bind_database
from app.models import ALL_MODELS, SYNC_MODELS
from app.models.accounting import ClientAccountMovement
from app.models.masters import Client
from app.ui import theme as theme_module
from app.ui.whatsapp_contact_load_dialog import WhatsAppContactLoadDialog


DEFAULT_OUTPUT = Path("docs") / "screenshots" / "issue_1063_lista_precios"


def _capture(widget, target: Path) -> None:
    widget.repaint()
    QApplication.processEvents()
    image = widget.grab().toImage().convertToFormat(QImage.Format_RGB32)
    sampled = [
        image.pixelColor(x, y)
        for x in range(0, image.width(), 10)
        for y in range(0, image.height(), 10)
    ]
    black = sum(c.red() < 8 and c.green() < 8 and c.blue() < 8 for c in sampled)
    if black > len(sampled) // 5:
        raise RuntimeError(f"La captura contiene regiones negras anormales: {target}")
    if not image.save(str(target), "PNG"):
        raise RuntimeError(f"No se pudo guardar {target}")


def _movimiento(cliente, total: float, *, fecha: date, indice: int) -> None:
    ClientAccountMovement.create(
        client=cliente,
        movement_type=ClientAccountMovement.TYPE_MANUAL_DEBIT,
        description="Movimiento ficticio de captura 1063",
        source_ref=f"captura1063-{indice}",
        total_amount=total,
        movement_date=fecha,
    )


def generate(output_dir: Path) -> list[Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    database = SqliteDatabase(":memory:")
    bind_database(database)
    database.connect(reuse_if_open=True)
    database.create_tables([*ALL_MODELS, *SYNC_MODELS])
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(theme_module.stylesheet_for(theme_module.Theme.LIGHT))

    clientes = [
        ("Ferreteria Demo Norte", "30106390001", "011 15 53088679", 2, 150.35),
        ("Corralon Demo Sur", "30106390002", "", 1, 80.10),
        ("Distribuidora Demo Este", "30106390003", "011 4441-2835", 3, 0.0),
        ("Deposito Demo Oeste", "30106390004", "", 4, 215.50),
    ]
    for indice, (nombre, cuit, telefono, lista, saldo) in enumerate(clientes):
        cliente = Client.create(
            name=nombre,
            cuit=cuit,
            iva_condition="RI",
            phone=telefono,
            whatsapp_phone="",
            lista_precios=lista,
        )
        _movimiento(
            cliente,
            saldo or 10.0,
            fecha=date(2026, 12, 1 + indice),
            indice=indice,
        )

    dialogo = WhatsAppContactLoadDialog(current_user="captura1063")
    dialogo.setFixedSize(1366, 768)
    dialogo.show()
    app.processEvents()

    target = output_dir / "01_cargar_whatsapp_lista_1366x768.png"
    _capture(dialogo, target)

    dialogo.close()
    app.processEvents()
    database.close()
    return [target]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Genera evidencia visual del issue #1063"
    )
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args(argv)
    for path in generate(args.output_dir):
        print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
