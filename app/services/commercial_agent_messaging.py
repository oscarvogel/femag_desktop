"""Envío controlado por WhatsApp y polling entrante (#1125, etapa 2, tramo B2).

Reglas de seguridad:

- El envío real sólo ocurre en modo ``pilot``; por defecto queda ``off`` y
  ``kill_switch`` también lo apaga.
- En ``pilot`` se exige una allowlist no vacía y el teléfono del cliente debe
  estar en ella (comparación por dígitos normalizados).
- Sólo se envía dentro del horario configurado (día y hora de Argentina) y
  respetando los topes diarios global y por conversación.
- El outbox es idempotente: trabaja sobre ``commercial_message`` con estados
  propios, ``external_ref`` estable y ``gateway_message_id`` único. Los
  borradores del tramo B1 pasan a ``pendiente`` sólo al intentar el envío;
  en ``dry_run`` no se escribe ni se llama al gateway.
- Los reintentos usan backoff exponencial y un máximo de intentos. Los errores
  4xx (salvo 429) no se reintentan: el mensaje queda ``fallido``.
- El polling entrante sólo lee el gateway con scope ``logs:read``, ignora
  grupos y mensajes sin texto, usa ``senderPhone`` como único teléfono válido
  y nunca deriva un número desde ``senderJid``/LID. El checkpoint se actualiza
  recién después de procesar.
- El cliente puede pedir pausa humana por CLI (``pause``/``resume``); una
  conversación pausada, escalada, con opt-out o cerrada no recibe envíos
  automáticos.
"""

from __future__ import annotations

import logging
from datetime import datetime, time, timedelta, timezone

from app.models.commercial_agent import (
    CommercialConversation,
    CommercialGatewayCheckpoint,
    CommercialMessage,
    CommercialPilotClient,
    CommercialOpportunity,
    CommercialSignal,
)
from app.models.masters import Client
from app.services.audit_service import AuditService
from app.services.commercial_agent_context import (
    SEND_MODES,
    CommercialAgentSettings,
    argentina_now,
    build_transcription_provider,
)
from app.services.commercial_agent_gateway import CommercialAgentGateway
from app.services.commercial_conversation_service import (
    AUDIT_MODULE,
    DEFAULT_ACTOR,
    CommercialConversationService,
)
from app.services.whatsapp_api_client import WhatsAppApiError
from app.services.whatsapp_contact_resolver import (
    clasificar_canonico,
    resolver_contacto,
)
from app.services.whatsapp_phone_classifier import ESTADO_CELULAR, solo_digitos

logger = logging.getLogger("femag.commercial_agent")

OUTBOUND = CommercialMessage.DIRECTION_OUTBOUND
SENT_STATUSES = (
    CommercialMessage.STATUS_QUEUED,
    CommercialMessage.STATUS_ACCEPTED,
    CommercialMessage.STATUS_DELIVERED,
    CommercialMessage.STATUS_READ,
)
DISPATCHABLE_STATUSES = (
    CommercialMessage.STATUS_DRAFT,
    CommercialMessage.STATUS_PENDING,
)
TERMINAL_GATEWAY_STATUSES = (
    CommercialMessage.STATUS_DELIVERED,
    CommercialMessage.STATUS_READ,
    CommercialMessage.STATUS_FAILED,
)


# ---------------------------------------------------------------------------
# Helpers de teléfono y fecha
# ---------------------------------------------------------------------------


def normalize_phone(value) -> str:
    """Dígitos internacionales del teléfono, o cadena vacía si no sirve.

    Acepta la forma canónica sin ``+`` (``549...``), la internacional con
    ``+`` y formatos locales reconocibles; el gateway expone ``senderPhone``
    en dígitos, por eso se comparan siempre dígitos.
    """

    if value is None:
        return ""
    text = str(value).strip()
    if not text:
        return ""
    classification = clasificar_canonico(text)
    if classification.estado == ESTADO_CELULAR:
        return classification.normalizado
    digits = solo_digitos(text)
    return digits if len(digits) >= 8 else ""


def _send_phone(client: Client | None) -> str:
    """Teléfono válido para WhatsApp del cliente (regla única de #923)."""

    if client is None:
        return ""
    contact = resolver_contacto(
        whatsapp_phone=getattr(client, "whatsapp_phone", None),
        phone=getattr(client, "phone", None),
    )
    return contact.numero if contact.enviable else ""


def pilot_allowlist_from_db() -> tuple[str, ...]:
    """Teléfonos normalizados de los clientes seleccionados como piloto."""

    entries: list[str] = []
    rows = (
        CommercialPilotClient.select()
        .where(CommercialPilotClient.status == CommercialPilotClient.STATUS_ACTIVE)
        .order_by(CommercialPilotClient.id)
    )
    for row in rows:
        client = Client.get_or_none(Client.id == row.client_id)
        if client is None or not client.active:
            continue
        digits = normalize_phone(_send_phone(client))
        if digits and digits not in entries:
            entries.append(digits)
    return tuple(entries)


def _as_utc(value: datetime | str | None) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            value = datetime.fromisoformat(text)
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _utc_now(value: datetime | None = None) -> datetime:
    return _as_utc(value) or datetime.now(timezone.utc)


def _parse_gateway_dt(value) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return _as_utc(value)
    text = str(value).strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return _as_utc(parsed)


def _format_gateway_dt(value: datetime | None) -> str | None:
    moment = _as_utc(value)
    if moment is None:
        return None
    return (
        moment.strftime("%Y-%m-%dT%H:%M:%S.")
        + f"{moment.microsecond // 1000:03d}Z"
    )


def _iso(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return _as_utc(value).isoformat()
    return str(value)


def _art_day_bounds(now: datetime) -> tuple[datetime, datetime]:
    local = argentina_now(now)
    start_local = local.replace(hour=0, minute=0, second=0, microsecond=0)
    end_local = start_local + timedelta(days=1)
    return start_local.astimezone(timezone.utc), end_local.astimezone(timezone.utc)


def _parse_hhmm(value: str, default: time) -> time:
    try:
        parts = str(value or "").split(":")
        hour = int(parts[0])
        minute = int(parts[1]) if len(parts) > 1 else 0
    except (TypeError, ValueError):
        return default
    if 0 <= hour <= 23 and 0 <= minute <= 59:
        return time(hour, minute)
    return default


def inside_schedule(settings: CommercialAgentSettings, now: datetime) -> bool:
    local = argentina_now(now)
    if settings.schedule_weekdays and local.isoweekday() not in settings.schedule_weekdays:
        return False
    start = _parse_hhmm(settings.schedule_start, time(9, 0))
    end = _parse_hhmm(settings.schedule_end, time(18, 0))
    current = local.time().replace(tzinfo=None)
    if start <= end:
        return start <= current <= end
    return current >= start or current <= end


# ---------------------------------------------------------------------------
# Servicio
# ---------------------------------------------------------------------------


class CommercialMessagingService:
    """Outbox, polling entrante, pausa humana y métricas del agente."""

    def __init__(
        self,
        settings: CommercialAgentSettings | None = None,
        *,
        gateway: CommercialAgentGateway | None = None,
        conversation_service: CommercialConversationService | None = None,
        ai_provider=None,
        transcription_provider=None,
    ):
        self.settings = settings or CommercialAgentSettings.from_db()
        self.gateway = gateway or CommercialAgentGateway(self.settings)
        self.conversations = conversation_service or CommercialConversationService(
            self.settings
        )
        self.ai_provider = ai_provider
        self.transcription_provider = transcription_provider

    # -- auditoría ------------------------------------------------------

    @staticmethod
    def _audit(action: str, record_ref: str, *, new_value=None, observation=None) -> None:
        try:
            AuditService().record(
                user=DEFAULT_ACTOR,
                module=AUDIT_MODULE,
                action=action,
                record_ref=record_ref,
                new_value=new_value,
                observation=observation,
            )
        except Exception as exc:  # noqa: BLE001 - auditar no rompe el flujo
            logger.warning(
                "commercial_agent_audit_error tipo=%s", type(exc).__name__
            )

    # -- modo y allowlist -----------------------------------------------

    def _effective_mode(self, dry_run: bool) -> str:
        if dry_run:
            return "dry_run"
        if self.settings.kill_switch:
            return "off"
        mode = str(self.settings.send_mode or "off").lower()
        return mode if mode in SEND_MODES else "off"

    def _allowlist(self) -> tuple[str, ...]:
        if self.settings.pilot_source != "memory":
            return pilot_allowlist_from_db()
        entries: list[str] = []
        for raw in self.settings.allowlist:
            digits = normalize_phone(raw)
            if digits and digits not in entries:
                entries.append(digits)
        return tuple(entries)

    def _count_sent(self, now: datetime, conversation_id: int | None = None) -> int:
        start, end = _art_day_bounds(now)
        query = CommercialMessage.select().where(
            (CommercialMessage.direction == OUTBOUND)
            & (CommercialMessage.sent_at.is_null(False))
            & (CommercialMessage.sent_at >= start)
            & (CommercialMessage.sent_at < end)
        )
        if conversation_id is not None:
            query = query.where(CommercialMessage.conversation == conversation_id)
        return query.count()

    # -- política de envío ----------------------------------------------

    def evaluate_send(
        self,
        *,
        conversation: CommercialConversation,
        phone: str,
        now: datetime,
        allowlist: tuple[str, ...] | None = None,
    ) -> tuple[bool, str]:
        """Devuelve (permitido, motivo) para el próximo envío de la conversación."""

        mode = self._effective_mode(False)
        if mode == "off":
            return False, "apagado"
        if conversation.status in CommercialConversation.BLOCKED_STATUSES:
            return False, f"conversacion_{conversation.status}"
        if conversation.status not in (
            CommercialConversation.STATUS_DRAFT,
            CommercialConversation.STATUS_OPEN,
        ):
            return False, f"conversacion_{conversation.status}"
        if not phone:
            return False, "sin_telefono"
        allowed_numbers = self._allowlist() if allowlist is None else allowlist
        if not allowed_numbers:
            return False, "allowlist_vacia"
        if normalize_phone(phone) not in allowed_numbers:
            return False, "fuera_de_allowlist"
        if not inside_schedule(self.settings, now):
            return False, "fuera_de_horario"
        per_conversation = self._count_sent(now, conversation.id)
        if (
            self.settings.max_outbound_per_conversation_per_day > 0
            and per_conversation >= self.settings.max_outbound_per_conversation_per_day
        ):
            return False, "limite_conversacion"
        global_today = self._count_sent(now)
        if (
            self.settings.max_outbound_per_day > 0
            and global_today >= self.settings.max_outbound_per_day
        ):
            return False, "limite_diario"
        return True, "permitido"

    # -- outbox ---------------------------------------------------------

    def _outbox_candidates(
        self, *, now: datetime, message_id: int | None, limit: int | None
    ) -> list[CommercialMessage]:
        statuses = (
            (CommercialMessage.STATUS_PENDING,)
            if self.settings.approval_required
            else DISPATCHABLE_STATUSES
        )
        query = CommercialMessage.select().where(
            (CommercialMessage.direction == OUTBOUND)
            & (CommercialMessage.status.in_(statuses))
            & (
                CommercialMessage.next_retry_at.is_null(True)
                | (CommercialMessage.next_retry_at <= now)
            )
        )
        if message_id is not None:
            query = query.where(CommercialMessage.id == message_id)
        size = max(1, int(limit or self.settings.dispatch_limit))
        return list(
            query.order_by(CommercialMessage.conversation, CommercialMessage.seq)
            .limit(size)
        )

    def dispatch_outbox(
        self,
        *,
        now: datetime | None = None,
        message_id: int | None = None,
        limit: int | None = None,
        dry_run: bool = False,
    ) -> dict:
        """Procesa el outbox según el modo configurado (off/dry_run/pilot)."""

        now = _utc_now(now)
        mode = self._effective_mode(dry_run)
        result = {
            "modo": mode,
            "estado": "ok",
            "enviados": 0,
            "omitidos": [],
            "fallidos": [],
            "acciones": [],
        }
        if mode == "off":
            result["estado"] = "apagado"
            return result
        if mode == "pilot" and not self.settings.gateway_enabled:
            result["estado"] = "gateway_no_configurado"
            return result
        allowlist = self._allowlist()
        if not allowlist:
            result["estado"] = "allowlist_vacia"
            return result

        if self.settings.approval_required and message_id is not None:
            draft = CommercialMessage.get_or_none(
                CommercialMessage.id == message_id
            )
            if (
                draft is not None
                and draft.direction == OUTBOUND
                and draft.status == CommercialMessage.STATUS_DRAFT
            ):
                result["omitidos"].append(
                    {
                        "mensaje_id": draft.id,
                        "conversacion_id": draft.conversation_id,
                        "motivo": "requiere_aprobacion",
                    }
                )

        for message in self._outbox_candidates(
            now=now, message_id=message_id, limit=limit
        ):
            conversation = message.conversation
            client = Client.get_or_none(Client.id == conversation.client_id)
            phone = _send_phone(client)
            allowed, reason = self.evaluate_send(
                conversation=conversation,
                phone=phone,
                now=now,
                allowlist=allowlist,
            )
            if allowed and (message.payload or {}).get("objetivo") == CommercialOpportunity.REASON_MONTHLY:
                from app.services.commercial_monthly import eligible

                today = argentina_now(now).date()
                if not (self.settings.monthly_enabled and client and eligible(client, today)
                        and message.payload.get("periodo") == today.strftime("%Y-%m")
                        and conversation.conversation_key == self.conversations.conversation_key(client.id)
                        and normalize_phone(phone) == message.payload.get("telefono")):
                    allowed, reason = False, "planificacion_no_vigente"
            if not allowed:
                result["omitidos"].append(
                    {
                        "mensaje_id": message.id,
                        "conversacion_id": conversation.id,
                        "motivo": reason,
                    }
                )
                if reason == "fuera_de_horario":
                    break
                continue
            if mode == "dry_run":
                result["acciones"].append(
                    {
                        "mensaje_id": message.id,
                        "conversacion_id": conversation.id,
                        "cliente": conversation.client_name,
                        "accion": "enviaria",
                    }
                )
                continue
            outcome = self._send_message(
                message=message,
                conversation=conversation,
                phone=phone,
                now=now,
            )
            result["acciones"].append(outcome)
            if outcome["resultado"] == "enviado":
                result["enviados"] += 1
            elif outcome["resultado"] in {"fallido", "reintento"}:
                result["fallidos"].append(outcome)
        if mode == "dry_run":
            result["estado"] = "simulacion"
        return result

    def _send_message(
        self,
        *,
        message: CommercialMessage,
        conversation: CommercialConversation,
        phone: str,
        now: datetime,
    ) -> dict:
        external_ref = message.external_ref or f"commercial:{message.dedupe_key}"
        message.status = CommercialMessage.STATUS_PENDING
        message.attempts = (message.attempts or 0) + 1
        message.external_ref = external_ref
        message.next_retry_at = None
        message.error = None
        message.save()
        try:
            data = self.gateway.send_text(
                phone=phone,
                message=message.body,
                external_ref=external_ref,
            )
        except WhatsAppApiError as exc:
            return self._register_failure(
                message=message, conversation=conversation, exc=exc, now=now
            )
        except Exception as exc:  # noqa: BLE001 - red inesperada
            wrapped = WhatsAppApiError(f"Error inesperado de red: {type(exc).__name__}")
            return self._register_failure(
                message=message, conversation=conversation, exc=wrapped, now=now
            )

        gateway_status = str(data.get("status") or "").lower()
        mapped = CommercialMessage.GATEWAY_STATUS_MAP.get(
            gateway_status, CommercialMessage.STATUS_QUEUED
        )
        gateway_id = data.get("messageId") or data.get("id")
        message.gateway_message_id = gateway_id
        message.status = mapped
        message.sent_at = now
        if mapped == CommercialMessage.STATUS_DELIVERED:
            message.delivered_at = now
        elif mapped == CommercialMessage.STATUS_READ:
            message.delivered_at = now
            message.read_at = now
        payload = dict(message.payload or {})
        payload["envio"] = {
            "gateway_message_id": gateway_id,
            "estado_gateway": gateway_status,
            "external_ref": external_ref,
        }
        message.payload = payload
        message.save()

        if payload.get("objetivo") == CommercialOpportunity.REASON_MONTHLY:
            CommercialOpportunity.update(status=CommercialOpportunity.STATUS_CONTACTED).where(
                (CommercialOpportunity.opportunity_key == message.dedupe_key)
                & (CommercialOpportunity.status == CommercialOpportunity.STATUS_NEW)
            ).execute()
        conversation.last_outbound_at = now
        if conversation.status == CommercialConversation.STATUS_DRAFT:
            conversation.status = CommercialConversation.STATUS_OPEN
        conversation.save()
        self._audit(
            "envío WhatsApp",
            conversation.conversation_key,
            new_value={
                "mensaje_id": message.id,
                "gateway_message_id": gateway_id,
                "estado": message.status,
                "intento": message.attempts,
            },
        )
        return {
            "resultado": "enviado",
            "mensaje_id": message.id,
            "conversacion_id": conversation.id,
            "gateway_message_id": gateway_id,
            "estado": message.status,
        }

    def _register_failure(
        self,
        *,
        message: CommercialMessage,
        conversation: CommercialConversation,
        exc: WhatsAppApiError,
        now: datetime,
    ) -> dict:
        status_code = getattr(exc, "status_code", None)
        retriable = (
            status_code is None or status_code == 429 or status_code >= 500
        )
        message.error = str(exc)
        message.next_retry_at = None
        if not retriable or message.attempts >= self.settings.max_send_attempts:
            message.status = CommercialMessage.STATUS_FAILED
            message.failed_at = now
            outcome = "fallido"
        else:
            message.status = CommercialMessage.STATUS_PENDING
            base = max(0, int(self.settings.retry_backoff_seconds))
            delay = min(
                base * (2 ** max(0, message.attempts - 1)),
                max(1, int(self.settings.max_retry_backoff_seconds)),
            )
            message.next_retry_at = now + timedelta(seconds=delay)
            outcome = "reintento"
        message.save()
        self._audit(
            "envío fallido",
            conversation.conversation_key,
            new_value={
                "mensaje_id": message.id,
                "intento": message.attempts,
                "resultado": outcome,
                "error": str(exc)[:300],
            },
        )
        return {
            "resultado": outcome,
            "mensaje_id": message.id,
            "conversacion_id": conversation.id,
            "intentos": message.attempts,
            "error": str(exc),
            "reintentar_en": _iso(message.next_retry_at),
        }

    # -- agenda de seguimientos -----------------------------------------

    def process_monthly(self, *, now=None, limit=None, dry_run=False):
        """Prepara consultas, nunca despacha directamente."""
        from app.services.commercial_monthly import plan_month

        return plan_month(self, argentina_now(now).date(), limit=limit, dry_run=dry_run)

    def process_agenda(
        self,
        *,
        now: datetime | None = None,
        limit: int | None = None,
        dry_run: bool = False,
    ) -> dict:
        """Redacta el recontacto de los seguimientos agendados que vencieron."""

        from app.services.commercial_agenda_service import CommercialAgendaService

        now = _utc_now(now)
        result = {
            "modo": "simulacion" if dry_run else "guardado",
            "estado": "ok",
            "vencidos": 0,
            "redactados": 0,
            "escalados": 0,
            "omitidos": [],
            "procesaria": [],
            "errores": [],
        }
        rows = CommercialAgendaService(self.settings).due_conversations(
            now=now, limit=limit
        )
        for conversation in rows:
            result["vencidos"] += 1
            if conversation.status != CommercialConversation.STATUS_OPEN:
                result["omitidos"].append(
                    {
                        "conversacion_id": conversation.id,
                        "motivo": f"conversacion_{conversation.status}",
                    }
                )
                continue
            if dry_run:
                result["procesaria"].append(
                    {
                        "conversacion_id": conversation.id,
                        "cliente_id": conversation.client_id,
                        "cliente_nombre": conversation.client_name,
                    }
                )
                continue
            try:
                followup = self.conversations.draft_scheduled_followup(
                    conversation_id=conversation.id,
                    save=True,
                    provider=self.ai_provider,
                    now=now,
                )
            except Exception as exc:  # noqa: BLE001 - no frena el resto
                logger.warning(
                    "commercial_agent_agenda_error conversacion=%s tipo=%s",
                    conversation.id,
                    type(exc).__name__,
                )
                result["errores"].append(
                    {
                        "conversacion_id": conversation.id,
                        "error": type(exc).__name__,
                    }
                )
                continue
            estado = followup.get("estado")
            if estado == "ok":
                result["redactados"] += 1
            elif estado == "omitida":
                result["omitidos"].append(
                    {
                        "conversacion_id": conversation.id,
                        "motivo": followup.get("motivo"),
                    }
                )
            elif estado in {"escalar", "invalida"}:
                result["escalados"] += 1
            elif estado == "proveedor_no_disponible":
                result["errores"].append(
                    {
                        "conversacion_id": conversation.id,
                        "error": "proveedor_no_disponible",
                        "problemas": followup.get("problemas", []),
                    }
                )
            else:
                result["omitidos"].append(
                    {
                        "conversacion_id": conversation.id,
                        "motivo": estado,
                    }
                )
        return result

    # -- estado de los envíos -------------------------------------------

    def refresh_statuses(self, *, limit: int = 50, now: datetime | None = None) -> dict:
        """Consulta el gateway por los envíos no terminales y actualiza su estado."""

        now = _utc_now(now)
        if not self.settings.gateway_enabled:
            return {"estado": "gateway_no_configurado"}
        rows = list(
            CommercialMessage.select()
            .where(
                (CommercialMessage.direction == OUTBOUND)
                & (CommercialMessage.gateway_message_id.is_null(False))
                & (
                    CommercialMessage.status.in_(
                        (
                            CommercialMessage.STATUS_QUEUED,
                            CommercialMessage.STATUS_ACCEPTED,
                        )
                    )
                )
            )
            .order_by(CommercialMessage.updated_at)
            .limit(max(1, int(limit)))
        )
        updated: list[dict] = []
        errors: list[dict] = []
        for message in rows:
            try:
                data = self.gateway.get_message(message.gateway_message_id)
            except WhatsAppApiError as exc:
                errors.append(
                    {"mensaje_id": message.id, "error": str(exc)}
                )
                continue
            gateway_status = str(data.get("status") or "").lower()
            mapped = CommercialMessage.GATEWAY_STATUS_MAP.get(gateway_status)
            if not mapped or mapped == message.status:
                continue
            message.status = mapped
            if mapped == CommercialMessage.STATUS_DELIVERED:
                message.delivered_at = message.delivered_at or now
            elif mapped == CommercialMessage.STATUS_READ:
                message.delivered_at = message.delivered_at or now
                message.read_at = message.read_at or now
            elif mapped == CommercialMessage.STATUS_FAILED:
                message.failed_at = now
                message.error = data.get("error") or "Falló en el gateway."
            message.save()
            updated.append(
                {
                    "mensaje_id": message.id,
                    "estado": message.status,
                    "estado_gateway": gateway_status,
                }
            )
        return {"estado": "ok", "actualizados": updated, "errores": errors}

    # -- polling entrante -------------------------------------------------

    def _client_phone_map(self) -> dict[str, Client]:
        mapping: dict[str, Client] = {}
        for client in (
            Client.select()
            .where(Client.active == True)  # noqa: E712 - Peewee
            .order_by(Client.id)
        ):
            for raw in (
                getattr(client, "whatsapp_phone", None),
                getattr(client, "phone", None),
            ):
                digits = normalize_phone(raw)
                if digits and digits not in mapping:
                    mapping[digits] = client
        return mapping

    def poll_inbound(
        self,
        *,
        now: datetime | None = None,
        limit: int | None = None,
        dry_run: bool = False,
        max_pages: int | None = None,
    ) -> dict:
        """Lee entrantes del gateway y redacta respuestas con el motor B1."""

        now = _utc_now(now)
        if not self.settings.gateway_enabled:
            return {"estado": "gateway_no_configurado"}
        instance = str(self.settings.instance_id)
        checkpoint = CommercialGatewayCheckpoint.get_or_none(
            CommercialGatewayCheckpoint.instance_id == instance
        )
        from_iso = (
            _format_gateway_dt(checkpoint.last_created_at)
            if checkpoint is not None and checkpoint.last_created_at is not None
            else None
        )
        fetched: list[dict] = []
        seen_ids: set[str] = set()
        pages = 0
        cursor = None
        page_limit = max(1, int(limit or self.settings.gateway_poll_limit))
        max_pages = max(1, int(max_pages or self.settings.gateway_poll_max_pages))
        try:
            while True:
                data, pagination = self.gateway.list_inbound(
                    from_iso=from_iso, cursor=cursor, limit=page_limit
                )
                pages += 1
                for item in data:
                    item_id = str(item.get("id") or item.get("providerMessageId") or "")
                    if item_id and item_id in seen_ids:
                        continue
                    if item_id:
                        seen_ids.add(item_id)
                    fetched.append(item)
                cursor = pagination.get("nextCursor")
                if not pagination.get("hasMore") or not cursor or pages >= max_pages:
                    break
        except WhatsAppApiError as exc:
            return {
                "estado": "error_gateway",
                "error": str(exc),
                "leidos": len(fetched),
            }

        floor = datetime.min.replace(tzinfo=timezone.utc)

        def _sort_key(item: dict):
            created = _parse_gateway_dt(item.get("createdAt"))
            return (created or floor, str(item.get("id") or ""))

        fetched.sort(key=_sort_key)

        result = {
            "modo": "simulacion" if dry_run else "guardado",
            "estado": "ok",
            "instancia": instance,
            "desde": from_iso,
            "paginas": pages,
            "leidos": len(fetched),
            "procesados": 0,
            "respuestas": 0,
            "escaladas": 0,
            "opt_out": 0,
            "duplicados": 0,
            "acuses_audio": 0,
            "procesaria": [],
            "omitidos": [],
            "errores": [],
            "checkpoint": None,
        }
        clients = self._client_phone_map()
        advance_to = (
            _as_utc(checkpoint.last_created_at) if checkpoint is not None else None
        )
        advance_id = checkpoint.last_message_id if checkpoint is not None else None
        previous_to, previous_id = advance_to, advance_id

        def _advance(item_id: str, created_at: datetime) -> None:
            nonlocal advance_to, advance_id
            if advance_to is None or created_at >= advance_to:
                advance_to = created_at
                advance_id = item_id

        for item in fetched:
            item_id = str(item.get("id") or item.get("providerMessageId") or "")
            created_at = _parse_gateway_dt(item.get("createdAt"))
            if not item_id or created_at is None:
                result["omitidos"].append({"id": item_id, "motivo": "sin_identidad"})
                continue
            if item.get("isGroup") or str(item.get("chatJid") or "").endswith("@g.us"):
                result["omitidos"].append({"id": item_id, "motivo": "grupo"})
                _advance(item_id, created_at)
                continue
            direction = item.get("direction")
            if direction not in (None, "inbound"):
                result["omitidos"].append({"id": item_id, "motivo": "no_entrante"})
                _advance(item_id, created_at)
                continue
            raw_text = item.get("message")
            text = raw_text.strip() if isinstance(raw_text, str) else ""
            media_type = str(item.get("mediaType") or "").strip().lower()
            raw_caption = item.get("caption")
            caption = raw_caption.strip() if isinstance(raw_caption, str) else ""
            inbound_meta: dict | None = None
            if not text and caption:
                # Imagen/documento con epígrafe: el caption es texto del cliente.
                text = caption
                inbound_meta = {
                    "tipo": "multimedia",
                    "media_type": media_type or None,
                    "origen_texto": "caption",
                }
            is_audio = not text and media_type == "audio"
            if not text and not is_audio:
                entry = {
                    "id": item_id,
                    "motivo": "multimedia_sin_texto" if media_type else "sin_texto",
                }
                if media_type:
                    entry["media_type"] = media_type
                result["omitidos"].append(entry)
                _advance(item_id, created_at)
                continue
            dedupe_key = f"gw:{item_id}"
            already = (
                CommercialMessage.select()
                .where(CommercialMessage.dedupe_key == dedupe_key)
                .first()
            )
            if already is not None:
                result["duplicados"] += 1
                _advance(item_id, created_at)
                continue
            sender_digits = normalize_phone(item.get("senderPhone"))
            if not sender_digits:
                result["omitidos"].append(
                    {"id": item_id, "motivo": "sin_telefono"}
                )
                _advance(item_id, created_at)
                continue
            client = clients.get(sender_digits)
            if client is None:
                result["omitidos"].append(
                    {"id": item_id, "motivo": "cliente_desconocido"}
                )
                _advance(item_id, created_at)
                continue
            key = (
                f"{self.settings.company_key}:"
                f"{self.settings.conversation_instance}:{client.id}"
            )
            conversation = (
                CommercialConversation.select()
                .where(CommercialConversation.conversation_key == key)
                .first()
            )
            if conversation is None:
                result["omitidos"].append(
                    {"id": item_id, "motivo": "sin_conversacion"}
                )
                _advance(item_id, created_at)
                continue
            if conversation.status in (
                *CommercialConversation.BLOCKED_STATUSES,
                CommercialConversation.STATUS_DRAFT,
            ):
                result["omitidos"].append(
                    {
                        "id": item_id,
                        "motivo": f"conversacion_{conversation.status}",
                    }
                )
                _advance(item_id, created_at)
                continue
            if dry_run:
                entry = {
                    "id": item_id,
                    "cliente_id": client.id,
                    "conversacion_id": conversation.id,
                }
                if is_audio:
                    entry["tipo"] = "audio"
                result["procesaria"].append(entry)
                continue
            try:
                if is_audio:
                    reply = self._handle_inbound_audio(
                        item=item,
                        item_id=item_id,
                        client=client,
                        conversation=conversation,
                        created_at=created_at,
                    )
                else:
                    reply = self.conversations.reply_to_inbound(
                        text=text,
                        client_id=client.id,
                        conversation_id=conversation.id,
                        save=True,
                        provider=self.ai_provider,
                        gateway_message_id=item_id,
                        now=created_at,
                        inbound_meta=inbound_meta,
                    )
            except Exception as exc:  # noqa: BLE001 - no avanzar sobre el fallo
                logger.warning(
                    "commercial_agent_poll_error mensaje=%s tipo=%s",
                    item_id,
                    type(exc).__name__,
                )
                result["errores"].append(
                    {"id": item_id, "error": type(exc).__name__}
                )
                break
            estado = reply.get("estado")
            if reply.get("transcripcion_error"):
                result["errores"].append(
                    {
                        "id": item_id,
                        "error": "transcripcion_fallida",
                        "detalle": reply["transcripcion_error"],
                    }
                )
            if estado == "omitida":
                result["omitidos"].append(
                    {"id": item_id, "motivo": reply.get("motivo")}
                )
            elif estado == "duplicado":
                result["duplicados"] += 1
            elif estado == "opt_out":
                result["procesados"] += 1
                result["opt_out"] += 1
            elif estado == "ok":
                result["procesados"] += 1
                result["respuestas"] += 1
            elif estado == "acuse_audio":
                result["procesados"] += 1
                result["acuses_audio"] += 1
            elif estado in {"escalar", "invalida"}:
                result["procesados"] += 1
                result["escaladas"] += 1
            elif estado == "proveedor_no_disponible":
                result["errores"].append(
                    {
                        "id": item_id,
                        "error": "proveedor_no_disponible",
                        "problemas": reply.get("problemas", []),
                    }
                )
            else:
                result["procesados"] += 1
            _advance(item_id, created_at)

        if not dry_run and advance_to is not None:
            changed = (
                checkpoint is None
                or advance_to != previous_to
                or advance_id != previous_id
            )
            if changed:
                row = checkpoint or CommercialGatewayCheckpoint(instance_id=instance)
                row.last_created_at = advance_to
                row.last_message_id = advance_id
                row.save()
                checkpoint = row
        if checkpoint is not None:
            result["checkpoint"] = {
                "desde": _iso(checkpoint.last_created_at),
                "mensaje_id": checkpoint.last_message_id,
            }
        result["checkpoint_actualizado"] = bool(
            not dry_run
            and checkpoint is not None
            and (advance_to != previous_to or advance_id != previous_id)
        )
        return result

    def _transcription_provider(self):
        if self.transcription_provider is not None:
            return self.transcription_provider
        return build_transcription_provider(self.settings)

    def _handle_inbound_audio(
        self,
        *,
        item: dict,
        item_id: str,
        client: Client,
        conversation: CommercialConversation,
        created_at: datetime,
    ) -> dict:
        """Procesa una nota de voz: transcribe y responde o deja acuse corto.

        Con proveedor de transcripción configurado descarga el audio del
        gateway y pasa el texto por el mismo contrato que un mensaje escrito.
        Si no hay proveedor, o la descarga/transcripción falla, responde el
        acuse corto sin IA (una vez por día) y deja el motivo en
        ``transcripcion_error`` para que el polling lo informe en ``errores``.
        """

        mime_type = item.get("mimeType")
        meta = {
            "tipo": "audio",
            "media_type": "audio",
            "mime_type": mime_type,
        }
        provider = self._transcription_provider()
        enabled = bool(getattr(provider, "enabled", False))
        transcript = ""
        transcription_error: str | None = None

        if enabled:
            audio: bytes = b""
            try:
                audio, content_type = self.gateway.download_media(item_id)
            except WhatsAppApiError as exc:
                transcription_error = f"descarga:{str(exc)[:120]}"
                logger.warning(
                    "commercial_agent_audio_download_error mensaje=%s tipo=%s",
                    item_id,
                    type(exc).__name__,
                )
            else:
                if not audio:
                    transcription_error = "audio_vacio"
                elif len(audio) > self.settings.transcribe_max_bytes:
                    transcription_error = "audio_grande"
                else:
                    try:
                        result = provider.transcribe(
                            audio,
                            mimetype=(
                                content_type
                                or mime_type
                                or "application/octet-stream"
                            ),
                            timeout=self.settings.transcribe_timeout_seconds,
                        )
                        transcript = (
                            getattr(result, "text", "") or ""
                        ).strip()
                        if not transcript:
                            transcription_error = "transcripcion_vacia"
                    except Exception as exc:  # noqa: BLE001 - el audio no se pierde
                        transcription_error = getattr(
                            exc, "code", type(exc).__name__
                        )
                        logger.warning(
                            "commercial_agent_audio_transcribe_error "
                            "mensaje=%s tipo=%s",
                            item_id,
                            type(exc).__name__,
                        )

        if transcript:
            meta["transcripcion"] = {
                "proveedor": getattr(provider, "name", ""),
                "modelo": getattr(provider, "model", ""),
                "caracteres": len(transcript),
            }
            reply = self.conversations.reply_to_inbound(
                text=transcript,
                client_id=client.id,
                conversation_id=conversation.id,
                save=True,
                provider=self.ai_provider,
                gateway_message_id=item_id,
                now=created_at,
                inbound_meta=meta,
            )
            if reply.get("estado") == "omitida" and reply.get("motivo") in {
                "mensaje_vacio",
                "mensaje_largo",
            }:
                # La transcripción no cumple el contrato de texto: va acuse.
                meta["transcripcion"] = {
                    "proveedor": getattr(provider, "name", ""),
                    "modelo": getattr(provider, "model", ""),
                    "estado": "rechazada",
                    "motivo": reply.get("motivo"),
                }
                ack = self.conversations.acknowledge_audio_inbound(
                    client_id=client.id,
                    conversation_id=conversation.id,
                    save=True,
                    gateway_message_id=item_id,
                    now=created_at,
                    inbound_meta=meta,
                    reason=f"transcripcion_rechazada:{reply.get('motivo')}",
                )
                ack["transcripcion_error"] = "transcripcion_rechazada"
                return ack
            return reply

        meta["transcripcion"] = {
            "estado": "deshabilitada" if not enabled else "error",
            "error": transcription_error,
        }
        ack = self.conversations.acknowledge_audio_inbound(
            client_id=client.id,
            conversation_id=conversation.id,
            save=True,
            gateway_message_id=item_id,
            now=created_at,
            inbound_meta=meta,
            reason=(
                "transcripcion_deshabilitada"
                if not enabled
                else f"transcripcion_fallida:{transcription_error}"
            ),
        )
        if transcription_error:
            ack["transcripcion_error"] = transcription_error
        return ack

    # -- pausa humana -----------------------------------------------------

    def pause_conversation(
        self,
        *,
        conversation_id: int,
        by: str = "humano",
        note: str | None = None,
        now: datetime | None = None,
    ) -> dict:
        now = _utc_now(now)
        conversation = CommercialConversation.get_or_none(
            CommercialConversation.id == conversation_id
        )
        if conversation is None:
            raise ValueError(f"Conversación inexistente: {conversation_id}")
        if conversation.status == CommercialConversation.STATUS_OPT_OUT:
            return {
                "estado": "omitida",
                "motivo": "opt_out",
                "conversacion_id": conversation.id,
            }
        conversation.status = CommercialConversation.STATUS_PAUSED_HUMAN
        conversation.human_taker = by or "humano"
        conversation.human_taken_at = now
        conversation.save()
        self._audit(
            "pausa humana",
            conversation.conversation_key,
            new_value={"por": by, "nota": note},
        )
        return {
            "estado": "pausada_humano",
            "conversacion_id": conversation.id,
            "responsable": conversation.human_taker,
        }

    def resume_conversation(
        self,
        *,
        conversation_id: int,
        by: str = "humano",
        now: datetime | None = None,
    ) -> dict:
        now = _utc_now(now)
        conversation = CommercialConversation.get_or_none(
            CommercialConversation.id == conversation_id
        )
        if conversation is None:
            raise ValueError(f"Conversación inexistente: {conversation_id}")
        if conversation.status not in (
            CommercialConversation.STATUS_PAUSED_HUMAN,
            CommercialConversation.STATUS_ESCALATED,
        ):
            return {
                "estado": "omitida",
                "motivo": f"conversacion_{conversation.status}",
                "conversacion_id": conversation.id,
            }
        previous = conversation.status
        conversation.status = CommercialConversation.STATUS_OPEN
        conversation.human_taker = by or "humano"
        conversation.human_taken_at = now
        if previous == CommercialConversation.STATUS_ESCALATED:
            conversation.escalation_reason = None
        conversation.save()
        self._audit(
            "reanudar conversación",
            conversation.conversation_key,
            new_value={"estado_anterior": previous, "por": by},
        )
        return {
            "estado": "abierta",
            "estado_anterior": previous,
            "conversacion_id": conversation.id,
        }

    def list_escalations(self, *, limit: int = 50) -> list[dict]:
        rows = (
            CommercialConversation.select()
            .where(
                CommercialConversation.status
                == CommercialConversation.STATUS_ESCALATED
            )
            .order_by(CommercialConversation.id.desc())
            .limit(max(1, int(limit)))
        )
        return [
            {
                "conversacion_id": row.id,
                "cliente_id": row.client_id,
                "cliente": row.client_name,
                "motivo": row.escalation_reason,
                "oportunidad_id": row.opportunity_id,
                "actualizada": _iso(row.updated_at),
            }
            for row in rows
        ]

    # -- métricas ---------------------------------------------------------

    def metrics(self, *, days: int = 30, now: datetime | None = None) -> dict:
        now = _utc_now(now)
        days = max(1, int(days))
        since = now - timedelta(days=days)
        conversations = {
            status: CommercialConversation.select()
            .where(CommercialConversation.status == status)
            .count()
            for status in CommercialConversation.STATUSES
        }
        outbound_by_status = {
            status: CommercialMessage.select()
            .where(
                (CommercialMessage.direction == OUTBOUND)
                & (CommercialMessage.status == status)
                & (CommercialMessage.created_at >= since)
            )
            .count()
            for status in CommercialMessage.OUTBOUND_STATUSES
        }
        inbound_period = (
            CommercialMessage.select()
            .where(
                (CommercialMessage.direction == CommercialMessage.DIRECTION_INBOUND)
                & (CommercialMessage.created_at >= since)
            )
            .count()
        )
        signals_by_kind: dict[str, int] = {}
        for signal in CommercialSignal.select().where(
            CommercialSignal.created_at >= since
        ):
            signals_by_kind[signal.kind] = signals_by_kind.get(signal.kind, 0) + 1
        return {
            "desde": _iso(since),
            "hasta": _iso(now),
            "dias": days,
            "conversaciones": {
                "por_estado": conversations,
                "total": sum(conversations.values()),
                "opt_out": conversations.get(CommercialConversation.STATUS_OPT_OUT, 0),
                "escaladas": conversations.get(
                    CommercialConversation.STATUS_ESCALATED, 0
                ),
            },
            "mensajes": {
                "entrantes_periodo": inbound_period,
                "salientes_por_estado_periodo": outbound_by_status,
                "enviados_hoy": self._count_sent(now),
            },
            "senales": signals_by_kind,
            "escalamientos": signals_by_kind.get(
                CommercialSignal.KIND_ESCALATION, 0
            ),
        }
