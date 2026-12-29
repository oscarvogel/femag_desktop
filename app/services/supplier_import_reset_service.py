"""Limpieza de la importacion de la cuenta corriente de productores (#1123).

Decision del dueño (29/12/2026): la sincronizacion con femagfab no importa
tickets ni pagarés, y la cuenta corriente de productores queda en cero. La
importacion del 17/12/2026 dejo documentos de femagfab, exclusiones y
movimientos iniciales en el libro. Este servicio los borra y conserva el
maestro de productores (``Supplier`` y ``SupplierLegacyCode``).

El borrado es todo o nada y lo hace un administrador. Antes de borrar revisa
que no haya nada que no se pueda explicar como importado: documentos emitidos
en FEMAG Desktop (pagarés nativos), pagos, compensaciones, retenciones,
imputaciones de pago o movimientos del libro que no sean saldo inicial ni
ajuste del legacy. Si hay alguno, no borra nada y lo informa como bloqueo.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

from peewee import fn

from app.models.security import User
from app.models.suppliers import (
    SupplierAccountMovement,
    SupplierCompensation,
    SupplierDiscount,
    SupplierDocument,
    SupplierDocumentExclusion,
    SupplierPayment,
    SupplierPaymentAllocation,
)
from app.services.audit_service import AuditService
from app.services.permission_service import PermissionService
from app.services.supplier_ledger_service import AUDIT_MODULE

CENT = Decimal("0.01")
ZERO = Decimal("0.00")

#: Movimientos que genera la importacion/reconciliacion: son los unicos que la
#: limpieza borra. Cualquier otro movimiento bloquea la limpieza.
IMPORT_MOVEMENT_TYPES = (
    SupplierAccountMovement.TYPE_OPENING_BALANCE,
    SupplierAccountMovement.TYPE_LEGACY_ADJUSTMENT,
)

AUDIT_ACTION = "limpiar_importacion_productores"
AUDIT_RECORD_REF = "femagfab:proveedores"


def _dec(value) -> Decimal:
    return Decimal(str(value or 0)).quantize(CENT)


class SupplierImportResetBlocked(RuntimeError):
    """La limpieza no se puede hacer sin resolver antes lo que bloquea."""

    def __init__(self, blockers: list[str]):
        self.blockers = list(blockers)
        super().__init__(
            "No se puede limpiar la importación: " + "; ".join(self.blockers)
        )


@dataclass
class SupplierImportResetReport:
    """Lo que la limpieza borra (o borraria, en la vista previa)."""

    documents: int = 0
    tickets: int = 0
    notes: int = 0
    exclusions: int = 0
    exclusions_amount: Decimal = ZERO
    movements: int = 0
    payable: Decimal = ZERO
    receivable: Decimal = ZERO
    blockers: list[str] = field(default_factory=list)

    @property
    def net(self) -> Decimal:
        return self.payable - self.receivable

    @property
    def has_data(self) -> bool:
        return bool(self.documents or self.exclusions or self.movements)


def can_reset_supplier_import(user: User | None) -> bool:
    """Solo un administrador activo puede limpiar la importacion."""
    return PermissionService.is_administrator(user)


class SupplierImportResetService:
    def __init__(self, audit_service: AuditService | None = None):
        self.audit_service = audit_service or AuditService()

    # -- lectura ---------------------------------------------------------

    def blockers(self) -> list[str]:
        """Motivos por los que no se puede limpiar la importacion."""
        blockers: list[str] = []
        native = (
            SupplierDocument.select()
            .where(
                SupplierDocument.source_instance
                == SupplierDocument.SOURCE_INSTANCE_NATIVE
            )
            .count()
        )
        if native:
            blockers.append(
                f"{native} documento(s) emitidos en FEMAG Desktop (pagarés): no se "
                "borran; esta limpieza es solo para lo importado de femagfab"
            )
        payments = SupplierPayment.select().count()
        if payments:
            blockers.append(f"{payments} pago(s) registrados en FEMAG Desktop")
        compensations = SupplierCompensation.select().count()
        if compensations:
            blockers.append(f"{compensations} compensación(es) registradas")
        discounts = SupplierDiscount.select().count()
        if discounts:
            blockers.append(f"{discounts} retención(es) registradas")
        allocations = SupplierPaymentAllocation.select().count()
        if allocations:
            blockers.append(f"{allocations} imputación(es) de pago")
        other_movements = (
            SupplierAccountMovement.select()
            .where(
                SupplierAccountMovement.movement_type.not_in(IMPORT_MOVEMENT_TYPES)
            )
            .count()
        )
        if other_movements:
            blockers.append(
                f"{other_movements} movimiento(s) del libro que no son saldo inicial "
                "ni ajuste del legacy"
            )
        return blockers

    def preview(self) -> SupplierImportResetReport:
        """Lo que se borraria, sin escribir nada."""
        return self._build_report(blockers=self.blockers())

    def _build_report(self, *, blockers: list[str]) -> SupplierImportResetReport:
        importados = list(
            SupplierDocument.select(
                SupplierDocument.id,
                SupplierDocument.kind,
                SupplierDocument.balance,
            ).where(
                SupplierDocument.source_instance
                != SupplierDocument.SOURCE_INSTANCE_NATIVE
            )
        )
        ids = [document.id for document in importados]
        tickets = [
            document
            for document in importados
            if document.kind == SupplierDocument.KIND_TICKET
        ]
        notes = [
            document
            for document in importados
            if document.kind == SupplierDocument.KIND_PROMISSORY_NOTE
        ]
        payable = sum((_dec(document.balance) for document in tickets), ZERO)
        receivable = sum((_dec(document.balance) for document in notes), ZERO)
        exclusion_row = (
            SupplierDocumentExclusion.select(
                fn.COUNT(SupplierDocumentExclusion.id).alias("count"),
                fn.SUM(SupplierDocumentExclusion.amount).alias("total"),
            )
            .dicts()
            .get()
        )
        movements = (
            SupplierAccountMovement.select()
            .where(self._legacy_movement_filter(ids))
            .count()
        )
        return SupplierImportResetReport(
            documents=len(importados),
            tickets=len(tickets),
            notes=len(notes),
            exclusions=int(exclusion_row["count"] or 0),
            exclusions_amount=_dec(exclusion_row["total"]),
            movements=movements,
            payable=payable,
            receivable=receivable,
            blockers=list(blockers),
        )

    @staticmethod
    def _legacy_movement_filter(imported_ids: list[int]):
        condition = SupplierAccountMovement.document.is_null()
        if imported_ids:
            condition = condition | SupplierAccountMovement.document.in_(imported_ids)
        return (
            SupplierAccountMovement.movement_type.in_(IMPORT_MOVEMENT_TYPES)
            & condition
        )

    # -- escritura -------------------------------------------------------

    def reset(self, *, user) -> SupplierImportResetReport:
        """Borra documentos importados, exclusiones y movimientos del import.

        Conserva el maestro de productores. Si hay bloqueos no borra nada y
        lanza :class:`SupplierImportResetBlocked`. Deja auditoria.
        """
        if not can_reset_supplier_import(user):
            raise PermissionError(
                "Solo un administrador puede limpiar la importación de productores."
            )
        blockers = self.blockers()
        if blockers:
            raise SupplierImportResetBlocked(blockers)
        report = self.preview()
        if not report.has_data:
            return report

        imported_ids = [
            document.id
            for document in SupplierDocument.select(SupplierDocument.id).where(
                SupplierDocument.source_instance
                != SupplierDocument.SOURCE_INSTANCE_NATIVE
            )
        ]
        database = SupplierDocument._meta.database
        username = str(getattr(user, "username", "") or "sistema")
        with database.atomic():
            movement_filter = self._legacy_movement_filter(imported_ids)
            movements = (
                SupplierAccountMovement.delete().where(movement_filter).execute()
            )
            exclusions = SupplierDocumentExclusion.delete().execute()
            documents = (
                SupplierDocument.delete()
                .where(
                    SupplierDocument.source_instance
                    != SupplierDocument.SOURCE_INSTANCE_NATIVE
                )
                .execute()
            )
            report.movements = movements
            report.exclusions = exclusions
            report.documents = documents
            self.audit_service.record(
                user=username,
                module=AUDIT_MODULE,
                action=AUDIT_ACTION,
                record_ref=AUDIT_RECORD_REF,
                old_value={
                    "documents": report.documents,
                    "tickets": report.tickets,
                    "notes": report.notes,
                    "exclusions": report.exclusions,
                    "exclusions_amount": str(report.exclusions_amount),
                    "movements": report.movements,
                    "payable": str(report.payable),
                    "receivable": str(report.receivable),
                },
                new_value={
                    "documents": 0,
                    "exclusions": 0,
                    "movements": 0,
                    "payable": str(ZERO),
                    "receivable": str(ZERO),
                },
                observation=(
                    "Limpieza de la importación de la cuenta corriente de productores "
                    "desde femagfab (se conserva el maestro de productores)."
                ),
            )
        return report
