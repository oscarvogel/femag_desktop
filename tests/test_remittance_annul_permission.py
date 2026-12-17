"""#1077: anular un remito exige permiso o autorizacion de un administrador."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

_QT_APP = None

ANNUL_PERMISSION_MESSAGE = (
    "No tiene permiso para anular remitos. Se requiere la autorización de un administrador."
)


def _app():
    global _QT_APP
    from PyQt5.QtWidgets import QApplication

    _QT_APP = QApplication.instance() or QApplication([])
    return _QT_APP


def _seed_and_create(username, profile, *, active=True, password="clave"):
    from app.services.auth_service import AuthService
    from app.services.permission_service import PermissionService

    PermissionService().seed_defaults()
    return AuthService().create_user(
        username, password, profile, active=active
    )


def _new_remittance(username="admin"):
    from app.services.remittance_service import RemittanceService
    from tests.conftest import _master_data

    data = _master_data()
    return RemittanceService(username).create_manual(
        client=data["client"],
        delivery_address=data["address"],
        items=[{"product": data["product"], "quantity": 1}],
    )


def _annul_audit(remittance):
    from app.models.audit import AuditLog

    return list(
        AuditLog.select()
        .where(
            (AuditLog.record_ref == f"Remittance:{remittance.id}")
            & (AuditLog.action == "anular")
        )
        .order_by(AuditLog.id)
    )


def test_can_annul_remittances_por_permiso(db):
    from app.services.remittance_service import can_annul_remittances

    admin = _seed_and_create("admin_can_annul", "Administrador")
    secretary = _seed_and_create("sec_can_annul", "Secretaría")
    inactive_admin = _seed_and_create(
        "admin_can_annul_inactivo", "Administrador", active=False
    )

    assert can_annul_remittances(admin)
    assert not can_annul_remittances(secretary)
    assert not can_annul_remittances(inactive_admin)
    assert not can_annul_remittances(None)


def test_annul_con_permiso_anula_sin_autorizante(db):
    from app.models.remittances import Remittance
    from app.services.remittance_service import RemittanceService

    admin = _seed_and_create("AdminPermisoRemito", "Administrador")
    remittance = _new_remittance("admin")

    annulled = RemittanceService("adminpermisoremito").annul(
        remittance, reason="Formulario dañado"
    )

    assert annulled.status == Remittance.STATUS_ANNULLED
    assert annulled.annulment_reason == "Formulario dañado"
    assert annulled.annulled_by == "adminpermisoremito"
    assert annulled.updated_by == "adminpermisoremito"
    audits = _annul_audit(remittance)
    assert len(audits) == 1
    assert audits[0].user == "adminpermisoremito"
    assert audits[0].observation == "Formulario dañado"
    assert "authorized_by" not in (audits[0].new_value or {})
    assert audits[0].new_value["annulled_by"] == "adminpermisoremito"
    assert audits[0].new_value["annulment_reason"] == "Formulario dañado"
    assert audits[0].old_value["status"] != Remittance.STATUS_ANNULLED


def test_annul_sin_permiso_ni_autorizante_rechaza_sin_cambios(db):
    from app.models.remittances import Remittance
    from app.services.remittance_service import RemittanceService

    secretary = _seed_and_create("sec_sin_permiso", "Secretaría")
    remittance = _new_remittance("admin")
    original_status = Remittance.get_by_id(remittance.id).status

    with pytest.raises(PermissionError, match=ANNUL_PERMISSION_MESSAGE):
        RemittanceService(secretary.username).annul(
            remittance, reason="Sin permiso"
        )

    current = Remittance.get_by_id(remittance.id)
    assert current.status == original_status
    assert current.annulled_by is None
    assert current.annulment_reason is None
    assert current.updated_by == "admin"
    assert _annul_audit(remittance) == []


def test_annul_con_administrador_autorizante_audita_al_autorizante(db):
    from app.models.remittances import Remittance
    from app.services.remittance_service import RemittanceService

    secretary = _seed_and_create("sec_con_autorizante", "Secretaría")
    admin = _seed_and_create("admin_autorizante", "Administrador")
    remittance = _new_remittance("admin")

    annulled = RemittanceService(secretary.username).annul(
        remittance,
        reason="Error de carga",
        authorized_by=admin,
    )

    assert annulled.status == Remittance.STATUS_ANNULLED
    assert annulled.annulled_by == secretary.username
    assert annulled.updated_by == secretary.username
    audits = _annul_audit(remittance)
    assert len(audits) == 1
    assert audits[0].user == secretary.username
    assert audits[0].new_value["authorized_by"] == admin.username
    assert audits[0].new_value["annulled_by"] == secretary.username
    assert "authorized_by" not in (audits[0].old_value or {})


def test_annul_rechaza_autorizante_no_administrador_administrador_inactivo_y_sesion_invalida(db):
    from app.models.remittances import Remittance
    from app.models.security import User
    from app.services.auth_service import AuthService
    from app.services.remittance_service import RemittanceService

    secretary = _seed_and_create("sec_rechazos", "Secretaría")
    other_secretary = _seed_and_create("sec_no_admin", "Secretaría")
    admin = _seed_and_create("admin_para_desactivar", "Administrador")
    inactive_session = _seed_and_create(
        "admin_sesion_inactiva", "Administrador", active=False
    )
    remittance = _new_remittance("admin")

    with pytest.raises(PermissionError, match=ANNUL_PERMISSION_MESSAGE):
        RemittanceService(secretary.username).annul(
            remittance,
            reason="Autorizante no admin",
            authorized_by=other_secretary,
        )

    # El objeto en memoria sigue activo, pero la base ya lo marco inactivo:
    # el servicio debe recargarlo por id y rechazarlo.
    User.update(active=False).where(User.id == admin.id).execute()
    with pytest.raises(PermissionError, match=ANNUL_PERMISSION_MESSAGE):
        RemittanceService(secretary.username).annul(
            remittance,
            reason="Administrador inactivo",
            authorized_by=admin,
        )

    active_admin = AuthService().create_user(
        "admin_sesion_ausente_autoriza", "clave", "Administrador"
    )
    with pytest.raises(PermissionError):
        RemittanceService("usuario_inexistente_1077").annul(
            remittance,
            reason="Sesion inexistente",
            authorized_by=active_admin,
        )

    with pytest.raises(PermissionError):
        RemittanceService(inactive_session.username).annul(
            remittance,
            reason="Sesion inactiva",
            authorized_by=active_admin,
        )

    current = Remittance.get_by_id(remittance.id)
    assert current.status == Remittance.STATUS_DRAFT
    assert current.annulled_by is None
    assert _annul_audit(remittance) == []


def test_annul_remito_ya_anulado_controla_autorizacion_y_no_duplica_auditoria(db):
    from app.models.remittances import Remittance
    from app.services.remittance_service import RemittanceService

    admin = _seed_and_create("admin_ya_anulado", "Administrador")
    secretary = _seed_and_create("sec_ya_anulado", "Secretaría")
    remittance = _new_remittance("admin")

    first = RemittanceService(admin.username).annul(
        remittance, reason="Primera anulacion"
    )
    assert len(_annul_audit(remittance)) == 1

    second = RemittanceService(admin.username).annul(
        Remittance.get_by_id(remittance.id), reason="Otra vez"
    )

    assert second.status == Remittance.STATUS_ANNULLED
    assert second.annulment_reason == "Primera anulacion"
    assert len(_annul_audit(remittance)) == 1

    # Sin permiso, el remito ya anulado tambien exige autorizacion.
    with pytest.raises(PermissionError, match=ANNUL_PERMISSION_MESSAGE):
        RemittanceService(secretary.username).annul(
            Remittance.get_by_id(remittance.id), reason="Sin permiso"
        )
    assert len(_annul_audit(remittance)) == 1


def test_historial_y_consulta_de_auditoria_toleran_authorized_by(db):
    from app.models.remittances import Remittance
    from app.services.audit_history_service import AuditHistoryService
    from app.services.audit_query_service import AuditQueryService
    from app.services.remittance_service import RemittanceService

    secretary = _seed_and_create("sec_historial", "Secretaría")
    admin = _seed_and_create("admin_historial", "Administrador")
    remittance = _new_remittance("admin")
    RemittanceService(secretary.username).annul(
        remittance,
        reason="Motivo con autorizante",
        authorized_by=admin,
    )

    events = AuditHistoryService().remittance_history(remittance)
    annulment = next(
        event for event in events if event.action == "Remito anulado"
    )
    assert annulment.user == secretary.username
    assert annulment.reason == "Motivo con autorizante"
    assert annulment.new_status == Remittance.STATUS_ANNULLED

    page = AuditQueryService().search_page(module="Remitos", action="anular")
    assert len(page.rows) == 1
    assert page.rows[0].new_value["authorized_by"] == admin.username
    assert AuditQueryService.display_reference(page.rows[0]) == remittance.remittance_number
    assert AuditQueryService.transition(page.rows[0]) == (
        f"{Remittance.STATUS_DRAFT} → {Remittance.STATUS_ANNULLED}"
    )
    assert AuditQueryService.reason_or_summary(page.rows[0]) == "Motivo con autorizante"


def test_admin_authorization_dialog_con_motivo_obligatorio_no_valida_clave_antes(db):
    from PyQt5.QtWidgets import QDialog, QMessageBox

    from app.services.auth_service import AuthService
    from app.ui.admin_authorization_dialog import AdminAuthorizationDialog

    _app()
    admin = _seed_and_create("admin_dialog_1077", "Administrador")

    class FakeAuth:
        def __init__(self):
            self.calls = []

        def authorize_administrator(self, username, password):
            self.calls.append((username, password))
            return admin

    fake = FakeAuth()
    dialog = AdminAuthorizationDialog(
        auth_service=fake,
        title="Autorizar anulación de remito",
        message="Se necesita un administrador.",
        reason_required=True,
    )
    warnings = []
    original_warning = QMessageBox.warning
    QMessageBox.warning = lambda _parent, title, text: warnings.append((title, text))
    try:
        dialog.username_input.setText(admin.username)
        dialog.password_input.setText("secreto")
        dialog._on_accept()
        assert dialog.result() != QDialog.Accepted
        assert fake.calls == []
        assert warnings
        assert "motivo" in warnings[-1][1].lower()

        dialog.reason_input.setText("Motivo obligatorio")
        dialog._on_accept()
    finally:
        QMessageBox.warning = original_warning

    assert dialog.result() == QDialog.Accepted
    assert fake.calls == [(admin.username, "secreto")]
    assert dialog.authorized_user() == admin
    assert dialog.reason() == "Motivo obligatorio"
    assert dialog.windowTitle() == "Autorizar anulación de remito"


def test_admin_authorization_dialog_por_defecto_sigue_aceptando_motivo_vacio(db):
    from PyQt5.QtWidgets import QDialog

    from app.ui.admin_authorization_dialog import AdminAuthorizationDialog

    _app()
    admin = _seed_and_create("admin_dialog_default", "Administrador")

    dialog = AdminAuthorizationDialog()
    dialog.username_input.setText(admin.username)
    dialog.password_input.setText("clave")
    dialog._on_accept()

    assert dialog.result() == QDialog.Accepted
    assert dialog.authorized_user() == admin
    assert dialog.reason() is None
    assert dialog.windowTitle() == "Autorizar anulación de pago"


def test_ui_con_permiso_no_abre_autorizacion_y_anula(db, tmp_path, monkeypatch):
    from PyQt5.QtWidgets import QDialog, QMessageBox

    from app.models.remittances import Remittance
    from app.services.remittance_service import RemittanceService
    from app.ui import remittances as remittances_ui

    _app()
    admin = _seed_and_create("admin_ui_permiso", "Administrador")
    remittance = _new_remittance("admin")
    page = remittances_ui.RemittancesPage(
        current_user=admin.username,
        output_dir=tmp_path,
        f150_output_dir=tmp_path,
    )
    page.table.selectRow(0)

    opened_admin_dialog = []
    monkeypatch.setattr(
        remittances_ui,
        "AdminAuthorizationDialog",
        lambda **kwargs: opened_admin_dialog.append(kwargs),
    )
    monkeypatch.setattr(
        remittances_ui.AuditReasonDialog,
        "exec_",
        lambda _dialog: QDialog.Accepted,
    )
    monkeypatch.setattr(
        remittances_ui.AuditReasonDialog,
        "reason",
        lambda _dialog: "Formulario dañado",
    )
    monkeypatch.setattr(QMessageBox, "information", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(QMessageBox, "warning", lambda *_args, **_kwargs: None)

    page._annul_selected()

    assert opened_admin_dialog == []
    updated = Remittance.get_by_id(remittance.id)
    assert updated.status == Remittance.STATUS_ANNULLED
    assert updated.annulment_reason == "Formulario dañado"
    assert updated.annulled_by == admin.username


def test_ui_sin_permiso_abre_dialogo_y_pasa_autorizante_y_motivo(db, tmp_path, monkeypatch):
    from PyQt5.QtWidgets import QDialog, QMessageBox

    from app.models.remittances import Remittance
    from app.services.remittance_service import RemittanceService
    from app.ui import remittances as remittances_ui

    _app()
    secretary = _seed_and_create("sec_ui_sin_permiso", "Secretaría")
    admin = _seed_and_create("admin_ui_autorizante", "Administrador")
    remittance = _new_remittance("admin")
    page = remittances_ui.RemittancesPage(
        current_user=secretary.username,
        output_dir=tmp_path,
        f150_output_dir=tmp_path,
    )
    page.table.selectRow(0)

    opened = []

    class StubAdminDialog:
        def __init__(self, **kwargs):
            opened.append(kwargs)

        def exec_(self):
            return QDialog.Accepted

        def authorized_user(self):
            return admin

        def reason(self):
            return "Motivo autorizado"

    monkeypatch.setattr(
        remittances_ui, "AdminAuthorizationDialog", StubAdminDialog
    )
    monkeypatch.setattr(
        remittances_ui,
        "AuditReasonDialog",
        lambda **kwargs: (_ for _ in ()).throw(
            AssertionError("No debe pedir el motivo dos veces")
        ),
    )
    calls = []
    original_annul = RemittanceService.annul

    def spy_annul(self, remittance, *, reason, authorized_by=None):
        calls.append({"reason": reason, "authorized_by": authorized_by})
        return original_annul(
            self, remittance, reason=reason, authorized_by=authorized_by
        )

    monkeypatch.setattr(RemittanceService, "annul", spy_annul)
    monkeypatch.setattr(QMessageBox, "information", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(QMessageBox, "warning", lambda *_args, **_kwargs: None)

    page._annul_selected()

    assert len(opened) == 1
    assert opened[0]["title"] == "Autorizar anulación de remito"
    assert remittance.remittance_number in opened[0]["message"]
    assert "administrador" in opened[0]["message"].lower()
    assert opened[0]["reason_required"] is True
    assert calls == [{"reason": "Motivo autorizado", "authorized_by": admin}]

    updated = Remittance.get_by_id(remittance.id)
    assert updated.status == Remittance.STATUS_ANNULLED
    assert updated.annulled_by == secretary.username
    audits = _annul_audit(remittance)
    assert len(audits) == 1
    assert audits[0].user == secretary.username
    assert audits[0].new_value["authorized_by"] == admin.username


def test_ui_cancelar_autorizacion_no_llama_al_servicio(db, tmp_path, monkeypatch):
    from PyQt5.QtWidgets import QDialog, QMessageBox

    from app.models.remittances import Remittance
    from app.services.remittance_service import RemittanceService
    from app.ui import remittances as remittances_ui

    _app()
    secretary = _seed_and_create("sec_ui_cancelar", "Secretaría")
    remittance = _new_remittance("admin")
    page = remittances_ui.RemittancesPage(
        current_user=secretary.username,
        output_dir=tmp_path,
        f150_output_dir=tmp_path,
    )
    page.table.selectRow(0)

    class CancelledAdminDialog:
        def __init__(self, **kwargs):
            pass

        def exec_(self):
            return QDialog.Rejected

    calls = []
    original_annul = RemittanceService.annul

    def spy_annul(self, remittance, *, reason, authorized_by=None):
        calls.append((reason, authorized_by))
        return original_annul(
            self, remittance, reason=reason, authorized_by=authorized_by
        )

    monkeypatch.setattr(
        remittances_ui, "AdminAuthorizationDialog", CancelledAdminDialog
    )
    monkeypatch.setattr(RemittanceService, "annul", spy_annul)
    monkeypatch.setattr(QMessageBox, "information", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(QMessageBox, "warning", lambda *_args, **_kwargs: None)

    page._annul_selected()

    assert calls == []
    current = Remittance.get_by_id(remittance.id)
    assert current.status == Remittance.STATUS_DRAFT
    assert _annul_audit(remittance) == []


def test_la_clave_del_administrador_no_aparece_en_auditoria(db):
    from PyQt5.QtWidgets import QDialog

    from app.models.audit import AuditLog
    from app.models.remittances import Remittance
    from app.services.remittance_service import RemittanceService
    from app.ui.admin_authorization_dialog import AdminAuthorizationDialog

    _app()
    secret = "ClaveSecretaAdministrador1077"
    secretary = _seed_and_create("sec_clave_auditoria", "Secretaría")
    admin = _seed_and_create(
        "admin_clave_auditoria", "Administrador", password=secret
    )
    remittance = _new_remittance("admin")

    dialog = AdminAuthorizationDialog(
        title="Autorizar anulación de remito",
        message="Se requiere un administrador.",
        reason_required=True,
    )
    dialog.username_input.setText(admin.username)
    dialog.password_input.setText(secret)
    dialog.reason_input.setText("Anulacion autorizada")
    dialog._on_accept()
    assert dialog.result() == QDialog.Accepted

    remittance = RemittanceService(secretary.username).annul(
        remittance,
        reason=dialog.reason(),
        authorized_by=dialog.authorized_user(),
    )

    assert remittance.status == Remittance.STATUS_ANNULLED
    rows = list(AuditLog.select())
    assert rows
    for row in rows:
        fields = {
            "user": row.user,
            "user_id": row.user_id,
            "occurred_at": row.occurred_at,
            "module": row.module,
            "action": row.action,
            "record_ref": row.record_ref,
            "old_value": row.old_value,
            "new_value": row.new_value,
            "observation": row.observation,
            "workstation": row.workstation,
        }
        serialized = repr(fields)
        assert secret not in serialized
        assert "password" not in serialized.lower()
