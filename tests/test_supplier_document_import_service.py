"""Tests de la importacion de documentos de deuda de proveedores (#939)."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import datetime
from decimal import Decimal

from app.importers.femagfab import (
    LegacySupplierPromissoryNote,
    LegacySupplierTicket,
)
from app.services.supplier_document_import_service import (
    LEGACY_EPOCH,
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
    for code in ("0656", "0999"):
        SupplierLegacyCode.create(
            supplier=persona,
            source_instance="femagfab",
            code=code,
            source_key=f"femagfab:femagfab:proveedo:{code}",
            name=persona.name,
        )
    return persona


def test_importa_un_ticket_con_saldo_recalculado(db):
    from app.models.suppliers import SupplierDocument

    _crear_maestro_real(db)
    service = SupplierDocumentImportService(
        source=_FakeSource(tickets=[ticket()])
    )
    report = service.import_documents()

    assert report.imported_tickets == 1
    assert report.excluded_count == 0
    documento = SupplierDocument.get()
    assert documento.kind == SupplierDocument.KIND_TICKET
    assert documento.balance == Decimal("299060.00")
    assert documento.balance_corrected is False
    assert documento.issued_at == datetime(2027, 3, 2).date()


def test_corrige_el_saldo_que_el_legacy_guardo_como_precio(db):
    """El legacy guardo el precio por tonelada en vez del total."""
    from app.models.suppliers import SupplierDocument

    _crear_maestro_real(db)
    service = SupplierDocumentImportService(
        source=_FakeSource(
            tickets=[ticket(comp="000000044432", kg="4059", price="130000", balance="130000")]
        )
    )
    report = service.import_documents()

    assert report.corrected_balances == 1
    documento = SupplierDocument.get()
    assert documento.balance == Decimal("527670.00")
    assert documento.balance_corrected is True


def test_excluye_el_ticket_sin_kilos_o_precio_utilizable(db):
    from app.models.suppliers import SupplierDocument, SupplierDocumentExclusion

    _crear_maestro_real(db)
    service = SupplierDocumentImportService(
        source=_FakeSource(tickets=[ticket(kg="0", price="165000", balance="165000")])
    )
    report = service.import_documents()

    assert report.imported_tickets == 0
    assert report.excluded_count == 1
    assert SupplierDocument.select().count() == 0
    exclusion = SupplierDocumentExclusion.get()
    assert exclusion.reason == SupplierDocumentExclusion.REASON_NO_QUANTITY
    assert exclusion.amount == Decimal("165000")


def test_el_pagare_con_saldo_fuera_de_rango_no_se_importa_ni_se_excluye(db):
    """#1068: ningun pagare se importa; el de saldo fuera de rango tampoco se excluye."""
    from app.models.suppliers import SupplierDocument, SupplierDocumentExclusion

    _crear_maestro_real(db)
    service = SupplierDocumentImportService(
        source=_FakeSource(notes=[note(code="0624", amount="1000000", balance="1400000")])
    )
    report = service.import_documents()

    assert report.imported_notes == 0
    assert report.excluded_count == 0
    assert report.skipped_notes_manual_load == 1
    assert report.skipped_notes_manual_load_amount == Decimal("1400000")
    assert SupplierDocument.select().count() == 0
    assert SupplierDocumentExclusion.select().count() == 0


def test_el_pagare_sobrepagado_no_se_importa_ni_se_excluye(db):
    from app.models.suppliers import SupplierDocument, SupplierDocumentExclusion

    _crear_maestro_real(db)
    service = SupplierDocumentImportService(
        source=_FakeSource(notes=[note(code="0511", amount="350000", balance="-26180")])
    )
    report = service.import_documents()

    assert report.imported_notes == 0
    assert report.excluded_count == 0
    assert report.skipped_notes_manual_load == 1
    assert report.skipped_notes_manual_load_amount == Decimal("-26180")
    assert SupplierDocument.select().count() == 0
    assert SupplierDocumentExclusion.select().count() == 0


def test_el_pagare_valido_no_se_importa_se_carga_manual(db):
    """#1068: ni siquiera un pagare valido entra por el import."""
    from app.models.suppliers import SupplierDocument, SupplierDocumentExclusion

    _crear_maestro_real(db)
    service = SupplierDocumentImportService(
        source=_FakeSource(notes=[note()])
    )
    report = service.import_documents()

    assert report.imported_notes == 0
    assert report.imported == 0
    assert report.skipped_notes_manual_load == 1
    assert report.skipped_notes_manual_load_amount == Decimal("5700000")
    assert report.excluded_count == 0
    assert SupplierDocument.select().count() == 0
    assert SupplierDocumentExclusion.select().count() == 0


def test_excluye_el_documento_de_un_proveedor_que_no_esta_en_el_maestro(db):
    from app.models.suppliers import SupplierDocumentExclusion

    _crear_maestro_real(db)
    service = SupplierDocumentImportService(
        source=_FakeSource(tickets=[ticket(supplier="0000")])
    )
    report = service.import_documents()

    assert report.imported_tickets == 0
    assert report.excluded_count == 1
    assert SupplierDocumentExclusion.get().reason == (
        SupplierDocumentExclusion.REASON_WITHOUT_SUPPLIER
    )


def test_deduce_la_fecha_de_los_tickets_con_fecha_por_defecto(db):
    """Con vecinos desde 2027, la fecha inferida alcanza el corte y entra."""
    from app.models.suppliers import SupplierDocument

    _crear_maestro_real(db)
    tickets = [
        ticket(comp="000000046620", received=datetime(2027, 6, 16, 9, 0)),
        ticket(comp="000000046624", received=datetime(2002, 1, 1), kg="970"),
        ticket(comp="000000046750", received=datetime(2002, 1, 2), kg="832"),
        ticket(comp="000000046780", received=datetime(2027, 6, 18, 9, 0)),
    ]
    service = SupplierDocumentImportService(source=_FakeSource(tickets=tickets))
    report = service.import_documents()

    assert report.inferred_dates == 2
    inferidos = list(
        SupplierDocument.select().where(SupplierDocument.date_inferred == True)  # noqa: E712
    )
    assert len(inferidos) == 2
    for documento in inferidos:
        assert documento.issued_at == datetime(2027, 6, 16).date()
        assert documento.date_bracket_from == datetime(2027, 6, 16).date()
        assert documento.date_bracket_to == datetime(2027, 6, 18).date()


def test_la_epoca_del_legacy_deja_afuera_las_fechas_imposibles():
    from app.services.supplier_document_import_service import _is_reliable_date

    assert _is_reliable_date(datetime(2026, 3, 2)) is True
    assert _is_reliable_date(datetime(2002, 1, 1)) is False
    assert _is_reliable_date(datetime(2015, 12, 31)) is False
    assert _is_reliable_date(None) is False
    assert LEGACY_EPOCH.year == 2016


def test_reimportar_no_duplica_ni_exclusiones(db):
    from app.models.suppliers import SupplierDocument, SupplierDocumentExclusion

    _crear_maestro_real(db)
    source = _FakeSource(
        tickets=[ticket()], notes=[note(code="0624", amount="1000000", balance="1400000")]
    )
    SupplierDocumentImportService(source=source).import_documents()
    segundo = SupplierDocumentImportService(source=source).import_documents()

    assert segundo.imported == 0
    # El ticket ya estaba importado; el pagare nunca entro (#1068): vuelve a
    # contarse como carga manual, sin exclusion que duplicar.
    assert segundo.already_imported == 1
    assert segundo.excluded_count == 0
    assert segundo.skipped_notes_manual_load == 1
    assert SupplierDocument.select().count() == 1
    assert SupplierDocumentExclusion.select().count() == 0


def test_el_documento_guarda_la_moneda_explicita(db):
    """El legacy no tiene columna de moneda: el documento la deja escrita."""
    from app.models.suppliers import SupplierDocument
    from app.services.supplier_document_import_service import LEGACY_CURRENCY

    _crear_maestro_real(db)
    SupplierDocumentImportService(source=_FakeSource(tickets=[ticket()])).import_documents()

    documento = SupplierDocument.get()
    assert documento.currency == "ARS"
    assert LEGACY_CURRENCY == "ARS"


def test_el_saldo_importado_suma_lo_mismo_que_los_documentos(db):
    from app.models.suppliers import SupplierDocument

    _crear_maestro_real(db)
    tickets = [
        ticket(comp="000000044143", kg="1574", price="190000"),
        ticket(comp="000000044144", kg="3500", price="190000", supplier="0999"),
    ]
    service = SupplierDocumentImportService(source=_FakeSource(tickets=tickets))
    report = service.import_documents()

    total_en_base = sum(
        (documento.balance for documento in SupplierDocument.select()), Decimal("0")
    )
    assert total_en_base == report.imported_balance


# ------------------------------------------------------- corte #1068
def test_ticket_del_31_12_2026_queda_omitido_por_corte(db):
    from app.models.suppliers import SupplierDocument, SupplierDocumentExclusion
    from app.services.supplier_document_import_service import TICKET_IMPORT_FROM

    _crear_maestro_real(db)
    service = SupplierDocumentImportService(
        source=_FakeSource(
            tickets=[ticket(received=datetime(2026, 12, 31, 23, 59))]
        )
    )
    report = service.import_documents()

    assert TICKET_IMPORT_FROM == datetime(2027, 1, 1).date()
    assert report.imported_tickets == 0
    assert report.skipped_tickets_by_cut == 1
    assert report.skipped_tickets_by_cut_amount == Decimal("299060.00")
    assert report.excluded_count == 0
    assert SupplierDocument.select().count() == 0
    assert SupplierDocumentExclusion.select().count() == 0


def test_ticket_del_01_01_2027_entra(db):
    from app.models.suppliers import SupplierDocument

    _crear_maestro_real(db)
    service = SupplierDocumentImportService(
        source=_FakeSource(tickets=[ticket(received=datetime(2027, 1, 1, 0, 0))])
    )
    report = service.import_documents()

    assert report.imported_tickets == 1
    assert report.skipped_tickets_by_cut == 0
    assert SupplierDocument.get().issued_at == datetime(2027, 1, 1).date()


def test_ticket_2002_inferido_a_2026_queda_omitido_y_no_infla_inferred(db):
    """La fecha inferida manda para el corte: 2026 < corte, omitido."""
    from app.models.suppliers import SupplierDocument, SupplierDocumentExclusion

    _crear_maestro_real(db)
    tickets = [
        ticket(comp="000000046620", received=datetime(2026, 6, 16, 9, 0)),
        ticket(comp="000000046624", received=datetime(2002, 1, 1), kg="970"),
        ticket(comp="000000046780", received=datetime(2026, 6, 18, 9, 0)),
    ]
    service = SupplierDocumentImportService(source=_FakeSource(tickets=tickets))
    report = service.import_documents()

    assert report.imported_tickets == 0
    assert report.skipped_tickets_by_cut == 3
    assert report.inferred_dates == 0
    assert report.excluded_count == 0
    assert SupplierDocument.select().count() == 0
    assert SupplierDocumentExclusion.select().count() == 0


def test_ticket_sin_fecha_utilizable_queda_omitido_por_corte(db):
    from app.models.suppliers import SupplierDocument, SupplierDocumentExclusion

    _crear_maestro_real(db)
    service = SupplierDocumentImportService(
        source=_FakeSource(tickets=[ticket(received=datetime(2002, 1, 1))])
    )
    report = service.import_documents()

    assert report.imported_tickets == 0
    assert report.skipped_tickets_by_cut == 1
    assert report.skipped_tickets_by_cut_amount == Decimal("299060.00")
    assert report.excluded_count == 0
    assert SupplierDocument.select().count() == 0
    assert SupplierDocumentExclusion.select().count() == 0


def test_ticket_pre_2027_pagado_sin_kilos_o_sin_proveedor_manda_el_corte(db):
    """Pre-2027 ademas pagado/sin kilos/sin proveedor: omitido, sin exclusion."""
    from app.models.suppliers import SupplierDocument, SupplierDocumentExclusion

    _crear_maestro_real(db)
    tickets = [
        # Pagado en el legacy.
        ticket(
            comp="000000050001",
            received=datetime(2026, 12, 30, 9, 0),
            balance="0",
        ),
        # Sin kilos utilizables.
        ticket(
            comp="000000050002",
            received=datetime(2026, 12, 30, 9, 0),
            kg="0",
            price="165000",
            balance="165000",
        ),
        # Proveedor que no esta en el maestro.
        ticket(
            comp="000000050003",
            received=datetime(2026, 12, 30, 9, 0),
            supplier="0000",
        ),
    ]
    service = SupplierDocumentImportService(source=_FakeSource(tickets=tickets))
    report = service.import_documents()

    assert report.skipped_tickets_by_cut == 3
    assert report.already_paid == 0
    assert report.excluded_count == 0
    assert SupplierDocument.select().count() == 0
    assert SupplierDocumentExclusion.select().count() == 0


def test_ticket_ya_importado_pre_2027_sigue_siendo_already_imported(db):
    """Precedencia #1068: lo ya importado no se pierde ni se toca por el corte."""
    from app.models.suppliers import SupplierDocument

    persona = _crear_maestro_real(db)
    existente = SupplierDocument.create(
        supplier=persona,
        kind=SupplierDocument.KIND_TICKET,
        source_key="femagfab:femagfab:movi:000000044143",
        source_instance="femagfab",
        source_code="000000044143",
        issued_at=datetime(2026, 3, 2).date(),
        amount=Decimal("299060.00"),
        balance=Decimal("123456.00"),
        source_hash="previo-al-corte",
    )
    service = SupplierDocumentImportService(
        source=_FakeSource(
            tickets=[ticket(received=datetime(2026, 3, 2, 10, 38))]
        )
    )
    report = service.import_documents()

    assert report.already_imported == 1
    assert report.skipped_tickets_by_cut == 0
    assert SupplierDocument.get_by_id(existente.id).balance == Decimal("123456.00")
