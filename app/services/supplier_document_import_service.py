"""Revision de los documentos de deuda de proveedores en `femagfab` (#1123).

**Decision del dueño (29/12/2026, #1123)**

La sincronizacion con femagfab **no importa tickets ni documentos**: trae
unicamente el maestro de productores (#938, ``SupplierImportService``). La
cuenta corriente de productores se carga en FEMAG Desktop: los pagarés se
emiten aca (#1004) y los tickets del legacy no se importan. Esto reemplaza el
corte 2027 de #1068, que todavia importaba tickets desde el 01/01/2027.

Este servicio ya no escribe documentos ni exclusiones: solo recorre los
tickets (`movi`) y los pagarés (`documentos`) que devuelve femagfab para
contarlos en el reporte de la sincronizacion:

- Un documento que ya existe en la base (``source_key`` presente) cuenta como
  ``already_imported`` y no se toca.
- Los **tickets** que no existen quedan contados en ``skipped_tickets`` y
  ``skipped_tickets_amount`` (suma de sus saldos en el legacy).
- Los **pagares** que no existen quedan contados en
  ``skipped_notes_manual_load`` y ``skipped_notes_manual_load_amount``: se
  cargan a mano emitiendolos en FEMAG Desktop (#1004).

``reconcile_legacy_changes`` (#1065) sigue leyendo tickets y pagarés del
legacy para conciliar los documentos importados que ya existan en la base
(no toca los nativos de FEMAG Desktop). Sin documentos importados no hace
nada. La limpieza de lo importado el 17/12/2026 la hace
:mod:`app.services.supplier_import_reset_service`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from app.importers.femagfab import (
    FemagFabSource,
    LegacySupplierPromissoryNote,
    LegacySupplierTicket,
)
from app.models.suppliers import (
    Supplier,
    SupplierAccountMovement,
    SupplierDocument,
)
from app.services.audit_service import AuditService
from app.services.supplier_ledger_service import (
    AUDIT_MODULE,
    SupplierLedgerService,
    opening_sign,
)


TWOPLACES = Decimal("0.01")


@dataclass
class SupplierDocumentImportReport:
    """Resultado de la revision de documentos de femagfab (#1123).

    No se importa ningun documento: el informe cuenta lo que femagfab tiene
    para que el operador vea que no se trajo y cuanto quedo afuera.
    """

    already_imported: int = 0
    # Tickets de femagfab que no existen en FEMAG y no se importan.
    skipped_tickets: int = 0
    skipped_tickets_amount: Decimal = Decimal("0")
    # Pagares de femagfab que no existen en FEMAG y no se importan: se cargan
    # a mano emitiendolos en FEMAG Desktop. El monto es la suma de los saldos.
    skipped_notes_manual_load: int = 0
    skipped_notes_manual_load_amount: Decimal = Decimal("0")

    def summary(self) -> str:
        return (
            f"{self.skipped_tickets} tickets no importados por "
            f"{self.skipped_tickets_amount}; "
            f"{self.skipped_notes_manual_load} pagares no importados "
            f"(carga manual en FEMAG Desktop) por "
            f"{self.skipped_notes_manual_load_amount} de saldo; "
            f"{self.already_imported} ya existentes (no se tocan)"
        )


@dataclass(frozen=True)
class LegacyDocumentChange:
    """Cambio de saldo en el legacy posterior al import (#1065).

    Si el documento no tiene consumo en FEMAG y el saldo legacy es valido, el
    ajuste se aplica: se actualiza el saldo del documento y se crea un
    movimiento ``legacy_adjustment`` por la diferencia. Si tiene pagos,
    compensaciones o retenciones activos, o el saldo queda fuera de rango, no
    se toca nada y se informa como conflicto para revision manual.
    """

    STATUS_ADJUSTED = "adjusted"
    STATUS_CONFLICT = "conflict"

    document_id: int
    supplier_id: int
    supplier_name: str
    kind: str
    kind_label: str
    code: str
    issued_at: date | None
    previous_balance: Decimal
    current_balance: Decimal
    difference: Decimal
    status: str = STATUS_ADJUSTED
    reason: str = ""
    detail: str = ""

    @property
    def is_adjusted(self) -> bool:
        return self.status == self.STATUS_ADJUSTED

    @property
    def is_conflict(self) -> bool:
        return self.status == self.STATUS_CONFLICT

    @property
    def status_label(self) -> str:
        if self.is_conflict:
            return f"Conflicto: {self.reason}" if self.reason else "Conflicto"
        return "Ajustado"

    @property
    def balance_at_import(self) -> Decimal:
        """Alias historico del saldo anterior del documento en FEMAG."""
        return self.previous_balance


def _decimal(value) -> Decimal:
    if value in (None, ""):
        return Decimal("0")
    return Decimal(str(value))


class SupplierDocumentImportService:
    """Revisa los documentos de femagfab sin importarlos (#1123).

    Desde la decision del 29/12/2026 la sincronizacion trae solo el maestro de
    productores: no crea ``SupplierDocument`` ni ``SupplierDocumentExclusion``.
    """

    def __init__(
        self,
        source: FemagFabSource | None = None,
        audit_service: AuditService | None = None,
    ):
        self.source = source or FemagFabSource()
        self.audit_service = audit_service or AuditService()

    # -- lectura ---------------------------------------------------------

    def import_documents(
        self,
        *,
        tickets: list[LegacySupplierTicket] | None = None,
        notes: list[LegacySupplierPromissoryNote] | None = None,
    ) -> SupplierDocumentImportReport:
        report = SupplierDocumentImportReport()
        if tickets is None:
            tickets = self.source.fetch_supplier_tickets()
        if notes is None:
            notes = self.source.fetch_supplier_promissory_notes()
        # Precarga unica: evita una consulta por fila al recorrer el legacy (#1070).
        existing_keys = {
            key
            for (key,) in SupplierDocument.select(
                SupplierDocument.source_key
            ).tuples()
        }
        for ticket in tickets:
            self._count_ticket_not_imported(
                ticket,
                report,
                existing_keys=existing_keys,
            )
        for note in notes:
            self._count_note_as_manual_load(
                note,
                report,
                existing_keys=existing_keys,
            )
        return report

    def reconcile_legacy_changes(
        self,
        *,
        user,
        tickets: list[LegacySupplierTicket] | None = None,
        notes: list[LegacySupplierPromissoryNote] | None = None,
        only_document_ids: set[int] | None = None,
    ) -> list[LegacyDocumentChange]:
        """Concilia documentos importados cuyo saldo cambio en el legacy (#1065).

        Compara el ``SALDO`` actual del legacy con el saldo que el documento
        tiene en FEMAG. Para los tickets marcados con ``balance_corrected`` el
        saldo del legacy sin cambios es el precio por tonelada (el vicio de
        dato conocido), asi que si sigue en ese valor no se reporta nada.

        Si no hay consumo en FEMAG y el saldo legacy esta entre 0 y el importe
        del documento, aplica el ajuste en una transaccion atomica: actualiza
        ``document.balance`` y crea un movimiento ``legacy_adjustment`` por la
        diferencia, con auditoria. Si hay pagos, compensaciones o retenciones
        activos o el saldo esta fuera de rango, no toca nada y lo informa como
        conflicto. Solo mira documentos importados (no nativos) y activos.
        """
        if tickets is None:
            tickets = self.source.fetch_supplier_tickets()
        if notes is None:
            notes = self.source.fetch_supplier_promissory_notes()
        legacy: dict[str, object] = {}
        for ticket in tickets:
            legacy[self.source.document_source_key("movi", ticket.comp)] = ticket
        for note in notes:
            legacy[self.source.document_source_key("documentos", note.code)] = note

        documents = list(
            SupplierDocument.select()
            .where(
                SupplierDocument.status == SupplierDocument.STATUS_ACTIVE,
                SupplierDocument.source_instance
                != SupplierDocument.SOURCE_INSTANCE_NATIVE,
            )
            .order_by(SupplierDocument.id)
        )
        supplier_ids = {document.supplier_id for document in documents}
        names = (
            {
                supplier.id: supplier.name
                for supplier in Supplier.select(Supplier.id, Supplier.name).where(
                    Supplier.id.in_(list(supplier_ids))
                )
            }
            if supplier_ids
            else {}
        )
        username = str(getattr(user, "username", "") or "sistema")
        database = SupplierAccountMovement._meta.database
        changes: list[LegacyDocumentChange] = []
        for document in documents:
            if only_document_ids is not None and document.id not in only_document_ids:
                continue
            registro = legacy.get(document.source_key)
            if registro is None:
                continue
            old_balance = _decimal(document.balance).quantize(TWOPLACES)
            if isinstance(registro, LegacySupplierTicket):
                current_balance = _decimal(registro.legacy_balance).quantize(TWOPLACES)
                if document.balance_corrected:
                    # El legacy escribio el precio en el SALDO: mientras siga
                    # en ese valor, el documento no cambio despues del import.
                    price = _decimal(registro.price_per_ton).quantize(TWOPLACES)
                    if current_balance == price:
                        continue
            else:
                current_balance = _decimal(registro.balance).quantize(TWOPLACES)
            if current_balance == old_balance:
                continue

            difference = (current_balance - old_balance).quantize(TWOPLACES)
            reasons: list[str] = []
            allocated = SupplierLedgerService.allocated_amount(document)
            compensated = SupplierLedgerService.compensated_amount(document)
            discounted = SupplierLedgerService.discounted_amount(document)
            consumption: list[str] = []
            if allocated > Decimal("0"):
                consumption.append("pagos")
            if compensated > Decimal("0"):
                consumption.append("compensaciones")
            if discounted > Decimal("0"):
                consumption.append("retenciones")
            if consumption:
                reasons.append(
                    f"tiene {'/'.join(consumption)} activos en FEMAG "
                    "(posible doble pago)"
                )
            amount_limit = _decimal(document.amount).quantize(TWOPLACES)
            if current_balance < Decimal("0") or current_balance > amount_limit:
                reasons.append(
                    f"saldo del legacy fuera de rango ($ {current_balance}; "
                    f"importe $ {amount_limit})"
                )

            common = dict(
                document_id=document.id,
                supplier_id=document.supplier_id,
                supplier_name=names.get(document.supplier_id, ""),
                kind=document.kind,
                kind_label=document.kind_label,
                code=document.source_code,
                issued_at=document.issued_at,
                previous_balance=old_balance,
                current_balance=current_balance,
                difference=difference,
            )
            if reasons:
                reason = "; ".join(reasons)
                changes.append(
                    LegacyDocumentChange(
                        **common,
                        status=LegacyDocumentChange.STATUS_CONFLICT,
                        reason=reason,
                        detail=(
                            f"Saldo anterior en FEMAG $ {old_balance}; saldo "
                            f"actual en legacy $ {current_balance}; diferencia "
                            f"$ {difference}. {reason}."
                        ),
                    )
                )
                continue

            was_corrected = bool(document.balance_corrected)
            with database.atomic():
                # Si el documento todavia no tenia saldo inicial en el libro,
                # se abre con el saldo anterior antes de asentar la diferencia.
                ledger = SupplierLedgerService(
                    username, audit_service=self.audit_service
                )
                ledger.open_document_balance(document)
                document.balance = current_balance
                document.balance_corrected = False
                document.save()
                sequence = (
                    SupplierAccountMovement.select()
                    .where(
                        SupplierAccountMovement.document == document,
                        SupplierAccountMovement.movement_type
                        == SupplierAccountMovement.TYPE_LEGACY_ADJUSTMENT,
                    )
                    .count()
                    + 1
                )
                source_ref = (
                    f"SupplierDocument:{document.id}:legacy_adjustment:{sequence}"
                )
                while (
                    SupplierAccountMovement.get_or_none(
                        SupplierAccountMovement.source_ref == source_ref
                    )
                    is not None
                ):
                    sequence += 1
                    source_ref = (
                        f"SupplierDocument:{document.id}:legacy_adjustment:{sequence}"
                    )
                movement = SupplierAccountMovement.create(
                    supplier=document.supplier_id,
                    document=document,
                    movement_type=SupplierAccountMovement.TYPE_LEGACY_ADJUSTMENT,
                    amount=(difference * opening_sign(document)).quantize(TWOPLACES),
                    currency=document.currency,
                    movement_date=date.today(),
                    description=(
                        f"Ajuste por cambio en legacy - {document.kind_label} "
                        f"{document.source_code}"
                    )[:200],
                    observations=(
                        f"Saldo anterior en FEMAG: {old_balance}; saldo actual "
                        f"en legacy: {current_balance}; diferencia: {difference}."
                    ),
                    source_ref=source_ref,
                    created_by=username,
                )
                self.audit_service.record(
                    user=username,
                    module=AUDIT_MODULE,
                    action="ajustar_saldo_legacy",
                    record_ref=f"SupplierDocument:{document.id}",
                    old_value={
                        "balance": str(old_balance),
                        "balance_corrected": was_corrected,
                    },
                    new_value={
                        "document_id": document.id,
                        "document_code": document.source_code,
                        "document_kind": document.kind,
                        "previous_balance": str(old_balance),
                        "new_balance": str(current_balance),
                        "difference": str(difference),
                        "movement_id": movement.id,
                        "source_ref": source_ref,
                    },
                    observation=(
                        f"Ajuste por cambio de saldo en legacy: "
                        f"{document.kind_label} {document.source_code}."
                    ),
                )
            changes.append(
                LegacyDocumentChange(
                    **common,
                    status=LegacyDocumentChange.STATUS_ADJUSTED,
                    detail=(
                        f"Saldo anterior en FEMAG $ {old_balance}; saldo "
                        f"actual en legacy $ {current_balance}; diferencia "
                        f"$ {difference}. Ajustado con movimiento de libro."
                    ),
                )
            )
        return changes

    # -- conteo (sin escritura) ------------------------------------------

    def _count_ticket_not_imported(
        self,
        ticket: LegacySupplierTicket,
        report: SupplierDocumentImportReport,
        *,
        existing_keys: set[str] | None = None,
    ) -> None:
        """Cuenta el ticket del legacy sin importarlo (#1123).

        Los tickets de femagfab no se importan, cualquiera sea su fecha,
        saldo o proveedor: no se crea ``SupplierDocument`` ni
        ``SupplierDocumentExclusion``. Un ticket ya existente en la base
        (importado antes de esta decision) sigue contando como
        ``already_imported`` y no se toca.
        """
        source_key = self.source.document_source_key("movi", ticket.comp)
        if existing_keys is not None:
            already_imported = source_key in existing_keys
        else:
            already_imported = (
                SupplierDocument.get_or_none(
                    SupplierDocument.source_key == source_key
                )
                is not None
            )
        if already_imported:
            report.already_imported += 1
            return
        report.skipped_tickets += 1
        report.skipped_tickets_amount += _decimal(ticket.legacy_balance)

    def _count_note_as_manual_load(
        self,
        note: LegacySupplierPromissoryNote,
        report: SupplierDocumentImportReport,
        *,
        existing_keys: set[str] | None = None,
    ) -> None:
        """Cuenta el pagare recibido sin importarlo (#1123).

        Los pagares de femagfab se cargan a mano en FEMAG Desktop (#1004):
        por esta via nunca se crea un ``SupplierDocument`` de pagare ni una
        exclusion, cualquiera sea su fecha, saldo o proveedor. Un pagare ya
        existente en la base sigue contando como ``already_imported`` y no se
        toca.
        """
        source_key = self.source.document_source_key("documentos", note.code)
        if existing_keys is not None:
            already_imported = source_key in existing_keys
        else:
            already_imported = (
                SupplierDocument.get_or_none(
                    SupplierDocument.source_key == source_key
                )
                is not None
            )
        if already_imported:
            report.already_imported += 1
            return
        report.skipped_notes_manual_load += 1
        report.skipped_notes_manual_load_amount += _decimal(note.balance)
