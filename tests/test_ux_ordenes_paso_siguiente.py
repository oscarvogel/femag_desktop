from datetime import date

import pytest

from conftest import _master_data


@pytest.fixture(autouse=True)
def _tema_aislado(tmp_path, monkeypatch):
    """Cada test lee y escribe la preferencia de tema en una carpeta temporal."""
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    from PyQt5.QtCore import QCoreApplication, QEvent

    from app.ui.theme import Theme, save_theme
    from app.ui.desktop_app import FemagDesktopWindow
    from app.ui.load_order_workspace_restore_extension import _restored_load_order_page

    monkeypatch.setattr(FemagDesktopWindow, "_load_order_page", _restored_load_order_page)
    save_theme(Theme.LIGHT, tmp_path / "FEMAG Desktop")
    existing = set(_app().topLevelWidgets())
    yield
    for widget in set(_app().topLevelWidgets()) - existing:
        if isinstance(widget, FemagDesktopWindow):
            widget.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


APP = None


def _app():
    global APP
    from PyQt5.QtWidgets import QApplication

    APP = QApplication.instance() or QApplication([])
    return APP


def _user(username, profile_name="Administrador"):
    from app.models.security import User, UserProfile
    from app.services.permission_service import PermissionService

    PermissionService().seed_defaults()
    profile = UserProfile.get(UserProfile.name == profile_name)
    return User.create(username=username, password_hash="x", profile=profile)


def _window(user, *, show=True, width=None, height=None):
    from app.ui.desktop_app import FemagDesktopWindow

    app = _app()
    window = FemagDesktopWindow(user=user, demo_mode=True)
    if width is not None and height is not None:
        window.setFixedSize(width, height)
    if show:
        window.show()
    window._navigate_to_route("load_orders")
    app.processEvents()
    return window


def _page(window):
    return window.stack.widget(window._route_indexes["load_orders"])


def _row_for_order(table, order):
    from app.ui.desktop_app import _format_order_number

    number = _format_order_number(order.order_number)
    for row in range(table.rowCount()):
        item = table.item(row, 0)
        if item is not None and item.text() == number:
            return row
    raise AssertionError(f"No se encontro {number} en la grilla")


def _create_order(service, data, *, number=None, status=None, destinations=None):
    payload = {
        "carrier": data["carrier"],
        "driver": data["driver"],
        "truck": data["truck"],
        "destinations": destinations
        or [
            {
                "client": data["client"],
                "delivery_address": data["address"],
                "products": [{"product": data["product"], "quantity": 10}],
            }
        ],
        "pallets": [],
    }
    order = service.create_order(**payload)
    if status is not None:
        order.status = status
        order.save()
    return order


def _raw_order(data, number, status):
    from app.models.load_orders import LoadOrder

    return LoadOrder.create(
        order_number=number,
        date=date.today(),
        carrier=data["carrier"],
        driver=data["driver"],
        truck=data["truck"],
        status=status,
        created_by="ux_test",
        updated_by="ux_test",
    )


def _complete(order, username):
    from conftest import _complete_order_for_issue

    _complete_order_for_issue(order, username)
    from app.models.load_orders import LoadOrder

    return LoadOrder.get_by_id(order.id)


def _contrast_ratio(foreground: str, background: str) -> float:
    def luminance(hex_color: str) -> float:
        value = hex_color.lstrip("#")
        channels = [int(value[index : index + 2], 16) / 255.0 for index in (0, 2, 4)]

        def linear(channel: float) -> float:
            if channel <= 0.03928:
                return channel / 12.92
            return ((channel + 0.055) / 1.055) ** 2.4

        red, green, blue = (linear(channel) for channel in channels)
        return 0.2126 * red + 0.7152 * green + 0.0722 * blue

    first = luminance(foreground)
    second = luminance(background)
    lighter = max(first, second)
    darker = min(first, second)
    return (lighter + 0.05) / (darker + 0.05)


def test_regla_del_paso_siguiente_es_pura_y_cubre_todos_los_casos():
    from app.models.load_orders import LoadOrder
    from app.services.load_order_next_step_service import (
        NEXT_STEP_ARMAR_PALLETS,
        NEXT_STEP_CERRAR,
        NEXT_STEP_CREAR_REMITO,
        NEXT_STEP_EMITIR,
        NEXT_STEP_VER_DETALLE,
        compute_next_load_order_step,
    )

    step = compute_next_load_order_step(LoadOrder.STATUS_PENDING, can_issue=False)
    assert (step.key, step.label, step.sigue) == (
        NEXT_STEP_ARMAR_PALLETS,
        "Armar pallets",
        "Armar pallets",
    )

    step = compute_next_load_order_step(
        LoadOrder.STATUS_LEGACY_DRAFT, can_issue=True
    )
    assert (step.key, step.label, step.sigue) == (
        NEXT_STEP_EMITIR,
        "Emitir",
        "Emitir",
    )

    step = compute_next_load_order_step(
        LoadOrder.STATUS_ISSUED,
        has_pending_remittance=True,
        can_view_remittances=True,
    )
    assert (step.key, step.label, step.sigue) == (
        NEXT_STEP_CREAR_REMITO,
        "Crear remito",
        "Crear remito",
    )

    step = compute_next_load_order_step(
        LoadOrder.STATUS_ISSUED,
        has_pending_remittance=True,
        can_view_remittances=False,
    )
    assert (step.key, step.label, step.sigue) == (
        NEXT_STEP_CERRAR,
        "Cerrar",
        "Cerrar",
    )

    step = compute_next_load_order_step(
        LoadOrder.STATUS_ISSUED,
        has_pending_remittance=False,
        can_view_remittances=True,
    )
    assert (step.key, step.label, step.sigue) == (
        NEXT_STEP_CERRAR,
        "Cerrar",
        "Cerrar",
    )

    step = compute_next_load_order_step(LoadOrder.STATUS_CLOSED)
    assert (step.key, step.label, step.sigue) == (
        NEXT_STEP_VER_DETALLE,
        "Ver detalle",
        "Terminada",
    )

    step = compute_next_load_order_step(LoadOrder.STATUS_ANNULLED)
    assert (step.key, step.label, step.sigue) == (
        NEXT_STEP_VER_DETALLE,
        "Ver detalle",
        "Anulada",
    )


def test_encabezado_busqueda_grilla_y_menu_conservan_todas_las_acciones(db):
    from PyQt5.QtWidgets import QFrame, QLabel, QPushButton, QTableWidget

    from app.services.load_order_service import LoadOrderService

    app = _app()
    user = _user("ux_ordenes_layout")
    data = _master_data()
    service = LoadOrderService(current_user=user.username)
    pending = _create_order(service, data)
    issued = _raw_order(data, pending.order_number + 1, "Emitida")

    window = _window(user)
    page = _page(window)
    table = window.findChild(QTableWidget, "loadOrdersTable")

    headers = [
        table.horizontalHeaderItem(column).text()
        for column in range(table.columnCount())
    ]
    assert headers == [
        "N° orden",
        "Fecha",
        "Clientes",
        "Destinos",
        "Productos",
        "Pallets",
        "Estado",
        "Sigue",
    ]

    new_button = window.findChild(QPushButton, "newLoadOrderButton")
    repair_button = window.findChild(QPushButton, "repairLedgerLoadOrderButton")
    assert new_button.text() == "Nueva orden"
    assert new_button.isVisible()
    assert repair_button.text() == "Reparar cta. corriente"
    assert repair_button.isVisible()

    table.setCurrentCell(_row_for_order(table, pending), 0)
    app.processEvents()

    from PyQt5.QtWidgets import QLineEdit

    quick_input = window.findChild(QLineEdit, "loadOrderQuickSearchInput")
    assert quick_input is not None
    assert quick_input.isVisible()

    filter_buttons = {
        button.text(): button
        for button in page.findChildren(QPushButton)
        if button.objectName().endswith("LoadOrderFilterButton")
    }
    assert any(text.startswith("Pendientes ") for text in filter_buttons)
    assert any(text.startswith("Emitidas ") for text in filter_buttons)
    all_button = page.findChild(QPushButton, "allLoadOrderFilterButton")
    assert all_button.text() == "Todas"
    assert all_button.isChecked()

    filters = window.findChild(QFrame, "loadOrderFilters")
    assert filters.isHidden()
    more_filters = page.findChild(QPushButton, "moreLoadOrderFiltersButton")
    assert more_filters.text() == "Más filtros"
    more_filters.click()
    app.processEvents()
    assert not filters.isHidden()
    more_filters.click()
    app.processEvents()
    assert filters.isHidden()

    from PyQt5.QtWidgets import QLineEdit

    window.findChild(QLineEdit, "loadOrderNumberFilter").setText("OC-1")
    app.processEvents()
    assert more_filters.text().startswith("Más filtros (")
    more_filters.click()
    window.findChild(QPushButton, "clearLoadOrderFiltersButton").click()
    app.processEvents()

    bar = window.findChild(QFrame, "loadOrderSelectedBar")
    assert bar is not None
    table.setCurrentCell(_row_for_order(table, pending), 0)
    app.processEvents()
    number_label = window.findChild(QLabel, "selectedLoadOrderNumberLabel")
    client_label = window.findChild(QLabel, "selectedLoadOrderClientLabel")
    status_label = window.findChild(QLabel, "selectedLoadOrderStatusLabel")
    assert window.findChild(QPushButton, "nextStepLoadOrderButton") is None
    assert number_label.text().startswith("OC-")
    assert client_label.text() == data["client"].name
    assert status_label.text() == "Pendiente"
    buttons = sorted(bar.findChildren(QPushButton), key=lambda b: b.x())
    assert [b.text() for b in buttons] == [
        "Editar", "Pallets", "Emitir", "Crear remito", "Presupuesto", "Imprimir", "Cerrar", "Más"
    ]
    assert all(b.isVisible() for b in buttons)
    assert bar.geometry().bottom() < table.y()

    for object_name in (
        "newLoadOrderButton",
        "editLoadOrderButton",
        "detailLoadOrderButton",
        "historyLoadOrderButton",
        "palletsLoadOrderButton",
        "issueLoadOrderButton",
        "createRemittanceLoadOrderButton",
        "closeLoadOrderButton",
        "printLoadOrderButton",
        "reprintLoadOrderButton",
        "budgetLoadOrderButton",
        "editLoadOrderTraceabilityButton",
        "aiCaptureLoadOrderButton",
        "annulLoadOrderButton",
    ):
        button = window.findChild(QPushButton, object_name)
        assert button is not None
        assert not button.isWindow()

    more_button = page.findChild(QPushButton, "moreLoadOrderActionsButton")
    assert more_button.text() == "Más"
    menu = more_button.menu()
    assert menu is not None
    action_texts = [action.text() for action in menu.actions() if not action.isSeparator()]
    assert action_texts == [
        "Ver detalle",
        "Historial",
        "Lote / fecha",
        "Importar foto/PDF",
        "Reimprimir",
        "Anular",
    ]
    actions = [action for action in menu.actions() if not action.isSeparator()]
    assert menu.actions()[-2].isSeparator()

    table.setCurrentCell(_row_for_order(table, pending), 0)
    app.processEvents()
    assert buttons[1].property("uiRole") == "primary"
    assert window.findChild(QPushButton, "issueLoadOrderButton").isEnabled()

    table.setCurrentCell(_row_for_order(table, issued), 0)
    app.processEvents()
    assert buttons[6].property("uiRole") == "primary"
    assert not window.findChild(QPushButton, "issueLoadOrderButton").isEnabled()
    assert window.findChild(QPushButton, "closeLoadOrderButton").isEnabled()
    assert actions[0].isEnabled() and actions[1].isEnabled()
    assert actions[2].isEnabled() == window.findChild(
        QPushButton, "editLoadOrderTraceabilityButton"
    ).isEnabled()

    window.close()


def test_pendientes_incluye_los_dos_estados_y_se_sincroniza_con_el_combo(db):
    from PyQt5.QtWidgets import QComboBox, QPushButton, QTableWidget

    from app.models.load_orders import LoadOrder
    from app.services.load_order_service import LoadOrderService

    app = _app()
    user = _user("ux_ordenes_estados")
    data = _master_data()
    service = LoadOrderService(current_user=user.username)
    _create_order(service, data, status=LoadOrder.STATUS_PENDING)
    _raw_order(data, 100, LoadOrder.STATUS_LEGACY_DRAFT)
    _raw_order(data, 101, LoadOrder.STATUS_ISSUED)
    _raw_order(data, 102, LoadOrder.STATUS_CLOSED)

    window = _window(user)
    page = _page(window)
    table = window.findChild(QTableWidget, "loadOrdersTable")
    status_combo = window.findChild(QComboBox, "loadOrderStatusFilter")
    pending_button = page.findChild(QPushButton, "pendingLoadOrderFilterButton")
    issued_button = page.findChild(QPushButton, "issuedLoadOrderFilterButton")
    all_button = page.findChild(QPushButton, "allLoadOrderFilterButton")

    assert all_button.isChecked()
    assert status_combo.currentData() is None
    assert pending_button.text() == "Pendientes 2"
    assert issued_button.text() == "Emitidas 1"

    pending_button.click()
    app.processEvents()
    assert pending_button.isChecked()
    assert status_combo.currentData() == tuple(LoadOrder.PENDING_STATUSES)
    assert table.rowCount() == 2
    column = [table.item(row, 6).text() for row in range(table.rowCount())]
    assert sorted(column) == ["Pendiente", "Pendiente"]

    issued_button.click()
    app.processEvents()
    assert issued_button.isChecked()
    assert status_combo.currentData() == LoadOrder.STATUS_ISSUED
    assert status_combo.currentText() == "Emitida"
    assert table.rowCount() == 1

    status_combo.setCurrentIndex(status_combo.findData(LoadOrder.STATUS_PENDING))
    app.processEvents()
    assert pending_button.isChecked()
    assert table.rowCount() == 1

    status_combo.setCurrentIndex(status_combo.findData(None))
    app.processEvents()
    assert all_button.isChecked()
    assert table.rowCount() == 4

    window.close()


def test_refrescar_conserva_filtros_pagina_orden_elegida_y_mensajes(db):
    from PyQt5.QtCore import Qt
    from PyQt5.QtWidgets import QPushButton, QTableWidget

    from app.models.load_orders import LoadOrder
    from app.services.load_order_service import LoadOrderService

    app = _app()
    user = _user("ux_ordenes_refresh")
    data = _master_data()
    for number in range(1, 56):
        _raw_order(data, number, LoadOrder.STATUS_CLOSED)

    window = _window(user)
    page = _page(window)
    table = window.findChild(QTableWidget, "loadOrdersTable")
    from PyQt5.QtWidgets import QCheckBox, QComboBox

    next_button = window.findChild(QPushButton, "nextLoadOrderPageButton")
    status_combo = window.findChild(QComboBox, "loadOrderStatusFilter")
    date_enabled = window.findChild(QCheckBox, "loadOrderDateFilterEnabled")
    date_enabled.setChecked(True)
    app.processEvents()
    next_button.click()
    app.processEvents()
    table.setCurrentCell(3, 0)
    app.processEvents()
    selected_id = table.item(3, 0).data(Qt.UserRole)
    from app.ui.form_feedback import FormFeedback

    feedback = window.findChild(FormFeedback, "loadOrderFeedback")
    feedback.show_success("Mensaje que debe sobrevivir al refresco")
    app.processEvents()

    page.refresh()
    app.processEvents()

    assert date_enabled.isChecked() is True
    assert status_combo.currentData() is None
    assert page.findChild(QPushButton, "nextLoadOrderPageButton").isEnabled() is False
    assert page.findChild(QPushButton, "previousLoadOrderPageButton").isEnabled() is True
    assert table.rowCount() == 5
    assert table.item(3, 0).data(Qt.UserRole) == selected_id
    assert "Mensaje que debe sobrevivir" in feedback.text()

    window.close()


def test_calculo_de_sigue_no_hace_consultas_por_fila_y_contadores_son_agregados(db, monkeypatch):
    from app.models.load_orders import LoadOrder
    from app.services.load_order_service import LoadOrderService

    app = _app()
    user = _user("ux_ordenes_consultas")
    data = _master_data()
    for index in range(5):
        _raw_order(data, 1000 + index, LoadOrder.STATUS_ISSUED)

    window = _window(user)
    page = _page(window)

    recorded: list[str] = []
    original_execute = db.execute_sql

    def counted_execute(sql, *args, **kwargs):
        recorded.append(str(sql))
        return original_execute(sql, *args, **kwargs)

    monkeypatch.setattr(db, "execute_sql", counted_execute)
    page.refresh()
    with_five = list(recorded)
    recorded.clear()

    for index in range(45):
        _raw_order(data, 2000 + index, LoadOrder.STATUS_ISSUED)

    recorded.clear()
    page.refresh()
    with_fifty = list(recorded)
    monkeypatch.setattr(db, "execute_sql", original_execute)

    assert len(with_fifty) == len(with_five)
    assert sum(1 for sql in with_fifty if "GROUP BY" in sql.upper()) == 1
    assert sum(1 for sql in with_fifty if "FROM \"remittance\"" in sql) == 1
    assert sum(
        1 for sql in with_fifty if "FROM \"loadorderdestination\"" in sql
    ) >= 1

    window.close()


def test_colores_de_estado_tienen_contraste_45_y_cambian_con_el_tema(db):
    from PyQt5.QtWidgets import QTableWidget

    from app.models.load_orders import LoadOrder
    from app.ui import desktop_app
    from app.ui.theme import Theme

    backgrounds = {
        Theme.LIGHT: ("#ffffff", "#fbfdff"),
        Theme.DARK: ("#1b222c", "#232b36"),
    }
    statuses = (
        LoadOrder.STATUS_PENDING,
        LoadOrder.STATUS_LEGACY_DRAFT,
        LoadOrder.STATUS_ISSUED,
        LoadOrder.STATUS_CLOSED,
        LoadOrder.STATUS_ANNULLED,
        "Preparacion",
        "Entregada",
        "Otro",
    )
    for theme, theme_backgrounds in backgrounds.items():
        for status in statuses:
            color = desktop_app._status_color(status, theme)
            for background in theme_backgrounds:
                assert _contrast_ratio(color.name(), background) >= 4.5, (
                    status,
                    theme,
                    color.name(),
                    background,
                )

    app = _app()
    user = _user("ux_ordenes_tema")
    data = _master_data()
    _raw_order(data, 1, LoadOrder.STATUS_ISSUED)

    window = _window(user)
    stylesheet_anterior = app.styleSheet()
    try:
        table = window.findChild(QTableWidget, "loadOrdersTable")
        light_color = table.item(0, 6).foreground().color().name()
        assert light_color == desktop_app._status_color(
            LoadOrder.STATUS_ISSUED, Theme.LIGHT
        ).name()

        window._aplicar_tema(Theme.DARK)
        app.processEvents()
        app.processEvents()
        dark_color = table.item(0, 6).foreground().color().name()
        assert dark_color == desktop_app._status_color(
            LoadOrder.STATUS_ISSUED, Theme.DARK
        ).name()
        assert dark_color != light_color
    finally:
        window.close()
        app.setStyleSheet(stylesheet_anterior)


def test_emitir_pide_confirmacion_cancelar_por_defecto_y_escape_no_emite(db, monkeypatch):
    from PyQt5.QtCore import Qt, QTimer
    from PyQt5.QtTest import QTest
    from PyQt5.QtWidgets import QDialog, QLabel, QPushButton, QTableWidget

    import app.ui.load_order_workspace_restore_extension as extension
    from app.models.load_orders import LoadOrder
    from app.services.load_order_service import LoadOrderService

    app = _app()
    user = _user("ux_ordenes_cancelar")
    data = _master_data()
    service = LoadOrderService(current_user=user.username)
    order = _complete(_create_order(service, data), user.username)

    calls = []
    real_emit = extension.emit_order_with_stock_check

    def spy_emit(operation_service, order_arg, *, parent=None):
        calls.append(order_arg.id)
        return real_emit(operation_service, order_arg, parent=parent)

    monkeypatch.setattr(extension, "emit_order_with_stock_check", spy_emit)

    window = _window(user)
    table = window.findChild(QTableWidget, "loadOrdersTable")
    row = _row_for_order(table, order)
    table.setCurrentCell(row, 0)
    app.processEvents()
    issue_button = window.findChild(QPushButton, "issueLoadOrderButton")
    assert issue_button.isEnabled()

    seen = []

    def inspect_and_escape():
        dialog = app.activeModalWidget()
        assert isinstance(dialog, QDialog)
        buttons = {
            button.text(): button for button in dialog.findChildren(QPushButton)
        }
        title = dialog.findChild(QLabel, "confirmIssueTitleLabel").text()
        detail = dialog.findChild(QLabel, "confirmIssueDetailLabel").text()
        seen.append(
            (
                dialog.cancel_button.isDefault(),
                sorted(buttons),
                title,
                detail,
            )
        )
        QTest.keyClick(dialog, Qt.Key_Escape)

    QTimer.singleShot(0, inspect_and_escape)
    issue_button.click()
    app.processEvents()

    assert seen
    cancel_is_default, button_texts, title, detail = seen[0]
    assert cancel_is_default is True
    assert "Cancelar" in button_texts and "Emitir" in button_texts
    assert f"OC-{order.order_number:06d}" in title
    assert data["client"].name in detail
    assert data["product"].name in detail
    assert calls == []
    assert LoadOrder.get_by_id(order.id).status == LoadOrder.STATUS_PENDING

    window.close()


def test_emitir_confirmado_usa_la_orden_elegida_al_abrir(db, monkeypatch):
    from PyQt5.QtCore import QTimer
    from PyQt5.QtWidgets import QDialog, QLabel, QPushButton, QTableWidget

    import app.ui.load_order_workspace_restore_extension as extension
    from app.models.load_orders import LoadOrder
    from app.services.load_order_service import LoadOrderService

    app = _app()
    user = _user("ux_ordenes_confirmar")
    data = _master_data()
    service = LoadOrderService(current_user=user.username)
    order_a = _complete(_create_order(service, data), user.username)
    order_b = _raw_order(data, order_a.order_number + 1, LoadOrder.STATUS_PENDING)

    calls = []
    real_emit = extension.emit_order_with_stock_check

    def spy_emit(operation_service, order_arg, *, parent=None):
        calls.append(order_arg.id)
        return real_emit(operation_service, order_arg, parent=parent)

    monkeypatch.setattr(extension, "emit_order_with_stock_check", spy_emit)

    window = _window(user)
    table = window.findChild(QTableWidget, "loadOrdersTable")
    table.setCurrentCell(_row_for_order(table, order_a), 0)
    app.processEvents()
    issue_button = window.findChild(QPushButton, "issueLoadOrderButton")

    seen = []

    def inspect_change_selection_and_confirm():
        dialog = app.activeModalWidget()
        assert isinstance(dialog, QDialog)
        buttons = {
            button.text(): button for button in dialog.findChildren(QPushButton)
        }
        title = dialog.findChild(QLabel, "confirmIssueTitleLabel").text()
        detail = dialog.findChild(QLabel, "confirmIssueDetailLabel").text()
        seen.append((title, detail))
        # Mientras el cuadro esta abierto, la seleccion de la grilla cambia.
        table.setCurrentCell(_row_for_order(table, order_b), 0)
        app.processEvents()
        buttons["Emitir"].click()

    QTimer.singleShot(0, inspect_change_selection_and_confirm)
    issue_button.click()
    app.processEvents()

    assert seen
    text, informative = seen[0]
    assert f"OC-{order_a.order_number:06d}" in text
    assert data["client"].name in informative
    assert data["product"].name in informative
    assert calls == [order_a.id]
    assert LoadOrder.get_by_id(order_a.id).status == LoadOrder.STATUS_ISSUED
    assert LoadOrder.get_by_id(order_b.id).status == LoadOrder.STATUS_PENDING

    window.close()


def test_crear_remito_navega_preselecciona_y_no_crea_sin_aceptar(db, monkeypatch):
    from PyQt5.QtWidgets import QDialog, QPushButton, QTableWidget

    from app.models.load_orders import LoadOrder, LoadOrderDestination
    from app.models.remittances import Remittance
    from app.services.load_order_service import LoadOrderService
    from app.ui import remittances as remittances_ui

    app = _app()
    user = _user("ux_ordenes_remito")
    data = _master_data()
    service = LoadOrderService(current_user=user.username)
    from app.models.masters import Client, ClientAddress

    second_client = Client.create(name="Cliente Dos", cuit="30700000123", iva_condition="RI")
    second_address = ClientAddress.create(
        client=second_client,
        address_type="entrega",
        province="Misiones",
        city="Obera",
        address="Ruta 2",
    )
    order = service.create_order(
        carrier=data["carrier"],
        driver=data["driver"],
        truck=data["truck"],
        destinations=[
            {
                "client": data["client"],
                "delivery_address": data["address"],
                "products": [{"product": data["product"], "quantity": 10}],
            },
            {
                "client": second_client,
                "delivery_address": second_address,
                "products": [{"product": data["product"], "quantity": 5}],
            },
        ],
        pallets=[],
    )
    order = _complete(order, user.username)
    order.status = LoadOrder.STATUS_ISSUED
    order.save()
    destinations = list(
        LoadOrderDestination.select()
        .where(LoadOrderDestination.order == order)
        .order_by(LoadOrderDestination.id)
    )
    destination_covered = destinations[0]
    destination_pending = destinations[1]
    Remittance.create(
        remittance_number="R-UX-0001",
        client=destination_covered.client,
        delivery_address=destination_covered.delivery_address,
        source_order=order,
        status=Remittance.STATUS_DRAFT,
        client_name=destination_covered.client.name,
        delivery_address_text=destination_covered.delivery_address.address,
    )

    window = _window(user)
    table = window.findChild(QTableWidget, "loadOrdersTable")
    row = _row_for_order(table, order)
    table.setCurrentCell(row, 0)
    app.processEvents()
    assert table.item(row, 7).text() == "Crear remito"
    next_button = window.findChild(QPushButton, "createRemittanceLoadOrderButton")
    assert next_button.text() == "Crear remito"
    assert next_button.isEnabled() and next_button.property("uiRole") == "primary"

    captured = {}
    before_count = Remittance.select().count()

    def fake_exec(selector):
        captured["order_id"] = selector.order_combo.currentData()
        captured["destination_id"] = selector.destination_combo.currentData()
        return QDialog.Rejected

    monkeypatch.setattr(remittances_ui.OrderDestinationDialog, "exec_", fake_exec)
    next_button.click()
    app.processEvents()

    assert window._current_route == "remittances"
    assert captured["order_id"] == order.id
    assert captured["destination_id"] == destination_pending.id
    assert Remittance.select().count() == before_count
    assert table.item(row, 7).text() == "Crear remito"
    assert next_button.text() == "Crear remito"
    assert next_button.isEnabled() and next_button.property("uiRole") == "primary"

    # El boton existente sigue abriendo el mismo selector.
    page = window.stack.currentWidget()
    from_order_button = page.findChild(QPushButton, "newRemittanceFromOrderButton")
    assert from_order_button is not None
    from_order_button.click()
    app.processEvents()
    assert Remittance.select().count() == before_count

    window.close()


def test_arbol_de_menu_decide_si_se_puede_ofrecer_crear_remito(db):
    from app.models.security import User, UserProfile
    from app.ui.load_order_workspace_restore_extension import user_can_see_remittances

    admin = _user("ux_ordenes_ve_remitos")
    assert user_can_see_remittances(admin) is True
    profile = UserProfile.create(name="Sin permisos UX")
    without_permission = User.create(
        username="ux_ordenes_sin_remitos", password_hash="x", profile=profile
    )
    assert user_can_see_remittances(without_permission) is False


def test_botones_no_se_cortan_ni_superponen_a_1366_y_1920(db):
    from PyQt5.QtCore import QPoint
    from PyQt5.QtWidgets import QPushButton

    from app.models.load_orders import LoadOrder

    app = _app()
    user = _user("ux_ordenes_geometria")
    data = _master_data()
    _raw_order(data, 1, LoadOrder.STATUS_PENDING)

    window = _window(user, width=1366, height=768)
    page = _page(window)
    page.findChild(QPushButton, "moreLoadOrderFiltersButton").click()
    app.processEvents()

    for width, height in ((1366, 768), (1920, 1080)):
        window.setFixedSize(width, height)
        app.processEvents()
        window.show()
        app.processEvents()
        from PyQt5.QtWidgets import QTableWidget
        table = page.findChild(QTableWidget, "loadOrdersTable")
        assert window.width() == width
        assert not table.horizontalScrollBar().isVisible()
        assert table.horizontalHeader().length() == table.viewport().width()
        assert table.columnWidth(7) >= table.fontMetrics().horizontalAdvance("Armar pallets") + 6
        assert table.columnWidth(5) >= table.horizontalHeader().sectionSizeHint(5)
        if width == 1366:
            narrow = [table.columnWidth(i) for i in (2, 4)]
        else:
            assert all(table.columnWidth(i) > w for i, w in zip((2, 4), narrow))
        visible_buttons = [
            button for button in page.findChildren(QPushButton) if button.isVisible()
        ]
        assert visible_buttons
        for button in visible_buttons:
            assert button.width() >= button.sizeHint().width(), (
                width,
                button.objectName(),
                button.text(),
                button.width(),
                button.sizeHint().width(),
            )
        rectangles = []
        for button in visible_buttons:
            top_left = button.mapTo(page, QPoint(0, 0))
            rectangles.append((button, top_left, top_left.x() + button.width(), top_left.y() + button.height()))
        for index, (button_a, a_tl, a_right, a_bottom) in enumerate(rectangles):
            for button_b, b_tl, b_right, b_bottom in rectangles[index + 1 :]:
                horizontal = a_tl.x() < b_right and b_tl.x() < a_right
                vertical = a_tl.y() < b_bottom and b_tl.y() < a_bottom
                assert not (horizontal and vertical), (
                    width,
                    button_a.objectName(),
                    button_b.objectName(),
                )
            page_right = page.width()
            assert a_right <= page_right + 1, (
                width,
                button_a.objectName(),
                a_right,
                page_right,
            )

    window.close()


def test_service_list_orders_page_acepta_tupla_estados_busqueda_y_paginacion(db):
    from app.models.load_orders import (
        LoadOrder,
        LoadOrderDestination,
        LoadOrderProduct,
    )
    from app.services.load_order_service import LoadOrderService

    user = _user("ux_ordenes_service_tupla")
    data = _master_data()
    service = LoadOrderService(current_user=user.username)

    def crear(number, product, status):
        order = LoadOrder.create(
            order_number=number,
            date=date.today(),
            carrier=data["carrier"],
            driver=data["driver"],
            truck=data["truck"],
            status=status,
            created_by="ux_test",
            updated_by="ux_test",
        )
        destination = LoadOrderDestination.create(
            order=order,
            client=data["client"],
            delivery_address=data["address"],
            sequence=1,
        )
        LoadOrderProduct.create(
            order=order,
            destination=destination,
            product=product,
            quantity=10,
            unit=product.unit,
        )
        return order

    main_product = data["product"]
    other_product = data["other_product"]
    pendientes = [
        crear(100, main_product, LoadOrder.STATUS_PENDING),
        crear(101, main_product, LoadOrder.STATUS_PENDING),
        crear(102, other_product, LoadOrder.STATUS_PENDING),
    ]
    emitidas = [
        crear(103, main_product, LoadOrder.STATUS_ISSUED),
        crear(104, main_product, LoadOrder.STATUS_ISSUED),
    ]
    crear(105, main_product, LoadOrder.STATUS_CLOSED)

    rows, total = service.list_orders_page(
        page=1,
        page_size=3,
        search="Fecula",
        status=(LoadOrder.STATUS_PENDING, LoadOrder.STATUS_ISSUED),
    )
    assert total == 4
    assert len(rows) == 3
    assert all(
        row.status in (LoadOrder.STATUS_PENDING, LoadOrder.STATUS_ISSUED)
        for row in rows
    )

    rows_pagina_2, total_pagina_2 = service.list_orders_page(
        page=2,
        page_size=3,
        search="Fecula",
        status=(LoadOrder.STATUS_PENDING, LoadOrder.STATUS_ISSUED),
    )
    assert total_pagina_2 == 4
    assert len(rows_pagina_2) == 1
    assert not ({row.id for row in rows} & {row.id for row in rows_pagina_2})
    assert {row.id for row in (*rows, *rows_pagina_2)} == {
        pendientes[0].id,
        pendientes[1].id,
        emitidas[0].id,
        emitidas[1].id,
    }

    rows_solo_pendientes, total_pendientes = service.list_orders_page(
        page=1,
        page_size=10,
        status=LoadOrder.STATUS_PENDING,
    )
    assert total_pendientes == 3
    assert len(rows_solo_pendientes) == 3


def test_destinos_pendientes_cuentan_un_remito_por_destino(db):
    from app.models.load_orders import (
        LoadOrder,
        LoadOrderDestination,
        LoadOrderProduct,
    )
    from app.models.remittances import Remittance
    from app.services.load_order_next_step_service import (
        _batch_pending_remittance_destinations,
    )
    from app.services.load_order_service import LoadOrderService

    user = _user("ux_ordenes_destinos_duplicados")
    data = _master_data()
    service = LoadOrderService(current_user=user.username)
    order = _create_order(service, data, status=LoadOrder.STATUS_ISSUED)
    first = LoadOrderDestination.get(LoadOrderDestination.order == order)
    second = LoadOrderDestination.create(
        order=order,
        client=first.client,
        delivery_address=first.delivery_address,
        sequence=2,
    )
    LoadOrderProduct.create(
        order=order,
        destination=second,
        product=data["product"],
        quantity=5,
        unit="kg",
    )

    def remito(number):
        return Remittance.create(
            remittance_number=number,
            client=first.client,
            delivery_address=first.delivery_address,
            source_order=order,
            status=Remittance.STATUS_DRAFT,
            client_name=first.client.name,
            delivery_address_text=first.delivery_address.address,
        )

    remito("R-UX-DUP-0001")
    assert len(_batch_pending_remittance_destinations([order])[order.id]) == 1

    remito("R-UX-DUP-0002")
    assert _batch_pending_remittance_destinations([order])[order.id] == []


def test_destino_sin_productos_no_cuenta_como_pendiente(db):
    from app.models.load_orders import LoadOrder, LoadOrderDestination
    from app.services.load_order_next_step_service import (
        _batch_pending_remittance_destinations,
    )

    data = _master_data()
    order = _raw_order(data, 5001, LoadOrder.STATUS_ISSUED)
    LoadOrderDestination.create(
        order=order,
        client=data["client"],
        delivery_address=data["address"],
        sequence=1,
    )
    assert _batch_pending_remittance_destinations([order]) == {order.id: []}


def test_estado_cerrada_anulada_o_borrador_no_marca_boton_rapido(db):
    from PyQt5.QtWidgets import QComboBox, QPushButton

    from app.models.load_orders import LoadOrder

    app = _app()
    user = _user("ux_ordenes_botones_ni")
    data = _master_data()
    _raw_order(data, 6001, LoadOrder.STATUS_CLOSED)
    _raw_order(data, 6002, LoadOrder.STATUS_ANNULLED)
    _raw_order(data, 6003, LoadOrder.STATUS_LEGACY_DRAFT)

    window = _window(user)
    page = _page(window)
    status_combo = window.findChild(QComboBox, "loadOrderStatusFilter")
    quick_buttons = (
        page.findChild(QPushButton, "pendingLoadOrderFilterButton"),
        page.findChild(QPushButton, "issuedLoadOrderFilterButton"),
        page.findChild(QPushButton, "allLoadOrderFilterButton"),
    )

    for status in (
        LoadOrder.STATUS_CLOSED,
        LoadOrder.STATUS_ANNULLED,
        LoadOrder.STATUS_LEGACY_DRAFT,
    ):
        index = status_combo.findData(status)
        assert index >= 0
        status_combo.setCurrentIndex(index)
        app.processEvents()
        assert not any(button.isChecked() for button in quick_buttons), status

    window.close()


def test_linea_de_indicadores_vuelve_debajo_del_titulo_en_una_linea(db):
    from PyQt5.QtCore import QPoint
    from PyQt5.QtWidgets import QLabel

    from app.models.load_orders import LoadOrder

    app = _app()
    user = _user("ux_ordenes_indicadores")
    data = _master_data()
    _raw_order(data, 6101, LoadOrder.STATUS_ISSUED)
    window = _window(user)
    page = _page(window)
    metrics = window.findChild(QLabel, "loadOrderMetricsStrip")
    heading = page.findChild(QLabel, "heading")
    assert metrics is not None
    assert metrics.isVisible()
    assert metrics.wordWrap() is False
    assert "\n" not in metrics.text()
    for fragment in ("Emitidas hoy", "Camiones en carga", "Entregas del día"):
        assert fragment in metrics.text()
    assert metrics.mapTo(page, QPoint(0, 0)).y() >= heading.mapTo(
        page, QPoint(0, heading.height())
    ).y()
    window.close()


def test_cambiar_tema_y_cerrar_enseguida_no_toca_widgets_destruidos(db):
    from PyQt5.QtCore import QCoreApplication, QEvent

    from app.models.load_orders import LoadOrder
    from app.ui.theme import Theme

    app = _app()
    user = _user("ux_ordenes_tema_cierre")
    data = _master_data()
    _raw_order(data, 6201, LoadOrder.STATUS_ISSUED)
    window = _window(user)
    page = _page(window)
    theme_filter = page._theme_change_filter
    assert theme_filter._timer.isSingleShot()
    assert theme_filter._timer.parent() is page
    stylesheet_anterior = app.styleSheet()
    try:
        window._aplicar_tema(Theme.DARK)
        window._aplicar_tema(Theme.LIGHT)
        window._aplicar_tema(Theme.DARK)
        window.close()
        window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        app.processEvents()
        app.processEvents()
    finally:
        app.setStyleSheet(stylesheet_anterior)


def test_user_can_see_remittances_se_calcula_una_vez_al_construir(db, monkeypatch):
    import app.ui.load_order_workspace_restore_extension as extension
    from app.models.load_orders import LoadOrder

    app = _app()
    calls = []
    real = extension.user_can_see_remittances

    def spy(user):
        calls.append(user)
        return real(user)

    monkeypatch.setattr(extension, "user_can_see_remittances", spy)
    user = _user("ux_ordenes_menu_una_vez")
    data = _master_data()
    _raw_order(data, 6301, LoadOrder.STATUS_ISSUED)
    window = _window(user)
    page = _page(window)
    assert len(calls) == 1
    page.refresh()
    page.refresh()
    app.processEvents()
    assert len(calls) == 1
    window.close()


def test_crear_remito_confirmado_refresca_la_columna_sigue(db, monkeypatch):
    from PyQt5.QtWidgets import QDialog, QPushButton, QTableWidget

    from app.models.load_orders import LoadOrder, LoadOrderDestination
    from app.models.remittances import Remittance
    from app.services.load_order_service import LoadOrderService
    from app.ui import remittances as remittances_ui

    app = _app()
    user = _user("ux_ordenes_remito_ok")
    data = _master_data()
    service = LoadOrderService(current_user=user.username)
    order = _create_order(service, data)
    order.status = LoadOrder.STATUS_ISSUED
    order.save()
    order = LoadOrder.get_by_id(order.id)
    destination = LoadOrderDestination.get(LoadOrderDestination.order == order)

    window = _window(user)
    table = window.findChild(QTableWidget, "loadOrdersTable")
    row = _row_for_order(table, order)
    assert table.item(row, 7).text() == "Crear remito"
    next_button = window.findChild(QPushButton, "createRemittanceLoadOrderButton")
    assert next_button.text() == "Crear remito"
    assert next_button.isEnabled() and next_button.property("uiRole") == "primary"

    captured = {}

    def fake_exec(selector):
        captured["order_id"] = selector.order_combo.currentData()
        captured["destination_id"] = selector.destination_combo.currentData()
        return QDialog.Accepted

    monkeypatch.setattr(remittances_ui.OrderDestinationDialog, "exec_", fake_exec)
    monkeypatch.setattr(
        remittances_ui.QMessageBox,
        "information",
        staticmethod(lambda *args, **kwargs: None),
    )
    before = Remittance.select().count()
    next_button.click()
    app.processEvents()

    assert captured["order_id"] == order.id
    assert captured["destination_id"] == destination.id
    assert Remittance.select().count() == before + 1
    created = Remittance.select().order_by(Remittance.id.desc()).first()
    assert created.source_order_id == order.id
    assert window._current_route == "remittances"
    assert table.item(row, 7).text() == "Cerrar"
    assert not next_button.isEnabled()
    window.close()


def test_fecha_del_filtro_muestra_el_ano_completo_a_1366(db):
    from PyQt5.QtWidgets import QDateEdit, QPushButton

    from app.models.load_orders import LoadOrder

    app = _app()
    user = _user("ux_ordenes_fecha_ancho")
    data = _master_data()
    _raw_order(data, 6401, LoadOrder.STATUS_PENDING)
    window = _window(user, width=1366, height=768)
    page = _page(window)
    page.findChild(QPushButton, "moreLoadOrderFiltersButton").click()
    app.processEvents()
    date_filter = window.findChild(QDateEdit, "loadOrderDateFilter")
    assert date_filter.isVisible()
    text = date_filter.text()
    assert len(text) == 10 and text[2] == "/" and text[5] == "/"
    line_edit = date_filter.lineEdit()
    assert line_edit is not None
    assert line_edit.width() >= line_edit.fontMetrics().horizontalAdvance(text), (
        date_filter.width(),
        line_edit.width(),
        text,
        line_edit.fontMetrics().horizontalAdvance(text),
    )
    window.close()


def test_grilla_muestra_seis_filas_completas_a_1366x768(db):
    from PyQt5.QtWidgets import QTableWidget

    from app.models.load_orders import LoadOrder

    app = _app()
    user = _user("ux_ordenes_seis_filas")
    data = _master_data()
    for index in range(8):
        _raw_order(data, 6500 + index, LoadOrder.STATUS_PENDING)
    window = _window(user, width=1366, height=768)
    table = window.findChild(QTableWidget, "loadOrdersTable")
    assert table.rowCount() >= 6
    app.processEvents()
    assert window.height() == 768
    rect = table.visualItemRect(table.item(5, 0))
    assert rect.isValid() and rect.top() >= 0
    assert rect.bottom() < table.viewport().height(), (
        table.viewport().height(),
        table.horizontalHeader().height(),
        table.rowHeight(0),
        rect,
    )
    window.close()


def test_acciones_fijas_y_paso_resaltado(db):
    from PyQt5.QtWidgets import QFrame, QPushButton, QTableWidget
    from app.models.load_orders import LoadOrder
    from app.services.load_order_service import LoadOrderService

    app = _app()
    user = _user("ux_acciones")
    data = _master_data()
    service = LoadOrderService(current_user=user.username)
    ready = _complete(_create_order(service, data), user.username)
    cases = [
        (ready, "Emitir"),
        (_raw_order(data, 101, LoadOrder.STATUS_PENDING), "Pallets"),
        (_raw_order(data, 102, LoadOrder.STATUS_ISSUED), "Cerrar"),
        (_raw_order(data, 103, LoadOrder.STATUS_CLOSED), None),
        (_raw_order(data, 104, LoadOrder.STATUS_ANNULLED), None),
    ]
    window = _window(user, width=1366, height=768)
    table = window.findChild(QTableWidget, "loadOrdersTable")
    bar = window.findChild(QFrame, "loadOrderSelectedBar")
    buttons = bar.findChildren(QPushButton)
    positions = [(b.text(), b.geometry()) for b in buttons]
    for order, expected in cases:
        table.setCurrentCell(_row_for_order(table, order), 0)
        app.processEvents()
        assert [(b.text(), b.geometry()) for b in buttons] == positions
        primary = [b for b in buttons if b.property("uiRole") == "primary"]
        assert [b.text() for b in primary] == ([expected] if expected else [])
        assert all(b.isEnabled() for b in primary)
        assert not bar.findChild(QPushButton, "createRemittanceLoadOrderButton").isEnabled()
    window.close()


def test_fondo_pintado_del_filtro_activo_en_ambos_temas(db):
    from PyQt5.QtWidgets import QPushButton
    from app.ui.theme import Theme

    app = _app()
    original = app.styleSheet()
    window = _window(_user("ux_filtro_color"))
    buttons = [window.findChild(QPushButton, name + "LoadOrderFilterButton")
               for name in ("pending", "issued", "all")]

    def color(button):
        image = button.grab().toImage()
        return image.pixelColor(8, image.height() // 2).name()

    try:
        for theme in (Theme.LIGHT, Theme.DARK):
            window._aplicar_tema(theme)
            for button in buttons:
                button.click()
                app.processEvents()
                assert button.isChecked()
                assert all(color(button) != color(other) for other in buttons if other != button)
    finally:
        window.close()
        app.setStyleSheet(original)
