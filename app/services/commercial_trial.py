"""Sesión efímera de prueba del agente comercial.

No escribe conversaciones, mensajes, oportunidades, señales, pilotos, pedidos
ni outbox. Opcionalmente puede enviar y recibir mensajes reales del WhatsApp de
prueba que el usuario cargue, usando el gateway configurado del agente.
"""

import uuid
from datetime import datetime, timezone

from app.models.commercial_agent import CommercialMessage, CommercialOpportunity
from app.services.audit_service import AuditService
from app.services.commercial_agent_context import argentina_today, build_ai_provider
from app.services.commercial_agent_contract import PROMPT_VERSION, build_agent_messages
from app.services.commercial_agent_gateway import CommercialAgentGateway
from app.services.commercial_agent_messaging import (
    _format_gateway_dt,
    _parse_gateway_dt,
    normalize_phone,
)
from app.services.commercial_conversation_service import (
    MAX_INBOUND_CHARS,
    CommercialConversationService,
    _serialize_ai_signal,
    detect_opt_out,
)
from app.services.commercial_configuration import load_trial_settings
from app.services.commercial_monthly import monthly_opening
from app.services.permission_service import PermissionService
from app.services.whatsapp_contact_resolver import ESTADO_CELULAR, clasificar_canonico

WHATSAPP_POLL_LIMIT = 50


class CommercialTrial:
    def __init__(self, user, client_id, *, engine=None, provider=None, gateway=None):
        self.user = user
        self._authorize()
        self.engine = engine or CommercialConversationService(load_trial_settings())
        settings = self.engine.settings
        self.provider = provider or build_ai_provider(settings)
        self.gateway = gateway if gateway is not None else CommercialAgentGateway(settings)
        self.client_id = client_id
        self.provider_name = ("OpenCode Go" if "/inference/go/" in settings.ai_base_url
                              else settings.ai_provider)
        self.model = settings.ai_model
        self.today = argentina_today()
        self.facts = self.engine.context.build(client_id=client_id, as_of=self.today)
        self.name = self.facts["cliente"]["nombre"]
        self.facts["cliente"] = {"nombre": "Cliente", "vendedor": None}
        self.facts["oportunidad"] = {
            "motivo": CommercialOpportunity.REASON_MONTHLY,
            "fecha_corte": self.today.isoformat(),
            "evidencia": {"periodo": self.today.strftime("%Y-%m")},
        }
        self.opening = monthly_opening(self.today)
        self.history = [{"rol": CommercialMessage.ROLE_ASSISTANT,
                         "direccion": "outbound", "texto": self.opening}]
        self.closed = False
        self.whatsapp_active = False
        self.whatsapp_phone = ""
        self.whatsapp_started_at = None
        self.whatsapp_ref = ""
        self._whatsapp_seq = 0
        self._whatsapp_seen: set[str] = set()

    def _authorize(self):
        permissions = PermissionService()
        if not (self.user and self.user.active and all(
            permissions.has_permission(self.user, "Inicio", action, "Pendientes")
            for action in ("ver", "modificar")
        )):
            raise PermissionError("Se requiere permiso para ver y modificar Pendientes.")

    # -- WhatsApp de prueba ---------------------------------------------

    @property
    def gateway_configured(self) -> bool:
        return bool(getattr(self.gateway, "configured", False))

    @staticmethod
    def normalize_test_phone(raw) -> str:
        classification = clasificar_canonico(str(raw or "").strip())
        if classification.estado != ESTADO_CELULAR:
            raise ValueError(
                "Ingresá un número de celular válido con código de área "
                "(por ejemplo 5491153088679 o +54 9 11 5308-8679)."
            )
        return classification.normalizado

    def start_whatsapp(self, raw_phone) -> dict:
        self._authorize()
        if self.closed:
            raise ValueError("La prueba terminó. Iniciá una nueva conversación.")
        if not self.gateway_configured:
            raise ValueError(
                "Configurá el gateway y la instancia en Configurar agente → WhatsApp."
            )
        if not getattr(self.provider, "enabled", True):
            raise ValueError(
                "En Configurar agente → Inteligencia artificial elegí modelo y cargá la clave."
            )
        phone = self.normalize_test_phone(raw_phone)
        self.whatsapp_phone = phone
        self.whatsapp_started_at = datetime.now(timezone.utc)
        self.whatsapp_ref = uuid.uuid4().hex[:16]
        self._whatsapp_seq = 0
        self._whatsapp_seen = set()
        self.whatsapp_active = True
        self._audit("iniciar prueba WhatsApp", {
            "telefono": phone,
            "proveedor": self.provider_name,
            "modelo": self.model,
        })
        return {"telefono": phone,
                "desde": _format_gateway_dt(self.whatsapp_started_at)}

    def stop_whatsapp(self) -> None:
        self.whatsapp_active = False

    def new_whatsapp_ref(self) -> str:
        if not self.whatsapp_ref:
            raise ValueError("Primero iniciá la prueba por WhatsApp.")
        self._whatsapp_seq += 1
        return f"commercial:trial:{self.whatsapp_ref}:{self._whatsapp_seq}"

    def prepare_whatsapp_send(self, text, ref=None):
        """Valida y devuelve la llamada de red que envía un mensaje real."""
        self._authorize()
        if not self.whatsapp_active or not self.whatsapp_phone:
            raise ValueError("Iniciá la prueba por WhatsApp antes de enviar.")
        clean = str(text or "").strip()
        if not clean:
            raise ValueError("No hay mensaje para enviar.")
        ref = ref or self.new_whatsapp_ref()
        phone = self.whatsapp_phone
        gateway = self.gateway

        def send():
            try:
                data = gateway.send_text(phone=phone, message=clean,
                                         external_ref=ref)
                return {"estado": "enviado", "ref": ref, "data": dict(data or {})}
            except Exception as exc:  # noqa: BLE001 - se informa en la pantalla
                return {"estado": "error", "ref": ref,
                        "error": str(exc) or type(exc).__name__}

        return send

    def finish_whatsapp_send(self, result, *, tipo="mensaje", text="") -> dict:
        """Registra el resultado del envío real y audita la prueba."""
        if not isinstance(result, dict):
            result = {"estado": "error", "error": "Respuesta inválida del gateway."}
        if result.get("estado") == "enviado":
            data = result.get("data") or {}
            message_id = data.get("messageId") or data.get("id")
            gateway_status = str(data.get("status") or "").strip().lower()
            self._audit("envío WhatsApp de prueba", {
                "tipo": tipo,
                "telefono": self.whatsapp_phone,
                "gateway_message_id": message_id,
                "estado_gateway": gateway_status or None,
                "caracteres": len(text or ""),
            })
            return {"estado": "enviado", "ref": result.get("ref"),
                    "message_id": message_id,
                    "gateway_status": gateway_status}
        error = str(result.get("error") or "Error desconocido del gateway.")[:300]
        self._audit("envío WhatsApp de prueba fallido", {
            "tipo": tipo,
            "telefono": self.whatsapp_phone,
            "error": error,
            "caracteres": len(text or ""),
        })
        return {"estado": "error", "ref": result.get("ref"), "error": error}

    def prepare_whatsapp_inbound(self):
        """Devuelve la llamada de red que lee entrantes desde el inicio de la prueba."""
        self._authorize()
        if self.closed or not self.whatsapp_active or not self.whatsapp_phone:
            return None
        from_iso = _format_gateway_dt(self.whatsapp_started_at)
        gateway = self.gateway

        def poll():
            try:
                data, _pagination = gateway.list_inbound(
                    from_iso=from_iso, limit=WHATSAPP_POLL_LIMIT
                )
                return {"estado": "ok", "items": list(data or [])}
            except Exception as exc:  # noqa: BLE001 - se informa en la pantalla
                return {"estado": "error",
                        "error": str(exc) or type(exc).__name__}

        return poll

    def finish_whatsapp_inbound(self, result) -> dict:
        """Filtra respuestas del número de prueba, sin duplicados ni grupos."""
        if self.closed or not self.whatsapp_active:
            return {"estado": "inactivo", "mensajes": []}
        if not isinstance(result, dict):
            return {"estado": "error", "error": "Respuesta inválida del gateway.",
                    "mensajes": []}
        if result.get("estado") != "ok":
            return {"estado": "error",
                    "error": str(result.get("error") or "Error del gateway."),
                    "mensajes": []}
        floor = self.whatsapp_started_at
        messages = []
        for item in result.get("items") or []:
            if not isinstance(item, dict):
                continue
            if item.get("isGroup") or str(item.get("chatJid") or "").endswith("@g.us"):
                continue
            if item.get("direction") not in (None, "inbound"):
                continue
            if normalize_phone(item.get("senderPhone")) != self.whatsapp_phone:
                continue
            item_id = str(item.get("id") or item.get("providerMessageId") or "")
            if not item_id or item_id in self._whatsapp_seen:
                continue
            created = _parse_gateway_dt(item.get("createdAt"))
            if floor is not None and created is not None and created < floor:
                continue
            self._whatsapp_seen.add(item_id)
            raw_text = item.get("message")
            text = raw_text.strip() if isinstance(raw_text, str) else ""
            media_type = str(item.get("mediaType") or "").strip().lower()
            if not text:
                caption = item.get("caption")
                text = caption.strip() if isinstance(caption, str) else ""
            messages.append({
                "id": item_id,
                "tipo": "texto" if text else "multimedia",
                "texto": text,
                "media_type": media_type or None,
                "created_at": created.isoformat() if created else None,
            })
        messages.sort(key=lambda row: (row.get("created_at") or "", row["id"]))
        return {"estado": "ok", "mensajes": messages}

    def _audit(self, action, new_value):
        try:
            AuditService().record(
                user=getattr(self.user, "username", None),
                module="Agente comercial",
                action=action,
                record_ref=f"trial:{self.whatsapp_ref}" if self.whatsapp_ref else "trial",
                new_value=new_value,
                observation="Prueba de conversación desde FEMAG; no escribe datos de negocio.",
            )
        except Exception:  # noqa: BLE001 - la prueba no se cae por la auditoría
            pass

    # -- conversación ----------------------------------------------------

    def prepare(self, text):
        """Valida en el hilo del escritorio y devuelve la llamada de red sin acceso a BD."""
        self._authorize()
        if self.closed:
            raise ValueError("La prueba terminó. Iniciá una nueva conversación.")
        text = text.strip()
        if not text or len(text) > MAX_INBOUND_CHARS:
            raise ValueError(f"Escribí entre 1 y {MAX_INBOUND_CHARS} caracteres.")
        if detect_opt_out(text):
            return lambda: ({"estado": "opt_out"}, [])
        if not getattr(self.provider, "enabled", True):
            raise ValueError("En Configurar agente → Inteligencia artificial elegí modelo y cargá la clave.")
        limit = self.engine.settings.max_history_messages
        history = self.history[-limit:] if limit else []
        messages = build_agent_messages(
            objective="respuesta", facts=self.facts, history=history,
            client_message=text, prompt_version=PROMPT_VERSION,
        )

        def consult():
            usage = []
            result = self.engine._complete(
                self.provider, messages=messages, client_text=text, facts=self.facts,
                history_texts=[item["texto"] for item in history], usage_callback=usage.extend,
            )
            return result, usage

        return consult

    def finish(self, text, response):
        result, usage = response
        self.engine._record_usage(usage)
        state = result["estado"]
        if state == "proveedor_no_disponible":
            return result
        self.history.append({"rol": CommercialMessage.ROLE_CLIENT,
                             "direccion": "inbound", "texto": text.strip()})
        self.closed = state != "ok"
        if self.closed:
            self.whatsapp_active = False
        if state == "opt_out":
            return result
        reply = result["reply"]
        if not self.closed:
            self.history.append({"rol": CommercialMessage.ROLE_ASSISTANT,
                                 "direccion": "outbound", "texto": reply.message})
            for signal in reply.signals:
                if signal.followup_date:
                    self.facts["seguimiento_agendado"] = {
                        "fecha": signal.followup_date.isoformat(),
                        "hora": signal.followup_time.strftime("%H:%M") if signal.followup_time
                                else self.engine.settings.agenda_hour,
                    }
        return {"estado": state, "mensaje": reply.message if not self.closed else "",
                "motivo": reply.escalation_reason, "detalle": reply.escalation_detail,
                "problemas": list(reply.issues),
                "senales": [_serialize_ai_signal(signal) for signal in reply.signals]}
