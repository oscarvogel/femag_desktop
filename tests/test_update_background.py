"""Actualizacion en segundo plano (espejo de ventaspy): busca cada 30 min,
descarga sin bloquear y deja el instalador listo para «Instalar ahora» o
para instalarse en silencio al salir. El flujo previo al login (puesto
atrasado, mandatory) se cubre en test_schema.py via _show_update_dialog.
"""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app.services.update_service import UpdateInfo

INFO = UpdateInfo(
    version="2026.08.28.10.00.00",
    download_url="https://example.invalid/FEMAG_Desktop_Produccion_Setup.exe",
    sha256="a" * 64,
    notes="Notas de la version de prueba.",
)


def _window_with_button():
    from PyQt5.QtWidgets import QPushButton, QWidget

    window = QWidget()
    button = QPushButton("", window)
    button.setObjectName("updateInstallButton")
    return window, button


def _app():
    from PyQt5.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def _cleanup(app, window):
    window.deleteLater()
    app.processEvents()


def test_background_updater_downloads_without_blocking_and_marks_ready():
    app = _app()
    from app.ui.update_extension import _BackgroundUpdater

    window, button = _window_with_button()
    updater = _BackgroundUpdater(window)
    updater.start()
    assert updater.timer.isActive()

    started = []
    updater._start_download = lambda info: started.append(info)

    updater._on_found(INFO)
    assert started == [INFO]
    assert not button.isHidden()
    assert not button.isEnabled()
    assert "Descargando" in button.text()
    assert INFO.version in button.text()

    updater._on_downloaded("C:/tmp/FEMAG_Desktop_Produccion_Setup.exe")
    assert updater.installer_path == "C:/tmp/FEMAG_Desktop_Produccion_Setup.exe"
    assert button.isEnabled()
    assert "Instalar ahora" in button.text()
    assert "se instala al cerrar FEMAG" in button.toolTip()
    assert not updater.timer.isActive()

    _cleanup(app, window)


def test_background_updater_mandatory_announces_when_ready(monkeypatch):
    app = _app()
    from app.ui.update_extension import _BackgroundUpdater

    announces = []
    monkeypatch.setattr(
        "app.ui.update_extension.QMessageBox.information",
        lambda *args, **kwargs: announces.append(args),
    )

    window, _button = _window_with_button()
    updater = _BackgroundUpdater(window)
    updater._start_download = lambda info: None

    mandatory = UpdateInfo(
        version=INFO.version,
        download_url=INFO.download_url,
        sha256=INFO.sha256,
        notes=INFO.notes,
        mandatory=True,
    )
    updater._on_found(mandatory)
    updater._on_downloaded("C:/tmp/setup.exe")

    assert len(announces) == 1
    assert "obligatoria" in announces[0][2]

    _cleanup(app, window)


def test_launch_on_quit_uses_silent_command_once(monkeypatch):
    app = _app()
    from app.ui.update_extension import _BackgroundUpdater

    calls = []
    monkeypatch.setattr(
        "app.ui.update_extension.subprocess.Popen",
        lambda args, **kwargs: calls.append((args, kwargs)),
    )

    window, _button = _window_with_button()
    updater = _BackgroundUpdater(window)
    updater.installer_path = "C:/tmp/FEMAG_Desktop_Produccion_Setup.exe"

    updater.launch_on_quit(relaunch=True)
    assert len(calls) == 1
    args, kwargs = calls[0]
    assert "/VERYSILENT" in args
    assert "/CLOSEAPPLICATIONS" in args
    assert "/RELANZAR" in args
    assert kwargs.get("close_fds") is True

    # Segundo intento: no vuelve a lanzar el instalador.
    updater.launch_on_quit(relaunch=True)
    assert len(calls) == 1

    _cleanup(app, window)


def test_install_now_asks_before_closing(monkeypatch):
    app = _app()
    from PyQt5.QtWidgets import QMessageBox

    from app.ui.update_extension import _BackgroundUpdater

    window, _button = _window_with_button()
    updater = _BackgroundUpdater(window)
    updater.info = INFO
    updater.installer_path = "C:/tmp/setup.exe"

    monkeypatch.setattr(
        "app.ui.update_extension.QMessageBox.question",
        lambda *args, **kwargs: QMessageBox.Yes,
    )
    updater.install_now()
    assert updater.relaunch is True

    window2, _button2 = _window_with_button()
    updater2 = _BackgroundUpdater(window2)
    updater2.info = INFO
    updater2.installer_path = "C:/tmp/setup.exe"
    monkeypatch.setattr(
        "app.ui.update_extension.QMessageBox.question",
        lambda *args, **kwargs: QMessageBox.No,
    )
    updater2.install_now()
    assert updater2.relaunch is False

    _cleanup(app, window)
    _cleanup(app, window2)


def test_about_to_quit_launches_silent_install_without_relaunch(monkeypatch):
    app = _app()
    from app.ui.update_extension import _BackgroundUpdater

    calls = []
    monkeypatch.setattr(
        "app.ui.update_extension.subprocess.Popen",
        lambda args, **kwargs: calls.append((args, kwargs)),
    )

    window, _button = _window_with_button()
    updater = _BackgroundUpdater(window)
    updater.installer_path = "C:/tmp/setup.exe"
    try:
        app.aboutToQuit.emit()
        assert len(calls) == 1
        assert "/VERYSILENT" in calls[0][0]
        assert "/RELANZAR" not in calls[0][0]
    finally:
        app.aboutToQuit.disconnect(updater._on_about_to_quit)
        _cleanup(app, window)
