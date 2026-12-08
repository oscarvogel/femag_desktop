"""Pantalla "Tesorería" (#1042).

Muestra las cajas y bancos con su saldo actual, el libro de movimientos de la
cuenta seleccionada con el saldo corrido y las transferencias entre cuentas.
Desde acá se crean y editan las cuentas con su saldo de apertura, se registran
transferencias y gastos/ingresos, y se anula una transferencia o se reversa un
movimiento. Nada se edita ni se borra: un error se corrige con el contrario.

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
from app.models.treasury import CashAccount, CashMovement, CashTransfer
from app.services.money import quantize_money
from app.services.treasury_service import (
    TreasuryError,
    TreasuryService,
    can_annul_treasury,
    can_create_treasury_accounts,
    can_edit_treasury_accounts,
    can_view_treasury,
)
from app.ui.audit_reason_dialog import AuditReasonDialog
from app.ui.supplier_payment_dialog import format_money
from app.ui.treasury_account_dialog import KIND_LABELS, TreasuryAccountDialog
from app.ui.treasury_movement_dialog import DIRECTION_LABELS, TreasuryMovementDialog
from app.ui.treasury_transfer_dialog import TreasuryTransferDialog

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
    TRANSFER_HEADERS = (
        "Fecha",
        "Origen",
        "Destino",
        "Importe",
        "Concepto",
        "Estado",
        "Registró",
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
        self._movement_rows: list[CashMovement] = []
        self._transfer_rows: list[CashTransfer] = []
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
        self.new_transfer_button = QPushButton("Transferencia")
        self.new_transfer_button.setObjectName("treasuryNewTransferButton")
        self.new_transfer_button.clicked.connect(self.create_transfer)
        self.new_movement_button = QPushButton("Gasto / Ingreso")
        self.new_movement_button.setObjectName("treasuryNewMovementButton")
        self.new_movement_button.clicked.connect(self.create_movement)
        self.seed_button = QPushButton("Crear cuentas iniciales")
        self.seed_button.setObjectName("treasurySeedDefaultAccountsButton")
        self.seed_button.clicked.connect(self.seed_default_accounts)
        self.refresh_button = QPushButton("Actualizar")
        self.refresh_button.setObjectName("treasuryRefreshButton")
        self.refresh_button.clicked.connect(self.refresh)
        header.addWidget(self.new_account_button, 0, Qt.AlignTop)
        header.addWidget(self.edit_account_button, 0, Qt.AlignTop)
        header.addWidget(self.new_transfer_button, 0, Qt.AlignTop)
        header.addWidget(self.new_movement_button, 0, Qt.AlignTop)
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
        self.consult_button.clicked.connect(self.consult)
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
        movements_header = QHBoxLayout()
        self.movements_title = QLabel("Movimientos")
        self.movements_title.setObjectName("treasuryMovementsTitle")
        self.movements_title.setStyleSheet("font-size:15px;font-weight:700;")
        movements_header.addWidget(self.movements_title, 1)
        self.reverse_movement_button = QPushButton("Reversar movimiento")
        self.reverse_movement_button.setObjectName("treasuryReverseMovementButton")
        self.reverse_movement_button.clicked.connect(self.reverse_selected_movement)
        movements_header.addWidget(self.reverse_movement_button)
        detail_layout.addLayout(movements_header)
        self.movements_table = _table(
            self.MOVEMENT_HEADERS, "treasuryMovementsTable"
        )
        self.movements_table.itemSelectionChanged.connect(self._sync_actions)
        detail_layout.addWidget(self.movements_table, 1)
        splitter.addWidget(detail)

        transfers = QWidget()
        transfers_layout = QVBoxLayout(transfers)
        transfers_layout.setContentsMargins(0, 0, 0, 0)
        transfers_header = QHBoxLayout()
        self.transfers_title = QLabel("Transferencias")
        self.transfers_title.setObjectName("treasuryTransfersTitle")
        self.transfers_title.setStyleSheet("font-size:15px;font-weight:700;")
        transfers_header.addWidget(self.transfers_title, 1)
        self.annul_transfer_button = QPushButton("Anular transferencia")
        self.annul_transfer_button.setObjectName("treasuryAnnulTransferButton")
        self.annul_transfer_button.clicked.connect(self.annul_selected_transfer)
        transfers_header.addWidget(self.annul_transfer_button)
        transfers_layout.addLayout(transfers_header)
        self.transfers_table = _table(
            self.TRANSFER_HEADERS, "treasuryTransfersTable"
        )
        self.transfers_table.itemSelectionChanged.connect(self._sync_actions)
        transfers_layout.addWidget(self.transfers_table, 1)
        splitter.addWidget(transfers)

        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 2)
        splitter.setStretchFactor(2, 1)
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
        self.refresh_transfers()
        self._sync_actions()

    def refresh_movements(self) -> None:
        """Recarga solo la grilla de movimientos con los filtros vigentes."""
        self._load_movements()
        self._sync_actions()

    def consult(self) -> None:
        """Recarga movimientos y transferencias con los filtros vigentes."""
        self.refresh_movements()
        self.refresh_transfers()

    def refresh_transfers(self) -> None:
        """Recarga la grilla de transferencias con el filtro de fechas."""
        self._load_transfers()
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

    def _selected_movement(self) -> CashMovement | None:
        selection = self.movements_table.selectionModel()
        rows = selection.selectedRows() if selection else []
        if not rows:
            return None
        row = rows[0].row()
        if 0 <= row < len(self._movement_rows):
            return self._movement_rows[row]
        return None

    def _selected_transfer(self) -> CashTransfer | None:
        selection = self.transfers_table.selectionModel()
        rows = selection.selectedRows() if selection else []
        if not rows:
            return None
        row = rows[0].row()
        if 0 <= row < len(self._transfer_rows):
            return self._transfer_rows[row]
        return None

    def _load_movements(self) -> None:
        table = self.movements_table
        table.setRowCount(0)
        self._movement_rows = []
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
            concept_item = QTableWidgetItem(movement.concept)
            concept_item.setData(Qt.UserRole + 1, movement.id)
            table.setItem(row, 1, concept_item)
            table.setItem(row, 2, QTableWidgetItem(movement.detail or ""))
            table.setItem(
                row,
                3,
                QTableWidgetItem(
                    DIRECTION_LABELS.get(movement.direction, movement.direction)
                ),
            )
            table.setItem(row, 4, _money_item(movement.amount))
            saldo_item = _money_item(saldo)
            table.setItem(row, 5, saldo_item)
        self._movement_rows = [movement for movement, _saldo in rows]

    def _load_transfers(self) -> None:
        table = self.transfers_table
        table.setRowCount(0)
        date_from, date_to = self._date_range()
        transfers = self.service.list_transfers(
            date_from=date_from, date_to=date_to
        )
        self._transfer_rows = list(transfers)
        table.setRowCount(len(transfers))
        for row, transfer in enumerate(transfers):
            date_item = _date_item(transfer.transfer_date)
            date_item.setData(Qt.UserRole + 1, transfer.id)
            table.setItem(row, 0, date_item)
            table.setItem(row, 1, QTableWidgetItem(transfer.from_account.name))
            table.setItem(row, 2, QTableWidgetItem(transfer.to_account.name))
            table.setItem(row, 3, _money_item(transfer.amount))
            table.setItem(row, 4, QTableWidgetItem(transfer.concept))
            table.setItem(
                row,
                5,
                QTableWidgetItem(
                    "Activa" if transfer.is_active else "Anulada"
                ),
            )
            table.setItem(row, 6, QTableWidgetItem(transfer.created_by))

    def _date_range(self) -> tuple[date | None, date | None]:
        if not self.date_filter_check.isChecked():
            return None, None
        return self.date_from.date().toPyDate(), self.date_to.date().toPyDate()

    @staticmethod
    def _matches(movement: CashMovement, search: str) -> bool:
        if not search:
            return True
        direction = DIRECTION_LABELS.get(movement.direction, movement.direction)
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
        self.refresh_transfers()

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

        can_annul = can_annul_treasury(self.user)
        active_accounts = [account for account in self._accounts if account.active]
        self.new_transfer_button.setVisible(can_create)
        self.new_transfer_button.setEnabled(can_create and len(active_accounts) >= 2)
        if not can_create:
            self.new_transfer_button.setToolTip(
                "No tiene permiso para crear movimientos de tesorería."
            )
        elif len(active_accounts) < 2:
            self.new_transfer_button.setToolTip(
                "Necesita dos cuentas activas para transferir."
            )
        else:
            self.new_transfer_button.setToolTip(
                "Mover plata de una cuenta a otra."
            )

        self.new_movement_button.setVisible(can_create)
        self.new_movement_button.setEnabled(can_create and bool(active_accounts))
        if not can_create:
            self.new_movement_button.setToolTip(
                "No tiene permiso para crear movimientos de tesorería."
            )
        elif not active_accounts:
            self.new_movement_button.setToolTip(
                "Necesita una cuenta activa para registrar un gasto o ingreso."
            )
        else:
            self.new_movement_button.setToolTip(
                "Registrar un gasto o un ingreso."
            )

        selected_movement = self._selected_movement()
        self.reverse_movement_button.setVisible(can_annul)
        self.reverse_movement_button.setEnabled(
            can_annul and selected_movement is not None
        )
        if not can_annul:
            self.reverse_movement_button.setToolTip(
                "No tiene permiso para reversar movimientos."
            )
        elif selected_movement is None:
            self.reverse_movement_button.setToolTip(
                "Seleccione un movimiento para reversarlo."
            )
        else:
            self.reverse_movement_button.setToolTip(
                "Generar el movimiento contrario del seleccionado."
            )

        selected_transfer = self._selected_transfer()
        self.annul_transfer_button.setVisible(can_annul)
        self.annul_transfer_button.setEnabled(
            can_annul
            and selected_transfer is not None
            and selected_transfer.is_active
        )
        if not can_annul:
            self.annul_transfer_button.setToolTip(
                "No tiene permiso para anular transferencias."
            )
        elif selected_transfer is None:
            self.annul_transfer_button.setToolTip(
                "Seleccione una transferencia para anularla."
            )
        elif not selected_transfer.is_active:
            self.annul_transfer_button.setToolTip(
                "La transferencia seleccionada ya está anulada."
            )
        else:
            self.annul_transfer_button.setToolTip(
                "Anular la transferencia y devolver el par de movimientos."
            )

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

    # ------------------------------------------------- transferencias
    def create_transfer(self) -> CashTransfer | None:
        """Abre el formulario de transferencia y la registra si se confirma."""
        if not can_create_treasury_accounts(self.user):
            QMessageBox.warning(
                self,
                "Transferencia",
                "No tiene permiso para crear movimientos de tesorería.",
            )
            return None
        accounts = self.service.list_accounts(include_inactive=False)
        dialog = TreasuryTransferDialog(
            accounts=accounts,
            balances=self.service.balances(),
            save_callback=self._save_transfer,
            parent=self,
        )
        if dialog.exec_() != QDialog.Accepted:
            return None
        self.refresh()
        return dialog.saved_transfer

    def _save_transfer(self, values: dict) -> CashTransfer:
        return self.service.register_transfer(**values)

    # ---------------------------------------------------- gastos/ingresos
    def create_movement(self) -> CashMovement | None:
        """Abre el formulario de gasto/ingreso y lo registra si se confirma."""
        if not can_create_treasury_accounts(self.user):
            QMessageBox.warning(
                self,
                "Gasto / Ingreso",
                "No tiene permiso para crear movimientos de tesorería.",
            )
            return None
        accounts = self.service.list_accounts(include_inactive=False)
        dialog = TreasuryMovementDialog(
            accounts=accounts,
            save_callback=self._save_movement,
            parent=self,
        )
        if dialog.exec_() != QDialog.Accepted:
            return None
        self.refresh()
        return dialog.saved_movement

    def _save_movement(self, values: dict) -> CashMovement:
        return self.service.register_movement(**values)

    # ------------------------------------------------------------ anular
    def annul_selected_transfer(self) -> CashTransfer | None:
        """Anula la transferencia seleccionada en la grilla."""
        return self.annul_transfer(self._selected_transfer())

    def annul_transfer(self, transfer: CashTransfer | None) -> CashTransfer | None:
        """Pide el motivo y anula la transferencia, devolviendo el par."""
        if not can_annul_treasury(self.user):
            QMessageBox.warning(
                self,
                "Anular transferencia",
                "No tiene permiso para anular transferencias.",
            )
            return None
        if transfer is None:
            QMessageBox.warning(
                self,
                "Anular transferencia",
                "Seleccione una transferencia para anularla.",
            )
            return None
        if not transfer.is_active:
            QMessageBox.warning(
                self,
                "Anular transferencia",
                "La transferencia seleccionada ya está anulada.",
            )
            return None
        dialog = AuditReasonDialog(
            title="Anular transferencia",
            prompt=(
                "Indique el motivo de la anulación. Se generará el movimiento "
                "contrario de las dos patas y la transferencia quedará marcada "
                "como anulada."
            ),
            confirm_text="Anular transferencia",
            parent=self,
        )
        if dialog.exec_() != QDialog.Accepted:
            return None
        try:
            anulada = self.service.annul_transfer(transfer, reason=dialog.reason())
        except TreasuryError as exc:
            QMessageBox.warning(self, "Anular transferencia", str(exc))
            return None
        self.refresh()
        return anulada

    # ----------------------------------------------------------- reversar
    def reverse_selected_movement(self) -> CashMovement | None:
        """Reversa el movimiento seleccionado en la grilla."""
        return self.reverse_movement(self._selected_movement())

    def reverse_movement(self, movement) -> CashMovement | None:
        """Pide el motivo y genera el movimiento contrario del seleccionado."""
        if not can_annul_treasury(self.user):
            QMessageBox.warning(
                self,
                "Reversar movimiento",
                "No tiene permiso para reversar movimientos.",
            )
            return None
        if movement is None:
            QMessageBox.warning(
                self,
                "Reversar movimiento",
                "Seleccione un movimiento para reversarlo.",
            )
            return None
        if (
            movement.source == CashMovement.SOURCE_REVERSAL
            or movement.reversal_of_id is not None
        ):
            QMessageBox.warning(
                self,
                "Reversar movimiento",
                "No se puede reversar un movimiento de reverso.",
            )
            return None
        if (
            movement.source == CashMovement.SOURCE_TRANSFER
            or movement.transfer_id is not None
        ):
            QMessageBox.warning(
                self,
                "Reversar movimiento",
                "Es una pata de una transferencia: anule la transferencia para "
                "devolver el par completo.",
            )
            return None
        dialog = AuditReasonDialog(
            title="Reversar movimiento",
            prompt=(
                "Indique el motivo del reverso. Se generará un movimiento "
                "contrario en la misma cuenta y con la misma fecha."
            ),
            confirm_text="Reversar movimiento",
            parent=self,
        )
        if dialog.exec_() != QDialog.Accepted:
            return None
        try:
            reversal = self.service.reverse_movement(
                movement, reason=dialog.reason()
            )
        except TreasuryError as exc:
            QMessageBox.warning(self, "Reversar movimiento", str(exc))
            return None
        self.refresh()
        return reversal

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
