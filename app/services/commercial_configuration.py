"""Configuración única por base FEMAG. Las claves nunca vuelven al formulario."""
import json
import re
from dataclasses import replace
from urllib.parse import urlsplit

from app.models.system import AppParameter
from app.services.audit_service import AuditService
from app.services.commercial_agent_context import CommercialAgentSettings, SEND_MODES
from app.services.permission_service import PermissionService
from app.services.whatsapp_configuration_service import WhatsAppCentralConfigurationService as Secrets

KEY = "commercial_agent.settings.v1"
PROVIDERS = {
    "disabled": ("", ""),
    "opencode": ("https://opencode.ai/inference/openai/v1", "deepseek-v4.1-flash"),
    "minimax": ("https://api.minimax.io/v1", "MiniMax-M3.1-Flash"),
}
SECRET_FIELDS = {"ai_api_key": "ai_provider", "gateway_api_key": "gateway_base_url",
                 "transcribe_api_key": "transcribe_provider"}


def load_values():
    # init-schema standalone crea sólo las tablas propias del agente.
    if not AppParameter.table_exists():
        return {}
    row = AppParameter.get_or_none(AppParameter.key == KEY)
    return json.loads(row.value) if row and row.value else {}


def _settings(values, *, metadata=False):
    provider = values.get("ai_provider", "disabled")
    url, default_model = PROVIDERS[provider]
    mapping = dict(values)
    mapping.update(ai_provider=provider,
                   ai_base_url=url,
                   ai_model=values.get("ai_model") or default_model)
    for field in SECRET_FIELDS:
        encrypted = values.get(field)
        if encrypted:
            mapping[field] = "configurada" if metadata else Secrets._decrypt(encrypted)
    settings = CommercialAgentSettings.from_mapping(mapping)
    return replace(settings, monthly_enabled=values.get("monthly_enabled") is True,
                   approval_required=values.get("approval_required") is not False,
                   ai_model=values.get("ai_model") or default_model, ai_base_url=url)


def load_trial_settings():
    """Go se elige sólo para ensayos interactivos. Sin cambio automático de facturación."""
    values = load_values()
    settings = _settings(values)
    if settings.ai_provider == "opencode" and values.get("opencode_go_trial") is True:
        return replace(settings, ai_base_url="https://opencode.ai/inference/go/openai/v1")
    return settings


def load_agent_settings():
    return _settings(load_values())


def load_metadata():
    """El escritorio muestra estado sin necesitar la contraseña MySQL del servicio."""
    return _settings(load_values(), metadata=True)


def public_values():
    return {k: v for k, v in load_values().items() if k not in SECRET_FIELDS}


def save_configuration(changes, *, user, administrator, original):
    if not (user and user.active and administrator and administrator.active
            and administrator.profile.name.lower() == "administrador"
            and PermissionService().has_permission(user, "Inicio", "modificar", "Pendientes")):
        raise PermissionError("Se requiere permiso de modificación y autorización administrativa.")
    allowed = {"opencode_go_trial", "send_mode", "monthly_enabled", "approval_required", "kill_switch",
               "schedule_start", "schedule_end", "max_outbound_per_day",
               "max_outbound_per_conversation_per_day", "instance_id", "gateway_base_url",
               "ai_provider", "ai_model", "transcribe_provider", "transcribe_model",
               *SECRET_FIELDS}
    if set(changes) - allowed:
        raise ValueError("Parámetro no permitido.")
    database = AppParameter._meta.database
    with database.atomic():
        row, _ = AppParameter.get_or_create(key=KEY)
        old = json.loads(row.value or "{}")
        if {k: v for k, v in old.items() if k not in SECRET_FIELDS} != original:
            raise ValueError("La configuración cambió. Volvé a abrirla.")
        values = dict(old)
        values.update(changes)
        for field, target in SECRET_FIELDS.items():
            secret = changes.get(field, "").strip()
            if secret:
                values[field] = Secrets._encrypt(secret)
            elif values.get(target) != old.get(target):
                values.pop(field, None)
            elif field in old:
                values[field] = old[field]
            else:
                values.pop(field, None)
        if values.get("send_mode", "off") not in SEND_MODES:
            raise ValueError("Modo de envío inválido.")
        if values.get("ai_provider", "disabled") not in PROVIDERS:
            raise ValueError("Proveedor inválido.")
        if values.get("transcribe_provider", "disabled") not in ("disabled", "minimax", "openai_compatible"):
            raise ValueError("Transcripción inválida.")
        for name in ("schedule_start", "schedule_end"):
            if name in values and not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", values[name]):
                raise ValueError("Usá horas de 00:00 a 23:59.")
        settings = _settings(values)
        gateway = urlsplit(settings.gateway_base_url)
        if settings.gateway_base_url and (gateway.scheme != "https" or not gateway.hostname
                                          or gateway.username or gateway.query or gateway.fragment):
            raise ValueError("Ingresá la URL HTTPS del gateway sin credenciales.")
        if values.get("send_mode") == "pilot" and not (
            settings.gateway_base_url and settings.instance_id and settings.gateway_api_key
        ):
            raise ValueError("El modo pilot requiere instancia, gateway y clave.")
        if settings.ai_provider != "disabled" and not settings.ai_enabled:
            raise ValueError("Cargá la clave del proveedor de IA.")
        if settings.transcribe_provider != "disabled" and not settings.transcribe_enabled:
            raise ValueError("Cargá la clave de transcripción.")
        condition = AppParameter.value.is_null() if row.value is None else AppParameter.value == row.value
        if values == old:
            return
        if not AppParameter.update(value=json.dumps(values, sort_keys=True)).where(
            (AppParameter.id == row.id) & condition
        ).execute():
            raise ValueError("La configuración cambió. Volvé a abrirla.")
        AuditService().record(
            user=user.username, module="Agente comercial", action="configurar agente",
            record_ref=KEY, old_value=original, new_value=public_values(),
            observation=f"Autorizó {administrator.username}. Claves renovadas: "
                        + ", ".join(sorted(k for k in SECRET_FIELDS if changes.get(k))),
        )
