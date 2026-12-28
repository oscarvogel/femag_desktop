"""Cupo y registro del asistente de IA (#1110)."""

from __future__ import annotations

import json
import logging
from datetime import date, datetime, timezone

import pytest

from app.models.agent import AgentUsage, AgentUsageDaily
from app.models.security import User, UserProfile
from app.services import ai_usage_service
from app.services.ai_provider import (
    AIProviderRejectedError,
    AIProviderTimeoutError,
    AIResponse,
    AIUsage,
    DisabledProvider,
)
from app.services.ai_usage_service import argentina_day
from app.services.assistant_intent_service import (
    PROMPT_VERSION,
    interpret_request,
)
from app.services.permission_service import PermissionService

from ai_provider_fakes import FakeProvider


def _make_user(username="operador_asistente", *, profile_name="Secretaría", active=True):
    PermissionService().seed_defaults()
    profile = UserProfile.get(UserProfile.name == profile_name)
    return User.create(
        username=username, password_hash="x", profile=profile, active=active
    )


def _valid_response(datos=None):
    return json.dumps(
        {
            "schema_version": 1,
            "tipo": "abrir_ventana",
            "accion": "preparar_orden_carga",
            "datos": {
                "cliente": "González",
                "producto": "fécula",
                "cantidad": "28 toneladas",
                "fecha": None,
            }
            if datos is None
            else datos,
            "campo": None,
        },
        ensure_ascii=False,
    )


def _daily(day, scope, used):
    row, created = AgentUsageDaily.get_or_create(
        day=day, scope=scope, defaults={"used": used}
    )
    if not created:
        row.used = used
        row.save()
    return row


def _used(day, scope):
    row = AgentUsageDaily.get_or_none(
        (AgentUsageDaily.day == day) & (AgentUsageDaily.scope == scope)
    )
    return None if row is None else row.used


def _request_text():
    return "Prepará una carga de 28 toneladas de fécula para González"


def test_pedido_100_pasa_y_101_no_y_otro_usuario_sigue_pudiendo(db):
    user = _make_user("operador_uno")
    other = _make_user("operador_dos")
    now = datetime(2026, 12, 28, 15, 0, tzinfo=timezone.utc)
    day = argentina_day(now)
    _daily(day, f"user:{user.id}", 99)
    _daily(day, "global", 99)

    provider = FakeProvider([_valid_response()])
    first = interpret_request(
        _request_text(), user_id=user.id, provider=provider, now=now
    )
    assert first.status == "abrir_ventana"
    assert provider.calls == 1
    assert _used(day, f"user:{user.id}") == 100
    assert _used(day, "global") == 100

    blocked = interpret_request(
        _request_text(), user_id=user.id, provider=provider, now=now
    )
    assert blocked.status == "limite_usuario"
    assert blocked.action_key is None
    assert "límite" in blocked.message.lower()
    assert "mañana" in blocked.message.lower()
    assert "manual" in blocked.message.lower()
    assert provider.calls == 1
    assert _used(day, f"user:{user.id}") == 100
    assert _used(day, "global") == 100

    other_provider = FakeProvider([_valid_response()])
    other_result = interpret_request(
        _request_text(), user_id=other.id, provider=other_provider, now=now
    )
    assert other_result.status == "abrir_ventana"
    assert other_provider.calls == 1
    assert _used(day, f"user:{other.id}") == 1
    assert _used(day, "global") == 101

    rows = list(AgentUsage.select().order_by(AgentUsage.id))
    assert len(rows) == 2
    assert [row.result for row in rows] == ["ok", "ok"]


def test_global_500_501_sin_descontar_al_usuario(db):
    user = _make_user()
    now = datetime(2026, 12, 28, 15, 0, tzinfo=timezone.utc)
    day = argentina_day(now)
    _daily(day, "global", 500)

    provider = FakeProvider([_valid_response()])
    blocked = interpret_request(
        _request_text(), user_id=user.id, provider=provider, now=now
    )

    assert blocked.status == "limite_global"
    assert "mañana" in blocked.message.lower()
    assert "manual" in blocked.message.lower()
    assert provider.calls == 0
    assert AgentUsage.select().count() == 0
    assert _used(day, f"user:{user.id}") == 0
    assert _used(day, "global") == 500

    _daily(day, "global", 499)
    allowed = interpret_request(
        _request_text(), user_id=user.id, provider=provider, now=now
    )
    assert allowed.status == "abrir_ventana"
    assert provider.calls == 1
    assert _used(day, f"user:{user.id}") == 1
    assert _used(day, "global") == 500

    second = FakeProvider([_valid_response()])
    again_blocked = interpret_request(
        _request_text(), user_id=user.id, provider=second, now=now
    )
    assert again_blocked.status == "limite_global"
    assert second.calls == 0
    assert _used(day, f"user:{user.id}") == 1
    assert _used(day, "global") == 500
    assert AgentUsage.select().count() == 1


def test_exito_registra_una_fila_con_tokens_y_contexto(db):
    user = _make_user()
    provider = FakeProvider(
        [
            AIResponse(
                text=_valid_response(),
                usage=AIUsage(tokens_in=11, tokens_out=7, tokens_total=18),
            )
        ]
    )

    result = interpret_request(
        _request_text(),
        user_id=user.id,
        provider=provider,
        workstation="PUESTO-IA",
    )

    assert result.status == "abrir_ventana"
    row = AgentUsage.get()
    assert row.user_id == user.id
    assert row.workstation == "PUESTO-IA"
    assert row.feature == "asistente"
    assert row.provider == "fake"
    assert row.model == "fake-model"
    assert row.prompt_version == PROMPT_VERSION
    assert row.tokens_in == 11
    assert row.tokens_out == 7
    assert row.tokens_total == 18
    assert row.duration_ms >= 0
    assert row.result == "ok"


def test_exito_sin_tokens_deja_null_no_cero(db):
    user = _make_user()
    provider = FakeProvider([_valid_response()])

    result = interpret_request(
        _request_text(), user_id=user.id, provider=provider
    )

    assert result.status == "abrir_ventana"
    row = AgentUsage.get()
    assert row.tokens_in is None
    assert row.tokens_out is None
    assert row.tokens_total is None


@pytest.mark.parametrize(
    "error, expected_result",
    [
        (AIProviderTimeoutError("SECRETO_TIMEOUT"), "timeout"),
        (AIProviderRejectedError("SECRETO_RECHAZO"), "rechazado"),
    ],
)
def test_error_del_proveedor_registra_codigo_y_consume_cupo(
    db, error, expected_result, caplog
):
    user = _make_user()
    now = datetime(2026, 12, 28, 15, 0, tzinfo=timezone.utc)
    day = argentina_day(now)
    provider = FakeProvider([error])
    with caplog.at_level(logging.INFO, logger="femag.ai"):
        result = interpret_request(
            _request_text(), user_id=user.id, provider=provider, now=now
        )

    assert result.status == "proveedor_no_disponible"
    assert "SECRETO" not in result.message
    assert "SECRETO" not in caplog.text
    assert provider.calls == 1
    assert _used(day, f"user:{user.id}") == 1
    assert _used(day, "global") == 1
    rows = list(AgentUsage.select())
    assert len(rows) == 1
    assert rows[0].result == expected_result
    assert rows[0].tokens_in is None
    assert rows[0].tokens_out is None
    assert rows[0].tokens_total is None
    assert rows[0].prompt_version == PROMPT_VERSION


def test_contrato_invalido_registra_respuesta_invalida_y_consume_cupo(db):
    user = _make_user()
    now = datetime(2026, 12, 28, 15, 0, tzinfo=timezone.utc)
    day = argentina_day(now)
    provider = FakeProvider(["no es json"])

    result = interpret_request(
        _request_text(), user_id=user.id, provider=provider, now=now
    )

    assert result.status == "respuesta_invalida"
    assert provider.calls == 1
    assert _used(day, f"user:{user.id}") == 1
    assert _used(day, "global") == 1
    rows = list(AgentUsage.select())
    assert len(rows) == 1
    assert rows[0].result == "respuesta_invalida"


def test_accion_no_permitida_tambien_es_respuesta_invalida(db):
    user = _make_user()
    raw = json.dumps(
        {
            "schema_version": 1,
            "tipo": "abrir_ventana",
            "accion": "no_existe",
            "datos": {},
            "campo": None,
        }
    )
    provider = FakeProvider([raw])

    result = interpret_request(
        _request_text(), user_id=user.id, provider=provider
    )

    assert result.status == "respuesta_invalida"
    row = AgentUsage.get()
    assert row.result == "respuesta_invalida"


def test_excepcion_inesperada_registra_error_y_se_propaga(db, caplog):
    user = _make_user()
    now = datetime(2026, 12, 28, 15, 0, tzinfo=timezone.utc)
    day = argentina_day(now)
    provider = FakeProvider([RuntimeError("SECRETO_INESPERADO")])

    with caplog.at_level(logging.INFO, logger="femag.ai"):
        with pytest.raises(RuntimeError):
            interpret_request(
                _request_text(), user_id=user.id, provider=provider, now=now
            )

    assert "SECRETO_INESPERADO" not in caplog.text
    assert _used(day, f"user:{user.id}") == 1
    rows = list(AgentUsage.select())
    assert len(rows) == 1
    assert rows[0].result == "error"


def test_sin_permiso_o_pedido_invalido_no_registran_ni_consumen(db):
    blocked = _make_user("solo_consulta", profile_name="Solo consulta")
    allowed = _make_user("permitido")
    provider = FakeProvider([_valid_response(), _valid_response()])

    sin_permiso = interpret_request(
        _request_text(), user_id=blocked.id, provider=provider
    )
    vacio = interpret_request("   ", user_id=allowed.id, provider=provider)
    largo = interpret_request(
        "a" * 2001, user_id=allowed.id, provider=provider
    )

    assert sin_permiso.status == "sin_permiso"
    assert vacio.status == "pedido_invalido"
    assert largo.status == "pedido_invalido"
    assert provider.calls == 0
    assert AgentUsage.select().count() == 0
    assert AgentUsageDaily.select().count() == 0


def test_proveedor_apagado_no_registra_ni_consume(db):
    user = _make_user()
    provider = FakeProvider([_valid_response()])
    provider.enabled = False

    for candidate in (DisabledProvider(), provider):
        result = interpret_request(
            _request_text(), user_id=user.id, provider=candidate
        )
        assert result.status == "proveedor_no_disponible"
        assert "manual" in result.message.lower()

    assert provider.calls == 0
    assert AgentUsage.select().count() == 0
    assert AgentUsageDaily.select().count() == 0


def test_error_al_reservar_no_llama_al_proveedor_y_avisa_solo_el_tipo(
    db, monkeypatch, caplog
):
    user = _make_user()
    provider = FakeProvider([_valid_response()])

    def boom(*args, **kwargs):
        raise RuntimeError("SECRETO_BASE_RESERVA")

    monkeypatch.setattr(ai_usage_service, "reserve", boom)
    with caplog.at_level(logging.WARNING, logger="femag.ai"):
        result = interpret_request(
            _request_text(), user_id=user.id, provider=provider
        )

    assert result.status == "proveedor_no_disponible"
    assert "manual" in result.message.lower()
    assert provider.calls == 0
    assert AgentUsage.select().count() == 0
    assert AgentUsageDaily.select().count() == 0
    assert "RuntimeError" in caplog.text
    assert "SECRETO_BASE_RESERVA" not in caplog.text
    assert all(record.exc_info is None for record in caplog.records)


def test_error_al_registrar_no_cambia_resultado_del_asistente(
    db, monkeypatch, caplog
):
    user = _make_user()
    now = datetime(2026, 12, 28, 15, 0, tzinfo=timezone.utc)
    day = argentina_day(now)
    provider = FakeProvider([_valid_response()])

    def boom(*args, **kwargs):
        raise OSError("SECRETO_AL_REGISTRAR")

    monkeypatch.setattr(AgentUsage, "create", boom)
    with caplog.at_level(logging.WARNING, logger="femag.ai"):
        result = interpret_request(
            _request_text(), user_id=user.id, provider=provider, now=now
        )

    assert result.status == "abrir_ventana"
    assert provider.calls == 1
    assert _used(day, f"user:{user.id}") == 1
    assert _used(day, "global") == 1
    assert "OSError" in caplog.text
    assert "SECRETO_AL_REGISTRAR" not in caplog.text
    assert all(record.exc_info is None for record in caplog.records)


def test_datos_marcados_no_aparecen_en_tablas_ni_en_logs(db, caplog):
    user = _make_user()
    marked = [
        "PEDIDO_MARCADO_1110",
        "RESPUESTA_MARCADA_1110",
        "CLIENTE_MARCADO_1110",
        "ARCHIVO_MARCADO_1110",
        "CLAVE_MARCADA_1110",
        "EXCEPCION_MARCADA_1110",
    ]
    raw = _valid_response(
        datos={
            "cliente": "CLIENTE_MARCADO_1110",
            "producto": "fécula",
            "cantidad": "28 toneladas",
            "fecha": None,
        }
    )
    provider = FakeProvider([raw, RuntimeError("EXCEPCION_MARCADA_1110")])
    with caplog.at_level(logging.DEBUG, logger="femag.ai"):
        interpret_request(
            "Prepará una carga para CLIENTE_MARCADO_1110 con PEDIDO_MARCADO_1110",
            user_id=user.id,
            provider=provider,
        )
        with pytest.raises(RuntimeError):
            interpret_request(
                "Pedido con PEDIDO_MARCADO_1110",
                user_id=user.id,
                provider=provider,
            )

    assert AgentUsage.select().count() == 2
    for row in AgentUsage.select().dicts():
        text = repr(row)
        for secret in marked:
            assert secret not in text
    for row in AgentUsageDaily.select().dicts():
        text = repr(row)
        for secret in marked:
            assert secret not in text
    for secret in marked:
        assert secret not in caplog.text
