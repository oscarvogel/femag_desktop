"""Grillas con campos: filas completas, sin "x" de borrar y "Quitar" en el remito."""

from __future__ import annotations

import os
from datetime import date
from decimal import Decimal

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

_APP = None


def _app():
    global _APP
    from PyQt5.QtGui import QFontDatabase
    from PyQt5.QtWidgets import QApplication

    _APP = QApplication.instance() or QApplication([])
    # El plugin offscreen de Windows no carga fuentes del sistema y mide cada
    # caracter como un cuadro de 14 px; con una fuente real las medidas de los
    # tests reflejan las del diálogo en pantalla.
    if not QFontDatabase().families():
        for fuente in (
            r"C:\Windows\Fonts\arial.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        ):
            if os.path.exists(fuente):
                QFontDatabase.addApplicationFont(fuente)
                break
    return _APP


@pytest.fixture(autouse=True)
def _cerrar_ventanas_de_otros_tests():
    """Destruye las ventanas que dejaron abiertos los tests anteriores.

    ``app.setStyleSheet`` reaplica el estilo a TODAS las ventanas vivas. La
    suite acumula decenas de ``FemagDesktopWindow`` sin cerrar y cada cambio
    de tema se vuelve cada vez más lento: en CI y en el RC local este archivo
    pasaba de segundos a más de veinte minutos. ``close()`` solo las oculta y
    ``deleteLater`` sin procesar no las borra: hay que despachar el borrado
    diferido y colectar los ciclos de Python que las retienen. Ningún test de
    este archivo usa ventanas ajenas.
    """
    import gc

    from PyQt5 import sip
    from PyQt5.QtCore import QCoreApplication, QEvent

    app = _app()
    for widget in list(app.topLevelWidgets()):
        if sip.isdeleted(widget):
            continue
        widget.close()
        widget.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    app.processEvents()
    gc.collect()
    yield


@pytest.fixture()
def tema_real():
    app = _app()
    original = app.styleSheet()
    yield app
    app.setStyleSheet(original)


def _aplicar_tema(app, theme):
    from app.ui.theme import stylesheet_for

    app.setStyleSheet(stylesheet_for(theme))


def _verificar_filas(table):
    """Cada campo entra completo y deja al menos 4 px libres entre filas."""
    filas_con_campos = 0
    for row in range(table.rowCount()):
        widgets = [
            table.cellWidget(row, column)
            for column in range(table.columnCount())
            if table.cellWidget(row, column) is not None
        ]
        if not widgets:
            continue
        filas_con_campos += 1
        for widget in widgets:
            natural = max(widget.sizeHint().height(), widget.minimumSizeHint().height())
            assert widget.height() >= natural, (
                f"{type(widget).__name__} cortado en fila {row}: "
                f"{widget.height()} < {natural}"
            )
            assert table.rowHeight(row) - widget.height() >= 4, (
                f"fila {row} pisa el campo: alto fila {table.rowHeight(row)}, "
                f"campo {widget.height()}"
            )
    assert filas_con_campos > 0


def _probar_en_dos_temas(build_dialog, get_tables):
    app = _app()
    from app.ui.theme import Theme

    for theme in (Theme.LIGHT, Theme.DARK):
        _aplicar_tema(app, theme)
        dialog = build_dialog()
        dialog.show()
        app.processEvents()
        try:
            tables = get_tables(dialog)
            assert tables
            for table in tables:
                _verificar_filas(table)
        finally:
            dialog.close()
            dialog.deleteLater()
            app.processEvents()


def test_grilla_reajusta_filas_cuando_el_estilo_se_aplica_al_dialogo(db, tema_real):
    from app.models.masters import Client
    from app.ui.customer_payment_dialog import ClientPaymentDialog
    from app.ui.theme import Theme, stylesheet_for

    tema_real.setStyleSheet("")
    client = Client.create(
        name="Cliente estilo tardio", cuit="30700000222", iva_condition="RI"
    )
    dialog = ClientPaymentDialog(current_user="ux_grid", preset_client=client)
    dialog.add_detail_row()
    dialog.setStyleSheet(stylesheet_for(Theme.DARK))
    dialog.show()
    tema_real.processEvents()
    try:
        _verificar_filas(dialog.details_table)
    finally:
        dialog.close()
        dialog.deleteLater()
        tema_real.processEvents()


def test_grilla_pago_cliente_filas_completas_en_claro_y_oscuro(db, tema_real):
    from app.models.masters import Client
    from app.ui.customer_payment_dialog import ClientPaymentDialog

    client = Client.create(name="Cliente grilla pagos", cuit="30700000111", iva_condition="RI")

    def build():
        dialog = ClientPaymentDialog(current_user="ux_grid", preset_client=client)
        dialog.add_detail_row()
        return dialog

    _probar_en_dos_temas(build, lambda dialog: [dialog.details_table])


def _orden_emitida_para_cierre():
    from tests.test_load_order_closure_payments import _issued_order

    order, _clients, _totals = _issued_order()
    return order


def test_grilla_cierre_entrega_filas_completas_en_claro_y_oscuro(db, tema_real):
    from app.ui.load_order_closure_dialog import LoadOrderClosureDialog

    order = _orden_emitida_para_cierre()

    def build():
        return LoadOrderClosureDialog(order=order, current_user="ux_grid")

    _probar_en_dos_temas(build, lambda dialog: [dialog.lines_table])


def test_grilla_trazabilidad_filas_completas_en_claro_y_oscuro(db, tema_real):
    from app.services.load_order_traceability_service import LoadOrderTraceabilityService
    from app.ui.load_order_traceability_dialog import LoadOrderTraceabilityDialog
    from tests.test_issue_864_editar_lote_fecha import _order_with_contents

    order, _line, _allocation, _loose = _order_with_contents()

    def build():
        return LoadOrderTraceabilityDialog(
            LoadOrderTraceabilityService("ux_grid"), order
        )

    _probar_en_dos_temas(build, lambda dialog: [dialog.table])


def test_grilla_conteo_fisico_filas_completas_en_claro_y_oscuro(db, tema_real):
    from PyQt5.QtWidgets import QStackedWidget

    from app.models.masters import PRODUCT_KIND_PRODUCT, Product
    from app.services.stock_count_service import StockCountService
    from app.ui.stock_count import StockCountPage

    Product.create(
        name="Producto conteo grilla",
        unit="unidad",
        peso_unitario_kg=Decimal("25.000"),
        product_kind=PRODUCT_KIND_PRODUCT,
        active=True,
    )

    def build():
        page = StockCountPage(
            service=StockCountService(current_user="ux_grid"),
            current_username="ux_grid",
        )
        stack = QStackedWidget()
        stack.setObjectName("mainStack")
        stack.resize(900, 600)
        stack.addWidget(page)
        page._stack_wrapper = stack
        return stack

    _probar_en_dos_temas(
        build,
        lambda stack: [stack.widget(0).table],
    )


def test_grilla_inventario_inicial_filas_completas_en_claro_y_oscuro(db, tema_real):
    from PyQt5.QtWidgets import QStackedWidget

    from app.models.masters import PRODUCT_KIND_PRODUCT, Product
    from app.ui.stock_initial_inventory import StockInitialInventoryPage

    Product.create(
        name="Producto inventario grilla",
        unit="unidad",
        peso_unitario_kg=Decimal("25.000"),
        product_kind=PRODUCT_KIND_PRODUCT,
        active=True,
    )

    def build():
        page = StockInitialInventoryPage(current_username="ux_grid")
        stack = QStackedWidget()
        stack.setObjectName("mainStack")
        stack.resize(900, 600)
        stack.addWidget(page)
        return stack

    _probar_en_dos_temas(build, lambda stack: [stack.widget(0).entradas])


def test_grilla_cancelacion_filas_completas_en_claro_y_oscuro(db, tema_real):
    from app.models.suppliers import Supplier, SupplierDocument
    from app.models.treasury import CashAccount
    from app.services.supplier_ledger_service import SupplierLedgerService
    from app.services.supplier_position_service import (
        SupplierPositionFilters,
        SupplierPositionService,
    )
    from app.ui.supplier_cancellation_dialog import SupplierCancellationDialog

    supplier = Supplier.create(
        name="Proveedor grilla", normalized_name="Proveedor grilla"
    )
    ticket = SupplierDocument.KIND_TICKET
    note = SupplierDocument.KIND_PROMISSORY_NOTE
    for kind, code, balance, issued in (
        (ticket, "G-T1", "1000.00", date(2026, 5, 1)),
        (ticket, "G-T2", "500.00", date(2026, 5, 2)),
        (note, "G-P1", "800.00", date(2026, 4, 1)),
    ):
        SupplierDocument.create(
            supplier=supplier,
            kind=kind,
            source_key=f"femagfab:{kind}:{code}",
            source_code=code,
            issued_at=issued,
            amount=Decimal(balance),
            balance=Decimal(balance),
            source_hash="x",
        )
    SupplierLedgerService("admin").open_ledger_from_imports()
    rows = SupplierPositionService().documents(
        SupplierPositionFilters(supplier_id=supplier.id)
    )
    notes = [row for row in rows if row.kind == note]
    tickets = [row for row in rows if row.kind == ticket]
    accounts = [
        CashAccount.create(
            name="Caja grilla",
            kind=CashAccount.KIND_CASH,
            currency="ARS",
            opening_balance=Decimal("0.00"),
            opening_date=date(2026, 1, 1),
            active=True,
        )
    ]

    def build():
        return SupplierCancellationDialog(
            supplier.name,
            notes,
            tickets,
            accounts=accounts,
            balances={},
            current_user="admin",
        )

    _probar_en_dos_temas(
        build,
        lambda dialog: [dialog.notes_table, dialog.accounts_table],
    )


def test_grilla_pago_productor_filas_completas_en_claro_y_oscuro(db, tema_real):
    from app.services.supplier_position_service import SupplierDocumentRow
    from app.ui.supplier_payment_dialog import SupplierPaymentDialog

    def row(code):
        return SupplierDocumentRow(
            document_id=1,
            supplier_id=1,
            kind="ticket",
            kind_label="Ticket",
            code=code,
            issued_at=date(2026, 6, 1),
            date_inferred=False,
            amount=Decimal("1000.00"),
            imported_balance=Decimal("1000.00"),
            paid=Decimal("0.00"),
            pending=Decimal("1000.00"),
        )

    def build():
        return SupplierPaymentDialog("Proveedor grilla", [row("G-1"), row("G-2")])

    _probar_en_dos_temas(build, lambda dialog: [dialog.table])


def test_grilla_configuracion_whatsapp_filas_completas_en_claro_y_oscuro(
    db, tema_real, monkeypatch
):
    from app.models.security import User, UserProfile
    from app.services.permission_service import PermissionService
    from app.ui import whatsapp_configuration as modulo
    from app.ui.whatsapp_configuration import WhatsAppConfigurationPage

    PermissionService().seed_defaults()
    profile = UserProfile.get(UserProfile.name == "Administrador")
    user = User.create(
        username="ux_grid_whatsapp",
        password_hash="x",
        profile=profile,
        active=True,
    )
    monkeypatch.setattr(modulo, "has_runtime_whatsapp_configuration", lambda: False)

    _probar_en_dos_temas(
        lambda: WhatsAppConfigurationPage(
            user=user, current_user=user.username
        ),
        lambda page: [page.users_table],
    )


def test_combos_de_autocomplete_no_muestran_x_de_borrar():
    from PyQt5.QtWidgets import QComboBox

    from app.ui.combo_autocomplete import (
        ComboSearchDialog,
        SearchableComboBox,
        enable_combo_autocomplete,
    )

    _app()
    combo = QComboBox()
    combo.addItem("Opción A", 1)
    enable_combo_autocomplete(combo)
    assert combo.lineEdit().isClearButtonEnabled() is False

    searchable = SearchableComboBox()
    searchable.addItem("Opción B", 2)
    assert searchable.lineEdit().isClearButtonEnabled() is False

    dialog = ComboSearchDialog(searchable)
    assert dialog.search_input.isClearButtonEnabled() is True
    dialog.close()


def _cargar_fila(dialog, row, producto, cantidad, precio=None):
    combo = dialog.items.cellWidget(row, 0)
    combo.setCurrentIndex(combo.findData(producto.id))
    dialog.items.cellWidget(row, 1).setText(str(cantidad))
    price_input = dialog.items.cellWidget(row, 2)
    if precio is not None:
        price_input.setText(str(precio))
    else:
        price_input.clear()
        price_input.editingFinished.emit()


def test_quitar_fila_del_medio_quita_solo_esa_y_recalcula_total(db):
    _app()
    from app.ui.remittances import RemittanceDialog
    from tests.conftest import _master_data

    data = _master_data()
    primero = data["product"]
    primero.precio_lista_1 = 100.0
    primero.save()
    from app.models.masters import Product

    segundo = Product.create(
        name="Producto grilla B", unit="kg", precio_lista_1=200.0, active=True
    )
    tercero = Product.create(
        name="Producto grilla C", unit="kg", precio_lista_1=300.0, active=True
    )
    dialog = RemittanceDialog(current_user="ux_grid_quitar")
    dialog.client_combo.setCurrentIndex(dialog.client_combo.findData(data["client"].id))
    _cargar_fila(dialog, 0, primero, 2)
    dialog._add_item_row()
    _cargar_fila(dialog, 1, segundo, 3)
    dialog._add_item_row()
    _cargar_fila(dialog, 2, tercero, 1)

    assert dialog.total_value_label.text() == "$ 1,100.00"

    dialog.items.cellWidget(1, 5).click()
    _app().processEvents()

    assert dialog.items.rowCount() == 2
    assert [
        dialog.items.cellWidget(row, 0).currentData() for row in range(2)
    ] == [primero.id, tercero.id]
    assert [dialog.items.cellWidget(row, 2).text() for row in range(2)] == [
        "100.00",
        "300.00",
    ]
    assert [dialog.items.item(row, 4).text() for row in range(2)] == [
        "$ 200.00",
        "$ 300.00",
    ]
    assert dialog.total_value_label.text() == "$ 500.00"


def test_quitar_despues_de_otra_quita_y_autocompletar_precio_en_su_fila(db):
    _app()
    from app.ui.remittances import RemittanceDialog
    from tests.conftest import _master_data

    data = _master_data()
    primero = data["product"]
    primero.precio_lista_1 = 100.0
    primero.save()
    from app.models.masters import Product

    segundo = Product.create(
        name="Producto grilla B", unit="kg", precio_lista_1=200.0, active=True
    )
    tercero = Product.create(
        name="Producto grilla C", unit="kg", precio_lista_1=300.0, active=True
    )
    dialog = RemittanceDialog(current_user="ux_grid_quitar_dos")
    dialog.client_combo.setCurrentIndex(dialog.client_combo.findData(data["client"].id))
    _cargar_fila(dialog, 0, primero, 1)
    dialog._add_item_row()
    _cargar_fila(dialog, 1, segundo, 1)
    dialog._add_item_row()
    _cargar_fila(dialog, 2, tercero, 1)

    # Primero sale la fila 0: la de "segundo" quedo en la fila 0 pero su
    # lambda original capturaba el indice 1.
    dialog.items.cellWidget(0, 5).click()
    _app().processEvents()
    assert dialog.items.cellWidget(0, 0).currentData() == segundo.id

    price_segundo = dialog.items.cellWidget(0, 2)
    price_segundo.clear()
    price_segundo.editingFinished.emit()
    assert price_segundo.text() == "200.00"

    # Quitar otra fila y agregar una nueva no puede repetir objectName.
    dialog.items.cellWidget(0, 5).click()
    dialog._add_item_row()
    _app().processEvents()
    nombres = []
    for row in range(dialog.items.rowCount()):
        for column in range(dialog.items.columnCount()):
            widget = dialog.items.cellWidget(row, column)
            if widget is not None:
                nombres.append(widget.objectName())
    assert len(nombres) == len(set(nombres))
    assert all(nombres)


def test_quitar_la_ultima_fila_deja_una_fila_vacia_para_cargar(db):
    _app()
    from app.models.masters import Product
    from app.ui.remittances import RemittanceDialog
    from tests.conftest import _master_data

    data = _master_data()
    producto = Product.create(
        name="Producto unico grilla", unit="kg", precio_lista_1=150.0, active=True
    )
    dialog = RemittanceDialog(current_user="ux_grid_ultima")
    dialog.client_combo.setCurrentIndex(dialog.client_combo.findData(data["client"].id))
    _cargar_fila(dialog, 0, producto, 2)
    assert dialog.total_value_label.text() == "$ 300.00"

    dialog.items.cellWidget(0, 5).click()
    _app().processEvents()

    assert dialog.items.rowCount() == 1
    assert dialog.items.cellWidget(0, 0).currentData() is None
    assert dialog.items.cellWidget(0, 1).text() == ""
    assert dialog.items.cellWidget(0, 2).text() == ""
    assert dialog.items.item(0, 4).text() == "$ 0.00"
    assert dialog.total_value_label.text() == "$ 0.00"


def test_remito_no_editable_deshabilita_el_boton_quitar(db):
    from app.models.masters import Product
    from app.services.remittance_service import RemittanceService
    from app.ui.remittances import RemittanceDialog
    from tests.conftest import _issue_historical, _master_data

    data = _master_data()
    producto = Product.create(
        name="Producto emitido grilla", unit="kg", precio_lista_1=100.0, active=True
    )
    remito = RemittanceService("ux_grid_emitido").create_manual(
        client=data["client"],
        delivery_address=data["address"],
        carrier=data["carrier"],
        truck=data["truck"],
        driver=data["driver"],
        physical_point_of_sale="0001",
        physical_number="9911",
        remittance_date=date(2026, 10, 27),
        items=[
            {
                "product": producto,
                "quantity": Decimal("1"),
                "unit_price": Decimal("100"),
            }
        ],
    )
    _issue_historical(remito)
    dialog = RemittanceDialog(current_user="ux_grid_emitido", remittance=remito)
    boton = dialog.items.cellWidget(0, 5)
    assert boton.text() == "Quitar"
    assert not boton.isEnabled()
    assert not dialog.items.isEnabled()


def test_guardar_remito_con_las_filas_que_quedaron(db):
    from app.models.masters import Product
    from app.models.remittances import Remittance, RemittanceItem
    from app.ui.remittances import RemittanceDialog
    from tests.conftest import _master_data

    data = _master_data()
    primero = data["product"]
    primero.precio_lista_1 = 100.0
    primero.save()
    segundo = Product.create(
        name="Producto guardar B", unit="kg", precio_lista_1=200.0, active=True
    )
    tercero = Product.create(
        name="Producto guardar C", unit="kg", precio_lista_1=300.0, active=True
    )
    dialog = RemittanceDialog(current_user="ux_grid_guardar")
    dialog.client_combo.setCurrentIndex(dialog.client_combo.findData(data["client"].id))
    dialog.address_combo.setCurrentIndex(dialog.address_combo.findData(data["address"].id))
    dialog.carrier_combo.setCurrentIndex(dialog.carrier_combo.findData(data["carrier"].id))
    dialog.truck_combo.setCurrentIndex(dialog.truck_combo.findData(data["truck"].id))
    dialog.driver_combo.setCurrentIndex(dialog.driver_combo.findData(data["driver"].id))
    _cargar_fila(dialog, 0, primero, 2)
    dialog._add_item_row()
    _cargar_fila(dialog, 1, segundo, 3)
    dialog._add_item_row()
    _cargar_fila(dialog, 2, tercero, 4)

    dialog.items.cellWidget(1, 5).click()
    dialog._save()
    _app().processEvents()

    remito = Remittance.get()
    items = list(RemittanceItem.select().order_by(RemittanceItem.id))
    assert [item.product_id for item in items] == [primero.id, tercero.id]
    assert [Decimal(item.quantity) for item in items] == [Decimal("2"), Decimal("4")]
    assert remito.id is not None


@pytest.mark.parametrize("ancho,alto", [(1080, 720), (1920, 1080)])
def test_remito_con_filas_descripcion_completa_subtotal_en_una_linea_sin_scroll(
    db, tema_real, ancho, alto
):
    from app.ui.remittances import RemittanceDialog
    from app.ui.theme import Theme
    from tests.conftest import _master_data

    _aplicar_tema(tema_real, Theme.LIGHT)
    data = _master_data()
    descripcion = "Fecula tipo 00 bolsa por 25 kg"
    dialog = RemittanceDialog(current_user="ux_grid_columnas")
    dialog.resize(ancho, alto)
    dialog.show()
    tema_real.processEvents()
    try:
        dialog.client_combo.setCurrentIndex(
            dialog.client_combo.findData(data["client"].id)
        )
        dialog._add_item_row(description=descripcion)
        _cargar_fila(dialog, 1, data["product"], 1, precio="150000")
        dialog._add_item_row(description=descripcion)
        _cargar_fila(dialog, 2, data["product"], 1, precio="150000")
        tema_real.processEvents()

        table = dialog.items
        assert table.horizontalScrollBar().maximum() == 0
        for row in (1, 2):
            field = table.cellWidget(row, 3)
            ancho_texto = field.fontMetrics().horizontalAdvance(descripcion)
            util = field.contentsRect().width() - 4
            assert ancho_texto <= util, (
                f"fila {row}: texto {ancho_texto}px no entra en {util}px "
                f"(columna {table.columnWidth(3)}px)"
            )
            assert field.cursorPosition() == 0
            assert field.text() == descripcion

            subtotal_text = table.item(row, 4).text()
            assert subtotal_text == "$ 150,000.00"
            assert (
                table.fontMetrics().horizontalAdvance(subtotal_text) + 8
                <= table.columnWidth(4)
            )

        if ancho >= 1900:
            assert table.cellWidget(1, 3).width() > 300

        # La columna Subtotal se ajusta cuando cambia el importe.
        precio_max = table.cellWidget(1, 2)
        ancho_antes = table.columnWidth(4)
        precio_max.setText("99999999.99")
        tema_real.processEvents()
        assert table.item(1, 4).text() == "$ 99,999,999.99"
        assert (
            table.fontMetrics().horizontalAdvance("$ 99,999,999.99") + 8
            <= table.columnWidth(4)
        )
        assert table.columnWidth(4) > ancho_antes
        assert table.horizontalScrollBar().maximum() == 0
    finally:
        dialog.close()
        dialog.deleteLater()
        tema_real.processEvents()


@pytest.mark.parametrize("largo", [130, 255])
def test_remito_descripcion_larga_no_agranda_el_dialogo_ni_genera_scroll(
    db, tema_real, largo
):
    from app.ui.remittances import RemittanceDialog
    from app.ui.theme import Theme
    from tests.conftest import _master_data

    _aplicar_tema(tema_real, Theme.LIGHT)
    data = _master_data()
    descripcion = ("Fecula tipo 00 bolsa por 25 kg " * 10)[:largo]
    dialog = RemittanceDialog(current_user="ux_grid_desc_larga")
    dialog.resize(1080, 720)
    dialog.show()
    tema_real.processEvents()
    try:
        dialog.client_combo.setCurrentIndex(
            dialog.client_combo.findData(data["client"].id)
        )
        _cargar_fila(dialog, 0, data["product"], 1, precio="99999999.99")
        tema_real.processEvents()
        ancho_con_subtotal_max = dialog.width()
        minimo_con_subtotal_max = dialog.minimumWidth()
        assert dialog.items.item(0, 4).text() == "$ 99,999,999.99"

        dialog._add_item_row(description=descripcion)
        tema_real.processEvents()

        table = dialog.items
        assert dialog.width() == ancho_con_subtotal_max
        assert dialog.minimumWidth() == minimo_con_subtotal_max
        assert dialog.minimumWidth() <= 1326
        assert table.horizontalScrollBar().maximum() == 0

        field = table.cellWidget(1, 3)
        assert field.text() == descripcion
        assert field.cursorPosition() == 0
        assert field.toolTip() == descripcion

        editada = descripcion + " editada"
        field.setText(editada)
        tema_real.processEvents()
        assert field.toolTip() == editada
        assert field.cursorPosition() == 0
    finally:
        dialog.close()
        dialog.deleteLater()
        tema_real.processEvents()


@pytest.mark.parametrize("ancho,alto", [(1080, 720), (1920, 1080)])
def test_remito_producto_y_descripcion_reparten_el_espacio_por_igual(
    db, tema_real, ancho, alto
):
    from app.models.masters import Product
    from app.ui.remittances import RemittanceDialog
    from app.ui.theme import Theme
    from tests.conftest import _master_data

    _aplicar_tema(tema_real, Theme.LIGHT)
    nombre_producto = "Producto con nombre de 30 cara"
    assert len(nombre_producto) == 30
    producto = Product.create(
        name=nombre_producto,
        unit="kg",
        precio_lista_1=100.0,
        active=True,
    )
    _master_data()
    dialog = RemittanceDialog(current_user="ux_grid_reparto")
    dialog.resize(ancho, alto)
    dialog.show()
    tema_real.processEvents()
    try:
        _cargar_fila(dialog, 0, producto, 1, precio="100")
        tema_real.processEvents()
        table = dialog.items
        assert abs(table.columnWidth(0) - table.columnWidth(3)) <= 1
        if ancho <= 1080:
            combo = table.cellWidget(0, 0)
            line_edit = combo.lineEdit()
            ancho_texto = line_edit.fontMetrics().horizontalAdvance(producto.name)
            util = line_edit.contentsRect().width() - 4
            assert ancho_texto <= util, (
                f"producto {ancho_texto}px no entra en {util}px "
                f"(columna {table.columnWidth(0)}px)"
            )
    finally:
        dialog.close()
        dialog.deleteLater()
        tema_real.processEvents()


def test_remito_boton_quitar_y_encabezados_visibles_sin_scroll_horizontal(
    db, tema_real
):
    from app.ui.theme import Theme
    from tests.conftest import _master_data

    _aplicar_tema(tema_real, Theme.LIGHT)
    _master_data()
    from app.ui.remittances import RemittanceDialog

    dialog = RemittanceDialog(current_user="ux_grid_1366")
    dialog.show()
    tema_real.processEvents()
    try:
        dialog._add_item_row()
        tema_real.processEvents()
        table = dialog.items
        assert dialog.width() <= 1366
        assert dialog.height() <= 768
        assert not table.horizontalScrollBar().isVisible()
        assert table.horizontalScrollBar().maximum() == 0
        header = table.horizontalHeader()
        for column in range(table.columnCount()):
            assert table.columnWidth(column) >= header.sectionSizeHint(column)
        for row in range(table.rowCount()):
            boton = table.cellWidget(row, 5)
            assert boton.text() == "Quitar"
            assert boton.toolTip() == "Quitar este producto del remito"
            assert boton.width() >= boton.sizeHint().width()
    finally:
        dialog.close()
        dialog.deleteLater()
        tema_real.processEvents()
