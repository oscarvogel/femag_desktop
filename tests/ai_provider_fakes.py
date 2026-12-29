"""Proveedor simulado reutilizable para tests de IA.

Cada elemento de ``responses`` puede ser:
- un texto (se devuelve como ``AIResponse.text``),
- una excepción (se lanza durante ``complete``),
- un ``AIResponse`` ya armado,
- un callable que recibe el pedido (se ejecuta durante la llamada; si
  devuelve un texto, excepción o ``AIResponse``, eso se usa como respuesta).
"""

from __future__ import annotations

import json

from app.services.ai_provider import AIResponse, AIUsage


class FakeProvider:
    """Proveedor falso que registra pedidos y no sale a la red."""

    name = "fake"
    model = "fake-model"

    def __init__(self, responses, *, name: str = "fake", model: str = "fake-model"):
        if isinstance(responses, (list, tuple)):
            self.responses = list(responses)
        else:
            self.responses = [responses]
        self.name = name
        self.model = model
        self.calls = 0
        self.requests: list = []
        self.timeouts: list[float] = []
        self._index = 0

    def complete(self, request, *, timeout: float) -> AIResponse:
        self.calls += 1
        self.requests.append(request)
        self.timeouts.append(timeout)
        if self._index >= len(self.responses):
            raise AssertionError("FakeProvider recibió más llamadas de las esperadas.")
        entry = self.responses[self._index]
        self._index += 1
        return self._resolve(entry, request)

    def _resolve(self, entry, request) -> AIResponse:
        if isinstance(entry, Exception):
            raise entry
        if isinstance(entry, type) and issubclass(entry, Exception):
            raise entry()
        if callable(entry):
            result = entry(request)
            if result is None:
                return AIResponse(
                    text="",
                    usage=AIUsage(),
                    raw_usage={},
                    finish_reason="stop",
                )
            return self._resolve(result, request)
        if isinstance(entry, AIResponse):
            return entry
        if isinstance(entry, dict):
            entry = json.dumps(entry, ensure_ascii=False)
        if isinstance(entry, str):
            return AIResponse(
                text=entry,
                usage=AIUsage(),
                raw_usage={},
                finish_reason="stop",
            )
        raise AssertionError(f"Respuesta simulada no soportada: {type(entry)!r}")
