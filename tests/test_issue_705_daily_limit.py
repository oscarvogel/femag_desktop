import pytest

from app.models.audit import AuditLog
from app.models.security import User, UserProfile
from app.services.permission_service import PermissionService
from app.services.price_list_daily_limit import CLAVE, guardar_limite, limite_diario


@pytest.fixture
def administrador(db):
    PermissionService().seed_defaults()
    perfil = UserProfile.get(UserProfile.name == "Administrador")
    return User.create(username="admin_listas", password_hash="x", profile=perfil)


def test_limite_auditado_con_permisos_y_control_de_concurrencia(administrador):
    assert limite_diario() == 100
    for valor in (0, -1, True, 2.5):
        with pytest.raises(ValueError):
            guardar_limite(administrador, valor, esperado=100)
    guardar_limite(administrador, 450, esperado=100)
    with pytest.raises(ValueError, match="Otro puesto"):
        guardar_limite(administrador, 200, esperado=100)
    perfil = UserProfile.create(name="Operador de prueba")
    otro = User.create(username="otro", password_hash="x", profile=perfil)
    with pytest.raises(PermissionError):
        guardar_limite(otro, 200, esperado=450)
    User.update(active=False).where(User.id == administrador.id).execute()
    with pytest.raises(PermissionError):
        guardar_limite(administrador, 200, esperado=450)
    assert limite_diario() == 450
    assert AuditLog.select().where(AuditLog.record_ref == CLAVE).count() == 1


def test_limite_desde_parametros_y_confirmacion(administrador, monkeypatch, tmp_path):
    from PyQt5.QtCore import Qt
    from PyQt5.QtWidgets import QApplication, QMessageBox
    from app.ui.whatsapp_configuration import WhatsAppConfigurationPage

    app = QApplication.instance() or QApplication([])
    pagina = WhatsAppConfigurationPage(user=administrador, current_user=administrador.username)
    pagina.setAttribute(Qt.WA_DontShowOnScreen)
    pagina.resize(1024, 560)
    pagina.show()
    app.processEvents()
    assert pagina.limite_listas.isEnabled()
    assert pagina.limite_listas.value() == 100
    pagina.grab().save(str(tmp_path / "limite.png"))
    pagina.limite_listas.setValue(500)
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.No)
    pagina.guardar_limite.click()
    assert limite_diario() == 100
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.Yes)
    monkeypatch.setattr(QMessageBox, "information", lambda *args: None)
    pagina.guardar_limite.click()
    assert limite_diario() == 500
    pagina.user = User.create(username="lector", password_hash="x",
                              profile=UserProfile.create(name="Lector de prueba"))
    pagina.refresh()
    assert not pagina.limite_listas.isEnabled()
    assert not pagina.guardar_limite.isEnabled()
    pagina.close()
