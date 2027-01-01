"""Transcripción de notas de voz para el agente comercial (#1125 / #1145).

Puerto ``TranscriptionProvider`` para convertir en texto el audio entrante de
WhatsApp antes de pasarlo por el mismo contrato que un mensaje escrito. Hay
dos adaptadores: compatible OpenAI (``POST /audio/transcriptions`` con
multipart) y MiniMax ASR (``POST /speech_to_text``, modelo ``asr-1.0``). El
valor por defecto es ``DisabledTranscriptionProvider``: sin proveedor
configurado la transcripción no se intenta y el agente responde un acuse corto.

Igual que ``ai_provider.py``, el puerto no importa PyQt, Flask, Peewee ni
dependencias HTTP externas: sólo la biblioteca estándar.
"""

from __future__ import annotations

import http.client
import json
import uuid
from dataclasses import dataclass, field
from urllib import error, request

_CONNECTION_MESSAGE = (
    "No se pudo conectar con el proveedor de transcripción. Revisá la conexión."
)

_EXTENSIONS = {
    "audio/ogg": "ogg",
    "audio/opus": "opus",
    "audio/mpeg": "mp3",
    "audio/mp3": "mp3",
    "audio/wav": "wav",
    "audio/x-wav": "wav",
    "audio/mp4": "m4a",
    "audio/m4a": "m4a",
    "audio/aac": "aac",
    "audio/webm": "webm",
    "audio/amr": "amr",
}

#: Tope del cuerpo de error que se muestra al usuario (sin secretos).
_MAX_ERROR_DETAIL = 300


class TranscriptionError(Exception):
    """Error base del proveedor de transcripción."""

    code = "error"


class TranscriptionDisabledError(TranscriptionError):
    """La transcripción no está configurada o no tiene clave."""

    code = "deshabilitado"


class TranscriptionTimeoutError(TranscriptionError):
    """La llamada al proveedor superó el tiempo máximo."""

    code = "timeout"


class TranscriptionConnectionError(TranscriptionError):
    """No se pudo establecer conexión con el proveedor."""

    code = "sin_conexion"


class TranscriptionRejectedError(TranscriptionError):
    """El proveedor rechazó el audio o la solicitud."""

    code = "rechazado"


class TranscriptionInvalidResponseError(TranscriptionError):
    """El proveedor devolvió una respuesta inválida o vacía."""

    code = "respuesta_invalida"


class TranscriptionAudioTooLargeError(TranscriptionError):
    """El audio supera el tamaño máximo configurado."""

    code = "audio_grande"


@dataclass(frozen=True)
class TranscriptionResult:
    """Texto transcripto del audio (sin exponer el audio en ``repr``)."""

    text: str = field(repr=False)
    model: str = ""


@dataclass(frozen=True)
class TranscriptionConfig:
    """Configuración mínima del adaptador compatible OpenAI."""

    model: str
    base_url: str
    api_key: str = field(repr=False)
    language: str = "es"


class DisabledTranscriptionProvider:
    """Proveedor apagado: siempre falla sin llamar a nadie."""

    name = "disabled"
    model = ""
    enabled = False

    def transcribe(
        self, audio: bytes, *, mimetype: str, timeout: float
    ) -> TranscriptionResult:
        raise TranscriptionDisabledError(
            "La transcripción de audio está deshabilitada."
        )


def _error_detail(body: bytes) -> str:
    detail = body.decode("utf-8", errors="replace").strip()
    if not detail:
        return ""
    try:
        payload = json.loads(detail)
    except json.JSONDecodeError:
        return detail[:_MAX_ERROR_DETAIL]
    if isinstance(payload, dict):
        provider_error = payload.get("error")
        if isinstance(provider_error, dict) and provider_error.get("message"):
            return str(provider_error["message"])[:_MAX_ERROR_DETAIL]
        if isinstance(provider_error, str) and provider_error.strip():
            return provider_error[:_MAX_ERROR_DETAIL]
        base_resp = payload.get("base_resp")
        if isinstance(base_resp, dict) and base_resp.get("status_msg"):
            return str(base_resp["status_msg"])[:_MAX_ERROR_DETAIL]
        if payload.get("message"):
            return str(payload["message"])[:_MAX_ERROR_DETAIL]
    return detail[:_MAX_ERROR_DETAIL]


def _audio_filename(mimetype: str) -> str:
    base = (mimetype or "").split(";", 1)[0].strip().lower()
    return f"audio.{_EXTENSIONS.get(base, 'bin')}"


def post_multipart(
    url: str,
    headers: dict,
    fields: dict,
    file_field: str,
    filename: str,
    content_type: str,
    audio: bytes,
    timeout: float,
) -> dict:
    """POST multipart con la biblioteca estándar y errores tipados.

    Aislado en una función para poder reemplazarlo en los tests y para no
    agregar dependencias HTTP al servidor de la fábrica.
    """

    boundary = f"----FEMAG{uuid.uuid4().hex}"
    chunks: list[bytes] = []
    for name, value in fields.items():
        chunks.extend(
            [
                f"--{boundary}\r\n".encode(),
                f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode(),
                str(value).encode("utf-8"),
                b"\r\n",
            ]
        )
    chunks.extend(
        [
            f"--{boundary}\r\n".encode(),
            (
                f'Content-Disposition: form-data; name="{file_field}"; '
                f'filename="{filename}"\r\n'
                f"Content-Type: {content_type}\r\n\r\n"
            ).encode("utf-8"),
            audio,
            b"\r\n",
            f"--{boundary}--\r\n".encode(),
        ]
    )
    body = b"".join(chunks)
    request_headers = dict(headers)
    request_headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"
    request_headers["Content-Length"] = str(len(body))
    http_request = request.Request(
        url, data=body, headers=request_headers, method="POST"
    )
    try:
        with request.urlopen(http_request, timeout=timeout) as response:
            raw = response.read()
    except error.HTTPError as exc:
        detail = ""
        try:
            detail = _error_detail(exc.read())
        except Exception:  # noqa: BLE001 - el cuerpo de error es opcional
            detail = ""
        message = f"El proveedor de transcripción respondió HTTP {exc.code}."
        if detail:
            message = f"El proveedor de transcripción rechazó el audio: {detail}"
        raise TranscriptionRejectedError(message) from exc
    except error.URLError as exc:
        if isinstance(exc.reason, TimeoutError):
            raise TranscriptionTimeoutError(_CONNECTION_MESSAGE) from exc
        raise TranscriptionConnectionError(_CONNECTION_MESSAGE) from exc
    except TimeoutError as exc:
        raise TranscriptionTimeoutError(_CONNECTION_MESSAGE) from exc
    except http.client.HTTPException as exc:
        raise TranscriptionConnectionError(_CONNECTION_MESSAGE) from exc
    except OSError as exc:
        raise TranscriptionConnectionError(_CONNECTION_MESSAGE) from exc
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise TranscriptionInvalidResponseError(
            "El proveedor de transcripción devolvió una respuesta inválida."
        ) from exc
    if not isinstance(payload, dict):
        raise TranscriptionInvalidResponseError(
            "El proveedor de transcripción devolvió una respuesta inválida."
        )
    return payload


class OpenAICompatibleTranscriptionProvider:
    """Proveedor compatible OpenAI (``/audio/transcriptions``)."""

    name = "openai_compatible"
    endpoint_path = "/audio/transcriptions"

    def __init__(self, config: TranscriptionConfig, transport=post_multipart):
        self.config = config
        self.model = config.model
        self._transport = transport

    @property
    def enabled(self) -> bool:
        """Verdadero solo si el proveedor tiene una clave cargada."""

        return bool((self.config.api_key or "").strip())

    @staticmethod
    def _raise_provider_error(payload) -> None:
        """Error de negocio con HTTP 200 (formato MiniMax ``base_resp``)."""

        if not isinstance(payload, dict):
            return
        base_resp = payload.get("base_resp")
        if not isinstance(base_resp, dict):
            return
        code = base_resp.get("status_code")
        if code in (None, 0, "0"):
            return
        detail = str(base_resp.get("status_msg") or code)[:_MAX_ERROR_DETAIL]
        raise TranscriptionRejectedError(
            f"El proveedor de transcripción rechazó el audio: {detail}"
        )

    def transcribe(
        self, audio: bytes, *, mimetype: str, timeout: float
    ) -> TranscriptionResult:
        if not (self.config.api_key or "").strip():
            raise TranscriptionDisabledError(
                "La transcripción de audio está deshabilitada."
            )
        if not audio:
            raise TranscriptionInvalidResponseError(
                "El audio recibido está vacío."
            )
        base_url = (self.config.base_url or "").rstrip("/")
        url = f"{base_url}{self.endpoint_path}"
        headers = {
            "Authorization": f"Bearer {self.config.api_key}",
            "Accept": "application/json",
        }
        fields = {
            "model": self.config.model,
            "language": self.config.language,
            "response_format": "json",
        }
        effective_mime = (mimetype or "application/octet-stream").strip()
        payload = self._transport(
            url,
            headers,
            fields,
            "file",
            _audio_filename(effective_mime),
            effective_mime,
            audio,
            timeout,
        )
        self._raise_provider_error(payload)
        text = payload.get("text") if isinstance(payload, dict) else None
        if not isinstance(text, str):
            raise TranscriptionInvalidResponseError(
                "El proveedor de transcripción no devolvió texto."
            )
        text = text.strip()
        if not text:
            raise TranscriptionInvalidResponseError(
                "El proveedor de transcripción devolvió una transcripción vacía."
            )
        return TranscriptionResult(text=text, model=self.model)


class MinimaxTranscriptionProvider(OpenAICompatibleTranscriptionProvider):
    """Proveedor MiniMax ASR (``POST /speech_to_text``, modelo ``asr-1.0``).

    MiniMax no expone ``/audio/transcriptions`` (responde 404): su API de
    transcripción es ``/v1/speech_to_text`` con el mismo multipart
    (``file``, ``model``, ``language``, ``response_format=json``) y respuesta
    ``{"text": ..., "duration": ...}``. Comparte transporte y validaciones con
    el adaptador OpenAI-compatible.
    """

    name = "minimax"
    endpoint_path = "/speech_to_text"
