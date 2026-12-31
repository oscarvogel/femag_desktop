"""Motor conversacional del agente comercial — #1125 etapa 2 (tramo B1).

Sin red saliente: proveedor de IA falso, sin gateway. Cubre contexto
verificado, contrato estricto, primer contacto, respuestas, opt-out,
escalamiento, idempotencia y persistencia como borrador.
"""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal

import pytest


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _mkclient(
    name="Cliente Prueba",
    cuit="30700003001",
    *,
    salesperson=None,
    active=True,
    lista_precios=1,
    descuento=0.0,
    whatsapp_phone="5493764000001",
):
    from app.models.masters import Client

    kwargs = {
        "name": name,
        "cuit": cuit,
        "iva_condition": "RI",
        "active": active,
        "lista_precios": lista_precios,
        "descuento_porcentaje": descuento,
        "whatsapp_phone": whatsapp_phone,
    }
    if salesperson is not None:
        kwargs["salesperson"] = salesperson
    return Client.create(**kwargs)


def _mkproduct(name="Bolsas de fécula nativa", *, lista1=15000.0, base=14000.0,
               lista2=0.0, lista3=0.0, lista4=0.0,
               costo=Decimal("9999.9999"), unit="bolsa"):
    from app.models.masters import Product, TipoIVA

    iva = TipoIVA.iva_default()
    return Product.create(
        name=name,
        unit=unit,
        codigo="P-001",
        precio_lista_1=lista1,
        precio_lista_2=lista2,
        precio_lista_3=lista3,
        precio_lista_4=lista4,
        precio_neto_base=base,
        costo_unitario=costo,
        tipo_iva=iva,
        peso_unitario_kg=25,
    )


def _mkop(client, product, *, reason="sin_recompra", priority=10.0, status=None):
    from app.models.commercial_agent import CommercialOpportunity

    return CommercialOpportunity.create(
        opportunity_key=f"{reason}:{client.id}:{product.id}:2026-11-01",
        client_id=client.id,
        client_name=client.name,
        product_id=product.id,
        product_name=product.name,
        reason=reason,
        priority=priority,
        status=status or CommercialOpportunity.STATUS_NEW,
        cutoff_date=date(2026, 11, 30),
        evidence={
            "repurchase_status": "sin_recompra",
            "current_tonnes": 0,
            "previous_tonnes": 60.0,
            "note": "Es una alerta comercial, no una pérdida confirmada.",
        },
    )


def _settings(**overrides):
    from app.services.commercial_agent_context import CommercialAgentSettings

    base = dict(
        company_key="femag",
        instance_id="test",
        max_context_products=5,
        max_history_messages=10,
        ai_timeout_seconds=5.0,
    )
    base.update(overrides)
    return CommercialAgentSettings(**base)


def _service(settings=None):
    from app.services.commercial_conversation_service import (
        CommercialConversationService,
    )

    return CommercialConversationService(settings or _settings())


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


# ---------------------------------------------------------------------------
# Contexto verificado
# ---------------------------------------------------------------------------


def test_contexto_incluye_precio_lista_e_iva_sin_stock_y_no_costos(db):
    from app.models.masters import Salesperson
    from app.services.commercial_agent_context import CommercialContextService

    sales = Salesperson.create(name="Vendedora Norte")
    client = _mkclient(
        name="Cliente Contexto",
        lista_precios=1,
        descuento=10.0,
        salesperson=sales,
    )
    product = _mkproduct()
    other = _mkclient(name="Otro Cliente Secreto", cuit="30700003002")
    assert other.id != client.id
    opp = _mkop(client, product)

    facts = CommercialContextService(_settings()).build(
        client_id=client.id,
        opportunity_id=opp.id,
        as_of=date(2026, 11, 30),
    )

    assert facts["fecha_corte"] == "2026-11-30"
    assert facts["cliente"]["nombre"] == "Cliente Contexto"
    assert facts["cliente"]["vendedor"] == "Vendedora Norte"
    assert facts["oportunidad"]["motivo"] == "sin_recompra"

    item = facts["productos"][0]
    assert item["id"] == product.id
    assert item["nombre"] == "Bolsas de fécula nativa"
    assert item["unidad"] == "bolsa"
    assert item["moneda"] == "ARS"
    # Lista 15000 con descuento registrado 10% -> neto 13500; IVA 21% -> 16335.
    assert item["precio_unitario_neto"] == "13500.00"
    assert item["iva_porcentaje"] == 21.0
    assert item["precio_unitario_con_iva"] == "16335.00"
    # El módulo de stock no está implementado: los hechos no exponen stock.
    assert "stock_kg" not in item
    assert "stock_disponible" not in item

    dumped = json.dumps(facts, ensure_ascii=False, default=str)
    # Nunca se exponen costos internos, stock ni datos de otros clientes.
    assert "9999" not in dumped
    assert "costo" not in dumped.casefold()
    assert "stock" not in dumped.casefold()
    assert "Otro Cliente Secreto" not in dumped


@pytest.mark.parametrize(
    ("lista", "precio_lista", "esperado_neto", "esperado_con_iva"),
    [
        (2, 18000.0, "16200.00", "19602.00"),
        (3, 16000.0, "14400.00", "17424.00"),
        (4, 14000.0, "12600.00", "15246.00"),
    ],
)
def test_contexto_usa_la_lista_de_precios_del_cliente(
    db, lista, precio_lista, esperado_neto, esperado_con_iva
):
    from app.services.commercial_agent_context import CommercialContextService

    client = _mkclient(
        name=f"Cliente Lista {lista}",
        cuit=f"3070000310{lista}",
        lista_precios=lista,
        descuento=10.0,
    )
    product = _mkproduct(
        lista1=15000.0,
        lista2=18000.0,
        lista3=16000.0,
        lista4=14000.0,
        base=14000.0,
    )
    opp = _mkop(client, product)

    facts = CommercialContextService(_settings()).build(
        client_id=client.id,
        opportunity_id=opp.id,
        as_of=date(2026, 11, 30),
    )

    item = facts["productos"][0]
    # La lista del cliente manda: con 10% de descuento y 21% de IVA.
    assert item["precio_unitario_neto"] == esperado_neto
    assert item["iva_porcentaje"] == 21.0
    assert item["precio_unitario_con_iva"] == esperado_con_iva
    assert "13500.00" not in json.dumps(facts, ensure_ascii=False, default=str)


def test_prompt_v4_apunta_a_vender_cotiza_la_lista_del_cliente_y_no_habla_de_stock():
    from app.services.commercial_agent_contract import (
        PROMPT_VERSION,
        build_agent_messages,
    )

    facts, _ = _facts_and_products()
    messages = build_agent_messages(
        objective="respuesta",
        facts=facts,
        history=[
            {
                "rol": "asistente",
                "direccion": "outbound",
                "texto": "Hola, soy la asistente comercial de Gabriela en FEMAG.",
            }
        ],
        client_message="hola, ¿qué querés?",
    )

    system = messages[0]["content"]
    user = messages[1]["content"]
    assert PROMPT_VERSION == 4
    assert "Versión de prompt: 4" in system
    assert "retomar el contacto y avanzar hacia una venta" in system
    assert "No esperes que el cliente te diga qué evaluar" in system
    assert "lista de precios asignada al cliente" in system
    # El stock no está implementado: el prompt nunca afirma falta de stock.
    assert '"stock_disponible" es false' not in system
    assert "No hay datos de stock" in system
    assert "no afirmes que falta stock" in system
    assert "proponé retomar lo que venía comprando" in system
    assert "No calcules totales, subtotales ni importes por cantidad" in system
    assert "No inventes nombres de personas, áreas, empresas" in system
    assert "No inventes ni derives nombres de personas" in system
    assert "Escribí siempre en español argentino" in system
    assert "tono cercano y natural" in system
    assert "no vuelvas a saludar" in system
    assert "no repitas el precio si ya lo cotizaste" in system
    assert "No termines con preguntas genéricas" in system
    # Identidad: asistente de Gabriela en FEMAG, sin derivar a un vendedor.
    assert "Sos la asistente comercial de Gabriela en FEMAG" in system
    assert "Nunca digas ser Gabriela, una persona ni un vendedor" in system
    assert "No ofrezcas pasar la consulta a un vendedor ni digas que ya la derivaste" in system
    assert "decí que se lo confirmamos" in system
    assert "ofrecé que FEMAG confirme el total" in system
    assert "un vendedor de FEMAG" not in system
    assert '"objetivo": "respuesta"' in user
    assert '"mensaje_cliente": "hola, ¿qué querés?"' in user


def test_contexto_rechaza_cliente_inactivo_y_oportunidad_ajena(db):
    from app.services.commercial_agent_context import CommercialContextService

    inactive = _mkclient(name="Inactivo", cuit="30700003003", active=False)
    product = _mkproduct()
    _mkop(inactive, product)
    with pytest.raises(ValueError):
        CommercialContextService(_settings()).build(client_id=inactive.id)

    client = _mkclient(name="Activo", cuit="30700003004")
    other = _mkclient(name="Ajeno", cuit="30700003005")
    opp = _mkop(other, product)
    with pytest.raises(ValueError):
        CommercialContextService(_settings()).build(
            client_id=client.id, opportunity_id=opp.id
        )


def test_contexto_agrega_productos_recientes_del_cliente_sin_duplicar(db):
    from app.models.load_orders import (
        LoadOrder,
        LoadOrderDestination,
        LoadOrderProduct,
    )
    from app.models.masters import Carrier, ClientAddress, Driver, Truck
    from app.services.commercial_agent_context import CommercialContextService

    client = _mkclient(name="Comprador", cuit="30700003006")
    address = ClientAddress.create(
        client=client,
        address_type="entrega",
        province="Misiones",
        city="Posadas",
        address="Calle 1",
    )
    main_product = _mkproduct(name="Producto Principal")
    other_product = _mkproduct(name="Producto Historico")
    carrier = Carrier.create(name="TRANSP")
    driver = Driver.create(name="CHOF", carrier=carrier)
    truck = Truck.create(domain="AB123CD", carrier=carrier)
    order = LoadOrder.create(
        order_number=9001,
        date=date(2026, 11, 10),
        client=client,
        delivery_address=address,
        carrier=carrier,
        driver=driver,
        truck=truck,
        status=LoadOrder.STATUS_ISSUED,
    )
    dest = LoadOrderDestination.create(
        order=order, client=client, delivery_address=address, sequence=1
    )
    for product in (main_product, other_product):
        LoadOrderProduct.create(
            order=order,
            destination=dest,
            product=product,
            quantity=10,
            unit=product.unit,
            precio_neto_unitario=100,
            neto_subtotal=1000,
            descuento_importe=0,
            neto_gravado=1000,
            iva_porcentaje=21,
            iva_importe=210,
            total=1210,
        )
    opp = _mkop(client, main_product)

    facts = CommercialContextService(
        _settings(max_context_products=5)
    ).build(
        client_id=client.id,
        opportunity_id=opp.id,
        as_of=date(2026, 11, 30),
    )

    names = [item["nombre"] for item in facts["productos"]]
    assert names == ["Producto Principal", "Producto Historico"]


# ---------------------------------------------------------------------------
# Opt-out
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "No me escribas más",
        "no me mandes mensajes por favor",
        "No quiero recibir más mensajes",
        "Deme de baja del servicio",
        "STOP",
        "baja",
        "Dejen de escribirme",
    ],
)
def test_opt_out_detectado(text):
    from app.services.commercial_conversation_service import detect_opt_out

    assert detect_opt_out(text) is True


@pytest.mark.parametrize(
    "text",
    [
        "Hola, ¿me pasás el precio?",
        "No escribí nada todavía, te consulto",
        "Necesito una baja de precio",
        "¿Hay stock disponible?",
    ],
)
def test_opt_out_no_se_confunde_con_consultas(text):
    from app.services.commercial_conversation_service import detect_opt_out

    assert detect_opt_out(text) is False


# ---------------------------------------------------------------------------
# Contrato estricto
# ---------------------------------------------------------------------------


def _facts_and_products():
    facts = {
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
            }
        ],
    }
    return facts, facts["productos"]


def _parse(raw, *, client_text="", history=()):
    from app.services.commercial_agent_contract import parse_agent_reply

    facts, products = _facts_and_products()
    return parse_agent_reply(
        raw,
        facts=facts,
        allowed_products=products,
        client_text=client_text,
        history_texts=history,
    )


def test_contrato_acepta_respuesta_con_numeros_respaldados():
    reply = _parse(
        json.dumps(
            _reply(
                mensaje=(
                    "El precio es $ 13.500 neto por bolsa, más IVA 21% "
                    "($ 16.335 con IVA). ¿Qué cantidad necesita?"
                )
            ),
            ensure_ascii=False,
        )
    )
    assert reply.status == "ok"
    assert reply.action == "responder"
    assert "13.500" in reply.message


def test_contrato_rechaza_numero_inventado():
    reply = _parse(
        json.dumps(
            _reply(mensaje="Te lo dejo en $ 12.000 por bolsa."),
            ensure_ascii=False,
        )
    )
    assert reply.status == "invalida"
    assert "numero_sin_respaldo" in reply.issues
    assert reply.escalation_reason == "respuesta_no_valida"


@pytest.mark.parametrize(
    "mensaje",
    [
        "Te hago un descuento especial.",
        "Te confirmo la entrega mañana.",
        "Te garantizo el crédito a 30 días.",
        "Quedó confirmado tu pedido.",
    ],
)
def test_contrato_rechaza_compromisos_prohibidos(mensaje):
    reply = _parse(json.dumps(_reply(mensaje=mensaje), ensure_ascii=False))
    assert reply.status == "invalida"
    assert "compromiso_no_permitido" in reply.issues


def test_contrato_permite_mencionar_descuento_para_negarlo():
    reply = _parse(
        json.dumps(
            _reply(
                mensaje=(
                    "No puedo otorgar descuentos por este medio; si lo necesita, "
                    "lo paso con una persona del equipo comercial."
                )
            ),
            ensure_ascii=False,
        )
    )
    assert reply.status == "ok"


def test_contrato_escalamiento_valido_y_variantes_invalidas():
    _, products = _facts_and_products()
    from app.services.commercial_agent_contract import parse_agent_reply

    facts, products = _facts_and_products()
    escalate = _reply(
        accion="escalar",
        mensaje="",
        motivo_escalamiento="solicita_negociar",
        detalle_escalamiento="Pide precio especial por 20 bolsas.",
    )
    ok = parse_agent_reply(json.dumps(escalate), facts=facts, allowed_products=products)
    assert ok.status == "escalar"
    assert ok.escalation_reason == "solicita_negociar"

    with_message = dict(escalate, mensaje="Lo paso con un asesor.")
    bad = parse_agent_reply(
        json.dumps(with_message), facts=facts, allowed_products=products
    )
    assert bad.status == "invalida"
    assert "mensaje_en_escalamiento" in bad.issues

    no_reason = dict(escalate, motivo_escalamiento=None)
    bad = parse_agent_reply(json.dumps(no_reason), facts=facts, allowed_products=products)
    assert bad.status == "invalida"

    otro_sin_detalle = dict(
        escalate,
        motivo_escalamiento="otro",
        detalle_escalamiento=None,
    )
    bad = parse_agent_reply(
        json.dumps(otro_sin_detalle), facts=facts, allowed_products=products
    )
    assert bad.status == "invalida"

    responder_con_motivo = _reply(motivo_escalamiento="reclamo")
    bad = parse_agent_reply(
        json.dumps(responder_con_motivo), facts=facts, allowed_products=products
    )
    assert bad.status == "invalida"


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "no es json",
        "[]",
        '{"schema_version": 2}',
        '{"schema_version": 1, "accion": "responder", "accion": "escalar"}',
        json.dumps(_reply(mensaje="x" * 701)),
        json.dumps(_reply(extra=1)),
        json.dumps(_reply(schema_version=float("nan"))),
    ],
)
def test_contrato_rechaza_respuestas_mal_formadas(raw):
    reply = _parse(raw)
    assert reply.status == "invalida"


def test_contrato_acepta_json_entre_markdown_y_senales_validas():
    raw = "```json\n" + json.dumps(
        _reply(
            senales=[
                {
                    "tipo": "intencion_pedido",
                    "producto": "Bolsas de fécula nativa",
                    "detalle": "Quiere 10 bolsas",
                    "fecha": None,
                    "hora": None,
                },
                {
                    "tipo": "motivo_no_compra",
                    "producto": "Producto inexistente",
                    "detalle": "Dijo que no lo consigue",
                    "fecha": None,
                    "hora": None,
                },
            ]
        ),
        ensure_ascii=False,
    ) + "\n```"
    reply = _parse(raw)
    assert reply.status == "ok"
    assert len(reply.signals) == 2
    first, second = reply.signals
    assert first.product_id == 7
    assert first.producto_en_contexto is True
    assert second.product_id is None
    assert second.producto_en_contexto is False
    assert "senal_producto_no_en_contexto" in reply.issues


def test_contrato_rechaza_senal_con_tipo_desconocido():
    reply = _parse(
        json.dumps(
            _reply(
                senales=[
                    {
                        "tipo": "inventado",
                        "producto": None,
                        "detalle": "algo",
                        "fecha": None,
                        "hora": None,
                    }
                ]
            )
        )
    )
    assert reply.status == "invalida"


@pytest.mark.parametrize(
    "mensaje",
    [
        "El cliente pidió approximately bolsas.",
        "El cliente manifested interés en el producto.",
        "Hola, 对齐 el precio.",
        "Olá, não temos o produto.",
        "Gracias, obrigado por la consulta.",
    ],
)
def test_contrato_rechaza_mensaje_en_otro_idioma(mensaje):
    reply = _parse(json.dumps(_reply(mensaje=mensaje), ensure_ascii=False))
    assert reply.status == "invalida"
    assert "idioma_no_espanol" in reply.issues


@pytest.mark.parametrize(
    "mensaje",
    [
        "El cliente(dp)pinta que ya había informado la fecha acordada.",
        "puedoCotizarle bolsas de fécula.",
        "Hola\u200b, te paso el precio.",
        "Hola \ufffd te paso el precio.",
    ],
)
def test_contrato_rechaza_mensaje_con_texto_corrupto(mensaje):
    reply = _parse(json.dumps(_reply(mensaje=mensaje), ensure_ascii=False))
    assert reply.status == "invalida"
    assert "texto_corrupto" in reply.issues


def test_contrato_rechaza_detalle_de_senal_corrupto():
    reply = _parse(
        json.dumps(
            _reply(
                senales=[
                    {
                        "tipo": "objecion",
                        "producto": None,
                        "detalle": (
                            "El cliente(dp)pinta que ya había informado la "
                            "fecha acordada."
                        ),
                        "fecha": None,
                        "hora": None,
                    }
                ]
            ),
            ensure_ascii=False,
        )
    )
    assert reply.status == "invalida"
    assert "texto_corrupto" in reply.issues


def test_contrato_rechaza_detalle_de_senal_en_otro_idioma():
    reply = _parse(
        json.dumps(
            _reply(
                senales=[
                    {
                        "tipo": "objecion",
                        "producto": None,
                        "detalle": "El cliente manifested una objeción.",
                        "fecha": None,
                        "hora": None,
                    }
                ]
            ),
            ensure_ascii=False,
        )
    )
    assert reply.status == "invalida"
    assert "idioma_no_espanol" in reply.issues


def test_contrato_rechaza_detalle_de_escalamiento_corrupto():
    reply = _parse(
        json.dumps(
            _reply(
                accion="escalar",
                mensaje="",
                motivo_escalamiento="otro",
                detalle_escalamiento="Pide pre(dp)cio especial.",
            ),
            ensure_ascii=False,
        )
    )
    assert reply.status == "invalida"
    assert "texto_corrupto" in reply.issues


def test_contrato_acepta_espanol_con_acentos_simbolos_y_parentesis():
    reply = _parse(
        json.dumps(
            _reply(
                mensaje=(
                    "¡Hola! Te paso el precio ($ 13.500 neto, IVA 21%): "
                    "¿te aviso por WhatsApp? (IVA incluido)"
                )
            ),
            ensure_ascii=False,
        )
    )
    assert reply.status == "ok"


# ---------------------------------------------------------------------------
# Primer contacto (servicio)
# ---------------------------------------------------------------------------


def test_primer_contacto_simulacion_no_escribe_y_pide_contrato(db):
    from app.models.commercial_agent import (
        CommercialConversation,
        CommercialMessage,
        CommercialSignal,
    )

    client = _mkclient()
    product = _mkproduct()
    opp = _mkop(client, product)
    provider = _provider(_reply())

    result = _service().draft_first_contact(
        opportunity_id=opp.id, save=False, provider=provider
    )

    assert result["modo"] == "simulacion"
    assert result["estado"] == "ok"
    assert result["accion"] == "responder"
    assert "asistente comercial de Gabriela en FEMAG" in result["mensaje"]
    assert provider.calls == 1
    assert CommercialConversation.select().count() == 0
    assert CommercialMessage.select().count() == 0
    assert CommercialSignal.select().count() == 0

    request = provider.requests[0]
    system = request.messages[0]["content"]
    user = request.messages[1]["content"]
    assert "asistente comercial de Gabriela en FEMAG" in system
    assert "Nunca digas ser Gabriela, una persona ni un vendedor" in system
    assert '"objetivo": "primer_contacto"' in user
    assert "Bolsas de fécula nativa" in user
    assert "15000.00" in user
    assert request.json_marker == '"schema_version"'


def test_primer_contacto_guardado_e_idempotente(db):
    from app.models.agent import AgentUsage
    from app.models.commercial_agent import (
        CommercialConversation,
        CommercialMessage,
    )

    client = _mkclient()
    product = _mkproduct()
    opp = _mkop(client, product)
    provider = _provider(_reply())

    result = _service().draft_first_contact(
        opportunity_id=opp.id, save=True, provider=provider
    )

    assert result["modo"] == "guardado"
    assert result["estado"] == "ok"
    conversation = CommercialConversation.get_by_id(result["conversacion_id"])
    assert conversation.status == CommercialConversation.STATUS_DRAFT
    assert conversation.client_id == client.id
    assert conversation.opportunity_id == opp.id
    assert conversation.product_id == product.id
    assert conversation.client_phone == "5493764000001"

    message = CommercialMessage.get_by_id(result["mensaje_id"])
    assert message.direction == CommercialMessage.DIRECTION_OUTBOUND
    assert message.role == CommercialMessage.ROLE_ASSISTANT
    assert message.status == CommercialMessage.STATUS_DRAFT
    assert message.seq == 1
    assert message.body == result["mensaje"]
    assert message.payload["objetivo"] == "primer_contacto"

    usage = list(AgentUsage.select())
    assert len(usage) == 1
    assert usage[0].feature == "comercial_whatsapp"
    assert usage[0].user_id is None

    second = _service().draft_first_contact(
        opportunity_id=opp.id, save=True, provider=_provider()
    )
    assert second["estado"] == "omitida"
    assert second["motivo"] == "borrador_existente"
    assert second["mensaje_id"] == message.id
    assert CommercialConversation.select().count() == 1
    assert CommercialMessage.select().count() == 1


def test_primer_contacto_invalido_escala_y_no_manda_nada(db):
    from app.models.commercial_agent import (
        CommercialConversation,
        CommercialMessage,
        CommercialSignal,
    )

    client = _mkclient()
    product = _mkproduct()
    opp = _mkop(client, product)
    provider = _provider(
        json.dumps(_reply(mensaje="Te lo dejo en $ 12.000 por bolsa."))
    )

    result = _service().draft_first_contact(
        opportunity_id=opp.id, save=True, provider=provider
    )

    assert result["estado"] == "invalida"
    assert "numero_sin_respaldo" in result["problemas"]
    conversation = CommercialConversation.get_by_id(result["conversacion_id"])
    assert conversation.status == CommercialConversation.STATUS_ESCALATED
    assert conversation.escalation_reason == "respuesta_no_valida"
    assert CommercialMessage.select().count() == 0
    escalation = CommercialSignal.get_by_id(result["escalamiento_id"])
    assert escalation.kind == CommercialSignal.KIND_ESCALATION
    assert escalation.detail["problemas"] == ["numero_sin_respaldo"]


def test_primer_contacto_ia_apagada_no_escribe(db):
    from app.models.commercial_agent import CommercialConversation
    from app.services.ai_provider import DisabledProvider

    client = _mkclient()
    product = _mkproduct()
    opp = _mkop(client, product)

    result = _service().draft_first_contact(
        opportunity_id=opp.id, save=True, provider=DisabledProvider()
    )

    assert result["estado"] == "proveedor_no_disponible"
    assert result["problemas"] == ["proveedor_deshabilitado"]
    assert CommercialConversation.select().count() == 0


def test_primer_contacto_respeta_conversacion_bloqueada(db):
    from app.models.commercial_agent import CommercialConversation

    client = _mkclient()
    product = _mkproduct()
    opp = _mkop(client, product)
    CommercialConversation.create(
        conversation_key=f"femag:test:{client.id}",
        instance_id="test",
        client_id=client.id,
        client_name=client.name,
        status=CommercialConversation.STATUS_OPT_OUT,
    )

    result = _service().draft_first_contact(
        opportunity_id=opp.id, save=True, provider=_provider()
    )
    assert result["estado"] == "omitida"
    assert result["motivo"] == "conversacion_opt_out"


@pytest.mark.parametrize("save", [False, True])
def test_primer_contacto_respeta_conversacion_abierta(db, save):
    from app.models.commercial_agent import (
        CommercialConversation,
        CommercialMessage,
        CommercialSignal,
    )

    client = _mkclient()
    product = _mkproduct()
    opp = _mkop(client, product)
    conversation = CommercialConversation.create(
        conversation_key=f"femag:test:{client.id}",
        instance_id="test",
        client_id=client.id,
        client_name=client.name,
        status=CommercialConversation.STATUS_OPEN,
    )
    provider = _provider()

    result = _service().draft_first_contact(
        opportunity_id=opp.id, save=save, provider=provider
    )

    assert result["estado"] == "omitida"
    assert result["motivo"] == "conversacion_abierta"
    assert result["conversacion_id"] == conversation.id
    assert provider.calls == 0
    assert CommercialConversation.select().count() == 1
    assert CommercialMessage.select().count() == 0
    assert CommercialSignal.select().count() == 0


# ---------------------------------------------------------------------------
# Respuesta a un entrante
# ---------------------------------------------------------------------------


def _open_conversation(db, *, client=None, product=None):
    """Crea cliente/producto/oportunidad y una conversación ya abierta."""

    from app.models.commercial_agent import CommercialConversation

    client = client or _mkclient(descuento=10.0)
    product = product or _mkproduct()
    opp = _mkop(client, product)
    conversation = CommercialConversation.create(
        conversation_key=f"femag:test:{client.id}",
        instance_id="test",
        client_id=client.id,
        client_name=client.name,
        client_phone=client.whatsapp_phone,
        opportunity_id=opp.id,
        product_id=product.id,
        status=CommercialConversation.STATUS_OPEN,
    )
    return client, product, opp, conversation


def _reply_with_price(**overrides):
    base = _reply(
        mensaje=(
            "El precio vigente es $ 13.500 neto por bolsa, más IVA 21% "
            "($ 16.335 con IVA). ¿Cuántas bolsas necesita?"
        ),
        senales=[
            {
                "tipo": "intencion_pedido",
                "producto": "Bolsas de fécula nativa",
                "detalle": "Consultó precio para un pedido",
                "fecha": None,
                "hora": None,
            }
        ],
    )
    base.update(overrides)
    return base


def test_respuesta_guarda_entrante_borrador_y_senales(db):
    from app.models.commercial_agent import (
        CommercialConversation,
        CommercialMessage,
        CommercialSignal,
    )

    client, product, _opp, conversation = _open_conversation(db)
    provider = _provider(json.dumps(_reply_with_price(), ensure_ascii=False))

    result = _service().reply_to_inbound(
        text="Hola, ¿me pasás el precio?",
        client_id=client.id,
        save=True,
        provider=provider,
        gateway_message_id="GW-1",
    )

    assert result["estado"] == "ok"
    assert result["accion"] == "responder"
    assert "13.500" in result["mensaje"]

    messages = list(
        CommercialMessage.select().order_by(CommercialMessage.seq.asc())
    )
    assert [m.direction for m in messages] == ["inbound", "outbound"]
    inbound, outbound = messages
    assert inbound.seq == 1
    assert inbound.role == "cliente"
    assert inbound.status == CommercialMessage.STATUS_RECEIVED
    assert inbound.dedupe_key == "gw:GW-1"
    assert inbound.gateway_message_id == "GW-1"
    assert outbound.seq == 2
    assert outbound.status == CommercialMessage.STATUS_DRAFT
    assert outbound.body == result["mensaje"]

    signals = list(CommercialSignal.select())
    assert len(signals) == 1
    assert signals[0].kind == CommercialSignal.KIND_ORDER_INTENT
    assert signals[0].product_id == product.id
    assert signals[0].message_id == inbound.id

    conversation = CommercialConversation.get_by_id(conversation.id)
    assert conversation.status == CommercialConversation.STATUS_OPEN
    assert conversation.last_inbound_at is not None


def test_respuesta_deduplica_por_id_de_gateway(db):
    from app.models.commercial_agent import CommercialMessage

    client, _product, _opp, _conversation = _open_conversation(db)
    provider = _provider(json.dumps(_reply_with_price(), ensure_ascii=False))
    service = _service()
    first = service.reply_to_inbound(
        text="Hola, ¿me pasás el precio?",
        client_id=client.id,
        save=True,
        provider=provider,
        gateway_message_id="GW-1",
    )
    assert first["estado"] == "ok"

    second = service.reply_to_inbound(
        text="Hola, ¿me pasás el precio?",
        client_id=client.id,
        save=True,
        provider=_provider(),
        gateway_message_id="GW-1",
    )
    assert second["estado"] == "duplicado"
    assert provider.calls == 1
    assert CommercialMessage.select().count() == 2


def test_respuesta_opt_out_frena_sin_llamar_ia(db):
    from app.models.commercial_agent import (
        CommercialConversation,
        CommercialMessage,
        CommercialSignal,
    )

    client, _product, _opp, conversation = _open_conversation(db)

    result = _service().reply_to_inbound(
        text="No me escribas más, por favor.",
        client_id=client.id,
        save=True,
        provider=_provider(),
    )

    assert result["estado"] == "opt_out"
    conversation = CommercialConversation.get_by_id(conversation.id)
    assert conversation.status == CommercialConversation.STATUS_OPT_OUT
    assert conversation.closed_reason == "opt_out"
    messages = list(CommercialMessage.select())
    assert len(messages) == 1
    assert messages[0].direction == "inbound"
    signal = CommercialSignal.get()
    assert signal.kind == CommercialSignal.KIND_OPT_OUT

    again = _service().reply_to_inbound(
        text="Hola?",
        client_id=client.id,
        save=True,
        provider=_provider(),
    )
    assert again["estado"] == "omitida"
    assert again["motivo"] == "conversacion_opt_out"


def test_respuesta_escala_por_reclamo_y_pausa_la_conversacion(db):
    from app.models.commercial_agent import (
        CommercialConversation,
        CommercialMessage,
        CommercialSignal,
    )

    client, _product, _opp, conversation = _open_conversation(db)
    provider = _provider(
        json.dumps(
            _reply(
                accion="escalar",
                mensaje="",
                motivo_escalamiento="reclamo",
                detalle_escalamiento="Reclama por una entrega anterior.",
            ),
            ensure_ascii=False,
        )
    )

    result = _service().reply_to_inbound(
        text="Estoy cansado de reclamar y nadie me responde.",
        client_id=client.id,
        save=True,
        provider=provider,
    )

    assert result["estado"] == "escalar"
    assert result["motivo_escalamiento"] == "reclamo"
    conversation = CommercialConversation.get_by_id(conversation.id)
    assert conversation.status == CommercialConversation.STATUS_ESCALATED
    assert conversation.escalation_reason == "reclamo"
    # Sólo queda el entrante; no se manda nada automático.
    messages = list(CommercialMessage.select())
    assert [m.direction for m in messages] == ["inbound"]
    escalation = CommercialSignal.get()
    assert escalation.kind == CommercialSignal.KIND_ESCALATION
    assert escalation.detail["motivo"] == "reclamo"


def test_respuesta_invalida_escala_sin_enviar(db):
    from app.models.commercial_agent import (
        CommercialConversation,
        CommercialMessage,
        CommercialSignal,
    )

    client, _product, _opp, conversation = _open_conversation(db)
    provider = _provider("esto no es json")

    result = _service().reply_to_inbound(
        text="¿Me pasás el precio?",
        client_id=client.id,
        save=True,
        provider=provider,
    )

    assert result["estado"] == "invalida"
    conversation = CommercialConversation.get_by_id(conversation.id)
    assert conversation.status == CommercialConversation.STATUS_ESCALATED
    assert conversation.escalation_reason == "respuesta_no_valida"
    messages = list(CommercialMessage.select())
    assert [m.direction for m in messages] == ["inbound"]
    escalation = CommercialSignal.get()
    assert "json_invalido" in escalation.detail["problemas"]


def test_respuesta_con_senal_corrupta_escala_sin_enviar(db):
    from app.models.commercial_agent import (
        CommercialConversation,
        CommercialMessage,
        CommercialSignal,
    )

    client, _product, _opp, conversation = _open_conversation(db)
    provider = _provider(
        json.dumps(
            _reply_with_price(
                senales=[
                    {
                        "tipo": "objecion",
                        "producto": None,
                        "detalle": (
                            "El cliente(dp)pinta que ya había informado la "
                            "fecha acordada."
                        ),
                        "fecha": None,
                        "hora": None,
                    }
                ]
            ),
            ensure_ascii=False,
        )
    )

    result = _service().reply_to_inbound(
        text="¿Me pasás el precio?",
        client_id=client.id,
        save=True,
        provider=provider,
    )

    assert result["estado"] == "invalida"
    conversation = CommercialConversation.get_by_id(conversation.id)
    assert conversation.status == CommercialConversation.STATUS_ESCALATED
    assert conversation.escalation_reason == "respuesta_no_valida"
    messages = list(CommercialMessage.select())
    assert [m.direction for m in messages] == ["inbound"]
    escalation = CommercialSignal.get()
    assert "texto_corrupto" in escalation.detail["problemas"]


def test_respuesta_conversacion_pausada_por_humano_no_responde(db):
    from app.models.commercial_agent import CommercialConversation, CommercialMessage

    client, _product, _opp, conversation = _open_conversation(db)
    conversation.status = CommercialConversation.STATUS_PAUSED_HUMAN
    conversation.save()

    result = _service().reply_to_inbound(
        text="¿Me pasás el precio?",
        client_id=client.id,
        save=True,
        provider=_provider(),
    )

    assert result["estado"] == "omitida"
    assert result["motivo"] == "conversacion_pausada_humano"
    assert CommercialMessage.select().count() == 0


def test_respuesta_guarda_entrante_si_la_ia_no_esta_disponible(db):
    from app.models.commercial_agent import CommercialConversation, CommercialMessage
    from app.services.ai_provider import DisabledProvider

    client, _product, _opp, conversation = _open_conversation(db)

    result = _service().reply_to_inbound(
        text="¿Me pasás el precio?",
        client_id=client.id,
        save=True,
        provider=DisabledProvider(),
    )

    assert result["estado"] == "proveedor_no_disponible"
    messages = list(CommercialMessage.select())
    assert [m.direction for m in messages] == ["inbound"]
    conversation = CommercialConversation.get_by_id(conversation.id)
    assert conversation.status == CommercialConversation.STATUS_OPEN


def test_respuesta_simulacion_sin_persistir(db):
    from app.models.commercial_agent import CommercialMessage

    client = _mkclient()
    result = _service().reply_to_inbound(
        text="Hola, ¿qué hacen?",
        client_id=client.id,
        save=False,
        provider=_provider(
            json.dumps(
                _reply(
                    mensaje="Hola, soy la asistente comercial de Gabriela en FEMAG. ¿En qué puedo ayudarlo?"
                ),
                ensure_ascii=False,
            )
        ),
    )
    assert result["modo"] == "simulacion"
    assert result["estado"] == "ok"
    assert CommercialMessage.select().count() == 0


def test_respuesta_sin_conversacion_no_guarda_y_mensaje_largo_se_omite(db):
    client = _mkclient()

    missing = _service().reply_to_inbound(
        text="Hola",
        client_id=client.id,
        save=True,
        provider=_provider(),
    )
    assert missing["estado"] == "omitida"
    assert missing["motivo"] == "sin_conversacion"

    long_reply = _service().reply_to_inbound(
        text="a" * 4001,
        client_id=client.id,
        save=False,
        provider=_provider(),
    )
    assert long_reply["estado"] == "omitida"
    assert long_reply["motivo"] == "mensaje_largo"


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def test_cli_reconoce_draft_y_reply():
    from app.jobs.commercial_agent import build_parser

    parser = build_parser()
    draft = parser.parse_args(["draft", "--opportunity-id", "5"])
    assert draft.command == "draft"
    assert draft.opportunity_id == 5
    assert draft.save is False

    reply = parser.parse_args(
        ["reply", "--client-id", "3", "--message", "Hola", "--save"]
    )
    assert reply.command == "reply"
    assert reply.client_id == 3
    assert reply.message == "Hola"
    assert reply.save is True
    assert reply.conversation_id is None
