import pytest


def test_create_manual_assigns_internal_number_and_snapshot(db):
    from app.services.remittance_service import RemittanceService
    from tests.conftest import _master_data

    data = _master_data()
    data["truck"].trailer_domain = "AC456EF"
    data["truck"].save()
    service = RemittanceService(current_user="admin")

    remittance = service.create_manual(
        client=data["client"],
        delivery_address=data["address"],
        carrier=data["carrier"],
        truck=data["truck"],
        driver=data["driver"],
        items=[{"product": data["product"], "quantity": 760, "printed_description": "BOL FECULA 2° CALIDAD"}],
    )

    assert remittance.remittance_number == "REM-00000001"
    assert remittance.status == "Borrador"
    assert remittance.client_name == "Cliente FEMAG"
    assert remittance.delivery_city == "Posadas"
    assert remittance.truck_domain == "AB123CD"
    assert remittance.trailer_domain == "AC456EF"
    assert remittance.physical_number is None
    assert [(item.printed_description, float(item.quantity)) for item in remittance.items] == [
        ("BOL FECULA 2° CALIDAD", 760.0)
    ]


def test_manual_remittance_rejects_address_from_other_client(db):
    from app.services.remittance_service import RemittanceService
    from tests.conftest import _multi_client_data

    data = _multi_client_data()
    service = RemittanceService(current_user="admin")

    with pytest.raises(ValueError, match="no pertenece al cliente"):
        service.create_manual(
            client=data["client"],
            delivery_address=data["other_address"],
            items=[{"product": data["product"], "quantity": 1}],
        )


def test_issue_assigns_next_configured_number_and_locks_editing(db):
    from app.models.remittances import Remittance, RemittanceSeries
    from app.services.remittance_service import (
        RemittanceEditConflict,
        RemittanceSeriesService,
        RemittanceService,
    )
    from tests.conftest import _f150_ready_master_data

    data = _f150_ready_master_data()
    service = RemittanceService(current_user="admin")
    series = RemittanceSeriesService("admin").save(
        name="Talonario principal",
        point_of_sale="1",
        next_number=10678,
        end_number=10700,
        is_default=True,
    )
    remittance = service.create_manual(
        client=data["client"],
        delivery_address=data["address"],
        carrier=data["carrier"],
        truck=data["truck"],
        driver=data["driver"],
        items=[{"product": data["product"], "quantity": 10}],
    )

    assert remittance.series_id == series.id
    assert remittance.physical_number is None
    assert RemittanceSeries.get_by_id(series.id).next_number == 10678
    emitted = service.issue(remittance)

    assert emitted.status == Remittance.STATUS_ISSUED
    assert emitted.physical_point_of_sale == "0001"
    assert emitted.physical_number == "00010678"
    assert emitted.issued_by == "admin"
    assert RemittanceSeries.get_by_id(series.id).next_number == 10679
    with pytest.raises(RemittanceEditConflict, match="fue emitido desde otro puesto"):
        service.update_draft(emitted, observations="No permitido")


def test_issue_without_number_and_series_requires_manual_number(db):
    from app.services.remittance_service import RemittanceService
    from tests.conftest import _f150_ready_master_data

    data = _f150_ready_master_data()
    # Sin datos de transporte, `issue()` corta antes y el error seria el de
    # transporte, no el del numero manual que este test quiere comprobar.
    remittance = RemittanceService("admin").create_manual(
        client=data["client"],
        delivery_address=data["address"],
        carrier=data["carrier"],
        truck=data["truck"],
        driver=data["driver"],
        items=[{"product": data["product"], "quantity": 1}],
    )

    with pytest.raises(ValueError, match="numero de remito"):
        RemittanceService("admin").issue(remittance)


def test_skip_series_number_requires_reason_and_is_audited(db):
    from app.models.audit import AuditLog
    from app.services.remittance_service import RemittanceSeriesService

    service = RemittanceSeriesService("admin")
    series = service.save(
        name="Talonario con hoja dañada",
        point_of_sale="0002",
        next_number=30,
        is_default=True,
    )

    with pytest.raises(ValueError, match="por qué"):
        service.skip_number(series, reason="")
    updated = service.skip_number(series, reason="Hoja dañada por la impresora")

    assert updated.next_number == 31
    audit = AuditLog.select().order_by(AuditLog.id.desc()).first()
    assert audit.action == "saltar hoja"
    assert audit.observation == "Hoja dañada por la impresora"


def test_two_drafts_consume_consecutive_numbers_only_when_issued(db):
    from app.models.remittances import RemittanceSeries
    from app.services.remittance_service import RemittanceSeriesService, RemittanceService
    from tests.conftest import _f150_ready_master_data

    data = _f150_ready_master_data()
    RemittanceSeriesService("admin").save(
        name="Talonario consecutivo",
        point_of_sale="0001",
        next_number=80,
        is_default=True,
    )
    service = RemittanceService("admin")
    drafts = [
        service.create_manual(
            client=data["client"],
            delivery_address=data["address"],
            carrier=data["carrier"],
            truck=data["truck"],
            driver=data["driver"],
            items=[{"product": data["product"], "quantity": 1}],
        )
        for _ in range(2)
    ]

    assert RemittanceSeries.get().next_number == 80
    first = service.issue(drafts[0])
    second = service.issue(drafts[1])

    assert first.physical_number == "00000080"
    assert second.physical_number == "00000081"
    assert RemittanceSeries.get().next_number == 82


def test_series_end_blocks_next_issue_after_last_available_number(db):
    from app.services.remittance_service import RemittanceSeriesService, RemittanceService
    from tests.conftest import _f150_ready_master_data

    data = _f150_ready_master_data()
    RemittanceSeriesService("admin").save(
        name="Talonario corto",
        point_of_sale="0004",
        next_number=5,
        end_number=5,
        is_default=True,
    )
    service = RemittanceService("admin")
    first = service.create_manual(
        client=data["client"],
        delivery_address=data["address"],
        carrier=data["carrier"],
        truck=data["truck"],
        driver=data["driver"],
        items=[{"product": data["product"], "quantity": 1}],
    )
    second = service.create_manual(
        client=data["client"],
        delivery_address=data["address"],
        carrier=data["carrier"],
        truck=data["truck"],
        driver=data["driver"],
        items=[{"product": data["product"], "quantity": 1}],
    )

    assert service.issue(first).physical_number == "00000005"
    with pytest.raises(ValueError, match="no tiene más números"):
        service.issue(second)


def test_create_from_order_copies_exactly_one_destination_without_mutating_order(db):
    from app.models.load_orders import LoadOrderDestination
    from app.services.load_order_service import LoadOrderService
    from app.services.remittance_service import RemittanceService
    from tests.conftest import _multi_client_data

    data = _multi_client_data()
    data["truck"].trailer_domain = "AC456EF"
    data["truck"].save()
    order = LoadOrderService(current_user="admin").create_order(
        carrier=data["carrier"],
        driver=data["driver"],
        truck=data["truck"],
        trailer_domain="AC456EF",
        destinations=[
            {
                "client": data["client"],
                "delivery_address": data["address"],
                "products": [{"product": data["product"], "quantity": 100}],
            },
            {
                "client": data["other_client"],
                "delivery_address": data["other_address"],
                "products": [{"product": data["third_product"], "quantity": 25}],
            },
        ],
        pallets=[],
    )
    destination = order.destinations.order_by(LoadOrderDestination.sequence).first()
    original_status = order.status

    remittance = RemittanceService(current_user="admin").create_from_order(
        order=order,
        destination=destination,
        physical_point_of_sale="0001",
        physical_number="00010678",
    )

    order = type(order).get_by_id(order.id)
    assert remittance.source_order_id == order.id
    assert remittance.client_id == destination.client_id
    assert remittance.delivery_address_id == destination.delivery_address_id
    assert remittance.carrier_id == order.carrier_id
    assert remittance.driver_id == order.driver_id
    assert remittance.truck_id == order.truck_id
    assert remittance.trailer_domain == "AC456EF"
    assert remittance.document_reference == f"OC {order.order_number}"
    assert len(list(remittance.items)) == 1
    assert remittance.items[0].product_id == data["product"].id
    assert order.status == original_status


def test_update_draft_refreshes_both_vehicle_domain_snapshots(db):
    from app.models.masters import Truck
    from app.services.remittance_service import RemittanceService
    from tests.conftest import _master_data

    data = _master_data()
    replacement = Truck.create(
        domain="CHASIS02",
        trailer_domain="ACOPLADO02",
        carrier=data["carrier"],
    )
    service = RemittanceService(current_user="admin")
    remittance = service.create_manual(
        client=data["client"],
        delivery_address=data["address"],
        truck=data["truck"],
        items=[{"product": data["product"], "quantity": 1}],
    )

    updated = service.update_draft(remittance, truck=replacement)

    assert updated.truck_domain == "CHASIS02"
    assert updated.trailer_domain == "ACOPLADO02"


def test_annul_requires_reason_and_records_state(db):
    from app.models.remittances import Remittance
    from app.services.auth_service import AuthService
    from app.services.permission_service import PermissionService
    from app.services.remittance_service import RemittanceService
    from tests.conftest import _master_data

    data = _master_data()
    PermissionService().seed_defaults()
    AuthService().create_user("admin", "secreto", "Administrador")
    service = RemittanceService(current_user="admin")
    remittance = service.create_manual(
        client=data["client"],
        delivery_address=data["address"],
        items=[{"product": data["product"], "quantity": 1}],
    )

    with pytest.raises(ValueError, match="motivo"):
        service.annul(remittance, reason="")

    annulled = service.annul(remittance, reason="Formulario dañado")
    assert annulled.status == Remittance.STATUS_ANNULLED
    assert annulled.annulment_reason == "Formulario dañado"
    assert annulled.annulled_by == "admin"


def test_issue_requires_transport_data_needed_by_f150(db):
    from app.services.remittance_service import RemittanceSeriesService, RemittanceService
    from tests.conftest import _f150_ready_master_data

    data = _f150_ready_master_data()
    service = RemittanceService("admin")
    remittance = service.create_manual(
        client=data["client"],
        delivery_address=data["address"],
        items=[{"product": data["product"], "quantity": 1}],
    )

    with pytest.raises(ValueError, match="transportista"):
        service.issue(remittance)

    remittance = service.update_draft(
        remittance,
        carrier=data["carrier"],
        truck=data["truck"],
        driver=data["driver"],
    )
    # Con los datos de transporte ya no debe cortar por eso: para llegar al
    # final tiene que haber talonario configurado.
    RemittanceSeriesService("admin").save(
        name="Talonario F150",
        point_of_sale="0001",
        next_number=1,
        is_default=True,
    )
    emitted = service.issue(remittance)

    assert emitted.status == emitted.STATUS_ISSUED


def test_manual_number_must_be_unique_on_create(db):
    from app.services.remittance_service import RemittanceService
    from tests.conftest import _master_data

    data = _master_data()
    service = RemittanceService("admin")
    service.create_manual(
        client=data["client"],
        delivery_address=data["address"],
        items=[{"product": data["product"], "quantity": 1}],
        physical_point_of_sale="0009",
        physical_number="42",
    )

    with pytest.raises(ValueError, match="ya fue utilizado"):
        service.create_manual(
            client=data["client"],
            delivery_address=data["address"],
            items=[{"product": data["product"], "quantity": 1}],
            physical_point_of_sale="0009",
            physical_number="00000042",
        )


def test_manual_number_must_be_unique_on_update_but_self_is_allowed(db):
    from app.services.remittance_service import RemittanceService
    from tests.conftest import _master_data

    data = _master_data()
    service = RemittanceService("admin")
    first = service.create_manual(
        client=data["client"],
        delivery_address=data["address"],
        items=[{"product": data["product"], "quantity": 1}],
        physical_point_of_sale="0009",
        physical_number="100",
    )
    second = service.create_manual(
        client=data["client"],
        delivery_address=data["address"],
        items=[{"product": data["product"], "quantity": 1}],
        physical_point_of_sale="0009",
        physical_number="101",
    )

    with pytest.raises(ValueError, match="ya fue utilizado"):
        service.update_draft(
            second,
            physical_point_of_sale="0009",
            physical_number="100",
        )

    updated = service.update_draft(
        first,
        physical_point_of_sale="0009",
        physical_number="100",
        observations="Sigue siendo el mismo remito",
    )
    assert updated.physical_number == "00000100"


def test_issue_with_manual_number_keeps_it_without_series(db):
    from app.models.remittances import Remittance
    from app.services.remittance_service import RemittanceService
    from tests.conftest import _f150_ready_master_data

    data = _f150_ready_master_data()
    service = RemittanceService("admin")
    remittance = service.create_manual(
        client=data["client"],
        delivery_address=data["address"],
        carrier=data["carrier"],
        truck=data["truck"],
        driver=data["driver"],
        items=[{"product": data["product"], "quantity": 1}],
        physical_point_of_sale="3",
        physical_number="987654",
    )

    emitted = service.issue(remittance)

    assert emitted.status == Remittance.STATUS_ISSUED
    assert emitted.physical_point_of_sale == "0003"
    assert emitted.physical_number == "00987654"


def test_driver_snapshot_prefers_cuit_over_document(db):
    from app.services.remittance_service import RemittanceService
    from tests.conftest import _master_data

    data = _master_data()
    data["driver"].cuit = "20123456789"
    data["driver"].save()
    service = RemittanceService("admin")
    remittance = service.create_manual(
        client=data["client"],
        delivery_address=data["address"],
        driver=data["driver"],
        items=[{"product": data["product"], "quantity": 1}],
    )

    assert remittance.driver_document == "20123456789"


def test_trailer_override_is_normalized_and_wins_over_truck(db):
    from app.services.remittance_service import RemittanceService
    from tests.conftest import _master_data

    data = _master_data()
    data["truck"].trailer_domain = "AC456EF"
    data["truck"].save()
    service = RemittanceService("admin")
    remittance = service.create_manual(
        client=data["client"],
        delivery_address=data["address"],
        truck=data["truck"],
        trailer_domain="ac 789 xy",
        items=[{"product": data["product"], "quantity": 1}],
    )

    assert remittance.trailer_domain == "AC789XY"

    updated = service.update_draft(remittance, trailer_domain="zz 000 yy")

    assert updated.trailer_domain == "ZZ000YY"


def test_update_truck_without_trailer_override_keeps_truck_trailer(db):
    from app.models.masters import Truck
    from app.services.remittance_service import RemittanceService
    from tests.conftest import _master_data

    data = _master_data()
    with_trailer = Truck.create(domain="CHASIS09", trailer_domain="AC999ZZ")
    service = RemittanceService("admin")
    remittance = service.create_manual(
        client=data["client"],
        delivery_address=data["address"],
        items=[{"product": data["product"], "quantity": 1}],
    )

    updated = service.update_draft(
        remittance, truck=with_trailer, trailer_domain=None
    )

    assert updated.truck_domain == "CHASIS09"
    assert updated.trailer_domain == "AC999ZZ"
