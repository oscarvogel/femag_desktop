"""Dialogo de cambios de saldo detectados en el legacy (#1065).

Muestra los documentos importados cuyo SALDO en femagfab cambio despues del
import: los que se ajustaron automaticamente con un movimiento de libro y los
que quedaron en conflicto para revision con Administracion. Es solo de
lectura: no modifica ningun dato de FEMAG.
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
        "Saldo anterior en FEMAG",
        "Saldo actual en legacy",
        "Diferencia",
        "Estado",
    )

    # Entra en una pantalla de 1366x768 y deja lugar al nombre del productor.
    DEFAULT_WIDTH = 1240
    DEFAULT_HEIGHT = 560
    # Ninguna columna baja de este ancho; si no entra todo, hay scroll horizontal.
    MIN_SECTION_WIDTH = 100

    def __init__(self, changes: list[LegacyDocumentChange], parent=None):
        super().__init__(parent)
        self.setObjectName("supplierLegacyChangesDialog")
        self.setWindowTitle("Cambios de saldo en el legacy")
        self.resize(self.DEFAULT_WIDTH, self.DEFAULT_HEIGHT)
        self._changes = list(changes)

        layout = QVBoxLayout(self)
        intro = QLabel(
            "Estos documentos se importaron de femagfab con un saldo y ahora "
            "figuran con otro en el legacy. Los ajustes se aplicaron "
            "automáticamente con un movimiento de libro por la diferencia. "
            "Los conflictos no se tocaron y se revisan con Administración. "
            "Esta ventana es solo informativa y no modifica datos de FEMAG."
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
                (4, change.previous_balance),
                (5, change.current_balance),
                (6, change.difference),
            ):
                item = QTableWidgetItem(format_money(value))
                item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                if change.detail:
                    item.setToolTip(change.detail)
                table.setItem(row, column, item)
            status_item = QTableWidgetItem(change.status_label)
            if change.detail:
                status_item.setToolTip(change.detail)
            table.setItem(row, 7, status_item)

    def _fit_columns(self) -> None:
        """Cada columna toma el ancho de su encabezado y contenido.

        Los anchos los calcula Qt al mostrar el dialogo, con la hoja de estilos
        de la aplicacion ya aplicada (encabezados en negrita y con padding).
        Productor queda con un ancho fijo suficiente para su encabezado y su
        contenido; el nombre completo siempre queda en el tooltip. El resto se
        ajusta a su encabezado y contenido, y si no entra todo aparece el
        scroll horizontal en lugar de recortar textos.
        """
        table = self.changes_table
        header = table.horizontalHeader()
        header.setMinimumSectionSize(self.MIN_SECTION_WIDTH)
        header.setSectionResizeMode(0, QHeaderView.Interactive)
        producer_width = max(
            220,
            header.fontMetrics().horizontalAdvance(self.HEADERS[0]) + 32,
        )
        table.setColumnWidth(0, producer_width)
        for column in range(1, len(self.HEADERS)):
            header.setSectionResizeMode(column, QHeaderView.ResizeToContents)
        table.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._fit_columns()
