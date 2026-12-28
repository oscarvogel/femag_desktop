"""Cupo diario y registro persistente de IA (#1110): servicio base."""

from __future__ import annotations

import logging
import socket
import threading
from datetime import date, datetime, timedelta, timezone

import pytest
from peewee import SqliteDatabase

from app.config.database import bind_database, database_proxy
from app.models.agent import AgentUsage, AgentUsageDaily
from app.models.audit import AuditLog
from app.models.base import utc_now
from app.models.security import User
from app.models.system import AppParameter
from app.services import ai_usage_service
from app.services.ai_provider import AICallRecord, AIUsage
from app.services.ai_usage_service import (
    AIUsageLimitService,
    argentina_day,
    record_usage,
)

from conftest import _crear_usuario


def _set_param(key, value):
    row, created = AppParameter.get_or_create(key=key, defaults={"value": value})
    if not created:
        row.value = value
        row.save()
    return row


def _set_daily(day, scope, used):
    row, created = AgentUsageDaily.get_or_create(
        day=day, scope=scope, defaults={"used": used}
    )
    if not created:
        row.used = used
        row.save()
    return row


def _daily_used(day, scope):
    row = AgentUsageDaily.get_or_none(
        (AgentUsageDaily.day == day) & (AgentUsageDaily.scope == scope)
    )
    return None if row is None else row.used


def _record(result="ok", *, usage=None, feature="captura_orden"):
    return AICallRecord(
        feature=feature,
        provider="fake",
        model="fake-model",
        usage=usage,
        duration_ms=12,
        result=result,
    )


# ----------------------------------------------------------------------
# Límites configurados
# ----------------------------------------------------------------------


def test_limites_ausentes_usan_predeterminados(db):
    limits = AIUsageLimitService().load()

    assert limits.per_user == 100
    assert limits.total == 500


def test_limite_cero_se_acepta_y_bloquea(db, caplog):
    user = _crear_usuario("admin_limites")
    _set_param("ia.limite_diario_usuario", "0")
    _set_param("ia.limite_diario_global", "5")

    with caplog.at_level(logging.WARNING, logger="femag.ai"):
        limits = AIUsageLimitService().load()

    assert limits.per_user == 0
    assert limits.total == 5
    assert caplog.records == []

    day = date(2026, 12, 28)
    now = datetime(2026, 12, 28, 12, 0, tzinfo=timezone.utc)
    assert AIUsageLimitService().reserve(user.id, now=now) == "limite_usuario"
    assert _daily_used(day, f"user:{user.id}") == 0
    assert _daily_used(day, "global") == 0


def test_limite_global_cero_no_descuenta_al_usuario(db):
    user = _crear_usuario("admin_global_cero")
    _set_param("ia.limite_diario_usuario", "100")
    _set_param("ia.limite_diario_global", "0")

    now = datetime(2026, 12, 28, 12, 0, tzinfo=timezone.utc)
    result = AIUsageLimitService().reserve(user.id, now=now)

    assert result == "limite_global"
    assert _daily_used(date(2026, 12, 28), f"user:{user.id}") == 0
    assert _daily_used(date(2026, 12, 28), "global") == 0


@pytest.mark.parametrize("bad", ["abc", "-1", "1.5", "", "  ", "1_000", "1000001"])
def test_valores_invalidos_usan_predeterminado_y_avisan_sin_valor(
    db, caplog, bad
):
    _set_param("ia.limite_diario_usuario", bad)
    _set_param("ia.limite_diario_global", bad)

    with caplog.at_level(logging.WARNING, logger="femag.ai"):
        limits = AIUsageLimitService().load()

    assert limits.per_user == 100
    assert limits.total == 500
    assert len(caplog.records) == 2
    for record in caplog.records:
        assert record.name == "femag.ai"
        message = record.getMessage()
        if bad.strip():
            assert bad not in message
        assert "valor" not in message.lower() or "inválido" in message.lower()


def test_limites_validos_en_bordes(db):
    _set_param("ia.limite_diario_usuario", "1000000")
    _set_param("ia.limite_diario_global", " 42 ")

    limits = AIUsageLimitService().load()

    assert limits.per_user == 1_000_000
    assert limits.total == 42


# ----------------------------------------------------------------------
# Guardar límites: permisos, validación, auditoría
# ----------------------------------------------------------------------


def test_guardar_limites_actualiza_audita_y_rige_en_siguiente_pedido(db):
    admin = _crear_usuario("admin_limites")
    _set_param("ia.limite_diario_usuario", "100")
    _set_param("ia.limite_diario_global", "500")

    saved = AIUsageLimitService().save(
        actor_user_id=admin.id, per_user=1, total=2
    )

    assert saved.per_user == 1
    assert saved.total == 2
    assert AIUsageLimitService().load().per_user == 1
    assert AIUsageLimitService().load().total == 2

    log = AuditLog.get(AuditLog.action == "configurar limites de ia")
    assert log.user == "admin_limites"
    assert log.old_value == {"per_user": 100, "total": 500}
    assert log.new_value == {"per_user": 1, "total": 2}

    day = date(2026, 12, 28)
    now = datetime(2026, 12, 28, 12, 0, tzinfo=timezone.utc)
    other = _crear_usuario("otro_usuario_limites", "Secretaría")
    third = _crear_usuario("tercer_usuario_limites", "Secretaría")
    assert AIUsageLimitService().reserve(admin.id, now=now) == "ok"
    assert AIUsageLimitService().reserve(admin.id, now=now) == "limite_usuario"
    assert AIUsageLimitService().reserve(other.id, now=now) == "ok"
    assert AIUsageLimitService().reserve(third.id, now=now) == "limite_global"
    assert _daily_used(day, f"user:{other.id}") == 1
    assert _daily_used(day, f"user:{third.id}") == 0
    assert _daily_used(day, "global") == 2


def test_guardar_limites_sin_cambios_no_audita(db):
    admin = _crear_usuario("admin_sin_cambio")
    _set_param("ia.limite_diario_usuario", "25")
    _set_param("ia.limite_diario_global", "75")
    before = AuditLog.select().count()

    AIUsageLimitService().save(
        actor_user_id=admin.id, per_user=25, total=75
    )

    assert AuditLog.select().count() == before


@pytest.mark.parametrize(
    "bad_key",
    ["ia.limite_diario_usuario", "ia.limite_diario_global"],
)
def test_guardar_limites_reemplaza_valor_invalido_y_audita(
    db, caplog, bad_key
):
    admin = _crear_usuario("admin_valor_invalido")
    _set_param("ia.limite_diario_usuario", "100")
    _set_param("ia.limite_diario_global", "500")
    _set_param(bad_key, "abc")
    before = AuditLog.select().count()

    saved = AIUsageLimitService().save(
        actor_user_id=admin.id, per_user=100, total=500
    )

    assert saved.per_user == 100
    assert saved.total == 500
    expected_value = "100" if bad_key == "ia.limite_diario_usuario" else "500"
    assert AppParameter.get(AppParameter.key == bad_key).value == expected_value
    assert AuditLog.select().count() == before + 1
    log = AuditLog.select().order_by(AuditLog.id.desc()).first()
    assert log.old_value == {"per_user": 100, "total": 500}
    assert log.new_value == {"per_user": 100, "total": 500}

    with caplog.at_level(logging.WARNING, logger="femag.ai"):
        limits = AIUsageLimitService().load()
    assert limits.per_user == 100
    assert limits.total == 500
    assert caplog.records == []


def test_guardar_limites_por_defecto_iguales_no_audita(db):
    admin = _crear_usuario("admin_default")
    before = AuditLog.select().count()

    AIUsageLimitService().save(
        actor_user_id=admin.id, per_user=100, total=500
    )

    assert AuditLog.select().count() == before
    assert AppParameter.select().count() == 0


def test_guardar_limites_requiere_administrador_habilitado(db):
    admin = _crear_usuario("admin_ok")
    normal = _crear_usuario("normal_limites", "Secretaría")
    inactive = _crear_usuario(
        "admin_inactivo", "Administrador", active=False
    )

    for actor_id in (normal.id, inactive.id, 999999):
        with pytest.raises(PermissionError):
            AIUsageLimitService().save(
                actor_user_id=actor_id, per_user=10, total=20
            )

    assert AppParameter.select().count() == 0
    assert AuditLog.select().count() == 0

    AIUsageLimitService().save(
        actor_user_id=admin.id, per_user=10, total=20
    )
    assert AIUsageLimitService().load().per_user == 10


@pytest.mark.parametrize(
    "per_user, total",
    [
        (True, 500),
        (100, False),
        ("100", 500),
        (100, "500"),
        (1.5, 500),
        (None, 500),
        (-1, 500),
        (100, -1),
        (1_000_001, 500),
        (100, 1_000_001),
        (10, 10.0),
    ],
)
def test_guardar_limites_rechaza_invalidos_sin_tocar_nada(
    db, per_user, total
):
    admin = _crear_usuario("admin_invalidos")
    _set_param("ia.limite_diario_usuario", "30")
    _set_param("ia.limite_diario_global", "60")

    with pytest.raises(ValueError):
        AIUsageLimitService().save(
            actor_user_id=admin.id, per_user=per_user, total=total
        )

    assert AIUsageLimitService().load().per_user == 30
    assert AIUsageLimitService().load().total == 60
    assert AuditLog.select().count() == 0


# ----------------------------------------------------------------------
# Reserva diaria
# ----------------------------------------------------------------------


def test_dia_argentina_cambia_a_las_tres_utc(db):
    assert argentina_day(
        datetime(2026, 12, 29, 2, 59, tzinfo=timezone.utc)
    ) == date(2026, 12, 28)
    assert argentina_day(
        datetime(2026, 12, 29, 3, 0, tzinfo=timezone.utc)
    ) == date(2026, 12, 29)

    user = _crear_usuario("admin_dia")
    _set_param("ia.limite_diario_usuario", "1")
    _set_param("ia.limite_diario_global", "10")
    before_midnight = datetime(2026, 12, 29, 2, 59, tzinfo=timezone.utc)
    after_midnight = datetime(2026, 12, 29, 3, 0, tzinfo=timezone.utc)

    assert AIUsageLimitService().reserve(user.id, now=before_midnight) == "ok"
    assert AIUsageLimitService().reserve(user.id, now=before_midnight) == "limite_usuario"
    assert AIUsageLimitService().reserve(user.id, now=after_midnight) == "ok"

    assert _daily_used(date(2026, 12, 28), f"user:{user.id}") == 1
    assert _daily_used(date(2026, 12, 28), "global") == 1
    assert _daily_used(date(2026, 12, 29), f"user:{user.id}") == 1
    assert _daily_used(date(2026, 12, 29), "global") == 1


def test_ultimo_cupo_usuario_pasa_y_siguiente_no(db):
    user = _crear_usuario("admin_cupo_usuario")
    other = _crear_usuario("otro_cupo_usuario", "Secretaría")
    day = date(2026, 12, 28)
    now = datetime(2026, 12, 28, 15, 0, tzinfo=timezone.utc)
    _set_param("ia.limite_diario_usuario", "100")
    _set_param("ia.limite_diario_global", "500")
    _set_daily(day, f"user:{user.id}", 99)

    assert AIUsageLimitService().reserve(user.id, now=now) == "ok"
    assert AIUsageLimitService().reserve(user.id, now=now) == "limite_usuario"
    assert AIUsageLimitService().reserve(other.id, now=now) == "ok"

    assert _daily_used(day, f"user:{user.id}") == 100
    assert _daily_used(day, f"user:{other.id}") == 1
    assert _daily_used(day, "global") == 2


def test_ultimo_cupo_global_no_descuenta_al_usuario(db):
    user = _crear_usuario("admin_cupo_global")
    day = date(2026, 12, 28)
    now = datetime(2026, 12, 28, 15, 0, tzinfo=timezone.utc)
    _set_param("ia.limite_diario_usuario", "100")
    _set_param("ia.limite_diario_global", "500")
    _set_daily(day, "global", 499)
    _set_daily(day, f"user:{user.id}", 10)

    assert AIUsageLimitService().reserve(user.id, now=now) == "ok"
    assert _daily_used(day, "global") == 500
    assert _daily_used(day, f"user:{user.id}") == 11

    assert AIUsageLimitService().reserve(user.id, now=now) == "limite_global"
    assert _daily_used(day, "global") == 500
    assert _daily_used(day, f"user:{user.id}") == 11


def test_limites_se_releen_en_cada_reserva_sin_cache(db):
    user = _crear_usuario("admin_sin_cache")
    now = datetime(2026, 12, 28, 15, 0, tzinfo=timezone.utc)
    admin = user

    AIUsageLimitService().save(
        actor_user_id=admin.id, per_user=1, total=10
    )
    assert AIUsageLimitService().reserve(user.id, now=now) == "ok"
    assert AIUsageLimitService().reserve(user.id, now=now) == "limite_usuario"

    AIUsageLimitService().save(
        actor_user_id=admin.id, per_user=2, total=10
    )
    assert AIUsageLimitService().reserve(user.id, now=now) == "ok"
    assert AIUsageLimitService().reserve(user.id, now=now) == "limite_usuario"


# ----------------------------------------------------------------------
# Registro de llamadas
# ----------------------------------------------------------------------


def test_record_usage_guarda_metadatos_y_tokens(db):
    user = _crear_usuario("operador_registro", "Secretaría")
    record_usage(
        _record(usage=AIUsage(tokens_in=11, tokens_out=7, tokens_total=18)),
        user_id=user.id,
        workstation="PUESTO-1",
        prompt_version=1,
    )

    row = AgentUsage.get()
    assert row.request_id
    assert row.user_id == user.id
    assert row.workstation == "PUESTO-1"
    assert row.feature == "captura_orden"
    assert row.provider == "fake"
    assert row.model == "fake-model"
    assert row.prompt_version == 1
    assert row.tokens_in == 11
    assert row.tokens_out == 7
    assert row.tokens_total == 18
    assert row.duration_ms == 12
    assert row.result == "ok"
    assert row.created_at is not None


def test_record_usage_tokens_ausentes_quedan_null(db):
    user = _crear_usuario("operador_sin_tokens", "Secretaría")
    record_usage(_record(usage=None), user_id=user.id)
    record_usage(_record(usage=AIUsage()), user_id=user.id)

    rows = list(AgentUsage.select().order_by(AgentUsage.id))
    assert len(rows) == 2
    for row in rows:
        assert row.tokens_in is None
        assert row.tokens_out is None
        assert row.tokens_total is None
        assert row.workstation == socket.gethostname()


def test_record_usage_resultado_override(db):
    record_usage(_record("ok"), user_id=123, result="respuesta_invalida")

    assert AgentUsage.get().result == "respuesta_invalida"


def test_record_usage_resuelve_username_sin_distinguir_mayusculas(db):
    user = _crear_usuario("Gerente.Ia", "Secretaría")

    record_usage(_record(), username="gerente.ia")
    record_usage(_record(), username="no-existe")

    rows = list(AgentUsage.select().order_by(AgentUsage.id))
    assert rows[0].user_id == user.id
    assert rows[1].user_id is None


def test_record_usage_nunca_lanza_y_loguea_solo_tipo_sin_texto_ni_traceback(
    db, monkeypatch, caplog
):
    class FallaRara(RuntimeError):
        pass

    def boom(*args, **kwargs):
        raise FallaRara("SECRETO_DB_TEXTO")

    monkeypatch.setattr(AgentUsage, "create", boom)
    with caplog.at_level(logging.WARNING, logger="femag.ai"):
        record_usage(_record(), user_id=1, workstation="PUESTO")

    assert len(caplog.records) == 1
    log = caplog.records[0]
    assert log.name == "femag.ai"
    assert "FallaRara" in log.getMessage()
    assert "SECRETO_DB_TEXTO" not in caplog.text
    assert log.exc_info is None
    assert not log.exc_text


# ----------------------------------------------------------------------
# Conexión por hilo
# ----------------------------------------------------------------------


def test_hilo_trabajo_con_sqlite_en_archivo_registra_y_cierra_su_conexion(
    tmp_path,
):
    previous = database_proxy.obj
    database = SqliteDatabase(str(tmp_path / "agente.sqlite"))
    bind_database(database)
    database.connect(reuse_if_open=True)
    try:
        database.create_tables([AgentUsage])
        resultado = {}

        def worker():
            resultado["cerrada_antes"] = database.is_closed()
            record_usage(_record(), user_id=7, workstation="HILO")
            resultado["cerrada_despues"] = database.is_closed()

        thread = threading.Thread(target=worker)
        thread.start()
        thread.join(timeout=15)
        assert not thread.is_alive()

        assert resultado == {"cerrada_antes": True, "cerrada_despues": True}
        assert not database.is_closed()
        row = AgentUsage.get()
        assert row.user_id == 7
        assert row.workstation == "HILO"
    finally:
        if not database.is_closed():
            database.close()
        bind_database(previous)


def test_hilo_trabajo_no_cierra_conexion_que_no_abrio(tmp_path):
    previous = database_proxy.obj
    database = SqliteDatabase(str(tmp_path / "agente_reuso.sqlite"))
    bind_database(database)
    database.connect(reuse_if_open=True)
    try:
        database.create_tables([AgentUsage])
        resultado = {}

        def worker():
            database.connect(reuse_if_open=True)
            resultado["cerrada_antes"] = database.is_closed()
            record_usage(_record(), user_id=8, workstation="HILO-REUSO")
            resultado["cerrada_despues"] = database.is_closed()
            if not database.is_closed():
                database.close()

        thread = threading.Thread(target=worker)
        thread.start()
        thread.join(timeout=15)
        assert not thread.is_alive()

        assert resultado == {"cerrada_antes": False, "cerrada_despues": False}
        assert not database.is_closed()
        assert AgentUsage.get().user_id == 8
    finally:
        if not database.is_closed():
            database.close()
        bind_database(previous)
