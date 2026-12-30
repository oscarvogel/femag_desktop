import os
from pathlib import Path

from conftest import _master_data, _valid_order_payload

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _set_combo(combo, value):
    index = combo.findData(value)
    assert index >= 0
    combo.setCurrentIndex(index)


def _assert_combo_disabled(combo):
    assert not combo.isEnabled(), f"Expected {combo.objectName()} to be disabled"


def _complete_order_for_issue(order, current_user):
    from app.services.load_order_service import LoadOrderService

    allocations = []
    for line in order.products:
        product = line.product
        if product.peso_unitario_kg == 0:
            product.peso_unitario_kg = 1
            product.save()
        allocations.append(
            {
                "client": line.destination.client,
                "delivery_address": line.destination.delivery_address,
                "product": product,
                "quantity": line.quantity,
            }
        )
    LoadOrderService(current_user=current_user).update_order(
        order,
        pallets=[{"sequence": 1, "pallet_type": None, "allocations": allocations}],
    )
    return order


def test_load_order_page_paginates_50_rows_and_moves_to_next_page(db):
    from datetime import date

    from PyQt5.QtWidgets import QApplication, QLabel, QPushButton, QTableWidget

    from app.models.load_orders import LoadOrder
    from app.models.security import User, UserProfile
    from app.services.permission_service import PermissionService
    from app.ui.desktop_app import FemagDesktopWindow, _load_order_table_order_count

    PermissionService().seed_defaults()
    profile = UserProfile.get(UserProfile.name == "Administrador")
    user = User.create(username="paging_ui", password_hash="x", profile=profile)
    data = _master_data()

    for number in range(1, 56):
        LoadOrder.create(
            order_number=number,
            date=date(2026, 1, 1),
            carrier=data["carrier"],
            driver=data["driver"],
            truck=data["truck"],
            status=LoadOrder.STATUS_CLOSED,
            created_by="paging_ui",
            updated_by="paging_ui",
        )

    app = QApplication.instance() or QApplication([])
    window = FemagDesktopWindow(user=user, demo_mode=True)
    app.processEvents()

    table = window.findChild(QTableWidget, "loadOrdersTable")
    page_label = window.findChild(QLabel, "loadOrderPageLabel")
    next_button = window.findChild(QPushButton, "nextLoadOrderPageButton")
    previous_button = window.findChild(QPushButton, "previousLoadOrderPageButton")

    assert table is not None
    assert page_label.text() == "Página 1 de 2 · 55 orden(es)"
    assert _load_order_table_order_count(table) == 50
    assert previous_button.isEnabled() is False
    assert next_button.isEnabled() is True

    next_button.click()
    app.processEvents()

    assert page_label.text() == "Página 2 de 2 · 55 orden(es)"
    assert _load_order_table_order_count(table) == 5
    assert previous_button.isEnabled() is True
    assert next_button.isEnabled() is False


def test_desktop_window_builds_with_prefetched_load_orders(db):
    from PyQt5.QtWidgets import QApplication, QTableWidget

    from app.models.security import User, UserProfile
    from app.services.load_order_service import LoadOrderService
    from app.services.permission_service import PermissionService
    from app.ui.desktop_app import FemagDesktopWindow

    PermissionService().seed_defaults()
    profile = UserProfile.get(UserProfile.name == "Administrador")
    user = User.create(username="perf_prefetch_ui", password_hash="x", profile=profile)
    data = _master_data()
    LoadOrderService(current_user=user.username).create_order(
        **_valid_order_payload(data)
    )

    app = QApplication.instance() or QApplication([])
    window = FemagDesktopWindow(user=user, demo_mode=True)
    app.processEvents()

    table = window.findChild(QTableWidget, "loadOrdersTable")
    assert table is not None
    assert table.rowCount() >= 1


def test_load_order_product_action_uses_visible_warning_when_destination_is_missing(db):
    from PyQt5.QtWidgets import QApplication, QPushButton, QTableWidget

    from app.services.load_order_service import LoadOrderService
    from app.ui.desktop_app import LoadOrderEntryDialog
    from app.ui.form_feedback import FormFeedback

    app = QApplication.instance() or QApplication([])
    dialog = LoadOrderEntryDialog(
        LoadOrderService(current_user="issue294_feedback"), "issue294_feedback"
    )
    dialog.show()
    app.processEvents()

    dialog.findChild(QPushButton, "addLoadOrderProductButton").click()
    app.processEvents()

    feedback = dialog.findChild(FormFeedback, "loadOrderDialogFeedback")
    destination_table = dialog.findChild(QTableWidget, "loadOrderDestinationDraftTable")
    assert feedback.message == "Seleccione un cliente/destino antes de agregar productos."
    assert feedback.kind == "warning"
    assert not feedback.isHidden()
    assert feedback.styleSheet()
    assert destination_table.hasFocus()


def test_load_order_product_dialog_uses_visible_warning_for_missing_product(db):
    from PyQt5.QtWidgets import QApplication, QPushButton

    from app.ui.desktop_app import LoadOrderProductDialog
    from app.ui.form_feedback import FormFeedback

    app = QApplication.instance() or QApplication([])
    dialog = LoadOrderProductDialog()
    dialog.show()
    app.processEvents()

    dialog.findChild(QPushButton, "confirmProductButton").click()
    app.processEvents()

    feedback = dialog.findChild(FormFeedback, "productDialogFeedback")
    assert feedback.message == "Seleccione un producto."
    assert feedback.kind == "warning"
    assert not feedback.isHidden()


def test_load_order_page_shows_issue_failure_above_table_as_error_banner(db, monkeypatch):
    from PyQt5.QtWidgets import QApplication, QPushButton, QTableWidget

    from app.models.security import User, UserProfile
    from app.services.load_order_service import LoadOrderService
    from app.services.permission_service import PermissionService
    from app.ui.desktop_app import FemagDesktopWindow
    from app.ui.form_feedback import FormFeedback

    from app.ui import load_order_workspace_restore_extension as workspace
    from PyQt5.QtWidgets import QDialog

    monkeypatch.setattr(FemagDesktopWindow, "_load_order_page", workspace._restored_load_order_page)
    monkeypatch.setattr(workspace._ConfirmIssueLoadOrderDialog, "exec_", lambda self: QDialog.Accepted)
    PermissionService().seed_defaults()
    profile = UserProfile.get(UserProfile.name == "Administrador")
    user = User.create(username="issue296_feedback", password_hash="x", profile=profile)
    data = _master_data()
    order = LoadOrderService(current_user=user.username).create_order(
        **_valid_order_payload(data)
    )
    app = QApplication.instance() or QApplication([])
    window = FemagDesktopWindow(user=user, demo_mode=True)
    window._navigate_to_route("load_orders")
    window.show()
    app.processEvents()

    table = window.findChild(QTableWidget, "loadOrdersTable")
    feedback = window.findChild(FormFeedback, "loadOrderFeedback")
    table.setCurrentCell(0, 0)
    window.findChild(QPushButton, "issueLoadOrderButton").click()
    app.processEvents()

    assert order.status == order.STATUS_PENDING
    assert feedback.kind == "error"
    assert "no tiene pallets" in feedback.message.lower()
    assert not feedback.isHidden()
    assert feedback.styleSheet()
    assert feedback.is_floating_toast is True
    assert feedback.y() == 0
    assert table.hasFocus()


def test_load_order_is_saved_before_pallets_and_composition_has_its_own_dialog(db):
    from decimal import Decimal

    from PyQt5.QtWidgets import QApplication, QComboBox, QPushButton, QTextEdit

    from app.models.load_orders import LoadOrderPalletAllocation
    from app.models.masters import Carrier, Client, ClientAddress, Driver, Product, Truck
    from app.services.load_order_service import LoadOrderService
    from app.ui.desktop_app import LoadOrderEntryDialog, LoadOrderPalletDialog

    app = QApplication.instance() or QApplication([])
    carrier = Carrier.create(name="Transporte UI kilos")
    driver = Driver.create(name="Chofer UI kilos", carrier=carrier)
    truck = Truck.create(domain="KGUI123", carrier=carrier)
    client = Client.create(name="Cliente UI kilos", cuit="30712345991", iva_condition="RI")
    address = ClientAddress.create(
        client=client,
        address_type="entrega",
        province="Misiones",
        city="Posadas",
        address="Ruta kilos",
    )
    product = Product.create(
        name="Producto UI kilos",
        unit="bolsa",
        peso_unitario_kg=Decimal("25.000"),
    )
    dialog = LoadOrderEntryDialog(LoadOrderService(current_user="ui_kilos"), "ui_kilos")
    app.processEvents()

    assert [button.text().split("  ", 1)[1] for button in dialog.step_buttons] == [
        "Transporte",
        "Destinos",
        "Productos",
        "Revisar",
    ]
    assert dialog.findChild(QComboBox, "palletProductInput") is None
    _set_combo(dialog.findChild(QComboBox, "loadOrderDriverInput"), driver.id)
    _set_combo(dialog.findChild(QComboBox, "loadOrderTruckInput"), truck.id)
    dialog.destinations = [
        {
            "client_id": client.id,
            "address_id": address.id,
            "client_label": client.name,
            "address_label": address.address,
            "products": [
                {
                    "product_id": product.id,
                    "product_label": product.name,
                    "quantity": 40,
                    "unit": product.unit,
                    "precio_neto_unitario": 0,
                    "descuento_porcentaje": 0,
                    "iva_porcentaje": 21,
                    "total": 0,
                }
            ],
        }
    ]
    dialog._render_destinations()
    description_input = dialog.findChild(QTextEdit, "loadOrderDestinationBudgetDescriptionInput")
    description_input.setPlainText("Condiciones comerciales exclusivas para Cliente UI kilos.")
    dialog._save()

    assert dialog.created_order is not None
    assert dialog.created_order.destinations.get().observations == (
        "Condiciones comerciales exclusivas para Cliente UI kilos."
    )
    assert LoadOrderPalletAllocation.select().count() == 0

    edit_dialog = LoadOrderEntryDialog(
        dialog.service,
        "ui_kilos",
        order=dialog.created_order,
    )
    app.processEvents()
    assert edit_dialog.findChild(QTextEdit, "loadOrderDestinationBudgetDescriptionInput").toPlainText() == (
        "Condiciones comerciales exclusivas para Cliente UI kilos."
    )

    pallets = LoadOrderPalletDialog(dialog.service, dialog.created_order)
    app.processEvents()
    save_pallets = pallets.findChild(QPushButton, "saveLoadOrderPalletsButton")
    assert save_pallets.isEnabled() is False
    pallets.pallet_widget.add_pallet()
    assert save_pallets.isEnabled() is True
    pallets.pallet_widget.add_allocation(1, address.id, product.id, 40)
    assert pallets.pallet_widget.total_kg_label.text() == "1.000 kg"
    pallets._save()

    assert LoadOrderPalletAllocation.select().count() == 1
    assert dialog.service.composition(dialog.created_order).total_kg == Decimal("1000.000")

    read_only = LoadOrderPalletDialog(dialog.service, dialog.created_order, read_only=True)
    app.processEvents()

    assert read_only.windowTitle() == "Detalle de pallets"
    assert read_only.findChild(QPushButton, "saveLoadOrderPalletsButton") is None
    assert read_only.findChild(QPushButton, "closeLoadOrderPalletsButton").text() == "Cerrar"
    assert read_only.pallet_widget.isEnabled() is False


def test_bulk_pallet_draft_saves_reopens_and_clears_without_deleting_cards(db):
    from decimal import Decimal

    from PyQt5.QtWidgets import QApplication

    from app.models.load_orders import LoadOrderPallet, LoadOrderPalletAllocation
    from app.services.load_order_service import LoadOrderService
    from app.ui.desktop_app import LoadOrderPalletDialog

    app = QApplication.instance() or QApplication([])
    data = _master_data()
    data["product"].peso_unitario_kg = Decimal("25.000")
    data["product"].save()
    service = LoadOrderService(current_user="bulk_ui")
    order = service.create_order(**_valid_order_payload(data))

    cancelled = LoadOrderPalletDialog(service, order)
    cancelled.pallet_widget.add_pallets(2)
    cancelled.reject()
    assert LoadOrderPallet.select().count() == 0

    dialog = LoadOrderPalletDialog(service, order)
    dialog.pallet_widget.add_pallets(4)
    dialog.pallet_widget.add_allocations_bulk(
        [1, 2, 3, 4],
        data["address"].id,
        data["product"].id,
        25,
    )
    dialog._save()

    assert LoadOrderPallet.select().count() == 4
    assert LoadOrderPalletAllocation.select().count() == 4
    assert service.composition(order).total_kg == Decimal("2500.000")

    reopened = LoadOrderPalletDialog(service, order)
    assert [pallet["sequence"] for pallet in reopened.pallet_widget.pallet_drafts()] == [1, 2, 3, 4]
    assert all(
        len(pallet["allocations"]) == 1
        for pallet in reopened.pallet_widget.pallet_drafts()
    )
    reopened.pallet_widget.clear_all_allocations()
    reopened._save()

    assert LoadOrderPallet.select().count() == 4
    assert LoadOrderPalletAllocation.select().count() == 0
    cleared = LoadOrderPalletDialog(service, order)
    assert [pallet["sequence"] for pallet in cleared.pallet_widget.pallet_drafts()] == [1, 2, 3, 4]
    assert all(pallet["allocations"] == [] for pallet in cleared.pallet_widget.pallet_drafts())


def test_load_order_desktop_ui_creates_order_from_modal_flow(db, monkeypatch):
    from PyQt5.QtWidgets import QApplication, QComboBox, QDialog, QPushButton, QTableWidget

    from app.models.load_orders import LoadOrder, LoadOrderDestination, LoadOrderProduct
    from app.models.masters import Carrier, Client, ClientAddress, Driver, Product, Truck
    from app.services.load_order_service import LoadOrderService
    from app.ui.desktop_app import LoadOrderEntryDialog, LoadOrderProductDialog

    app = QApplication.instance() or QApplication([])
    carrier = Carrier.create(name="Transporte UI")
    driver = Driver.create(name="Chofer UI", carrier=carrier)
    truck = Truck.create(domain="UI123AA", carrier=carrier)
    client = Client.create(name="Cliente UI", cuit="30712345678", iva_condition="RI")
    address = ClientAddress.create(
        client=client,
        address_type="entrega",
        province="Misiones",
        city="Posadas",
        address="Ruta UI",
    )
    product = Product.create(name="Producto UI", unit="kg")

    dialog = LoadOrderEntryDialog(LoadOrderService(current_user="ui_issue65"), "ui_issue65")
    app.processEvents()

    driver_combo = dialog.findChild(QComboBox, "loadOrderDriverInput")
    carrier_combo = dialog.findChild(QComboBox, "loadOrderCarrierInput")
    truck_combo = dialog.findChild(QComboBox, "loadOrderTruckInput")

    _assert_combo_disabled(carrier_combo)

    _set_combo(driver_combo, driver.id)
    app.processEvents()

    assert carrier_combo.currentData() == carrier.id
    assert truck_combo.findData(truck.id) >= 0
    _set_combo(truck_combo, truck.id)

    _set_combo(dialog.findChild(QComboBox, "loadOrderClientInput"), client.id)
    _set_combo(dialog.findChild(QComboBox, "loadOrderAddressInput"), address.id)

    dialog.findChild(QPushButton, "addLoadOrderClientButton").click()
    dialog.findChild(QTableWidget, "loadOrderDestinationDraftTable").setCurrentCell(0, 0)

    def accept_product(product_dialog):
        product_dialog.product = {
            "product_id": product.id,
            "product_label": product.name,
            "quantity": 125,
            "unit": product.unit,
        }
        return QDialog.Accepted

    monkeypatch.setattr(LoadOrderProductDialog, "exec_", accept_product)
    dialog.findChild(QPushButton, "addLoadOrderProductButton").click()
    dialog.findChild(QPushButton, "saveLoadOrderButton").click()

    assert dialog.created_order is not None
    assert LoadOrder.select().count() == 1
    assert LoadOrderDestination.select().count() == 1
    assert LoadOrderProduct.select().count() == 1


def test_load_order_dialog_rejects_duplicate_destination_and_product_immediately(db, monkeypatch):
    from PyQt5.QtWidgets import QApplication, QComboBox, QDialog, QPushButton, QTableWidget

    from app.models.masters import Client, ClientAddress, Product
    from app.services.load_order_service import LoadOrderService
    from app.ui.desktop_app import LoadOrderEntryDialog, LoadOrderProductDialog

    app = QApplication.instance() or QApplication([])
    client = Client.create(name="Cliente Unico UI", cuit="30700023001", iva_condition="RI")
    address = ClientAddress.create(
        client=client,
        address_type="entrega",
        province="Misiones",
        city="Garuhape",
        address="Entrega Unica UI",
    )
    product = Product.create(name="Fecula unica UI", unit="kg")
    dialog = LoadOrderEntryDialog(LoadOrderService(current_user="issue230_ui"), "issue230_ui")
    app.processEvents()
    _set_combo(dialog.findChild(QComboBox, "loadOrderClientInput"), client.id)
    _set_combo(dialog.findChild(QComboBox, "loadOrderAddressInput"), address.id)
    add_destination = dialog.findChild(QPushButton, "addLoadOrderClientButton")

    add_destination.click()
    add_destination.click()

    assert len(dialog.destinations) == 1
    assert "ya estan cargados" in dialog.feedback.text()

    def accept_product(product_dialog):
        product_dialog.product = {
            "product_id": product.id,
            "product_label": product.name,
            "quantity": 150,
            "unit": product.unit,
        }
        return QDialog.Accepted

    monkeypatch.setattr(LoadOrderProductDialog, "exec_", accept_product)
    add_product = dialog.findChild(QPushButton, "addLoadOrderProductButton")
    add_product.click()
    add_product.click()

    assert len(dialog.destinations[0]["products"]) == 1
    assert "ya esta cargado" in dialog.feedback.text()
    assert dialog.findChild(QTableWidget, "loadOrderProductDraftTable").currentRow() == 0


def test_existing_duplicate_order_can_be_opened_and_repaired_without_silent_merge(db):
    from PyQt5.QtWidgets import QApplication, QPushButton, QTableWidget

    from app.models.load_orders import LoadOrderProduct
    from app.services.load_order_service import LoadOrderService
    from app.ui.desktop_app import LoadOrderEntryDialog

    app = QApplication.instance() or QApplication([])
    data = _master_data()
    service = LoadOrderService(current_user="issue230_repair")
    order = service.create_order(**_valid_order_payload(data))
    destination = order.destinations.get()
    LoadOrderProduct.create(
        order=order,
        destination=destination,
        product=data["product"],
        quantity=250,
        unit=data["product"].unit,
    )

    dialog = LoadOrderEntryDialog(service, "issue230_repair", order=order)
    app.processEvents()
    save_button = dialog.findChild(QPushButton, "saveLoadOrderButton")

    assert len(dialog.destinations[0]["products"]) == 2
    # El boton sigue accionable, pero el motivo queda visible (#788).
    assert save_button.isEnabled() is True
    assert "duplicad" in dialog.save_hint.text().lower()
    assert "mercaderia duplicada" in dialog.feedback.text()

    save_button.click()
    app.processEvents()
    assert dialog.created_order is None
    assert "duplicad" in dialog.feedback.text().lower()

    product_table = dialog.findChild(QTableWidget, "loadOrderProductDraftTable")
    product_table.setCurrentCell(1, 0)
    dialog.findChild(QPushButton, "removeLoadOrderProductButton").click()
    app.processEvents()

    assert len(dialog.destinations[0]["products"]) == 1
    assert save_button.isEnabled() is True
    assert dialog.save_hint.text() == ""
    save_button.click()

    assert dialog.created_order is not None
    assert LoadOrderProduct.select().where(LoadOrderProduct.order == order).count() == 1


def test_load_order_page_blocks_pallet_editor_for_persisted_duplicate_lines(db, monkeypatch):
    from PyQt5.QtWidgets import QApplication, QLabel, QDialog, QPushButton, QTableWidget

    from app.models.load_orders import LoadOrderProduct
    from app.models.security import User, UserProfile
    from app.services.load_order_service import LoadOrderService
    from app.services.permission_service import PermissionService
    from app.ui.desktop_app import FemagDesktopWindow, LoadOrderPalletDialog

    app = QApplication.instance() or QApplication([])
    PermissionService().seed_defaults()
    profile = UserProfile.get(UserProfile.name == "Administrador")
    user = User.create(username="issue230_pallet_ui", password_hash="x", profile=profile)
    data = _master_data()
    service = LoadOrderService(current_user=user.username)
    order = service.create_order(**_valid_order_payload(data))
    destination = order.destinations.get()
    LoadOrderProduct.create(
        order=order,
        destination=destination,
        product=data["product"],
        quantity=250,
        unit=data["product"].unit,
    )
    opened = []
    monkeypatch.setattr(
        LoadOrderPalletDialog,
        "exec_",
        lambda _dialog: opened.append(True) or QDialog.Rejected,
    )

    window = FemagDesktopWindow(user=user, demo_mode=True)
    app.processEvents()
    window.findChild(QTableWidget, "loadOrdersTable").setCurrentCell(0, 0)
    window.findChild(QPushButton, f"prepareLoadOrderPalletsButton{order.id}").click()
    app.processEvents()

    feedback = window.findChild(QLabel, "loadOrderFeedback").text()
    assert opened == []
    assert "no se pueden armar los pallets" in feedback.lower()
    assert "edite la orden" in feedback.lower()


def test_load_order_dialog_explains_why_save_is_blocked_and_never_leaves_it_inert(db, monkeypatch):
    from PyQt5.QtWidgets import QApplication, QComboBox, QDialog, QPushButton, QTableWidget

    from app.models.masters import Carrier, Client, ClientAddress, Driver, Product, Truck
    from app.services.load_order_service import LoadOrderService
    from app.ui.desktop_app import LoadOrderEntryDialog, LoadOrderProductDialog

    app = QApplication.instance() or QApplication([])
    carrier = Carrier.create(name="Transporte Save Ready")
    driver = Driver.create(name="Chofer Save Ready", carrier=carrier)
    truck = Truck.create(domain="SR123AA", carrier=carrier)
    client = Client.create(name="Cliente Save Ready", cuit="30712345001", iva_condition="RI")
    address = ClientAddress.create(
        client=client,
        address_type="entrega",
        province="Misiones",
        city="Posadas",
        address="Ruta Save Ready",
    )
    product = Product.create(name="Producto Save Ready", unit="kg")

    dialog = LoadOrderEntryDialog(LoadOrderService(current_user="ui_save_ready"), "ui_save_ready")
    app.processEvents()
    save_button = dialog.findChild(QPushButton, "saveLoadOrderButton")

    assert save_button is not None
    # Nunca queda inerte: esta habilitado y el motivo se ve sin hacer hover.
    assert save_button.isEnabled() is True
    assert "chofer" in dialog.save_hint.text().lower()

    _set_combo(dialog.findChild(QComboBox, "loadOrderDriverInput"), driver.id)
    _set_combo(dialog.findChild(QComboBox, "loadOrderTruckInput"), truck.id)
    app.processEvents()

    assert save_button.isEnabled() is True
    assert "cliente y destino" in dialog.save_hint.text().lower()

    _set_combo(dialog.findChild(QComboBox, "loadOrderClientInput"), client.id)
    _set_combo(dialog.findChild(QComboBox, "loadOrderAddressInput"), address.id)
    dialog.findChild(QPushButton, "addLoadOrderClientButton").click()
    app.processEvents()

    assert save_button.isEnabled() is True
    assert "producto" in dialog.save_hint.text().lower()

    dialog.findChild(QTableWidget, "loadOrderDestinationDraftTable").setCurrentCell(0, 0)

    def accept_product(product_dialog):
        product_dialog.product = {
            "product_id": product.id,
            "product_label": product.name,
            "quantity": 125,
            "unit": product.unit,
        }
        return QDialog.Accepted

    monkeypatch.setattr(LoadOrderProductDialog, "exec_", accept_product)
    dialog.findChild(QPushButton, "addLoadOrderProductButton").click()
    app.processEvents()

    assert save_button.isEnabled() is True
    assert dialog.save_hint.text() == ""

    dialog.findChild(QTableWidget, "loadOrderProductDraftTable").setCurrentCell(0, 0)
    dialog.findChild(QPushButton, "removeLoadOrderProductButton").click()
    app.processEvents()

    assert save_button.isEnabled() is True
    assert "producto" in dialog.save_hint.text().lower()


def test_load_order_dialog_selects_new_destination_for_next_product(db, monkeypatch):
    from PyQt5.QtWidgets import QApplication, QComboBox, QDialog, QPushButton, QTableWidget

    from app.models.masters import Carrier, Client, ClientAddress, Driver, Product, Truck
    from app.services.load_order_service import LoadOrderService
    from app.ui.desktop_app import LoadOrderEntryDialog, LoadOrderProductDialog

    app = QApplication.instance() or QApplication([])
    carrier = Carrier.create(name="Transporte Multi Destino")
    Driver.create(name="Chofer Multi Destino", carrier=carrier)
    Truck.create(domain="MD123AA", carrier=carrier)
    product = Product.create(name="Producto Multi Destino", unit="kg")
    client_a = Client.create(name="Cliente Multi A", cuit="30712345011", iva_condition="RI")
    address_a = ClientAddress.create(
        client=client_a,
        address_type="entrega",
        province="Misiones",
        city="Posadas",
        address="Ruta Multi A",
    )
    client_b = Client.create(name="Cliente Multi B", cuit="30712345012", iva_condition="RI")
    address_b = ClientAddress.create(
        client=client_b,
        address_type="entrega",
        province="Misiones",
        city="Obera",
        address="Ruta Multi B",
    )

    dialog = LoadOrderEntryDialog(LoadOrderService(current_user="ui_multi_dest"), "ui_multi_dest")
    app.processEvents()

    _set_combo(dialog.findChild(QComboBox, "loadOrderClientInput"), client_a.id)
    _set_combo(dialog.findChild(QComboBox, "loadOrderAddressInput"), address_a.id)
    dialog.findChild(QPushButton, "addLoadOrderClientButton").click()

    _set_combo(dialog.findChild(QComboBox, "loadOrderClientInput"), client_b.id)
    _set_combo(dialog.findChild(QComboBox, "loadOrderAddressInput"), address_b.id)
    dialog.findChild(QPushButton, "addLoadOrderClientButton").click()
    app.processEvents()

    destination_table = dialog.findChild(QTableWidget, "loadOrderDestinationDraftTable")
    assert destination_table.currentRow() == 1

    def accept_product(product_dialog):
        product_dialog.product = {
            "product_id": product.id,
            "product_label": product.name,
            "quantity": 50,
            "unit": product.unit,
        }
        return QDialog.Accepted

    monkeypatch.setattr(LoadOrderProductDialog, "exec_", accept_product)
    dialog.findChild(QPushButton, "addLoadOrderProductButton").click()
    app.processEvents()

    assert dialog.destinations[0]["products"] == []
    assert len(dialog.destinations[1]["products"]) == 1


def test_product_dialog_prefills_price_from_client_price_list(db):
    from PyQt5.QtWidgets import QApplication, QComboBox, QDoubleSpinBox

    from app.models.masters import Client, Product
    from app.ui.desktop_app import LoadOrderProductDialog

    app = QApplication.instance() or QApplication([])
    client = Client.create(name="Cliente Lista UI", cuit="30700001001", iva_condition="RI", lista_precios=3)
    product = Product.create(
        name="Producto Lista UI",
        unit="kg",
        precio_lista_1=100.0,
        precio_lista_2=120.0,
        precio_lista_3=140.0,
        precio_lista_4=160.0,
    )

    dialog = LoadOrderProductDialog(client=client)
    app.processEvents()
    _set_combo(dialog.findChild(QComboBox, "productDialogProductInput"), product.id)
    app.processEvents()

    assert dialog.findChild(QDoubleSpinBox, "productDialogPrecioInput").value() == 140.0


def test_load_order_dialog_layout_keeps_work_sections_readable(db):
    from PyQt5.QtWidgets import QApplication, QPushButton, QStackedWidget, QTableWidget, QWidget

    from app.services.load_order_service import LoadOrderService
    from app.ui.desktop_app import LoadOrderEntryDialog

    app = QApplication.instance() or QApplication([])
    dialog = LoadOrderEntryDialog(LoadOrderService(current_user="ui_issue89"), "ui_issue89")
    app.processEvents()

    assert dialog.minimumWidth() >= 980
    # Issue #131: el alto minimo bajo de 760 a 600 para que el dialogo entre
    # en pantallas chicas; el QScrollArea central absorbe el overflow.
    assert 600 <= dialog.minimumHeight() < 760
    steps = dialog.findChild(QWidget, "loadOrderEntryStepList")
    stack = dialog.findChild(QStackedWidget, "loadOrderEntryStepStack")
    step_buttons = [dialog.findChild(QPushButton, f"loadOrderStepButton{index}") for index in range(4)]
    previous_button = dialog.findChild(QPushButton, "previousLoadOrderStepButton")
    next_button = dialog.findChild(QPushButton, "nextLoadOrderStepButton")
    assert steps is not None
    assert stack is not None
    assert steps.maximumWidth() <= 190
    assert [button.text() for button in step_buttons] == [
        "1  Transporte",
        "2  Destinos",
        "3  Productos",
        "4  Revisar",
    ]
    assert all(button.property("stepNav") is True for button in step_buttons)
    assert step_buttons[0].isChecked() is True
    assert stack.count() == 4
    assert previous_button.isEnabled() is False
    assert next_button.isEnabled() is True
    next_button.click()
    app.processEvents()
    assert step_buttons[1].isChecked() is True
    assert stack.currentIndex() == 1
    assert previous_button.isEnabled() is True
    assert dialog.findChild(QTableWidget, "loadOrderDestinationDraftTable").minimumHeight() >= 180
    assert dialog.findChild(QTableWidget, "loadOrderProductDraftTable").minimumHeight() >= 160
    assert dialog.findChild(QTableWidget, "loadOrderReviewTable") is not None


def test_load_order_dialog_keeps_save_and_cancel_visible_at_minimum_height(db):
    """Issue #131: en pantallas de ~720px de alto util el dialogo no debe
    recortar los botones Guardar/Cancelar del pie del formulario."""
    from PyQt5.QtWidgets import QApplication, QPushButton

    from app.services.load_order_service import LoadOrderService
    from app.ui.desktop_app import LoadOrderEntryDialog

    app = QApplication.instance() or QApplication([])
    dialog = LoadOrderEntryDialog(LoadOrderService(current_user="ui_issue131"), "ui_issue131")
    dialog.resize(1100, dialog.minimumHeight())
    app.processEvents()

    save_button = dialog.findChild(QPushButton, "saveLoadOrderButton")
    cancel_button = dialog.findChild(QPushButton, "cancelLoadOrderButton")
    assert save_button is not None
    assert cancel_button is not None

    dialog_height = dialog.height()
    save_bottom = save_button.mapToParent(save_button.rect().bottomLeft()).y()
    cancel_bottom = cancel_button.mapToParent(cancel_button.rect().bottomLeft()).y()
    assert save_bottom <= dialog_height, (
        f"El boton Guardar se sale del dialogo: bottom={save_bottom}, "
        f"dialog_height={dialog_height}"
    )
    assert cancel_bottom <= dialog_height, (
        f"El boton Cancelar se sale del dialogo: bottom={cancel_bottom}, "
        f"dialog_height={dialog_height}"
    )


def test_load_order_dialog_initial_height_fits_client_monitor(db):
    from PyQt5.QtWidgets import QApplication

    from app.services.load_order_service import LoadOrderService
    from app.ui.desktop_app import LoadOrderEntryDialog

    app = QApplication.instance() or QApplication([])
    dialog = LoadOrderEntryDialog(LoadOrderService(current_user="ui_issue137"), "ui_issue137")
    app.processEvents()

    assert dialog.height() <= 680


def test_load_order_dialog_filters_delivery_addresses_by_selected_client(db):
    from PyQt5.QtWidgets import QApplication, QComboBox

    from app.models.masters import Client, ClientAddress
    from app.services.load_order_service import LoadOrderService
    from app.ui.desktop_app import LoadOrderEntryDialog

    app = QApplication.instance() or QApplication([])
    client_a = Client.create(name="Cliente A UI", cuit="30700000001", iva_condition="RI")
    client_b = Client.create(name="Cliente B UI", cuit="30700000002", iva_condition="RI")
    address_a = ClientAddress.create(
        client=client_a,
        address_type="entrega",
        province="Misiones",
        city="Posadas",
        address="Ruta A",
    )
    address_b = ClientAddress.create(
        client=client_b,
        address_type="entrega",
        province="Misiones",
        city="Obera",
        address="Ruta B",
    )

    dialog = LoadOrderEntryDialog(LoadOrderService(current_user="ui_issue65"), "ui_issue65")
    app.processEvents()

    client_combo = dialog.findChild(QComboBox, "loadOrderClientInput")
    address_combo = dialog.findChild(QComboBox, "loadOrderAddressInput")
    _set_combo(client_combo, client_a.id)

    assert address_combo.findData(address_a.id) >= 0
    assert address_combo.findData(address_b.id) == -1

    _set_combo(client_combo, client_b.id)

    assert address_combo.findData(address_a.id) == -1
    assert address_combo.findData(address_b.id) >= 0


def test_load_order_dialog_driver_autofills_carrier_and_filters_trucks(db):
    from PyQt5.QtWidgets import QApplication, QComboBox

    from app.models.masters import Carrier, Driver, Truck
    from app.services.load_order_service import LoadOrderService
    from app.ui.desktop_app import LoadOrderEntryDialog

    app = QApplication.instance() or QApplication([])
    carrier_a = Carrier.create(name="Transporte A UI")
    carrier_b = Carrier.create(name="Transporte B UI")
    driver_a = Driver.create(name="Chofer A UI", carrier=carrier_a)
    driver_b = Driver.create(name="Chofer B UI", carrier=carrier_b)
    truck_a = Truck.create(domain="TRK-A", carrier=carrier_a)
    truck_b = Truck.create(domain="TRK-B", carrier=carrier_b)

    dialog = LoadOrderEntryDialog(LoadOrderService(current_user="ui_issue65"), "ui_issue65")
    app.processEvents()

    carrier_combo = dialog.findChild(QComboBox, "loadOrderCarrierInput")
    driver_combo = dialog.findChild(QComboBox, "loadOrderDriverInput")
    truck_combo = dialog.findChild(QComboBox, "loadOrderTruckInput")

    _assert_combo_disabled(carrier_combo)
    assert driver_combo.findData(driver_a.id) >= 0
    assert driver_combo.findData(driver_b.id) >= 0

    _set_combo(driver_combo, driver_b.id)
    app.processEvents()

    assert carrier_combo.currentData() == carrier_b.id
    assert truck_combo.findData(truck_a.id) == -1
    assert truck_combo.findData(truck_b.id) >= 0

    _set_combo(driver_combo, driver_a.id)
    app.processEvents()

    assert carrier_combo.currentData() == carrier_a.id
    assert truck_combo.findData(truck_a.id) >= 0
    assert truck_combo.findData(truck_b.id) == -1


def test_load_order_dialog_rejects_driver_without_carrier(db):
    from PyQt5.QtWidgets import QApplication, QComboBox

    from app.models.masters import Driver
    from app.services.load_order_service import LoadOrderService
    from app.ui.desktop_app import LoadOrderEntryDialog
    from app.ui.form_feedback import FormFeedback

    app = QApplication.instance() or QApplication([])
    driver = Driver.create(name="Chofer Sin Transporte", carrier=None, cuit="20123456783")

    dialog = LoadOrderEntryDialog(LoadOrderService(current_user="ui_issue65"), "ui_issue65")
    app.processEvents()

    driver_combo = dialog.findChild(QComboBox, "loadOrderDriverInput")
    carrier_combo = dialog.findChild(QComboBox, "loadOrderCarrierInput")
    truck_combo = dialog.findChild(QComboBox, "loadOrderTruckInput")
    feedback = dialog.findChild(FormFeedback, "loadOrderDialogFeedback")

    _set_combo(driver_combo, driver.id)
    app.processEvents()

    assert carrier_combo.currentData() is None
    assert truck_combo.count() == 1
    assert feedback.message == "El chofer seleccionado no tiene transportista asociado."
    assert feedback.kind == "warning"


def test_load_order_dialog_truck_filtered_by_driver_carrier(db):
    from PyQt5.QtWidgets import QApplication, QComboBox, QPushButton

    from app.models.masters import Carrier, Client, ClientAddress, Driver, Product, Truck
    from app.services.load_order_service import LoadOrderService
    from app.ui.desktop_app import LoadOrderEntryDialog

    app = QApplication.instance() or QApplication([])
    carrier = Carrier.create(name="Transporte Correcto UI")
    other_carrier = Carrier.create(name="Otro Transporte UI")
    driver = Driver.create(name="Chofer Correcto UI", carrier=carrier)
    correct_truck = Truck.create(domain="TRK-CORRECTO", carrier=carrier)
    wrong_truck = Truck.create(domain="TRK-AJENO", carrier=other_carrier)

    dialog = LoadOrderEntryDialog(LoadOrderService(current_user="ui_issue65"), "ui_issue65")
    app.processEvents()

    driver_combo = dialog.findChild(QComboBox, "loadOrderDriverInput")
    truck_combo = dialog.findChild(QComboBox, "loadOrderTruckInput")

    _set_combo(driver_combo, driver.id)
    app.processEvents()

    assert truck_combo.findData(correct_truck.id) >= 0
    assert truck_combo.findData(wrong_truck.id) == -1


def test_load_order_page_operates_emit_print_reprint_and_annul_feedback(db, tmp_path, monkeypatch):
    from pypdf import PdfReader
    from PyQt5.QtWidgets import QApplication, QLabel, QMessageBox, QPushButton, QTableWidget, QDialog

    from app.models.accounting import ClientAccountMovement
    from app.models.load_orders import LoadOrder
    from app.models.security import User, UserProfile
    from app.models.masters import Carrier, Client, ClientAddress, Driver, Product, Truck
    from app.services.load_order_service import LoadOrderService
    from app.services.permission_service import PermissionService
    from app.ui.desktop_app import FemagDesktopWindow

    app = QApplication.instance() or QApplication([])
    PermissionService().seed_defaults()
    profile = UserProfile.get(UserProfile.name == "Administrador")
    user = User.create(username="admin_ui", password_hash="x", profile=profile)
    carrier = Carrier.create(name="Transporte UI")
    driver = Driver.create(name="Chofer UI", carrier=carrier)
    truck = Truck.create(domain="UI123AA", carrier=carrier)
    client = Client.create(name="Cliente UI", cuit="30712345678", iva_condition="RI")
    address = ClientAddress.create(
        client=client,
        address_type="entrega",
        province="Misiones",
        city="Posadas",
        address="Ruta UI",
    )
    product = Product.create(name="Producto UI", unit="kg")
    order = LoadOrderService(current_user=user.username).create_order(
        carrier=carrier,
        driver=driver,
        truck=truck,
        destinations=[{"client": client, "delivery_address": address, "products": [{"product": product, "quantity": 1}]}],
        pallets=[],
    )
    _complete_order_for_issue(order, user.username)
    monkeypatch.setattr("app.ui.desktop_app.LOAD_ORDER_PRINTS_DIR", tmp_path)
    opened_outputs = []
    print_events = []
    monkeypatch.setattr(
        "app.ui.desktop_app._open_print_output",
        lambda path: (print_events.append(("open", Path(path).suffix.lower())), opened_outputs.append(path)),
    )
    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *_args, **_kwargs: (print_events.append(("question", "excel")), QMessageBox.Yes)[1],
    )
    monkeypatch.setattr(
        "app.ui.desktop_app.LoadOrderAnnulDialog.exec_",
        lambda _dialog: QDialog.Accepted,
    )
    monkeypatch.setattr(
        "app.ui.desktop_app.LoadOrderAnnulDialog.reason",
        lambda _dialog: "Error de carga detectado en prueba",
    )

    window = FemagDesktopWindow(user=user, demo_mode=True)
    app.processEvents()
    table = window.findChild(QTableWidget, "loadOrdersTable")
    feedback = window.findChild(QLabel, "loadOrderFeedback")
    table.setCurrentCell(0, 0)

    headers = [table.horizontalHeaderItem(column).text() for column in range(table.columnCount())]
    assert "Preparación de pallets" in headers
    assert "Acción" in headers

    window.findChild(QPushButton, "issueLoadOrderButton").click()
    app.processEvents()
    assert LoadOrder.get_by_id(order.id).status == LoadOrder.STATUS_ISSUED
    assert "emitida" in feedback.text().lower()
    assert table.cellWidget(1, 0).property("detailLabels")["status"].text() == "Emitida"
    assert (
        ClientAccountMovement.select()
        .where((ClientAccountMovement.load_order == order) & (ClientAccountMovement.is_reversal == False))  # noqa: E712
        .count()
        == 1
    )

    window.findChild(QPushButton, "printLoadOrderButton").click()
    app.processEvents()
    assert "pdf generado correctamente" in feedback.text().lower()
    pdf_path = tmp_path / "orden_carga_1.pdf"
    excel_path = tmp_path / "orden_carga_1_armado_pallets.xlsx"
    assert opened_outputs == [pdf_path, excel_path]
    assert print_events[:3] == [("question", "excel"), ("open", ".pdf"), ("open", ".xlsx")]
    assert str(pdf_path) in feedback.text()
    assert pdf_path.read_bytes().startswith(b"%PDF")
    assert excel_path.exists()

    reprint_button = window.findChild(QPushButton, "reprintLoadOrderButton")
    assert reprint_button is not None
    assert reprint_button.isHidden() is False
    assert reprint_button.isEnabled() is True
    reprint_button.click()
    app.processEvents()
    reprint_path = tmp_path / "orden_carga_1_reimpresion_1.pdf"
    assert "reimpresión generada correctamente" in feedback.text().lower()
    assert opened_outputs == [pdf_path, excel_path, reprint_path]
    reprint_text = "\n".join(page.extract_text() or "" for page in PdfReader(str(reprint_path)).pages)
    assert "REIMPRESIÓN - copia 1 -" in reprint_text

    window.findChild(QPushButton, "annulLoadOrderButton").click()
    app.processEvents()
    assert LoadOrder.get_by_id(order.id).status == LoadOrder.STATUS_ANNULLED
    assert table.cellWidget(1, 0).property("detailLabels")["status"].text() == "Anulada"
    assert (
        ClientAccountMovement.select()
        .where((ClientAccountMovement.load_order == order) & (ClientAccountMovement.is_reversal == True))  # noqa: E712
        .count()
        == 1
    )

    reprint_button.click()
    app.processEvents()
    annulled_reprint_path = tmp_path / "orden_carga_1_reimpresion_2.pdf"
    assert "reimpresión generada correctamente" in feedback.text().lower()
    assert opened_outputs == [pdf_path, excel_path, reprint_path, annulled_reprint_path]
    annulled_text = "\n".join(
        page.extract_text() or "" for page in PdfReader(str(annulled_reprint_path)).pages
    )
    assert "REIMPRESIÓN - copia 2 -" in annulled_text
    assert "ANULADA" in annulled_text


def test_load_order_detail_panel_keeps_long_summary_readable(db):
    from PyQt5.QtWidgets import QApplication, QFrame, QLabel, QPushButton, QScrollArea, QTableWidget

    from app.models.load_orders import LoadOrder
    from app.models.security import User, UserProfile
    from app.models.masters import Carrier, Client, ClientAddress, Driver, Product, Truck
    from app.services.load_order_service import LoadOrderService
    from app.services.permission_service import PermissionService
    from app.ui.desktop_app import FemagDesktopWindow, LoadOrderDetailDialog

    app = QApplication.instance() or QApplication([])
    PermissionService().seed_defaults()
    profile = UserProfile.get(UserProfile.name == "Administrador")
    user = User.create(username="admin_detail_readable_ui", password_hash="x", profile=profile)
    carrier = Carrier.create(name="ISSUE169 Transportista Norte con nombre largo")
    driver = Driver.create(name="ISSUE169 Chofer Demo con nombre largo", carrier=carrier)
    truck = Truck.create(domain="I69ABC", carrier=carrier)
    client = Client.create(name="ISSUE169 Cliente Norte con nombre largo", cuit="30700016901", iva_condition="RI")
    address = ClientAddress.create(
        client=client,
        address_type="entrega",
        province="Misiones",
        city="Posadas",
        address="Ruta 14 kilometro 169 acceso norte",
    )
    product = Product.create(name="ISSUE169 Producto forestal con descripcion larga", unit="kg")
    product_b = Product.create(name="ISSUE169 Segundo producto", unit="bolsas")
    LoadOrderService(current_user=user.username).create_order(
        carrier=carrier,
        driver=driver,
        truck=truck,
        destinations=[
            {
                "client": client,
                "delivery_address": address,
                "products": [{"product": product, "quantity": 42}, {"product": product_b, "quantity": 7}],
            }
        ],
        pallets=[],
    )

    window = FemagDesktopWindow(user=user, demo_mode=True)
    app.processEvents()
    window.findChild(QTableWidget, "loadOrdersTable").setCurrentCell(0, 0)
    app.processEvents()

    metrics = window.findChild(QLabel, "loadOrderMetricsStrip")
    table = window.findChild(QTableWidget, "loadOrdersTable")
    panel = window.findChild(QFrame, "loadOrderInlineDetailPanel")
    button = window.findChild(QPushButton, "viewLoadOrderDetailButton")
    labels: dict[str, QLabel] = panel.property("detailLabels")

    assert window.findChild(QScrollArea, "loadOrderKpiScroll") is None
    assert "Pendientes: " in metrics.text()
    assert "Emitidas hoy: " in metrics.text()
    assert table.rowCount() == 2
    assert table.cellWidget(1, 0) is panel
    assert table.rowSpan(1, 0) == 1
    assert table.columnSpan(1, 0) == table.columnCount()
    assert button.isEnabled() is True
    assert not button.icon().isNull()
    assert not window.findChild(QPushButton, "newLoadOrderButton").icon().isNull()
    headers = [table.horizontalHeaderItem(column).text() for column in range(table.columnCount())]
    action_column = headers.index("Acción")
    pallets_button = table.cellWidget(0, action_column)
    assert pallets_button.isEnabled() is True
    assert pallets_button.text() == "Armar pallets"
    assert table.item(0, headers.index("Preparación de pallets")).text() == "Sin preparar"
    assert labels["summary"].wordWrap() is True
    assert labels["transport"].wordWrap() is True
    assert "ISSUE169 Cliente Norte" in labels["summary"].text()
    assert "Posadas" in labels["summary"].text()
    assert "ISSUE169 Chofer Demo" in labels["transport"].text()

    dialog = LoadOrderDetailDialog(LoadOrder.select().first(), window)
    detail_table = dialog.findChild(QTableWidget, "loadOrderDetailItemsTable")
    assert dialog.findChild(QLabel, "detailOrderNumber").text() == "OC-000001"
    assert detail_table.rowCount() == 2
    assert [detail_table.horizontalHeaderItem(i).text() for i in range(detail_table.columnCount())] == [
        "Cliente",
        "Destino",
        "Producto",
        "Cantidad",
        "Unidad",
    ]
    assert detail_table.item(0, 2).text() == "ISSUE169 Producto forestal con descripcion larga"
    assert detail_table.item(1, 2).text() == "ISSUE169 Segundo producto"


def test_load_order_page_opens_split_budget_pdf_for_each_client(db, tmp_path, monkeypatch):
    from pypdf import PdfReader
    from PyQt5.QtWidgets import QApplication, QLabel, QPushButton, QTableWidget

    from app.models.security import User, UserProfile
    from app.models.masters import Carrier, Client, ClientAddress, Driver, Product, Truck
    from app.services.load_order_service import LoadOrderService
    from app.services.permission_service import PermissionService
    from app.ui.desktop_app import FemagDesktopWindow

    app = QApplication.instance() or QApplication([])
    PermissionService().seed_defaults()
    profile = UserProfile.get(UserProfile.name == "Administrador")
    user = User.create(username="admin_budget_all_ui", password_hash="x", profile=profile)
    carrier = Carrier.create(name="Transporte Budget UI")
    driver = Driver.create(name="Chofer Budget UI", carrier=carrier)
    truck = Truck.create(domain="BUD123", carrier=carrier)
    product_a = Product.create(name="Producto Budget A", unit="kg")
    product_b = Product.create(name="Producto Budget B", unit="bolsas")
    client_a = Client.create(name="Cliente Budget A", cuit="30700018801", iva_condition="RI")
    address_a = ClientAddress.create(
        client=client_a, address_type="entrega", province="Misiones", city="Posadas", address="Ruta Budget A"
    )
    client_b = Client.create(name="Cliente Budget B", cuit="30700018802", iva_condition="RI")
    address_b = ClientAddress.create(
        client=client_b, address_type="entrega", province="Misiones", city="Obera", address="Ruta Budget B"
    )
    LoadOrderService(current_user=user.username).create_order(
        carrier=carrier,
        driver=driver,
        truck=truck,
        destinations=[
            {
                "client": client_a,
                "delivery_address": address_a,
                "observations": "Condición comercial Cliente Budget A.",
                "products": [{"product": product_a, "quantity": 10}],
            },
            {
                "client": client_b,
                "delivery_address": address_b,
                "observations": "Condición comercial Cliente Budget B.",
                "products": [{"product": product_b, "quantity": 20}],
            },
        ],
        pallets=[],
    )
    monkeypatch.setattr("app.ui.desktop_app.LOAD_ORDER_PRINTS_DIR", tmp_path)
    opened_outputs = []
    monkeypatch.setattr("app.ui.desktop_app._open_print_output", lambda path: opened_outputs.append(path))

    window = FemagDesktopWindow(user=user, demo_mode=True)
    app.processEvents()
    window.findChild(QTableWidget, "loadOrdersTable").setCurrentCell(0, 0)
    window.findChild(QPushButton, "budgetLoadOrderButton").click()
    app.processEvents()

    assert len(opened_outputs) == 4
    assert all(path.exists() for path in opened_outputs)
    feedback = window.findChild(QLabel, "loadOrderFeedback").text()
    assert "2 presupuesto" in feedback
    assert "2 sobre" in feedback

    # Los PDF de presupuesto y los de sobre se abren por separado: son
    # archivos distintos para el mismo cliente (#740).
    budget_paths = [path for path in opened_outputs if path.name.startswith("presupuesto_")]
    envelope_paths = [path for path in opened_outputs if path.name.startswith("sobre_")]
    assert len(budget_paths) == 2
    assert len(envelope_paths) == 2

    def _read(paths):
        texts = []
        for path in paths:
            reader = PdfReader(str(path))
            texts.append("\n".join(page.extract_text() or "" for page in reader.pages))
        return texts

    texts = _read(budget_paths)
    assert sum("Cliente Budget A" in text for text in texts) == 1
    assert sum("Cliente Budget B" in text for text in texts) == 1
    assert sum("Observaciones: Condición comercial Cliente Budget A." in text for text in texts) == 1
    assert sum("Observaciones: Condición comercial Cliente Budget B." in text for text in texts) == 1

    envelope_texts = _read(envelope_paths)
    assert sum("Cliente Budget A" in text for text in envelope_texts) == 1
    assert sum("Cliente Budget B" in text for text in envelope_texts) == 1
    assert sum("Ruta Budget A" in text for text in envelope_texts) == 1
    assert sum("Ruta Budget B" in text for text in envelope_texts) == 1

def test_load_order_page_refreshes_detail_selection_before_budgeting(db, tmp_path, monkeypatch):
    from pypdf import PdfReader
    from PyQt5.QtWidgets import QApplication, QPushButton, QTableWidget

    from app.models.security import User, UserProfile
    from app.models.masters import Carrier, Client, ClientAddress, Driver, Product, Truck
    from app.services.load_order_service import LoadOrderService
    from app.services.permission_service import PermissionService
    from app.ui.desktop_app import FemagDesktopWindow

    app = QApplication.instance() or QApplication([])
    PermissionService().seed_defaults()
    profile = UserProfile.get(UserProfile.name == "Administrador")
    user = User.create(username="admin_budget_selection_ui", password_hash="x", profile=profile)
    carrier = Carrier.create(name="Transporte Selection UI")
    driver_a = Driver.create(name="Chofer Selection A", carrier=carrier)
    driver_b = Driver.create(name="Chofer Selection B", carrier=carrier)
    truck_a = Truck.create(domain="SEL123A", carrier=carrier)
    truck_b = Truck.create(domain="SEL123B", carrier=carrier)
    product = Product.create(name="Producto Selection", unit="kg")
    client_a = Client.create(name="Cliente Selection A", cuit="30700028801", iva_condition="RI")
    address_a = ClientAddress.create(
        client=client_a, address_type="entrega", province="Misiones", city="Posadas", address="Ruta Selection A"
    )
    client_b = Client.create(name="Cliente Selection B", cuit="30700028802", iva_condition="RI")
    address_b = ClientAddress.create(
        client=client_b, address_type="entrega", province="Misiones", city="Obera", address="Ruta Selection B"
    )
    client_c = Client.create(name="Cliente Selection C", cuit="30700028803", iva_condition="RI")
    address_c = ClientAddress.create(
        client=client_c, address_type="entrega", province="Misiones", city="Eldorado", address="Ruta Selection C"
    )
    service = LoadOrderService(current_user=user.username)
    first_order = service.create_order(
        carrier=carrier,
        driver=driver_a,
        truck=truck_a,
        destinations=[{"client": client_a, "delivery_address": address_a, "products": [{"product": product, "quantity": 1}]}],
        pallets=[],
    )
    second_order = service.create_order(
        carrier=carrier,
        driver=driver_b,
        truck=truck_b,
        destinations=[
            {
                "client": client_b,
                "delivery_address": address_b,
                "observations": "Presupuesto exclusivo Selection B.",
                "products": [{"product": product, "quantity": 2}],
            },
            {
                "client": client_c,
                "delivery_address": address_c,
                "observations": "Presupuesto exclusivo Selection C.",
                "products": [{"product": product, "quantity": 3}],
            },
        ],
        pallets=[],
    )
    monkeypatch.setattr("app.ui.desktop_app.LOAD_ORDER_PRINTS_DIR", tmp_path)
    opened_outputs = []
    monkeypatch.setattr("app.ui.desktop_app._open_print_output", lambda path: opened_outputs.append(path))

    window = FemagDesktopWindow(user=user, demo_mode=True)
    app.processEvents()
    table = window.findChild(QTableWidget, "loadOrdersTable")

    assert table.item(0, 0).data(256) == second_order.id
    table.setCurrentCell(0, 0)
    app.processEvents()
    window.findChild(QPushButton, "budgetLoadOrderButton").click()
    app.processEvents()

    assert len(opened_outputs) == 4
    budget_paths = [path for path in opened_outputs if path.name.startswith("presupuesto_")]
    envelope_paths = [path for path in opened_outputs if path.name.startswith("sobre_")]
    assert len(budget_paths) == 2
    assert len(envelope_paths) == 2

    def _read(paths):
        texts = []
        for path in paths:
            reader = PdfReader(str(path))
            texts.append("\n".join(page.extract_text() or "" for page in reader.pages))
        return texts

    texts = _read(budget_paths)
    assert sum("Cliente Selection B" in text for text in texts) == 1
    assert sum("Cliente Selection C" in text for text in texts) == 1
    assert all("Cliente Selection A" not in text for text in texts)
    assert sum("Observaciones: Presupuesto exclusivo Selection B." in text for text in texts) == 1
    assert sum("Observaciones: Presupuesto exclusivo Selection C." in text for text in texts) == 1

    # Los sobres son de la orden seleccionada: los clientes B y C, no el A.
    envelope_texts = _read(envelope_paths)
    assert sum("Cliente Selection B" in text for text in envelope_texts) == 1
    assert sum("Cliente Selection C" in text for text in envelope_texts) == 1
    assert all("Cliente Selection A" not in text for text in envelope_texts)

def test_load_order_print_feedback_survives_pdf_viewer_failure(db, tmp_path, monkeypatch):
    from PyQt5.QtWidgets import QApplication, QLabel, QMessageBox, QPushButton, QTableWidget

    from app.models.security import User, UserProfile
    from app.models.masters import Carrier, Client, ClientAddress, Driver, Product, Truck
    from app.services.load_order_service import LoadOrderService
    from app.services.permission_service import PermissionService
    from app.ui.desktop_app import FemagDesktopWindow

    app = QApplication.instance() or QApplication([])
    PermissionService().seed_defaults()
    profile = UserProfile.get(UserProfile.name == "Administrador")
    user = User.create(username="admin_print_open_failure", password_hash="x", profile=profile)
    carrier = Carrier.create(name="Transporte PDF UI")
    driver = Driver.create(name="Chofer PDF UI", carrier=carrier)
    truck = Truck.create(domain="PDF123", carrier=carrier)
    client = Client.create(name="Cliente PDF UI", cuit="30712345009", iva_condition="RI")
    address = ClientAddress.create(
        client=client,
        address_type="entrega",
        province="Misiones",
        city="Posadas",
        address="Ruta PDF",
    )
    product = Product.create(name="Producto PDF UI", unit="kg")
    LoadOrderService(current_user=user.username).create_order(
        carrier=carrier,
        driver=driver,
        truck=truck,
        destinations=[{"client": client, "delivery_address": address, "products": [{"product": product, "quantity": 1}]}],
        pallets=[],
    )
    monkeypatch.setattr("app.ui.desktop_app.LOAD_ORDER_PRINTS_DIR", tmp_path)

    def fail_open(_path):
        raise OSError("visor no disponible")

    monkeypatch.setattr("app.ui.desktop_app._open_print_output", fail_open)
    monkeypatch.setattr(QMessageBox, "question", lambda *_args, **_kwargs: QMessageBox.No)

    window = FemagDesktopWindow(user=user, demo_mode=True)
    app.processEvents()
    window.findChild(QTableWidget, "loadOrdersTable").setCurrentCell(0, 0)
    window.findChild(QPushButton, "printLoadOrderButton").click()
    app.processEvents()

    pdf_path = next(tmp_path.glob("orden_carga_*.pdf")).resolve()
    feedback = window.findChild(QLabel, "loadOrderFeedback").text()

    assert pdf_path.exists()
    assert "PDF generado correctamente" in feedback
    assert str(pdf_path) in feedback
    assert "No se pudo abrir automaticamente" in feedback


def test_load_order_page_edits_pending_order_adding_destination_and_product(db, monkeypatch):
    from PyQt5.QtCore import QTimer
    from PyQt5.QtWidgets import QApplication, QComboBox, QDialog, QPushButton, QTableWidget

    from app.models.load_orders import LoadOrder, LoadOrderDestination, LoadOrderProduct
    from app.models.security import User, UserProfile
    from app.models.masters import Carrier, Client, ClientAddress, Driver, Product, Truck
    from app.services.load_order_service import LoadOrderService
    from app.services.permission_service import PermissionService
    from app.ui.desktop_app import FemagDesktopWindow, LoadOrderProductDialog

    app = QApplication.instance() or QApplication([])
    PermissionService().seed_defaults()
    profile = UserProfile.get(UserProfile.name == "Administrador")
    user = User.create(username="admin_edit_order_ui", password_hash="x", profile=profile)
    carrier = Carrier.create(name="Transporte Editar UI")
    driver = Driver.create(name="Chofer Editar UI", carrier=carrier)
    truck = Truck.create(domain="EDI123", carrier=carrier)
    product_a = Product.create(name="Producto Editar A", unit="kg")
    product_b = Product.create(name="Producto Editar B", unit="bolsas")
    client_a = Client.create(name="Cliente Editar A", cuit="30700008801", iva_condition="RI")
    address_a = ClientAddress.create(
        client=client_a,
        address_type="entrega",
        province="Misiones",
        city="Posadas",
        address="Ruta A",
    )
    client_b = Client.create(name="Cliente Editar B", cuit="30700008802", iva_condition="RI")
    address_b = ClientAddress.create(
        client=client_b,
        address_type="entrega",
        province="Misiones",
        city="Obera",
        address="Ruta B",
    )
    order = LoadOrderService(current_user=user.username).create_order(
        carrier=carrier,
        driver=driver,
        truck=truck,
        destinations=[
            {
                "client": client_a,
                "delivery_address": address_a,
                "products": [{"product": product_a, "quantity": 10}],
            }
        ],
        pallets=[],
    )

    def accept_product(product_dialog):
        product_dialog.product = {
            "product_id": product_b.id,
            "product_label": product_b.name,
            "quantity": 7,
            "unit": product_b.unit,
        }
        return QDialog.Accepted

    monkeypatch.setattr(LoadOrderProductDialog, "exec_", accept_product)

    window = FemagDesktopWindow(user=user, demo_mode=True)
    app.processEvents()
    window.findChild(QTableWidget, "loadOrdersTable").setCurrentCell(0, 0)

    def fill_edit_dialog():
        dialog = app.activeModalWidget()
        assert dialog is not None
        assert dialog.findChild(QTableWidget, "loadOrderDestinationDraftTable").rowCount() == 1
        _set_combo(dialog.findChild(QComboBox, "loadOrderClientInput"), client_b.id)
        _set_combo(dialog.findChild(QComboBox, "loadOrderAddressInput"), address_b.id)
        dialog.findChild(QPushButton, "addLoadOrderClientButton").click()
        dialog.findChild(QTableWidget, "loadOrderDestinationDraftTable").setCurrentCell(1, 0)
        dialog.findChild(QPushButton, "addLoadOrderProductButton").click()
        dialog.findChild(QPushButton, "saveLoadOrderButton").click()

    QTimer.singleShot(0, fill_edit_dialog)
    window.findChild(QPushButton, "editLoadOrderButton").click()
    app.processEvents()

    assert LoadOrder.get_by_id(order.id).order_number == order.order_number
    assert LoadOrderDestination.select().where(LoadOrderDestination.order == order).count() == 2
    assert LoadOrderProduct.select().where(LoadOrderProduct.order == order).count() == 2
    assert "VARIOS" in window.findChild(QTableWidget, "loadOrdersTable").item(0, 2).text()


def test_load_order_page_disables_emit_and_edit_for_issued_order(db):
    from PyQt5.QtCore import QTimer
    from PyQt5.QtWidgets import QApplication, QPushButton, QTableWidget

    from app.models.security import User, UserProfile
    from app.models.masters import Carrier, Client, ClientAddress, Driver, Product, Truck
    from app.services.load_order_operation_service import LoadOrderOperationService
    from app.services.load_order_service import LoadOrderService
    from app.services.permission_service import PermissionService
    from app.ui.desktop_app import FemagDesktopWindow

    app = QApplication.instance() or QApplication([])
    PermissionService().seed_defaults()
    profile = UserProfile.get(UserProfile.name == "Administrador")
    user = User.create(username="admin_issued_actions_ui", password_hash="x", profile=profile)
    carrier = Carrier.create(name="Transporte Emitida UI")
    driver = Driver.create(name="Chofer Emitida UI", carrier=carrier)
    truck = Truck.create(domain="EMI123", carrier=carrier)
    client = Client.create(name="Cliente Emitida UI", cuit="30700008803", iva_condition="RI")
    address = ClientAddress.create(
        client=client,
        address_type="entrega",
        province="Misiones",
        city="Posadas",
        address="Ruta Emitida",
    )
    product = Product.create(name="Producto Emitida UI", unit="kg")
    order = LoadOrderService(current_user=user.username).create_order(
        carrier=carrier,
        driver=driver,
        truck=truck,
        destinations=[{"client": client, "delivery_address": address, "products": [{"product": product, "quantity": 1}]}],
        pallets=[],
    )
    _complete_order_for_issue(order, user.username)
    LoadOrderOperationService(current_user=user.username).issue(order)

    window = FemagDesktopWindow(user=user, demo_mode=True)
    app.processEvents()
    window.findChild(QTableWidget, "loadOrdersTable").setCurrentCell(0, 0)
    app.processEvents()

    issue_button = window.findChild(QPushButton, "issueLoadOrderButton")
    edit_button = window.findChild(QPushButton, "editLoadOrderButton")
    table = window.findChild(QTableWidget, "loadOrdersTable")
    headers = [table.horizontalHeaderItem(column).text() for column in range(table.columnCount())]
    pallets_button = table.cellWidget(0, headers.index("Acción"))

    assert issue_button.isEnabled() is False
    assert edit_button.isEnabled() is False
    assert "emitida" in issue_button.toolTip().lower()
    assert "pendientes" in edit_button.toolTip().lower()
    assert pallets_button.text() == "Ver pallets"
    assert pallets_button.isEnabled() is True

    opened_modes = []

    def inspect_pallet_dialog():
        dialog = app.activeModalWidget()
        assert dialog is not None
        opened_modes.append(dialog.read_only)
        assert dialog.findChild(QPushButton, "saveLoadOrderPalletsButton") is None
        dialog.reject()

    QTimer.singleShot(0, inspect_pallet_dialog)
    pallets_button.click()
    app.processEvents()

    assert opened_modes == [True]


def test_load_order_page_treats_legacy_unissued_status_as_actionable(db):
    from PyQt5.QtWidgets import QApplication, QPushButton, QTableWidget

    from app.models.load_orders import LoadOrder
    from app.models.security import User, UserProfile
    from app.models.masters import Carrier, Client, ClientAddress, Driver, Product, Truck
    from app.services.load_order_service import LoadOrderService
    from app.services.permission_service import PermissionService
    from app.ui.desktop_app import FemagDesktopWindow

    app = QApplication.instance() or QApplication([])
    PermissionService().seed_defaults()
    profile = UserProfile.get(UserProfile.name == "Administrador")
    user = User.create(username="admin_legacy_draft_ui", password_hash="x", profile=profile)
    carrier = Carrier.create(name="Transporte No Emitida UI")
    driver = Driver.create(name="Chofer No Emitida UI", carrier=carrier)
    truck = Truck.create(domain="BOR123", carrier=carrier)
    client = Client.create(name="Cliente No Emitida UI", cuit="30700008830", iva_condition="RI")
    address = ClientAddress.create(
        client=client,
        address_type="entrega",
        province="Misiones",
        city="Posadas",
        address="Ruta No Emitida",
    )
    product = Product.create(name="Producto No Emitida UI", unit="kg")
    order = LoadOrderService(current_user=user.username).create_order(
        carrier=carrier,
        driver=driver,
        truck=truck,
        destinations=[{"client": client, "delivery_address": address, "products": [{"product": product, "quantity": 1}]}],
        pallets=[],
    )
    order.status = "Preparacion"
    order.save()

    window = FemagDesktopWindow(user=user, demo_mode=True)
    app.processEvents()
    window.findChild(QTableWidget, "loadOrdersTable").setCurrentCell(0, 0)
    app.processEvents()

    assert window.findChild(QPushButton, "issueLoadOrderButton").isEnabled() is True
    assert window.findChild(QPushButton, "editLoadOrderButton").isEnabled() is True


def test_load_order_page_closes_issued_order_and_releases_driver(db, monkeypatch):
    from PyQt5.QtWidgets import QApplication, QDialog, QLabel, QPushButton, QTableWidget

    from app.models.load_orders import LoadOrder, LoadOrderClosure
    from app.models.security import User, UserProfile
    from app.models.masters import Carrier, Client, ClientAddress, Driver, Product, Truck
    from app.services.load_order_operation_service import LoadOrderOperationService
    from app.services.load_order_service import LoadOrderService
    from app.services.permission_service import PermissionService
    from app.ui.desktop_app import FemagDesktopWindow
    from app.ui.load_order_closure_dialog import LoadOrderClosureDialog

    app = QApplication.instance() or QApplication([])
    PermissionService().seed_defaults()
    profile = UserProfile.get(UserProfile.name == "Administrador")
    user = User.create(username="admin_close_issued_ui", password_hash="x", profile=profile)
    carrier = Carrier.create(name="Transporte Cierre UI")
    driver = Driver.create(name="Chofer Cierre UI", carrier=carrier)
    truck = Truck.create(domain="CIE123", carrier=carrier)
    client = Client.create(name="Cliente Cierre UI", cuit="30700008804", iva_condition="RI")
    address = ClientAddress.create(
        client=client,
        address_type="entrega",
        province="Misiones",
        city="Posadas",
        address="Ruta Cierre",
    )
    product = Product.create(name="Producto Cierre UI", unit="kg")
    order = LoadOrderService(current_user=user.username).create_order(
        carrier=carrier,
        driver=driver,
        truck=truck,
        destinations=[{"client": client, "delivery_address": address, "products": [{"product": product, "quantity": 1}]}],
        pallets=[],
    )
    _complete_order_for_issue(order, user.username)
    LoadOrderOperationService(current_user=user.username).issue(order)

    def accept_without_payment(dialog):
        dialog._closure = dialog.service.close_order(
            dialog.order,
            no_payment_reason="Queda en cuenta corriente",
        )
        return QDialog.Accepted

    monkeypatch.setattr(LoadOrderClosureDialog, "exec_", accept_without_payment)

    window = FemagDesktopWindow(user=user, demo_mode=True)
    app.processEvents()
    window.findChild(QTableWidget, "loadOrdersTable").setCurrentCell(0, 0)
    app.processEvents()

    close_button = window.findChild(QPushButton, "closeLoadOrderButton")
    assert close_button.isEnabled() is True

    close_button.click()
    app.processEvents()

    assert LoadOrder.get_by_id(order.id).status == LoadOrder.STATUS_CLOSED
    closure = LoadOrderClosure.get(LoadOrderClosure.order == order)
    assert closure.status == LoadOrderClosure.STATUS_ACTIVE
    assert closure.closed_by == user.username
    assert Driver.get_by_id(driver.id).available is True
    assert "cerrada" in window.findChild(QLabel, "loadOrderFeedback").text().lower()


def test_load_order_page_has_single_print_action_and_real_search_filter(db, tmp_path, monkeypatch):
    from PyQt5.QtCore import Qt
    from PyQt5.QtWidgets import QApplication, QLabel, QLineEdit, QPushButton, QTableWidget

    from app.models.security import User, UserProfile
    from app.models.masters import Carrier, Client, ClientAddress, Driver, Product, Truck
    from app.services.load_order_service import LoadOrderService
    from app.services.permission_service import PermissionService
    from app.ui.desktop_app import FemagDesktopWindow

    app = QApplication.instance() or QApplication([])
    PermissionService().seed_defaults()
    profile = UserProfile.get(UserProfile.name == "Administrador")
    user = User.create(username="admin_search_ui", password_hash="x", profile=profile)
    carrier = Carrier.create(name="Transporte Buscar UI")
    driver_a = Driver.create(name="Chofer Buscar UI A", carrier=carrier)
    truck_a = Truck.create(domain="BUS123", carrier=carrier)
    driver_b = Driver.create(name="Chofer Buscar UI B", carrier=carrier)
    truck_b = Truck.create(domain="BUS456", carrier=carrier)
    product = Product.create(name="Producto Buscar UI", unit="kg")
    client_a = Client.create(name="Cliente Norte Buscar", cuit="30712345001", iva_condition="RI")
    address_a = ClientAddress.create(
        client=client_a,
        address_type="entrega",
        province="Misiones",
        city="Posadas",
        address="Ruta Norte",
    )
    client_b = Client.create(name="Cliente Sur Buscar", cuit="30712345002", iva_condition="RI")
    address_b = ClientAddress.create(
        client=client_b,
        address_type="entrega",
        province="Misiones",
        city="Obera",
        address="Ruta Sur",
    )
    service = LoadOrderService(current_user=user.username)
    order_a = service.create_order(
        carrier=carrier,
        driver=driver_a,
        truck=truck_a,
        destinations=[{"client": client_a, "delivery_address": address_a, "products": [{"product": product, "quantity": 1}]}],
        pallets=[],
    )
    service.create_order(
        carrier=carrier,
        driver=driver_b,
        truck=truck_b,
        destinations=[{"client": client_b, "delivery_address": address_b, "products": [{"product": product, "quantity": 2}]}],
        pallets=[],
    )
    monkeypatch.setattr("app.ui.desktop_app.LOAD_ORDER_PRINTS_DIR", tmp_path)

    window = FemagDesktopWindow(user=user, demo_mode=True)
    app.processEvents()
    search_input = window.findChild(QLineEdit, "loadOrderSearchInput")
    search_button = window.findChild(QPushButton, "searchLoadOrderButton")
    reprint_button = window.findChild(QPushButton, "reprintLoadOrderButton")
    table = window.findChild(QTableWidget, "loadOrdersTable")
    feedback = window.findChild(QLabel, "loadOrderFeedback")

    assert search_input is not None
    assert reprint_button is not None
    assert reprint_button.isHidden() is False
    assert reprint_button.isEnabled() is False
    assert window.findChild(QPushButton, "printLoadOrderButton").text() == "Imprimir"
    assert table.rowCount() == 3

    search_input.setText("Norte")
    search_button.click()
    app.processEvents()

    assert table.rowCount() == 2
    assert table.item(0, 0).data(Qt.UserRole) == order_a.id
    assert "1 resultado" in feedback.text().lower()


def test_load_order_page_hides_reprint_without_permission(db):
    from PyQt5.QtWidgets import QApplication, QPushButton

    from app.models.security import User, UserProfile
    from app.ui.desktop_app import FemagDesktopWindow

    app = QApplication.instance() or QApplication([])
    profile = UserProfile.create(name="Sin reimpresion")
    user = User.create(username="sin_reimpresion_ui", password_hash="x", profile=profile)

    window = FemagDesktopWindow(user=user, demo_mode=True)
    app.processEvents()

    reprint_button = window.findChild(QPushButton, "reprintLoadOrderButton")
    assert reprint_button is not None
    assert reprint_button.isHidden() is True


def test_load_order_page_blocks_annul_without_permission(db):
    from PyQt5.QtWidgets import QApplication, QLabel, QPushButton, QTableWidget

    from app.models.load_orders import LoadOrder
    from app.models.security import User, UserProfile
    from app.models.masters import Carrier, Client, ClientAddress, Driver, Product, Truck
    from app.services.load_order_service import LoadOrderService
    from app.services.permission_service import PermissionService
    from app.ui.desktop_app import FemagDesktopWindow

    app = QApplication.instance() or QApplication([])
    PermissionService().seed_defaults()
    profile = UserProfile.get(UserProfile.name == "Secretaría")
    user = User.create(username="secretaria_ui", password_hash="x", profile=profile)
    carrier = Carrier.create(name="Transporte UI")
    driver = Driver.create(name="Chofer UI", carrier=carrier)
    truck = Truck.create(domain="UI123AA", carrier=carrier)
    client = Client.create(name="Cliente UI", cuit="30712345678", iva_condition="RI")
    address = ClientAddress.create(
        client=client,
        address_type="entrega",
        province="Misiones",
        city="Posadas",
        address="Ruta UI",
    )
    product = Product.create(name="Producto UI", unit="kg")
    order = LoadOrderService(current_user=user.username).create_order(
        carrier=carrier,
        driver=driver,
        truck=truck,
        destinations=[{"client": client, "delivery_address": address, "products": [{"product": product, "quantity": 1}]}],
        pallets=[],
    )

    window = FemagDesktopWindow(user=user, demo_mode=True)
    app.processEvents()
    window.findChild(QTableWidget, "loadOrdersTable").setCurrentCell(0, 0)
    window.findChild(QPushButton, "annulLoadOrderButton").click()
    app.processEvents()

    assert LoadOrder.get_by_id(order.id).status == LoadOrder.STATUS_PENDING
    assert "permiso" in window.findChild(QLabel, "loadOrderFeedback").text().lower()


def test_load_order_dialog_excludes_inactive_delivery_addresses(db):
    from PyQt5.QtCore import Qt
    from PyQt5.QtWidgets import QApplication, QComboBox

    from app.models.masters import Client, ClientAddress
    from app.services.load_order_service import LoadOrderService
    from app.ui.desktop_app import LoadOrderEntryDialog

    app = QApplication.instance() or QApplication([])
    client = Client.create(name="Cliente Inactivo UI", cuit="30700000003", iva_condition="RI")
    active_address = ClientAddress.create(
        client=client,
        address_type="entrega",
        province="Misiones",
        city="Posadas",
        address="Ruta Activa",
    )
    inactive_address = ClientAddress.create(
        client=client,
        address_type="entrega",
        province="Misiones",
        city="Obera",
        address="Ruta Inactiva",
        active=False,
    )

    dialog = LoadOrderEntryDialog(LoadOrderService(current_user="ui_issue97"), "ui_issue97")
    app.processEvents()

    client_combo = dialog.findChild(QComboBox, "loadOrderClientInput")
    address_combo = dialog.findChild(QComboBox, "loadOrderAddressInput")
    assert client_combo.isEditable()
    assert client_combo.completer().filterMode() == Qt.MatchContains
    client_combo.completer().setCompletionPrefix("inactivo ui")
    assert client_combo.completer().completionModel().rowCount() == 1
    _set_combo(client_combo, client.id)
    app.processEvents()

    assert address_combo.findData(active_address.id) >= 0
    assert address_combo.findData(inactive_address.id) == -1


def test_load_order_dialog_auto_selects_single_delivery_address(db):
    from PyQt5.QtWidgets import QApplication, QComboBox

    from app.models.masters import Client, ClientAddress
    from app.services.load_order_service import LoadOrderService
    from app.ui.desktop_app import LoadOrderEntryDialog

    app = QApplication.instance() or QApplication([])
    client = Client.create(name="Cliente Unico UI", cuit="30700000004", iva_condition="RI")
    address = ClientAddress.create(
        client=client,
        address_type="entrega",
        province="Misiones",
        city="Posadas",
        address="Ruta Unica",
    )

    dialog = LoadOrderEntryDialog(LoadOrderService(current_user="ui_issue97"), "ui_issue97")
    app.processEvents()

    client_combo = dialog.findChild(QComboBox, "loadOrderClientInput")
    address_combo = dialog.findChild(QComboBox, "loadOrderAddressInput")
    _set_combo(client_combo, client.id)
    app.processEvents()

    assert address_combo.currentData() == address.id


def test_load_order_dialog_shows_feedback_when_no_active_addresses(db):
    from PyQt5.QtWidgets import QApplication, QComboBox, QLabel

    from app.models.masters import Client, ClientAddress
    from app.services.load_order_service import LoadOrderService
    from app.ui.desktop_app import LoadOrderEntryDialog

    app = QApplication.instance() or QApplication([])
    client = Client.create(name="Cliente Sin Lugar UI", cuit="30700000005", iva_condition="RI")
    ClientAddress.create(
        client=client,
        address_type="entrega",
        province="Misiones",
        city="Posadas",
        address="Ruta Inactiva",
        active=False,
    )

    dialog = LoadOrderEntryDialog(LoadOrderService(current_user="ui_issue97"), "ui_issue97")
    app.processEvents()

    client_combo = dialog.findChild(QComboBox, "loadOrderClientInput")
    address_combo = dialog.findChild(QComboBox, "loadOrderAddressInput")
    _set_combo(client_combo, client.id)
    app.processEvents()

    assert address_combo.currentData() is None
    feedback = dialog.findChild(QLabel, "loadOrderDialogFeedback")
    assert "no tiene lugares de entrega activos" in feedback.text()


def test_demo_seed_client_1_has_two_active_addresses(db):
    from app.models.masters import Client
    from app.ui.desktop_app import _address_options, _seed_demo_masters

    _seed_demo_masters()

    client_1 = Client.get(Client.cuit == "30777777772")
    assert client_1.name == "Demo 1"

    options = _address_options(client_id=client_1.id)
    assert len(options) == 2
    labels = [label for _id, label in options]
    assert any("Posadas" in label for label in labels)
    assert any("Eldorado" in label for label in labels)


def test_demo_seed_client_2_has_one_active_address(db):
    from app.models.masters import Client
    from app.ui.desktop_app import _address_options, _seed_demo_masters

    _seed_demo_masters()

    client = Client.get(Client.cuit == "30777777773")
    assert client.name == "Demo 2"

    options = _address_options(client_id=client.id)
    assert len(options) == 1
    label = options[0][1]
    assert "Garuhape" in label


def test_demo_seed_client_inactive_has_no_active_addresses(db):
    from app.models.masters import Client, ClientAddress
    from app.ui.desktop_app import _address_options, _seed_demo_masters

    _seed_demo_masters()

    client = Client.get(Client.cuit == "30777777774")
    assert client.name == "Sin Entregas Activas"

    total_addresses = ClientAddress.select().where(ClientAddress.client == client).count()
    assert total_addresses == 1
    active_count = ClientAddress.select().where(
        (ClientAddress.client == client) & (ClientAddress.active == True)
    ).count()
    assert active_count == 0

    options = _address_options(client_id=client.id)
    assert len(options) == 0


def test_demo_seed_address_options_without_client_returns_all_active(db):
    from app.ui.desktop_app import _address_options, _seed_demo_masters

    _seed_demo_masters()

    options = _address_options(client_id=None)
    assert len(options) == 3


def test_address_options_include_shared_and_fiscal(db):
    from app.models.masters import Client, ClientAddress
    from app.ui.desktop_app import _address_options

    client = Client.create(name="Cliente Tipos", cuit="30700000222", iva_condition="RI")
    fiscal = ClientAddress.create(
        client=client, address_type="fiscal", province="Misiones", city="Posadas", address="Fiscal"
    )
    shared = ClientAddress.create(
        client=client,
        address_type="fiscal_entrega",
        province="Misiones",
        city="Posadas",
        address="Compartido",
    )

    ids = [address_id for address_id, _label in _address_options(client_id=client.id)]

    assert shared.id in ids
    assert fiscal.id in ids
    assert ids.index(shared.id) < ids.index(fiscal.id)


def test_demo_load_order_dialog_shows_correct_addresses_per_client(db):
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt5.QtWidgets import QApplication, QComboBox, QLabel

    from app.models.masters import Client
    from app.services.load_order_service import LoadOrderService
    from app.ui.desktop_app import LoadOrderEntryDialog, _seed_demo_masters

    _seed_demo_masters()

    app = QApplication.instance() or QApplication([])
    dialog = LoadOrderEntryDialog(LoadOrderService(current_user="demo"), "demo")
    app.processEvents()

    client_combo = dialog.findChild(QComboBox, "loadOrderClientInput")
    address_combo = dialog.findChild(QComboBox, "loadOrderAddressInput")
    feedback = dialog.findChild(QLabel, "loadOrderDialogFeedback")

    client_1 = Client.get(Client.cuit == "30777777772")
    client_2 = Client.get(Client.cuit == "30777777773")
    client_inactive = Client.get(Client.cuit == "30777777774")

    _set_combo(client_combo, client_1.id)
    app.processEvents()
    assert address_combo.count() > 1
    items = [address_combo.itemText(i) for i in range(address_combo.count())]
    assert any("Posadas" in item for item in items)
    assert any("Eldorado" in item for item in items)

    _set_combo(client_combo, client_2.id)
    app.processEvents()
    assert address_combo.currentText() != "-- Seleccione --"
    assert "Garuhape" in address_combo.currentText()

    _set_combo(client_combo, client_inactive.id)
    app.processEvents()
    assert address_combo.currentData() is None
    assert "no tiene lugares de entrega activos" in feedback.text()

    _set_combo(client_combo, client_1.id)
    app.processEvents()
    assert address_combo.count() > 1


def test_demo_seed_inactive_address_excluded_from_all_clients(db):
    from app.models.masters import Client, ClientAddress
    from app.ui.desktop_app import _address_options, _seed_demo_masters

    _seed_demo_masters()

    client = Client.get(Client.cuit == "30777777774")
    inactive_address = ClientAddress.get(
        ClientAddress.client == client, ClientAddress.active == False
    )

    all_options = _address_options(client_id=None)
    ids = [opt_id for opt_id, _label in all_options]
    assert inactive_address.id not in ids
def test_load_order_dialog_shows_feedback_when_driver_has_inactive_carrier(db):
    from PyQt5.QtWidgets import QApplication, QComboBox, QLabel

    from app.models.masters import Carrier, Driver, Truck
    from app.services.load_order_service import LoadOrderService
    from app.ui.desktop_app import LoadOrderEntryDialog

    app = QApplication.instance() or QApplication([])
    carrier = Carrier.create(name="Transporte Inactivo UI", active=False)
    driver = Driver.create(name="Chofer Carrier Inactivo", carrier=carrier)
    Truck.create(domain="INACTIVO", carrier=carrier)

    dialog = LoadOrderEntryDialog(LoadOrderService(current_user="ui_issue98"), "ui_issue98")
    app.processEvents()

    driver_combo = dialog.findChild(QComboBox, "loadOrderDriverInput")
    carrier_combo = dialog.findChild(QComboBox, "loadOrderCarrierInput")
    truck_combo = dialog.findChild(QComboBox, "loadOrderTruckInput")
    _set_combo(driver_combo, driver.id)
    app.processEvents()

    assert carrier_combo.currentData() is None
    assert truck_combo.currentData() is None
    feedback = dialog.findChild(QLabel, "loadOrderDialogFeedback")
    assert "inactivo" in feedback.text()


def test_load_order_dialog_shows_feedback_when_no_compatible_trucks(db):
    from PyQt5.QtWidgets import QApplication, QComboBox, QLabel

    from app.models.masters import Carrier, Driver
    from app.services.load_order_service import LoadOrderService
    from app.ui.desktop_app import LoadOrderEntryDialog

    app = QApplication.instance() or QApplication([])
    carrier = Carrier.create(name="Transporte Sin Camion UI", active=True)
    driver = Driver.create(name="Chofer Sin Camion", carrier=carrier)

    dialog = LoadOrderEntryDialog(LoadOrderService(current_user="ui_issue98"), "ui_issue98")
    app.processEvents()

    driver_combo = dialog.findChild(QComboBox, "loadOrderDriverInput")
    carrier_combo = dialog.findChild(QComboBox, "loadOrderCarrierInput")
    truck_combo = dialog.findChild(QComboBox, "loadOrderTruckInput")
    _set_combo(driver_combo, driver.id)
    app.processEvents()

    assert carrier_combo.currentData() == carrier.id
    assert truck_combo.currentData() is None
    feedback = dialog.findChild(QLabel, "loadOrderDialogFeedback")
    assert "camiones" in feedback.text()


def test_load_order_dialog_auto_selects_single_compatible_truck(db):
    from PyQt5.QtWidgets import QApplication, QComboBox

    from app.models.masters import Carrier, Driver, Truck
    from app.services.load_order_service import LoadOrderService
    from app.ui.desktop_app import LoadOrderEntryDialog

    app = QApplication.instance() or QApplication([])
    carrier = Carrier.create(name="Transporte Unico Truck UI", active=True)
    driver = Driver.create(name="Chofer Unico Truck", carrier=carrier)
    truck = Truck.create(domain="UNICO", carrier=carrier)

    dialog = LoadOrderEntryDialog(LoadOrderService(current_user="ui_issue98"), "ui_issue98")
    app.processEvents()

    driver_combo = dialog.findChild(QComboBox, "loadOrderDriverInput")
    truck_combo = dialog.findChild(QComboBox, "loadOrderTruckInput")
    _set_combo(driver_combo, driver.id)
    app.processEvents()

    assert truck_combo.currentData() == truck.id


def test_load_order_keyboard_flow_skips_automatic_fields_and_focuses_each_step(db):
    from PyQt5.QtCore import Qt
    from PyQt5.QtTest import QTest
    from PyQt5.QtWidgets import QApplication

    from app.services.load_order_service import LoadOrderService
    from app.ui.desktop_app import LoadOrderEntryDialog

    def assert_focus_inside(control):
        focused = app.focusWidget()
        assert focused is control or control.isAncestorOf(focused)

    app = QApplication.instance() or QApplication([])
    data = _master_data()
    dialog = LoadOrderEntryDialog(LoadOrderService(current_user="issue247"), "issue247")
    dialog.show()
    app.processEvents()

    dialog.order_date.setFocus()
    QTest.keyClick(dialog.order_date, Qt.Key_Tab)
    assert_focus_inside(dialog.driver_combo)

    QTest.keyClick(app.focusWidget(), Qt.Key_Return)
    assert_focus_inside(dialog.truck_combo)
    assert dialog.carrier_combo.isEnabled() is False

    dialog.observations_input.setFocus()
    QTest.keyClick(dialog.observations_input, Qt.Key_Return)
    assert app.focusWidget() is dialog.next_step_button

    dialog.next_step_button.click()
    app.processEvents()
    assert dialog.step_stack.currentIndex() == 1
    assert_focus_inside(dialog.client_combo)

    QTest.keyClick(app.focusWidget(), Qt.Key_Tab)
    assert_focus_inside(dialog.address_combo)
    QTest.keyClick(app.focusWidget(), Qt.Key_Tab)
    assert app.focusWidget() is dialog.add_destination_button

    dialog.destination_budget_description_input.setEnabled(True)
    dialog.destination_budget_description_input.setFocus()
    QTest.keyClick(dialog.destination_budget_description_input, Qt.Key_Tab)
    assert app.focusWidget() is dialog.next_step_button

    _set_combo(dialog.client_combo, data["client"].id)
    _set_combo(dialog.address_combo, data["address"].id)
    dialog.add_destination_button.click()
    app.processEvents()

    assert dialog.step_stack.currentIndex() == 2
    assert app.focusWidget() is dialog.add_product_button


def test_product_dialog_tab_and_enter_follow_manual_input_order(db):
    from PyQt5.QtCore import Qt
    from PyQt5.QtTest import QTest
    from PyQt5.QtWidgets import QApplication

    from app.ui.desktop_app import LoadOrderProductDialog

    def assert_focus_inside(control):
        focused = app.focusWidget()
        assert focused is control or control.isAncestorOf(focused)

    app = QApplication.instance() or QApplication([])
    data = _master_data()
    dialog = LoadOrderProductDialog(client=data["client"])
    dialog.show()
    dialog.product_combo.setFocus()
    app.processEvents()

    QTest.keyClick(app.focusWidget(), Qt.Key_Tab)
    assert_focus_inside(dialog.quantity_input)
    QTest.keyClick(app.focusWidget(), Qt.Key_Return)
    assert_focus_inside(dialog.cantidad_despues_input)
    QTest.keyClick(app.focusWidget(), Qt.Key_Return)
    assert_focus_inside(dialog.precio_input)
    QTest.keyClick(app.focusWidget(), Qt.Key_Return)
    assert_focus_inside(dialog.descuento_input)
    QTest.keyClick(app.focusWidget(), Qt.Key_Return)
    assert app.focusWidget() is dialog.add_button


def test_issue_568_product_dialog_prefills_existing_line_for_edit(db):
    from PyQt5.QtWidgets import QApplication

    from app.ui.desktop_app import LoadOrderProductDialog

    app = QApplication.instance() or QApplication([])
    data = _master_data()
    draft = {
        "product_id": data["product"].id,
        "product_label": data["product"].name,
        "quantity": 12.5,
        "unit": data["product"].unit,
        "precio_neto_unitario": 9500.0,
        "descuento_porcentaje": 5.0,
        "iva_porcentaje": 21.0,
    }

    dialog = LoadOrderProductDialog(client=data["client"], product=draft)
    app.processEvents()

    assert dialog.windowTitle() == "Editar producto"
    assert dialog.product_combo.currentData() == data["product"].id
    assert dialog.quantity_input.value() == 12.5
    assert dialog.precio_input.value() == 9500.0
    assert dialog.descuento_input.value() == 5.0
    assert dialog.iva_input.value() == 21.0
    assert dialog.add_button.text() == "Guardar cambios"


def test_issue_568_edit_product_replaces_draft_and_recalculates(db, monkeypatch):
    from PyQt5.QtWidgets import QApplication, QDialog

    from app.services.load_order_service import LoadOrderService
    from app.ui import desktop_app
    from app.ui.desktop_app import LoadOrderEntryDialog

    app = QApplication.instance() or QApplication([])
    data = _master_data()
    dialog = LoadOrderEntryDialog(LoadOrderService(current_user="issue568"), "issue568")
    dialog.destinations = [{
        "client_id": data["client"].id,
        "client_label": data["client"].name,
        "address_id": data["address"].id,
        "address_label": data["address"].address,
        "observations": None,
        "products": [{
            "product_id": data["product"].id,
            "product_label": data["product"].name,
            "quantity": 10.0,
            "unit": data["product"].unit,
            "precio_neto_unitario": 100.0,
            "descuento_porcentaje": 0.0,
            "iva_porcentaje": 21.0,
            "total": 1210.0,
        }],
    }]
    dialog._render_destinations()
    dialog.destination_table.setCurrentCell(0, 0)
    dialog.product_table.setCurrentCell(0, 0)

    class FakeProductDialog:
        def __init__(self, parent=None, *, client=None, product=None):
            assert product["quantity"] == 10.0
            self.product = dict(product)
            self.product["quantity"] = 15.0
            self.product["total"] = 1815.0

        def exec_(self):
            return QDialog.Accepted

    monkeypatch.setattr(desktop_app, "LoadOrderProductDialog", FakeProductDialog)
    dialog._edit_product()
    app.processEvents()

    assert dialog.destinations[0]["products"][0]["quantity"] == 15.0
    assert dialog.product_table.item(0, 1).text() == "15"
    assert dialog.product_table.item(0, 2).text() == "15"
    assert dialog.product_table.item(0, 3).text() == "0"
    assert "1,815.00" in dialog.product_table.item(0, 7).text()
