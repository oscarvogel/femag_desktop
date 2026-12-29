"""#925: la ventana principal debe entrar en 1366 px sin perder acciones.

El layout de filas de acciones/filtros usa ``FlowLayout`` para bajar los
botones a otra línea cuando no entran. El mínimo real de cada fila es el del
botón más ancho, no la suma de todos.
"""

import os
import subprocess
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _app():
    from PyQt5.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def test_flow_layout_recalcula_altura_y_oculta_sin_ocupar_lugar():
    from PyQt5.QtWidgets import QPushButton, QWidget

    from app.ui.flow_layout import FlowLayout

    app = _app()
    host = QWidget()
    flow = FlowLayout(host)
    flow.setContentsMargins(0, 0, 0, 0)
    flow.setSpacing(10)
    buttons = [QPushButton("Boton") for _ in range(4)]
    for button in buttons:
        flow.addWidget(button)

    host.resize(120, 300)
    host.show()
    app.processEvents()
    assert flow.hasHeightForWidth() is True
    assert flow.minimumSize().width() < sum(
        button.sizeHint().width() for button in buttons
    )

    item_width = buttons[0].sizeHint().width()
    item_height = buttons[0].sizeHint().height()
    one_per_line_width = item_width + 5
    wide_width = item_width * 4 + 10 * 3 + 5
    narrow_height = flow.heightForWidth(one_per_line_width)
    wide_height = flow.heightForWidth(wide_width)
    assert narrow_height > wide_height
    assert narrow_height == item_height * 4 + 10 * 3

    host.resize(one_per_line_width, 300)
    app.processEvents()
    geometries = [button.geometry() for button in buttons]
    assert geometries[0].bottom() < geometries[1].top()
    assert flow.geometry().height() >= narrow_height

    buttons[1].hide()
    app.processEvents()
    assert flow.heightForWidth(one_per_line_width) == item_height * 3 + 10 * 2
    assert flow.heightForWidth(one_per_line_width) < narrow_height

    buttons[1].show()
    app.processEvents()
    assert flow.heightForWidth(one_per_line_width) == narrow_height
    host.close()


def test_ventana_entra_en_1366_y_las_filas_no_desbordan():
    root = Path(__file__).resolve().parents[1]
    script = r"""
import os
from peewee import SqliteDatabase

from app.config.database import bind_database
from app.models import ALL_MODELS, SYNC_MODELS

database = SqliteDatabase(":memory:")
bind_database(database)
database.connect()
database.create_tables([*ALL_MODELS, *SYNC_MODELS])

from PyQt5.QtCore import QPoint, QRect
from PyQt5.QtGui import QFont
from PyQt5.QtWidgets import (
    QAbstractButton,
    QApplication,
    QFrame,
    QLabel,
    QPushButton,
    QScrollArea,
    QToolButton,
    QWidget,
)

from app.services.auth_service import AuthService
from app.services.permission_service import PermissionService

PermissionService().seed_defaults()
admin = AuthService().create_initial_admin("admin_925", "secreto")

app = QApplication.instance() or QApplication([])
app.setFont(QFont("MS Shell Dlg 2", 8))

for module_name, function_name in (
    ("app.ui.product_code_extension", "install_desktop_product_code_extension"),
    ("app.ui.load_order_instructions_extension", "install_load_order_instructions_extension"),
    ("app.ui.application_lifecycle_extension", "install_application_lifecycle_extension"),
    ("app.ui.multi_station_refresh_extension", "install_multi_station_refresh_extension"),
    ("app.ui.load_order_workspace_restore_extension", "install_load_order_workspace_restore_extension"),
    ("app.ui.managerial_dashboard_extension", "install_managerial_dashboard_extension"),
    ("app.ui.product_profitability_extension", "install_product_profitability_extension"),
    ("app.ui.price_list_send_extension", "install_price_list_send_extension"),
    ("app.ui.managerial_sales_dispatch_extension", "install_managerial_sales_dispatch_extension"),
    ("app.ui.managerial_account_risk_extension", "install_managerial_account_risk_extension"),
    ("app.ui.managerial_clients_extension", "install_managerial_clients_extension"),
    ("app.ui.daily_collections_extension", "install_daily_collections_extension"),
    ("app.ui.collection_due_report_extension", "install_collection_due_report_extension"),
    ("app.ui.repurchase_followup_extension", "install_repurchase_followup_extension"),
    ("app.ui.daily_operations_extension", "install_daily_operations_extension"),
    ("app.ui.lot_traceability_extension", "install_lot_traceability_extension"),
    ("app.ui.pending_orders_aging_extension", "install_pending_orders_aging_extension"),
    ("app.ui.operational_product_sales_extension", "install_operational_product_sales_extension"),
    ("app.ui.returns_report_extension", "install_returns_report_extension"),
):
    module = __import__(module_name, fromlist=[function_name])
    getattr(module, function_name)()

from app.ui import desktop_app
from app.ui.desktop_app import FemagDesktopWindow
from app.ui.flow_layout import FlowLayout
from app.ui.window_policy import install_workspace_window_policy

install_workspace_window_policy()
window = FemagDesktopWindow(user=admin, demo_mode=True)
window.show()
app.processEvents()

assert window.minimumSizeHint().width() <= 1366
window.resize(1366, 768)
app.processEvents()
assert window.width() == 1366, window.width()
assert window.height() == 768, window.height()

topbar = window.findChild(QFrame, "topbar")
assert topbar is not None
user_block = topbar.findChild(QLabel, "userBlock")
assert user_block is not None
logout_button = next(
    button for button in topbar.findChildren(QPushButton) if button.text() == "Cerrar sesión"
)
user_rect = QRect(user_block.mapTo(window, QPoint(0, 0)), user_block.size())
logout_rect = QRect(logout_button.mapTo(window, QPoint(0, 0)), logout_button.size())
assert user_rect.top() < logout_rect.bottom() and logout_rect.top() < user_rect.bottom(), (
    user_rect,
    logout_rect,
)
assert user_rect.left() >= logout_rect.right() - 1, (user_rect, logout_rect)
assert user_rect.right() <= window.width(), (user_rect, window.width())


def collect_flows(widget):
    flows = []
    seen = set()

    def walk_widget(current):
        if id(current) in seen:
            return
        seen.add(id(current))
        layout = current.layout()
        if layout is not None:
            walk_layout(layout)
        for child in current.findChildren(QWidget, options=__import__("PyQt5.QtCore", fromlist=["Qt"]).Qt.FindDirectChildrenOnly):
            walk_widget(child)

    def walk_layout(layout):
        if id(layout) in seen:
            return
        seen.add(id(layout))
        if isinstance(layout, FlowLayout):
            flows.append(layout)
        for index in range(layout.count()):
            item = layout.itemAt(index)
            if item is None:
                continue
            if item.widget() is not None:
                walk_widget(item.widget())
            elif item.layout() is not None:
                walk_layout(item.layout())

    walk_widget(widget)
    return flows


def visible_buttons_in_window():
    return [button for button in window.findChildren(QAbstractButton) if button.isVisible()]


def assert_buttons_inside_and_without_overlap():
    buttons = visible_buttons_in_window()
    rects = []
    for button in buttons:
        top_left = button.mapTo(window, QPoint(0, 0))
        rect = QRect(top_left, button.size())
        assert rect.left() >= -1 and rect.top() >= -1, (
            button.objectName() or button.text(),
            rect,
            window.size(),
        )
        assert rect.right() <= window.width() + 1 and rect.bottom() <= window.height() + 1, (
            button.objectName() or button.text(),
            rect,
            window.size(),
        )
        rects.append((button, rect))
    for index, (a, rect_a) in enumerate(rects):
        for b, rect_b in rects[index + 1 :]:
            assert not rect_a.intersects(rect_b), (
                a.objectName() or a.text(),
                rect_a,
                b.objectName() or b.text(),
                rect_b,
            )


expected_texts = {
    "clients": {
        "newClientButton": "Nuevo",
        "editClientButton": "Editar",
        "clientEmailsButton": "Emails",
        "viewClientLedgerButton": "Ver cuenta corriente",
        "clientAgendaButton": "Agenda",
        "clientFiscalButton": "Fiscal",
        "addClientOpeningBalanceButton": "Agregar saldo inicial",
        "exportClientsExcelButton": "Exportar a Excel",
        "importPriceListExcelButton": "Importar lista",
    },
    "managerial_dashboard": {
        "managerialRefreshButton": "Actualizar",
        "managerialOpenHtmlButton": "Abrir dashboard web",
        "managerialSendSummaryButton": "Enviar resumen gerencial",
        "managerialExportExcelButton": "Exportar Excel IA",
        "managerialRepurchaseButton": "Comparar recompra",
        "managerialBudgetUsdButton": "Comparación USD",
    },
    "remittances": {
        "newRemittanceButton": "+ Nuevo remito",
        "newRemittanceFromOrderButton": "Crear desde Orden de carga",
        "editRemittanceButton": "Editar",
        "issueRemittanceButton": "Emitir",
        "printRemittanceButton": "Imprimir formulario",
        "previewRemittanceButton": "Vista previa NO FISCAL",
        "historyRemittanceButton": "Historial",
        "annulRemittanceButton": "Anular",
        "remittanceCalibrationButton": "Hoja de calibración",
    },
    "load_orders": {
        "newLoadOrderButton": "Nueva orden",
        "createRemittanceLoadOrderButton": "Crear remito",
        "editLoadOrderButton": "Editar",
        "detailLoadOrderButton": "Ver detalle",
        "historyLoadOrderButton": "Historial",
        "palletsLoadOrderButton": "Pallets",
        "issueLoadOrderButton": "Emitir",
        "closeLoadOrderButton": "Cerrar",
        "printLoadOrderButton": "Imprimir",
        "reprintLoadOrderButton": "Reimprimir",
        "budgetLoadOrderButton": "Presupuesto",
        "editLoadOrderTraceabilityButton": "Lote / fecha",
        "aiCaptureLoadOrderButton": "Importar foto/PDF",
        "annulLoadOrderButton": "Anular",
    },
    "customer_ledger": {
        "customerLedgerRegisterPaymentButton": "＋  Registrar pago",
        "customerLedgerAgendaButton": "Agenda",
        "customerLedgerCreateManualBudgetButton": "Nuevo presupuesto",
        "customerLedgerRegisterManualDebitButton": "Registrar débito",
        "customerLedgerRegisterManualCreditButton": "Registrar crédito",
        "customerLedgerViewDetailButton": "Ver detalle",
    },
    "supplier_ledger": {
        "supplierLedgerEmitPromissoryNote": "Emitir pagaré",
        "supplierLedgerImportFemagfab": "Importar desde femagfab",
        "supplierLedgerExportExcel": "Exportar Excel",
        "supplierLedgerExportPdf": "Exportar PDF",
        "supplierLedgerConsult": "Consultar",
        "supplierLedgerRegisterPayment": "Registrar pago",
        "supplierLedgerCancelTickets": "Cancelación de tickets",
        "supplierLedgerAnnulPayment": "Anular pago",
        "supplierLedgerAnnulPromissoryNote": "Anular pagaré",
        "supplierLedgerCompensate": "Compensar",
        "supplierLedgerAnnulCompensation": "Anular compensación",
        "supplierLedgerAnnulDiscount": "Anular retención",
        "supplierLedgerReprintPromissoryNote": "Reimprimir",
    },
}

routes = list(expected_texts)
for width, height in ((1366, 768), (1638, 969)):
    window.resize(width, height)
    app.processEvents()
    assert window.width() <= width
    for route in routes:
        window._navigate_to_route(route)
        app.processEvents()
        page = window.stack.currentWidget()
        # Órdenes usa una barra fija de acciones, sin FlowLayout.
        if route != "load_orders":
            assert collect_flows(page), route
        for object_name, expected_text in expected_texts[route].items():
            widget = page.findChild(QPushButton, object_name)
            assert widget is not None, (route, object_name)
            assert widget.text() == expected_text, (route, object_name, widget.text())
            assert not widget.isHidden(), (route, object_name)
        if route == "load_orders":
            repair = page.findChild(QPushButton, "repairLedgerLoadOrderButton")
            assert repair is not None
            assert repair.text().startswith("Reparar cta. corriente")
            assert not repair.isHidden()
            bar = page.findChild(QFrame, "loadOrderSelectedBar")
            assert bar is not None
            bar_buttons = [b for b in bar.findChildren(QPushButton) if b.isVisible()]
            assert len(bar_buttons) == 8, [b.text() for b in bar_buttons]
            for b in bar_buttons:
                assert b.width() >= b.fontMetrics().horizontalAdvance(b.text()) + 8, b.text()
        if route == "customer_ledger":
            more = page.findChild(QToolButton, "customerLedgerMoreActionsButton")
            assert more is not None and more.text() == "Acciones  ▾"
        if route == "managerial_dashboard":
            scroll = page.findChild(QScrollArea, "managerialDashboardScrollArea")
            content = page.findChild(QWidget, "managerialDashboardContent")
            assert scroll is not None and content is not None
            assert scroll.widgetResizable()
            assert scroll.frameShape() == QFrame.NoFrame
            assert content.width() <= scroll.viewport().width()
            assert scroll.viewport().width() <= page.width()
            cards = (
                page.valued_card,
                page.tonnes_card,
                page.orders_card,
                page.receivables_card,
                page.overdue_card,
                page.ticket_card,
            )
            card_rects = []
            for card in cards:
                assert card.height() >= card.minimumHeight(), (card.objectName(), card.height())
                card_rect = QRect(card.mapTo(content, QPoint(0, 0)), card.size())
                assert card_rect.left() >= 0 and card_rect.right() < content.width()
                assert card_rect.top() >= 0 and card_rect.bottom() < content.height()
                for label in card.findChildren(QLabel):
                    label_rect = QRect(label.mapTo(card, QPoint(0, 0)), label.size())
                    assert card.rect().contains(label_rect), (
                        card.objectName(),
                        label.objectName(),
                        label_rect,
                        card.rect(),
                    )
                card_rects.append((card, card_rect))
            for index, (card, card_rect) in enumerate(card_rects):
                for other, other_rect in card_rects[index + 1 :]:
                    assert not card_rect.intersects(other_rect), (
                        card.objectName(),
                        other.objectName(),
                        card_rect,
                        other_rect,
                    )
        assert_buttons_inside_and_without_overlap()

# 1920 px: las filas que tienen lugar quedan en una sola linea.
window.resize(1920, 1080)
app.processEvents()
for route, object_names in (
    ("clients", ("newClientButton", "importPriceListExcelButton")),
    ("remittances", ("newRemittanceButton", "remittanceCalibrationButton")),
    ("customer_ledger", ("customerLedgerRegisterPaymentButton", "customerLedgerMoreActionsButton")),
    ("supplier_ledger", ("supplierLedgerEmitPromissoryNote", "supplierLedgerExportPdf")),
):
    window._navigate_to_route(route)
    app.processEvents()
    page = window.stack.currentWidget()
    ys = set()
    for object_name in object_names:
        widget = page.findChild(QWidget, object_name)
        assert widget is not None, (route, object_name)
        ys.add(widget.mapTo(window, QPoint(0, 0)).y())
    assert len(ys) == 1, (route, ys)

# El alto de la fila se recalcula al cambiar el ancho, sin recortes.
window.resize(1920, 1080)
window._navigate_to_route("clients")
app.processEvents()
page = window.stack.currentWidget()
clients_flow = collect_flows(page)[0]
high_height = clients_flow.geometry().height()
window.resize(1366, 768)
app.processEvents()
low_height = clients_flow.geometry().height()
assert low_height > high_height, (low_height, high_height)
flow_rect = clients_flow.geometry()
for index in range(clients_flow.count()):
    item = clients_flow.itemAt(index)
    widget = item.widget() if item is not None else None
    if widget is not None and not widget.isHidden():
        rect = widget.geometry()
        assert rect.left() >= flow_rect.left() - 1
        assert rect.right() <= flow_rect.right() + 1
        assert rect.bottom() <= flow_rect.bottom() + 1
        assert rect.top() >= flow_rect.top() - 1

# El boton de reparacion se agrega primero y se ve en una fila FlowLayout.
from app.ui.flow_layout import FlowLayout as RepairFlowLayout

repair_host = QWidget(window)
repair_layout = RepairFlowLayout(repair_host)
repair_layout.setSpacing(8)
repair_button, _refresh = desktop_app._ledger_repair_button(window, repair_layout)
assert repair_layout.itemAt(0).widget() is repair_button
assert not repair_button.isHidden()

# El intérprete puede destruir QApplication antes que los objetos de Qt
# pendientes en Windows. Finalizar el trabajo y la aplicación en ese orden.
import gc
from PyQt5 import sip
from PyQt5.QtCore import QCoreApplication, QEvent, QThreadPool

window.close()
assert QThreadPool.globalInstance().waitForDone(15000)
app.processEvents()
window.deleteLater()
QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
assert sip.isdeleted(window)
gc.collect()
sip.delete(app)
database.close()
print("OK")
"""
    env = dict(os.environ)
    env["QT_QPA_PLATFORM"] = "offscreen"
    env["PYTHONIOENCODING"] = "utf-8"
    if os.name == "nt":
        fonts = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
        if fonts.is_dir():
            env.setdefault("QT_QPA_FONTDIR", str(fonts))
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=str(root),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=240,
    )
    assert result.returncode == 0, result.stdout + "\n" + result.stderr
    assert "OK" in result.stdout
