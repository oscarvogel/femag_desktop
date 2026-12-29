"""Registro persistente del uso de IA y contadores diarios (#1110).

Guarda una fila por llamada a la IA sin contenido (sin pedidos, respuestas,
archivos ni claves) y los contadores diarios que aplican el cupo del asistente.
Estas tablas se crean aparte de ``ALL_MODELS`` para no bloquear el arranque de
los puestos antes de que el administrador actualice la base.
"""

from __future__ import annotations

from peewee import CharField, DateField, IntegerField

from app.models.base import BaseModel


class AgentUsage(BaseModel):
    """Una fila por llamada a la IA; nunca guarda el contenido del pedido."""

    request_id = CharField(max_length=36, unique=True)
    # Sin clave foránea a propósito: el registro sobrevive aunque el usuario
    # se elimine o el nombre cambie, y no depende del esquema de seguridad.
    user_id = IntegerField(null=True, index=True)
    workstation = CharField(null=True)
    feature = CharField()
    provider = CharField()
    model = CharField()
    prompt_version = IntegerField(null=True)
    # NULL cuando el proveedor no informó tokens; nunca se guarda 0 por defecto.
    tokens_in = IntegerField(null=True)
    tokens_out = IntegerField(null=True)
    tokens_total = IntegerField(null=True)
    duration_ms = IntegerField()
    result = CharField()

    class Meta:
        table_name = "agent_usage"


class AgentUsageDaily(BaseModel):
    """Contador diario por alcance: ``global`` o ``user:<id>``."""

    day = DateField()
    scope = CharField()
    used = IntegerField(default=0)

    class Meta:
        table_name = "agent_usage_daily"
        indexes = ((("day", "scope"), True),)
