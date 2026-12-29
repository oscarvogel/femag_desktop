"""Tests del issue #1065: sincronizacion con femagfab y ajuste por cambios legacy.

Al reimportar, si el saldo de un documento importado cambio en el legacy, el
servicio actualiza el saldo en FEMAG y asienta un movimiento de libro por la
diferencia. Si el documento ya tiene consumo en FEMAG o el saldo legacy queda
fuera de rango, no toca nada y lo informa como conflicto.
"""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace
import threading
import time

import pytest

from app.importers.femagfab import (
    LegacySupplier,
    LegacySupplierPromissoryNote,
    LegacySupplierTicket,
)
from app.services.supplier_document_import_service import (
    LegacyDocumentChange,
    SupplierDocumentImportReport,
)
from app.services.supplier_import_service import SupplierImportReport

_QT_APP = None


def _app():
    global _QT_APP
    from PyQt5.QtWidgets import QApplication

    _QT_APP = QApplication.instance() or QApplication([])
    return _QT_APP


class _FakeSource:
    instance = "femagfab"
    configured = True

    def __init__(self, *, tickets=None, notes=None, fail=False):
        self.tickets = list(tickets or [])
        self.notes = list(notes or [])
        self.fail = fail
        self.fetch_calls: list[str] = []

    def fetch_suppliers(self):
        self.fetch_calls.append("suppliers")
        if self.fail:
            raise ConnectionError("Can't connect to MySQL server")
        return [
            LegacySupplier(code="0656", name="COOP NUEVA ARGENTINA", locality="", phone=""),
            LegacySupplier(code="0123", name="KLEM JORGE", locality="", phone=""),
        ]

    def fetch_supplier_tickets(self):
        self.fetch_calls.append("tickets")
        if self.fail:
            raise ConnectionError("Can't connect to MySQL server")
        return list(self.tickets)

    def fetch_supplier_promissory_notes(self):
        self.fetch_calls.append("notes")
        if self.fail:
            raise ConnectionError("Can't connect to MySQL server")
        return list(self.notes)

    def supplier_source_key(self, code):
        return f"femagfab:femagfab:proveedo:{code}"

    def document_source_key(self, kind, code):
        return f"femagfab:femagfab:{kind}:{code}"


def _ticket(comp="000000044143", supplier="0656", kg="1000", price="100000", balance=None):
    payable = Decimal(kg)
    precio = Decimal(price)
    if balance is None:
        balance = payable * precio / Decimal("1000")
    return LegacySupplierTicket(
        comp=comp,
        received_at=datetime(2027, 6, 2, 10, 0),
        supplier_code=supplier,
        product_code="01",
        payable_kg=payable,
        price_per_ton=precio,
        legacy_balance=Decimal(str(balance)),
    )


def _note(code="0616", supplier="0656", amount="80000", balance="50000"):
    return LegacySupplierPromissoryNote(
        code=code,
        supplier_code=supplier,
        issued_on="2026-04-28",
        amount=Decimal(amount),
        balance=Decimal(balance),
        concept="",
    )


def _user(username, profile):
    from app.services.auth_service import AuthService

    return AuthService().create_user(username, "clave", profile)


@pytest.fixture()
def admin(db):
    from app.services.permission_service import PermissionService

    PermissionService().seed_defaults()
    return _user("admin_legacy", "Administrador")


def _sync(source, user):
    from app.services.supplier_femagfab_sync_service import FemagFabSupplierSyncService

    return FemagFabSupplierSyncService(source=source).run(user=user)


def _replace_ticket_balance(source, comp, balance):
    source.tickets = [
        replace(ticket, legacy_balance=Decimal(str(balance)))
        if ticket.comp == comp
        else ticket
        for ticket in source.tickets
    ]


def _replace_note_balance(source, code, balance):
    source.notes = [
        replace(note, balance=Decimal(str(balance))) if note.code == code else note
        for note in source.notes
    ]


def _document(code):
    from app.models.suppliers import SupplierDocument

    return SupplierDocument.get(SupplierDocument.source_code == code)


def _nota_preexistente(supplier, source, code="0616", amount="80000", balance="50000"):
    """Pagare historico ya en FEMAG (#1123): se crea en base, no via import."""
    from app.models.suppliers import SupplierDocument

    return SupplierDocument.create(
        supplier=supplier,
        kind=SupplierDocument.KIND_PROMISSORY_NOTE,
        source_key=source.document_source_key("documentos", code),
        source_instance="femagfab",
        source_code=code,
        issued_at=date(2026, 4, 28),
        amount=Decimal(str(amount)),
        balance=Decimal(str(balance)),
        currency="ARS",
        source_hash=f"preexistente-{code}",
    )


def _ticket_preexistente(
    supplier,
    source,
    comp="000000044143",
    amount="100000",
    balance="100000",
    *,
    balance_corrected=False,
    issued_at=date(2026, 6, 2),
):
    """Ticket historico ya en FEMAG (#1123): se crea en base, no via import."""
    from app.models.suppliers import SupplierDocument

    return SupplierDocument.create(
        supplier=supplier,
        kind=SupplierDocument.KIND_TICKET,
        source_key=source.document_source_key("movi", comp),
        source_instance="femagfab",
        source_code=comp,
        issued_at=issued_at,
        amount=Decimal(str(amount)),
        balance=Decimal(str(balance)),
        currency="ARS",
        balance_corrected=balance_corrected,
        source_hash=f"preexistente-{comp}",
    )


def _proveedor(admin, source):
    """Corre la sincronizacion base y devuelve el productor del codigo 0656."""
    from app.models.suppliers import SupplierLegacyCode

    _sync(source, admin)
    ficha = SupplierLegacyCode.get(
        SupplierLegacyCode.source_key == source.supplier_source_key("0656")
    )
    return ficha.supplier


# ------------------------------------------------- detectar y ajustar saldos
def test_ticket_a_saldo_cero_ajusta_movimiento_libro_posicion_y_auditoria(admin):
    from app.models.audit import AuditLog
    from app.models.suppliers import (
        SupplierAccountMovement,
        SupplierPayment,
    )
    from app.models.treasury import CashMovement
    from app.services.supplier_ledger_service import (
        AUDIT_MODULE,
        SupplierLedgerService,
    )
    from app.services.supplier_position_service import (
        SupplierPositionFilters,
        SupplierPositionService,
    )

    source = _FakeSource(tickets=[_ticket(comp="000000044143", kg="1000", price="100000")])
    proveedor = _proveedor(admin, source)
    document = _ticket_preexistente(
        proveedor, source, "000000044143", "100000", "100000"
    )
    _sync(source, admin)  # abre el saldo inicial del documento existente
    assert document.balance == Decimal("100000.00")
    antes = SupplierPositionService().position(
        SupplierPositionFilters(only_with_balance=False)
    )
    assert antes.payable == Decimal("100000.00")
    assert SupplierAccountMovement.select().count() == 1

    _replace_ticket_balance(source, "000000044143", 0)
    result = _sync(source, admin)

    assert len(result.legacy_adjustments) == 1
    assert result.legacy_conflicts == []
    cambio = result.legacy_adjustments[0]
    assert cambio.status == LegacyDocumentChange.STATUS_ADJUSTED
    assert cambio.code == "000000044143"
    assert cambio.previous_balance == Decimal("100000.00")
    assert cambio.current_balance == Decimal("0.00")
    assert cambio.difference == Decimal("-100000.00")
    assert cambio.status_label == "Ajustado"

    document = _document("000000044143")
    assert document.balance == Decimal("0.00")
    assert SupplierLedgerService.document_pending(document) == Decimal("0.00")
    movimientos = list(
        SupplierAccountMovement.select().where(
            SupplierAccountMovement.movement_type
            == SupplierAccountMovement.TYPE_LEGACY_ADJUSTMENT
        )
    )
    assert len(movimientos) == 1
    movimiento = movimientos[0]
    assert movimiento.amount == Decimal("-100000.00")
    assert movimiento.source_ref == (
        f"SupplierDocument:{document.id}:legacy_adjustment:1"
    )
    assert movimiento.created_by == admin.username
    assert movimiento.currency == "ARS"
    assert movimiento.movement_date == date.today()
    assert "Ajuste por cambio en legacy" in movimiento.description
    assert "Ticket de materia prima" in movimiento.description
    assert "100000.00" in movimiento.observations
    assert "0.00" in movimiento.observations
    assert movimiento.payment_id is None
    assert SupplierLedgerService.balance(document.supplier) == Decimal("0.00")

    despues = SupplierPositionService().position(
        SupplierPositionFilters(only_with_balance=False)
    )
    assert despues.payable == Decimal("0.00")
    assert antes.payable - despues.payable == Decimal("100000.00")

    auditorias = list(
        AuditLog.select().where(AuditLog.action == "ajustar_saldo_legacy")
    )
    assert len(auditorias) == 1
    auditoria = auditorias[0]
    assert auditoria.user == admin.username
    assert auditoria.module == AUDIT_MODULE
    assert auditoria.record_ref == f"SupplierDocument:{document.id}"
    assert auditoria.new_value["document_code"] == "000000044143"
    assert auditoria.new_value["document_kind"] == "raw_material_ticket"
    assert auditoria.new_value["previous_balance"] == "100000.00"
    assert auditoria.new_value["new_balance"] == "0.00"
    assert auditoria.new_value["difference"] == "-100000.00"

    importacion = (
        AuditLog.select()
        .where(AuditLog.action == "importar_femagfab")
        .order_by(AuditLog.id.desc())
        .first()
    )
    assert importacion.new_value["legacy_adjustments"] == 1
    assert importacion.new_value["legacy_conflicts"] == 0

    lineas = result.summary_lines()
    assert "Cambios en el legacy: 1 ajustados, 0 con conflicto." in lineas
    assert all("Cambios en el legacy después del import" not in linea for linea in lineas)
    assert CashMovement.select().count() == 0
    assert SupplierPayment.select().count() == 0


def test_ticket_y_pagare_parciales_actualizan_saldo_con_signo_correcto(admin):
    from app.models.suppliers import SupplierAccountMovement
    from app.services.supplier_ledger_service import SupplierLedgerService
    from app.services.supplier_position_service import (
        SupplierPositionFilters,
        SupplierPositionService,
    )

    source = _FakeSource(
        tickets=[_ticket(comp="000000044143", kg="1000", price="100000")],
        notes=[_note(code="0616", amount="80000", balance="50000")],
    )
    proveedor = _proveedor(admin, source)
    ticket = _ticket_preexistente(
        proveedor, source, "000000044143", "100000", "100000"
    )
    # El pagare del legacy ya no se importa (#1123): el historico se crea en
    # base y la reconciliacion (#1065) lo sigue ajustando igual.
    nota = _nota_preexistente(proveedor, source)
    _sync(source, admin)  # abre el saldo inicial de los documentos existentes

    # Baja el ticket y se paga todo el pagare en el legacy.
    _replace_ticket_balance(source, "000000044143", 40000)
    _replace_note_balance(source, "0616", 0)
    result = _sync(source, admin)
    por_codigo = {cambio.code: cambio for cambio in result.legacy_adjustments}
    assert set(por_codigo) == {"000000044143", "0616"}
    assert por_codigo["000000044143"].difference == Decimal("-60000.00")
    assert por_codigo["0616"].difference == Decimal("-50000.00")

    ticket = _document("000000044143")
    nota = _document("0616")
    assert ticket.balance == Decimal("40000.00")
    assert nota.balance == Decimal("0.00")
    movimientos = {
        movimiento.document_id: movimiento
        for movimiento in SupplierAccountMovement.select().where(
            SupplierAccountMovement.movement_type
            == SupplierAccountMovement.TYPE_LEGACY_ADJUSTMENT
        )
    }
    assert movimientos[ticket.id].amount == Decimal("-60000.00")
    assert movimientos[nota.id].amount == Decimal("50000.00")

    posicion = SupplierPositionService().position(
        SupplierPositionFilters(only_with_balance=False)
    )
    assert posicion.payable == Decimal("40000.00")
    assert posicion.receivable == Decimal("0.00")
    assert SupplierLedgerService.balance(ticket.supplier) == posicion.net == Decimal(
        "40000.00"
    )

    # Ahora sube el ticket y el pagare vuelve a tener saldo parcial.
    _replace_ticket_balance(source, "000000044143", 90000)
    _replace_note_balance(source, "0616", 70000)
    result = _sync(source, admin)
    por_codigo = {cambio.code: cambio for cambio in result.legacy_adjustments}
    assert por_codigo["000000044143"].difference == Decimal("50000.00")
    assert por_codigo["0616"].difference == Decimal("70000.00")

    ticket = _document("000000044143")
    nota = _document("0616")
    assert ticket.balance == Decimal("90000.00")
    assert nota.balance == Decimal("70000.00")
    movimientos = list(
        SupplierAccountMovement.select()
        .where(
            SupplierAccountMovement.movement_type
            == SupplierAccountMovement.TYPE_LEGACY_ADJUSTMENT
        )
        .order_by(SupplierAccountMovement.id)
    )
    ultimos = {}
    for movimiento in movimientos:
        ultimos[movimiento.document_id] = movimiento
    assert ultimos[ticket.id].amount == Decimal("50000.00")
    assert ultimos[ticket.id].source_ref.endswith(":legacy_adjustment:2")
    assert ultimos[nota.id].amount == Decimal("-70000.00")
    assert ultimos[nota.id].source_ref.endswith(":legacy_adjustment:2")

    posicion = SupplierPositionService().position(
        SupplierPositionFilters(only_with_balance=False)
    )
    assert posicion.payable == Decimal("90000.00")
    assert posicion.receivable == Decimal("70000.00")
    assert SupplierLedgerService.balance(ticket.supplier) == posicion.net == Decimal(
        "20000.00"
    )


def test_ticket_balance_corrected_no_ajusta_hasta_cambiar_y_luego_es_idempotente(admin):
    from app.models.suppliers import SupplierAccountMovement

    source = _FakeSource(
        tickets=[
            # SALDO = PRECIO: vicio conocido, al importar el saldo es el recalculado.
            _ticket(comp="000000044147", kg="1500", price="100000", balance="100000")
        ]
    )
    proveedor = _proveedor(admin, source)
    document = _ticket_preexistente(
        proveedor,
        source,
        "000000044147",
        "150000",
        "150000",
        balance_corrected=True,
    )
    _sync(source, admin)  # abre el saldo inicial del documento existente
    assert document.balance == Decimal("150000.00")
    assert document.balance_corrected is True

    # Si el legacy sigue con el precio en el SALDO, no hubo cambio.
    assert _sync(source, admin).legacy_changes == []
    document = _document("000000044147")
    assert document.balance == Decimal("150000.00")
    assert document.balance_corrected is True
    assert SupplierAccountMovement.select().count() == 1

    _replace_ticket_balance(source, "000000044147", 0)
    result = _sync(source, admin)
    assert len(result.legacy_adjustments) == 1
    assert result.legacy_adjustments[0].difference == Decimal("-150000.00")
    document = _document("000000044147")
    assert document.balance == Decimal("0.00")
    assert document.balance_corrected is False
    movimiento = SupplierAccountMovement.get(
        SupplierAccountMovement.movement_type
        == SupplierAccountMovement.TYPE_LEGACY_ADJUSTMENT
    )
    assert movimiento.amount == Decimal("-150000.00")
    assert SupplierAccountMovement.select().count() == 2

    # Otra sincronizacion con el mismo legacy no repite nada.
    assert _sync(source, admin).legacy_changes == []
    assert SupplierAccountMovement.select().count() == 2


def _register_payment(supplier, document, amount, username):
    from app.models.suppliers import SupplierPayment
    from app.services.supplier_ledger_service import (
        AllocationRequest,
        SupplierLedgerService,
    )

    return SupplierLedgerService(username).register_payment(
        supplier=supplier,
        amount=Decimal(str(amount)),
        method=SupplierPayment.METHOD_CASH,
        allocations=[
            AllocationRequest(document=document, amount=Decimal(str(amount)))
        ],
    )


def test_conflicto_por_pago_activo_en_femag_no_toca_saldo_ni_crea_movimiento(admin):
    from app.models.suppliers import SupplierAccountMovement
    from app.models.treasury import CashMovement

    source = _FakeSource(tickets=[_ticket(comp="000000044143", kg="1000", price="100000")])
    proveedor = _proveedor(admin, source)
    document = _ticket_preexistente(
        proveedor, source, "000000044143", "100000", "100000"
    )
    _sync(source, admin)  # abre el saldo inicial del documento existente
    _register_payment(document.supplier, document, "30000", admin.username)
    movimientos_antes = SupplierAccountMovement.select().count()
    caja_antes = CashMovement.select().count()

    _replace_ticket_balance(source, "000000044143", 0)
    result = _sync(source, admin)

    assert result.legacy_adjustments == []
    assert len(result.legacy_conflicts) == 1
    conflicto = result.legacy_conflicts[0]
    assert conflicto.code == "000000044143"
    assert conflicto.status == LegacyDocumentChange.STATUS_CONFLICT
    assert "pagos" in conflicto.reason
    assert "doble pago" in conflicto.reason
    assert conflicto.status_label.startswith("Conflicto:")
    document = _document("000000044143")
    assert document.balance == Decimal("100000.00")
    assert SupplierAccountMovement.select().count() == movimientos_antes
    assert CashMovement.select().count() == caja_antes == 0
    assert "Cambios en el legacy: 0 ajustados, 1 con conflicto." in result.summary_lines()


def test_conflicto_por_compensacion_activa_no_toca_saldo_ni_crea_movimiento(admin):
    from app.models.suppliers import SupplierAccountMovement, SupplierCompensation

    source = _FakeSource(
        tickets=[_ticket(comp="000000044143", kg="1000", price="100000")],
        notes=[_note(code="0616", amount="80000", balance="50000")],
    )
    proveedor = _proveedor(admin, source)
    ticket = _ticket_preexistente(
        proveedor, source, "000000044143", "100000", "100000"
    )
    # Pagare preexistente en base (#1123), no importado por la sync.
    nota = _nota_preexistente(proveedor, source)
    _sync(source, admin)  # abre el saldo inicial de los documentos existentes
    SupplierCompensation.create(
        supplier=ticket.supplier,
        promissory_note=nota,
        ticket=ticket,
        amount=Decimal("10000"),
        compensation_date=date.today(),
        created_by=admin.username,
    )
    movimientos_antes = SupplierAccountMovement.select().count()

    _replace_ticket_balance(source, "000000044143", 0)
    result = _sync(source, admin)

    assert result.legacy_adjustments == []
    assert len(result.legacy_conflicts) == 1
    assert "compensaciones" in result.legacy_conflicts[0].reason
    ticket = _document("000000044143")
    assert ticket.balance == Decimal("100000.00")
    assert SupplierAccountMovement.select().count() == movimientos_antes


def test_conflicto_por_retencion_activa_no_toca_saldo_ni_crea_movimiento(admin):
    from app.models.suppliers import SupplierAccountMovement, SupplierDiscount

    source = _FakeSource(tickets=[_ticket(comp="000000044143", kg="1000", price="100000")])
    proveedor = _proveedor(admin, source)
    ticket = _ticket_preexistente(
        proveedor, source, "000000044143", "100000", "100000"
    )
    _sync(source, admin)  # abre el saldo inicial del documento existente
    SupplierDiscount.create(
        supplier=ticket.supplier,
        ticket=ticket,
        amount=Decimal("10000"),
        currency="ARS",
        discount_date=date.today(),
        reason="Prueba",
        created_by=admin.username,
    )
    movimientos_antes = SupplierAccountMovement.select().count()

    _replace_ticket_balance(source, "000000044143", 0)
    result = _sync(source, admin)

    assert result.legacy_adjustments == []
    assert len(result.legacy_conflicts) == 1
    assert "retenciones" in result.legacy_conflicts[0].reason
    ticket = _document("000000044143")
    assert ticket.balance == Decimal("100000.00")
    assert SupplierAccountMovement.select().count() == movimientos_antes


def test_conflicto_por_saldo_fuera_de_rango_no_modifica_nada(admin):
    from app.models.suppliers import SupplierAccountMovement

    source = _FakeSource(
        tickets=[
            _ticket(comp="000000044143", kg="1000", price="100000"),
            # Corregido al importar; si cambia a un valor mayor al importe, es
            # conflicto fuera de rango (el precio por tonelada ya no aplica).
            _ticket(comp="000000044147", kg="1500", price="100000", balance="100000"),
        ],
        notes=[_note(code="0616", amount="80000", balance="50000")],
    )
    proveedor = _proveedor(admin, source)
    _ticket_preexistente(proveedor, source, "000000044143", "100000", "100000")
    _ticket_preexistente(
        proveedor,
        source,
        "000000044147",
        "150000",
        "150000",
        balance_corrected=True,
    )
    # Pagare preexistente en base (#1123), no importado por la sync.
    _nota_preexistente(proveedor, source)
    _sync(source, admin)  # abre el saldo inicial de los documentos existentes
    movimientos_antes = SupplierAccountMovement.select().count()

    _replace_ticket_balance(source, "000000044143", "-5000")
    _replace_ticket_balance(source, "000000044147", "200000")
    _replace_note_balance(source, "0616", "90000")
    result = _sync(source, admin)

    assert result.legacy_adjustments == []
    assert len(result.legacy_conflicts) == 3
    for conflicto in result.legacy_conflicts:
        assert "fuera de rango" in conflicto.reason
    assert _document("000000044143").balance == Decimal("100000.00")
    assert _document("000000044147").balance == Decimal("150000.00")
    assert _document("000000044147").balance_corrected is True
    assert _document("0616").balance == Decimal("50000.00")
    assert SupplierAccountMovement.select().count() == movimientos_antes


def test_los_documentos_nativos_nunca_se_ajustan(admin):
    from app.models.suppliers import Supplier, SupplierAccountMovement, SupplierDocument

    source = _FakeSource(
        tickets=[_ticket(comp="000000044143", kg="1000", price="100000")]
    )
    proveedor = _proveedor(admin, source)
    nativo = SupplierDocument.create(
        supplier=proveedor,
        kind=SupplierDocument.KIND_PROMISSORY_NOTE,
        source_key=source.document_source_key("documentos", "9999"),
        source_instance=SupplierDocument.SOURCE_INSTANCE_NATIVE,
        source_code="9999",
        issued_at=date(2026, 5, 1),
        amount=Decimal("25000"),
        balance=Decimal("25000"),
        source_hash="nativo",
    )
    source.notes = [_note(code="9999", amount="25000", balance=0)]
    result = _sync(source, admin)

    assert result.legacy_changes == []
    nativo = SupplierDocument.get_by_id(nativo.id)
    assert nativo.balance == Decimal("25000.00")
    assert SupplierAccountMovement.select().where(
        SupplierAccountMovement.movement_type
        == SupplierAccountMovement.TYPE_LEGACY_ADJUSTMENT
    ).count() == 0


def test_segunda_sincronizacion_idempotente_y_cambio_posterior_usa_siguiente_ref(admin):
    from app.models.suppliers import SupplierAccountMovement

    source = _FakeSource(tickets=[_ticket(comp="000000044143", kg="1000", price="100000")])
    proveedor = _proveedor(admin, source)
    document = _ticket_preexistente(
        proveedor, source, "000000044143", "100000", "100000"
    )
    _sync(source, admin)  # abre el saldo inicial del documento existente

    _replace_ticket_balance(source, "000000044143", 0)
    primero = _sync(source, admin)
    assert len(primero.legacy_adjustments) == 1
    assert SupplierAccountMovement.select().count() == 2
    ref1 = SupplierAccountMovement.get(
        SupplierAccountMovement.movement_type
        == SupplierAccountMovement.TYPE_LEGACY_ADJUSTMENT
    ).source_ref
    assert ref1 == f"SupplierDocument:{document.id}:legacy_adjustment:1"

    segundo = _sync(source, admin)
    assert segundo.legacy_changes == []
    assert SupplierAccountMovement.select().count() == 2

    _replace_ticket_balance(source, "000000044143", 20000)
    tercero = _sync(source, admin)
    assert len(tercero.legacy_adjustments) == 1
    assert tercero.legacy_adjustments[0].difference == Decimal("20000.00")
    document = _document("000000044143")
    assert document.balance == Decimal("20000.00")
    movimientos = list(
        SupplierAccountMovement.select()
        .where(
            SupplierAccountMovement.movement_type
            == SupplierAccountMovement.TYPE_LEGACY_ADJUSTMENT
        )
        .order_by(SupplierAccountMovement.id)
    )
    assert [mov.source_ref for mov in movimientos] == [
        f"SupplierDocument:{document.id}:legacy_adjustment:1",
        f"SupplierDocument:{document.id}:legacy_adjustment:2",
    ]
    assert [mov.amount for mov in movimientos] == [
        Decimal("-100000.00"),
        Decimal("20000.00"),
    ]


def test_un_ticket_nuevo_del_legacy_no_se_importa(admin):
    """#1123: el ticket que no existia en FEMAG no se importa ni se ajusta."""
    from app.models.suppliers import SupplierDocument

    source = _FakeSource(
        tickets=[_ticket(comp="000000044143", kg="1000", price="100000")]
    )
    proveedor = _proveedor(admin, source)
    _ticket_preexistente(proveedor, source, "000000044143", "100000", "100000")
    _sync(source, admin)  # abre el saldo inicial del documento existente
    _replace_ticket_balance(source, "000000044143", 0)
    source.tickets.append(_ticket(comp="000000044144", kg="1000", price="50000"))

    result = _sync(source, admin)

    assert [cambio.code for cambio in result.legacy_adjustments] == [
        "000000044143"
    ]
    assert result.documents.already_imported == 1
    assert result.documents.skipped_tickets == 1
    assert result.documents.skipped_tickets_amount == Decimal("50000")
    assert (
        SupplierDocument.get_or_none(
            SupplierDocument.source_key
            == source.document_source_key("movi", "000000044144")
        )
        is None
    )
    assert _document("000000044143").balance == Decimal("0.00")


def test_femagfab_solo_se_lee_y_no_se_crea_movimiento_de_tesoreria(admin):
    from app.models.treasury import CashMovement

    class _SoloLectura(_FakeSource):
        def __getattr__(self, name):
            if name.startswith(("write", "insert", "update", "delete", "save")):
                raise AssertionError(f"femagfab solo lectura: {name}")
            raise AttributeError(name)

    source = _SoloLectura(
        tickets=[_ticket(comp="000000044143", kg="1000", price="100000")]
    )
    proveedor = _proveedor(admin, source)
    _ticket_preexistente(proveedor, source, "000000044143", "100000", "100000")
    _sync(source, admin)  # abre el saldo inicial del documento existente
    _replace_ticket_balance(source, "000000044143", 0)
    result = _sync(source, admin)

    assert result.legacy_adjustments
    assert source.fetch_calls.count("tickets") == 3
    assert source.fetch_calls.count("notes") == 3
    assert CashMovement.select().count() == 0


# --------------------------------------------------------------- UI sync
class _FakeSyncService:
    def __init__(self, *, result=None, error=None, delay=0.0, configured=True):
        self.result = result
        self.error = error
        self.delay = delay
        self.calls = 0
        self.source = SimpleNamespace(configured=configured)

    def run(self, *, user):
        self.calls += 1
        if self.delay:
            time.sleep(self.delay)
        if self.error is not None:
            raise self.error
        return self.result


def _fake_result(changes=None):
    from app.services.supplier_femagfab_sync_service import SupplierSyncResult

    return SupplierSyncResult(
        suppliers=SupplierImportReport(),
        documents=SupplierDocumentImportReport(),
        openings_created=0,
        legacy_changes=list(changes or []),
    )


def _change(
    document_id=1,
    *,
    status=LegacyDocumentChange.STATUS_ADJUSTED,
    reason="",
):
    return LegacyDocumentChange(
        document_id=document_id,
        supplier_id=1,
        supplier_name="COOP NUEVA ARGENTINA",
        kind="raw_material_ticket",
        kind_label="Ticket de materia prima",
        code="000000044143",
        issued_at=date(2026, 6, 2),
        previous_balance=Decimal("100000.00"),
        current_balance=Decimal("0.00"),
        difference=Decimal("-100000.00"),
        status=status,
        reason=reason,
        detail="Saldo anterior en FEMAG $ 100000.00; saldo actual en legacy $ 0.00.",
    )


def _conflict_change(document_id=2):
    return _change(
        document_id,
        status=LegacyDocumentChange.STATUS_CONFLICT,
        reason="tiene pagos activos en FEMAG (posible doble pago)",
    )


def _wait(predicate, timeout=3.0):
    app = _app()
    deadline = time.time() + timeout
    while time.time() < deadline:
        app.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    app.processEvents()
    return predicate()


def test_al_abrir_con_permiso_sincroniza_en_segundo_plano_y_avisa(admin, monkeypatch):
    from app.ui.supplier_ledger import SupplierLedgerPage

    _app()
    service = _FakeSyncService(result=_fake_result([_change()]), delay=0.05)
    page = SupplierLedgerPage(user=admin, current_username=admin.username)
    monkeypatch.setattr(page, "_make_sync_service", lambda: service)
    page.show()
    _app().processEvents()

    assert page.sync_status_label.text() == "Sincronizando con femagfab…"
    assert _wait(lambda: not page.sync_status_label.isVisible())
    assert service.calls == 1
    assert page.legacy_notice_button.isVisible()
    assert page.legacy_notice_button.text() == (
        "Reimportación: se ajustaron 1 saldo(s) por cambios en el legacy"
    )
    page.close()


def test_al_abrir_sin_permiso_no_intenta_sincronizar(admin, monkeypatch):
    from app.models.suppliers import Supplier
    from app.ui.supplier_ledger import SupplierLedgerPage

    _app()
    secretaria = _user("secretaria_sync_1065", "Secretaría")
    service = _FakeSyncService(result=_fake_result([_change()]))
    page = SupplierLedgerPage(user=secretaria, current_username=secretaria.username)
    monkeypatch.setattr(page, "_make_sync_service", lambda: service)
    page.show()
    _app().processEvents()
    assert service.calls == 0
    assert page.sync_status_label.isHidden()
    assert not page.legacy_notice_button.isVisible()
    assert Supplier.select().count() == 0
    page.close()


def test_sin_femagfab_configurado_no_intenta_sincronizar(admin, monkeypatch):
    from app.ui.supplier_ledger import SupplierLedgerPage

    _app()
    service = _FakeSyncService(result=_fake_result(), configured=False)
    page = SupplierLedgerPage(user=admin, current_username=admin.username)
    monkeypatch.setattr(page, "_make_sync_service", lambda: service)
    page.show()
    _app().processEvents()
    assert service.calls == 0
    assert page.sync_status_label.isHidden()
    page.close()


def test_si_femagfab_falla_la_pantalla_abre_con_aviso(admin, monkeypatch):
    from app.services.supplier_femagfab_sync_service import SupplierSyncError
    from app.ui.supplier_ledger import SupplierLedgerPage

    _app()
    service = _FakeSyncService(error=SupplierSyncError("No se pudo leer femagfab: caida"))
    page = SupplierLedgerPage(user=admin, current_username=admin.username)
    monkeypatch.setattr(page, "_make_sync_service", lambda: service)
    page.show()
    assert _wait(
        lambda: "No se pudo sincronizar con femagfab" in page.sync_feedback.message
    )
    assert service.calls == 1
    assert page.sync_status_label.isHidden()
    assert not page.legacy_notice_button.isVisible()
    assert page.position_table.rowCount() == 0
    assert page._last_auto_sync_success_at is None
    page.close()


def test_si_femagfab_tarda_mas_del_timeout_avisa_sin_bloquear(admin, monkeypatch):
    from app.ui import supplier_ledger
    from app.ui.supplier_ledger import SupplierLedgerPage

    _app()
    monkeypatch.setattr(supplier_ledger, "AUTO_SYNC_TIMEOUT_MS", 40)
    service = _FakeSyncService(result=_fake_result(), delay=0.25)
    page = SupplierLedgerPage(user=admin, current_username=admin.username)
    monkeypatch.setattr(page, "_make_sync_service", lambda: service)
    page.show()
    assert _wait(lambda: "está tardando" in page.sync_feedback.message)
    assert "sigue en segundo plano" in page.sync_feedback.message
    assert page.sync_status_label.isHidden()
    # El worker sigue vivo y su resultado tardio se aplica al terminar (#1070).
    assert page._auto_sync_worker is not None
    assert page._auto_sync_token is not None
    assert _wait(lambda: page._auto_sync_worker is None, timeout=2.0)
    assert page.sync_feedback.message == ""
    assert page._last_auto_sync_success_at is not None
    page.close()


def test_intervalo_minimo_entre_sincronizaciones_automaticas(admin, monkeypatch):
    from app.ui import supplier_ledger
    from app.ui.supplier_ledger import SupplierLedgerPage

    _app()
    reloj = [1000.0]
    monkeypatch.setattr(supplier_ledger, "_monotonic_now", lambda: reloj[0])
    service = _FakeSyncService(result=_fake_result())
    page = SupplierLedgerPage(user=admin, current_username=admin.username)
    monkeypatch.setattr(page, "_make_sync_service", lambda: service)

    page.show()
    assert _wait(lambda: service.calls == 1 and page._auto_sync_worker is None)
    page.hide()
    page.show()
    _app().processEvents()
    assert service.calls == 1
    assert page._auto_sync_worker is None

    reloj[0] += supplier_ledger.AUTO_SYNC_MIN_INTERVAL_S + 1
    page.hide()
    page.show()
    assert _wait(lambda: service.calls == 2 and page._auto_sync_worker is None)
    page.close()


def test_una_falla_no_cuenta_para_el_intervalo_minimo(admin, monkeypatch):
    from app.services.supplier_femagfab_sync_service import SupplierSyncError
    from app.ui import supplier_ledger
    from app.ui.supplier_ledger import SupplierLedgerPage

    _app()
    reloj = [2000.0]
    monkeypatch.setattr(supplier_ledger, "_monotonic_now", lambda: reloj[0])
    service = _FakeSyncService(error=SupplierSyncError("caida"))
    page = SupplierLedgerPage(user=admin, current_username=admin.username)
    monkeypatch.setattr(page, "_make_sync_service", lambda: service)

    page.show()
    assert _wait(lambda: service.calls == 1 and page._auto_sync_worker is None)
    page.hide()
    page.show()
    assert _wait(lambda: service.calls == 2 and page._auto_sync_worker is None)
    page.close()


def test_aviso_abre_dialogo_con_ajustes_y_conflictos(admin, monkeypatch):
    from PyQt5.QtWidgets import (
        QAbstractItemView,
        QDialog,
        QLabel,
        QPushButton,
    )
    from app.ui.supplier_ledger import SupplierLedgerPage
    from app.ui.supplier_legacy_changes_dialog import SupplierLegacyChangesDialog

    _app()
    page = SupplierLedgerPage(user=admin, current_username=admin.username)
    page.auto_sync_enabled = False
    page._apply_sync_result(_fake_result([_change(), _conflict_change()]))
    assert not page.legacy_notice_button.isHidden()
    assert page.legacy_notice_button.text() == (
        "Reimportación: se ajustaron 1 saldo(s) por cambios en el legacy; "
        "1 documento(s) con conflicto para revisar"
    )

    dialog = SupplierLegacyChangesDialog([_change(), _conflict_change()])
    assert dialog.changes_table.rowCount() == 2
    assert dialog.changes_table.item(0, 0).text() == "COOP NUEVA ARGENTINA"
    assert dialog.changes_table.item(0, 7).text() == "Ajustado"
    assert dialog.changes_table.item(1, 7).text().startswith("Conflicto:")
    assert "pagos" in dialog.changes_table.item(1, 7).text()
    assert dialog.changes_table.editTriggers() == QAbstractItemView.NoEditTriggers
    buttons = dialog.findChildren(QPushButton)
    assert [button.text() for button in buttons] == ["Cerrar"]
    textos = " ".join(label.text() for label in dialog.findChildren(QLabel))
    assert "movimiento de libro" in textos
    assert "Administración" in textos

    monkeypatch.setattr(dialog, "exec_", lambda: QDialog.Accepted)
    recibidos = []

    def fake_make(changes):
        recibidos.extend(changes)
        return dialog

    monkeypatch.setattr(page, "_make_legacy_dialog", fake_make)
    abierto = page.open_legacy_dialog()
    assert abierto is dialog
    assert len(recibidos) == 2
    assert recibidos[0].code == "000000044143"
    page.close()
    dialog.close()


def test_el_dialogo_explica_ajustes_y_conflictos(db):
    from PyQt5.QtWidgets import QLabel
    from app.ui.supplier_legacy_changes_dialog import SupplierLegacyChangesDialog

    _app()
    dialog = SupplierLegacyChangesDialog([_change(), _conflict_change()])
    textos = " ".join(label.text() for label in dialog.findChildren(QLabel))
    assert "Los ajustes se aplicaron automáticamente con un movimiento de libro" in textos
    assert "Los conflictos no se tocaron y se revisan con Administración" in textos
    assert "solo informativa" in textos
    assert "Saldo anterior en FEMAG" in dialog.HEADERS
    assert "Saldo actual en legacy" in dialog.HEADERS
    assert "Estado" in dialog.HEADERS
    dialog.close()


def test_el_dialogo_muestra_los_encabezados_completos_al_tamano_por_defecto(db):
    from app.ui.supplier_legacy_changes_dialog import SupplierLegacyChangesDialog

    from app.ui import theme as theme_module

    app = _app()
    # Se mide como lo ve el operador: con la hoja de estilos de la aplicacion
    # (encabezados en negrita y con padding) y el dialogo ya mostrado.
    for theme in (theme_module.Theme.LIGHT, theme_module.Theme.DARK):
        dialog = SupplierLegacyChangesDialog([_change(), _conflict_change()])
        dialog.setStyleSheet(theme_module.stylesheet_for(theme))
        dialog.show()
        app.processEvents()
        table = dialog.changes_table
        header = table.horizontalHeader()
        metrics = header.fontMetrics()
        for column, title in enumerate(dialog.HEADERS):
            # El ancho de cada columna alcanza para su encabezado completo.
            assert table.columnWidth(column) >= metrics.horizontalAdvance(title), (
                theme,
                title,
            )
            if column > 0:
                needed = max(
                    header.sectionSizeHint(column),
                    table.sizeHintForColumn(column),
                )
                assert table.columnWidth(column) >= needed, (theme, title)
        # Productor nunca queda por debajo del minimo; el nombre completo
        # queda en el tooltip.
        assert table.columnWidth(0) >= header.minimumSectionSize(), theme
        assert table.item(0, 0).toolTip() == "COOP NUEVA ARGENTINA"
        # El tamaño inicial sigue entrando en una pantalla de 1366x768.
        assert dialog.width() <= 1366
        assert dialog.height() <= 768
        dialog.close()


def test_el_worker_cierra_la_conexion_peewee_del_hilo(db):
    from app.models.suppliers import SupplierDocument
    from app.ui import supplier_ledger

    database = SupplierDocument._meta.database
    resultado = {}

    def trabajo():
        database.connect(reuse_if_open=True)
        database.execute_sql("SELECT 1")
        resultado["antes"] = not database.is_closed()
        supplier_ledger._close_worker_database_connection()
        resultado["despues"] = database.is_closed()

    hilo = threading.Thread(target=trabajo)
    hilo.start()
    hilo.join(timeout=5)

    assert not hilo.is_alive()
    assert resultado == {"antes": True, "despues": True}
    # La conexion del hilo principal no se toca.
    assert not database.is_closed()
