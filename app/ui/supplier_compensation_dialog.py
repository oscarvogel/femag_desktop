"""Dialogo para compensar un pagaré contra un ticket (#1005).

El operador elige el pagaré que se consume y el ticket que lo cancela. El
importe viene por defecto como el menor de los dos pendientes, que es lo que
se compensa de una sola vez.

La pantalla muestra abajo lo que va a pasar: **el neto del productor no
cambia**. Lo que baja es el pendiente de los dos documentos.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from PyQt5.QtCore import QDate
from PyQt5.QtWidgets import (
    QDateEdit,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QVBoxLayout,
)

from app.models.suppliers import SupplierDocument
from app.ui.combo_autocomplete import SearchableComboBox
from app.ui.money import configure_money_input
from app.ui.supplier_payment_dialog import format_money


class SupplierCompensationDialog(QDialog):
    def __init__(self, supplier_name: str, notes: list, tickets: list, parent=None):
        """``notes`` y ``tickets`` son las filas de documento del productor.

        Cada fila tiene ``document_id``, ``code`` y ``pending``.
        """
        super().__init__(parent)
        self.setObjectName("supplierCompensationDialog")
        self.setWindowTitle("Compensar pagaré contra ticket")
        self.resize(560, 380)
        self._notes = list(notes)
        self._tickets = list(tickets)

        layout = QVBoxLayout(self)
        form = QFormLayout()
        layout.addLayout(form)

        self.note_combo = SearchableComboBox(placeholder="Buscar pagaré...")
        self.note_combo.setObjectName("supplierCompensationNoteCombo")
        self.note_combo.setMinimumWidth(320)
        for row in notes:
            self.note_combo.addItem(
                f"{row.code} - pendiente $ {format_money(row.pending)}",
                row.document_id,
            )
        form.addRow("Pagaré:", self.note_combo)

        self.ticket_combo = SearchableComboBox(placeholder="Buscar ticket...")
        self.ticket_combo.setObjectName("supplierCompensationTicketCombo")
        self.ticket_combo.setMinimumWidth(320)
        for row in tickets:
            self.ticket_combo.addItem(
                f"{row.code} - pendiente $ {format_money(row.pending)}",
                row.document_id,
            )
        form.addRow("Ticket:", self.ticket_combo)

        self.amount_input = configure_money_input(QDoubleSpinBox())
        self.amount_input.setObjectName("supplierCompensationAmount")
        self.amount_input.setMinimum(0.01)
        self.amount_input.setValue(0.0)
        form.addRow("Importe a compensar:", self.amount_input)

        self.date_input = QDateEdit(QDate.currentDate())
        self.date_input.setObjectName("supplierCompensationDate")
        self.date_input.setDisplayFormat("dd/MM/yyyy")
        self.date_input.setCalendarPopup(True)
        form.addRow("Fecha:", self.date_input)

        self.observations_input = QLineEdit()
        self.observations_input.setObjectName("supplierCompensationObservations")
        self.observations_input.setMaxLength(200)
        self.observations_input.setPlaceholderText("Por ejemplo: anticipo del 01/12")
        form.addRow("Observación:", self.observations_input)

        self.preview_label = QLabel()
        self.preview_label.setObjectName("supplierCompensationPreview")
        self.preview_label.setWordWrap(True)
        layout.addWidget(self.preview_label)

        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.buttons.button(QDialogButtonBox.Ok).setText("Compensar")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)

        self.note_combo.currentIndexChanged.connect(self._update_default_amount)
        self.ticket_combo.currentIndexChanged.connect(self._update_default_amount)
        self._update_default_amount()

    # ------------------------------------------------------------------
    @staticmethod
    def _selected_row(combo: SearchableComboBox, rows: list):
        document_id = combo.currentData()
        if document_id is None:
            return None
        return next((row for row in rows if row.document_id == document_id), None)

    def _update_default_amount(self, *_args) -> None:
        note = self._selected_row(self.note_combo, self._notes)
        ticket = self._selected_row(self.ticket_combo, self._tickets)
        if note is None or ticket is None:
            self.amount_input.setValue(0.0)
            self.preview_label.setText("Elegí el pagaré y el ticket a compensar.")
            return
        importe = min(note.pending, ticket.pending)
        self.amount_input.setValue(float(importe))
        self.preview_label.setText(
            f"El pagaré {note.code} queda con un pendiente de $ "
            f"{format_money(note.pending - importe)} y el ticket {ticket.code} "
            f"con $ {format_money(ticket.pending - importe)}.\n"
            "El neto del productor no cambia: lo que baja es el pendiente de "
            "los dos documentos."
        )

    # ------------------------------------------------------------------
    def values(self) -> dict:
        """Los datos de la compensacion, ya validados."""
        note = self._selected_row(self.note_combo, self._notes)
        ticket = self._selected_row(self.ticket_combo, self._tickets)
        if note is None:
            raise ValueError("Elegí el pagaré a compensar.")
        if ticket is None:
            raise ValueError("Elegí el ticket que compensa.")
        importe = Decimal(str(self.amount_input.value())).quantize(Decimal("0.01"))
        if importe <= 0:
            raise ValueError("El importe de la compensación tiene que ser mayor a cero.")
        if importe > note.pending:
            raise ValueError(
                f"El pagaré {note.code} tiene un pendiente de "
                f"$ {format_money(note.pending)}: no se puede compensar más."
            )
        if importe > ticket.pending:
            raise ValueError(
                f"El ticket {ticket.code} tiene un pendiente de "
                f"$ {format_money(ticket.pending)}: no se puede compensar más."
            )
        return {
            "note_id": int(note.document_id),
            "ticket_id": int(ticket.document_id),
            "amount": importe,
            "compensation_date": self.date_input.date().toPyDate(),
            "observations": self.observations_input.text().strip(),
        }

    def selected_documents(self) -> tuple[SupplierDocument | None, SupplierDocument | None]:
        note = self._selected_row(self.note_combo, self._notes)
        ticket = self._selected_row(self.ticket_combo, self._tickets)
        pagaré = (
            SupplierDocument.get_or_none(SupplierDocument.id == note.document_id)
            if note
            else None
        )
        ticket_doc = (
            SupplierDocument.get_or_none(SupplierDocument.id == ticket.document_id)
            if ticket
            else None
        )
        return pagaré, ticket_doc
