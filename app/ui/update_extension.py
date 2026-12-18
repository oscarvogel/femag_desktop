from __future__ import annotations

import logging
import os
import subprocess
import time
import webbrowser
from pathlib import Path

from PyQt5.QtCore import QObject, QRunnable, QThreadPool, QTimer, Qt, pyqtSignal
from PyQt5.QtWidgets import QApplication, QMessageBox, QProgressDialog, QPushButton

from app.build_info import APP_ID, BUILD_VERSION
from app.services.production_health import run_production_health_check
from app.services.update_service import (
    CANDIDATE_CHANNEL,
    UpdateInfo,
    candidate_receipt_matches,
    download_installer,
    fetch_update_info,
    get_update_channel,
    install_command,
)


logger = logging.getLogger("femag.updater")
PROMOTION_WORKFLOW_URL = (
    "https://github.com/oscarvogel/femag_desktop/actions/workflows/promote-production.yml"
)


class _UpdateHost:
    """Sustituye a la ventana cuando la actualizacion arranca antes del login.

    `_show_update_dialog` guarda el worker y el dialogo de progreso como atributos
    de la ventana para que el recolector de basura no se los lleve mientras
    descarga. Cuando la actualizacion se dispara sin ventana (puesto atrasado, sin
    sesion iniciada) hace falta el mismo anclaje.
    """

    def __init__(self) -> None:
        self.closed = False

    def close(self) -> None:
        self.closed = True


class _Signals(QObject):
    update_found = pyqtSignal(object)
    progress = pyqtSignal(int, object)
    downloaded = pyqtSignal(str)
    pilot_ready = pyqtSignal(object)
    failed = pyqtSignal(str)
    check_done = pyqtSignal()


class _CheckWorker(QRunnable):
    def __init__(self):
        super().__init__()
        self.signals = _Signals()

    def run(self) -> None:
        info = None
        try:
            info = fetch_update_info(BUILD_VERSION, channel=get_update_channel())
        except Exception:
            logger.exception("No se pudo consultar el manifest de actualizacion")
            self.signals.failed.emit("No se pudo consultar el manifest de actualizacion.")
        if info is not None:
            self.signals.update_found.emit(info)
        self.signals.check_done.emit()


class _DownloadWorker(QRunnable):
    def __init__(self, info: UpdateInfo):
        super().__init__()
        self.info = info
        self.signals = _Signals()

    def run(self) -> None:
        try:
            path = download_installer(
                self.info,
                progress_callback=lambda downloaded, total: self.signals.progress.emit(downloaded, total),
            )
        except Exception as exc:
            logger.exception("No se pudo descargar/validar la actualizacion")
            self.signals.failed.emit(str(exc))
            return
        self.signals.downloaded.emit(str(path))


class _PilotApprovalWorker(QRunnable):
    def __init__(self):
        super().__init__()
        self.signals = _Signals()

    def run(self) -> None:
        health = run_production_health_check()
        if not health.ok:
            self.signals.failed.emit(
                "El health-check local no paso.\n"
                f"Validaciones completadas: {', '.join(health.checks) or 'ninguna'}\n"
                f"Error: {health.error}"
            )
            return
        try:
            # Se usa una version sentinel valida para leer la identidad exacta del
            # candidate aunque ya sea la version instalada en la PC piloto.
            info = fetch_update_info(
                "0000.00.00.00.00.00",
                channel=CANDIDATE_CHANNEL,
            )
        except Exception as exc:
            logger.exception("No se pudo consultar candidate para aprobacion")
            self.signals.failed.emit(f"No se pudo consultar candidate: {exc}")
            return
        if info is None:
            self.signals.failed.emit("El manifest candidate no es valido o no esta disponible.")
            return
        if info.version != BUILD_VERSION:
            self.signals.failed.emit(
                "La version instalada no coincide con candidate.\n"
                f"Instalada: {BUILD_VERSION}\nCandidate: {info.version}"
            )
            return
        if not candidate_receipt_matches(version=info.version, sha256=info.sha256):
            self.signals.failed.emit(
                "Esta instalacion no tiene el recibo SHA256 del candidate validado. "
                "Instale candidate desde el updater de esta PC piloto antes de aprobar."
            )
            return
        self.signals.pilot_ready.emit(info)


_DETACHED_FLAGS = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
    subprocess, "CREATE_NEW_PROCESS_GROUP", 0
)


def _launch_installer(path, *, relaunch: bool) -> bool:
    """Lanza el instalador en silencio y desacoplado de FEMAG.

    Con `relaunch`, el setup vuelve a abrir FEMAG al terminar (ver
    /RELANZAR en FEMAG_Desktop.iss); sin eso, FEMAG queda cerrado.
    """
    try:
        subprocess.Popen(
            install_command(Path(path), relaunch),
            creationflags=_DETACHED_FLAGS,
            close_fds=True,
        )
    except OSError:
        logger.exception("No se pudo lanzar el instalador de la actualizacion")
        return False
    return True


class _BackgroundUpdater(QObject):
    """Actualizacion en segundo plano, espejo del flujo de ventaspy.

    Busca al abrir y cada 30 minutos, descarga en un hilo con aviso no
    bloqueante en el boton de la barra superior y deja el instalador
    verificado listo: se instala al tocar «Instalar ahora» (con
    relanzamiento) o en silencio al salir de FEMAG. Nunca corta la
    operatoria ni impide usar el sistema si algo falla: solo queda en el log.
    """

    INTERVALO_MS = 30 * 60 * 1000

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.info: UpdateInfo | None = None
        self.installer_path: str | None = None
        self.launched = False
        self.relaunch = False
        self._busy = False
        self._downloading = False
        self._check_worker = None
        self._download_worker = None
        self.button = window.findChild(QPushButton, "updateInstallButton")
        if self.button is not None:
            self.button.setVisible(False)
            self.button.setEnabled(False)
            self.button.clicked.connect(self.install_now)
        self.timer = QTimer(self)
        self.timer.setInterval(self.INTERVALO_MS)
        self.timer.timeout.connect(self.check)
        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self._on_about_to_quit)

    def start(self) -> None:
        self.timer.start()

    def check(self) -> None:
        if self._busy or self.installer_path is not None:
            return
        self._busy = True
        worker = _CheckWorker()
        worker.signals.update_found.connect(self._on_found)
        worker.signals.check_done.connect(self._on_check_done)
        self._check_worker = worker
        QThreadPool.globalInstance().start(worker)

    def _on_check_done(self) -> None:
        if not self._downloading:
            self._busy = False

    def _on_found(self, info: UpdateInfo) -> None:
        self._downloading = True
        self.info = info
        if self.button is not None:
            canal = "versión candidata" if info.channel == CANDIDATE_CHANNEL else "versión"
            self.button.setText(f"Descargando la {canal} {info.version}…")
            self.button.setEnabled(False)
            self.button.setVisible(True)
        self._start_download(info)

    def _start_download(self, info: UpdateInfo) -> None:
        worker = _DownloadWorker(info)
        worker.signals.downloaded.connect(self._on_downloaded)
        worker.signals.failed.connect(self._on_download_failed)
        self._download_worker = worker
        QThreadPool.globalInstance().start(worker)

    def _on_downloaded(self, path: str) -> None:
        self._busy = False
        self._downloading = False
        self.installer_path = path
        self.timer.stop()
        if self.info is None:
            return
        if self.button is not None:
            canal = "versión candidata" if self.info.channel == CANDIDATE_CHANNEL else "versión"
            self.button.setText(
                f"Nueva {canal} {self.info.version} lista · Instalar ahora"
            )
            self.button.setToolTip(
                (self.info.notes or "Mejoras y correcciones.")
                + "\n\nSi no, se instala al cerrar FEMAG."
            )
            self.button.setEnabled(True)
            self.button.setVisible(True)
        if self.info.mandatory:
            QMessageBox.information(
                self.window,
                "Actualización necesaria de FEMAG",
                "Hay una actualización obligatoria de FEMAG.\n\n"
                "Termine lo que está haciendo y toque «Instalar ahora» "
                "en la barra superior.",
            )

    def _on_download_failed(self, text: str) -> None:
        self._busy = False
        self._downloading = False
        logger.warning("No se pudo descargar la actualización: %s", text)
        if self.button is not None:
            self.button.setVisible(False)

    def install_now(self) -> None:
        if not self.installer_path or self.info is None:
            return
        answer = QMessageBox.question(
            self.window,
            "Actualización de FEMAG",
            f"FEMAG se va a cerrar, se instala la versión {self.info.version} "
            "y se vuelve a abrir. ¿Seguir?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.Yes,
        )
        if answer != QMessageBox.Yes:
            return
        self.relaunch = True
        if not self.window.close():
            self.relaunch = False

    def launch_on_quit(self, *, relaunch: bool) -> None:
        """Al salir: el instalador corre solo (silencioso) si ya descargo."""
        if not self.installer_path or self.launched:
            return
        if _launch_installer(self.installer_path, relaunch=relaunch):
            self.launched = True

    def _on_about_to_quit(self) -> None:
        self.launch_on_quit(relaunch=self.relaunch)


def _show_update_dialog(window, info: UpdateInfo, *, mandatory: bool = False) -> bool:
    """Descarga con progreso visible e instala en silencio relanzando FEMAG.

    Queda para el arranque previo al login (puesto atrasado, `mandatory=True`,
    sin ventana): ahi no hay operatoria que bloquear y el puesto no puede
    seguir con la version instalada. La actualizacion con FEMAG abierto la
    hace `_BackgroundUpdater`, sin cortar el trabajo del operador.

    La descarga corre en un hilo: esta funcion devuelve False enseguida y
    el lanzamiento del instalador ocurre en el callback de descarga.
    """
    host = window if window is not None else _UpdateHost()
    notes = info.notes or "Hay una nueva versión disponible."
    channel_note = "\nCanal piloto: candidate." if info.channel == CANDIDATE_CHANNEL else ""
    if mandatory:
        message = (
            f"Este puesto no puede trabajar con la versión instalada.\n\n"
            f"Versión instalada: {BUILD_VERSION}\n"
            f"Nueva versión: {info.version}\n"
            f"{channel_note}\n\n"
            f"{notes}\n\n"
            "La descarga se inicia para poder volver a entrar. Si no puede "
            "completarse, copie el detalle de la pantalla para avisar a soporte."
        )
    else:
        message = (
            f"Versión instalada: {BUILD_VERSION}\n"
            f"Nueva versión: {info.version}\n"
            f"{channel_note}\n\n"
            f"{notes}\n\n"
            "¿Desea descargar el instalador ahora?"
        )
    if mandatory:
        answer = QMessageBox.information(
            window,
            "Actualización necesaria de FEMAG",
            message,
            QMessageBox.Ok,
            QMessageBox.Ok,
        )
    else:
        answer = QMessageBox.question(
            window,
            "Nueva versión de FEMAG",
            message,
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.Yes,
        )
    if not mandatory and answer != QMessageBox.Yes:
        return False

    worker = _DownloadWorker(info)
    progress = QProgressDialog(window)
    progress.setWindowTitle("Actualizando FEMAG")
    progress.setWindowModality(Qt.WindowModal)
    progress.setCancelButton(None)
    progress.setMinimumDuration(0)
    progress.setAutoClose(False)
    progress.setAutoReset(False)
    progress.setRange(0, 0)
    progress.setLabelText(f"Preparando descarga de FEMAG {info.version}…")
    started_at = time.monotonic()

    def _format_size(value: int) -> str:
        return f"{value / (1024 * 1024):.1f} MB"

    def _show_progress(downloaded: int, total: object) -> None:
        total_bytes = total if isinstance(total, int) and total > 0 else None
        elapsed = max(time.monotonic() - started_at, 0.001)
        speed = downloaded / elapsed
        speed_text = f"{speed / (1024 * 1024):.1f} MB/s" if downloaded else "iniciando…"
        if total_bytes:
            percent = min(100, int(downloaded * 100 / total_bytes))
            progress.setRange(0, 100)
            progress.setValue(percent)
            progress.setLabelText(
                f"Descargando FEMAG {info.version}…\n"
                f"{percent}% · {_format_size(downloaded)} de {_format_size(total_bytes)} · {speed_text}"
            )
        else:
            progress.setRange(0, 0)
            progress.setLabelText(
                f"Descargando FEMAG {info.version}…\n"
                f"{_format_size(downloaded)} descargados · {speed_text}"
            )

    def _failed(text: str) -> None:
        progress.close()
        QMessageBox.warning(
            window,
            "Actualización FEMAG",
            f"No se pudo descargar la actualización:\n{text}",
        )

    worker.signals.progress.connect(_show_progress)
    worker.signals.failed.connect(_failed)

    def _launch(path: str) -> None:
        progress.setRange(0, 100)
        progress.setValue(100)
        progress.setLabelText("Descarga completa. Verificando instalador…")
        QApplication.processEvents()
        progress.close()
        if mandatory:
            QMessageBox.information(
                window,
                "Actualización descargada",
                "El instalador fue descargado y verificado correctamente.\n\n"
                "FEMAG se va a cerrar para instalarlo y se volverá a abrir "
                "cuando termine la instalación.",
                QMessageBox.Ok,
                QMessageBox.Ok,
            )
        else:
            answer2 = QMessageBox.question(
                window,
                "Actualización descargada",
                "El instalador fue descargado y verificado correctamente.\n\n"
                "¿Desea cerrar FEMAG e instalar la nueva versión ahora?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.Yes,
            )
            if answer2 != QMessageBox.Yes:
                return False
        if not _launch_installer(path, relaunch=True):
            QMessageBox.warning(
                window,
                "Actualización FEMAG",
                "No se pudo lanzar el instalador descargado.",
            )
            return False
        logger.info(
            "Instalador de FEMAG %s lanzado en silencio (con relanzamiento); "
            "cerrando aplicacion",
            info.version,
        )
        if window is not None:
            window.close()
        else:
            app = QApplication.instance()
            if app is not None:
                app.quit()
            else:
                host.close()
        return True

    worker.signals.downloaded.connect(_launch)
    host._femag_update_download_worker = worker
    host._femag_update_progress_dialog = progress
    progress.show()
    QThreadPool.globalInstance().start(worker)
    return False


def _start_pilot_approval(window) -> None:
    worker = _PilotApprovalWorker()
    worker.signals.failed.connect(
        lambda text: QMessageBox.warning(window, "Aprobación de candidate", text)
    )

    def _ready(info: UpdateInfo) -> None:
        confirmation = QMessageBox.question(
            window,
            "Aprobar candidate para producción",
            "La PC piloto pasó el health-check y coincide exactamente con candidate.\n\n"
            f"Versión: {info.version}\n"
            f"SHA256: {info.sha256}\n\n"
            "La promoción se autoriza en GitHub con su sesión de administrador; "
            "FEMAG no almacena tokens ni credenciales de GitHub.\n\n"
            "¿Abrir ahora la aprobación segura?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if confirmation != QMessageBox.Yes:
            return
        app = QApplication.instance()
        if app is not None:
            app.clipboard().setText(f"version={info.version}\nsha256={info.sha256}")
        if not webbrowser.open(PROMOTION_WORKFLOW_URL):
            QMessageBox.warning(
                window,
                "Aprobación de candidate",
                "No se pudo abrir el navegador. Abra GitHub Actions y ejecute "
                "manualmente el workflow Promote FEMAG production.",
            )
            return
        QMessageBox.information(
            window,
            "Aprobación de candidate",
            "Se abrió GitHub Actions y se copiaron versión y SHA256 al portapapeles. "
            "El workflow volverá a verificar ambos valores antes de promover exactamente ese build.",
        )

    worker.signals.pilot_ready.connect(_ready)
    window._femag_pilot_approval_worker = worker
    QThreadPool.globalInstance().start(worker)


def install_update_extension() -> None:
    if os.getenv("FEMAG_DISABLE_UPDATE_CHECK") == "1":
        return
    if APP_ID != "femag":
        return

    from app.services.permission_service import PermissionService
    from app.ui.desktop_app import FemagDesktopWindow

    if getattr(FemagDesktopWindow, "_vogel_update_extension_installed", False):
        return

    original_init = FemagDesktopWindow.__init__
    original_topbar = FemagDesktopWindow._topbar

    def patched_topbar(self):
        bar = original_topbar(self)
        layout = bar.layout()
        update_button = QPushButton("")
        update_button.setObjectName("updateInstallButton")
        update_button.setToolTip("Actualización de FEMAG")
        update_button.setVisible(False)
        update_button.setEnabled(False)
        if layout is not None:
            layout.insertWidget(max(0, layout.count() - 2), update_button)
        if get_update_channel() != CANDIDATE_CHANNEL:
            return bar
        if not PermissionService.is_administrator(self.user):
            return bar
        button = QPushButton("Aprobar esta versión para producción")
        button.setObjectName("approveCandidateButton")
        button.setToolTip("Disponible sólo en la PC piloto configurada para el canal candidate.")
        button.clicked.connect(lambda: _start_pilot_approval(self))
        if layout is not None:
            layout.insertWidget(max(0, layout.count() - 2), button)
        return bar

    def patched_init(self, *args, **kwargs):
        original_init(self, *args, **kwargs)
        if kwargs.get("demo_mode"):
            return
        updater = _BackgroundUpdater(self)
        self._femag_updater = updater
        updater.start()
        QTimer.singleShot(1500, updater.check)

    FemagDesktopWindow._topbar = patched_topbar
    FemagDesktopWindow.__init__ = patched_init
    FemagDesktopWindow._vogel_update_extension_installed = True
