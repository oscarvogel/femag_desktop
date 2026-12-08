"""Tests del backfill de ``cash_box`` a cuentas de tesoreria (#1042).

El backfill completa la FK de los pagos historicos sin tocar los movimientos:
el historico ya esta dentro del saldo de apertura de la cuenta.
"""

from datetime import date
from decimal import Decimal

from app.models.suppliers import Supplier, SupplierPayment
from app.models.treasury import CashAccount, CashMovement
from scripts.backfill_cash_box_to_account import run


def _supplier(name="COOP NUEVA ARGENTINA"):
    return Supplier.create(name=name, normalized_name=name)


def _account(name, kind=CashAccount.KIND_CASH):
    return CashAccount.create(
        name=name,
        kind=kind,
        currency="ARS",
        opening_balance=Decimal("0.00"),
        opening_date=date(2026, 1, 1),
        active=True,
    )


def _payment(supplier, number, *, cash_box=None, cash_account=None):
    return SupplierPayment.create(
        number=number,
        supplier=supplier,
        payment_date=date(2026, 11, 30),
        amount=Decimal("100.00"),
        method=SupplierPayment.METHOD_CASH,
        cash_box=cash_box,
        cash_account=cash_account,
        created_by="admin",
    )


def _escenario(db):
    supplier = _supplier()
    caja1 = _account("Caja 1")
    caja2 = _account("Caja 2")
    p1 = _payment(supplier, "OPP-1", cash_box="caja_1")
    p2 = _payment(supplier, "OPP-2", cash_box="caja_2")
    p3 = _payment(supplier, "OPP-3", cash_box="otros")
    # Ya mapeado: no vuelve a entrar.
    p4 = _payment(supplier, "OPP-4", cash_box="caja_1", cash_account=caja1)
    # Sin caja: no es historico del legacy y no se toca.
    p5 = _payment(supplier, "OPP-5")
    return {
        "supplier": supplier,
        "caja1": caja1,
        "caja2": caja2,
        "p1": p1,
        "p2": p2,
        "p3": p3,
        "p4": p4,
        "p5": p5,
    }


def test_dry_run_no_escribe_y_avisa_las_cuentas_que_faltan(db):
    datos = _escenario(db)

    report = run(apply=False, database=db)

    assert report.candidates == 3
    assert report.mapped == 2
    assert report.without_account == 1
    assert report.missing_accounts == {"Otros/Cheques": 1}
    assert SupplierPayment.get_by_id(datos["p1"].id).cash_account_id is None
    assert SupplierPayment.get_by_id(datos["p2"].id).cash_account_id is None
    assert CashMovement.select().count() == 0


def test_apply_mapea_los_historicos_y_es_idempotente(db):
    datos = _escenario(db)

    report = run(apply=True, database=db)

    assert report.mapped == 2
    assert report.without_account == 1
    p1 = SupplierPayment.get_by_id(datos["p1"].id)
    p2 = SupplierPayment.get_by_id(datos["p2"].id)
    assert p1.cash_account_id == datos["caja1"].id
    assert p2.cash_account_id == datos["caja2"].id
    assert p1.cash_box == "caja_1"
    assert p2.cash_box == "caja_2"
    # El pago sin cuenta no se toca y el ya mapeado queda igual.
    assert SupplierPayment.get_by_id(datos["p3"].id).cash_account_id is None
    assert SupplierPayment.get_by_id(datos["p4"].id).cash_account_id == datos["caja1"].id
    assert SupplierPayment.get_by_id(datos["p5"].id).cash_account_id is None
    # No se crean movimientos: el historico ya esta en el saldo de apertura.
    assert CashMovement.select().count() == 0

    segunda = run(apply=True, database=db)

    assert segunda.candidates == 1
    assert segunda.mapped == 0
    assert segunda.without_account == 1
    assert segunda.missing_accounts == {"Otros/Cheques": 1}
    assert CashMovement.select().count() == 0


def test_crea_la_cuenta_y_el_backfill_la_usa(db):
    supplier = _supplier()
    pago = _payment(supplier, "OPP-10", cash_box="otros")

    assert run(apply=True, database=db).mapped == 0
    assert SupplierPayment.get_by_id(pago.id).cash_account_id is None

    _account("Otros/Cheques")
    report = run(apply=True, database=db)

    assert report.mapped == 1
    assert SupplierPayment.get_by_id(pago.id).cash_account.name == "Otros/Cheques"
