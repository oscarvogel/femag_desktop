"""Gateway de WhatsApp para el agente comercial (#1125, etapa 2, tramo B2).

Adaptador mínimo sobre la API v1 del gateway (``oscarvogel/vogel_whatsapp_api``):

- envío de texto con ``externalRef`` para idempotencia (scope ``messages:send``);
- consulta de estado de un mensaje (scope ``instances:read``);
- lectura de entrantes por polling con ``GET /api/v1/admin/messages``
  (scope ``logs:read``), filtrando ``direction=inbound`` e ``isGroup=false``.

El gateway se configura por entorno (``FEMAG_COMMERCIAL_AGENT_GATEWAY_*`` más
``FEMAG_COMMERCIAL_AGENT_INSTANCE_ID``) y no depende de la configuración
central de WhatsApp del puesto. Nunca se deriva un teléfono desde
``senderJid``/LID: el único campo válido es ``senderPhone``.
"""

from __future__ import annotations

import json
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from app.services.commercial_agent_context import CommercialAgentSettings
from app.services.whatsapp_api_client import (
    WhatsAppApiClient,
    WhatsAppApiConfig,
    WhatsAppApiError,
)

AGENT_ACTOR_ID = "agente_comercial"
AGENT_ACTOR_NAME = "Agente comercial FEMAG"


class CommercialAgentGateway:
    """Operaciones de WhatsApp que necesita el agente comercial."""

    def __init__(self, settings: CommercialAgentSettings):
        self.settings = settings

    @property
    def configured(self) -> bool:
        return bool(
            self.settings.gateway_base_url
            and self.settings.gateway_api_key
            and self.settings.instance_id
        )

    def _require(self) -> str:
        if not self.configured:
            raise WhatsAppApiError(
                "Falta configurar el gateway de WhatsApp del agente comercial."
            )
        return str(self.settings.instance_id)

    def _client(self) -> WhatsAppApiClient:
        instance_id = self._require()
        return WhatsAppApiClient(
            WhatsAppApiConfig(
                base_url=self.settings.gateway_base_url,
                api_key=self.settings.gateway_api_key,
                instance_id=instance_id,
                timeout_seconds=self.settings.gateway_timeout_seconds,
                enabled=True,
            )
        )

    def send_text(
        self,
        *,
        phone: str,
        message: str,
        external_ref: str | None = None,
    ) -> dict:
        return self._client().send_text(
            phone=phone,
            message=message,
            instance_id=self._require(),
            external_ref=external_ref,
            actor_id=AGENT_ACTOR_ID,
            actor_name=AGENT_ACTOR_NAME,
        )

    def get_message(self, message_id: str) -> dict:
        return self._client().get_message(
            message_id, instance_id=self._require()
        )

    def download_media(self, message_id: str) -> tuple[bytes, str | None]:
        """Descarga el audio entrante para transcribirlo (#1145)."""

        return self._client().download_media(
            message_id,
            instance_id=self._require(),
            max_bytes=self.settings.transcribe_max_bytes,
        )

    def list_inbound(
        self,
        *,
        from_iso: str | None = None,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> tuple[list[dict], dict]:
        """Lee entrantes recientes (paginación hacia atrás).

        Devuelve ``(mensajes, paginacion)``. El orden del gateway es de más
        nuevo a más viejo; quien llama debe ordenar antes de procesar.
        """

        instance_id = self._require()
        params = {
            "direction": "inbound",
            "instanceId": instance_id,
            "isGroup": "false",
            "limit": str(limit or self.settings.gateway_poll_limit),
        }
        if from_iso:
            params["from"] = from_iso
        if cursor:
            params["cursor"] = cursor
        url = (
            f"{self.settings.gateway_base_url}/api/v1/admin/messages?"
            f"{urlencode(params)}"
        )
        request = Request(
            url,
            headers={
                "X-API-Key": self.settings.gateway_api_key,
                "Accept": "application/json",
                "User-Agent": "FEMAG-Desktop/commercial-agent",
            },
            method="GET",
        )
        try:
            with urlopen(
                request, timeout=self.settings.gateway_timeout_seconds
            ) as response:
                raw = response.read().decode("utf-8")
        except HTTPError as exc:
            message = None
            try:
                payload = json.loads(exc.read().decode("utf-8"))
                message = payload.get("error") or payload.get("message")
            except Exception:  # noqa: BLE001 - el cuerpo de error es opcional
                message = None
            raise WhatsAppApiError(
                message or f"El gateway respondió HTTP {exc.code}.",
                status_code=exc.code,
            ) from exc
        except URLError as exc:
            raise WhatsAppApiError(
                "No se pudo conectar con el gateway de WhatsApp."
            ) from exc
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise WhatsAppApiError(
                "El gateway devolvió una respuesta inválida."
            ) from exc
        if not payload.get("success"):
            raise WhatsAppApiError(
                payload.get("error")
                or payload.get("message")
                or "Error del gateway."
            )
        data = payload.get("data") or []
        pagination = payload.get("pagination") or {}
        return [dict(item) for item in data], dict(pagination)
