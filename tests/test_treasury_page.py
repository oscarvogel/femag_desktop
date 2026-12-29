"""Tests de la pantalla "Tesorería" (#1042)."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import date
from decimal import Decimal

import pytest

_QT_APP = None


def _app():
    global _QT_APP
    from PyQt5.QtWidgets import QApplication

    _QT_APP = QApplication.instance() or QApplication([])
    return _QT_APP


def _user(username, profile):
    from app.services.auth_service import AuthService

    return AuthService().create_user(username, "clave", profile)


def _servicio(user="admin"):
    from app.services.treasury_service import TreasuryService

    return TreasuryService(user)


def _stub_save_dialog(saved_attr, values):
    """Reemplaza un dialogo modal por uno que confirma y guarda ``values``."""
    from PyQt5.QtWidgets import QDialog

    class StubDialog:
        def __init__(self, **kwargs):
            self.save_callback = kwargs.get("save_callback")
            setattr(self, saved_attr, None)

        def exec_(self):
            setattr(self, saved_attr, self.save_callback(values))
            return QDialog.Accepted

    return StubDialog


def _stub_reason_dialog(reason="Motivo de prueba"):
    """Reemplaza el modal de motivo por uno que confirma con un texto."""
    from PyQt5.QtWidgets import QDialog

    class StubReasonDialog:
        def __init__(self, **kwargs):
            pass

        def exec_(self):
            return QDialog.Accepted

        def reason(self):
            return reason

    return StubReasonDialog


@pytest.fixture()
def datos(db):
    from app.models.treasury import CashAccount, CashMovement
    from app.services.permission_service import PermissionService

    PermissionService().seed_defaults()
    service = _servicio("admin")
    caja = service.create_account(
        name="Caja 1",
        kind=CashAccount.KIND_CASH,
        opening_balance="1000.00",
        opening_date=date(2026, 1, 1),
    )
    banco = service.create_account(
        name="Banco",
        kind=CashAccount.KIND_BANK,
        opening_balance="500.00",
        opening_date=date(2026, 1, 1),
    )
    service.register_movement(
        account=caja,
        movement_date=date(2026, 1, 5),
        direction=CashMovement.DIRECTION_IN,
        amount="200.00",
        concept="Venta",
        detail="Ticket 1",
    )
    service.register_movement(
        account=caja,
        movement_date=date(2026, 1, 6),
        direction=CashMovement.DIRECTION_OUT,
        amount="50.00",
        concept="Gasto",
        detail="Luz",
    )
    service.register_movement(
        account=caja,
        movement_date=date(2026, 1, 10),
        direction=CashMovement.DIRECTION_IN,
        amount="300.00",
        concept="Cobranza",
        detail="Cliente",
    )
    return {"caja": caja, "banco": banco, "service": service}


def test_la_grilla_muestra_las_cuentas_y_el_saldo_actual(datos):
    from app.ui.treasury_page import TreasuryPage

    _app()
    admin = _user("admin_tesoreria", "Administrador")
    page = TreasuryPage(user=admin, current_username=admin.username)

    assert page.accounts_table.rowCount() == 2
    assert page.accounts_table.item(0, 0).text() == "Caja 1"
    assert page.accounts_table.item(0, 1).text() == "Caja"
    assert page.accounts_table.item(0, 2).text() == "ARS"
    assert page.accounts_table.item(0, 3).text() == "1.000,00"
    assert page.accounts_table.item(0, 4).text() == "01/01/2026"
    assert page.accounts_table.item(0, 5).text() == "1.450,00"
    assert page.accounts_table.item(0, 6).text() == "Sí"
    assert page.accounts_table.item(1, 1).text() == "Banco"
    assert page.accounts_table.item(1, 5).text() == "500,00"
    assert page.empty_label.isHidden()
    page.close()


def test_al_seleccionar_la_cuenta_se_cargan_los_movimientos_con_saldo_corrido(datos):
    from app.ui.treasury_page import TreasuryPage

    _app()
    admin = _user("admin_movimientos", "Administrador")
    page = TreasuryPage(user=admin, current_username=admin.username)

    assert page.movements_title.text() == "Movimientos de Caja 1"
    assert page.movements_table.rowCount() == 3
    assert [
        page.movements_table.item(row, 5).text() for row in range(3)
    ] == ["1.200,00", "1.150,00", "1.450,00"]
    assert [
        page.movements_table.item(row, 3).text() for row in range(3)
    ] == ["Ingreso", "Egreso", "Ingreso"]

    page._select_account(datos["banco"].id)
    page._load_movements()
    assert page.movements_title.text() == "Movimientos de Banco"
    assert page.movements_table.rowCount() == 0
    page.close()


def test_filtro_por_fecha_calcula_el_corrido_desde_el_dia_anterior(datos):
    from PyQt5.QtCore import QDate

    from app.ui.treasury_page import TreasuryPage

    _app()
    admin = _user("admin_fechas", "Administrador")
    page = TreasuryPage(user=admin, current_username=admin.username)

    page.date_filter_check.setChecked(True)
    page.date_from.setDate(QDate(2026, 1, 6))
    page.date_to.setDate(QDate(2026, 1, 10))
    page.refresh_movements()

    assert page.movements_table.rowCount() == 2
    assert page.movements_table.item(0, 0).text() == "06/01/2026"
    assert page.movements_table.item(0, 5).text() == "1.150,00"
    assert page.movements_table.item(1, 5).text() == "1.450,00"
    page.close()


def test_filtro_por_texto_oculta_renglones_sin_falsear_el_saldo(datos):
    from app.ui.treasury_page import TreasuryPage

    _app()
    admin = _user("admin_texto", "Administrador")
    page = TreasuryPage(user=admin, current_username=admin.username)

    page.search_input.setText("Luz")
    page.consult_button.click()

    assert page.movements_table.rowCount() == 1
    assert page.movements_table.item(0, 1).text() == "Gasto"
    assert page.movements_table.item(0, 2).text() == "Luz"
    # El saldo incluye el ingreso anterior aunque el filtro lo oculte.
    assert page.movements_table.item(0, 5).text() == "1.150,00"

    page.clear_filters()
    assert page.movements_table.rowCount() == 3
    assert page.search_input.text() == ""
    page.close()


def test_sin_permiso_de_alta_o_edicion_los_botones_se_deshabilitan(datos):
    from app.ui.treasury_page import TreasuryPage

    _app()
    consulta = _user("consulta_tesoreria", "Solo consulta")
    page = TreasuryPage(user=consulta, current_username=consulta.username)

    assert page.accounts_table.rowCount() == 2
    assert not page.new_account_button.isEnabled()
    assert "permiso" in page.new_account_button.toolTip()
    assert not page.edit_account_button.isEnabled()
    assert not page.seed_button.isVisible()

    admin = _user("admin_botones", "Administrador")
    page.user = admin
    page._select_account(datos["caja"].id)
    page._sync_actions()
    assert page.new_account_button.isEnabled()
    assert page.edit_account_button.isEnabled()
    page.close()


def test_gerencia_y_secretaria_pueden_ver_la_pantalla(db):
    from app.services.treasury_service import can_view_treasury
    from app.ui.treasury_page import TreasuryPage

    _app()
    from app.services.permission_service import PermissionService

    PermissionService().seed_defaults()
    for perfil, username in (
        ("Gerencia", "gerencia_tesoreria"),
        ("Secretaría", "secretaria_tesoreria"),
        ("Solo consulta", "consulta_ver_tesoreria"),
    ):
        user = _user(username, perfil)
        assert can_view_treasury(user)
        page = TreasuryPage(user=user, current_username=user.username)
        assert page.accounts_table.rowCount() == 0
        page.close()


def test_sin_cuentas_ofrece_crear_las_iniciales(db):
    from app.services.permission_service import PermissionService
    from app.ui.treasury_page import TreasuryPage

    _app()
    PermissionService().seed_defaults()
    admin = _user("admin_iniciales", "Administrador")
    page = TreasuryPage(user=admin, current_username=admin.username)

    assert page.accounts_table.rowCount() == 0
    assert not page.empty_label.isHidden()
    assert not page.seed_button.isHidden()
    assert "No hay cuentas" in page.empty_label.text()

    page.seed_default_accounts()

    assert page.accounts_table.rowCount() == 3
    assert [
        page.accounts_table.item(row, 0).text() for row in range(3)
    ] == ["Caja 1", "Caja 2", "Otros/Cheques"]
    assert page.empty_label.isHidden()
    page.close()


def test_el_menu_de_finanzas_ofrece_tesoreria_y_navega_a_la_ruta(db):
    from app.services.menu_service import REAL_MODULES
    from app.services.permission_service import PermissionService
    from app.ui.menu import build_sidebar_tree_spec

    PermissionService().seed_defaults()
    admin = _user("admin_menu_tesoreria", "Administrador")
    principal = build_sidebar_tree_spec(admin).sections[0]
    finanzas = next(item for item in principal.items if item.title == "Finanzas")
    item = next(child for child in finanzas.children if child.title == "Tesorería")

    assert item.route_key == "treasury"
    assert item.placeholder is False
    assert REAL_MODULES["Tesorería"] == "treasury"

    gerencia = _user("gerencia_menu_tesoreria", "Gerencia")
    principal = build_sidebar_tree_spec(gerencia).sections[0]
    finanzas = next(item for item in principal.items if item.title == "Finanzas")
    assert [child.title for child in finanzas.children] == [
        "Tesorería",
        "Vencimientos de cobranzas",
    ]


def test_desktop_registra_la_pantalla_de_tesoreria(db):
    from app.models.security import User, UserProfile
    from app.services.permission_service import PermissionService
    from app.ui.desktop_app import FemagDesktopWindow
    from app.ui.treasury_page import TreasuryPage

    _app()
    PermissionService().seed_defaults()
    profile = UserProfile.get(UserProfile.name == "Administrador")
    user = User.create(
        username="admin_tesoreria_route", password_hash="x", profile=profile
    )
    window = FemagDesktopWindow(user=user, demo_mode=True)

    assert "treasury" in window._route_indexes
    page = window.stack.widget(window._route_indexes["treasury"])
    assert isinstance(page, TreasuryPage)
    window.close()


# ----------------------------------------------------------------------
# Operaciones desde la pantalla (#1042)
# ----------------------------------------------------------------------
def test_la_transferencia_desde_la_pantalla_mueve_los_saldos(datos, monkeypatch):
    from app.ui import treasury_page
    from app.ui.treasury_page import TreasuryPage

    _app()
    admin = _user("admin_transferencia_pantalla", "Administrador")
    page = TreasuryPage(user=admin, current_username=admin.username)
    values = {
        "from_account": datos["caja"],
        "to_account": datos["banco"],
        "amount": Decimal("300.00"),
        "transfer_date": date(2026, 1, 15),
        "concept": "Depósito",
        "detail": "",
    }
    monkeypatch.setattr(
        treasury_page,
        "TreasuryTransferDialog",
        _stub_save_dialog("saved_transfer", values),
    )

    transferencia = page.create_transfer()

    assert transferencia is not None
    assert page.service.balance(
        datos["caja"], at=date(2026, 2, 1)
    ) == Decimal("1150.00")
    assert page.service.balance(
        datos["banco"], at=date(2026, 2, 1)
    ) == Decimal("800.00")
    assert page.transfers_table.rowCount() == 1
    assert page.transfers_table.item(0, 0).text() == "15/01/2026"
    assert page.transfers_table.item(0, 1).text() == "Caja 1"
    assert page.transfers_table.item(0, 2).text() == "Banco"
    assert page.transfers_table.item(0, 3).text() == "300,00"
    assert page.transfers_table.item(0, 4).text() == "Depósito"
    assert page.transfers_table.item(0, 5).text() == "Activa"
    assert page.transfers_table.item(0, 6).text() == admin.username
    page.close()


def test_el_gasto_desde_la_pantalla_baja_el_saldo(datos, monkeypatch):
    from app.models.treasury import CashMovement
    from app.ui import treasury_page
    from app.ui.treasury_page import TreasuryPage

    _app()
    admin = _user("admin_gasto_pantalla", "Administrador")
    page = TreasuryPage(user=admin, current_username=admin.username)
    values = {
        "account": datos["caja"],
        "movement_date": date(2026, 1, 20),
        "direction": CashMovement.DIRECTION_OUT,
        "source": CashMovement.SOURCE_EXPENSE,
        "amount": Decimal("100.00"),
        "concept": "Luz",
        "detail": "",
    }
    monkeypatch.setattr(
        treasury_page,
        "TreasuryMovementDialog",
        _stub_save_dialog("saved_movement", values),
    )

    movimiento = page.create_movement()

    assert movimiento is not None
    assert movimiento.source == CashMovement.SOURCE_EXPENSE
    assert page.service.balance(
        datos["caja"], at=date(2026, 2, 1)
    ) == Decimal("1350.00")
    page.close()


def test_el_reverso_desde_la_pantalla_devuelve_el_saldo(datos, monkeypatch):
    from app.models.treasury import CashMovement
    from app.services import treasury_service
    from app.ui import treasury_page
    from app.ui.treasury_page import TreasuryPage

    hoy_anulacion = date(2026, 2, 1)
    monkeypatch.setattr(treasury_service, "local_today", lambda: hoy_anulacion)
    _app()
    admin = _user("admin_reverso_pantalla", "Administrador")
    page = TreasuryPage(user=admin, current_username=admin.username)
    monkeypatch.setattr(
        treasury_page, "AuditReasonDialog", _stub_reason_dialog("Carga duplicada")
    )

    # El segundo renglón es el egreso de $ 50 del fixture.
    page.movements_table.selectRow(1)
    reverso = page.reverse_selected_movement()

    assert reverso is not None
    assert reverso.source == CashMovement.SOURCE_REVERSAL
    assert reverso.reversal_of_id is not None
    assert reverso.detail == "Carga duplicada"
    assert reverso.movement_date == hoy_anulacion
    # El dia del egreso original no cambia; el saldo actual vuelve al previo.
    assert page.service.balance(
        datos["caja"], at=date(2026, 1, 10)
    ) == Decimal("1450.00")
    assert page.service.balance(
        datos["caja"], at=hoy_anulacion
    ) == Decimal("1500.00")

    # Un reverso no se reversa.
    mensajes = []
    monkeypatch.setattr(
        treasury_page.QMessageBox,
        "warning",
        lambda *_args, **_kwargs: mensajes.append(_args[2] if len(_args) > 2 else ""),
    )
    assert page.reverse_movement(reverso) is None
    assert mensajes and "reverso" in mensajes[-1].lower()
    page.close()


def test_no_reversa_una_pata_de_transferencia_y_pide_anularla(
    datos, monkeypatch
):
    from app.models.treasury import CashMovement
    from app.ui import treasury_page
    from app.ui.treasury_page import TreasuryPage

    _app()
    admin = _user("admin_pata_transferencia", "Administrador")
    page = TreasuryPage(user=admin, current_username=admin.username)
    transferencia = datos["service"].register_transfer(
        from_account=datos["caja"],
        to_account=datos["banco"],
        amount="100.00",
        transfer_date=date(2026, 1, 15),
        concept="Depósito",
    )
    pata = CashMovement.get(
        CashMovement.transfer == transferencia,
        CashMovement.account == datos["caja"],
    )
    mensajes = []
    monkeypatch.setattr(
        treasury_page.QMessageBox,
        "warning",
        lambda *_args, **_kwargs: mensajes.append(_args[2] if len(_args) > 2 else ""),
    )

    assert page.reverse_movement(pata) is None

    assert mensajes and "anule la transferencia" in mensajes[-1].lower()
    assert CashMovement.select().where(
        CashMovement.source == CashMovement.SOURCE_REVERSAL
    ).count() == 0
    page.close()


def test_anular_la_transferencia_desde_la_pantalla_devuelve_el_par(
    datos, monkeypatch
):
    from app.models.treasury import CashTransfer
    from app.services import treasury_service
    from app.ui import treasury_page
    from app.ui.treasury_page import TreasuryPage

    hoy_anulacion = date(2026, 2, 1)
    monkeypatch.setattr(treasury_service, "local_today", lambda: hoy_anulacion)
    _app()
    admin = _user("admin_anular_transferencia", "Administrador")
    page = TreasuryPage(user=admin, current_username=admin.username)
    transferencia = datos["service"].register_transfer(
        from_account=datos["caja"],
        to_account=datos["banco"],
        amount="250.00",
        transfer_date=date(2026, 1, 15),
        concept="Depósito",
    )
    page.refresh()
    monkeypatch.setattr(
        treasury_page, "AuditReasonDialog", _stub_reason_dialog("Carga duplicada")
    )
    page.transfers_table.selectRow(0)

    anulada = page.annul_selected_transfer()

    assert anulada is not None
    assert anulada.status == CashTransfer.STATUS_ANNULLED
    assert anulada.annulled_by == admin.username
    # El saldo del dia de la transferencia conserva su efecto; el de hoy vuelve.
    assert page.service.balance(
        datos["caja"], at=date(2026, 1, 15)
    ) == Decimal("1200.00")
    assert page.service.balance(
        datos["banco"], at=date(2026, 1, 15)
    ) == Decimal("750.00")
    assert page.service.balance(
        datos["caja"], at=hoy_anulacion
    ) == Decimal("1450.00")
    assert page.service.balance(
        datos["banco"], at=hoy_anulacion
    ) == Decimal("500.00")
    assert page.transfers_table.item(0, 5).text() == "Anulada"
    page.close()


def test_solo_consulta_no_ve_los_botones_de_operacion(datos):
    from app.ui.treasury_page import TreasuryPage

    _app()
    consulta = _user("consulta_botones_operacion", "Solo consulta")
    page = TreasuryPage(user=consulta, current_username=consulta.username)

    assert page.new_transfer_button.isHidden()
    assert page.new_movement_button.isHidden()
    assert page.reverse_movement_button.isHidden()
    assert page.annul_transfer_button.isHidden()
    page.close()


def test_sin_permiso_de_anular_no_anula_ni_reversa(datos, monkeypatch):
    from app.models.treasury import CashMovement, CashTransfer
    from app.services.treasury_service import can_annul_treasury
    from app.ui import treasury_page
    from app.ui.treasury_page import TreasuryPage

    _app()
    secretaria = _user("secretaria_sin_anular", "Secretaría")
    assert not can_annul_treasury(secretaria)
    page = TreasuryPage(user=secretaria, current_username=secretaria.username)

    # Puede crear movimientos, pero no anular ni reversar.
    assert not page.new_transfer_button.isHidden()
    assert not page.new_movement_button.isHidden()
    assert page.reverse_movement_button.isHidden()
    assert page.annul_transfer_button.isHidden()

    transferencia = datos["service"].register_transfer(
        from_account=datos["caja"],
        to_account=datos["banco"],
        amount="10.00",
        transfer_date=date(2026, 1, 15),
        concept="Depósito",
    )
    movimiento = CashMovement.get(CashMovement.concept == "Venta")
    mensajes = []
    monkeypatch.setattr(
        treasury_page.QMessageBox,
        "warning",
        lambda *_args, **_kwargs: mensajes.append(_args[2] if len(_args) > 2 else ""),
    )

    assert page.annul_transfer(transferencia) is None
    assert page.reverse_movement(movimiento) is None

    assert len(mensajes) == 2
    assert "permiso" in mensajes[0].lower()
    assert "permiso" in mensajes[1].lower()
    assert (
        CashTransfer.get_by_id(transferencia.id).status
        == CashTransfer.STATUS_ACTIVE
    )
    assert CashMovement.select().where(
        CashMovement.source == CashMovement.SOURCE_REVERSAL
    ).count() == 0
    page.close()
