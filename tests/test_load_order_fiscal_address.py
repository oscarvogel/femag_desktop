"""La orden de carga acepta el domicilio fiscal del cliente (decision 30/12/2026)."""

import os

import pytest

from conftest import _master_data

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _dialog(app, *, order=None):
    from app.services.load_order_service import LoadOrderService
    from app.ui.desktop_app import LoadOrderEntryDialog

    dialog = LoadOrderEntryDialog(
        LoadOrderService(current_user="fiscal_address"), "fiscal_address", order=order
    )
    app.processEvents()
    return dialog


def _combos(dialog):
    from PyQt5.QtWidgets import QComboBox

    return (
        dialog.findChild(QComboBox, "loadOrderClientInput"),
        dialog.findChild(QComboBox, "loadOrderAddressInput"),
    )


def _select_client(app, dialog, client):
    client_combo, _address_combo = _combos(dialog)
    index = client_combo.findData(client.id)
    assert index >= 0
    client_combo.setCurrentIndex(index)
    app.processEvents()


def _client_with_fiscal(*, active=True, address="Calle Fiscal 100", city="Posadas"):
    from app.models.masters import Client, ClientAddress

    client = Client.create(name="Cliente Domicilio Fiscal", cuit="30700088001", iva_condition="RI")
    fiscal = ClientAddress.create(
        client=client,
        address_type="fiscal",
        province="Misiones",
        city=city,
        address=address,
        active=active,
    )
    return client, fiscal


def test_client_with_only_fiscal_address_is_offered_preselected_and_added(db):
    from PyQt5.QtWidgets import QApplication, QPushButton

    from app.models.masters import ClientAddress

    app = QApplication.instance() or QApplication([])
    client, fiscal = _client_with_fiscal()
    dialog = _dialog(app)
    client_combo, address_combo = _combos(dialog)

    _select_client(app, dialog, client)

    index = address_combo.findData(fiscal.id)
    assert index >= 0
    assert address_combo.itemText(index).endswith(" (Fiscal)")
    assert address_combo.currentData() == fiscal.id
    assert "no tiene lugares de entrega activos" not in dialog.feedback.text()
    # La etiqueta con sufijo no deja el destino como texto pendiente de alta.
    assert dialog._pending_destination_text() == ""

    # Escribir la etiqueta completa con el sufijo sigue seleccionando el domicilio.
    address_combo.lineEdit().setText(address_combo.itemText(index))
    address_combo.lineEdit().editingFinished.emit()
    app.processEvents()
    assert address_combo.currentData() == fiscal.id

    dialog.findChild(QPushButton, "addLoadOrderClientButton").click()
    app.processEvents()

    assert len(dialog.destinations) == 1
    assert dialog.destinations[0]["address_id"] == fiscal.id
    assert ClientAddress.get_by_id(fiscal.id).address_type == "fiscal"


def test_load_order_service_accepts_fiscal_address_and_edit_keeps_destination(db):
    from PyQt5.QtWidgets import QApplication

    from app.models.masters import ClientAddress
    from app.services.load_order_service import LoadOrderService

    app = QApplication.instance() or QApplication([])
    data = _master_data()
    fiscal = ClientAddress.create(
        client=data["client"],
        address_type="fiscal",
        province="Misiones",
        city="Posadas",
        address="Calle Fiscal 200",
    )
    service = LoadOrderService(current_user="fiscal_address")
    order = service.create_order(
        carrier=data["carrier"],
        driver=data["driver"],
        truck=data["truck"],
        destinations=[
            {
                "client": data["client"],
                "delivery_address": fiscal,
                "products": [{"product": data["product"], "quantity": 10}],
            }
        ],
        pallets=[],
    )

    assert order.destinations.get().delivery_address.id == fiscal.id
    assert ClientAddress.get_by_id(fiscal.id).address_type == "fiscal"

    dialog = _dialog(app, order=order)
    assert len(dialog.destinations) == 1
    assert dialog.destinations[0]["address_id"] == fiscal.id
    assert ClientAddress.get_by_id(fiscal.id).address_type == "fiscal"


def test_fiscal_and_one_delivery_preselects_delivery_and_fiscal_can_be_chosen(db):
    from PyQt5.QtWidgets import QApplication

    from app.models.masters import ClientAddress

    app = QApplication.instance() or QApplication([])
    client, fiscal = _client_with_fiscal()
    delivery = ClientAddress.create(
        client=client,
        address_type="entrega",
        province="Misiones",
        city="Obera",
        address="Calle Entrega 300",
    )
    dialog = _dialog(app)
    _client_combo, address_combo = _combos(dialog)

    _select_client(app, dialog, client)

    assert address_combo.currentData() == delivery.id
    delivery_index = address_combo.findData(delivery.id)
    assert "(Fiscal)" not in address_combo.itemText(delivery_index)
    fiscal_index = address_combo.findData(fiscal.id)
    assert fiscal_index >= 0
    assert address_combo.itemText(fiscal_index).endswith(" (Fiscal)")

    address_combo.setCurrentIndex(fiscal_index)
    app.processEvents()

    assert address_combo.currentData() == fiscal.id


def test_fiscal_and_two_deliveries_preselect_nothing(db):
    from PyQt5.QtWidgets import QApplication

    from app.models.masters import ClientAddress

    app = QApplication.instance() or QApplication([])
    client, fiscal = _client_with_fiscal()
    ClientAddress.create(
        client=client,
        address_type="entrega",
        province="Misiones",
        city="Obera",
        address="Calle Entrega 300",
    )
    ClientAddress.create(
        client=client,
        address_type="entrega",
        province="Misiones",
        city="Eldorado",
        address="Calle Entrega 400",
    )
    dialog = _dialog(app)
    _client_combo, address_combo = _combos(dialog)

    _select_client(app, dialog, client)

    assert address_combo.currentData() is None
    assert address_combo.findData(fiscal.id) >= 0


def test_inactive_fiscal_address_is_not_offered_and_warning_shows(db):
    from PyQt5.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    client, fiscal = _client_with_fiscal(active=False)
    dialog = _dialog(app)
    _client_combo, address_combo = _combos(dialog)

    _select_client(app, dialog, client)

    assert address_combo.findData(fiscal.id) == -1
    assert address_combo.currentData() is None
    assert "no tiene lugares de entrega activos" in dialog.feedback.text()


def test_typing_fiscal_street_selects_it_without_asking_for_a_new_address(db, monkeypatch):
    from PyQt5.QtWidgets import QApplication, QMessageBox, QPushButton

    from app.models.masters import ClientAddress

    app = QApplication.instance() or QApplication([])
    client, fiscal = _client_with_fiscal(address="Calle Fiscal 500")
    dialog = _dialog(app)
    _client_combo, address_combo = _combos(dialog)
    _select_client(app, dialog, client)

    address_combo.lineEdit().setText("calle fiscal 500")
    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("no se debe preguntar por un domicilio que ya existe")
        ),
    )

    dialog.findChild(QPushButton, "addLoadOrderClientButton").click()
    app.processEvents()

    assert ClientAddress.select().where(ClientAddress.client == client).count() == 1
    assert len(dialog.destinations) == 1
    assert dialog.destinations[0]["address_id"] == fiscal.id
    assert address_combo.currentData() == fiscal.id


def test_find_client_delivery_address_prefers_delivery_over_fiscal(db):
    from app.models.masters import Client, ClientAddress
    from app.ui.desktop_app import _find_client_delivery_address

    client = Client.create(name="Cliente Misma Calle", cuit="30700088002", iva_condition="RI")
    fiscal = ClientAddress.create(
        client=client,
        address_type="fiscal",
        province="Misiones",
        city="Posadas",
        address="Calle Compartida 700",
    )
    delivery = ClientAddress.create(
        client=client,
        address_type="entrega",
        province="Misiones",
        city="Posadas",
        address="Calle Compartida 700",
    )

    found = _find_client_delivery_address(client.id, "Calle Compartida 700")

    assert found is not None
    assert found.id == delivery.id
    assert found.id != fiscal.id


def test_find_client_delivery_address_propagates_operational_error(db, monkeypatch):
    from peewee import OperationalError

    from app.models.masters import ClientAddress
    from app.ui.desktop_app import _find_client_delivery_address

    def _raise(*_args, **_kwargs):
        raise OperationalError("connection lost")

    monkeypatch.setattr(ClientAddress, "select", _raise)

    with pytest.raises(OperationalError):
        _find_client_delivery_address(1, "Calle Fiscal 100")


@pytest.mark.parametrize("address_type", ["fiscal_entrega", "fiscal"])
def test_f150_generates_txt_for_remittance_with_fiscal_address_type(db, tmp_path, address_type):
    from app.services.f150_batch_service import F150BatchService
    from tests.test_issue_790_f150_dgr import _dgr, _remittance

    _dgr(db)
    remittance = _remittance()
    address = remittance.delivery_address
    address.address_type = address_type
    address.save()

    output = tmp_path / f"{address_type}.TXT"
    F150BatchService("admin").generate([remittance], output)

    assert output.exists()
    fields = output.read_bytes().decode("cp1252").splitlines()[0].split("@")
    assert fields[-9] == "ESPINOSA NEGRETE 701"
    assert fields[-4] == "CORDOBA"
