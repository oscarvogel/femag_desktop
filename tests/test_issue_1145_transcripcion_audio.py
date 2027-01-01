"""Transcripción de notas de voz del agente comercial — #1145 / #1147.

Cubre el puerto ``TranscriptionProvider``, el adaptador compatible OpenAI
(``/audio/transcriptions``), el adaptador MiniMax ASR (``/speech_to_text``),
el parseo de configuración, la descarga de multimedia entrante del gateway y
el fake reutilizable por los tests de polling. Sin red real: transporte y
``urlopen`` se reemplazan.
"""

from __future__ import annotations

import io
import urllib.error
import urllib.request

import pytest

from app.services.audio_transcription import (
    DisabledTranscriptionProvider,
    MinimaxTranscriptionProvider,
    OpenAICompatibleTranscriptionProvider,
    TranscriptionConfig,
    TranscriptionConnectionError,
    TranscriptionDisabledError,
    TranscriptionInvalidResponseError,
    TranscriptionRejectedError,
    TranscriptionResult,
    TranscriptionTimeoutError,
    post_multipart,
)


class FakeTranscriptionProvider:
    """Proveedor de transcripción falso para los tests del agente."""

    name = "fake-transcription"
    model = "whisper-fake"
    enabled = True

    def __init__(self, results=None):
        if results is None:
            results = ["¿Me pasás el precio de la bolsa?"]
        self.results = list(results)
        self.calls = 0
        self.audios: list[dict] = []
        self._index = 0

    def transcribe(self, audio: bytes, *, mimetype: str, timeout: float):
        self.calls += 1
        self.audios.append(
            {"audio": audio, "mimetype": mimetype, "timeout": timeout}
        )
        if self._index >= len(self.results):
            raise AssertionError(
                "FakeTranscriptionProvider recibió más llamadas de las esperadas."
            )
        entry = self.results[self._index]
        self._index += 1
        if isinstance(entry, Exception):
            raise entry
        if isinstance(entry, type) and issubclass(entry, Exception):
            raise entry("error simulado")
        return TranscriptionResult(text=str(entry), model=self.model)


class _FakeHttpResponse:
    def __init__(self, data: bytes):
        self._data = data

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def read(self, size=-1):
        if size is None or size < 0:
            return self._data
        return self._data[:size]


class _FakeDownloadResponse(_FakeHttpResponse):
    def __init__(
        self, data: bytes, *, content_type="audio/ogg", content_length=None
    ):
        super().__init__(data)
        self.headers = {}
        if content_type is not None:
            self.headers["Content-Type"] = content_type
        if content_length is not None:
            self.headers["Content-Length"] = str(content_length)


def _config(**overrides):
    base = dict(
        model="whisper-1",
        base_url="https://api.openai.test/v1",
        api_key="SECRETO_CLAVE",
        language="es",
    )
    base.update(overrides)
    return TranscriptionConfig(**base)


def _provider(transport=None, **config_overrides):
    if transport is None:
        return OpenAICompatibleTranscriptionProvider(_config(**config_overrides))
    return OpenAICompatibleTranscriptionProvider(
        _config(**config_overrides), transport=transport
    )


# ---------------------------------------------------------------------------
# Puerto y adaptador
# ---------------------------------------------------------------------------


def test_proveedor_de_transcripcion_apagado_por_defecto():
    disabled = DisabledTranscriptionProvider()
    assert disabled.enabled is False
    with pytest.raises(TranscriptionDisabledError):
        disabled.transcribe(b"OggS", mimetype="audio/ogg", timeout=5.0)

    sin_clave = _provider(api_key="")
    assert sin_clave.enabled is False
    with pytest.raises(TranscriptionDisabledError):
        sin_clave.transcribe(b"OggS", mimetype="audio/ogg", timeout=5.0)


def test_openai_compatible_arma_url_headers_campos_y_archivo():
    captured = {}

    def transport(
        url, headers, fields, file_field, filename, content_type, audio, timeout
    ):
        captured.update(
            {
                "url": url,
                "headers": headers,
                "fields": fields,
                "file_field": file_field,
                "filename": filename,
                "content_type": content_type,
                "audio": audio,
                "timeout": timeout,
            }
        )
        return {"text": "  ¿Me pasás el precio de la bolsa?  "}

    provider = _provider(
        transport=transport,
        model="whisper-1",
        base_url="https://api.openai.test/v1/",
    )
    result = provider.transcribe(
        b"OggS-audio", mimetype="audio/ogg; codecs=opus", timeout=42.5
    )

    assert provider.name == "openai_compatible"
    assert provider.model == "whisper-1"
    assert result.text == "¿Me pasás el precio de la bolsa?"
    assert captured["url"] == "https://api.openai.test/v1/audio/transcriptions"
    assert captured["headers"] == {
        "Authorization": "Bearer SECRETO_CLAVE",
        "Accept": "application/json",
    }
    assert captured["fields"] == {
        "model": "whisper-1",
        "language": "es",
        "response_format": "json",
    }
    assert captured["file_field"] == "file"
    assert captured["filename"] == "audio.ogg"
    assert captured["content_type"] == "audio/ogg; codecs=opus"
    assert captured["audio"] == b"OggS-audio"
    assert captured["timeout"] == 42.5


@pytest.mark.parametrize(
    "payload",
    [{}, {"text": ""}, {"text": "   "}, {"text": 5}, {"text": None}],
)
def test_openai_compatible_respuesta_sin_texto_o_vacia(payload):
    def transport(*args):
        return payload

    provider = _provider(transport=transport)
    with pytest.raises(TranscriptionInvalidResponseError):
        provider.transcribe(b"OggS", mimetype="audio/ogg", timeout=5.0)


def test_openai_compatible_audio_vacio_no_llama_transport():
    calls = []

    def transport(*args):
        calls.append(args)
        return {"text": "no se debe llamar"}

    provider = _provider(transport=transport)
    with pytest.raises(TranscriptionInvalidResponseError):
        provider.transcribe(b"", mimetype="audio/ogg", timeout=5.0)
    assert calls == []


# ---------------------------------------------------------------------------
# Adaptador MiniMax ASR (/speech_to_text) — #1147
# ---------------------------------------------------------------------------


def _minimax_provider(transport=None, **config_overrides):
    base = dict(
        model="asr-1.0",
        base_url="https://api.minimax.test/v1",
        api_key="SECRETO_CLAVE",
        language="es",
    )
    base.update(config_overrides)
    config = TranscriptionConfig(**base)
    if transport is None:
        return MinimaxTranscriptionProvider(config)
    return MinimaxTranscriptionProvider(config, transport=transport)


def test_minimax_arma_url_headers_campos_y_archivo():
    captured = {}

    def transport(
        url, headers, fields, file_field, filename, content_type, audio, timeout
    ):
        captured.update(
            {
                "url": url,
                "headers": headers,
                "fields": fields,
                "file_field": file_field,
                "filename": filename,
                "content_type": content_type,
                "audio": audio,
                "timeout": timeout,
            }
        )
        return {
            "text": "  Ese camión está en el taller.  ",
            "duration": 2.6865,
            "trace_id": "0786dc9e96d0ededc62905ceda2ccc2f",
        }

    provider = _minimax_provider(
        transport=transport, base_url="https://api.minimax.test/v1/"
    )
    result = provider.transcribe(
        b"OggS-audio", mimetype="audio/ogg; codecs=opus", timeout=30.0
    )

    assert provider.name == "minimax"
    assert provider.endpoint_path == "/speech_to_text"
    assert provider.model == "asr-1.0"
    assert result.text == "Ese camión está en el taller."
    assert result.model == "asr-1.0"
    assert captured["url"] == "https://api.minimax.test/v1/speech_to_text"
    assert captured["headers"] == {
        "Authorization": "Bearer SECRETO_CLAVE",
        "Accept": "application/json",
    }
    assert captured["fields"] == {
        "model": "asr-1.0",
        "language": "es",
        "response_format": "json",
    }
    assert captured["file_field"] == "file"
    assert captured["filename"] == "audio.ogg"
    assert captured["content_type"] == "audio/ogg; codecs=opus"
    assert captured["audio"] == b"OggS-audio"
    assert captured["timeout"] == 30.0


def test_minimax_texto_vacio_es_error_tipado():
    def transport(*args):
        return {"text": "   ", "duration": 2.4865, "trace_id": "x"}

    provider = _minimax_provider(transport=transport)
    with pytest.raises(TranscriptionInvalidResponseError) as excinfo:
        provider.transcribe(b"OggS-audio", mimetype="audio/ogg", timeout=5.0)
    assert "vacía" in str(excinfo.value)


def test_minimax_error_base_resp_con_http_200_es_rechazado():
    def transport(*args):
        return {
            "base_resp": {
                "status_code": 1008,
                "status_msg": "insufficient balance",
            }
        }

    provider = _minimax_provider(transport=transport)
    with pytest.raises(TranscriptionRejectedError) as excinfo:
        provider.transcribe(b"OggS-audio", mimetype="audio/ogg", timeout=5.0)
    assert excinfo.value.code == "rechazado"
    assert "insufficient balance" in str(excinfo.value)


def test_minimax_http_error_con_base_resp_incluye_detalle(monkeypatch):
    def fake_urlopen(http_request, timeout):
        raise urllib.error.HTTPError(
            http_request.full_url,
            401,
            "Unauthorized",
            {},
            io.BytesIO(
                b'{"base_resp": {"status_code": 1004, "status_msg": "invalid api key"}}'
            ),
        )

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    provider = _minimax_provider()
    with pytest.raises(TranscriptionRejectedError) as excinfo:
        provider.transcribe(b"OggS-audio", mimetype="audio/ogg", timeout=5.0)
    assert "invalid api key" in str(excinfo.value)


# ---------------------------------------------------------------------------
# Transporte multipart y errores
# ---------------------------------------------------------------------------


def test_post_multipart_arma_el_cuerpo_y_parsea_json(monkeypatch):
    captured = {}

    def fake_urlopen(http_request, timeout):
        captured["request"] = http_request
        captured["timeout"] = timeout
        return _FakeHttpResponse('{"text": "hola"}'.encode("utf-8"))

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    payload = post_multipart(
        "https://api.openai.test/v1/audio/transcriptions",
        {"Authorization": "Bearer SECRETO_CLAVE", "Accept": "application/json"},
        {"model": "whisper-1", "language": "es"},
        "file",
        "audio.ogg",
        "audio/ogg",
        b"OggS-audio",
        12.0,
    )

    assert payload == {"text": "hola"}
    http_request = captured["request"]
    assert http_request.full_url == "https://api.openai.test/v1/audio/transcriptions"
    assert captured["timeout"] == 12.0
    content_type = http_request.get_header("Content-type")
    assert content_type.startswith("multipart/form-data; boundary=")
    boundary = content_type.split("boundary=", 1)[1].encode()
    body = http_request.data
    assert body.count(b"--" + boundary) >= 4
    assert b'name="model"\r\n\r\nwhisper-1' in body
    assert b'name="language"\r\n\r\nes' in body
    assert b'name="file"; filename="audio.ogg"' in body
    assert b"Content-Type: audio/ogg" in body
    assert b"OggS-audio" in body
    assert http_request.get_header("Authorization") == "Bearer SECRETO_CLAVE"


def test_post_multipart_http_401_rechazado_con_detalle(monkeypatch):
    def fake_urlopen(http_request, timeout):
        raise urllib.error.HTTPError(
            http_request.full_url,
            401,
            "Unauthorized",
            {},
            io.BytesIO(b'{"error": {"message": "clave invalida"}}'),
        )

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    provider = _provider()
    with pytest.raises(TranscriptionRejectedError) as excinfo:
        provider.transcribe(b"OggS", mimetype="audio/ogg", timeout=5.0)
    assert "clave invalida" in str(excinfo.value)
    assert excinfo.value.code == "rechazado"


def test_post_multipart_http_500_sin_detalle(monkeypatch):
    def fake_urlopen(http_request, timeout):
        raise urllib.error.HTTPError(
            http_request.full_url, 500, "Error", {}, io.BytesIO(b"")
        )

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(TranscriptionRejectedError) as excinfo:
        _provider().transcribe(b"OggS", mimetype="audio/ogg", timeout=5.0)
    assert str(excinfo.value) == "El proveedor de transcripción respondió HTTP 500."


def test_post_multipart_error_de_conexion(monkeypatch):
    def fake_urlopen(http_request, timeout):
        raise urllib.error.URLError("sin red")

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(TranscriptionConnectionError) as excinfo:
        _provider().transcribe(b"OggS", mimetype="audio/ogg", timeout=5.0)
    assert excinfo.value.code == "sin_conexion"


def test_post_multipart_timeout(monkeypatch):
    def fake_urlopen(http_request, timeout):
        raise urllib.error.URLError(TimeoutError("timed out"))

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(TranscriptionTimeoutError) as excinfo:
        _provider().transcribe(b"OggS", mimetype="audio/ogg", timeout=5.0)
    assert excinfo.value.code == "timeout"


def test_post_multipart_respuesta_no_json(monkeypatch):
    def fake_urlopen(http_request, timeout):
        return _FakeHttpResponse(b"no es json")

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(TranscriptionInvalidResponseError):
        _provider().transcribe(b"OggS", mimetype="audio/ogg", timeout=5.0)


# ---------------------------------------------------------------------------
# Configuración
# ---------------------------------------------------------------------------


def test_settings_transcripcion_apagada_por_defecto_y_parseo():
    from app.services.commercial_agent_context import (
        CommercialAgentSettings,
        build_transcription_provider,
    )

    default = CommercialAgentSettings.from_env({})
    assert default.transcribe_provider == "disabled"
    assert default.transcribe_model == "whisper-1"
    assert default.transcribe_base_url == "https://api.openai.com/v1"
    assert default.transcribe_api_key == ""
    assert default.transcribe_language == "es"
    assert default.transcribe_timeout_seconds == 60.0
    assert default.transcribe_max_bytes == 15 * 1024 * 1024
    assert default.transcribe_enabled is False
    assert isinstance(build_transcription_provider(default), DisabledTranscriptionProvider)

    configured = CommercialAgentSettings.from_env(
        {
            "FEMAG_COMMERCIAL_AGENT_TRANSCRIBE_PROVIDER": "OpenAI_Compatible",
            "FEMAG_COMMERCIAL_AGENT_TRANSCRIBE_BASE_URL": "https://api.openai.test/v1/",
            "FEMAG_COMMERCIAL_AGENT_TRANSCRIBE_MODEL": "whisper-1",
            "FEMAG_COMMERCIAL_AGENT_TRANSCRIBE_API_KEY": "clave-transcripcion",
            "FEMAG_COMMERCIAL_AGENT_TRANSCRIBE_LANGUAGE": "es",
            "FEMAG_COMMERCIAL_AGENT_TRANSCRIBE_TIMEOUT_SECONDS": "25",
            "FEMAG_COMMERCIAL_AGENT_TRANSCRIBE_MAX_MB": "8",
        }
    )
    assert configured.transcribe_provider == "openai_compatible"
    assert configured.transcribe_base_url == "https://api.openai.test/v1"
    assert configured.transcribe_timeout_seconds == 25.0
    assert configured.transcribe_max_bytes == 8 * 1024 * 1024
    assert configured.transcribe_enabled is True
    provider = build_transcription_provider(configured)
    assert isinstance(provider, OpenAICompatibleTranscriptionProvider)
    assert provider.enabled is True
    assert provider.model == "whisper-1"

    # Proveedor desconocido: aunque tenga clave, queda apagado.
    unknown = CommercialAgentSettings.from_env(
        {
            "FEMAG_COMMERCIAL_AGENT_TRANSCRIBE_PROVIDER": "otro",
            "FEMAG_COMMERCIAL_AGENT_TRANSCRIBE_API_KEY": "clave",
        }
    )
    assert isinstance(build_transcription_provider(unknown), DisabledTranscriptionProvider)


def test_settings_minimax_defaults_y_seleccion():
    from app.services.commercial_agent_context import (
        CommercialAgentSettings,
        build_transcription_provider,
    )

    minimax = CommercialAgentSettings.from_env(
        {
            "FEMAG_COMMERCIAL_AGENT_TRANSCRIBE_PROVIDER": "MiniMax",
            "FEMAG_COMMERCIAL_AGENT_TRANSCRIBE_API_KEY": "clave-minimax",
        }
    )
    assert minimax.transcribe_provider == "minimax"
    assert minimax.transcribe_base_url == "https://api.minimax.io/v1"
    assert minimax.transcribe_model == "asr-1.0"
    assert minimax.transcribe_enabled is True
    provider = build_transcription_provider(minimax)
    assert type(provider) is MinimaxTranscriptionProvider
    assert provider.name == "minimax"
    assert provider.model == "asr-1.0"
    assert provider.enabled is True
    assert provider.config.base_url == "https://api.minimax.io/v1"
    assert provider.config.language == "es"

    custom = CommercialAgentSettings.from_env(
        {
            "FEMAG_COMMERCIAL_AGENT_TRANSCRIBE_PROVIDER": "minimax",
            "FEMAG_COMMERCIAL_AGENT_TRANSCRIBE_BASE_URL": "https://api.minimax.test/v1/",
            "FEMAG_COMMERCIAL_AGENT_TRANSCRIBE_MODEL": "asr-2.0",
            "FEMAG_COMMERCIAL_AGENT_TRANSCRIBE_API_KEY": "clave-minimax",
            "FEMAG_COMMERCIAL_AGENT_TRANSCRIBE_LANGUAGE": "en",
        }
    )
    custom_provider = build_transcription_provider(custom)
    assert type(custom_provider) is MinimaxTranscriptionProvider
    assert custom_provider.config.base_url == "https://api.minimax.test/v1"
    assert custom_provider.model == "asr-2.0"
    assert custom_provider.config.language == "en"

    # Sin clave, aunque el proveedor sea minimax, queda apagado.
    sin_clave = CommercialAgentSettings.from_env(
        {"FEMAG_COMMERCIAL_AGENT_TRANSCRIBE_PROVIDER": "minimax"}
    )
    assert sin_clave.transcribe_enabled is False
    assert isinstance(
        build_transcription_provider(sin_clave), DisabledTranscriptionProvider
    )


# ---------------------------------------------------------------------------
# Descarga de multimedia entrante del gateway
# ---------------------------------------------------------------------------


def _download_client(monkeypatch, response=None, *, error=None):
    import app.services.whatsapp_api_client as client_module
    from app.services.whatsapp_api_client import (
        WhatsAppApiClient,
        WhatsAppApiConfig,
    )

    captured = {}

    def fake_urlopen(http_request, timeout):
        captured["request"] = http_request
        captured["timeout"] = timeout
        if error is not None:
            raise error
        return response

    monkeypatch.setattr(client_module, "urlopen", fake_urlopen)
    client = WhatsAppApiClient(
        WhatsAppApiConfig(
            base_url="https://gw.test", api_key="gw-key", instance_id="test"
        )
    )
    return client, captured


def test_whatsapp_download_media_devuelve_bytes_y_content_type(monkeypatch):
    response = _FakeDownloadResponse(b"OggS-audio", content_type="audio/ogg")
    client, captured = _download_client(monkeypatch, response)

    data, content_type = client.download_media("GW/PTT 1")

    assert data == b"OggS-audio"
    assert content_type == "audio/ogg"
    request = captured["request"]
    assert request.full_url == (
        "https://gw.test/api/v1/instances/test/messages/GW%2FPTT%201/media"
    )
    assert request.get_header("X-api-key") == "gw-key"
    assert request.get_header("Accept") == "*/*"
    assert captured["timeout"] == 15.0


def test_whatsapp_download_media_controla_tamano_maximo(monkeypatch):
    from app.services.whatsapp_api_client import WhatsAppApiError

    response = _FakeDownloadResponse(
        b"OggS-audio", content_type="audio/ogg", content_length=100
    )
    client, _ = _download_client(monkeypatch, response)
    with pytest.raises(WhatsAppApiError):
        client.download_media("GW-1", max_bytes=10)

    # Sin Content-Length, el tope se aplica sobre los bytes leídos.
    response = _FakeDownloadResponse(b"0123456789012345", content_type="audio/ogg")
    client, _ = _download_client(monkeypatch, response)
    with pytest.raises(WhatsAppApiError):
        client.download_media("GW-1", max_bytes=10)


def test_whatsapp_download_media_vacio_y_404(monkeypatch):
    from app.services.whatsapp_api_client import WhatsAppApiError

    client, _ = _download_client(
        monkeypatch, _FakeDownloadResponse(b"", content_type="audio/ogg")
    )
    with pytest.raises(WhatsAppApiError):
        client.download_media("GW-1")

    error = urllib.error.HTTPError(
        "https://gw.test/api/x",
        404,
        "Not Found",
        {},
        io.BytesIO(b'{"success": false, "error": "Multimedia persistida inexistente."}'),
    )
    client, _ = _download_client(monkeypatch, error=error)
    with pytest.raises(WhatsAppApiError) as excinfo:
        client.download_media("GW-1")
    assert excinfo.value.status_code == 404
    assert "Multimedia persistida inexistente." in str(excinfo.value)
