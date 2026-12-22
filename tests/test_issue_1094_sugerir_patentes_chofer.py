"""Tests para #1094: sugerir las últimas patentes usadas por el chofer."""

from __future__ import annotations

import os
from datetime import date

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from peewee import fn

from app.models.load_orders import LoadOrder
from app.models.masters import Carrier, Client, ClientAddress, Driver, Product, Truck
from app.services.transport_suggestion_service import (
    SOURCE_LAST_ORDER,
    SOURCE_NONE,
    SOURCE_ONLY_ACTIVE_TRUCK,
    SOURCE_USUAL_TRUCK,
    TransportSuggestionService,
)


def _set_combo(combo, value):
    index = combo.findData(value)
    assert index >= 0, f"Combo {combo.objectName()} no contiene {value!r}"
    combo.setCurrentIndex(index)


def _history_order(*, carrier, driver, truck, trailer_domain=None, status, on):
    from app.models.system import NumberSequence

    number = (LoadOrder.select(fn.MAX(LoadOrder.order_number)).scalar() or 0) + 1
    order = LoadOrder.create(
        order_number=number,
        date=on,
        carrier=carrier,
        driver=driver,
        truck=truck,
        trailer_domain=trailer_domain,
        status=status,
    )
    # Mantener la secuencia del servicio en sync con los números ya usados,
    # para que un create_order posterior en el mismo test no colisione.
    sequence, _created = NumberSequence.get_or_create(
        name="load_order", defaults={"current_number": 0}
    )
    if sequence.current_number < number:
        sequence.current_number = number
        sequence.save()
    return order


def _carrier_driver_trucks(*, suffix="1094"):
    carrier = Carrier.create(name=f"Transporte {suffix}")
    truck_a = Truck.create(
        domain=f"CAM{suffix}A", carrier=carrier, trailer_domain=f"SEMI{suffix}A"
    )
    truck_b = Truck.create(
        domain=f"CAM{suffix}B", carrier=carrier, trailer_domain=f"SEMI{suffix}B"
    )
    driver = Driver.create(name=f"Chofer {suffix}", carrier=carrier)
    return carrier, driver, truck_a, truck_b


def _client_product():
    client = Client.create(name="Cliente 1094", cuit="30777777771", iva_condition="RI")
    address = ClientAddress.create(
        client=client,
        address_type="entrega",
        province="Misiones",
        city="Posadas",
        address="Ruta 1094",
    )
    product = Product.create(name="Prod 1094", unit="kg")
    return client, address, product


def _service_order(*, carrier, driver, truck, client, address, product, trailer_domain=None):
    from app.services.load_order_service import LoadOrderService

    return LoadOrderService(current_user="admin1094").create_order(
        client=client,
        delivery_address=address,
        carrier=carrier,
        driver=driver,
        truck=truck,
        products=[{"product": product, "quantity": 100}],
        pallets=[],
        trailer_domain=trailer_domain,
    )


def _dialog_combos(dialog):
    return dialog.driver_combo, dialog.carrier_combo, dialog.truck_combo, dialog.trailer_combo


# ---------------------------------------------------------------------------
# Servicio: TransportSuggestionService
# ---------------------------------------------------------------------------


def test_suggests_truck_and_trailer_from_last_valid_order(db):
    carrier, driver, truck_a, truck_b = _carrier_driver_trucks()
    _history_order(
        carrier=carrier,
        driver=driver,
        truck=truck_a,
        trailer_domain="SEMI1094A",
        status=LoadOrder.STATUS_CLOSED,
        on=date(2026, 1, 1),
    )
    _history_order(
        carrier=carrier,
        driver=driver,
        truck=truck_b,
        trailer_domain="semi-1094b",
        status=LoadOrder.STATUS_ISSUED,
        on=date(2026, 2, 1),
    )

    suggestion = TransportSuggestionService().suggest_for_driver(driver)

    assert suggestion.truck is not None and suggestion.truck.id == truck_b.id
    assert suggestion.trailer_domain == "SEMI1094B"
    assert suggestion.source == SOURCE_LAST_ORDER


def test_recency_tie_same_date_wins_higher_id(db):
    carrier, driver, truck_a, truck_b = _carrier_driver_trucks()
    _history_order(
        carrier=carrier,
        driver=driver,
        truck=truck_a,
        trailer_domain="SEMI1094A",
        status=LoadOrder.STATUS_ISSUED,
        on=date(2026, 3, 1),
    )
    _history_order(
        carrier=carrier,
        driver=driver,
        truck=truck_b,
        trailer_domain="SEMI1094B",
        status=LoadOrder.STATUS_CLOSED,
        on=date(2026, 3, 1),
    )

    suggestion = TransportSuggestionService().suggest_for_driver(driver)

    assert suggestion.truck is not None and suggestion.truck.id == truck_b.id
    assert suggestion.source == SOURCE_LAST_ORDER


def test_recency_date_wins_over_higher_id(db):
    carrier, driver, truck_a, truck_b = _carrier_driver_trucks()
    _history_order(
        carrier=carrier,
        driver=driver,
        truck=truck_a,
        trailer_domain="SEMI1094A",
        status=LoadOrder.STATUS_ISSUED,
        on=date(2026, 4, 1),
    )
    # Menor fecha operativa pero mayor id: manda la fecha.
    _history_order(
        carrier=carrier,
        driver=driver,
        truck=truck_b,
        trailer_domain="SEMI1094B",
        status=LoadOrder.STATUS_ISSUED,
        on=date(2026, 3, 1),
    )

    suggestion = TransportSuggestionService().suggest_for_driver(driver)

    assert suggestion.truck is not None and suggestion.truck.id == truck_a.id


def test_annulled_pending_and_draft_orders_are_ignored(db):
    carrier, driver, truck_a, truck_b = _carrier_driver_trucks()
    _history_order(
        carrier=carrier,
        driver=driver,
        truck=truck_a,
        trailer_domain="SEMI1094A",
        status=LoadOrder.STATUS_ISSUED,
        on=date(2026, 1, 1),
    )
    for offset, status in enumerate(
        (LoadOrder.STATUS_ANNULLED, LoadOrder.STATUS_PENDING, LoadOrder.STATUS_LEGACY_DRAFT),
        start=1,
    ):
        _history_order(
            carrier=carrier,
            driver=driver,
            truck=truck_b,
            trailer_domain="SEMI1094B",
            status=status,
            on=date(2026, 1, 1 + offset),
        )

    suggestion = TransportSuggestionService().suggest_for_driver(driver)

    assert suggestion.truck is not None and suggestion.truck.id == truck_a.id
    assert suggestion.trailer_domain == "SEMI1094A"
    assert suggestion.source == SOURCE_LAST_ORDER


def test_order_from_other_carrier_is_ignored(db):
    carrier, driver, truck_a, truck_b = _carrier_driver_trucks()
    driver.usual_truck = truck_a
    driver.save()
    other_carrier = Carrier.create(name="Otro Transporte 1094")
    other_truck = Truck.create(
        domain="CAMOTRO1094", carrier=other_carrier, trailer_domain="SEMIOTRO1094"
    )
    _history_order(
        carrier=other_carrier,
        driver=driver,
        truck=other_truck,
        trailer_domain="SEMIOTRO1094",
        status=LoadOrder.STATUS_ISSUED,
        on=date(2026, 5, 1),
    )

    suggestion = TransportSuggestionService().suggest_for_driver(driver)

    # No usa el historial de otro transportista: cae al camión habitual.
    assert suggestion.truck is not None and suggestion.truck.id == truck_a.id
    assert suggestion.trailer_domain == "SEMI1094A"
    assert suggestion.source == SOURCE_USUAL_TRUCK


def test_inactive_historical_truck_falls_back_to_usual_truck(db):
    carrier, driver, _truck_a, truck_b = _carrier_driver_trucks()
    usual = Truck.create(
        domain="CAMUSUAL1094", carrier=carrier, trailer_domain="SEMIUSUAL1094"
    )
    driver.usual_truck = usual
    driver.save()
    _history_order(
        carrier=carrier,
        driver=driver,
        truck=truck_b,
        trailer_domain="SEMI1094B",
        status=LoadOrder.STATUS_ISSUED,
        on=date(2026, 2, 1),
    )
    truck_b.active = False
    truck_b.save()

    suggestion = TransportSuggestionService().suggest_for_driver(driver)

    assert suggestion.truck is not None and suggestion.truck.id == usual.id
    assert suggestion.trailer_domain == "SEMIUSUAL1094"
    assert suggestion.source == SOURCE_USUAL_TRUCK


def test_historical_truck_now_of_other_carrier_falls_back_to_only_active(db):
    carrier, driver, truck_a, _truck_b = _carrier_driver_trucks()
    _truck_b.active = False
    _truck_b.save()
    other_carrier = Carrier.create(name="Otro Carrier 1094")
    foreign_truck = Truck.create(
        domain="CAMFOR1094", carrier=other_carrier, trailer_domain="SEMI1094B"
    )
    # La orden quedó con el transportista actual, pero el camión ya no es suyo.
    _history_order(
        carrier=carrier,
        driver=driver,
        truck=foreign_truck,
        trailer_domain="SEMI1094B",
        status=LoadOrder.STATUS_ISSUED,
        on=date(2026, 2, 1),
    )

    suggestion = TransportSuggestionService().suggest_for_driver(driver)

    assert suggestion.truck is not None and suggestion.truck.id == truck_a.id
    assert suggestion.trailer_domain == "SEMI1094A"
    assert suggestion.source == SOURCE_ONLY_ACTIVE_TRUCK


def test_invalid_historical_truck_without_valid_fallback_returns_none(db):
    carrier, driver, truck_a, truck_b = _carrier_driver_trucks()
    _history_order(
        carrier=carrier,
        driver=driver,
        truck=truck_b,
        trailer_domain="SEMI1094B",
        status=LoadOrder.STATUS_CLOSED,
        on=date(2026, 2, 1),
    )
    truck_b.active = False
    truck_b.save()

    suggestion = TransportSuggestionService().suggest_for_driver(driver)

    # Hay dos camiones en el maestro pero solo uno activo queda tras la baja
    # del histórico... se agrega otro activo para que no haya único.
    truck_c = Truck.create(domain="CAMEXTRA1094", carrier=carrier)
    suggestion = TransportSuggestionService().suggest_for_driver(driver)
    assert suggestion.truck is None
    assert suggestion.trailer_domain is None
    assert suggestion.source == SOURCE_NONE
    assert truck_a.active and truck_c.active


def test_historical_trailer_no_longer_valid_returns_truck_with_none(db):
    carrier, driver, truck_a, _truck_b = _carrier_driver_trucks()
    _history_order(
        carrier=carrier,
        driver=driver,
        truck=truck_a,
        trailer_domain="SEMIOLD99",
        status=LoadOrder.STATUS_ISSUED,
        on=date(2026, 2, 1),
    )

    suggestion = TransportSuggestionService().suggest_for_driver(driver)

    assert suggestion.truck is not None and suggestion.truck.id == truck_a.id
    assert suggestion.trailer_domain is None
    assert suggestion.source == SOURCE_LAST_ORDER


def test_history_without_trailer_does_not_invent_trailer(db):
    carrier, driver, truck_a, truck_b = _carrier_driver_trucks()
    _history_order(
        carrier=carrier,
        driver=driver,
        truck=truck_b,
        trailer_domain="SEMI1094B",
        status=LoadOrder.STATUS_ISSUED,
        on=date(2026, 1, 1),
    )
    _history_order(
        carrier=carrier,
        driver=driver,
        truck=truck_a,
        trailer_domain=None,
        status=LoadOrder.STATUS_ISSUED,
        on=date(2026, 2, 1),
    )

    suggestion = TransportSuggestionService().suggest_for_driver(driver)

    # Ni el trailer del maestro del camión ni el de la orden anterior.
    assert suggestion.truck is not None and suggestion.truck.id == truck_a.id
    assert suggestion.trailer_domain is None
    assert suggestion.source == SOURCE_LAST_ORDER


def test_no_history_valid_usual_truck(db):
    carrier, driver, truck_a, _truck_b = _carrier_driver_trucks()
    driver.usual_truck = truck_a
    driver.save()

    suggestion = TransportSuggestionService().suggest_for_driver(driver)

    assert suggestion.truck is not None and suggestion.truck.id == truck_a.id
    assert suggestion.trailer_domain == "SEMI1094A"
    assert suggestion.source == SOURCE_USUAL_TRUCK


def test_no_history_inactive_usual_truck_is_ignored_then_only_active(db):
    carrier, driver, truck_a, truck_b = _carrier_driver_trucks()
    driver.usual_truck = truck_b
    driver.save()
    truck_b.active = False
    truck_b.save()

    suggestion = TransportSuggestionService().suggest_for_driver(driver)

    assert suggestion.truck is not None and suggestion.truck.id == truck_a.id
    assert suggestion.source == SOURCE_ONLY_ACTIVE_TRUCK


def test_no_history_foreign_usual_truck_ignored_and_several_active_returns_none(db):
    carrier, driver, _truck_a, _truck_b = _carrier_driver_trucks()
    other_carrier = Carrier.create(name="Carrier Ajeno 1094")
    foreign = Truck.create(
        domain="CAMAJENO1094", carrier=other_carrier, trailer_domain="SEMIAJENO1094"
    )
    driver.usual_truck = foreign
    driver.save()

    suggestion = TransportSuggestionService().suggest_for_driver(driver)

    assert suggestion.truck is None
    assert suggestion.trailer_domain is None
    assert suggestion.source == SOURCE_NONE


def test_no_history_several_active_without_usual_returns_none(db):
    _carrier, driver, _truck_a, _truck_b = _carrier_driver_trucks()

    suggestion = TransportSuggestionService().suggest_for_driver(driver)

    assert suggestion.truck is None
    assert suggestion.trailer_domain is None
    assert suggestion.source == SOURCE_NONE


def test_driver_without_carrier_inactive_carrier_or_inactive_driver(db):
    service = TransportSuggestionService()
    inactive_carrier = Carrier.create(name="Transportista Inactivo 1094", active=False)
    active_carrier = Carrier.create(name="Transportista Activo 1094")
    Truck.create(domain="CAMACT1094", carrier=active_carrier, trailer_domain="SEMIAC1094")
    driver_no_carrier = Driver.create(name="Sin Transportista 1094")
    driver_inactive_carrier = Driver.create(
        name="Chofer Carrier Inactivo 1094", carrier=inactive_carrier
    )
    driver_inactive = Driver.create(
        name="Chofer Inactivo 1094", carrier=active_carrier, active=False
    )

    for driver in (None, driver_no_carrier, driver_inactive_carrier, driver_inactive):
        suggestion = service.suggest_for_driver(driver)
        assert suggestion.truck is None
        assert suggestion.trailer_domain is None
        assert suggestion.source == SOURCE_NONE


# ---------------------------------------------------------------------------
# UI: LoadOrderEntryDialog
# ---------------------------------------------------------------------------


def test_new_order_autocompletes_from_last_valid_order(db):
    from PyQt5.QtWidgets import QApplication

    from app.services.load_order_service import LoadOrderService
    from app.ui.desktop_app import LoadOrderEntryDialog

    app = QApplication.instance() or QApplication([])
    carrier, driver, _truck_a, truck_b = _carrier_driver_trucks()
    _history_order(
        carrier=carrier,
        driver=driver,
        truck=truck_b,
        trailer_domain="SEMI1094B",
        status=LoadOrder.STATUS_CLOSED,
        on=date(2026, 2, 1),
    )

    dialog = LoadOrderEntryDialog(LoadOrderService(current_user="ui1094"), "ui1094")
    app.processEvents()
    _driver_combo, carrier_combo, truck_combo, trailer_combo = _dialog_combos(dialog)
    _set_combo(dialog.driver_combo, driver.id)
    app.processEvents()

    assert carrier_combo.currentData() == carrier.id
    assert truck_combo.currentData() == truck_b.id
    assert trailer_combo.currentData() == "SEMI1094B"


def test_new_order_annulled_newer_still_suggests_last_valid(db):
    from PyQt5.QtWidgets import QApplication

    from app.services.load_order_service import LoadOrderService
    from app.ui.desktop_app import LoadOrderEntryDialog

    app = QApplication.instance() or QApplication([])
    carrier, driver, truck_a, truck_b = _carrier_driver_trucks()
    _history_order(
        carrier=carrier,
        driver=driver,
        truck=truck_a,
        trailer_domain="SEMI1094A",
        status=LoadOrder.STATUS_ISSUED,
        on=date(2026, 1, 1),
    )
    _history_order(
        carrier=carrier,
        driver=driver,
        truck=truck_b,
        trailer_domain="SEMI1094B",
        status=LoadOrder.STATUS_ANNULLED,
        on=date(2026, 2, 1),
    )

    dialog = LoadOrderEntryDialog(LoadOrderService(current_user="ui1094b"), "ui1094b")
    app.processEvents()
    _set_combo(dialog.driver_combo, driver.id)
    app.processEvents()

    assert dialog.truck_combo.currentData() == truck_a.id
    assert dialog.trailer_combo.currentData() == "SEMI1094A"


def test_new_order_inactive_historical_truck_uses_usual_fallback(db):
    from PyQt5.QtWidgets import QApplication

    from app.services.load_order_service import LoadOrderService
    from app.ui.desktop_app import LoadOrderEntryDialog

    app = QApplication.instance() or QApplication([])
    carrier, driver, _truck_a, truck_b = _carrier_driver_trucks()
    usual = Truck.create(
        domain="CAMUSU1094", carrier=carrier, trailer_domain="SEMIUSU1094"
    )
    driver.usual_truck = usual
    driver.save()
    _history_order(
        carrier=carrier,
        driver=driver,
        truck=truck_b,
        trailer_domain="SEMI1094B",
        status=LoadOrder.STATUS_CLOSED,
        on=date(2026, 2, 1),
    )
    truck_b.active = False
    truck_b.save()

    dialog = LoadOrderEntryDialog(LoadOrderService(current_user="ui1094c"), "ui1094c")
    app.processEvents()
    _set_combo(dialog.driver_combo, driver.id)
    app.processEvents()

    assert dialog.truck_combo.currentData() == usual.id
    assert dialog.trailer_combo.currentData() == "SEMIUSU1094"


def test_new_order_historical_trailer_invalid_leaves_trailer_empty(db):
    from PyQt5.QtWidgets import QApplication

    from app.services.load_order_service import LoadOrderService
    from app.ui.desktop_app import LoadOrderEntryDialog

    app = QApplication.instance() or QApplication([])
    carrier, driver, truck_a, _truck_b = _carrier_driver_trucks()
    _history_order(
        carrier=carrier,
        driver=driver,
        truck=truck_a,
        trailer_domain="SEMIOLD99",
        status=LoadOrder.STATUS_CLOSED,
        on=date(2026, 2, 1),
    )

    dialog = LoadOrderEntryDialog(LoadOrderService(current_user="ui1094d"), "ui1094d")
    app.processEvents()
    _set_combo(dialog.driver_combo, driver.id)
    app.processEvents()

    assert dialog.truck_combo.currentData() == truck_a.id
    assert dialog.trailer_combo.currentData() in (None, "")


def test_new_order_without_active_trucks_keeps_existing_warning(db):
    from PyQt5.QtWidgets import QApplication

    from app.services.load_order_service import LoadOrderService
    from app.ui.desktop_app import LoadOrderEntryDialog

    app = QApplication.instance() or QApplication([])
    carrier = Carrier.create(name="Sin camiones 1094")
    driver = Driver.create(name="Chofer sin camiones 1094", carrier=carrier)
    inactive = Truck.create(domain="CAMINACT1094", carrier=carrier, active=False)

    dialog = LoadOrderEntryDialog(LoadOrderService(current_user="ui1094e"), "ui1094e")
    app.processEvents()
    _set_combo(dialog.driver_combo, driver.id)
    app.processEvents()

    assert dialog.truck_combo.currentData() is None
    assert dialog.trailer_combo.currentData() in (None, "")
    assert dialog.feedback.message == "No hay camiones activos para el transportista seleccionado."
    assert inactive.active is False


def test_manual_truck_trailer_change_persists_and_driver_change_recalculates(db):
    from PyQt5.QtWidgets import QApplication

    from app.services.load_order_service import LoadOrderService
    from app.ui.desktop_app import LoadOrderEntryDialog

    app = QApplication.instance() or QApplication([])
    carrier, driver, truck_a, truck_b = _carrier_driver_trucks(suffix="1094")
    _history_order(
        carrier=carrier,
        driver=driver,
        truck=truck_b,
        trailer_domain="SEMI1094B",
        status=LoadOrder.STATUS_CLOSED,
        on=date(2026, 2, 1),
    )
    carrier_two = Carrier.create(name="Transporte Dos 1094")
    truck_c = Truck.create(
        domain="CAM1094C", carrier=carrier_two, trailer_domain="SEMI1094C"
    )
    truck_d = Truck.create(
        domain="CAM1094D", carrier=carrier_two, trailer_domain="SEMI1094D"
    )
    driver_two = Driver.create(name="Chofer Dos 1094", carrier=carrier_two)
    _history_order(
        carrier=carrier_two,
        driver=driver_two,
        truck=truck_d,
        trailer_domain="SEMI1094D",
        status=LoadOrder.STATUS_CLOSED,
        on=date(2026, 2, 1),
    )
    client, address, product = _client_product()

    dialog = LoadOrderEntryDialog(LoadOrderService(current_user="ui1094f"), "ui1094f")
    app.processEvents()
    _set_combo(dialog.driver_combo, driver.id)
    app.processEvents()
    assert dialog.truck_combo.currentData() == truck_b.id
    assert dialog.trailer_combo.currentData() == "SEMI1094B"

    # Cambio deliberado de chofer: se recalcula y no queda nada del anterior.
    _set_combo(dialog.driver_combo, driver_two.id)
    app.processEvents()
    assert dialog.carrier_combo.currentData() == carrier_two.id
    assert dialog.truck_combo.currentData() == truck_d.id
    assert dialog.trailer_combo.currentData() == "SEMI1094D"

    # Vuelve al primer chofer y modifica a mano camión y semi antes de guardar.
    _set_combo(dialog.driver_combo, driver.id)
    app.processEvents()
    _set_combo(dialog.truck_combo, truck_a.id)
    _set_combo(dialog.trailer_combo, "SEMI1094A")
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
                    "quantity": 10,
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
    dialog._save()

    assert dialog.created_order is not None
    persisted = LoadOrder.get_by_id(dialog.created_order.id)
    assert persisted.truck_id == truck_a.id
    assert persisted.trailer_domain == "SEMI1094A"
    assert truck_c.id != truck_a.id  # el camión del otro transportista no se mezcló


def test_edit_saved_order_preserves_saved_patentes_and_only_recalculates_on_driver_change(db):
    from PyQt5.QtWidgets import QApplication

    from app.services.load_order_service import LoadOrderService
    from app.ui.desktop_app import LoadOrderEntryDialog

    app = QApplication.instance() or QApplication([])
    carrier, driver, truck_a, truck_b = _carrier_driver_trucks(suffix="1094")
    client, address, product = _client_product()
    saved_order = _service_order(
        carrier=carrier,
        driver=driver,
        truck=truck_a,
        client=client,
        address=address,
        product=product,
        trailer_domain="SEMI1094A",
    )
    # Historial válido más reciente con otra combinación: al editar la orden
    # guardada no debe recalcularse.
    _history_order(
        carrier=carrier,
        driver=driver,
        truck=truck_b,
        trailer_domain="SEMI1094B",
        status=LoadOrder.STATUS_CLOSED,
        on=date(2026, 6, 1),
    )
    carrier_two = Carrier.create(name="Transporte Dos Edit 1094")
    truck_d = Truck.create(
        domain="CAMEDITD", carrier=carrier_two, trailer_domain="SEMIEDITD"
    )
    truck_e = Truck.create(
        domain="CAMEDITE", carrier=carrier_two, trailer_domain="SEMIEDITE"
    )
    driver_two = Driver.create(name="Chofer Dos Edit 1094", carrier=carrier_two)
    _history_order(
        carrier=carrier_two,
        driver=driver_two,
        truck=truck_e,
        trailer_domain="SEMIEDITE",
        status=LoadOrder.STATUS_CLOSED,
        on=date(2026, 6, 1),
    )

    service = LoadOrderService(current_user="ui1094g")
    dialog = LoadOrderEntryDialog(service, "ui1094g", order=saved_order)
    app.processEvents()
    assert dialog.truck_combo.currentData() == truck_a.id
    assert dialog.trailer_combo.currentData() == "SEMI1094A"

    dialog.observations_input.setText("solo cambian observaciones")
    dialog._save()
    app.processEvents()

    persisted = LoadOrder.get_by_id(saved_order.id)
    assert persisted.truck_id == truck_a.id
    assert persisted.trailer_domain == "SEMI1094A"
    assert persisted.observations == "solo cambian observaciones"

    # Si cambia deliberadamente el chofer, ahí sí se recalcula la sugerencia.
    edit_again = LoadOrderEntryDialog(service, "ui1094g", order=persisted)
    app.processEvents()
    assert edit_again.truck_combo.currentData() == truck_a.id
    _set_combo(edit_again.driver_combo, driver_two.id)
    app.processEvents()
    assert edit_again.carrier_combo.currentData() == carrier_two.id
    assert edit_again.truck_combo.currentData() == truck_e.id
    assert edit_again.trailer_combo.currentData() == "SEMIEDITE"
    assert truck_d.id != truck_e.id


def test_edit_saved_order_without_trailer_keeps_trailer_empty_with_single_option(db):
    from PyQt5.QtWidgets import QApplication

    from app.services.load_order_service import LoadOrderService
    from app.ui.desktop_app import LoadOrderEntryDialog

    app = QApplication.instance() or QApplication([])
    carrier = Carrier.create(name="Un solo semi 1094")
    saved_truck = Truck.create(domain="CAMSINSEMI1094", carrier=carrier)
    Truck.create(
        domain="CAMCONSEMI1094", carrier=carrier, trailer_domain="SEMIUNICO1094"
    )
    driver = Driver.create(name="Chofer un solo semi 1094", carrier=carrier)
    client, address, product = _client_product()
    saved_order = _service_order(
        carrier=carrier,
        driver=driver,
        truck=saved_truck,
        client=client,
        address=address,
        product=product,
        trailer_domain=None,
    )
    assert LoadOrder.get_by_id(saved_order.id).trailer_domain is None

    dialog = LoadOrderEntryDialog(
        LoadOrderService(current_user="ui1094h"), "ui1094h", order=saved_order
    )
    app.processEvents()

    assert dialog.truck_combo.currentData() == saved_truck.id
    assert dialog.trailer_combo.currentData() in (None, "")


def test_edit_saved_order_with_trailer_no_longer_available_stays_empty(db):
    from PyQt5.QtWidgets import QApplication

    from app.services.load_order_service import LoadOrderService
    from app.ui.desktop_app import LoadOrderEntryDialog

    app = QApplication.instance() or QApplication([])
    carrier = Carrier.create(name="Semi vencido 1094")
    truck = Truck.create(
        domain="CAMVENC1094", carrier=carrier, trailer_domain="SEMIVENC1094"
    )
    driver = Driver.create(name="Chofer semi vencido 1094", carrier=carrier)
    client, address, product = _client_product()
    saved_order = _service_order(
        carrier=carrier,
        driver=driver,
        truck=truck,
        client=client,
        address=address,
        product=product,
        trailer_domain="SEMIVENC1094",
    )
    # El semi guardado deja de ser opción vigente del transportista.
    truck.trailer_domain = "SEMIOTRO1094X"
    truck.save()

    dialog = LoadOrderEntryDialog(
        LoadOrderService(current_user="ui1094i"), "ui1094i", order=saved_order
    )
    app.processEvents()

    assert dialog.truck_combo.currentData() == truck.id
    assert dialog.trailer_combo.currentData() in (None, "")
