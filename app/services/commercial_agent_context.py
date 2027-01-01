"""Contexto verificado para el agente comercial conversacional (#1125, etapa 2).

Arma los hechos que recibe el proveedor de IA: cliente, vendedor asignado,
productos relevantes con precio de la lista del cliente, IVA, unidad y la
evidencia de la oportunidad. No incluye costos internos ni datos de otros
clientes. El modelo no consulta la base: sólo recibe este JSON.

No expone stock: el sistema de stock todavía no está implementado y su saldo
no es confiable; el agente comercial ofrece lo que el cliente venía comprando
y nunca afirma falta de stock (ver prompt v3).

Reglas de precio: se reutiliza ``price_for_client_list`` y la rutina única de
importes (``compute_line_amounts``) con el descuento registrado del cliente,
igual que lo hace el circuito de órdenes/presupuestos.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from app.models.commercial_agent import CommercialOpportunity
from app.models.load_orders import LoadOrder, LoadOrderDestination, LoadOrderProduct
from app.models.masters import Client, Product, TipoIVA
from app.services.money import compute_line_amounts, quantize_money
from app.services.pricing import price_for_client_list

ARGENTINA_TZ = timezone(timedelta(hours=-3))
SEND_MODES = ("off", "dry_run", "pilot")


def argentina_now(now: datetime | None = None) -> datetime:
    """Mismo instante en hora de Argentina (los valores ingenuos son UTC)."""

    moment = now or datetime.now(timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(ARGENTINA_TZ)


def argentina_today(now: datetime | None = None) -> date:
    return argentina_now(now).date()


def _parse_hour_minute(value: str, default: tuple[int, int] = (9, 0)) -> tuple[int, int]:
    try:
        parts = str(value or "").split(":")
        hour = int(parts[0])
        minute = int(parts[1]) if len(parts) > 1 else 0
    except (TypeError, ValueError):
        return default
    if 0 <= hour <= 23 and 0 <= minute <= 59:
        return hour, minute
    return default


def agenda_contact_moment(
    followup_date: date, agenda_hour: str = "09:00"
) -> datetime:
    """Instante UTC en que corresponde retomar un contacto agendado."""

    hour, minute = _parse_hour_minute(agenda_hour)
    local = datetime(
        followup_date.year,
        followup_date.month,
        followup_date.day,
        hour,
        minute,
        tzinfo=ARGENTINA_TZ,
    )
    return local.astimezone(timezone.utc)


@dataclass(frozen=True)
class CommercialAgentSettings:
    """Parámetros del motor conversacional (etapa 2, tramos B1 y B2)."""

    company_key: str = "femag"
    instance_id: str | None = None
    history_days: int = 180
    max_context_products: int = 5
    max_history_messages: int = 10
    ai_timeout_seconds: float = 30.0
    ai_provider: str = "minimax"
    ai_model: str = "MiniMax-M3.1-Flash"
    ai_base_url: str = "https://api.minimax.io/v1"
    ai_api_key: str = ""
    ai_enabled: bool = False

    # Transcripción de notas de voz entrantes (#1145). Apagada por defecto:
    # sin proveedor configurado el agente responde un acuse corto sin IA.
    transcribe_provider: str = "disabled"
    transcribe_model: str = "whisper-1"
    transcribe_base_url: str = "https://api.openai.com/v1"
    transcribe_api_key: str = ""
    transcribe_language: str = "es"
    transcribe_timeout_seconds: float = 60.0
    transcribe_max_bytes: int = 15 * 1024 * 1024

    # Envío controlado por WhatsApp (tramo B2). Por defecto apagado.
    send_mode: str = "off"
    allowlist: tuple[str, ...] = ()
    # Los pilotos de producción proceden de la base. Las simulaciones usan listas
    # explícitas en memoria.
    pilot_source: str = "db"
    # Con True (default) un borrador no se envía hasta que un humano lo aprueba
    # y pasa a ``pendiente``; con False se mantiene el envío automático.
    approval_required: bool = True
    gateway_base_url: str = ""
    gateway_api_key: str = ""
    gateway_timeout_seconds: float = 15.0
    gateway_poll_limit: int = 50
    gateway_poll_max_pages: int = 3
    dispatch_limit: int = 20
    schedule_weekdays: tuple[int, ...] = (1, 2, 3, 4, 5)
    schedule_start: str = "09:00"
    schedule_end: str = "18:00"
    agenda_hour: str = "09:00"
    max_outbound_per_day: int = 20
    max_outbound_per_conversation_per_day: int = 2
    max_send_attempts: int = 3
    retry_backoff_seconds: int = 300
    max_retry_backoff_seconds: int = 3600
    monthly_enabled: bool = False
    kill_switch: bool = False

    @classmethod
    def from_db(cls):
        from app.services.commercial_configuration import load_agent_settings

        return load_agent_settings()

    @classmethod
    def from_mapping(cls, values) -> "CommercialAgentSettings":
        def text(name: str, default: str) -> str:
            raw = values.get(name)
            return str(raw).strip() if raw is not None and str(raw).strip() else default

        def integer(name: str, default: int) -> int:
            try:
                return int(text(name, str(default)))
            except ValueError:
                return default

        def number(name: str, default: float) -> float:
            try:
                return float(text(name, str(default)))
            except ValueError:
                return default

        def boolean(name: str, default: bool = False) -> bool:
            fallback = "1" if default else "0"
            return text(name, fallback).lower() in {"1", "true", "yes", "si", "sí", "on"}

        def items(name: str) -> tuple[str, ...]:
            raw = text(name, "")
            if not raw:
                return ()
            return tuple(
                part for part in re.split(r"[,;\s]+", raw) if part
            )

        def weekdays(name: str, default: tuple[int, ...]) -> tuple[int, ...]:
            parsed: list[int] = []
            for part in items(name):
                try:
                    value = int(part)
                except ValueError:
                    continue
                if 1 <= value <= 7 and value not in parsed:
                    parsed.append(value)
            return tuple(sorted(parsed)) if parsed else default

        provider = text("ai_provider", "minimax").lower()
        api_key = text("ai_api_key", "")
        enabled = provider not in {"", "disabled", "none", "off"} and bool(api_key)
        transcribe_provider = text(
            "transcribe_provider", "disabled"
        ).lower()
        transcribe_api_key = text("transcribe_api_key", "")
        transcribe_default_base = (
            "https://api.minimax.io/v1"
            if transcribe_provider == "minimax"
            else "https://api.openai.com/v1"
        )
        transcribe_default_model = (
            "asr-1.0" if transcribe_provider == "minimax" else "whisper-1"
        )
        instance_id = text("instance_id", "") or None
        kill_switch = boolean("kill_switch")
        raw_mode = text("send_mode", "off").lower()
        send_mode = raw_mode if raw_mode in SEND_MODES else "off"
        if kill_switch:
            send_mode = "off"
        approval_required = boolean(
            "approval_required", True
        )
        max_retry = max(
            1, integer("max_retry_backoff_seconds", 3600)
        )
        retry_base = max(
            0, integer("retry_backoff_seconds", 300)
        )
        return cls(
            company_key=text("company_key", "femag"),
            instance_id=instance_id,
            history_days=max(1, integer("context_history_days", 180)),
            max_context_products=max(
                1, integer("max_context_products", 5)
            ),
            max_history_messages=max(
                0, integer("max_history_messages", 10)
            ),
            ai_timeout_seconds=max(
                1.0, number("ai_timeout_seconds", 30.0)
            ),
            ai_provider=provider or "disabled",
            ai_model=text("ai_model", "MiniMax-M3.1-Flash"),
            ai_base_url=text(
                "ai_base_url", "https://api.minimax.io/v1"
            ).rstrip("/"),
            ai_api_key=api_key,
            ai_enabled=enabled,
            transcribe_provider=transcribe_provider or "disabled",
            transcribe_model=text(
                "transcribe_model",
                transcribe_default_model,
            ),
            transcribe_base_url=text(
                "transcribe_base_url",
                transcribe_default_base,
            ).rstrip("/"),
            transcribe_api_key=transcribe_api_key,
            transcribe_language=text(
                "transcribe_language", "es"
            ),
            transcribe_timeout_seconds=max(
                1.0,
                number("transcribe_timeout_seconds", 60.0),
            ),
            transcribe_max_bytes=max(
                1, integer("transcribe_max_mb", 15)
            )
            * 1024
            * 1024,
            send_mode=send_mode,
            allowlist=items("allowlist"),
            pilot_source="db",
            approval_required=approval_required,
            gateway_base_url=text(
                "gateway_base_url", ""
            ).rstrip("/"),
            gateway_api_key=text("gateway_api_key", ""),
            gateway_timeout_seconds=max(
                1.0, number("gateway_timeout_seconds", 15.0)
            ),
            gateway_poll_limit=max(
                1, min(1000, integer("gateway_poll_limit", 50))
            ),
            gateway_poll_max_pages=max(
                1, integer("gateway_poll_max_pages", 3)
            ),
            dispatch_limit=max(
                1, integer("dispatch_limit", 20)
            ),
            schedule_weekdays=weekdays(
                "schedule_weekdays", (1, 2, 3, 4, 5)
            ),
            schedule_start=text("schedule_start", "09:00"),
            schedule_end=text("schedule_end", "18:00"),
            agenda_hour=text("agenda_hour", "09:00"),
            max_outbound_per_day=max(
                0, integer("max_outbound_per_day", 20)
            ),
            max_outbound_per_conversation_per_day=max(
                0,
                integer(
                    "max_outbound_per_conversation_per_day", 2
                ),
            ),
            max_send_attempts=max(
                1, integer("max_send_attempts", 3)
            ),
            retry_backoff_seconds=retry_base,
            max_retry_backoff_seconds=max_retry,
            kill_switch=kill_switch,
        )

    @property
    def conversation_instance(self) -> str:
        return self.instance_id or "simulacion"

    @property
    def gateway_enabled(self) -> bool:
        return bool(
            self.gateway_base_url
            and self.gateway_api_key
            and self.instance_id
            and not self.kill_switch
        )

    @property
    def transcribe_enabled(self) -> bool:
        """Verdadero solo si hay proveedor de transcripción y clave."""

        return (
            self.transcribe_provider not in {"", "disabled", "none", "off"}
            and bool(self.transcribe_api_key)
        )


def build_ai_provider(settings: CommercialAgentSettings):
    """Proveedor de IA según la configuración; apagado si falta la clave."""

    from app.services.ai_provider import DisabledProvider

    if not settings.ai_enabled:
        return DisabledProvider()
    if settings.ai_provider not in {"minimax", "opencode"}:
        return DisabledProvider()
    from app.services.ai_provider_minimax import MinimaxConfig, MinimaxProvider, OpenCodeProvider

    adapter = OpenCodeProvider if settings.ai_provider == "opencode" else MinimaxProvider
    return adapter(
        MinimaxConfig(
            model=settings.ai_model,
            base_url=settings.ai_base_url,
            api_key=settings.ai_api_key,
        )
    )


def build_transcription_provider(settings: CommercialAgentSettings):
    """Proveedor de transcripción según la configuración; apagado si falta clave."""

    from app.services.audio_transcription import (
        DisabledTranscriptionProvider,
        MinimaxTranscriptionProvider,
        OpenAICompatibleTranscriptionProvider,
        TranscriptionConfig,
    )

    if not settings.transcribe_enabled:
        return DisabledTranscriptionProvider()
    provider_cls = {
        "openai_compatible": OpenAICompatibleTranscriptionProvider,
        "minimax": MinimaxTranscriptionProvider,
    }.get(settings.transcribe_provider)
    if provider_cls is None:
        return DisabledTranscriptionProvider()
    return provider_cls(
        TranscriptionConfig(
            model=settings.transcribe_model,
            base_url=settings.transcribe_base_url,
            api_key=settings.transcribe_api_key,
            language=settings.transcribe_language,
        )
    )


def serialize_opportunity_facts(opportunity: CommercialOpportunity) -> dict:
    """Evidencia de la oportunidad tal como se le muestra a la IA."""

    return {
        "id": opportunity.id,
        "motivo": opportunity.reason,
        "prioridad": opportunity.priority,
        "cliente": opportunity.client_name,
        "producto": opportunity.product_name,
        "vendedor": opportunity.salesperson_name,
        "fecha_corte": opportunity.cutoff_date.isoformat()
        if opportunity.cutoff_date
        else None,
        "evidencia": opportunity.evidence or {},
    }


class CommercialContextService:
    """Arma el contexto verificado de un cliente para el agente."""

    def __init__(self, settings: CommercialAgentSettings | None = None):
        self.settings = settings or CommercialAgentSettings.from_db()

    def _recent_product_ids(self, client_id: int, *, as_of: date) -> list[int]:
        since = as_of - timedelta(days=self.settings.history_days)
        effective = (LoadOrder.STATUS_ISSUED, LoadOrder.STATUS_CLOSED)
        rows = (
            LoadOrderProduct.select(LoadOrderProduct.product, LoadOrder.date)
            .join(
                LoadOrderDestination,
                on=(LoadOrderProduct.destination == LoadOrderDestination.id),
            )
            .join(LoadOrder, on=(LoadOrderDestination.order == LoadOrder.id))
            .where(
                (
                    (LoadOrderDestination.client == client_id)
                    | (LoadOrder.client == client_id)
                )
                & (LoadOrder.status.in_(effective))
                & (LoadOrder.date >= since)
                & (LoadOrder.date <= as_of)
            )
            .order_by(LoadOrder.date.desc())
            .limit(200)
        )
        seen: list[int] = []
        for row in rows:
            product_id = row.product_id
            if product_id and product_id not in seen:
                seen.append(product_id)
        return seen

    def _product_facts(self, product: Product, client: Client) -> dict:
        list_price = price_for_client_list(product, client)
        tipo_iva = product.tipo_iva
        iva_porcentaje = (
            float(tipo_iva.porcentaje)
            if tipo_iva is not None
            else float(TipoIVA.iva_default().porcentaje)
        )
        amounts = compute_line_amounts(
            quantity=Decimal("1"),
            unit_price=list_price,
            discount_percentage=client.descuento_porcentaje or 0.0,
            vat_percentage=iva_porcentaje,
        )
        return {
            "id": product.id,
            "nombre": product.name,
            "unidad": product.unit,
            "moneda": "ARS",
            "precio_unitario_neto": str(quantize_money(amounts.net_taxable)),
            "iva_porcentaje": iva_porcentaje,
            "precio_unitario_con_iva": str(quantize_money(amounts.total)),
        }

    def build(
        self,
        *,
        client_id: int,
        opportunity_id: int | None = None,
        product_id: int | None = None,
        as_of: date | None = None,
    ) -> dict:
        """Devuelve el JSON de hechos verificados o lanza ValueError."""

        client = Client.get_or_none(Client.id == client_id)
        if client is None:
            raise ValueError(f"Cliente inexistente: {client_id}")
        if not client.active:
            raise ValueError("El cliente está inactivo; no se prepara contacto.")

        as_of = as_of or argentina_today()
        opportunity = None
        if opportunity_id is not None:
            opportunity = CommercialOpportunity.get_or_none(
                CommercialOpportunity.id == opportunity_id
            )
            if opportunity is None:
                raise ValueError(f"Oportunidad inexistente: {opportunity_id}")
            if opportunity.client_id != client_id:
                raise ValueError("La oportunidad no pertenece al cliente indicado.")
            if product_id is None:
                product_id = opportunity.product_id

        ordered_ids: list[int] = []
        for candidate in (product_id, *self._recent_product_ids(client.id, as_of=as_of)):
            if candidate and candidate not in ordered_ids:
                ordered_ids.append(candidate)
            if len(ordered_ids) >= self.settings.max_context_products:
                break

        products: list[dict] = []
        for pid in ordered_ids:
            product = Product.get_or_none(Product.id == pid)
            if product is None:
                continue
            products.append(self._product_facts(product, client))

        salesperson = client.salesperson if client.salesperson_id else None
        facts = {
            "fecha_corte": as_of.isoformat(),
            "cliente": {
                "nombre": client.name,
                "vendedor": salesperson.name if salesperson is not None else None,
            },
            "productos": products,
            "oportunidad": (
                serialize_opportunity_facts(opportunity)
                if opportunity is not None
                else None
            ),
            "nota": (
                "Datos verificados de FEMAG al corte. El precio unitario neto "
                "corresponde a la lista vigente del cliente con el descuento "
                "registrado aplicado; el IVA se informa por separado."
            ),
        }
        return facts
