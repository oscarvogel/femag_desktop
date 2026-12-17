import pytest
from conftest import _crear_usuario, _master_data, _multi_client_data, _valid_order_payload


def test_load_order_rejects_billable_service_as_product(db):
    from app.models.masters import Product
    from app.services.load_order_service import LoadOrderService

    data = _master_data()
    service = Product.create(name="FLETE", unit="servicio", product_kind="servicio")
    payload = _valid_order_payload(data)
    payload["products"] = [{"product": service, "quantity": 1}]

    with pytest.raises(ValueError, match="no está habilitado para órdenes de carga"):
        LoadOrderService(current_user="admin").create_order(**payload)

def test_create_load_order_with_products_pallets_blocks_driver_and_audits(db):
    from app.models.audit import AuditLog
    from app.models.load_orders import LoadOrder, LoadOrderPallet, LoadOrderProduct
    from app.services.load_order_service import LoadOrderService

    data = _master_data()
    order = LoadOrderService(current_user="admin").create_order(
        client=data["client"],
        delivery_address=data["address"],
        carrier=data["carrier"],
        driver=data["driver"],
        truck=data["truck"],
        products=[
            {"product": data["product"], "quantity": 1000, "observations": "Bolsas nuevas"},
            {"product": data["other_product"], "quantity": 25, "unit": "bolsa"},
        ],
        pallets=[
            {
                "pallet_type": data["pallet"],
                "measure": "1x1",
                "weight": 12.5,
                "quantity": 10,
                "observations": "Buenos",
            }
        ],
        observations="Carga urgente",
    )

    refreshed_driver = type(data["driver"]).get_by_id(data["driver"].id)

    assert order.order_number == 1
    assert order.status == LoadOrder.STATUS_PENDING
    assert order.created_by == "admin"
    assert refreshed_driver.available is False
    assert LoadOrder.select().count() == 1
    assert LoadOrderProduct.select().where(LoadOrderProduct.order == order).count() == 2
    pallets = list(
        LoadOrderPallet.select()
        .where(LoadOrderPallet.order == order)
        .order_by(LoadOrderPallet.sequence)
    )
    assert len(pallets) == 10
    assert [pallet.sequence for pallet in pallets] == list(range(1, 11))
    assert {pallet.quantity for pallet in pallets} == {1}
    assert AuditLog.select().where(AuditLog.module == "Ordenes de carga").count() >= 2

def test_create_load_order_with_one_client_and_multiple_products_in_destination(db):
    from app.models.load_orders import LoadOrderDestination, LoadOrderProduct
    from app.services.load_order_service import LoadOrderService

    data = _master_data()

    order = LoadOrderService(current_user="admin").create_order(
        carrier=data["carrier"],
        driver=data["driver"],
        truck=data["truck"],
        destinations=[
            {
                "client": data["client"],
                "delivery_address": data["address"],
                "products": [
                    {"product": data["product"], "quantity": 1000},
                    {"product": data["other_product"], "quantity": 25, "unit": "bolsa"},
                ],
            }
        ],
        pallets=[],
    )

    destination = LoadOrderDestination.get(LoadOrderDestination.order == order)
    products = list(LoadOrderProduct.select().where(LoadOrderProduct.destination == destination))

    assert order.client is None
    assert order.delivery_address is None
    assert destination.client == data["client"]
    assert destination.delivery_address == data["address"]
    assert [item.product.name for item in products] == ["Fecula de mandioca", "Almidon"]

def test_create_load_order_with_multiple_clients_destinations_and_products(db):
    from app.models.load_orders import LoadOrderDestination, LoadOrderProduct
    from app.services.load_order_service import LoadOrderService

    data = _multi_client_data()

    order = LoadOrderService(current_user="admin").create_order(
        carrier=data["carrier"],
        driver=data["driver"],
        truck=data["truck"],
        destinations=[
            {
                "client": data["client"],
                "delivery_address": data["address"],
                "products": [{"product": data["product"], "quantity": 1000}],
            },
            {
                "client": data["other_client"],
                "delivery_address": data["other_address"],
                "products": [
                    {"product": data["other_product"], "quantity": 40},
                    {"product": data["third_product"], "quantity": 6},
                ],
            },
        ],
        pallets=[],
    )

    destinations = list(LoadOrderDestination.select().where(LoadOrderDestination.order == order))

    assert [destination.client.name for destination in destinations] == ["Cliente FEMAG", "Cliente Sur"]
    assert [destination.delivery_address.city for destination in destinations] == ["Posadas", "Obera"]
    assert LoadOrderProduct.select().where(LoadOrderProduct.order == order).count() == 3

def test_create_load_order_allows_same_client_with_multiple_delivery_places(db):
    from app.models.load_orders import LoadOrderDestination
    from app.services.load_order_service import LoadOrderService

    data = _multi_client_data()

    order = LoadOrderService(current_user="admin").create_order(
        carrier=data["carrier"],
        driver=data["driver"],
        truck=data["truck"],
        destinations=[
            {
                "client": data["client"],
                "delivery_address": data["address"],
                "products": [{"product": data["product"], "quantity": 1000}],
            },
            {
                "client": data["client"],
                "delivery_address": data["other_destination"],
                "products": [{"product": data["other_product"], "quantity": 40}],
            },
        ],
        pallets=[],
    )

    cities = [
        destination.delivery_address.city
        for destination in LoadOrderDestination.select().where(LoadOrderDestination.order == order)
    ]

    assert cities == ["Posadas", "Eldorado"]

def test_create_load_order_rejects_destination_without_products(db):
    from app.services.load_order_service import LoadOrderService

    data = _master_data()

    with pytest.raises(ValueError, match="cliente.*producto"):
        LoadOrderService(current_user="admin").create_order(
            carrier=data["carrier"],
            driver=data["driver"],
            truck=data["truck"],
            destinations=[
                {
                    "client": data["client"],
                    "delivery_address": data["address"],
                    "products": [],
                }
            ],
            pallets=[],
        )

@pytest.mark.parametrize(
    ("field", "message"),
    [
        ("client", "cliente"),
        ("delivery_address", "lugar de entrega"),
        ("carrier", "transportista"),
        ("truck", "camion"),
        ("driver", "chofer"),
    ],
)
def test_create_load_order_requires_header_entities(db, field, message):
    from app.services.load_order_service import LoadOrderService

    data = _master_data()
    payload = _valid_order_payload(data)
    payload[field] = None

    with pytest.raises(ValueError, match=message):
        LoadOrderService(current_user="admin").create_order(**payload)

def test_create_load_order_requires_products(db):
    from app.services.load_order_service import LoadOrderService

    data = _master_data()
    payload = _valid_order_payload(data)
    payload["products"] = []

    with pytest.raises(ValueError, match="producto"):
        LoadOrderService(current_user="admin").create_order(**payload)


def test_create_load_order_rejects_duplicate_client_delivery_destination(db):
    from app.services.load_order_service import LoadOrderService

    data = _master_data()
    payload = _valid_order_payload(data)
    payload["destinations"] = [
        {
            "client": data["client"],
            "delivery_address": data["address"],
            "products": [{"product": data["product"], "quantity": 150}],
        },
        {
            "client": data["client"],
            "delivery_address": data["address"],
            "products": [{"product": data["other_product"], "quantity": 250}],
        },
    ]

    with pytest.raises(ValueError, match="cliente y lugar de entrega.*ya estan cargados"):
        LoadOrderService(current_user="admin").create_order(**payload)


def test_create_load_order_rejects_duplicate_product_for_same_destination(db):
    from app.services.load_order_service import LoadOrderService

    data = _master_data()
    payload = _valid_order_payload(data)
    payload["destinations"] = [
        {
            "client": data["client"],
            "delivery_address": data["address"],
            "products": [
                {"product": data["product"], "quantity": 150},
                {"product": data["product"], "quantity": 250},
            ],
        }
    ]

    with pytest.raises(ValueError, match="articulo Fecula de mandioca.*ya esta cargado"):
        LoadOrderService(current_user="admin").create_order(**payload)


def test_create_load_order_allows_same_product_for_different_destinations(db):
    from app.services.load_order_service import LoadOrderService

    data = _multi_client_data()
    payload = _valid_order_payload(data)
    payload["destinations"] = [
        {
            "client": data["client"],
            "delivery_address": data["address"],
            "products": [{"product": data["product"], "quantity": 150}],
        },
        {
            "client": data["client"],
            "delivery_address": data["other_destination"],
            "products": [{"product": data["product"], "quantity": 250}],
        },
    ]

    order = LoadOrderService(current_user="admin").create_order(**payload)

    assert order.destinations.count() == 2
    assert order.products.count() == 2


def test_persisted_duplicate_product_is_detected_before_pallet_composition(db):
    from app.models.load_orders import LoadOrderProduct
    from app.services.load_order_service import LoadOrderService

    data = _master_data()
    service = LoadOrderService(current_user="admin")
    order = service.create_order(**_valid_order_payload(data))
    destination = order.destinations.get()
    LoadOrderProduct.create(
        order=order,
        destination=destination,
        product=data["product"],
        quantity=250,
        unit=data["product"].unit,
    )

    with pytest.raises(ValueError, match="articulo Fecula de mandioca.*ya esta cargado"):
        service.validate_merchandise_uniqueness(order)

def test_create_load_order_rejects_address_from_another_client(db):
    from app.models.masters import Client, ClientAddress
    from app.services.load_order_service import LoadOrderService

    data = _master_data()
    other_client = Client.create(name="Otro cliente", cuit="30999999999", iva_condition="RI")
    other_address = ClientAddress.create(
        client=other_client,
        address_type="entrega",
        province="Misiones",
        city="Obera",
        address="Ruta 14",
    )
    payload = _valid_order_payload(data)
    payload["delivery_address"] = other_address

    with pytest.raises(ValueError, match="cliente"):
        LoadOrderService(current_user="admin").create_order(**payload)

def test_create_load_order_rejects_truck_from_another_carrier(db):
    from app.models.masters import Carrier, Truck
    from app.services.load_order_service import LoadOrderService

    data = _master_data()
    other_carrier = Carrier.create(name="Transporte Sur")
    other_truck = Truck.create(domain="ZZ999ZZ", carrier=other_carrier)
    payload = _valid_order_payload(data)
    payload["truck"] = other_truck

    with pytest.raises(ValueError, match="camion.*transportista"):
        LoadOrderService(current_user="admin").create_order(**payload)

def test_create_load_order_rejects_driver_from_another_carrier(db):
    from app.models.masters import Carrier, Driver
    from app.services.load_order_service import LoadOrderService

    data = _master_data()
    other_carrier = Carrier.create(name="Transporte Sur")
    other_driver = Driver.create(name="Pedro Gomez", carrier=other_carrier)
    payload = _valid_order_payload(data)
    payload["driver"] = other_driver

    with pytest.raises(ValueError, match="chofer.*transportista"):
        LoadOrderService(current_user="admin").create_order(**payload)

@pytest.mark.parametrize(
    ("field", "message"),
    [
        ("client", "cliente.*inactivo"),
        ("address", "lugar de entrega.*inactivo"),
        ("carrier", "transportista.*inactivo"),
        ("driver", "chofer.*inactivo"),
        ("truck", "camion.*inactivo"),
    ],
)
def test_create_load_order_rejects_inactive_master_data(db, field, message):
    from app.services.load_order_service import LoadOrderService

    data = _master_data()
    payload = _valid_order_payload(data)
    data[field].active = False
    data[field].save()

    with pytest.raises(ValueError, match=message):
        LoadOrderService(current_user="admin").create_order(**payload)

def test_create_load_order_rejects_inactive_product(db):
    from app.services.load_order_service import LoadOrderService

    data = _master_data()
    payload = _valid_order_payload(data)
    data["product"].active = False
    data["product"].save()

    with pytest.raises(ValueError, match="producto.*inactivo"):
        LoadOrderService(current_user="admin").create_order(**payload)

def test_create_load_order_rejects_invalid_order_date(db):
    from app.services.load_order_service import LoadOrderService

    data = _master_data()
    payload = _valid_order_payload(data)
    payload["order_date"] = "2026-06-28"

    with pytest.raises(ValueError, match="fecha"):
        LoadOrderService(current_user="admin").create_order(**payload)

def test_update_pending_order_rejects_invalid_order_date(db):
    from app.services.load_order_service import LoadOrderService

    data = _master_data()
    service = LoadOrderService(current_user="admin")
    order = service.create_order(**_valid_order_payload(data))

    with pytest.raises(ValueError, match="fecha"):
        service.update_order(order, date="2026-06-28")

def test_update_pending_order_rejects_inactive_delivery_address(db):
    from app.services.load_order_service import LoadOrderService

    data = _master_data()
    service = LoadOrderService(current_user="admin")
    order = service.create_order(**_valid_order_payload(data))

    data["address"].active = False
    data["address"].save()

    with pytest.raises(ValueError, match="lugar de entrega.*inactivo"):
        service.update_order(
            order,
            destinations=[
                {
                    "client": data["client"],
                    "delivery_address": data["address"],
                    "products": [{"product": data["product"], "quantity": 50}],
                }
            ],
        )

@pytest.mark.parametrize(
    "products",
    [
        [{"product": None, "quantity": 100}],
        [{"product": "inexistente", "quantity": 100}],
        [{"quantity": 100}],
    ],
)
def test_create_load_order_rejects_invalid_product_reference(db, products):
    from app.services.load_order_service import LoadOrderService

    data = _master_data()
    payload = _valid_order_payload(data)
    payload["products"] = products

    with pytest.raises(ValueError, match="producto"):
        LoadOrderService(current_user="admin").create_order(**payload)

@pytest.mark.parametrize("quantity", [0, -1])
def test_create_load_order_rejects_invalid_product_quantity(db, quantity):
    from app.services.load_order_service import LoadOrderService

    data = _master_data()
    payload = _valid_order_payload(data)
    payload["products"] = [{"product": data["product"], "quantity": quantity}]

    with pytest.raises(ValueError, match="cantidad"):
        LoadOrderService(current_user="admin").create_order(**payload)

@pytest.mark.parametrize("quantity", [0, -1])
def test_create_load_order_rejects_invalid_pallet_quantity(db, quantity):
    from app.services.load_order_service import LoadOrderService

    data = _master_data()
    payload = _valid_order_payload(data)
    payload["pallets"] = [{"pallet_type": data["pallet"], "quantity": quantity}]

    with pytest.raises(ValueError, match="pallet"):
        LoadOrderService(current_user="admin").create_order(**payload)

def test_list_orders_returns_created_orders_newest_first(db):
    from datetime import date

    from app.services.load_order_closure_service import LoadOrderClosureService
    from app.services.load_order_service import LoadOrderService

    data = _master_data()
    service = LoadOrderService(current_user="admin")
    first = service.create_order(**_valid_order_payload(data), order_date=date(2026, 6, 20))
    service.change_status(first, first.STATUS_ISSUED)
    LoadOrderClosureService(current_user="admin").close_order(
        first, no_payment_reason="Queda en cuenta corriente"
    )
    second = service.create_order(**_valid_order_payload(data), order_date=date(2026, 6, 21))

    assert service.list_orders() == [second, first]
    assert service.list_orders(status=first.STATUS_CLOSED) == [first]
    assert service.list_orders(client=data["client"]) == [second, first]

def test_list_orders_page_uses_50_rows_and_searches_full_database(db):
    from datetime import date

    from app.models.load_orders import LoadOrder, LoadOrderDestination
    from app.models.masters import Client, ClientAddress
    from app.services.load_order_service import LoadOrderService

    data = _master_data()
    old_client = Client.create(
        name="Cliente Historico Buscable",
        cuit="30700000999",
        iva_condition="RI",
    )
    old_address = ClientAddress.create(
        client=old_client,
        address_type="entrega",
        province="Misiones",
        city="Eldorado",
        address="Ruta historica 999",
    )

    created = []
    for number in range(1, 56):
        created.append(
            LoadOrder.create(
                order_number=number,
                date=date(2026, 1, 1),
                carrier=data["carrier"],
                driver=data["driver"],
                truck=data["truck"],
                status=LoadOrder.STATUS_CLOSED,
                created_by="paging_test",
                updated_by="paging_test",
            )
        )

    LoadOrderDestination.create(
        order=created[0],
        client=old_client,
        delivery_address=old_address,
        sequence=1,
    )

    service = LoadOrderService(current_user="paging_test")
    first_page, total = service.list_orders_page(page=1, page_size=50)
    second_page, total_second = service.list_orders_page(page=2, page_size=50)

    assert total == 55
    assert total_second == 55
    assert len(first_page) == 50
    assert len(second_page) == 5
    assert first_page[0].order_number == 55
    assert second_page[-1].order_number == 1

    matches, match_total = service.list_orders_page(
        page=1,
        page_size=50,
        search="Historico Buscable",
    )
    assert match_total == 1
    assert [row.order_number for row in matches] == [1]


def test_load_order_page_search_reaches_orders_outside_first_page(db):
    """Regresión #987: la búsqueda debe resolver en SQL antes de paginar."""
    from datetime import date, timedelta

    from app.models.load_orders import (
        LoadOrder,
        LoadOrderDestination,
        LoadOrderProduct,
    )
    from app.models.masters import Client, ClientAddress, Driver, Product
    from app.services.load_order_service import LoadOrderService

    data = _master_data()
    target_driver = Driver.create(
        name="PIEDAD JONATAN OMAR",
        carrier=data["carrier"],
        document="135",
    )
    historic_client = Client.create(
        name="Cliente Historico Buscable",
        cuit="30700000999",
        iva_condition="RI",
    )
    historic_address = ClientAddress.create(
        client=historic_client,
        address_type="entrega",
        province="Misiones",
        city="Eldorado",
        address="Ruta historica 999",
    )
    searchable_product = Product.create(
        name="Producto Buscable",
        codigo="COD-987",
        unit="kg",
    )

    driver_order_numbers = {20, 40, 60, 80, 100, 120, 140, 150}
    for number in range(1, 151):
        order = LoadOrder.create(
            order_number=number,
            date=date(2026, 1, 1) + timedelta(days=number),
            carrier=data["carrier"],
            driver=target_driver if number in driver_order_numbers else data["driver"],
            truck=data["truck"],
            status=(
                LoadOrder.STATUS_PENDING
                if number == 60
                else LoadOrder.STATUS_CLOSED
            ),
            created_by="search_test",
            updated_by="search_test",
        )
        LoadOrderDestination.create(
            order=order,
            client=historic_client if number == 20 else data["client"],
            delivery_address=(
                historic_address if number == 20 else data["address"]
            ),
            sequence=1,
        )
        if number == 10:
            LoadOrderProduct.create(
                order=order,
                product=searchable_product,
                quantity=1,
                unit="kg",
            )

    service = LoadOrderService(current_user="search_test")

    # La OC 60 (Pendiente) queda fuera de las primeras 50 por fecha.
    first_page, total = service.list_orders_page(page=1, page_size=50)
    assert total == 150
    assert 60 not in [order.order_number for order in first_page]

    matches, match_total = service.list_orders_page(
        page=1,
        page_size=50,
        search="piedad",
    )
    assert match_total == 8
    assert {order.order_number for order in matches} == driver_order_numbers
    assert len({order.id for order in matches}) == 8

    pending_matches, pending_total = service.list_orders_page(
        page=1,
        page_size=50,
        search="PIEDAD",
        status=LoadOrder.STATUS_PENDING,
    )
    assert pending_total == 1
    assert [order.order_number for order in pending_matches] == [60]

    number_matches, number_total = service.list_orders_page(
        page=1,
        page_size=50,
        search="OC-000060",
    )
    assert number_total == 1
    assert [order.order_number for order in number_matches] == [60]

    filtered_matches, filtered_total = service.list_orders_page(
        page=1,
        page_size=50,
        order_number=60,
    )
    assert filtered_total == 1
    assert [order.order_number for order in filtered_matches] == [60]

    product_matches, product_total = service.list_orders_page(
        page=1,
        page_size=50,
        search="cod-987",
    )
    assert product_total == 1
    assert [order.order_number for order in product_matches] == [10]

    client_matches, client_total = service.list_orders_page(
        page=1,
        page_size=50,
        search="historico buscable",
    )
    assert client_total == 1
    assert [order.order_number for order in client_matches] == [20]

    page_one, searched_total = service.list_orders_page(
        page=1,
        page_size=5,
        search="piedad",
    )
    page_two, searched_total_second = service.list_orders_page(
        page=2,
        page_size=5,
        search="piedad",
    )
    assert searched_total == searched_total_second == 8
    assert len(page_one) == 5
    assert len(page_two) == 3
    assert not {order.id for order in page_one} & {order.id for order in page_two}


def test_build_grid_snapshots_preserves_visible_order_data(db):
    from app.services.load_order_service import LoadOrderService

    data = _master_data()
    service = LoadOrderService(current_user="admin")
    order = service.create_order(**_valid_order_payload(data))

    rows = service.list_orders()
    snapshots = service.build_grid_snapshots(rows)
    snapshot = snapshots[order.id]

    assert snapshot["clients_summary"] == "Cliente FEMAG"
    assert snapshot["deliveries_summary"] == "Posadas"
    assert snapshot["products_summary"] == "Fecula de mandioca"
    assert snapshot["carrier_name"] == "Transporte Norte"
    assert snapshot["driver_name"] == "Juan Perez"
    assert snapshot["truck_domain"] == "AB123CD"

    regular = service.composition(order)
    bulk = snapshot["composition"]
    assert bulk.can_issue == regular.can_issue
    assert bulk.pending_quantity == regular.pending_quantity
    assert len(bulk.pallets) == len(regular.pallets)


def test_list_orders_prefetched_preserves_relations_and_composition(db):
    from app.services.load_order_service import LoadOrderService

    data = _master_data()
    service = LoadOrderService(current_user="admin")
    order = service.create_order(**_valid_order_payload(data))

    loaded = service.list_orders_prefetched()
    assert [row.id for row in loaded] == [order.id]

    prefetched = loaded[0]
    assert [destination.client.name for destination in prefetched.destinations] == [
        "Cliente FEMAG"
    ]
    assert [line.product.name for line in prefetched.products] == [
        "Fecula de mandioca"
    ]

    loaded_composition = service.composition_from_loaded(prefetched)
    regular_composition = service.composition(order)

    assert loaded_composition.can_issue == regular_composition.can_issue
    assert loaded_composition.pending_quantity == regular_composition.pending_quantity
    assert len(loaded_composition.pallets) == len(regular_composition.pallets)


def test_update_order_rejects_direct_status_changes(db):
    from app.models.load_orders import LoadOrder
    from app.services.load_order_service import LoadOrderService

    data = _master_data()
    service = LoadOrderService(current_user="admin")
    order = service.create_order(**_valid_order_payload(data))

    with pytest.raises(ValueError, match="estado"):
        service.update_order(order, status=LoadOrder.STATUS_ANNULLED)

    assert type(order).get_by_id(order.id).status == LoadOrder.STATUS_PENDING

def test_update_pending_order_replaces_destinations_and_products(db):
    from app.models.load_orders import LoadOrderDestination, LoadOrderProduct
    from app.models.masters import Client, ClientAddress
    from app.services.load_order_service import LoadOrderService

    data = _master_data()
    other_client = Client.create(name="Cliente Editado", cuit="30700008888", iva_condition="RI")
    other_address = ClientAddress.create(
        client=other_client,
        address_type="entrega",
        province="Misiones",
        city="Eldorado",
        address="Ruta editada",
    )
    service = LoadOrderService(current_user="admin")
    order = service.create_order(**_valid_order_payload(data))

    updated = service.update_order(
        order,
        destinations=[
            {
                "client": data["client"],
                "delivery_address": data["address"],
                "products": [{"product": data["product"], "quantity": 100}],
            },
            {
                "client": other_client,
                "delivery_address": other_address,
                "products": [{"product": data["other_product"], "quantity": 25}],
            },
        ],
    )

    destinations = list(LoadOrderDestination.select().where(LoadOrderDestination.order == updated))
    products = list(LoadOrderProduct.select().where(LoadOrderProduct.order == updated))

    assert updated.id == order.id
    assert [destination.client.name for destination in destinations] == ["Cliente FEMAG", "Cliente Editado"]
    assert [product.product.name for product in products] == ["Fecula de mandioca", "Almidon"]
    assert [product.quantity for product in products] == [100, 25]


def test_update_legacy_unissued_order_as_pending(db):
    from app.models.load_orders import LoadOrderDestination, LoadOrderProduct
    from app.services.load_order_service import LoadOrderService

    data = _master_data()
    service = LoadOrderService(current_user="admin")
    order = service.create_order(**_valid_order_payload(data))
    order.status = "Preparacion"
    order.save()

    updated = service.update_order(
        order,
        destinations=[
            {
                "client": data["client"],
                "delivery_address": data["address"],
                "products": [{"product": data["other_product"], "quantity": 25}],
            },
        ],
    )

    product = LoadOrderProduct.get(LoadOrderProduct.order == updated)
    assert LoadOrderDestination.select().where(LoadOrderDestination.order == updated).count() == 1
    assert product.product == data["other_product"]
    assert product.quantity == 25


def test_blocked_driver_cannot_be_reused_until_order_is_closed_or_annulled(db):
    from app.models.load_orders import LoadOrder
    from app.services.load_order_closure_service import LoadOrderClosureService
    from app.services.load_order_service import LoadOrderService

    _crear_usuario("admin")
    data = _master_data()
    service = LoadOrderService(current_user="admin")
    first = service.create_order(
        client=data["client"],
        delivery_address=data["address"],
        carrier=data["carrier"],
        driver=data["driver"],
        truck=data["truck"],
        products=[{"product": data["product"], "quantity": 100}],
        pallets=[],
    )

    with pytest.raises(ValueError, match="chofer.*bloqueado"):
        service.create_order(
            client=data["client"],
            delivery_address=data["address"],
            carrier=data["carrier"],
            driver=data["driver"],
            truck=data["truck"],
            products=[{"product": data["product"], "quantity": 50}],
            pallets=[],
        )

    service.change_status(first, LoadOrder.STATUS_ISSUED)
    LoadOrderClosureService(current_user="admin").close_order(
        first, no_payment_reason="Queda en cuenta corriente"
    )
    assert type(data["driver"]).get_by_id(data["driver"].id).available is True

    second = service.create_order(
        client=data["client"],
        delivery_address=data["address"],
        carrier=data["carrier"],
        driver=data["driver"],
        truck=data["truck"],
        products=[{"product": data["product"], "quantity": 50}],
        pallets=[],
    )
    service.annul_order(second, reason="Cliente cancela")

    assert type(data["driver"]).get_by_id(data["driver"].id).available is True

def test_change_active_order_to_blocked_driver_is_rejected(db):
    from app.models.masters import Driver
    from app.services.load_order_service import LoadOrderService

    data = _master_data()
    other_driver = Driver.create(name="Pedro Gomez", carrier=data["carrier"], available=False)
    service = LoadOrderService(current_user="admin")
    order = service.create_order(
        client=data["client"],
        delivery_address=data["address"],
        carrier=data["carrier"],
        driver=data["driver"],
        truck=data["truck"],
        products=[{"product": data["product"], "quantity": 100}],
        pallets=[],
    )

    with pytest.raises(ValueError, match="chofer.*bloqueado"):
        service.update_order(order, driver=other_driver)

def test_driver_blocked_message_identifies_every_active_order(db):
    from datetime import date

    from app.models.load_orders import LoadOrder
    from app.models.masters import Driver
    from app.services.driver_availability_service import (
        DriverAvailabilityService,
        DriverBlockedError,
    )

    data = _master_data()
    blocked_driver = Driver.create(
        name="PIEDAD JONATAN OMAR",
        carrier=data["carrier"],
        available=False,
    )
    LoadOrder.create(
        order_number=138,
        date=date(2026, 11, 20),
        carrier=data["carrier"],
        driver=blocked_driver,
        truck=data["truck"],
        status=LoadOrder.STATUS_ISSUED,
    )
    LoadOrder.create(
        order_number=155,
        date=date(2026, 10, 27),
        carrier=data["carrier"],
        driver=blocked_driver,
        truck=data["truck"],
        status=LoadOrder.STATUS_PENDING,
    )

    with pytest.raises(DriverBlockedError) as exc_info:
        DriverAvailabilityService().ensure_available(blocked_driver)

    message = str(exc_info.value)
    assert "PIEDAD JONATAN OMAR" in message
    assert "OC-000138" in message
    assert "OC-000155" in message
    assert LoadOrder.STATUS_ISSUED in message
    assert LoadOrder.STATUS_PENDING in message
    assert [order.order_number for order in exc_info.value.blocking_orders] == [138, 155]


def test_available_drivers_excludes_blocked_active_drivers(db):
    from app.models.masters import Driver
    from app.services.driver_availability_service import DriverAvailabilityService
    from app.services.load_order_service import LoadOrderService

    data = _master_data()
    free_driver = Driver.create(name="Chofer libre", carrier=data["carrier"])
    LoadOrderService(current_user="admin").create_order(
        client=data["client"],
        delivery_address=data["address"],
        carrier=data["carrier"],
        driver=data["driver"],
        truck=data["truck"],
        products=[{"product": data["product"], "quantity": 100}],
        pallets=[],
    )

    names = [driver.name for driver in DriverAvailabilityService().available_drivers()]

    assert free_driver.name in names
    assert data["driver"].name not in names

def test_reopening_closed_order_requires_driver_availability(db):
    from app.models.load_orders import LoadOrder
    from app.services.load_order_closure_service import LoadOrderClosureService
    from app.services.load_order_service import LoadOrderService

    data = _master_data()
    service = LoadOrderService(current_user="admin")
    first = service.create_order(
        client=data["client"],
        delivery_address=data["address"],
        carrier=data["carrier"],
        driver=data["driver"],
        truck=data["truck"],
        products=[{"product": data["product"], "quantity": 100}],
        pallets=[],
    )
    service.change_status(first, LoadOrder.STATUS_ISSUED)
    closures = LoadOrderClosureService(current_user="admin")
    closures.close_order(first, no_payment_reason="Queda en cuenta corriente")
    service.create_order(
        client=data["client"],
        delivery_address=data["address"],
        carrier=data["carrier"],
        driver=data["driver"],
        truck=data["truck"],
        products=[{"product": data["product"], "quantity": 50}],
        pallets=[],
    )

    with pytest.raises(ValueError, match="chofer.*bloqueado"):
        closures.reopen_order(first, reason="Corregir cierre")

def test_calculate_product_prices_uses_defaults(db):
    from app.models.masters import Client, Product, TipoIVA
    from app.services.load_order_service import LoadOrderService

    iva = TipoIVA.iva_default()
    service = LoadOrderService(current_user="admin")
    product = Product.create(name="Test", unit="kg", precio_neto_base=100.0, tipo_iva=iva)
    client = Client.create(name="Test", cuit="30111111111", iva_condition="RI", descuento_porcentaje=10.0)
    result = service._calculate_product_prices(
        {"product": product, "quantity": 10},
        client,
    )
    assert result["precio_neto_unitario"] == 100.0
    assert result["descuento_porcentaje"] == 10.0
    assert result["neto_subtotal"] == 1000.0
    assert result["descuento_importe"] == 100.0
    assert result["neto_gravado"] == 900.0
    assert result["iva_porcentaje"] == 21.0
    assert result["iva_importe"] == 189.0
    assert result["total"] == 1089.0

def test_calculate_product_prices_uses_client_price_list(db):
    from app.models.masters import Client, Product, TipoIVA
    from app.services.load_order_service import LoadOrderService

    iva = TipoIVA.iva_default()
    service = LoadOrderService(current_user="admin")
    product = Product.create(
        name="Test",
        unit="kg",
        precio_lista_1=100.0,
        precio_lista_2=120.0,
        precio_lista_3=140.0,
        precio_lista_4=160.0,
        tipo_iva=iva,
    )
    client = Client.create(name="Test", cuit="30111111111", iva_condition="RI", lista_precios=3)

    result = service._calculate_product_prices({"product": product, "quantity": 10}, client)

    assert result["precio_neto_unitario"] == 140.0
    assert result["neto_subtotal"] == 1400.0
    assert result["total"] == 1694.0

def test_create_load_order_stores_price_from_customer_price_list(db):
    from app.models.load_orders import LoadOrderProduct
    from app.models.masters import Carrier, Client, ClientAddress, Driver, Product, TipoIVA, Truck
    from app.services.load_order_service import LoadOrderService

    iva = TipoIVA.iva_default()
    product = Product.create(
        name="Fecula listas",
        unit="kg",
        precio_lista_1=1000.0,
        precio_lista_2=1500.0,
        precio_lista_3=2000.0,
        precio_lista_4=2500.0,
        tipo_iva=iva,
    )
    client = Client.create(name="Cliente Lista 4", cuit="30999999993", iva_condition="RI", lista_precios=4)
    address = ClientAddress.create(
        client=client, address_type="entrega", province="Misiones", city="Posadas", address="Ruta 12"
    )
    carrier = Carrier.create(name="Test Carrier")
    driver = Driver.create(name="Test Driver", carrier=carrier)
    truck = Truck.create(domain="TEST05", carrier=carrier)

    order = LoadOrderService(current_user="admin").create_order(
        carrier=carrier,
        driver=driver,
        truck=truck,
        destinations=[{
            "client": client,
            "delivery_address": address,
            "products": [{"product": product, "quantity": 2}],
        }],
        pallets=[],
    )

    lp = LoadOrderProduct.get(LoadOrderProduct.order == order)
    assert lp.precio_neto_unitario == 2500.0
    assert lp.neto_subtotal == 5000.0
    assert lp.total == 6050.0

def test_calculate_product_prices_with_overrides(db):
    from app.models.masters import Client, Product
    from app.services.load_order_service import LoadOrderService

    service = LoadOrderService(current_user="admin")
    product = Product.create(name="Test", unit="kg")
    client = Client.create(name="Test", cuit="30111111111", iva_condition="RI")
    result = service._calculate_product_prices(
        {
            "product": product,
            "quantity": 5,
            "precio_neto_unitario": 200.0,
            "descuento_porcentaje": 5.0,
            "iva_porcentaje": 10.5,
        },
        client,
    )
    assert result["precio_neto_unitario"] == 200.0
    assert result["descuento_porcentaje"] == 5.0
    assert result["neto_subtotal"] == 1000.0
    assert result["descuento_importe"] == 50.0
    assert result["neto_gravado"] == 950.0
    assert result["iva_porcentaje"] == 10.5
    assert result["iva_importe"] == 99.75
    assert result["total"] == 1049.75

def test_create_load_order_stores_prices_from_defaults(db):
    from app.models.load_orders import LoadOrder, LoadOrderDestination, LoadOrderProduct
    from app.models.masters import Carrier, Client, ClientAddress, Driver, Product, TipoIVA, Truck
    from app.services.load_order_service import LoadOrderService

    iva = TipoIVA.iva_default()
    product = Product.create(name="Fecula test", unit="kg", precio_neto_base=18000.0, tipo_iva=iva)
    client = Client.create(
        name="Cliente con descuento", cuit="30999999991", iva_condition="RI", descuento_porcentaje=10.0
    )
    address = ClientAddress.create(
        client=client, address_type="entrega", province="Misiones", city="Posadas", address="Ruta 12"
    )
    carrier = Carrier.create(name="Test Carrier")
    driver = Driver.create(name="Test Driver", carrier=carrier)
    truck = Truck.create(domain="TEST01", carrier=carrier)

    order = LoadOrderService(current_user="admin").create_order(
        carrier=carrier,
        driver=driver,
        truck=truck,
        destinations=[{
            "client": client,
            "delivery_address": address,
            "products": [{"product": product, "quantity": 100}],
        }],
        pallets=[],
    )
    lp = LoadOrderProduct.get(LoadOrderProduct.order == order)
    assert lp.precio_neto_unitario == 18000.0
    assert lp.descuento_porcentaje == 10.0
    assert lp.neto_subtotal == 1_800_000.0
    assert lp.descuento_importe == 180_000.0
    assert lp.neto_gravado == 1_620_000.0
    assert lp.iva_porcentaje == 21.0
    assert lp.iva_importe == 340_200.0
    assert lp.total == 1_960_200.0

def test_create_load_order_stores_prices_from_overrides(db):
    from app.models.load_orders import LoadOrder, LoadOrderProduct
    from app.models.masters import Carrier, Client, ClientAddress, Driver, Product, Truck
    from app.services.load_order_service import LoadOrderService

    product = Product.create(name="Fecula test", unit="kg")
    client = Client.create(name="Cliente test", cuit="30999999992", iva_condition="RI")
    address = ClientAddress.create(
        client=client, address_type="entrega", province="Misiones", city="Posadas", address="Ruta 12"
    )
    carrier = Carrier.create(name="Test Carrier")
    driver = Driver.create(name="Test Driver", carrier=carrier)
    truck = Truck.create(domain="TEST02", carrier=carrier)

    order = LoadOrderService(current_user="admin").create_order(
        carrier=carrier,
        driver=driver,
        truck=truck,
        destinations=[{
            "client": client,
            "delivery_address": address,
            "products": [{
                "product": product,
                "quantity": 50,
                "precio_neto_unitario": 150.0,
                "descuento_porcentaje": 0.0,
                "iva_porcentaje": 10.5,
            }],
        }],
        pallets=[],
    )
    lp = LoadOrderProduct.get(LoadOrderProduct.order == order)
    assert lp.precio_neto_unitario == 150.0
    assert lp.descuento_porcentaje == 0.0
    assert lp.total == 50 * 150.0 * (1 + 10.5 / 100.0)

def test_create_load_order_creates_budget_status_for_each_client(db):
    from app.models.load_orders import LoadOrderBudgetStatus, LoadOrderDestination
    from app.models.masters import Carrier, Client, ClientAddress, Driver, Product, Truck
    from app.services.load_order_service import LoadOrderService

    product = Product.create(name="Test", unit="kg")
    client_a = Client.create(name="Cliente A", cuit="30111111111", iva_condition="RI")
    address_a = ClientAddress.create(
        client=client_a, address_type="entrega", province="Misiones", city="Posadas", address="Ruta A"
    )
    client_b = Client.create(name="Cliente B", cuit="30222222222", iva_condition="RI")
    address_b = ClientAddress.create(
        client=client_b, address_type="entrega", province="Misiones", city="Obera", address="Ruta B"
    )
    carrier = Carrier.create(name="Carrier")
    driver = Driver.create(name="Driver", carrier=carrier)
    truck = Truck.create(domain="TEST03", carrier=carrier)

    order = LoadOrderService(current_user="admin").create_order(
        carrier=carrier,
        driver=driver,
        truck=truck,
        destinations=[
            {"client": client_a, "delivery_address": address_a, "products": [{"product": product, "quantity": 10}]},
            {"client": client_b, "delivery_address": address_b, "products": [{"product": product, "quantity": 20}]},
        ],
        pallets=[],
    )
    budgets = list(LoadOrderBudgetStatus.select().where(LoadOrderBudgetStatus.order == order))
    clients = {b.client.id for b in budgets}
    assert client_a.id in clients
    assert client_b.id in clients
    assert all(b.status == "Pendiente" for b in budgets)

def test_create_load_order_budget_status_survives_update(db):
    from app.models.load_orders import LoadOrderBudgetStatus
    from app.models.masters import Carrier, Client, ClientAddress, Driver, Product, Truck
    from app.services.load_order_service import LoadOrderService

    product = Product.create(name="Test", unit="kg")
    client = Client.create(name="Cliente", cuit="30111111111", iva_condition="RI")
    address = ClientAddress.create(
        client=client, address_type="entrega", province="Misiones", city="Posadas", address="Ruta"
    )
    carrier = Carrier.create(name="Carrier")
    driver = Driver.create(name="Driver", carrier=carrier)
    truck = Truck.create(domain="TEST04", carrier=carrier)

    service = LoadOrderService(current_user="admin")
    order = service.create_order(
        carrier=carrier,
        driver=driver,
        truck=truck,
        destinations=[{"client": client, "delivery_address": address, "products": [{"product": product, "quantity": 10}]}],
        pallets=[],
    )
    updated = service.update_order(
        order,
        destinations=[{"client": client, "delivery_address": address, "products": [{"product": product, "quantity": 20}]}],
    )
    count = LoadOrderBudgetStatus.select().where(LoadOrderBudgetStatus.order == updated).count()
    assert count == 1
