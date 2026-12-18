"""Importacion de la cuenta corriente de productores desde femagfab (#957).

Junta en una sola accion los tres pasos que ya existian por separado:

1. el maestro de proveedores (#938, ``SupplierImportService``);
2. los tickets con saldo desde el 01/01/2027 (#939/#1068,
   ``SupplierDocumentImportService``); los pagares de femagfab no se importan,
   se cargan a mano en FEMAG Desktop;
3. la apertura del libro con un saldo inicial por documento (#940).

Los tres son idempotentes, asi que la accion se puede repetir: lo ya importado
no se duplica y un documento ya importado no se vuelve a leer del legacy (desde
ese momento sus pagos se registran en FEMAG Desktop). Los pagares del legacy
solo se leen para conciliar documentos ya existentes (#1065). femagfab solo se
lee.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.models.security import User
from app.models.suppliers import SupplierDocument
from app.services.audit_service import AuditService
from app.services.permission_service import PermissionService
from app.services.supplier_document_import_service import (
    TICKET_IMPORT_FROM,
    LegacyDocumentChange,
    SupplierDocumentImportReport,
    SupplierDocumentImportService,
)
from app.services.supplier_import_service import (
    SupplierImportReport,
    SupplierImportService,
)
from app.services.supplier_ledger_service import (
    AUDIT_MODULE,
    MENU_SECTION,
    MENU_TITLE,
    SupplierLedgerService,
)


def _money(value) -> str:
    """Importe con el formato de la pantalla: 1.696.085,45."""
    text = f"{value:,.2f}"
    return text.replace(",", "_").replace(".", ",").replace("_", ".")


class SupplierSyncError(RuntimeError):
    pass


def can_import_from_femagfab(user: User | None) -> bool:
    if user is None or not getattr(user, "active", False):
        return False
    if PermissionService.is_administrator(user):
        return True
    return PermissionService().has_permission(user, MENU_SECTION, "importar", MENU_TITLE)


@dataclass(frozen=True)
class SupplierSyncResult:
    suppliers: SupplierImportReport
    documents: SupplierDocumentImportReport
    openings_created: int
    legacy_changes: list[LegacyDocumentChange] = field(default_factory=list)

    @property
    def has_legacy_changes(self) -> bool:
        return bool(self.legacy_changes)

    @property
    def legacy_adjustments(self) -> list[LegacyDocumentChange]:
        return [change for change in self.legacy_changes if change.is_adjusted]

    @property
    def legacy_conflicts(self) -> list[LegacyDocumentChange]:
        return [change for change in self.legacy_changes if change.is_conflict]

    def summary_lines(self) -> list[str]:
        suppliers = self.suppliers
        documents = self.documents
        desde = TICKET_IMPORT_FROM.strftime("%d/%m/%Y")
        return [
            f"Productores: {suppliers.created} nuevos, {suppliers.merged} unificados por nombre, "
            f"{suppliers.updated} actualizados, {suppliers.unchanged} sin cambios, "
            f"{suppliers.skipped_count} descartados.",
            f"Documentos: {documents.imported_tickets} tickets nuevos desde el {desde}; "
            f"{documents.already_imported} ya estaban importados.",
            f"Excluidos por falta de datos: {documents.excluded_count} por "
            f"$ {_money(documents.excluded_amount)}.",
            f"Omitidos por corte (tickets anteriores al {desde} o sin fecha utilizable): "
            f"{documents.skipped_tickets_by_cut} por "
            f"$ {_money(documents.skipped_tickets_by_cut_amount)}.",
            f"Pagarés de femagfab no importados (carga manual en FEMAG Desktop): "
            f"{documents.skipped_notes_manual_load} por "
            f"$ {_money(documents.skipped_notes_manual_load_amount)} de saldo.",
            f"Saldos iniciales abiertos en el libro: {self.openings_created}.",
            f"Cambios en el legacy: {len(self.legacy_adjustments)} ajustados, "
            f"{len(self.legacy_conflicts)} con conflicto.",
        ]


class FemagFabSupplierSyncService:
    def __init__(self, source=None, audit_service: AuditService | None = None):
        if source is None:
            from app.importers.femagfab import FemagFabSource

            source = FemagFabSource()
        self.source = source
        self.audit_service = audit_service or AuditService()

    def run(self, *, user: User) -> SupplierSyncResult:
        if not can_import_from_femagfab(user):
            raise PermissionError("No tiene permiso para importar productores desde femagfab.")
        if getattr(self.source, "configured", True) is False:
            raise SupplierSyncError(
                "La conexión a femagfab no está configurada en este puesto."
            )
        try:
            suppliers = SupplierImportService(source=self.source).import_suppliers()
            document_service = SupplierDocumentImportService(
                source=self.source, audit_service=self.audit_service
            )
            existing_document_ids = {
                document_id
                for (document_id,) in SupplierDocument.select(
                    SupplierDocument.id
                ).tuples()
            }
            tickets = self.source.fetch_supplier_tickets()
            notes = self.source.fetch_supplier_promissory_notes()
            documents = document_service.import_documents(tickets=tickets, notes=notes)
            # Solo se concilian los documentos que ya existian antes de esta
            # corrida: los recien importados abren su saldo tal cual el legacy.
            changes = document_service.reconcile_legacy_changes(
                user=user,
                tickets=tickets,
                notes=notes,
                only_document_ids=existing_document_ids,
            )
        except PermissionError:
            raise
        except Exception as exc:  # noqa: BLE001 - se informa al operador
            raise SupplierSyncError(f"No se pudo leer femagfab: {exc}") from exc
        openings = SupplierLedgerService(user.username).open_ledger_from_imports()
        result = SupplierSyncResult(
            suppliers=suppliers,
            documents=documents,
            openings_created=openings,
            legacy_changes=list(changes),
        )
        self.audit_service.record(
            user=user.username,
            module=AUDIT_MODULE,
            action="importar_femagfab",
            record_ref="femagfab:proveedores",
            new_value={
                "suppliers_created": suppliers.created,
                "suppliers_merged": suppliers.merged,
                "suppliers_updated": suppliers.updated,
                "tickets_imported": documents.imported_tickets,
                "notes_imported": documents.imported_notes,
                "tickets_skipped_by_cut": documents.skipped_tickets_by_cut,
                "tickets_skipped_by_cut_amount": str(
                    documents.skipped_tickets_by_cut_amount
                ),
                "notes_skipped_manual_load": documents.skipped_notes_manual_load,
                "notes_skipped_manual_load_amount": str(
                    documents.skipped_notes_manual_load_amount
                ),
                "already_imported": documents.already_imported,
                "excluded": documents.excluded_count,
                "excluded_amount": str(documents.excluded_amount),
                "openings_created": openings,
                "legacy_adjustments": len(result.legacy_adjustments),
                "legacy_conflicts": len(result.legacy_conflicts),
            },
            observation="Importación de productores y documentos desde femagfab.",
        )
        return result
