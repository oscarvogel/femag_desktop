"""Compensacion entre un pagaré y un ticket del mismo productor (#1005).

En el legacy, el anticipo se consumia a mano: el operador editaba el documento
y le bajaba el ``SALDO`` sin dejar rastro. Acá la compensacion es una
operacion propia, con los dos documentos que toca, el importe, la fecha, el
responsable y el motivo.

Que hace en el libro:

- **Dos movimientos de igual magnitud y signo opuesto**: uno contra el pagaré
  (+) y otro contra el ticket (−). El **neto del productor no cambia**: «A
  pagar» baja lo que baja el ticket y «A cobrar» baja lo que baja el pagaré.
  Lo que cambia es que los dos documentos quedan con menos saldo pendiente.
- Los pendientes de los dos documentos bajan por el mismo importe.

La compensacion no se borra ni se edita: se **anula**, y la anulacion devuelve
el pendiente a los dos documentos con los movimientos contrarios.
"""

from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from app.models.base import utc_now
from app.models.security import User
from app.models.suppliers import (
    Supplier,
    SupplierAccountMovement,
    SupplierCompensation,
    SupplierDocument,
)
from app.services.audit_service import AuditService
from app.services.permission_service import PermissionService
from app.services.supplier_ledger_service import (
    AUDIT_MODULE,
    MENU_SECTION,
    MENU_TITLE,
    SupplierLedgerService,
    can_annul_payments,
)

CENT = Decimal("0.01")
ZERO = Decimal("0.00")


class SupplierCompensationError(ValueError):
    """Error de negocio al compensar o anular una compensacion."""


def can_compensate(user: User | None) -> bool:
    """Permiso para compensar un pagaré contra un ticket.

    Es el mismo permiso ``crear`` de "Cuenta corriente productores": compensar
    es, como registrar un pago, una operacion de la cuenta corriente.
    """
    if user is None or not getattr(user, "active", False):
        return False
    if PermissionService.is_administrator(user):
        return True
    return PermissionService().has_permission(user, MENU_SECTION, "crear", MENU_TITLE)


class SupplierCompensationService:
    """Compensa pagarés contra tickets y anula las compensaciones."""

    def __init__(
        self,
        current_user: str,
        audit_service: AuditService | None = None,
    ):
        current_user = (current_user or "").strip()
        if not current_user:
            raise SupplierCompensationError(
                "La compensacion necesita un usuario responsable."
            )
        self.current_user = current_user
        self.audit_service = audit_service or AuditService()

    # ------------------------------------------------------------------
    # Compensacion
    # ------------------------------------------------------------------
    def compensate(
        self,
        *,
        supplier: Supplier,
        promissory_note: SupplierDocument,
        ticket: SupplierDocument,
        amount,
        compensation_date: date | None = None,
        observations: str | None = None,
    ) -> SupplierCompensation:
        """Compensa un pagaré contra un ticket del mismo productor."""
        if supplier is None or not isinstance(supplier, Supplier):
            raise SupplierCompensationError("Debe seleccionar un productor.")
        supplier = Supplier.get_by_id(supplier.id)
        pagaré = self._document(promissory_note, "pagaré")
        ticket = self._document(ticket, "ticket")

        if pagaré.kind != SupplierDocument.KIND_PROMISSORY_NOTE:
            raise SupplierCompensationError(
                f"El documento {pagaré.source_code} no es un pagaré."
            )
        if ticket.kind != SupplierDocument.KIND_TICKET:
            raise SupplierCompensationError(
                f"El documento {ticket.source_code} no es un ticket de materia prima."
            )
        if pagaré.id == ticket.id:
            raise SupplierCompensationError(
                "El pagaré y el ticket tienen que ser dos documentos distintos."
            )
        if pagaré.supplier_id != supplier.id or ticket.supplier_id != supplier.id:
            raise SupplierCompensationError(
                "El pagaré y el ticket tienen que ser del mismo productor."
            )
        if not pagaré.is_active or not ticket.is_active:
            raise SupplierCompensationError(
                "No se puede compensar un documento anulado."
            )

        try:
            valor = Decimal(str(amount)).quantize(CENT, rounding=ROUND_HALF_UP)
        except (InvalidOperation, TypeError, ValueError) as exc:
            raise SupplierCompensationError(
                f"El importe de la compensacion no es valido: {amount!r}"
            ) from exc
        if valor <= ZERO:
            raise SupplierCompensationError(
                "El importe de la compensacion tiene que ser mayor a cero."
            )

        ledger = SupplierLedgerService(self.current_user)
        pendiente_pagaré = ledger.document_pending(pagaré)
        pendiente_ticket = ledger.document_pending(ticket)
        if valor > pendiente_pagaré:
            raise SupplierCompensationError(
                f"El pagaré {pagaré.source_code} tiene un saldo pendiente de "
                f"{pendiente_pagaré:,.2f}: no se pueden compensar "
                f"{valor:,.2f}."
            )
        if valor > pendiente_ticket:
            raise SupplierCompensationError(
                f"El ticket {ticket.source_code} tiene un saldo pendiente de "
                f"{pendiente_ticket:,.2f}: no se pueden compensar "
                f"{valor:,.2f}."
            )

        fecha = compensation_date or date.today()
        nota = (observations or "").strip() or None

        database = SupplierCompensation._meta.database
        with database.atomic():
            compensacion = SupplierCompensation.create(
                supplier=supplier,
                promissory_note=pagaré,
                ticket=ticket,
                amount=valor,
                currency="ARS",
                compensation_date=fecha,
                observations=nota,
                created_by=self.current_user,
                status=SupplierCompensation.STATUS_ACTIVE,
            )
            # El pagaré pierde pendiente: es credito del productor y consume su
            # anticipo. El ticket pierde pendiente: la empresa se lo descuenta.
            # Los dos importes son opuestos, asi que el neto no se mueve.
            ledger.open_document_balance(pagaré, movement_date=fecha)
            ledger.open_document_balance(ticket, movement_date=fecha)
            SupplierAccountMovement.create(
                supplier=supplier,
                document=pagaré,
                compensation=compensacion,
                movement_type=SupplierAccountMovement.TYPE_COMPENSATION,
                amount=valor,
                currency=compensacion.currency,
                movement_date=fecha,
                description=(
                    f"Compensacion pagaré {pagaré.source_code} contra ticket "
                    f"{ticket.source_code}"
                )[:200],
                observations=nota
                or (
                    f"Compensacion registrada por {self.current_user}. El neto "
                    "del productor no cambia."
                ),
                source_ref=f"SupplierCompensation:{compensacion.id}:note",
                created_by=self.current_user,
            )
            SupplierAccountMovement.create(
                supplier=supplier,
                document=ticket,
                compensation=compensacion,
                movement_type=SupplierAccountMovement.TYPE_COMPENSATION,
                amount=-valor,
                currency=compensacion.currency,
                movement_date=fecha,
                description=(
                    f"Compensacion ticket {ticket.source_code} contra pagaré "
                    f"{pagaré.source_code}"
                )[:200],
                observations=nota
                or (
                    f"Compensacion registrada por {self.current_user}. El neto "
                    "del productor no cambia."
                ),
                source_ref=f"SupplierCompensation:{compensacion.id}:ticket",
                created_by=self.current_user,
            )
            self.audit_service.record(
                user=self.current_user,
                module=AUDIT_MODULE,
                action="compensar_pagare_ticket",
                record_ref=f"SupplierCompensation:{compensacion.id}",
                new_value={
                    "supplier_id": supplier.id,
                    "supplier_name": supplier.name,
                    "promissory_note_id": pagaré.id,
                    "promissory_note_code": pagaré.source_code,
                    "ticket_id": ticket.id,
                    "ticket_code": ticket.source_code,
                    "amount": str(valor),
                    "compensation_date": fecha.isoformat(),
                    "observations": nota,
                },
            )
        return compensacion

    @staticmethod
    def _document(document, etiqueta: str) -> SupplierDocument:
        if document is None or not isinstance(document, SupplierDocument):
            raise SupplierCompensationError(f"Debe seleccionar el {etiqueta}.")
        return SupplierDocument.get_by_id(document.id)

    # ------------------------------------------------------------------
    # Anulacion
    # ------------------------------------------------------------------
    def annull(
        self,
        compensation: SupplierCompensation,
        *,
        authorized_by: User,
        reason: str,
    ) -> SupplierCompensation:
        """Anula una compensacion: el pendiente vuelve a los dos documentos."""
        if compensation is None or not isinstance(compensation, SupplierCompensation):
            raise SupplierCompensationError("Debe seleccionar una compensacion.")
        if authorized_by is None or not isinstance(authorized_by, User) or not authorized_by.active:
            raise PermissionError("La anulacion requiere un usuario habilitado.")
        if authorized_by.username != self.current_user:
            raise PermissionError(
                "La anulacion debe realizarse con la sesion del usuario autorizado."
            )
        if not can_annul_payments(authorized_by):
            raise PermissionError("No tiene permiso para anular pagos a productores.")
        motivo = (reason or "").strip()
        if not motivo:
            raise SupplierCompensationError("Debe indicar el motivo de la anulacion.")

        database = SupplierCompensation._meta.database
        with database.atomic():
            compensacion = SupplierCompensation.get_by_id(compensation.id)
            if compensacion.status == SupplierCompensation.STATUS_ANNULLED:
                raise SupplierCompensationError("La compensacion ya esta anulada.")
            originales = list(
                SupplierAccountMovement.select()
                .where(
                    SupplierAccountMovement.compensation == compensacion,
                    SupplierAccountMovement.movement_type
                    == SupplierAccountMovement.TYPE_COMPENSATION,
                )
                .order_by(SupplierAccountMovement.id)
            )
            if not originales:
                raise SupplierCompensationError(
                    "No se encontraron los movimientos de la compensacion."
                )
            annulled_at = utc_now()
            for original in originales:
                SupplierAccountMovement.create(
                    supplier=original.supplier_id,
                    document=original.document_id,
                    compensation=compensacion,
                    movement_type=SupplierAccountMovement.TYPE_COMPENSATION_REVERSAL,
                    amount=-Decimal(str(original.amount)),
                    currency=original.currency,
                    movement_date=annulled_at.date(),
                    description=f"Anulacion compensacion"[:200],
                    observations=motivo,
                    source_ref=f"{original.source_ref}:annulment",
                    is_reversal=True,
                    reverses=original,
                    created_by=self.current_user,
                )
            compensacion.status = SupplierCompensation.STATUS_ANNULLED
            compensacion.annulled_at = annulled_at
            compensacion.annulled_by = authorized_by.username
            compensacion.annulment_reason = motivo
            compensacion.save()
            self.audit_service.record(
                user=self.current_user,
                module=AUDIT_MODULE,
                action="anular_compensacion",
                record_ref=f"SupplierCompensation:{compensacion.id}",
                old_value={
                    "status": SupplierCompensation.STATUS_ACTIVE,
                    "amount": str(compensacion.amount),
                },
                new_value={
                    "status": compensacion.status,
                    "annulled_at": annulled_at.isoformat(timespec="seconds"),
                    "annulled_by": authorized_by.username,
                    "annulment_reason": motivo,
                },
            )
        return compensacion
