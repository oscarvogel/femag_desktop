"""Cancelacion de tickets contra pagarés, retencion y cuentas (#1037, #1042).

Reproduce el formulario legacy ``Cancelacion de Ticket`` y asienta la plata en
las cuentas de tesoreria:

- el operador decide cuanto aplicar de cada pagaré (puede ser 0, parcial o
  total);
- los tickets elegidos se cancelan **enteros** (no hay pagos parciales);
- ``pagar = Σ(tickets) − Σ(pagarés aplicados)``;
- lo que falta se reparte entre cuentas de tesoreria (cajas y bancos) y una
  retencion (``Descuento aplicado``), con
  ``Σ(cuentas) + descuento == pagar``;
- el vínculo pagaré → ticket no lo guarda el legacy: lo decide el operador y
  acá se imputa **FIFO** al ticket pendiente mas viejo.

Cada cuenta elegida asienta su egreso en el libro de tesoreria: el pago crea el
``CashMovement`` y, si la cuenta tiene un nombre historico (Caja 1, Caja 2,
Otros/Cheques), deriva de ahi el ``cash_box`` del legacy.

La operacion completa (compensaciones, retenciones, pagos y libro) queda en
una sola transaccion: si algo falla no queda nada escrito.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from app.models.suppliers import (
    Supplier,
    SupplierCompensation,
    SupplierDiscount,
    SupplierDocument,
    SupplierPayment,
)
from app.models.treasury import CashAccount
from app.services.audit_service import AuditService
from app.services.supplier_compensation_service import SupplierCompensationService
from app.services.supplier_ledger_service import (
    AUDIT_MODULE,
    CENT,
    ZERO,
    AllocationRequest,
    DiscountRequest,
    SupplierLedgerError,
    SupplierLedgerService,
)
from app.services.treasury_service import CURRENCY

#: Motivo que queda en la retencion. Es el mismo texto que usaba el legacy y
#: que el operador puede reconocer en el libro.
DISCOUNT_REASON = "Descuento aplicado"

#: Cuentas historicas del legacy, por la caja que guardaba ``movcaja``. El
#: nombre es lo unico que se conserva de aquella epoca, asi que se resuelven
#: por nombre exacto cuando la cuenta existe en tesoreria.
LEGACY_ACCOUNT_NAME_BY_CASH_BOX = {
    SupplierPayment.CASH_BOX_1: "Caja 1",
    SupplierPayment.CASH_BOX_2: "Caja 2",
    SupplierPayment.CASH_BOX_OTHER: "Otros/Cheques",
}
LEGACY_ACCOUNT_NAMES = tuple(LEGACY_ACCOUNT_NAME_BY_CASH_BOX.values())


class SupplierCancellationError(ValueError):
    """Error de negocio al cancelar tickets."""


@dataclass(frozen=True)
class NoteApplication:
    """Cuanto se aplica de un pagaré a la cancelacion."""

    document: SupplierDocument
    amount: Decimal


@dataclass(frozen=True)
class AccountAmount:
    """Cuanto se paga con una cuenta de tesoreria (#1042)."""

    account: CashAccount
    amount: Decimal


@dataclass(frozen=True)
class CancellationResult:
    supplier: Supplier
    tickets: tuple[SupplierDocument, ...]
    note_applications: tuple[tuple[SupplierDocument, Decimal], ...]
    discount: Decimal
    cajas: tuple[AccountAmount, ...]
    pagar: Decimal
    compensations: tuple[SupplierCompensation, ...] = field(default_factory=tuple)
    discounts: tuple[SupplierDiscount, ...] = field(default_factory=tuple)
    payments: tuple[SupplierPayment, ...] = field(default_factory=tuple)


def _money(value, *, field_name: str) -> Decimal:
    try:
        amount = Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise SupplierCancellationError(f"Importe invalido en {field_name}.") from exc
    if not amount.is_finite():
        raise SupplierCancellationError(f"Importe invalido en {field_name}.")
    return amount


def _sort_key(document: SupplierDocument):
    return (document.issued_at or date.min, document.id)


def _note_sort_key(item: tuple[SupplierDocument, Decimal]):
    document = item[0]
    return (document.issued_at or date.min, document.source_code, document.id)


class SupplierCancellationService:
    """Cancela tickets aplicando pagarés, retencion y cajas en una transaccion."""

    def __init__(self, current_user: str, audit_service: AuditService | None = None):
        current_user = (current_user or "").strip()
        if not current_user:
            raise SupplierCancellationError(
                "La cancelacion necesita un usuario responsable."
            )
        self.current_user = current_user
        self.audit_service = audit_service or AuditService()

    # ------------------------------------------------------------------
    # Cancelacion
    # ------------------------------------------------------------------
    def cancel(
        self,
        *,
        supplier: Supplier,
        notes: list[NoteApplication],
        tickets: list[SupplierDocument],
        discount,
        cajas: list[AccountAmount] | None = None,
        cancellation_date: date | None = None,
    ) -> CancellationResult:
        if supplier is None or not isinstance(supplier, Supplier):
            raise SupplierCancellationError("Debe seleccionar un productor.")
        if not tickets:
            raise SupplierCancellationError(
                "Seleccione al menos un ticket a cancelar."
            )

        # Se validan tipos y repetidos antes de abrir la transaccion; los
        # saldos se vuelven a leer adentro, contra la base real.
        ticket_ids = self._normalize_tickets(tickets)
        note_requests = self._normalize_notes(notes)
        descuento = _money(discount, field_name="el descuento")
        if descuento < ZERO:
            raise SupplierCancellationError(
                "El descuento no puede ser negativo."
            )
        cuentas = self._normalize_cash(cajas)
        total_cuentas = sum((amount for _account, amount in cuentas), ZERO)
        fecha = cancellation_date or date.today()

        database = SupplierDocument._meta.database
        with database.atomic():
            supplier = Supplier.get_by_id(supplier.id)
            ticket_documents = [
                self._load_document(document_id, supplier, "ticket")
                for document_id in ticket_ids
            ]
            for ticket in ticket_documents:
                if ticket.kind != SupplierDocument.KIND_TICKET:
                    raise SupplierCancellationError(
                        f"El documento {ticket.source_code} no es un ticket de "
                        "materia prima."
                    )
            note_documents = [
                (self._load_document(document.id, supplier, "pagaré"), amount)
                for document, amount in note_requests
            ]
            for note, _amount in note_documents:
                if note.kind != SupplierDocument.KIND_PROMISSORY_NOTE:
                    raise SupplierCancellationError(
                        f"El documento {note.source_code} no es un pagaré."
                    )

            ledger = SupplierLedgerService(
                self.current_user, audit_service=self.audit_service
            )
            pending_by_ticket = {}
            for ticket in ticket_documents:
                pending = ledger.document_pending(ticket)
                if pending <= ZERO:
                    raise SupplierCancellationError(
                        f"El ticket {ticket.source_code} ya no tiene saldo "
                        "pendiente."
                    )
                pending_by_ticket[ticket.id] = pending

            total_tickets = sum(pending_by_ticket.values(), ZERO)
            total_notes = ZERO
            for note, amount in note_documents:
                pending_note = ledger.document_pending(note)
                if pending_note <= ZERO:
                    raise SupplierCancellationError(
                        f"El pagaré {note.source_code} ya no tiene saldo pendiente."
                    )
                if amount > pending_note:
                    raise SupplierCancellationError(
                        f"El pagaré {note.source_code} tiene un saldo pendiente de "
                        f"{pending_note:,.2f}: no se pueden aplicar "
                        f"{amount:,.2f}."
                    )
                total_notes += amount
            if total_notes > total_tickets:
                raise SupplierCancellationError(
                    f"Los pagarés aplicados suman {total_notes:,.2f} y los tickets "
                    f"{total_tickets:,.2f}: no se puede aplicar mas de lo que se "
                    "cancela."
                )

            pagar = total_tickets - total_notes
            if descuento > pagar:
                raise SupplierCancellationError(
                    f"El descuento de {descuento:,.2f} supera lo que queda por "
                    f"pagar ({pagar:,.2f})."
                )
            if total_cuentas + descuento != pagar:
                diferencia = pagar - descuento - total_cuentas
                raise SupplierCancellationError(
                    "Las cuentas y el descuento tienen que sumar exactamente lo que "
                    f"queda por pagar ({pagar:,.2f}); "
                    + (
                        f"faltan {diferencia:,.2f}."
                        if diferencia > ZERO
                        else f"sobran {-diferencia:,.2f}."
                    )
                )
            if total_notes == ZERO and descuento == ZERO and total_cuentas == ZERO:
                raise SupplierCancellationError(
                    "Indique al menos una aplicación de pagaré, un descuento o un "
                    "pago con una cuenta de tesorería."
                )

            # 1) Compensaciones FIFO: se consume cada pagaré contra el ticket
            # pendiente mas viejo.
            remaining = dict(pending_by_ticket)
            compensation_allocations: list[
                tuple[SupplierDocument, SupplierDocument, Decimal]
            ] = []
            sorted_tickets = sorted(ticket_documents, key=_sort_key)
            sorted_notes = sorted(note_documents, key=_note_sort_key)
            for note, amount in sorted_notes:
                por_aplicar = amount
                for ticket in sorted_tickets:
                    if por_aplicar <= ZERO:
                        break
                    disponible = remaining[ticket.id]
                    if disponible <= ZERO:
                        continue
                    tomar = min(disponible, por_aplicar)
                    compensation_allocations.append((note, ticket, tomar))
                    remaining[ticket.id] -= tomar
                    por_aplicar -= tomar
                if por_aplicar > ZERO:
                    raise SupplierCancellationError(
                        "No alcanzan los tickets para aplicar los pagarés."
                    )

            # 2) Retencion FIFO sobre lo que quedo de cada ticket.
            discount_allocations: list[tuple[SupplierDocument, Decimal]] = []
            por_retener = descuento
            for ticket in sorted_tickets:
                if por_retener <= ZERO:
                    break
                disponible = remaining[ticket.id]
                if disponible <= ZERO:
                    continue
                tomar = min(disponible, por_retener)
                discount_allocations.append((ticket, tomar))
                remaining[ticket.id] -= tomar
                por_retener -= tomar
            if por_retener > ZERO:
                raise SupplierCancellationError(
                    "No alcanza el saldo de los tickets para la retencion."
                )

            # 3) Cuentas FIFO: cada cuenta se llena en el orden en que la
            # elige el operador; un ticket puede repartirse entre cuentas.
            cash_allocations: dict[int, list[tuple[SupplierDocument, Decimal]]] = {
                account.id: [] for account, _importe in cuentas
            }
            ticket_index = 0
            for account, importe_cuenta in cuentas:
                por_pagar = importe_cuenta
                while por_pagar > ZERO and ticket_index < len(sorted_tickets):
                    ticket = sorted_tickets[ticket_index]
                    disponible = remaining[ticket.id]
                    if disponible <= ZERO:
                        ticket_index += 1
                        continue
                    tomar = min(disponible, por_pagar)
                    cash_allocations[account.id].append((ticket, tomar))
                    remaining[ticket.id] -= tomar
                    por_pagar -= tomar
                    if remaining[ticket.id] <= ZERO:
                        ticket_index += 1
                if por_pagar > ZERO:
                    raise SupplierCancellationError(
                        "No alcanza el saldo de los tickets para repartir las "
                        "cuentas."
                    )
            if any(importe > ZERO for importe in remaining.values()):
                raise SupplierCancellationError(
                    "El reparto dejo saldo sin asignar en un ticket."
                )

            # 4) Escritura: compensaciones -> retenciones -> pagos. Asi cada
            # paso valida el pendiente que dejo el anterior.
            compensation_service = SupplierCompensationService(
                self.current_user, audit_service=self.audit_service
            )
            compensations = [
                compensation_service.compensate(
                    supplier=supplier,
                    promissory_note=note,
                    ticket=ticket,
                    amount=amount,
                    compensation_date=fecha,
                    observations=(
                        f"Cancelacion de tickets: pagaré {note.source_code} "
                        f"aplicado al ticket {ticket.source_code}."
                    ),
                )
                for note, ticket, amount in compensation_allocations
            ]

            discounts = ledger.register_discounts(
                supplier=supplier,
                discounts=[
                    DiscountRequest(
                        document=ticket,
                        amount=amount,
                        reason=DISCOUNT_REASON,
                    )
                    for ticket, amount in discount_allocations
                ],
                discount_date=fecha,
            )

            reference = self._reference(sorted_tickets)
            observations = self._observations(
                ticket_documents,
                pending_by_ticket,
                note_documents,
                descuento,
                cuentas,
            )
            payments: list[SupplierPayment] = []
            for account, _importe in cuentas:
                allocations = cash_allocations[account.id]
                if not allocations:
                    continue
                total = sum((amount for _ticket, amount in allocations), ZERO)
                payments.append(
                    ledger.register_payment(
                        supplier=supplier,
                        amount=total,
                        method=self._method_for_account(account),
                        allocations=[
                            AllocationRequest(document=ticket, amount=amount)
                            for ticket, amount in allocations
                        ],
                        payment_date=fecha,
                        reference=reference,
                        observations=observations,
                        cash_account=account,
                    )
                )

            self.audit_service.record(
                user=self.current_user,
                module=AUDIT_MODULE,
                action="cancelar_tickets",
                record_ref=f"Supplier:{supplier.id}",
                new_value={
                    "supplier_id": supplier.id,
                    "supplier_name": supplier.name,
                    "cancellation_date": fecha.isoformat(),
                    "pagar": str(pagar),
                    "discount": str(descuento),
                    "cajas": [
                        {
                            "account_id": account.id,
                            "account_name": account.name,
                            "amount": str(importe),
                        }
                        for account, importe in cuentas
                    ],
                    "tickets": [
                        {
                            "document_id": ticket.id,
                            "code": ticket.source_code,
                            "amount": str(pending_by_ticket[ticket.id]),
                        }
                        for ticket in ticket_documents
                    ],
                    "notes": [
                        {
                            "document_id": note.id,
                            "code": note.source_code,
                            "amount": str(amount),
                        }
                        for note, amount in note_documents
                    ],
                    "compensations": [
                        {
                            "id": compensacion.id,
                            "note": compensacion.promissory_note.source_code,
                            "ticket": compensacion.ticket.source_code,
                            "amount": str(compensacion.amount),
                        }
                        for compensacion in compensations
                    ],
                    "discount_ids": [retencion.id for retencion in discounts],
                    "payments": [
                        {
                            "id": payment.id,
                            "number": payment.number,
                            "cash_box": payment.cash_box,
                            "amount": str(payment.amount),
                        }
                        for payment in payments
                    ],
                },
            )

        return CancellationResult(
            supplier=supplier,
            tickets=tuple(ticket_documents),
            note_applications=tuple(note_documents),
            discount=descuento,
            cajas=tuple(
                AccountAmount(account=account, amount=importe)
                for account, importe in cuentas
            ),
            pagar=pagar,
            compensations=tuple(compensations),
            discounts=tuple(discounts),
            payments=tuple(payments),
        )

    # ------------------------------------------------------------------
    # Validacion y armado
    # ------------------------------------------------------------------
    @staticmethod
    def _normalize_tickets(tickets: list[SupplierDocument]) -> list[int]:
        if not tickets:
            raise SupplierCancellationError(
                "Seleccione al menos un ticket a cancelar."
            )
        ids: list[int] = []
        seen: set[int] = set()
        for index, document in enumerate(tickets, start=1):
            if document is None or not isinstance(document, SupplierDocument):
                raise SupplierCancellationError(
                    f"El ticket {index} no es un documento."
                )
            if document.id in seen:
                raise SupplierCancellationError(
                    f"El documento {document.source_code} esta repetido."
                )
            seen.add(document.id)
            ids.append(document.id)
        return ids

    @staticmethod
    def _normalize_notes(notes: list[NoteApplication]):
        result: list[tuple[SupplierDocument, Decimal]] = []
        seen: set[int] = set()
        for index, application in enumerate(notes or [], start=1):
            document = getattr(application, "document", None)
            if document is None or not isinstance(document, SupplierDocument):
                raise SupplierCancellationError(
                    f"La aplicación {index} no tiene pagaré."
                )
            amount = _money(
                getattr(application, "amount", ZERO),
                field_name=f"la aplicación {index}",
            )
            if amount < ZERO:
                raise SupplierCancellationError(
                    f"La aplicación {index} no puede ser negativa."
                )
            if amount == ZERO:
                # El legacy permite dejar un pagaré en 0: no se aplica.
                continue
            if document.id in seen:
                raise SupplierCancellationError(
                    f"El pagaré {document.source_code} esta aplicado dos veces."
                )
            seen.add(document.id)
            result.append((document, amount))
        return result

    @staticmethod
    def _normalize_cash(
        cajas: list[AccountAmount] | None,
    ) -> list[tuple[CashAccount, Decimal]]:
        """Valida las cuentas elegidas y devuelve (cuenta, importe) normalizado.

        Las cuentas tienen que existir, estar activas y operar en ARS; el
        importe tiene que ser positivo. Una cuenta no puede repetirse: un mismo
        pago asienta un solo egreso por cuenta.
        """
        result: list[tuple[CashAccount, Decimal]] = []
        seen: set[int] = set()
        for index, item in enumerate(cajas or [], start=1):
            account = getattr(item, "account", None)
            if account is None or not isinstance(account, CashAccount):
                raise SupplierCancellationError(
                    f"La cuenta {index} de tesorería no es válida."
                )
            if account.id is None:
                raise SupplierCancellationError(
                    "La cuenta de tesorería seleccionada no existe."
                )
            account = CashAccount.get_or_none(CashAccount.id == account.id)
            if account is None:
                raise SupplierCancellationError(
                    "La cuenta de tesorería seleccionada no existe."
                )
            if account.id in seen:
                raise SupplierCancellationError(
                    f"La cuenta {account.name} está repetida."
                )
            if not account.active:
                raise SupplierCancellationError(
                    f"La cuenta {account.name} está inactiva."
                )
            if account.currency != CURRENCY:
                raise SupplierCancellationError(
                    f"La cuenta {account.name} no opera en {CURRENCY}."
                )
            amount = _money(
                getattr(item, "amount", ZERO),
                field_name=f"la cuenta {account.name}",
            )
            if amount < ZERO:
                raise SupplierCancellationError(
                    f"El importe de la cuenta {account.name} no puede ser "
                    "negativo."
                )
            if amount == ZERO:
                # Una fila en cero no se usa: la grilla del dialogo envia solo
                # las cuentas con importe.
                continue
            seen.add(account.id)
            result.append((account, amount))
        return result

    @staticmethod
    def _method_for_account(account: CashAccount) -> str:
        """Medio de pago que corresponde al tipo de cuenta elegida."""
        if account.kind == CashAccount.KIND_BANK:
            return SupplierPayment.METHOD_TRANSFER
        return SupplierPayment.METHOD_CASH

    @classmethod
    def resolve_legacy_accounts(cls) -> dict[str, CashAccount]:
        """Las cuentas historicas por nombre exacto (#1042).

        El legacy solo guardaba ``caja_1``, ``caja_2`` y ``otros``. La
        cancelacion y el backfill las resuelven por los nombres con los que se
        crean en Tesoreria. Si falta alguna, el error dice que hay que crearla
        ahi: no se inventan cuentas desde el flujo de cancelacion.
        """
        cuentas = {
            account.name: account
            for account in CashAccount.select().where(
                CashAccount.name.in_(LEGACY_ACCOUNT_NAMES)
            )
        }
        faltantes = [
            name for name in LEGACY_ACCOUNT_NAMES if name not in cuentas
        ]
        if faltantes:
            raise SupplierCancellationError(
                "Faltan cuentas de tesorería para las cajas del legacy: "
                + ", ".join(faltantes)
                + ". Créelas en Tesorería (o use las cuentas iniciales) antes de "
                "cancelar."
            )
        return {name: cuentas[name] for name in LEGACY_ACCOUNT_NAMES}

    @staticmethod
    def _load_document(
        document_id: int, supplier: Supplier, label: str
    ) -> SupplierDocument:
        document = SupplierDocument.get_or_none(SupplierDocument.id == document_id)
        if document is None:
            raise SupplierCancellationError(f"El {label} ya no existe.")
        if document.supplier_id != supplier.id:
            raise SupplierCancellationError(
                f"El documento {document.source_code} no es de este productor."
            )
        if not document.is_active:
            raise SupplierCancellationError(
                f"El documento {document.source_code} esta anulado."
            )
        return document

    @staticmethod
    def _reference(tickets: list[SupplierDocument]) -> str:
        codes = "/".join(ticket.source_code for ticket in tickets)
        return f"Cancelación de tickets {codes}"[:120]

    def _observations(
        self,
        tickets: list[SupplierDocument],
        pending_by_ticket: dict[int, Decimal],
        notes: list[tuple[SupplierDocument, Decimal]],
        discount: Decimal,
        cajas: list[tuple[CashAccount, Decimal]],
    ) -> str:
        detalle_tickets = ", ".join(
            f"{ticket.source_code} $ {pending_by_ticket[ticket.id]:,.2f}"
            for ticket in tickets
        )
        detalle_pagares = ", ".join(
            f"{note.source_code} $ {amount}" for note, amount in notes
        ) or "ninguno"
        detalle_cuentas = ", ".join(
            f"{account.name}=$ {amount}" for account, amount in cajas
        ) or "ninguna"
        return (
            f"Cancelacion de tickets. Tickets: {detalle_tickets}. "
            f"Pagarés aplicados: {detalle_pagares}. "
            f"Descuento: $ {discount}. "
            f"Cuentas: {detalle_cuentas}. Registrada por {self.current_user}."
        )[:2000]
