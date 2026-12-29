"""Registro de uso de la captura de foto/PDF sin consumir cupo (#1110).

La captura registra una fila por llamada a la IA cuando recibe un
``AIUsageContext``, pero nunca reserva ni descuenta el cupo diario del
asistente. Si la base falla al registrar, la captura sigue igual.
"""

from __future__ import annotations

import io
import json
import logging
import os
import socket
import urllib.error
import urllib.request
from decimal import Decimal
from io import BytesIO
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PIL import Image

from conftest import _crear_usuario, _master_data

from app.models.agent import AgentUsage, AgentUsageDaily
from app.models.load_orders import (
    LoadOrder,
    LoadOrderDestination,
    LoadOrderPallet,
    LoadOrderPalletAllocation,
    LoadOrderProduct,
)
from app.models.security import User
from app.models.system import AppParameter
from app.services import order_capture_ai_service
from app.services.ai_provider import AIUsage
from app.services.ai_usage_service import (
    AIUsageContext,
    argentina_day,
)
from app.services.auth_service import AuthService
from app.services.order_capture_ai_service import (
    CaptureDisabledError,
    CaptureInputError,
    CaptureLineContext,
    CaptureProviderError,
    extract_capture,
    load_capture_config,
)
from webapp import capture_rate_limit, create_app

PASSWORD = "clave-de-prueba-123"

CAPTURE_ENV = (
    "FEMAG_ORDER_CAPTURE_AI_PROVIDER",
    "FEMAG_ORDER_CAPTURE_AI_API_KEY",
    "FEMAG_ORDER_CAPTURE_AI_MODEL",
    "FEMAG_ORDER_CAPTURE_AI_BASE_URL",
    "FEMAG_ORDER_CAPTURE_RATE_LIMIT_PER_HOUR",
)


@pytest.fixture(autouse=True)
def _reset_capture_state(monkeypatch):
    capture_rate_limit.reset()
    for name in CAPTURE_ENV:
        monkeypatch.delenv(name, raising=False)
    yield
    capture_rate_limit.reset()


# ----------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------


def _enable_capture(monkeypatch, **overrides):
    from dataclasses import replace

    monkeypatch.setenv("FEMAG_ORDER_CAPTURE_AI_PROVIDER", "minimax")
    monkeypatch.setenv("FEMAG_ORDER_CAPTURE_AI_API_KEY", "clave-de-prueba")
    monkeypatch.setenv(
        "FEMAG_ORDER_CAPTURE_AI_BASE_URL", "https://api.minimax.test/v1"
    )
    config = load_capture_config()
    return replace(config, **overrides) if overrides else config


def _png_bytes():
    buffer = BytesIO()
    Image.new("RGB", (120, 80), "white").save(buffer, format="PNG")
    return buffer.getvalue()


def _load_line():
    return CaptureLineContext(
        key="linea-1",
        product="Fecula de mandioca",
        client="Cliente FEMAG",
        destination="Ruta 12",
        quantity=60,
        unit="kg",
        pallets=1,
    )


def _valid_payload(*, order_number="11101", client="CLIENTE_MARCADO_1110"):
    return {
        "schema_version": 1,
        "orden_numero": order_number,
        "cliente_principal": client,
        "lineas": [
            {
                "line_key": "linea-1",
                "producto_texto": "Fecula de mandioca",
                "cliente_destino_texto": "Cliente FEMAG - Ruta 12",
                "match_status": "matched",
                "confianza": 0.9,
                "lotes": [
                    {
                        "lote": "08",
                        "fecha_elaboracion": "19/10/2026",
                        "pallets": 1,
                        "confianza": 0.9,
                    }
                ],
            }
        ],
    }


def _provider_response(content, *, usage=None):
    response = {
        "choices": [
            {
                "message": {"content": content},
                "finish_reason": "stop",
            }
        ],
        "base_resp": {"status_code": 0},
    }
    if usage is not None:
        response["usage"] = usage
    return response


def _json_response(payload, *, usage=None):
    return _provider_response(
        json.dumps(payload, ensure_ascii=False), usage=usage
    )


def _order_with_line(pallet_count=1, *, order_number=11101):
    data = _master_data()
    order = LoadOrder.create(
        order_number=order_number,
        client=data["client"],
        delivery_address=data["address"],
        carrier=data["carrier"],
        driver=data["driver"],
        truck=data["truck"],
    )
    destination = LoadOrderDestination.create(
        order=order,
        client=data["client"],
        delivery_address=data["address"],
        sequence=1,
    )
    line = LoadOrderProduct.create(
        order=order,
        destination=destination,
        product=data["product"],
        quantity=60 * pallet_count,
        unit="bolsa",
    )
    allocations = []
    for sequence in range(1, pallet_count + 1):
        pallet = LoadOrderPallet.create(order=order, sequence=sequence)
        allocations.append(
            LoadOrderPalletAllocation.create(
                pallet=pallet,
                destination=destination,
                product=data["product"],
                quantity=Decimal("60"),
                peso_unitario_kg=Decimal("25"),
            )
        )
    return data, order, destination, line, allocations


def _set_param(key, value):
    row, created = AppParameter.get_or_create(
        key=key, defaults={"value": str(value)}
    )
    if not created:
        row.value = str(value)
        row.save()
    return row


def _set_daily(day, scope, used):
    row, created = AgentUsageDaily.get_or_create(
        day=day, scope=scope, defaults={"used": used}
    )
    if not created:
        row.used = used
        row.save()
    return row


def _app():
    app = create_app(secret_key="secreto-de-prueba")
    app.config.update(TESTING=True)
    return app


def _login(client):
    AuthService().create_user(
        "operador_web_captura",
        PASSWORD,
        "Secretaría",
        display_name="operador_web_captura",
        actor="test",
    )
    return client.post(
        "/login",
        data={"username": "operador_web_captura", "password": PASSWORD},
    )


def _csrf(client, token):
    client.get(f"/orden/{token}")
    with client.session_transaction() as session:
        return session["femag_csrf_token"]


# ----------------------------------------------------------------------
# Webapp
# ----------------------------------------------------------------------


def test_webapp_registra_uso_con_usuario_y_workstation_sin_consumir_cupo(
    db, monkeypatch
):
    _, order, _, _, _ = _order_with_line()
    _enable_capture(monkeypatch)
    usage = {
        "prompt_tokens": 11,
        "completion_tokens": 7,
        "total_tokens": 18,
    }
    monkeypatch.setattr(
        order_capture_ai_service,
        "_post_json",
        lambda *args, **kwargs: _json_response(_valid_payload(), usage=usage),
    )
    client = _app().test_client()
    _login(client)
    csrf = _csrf(client, order.qr_token)
    image = _png_bytes()

    response = client.post(
        f"/orden/{order.qr_token}/importar",
        data={
            "csrf_token": csrf,
            "archivo": (BytesIO(image), "orden.png"),
        },
        content_type="multipart/form-data",
        environ_base={"REMOTE_ADDR": "10.11.12.13"},
    )

    assert response.status_code == 200
    user = User.get(User.username == "operador_web_captura")
    row = AgentUsage.get()
    assert row.feature == "captura_orden"
    assert row.user_id == user.id
    assert row.workstation == "10.11.12.13"
    assert row.provider == "minimax"
    assert row.model == "MiniMax-M3.1-Flash"
    assert row.tokens_in == 11
    assert row.tokens_out == 7
    assert row.tokens_total == 18
    assert row.result == "ok"
    assert AgentUsageDaily.select().count() == 0


# ----------------------------------------------------------------------
# Diálogo de escritorio
# ----------------------------------------------------------------------


def test_dialogo_import_capture_pasa_contexto_y_tarea_registra_fila(
    db, tmp_path, monkeypatch
):
    from PyQt5.QtWidgets import QApplication

    from app.services.load_order_traceability_service import (
        LoadOrderTraceabilityService,
    )
    from app.ui import load_order_traceability_dialog as dialog_module
    from app.ui.load_order_traceability_dialog import (
        LoadOrderTraceabilityDialog,
    )
    from app.ui.theme import Theme

    user = _crear_usuario("operador_escritorio", "Secretaría")
    _, order, _, line, _ = _order_with_line(pallet_count=1)
    path = tmp_path / "ARCHIVO_MARCADO_1110.png"
    path.write_bytes(_png_bytes())
    config = _enable_capture(monkeypatch)
    contexts = dialog_module.capture_line_contexts(order)
    payload = _valid_payload()
    payload["lineas"][0]["line_key"] = contexts[0].key
    usage = {
        "prompt_tokens": 5,
        "completion_tokens": 3,
        "total_tokens": 8,
    }
    monkeypatch.setattr(
        order_capture_ai_service,
        "_post_json",
        lambda *args, **kwargs: _json_response(payload, usage=usage),
    )
    monkeypatch.setattr(dialog_module, "load_theme", lambda: Theme.LIGHT)
    monkeypatch.setattr(
        dialog_module.QFileDialog,
        "getOpenFileName",
        lambda *args, **kwargs: (str(path), ""),
    )

    class _FakePool:
        def __init__(self):
            self.tasks = []

        def start(self, task):
            self.tasks.append(task)

    pool = _FakePool()
    monkeypatch.setattr(
        dialog_module,
        "QThreadPool",
        SimpleNamespace(globalInstance=lambda: pool),
    )
    app = QApplication.instance() or QApplication([])
    dialog = LoadOrderTraceabilityDialog(
        LoadOrderTraceabilityService(current_user="operador_escritorio"),
        order,
    )
    app.processEvents()

    dialog._import_capture()

    assert len(pool.tasks) == 1
    task = pool.tasks[0]
    assert task.usage_context == AIUsageContext(username="operador_escritorio")
    assert task.usage_context.workstation is None
    assert task.config == config
    assert task.filename == "ARCHIVO_MARCADO_1110.png"

    task.run()

    row = AgentUsage.get()
    assert row.feature == "captura_orden"
    assert row.user_id == user.id
    assert row.workstation == socket.gethostname()
    assert row.provider == "minimax"
    assert row.result == "ok"
    assert row.tokens_in == 5
    assert row.tokens_out == 3
    assert row.tokens_total == 8
    assert AgentUsageDaily.select().count() == 0
    dialog._set_capture_busy(False)
    dialog.close()


# ----------------------------------------------------------------------
# extract_capture
# ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "fail, expected_result",
    [
        ("timeout", "timeout"),
        ("rechazo", "rechazado"),
    ],
)
def test_extract_capture_error_del_proveedor_registra_codigo(
    db, monkeypatch, fail, expected_result
):
    user = _crear_usuario("operador_captura", "Secretaría")
    config = _enable_capture(monkeypatch)

    def fake_urlopen(http_request, timeout):
        if fail == "timeout":
            raise TimeoutError("SECRETO_EXCEPCION_TIMEOUT")
        raise urllib.error.HTTPError(
            http_request.full_url,
            400,
            "Bad Request",
            {},
            io.BytesIO(b'{"error": {"message": "SECRETO_RECHAZO"}}'),
        )

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)

    with pytest.raises(CaptureProviderError):
        extract_capture(
            _png_bytes(),
            "orden.png",
            "image/png",
            load_lines=[_load_line()],
            config=config,
            usage_context=AIUsageContext(username="operador_captura"),
        )

    row = AgentUsage.get()
    assert row.feature == "captura_orden"
    assert row.user_id == user.id
    assert row.result == expected_result
    assert row.tokens_in is None
    assert row.tokens_out is None
    assert row.tokens_total is None


@pytest.mark.parametrize(
    "content",
    [
        "esto no es json",
        json.dumps({"schema_version": 99, "lineas": []}),
    ],
)
def test_extract_capture_respuesta_invalida_registra_fila(db, monkeypatch, content):
    _crear_usuario("operador_captura", "Secretaría")
    config = _enable_capture(monkeypatch)
    monkeypatch.setattr(
        order_capture_ai_service,
        "_post_json",
        lambda *args, **kwargs: _provider_response(content),
    )

    with pytest.raises(CaptureProviderError):
        extract_capture(
            _png_bytes(),
            "orden.png",
            "image/png",
            load_lines=[_load_line()],
            config=config,
            usage_context=AIUsageContext(username="operador_captura"),
        )

    row = AgentUsage.get()
    assert row.feature == "captura_orden"
    assert row.result == "respuesta_invalida"


def test_extract_capture_sin_clave_no_registra(db, monkeypatch):
    monkeypatch.setenv("FEMAG_ORDER_CAPTURE_AI_PROVIDER", "minimax")
    monkeypatch.delenv("FEMAG_ORDER_CAPTURE_AI_API_KEY", raising=False)
    config = load_capture_config()

    with pytest.raises(CaptureDisabledError):
        extract_capture(
            _png_bytes(),
            "orden.png",
            "image/png",
            load_lines=[_load_line()],
            config=config,
            usage_context=AIUsageContext(username="operador_captura"),
        )

    assert AgentUsage.select().count() == 0


def test_extract_capture_archivo_invalido_no_registra(db, monkeypatch):
    config = _enable_capture(monkeypatch)
    called = {"value": False}

    def fail(*args, **kwargs):
        called["value"] = True
        return _json_response(_valid_payload())

    monkeypatch.setattr(order_capture_ai_service, "_post_json", fail)

    with pytest.raises(CaptureInputError):
        extract_capture(
            b"hola",
            "nota.txt",
            "text/plain",
            load_lines=[_load_line()],
            config=config,
            usage_context=AIUsageContext(username="operador_captura"),
        )

    assert called["value"] is False
    assert AgentUsage.select().count() == 0


def test_extract_capture_sin_usage_context_no_registra(db, monkeypatch):
    config = _enable_capture(monkeypatch)
    monkeypatch.setattr(
        order_capture_ai_service,
        "_post_json",
        lambda *args, **kwargs: _json_response(_valid_payload()),
    )

    proposal = extract_capture(
        _png_bytes(),
        "orden.png",
        "image/png",
        load_lines=[_load_line()],
        config=config,
    )

    assert len(proposal.lines) == 1
    assert AgentUsage.select().count() == 0
    assert AgentUsageDaily.select().count() == 0


def test_registro_fallando_no_cambia_la_propuesta(db, monkeypatch, caplog):
    config = _enable_capture(monkeypatch)
    image = _png_bytes()
    usage = AIUsage(tokens_in=5, tokens_out=3, tokens_total=8)
    monkeypatch.setattr(
        order_capture_ai_service,
        "_post_json",
        lambda *args, **kwargs: _json_response(
            _valid_payload(),
            usage={
                "prompt_tokens": usage.tokens_in,
                "completion_tokens": usage.tokens_out,
                "total_tokens": usage.tokens_total,
            },
        ),
    )
    line = _load_line()
    expected = extract_capture(
        image, "orden.png", "image/png", load_lines=[line], config=config
    )

    def boom(*args, **kwargs):
        raise RuntimeError("SECRETO_BASE_CAIDA")

    monkeypatch.setattr(AgentUsage, "create", boom)
    with caplog.at_level(logging.WARNING, logger="femag.ai"):
        got = extract_capture(
            image,
            "orden.png",
            "image/png",
            load_lines=[line],
            config=config,
            usage_context=AIUsageContext(username="operador_captura"),
        )

    assert got == expected
    assert AgentUsage.select().count() == 0
    assert "RuntimeError" in caplog.text
    assert "SECRETO_BASE_CAIDA" not in caplog.text


def test_registro_fallando_no_cambia_error_de_rechazo(db, monkeypatch):
    config = _enable_capture(monkeypatch)

    def fake_urlopen(http_request, timeout):
        raise urllib.error.HTTPError(
            http_request.full_url,
            400,
            "Bad Request",
            {},
            io.BytesIO(b'{"error": {"message": "SECRETO_RECHAZO"}}'),
        )

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    line = _load_line()
    with pytest.raises(CaptureProviderError) as sin_contexto:
        extract_capture(
            _png_bytes(),
            "orden.png",
            "image/png",
            load_lines=[line],
            config=config,
        )

    def boom(*args, **kwargs):
        raise RuntimeError("SECRETO_BASE_CAIDA")

    monkeypatch.setattr(AgentUsage, "create", boom)
    with pytest.raises(CaptureProviderError) as con_contexto:
        extract_capture(
            _png_bytes(),
            "orden.png",
            "image/png",
            load_lines=[line],
            config=config,
            usage_context=AIUsageContext(username="operador_captura"),
        )

    assert type(con_contexto.value) is type(sin_contexto.value)
    assert str(con_contexto.value) == str(sin_contexto.value)
    assert AgentUsage.select().count() == 0


def test_captura_con_cupo_agotado_funciona_y_no_toca_contadores(
    db, monkeypatch
):
    user = _crear_usuario("operador_captura", "Secretaría")
    config = _enable_capture(monkeypatch)
    monkeypatch.setattr(
        order_capture_ai_service,
        "_post_json",
        lambda *args, **kwargs: _json_response(_valid_payload()),
    )
    _set_param("ia.limite_diario_usuario", "0")
    _set_param("ia.limite_diario_global", "0")
    day = argentina_day()
    _set_daily(day, f"user:{user.id}", 5)
    _set_daily(day, "global", 5)

    proposal = extract_capture(
        _png_bytes(),
        "orden.png",
        "image/png",
        load_lines=[_load_line()],
        config=config,
        usage_context=AIUsageContext(
            username="operador_captura", workstation="PUESTO-1"
        ),
    )

    assert len(proposal.lines) == 1
    row = AgentUsage.get()
    assert row.feature == "captura_orden"
    assert row.user_id == user.id
    assert row.workstation == "PUESTO-1"
    assert row.result == "ok"
    assert AgentUsageDaily.select().count() == 2
    assert AgentUsageDaily.get(
        (AgentUsageDaily.day == day) & (AgentUsageDaily.scope == f"user:{user.id}")
    ).used == 5
    assert AgentUsageDaily.get(
        (AgentUsageDaily.day == day) & (AgentUsageDaily.scope == "global")
    ).used == 5


def test_datos_marcados_no_aparecen_en_tablas_ni_en_logs(
    db, monkeypatch, caplog
):
    _crear_usuario("operador_captura", "Secretaría")
    _enable_capture(monkeypatch)
    marked = [
        "CLIENTE_MARCADO_1110",
        "ARCHIVO_MARCADO_1110",
        "CLAVE_MARCADA_1110",
        "RESPUESTA_MARCADA_1110",
        "EXCEPCION_MARCADA_1110",
    ]
    monkeypatch.setenv("FEMAG_ORDER_CAPTURE_AI_API_KEY", "CLAVE_MARCADA_1110")
    config = load_capture_config()
    payload = _valid_payload(client="CLIENTE_MARCADO_1110")
    payload["orden_numero"] = "RESPUESTA_MARCADA_1110"
    payload["lineas"][0]["producto_texto"] = "RESPUESTA_MARCADA_1110"
    original_post_json = order_capture_ai_service._post_json
    monkeypatch.setattr(
        order_capture_ai_service,
        "_post_json",
        lambda *args, **kwargs: _json_response(payload),
    )
    caplog.set_level(logging.DEBUG)

    extract_capture(
        _png_bytes(),
        "ARCHIVO_MARCADO_1110.png",
        "image/png",
        load_lines=[_load_line()],
        client_name="CLIENTE_MARCADO_1110",
        config=config,
        usage_context=AIUsageContext(username="operador_captura"),
    )

    def failing_urlopen(http_request, timeout):
        raise TimeoutError("EXCEPCION_MARCADA_1110")

    monkeypatch.setattr(
        order_capture_ai_service, "_post_json", original_post_json
    )
    monkeypatch.setattr(urllib.request, "urlopen", failing_urlopen)
    with pytest.raises(CaptureProviderError):
        extract_capture(
            _png_bytes(),
            "ARCHIVO_MARCADO_1110.png",
            "image/png",
            load_lines=[_load_line()],
            client_name="CLIENTE_MARCADO_1110",
            config=config,
            usage_context=AIUsageContext(username="operador_captura"),
        )

    assert AgentUsage.select().count() == 2
    for row in AgentUsage.select().dicts():
        text = repr(row)
        for secret in marked:
            assert secret not in text
    for row in AgentUsageDaily.select().dicts():
        text = repr(row)
        for secret in marked:
            assert secret not in text
    for secret in marked:
        assert secret not in caplog.text
