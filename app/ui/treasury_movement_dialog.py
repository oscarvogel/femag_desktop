"""Dialogo de gasto o ingreso de tesoreria (#1042).

Registra un movimiento manual sobre una caja o un banco: el egreso de un gasto
o el ingreso de una cobranza. El origen del movimiento se limita a ``gasto``,
``ingreso`` y ``otro``: un pago a proveedor o una transferencia se registran
desde su circuito, no desde aca. Valida y muestra el error sin cerrarse.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation

from PyQt5.QtCore import QDate
from PyQt5.QtWidgets import (
    QComboBox,
    QDateEdit,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QVBoxLayout,
)

from app.models.treasury import CashAccount, CashMovement
from app.services.money import quantize_money
from app.services.treasury_service import TreasuryError
from app.ui.money import configure_money_input

#: Origenes que se pueden elegir desde este formulario. Un pago a proveedor o
#: una transferencia se registran desde su propio circuito.
SOURCE_LABELS = {
    CashMovement.SOURCE_EXPENSE: "Gasto",
    CashMovement.SOURCE_INCOME: "Ingreso",
    CashMovement.SOURCE_OTHER: "Otro",
}

DIRECTION_LABELS = {
    CashMovement.DIRECTION_IN: "Ingreso",
    CashMovement.DIRECTION_OUT: "Egreso",
}


class TreasuryMovementDialog(QDialog):
    """Formulario de un gasto o ingreso, con validacion en el mismo dialogo."""

    def __init__(
        self,
        *,
        accounts: list[CashAccount] | None = None,
        save_callback=None,
        parent=None,
    ):
        super().__init__(parent)
        self.accounts = [
            account for account in (accounts or []) if bool(account.active)
        ]
        self.save_callback = save_callback
        self.saved_movement = None

        self.setObjectName("treasuryMovementDialog")
        self.setWindowTitle("Gasto / Ingreso")
        self.resize(520, 440)
        self._build_ui()

    # ------------------------------------------------------------------ UI
    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        form = QFormLayout()
        layout.addLayout(form)

        self.account_combo = QComboBox()
        self.account_combo.setObjectName("treasuryMovementAccount")
        for account in self.accounts:
            self.account_combo.addItem(account.name, account.id)
        form.addRow("Cuenta:", self.account_combo)

        self.date_input = QDateEdit(QDate.currentDate())
        self.date_input.setObjectName("treasuryMovementDate")
        self.date_input.setDisplayFormat("dd/MM/yyyy")
        self.date_input.setCalendarPopup(True)
        form.addRow("Fecha:", self.date_input)

        self.direction_combo = QComboBox()
        self.direction_combo.setObjectName("treasuryMovementDirection")
        for direction, label in DIRECTION_LABELS.items():
            self.direction_combo.addItem(label, direction)
        form.addRow("Dirección:", self.direction_combo)

        self.source_combo = QComboBox()
        self.source_combo.setObjectName("treasuryMovementSource")
        for source, label in SOURCE_LABELS.items():
            self.source_combo.addItem(label, source)
        form.addRow("Origen:", self.source_combo)

        self.amount_input = configure_money_input(QDoubleSpinBox())
        self.amount_input.setObjectName("treasuryMovementAmount")
        form.addRow("Importe:", self.amount_input)

        self.concept_input = QLineEdit()
        self.concept_input.setObjectName("treasuryMovementConcept")
        self.concept_input.setMaxLength(120)
        self.concept_input.setPlaceholderText("Por ejemplo: Pago de luz")
        form.addRow("Concepto:", self.concept_input)

        self.detail_input = QPlainTextEdit()
        self.detail_input.setObjectName("treasuryMovementDetail")
        self.detail_input.setPlaceholderText("Detalle del movimiento (opcional)")
        self.detail_input.setFixedHeight(72)
        form.addRow("Detalle:", self.detail_input)

        self.error_label = QLabel()
        self.error_label.setObjectName("treasuryMovementError")
        self.error_label.setWordWrap(True)
        self.error_label.setStyleSheet("color:#b91c1c;")
        layout.addWidget(self.error_label)

        self.buttons = QDialogButtonBox(
            QDialogButtonBox.Ok | QDialogButtonBox.Cancel
        )
        self.buttons.button(QDialogButtonBox.Ok).setText("Registrar")
        self.buttons.button(QDialogButtonBox.Cancel).setText("Cancelar")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)

    # -------------------------------------------------------------- datos
    def _selected_account(self) -> CashAccount | None:
        account_id = self.account_combo.currentData()
        return next(
            (account for account in self.accounts if account.id == account_id),
            None,
        )

    def values(self) -> dict:
        """Los valores del formulario, ya validados y normalizados."""
        cuenta = self._selected_account()
        if cuenta is None:
            raise TreasuryError("Debe seleccionar una cuenta activa.")
        direccion = self.direction_combo.currentData()
        if direccion not in CashMovement.DIRECTIONS:
            raise TreasuryError("Seleccione si es un ingreso o un egreso.")
        origen = self.source_combo.currentData()
        if origen not in SOURCE_LABELS:
            raise TreasuryError(
                "El origen tiene que ser Gasto, Ingreso u Otro. Un pago a "
                "proveedor o una transferencia se registran desde su circuito."
            )
        try:
            importe = quantize_money(self.amount_input.value())
        except (InvalidOperation, TypeError, ValueError) as exc:
            raise TreasuryError("El importe no es válido.") from exc
        if not importe.is_finite() or importe <= 0:
            raise TreasuryError("El importe tiene que ser mayor a cero.")
        concepto = self.concept_input.text().strip()
        if not concepto:
            raise TreasuryError("Debe indicar el concepto.")
        return {
            "account": cuenta,
            "movement_date": self.date_input.date().toPyDate(),
            "direction": direccion,
            "source": origen,
            "amount": importe,
            "concept": concepto,
            "detail": self.detail_input.toPlainText().strip(),
        }

    # ------------------------------------------------------------ guardado
    def accept(self) -> None:
        try:
            values = self.values()
        except (TreasuryError, ValueError) as exc:
            self._show_error(str(exc))
            return
        if self.save_callback is not None:
            try:
                self.saved_movement = self.save_callback(values)
            except (TreasuryError, ValueError) as exc:
                self._show_error(str(exc))
                return
        super().accept()

    def _show_error(self, message: str) -> None:
        self.error_label.setText(message)
