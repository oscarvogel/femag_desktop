"""Bandeja de oportunidades comerciales del agente proactivo (#1125, etapa 1).

Tabla propia del agente (no toca pedidos, clientes, stock ni precios). Se
registra en ``AGENT_MODELS`` para que la cree ``ensure_agent_schema`` sin
bloquear el arranque de puestos con una base anterior.
"""

from __future__ import annotations

from peewee import CharField, DateField, FloatField, IntegerField

from app.models.audit import JSONTextField
from app.models.base import BaseModel


class CommercialOpportunity(BaseModel):
    """Una oportunidad comercial detectada, con su evidencia ERP y seguimiento."""

    STATUS_NEW = "nueva"
    STATUS_IN_REVIEW = "en_revision"
    STATUS_CONTACTED = "contactada"
    STATUS_DISCARDED = "descartada"
    STATUS_CLOSED = "cerrada"
    STATUSES = (
        STATUS_NEW,
        STATUS_IN_REVIEW,
        STATUS_CONTACTED,
        STATUS_DISCARDED,
        STATUS_CLOSED,
    )
    OPEN_STATUSES = (STATUS_NEW, STATUS_IN_REVIEW, STATUS_CONTACTED)

    REASON_NO_REBUY = "sin_recompra"
    REASON_VOLUME_DROP = "caida_volumen"
    REASON_OVERDUE = "recompra_vencida"
    REASON_PENDING_ORDER = "pedido_sin_seguimiento"
    REASONS = (
        REASON_NO_REBUY,
        REASON_VOLUME_DROP,
        REASON_OVERDUE,
        REASON_PENDING_ORDER,
    )

    # Identidad estable por condición y período (o por pedido). Re-ejecutar el
    # detector actualiza la misma fila en vez de duplicarla.
    opportunity_key = CharField(max_length=128, unique=True)
    client_id = IntegerField(index=True)
    client_name = CharField()
    product_id = IntegerField(null=True, index=True)
    product_name = CharField(null=True)
    salesperson_id = IntegerField(null=True)
    salesperson_name = CharField(null=True)
    reason = CharField()
    priority = FloatField(default=0.0)
    status = CharField(default=STATUS_NEW)
    responsible = CharField(null=True)
    next_contact_date = DateField(null=True)
    cutoff_date = DateField(index=True)
    evidence = JSONTextField(null=True)
    closed_reason = CharField(null=True)

    class Meta:
        table_name = "commercial_opportunity"
        indexes = (
            (("status", "reason"), False),
            (("client_id", "status"), False),
        )
