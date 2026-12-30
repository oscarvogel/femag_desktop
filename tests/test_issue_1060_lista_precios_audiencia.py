"""Audiencia del envío de lista de precios con WhatsApp dedicado y movimiento (#1060)."""

from __future__ import annotations

import os
from datetime import date
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


# ------------------------------------------------------------------ helpers


def _movimiento(cliente, total=100.0, *, source_ref=None, fecha=None):
    from app.models.accounting import ClientAccountMovement

    return ClientAccountMovement.create(
        client=cliente,
        movement_type=ClientAccountMovement.TYPE_MANUAL_DEBIT,
        description="Movimiento de prueba 1060",
        source_ref=source_ref or f"1060-{cliente.id}-{total}",
        total_amount=total,
        movement_date=fecha or date(2026, 11, 1),
    )


def _cliente(
    nombre,
    cuit,
    *,
    lista=1,
    phone=None,
    whatsapp_phone=None,
    activo=True,
    con_movimiento=True,
    saldo=100.0,
):
    from app.models.masters import Client

    cliente = Client.create(
        name=nombre,
        cuit=cuit,
        iva_condition="RI",
        phone=phone,
        whatsapp_phone=whatsapp_phone,
        lista_precios=lista,
        active=activo,
    )
    if con_movimiento:
        _movimiento(cliente, saldo)
    return cliente


def _transporte(nombre: str):
    from app.models.masters import Carrier, Driver, Truck

    transportista = Carrier.create(name=f"Transportista 1060 {nombre}")
    chofer = Driver.create(
        name=f"Chofer 1060 {nombre}", carrier=transportista, document="1"
    )
    camion = Truck.create(domain=f"T{nombre[:3]}1060", carrier=transportista)
    return transportista, chofer, camion


def _direccion(cliente):
    from app.models.masters import ClientAddress

    return ClientAddress.create(
        client=cliente,
        address_type="entrega",
        province="Misiones",
        city="Posadas",
        address="Ruta 12",
        is_primary=True,
    )


def _orden(cliente, transporte, numero: int, estado: str, *, legacy=False):
    from app.models.load_orders import LoadOrder, LoadOrderDestination

    transportista, chofer, camion = transporte
    orden = LoadOrder.create(
        order_number=numero,
        date=date(2026, 11, 2),
        client=cliente if legacy else None,
        delivery_address=_direccion(cliente) if legacy else None,
        carrier=transportista,
        driver=chofer,
        truck=camion,
        status=estado,
    )
    if not legacy:
        LoadOrderDestination.create(
            order=orden,
            client=cliente,
            delivery_address=_direccion(cliente),
            sequence=1,
        )
    return orden


def _cliente_763(nombre, cuit, *, phone=None, whatsapp_phone=None, con_movimiento=True):
    """Cliente para pruebas de pantalla (mismo contrato que los helpers de #763)."""
    return _cliente(
        nombre,
        cuit,
        phone=phone,
        whatsapp_phone=whatsapp_phone,
        con_movimiento=con_movimiento,
    )


def _pagina():
    from PyQt5.QtWidgets import QApplication

    from app.ui.price_list_send_page import PriceListSendPage

    app = QApplication.instance() or QApplication([])
    pagina = PriceListSendPage(user=None, current_user="prueba-1060")
    app.processEvents()
    return app, pagina


class _EnviosFalsos:
    """Doble del gateway: no manda nada real y registra destinos."""

    def __init__(self):
        self.enviados = []

    def resolve_instance_for_user(self, usuario):
        return "instancia-prueba"

    def send_pdf(self, *, envio, pdf_path, poll_attempts=1, poll_interval=0):
        envio.estado = "accepted"
        envio.message_id = f"msg-{len(self.enviados) + 1}"
        envio.save()
        self.enviados.append(envio)
        return envio


class _TrabajadorFalso:
    def __init__(self):
        self.runner = SimpleNamespace(pausado=False)


def _preparar_para_enviar(pagina, *, confirmacion=True):
    pagina._envios = _EnviosFalsos()
    pagina._envios_error = ""
    pagina.confirmacion_check.setChecked(True)
    llamadas = {"worker": [], "confirmacion": []}

    def fake_worker(pendientes, *, lote_inicial, excluir_enviados=True):
        llamadas["worker"].append(list(pendientes))
        pagina.worker = _TrabajadorFalso()

    def fake_confirmacion(seleccionados, disponibles, *, vista_previa):
        llamadas["confirmacion"].append((seleccionados, disponibles))
        return confirmacion

    pagina._iniciar_worker = fake_worker
    pagina._pedir_confirmacion_envio = fake_confirmacion
    return llamadas


# ---------------------------------------------------------------- audiencia


def test_whatsapp_dedicado_canonico_sin_mas_se_usa(db):
    from app.services.price_list_campaign_service import PriceListCampaignService

    _cliente(
        "Con WhatsApp dedicado",
        "30106000001",
        phone="011 15 44412835",
        whatsapp_phone="5491153088679",
    )

    audiencia = PriceListCampaignService.calcular_audiencia(1)
    destinatario = audiencia.destinatarios[0]

    assert destinatario.whatsapp == "5491153088679"
    assert destinatario.origen == "whatsapp"
    assert destinatario.telefono_original == "011 15 44412835"
    # Manda el dedicado, no el teléfono general.
    assert destinatario.telefono_normalizado == "5491153088679"
    assert destinatario.estado == "celular"
    assert destinatario.marcado is True
    assert destinatario.enviable is True


def test_whatsapp_invalido_no_cae_al_telefono(db):
    from app.services.price_list_campaign_service import PriceListCampaignService

    _cliente(
        "WhatsApp inválido",
        "30106000002",
        phone="011 15 44412835",
        whatsapp_phone="TTE.SERVIBAIRES LARRAZABAL2562",
    )
    _cliente(
        "WhatsApp posible",
        "30106000003",
        phone="011 15 44412836",
        whatsapp_phone="541144412835",
    )

    audiencia = PriceListCampaignService.calcular_audiencia(1)
    por_nombre = {d.nombre: d for d in audiencia.destinatarios}

    invalido = por_nombre["WhatsApp inválido"]
    assert invalido.origen == "whatsapp"
    assert invalido.estado == "invalido"
    assert invalido.telefono_normalizado == ""
    assert invalido.marcado is False
    assert invalido.enviable is False
    assert invalido.motivo
    assert invalido.telefono_normalizado != "5491144412835"

    posible = por_nombre["WhatsApp posible"]
    assert posible.origen == "whatsapp"
    assert posible.estado == "posible"
    assert posible.marcado is False
    # Se muestra el propuesto del dedicado, nunca el teléfono general.
    assert posible.telefono_normalizado == "5491144412835"
    assert posible.telefono_normalizado != "5491144412836"
    assert posible.motivo

    # Ni siquiera pidiendo marcar posibles se marca un dedicado no celular.
    con_posibles = PriceListCampaignService.calcular_audiencia(1, marcar_posibles=True)
    assert {d.nombre for d in con_posibles.marcados} == set()


def test_sin_whatsapp_phone_celular_sigue_siendo_enviable(db):
    from app.services.price_list_campaign_service import PriceListCampaignService

    _cliente("Celular común", "30106000004", phone="011 15 53088679")

    destinatario = PriceListCampaignService.calcular_audiencia(1).destinatarios[0]

    assert destinatario.whatsapp == ""
    assert destinatario.origen == "telefono"
    assert destinatario.telefono_normalizado == "5491153088679"
    assert destinatario.estado == "celular"
    assert destinatario.marcado is True


def test_sin_whatsapp_phone_posible_sigue_sin_marcarse(db):
    from app.services.price_list_campaign_service import PriceListCampaignService

    _cliente("Posible común", "30106000005", phone="011 3511 1221")

    audiencia = PriceListCampaignService.calcular_audiencia(1)
    destinatario = audiencia.destinatarios[0]

    assert destinatario.origen == "telefono"
    assert destinatario.estado == "posible"
    assert destinatario.telefono_normalizado == "5491135111221"
    assert destinatario.marcado is False
    assert audiencia.a_enviar == 0

    marcada = PriceListCampaignService.calcular_audiencia(1, marcar_posibles=True)
    assert marcada.destinatarios[0].marcado is True


def test_cliente_sin_ningun_telefono_queda_vacio_y_sin_origen(db):
    from app.services.price_list_campaign_service import PriceListCampaignService

    _cliente("Sin ambos", "30106000006", phone=None, whatsapp_phone=None)

    destinatario = PriceListCampaignService.calcular_audiencia(1).destinatarios[0]

    assert destinatario.origen == ""
    assert destinatario.estado == "vacio"
    assert destinatario.telefono_normalizado == ""
    assert destinatario.enviable is False


def test_destinatario_conserva_construccion_posicional_de_8_campos(db):
    from app.services.price_list_campaign_service import Destinatario

    destinatario = Destinatario(1, "Nombre", "tel", "549", "celular", "", 1, True)

    assert destinatario.whatsapp == ""
    assert destinatario.origen == ""
    assert destinatario.con_movimiento is False
    assert destinatario.saldo == 0.0


def test_filtro_de_movimiento_excluye_sin_movimiento_y_orden_anulada(db):
    from app.models.load_orders import LoadOrder
    from app.services.price_list_campaign_service import PriceListCampaignService

    transporte = _transporte("Filtro")
    con_movimiento = _cliente(
        "Con movimiento",
        "30106000011",
        phone="011 15 53088611",
        con_movimiento=False,
    )
    _movimiento(con_movimiento, 25.0, source_ref="1060-filtro-cuenta")
    sin_movimiento = _cliente(
        "Sin movimiento",
        "30106000012",
        phone="011 15 53088612",
        con_movimiento=False,
    )
    anulada = _cliente(
        "Solo anulada", "30106000013", phone="011 15 53088613", con_movimiento=False
    )
    _orden(anulada, transporte, 106001, LoadOrder.STATUS_ANNULLED)
    borrador = _cliente(
        "Solo borrador", "30106000014", phone="011 15 53088614", con_movimiento=False
    )
    _orden(borrador, transporte, 106002, LoadOrder.STATUS_PENDING)
    emitida = _cliente(
        "Solo emitida", "30106000015", phone="011 15 53088615", con_movimiento=False
    )
    _orden(emitida, transporte, 106003, LoadOrder.STATUS_ISSUED)
    cerrada = _cliente(
        "Solo cerrada", "30106000016", phone="011 15 53088616", con_movimiento=False
    )
    _orden(cerrada, transporte, 106004, LoadOrder.STATUS_CLOSED)
    legacy = _cliente(
        "Solo legacy", "30106000017", phone="011 15 53088617", con_movimiento=False
    )
    _orden(legacy, transporte, 106005, LoadOrder.STATUS_ISSUED, legacy=True)
    inactivo = _cliente(
        "Inactivo con movimiento",
        "30106000018",
        phone="011 15 53088618",
        activo=False,
    )
    _movimiento(inactivo, 50.0, source_ref="1060-inactivo")

    audiencia = PriceListCampaignService.calcular_audiencia(
        1, solo_con_movimiento=True
    )
    nombres = {d.nombre for d in audiencia.destinatarios}

    assert nombres == {
        "Con movimiento",
        "Solo emitida",
        "Solo cerrada",
        "Solo legacy",
    }
    assert "Sin movimiento" not in nombres
    assert "Solo anulada" not in nombres
    assert "Solo borrador" not in nombres
    assert "Inactivo con movimiento" not in nombres
    assert audiencia.inactivos_omitidos == 1

    todos = PriceListCampaignService.calcular_audiencia(
        1, solo_con_movimiento=False
    )
    por_nombre = {d.nombre: d for d in todos.destinatarios}
    assert set(por_nombre) == {
        "Con movimiento",
        "Sin movimiento",
        "Solo anulada",
        "Solo borrador",
        "Solo emitida",
        "Solo cerrada",
        "Solo legacy",
    }
    assert por_nombre["Solo anulada"].con_movimiento is False
    assert por_nombre["Solo borrador"].con_movimiento is False
    assert por_nombre["Solo emitida"].con_movimiento is True
    assert por_nombre["Con movimiento"].con_movimiento is True
    assert por_nombre["Con movimiento"].saldo == 25.0
    _ = sin_movimiento


def test_movimiento_solo_de_cuenta_corriente_incluye_y_suma_saldo(db):
    from app.services.price_list_campaign_service import PriceListCampaignService

    cliente = _cliente(
        "Solo cuenta corriente",
        "30106000021",
        phone="011 15 53088621",
        con_movimiento=False,
    )
    _movimiento(cliente, 100.10, source_ref="1060-cta-1")
    _movimiento(cliente, 50.25, source_ref="1060-cta-2")

    audiencia = PriceListCampaignService.calcular_audiencia(
        1, solo_con_movimiento=True
    )
    destinatario = audiencia.destinatarios[0]

    assert destinatario.nombre == "Solo cuenta corriente"
    assert destinatario.con_movimiento is True
    assert destinatario.saldo == 150.35


def test_agregados_de_movimiento_y_saldo_usan_group_by_sin_n_plus_1(db, monkeypatch):
    from app.services.price_list_campaign_service import PriceListCampaignService

    for indice in range(30):
        cliente = _cliente(
            f"Cliente Agregado 1060 {indice:02d}",
            f"30106001{indice:04d}",
            phone=f"011 15 5308{indice:04d}",
            con_movimiento=False,
        )
        _movimiento(
            cliente,
            10.0 + indice,
            source_ref=f"1060-agregado-{indice}",
        )

    original = db.execute_sql
    consultas: list[str] = []

    def contar(sql, *args, **kwargs):
        consultas.append(str(sql))
        return original(sql, *args, **kwargs)

    monkeypatch.setattr(db, "execute_sql", contar)
    audiencia = PriceListCampaignService.calcular_audiencia(
        1, solo_con_movimiento=True
    )

    assert len(audiencia.destinatarios) == 30
    # Una consulta de clientes + agregados fijos; no crece con la cantidad de clientes.
    assert len(consultas) <= 8
    movimientos = [sql for sql in consultas if "clientaccountmovement" in sql.lower()]
    assert movimientos, "Falta el agregado de la cuenta corriente"
    assert any("group by" in sql.lower() for sql in movimientos)
    ordenes = [sql for sql in consultas if "loadorder" in sql.lower()]
    assert ordenes, "Falta el agregado de órdenes"
    assert any("group by" in sql.lower() for sql in ordenes)


# ------------------------------------------------------------------ pantalla


def test_pantalla_checkbox_movimiento_encendido_y_cambia_seleccion(db):
    from PyQt5.QtWidgets import QCheckBox

    _cliente_763(
        "Con movimiento", "30106000101", phone="011 15 53080101"
    )
    _cliente_763(
        "Sin movimiento",
        "30106000102",
        phone="011 15 53080102",
        con_movimiento=False,
    )
    app, pagina = _pagina()

    checkbox = pagina.findChild(QCheckBox, "priceListSendOnlyWithMovementCheck")
    assert checkbox is not None
    assert checkbox.isChecked() is True

    pagina._calcular_destinatarios()
    app.processEvents()
    assert pagina.destinatarios_table.rowCount() == 1
    assert pagina.destinatarios_table.item(0, 1).text() == "Con movimiento"
    assert pagina.seleccionados

    checkbox.setChecked(False)
    app.processEvents()

    assert pagina.destinatarios_table.rowCount() == 2
    # La selección anterior se descartó y hay que volver a seleccionar.
    assert pagina.seleccionados == set()
    assert pagina._destinatarios_seleccionados() == []
    assert pagina.enviar_button.isEnabled() is False
    assert pagina.feedback.kind == "warning"
    assert "filtro" in pagina.feedback.message.casefold()
    assert "0 seleccionados de 2 disponibles" in pagina.contadores_label.text()

    checkbox.setChecked(True)
    app.processEvents()
    assert pagina.destinatarios_table.rowCount() == 1
    assert pagina.seleccionados == set()


def test_pantalla_columnas_origen_movimiento_saldo_y_busqueda(db, tmp_path):
    _cliente_763(
        "Con dedicado",
        "30106000111",
        phone="011 15 44412835",
        whatsapp_phone="5491153088679",
    )
    _cliente_763(
        "Con invalido",
        "30106000112",
        phone="011 15 44412836",
        whatsapp_phone="TTE.SERVIBAIRES",
        con_movimiento=False,
    )
    app, pagina = _pagina()
    pdf = tmp_path / "lista1.pdf"
    pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")
    pagina.pdf_input.setText(str(pdf))
    pagina._calcular_destinatarios()
    app.processEvents()

    headers = [
        pagina.destinatarios_table.horizontalHeaderItem(columna).text()
        for columna in range(pagina.destinatarios_table.columnCount())
    ]
    assert headers[:5] == [
        "Enviar",
        "Cliente",
        "Teléfono en la base",
        "Número a enviar",
        "Estado",
    ]
    assert headers[5:] == ["Origen", "Movimiento", "Saldo"]

    assert pagina.destinatarios_table.rowCount() == 1
    fila = 0
    assert pagina.destinatarios_table.item(fila, 1).text() == "Con dedicado"
    assert pagina.destinatarios_table.item(fila, 2).text() == "011 15 44412835"
    assert pagina.destinatarios_table.item(fila, 3).text() == "5491153088679"
    assert pagina.destinatarios_table.item(fila, 5).text() == "WhatsApp"
    assert pagina.destinatarios_table.item(fila, 6).text() == "Sí"
    assert pagina.destinatarios_table.item(fila, 7).text() == "100.00"

    # Busca por el WhatsApp guardado aunque no haya caído al teléfono.
    pagina.solo_con_movimiento_check.setChecked(False)
    app.processEvents()
    assert pagina.destinatarios_table.rowCount() == 2
    pagina.busqueda_input.setText("SERVIBAIRES")
    app.processEvents()
    assert pagina.destinatarios_table.rowCount() == 1
    assert pagina.destinatarios_table.item(0, 1).text() == "Con invalido"
    assert pagina.destinatarios_table.item(0, 3).text() == ""
    pagina.busqueda_input.setText("44412835")
    app.processEvents()
    assert pagina.destinatarios_table.rowCount() == 1
    assert pagina.destinatarios_table.item(0, 1).text() == "Con dedicado"


def test_cambiar_filtro_y_lista_invalida_y_muestra_aviso_lista_vacia(db):
    _cliente_763(
        "Sin movimiento",
        "30106000121",
        phone="011 15 53080121",
        con_movimiento=False,
    )
    app, pagina = _pagina()

    pagina._calcular_destinatarios()
    app.processEvents()
    assert pagina.destinatarios_table.rowCount() == 0
    assert "0 clientes disponibles" in pagina.contadores_label.text()
    assert "No hay clientes activos con movimiento" in pagina.aviso_texto.text()
    assert pagina.enviar_button.isEnabled() is False


def test_revalidacion_previa_al_envio_usa_el_mismo_filtro_actual(db, tmp_path):
    _cliente_763(
        "Con movimiento", "30106000131", phone="011 15 53080131"
    )
    app, pagina = _pagina()
    pdf = tmp_path / "lista1.pdf"
    pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")
    pagina.pdf_input.setText(str(pdf))
    pagina._calcular_destinatarios()
    app.processEvents()

    # Un activo nuevo sin movimiento no debe hacer fallar la revalidación
    # cuando el filtro de movimiento está activo.
    _cliente_763(
        "Alta sin movimiento",
        "30106000132",
        phone="011 15 53080132",
        con_movimiento=False,
    )
    llamadas = _preparar_para_enviar(pagina, confirmacion=False)
    pagina._iniciar_envio()
    app.processEvents()

    assert llamadas["confirmacion"] == [(1, 1)]
    assert llamadas["worker"] == []
    assert "Recalculá" not in pagina.feedback.message


def test_envio_usa_el_numero_del_whatsapp_dedicado(db, tmp_path, monkeypatch):
    import app.ui.price_list_send_page as page_module

    _cliente_763(
        "Enviar dedicado",
        "30106000141",
        phone="011 15 44412835",
        whatsapp_phone="5491153088679",
    )
    app, pagina = _pagina()
    pdf = tmp_path / "lista1.pdf"
    pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")
    pagina.pdf_input.setText(str(pdf))
    pagina._calcular_destinatarios()
    app.processEvents()
    seleccionados = pagina._destinatarios_seleccionados()
    envios = _EnviosFalsos()
    pagina._envios = envios
    pagina._envios_error = ""

    creados = {}

    class _Signal:
        def connect(self, *_args, **_kwargs):
            return None

    class _WorkerFalso:
        def __init__(self, runner):
            self.runner = runner
            self.signals = SimpleNamespace(
                evento=_Signal(), terminado=_Signal(), error=_Signal()
            )

    class _PoolFalso:
        def start(self, worker):
            creados["worker"] = worker

    monkeypatch.setattr(page_module, "PriceListSendWorker", _WorkerFalso)
    monkeypatch.setattr(
        page_module.QThreadPool, "globalInstance", staticmethod(lambda: _PoolFalso())
    )

    pagina._iniciar_worker(seleccionados, lote_inicial=0)
    runner = creados["worker"].runner
    assert [p.telefono for p in runner.pendientes] == ["5491153088679"]

    runner.intervalo = 0
    runner.dormir = lambda _segundos: None
    resultado = runner.run()

    assert resultado.enviados == 1
    assert [e.destinatario for e in envios.enviados] == ["5491153088679"]


def test_reintento_de_fallidos_conserva_el_numero_usado(db, tmp_path):
    from app.models.masters import Client
    from app.services.price_list_send_service import Evento

    cliente = _cliente_763(
        "Fallido", "30106000151", phone="011 15 53088679"
    )
    app, pagina = _pagina()
    pdf = tmp_path / "lista1.pdf"
    pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")
    pagina.pdf_input.setText(str(pdf))
    pagina._calcular_destinatarios()
    app.processEvents()
    pagina.pendientes = list(pagina._destinatarios_seleccionados())
    pagina._al_evento(
        Evento(tipo="fallido", client_id=cliente.id, nombre=cliente.name, detalle="timeout")
    )
    assert len(pagina.fallidos) == 1

    cliente.phone = "011 15 53089999"
    cliente.save()
    llamadas = _preparar_para_enviar(pagina)
    pagina._reintentar_fallidos()
    app.processEvents()

    assert llamadas["worker"]
    assert llamadas["worker"][0][0].telefono_normalizado == "5491153088679"


def test_cola_activa_no_deja_cambiar_filtros_ni_preparacion(db):
    app, pagina = _pagina()
    pagina.worker = _TrabajadorFalso()
    pagina._set_seleccion_habilitada(False)
    app.processEvents()

    assert pagina.solo_con_movimiento_check.isEnabled() is False
    assert pagina.busqueda_input.isEnabled() is False
    assert pagina.lista_combo.isEnabled() is False
    assert pagina.elegir_pdf_button.isEnabled() is False
    assert pagina.calcular_button.isEnabled() is False
    assert pagina.guardar_button.isEnabled() is False
    assert pagina.destinatarios_table.isEnabled() is False


def test_pantalla_entra_en_1366x768_y_1638x969_con_columnas_nuevas(db):
    from PyQt5.QtCore import QPoint

    from app.ui.desktop_app import _scrollable_page

    _cliente_763(
        "Cliente ancho",
        "30106000161",
        phone="011 15 44412835",
        whatsapp_phone="5491153088679",
    )
    app, pagina = _pagina()
    pagina._calcular_destinatarios()
    app.processEvents()
    scroll = _scrollable_page(pagina, "priceListSendScrollArea")
    scroll.show()
    app.processEvents()

    for ancho, alto in ((1366, 768), (1638, 969)):
        scroll.resize(ancho, alto)
        app.processEvents()
        assert scroll.widget().height() >= scroll.viewport().height()
        assert pagina.destinatarios_table.height() > 0
        assert pagina.destinatarios_table.columnCount() == 8
        tabla = pagina.destinatarios_table
        origen = tabla.mapTo(pagina, QPoint(0, 0))
        assert origen.x() >= 0
        assert origen.x() + tabla.width() <= pagina.width()
        if ancho == 1366:
            assert tabla.columnWidth(1) >= 250
        assert pagina.enviar_button.height() > 0
    scroll.close()
