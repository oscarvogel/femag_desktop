"""Puerto AIProvider, adaptador MiniMax y extracción de la captura (#1108)."""

from __future__ import annotations

import base64
import http.client
import io
import json
import logging
import os
import urllib.error
import urllib.request
from dataclasses import replace
from io import BytesIO
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PIL import Image

from app.services import order_capture_ai_service
from app.services.ai_provider import (
    AIProviderConnectionError,
    AIProviderDisabledError,
    AIProviderInvalidResponseError,
    AIProviderRejectedError,
    AIProviderTimeoutError,
    AIRequest,
    AIResponse,
    AIUsage,
    DisabledProvider,
    complete_logged,
)
from app.services.ai_provider_minimax import (
    MinimaxConfig,
    MinimaxProvider,
    provider_error_detail,
)
from app.services.order_capture_ai_service import (
    CaptureDisabledError,
    CaptureProviderError,
    call_minimax,
    extract_capture,
    load_capture_config,
)

from ai_provider_fakes import FakeProvider

CAPTURE_ENV = (
    "FEMAG_ORDER_CAPTURE_AI_PROVIDER",
    "FEMAG_ORDER_CAPTURE_AI_API_KEY",
    "FEMAG_ORDER_CAPTURE_AI_MODEL",
    "FEMAG_ORDER_CAPTURE_AI_BASE_URL",
    "FEMAG_ORDER_CAPTURE_AI_TIMEOUT_SECONDS",
)


@pytest.fixture(autouse=True)
def _clean_capture_env(monkeypatch):
    for name in CAPTURE_ENV:
        monkeypatch.delenv(name, raising=False)


def _enable_capture(monkeypatch, **overrides):
    monkeypatch.setenv("FEMAG_ORDER_CAPTURE_AI_PROVIDER", "minimax")
    monkeypatch.setenv("FEMAG_ORDER_CAPTURE_AI_API_KEY", "clave-de-prueba")
    monkeypatch.setenv("FEMAG_ORDER_CAPTURE_AI_BASE_URL", "https://api.minimax.test/v1")
    config = load_capture_config()
    return replace(config, **overrides) if overrides else config


def _png_bytes():
    buffer = BytesIO()
    Image.new("RGB", (120, 80), "white").save(buffer, format="PNG")
    return buffer.getvalue()


def _pdf_bytes():
    from reportlab.pdfgen import canvas

    buffer = BytesIO()
    pdf = canvas.Canvas(buffer)
    pdf.drawString(80, 760, "Orden de despacho - pagina 1")
    pdf.showPage()
    pdf.save()
    return buffer.getvalue()


def _provider_json_payload():
    return {
        "schema_version": 1,
        "lineas": [
            {
                "line_key": "linea-1",
                "producto_texto": "Fecula de mandioca",
                "cliente_destino_texto": "Cliente FEMAG - Ruta 12",
                "match_status": "matched",
                "confianza": 0.9,
                "lotes": [{"lote": "08", "fecha_elaboracion": "2026-10-19"}],
            }
        ],
    }


def _provider_response(content, *, finish_reason="stop", usage=None):
    response = {
        "choices": [
            {
                "message": {"content": content},
                "finish_reason": finish_reason,
            }
        ],
        "base_resp": {"status_code": 0},
    }
    if usage is not None:
        response["usage"] = usage
    return response


def _load_line():
    return SimpleNamespace(
        key="linea-1",
        product="Fecula de mandioca",
        client="Cliente FEMAG",
        destination="Ruta 12",
        quantity=60,
        unit="kg",
        pallets=1,
        loose=False,
    )


class _FakeHttpResponse:
    def __init__(self, data: bytes):
        self._data = data

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def read(self):
        return self._data


class _ReadTimeoutResponse(_FakeHttpResponse):
    def read(self):
        raise TimeoutError("timeout leyendo")


# ----------------------------------------------------------------------
# Puerto
# ----------------------------------------------------------------------


def test_codigos_de_error_y_disabled_provider():
    assert AIProviderDisabledError.code == "deshabilitado"
    assert AIProviderTimeoutError.code == "timeout"
    assert AIProviderConnectionError.code == "sin_conexion"
    assert AIProviderRejectedError.code == "rechazado"
    assert AIProviderInvalidResponseError.code == "respuesta_invalida"

    provider = DisabledProvider()
    with pytest.raises(AIProviderDisabledError):
        provider.complete(AIRequest(messages=[{"role": "user", "content": "hola"}]), timeout=1.0)


def test_repr_no_expone_contenido_ni_clave():
    request = AIRequest(messages=[{"role": "user", "content": "SECRETO_PROMPT"}])
    assert "SECRETO_PROMPT" not in repr(request)
    response = AIResponse(
        text="SECRETO_RESPUESTA",
        usage=AIUsage(1, 2, 3),
        raw_usage={"prompt_tokens": 1},
        finish_reason="stop",
    )
    assert "SECRETO_RESPUESTA" not in repr(response)
    assert "prompt_tokens" not in repr(response)
    config = MinimaxConfig(model="m", base_url="https://x", api_key="SECRETO_CLAVE")
    assert "SECRETO_CLAVE" not in repr(config)


def test_complete_logged_registra_uso_sin_contenido(caplog):
    provider = FakeProvider(
        [
            AIResponse(
                text="SECRETO_RESPUESTA",
                usage=AIUsage(tokens_in=11, tokens_out=7, tokens_total=18),
                raw_usage={"prompt_tokens": 11},
                finish_reason="stop",
            )
        ],
        name="fake",
        model="modelo-visible",
    )
    request = AIRequest(messages=[{"role": "user", "content": "SECRETO_PROMPT"}])
    caplog.set_level(logging.INFO, logger="femag.ai")

    response = complete_logged(provider, request, timeout=2.5, feature="asistente")

    assert response.text == "SECRETO_RESPUESTA"
    assert provider.calls == 1
    assert "modelo-visible" in caplog.text
    assert "feature=asistente" in caplog.text
    assert "tokens_in=11" in caplog.text
    assert "tokens_out=7" in caplog.text
    assert "tokens_total=18" in caplog.text
    assert "duracion_ms=" in caplog.text
    assert "resultado=ok" in caplog.text
    for secret in ("SECRETO_PROMPT", "SECRETO_RESPUESTA", "SECRETO_CLAVE"):
        assert secret not in caplog.text


def test_complete_logged_error_tipado_y_no_informado(caplog):
    provider = FakeProvider(
        [AIProviderTimeoutError("SECRETO_DETALLE")],
        name="fake",
        model="modelo-visible",
    )
    caplog.set_level(logging.INFO, logger="femag.ai")

    with pytest.raises(AIProviderTimeoutError):
        complete_logged(
            provider,
            AIRequest(messages=[{"role": "user", "content": "SECRETO_PROMPT"}]),
            timeout=1.0,
            feature="captura_orden",
        )

    assert provider.calls == 1
    assert "resultado=timeout" in caplog.text
    assert "no informado" in caplog.text
    assert "modelo-visible" in caplog.text
    assert "duracion_ms=" in caplog.text
    assert "SECRETO_DETALLE" not in caplog.text
    assert "SECRETO_PROMPT" not in caplog.text


def test_complete_logged_error_generico_y_una_sola_llamada(caplog):
    provider = FakeProvider([RuntimeError("SECRETO_DETALLE")])
    caplog.set_level(logging.INFO, logger="femag.ai")

    with pytest.raises(RuntimeError):
        complete_logged(
            provider,
            AIRequest(messages=[]),
            timeout=1.0,
            feature="asistente",
        )

    assert provider.calls == 1
    assert "resultado=error" in caplog.text
    assert "SECRETO_DETALLE" not in caplog.text


# ----------------------------------------------------------------------
# MiniMax: URL, headers, payload y timeout literales
# ----------------------------------------------------------------------


def test_minimax_arma_url_headers_payload_y_timeout_exactos():
    captured = {}

    def transport(url, headers, payload, timeout):
        captured["url"] = url
        captured["headers"] = headers
        captured["payload"] = payload
        captured["timeout"] = timeout
        return _provider_response('{"schema_version": 1}')

    config = MinimaxConfig(
        model="MiniMax-M3.1-Flash",
        base_url="https://api.minimax.test/v1",
        api_key="SECRETO_CLAVE",
    )
    provider = MinimaxProvider(config, transport=transport)
    messages = [{"role": "user", "content": "hola"}]

    response = provider.complete(
        AIRequest(messages=messages, json_marker='"lineas"'),
        timeout=12.5,
    )

    assert provider.name == "minimax"
    assert provider.model == "MiniMax-M3.1-Flash"
    assert captured["url"] == "https://api.minimax.test/v1/chat/completions"
    assert captured["headers"] == {
        "Authorization": "Bearer SECRETO_CLAVE",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    assert captured["timeout"] == 12.5
    assert captured["payload"] == {
        "model": "MiniMax-M3.1-Flash",
        "messages": [{"role": "user", "content": "hola"}],
        "max_completion_tokens": 32768,
        "reasoning_effort": "low",
        "thinking": {"type": "adaptive"},
        "stream": False,
    }
    assert response.text == '{"schema_version": 1}'


@pytest.mark.parametrize("kind", ["png", "pdf"])
def test_extract_capture_punta_a_punta_png_y_pdf(monkeypatch, kind):
    config = _enable_capture(monkeypatch)
    captured = {}
    payload = _provider_json_payload()
    response = _provider_response(json.dumps(payload, ensure_ascii=False))

    def fake_urlopen(http_request, timeout):
        captured["request"] = http_request
        captured["timeout"] = timeout
        return _FakeHttpResponse(json.dumps(response).encode("utf-8"))

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    data = _png_bytes() if kind == "png" else _pdf_bytes()
    mime = "image/png" if kind == "png" else "application/pdf"

    proposal = extract_capture(
        data,
        f"orden.{kind}",
        mime,
        load_lines=[_load_line()],
        config=config,
    )

    assert len(proposal.lines) == 1
    assert proposal.lines[0].lots[0].lote == "08"
    http_request = captured["request"]
    assert http_request.full_url == "https://api.minimax.test/v1/chat/completions"
    assert http_request.get_method() == "POST"
    assert http_request.headers["Authorization"] == "Bearer clave-de-prueba"
    assert captured["timeout"] == 60.0
    sent = json.loads(http_request.data.decode("utf-8"))
    assert sent["model"] == "MiniMax-M3.1-Flash"
    assert sent["max_completion_tokens"] == 32768
    assert sent["reasoning_effort"] == "low"
    assert sent["thinking"] == {"type": "adaptive"}
    assert sent["stream"] is False
    user_content = sent["messages"][1]["content"]
    image_blocks = [block for block in user_content if block["type"] == "image_url"]
    assert len(image_blocks) == 1
    image_url = image_blocks[0]["image_url"]
    assert image_url["detail"] == "high"
    assert image_url["url"].startswith("data:image/jpeg;base64,")
    image_bytes = base64.b64decode(image_url["url"].split(",", 1)[1])
    assert image_bytes.startswith(b"\xff\xd8")


# ----------------------------------------------------------------------
# Errores HTTP y de transporte
# ----------------------------------------------------------------------


def _provider():
    config = MinimaxConfig(
        model="MiniMax-M3.1-Flash",
        base_url="https://api.minimax.test/v1",
        api_key="clave",
    )
    return MinimaxProvider(config)


def test_post_json_http_401_rechazado(monkeypatch):
    calls = {"n": 0}

    def fake_urlopen(http_request, timeout):
        calls["n"] += 1
        raise urllib.error.HTTPError(
            http_request.full_url,
            401,
            "Unauthorized",
            {},
            io.BytesIO(b'{"error": {"message": "SECRETO_DETALLE"}}'),
        )

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(AIProviderRejectedError) as excinfo:
        _provider().complete(AIRequest(messages=[]), timeout=5.0)

    assert "SECRETO_DETALLE" in str(excinfo.value)
    assert calls["n"] == 1


def test_post_json_http_500_sin_detalle(monkeypatch):
    calls = {"n": 0}

    def fake_urlopen(http_request, timeout):
        calls["n"] += 1
        raise urllib.error.HTTPError(
            http_request.full_url, 500, "Error", {}, io.BytesIO(b"")
        )

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(AIProviderRejectedError) as excinfo:
        _provider().complete(AIRequest(messages=[]), timeout=5.0)

    assert str(excinfo.value) == "El proveedor de IA respondió HTTP 500."
    assert calls["n"] == 1


def test_post_json_urle_error_es_conexion(monkeypatch):
    calls = {"n": 0}

    def fake_urlopen(http_request, timeout):
        calls["n"] += 1
        raise urllib.error.URLError("sin red")

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(AIProviderConnectionError) as excinfo:
        _provider().complete(AIRequest(messages=[]), timeout=5.0)
    assert str(excinfo.value) == (
        "No se pudo conectar con el proveedor de IA. Revisá la conexión."
    )
    assert calls["n"] == 1


def test_post_json_urle_error_con_timeout_es_timeout(monkeypatch):
    calls = {"n": 0}

    def fake_urlopen(http_request, timeout):
        calls["n"] += 1
        raise urllib.error.URLError(TimeoutError("timed out"))

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(AIProviderTimeoutError) as excinfo:
        _provider().complete(AIRequest(messages=[]), timeout=5.0)
    assert str(excinfo.value) == (
        "No se pudo conectar con el proveedor de IA. Revisá la conexión."
    )
    assert calls["n"] == 1


def test_post_json_timeout_directo(monkeypatch):
    calls = {"n": 0}

    def fake_urlopen(http_request, timeout):
        calls["n"] += 1
        raise TimeoutError("timed out")

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(AIProviderTimeoutError):
        _provider().complete(AIRequest(messages=[]), timeout=5.0)
    assert calls["n"] == 1


def test_post_json_timeout_en_read(monkeypatch):
    calls = {"n": 0}

    def fake_urlopen(http_request, timeout):
        calls["n"] += 1
        return _ReadTimeoutResponse(b"")

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(AIProviderTimeoutError) as excinfo:
        _provider().complete(AIRequest(messages=[]), timeout=5.0)
    assert "No se pudo conectar con el proveedor de IA" in str(excinfo.value)
    assert calls["n"] == 1


def test_post_json_json_invalido(monkeypatch):
    calls = {"n": 0}

    def fake_urlopen(http_request, timeout):
        calls["n"] += 1
        return _FakeHttpResponse(b"{no es json")

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(AIProviderInvalidResponseError) as excinfo:
        _provider().complete(AIRequest(messages=[]), timeout=5.0)
    assert str(excinfo.value) == "El proveedor de IA devolvió una respuesta inválida."
    assert calls["n"] == 1


def test_post_json_utf8_invalido(monkeypatch):
    calls = {"n": 0}

    def fake_urlopen(http_request, timeout):
        calls["n"] += 1
        return _FakeHttpResponse(b"\xff\xfe")

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(AIProviderInvalidResponseError):
        _provider().complete(AIRequest(messages=[]), timeout=5.0)
    assert calls["n"] == 1


def test_post_json_http_exception_es_conexion(monkeypatch):
    calls = {"n": 0}

    def fake_urlopen(http_request, timeout):
        calls["n"] += 1
        raise http.client.IncompleteRead(b"parcial")

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(AIProviderConnectionError) as excinfo:
        _provider().complete(AIRequest(messages=[]), timeout=5.0)
    assert str(excinfo.value) == (
        "No se pudo conectar con el proveedor de IA. Revisá la conexión."
    )
    assert calls["n"] == 1


# ----------------------------------------------------------------------
# Respuesta MiniMax: base_resp, choices, content, reasoning, tokens
# ----------------------------------------------------------------------


def test_minimax_base_resp_con_error_rechaza():
    calls = {"n": 0}

    def transport(*args):
        calls["n"] += 1
        return {"base_resp": {"status_code": 1004, "status_msg": "límite agotado"}}

    provider = MinimaxProvider(
        MinimaxConfig(model="m", base_url="https://x", api_key="k"),
        transport=transport,
    )
    with pytest.raises(AIProviderRejectedError) as excinfo:
        provider.complete(AIRequest(messages=[]), timeout=1.0)
    assert str(excinfo.value) == "MiniMax rechazó la solicitud: límite agotado"
    assert calls["n"] == 1


def test_minimax_sin_choices_utiles():
    calls = {"n": 0}

    def transport(*args):
        calls["n"] += 1
        return {"base_resp": {"status_code": 0}}

    provider = MinimaxProvider(
        MinimaxConfig(model="m", base_url="https://x", api_key="k"),
        transport=transport,
    )
    with pytest.raises(AIProviderInvalidResponseError) as excinfo:
        provider.complete(AIRequest(messages=[]), timeout=1.0)
    assert str(excinfo.value) == (
        "El proveedor de IA no devolvió una respuesta utilizable."
    )
    assert calls["n"] == 1


def test_minimax_content_vacio_informa_finish_reason():
    calls = {"n": 0}

    def transport(*args):
        calls["n"] += 1
        return _provider_response("", finish_reason="length")

    provider = MinimaxProvider(
        MinimaxConfig(model="m", base_url="https://x", api_key="k"),
        transport=transport,
    )
    with pytest.raises(AIProviderInvalidResponseError) as excinfo:
        provider.complete(AIRequest(messages=[]), timeout=1.0)
    assert "finish_reason=length" in str(excinfo.value)
    assert "El proveedor de IA devolvió una respuesta vacía" in str(excinfo.value)
    assert calls["n"] == 1


def test_minimax_content_como_lista_de_partes():
    provider = MinimaxProvider(
        MinimaxConfig(model="m", base_url="https://x", api_key="k"),
        transport=lambda *args: {
            "choices": [
                {
                    "message": {
                        "content": [
                            {"type": "text", "text": '{"schema_version": 1,'},
                            {"type": "image_url", "text": "ignorar"},
                            {"type": "text", "text": ' "lineas": []}'},
                        ]
                    }
                }
            ]
        },
    )
    response = provider.complete(AIRequest(messages=[]), timeout=1.0)
    assert response.text == '{"schema_version": 1, "lineas": []}'


def test_minimax_usa_reasoning_solo_si_contiene_marcador():
    calls = {"n": 0}

    def complete_with(reasoning):
        calls["n"] += 1
        return {
            "choices": [
                {
                    "message": {"content": "", "reasoning_content": reasoning},
                    "finish_reason": "stop",
                }
            ]
        }

    config = MinimaxConfig(model="m", base_url="https://x", api_key="k")
    with_marker = MinimaxProvider(
        config, transport=lambda *args: complete_with('prefijo {"lineas": []} sufijo')
    )
    response = with_marker.complete(
        AIRequest(messages=[], json_marker='"lineas"'), timeout=1.0
    )
    assert response.text == 'prefijo {"lineas": []} sufijo'

    before = calls["n"]
    without_marker = MinimaxProvider(
        config, transport=lambda *args: complete_with('prefijo {"otra_cosa": []} sufijo')
    )
    with pytest.raises(AIProviderInvalidResponseError):
        without_marker.complete(
            AIRequest(messages=[], json_marker='"lineas"'), timeout=1.0
        )
    assert calls["n"] - before == 1

    before = calls["n"]
    no_marker = MinimaxProvider(
        config, transport=lambda *args: complete_with('{"lineas": []}')
    )
    with pytest.raises(AIProviderInvalidResponseError):
        no_marker.complete(AIRequest(messages=[]), timeout=1.0)
    assert calls["n"] - before == 1


def test_minimax_tokens_presentes_ausentes_e_invalidos():
    config = MinimaxConfig(model="m", base_url="https://x", api_key="k")
    raw_usage = {"prompt_tokens": 10, "completion_tokens": 20, "total_tokens": 30}
    provider = MinimaxProvider(
        config,
        transport=lambda *args: _provider_response("ok", usage=raw_usage),
    )
    response = provider.complete(AIRequest(messages=[]), timeout=1.0)
    assert response.usage == AIUsage(tokens_in=10, tokens_out=20, tokens_total=30)
    assert response.raw_usage == raw_usage
    assert response.finish_reason == "stop"

    provider_sin = MinimaxProvider(
        config, transport=lambda *args: _provider_response("ok")
    )
    response_sin = provider_sin.complete(AIRequest(messages=[]), timeout=1.0)
    assert response_sin.usage == AIUsage(None, None, None)
    assert response_sin.raw_usage == {}

    invalid_usage = {
        "prompt_tokens": True,
        "completion_tokens": -1,
        "total_tokens": 1.0,
    }
    provider_invalid = MinimaxProvider(
        config,
        transport=lambda *args: _provider_response("ok", usage=invalid_usage),
    )
    response_invalid = provider_invalid.complete(AIRequest(messages=[]), timeout=1.0)
    assert response_invalid.usage == AIUsage(None, None, None)
    assert response_invalid.raw_usage == invalid_usage


def test_minimax_sin_clave_no_llama_al_transporte():
    called = {"value": False}

    def transport(*args):
        called["value"] = True
        return {}

    provider = MinimaxProvider(
        MinimaxConfig(model="m", base_url="https://x", api_key=""),
        transport=transport,
    )
    with pytest.raises(AIProviderDisabledError):
        provider.complete(AIRequest(messages=[]), timeout=1.0)
    assert called["value"] is False


# ----------------------------------------------------------------------
# Captura: mapeo de errores y compatibilidad
# ----------------------------------------------------------------------


def test_call_minimax_mapea_timeout_a_capture_provider_error(monkeypatch):
    config = _enable_capture(monkeypatch)
    calls = {"n": 0}

    def fake_urlopen(http_request, timeout):
        calls["n"] += 1
        raise TimeoutError("timed out")

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(CaptureProviderError) as excinfo:
        call_minimax(config, [{"role": "user", "content": "hola"}])
    assert str(excinfo.value) == (
        "No se pudo conectar con el proveedor de IA. Revisá la conexión."
    )
    assert isinstance(excinfo.value.__cause__, AIProviderTimeoutError)
    assert calls["n"] == 1


def test_call_minimax_mapea_rechazado(monkeypatch):
    config = _enable_capture(monkeypatch)
    calls = {"n": 0}

    def fake_urlopen(http_request, timeout):
        calls["n"] += 1
        raise urllib.error.HTTPError(
            http_request.full_url,
            400,
            "Bad Request",
            {},
            io.BytesIO(b'{"error": {"message": "SECRETO_DETALLE"}}'),
        )

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(CaptureProviderError) as excinfo:
        call_minimax(config, [{"role": "user", "content": "hola"}])
    assert str(excinfo.value) == (
        "El proveedor de IA rechazó la solicitud: SECRETO_DETALLE"
    )
    assert calls["n"] == 1


def test_log_punta_a_punta_exito_no_expone_prompt_respuesta_ni_clave(
    monkeypatch, caplog
):
    config = replace(_enable_capture(monkeypatch), api_key="SECRETO_CLAVE")
    calls = {"n": 0}

    def fake_urlopen(http_request, timeout):
        calls["n"] += 1
        return _FakeHttpResponse(
            json.dumps(_provider_response("SECRETO_RESPUESTA")).encode("utf-8")
        )

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    caplog.set_level(logging.INFO, logger="femag.ai")

    content, usage = call_minimax(
        config, [{"role": "user", "content": "SECRETO_PROMPT"}]
    )

    assert content == "SECRETO_RESPUESTA"
    assert usage == {}
    assert calls["n"] == 1
    assert "feature=captura_orden" in caplog.text
    assert "modelo=MiniMax-M3.1-Flash" in caplog.text
    assert "duracion_ms=" in caplog.text
    assert "resultado=ok" in caplog.text
    for secret in ("SECRETO_PROMPT", "SECRETO_RESPUESTA", "SECRETO_CLAVE"):
        assert secret not in caplog.text


def test_log_punta_a_punta_http_400_no_expone_clave_ni_detalle(
    monkeypatch, caplog
):
    config = replace(_enable_capture(monkeypatch), api_key="SECRETO_CLAVE")
    calls = {"n": 0}

    def fake_urlopen(http_request, timeout):
        calls["n"] += 1
        raise urllib.error.HTTPError(
            http_request.full_url,
            400,
            "Bad Request",
            {},
            io.BytesIO(b'{"error": {"message": "SECRETO_DETALLE"}}'),
        )

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    caplog.set_level(logging.INFO, logger="femag.ai")

    with pytest.raises(CaptureProviderError):
        call_minimax(config, [{"role": "user", "content": "SECRETO_PROMPT"}])

    assert calls["n"] == 1
    assert "feature=captura_orden" in caplog.text
    assert "modelo=MiniMax-M3.1-Flash" in caplog.text
    assert "duracion_ms=" in caplog.text
    assert "resultado=rechazado" in caplog.text
    for secret in (
        "SECRETO_PROMPT",
        "SECRETO_CLAVE",
        "SECRETO_DETALLE",
    ):
        assert secret not in caplog.text


def test_call_minimax_conserva_capture_provider_error_del_transporte(monkeypatch):
    config = _enable_capture(monkeypatch)
    sentinel = CaptureProviderError("sin conexión")

    def fail(*args, **kwargs):
        raise sentinel

    monkeypatch.setattr(order_capture_ai_service, "_post_json", fail)
    with pytest.raises(CaptureProviderError) as excinfo:
        call_minimax(config, [{"role": "user", "content": "hola"}])
    assert excinfo.value is sentinel


def test_call_minimax_sin_clave_lanza_disabled_sin_llamar_transporte(monkeypatch):
    called = {"value": False}
    monkeypatch.setenv("FEMAG_ORDER_CAPTURE_AI_PROVIDER", "minimax")
    monkeypatch.delenv("FEMAG_ORDER_CAPTURE_AI_API_KEY", raising=False)
    monkeypatch.setattr(
        order_capture_ai_service,
        "_post_json",
        lambda *args, **kwargs: called.update(value=True),
    )
    config = load_capture_config()
    with pytest.raises(CaptureDisabledError):
        call_minimax(config, [{"role": "user", "content": "hola"}])
    assert called["value"] is False


def test_call_minimax_vacio_mantiene_mensaje_actual(monkeypatch):
    config = _enable_capture(monkeypatch)
    calls = {"n": 0}

    def fake_post(*args, **kwargs):
        calls["n"] += 1
        return _provider_response("", finish_reason="length")

    monkeypatch.setattr(order_capture_ai_service, "_post_json", fake_post)
    with pytest.raises(CaptureProviderError) as excinfo:
        call_minimax(config, [{"role": "user", "content": "hola"}])
    assert "finish_reason=length" in str(excinfo.value)
    assert calls["n"] == 1


def test_call_minimax_usa_reasoning_con_marcador_de_lineas(monkeypatch):
    config = _enable_capture(monkeypatch)
    reasoning = '{"schema_version": 1, "lineas": []}'
    monkeypatch.setattr(
        order_capture_ai_service,
        "_post_json",
        lambda *args, **kwargs: {
            "choices": [
                {
                    "message": {"content": "", "reasoning_content": reasoning},
                    "finish_reason": "stop",
                }
            ],
            "base_resp": {"status_code": 0},
        },
    )
    content, usage = call_minimax(config, [{"role": "user", "content": "x"}])
    assert content == reasoning
    assert usage == {}


def test_provider_error_detail_y_post_json_delegado():
    assert provider_error_detail('{"error": {"message": "detalle"}}') == "detalle"
    assert provider_error_detail("simple") == "simple"
    assert order_capture_ai_service._provider_error_detail("simple") == "simple"
