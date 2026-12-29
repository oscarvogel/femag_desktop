"""Dialogo para registrar un pago a un productor (#941).

El pago se arma desde las imputaciones: el operador dice cuanto le paga de cada
ticket pendiente y el importe del pago es la suma. Asi no hay forma de cargar
un pago que no coincida con lo imputado, y cada imputacion tiene como tope el
pendiente del ticket: ninguna puede dejarlo en negativo.
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

from PyQt5.QtCore import QDate, Qt
from PyQt5.QtWidgets import (
    QComboBox,
    QDateEdit,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from app.models.suppliers import SupplierPayment
from app.models.treasury import CashAccount
from app.services.supplier_position_service import SupplierDocumentRow
from app.ui.grid_row_height import fit_row_heights

METHOD_LABELS = {
    SupplierPayment.METHOD_TRANSFER: "Transferencia",
    SupplierPayment.METHOD_CASH: "Efectivo",
    SupplierPayment.METHOD_CHECK: "Cheque",
    SupplierPayment.METHOD_OTHER: "Otros",
}

#: Tipo de cuenta que admite cada medio de pago. ``otros`` admite todas.
ACCOUNT_KINDS_BY_METHOD = {
    SupplierPayment.METHOD_CASH: (CashAccount.KIND_CASH,),
    SupplierPayment.METHOD_TRANSFER: (CashAccount.KIND_BANK,),
    SupplierPayment.METHOD_CHECK: (CashAccount.KIND_BANK,),
    SupplierPayment.METHOD_OTHER: (CashAccount.KIND_CASH, CashAccount.KIND_BANK),
}


def format_money(value) -> str:
    text = f"{Decimal(str(value)):,.2f}"
    return text.replace(",", "_").replace(".", ",").replace("_", ".")


class SupplierPaymentDialog(QDialog):
    HEADERS = ("Ticket", "Fecha", "Pendiente", "Imputar", "Retención", "Motivo")

    def __init__(
        self,
        supplier_name: str,
        tickets: list[SupplierDocumentRow],
        parent=None,
        accounts: list[CashAccount] | None = None,
        balances: dict[int, Decimal] | None = None,
    ):
        super().__init__(parent)
        self.setObjectName("supplierPaymentDialog")
        self.setWindowTitle(f"Registrar pago - {supplier_name}")
        self.resize(880, 560)
        self.tickets = [ticket for ticket in tickets if ticket.pending > 0]
        # ``None`` significa que el llamador no cableó cuentas: se mantiene el
        # comportamiento anterior. Una lista vacía es "no hay cuentas".
        self.accounts = list(accounts) if accounts is not None else None
        self.balances = dict(balances or {})
        # Una clave por dialogo: si el guardado se dispara dos veces, el libro
        # devuelve el mismo pago en vez de registrar otro.
        self.idempotency_key = uuid.uuid4().hex
        self._spins: list[QDoubleSpinBox] = []
        self._discount_spins: list[QDoubleSpinBox] = []
        self._reason_edits: list[QLineEdit] = []
        self._build_ui(supplier_name)
        self._reload_accounts()
        self._update_total()

    def _build_ui(self, supplier_name: str) -> None:
        root = QVBoxLayout(self)
        title = QLabel(f"Pago a {supplier_name}")
        title.setStyleSheet("font-size:18px;font-weight:700;")
        root.addWidget(title)
        hint = QLabel(
            "Indique cuánto se paga de cada ticket. El importe del pago es la suma de lo imputado."
        )
        hint.setStyleSheet("color:#64748b;")
        hint.setWordWrap(True)
        root.addWidget(hint)

        retention_hint = QLabel(
            "Retención: la parte de la deuda que la empresa no paga y no sale de "
            "la caja (el legacy lo llama «Descuento aplicado»). Se descuenta del "
            "pendiente del ticket, pero no es parte del pago."
        )
        retention_hint.setObjectName("supplierPaymentRetentionHint")
        retention_hint.setStyleSheet("color:#64748b;")
        retention_hint.setWordWrap(True)
        root.addWidget(retention_hint)

        form = QFormLayout()
        self.date_edit = QDateEdit(calendarPopup=True)
        self.date_edit.setDisplayFormat("dd/MM/yyyy")
        self.date_edit.setDate(QDate.currentDate())
        self.method_combo = QComboBox()
        for code, label in METHOD_LABELS.items():
            self.method_combo.addItem(label, code)
        self.cash_account_combo = QComboBox()
        self.cash_account_combo.setObjectName("supplierPaymentCashAccount")
        self.account_notice = QLabel()
        self.account_notice.setObjectName("supplierPaymentAccountNotice")
        self.account_notice.setStyleSheet("color:#b45309;")
        self.account_notice.setWordWrap(True)
        self.reference_edit = QLineEdit()
        self.reference_edit.setPlaceholderText("N° de transferencia, cheque, etc.")
        self.reference_edit.setMaxLength(120)
        self.observations_edit = QPlainTextEdit()
        self.observations_edit.setFixedHeight(56)
        form.addRow("Fecha", self.date_edit)
        form.addRow("Medio", self.method_combo)
        form.addRow("Cuenta", self.cash_account_combo)
        form.addRow("Referencia", self.reference_edit)
        form.addRow("Observación", self.observations_edit)
        root.addLayout(form)
        root.addWidget(self.account_notice)
        self.method_combo.currentIndexChanged.connect(self._on_method_changed)

        self.table = QTableWidget(len(self.tickets), len(self.HEADERS))
        self.table.setObjectName("supplierPaymentAllocations")
        self.table.setHorizontalHeaderLabels(self.HEADERS)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.horizontalHeader().setStretchLastSection(True)
        for row, ticket in enumerate(self.tickets):
            self.table.setItem(row, 0, QTableWidgetItem(ticket.code))
            fecha = ticket.issued_at.strftime("%d/%m/%Y") if ticket.issued_at else ""
            self.table.setItem(row, 1, QTableWidgetItem(fecha))
            pending = QTableWidgetItem(format_money(ticket.pending))
            pending.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            self.table.setItem(row, 2, pending)
            spin = QDoubleSpinBox()
            spin.setDecimals(2)
            spin.setRange(0, float(ticket.pending))
            spin.setGroupSeparatorShown(True)
            spin.setAlignment(Qt.AlignRight)
            spin.valueChanged.connect(self._update_total)
            self.table.setCellWidget(row, 3, spin)
            self._spins.append(spin)

            # Retencion: el tope es lo que queda del pendiente despues de la
            # imputacion de la misma fila (#1006).
            discount_spin = QDoubleSpinBox()
            discount_spin.setObjectName(f"supplierPaymentRetention_{row}")
            discount_spin.setDecimals(2)
            discount_spin.setRange(0, float(ticket.pending))
            discount_spin.setGroupSeparatorShown(True)
            discount_spin.setAlignment(Qt.AlignRight)
            discount_spin.setToolTip(
                "La deuda del ticket que no se paga. No sale plata de la caja."
            )
            discount_spin.valueChanged.connect(self._update_total)
            self.table.setCellWidget(row, 4, discount_spin)
            self._discount_spins.append(discount_spin)

            reason = QLineEdit()
            reason.setObjectName(f"supplierPaymentRetentionReason_{row}")
            reason.setMaxLength(120)
            reason.setPlaceholderText("Motivo de la retención")
            reason.textChanged.connect(self._update_total)
            self.table.setCellWidget(row, 5, reason)
            self._reason_edits.append(reason)
        fit_row_heights(self.table)
        for column, width in enumerate((130, 90, 120, 110, 110)):
            self.table.setColumnWidth(column, width)
        self.table.setColumnWidth(5, 180)
        root.addWidget(self.table, 1)

        tools = QHBoxLayout()
        fill = QPushButton("Saldar seleccionados")
        fill.setToolTip("Completa la imputación de los tickets seleccionados con todo su pendiente.")
        fill.clicked.connect(self.fill_selected)
        clear = QPushButton("Limpiar todo")
        clear.setToolTip("Limpia las imputaciones, las retenciones y sus motivos.")
        clear.clicked.connect(self.clear_allocations)
        tools.addWidget(fill)
        tools.addWidget(clear)
        tools.addStretch(1)
        self.total_label = QLabel()
        self.total_label.setObjectName("supplierPaymentTotal")
        self.total_label.setStyleSheet("font-size:16px;font-weight:700;")
        tools.addWidget(self.total_label)
        self.discount_total_label = QLabel()
        self.discount_total_label.setObjectName("supplierPaymentRetentionTotal")
        self.discount_total_label.setStyleSheet("color:#b45309;")
        tools.addWidget(self.discount_total_label)
        root.addLayout(tools)

        self.buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        self.buttons.button(QDialogButtonBox.Save).setText("Registrar pago")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        root.addWidget(self.buttons)

    # ------------------------------------------------------------- cuentas
    def accounts_for_method(self) -> list[CashAccount]:
        """Las cuentas activas que admite el medio de pago elegido."""
        if self.accounts is None:
            return []
        kinds = ACCOUNT_KINDS_BY_METHOD.get(self.method(), ())
        return [account for account in self.accounts if account.kind in kinds]

    def _reload_accounts(self) -> None:
        """Reconstruye el combo de cuentas y conserva la seleccion valida."""
        combo = self.cash_account_combo
        previous = combo.currentData()
        combo.blockSignals(True)
        combo.clear()
        for account in self.accounts_for_method():
            balance = self.balances.get(account.id)
            text = (
                account.name
                if balance is None
                else f"{account.name} — $ {format_money(balance)}"
            )
            combo.addItem(text, account.id)
        index = combo.findData(previous) if previous is not None else -1
        if index < 0 and combo.count():
            index = 0
        combo.setCurrentIndex(index)
        combo.blockSignals(False)
        combo.setEnabled(combo.count() > 0)
        self._update_account_notice()
        self._update_total()

    def _update_account_notice(self) -> None:
        if self.accounts is None:
            self.cash_account_combo.setVisible(False)
            self.account_notice.setVisible(False)
            return
        self.cash_account_combo.setVisible(True)
        if self.cash_account_combo.count():
            self.account_notice.setVisible(False)
            return
        medio = METHOD_LABELS.get(self.method(), "").lower()
        self.account_notice.setText(
            f"No hay cuentas de tesorería activas para {medio}: cree o active "
            "una en Tesorería para poder registrar el pago."
        )
        self.account_notice.setVisible(True)

    def _on_method_changed(self, *_args) -> None:
        self._reload_accounts()

    def cash_account(self) -> CashAccount | None:
        """La cuenta de tesoreria elegida, o ``None`` si no aplica."""
        if self.accounts is None:
            return None
        account_id = self.cash_account_combo.currentData()
        if account_id is None:
            return None
        return next(
            (account for account in self.accounts if account.id == account_id),
            None,
        )

    def set_allocation(self, row: int, value) -> None:
        self._spins[row].setValue(float(value))

    def fill_selected(self) -> None:
        rows = {index.row() for index in self.table.selectionModel().selectedRows()}
        for row in rows:
            self._spins[row].setValue(float(self.tickets[row].pending))

    def clear_allocations(self) -> None:
        for spin in self._spins:
            spin.setValue(0)
        for discount_spin in self._discount_spins:
            discount_spin.setValue(0)
        for reason in self._reason_edits:
            reason.clear()

    def allocations(self) -> list[tuple[SupplierDocumentRow, Decimal]]:
        result = []
        for ticket, spin in zip(self.tickets, self._spins):
            amount = Decimal(str(round(spin.value(), 2))).quantize(Decimal("0.01"))
            if amount > 0:
                result.append((ticket, amount))
        return result

    def discounts(self) -> list[tuple[SupplierDocumentRow, Decimal, str]]:
        """Las retenciones por ticket, con su motivo."""
        result = []
        for ticket, spin, reason_edit in zip(
            self.tickets, self._discount_spins, self._reason_edits
        ):
            amount = Decimal(str(round(spin.value(), 2))).quantize(Decimal("0.01"))
            if amount > 0:
                result.append((ticket, amount, reason_edit.text().strip()))
        return result

    def total(self) -> Decimal:
        return sum((amount for _, amount in self.allocations()), Decimal("0.00"))

    def total_discounts(self) -> Decimal:
        return sum(
            (amount for _, amount, _reason in self.discounts()), Decimal("0.00")
        )

    def _update_total(self, *_args) -> None:
        # El tope de la retencion es lo que queda del pendiente despues de la
        # imputacion de la misma fila: el ticket nunca puede quedar en
        # negativo (#1006).
        for ticket, spin, discount_spin in zip(
            self.tickets, self._spins, self._discount_spins
        ):
            imputado = Decimal(str(round(spin.value(), 2)))
            disponible = max(Decimal("0.00"), Decimal(str(ticket.pending)) - imputado)
            discount_spin.setMaximum(float(disponible))
        total = self.total()
        retenido = self.total_discounts()
        self.total_label.setText(f"Total del pago: $ {format_money(total)}")
        self.discount_total_label.setText(
            f"Total retenido: $ {format_money(retenido)} (no sale de la caja)"
        )
        has_account = (
            self.accounts is None or self.cash_account_combo.currentData() is not None
        )
        self.buttons.button(QDialogButtonBox.Save).setEnabled(
            total > 0 and has_account
        )

    def payment_date(self) -> date:
        return self.date_edit.date().toPyDate()

    def method(self) -> str:
        return self.method_combo.currentData()

    def reference(self) -> str:
        return self.reference_edit.text().strip()

    def observations(self) -> str:
        return self.observations_edit.toPlainText().strip()
