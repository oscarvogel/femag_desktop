"""Dialogo para emitir un pagaré (anticipo) a un productor (#1004).

El operador elige el productor, la fecha, el importe y el concepto. El numero
lo propone el sistema (sigue la serie del legacy) y se puede corregir: si el
legacy emitió un pagaré despues de la ultima importacion, el operador tiene
que poder acomodar el numero a mano.

Debajo se ve **como va a salir impreso**: el importe en letras y la fecha en
letras, que son las dos cosas que el legacy escribe y que el operador tiene
que verificar contra el papel.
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

from app.models.suppliers import Supplier
from app.reports.promissory_note_pdf import fecha_en_letras
from app.services.spanish_amount_to_words import amount_to_words
from app.ui.combo_autocomplete import SearchableComboBox
from app.ui.money import configure_money_input


class SupplierPromissoryNoteDialog(QDialog):
    def __init__(
        self,
        suppliers: list[Supplier],
        *,
        suggested_number: str = "",
        selected_supplier_id: int | None = None,
        parent=None,
    ):
        super().__init__(parent)
        self.setObjectName("supplierPromissoryNoteDialog")
        self.setWindowTitle("Emitir pagaré")
        self.resize(560, 420)

        layout = QVBoxLayout(self)
        form = QFormLayout()
        form.setLabelAlignment(form.labelAlignment())
        layout.addLayout(form)

        self.supplier_combo = SearchableComboBox(placeholder="Buscar productor...")
        self.supplier_combo.setObjectName("supplierPromissoryNoteSupplierCombo")
        self.supplier_combo.setMinimumWidth(320)
        for supplier in suppliers:
            etiqueta = supplier.name
            if supplier.locality:
                etiqueta = f"{supplier.name} ({supplier.locality})"
            self.supplier_combo.addItem(etiqueta, supplier.id)
        if selected_supplier_id is not None:
            indice = self.supplier_combo.findData(selected_supplier_id)
            if indice >= 0:
                self.supplier_combo.setCurrentIndex(indice)
        form.addRow("Productor:", self.supplier_combo)

        self.number_input = QLineEdit(suggested_number)
        self.number_input.setObjectName("supplierPromissoryNoteNumber")
        self.number_input.setMaxLength(4)
        form.addRow("Número:", self.number_input)

        self.date_input = QDateEdit(QDate.currentDate())
        self.date_input.setObjectName("supplierPromissoryNoteDate")
        self.date_input.setDisplayFormat("dd/MM/yyyy")
        self.date_input.setCalendarPopup(True)
        form.addRow("Fecha de emisión:", self.date_input)

        self.amount_input = configure_money_input(QDoubleSpinBox())
        self.amount_input.setObjectName("supplierPromissoryNoteAmount")
        self.amount_input.setMinimum(0.01)
        self.amount_input.setValue(0.0)
        form.addRow("Importe:", self.amount_input)

        self.concept_input = QLineEdit()
        self.concept_input.setObjectName("supplierPromissoryNoteConcept")
        self.concept_input.setMaxLength(120)
        self.concept_input.setPlaceholderText("Por ejemplo: ANTICIPO")
        form.addRow("Concepto:", self.concept_input)

        self.preview_label = QLabel()
        self.preview_label.setObjectName("supplierPromissoryNotePreview")
        self.preview_label.setWordWrap(True)
        layout.addWidget(self.preview_label)

        self.hint_label = QLabel(
            "El pagaré se imprime con el texto legal del legacy "
            "(ART. 50 LEY 5965/63) para que lo firme el productor."
        )
        self.hint_label.setObjectName("supplierPromissoryNoteHint")
        self.hint_label.setWordWrap(True)
        layout.addWidget(self.hint_label)

        self.buttons = QDialogButtonBox(
            QDialogButtonBox.Ok | QDialogButtonBox.Cancel
        )
        self.buttons.button(QDialogButtonBox.Ok).setText("Emitir y imprimir")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)

        self.amount_input.valueChanged.connect(self._refresh_preview)
        self.date_input.dateChanged.connect(self._refresh_preview)
        self._refresh_preview()

    # ------------------------------------------------------------------
    def _refresh_preview(self, *_args) -> None:
        importe = Decimal(str(self.amount_input.value()))
        fecha = self.date_input.date().toPyDate()
        if importe <= 0:
            self.preview_label.setText("Importe en letras: —")
            return
        self.preview_label.setText(
            f"Importe en letras: {amount_to_words(importe)}.\n"
            f"Fecha en el pagaré: {fecha_en_letras(fecha)}."
        )

    # ------------------------------------------------------------------
    def values(self) -> dict:
        """Los datos del pagaré, ya validados."""
        supplier_id = self.supplier_combo.currentData()
        if supplier_id is None:
            raise ValueError("Elegí un productor de la lista.")
        numero = self.number_input.text().strip()
        if not numero.isdigit():
            raise ValueError("El número de pagaré tiene que ser numérico.")
        importe = Decimal(str(self.amount_input.value())).quantize(Decimal("0.01"))
        if importe <= 0:
            raise ValueError("El importe del pagaré tiene que ser mayor a cero.")
        return {
            "supplier_id": int(supplier_id),
            "issued_at": self.date_input.date().toPyDate(),
            "amount": importe,
            "concept": self.concept_input.text().strip(),
            "number": numero.zfill(4),
        }

    def selected_supplier(self) -> Supplier | None:
        supplier_id = self.supplier_combo.currentData()
        if supplier_id is None:
            return None
        return Supplier.get_or_none(Supplier.id == int(supplier_id))
