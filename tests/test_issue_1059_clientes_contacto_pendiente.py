"""Clientes activos con movimiento/saldo y contacto faltante (#1059)."""

from __future__ import annotations

import os
from datetime import date

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


# ------------------------------------------------------------------ helpers


def _transporte(nombre: str):
    from app.models.masters import Carrier, Driver, Truck

    transportista = Carrier.create(name=f"Transportista 1059 {nombre}")
    chofer = Driver.create(
        name=f"Chofer 1059 {nombre}", carrier=transportista, document="1"
    )
    camion = Truck.create(domain=f"CD{nombre}EF", carrier=transportista)
    return transportista, chofer, camion


def _direccion(cliente):
    from app.models.masters import ClientAddress

    direccion = cliente.addresses.first()
    if direccion is None:
        direccion = ClientAddress.create(
            client=cliente,
            address_type="entrega",
            province="Misiones",
            city="Posadas",
            address="Ruta 12",
            is_primary=True,
        )
    return direccion


def _orden(cliente, transporte, numero: int, fecha: date, estado: str):
    from app.models.load_orders import LoadOrder, LoadOrderDestination

    transportista, chofer, camion = transporte
    orden = LoadOrder.create(
        order_number=numero,
        date=fecha,
        client=None,
        delivery_address=None,
        carrier=transportista,
        driver=chofer,
        truck=camion,
        status=estado,
    )
    LoadOrderDestination.create(
        order=orden,
        client=cliente,
        delivery_address=_direccion(cliente),
        sequence=1,
    )
    return orden


def _orden_legacy(cliente, transporte, numero: int, fecha: date, estado: str):
    from app.models.load_orders import LoadOrder

    transportista, chofer, camion = transporte
    return LoadOrder.create(
        order_number=numero,
        date=fecha,
        client=cliente,
        delivery_address=_direccion(cliente),
        carrier=transportista,
        driver=chofer,
        truck=camion,
        status=estado,
    )


def _movimiento(
    cliente,
    total: float,
    *,
    fecha: date | None = None,
    source_ref: str | None = None,
):
    from app.models.accounting import ClientAccountMovement

    return ClientAccountMovement.create(
        client=cliente,
        movement_type=ClientAccountMovement.TYPE_MANUAL_DEBIT,
        description="Movimiento de prueba 1059",
        source_ref=source_ref or f"1059-{cliente.id}-{total}",
        total_amount=total,
        movement_date=fecha or date(2026, 11, 1),
    )


def _cliente(nombre: str, cuit: str, **campos):
    from app.models.masters import Client

    return Client.create(
        name=nombre,
        cuit=cuit,
        iva_condition="RI",
        **campos,
    )


def _usuario(nombre: str, perfil: str = "Administrador"):
    from app.models.security import User, UserProfile

    profile, _ = UserProfile.get_or_create(name=perfil)
    return User.create(
        username=nombre,
        password_hash="x",
        profile=profile,
        active=True,
    )


@pytest.fixture(scope="module")
def app():
    from PyQt5.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


# ----------------------------------------------------------------- servicio


def test_filtro_movimiento_cuenta_corriente_y_ordenes_emitidas_cerradas(db):
    from app.models.load_orders import LoadOrder
    from app.services.whatsapp_contact_service import WhatsAppContactService

    transporte = _transporte("MOV")
    solo_cuenta = _cliente("Solo Cuenta", "30105900001")
    _movimiento(solo_cuenta, 100.0, fecha=date(2026, 11, 2))

    emitida = _cliente("Orden Emitida", "30105900002")
    _orden(emitida, transporte, 10591, date(2026, 11, 3), LoadOrder.STATUS_ISSUED)

    cerrada = _cliente("Orden Cerrada", "30105900003")
    _orden(cerrada, transporte, 10592, date(2026, 11, 4), LoadOrder.STATUS_CLOSED)

    legacy = _cliente("Orden Legacy", "30105900004")
    _orden_legacy(
        legacy, transporte, 10593, date(2026, 11, 5), LoadOrder.STATUS_ISSUED
    )

    borrador = _cliente("Solo Borrador", "30105900005")
    _orden(borrador, transporte, 10594, date(2026, 11, 6), LoadOrder.STATUS_PENDING)

    anulada = _cliente("Solo Anulada", "30105900006")
    _orden(anulada, transporte, 10595, date(2026, 11, 7), LoadOrder.STATUS_ANNULLED)

    sin_movimiento = _cliente("Sin Movimiento", "30105900007")

    inactivo = _cliente("Inactivo Con Movimiento", "30105900008", active=False)
    _movimiento(inactivo, 50.0, fecha=date(2026, 11, 8))

    servicio = WhatsAppContactService("admin1059")
    pendientes = servicio.listar_clientes_pendientes(solo_con_movimiento=True)
    nombres = {p.nombre for p in pendientes}

    assert {
        "Solo Cuenta",
        "Orden Emitida",
        "Orden Cerrada",
        "Orden Legacy",
    } <= nombres
    assert "Solo Borrador" not in nombres
    assert "Solo Anulada" not in nombres
    assert "Sin Movimiento" not in nombres
    # Un cliente inactivo nunca aparece, aunque tenga movimiento.
    assert "Inactivo Con Movimiento" not in nombres

    por_nombre = {p.nombre: p for p in pendientes}
    assert por_nombre["Solo Cuenta"].con_movimiento is True
    assert por_nombre["Solo Cuenta"].ultimo_movimiento == "2026-11-02"
    assert por_nombre["Solo Cuenta"].ultima_orden == ""
    assert por_nombre["Orden Emitida"].con_movimiento is True
    assert por_nombre["Orden Emitida"].ultimo_movimiento == "2026-11-03"

    todos = servicio.listar_clientes_pendientes(solo_con_movimiento=False)
    nombres_todos = {p.nombre for p in todos}
    assert "Sin Movimiento" in nombres_todos
    assert "Solo Borrador" in nombres_todos
    assert "Solo Anulada" in nombres_todos
    assert "Inactivo Con Movimiento" not in nombres_todos


def test_filtro_saldo_suma_y_redondea_excluyendo_cero_y_negativo(db):
    from app.services.whatsapp_contact_service import WhatsAppContactService

    positivo = _cliente("Saldo Positivo", "30105900011")
    _movimiento(positivo, 100.10, source_ref="pos-1")
    _movimiento(positivo, 50.25, source_ref="pos-2")

    cero = _cliente("Saldo Cero", "30105900012")
    _movimiento(cero, 100.0, source_ref="cero-1")
    _movimiento(cero, -100.0, source_ref="cero-2")

    negativo = _cliente("Saldo Negativo", "30105900013")
    _movimiento(negativo, -10.0, source_ref="neg-1")

    sin_mov = _cliente("Sin Saldo", "30105900014")

    servicio = WhatsAppContactService("admin1059")
    pendientes = servicio.listar_clientes_pendientes(
        solo_con_movimiento=False, solo_con_saldo=True
    )
    assert [p.nombre for p in pendientes] == ["Saldo Positivo"]
    assert pendientes[0].saldo == 150.35

    todos = {
        p.nombre: p
        for p in servicio.listar_clientes_pendientes(solo_con_movimiento=False)
    }
    assert todos["Saldo Positivo"].saldo == 150.35
    assert todos["Saldo Cero"].saldo == 0.0
    assert todos["Saldo Negativo"].saldo == -10.0
    assert todos["Sin Saldo"].saldo == 0.0
    # Un cliente sin movimientos queda con saldo cero y sin movimiento.
    assert todos["Sin Saldo"].con_movimiento is False


def test_filtro_falta_tiene_las_cuatro_opciones(db):
    from app.services.whatsapp_contact_service import WhatsAppContactService

    sin_wa_con_tel = _cliente(
        "Sin WhatsApp Con Tel", "30105900021", phone="011 15 53088679"
    )
    con_wa_sin_tel = _cliente(
        "Con WhatsApp Sin Tel", "30105900022", whatsapp_phone="5491153088679"
    )
    sin_ambos = _cliente("Sin Ambos", "30105900023", phone="", whatsapp_phone="")
    con_ambos = _cliente(
        "Con Ambos",
        "30105900024",
        phone="011 4441-2835",
        whatsapp_phone="5491153088679",
    )

    servicio = WhatsAppContactService("admin1059")

    def nombres(falta: str) -> set[str]:
        return {
            p.nombre
            for p in servicio.listar_clientes_pendientes(
                solo_con_movimiento=False, falta=falta
            )
        }

    assert nombres("whatsapp") == {
        sin_wa_con_tel.name,
        sin_ambos.name,
    }
    assert nombres("telefono") == {
        con_wa_sin_tel.name,
        sin_ambos.name,
    }
    assert nombres("telefono_o_whatsapp") == {
        sin_wa_con_tel.name,
        con_wa_sin_tel.name,
        sin_ambos.name,
    }
    assert nombres("ambos") == {sin_ambos.name}

    # Un par completo no entra en ningun filtro de faltantes.
    for falta in ("whatsapp", "telefono", "telefono_o_whatsapp", "ambos"):
        assert con_ambos.name not in nombres(falta)

    with pytest.raises(ValueError):
        servicio.listar_clientes_pendientes(falta="inexistente")


def test_ultimo_movimiento_toma_la_fecha_mas_reciente_entre_cuenta_y_orden(db):
    from app.models.load_orders import LoadOrder
    from app.services.whatsapp_contact_service import WhatsAppContactService

    transporte = _transporte("FECHA")
    cliente = _cliente("Cliente Fechas 1059", "30105900031")
    _movimiento(cliente, 10.0, fecha=date(2026, 11, 20), source_ref="fecha-cta")
    _orden(
        cliente,
        transporte,
        10596,
        date(2026, 11, 1),
        LoadOrder.STATUS_ISSUED,
    )

    pendiente = WhatsAppContactService("admin1059").listar_clientes_pendientes(
        solo_con_movimiento=True
    )[0]
    assert pendiente.ultimo_movimiento == "2026-11-20"
    assert pendiente.ultima_orden == "2026-11-01"
    assert pendiente.con_movimiento is True
    assert pendiente.saldo == 10.0


def test_compatibilidad_con_solo_con_orden(db):
    from app.models.load_orders import LoadOrder
    from app.services.whatsapp_contact_service import WhatsAppContactService

    transporte = _transporte("COMPAT")
    solo_cuenta = _cliente("Cuenta Compat", "30105900041")
    _movimiento(solo_cuenta, 25.0, source_ref="compat-cta")
    con_orden = _cliente("Orden Compat", "30105900042")
    _orden(
        con_orden,
        transporte,
        10597,
        date(2026, 11, 2),
        LoadOrder.STATUS_ISSUED,
    )

    servicio = WhatsAppContactService("admin1059")
    con_orden_estricto = servicio.listar_clientes_pendientes(solo_con_orden=True)
    assert [p.nombre for p in con_orden_estricto] == ["Orden Compat"]

    sin_orden_estricto = servicio.listar_clientes_pendientes(solo_con_orden=False)
    assert {p.nombre for p in sin_orden_estricto} == {
        "Cuenta Compat",
        "Orden Compat",
    }

    default = servicio.listar_clientes_pendientes()
    assert {p.nombre for p in default} == {"Cuenta Compat", "Orden Compat"}


def test_los_agregados_usan_group_by_y_no_una_consulta_por_cliente(db, monkeypatch):
    from app.services.whatsapp_contact_service import WhatsAppContactService

    for indice in range(30):
        cliente = _cliente(
            f"Cliente Agregado {indice:02d}",
            f"30105901{indice:04d}",
        )
        _movimiento(
            cliente,
            10.0 + indice,
            fecha=date(2026, 11, 1),
            source_ref=f"agregado-{indice}",
        )

    original = db.execute_sql
    consultas: list[str] = []

    def contar(sql, *args, **kwargs):
        consultas.append(str(sql))
        return original(sql, *args, **kwargs)

    monkeypatch.setattr(db, "execute_sql", contar)
    pendientes = WhatsAppContactService("admin1059").listar_clientes_pendientes(
        solo_con_movimiento=True
    )
    assert len(pendientes) == 30

    # El numero de consultas no crece con la cantidad de clientes.
    assert len(consultas) <= 8
    movimientos = [
        sql for sql in consultas if "clientaccountmovement" in sql.lower()
    ]
    assert movimientos, "Falta el agregado de la cuenta corriente"
    assert any("group by" in sql.lower() for sql in movimientos)


# -------------------------------------------------------------------- pantalla


def test_pantalla_muestra_filtros_columnas_y_botones(db, app):
    from PyQt5.QtWidgets import QPushButton

    from app.models.load_orders import LoadOrder
    from app.ui.whatsapp_contact_load_dialog import (
        COLUMNA_SALDO,
        COLUMNA_ULTIMO_MOVIMIENTO,
        WhatsAppContactLoadDialog,
    )

    transporte = _transporte("UI")
    cliente = _cliente("Cliente Pantalla 1059", "30105900051")
    _movimiento(
        cliente,
        150.35,
        fecha=date(2026, 11, 15),
        source_ref="ui-cta",
    )
    _orden(
        cliente,
        transporte,
        10598,
        date(2026, 11, 10),
        LoadOrder.STATUS_ISSUED,
    )

    dialogo = WhatsAppContactLoadDialog(current_user="admin1059")

    assert dialogo.only_with_movement.text() == "Con movimiento"
    assert dialogo.only_with_movement.isChecked() is True
    assert dialogo.only_with_balance.text() == "Con saldo"
    assert dialogo.only_with_balance.isChecked() is False
    assert dialogo.falta_combo.count() == 4
    assert [
        dialogo.falta_combo.itemText(i) for i in range(4)
    ] == ["WhatsApp", "Teléfono", "Teléfono o WhatsApp", "Ambos"]
    assert dialogo.falta_combo.currentText() == "WhatsApp"
    assert dialogo.falta_combo.currentData() == "whatsapp"

    encabezados = [
        dialogo.table.horizontalHeaderItem(columna).text()
        for columna in range(dialogo.table.columnCount())
    ]
    assert "Saldo" in encabezados
    assert "Último movimiento" in encabezados
    assert dialogo.table.rowCount() == 1
    assert dialogo.table.item(0, COLUMNA_SALDO).text() == "150.35"
    assert (
        dialogo.table.item(0, COLUMNA_ULTIMO_MOVIMIENTO).text() == "2026-11-15"
    )

    boton_telefono = dialogo.findChild(
        QPushButton, f"whatsappLoadPhoneButton_{cliente.id}"
    )
    boton_whatsapp = dialogo.findChild(
        QPushButton, f"whatsappLoadRowButton_{cliente.id}"
    )
    assert boton_telefono is not None
    assert boton_telefono.text() == "Teléfono"
    assert boton_whatsapp is not None
    assert boton_whatsapp.text() == "WhatsApp"

    # Entra en 1366x768 y en la pantalla grande, con scroll.
    assert dialogo.width() <= 1366
    assert dialogo.height() <= 768
    assert dialogo.maximumHeight() <= 720


def test_columna_cliente_y_botones_de_accion_entran_en_1320(db, app):
    """La columna Cliente conserva al menos 250 px y los botones entran (#1059).

    Antes la columna de acciones usaba ResizeToContents con botones largos y
    ocupaba 541 px, dejando Cliente en 58 px en el tamano por defecto (1320).
    """
    from PyQt5.QtWidgets import QPushButton

    from app.ui.whatsapp_contact_load_dialog import (
        COLUMNA_ACCION,
        COLUMNA_CLIENTE,
        TAMANO_POR_DEFECTO,
        WhatsAppContactLoadDialog,
    )

    cliente = _cliente("Cliente Nombre Largo Legible 1059", "30105900091")
    _movimiento(cliente, 10.0, source_ref="ancho-columna")
    dialogo = WhatsAppContactLoadDialog(current_user="admin1059")
    dialogo.show()
    app.processEvents()
    try:
        assert dialogo.width() == TAMANO_POR_DEFECTO[0] == 1320
        assert dialogo.table.columnWidth(COLUMNA_CLIENTE) >= 250
        assert dialogo.table.rowCount() == 1

        contenedor = dialogo.table.cellWidget(0, COLUMNA_ACCION)
        assert contenedor is not None
        assert contenedor.width() <= dialogo.table.columnWidth(COLUMNA_ACCION)

        boton_telefono = dialogo.findChild(
            QPushButton, f"whatsappLoadPhoneButton_{cliente.id}"
        )
        boton_whatsapp = dialogo.findChild(
            QPushButton, f"whatsappLoadRowButton_{cliente.id}"
        )
        assert boton_telefono is not None
        assert boton_whatsapp is not None
        for boton in (boton_telefono, boton_whatsapp):
            assert boton.isVisible()
            assert boton.width() > 0
            assert boton.geometry().width() <= 110
            assert contenedor.rect().contains(boton.geometry())
    finally:
        dialogo.close()
        app.processEvents()


def test_filtros_de_la_pantalla_recargan_la_grilla(db, app):
    from app.models.load_orders import LoadOrder
    from app.ui.whatsapp_contact_load_dialog import WhatsAppContactLoadDialog

    transporte = _transporte("FILTROS")
    con_movimiento = _cliente("Filtro Movimiento", "30105900061")
    _movimiento(con_movimiento, 50.0, source_ref="filtro-mov")
    solo_orden = _cliente("Filtro Orden", "30105900062")
    _orden(
        solo_orden,
        transporte,
        10599,
        date(2026, 11, 3),
        LoadOrder.STATUS_ISSUED,
    )
    sin_movimiento = _cliente("Filtro Sin Movimiento", "30105900063")

    dialogo = WhatsAppContactLoadDialog(current_user="admin1059")

    def nombres() -> set[str]:
        return {
            dialogo.table.item(fila, 0).text()
            for fila in range(dialogo.table.rowCount())
        }

    assert nombres() == {"Filtro Movimiento", "Filtro Orden"}

    dialogo.only_with_movement.setChecked(False)
    app.processEvents()
    assert nombres() == {
        "Filtro Movimiento",
        "Filtro Orden",
        "Filtro Sin Movimiento",
    }

    dialogo.only_with_balance.setChecked(True)
    app.processEvents()
    assert nombres() == {"Filtro Movimiento"}

    dialogo.only_with_balance.setChecked(False)
    dialogo.only_with_movement.setChecked(True)
    dialogo.falta_combo.setCurrentIndex(
        dialogo.falta_combo.findData("ambos")
    )
    app.processEvents()
    # Los tres clientes tienen ambos contactos vacios.
    assert nombres() == {"Filtro Movimiento", "Filtro Orden"}


def test_boton_cargar_telefono_guarda_actualiza_fila_y_audita(db, app):
    from PyQt5.QtCore import QTimer
    from PyQt5.QtWidgets import QPushButton

    from app.models.audit import AuditLog
    from app.models.masters import Client
    from app.ui.client_phone_edit_dialog import ClientPhoneEditDialog
    from app.ui.whatsapp_contact_load_dialog import (
        COLUMNA_ESTADO,
        COLUMNA_TELEFONO,
        WhatsAppContactLoadDialog,
    )

    usuario = _usuario("admin1059-telefono")
    cliente = _cliente("Cliente Telefono 1059", "30105900071")
    _movimiento(cliente, 10.0, source_ref="tel-cta")

    dialogo = WhatsAppContactLoadDialog(current_user=usuario.username)
    boton = dialogo.findChild(
        QPushButton, f"whatsappLoadPhoneButton_{cliente.id}"
    )
    assert boton is not None

    errores = []

    def revisar() -> None:
        modal = app.activeModalWidget()
        try:
            assert isinstance(modal, ClientPhoneEditDialog)
            modal.phone_input.setText("011 15 53088679")
            modal._guardar()
        except BaseException as exc:  # noqa: BLE001
            errores.append(exc)
        finally:
            if modal is not None and modal.isVisible():
                modal.reject()

    QTimer.singleShot(0, revisar)
    boton.click()
    app.processEvents()
    if errores:
        raise errores[0]

    assert Client.get_by_id(cliente.id).phone == "011 15 53088679"
    assert dialogo.table.item(0, COLUMNA_TELEFONO).text() == "011 15 53088679"
    assert dialogo.table.item(0, COLUMNA_ESTADO).text() == "Celular"
    registro = (
        AuditLog.select()
        .where(AuditLog.record_ref == f"Client:{cliente.id}")
        .order_by(AuditLog.id.desc())
        .first()
    )
    assert registro is not None
    assert registro.action == "actualizar teléfono"


def test_cancelar_el_dialogo_de_telefono_no_escribe_nada(db, app):
    from PyQt5.QtCore import QTimer
    from PyQt5.QtWidgets import QPushButton

    from app.models.audit import AuditLog
    from app.models.masters import Client
    from app.ui.whatsapp_contact_load_dialog import WhatsAppContactLoadDialog

    _usuario("admin1059-cancelar")
    cliente = _cliente("Cliente Cancelar 1059", "30105900072", phone="011 4441-2835")
    _movimiento(cliente, 10.0, source_ref="cancelar-cta")

    dialogo = WhatsAppContactLoadDialog(current_user="admin1059-cancelar")
    boton = dialogo.findChild(
        QPushButton, f"whatsappLoadPhoneButton_{cliente.id}"
    )
    assert boton is not None

    errores = []

    def cancelar() -> None:
        modal = app.activeModalWidget()
        try:
            assert modal is not None
            modal.phone_input.setText("011 15 59133141")
            modal.reject()
        except BaseException as exc:  # noqa: BLE001
            errores.append(exc)

    QTimer.singleShot(0, cancelar)
    boton.click()
    app.processEvents()
    if errores:
        raise errores[0]

    assert Client.get_by_id(cliente.id).phone == "011 4441-2835"
    assert dialogo.table.item(0, 2).text() == "011 4441-2835"
    assert (
        AuditLog.select()
        .where(AuditLog.record_ref == f"Client:{cliente.id}")
        .count()
        == 0
    )


def test_boton_cargar_whatsapp_permite_corregir_un_numero_existente(db, app):
    from PyQt5.QtCore import QTimer
    from PyQt5.QtWidgets import QPushButton

    from app.models.audit import AuditLog
    from app.models.masters import Client
    from app.ui.client_whatsapp_edit_dialog import ClientWhatsappEditDialog
    from app.ui.whatsapp_contact_load_dialog import (
        COLUMNA_WHATSAPP,
        WhatsAppContactLoadDialog,
    )

    usuario = _usuario("admin1059-wa")
    cliente = _cliente(
        "Cliente Corregir WA",
        "30105900073",
        whatsapp_phone="5491153088679",
    )
    _movimiento(cliente, 10.0, source_ref="corregir-wa")

    dialogo = WhatsAppContactLoadDialog(current_user=usuario.username)
    # Falta telefono: el cliente aparece aunque ya tenga WhatsApp cargado.
    dialogo.falta_combo.setCurrentIndex(dialogo.falta_combo.findData("telefono"))
    app.processEvents()
    assert dialogo.table.rowCount() == 1

    boton = dialogo.findChild(
        QPushButton, f"whatsappLoadRowButton_{cliente.id}"
    )
    assert boton is not None
    assert boton.isEnabled() is True

    errores = []

    def revisar() -> None:
        modal = app.activeModalWidget()
        try:
            assert isinstance(modal, ClientWhatsappEditDialog)
            modal.whatsapp_input.setText("011 15 59133141")
            modal._guardar()
        except BaseException as exc:  # noqa: BLE001
            errores.append(exc)
        finally:
            if modal is not None and modal.isVisible():
                modal.reject()

    QTimer.singleShot(0, revisar)
    boton.click()
    app.processEvents()
    if errores:
        raise errores[0]

    assert Client.get_by_id(cliente.id).whatsapp_phone == "5491159133141"
    assert dialogo.table.item(0, COLUMNA_WHATSAPP).text() == "5491159133141"
    registro = (
        AuditLog.select()
        .where(AuditLog.record_ref == f"Client:{cliente.id}")
        .order_by(AuditLog.id.desc())
        .first()
    )
    assert registro is not None
    assert registro.action == "actualizar WhatsApp"


def test_cliente_borrado_avisa_al_cargar_telefono(db, app, monkeypatch):
    from PyQt5.QtWidgets import QMessageBox, QPushButton

    from app.models.masters import Client
    from app.ui.whatsapp_contact_load_dialog import WhatsAppContactLoadDialog

    cliente = _cliente("Cliente Borrado 1059", "30105900081")
    _movimiento(cliente, 10.0, source_ref="borrado-cta")

    dialogo = WhatsAppContactLoadDialog(current_user="admin1059")
    boton = dialogo.findChild(
        QPushButton, f"whatsappLoadPhoneButton_{cliente.id}"
    )
    assert boton is not None

    avisos = []
    monkeypatch.setattr(
        QMessageBox, "warning", lambda *args, **kwargs: avisos.append(args[2])
    )

    Client.delete().where(Client.id == cliente.id).execute()
    boton.click()
    app.processEvents()

    assert avisos, "El operador tiene que enterarse de que el cliente ya no esta"
    assert dialogo.table.rowCount() == 1


# ------------------------------------------------------------ Clientes -> boton


def test_boton_pendientes_en_clientes_respeta_permiso_y_abre_la_pantalla(db, app):
    from PyQt5.QtCore import QTimer
    from PyQt5.QtWidgets import QPushButton

    from app.services.permission_service import PermissionService
    from app.ui.master_abm import build_client_abm_page
    from app.ui.whatsapp_contact_load_dialog import WhatsAppContactLoadDialog

    PermissionService().seed_defaults()
    admin = _usuario("admin1059-clientes", "Administrador")
    viewer = _usuario("viewer1059-clientes", "Solo consulta")

    pagina_admin = build_client_abm_page(
        user=admin,
        current_user=admin.username,
        view_ledger_callback=lambda _client: None,
    )
    app.processEvents()
    boton_admin = pagina_admin.findChild(
        QPushButton, "clientPendingContactsButton"
    )
    assert boton_admin is not None
    assert boton_admin.text() == "Contactos pendientes"
    assert boton_admin.isEnabled() is True
    assert boton_admin.toolTip()

    pagina_viewer = build_client_abm_page(
        user=viewer,
        current_user=viewer.username,
        view_ledger_callback=lambda _client: None,
    )
    app.processEvents()
    boton_viewer = pagina_viewer.findChild(
        QPushButton, "clientPendingContactsButton"
    )
    assert boton_viewer is not None
    assert boton_viewer.isEnabled() is False

    errores = []

    def revisar() -> None:
        modal = app.activeModalWidget()
        try:
            assert isinstance(modal, WhatsAppContactLoadDialog)
        except BaseException as exc:  # noqa: BLE001
            errores.append(exc)
        finally:
            if modal is not None and modal.isVisible():
                modal.reject()

    QTimer.singleShot(0, revisar)
    boton_admin.click()
    app.processEvents()
    if errores:
        raise errores[0]


def test_boton_contactos_pendientes_entra_en_1366_px(db, app):
    """El boton de contactos pendientes queda visible a 1366x768 (#1059).

    La fila de acciones de Clientes ya desbordaba a ese ancho (#925), por eso
    el boton va en su propia fila debajo y su borde derecho tiene que quedar
    dentro de la ventana y del area visible de la pantalla Clientes.
    """
    from PyQt5.QtWidgets import QPushButton

    from app.services.permission_service import PermissionService
    from app.ui.desktop_app import FemagDesktopWindow

    PermissionService().seed_defaults()
    admin = _usuario("admin1059-ancho", "Administrador")
    ventana = FemagDesktopWindow(user=admin, demo_mode=True)
    ventana.setFixedSize(1366, 768)
    ventana.show()
    ventana.stack.setCurrentIndex(ventana._route_indexes["clients"])
    app.processEvents()
    app.processEvents()
    try:
        assert ventana.width() == 1366
        pagina = ventana.stack.currentWidget()
        boton = pagina.findChild(QPushButton, "clientPendingContactsButton")
        assert boton is not None
        assert boton.isVisible()
        assert boton.width() > 0
        assert not boton.visibleRegion().isEmpty()

        izquierda = boton.mapTo(ventana, boton.rect().topLeft()).x()
        derecha = boton.mapTo(ventana, boton.rect().topRight()).x()
        assert izquierda >= 0
        assert derecha <= ventana.width()

        derecha_en_stack = boton.mapTo(
            ventana.stack, boton.rect().topRight()
        ).x()
        assert derecha_en_stack <= ventana.stack.width()

        editar = pagina.findChild(QPushButton, "editClientButton")
        assert editar is not None
        boton_y = boton.mapTo(pagina, boton.rect().topLeft()).y()
        editar_y = editar.mapTo(pagina, editar.rect().topLeft()).y()
        assert boton_y > editar_y
    finally:
        ventana.close()
        app.processEvents()
