"""Emision de pagarés (anticipos) del propio FEMAG Desktop (#1004).

El legacy `femagfab` sigue emitiendo pagarés y la planta los firma a mano
sobre el formulario impreso por el legacy. Desde este issue, **FEMAG Desktop
es el emisor**: el legacy queda en solo lectura para pagarés.

Tres cosas resuelve este servicio:

1. **La numeracion.** FEMAG continua la serie del legacy: lee el maximo vivo
   de `femagfab.documentos.CODIGO` (solo lectura) y usa el siguiente. Si el
   legacy no esta accesible, usa el maximo de los pagarés ya conocidos. Un
   numero que FEMAG ya uso no se repite nunca, porque la reserva del numero
   es atomica.
2. **La emision.** El pagaré nace como `SupplierDocument` de tipo
   `promissory_note` con `source_instance = femag_desktop`, y entra al libro
   con saldo inicial **negativo**: es credito del productor, no deuda de la
   empresa.
3. **La anulacion.** Un pagaré impreso que al final no se usa se anula: deja
   el movimiento contrario y sale de la posicion.

El documento importado del legacy y el emitido aca nunca se confunden: el
importador usa `source_key = femagfab:documentos:<n>` y este servicio usa
`femag-desktop:documentos:<n>`.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from app.models.base import utc_now
from app.models.security import User
from app.models.suppliers import (
    Supplier,
    SupplierAccountMovement,
    SupplierDocument,
    SupplierPayment,
    SupplierPaymentAllocation,
)
from app.models.system import NumberSequence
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
#: Secuencia interna: el ultimo numero de pagare emitido por FEMAG.
SEQUENCE_NAME = "supplier_promissory_note_number"
#: La serie del legacy es de 4 digitos ("0636"). No se puede pasar de 9999.
MAX_NUMBER = 9999
#: Longitud del codigo de pagare del legacy.
NUMBER_LENGTH = 4


class SupplierPromissoryNoteError(ValueError):
    """Error de negocio al emitir o anular un pagare."""


def can_issue_promissory_notes(user: User | None) -> bool:
    """Permiso para emitir pagarés.

    Es el mismo permiso ``crear`` de la pantalla "Cuenta corriente
    productores": emitir un pagaré y registrar un pago son las dos cosas que
    hace la persona que maneja la cuenta con los productores.
    """
    if user is None or not getattr(user, "active", False):
        return False
    if PermissionService.is_administrator(user):
        return True
    return PermissionService().has_permission(user, MENU_SECTION, "crear", MENU_TITLE)


def can_reprint_promissory_notes(user: User | None) -> bool:
    """Permiso para reimprimir un pagaré ya emitido (``reimprimir``)."""
    if user is None or not getattr(user, "active", False):
        return False
    if PermissionService.is_administrator(user):
        return True
    return PermissionService().has_permission(
        user, MENU_SECTION, "reimprimir", MENU_TITLE
    )


@dataclass(frozen=True)
class PromissoryNoteNumber:
    """El numero que se va a usar y de donde salio."""

    number: str
    #: Numero maximo encontrado en el legacy vivo (None si no se pudo leer).
    legacy_max: int | None
    #: Numero maximo ya conocido en FEMAG Desktop.
    local_max: int

    @property
    def from_legacy(self) -> bool:
        return self.legacy_max is not None and self.legacy_max >= self.local_max


class SupplierPromissoryNoteService:
    """Emite, numera y anula los pagarés de los productores."""

    def __init__(
        self,
        current_user: str,
        audit_service: AuditService | None = None,
        source=None,
    ):
        current_user = (current_user or "").strip()
        if not current_user:
            raise SupplierPromissoryNoteError(
                "La emision de un pagare necesita un usuario responsable."
            )
        self.current_user = current_user
        self.audit_service = audit_service or AuditService()
        self._source = source

    # ------------------------------------------------------------------
    # Numeracion
    # ------------------------------------------------------------------
    def _legacy_source(self):
        if self._source is not None:
            return self._source
        from app.importers.femagfab import FemagFabSource

        return FemagFabSource()

    def _legacy_max_number(self) -> int | None:
        """El maximo `CODIGO` vivo del legacy, o None si no se puede leer."""
        try:
            source = self._legacy_source()
            if not getattr(source, "configured", True):
                return None
            notes = source.fetch_supplier_promissory_notes()
        except Exception:  # noqa: BLE001 - el legacy puede no estar accessible
            return None
        numeros = [
            int(note.code) for note in notes if str(note.code or "").isdigit()
        ]
        return max(numeros) if numeros else None

    def _local_max_number(self) -> int:
        """El maximo de los pagarés que FEMAG ya conoce, importados o propios."""
        maximo = 0
        rows = SupplierDocument.select(SupplierDocument.source_code).where(
            SupplierDocument.kind == SupplierDocument.KIND_PROMISSORY_NOTE
        )
        for row in rows:
            code = str(row.source_code or "").strip()
            if code.isdigit():
                maximo = max(maximo, int(code))
        return maximo

    def _reserve_number(self, minimum: int) -> int:
        """Reserva atomica del siguiente numero, mayor que ``minimum``."""
        sequence, _ = NumberSequence.get_or_create(
            name=SEQUENCE_NAME, defaults={"current_number": minimum}
        )
        for _ in range(10):
            actual = sequence.current_number
            if actual < minimum:
                # La secuencia quedo atrasada (arranco con el legacy ya
                # emitting): se pone al dia antes de reservar.
                updated = (
                    NumberSequence.update(current_number=minimum)
                    .where(
                        NumberSequence.id == sequence.id,
                        NumberSequence.current_number == actual,
                    )
                    .execute()
                )
                sequence = NumberSequence.get_by_id(sequence.id)
                if not updated:
                    continue
                continue
            updated = (
                NumberSequence.update(current_number=actual + 1)
                .where(
                    NumberSequence.id == sequence.id,
                    NumberSequence.current_number == actual,
                )
                .execute()
            )
            if updated:
                return actual + 1
            sequence = NumberSequence.get_by_id(sequence.id)
        raise SupplierPromissoryNoteError(
            "No se pudo obtener el siguiente numero de pagare."
        )

    def next_number(self) -> PromissoryNoteNumber:
        """El siguiente numero de pagare, continuando la serie del legacy."""
        legacy_max = self._legacy_max_number()
        local_max = self._local_max_number()
        minimum = max(legacy_max or 0, local_max)
        if minimum >= MAX_NUMBER:
            raise SupplierPromissoryNoteError(
                f"La serie de pagarés llegó a {minimum}: no hay numeros libres."
            )
        numero = self._reserve_number(minimum)
        return PromissoryNoteNumber(
            number=f"{numero:0{NUMBER_LENGTH}d}",
            legacy_max=legacy_max,
            local_max=local_max,
        )

    # ------------------------------------------------------------------
    # Emision
    # ------------------------------------------------------------------
    def issue(
        self,
        *,
        supplier: Supplier,
        issued_at: date,
        amount,
        concept: str | None = None,
        number: str | None = None,
    ) -> SupplierDocument:
        """Emite un pagare y lo abre en el libro."""
        if supplier is None or not isinstance(supplier, Supplier):
            raise SupplierPromissoryNoteError("Debe seleccionar un productor.")
        supplier = Supplier.get_by_id(supplier.id)
        if not supplier.active:
            raise SupplierPromissoryNoteError(
                f"El productor {supplier.name} está dado de baja: no se le pueden "
                "emitir pagarés."
            )
        try:
            valor = Decimal(str(amount)).quantize(CENT, rounding=ROUND_HALF_UP)
        except (InvalidOperation, TypeError, ValueError) as exc:
            raise SupplierPromissoryNoteError(
                f"El importe del pagaré no es válido: {amount!r}"
            ) from exc
        if valor <= ZERO:
            raise SupplierPromissoryNoteError(
                "El importe del pagaré tiene que ser mayor a cero."
            )
        if issued_at is None:
            raise SupplierPromissoryNoteError("El pagaré necesita una fecha de emisión.")
        concepto = (concept or "").strip()
        if len(concepto) > 120:
            concepto = concepto[:120]

        database = SupplierDocument._meta.database
        with database.atomic():
            if number is None:
                numero = self.next_number().number
            else:
                numero = str(number).strip()
                if not numero.isdigit() or len(numero) > NUMBER_LENGTH:
                    raise SupplierPromissoryNoteError(
                        f"El número de pagaré tiene que ser de hasta "
                        f"{NUMBER_LENGTH} dígitos: {numero!r}"
                    )
                numero = numero.zfill(NUMBER_LENGTH)
                if SupplierDocument.get_or_none(
                    SupplierDocument.source_code == numero,
                    SupplierDocument.kind == SupplierDocument.KIND_PROMISSORY_NOTE,
                ):
                    raise SupplierPromissoryNoteError(
                        f"El pagaré {numero} ya existe."
                    )
            source_key = f"femag-desktop:documentos:{numero}"
            if SupplierDocument.get_or_none(
                SupplierDocument.source_key == source_key
            ):
                raise SupplierPromissoryNoteError(f"El pagaré {numero} ya existe.")

            document = SupplierDocument.create(
                supplier=supplier,
                kind=SupplierDocument.KIND_PROMISSORY_NOTE,
                source_key=source_key,
                source_instance=SupplierDocument.SOURCE_INSTANCE_NATIVE,
                source_code=numero,
                issued_at=issued_at,
                amount=valor,
                balance=valor,
                currency="ARS",
                description=concepto or None,
                source_hash=self._source_hash(numero, supplier, issued_at, valor),
                imported_at=utc_now(),
                status=SupplierDocument.STATUS_ACTIVE,
            )
            # El pagare entra al libro con su fecha de emision: es credito del
            # productor, asi que el saldo inicial va en negativo.
            SupplierLedgerService(self.current_user).open_document_balance(
                document, movement_date=issued_at
            )
            self.audit_service.record(
                user=self.current_user,
                module=AUDIT_MODULE,
                action="emitir_pagare_proveedor",
                record_ref=f"SupplierDocument:{document.id}",
                new_value={
                    "number": numero,
                    "supplier_id": supplier.id,
                    "supplier_name": supplier.name,
                    "issued_at": issued_at.isoformat(),
                    "amount": str(valor),
                    "concept": concepto,
                    "source_instance": SupplierDocument.SOURCE_INSTANCE_NATIVE,
                },
            )
        return document

    @staticmethod
    def _source_hash(
        numero: str, supplier: Supplier, issued_at: date, amount: Decimal
    ) -> str:
        """Huella del contenido emitido: el campo no puede quedar vacio."""
        contenido = f"{numero}|{supplier.id}|{issued_at.isoformat()}|{amount}"
        return hashlib.sha256(contenido.encode("utf-8")).hexdigest()

    # ------------------------------------------------------------------
    # Anulacion
    # ------------------------------------------------------------------
    def annull(
        self,
        document: SupplierDocument,
        *,
        authorized_by: User,
        reason: str,
    ) -> SupplierDocument:
        """Anula un pagare emitido: deja el movimiento contrario y sale de la posicion."""
        if document is None or not isinstance(document, SupplierDocument):
            raise SupplierPromissoryNoteError("Debe seleccionar un pagaré.")
        if authorized_by is None or not isinstance(authorized_by, User) or not authorized_by.active:
            raise PermissionError("La anulación requiere un usuario habilitado.")
        if authorized_by.username != self.current_user:
            raise PermissionError(
                "La anulación debe realizarse con la sesión del usuario autorizado."
            )
        if not can_annul_payments(authorized_by):
            raise PermissionError("No tiene permiso para anular pagos a productores.")
        motivo = (reason or "").strip()
        if not motivo:
            raise SupplierPromissoryNoteError("Debe indicar el motivo de la anulación.")

        database = SupplierDocument._meta.database
        with database.atomic():
            document = SupplierDocument.get_by_id(document.id)
            if document.kind != SupplierDocument.KIND_PROMISSORY_NOTE:
                raise SupplierPromissoryNoteError(
                    "Solo se anulan pagarés."
                )
            if not document.is_native:
                raise SupplierPromissoryNoteError(
                    f"El pagaré {document.source_code} viene del legacy: su saldo "
                    "se corrige en el legacy, no acá."
                )
            if not document.is_active:
                raise SupplierPromissoryNoteError(
                    f"El pagaré {document.source_code} ya está anulado."
                )
            if (
                SupplierPaymentAllocation.select()
                .join(SupplierPayment)
                .where(
                    SupplierPaymentAllocation.document == document,
                    SupplierPayment.status == SupplierPayment.STATUS_ACTIVE,
                )
                .exists()
            ):
                raise SupplierPromissoryNoteError(
                    f"El pagaré {document.source_code} tiene pagos encima: no se "
                    "puede anular."
                )
            # Una compensacion consume el pagaré contra un ticket (#1005):
            # anular el pagaré dejaria el ticket con un descuento que ya no
            # tiene respaldo.
            from app.models.suppliers import SupplierCompensation

            if (
                SupplierCompensation.select()
                .where(
                    SupplierCompensation.promissory_note == document,
                    SupplierCompensation.status == SupplierCompensation.STATUS_ACTIVE,
                )
                .exists()
            ):
                raise SupplierPromissoryNoteError(
                    f"El pagaré {document.source_code} tiene una compensacion "
                    "activa: primero hay que anular la compensacion."
                )
            originales = list(
                SupplierAccountMovement.select()
                .where(
                    SupplierAccountMovement.document == document,
                    SupplierAccountMovement.movement_type
                    == SupplierAccountMovement.TYPE_OPENING_BALANCE,
                )
                .order_by(SupplierAccountMovement.id)
            )
            if not originales:
                raise SupplierPromissoryNoteError(
                    f"No se encontró el saldo inicial del pagaré "
                    f"{document.source_code}."
                )
            annulled_at = utc_now()
            for original in originales:
                SupplierAccountMovement.create(
                    supplier=original.supplier_id,
                    document=original.document_id,
                    movement_type=SupplierAccountMovement.TYPE_NOTE_ANNULMENT,
                    amount=-Decimal(str(original.amount)),
                    currency=original.currency,
                    movement_date=annulled_at.date(),
                    description=f"Anulación pagaré {document.source_code}"[:200],
                    observations=motivo,
                    source_ref=f"{original.source_ref}:annulment",
                    is_reversal=True,
                    reverses=original,
                    created_by=self.current_user,
                )
            document.status = SupplierDocument.STATUS_ANNULLED
            document.save()
            self.audit_service.record(
                user=self.current_user,
                module=AUDIT_MODULE,
                action="anular_pagare_proveedor",
                record_ref=f"SupplierDocument:{document.id}",
                old_value={
                    "status": SupplierDocument.STATUS_ACTIVE,
                    "amount": str(document.amount),
                },
                new_value={
                    "status": document.status,
                    "number": document.source_code,
                    "annulled_at": annulled_at.isoformat(timespec="seconds"),
                    "annulled_by": authorized_by.username,
                    "annulment_reason": motivo,
                },
            )
        return document
