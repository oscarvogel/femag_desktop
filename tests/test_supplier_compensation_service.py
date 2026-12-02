"""Tests de la compensacion entre un pagaré y un ticket (#1005).

El caso clave es que **el neto del productor no cambia**: lo que baja es el
pendiente de los dos documentos.
"""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import date
from decimal import Decimal

import pytest

from app.models.suppliers import (
    SupplierAccountMovement,
    SupplierCompensation,
    SupplierDocument,
)
from app.services.supplier_compensation_service import (
    SupplierCompensationError,
    SupplierCompensationService,
)
from app.services.supplier_ledger_service import SupplierLedgerService
from app.services.supplier_position_service import (
    SupplierPositionFilters,
    SupplierPositionService,
)
from app.services.supplier_promissory_note_service import SupplierPromissoryNoteService


class _FakeLegacy:
    """El legacy no esta disponible: la numeracion usa lo ya conocido."""

    configured = False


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


def _pagare(supplier, amount="300000.00", number="0638"):
    return SupplierPromissoryNoteService("admin", source=_FakeLegacy()).issue(
        supplier=supplier,
        issued_at=date(2026, 12, 2),
        amount=Decimal(amount),
        number=number,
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


def test_compensar_baja_los_dos_pendientes_y_no_cambia_el_neto(db):
    supplier = _supplier()
    ticket = _ticket(supplier)
    pagaré = _pagare(supplier)
    _abrir_libro()
    antes = _posicion(supplier.id)

    SupplierCompensationService("admin").compensate(
        supplier=supplier,
        promissory_note=pagaré,
        ticket=ticket,
        amount=Decimal("100000.00"),
        compensation_date=date(2026, 12, 3),
        observations="Anticipo de diciembre",
    )

    despues = _posicion(supplier.id)
    # Los dos pendientes bajan por el importe compensado.
    assert despues.payable == antes.payable - Decimal("100000.00")
    assert despues.receivable == antes.receivable - Decimal("100000.00")
    # El neto del productor no cambia.
    assert despues.net == antes.net


def test_los_pendientes_de_cada_documento_bajan(db):
    supplier = _supplier()
    ticket = _ticket(supplier, "500000.00")
    pagaré = _pagare(supplier, "300000.00")
    _abrir_libro()

    SupplierCompensationService("admin").compensate(
        supplier=supplier,
        promissory_note=pagaré,
        ticket=ticket,
        amount=Decimal("100000.00"),
        compensation_date=date(2026, 12, 3),
    )

    assert SupplierLedgerService.document_pending(pagaré) == Decimal("200000.00")
    assert SupplierLedgerService.document_pending(ticket) == Decimal("400000.00")


def test_compensar_deja_dos_movimientos_opuestos(db):
    supplier = _supplier()
    ticket = _ticket(supplier)
    pagaré = _pagare(supplier)
    _abrir_libro()

    compensacion = SupplierCompensationService("admin").compensate(
        supplier=supplier,
        promissory_note=pagaré,
        ticket=ticket,
        amount=Decimal("100000.00"),
        compensation_date=date(2026, 12, 3),
    )

    movimientos = list(
        SupplierAccountMovement.select().where(
            SupplierAccountMovement.compensation == compensacion
        )
    )
    assert len(movimientos) == 2
    importes = sorted(Decimal(str(movimiento.amount)) for movimiento in movimientos)
    assert importes == [Decimal("-100000.00"), Decimal("100000.00")]
    # Los dos movimientos reconstruyen el saldo: la suma es cero.
    assert sum(importes) == Decimal("0.00")
    documentos = {movimiento.document_id for movimiento in movimientos}
    assert documentos == {pagaré.id, ticket.id}


def test_no_se_puede_compensar_mas_del_pendiente_del_pagare(db):
    supplier = _supplier()
    ticket = _ticket(supplier, "500000.00")
    pagaré = _pagare(supplier, "300000.00")
    _abrir_libro()

    with pytest.raises(SupplierCompensationError) as error:
        SupplierCompensationService("admin").compensate(
            supplier=supplier,
            promissory_note=pagaré,
            ticket=ticket,
            amount=Decimal("400000.00"),
            compensation_date=date(2026, 12, 3),
        )

    assert "pendiente" in str(error.value)


def test_no_se_puede_compensar_mas_del_pendiente_del_ticket(db):
    supplier = _supplier()
    ticket = _ticket(supplier, "50000.00")
    pagaré = _pagare(supplier, "300000.00")
    _abrir_libro()

    with pytest.raises(SupplierCompensationError) as error:
        SupplierCompensationService("admin").compensate(
            supplier=supplier,
            promissory_note=pagaré,
            ticket=ticket,
            amount=Decimal("100000.00"),
            compensation_date=date(2026, 12, 3),
        )

    assert "pendiente" in str(error.value)


def test_no_se_puede_compensar_documentos_de_productores_distintos(db):
    otro = _supplier("OTRO PRODUCTOR")
    supplier = _supplier()
    ticket = _ticket(supplier)
    pagaré = _pagare(otro)
    _abrir_libro()

    with pytest.raises(SupplierCompensationError) as error:
        SupplierCompensationService("admin").compensate(
            supplier=supplier,
            promissory_note=pagaré,
            ticket=ticket,
            amount=Decimal("1000.00"),
            compensation_date=date(2026, 12, 3),
        )

    assert "mismo productor" in str(error.value)


def test_no_se_puede_compensar_un_ticket_contra_un_ticket(db):
    supplier = _supplier()
    ticket = _ticket(supplier)
    otro_ticket = _ticket(supplier, "100000.00", code="000000044004")
    _abrir_libro()

    with pytest.raises(SupplierCompensationError) as error:
        SupplierCompensationService("admin").compensate(
            supplier=supplier,
            promissory_note=ticket,
            ticket=otro_ticket,
            amount=Decimal("1000.00"),
            compensation_date=date(2026, 12, 3),
        )

    assert "no es un pagaré" in str(error.value)


def test_no_se_puede_compensar_con_un_importe_cero(db):
    supplier = _supplier()
    ticket = _ticket(supplier)
    pagaré = _pagare(supplier)
    _abrir_libro()

    with pytest.raises(SupplierCompensationError):
        SupplierCompensationService("admin").compensate(
            supplier=supplier,
            promissory_note=pagaré,
            ticket=ticket,
            amount=Decimal("0.00"),
            compensation_date=date(2026, 12, 3),
        )


def test_la_compensacion_se_anula_y_el_pendiente_vuelve(db):
    supplier = _supplier()
    ticket = _ticket(supplier)
    pagaré = _pagare(supplier)
    _abrir_libro()
    antes = _posicion(supplier.id)
    servicio = SupplierCompensationService("admin")
    compensacion = servicio.compensate(
        supplier=supplier,
        promissory_note=pagaré,
        ticket=ticket,
        amount=Decimal("100000.00"),
        compensation_date=date(2026, 12, 3),
    )

    anulada = servicio.annull(
        compensacion, authorized_by=_user(), reason="Mal compensado"
    )

    assert anulada.status == SupplierCompensation.STATUS_ANNULLED
    assert not anulada.is_active
    # El pendiente vuelve a los dos documentos.
    assert SupplierLedgerService.document_pending(pagaré) == Decimal("300000.00")
    assert SupplierLedgerService.document_pending(ticket) == Decimal("500000.00")
    # Y la posicion vuelve a ser la de antes.
    despues = _posicion(supplier.id)
    assert despues.net == antes.net
    assert despues.payable == antes.payable
    assert despues.receivable == antes.receivable


def test_anular_dos_veces_no_duplica_los_movimientos(db):
    supplier = _supplier()
    ticket = _ticket(supplier)
    pagaré = _pagare(supplier)
    _abrir_libro()
    servicio = SupplierCompensationService("admin")
    compensacion = servicio.compensate(
        supplier=supplier,
        promissory_note=pagaré,
        ticket=ticket,
        amount=Decimal("100000.00"),
        compensation_date=date(2026, 12, 3),
    )
    admin = _user()
    servicio.annull(compensacion, authorized_by=admin, reason="Primera vez")

    with pytest.raises(SupplierCompensationError):
        servicio.annull(compensacion, authorized_by=admin, reason="Segunda vez")

    reversos = SupplierAccountMovement.select().where(
        SupplierAccountMovement.movement_type
        == SupplierAccountMovement.TYPE_COMPENSATION_REVERSAL
    ).count()
    assert reversos == 2


def test_un_pagare_con_compensacion_activa_no_se_puede_anular(db):
    """El pagaré que esta compensado no se anula: habria que anular antes la
    compensacion, para no dejar al ticket con un descuento sin respaldo."""
    supplier = _supplier()
    ticket = _ticket(supplier)
    pagaré = _pagare(supplier)
    _abrir_libro()
    SupplierCompensationService("admin").compensate(
        supplier=supplier,
        promissory_note=pagaré,
        ticket=ticket,
        amount=Decimal("100000.00"),
        compensation_date=date(2026, 12, 3),
    )

    from app.services.supplier_promissory_note_service import (
        SupplierPromissoryNoteError,
    )

    with pytest.raises(SupplierPromissoryNoteError) as error:
        SupplierPromissoryNoteService("admin", source=_FakeLegacy()).annull(
            pagaré, authorized_by=_user(), reason="Error de carga"
        )

    assert "compensacion" in str(error.value)


def test_la_compensacion_queda_auditada(db):
    from app.services.audit_service import AuditService

    supplier = _supplier()
    ticket = _ticket(supplier)
    pagaré = _pagare(supplier)
    _abrir_libro()

    compensacion = SupplierCompensationService("admin").compensate(
        supplier=supplier,
        promissory_note=pagaré,
        ticket=ticket,
        amount=Decimal("100000.00"),
        compensation_date=date(2026, 12, 3),
    )

    from app.models.audit import AuditLog

    registro = AuditLog.get(
        AuditLog.action == "compensar_pagare_ticket",
        AuditLog.record_ref == f"SupplierCompensation:{compensacion.id}",
    )
    assert registro is not None
    assert registro.new_value["amount"] == "100000.00"
    assert registro.new_value["supplier_id"] == supplier.id
    assert registro.new_value["promissory_note_code"] == pagaré.source_code
    assert registro.new_value["ticket_code"] == ticket.source_code
    assert AuditService is not None
