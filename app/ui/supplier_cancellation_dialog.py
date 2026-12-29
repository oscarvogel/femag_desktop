"""Dialogo "Cancelación de tickets" (#1037, #1042).

Reproduce el formulario legacy ``Cancelacion de Ticket``:

- arriba, los pagarés con el importe que decide aplicar el operador;
- abajo, los tickets que se cancelan enteros;
- el total de tickets menos los pagarés es lo que se reparte entre las cuentas
  de tesorería (cajas y bancos) y el descuento (retencion).

El dialogo **no escribe nada** en el libro: valida el reparto y expone los
datos para que la pantalla llame al servicio de cancelacion. La unica excepcion
es «Usar cuentas iniciales», que da de alta las tres cuentas historicas en
Tesorería cuando no hay ninguna: sin cuentas no se puede asentar el egreso.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from PyQt5.QtCore import QDate, Qt
from PyQt5.QtWidgets import (
    QDateEdit,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from app.models.suppliers import SupplierDocument
from app.models.treasury import CashAccount
from app.services.supplier_cancellation_service import AccountAmount, NoteApplication
from app.services.treasury_service import TreasuryError, TreasuryService
from app.ui.money import configure_money_input
from app.ui.grid_row_height import fit_row_heights
from app.ui.supplier_payment_dialog import format_money

ZERO = Decimal("0.00")
CENT = Decimal("0.01")

ACCOUNT_KIND_LABELS = {
    CashAccount.KIND_CASH: "Caja",
    CashAccount.KIND_BANK: "Banco",
}


def _dec(value) -> Decimal:
    try:
        return Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)
    except (InvalidOperation, TypeError, ValueError):
        return ZERO


def _date_text(value) -> str:
    return value.strftime("%d/%m/%Y") if value else ""


class SupplierCancellationDialog(QDialog):
    NOTES_HEADERS = ("Fecha", "Comprobante", "Pendiente", "A aplicar")
    TICKETS_HEADERS = (
        "Cancelar",
        "Fecha",
        "Comprobante",
        "Producto",
        "Kg",
        "Precio",
        "Pendiente",
    )
    ACCOUNT_HEADERS = ("Cuenta", "Tipo", "Saldo", "Importe", "Compensar")

    def __init__(
        self,
        supplier_name: str,
        notes: list,
        tickets: list,
        parent=None,
        *,
        accounts: list[CashAccount] | None = None,
        balances: dict[int, Decimal] | None = None,
        current_user: str | None = None,
    ):
        """``notes`` y ``tickets`` son filas de documento del productor.

        Cada fila tiene ``document_id``, ``code``, ``issued_at`` y ``pending``.
        Los campos que solo trae el documento (producto, kg, precio) se leen
        de la base con el ``document_id``.

        ``accounts`` son las cuentas activas de Tesorería y ``balances`` su
        saldo por id. Si no se pasan cuentas, el dialogo muestra el aviso para
        crearlas en Tesorería o dar de alta las iniciales (#1042).
        """
        super().__init__(parent)
        self.setObjectName("supplierCancellationDialog")
        self.setWindowTitle(f"Cancelación de tickets — {supplier_name}")
        self.resize(1080, 820)
        self.supplier_name = supplier_name
        self._note_rows = list(notes)
        self._ticket_rows = list(tickets)
        self._note_spins: list[QDoubleSpinBox] = []
        self._ticket_documents: dict[int, SupplierDocument] = {}
        self._account_spins: list[QDoubleSpinBox] = []
        self._account_buttons: list[QPushButton] = []
        self._updating = False
        # Solo se pueden usar cuentas activas: una cuenta dada de baja no puede
        # recibir un egreso nuevo.
        self.accounts = sorted(
            (
                account
                for account in (accounts or [])
                if getattr(account, "active", False)
            ),
            key=lambda account: account.name,
        )
        self.balances = dict(balances or {})
        self.current_user = (current_user or "").strip() or None
        self._build_ui()
        self._reload_accounts()
        self._refresh_totals()

    # ------------------------------------------------------------------ UI
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)

        title = QLabel(f"Cancelación de tickets — {self.supplier_name}")
        title.setStyleSheet("font-size:18px;font-weight:700;")
        root.addWidget(title)
        hint = QLabel(
            "Aplique lo que corresponda de cada pagaré, marque los tickets que "
            "se cancelan enteros y reparta el saldo entre las cuentas de "
            "tesorería y el descuento."
        )
        hint.setStyleSheet("color:#64748b;")
        hint.setWordWrap(True)
        root.addWidget(hint)

        fecha_row = QHBoxLayout()
        fecha_row.addWidget(QLabel("Fecha:"))
        self.date_input = QDateEdit(QDate.currentDate())
        self.date_input.setObjectName("supplierCancellationDate")
        self.date_input.setDisplayFormat("dd/MM/yyyy")
        self.date_input.setCalendarPopup(True)
        fecha_row.addWidget(self.date_input)
        fecha_row.addStretch(1)
        root.addLayout(fecha_row)

        root.addWidget(QLabel("Pagarés"))
        self.notes_table = QTableWidget(len(self._note_rows), len(self.NOTES_HEADERS))
        self.notes_table.setObjectName("supplierCancellationNotes")
        self.notes_table.setHorizontalHeaderLabels(self.NOTES_HEADERS)
        self.notes_table.verticalHeader().setVisible(False)
        self.notes_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.notes_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.notes_table.horizontalHeader().setStretchLastSection(True)
        for row_index, note in enumerate(self._note_rows):
            self.notes_table.setItem(
                row_index, 0, QTableWidgetItem(_date_text(note.issued_at))
            )
            self.notes_table.setItem(row_index, 1, QTableWidgetItem(note.code))
            pendiente = QTableWidgetItem(format_money(note.pending))
            pendiente.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            self.notes_table.setItem(row_index, 2, pendiente)
            spin = configure_money_input(QDoubleSpinBox())
            spin.setObjectName(f"supplierCancellationNoteAmount_{row_index}")
            spin.setMinimum(0.0)
            spin.setMaximum(float(note.pending))
            spin.setValue(0.0)
            spin.setAlignment(Qt.AlignRight)
            spin.valueChanged.connect(self._refresh_totals)
            self.notes_table.setCellWidget(row_index, 3, spin)
            self._note_spins.append(spin)
        fit_row_heights(self.notes_table)
        for column, width in enumerate((90, 140, 120)):
            self.notes_table.setColumnWidth(column, width)
        root.addWidget(self.notes_table, 1)

        root.addWidget(QLabel("Tickets"))
        self.tickets_table = QTableWidget(
            len(self._ticket_rows), len(self.TICKETS_HEADERS)
        )
        self.tickets_table.setObjectName("supplierCancellationTickets")
        self.tickets_table.setHorizontalHeaderLabels(self.TICKETS_HEADERS)
        self.tickets_table.verticalHeader().setVisible(False)
        self.tickets_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.tickets_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.tickets_table.horizontalHeader().setStretchLastSection(True)
        for row_index, ticket in enumerate(self._ticket_rows):
            check = QTableWidgetItem()
            check.setFlags(check.flags() | Qt.ItemIsUserCheckable)
            check.setCheckState(Qt.Unchecked)
            check.setData(Qt.UserRole, ticket.document_id)
            check.setToolTip("Marque el ticket para cancelarlo entero.")
            self.tickets_table.setItem(row_index, 0, check)
            self.tickets_table.setItem(
                row_index, 1, QTableWidgetItem(_date_text(ticket.issued_at))
            )
            self.tickets_table.setItem(row_index, 2, QTableWidgetItem(ticket.code))
            document = SupplierDocument.get_or_none(
                SupplierDocument.id == ticket.document_id
            )
            if document is not None:
                self._ticket_documents[ticket.document_id] = document
            producto = (document.product_code or "") if document else ""
            kg = (
                f"{Decimal(str(document.quantity_kg)):,.2f}"
                if document is not None and document.quantity_kg is not None
                else ""
            )
            precio = (
                format_money(document.price_per_ton)
                if document is not None and document.price_per_ton is not None
                else ""
            )
            self.tickets_table.setItem(row_index, 3, QTableWidgetItem(producto))
            kg_item = QTableWidgetItem(kg)
            kg_item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            self.tickets_table.setItem(row_index, 4, kg_item)
            precio_item = QTableWidgetItem(precio)
            precio_item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            self.tickets_table.setItem(row_index, 5, precio_item)
            pendiente = QTableWidgetItem(format_money(ticket.pending))
            pendiente.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            self.tickets_table.setItem(row_index, 6, pendiente)
        for column, width in enumerate((70, 90, 140, 90, 100, 110, 120)):
            self.tickets_table.setColumnWidth(column, width)
        self.tickets_table.itemChanged.connect(self._refresh_totals)
        root.addWidget(self.tickets_table, 1)

        totals = QGridLayout()
        self.documents_label = QLabel()
        self.documents_label.setObjectName("supplierCancellationDocumentsTotal")
        self.tickets_label = QLabel()
        self.tickets_label.setObjectName("supplierCancellationTicketsTotal")
        self.pagar_label = QLabel()
        self.pagar_label.setObjectName("supplierCancellationPagarTotal")
        self.total_cash_label = QLabel()
        self.total_cash_label.setObjectName("supplierCancellationTotalCash")
        for label in (
            self.documents_label,
            self.tickets_label,
            self.pagar_label,
            self.total_cash_label,
        ):
            label.setStyleSheet("font-weight:600;")
        totals.addWidget(QLabel("Documentos (pagarés aplicados):"), 0, 0)
        totals.addWidget(self.documents_label, 0, 1)
        totals.addWidget(QLabel("Tickets:"), 0, 2)
        totals.addWidget(self.tickets_label, 0, 3)
        totals.addWidget(QLabel("Pagar:"), 1, 0)
        totals.addWidget(self.pagar_label, 1, 1)
        totals.addWidget(QLabel("Descuento:"), 1, 2)
        self.discount_input = configure_money_input(QDoubleSpinBox())
        self.discount_input.setObjectName("supplierCancellationDiscount")
        self.discount_input.setAlignment(Qt.AlignRight)
        self.discount_input.valueChanged.connect(self._refresh_totals)
        totals.addWidget(self.discount_input, 1, 3)
        totals.addWidget(QLabel("Total a pagar (cuentas):"), 2, 0)
        totals.addWidget(self.total_cash_label, 2, 1)
        totals.setColumnStretch(4, 1)
        root.addLayout(totals)

        accounts_header = QHBoxLayout()
        accounts_header.addWidget(QLabel("Cuentas de tesorería"))
        accounts_header.addStretch(1)
        self.seed_accounts_button = QPushButton("Usar cuentas iniciales")
        self.seed_accounts_button.setObjectName("supplierCancellationSeedAccounts")
        self.seed_accounts_button.setToolTip(
            "Da de alta Caja 1, Caja 2 y Otros/Cheques en Tesorería si no existen."
        )
        self.seed_accounts_button.clicked.connect(self.use_initial_accounts)
        accounts_header.addWidget(self.seed_accounts_button)
        root.addLayout(accounts_header)

        self.accounts_table = QTableWidget(0, len(self.ACCOUNT_HEADERS))
        self.accounts_table.setObjectName("supplierCancellationAccounts")
        self.accounts_table.setHorizontalHeaderLabels(self.ACCOUNT_HEADERS)
        self.accounts_table.verticalHeader().setVisible(False)
        self.accounts_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.accounts_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.accounts_table.horizontalHeader().setStretchLastSection(True)
        self.accounts_table.setMinimumHeight(150)
        self.accounts_table.setMaximumHeight(230)
        root.addWidget(self.accounts_table)

        self.account_notice = QLabel()
        self.account_notice.setObjectName("supplierCancellationAccountNotice")
        self.account_notice.setStyleSheet("color:#b45309;")
        self.account_notice.setWordWrap(True)
        root.addWidget(self.account_notice)

        self.status_label = QLabel()
        self.status_label.setObjectName("supplierCancellationStatus")
        self.status_label.setWordWrap(True)
        root.addWidget(self.status_label)

        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.buttons.button(QDialogButtonBox.Ok).setText("Aceptar")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        root.addWidget(self.buttons)

    # -------------------------------------------------------------- cuentas
    def _reload_accounts(self) -> None:
        """Dibuja una fila por cuenta activa con su importe y su Compensar."""
        self.accounts_table.setRowCount(len(self.accounts))
        self._account_spins = []
        self._account_buttons = []
        for row, account in enumerate(self.accounts):
            name = QTableWidgetItem(account.name)
            name.setData(Qt.UserRole, account.id)
            self.accounts_table.setItem(row, 0, name)
            self.accounts_table.setItem(
                row,
                1,
                QTableWidgetItem(
                    ACCOUNT_KIND_LABELS.get(account.kind, account.kind)
                ),
            )
            balance = self.balances.get(account.id)
            saldo = QTableWidgetItem(
                "" if balance is None else f"$ {format_money(balance)}"
            )
            saldo.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            self.accounts_table.setItem(row, 2, saldo)
            spin = configure_money_input(QDoubleSpinBox())
            spin.setObjectName(f"supplierCancellationAccountAmount_{row}")
            spin.setMinimum(0.0)
            spin.setMaximum(0.0)
            spin.setValue(0.0)
            spin.setAlignment(Qt.AlignRight)
            spin.valueChanged.connect(self._refresh_totals)
            self.accounts_table.setCellWidget(row, 3, spin)
            self._account_spins.append(spin)
            button = QPushButton("Compensar")
            button.setObjectName(f"supplierCancellationCompensate_{row}")
            button.setToolTip(
                "Llena esta cuenta con lo que queda por pagar después del "
                "descuento y de las otras cuentas."
            )
            button.clicked.connect(
                lambda _checked=False, index=row: self.compensate_account(index)
            )
            self.accounts_table.setCellWidget(row, 4, button)
            self._account_buttons.append(button)
        fit_row_heights(self.accounts_table)
        for column, width in enumerate((220, 90, 140, 150)):
            self.accounts_table.setColumnWidth(column, width)
        self._update_account_notice()

    def _update_account_notice(self) -> None:
        if self.accounts:
            self.account_notice.setVisible(False)
            self.seed_accounts_button.setVisible(False)
            return
        self.account_notice.setText(
            "No hay cuentas de tesorería activas. Créelas en Tesorería o use "
            "las cuentas iniciales (Caja 1, Caja 2 y Otros/Cheques)."
        )
        self.account_notice.setVisible(True)
        self.seed_accounts_button.setVisible(True)
        self.seed_accounts_button.setEnabled(bool(self.current_user))

    def use_initial_accounts(self) -> None:
        """Crea las cuentas historicas y recarga la grilla (#1042)."""
        if not self.current_user:
            self.account_notice.setText(
                "Inicie sesión para poder crear las cuentas iniciales."
            )
            return
        try:
            TreasuryService(self.current_user).seed_default_accounts()
            self.accounts = list(
                CashAccount.select()
                .where(CashAccount.active == True)  # noqa: E712 - peewee
                .order_by(CashAccount.name)
            )
            self.balances = TreasuryService(self.current_user).balances()
        except TreasuryError as exc:
            self.account_notice.setText(str(exc))
            return
        self._reload_accounts()
        self._refresh_totals()

    def compensate_account(self, index: int) -> None:
        """Llena la cuenta ``index`` con lo que falta repartir."""
        if index < 0 or index >= len(self._account_spins):
            return
        disponible = max(ZERO, self._total_cash())
        usado = sum(
            (
                _dec(spin.value())
                for other_index, spin in enumerate(self._account_spins)
                if other_index != index
            ),
            ZERO,
        )
        self._account_spins[index].setValue(
            float(max(ZERO, disponible - usado))
        )

    # -------------------------------------------------------------- datos
    def selected_tickets(self) -> list:
        """Filas de ticket marcadas con el check ``Cancelar``."""
        result = []
        for row_index, ticket in enumerate(self._ticket_rows):
            item = self.tickets_table.item(row_index, 0)
            if item is not None and item.checkState() == Qt.Checked:
                result.append(ticket)
        return result

    def note_applications(self) -> list[tuple]:
        """Pares (fila de pagaré, importe) con importe mayor a cero."""
        result = []
        for note, spin in zip(self._note_rows, self._note_spins):
            amount = _dec(spin.value())
            if amount > ZERO:
                result.append((note, amount))
        return result

    def account_amounts(self) -> list[tuple[CashAccount, Decimal]]:
        """Pares (cuenta, importe) con importe mayor a cero."""
        result = []
        for account, spin in zip(self.accounts, self._account_spins):
            amount = _dec(spin.value())
            if amount > ZERO:
                result.append((account, amount))
        return result

    def _tickets_total(self) -> Decimal:
        return sum(
            (Decimal(str(ticket.pending)) for ticket in self.selected_tickets()),
            ZERO,
        )

    def _documents_total(self) -> Decimal:
        return sum((amount for _note, amount in self.note_applications()), ZERO)

    def _pagar(self) -> Decimal:
        return self._tickets_total() - self._documents_total()

    def _discount(self) -> Decimal:
        return _dec(self.discount_input.value())

    def _total_cash(self) -> Decimal:
        return self._pagar() - self._discount()

    def _cash_total(self) -> Decimal:
        return sum(
            (_dec(spin.value()) for spin in self._account_spins), ZERO
        )

    # ----------------------------------------------------------- validacion
    def _refresh_totals(self, *_args) -> None:
        if self._updating:
            return
        self._updating = True
        try:
            tickets_total = self._tickets_total()
            documents_total = self._documents_total()
            pagar = tickets_total - documents_total
            discount = self._discount()
            total_cash = pagar - discount
            cash_total = self._cash_total()

            # El descuento y las cuentas no pueden superar el saldo a pagar.
            self.discount_input.setMaximum(float(max(ZERO, pagar)))
            if self._discount() > pagar:
                self.discount_input.setValue(float(max(ZERO, pagar)))
                discount = self._discount()
                total_cash = pagar - discount
            for spin in self._account_spins:
                spin.setMaximum(float(max(ZERO, total_cash)))

            self.documents_label.setText(f"$ {format_money(documents_total)}")
            self.tickets_label.setText(f"$ {format_money(tickets_total)}")
            self.pagar_label.setText(f"$ {format_money(pagar)}")
            self.total_cash_label.setText(f"$ {format_money(max(ZERO, total_cash))}")

            tickets = self.selected_tickets()
            diferencia = pagar - discount - cash_total
            if not tickets:
                self._set_status(
                    "Seleccione al menos un ticket a cancelar.", ok=False
                )
            elif pagar < ZERO:
                self._set_status(
                    "Los pagarés aplicados superan el total de los tickets.",
                    ok=False,
                )
            elif not self.accounts and total_cash > ZERO:
                self._set_status(
                    "No hay cuentas de tesorería activas: cree una en Tesorería "
                    "o use las cuentas iniciales.",
                    ok=False,
                )
            elif abs(diferencia) > CENT:
                if diferencia > ZERO:
                    self._set_status(
                        f"Faltan distribuir $ {format_money(diferencia)} entre "
                        "las cuentas.",
                        ok=False,
                    )
                else:
                    self._set_status(
                        f"Sobran $ {format_money(-diferencia)} en las cuentas.",
                        ok=False,
                    )
            elif documents_total == ZERO and discount == ZERO and cash_total == ZERO:
                self._set_status(
                    "Indique una aplicación de pagaré, un descuento o un pago "
                    "con una cuenta.",
                    ok=False,
                )
            else:
                self._set_status(
                    "Listo: los pagarés, el descuento y las cuentas cubren el "
                    "total.",
                    ok=True,
                )
        finally:
            self._updating = False

    def _set_status(self, text: str, *, ok: bool) -> None:
        self.status_label.setText(text)
        color = "#15803d" if ok else "#b45309"
        self.status_label.setStyleSheet(f"color:{color};font-weight:600;")
        self.buttons.button(QDialogButtonBox.Ok).setEnabled(ok)

    # -------------------------------------------------------------- salida
    def values(self) -> dict:
        """Los datos de la cancelacion, ya validados.

        Devuelve los ``SupplierDocument`` reales (no las filas de la grilla)
        para que la pantalla llame al servicio sin volver a resolver nada.
        """
        tickets = []
        for row in self.selected_tickets():
            document = self._ticket_documents.get(row.document_id)
            if document is None:
                document = SupplierDocument.get_or_none(
                    SupplierDocument.id == row.document_id
                )
            if document is None:
                raise ValueError("Un ticket seleccionado ya no existe.")
            tickets.append(document)
        if not tickets:
            raise ValueError("Seleccione al menos un ticket a cancelar.")

        notes = []
        for row, amount in self.note_applications():
            document = SupplierDocument.get_or_none(
                SupplierDocument.id == row.document_id
            )
            if document is None:
                raise ValueError("Un pagaré aplicado ya no existe.")
            notes.append(NoteApplication(document=document, amount=amount))

        tickets_total = sum(
            (Decimal(str(ticket.pending)) for ticket in self.selected_tickets()),
            ZERO,
        )
        notes_total = sum((note.amount for note in notes), ZERO)
        pagar = tickets_total - notes_total
        if pagar < ZERO:
            raise ValueError(
                "Los pagarés aplicados superan el total de los tickets."
            )
        discount = self._discount()
        if discount > pagar:
            raise ValueError(
                "El descuento no puede superar lo que queda por pagar."
            )
        cajas = [
            AccountAmount(account=account, amount=amount)
            for account, amount in self.account_amounts()
        ]
        cash_total = sum((item.amount for item in cajas), ZERO)
        if abs(cash_total + discount - pagar) > CENT:
            raise ValueError(
                "Las cuentas y el descuento tienen que sumar lo que queda por "
                "pagar."
            )
        if not self.accounts and cash_total > ZERO:
            raise ValueError(
                "No hay cuentas de tesorería activas para asentar el pago."
            )
        if notes_total == ZERO and discount == ZERO and cash_total == ZERO:
            raise ValueError(
                "Indique al menos una aplicación de pagaré, un descuento o un "
                "pago con una cuenta."
            )
        return {
            "tickets": tickets,
            "notes": notes,
            "discount": discount,
            "cajas": cajas,
            "cancellation_date": self.date_input.date().toPyDate(),
        }
