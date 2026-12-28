"""Contrato estricto y permisos del asistente (#1108)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from app.models.audit import AuditLog
from app.models.load_orders import LoadOrder
from app.models.security import MenuItem, Permission, User, UserProfile
from app.services import assistant_intent_service
from app.services.ai_provider import (
    AIProviderDisabledError,
    AIProviderTimeoutError,
    DisabledProvider,
)
from app.services.assistant_intent_service import (
    CATALOG,
    PROMPT_VERSION,
    IntentContractError,
    interpret_request,
    parse_intent,
)
from app.services.permission_service import PermissionService

from ai_provider_fakes import FakeProvider


def _seed():
    PermissionService().seed_defaults()


def _make_user(
    username="operador_asistente",
    *,
    profile_name="Secretaría",
    active=True,
):
    _seed()
    profile = UserProfile.get(UserProfile.name == profile_name)
    return User.create(
        username=username,
        password_hash="x",
        profile=profile,
        active=active,
    )


def _intent_json(
    *,
    tipo="abrir_ventana",
    accion="preparar_orden_carga",
    datos=None,
    campo=None,
    schema_version=1,
):
    return json.dumps(
        {
            "schema_version": schema_version,
            "tipo": tipo,
            "accion": accion,
            "datos": {} if datos is None else datos,
            "campo": campo,
        },
        ensure_ascii=False,
    )


def _valid_response(datos=None, **overrides):
    return _intent_json(
        datos={
            "cliente": "González",
            "producto": "fécula",
            "cantidad": "28 toneladas",
            "fecha": None,
        }
        if datos is None
        else datos,
        **overrides,
    )


def test_catalogo_y_prompt_version():
    assert PROMPT_VERSION == 1
    assert list(CATALOG) == ["preparar_orden_carga"]
    action = CATALOG["preparar_orden_carga"]
    assert action.title == "Preparar orden de carga"
    assert action.fields == ("cliente", "producto", "cantidad", "fecha")
    assert action.permission_section == "Operaciones"
    assert action.permission_action == "crear"
    assert action.permission_title == "Órdenes de carga"


def test_pedido_happy_path_extrae_datos_y_fecha_faltante(db, caplog):
    import logging

    user = _make_user(username="usuario_que_no_se_envia")
    provider = FakeProvider([_valid_response()])
    caplog.set_level(logging.INFO, logger="femag.ai")
    orders_before = LoadOrder.select().count()
    audits_before = AuditLog.select().count()

    result = interpret_request(
        "Prepará una carga de 28 toneladas de fécula para González",
        user_id=user.id,
        provider=provider,
    )

    assert result.status == "abrir_ventana"
    assert result.action_key == "preparar_orden_carga"
    assert result.data == {
        "cliente": "González",
        "producto": "fécula",
        "cantidad": "28 toneladas",
    }
    assert result.missing == ("fecha",)
    assert result.discarded == ()
    assert result.field is None
    assert result.saved is False
    assert result.message == "Sugerencia, sin guardar. Preparar orden de carga."
    assert "González" not in repr(result)
    assert "28 toneladas" not in repr(result)
    assert provider.calls == 1
    assert LoadOrder.select().count() == orders_before
    assert AuditLog.select().count() == audits_before
    prompt = "\n".join(message["content"] for message in provider.requests[0].messages)
    assert "preparar_orden_carga" in prompt
    assert "usuario_que_no_se_envia" not in prompt
    assert "Secretaría" not in prompt
    assert "feature=asistente" in caplog.text


def test_fecha_inventada_se_descarta_y_fecha_dicha_se_conserva(db):
    user = _make_user()
    provider = FakeProvider(
        [
            _valid_response(
                datos={
                    "cliente": "González",
                    "producto": "fécula",
                    "cantidad": "28 toneladas",
                    "fecha": "30/12/2026",
                }
            )
        ]
    )
    invented = interpret_request(
        "Prepará una carga de 28 toneladas de fécula para González",
        user_id=user.id,
        provider=provider,
    )
    assert "fecha" not in invented.data
    assert "fecha" in invented.missing
    assert "fecha" in invented.discarded

    provider_date = FakeProvider(
        [
            _valid_response(
                datos={
                    "cliente": "González",
                    "producto": "fécula",
                    "cantidad": "28 toneladas",
                    "fecha": "30 de diciembre",
                }
            )
        ]
    )
    dated = interpret_request(
        "Prepará una carga de 28 toneladas de fécula para González para el 30 de diciembre",
        user_id=user.id,
        provider=provider_date,
    )
    assert dated.data["fecha"] == "30 de diciembre"
    assert dated.missing == ()
    assert dated.discarded == ()


@pytest.mark.parametrize(
    ("request_text", "field_name", "value"),
    [
        ("cargar 1,5 toneladas", "cantidad", "5 toneladas"),
        ("cargar 28.000 kg", "cantidad", "000 kg"),
        ("cargar 28.000 kg", "cantidad", "28"),
        ("para el 5/1/2027", "fecha", "5/1"),
        ("para pasado mañana", "fecha", "mañana"),
        ("el 13 de enero de 2027", "fecha", "13 de enero"),
    ],
)
def test_citas_recortadas_de_numeros_y_fechas_se_descartan(
    db, request_text, field_name, value
):
    user = _make_user()
    provider = FakeProvider([_valid_response(datos={field_name: value})])

    result = interpret_request(
        request_text,
        user_id=user.id,
        provider=provider,
    )

    assert field_name not in result.data
    assert field_name in result.discarded
    assert field_name in result.missing


@pytest.mark.parametrize(
    ("request_text", "field_name", "value"),
    [
        ("cargar 28 toneladas, para González", "cantidad", "28 toneladas"),
        ("para el 5/1.", "fecha", "5/1"),
        (
            "el 13 de enero de 2027, o sea 13 de enero",
            "fecha",
            "13 de enero",
        ),
        ("3 de setiembre", "fecha", "3 de setiembre"),
    ],
)
def test_citas_con_puntuacion_fechas_completas_y_setiembre_se_conservan(
    db, request_text, field_name, value
):
    user = _make_user()
    provider = FakeProvider([_valid_response(datos={field_name: value})])

    result = interpret_request(
        request_text,
        user_id=user.id,
        provider=provider,
    )

    assert result.data[field_name] == value
    assert field_name not in result.discarded


def test_cita_recortada_se_acepta_si_aparece_completa_en_otra_parte(db):
    user = _make_user()
    provider = FakeProvider(
        [
            _valid_response(
                datos={
                    "cantidad": "28 toneladas",
                    "fecha": "13 de enero",
                }
            )
        ]
    )

    result = interpret_request(
        "el 13 de enero de 2027 hay 128 toneladas, pero el 13 de enero son 28 toneladas",
        user_id=user.id,
        provider=provider,
    )

    assert result.data["fecha"] == "13 de enero"
    assert result.data["cantidad"] == "28 toneladas"


def test_cantidad_parcial_no_coincide_dentro_de_otro_numero(db):
    user = _make_user()
    provider = FakeProvider(
        [
            _valid_response(
                datos={
                    "cliente": "González",
                    "producto": "fécula",
                    "cantidad": "8 toneladas",
                    "fecha": None,
                }
            )
        ]
    )
    result = interpret_request(
        "Prepará una carga de 28 toneladas de fécula para González",
        user_id=user.id,
        provider=provider,
    )
    assert "cantidad" not in result.data
    assert "cantidad" in result.discarded
    assert "cantidad" in result.missing


def test_comparacion_sin_acentos_ni_mayusculas_y_espacios_colapsados(db):
    user = _make_user()
    provider = FakeProvider(
        [
            _valid_response(
                datos={
                    "cliente": "GONZALEZ",
                    "producto": "Fecula",
                    "cantidad": "28   toneladas",
                    "fecha": "2026-12-30",
                }
            )
        ]
    )
    result = interpret_request(
        "Para el 2026-12-30 prepará una carga de 28 toneladas de fécula para González",
        user_id=user.id,
        provider=provider,
    )
    assert result.data == {
        "cliente": "GONZALEZ",
        "producto": "Fecula",
        "cantidad": "28   toneladas",
        "fecha": "2026-12-30",
    }
    assert result.missing == ()


@pytest.mark.parametrize("case", ["sin_permiso", "inactivo", "inexistente"])
def test_sin_permiso_inactivo_o_inexistente_no_llama_al_proveedor(db, case):
    if case == "sin_permiso":
        user = _make_user(profile_name="Solo consulta")
        user_id = user.id
    elif case == "inactivo":
        user = _make_user(active=False)
        user_id = user.id
    else:
        user_id = 999999
    provider = FakeProvider([_valid_response()])

    result = interpret_request(
        "Prepará una carga de 28 toneladas de fécula para González",
        user_id=user_id,
        provider=provider,
    )

    assert result.status == "sin_permiso"
    assert result.action_key is None
    assert result.data == {}
    assert result.saved is False
    assert provider.calls == 0


def _mutate_revoke_permission(user_id):
    user = User.get_by_id(user_id)
    permission = (
        Permission.select()
        .join(MenuItem)
        .where(
            Permission.profile == user.profile,
            MenuItem.section == "Operaciones",
            MenuItem.title == "Órdenes de carga",
            Permission.action == "crear",
        )
        .get()
    )
    permission.allowed = False
    permission.save()


def _mutate_profile(user_id):
    user = User.get_by_id(user_id)
    user.profile = UserProfile.get(UserProfile.name == "Solo consulta")
    user.save()


def _mutate_deactivate(user_id):
    user = User.get_by_id(user_id)
    user.active = False
    user.save()


@pytest.mark.parametrize("mode", ["permiso", "perfil", "inactivo"])
def test_cambio_de_permisos_durante_la_llamada_da_sin_permiso(db, mode):
    user = _make_user()
    mutation = {
        "permiso": _mutate_revoke_permission,
        "perfil": _mutate_profile,
        "inactivo": _mutate_deactivate,
    }[mode]

    def during_call(request):
        mutation(user.id)
        return None

    provider = FakeProvider([during_call])
    result = interpret_request(
        "Prepará una carga de 28 toneladas de fécula para González",
        user_id=user.id,
        provider=provider,
    )

    assert provider.calls == 1
    assert result.status == "sin_permiso"
    assert result.action_key is None
    assert result.data == {}
    assert result.saved is False


@pytest.mark.parametrize(
    "raw",
    [
        _intent_json(accion="accion_desconocida"),
        json.dumps(
            {
                "schema_version": 1,
                "tipo": "abrir_ventana",
                "accion": "preparar_orden_carga",
                "datos": {},
                "campo": None,
                "extra": True,
            }
        ),
        json.dumps(
            {
                "schema_version": 1,
                "tipo": "abrir_ventana",
                "accion": "preparar_orden_carga",
                "datos": {},
            }
        ),
        '{"schema_version": 1, "schema_version": 1, "tipo": "abrir_ventana", '
        '"accion": "preparar_orden_carga", "datos": {}, "campo": null}',
        '{"schema_version": 1, "tipo": "abrir_ventana", '
        '"accion": "preparar_orden_carga", "datos": {"cliente": "González", '
        '"cliente": "González"}, "campo": null}',
        "```json\n" + _valid_response() + "\n```",
        "Aquí está el JSON: " + _valid_response(),
        _intent_json(schema_version=2),
        _intent_json(schema_version="1"),
        _intent_json(schema_version=True),
        _intent_json(schema_version=1.0),
        _intent_json(datos={"campo_extra": "González"}),
        _intent_json(datos={"cliente": 123}),
        '{"schema_version": NaN, "tipo": "no_soportado", "accion": null, '
        '"datos": {}, "campo": null}',
        '{"schema_version": 1, "tipo": "no_soportado", "accion": null, '
        '"datos": {"x": Infinity}, "campo": null}',
    ],
)
def test_contrato_invalido_es_respuesta_invalida(db, raw):
    user = _make_user()
    with pytest.raises(IntentContractError) as excinfo:
        parse_intent(raw)
    assert "González" not in str(excinfo.value)
    assert "accion_desconocida" not in str(excinfo.value)

    provider = FakeProvider([raw])
    result = interpret_request(
        "Prepará una carga de 28 toneladas de fécula para González",
        user_id=user.id,
        provider=provider,
    )
    assert result.status == "respuesta_invalida"
    assert result.action_key is None
    assert result.data == {}
    assert result.saved is False


def test_json_muy_anidado_es_contrato_invalido(db):
    raw = "[" * 200000
    with pytest.raises(IntentContractError):
        parse_intent(raw)

    user = _make_user()
    provider = FakeProvider([raw])
    result = interpret_request(
        "Prepará una carga de 28 toneladas de fécula para González",
        user_id=user.id,
        provider=provider,
    )
    assert result.status == "respuesta_invalida"
    assert result.action_key is None
    assert result.data == {}
    assert result.saved is False


def test_parse_intent_valido_y_permitido():
    intent = parse_intent(_valid_response(), {"preparar_orden_carga"})
    assert intent.schema_version == 1
    assert intent.tipo == "abrir_ventana"
    assert intent.accion == "preparar_orden_carga"
    assert intent.campo is None
    with pytest.raises(IntentContractError):
        parse_intent(_valid_response(), set())


def test_aclaracion_arma_la_pregunta_en_el_programa(db):
    user = _make_user()
    provider = FakeProvider(
        [
            _intent_json(
                tipo="aclaracion",
                datos={"cliente": "González"},
                campo="fecha",
            )
        ]
    )
    result = interpret_request(
        "Prepará una carga para González",
        user_id=user.id,
        provider=provider,
    )
    assert result.status == "aclaracion"
    assert result.action_key == "preparar_orden_carga"
    assert result.field == "fecha"
    assert result.data == {"cliente": "González"}
    assert "fecha" in result.missing
    assert "Sugerencia, sin guardar" in result.message
    assert "fecha" in result.message
    assert result.saved is False


def test_no_soportado_no_devuelve_accion_ni_datos(db):
    user = _make_user()
    provider = FakeProvider(
        [_intent_json(tipo="no_soportado", accion=None, datos={}, campo=None)]
    )
    result = interpret_request(
        "Poné música",
        user_id=user.id,
        provider=provider,
    )
    assert result.status == "no_soportado"
    assert result.action_key is None
    assert result.data == {}
    assert result.field is None
    assert result.saved is False


def test_proveedor_apagado_y_timeout_no_exponen_detalle(db):
    user = _make_user()
    request_text = "Prepará una carga de 28 toneladas de fécula para González"
    disabled = interpret_request(
        request_text, user_id=user.id, provider=DisabledProvider()
    )
    assert disabled.status == "proveedor_no_disponible"
    assert "FEMAG sigue funcionando de forma manual" in disabled.message
    assert disabled.data == {}
    assert disabled.action_key is None

    provider_disabled = FakeProvider([AIProviderDisabledError("SECRETO_DETALLE")])
    result = interpret_request(request_text, user_id=user.id, provider=provider_disabled)
    assert result.status == "proveedor_no_disponible"
    assert "SECRETO_DETALLE" not in result.message
    assert "FEMAG sigue funcionando de forma manual" in result.message

    provider_timeout = FakeProvider([AIProviderTimeoutError("SECRETO_DETALLE")])
    timeout = interpret_request(request_text, user_id=user.id, provider=provider_timeout)
    assert timeout.status == "proveedor_no_disponible"
    assert "SECRETO_DETALLE" not in timeout.message
    assert timeout.saved is False


def test_pedido_vacio_o_demasiado_largo_es_invalido(db):
    user = _make_user()
    provider = FakeProvider([_valid_response(), _valid_response()])
    empty = interpret_request("   ", user_id=user.id, provider=provider)
    too_long = interpret_request("a" * 2001, user_id=user.id, provider=provider)
    assert empty.status == "pedido_invalido"
    assert too_long.status == "pedido_invalido"
    assert provider.calls == 0
    assert empty.data == {}
    assert too_long.action_key is None


def test_importar_desktop_app_no_carga_el_asistente():
    root = Path(__file__).resolve().parents[1]
    code = (
        "import sys\n"
        "import app.ui.desktop_app\n"
        "assert 'app.services.assistant_intent_service' not in sys.modules, "
        "'desktop_app cargo assistant_intent_service'\n"
    )
    env = dict(os.environ)
    env["QT_QPA_PLATFORM"] = "offscreen"
    completed = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(root),
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert completed.returncode == 0, completed.stderr
