"""Issue #1149: pilotos del agente comercial y aprobación humana de salientes."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

NOW = datetime(2026, 12, 29, 15, 0, tzinfo=timezone.utc)  # martes 12:00 ART


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _mkclient(
    name="Cliente Piloto",
    cuit="30700005001",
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


def _mkconversation(client, *, status="abierta", key_instance="test"):
    from app.models.commercial_agent import CommercialConversation

    return CommercialConversation.create(
        conversation_key=f"femag:{key_instance}:{client.id}",
        company_key="femag",
        instance_id=key_instance,
        client_id=client.id,
        client_name=client.name,
        client_phone=client.whatsapp_phone,
        status=status,
    )


def _mkdraft(
    conversation,
    *,
    body="Hola, soy la asistente comercial de Gabriela en FEMAG.",
    seq=1,
    status=None,
):
    from app.models.commercial_agent import CommercialMessage

    return CommercialMessage.create(
        conversation=conversation,
        direction=CommercialMessage.DIRECTION_OUTBOUND,
        role=CommercialMessage.ROLE_ASSISTANT,
        body=body,
        seq=seq,
        status=status or CommercialMessage.STATUS_DRAFT,
        dedupe_key=f"out:{conversation.conversation_key}:{seq}",
        payload={"objetivo": "primer_contacto"},
    )


def _mk_inbound(conversation, *, body="Hola", seq=2):
    from app.models.commercial_agent import CommercialMessage

    return CommercialMessage.create(
        conversation=conversation,
        direction=CommercialMessage.DIRECTION_INBOUND,
        role=CommercialMessage.ROLE_CLIENT,
        body=body,
        seq=seq,
        status=CommercialMessage.STATUS_RECEIVED,
        dedupe_key=f"gw:{conversation.conversation_key}:{seq}",
    )


def _settings(**overrides):
    from app.services.commercial_agent_context import CommercialAgentSettings

    base = dict(
        company_key="femag",
        instance_id="test",
        send_mode="pilot",
        allowlist=("5493764000001",),
        pilot_source="memory",
        approval_required=True,
        gateway_base_url="https://gateway.test",
        gateway_api_key="secret-test",
        gateway_timeout_seconds=5.0,
        gateway_poll_limit=50,
        gateway_poll_max_pages=3,
        dispatch_limit=20,
        schedule_weekdays=(1, 2, 3, 4, 5, 6, 7),
        schedule_start="00:00",
        schedule_end="23:59",
        agenda_hour="09:00",
        max_outbound_per_day=20,
        max_outbound_per_conversation_per_day=2,
        max_send_attempts=3,
        retry_backoff_seconds=60,
        max_retry_backoff_seconds=3600,
    )
    base.update(overrides)
    return CommercialAgentSettings(**base)


class FakeGateway:
    configured = True

    def __init__(self):
        self.sent: list[dict] = []

    def send_text(self, *, phone, message, external_ref=None):
        self.sent.append(
            {"phone": phone, "message": message, "external_ref": external_ref}
        )
        return {"messageId": f"GW-{len(self.sent)}", "status": "queued"}


def _messaging(settings, *, gateway=None):
    from app.services.commercial_agent_messaging import CommercialMessagingService

    return CommercialMessagingService(settings, gateway=gateway or FakeGateway())


def _select(client, actor="tester"):
    from app.services.commercial_pilot_service import CommercialPilotService

    return CommercialPilotService(settings=_settings()).add_client(
        client.id, actor=actor
    )


# ---------------------------------------------------------------------------
# Configuración
# ---------------------------------------------------------------------------


def test_settings_defaults_y_parseo_de_piloto_y_aprobacion():
    from app.services.commercial_agent_context import CommercialAgentSettings

    default = CommercialAgentSettings.from_mapping({})
    assert default.pilot_source == "db"
    assert default.approval_required is True

    configured = CommercialAgentSettings.from_mapping(
        {
            "pilot_source": "DB",
            "approval_required": "false",
        }
    )
    assert configured.pilot_source == "db"
    assert configured.approval_required is False

    invalid = CommercialAgentSettings.from_mapping(
        {"pilot_source": "otro"}
    )
    assert invalid.pilot_source == "db"


# ---------------------------------------------------------------------------
# Selección de clientes piloto
# ---------------------------------------------------------------------------


def test_add_client_agrega_y_audita(db):
    from app.models.audit import AuditLog
    from app.models.commercial_agent import CommercialPilotClient
    from app.services.commercial_pilot_service import CommercialPilotService

    client = _mkclient(name="Cliente Uno")
    service = CommercialPilotService(settings=_settings())

    result = service.add_client(client.id, actor="operador")

    assert result == {
        "estado": "agregado",
        "client_id": client.id,
        "client_name": "Cliente Uno",
    }
    row = CommercialPilotClient.get(CommercialPilotClient.client_id == client.id)
    assert row.status == CommercialPilotClient.STATUS_ACTIVE
    assert row.added_by == "operador"
    audit = AuditLog.select().where(AuditLog.action == "seleccionar piloto").first()
    assert audit is not None
    assert audit.module == "Agente comercial"
    assert audit.user == "operador"


def test_add_client_inexistente_inactivo_y_sin_whatsapp(db):
    from app.models.commercial_agent import CommercialPilotClient
    from app.services.commercial_pilot_service import CommercialPilotService

    service = CommercialPilotService(settings=_settings())
    with pytest.raises(ValueError, match="Cliente inexistente"):
        service.add_client(9999)

    inactive = _mkclient("Inactivo", "30700005002", active=False)
    assert service.add_client(inactive.id) == {
        "estado": "omitida",
        "motivo": "cliente_inactivo",
    }

    sin_whatsapp = _mkclient("Sin WhatsApp", "30700005003", phone=None)
    assert service.add_client(sin_whatsapp.id) == {
        "estado": "omitida",
        "motivo": "sin_whatsapp",
    }
    assert CommercialPilotClient.select().count() == 0


def test_add_repetido_quitar_reagregar_y_reactivar(db):
    from app.models.commercial_agent import CommercialPilotClient
    from app.services.commercial_pilot_service import CommercialPilotService

    client = _mkclient("Cliente Ciclo", "30700005004")
    service = CommercialPilotService(settings=_settings())
    assert service.add_client(client.id, actor="uno")["estado"] == "agregado"

    again = service.add_client(client.id, actor="dos")
    assert again == {
        "estado": "ya_seleccionado",
        "client_id": client.id,
        "client_name": "Cliente Ciclo",
    }
    assert CommercialPilotClient.select().count() == 1

    removed = service.remove_client(client.id, actor="tres")
    assert removed == {
        "estado": "quitado",
        "client_id": client.id,
        "client_name": "Cliente Ciclo",
    }
    row = CommercialPilotClient.get(CommercialPilotClient.client_id == client.id)
    assert row.status == CommercialPilotClient.STATUS_REMOVED
    assert row.removed_by == "tres"
    assert row.removed_at is not None

    assert service.remove_client(client.id, actor="tres") == {
        "estado": "omitida",
        "motivo": "no_seleccionado",
    }
    assert service.remove_client(9999) == {
        "estado": "omitida",
        "motivo": "no_seleccionado",
    }

    reactivated = service.add_client(client.id, actor="cuatro")
    assert reactivated["estado"] == "reactivado"
    row = CommercialPilotClient.get(CommercialPilotClient.client_id == client.id)
    assert row.status == CommercialPilotClient.STATUS_ACTIVE
    assert row.added_by == "cuatro"
    assert row.removed_by is None
    assert row.removed_at is None
    assert CommercialPilotClient.select().count() == 1


def test_search_clients_filtra_y_marca_seleccionados(db):
    from app.services.commercial_pilot_service import CommercialPilotService

    _mkclient("Alfa Fecula", "30700005010", phone="5493764000010")
    beta = _mkclient("Beta Almidon", "30700005011", phone="5493764000011")
    _mkclient("Inactivo", "30700005012", phone="5493764000012", active=False)
    _mkclient("Sin WhatsApp", "30700005013", phone=None)
    service = CommercialPilotService(settings=_settings())
    service.add_client(beta.id)

    all_rows = service.search_clients()
    assert [row["name"] for row in all_rows] == ["Alfa Fecula", "Beta Almidon"]
    assert [row["selected"] for row in all_rows] == [False, True]

    by_name = service.search_clients("alfa")
    assert [row["name"] for row in by_name] == ["Alfa Fecula"]
    by_cuit = service.search_clients("30700005011")
    assert [row["name"] for row in by_cuit] == ["Beta Almidon"]
    by_phone = service.search_clients("4000010")
    assert [row["name"] for row in by_phone] == ["Alfa Fecula"]
    assert len(service.search_clients(limit=1)) == 1


# ---------------------------------------------------------------------------
# Allowlist desde la selección (modo db)
# ---------------------------------------------------------------------------


def test_allowlist_db_con_pilotos_activos_y_quitar_uno(db):
    from app.services.commercial_pilot_service import CommercialPilotService

    uno = _mkclient("Uno", "30700005020", phone="5493764000020")
    dos = _mkclient("Dos", "30700005021", phone="5493764000021")
    service = CommercialPilotService(settings=_settings())
    service.add_client(uno.id)
    service.add_client(dos.id)

    messaging = _messaging(
        _settings(pilot_source="db", allowlist=()), gateway=FakeGateway()
    )
    assert messaging._allowlist() == ("5493764000020", "5493764000021")
    assert service.pilot_allowlist() == ("5493764000020", "5493764000021")

    service.remove_client(uno.id)
    assert messaging._allowlist() == ("5493764000021",)
    assert service.pilot_allowlist() == ("5493764000021",)


def test_allowlist_db_ignora_cliente_inactivo_sin_borrar_piloto(db):
    from app.models.commercial_agent import CommercialPilotClient
    from app.models.masters import Client
    from app.services.commercial_pilot_service import CommercialPilotService

    client = _mkclient("Luego inactivo", "30700005022", phone="5493764000022")
    service = CommercialPilotService(settings=_settings())
    service.add_client(client.id)
    messaging = _messaging(
        _settings(pilot_source="db", allowlist=()), gateway=FakeGateway()
    )
    assert messaging._allowlist() == ("5493764000022",)

    Client.update(active=False).where(Client.id == client.id).execute()

    assert messaging._allowlist() == ()
    assert service.pilot_allowlist() == ()
    row = CommercialPilotClient.get(
        CommercialPilotClient.client_id == client.id
    )
    assert row.status == CommercialPilotClient.STATUS_ACTIVE


def test_allowlist_db_vacia_falla_cerrado(db):
    gateway = FakeGateway()
    result = _messaging(
        _settings(pilot_source="db", allowlist=(), approval_required=False),
        gateway=gateway,
    ).dispatch_outbox(now=NOW)
    assert result["estado"] == "allowlist_vacia"
    assert gateway.sent == []


def test_allowlist_db_envia_solo_al_piloto_seleccionado(db):
    from app.models.commercial_agent import CommercialPilotClient, CommercialMessage
    from app.services.commercial_pilot_service import CommercialPilotService

    seleccionado = _mkclient("Seleccionado", "30700005030", phone="5493764000030")
    no_seleccionado = _mkclient("No seleccionado", "30700005031", phone="5493764000031")
    service = CommercialPilotService(settings=_settings())
    service.add_client(seleccionado.id)
    conv_si = _mkconversation(seleccionado, status="abierta", key_instance="si")
    conv_no = _mkconversation(no_seleccionado, status="abierta", key_instance="no")
    draft_si = _mkdraft(conv_si, body="Para seleccionado", seq=1)
    draft_no = _mkdraft(conv_no, body="Para no seleccionado", seq=1)
    gateway = FakeGateway()

    result = _messaging(
        _settings(pilot_source="db", allowlist=(), approval_required=False),
        gateway=gateway,
    ).dispatch_outbox(now=NOW)

    assert result["enviados"] == 1
    assert [item["phone"] for item in gateway.sent] == ["5493764000030"]
    assert CommercialMessage.get_by_id(draft_si.id).status == "encolado"
    assert CommercialMessage.get_by_id(draft_no.id).status == "borrador"
    assert any(
        item["mensaje_id"] == draft_no.id and item["motivo"] == "fuera_de_allowlist"
        for item in result["omitidos"]
    )
    assert CommercialPilotClient.select().count() == 1


def test_allowlist_en_memoria_para_simulaciones(db):
    messaging = _messaging(
        _settings(
            pilot_source="memory",
            allowlist=("+5493764000099", "5493764000099"),
        )
    )
    assert messaging._allowlist() == ("5493764000099",)


# ---------------------------------------------------------------------------
# Aprobación humana y descarte
# ---------------------------------------------------------------------------


def test_borrador_no_se_envia_sin_aprobacion_y_aprobado_se_envia(db):
    from app.models.audit import AuditLog
    from app.models.commercial_agent import CommercialMessage
    from app.services.commercial_pilot_service import CommercialPilotService

    client = _mkclient()
    conversation = _mkconversation(client, status="borrador")
    message = _mkdraft(conversation)
    gateway = FakeGateway()
    messaging = _messaging(_settings(), gateway=gateway)

    blocked = messaging.dispatch_outbox(now=NOW)
    assert blocked["enviados"] == 0
    assert gateway.sent == []
    assert CommercialMessage.get_by_id(message.id).status == "borrador"

    service = CommercialPilotService(settings=_settings())
    approved = service.approve_message(message.id, actor="aprobador")
    assert approved == {
        "estado": "aprobado",
        "mensaje_id": message.id,
        "conversation_id": conversation.id,
        "estado_anterior": "borrador",
        "estado_nuevo": "pendiente",
    }
    assert CommercialMessage.get_by_id(message.id).status == "pendiente"
    audit = AuditLog.select().where(AuditLog.action == "aprobar saliente").first()
    assert audit is not None and audit.user == "aprobador"

    sent = messaging.dispatch_outbox(now=NOW)
    assert sent["enviados"] == 1
    assert len(gateway.sent) == 1
    assert gateway.sent[0]["phone"] == "5493764000001"
    assert CommercialMessage.get_by_id(message.id).status == "encolado"


def test_discard_no_envia_nunca_y_cierra_primer_contacto(db):
    from app.models.commercial_agent import CommercialConversation, CommercialMessage
    from app.services.commercial_pilot_service import CommercialPilotService

    client = _mkclient()
    conversation = _mkconversation(client, status="borrador")
    message = _mkdraft(conversation)
    gateway = FakeGateway()
    service = CommercialPilotService(settings=_settings())

    result = service.discard_message(message.id, actor="operador")
    assert result == {
        "estado": "descartado",
        "mensaje_id": message.id,
        "conversation_id": conversation.id,
        "conversacion_cerrada": True,
    }
    assert CommercialMessage.get_by_id(message.id).status == "descartado"
    closed = CommercialConversation.get_by_id(conversation.id)
    assert closed.status == CommercialConversation.STATUS_CLOSED
    assert closed.closed_reason == "borrador_descartado"

    result = _messaging(
        _settings(approval_required=False), gateway=gateway
    ).dispatch_outbox(now=NOW)
    assert result["enviados"] == 0
    assert gateway.sent == []
    assert CommercialMessage.get_by_id(message.id).status == "descartado"
    again = service.discard_message(message.id)
    assert again["estado"] == "omitida"
    assert again["motivo"] == "mensaje_descartado"


def test_discard_desde_pendiente_y_aprobacion_idempotente(db):
    from app.models.commercial_agent import CommercialConversation, CommercialMessage
    from app.services.commercial_pilot_service import CommercialPilotService

    client = _mkclient()
    conversation = _mkconversation(client, status="abierta")
    message = _mkdraft(conversation)
    service = CommercialPilotService(settings=_settings())

    assert service.approve_message(message.id)["estado"] == "aprobado"
    again = service.approve_message(message.id)
    assert again == {"estado": "ya_aprobado", "mensaje_id": message.id}

    discarded = service.discard_message(message.id)
    assert discarded["estado"] == "descartado"
    assert discarded["conversacion_cerrada"] is False
    assert CommercialMessage.get_by_id(message.id).status == "descartado"
    # La conversación ya abierta no es primer contacto: no se cierra.
    assert (
        CommercialConversation.get_by_id(conversation.id).status
        == CommercialConversation.STATUS_OPEN
    )
    assert service.approve_message(message.id)["estado"] == "omitida"


@pytest.mark.parametrize(
    "status",
    ["pausada_humano", "escalada", "opt_out", "cerrada"],
)
def test_aprobar_con_conversacion_bloqueada_omite(db, status):
    from app.models.commercial_agent import CommercialMessage
    from app.services.commercial_pilot_service import CommercialPilotService

    client = _mkclient("Bloqueado " + status, f"30700006{abs(hash(status)) % 1000:03d}")
    conversation = _mkconversation(client, status=status)
    message = _mkdraft(conversation)
    service = CommercialPilotService(settings=_settings())

    result = service.approve_message(message.id)
    assert result == {
        "estado": "omitida",
        "motivo": f"conversacion_{status}",
        "conversation_id": conversation.id,
    }
    assert CommercialMessage.get_by_id(message.id).status == "borrador"


def test_aprobar_y_descartar_validan_mensaje_inexistente_y_no_saliente(db):
    from app.services.commercial_pilot_service import CommercialPilotService

    client = _mkclient()
    conversation = _mkconversation(client)
    inbound = _mk_inbound(conversation)
    service = CommercialPilotService(settings=_settings())

    with pytest.raises(ValueError):
        service.approve_message(9999)
    with pytest.raises(ValueError, match="El mensaje no es un saliente del agente."):
        service.approve_message(inbound.id)
    with pytest.raises(ValueError):
        service.discard_message(9999)
    with pytest.raises(ValueError, match="El mensaje no es un saliente del agente."):
        service.discard_message(inbound.id)


def test_dispatch_con_message_id_de_borrador_explica_requiere_aprobacion(db):
    from app.models.commercial_agent import CommercialMessage

    client = _mkclient()
    conversation = _mkconversation(client, status="abierta")
    message = _mkdraft(conversation)
    gateway = FakeGateway()
    service = _messaging(_settings(approval_required=True), gateway=gateway)

    result = service.dispatch_outbox(now=NOW, message_id=message.id)

    assert result["enviados"] == 0
    assert gateway.sent == []
    assert result["omitidos"] == [
        {
            "mensaje_id": message.id,
            "conversacion_id": conversation.id,
            "motivo": "requiere_aprobacion",
        }
    ]
    assert CommercialMessage.get_by_id(message.id).status == "borrador"

    # Sin message_id el outbox no agrega ese motivo.
    general = service.dispatch_outbox(now=NOW)
    assert general["enviados"] == 0
    assert general["omitidos"] == []


def test_sin_aprobacion_obligatoria_envia_borrador_como_antes(db):
    from app.models.commercial_agent import CommercialMessage

    client = _mkclient()
    conversation = _mkconversation(client, status="borrador")
    message = _mkdraft(conversation)
    gateway = FakeGateway()

    result = _messaging(
        _settings(approval_required=False), gateway=gateway
    ).dispatch_outbox(now=NOW)

    assert result["enviados"] == 1
    assert len(gateway.sent) == 1
    assert CommercialMessage.get_by_id(message.id).status == "encolado"


# ---------------------------------------------------------------------------
# Servicio: bandeja, conversaciones, estado, pausa/reanudar
# ---------------------------------------------------------------------------


def test_list_outbox_y_list_conversations_solo_de_pilotos_activos(db):
    from app.models.commercial_agent import CommercialConversation
    from app.services.commercial_pilot_service import CommercialPilotService

    uno = _mkclient("Uno", "30700005040", phone="5493764000040")
    dos = _mkclient("Dos", "30700005041", phone="5493764000041")
    tres = _mkclient("Fuera", "30700005042", phone="5493764000042")
    service = CommercialPilotService(settings=_settings())
    service.add_client(uno.id)
    service.add_client(dos.id)

    conv_uno = _mkconversation(uno, status="abierta", key_instance="uno")
    conv_dos = _mkconversation(dos, status="borrador", key_instance="dos")
    conv_tres = _mkconversation(tres, status="abierta", key_instance="tres")
    borrador = _mkdraft(conv_uno, body="Borrador uno", seq=1)
    pendiente = _mkdraft(
        conv_uno, body="Pendiente uno", seq=2, status="pendiente"
    )
    _mkdraft(conv_tres, body="Fuera del piloto", seq=1)
    _mk_inbound(conv_uno, body="Respuesta", seq=3)
    # Fijar updated_at/last_inbound_at con UPDATE para no depender del reloj
    # real (BaseModel.save() pisa updated_at con utc_now()).
    CommercialConversation.update(
        updated_at=datetime(2026, 12, 30, 14, 0, tzinfo=timezone.utc),
        last_inbound_at=datetime(2026, 12, 30, 15, 0, tzinfo=timezone.utc),
    ).where(CommercialConversation.id == conv_uno.id).execute()
    CommercialConversation.update(
        updated_at=datetime(2026, 12, 30, 13, 0, tzinfo=timezone.utc),
    ).where(CommercialConversation.id == conv_dos.id).execute()

    outbox = service.list_outbox()
    assert {row["message_id"] for row in outbox} == {borrador.id, pendiente.id}
    assert all(row["client_id"] != tres.id for row in outbox)
    assert set(outbox[0]) == {
        "message_id",
        "conversation_id",
        "client_id",
        "client_name",
        "phone",
        "status",
        "body",
        "opportunity_id",
        "conversation_status",
        "created_at",
    }
    assert all(row["status"] in ("borrador", "pendiente") for row in outbox)

    conversations = service.list_conversations()
    assert {row["conversation_id"] for row in conversations} == {
        conv_uno.id,
        conv_dos.id,
    }
    assert set(conversations[0]) == {
        "conversation_id",
        "client_id",
        "client_name",
        "phone",
        "status",
        "last_inbound_at",
        "last_outbound_at",
        "next_contact_at",
        "opportunity_id",
    }
    assert conversations[0]["conversation_id"] == conv_uno.id


def test_status_summary_lee_settings_y_cuenta_pilotos_salientes(
    db, monkeypatch, tmp_path
):
    from app.services.commercial_pilot_service import CommercialPilotService

    monkeypatch.setenv(
        "FEMAG_COMMERCIAL_AGENT_ENV_FILE", str(tmp_path / "no-existe.env")
    )
    monkeypatch.setenv("FEMAG_COMMERCIAL_AGENT_SEND_MODE", "pilot")
    monkeypatch.setenv("FEMAG_COMMERCIAL_AGENT_PILOT_SOURCE", "db")
    monkeypatch.setenv("FEMAG_COMMERCIAL_AGENT_APPROVAL_REQUIRED", "true")
    monkeypatch.setenv("FEMAG_COMMERCIAL_AGENT_KILL_SWITCH", "0")
    monkeypatch.setenv("FEMAG_COMMERCIAL_AGENT_GATEWAY_BASE_URL", "https://gw.test")
    monkeypatch.setenv("FEMAG_COMMERCIAL_AGENT_GATEWAY_API_KEY", "k")

    cliente = _mkclient("Piloto", "30700005050")
    service = CommercialPilotService(settings=_settings(pilot_source="db"))
    service.add_client(cliente.id)
    conv = _mkconversation(cliente, status="abierta")
    _mkdraft(conv, body="Borrador", seq=1)
    _mkdraft(conv, body="Aprobado", seq=2, status="pendiente")
    _mkdraft(conv, body="Encolado", seq=3, status="encolado")

    resumen = service.status_summary()
    assert resumen == {
        "send_mode": "pilot",
        "pilot_source": "db",
        "approval_required": True,
        "kill_switch": False,
        "gateway_configured": True,
        "pilot_count": 1,
        "draft_count": 1,
        "pending_count": 1,
        "config_source": "db",
        "monthly_enabled": False,
        "ai_provider": "minimax",
        "ai_model": "MiniMax-M3.1-Flash",
        "config_path": None,
    }


def test_pausar_y_reanudar_delegan_y_auditan(db):
    from app.models.audit import AuditLog
    from app.models.commercial_agent import CommercialConversation
    from app.services.commercial_pilot_service import CommercialPilotService

    client = _mkclient()
    conversation = _mkconversation(client, status="abierta")
    service = CommercialPilotService(settings=_settings())

    paused = service.pause_conversation(
        conversation.id, actor="operador", note="pausa manual"
    )
    assert paused["estado"] == "pausada_humano"
    row = CommercialConversation.get_by_id(conversation.id)
    assert row.status == CommercialConversation.STATUS_PAUSED_HUMAN
    assert row.human_taker == "operador"
    assert (
        AuditLog.select().where(AuditLog.action == "pausa humana").first()
        is not None
    )

    resumed = service.resume_conversation(conversation.id, actor="operador")
    assert resumed["estado"] == "abierta"
    row = CommercialConversation.get_by_id(conversation.id)
    assert row.status == CommercialConversation.STATUS_OPEN
    assert (
        AuditLog.select()
        .where(AuditLog.action == "reanudar conversación")
        .first()
        is not None
    )


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def test_cli_parser_reconoce_comandos_de_pilotos_y_aprobacion():
    from app.jobs.commercial_agent import build_parser

    parser = build_parser()
    assert parser.parse_args(["pilot-list"]).command == "pilot-list"
    add = parser.parse_args(["pilot-add", "--client-id", "7", "--by", "Dante"])
    assert add.command == "pilot-add"
    assert add.client_id == 7
    assert add.by == "Dante"
    assert (
        parser.parse_args(["pilot-remove", "--client-id", "7"]).command
        == "pilot-remove"
    )
    drafts = parser.parse_args(["drafts", "--limit", "25"])
    assert drafts.command == "drafts"
    assert drafts.limit == 25
    approve = parser.parse_args(
        ["approve", "--message-id", "3", "--by", "Dante"]
    )
    assert approve.command == "approve"
    assert approve.message_id == 3
    assert approve.by == "Dante"
    discard = parser.parse_args(["discard", "--message-id", "3"])
    assert discard.command == "discard"
    assert discard.message_id == 3
    assert parser.parse_args(["pilot-status"]).command == "pilot-status"


def test_cli_handlers_operan_contra_la_base_de_test(db, monkeypatch, capsys):
    from app.jobs import commercial_agent as job

    class _NoCloseDatabase:
        def close(self):
            pass

    monkeypatch.setattr(job, "_connect", lambda *, write: _NoCloseDatabase())

    client = _mkclient("CLI", "30700005060")
    added = job.run_pilot_add(client_id=client.id, by="cli")
    assert added["estado"] == "agregado"
    listed = job.run_pilot_list()
    assert [row["client_id"] for row in listed] == [client.id]

    conversation = _mkconversation(client, status="abierta")
    message = _mkdraft(conversation)
    drafts = job.run_drafts(limit=10)
    assert [row["message_id"] for row in drafts] == [message.id]

    approved = job.run_approve(message_id=message.id, by="cli")
    assert approved["estado"] == "aprobado"
    summary = job.run_pilot_status()
    assert summary["pilot_count"] == 1
    assert summary["pending_count"] == 1

    parser = job.build_parser()
    args = parser.parse_args(["discard", "--message-id", str(message.id)])
    assert job._run_command(args) == 0
    assert '"estado": "descartado"' in capsys.readouterr().out

    args = parser.parse_args(["approve", "--message-id", "9999"])
    assert job._run_command(args) == 1
    assert "Mensaje inexistente" in capsys.readouterr().out

    removed = job.run_pilot_remove(client_id=client.id, by="cli")
    assert removed["estado"] == "quitado"
