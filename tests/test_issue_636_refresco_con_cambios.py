"""#636: refresco automático solo cuando los datos visibles cambiaron.

Cubre la huella por ruta (una consulta agregada por modelo), el timer de
multiestación, la red de seguridad de 120 s, el bloqueo con modal/popup, la
página restaurada de órdenes de carga y el scroll de cuenta corriente.
"""

from __future__ import annotations

import os
from datetime import date, datetime, timedelta, timezone

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from conftest import _master_data

_QAPP = None


def _future_updated_at(days: int = 1) -> datetime:
    """Un updated_at posterior al actual, sin depender de la resolución del reloj."""
    return datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(days=days)


def _app():
    global _QAPP
    from PyQt5.QtWidgets import QApplication

    if _QAPP is None:
        _QAPP = QApplication.instance() or QApplication([])
    return _QAPP


def _admin_user(username: str):
    from app.models.security import User, UserProfile
    from app.services.permission_service import PermissionService

    PermissionService().seed_defaults()
    profile = UserProfile.get(UserProfile.name == "Administrador")
    return User.create(username=username, password_hash="x", profile=profile)


def _products_window(username: str):
    from app.ui.desktop_app import FemagDesktopWindow
    from app.ui.multi_station_refresh_extension import (
        install_multi_station_refresh_extension,
    )

    install_multi_station_refresh_extension()
    _app()
    user = _admin_user(username)
    _master_data()
    window = FemagDesktopWindow(user=user, demo_mode=True)
    window._navigate_to_route("products")
    window.show()
    _app().processEvents()
    page = window.stack.currentWidget()
    return window, page


def _counting_page_refresh(page) -> list[int]:
    calls: list[int] = []
    original = page.refresh

    def counted(*args, **kwargs):
        calls.append(1)
        return original(*args, **kwargs)

    page.refresh = counted
    return calls


# ------------------------------------------------------------------ huella


def test_huella_usa_una_consulta_agregada_por_modelo(db, monkeypatch):
    from app.models.masters import Product
    from app.services import data_fingerprint_service as fingerprint

    Product.create(name="Producto huella", unit="kg")
    calls: list[str] = []
    original_execute = db.execute_sql

    def counting_execute(sql, params=None, commit=None):
        calls.append(sql)
        return original_execute(sql, params, commit)

    monkeypatch.setattr(db, "execute_sql", counting_execute)
    first = fingerprint.route_fingerprint("products")

    assert len(calls) == len(fingerprint.ROUTE_MODELS["products"])
    for sql in calls:
        assert "COUNT(*)" in sql
        assert "MAX(" in sql
        assert "SUM(" in sql
    assert first == tuple(
        fingerprint._model_fingerprint(model)
        for model in fingerprint.ROUTE_MODELS["products"]
    )
    mysql_sum = fingerprint._updated_at_sum_expression("mysql", "`updated_at`")
    sqlite_sum = fingerprint._updated_at_sum_expression("sqlite", '"updated_at"')
    assert mysql_sum == "SUM(UNIX_TIMESTAMP(`updated_at`))"
    assert "SUM(" in sqlite_sum and "julianday" in sqlite_sum


def test_mapa_cubre_rutas_y_modelos_de_las_pantallas(db):
    from app.services.data_fingerprint_service import ROUTE_MODELS

    required_routes = {
        "clients",
        "addresses",
        "products",
        "drivers",
        "carriers",
        "trucks",
        "salespeople",
        "vat_types",
        "product_price_bulk",
        "remittances",
        "f150",
        "load_orders",
        "customer_ledger",
        "supplier_ledger",
        "suppliers",
        "treasury",
        "avisos",
        "managerial_dashboard",
        "product_profitability",
        "stock_count",
        "stock_initial_inventory",
    }
    assert required_routes <= set(ROUTE_MODELS)

    def names(route: str) -> set[str]:
        return {model.__name__ for model in ROUTE_MODELS[route]}

    assert {
        "Remittance",
        "LoadOrder",
        "LoadOrderDestination",
        "LoadOrderProduct",
        "LoadOrderPallet",
        "LoadOrderPalletAllocation",
        "LoadOrderLooseAllocation",
    } <= names("load_orders")
    assert {"Client", "ClientAccountMovement", "ClientPayment", "LoadOrder"} <= names(
        "customer_ledger"
    )
    assert {"Supplier", "SupplierDocument", "SupplierPayment", "CashAccount"} <= names(
        "supplier_ledger"
    )
    assert {"CashAccount", "CashMovement", "CashTransfer"} <= names("treasury")
    assert {"StockCount", "StockCountLine", "Product", "StockMovement"} <= names(
        "stock_count"
    )
    assert {"Product", "StockMovement"} <= names("stock_initial_inventory")
    assert {"LoadOrder", "LoadOrderProduct", "Product"} <= names(
        "product_profitability"
    )


def test_huella_managerial_dashboard_cambia_con_presupuesto_nuevo(db):
    from app.models.budgets import Budget
    from app.services.data_fingerprint_service import route_fingerprint

    data = _master_data()
    before = route_fingerprint("managerial_dashboard")
    Budget.create(
        budget_number=1,
        client=data["client"],
        origin=Budget.ORIGIN_MANUAL,
    )
    after = route_fingerprint("managerial_dashboard")
    assert after != before


def test_huella_clients_cambia_con_parametro_nuevo(db):
    from app.models.system import AppParameter
    from app.services.data_fingerprint_service import route_fingerprint

    _master_data()
    before = route_fingerprint("clients")
    AppParameter.create(key="clients.test.636", value="1")
    after = route_fingerprint("clients")
    assert after != before


# ------------------------------------------------------------------ timer


def test_sin_cambios_no_refresca_y_los_cambios_si_lo_disparan(db):
    from app.models.masters import Product
    from app.ui.multi_station_refresh_extension import _refresh_visible_route

    window, page = _products_window("refresh_changes")
    calls = _counting_page_refresh(page)
    try:
        _refresh_visible_route(window)
        _refresh_visible_route(window)
        assert calls == []

        created = Product.create(name="Producto nuevo desde otra estación", unit="kg")
        _refresh_visible_route(window)
        assert len(calls) == 1

        later = _future_updated_at()
        Product.update(
            name="Producto editado desde otra estación", updated_at=later
        ).where(Product.id == created.id).execute()
        assert Product.get_by_id(created.id).name == "Producto editado desde otra estación"
        _refresh_visible_route(window)
        assert len(calls) == 2

        # Edición de una fila cuyo updated_at queda POR DEBAJO del máximo:
        # COUNT, MAX(id) y MAX(updated_at) no cambian, pero la SUMA sí.
        max_other = Product.create(name="Producto máximo reloj", unit="kg")
        Product.update(updated_at=later + timedelta(days=1)).where(
            Product.id == max_other.id
        ).execute()
        _refresh_visible_route(window)
        assert len(calls) == 3
        Product.update(
            name="Editado con reloj atrasado",
            updated_at=datetime(2020, 1, 1, 12, 0, 0),
        ).where(Product.id == created.id).execute()
        assert Product.get_by_id(created.id).name == "Editado con reloj atrasado"
        _refresh_visible_route(window)
        assert len(calls) == 4

        Product.delete().where(Product.id == max_other.id).execute()
        _refresh_visible_route(window)
        assert len(calls) == 5

        _refresh_visible_route(window)
        assert len(calls) == 5
    finally:
        window.close()


def test_navegar_refresca_siempre_y_guarda_huella_previa(db):
    from app.models.masters import Product
    from app.ui.multi_station_refresh_extension import _refresh_visible_route

    window, page = _products_window("refresh_navigation")
    try:
        original_refresh = page.refresh
        calls: list[int] = []

        def counted(*args, **kwargs):
            calls.append(1)
            return original_refresh(*args, **kwargs)

        page.refresh = counted
        window._navigate_to_route("vat_types")
        window._navigate_to_route("products")
        assert len(calls) == 1  # navegar refresca siempre, aunque no cambie nada
        _refresh_visible_route(window)
        assert len(calls) == 1  # ya quedó guardada la huella de esta pantalla

        # La huella se toma ANTES de refrescar: si el refresco modifica datos,
        # el siguiente tick lo detecta y vuelve a refrescar.
        target = Product.create(name="Producto navegación 636", unit="kg")
        mutated = {"done": False}

        def refresh_with_write(*args, **kwargs):
            calls.append(1)
            result = original_refresh(*args, **kwargs)
            if not mutated["done"]:
                mutated["done"] = True
                Product.update(
                    name="Cambio durante el refresco",
                    updated_at=_future_updated_at(2),
                ).where(Product.id == target.id).execute()
            return result

        page.refresh = refresh_with_write
        window._refresh_route("products")
        before_tick = len(calls)
        _refresh_visible_route(window)
        assert len(calls) == before_tick + 1
        assert Product.get_by_id(target.id).name == "Cambio durante el refresco"
    finally:
        window.close()


def test_red_seguridad_120s_con_reloj_monotonico_inyectable(db, monkeypatch):
    import app.ui.multi_station_refresh_extension as extension

    clock = {"now": 1000.0}
    monkeypatch.setattr(extension, "_monotonic_clock", lambda: clock["now"])
    window, page = _products_window("refresh_safety")
    calls = _counting_page_refresh(page)
    try:
        clock["now"] = 1119.9
        extension._refresh_visible_route(window)
        assert calls == []

        clock["now"] = 1120.0
        extension._refresh_visible_route(window)
        assert len(calls) == 1
    finally:
        window.close()


def test_modal_o_popup_abierto_no_refresca_y_reintenta_despues(db):
    from PyQt5.QtCore import QPoint
    from PyQt5.QtWidgets import QDialog, QMenu

    from app.models.masters import Product
    from app.ui.multi_station_refresh_extension import _refresh_visible_route

    window, page = _products_window("refresh_modal")
    calls = _counting_page_refresh(page)
    dialog = None
    menu = None
    try:
        product = Product.get_by_id(
            Product.select(Product.id).order_by(Product.id).first().id
        )
        Product.update(
            name="Cambio con modal abierto",
            updated_at=_future_updated_at(),
        ).where(Product.id == product.id).execute()

        dialog = QDialog(window)
        dialog.setModal(True)
        dialog.show()
        _app().processEvents()
        assert _app().activeModalWidget() is dialog
        _refresh_visible_route(window)
        assert calls == []

        dialog.close()
        _app().processEvents()
        _refresh_visible_route(window)
        assert len(calls) == 1

        product = Product.get_by_id(product.id)
        Product.update(
            name="Cambio con popup abierto",
            updated_at=_future_updated_at(2),
        ).where(Product.id == product.id).execute()
        menu = QMenu(window)
        menu.addAction("Opción")
        menu.popup(QPoint(0, 0))
        _app().processEvents()
        assert _app().activePopupWidget() is menu
        _refresh_visible_route(window)
        assert len(calls) == 1

        menu.close()
        _app().processEvents()
        _refresh_visible_route(window)
        assert len(calls) == 2
    finally:
        if menu is not None:
            menu.close()
        if dialog is not None:
            dialog.close()
        window.close()


def test_ruta_sin_mapear_conserva_refresco_en_cada_tick():
    from app.ui.multi_station_refresh_extension import _refresh_visible_route
    from app.services.data_fingerprint_service import ROUTE_MODELS

    class _Page:
        def __init__(self):
            self.refreshes = 0

        def isVisible(self):
            return True

        def refresh(self):
            self.refreshes += 1

    class _Stack:
        def __init__(self):
            self.page = _Page()

        def widget(self, _index):
            return self.page

    class _Window:
        _current_route = "ruta_sin_mapa_636"
        _route_indexes = {"ruta_sin_mapa_636": 0}

        def __init__(self):
            self.stack = _Stack()
            self.route_refreshes = 0

        def isVisible(self):
            return True

        def _refresh_route(self, _route):
            self.route_refreshes += 1
            self.stack.page.refresh()

    assert _Window._current_route not in ROUTE_MODELS
    window = _Window()
    _refresh_visible_route(window)
    _refresh_visible_route(window)
    assert window.route_refreshes == 2
    assert window.stack.page.refreshes == 2


def test_error_de_huella_no_rompe_y_hace_refresco_normal(db, monkeypatch):
    import app.ui.multi_station_refresh_extension as extension
    from app.models.masters import Product

    window, page = _products_window("refresh_fingerprint_error")
    calls = _counting_page_refresh(page)
    try:
        product = Product.get_by_id(
            Product.select(Product.id).order_by(Product.id).first().id
        )
        Product.update(
            name="Cambio con huella rota",
            updated_at=_future_updated_at(),
        ).where(Product.id == product.id).execute()

        def broken_fingerprint(_route):
            raise RuntimeError("base caida")

        monkeypatch.setattr(extension, "route_fingerprint", broken_fingerprint)
        extension._refresh_visible_route(window)
        assert len(calls) == 1
    finally:
        window.close()


# ------------------------------------------------------- órdenes de carga


def test_ordenes_restauradas_exponen_refresh_y_conservan_estado(db):
    from PyQt5.QtCore import Qt
    from PyQt5.QtWidgets import QComboBox, QLabel, QPushButton, QTableWidget

    from app.models.load_orders import LoadOrder
    from app.ui.desktop_app import FemagDesktopWindow
    from app.ui.form_feedback import FormFeedback
    from app.ui.load_order_workspace_restore_extension import (
        install_load_order_workspace_restore_extension,
    )
    from app.ui.multi_station_refresh_extension import (
        install_multi_station_refresh_extension,
    )

    _app()
    # Mismo orden que app/main.py: primero multiestación, después restauración.
    install_multi_station_refresh_extension()
    previous_load_order_page = FemagDesktopWindow._load_order_page
    install_load_order_workspace_restore_extension()

    user = _admin_user("load_order_636_refresh")
    data = _master_data()
    for number in range(1, 106):
        LoadOrder.create(
            order_number=number,
            date=date(2026, 12, 23),
            carrier=data["carrier"],
            driver=data["driver"],
            truck=data["truck"],
            status=LoadOrder.STATUS_CLOSED,
            created_by=user.username,
            updated_by=user.username,
        )

    window = FemagDesktopWindow(user=user, demo_mode=True)
    window.resize(950, 420)
    window._navigate_to_route("load_orders")
    window.show()
    _app().processEvents()
    try:
        page = window.stack.currentWidget()
        assert callable(getattr(page, "refresh", None))
        table = window.findChild(QTableWidget, "loadOrdersTable")
        status_filter = window.findChild(QComboBox, "loadOrderStatusFilter")
        next_button = window.findChild(QPushButton, "nextLoadOrderPageButton")
        page_label = window.findChild(QLabel, "loadOrderPageLabel")
        feedback = window.findChild(FormFeedback, "loadOrderFeedback")
        assert table is not None

        status_filter.setCurrentIndex(
            status_filter.findData(LoadOrder.STATUS_CLOSED)
        )
        _app().processEvents()
        next_button.click()
        _app().processEvents()
        assert "Página 2 de 3" in page_label.text()

        table.setCurrentCell(5, 0)
        _app().processEvents()
        selected_item = table.item(5, 0)
        selected_id = selected_item.data(Qt.UserRole)
        assert selected_id is not None
        scroll_value = 5 if table.verticalScrollBar().maximum() >= 5 else table.verticalScrollBar().maximum()
        table.verticalScrollBar().setValue(scroll_value)
        _app().processEvents()
        saved_scroll = table.verticalScrollBar().value()
        feedback.show_success("Mensaje que no se debe borrar")

        # Otra estación crea una orden: el refresco por la extensión debe
        # ejecutar page.refresh y conservar filtros, página, selección, scroll
        # y mensajes.
        LoadOrder.create(
            order_number=200,
            date=date(2026, 1, 1),
            carrier=data["carrier"],
            driver=data["driver"],
            truck=data["truck"],
            status=LoadOrder.STATUS_CLOSED,
            created_by="otra_estacion",
            updated_by="otra_estacion",
        )
        window._refresh_route("load_orders")
        _app().processEvents()

        assert status_filter.currentData() == LoadOrder.STATUS_CLOSED
        assert "Página 2 de 3" in page_label.text()
        assert "106 orden(es)" in page_label.text()
        assert table.item(5, 0).data(Qt.UserRole) == selected_id
        assert table.verticalScrollBar().value() == saved_scroll
        assert feedback.message == "Mensaje que no se debe borrar"
    finally:
        FemagDesktopWindow._load_order_page = previous_load_order_page
        window.close()


# -------------------------------------------------------- cuenta corriente


def test_cuenta_corriente_conserva_scroll_y_cliente_seleccionado(db):
    from PyQt5.QtCore import Qt

    from app.models.masters import Client
    from app.ui.customer_ledger import CustomerLedgerPage

    for index in range(45):
        Client.create(
            name=f"Cliente scroll {index:02d}",
            cuit=f"30{index:09d}",
            iva_condition="RI",
        )

    _app()
    page = CustomerLedgerPage(current_user="admin")
    page.resize(900, 420)
    page.show()
    _app().processEvents()
    try:
        table = page.clients_table
        assert table.rowCount() == 45
        assert table.verticalScrollBar().maximum() > 5

        table.setCurrentCell(10, 0)
        _app().processEvents()
        selected_id = table.item(10, 0).data(Qt.UserRole)
        table.verticalScrollBar().setValue(5)
        _app().processEvents()
        saved_scroll = table.verticalScrollBar().value()
        assert saved_scroll == 5

        page.refresh()
        _app().processEvents()
        assert table.item(table.currentRow(), 0).data(Qt.UserRole) == selected_id
        assert table.verticalScrollBar().value() == saved_scroll

        # select_client sigue llevando la selección (y la vista) al cliente pedido.
        target = Client.get(Client.name == "Cliente scroll 00")
        table.verticalScrollBar().setValue(table.verticalScrollBar().maximum())
        _app().processEvents()
        page.select_client(target)
        _app().processEvents()
        assert table.item(table.currentRow(), 0).data(Qt.UserRole) == target.id
    finally:
        page.close()
