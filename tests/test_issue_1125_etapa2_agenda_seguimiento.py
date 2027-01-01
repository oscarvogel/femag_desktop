"""Agenda de seguimientos del agente comercial — #1125 etapa 2.

Cubre la fecha acordada con el cliente en ``acuerdo_seguimiento`` (contrato y
prompt v4), su registro en la agenda (conversación y oportunidad), la consulta
de la agenda y el recontacto automático del ciclo ``run``.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone

import pytest


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

NOW = datetime(2026, 12, 30, 15, 0, tzinfo=timezone.utc)  # 12:00 ART


def _mkclient(
    name="Cliente Agenda",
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


def _mkproduct(name="Bolsas de fécula nativa"):
    from app.models.masters import Product, TipoIVA

    return Product.create(
        name=name,
        unit="bolsa",
        codigo="P-AG",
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
        agenda_hour="09:00",
        max_outbound_per_day=20,
        max_outbound_per_conversation_per_day=2,
        max_send_attempts=3,
        retry_backoff_seconds=60,
        max_retry_backoff_seconds=3600,
    )
    base.update(overrides)
    base.setdefault("pilot_source", "memory")
    return CommercialAgentSettings(**base)


def _mkconversation(client, *, product=None, opp=None, status=None):
    from app.models.commercial_agent import CommercialConversation

    return CommercialConversation.create(
        conversation_key=f"femag:test:{client.id}",
        company_key="femag",
        instance_id="test",
        client_id=client.id,
        client_name=client.name,
        client_phone=client.whatsapp_phone,
        opportunity_id=opp.id if opp is not None else None,
        product_id=product.id if product is not None else None,
        status=status or CommercialConversation.STATUS_OPEN,
    )


def _open_conversation(db, **kwargs):
    client = _mkclient(**{k: v for k, v in kwargs.items() if k in {"name", "cuit", "phone", "active"}})
    product = _mkproduct()
    opp = _mkop(client, product)
    conversation = _mkconversation(client, product=product, opp=opp)
    return client, product, opp, conversation


def _reply(**overrides):
    payload = {
        "schema_version": 1,
        "accion": "responder",
        "mensaje": "Perfecto, lo anoto para esa fecha. ¿Qué cantidad necesitás?",
        "motivo_escalamiento": None,
        "detalle_escalamiento": None,
        "senales": [],
        "hechos_usados": [],
    }
    payload.update(overrides)
    return payload


def _provider(*responses):
    from ai_provider_fakes import FakeProvider

    return FakeProvider(list(responses))


class FakeGateway:
    configured = True

    def __init__(self, *, send_results=None):
        self.sent: list[dict] = []
        self.send_results = list(send_results or [])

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
        return [], {"hasMore": False}


def _messaging(settings, *, gateway=None, ai_provider=None):
    from app.services.commercial_agent_messaging import CommercialMessagingService

    return CommercialMessagingService(
        settings,
        gateway=gateway or FakeGateway(),
        ai_provider=ai_provider,
    )


# ---------------------------------------------------------------------------
# Contrato: fecha de seguimiento
# ---------------------------------------------------------------------------


def _facts_with_cutoff(cutoff="2026-12-30"):
    facts = {
        "fecha_corte": cutoff,
        "cliente": {"nombre": "Cliente", "vendedor": "Vendedor"},
        "productos": [
            {
                "id": 7,
                "nombre": "Bolsas de fécula nativa",
                "unidad": "bolsa",
                "moneda": "ARS",
                "precio_unitario_neto": "13500.00",
                "iva_porcentaje": 21.0,
                "precio_unitario_con_iva": "16335.00",
                "descuento_porcentaje": 0.0,
            }
        ],
    }
    return facts, facts["productos"]


def _parse(raw, *, cutoff="2026-12-30", client_text="", history=()):
    from app.services.commercial_agent_contract import parse_agent_reply

    facts, products = _facts_with_cutoff(cutoff)
    return parse_agent_reply(
        raw,
        facts=facts,
        allowed_products=products,
        client_text=client_text,
        history_texts=history,
    )


def _signal(**overrides):
    payload = {
        "tipo": "acuerdo_seguimiento",
        "producto": "Bolsas de fécula nativa",
        "detalle": "Aceptó ser contactado el 10 de enero.",
        "fecha": "2027-01-10",
        "hora": None,
    }
    payload.update(overrides)
    return payload


def test_contrato_acepta_acuerdo_seguimiento_con_fecha_valida():
    reply = _parse(
        json.dumps(
            _reply(senales=[_signal()]),
            ensure_ascii=False,
        )
    )
    assert reply.status == "ok"
    assert len(reply.signals) == 1
    signal = reply.signals[0]
    assert signal.kind == "acuerdo_seguimiento"
    assert signal.followup_date == date(2027, 1, 10)
    assert signal.product_id == 7


def test_contrato_acepta_acuerdo_seguimiento_con_hora():
    reply = _parse(
        json.dumps(
            _reply(
                mensaje="Perfecto, te contactamos el 10 de enero a las 10:00. ¿Cuántas unidades necesitás?",
                senales=[_signal(hora="10:00")],
            ),
            ensure_ascii=False,
        ),
        client_text="10 de la mañana",
    )
    assert reply.status == "ok"
    signal = reply.signals[0]
    assert signal.followup_date == date(2027, 1, 10)
    assert signal.followup_time is not None
    assert signal.followup_time.strftime("%H:%M") == "10:00"


@pytest.mark.parametrize(
    ("overrides", "problema"),
    [
        (
            {"tipo": "interes", "fecha": None, "hora": "10:00"},
            "senal_hora_fuera_de_lugar",
        ),
        ({"hora": "25:00"}, "senal_hora_invalida"),
        ({"hora": "10"}, "senal_hora_invalida"),
        ({"fecha": None, "hora": "10:00"}, "senal_hora_sin_fecha"),
    ],
)
def test_contrato_rechaza_hora_de_seguimiento_invalida(overrides, problema):
    reply = _parse(json.dumps(_reply(senales=[_signal(**overrides)]), ensure_ascii=False))
    assert reply.status == "invalida"
    assert problema in reply.issues
    assert reply.escalation_reason == "respuesta_no_valida"


def test_contrato_acepta_acuerdo_seguimiento_sin_fecha():
    reply = _parse(
        json.dumps(
            _reply(senales=[_signal(fecha=None, detalle="Dijo que lo veamos más adelante.")]),
            ensure_ascii=False,
        )
    )
    assert reply.status == "ok"
    assert reply.signals[0].followup_date is None


@pytest.mark.parametrize(
    ("overrides", "problema"),
    [
        ({"tipo": "interes"}, "senal_fecha_fuera_de_lugar"),
        ({"fecha": "10/01/2027"}, "senal_fecha_invalida"),
        ({"fecha": "2027-13-40"}, "senal_fecha_invalida"),
        ({"fecha": "2026-12-29"}, "senal_fecha_pasada"),
        ({"fecha": "2028-01-01"}, "senal_fecha_lejana"),
    ],
)
def test_contrato_rechaza_fecha_de_seguimiento_invalida(overrides, problema):
    reply = _parse(json.dumps(_reply(senales=[_signal(**overrides)]), ensure_ascii=False))
    assert reply.status == "invalida"
    assert problema in reply.issues
    assert reply.escalation_reason == "respuesta_no_valida"


def test_contrato_exige_fecha_null_en_senales_que_no_son_acuerdo():
    reply = _parse(
        json.dumps(
            _reply(
                senales=[
                    {
                        "tipo": "intencion_pedido",
                        "producto": None,
                        "detalle": "Quiere 10 bolsas",
                        "fecha": None,
                        "hora": None,
                    }
                ]
            ),
            ensure_ascii=False,
        )
    )
    assert reply.status == "ok"


def test_prompt_v4_incluye_agenda_y_objetivo_seguimiento_agendado():
    from app.services.commercial_agent_contract import (
        PROMPT_VERSION,
        build_agent_messages,
    )

    assert PROMPT_VERSION == 4
    messages = build_agent_messages(
        objective="seguimiento_agendado",
        facts={"fecha_corte": "2026-12-30", "productos": []},
    )
    system = messages[0]["content"]
    assert "seguimiento_agendado" in system
    assert "AAAA-MM-DD" in system
    assert '"fecha"' in system
    assert '"hora"' in system
    assert "HH:MM" in system
    assert "2027-01-10" in system
    assert "hechos.seguimiento_agendado" in system
    assert "el cliente ya acordó el día y la hora de contacto" in system
    assert "sin volver a preguntar la fecha ni la hora de seguimiento ya acordadas" in system
    assert 'no preguntes "¿para qué fecha?"' in system
    assert "no pidas ni propongas otra fecha" in system


def test_respuesta_incluye_seguimiento_agendado_en_hechos(db):
    from app.services.commercial_agent_context import argentina_today
    from app.services.commercial_conversation_service import (
        CommercialConversationService,
    )

    client, _product, _opp, conversation = _open_conversation(db)
    target = argentina_today() + timedelta(days=20)
    _schedule(conversation, target, hour="10:00")
    provider = _provider(json.dumps(_reply(), ensure_ascii=False))

    result = CommercialConversationService(_settings()).reply_to_inbound(
        text="100",
        client_id=client.id,
        save=False,
        provider=provider,
    )
    assert result["estado"] == "ok"

    request = provider.requests[0]
    datos = json.loads(request.messages[1]["content"].split("\n", 1)[1])
    assert datos["hechos"]["seguimiento_agendado"] == {
        "fecha": target.isoformat(),
        "hora": "10:00",
    }


def test_respuesta_sin_acuerdo_no_agrega_seguimiento_en_hechos(db):
    from app.services.commercial_conversation_service import (
        CommercialConversationService,
    )

    client, _product, _opp, _conversation = _open_conversation(db)
    provider = _provider(json.dumps(_reply(), ensure_ascii=False))

    CommercialConversationService(_settings()).reply_to_inbound(
        text="hola",
        client_id=client.id,
        save=False,
        provider=provider,
    )

    datos = json.loads(
        provider.requests[0].messages[1]["content"].split("\n", 1)[1]
    )
    assert "seguimiento_agendado" not in datos["hechos"]


# ---------------------------------------------------------------------------
# Registro en la agenda al pactar una fecha
# ---------------------------------------------------------------------------


def test_respuesta_con_acuerdo_agenda_fecha_en_conversacion_y_oportunidad(db):
    from app.models.commercial_agent import (
        CommercialConversation,
        CommercialSignal,
    )
    from app.services.commercial_agent_context import (
        agenda_contact_moment,
        argentina_today,
    )
    from app.services.commercial_conversation_service import (
        CommercialConversationService,
    )

    client, product, opp, conversation = _open_conversation(db)
    target = argentina_today() + timedelta(days=20)
    provider = _provider(
        json.dumps(
            _reply(
                mensaje=(
                    f"Perfecto, anoto el {target.day}/{target.month} para retomar. "
                    "¿Qué cantidad vas a necesitar?"
                ),
                senales=[
                    _signal(
                        fecha=target.isoformat(),
                        hora="10:00",
                        detalle=(
                            f"Aceptó ser contactado el {target.day}/{target.month} "
                            "a las 10:00."
                        ),
                    )
                ],
            ),
            ensure_ascii=False,
        )
    )

    result = CommercialConversationService(_settings()).reply_to_inbound(
        text=f"bueno dale, para el {target.day}/{target.month}",
        client_id=client.id,
        save=True,
        provider=provider,
        gateway_message_id="GW-AG-1",
    )

    assert result["estado"] == "ok"
    assert (
        result["senales_guardadas"][0]["detalle"]["fecha_seguimiento"]
        == target.isoformat()
    )
    assert result["senales_guardadas"][0]["detalle"]["hora_seguimiento"] == "10:00"

    signal = CommercialSignal.select().first()
    assert signal.kind == CommercialSignal.KIND_FOLLOWUP_AGREEMENT
    assert signal.detail["detalle"].startswith("Aceptó ser contactado")
    assert signal.detail["fecha_seguimiento"] == target.isoformat()
    assert signal.detail["hora_seguimiento"] == "10:00"

    conversation = CommercialConversation.get_by_id(conversation.id)
    expected = agenda_contact_moment(target, "10:00")
    stored = conversation.next_contact_at
    if isinstance(stored, str):
        stored = datetime.fromisoformat(stored.replace("Z", "+00:00"))
    if stored.tzinfo is None:
        stored = stored.replace(tzinfo=timezone.utc)
    assert stored == expected

    from app.models.commercial_agent import CommercialOpportunity

    opp = CommercialOpportunity.get_by_id(opp.id)
    assert opp.next_contact_date == target


def test_acuerdo_sin_fecha_no_agenda(db):
    from app.models.commercial_agent import CommercialConversation
    from app.services.commercial_conversation_service import (
        CommercialConversationService,
    )

    client, _product, _opp, conversation = _open_conversation(db)
    provider = _provider(
        json.dumps(
            _reply(
                mensaje="Cuando quieras retomamos. ¿Te escribo más adelante?",
                senales=[_signal(fecha=None, detalle="Lo ve más adelante.")],
            ),
            ensure_ascii=False,
        )
    )
    result = CommercialConversationService(_settings()).reply_to_inbound(
        text="por ahora no, más adelante",
        client_id=client.id,
        save=True,
        provider=provider,
        gateway_message_id="GW-AG-2",
    )
    assert result["estado"] == "ok"
    conversation = CommercialConversation.get_by_id(conversation.id)
    assert conversation.next_contact_at is None


def test_acuerdo_sin_hora_usa_la_hora_configurada(db):
    from app.models.commercial_agent import CommercialConversation
    from app.services.commercial_agent_context import (
        agenda_contact_moment,
        argentina_today,
    )
    from app.services.commercial_conversation_service import (
        CommercialConversationService,
    )

    client, _product, _opp, conversation = _open_conversation(db)
    target = argentina_today() + timedelta(days=12)
    provider = _provider(
        json.dumps(
            _reply(senales=[_signal(fecha=target.isoformat(), hora=None)]),
            ensure_ascii=False,
        )
    )
    result = CommercialConversationService(
        _settings(agenda_hour="14:30")
    ).reply_to_inbound(
        text="bueno dale, más adelante",
        client_id=client.id,
        save=True,
        provider=provider,
        gateway_message_id="GW-AG-3",
    )
    assert result["estado"] == "ok"
    conversation = CommercialConversation.get_by_id(conversation.id)
    stored = conversation.next_contact_at
    if isinstance(stored, str):
        stored = datetime.fromisoformat(stored.replace("Z", "+00:00"))
    if stored.tzinfo is None:
        stored = stored.replace(tzinfo=timezone.utc)
    assert stored == agenda_contact_moment(target, "14:30")


# ---------------------------------------------------------------------------
# Agenda: consulta
# ---------------------------------------------------------------------------


def _schedule(conversation, followup_date, hour="09:00"):
    from app.services.commercial_agent_context import agenda_contact_moment

    conversation.next_contact_at = agenda_contact_moment(followup_date, hour)
    conversation.save()
    return conversation


def test_agenda_lista_vencimientos_proximos_y_filtros(db):
    from app.services.commercial_agenda_service import CommercialAgendaService

    client = _mkclient()
    product = _mkproduct()
    opp = _mkop(client, product)
    scheduled = _schedule(_mkconversation(client, product=product, opp=opp), date(2027, 1, 10))
    second_client = _mkclient(name="Cliente Dos", cuit="30700005002", phone="5493764000002")
    second = _schedule(
        _mkconversation(second_client, status="pausada_humano"), date(2027, 1, 20)
    )
    later = _mkclient(name="Cliente Tres", cuit="30700005003", phone="5493764000003")
    _schedule(_mkconversation(later), date(2027, 3, 1))

    service = CommercialAgendaService(_settings())

    all_items = service.list_items(now=NOW)
    assert [item["conversacion_id"] for item in all_items] == [
        scheduled.id,
        second.id,
        all_items[2]["conversacion_id"],
    ]
    assert all_items[0]["fecha_contacto"] == "2027-01-10"
    assert all_items[0]["hora_local"] == "09:00"
    assert all_items[0]["puede_contactar"] is True
    assert all_items[0]["producto_nombre"] == product.name
    assert all_items[0]["vencido"] is False

    only_open = service.list_items(now=NOW, only_open=True)
    assert [item["conversacion_id"] for item in only_open] == [
        scheduled.id,
        all_items[2]["conversacion_id"],
    ]
    assert only_open[0]["estado"] == "abierta"

    by_date = service.list_items(now=NOW, due_on=date(2027, 1, 10))
    assert [item["conversacion_id"] for item in by_date] == [scheduled.id]

    upcoming = service.list_items(now=NOW, within_days=25)
    assert [item["conversacion_id"] for item in upcoming] == [scheduled.id, second.id]


def test_agenda_due_conversations_respeta_la_hora(db):
    from app.services.commercial_agenda_service import CommercialAgendaService

    client = _mkclient()
    conversation = _schedule(_mkconversation(client), date(2027, 1, 10), "09:00")
    service = CommercialAgendaService(_settings())

    before = datetime(2027, 1, 10, 11, 59, tzinfo=timezone.utc)  # 08:59 ART
    assert service.due_conversations(now=before) == []

    at = datetime(2027, 1, 10, 12, 0, tzinfo=timezone.utc)  # 09:00 ART
    due = service.due_conversations(now=at)
    assert [row.id for row in due] == [conversation.id]


def test_agenda_hora_configurable():
    from app.services.commercial_agent_context import agenda_contact_moment

    moment = agenda_contact_moment(date(2027, 1, 10), "14:30")
    assert moment == datetime(2027, 1, 10, 17, 30, tzinfo=timezone.utc)


# ---------------------------------------------------------------------------
# Recontacto automático
# ---------------------------------------------------------------------------


def _due_conversation(db, followup_date=None):
    client, product, opp, conversation = _open_conversation(db)
    from app.services.commercial_agent_context import argentina_today

    target = followup_date or (argentina_today() + timedelta(days=15))
    _schedule(conversation, target)
    return client, product, opp, conversation, target


def test_process_agenda_redacta_el_recontacto_una_sola_vez(db):
    from app.models.commercial_agent import (
        CommercialConversation,
        CommercialMessage,
    )

    _client, _product, _opp, conversation, target = _due_conversation(db)
    due_now = datetime.now(timezone.utc) + timedelta(days=20)
    provider = _provider(
        json.dumps(
            _reply(
                mensaje=(
                    "Como quedamos, te escribo para retomar la compra de "
                    "BOLSAS DE FÉCULA NATIVA. ¿Cuántas unidades necesitás?"
                )
            ),
            ensure_ascii=False,
        )
    )
    service = _messaging(_settings(), ai_provider=provider)

    result = service.process_agenda(now=due_now)
    assert result["estado"] == "ok"
    assert result["vencidos"] == 1
    assert result["redactados"] == 1
    assert provider.calls == 1
    datos = json.loads(provider.requests[0].messages[1]["content"].split("\n", 1)[1])
    assert datos["hechos"]["seguimiento_agendado"] == {
        "fecha": target.isoformat(),
        "hora": "09:00",
    }

    conversation = CommercialConversation.get_by_id(conversation.id)
    assert conversation.next_contact_at is None

    outbound = (
        CommercialMessage.select()
        .where(CommercialMessage.direction == "outbound")
        .first()
    )
    assert outbound is not None
    assert outbound.status == CommercialMessage.STATUS_DRAFT
    assert outbound.payload["objetivo"] == "seguimiento_agendado"

    second = service.process_agenda(now=due_now)
    assert second["vencidos"] == 0
    assert provider.calls == 1
    assert CommercialMessage.select().count() == 1


def test_process_agenda_no_toca_conversaciones_bloqueadas(db):
    from app.models.commercial_agent import CommercialConversation

    client = _mkclient()
    conversation = _schedule(
        _mkconversation(client, status="pausada_humano"), date(2027, 1, 10)
    )
    provider = _provider()
    service = _messaging(_settings(), ai_provider=provider)

    result = service.process_agenda(now=datetime(2027, 1, 10, 13, 0, tzinfo=timezone.utc))
    assert result["vencidos"] == 1
    assert result["redactados"] == 0
    assert result["omitidos"] == [
        {"conversacion_id": conversation.id, "motivo": "conversacion_pausada_humano"}
    ]
    assert provider.calls == 0
    conversation = CommercialConversation.get_by_id(conversation.id)
    assert conversation.next_contact_at is not None


def test_process_agenda_con_borrador_pendiente_consume_la_fecha(db):
    from app.models.commercial_agent import (
        CommercialConversation,
        CommercialMessage,
    )

    client, product, opp, conversation = _open_conversation(db)
    _schedule(conversation, date(2027, 1, 10))
    CommercialMessage.create(
        conversation=conversation,
        direction="outbound",
        role="asistente",
        body="Mensaje que quedó pendiente.",
        seq=1,
        status="borrador",
        dedupe_key=f"out:{conversation.conversation_key}:1",
        payload={"objetivo": "respuesta"},
    )
    provider = _provider()
    service = _messaging(_settings(), ai_provider=provider)

    result = service.process_agenda(now=datetime(2027, 1, 10, 13, 0, tzinfo=timezone.utc))
    assert result["omitidos"] == [
        {"conversacion_id": conversation.id, "motivo": "borrador_existente"}
    ]
    assert provider.calls == 0
    conversation = CommercialConversation.get_by_id(conversation.id)
    assert conversation.next_contact_at is None
    assert CommercialMessage.select().count() == 1


def test_process_agenda_conserva_la_fecha_si_la_ia_no_esta_disponible(db):
    from app.models.commercial_agent import CommercialConversation

    _client, _product, _opp, conversation, _target = _due_conversation(db)
    provider = _provider(RuntimeError("caído"))
    service = _messaging(_settings(), ai_provider=provider)

    result = service.process_agenda(now=datetime.now(timezone.utc) + timedelta(days=20))
    assert result["redactados"] == 0
    assert result["errores"][0]["error"] == "proveedor_no_disponible"
    conversation = CommercialConversation.get_by_id(conversation.id)
    assert conversation.next_contact_at is not None


def test_process_agenda_escala_si_la_respuesta_es_invalida(db):
    from app.models.commercial_agent import (
        CommercialConversation,
        CommercialMessage,
        CommercialSignal,
    )

    _client, _product, _opp, conversation, _target = _due_conversation(db)
    provider = _provider("esto no es JSON")
    service = _messaging(_settings(), ai_provider=provider)

    result = service.process_agenda(now=datetime.now(timezone.utc) + timedelta(days=20))
    assert result["redactados"] == 0
    assert result["escalados"] == 1
    conversation = CommercialConversation.get_by_id(conversation.id)
    assert conversation.status == CommercialConversation.STATUS_ESCALATED
    assert conversation.next_contact_at is None
    assert CommercialMessage.select().where(CommercialMessage.direction == "outbound").count() == 0
    escalation = CommercialSignal.select().where(
        CommercialSignal.kind == CommercialSignal.KIND_ESCALATION
    ).first()
    assert escalation is not None


def test_agenda_envia_el_recontacto_por_el_outbox_en_pilot(db):
    from app.models.commercial_agent import CommercialMessage
    from app.services.commercial_agent_context import agenda_contact_moment

    client, _product, _opp, conversation, target = _due_conversation(db)
    due_now = agenda_contact_moment(target, "09:05")
    provider = _provider(
        json.dumps(
            _reply(
                mensaje="Como quedamos, te escribo para retomar la compra. ¿Cuántas unidades necesitás?"
            ),
            ensure_ascii=False,
        )
    )
    gateway = FakeGateway()
    service = _messaging(
        _settings(schedule_weekdays=(1, 2, 3, 4, 5, 6, 7)),
        gateway=gateway,
        ai_provider=provider,
    )

    agenda = service.process_agenda(now=due_now)
    assert agenda["redactados"] == 1
    sent = service.dispatch_outbox(now=due_now)
    assert sent["enviados"] == 1
    assert len(gateway.sent) == 1
    assert gateway.sent[0]["phone"] == "5493764000001"
    assert "retomar la compra" in gateway.sent[0]["message"]
    outbound = CommercialMessage.select().where(
        CommercialMessage.direction == "outbound"
    ).first()
    assert outbound.status == CommercialMessage.STATUS_QUEUED
    assert outbound.gateway_message_id == "GW-1"


def test_process_agenda_dry_run_no_llama_ia_ni_escribe(db):
    from app.models.commercial_agent import CommercialConversation, CommercialMessage

    _client, _product, _opp, conversation, _target = _due_conversation(db)
    provider = _provider()
    service = _messaging(_settings(), ai_provider=provider)

    result = service.process_agenda(
        now=datetime.now(timezone.utc) + timedelta(days=20), dry_run=True
    )
    assert result["modo"] == "simulacion"
    assert result["vencidos"] == 1
    assert result["procesaria"][0]["conversacion_id"] == conversation.id
    assert provider.calls == 0
    assert CommercialMessage.select().count() == 0
    assert CommercialConversation.get_by_id(conversation.id).next_contact_at is not None


def test_cli_reconoce_agenda():
    from app.jobs.commercial_agent import build_parser

    parser = build_parser()
    parsed = parser.parse_args(["agenda", "--due-on", "2027-01-10", "--only-open"])
    assert parsed.command == "agenda"
    assert parsed.due_on == date(2027, 1, 10)
    assert parsed.only_open is True
