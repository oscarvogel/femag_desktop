"""Pantalla "Tesorería" (#1042).

Muestra las cajas y bancos con su saldo actual, y el libro de movimientos de la
cuenta seleccionada con el saldo corrido. Desde acá se crean y editan las
cuentas con su saldo de apertura; los movimientos, las transferencias y los
gastos quedan para las etapas siguientes del módulo.

El saldo corriente respeta el filtro de fechas: arranca en el saldo de la
cuenta al día anterior al "desde" y suma o resta cada movimiento hasta la
fecha. Si no hay filtro, arranca en el saldo de apertura. El filtro de texto
solo oculta renglones: el saldo de cada movimiento sigue siendo el real.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from PyQt5.QtCore import QDate, QSignalBlocker, Qt
from PyQt5.QtWidgets import (
    QCheckBox,
    QDateEdit,
    QDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.models.security import User
from app.models.treasury import CashAccount, CashMovement
from app.services.money import quantize_money
from app.services.treasury_service import (
    TreasuryError,
    TreasuryService,
    can_create_treasury_accounts,
    can_edit_treasury_accounts,
    can_view_treasury,
)
from app.ui.supplier_payment_dialog import format_money
from app.ui.treasury_account_dialog import KIND_LABELS, TreasuryAccountDialog

ZERO = Decimal("0.00")


def _table(headers: tuple[str, ...], object_name: str) -> QTableWidget:
    table = QTableWidget(0, len(headers))
    table.setObjectName(object_name)
    table.setHorizontalHeaderLabels(headers)
    table.setAlternatingRowColors(True)
    table.setSelectionBehavior(QTableWidget.SelectRows)
    table.setSelectionMode(QTableWidget.SingleSelection)
    table.setEditTriggers(QTableWidget.NoEditTriggers)
    table.verticalHeader().setVisible(False)
    table.horizontalHeader().setStretchLastSection(True)
    return table


def _money_item(value) -> QTableWidgetItem:
    item = QTableWidgetItem(format_money(value))
    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
    item.setData(Qt.UserRole, quantize_money(value))
    return item


def _date_item(value: date | None) -> QTableWidgetItem:
    item = QTableWidgetItem(value.strftime("%d/%m/%Y") if value else "")
    item.setData(Qt.UserRole, value.toordinal() if value else None)
    return item


class TreasuryPage(QWidget):
    ACCOUNT_HEADERS = (
        "Cuenta",
        "Tipo",
        "Moneda",
        "Saldo apertura",
        "Fecha apertura",
        "Saldo actual",
        "Activa",
    )
    MOVEMENT_HEADERS = (
        "Fecha",
        "Concepto",
        "Detalle",
        "Tipo",
        "Importe",
        "Saldo",
    )

    def __init__(
        self,
        *,
        user: User | None,
        current_username: str,
        parent=None,
        service: TreasuryService | None = None,
    ):
        super().__init__(parent)
        self.setObjectName("treasuryPage")
        self.user = user
        self.current_username = current_username
        self.service = service or TreasuryService(current_username)
        self._accounts: list[CashAccount] = []
        self._build_ui()
        self.refresh()

    # ------------------------------------------------------------------ UI
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)

        header = QHBoxLayout()
        titles = QVBoxLayout()
        title = QLabel("Tesorería")
        title.setStyleSheet("font-size:22px;font-weight:700;")
        subtitle = QLabel("Cajas y bancos, saldo y movimientos.")
        subtitle.setStyleSheet("color:#64748b;")
        subtitle.setWordWrap(True)
        titles.addWidget(title)
        titles.addWidget(subtitle)
        header.addLayout(titles, 1)

        self.new_account_button = QPushButton("Nueva cuenta")
        self.new_account_button.setObjectName("treasuryNewAccountButton")
        self.new_account_button.setStyleSheet("font-weight:700;")
        self.new_account_button.clicked.connect(self.create_account)
        self.edit_account_button = QPushButton("Editar cuenta")
        self.edit_account_button.setObjectName("treasuryEditAccountButton")
        self.edit_account_button.clicked.connect(self.edit_account)
        self.seed_button = QPushButton("Crear cuentas iniciales")
        self.seed_button.setObjectName("treasurySeedDefaultAccountsButton")
        self.seed_button.clicked.connect(self.seed_default_accounts)
        self.refresh_button = QPushButton("Actualizar")
        self.refresh_button.setObjectName("treasuryRefreshButton")
        self.refresh_button.clicked.connect(self.refresh)
        header.addWidget(self.new_account_button, 0, Qt.AlignTop)
        header.addWidget(self.edit_account_button, 0, Qt.AlignTop)
        header.addWidget(self.seed_button, 0, Qt.AlignTop)
        header.addWidget(self.refresh_button, 0, Qt.AlignTop)
        root.addLayout(header)

        self.empty_label = QLabel()
        self.empty_label.setObjectName("treasuryEmptyNotice")
        self.empty_label.setWordWrap(True)
        self.empty_label.setProperty("uiRole", "notice")
        root.addWidget(self.empty_label)

        filters = QGridLayout()
        self.date_filter_check = QCheckBox("Filtrar por fecha")
        self.date_filter_check.setObjectName("treasuryDateFilterCheck")
        self.date_from = QDateEdit(calendarPopup=True)
        self.date_to = QDateEdit(calendarPopup=True)
        for widget in (self.date_from, self.date_to):
            widget.setDisplayFormat("dd/MM/yyyy")
            widget.setMinimumWidth(140)
            widget.setEnabled(False)
        today = QDate.currentDate()
        self.date_from.setDate(QDate(today.year(), 1, 1))
        self.date_to.setDate(today)
        self.date_filter_check.toggled.connect(self._on_date_filter_toggled)

        self.search_input = QLineEdit()
        self.search_input.setObjectName("treasurySearchInput")
        self.search_input.setPlaceholderText("Buscar concepto o detalle...")
        self.search_input.returnPressed.connect(self.refresh_movements)

        self.consult_button = QPushButton("Consultar")
        self.consult_button.setObjectName("treasuryConsultButton")
        self.consult_button.clicked.connect(self.refresh_movements)
        self.clear_button = QPushButton("Limpiar filtros")
        self.clear_button.setObjectName("treasuryClearFiltersButton")
        self.clear_button.clicked.connect(self.clear_filters)

        for column, (label, widget) in enumerate(
            (
                ("Desde", self.date_from),
                ("Hasta", self.date_to),
                ("Texto", self.search_input),
            )
        ):
            filters.addWidget(QLabel(label), 0, column)
            filters.addWidget(widget, 1, column)
        filters.addWidget(self.date_filter_check, 0, 3)
        filters.addWidget(self.consult_button, 1, 3)
        filters.addWidget(self.clear_button, 1, 4)
        filters.setColumnStretch(2, 3)
        root.addLayout(filters)

        splitter = QSplitter(Qt.Vertical)
        self.accounts_table = _table(
            self.ACCOUNT_HEADERS, "treasuryAccountsTable"
        )
        self.accounts_table.itemSelectionChanged.connect(self._on_account_selected)
        splitter.addWidget(self.accounts_table)

        detail = QWidget()
        detail_layout = QVBoxLayout(detail)
        detail_layout.setContentsMargins(0, 0, 0, 0)
        self.movements_title = QLabel("Movimientos")
        self.movements_title.setObjectName("treasuryMovementsTitle")
        self.movements_title.setStyleSheet("font-size:15px;font-weight:700;")
        detail_layout.addWidget(self.movements_title)
        self.movements_table = _table(
            self.MOVEMENT_HEADERS, "treasuryMovementsTable"
        )
        detail_layout.addWidget(self.movements_table, 1)
        splitter.addWidget(detail)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 2)
        root.addWidget(splitter, 1)

    def _on_date_filter_toggled(self, checked: bool) -> None:
        self.date_from.setEnabled(checked)
        self.date_to.setEnabled(checked)

    # --------------------------------------------------------------- datos
    def refresh(self) -> None:
        """Recarga las cuentas y el libro de la cuenta seleccionada."""
        previous = self._selected_account_id()
        self._render_accounts()
        if self.accounts_table.rowCount():
            target = previous
            if target is None or not self._select_account(target):
                target = self.accounts_table.item(0, 0).data(Qt.UserRole)
                self._select_account(target)
        self.refresh_movements()
        self._sync_actions()

    def refresh_movements(self) -> None:
        """Recarga solo la grilla de movimientos con los filtros vigentes."""
        self._load_movements()
        self._sync_actions()

    def _render_accounts(self) -> None:
        self._accounts = self.service.list_accounts(include_inactive=True)
        balances = self.service.balances()
        table = self.accounts_table
        with QSignalBlocker(table):
            table.setRowCount(len(self._accounts))
            for row, account in enumerate(self._accounts):
                name = QTableWidgetItem(account.name)
                name.setData(Qt.UserRole, account.id)
                table.setItem(row, 0, name)
                table.setItem(
                    row, 1, QTableWidgetItem(KIND_LABELS.get(account.kind, account.kind))
                )
                table.setItem(row, 2, QTableWidgetItem(account.currency))
                table.setItem(
                    row, 3, _money_item(account.opening_balance or ZERO)
                )
                table.setItem(row, 4, _date_item(account.opening_date))
                table.setItem(
                    row, 5, _money_item(balances.get(account.id, ZERO))
                )
                table.setItem(
                    row, 6, QTableWidgetItem("Sí" if account.active else "No")
                )
        self._update_empty_notice()

    def _update_empty_notice(self) -> None:
        if self._accounts:
            self.empty_label.clear()
            self.empty_label.setVisible(False)
            return
        self.empty_label.setVisible(True)
        self.empty_label.setText(
            "No hay cuentas de tesorería. Cree las cuentas iniciales "
            "(Caja 1, Caja 2 y Otros/Cheques) o una cuenta nueva."
        )

    def _selected_account_id(self) -> int | None:
        selection = self.accounts_table.selectionModel()
        rows = selection.selectedRows() if selection else []
        if not rows:
            return None
        item = self.accounts_table.item(rows[0].row(), 0)
        return item.data(Qt.UserRole) if item else None

    def _selected_account(self) -> CashAccount | None:
        account_id = self._selected_account_id()
        if account_id is None:
            return None
        return next(
            (account for account in self._accounts if account.id == account_id),
            None,
        )

    def _select_account(self, account_id: int | None) -> bool:
        if account_id is None:
            return False
        for row in range(self.accounts_table.rowCount()):
            item = self.accounts_table.item(row, 0)
            if item is not None and item.data(Qt.UserRole) == account_id:
                with QSignalBlocker(self.accounts_table):
                    self.accounts_table.selectRow(row)
                return True
        return False

    def _on_account_selected(self) -> None:
        self._load_movements()
        self._sync_actions()

    def _load_movements(self) -> None:
        table = self.movements_table
        table.setRowCount(0)
        account = self._selected_account()
        if account is None:
            self.movements_title.setText("Movimientos")
            return
        self.movements_title.setText(f"Movimientos de {account.name}")

        date_from, date_to = self._date_range()
        movements = self.service.movements(
            account, date_from=date_from, date_to=date_to
        )
        if date_from is not None:
            running = self.service.balance(
                account, at=date_from - timedelta(days=1)
            )
        else:
            running = quantize_money(account.opening_balance or ZERO)

        search = self.search_input.text().strip().casefold()
        rows = []
        for movement in movements:
            importe = quantize_money(movement.amount)
            if movement.direction == CashMovement.DIRECTION_IN:
                running += importe
            else:
                running -= importe
            running = quantize_money(running)
            if self._matches(movement, search):
                rows.append((movement, running))

        table.setRowCount(len(rows))
        for row, (movement, saldo) in enumerate(rows):
            table.setItem(row, 0, _date_item(movement.movement_date))
            table.setItem(row, 1, QTableWidgetItem(movement.concept))
            table.setItem(row, 2, QTableWidgetItem(movement.detail or ""))
            direction = (
                "Ingreso"
                if movement.direction == CashMovement.DIRECTION_IN
                else "Egreso"
            )
            table.setItem(row, 3, QTableWidgetItem(direction))
            table.setItem(row, 4, _money_item(movement.amount))
            saldo_item = _money_item(saldo)
            table.setItem(row, 5, saldo_item)

    def _date_range(self) -> tuple[date | None, date | None]:
        if not self.date_filter_check.isChecked():
            return None, None
        return self.date_from.date().toPyDate(), self.date_to.date().toPyDate()

    @staticmethod
    def _matches(movement: CashMovement, search: str) -> bool:
        if not search:
            return True
        direction = (
            "Ingreso"
            if movement.direction == CashMovement.DIRECTION_IN
            else "Egreso"
        )
        values = (
            movement.concept or "",
            movement.detail or "",
            direction,
            movement.movement_date.strftime("%d/%m/%Y"),
            format_money(movement.amount),
        )
        return any(search in value.casefold() for value in values)

    def clear_filters(self) -> None:
        self.date_filter_check.setChecked(False)
        today = QDate.currentDate()
        self.date_from.setDate(QDate(today.year(), 1, 1))
        self.date_to.setDate(today)
        self.search_input.clear()
        self.refresh_movements()

    # ------------------------------------------------------------ acciones
    def _sync_actions(self) -> None:
        can_view = can_view_treasury(self.user)
        can_create = can_create_treasury_accounts(self.user)
        can_edit = can_edit_treasury_accounts(self.user)
        has_account = bool(self._accounts)
        selected = self._selected_account() is not None

        self.new_account_button.setEnabled(can_create)
        self.new_account_button.setToolTip(
            "Dar de alta una caja o un banco."
            if can_create
            else "No tiene permiso para crear cuentas de tesorería."
        )
        self.edit_account_button.setEnabled(can_edit and selected and can_view)
        if not can_edit:
            self.edit_account_button.setToolTip(
                "No tiene permiso para modificar cuentas de tesorería."
            )
        elif not selected:
            self.edit_account_button.setToolTip(
                "Seleccione una cuenta para editarla."
            )
        else:
            self.edit_account_button.setToolTip("Editar la cuenta seleccionada.")

        self.seed_button.setVisible(not has_account)
        self.seed_button.setEnabled(can_create and not has_account)
        self.seed_button.setToolTip(
            "Crea Caja 1, Caja 2 y Otros/Cheques sin saldo, con la fecha de hoy."
            if can_create
            else "No tiene permiso para crear cuentas de tesorería."
        )
        self.refresh_button.setEnabled(can_view)
        self.consult_button.setEnabled(can_view)
        self.clear_button.setEnabled(can_view)
        self.date_filter_check.setEnabled(can_view)
        self.search_input.setEnabled(can_view)
        if not can_view:
            self.date_from.setEnabled(False)
            self.date_to.setEnabled(False)
        else:
            self.date_from.setEnabled(self.date_filter_check.isChecked())
            self.date_to.setEnabled(self.date_filter_check.isChecked())

    def create_account(self) -> CashAccount | None:
        """Abre el formulario de alta y guarda la cuenta si se confirma."""
        if not can_create_treasury_accounts(self.user):
            QMessageBox.warning(
                self,
                "Nueva cuenta",
                "No tiene permiso para crear cuentas de tesorería.",
            )
            return None
        dialog = TreasuryAccountDialog(
            save_callback=self._save_new_account, parent=self
        )
        if dialog.exec_() != QDialog.Accepted:
            return None
        self.refresh()
        if dialog.saved_account is not None:
            self._select_account(dialog.saved_account.id)
            self._load_movements()
        return dialog.saved_account

    def _save_new_account(self, values: dict) -> CashAccount:
        return self.service.create_account(**values)

    def edit_account(self) -> CashAccount | None:
        """Abre el formulario de la cuenta seleccionada y guarda los cambios."""
        account = self._selected_account()
        if account is None:
            return None
        if not can_edit_treasury_accounts(self.user):
            QMessageBox.warning(
                self,
                "Editar cuenta",
                "No tiene permiso para modificar cuentas de tesorería.",
            )
            return None
        dialog = TreasuryAccountDialog(
            account=account,
            save_callback=lambda values: self._save_edited_account(account, values),
            current_balance=self.service.balance(account),
            has_movements=bool(self.service.movements(account)),
            parent=self,
        )
        if dialog.exec_() != QDialog.Accepted:
            return None
        self.refresh()
        if dialog.saved_account is not None:
            self._select_account(dialog.saved_account.id)
            self._load_movements()
        return dialog.saved_account

    def _save_edited_account(self, account: CashAccount, values: dict) -> CashAccount:
        return self.service.update_account(account, **values)

    def seed_default_accounts(self) -> list[CashAccount]:
        """Crea las tres cuentas históricas si todavía no existen."""
        if not can_create_treasury_accounts(self.user):
            QMessageBox.warning(
                self,
                "Crear cuentas iniciales",
                "No tiene permiso para crear cuentas de tesorería.",
            )
            return []
        try:
            accounts = self.service.seed_default_accounts()
        except TreasuryError as exc:
            QMessageBox.warning(self, "Crear cuentas iniciales", str(exc))
            return []
        self.refresh()
        if accounts:
            self._select_account(accounts[0].id)
            self._load_movements()
        return accounts
