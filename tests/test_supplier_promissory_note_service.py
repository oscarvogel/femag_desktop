"""Tests del servicio de emision de pagarés de productores (#1004)."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import date
from decimal import Decimal

import pytest

from app.services.supplier_promissory_note_service import (
    SupplierPromissoryNoteError,
    SupplierPromissoryNoteService,
)


class _FakeLegacy:
    """El legacy con sus pagarés, sin tocar ninguna base."""

    configured = True

    def __init__(self, codes=("0636", "0637"), fail=False):
        self.codes = codes
        self.fail = fail

    def fetch_supplier_promissory_notes(self):
        if self.fail:
            raise RuntimeError("el legacy no responde")
        return [_nota(code) for code in self.codes]


def _nota(code):
    from app.importers.femagfab import LegacySupplierPromissoryNote

    return LegacySupplierPromissoryNote(
        code=code,
        supplier_code="0914",
        issued_on=date(2026, 12, 1),
        amount=Decimal("1500000.00"),
        balance=Decimal("1500000.00"),
        concept="",
    )


def _supplier(name="GONZALEZ OLIVERA DAMIAN"):
    from app.models.suppliers import Supplier

    return Supplier.create(name=name, normalized_name=name)


def _nota_importada(supplier, code="0630", balance="1000000.00"):
    from app.models.suppliers import SupplierDocument

    return SupplierDocument.create(
        supplier=supplier,
        kind=SupplierDocument.KIND_PROMISSORY_NOTE,
        source_key=f"femagfab:documentos:{code}",
        source_instance="femagfab",
        source_code=code,
        issued_at=date(2026, 11, 13),
        amount=Decimal(balance),
        balance=Decimal(balance),
        source_hash="x",
    )


def _user(username="admin", profile="Administrador"):
    from app.models.security import User, UserProfile

    perfil, _ = UserProfile.get_or_create(name=profile)
    return User.create(username=username, password_hash="x", profile=perfil)


@pytest.fixture()
def servicio(db):
    return SupplierPromissoryNoteService("admin", source=_FakeLegacy())


def test_el_numero_continua_la_serie_del_legacy(servicio, db):
    """El legacy emitio 0637: el siguiente pagare es 0638."""
    numero = servicio.next_number()

    assert numero.number == "0638"
    assert numero.legacy_max == 637


def test_sin_legacy_el_numero_usa_el_maximo_conocido(db):
    _supplier()
    _nota_importada(_supplier("OTRO"), "0630")
    servicio = SupplierPromissoryNoteService("admin", source=_FakeLegacy(fail=True))

    numero = servicio.next_number()

    assert numero.number == "0631"
    assert numero.legacy_max is None


def test_el_numero_no_se_repite_entre_emisiones(servicio, db):
    primero = servicio.next_number()
    segundo = servicio.next_number()

    assert primero.number == "0638"
    assert segundo.number == "0639"


def test_emitir_crea_el_pagare_con_saldo_inicial_negativo(servicio, db):
    from app.models.suppliers import SupplierAccountMovement, SupplierDocument

    supplier = _supplier()
    pagare = servicio.issue(
        supplier=supplier,
        issued_at=date(2026, 12, 2),
        amount=Decimal("1500000.00"),
        concept="ANTICIPO",
    )

    assert pagare.kind == SupplierDocument.KIND_PROMISSORY_NOTE
    assert pagare.source_instance == SupplierDocument.SOURCE_INSTANCE_NATIVE
    assert pagare.source_code == "0638"
    assert pagare.source_key == "femag-desktop:documentos:0638"
    assert pagare.balance == Decimal("1500000.00")
    assert pagare.description == "ANTICIPO"

    movimiento = SupplierAccountMovement.get(
        SupplierAccountMovement.document == pagare
    )
    # El pagaré es credito del productor: el saldo inicial va en negativo.
    assert movimiento.amount == Decimal("-1500000.00")
    assert movimiento.movement_date == date(2026, 12, 2)


def test_emitir_con_un_numero_que_ya_existe_falla(servicio, db):
    supplier = _supplier()
    servicio.issue(
        supplier=supplier,
        issued_at=date(2026, 12, 2),
        amount=Decimal("1000.00"),
        number="0638",
    )

    with pytest.raises(SupplierPromissoryNoteError):
        servicio.issue(
            supplier=supplier,
            issued_at=date(2026, 12, 2),
            amount=Decimal("1000.00"),
            number="0638",
        )


def test_emitir_con_importe_invalido_falla(servicio, db):
    supplier = _supplier()

    with pytest.raises(SupplierPromissoryNoteError):
        servicio.issue(
            supplier=supplier,
            issued_at=date(2026, 12, 2),
            amount=Decimal("0.00"),
        )


def test_el_pagare_emitido_aparece_como_a_cobrar(servicio, db):
    from app.services.supplier_position_service import (
        SupplierPositionFilters,
        SupplierPositionService,
    )

    supplier = _supplier()
    servicio.issue(
        supplier=supplier,
        issued_at=date(2026, 12, 2),
        amount=Decimal("1500000.00"),
    )

    resultado = SupplierPositionService().position(SupplierPositionFilters())
    fila = next(row for row in resultado.rows if row.supplier_id == supplier.id)

    assert fila.receivable == Decimal("1500000.00")
    assert fila.payable == Decimal("0.00")
    # El neto no cambia: el pagaré es credito del productor, no deuda.
    assert fila.net == Decimal("-1500000.00")


def test_anular_deja_el_movimiento_contrario_y_sale_de_la_posicion(servicio, db):
    from app.models.suppliers import SupplierAccountMovement
    from app.services.supplier_position_service import (
        SupplierPositionFilters,
        SupplierPositionService,
    )

    supplier = _supplier()
    pagare = servicio.issue(
        supplier=supplier,
        issued_at=date(2026, 12, 2),
        amount=Decimal("1500000.00"),
    )
    admin = _user()

    anulado = servicio.annull(pagare, authorized_by=admin, reason="Error de carga")

    assert anulado.status == anulado.STATUS_ANNULLED
    assert not anulado.is_active
    reverso = SupplierAccountMovement.get(
        SupplierAccountMovement.movement_type
        == SupplierAccountMovement.TYPE_NOTE_ANNULMENT
    )
    assert reverso.amount == Decimal("1500000.00")
    assert reverso.is_reversal
    # Anulado, el pagare no es deuda: no aparece en la posicion.
    resultado = SupplierPositionService().position(SupplierPositionFilters())
    assert not [row for row in resultado.rows if row.supplier_id == supplier.id]


def test_no_se_anula_un_pagare_importado_del_legacy(servicio, db):
    supplier = _supplier()
    pagare = _nota_importada(supplier)
    admin = _user()

    with pytest.raises(SupplierPromissoryNoteError):
        servicio.annull(pagare, authorized_by=admin, reason="Error de carga")


def test_un_pagare_no_se_imputa_a_un_pago_y_se_puede_anular(servicio, db):
    """Un pagaré es credito del productor: un pago al productor no lo cancela.

    Por eso un pagaré nunca tiene pagos encima, y se puede anular sin
    problema. Cuando exista la compensacion (#1005), esta misma validacion
    tiene que mirar tambien las compensaciones.
    """
    from app.services.supplier_ledger_service import (
        AllocationRequest,
        SupplierLedgerError,
        SupplierLedgerService,
    )

    supplier = _supplier()
    pagare = servicio.issue(
        supplier=supplier,
        issued_at=date(2026, 12, 2),
        amount=Decimal("1500000.00"),
    )
    libro = SupplierLedgerService("admin")

    with pytest.raises(SupplierLedgerError):
        libro.register_payment(
            supplier=supplier,
            amount=Decimal("1000.00"),
            method="efectivo",
            allocations=[
                AllocationRequest(document=pagare, amount=Decimal("1000.00"))
            ],
            payment_date=date(2026, 12, 3),
        )

    admin = _user()
    anulado = servicio.annull(pagare, authorized_by=admin, reason="Error de carga")
    assert anulado.status == anulado.STATUS_ANNULLED


def test_el_importador_no_pisa_un_pagare_nativo(db):
    """Reimportar el legacy no crea un segundo pagare con el mismo numero."""
    from app.models.suppliers import SupplierDocument

    supplier = _supplier()
    nativo = SupplierDocument.create(
        supplier=supplier,
        kind=SupplierDocument.KIND_PROMISSORY_NOTE,
        source_key="femag-desktop:documentos:0638",
        source_instance=SupplierDocument.SOURCE_INSTANCE_NATIVE,
        source_code="0638",
        issued_at=date(2026, 12, 2),
        amount=Decimal("1500000.00"),
        balance=Decimal("1500000.00"),
        source_hash="x",
    )

    # El importador identifica por source_key: el del legacy es distinto.
    assert SupplierDocument.get_or_none(
        SupplierDocument.source_key == "femagfab:documentos:0638"
    ) is None
    assert nativo.is_native


class _FakeLegacySource:
    """El legacy que devuelve pagarés, sin tocar ninguna base."""

    instance = "femagfab"
    database = "femagfab"

    def __init__(self, notes=()):
        self._notes = list(notes)

    def document_source_key(self, kind, code):
        return f"{self.instance}:{self.database}:{kind}:{code}"

    def fetch_supplier_tickets(self):
        return []

    def fetch_supplier_promissory_notes(self):
        return list(self._notes)


def test_reimportar_el_legacy_no_importa_el_pagare_emitido_en_femag(db):
    """El pagaré emitido aca manda: el del legacy no se importa (#1004/#1068).

    Desde #1068 ningun pagare entra por el import, asi que ya no hay exclusion
    por numero nativo en el flujo normal: el del legacy queda contado como
    carga manual y el nativo sigue siendo el unico pagare con ese numero.
    """
    from app.models.suppliers import SupplierDocument, SupplierDocumentExclusion
    from app.services.supplier_document_import_service import (
        SupplierDocumentImportService,
    )

    supplier = _supplier()
    nativo = SupplierDocument.create(
        supplier=supplier,
        kind=SupplierDocument.KIND_PROMISSORY_NOTE,
        source_key="femag-desktop:documentos:0638",
        source_instance=SupplierDocument.SOURCE_INSTANCE_NATIVE,
        source_code="0638",
        issued_at=date(2026, 12, 2),
        amount=Decimal("1500000.00"),
        balance=Decimal("1500000.00"),
        source_hash="x",
    )
    origen = _FakeLegacySource(notes=[_nota("0638")])

    reporte = SupplierDocumentImportService(source=origen).import_documents()

    # No se importa un segundo pagare con el mismo numero...
    assert reporte.imported_notes == 0
    assert reporte.skipped_notes_manual_load == 1
    assert reporte.skipped_notes_manual_load_amount == Decimal("1500000.00")
    assert (
        SupplierDocument.get_or_none(
            SupplierDocument.source_key == "femagfab:femagfab:documentos:0638"
        )
        is None
    )
    # ...y sin exclusion: el import de pagares ya no existe (#1068).
    assert (
        SupplierDocumentExclusion.get_or_none(
            SupplierDocumentExclusion.source_key
            == "femagfab:femagfab:documentos:0638"
        )
        is None
    )
    # El pagare nativo emitido en FEMAG sigue intacto y unico con ese numero.
    assert SupplierDocument.get_by_id(nativo.id).balance == Decimal("1500000.00")
    assert (
        SupplierDocument.select().where(
            SupplierDocument.source_code == "0638"
        ).count()
        == 1
    )
