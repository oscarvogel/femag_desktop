"""Tests de la revision de documentos de femagfab sin importarlos (#1123)."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import datetime
from decimal import Decimal

from app.importers.femagfab import (
    LegacySupplierPromissoryNote,
    LegacySupplierTicket,
)
from app.services.supplier_document_import_service import (
    SupplierDocumentImportService,
)


class _FakeSource:
    instance = "femagfab"

    def __init__(self, tickets=None, notes=None):
        self.tickets = list(tickets or [])
        self.notes = list(notes or [])

    def fetch_supplier_tickets(self):
        return list(self.tickets)

    def fetch_supplier_promissory_notes(self):
        return list(self.notes)

    def supplier_source_key(self, code):
        return f"femagfab:femagfab:proveedo:{code}"

    def document_source_key(self, kind, code):
        return f"femagfab:femagfab:{kind}:{code}"


def ticket(
    comp="000000044143",
    supplier="0656",
    received=datetime(2027, 3, 2, 10, 38),
    kg="1574",
    price="190000",
    balance=None,
    product="01",
):
    payable = Decimal(kg)
    precio = Decimal(price)
    if balance is None:
        balance = payable * precio / Decimal("1000")
    return LegacySupplierTicket(
        comp=comp,
        received_at=received,
        supplier_code=supplier,
        product_code=product,
        payable_kg=payable,
        price_per_ton=precio,
        legacy_balance=Decimal(str(balance)),
    )


def note(code="0616", supplier="0656", issued="2026-04-28", amount="8000000", balance="5700000"):
    return LegacySupplierPromissoryNote(
        code=code,
        supplier_code=supplier,
        issued_on=issued,
        amount=Decimal(amount),
        balance=Decimal(balance),
        concept="",
    )


def _crear_maestro_real(db):
    """Crea el maestro de un proveedor concreto sin pasar por el importador."""
    from app.models.suppliers import Supplier, SupplierLegacyCode

    persona = Supplier.create(name="COOP NUEVA ARGENTINA", normalized_name="COOP NUEVA ARGENTINA")
    SupplierLegacyCode.create(
        supplier=persona,
        source_instance="femagfab",
        code="0656",
        source_key="femagfab:femagfab:proveedo:0656",
        name=persona.name,
    )
    return persona


def _documento_existente(
    supplier,
    *,
    kind,
    code,
    amount="299060.00",
    balance="123456.00",
    balance_corrected=False,
):
    from app.models.suppliers import SupplierDocument

    return SupplierDocument.create(
        supplier=supplier,
        kind=kind,
        source_key=f"femagfab:femagfab:{'movi' if kind == SupplierDocument.KIND_TICKET else 'documentos'}:{code}",
        source_instance="femagfab",
        source_code=code,
        issued_at=datetime(2026, 3, 2).date(),
        amount=Decimal(amount),
        balance=Decimal(balance),
        currency="ARS",
        balance_corrected=balance_corrected,
        source_hash="previo",
    )


def test_no_importa_ningun_ticket_ni_pagare(db):
    """#1123: la sincronizacion solo cuenta; no crea documentos ni exclusiones."""
    from app.models.suppliers import SupplierDocument, SupplierDocumentExclusion

    _crear_maestro_real(db)
    service = SupplierDocumentImportService(
        source=_FakeSource(
            tickets=[ticket()],
            notes=[note()],
        )
    )
    report = service.import_documents()

    assert report.skipped_tickets == 1
    assert report.skipped_tickets_amount == Decimal("299060.00")
    assert report.skipped_notes_manual_load == 1
    assert report.skipped_notes_manual_load_amount == Decimal("5700000")
    assert report.already_imported == 0
    assert SupplierDocument.select().count() == 0
    assert SupplierDocumentExclusion.select().count() == 0


def test_ticket_ya_existente_cuenta_como_already_imported_y_no_se_toca(db):
    from app.models.suppliers import SupplierDocument

    persona = _crear_maestro_real(db)
    existente = _documento_existente(
        persona, kind=SupplierDocument.KIND_TICKET, code="000000044143"
    )
    service = SupplierDocumentImportService(
        source=_FakeSource(tickets=[ticket(received=datetime(2027, 3, 2, 10, 38))])
    )
    report = service.import_documents()

    assert report.already_imported == 1
    assert report.skipped_tickets == 0
    assert report.skipped_tickets_amount == Decimal("0")
    guardado = SupplierDocument.get_by_id(existente.id)
    assert guardado.balance == Decimal("123456.00")
    assert guardado.balance_corrected is False


def test_pagare_ya_existente_cuenta_como_already_imported(db):
    from app.models.suppliers import SupplierDocument

    persona = _crear_maestro_real(db)
    _documento_existente(
        persona,
        kind=SupplierDocument.KIND_PROMISSORY_NOTE,
        code="0616",
        amount="8000000.00",
        balance="5000000.00",
    )
    service = SupplierDocumentImportService(source=_FakeSource(notes=[note()]))
    report = service.import_documents()

    assert report.already_imported == 1
    assert report.skipped_notes_manual_load == 0
    assert report.skipped_notes_manual_load_amount == Decimal("0")


def test_no_importa_ningun_ticket_aunque_tenga_fecha_2027_kilos_o_proveedor(db):
    """El corte 2027 de #1068 ya no existe: ningun ticket se importa."""
    from app.models.suppliers import SupplierDocument, SupplierDocumentExclusion

    _crear_maestro_real(db)
    tickets = [
        ticket(comp="000000044143", received=datetime(2027, 3, 2, 10, 0)),
        ticket(comp="000000044150", kg="0", price="165000", balance="165000"),
        ticket(comp="000000044151", supplier="0000"),
        ticket(comp="000000044152", received=datetime(2002, 1, 1)),
        ticket(comp="000000044153", balance="0"),
    ]
    service = SupplierDocumentImportService(source=_FakeSource(tickets=tickets))
    report = service.import_documents()

    assert report.skipped_tickets == 5
    # La suma es de los saldos del legacy, tal cual vienen: 3 tickets con el
    # saldo calculado (299.060) mas uno de 165.000 y uno en 0.
    assert report.skipped_tickets_amount == Decimal("1062180.00")
    assert report.already_imported == 0
    assert SupplierDocument.select().count() == 0
    assert SupplierDocumentExclusion.select().count() == 0


def test_pagares_con_saldo_fuera_de_rango_o_del_proveedor_que_sea_no_se_importan(db):
    from app.models.suppliers import SupplierDocument, SupplierDocumentExclusion

    _crear_maestro_real(db)
    notes = [
        note(code="0624", amount="1000000", balance="1400000"),
        note(code="0511", amount="350000", balance="-26180"),
        note(code="0620", supplier="0000"),
    ]
    service = SupplierDocumentImportService(source=_FakeSource(notes=notes))
    report = service.import_documents()

    assert report.skipped_notes_manual_load == 3
    assert report.skipped_notes_manual_load_amount == Decimal("7073820")
    assert report.already_imported == 0
    assert SupplierDocument.select().count() == 0
    assert SupplierDocumentExclusion.select().count() == 0


def test_reimportar_repite_el_mismo_informe_sin_crear_nada(db):
    from app.models.suppliers import SupplierDocument, SupplierDocumentExclusion

    _crear_maestro_real(db)
    source = _FakeSource(
        tickets=[ticket()],
        notes=[note(code="0624", amount="1000000", balance="1400000")],
    )
    primero = SupplierDocumentImportService(source=source).import_documents()
    segundo = SupplierDocumentImportService(source=source).import_documents()

    assert segundo.skipped_tickets == primero.skipped_tickets == 1
    assert segundo.skipped_notes_manual_load == primero.skipped_notes_manual_load == 1
    assert segundo.already_imported == 0
    assert SupplierDocument.select().count() == 0
    assert SupplierDocumentExclusion.select().count() == 0


def test_el_resumen_informa_los_documentos_no_importados(db):
    _crear_maestro_real(db)
    service = SupplierDocumentImportService(
        source=_FakeSource(tickets=[ticket()], notes=[note()])
    )
    report = service.import_documents()

    resumen = report.summary()
    assert "1 tickets no importados por 299060;" in resumen
    assert "1 pagares no importados (carga manual en FEMAG Desktop) por 5700000 de saldo" in resumen
    assert "0 ya existentes" in resumen
