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


def test_el_menu_de_produccion_ofrece_tesoreria_y_navega_a_la_ruta(db):
    from app.services.menu_service import REAL_MODULES
    from app.services.permission_service import PermissionService
    from app.ui.menu import build_sidebar_tree_spec

    PermissionService().seed_defaults()
    admin = _user("admin_menu_tesoreria", "Administrador")
    principal = build_sidebar_tree_spec(admin).sections[0]
    produccion = next(item for item in principal.items if item.title == "Producción")
    item = next(child for child in produccion.children if child.title == "Tesorería")

    assert item.route_key == "treasury"
    assert item.placeholder is False
    assert REAL_MODULES["Tesorería"] == "treasury"

    gerencia = _user("gerencia_menu_tesoreria", "Gerencia")
    principal = build_sidebar_tree_spec(gerencia).sections[0]
    produccion = next(item for item in principal.items if item.title == "Producción")
    assert [child.title for child in produccion.children] == ["Tesorería"]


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
