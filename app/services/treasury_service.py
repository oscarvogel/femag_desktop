"""Core del modulo de tesoreria: cuentas, movimientos, transferencias y saldo.

Esta etapa (#1042) resuelve solo el nucleo contable del modulo:

- las **cuentas** (cajas y bancos) con su saldo de apertura;
- el **libro de movimientos** de cada cuenta (ingreso/egreso);
- las **transferencias** entre cuentas, que mueven plata sin cambiar el total;
- el **saldo** de una cuenta a una fecha dada;
- el **reverso** de un movimiento y la **anulacion** de una transferencia.

Reglas de negocio:

- El saldo es ``opening_balance + ingresos - egresos`` de los movimientos
  con fecha igual o posterior a la apertura y hasta la fecha consultada.
- No se registran movimientos ni transferencias con fecha anterior a la
  apertura de la cuenta: quedarian fuera del saldo.
- Nada se edita ni se borra: un error se corrige con un movimiento contrario.
- El reverso (manual, de una transferencia anulada o de un egreso de pago
  anulado) se fecha con el dia de la anulacion, o con la fecha del original si
  esta es futura, para no alterar los saldos de dias ya cerrados.
- Los importes se manejan en ``Decimal`` y se cuantizan a 2 decimales con la
  politica monetaria comun de FEMAG (:mod:`app.services.money`).

La UI y la integracion con pagos a proveedores quedan para las etapas 2 y 3;
por eso el servicio no toca menu, permisos ni audit trail todavia.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation

from app.models.base import utc_now
from app.models.security import User
from app.models.suppliers import Supplier, SupplierPayment
from app.models.treasury import CashAccount, CashMovement, CashTransfer
from app.services.money import quantize_money
from app.services.permission_service import PermissionService

#: Unica moneda que admite esta etapa del modulo.
CURRENCY = "ARS"

#: Item del menu con el que se controlan los permisos de la pantalla.
MENU_SECTION = "Producción"
MENU_TITLE = "Tesorería"

ZERO = Decimal("0.00")

#: Cuentas con las que arranca cualquier instalacion. El legacy ya trabajaba
#: con estas tres cajas, asi que se crean sin saldo y con fecha de hoy.
DEFAULT_ACCOUNT_NAMES = ("Caja 1", "Caja 2", "Otros/Cheques")


def local_today() -> date:
    """Fecha local de hoy.

    Es el unico punto donde el modulo consulta el reloj para fechar una
    anulacion, asi los tests pueden fijarla con ``monkeypatch`` y no dependen
    del dia en que se ejecutan.
    """
    return date.today()


class TreasuryError(ValueError):
    """Error de negocio al operar sobre cuentas, movimientos o transferencias."""


def _has_menu_permission(user: User | None, action: str) -> bool:
    if user is None or not getattr(user, "active", False):
        return False
    if PermissionService.is_administrator(user):
        return True
    return PermissionService().has_permission(user, MENU_SECTION, action, MENU_TITLE)


def can_view_treasury(user: User | None) -> bool:
    """Puede abrir la pantalla de tesoreria."""
    return _has_menu_permission(user, "ver")


def can_create_treasury_accounts(user: User | None) -> bool:
    """Puede dar de alta una cuenta de tesoreria."""
    return _has_menu_permission(user, "crear")


def can_edit_treasury_accounts(user: User | None) -> bool:
    """Puede editar una cuenta de tesoreria existente."""
    return _has_menu_permission(user, "modificar")


def can_annul_treasury(user: User | None) -> bool:
    """Puede anular transferencias y reversar movimientos.

    Es la accion sensible del modulo: la usa la pantalla para mostrar los
    botones de anulacion y reverso.
    """
    return _has_menu_permission(user, "anular")


class TreasuryService:
    """Registra movimientos y transferencias y calcula el saldo de las cuentas."""

    def __init__(self, current_user: str):
        current_user = (current_user or "").strip()
        if not current_user:
            raise TreasuryError(
                "La operacion de tesoreria necesita un usuario responsable."
            )
        self.current_user = current_user

    # ------------------------------------------------------------------
    # Cuentas
    # ------------------------------------------------------------------
    def create_account(
        self,
        *,
        name,
        kind,
        opening_balance=0,
        opening_date=None,
        active=True,
        notes=None,
    ) -> CashAccount:
        """Da de alta una caja o un banco con su saldo de apertura.

        El nombre es unico: se compara sin distinguir mayusculas ni espacios
        sobrantes para no terminar con dos "Caja 1". La moneda de esta etapa es
        siempre ARS y el importe se guarda cuantizado a dos decimales. El saldo
        de apertura puede ser negativo (un banco en descubierto).
        """
        nombre = self._required_text(name, "el nombre de la cuenta", 60)
        self._check_account_name_available(nombre)
        tipo = self._account_kind(kind)
        saldo = self._money_amount(opening_balance, "El saldo de apertura")
        fecha = self._account_date(opening_date, "la fecha de apertura")
        return CashAccount.create(
            name=nombre,
            kind=tipo,
            currency=CURRENCY,
            opening_balance=saldo,
            opening_date=fecha,
            active=bool(active),
            notes=self._optional_text(notes),
        )

    def update_account(
        self,
        account,
        *,
        name=None,
        kind=None,
        opening_balance=None,
        opening_date=None,
        active=None,
        notes=None,
    ) -> CashAccount:
        """Actualiza una cuenta existente.

        ``None`` deja el campo como estaba. Este servicio valida tipos y
        unicidad, pero no bloquea cambios de apertura ni la desactivacion: la
        pantalla es la que advierte cuando la cuenta ya tiene movimientos o
        saldo, porque es ahi donde el operador puede decidir.
        """
        cuenta = self._account(account)
        if name is not None:
            nombre = self._required_text(name, "el nombre de la cuenta", 60)
            self._check_account_name_available(nombre, exclude=cuenta)
            cuenta.name = nombre
        if kind is not None:
            cuenta.kind = self._account_kind(kind)
        if opening_balance is not None:
            cuenta.opening_balance = self._money_amount(
                opening_balance, "El saldo de apertura"
            )
        if opening_date is not None:
            cuenta.opening_date = self._account_date(
                opening_date, "la fecha de apertura"
            )
        if active is not None:
            cuenta.active = bool(active)
        if notes is not None:
            cuenta.notes = self._optional_text(notes)
        cuenta.save()
        return cuenta

    def list_accounts(self, *, include_inactive: bool = True) -> list[CashAccount]:
        """Cuentas de tesoreria, en el orden en que se dieron de alta."""
        query = CashAccount.select()
        if not include_inactive:
            query = query.where(CashAccount.active == True)  # noqa: E712
        return list(query.order_by(CashAccount.id))

    # ------------------------------------------------------------------
    # Consultas
    # ------------------------------------------------------------------
    def balance(self, account, at: date | None = None) -> Decimal:
        """Saldo de ``account`` a la fecha ``at`` (hoy si no se indica).

        Se toma el saldo de apertura y se le suman los ingresos y se le restan
        los egresos con fecha mayor o igual a la apertura y menor o igual a
        ``at``. Antes de la apertura el saldo es cero: el corte esta en el
        saldo inicial.
        """
        return self._balance(self._account(account), at)

    def _balance(self, account: CashAccount, at: date | None) -> Decimal:
        cuando = at or date.today()
        if cuando < account.opening_date:
            return ZERO
        total = quantize_money(account.opening_balance)
        movimientos = CashMovement.select().where(
            CashMovement.account == account,
            CashMovement.movement_date >= account.opening_date,
            CashMovement.movement_date <= cuando,
        )
        for movimiento in movimientos:
            importe = quantize_money(movimiento.amount)
            if movimiento.direction == CashMovement.DIRECTION_IN:
                total += importe
            elif movimiento.direction == CashMovement.DIRECTION_OUT:
                total -= importe
        return quantize_money(total)

    def balances(self, at: date | None = None) -> dict[int, Decimal]:
        """Saldo de todas las cuentas a la fecha ``at``, indexado por id."""
        return {
            account.id: self._balance(account, at)
            for account in CashAccount.select().order_by(CashAccount.id)
        }

    def movements(
        self, account, date_from: date | None = None, date_to: date | None = None
    ) -> list[CashMovement]:
        """Movimientos de la cuenta, ordenados por fecha y por id.

        El filtro de fechas es inclusivo. No aplica el corte de apertura: el
        libro muestra todo lo que se registro y solo :meth:`balance` ignora lo
        anterior al saldo inicial.
        """
        cuenta = self._account(account)
        query = CashMovement.select().where(CashMovement.account == cuenta)
        if date_from is not None:
            query = query.where(CashMovement.movement_date >= date_from)
        if date_to is not None:
            query = query.where(CashMovement.movement_date <= date_to)
        return list(
            query.order_by(CashMovement.movement_date, CashMovement.id)
        )

    def list_transfers(
        self,
        *,
        date_from: date | None = None,
        date_to: date | None = None,
        include_annulled: bool = True,
    ) -> list[CashTransfer]:
        """Transferencias entre cuentas, de la mas nueva a la mas vieja.

        El filtro de fechas es inclusivo. Por defecto se incluyen las anuladas,
        porque el libro conserva el rastro de lo que paso; la pantalla las
        muestra con su estado.
        """
        query = CashTransfer.select()
        if not include_annulled:
            query = query.where(CashTransfer.status == CashTransfer.STATUS_ACTIVE)
        if date_from is not None:
            query = query.where(CashTransfer.transfer_date >= date_from)
        if date_to is not None:
            query = query.where(CashTransfer.transfer_date <= date_to)
        return list(
            query.order_by(
                CashTransfer.transfer_date.desc(), CashTransfer.id.desc()
            )
        )

    # ------------------------------------------------------------------
    # Movimientos
    # ------------------------------------------------------------------
    def register_movement(
        self,
        *,
        account,
        movement_date,
        direction,
        amount,
        concept,
        detail=None,
        source=CashMovement.SOURCE_OTHER,
        payment=None,
        supplier=None,
        transfer=None,
        source_ref=None,
    ) -> CashMovement:
        """Registra un ingreso o un egreso en el libro de una cuenta.

        La fecha no puede ser anterior a la apertura de la cuenta, porque ese
        movimiento quedaria fuera del saldo. Con ``source_ref`` la operacion es
        idempotente: si ese hecho ya genero
        un movimiento con los mismos datos (cuenta, fecha, direccion e
        importe), se devuelve el existente en vez de duplicarlo. Si la misma
        clave llega con otros datos se rechaza, porque entonces no es el mismo
        hecho. Es la proteccion contra el doble clic o el reintento.
        """
        cuenta = self._account(account)
        self._check_usable(cuenta)
        if direction not in CashMovement.DIRECTIONS:
            raise TreasuryError(
                f"La direccion {direction!r} no es valida. Use "
                f"{CashMovement.DIRECTION_IN!r} o {CashMovement.DIRECTION_OUT!r}."
            )
        if source not in CashMovement.SOURCES:
            raise TreasuryError(f"El origen {source!r} no es valido.")
        if movement_date is None:
            raise TreasuryError("Debe indicar la fecha del movimiento.")
        if movement_date < cuenta.opening_date:
            raise TreasuryError(
                f"La fecha del movimiento ({movement_date:%d/%m/%Y}) es anterior "
                f"a la apertura de la cuenta {cuenta.name} "
                f"({cuenta.opening_date:%d/%m/%Y}): el saldo no lo tomaria en "
                "cuenta. Registrelo con una fecha igual o posterior a la apertura."
            )
        importe = self._positive_amount(amount, "El importe del movimiento")
        concepto = self._required_text(concept, "el concepto", 120)
        nota = self._optional_text(detail)
        ref = self._optional_text(source_ref)
        if ref is not None and len(ref) > 180:
            raise TreasuryError("El source_ref no puede superar los 180 caracteres.")
        pago = self._optional(payment, SupplierPayment, "pago")
        proveedor = self._optional(supplier, Supplier, "proveedor")
        transferencia = self._optional(transfer, CashTransfer, "transferencia")

        if ref is not None:
            existente = CashMovement.get_or_none(CashMovement.source_ref == ref)
            if existente is not None:
                self._ensure_same_fact(
                    existente, cuenta, movement_date, direction, importe, ref
                )
                return existente

        return CashMovement.create(
            account=cuenta,
            movement_date=movement_date,
            direction=direction,
            amount=importe,
            currency=CURRENCY,
            concept=concepto,
            detail=nota,
            source=source,
            payment=pago,
            supplier=proveedor,
            transfer=transferencia,
            source_ref=ref,
            created_by=self.current_user,
        )

    def reverse_movement(self, movement, *, reason: str) -> CashMovement:
        """Genera el movimiento contrario de ``movement`` y devuelve el reverso.

        El original no se toca. El reverso va a la misma cuenta, con la
        direccion opuesta y la **fecha de la anulacion** (hoy), no la del
        original: asi no se mueven los saldos de dias ya cerrados y el saldo
        actual vuelve al que era antes del movimiento. Si el original tiene
        fecha futura, el reverso usa esa fecha, porque no puede registrarse
        antes del hecho que revierte. Se exige un motivo, que queda en el
        detalle del movimiento.

        Un movimiento ya revertido devuelve su reverso (idempotente) y no se
        admite revertir un reverso.
        """
        if movement is None or not isinstance(movement, CashMovement):
            raise TreasuryError("Debe seleccionar un movimiento.")
        try:
            original = CashMovement.get_by_id(movement.id)
        except CashMovement.DoesNotExist as exc:
            raise TreasuryError("El movimiento seleccionado no existe.") from exc
        motivo = self._required_text(reason, "el motivo del reverso")
        if original.source == CashMovement.SOURCE_REVERSAL:
            raise TreasuryError("No se puede revertir un movimiento de reverso.")

        database = CashMovement._meta.database
        with database.atomic():
            return self._create_reversal(original, reason=motivo, suffix="reverse")

    # ------------------------------------------------------------------
    # Transferencias
    # ------------------------------------------------------------------
    def register_transfer(
        self,
        *,
        from_account,
        to_account,
        amount,
        transfer_date,
        concept,
        detail=None,
    ) -> CashTransfer:
        """Transfiere plata entre dos cuentas, en una sola transaccion.

        Crea la transferencia y sus dos movimientos (egreso en el origen e
        ingreso en el destino). Las cuentas tienen que ser distintas y estar
        activas; el total de la tesoreria no cambia. La fecha no puede ser
        anterior a la apertura de ninguna de las dos cuentas.
        """
        origen = self._account(from_account, "cuenta de origen")
        destino = self._account(to_account, "cuenta de destino")
        if origen.id == destino.id:
            raise TreasuryError(
                "La cuenta de origen y la de destino tienen que ser distintas."
            )
        self._check_usable(origen)
        self._check_usable(destino)
        if transfer_date is None:
            raise TreasuryError("Debe indicar la fecha de la transferencia.")
        corte = max(origen.opening_date, destino.opening_date)
        if transfer_date < corte:
            cuenta_corte = (
                origen
                if origen.opening_date == corte
                else destino
            )
            raise TreasuryError(
                f"La fecha de la transferencia ({transfer_date:%d/%m/%Y}) es "
                f"anterior a la apertura de la cuenta {cuenta_corte.name} "
                f"({corte:%d/%m/%Y}): el saldo no la tomaria en cuenta. "
                "Registrela con una fecha igual o posterior a la apertura."
            )
        importe = self._positive_amount(amount, "El importe de la transferencia")
        concepto = self._required_text(concept, "el concepto", 120)
        nota = self._optional_text(detail)

        database = CashTransfer._meta.database
        with database.atomic():
            transferencia = CashTransfer.create(
                from_account=origen,
                to_account=destino,
                amount=importe,
                currency=CURRENCY,
                transfer_date=transfer_date,
                concept=concepto,
                detail=nota,
                created_by=self.current_user,
                status=CashTransfer.STATUS_ACTIVE,
            )
            CashMovement.create(
                account=origen,
                movement_date=transfer_date,
                direction=CashMovement.DIRECTION_OUT,
                amount=importe,
                currency=CURRENCY,
                concept=f"Transferencia a {destino.name}"[:120],
                detail=nota,
                source=CashMovement.SOURCE_TRANSFER,
                transfer=transferencia,
                source_ref=f"CashTransfer:{transferencia.id}:out",
                created_by=self.current_user,
            )
            CashMovement.create(
                account=destino,
                movement_date=transfer_date,
                direction=CashMovement.DIRECTION_IN,
                amount=importe,
                currency=CURRENCY,
                concept=f"Transferencia desde {origen.name}"[:120],
                detail=nota,
                source=CashMovement.SOURCE_TRANSFER,
                transfer=transferencia,
                source_ref=f"CashTransfer:{transferencia.id}:in",
                created_by=self.current_user,
            )
        return transferencia

    def annul_transfer(self, transfer, *, reason: str) -> CashTransfer:
        """Anula una transferencia: revierte sus movimientos y la marca anulada.

        Los movimientos originales quedan en el libro y se les agrega el
        reverso con la fecha de la anulacion (hoy), de modo que el saldo
        actual de las dos cuentas vuelve al de antes de la transferencia sin
        alterar los saldos de dias ya cerrados. La transferencia conserva el
        motivo, la fecha y el usuario de la anulacion.
        """
        if transfer is None or not isinstance(transfer, CashTransfer):
            raise TreasuryError("Debe seleccionar una transferencia.")
        motivo = self._required_text(reason, "el motivo de la anulacion")

        database = CashTransfer._meta.database
        with database.atomic():
            try:
                transferencia = CashTransfer.get_by_id(transfer.id)
            except CashTransfer.DoesNotExist as exc:
                raise TreasuryError(
                    "La transferencia seleccionada no existe."
                ) from exc
            if transferencia.status == CashTransfer.STATUS_ANNULLED:
                raise TreasuryError("La transferencia ya esta anulada.")
            originales = list(
                CashMovement.select()
                .where(
                    CashMovement.transfer == transferencia,
                    CashMovement.source == CashMovement.SOURCE_TRANSFER,
                )
                .order_by(CashMovement.id)
            )
            if not originales:
                raise TreasuryError(
                    "No se encontraron los movimientos de la transferencia."
                )
            for original in originales:
                self._create_reversal(original, reason=motivo, suffix="annul")
            transferencia.status = CashTransfer.STATUS_ANNULLED
            transferencia.annulled_at = utc_now()
            transferencia.annulled_by = self.current_user
            transferencia.annulment_reason = motivo
            transferencia.save()
        return transferencia

    # ------------------------------------------------------------------
    # Datos iniciales
    # ------------------------------------------------------------------
    def seed_default_accounts(self) -> list[CashAccount]:
        """Crea Caja 1, Caja 2 y Otros/Cheques si no existen.

        Es idempotente: se busca por nombre (unico) y no se modifica una cuenta
        que ya existe, para no pisar un saldo de apertura cargado a mano.
        """
        hoy = date.today()
        cuentas = []
        for nombre in DEFAULT_ACCOUNT_NAMES:
            cuenta, _ = CashAccount.get_or_create(
                name=nombre,
                defaults={
                    "kind": CashAccount.KIND_CASH,
                    "currency": CURRENCY,
                    "opening_balance": ZERO,
                    "opening_date": hoy,
                    "active": True,
                },
            )
            cuentas.append(cuenta)
        return cuentas

    # ------------------------------------------------------------------
    # Internos
    # ------------------------------------------------------------------
    def _create_reversal(
        self, original: CashMovement, *, reason: str, suffix: str
    ) -> CashMovement:
        """Crea (o recupera) el reverso de un movimiento.

        El ``source_ref`` sale del id del original, asi que el reverso es unico
        por movimiento y por via (``reverse`` manual o ``annul`` de una
        transferencia). Si el movimiento ya tenia un reverso se devuelve ese,
        sin sumar un segundo.

        La fecha del reverso es la de la anulacion (hoy), salvo que el original
        tenga fecha futura: en ese caso se respeta la fecha del original para
        no registrar el reverso antes del hecho que revierte. Nunca se usa la
        fecha del original si esta ya paso, para no alterar dias cerrados.
        """
        ref = f"CashMovement:{original.id}:{suffix}"
        existente = CashMovement.get_or_none(CashMovement.source_ref == ref)
        if existente is not None:
            return existente
        ya_revertido = CashMovement.get_or_none(CashMovement.reversal_of == original)
        if ya_revertido is not None:
            return ya_revertido

        direccion = (
            CashMovement.DIRECTION_IN
            if original.direction == CashMovement.DIRECTION_OUT
            else CashMovement.DIRECTION_OUT
        )
        fecha = max(local_today(), original.movement_date)
        return CashMovement.create(
            account=original.account_id,
            movement_date=fecha,
            direction=direccion,
            amount=quantize_money(original.amount),
            currency=original.currency,
            concept=f"Reverso: {original.concept}"[:120],
            detail=reason,
            source=CashMovement.SOURCE_REVERSAL,
            transfer=original.transfer_id,
            reversal_of=original,
            source_ref=ref,
            created_by=self.current_user,
        )

    @staticmethod
    def _check_account_name_available(
        name: str, *, exclude: CashAccount | None = None
    ) -> None:
        buscado = name.casefold()
        for cuenta in CashAccount.select():
            if exclude is not None and cuenta.id == exclude.id:
                continue
            if cuenta.name.strip().casefold() == buscado:
                raise TreasuryError(
                    f"Ya existe una cuenta llamada {cuenta.name!r}. "
                    "Elija otro nombre."
                )

    @staticmethod
    def _account_kind(kind) -> str:
        tipo = "" if kind is None else str(kind).strip().lower()
        if tipo not in CashAccount.KINDS:
            raise TreasuryError(
                f"El tipo de cuenta {kind!r} no es valido. Use "
                f"{CashAccount.KIND_CASH!r} (caja) o {CashAccount.KIND_BANK!r} "
                "(banco)."
            )
        return tipo

    @staticmethod
    def _money_amount(value, label: str) -> Decimal:
        try:
            amount = quantize_money(value)
        except (InvalidOperation, TypeError, ValueError) as exc:
            raise TreasuryError(f"{label} no es valido: {value!r}") from exc
        if not amount.is_finite():
            raise TreasuryError(f"{label} no es valido: {value!r}")
        return amount

    @staticmethod
    def _account_date(value, label: str) -> date:
        if value is None:
            return date.today()
        if not isinstance(value, date):
            raise TreasuryError(f"{label} no es valida: {value!r}")
        return value

    @staticmethod
    def _account(account, label: str = "cuenta") -> CashAccount:
        if account is None or not isinstance(account, CashAccount):
            raise TreasuryError(f"Debe seleccionar una {label} de tesoreria.")
        try:
            return CashAccount.get_by_id(account.id)
        except CashAccount.DoesNotExist as exc:
            raise TreasuryError(f"La {label} seleccionada no existe.") from exc

    @staticmethod
    def _check_usable(account: CashAccount) -> None:
        if not account.active:
            raise TreasuryError(f"La cuenta {account.name} esta inactiva.")
        if account.currency != CURRENCY:
            raise TreasuryError(
                f"La cuenta {account.name} no opera en {CURRENCY}."
            )

    @staticmethod
    def _positive_amount(value, label: str) -> Decimal:
        try:
            amount = quantize_money(value)
        except (InvalidOperation, TypeError, ValueError) as exc:
            raise TreasuryError(f"{label} no es valido: {value!r}") from exc
        if not amount.is_finite() or amount <= ZERO:
            raise TreasuryError(f"{label} tiene que ser mayor a cero.")
        return amount

    @staticmethod
    def _required_text(value, label: str, max_length: int | None = None) -> str:
        texto = "" if value is None else str(value).strip()
        if not texto:
            raise TreasuryError(f"Debe indicar {label}.")
        if max_length is not None and len(texto) > max_length:
            raise TreasuryError(
                f"{label.capitalize()} no puede superar los {max_length} caracteres."
            )
        return texto

    @staticmethod
    def _optional_text(value) -> str | None:
        if value is None:
            return None
        texto = str(value).strip()
        return texto or None

    @staticmethod
    def _optional(value, model, label: str):
        if value is None:
            return None
        if not isinstance(value, model):
            raise TreasuryError(f"El {label} indicado no es valido.")
        return value

    @staticmethod
    def _ensure_same_fact(
        existente: CashMovement,
        account: CashAccount,
        movement_date,
        direction,
        amount: Decimal,
        ref: str,
    ) -> None:
        mismo_hecho = (
            existente.account_id == account.id
            and existente.movement_date == movement_date
            and existente.direction == direction
            and quantize_money(existente.amount) == amount
        )
        if not mismo_hecho:
            raise TreasuryError(
                f"El source_ref {ref!r} ya esta usado por otro movimiento con "
                "otros datos: no se puede reutilizar para un hecho distinto."
            )
