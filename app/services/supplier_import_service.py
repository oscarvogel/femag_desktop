"""Importacion del maestro de proveedores/colonos desde `femagfab.proveedo` (#938).

El legacy no tiene personas: tiene codigos de cuatro caracteres con nombres
repetidos. Este servicio arma el maestro de FEMAG Desktop, donde **una persona
es un registro**, y deja la ficha original del legacy aparte para poder
auditar cada unificacion.

La deduplicacion es por nombre normalizado. Es una heuristica, no una
certidumbre: por eso la persona queda con ``identity_verified = False`` y con
la lista de codigos legacy que la originan.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import unicodedata

from app.importers.femagfab import FemagFabSource, LegacySupplier
from app.models.suppliers import Supplier, SupplierLegacyCode


@dataclass(frozen=True)
class SkippedSupplier:
    """Ficha del legacy que no se importo, con el motivo."""

    code: str
    name: str
    reason: str


@dataclass
class SupplierImportReport:
    """Resultado de una importacion del maestro de proveedores."""

    created: int = 0
    updated: int = 0
    merged: int = 0
    unchanged: int = 0
    skipped: list[SkippedSupplier] = field(default_factory=list)

    @property
    def processed(self) -> int:
        return self.created + self.updated + self.merged + self.unchanged

    @property
    def skipped_count(self) -> int:
        return len(self.skipped)

    def summary(self) -> str:
        return (
            f"{self.created} creados, {self.merged} unificados, "
            f"{self.updated} actualizados, {self.unchanged} sin cambios, "
            f"{self.skipped_count} descartados"
        )


def normalize_supplier_name(name: str) -> str:
    """Normaliza un nombre para comparar personas.

    Sin tildes, sin mayusculas y con espacios colapsados: asi "NUNEZ JULIO" y
    "Nuñez  Julio " son la misma persona para el legacy, que solo distingue por
    el codigo de cuatro caracteres.
    """
    text = " ".join((name or "").split())
    if not text:
        return ""
    decomposed = unicodedata.normalize("NFKD", text)
    without_accents = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return without_accents.upper()


class SupplierImportService:
    """Importa el maestro de proveedores desde `femagfab.proveedo`."""

    SKIPPED_PLACEHOLDER = "placeholder"
    SKIPPED_EMPTY_NAME = "sin_nombre"

    def __init__(self, source: FemagFabSource | None = None):
        self.source = source or FemagFabSource()

    def import_suppliers(self) -> SupplierImportReport:
        """Importa el maestro completo. Es idempotente: se puede repetir."""
        report = SupplierImportReport()
        rows = self.source.fetch_suppliers()
        # Precarga unica para no consultar ficha y persona fila por fila (#1070).
        fichas, suppliers_by_id, suppliers_by_normalized = self._load_indexes()
        for row in rows:
            self._import_one(
                row,
                report,
                fichas=fichas,
                suppliers_by_id=suppliers_by_id,
                suppliers_by_normalized=suppliers_by_normalized,
            )
        return report

    @staticmethod
    def _load_indexes():
        fichas = {
            ficha.source_key: ficha for ficha in SupplierLegacyCode.select()
        }
        suppliers = list(Supplier.select().order_by(Supplier.id))
        suppliers_by_id = {supplier.id: supplier for supplier in suppliers}
        # ``normalized_name`` no es unico (un alta manual del ABM puede repetir
        # un nombre). Con duplicados manda el de menor id, el mismo que
        # devolvia la consulta por fila antes de la precarga.
        suppliers_by_normalized: dict[str, Supplier] = {}
        for supplier in suppliers:
            suppliers_by_normalized.setdefault(supplier.normalized_name, supplier)
        return fichas, suppliers_by_id, suppliers_by_normalized

    def _import_one(
        self,
        row: LegacySupplier,
        report: SupplierImportReport,
        *,
        fichas=None,
        suppliers_by_id=None,
        suppliers_by_normalized=None,
    ) -> None:
        if (
            fichas is None
            or suppliers_by_id is None
            or suppliers_by_normalized is None
        ):
            fichas, suppliers_by_id, suppliers_by_normalized = self._load_indexes()
        if row.is_placeholder:
            report.skipped.append(
                SkippedSupplier(
                    code=row.code, name=row.name, reason=self.SKIPPED_PLACEHOLDER
                )
            )
            return
        normalized = normalize_supplier_name(row.name)
        if not normalized:
            report.skipped.append(
                SkippedSupplier(
                    code=row.code, name=row.name, reason=self.SKIPPED_EMPTY_NAME
                )
            )
            return
        source_key = self.source.supplier_source_key(row.code)
        ficha = fichas.get(source_key)
        if ficha is not None:
            supplier = suppliers_by_id[ficha.supplier_id]
            self._update_existing(
                ficha,
                supplier,
                row,
                normalized,
                report,
                fichas=fichas,
                suppliers_by_id=suppliers_by_id,
                suppliers_by_normalized=suppliers_by_normalized,
            )
            return

        supplier = suppliers_by_normalized.get(normalized)
        if supplier is None:
            supplier = Supplier.create(
                name=row.name,
                normalized_name=normalized,
                locality=row.locality or None,
                phone=row.phone or None,
                identity_verified=False,
            )
            suppliers_by_id[supplier.id] = supplier
            suppliers_by_normalized[normalized] = supplier
            report.created += 1
        else:
            # Misma persona con otro codigo del legacy: se unifica.
            report.merged += 1
        ficha = SupplierLegacyCode.create(
            supplier=supplier,
            source_instance=self.source.instance,
            code=row.code,
            source_key=source_key,
            name=row.name,
            locality=row.locality or None,
            phone=row.phone or None,
        )
        fichas[source_key] = ficha

    def _update_existing(
        self,
        ficha: SupplierLegacyCode,
        supplier: Supplier,
        row: LegacySupplier,
        normalized: str,
        report: SupplierImportReport,
        *,
        fichas=None,
        suppliers_by_id=None,
        suppliers_by_normalized=None,
    ) -> None:
        """Actualiza una ficha ya importada sin romper los documentos."""
        changed = False
        if ficha.name != row.name:
            ficha.name = row.name
            changed = True
        if (ficha.locality or "") != row.locality:
            ficha.locality = row.locality or None
            changed = True
        if (ficha.phone or "") != row.phone:
            ficha.phone = row.phone or None
            changed = True
        if changed:
            ficha.save()
            report.updated += 1
        else:
            report.unchanged += 1

        # Si el nombre normalizado cambio, la persona puede haberse fusionado
        # con otra ficha. Se recalcula la busqueda por nombre normalizado para
        # no dejar dos personas con el mismo nombre normalizado.
        if supplier.normalized_name != normalized:
            # Una identidad cargada a mano (CUIT/DNI o verificada en el ABM,
            # #963) manda sobre la heuristica por nombre: no se fusiona ni se
            # le cambia la clave.
            if supplier.identity_verified or supplier.tax_id:
                return
            other = (
                suppliers_by_normalized.get(normalized)
                if suppliers_by_normalized is not None
                else None
            )
            if other is None or other.id == supplier.id:
                # El indice en memoria guarda una persona por nombre: si apunta
                # a esta misma (o no hay indice), se consulta como antes para
                # no perder otra persona con el mismo nombre.
                other = Supplier.get_or_none(
                    (Supplier.normalized_name == normalized)
                    & (Supplier.id != supplier.id)
                )
            if other is not None and other.id != supplier.id:
                if other.identity_verified or other.tax_id:
                    return
                self._merge(supplier, other, ficha)
                if suppliers_by_normalized is not None:
                    if suppliers_by_id is not None:
                        suppliers_by_id.pop(other.id, None)
                    if suppliers_by_normalized.get(other.normalized_name) is other:
                        suppliers_by_normalized.pop(other.normalized_name, None)
                    if fichas is not None:
                        for loaded in fichas.values():
                            if loaded.supplier_id == other.id:
                                loaded.supplier = supplier
                report.merged += 1
                report.updated = max(report.updated - 1, 0)
                return
            if suppliers_by_normalized is not None:
                if suppliers_by_normalized.get(supplier.normalized_name) is supplier:
                    suppliers_by_normalized.pop(supplier.normalized_name, None)
            supplier.normalized_name = normalized
            supplier.save()
            if suppliers_by_normalized is not None:
                suppliers_by_normalized[normalized] = supplier
            report.updated += 1

    @staticmethod
    def _merge(survivor: Supplier, absorbed: Supplier, ficha: SupplierLegacyCode) -> None:
        """Fusiona dos personas en una sola, conservando las dos fichas.

        Todo lo que cuelga del absorbido (fichas, documentos, pagos y
        movimientos del libro) pasa al que queda **antes** de eliminarlo: antes
        se borraba en cascada y con el se iban sus documentos y pagos (#963).
        """
        from app.models.suppliers import (
            SupplierAccountMovement,
            SupplierDocument,
            SupplierPayment,
        )

        database = Supplier._meta.database
        with database.atomic():
            for model in (
                SupplierLegacyCode,
                SupplierDocument,
                SupplierPayment,
                SupplierAccountMovement,
            ):
                model.update(supplier=survivor).where(
                    model.supplier == absorbed
                ).execute()
            absorbed.delete_instance()
            ficha.supplier = survivor
            ficha.save()
