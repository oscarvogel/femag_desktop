"""Dialogo de transferencia entre cuentas de tesoreria (#1042).

La transferencia mueve plata de una caja o banco a otro sin cambiar el total:
sale del origen y entra en el destino. El dialogo solo ofrece cuentas activas y
no deja elegir la misma en los dos extremos. Valida y muestra el error sin
cerrarse, para que el operador corrija el dato en el mismo formulario.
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

from app.models.treasury import CashAccount
from app.services.money import quantize_money
from app.services.treasury_service import TreasuryError
from app.ui.money import configure_money_input
from app.ui.supplier_payment_dialog import format_money


class TreasuryTransferDialog(QDialog):
    """Formulario de una transferencia, con validacion en el mismo dialogo."""

    def __init__(
        self,
        *,
        accounts: list[CashAccount] | None = None,
        balances: dict[int, Decimal] | None = None,
        save_callback=None,
        parent=None,
    ):
        super().__init__(parent)
        self.accounts = [
            account for account in (accounts or []) if bool(account.active)
        ]
        self.balances = dict(balances or {})
        self.save_callback = save_callback
        self.saved_transfer = None

        self.setObjectName("treasuryTransferDialog")
        self.setWindowTitle("Transferencia entre cuentas")
        self.resize(520, 420)
        self._build_ui()

    # ------------------------------------------------------------------ UI
    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        form = QFormLayout()
        layout.addLayout(form)

        self.from_combo = QComboBox()
        self.from_combo.setObjectName("treasuryTransferFrom")
        form.addRow("Origen:", self.from_combo)

        self.from_balance_label = QLabel()
        self.from_balance_label.setObjectName("treasuryTransferFromBalance")
        form.addRow("Saldo origen:", self.from_balance_label)

        self.to_combo = QComboBox()
        self.to_combo.setObjectName("treasuryTransferTo")
        form.addRow("Destino:", self.to_combo)

        self.to_balance_label = QLabel()
        self.to_balance_label.setObjectName("treasuryTransferToBalance")
        form.addRow("Saldo destino:", self.to_balance_label)

        for account in self.accounts:
            self.from_combo.addItem(account.name, account.id)
            self.to_combo.addItem(account.name, account.id)
        if self.to_combo.count() > 1:
            self.to_combo.setCurrentIndex(1)

        self.amount_input = configure_money_input(QDoubleSpinBox())
        self.amount_input.setObjectName("treasuryTransferAmount")
        form.addRow("Importe:", self.amount_input)

        self.date_input = QDateEdit(QDate.currentDate())
        self.date_input.setObjectName("treasuryTransferDate")
        self.date_input.setDisplayFormat("dd/MM/yyyy")
        self.date_input.setCalendarPopup(True)
        form.addRow("Fecha:", self.date_input)

        self.concept_input = QLineEdit()
        self.concept_input.setObjectName("treasuryTransferConcept")
        self.concept_input.setMaxLength(120)
        self.concept_input.setPlaceholderText("Por ejemplo: Depósito en banco")
        form.addRow("Concepto:", self.concept_input)

        self.detail_input = QPlainTextEdit()
        self.detail_input.setObjectName("treasuryTransferDetail")
        self.detail_input.setPlaceholderText("Detalle de la transferencia (opcional)")
        self.detail_input.setFixedHeight(72)
        form.addRow("Detalle:", self.detail_input)

        self.error_label = QLabel()
        self.error_label.setObjectName("treasuryTransferError")
        self.error_label.setWordWrap(True)
        self.error_label.setStyleSheet("color:#b91c1c;")
        layout.addWidget(self.error_label)

        self.buttons = QDialogButtonBox(
            QDialogButtonBox.Ok | QDialogButtonBox.Cancel
        )
        self.buttons.button(QDialogButtonBox.Ok).setText("Transferir")
        self.buttons.button(QDialogButtonBox.Cancel).setText("Cancelar")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)

        self.from_combo.currentIndexChanged.connect(self._update_balances)
        self.to_combo.currentIndexChanged.connect(self._update_balances)
        self._update_balances()

    def _update_balances(self, *_args) -> None:
        self.from_balance_label.setText(
            self._balance_text(self.from_combo.currentData())
        )
        self.to_balance_label.setText(
            self._balance_text(self.to_combo.currentData())
        )

    def _balance_text(self, account_id) -> str:
        balance = self.balances.get(account_id)
        if balance is None:
            return "—"
        return f"$ {format_money(balance)}"

    # -------------------------------------------------------------- datos
    def _selected_account(self, combo: QComboBox) -> CashAccount | None:
        account_id = combo.currentData()
        return next(
            (account for account in self.accounts if account.id == account_id),
            None,
        )

    def values(self) -> dict:
        """Los valores del formulario, ya validados y normalizados."""
        origen = self._selected_account(self.from_combo)
        destino = self._selected_account(self.to_combo)
        if origen is None or destino is None:
            raise TreasuryError(
                "Debe seleccionar la cuenta de origen y la de destino."
            )
        if origen.id == destino.id:
            raise TreasuryError(
                "La cuenta de origen y la de destino tienen que ser distintas."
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
            "from_account": origen,
            "to_account": destino,
            "amount": importe,
            "transfer_date": self.date_input.date().toPyDate(),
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
                self.saved_transfer = self.save_callback(values)
            except (TreasuryError, ValueError) as exc:
                self._show_error(str(exc))
                return
        super().accept()

    def _show_error(self, message: str) -> None:
        self.error_label.setText(message)
