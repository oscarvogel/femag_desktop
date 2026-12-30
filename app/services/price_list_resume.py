"""Cola confirmada por operador. La auditoría reserva cada intento antes de llamar al gateway."""
from dataclasses import asdict, dataclass, field, replace
from datetime import date
from hashlib import sha256
import json
from pathlib import Path
from uuid import uuid4

from app.models.security import User
from app.models.system import AppParameter
from app.services.permission_service import PermissionService
from app.models.whatsapp import WhatsAppEnvio
from app.services.price_list_campaign_service import PriceListCampaignConfig, PriceListCampaignService
from app.services.price_list_send_service import (
    HorarioDiurno, TIPO_DOCUMENTO, agrupar_por_numero, clave_campana, external_ref,
)


def huella(config):
    return sha256(Path(config.pdf_path).read_bytes()).hexdigest()


def sin_intentos_previos(config, usuario, instancia, destinatarios):
    """También reconoce campañas de versiones sin cola persistente."""
    filas = WhatsAppEnvio.select(WhatsAppEnvio.external_ref, WhatsAppEnvio.destinatario).where(
        (WhatsAppEnvio.tipo_documento == TIPO_DOCUMENTO)
        & (WhatsAppEnvio.usuario == usuario)
        & (WhatsAppEnvio.instance_id == instancia)
        & (WhatsAppEnvio.nombre_archivo == Path(config.pdf_path).name)
        & WhatsAppEnvio.documento_id.startswith(f"lista{config.lista}-")
    )
    clientes = set()
    numeros = set()
    for fila in filas:
        clientes.add(int(fila.external_ref.rsplit(":", 1)[-1]))
        numeros.add(fila.destinatario)
    return [d for d in destinatarios
            if d.client_id not in clientes and d.telefono_normalizado not in numeros]


@dataclass(frozen=True)
class ColaLista:
    clave: str
    instancia: str
    config: PriceListCampaignConfig
    pdf_sha: str
    intervalo: int
    seleccion: list
    compartidos: list = field(default_factory=list)
    dia_inicial: str = ""

    @property
    def horario(self):
        return HorarioDiurno(date.fromisoformat(self.dia_inicial)) if self.dia_inicial else None

    @staticmethod
    def parametro(usuario_id):
        return f"price_list.active.{usuario_id}"

    @classmethod
    def guardar(cls, usuario_id, instancia, config, intervalo, destinatarios, *, horario=None):
        clave = clave_campana(config.lista, config.pdf_path)[:86] + "-" + uuid4().hex
        destinatarios = agrupar_por_numero(destinatarios)
        cola = cls(clave, instancia, config, huella(config), intervalo,
                   [[d.client_id, d.telefono_normalizado] for d in destinatarios],
                   [d.client_id for d in destinatarios if d.compartido],
                   horario.dia.isoformat() if horario else "")
        valor = json.dumps(asdict(cola), ensure_ascii=False, separators=(",", ":"))
        if len(valor.encode()) > 65535:
            raise ValueError("La selección es demasiado grande. Dividila en lotes.")
        # La clave única impide pisar una campaña abierta desde otro puesto.
        AppParameter.create(key=cls.parametro(usuario_id), value=valor)
        return cola

    @classmethod
    def cargar(cls, usuario_id):
        valor = PriceListCampaignService._get(cls.parametro(usuario_id))
        if not valor:
            return None
        datos = json.loads(valor)
        datos["config"] = PriceListCampaignConfig(**datos["config"])
        # El primer RC guardaba todas las fichas, incluidas las de número compartido.
        if "compartidos" not in datos:
            from collections import Counter
            frecuencias = Counter(tel for _, tel in datos["seleccion"])
            datos["compartidos"] = [i for i, tel in datos["seleccion"] if frecuencias[tel] > 1]
        return cls(**datos)

    def cerrar(self, usuario_id):
        key = self.parametro(usuario_id)
        valor = PriceListCampaignService._get(key)
        if valor and json.loads(valor)["clave"] == self.clave:
            AppParameter.delete().where(
                (AppParameter.key == key) & (AppParameter.value == valor)
            ).execute()

    def restantes(self):
        # Incluso preparing o processing pueden haber salido. Nunca repetir por incertidumbre.
        filas = WhatsAppEnvio.select(WhatsAppEnvio.external_ref, WhatsAppEnvio.destinatario).where(
            WhatsAppEnvio.documento_id == self.clave
        )
        referencias = set()
        numeros = set()
        for fila in filas:
            referencias.add(fila.external_ref)
            numeros.add(fila.destinatario)
        pendientes = []
        for i, tel in self.seleccion:
            if tel not in numeros and external_ref(self.clave, i) not in referencias:
                pendientes.append((i, tel))
            numeros.add(tel)
        return pendientes

    def recuperar(self, instancia):
        if not instancia or instancia != self.instancia:
            raise ValueError("La línea de WhatsApp cambió. Volvé a la línea original.")
        PriceListCampaignService.validar_pdf(self.config.pdf_path)
        if huella(self.config) != self.pdf_sha:
            raise ValueError("El PDF cambió. Restaurá el archivo original.")
        audiencia = PriceListCampaignService.calcular_audiencia(self.config.lista)
        actuales = {d.client_id: d for d in audiencia.destinatarios}
        pendientes = []
        for i, tel in self.restantes():
            d = actuales.get(i)
            if (not d or not d.enviable or d.telefono_normalizado != tel
                    or (self.dia_inicial and not d.es_celular)):
                raise ValueError("Cambió la lista o un teléfono pendiente. Revisá los destinatarios.")
            pendientes.append(replace(d, compartido=i in self.compartidos))
        return pendientes

    def validar_reanudacion(self, operador, envios):
        if self != self.cargar(operador):
            raise ValueError("La cola ya no está activa en este puesto.")
        actual = User.get_or_none(User.id == operador)
        if not actual or not actual.active or not PermissionService().has_permission(
            actual, "Maestros", "ver", "Envío de lista de precios"
        ):
            raise PermissionError("El usuario ya no tiene acceso al envío de listas.")
        instancia = envios.resolve_instance_for_user(actual)
        self.recuperar(instancia)
