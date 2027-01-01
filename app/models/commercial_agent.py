"""Tablas del agente comercial proactivo (#1125).

Tablas propias del agente (no toca pedidos, clientes, stock ni precios). Se
registran en ``AGENT_MODELS`` para que las cree ``ensure_agent_schema`` sin
bloquear el arranque de puestos con una base anterior.

- Etapa 1 (tramo A): ``commercial_opportunity`` (bandeja de oportunidades).
- Etapa 2 (tramo B): ``commercial_conversation``, ``commercial_message``,
  ``commercial_signal`` y ``commercial_gateway_checkpoint`` (conversación por
  cliente, mensajes con dedupe e idempotencia, señales registradas por el
  agente y checkpoint de lectura del gateway de WhatsApp).
"""

from __future__ import annotations

from peewee import (
    CharField,
    DateField,
    DateTimeField,
    FloatField,
    ForeignKeyField,
    IntegerField,
    TextField,
)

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
    REASON_MONTHLY = "planificacion_mensual"
    REASONS = (
        REASON_MONTHLY,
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


class CommercialConversation(BaseModel):
    """Conversación comercial por empresa/instancia/cliente (etapa 2)."""

    STATUS_DRAFT = "borrador"
    STATUS_OPEN = "abierta"
    STATUS_PAUSED_HUMAN = "pausada_humano"
    STATUS_ESCALATED = "escalada"
    STATUS_OPT_OUT = "opt_out"
    STATUS_CLOSED = "cerrada"
    STATUSES = (
        STATUS_DRAFT,
        STATUS_OPEN,
        STATUS_PAUSED_HUMAN,
        STATUS_ESCALATED,
        STATUS_OPT_OUT,
        STATUS_CLOSED,
    )
    #: Estados en los que el agente no inicia ni continúa mensajes solo.
    BLOCKED_STATUSES = (
        STATUS_PAUSED_HUMAN,
        STATUS_ESCALATED,
        STATUS_OPT_OUT,
        STATUS_CLOSED,
    )

    # company:instancia:cliente. Si la instancia no está configurada (modo
    # simulación) se usa el valor "simulacion".
    conversation_key = CharField(max_length=160, unique=True)
    company_key = CharField(default="femag")
    instance_id = CharField(null=True, index=True)
    client_id = IntegerField(index=True)
    client_name = CharField()
    client_phone = CharField(null=True)
    opportunity_id = IntegerField(null=True, index=True)
    product_id = IntegerField(null=True)
    channel = CharField(default="whatsapp")
    status = CharField(default=STATUS_DRAFT, index=True)
    responsible = CharField(null=True)
    human_taker = CharField(null=True)
    human_taken_at = DateTimeField(null=True)
    last_inbound_at = DateTimeField(null=True)
    last_outbound_at = DateTimeField(null=True)
    next_contact_at = DateTimeField(null=True)
    followups_sent = IntegerField(default=0)
    escalation_reason = CharField(null=True)
    closed_reason = CharField(null=True)
    evidence = JSONTextField(null=True)

    class Meta:
        table_name = "commercial_conversation"
        indexes = (
            (("status", "client_id"), False),
            (("opportunity_id", "status"), False),
        )


class CommercialMessage(BaseModel):
    """Mensaje de una conversación, entrante o saliente (etapa 2)."""

    DIRECTION_INBOUND = "inbound"
    DIRECTION_OUTBOUND = "outbound"

    ROLE_CLIENT = "cliente"
    ROLE_ASSISTANT = "asistente"
    ROLE_SYSTEM = "sistema"
    ROLE_HUMAN = "humano"

    # Saliente. ``borrador`` es un mensaje que todavía no se envió ni encoló;
    # ``pendiente`` es un saliente aprobado listo para la próxima corrida.
    STATUS_DRAFT = "borrador"
    STATUS_PENDING = "pendiente"
    STATUS_QUEUED = "encolado"
    STATUS_ACCEPTED = "aceptado"
    STATUS_DELIVERED = "entregado"
    STATUS_READ = "leido"
    STATUS_FAILED = "fallido"
    STATUS_DISCARDED = "descartado"
    # Entrante / interno.
    STATUS_RECEIVED = "recibido"
    STATUS_INTERNAL = "interno"
    OUTBOUND_STATUSES = (
        STATUS_DRAFT,
        STATUS_PENDING,
        STATUS_QUEUED,
        STATUS_ACCEPTED,
        STATUS_DELIVERED,
        STATUS_READ,
        STATUS_FAILED,
        STATUS_DISCARDED,
    )
    #: Estado del gateway equivalente a los estados propios.
    GATEWAY_STATUS_MAP = {
        "queued": STATUS_QUEUED,
        "processing": STATUS_QUEUED,
        "accepted": STATUS_ACCEPTED,
        "sent": STATUS_ACCEPTED,
        "delivered": STATUS_DELIVERED,
        "read": STATUS_READ,
        "failed": STATUS_FAILED,
    }

    conversation = ForeignKeyField(
        CommercialConversation,
        backref="messages",
        on_delete="CASCADE",
    )
    direction = CharField()
    role = CharField()
    body = TextField()
    seq = IntegerField()
    status = CharField(default=STATUS_DRAFT, index=True)
    # Inbound: gw:<id del gateway>. Outbound: ref:<external_ref>. Interno:
    # int:<conversación>:<seq>. Garantiza que un mensaje no se procese ni se
    # envíe dos veces.
    dedupe_key = CharField(max_length=200, unique=True)
    external_ref = CharField(max_length=300, null=True, unique=True)
    gateway_message_id = CharField(max_length=180, null=True, index=True)
    attempts = IntegerField(default=0)
    next_retry_at = DateTimeField(null=True)
    error = TextField(null=True)
    sent_at = DateTimeField(null=True)
    delivered_at = DateTimeField(null=True)
    read_at = DateTimeField(null=True)
    failed_at = DateTimeField(null=True)
    payload = JSONTextField(null=True)

    class Meta:
        table_name = "commercial_message"
        indexes = (
            (("conversation", "seq"), True),
            (("conversation", "created_at"), False),
        )


class CommercialSignal(BaseModel):
    """Señal comercial registrada durante una conversación (etapa 2).

    Sólo registra intención o información declarada por el cliente; nunca
    crea órdenes, remitos, presupuestos ni cambios de precio/stock.
    """

    KIND_INTEREST = "interes"
    KIND_ORDER_INTENT = "intencion_pedido"
    KIND_OBJECTION = "objecion"
    KIND_NO_PURCHASE_REASON = "motivo_no_compra"
    KIND_FOLLOWUP_AGREEMENT = "acuerdo_seguimiento"
    KIND_ESCALATION = "escalamiento"
    KIND_OPT_OUT = "opt_out"
    KIND_ORDER_RECOVERED = "pedido_recuperado"
    #: Tipos que la IA puede proponer en su respuesta.
    AI_KINDS = (
        KIND_INTEREST,
        KIND_ORDER_INTENT,
        KIND_OBJECTION,
        KIND_NO_PURCHASE_REASON,
        KIND_FOLLOWUP_AGREEMENT,
    )
    KINDS = (
        *AI_KINDS,
        KIND_ESCALATION,
        KIND_OPT_OUT,
        KIND_ORDER_RECOVERED,
    )

    SOURCE_AGENT = "agente"
    SOURCE_HUMAN = "humano"
    SOURCE_SYSTEM = "sistema"

    conversation = ForeignKeyField(
        CommercialConversation,
        backref="signals",
        null=True,
        on_delete="SET NULL",
    )
    client_id = IntegerField(index=True)
    opportunity_id = IntegerField(null=True, index=True)
    kind = CharField(index=True)
    product_id = IntegerField(null=True)
    product_name = CharField(null=True)
    detail = JSONTextField(null=True)
    source = CharField(default=SOURCE_AGENT)
    message = ForeignKeyField(
        CommercialMessage,
        backref="signals",
        null=True,
        on_delete="SET NULL",
    )

    class Meta:
        table_name = "commercial_signal"
        indexes = (
            (("client_id", "kind"), False),
            (("opportunity_id", "kind"), False),
        )


class CommercialPilotClient(BaseModel):
    """Cliente seleccionado para el piloto del agente comercial (#1149)."""

    STATUS_ACTIVE = "activo"
    STATUS_REMOVED = "baja"
    STATUSES = (STATUS_ACTIVE, STATUS_REMOVED)

    client_id = IntegerField(unique=True, index=True)
    client_name = CharField()
    status = CharField(default=STATUS_ACTIVE, index=True)
    added_by = CharField(null=True)
    removed_by = CharField(null=True)
    removed_at = DateTimeField(null=True)

    class Meta:
        table_name = "commercial_pilot_client"
        indexes = ((("status",), False),)


class CommercialGatewayCheckpoint(BaseModel):
    """Último mensaje entrante leído del gateway por instancia (etapa 2, B2).

    El gateway pagina hacia atrás y ``from`` es inclusivo; por eso se guarda el
    ``createdAt`` máximo procesado y los duplicados se descartan por
    ``dedupe_key`` (``gw:<id>``), nunca por posición del cursor.
    """

    instance_id = CharField(max_length=120, unique=True)
    last_created_at = DateTimeField(null=True)
    last_message_id = CharField(max_length=180, null=True)

    class Meta:
        table_name = "commercial_gateway_checkpoint"
