"""Pilotos del agente comercial y aprobación humana de salientes (#1149).

Lógica única para la pantalla PyQt5 y la CLI: selección de clientes piloto,
allowlist derivada de esa selección, bandeja de salientes en borrador o
pendientes, aprobación/descarte humano y pausa/reanudación de conversaciones.

Las escrituras son atómicas por operación y quedan auditadas. No modifica
tablas comerciales: sólo lee ``Client`` y escribe las tablas propias del
agente comercial.
"""

from __future__ import annotations

import logging
import os
from datetime import datetime, timezone
from pathlib import Path

from app.config.database import database_proxy
from app.models.base import utc_now
from app.models.commercial_agent import (
    CommercialConversation,
    CommercialMessage,
    CommercialPilotClient,
)
from app.models.masters import Client
from app.services.audit_service import AuditService
from app.services.commercial_agent_context import CommercialAgentSettings
from app.services.commercial_agent_messaging import (
    CommercialMessagingService,
    _as_utc,
    _send_phone,
    pilot_allowlist_from_db,
)
from app.services.commercial_conversation_service import AUDIT_MODULE

logger = logging.getLogger("femag.commercial_agent")

DEFAULT_COMMERCIAL_AGENT_ENV_FILE = Path(
    r"C:\ProgramData\FEMAG\commercial_agent.env"
)


def _configured_agent_env_path() -> Path:
    configured = str(
        os.environ.get("FEMAG_COMMERCIAL_AGENT_ENV_FILE") or ""
    ).strip()
    return Path(configured) if configured else DEFAULT_COMMERCIAL_AGENT_ENV_FILE


def _load_agent_settings_for_status():
    """Configuración real del agente: archivo del equipo o variables del proceso.

    Si existe el env del agente se parsea sin mutar ``os.environ`` y con la
    misma precedencia que ``load_dotenv(override=False)``: lo que ya está en
    el proceso pisa al archivo.
    """

    path = _configured_agent_env_path()
    file_values: dict | None = None
    if path.is_file():
        try:
            from dotenv import dotenv_values

            raw = dotenv_values(path)
            if raw is not None:
                file_values = {
                    key: value for key, value in raw.items() if value is not None
                }
        except Exception:  # noqa: BLE001 - ilegible equivale a no leído
            file_values = None
    if file_values is not None:
        merged = dict(file_values)
        merged.update(os.environ)
        return (
            CommercialAgentSettings.from_env(merged),
            "archivo",
            str(path),
        )
    has_process_config = any(
        name.startswith("FEMAG_COMMERCIAL_AGENT_")
        and name != "FEMAG_COMMERCIAL_AGENT_ENV_FILE"
        for name in os.environ
    )
    return (
        CommercialAgentSettings.from_env(),
        "proceso" if has_process_config else None,
        None,
    )


def _iso(value) -> str | None:
    if value is None:
        return None
    moment = _as_utc(value)
    if moment is None:
        return str(value)
    return moment.isoformat()


def _active_pilot_ids() -> list[int]:
    return [
        row.client_id
        for row in (
            CommercialPilotClient.select()
            .where(CommercialPilotClient.status == CommercialPilotClient.STATUS_ACTIVE)
            .order_by(CommercialPilotClient.id)
        )
    ]


class CommercialPilotService:
    """Casos de uso de selección de pilotos y aprobación de salientes."""

    def __init__(self, settings: CommercialAgentSettings | None = None):
        self.settings = settings or CommercialAgentSettings.from_env()

    # -- auditoría ------------------------------------------------------

    @staticmethod
    def _audit(
        action: str,
        record_ref: str,
        *,
        actor: str,
        old_value=None,
        new_value=None,
        observation: str | None = None,
    ) -> None:
        try:
            AuditService().record(
                user=actor,
                module=AUDIT_MODULE,
                action=action,
                record_ref=record_ref,
                old_value=old_value,
                new_value=new_value,
                observation=observation,
            )
        except Exception as exc:  # noqa: BLE001 - auditar no rompe el flujo
            logger.warning(
                "commercial_pilot_audit_error tipo=%s", type(exc).__name__
            )

    # -- clientes piloto ------------------------------------------------

    def search_clients(self, query: str = "", limit: int = 50) -> list[dict]:
        text = (query or "").strip()
        size = max(1, int(limit or 50))
        selected = set(_active_pilot_ids())
        rows = Client.select().where(Client.active == True)  # noqa: E712 - Peewee
        if text:
            rows = rows.where(
                Client.name.contains(text)
                | Client.cuit.contains(text)
                | Client.phone.contains(text)
                | Client.whatsapp_phone.contains(text)
            )
        rows = rows.order_by(Client.name, Client.id)
        result: list[dict] = []
        for client in rows:
            phone = _send_phone(client)
            if not phone:
                continue
            result.append(
                {
                    "client_id": client.id,
                    "name": client.name,
                    "cuit": client.cuit or "",
                    "phone": phone,
                    "selected": client.id in selected,
                }
            )
            if len(result) >= size:
                break
        return result

    def list_pilot_clients(self) -> list[dict]:
        rows = (
            CommercialPilotClient.select()
            .where(CommercialPilotClient.status == CommercialPilotClient.STATUS_ACTIVE)
            .order_by(CommercialPilotClient.client_name, CommercialPilotClient.id)
        )
        result: list[dict] = []
        for row in rows:
            client = Client.get_or_none(Client.id == row.client_id)
            result.append(
                {
                    "client_id": row.client_id,
                    "client_name": row.client_name,
                    "phone": _send_phone(client) if client is not None else "",
                    "status": row.status,
                    "added_by": row.added_by,
                    "created_at": _iso(row.created_at),
                }
            )
        return result

    def add_client(
        self,
        client_id: int,
        actor: str = "humano",
        notes: str | None = None,
    ) -> dict:
        actor = actor or "humano"
        with database_proxy.atomic():
            client = Client.get_or_none(Client.id == client_id)
            if client is None:
                raise ValueError(f"Cliente inexistente: {client_id}")
            if not client.active:
                return {"estado": "omitida", "motivo": "cliente_inactivo"}
            if not _send_phone(client):
                return {"estado": "omitida", "motivo": "sin_whatsapp"}
            existing = CommercialPilotClient.get_or_none(
                CommercialPilotClient.client_id == client.id
            )
            if existing is not None:
                if existing.status == CommercialPilotClient.STATUS_ACTIVE:
                    return {
                        "estado": "ya_seleccionado",
                        "client_id": existing.client_id,
                        "client_name": existing.client_name,
                    }
                existing.status = CommercialPilotClient.STATUS_ACTIVE
                existing.client_name = client.name
                existing.added_by = actor
                existing.removed_by = None
                existing.removed_at = None
                existing.save()
                row = existing
                estado = "reactivado"
            else:
                row = CommercialPilotClient.create(
                    client_id=client.id,
                    client_name=client.name,
                    status=CommercialPilotClient.STATUS_ACTIVE,
                    added_by=actor,
                )
                estado = "agregado"
            self._audit(
                "seleccionar piloto",
                f"CommercialPilotClient:{row.client_id}",
                actor=actor,
                new_value={
                    "client_id": row.client_id,
                    "client_name": row.client_name,
                    "estado": estado,
                },
                observation=notes,
            )
            return {
                "estado": estado,
                "client_id": row.client_id,
                "client_name": row.client_name,
            }

    def remove_client(self, client_id: int, actor: str = "humano") -> dict:
        actor = actor or "humano"
        with database_proxy.atomic():
            row = CommercialPilotClient.get_or_none(
                (CommercialPilotClient.client_id == client_id)
                & (
                    CommercialPilotClient.status
                    == CommercialPilotClient.STATUS_ACTIVE
                )
            )
            if row is None:
                return {"estado": "omitida", "motivo": "no_seleccionado"}
            row.status = CommercialPilotClient.STATUS_REMOVED
            row.removed_by = actor
            row.removed_at = utc_now()
            row.save()
            self._audit(
                "quitar piloto",
                f"CommercialPilotClient:{row.client_id}",
                actor=actor,
                new_value={
                    "client_id": row.client_id,
                    "client_name": row.client_name,
                    "estado": row.status,
                },
            )
            return {
                "estado": "quitado",
                "client_id": row.client_id,
                "client_name": row.client_name,
            }

    def pilot_allowlist(self) -> tuple[str, ...]:
        return pilot_allowlist_from_db()

    # -- bandeja de salientes y conversaciones --------------------------

    def list_outbox(self, limit: int = 100) -> list[dict]:
        active_ids = _active_pilot_ids()
        if not active_ids:
            return []
        conversations = {
            conversation.id: conversation
            for conversation in CommercialConversation.select().where(
                CommercialConversation.client_id.in_(active_ids)
            )
        }
        if not conversations:
            return []
        messages = (
            CommercialMessage.select()
            .where(
                (CommercialMessage.direction == CommercialMessage.DIRECTION_OUTBOUND)
                & (
                    CommercialMessage.status.in_(
                        (
                            CommercialMessage.STATUS_DRAFT,
                            CommercialMessage.STATUS_PENDING,
                        )
                    )
                )
                & (CommercialMessage.conversation.in_(list(conversations)))
            )
            .order_by(
                CommercialMessage.created_at.desc(),
                CommercialMessage.id.desc(),
            )
            .limit(max(1, int(limit or 100)))
        )
        clients: dict[int, Client | None] = {}
        result: list[dict] = []
        for message in messages:
            conversation = conversations[message.conversation_id]
            if conversation.client_id not in clients:
                clients[conversation.client_id] = Client.get_or_none(
                    Client.id == conversation.client_id
                )
            client = clients[conversation.client_id]
            phone = (
                _send_phone(client)
                if client is not None
                else ""
            ) or (conversation.client_phone or "")
            result.append(
                {
                    "message_id": message.id,
                    "conversation_id": conversation.id,
                    "client_id": conversation.client_id,
                    "client_name": conversation.client_name,
                    "phone": phone,
                    "status": message.status,
                    "body": message.body,
                    "opportunity_id": conversation.opportunity_id,
                    "conversation_status": conversation.status,
                    "created_at": _iso(message.created_at),
                }
            )
        return result

    def list_conversations(self, limit: int = 100) -> list[dict]:
        active_ids = _active_pilot_ids()
        if not active_ids:
            return []
        rows = list(
            CommercialConversation.select().where(
                CommercialConversation.client_id.in_(active_ids)
            )
        )
        floor = datetime.min.replace(tzinfo=timezone.utc)

        def last_movement(conversation: CommercialConversation) -> datetime:
            moments = [
                moment
                for moment in (
                    _as_utc(conversation.updated_at),
                    _as_utc(conversation.last_inbound_at),
                    _as_utc(conversation.last_outbound_at),
                )
                if moment is not None
            ]
            return max(moments) if moments else floor

        rows.sort(key=lambda row: (last_movement(row), row.id), reverse=True)
        clients: dict[int, Client | None] = {}
        result: list[dict] = []
        for conversation in rows[: max(1, int(limit or 100))]:
            if conversation.client_id not in clients:
                clients[conversation.client_id] = Client.get_or_none(
                    Client.id == conversation.client_id
                )
            client = clients[conversation.client_id]
            phone = (
                _send_phone(client)
                if client is not None
                else ""
            ) or (conversation.client_phone or "")
            result.append(
                {
                    "conversation_id": conversation.id,
                    "client_id": conversation.client_id,
                    "client_name": conversation.client_name,
                    "phone": phone,
                    "status": conversation.status,
                    "last_inbound_at": _iso(conversation.last_inbound_at),
                    "last_outbound_at": _iso(conversation.last_outbound_at),
                    "next_contact_at": _iso(conversation.next_contact_at),
                    "opportunity_id": conversation.opportunity_id,
                }
            )
        return result

    @staticmethod
    def _get_outbound_message(message_id: int) -> CommercialMessage:
        message = CommercialMessage.get_or_none(CommercialMessage.id == message_id)
        if message is None:
            raise ValueError(f"Mensaje inexistente: {message_id}")
        if (
            message.direction != CommercialMessage.DIRECTION_OUTBOUND
            or message.status == CommercialMessage.STATUS_INTERNAL
            or message.role
            in (
                CommercialMessage.ROLE_CLIENT,
                CommercialMessage.ROLE_SYSTEM,
                CommercialMessage.ROLE_HUMAN,
            )
        ):
            raise ValueError("El mensaje no es un saliente del agente.")
        return message

    def approve_message(self, message_id: int, actor: str = "humano") -> dict:
        actor = actor or "humano"
        with database_proxy.atomic():
            message = self._get_outbound_message(message_id)
            if message.status == CommercialMessage.STATUS_PENDING:
                return {"estado": "ya_aprobado", "mensaje_id": message.id}
            if message.status != CommercialMessage.STATUS_DRAFT:
                return {
                    "estado": "omitida",
                    "motivo": f"mensaje_{message.status}",
                    "mensaje_id": message.id,
                }
            conversation = message.conversation
            if conversation.status in CommercialConversation.BLOCKED_STATUSES:
                return {
                    "estado": "omitida",
                    "motivo": f"conversacion_{conversation.status}",
                    "conversation_id": conversation.id,
                }
            if conversation.status not in (
                CommercialConversation.STATUS_DRAFT,
                CommercialConversation.STATUS_OPEN,
            ):
                return {
                    "estado": "omitida",
                    "motivo": f"conversacion_{conversation.status}",
                    "conversation_id": conversation.id,
                }
            previous = message.status
            message.status = CommercialMessage.STATUS_PENDING
            message.save()
            self._audit(
                "aprobar saliente",
                conversation.conversation_key,
                actor=actor,
                old_value={"estado": previous},
                new_value={
                    "mensaje_id": message.id,
                    "conversacion_id": conversation.id,
                    "estado_anterior": previous,
                    "estado_nuevo": message.status,
                },
            )
            return {
                "estado": "aprobado",
                "mensaje_id": message.id,
                "conversation_id": conversation.id,
                "estado_anterior": previous,
                "estado_nuevo": message.status,
            }

    def discard_message(self, message_id: int, actor: str = "humano") -> dict:
        actor = actor or "humano"
        with database_proxy.atomic():
            message = self._get_outbound_message(message_id)
            if message.status not in (
                CommercialMessage.STATUS_DRAFT,
                CommercialMessage.STATUS_PENDING,
            ):
                return {
                    "estado": "omitida",
                    "motivo": f"mensaje_{message.status}",
                    "mensaje_id": message.id,
                }
            conversation = message.conversation
            previous = message.status
            message.status = CommercialMessage.STATUS_DISCARDED
            message.save()
            conversation_closed = False
            if conversation.status == CommercialConversation.STATUS_DRAFT:
                conversation.status = CommercialConversation.STATUS_CLOSED
                conversation.closed_reason = "borrador_descartado"
                conversation.save()
                conversation_closed = True
            self._audit(
                "descartar saliente",
                conversation.conversation_key,
                actor=actor,
                old_value={"estado": previous},
                new_value={
                    "mensaje_id": message.id,
                    "conversacion_id": conversation.id,
                    "estado_anterior": previous,
                    "estado_nuevo": message.status,
                    "conversacion_cerrada": conversation_closed,
                },
            )
            return {
                "estado": "descartado",
                "mensaje_id": message.id,
                "conversation_id": conversation.id,
                "conversacion_cerrada": conversation_closed,
            }

    # -- pausa humana ---------------------------------------------------

    def pause_conversation(
        self,
        conversation_id: int,
        actor: str = "humano",
        note: str | None = None,
    ) -> dict:
        actor = actor or "humano"
        messaging = CommercialMessagingService(CommercialAgentSettings.from_env())
        with database_proxy.atomic():
            return messaging.pause_conversation(
                conversation_id=conversation_id, by=actor, note=note
            )

    def resume_conversation(
        self, conversation_id: int, actor: str = "humano"
    ) -> dict:
        actor = actor or "humano"
        messaging = CommercialMessagingService(CommercialAgentSettings.from_env())
        with database_proxy.atomic():
            return messaging.resume_conversation(
                conversation_id=conversation_id, by=actor
            )

    # -- estado ---------------------------------------------------------

    def status_summary(self) -> dict:
        settings, config_source, config_path = _load_agent_settings_for_status()
        active_ids = _active_pilot_ids()
        draft_count = 0
        pending_count = 0
        if active_ids:
            conversation_ids = [
                row.id
                for row in CommercialConversation.select(
                    CommercialConversation.id
                ).where(CommercialConversation.client_id.in_(active_ids))
            ]
            if conversation_ids:
                draft_count = (
                    CommercialMessage.select()
                    .where(
                        (CommercialMessage.direction == CommercialMessage.DIRECTION_OUTBOUND)
                        & (CommercialMessage.status == CommercialMessage.STATUS_DRAFT)
                        & (CommercialMessage.conversation.in_(conversation_ids))
                    )
                    .count()
                )
                pending_count = (
                    CommercialMessage.select()
                    .where(
                        (CommercialMessage.direction == CommercialMessage.DIRECTION_OUTBOUND)
                        & (CommercialMessage.status == CommercialMessage.STATUS_PENDING)
                        & (CommercialMessage.conversation.in_(conversation_ids))
                    )
                    .count()
                )
        return {
            "send_mode": settings.send_mode,
            "pilot_source": settings.pilot_source,
            "approval_required": settings.approval_required,
            "kill_switch": settings.kill_switch,
            "gateway_configured": bool(
                settings.gateway_base_url and settings.gateway_api_key
            ),
            "pilot_count": len(active_ids),
            "draft_count": draft_count,
            "pending_count": pending_count,
            "config_source": config_source,
            "config_path": config_path,
        }
