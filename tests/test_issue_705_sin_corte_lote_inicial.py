"""Sin corte cada 20 por defecto: la cola de lista de precios envía todo (#705)."""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _movimiento(cliente, total=100.0):
    from datetime import date

    from app.models.accounting import ClientAccountMovement

    return ClientAccountMovement.create(
        client=cliente,
        movement_type=ClientAccountMovement.TYPE_MANUAL_DEBIT,
        description="Movimiento de prueba 705",
        source_ref=f"705-sin-corte-{cliente.id}",
        total_amount=total,
        movement_date=date(2026, 12, 1),
    )


def _cliente(nombre, cuit, telefono):
    from app.models.masters import Client

    cliente = Client.create(
        name=nombre,
        cuit=cuit,
        iva_condition="RI",
        phone=telefono,
        lista_precios=1,
    )
    _movimiento(cliente)
    return cliente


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


def _pagina():
    from PyQt5.QtWidgets import QApplication

    from app.ui.price_list_send_page import PriceListSendPage

    app = QApplication.instance() or QApplication([])
    pagina = PriceListSendPage(user=None, current_user="prueba-705")
    app.processEvents()
    return app, pagina


def test_pantalla_arranca_sin_corte_por_defecto(db):
    app, pagina = _pagina()
    try:
        assert pagina.lote_spin.value() == 0
        etiquetas = [
            etiqueta.text()
            for etiqueta in pagina.findChildren(type(pagina.resumen_label))
            if etiqueta.text()
        ]
        assert any("sin corte" in texto for texto in etiquetas)
    finally:
        pagina.close()
        app.processEvents()


def test_envio_por_defecto_pasa_lote_cero_al_motor(db, tmp_path, monkeypatch):
    from PyQt5.QtWidgets import QApplication

    from app.ui import price_list_send_page as ui

    _cliente("Cliente 0001", "30705000001", "011 15 53080001")
    _cliente("Cliente 0002", "30705000002", "011 15 53080002")
    app, pagina = _pagina()
    try:
        pdf = tmp_path / "lista1.pdf"
        pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")
        pagina.pdf_input.setText(str(pdf))
        pagina._calcular_destinatarios()
        app.processEvents()
        assert "2 seleccionados de 2 disponibles" in pagina.contadores_label.text()

        pagina._envios = _EnviosFalsos()
        pagina._envios_error = ""
        pagina.confirmacion_check.setChecked(True)
        llamadas = []

        def fake_worker(pendientes, *, lote_inicial, excluir_enviados=True):
            llamadas.append(lote_inicial)
            pagina.worker = type("W", (), {"runner": type("R", (), {"pausado": False})()})()

        pagina._iniciar_worker = fake_worker
        pagina._pedir_confirmacion_envio = lambda *a, **kw: True
        pagina._iniciar_envio()

        assert llamadas == [0]
    finally:
        pagina.worker = None
        pagina.close()
        app.processEvents()


def test_runner_por_defecto_no_corta_la_cola(db, tmp_path):
    from app.services.price_list_send_service import Pendiente, PriceListCampaignRunner

    pdf = tmp_path / "lista1.pdf"
    pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")
    pendientes = [
        Pendiente(
            client_id=indice,
            nombre=f"Cliente {indice}",
            telefono=f"5491153088{indice:03d}",
            caption="Hola, adjuntamos la lista de precios.",
        )
        for indice in range(1, 26)
    ]
    envios = _EnviosFalsos()
    runner = PriceListCampaignRunner(
        clave="lista1-lista1-20261231-0900",
        pdf_path=pdf,
        pendientes=pendientes,
        usuario=None,
        envios=envios,
        instance_id="instancia-prueba",
        intervalo=0.0,
        dormir=lambda _: None,
    )

    resultado = runner.run()

    assert runner.lote_inicial == 0
    assert resultado.enviados == 25
    assert resultado.detenido_por == ""
    assert len(envios.enviados) == 25
