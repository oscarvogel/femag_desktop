"""Cola confirmada por operador. La auditoría reserva cada intento antes de llamar al gateway."""
from dataclasses import asdict, dataclass
from hashlib import sha256
import json
from pathlib import Path
from uuid import uuid4

from app.models.system import AppParameter
from app.models.whatsapp import WhatsAppEnvio
from app.services.price_list_campaign_service import PriceListCampaignConfig, PriceListCampaignService
from app.services.price_list_send_service import TIPO_DOCUMENTO, clave_campana, external_ref


def huella(config):
    return sha256(Path(config.pdf_path).read_bytes()).hexdigest()


def intentos_previos(config, usuario, instancia):
    """También reconoce campañas de versiones sin cola persistente."""
    filas = WhatsAppEnvio.select(WhatsAppEnvio.external_ref).where(
        (WhatsAppEnvio.tipo_documento == TIPO_DOCUMENTO)
        & (WhatsAppEnvio.usuario == usuario)
        & (WhatsAppEnvio.instance_id == instancia)
        & (WhatsAppEnvio.nombre_archivo == Path(config.pdf_path).name)
        & WhatsAppEnvio.documento_id.startswith(f"lista{config.lista}-")
    )
    return {int(f.external_ref.rsplit(":", 1)[-1]) for f in filas}


@dataclass(frozen=True)
class ColaLista:
    clave: str
    instancia: str
    config: PriceListCampaignConfig
    pdf_sha: str
    intervalo: int
    seleccion: list

    @staticmethod
    def parametro(usuario_id):
        return f"price_list.active.{usuario_id}"

    @classmethod
    def guardar(cls, usuario_id, instancia, config, intervalo, destinatarios):
        clave = clave_campana(config.lista, config.pdf_path)[:86] + "-" + uuid4().hex
        cola = cls(clave, instancia, config, huella(config), intervalo,
                   [[d.client_id, d.telefono_normalizado] for d in destinatarios])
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
        usados = {f.external_ref for f in WhatsAppEnvio.select(WhatsAppEnvio.external_ref)
                  .where(WhatsAppEnvio.documento_id == self.clave)}
        return [(i, tel) for i, tel in self.seleccion if external_ref(self.clave, i) not in usados]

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
            if not d or not d.enviable or d.telefono_normalizado != tel:
                raise ValueError("Cambió la lista o un teléfono pendiente. Revisá los destinatarios.")
            pendientes.append(d)
        return pendientes
