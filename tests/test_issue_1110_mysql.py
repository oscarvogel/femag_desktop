"""Concurrencia del cupo diario de IA en MariaDB (#1110).

Cada test crea una base descartable ``femag_test_1110_*`` y la elimina al
final. Se usan conexiones independientes por hilo y una barrera para que los
pedidos arranquen a la vez. Si faltan las variables ``FEMAG_TEST_MYSQL_*``,
los tests se saltan con el motivo.
"""

from __future__ import annotations

import os
import threading
import uuid
from datetime import date, datetime, timezone

import pymysql
import pytest
from peewee import MySQLDatabase

from app.config.database import bind_database, database_proxy
from app.config.schema import ensure_runtime_schema
from app.models import AGENT_MODELS, ALL_MODELS, SYNC_MODELS
from app.models.agent import AgentUsage, AgentUsageDaily
from app.models.system import AppParameter
from app.services.ai_usage_service import AIUsageLimitService


def _mysql_config() -> dict | None:
    host = os.getenv("FEMAG_TEST_MYSQL_HOST")
    if not host:
        return None
    return {
        "host": host,
        "port": int(os.getenv("FEMAG_TEST_MYSQL_PORT", "3306")),
        "user": os.getenv("FEMAG_TEST_MYSQL_USER", "root"),
        "password": os.getenv("FEMAG_TEST_MYSQL_PASSWORD", ""),
    }


@pytest.fixture()
def mysql_models():
    config = _mysql_config()
    if config is None:
        pytest.skip("MySQL de pruebas no configurado (FEMAG_TEST_MYSQL_*)")

    admin = pymysql.connect(**config, autocommit=True)
    database_name = f"femag_test_1110_{os.getpid()}_{uuid.uuid4().hex[:8]}"
    with admin.cursor() as cursor:
        cursor.execute(
            f"CREATE DATABASE `{database_name}` "
            "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
        )

    database = MySQLDatabase(
        database_name,
        host=config["host"],
        port=config["port"],
        user=config["user"],
        password=config["password"],
        charset="utf8mb4",
    )
    previous = database_proxy.obj
    bind_database(database)
    database.connect()
    try:
        database.create_tables(
            [*ALL_MODELS, *SYNC_MODELS, *AGENT_MODELS]
        )
        yield database
    finally:
        database.close()
        bind_database(previous)
        try:
            with admin.cursor() as cursor:
                cursor.execute(f"DROP DATABASE IF EXISTS `{database_name}`")
        finally:
            admin.close()


def _set_param(key, value):
    row, created = AppParameter.get_or_create(
        key=key, defaults={"value": str(value)}
    )
    if not created:
        row.value = str(value)
        row.save()
    return row


def _daily_used(day, scope):
    row = AgentUsageDaily.get_or_none(
        (AgentUsageDaily.day == day) & (AgentUsageDaily.scope == scope)
    )
    return None if row is None else row.used


def _connection_id() -> int:
    row = database_proxy.obj.execute_sql("SELECT CONNECTION_ID()").fetchone()
    return int(row[0])


def _run_workers(functions) -> list[dict]:
    barrier = threading.Barrier(len(functions))
    results: list[dict] = []

    def runner(index, function):
        database = None
        connection_id = None
        try:
            database = database_proxy.obj
            database.connect(reuse_if_open=True)
            connection_id = _connection_id()
            barrier.wait(timeout=20)
            value = function()
            results.append(
                {
                    "worker": index,
                    "ok": True,
                    "value": value,
                    "connection": connection_id,
                }
            )
        except Exception as exc:  # noqa: BLE001 - el test compara el fallo
            results.append(
                {
                    "worker": index,
                    "ok": False,
                    "type": type(exc).__name__,
                    "message": str(exc),
                    "connection": connection_id,
                }
            )
        finally:
            if database is not None and not database.is_closed():
                database.close()

    threads = [
        threading.Thread(target=runner, args=(index, function))
        for index, function in enumerate(functions)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=45)
    assert all(not thread.is_alive() for thread in threads), "hilo colgado"
    assert len(results) == len(functions), results
    return results


NOW = datetime(2026, 12, 28, 15, 0, tzinfo=timezone.utc)
DAY = date(2026, 12, 28)


# ----------------------------------------------------------------------
# Concurrencia
# ----------------------------------------------------------------------


def test_mysql_ultimo_cupo_usuario(mysql_models):
    _set_param("ia.limite_diario_usuario", "3")
    _set_param("ia.limite_diario_global", "100")
    AgentUsageDaily.create(day=DAY, scope="user:101", used=0)
    AgentUsageDaily.create(day=DAY, scope="global", used=0)

    results = _run_workers(
        [
            lambda: AIUsageLimitService().reserve(101, now=NOW)
            for _ in range(8)
        ]
    )

    assert all(row["ok"] for row in results), results
    assert len({row["connection"] for row in results}) == 8
    values = [row["value"] for row in results]
    assert values.count("ok") == 3
    assert values.count("limite_usuario") == 5
    assert _daily_used(DAY, "user:101") == 3
    assert _daily_used(DAY, "global") == 3


def test_mysql_ultimo_cupo_global_sin_descontar_a_los_usuarios(mysql_models):
    _set_param("ia.limite_diario_usuario", "100")
    _set_param("ia.limite_diario_global", "5")
    user_ids = list(range(201, 213))
    for user_id in user_ids:
        AgentUsageDaily.create(
            day=DAY, scope=f"user:{user_id}", used=0
        )
    AgentUsageDaily.create(day=DAY, scope="global", used=0)

    results = _run_workers(
        [
            lambda user_id=user_id: AIUsageLimitService().reserve(
                user_id, now=NOW
            )
            for user_id in user_ids
        ]
    )

    assert all(row["ok"] for row in results), results
    assert len({row["connection"] for row in results}) == 12
    values = [row["value"] for row in results]
    assert values.count("ok") == 5
    assert values.count("limite_global") == 7
    assert _daily_used(DAY, "global") == 5
    user_rows = list(
        AgentUsageDaily.select().where(
            (AgentUsageDaily.day == DAY)
            & (AgentUsageDaily.scope != "global")
        )
    )
    assert len(user_rows) == 12
    assert sum(row.used for row in user_rows) == 5


def test_mysql_primer_pedido_del_dia_desde_ocho_hilos(mysql_models):
    _set_param("ia.limite_diario_usuario", "100")
    _set_param("ia.limite_diario_global", "100")

    results = _run_workers(
        [
            lambda: AIUsageLimitService().reserve(301, now=NOW)
            for _ in range(8)
        ]
    )

    assert all(row["ok"] for row in results), results
    assert len({row["connection"] for row in results}) == 8
    assert [row["value"] for row in results] == ["ok"] * 8
    assert _daily_used(DAY, "user:301") == 8
    assert _daily_used(DAY, "global") == 8


def test_mysql_ensure_runtime_schema_dos_veces_conserva_datos(mysql_models):
    database = mysql_models
    AgentUsage.create(
        request_id="req-mysql-1110",
        user_id=7,
        workstation="PUESTO",
        feature="captura_orden",
        provider="minimax",
        model="m",
        tokens_in=None,
        tokens_out=None,
        tokens_total=None,
        duration_ms=5,
        result="ok",
    )
    AgentUsageDaily.create(day=DAY, scope="global", used=2)

    ensure_runtime_schema(database)
    ensure_runtime_schema(database)

    assert AgentUsage.select().count() == 1
    row = AgentUsage.get(AgentUsage.request_id == "req-mysql-1110")
    assert row.feature == "captura_orden"
    assert row.result == "ok"
    assert AgentUsageDaily.select().count() == 1
    assert _daily_used(DAY, "global") == 2
    assert any(
        index.unique and set(index.columns) == {"day", "scope"}
        for index in database.get_indexes("agent_usage_daily")
    )
