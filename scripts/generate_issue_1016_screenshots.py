"""Genera la evidencia visual del issue #1016 (UX del Plazo de pago).

Captura el dialogo Cliente con el QSS real, en tema claro y oscuro, y un
primer plano de la fila de plazo de pago para que se vea el glifo de las flechas
y que el texto no quede pegado al borde.
"""

import argparse
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "windows" if os.name == "nt" else "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from peewee import SqliteDatabase
from PyQt5.QtCore import QPoint, QRect, Qt
from PyQt5.QtGui import QColor, QImage, QPixmap
from PyQt5.QtWidgets import QApplication, QLabel, QSpinBox

from app.config.database import bind_database
from app.models import ALL_MODELS, SYNC_MODELS
from app.models.masters import Client
from app.ui import theme as theme_module
from app.ui.master_abm import ClientEntryDialog


DEFAULT_OUTPUT = Path("docs") / "screenshots" / "issue-1016-plazo-pago"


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


def _capture_zoom(widget, target: Path, rect, factor: int = 2) -> None:
    """Captura una region del widget y la amplia, para que se lea el detalle."""
    widget.repaint()
    QApplication.processEvents()
    canvas = QPixmap(widget.size())
    canvas.fill(QColor("white"))
    widget.render(canvas)
    recorte = canvas.copy(rect)
    ampliado = recorte.scaled(
        recorte.width() * factor,
        recorte.height() * factor,
        Qt.KeepAspectRatio,
        Qt.SmoothTransformation,
    )
    if not ampliado.save(str(target), "PNG"):
        raise RuntimeError(f"No se pudo guardar {target}")


def generate(output_dir: Path) -> list[Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    database = SqliteDatabase(":memory:")
    bind_database(database)
    database.connect(reuse_if_open=True)
    database.create_tables([*ALL_MODELS, *SYNC_MODELS])
    app = QApplication.instance() or QApplication([])

    cliente = Client.create(
        name="Distribuidora del Litoral",
        cuit="30111111220",
        iva_condition="RI",
        dias_plazo_pago=30,
    )

    targets: list[Path] = []
    for theme, sufijo in ((theme_module.Theme.LIGHT, "claro"), (theme_module.Theme.DARK, "oscuro")):
        app.setStyleSheet(theme_module.stylesheet_for(theme))
        dialog = ClientEntryDialog(current_user="captura1016", record_id=cliente.id)
        dialog.resize(520, 700)
        dialog.show()
        app.processEvents()

        target = output_dir / f"01_dialogo_cliente_{sufijo}.png"
        _capture(dialog, target)
        targets.append(target)

        # Primer plano de la fila de plazo de pago y de la de despachos: se ve
        # el glifo de las flechas y que el texto no queda pegado al borde.
        term = dialog.findChild(QSpinBox, "clientPaymentTermDaysInput")
        etiqueta = next(
            label
            for label in dialog.findChildren(QLabel)
            if label.text() == "Plazo de pago"
        )
        app.processEvents()
        inicio = etiqueta.mapTo(dialog, QPoint(0, 0))
        fin = term.mapTo(dialog, QPoint(term.width(), term.height()))
        rect = QRect(
            inicio.x() - 12,
            inicio.y() - 10,
            (fin.x() - inicio.x()) + 24,
            (fin.y() - inicio.y()) + 20,
        )
        target = output_dir / f"02_plazo_de_pago_{sufijo}.png"
        _capture_zoom(dialog, target, rect)
        targets.append(target)

        dialog.close()

    database.close()
    return targets


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Genera evidencia visual del issue #1016")
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args(argv)
    for path in generate(args.output_dir):
        print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
