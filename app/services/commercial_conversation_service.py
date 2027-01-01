"""Conversaciones comerciales del agente (#1125, etapa 2, tramo B1).

Caso de uso sin red saliente: arma el primer contacto a partir de una
oportunidad y responde textos entrantes con contexto verificado y contrato
estricto. Los mensajes salientes quedan como ``borrador``: el envío real por
WhatsApp y el polling entran en el tramo B2.

- ``simulate=True`` (por defecto en la CLI) no escribe nada en la base.
- Guardar es idempotente: no duplica conversaciones, mensajes ni señales.
- Un opt-out del cliente se detecta sin llamar a la IA y frena la conversación.
- Si la IA no cumple el contrato, o la conversación ya está bloqueada por un
  humano o por una derivación, no se responde automáticamente.
"""

from __future__ import annotations

import logging
import re
import unicodedata
from datetime import datetime, timedelta, timezone

from app.models.commercial_agent import (
    CommercialConversation,
    CommercialMessage,
    CommercialOpportunity,
    CommercialSignal,
)
from app.models.masters import Client
from app.services import ai_usage_service
from app.services.ai_provider import AIProviderError, AIRequest, complete_logged
from app.services.audit_service import AuditService
from app.services.commercial_agent_context import (
    CommercialAgentSettings,
    CommercialContextService,
    agenda_contact_moment,
    argentina_now,
    argentina_today,
    build_ai_provider,
)
from app.services.commercial_agent_contract import (
    PROMPT_VERSION,
    AgentReply,
    build_agent_messages,
    parse_agent_reply,
)

logger = logging.getLogger("femag.commercial_agent")

AUDIT_MODULE = "Agente comercial"
DEFAULT_ACTOR = "agente_comercial"
AI_FEATURE = "comercial_whatsapp"
AI_WORKSTATION = "agente-comercial"
MAX_INBOUND_CHARS = 4000
#: Cuerpo guardado para un entrante de audio que no se pudo transcribir. Deja
#: constancia en el historial sin inventar contenido.
AUDIO_UNTRANSCRIBED_BODY = "[nota de voz sin transcribir]"
#: Acuse corto (sin IA) cuando el audio no se puede transcribir.
AUDIO_ACK_TEXT = (
    "Por ahora no puedo escuchar notas de voz. ¿Me escribís el mensaje?"
)
ACUSE_AUDIO_OBJETIVO = "acuse_audio"

_OPT_OUT_PATTERNS = (
    re.compile(
        r"\bno (me )?(escribas|escriba|escriban|mandes|mande|manden|"
        r"envies|envie|envien)\b"
    ),
    re.compile(
        r"\b(no quiero|no deseo) (recibir )?(mas )?"
        r"(mensajes|whatsapp|comunicaciones)\b"
    ),
    re.compile(
        r"\b(dej[ae]n? de escribirme|deja de mandarme|dejen de mandarme|"
        r"no me molesten|no me contacten|no contactar|no molestar)\b"
    ),
    re.compile(
        r"\b(dar(me|le|les)? de baja|darme de baja|deme de baja|denme de baja|"
        r"quiero (la |el )?baja|baja del servicio|baja de (los )?mensajes)\b"
    ),
)
_OPT_OUT_WORDS = frozenset({"stop", "baja", "salir", "unsubscribe"})


def _normalize(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value or "")
    without_accents = "".join(
        char for char in decomposed if not unicodedata.combining(char)
    )
    return " ".join(without_accents.casefold().split())


def detect_opt_out(text: str) -> bool:
    """Detecta un pedido de no recibir más mensajes, sin ambigüedad."""

    normalized = _normalize(text)
    if not normalized:
        return False
    if normalized.strip(" .!¡?¿") in _OPT_OUT_WORDS:
        return True
    return any(pattern.search(normalized) for pattern in _OPT_OUT_PATTERNS)


def _iso(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def _serialize_signal(signal: CommercialSignal) -> dict:
    return {
        "id": signal.id,
        "tipo": signal.kind,
        "producto_id": signal.product_id,
        "producto": signal.product_name,
        "detalle": signal.detail,
        "origen": signal.source,
    }


def _serialize_ai_signal(signal) -> dict:
    return {
        "tipo": signal.kind,
        "producto_id": signal.product_id,
        "producto": signal.product_name,
        "detalle": signal.detail,
        "producto_en_contexto": signal.producto_en_contexto,
        "fecha": (
            signal.followup_date.isoformat()
            if getattr(signal, "followup_date", None) is not None
            else None
        ),
        "hora": (
            signal.followup_time.strftime("%H:%M")
            if getattr(signal, "followup_time", None) is not None
            else None
        ),
    }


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


class CommercialConversationService:
    """Caso de uso de conversaciones (etapa 2, sin envío)."""

    def __init__(
        self,
        settings: CommercialAgentSettings | None = None,
        context_service: CommercialContextService | None = None,
    ):
        self.settings = settings or CommercialAgentSettings.from_db()
        self.context = context_service or CommercialContextService(self.settings)

    # -- identidad -----------------------------------------------------

    def conversation_key(self, client_id: int) -> str:
        return (
            f"{self.settings.company_key}:"
            f"{self.settings.conversation_instance}:{client_id}"
        )

    # -- IA -------------------------------------------------------------

    def _complete(self, provider, *, messages: list[dict], client_text: str,
                  facts: dict, history_texts=(), usage_callback=None) -> dict:
        """Llama a la IA, valida el contrato y devuelve un resultado común."""

        if getattr(provider, "enabled", True) is False:
            return {
                "estado": "proveedor_no_disponible",
                "problemas": ["proveedor_deshabilitado"],
            }

        request = AIRequest(messages=messages, json_marker='"schema_version"')
        record_usage = usage_callback or self._record_usage
        recorded: list = []

        def _on_record(record) -> None:
            recorded.append(record)

        try:
            response = complete_logged(
                provider,
                request,
                timeout=self.settings.ai_timeout_seconds,
                feature=AI_FEATURE,
                on_record=_on_record,
            )
        except AIProviderError as exc:
            record_usage(recorded)
            logger.info("commercial_agent_ai_error codigo=%s", exc.code)
            problem = exc.code
            status = getattr(exc.__cause__, "code", None)
            if getattr(provider, "name", "") == "opencode" and isinstance(status, int):
                problem = f"opencode_http_{status}"
            return {"estado": "proveedor_no_disponible", "problemas": [problem]}
        except Exception as exc:  # noqa: BLE001 - nunca tapa el flujo
            record_usage(recorded)
            logger.warning(
                "commercial_agent_ai_error tipo=%s", type(exc).__name__
            )
            return {"estado": "proveedor_no_disponible", "problemas": ["error"]}

        record_usage(recorded)
        reply = parse_agent_reply(
            response.text,
            facts=facts,
            allowed_products=facts.get("productos", []),
            client_text=client_text,
            history_texts=history_texts,
        )
        return {
            "estado": reply.status,
            "reply": reply,
            "proveedor": getattr(provider, "name", ""),
            "modelo": getattr(provider, "model", ""),
        }

    @staticmethod
    def _record_usage(records: list) -> None:
        for record in records:
            try:
                ai_usage_service.record_usage(
                    record,
                    user_id=None,
                    workstation=AI_WORKSTATION,
                    prompt_version=PROMPT_VERSION,
                    result=record.result,
                )
            except Exception as exc:  # noqa: BLE001 - nunca rompe el flujo
                logger.warning(
                    "commercial_agent_usage_error tipo=%s", type(exc).__name__
                )

    # -- persistencia ---------------------------------------------------

    def _next_seq(self, conversation: CommercialConversation) -> int:
        query = (
            CommercialMessage.select(CommercialMessage.seq)
            .where(CommercialMessage.conversation == conversation)
            .order_by(CommercialMessage.seq.desc())
            .first()
        )
        return (query.seq if query is not None else 0) + 1

    def _recent_history(self, conversation: CommercialConversation) -> list[dict]:
        limit = self.settings.max_history_messages
        if limit <= 0:
            return []
        rows = list(
            CommercialMessage.select()
            .where(CommercialMessage.conversation == conversation)
            .order_by(CommercialMessage.seq.desc())
            .limit(limit)
        )
        rows.reverse()
        return [
            {
                "rol": row.role,
                "direccion": row.direction,
                "texto": row.body,
            }
            for row in rows
        ]

    def _persist_signals(
        self,
        *,
        conversation: CommercialConversation,
        client_id: int,
        opportunity_id: int | None,
        reply: AgentReply,
        message: CommercialMessage | None,
    ) -> list[CommercialSignal]:
        saved: list[CommercialSignal] = []
        scheduled_date = None
        scheduled_time = None
        for signal in reply.signals:
            detail = {"detalle": signal.detail}
            followup_date = getattr(signal, "followup_date", None)
            followup_time = getattr(signal, "followup_time", None)
            if (
                signal.kind == CommercialSignal.KIND_FOLLOWUP_AGREEMENT
                and followup_date is not None
            ):
                detail["fecha_seguimiento"] = followup_date.isoformat()
                if followup_time is not None:
                    detail["hora_seguimiento"] = followup_time.strftime("%H:%M")
                scheduled_date = followup_date
                scheduled_time = followup_time
            row = CommercialSignal.create(
                conversation=conversation,
                client_id=client_id,
                opportunity_id=opportunity_id,
                kind=signal.kind,
                product_id=signal.product_id,
                product_name=signal.product_name,
                detail=detail,
                source=CommercialSignal.SOURCE_AGENT,
                message=message,
            )
            saved.append(row)
        if scheduled_date is not None:
            self._schedule_followup(
                conversation=conversation,
                opportunity_id=opportunity_id,
                followup_date=scheduled_date,
                followup_time=scheduled_time,
            )
        return saved

    def _schedule_followup(
        self,
        *,
        conversation: CommercialConversation,
        opportunity_id: int | None,
        followup_date,
        followup_time=None,
    ) -> None:
        """Anota en la agenda la fecha y hora acordadas con el cliente."""

        hour = (
            followup_time.strftime("%H:%M")
            if followup_time is not None
            else self.settings.agenda_hour
        )
        moment = agenda_contact_moment(followup_date, hour)
        conversation.next_contact_at = moment
        conversation.save()
        effective_opportunity_id = opportunity_id or conversation.opportunity_id
        opportunity = (
            CommercialOpportunity.get_or_none(
                CommercialOpportunity.id == effective_opportunity_id
            )
            if effective_opportunity_id
            else None
        )
        if opportunity is not None:
            opportunity.next_contact_date = followup_date
            opportunity.save()
        self._audit(
            "agendar seguimiento",
            conversation.conversation_key,
            new_value={
                "fecha": followup_date.isoformat(),
                "hora": hour,
                "contacto_en": moment.isoformat(),
                "oportunidad_id": effective_opportunity_id,
            },
        )

    def _persist_escalation(
        self,
        *,
        conversation: CommercialConversation,
        client_id: int,
        opportunity_id: int | None,
        reason: str | None,
        detail: str | None,
        issues: tuple[str, ...],
        message: CommercialMessage | None,
    ) -> CommercialSignal:
        return CommercialSignal.create(
            conversation=conversation,
            client_id=client_id,
            opportunity_id=opportunity_id,
            kind=CommercialSignal.KIND_ESCALATION,
            detail={
                "motivo": reason,
                "detalle": detail,
                "problemas": list(issues),
            },
            source=CommercialSignal.SOURCE_AGENT,
            message=message,
        )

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
        except Exception as exc:  # noqa: BLE001 - auditar no rompe el caso de uso
            logger.warning("commercial_agent_audit_error tipo=%s", type(exc).__name__)

    # -- primer contacto ------------------------------------------------

    def draft_first_contact(
        self,
        *,
        opportunity_id: int,
        save: bool = False,
        provider=None,
        as_of=None,
    ) -> dict:
        """Redacta el primer mensaje de una oportunidad (sin enviarlo)."""

        opportunity = CommercialOpportunity.get_or_none(
            CommercialOpportunity.id == opportunity_id
        )
        if opportunity is None:
            raise ValueError(f"Oportunidad inexistente: {opportunity_id}")
        client = Client.get_or_none(Client.id == opportunity.client_id)
        if client is None:
            raise ValueError("La oportunidad apunta a un cliente inexistente.")
        if not client.active:
            return {"estado": "omitida", "motivo": "cliente_inactivo"}

        key = self.conversation_key(client.id)
        existing = CommercialConversation.select().where(
            CommercialConversation.conversation_key == key
        ).first()
        if existing is not None:
            if existing.status in CommercialConversation.BLOCKED_STATUSES:
                return {
                    "estado": "omitida",
                    "motivo": f"conversacion_{existing.status}",
                    "conversacion_id": existing.id,
                }
            if existing.status == CommercialConversation.STATUS_DRAFT:
                draft = (
                    CommercialMessage.select()
                    .where(
                        (CommercialMessage.conversation == existing)
                        & (CommercialMessage.direction == CommercialMessage.DIRECTION_OUTBOUND)
                    )
                    .order_by(CommercialMessage.seq.asc())
                    .first()
                )
                if draft is not None:
                    if not save:
                        return {
                            "estado": "omitida",
                            "motivo": "borrador_existente",
                            "conversacion_id": existing.id,
                            "mensaje_id": draft.id,
                        }
                    return self._draft_payload(
                        existing, draft, "guardado", modo="guardado"
                    )
            # Una conversación ya abierta no recibe otro primer contacto.
            return {
                "estado": "omitida",
                "motivo": f"conversacion_{existing.status}",
                "conversacion_id": existing.id,
            }


        as_of = as_of or argentina_today()
        facts = self.context.build(
            client_id=client.id,
            opportunity_id=opportunity.id,
            as_of=as_of,
        )
        history: list[dict] = []
        if existing is not None:
            history = self._recent_history(existing)
        messages = build_agent_messages(
            objective="primer_contacto",
            facts=facts,
            history=history,
            client_message=None,
            prompt_version=PROMPT_VERSION,
        )
        ai = self._complete(
            provider or build_ai_provider(self.settings),
            messages=messages,
            client_text="",
            facts=facts,
            history_texts=[item["texto"] for item in history],
        )
        if ai["estado"] == "proveedor_no_disponible":
            return {
                "estado": "proveedor_no_disponible",
                "problemas": ai["problemas"],
                "cliente_id": client.id,
                "oportunidad_id": opportunity.id,
            }
        reply: AgentReply = ai["reply"]
        payload = self._reply_payload(
            reply,
            estado=ai["estado"],
            provider=ai,
            objetivo="primer_contacto",
            cliente=client,
            oportunidad=opportunity,
            modo="guardado" if save else "simulacion",
        )
        if not save:
            return payload

        if reply.status == "ok":
            with _atomic():
                conversation = self._create_conversation(
                    client=client, opportunity=opportunity, status=CommercialConversation.STATUS_DRAFT
                )
                message = CommercialMessage.create(
                    conversation=conversation,
                    direction=CommercialMessage.DIRECTION_OUTBOUND,
                    role=CommercialMessage.ROLE_ASSISTANT,
                    body=reply.message,
                    seq=1,
                    status=CommercialMessage.STATUS_DRAFT,
                    dedupe_key=f"out:{conversation.conversation_key}:1",
                    payload={
                        "objetivo": "primer_contacto",
                        "accion": reply.action,
                        "hechos_usados": list(reply.facts_used),
                        "problemas": list(reply.issues),
                        "proveedor": ai.get("proveedor"),
                        "modelo": ai.get("modelo"),
                    },
                )
                signals = self._persist_signals(
                    conversation=conversation,
                    client_id=client.id,
                    opportunity_id=opportunity.id,
                    reply=reply,
                    message=message,
                )
                self._audit(
                    "borrador primer contacto",
                    conversation.conversation_key,
                    new_value={"mensaje_id": message.id, "oportunidad_id": opportunity.id},
                )
            payload["conversacion_id"] = conversation.id
            payload["mensaje_id"] = message.id
            payload["senales_guardadas"] = [_serialize_signal(s) for s in signals]
            return payload

        # Escalamiento o respuesta inválida: no se manda nada al cliente.
        with _atomic():
            conversation = self._create_conversation(
                client=client,
                opportunity=opportunity,
                status=CommercialConversation.STATUS_ESCALATED,
                escalation_reason=reply.escalation_reason,
            )
            escalation = self._persist_escalation(
                conversation=conversation,
                client_id=client.id,
                opportunity_id=opportunity.id,
                reason=reply.escalation_reason,
                detail=reply.escalation_detail,
                issues=reply.issues,
                message=None,
            )
            self._audit(
                "escalar primer contacto",
                conversation.conversation_key,
                new_value={
                    "motivo": reply.escalation_reason,
                    "problemas": list(reply.issues),
                },
            )
        payload["conversacion_id"] = conversation.id
        payload["escalamiento_id"] = escalation.id
        payload["senales_guardadas"] = []
        return payload

    def _create_conversation(
        self,
        *,
        client: Client,
        opportunity: CommercialOpportunity | None,
        status: str,
        escalation_reason: str | None = None,
    ) -> CommercialConversation:
        return CommercialConversation.create(
            conversation_key=self.conversation_key(client.id),
            company_key=self.settings.company_key,
            instance_id=self.settings.instance_id,
            client_id=client.id,
            client_name=client.name,
            client_phone=client.whatsapp_phone,
            opportunity_id=opportunity.id if opportunity is not None else None,
            product_id=opportunity.product_id if opportunity is not None else None,
            status=status,
            responsible=(
                opportunity.salesperson_name
                if opportunity is not None and opportunity.salesperson_name
                else (
                    client.salesperson.name
                    if client.salesperson_id and client.salesperson is not None
                    else None
                )
            ),
            escalation_reason=escalation_reason,
        )

    def _reply_payload(
        self,
        reply: AgentReply,
        *,
        estado: str,
        provider: dict,
        objetivo: str,
        cliente: Client | None,
        oportunidad: CommercialOpportunity | None,
        modo: str,
        conversation: CommercialConversation | None = None,
    ) -> dict:
        return {
            "modo": modo,
            "objetivo": objetivo,
            "estado": estado,
            "accion": reply.action,
            "mensaje": reply.message,
            "motivo_escalamiento": reply.escalation_reason,
            "detalle_escalamiento": reply.escalation_detail,
            "senales": [_serialize_ai_signal(s) for s in reply.signals],
            "hechos_usados": list(reply.facts_used),
            "problemas": list(reply.issues),
            "proveedor": provider.get("proveedor"),
            "modelo": provider.get("modelo"),
            "cliente_id": cliente.id if cliente is not None else None,
            "cliente_nombre": cliente.name if cliente is not None else None,
            "oportunidad_id": oportunidad.id if oportunidad is not None else None,
            "conversacion_id": conversation.id if conversation is not None else None,
        }

    def _draft_payload(self, conversation, message, estado: str, *, modo: str) -> dict:
        payload = message.payload or {}
        return {
            "modo": modo,
            "objetivo": payload.get("objetivo", "primer_contacto"),
            "estado": "omitida",
            "motivo": "borrador_existente",
            "accion": payload.get("accion", "responder"),
            "mensaje": message.body,
            "motivo_escalamiento": conversation.escalation_reason,
            "detalle_escalamiento": None,
            "senales": [],
            "hechos_usados": payload.get("hechos_usados", []),
            "problemas": payload.get("problemas", []),
            "proveedor": payload.get("proveedor"),
            "modelo": payload.get("modelo"),
            "cliente_id": conversation.client_id,
            "cliente_nombre": conversation.client_name,
            "oportunidad_id": conversation.opportunity_id,
            "conversacion_id": conversation.id,
            "mensaje_id": message.id,
        }

    # -- recontacto de un seguimiento agendado --------------------------

    def draft_scheduled_followup(
        self,
        *,
        conversation_id: int,
        save: bool = True,
        provider=None,
        now: datetime | None = None,
    ) -> dict:
        """Redacta el recontacto de un seguimiento agendado que venció."""

        conversation = CommercialConversation.get_or_none(
            CommercialConversation.id == conversation_id
        )
        if conversation is None:
            raise ValueError(f"Conversación inexistente: {conversation_id}")
        base = {
            "modo": "guardado" if save else "simulacion",
            "objetivo": "seguimiento_agendado",
            "cliente_id": conversation.client_id,
            "cliente_nombre": conversation.client_name,
            "oportunidad_id": conversation.opportunity_id,
            "conversacion_id": conversation.id,
        }
        if conversation.status != CommercialConversation.STATUS_OPEN:
            return {
                **base,
                "estado": "omitida",
                "motivo": f"conversacion_{conversation.status}",
            }
        client = Client.get_or_none(Client.id == conversation.client_id)
        if client is None:
            return {**base, "estado": "omitida", "motivo": "cliente_inexistente"}
        if not client.active:
            return {**base, "estado": "omitida", "motivo": "cliente_inactivo"}
        pending = (
            CommercialMessage.select()
            .where(
                (CommercialMessage.conversation == conversation)
                & (
                    CommercialMessage.direction
                    == CommercialMessage.DIRECTION_OUTBOUND
                )
                & (
                    CommercialMessage.status.in_(
                        (
                            CommercialMessage.STATUS_DRAFT,
                            CommercialMessage.STATUS_PENDING,
                        )
                    )
                )
            )
            .order_by(CommercialMessage.seq.desc())
            .first()
        )
        if pending is not None:
            if save:
                conversation.next_contact_at = None
                conversation.save()
            return {
                **base,
                "estado": "omitida",
                "motivo": "borrador_existente",
                "mensaje_id": pending.id,
            }

        scheduled_at = _as_utc(conversation.next_contact_at)
        as_of = argentina_today(now)
        try:
            facts = self.context.build(
                client_id=client.id,
                opportunity_id=conversation.opportunity_id,
                product_id=conversation.product_id,
                as_of=as_of,
            )
        except ValueError:
            facts = self.context.build(client_id=client.id, as_of=as_of)
        if scheduled_at is not None:
            local = argentina_now(scheduled_at)
            facts["seguimiento_agendado"] = {
                "fecha": local.date().isoformat(),
                "hora": local.strftime("%H:%M"),
            }
        history = self._recent_history(conversation)
        messages = build_agent_messages(
            objective="seguimiento_agendado",
            facts=facts,
            history=history,
            client_message=None,
            prompt_version=PROMPT_VERSION,
        )
        ai = self._complete(
            provider or build_ai_provider(self.settings),
            messages=messages,
            client_text="",
            facts=facts,
            history_texts=[item["texto"] for item in history],
        )
        if ai["estado"] == "proveedor_no_disponible":
            return {
                **base,
                "estado": "proveedor_no_disponible",
                "problemas": ai["problemas"],
                "accion": None,
                "mensaje": "",
            }
        reply: AgentReply = ai["reply"]
        result = {
            **base,
            "estado": ai["estado"],
            "accion": reply.action,
            "mensaje": reply.message,
            "motivo_escalamiento": reply.escalation_reason,
            "detalle_escalamiento": reply.escalation_detail,
            "senales": [_serialize_ai_signal(s) for s in reply.signals],
            "hechos_usados": list(reply.facts_used),
            "problemas": list(reply.issues),
            "proveedor": ai.get("proveedor"),
            "modelo": ai.get("modelo"),
        }
        if not save:
            return result
        with _atomic():
            if reply.status == "ok":
                seq = self._next_seq(conversation)
                outbound = CommercialMessage.create(
                    conversation=conversation,
                    direction=CommercialMessage.DIRECTION_OUTBOUND,
                    role=CommercialMessage.ROLE_ASSISTANT,
                    body=reply.message,
                    seq=seq,
                    status=CommercialMessage.STATUS_DRAFT,
                    dedupe_key=f"out:{conversation.conversation_key}:{seq}",
                    payload={
                        "objetivo": "seguimiento_agendado",
                        "accion": reply.action,
                        "hechos_usados": list(reply.facts_used),
                        "problemas": list(reply.issues),
                        "proveedor": ai.get("proveedor"),
                        "modelo": ai.get("modelo"),
                    },
                )
                conversation.next_contact_at = None
                signals = self._persist_signals(
                    conversation=conversation,
                    client_id=client.id,
                    opportunity_id=conversation.opportunity_id,
                    reply=reply,
                    message=outbound,
                )
                conversation.save()
                self._audit(
                    "seguimiento agendado",
                    conversation.conversation_key,
                    new_value={
                        "mensaje_id": outbound.id,
                        "fecha_acordada": (
                            facts.get("seguimiento_agendado", {}).get("fecha")
                        ),
                    },
                )
                result["respuesta_id"] = outbound.id
                result["senales_guardadas"] = [
                    _serialize_signal(s) for s in signals
                ]
            else:
                conversation.status = CommercialConversation.STATUS_ESCALATED
                conversation.escalation_reason = reply.escalation_reason
                conversation.next_contact_at = None
                conversation.save()
                escalation = self._persist_escalation(
                    conversation=conversation,
                    client_id=client.id,
                    opportunity_id=conversation.opportunity_id,
                    reason=reply.escalation_reason,
                    detail=reply.escalation_detail,
                    issues=reply.issues,
                    message=None,
                )
                self._audit(
                    "escalar seguimiento agendado",
                    conversation.conversation_key,
                    new_value={
                        "motivo": reply.escalation_reason,
                        "problemas": list(reply.issues),
                    },
                )
                result["escalamiento_id"] = escalation.id
                result["senales_guardadas"] = []
        return result

    # -- respuesta a un entrante ----------------------------------------

    def reply_to_inbound(
        self,
        *,
        text: str,
        client_id: int | None = None,
        conversation_id: int | None = None,
        opportunity_id: int | None = None,
        save: bool = False,
        provider=None,
        gateway_message_id: str | None = None,
        now: datetime | None = None,
        inbound_meta: dict | None = None,
    ) -> dict:
        """Procesa un mensaje entrante del cliente y redacta la respuesta.

        ``inbound_meta`` se guarda en el ``payload`` del entrante (por ejemplo
        el ``mediaType`` y la transcripción de una nota de voz); no se le pasa
        a la IA como hechos, sólo explica el origen del texto.
        """

        if not isinstance(text, str) or not text.strip():
            return {"estado": "omitida", "motivo": "mensaje_vacio"}
        text = text.strip()
        if len(text) > MAX_INBOUND_CHARS:
            return {"estado": "omitida", "motivo": "mensaje_largo"}

        conversation = None
        if conversation_id is not None:
            conversation = CommercialConversation.get_or_none(
                CommercialConversation.id == conversation_id
            )
            if conversation is None:
                raise ValueError(f"Conversación inexistente: {conversation_id}")
            if client_id is not None and conversation.client_id != client_id:
                raise ValueError("La conversación no pertenece al cliente indicado.")
            client_id = conversation.client_id
        if client_id is None:
            raise ValueError("Falta client_id o conversation_id.")

        client = Client.get_or_none(Client.id == client_id)
        if client is None:
            raise ValueError(f"Cliente inexistente: {client_id}")
        if not client.active:
            return {"estado": "omitida", "motivo": "cliente_inactivo"}

        if conversation is None:
            conversation = (
                CommercialConversation.select()
                .where(CommercialConversation.client_id == client.id)
                .order_by(CommercialConversation.id.desc())
                .first()
            )

        if conversation is not None and conversation.status in CommercialConversation.BLOCKED_STATUSES:
            return {
                "estado": "omitida",
                "motivo": f"conversacion_{conversation.status}",
                "conversacion_id": conversation.id,
            }
        if conversation is not None and conversation.status == CommercialConversation.STATUS_DRAFT:
            if save:
                return {
                    "estado": "omitida",
                    "motivo": "conversacion_borrador",
                    "conversacion_id": conversation.id,
                }

        if save and conversation is None:
            return {"estado": "omitida", "motivo": "sin_conversacion"}

        if conversation is not None and gateway_message_id:
            dedupe = f"gw:{gateway_message_id}"
            if (
                CommercialMessage.select()
                .where(CommercialMessage.dedupe_key == dedupe)
                .first()
                is not None
            ):
                return {
                    "estado": "duplicado",
                    "motivo": "mensaje_ya_procesado",
                    "conversacion_id": conversation.id,
                }

        # Opt-out: no se consulta a la IA ni se responde.
        if detect_opt_out(text):
            result = {
                "modo": "guardado" if save else "simulacion",
                "objetivo": "respuesta",
                "estado": "opt_out",
                "accion": None,
                "mensaje": "",
                "motivo_escalamiento": None,
                "detalle_escalamiento": None,
                "senales": [],
                "hechos_usados": [],
                "problemas": [],
                "proveedor": None,
                "modelo": None,
                "cliente_id": client.id,
                "cliente_nombre": client.name,
                "oportunidad_id": conversation.opportunity_id if conversation else opportunity_id,
                "conversacion_id": conversation.id if conversation else None,
            }
            if save and conversation is not None:
                with _atomic():
                    inbound = self._persist_inbound(
                        conversation, text, gateway_message_id=gateway_message_id,
                        now=now, seq=self._next_seq(conversation),
                        payload=inbound_meta,
                    )
                    conversation.status = CommercialConversation.STATUS_OPT_OUT
                    conversation.closed_reason = "opt_out"
                    conversation.last_inbound_at = inbound.created_at
                    conversation.save()
                    signal = CommercialSignal.create(
                        conversation=conversation,
                        client_id=client.id,
                        opportunity_id=conversation.opportunity_id,
                        kind=CommercialSignal.KIND_OPT_OUT,
                        detail={"detalle": "El cliente pidió no recibir más mensajes."},
                        source=CommercialSignal.SOURCE_SYSTEM,
                        message=inbound,
                    )
                    self._audit(
                        "opt-out",
                        conversation.conversation_key,
                        new_value={"mensaje_id": inbound.id},
                    )
                result["mensaje_id"] = inbound.id
                result["senal_id"] = signal.id
            return result

        if conversation is not None and conversation.status == CommercialConversation.STATUS_DRAFT and not save:
            pass

        effective_opportunity_id = (
            conversation.opportunity_id if conversation is not None else opportunity_id
        )
        try:
            facts = self.context.build(
                client_id=client.id,
                opportunity_id=effective_opportunity_id,
                product_id=(
                    conversation.product_id if conversation is not None else None
                ),
            )
        except ValueError:
            facts = self.context.build(client_id=client.id)

        scheduled_at = (
            _as_utc(conversation.next_contact_at)
            if conversation is not None
            else None
        )
        if scheduled_at is not None:
            local = argentina_now(scheduled_at)
            facts["seguimiento_agendado"] = {
                "fecha": local.date().isoformat(),
                "hora": local.strftime("%H:%M"),
            }

        history = self._recent_history(conversation) if conversation is not None else []
        messages = build_agent_messages(
            objective="respuesta",
            facts=facts,
            history=history,
            client_message=text,
            prompt_version=PROMPT_VERSION,
        )

        inbound_message = None
        if save and conversation is not None:
            with _atomic():
                inbound_message = self._persist_inbound(
                    conversation,
                    text,
                    gateway_message_id=gateway_message_id,
                    now=now,
                    seq=self._next_seq(conversation),
                    payload=inbound_meta,
                )

        ai = self._complete(
            provider or build_ai_provider(self.settings),
            messages=messages,
            client_text=text,
            facts=facts,
            history_texts=[item["texto"] for item in history],
        )
        result = {
            "modo": "guardado" if save else "simulacion",
            "objetivo": "respuesta",
            "cliente_id": client.id,
            "cliente_nombre": client.name,
            "oportunidad_id": effective_opportunity_id,
            "conversacion_id": conversation.id if conversation else None,
        }
        if ai["estado"] == "proveedor_no_disponible":
            result.update(
                {
                    "estado": "proveedor_no_disponible",
                    "problemas": ai["problemas"],
                    "accion": None,
                    "mensaje": "",
                }
            )
            return result

        reply: AgentReply = ai["reply"]
        result.update(
            {
                "estado": ai["estado"],
                "accion": reply.action,
                "mensaje": reply.message,
                "motivo_escalamiento": reply.escalation_reason,
                "detalle_escalamiento": reply.escalation_detail,
                "senales": [_serialize_ai_signal(s) for s in reply.signals],
                "hechos_usados": list(reply.facts_used),
                "problemas": list(reply.issues),
                "proveedor": ai.get("proveedor"),
                "modelo": ai.get("modelo"),
            }
        )
        if not save or conversation is None:
            return result

        with _atomic():
            if inbound_message is not None:
                conversation.last_inbound_at = inbound_message.created_at
            if reply.status == "ok":
                seq = self._next_seq(conversation)
                outbound = CommercialMessage.create(
                    conversation=conversation,
                    direction=CommercialMessage.DIRECTION_OUTBOUND,
                    role=CommercialMessage.ROLE_ASSISTANT,
                    body=reply.message,
                    seq=seq,
                    status=CommercialMessage.STATUS_DRAFT,
                    dedupe_key=f"out:{conversation.conversation_key}:{seq}",
                    payload={
                        "objetivo": "respuesta",
                        "accion": reply.action,
                        "hechos_usados": list(reply.facts_used),
                        "problemas": list(reply.issues),
                        "proveedor": ai.get("proveedor"),
                        "modelo": ai.get("modelo"),
                    },
                )
                signals = self._persist_signals(
                    conversation=conversation,
                    client_id=client.id,
                    opportunity_id=conversation.opportunity_id,
                    reply=reply,
                    message=inbound_message,
                )
                conversation.save()
                result["mensaje_id"] = inbound_message.id if inbound_message else None
                result["respuesta_id"] = outbound.id
                result["senales_guardadas"] = [_serialize_signal(s) for s in signals]
            else:
                conversation.status = CommercialConversation.STATUS_ESCALATED
                conversation.escalation_reason = reply.escalation_reason
                conversation.save()
                escalation = self._persist_escalation(
                    conversation=conversation,
                    client_id=client.id,
                    opportunity_id=conversation.opportunity_id,
                    reason=reply.escalation_reason,
                    detail=reply.escalation_detail,
                    issues=reply.issues,
                    message=inbound_message,
                )
                self._audit(
                    "escalar conversación",
                    conversation.conversation_key,
                    new_value={
                        "motivo": reply.escalation_reason,
                        "problemas": list(reply.issues),
                    },
                )
                result["mensaje_id"] = inbound_message.id if inbound_message else None
                result["escalamiento_id"] = escalation.id
                result["senales_guardadas"] = []
        return result

    # -- audio entrante sin transcripción (#1145) ------------------------

    @staticmethod
    def _acuse_audio_ya_creado(
        conversation: CommercialConversation, now: datetime
    ) -> bool:
        """¿Ya se creó hoy un acuse de audio en esta conversación?"""

        local = argentina_now(now)
        start_local = local.replace(hour=0, minute=0, second=0, microsecond=0)
        start_utc = start_local.astimezone(timezone.utc)
        end_utc = (start_local + timedelta(days=1)).astimezone(timezone.utc)
        rows = CommercialMessage.select().where(
            (CommercialMessage.conversation == conversation)
            & (CommercialMessage.direction == CommercialMessage.DIRECTION_OUTBOUND)
            & (CommercialMessage.created_at >= start_utc)
            & (CommercialMessage.created_at < end_utc)
        )
        for row in rows:
            payload = row.payload if isinstance(row.payload, dict) else {}
            if payload.get("objetivo") == ACUSE_AUDIO_OBJETIVO:
                return True
        return False

    def acknowledge_audio_inbound(
        self,
        *,
        client_id: int | None = None,
        conversation_id: int | None = None,
        save: bool = False,
        gateway_message_id: str | None = None,
        now: datetime | None = None,
        inbound_meta: dict | None = None,
        reason: str = "transcripcion_deshabilitada",
    ) -> dict:
        """Registra un audio que no se pudo transcribir y redacta un acuse.

        No consulta a la IA: crea un borrador con el texto fijo y el outbox
        lo envía con las mismas reglas (modo, allowlist, horario y topes).
        Máximo un acuse por conversación y día (hora de Argentina); los audios
        siguientes se persisten como entrantes sin generar otro borrador.
        """

        mode = "guardado" if save else "simulacion"
        conversation = None
        if conversation_id is not None:
            conversation = CommercialConversation.get_or_none(
                CommercialConversation.id == conversation_id
            )
            if conversation is None:
                raise ValueError(f"Conversación inexistente: {conversation_id}")
            if client_id is not None and conversation.client_id != client_id:
                raise ValueError("La conversación no pertenece al cliente indicado.")
            client_id = conversation.client_id
        if client_id is None:
            raise ValueError("Falta client_id o conversation_id.")

        client = Client.get_or_none(Client.id == client_id)
        if client is None:
            raise ValueError(f"Cliente inexistente: {client_id}")
        base = {
            "modo": mode,
            "objetivo": ACUSE_AUDIO_OBJETIVO,
            "cliente_id": client.id,
            "cliente_nombre": client.name,
            "conversacion_id": conversation.id if conversation else None,
            "motivo": reason,
        }
        if not client.active:
            return {**base, "estado": "omitida", "motivo": "cliente_inactivo"}

        if conversation is None:
            conversation = (
                CommercialConversation.select()
                .where(CommercialConversation.client_id == client.id)
                .order_by(CommercialConversation.id.desc())
                .first()
            )
            if conversation is not None and conversation.client_id != client.id:
                conversation = None
            else:
                base["conversacion_id"] = (
                    conversation.id if conversation else None
                )

        if conversation is not None and conversation.status in CommercialConversation.BLOCKED_STATUSES:
            return {
                **base,
                "estado": "omitida",
                "motivo": f"conversacion_{conversation.status}",
            }
        if (
            conversation is not None
            and conversation.status == CommercialConversation.STATUS_DRAFT
            and save
        ):
            return {**base, "estado": "omitida", "motivo": "conversacion_borrador"}
        if save and conversation is None:
            return {**base, "estado": "omitida", "motivo": "sin_conversacion"}

        if conversation is not None and gateway_message_id:
            dedupe = f"gw:{gateway_message_id}"
            if (
                CommercialMessage.select()
                .where(CommercialMessage.dedupe_key == dedupe)
                .first()
                is not None
            ):
                return {
                    **base,
                    "estado": "duplicado",
                    "motivo": "mensaje_ya_procesado",
                }

        if not save or conversation is None:
            return {
                **base,
                "estado": "acuse_audio",
                "accion": "responder",
                "mensaje": AUDIO_ACK_TEXT,
            }

        reference = _as_utc(now) or datetime.now(timezone.utc)
        with _atomic():
            seq = self._next_seq(conversation)
            inbound = self._persist_inbound(
                conversation,
                AUDIO_UNTRANSCRIBED_BODY,
                gateway_message_id=gateway_message_id,
                now=now,
                seq=seq,
                payload=inbound_meta,
            )
            conversation.last_inbound_at = inbound.created_at
            if self._acuse_audio_ya_creado(conversation, reference):
                conversation.save()
                return {
                    **base,
                    "estado": "omitida",
                    "motivo": "acuse_audio_ya_creado",
                    "mensaje_id": inbound.id,
                }
            outbound_extra = {"created_at": now} if now is not None else {}
            outbound = CommercialMessage.create(
                conversation=conversation,
                direction=CommercialMessage.DIRECTION_OUTBOUND,
                role=CommercialMessage.ROLE_ASSISTANT,
                body=AUDIO_ACK_TEXT,
                seq=seq + 1,
                status=CommercialMessage.STATUS_DRAFT,
                dedupe_key=f"out:{conversation.conversation_key}:{seq + 1}",
                payload={
                    "objetivo": ACUSE_AUDIO_OBJETIVO,
                    "motivo": reason,
                    "gateway_message_id": gateway_message_id,
                },
                **outbound_extra,
            )
            conversation.save()
            self._audit(
                "acuse de audio",
                conversation.conversation_key,
                new_value={
                    "mensaje_id": inbound.id,
                    "respuesta_id": outbound.id,
                    "motivo": reason,
                },
            )
        return {
            **base,
            "estado": "acuse_audio",
            "accion": "responder",
            "mensaje": AUDIO_ACK_TEXT,
            "mensaje_id": inbound.id,
            "respuesta_id": outbound.id,
        }

    def _persist_inbound(
        self,
        conversation: CommercialConversation,
        text: str,
        *,
        gateway_message_id: str | None,
        now: datetime | None,
        seq: int,
        payload: dict | None = None,
    ) -> CommercialMessage:
        dedupe = (
            f"gw:{gateway_message_id}"
            if gateway_message_id
            else f"manual:{conversation.conversation_key}:{seq}"
        )
        extra = {"created_at": now} if now is not None else {}
        return CommercialMessage.create(
            conversation=conversation,
            direction=CommercialMessage.DIRECTION_INBOUND,
            role=CommercialMessage.ROLE_CLIENT,
            body=text,
            seq=seq,
            status=CommercialMessage.STATUS_RECEIVED,
            dedupe_key=dedupe,
            gateway_message_id=gateway_message_id,
            payload=dict(payload or {}),
            **extra,
        )


class _atomic:
    """Transacción sobre la base activa (compatible con tests SQLite)."""

    def __enter__(self):
        from app.config.database import database_proxy

        self._database = database_proxy.obj
        self._ctx = self._database.atomic() if self._database is not None else None
        if self._ctx is not None:
            self._ctx.__enter__()
        return self

    def __exit__(self, exc_type, exc, tb):
        if self._ctx is not None:
            return self._ctx.__exit__(exc_type, exc, tb)
        return False
