"""Guarda y audita el numero de WhatsApp de clientes y vendedores (#923).

El campo ``whatsapp_phone`` tiene un solo proposito: el numero al que se le
puede mandar WhatsApp. Por eso la validacion es **estricta**: solo entra un
celular sin ambiguedad. Un local de 10 u 11 digitos puede ser una linea fija
o un celular escrito sin el "15", y no se guarda porque el dia que sea fijo
el presupuesto se va a una linea fija.

El ``phone`` del contacto no se toca: ese campo sigue siendo el telefono
general y puede guardar un segundo numero.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.models.masters import Client, Salesperson
from app.services.audit_service import AuditService
from app.services.whatsapp_contact_resolver import (
    forma_internacional,
    prefill_contacto,
    resolver_contacto,
)
from app.services.whatsapp_envio_service import normalize_phone
from app.services.whatsapp_phone_classifier import (
    ESTADO_CELULAR,
    ESTADO_INVALIDO,
    ESTADO_POSIBLE,
    ESTADO_VACIO,
    clasificar_telefono,
)

#: Los estados del telefono, en el orden en que se los muestra al operador.
ESTADOS_DE_TELEFONO = (ESTADO_CELULAR, ESTADO_POSIBLE, ESTADO_INVALIDO, ESTADO_VACIO)

#: Que hacer segun el estado del numero. El consejo tiene que corresponder al
#: motivo: cargar el "15" no arregla un campo con dos telefonos, y un
#: internacional sin el 9 no se arregla volviendo a cargarlo como estaba.
CONSEJO_POR_ESTADO = {
    ESTADO_POSIBLE: "Cargue el celular con el 15 o en formato internacional con el 9.",
    ESTADO_INVALIDO: "Revise el numero y cargue un solo numero.",
}

#: Filtros posibles del contacto que falta (#1059).
FALTA_WHATSAPP = "whatsapp"
FALTA_TELEFONO = "telefono"
FALTA_TELEFONO_O_WHATSAPP = "telefono_o_whatsapp"
FALTA_AMBOS = "ambos"
FALTAS_VALIDAS = (
    FALTA_WHATSAPP,
    FALTA_TELEFONO,
    FALTA_TELEFONO_O_WHATSAPP,
    FALTA_AMBOS,
)


def flag_dedicado(override: bool | None = None) -> bool:
    """Si el destino sale del numero dedicado o del telefono general (#923).

    El flag se lee en el momento de la llamada (``FEMAG_WHATSAPP_DEDICADO``):
    el administrador lo cambia en el ``.env`` del puesto y no hace falta
    tocar el codigo. Por default esta **apagado**: el comportamiento es
    exactamente el de antes de este issue.
    """
    if override is not None:
        return bool(override)
    from app.config.settings import load_settings

    try:
        return bool(load_settings().whatsapp_contact_dedicado)
    except Exception:  # noqa: BLE001 - si no se puede leer la config, sigue el comportamiento de hoy
        return False


def prefill_cliente(client, *, preferir_dedicado: bool | None = None) -> str:
    """El numero que se precarga en el dialogo de envio de este cliente.

    El prefill decide **que se muestra**, no si el envio se puede hacer: la
    validacion sigue en el dialogo, al confirmar. Con el flag apagado es el
    telefono de siempre, tal cual esta escrito.
    """
    return prefill_contacto(
        whatsapp_phone=getattr(client, "whatsapp_phone", None),
        phone=getattr(client, "phone", None),
        preferir_dedicado=flag_dedicado(preferir_dedicado),
    )


def prefill_vendedor(salesperson, *, preferir_dedicado: bool | None = None) -> str:
    """El numero que se precarga en el dialogo de envio de este vendedor."""
    return prefill_contacto(
        whatsapp_phone=getattr(salesperson, "whatsapp_phone", None),
        phone=getattr(salesperson, "phone", None),
        preferir_dedicado=flag_dedicado(preferir_dedicado),
    )


@dataclass(frozen=True)
class ClientePendiente:
    """Un cliente al que todavia no se le puede mandar nada por WhatsApp."""

    client_id: int
    nombre: str
    vendedor: str
    telefono: str
    whatsapp_phone: str
    estado_telefono: str
    ultima_orden: str
    saldo: float = 0.0
    ultimo_movimiento: str = ""
    con_movimiento: bool = False
    lista_precios: int = 1


@dataclass(frozen=True)
class BackfillInforme:
    """Que copio el backfill y que dejo sin destino (#923).

    ``omitidos`` es una lista de ``(tipo, nombre, motivo)``. El motivo lleva
    el estado del telefono adelante ("posible: ..."), asi el resumen puede
    agrupar por estado sin volver a clasificar.

    ``omitidos_por_estado`` cuenta los omitidos por tipo de contacto y por
    estado del telefono: ``{"cliente": {"posible": 3, ...}, ...}``.
    """

    copiados_clientes: int = 0
    copiados_vendedores: int = 0
    copiados_clientes_inactivos: int = 0
    omitidos: list = field(default_factory=list)
    omitidos_por_estado: dict = field(default_factory=dict)


class WhatsAppContactService:
    def __init__(self, current_user: str, audit_service: AuditService | None = None):
        self.current_user = current_user
        self.audit_service = audit_service or AuditService()

    def destino_cliente(self, client: Client, *, preferir_dedicado: bool | None = None) -> str:
        """El numero al que se le puede mandar WhatsApp a este cliente.

        Devuelve el numero en **forma internacional con el "+"**
        ("+5491153088679"). Es la unica forma que aceptan los consumidores
        reales del destino: ``normalize_phone`` (la que usan ``create_attempt``
        y ``create_text_attempt``), ``build_whatsapp_url`` y
        ``WhatsAppSendDialog``.

        Ojo con la trampa: la forma **sin** el "+" ("5491153088679") es la que
        queda **guardada** en ``whatsapp_envios.destinatario``, porque el envio
        normaliza por dentro. Son dos formas del mismo numero, no dos numeros
        distintos: lo que se devuelve es la forma enviable, lo que se guarda es
        la forma canonica.

        Con el flag apagado es **exactamente** el numero que usa el envio de
        hoy: el telefono general. Lo que cambia es solo la forma en que se
        devuelve (con el "+"), no el numero al que se manda. Con el flag
        encendido manda el numero dedicado, si hay uno.

        Si no hay un numero que se pueda mandar, levanta ``ValueError`` con el
        mismo mensaje que ve hoy el operador.
        """
        return self._destino(
            whatsapp_phone=getattr(client, "whatsapp_phone", None),
            phone=getattr(client, "phone", None),
            preferir_dedicado=preferir_dedicado,
        )

    def destino_vendedor(
        self, salesperson: Salesperson, *, preferir_dedicado: bool | None = None
    ) -> str:
        """El numero al que se le puede mandar WhatsApp a este vendedor.

        Mismo contrato que ``destino_cliente``: se devuelve en forma
        internacional con el "+", que es la que aceptan el envio y el dialogo.
        """
        return self._destino(
            whatsapp_phone=getattr(salesperson, "whatsapp_phone", None),
            phone=getattr(salesperson, "phone", None),
            preferir_dedicado=preferir_dedicado,
        )

    @staticmethod
    def _destino(
        *, whatsapp_phone, phone, preferir_dedicado: bool | None
    ) -> str:
        """El destino validado: el numero en forma internacional con el "+".

        El numero del resolver es el canonico sin el "+" ("5491153088679").
        Se devuelve con el "+" porque es la forma que aceptan
        ``normalize_phone``, ``build_whatsapp_url`` y el dialogo de envio: la
        forma sin el "+" no la acepta ninguno de los dos y el error parece un
        numero malo sobre un numero que el propio sistema dio por valido.

        Lo que queda **guardado** en ``whatsapp_envios.destinatario`` sigue
        siendo la forma sin el "+", porque el envio normaliza por dentro.
        """
        contacto = resolver_contacto(
            whatsapp_phone=whatsapp_phone,
            phone=phone,
            preferir_dedicado=flag_dedicado(preferir_dedicado),
        )
        if not contacto.enviable:
            raise ValueError(contacto.mensaje)
        numero = forma_internacional(contacto.numero)
        # Se sigue validando antes de devolver (formato internacional y chequeo
        # de 8 a 20 digitos).
        normalize_phone(numero)
        return numero

    @staticmethod
    def normalizar(numero: str) -> str:
        """Devuelve el numero en formato internacional, o explica por que no sirve.

        Un numero vacio no es un error: es "borrar el WhatsApp". Un ``None`` si
        lo es: es un error de quien lo llama, y borraria un numero que estaba
        cargado.
        """
        if numero is None:
            raise ValueError(
                "No se puede guardar un WhatsApp vacio: se paso None. "
                "Pase un numero o una cadena vacia para borrarlo."
            )
        texto = str(numero).strip()
        if not texto:
            return ""
        clasificacion = clasificar_telefono(texto)
        if clasificacion.estado != ESTADO_CELULAR:
            mensaje = f"Ese numero no se puede usar para WhatsApp: {clasificacion.motivo}."
            consejo = CONSEJO_POR_ESTADO.get(clasificacion.estado, "")
            if consejo:
                mensaje = f"{mensaje} {consejo}"
            raise ValueError(mensaje)
        return clasificacion.normalizado

    def set_client_whatsapp_phone(self, client: Client, numero: str) -> Client:
        normalizado = self.normalizar(numero)
        # La comparacion es contra el valor guardado **sin limpiar**: si en la
        # base quedo un numero con espacios, hay que corregirlo y auditarlo.
        anterior = client.whatsapp_phone or ""
        if anterior == normalizado:
            return client
        client.whatsapp_phone = normalizado or None
        client.save(only=[Client.whatsapp_phone, Client.updated_at])
        self.audit_service.record(
            user=self.current_user,
            module="Clientes",
            action="actualizar WhatsApp",
            record_ref=f"Client:{client.id}",
            old_value={"whatsapp_phone": anterior or None},
            new_value={"whatsapp_phone": normalizado or None},
        )
        return client

    def set_salesperson_whatsapp_phone(
        self, salesperson: Salesperson, numero: str
    ) -> Salesperson:
        normalizado = self.normalizar(numero)
        anterior = salesperson.whatsapp_phone or ""
        if anterior == normalizado:
            return salesperson
        salesperson.whatsapp_phone = normalizado or None
        salesperson.save(only=[Salesperson.whatsapp_phone, Salesperson.updated_at])
        self.audit_service.record(
            user=self.current_user,
            module="Vendedores",
            action="actualizar WhatsApp",
            record_ref=f"Salesperson:{salesperson.id}",
            old_value={"whatsapp_phone": anterior or None},
            new_value={"whatsapp_phone": normalizado or None},
        )
        return salesperson

    def listar_clientes_pendientes(
        self,
        *,
        solo_con_orden: bool | None = None,
        solo_con_movimiento: bool = True,
        solo_con_saldo: bool = False,
        falta: str = FALTA_WHATSAPP,
    ) -> list[ClientePendiente]:
        """Clientes activos segun el contacto faltante y su movimiento/saldo.

        Los filtros nuevos (#1059):
        - ``solo_con_movimiento=True``: al menos un movimiento de cuenta
          corriente o una orden de carga emitida/cerrada como destino (o en
          el campo legacy ``LoadOrder.client``). Una orden anulada o en
          borrador no cuenta como movimiento.
        - ``solo_con_saldo=True``: saldo de cuenta corriente > 0, con la suma
          de ``ClientAccountMovement.total_amount`` redondeada a 2 decimales.
        - ``falta``: ``"whatsapp"`` (default), ``"telefono"``,
          ``"telefono_o_whatsapp"`` o ``"ambos"``.

        Compatibilidad con #923: ``solo_con_orden`` sigue funcionando. Si se
        pasa explicitamente, ``True`` filtra por orden emitida/cerrada como
        antes y ``False`` muestra todos los clientes activos; en ese caso
        tiene prioridad sobre ``solo_con_movimiento``.

        Los movimientos, saldos y ultimas fechas se calculan con agregados
        SQL (``GROUP BY``), nunca con una consulta por cliente.
        """
        if falta not in FALTAS_VALIDAS:
            raise ValueError(
                f"Filtro de contacto faltante invalido: {falta!r}. "
                f"Valores validos: {', '.join(FALTAS_VALIDAS)}."
            )

        where = (Client.active == True) & self._condicion_falta(  # noqa: E712
            falta
        )
        consulta = Client.select().where(where).order_by(Client.name)

        ordenes_emitidas = self._ultimas_ordenes(solo_emitidas=True)
        if solo_con_orden is None or solo_con_orden:
            ordenes_para_ultima = ordenes_emitidas
        else:
            ordenes_para_ultima = self._ultimas_ordenes(solo_emitidas=False)

        resumen_cuenta = self._resumen_cuenta_corriente()
        nombre_por_vendedor = {
            vendedor.id: vendedor.name
            for vendedor in Salesperson.select(Salesperson.id, Salesperson.name)
        }
        filtrar_movimiento = (
            solo_con_movimiento if solo_con_orden is None else None
        )
        filtrar_por_orden = True if solo_con_orden is True else False

        pendientes = []
        for cliente in consulta:
            ultima_orden = ordenes_para_ultima.get(cliente.id, "")
            if filtrar_por_orden and not ultima_orden:
                continue

            resumen = resumen_cuenta.get(cliente.id)
            if resumen is None:
                saldo, ultimo_movimiento_cuenta = 0.0, ""
                tiene_movimiento_cuenta = False
            else:
                saldo, ultimo_movimiento_cuenta = resumen
                tiene_movimiento_cuenta = True

            orden_emitida = ordenes_emitidas.get(cliente.id, "")
            con_movimiento = bool(orden_emitida) or tiene_movimiento_cuenta
            if filtrar_movimiento is True and not con_movimiento:
                continue
            if solo_con_saldo and not (round(saldo, 2) > 0):
                continue

            ultimo_movimiento = max(orden_emitida, ultimo_movimiento_cuenta)
            clasificacion = clasificar_telefono(cliente.phone)
            pendientes.append(
                ClientePendiente(
                    client_id=cliente.id,
                    nombre=cliente.name,
                    vendedor=nombre_por_vendedor.get(cliente.salesperson_id, ""),
                    telefono=cliente.phone or "",
                    whatsapp_phone=cliente.whatsapp_phone or "",
                    estado_telefono=clasificacion.estado,
                    ultima_orden=ultima_orden,
                    saldo=round(saldo, 2),
                    ultimo_movimiento=ultimo_movimiento,
                    con_movimiento=con_movimiento,
                    lista_precios=int(cliente.lista_precios or 1),
                )
            )
        # Los que no tienen movimiento van al final: no son los que mas duelen.
        pendientes.sort(
            key=lambda pendiente: pendiente.ultimo_movimiento
            or pendiente.ultima_orden,
            reverse=True,
        )
        return pendientes

    @staticmethod
    def _condicion_falta(falta: str):
        """Condicion SQL sobre los campos de contacto que faltan (#1059)."""
        sin_whatsapp = Client.whatsapp_phone.is_null(True) | (
            Client.whatsapp_phone == ""
        )
        sin_telefono = Client.phone.is_null(True) | (Client.phone == "")
        if falta == FALTA_WHATSAPP:
            return sin_whatsapp
        if falta == FALTA_TELEFONO:
            return sin_telefono
        if falta == FALTA_TELEFONO_O_WHATSAPP:
            return sin_telefono | sin_whatsapp
        if falta == FALTA_AMBOS:
            return sin_telefono & sin_whatsapp
        raise ValueError(f"Filtro de contacto faltante invalido: {falta!r}.")

    @staticmethod
    def _resumen_cuenta_corriente() -> dict[int, tuple[float, str]]:
        """Saldo, ultima fecha y presencia de movimientos por cliente (#1059).

        Un solo ``GROUP BY`` sobre ``ClientAccountMovement``: si el cliente
        aparece en el resultado es porque tiene al menos un movimiento, aunque
        el saldo neto sea cero o negativo.
        """
        from peewee import fn

        from app.models.accounting import ClientAccountMovement

        resumen: dict[int, tuple[float, str]] = {}
        consulta = (
            ClientAccountMovement.select(
                ClientAccountMovement.client,
                fn.SUM(ClientAccountMovement.total_amount),
                fn.MAX(ClientAccountMovement.movement_date),
            )
            .group_by(ClientAccountMovement.client)
            .tuples()
        )
        for cliente_id, saldo, ultima_fecha in consulta:
            resumen[cliente_id] = (
                round(float(saldo or 0), 2),
                str(ultima_fecha) if ultima_fecha else "",
            )
        return resumen

    def backfill(
        self, *, usuario: str | None = None, aplicar: bool = True
    ) -> BackfillInforme:
        """Copia al campo nuevo los celulares que ya estan cargados (#923).

        Solo copia lo que el clasificador da como **celular**: un numero dudoso
        se deja vacio a proposito, para que el operador lo confirme.

        Es idempotente: no pisa un WhatsApp ya cargado, asi que la segunda
        corrida copia 0.

        Se copian **todos** los clientes, tambien los inactivos: la copia es un
        hecho sobre el telefono, no sobre la actividad del cliente. Si manana
        el cliente se reactiva, ya tiene el numero cargado.

        Con ``aplicar=False`` no se escribe nada: el recorrido es el mismo y el
        informe dice que se copiaria. Eso es lo que usa la vista previa del
        script.

        El ``usuario`` pisa el usuario de auditoria del servicio (si viene
        ``None`` se usa ``self.current_user``): el backfill corre desde la
        terminal, donde no hay nadie logueado.
        """
        servicio = self
        if usuario and usuario.strip():
            servicio = WhatsAppContactService(
                usuario.strip(), audit_service=self.audit_service
            )

        omitidos: list[tuple[str, str, str]] = []
        por_estado: dict[str, dict[str, int]] = {
            "cliente": {estado: 0 for estado in ESTADOS_DE_TELEFONO},
            "vendedor": {estado: 0 for estado in ESTADOS_DE_TELEFONO},
        }

        copiados_clientes = 0
        copiados_clientes_inactivos = 0
        for cliente in Client.select().where(self._sin_whatsapp(Client)):
            clasificacion = clasificar_telefono(cliente.phone)
            if clasificacion.estado != ESTADO_CELULAR:
                omitidos.append(("cliente", cliente.name, self._motivo(clasificacion)))
                por_estado["cliente"][clasificacion.estado] += 1
                continue
            if aplicar:
                servicio.set_client_whatsapp_phone(cliente, cliente.phone)
            copiados_clientes += 1
            if not cliente.active:
                copiados_clientes_inactivos += 1

        copiados_vendedores = 0
        for vendedor in Salesperson.select().where(self._sin_whatsapp(Salesperson)):
            clasificacion = clasificar_telefono(vendedor.phone)
            if clasificacion.estado != ESTADO_CELULAR:
                omitidos.append(("vendedor", vendedor.name, self._motivo(clasificacion)))
                por_estado["vendedor"][clasificacion.estado] += 1
                continue
            if aplicar:
                servicio.set_salesperson_whatsapp_phone(vendedor, vendedor.phone)
            copiados_vendedores += 1

        return BackfillInforme(
            copiados_clientes=copiados_clientes,
            copiados_vendedores=copiados_vendedores,
            copiados_clientes_inactivos=copiados_clientes_inactivos,
            omitidos=omitidos,
            omitidos_por_estado=por_estado,
        )

    @staticmethod
    def _sin_whatsapp(modelo):
        """Los contactos que todavia no tienen WhatsApp: vacio o NULL (#923).

        Un campo vacio es lo mismo que un campo sin cargar: los dos se
        completan. Es el mismo criterio que usa la pantalla de pendientes.
        """
        return (modelo.whatsapp_phone.is_null(True)) | (modelo.whatsapp_phone == "")

    @staticmethod
    def _motivo(clasificacion) -> str:
        """El motivo con el estado adelante: "posible: ..." (#923).

        Asi el resumen puede agrupar los omitidos por estado sin tener que
        volver a clasificar los telefonos.
        """
        return f"{clasificacion.estado}: {clasificacion.motivo}".strip()

    @staticmethod
    def _ultimas_ordenes(*, solo_emitidas: bool = True) -> dict[int, str]:
        """La fecha de la ultima orden de cada cliente.

        En la app real el cliente de una orden vive en ``LoadOrderDestination``:
        las ordenes se crean con ``client=None`` y cada destino es un cliente de
        la orden (``app/services/load_order_service.py:79-91`` y ``:1354``).
        Por eso un cliente "tiene orden" si es **destino** de alguna orden o,
        en el camino legacy, si es el cliente de la orden: el mismo criterio
        que usa ``LoadOrderService.list_orders``.

        El agregado se hace en SQL (``GROUP BY`` + ``MAX(date)``): la base real
        crece y la pantalla no puede recorrer todas las ordenes en memoria.

        Con ``solo_emitidas`` solo cuentan las ordenes que salieron (emitida o
        cerrada). Si se pide la lista completa, cuentan tambien las que estan
        en borrador; las anuladas no cuentan nunca.
        """
        from peewee import fn

        from app.models.load_orders import LoadOrder, LoadOrderDestination

        if solo_emitidas:
            estados = (LoadOrder.STATUS_ISSUED, LoadOrder.STATUS_CLOSED)
        else:
            estados = (*LoadOrder.ACTIVE_STATUSES, LoadOrder.STATUS_CLOSED)

        ultimas: dict[int, str] = {}
        por_destino = (
            LoadOrderDestination.select(
                LoadOrderDestination.client,
                fn.MAX(LoadOrder.date),
            )
            .join(LoadOrder, on=(LoadOrderDestination.order == LoadOrder.id))
            .where(LoadOrder.status.in_(estados))
            .group_by(LoadOrderDestination.client)
            .tuples()
        )
        for cliente_id, fecha in por_destino:
            ultimas[cliente_id] = str(fecha)
        # Camino legacy: el cliente de la orden. En la base real esta siempre
        # en NULL, pero no se tira.
        por_cliente = (
            LoadOrder.select(LoadOrder.client, fn.MAX(LoadOrder.date))
            .where(LoadOrder.status.in_(estados), LoadOrder.client.is_null(False))
            .group_by(LoadOrder.client)
            .tuples()
        )
        for cliente_id, fecha in por_cliente:
            valor = str(fecha)
            if valor > ultimas.get(cliente_id, ""):
                ultimas[cliente_id] = valor
        return ultimas
