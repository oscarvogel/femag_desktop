"""Libro de movimientos e imputaciones de la cuenta corriente de proveedores (#940).

Con el maestro (#938) y los documentos importados (#939) la posicion con cada
productor existe, pero el legacy descontaba los pagos a mano del ``SALDO`` del
documento, sin rastro. Este servicio es el lugar donde FEMAG Desktop registra:

- el **saldo inicial** de cada documento importado (``opening_balance``): lo
  que el legacy tenia pendiente al corte. Los pagos que el legacy ya habia
  descontado quedan dentro de ese saldo; no se inventan como pagos;
- el **pago** a un proveedor, con su imputacion explicita a uno o varios
  tickets, parcial o total;
- la **anulacion** de un pago, que revierte solo las imputaciones de ese pago.

El saldo de un proveedor a cualquier fecha es la suma de sus movimientos hasta
esa fecha. Positivo es lo que la empresa le debe al proveedor.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from peewee import JOIN, IntegrityError, fn

from app.models.base import utc_now
from app.models.security import User
from app.models.suppliers import (
    Supplier,
    SupplierAccountMovement,
    SupplierDiscount,
    SupplierDocument,
    SupplierPayment,
    SupplierPaymentAllocation,
)
from app.models.system import NumberSequence
from app.models.treasury import CashAccount, CashMovement
from app.services.audit_service import AuditService
from app.services.permission_service import PermissionService
from app.services.treasury_service import CURRENCY, TreasuryError, TreasuryService

PAYMENT_SEQUENCE_NAME = "supplier_payment_order"
AUDIT_MODULE = "Cuenta corriente proveedores"
# Item de menu cuyo permiso gobierna la pantalla y sus acciones (#941).
MENU_SECTION = "Producción"
MENU_TITLE = "Cuenta corriente productores"
CENT = Decimal("0.01")
ZERO = Decimal("0.00")
# Las cuentas con los nombres del legacy mapean a su caja para que el filtro
# de la pestana Pagos siga funcionando mientras no migre a cuentas (#1042).
CASH_BOX_BY_ACCOUNT_NAME = {
    "Caja 1": SupplierPayment.CASH_BOX_1,
    "Caja 2": SupplierPayment.CASH_BOX_2,
    "Otros/Cheques": SupplierPayment.CASH_BOX_OTHER,
}


class SupplierLedgerError(ValueError):
    pass


@dataclass(frozen=True)
class AllocationRequest:
    """Lo que se quiere imputar de un pago a un documento."""

    document: SupplierDocument
    amount: Decimal


@dataclass(frozen=True)
class DiscountRequest:
    """La retencion que se aplica a un ticket junto con el pago (#1006).

    No sale plata de la caja: la deuda del ticket baja igual. El motivo lo
    escribe el operador (el legacy guarda el texto ``Descuento aplicado`` y no
    dice mas).
    """

    document: SupplierDocument
    amount: Decimal
    reason: str | None = None


def _money(value, *, field: str) -> Decimal:
    try:
        amount = Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise SupplierLedgerError(f"Importe invalido en {field}.") from exc
    if not amount.is_finite():
        raise SupplierLedgerError(f"Importe invalido en {field}.")
    return amount


def _sum(query) -> Decimal:
    value = query.scalar()
    return Decimal(str(value or 0)).quantize(CENT, rounding=ROUND_HALF_UP)


def opening_sign(document: SupplierDocument) -> int:
    """El ticket es deuda de la empresa (+); el pagare, del productor (-)."""
    return 1 if document.kind == SupplierDocument.KIND_TICKET else -1


def _has_menu_permission(user: User | None, action: str) -> bool:
    if user is None or not getattr(user, "active", False):
        return False
    if PermissionService.is_administrator(user):
        return True
    return PermissionService().has_permission(user, MENU_SECTION, action, MENU_TITLE)


def can_register_payments(user: User | None) -> bool:
    return _has_menu_permission(user, "crear")


def can_annul_payments(user: User | None) -> bool:
    return _has_menu_permission(user, "anular")


def can_print_payment_receipts(user: User | None) -> bool:
    """El recibo es una impresion: usa el permiso ``imprimir`` del menu (#1019)."""
    return _has_menu_permission(user, "imprimir")


class SupplierLedgerService:
    def __init__(self, current_user: str, audit_service: AuditService | None = None):
        current_user = (current_user or "").strip()
        if not current_user:
            raise SupplierLedgerError("El libro necesita un usuario responsable.")
        self.current_user = current_user
        self.audit_service = audit_service or AuditService()

    # ------------------------------------------------------------------
    # Saldo inicial
    # ------------------------------------------------------------------
    def open_ledger_from_imports(self, cutoff: date | None = None) -> int:
        """Crea el saldo inicial de cada documento importado que no lo tenga.

        Es idempotente: correrlo dos veces no duplica movimientos. Devuelve la
        cantidad de saldos iniciales creados.
        """
        pending = (
            SupplierDocument.select()
            .join(
                SupplierAccountMovement,
                JOIN.LEFT_OUTER,
                on=(
                    (SupplierAccountMovement.document == SupplierDocument.id)
                    & (
                        SupplierAccountMovement.movement_type
                        == SupplierAccountMovement.TYPE_OPENING_BALANCE
                    )
                ),
            )
            .where(SupplierAccountMovement.id.is_null())
            .order_by(SupplierDocument.id)
        )
        created = 0
        database = SupplierAccountMovement._meta.database
        with database.atomic():
            for document in pending:
                if self._ensure_opening(document, cutoff=cutoff)[1]:
                    created += 1
        return created

    def open_document_balance(
        self, document: SupplierDocument, *, movement_date: date | None = None
    ) -> tuple[SupplierAccountMovement, bool]:
        """Abre el saldo inicial de un documento con la fecha que se indique.

        Es la via publica para abrir un documento que no viene del legacy: un
        pagaré emitido en FEMAG Desktop (#1004) se abre con su **fecha de
        emision**, no con la fecha en que se importo.
        """
        return self._ensure_opening(document, cutoff=movement_date)

    def _ensure_opening(
        self, document: SupplierDocument, *, cutoff: date | None = None
    ) -> tuple[SupplierAccountMovement, bool]:
        source_ref = f"SupplierDocument:{document.id}:opening"
        existing = SupplierAccountMovement.get_or_none(
            SupplierAccountMovement.source_ref == source_ref
        )
        if existing is not None:
            return existing, False
        imported_at = document.imported_at
        movement_date = cutoff or (
            imported_at.date() if hasattr(imported_at, "date") else date.today()
        )
        balance = Decimal(str(document.balance)).quantize(CENT)
        nativo = document.is_native
        movement = SupplierAccountMovement.create(
            supplier=document.supplier_id,
            document=document,
            movement_type=SupplierAccountMovement.TYPE_OPENING_BALANCE,
            amount=balance * opening_sign(document),
            currency=document.currency,
            movement_date=movement_date,
            description=(
                (
                    f"Pagaré emitido - {document.kind_label} {document.source_code}"
                    if nativo
                    else f"Saldo inicial importado - {document.kind_label} "
                    f"{document.source_code}"
                )
            )[:200],
            observations=(
                "Pagaré emitido en FEMAG Desktop. Es crédito del productor: "
                "reduce la deuda de la empresa con él."
                if nativo
                else (
                    "Saldo pendiente en el legacy al corte. Los pagos que el legacy "
                    "ya habia descontado no se reconstruyen: no hay dato de que pago "
                    "cancelo que documento."
                )
            ),
            source_ref=source_ref,
            created_by=self.current_user,
        )
        return movement, True

    # ------------------------------------------------------------------
    # Consultas
    # ------------------------------------------------------------------
    @staticmethod
    def allocated_amount(document: SupplierDocument) -> Decimal:
        """Lo imputado al documento por pagos activos."""
        return _sum(
            SupplierPaymentAllocation.select(fn.SUM(SupplierPaymentAllocation.amount))
            .join(SupplierPayment)
            .where(
                SupplierPaymentAllocation.document == document,
                SupplierPayment.status == SupplierPayment.STATUS_ACTIVE,
            )
        )

    @staticmethod
    def compensated_amount(document: SupplierDocument) -> Decimal:
        """Lo compensado del documento contra el otro documento (#1005).

        Una compensacion toca los dos lados: el pagaré que se consume y el
        ticket que lo cancela. Los dos pendientes bajan por el mismo importe.
        """
        from app.models.suppliers import SupplierCompensation

        return _sum(
            SupplierCompensation.select(fn.SUM(SupplierCompensation.amount))
            .where(
                SupplierCompensation.status == SupplierCompensation.STATUS_ACTIVE,
                (
                    (SupplierCompensation.promissory_note == document)
                    | (SupplierCompensation.ticket == document)
                ),
            )
        )

    @staticmethod
    def discounted_amount(document: SupplierDocument) -> Decimal:
        """Lo retenido del documento (#1006).

        Una retencion baja la deuda del ticket sin que salga plata de la caja.
        """
        from app.models.suppliers import SupplierDiscount

        return _sum(
            SupplierDiscount.select(fn.SUM(SupplierDiscount.amount))
            .where(
                SupplierDiscount.status == SupplierDiscount.STATUS_ACTIVE,
                SupplierDiscount.ticket == document,
            )
        )

    @classmethod
    def document_pending(cls, document: SupplierDocument) -> Decimal:
        """Saldo pendiente del documento: importado menos lo que ya se uso.

        ```
        pendiente = saldo − Σ(pagos) − Σ(compensaciones) − Σ(retenciones)
        ```

        Un documento anulado no tiene pendiente: no es deuda (#1004).
        """
        if not document.is_active:
            return ZERO
        balance = Decimal(str(document.balance)).quantize(CENT)
        return (
            balance
            - cls.allocated_amount(document)
            - cls.compensated_amount(document)
            - cls.discounted_amount(document)
        )

    @staticmethod
    def balance(supplier: Supplier, at: date | None = None) -> Decimal:
        """Saldo del proveedor a una fecha, como suma de sus movimientos."""
        query = SupplierAccountMovement.select(
            fn.SUM(SupplierAccountMovement.amount)
        ).where(SupplierAccountMovement.supplier == supplier)
        if at is not None:
            query = query.where(SupplierAccountMovement.movement_date <= at)
        return _sum(query)

    @staticmethod
    def balances(at: date | None = None) -> dict[int, Decimal]:
        """Saldo de cada proveedor con movimientos, a una fecha."""
        query = SupplierAccountMovement.select(
            SupplierAccountMovement.supplier,
            fn.SUM(SupplierAccountMovement.amount).alias("total"),
        ).group_by(SupplierAccountMovement.supplier)
        if at is not None:
            query = query.where(SupplierAccountMovement.movement_date <= at)
        return {
            row.supplier_id: Decimal(str(row.total or 0)).quantize(CENT)
            for row in query
        }

    # ------------------------------------------------------------------
    # Pagos
    # ------------------------------------------------------------------
    def register_payment(
        self,
        *,
        supplier: Supplier,
        amount,
        method: str,
        allocations: list[AllocationRequest],
        payment_date: date | None = None,
        reference: str | None = None,
        observations: str | None = None,
        idempotency_key: str | None = None,
        discounts: list[DiscountRequest] | None = None,
        cash_box: str | None = None,
        cash_account: CashAccount | None = None,
    ) -> SupplierPayment:
        if supplier is None or not isinstance(supplier, Supplier):
            raise SupplierLedgerError("Debe seleccionar un proveedor.")
        total = _money(amount, field="el pago")
        if total <= ZERO:
            raise SupplierLedgerError("El importe del pago debe ser mayor a cero.")
        method = (method or "").strip()
        if method not in SupplierPayment.METHODS:
            raise SupplierLedgerError(f"Medio de pago invalido: {method!r}.")
        idempotency_key = (idempotency_key or "").strip() or None
        if idempotency_key and len(idempotency_key) > 64:
            raise SupplierLedgerError("La clave de idempotencia es demasiado larga.")
        cash_account = self._resolve_cash_account(cash_account)
        if cash_account is not None:
            # La cuenta manda: el filtro por caja del legacy se deriva de ella.
            cash_box = CASH_BOX_BY_ACCOUNT_NAME.get(cash_account.name)
        else:
            cash_box = (cash_box or "").strip() or None
            if cash_box is not None and cash_box not in SupplierPayment.CASH_BOXES:
                raise SupplierLedgerError(f"Caja invalida: {cash_box!r}.")
        reference = (reference or "").strip() or None
        observations = (observations or "").strip() or None
        normalized = self._normalize_allocations(supplier, allocations, total)
        normalized_discounts = self._normalize_discounts(supplier, discounts or [])

        database = SupplierPayment._meta.database
        try:
            with database.atomic():
                if idempotency_key:
                    existing = self._payment_for_key(idempotency_key)
                    if existing is not None:
                        return self._resolve_idempotent(existing, supplier, total)
                # La retencion se valida contra el pendiente **despues** de la
                # imputacion del propio pago: el ticket nunca queda en
                # negativo (#1006).
                por_document: dict[int, Decimal] = {}
                for document, allocation in normalized:
                    por_document[document.id] = por_document.get(document.id, ZERO) + allocation
                for document, discount, _reason in normalized_discounts:
                    por_document[document.id] = por_document.get(document.id, ZERO) + discount
                for document, allocation in normalized:
                    pending = self.document_pending(document)
                    cubierto = por_document.get(document.id, ZERO)
                    if cubierto > pending:
                        raise SupplierLedgerError(
                            f"El {document.kind_label.lower()} {document.source_code} "
                            f"tiene un saldo pendiente de {pending:,.2f}: "
                            f"imputar y retener {cubierto:,.2f} lo dejaria en "
                            "negativo."
                        )
                payment = SupplierPayment.create(
                    number=self._next_payment_number(),
                    idempotency_key=idempotency_key,
                    supplier=supplier,
                    payment_date=payment_date or date.today(),
                    amount=total,
                    method=method,
                    cash_box=cash_box,
                    cash_account=cash_account,
                    reference=reference,
                    observations=observations,
                    created_by=self.current_user,
                )
                for sequence, (document, allocation) in enumerate(normalized, start=1):
                    self._ensure_opening(document)
                    SupplierPaymentAllocation.create(
                        payment=payment,
                        document=document,
                        amount=allocation,
                        sequence=sequence,
                    )
                    SupplierAccountMovement.create(
                        supplier=supplier,
                        document=document,
                        payment=payment,
                        movement_type=SupplierAccountMovement.TYPE_PAYMENT,
                        amount=-allocation,
                        currency=payment.currency,
                        movement_date=payment.payment_date,
                        description=(
                            f"Pago {payment.number} - imputado a "
                            f"{document.kind_label.lower()} {document.source_code}"
                        )[:200],
                        observations=observations
                        or f"Pago {method} registrado por {self.current_user}.",
                        source_ref=f"SupplierPayment:{payment.id}:document:{document.id}",
                        created_by=self.current_user,
                    )
                # Las retenciones van con su propio registro y su propio
                # movimiento: no son caja, pero la deuda del ticket baja.
                for document, discount, reason in normalized_discounts:
                    retencion = SupplierDiscount.create(
                        supplier=supplier,
                        ticket=document,
                        amount=discount,
                        currency=payment.currency,
                        discount_date=payment.payment_date,
                        reason=reason,
                        payment=payment,
                        created_by=self.current_user,
                        status=SupplierDiscount.STATUS_ACTIVE,
                    )
                    SupplierAccountMovement.create(
                        supplier=supplier,
                        document=document,
                        payment=payment,
                        discount=retencion,
                        movement_type=SupplierAccountMovement.TYPE_DISCOUNT,
                        amount=-discount,
                        currency=payment.currency,
                        movement_date=payment.payment_date,
                        description=(
                            f"Retencion sobre {document.kind_label.lower()} "
                            f"{document.source_code}"
                        )[:200],
                        observations=reason
                        or (
                            f"Retencion registrada por {self.current_user}. No "
                            "sale plata de la caja."
                        ),
                        source_ref=f"SupplierDiscount:{retencion.id}:movement",
                        created_by=self.current_user,
                    )
                if cash_account is not None:
                    self._register_payment_cash_movement(
                        payment,
                        supplier,
                        cash_account,
                        reference=reference,
                        observations=observations,
                    )
                self.audit_service.record(
                    user=self.current_user,
                    module=AUDIT_MODULE,
                    action="registrar_pago_proveedor",
                    record_ref=f"SupplierPayment:{payment.id}",
                    new_value={
                        "supplier_id": supplier.id,
                        "number": payment.number,
                        "amount": str(total),
                        "method": method,
                        "cash_box": cash_box,
                        "cash_account_id": (
                            cash_account.id if cash_account is not None else None
                        ),
                        "payment_date": payment.payment_date.isoformat(),
                        "reference": reference,
                        "allocations": [
                            {"document_id": document.id, "amount": str(allocation)}
                            for document, allocation in normalized
                        ],
                        "discounts": [
                            {
                                "document_id": document.id,
                                "amount": str(discount),
                                "reason": reason,
                            }
                            for document, discount, reason in normalized_discounts
                        ],
                    },
                )
        except IntegrityError as exc:
            if idempotency_key:
                existing = self._payment_for_key(idempotency_key)
                if existing is not None:
                    return self._resolve_idempotent(existing, supplier, total)
            raise SupplierLedgerError(f"No se pudo registrar el pago: {exc}") from exc
        return payment

    @staticmethod
    def _resolve_cash_account(cash_account) -> CashAccount | None:
        """Valida la cuenta de tesoreria antes de asentar el pago (#1042).

        La cuenta tiene que existir, estar activa y operar en ARS: si no, el
        egreso quedaria en un libro que no se puede consultar. La validacion se
        repite en :class:`TreasuryService`, pero aca se traduce a
        ``SupplierLedgerError`` para que la pantalla muestre el motivo real.
        """
        if cash_account is None:
            return None
        if not isinstance(cash_account, CashAccount):
            raise SupplierLedgerError("La cuenta de tesoreria indicada no es valida.")
        try:
            account = CashAccount.get_by_id(cash_account.id)
        except CashAccount.DoesNotExist as exc:
            raise SupplierLedgerError(
                "La cuenta de tesoreria seleccionada no existe."
            ) from exc
        if not account.active:
            raise SupplierLedgerError(f"La cuenta {account.name} esta inactiva.")
        if account.currency != CURRENCY:
            raise SupplierLedgerError(
                f"La cuenta {account.name} no opera en {CURRENCY}."
            )
        return account

    def _register_payment_cash_movement(
        self,
        payment: SupplierPayment,
        supplier: Supplier,
        account: CashAccount,
        *,
        reference: str | None,
        observations: str | None,
    ) -> CashMovement:
        """Asienta el egreso del pago en el libro de la cuenta elegida (#1042).

        Se hace dentro de la transaccion del pago: si el movimiento falla, el
        pago no queda registrado. ``source_ref`` lo ata al pago, asi que un
        reintento devuelve el mismo movimiento en vez de duplicarlo.
        """
        try:
            return TreasuryService(self.current_user).register_movement(
                account=account,
                movement_date=payment.payment_date,
                direction=CashMovement.DIRECTION_OUT,
                amount=payment.amount,
                concept=f"Pago {payment.number}"[:120],
                detail=reference or observations,
                source=CashMovement.SOURCE_PAYMENT,
                payment=payment,
                supplier=supplier,
                source_ref=f"SupplierPayment:{payment.id}:cash",
            )
        except TreasuryError as exc:
            raise SupplierLedgerError(str(exc)) from exc

    # ------------------------------------------------------------------
    # Retenciones sin pago (#1037)
    # ------------------------------------------------------------------
    def register_discounts(
        self,
        *,
        supplier: Supplier,
        discounts: list[DiscountRequest],
        discount_date: date | None = None,
    ) -> list[SupplierDiscount]:
        """Crea las retenciones y sus movimientos **sin** un pago asociado.

        La cancelacion de tickets puede tener efectivo cero: todo lo que no
        cubren los pagarés se reparte entre las cajas y la retencion. En ese
        caso la retencion necesita existir por si sola, con su movimiento, y no
        como parte de un ``SupplierPayment``. Reutiliza la misma validacion y
        la misma forma de movimiento que ``register_payment`` para que el libro
        no tenga dos versiones de la misma operacion.
        """
        if supplier is None or not isinstance(supplier, Supplier):
            raise SupplierLedgerError("Debe seleccionar un proveedor.")
        normalized = self._normalize_discounts(supplier, discounts or [])
        if not normalized:
            return []
        fecha = discount_date or date.today()
        database = SupplierDiscount._meta.database
        creadas: list[SupplierDiscount] = []
        with database.atomic():
            # Lo retenido en esta llamada se acumula por documento: dos
            # retenciones al mismo ticket no pueden superar juntas el pendiente.
            por_documento: dict[int, Decimal] = {}
            for document, amount, _reason in normalized:
                por_documento[document.id] = (
                    por_documento.get(document.id, ZERO) + amount
                )
            for document, total in por_documento.items():
                pending = self.document_pending(
                    SupplierDocument.get_by_id(document)
                )
                if total > pending:
                    raise SupplierLedgerError(
                        f"La retencion de {total:,.2f} supera el saldo pendiente "
                        f"de {pending:,.2f}: el documento quedaria en negativo."
                    )
            for document, amount, reason in normalized:
                retencion = SupplierDiscount.create(
                    supplier=supplier,
                    ticket=document,
                    amount=amount,
                    currency="ARS",
                    discount_date=fecha,
                    reason=reason,
                    payment=None,
                    created_by=self.current_user,
                    status=SupplierDiscount.STATUS_ACTIVE,
                )
                SupplierAccountMovement.create(
                    supplier=supplier,
                    document=document,
                    payment=None,
                    discount=retencion,
                    movement_type=SupplierAccountMovement.TYPE_DISCOUNT,
                    amount=-amount,
                    currency=retencion.currency,
                    movement_date=fecha,
                    description=(
                        f"Retencion sobre {document.kind_label.lower()} "
                        f"{document.source_code}"
                    )[:200],
                    observations=reason
                    or (
                        f"Retencion registrada por {self.current_user}. No "
                        "sale plata de la caja."
                    ),
                    source_ref=f"SupplierDiscount:{retencion.id}:movement",
                    created_by=self.current_user,
                )
                creadas.append(retencion)
        return creadas

    @staticmethod
    def _normalize_allocations(
        supplier: Supplier, allocations: list[AllocationRequest], total: Decimal
    ) -> list[tuple[SupplierDocument, Decimal]]:
        if not allocations:
            raise SupplierLedgerError(
                "El pago debe imputarse al menos a un documento."
            )
        normalized: list[tuple[SupplierDocument, Decimal]] = []
        seen: set[int] = set()
        for index, request in enumerate(allocations, start=1):
            document = getattr(request, "document", None)
            if document is None or not isinstance(document, SupplierDocument):
                raise SupplierLedgerError(f"La imputacion {index} no tiene documento.")
            document = SupplierDocument.get_by_id(document.id)
            if document.supplier_id != supplier.id:
                raise SupplierLedgerError(
                    f"El documento {document.source_code} no es de este proveedor."
                )
            if document.kind != SupplierDocument.KIND_TICKET:
                raise SupplierLedgerError(
                    f"El {document.kind_label.lower()} {document.source_code} es deuda "
                    "del productor con la empresa: un pago al productor no lo cancela."
                )
            if document.id in seen:
                raise SupplierLedgerError(
                    f"El documento {document.source_code} esta imputado dos veces."
                )
            seen.add(document.id)
            amount = _money(request.amount, field=f"la imputacion {index}")
            if amount <= ZERO:
                raise SupplierLedgerError(
                    f"La imputacion {index} debe ser mayor a cero."
                )
            normalized.append((document, amount))
        allocated = sum((amount for _, amount in normalized), ZERO)
        if allocated != total:
            raise SupplierLedgerError(
                f"Las imputaciones suman {allocated:,.2f} y el pago es de "
                f"{total:,.2f}: tienen que coincidir."
            )
        return normalized

    @staticmethod
    def _normalize_discounts(
        supplier: Supplier, discounts: list[DiscountRequest]
    ) -> list[tuple[SupplierDocument, Decimal, str | None]]:
        """Valida las retenciones (#1006) y las deja listas para registrar."""
        normalized: list[tuple[SupplierDocument, Decimal, str | None]] = []
        for index, request in enumerate(discounts, start=1):
            document = getattr(request, "document", None)
            if document is None or not isinstance(document, SupplierDocument):
                raise SupplierLedgerError(f"La retencion {index} no tiene documento.")
            document = SupplierDocument.get_by_id(document.id)
            if document.supplier_id != supplier.id:
                raise SupplierLedgerError(
                    f"El documento {document.source_code} no es de este proveedor."
                )
            if document.kind != SupplierDocument.KIND_TICKET:
                raise SupplierLedgerError(
                    f"La retencion {index} no es sobre un ticket de materia prima: "
                    "solo los tickets se retienen."
                )
            amount = _money(request.amount, field=f"la retencion {index}")
            if amount <= ZERO:
                raise SupplierLedgerError(
                    f"La retencion {index} debe ser mayor a cero."
                )
            reason = (getattr(request, "reason", "") or "").strip() or None
            normalized.append((document, amount, reason))
        return normalized

    @staticmethod
    def _payment_for_key(idempotency_key: str) -> SupplierPayment | None:
        return SupplierPayment.get_or_none(
            SupplierPayment.idempotency_key == idempotency_key
        )

    @staticmethod
    def _resolve_idempotent(
        existing: SupplierPayment, supplier: Supplier, total: Decimal
    ) -> SupplierPayment:
        if existing.supplier_id != supplier.id or Decimal(str(existing.amount)) != total:
            raise SupplierLedgerError("La clave de idempotencia ya fue usada por otro pago.")
        if existing.status == SupplierPayment.STATUS_ANNULLED:
            raise SupplierLedgerError("El pago ya fue registrado y anulado.")
        return existing

    def _next_payment_number(self) -> str:
        sequence, _ = NumberSequence.get_or_create(
            name=PAYMENT_SEQUENCE_NAME, defaults={"current_number": 0}
        )
        for _ in range(5):
            updated = (
                NumberSequence.update(current_number=NumberSequence.current_number + 1)
                .where(
                    NumberSequence.id == sequence.id,
                    NumberSequence.current_number == sequence.current_number,
                )
                .execute()
            )
            if updated:
                return f"OPP-{sequence.current_number + 1:08d}"
            sequence = NumberSequence.get_by_id(sequence.id)
        raise SupplierLedgerError("No se pudo obtener el siguiente numero de pago.")

    # ------------------------------------------------------------------
    # Anulacion
    # ------------------------------------------------------------------
    def annul_payment(
        self,
        payment: SupplierPayment,
        *,
        authorized_by: User,
        reason: str | None = None,
    ) -> SupplierPayment:
        if payment is None or not isinstance(payment, SupplierPayment):
            raise SupplierLedgerError("Debe seleccionar un pago.")
        if authorized_by is None or not isinstance(authorized_by, User) or not authorized_by.active:
            raise PermissionError("La anulacion requiere un usuario habilitado.")
        if authorized_by.username != self.current_user:
            raise PermissionError(
                "La anulacion debe realizarse con la sesion del usuario autorizado."
            )
        if not can_annul_payments(authorized_by):
            raise PermissionError("No tiene permiso para anular pagos a productores.")
        reason = (reason or "").strip()
        if not reason:
            raise SupplierLedgerError("Debe indicar el motivo de la anulacion.")

        database = SupplierPayment._meta.database
        with database.atomic():
            payment = SupplierPayment.get_by_id(payment.id)
            if payment.status == SupplierPayment.STATUS_ANNULLED:
                raise SupplierLedgerError("El pago ya esta anulado.")
            originals = list(
                SupplierAccountMovement.select()
                .where(
                    SupplierAccountMovement.payment == payment,
                    SupplierAccountMovement.movement_type
                    == SupplierAccountMovement.TYPE_PAYMENT,
                )
                .order_by(SupplierAccountMovement.id)
            )
            if not originals:
                raise SupplierLedgerError("No se encontraron los movimientos del pago.")
            annulled_at = utc_now()
            reversal_ids = []
            for original in originals:
                reversal = SupplierAccountMovement.create(
                    supplier=original.supplier_id,
                    document=original.document_id,
                    payment=payment,
                    movement_type=SupplierAccountMovement.TYPE_PAYMENT_REVERSAL,
                    amount=-Decimal(str(original.amount)),
                    currency=original.currency,
                    movement_date=annulled_at.date(),
                    description=f"Anulacion pago {payment.number}"[:200],
                    observations=reason,
                    source_ref=f"{original.source_ref}:annulment",
                    is_reversal=True,
                    reverses=original,
                    created_by=self.current_user,
                )
                reversal_ids.append(reversal.id)
            payment.status = SupplierPayment.STATUS_ANNULLED
            payment.annulled_at = annulled_at
            payment.annulled_by = authorized_by.username
            payment.annulment_reason = reason
            payment.save()
            cash_reversal_id = self._reverse_payment_cash_movement(payment, reason)
            self.audit_service.record(
                user=self.current_user,
                module=AUDIT_MODULE,
                action="anular_pago_proveedor",
                record_ref=f"SupplierPayment:{payment.id}",
                old_value={"status": SupplierPayment.STATUS_ACTIVE, "amount": str(payment.amount)},
                new_value={
                    "status": payment.status,
                    "annulled_at": annulled_at.isoformat(timespec="seconds"),
                    "annulled_by": authorized_by.username,
                    "annulment_reason": reason,
                    "reversal_movement_ids": reversal_ids,
                    "cash_reversal_movement_id": cash_reversal_id,
                },
            )
        return payment

    def _reverse_payment_cash_movement(
        self, payment: SupplierPayment, reason: str
    ) -> int | None:
        """Revierte el egreso del pago en la cuenta, si lo tiene (#1042).

        El movimiento original no se borra: se le agrega el reverso con
        :meth:`TreasuryService.reverse_movement`, que es idempotente por
        movimiento. Un pago historico sin movimiento de caja no hace nada.
        """
        movimiento = (
            CashMovement.select()
            .where(
                CashMovement.payment == payment,
                CashMovement.source == CashMovement.SOURCE_PAYMENT,
            )
            .order_by(CashMovement.id)
            .first()
        )
        if movimiento is None:
            return None
        try:
            reversal = TreasuryService(self.current_user).reverse_movement(
                movimiento, reason=reason
            )
        except TreasuryError as exc:
            raise SupplierLedgerError(str(exc)) from exc
        return reversal.id

    # ------------------------------------------------------------------
    # Anulacion de una retencion (#1006)
    # ------------------------------------------------------------------
    def annul_discount(
        self,
        discount: SupplierDiscount,
        *,
        authorized_by: User,
        reason: str | None = None,
    ) -> SupplierDiscount:
        """Anula una retencion: el pendiente del ticket vuelve."""
        if discount is None or not isinstance(discount, SupplierDiscount):
            raise SupplierLedgerError("Debe seleccionar una retencion.")
        if authorized_by is None or not isinstance(authorized_by, User) or not authorized_by.active:
            raise PermissionError("La anulacion requiere un usuario habilitado.")
        if authorized_by.username != self.current_user:
            raise PermissionError(
                "La anulacion debe realizarse con la sesion del usuario autorizado."
            )
        if not can_annul_payments(authorized_by):
            raise PermissionError("No tiene permiso para anular pagos a productores.")
        reason = (reason or "").strip()
        if not reason:
            raise SupplierLedgerError("Debe indicar el motivo de la anulacion.")

        database = SupplierDiscount._meta.database
        with database.atomic():
            discount = SupplierDiscount.get_by_id(discount.id)
            if discount.status == SupplierDiscount.STATUS_ANNULLED:
                raise SupplierLedgerError("La retencion ya esta anulada.")
            originales = list(
                SupplierAccountMovement.select()
                .where(
                    SupplierAccountMovement.discount == discount,
                    SupplierAccountMovement.movement_type
                    == SupplierAccountMovement.TYPE_DISCOUNT,
                )
                .order_by(SupplierAccountMovement.id)
            )
            if not originales:
                raise SupplierLedgerError(
                    "No se encontraron los movimientos de la retencion."
                )
            annulled_at = utc_now()
            reversal_ids = []
            for original in originales:
                reversal = SupplierAccountMovement.create(
                    supplier=original.supplier_id,
                    document=original.document_id,
                    payment=original.payment_id,
                    discount=discount,
                    movement_type=SupplierAccountMovement.TYPE_DISCOUNT_REVERSAL,
                    amount=-Decimal(str(original.amount)),
                    currency=original.currency,
                    movement_date=annulled_at.date(),
                    description="Anulacion retencion"[:200],
                    observations=reason,
                    source_ref=f"{original.source_ref}:annulment",
                    is_reversal=True,
                    reverses=original,
                    created_by=self.current_user,
                )
                reversal_ids.append(reversal.id)
            discount.status = SupplierDiscount.STATUS_ANNULLED
            discount.annulled_at = annulled_at
            discount.annulled_by = authorized_by.username
            discount.annulment_reason = reason
            discount.save()
            self.audit_service.record(
                user=self.current_user,
                module=AUDIT_MODULE,
                action="anular_retencion_proveedor",
                record_ref=f"SupplierDiscount:{discount.id}",
                old_value={
                    "status": SupplierDiscount.STATUS_ACTIVE,
                    "amount": str(discount.amount),
                },
                new_value={
                    "status": discount.status,
                    "annulled_at": annulled_at.isoformat(timespec="seconds"),
                    "annulled_by": authorized_by.username,
                    "annulment_reason": reason,
                    "reversal_movement_ids": reversal_ids,
                },
            )
        return discount
