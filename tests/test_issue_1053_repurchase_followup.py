"""Issue #1053: seguimiento de recompra accesible al personal operativo."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import date


def _user_with_profile(profile_name: str):
    from app.services.auth_service import AuthService
    from app.services.permission_service import PermissionService

    PermissionService().seed_defaults()
    return AuthService().create_user(f"issue1053-{profile_name}", "clave", profile_name)


def _informes_node(user):
    from app.ui.menu import build_sidebar_tree_spec

    principal = build_sidebar_tree_spec(user).sections[0]
    return next((item for item in principal.items if item.title == "Informes"), None)


def test_operativo_con_permiso_pendientes_ve_seguimiento_de_recompra(db):
    user = _user_with_profile("Secretaría")

    informes = _informes_node(user)
    assert informes is not None
    recompra = next(
        (child for child in informes.children if child.title == "Seguimiento de recompra"),
        None,
    )
    assert recompra is not None
    assert recompra.route_key == "repurchase_followup"
    assert recompra.placeholder is False


def test_usuario_sin_permiso_pendientes_no_ve_seguimiento_de_recompra(db):
    from app.ui.menu import build_sidebar_tree_spec

    user = _user_with_profile("Gerencia")
    titles: list[str] = []
    for section in build_sidebar_tree_spec(user).sections:
        for item in section.items:
            titles.append(item.title)
            titles.extend(child.title for child in item.children or [])
    assert "Seguimiento de recompra" not in titles


def test_dialogo_initial_status_selecciona_sin_recompra_y_periodo_actual(db):
    from PyQt5.QtWidgets import QApplication

    from app.reports.managerial_dashboard import ReportPeriod
    from app.ui.managerial_repurchase_dialog import ManagerialRepurchaseDialog

    app = QApplication.instance() or QApplication([])
    dialog = ManagerialRepurchaseDialog(initial_status="sin_recompra")
    try:
        assert dialog.status_combo.currentData() == "sin_recompra"
        expected = ReportPeriod.preset("este mes")
        current_from = date(
            dialog.current_from.date().year(),
            dialog.current_from.date().month(),
            dialog.current_from.date().day(),
        )
        current_to = date(
            dialog.current_to.date().year(),
            dialog.current_to.date().month(),
            dialog.current_to.date().day(),
        )
        assert (current_from, current_to) == (expected.start, expected.end)
        assert dialog.windowTitle() == "Seguimiento de recompra: clientes sin recompra"
    finally:
        dialog.close()


def test_tabla_muestra_telefono_y_pdf_lo_incluye(db, tmp_path):
    from PyQt5.QtWidgets import QApplication

    from app.models.masters import Client, Product
    from app.reports.managerial_dashboard import ReportPeriod
    from app.services.whatsapp_contact_service import prefill_cliente
    from app.ui.managerial_repurchase_dialog import ManagerialRepurchaseDialog
    from tests.test_managerial_repurchase import _mkclient, _mkorder

    con_telefono = _mkclient("Cli Con Telefono", "30700003001")
    con_telefono.phone = "3764123456"
    con_telefono.save()
    sin_telefono = _mkclient("Cli Sin Telefono", "30700003002")
    prod = Product.create(name="TelefonoProd", unit="bolsa", peso_unitario_kg=10)
    _mkorder(3001, date(2026, 9, 3), con_telefono, prod, 100, 10000)
    _mkorder(3002, date(2026, 9, 4), sin_telefono, prod, 50, 5000)

    app = QApplication.instance() or QApplication([])
    current = ReportPeriod(date(2026, 10, 1), date(2026, 10, 12), "Actual")
    dialog = ManagerialRepurchaseDialog(current=current)
    try:
        headers = [
            dialog.table.horizontalHeaderItem(column).text()
            for column in range(dialog.table.columnCount())
        ]
        assert headers[1] == "Teléfono"

        def phone_for(name: str) -> str:
            for row in range(dialog.table.rowCount()):
                if dialog.table.item(row, 0).text() == name:
                    return dialog.table.item(row, 1).text()
            raise AssertionError(f"No se encontró la fila {name}")

        esperado = prefill_cliente(Client.get_by_id(con_telefono.id))
        assert esperado
        assert phone_for("Cli Con Telefono") == esperado
        assert phone_for("Cli Sin Telefono") == ""

        out = dialog.export_report_pdf(tmp_path / "recompra_telefono.pdf")
        from pypdf import PdfReader

        text = "\n".join(page.extract_text() or "" for page in PdfReader(str(out)).pages)
        assert "Teléfono" in text
        assert esperado in text
    finally:
        dialog.close()


def test_pdf_con_tabla_vacia_no_rompe(db, tmp_path):
    from PyQt5.QtWidgets import QApplication

    from app.reports.managerial_dashboard import ReportPeriod
    from app.ui.managerial_repurchase_dialog import ManagerialRepurchaseDialog

    app = QApplication.instance() or QApplication([])
    current = ReportPeriod(date(2026, 10, 1), date(2026, 10, 12), "Actual")
    dialog = ManagerialRepurchaseDialog(current=current)
    try:
        assert dialog.table.rowCount() == 0
        out = dialog.export_report_pdf(tmp_path / "recompra_vacia.pdf")
        assert out.exists()
    finally:
        dialog.close()


def _user_host(user):
    from PyQt5.QtWidgets import QWidget

    host = QWidget()
    host.user = user
    return host


def test_usuario_sin_permiso_gerencial_no_ve_excel_ni_informe_web(db, monkeypatch):
    from PyQt5.QtWidgets import QApplication, QMessageBox

    from app.reports import managerial_repurchase_export
    from app.ui.managerial_repurchase_dialog import ManagerialRepurchaseDialog

    app = QApplication.instance() or QApplication([])
    user = _user_with_profile("Secretaría")
    host = _user_host(user)
    dialog = ManagerialRepurchaseDialog(parent=host)
    try:
        assert dialog.export_button.isHidden()
        assert dialog.export_html_button.isHidden()

        class _NoDebeExportar:
            def __init__(self, *args, **kwargs):  # pragma: no cover - no debe llamarse
                raise AssertionError("No debe generar el informe web sin permiso")

        monkeypatch.setattr(
            managerial_repurchase_export,
            "ManagerialRepurchaseHtmlReport",
            _NoDebeExportar,
        )
        avisos = []
        monkeypatch.setattr(
            QMessageBox, "warning", lambda *args, **kwargs: avisos.append(args[2])
        )
        dialog.export_html()
        assert avisos and "permiso" in avisos[0].lower()
    finally:
        dialog.close()
        host.close()


def test_usuario_gerencial_sigue_viendo_excel_e_informe_web(db):
    from PyQt5.QtWidgets import QApplication

    from app.ui.managerial_repurchase_dialog import ManagerialRepurchaseDialog

    app = QApplication.instance() or QApplication([])
    user = _user_with_profile("Administrador")
    host = _user_host(user)
    dialog = ManagerialRepurchaseDialog(parent=host)
    try:
        assert not dialog.export_button.isHidden()
        assert not dialog.export_html_button.isHidden()
    finally:
        dialog.close()
        host.close()


def test_extension_abre_el_dialogo_filtrado_y_con_el_periodo_del_mes(db, monkeypatch):
    from app.reports.managerial_dashboard import ReportPeriod
    from app.ui import repurchase_followup_extension
    from app.ui.desktop_app import FemagDesktopWindow

    user = _user_with_profile("Secretaría")

    class _Item:
        def data(self, role):
            return "repurchase_followup"

    class _Nav:
        def item(self, row):
            return _Item()

    usuario = user

    class _Window:
        nav = _Nav()
        user = usuario

    capturado = {}

    class _DialogoFalso:
        def __init__(self, **kwargs):
            capturado.update(kwargs)

        def exec_(self):
            capturado["ejecutado"] = True

    monkeypatch.setattr(
        repurchase_followup_extension, "ManagerialRepurchaseDialog", _DialogoFalso
    )
    repurchase_followup_extension.install_repurchase_followup_extension()
    try:
        ventana = _Window()
        FemagDesktopWindow._navigate(ventana, 0)
    finally:
        repurchase_followup_extension.uninstall_repurchase_followup_extension()

    assert capturado["ejecutado"] is True
    assert capturado["parent"] is ventana
    assert capturado["initial_status"] == "sin_recompra"
    expected = ReportPeriod.preset("este mes")
    actual = capturado["current"]
    assert (actual.start, actual.end) == (expected.start, expected.end)
