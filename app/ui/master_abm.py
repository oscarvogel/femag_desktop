from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

from peewee import JOIN, InterfaceError, OperationalError
from PyQt5.QtCore import QDate, QEvent, QObject, Qt
from PyQt5.QtWidgets import (
    QComboBox,
    QDateEdit,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.models.dgr import DgrLocality
from app.models.masters import (
    CLIENT_ADDRESS_TYPE_DELIVERY,
    CLIENT_ADDRESS_TYPE_FISCAL,
    CLIENT_ADDRESS_TYPE_SHARED,
    PRODUCT_KIND_LABELS,
    STOCK_ROLE_FINISHED,
    STOCK_ROLE_LABELS,
    STOCK_ROLE_RAW,
    Carrier,
    Client,
    ClientAddress,
    ClientEmail,
    Driver,
    Product,
    ProductCostHistory,
    Salesperson,
    TipoIVA,
    Truck,
    client_address_has_delivery_function,
    client_address_type_label,
    product_is_loadable,
    product_kind_label,
    stock_role_label,
)
from app.services.client_service import ClientService
from app.services.client_email_service import ClientEmailService
from app.services.client_fiscal_service import ClientFiscalError, ClientFiscalService
from app.services.whatsapp_contact_service import WhatsAppContactService
from app.services.whatsapp_phone_classifier import ESTADO_INVALIDO, clasificar_telefono
from app.services.dgr_validation import derive_city_province, is_missing_dgr_text
from app.services.account_date_rules import MAX_FUTURE_DAYS
from app.services.client_opening_balance_service import (
    ClientOpeningBalanceService,
)
from app.services.master_service import MasterService
from app.services.permission_service import PermissionService
from app.ui.client_fiscal_dialog import ClientFiscalDialog
from app.ui.combo_autocomplete import combo_current_data, enable_combo_autocomplete
from app.ui.dgr_locality_combo import create_locality_combo, selected_locality_id
from app.ui.flow_layout import FlowLayout
from app.ui.master_detail_dialogs import (
    CarrierDetailDialog,
    ClientDetailDialog,
    DriverDetailDialog,
    TruckDetailDialog,
)
from app.ui.money import configure_money_input
from app.ui.whatsapp_phone_edit_widgets import ClasificacionLabel, prefill_whatsapp
from app.ui.form_feedback import FormFeedback
from app.ui.whatsapp_phone_edit_widgets import prefill_whatsapp
from app.utils.datetime_utils import as_datetime


AUTO_ABM_TECHNICAL_DEBT = (
    "Issue #70 keeps these master screens as a minimal local PyQt adapter. "
    "They do not instantiate pyqt5libs AutoABM yet because pyqt5libs is not "
    "importable in the current validation environment and the generated ABM "
    "needs a FEMAG-specific adapter for permissions, audit services and "
    "foreign-key combo labels before it can replace this screen safely."
)


DETAIL_KIND_ROUTES = {
    "client": "clients",
    "carrier": "carriers",
    "driver": "drivers",
    "truck": "trucks",
}
DETAIL_KIND_TITLES = {
    "client": "Clientes",
    "carrier": "Transportistas",
    "driver": "Choferes",
    "truck": "Camiones",
}


@dataclass(frozen=True)
class MasterAbmConfig:
    title: str
    columns: list[str]
    rows_fn: object
    dialog_class: type[QDialog]
    new_button_name: str
    edit_button_name: str
    sort_column: int = 0
    search_placeholder: str = ""
    detail_dialog_class: type[QDialog] | None = None


def normalize_master_text(value: object) -> str:
    """Return a comparison key shared by master-table search and sorting."""
    text = unicodedata.normalize("NFKD", "" if value is None else str(value))
    return "".join(character for character in text.casefold() if character.isalnum())


def filter_and_sort_master_rows(
    rows: list[list[object]],
    *,
    query: str = "",
    sort_column: int = 0,
    descending: bool = False,
) -> list[list[object]]:
    """Filter visible row values and sort them deterministically for an ABM table."""
    normalized_query = normalize_master_text(query)
    visible_rows = [
        row
        for row in rows
        if not normalized_query
        or normalized_query in normalize_master_text(" ".join(str(value) for value in row[1:]))
    ]
    # Use the record id as the stable tie-breaker in both directions.
    visible_rows.sort(key=lambda row: row[0])
    visible_rows.sort(
        key=lambda row: normalize_master_text(
            row[sort_column + 1] if sort_column + 1 < len(row) else ""
        ),
        reverse=descending,
    )
    return visible_rows


class MasterTableController:
    """Reusable search/sort behavior for the master ABM tables."""

    def __init__(
        self,
        *,
        table: QTableWidget,
        search_input: QLineEdit,
        search_feedback: FormFeedback,
        rows_fn,
        sort_column: int = 0,
    ):
        self.table = table
        self.search_input = search_input
        self.search_feedback = search_feedback
        self.rows_fn = rows_fn
        self.sort_column = sort_column
        self.sort_order = Qt.AscendingOrder
        header = self.table.horizontalHeader()
        header.setSortIndicatorShown(True)
        header.setSortIndicator(self.sort_column, self.sort_order)
        header.sectionClicked.connect(self._toggle_sort)
        self.search_input.textChanged.connect(self.refresh)

    def _toggle_sort(self, column: int) -> None:
        if column == self.sort_column:
            self.sort_order = (
                Qt.DescendingOrder
                if self.sort_order == Qt.AscendingOrder
                else Qt.AscendingOrder
            )
        else:
            self.sort_column = column
            self.sort_order = Qt.AscendingOrder
        self.table.horizontalHeader().setSortIndicator(self.sort_column, self.sort_order)
        self.refresh()

    def selected_id(self) -> int | None:
        item = self.table.item(self.table.currentRow(), 0)
        return item.data(Qt.UserRole) if item is not None else None

    def refresh(self, *_signal_args) -> None:
        selected_id = self.selected_id()
        rows = filter_and_sort_master_rows(
            list(self.rows_fn()),
            query=self.search_input.text(),
            sort_column=self.sort_column,
            descending=self.sort_order == Qt.DescendingOrder,
        )
        self.table.setRowCount(len(rows))
        for row_index, row in enumerate(rows):
            row_id, values = row[0], row[1:]
            for column, value in enumerate(values):
                self.table.setItem(row_index, column, QTableWidgetItem(str(value)))
            if self.table.item(row_index, 0):
                self.table.item(row_index, 0).setData(Qt.UserRole, row_id)

        if rows:
            selected_row = next(
                (index for index, row in enumerate(rows) if row[0] == selected_id),
                0,
            )
            self.table.setCurrentCell(selected_row, 0)

        query = self.search_input.text().strip()
        if query and not rows:
            self.search_feedback.show_info(f"No se encontraron coincidencias para «{query}».")
        else:
            self.search_feedback.clear_message()


class _MasterActivationFilter(QObject):
    def __init__(self, table: QTableWidget, callback):
        super().__init__(table)
        self.table = table
        self.callback = callback

    def eventFilter(self, watched, event):
        if (
            watched is self.table
            and event.type() == QEvent.KeyPress
            and event.key() in (Qt.Key_Return, Qt.Key_Enter)
            and self.table.currentRow() >= 0
        ):
            self.callback()
            return True
        return False


def enable_master_activation(table: QTableWidget, callback) -> None:
    """Open a detail card with Enter or double click without editing cells."""
    table.setEditTriggers(QTableWidget.NoEditTriggers)
    table.itemDoubleClicked.connect(lambda *_args: callback())
    activation_filter = _MasterActivationFilter(table, callback)
    table.installEventFilter(activation_filter)
    table._master_activation_filter = activation_filter


def build_master_abm_page(
    *,
    config: MasterAbmConfig,
    user,
    current_user: str,
    parent=None,
) -> QWidget:
    page = _page(config.title, "ABM minimo para operar Ordenes de carga")
    layout = page.layout()
    feedback = FormFeedback(f"{config.new_button_name}Feedback")
    feedback.setToolTip(AUTO_ABM_TECHNICAL_DEBT)
    search_input = QLineEdit()
    search_input.setObjectName(f"{config.new_button_name}SearchInput")
    search_input.setClearButtonEnabled(True)
    search_input.setPlaceholderText(
        config.search_placeholder or f"Buscar {config.title.lower()}..."
    )
    search_row = QHBoxLayout()
    search_row.addWidget(QLabel("Buscar"))
    search_row.addWidget(search_input, 1)
    layout.addLayout(search_row)
    search_feedback = FormFeedback(f"{config.new_button_name}SearchFeedback")
    layout.addWidget(search_feedback)
    actions = QHBoxLayout()
    new_button = _action_button(config.new_button_name, "Nuevo")
    edit_button = _action_button(config.edit_button_name, "Editar", secondary=True)
    can_create = _can_use_menu_action(user, "Maestros", "crear", config.title)
    can_modify = _can_use_menu_action(user, "Maestros", "modificar", config.title)
    new_button.setEnabled(can_create)
    edit_button.setEnabled(can_modify)
    if not can_create:
        new_button.setToolTip("El perfil actual no permite crear este maestro.")
    if not can_modify:
        edit_button.setToolTip("El perfil actual no permite modificar este maestro.")
    actions.addWidget(new_button)
    actions.addWidget(edit_button)
    cost_button = None
    if config.title == "Productos" and PermissionService().is_administrator(user):
        cost_button = _action_button("productCostButton", "Costo / historial", secondary=True)
        actions.addWidget(cost_button)
    product_active_button = None
    if config.title == "Productos":
        product_active_button = _action_button(
            "toggleProductActiveButton", "Dar de baja", secondary=True
        )
        product_active_button.setEnabled(can_modify)
        if not can_modify:
            product_active_button.setToolTip(
                "El perfil actual no permite modificar este maestro."
            )
        actions.addWidget(product_active_button)
    actions.addStretch(1)
    layout.addLayout(actions)
    table = QTableWidget(0, len(config.columns))
    table.setObjectName(f"{config.new_button_name}Table")
    table.setHorizontalHeaderLabels(config.columns)
    table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
    table.verticalHeader().setVisible(False)
    table.setSelectionBehavior(QTableWidget.SelectRows)
    layout.addWidget(table, 1)
    layout.addWidget(feedback)

    table_controller = MasterTableController(
        table=table,
        search_input=search_input,
        search_feedback=search_feedback,
        rows_fn=config.rows_fn,
        sort_column=config.sort_column,
    )

    def open_new() -> None:
        if not can_create:
            feedback.show_warning("El perfil actual no permite crear este maestro.")
            return
        dialog = config.dialog_class(current_user=current_user, parent=parent)
        if dialog.exec_() == QDialog.Accepted:
            table_controller.refresh()
            feedback.show_success("Registro guardado.")

    def open_edit() -> None:
        if not can_modify:
            feedback.show_warning("El perfil actual no permite modificar este maestro.")
            return
        row_id = table_controller.selected_id()
        if row_id is None:
            feedback.show_warning("Seleccione un registro para editar.", focus_widget=table)
            return
        dialog = config.dialog_class(current_user=current_user, record_id=row_id, parent=parent)
        if dialog.exec_() == QDialog.Accepted:
            table_controller.refresh()
            feedback.show_success("Registro actualizado.")

    new_button.clicked.connect(open_new)
    edit_button.clicked.connect(open_edit)
    if cost_button is not None:
        def open_cost() -> None:
            row_id = table_controller.selected_id()
            if row_id is None:
                feedback.show_warning("Seleccione un producto para cargar su costo.", focus_widget=table)
                return
            dialog = ProductCostDialog(
                user=user,
                product_id=row_id,
                current_user=current_user,
                parent=parent,
            )
            if dialog.exec_() == QDialog.Accepted:
                feedback.show_success("Costo actualizado y registrado en el historial.")
        cost_button.clicked.connect(open_cost)
    if product_active_button is not None:
        def sync_product_active_button(*_signal_args) -> None:
            row_id = table_controller.selected_id()
            if row_id is None:
                product_active_button.setText("Dar de baja")
                product_active_button.setEnabled(False)
                return
            product = Product.get_by_id(row_id)
            product_active_button.setText(
                "Dar de baja" if product.active else "Reactivar"
            )
            product_active_button.setEnabled(can_modify)

        def toggle_product_active() -> None:
            row_id = table_controller.selected_id()
            if row_id is None:
                feedback.show_warning(
                    "Seleccione un producto para dar de baja o reactivar.",
                    focus_widget=table,
                )
                return
            product = Product.get_by_id(row_id)
            requested_active = not bool(product.active)
            action = "reactivar" if requested_active else "dar de baja"
            answer = QMessageBox.question(
                page,
                "Confirmar cambio de estado",
                f"¿Confirma {action} el producto «{product.name}»?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if answer != QMessageBox.Yes:
                return
            try:
                MasterService(current_user).set_product_active(
                    product, requested_active
                )
                table_controller.refresh()
                sync_product_active_button()
                status = "reactivado" if requested_active else "dado de baja"
                feedback.show_success(f"Producto {status} correctamente.")
            except Exception as exc:
                feedback.show_error(str(exc))

        product_active_button.clicked.connect(toggle_product_active)
        table.currentCellChanged.connect(sync_product_active_button)
        sync_product_active_button()
    page.master_table_controller = table_controller
    page.refresh = table_controller.refresh
    if config.detail_dialog_class is not None:
        def detail_can_edit(kind: str) -> bool:
            title = DETAIL_KIND_TITLES.get(kind)
            if title is None:
                return False
            return _can_use_menu_action(user, "Maestros", "modificar", title)

        def detail_edit(kind: str, record_id: int) -> bool:
            if not detail_can_edit(kind):
                feedback.show_warning(
                    "El perfil actual no permite modificar este maestro."
                )
                return False
            route = DETAIL_KIND_ROUTES.get(kind)
            config_for_kind = master_abm_configs().get(route) if route else None
            if config_for_kind is None:
                return False
            dialog = config_for_kind.dialog_class(
                current_user=current_user,
                record_id=record_id,
                parent=parent,
            )
            if dialog.exec_() != QDialog.Accepted:
                return False
            table_controller.refresh()
            feedback.show_success("Registro actualizado.")
            return True

        def open_detail() -> None:
            row_id = table_controller.selected_id()
            if row_id is None:
                feedback.show_warning(
                    "Seleccione un registro para ver su ficha.", focus_widget=table
                )
                return
            config.detail_dialog_class(
                current_user=current_user,
                record_id=row_id,
                parent=parent,
                user=user,
                can_edit_callback=detail_can_edit,
                edit_callback=detail_edit,
            ).exec_()
            table.setFocus()

        enable_master_activation(table, open_detail)
    table_controller.refresh()
    return page


def master_abm_configs() -> dict[str, MasterAbmConfig]:
    return {
        "clients": MasterAbmConfig(
            "Clientes",
            ["Nombre", "CUIT", "Vendedor", "WhatsApp", "Lista", "Estado"],
            _client_rows,
            ClientEntryDialog,
            "newClientButton",
            "editClientButton",
            search_placeholder="Buscar clientes por nombre o CUIT...",
            detail_dialog_class=ClientDetailDialog,
        ),
        "salespeople": MasterAbmConfig(
            "Vendedores",
            ["Nombre", "Teléfono", "WhatsApp", "Email", "Estado"],
            _salesperson_rows,
            SalespersonEntryDialog,
            "newSalespersonButton",
            "editSalespersonButton",
            search_placeholder="Buscar vendedores por nombre, teléfono o email...",
        ),
        "addresses": MasterAbmConfig(
            "Domicilios",
            ["Cliente", "Tipo", "Localidad", "Direccion", "Estado"],
            _address_rows,
            ClientAddressEntryDialog,
            "newAddressButton",
            "editAddressButton",
            search_placeholder="Buscar domicilios por cliente, ciudad o dirección...",
        ),
        "products": MasterAbmConfig(
            "Productos",
            ["Producto", "Unidad", "Peso", "Clasificación", "Rol en el stock", "Órdenes", "Revisión", "Lista 1", "Lista 2", "Lista 3", "Lista 4", "Estado"],
            _product_rows,
            ProductEntryDialog,
            "newProductButton",
            "editProductButton",
            search_placeholder="Buscar productos por nombre...",
        ),
        "vat_types": MasterAbmConfig(
            "Tipos de IVA",
            ["Nombre", "Porcentaje", "Estado"],
            _vat_type_rows,
            VatTypeEntryDialog,
            "newVatTypeButton",
            "editVatTypeButton",
            search_placeholder="Buscar tipos de IVA...",
        ),
        "drivers": MasterAbmConfig(
            "Choferes",
            ["Nombre", "Transportista", "Tractor", "Acoplado", "Estado de relación"],
            _driver_rows,
            DriverEntryDialog,
            "newDriverButton",
            "editDriverButton",
            search_placeholder="Buscar choferes por nombre o transportista...",
            detail_dialog_class=DriverDetailDialog,
        ),
        "carriers": MasterAbmConfig(
            "Transportistas",
            ["Nombre", "CUIT", "Telefono", "Estado"],
            _carrier_rows,
            CarrierEntryDialog,
            "newCarrierButton",
            "editCarrierButton",
            search_placeholder="Buscar transportistas por nombre o razón social...",
            detail_dialog_class=CarrierDetailDialog,
        ),
        "trucks": MasterAbmConfig(
            "Camiones",
            ["Patente tractor", "Patente acoplado", "Transportista", "Estado"],
            _truck_rows,
            TruckEntryDialog,
            "newTruckButton",
            "editTruckButton",
            search_placeholder="Buscar camiones por patente o transportista...",
            detail_dialog_class=TruckDetailDialog,
        ),
    }


class ClientEntryDialog(QDialog):
    def __init__(self, *, current_user: str, record_id: int | None = None, parent=None):
        super().__init__(parent)
        self.current_user = current_user
        self.record_id = record_id
        self.saved_record: Client | None = None
        self.setObjectName("clientEntryDialog")
        self.setWindowTitle("Cliente")
        self._build()
        self._load_record()

    def _build(self) -> None:
        layout = _entry_layout(self, "Cliente")
        form = QGridLayout()
        # Las extensiones agregan filas (plazo de pago, limite de despachos)
        # sobre este mismo formulario: por eso queda publicado en la instancia.
        self._form = form
        self.name_input = QLineEdit()
        self.name_input.setObjectName("clientNameInput")
        self.cuit_input = QLineEdit()
        self.cuit_input.setObjectName("clientCuitInput")
        self.iva_input = QLineEdit()
        self.iva_input.setObjectName("clientIvaInput")
        self.phone_input = QLineEdit()
        self.phone_input.setObjectName("clientPhoneInput")
        self.phone_input.setPlaceholderText("Ej.: 011 15 53088679")
        self.whatsapp_input = QLineEdit()
        self.whatsapp_input.setObjectName("clientWhatsappInput")
        self.whatsapp_input.setPlaceholderText("Ej.: 011 15 53088679")
        current_salesperson_id = None
        if self.record_id is not None:
            current = Client.get_or_none(Client.id == self.record_id)
            current_salesperson_id = current.salesperson_id if current is not None else None
        self.salesperson_combo = _combo(
            "clientSalespersonInput",
            _salesperson_options(include_id=current_salesperson_id),
            include_empty=True,
        )
        self.price_list_combo = _combo(
            "clientPriceListInput", _price_list_options(), include_empty=False
        )
        self.active_combo = _combo(
            "clientActiveInput",
            [(True, "Activo"), (False, "Inactivo")],
            include_empty=False,
        )
        form.addWidget(QLabel("Nombre"), 0, 0)
        form.addWidget(self.name_input, 0, 1)
        form.addWidget(QLabel("CUIT"), 1, 0)
        form.addWidget(self.cuit_input, 1, 1)
        form.addWidget(QLabel("IVA"), 2, 0)
        form.addWidget(self.iva_input, 2, 1)
        form.addWidget(QLabel("Telefono"), 3, 0)
        form.addWidget(self.phone_input, 3, 1)
        self.phone_classification = ClasificacionLabel()
        self.phone_classification.setObjectName("clientPhoneClassificationLabel")
        form.addWidget(self.phone_classification, 4, 1)
        form.addWidget(QLabel("WhatsApp"), 5, 0)
        form.addWidget(self.whatsapp_input, 5, 1)
        self.whatsapp_classification = ClasificacionLabel()
        self.whatsapp_classification.setObjectName("clientWhatsappClassificationLabel")
        form.addWidget(self.whatsapp_classification, 6, 1)
        form.addWidget(QLabel("Vendedor"), 7, 0)
        form.addWidget(self.salesperson_combo, 7, 1)
        form.addWidget(QLabel("Lista de precios"), 8, 0)
        form.addWidget(self.price_list_combo, 8, 1)
        form.addWidget(QLabel("Estado"), 9, 0)
        form.addWidget(self.active_combo, 9, 1)
        layout.addLayout(form)
        self.feedback = _entry_feedback(layout)
        _entry_footer(layout, self, "saveClientButton", self._save)
        self.phone_input.textChanged.connect(self._reclasificar_telefono)
        self.whatsapp_input.textChanged.connect(self._reclasificar_whatsapp)
        self._reclasificar_telefono()
        self._reclasificar_whatsapp()

    def _load_record(self) -> None:
        if self.record_id is None:
            self.iva_input.setText("RI")
            _set_combo(self.active_combo, True)
            return
        client = Client.get_by_id(self.record_id)
        self.name_input.setText(client.name)
        self.cuit_input.setText(client.cuit or "")
        self.iva_input.setText(client.iva_condition)
        self.phone_input.setText(client.phone or "")
        self.whatsapp_input.setText(prefill_whatsapp(client.whatsapp_phone))
        if client.salesperson_id is not None:
            _set_combo(self.salesperson_combo, client.salesperson_id)
        _set_combo(self.price_list_combo, client.lista_precios)
        _set_combo(self.active_combo, bool(client.active))

    def _reclasificar_telefono(self) -> None:
        self.phone_classification.mostrar(clasificar_telefono(self.phone_input.text()))

    def _reclasificar_whatsapp(self) -> None:
        self.whatsapp_classification.mostrar(
            clasificar_telefono(self.whatsapp_input.text())
        )

    def _selected_salesperson(self) -> Salesperson | None:
        salesperson_id = combo_current_data(self.salesperson_combo)
        return (
            Salesperson.get_by_id(salesperson_id)
            if salesperson_id is not None
            else None
        )

    def _save(self) -> None:
        name = self.name_input.text().strip()
        cuit = self.cuit_input.text().strip()
        iva = self.iva_input.text().strip()
        if not name or not cuit or not iva:
            focus_widget = (
                self.name_input
                if not name
                else self.cuit_input
                if not cuit
                else self.iva_input
            )
            self.feedback.show_warning(
                "Complete nombre, CUIT e IVA.", focus_widget=focus_widget
            )
            return
        telefono = self.phone_input.text().strip()
        if telefono:
            clasificacion = clasificar_telefono(telefono)
            if clasificacion.estado == ESTADO_INVALIDO:
                self.feedback.show_warning(
                    f"El teléfono no es válido: {clasificacion.motivo}.",
                    focus_widget=self.phone_input,
                )
                return
        whatsapp = self.whatsapp_input.text().strip()
        try:
            WhatsAppContactService(self.current_user).normalizar(whatsapp)
        except ValueError as exc:
            self.feedback.show_warning(str(exc), focus_widget=self.whatsapp_input)
            return

        try:
            salesperson = self._selected_salesperson()
            service = ClientService(self.current_user)
            if self.record_id is None:
                self.saved_record = service.create_client(
                    name,
                    cuit,
                    iva,
                    phone=telefono or None,
                    lista_precios=int(self.price_list_combo.currentData() or 1),
                    salesperson=salesperson,
                )
            else:
                client = Client.get_by_id(self.record_id)
                client.name = name
                client.cuit = cuit
                client.iva_condition = iva
                client.lista_precios = int(self.price_list_combo.currentData() or 1)
                requested_active = bool(self.active_combo.currentData())
                client.save()
                service.set_phone(client, telefono)
                service.set_salesperson(client, salesperson)
                service.set_active(client, requested_active)
                self.saved_record = client
            WhatsAppContactService(self.current_user).set_client_whatsapp_phone(
                self.saved_record, whatsapp
            )
            self._save_extra_fields(self.saved_record)
            self.accept()
        except Exception as exc:
            self.feedback.show_error(str(exc))

    def _save_extra_fields(self, client) -> None:
        """Hook para las extensiones que agregan campos al cliente (#256/#928)."""


class ClientEmailEntryDialog(QDialog):
    def __init__(
        self,
        *,
        current_user: str,
        client_id: int,
        record_id: int | None = None,
        parent=None,
    ):
        super().__init__(parent)
        self.current_user = current_user
        self.client = Client.get_by_id(client_id)
        self.record_id = record_id
        self.saved_record = None
        self.setObjectName("clientEmailEntryDialog")
        self.setWindowTitle("Email de contacto")
        self._build()
        self._load_record()

    def _build(self) -> None:
        layout = _entry_layout(self, f"Email - {self.client.name}")
        form = QGridLayout()
        self.email_input = QLineEdit()
        self.email_input.setObjectName("clientContactEmailInput")
        self.label_input = QLineEdit()
        self.label_input.setObjectName("clientContactEmailLabelInput")
        self.primary_combo = _combo(
            "clientContactEmailPrimaryInput",
            [(False, "No"), (True, "Si")],
            include_empty=False,
        )
        self.active_combo = _combo(
            "clientContactEmailActiveInput",
            [(True, "Activo"), (False, "Inactivo")],
            include_empty=False,
        )
        self.observations_input = QLineEdit()
        self.observations_input.setObjectName("clientContactEmailObservationsInput")
        form.addWidget(QLabel("Email"), 0, 0)
        form.addWidget(self.email_input, 0, 1)
        form.addWidget(QLabel("Etiqueta"), 1, 0)
        form.addWidget(self.label_input, 1, 1)
        form.addWidget(QLabel("Principal"), 2, 0)
        form.addWidget(self.primary_combo, 2, 1)
        form.addWidget(QLabel("Estado"), 3, 0)
        form.addWidget(self.active_combo, 3, 1)
        form.addWidget(QLabel("Observaciones"), 4, 0)
        form.addWidget(self.observations_input, 4, 1)
        layout.addLayout(form)
        self.feedback = _entry_feedback(layout)
        _entry_footer(layout, self, "saveClientContactEmailButton", self._save)

    def _load_record(self) -> None:
        if self.record_id is None:
            return
        row = ClientEmail.get_by_id(self.record_id)
        self.email_input.setText(row.email)
        self.label_input.setText(row.label or "")
        _set_combo(self.primary_combo, row.is_primary)
        _set_combo(self.active_combo, row.active)
        self.observations_input.setText(row.observations or "")

    def _save(self) -> None:
        service = ClientEmailService(self.current_user)
        values = {
            "email": self.email_input.text(),
            "label": self.label_input.text(),
            "is_primary": bool(self.primary_combo.currentData()),
            "active": bool(self.active_combo.currentData()),
            "observations": self.observations_input.text(),
        }
        try:
            if self.record_id is None:
                self.saved_record = service.create(client=self.client, **values)
            else:
                self.saved_record = service.update(
                    ClientEmail.get_by_id(self.record_id), **values
                )
            self.accept()
        except Exception as exc:
            self.feedback.show_error(str(exc), focus_widget=self.email_input)


class ClientOpeningBalanceDialog(QDialog):
    def __init__(self, *, current_user: str, client_id: int, parent=None):
        super().__init__(parent)
        self.current_user = current_user
        self.client = Client.get_by_id(client_id)
        self.saved_movement = None
        self.setObjectName("clientOpeningBalanceDialog")
        self.setWindowTitle("Saldo inicial")
        self._build()

    def _build(self) -> None:
        layout = _entry_layout(self, f"Saldo inicial - {self.client.name}")
        form = QGridLayout()
        self.type_input = _combo(
            "clientOpeningBalanceTypeInput",
            [
                (ClientOpeningBalanceService.TYPE_DEBIT, "Débito (el cliente debe)"),
                (ClientOpeningBalanceService.TYPE_CREDIT, "Crédito (a favor del cliente)"),
            ],
            include_empty=False,
        )
        self.amount_input = QDoubleSpinBox()
        self.amount_input.setObjectName("clientOpeningBalanceAmountInput")
        configure_money_input(self.amount_input, minimum=0.01)
        self.currency_input = QComboBox()
        self.currency_input.setObjectName("clientOpeningBalanceCurrencyInput")
        self.currency_input.setEditable(True)
        self.currency_input.addItems(["ARS", "USD"])
        self.date_input = QDateEdit(QDate.currentDate())
        self.date_input.setObjectName("clientOpeningBalanceDateInput")
        self.date_input.setCalendarPopup(True)
        self.date_input.setDisplayFormat("dd/MM/yyyy")
        self.date_input.setMaximumDate(QDate.currentDate().addDays(MAX_FUTURE_DAYS))
        form.addWidget(QLabel("Tipo"), 0, 0)
        form.addWidget(self.type_input, 0, 1)
        form.addWidget(QLabel("Importe"), 1, 0)
        form.addWidget(self.amount_input, 1, 1)
        form.addWidget(QLabel("Moneda"), 2, 0)
        form.addWidget(self.currency_input, 2, 1)
        form.addWidget(QLabel("Fecha"), 3, 0)
        form.addWidget(self.date_input, 3, 1)
        layout.addLayout(form)
        self.feedback = _entry_feedback(layout)
        _entry_footer(layout, self, "saveClientOpeningBalanceButton", self._save)

    def _save(self) -> None:
        try:
            self.saved_movement = ClientOpeningBalanceService(self.current_user).register(
                client=self.client,
                amount=self.amount_input.value(),
                balance_type=self.type_input.currentData(),
                currency=self.currency_input.currentText(),
                movement_date=self.date_input.date().toPyDate(),
            )
            self.accept()
        except Exception as exc:
            self.feedback.show_error(str(exc), focus_widget=self.amount_input)


class ClientEmailsDialog(QDialog):
    def __init__(self, *, current_user: str, client_id: int, parent=None):
        super().__init__(parent)
        self.current_user = current_user
        self.client = Client.get_by_id(client_id)
        self.setObjectName("clientEmailsDialog")
        self.setWindowTitle(f"Emails - {self.client.name}")
        self.resize(840, 430)
        self._build()
        self.refresh()

    def _build(self) -> None:
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(f"Emails de contacto - {self.client.name}"))
        actions = QHBoxLayout()
        self.add_button = _action_button("addClientEmailButton", "Agregar")
        self.edit_button = _action_button("editClientEmailButton", "Editar", secondary=True)
        self.toggle_button = _action_button(
            "toggleClientEmailButton", "Activar/Desactivar", secondary=True
        )
        self.primary_button = _action_button(
            "setPrimaryClientEmailButton", "Marcar principal", secondary=True
        )
        for button in (
            self.add_button,
            self.edit_button,
            self.toggle_button,
            self.primary_button,
        ):
            actions.addWidget(button)
        actions.addStretch(1)
        layout.addLayout(actions)
        self.table = QTableWidget(0, 5)
        self.table.setObjectName("clientEmailsTable")
        self.table.setHorizontalHeaderLabels(
            ["Email", "Etiqueta", "Principal", "Estado", "Observaciones"]
        )
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        layout.addWidget(self.table, 1)
        self.feedback = FormFeedback("clientEmailsFeedback")
        layout.addWidget(self.feedback)
        close_button = QPushButton("Cerrar")
        close_button.clicked.connect(self.accept)
        layout.addWidget(close_button)
        self.add_button.clicked.connect(self._add)
        self.edit_button.clicked.connect(self._edit)
        self.toggle_button.clicked.connect(self._toggle)
        self.primary_button.clicked.connect(self._set_primary)

    def _selected(self) -> ClientEmail | None:
        item = self.table.item(self.table.currentRow(), 0)
        if item is None:
            return None
        return ClientEmail.get_or_none(ClientEmail.id == item.data(Qt.UserRole))

    def refresh(self) -> None:
        rows = list(
            ClientEmail.select()
            .where(ClientEmail.client == self.client)
            .order_by(ClientEmail.is_primary.desc(), ClientEmail.id)
        )
        self.table.setRowCount(len(rows))
        for row_index, row in enumerate(rows):
            values = (
                row.email,
                row.label or "",
                "Si" if row.is_primary else "No",
                "Activo" if row.active else "Inactivo",
                row.observations or "",
            )
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                if column == 0:
                    item.setData(Qt.UserRole, row.id)
                self.table.setItem(row_index, column, item)
        if rows:
            self.table.setCurrentCell(0, 0)

    def _add(self) -> None:
        dialog = ClientEmailEntryDialog(
            current_user=self.current_user,
            client_id=self.client.id,
            parent=self,
        )
        if dialog.exec_() == QDialog.Accepted:
            self.refresh()
            self.feedback.show_success("Email agregado.")

    def _edit(self) -> None:
        row = self._selected()
        if row is None:
            self.feedback.show_warning("Seleccione un email para editar.", focus_widget=self.table)
            return
        dialog = ClientEmailEntryDialog(
            current_user=self.current_user,
            client_id=self.client.id,
            record_id=row.id,
            parent=self,
        )
        if dialog.exec_() == QDialog.Accepted:
            self.refresh()
            self.feedback.show_success("Email actualizado.")

    def _toggle(self) -> None:
        row = self._selected()
        if row is None:
            self.feedback.show_warning("Seleccione un email.", focus_widget=self.table)
            return
        ClientEmailService(self.current_user).toggle_active(row)
        self.refresh()
        self.feedback.show_success("Estado actualizado.")

    def _set_primary(self) -> None:
        row = self._selected()
        if row is None:
            self.feedback.show_warning("Seleccione un email.", focus_widget=self.table)
            return
        try:
            ClientEmailService(self.current_user).set_primary(row)
            self.refresh()
            self.feedback.show_success("Email principal actualizado.")
        except Exception as exc:
            self.feedback.show_error(str(exc), focus_widget=self.table)


class ClientAddressEntryDialog(QDialog):
    def __init__(
        self,
        *,
        current_user: str,
        record_id: int | None = None,
        client_id: int | None = None,
        prefill_address: str = "",
        is_primary: bool | None = None,
        parent=None,
    ):
        super().__init__(parent)
        self.current_user = current_user
        self.record_id = record_id
        self.client_id = client_id
        # La orden de carga ofrece dar de alta el destino que el operador escribio y no
        # existe (#658). La calle ya esta escrita: no se le pide retipearla.
        self.prefill_address = prefill_address
        # `None` mantiene la regla del ABM (un domicilio de entrega es el principal).
        # Cuando el llamador ya pregunto al operador, manda su respuesta (#665).
        self.is_primary = is_primary
        self.saved_record: ClientAddress | None = None
        self.setObjectName("clientAddressEntryDialog")
        self.setWindowTitle("Domicilio")
        self._build()
        self._load_record()

    def _build(self) -> None:
        layout = _entry_layout(self, "Domicilio")
        form = QGridLayout()
        self.client_combo = _combo("addressClientInput", _client_options())
        self.type_combo = _combo(
            "addressTypeInput",
            [
                (CLIENT_ADDRESS_TYPE_DELIVERY, client_address_type_label(CLIENT_ADDRESS_TYPE_DELIVERY)),
                (CLIENT_ADDRESS_TYPE_FISCAL, client_address_type_label(CLIENT_ADDRESS_TYPE_FISCAL)),
                (CLIENT_ADDRESS_TYPE_SHARED, client_address_type_label(CLIENT_ADDRESS_TYPE_SHARED)),
            ],
            include_empty=False,
        )
        self.province_input = QLineEdit()
        self.province_input.setObjectName("addressProvinceInput")
        self.city_input = QLineEdit()
        self.city_input.setObjectName("addressCityInput")
        self.street_input = QLineEdit()
        self.street_input.setObjectName("addressStreetInput")
        self.locality_combo = create_locality_combo(
            object_name="addressLocalityInput"
        )
        self.locality_combo.currentIndexChanged.connect(self._apply_locality)
        self.active_combo = _combo("addressActiveInput", [(True, "Activo"), (False, "Inactivo")], include_empty=False)
        form.addWidget(QLabel("Cliente"), 0, 0)
        form.addWidget(self.client_combo, 0, 1)
        form.addWidget(QLabel("Tipo"), 1, 0)
        form.addWidget(self.type_combo, 1, 1)
        form.addWidget(QLabel("Localidad DGR"), 2, 0)
        form.addWidget(self.locality_combo, 2, 1)
        form.addWidget(QLabel("Provincia"), 3, 0)
        form.addWidget(self.province_input, 3, 1)
        form.addWidget(QLabel("Ciudad"), 4, 0)
        form.addWidget(self.city_input, 4, 1)
        form.addWidget(QLabel("Direccion"), 5, 0)
        form.addWidget(self.street_input, 5, 1)
        form.addWidget(QLabel("Estado"), 6, 0)
        form.addWidget(self.active_combo, 6, 1)
        layout.addLayout(form)
        self.feedback = _entry_feedback(layout)
        _entry_footer(layout, self, "saveAddressButton", self._save)

    def _apply_locality(self) -> None:
        locality_id = selected_locality_id(self.locality_combo)
        if locality_id is None:
            return
        locality = DgrLocality.get_or_none(DgrLocality.id == locality_id)
        if locality is None:
            return
        city, province = derive_city_province(locality)
        if is_missing_dgr_text(self.city_input.text()) and city:
            self.city_input.setText(city)
        if is_missing_dgr_text(self.province_input.text()) and province:
            self.province_input.setText(province)

    def _load_record(self) -> None:
        if self.record_id is not None:
            address = ClientAddress.get_by_id(self.record_id)
            _set_combo(self.client_combo, address.client.id)
            _set_combo(self.type_combo, address.address_type)
            _set_combo(self.active_combo, address.active)
            if address.locality_id is not None:
                _set_combo(self.locality_combo, address.locality_id)
            self.province_input.setText(address.province)
            self.city_input.setText(address.city)
            self.street_input.setText(address.address)
            self._apply_locality()
            return
        if self.client_id is not None:
            _set_combo(self.client_combo, self.client_id)
        if self.prefill_address:
            self.street_input.setText(self.prefill_address)
        self._apply_locality()

    def _save(self) -> None:
        client_id = self.client_combo.currentData()
        province = self.province_input.text().strip()
        city = self.city_input.text().strip()
        street = self.street_input.text().strip()
        if (
            client_id is None
            or is_missing_dgr_text(province)
            or is_missing_dgr_text(city)
            or is_missing_dgr_text(street)
        ):
            focus_widget = (
                self.client_combo
                if client_id is None
                else self.province_input
                if is_missing_dgr_text(province)
                else self.city_input
                if is_missing_dgr_text(city)
                else self.street_input
            )
            self.feedback.show_warning(
                "Complete cliente, provincia, ciudad y direccion (no se acepta "
                "'Sin especificar').",
                focus_widget=focus_widget,
            )
            return
        locality_id = selected_locality_id(self.locality_combo)
        locality = (
            DgrLocality.get_or_none(DgrLocality.id == locality_id)
            if locality_id is not None
            else None
        )
        if locality_id is not None and locality is None:
            self.feedback.show_warning(
                "La localidad DGR seleccionada ya no existe.",
                focus_widget=self.locality_combo,
            )
            return
        try:
            client = Client.get_by_id(client_id)
            address_type = self.type_combo.currentData() or "entrega"
            if self.record_id is None:
                self.saved_record = ClientService(self.current_user).add_address(
                    client,
                    address_type,
                    province,
                    city,
                    street,
                    is_primary=(
                        client_address_has_delivery_function(address_type)
                        if self.is_primary is None
                        else bool(self.is_primary)
                    ),
                    locality=locality,
                )
            else:
                address = ClientAddress.get_by_id(self.record_id)
                locality_kwargs = {}
                if locality_id is not None or address.locality_id is None:
                    locality_kwargs["locality"] = locality
                self.saved_record = ClientService(self.current_user).update_address(
                    address,
                    client=client,
                    address_type=address_type,
                    province=province,
                    city=city,
                    address=street,
                    active=bool(self.active_combo.currentData()),
                    **locality_kwargs,
                )
            self.accept()
        except Exception as exc:
            self.feedback.show_error(str(exc))


class SalespersonEntryDialog(QDialog):
    def __init__(self, *, current_user: str, record_id: int | None = None, parent=None):
        super().__init__(parent)
        self.current_user = current_user
        self.record_id = record_id
        self.saved_record: Salesperson | None = None
        self.setObjectName("salespersonEntryDialog")
        self.setWindowTitle("Vendedor")
        self._build()
        self._load_record()

    def _build(self) -> None:
        layout = _entry_layout(self, "Vendedor")
        form = QGridLayout()
        self.name_input = QLineEdit()
        self.name_input.setObjectName("salespersonNameInput")
        self.phone_input = QLineEdit()
        self.phone_input.setObjectName("salespersonPhoneInput")
        self.whatsapp_input = QLineEdit()
        self.whatsapp_input.setObjectName("salespersonWhatsappInput")
        self.whatsapp_input.setPlaceholderText("Ej.: 011 15 53088679")
        self.email_input = QLineEdit()
        self.email_input.setObjectName("salespersonEmailInput")
        self.email_input.setPlaceholderText("correo@ejemplo.com")
        self.observations_input = QLineEdit()
        self.observations_input.setObjectName("salespersonObservationsInput")
        self.active_combo = _combo(
            "salespersonActiveInput",
            [(True, "Activo"), (False, "Inactivo")],
            include_empty=False,
        )
        form.addWidget(QLabel("Nombre"), 0, 0)
        form.addWidget(self.name_input, 0, 1)
        form.addWidget(QLabel("Teléfono"), 1, 0)
        form.addWidget(self.phone_input, 1, 1)
        form.addWidget(QLabel("WhatsApp"), 2, 0)
        form.addWidget(self.whatsapp_input, 2, 1)
        form.addWidget(QLabel("Email"), 3, 0)
        form.addWidget(self.email_input, 3, 1)
        form.addWidget(QLabel("Observaciones"), 4, 0)
        form.addWidget(self.observations_input, 4, 1)
        form.addWidget(QLabel("Estado"), 5, 0)
        form.addWidget(self.active_combo, 5, 1)
        layout.addLayout(form)
        self.feedback = _entry_feedback(layout)
        _entry_footer(layout, self, "saveSalespersonButton", self._save)

    def _load_record(self) -> None:
        if self.record_id is None:
            _set_combo(self.active_combo, True)
            return
        salesperson = Salesperson.get_by_id(self.record_id)
        self.name_input.setText(salesperson.name)
        self.phone_input.setText(salesperson.phone or "")
        # Se precarga la forma internacional: el valor guardado no tiene "+" y
        # el clasificador solo lo reconoce si el texto empieza con "+".
        self.whatsapp_input.setText(prefill_whatsapp(salesperson.whatsapp_phone))
        self.email_input.setText(salesperson.email or "")
        self.observations_input.setText(salesperson.observations or "")
        _set_combo(self.active_combo, bool(salesperson.active))

    def _save(self) -> None:
        try:
            service = MasterService(self.current_user)
            values = {
                "phone": self.phone_input.text(),
                "whatsapp_phone": self.whatsapp_input.text(),
                "email": self.email_input.text(),
                "observations": self.observations_input.text(),
                "active": bool(self.active_combo.currentData()),
            }
            if self.record_id is None:
                self.saved_record = service.create_salesperson(
                    self.name_input.text(), **values
                )
            else:
                self.saved_record = service.update_salesperson(
                    Salesperson.get_by_id(self.record_id),
                    self.name_input.text(),
                    **values,
                )
            self.accept()
        except Exception as exc:
            self.feedback.show_error(str(exc), focus_widget=self.name_input)


class CarrierEntryDialog(QDialog):
    def __init__(self, *, current_user: str, record_id: int | None = None, parent=None):
        super().__init__(parent)
        self.current_user = current_user
        self.record_id = record_id
        self.saved_record: Carrier | None = None
        self.setObjectName("carrierEntryDialog")
        self.setWindowTitle("Transportista")
        self._build()
        self._load_record()

    def _build(self) -> None:
        layout = _entry_layout(self, "Transportista")
        form = QGridLayout()
        self.name_input = QLineEdit()
        self.name_input.setObjectName("carrierNameInput")
        self.cuit_input = QLineEdit()
        self.cuit_input.setObjectName("carrierCuitInput")
        self.phone_input = QLineEdit()
        self.phone_input.setObjectName("carrierPhoneInput")
        self.locality_combo = create_locality_combo(
            object_name="carrierLocalityInput", include_empty=True
        )
        self.fiscal_address_input = QLineEdit()
        self.fiscal_address_input.setObjectName("carrierFiscalAddressInput")
        self.fiscal_address_input.setPlaceholderText(
            "El que figura en Rentas: es el que va al F150"
        )
        self.address_input = QLineEdit()
        self.address_input.setObjectName("carrierAddressInput")
        self.address_input.setPlaceholderText(
            "Respaldo: se usa en el F150 si no hay domicilio fiscal (Rentas)"
        )
        form.addWidget(QLabel("Nombre"), 0, 0)
        form.addWidget(self.name_input, 0, 1)
        form.addWidget(QLabel("CUIT"), 1, 0)
        form.addWidget(self.cuit_input, 1, 1)
        form.addWidget(QLabel("Telefono"), 2, 0)
        form.addWidget(self.phone_input, 2, 1)
        form.addWidget(QLabel("Localidad DGR"), 3, 0)
        form.addWidget(self.locality_combo, 3, 1)
        form.addWidget(QLabel("Domicilio fiscal (Rentas)"), 4, 0)
        form.addWidget(self.fiscal_address_input, 4, 1)
        form.addWidget(QLabel("Domicilio"), 5, 0)
        form.addWidget(self.address_input, 5, 1)
        layout.addLayout(form)
        self.feedback = _entry_feedback(layout)
        _entry_footer(layout, self, "saveCarrierButton", self._save)

    def _load_record(self) -> None:
        if self.record_id is None:
            return
        carrier = Carrier.get_by_id(self.record_id)
        self.name_input.setText(carrier.name)
        self.cuit_input.setText(carrier.cuit or "")
        self.phone_input.setText(carrier.phone or "")
        if carrier.locality_id is not None:
            _set_combo(self.locality_combo, carrier.locality_id)
        self.fiscal_address_input.setText(carrier.fiscal_address or "")
        self.address_input.setText(carrier.address or "")

    def _save(self) -> None:
        name = self.name_input.text().strip()
        if not name:
            self.feedback.show_warning(
                "Complete el nombre del transportista.", focus_widget=self.name_input
            )
            return
        locality_id = selected_locality_id(self.locality_combo)
        locality = (
            DgrLocality.get_or_none(DgrLocality.id == locality_id)
            if locality_id is not None
            else None
        )
        if locality_id is not None and locality is None:
            self.feedback.show_warning(
                "La localidad DGR seleccionada ya no existe.",
                focus_widget=self.locality_combo,
            )
            return
        try:
            if self.record_id is None:
                self.saved_record = MasterService(self.current_user).create_carrier(
                    name,
                    cuit=self.cuit_input.text().strip() or None,
                    phone=self.phone_input.text().strip() or None,
                    address=self.address_input.text().strip() or None,
                    fiscal_address=self.fiscal_address_input.text().strip() or None,
                    locality=locality,
                )
            else:
                carrier = Carrier.get_by_id(self.record_id)
                carrier.name = name
                carrier.cuit = self.cuit_input.text().strip() or None
                carrier.phone = self.phone_input.text().strip() or None
                carrier.address = self.address_input.text().strip() or None
                carrier.fiscal_address = self.fiscal_address_input.text().strip() or None
                carrier.locality = locality
                carrier.save()
                self.saved_record = carrier
            self.accept()
        except Exception as exc:
            self.feedback.show_error(str(exc))


class DriverEntryDialog(QDialog):
    def __init__(self, *, current_user: str, record_id: int | None = None, parent=None):
        super().__init__(parent)
        self.current_user = current_user
        self.record_id = record_id
        self.saved_record: Driver | None = None
        self.setObjectName("driverEntryDialog")
        self.setWindowTitle("Chofer")
        self._build()
        self._load_record()

    def _build(self) -> None:
        layout = _entry_layout(self, "Chofer")
        form = QGridLayout()
        self.carrier_combo = _combo("driverCarrierInput", _carrier_options())
        self.usual_truck_combo = _combo("driverUsualTruckInput", _truck_master_options())
        self.name_input = QLineEdit()
        self.name_input.setObjectName("driverNameInput")
        self.cuit_input = QLineEdit()
        self.cuit_input.setObjectName("driverCuitInput")
        self.document_input = QLineEdit()
        self.document_input.setObjectName("driverDocumentInput")
        self.phone_input = QLineEdit()
        self.phone_input.setObjectName("driverPhoneInput")
        self.locality_combo = create_locality_combo(
            object_name="driverLocalityInput", include_empty=True
        )
        self.fiscal_address_input = QLineEdit()
        self.fiscal_address_input.setObjectName("driverFiscalAddressInput")
        self.fiscal_address_input.setPlaceholderText(
            "El que figura en Rentas: es el que va al F150"
        )
        self.address_input = QLineEdit()
        self.address_input.setObjectName("driverAddressInput")
        self.address_input.setPlaceholderText(
            "Respaldo: se usa en el F150 si no hay domicilio fiscal (Rentas)"
        )
        form.addWidget(QLabel("Transportista"), 0, 0)
        form.addWidget(self.carrier_combo, 0, 1)
        form.addWidget(QLabel("Nombre"), 1, 0)
        form.addWidget(self.name_input, 1, 1)
        form.addWidget(QLabel("Camión habitual"), 2, 0)
        form.addWidget(self.usual_truck_combo, 2, 1)
        form.addWidget(QLabel("CUIT"), 3, 0)
        form.addWidget(self.cuit_input, 3, 1)
        form.addWidget(QLabel("Documento"), 4, 0)
        form.addWidget(self.document_input, 4, 1)
        form.addWidget(QLabel("Telefono"), 5, 0)
        form.addWidget(self.phone_input, 5, 1)
        form.addWidget(QLabel("Localidad DGR"), 6, 0)
        form.addWidget(self.locality_combo, 6, 1)
        form.addWidget(QLabel("Domicilio fiscal (Rentas)"), 7, 0)
        form.addWidget(self.fiscal_address_input, 7, 1)
        form.addWidget(QLabel("Domicilio"), 8, 0)
        form.addWidget(self.address_input, 8, 1)
        layout.addLayout(form)
        self.feedback = _entry_feedback(layout)
        _entry_footer(layout, self, "saveDriverButton", self._save)
        self.carrier_combo.currentIndexChanged.connect(self._refresh_truck_options)

    def _refresh_truck_options(self) -> None:
        current_truck_id = self.usual_truck_combo.currentData()
        carrier_id = combo_current_data(self.carrier_combo)
        _fill_combo(
            self.usual_truck_combo,
            _truck_master_options(carrier_id),
            include_empty=True,
        )
        if current_truck_id is not None:
            _set_combo(self.usual_truck_combo, current_truck_id)

    def _load_record(self) -> None:
        if self.record_id is None:
            return
        driver = Driver.get_by_id(self.record_id)
        if driver.carrier_id is not None:
            _set_combo(self.carrier_combo, driver.carrier_id)
        self._refresh_truck_options()
        if driver.usual_truck_id is not None:
            _set_combo(self.usual_truck_combo, driver.usual_truck_id)
        self.name_input.setText(driver.name)
        self.cuit_input.setText(driver.cuit or "")
        self.document_input.setText(driver.document or "")
        self.phone_input.setText(driver.phone or "")
        if driver.locality_id is not None:
            _set_combo(self.locality_combo, driver.locality_id)
        self.fiscal_address_input.setText(driver.fiscal_address or "")
        self.address_input.setText(driver.address or "")

    def _save(self) -> None:
        carrier_id = combo_current_data(self.carrier_combo)
        name = self.name_input.text().strip()
        if carrier_id is None or not name:
            focus_widget = self.carrier_combo if carrier_id is None else self.name_input
            self.feedback.show_warning(
                "Complete transportista y nombre del chofer.", focus_widget=focus_widget
            )
            return
        locality_id = selected_locality_id(self.locality_combo)
        locality = (
            DgrLocality.get_or_none(DgrLocality.id == locality_id)
            if locality_id is not None
            else None
        )
        if locality_id is not None and locality is None:
            self.feedback.show_warning(
                "La localidad DGR seleccionada ya no existe.",
                focus_widget=self.locality_combo,
            )
            return
        try:
            carrier = Carrier.get_by_id(carrier_id)
            usual_truck_id = self.usual_truck_combo.currentData()
            usual_truck = Truck.get_by_id(usual_truck_id) if usual_truck_id is not None else None
            if usual_truck is not None and usual_truck.carrier_id not in {None, carrier.id}:
                self.feedback.show_error(
                    "El camión habitual pertenece a otro transportista.",
                    focus_widget=self.usual_truck_combo,
                )
                return
            if self.record_id is None:
                self.saved_record = MasterService(self.current_user).create_driver(
                    name,
                    carrier=carrier,
                    usual_truck=usual_truck,
                    cuit=self.cuit_input.text().strip() or None,
                    document=self.document_input.text().strip() or None,
                    phone=self.phone_input.text().strip() or None,
                    address=self.address_input.text().strip() or None,
                    fiscal_address=self.fiscal_address_input.text().strip() or None,
                    locality=locality,
                )
            else:
                driver = Driver.get_by_id(self.record_id)
                driver.name = name
                driver.carrier = carrier
                driver.usual_truck = usual_truck
                driver.cuit = self.cuit_input.text().strip() or None
                driver.document = self.document_input.text().strip() or None
                driver.phone = self.phone_input.text().strip() or None
                driver.address = self.address_input.text().strip() or None
                driver.fiscal_address = self.fiscal_address_input.text().strip() or None
                driver.locality = locality
                driver.save()
                self.saved_record = driver
            self.accept()
        except Exception as exc:
            self.feedback.show_error(str(exc))


class TruckEntryDialog(QDialog):
    def __init__(self, *, current_user: str, record_id: int | None = None, parent=None):
        super().__init__(parent)
        self.current_user = current_user
        self.record_id = record_id
        self.saved_record: Truck | None = None
        self.setObjectName("truckEntryDialog")
        self.setWindowTitle("Camion")
        self._build()
        self._load_record()

    def _build(self) -> None:
        layout = _entry_layout(self, "Camion / patente")
        form = QGridLayout()
        self.carrier_combo = _combo("truckCarrierInput", _carrier_options())
        self.domain_input = QLineEdit()
        self.domain_input.setObjectName("truckDomainInput")
        self.trailer_domain_input = QLineEdit()
        self.trailer_domain_input.setObjectName("truckTrailerDomainInput")
        self.active_combo = _combo("truckActiveInput", [(True, "Activo"), (False, "Inactivo")], include_empty=False)
        form.addWidget(QLabel("Transportista"), 0, 0)
        form.addWidget(self.carrier_combo, 0, 1)
        form.addWidget(QLabel("Patente"), 1, 0)
        form.addWidget(self.domain_input, 1, 1)
        form.addWidget(QLabel("Patente acoplado"), 2, 0)
        form.addWidget(self.trailer_domain_input, 2, 1)
        form.addWidget(QLabel("Estado"), 3, 0)
        form.addWidget(self.active_combo, 3, 1)
        layout.addLayout(form)
        self.feedback = _entry_feedback(layout)
        _entry_footer(layout, self, "saveTruckButton", self._save)

    def _load_record(self) -> None:
        if self.record_id is None:
            return
        truck = Truck.get_by_id(self.record_id)
        if truck.carrier_id is not None:
            _set_combo(self.carrier_combo, truck.carrier_id)
        self.domain_input.setText(truck.domain)
        self.trailer_domain_input.setText(truck.trailer_domain or "")
        _set_combo(self.active_combo, truck.active)

    def _save(self) -> None:
        carrier_id = self.carrier_combo.currentData()
        domain = _normalize_domain(self.domain_input.text())
        trailer_domain = _normalize_domain(self.trailer_domain_input.text()) or None
        if carrier_id is None and not _carrier_options():
            self.feedback.show_warning(
                "Debe cargar un transportista antes de crear un camión.",
                focus_widget=self.carrier_combo,
            )
            return
        if carrier_id is None or not domain:
            focus_widget = self.carrier_combo if carrier_id is None else self.domain_input
            self.feedback.show_warning(
                "Complete transportista y patente.", focus_widget=focus_widget
            )
            return
        try:
            carrier = Carrier.get_by_id(carrier_id)
            if self.record_id is None:
                self.saved_record = MasterService(self.current_user).create_truck(
                    domain,
                    carrier=carrier,
                    trailer_domain=trailer_domain,
                )
            else:
                truck = Truck.get_by_id(self.record_id)
                truck.domain = domain
                truck.trailer_domain = trailer_domain
                truck.carrier = carrier
                truck.active = bool(self.active_combo.currentData())
                truck.save()
                self.saved_record = truck
            self.accept()
        except Exception as exc:
            self.feedback.show_error(str(exc))


class ProductCostDialog(QDialog):
    def __init__(self, *, user, product_id: int, current_user: str, parent=None):
        super().__init__(parent)
        PermissionService().require_administrator(user)
        self.user = user
        self.product = Product.get_by_id(product_id)
        self.current_user = current_user
        self.setObjectName("productCostDialog")
        self.setWindowTitle("Costo del producto")
        self.setMinimumSize(720, 520)
        self.resize(820, 600)
        layout = _entry_layout(self, f"Costo · {self.product.name}")
        form = QGridLayout()
        current = QLabel(
            _money_text(float(self.product.costo_unitario))
            if self.product.costo_unitario is not None
            else "Costo no informado"
        )
        current.setObjectName("productCurrentCostLabel")
        self.cost_input = QLineEdit()
        self.cost_input.setObjectName("productCostInput")
        self.cost_input.setPlaceholderText("Ej.: 1180,5000")
        if self.product.costo_unitario is not None:
            self.cost_input.setText(str(self.product.costo_unitario))
        self.reason_input = QLineEdit()
        self.reason_input.setObjectName("productCostReasonInput")
        self.reason_input.setPlaceholderText("Motivo / referencia del cambio")
        form.addWidget(QLabel("Costo vigente"), 0, 0)
        form.addWidget(current, 0, 1)
        form.addWidget(QLabel("Nuevo costo"), 1, 0)
        form.addWidget(self.cost_input, 1, 1)
        form.addWidget(QLabel("Motivo"), 2, 0)
        form.addWidget(self.reason_input, 2, 1)
        layout.addLayout(form)

        history_title = QLabel("Historial de costos")
        history_title.setObjectName("sectionTitle")
        layout.addWidget(history_title)
        self.history_table = QTableWidget(0, 4)
        self.history_table.setObjectName("productCostHistoryTable")
        self.history_table.setHorizontalHeaderLabels(["Fecha", "Costo anterior", "Costo nuevo", "Usuario"])
        self.history_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.history_table.verticalHeader().setVisible(False)
        self.history_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.history_table.setMinimumHeight(220)
        history_header = self.history_table.horizontalHeader()
        history_header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        history_header.setSectionResizeMode(1, QHeaderView.Stretch)
        history_header.setSectionResizeMode(2, QHeaderView.Stretch)
        history_header.setSectionResizeMode(3, QHeaderView.Stretch)
        layout.addWidget(self.history_table, 1)
        self._load_history()

        self.feedback = _entry_feedback(layout)
        _entry_footer(layout, self, "saveProductCostButton", self._save)

    @staticmethod
    def _cost_text(value) -> str:
        return "No informado" if value is None else str(value)

    def _load_history(self) -> None:
        rows = list(
            ProductCostHistory.select()
            .where(ProductCostHistory.product == self.product)
            .order_by(ProductCostHistory.created_at.desc(), ProductCostHistory.id.desc())
        )
        self.history_table.setRowCount(len(rows))
        for row_index, row in enumerate(rows):
            values = [
                as_datetime(row.created_at).strftime("%d/%m/%Y %H:%M"),
                self._cost_text(row.previous_cost),
                self._cost_text(row.new_cost),
                row.changed_by,
            ]
            for column, value in enumerate(values):
                self.history_table.setItem(row_index, column, QTableWidgetItem(value))

    def _save(self) -> None:
        value = self.cost_input.text().strip()
        if not value:
            self.feedback.show_warning(
                "Ingrese el nuevo costo. El costo desconocido se conserva como 'no informado'.",
                focus_widget=self.cost_input,
            )
            return
        try:
            MasterService(self.current_user).update_product_cost(
                self.product,
                value,
                actor=self.user,
                reason=self.reason_input.text(),
            )
            self.accept()
        except Exception as exc:
            self.feedback.show_error(str(exc))


class ProductEntryDialog(QDialog):
    def __init__(self, *, current_user: str, record_id: int | None = None, parent=None):
        super().__init__(parent)
        self.current_user = current_user
        self.record_id = record_id
        self.saved_record: Product | None = None
        self.setObjectName("productEntryDialog")
        self.setWindowTitle("Producto")
        self._build()
        self._load_record()

    def _build(self) -> None:
        layout = _entry_layout(self, "Producto / presentacion")
        form = QGridLayout()
        self.name_input = QLineEdit()
        self.name_input.setObjectName("productNameInput")
        self.unit_input = QLineEdit()
        self.unit_input.setObjectName("productUnitInput")
        self.weight_input = QDoubleSpinBox()
        self.weight_input.setObjectName("productWeightKgInput")
        self.weight_input.setRange(0, 999999999)
        self.weight_input.setDecimals(3)
        self.weight_input.setSuffix(" kg")
        self.kind_input = QComboBox()
        self.kind_input.setObjectName("productKindInput")
        enable_combo_autocomplete(self.kind_input, placeholder="Buscar tipo...")
        for value, label in PRODUCT_KIND_LABELS.items():
            self.kind_input.addItem(label, value)
        self.stock_role_input = QComboBox()
        self.stock_role_input.setObjectName("productStockRoleInput")
        for value, label in STOCK_ROLE_LABELS.items():
            self.stock_role_input.addItem(label, value)
        self.stock_role_hint = QLabel()
        self.stock_role_hint.setObjectName("subheading")
        self.stock_role_hint.setWordWrap(True)
        self.stock_role_input.currentIndexChanged.connect(self._sync_stock_role_hint)
        self.iva_input = QComboBox()
        self.iva_input.setObjectName("productIvaTypeInput")
        enable_combo_autocomplete(self.iva_input, placeholder="Buscar IVA...")
        iva_default = TipoIVA.iva_default()
        for tipo_iva in TipoIVA.select().where(TipoIVA.activo == True).order_by(TipoIVA.nombre):  # noqa: E712
            self.iva_input.addItem(f"{tipo_iva.nombre} ({tipo_iva.porcentaje:g}%)", tipo_iva.id)
        default_index = self.iva_input.findData(iva_default.id)
        if default_index >= 0:
            self.iva_input.setCurrentIndex(default_index)
        self.price_list_1_input = QLineEdit()
        self.price_list_1_input.setObjectName("productPriceList1Input")
        self.price_list_2_input = QLineEdit()
        self.price_list_2_input.setObjectName("productPriceList2Input")
        self.price_list_3_input = QLineEdit()
        self.price_list_3_input.setObjectName("productPriceList3Input")
        self.price_list_4_input = QLineEdit()
        self.price_list_4_input.setObjectName("productPriceList4Input")
        form.addWidget(QLabel("Producto"), 0, 0)
        form.addWidget(self.name_input, 0, 1)
        form.addWidget(QLabel("Clasificación"), 1, 0)
        form.addWidget(self.kind_input, 1, 1)
        form.addWidget(QLabel("Rol en el stock"), 2, 0)
        form.addWidget(self.stock_role_input, 2, 1)
        form.addWidget(self.stock_role_hint, 3, 0, 1, 2)
        form.addWidget(QLabel("Unidad"), 4, 0)
        form.addWidget(self.unit_input, 4, 1)
        form.addWidget(QLabel("Peso unitario"), 5, 0)
        form.addWidget(self.weight_input, 5, 1)
        form.addWidget(QLabel("Tipo de IVA"), 6, 0)
        form.addWidget(self.iva_input, 6, 1)
        form.addWidget(QLabel("Lista 1"), 7, 0)
        form.addWidget(self.price_list_1_input, 7, 1)
        form.addWidget(QLabel("Lista 2"), 8, 0)
        form.addWidget(self.price_list_2_input, 8, 1)
        form.addWidget(QLabel("Lista 3"), 9, 0)
        form.addWidget(self.price_list_3_input, 9, 1)
        form.addWidget(QLabel("Lista 4"), 10, 0)
        form.addWidget(self.price_list_4_input, 10, 1)
        layout.addLayout(form)
        self.feedback = _entry_feedback(layout)
        _entry_footer(layout, self, "saveProductButton", self._save)

    def _sync_stock_role_hint(self) -> None:
        """Aclara que el peso unitario significa una cosa u otra.

        En un producto terminado es el peso de la bolsa. En materia prima es el
        peso de un big bag, y es el dato que despues convierte los big bags que
        cuenta el operador en kilos para el libro de stock. Sin esta aclaracion
        el mismo campo significa dos cosas distintas y el ingreso quedaria mal.
        """
        if self.stock_role_input.currentData() == STOCK_ROLE_RAW:
            self.stock_role_hint.setText(
                "Materia prima: se compra en big bags y se fracciona en bolsas. "
                "El «Peso unitario» es el peso de un big bag, y el ingreso cuenta "
                "big bags, no kilos sueltos."
            )
        else:
            self.stock_role_hint.setText(
                "Producto terminado: se vende tal cual. El «Peso unitario» es el "
                "peso de una bolsa o unidad de venta."
            )

    def _load_record(self) -> None:
        if self.record_id is None:
            self.unit_input.setText("kg")
            self._sync_stock_role_hint()
            return
        product = Product.get_by_id(self.record_id)
        if product.tipo_iva_id is not None and self.iva_input.findData(product.tipo_iva_id) < 0:
            tipo_iva = product.tipo_iva
            self.iva_input.addItem(
                f"{tipo_iva.nombre} ({tipo_iva.porcentaje:g}%) — Inactivo",
                tipo_iva.id,
            )
        self.name_input.setText(product.name)
        self.unit_input.setText(product.unit)
        self.weight_input.setValue(float(product.peso_unitario_kg))
        self.kind_input.setCurrentIndex(max(self.kind_input.findData(product.product_kind or "revisar"), 0))
        self.stock_role_input.setCurrentIndex(
            max(self.stock_role_input.findData(product.stock_role or STOCK_ROLE_FINISHED), 0)
        )
        self._sync_stock_role_hint()
        if product.tipo_iva_id is not None:
            self.iva_input.setCurrentIndex(self.iva_input.findData(product.tipo_iva_id))
        self.price_list_1_input.setText(_money_text(product.precio_lista_1 or product.precio_neto_base))
        self.price_list_2_input.setText(_money_text(product.precio_lista_2))
        self.price_list_3_input.setText(_money_text(product.precio_lista_3))
        self.price_list_4_input.setText(_money_text(product.precio_lista_4))

    def _save(self) -> None:
        name = self.name_input.text().strip()
        unit = self.unit_input.text().strip()
        if not name or not unit:
            focus_widget = self.name_input if not name else self.unit_input
            self.feedback.show_warning("Complete producto y unidad.", focus_widget=focus_widget)
            return
        try:
            prices = {
                "precio_lista_1": _parse_float(self.price_list_1_input.text()),
                "precio_lista_2": _parse_float(self.price_list_2_input.text()),
                "precio_lista_3": _parse_float(self.price_list_3_input.text()),
                "precio_lista_4": _parse_float(self.price_list_4_input.text()),
            }
            tipo_iva_id = self.iva_input.currentData()
            tipo_iva = TipoIVA.get_by_id(tipo_iva_id) if tipo_iva_id is not None else None
            if self.record_id is None:
                self.saved_record = MasterService(self.current_user).create_product(
                    name,
                    unit,
                    peso_unitario_kg=Decimal(str(self.weight_input.value())),
                    product_kind=self.kind_input.currentData(),
                    stock_role=self.stock_role_input.currentData(),
                    tipo_iva=tipo_iva,
                    **prices,
                )
            else:
                self.saved_record = MasterService(self.current_user).update_product(
                    Product.get_by_id(self.record_id), name, unit,
                    peso_unitario_kg=Decimal(str(self.weight_input.value())),
                    product_kind=self.kind_input.currentData(),
                    stock_role=self.stock_role_input.currentData(),
                    tipo_iva=tipo_iva,
                    **prices,
                )
            self.accept()
        except Exception as exc:
            self.feedback.show_error(str(exc))


class VatTypeEntryDialog(QDialog):
    def __init__(self, *, current_user: str, record_id: int | None = None, parent=None):
        super().__init__(parent)
        self.current_user = current_user
        self.record_id = record_id
        self.saved_record: TipoIVA | None = None
        self.setObjectName("vatTypeEntryDialog")
        self.setWindowTitle("Tipo de IVA")
        self._build()
        self._load_record()

    def _build(self) -> None:
        layout = _entry_layout(self, "Tipo de IVA")
        form = QGridLayout()
        self.name_input = QLineEdit()
        self.name_input.setObjectName("vatTypeNameInput")
        self.percentage_input = QDoubleSpinBox()
        self.percentage_input.setObjectName("vatTypePercentageInput")
        self.percentage_input.setRange(0, 100)
        self.percentage_input.setDecimals(2)
        self.percentage_input.setSuffix(" %")
        self.active_input = QComboBox()
        self.active_input.setObjectName("vatTypeActiveInput")
        enable_combo_autocomplete(self.active_input, placeholder="Buscar estado...")
        self.active_input.addItem("Activo", True)
        self.active_input.addItem("Inactivo", False)
        form.addWidget(QLabel("Nombre"), 0, 0)
        form.addWidget(self.name_input, 0, 1)
        form.addWidget(QLabel("Porcentaje"), 1, 0)
        form.addWidget(self.percentage_input, 1, 1)
        form.addWidget(QLabel("Estado"), 2, 0)
        form.addWidget(self.active_input, 2, 1)
        layout.addLayout(form)
        self.feedback = _entry_feedback(layout)
        _entry_footer(layout, self, "saveVatTypeButton", self._save)

    def _load_record(self) -> None:
        if self.record_id is None:
            return
        tipo_iva = TipoIVA.get_by_id(self.record_id)
        self.name_input.setText(tipo_iva.nombre)
        self.percentage_input.setValue(tipo_iva.porcentaje)
        self.active_input.setCurrentIndex(max(self.active_input.findData(tipo_iva.activo), 0))

    def _save(self) -> None:
        try:
            service = MasterService(self.current_user)
            if self.record_id is None:
                self.saved_record = service.create_tipo_iva(
                    self.name_input.text(),
                    self.percentage_input.value(),
                    activo=bool(self.active_input.currentData()),
                )
            else:
                self.saved_record = service.update_tipo_iva(
                    TipoIVA.get_by_id(self.record_id),
                    self.name_input.text(),
                    self.percentage_input.value(),
                    activo=bool(self.active_input.currentData()),
                )
            self.accept()
        except Exception as exc:
            self.feedback.show_error(str(exc))


def _page(title: str, subtitle: str) -> QWidget:
    page = QWidget()
    layout = QVBoxLayout(page)
    layout.setContentsMargins(26, 22, 26, 22)
    title_label = QLabel(title)
    title_label.setObjectName("pageTitle")
    subtitle_label = QLabel(subtitle)
    subtitle_label.setObjectName("pageSubtitle")
    layout.addWidget(title_label)
    layout.addWidget(subtitle_label)
    return page


def _action_button(object_name: str, text: str, *, secondary: bool = False) -> QPushButton:
    button = QPushButton(text)
    button.setObjectName(object_name)
    if secondary:
        button.setProperty("secondary", True)
    return button


def _entry_layout(dialog: QDialog, title: str) -> QVBoxLayout:
    dialog.resize(520, 260)
    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(16, 16, 16, 14)
    layout.setSpacing(10)
    title_label = QLabel(title)
    title_label.setObjectName("dialogTitle")
    layout.addWidget(title_label)
    return layout


def _entry_feedback(layout: QVBoxLayout) -> FormFeedback:
    feedback = FormFeedback("masterDialogFeedback")
    layout.addWidget(feedback)
    return feedback


def _entry_footer(layout: QVBoxLayout, dialog: QDialog, save_object_name: str, save_callback) -> None:
    footer = QHBoxLayout()
    footer.addStretch(1)
    cancel_button = _action_button(f"cancel{save_object_name}", "Cancelar", secondary=True)
    save_button = _action_button(save_object_name, "Guardar")
    footer.addWidget(cancel_button)
    footer.addWidget(save_button)
    layout.addLayout(footer)
    cancel_button.clicked.connect(dialog.reject)
    save_button.clicked.connect(save_callback)


def _combo(object_name: str, options: list[tuple[object, str]], *, include_empty: bool = False) -> QComboBox:
    combo = QComboBox()
    combo.setObjectName(object_name)
    enable_combo_autocomplete(combo)
    _fill_combo(combo, options, include_empty=include_empty)
    return combo


def _fill_combo(combo: QComboBox, options: list[tuple[object, str]], *, include_empty: bool = True) -> None:
    combo.clear()
    if include_empty:
        combo.addItem("", None)
    for value, label in options:
        combo.addItem(label, value)


def _set_combo(combo: QComboBox, value: object) -> None:
    index = combo.findData(value)
    if index >= 0:
        combo.setCurrentIndex(index)


def _price_list_options() -> list[tuple[int, str]]:
    return [(1, "Lista 1"), (2, "Lista 2"), (3, "Lista 3"), (4, "Lista 4")]


def _parse_float(value: str) -> float:
    normalized = value.strip().replace(",", ".")
    return float(normalized) if normalized else 0.0


def _money_text(value: float | None) -> str:
    value = value or 0.0
    return f"{value:g}"


def _can_use_menu_action(user, section: str, action: str, title: str) -> bool:
    if user is None:
        return False
    try:
        return PermissionService().has_permission(user, section, action, title)
    except (InterfaceError, OperationalError):
        return False


def _client_options() -> list[tuple[int, str]]:
    try:
        return [(client.id, client.name) for client in Client.select().where(Client.active == True).order_by(Client.name)]  # noqa: E712
    except (InterfaceError, OperationalError):
        return []


def _salesperson_options(
    *,
    include_id: int | None = None,
    include_inactive: bool = False,
) -> list[tuple[int, str]]:
    try:
        query = Salesperson.select()
        if not include_inactive:
            if include_id is None:
                query = query.where(Salesperson.active == True)  # noqa: E712
            else:
                query = query.where(
                    (Salesperson.active == True)  # noqa: E712
                    | (Salesperson.id == include_id)
                )
        return [
            (
                salesperson.id,
                salesperson.name
                if salesperson.active
                else f"{salesperson.name} (Inactivo)",
            )
            for salesperson in query.order_by(Salesperson.name)
        ]
    except (InterfaceError, OperationalError):
        return []


def _carrier_options() -> list[tuple[int, str]]:
    try:
        return [(carrier.id, carrier.name) for carrier in Carrier.select().where(Carrier.active == True).order_by(Carrier.name)]  # noqa: E712
    except (InterfaceError, OperationalError):
        return []


def _truck_master_options(carrier_id: int | None = None) -> list[tuple[int, str]]:
    try:
        query = Truck.select().where(Truck.active == True)  # noqa: E712
        if carrier_id is not None:
            query = query.where((Truck.carrier == carrier_id) | Truck.carrier.is_null(True))
        return [
            (
                truck.id,
                f"{truck.domain} · {truck.trailer_domain}" if truck.trailer_domain else truck.domain,
            )
            for truck in query.order_by(Truck.domain)
        ]
    except (InterfaceError, OperationalError):
        return []


def _normalize_domain(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9]", "", value).upper()


def _client_rows(salesperson_filter: object = None) -> list[list[object]]:
    try:
        query = (
            Client.select(Client, Salesperson)
            .join(Salesperson, JOIN.LEFT_OUTER)
            .order_by(Client.name)
        )
        if salesperson_filter == "unassigned":
            query = query.where(Client.salesperson.is_null(True))
        elif isinstance(salesperson_filter, int):
            query = query.where(Client.salesperson == salesperson_filter)
        rows = []
        for client in query:
            salesperson_name = (
                client.salesperson.name
                if client.salesperson_id is not None
                else "Sin asignar"
            )
            rows.append(
                [
                    client.id,
                    client.name,
                    client.cuit,
                    salesperson_name,
                    client.whatsapp_phone or "",
                    f"Lista {client.lista_precios}",
                    "Activo" if client.active else "Inactivo",
                ]
            )
        return rows
    except (InterfaceError, OperationalError):
        return []


def _salesperson_rows() -> list[list[object]]:
    try:
        return [
            [
                salesperson.id,
                salesperson.name,
                salesperson.phone or "",
                salesperson.whatsapp_phone or "",
                salesperson.email or "",
                "Activo" if salesperson.active else "Inactivo",
            ]
            for salesperson in Salesperson.select().order_by(Salesperson.name)
        ]
    except (InterfaceError, OperationalError):
        return []


def _address_rows() -> list[list[object]]:
    try:
        return [
            [
                address.id,
                address.client.name,
                client_address_type_label(address.address_type),
                address.city,
                address.address,
                "Activo" if address.active else "Inactivo",
            ]
            for address in ClientAddress.select()
            .join(Client)
            .order_by(Client.name, ClientAddress.city)
        ]
    except (InterfaceError, OperationalError):
        return []


def _product_rows() -> list[list[object]]:
    try:
        return [
            [
                product.id,
                product.name,
                product.unit,
                (
                    f"{product.peso_unitario_kg:.3f} kg"
                    if product.peso_unitario_kg > 0
                    else "Peso pendiente"
                ),
                product_kind_label(product.product_kind),
                stock_role_label(product.stock_role),
                "Sí" if product_is_loadable(product) else "No",
                "Pendiente" if product.review_required else "Confirmado",
                _money_text(product.precio_lista_1 or product.precio_neto_base),
                _money_text(product.precio_lista_2),
                _money_text(product.precio_lista_3),
                _money_text(product.precio_lista_4),
                "Activo" if product.active else "Inactivo",
            ]
            for product in Product.select().order_by(Product.name)
        ]
    except (InterfaceError, OperationalError):
        return []


def _vat_type_rows() -> list[list[object]]:
    try:
        return [
            [
                tipo_iva.id,
                tipo_iva.nombre,
                f"{tipo_iva.porcentaje:g}%",
                "Activo" if tipo_iva.activo else "Inactivo",
            ]
            for tipo_iva in TipoIVA.select().order_by(TipoIVA.nombre)
        ]
    except (InterfaceError, OperationalError):
        return []


def _driver_rows() -> list[list[object]]:
    try:
        rows = []
        for driver in Driver.select().order_by(Driver.name):
            truck = driver.usual_truck if driver.usual_truck_id is not None else None
            if driver.carrier_id is None:
                relationship_state = "Sin transportista"
            elif truck is None:
                relationship_state = "Sin tractor"
            else:
                relationship_state = "Completa"
            rows.append(
                [
                    driver.id,
                    driver.name,
                    driver.carrier.name if driver.carrier_id is not None else "Sin asignar",
                    truck.domain if truck is not None else "",
                    (truck.trailer_domain or "") if truck is not None else "",
                    relationship_state,
                ]
            )
        return rows
    except (InterfaceError, OperationalError):
        return []


def _carrier_rows() -> list[list[object]]:
    try:
        return [
            [carrier.id, carrier.name, carrier.cuit or "", carrier.phone or "", "Activo" if carrier.active else "Inactivo"]
            for carrier in Carrier.select().order_by(Carrier.name)
        ]
    except (InterfaceError, OperationalError):
        return []


def _truck_rows() -> list[list[object]]:
    try:
        return [
            [
                truck.id,
                truck.domain,
                truck.trailer_domain or "",
                truck.carrier.name if truck.carrier_id is not None else "Sin asignar",
                "Activo" if truck.active else "Inactivo",
            ]
            for truck in Truck.select().order_by(Truck.domain)
        ]
    except (InterfaceError, OperationalError):
        return []


def _client_address_rows(client_id: int) -> list[list[object]]:
    try:
        return [
            [
                address.id,
                client_address_type_label(address.address_type),
                address.address,
                address.city,
                address.province,
                "Activo" if address.active else "Inactivo",
            ]
            for address in ClientAddress.select()
            .where(ClientAddress.client == client_id)
            .order_by(ClientAddress.address)
        ]
    except (InterfaceError, OperationalError):
        return []


def build_client_abm_page(
    *,
    user,
    current_user: str,
    view_ledger_callback=None,
    print_envelope_callback=None,
    parent=None,
) -> QWidget:
    page = _page("Clientes", "ABM de clientes con domicilios")
    layout = page.layout()
    can_create = _can_use_menu_action(user, "Maestros", "crear", "Clientes")
    can_modify = _can_use_menu_action(user, "Maestros", "modificar", "Clientes")
    fiscal_can_edit = _can_use_menu_action(
        user, "Maestros", "cargar certificado", "Clientes"
    )

    client_feedback = FormFeedback("clientAbmFeedback")

    fiscal_alert_label = QLabel("")
    fiscal_alert_label.setObjectName("clientFiscalExpiredAlert")
    fiscal_alert_label.setWordWrap(True)
    fiscal_alert_label.setStyleSheet(
        "background: #fffbeb; color: #92400e; border: 1px solid #f6c453; "
        "border-radius: 6px; padding: 8px; font-weight: 600;"
    )
    fiscal_alert_label.hide()
    layout.addWidget(fiscal_alert_label)

    client_search_input = QLineEdit()
    client_search_input.setObjectName("clientSearchInput")
    client_search_input.setClearButtonEnabled(True)
    client_search_input.setPlaceholderText("Buscar clientes por nombre, CUIT o vendedor...")
    client_salesperson_filter = _combo(
        "clientSalespersonFilter",
        [("all", "Todos"), ("unassigned", "Sin asignar")]
        + _salesperson_options(include_inactive=True),
        include_empty=False,
    )
    client_salesperson_filter.setMinimumWidth(190)
    client_search_row = QHBoxLayout()
    client_search_row.addWidget(QLabel("Buscar"))
    client_search_row.addWidget(client_search_input, 1)
    client_search_row.addWidget(QLabel("Vendedor"))
    client_search_row.addWidget(client_salesperson_filter)
    layout.addLayout(client_search_row)
    client_search_feedback = FormFeedback("clientSearchFeedback")
    layout.addWidget(client_search_feedback)

    client_actions = FlowLayout()
    client_actions.setSpacing(8)
    new_client_btn = _action_button("newClientButton", "Nuevo")
    edit_client_btn = _action_button("editClientButton", "Editar", secondary=True)
    emails_btn = _action_button("clientEmailsButton", "Emails", secondary=True)
    view_ledger_btn = _action_button(
        "viewClientLedgerButton", "Ver cuenta corriente", secondary=True
    )
    agenda_client_btn = _action_button(
        "clientAgendaButton", "Agenda", secondary=True
    )
    agenda_client_btn.setToolTip(
        "Anotaciones y consultas del cliente seleccionado."
    )
    fiscal_client_btn = _action_button(
        "clientFiscalButton", "Fiscal", secondary=True
    )
    fiscal_client_btn.setToolTip(
        "Certificados de exclusion de Rentas e IVA, alicuota y observaciones."
    )
    opening_balance_btn = _action_button(
        "addClientOpeningBalanceButton", "Agregar saldo inicial", secondary=True
    )
    export_clients_btn = _action_button(
        "exportClientsExcelButton", "Exportar a Excel", secondary=True
    )
    export_clients_btn.setToolTip(
        "Exporta a Excel los clientes visibles con su lista de precios."
    )
    import_price_list_btn = _action_button(
        "importPriceListExcelButton", "Importar lista", secondary=True
    )
    import_price_list_btn.setToolTip(
        "Importa desde un Excel la lista de precios de cada cliente y completa el "
        "teléfono de los que no lo tienen. Muestra una vista previa antes de aplicar."
    )
    client_pending_contacts_btn = _action_button(
        "clientPendingContactsButton",
        "Contactos pendientes",
        secondary=True,
    )
    client_pending_contacts_btn.setToolTip(
        "Abre la carga de teléfonos y WhatsApp pendientes de clientes activos."
    )
    new_client_btn.setEnabled(can_create)
    edit_client_btn.setEnabled(can_modify)
    client_pending_contacts_btn.setEnabled(can_modify)
    emails_btn.setEnabled(False)
    fiscal_client_btn.setEnabled(False)
    opening_balance_btn.setEnabled(False)
    client_actions.addWidget(new_client_btn)
    client_actions.addWidget(edit_client_btn)
    client_actions.addWidget(emails_btn)
    client_actions.addWidget(view_ledger_btn)
    client_actions.addWidget(agenda_client_btn)
    client_actions.addWidget(fiscal_client_btn)
    client_actions.addWidget(opening_balance_btn)
    client_actions.addWidget(export_clients_btn)
    client_actions.addWidget(import_price_list_btn)
    client_actions.addStretch(1)
    layout.addLayout(client_actions)

    # La fila de acciones ya desbordaba a 1366x768 (#925); el acceso a
    # contactos pendientes va en su propia fila para quedar siempre visible.
    client_pending_row = QHBoxLayout()
    client_pending_row.addWidget(client_pending_contacts_btn)
    client_pending_row.addStretch(1)
    layout.addLayout(client_pending_row)

    client_table = QTableWidget(0, 6)
    client_table.setObjectName("clientTable")
    client_table.setHorizontalHeaderLabels(
        ["Nombre", "CUIT", "Vendedor", "WhatsApp", "Lista", "Estado"]
    )
    client_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
    client_table.verticalHeader().setVisible(False)
    client_table.setSelectionBehavior(QTableWidget.SelectRows)
    layout.addWidget(client_table, 1)

    separator = QLabel("Domicilios")
    separator.setObjectName("sectionTitle")
    layout.addWidget(separator)

    places_search_input = QLineEdit()
    places_search_input.setObjectName("clientPlacesSearchInput")
    places_search_input.setClearButtonEnabled(True)
    places_search_input.setPlaceholderText("Buscar domicilios por ciudad, dirección o estado...")
    places_search_row = QHBoxLayout()
    places_search_row.addWidget(QLabel("Buscar domicilios"))
    places_search_row.addWidget(places_search_input, 1)
    layout.addLayout(places_search_row)
    places_search_feedback = FormFeedback("clientPlacesSearchFeedback")
    layout.addWidget(places_search_feedback)

    places_feedback = FormFeedback("clientPlacesFeedback")

    place_actions = QHBoxLayout()
    add_place_btn = _action_button("addClientPlaceButton", "Agregar")
    edit_place_btn = _action_button("editClientPlaceButton", "Editar", secondary=True)
    toggle_place_btn = _action_button("toggleClientPlaceButton", "Activar/Desactivar", secondary=True)
    place_actions.addWidget(add_place_btn)
    place_actions.addWidget(edit_place_btn)
    place_actions.addWidget(toggle_place_btn)
    place_actions.addStretch(1)
    layout.addLayout(place_actions)

    places_table = QTableWidget(0, 5)
    places_table.setObjectName("clientPlacesTable")
    places_table.setHorizontalHeaderLabels(["Tipo", "Direccion", "Ciudad", "Provincia", "Estado"])
    places_header = places_table.horizontalHeader()
    places_header.setSectionResizeMode(QHeaderView.Stretch)
    places_header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
    places_header.setSectionResizeMode(4, QHeaderView.ResizeToContents)
    places_table.verticalHeader().setVisible(False)
    places_table.setSelectionBehavior(QTableWidget.SelectRows)
    layout.addWidget(places_table, 1)
    layout.addWidget(places_feedback)

    def refresh_fiscal_alert() -> None:
        try:
            expired = ClientFiscalService(current_user).clients_with_expired_certificates()
        except (InterfaceError, OperationalError):
            fiscal_alert_label.hide()
            return
        if not expired:
            fiscal_alert_label.hide()
            return
        names = "; ".join(
            f"{row['client_name']} - {row['label']} vencio el "
            f"{row['valid_until']:%d/%m/%Y}"
            for row in expired
        )
        fiscal_alert_label.setText(
            f"Exclusiones vencidas ({len(expired)}): {names}"
        )
        fiscal_alert_label.show()

    def refresh_clients() -> None:
        client_table_controller.refresh()
        refresh_places()
        refresh_fiscal_alert()

    def selected_client_id() -> int | None:
        item = client_table.item(client_table.currentRow(), 0)
        if item is None:
            return None
        return item.data(Qt.UserRole)

    def refresh_places() -> None:
        cid = selected_client_id()
        emails_btn.setEnabled(can_modify and cid is not None)
        view_ledger_btn.setEnabled(view_ledger_callback is not None and cid is not None)
        agenda_client_btn.setEnabled(cid is not None)
        fiscal_client_btn.setEnabled(cid is not None)
        opening_balance_btn.setEnabled(
            can_modify
            and cid is not None
            and not ClientOpeningBalanceService.has_opening_balance(Client.get_by_id(cid))
        )
        if cid is None:
            places_table.setRowCount(0)
            places_search_feedback.clear_message()
            places_feedback.show_info("Seleccione un cliente para ver sus domicilios.")
            return
        places_table_controller.refresh()
        rows = _client_address_rows(cid)
        if not rows:
            places_feedback.show_info("Este cliente no tiene domicilios cargados.")
        else:
            places_feedback.clear_message()

    def filtered_client_rows() -> list[list[object]]:
        selected = client_salesperson_filter.currentData()
        return _client_rows(None if selected == "all" else selected)

    client_table_controller = MasterTableController(
        table=client_table,
        search_input=client_search_input,
        search_feedback=client_search_feedback,
        rows_fn=filtered_client_rows,
    )
    # `activated` reacts to the user's choice without firing again while Qt
    # tears down the combo model at application shutdown.
    client_salesperson_filter.activated.connect(client_table_controller.refresh)
    places_table_controller = MasterTableController(
        table=places_table,
        search_input=places_search_input,
        search_feedback=places_search_feedback,
        rows_fn=lambda: _client_address_rows(selected_client_id())
        if selected_client_id() is not None
        else [],
        sort_column=1,
    )

    def open_new_client() -> None:
        if not can_create:
            client_feedback.show_warning("El perfil actual no permite crear este maestro.")
            return
        dialog = ClientEntryDialog(current_user=current_user, parent=parent)
        if dialog.exec_() == QDialog.Accepted:
            refresh_clients()
            client_feedback.show_success("Cliente guardado.")

    def open_edit_client() -> None:
        if not can_modify:
            client_feedback.show_warning("El perfil actual no permite modificar este maestro.")
            return
        cid = selected_client_id()
        if cid is None:
            client_feedback.show_warning("Seleccione un cliente para editar.", focus_widget=client_table)
            return
        dialog = ClientEntryDialog(current_user=current_user, record_id=cid, parent=parent)
        if dialog.exec_() == QDialog.Accepted:
            refresh_clients()
            client_feedback.show_success("Cliente actualizado.")

    def open_client_pending_contacts() -> None:
        if not can_modify:
            client_feedback.show_warning(
                "El perfil actual no permite modificar este maestro."
            )
            return
        from app.ui.whatsapp_contact_load_dialog import WhatsAppContactLoadDialog

        dialog = WhatsAppContactLoadDialog(
            current_user=current_user,
            parent=parent,
        )
        dialog.exec_()
        refresh_clients()

    def open_client_detail() -> None:
        cid = selected_client_id()
        if cid is None:
            client_feedback.show_warning(
                "Seleccione un cliente para ver su ficha.", focus_widget=client_table
            )
            return

        def detail_can_edit(kind: str) -> bool:
            return kind == "client" and can_modify

        def detail_edit(kind: str, record_id: int) -> bool:
            if not detail_can_edit(kind):
                client_feedback.show_warning(
                    "El perfil actual no permite modificar este maestro."
                )
                return False
            dialog = ClientEntryDialog(
                current_user=current_user,
                record_id=record_id,
                parent=parent,
            )
            if dialog.exec_() != QDialog.Accepted:
                return False
            refresh_clients()
            client_feedback.show_success("Cliente actualizado.")
            return True

        dialog = ClientDetailDialog(
            current_user=current_user,
            record_id=cid,
            parent=parent,
            user=user,
            can_edit_callback=detail_can_edit,
            edit_callback=detail_edit,
            view_ledger_callback=view_ledger_callback,
            print_envelope_callback=print_envelope_callback,
        )
        dialog.exec_()
        if not getattr(dialog, "navigated_away", False):
            client_table.setFocus()

    def open_client_emails() -> None:
        cid = selected_client_id()
        if cid is None:
            client_feedback.show_warning(
                "Seleccione un cliente para administrar emails.", focus_widget=client_table
            )
            return
        ClientEmailsDialog(
            current_user=current_user,
            client_id=cid,
            parent=parent,
        ).exec_()

    def open_client_ledger() -> None:
        cid = selected_client_id()
        if cid is None or view_ledger_callback is None:
            client_feedback.show_warning(
                "Seleccione un cliente para ver su cuenta corriente.", focus_widget=client_table
            )
            return
        view_ledger_callback(Client.get_by_id(cid))

    def open_client_agenda() -> None:
        cid = selected_client_id()
        if cid is None:
            client_feedback.show_warning(
                "Seleccione un cliente para abrir su agenda.", focus_widget=client_table
            )
            return
        from app.ui.client_agenda_dialog import ClientAgendaDialog

        ClientAgendaDialog(cid, current_user, parent).exec_()

    def open_client_fiscal() -> None:
        cid = selected_client_id()
        if cid is None:
            client_feedback.show_warning(
                "Seleccione un cliente para ver sus datos fiscales.",
                focus_widget=client_table,
            )
            return
        dialog = ClientFiscalDialog(
            current_user=current_user,
            client_id=cid,
            can_edit=fiscal_can_edit,
            parent=parent,
        )
        dialog.exec_()
        refresh_fiscal_alert()

    def open_opening_balance() -> None:
        cid = selected_client_id()
        if cid is None:
            client_feedback.show_warning(
                "Seleccione un cliente para agregar el saldo inicial.", focus_widget=client_table
            )
            return
        dialog = ClientOpeningBalanceDialog(
            current_user=current_user,
            client_id=cid,
            parent=parent,
        )
        if dialog.exec_() == QDialog.Accepted:
            refresh_clients()
            client_feedback.show_success("Saldo inicial registrado.")

    def export_clients_to_excel() -> None:
        from app.reports.client_list_export import (
            export_clients_xlsx,
            fetch_ordered_clients,
            open_generated_file,
        )

        visible_rows = filter_and_sort_master_rows(
            filtered_client_rows(),
            query=client_search_input.text(),
            sort_column=client_table_controller.sort_column,
            descending=client_table_controller.sort_order == Qt.DescendingOrder,
        )
        client_ids = [row[0] for row in visible_rows]
        if not client_ids:
            client_feedback.show_info("No hay clientes para exportar con el filtro actual.")
            return
        default_name = f"clientes_{date.today():%Y%m%d}.xlsx"
        path, _ = QFileDialog.getSaveFileName(
            parent,
            "Exportar clientes a Excel",
            str(Path.home() / default_name),
            "Excel (*.xlsx)",
        )
        if not path:
            return
        try:
            exported = export_clients_xlsx(fetch_ordered_clients(client_ids), path)
        except Exception as exc:
            client_feedback.show_error(f"No se pudo exportar a Excel: {exc}")
            QMessageBox.critical(
                parent,
                "Exportar a Excel",
                f"No se pudo generar el archivo Excel:\n{exc}",
            )
            return
        client_feedback.show_success(f"Excel generado: {exported}")
        opened = open_generated_file(exported)
        QMessageBox.information(
            parent,
            "Exportar a Excel",
            f"Archivo generado correctamente:\n{exported}"
            + (" Se abrió automáticamente." if opened else ""),
        )

    def import_price_list_from_excel() -> None:
        """Importa lista de precios (y completa teléfonos) desde un Excel (#705)."""
        from app.ui.client_price_list_import_dialog import ClientPriceListImportDialog

        dialog = ClientPriceListImportDialog(current_user=current_user, parent=parent)
        if dialog.exec_() == QDialog.Accepted:
            refresh_clients()
            client_feedback.show_success("Importación aplicada.")

    def open_new_place() -> None:
        cid = selected_client_id()
        if cid is None:
            places_feedback.show_warning("Seleccione un cliente primero.", focus_widget=client_table)
            return
        dialog = ClientAddressEntryDialog(current_user=current_user, client_id=cid, parent=parent)
        if dialog.exec_() == QDialog.Accepted:
            refresh_places()
            places_feedback.show_success("Lugar de entrega guardado.")

    def open_edit_place() -> None:
        item = places_table.item(places_table.currentRow(), 0)
        if item is None:
            places_feedback.show_warning(
                "Seleccione un lugar de entrega para editar.", focus_widget=places_table
            )
            return
        pid = item.data(Qt.UserRole)
        dialog = ClientAddressEntryDialog(current_user=current_user, record_id=pid, parent=parent)
        if dialog.exec_() == QDialog.Accepted:
            refresh_places()
            places_feedback.show_success("Lugar de entrega actualizado.")

    def toggle_place_active() -> None:
        item = places_table.item(places_table.currentRow(), 0)
        if item is None:
            places_feedback.show_warning(
                "Seleccione un lugar de entrega para activar o desactivar.",
                focus_widget=places_table,
            )
            return
        pid = item.data(Qt.UserRole)
        address = ClientAddress.get_by_id(pid)
        address.active = not address.active
        address.save()
        refresh_places()
        status = "activado" if address.active else "desactivado"
        places_feedback.show_success(f"Lugar de entrega {status}.")

    new_client_btn.clicked.connect(open_new_client)
    edit_client_btn.clicked.connect(open_edit_client)
    emails_btn.clicked.connect(open_client_emails)
    view_ledger_btn.clicked.connect(open_client_ledger)
    agenda_client_btn.clicked.connect(open_client_agenda)
    fiscal_client_btn.clicked.connect(open_client_fiscal)
    opening_balance_btn.clicked.connect(open_opening_balance)
    export_clients_btn.clicked.connect(export_clients_to_excel)
    import_price_list_btn.clicked.connect(import_price_list_from_excel)
    client_pending_contacts_btn.clicked.connect(open_client_pending_contacts)
    add_place_btn.clicked.connect(open_new_place)
    edit_place_btn.clicked.connect(open_edit_place)
    toggle_place_btn.clicked.connect(toggle_place_active)
    client_table.currentCellChanged.connect(lambda *_: refresh_places())
    enable_master_activation(client_table, open_client_detail)

    page.client_table_controller = client_table_controller
    page.client_places_table_controller = places_table_controller
    page.refresh = refresh_clients
    refresh_clients()
    return page
