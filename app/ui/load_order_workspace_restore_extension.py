from __future__ import annotations

import webbrowser
from pathlib import Path

from PyQt5 import sip
from PyQt5.QtCore import QDate, QEvent, QObject, QSignalBlocker, Qt, QTimer
from PyQt5.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDateEdit,
    QDialog,
    QFrame,
    QGridLayout,
    QHeaderView,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QSizePolicy,
    QStyle,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.models.load_orders import LoadOrder
from app.models.masters import Client
from app.services.load_order_closure_service import LoadOrderClosureService
from app.services.load_order_next_step_service import (
    NEXT_STEP_ARMAR_PALLETS,
    NEXT_STEP_CERRAR,
    NEXT_STEP_CREAR_REMITO,
    NEXT_STEP_EMITIR,
    NextLoadOrderStep,
    _batch_pending_remittance_destinations,
    _load_order_status_counts,
    compute_next_load_order_step,
)
from app.services.load_order_operation_service import LoadOrderOperationService
from app.services.load_order_service import LoadOrderService
from app.services.load_order_traceability_service import LoadOrderTraceabilityService
from app.ui.combo_autocomplete import enable_combo_autocomplete
from app.ui.form_feedback import FormFeedback
from app.ui.load_orders import ai_capture_url
from app.ui.load_order_stock_shortfall_dialog import emit_order_with_stock_check
from app.ui.load_order_traceability_dialog import LoadOrderTraceabilityDialog
import app.ui.desktop_app as desktop


def user_can_see_remittances(user) -> bool:
    """True si el menu del usuario incluye la pantalla de Remitos."""
    if user is None:
        return False
    try:
        from app.ui.menu import build_menu

        for section in build_menu(user):
            for item in section.items:
                if item.route_key == "remittances" or item.title == "Remitos":
                    if item.action_key is not None:
                        return True
    except Exception:
        return False
    return False


class _ThemeChangeFilter(QObject):
    """Refresca colores derivados cuando el tema cambia en la ventana."""

    _EVENTS = {QEvent.StyleChange, QEvent.PaletteChange, QEvent.PolishRequest}

    def __init__(self, callback, parent=None):
        super().__init__(parent)
        self._callback = callback
        # Un único timer single-shot hijo de la página, reutilizado en cada
        # cambio de estilo. Si la página se destruye, Qt lo destruye con ella
        # y ya no hay callback pendiente tocando widgets borrados.
        self._timer = QTimer(parent if parent is not None else self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(0)
        self._timer.timeout.connect(self._run_callback)

    def eventFilter(self, watched, event):
        if event.type() in self._EVENTS:
            # ``_aplicar_tema`` cambia el stylesheet antes de actualizar
            # ``self.theme``; se refresca en el siguiente ciclo para leer el
            # tema nuevo ya asentado.
            if not sip.isdeleted(self._timer):
                self._timer.start()
        return False

    def _run_callback(self):
        if sip.isdeleted(self):
            return
        target = getattr(self._callback, "__self__", None)
        if target is not None and sip.isdeleted(target):
            return
        self._callback()


class _ConfirmIssueLoadOrderDialog(QDialog):
    """Confirmacion previa a emitir: Cancelar es la opcion segura."""

    def __init__(
        self,
        number: str,
        clients: str,
        products: str,
        parent=None,
    ):
        super().__init__(parent)
        self.setObjectName("confirmIssueLoadOrderDialog")
        self.setWindowTitle("Emitir orden")
        self.setModal(True)
        self.setWindowModality(Qt.ApplicationModal)
        self.setMinimumWidth(460)
        layout = QVBoxLayout(self)
        title = QLabel(f"¿Emitir la orden {number}?")
        title.setObjectName("confirmIssueTitleLabel")
        title.setWordWrap(True)
        layout.addWidget(title)
        detail = QLabel(f"Cliente: {clients}\nProductos:\n{products}")
        detail.setObjectName("confirmIssueDetailLabel")
        detail.setWordWrap(True)
        layout.addWidget(detail)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.cancel_button = QPushButton("Cancelar")
        self.cancel_button.setObjectName("confirmIssueCancelButton")
        self.cancel_button.setDefault(True)
        self.issue_button = QPushButton("Emitir")
        self.issue_button.setObjectName("confirmIssueAcceptButton")
        self.issue_button.setProperty("uiRole", "primary")
        buttons.addWidget(self.cancel_button)
        buttons.addWidget(self.issue_button)
        layout.addLayout(buttons)
        self.cancel_button.clicked.connect(self.reject)
        self.issue_button.clicked.connect(self.accept)
        self.cancel_button.setFocus()

    def showEvent(self, event):
        super().showEvent(event)
        self.raise_()
        self.activateWindow()
        app = QApplication.instance()
        if app is not None:
            app.setActiveWindow(self)
        self.cancel_button.setFocus()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            event.accept()
            self.reject()
            return
        super().keyPressEvent(event)


class _BudgetSendChoiceDialog(QDialog):
    """Permite enviar solo una de las dos partes de la facturacion.

    Solo se muestra cuando la orden esta partida. Sin reparto hay un solo
    presupuesto y no hay nada que elegir, asi que no se agrega un paso extra al
    caso comun.
    """

    def __init__(self, order_number: int, parent=None):
        super().__init__(parent)
        from app.models.budgets import Budget

        self.setObjectName("budgetSendChoiceDialog")
        self.setWindowTitle("Enviar presupuestos")
        self.setMinimumWidth(440)
        layout = QVBoxLayout(self)
        intro = QLabel(
            f"La OC-{order_number:06d} esta partida en dos presupuestos. "
            "Elija cuales quiere generar ahora."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)
        self.inmediato_check = QCheckBox("Facturado ahora")
        self.inmediato_check.setObjectName("budgetSendInmediatoCheck")
        self.inmediato_check.setChecked(True)
        self.diferido_check = QCheckBox("A facturar después")
        self.diferido_check.setObjectName("budgetSendDiferidoCheck")
        self.diferido_check.setChecked(True)
        layout.addWidget(self.inmediato_check)
        layout.addWidget(self.diferido_check)
        botones = QHBoxLayout()
        botones.addStretch(1)
        cancelar = QPushButton("Cancelar")
        cancelar.setObjectName("budgetSendCancelButton")
        self.confirm_button = QPushButton("Generar")
        self.confirm_button.setObjectName("budgetSendConfirmButton")
        self.confirm_button.setDefault(True)
        botones.addWidget(cancelar)
        botones.addWidget(self.confirm_button)
        layout.addLayout(botones)
        cancelar.clicked.connect(self.reject)
        self.confirm_button.clicked.connect(self._validate_and_accept)
        self._timings = (Budget.TIMING_IMMEDIATE, Budget.TIMING_DEFERRED)

    def _validate_and_accept(self) -> None:
        if not self.selected_timings():
            return
        self.accept()

    def selected_timings(self) -> list[str]:
        chosen = []
        if self.inmediato_check.isChecked():
            chosen.append(self._timings[0])
        if self.diferido_check.isChecked():
            chosen.append(self._timings[1])
        return chosen


_INSTALLED = False


def install_load_order_workspace_restore_extension() -> None:
    """Restaura el workspace operativo base de órdenes de carga."""
    global _INSTALLED
    desktop.FemagDesktopWindow._load_order_page = _restored_load_order_page
    _INSTALLED = True


def _restored_load_order_page(self):
    spec = desktop.build_load_order_workspace_spec()
    page = desktop._page(spec.title, spec.subtitle)
    page.setObjectName("loadOrdersPage")
    layout = page.layout()
    service = LoadOrderService(current_user=self.shell.username)
    closure_service = LoadOrderClosureService(current_user=self.shell.username)
    traceability_service = LoadOrderTraceabilityService(
        current_user=self.shell.username
    )
    operation_service = LoadOrderOperationService(
        current_user=self.shell.username,
        prints_dir=desktop.LOAD_ORDER_PRINTS_DIR,
    )
    selected_order_id: dict[str, int | None] = {"value": None}
    refreshing_selection: dict[str, bool] = {"value": False}
    page_state = {"page": 1, "page_size": 50, "total": 0, "pages": 1}
    row_ui_state: dict[int, dict] = {}
    filters_expanded = {"value": False}

    feedback = FormFeedback("loadOrderFeedback")
    can_view_remittances = user_can_see_remittances(self.user)

    # --- Encabezado: titulo a la izquierda y acciones a la derecha ---------
    heading_item = layout.takeAt(0)
    heading = heading_item.widget()
    header_row = QHBoxLayout()
    header_row.setSpacing(8)
    header_row.addWidget(heading)
    header_row.addStretch(1)

    new_button = desktop._action_button("newLoadOrderButton", "Nueva orden")
    desktop._set_button_icon(new_button, QStyle.SP_FileIcon)
    # El helper agrega primero "Reparar cta. corriente" a la fila y lo muestra
    # recien despues de estar en el layout (#726). Va antes que la accion
    # principal para que el administrador lo encuentre primero.
    repair_button, refresh_repair_count = desktop._ledger_repair_button(
        self, header_row
    )
    header_row.addWidget(new_button)
    layout.insertLayout(0, header_row)
    layout.setContentsMargins(22, 12, 22, 10)
    layout.setSpacing(6)
    layout.insertWidget(2, desktop._load_order_metrics_strip(service))

    left_panel = QFrame()
    left_panel.setObjectName("contentPanel")
    left_layout = QVBoxLayout(left_panel)
    left_layout.setContentsMargins(10, 8, 10, 8)
    left_layout.setSpacing(6)

    # --- Botones de accion existentes --------------------------------------
    edit_button = desktop._action_button("editLoadOrderButton", "Editar", secondary=True)
    detail_button = desktop._action_button("detailLoadOrderButton", "Ver detalle", secondary=True)
    history_button = desktop._action_button("historyLoadOrderButton", "Historial", secondary=True)
    pallets_button = desktop._action_button("palletsLoadOrderButton", "Pallets", secondary=True)
    issue_button = desktop._action_button("issueLoadOrderButton", "Emitir", secondary=True)
    close_button = desktop._action_button("closeLoadOrderButton", "Cerrar", secondary=True)
    print_button = desktop._action_button("printLoadOrderButton", "Imprimir", secondary=True)
    reprint_button = desktop._action_button("reprintLoadOrderButton", "Reimprimir", secondary=True)
    budget_button = desktop._action_button("budgetLoadOrderButton", "Presupuesto", secondary=True)
    traceability_button = desktop._action_button(
        "editLoadOrderTraceabilityButton", "Lote / fecha", secondary=True
    )
    capture_button = desktop._action_button(
        "aiCaptureLoadOrderButton", "Importar foto/PDF", secondary=True
    )
    annul_button = desktop._action_button("annulLoadOrderButton", "Anular", secondary=True)
    annul_button.setProperty("uiRole", "danger")

    desktop._set_button_icon(detail_button, QStyle.SP_FileDialogInfoView)
    desktop._set_button_icon(history_button, QStyle.SP_FileDialogInfoView)
    desktop._set_button_icon(reprint_button, QStyle.SP_BrowserReload)
    desktop._set_button_icon(traceability_button, QStyle.SP_DialogSaveButton)
    desktop._set_button_icon(capture_button, QStyle.SP_FileDialogStart)
    desktop._set_button_icon(annul_button, QStyle.SP_TrashIcon)

    can_reprint = desktop._can_reprint_load_orders(self.user)
    reprint_button.setVisible(can_reprint)
    can_edit_traceability = desktop._can_edit_load_order_traceability(self.user)
    traceability_button.setVisible(can_edit_traceability)
    capture_button.setVisible(can_edit_traceability)

    # Los disparadores viejos viven en un contenedor oculto con padre real:
    # nunca quedan como ventana propia y no son la unica via a la accion.
    legacy_actions_host = QWidget(page)
    legacy_actions_host.setObjectName("legacyLoadOrderActions")
    legacy_actions_layout = QHBoxLayout(legacy_actions_host)
    legacy_actions_layout.setContentsMargins(0, 0, 0, 0)
    for legacy_button in (
        detail_button,
        history_button,
        reprint_button,
        traceability_button,
        capture_button,
        annul_button,
    ):
        legacy_actions_layout.addWidget(legacy_button)
    legacy_actions_host.setVisible(False)
    left_layout.addWidget(legacy_actions_host)

    # --- Busqueda rapida y filtros rapidos ---------------------------------
    order_filter = QLineEdit()
    order_filter.setObjectName("loadOrderNumberFilter")
    order_filter.setPlaceholderText("Ej.: OC-990034")

    client_filter = QComboBox()
    client_filter.setObjectName("loadOrderClientFilter")
    enable_combo_autocomplete(
        client_filter,
        placeholder="Buscar cliente...",
        hint="Escribí parte del nombre para filtrar clientes.",
    )
    client_filter.addItem("Todos los clientes", None)
    try:
        client_rows = Client.select().where(Client.active == True).order_by(Client.name)  # noqa: E712
    except Exception:
        client_rows = []
    for client in client_rows:
        client_filter.addItem(client.name, client.id)

    pending_filter_data = tuple(LoadOrder.PENDING_STATUSES)
    status_filter = QComboBox()
    status_filter.setObjectName("loadOrderStatusFilter")
    status_filter.addItem("Todos los estados", None)
    status_filter.addItem("Pendientes", pending_filter_data)
    for status in (*LoadOrder.ACTIVE_STATUSES, *LoadOrder.FINAL_STATUSES):
        status_filter.addItem(desktop._display_status(status), status)

    date_enabled = QCheckBox("Filtrar fecha")
    date_enabled.setObjectName("loadOrderDateFilterEnabled")
    date_filter = QDateEdit()
    date_filter.setObjectName("loadOrderDateFilter")
    date_filter.setCalendarPopup(True)
    date_filter.setDisplayFormat("dd/MM/yyyy")
    date_filter.setDate(QDate.currentDate())
    date_filter.setEnabled(False)
    date_enabled.toggled.connect(date_filter.setEnabled)

    quick_search = QLineEdit()
    quick_search.setObjectName("loadOrderQuickSearchInput")
    quick_search.setPlaceholderText(
        "Buscar en toda la base por cliente, transportista, chofer, patente o "
        "artículo..."
    )
    quick_search.setClearButtonEnabled(True)
    quick_search.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    pending_filter_button = desktop._action_button(
        "pendingLoadOrderFilterButton", "Pendientes 0", secondary=True
    )
    issued_filter_button = desktop._action_button(
        "issuedLoadOrderFilterButton", "Emitidas 0", secondary=True
    )
    all_filter_button = desktop._action_button(
        "allLoadOrderFilterButton", "Todas", secondary=True
    )
    for quick_button in (
        pending_filter_button,
        issued_filter_button,
        all_filter_button,
    ):
        quick_button.setCheckable(True)
        quick_button.setStyleSheet(
            "QPushButton:checked { background: #155db5; color: white; border-color: #155db5; }"
        )
    quick_filter_group = QButtonGroup(page)
    quick_filter_group.setExclusive(True)
    for quick_button in (
        pending_filter_button,
        issued_filter_button,
        all_filter_button,
    ):
        quick_filter_group.addButton(quick_button)
    all_filter_button.setChecked(True)

    more_filters_button = desktop._action_button(
        "moreLoadOrderFiltersButton", "Más filtros", secondary=True
    )
    more_filters_button.setCheckable(True)

    search_row = QHBoxLayout()
    search_row.setSpacing(8)
    search_row.addWidget(quick_search, 1)
    search_row.addWidget(pending_filter_button)
    search_row.addWidget(issued_filter_button)
    search_row.addWidget(all_filter_button)
    search_row.addWidget(more_filters_button)
    left_layout.addLayout(search_row)

    filters = QFrame()
    filters.setObjectName("loadOrderFilters")
    filters_layout = QGridLayout(filters)
    filters_layout.setContentsMargins(8, 6, 8, 6)
    filters_layout.setHorizontalSpacing(10)
    filters_layout.setVerticalSpacing(6)

    filters_layout.addWidget(QLabel("Orden"), 0, 0)
    filters_layout.addWidget(order_filter, 1, 0)
    filters_layout.addWidget(QLabel("Cliente"), 0, 1)
    filters_layout.addWidget(client_filter, 1, 1)
    filters_layout.addWidget(QLabel("Estado"), 0, 2)
    filters_layout.addWidget(status_filter, 1, 2)
    filters_layout.addWidget(date_enabled, 0, 3)
    date_container = QHBoxLayout()
    date_container.setContentsMargins(0, 0, 0, 0)
    date_container.setSpacing(6)
    date_filter.setMinimumWidth(max(160, date_filter.fontMetrics().horizontalAdvance("00/00/0000") + 88))
    date_container.addWidget(date_filter)
    filters_layout.addLayout(date_container, 1, 3)

    search_button = desktop._action_button("searchLoadOrderButton", "Aplicar")
    clear_filters_button = desktop._action_button(
        "clearLoadOrderFiltersButton", "Limpiar", secondary=True
    )
    filters_layout.addWidget(search_button, 0, 4)
    filters_layout.addWidget(clear_filters_button, 1, 4)
    for combo in (client_filter, status_filter):
        combo.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
    filters_layout.setColumnStretch(1, 1)
    filters_layout.setColumnStretch(2, 1)
    filters.setVisible(False)
    left_layout.addWidget(filters)

    results_label = QLabel("")
    results_label.setObjectName("loadOrderResultsLabel")
    left_layout.addWidget(results_label)
    left_layout.addWidget(feedback)

    columns = (*spec.table_columns[:5], "Pallets", spec.table_columns[6], "Sigue")
    table = QTableWidget(0, len(columns))
    table.setObjectName("loadOrdersTable")
    table.setHorizontalHeaderLabels(columns)
    header = table.horizontalHeader()
    header.setSectionResizeMode(QHeaderView.ResizeToContents)
    for column in (2, 4):
        header.setSectionResizeMode(column, QHeaderView.Stretch)
    table.verticalHeader().setVisible(False)
    table.setShowGrid(False)
    table.setSelectionBehavior(QTableWidget.SelectRows)
    table.setSelectionMode(QTableWidget.SingleSelection)
    table.setAlternatingRowColors(True)
    table.setSortingEnabled(False)

    # --- Barra de la orden elegida -----------------------------------------
    selected_bar = QFrame()
    selected_bar.setObjectName("loadOrderSelectedBar")
    selected_bar.setStyleSheet(
        "QPushButton { padding-left: 4px; padding-right: 4px; font-weight: 600; }"
        "QPushButton:disabled { background: rgba(128, 145, 165, 32); color: #778699; border-color: rgba(128, 145, 165, 48); }"
    )
    selected_bar_layout = QVBoxLayout(selected_bar)
    selected_bar_layout.setContentsMargins(4, 4, 4, 4)
    selected_bar_layout.setSpacing(2)

    selected_number_label = QLabel("")
    selected_number_label.setObjectName("selectedLoadOrderNumberLabel")
    selected_client_label = QLabel("")
    selected_client_label.setObjectName("selectedLoadOrderClientLabel")
    selected_client_label.setMinimumWidth(1)
    selected_status_label = QLabel("")
    selected_status_label.setObjectName("selectedLoadOrderStatusLabel")

    remittance_button = desktop._action_button(
        "createRemittanceLoadOrderButton", "Crear remito", secondary=True
    )
    more_actions_button = desktop._action_button(
        "moreLoadOrderActionsButton", "Más", secondary=True
    )
    for label in (selected_number_label, selected_client_label, selected_status_label):
        label.setFixedHeight(label.fontMetrics().height() + 4)
    summary = QHBoxLayout()
    summary.setSpacing(12)
    summary.addWidget(selected_number_label)
    summary.addWidget(selected_client_label)
    summary.addWidget(selected_status_label)
    summary.addStretch(1)
    selected_bar_layout.addLayout(summary)
    actions = QHBoxLayout()
    actions.setSpacing(4)
    for button in (
        edit_button, pallets_button, issue_button, remittance_button,
        budget_button, print_button, close_button, more_actions_button,
    ):
        actions.addWidget(button, 1)
    selected_bar_layout.addLayout(actions)
    left_layout.addWidget(selected_bar)
    left_layout.addWidget(table, 1)
    step_buttons = {
        NEXT_STEP_ARMAR_PALLETS: pallets_button,
        NEXT_STEP_EMITIR: issue_button,
        NEXT_STEP_CREAR_REMITO: remittance_button,
        NEXT_STEP_CERRAR: close_button,
    }

    pagination_row = QHBoxLayout()
    pagination_row.setSpacing(8)
    previous_page_button = desktop._action_button(
        "previousLoadOrderPageButton", "Anterior", secondary=True
    )
    next_page_button = desktop._action_button(
        "nextLoadOrderPageButton", "Siguiente", secondary=True
    )
    page_label = QLabel("Página 1 de 1 · 0 orden(es)")
    page_label.setObjectName("loadOrderPageLabel")
    pagination_row.addWidget(previous_page_button)
    pagination_row.addWidget(next_page_button)
    pagination_row.addStretch(1)
    pagination_row.addWidget(page_label)
    left_layout.addLayout(pagination_row)

    layout.addWidget(left_panel, 1)

    # --- Menu "Más" ---------------------------------------------------------
    more_menu = QMenu(page)
    more_menu.setObjectName("loadOrderMoreMenu")
    menu_entries: list[tuple[str, QPushButton, object]] = []

    def _add_menu_action(key: str, text: str, button: QPushButton):
        action = more_menu.addAction(text)
        action.setObjectName(f"loadOrderMoreAction_{key}")
        action.triggered.connect(button.click)
        menu_entries.append((key, button, action))
        return action

    _add_menu_action("detail", "Ver detalle", detail_button)
    _add_menu_action("history", "Historial", history_button)
    traceability_action = _add_menu_action(
        "traceability", "Lote / fecha", traceability_button
    )
    capture_action = _add_menu_action(
        "capture", "Importar foto/PDF", capture_button
    )
    reprint_action = _add_menu_action(
        "reprint", "Reimprimir", reprint_button
    )
    more_menu.addSeparator()
    _add_menu_action("annul", "Anular", annul_button)
    traceability_action.setVisible(can_edit_traceability)
    capture_action.setVisible(can_edit_traceability)
    reprint_action.setVisible(can_reprint)
    more_actions_button.setMenu(more_menu)

    def _sync_menu_actions() -> None:
        for _key, button, action in menu_entries:
            action.setEnabled(button.isEnabled())

    def _parsed_order_number() -> int | None:
        raw = order_filter.text().strip().upper()
        if not raw:
            return None
        digits = "".join(ch for ch in raw if ch.isdigit())
        return int(digits) if digits else None

    def _selected_client() -> Client | None:
        text = client_filter.currentText().strip()
        index = client_filter.findText(text, Qt.MatchFixedString)
        if index < 0:
            return None
        client_id = client_filter.itemData(index)
        return Client.get_by_id(client_id) if client_id else None

    def _hidden_active_filter_count() -> int:
        active = 0
        if order_filter.text().strip():
            active += 1
        if client_filter.currentData() is not None:
            active += 1
        status_value = status_filter.currentData()
        if status_value not in (
            None,
            pending_filter_data,
            LoadOrder.STATUS_ISSUED,
        ):
            active += 1
        if date_enabled.isChecked():
            active += 1
        return active

    def _update_more_filters_label() -> None:
        count = _hidden_active_filter_count()
        if not filters_expanded["value"] and count:
            more_filters_button.setText(f"Más filtros ({count})")
            more_filters_button.setToolTip(
                f"{count} filtro(s) activo(s) oculto(s). Clic para mostrarlos."
            )
        else:
            more_filters_button.setText("Más filtros")
            more_filters_button.setToolTip(
                "Ocultar filtros." if filters_expanded["value"] else "Mostrar filtros."
            )

    def _sync_quick_button(kind: str | None) -> None:
        target = {
            "pending": pending_filter_button,
            "issued": issued_filter_button,
            "all": all_filter_button,
        }.get(kind)
        # El grupo exclusivo no deja desmarcar el boton activo sin cambiar a
        # otro; se afloja un instante para representar "ninguno".
        quick_filter_group.setExclusive(False)
        try:
            for button in (
                pending_filter_button,
                issued_filter_button,
                all_filter_button,
            ):
                with QSignalBlocker(button):
                    button.setChecked(button is target)
        finally:
            quick_filter_group.setExclusive(True)

    def _quick_kind_for_status_value(status_value) -> str | None:
        if status_value is None:
            return "all"
        if isinstance(status_value, tuple):
            return "pending"
        if status_value == LoadOrder.STATUS_ISSUED:
            return "issued"
        if status_value == LoadOrder.STATUS_PENDING:
            return "pending"
        return None

    def _sync_quick_from_combo() -> None:
        _sync_quick_button(_quick_kind_for_status_value(status_filter.currentData()))

    def _set_status_combo_to(kind: str) -> None:
        with QSignalBlocker(status_filter):
            if kind == "pending":
                index = status_filter.findData(pending_filter_data)
            elif kind == "issued":
                index = status_filter.findData(LoadOrder.STATUS_ISSUED)
            else:
                index = status_filter.findData(None)
            if index >= 0:
                status_filter.setCurrentIndex(index)
        _sync_quick_button(kind)

    def _refresh_status_colors() -> None:
        theme = getattr(self, "theme", None)
        for row in range(table.rowCount()):
            item = table.item(row, 6)
            if item is None:
                continue
            status = item.data(Qt.UserRole)
            if status:
                item.setForeground(desktop._status_color(status, theme))

    def refresh(*, page_number: int | None = None) -> None:
        if not hasattr(service, "list_orders_page"):
            feedback.show_info("Paginación de órdenes no disponible en la capa funcional.")
            return
        restore_scroll = page_number is None
        scroll_value = table.verticalScrollBar().value()
        horizontal_scroll_value = table.horizontalScrollBar().value()
        if page_number is not None:
            page_state["page"] = max(1, int(page_number))

        day = date_filter.date().toPyDate() if date_enabled.isChecked() else None
        search_text = quick_search.text().strip() or None
        status_value = status_filter.currentData()
        client = _selected_client()

        rows, total = service.list_orders_page(
            page=page_state["page"],
            page_size=page_state["page_size"],
            search=search_text,
            status=status_value,
            client=client,
            day=day,
            order_number=_parsed_order_number(),
        )
        page_state["total"] = total
        page_state["pages"] = max(
            1,
            (total + page_state["page_size"] - 1) // page_state["page_size"],
        )
        if page_state["page"] > page_state["pages"]:
            page_state["page"] = page_state["pages"]
            rows, total = service.list_orders_page(
                page=page_state["page"],
                page_size=page_state["page_size"],
                search=search_text,
                status=status_value,
                client=client,
                day=day,
                order_number=_parsed_order_number(),
            )
            page_state["total"] = total

        snapshots = (
            service.build_grid_snapshots(rows)
            if hasattr(service, "build_grid_snapshots")
            else {}
        )
        pending_counts, issued_counts = _load_order_status_counts()
        pending_by_order = _batch_pending_remittance_destinations(rows)

        selected_id = selected_order_id["value"]
        if rows and not any(order.id == selected_id for order in rows):
            selected_id = rows[0].id
            selected_order_id["value"] = selected_id

        row_ui_state.clear()
        refreshing_selection["value"] = True
        try:
            table.setRowCount(len(rows))
            selected_row = 0
            theme = getattr(self, "theme", None)
            for row_index, order in enumerate(rows):
                snapshot = snapshots.get(order.id) or {}
                composition = snapshot.get("composition")
                if composition is None:
                    composition = service.composition(order)
                pending_ids = pending_by_order.get(order.id, [])
                step = compute_next_load_order_step(
                    order.status,
                    can_issue=bool(getattr(composition, "can_issue", False)),
                    has_pending_remittance=bool(pending_ids),
                    can_view_remittances=can_view_remittances,
                )
                display_status = desktop._display_status(order.status)
                values = (
                    desktop._format_order_number(order.order_number),
                    order.date.strftime("%d/%m/%Y"),
                    snapshot.get("clients_summary", ""),
                    snapshot.get("deliveries_summary", ""),
                    snapshot.get("products_summary", ""),
                    desktop._load_order_pallet_progress_from_composition(composition),
                    display_status,
                    step.sigue,
                )
                for column, value in enumerate(values):
                    table.setItem(row_index, column, QTableWidgetItem(value))
                table.item(row_index, 0).setData(Qt.UserRole, order.id)
                status_item = table.item(row_index, 6)
                status_item.setData(Qt.UserRole, order.status)
                status_item.setForeground(desktop._status_color(order.status, theme))
                row_ui_state[order.id] = {
                    "snapshot": snapshot,
                    "composition": composition,
                    "step": step,
                    "pending_destination_ids": list(pending_ids),
                    "number": desktop._format_order_number(order.order_number),
                    "client": snapshot.get("clients_summary", ""),
                    "status": display_status,
                }
                if order.id == selected_id:
                    selected_row = row_index
            if rows:
                table.setCurrentCell(selected_row, 0)
            else:
                selected_order_id["value"] = None
                clear_detail()
        finally:
            refreshing_selection["value"] = False

        if rows:
            load_selected(selected_row)

        pending_filter_button.setText(f"Pendientes {pending_counts}")
        issued_filter_button.setText(f"Emitidas {issued_counts}")
        _sync_quick_from_combo()

        active_filters = bool(
            order_filter.text().strip()
            or quick_search.text().strip()
            or status_filter.currentData()
            or client_filter.currentData()
            or date_enabled.isChecked()
        )
        mode = "filtradas" if active_filters else "más recientes"
        results_label.setText(
            f"Mostrando {len(rows)} de {page_state['total']} órdenes {mode} "
            "en esta página."
        )
        page_label.setText(
            f"Página {page_state['page']} de {page_state['pages']} · "
            f"{page_state['total']} orden(es)"
        )
        previous_page_button.setEnabled(page_state["page"] > 1)
        next_page_button.setEnabled(page_state["page"] < page_state["pages"])
        if restore_scroll:
            # El timer refresca sin mover la grilla que el operador está viendo.
            table.verticalScrollBar().setValue(scroll_value)
            table.horizontalScrollBar().setValue(horizontal_scroll_value)
        # Contador de ordenes sin cuenta corriente EN el boton: la senal de
        # que hay plata que no esta registrada (#726).
        refresh_repair_count()
        _update_more_filters_label()

    def selected_order() -> LoadOrder | None:
        if selected_order_id["value"] is None:
            return None
        return LoadOrder.get_by_id(selected_order_id["value"])

    def _set_selected_bar(order: LoadOrder | None, step: NextLoadOrderStep | None) -> None:
        info = row_ui_state.get(order.id, {}) if order else {}
        selected_number_label.setText(info.get("number", ""))
        selected_client_label.setText(info.get("client", ""))
        selected_client_label.setToolTip(selected_client_label.text())
        selected_status_label.setText(info.get("status", ""))
        target = step_buttons.get(step.key) if step else None
        remittance_button.setEnabled(target is remittance_button)
        for button in step_buttons.values():
            primary = button is target and button.isEnabled()
            role = "primary" if primary else "secondary"
            if button.property("uiRole") != role:
                button.setProperty("uiRole", role)
                button.setProperty("secondary", not primary)
                button.style().unpolish(button)
                button.style().polish(button)
                button.update()

    def load_selected(row: int) -> None:
        if refreshing_selection["value"] or row < 0:
            return
        item = table.item(row, 0)
        if item is None or item.data(Qt.UserRole) is None:
            return
        order = LoadOrder.get_by_id(item.data(Qt.UserRole))
        selected_order_id["value"] = order.id
        set_action_state(order)

    def clear_detail() -> None:
        for button in (
            issue_button,
            edit_button,
            detail_button,
            history_button,
            pallets_button,
            close_button,
            reprint_button,
            traceability_button,
            capture_button,
        ):
            button.setEnabled(False)
        traceability_button.setToolTip(
            "Seleccione una orden para corregir lote y fechas."
        )
        capture_button.setToolTip(
            "Seleccione una orden para importar lote y fechas desde una foto o PDF."
        )
        _set_selected_bar(None, None)
        _sync_menu_actions()

    def set_action_state(order: LoadOrder) -> None:
        is_pending = order.is_unissued
        is_issued = order.status == LoadOrder.STATUS_ISSUED
        is_annulled = order.status == LoadOrder.STATUS_ANNULLED
        issue_button.setEnabled(is_pending)
        edit_button.setEnabled(is_pending)
        detail_button.setEnabled(True)
        history_button.setEnabled(True)
        pallets_button.setEnabled(order.is_unissued or order.pallets.exists())
        close_button.setEnabled(is_issued)
        has_original_print = desktop._has_printed_load_order(order)
        reprint_button.setEnabled(can_reprint and has_original_print)
        traceability_button.setEnabled(can_edit_traceability and not is_annulled)
        capture_button.setEnabled(can_edit_traceability and not is_annulled)
        if is_annulled:
            traceability_button.setToolTip(
                "No se puede editar la trazabilidad de una orden anulada."
            )
            capture_button.setToolTip(
                "No se puede importar lote y fechas en una orden anulada."
            )
        else:
            traceability_button.setToolTip(
                "Corregir lote y fechas de cada contenido de la orden."
            )
            capture_button.setToolTip(
                "Importar lote y fechas desde una foto o PDF de la orden."
            )
        info = row_ui_state.get(order.id)
        step = info.get("step") if info else None
        if step is None:
            pending_ids = _batch_pending_remittance_destinations([order]).get(order.id, [])
            composition = service.composition(order)
            step = compute_next_load_order_step(
                order.status,
                can_issue=bool(getattr(composition, "can_issue", False)),
                has_pending_remittance=bool(pending_ids),
                can_view_remittances=can_view_remittances,
            )
        _set_selected_bar(order, step)
        _sync_menu_actions()

    def open_detail_dialog() -> None:
        order = selected_order()
        if order is None:
            feedback.show_warning("Seleccione una orden para ver el detalle.", focus_widget=table)
            return
        desktop.LoadOrderDetailDialog(order, self).exec_()

    def open_history_dialog() -> None:
        order = selected_order()
        if order is None:
            feedback.show_warning("Seleccione una orden para ver su historial.", focus_widget=table)
            return
        desktop.LoadOrderHistoryDialog(order, self).exec_()

    def open_traceability_dialog() -> None:
        order = selected_order()
        if order is None:
            feedback.show_warning(
                "Seleccione una orden para corregir lote y fechas.",
                focus_widget=table,
            )
            return
        if not can_edit_traceability:
            feedback.show_error(
                "No tiene permiso para cargar lote y fechas en ordenes de carga.",
                focus_widget=table,
            )
            return
        if order.status == LoadOrder.STATUS_ANNULLED:
            feedback.show_warning(
                "No se puede editar la trazabilidad de una orden anulada.",
                focus_widget=table,
            )
            return
        dialog = LoadOrderTraceabilityDialog(traceability_service, order, self)
        if dialog.exec_() != QDialog.Accepted:
            return
        if dialog.updated_count:
            feedback.show_success(
                "Lote y fecha actualizados. Pendiente de sincronización con la nube."
            )
        else:
            feedback.show_info("No hubo cambios en lote o fechas.")
        refresh()

    def open_capture() -> None:
        order = selected_order()
        if order is None:
            feedback.show_warning(
                "Seleccione una orden para importar lote y fechas.",
                focus_widget=table,
            )
            return
        if not can_edit_traceability:
            feedback.show_error(
                "No tiene permiso para cargar lote y fechas en ordenes de carga.",
                focus_widget=table,
            )
            return
        if order.status == LoadOrder.STATUS_ANNULLED:
            feedback.show_warning(
                "No se puede importar lote y fechas en una orden anulada.",
                focus_widget=table,
            )
            return
        url = ai_capture_url(order)
        if not url:
            feedback.show_warning(
                "Configure la URL del servidor web en Configuración > Parámetros > Servidor web "
                "antes de importar desde foto o PDF.",
                focus_widget=table,
            )
            return
        webbrowser.open(url)

    def open_new_order_dialog() -> None:
        dialog = desktop.LoadOrderEntryDialog(service, self.shell.username, self)
        if dialog.exec_() == QDialog.Accepted and dialog.created_order is not None:
            selected_order_id["value"] = dialog.created_order.id
            refresh()
            feedback.show_success(
                f"Orden {desktop._format_order_number(dialog.created_order.order_number)} guardada."
            )

    def open_edit_order_dialog() -> None:
        order = selected_order()
        if order is None:
            feedback.show_warning("Seleccione una orden para editar.", focus_widget=table)
            return
        if not order.is_unissued:
            feedback.show_warning("Solo se pueden editar ordenes pendientes.", focus_widget=table)
            return
        dialog = desktop.LoadOrderEntryDialog(service, self.shell.username, self, order=order)
        if dialog.exec_() == QDialog.Accepted and dialog.created_order is not None:
            selected_order_id["value"] = dialog.created_order.id
            refresh()
            feedback.show_success(
                f"Orden {desktop._format_order_number(dialog.created_order.order_number)} actualizada."
            )

    def open_pallets_dialog() -> None:
        order = selected_order()
        if order is None:
            feedback.show_warning("Seleccione una orden para preparar sus pallets.", focus_widget=table)
            return
        if order.is_unissued:
            try:
                service.validate_merchandise_uniqueness(order)
            except ValueError as exc:
                feedback.show_error(
                    f"No se pueden armar los pallets: {exc} Edite la orden para corregirla."
                )
                return
        if not order.is_unissued and not order.pallets.exists():
            feedback.show_warning(
                "La orden seleccionada no tiene pallets para consultar.", focus_widget=table
            )
            return
        read_only = not order.is_unissued
        dialog = desktop.LoadOrderPalletDialog(service, order, self, read_only=read_only)
        if dialog.exec_() == QDialog.Accepted:
            selected_order_id["value"] = order.id
            refresh()
            feedback.show_success(
                f"Pallets de la orden {desktop._format_order_number(order.order_number)} guardados."
            )

    def _issue_summary(order: LoadOrder) -> tuple[str, str, str]:
        snapshot = {}
        try:
            if hasattr(service, "build_grid_snapshots"):
                snapshot = (service.build_grid_snapshots([order]) or {}).get(order.id, {})
        except Exception:
            snapshot = {}
        clients = snapshot.get("clients_summary", "")
        products = snapshot.get("products_text", "")
        if not products or products == "-":
            products = snapshot.get("products_summary", "")
        return (
            desktop._format_order_number(order.order_number),
            clients or "-",
            products or "-",
        )

    def confirm_issue(order: LoadOrder) -> bool:
        number, clients, products = _issue_summary(order)
        dialog = _ConfirmIssueLoadOrderDialog(
            number,
            clients,
            products,
            page,
        )
        return dialog.exec_() == QDialog.Accepted

    def issue() -> None:
        order = selected_order()
        if order is None:
            feedback.show_warning("Seleccione una orden para emitir.", focus_widget=table)
            return
        if not confirm_issue(order):
            return
        try:
            issued = emit_order_with_stock_check(
                operation_service, order, parent=page
            )
        except Exception as exc:
            feedback.show_error(str(exc), focus_widget=table)
            return
        if issued is None:
            # El operador cancelo el aviso de stock insuficiente: la orden
            # queda como estaba, sin tocar ningun libro.
            return
        selected_order_id["value"] = issued.id
        refresh()
        feedback.show_success(
            f"Orden {desktop._format_order_number(issued.order_number)} emitida."
        )

    def annul() -> None:
        order = selected_order()
        if order is None:
            feedback.show_warning("Seleccione una orden para anular.", focus_widget=table)
            return
        if not desktop._can_annul_load_orders(self.user):
            feedback.show_error(
                "No tiene permiso para anular ordenes de carga.",
                focus_widget=table,
            )
            return
        dialog = desktop.LoadOrderAnnulDialog(order, self)
        if dialog.exec_() != QDialog.Accepted:
            return
        try:
            annulled = operation_service.annul(
                order,
                reason=dialog.reason(),
            )
            selected_order_id["value"] = annulled.id
            refresh()
            feedback.show_success(
                f"Orden {desktop._format_order_number(annulled.order_number)} anulada."
            )
        except Exception as exc:
            feedback.show_error(str(exc), focus_widget=table)

    def close_order() -> None:
        order = selected_order()
        if order is None:
            feedback.show_warning("Seleccione una orden para cerrar.", focus_widget=table)
            return
        if order.status != LoadOrder.STATUS_ISSUED:
            feedback.show_warning("Solo se pueden cerrar ordenes emitidas.", focus_widget=table)
            return
        dialog = desktop.LoadOrderClosureDialog(
            order=order,
            current_user=self.shell.username,
            service=closure_service,
            parent=self,
        )
        if dialog.exec_() == QDialog.Accepted and dialog.closure() is not None:
            closure = dialog.closure()
            closed = LoadOrder.get_by_id(closure.order.id)
            selected_order_id["value"] = closed.id
            refresh()
            feedback.show_success(
                f"Orden {desktop._format_order_number(closed.order_number)} cerrada: "
                f"{closure_service.payment_status(closure).replace('_', ' ')}."
            )

    def print_order() -> None:
        order = selected_order()
        if order is None:
            feedback.show_warning("Seleccione una orden para imprimir.", focus_widget=table)
            return
        try:
            path = operation_service.print_order(order)
            resolved_path = Path(path).resolve()
            feedback.show_success(f"PDF generado correctamente: {resolved_path}")

            export_excel = desktop.QMessageBox.question(
                page,
                "Exportar armado de pallets",
                "¿Desea exportar el armado de pallets a Excel para editarlo fuera de FEMAG?",
                desktop.QMessageBox.Yes | desktop.QMessageBox.No,
                desktop.QMessageBox.No,
            )

            excel_path = None
            if export_excel == desktop.QMessageBox.Yes:
                excel_path = operation_service.export_pallet_layout_xlsx(order).resolve()
                feedback.show_success(
                    f"PDF generado correctamente: {resolved_path}\n"
                    f"Excel de armado de pallets generado: {excel_path}"
                )

            try:
                desktop._open_print_output(resolved_path)
            except Exception as open_exc:
                feedback.show_warning(
                    f"PDF generado correctamente: {resolved_path}. "
                    f"No se pudo abrir automaticamente: {open_exc}"
                )

            if excel_path is not None:
                try:
                    desktop._open_print_output(excel_path)
                except Exception as open_exc:
                    feedback.show_warning(
                        f"Excel generado correctamente: {excel_path}. "
                        f"No se pudo abrir automaticamente: {open_exc}"
                    )

            set_action_state(order)
        except Exception as exc:
            feedback.show_error(str(exc), focus_widget=table)

    def reprint_order() -> None:
        order = selected_order()
        if order is None:
            feedback.show_warning("Seleccione una orden para reimprimir.", focus_widget=table)
            return
        try:
            path = operation_service.reprint_order(order, can_reprint=can_reprint)
            resolved_path = Path(path).resolve()
            feedback.show_success(f"Reimpresión generada correctamente: {resolved_path}")
            try:
                desktop._open_print_output(resolved_path)
            except Exception as open_exc:
                feedback.show_warning(
                    f"Reimpresión generada correctamente: {resolved_path}. "
                    f"No se pudo abrir automaticamente: {open_exc}"
                )
            set_action_state(order)
        except Exception as exc:
            feedback.show_error(str(exc), focus_widget=table)

    def print_budget() -> None:
        order = selected_order()
        if order is None:
            feedback.show_warning("Seleccione una orden para presupuestar.", focus_widget=table)
            return
        try:
            timing = None
            if len(operation_service.budget_timings_for_order(order)) > 1:
                dialog = _BudgetSendChoiceDialog(order.order_number, table)
                if dialog.exec_() != QDialog.Accepted:
                    return
                elegidas = dialog.selected_timings()
                timing = elegidas[0] if len(elegidas) == 1 else None
            # Los presupuestos y los sobres salen en la misma operacion (#740).
            # La llamada de presupuestos queda tal cual estaba: el PDF de
            # presupuesto no se toca.
            paths = operation_service.export_budgets(order, timing=timing)
            envelopes = operation_service.export_envelopes(order, timing=timing)
            if not paths:
                feedback.show_warning(
                    "La orden no tiene presupuestos para generar.", focus_widget=table
                )
                return
            resolved_paths = [Path(path).resolve() for path in paths]
            partes = {path.stem for path in resolved_paths}
            mensaje = (
                f"Se generaron {len(resolved_paths)} presupuesto(s): "
                + ", ".join(sorted(partes))
                + "."
            )
            if envelopes.paths:
                mensaje += (
                    f" Se generaron {len(envelopes.paths)} sobre(s), uno por presupuesto."
                )
            if envelopes.failures:
                feedback.show_warning(
                    mensaje
                    + " Sobres que no se pudieron generar: "
                    + "; ".join(
                        f"{fallo.client_name} ({fallo.reason})"
                        for fallo in envelopes.failures
                    ),
                    focus_widget=table,
                )
            else:
                feedback.show_success(mensaje)
            for resolved in resolved_paths:
                try:
                    desktop._open_print_output(resolved)
                except Exception:
                    pass
            # Los sobres se abren tambien: son los papelitos que hay que
            # rotular y imprimir en la Epson.
            for envelope in envelopes.paths:
                try:
                    desktop._open_print_output(Path(envelope).resolve())
                except Exception:
                    pass
        except Exception as exc:
            feedback.show_error(str(exc), focus_widget=table)

    def clear_filters() -> None:
        order_filter.clear()
        client_filter.setCurrentIndex(0)
        quick_search.clear()
        with QSignalBlocker(status_filter):
            status_filter.setCurrentIndex(status_filter.findData(None))
        _sync_quick_button("all")
        date_enabled.setChecked(False)
        date_filter.setDate(QDate.currentDate())
        page_state["page"] = 1
        refresh(page_number=1)

    def apply_filters() -> None:
        _sync_quick_from_combo()
        page_state["page"] = 1
        refresh(page_number=1)

    def previous_page() -> None:
        if page_state["page"] > 1:
            refresh(page_number=page_state["page"] - 1)

    def next_page() -> None:
        if page_state["page"] < page_state["pages"]:
            refresh(page_number=page_state["page"] + 1)

    def select_quick_filter(kind: str) -> None:
        _set_status_combo_to(kind)
        page_state["page"] = 1
        refresh(page_number=1)

    def toggle_more_filters() -> None:
        filters_expanded["value"] = not filters_expanded["value"]
        filters.setVisible(filters_expanded["value"])
        more_filters_button.setChecked(filters_expanded["value"])
        _update_more_filters_label()

    def _create_remittance_for_order(order: LoadOrder) -> None:
        info = row_ui_state.get(order.id, {})
        pending_ids = list(info.get("pending_destination_ids") or [])
        destination_id = pending_ids[0] if len(pending_ids) == 1 else None
        self._navigate_to_route("remittances")
        remittances_page = self.stack.currentWidget() if hasattr(self, "stack") else None
        from_order = getattr(remittances_page, "_from_order", None)
        if not callable(from_order):
            feedback.show_warning(
                "No se pudo abrir la pantalla de Remitos.", focus_widget=table
            )
            return
        from_order(order_id=order.id, destination_id=destination_id)
        # Al volver del selector (haya creado o cancelado) se recalcula la
        # grilla para que "Sigue" refleje los remitos vigentes.
        refresh()

    def create_remittance() -> None:
        order = selected_order()
        if order is not None and order.status == LoadOrder.STATUS_ISSUED:
            _create_remittance_for_order(order)

    quick_search_timer = QTimer(page)
    quick_search_timer.setSingleShot(True)
    quick_search_timer.setInterval(250)
    quick_search_timer.timeout.connect(apply_filters)
    quick_search.textChanged.connect(lambda _text: quick_search_timer.start())
    quick_search.returnPressed.connect(apply_filters)
    status_filter.currentIndexChanged.connect(
        lambda _index: apply_filters()
    )

    pending_filter_button.clicked.connect(
        lambda _checked=False: select_quick_filter("pending")
    )
    issued_filter_button.clicked.connect(
        lambda _checked=False: select_quick_filter("issued")
    )
    all_filter_button.clicked.connect(
        lambda _checked=False: select_quick_filter("all")
    )
    more_filters_button.clicked.connect(
        lambda _checked=False: toggle_more_filters()
    )

    order_filter.textChanged.connect(lambda _text: _update_more_filters_label())
    client_filter.currentIndexChanged.connect(
        lambda _index: _update_more_filters_label()
    )
    status_filter.currentIndexChanged.connect(
        lambda _index: _update_more_filters_label()
    )
    date_enabled.toggled.connect(lambda _checked: _update_more_filters_label())

    table.currentCellChanged.connect(
        lambda row, _column, _previous_row, _previous_column: load_selected(row)
    )
    table.cellDoubleClicked.connect(lambda _row, _column: open_detail_dialog())
    new_button.clicked.connect(open_new_order_dialog)
    edit_button.clicked.connect(open_edit_order_dialog)
    detail_button.clicked.connect(open_detail_dialog)
    history_button.clicked.connect(open_history_dialog)
    pallets_button.clicked.connect(open_pallets_dialog)
    search_button.clicked.connect(apply_filters)
    clear_filters_button.clicked.connect(clear_filters)
    order_filter.returnPressed.connect(apply_filters)
    previous_page_button.clicked.connect(previous_page)
    next_page_button.clicked.connect(next_page)
    issue_button.clicked.connect(issue)
    close_button.clicked.connect(close_order)
    annul_button.clicked.connect(annul)
    print_button.clicked.connect(print_order)
    reprint_button.clicked.connect(reprint_order)
    budget_button.clicked.connect(print_budget)
    traceability_button.clicked.connect(open_traceability_dialog)
    capture_button.clicked.connect(open_capture)
    remittance_button.clicked.connect(create_remittance)

    theme_filter = _ThemeChangeFilter(_refresh_status_colors, page)
    self.installEventFilter(theme_filter)
    page.installEventFilter(theme_filter)
    page._theme_change_filter = theme_filter
    # La multiestación usa este método para refrescar sin perder la selección (#636).
    page.refresh = refresh

    _update_more_filters_label()
    refresh()
    return page
