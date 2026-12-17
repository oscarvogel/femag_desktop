"""#1009: un presupuesto y un sobre por lugar de entrega.

Caso real: OC-000167, el distribuidor CARDOZO MAURICIO tenía tres destinos con
direcciones distintas y salía un solo presupuesto con todo junto y un solo
sobre con la primera dirección.
"""

import pytest
from pypdf import PdfReader

from conftest import _crear_usuario, _master_data


def _three_addresses_order(*, issue_status=None):
    from app.models.masters import Client, ClientAddress, Product
    from app.services.load_order_service import LoadOrderService

    data = _master_data()
    distributor = Client.create(name="Distribuidor Tres", cuit="20111111112", iva_condition="RI")
    addresses = [
        ClientAddress.create(
            client=distributor,
            address_type="entrega",
            province="Buenos Aires",
            city=city,
            address=street,
        )
        for street, city in (
            ("Las Heras 3050", "La Matanza"),
            ("Ferre 2499", "Villa Soldati"),
            ("Pergamino 3751", "Villa Soldati"),
        )
    ]
    pack = Product.create(name="Pack fecula", unit="unidad", precio_neto_base=1000.0)
    order = LoadOrderService(current_user="admin").create_order(
        carrier=data["carrier"],
        driver=data["driver"],
        truck=data["truck"],
        destinations=[
            {
                "client": distributor,
                "delivery_address": addresses[0],
                "products": [{"product": data["product"], "quantity": 180}],
            },
            {
                "client": distributor,
                "delivery_address": addresses[1],
                "products": [{"product": pack, "quantity": 100}],
            },
            {
                "client": distributor,
                "delivery_address": addresses[2],
                "products": [{"product": pack, "quantity": 50}],
            },
            {
                "client": data["client"],
                "delivery_address": data["address"],
                "products": [{"product": pack, "quantity": 10}],
            },
        ],
        pallets=[],
    )
    return order, distributor, addresses, data


def _pdf_text(path) -> str:
    return "\n".join(page.extract_text() or "" for page in PdfReader(str(path)).pages)


def test_one_budget_per_delivery_address(db):
    from app.services.budget_service import BudgetService

    order, distributor, addresses, data = _three_addresses_order()

    budgets = BudgetService("admin").ensure_for_load_order(order)

    own = [budget for budget in budgets if budget.client_id == distributor.id]
    assert [budget.delivery_address_id for budget in own] == [a.id for a in addresses]
    assert len({budget.budget_number for budget in budgets}) == 4
    assert [[item.quantity for item in budget.items] for budget in own] == [
        [180],
        [100],
        [50],
    ]
    other = [budget for budget in budgets if budget.client_id == data["client"].id]
    assert len(other) == 1
    assert other[0].delivery_address_id == data["address"].id


def test_ensure_is_idempotent_and_keeps_numbers(db):
    from app.services.budget_service import BudgetService

    order, *_ = _three_addresses_order()
    service = BudgetService("admin")

    first = [budget.budget_number for budget in service.ensure_for_load_order(order)]
    second = [budget.budget_number for budget in service.ensure_for_load_order(order)]

    assert first == second


def test_client_without_address_is_ambiguous_when_it_has_several(db):
    from app.services.budget_service import BudgetService

    order, distributor, *_ = _three_addresses_order()

    with pytest.raises(ValueError, match="3 lugares de entrega"):
        BudgetService("admin").ensure_for_load_order_client(order, distributor)


def test_budget_pdf_prints_the_delivery_address(db, tmp_path):
    from app.services.budget_print_service import BudgetPrintService

    order, *_ = _three_addresses_order()

    paths = BudgetPrintService("admin").export_for_load_order(order, tmp_path)

    texts = [_pdf_text(path) for path in paths]
    assert "Ferre 2499" in texts[1]
    assert "Las Heras 3050" not in texts[1]
    assert all("Lugar de entrega" in text for text in texts)


def test_one_envelope_per_address_with_its_own_merchandise(db, tmp_path):
    from app.services.budget_service import BudgetService
    from app.services.envelope_print_service import EnvelopePrintService
    from app.services.load_order_operation_service import LoadOrderOperationService

    order, distributor, addresses, _data = _three_addresses_order()
    budgets = [
        budget
        for budget in BudgetService("admin").ensure_for_load_order(order)
        if budget.client_id == distributor.id
    ]
    envelopes = EnvelopePrintService(current_user="admin")

    data = [envelopes.data_for_budget(budget) for budget in budgets]

    assert [envelope.address_lines[0] for envelope in data] == [
        "Las Heras 3050",
        "Ferre 2499",
        "Pergamino 3751",
    ]
    assert data[1].merchandise_lines == ("100 Pack fecula",)
    assert data[2].merchandise_lines == ("50 Pack fecula",)

    result = LoadOrderOperationService("admin", prints_dir=tmp_path).export_envelopes(order)
    assert not result.failures
    assert len(result.paths) == 4


def _issue_complete(order):
    from app.services.load_order_operation_service import LoadOrderOperationService

    operations = LoadOrderOperationService(current_user="admin")
    order = type(order).get_by_id(order.id)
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
    operations.load_orders.update_order(
        order,
        pallets=[{"sequence": 1, "pallet_type": None, "allocations": allocations}],
    )
    return operations, operations.issue(order)


def test_issue_generates_one_movement_per_budget_and_annul_reverses_all(db):
    from app.models.accounting import ClientAccountMovement
    from app.models.budgets import Budget

    _crear_usuario("admin")
    order, distributor, _addresses, _data = _three_addresses_order()

    operations, issued = _issue_complete(order)

    originals = list(
        ClientAccountMovement.select().where(
            (ClientAccountMovement.client == distributor)
            & (ClientAccountMovement.is_reversal == False)  # noqa: E712
        )
    )
    budgets = list(Budget.select().where(Budget.client == distributor))
    assert len(originals) == 3
    assert {m.source_ref for m in originals} == {f"Budget:{b.id}" for b in budgets}
    assert sum(m.total_amount for m in originals) == pytest.approx(
        sum(b.total_amount for b in budgets)
    )

    # Emitir de nuevo no duplica.
    operations.account_ledger.generate_for_load_order(issued)
    assert (
        ClientAccountMovement.select()
        .where(ClientAccountMovement.is_reversal == False)  # noqa: E712
        .count()
        == 4
    )

    operations.annul(issued, reason="prueba #1009")
    reversals = ClientAccountMovement.select().where(
        (ClientAccountMovement.client == distributor)
        & (ClientAccountMovement.is_reversal == True)  # noqa: E712
    )
    assert reversals.count() == 3


def test_editing_pending_order_annuls_only_the_removed_address(db):
    from app.models.budgets import Budget
    from app.services.budget_service import BudgetService
    from app.services.load_order_service import LoadOrderService

    order, distributor, addresses, data = _three_addresses_order()
    service = BudgetService("admin")
    before = {
        budget.delivery_address_id: budget.budget_number
        for budget in service.ensure_for_load_order(order)
        if budget.client_id == distributor.id
    }
    pack = order.products.order_by(-1).first().product

    LoadOrderService(current_user="admin").update_order(
        order,
        destinations=[
            {
                "client": distributor,
                "delivery_address": addresses[0],
                "products": [{"product": data["product"], "quantity": 180}],
            },
            {
                "client": distributor,
                "delivery_address": addresses[2],
                "products": [{"product": pack, "quantity": 50}],
            },
        ],
    )
    after = {
        budget.delivery_address_id: budget.budget_number
        for budget in service.ensure_for_load_order(order)
    }

    assert after == {
        addresses[0].id: before[addresses[0].id],
        addresses[2].id: before[addresses[2].id],
    }
    removed = Budget.get(Budget.budget_number == before[addresses[1].id])
    assert removed.status == Budget.STATUS_ANNULLED


def _legacy_grouped_budget(order, client):
    """Presupuesto como los de antes de #1009: todo el cliente, sin lugar."""
    from app.services.budget_service import BudgetService

    budget = BudgetService("admin").ensure_for_load_order_client(
        order, client, delivery_address=None
    )
    assert budget.delivery_address_id is None
    return budget


def test_pending_order_legacy_grouped_budget_is_adopted_by_first_address(db):
    from app.models.budgets import Budget
    from app.services.budget_service import BudgetService

    order, distributor, addresses, _data = _three_addresses_order()
    grouped = _legacy_grouped_budget(order, distributor)

    budgets = [
        budget
        for budget in BudgetService("admin").ensure_for_load_order(order)
        if budget.client_id == distributor.id
    ]

    assert budgets[0].id == grouped.id
    assert budgets[0].budget_number == grouped.budget_number
    assert Budget.get_by_id(grouped.id).delivery_address_id == addresses[0].id
    assert [item.quantity for item in budgets[0].items] == [180]
    assert len({budget.id for budget in budgets}) == 3


def test_issued_order_legacy_grouped_budget_is_kept_as_is(db):
    from app.models.load_orders import LoadOrder
    from app.services.budget_service import BudgetService

    order, distributor, _addresses, _data = _three_addresses_order()
    grouped = _legacy_grouped_budget(order, distributor)
    LoadOrder.update(status=LoadOrder.STATUS_ISSUED).where(LoadOrder.id == order.id).execute()
    order = LoadOrder.get_by_id(order.id)
    service = BudgetService("admin")

    targets = [
        address for client, address in service.billing_targets(order)
        if client.id == distributor.id
    ]
    assert targets == [None]
    assert service.ensure_for_load_order_client(order, distributor).id == grouped.id


def test_backfill_assigns_address_only_when_unambiguous(db):
    from app.config.schema import _backfill_budget_delivery_address
    from app.models.budgets import Budget

    order, distributor, _addresses, data = _three_addresses_order()
    grouped = _legacy_grouped_budget(order, distributor)
    single = _legacy_grouped_budget(order, data["client"])

    _backfill_budget_delivery_address(db)

    assert Budget.get_by_id(grouped.id).delivery_address_id is None
    assert Budget.get_by_id(single.id).delivery_address_id == data["address"].id


def test_legacy_movement_without_budget_is_not_duplicated(db):
    from app.models.accounting import ClientAccountMovement
    from app.models.load_orders import LoadOrder
    from app.services.account_ledger_service import AccountLedgerService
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
                "products": [{"product": data["product"], "quantity": 5}],
            }
        ],
        pallets=[],
    )
    LoadOrder.update(status=LoadOrder.STATUS_ISSUED).where(LoadOrder.id == order.id).execute()
    legacy = ClientAccountMovement.create(
        client=data["client"],
        load_order=order,
        movement_type=ClientAccountMovement.TYPE_LOAD_ORDER_IMMEDIATE,
        amount=0,
        currency="ARS",
        description="movimiento viejo",
        source_ref=f"LoadOrder:{order.id}",
        is_reversal=False,
        created_by="admin",
    )

    AccountLedgerService("admin").generate_for_load_order(LoadOrder.get_by_id(order.id))

    assert ClientAccountMovement.select().count() == 1
    assert ClientAccountMovement.get_by_id(legacy.id).budget_id is not None
