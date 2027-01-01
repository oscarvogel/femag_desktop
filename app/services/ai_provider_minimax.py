"""Adaptador del proveedor MiniMax sobre el puerto ``AIProvider``.

Mantiene el mismo endpoint, encabezados, payload y mensajes al usuario que
usaba la captura asistida de órdenes, pero devuelve errores tipados.
"""

from __future__ import annotations

import http.client
import json
from uuid import uuid4
from dataclasses import dataclass, field
from urllib import error, request

from app.services.ai_provider import (
    AIProviderDisabledError,
    AIProviderInvalidResponseError,
    AIProviderRejectedError,
    AIProviderTimeoutError,
    AIProviderConnectionError,
    AIRequest,
    AIResponse,
    AIUsage,
)

_CONNECTION_MESSAGE = "No se pudo conectar con el proveedor de IA. Revisá la conexión."


@dataclass(frozen=True)
class MinimaxConfig:
    """Configuración mínima del adaptador MiniMax."""

    model: str
    base_url: str
    api_key: str = field(repr=False)


def provider_error_detail(detail: str) -> str:
    """Extrae el mensaje útil del JSON de error del proveedor."""

    if not detail:
        return ""
    try:
        payload = json.loads(detail)
    except json.JSONDecodeError:
        return detail.strip()
    if isinstance(payload, dict):
        provider_error = payload.get("error")
        if isinstance(provider_error, dict) and provider_error.get("message"):
            return str(provider_error["message"]).strip()
        if payload.get("message"):
            return str(payload["message"]).strip()
    return detail.strip()


def post_json(url: str, headers: dict, payload: dict, timeout: float) -> dict:
    """POST JSON con la librería estándar y errores tipados.

    Se aísla en una función para que los tests puedan reemplazarla y para no
    agregar dependencias HTTP al servidor de la fábrica.
    """

    body = json.dumps(payload).encode("utf-8")
    http_request = request.Request(
        url,
        data=body,
        headers=headers,
        method="POST",
    )
    try:
        with request.urlopen(http_request, timeout=timeout) as response:
            raw = response.read()
    except error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", errors="replace")[:500]
        except Exception:
            detail = ""
        message = f"El proveedor de IA respondió HTTP {exc.code}."
        clean_detail = provider_error_detail(detail)
        if clean_detail:
            message = f"El proveedor de IA rechazó la solicitud: {clean_detail}"
        raise AIProviderRejectedError(message) from exc
    except error.URLError as exc:
        if isinstance(exc.reason, TimeoutError):
            raise AIProviderTimeoutError(_CONNECTION_MESSAGE) from exc
        raise AIProviderConnectionError(_CONNECTION_MESSAGE) from exc
    except TimeoutError as exc:
        raise AIProviderTimeoutError(_CONNECTION_MESSAGE) from exc
    except http.client.HTTPException as exc:
        raise AIProviderConnectionError(_CONNECTION_MESSAGE) from exc
    except OSError as exc:
        raise AIProviderConnectionError(_CONNECTION_MESSAGE) from exc
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise AIProviderInvalidResponseError(
            "El proveedor de IA devolvió una respuesta inválida."
        ) from exc


def _token_count(value) -> int | None:
    if type(value) is int and value >= 0:
        return value
    return None


class MinimaxProvider:
    """Proveedor MiniMax compatible con OpenAI."""

    name = "minimax"

    def __init__(self, config: MinimaxConfig, transport=post_json):
        self.config = config
        self.model = config.model
        self._transport = transport

    @property
    def enabled(self) -> bool:
        """Verdadero solo si el proveedor tiene una clave cargada."""

        return bool((self.config.api_key or "").strip())

    def complete(self, request: AIRequest, *, timeout: float) -> AIResponse:
        if not (self.config.api_key or "").strip():
            raise AIProviderDisabledError("El proveedor de IA está deshabilitado.")

        url = f"{self.config.base_url}/chat/completions"
        payload = {
            "model": self.config.model,
            "messages": request.messages,
            # El pensamiento adaptativo consume parte del presupuesto de salida.
            # Con 4000 el modelo podía gastarlo pensando y devolver content vacío.
            "max_completion_tokens": 32768,
            "reasoning_effort": "low",
            # MiniMax-M3.1-Flash exige pensamiento adaptativo: rechaza
            # thinking.type=disabled con HTTP 400.
            "thinking": {"type": "adaptive"},
            "stream": False,
        }
        if self.name == "opencode":
            payload = {key: payload[key] for key in ("model", "messages", "stream")}
        headers = {
            "Authorization": f"Bearer {self.config.api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        if self.name == "opencode":
            headers["User-Agent"] = "FEMAG-Desktop/1.0 (commercial-agent; Python urllib)"
            headers["x-opencode-session"] = self.session_id
        response = self._transport(url, headers, payload, timeout)

        base_resp = response.get("base_resp") if isinstance(response, dict) else None
        if isinstance(base_resp, dict):
            code = base_resp.get("status_code")
            if code not in (None, 0, "0"):
                message = base_resp.get("status_msg") or f"status_code {code}"
                raise AIProviderRejectedError(
                    f"MiniMax rechazó la solicitud: {message}"
                )

        try:
            choice = response["choices"][0]
            message = choice["message"]
        except (KeyError, IndexError, TypeError) as exc:
            raise AIProviderInvalidResponseError(
                "El proveedor de IA no devolvió una respuesta utilizable."
            ) from exc
        if not isinstance(message, dict):
            raise AIProviderInvalidResponseError(
                "El proveedor de IA no devolvió una respuesta utilizable."
            )

        content = message.get("content")
        if isinstance(content, list):
            content = "".join(
                part.get("text", "")
                for part in content
                if isinstance(part, dict) and part.get("type") == "text"
            )
        # Con pensamiento adaptativo el modelo puede dejar content vacío y volcar
        # el JSON en reasoning_content. Se usa solo si contiene el marcador.
        if not isinstance(content, str) or not content.strip():
            reasoning = message.get("reasoning_content")
            marker = request.json_marker
            if self.name == "minimax" and isinstance(reasoning, str) and marker and marker in reasoning:
                content = reasoning
        finish_reason = (
            choice.get("finish_reason") if isinstance(choice, dict) else None
        )
        if not isinstance(content, str) or not content.strip():
            detail = f" (finish_reason={finish_reason})" if finish_reason else ""
            raise AIProviderInvalidResponseError(
                f"El proveedor de IA devolvió una respuesta vacía{detail}. "
                "Probá con una foto más chica o reportá el problema."
            )

        raw_usage = response.get("usage") if isinstance(response, dict) else None
        if not isinstance(raw_usage, dict):
            raw_usage = {}
        usage = AIUsage(
            tokens_in=_token_count(raw_usage.get("prompt_tokens")),
            tokens_out=_token_count(raw_usage.get("completion_tokens")),
            tokens_total=_token_count(raw_usage.get("total_tokens")),
        )
        return AIResponse(
            text=content,
            usage=usage,
            raw_usage=raw_usage,
            finish_reason=finish_reason if isinstance(finish_reason, str) else None,
        )


class OpenCodeProvider(MinimaxProvider):
    """OpenCode Console con modelos de Chat Completions."""

    name = "opencode"

    def __init__(self, config, transport=post_json):
        super().__init__(config, transport)
        self.session_id = uuid4().hex
