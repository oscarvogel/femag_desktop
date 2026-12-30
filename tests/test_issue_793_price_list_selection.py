"""Selección de destinatarios, búsqueda y confirmación de la lista de precios (#793)."""

from __future__ import annotations

import os
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _movimiento(cliente, total=100.0):
    from datetime import date

    from app.models.accounting import ClientAccountMovement

    return ClientAccountMovement.create(
        client=cliente,
        movement_type=ClientAccountMovement.TYPE_MANUAL_DEBIT,
        description="Movimiento de prueba 793",
        source_ref=f"793-{cliente.id}",
        total_amount=total,
        movement_date=date(2026, 11, 1),
    )


def _cliente(
    nombre,
    cuit,
    lista=1,
    phone=None,
    *,
    whatsapp_phone=None,
    con_movimiento=True,
):
    from app.models.masters import Client

    cliente = Client.create(
        name=nombre,
        cuit=cuit,
        iva_condition="RI",
        phone=phone,
        whatsapp_phone=whatsapp_phone,
        lista_precios=lista,
    )
    if con_movimiento:
        _movimiento(cliente)
    return cliente


def _clientes(cantidad, lista=1):
    return [
        _cliente(
            f"Cliente {indice:04d}",
            f"30{indice:09d}",
            lista,
            f"011 15 5308{indice:04d}",
        )
        for indice in range(1, cantidad + 1)
    ]


def _pagina():
    from PyQt5.QtWidgets import QApplication

    from app.ui.price_list_send_page import PriceListSendPage

    app = QApplication.instance() or QApplication([])
    pagina = PriceListSendPage(user=None, current_user="prueba-793")
    app.processEvents()
    return app, pagina


def _preparar(db, cantidad=3, tmp_path=None):
    """Calcula destinatarios con un PDF ya elegido (el PDF primero es el flujo real)."""
    app, pagina = _pagina()
    if tmp_path is not None:
        pdf = tmp_path / "lista1.pdf"
        pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")
        pagina.pdf_input.setText(str(pdf))
    pagina._calcular_destinatarios()
    app.processEvents()
    return app, pagina


def _marcar(pagina, filas, *, app=None):
    from PyQt5.QtCore import Qt

    for fila in filas:
        pagina.destinatarios_table.item(fila, 0).setCheckState(Qt.Checked)
    if app is not None:
        app.processEvents()


class _EnviosFalsos:
    """Doble del gateway: no manda nada real y registra destinos."""

    def __init__(self):
        self.enviados = []
        self.llamadas = 0

    def resolve_instance_for_user(self, usuario):
        return "instancia-prueba"

    def send_pdf(self, *, envio, pdf_path, poll_attempts=1, poll_interval=0):
        self.llamadas += 1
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
        llamadas["worker"].append(
            {
                "pendientes": list(pendientes),
                "lote_inicial": lote_inicial,
                "excluir_enviados": excluir_enviados,
            }
        )
        pagina.worker = _TrabajadorFalso()

    def fake_confirmacion(seleccionados, disponibles, *, vista_previa):
        llamadas["confirmacion"].append((seleccionados, disponibles))
        return confirmacion

    pagina._iniciar_worker = fake_worker
    pagina._pedir_confirmacion_envio = fake_confirmacion
    return llamadas


# ------------------------------------------------------------------ selección


def test_seleccionar_un_cliente_entre_muchos(db, tmp_path):
    from PyQt5.QtCore import Qt

    _clientes(125)
    app, pagina = _preparar(db, 125, tmp_path)
    pagina._deseleccionar_todos()
    app.processEvents()

    _marcar(pagina, [10], app=app)

    assert "1 seleccionados de 125 disponibles" in pagina.contadores_label.text()
    assert len(pagina._destinatarios_seleccionados()) == 1
    assert pagina.destinatarios_table.item(10, 0).checkState() == Qt.Checked


def test_seleccionar_tres_clientes_entre_125(db, tmp_path):
    _clientes(125)
    app, pagina = _preparar(db, 125, tmp_path)
    pagina._deseleccionar_todos()
    app.processEvents()

    _marcar(pagina, [0, 57, 124], app=app)

    seleccionados = pagina._destinatarios_seleccionados()
    assert len(seleccionados) == 3
    assert [d.client_id for d in seleccionados] == [
        pagina.destinatarios[0].client_id,
        pagina.destinatarios[57].client_id,
        pagina.destinatarios[124].client_id,
    ]
    assert "3 seleccionados de 125 disponibles" in pagina.contadores_label.text()


def test_seleccionar_todos_y_deseleccionar_todos(db, tmp_path):
    _clientes(5)
    app, pagina = _preparar(db, 5, tmp_path)

    assert "5 seleccionados de 5 disponibles" in pagina.contadores_label.text()

    pagina._deseleccionar_todos()
    app.processEvents()
    assert "0 seleccionados de 5 disponibles" in pagina.contadores_label.text()
    assert pagina._destinatarios_seleccionados() == []

    pagina._seleccionar_todos()
    app.processEvents()
    assert "5 seleccionados de 5 disponibles" in pagina.contadores_label.text()


def test_los_clientes_sin_whatsapp_valido_no_se_pueden_seleccionar(db, tmp_path):
    _cliente("Con celular", "30793000001", 1, "011 15 53088679")
    _cliente("Sin telefono", "30793000002", 1, None)
    app, pagina = _preparar(db, 2, tmp_path)

    pagina._seleccionar_todos()
    app.processEvents()

    assert [d.nombre for d in pagina._destinatarios_seleccionados()] == ["Con celular"]


# ------------------------------------------------------------------- búsqueda


def test_filtrar_por_nombre_actualiza_sin_enter(db, tmp_path):
    _cliente("BAREIRO JAVIER", "30793000001", 1, "011 15 53080001")
    _cliente("GIMENEZ ROMINA", "30793000002", 1, "011 15 53080002")
    _cliente("LOPEZ ANA", "30793000003", 1, "011 15 53080003")
    app, pagina = _preparar(db, 3, tmp_path)

    pagina.busqueda_input.setText("bareiro")
    app.processEvents()

    assert pagina.destinatarios_table.rowCount() == 1
    assert pagina.destinatarios_table.item(0, 1).text() == "BAREIRO JAVIER"
    assert "1 visibles" in pagina.contadores_label.text()


def test_filtrar_por_telefono_y_numero_de_whatsapp(db, tmp_path):
    _cliente("BAREIRO JAVIER", "30793000001", 1, "011 15 53080001")
    _cliente("GIMENEZ ROMINA", "30793000002", 1, "011 15 53080002")
    app, pagina = _preparar(db, 2, tmp_path)

    pagina.busqueda_input.setText("53080002")
    app.processEvents()
    assert pagina.destinatarios_table.rowCount() == 1
    assert pagina.destinatarios_table.item(0, 1).text() == "GIMENEZ ROMINA"

    pagina.busqueda_input.setText("5491153080002")
    app.processEvents()
    assert pagina.destinatarios_table.rowCount() == 1
    assert pagina.destinatarios_table.item(0, 1).text() == "GIMENEZ ROMINA"


def test_la_busqueda_conserva_los_seleccionados_ocultos(db, tmp_path):
    _cliente("BAREIRO JAVIER", "30793000001", 1, "011 15 53080001")
    _cliente("GIMENEZ ROMINA", "30793000002", 1, "011 15 53080002")
    _cliente("LOPEZ ANA", "30793000003", 1, "011 15 53080003")
    app, pagina = _preparar(db, 3, tmp_path)
    pagina._deseleccionar_todos()
    app.processEvents()

    pagina.busqueda_input.setText("BAREIRO")
    app.processEvents()
    _marcar(pagina, [0], app=app)

    pagina.busqueda_input.setText("GIMENEZ")
    app.processEvents()
    _marcar(pagina, [0], app=app)

    pagina.busqueda_input.setText("LOPEZ")
    app.processEvents()
    _marcar(pagina, [0], app=app)

    pagina.busqueda_input.clear()
    app.processEvents()

    assert pagina.destinatarios_table.rowCount() == 3
    assert len(pagina.seleccionados) == 3
    assert "3 seleccionados de 3 disponibles" in pagina.contadores_label.text()


def test_seleccionar_todos_con_filtro_actua_solo_sobre_los_visibles(db, tmp_path):
    _cliente("BAREIRO JAVIER", "30793000001", 1, "011 15 53080001")
    _cliente("GIMENEZ ROMINA", "30793000002", 1, "011 15 53080002")
    _cliente("LOPEZ ANA", "30793000003", 1, "011 15 53080003")
    app, pagina = _preparar(db, 3, tmp_path)
    pagina._deseleccionar_todos()
    app.processEvents()

    pagina.busqueda_input.setText("GIMENEZ")
    app.processEvents()
    assert pagina.seleccionar_todos_button.text() == "Seleccionar visibles (1)"

    pagina._seleccionar_todos()
    app.processEvents()

    assert [d.nombre for d in pagina._destinatarios_seleccionados()] == ["GIMENEZ ROMINA"]


# --------------------------------------------------------------- confirmación


def test_el_texto_de_confirmacion_usa_las_cantidades_reales():
    from app.ui.price_list_send_page import texto_confirmacion_envio

    texto = texto_confirmacion_envio(3, 125)

    assert "3 números distintos" in texto
    assert "125 fichas disponibles" in texto
    assert "una vez por número" in texto
    assert "a 1 número de WhatsApp" in texto_confirmacion_envio(1, 125)


def test_cancelar_la_confirmacion_no_encola_ni_envia(db, tmp_path):
    from app.models.whatsapp import WhatsAppEnvio

    _clientes(3)
    app, pagina = _preparar(db, 3, tmp_path)
    llamadas = _preparar_para_enviar(pagina, confirmacion=False)

    pagina._iniciar_envio()
    app.processEvents()

    assert llamadas["confirmacion"] == [(3, 3)]
    assert llamadas["worker"] == []
    assert pagina.worker is None
    assert WhatsAppEnvio.select().count() == 0


def test_sin_destinatarios_no_se_puede_iniciar_el_envio(db, tmp_path):
    _clientes(3)
    app, pagina = _preparar(db, 3, tmp_path)
    pagina._deseleccionar_todos()
    app.processEvents()
    llamadas = _preparar_para_enviar(pagina)

    pagina._iniciar_envio()
    app.processEvents()

    assert llamadas["worker"] == []
    assert llamadas["confirmacion"] == []
    assert pagina.feedback.kind == "warning"
    assert "No hay clientes seleccionados" in pagina.feedback.message


def test_confirmar_encola_solo_los_tres_seleccionados_de_125(db, tmp_path):
    _clientes(125)
    app, pagina = _preparar(db, 125, tmp_path)
    pagina._deseleccionar_todos()
    app.processEvents()
    _marcar(pagina, [0, 57, 124], app=app)
    esperados = [d.client_id for d in pagina._destinatarios_seleccionados()]
    llamadas = _preparar_para_enviar(pagina)

    pagina._iniciar_envio()
    app.processEvents()

    assert len(llamadas["confirmacion"]) == 1
    assert llamadas["confirmacion"][0] == (3, 125)
    assert len(llamadas["worker"]) == 1
    pendientes = llamadas["worker"][0]["pendientes"]
    assert len(pendientes) == 3
    assert [d.client_id for d in pendientes] == esperados
    # Los otros 122 clientes nunca entran a la cola.
    assert not ({d.client_id for d in pagina.destinatarios} - set(esperados)) & {
        d.client_id for d in pendientes
    }


def test_confirmar_dos_veces_seguidas_no_duplica_la_cola(db, tmp_path):
    _clientes(3)
    app, pagina = _preparar(db, 3, tmp_path)
    llamadas = _preparar_para_enviar(pagina)

    pagina._iniciar_envio()
    pagina._iniciar_envio()
    app.processEvents()

    assert len(llamadas["confirmacion"]) == 1
    assert len(llamadas["worker"]) == 1
    assert len(llamadas["worker"][0]["pendientes"]) == 3


def test_la_cola_real_envia_solo_a_los_seleccionados(db, tmp_path, monkeypatch):
    """De la pantalla al motor: el runner recibe exactamente los 3 IDs marcados."""
    import app.ui.price_list_send_page as page_module

    _clientes(125)
    app, pagina = _preparar(db, 125, tmp_path)
    pagina._deseleccionar_todos()
    app.processEvents()
    _marcar(pagina, [0, 57, 124], app=app)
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

    pagina.confirmacion_check.setChecked(True)
    pagina.servicio.guardar(1, mensaje="Texto anterior {lista}")
    pagina.mensaje_input.setPlainText("Hola {cliente}\nNueva lista de {empresa}")
    vista = []

    def confirmar(caja):
        vista.append(caja.informativeText())

    monkeypatch.setattr(page_module.QMessageBox, "exec_", confirmar)
    monkeypatch.setattr(
        page_module.QMessageBox, "clickedButton",
        lambda caja: next(b for b in caja.buttons() if caja.buttonRole(b) == caja.AcceptRole),
    )
    pagina._iniciar_envio()

    runner = creados["worker"].runner
    assert [p.caption for p in runner.pendientes] == [
        f"Hola {d.nombre}\nNueva lista de FEMAG" for d in seleccionados
    ]
    assert "lista1.pdf" in vista[0]
    assert vista[0].endswith(runner.pendientes[0].caption)
    assert pagina.servicio.config(1).mensaje == "Texto anterior {lista}"
    assert [p.client_id for p in runner.pendientes] == [
        d.client_id for d in seleccionados
    ]
    assert [p.telefono for p in runner.pendientes] == [
        d.telefono_normalizado for d in seleccionados
    ]

    # El worker real correría en otro hilo; acá se ejecuta la misma cola sin esperar el throttling.
    runner.intervalo = 0
    runner.dormir = lambda _segundos: None
    resultado = runner.run()

    assert resultado.enviados == 3
    assert envios.llamadas == 3
    assert [e.destinatario for e in envios.enviados] == [
        d.telefono_normalizado for d in seleccionados
    ]


def test_cambiar_la_lista_descarta_la_seleccion_y_la_audiencia(db, tmp_path):
    _clientes(3)
    app, pagina = _preparar(db, 3, tmp_path)
    assert pagina.seleccionados

    pagina.lista_combo.setCurrentIndex(1)
    app.processEvents()

    assert pagina.seleccionados == set()
    assert pagina.destinatarios == []
    assert pagina.destinatarios_table.rowCount() == 0
    assert "Todavía no calculaste" in pagina.contadores_label.text()


def test_cambiar_el_pdf_descarta_la_seleccion_anterior(db, tmp_path):
    _clientes(3)
    app, pagina = _preparar(db, 3, tmp_path)
    assert pagina.seleccionados

    otro = tmp_path / "lista1-nueva.pdf"
    otro.write_bytes(b"%PDF-1.4\n%%EOF\n")
    pagina.pdf_input.setText(str(otro))
    app.processEvents()

    assert pagina.seleccionados == set()
    assert "0 seleccionados de 3 disponibles" in pagina.contadores_label.text()
    assert pagina.enviar_button.isEnabled() is False


def test_si_cambia_un_telefono_se_pide_recalcular_antes_de_enviar(db, tmp_path):
    from app.models.masters import Client

    clientes = _clientes(3)
    app, pagina = _preparar(db, 3, tmp_path)
    llamadas = _preparar_para_enviar(pagina)

    clientes[1].phone = None
    clientes[1].save()

    pagina._iniciar_envio()
    app.processEvents()

    assert llamadas["worker"] == []
    assert "Recalculá" in pagina.feedback.message


def test_al_continuar_un_lote_solo_quedan_los_seleccionados(db, tmp_path):
    from app.services.price_list_send_service import ResultadoCampana

    _clientes(125)
    app, pagina = _preparar(db, 125, tmp_path)
    pagina._deseleccionar_todos()
    app.processEvents()
    _marcar(pagina, [0, 57, 124], app=app)
    seleccionados = pagina._destinatarios_seleccionados()
    pagina.pendientes = list(seleccionados)
    pagina.estado_filas[seleccionados[0].client_id] = {
        "estado": "enviado",
        "detalle": "",
        "hora": "",
    }

    pagina._al_terminar(
        ResultadoCampana(
            enviados=1,
            detenido_por="lote_inicial",
            motivo="1 enviado. Confirmá si querés seguir con los que quedan.",
        )
    )
    app.processEvents()

    assert [d.client_id for d in pagina.pendientes_restantes] == [
        seleccionados[1].client_id,
        seleccionados[2].client_id,
    ]


# ------------------------------------------------------------------- intervalo


class _RelojFalso:
    def __init__(self):
        self.t = 0.0
        self.esperas = []

    def __call__(self):
        return self.t

    def dormir(self, segundos):
        self.esperas.append(segundos)
        self.t += segundos


@pytest.mark.parametrize("intervalo", [10.0, 180.0])
def test_el_intervalo_configurado_se_mantiene(db, tmp_path, intervalo):
    from app.services.price_list_send_service import Pendiente, PriceListCampaignRunner

    pdf = tmp_path / "lista1.pdf"
    pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")
    reloj = _RelojFalso()
    envíos = _EnviosFalsos()
    pendientes = [
        Pendiente(client_id=indice, nombre=f"C{indice}", telefono=f"54911530886{indice}")
        for indice in range(1, 4)
    ]

    runner = PriceListCampaignRunner(
        clave="lista1-lista1-20261027-1000",
        pdf_path=pdf,
        pendientes=pendientes,
        usuario=None,
        envios=envíos,
        instance_id="instancia-prueba",
        intervalo=intervalo,
        lote_inicial=0,
        dormir=reloj.dormir,
        reloj=reloj,
        azar=lambda _a, _b: 0.0,
    )
    runner.run()

    assert len(envíos.enviados) == 3
    # El motor espera después de cada envío; lo que importa es que nunca sea menos del intervalo.
    assert len(reloj.esperas) >= 2
    assert all(espera >= intervalo for espera in reloj.esperas)


def test_reabrir_campana_conserva_seleccion_y_no_repite_intentos(db, tmp_path, monkeypatch):
    from types import SimpleNamespace
    import pytest
    from app.ui import price_list_send_page as ui
    from app.services.price_list_resume import ColaLista
    from app.models.whatsapp import WhatsAppEnvio

    _clientes(6)
    app, pagina = _preparar(db, 6, tmp_path)
    pagina._deseleccionar_todos()
    _marcar(pagina, [0, 2, 3, 5], app=app)
    pagina.confirmacion_check.setChecked(True)
    pagina.lote_spin.setValue(2)
    pagina._envios = gateway = _EnviosFalsos()
    workers = []
    pool = SimpleNamespace(start=workers.append)
    monkeypatch.setattr(ui.QThreadPool, "globalInstance", staticmethod(lambda: pool))
    pagina._pedir_confirmacion_envio = lambda *a, **kw: True
    pagina._iniciar_envio()
    runner = workers.pop().runner
    runner.dormir = lambda _: None
    cola = ColaLista.cargar(pagina.operador)
    assert cola and ColaLista.cargar("otro") is None
    assert runner.run().detenido_por == "lote_inicial"
    WhatsAppEnvio.update(estado="processing").execute()
    # Corte después de reservar el tercero y antes de conocer la respuesta.
    runner._crear_envio(runner.pendientes[2])
    pagina.close()

    app, nueva = _pagina()
    nueva._envios = gateway
    nueva.resize(1100, 540)
    nueva.setAttribute(ui.Qt.WA_DontShowOnScreen)
    nueva.show()
    app.processEvents()
    barra = nueva.scroll.verticalScrollBar()
    assert barra.maximum() > 0
    for posicion in (0, barra.maximum()):
        barra.setValue(posicion)
        app.processEvents()
        assert nueva.continuar.isEnabled() and nueva.continuar.isVisible()
        assert nueva.rect().contains(nueva.continuar.geometry())
    nueva.grab().save(str(tmp_path / "continuar.png"))
    assert ui.sin_intentos_previos(
        cola.config, None, cola.instancia, pagina.pendientes
    ) == pagina.pendientes[3:]
    assert ui.sin_intentos_previos(
        cola.config, None, "otra", pagina.pendientes
    ) == pagina.pendientes
    from pathlib import Path
    pdf = Path(cola.config.pdf_path)
    original = pdf.read_bytes()
    pdf.write_bytes(original + b"modificado")
    with pytest.raises(ValueError, match="PDF"):
        cola.recuperar(cola.instancia)
    pdf.write_bytes(original)
    with pytest.raises(ValueError, match="línea"):
        cola.recuperar("otra")
    nueva._pedir_confirmacion_envio = lambda *a, **kw: False
    nueva.continuar.click()
    assert not workers
    nueva._pedir_confirmacion_envio = lambda *a, **kw: True
    nueva.continuar.click()
    otra = workers.pop().runner
    assert otra.clave == runner.clave
    assert otra.pendientes == runner.pendientes[3:]
    otra.dormir = lambda _: None
    resultado = otra.run()
    nueva._al_terminar(resultado)
    assert gateway.llamadas == 3
    assert ColaLista.cargar(nueva.operador) is None
    assert not nueva.continuar.isEnabled()
    nueva.close()

def test_un_mensaje_por_whatsapp_compartido_y_reinicio(db, tmp_path, monkeypatch):
    from types import SimpleNamespace
    from app.ui import price_list_send_page as ui
    from app.services.price_list_resume import ColaLista
    from app.models.whatsapp import WhatsAppEnvio

    _cliente("Cliente uno", "30100000001", phone="011 15 53088679")
    _cliente("Cliente dos", "30100000002", whatsapp_phone="5491153088679")
    _cliente("Cliente tres", "30100000003", whatsapp_phone="5491153088680")
    app, pagina = _preparar(db, 3, tmp_path)
    pagina._seleccionar_todos()
    pagina.mensaje_input.setPlainText("Hola {cliente}")
    pagina.confirmacion_check.setChecked(True)
    pagina.lote_spin.setValue(1)
    pagina._envios = gateway = _EnviosFalsos()
    workers = []
    pool = SimpleNamespace(start=workers.append)
    monkeypatch.setattr(ui.QThreadPool, "globalInstance", staticmethod(lambda: pool))
    vistas = []
    pagina._pedir_confirmacion_envio = lambda n, total, **kw: vistas.append((n, kw)) or True
    assert "2 mensajes para 3 fichas" in pagina.aviso_texto.text()
    pagina._iniciar_envio()
    assert vistas[0][0] == 2
    assert "Hola equipo" in vistas[0][1]["vista_previa"]
    runner = workers.pop().runner
    assert [p.caption for p in runner.pendientes] == ["Hola equipo", "Hola Cliente tres"]
    cola = ColaLista.cargar(pagina.operador)
    assert len(cola.seleccion) == 2
    assert cola.recuperar(cola.instancia)[0].nombre_para_mensaje == "equipo"
    runner.dormir = lambda _: None
    assert runner.run().detenido_por == "lote_inicial"
    assert gateway.llamadas == 1
    WhatsAppEnvio.update(estado="processing").execute()
    # Una ficha distinta con el mismo WhatsApp también queda excluida.
    otra = pagina.destinatarios[1]
    assert not ui.sin_intentos_previos(cola.config, None, cola.instancia, [otra])
    cola.seleccion.append([otra.client_id, otra.telefono_normalizado])
    assert [d.nombre for d in cola.recuperar(cola.instancia)] == ["Cliente tres"]
    pagina.close()


def test_diurno_guarda_horario_y_excluye_posibles_e_intentos(db, tmp_path, monkeypatch):
    from types import SimpleNamespace
    from app.ui import price_list_send_page as ui
    from app.services.price_list_resume import ColaLista
    from app.models.whatsapp import WhatsAppEnvio

    _cliente("Vendedor A", "30100000001", whatsapp_phone="5491153088679")
    _cliente("Vendedor B", "30100000002", whatsapp_phone="5491153088679")
    _cliente("Posible", "30100000003", phone="011 3511 1221")
    _cliente("Pendiente", "30100000004", whatsapp_phone="5491153088680")
    app, pagina = _preparar(db, 4, tmp_path)
    pagina._seleccionar_todos()
    pagina.diurno.setChecked(True)
    pagina.confirmacion_check.setChecked(True)
    pagina._envios = _EnviosFalsos()
    workers = []
    monkeypatch.setattr(ui.QThreadPool, "globalInstance",
                        staticmethod(lambda: SimpleNamespace(start=workers.append)))
    WhatsAppEnvio.create(tipo_documento="lista_precios", documento_id="lista1-anterior",
                         nombre_archivo="lista1.pdf", external_ref="anterior:999",
                         instance_id="instancia-prueba", destinatario="5491153088679",
                         estado="processing")
    vistas = []
    pagina._pedir_confirmacion_envio = lambda n, total, **kw: vistas.append((n, kw)) or True
    pagina.setAttribute(ui.Qt.WA_DontShowOnScreen)
    pagina.resize(1100, 670)
    pagina.show()
    app.processEvents()
    pagina.grab().save(str(tmp_path / "diurno.png"))
    pagina._iniciar_envio()
    assert vistas[0][0] == 1
    assert "08:00 a 12:00" in vistas[0][1]["vista_previa"]
    runner = workers.pop().runner
    assert runner.horario == ColaLista.cargar(pagina.operador).horario
    assert runner.intervalo == 120 and runner.lote_inicial == 0
    assert [p.telefono for p in runner.pendientes] == ["5491153088680"]
    pagina._soltar_worker()
    pagina.close()
