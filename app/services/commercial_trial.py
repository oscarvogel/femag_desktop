"""Sesión efímera. Sin gateway, outbox ni escritura de señales comerciales."""
from app.models.commercial_agent import CommercialMessage, CommercialOpportunity
from app.services.commercial_agent_context import argentina_today, build_ai_provider
from app.services.commercial_agent_contract import PROMPT_VERSION, build_agent_messages
from app.services.commercial_conversation_service import (
    CommercialConversationService, MAX_INBOUND_CHARS, detect_opt_out, _serialize_ai_signal,
)
from app.services.commercial_configuration import load_trial_settings
from app.services.commercial_monthly import monthly_opening
from app.services.permission_service import PermissionService


class CommercialTrial:
    def __init__(self, user, client_id, *, engine=None, provider=None):
        self.user = user
        self._authorize()
        self.engine = engine or CommercialConversationService(load_trial_settings())
        settings = self.engine.settings
        self.provider = provider or build_ai_provider(settings)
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

    def _authorize(self):
        permissions = PermissionService()
        if not (self.user and self.user.active and all(
            permissions.has_permission(self.user, "Inicio", action, "Pendientes")
            for action in ("ver", "modificar")
        )):
            raise PermissionError("Se requiere permiso para ver y modificar Pendientes.")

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
