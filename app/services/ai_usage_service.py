"""Cupo diario y registro persistente del uso de IA (#1110).

Sin PyQt ni Flask: la webapp, el escritorio y los hilos de trabajo comparten
este servicio. El cupo lo aplica el asistente; la captura de foto/PDF solo
registra cada llamada, sin descontar cupo.

Las conexiones las abre el propio servicio con ``connect(reuse_if_open=True)``
y las cierra al terminar únicamente si las abrió él. Así el hilo de trabajo de
la captura no cierra la conexión del hilo principal y viceversa.
"""

from __future__ import annotations

import logging
import re
import socket
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from peewee import fn

from app.config.database import database_proxy
from app.models.agent import AgentUsage, AgentUsageDaily
from app.models.base import utc_now
from app.models.security import User
from app.models.system import AppParameter
from app.services.ai_provider import AICallRecord
from app.services.audit_service import AuditService
from app.services.permission_service import PermissionService

logger = logging.getLogger("femag.ai")

#: Argentina usa UTC-3 fijo (sin horario de verano), igual que el tipo de
#: cambio. No se usa ``zoneinfo`` ni la hora local del puesto: la base puede
#: estar en otro huso y el día del cupo debe ser el mismo en toda la planta.
ZONA_AR = timezone(timedelta(hours=-3))

PARAM_USER_LIMIT = "ia.limite_diario_usuario"
PARAM_GLOBAL_LIMIT = "ia.limite_diario_global"
DEFAULT_USER_LIMIT = 100
DEFAULT_GLOBAL_LIMIT = 500
MIN_LIMIT = 0
MAX_LIMIT = 1_000_000

SCOPE_GLOBAL = "global"

RESULT_OK = "ok"
RESULT_USER_LIMIT = "limite_usuario"
RESULT_GLOBAL_LIMIT = "limite_global"

_DIGITS = re.compile(r"^[0-9]+$")


@dataclass(frozen=True)
class AIUsageLimits:
    """Límites diarios vigentes: por usuario y global."""

    per_user: int
    total: int


@dataclass(frozen=True)
class AIUsageContext:
    """Contexto de quién hizo la llamada de captura (no consume cupo)."""

    username: str | None
    workstation: str | None = None


def argentina_day(now: datetime | None = None) -> date:
    """Día calendario en Argentina (UTC-3 fijo) para un instante dado."""

    if now is None:
        now = datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    return now.astimezone(ZONA_AR).date()


@contextmanager
def _connection():
    """Abre la conexión si hace falta y la cierra solo si la abrió acá."""

    database = database_proxy.obj
    if database is None:
        raise RuntimeError("La base de datos no está inicializada.")
    was_closed = database.is_closed()
    try:
        database.connect(reuse_if_open=True)
        yield database
    finally:
        if was_closed and not database.is_closed():
            database.close()


def _warn_invalid_parameter(key: str) -> None:
    # No se incluye el valor leído: puede ser cualquier texto cargado a mano.
    logger.warning(
        "El parámetro %s no es un límite de IA válido; se usa el predeterminado.",
        key,
    )


def _parse_limit(
    key: str,
    default: int,
    existing: AppParameter | None,
    *,
    warn: bool = True,
) -> int:
    def invalid() -> int:
        if warn:
            _warn_invalid_parameter(key)
        return default

    if existing is None:
        return default
    raw = existing.value
    if raw is None:
        return invalid()
    text = str(raw).strip()
    if not text or not _DIGITS.fullmatch(text):
        return invalid()
    try:
        value = int(text)
    except (ValueError, OverflowError):
        return invalid()
    if value < MIN_LIMIT or value > MAX_LIMIT:
        return invalid()
    return value


def _is_valid_limit(existing: AppParameter | None) -> bool:
    """Indica si la fila guardada tiene un límite utilizable; ausente vale."""

    if existing is None:
        return True
    raw = existing.value
    if raw is None:
        return False
    text = str(raw).strip()
    if not text or not _DIGITS.fullmatch(text):
        return False
    try:
        value = int(text)
    except (ValueError, OverflowError):
        return False
    return MIN_LIMIT <= value <= MAX_LIMIT


def _load_limits(database, *, warn: bool = True) -> AIUsageLimits:
    rows = {
        row.key: row
        for row in AppParameter.select().where(
            AppParameter.key.in_((PARAM_USER_LIMIT, PARAM_GLOBAL_LIMIT))
        )
    }
    return AIUsageLimits(
        per_user=_parse_limit(
            PARAM_USER_LIMIT,
            DEFAULT_USER_LIMIT,
            rows.get(PARAM_USER_LIMIT),
            warn=warn,
        ),
        total=_parse_limit(
            PARAM_GLOBAL_LIMIT,
            DEFAULT_GLOBAL_LIMIT,
            rows.get(PARAM_GLOBAL_LIMIT),
            warn=warn,
        ),
    )


def _validate_limit_value(name: str, value) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} debe ser un número entero.")
    if value < MIN_LIMIT or value > MAX_LIMIT:
        raise ValueError(
            f"{name} debe estar entre {MIN_LIMIT} y {MAX_LIMIT}."
        )
    return value


def _save_parameter(key: str, value: int) -> None:
    row, created = AppParameter.get_or_create(
        key=key, defaults={"value": str(value)}
    )
    if not created and row.value != str(value):
        row.value = str(value)
        row.save(only=[AppParameter.value])


class AIUsageLimitService:
    """Lee y guarda los límites diarios, reserva cupo y registra llamadas."""

    def load(self) -> AIUsageLimits:
        """Lee los límites vigentes desde la base, sin caché."""

        with _connection() as database:
            return _load_limits(database)

    def save(self, *, actor_user_id, per_user: int, total: int) -> AIUsageLimits:
        """Guarda ambos límites y audita el cambio en una sola transacción."""

        with _connection() as database:
            actor = (
                User.get_or_none(User.id == actor_user_id)
                if actor_user_id is not None
                else None
            )
            PermissionService().require_administrator(actor)
            per_user = _validate_limit_value("El límite por usuario", per_user)
            total = _validate_limit_value("El límite global", total)

            with database.atomic():
                stored = {
                    row.key: row
                    for row in AppParameter.select().where(
                        AppParameter.key.in_(
                            (PARAM_USER_LIMIT, PARAM_GLOBAL_LIMIT)
                        )
                    )
                }
                previous = _load_limits(database, warn=False)
                has_invalid = not all(
                    _is_valid_limit(stored.get(key))
                    for key in (PARAM_USER_LIMIT, PARAM_GLOBAL_LIMIT)
                )
                if (
                    not has_invalid
                    and previous.per_user == per_user
                    and previous.total == total
                ):
                    return previous
                _save_parameter(PARAM_USER_LIMIT, per_user)
                _save_parameter(PARAM_GLOBAL_LIMIT, total)
                AuditService().record(
                    user=actor.username,
                    module="Sistema",
                    action="configurar limites de ia",
                    record_ref="ia.limites_diarios",
                    old_value={
                        "per_user": previous.per_user,
                        "total": previous.total,
                    },
                    new_value={"per_user": per_user, "total": total},
                    observation="Límites diarios de uso del asistente de IA.",
                )
                return AIUsageLimits(per_user=per_user, total=total)

    def reserve(self, user_id, *, now: datetime | None = None) -> str:
        """Reserva un pedido del cupo diario y devuelve el resultado."""

        day = argentina_day(now)
        with _connection() as database:
            limits = _load_limits(database)
            user_scope = f"user:{user_id}"
            # Asegurar filas fuera de la transacción evita que dos pedidos
            # simultáneos se pisen creando el contador del día.
            for scope in (user_scope, SCOPE_GLOBAL):
                (
                    AgentUsageDaily.insert(
                        day=day,
                        scope=scope,
                        used=0,
                        created_at=utc_now(),
                        updated_at=utc_now(),
                    )
                    .on_conflict_ignore()
                    .execute()
                )

            with database.atomic():
                user_updated = (
                    AgentUsageDaily.update(used=AgentUsageDaily.used + 1)
                    .where(
                        (AgentUsageDaily.day == day)
                        & (AgentUsageDaily.scope == user_scope)
                        & (AgentUsageDaily.used < limits.per_user)
                    )
                    .execute()
                )
                if not user_updated:
                    return RESULT_USER_LIMIT

                global_updated = (
                    AgentUsageDaily.update(used=AgentUsageDaily.used + 1)
                    .where(
                        (AgentUsageDaily.day == day)
                        & (AgentUsageDaily.scope == SCOPE_GLOBAL)
                        & (AgentUsageDaily.used < limits.total)
                    )
                    .execute()
                )
                if not global_updated:
                    AgentUsageDaily.update(
                        used=AgentUsageDaily.used - 1
                    ).where(
                        (AgentUsageDaily.day == day)
                        & (AgentUsageDaily.scope == user_scope)
                    ).execute()
                    return RESULT_GLOBAL_LIMIT
                return RESULT_OK

    def record_usage(
        self,
        record: AICallRecord,
        *,
        user_id=None,
        username: str | None = None,
        workstation: str | None = None,
        prompt_version: int | None = None,
        result: str | None = None,
    ) -> None:
        """Registra una llamada a la IA. Nunca lanza ni guarda contenido."""

        try:
            with _connection() as database:
                resolved_user_id = user_id
                if resolved_user_id is None and isinstance(username, str):
                    normalized = username.strip().lower()
                    if normalized:
                        user = (
                            User.select()
                            .where(fn.LOWER(User.username) == normalized)
                            .order_by(User.id)
                            .first()
                        )
                        resolved_user_id = user.id if user is not None else None

                usage = record.usage
                tokens_in = usage.tokens_in if usage is not None else None
                tokens_out = usage.tokens_out if usage is not None else None
                tokens_total = usage.tokens_total if usage is not None else None
                AgentUsage.create(
                    request_id=str(uuid.uuid4()),
                    user_id=resolved_user_id,
                    workstation=workstation or socket.gethostname(),
                    feature=record.feature,
                    provider=record.provider,
                    model=record.model,
                    prompt_version=prompt_version,
                    tokens_in=tokens_in,
                    tokens_out=tokens_out,
                    tokens_total=tokens_total,
                    duration_ms=record.duration_ms,
                    result=record.result if result is None else result,
                )
        except Exception as exc:  # noqa: BLE001 - nunca debe romper el flujo
            # Solo el tipo de excepción: el mensaje podría traer datos del
            # entorno o de la consulta y no debe quedar en el log.
            logger.warning(
                "No se pudo registrar el uso de IA; tipo=%s",
                type(exc).__name__,
            )


def reserve(user_id, *, now: datetime | None = None) -> str:
    """Atajo de módulo para reservar cupo diario."""

    return AIUsageLimitService().reserve(user_id, now=now)


def record_usage(
    record: AICallRecord,
    *,
    user_id=None,
    username: str | None = None,
    workstation: str | None = None,
    prompt_version: int | None = None,
    result: str | None = None,
) -> None:
    """Atajo de módulo para registrar una llamada a la IA."""

    AIUsageLimitService().record_usage(
        record,
        user_id=user_id,
        username=username,
        workstation=workstation,
        prompt_version=prompt_version,
        result=result,
    )
