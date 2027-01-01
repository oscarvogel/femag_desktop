"""WhatsApp controlado del agente comercial — #1125 etapa 2 (tramo B2).

Sin red real: gateway y proveedor de IA simulados. Cubre configuración segura
(off por defecto), allowlist, horario, límites, outbox idempotente, backoff,
polling entrante, dedupe, grupos, opt-out, pausa humana, estado de envíos y
métricas.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

NOW = datetime(2026, 12, 29, 15, 0, tzinfo=timezone.utc)  # 12:00 ART, martes
OUTSIDE_HOUR = datetime(2026, 12, 29, 1, 0, tzinfo=timezone.utc)  # 22:00 ART
SUNDAY_NOON = datetime(2026, 12, 27, 15, 0, tzinfo=timezone.utc)  # domingo ART


def _mkclient(
    name="Cliente WhatsApp",
    cuit="30700004001",
    *,
    phone="5493764000001",
    active=True,
):
    from app.models.masters import Client

    return Client.create(
        name=name,
        cuit=cuit,
        iva_condition="RI",
        active=active,
        lista_precios=1,
        descuento_porcentaje=0.0,
        whatsapp_phone=phone,
    )


def _mkproduct(name="Bolsas de fécula nativa"):
    from app.models.masters import Product, TipoIVA

    return Product.create(
        name=name,
        unit="bolsa",
        codigo="P-B2",
        precio_lista_1=15000.0,
        precio_neto_base=14000.0,
        costo_unitario=1000,
        tipo_iva=TipoIVA.iva_default(),
        peso_unitario_kg=25,
    )


def _mkop(client, product):
    from app.models.commercial_agent import CommercialOpportunity

    return CommercialOpportunity.create(
        opportunity_key=f"sin_recompra:{client.id}:{product.id}:2026-11-01",
        client_id=client.id,
        client_name=client.name,
        product_id=product.id,
        product_name=product.name,
        reason="sin_recompra",
        priority=10.0,
        status=CommercialOpportunity.STATUS_NEW,
        cutoff_date=date(2026, 11, 30),
        evidence={"repurchase_status": "sin_recompra"},
    )


def _settings(**overrides):
    from app.services.commercial_agent_context import CommercialAgentSettings

    base = dict(
        company_key="femag",
        instance_id="test",
        max_context_products=5,
        max_history_messages=10,
        ai_timeout_seconds=5.0,
        send_mode="pilot",
        allowlist=("5493764000001",),
        approval_required=False,
        gateway_base_url="https://gateway.test",
        gateway_api_key="secret-test",
        gateway_timeout_seconds=5.0,
        gateway_poll_limit=50,
        gateway_poll_max_pages=3,
        dispatch_limit=20,
        schedule_weekdays=(1, 2, 3, 4, 5),
        schedule_start="09:00",
        schedule_end="18:00",
        max_outbound_per_day=20,
        max_outbound_per_conversation_per_day=2,
        max_send_attempts=3,
        retry_backoff_seconds=60,
        max_retry_backoff_seconds=3600,
    )
    base.update(overrides)
    return CommercialAgentSettings(**base)


def _mkconversation(client, *, status=None, key_instance="test"):
    from app.models.commercial_agent import CommercialConversation

    return CommercialConversation.create(
        conversation_key=f"femag:{key_instance}:{client.id}",
        company_key="femag",
        instance_id=key_instance,
        client_id=client.id,
        client_name=client.name,
        client_phone=client.whatsapp_phone,
        status=status or CommercialConversation.STATUS_OPEN,
    )


def _mkdraft(conversation, body="Hola, soy la asistente comercial de Gabriela en FEMAG.", seq=1):
    from app.models.commercial_agent import CommercialMessage

    return CommercialMessage.create(
        conversation=conversation,
        direction=CommercialMessage.DIRECTION_OUTBOUND,
        role=CommercialMessage.ROLE_ASSISTANT,
        body=body,
        seq=seq,
        status=CommercialMessage.STATUS_DRAFT,
        dedupe_key=f"out:{conversation.conversation_key}:{seq}",
        payload={"objetivo": "primer_contacto"},
    )


def _reply(**overrides):
    payload = {
        "schema_version": 1,
        "accion": "responder",
        "mensaje": "Hola, soy la asistente comercial de Gabriela en FEMAG. ¿Le paso el precio vigente?",
        "motivo_escalamiento": None,
        "detalle_escalamiento": None,
        "senales": [],
        "hechos_usados": ["productos.0.precio_unitario_neto"],
    }
    payload.update(overrides)
    return payload


def _provider(*responses):
    from ai_provider_fakes import FakeProvider

    return FakeProvider(list(responses))


class FakeGateway:
    """Gateway simulado: registra llamadas y permite programar respuestas."""

    configured = True

    def __init__(
        self, *, send_results=None, inbound_pages=None, get_results=None, media=None
    ):
        self.sent: list[dict] = []
        self.list_calls: list[dict] = []
        self.get_calls: list[str] = []
        self.download_calls: list[str] = []
        self.send_results = list(send_results or [])
        self.inbound_pages = list(inbound_pages or [])
        self.get_results = dict(get_results or {})
        self.media = dict(media or {})

    def download_media(self, message_id):
        """Descarga simulada: ``media[id]`` es ``(bytes, content_type)`` o excepción."""

        from app.services.whatsapp_api_client import WhatsAppApiError

        self.download_calls.append(message_id)
        entry = self.media.get(message_id)
        if isinstance(entry, Exception):
            raise entry
        if entry is None:
            raise WhatsAppApiError(
                "Multimedia persistida inexistente.", status_code=404
            )
        return entry

    def send_text(self, *, phone, message, external_ref=None):
        self.sent.append(
            {"phone": phone, "message": message, "external_ref": external_ref}
        )
        if self.send_results:
            result = self.send_results.pop(0)
            if isinstance(result, Exception):
                raise result
            return result
        return {"messageId": f"GW-{len(self.sent)}", "status": "queued"}

    def list_inbound(self, *, from_iso=None, cursor=None, limit=None):
        self.list_calls.append(
            {"from_iso": from_iso, "cursor": cursor, "limit": limit}
        )
        if not self.inbound_pages:
            return [], {"hasMore": False}
        index = 0
        if cursor:
            try:
                index = int(str(cursor).split("-")[-1])
            except ValueError:
                index = 0
        if index >= len(self.inbound_pages):
            return [], {"hasMore": False}
        data, pagination = self.inbound_pages[index]
        return list(data), dict(pagination)

    def get_message(self, message_id):
        self.get_calls.append(message_id)
        result = self.get_results.get(message_id)
        if isinstance(result, Exception):
            raise result
        return dict(result or {})


def _messaging(settings, *, gateway=None, ai_provider=None, transcription_provider=None):
    from app.services.commercial_agent_messaging import CommercialMessagingService

    return CommercialMessagingService(
        settings,
        gateway=gateway or FakeGateway(),
        ai_provider=ai_provider,
        transcription_provider=transcription_provider,
    )


# ---------------------------------------------------------------------------
# Configuración
# ---------------------------------------------------------------------------


def test_settings_por_defecto_apagado():
    from app.services.commercial_agent_context import CommercialAgentSettings

    settings = CommercialAgentSettings.from_env({})
    assert settings.send_mode == "off"
    assert settings.allowlist == ()
    assert settings.kill_switch is False
    assert settings.gateway_enabled is False
    assert settings.max_send_attempts == 3
    assert settings.schedule_weekdays == (1, 2, 3, 4, 5)


def test_settings_parsea_pilot_allowlist_gateway_y_horario():
    from app.services.commercial_agent_context import CommercialAgentSettings

    env = {
        "FEMAG_COMMERCIAL_AGENT_INSTANCE_ID": "dante",
        "FEMAG_COMMERCIAL_AGENT_SEND_MODE": "PILOT",
        "FEMAG_COMMERCIAL_AGENT_ALLOWLIST": "+5493764000001, 5493764000002;5493764000003",
        "FEMAG_COMMERCIAL_AGENT_GATEWAY_BASE_URL": "https://gw.example/api/",
        "FEMAG_COMMERCIAL_AGENT_GATEWAY_API_KEY": "k",
        "FEMAG_COMMERCIAL_AGENT_SCHEDULE_WEEKDAYS": "1,3,5,9,x",
        "FEMAG_COMMERCIAL_AGENT_MAX_OUTBOUND_PER_DAY": "7",
        "FEMAG_COMMERCIAL_AGENT_MAX_OUTBOUND_PER_CONVERSATION_PER_DAY": "1",
        "FEMAG_COMMERCIAL_AGENT_GATEWAY_POLL_LIMIT": "5000",
        "FEMAG_COMMERCIAL_AGENT_RETRY_BACKOFF_SECONDS": "30",
    }
    settings = CommercialAgentSettings.from_env(env)
    assert settings.send_mode == "pilot"
    assert settings.allowlist == (
        "+5493764000001",
        "5493764000002",
        "5493764000003",
    )
    assert settings.gateway_base_url == "https://gw.example/api"
    assert settings.gateway_api_key == "k"
    assert settings.gateway_enabled is True
    assert settings.schedule_weekdays == (1, 3, 5)
    assert settings.max_outbound_per_day == 7
    assert settings.max_outbound_per_conversation_per_day == 1
    assert settings.gateway_poll_limit == 1000
    assert settings.retry_backoff_seconds == 30


def test_settings_modo_invalido_y_kill_switch_apagan():
    from app.services.commercial_agent_context import CommercialAgentSettings

    invalid = CommercialAgentSettings.from_env(
        {"FEMAG_COMMERCIAL_AGENT_SEND_MODE": "produccion"}
    )
    assert invalid.send_mode == "off"

    killed = CommercialAgentSettings.from_env(
        {
            "FEMAG_COMMERCIAL_AGENT_SEND_MODE": "pilot",
            "FEMAG_COMMERCIAL_AGENT_KILL_SWITCH": "1",
            "FEMAG_COMMERCIAL_AGENT_INSTANCE_ID": "test",
            "FEMAG_COMMERCIAL_AGENT_GATEWAY_BASE_URL": "https://gw.test",
            "FEMAG_COMMERCIAL_AGENT_GATEWAY_API_KEY": "k",
            "FEMAG_COMMERCIAL_AGENT_ALLOWLIST": "5493764000001",
        }
    )
    assert killed.kill_switch is True
    assert killed.send_mode == "off"
    assert killed.gateway_enabled is False


# ---------------------------------------------------------------------------
# Outbox y política de envío
# ---------------------------------------------------------------------------


def test_modo_off_no_envia_ni_toca_el_borrador(db):
    from app.models.commercial_agent import CommercialMessage

    client = _mkclient()
    conversation = _mkconversation(
        client, status="borrador"
    )
    message = _mkdraft(conversation)
    gateway = FakeGateway()
    result = _messaging(_settings(send_mode="off"), gateway=gateway).dispatch_outbox(
        now=NOW
    )
    assert result["estado"] == "apagado"
    assert result["enviados"] == 0
    assert gateway.sent == []
    message = CommercialMessage.get_by_id(message.id)
    assert message.status == CommercialMessage.STATUS_DRAFT
    assert message.attempts == 0


def test_kill_switch_apaga_aunque_el_modo_sea_pilot(db):
    client = _mkclient()
    conversation = _mkconversation(client, status="borrador")
    _mkdraft(conversation)
    gateway = FakeGateway()
    result = _messaging(
        _settings(send_mode="pilot", kill_switch=True), gateway=gateway
    ).dispatch_outbox(now=NOW)
    assert result["estado"] == "apagado"
    assert gateway.sent == []


def test_pilot_sin_gateway_configurado_no_envia(db):
    client = _mkclient()
    conversation = _mkconversation(client, status="borrador")
    message = _mkdraft(conversation)
    gateway = FakeGateway()
    result = _messaging(
        _settings(gateway_base_url="", gateway_api_key=""),
        gateway=gateway,
    ).dispatch_outbox(now=NOW)
    assert result["estado"] == "gateway_no_configurado"
    assert gateway.sent == []
    assert message.status == "borrador"


def test_pilot_allowlist_vacia_no_envia(db):
    client = _mkclient()
    conversation = _mkconversation(client, status="borrador")
    _mkdraft(conversation)
    gateway = FakeGateway()
    result = _messaging(_settings(allowlist=()), gateway=gateway).dispatch_outbox(
        now=NOW
    )
    assert result["estado"] == "allowlist_vacia"
    assert gateway.sent == []


def test_pilot_envia_borrador_allowlisted_y_abre_conversacion(db):
    from app.models.audit import AuditLog
    from app.models.commercial_agent import CommercialConversation, CommercialMessage

    client = _mkclient()
    conversation = _mkconversation(client, status="borrador")
    message = _mkdraft(conversation)
    gateway = FakeGateway()
    service = _messaging(_settings(), gateway=gateway)

    result = service.dispatch_outbox(now=NOW)

    assert result["estado"] == "ok"
    assert result["enviados"] == 1
    assert len(gateway.sent) == 1
    sent = gateway.sent[0]
    assert sent["phone"] == "5493764000001"
    assert sent["message"].startswith("Hola")
    assert sent["external_ref"] == f"commercial:{message.dedupe_key}"

    message = CommercialMessage.get_by_id(message.id)
    assert message.status == CommercialMessage.STATUS_QUEUED
    assert message.attempts == 1
    assert message.gateway_message_id == "GW-1"
    assert message.sent_at is not None
    assert message.external_ref == f"commercial:{message.dedupe_key}"
    conversation = CommercialConversation.get_by_id(conversation.id)
    assert conversation.status == CommercialConversation.STATUS_OPEN
    assert conversation.last_outbound_at is not None
    audit = AuditLog.select().where(AuditLog.action == "envío WhatsApp").first()
    assert audit is not None
    assert audit.module == "Agente comercial"

    # Ya enviado: un segundo ciclo no lo vuelve a mandar.
    again = service.dispatch_outbox(now=NOW)
    assert again["enviados"] == 0
    assert len(gateway.sent) == 1


def test_pilot_omite_cliente_fuera_de_allowlist(db):
    from app.models.commercial_agent import CommercialMessage

    client = _mkclient(phone="5493764000999")
    conversation = _mkconversation(client, status="borrador")
    message = _mkdraft(conversation)
    gateway = FakeGateway()
    result = _messaging(_settings(), gateway=gateway).dispatch_outbox(now=NOW)
    assert result["enviados"] == 0
    assert result["omitidos"][0]["motivo"] == "fuera_de_allowlist"
    assert gateway.sent == []
    assert CommercialMessage.get_by_id(message.id).status == "borrador"


def test_dry_run_no_escribe_ni_llama_al_gateway(db):
    from app.models.commercial_agent import CommercialMessage

    client = _mkclient()
    conversation = _mkconversation(client, status="borrador")
    message = _mkdraft(conversation)
    gateway = FakeGateway()
    result = _messaging(_settings(), gateway=gateway).dispatch_outbox(
        now=NOW, dry_run=True
    )
    assert result["modo"] == "dry_run"
    assert result["estado"] == "simulacion"
    assert result["enviados"] == 0
    assert result["acciones"][0]["accion"] == "enviaria"
    assert gateway.sent == []
    message = CommercialMessage.get_by_id(message.id)
    assert message.status == "borrador"
    assert message.attempts == 0
    assert message.external_ref is None


def test_fuera_de_horario_no_envia(db):
    client = _mkclient()
    conversation = _mkconversation(client, status="borrador")
    _mkdraft(conversation)
    gateway = FakeGateway()
    service = _messaging(_settings(), gateway=gateway)

    result = service.dispatch_outbox(now=OUTSIDE_HOUR)
    assert result["enviados"] == 0
    assert result["omitidos"][0]["motivo"] == "fuera_de_horario"

    # Domingo 12:00 ART tampoco es día hábil configurado (lun-vie).
    result = service.dispatch_outbox(now=SUNDAY_NOON)
    assert result["enviados"] == 0
    assert result["omitidos"][0]["motivo"] == "fuera_de_horario"
    assert gateway.sent == []


def test_limite_por_conversacion(db):
    from app.models.commercial_agent import CommercialMessage

    client = _mkclient()
    conversation = _mkconversation(client, status="abierta")
    first = _mkdraft(conversation, body="Primero", seq=1)
    second = _mkdraft(conversation, body="Segundo", seq=2)
    gateway = FakeGateway()
    result = _messaging(
        _settings(max_outbound_per_conversation_per_day=1), gateway=gateway
    ).dispatch_outbox(now=NOW)
    assert result["enviados"] == 1
    assert CommercialMessage.get_by_id(first.id).status == "encolado"
    assert CommercialMessage.get_by_id(second.id).status == "borrador"
    assert any(item["motivo"] == "limite_conversacion" for item in result["omitidos"])


def test_limite_diario_global(db):
    from app.models.commercial_agent import CommercialMessage

    first_client = _mkclient(phone="5493764000001", cuit="30700004001")
    second_client = _mkclient(
        name="Cliente Dos", phone="5493764000002", cuit="30700004002"
    )
    first_conv = _mkconversation(first_client, status="borrador")
    second_conv = _mkconversation(second_client, status="borrador")
    first = _mkdraft(first_conv)
    second = _mkdraft(second_conv)
    gateway = FakeGateway()
    result = _messaging(
        _settings(
            allowlist=("5493764000001", "5493764000002"),
            max_outbound_per_day=1,
        ),
        gateway=gateway,
    ).dispatch_outbox(now=NOW)
    assert result["enviados"] == 1
    assert len(gateway.sent) == 1
    assert CommercialMessage.get_by_id(first.id).status == "encolado"
    assert CommercialMessage.get_by_id(second.id).status == "borrador"
    assert any(item["motivo"] == "limite_diario" for item in result["omitidos"])


def test_send_message_id_especifico(db):
    from app.models.commercial_agent import CommercialMessage

    client = _mkclient()
    conversation = _mkconversation(client, status="abierta")
    first = _mkdraft(conversation, body="Primero", seq=1)
    second = _mkdraft(conversation, body="Segundo", seq=2)
    gateway = FakeGateway()
    result = _messaging(_settings(), gateway=gateway).dispatch_outbox(
        now=NOW, message_id=second.id
    )
    assert result["enviados"] == 1
    assert len(gateway.sent) == 1
    assert CommercialMessage.get_by_id(first.id).status == "borrador"
    assert CommercialMessage.get_by_id(second.id).status == "encolado"


def test_reintento_con_backoff_y_luego_exito(db):
    from app.models.commercial_agent import CommercialMessage
    from app.services.whatsapp_api_client import WhatsAppApiError

    client = _mkclient()
    conversation = _mkconversation(client, status="borrador")
    message = _mkdraft(conversation)
    gateway = FakeGateway(
        send_results=[
            WhatsAppApiError("gateway caído", status_code=503),
            {"messageId": "GW-OK", "status": "queued"},
        ]
    )
    service = _messaging(
        _settings(retry_backoff_seconds=60, max_send_attempts=3), gateway=gateway
    )

    first = service.dispatch_outbox(now=NOW)
    assert first["enviados"] == 0
    assert first["fallidos"][0]["resultado"] == "reintento"
    message = CommercialMessage.get_by_id(message.id)
    assert message.status == CommercialMessage.STATUS_PENDING
    assert message.attempts == 1
    assert message.next_retry_at is not None
    assert message.error == "gateway caído"
    assert message.failed_at is None

    # Antes del vencimiento del backoff no se reintenta.
    early = service.dispatch_outbox(now=NOW + timedelta(seconds=30))
    assert early["enviados"] == 0
    assert len(gateway.sent) == 1

    retry = service.dispatch_outbox(now=NOW + timedelta(seconds=61))
    assert retry["enviados"] == 1
    assert len(gateway.sent) == 2
    message = CommercialMessage.get_by_id(message.id)
    assert message.status == CommercialMessage.STATUS_QUEUED
    assert message.attempts == 2
    assert message.gateway_message_id == "GW-OK"
    assert message.sent_at is not None
    assert message.next_retry_at is None
    assert message.error is None
    # El external_ref es el mismo en ambos intentos (idempotencia).
    assert gateway.sent[0]["external_ref"] == gateway.sent[1]["external_ref"]


def test_error_400_es_fallido_sin_reintento(db):
    from app.models.commercial_agent import CommercialMessage
    from app.services.whatsapp_api_client import WhatsAppApiError

    client = _mkclient()
    conversation = _mkconversation(client, status="borrador")
    message = _mkdraft(conversation)
    gateway = FakeGateway(
        send_results=[WhatsAppApiError("número inválido", status_code=400)]
    )
    service = _messaging(_settings(), gateway=gateway)
    result = service.dispatch_outbox(now=NOW)
    assert result["enviados"] == 0
    assert result["fallidos"][0]["resultado"] == "fallido"
    message = CommercialMessage.get_by_id(message.id)
    assert message.status == CommercialMessage.STATUS_FAILED
    assert message.failed_at is not None
    assert message.next_retry_at is None
    assert message.attempts == 1
    again = service.dispatch_outbox(now=NOW + timedelta(hours=1))
    assert again["enviados"] == 0
    assert len(gateway.sent) == 1


def test_se_agotan_los_intentos_y_queda_fallido(db):
    from app.models.commercial_agent import CommercialMessage
    from app.services.whatsapp_api_client import WhatsAppApiError

    client = _mkclient()
    conversation = _mkconversation(client, status="borrador")
    message = _mkdraft(conversation)
    gateway = FakeGateway(
        send_results=[
            WhatsAppApiError("caído 1", status_code=503),
            WhatsAppApiError("caído 2", status_code=503),
            WhatsAppApiError("caído 3", status_code=503),
        ]
    )
    service = _messaging(
        _settings(max_send_attempts=3, retry_backoff_seconds=60), gateway=gateway
    )
    service.dispatch_outbox(now=NOW)
    service.dispatch_outbox(now=NOW + timedelta(seconds=61))
    third = service.dispatch_outbox(now=NOW + timedelta(seconds=61 + 120 + 1))
    assert third["fallidos"][0]["resultado"] == "fallido"
    message = CommercialMessage.get_by_id(message.id)
    assert message.status == CommercialMessage.STATUS_FAILED
    assert message.attempts == 3
    assert message.next_retry_at is None
    assert len(gateway.sent) == 3


def test_pausa_humana_bloquea_y_resume_habilita(db):
    from app.models.audit import AuditLog
    from app.models.commercial_agent import CommercialConversation, CommercialMessage

    client = _mkclient()
    conversation = _mkconversation(client, status="borrador")
    message = _mkdraft(conversation)
    gateway = FakeGateway()
    service = _messaging(_settings(), gateway=gateway)

    paused = service.pause_conversation(
        conversation_id=conversation.id, by="Dante", note="hablar con el cliente"
    )
    assert paused["estado"] == "pausada_humano"
    row = CommercialConversation.get_by_id(conversation.id)
    assert row.status == "pausada_humano"
    assert row.human_taker == "Dante"
    assert row.human_taken_at is not None
    assert AuditLog.select().where(AuditLog.action == "pausa humana").count() == 1

    blocked = service.dispatch_outbox(now=NOW)
    assert blocked["enviados"] == 0
    assert blocked["omitidos"][0]["motivo"] == "conversacion_pausada_humano"
    assert gateway.sent == []

    resumed = service.resume_conversation(conversation_id=conversation.id, by="Dante")
    assert resumed["estado"] == "abierta"
    sent = service.dispatch_outbox(now=NOW)
    assert sent["enviados"] == 1
    assert CommercialMessage.get_by_id(message.id).status == "encolado"


def test_resume_no_reactiva_opt_out(db):
    from app.models.commercial_agent import CommercialConversation

    client = _mkclient()
    conversation = _mkconversation(
        client, status=CommercialConversation.STATUS_OPT_OUT
    )
    result = _messaging(_settings(), gateway=FakeGateway()).resume_conversation(
        conversation_id=conversation.id
    )
    assert result["estado"] == "omitida"
    assert result["motivo"] == "conversacion_opt_out"
    assert CommercialConversation.get_by_id(conversation.id).status == "opt_out"


def test_conversacion_escalada_no_envia(db):
    from app.models.commercial_agent import CommercialConversation

    client = _mkclient()
    conversation = _mkconversation(
        client, status=CommercialConversation.STATUS_ESCALATED
    )
    _mkdraft(conversation)
    gateway = FakeGateway()
    result = _messaging(_settings(), gateway=gateway).dispatch_outbox(now=NOW)
    assert result["enviados"] == 0
    assert result["omitidos"][0]["motivo"] == "conversacion_escalada"
    assert gateway.sent == []


def test_flujo_completo_borrador_b1_se_envia_en_pilot(db):
    from app.models.commercial_agent import CommercialConversation
    from app.services.commercial_conversation_service import (
        CommercialConversationService,
    )

    client = _mkclient()
    product = _mkproduct()
    opp = _mkop(client, product)
    settings = _settings()
    draft = CommercialConversationService(settings).draft_first_contact(
        opportunity_id=opp.id,
        save=True,
        provider=_provider(_reply()),
        as_of=date(2026, 11, 30),
    )
    assert draft["estado"] == "ok"
    conversation = CommercialConversation.get_by_id(draft["conversacion_id"])
    assert conversation.status == "borrador"

    gateway = FakeGateway()
    result = _messaging(settings, gateway=gateway).dispatch_outbox(now=NOW)
    assert result["enviados"] == 1
    conversation = CommercialConversation.get_by_id(conversation.id)
    assert conversation.status == CommercialConversation.STATUS_OPEN
    assert gateway.sent[0]["message"] == draft["mensaje"]


# ---------------------------------------------------------------------------
# Polling entrante
# ---------------------------------------------------------------------------


def _inbound(
    item_id="GW-IN-1",
    *,
    phone="5493764000001",
    text="¿Me pasás el precio?",
    created_at="2026-12-29T15:05:00.000Z",
    **extra,
):
    payload = {
        "id": item_id,
        "direction": "inbound",
        "instanceId": "test",
        "isGroup": False,
        "senderPhone": phone,
        "senderJid": "999@lid",
        "message": text,
        "createdAt": created_at,
    }
    payload.update(extra)
    return payload


def _audio_inbound(
    item_id="GW-PTT-1",
    *,
    created_at="2026-12-29T15:05:00.000Z",
    **extra,
):
    """Audio/PTT como lo serializa el gateway: media sin campo ``message``."""

    item = _inbound(
        item_id,
        created_at=created_at,
        type="media",
        mediaType="audio",
        mimeType="audio/ogg",
        status="received",
        **extra,
    )
    item.pop("message", None)
    return item


def _media_inbound(
    item_id,
    *,
    media_type="image",
    mime_type="image/jpeg",
    caption=None,
    created_at="2026-12-29T15:05:00.000Z",
    **extra,
):
    """Imagen/documento entrante sin ``message``; el texto va en ``caption``."""

    item = _inbound(
        item_id,
        text="",
        created_at=created_at,
        type="media",
        mediaType=media_type,
        mimeType=mime_type,
        status="received",
    )
    item.pop("message", None)
    if caption is not None:
        item["caption"] = caption
    item.update(extra)
    return item


def test_poll_procesa_entrante_de_conversacion_abierta(db):
    from app.models.commercial_agent import (
        CommercialGatewayCheckpoint,
        CommercialMessage,
        CommercialSignal,
    )

    client = _mkclient()
    conversation = _mkconversation(client, status="abierta")
    gateway = FakeGateway(
        inbound_pages=[
            (
                [
                    _inbound("GW-IN-1"),
                    _inbound("GW-GROUP", isGroup=True, chatJid="123@g.us"),
                    _inbound("GW-NOPHONE", phone=None),
                    _inbound("GW-NOTEXT", text=""),
                    _inbound("GW-UNKNOWN", phone="5493764000999"),
                ],
                {"hasMore": False},
            )
        ]
    )
    provider = _provider(_reply())
    service = _messaging(_settings(), gateway=gateway, ai_provider=provider)

    result = service.poll_inbound(now=NOW)

    assert result["estado"] == "ok"
    assert result["leidos"] == 5
    assert result["procesados"] == 1
    assert result["respuestas"] == 1
    motivos = {item["id"]: item["motivo"] for item in result["omitidos"]}
    assert motivos["GW-GROUP"] == "grupo"
    assert motivos["GW-NOPHONE"] == "sin_telefono"
    assert motivos["GW-NOTEXT"] == "sin_texto"
    assert motivos["GW-UNKNOWN"] == "cliente_desconocido"

    inbound = CommercialMessage.select().where(
        CommercialMessage.dedupe_key == "gw:GW-IN-1"
    ).first()
    assert inbound is not None
    assert inbound.direction == "inbound"
    assert inbound.role == "cliente"
    assert inbound.body == "¿Me pasás el precio?"
    assert inbound.gateway_message_id == "GW-IN-1"
    outbound = (
        CommercialMessage.select()
        .where(CommercialMessage.direction == "outbound")
        .first()
    )
    assert outbound is not None
    assert outbound.status == "borrador"
    assert outbound.seq > inbound.seq
    conversation = conversation.__class__.get_by_id(conversation.id)
    assert conversation.last_inbound_at is not None
    # El proveedor se llamó una sola vez (grupo/sin teléfono/sin texto no).
    assert provider.calls == 1
    assert CommercialSignal.select().count() == 0
    checkpoint = CommercialGatewayCheckpoint.get_or_none()
    assert checkpoint is not None
    assert result["checkpoint_actualizado"] is True

    # Segundo poll: el gateway devuelve lo mismo; se deduplica por id.
    second = service.poll_inbound(now=NOW)
    assert second["procesados"] == 0
    assert second["duplicados"] == 1
    assert provider.calls == 1
    assert CommercialMessage.select().count() == 2
    assert gateway.list_calls[1]["from_iso"] is not None


def test_poll_ignora_grupo_y_no_deriva_telefono_desde_lid(db):
    from app.models.commercial_agent import CommercialGatewayCheckpoint, CommercialMessage

    _mkclient()
    gateway = FakeGateway(
        inbound_pages=[
            (
                [
                    _inbound(
                        "GW-LID",
                        phone=None,
                        senderJid="5493764000001@lid",
                        createdAt="2026-12-29T15:05:00.000Z",
                    ),
                    _inbound(
                        "GW-GRUPO",
                        isGroup=True,
                        chatJid="1203@g.us",
                        createdAt="2026-12-29T15:06:00.000Z",
                    ),
                ],
                {"hasMore": False},
            )
        ]
    )
    provider = _provider()
    result = _messaging(
        _settings(), gateway=gateway, ai_provider=provider
    ).poll_inbound(now=NOW)
    assert result["procesados"] == 0
    assert result["respuestas"] == 0
    assert provider.calls == 0
    assert CommercialMessage.select().count() == 0
    motivos = {item["id"]: item["motivo"] for item in result["omitidos"]}
    assert motivos["GW-LID"] == "sin_telefono"
    assert motivos["GW-GRUPO"] == "grupo"
    checkpoint = CommercialGatewayCheckpoint.get_or_none()
    assert checkpoint is not None
    assert checkpoint.last_message_id == "GW-GRUPO"


def test_poll_opt_out_no_llama_ia(db):
    from app.models.commercial_agent import CommercialConversation, CommercialSignal

    client = _mkclient()
    conversation = _mkconversation(client, status="abierta")
    gateway = FakeGateway(
        inbound_pages=[([_inbound("GW-STOP", text="STOP")], {"hasMore": False})]
    )
    provider = _provider()
    result = _messaging(
        _settings(), gateway=gateway, ai_provider=provider
    ).poll_inbound(now=NOW)
    assert result["opt_out"] == 1
    assert result["respuestas"] == 0
    assert provider.calls == 0
    assert (
        CommercialConversation.get_by_id(conversation.id).status == "opt_out"
    )
    assert (
        CommercialSignal.select().where(CommercialSignal.kind == "opt_out").count()
        == 1
    )


def test_poll_dry_run_no_escribe_ni_llama_ia(db):
    from app.models.commercial_agent import CommercialGatewayCheckpoint, CommercialMessage

    client = _mkclient()
    _mkconversation(client, status="abierta")
    gateway = FakeGateway(
        inbound_pages=[([_inbound("GW-DRY")], {"hasMore": False})]
    )
    provider = _provider()
    result = _messaging(
        _settings(), gateway=gateway, ai_provider=provider
    ).poll_inbound(now=NOW, dry_run=True)
    assert result["modo"] == "simulacion"
    assert result["procesaria"][0]["id"] == "GW-DRY"
    assert provider.calls == 0
    assert CommercialMessage.select().count() == 0
    assert CommercialGatewayCheckpoint.select().count() == 0


def test_poll_conversacion_en_borrador_se_omite(db):
    from app.models.commercial_agent import CommercialMessage

    client = _mkclient()
    _mkconversation(client, status="borrador")
    gateway = FakeGateway(
        inbound_pages=[([_inbound("GW-BORR")], {"hasMore": False})]
    )
    provider = _provider()
    result = _messaging(
        _settings(), gateway=gateway, ai_provider=provider
    ).poll_inbound(now=NOW)
    assert result["procesados"] == 0
    assert result["omitidos"][0]["motivo"] == "conversacion_borrador"
    assert provider.calls == 0
    assert CommercialMessage.select().count() == 0


def test_poll_sin_conversacion_se_omite(db):
    from app.models.commercial_agent import CommercialMessage

    _mkclient()
    gateway = FakeGateway(
        inbound_pages=[([_inbound("GW-SINCONV")], {"hasMore": False})]
    )
    provider = _provider()
    result = _messaging(
        _settings(), gateway=gateway, ai_provider=provider
    ).poll_inbound(now=NOW)
    assert result["procesados"] == 0
    assert result["omitidos"][0]["motivo"] == "sin_conversacion"
    assert provider.calls == 0
    assert CommercialMessage.select().count() == 0


def test_poll_pagina_con_cursor(db):
    client = _mkclient()
    _mkconversation(client, status="abierta")
    first_page = [_inbound("GW-P1", text="Hola")]
    second_page = [
        _inbound(
            "GW-P2",
            text="¿Precio?",
            createdAt="2026-12-29T15:04:00.000Z",
        )
    ]
    gateway = FakeGateway(
        inbound_pages=[
            (first_page, {"hasMore": True, "nextCursor": "cursor-1"}),
            (second_page, {"hasMore": False}),
        ]
    )
    provider = _provider(_reply(), _reply())
    result = _messaging(
        _settings(), gateway=gateway, ai_provider=provider
    ).poll_inbound(now=NOW)
    assert result["paginas"] == 2
    assert gateway.list_calls[0]["cursor"] is None
    assert gateway.list_calls[1]["cursor"] == "cursor-1"
    assert result["respuestas"] == 2
    assert provider.calls == 2


def test_poll_sin_gateway_configurado(db):
    result = _messaging(_settings(gateway_base_url=""), gateway=FakeGateway()).poll_inbound(
        now=NOW
    )
    assert result["estado"] == "gateway_no_configurado"


def test_poll_error_del_gateway_no_escribe_checkpoint(db):
    from app.models.commercial_agent import CommercialGatewayCheckpoint
    from app.services.whatsapp_api_client import WhatsAppApiError

    class BrokenGateway(FakeGateway):
        def list_inbound(self, **kwargs):
            raise WhatsAppApiError("gateway caído", status_code=502)

    result = _messaging(_settings(), gateway=BrokenGateway()).poll_inbound(now=NOW)
    assert result["estado"] == "error_gateway"
    assert result["leidos"] == 0
    assert CommercialGatewayCheckpoint.select().count() == 0


# ---------------------------------------------------------------------------
# Estado de envíos
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Notas de voz y multimedia entrante (#1145)
# ---------------------------------------------------------------------------


def test_poll_audio_se_transcribe_y_responde(db):
    from app.models.commercial_agent import (
        CommercialGatewayCheckpoint,
        CommercialMessage,
    )
    from test_issue_1145_transcripcion_audio import FakeTranscriptionProvider

    client = _mkclient()
    conversation = _mkconversation(client, status="abierta")
    gateway = FakeGateway(
        inbound_pages=[([_audio_inbound("GW-PTT-1")], {"hasMore": False})],
        media={"GW-PTT-1": (b"OggS-audio", "audio/ogg")},
    )
    transcription = FakeTranscriptionProvider(["¿Me pasás el precio de la bolsa?"])
    provider = _provider(_reply())
    service = _messaging(
        _settings(
            transcribe_provider="openai_compatible",
            transcribe_api_key="clave-transcripcion",
        ),
        gateway=gateway,
        ai_provider=provider,
        transcription_provider=transcription,
    )

    result = service.poll_inbound(now=NOW)

    assert result["estado"] == "ok"
    assert result["leidos"] == 1
    assert result["procesados"] == 1
    assert result["respuestas"] == 1
    assert result["acuses_audio"] == 0
    assert result["omitidos"] == []
    assert result["errores"] == []
    assert gateway.download_calls == ["GW-PTT-1"]
    assert transcription.calls == 1
    assert transcription.audios[0]["mimetype"] == "audio/ogg"
    assert provider.calls == 1
    assert "¿Me pasás el precio de la bolsa?" in str(provider.requests[0].messages)

    inbound = (
        CommercialMessage.select()
        .where(CommercialMessage.dedupe_key == "gw:GW-PTT-1")
        .first()
    )
    assert inbound is not None
    assert inbound.direction == "inbound"
    assert inbound.role == "cliente"
    assert inbound.body == "¿Me pasás el precio de la bolsa?"
    assert inbound.payload["tipo"] == "audio"
    assert inbound.payload["media_type"] == "audio"
    assert inbound.payload["mime_type"] == "audio/ogg"
    assert inbound.payload["transcripcion"]["proveedor"] == "fake-transcription"
    assert inbound.payload["transcripcion"]["modelo"] == "whisper-fake"
    outbound = (
        CommercialMessage.select()
        .where(CommercialMessage.direction == "outbound")
        .first()
    )
    assert outbound is not None
    assert outbound.status == "borrador"
    assert outbound.seq > inbound.seq
    assert outbound.body == (
        "Hola, soy la asistente comercial de Gabriela en FEMAG. "
        "¿Le paso el precio vigente?"
    )
    conversation = conversation.__class__.get_by_id(conversation.id)
    assert conversation.last_inbound_at is not None
    checkpoint = CommercialGatewayCheckpoint.get_or_none()
    assert checkpoint is not None
    assert checkpoint.last_message_id == "GW-PTT-1"

    # Segundo poll con el mismo audio: deduplica sin volver a transcribir.
    second = service.poll_inbound(now=NOW)
    assert second["duplicados"] == 1
    assert transcription.calls == 1
    assert provider.calls == 1
    assert CommercialMessage.select().count() == 2


def test_poll_audio_sin_transcripcion_configurada_responde_acuse(db):
    from app.models.commercial_agent import CommercialMessage
    from app.services.commercial_conversation_service import (
        AUDIO_ACK_TEXT,
        AUDIO_UNTRANSCRIBED_BODY,
    )

    client = _mkclient()
    conversation = _mkconversation(client, status="abierta")
    gateway = FakeGateway(
        inbound_pages=[([_audio_inbound("GW-PTT-2")], {"hasMore": False})]
    )
    provider = _provider()
    service = _messaging(_settings(), gateway=gateway, ai_provider=provider)

    result = service.poll_inbound(now=NOW)

    assert result["procesados"] == 1
    assert result["acuses_audio"] == 1
    assert result["respuestas"] == 0
    assert result["errores"] == []
    assert result["omitidos"] == []
    assert provider.calls == 0
    assert gateway.download_calls == []
    inbound = (
        CommercialMessage.select()
        .where(CommercialMessage.dedupe_key == "gw:GW-PTT-2")
        .first()
    )
    assert inbound is not None
    assert inbound.body == AUDIO_UNTRANSCRIBED_BODY
    assert inbound.payload["tipo"] == "audio"
    assert inbound.payload["media_type"] == "audio"
    assert inbound.payload["transcripcion"]["estado"] == "deshabilitada"
    assert inbound.payload["transcripcion"]["error"] is None
    outbound = (
        CommercialMessage.select()
        .where(CommercialMessage.direction == "outbound")
        .first()
    )
    assert outbound is not None
    assert outbound.body == AUDIO_ACK_TEXT
    assert outbound.status == "borrador"
    assert outbound.payload["objetivo"] == "acuse_audio"
    assert outbound.payload["motivo"] == "transcripcion_deshabilitada"
    assert outbound.seq > inbound.seq
    conversation = conversation.__class__.get_by_id(conversation.id)
    assert conversation.last_inbound_at is not None

    # El acuse sale por el outbox en pilot respetando allowlist.
    dispatched = service.dispatch_outbox(now=NOW)
    assert dispatched["enviados"] == 1
    assert gateway.sent[0]["phone"] == "5493764000001"
    assert gateway.sent[0]["message"] == AUDIO_ACK_TEXT


def test_poll_audio_repetido_solo_un_acuse_por_dia(db):
    from app.models.commercial_agent import CommercialMessage
    from app.services.commercial_conversation_service import AUDIO_ACK_TEXT

    client = _mkclient()
    _mkconversation(client, status="abierta")
    gateway = FakeGateway(
        inbound_pages=[
            (
                [
                    _audio_inbound("GW-PTT-3", created_at="2026-12-29T15:05:00.000Z"),
                    _audio_inbound("GW-PTT-4", created_at="2026-12-29T15:06:00.000Z"),
                ],
                {"hasMore": False},
            )
        ]
    )
    service = _messaging(_settings(), gateway=gateway, ai_provider=_provider())

    result = service.poll_inbound(now=NOW)

    assert result["acuses_audio"] == 1
    assert result["procesados"] == 1
    motivos = {item["id"]: item["motivo"] for item in result["omitidos"]}
    assert motivos == {"GW-PTT-4": "acuse_audio_ya_creado"}
    inbounds = list(
        CommercialMessage.select()
        .where(CommercialMessage.direction == "inbound")
        .order_by(CommercialMessage.seq)
    )
    assert [row.gateway_message_id for row in inbounds] == [
        "GW-PTT-3",
        "GW-PTT-4",
    ]
    outbounds = list(
        CommercialMessage.select().where(
            CommercialMessage.direction == "outbound"
        )
    )
    assert len(outbounds) == 1
    assert outbounds[0].body == AUDIO_ACK_TEXT


def test_poll_audio_transcripcion_caida_responde_acuse_y_registra_error(db):
    from app.models.commercial_agent import CommercialMessage
    from app.services.audio_transcription import TranscriptionConnectionError
    from test_issue_1145_transcripcion_audio import FakeTranscriptionProvider

    client = _mkclient()
    _mkconversation(client, status="abierta")
    gateway = FakeGateway(
        inbound_pages=[([_audio_inbound("GW-PTT-5")], {"hasMore": False})],
        media={"GW-PTT-5": (b"OggS-audio", "audio/ogg")},
    )
    transcription = FakeTranscriptionProvider(
        [TranscriptionConnectionError("sin red")]
    )
    provider = _provider()
    service = _messaging(
        _settings(
            transcribe_provider="openai_compatible",
            transcribe_api_key="clave",
        ),
        gateway=gateway,
        ai_provider=provider,
        transcription_provider=transcription,
    )

    result = service.poll_inbound(now=NOW)

    assert result["acuses_audio"] == 1
    assert result["respuestas"] == 0
    assert provider.calls == 0
    assert transcription.calls == 1
    assert result["errores"][0]["error"] == "transcripcion_fallida"
    assert result["errores"][0]["detalle"] == "sin_conexion"
    inbound = (
        CommercialMessage.select()
        .where(CommercialMessage.dedupe_key == "gw:GW-PTT-5")
        .first()
    )
    assert inbound.payload["transcripcion"]["estado"] == "error"
    assert inbound.payload["transcripcion"]["error"] == "sin_conexion"
    outbound = (
        CommercialMessage.select()
        .where(CommercialMessage.direction == "outbound")
        .first()
    )
    assert outbound is not None
    assert outbound.payload["objetivo"] == "acuse_audio"
    assert outbound.payload["motivo"] == "transcripcion_fallida:sin_conexion"


def test_poll_audio_descarga_media_fallida_responde_acuse(db):
    from app.models.commercial_agent import CommercialMessage
    from app.services.whatsapp_api_client import WhatsAppApiError
    from test_issue_1145_transcripcion_audio import FakeTranscriptionProvider

    client = _mkclient()
    _mkconversation(client, status="abierta")
    gateway = FakeGateway(
        inbound_pages=[([_audio_inbound("GW-PTT-6")], {"hasMore": False})],
        media={
            "GW-PTT-6": WhatsAppApiError(
                "Multimedia persistida inexistente.", status_code=404
            )
        },
    )
    transcription = FakeTranscriptionProvider(["no se debe transcribir"])
    service = _messaging(
        _settings(
            transcribe_provider="openai_compatible",
            transcribe_api_key="clave",
        ),
        gateway=gateway,
        ai_provider=_provider(),
        transcription_provider=transcription,
    )

    result = service.poll_inbound(now=NOW)

    assert result["acuses_audio"] == 1
    assert transcription.calls == 0
    assert result["errores"][0]["error"] == "transcripcion_fallida"
    assert result["errores"][0]["detalle"].startswith("descarga:")
    outbound = (
        CommercialMessage.select()
        .where(CommercialMessage.direction == "outbound")
        .first()
    )
    assert outbound is not None
    assert outbound.payload["motivo"].startswith("transcripcion_fallida:descarga:")


def test_poll_audio_conversacion_bloqueada_no_transcribe_ni_responde(db):
    from app.models.commercial_agent import CommercialMessage
    from test_issue_1145_transcripcion_audio import FakeTranscriptionProvider

    client = _mkclient()
    _mkconversation(client, status="pausada_humano")
    gateway = FakeGateway(
        inbound_pages=[([_audio_inbound("GW-PTT-7")], {"hasMore": False})],
        media={"GW-PTT-7": (b"OggS-audio", "audio/ogg")},
    )
    transcription = FakeTranscriptionProvider()
    provider = _provider()
    service = _messaging(
        _settings(
            transcribe_provider="openai_compatible",
            transcribe_api_key="clave",
        ),
        gateway=gateway,
        ai_provider=provider,
        transcription_provider=transcription,
    )

    result = service.poll_inbound(now=NOW)

    motivos = {item["id"]: item["motivo"] for item in result["omitidos"]}
    assert motivos["GW-PTT-7"] == "conversacion_pausada_humano"
    assert transcription.calls == 0
    assert gateway.download_calls == []
    assert provider.calls == 0
    assert CommercialMessage.select().count() == 0


def test_poll_audio_dry_run_no_descarga_ni_transcribe(db):
    from app.models.commercial_agent import (
        CommercialGatewayCheckpoint,
        CommercialMessage,
    )
    from test_issue_1145_transcripcion_audio import FakeTranscriptionProvider

    client = _mkclient()
    _mkconversation(client, status="abierta")
    gateway = FakeGateway(
        inbound_pages=[([_audio_inbound("GW-PTT-8")], {"hasMore": False})],
        media={"GW-PTT-8": (b"OggS-audio", "audio/ogg")},
    )
    transcription = FakeTranscriptionProvider()
    service = _messaging(
        _settings(
            transcribe_provider="openai_compatible",
            transcribe_api_key="clave",
        ),
        gateway=gateway,
        ai_provider=_provider(),
        transcription_provider=transcription,
    )

    result = service.poll_inbound(now=NOW, dry_run=True)

    assert result["modo"] == "simulacion"
    assert result["procesaria"][0]["id"] == "GW-PTT-8"
    assert result["procesaria"][0]["tipo"] == "audio"
    assert transcription.calls == 0
    assert gateway.download_calls == []
    assert CommercialMessage.select().count() == 0
    assert CommercialGatewayCheckpoint.select().count() == 0


def test_poll_imagen_con_caption_se_procesa_como_texto(db):
    from app.models.commercial_agent import CommercialMessage

    client = _mkclient()
    _mkconversation(client, status="abierta")
    gateway = FakeGateway(
        inbound_pages=[
            (
                [
                    _media_inbound(
                        "GW-IMG-1",
                        media_type="image",
                        mime_type="image/jpeg",
                        caption="¿Me pasás el precio de la bolsa?",
                    )
                ],
                {"hasMore": False},
            )
        ]
    )
    provider = _provider(_reply())
    service = _messaging(_settings(), gateway=gateway, ai_provider=provider)

    result = service.poll_inbound(now=NOW)

    assert result["respuestas"] == 1
    assert result["acuses_audio"] == 0
    assert result["omitidos"] == []
    assert provider.calls == 1
    assert "¿Me pasás el precio de la bolsa?" in str(provider.requests[0].messages)
    inbound = (
        CommercialMessage.select()
        .where(CommercialMessage.dedupe_key == "gw:GW-IMG-1")
        .first()
    )
    assert inbound is not None
    assert inbound.body == "¿Me pasás el precio de la bolsa?"
    assert inbound.payload == {
        "tipo": "multimedia",
        "media_type": "image",
        "origen_texto": "caption",
    }


def test_poll_imagen_sin_caption_se_omite_como_multimedia_sin_texto(db):
    from app.models.commercial_agent import CommercialMessage

    client = _mkclient()
    _mkconversation(client, status="abierta")
    gateway = FakeGateway(
        inbound_pages=[
            ([_media_inbound("GW-IMG-2", media_type="image")], {"hasMore": False})
        ]
    )
    provider = _provider()
    service = _messaging(_settings(), gateway=gateway, ai_provider=provider)

    result = service.poll_inbound(now=NOW)

    assert result["procesados"] == 0
    assert provider.calls == 0
    assert result["omitidos"] == [
        {"id": "GW-IMG-2", "motivo": "multimedia_sin_texto", "media_type": "image"}
    ]
    assert CommercialMessage.select().count() == 0


def test_sync_status_actualiza_entregado_y_fallido(db):
    from app.models.commercial_agent import CommercialMessage

    client = _mkclient()
    conversation = _mkconversation(client, status="abierta")
    delivered = CommercialMessage.create(
        conversation=conversation,
        direction="outbound",
        role="asistente",
        body="Uno",
        seq=1,
        status="encolado",
        dedupe_key="out:sync:1",
        external_ref="commercial:sync:1",
        gateway_message_id="GW-D",
        sent_at=NOW,
    )
    failed = CommercialMessage.create(
        conversation=conversation,
        direction="outbound",
        role="asistente",
        body="Dos",
        seq=2,
        status="aceptado",
        dedupe_key="out:sync:2",
        external_ref="commercial:sync:2",
        gateway_message_id="GW-F",
        sent_at=NOW,
    )
    gateway = FakeGateway(
        get_results={
            "GW-D": {"status": "delivered"},
            "GW-F": {"status": "failed", "error": "sin saldo"},
        }
    )
    result = _messaging(_settings(), gateway=gateway).refresh_statuses(
        now=NOW + timedelta(minutes=5)
    )
    assert result["estado"] == "ok"
    assert len(result["actualizados"]) == 2
    delivered = CommercialMessage.get_by_id(delivered.id)
    assert delivered.status == "entregado"
    assert delivered.delivered_at is not None
    failed = CommercialMessage.get_by_id(failed.id)
    assert failed.status == "fallido"
    assert failed.failed_at is not None
    assert failed.error == "sin saldo"

    # Ya en estado terminal: no se vuelve a consultar.
    again = _messaging(_settings(), gateway=gateway).refresh_statuses(now=NOW)
    assert again["actualizados"] == []
    assert len(gateway.get_calls) == 2


def test_sync_status_sin_gateway_configurado(db):
    result = _messaging(
        _settings(gateway_base_url=""), gateway=FakeGateway()
    ).refresh_statuses()
    assert result["estado"] == "gateway_no_configurado"


# ---------------------------------------------------------------------------
# Métricas y escalaciones
# ---------------------------------------------------------------------------


def test_metrics_y_escalations(db):
    from app.models.commercial_agent import (
        CommercialConversation,
        CommercialMessage,
        CommercialSignal,
    )

    client = _mkclient()
    open_conv = _mkconversation(client, status="abierta")
    escalated = _mkconversation(
        _mkclient(name="Cliente Dos", cuit="30700004002", phone="5493764000002"),
        status="escalada",
    )
    opt_out = _mkconversation(
        _mkclient(name="Cliente Tres", cuit="30700004003", phone="5493764000003"),
        status="opt_out",
    )
    CommercialMessage.create(
        conversation=open_conv,
        direction="inbound",
        role="cliente",
        body="Hola",
        seq=1,
        status="recibido",
        dedupe_key="gw:metric-1",
    )
    CommercialMessage.create(
        conversation=open_conv,
        direction="outbound",
        role="asistente",
        body="Respuesta",
        seq=2,
        status="encolado",
        dedupe_key="out:metric:2",
        sent_at=NOW,
    )
    CommercialSignal.create(
        conversation=open_conv,
        client_id=client.id,
        kind="intencion_pedido",
        detail={},
        source="agente",
    )
    CommercialSignal.create(
        conversation=escalated,
        client_id=escalated.client_id,
        kind="escalamiento",
        detail={"motivo": "reclamo"},
        source="agente",
    )
    service = _messaging(_settings(), gateway=FakeGateway())
    metrics = service.metrics(days=30, now=NOW)
    assert metrics["conversaciones"]["total"] == 3
    assert metrics["conversaciones"]["por_estado"]["abierta"] == 1
    assert metrics["conversaciones"]["escaladas"] == 1
    assert metrics["conversaciones"]["opt_out"] == 1
    assert metrics["mensajes"]["entrantes_periodo"] == 1
    assert metrics["mensajes"]["salientes_por_estado_periodo"]["encolado"] == 1
    assert metrics["senales"]["intencion_pedido"] == 1
    assert metrics["escalamientos"] == 1
    # El envío de prueba tiene sent_at=NOW pero created_at=ahora real; se
    # cuenta por sent_at en el día local de NOW.
    assert metrics["mensajes"]["enviados_hoy"] == 1

    escalations = service.list_escalations()
    assert len(escalations) == 1
    assert escalations[0]["conversacion_id"] == escalated.id
    assert escalations[0]["motivo"] is None
    assert open_conv.id != escalated.id != opt_out.id


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def test_cli_reconoce_comandos_b2():
    from app.jobs.commercial_agent import build_parser

    parser = build_parser()

    poll = parser.parse_args(["poll", "--dry-run", "--limit", "10"])
    assert poll.command == "poll"
    assert poll.dry_run is True
    assert poll.limit == 10

    send = parser.parse_args(["send", "--message-id", "7", "--dry-run"])
    assert send.command == "send"
    assert send.message_id == 7
    assert send.dry_run is True

    run = parser.parse_args(["run", "--limit", "5"])
    assert run.command == "run"
    assert run.limit == 5

    pause = parser.parse_args(
        ["pause", "--conversation-id", "3", "--by", "Dante", "--note", "charla"]
    )
    assert pause.command == "pause"
    assert pause.conversation_id == 3
    assert pause.by == "Dante"
    assert pause.note == "charla"

    resume = parser.parse_args(["resume", "--conversation-id", "3"])
    assert resume.command == "resume"
    assert resume.by == "humano"

    sync = parser.parse_args(["sync-status", "--limit", "25"])
    assert sync.command == "sync-status"
    assert sync.limit == 25

    metrics = parser.parse_args(["metrics", "--days", "7"])
    assert metrics.command == "metrics"
    assert metrics.days == 7

    escalations = parser.parse_args(["escalations"])
    assert escalations.command == "escalations"
    assert escalations.limit == 50
