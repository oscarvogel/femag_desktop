"""Tests de la retencion al pagar un ticket (#1006).

La retencion es la parte de la deuda que la empresa no paga y que no sale de la
caja: el legacy lo llama ``Descuento aplicado``. A diferencia de la
compensacion (#1005), la retencion **cambia el neto** del productor.
"""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import date
from decimal import Decimal

import pytest

from app.models.suppliers import (
    SupplierAccountMovement,
    SupplierDiscount,
    SupplierDocument,
)
from app.services.supplier_ledger_service import (
    AllocationRequest,
    DiscountRequest,
    SupplierLedgerError,
    SupplierLedgerService,
)
from app.services.supplier_position_service import (
    SupplierPositionFilters,
    SupplierPositionService,
)


def _supplier(name="GONZALEZ OLIVERA DAMIAN"):
    from app.models.suppliers import Supplier

    return Supplier.create(name=name, normalized_name=name)


def _ticket(supplier, amount="500000.00", code="000000044003"):
    return SupplierDocument.create(
        supplier=supplier,
        kind=SupplierDocument.KIND_TICKET,
        source_key=f"femagfab:femagfab:movi:{code}",
        source_instance="femagfab",
        source_code=code,
        issued_at=date(2026, 11, 20),
        amount=Decimal(amount),
        balance=Decimal(amount),
        source_hash="x",
    )


def _abrir_libro():
    SupplierLedgerService("admin").open_ledger_from_imports()


def _user(username="admin", profile="Administrador"):
    from app.models.security import User, UserProfile

    perfil, _ = UserProfile.get_or_create(name=profile)
    return User.create(username=username, password_hash="x", profile=perfil)


def _posicion(supplier_id):
    resultado = SupplierPositionService().position(
        SupplierPositionFilters(supplier_id=supplier_id)
    )
    return next(row for row in resultado.rows if row.supplier_id == supplier_id)


def test_una_retencion_baja_el_pendiente_y_no_cuenta_como_pago(db):
    supplier = _supplier()
    ticket = _ticket(supplier, "500000.00")
    _abrir_libro()

    libro = SupplierLedgerService("admin")
    pago = libro.register_payment(
        supplier=supplier,
        amount=Decimal("300000.00"),
        method="efectivo",
        allocations=[AllocationRequest(document=ticket, amount=Decimal("300000.00"))],
        payment_date=date(2026, 12, 3),
        discounts=[
            DiscountRequest(
                document=ticket,
                amount=Decimal("100000.00"),
                reason="Retencion por calidad",
            )
        ],
    )

    # El pago es solo la caja: la retencion no se suma al pago.
    assert pago.amount == Decimal("300000.00")
    # El pendiente baja por el pago **y** por la retencion.
    assert libro.document_pending(ticket) == Decimal("100000.00")
    # Y quedan dos movimientos distintos: uno de pago y otro de retencion.
    tipos = sorted(
        movimiento.movement_type
        for movimiento in SupplierAccountMovement.select().where(
            SupplierAccountMovement.document == ticket
        )
    )
    assert tipos == ["discount", "opening_balance", "payment"]


def test_la_retencion_cambia_el_neto_del_productor(db):
    """La retencion hace bajar el neto, a diferencia de la compensacion.

    Se comparan dos productores identicos: uno paga con retencion y otro sin.
    Asi se ve el efecto de la retencion sola, sin el del pago.
    """
    con_retencion = _supplier("CON RETENCION")
    sin_retencion = _supplier("SIN RETENCION")
    ticket_con = _ticket(con_retencion, "500000.00", "000000044003")
    ticket_sin = _ticket(sin_retencion, "500000.00", "000000044004")
    _abrir_libro()
    libro = SupplierLedgerService("admin")

    libro.register_payment(
        supplier=sin_retencion,
        amount=Decimal("300000.00"),
        method="efectivo",
        allocations=[
            AllocationRequest(document=ticket_sin, amount=Decimal("300000.00"))
        ],
        payment_date=date(2026, 12, 3),
    )
    libro.register_payment(
        supplier=con_retencion,
        amount=Decimal("300000.00"),
        method="efectivo",
        allocations=[
            AllocationRequest(document=ticket_con, amount=Decimal("300000.00"))
        ],
        payment_date=date(2026, 12, 3),
        discounts=[
            DiscountRequest(
                document=ticket_con, amount=Decimal("100000.00"), reason="Quita"
            )
        ],
    )

    neto_sin = _posicion(sin_retencion.id)
    neto_con = _posicion(con_retencion.id)
    # Mismo pago, misma deuda inicial: la unica diferencia es la retencion.
    assert neto_con.payable == neto_sin.payable - Decimal("100000.00")
    assert neto_con.net == neto_sin.net - Decimal("100000.00")


def test_una_retencion_mayor_al_pendiente_se_rechaza(db):
    supplier = _supplier()
    ticket = _ticket(supplier, "500000.00")
    _abrir_libro()

    with pytest.raises(SupplierLedgerError) as error:
        SupplierLedgerService("admin").register_payment(
            supplier=supplier,
            amount=Decimal("300000.00"),
            method="efectivo",
            allocations=[
                AllocationRequest(document=ticket, amount=Decimal("300000.00"))
            ],
            payment_date=date(2026, 12, 3),
            discounts=[
                DiscountRequest(
                    document=ticket, amount=Decimal("300000.00"), reason="Quita"
                )
            ],
        )

    assert "negativo" in str(error.value)


def test_una_retencion_que_supera_el_pendiente_se_rechaza(db):
    supplier = _supplier()
    ticket = _ticket(supplier, "500000.00")
    _abrir_libro()

    with pytest.raises(SupplierLedgerError) as error:
        SupplierLedgerService("admin").register_payment(
            supplier=supplier,
            amount=Decimal("100000.00"),
            method="efectivo",
            allocations=[
                AllocationRequest(document=ticket, amount=Decimal("100000.00"))
            ],
            payment_date=date(2026, 12, 3),
            discounts=[
                DiscountRequest(
                    document=ticket, amount=Decimal("500000.00"), reason="Quita"
                )
            ],
        )

    assert "negativo" in str(error.value)


def test_una_retencion_cero_se_rechaza(db):
    supplier = _supplier()
    ticket = _ticket(supplier, "500000.00")
    _abrir_libro()

    with pytest.raises(SupplierLedgerError):
        SupplierLedgerService("admin").register_payment(
            supplier=supplier,
            amount=Decimal("100000.00"),
            method="efectivo",
            allocations=[
                AllocationRequest(document=ticket, amount=Decimal("100000.00"))
            ],
            payment_date=date(2026, 12, 3),
            discounts=[
                DiscountRequest(document=ticket, amount=Decimal("0.00"), reason="Quita")
            ],
        )


def test_un_pago_sin_retencion_se_comporta_igual_que_antes(db):
    supplier = _supplier()
    ticket = _ticket(supplier, "500000.00")
    _abrir_libro()
    antes = _posicion(supplier.id)

    SupplierLedgerService("admin").register_payment(
        supplier=supplier,
        amount=Decimal("300000.00"),
        method="efectivo",
        allocations=[AllocationRequest(document=ticket, amount=Decimal("300000.00"))],
        payment_date=date(2026, 12, 3),
    )

    despues = _posicion(supplier.id)
    assert despues.payable == antes.payable - Decimal("300000.00")
    assert despues.net == antes.net - Decimal("300000.00")
    assert SupplierLedgerService.document_pending(ticket) == Decimal("200000.00")
    assert SupplierDiscount.select().count() == 0


def test_la_retencion_se_puede_anular_y_el_pendiente_vuelve(db):
    supplier = _supplier()
    ticket = _ticket(supplier, "500000.00")
    _abrir_libro()
    libro = SupplierLedgerService("admin")
    libro.register_payment(
        supplier=supplier,
        amount=Decimal("300000.00"),
        method="efectivo",
        allocations=[AllocationRequest(document=ticket, amount=Decimal("300000.00"))],
        payment_date=date(2026, 12, 3),
        discounts=[
            DiscountRequest(
                document=ticket, amount=Decimal("100000.00"), reason="Quita"
            )
        ],
    )
    retencion = SupplierDiscount.get()
    assert libro.document_pending(ticket) == Decimal("100000.00")

    libro.annul_discount(retencion, authorized_by=_user(), reason="Mal cargada")

    anulada = SupplierDiscount.get_by_id(retencion.id)
    assert not anulada.is_active
    assert libro.document_pending(ticket) == Decimal("200000.00")
    reverso = SupplierAccountMovement.get(
        SupplierAccountMovement.movement_type
        == SupplierAccountMovement.TYPE_DISCOUNT_REVERSAL
    )
    assert reverso.amount == Decimal("100000.00")
    assert reverso.is_reversal


def test_el_pago_con_retencion_queda_auditado_con_el_detalle(db):
    from app.models.audit import AuditLog

    supplier = _supplier()
    ticket = _ticket(supplier, "500000.00")
    _abrir_libro()

    SupplierLedgerService("admin").register_payment(
        supplier=supplier,
        amount=Decimal("300000.00"),
        method="efectivo",
        allocations=[AllocationRequest(document=ticket, amount=Decimal("300000.00"))],
        payment_date=date(2026, 12, 3),
        reference="TRF 000123",
        discounts=[
            DiscountRequest(
                document=ticket, amount=Decimal("100000.00"), reason="Retencion 5%"
            )
        ],
    )

    registro = AuditLog.get(AuditLog.action == "registrar_pago_proveedor")
    assert registro is not None
    assert registro.new_value["allocations"][0]["amount"] == "300000.00"
    assert registro.new_value["discounts"][0]["amount"] == "100000.00"
    assert registro.new_value["discounts"][0]["reason"] == "Retencion 5%"


def test_la_retencion_no_se_puede_hacer_sobre_un_pagare(db):
    supplier = _supplier()
    from app.services.supplier_promissory_note_service import (
        SupplierPromissoryNoteService,
    )

    class _FakeLegacy:
        configured = False

    pagaré = SupplierPromissoryNoteService("admin", source=_FakeLegacy()).issue(
        supplier=supplier,
        issued_at=date(2026, 12, 2),
        amount=Decimal("300000.00"),
        number="0638",
    )
    ticket = _ticket(supplier, "500000.00")
    _abrir_libro()

    with pytest.raises(SupplierLedgerError) as error:
        SupplierLedgerService("admin").register_payment(
            supplier=supplier,
            amount=Decimal("100000.00"),
            method="efectivo",
            allocations=[
                AllocationRequest(document=ticket, amount=Decimal("100000.00"))
            ],
            payment_date=date(2026, 12, 3),
            discounts=[
                DiscountRequest(
                    document=pagaré, amount=Decimal("100000.00"), reason="Quita"
                )
            ],
        )

    assert "ticket" in str(error.value).lower()
