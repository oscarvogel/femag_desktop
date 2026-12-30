"""Política central del envío de listas. El consumo se cuenta por instancia."""
from app.models.security import User
from app.models.system import AppParameter
from app.services.audit_service import AuditService
from app.services.permission_service import PermissionService

CLAVE = "price_list.whatsapp.daily_limit"
TOPE_DIARIO = 100
MAXIMO = 2_147_483_647


def limite_diario():
    fila = AppParameter.get_or_none(AppParameter.key == CLAVE)
    if fila is None:
        return TOPE_DIARIO
    try:
        valor = int(fila.value)
    except (ValueError, TypeError):
        return TOPE_DIARIO
    return valor if 1 <= valor <= MAXIMO else TOPE_DIARIO


def puede_configurar_limite(usuario):
    permisos = PermissionService()
    return permisos.is_administrator(usuario) and permisos.has_permission(
        usuario, "Sistema", "configurar", "Parámetros"
    )


def guardar_limite(usuario, valor: int, *, esperado: int):
    if type(valor) is not int or not 1 <= valor <= MAXIMO:
        raise ValueError("Indicá un límite diario entero mayor que cero dentro del rango admitido.")
    with AppParameter._meta.database.atomic():
        actual = User.get_or_none(User.id == getattr(usuario, "id", None))
        if not puede_configurar_limite(actual):
            raise PermissionError("Solo un administrador autorizado puede cambiar el límite.")
        fila, _ = AppParameter.get_or_create(key=CLAVE, defaults={"value": str(TOPE_DIARIO)})
        anterior = limite_diario()
        if anterior != esperado:
            raise ValueError("Otro puesto cambió el límite. Actualizá la pantalla.")
        if anterior == valor:
            return anterior
        cambio = AppParameter.update(value=str(valor)).where(
            (AppParameter.id == fila.id) & (AppParameter.value == fila.value)
        ).execute()
        if not cambio:
            raise ValueError("Otro puesto cambió el límite. Actualizá la pantalla.")
        AuditService().record(
            user=actual.username, module="WhatsApp", action="configurar",
            record_ref=CLAVE, old_value={"limite": anterior}, new_value={"limite": valor},
            observation="Límite diario de listas de precios por línea.",
        )
        return valor
