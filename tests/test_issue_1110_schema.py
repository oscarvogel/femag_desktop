"""Esquema de las tablas del agente/IA (#1110) en SQLite.

Las tablas ``agent_usage`` y ``agent_usage_daily`` no se exigen en el
arranque para no bloquear puestos viejos; ``ensure_runtime_schema`` las crea
y completa columnas sin perder datos.
"""

from __future__ import annotations

from datetime import date

import pytest
from peewee import SqliteDatabase

from app.config.database import bind_database, database_proxy
from app.config.schema import ensure_runtime_schema, validate_runtime_schema
from app.models import AGENT_MODELS, ALL_MODELS, SYNC_MODELS
from app.models.agent import AgentUsage, AgentUsageDaily


@pytest.fixture()
def temp_database(tmp_path):
    previous = database_proxy.obj
    database = SqliteDatabase(str(tmp_path / "agente_1110.sqlite"))
    bind_database(database)
    database.connect(reuse_if_open=True)
    try:
        yield database
    finally:
        if not database.is_closed():
            database.close()
        bind_database(previous)


def test_base_sin_tablas_nuevas_pasa_validacion(temp_database):
    database = temp_database
    database.create_tables([*ALL_MODELS, *SYNC_MODELS])
    tables = set(database.get_tables())

    assert "agent_usage" not in tables
    assert "agent_usage_daily" not in tables

    validate_runtime_schema(database)

    assert "agent_usage" not in set(database.get_tables())
    assert "agent_usage_daily" not in set(database.get_tables())


def test_ensure_runtime_schema_crea_tablas_indice_y_conserva_datos(
    temp_database,
):
    database = temp_database
    database.create_tables([*ALL_MODELS, *SYNC_MODELS])

    ensure_runtime_schema(database)

    assert {"agent_usage", "agent_usage_daily"} <= set(database.get_tables())
    indexes = database.get_indexes("agent_usage_daily")
    assert any(
        index.unique and set(index.columns) == {"day", "scope"}
        for index in indexes
    )

    AgentUsage.create(
        request_id="req-conservar",
        user_id=5,
        workstation="PUESTO",
        feature="captura_orden",
        provider="minimax",
        model="m",
        tokens_in=None,
        tokens_out=None,
        tokens_total=None,
        duration_ms=3,
        result="ok",
    )
    AgentUsageDaily.create(
        day=date(2026, 12, 28), scope="global", used=4
    )

    ensure_runtime_schema(database)
    ensure_runtime_schema(database)

    assert AgentUsage.select().count() == 1
    saved = AgentUsage.get(AgentUsage.request_id == "req-conservar")
    assert saved.feature == "captura_orden"
    assert saved.result == "ok"
    assert AgentUsageDaily.select().count() == 1
    daily = AgentUsageDaily.get()
    assert (daily.day, daily.scope, daily.used) == (
        date(2026, 12, 28),
        "global",
        4,
    )


def test_agent_usage_anterior_sin_columna_nullable_se_completa_sin_perder_filas(
    temp_database,
):
    database = temp_database
    database.execute_sql(
        """
        CREATE TABLE agent_usage (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at DATETIME,
            updated_at DATETIME,
            request_id VARCHAR(36) NOT NULL UNIQUE,
            user_id INTEGER,
            workstation VARCHAR(255),
            feature VARCHAR(255) NOT NULL,
            provider VARCHAR(255) NOT NULL,
            model VARCHAR(255) NOT NULL,
            prompt_version INTEGER,
            tokens_in INTEGER,
            tokens_out INTEGER,
            duration_ms INTEGER NOT NULL,
            result VARCHAR(255) NOT NULL
        )
        """
    )
    database.execute_sql(
        "INSERT INTO agent_usage ("
        "created_at, updated_at, request_id, user_id, workstation, feature, "
        "provider, model, prompt_version, tokens_in, tokens_out, duration_ms, result"
        ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            "2026-12-28 12:00:00",
            "2026-12-28 12:00:00",
            "req-viejo",
            9,
            "PUESTO-VIEJO",
            "asistente",
            "minimax",
            "m",
            1,
            10,
            5,
            25,
            "ok",
        ),
    )

    ensure_runtime_schema(database)

    columns = {column.name for column in database.get_columns("agent_usage")}
    assert "tokens_total" in columns
    row = AgentUsage.get(AgentUsage.request_id == "req-viejo")
    assert row.id == 1
    assert row.user_id == 9
    assert row.workstation == "PUESTO-VIEJO"
    assert row.feature == "asistente"
    assert row.tokens_in == 10
    assert row.tokens_out == 5
    assert row.tokens_total is None
    assert row.result == "ok"
    assert AgentUsage.select().count() == 1
    assert {model._meta.table_name for model in AGENT_MODELS} <= set(
        database.get_tables()
    )
