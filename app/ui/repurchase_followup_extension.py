from __future__ import annotations

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QMessageBox

from app.reports.managerial_dashboard import ReportPeriod
from app.services.permission_service import PermissionService
from app.ui.managerial_repurchase_dialog import ManagerialRepurchaseDialog

_INSTALLED = False
_ORIGINAL_NAVIGATE = None


def install_repurchase_followup_extension() -> None:
    global _INSTALLED, _ORIGINAL_NAVIGATE
    if _INSTALLED:
        return
    from app.ui.desktop_app import FemagDesktopWindow

    _ORIGINAL_NAVIGATE = FemagDesktopWindow._navigate

    def _navigate_with_followup(self, row: int) -> None:
        item = self.nav.item(row)
        route = item.data(Qt.UserRole) if item else None
        if route != "repurchase_followup":
            _ORIGINAL_NAVIGATE(self, row)
            return
        user = self.user
        if (
            user is None
            or not user.active
            or not PermissionService().has_permission(user, "Inicio", "ver", "Pendientes")
        ):
            QMessageBox.warning(
                self,
                "Seguimiento de recompra",
                "El usuario actual no tiene permiso para ver este informe.",
            )
            return
        ManagerialRepurchaseDialog(
            parent=self,
            initial_status="sin_recompra",
            current=ReportPeriod.preset("este mes"),
        ).exec_()

    FemagDesktopWindow._navigate = _navigate_with_followup
    _INSTALLED = True


def uninstall_repurchase_followup_extension() -> None:
    global _INSTALLED, _ORIGINAL_NAVIGATE
    if not _INSTALLED:
        return
    from app.ui.desktop_app import FemagDesktopWindow

    if _ORIGINAL_NAVIGATE is not None:
        FemagDesktopWindow._navigate = _ORIGINAL_NAVIGATE
    _ORIGINAL_NAVIGATE = None
    _INSTALLED = False
