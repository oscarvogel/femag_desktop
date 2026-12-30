"""Agenda de seguimientos comerciales acordados (#1125, etapa 2).

Cuando el cliente acuerda una fecha para que lo contacten, el motor
conversacional guarda esa fecha en ``commercial_conversation.next_contact_at``
(hora local de Argentina configurable) y en
``commercial_opportunity.next_contact_date``. Este servicio lista la agenda
(vencidos, fecha puntual o próximos días) y devuelve los vencimientos que el
ciclo ``run`` debe recontactar.

La agenda es de lectura: el recontacto efectivo lo hace
``CommercialConversationService.draft_scheduled_followup`` y sale por el
outbox de siempre, con allowlist, horario y topes.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from app.models.commercial_agent import CommercialConversation, CommercialSignal
from app.models.masters import Product
from app.services.commercial_agent_context import (
    CommercialAgentSettings,
    argentina_now,
)


def _as_utc(value: datetime | str | None) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            value = datetime.fromisoformat(text)
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _iso(value) -> str | None:
    moment = _as_utc(value)
    return moment.isoformat() if moment is not None else None


class CommercialAgendaService:
    """Consulta de la agenda y selección de vencimientos a recontactar."""

    def __init__(self, settings: CommercialAgentSettings | None = None):
        self.settings = settings or CommercialAgentSettings.from_env()

    def due_conversations(
        self, *, now: datetime | None = None, limit: int | None = None
    ) -> list[CommercialConversation]:
        """Conversaciones con una fecha de contacto ya vencida (cualquier estado)."""

        moment = _as_utc(now) or datetime.now(timezone.utc)
        query = (
            CommercialConversation.select()
            .where(
                CommercialConversation.next_contact_at.is_null(False)
                & (CommercialConversation.next_contact_at <= moment)
            )
            .order_by(
                CommercialConversation.next_contact_at.asc(),
                CommercialConversation.id.asc(),
            )
        )
        if limit is not None:
            query = query.limit(max(1, int(limit)))
        return list(query)

    def list_items(
        self,
        *,
        due_on: date | None = None,
        within_days: int | None = None,
        only_open: bool = False,
        now: datetime | None = None,
        limit: int = 200,
    ) -> list[dict]:
        """Contactos comprometidos, ordenados por fecha de contacto."""

        moment = _as_utc(now) or datetime.now(timezone.utc)
        today = argentina_now(moment).date()
        last_day = (
            today + timedelta(days=max(0, int(within_days)))
            if within_days is not None
            else None
        )
        rows = list(
            CommercialConversation.select()
            .where(CommercialConversation.next_contact_at.is_null(False))
            .order_by(
                CommercialConversation.next_contact_at.asc(),
                CommercialConversation.id.asc(),
            )
        )
        product_ids = {row.product_id for row in rows if row.product_id}
        products = {
            product.id: product.name
            for product in Product.select(Product.id, Product.name).where(
                Product.id.in_(product_ids)
            )
        } if product_ids else {}
        items: list[dict] = []
        for row in rows:
            if only_open and row.status != CommercialConversation.STATUS_OPEN:
                continue
            local_moment = argentina_now(_as_utc(row.next_contact_at))
            local_date = local_moment.date()
            if due_on is not None and local_date != due_on:
                continue
            if within_days is not None and not (today <= local_date <= last_day):
                continue
            agreement = (
                CommercialSignal.select()
                .where(
                    (CommercialSignal.conversation == row)
                    & (
                        CommercialSignal.kind
                        == CommercialSignal.KIND_FOLLOWUP_AGREEMENT
                    )
                )
                .order_by(CommercialSignal.id.desc())
                .first()
            )
            detail = agreement.detail if agreement is not None else None
            items.append(
                {
                    "conversacion_id": row.id,
                    "cliente_id": row.client_id,
                    "cliente_nombre": row.client_name,
                    "telefono": row.client_phone,
                    "producto_id": row.product_id,
                    "producto_nombre": (
                        products.get(row.product_id) if row.product_id else None
                    ),
                    "oportunidad_id": row.opportunity_id,
                    "fecha_contacto": local_date.isoformat(),
                    "hora_local": local_moment.strftime("%H:%M"),
                    "contacto_utc": _iso(row.next_contact_at),
                    "estado": row.status,
                    "responsable": row.responsible,
                    "puede_contactar": (
                        row.status == CommercialConversation.STATUS_OPEN
                    ),
                    "vencido": _as_utc(row.next_contact_at) <= moment,
                    "acuerdo": (
                        detail.get("detalle")
                        if isinstance(detail, dict)
                        else None
                    ),
                    "fecha_acuerdo": (
                        detail.get("fecha_seguimiento")
                        if isinstance(detail, dict)
                        else None
                    ),
                }
            )
            if len(items) >= max(1, int(limit)):
                break
        return items
