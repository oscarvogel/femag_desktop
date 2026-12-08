"""Tests de la cancelacion de tickets con cuentas de tesoreria (#1037, #1042).

El operador decide cuanto aplicar de cada pagaré; los tickets se cancelan
enteros; el saldo se reparte entre cuentas de tesoreria (cajas y bancos) y el
descuento. La operacion es atomica, deja el rastro en el libro y asienta el
egreso de cada cuenta.
"""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import date
from decimal import Decimal

import pytest

from app.models.suppliers import (
    Supplier,
    SupplierAccountMovement,
    SupplierCompensation,
    SupplierDiscount,
    SupplierDocument,
    SupplierPayment,
)
from app.models.treasury import CashAccount, CashMovement
from app.services.supplier_cancellation_service import (
    DISCOUNT_REASON,
    AccountAmount,
    NoteApplication,
    SupplierCancellationError,
    SupplierCancellationService,
)
from app.services.supplier_ledger_service import AllocationRequest, SupplierLedgerService


def _supplier(name="COOP NUEVA ARGENTINA"):
    return Supplier.create(name=name, normalized_name=name)


def _account(name, kind=CashAccount.KIND_CASH, *, active=True, currency="ARS"):
    return CashAccount.create(
        name=name,
        kind=kind,
        currency=currency,
        opening_balance=Decimal("0.00"),
        opening_date=date(2026, 1, 1),
        active=active,
    )


def _ticket(supplier, code, balance, issued=date(2026, 5, 1)):
    return SupplierDocument.create(
        supplier=supplier,
        kind=SupplierDocument.KIND_TICKET,
        source_key=f"femagfab:movi:{code}",
        source_code=code,
        issued_at=issued,
        amount=Decimal(balance),
        balance=Decimal(balance),
        source_hash="x",
    )


def _note(supplier, code, balance, issued=date(2026, 4, 1)):
    return SupplierDocument.create(
        supplier=supplier,
        kind=SupplierDocument.KIND_PROMISSORY_NOTE,
        source_key=f"femagfab:documentos:{code}",
        source_code=code,
        issued_at=issued,
        amount=Decimal(balance),
        balance=Decimal(balance),
        source_hash="x",
    )


def _open():
    SupplierLedgerService("admin").open_ledger_from_imports()


def _cancel(supplier, *, notes, tickets, discount="0", accounts=()):
    return SupplierCancellationService("admin").cancel(
        supplier=supplier,
        notes=notes,
        tickets=tickets,
        discount=Decimal(discount),
        cajas=[
            AccountAmount(account=account, amount=Decimal(amount))
            for account, amount in accounts
        ],
        cancellation_date=date(2026, 12, 5),
    )


def test_cancela_con_una_caja_y_un_banco_y_asienta_cada_egreso(db):
    supplier = _supplier()
    t1 = _ticket(supplier, "T1", "600.00", issued=date(2026, 5, 1))
    t2 = _ticket(supplier, "T2", "400.00", issued=date(2026, 5, 10))
    p1 = _note(supplier, "P1", "300.00", issued=date(2026, 4, 1))
    p2 = _note(supplier, "P2", "500.00", issued=date(2026, 4, 2))
    caja = _account("Caja 1")
    banco = _account("Banco Galicia", CashAccount.KIND_BANK)
    _open()

    resultado = _cancel(
        supplier,
        notes=[
            NoteApplication(document=p1, amount=Decimal("300.00")),
            NoteApplication(document=p2, amount=Decimal("200.00")),
        ],
        tickets=[t1, t2],
        discount="50.00",
        accounts=[(caja, "200.00"), (banco, "250.00")],
    )

    assert resultado.pagar == Decimal("500.00")
    assert [(item.account.name, item.amount) for item in resultado.cajas] == [
        ("Caja 1", Decimal("200.00")),
        ("Banco Galicia", Decimal("250.00")),
    ]
    assert SupplierLedgerService.document_pending(t1) == Decimal("0.00")
    assert SupplierLedgerService.document_pending(t2) == Decimal("0.00")
    assert SupplierLedgerService.document_pending(p1) == Decimal("0.00")
    assert SupplierLedgerService.document_pending(p2) == Decimal("300.00")

    # FIFO: el pagare P1 consume T1 entero y P2 toma el resto de T1.
    pares = sorted(
        (c.promissory_note.source_code, c.ticket.source_code, c.amount)
        for c in SupplierCompensation.select()
    )
    assert [(n, t, Decimal(str(a))) for n, t, a in pares] == [
        ("P1", "T1", Decimal("300.00")),
        ("P2", "T1", Decimal("200.00")),
    ]

    retencion = SupplierDiscount.get()
    assert retencion.amount == Decimal("50.00")
    assert retencion.payment is None
    assert retencion.reason == DISCOUNT_REASON

    pagos = sorted(SupplierPayment.select(), key=lambda p: p.cash_account.name)
    assert [
        (p.cash_account.name, p.method, p.amount, p.cash_box) for p in pagos
    ] == [
        ("Banco Galicia", "transferencia", Decimal("250.00"), None),
        ("Caja 1", "efectivo", Decimal("200.00"), "caja_1"),
    ]
    assert "Cancelación de tickets" in pagos[0].reference
    assert all(payment.observations for payment in pagos)
    assert "Caja 1" in pagos[0].observations

    # Cada cuenta tiene su egreso, atado al pago que lo genero.
    movimientos = list(CashMovement.select().order_by(CashMovement.account))
    assert len(movimientos) == 2
    por_cuenta = {
        movimiento.account.name: (
            movimiento.direction,
            Decimal(str(movimiento.amount)),
            movimiento.payment.number,
        )
        for movimiento in movimientos
    }
    assert por_cuenta["Caja 1"] == (
        CashMovement.DIRECTION_OUT,
        Decimal("200.00"),
        pagos[1].number,
    )
    assert por_cuenta["Banco Galicia"] == (
        CashMovement.DIRECTION_OUT,
        Decimal("250.00"),
        pagos[0].number,
    )

    # El descuento es un movimiento propio, no un pago.
    descuentos = list(
        SupplierAccountMovement.select().where(
            SupplierAccountMovement.movement_type
            == SupplierAccountMovement.TYPE_DISCOUNT
        )
    )
    assert len(descuentos) == 1
    assert descuentos[0].amount == Decimal("-50.00")
    assert descuentos[0].payment is None

    from app.models.audit import AuditLog

    assert AuditLog.select().where(AuditLog.action == "cancelar_tickets").count() == 1


def test_fifo_consume_el_ticket_mas_viejo_primero(db):
    supplier = _supplier()
    t1 = _ticket(supplier, "T1", "60.00", issued=date(2026, 5, 1))
    t2 = _ticket(supplier, "T2", "100.00", issued=date(2026, 5, 2))
    p1 = _note(supplier, "P1", "100.00", issued=date(2026, 4, 1))
    caja = _account("Caja 1")
    _open()

    _cancel(
        supplier,
        notes=[NoteApplication(document=p1, amount=Decimal("100.00"))],
        tickets=[t1, t2],
        accounts=[(caja, "60.00")],
    )

    pares = sorted(
        (c.ticket.source_code, c.amount) for c in SupplierCompensation.select()
    )
    assert [(t, Decimal(str(a))) for t, a in pares] == [
        ("T1", Decimal("60.00")),
        ("T2", Decimal("40.00")),
    ]
    assert SupplierLedgerService.document_pending(t1) == Decimal("0.00")
    assert SupplierLedgerService.document_pending(t2) == Decimal("0.00")


def test_sin_pagares_todo_se_paga_por_una_cuenta(db):
    supplier = _supplier()
    ticket = _ticket(supplier, "T1", "500.00")
    caja = _account("Caja 1")
    _open()

    resultado = _cancel(
        supplier,
        notes=[],
        tickets=[ticket],
        accounts=[(caja, "500.00")],
    )

    assert resultado.compensations == ()
    assert resultado.discounts == ()
    assert len(resultado.payments) == 1
    assert SupplierLedgerService.document_pending(ticket) == Decimal("0.00")
    pago = SupplierPayment.get()
    assert pago.cash_account.id == caja.id
    assert pago.cash_box == "caja_1"
    assert CashMovement.get().account.id == caja.id


def test_sin_cuentas_solo_pagares_y_descuento(db):
    supplier = _supplier()
    ticket = _ticket(supplier, "T1", "1000.00")
    note = _note(supplier, "P1", "600.00")
    _open()

    resultado = _cancel(
        supplier,
        notes=[NoteApplication(document=note, amount=Decimal("600.00"))],
        tickets=[ticket],
        discount="400.00",
    )

    assert resultado.cajas == ()
    assert resultado.payments == ()
    assert SupplierLedgerService.document_pending(ticket) == Decimal("0.00")
    assert SupplierLedgerService.document_pending(note) == Decimal("0.00")
    assert SupplierPayment.select().count() == 0
    assert CashMovement.select().count() == 0
    assert SupplierDiscount.get().amount == Decimal("400.00")


def test_observaciones_usan_el_pendiente_real_del_ticket(db):
    """El detalle muestra el saldo del libro, no el importe original (#1037).

    ``ticket.balance`` es el saldo importado; el pendiente real descuenta los
    pagos previos. La observacion del pago tiene que mostrar el pendiente.
    """
    supplier = _supplier()
    ticket = _ticket(supplier, "T1", "1000.00")
    caja = _account("Caja 1")
    _open()

    SupplierLedgerService("admin").register_payment(
        supplier=supplier,
        amount=Decimal("200.00"),
        method=SupplierPayment.METHOD_CASH,
        allocations=[
            AllocationRequest(document=ticket, amount=Decimal("200.00"))
        ],
        payment_date=date(2026, 12, 1),
    )

    _cancel(
        supplier,
        notes=[],
        tickets=[ticket],
        accounts=[(caja, "800.00")],
    )

    pago = SupplierPayment.get(SupplierPayment.cash_account_id == caja.id)
    assert "T1 $ 800.00" in pago.observations
    assert "1000.00" not in pago.observations
    assert "1,000.00" not in pago.observations


def test_una_cuenta_con_descuento_no_descuenta_dos_veces(db):
    """El pago es el efectivo real; la retencion va aparte.

    El legacy tiene un bug cuando solo se usa Caja 2: descuenta la retencion del
    neto de la caja. Aca el pago tiene que ser el efectivo real (800) y la
    retencion (200) un movimiento propio.
    """
    supplier = _supplier()
    ticket = _ticket(supplier, "T1", "1000.00")
    caja = _account("Caja 2")
    _open()

    _cancel(
        supplier,
        notes=[],
        tickets=[ticket],
        discount="200.00",
        accounts=[(caja, "800.00")],
    )

    pago = SupplierPayment.get()
    assert pago.cash_account.id == caja.id
    assert pago.cash_box == "caja_2"
    assert pago.amount == Decimal("800.00")

    pagos = (
        SupplierAccountMovement.select().where(
            SupplierAccountMovement.movement_type
            == SupplierAccountMovement.TYPE_PAYMENT
        )
    )
    assert sum(Decimal(str(m.amount)) for m in pagos) == Decimal("-800.00")

    descuentos = SupplierAccountMovement.select().where(
        SupplierAccountMovement.movement_type
        == SupplierAccountMovement.TYPE_DISCOUNT
    )
    assert sum(Decimal(str(m.amount)) for m in descuentos) == Decimal("-200.00")
    assert SupplierLedgerService.document_pending(ticket) == Decimal("0.00")


def test_rechaza_si_las_cuentas_y_el_descuento_no_suman_pagar(db):
    supplier = _supplier()
    ticket = _ticket(supplier, "T1", "1000.00")
    caja = _account("Caja 1")
    _open()

    with pytest.raises(SupplierCancellationError, match="sumar exactamente"):
        _cancel(
            supplier,
            notes=[],
            tickets=[ticket],
            accounts=[(caja, "900.00")],
        )

    assert SupplierPayment.select().count() == 0


def test_rechaza_una_cuenta_inactiva(db):
    supplier = _supplier()
    ticket = _ticket(supplier, "T1", "100.00")
    caja = _account("Caja 1", active=False)
    _open()

    with pytest.raises(SupplierCancellationError, match="inactiva"):
        _cancel(
            supplier,
            notes=[],
            tickets=[ticket],
            accounts=[(caja, "100.00")],
        )

    assert SupplierPayment.select().count() == 0


def test_rechaza_una_cuenta_repetida(db):
    supplier = _supplier()
    ticket = _ticket(supplier, "T1", "100.00")
    caja = _account("Caja 1")
    _open()

    with pytest.raises(SupplierCancellationError, match="repetida"):
        _cancel(
            supplier,
            notes=[],
            tickets=[ticket],
            accounts=[(caja, "50.00"), (caja, "50.00")],
        )


def test_rechaza_una_cuenta_inexistente(db):
    supplier = _supplier()
    ticket = _ticket(supplier, "T1", "100.00")
    caja = _account("Caja 1")
    CashAccount.delete_by_id(caja.id)
    _open()

    with pytest.raises(SupplierCancellationError, match="no existe"):
        _cancel(
            supplier,
            notes=[],
            tickets=[ticket],
            accounts=[(caja, "100.00")],
        )


def test_rechaza_una_cuenta_en_otra_moneda(db):
    supplier = _supplier()
    ticket = _ticket(supplier, "T1", "100.00")
    cuenta = _account("Caja USD", currency="USD")
    _open()

    with pytest.raises(SupplierCancellationError, match="no opera en ARS"):
        _cancel(
            supplier,
            notes=[],
            tickets=[ticket],
            accounts=[(cuenta, "100.00")],
        )


def test_rechaza_una_cuenta_con_importe_negativo(db):
    supplier = _supplier()
    ticket = _ticket(supplier, "T1", "100.00")
    caja = _account("Caja 1")
    _open()

    with pytest.raises(
        SupplierCancellationError, match="no puede ser negativo"
    ):
        _cancel(
            supplier,
            notes=[],
            tickets=[ticket],
            accounts=[(caja, "-1.00")],
        )


def test_resuelve_las_cuentas_del_legacy_por_nombre(db):
    _account("Caja 1")
    _account("Otros/Cheques")

    with pytest.raises(SupplierCancellationError, match="Caja 2"):
        SupplierCancellationService.resolve_legacy_accounts()

    _account("Caja 2")
    cuentas = SupplierCancellationService.resolve_legacy_accounts()
    assert list(cuentas) == ["Caja 1", "Caja 2", "Otros/Cheques"]


def test_rechaza_un_pagare_mayor_a_su_pendiente(db):
    supplier = _supplier()
    ticket = _ticket(supplier, "T1", "1000.00")
    note = _note(supplier, "P1", "300.00")
    caja = _account("Caja 1")
    _open()

    with pytest.raises(SupplierCancellationError, match="no se pueden aplicar"):
        _cancel(
            supplier,
            notes=[NoteApplication(document=note, amount=Decimal("400.00"))],
            tickets=[ticket],
            accounts=[(caja, "600.00")],
        )


def test_rechaza_pagares_que_superan_los_tickets(db):
    supplier = _supplier()
    ticket = _ticket(supplier, "T1", "100.00")
    note = _note(supplier, "P1", "300.00")
    _open()

    with pytest.raises(SupplierCancellationError, match="no se puede aplicar mas"):
        _cancel(
            supplier,
            notes=[NoteApplication(document=note, amount=Decimal("200.00"))],
            tickets=[ticket],
        )


def test_rechaza_descuento_mayor_a_lo_que_queda_por_pagar(db):
    supplier = _supplier()
    ticket = _ticket(supplier, "T1", "100.00")
    _open()

    with pytest.raises(SupplierCancellationError, match="supera lo que queda"):
        _cancel(supplier, notes=[], tickets=[ticket], discount="150.00")


def test_rechaza_importes_negativos_en_pagares_y_descuento(db):
    supplier = _supplier()
    ticket = _ticket(supplier, "T1", "100.00")
    note = _note(supplier, "P1", "100.00")
    _open()

    with pytest.raises(SupplierCancellationError, match="negativa"):
        _cancel(
            supplier,
            notes=[NoteApplication(document=note, amount=Decimal("-1.00"))],
            tickets=[ticket],
        )

    with pytest.raises(SupplierCancellationError, match="negativo"):
        _cancel(supplier, notes=[], tickets=[ticket], discount="-1.00")


def test_rechaza_documentos_de_otro_productor(db):
    supplier = _supplier()
    otro = _supplier("TERESCHUK ALBERTO CESAR")
    ticket = _ticket(supplier, "T1", "100.00")
    ajeno = _ticket(otro, "T2", "100.00")
    caja = _account("Caja 1")
    _open()

    with pytest.raises(SupplierCancellationError, match="no es de este productor"):
        _cancel(
            supplier,
            notes=[],
            tickets=[ticket, ajeno],
            accounts=[(caja, "200.00")],
        )


def test_rechaza_sin_tickets(db):
    supplier = _supplier()
    _open()

    with pytest.raises(SupplierCancellationError, match="al menos un ticket"):
        _cancel(supplier, notes=[], tickets=[])


def test_rechaza_ticket_ya_cancelado(db):
    supplier = _supplier()
    ticket = _ticket(supplier, "T1", "100.00")
    caja = _account("Caja 1")
    _open()
    _cancel(
        supplier,
        notes=[],
        tickets=[ticket],
        accounts=[(caja, "100.00")],
    )

    with pytest.raises(SupplierCancellationError, match="ya no tiene saldo"):
        _cancel(
            supplier,
            notes=[],
            tickets=[ticket],
            accounts=[(caja, "100.00")],
        )


def test_rechaza_documentos_repetidos(db):
    supplier = _supplier()
    ticket = _ticket(supplier, "T1", "100.00")
    caja = _account("Caja 1")
    _open()

    with pytest.raises(SupplierCancellationError, match="repetido"):
        _cancel(
            supplier,
            notes=[],
            tickets=[ticket, ticket],
            accounts=[(caja, "200.00")],
        )


def test_si_falla_despues_de_compensar_no_queda_nada(db, monkeypatch):
    supplier = _supplier()
    ticket = _ticket(supplier, "T1", "1000.00")
    note = _note(supplier, "P1", "300.00")
    caja = _account("Caja 1")
    _open()

    def _explota(*_args, **_kwargs):
        raise SupplierCancellationError("Falla simulada")

    monkeypatch.setattr(SupplierLedgerService, "register_discounts", _explota)

    with pytest.raises(SupplierCancellationError, match="Falla simulada"):
        _cancel(
            supplier,
            notes=[NoteApplication(document=note, amount=Decimal("300.00"))],
            tickets=[ticket],
            discount="100.00",
            accounts=[(caja, "600.00")],
        )

    assert SupplierCompensation.select().count() == 0
    assert SupplierPayment.select().count() == 0
    assert SupplierDiscount.select().count() == 0
    assert CashMovement.select().count() == 0
    assert (
        SupplierAccountMovement.select()
        .where(
            SupplierAccountMovement.movement_type
            != SupplierAccountMovement.TYPE_OPENING_BALANCE
        )
        .count()
        == 0
    )
    assert SupplierLedgerService.document_pending(ticket) == Decimal("1000.00")
    assert SupplierLedgerService.document_pending(note) == Decimal("300.00")
