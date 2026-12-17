"""Importacion de los documentos de deuda de proveedores desde `femagfab` (#939).

El legacy no tiene una cuenta corriente: tiene el `SALDO` de cada ticket
(`movi`) y de cada pagare (`documentos`), y lo descuenta a mano cuando alguien
paga. Este servicio trae los documentos **que todavia se deben** y aplica una
politica **de solo lo confiable**: lo que no se puede defender queda afuera,
pero **queda registrado**, con su monto y su motivo, en
:class:`~app.models.suppliers.SupplierDocumentExclusion`.

Politica (medida sobre el dump del 20/11/2026):

**Tickets (`movi`)**

- 5.084 tickets tienen ``SALDO = 0``: ya estan pagados, no son deuda. No se
  importan (se cuentan aparte en ``already_paid``).
- De los 230 que tienen saldo:
  - 222 tienen ``SALDO`` igual al importe calculado: entran con ese saldo.
  - 6 tienen el ``PRECIO`` por tonelada escrito en el campo del saldo (el
    legacy los escribio mal): entran con el saldo **recalculado**
    (``kilos x precio / 1000``) y quedan marcados con ``balance_corrected``.
  - 2 no tienen kilos ni precio utilizable: **quedan afuera**.

No hay pagos parciales: ningun ticket tiene ``0 < SALDO < importe``, asi que
el saldo del legacy es siempre el total o un valor corrupto. Esa comprobacion
esta en el codigo, no en el supuesto: si mañana aparece un pago parcial, el
ticket queda afuera y no infla la deuda.

**Pagarés (`documentos`)**

- 86 tienen ``SALDO = 0``: ya pagados, no son deuda.
- 49 tienen ``0 < SALDO <= IMPORTE``: el saldo pendiente es coherente.
- 4 quedan afuera: 3 con saldo negativo (sobrepago) y 1 con saldo mayor que el
  importe, que no se puede defender.

**Fechas**

126 tickets tienen ``FECHA = 2002-01-01``: son de junio 2026 (el bloque va de
``COMP=000000046624`` a ``000000046750``) y los tickets vecinos con fecha
confiable los acotan entre el 16 y el 18 de junio de 2026. Se importan con la
fecha del vecino anterior, marcados como ``date_inferred``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP

from app.importers.femagfab import (
    FemagFabSource,
    LegacySupplierPromissoryNote,
    LegacySupplierTicket,
)
from app.models.suppliers import (
    Supplier,
    SupplierAccountMovement,
    SupplierDocument,
    SupplierDocumentExclusion,
    SupplierLegacyCode,
)
from app.services.audit_service import AuditService
from app.services.supplier_ledger_service import (
    AUDIT_MODULE,
    SupplierLedgerService,
    opening_sign,
)


#: Por debajo de esta fecha la fecha del legacy no es confiable: no hay ni un
#: documento ni un movimiento de caja anterior a noviembre de 2016 en la base,
#: asi que una fecha mas antigua es un valor por defecto.
LEGACY_EPOCH = date(2016, 1, 1)

TWOPLACES = Decimal("0.01")

#: El legacy no tiene columna de moneda: es una sola moneda, la de la empresa.
#: La empresa es de Misiones, Argentina (`param`: GRAEF HNOS S.R.L., Capiovi,
#: tel. (03743)) y sus CUITs usan prefijos argentinos, asi que los importes son
#: pesos. Se deja explicito en el documento para que no dependa del supuesto.
LEGACY_CURRENCY = "ARS"


@dataclass
class SupplierDocumentImportReport:
    """Resultado de la importacion de documentos de deuda."""

    imported_tickets: int = 0
    imported_notes: int = 0
    corrected_balances: int = 0
    inferred_dates: int = 0
    already_imported: int = 0
    # Documentos que el legacy ya daba por pagados: no son deuda y no se
    # importan. Se cuentan para que el reporte sea completo.
    already_paid: int = 0
    excluded: list[SupplierDocumentExclusion] = field(default_factory=list)
    imported_amount: Decimal = Decimal("0")
    imported_balance: Decimal = Decimal("0")
    excluded_amount: Decimal = Decimal("0")

    @property
    def imported(self) -> int:
        return self.imported_tickets + self.imported_notes

    @property
    def excluded_count(self) -> int:
        return len(self.excluded)

    def summary(self) -> str:
        return (
            f"{self.imported_tickets} tickets y {self.imported_notes} pageres "
            f"importados por {self.imported_amount}; "
            f"{self.excluded_count} excluidos por {self.excluded_amount}; "
            f"{self.corrected_balances} con saldo corregido; "
            f"{self.inferred_dates} con fecha inferida; "
            f"{self.already_paid} ya pagados (no son deuda)"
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


def _ticket_amount(ticket: LegacySupplierTicket) -> Decimal:
    """Importe del ticket segun la formula del legacy: kilos x precio / 1000."""
    return (ticket.payable_kg * ticket.price_per_ton / Decimal("1000")).quantize(
        TWOPLACES, rounding=ROUND_HALF_UP
    )


def _as_date(value) -> date | None:
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value)[:10]
    try:
        return datetime.strptime(text, "%Y-%m-%d").date()
    except ValueError:
        return None


def _is_reliable_date(value) -> bool:
    """True cuando la fecha del legacy se puede tomar tal cual."""
    parsed = _as_date(value)
    if parsed is None:
        return False
    if parsed.year < 1:
        return False
    return parsed >= LEGACY_EPOCH


class SupplierDocumentImportService:
    """Importa tickets y pageres con su saldo, aplicando la politica."""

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
        # Precarga unica: evita una consulta por fila al importar (#1070).
        existing_keys = {
            key
            for (key,) in SupplierDocument.select(
                SupplierDocument.source_key
            ).tuples()
        }
        native_note_codes = {
            code
            for (code,) in SupplierDocument.select(SupplierDocument.source_code)
            .where(
                SupplierDocument.kind == SupplierDocument.KIND_PROMISSORY_NOTE,
                SupplierDocument.source_instance
                == SupplierDocument.SOURCE_INSTANCE_NATIVE,
            )
            .tuples()
        }
        suppliers_by_legacy_key = {
            source_key: supplier_id
            for source_key, supplier_id in SupplierLegacyCode.select(
                SupplierLegacyCode.source_key, SupplierLegacyCode.supplier
            ).tuples()
        }
        inferred_dates = self._infer_dates(tickets)
        for ticket in tickets:
            self._import_ticket(
                ticket,
                inferred_dates,
                report,
                existing_keys=existing_keys,
                suppliers_by_legacy_key=suppliers_by_legacy_key,
            )
        for note in notes:
            self._import_note(
                note,
                report,
                existing_keys=existing_keys,
                native_note_codes=native_note_codes,
                suppliers_by_legacy_key=suppliers_by_legacy_key,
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

    @staticmethod
    def _infer_dates(
        tickets: list[LegacySupplierTicket],
    ) -> dict[str, tuple[date, date, date | None]]:
        """Deduce la fecha de los tickets que el legacy dejo con fecha por defecto.

        El numero de `COMP` es correlativo y sigue el orden de carga: los
        tickets vecinos con fecha confiable acotan la fecha real dentro de una
        ventana. Se usa la fecha del vecino anterior y se guarda la ventana.
        """
        reliable = [
            (ticket.comp, _as_date(ticket.received_at))
            for ticket in tickets
            if _is_reliable_date(ticket.received_at)
        ]
        reliable.sort(key=lambda item: item[0])
        deduced: dict[str, tuple[date, date, date | None]] = {}
        for ticket in tickets:
            if _is_reliable_date(ticket.received_at):
                continue
            previous = None
            following = None
            for comp, value in reliable:
                if comp < ticket.comp:
                    previous = value
                elif comp > ticket.comp and following is None:
                    following = value
            chosen = previous or following
            if chosen is None:
                continue
            deduced[ticket.comp] = (chosen, previous or chosen, following or chosen)
        return deduced

    # -- escritura -------------------------------------------------------

    def _supplier_for(
        self,
        supplier_code: str,
        suppliers_by_legacy_key: dict[str, int] | None = None,
    ):
        source_key = self.source.supplier_source_key(supplier_code)
        if suppliers_by_legacy_key is not None:
            return suppliers_by_legacy_key.get(source_key)
        ficha = SupplierLegacyCode.get_or_none(
            SupplierLegacyCode.source_key == source_key
        )
        return ficha.supplier if ficha is not None else None

    def _import_ticket(
        self,
        ticket: LegacySupplierTicket,
        inferred_dates: dict[str, tuple[date, date, date | None]],
        report: SupplierDocumentImportReport,
        *,
        existing_keys: set[str] | None = None,
        suppliers_by_legacy_key: dict[str, int] | None = None,
    ) -> None:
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

        # Un ticket con saldo 0 ya esta pagado: no es deuda.
        if ticket.legacy_balance == 0:
            report.already_paid += 1
            return

        if ticket.payable_kg <= 0 or ticket.price_per_ton <= 0:
            self._exclude(
                report,
                kind=SupplierDocument.KIND_TICKET,
                source_key=source_key,
                source_code=ticket.comp,
                supplier_code=ticket.supplier_code,
                amount=ticket.legacy_balance,
                reason=SupplierDocumentExclusion.REASON_NO_QUANTITY,
                detail=(
                    f"kilos={ticket.payable_kg}, precio={ticket.price_per_ton}; "
                    "el legacy guardo un saldo que no se puede recalcular"
                ),
            )
            return

        supplier = self._supplier_for(
            ticket.supplier_code, suppliers_by_legacy_key
        )
        if supplier is None:
            self._exclude(
                report,
                kind=SupplierDocument.KIND_TICKET,
                source_key=source_key,
                source_code=ticket.comp,
                supplier_code=ticket.supplier_code,
                amount=ticket.legacy_balance,
                reason=SupplierDocumentExclusion.REASON_WITHOUT_SUPPLIER,
                detail="el codigo de proveedor no existe en el maestro importado",
            )
            return

        amount = _ticket_amount(ticket)
        balance = ticket.legacy_balance
        corrected = False
        if abs(amount - balance) <= Decimal("1"):
            # El saldo del legacy coincide con el importe: se respeta.
            balance = amount
        elif abs(ticket.price_per_ton - balance) <= Decimal("1"):
            # El legacy escribio el precio por tonelada en el campo del saldo.
            # El importe calculado es el valor correcto.
            balance = amount
            corrected = True
        else:
            # Un pago parcial u otra situacion que no se puede defender.
            self._exclude(
                report,
                kind=SupplierDocument.KIND_TICKET,
                source_key=source_key,
                source_code=ticket.comp,
                supplier_code=ticket.supplier_code,
                amount=ticket.legacy_balance,
                reason=SupplierDocumentExclusion.REASON_BALANCE_OUT_OF_RANGE,
                detail=(
                    f"importe={amount}, saldo={ticket.legacy_balance}; "
                    "el saldo no es ni el total ni el precio"
                ),
            )
            return
        if corrected:
            report.corrected_balances += 1

        if _is_reliable_date(ticket.received_at):
            issued_at = _as_date(ticket.received_at)
            bracket_from = bracket_to = None
            inferred = False
        else:
            deduced = inferred_dates.get(ticket.comp)
            if deduced is None:
                issued_at = None
                bracket_from = bracket_to = None
            else:
                issued_at, bracket_from, bracket_to = deduced
            inferred = True
            report.inferred_dates += 1

        SupplierDocument.create(
            supplier=supplier,
            kind=SupplierDocument.KIND_TICKET,
            source_key=source_key,
            source_instance=self.source.instance,
            source_code=ticket.comp,
            issued_at=issued_at,
            date_inferred=inferred,
            date_bracket_from=bracket_from,
            date_bracket_to=bracket_to,
            product_code=ticket.product_code or None,
            quantity_kg=ticket.payable_kg,
            price_per_ton=ticket.price_per_ton,
            amount=amount,
            balance=balance,
            currency=LEGACY_CURRENCY,
            balance_corrected=corrected,
            source_hash=ticket.source_hash,
        )
        if existing_keys is not None:
            existing_keys.add(source_key)
        report.imported_tickets += 1
        report.imported_amount += amount
        report.imported_balance += balance

    def _import_note(
        self,
        note: LegacySupplierPromissoryNote,
        report: SupplierDocumentImportReport,
        *,
        existing_keys: set[str] | None = None,
        native_note_codes: set[str] | None = None,
        suppliers_by_legacy_key: dict[str, int] | None = None,
    ) -> None:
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

        # Un pagaré con el mismo numero emitido en FEMAG Desktop (#1004) manda:
        # el del legacy no se importa, para que no queden dos pagarés con el
        # mismo numero y el mismo importe.
        if native_note_codes is not None:
            nativo = note.code in native_note_codes
        else:
            nativo = (
                SupplierDocument.get_or_none(
                    SupplierDocument.kind == SupplierDocument.KIND_PROMISSORY_NOTE,
                    SupplierDocument.source_code == note.code,
                    SupplierDocument.source_instance
                    == SupplierDocument.SOURCE_INSTANCE_NATIVE,
                )
                is not None
            )
        if nativo:
            self._exclude(
                report,
                kind=SupplierDocument.KIND_PROMISSORY_NOTE,
                source_key=source_key,
                source_code=note.code,
                supplier_code=note.supplier_code,
                amount=note.balance,
                reason=SupplierDocumentExclusion.REASON_NATIVE_NUMBER,
                detail=(
                    f"el pagaré {note.code} ya fue emitido en FEMAG Desktop: "
                    "no se importa el del legacy"
                ),
            )
            return

        if note.balance == 0:
            report.already_paid += 1
            return

        if not (Decimal("0") < note.balance <= note.amount):
            self._exclude(
                report,
                kind=SupplierDocument.KIND_PROMISSORY_NOTE,
                source_key=source_key,
                source_code=note.code,
                supplier_code=note.supplier_code,
                amount=note.balance,
                reason=SupplierDocumentExclusion.REASON_BALANCE_OUT_OF_RANGE,
                detail=(
                    f"importe={note.amount}, saldo={note.balance}; "
                    "el saldo no es un pendiente coherente"
                ),
            )
            return

        supplier = self._supplier_for(
            note.supplier_code, suppliers_by_legacy_key
        )
        if supplier is None:
            self._exclude(
                report,
                kind=SupplierDocument.KIND_PROMISSORY_NOTE,
                source_key=source_key,
                source_code=note.code,
                supplier_code=note.supplier_code,
                amount=note.balance,
                reason=SupplierDocumentExclusion.REASON_WITHOUT_SUPPLIER,
                detail="el codigo de proveedor no existe en el maestro importado",
            )
            return

        SupplierDocument.create(
            supplier=supplier,
            kind=SupplierDocument.KIND_PROMISSORY_NOTE,
            source_key=source_key,
            source_instance=self.source.instance,
            source_code=note.code,
            issued_at=_as_date(note.issued_on),
            date_inferred=False,
            amount=note.amount,
            balance=note.balance,
            currency=LEGACY_CURRENCY,
            balance_corrected=False,
            description=note.concept or None,
            source_hash=note.source_hash,
        )
        if existing_keys is not None:
            existing_keys.add(source_key)
        report.imported_notes += 1
        report.imported_amount += note.amount
        report.imported_balance += note.balance

    def _exclude(
        self,
        report: SupplierDocumentImportReport,
        *,
        kind: str,
        source_key: str,
        source_code: str,
        supplier_code: str | None,
        amount: Decimal,
        reason: str,
        detail: str,
    ) -> None:
        """Registra la exclusion. Volver a importar no la duplica."""
        exclusion, _created = SupplierDocumentExclusion.get_or_create(
            source_key=source_key,
            defaults={
                "kind": kind,
                "source_code": source_code,
                "supplier_code": supplier_code or None,
                "amount": amount,
                "reason": reason,
                "detail": detail,
            },
        )
        if exclusion.reason != reason:
            exclusion.reason = reason
            exclusion.amount = amount
            exclusion.detail = detail
            exclusion.save()
        report.excluded.append(exclusion)
        report.excluded_amount += amount
