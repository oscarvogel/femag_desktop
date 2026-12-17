"""Dialogo de solo lectura de cambios de saldo en el legacy (#1065).

Muestra los documentos importados cuyo SALDO en femagfab cambio despues del
import. Es una alarma informativa: desde el corte, en el legacy no se paga, no
se cancela y no se emiten pagares. No modifica ningun dato de FEMAG.
"""

from __future__ import annotations

from datetime import date

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from app.services.supplier_document_import_service import LegacyDocumentChange
from app.ui.supplier_payment_dialog import format_money


def _date_text(value: date | None) -> str:
    return value.strftime("%d/%m/%Y") if value else ""


class SupplierLegacyChangesDialog(QDialog):
    """Lista informativa de cambios de saldo en el legacy despues del import."""

    HEADERS = (
        "Productor",
        "Tipo",
        "Número",
        "Fecha",
        "Saldo al importar",
        "Saldo actual en legacy",
        "Diferencia",
    )

    # Entra en una pantalla de 1366x768 y deja lugar al nombre del productor.
    DEFAULT_WIDTH = 1240
    DEFAULT_HEIGHT = 560
    # Ninguna columna baja de este ancho; si no entra todo, hay scroll horizontal.
    MIN_SECTION_WIDTH = 100

    def __init__(self, changes: list[LegacyDocumentChange], parent=None):
        super().__init__(parent)
        self.setObjectName("supplierLegacyChangesDialog")
        self.setWindowTitle("Cambios en el legacy después del import")
        self.resize(self.DEFAULT_WIDTH, self.DEFAULT_HEIGHT)
        self._changes = list(changes)

        layout = QVBoxLayout(self)
        intro = QLabel(
            "Estos documentos se importaron de femagfab con un saldo y ahora "
            "figuran con otro en el legacy. Desde el corte, en el legacy no se "
            "paga, no se cancela y no se emiten pagarés: la diferencia se "
            "corrige con Administración. Esta ventana es solo informativa y no "
            "modifica datos de FEMAG."
        )
        intro.setObjectName("supplierLegacyChangesIntro")
        intro.setWordWrap(True)
        layout.addWidget(intro)

        self.changes_table = QTableWidget(len(self._changes), len(self.HEADERS))
        self.changes_table.setObjectName("supplierLegacyChangesTable")
        self.changes_table.setHorizontalHeaderLabels(self.HEADERS)
        self.changes_table.setAlternatingRowColors(True)
        self.changes_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.changes_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.changes_table.verticalHeader().setVisible(False)
        self.changes_table.horizontalHeader().setStretchLastSection(False)
        self._populate()
        self._fit_columns()
        layout.addWidget(self.changes_table, 1)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.close_button = QPushButton("Cerrar")
        self.close_button.setObjectName("supplierLegacyChangesCloseButton")
        self.close_button.clicked.connect(self.accept)
        buttons.addWidget(self.close_button)
        layout.addLayout(buttons)

    def _populate(self) -> None:
        table = self.changes_table
        for row, change in enumerate(self._changes):
            producer = QTableWidgetItem(change.supplier_name)
            # Si el nombre no entra en la columna, se lee completo al pasar el mouse.
            producer.setToolTip(change.supplier_name)
            table.setItem(row, 0, producer)
            table.setItem(row, 1, QTableWidgetItem(change.kind_label))
            table.setItem(row, 2, QTableWidgetItem(change.code))
            table.setItem(row, 3, QTableWidgetItem(_date_text(change.issued_at)))
            for column, value in (
                (4, change.balance_at_import),
                (5, change.current_balance),
                (6, change.difference),
            ):
                item = QTableWidgetItem(format_money(value))
                item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                if change.detail:
                    item.setToolTip(change.detail)
                table.setItem(row, column, item)

    def _fit_columns(self) -> None:
        """Cada columna toma el ancho de su encabezado y contenido; Productor, el resto.

        Los anchos los calcula Qt al mostrar el dialogo, con la hoja de estilos
        de la aplicacion ya aplicada (encabezados en negrita y con padding).
        Calcularlos a mano en ``__init__`` medía con la fuente sin estilo y
        dejaba los encabezados cortados. Si no entra todo, aparece el scroll
        horizontal en lugar de recortar textos.
        """
        table = self.changes_table
        header = table.horizontalHeader()
        header.setMinimumSectionSize(self.MIN_SECTION_WIDTH)
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        for column in range(1, len(self.HEADERS)):
            header.setSectionResizeMode(column, QHeaderView.ResizeToContents)
        table.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
