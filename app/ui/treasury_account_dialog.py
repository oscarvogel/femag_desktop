"""Dialogo de alta y edicion de una cuenta de tesoreria (#1042).

La cuenta es una caja o un banco: nombre, tipo, saldo de apertura, fecha de
apertura, estado y notas. La moneda de esta etapa es ARS, asi que se muestra
fija. El dialogo valida y muestra el error sin cerrarse, para que el operador
corrija el dato en el mismo formulario.

Si la cuenta ya existe y tiene movimientos, cambiar la apertura altera el
saldo historico: antes de guardar se pide confirmacion. Lo mismo pasa al
desactivar una cuenta que todavia tiene saldo.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation

from PyQt5.QtCore import QDate
from PyQt5.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDateEdit,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QVBoxLayout,
)

from app.models.treasury import CashAccount
from app.services.money import quantize_money
from app.services.treasury_service import TreasuryError
from app.ui.money import MONEY_MAX, configure_money_input

KIND_LABELS = {
    CashAccount.KIND_CASH: "Caja",
    CashAccount.KIND_BANK: "Banco",
}


class TreasuryAccountDialog(QDialog):
    """Formulario de una cuenta, con validacion en el mismo dialogo."""

    def __init__(
        self,
        *,
        account: CashAccount | None = None,
        save_callback=None,
        current_balance: Decimal | None = None,
        has_movements: bool = False,
        parent=None,
    ):
        super().__init__(parent)
        self.account = account
        self.save_callback = save_callback
        self.current_balance = current_balance
        self.has_movements = bool(has_movements)
        self.saved_account: CashAccount | None = None

        self.setObjectName("treasuryAccountDialog")
        self.setWindowTitle(
            "Editar cuenta" if account is not None else "Nueva cuenta"
        )
        self.resize(520, 470)
        self._build_ui()
        if account is not None:
            self._load_account(account)

    # ------------------------------------------------------------------ UI
    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        form = QFormLayout()
        layout.addLayout(form)

        self.name_input = QLineEdit()
        self.name_input.setObjectName("treasuryAccountName")
        self.name_input.setMaxLength(60)
        self.name_input.setPlaceholderText("Por ejemplo: Caja 1 o Banco Galicia")
        form.addRow("Nombre:", self.name_input)

        self.kind_combo = QComboBox()
        self.kind_combo.setObjectName("treasuryAccountKind")
        for kind, label in KIND_LABELS.items():
            self.kind_combo.addItem(label, kind)
        form.addRow("Tipo:", self.kind_combo)

        self.currency_input = QLineEdit("ARS")
        self.currency_input.setObjectName("treasuryAccountCurrency")
        self.currency_input.setReadOnly(True)
        self.currency_input.setEnabled(False)
        form.addRow("Moneda:", self.currency_input)

        self.opening_balance_input = configure_money_input(
            QDoubleSpinBox(), minimum=-MONEY_MAX
        )
        self.opening_balance_input.setObjectName("treasuryAccountOpeningBalance")
        form.addRow("Saldo de apertura:", self.opening_balance_input)

        self.opening_date_input = QDateEdit(QDate.currentDate())
        self.opening_date_input.setObjectName("treasuryAccountOpeningDate")
        self.opening_date_input.setDisplayFormat("dd/MM/yyyy")
        self.opening_date_input.setCalendarPopup(True)
        form.addRow("Fecha de apertura:", self.opening_date_input)

        self.active_check = QCheckBox("Activa")
        self.active_check.setObjectName("treasuryAccountActive")
        self.active_check.setChecked(True)
        form.addRow("Estado:", self.active_check)

        if self.current_balance is not None:
            self.current_balance_label = QLabel()
            self.current_balance_label.setObjectName("treasuryAccountCurrentBalance")
            self.current_balance_label.setText(
                f"$ {format_money(self.current_balance)}"
            )
            form.addRow("Saldo actual:", self.current_balance_label)

        self.notes_input = QPlainTextEdit()
        self.notes_input.setObjectName("treasuryAccountNotes")
        self.notes_input.setPlaceholderText("Observaciones de la cuenta (opcional)")
        self.notes_input.setFixedHeight(72)
        form.addRow("Notas:", self.notes_input)

        self.error_label = QLabel()
        self.error_label.setObjectName("treasuryAccountError")
        self.error_label.setWordWrap(True)
        self.error_label.setStyleSheet("color:#b91c1c;")
        layout.addWidget(self.error_label)

        self.buttons = QDialogButtonBox(
            QDialogButtonBox.Ok | QDialogButtonBox.Cancel
        )
        self.buttons.button(QDialogButtonBox.Ok).setText(
            "Guardar cambios" if self.account is not None else "Crear cuenta"
        )
        self.buttons.button(QDialogButtonBox.Cancel).setText("Cancelar")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)

    def _load_account(self, account: CashAccount) -> None:
        self.name_input.setText(account.name)
        index = self.kind_combo.findData(account.kind)
        self.kind_combo.setCurrentIndex(max(index, 0))
        self.opening_balance_input.setValue(float(account.opening_balance or 0))
        self.opening_date_input.setDate(
            QDate(account.opening_date.year, account.opening_date.month, account.opening_date.day)
        )
        self.active_check.setChecked(bool(account.active))
        self.notes_input.setPlainText(account.notes or "")

    # -------------------------------------------------------------- datos
    def values(self) -> dict:
        """Los valores del formulario, ya validados y normalizados."""
        nombre = self.name_input.text().strip()
        if not nombre:
            raise TreasuryError("Ingrese el nombre de la cuenta.")
        if len(nombre) > 60:
            raise TreasuryError(
                "El nombre de la cuenta no puede superar los 60 caracteres."
            )
        kind = self.kind_combo.currentData()
        if kind not in CashAccount.KINDS:
            raise TreasuryError("Seleccione el tipo de cuenta (caja o banco).")
        try:
            saldo = quantize_money(self.opening_balance_input.value())
        except (InvalidOperation, TypeError, ValueError) as exc:
            raise TreasuryError("El saldo de apertura no es valido.") from exc
        if not saldo.is_finite():
            raise TreasuryError("El saldo de apertura no es valido.")
        fecha = self._opening_date()
        return {
            "name": nombre,
            "kind": kind,
            "opening_balance": saldo,
            "opening_date": fecha,
            "active": self.active_check.isChecked(),
            "notes": self.notes_input.toPlainText().strip(),
        }

    def _opening_date(self) -> date:
        return self.opening_date_input.date().toPyDate()

    # ------------------------------------------------------------ guardado
    def accept(self) -> None:
        try:
            values = self.values()
        except (TreasuryError, ValueError) as exc:
            self._show_error(str(exc))
            return
        if not self._confirm_changes(values):
            return
        if self.save_callback is not None:
            try:
                self.saved_account = self.save_callback(values)
            except (TreasuryError, ValueError) as exc:
                self._show_error(str(exc))
                return
        super().accept()

    def _confirm_changes(self, values: dict) -> bool:
        """Advierte antes de romper el historico o desactivar con saldo."""
        if self.account is None:
            return True

        cambio_apertura = (
            quantize_money(values["opening_balance"])
            != quantize_money(self.account.opening_balance)
            or values["opening_date"] != self.account.opening_date
        )
        if cambio_apertura and self.has_movements:
            answer = QMessageBox.question(
                self,
                "Cambiar la apertura",
                "La cuenta ya tiene movimientos.\n\n"
                "Cambiar el saldo o la fecha de apertura modifica el saldo "
                "historico que se muestra en el libro.\n\n"
                "¿Confirma el cambio?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if answer != QMessageBox.Yes:
                return False

        desactivar = bool(self.account.active) and not values["active"]
        saldo_actual = (
            quantize_money(self.current_balance)
            if self.current_balance is not None
            else Decimal("0.00")
        )
        if desactivar and saldo_actual != Decimal("0.00"):
            answer = QMessageBox.question(
                self,
                "Desactivar una cuenta con saldo",
                "La cuenta tiene un saldo actual de "
                f"$ {format_money(saldo_actual)}.\n\n"
                "Si la desactiva no se podran registrar movimientos nuevos. "
                "El saldo y los movimientos quedan guardados.\n\n"
                "¿Confirma la desactivacion?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if answer != QMessageBox.Yes:
                return False
        return True

    def _show_error(self, message: str) -> None:
        self.error_label.setText(message)


def format_money(value) -> str:
    """Formatea un importe con separador de miles y coma decimal."""
    text = f"{Decimal(str(value)):,.2f}"
    return text.replace(",", "_").replace(".", ",").replace("_", ".")
