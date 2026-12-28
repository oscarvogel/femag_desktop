"""Puerto reutilizable para proveedores de IA.

Contratos mínimos para llamar a un proveedor sin acoplarse a MiniMax ni a
ninguna librería de red. El puerto no importa PyQt, Flask, Peewee ni PIL.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

logger = logging.getLogger("femag.ai")


@dataclass(frozen=True)
class AIRequest:
    """Pedido de finalización al proveedor."""

    messages: list[dict] = field(repr=False)
    json_marker: str | None = field(default=None, repr=False)


@dataclass(frozen=True)
class AIUsage:
    """Tokens informados por el proveedor; ``None`` significa no informado."""

    tokens_in: int | None = None
    tokens_out: int | None = None
    tokens_total: int | None = None


@dataclass(frozen=True)
class AIResponse:
    """Respuesta normalizada del proveedor."""

    text: str = field(repr=False)
    usage: AIUsage = field(default_factory=AIUsage)
    raw_usage: dict = field(default_factory=dict, repr=False)
    finish_reason: str | None = None


@runtime_checkable
class AIProvider(Protocol):
    """Puerto que implementa cada proveedor de IA."""

    name: str
    model: str

    def complete(self, request: AIRequest, *, timeout: float) -> AIResponse:
        ...


class AIProviderError(Exception):
    """Error base de un proveedor de IA."""

    code = "error"


class AIProviderDisabledError(AIProviderError):
    """El proveedor no está configurado o no tiene clave."""

    code = "deshabilitado"


class AIProviderTimeoutError(AIProviderError):
    """La llamada al proveedor superó el tiempo máximo."""

    code = "timeout"


class AIProviderConnectionError(AIProviderError):
    """No se pudo establecer conexión con el proveedor."""

    code = "sin_conexion"


class AIProviderRejectedError(AIProviderError):
    """El proveedor rechazó la solicitud."""

    code = "rechazado"


class AIProviderInvalidResponseError(AIProviderError):
    """El proveedor devolvió una respuesta inválida o vacía."""

    code = "respuesta_invalida"


class DisabledProvider:
    """Proveedor apagado: siempre falla sin llamar a nadie."""

    name = "disabled"
    model = ""

    def complete(self, request: AIRequest, *, timeout: float) -> AIResponse:
        raise AIProviderDisabledError("El proveedor de IA está deshabilitado.")


def _format_tokens(value: int | None) -> str:
    return "no informado" if value is None else str(value)


def _log_call(
    *,
    feature: str,
    provider_name: str,
    model: str,
    usage: AIUsage | None,
    started: float,
    result: str,
) -> None:
    elapsed_ms = (time.monotonic() - started) * 1000.0
    tokens_in = usage.tokens_in if usage is not None else None
    tokens_out = usage.tokens_out if usage is not None else None
    tokens_total = usage.tokens_total if usage is not None else None
    logger.info(
        "ai_call feature=%s proveedor=%s modelo=%s tokens_in=%s "
        "tokens_out=%s tokens_total=%s duracion_ms=%.1f resultado=%s",
        feature,
        provider_name,
        model,
        _format_tokens(tokens_in),
        _format_tokens(tokens_out),
        _format_tokens(tokens_total),
        elapsed_ms,
        result,
    )


def complete_logged(
    provider: AIProvider,
    request: AIRequest,
    *,
    timeout: float,
    feature: str,
) -> AIResponse:
    """Llama una sola vez al proveedor y registra el uso sin contenido.

    El registro incluye feature, proveedor, modelo, tokens, duración y
    resultado. Nunca registra el texto de la excepción, el prompt, la
    respuesta, el usuario, la URL ni la clave. Vuelve a lanzar la excepción
    original.
    """

    started = time.monotonic()
    provider_name = getattr(provider, "name", "")
    model = getattr(provider, "model", "")
    try:
        response = provider.complete(request, timeout=timeout)
    except AIProviderError as exc:
        _log_call(
            feature=feature,
            provider_name=provider_name,
            model=model,
            usage=None,
            started=started,
            result=exc.code,
        )
        raise
    except Exception:
        _log_call(
            feature=feature,
            provider_name=provider_name,
            model=model,
            usage=None,
            started=started,
            result="error",
        )
        raise

    _log_call(
        feature=feature,
        provider_name=provider_name,
        model=model,
        usage=response.usage,
        started=started,
        result="ok",
    )
    return response
