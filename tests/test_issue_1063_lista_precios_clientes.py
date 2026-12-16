"""Lista de precios 1 a 4 desde Cargar WhatsApp de clientes (#1063)."""

from __future__ import annotations

import os
from datetime import date

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


# ------------------------------------------------------------------ helpers


def _cliente(nombre: str, cuit: str, **campos):
    from app.models.masters import Client

    return Client.create(
        name=nombre,
        cuit=cuit,
        iva_condition="RI",
        **campos,
    )


def _movimiento(cliente, total: float, *, fecha: date | None = None):
    from app.models.accounting import ClientAccountMovement

    return ClientAccountMovement.create(
        client=cliente,
        movement_type=ClientAccountMovement.TYPE_MANUAL_DEBIT,
        description="Movimiento ficticio 1063",
        source_ref=f"1063-{cliente.id}-{total}",
        total_amount=total,
        movement_date=fecha or date(2026, 12, 1),
    )


def _auditorias(cliente):
    from app.models.audit import AuditLog

    return list(
        AuditLog.select()
        .where(AuditLog.record_ref == f"Client:{cliente.id}")
        .order_by(AuditLog.id)
    )


@pytest.fixture(scope="module")
def app():
    from PyQt5.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


# ----------------------------------------------------------------- servicio


def test_servicio_guarda_solo_la_lista_y_audita(db):
    from app.models.masters import Client
    from app.services.client_service import ClientService

    cliente = _cliente(
        "Cliente Lista Servicio",
        "30106300001",
        phone="011 4441-2835",
        whatsapp_phone="5491153088679",
        lista_precios=1,
    )
    vecino = _cliente("Cliente Vecino Lista", "30106300002", lista_precios=3)

    servicio = ClientService("admin1063")
    actualizado = servicio.set_price_list(cliente, 4)

    assert actualizado.lista_precios == 4
    guardado = Client.get_by_id(cliente.id)
    assert guardado.lista_precios == 4
    assert guardado.phone == "011 4441-2835"
    assert guardado.whatsapp_phone == "5491153088679"
    assert guardado.name == "Cliente Lista Servicio"
    # Aislado: el otro cliente no se toca.
    assert Client.get_by_id(vecino.id).lista_precios == 3

    auditorias = _auditorias(cliente)
    assert len(auditorias) == 1
    registro = auditorias[0]
    assert registro.user == "admin1063"
    assert registro.module == "Clientes"
    assert registro.action == "actualizar lista de precios"
    assert registro.old_value == {"lista_precios": 1}
    assert registro.new_value == {"lista_precios": 4}

    # Guardar la misma lista no escribe ni audita de nuevo.
    servicio.set_price_list(cliente, 4)
    assert len(_auditorias(cliente)) == 1


@pytest.mark.parametrize("invalida", [0, 5, -1, "x", None, True, 2.5, ""])
def test_servicio_rechaza_lista_invalida_sin_tocar_la_base(db, invalida):
    from app.models.masters import Client
    from app.services.client_service import ClientService

    cliente = _cliente("Cliente Lista Invalida", "30106300011", lista_precios=2)

    with pytest.raises(ValueError, match="1, 2, 3 o 4"):
        ClientService("admin1063").set_price_list(cliente, invalida)

    assert Client.get_by_id(cliente.id).lista_precios == 2
    assert _auditorias(cliente) == []


def test_listar_pendientes_incluye_la_lista_actual(db):
    from app.services.whatsapp_contact_service import WhatsAppContactService

    cliente = _cliente("Cliente Pendiente Lista", "30106300021", lista_precios=3)
    _movimiento(cliente, 25.0)

    pendientes = WhatsAppContactService("admin1063").listar_clientes_pendientes(
        solo_con_movimiento=True
    )
    assert [p.nombre for p in pendientes] == ["Cliente Pendiente Lista"]
    assert pendientes[0].lista_precios == 3


# ------------------------------------------------------------------ pantalla


def test_pantalla_muestra_lista_y_combo_con_opciones_1_a_4(db, app):
    from PyQt5.QtWidgets import QComboBox

    from app.ui.whatsapp_contact_load_dialog import (
        COLUMNA_LISTA,
        WhatsAppContactLoadDialog,
    )

    cliente = _cliente("Cliente Pantalla Lista", "30106300031", lista_precios=2)
    _movimiento(cliente, 10.0)

    dialogo = WhatsAppContactLoadDialog(current_user="admin1063")
    encabezados = [
        dialogo.table.horizontalHeaderItem(columna).text()
        for columna in range(dialogo.table.columnCount())
    ]
    assert "Lista" in encabezados

    combo = dialogo.table.cellWidget(0, COLUMNA_LISTA)
    assert isinstance(combo, QComboBox)
    assert combo.objectName() == f"whatsappLoadPriceListCombo_{cliente.id}"
    assert [combo.itemText(i) for i in range(combo.count())] == [
        "Lista 1",
        "Lista 2",
        "Lista 3",
        "Lista 4",
    ]
    assert combo.currentData() == 2
    dialogo.close()


def test_cambiar_lista_confirma_persiste_refleja_y_mantiene_resto(db, app, monkeypatch):
    from PyQt5.QtWidgets import QLabel, QMessageBox

    from app.models.masters import Client
    from app.ui.master_detail_dialogs import ClientDetailDialog
    from app.ui.whatsapp_contact_load_dialog import (
        COLUMNA_LISTA,
        WhatsAppContactLoadDialog,
    )

    primero = _cliente(
        "Cliente Confirmar Lista",
        "30106300041",
        phone="011 4441-2835",
        whatsapp_phone="",
        lista_precios=1,
    )
    segundo = _cliente(
        "Cliente Segundo Lista",
        "30106300042",
        phone="",
        whatsapp_phone="",
        lista_precios=2,
    )
    _movimiento(primero, 10.0, fecha=date(2026, 12, 2))
    _movimiento(segundo, 10.0, fecha=date(2026, 12, 1))

    dialogo = WhatsAppContactLoadDialog(current_user="admin1063")
    dialogo.show()
    app.processEvents()
    try:
        assert dialogo.table.rowCount() == 2
        nombres_antes = [
            dialogo.table.item(fila, 0).text()
            for fila in range(dialogo.table.rowCount())
        ]
        assert nombres_antes == [
            "Cliente Confirmar Lista",
            "Cliente Segundo Lista",
        ]
        estado_antes = dialogo.status_label.text()
        filtros_antes = (
            dialogo.only_with_movement.isChecked(),
            dialogo.only_with_balance.isChecked(),
            dialogo.falta_combo.currentData(),
        )

        preguntas = []

        def confirmar(*args, **kwargs):
            preguntas.append(args)
            return QMessageBox.Yes

        monkeypatch.setattr(QMessageBox, "question", confirmar)

        combo_primero = dialogo.findChild(
            type(dialogo.table.cellWidget(0, COLUMNA_LISTA)),
            f"whatsappLoadPriceListCombo_{primero.id}",
        )
        combo_segundo = dialogo.findChild(
            type(dialogo.table.cellWidget(0, COLUMNA_LISTA)),
            f"whatsappLoadPriceListCombo_{segundo.id}",
        )
        assert combo_primero.currentData() == 1
        assert combo_segundo.currentData() == 2

        combo_primero.setCurrentIndex(combo_primero.findData(3))
        app.processEvents()

        assert preguntas, "Tiene que pedir confirmacion"
        texto = preguntas[0][2]
        assert "Cliente Confirmar Lista" in texto
        assert "1" in texto and "3" in texto

        guardado = Client.get_by_id(primero.id)
        assert guardado.lista_precios == 3
        assert guardado.phone == "011 4441-2835"
        assert guardado.whatsapp_phone == ""
        # Aislado: el otro cliente y su fila no cambian.
        assert Client.get_by_id(segundo.id).lista_precios == 2
        assert combo_segundo.currentData() == 2
        assert combo_primero.currentData() == 3

        # Se mantienen posicion, filtros y contadores de contactos.
        assert [
            dialogo.table.item(fila, 0).text()
            for fila in range(dialogo.table.rowCount())
        ] == nombres_antes
        assert dialogo.status_label.text() == estado_antes
        assert (
            dialogo.only_with_movement.isChecked(),
            dialogo.only_with_balance.isChecked(),
            dialogo.falta_combo.currentData(),
        ) == filtros_antes

        auditorias = _auditorias(primero)
        assert len(auditorias) == 1
        assert auditorias[0].action == "actualizar lista de precios"
        assert auditorias[0].old_value == {"lista_precios": 1}
        assert auditorias[0].new_value == {"lista_precios": 3}

        # Al recargar sigue la lista nueva.
        dialogo.refresh_button.click()
        app.processEvents()
        combo_recargado = dialogo.findChild(
            type(combo_primero),
            f"whatsappLoadPriceListCombo_{primero.id}",
        )
        assert combo_recargado.currentData() == 3

        # Y en la ficha del cliente tambien.
        ficha = ClientDetailDialog(current_user="admin1063", record_id=primero.id)
        assert ficha.findChild(QLabel, "clientDetailPriceListValue").text() == "Lista 3"
        ficha.close()
    finally:
        dialogo.close()
        app.processEvents()


def test_cancelar_confirmacion_conserva_lista_y_combo(db, app, monkeypatch):
    from PyQt5.QtWidgets import QComboBox, QMessageBox

    from app.models.masters import Client
    from app.ui.whatsapp_contact_load_dialog import (
        COLUMNA_LISTA,
        WhatsAppContactLoadDialog,
    )

    cliente = _cliente("Cliente Cancelar Lista", "30106300051", lista_precios=2)
    _movimiento(cliente, 10.0)
    dialogo = WhatsAppContactLoadDialog(current_user="admin1063")
    combo = dialogo.table.cellWidget(0, COLUMNA_LISTA)
    assert isinstance(combo, QComboBox)

    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.No)

    combo.setCurrentIndex(combo.findData(4))
    app.processEvents()

    assert Client.get_by_id(cliente.id).lista_precios == 2
    assert combo.currentData() == 2
    assert _auditorias(cliente) == []
    dialogo.close()


def test_error_al_guardar_conserva_lista_e_informa(db, app, monkeypatch):
    from PyQt5.QtWidgets import QMessageBox

    from app.models.masters import Client
    from app.services.client_service import ClientService
    from app.ui.whatsapp_contact_load_dialog import (
        COLUMNA_LISTA,
        WhatsAppContactLoadDialog,
    )

    cliente = _cliente("Cliente Error Lista", "30106300061", lista_precios=1)
    _movimiento(cliente, 10.0)
    dialogo = WhatsAppContactLoadDialog(current_user="admin1063")
    combo = dialogo.table.cellWidget(0, COLUMNA_LISTA)

    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    avisos = []
    monkeypatch.setattr(
        QMessageBox, "warning", lambda *args, **kwargs: avisos.append(args[2])
    )

    def fallar(self, client, lista_precios):
        raise RuntimeError("base no disponible")

    monkeypatch.setattr(ClientService, "set_price_list", fallar)

    combo.setCurrentIndex(combo.findData(4))
    app.processEvents()

    assert Client.get_by_id(cliente.id).lista_precios == 1
    assert combo.currentData() == 1
    assert avisos, "El operador tiene que ver el error"
    assert "base no disponible" in avisos[0]
    assert _auditorias(cliente) == []
    dialogo.close()


def test_cambio_en_fila_con_filtro_aplica_al_cliente_correcto(db, app, monkeypatch):
    from PyQt5.QtWidgets import QComboBox, QMessageBox

    from app.models.masters import Client
    from app.ui.whatsapp_contact_load_dialog import (
        COLUMNA_LISTA,
        WhatsAppContactLoadDialog,
    )

    visible = _cliente("Cliente Filtro Visible", "30106300071", lista_precios=1)
    _movimiento(visible, 100.0, fecha=date(2026, 12, 2))
    oculto = _cliente("Cliente Filtro Oculto", "30106300072", lista_precios=1)
    _movimiento(oculto, -50.0, fecha=date(2026, 12, 1))
    sin_movimiento = _cliente(
        "Cliente Filtro Sin Mov", "30106300073", lista_precios=1
    )

    dialogo = WhatsAppContactLoadDialog(current_user="admin1063")
    assert dialogo.table.rowCount() == 2
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)

    # Cambia un filtro: se recarga la grilla y queda solo el primero.
    dialogo.only_with_balance.setChecked(True)
    app.processEvents()
    assert dialogo.table.rowCount() == 1
    assert dialogo.table.item(0, 0).text() == "Cliente Filtro Visible"

    fila_visible = dialogo._fila_de(visible.id)
    assert fila_visible is not None
    combo_visible = dialogo.table.cellWidget(fila_visible, COLUMNA_LISTA)
    assert isinstance(combo_visible, QComboBox)
    assert combo_visible.objectName() == f"whatsappLoadPriceListCombo_{visible.id}"
    combo_visible.setCurrentIndex(combo_visible.findData(3))
    app.processEvents()
    assert Client.get_by_id(visible.id).lista_precios == 3
    assert Client.get_by_id(oculto.id).lista_precios == 1

    # Al aflojar el filtro la fila cambia de lugar; el combo de cada cliente
    # tiene que seguir apuntando a su propio client_id.
    dialogo.only_with_balance.setChecked(False)
    app.processEvents()
    assert dialogo.table.rowCount() == 2
    fila_oculto = dialogo._fila_de(oculto.id)
    assert fila_oculto is not None
    combo_oculto = dialogo.table.cellWidget(fila_oculto, COLUMNA_LISTA)
    assert isinstance(combo_oculto, QComboBox)
    assert combo_oculto.objectName() == f"whatsappLoadPriceListCombo_{oculto.id}"

    combo_oculto.setCurrentIndex(combo_oculto.findData(4))
    app.processEvents()

    assert Client.get_by_id(oculto.id).lista_precios == 4
    assert Client.get_by_id(visible.id).lista_precios == 3
    assert Client.get_by_id(sin_movimiento.id).lista_precios == 1
    dialogo.close()


def test_pantalla_con_lista_entra_y_se_lee_en_1366(db, app):
    from PyQt5.QtWidgets import QComboBox, QPushButton

    from app.ui.whatsapp_contact_load_dialog import (
        COLUMNA_ACCION,
        COLUMNA_CLIENTE,
        COLUMNA_LISTA,
        WhatsAppContactLoadDialog,
    )

    cliente = _cliente(
        "Cliente Nombre Largo Lista Legible 1063", "30106300081", lista_precios=2
    )
    _movimiento(cliente, 10.0)

    dialogo = WhatsAppContactLoadDialog(current_user="admin1063")
    dialogo.setFixedSize(1366, 768)
    dialogo.show()
    app.processEvents()
    try:
        assert dialogo.width() == 1366
        assert dialogo.table.columnWidth(COLUMNA_CLIENTE) >= 250
        combo = dialogo.table.cellWidget(0, COLUMNA_LISTA)
        assert isinstance(combo, QComboBox)
        assert combo.isVisible()
        assert combo.width() > 0
        assert combo.width() <= dialogo.table.columnWidth(COLUMNA_LISTA)
        assert combo.mapTo(
            dialogo.table.viewport(), combo.rect().topLeft()
        ).x() >= 0

        contenedor = dialogo.table.cellWidget(0, COLUMNA_ACCION)
        assert contenedor is not None
        for object_name in (
            f"whatsappLoadPhoneButton_{cliente.id}",
            f"whatsappLoadRowButton_{cliente.id}",
        ):
            boton = dialogo.findChild(QPushButton, object_name)
            assert boton is not None
            assert boton.isVisible()
            assert contenedor.rect().contains(boton.geometry())
    finally:
        dialogo.close()
        app.processEvents()
