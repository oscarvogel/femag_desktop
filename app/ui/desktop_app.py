from __future__ import annotations

import logging
import os
from datetime import date
from decimal import Decimal
from pathlib import Path
import webbrowser

from peewee import InterfaceError, OperationalError
from PyQt5.QtCore import QDate, QEvent, QObject, QRunnable, QSignalBlocker, QThreadPool, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QKeySequence
from PyQt5.QtWidgets import (
    QApplication,
    QComboBox,
    QCheckBox,
    QDateEdit,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QInputDialog,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QPushButton,
    QHeaderView,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QShortcut,
    QStyle,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
    QMessageBox,
)

from app.config.database import initialize_demo_database, initialize_runtime_database
from app.config.secure_credentials import (
    SecureConfigurationError,
    load_runtime_connection,
)
from app.build_version import BUILD_VERSION

try:  # solo presente en builds demo (PyInstaller DEMO.spec)
    from app.build_demo_version import BUILD_DEMO_VERSION  # type: ignore
except ImportError:  # pragma: no cover - build de produccion no incluye el modulo
    BUILD_DEMO_VERSION = None
from app.config.schema import (
    SchemaTooNewError,
    SchemaValidationError,
    ensure_runtime_schema,
    validate_runtime_schema,
)
from app.importers.dgr_reference import DgrReferenceImporter
from app.importers.legacy_dbf import LegacyDbfMasterImporter
from app.models.audit import AuditLog
from app.models.budgets import Budget
from app.models.load_orders import LoadOrder
from app.models.payments import ClientPayment
from app.models.remittances import RemittanceSeries
from app.models.masters import (
    CLIENT_ADDRESS_TYPE_DELIVERY,
    CLIENT_ADDRESS_TYPE_FISCAL,
    CLIENT_ADDRESS_TYPE_SHARED,
    Carrier,
    Client,
    ClientAddress,
    client_address_has_delivery_function,
    Driver,
    PalletType,
    Product,
    TipoIVA,
    Truck,
)
from app.services.auth_service import AuthService
from app.services.driver_availability_service import DriverBlockedError
from app.services.load_order_closure_service import LoadOrderClosureService
from app.services.load_order_operation_service import LoadOrderOperationService
from app.services.load_order_service import LoadOrderService, can_annul_load_orders
from app.services.transport_suggestion_service import TransportSuggestionService
from app.services.load_order_traceability_service import LoadOrderTraceabilityService
from app.services.money import compute_line_amounts
from app.services.client_fiscal_service import ClientFiscalService
from app.services.permission_service import PermissionService
from app.services.client_payment_service import ClientPaymentService
from app.services.client_manual_debit_service import ClientManualDebitService
from app.services.client_manual_credit_service import ClientManualCreditService
from app.services.client_email_service import ClientEmailService
from app.services.budget_print_service import BudgetPrintService
from app.services.envelope_print_service import EnvelopePrintService
from app.services.payment_receipt_print_service import PaymentReceiptPrintService
from app.ui.form_feedback import FormFeedback
from app.ui.flow_layout import FlowLayout
from app.services import account_statement_mail_service
from app.services import account_statement_print_service
from app.services import account_statement_share_service
from app.services import global_search_service
from app.services import salesperson_portfolio_print_service
from app.services.whatsapp_envio_service import WhatsAppEnvioService
from app.services.whatsapp_contact_service import prefill_cliente, prefill_vendedor
from app.ui.connection_dialog import ConnectionDialog
from app.ui.customer_ledger import CustomerLedgerPage
from app.ui.supplier_ledger import SupplierLedgerPage
from app.ui.treasury_page import TreasuryPage
from app.ui.supplier_master import build_supplier_master_page
from app.ui.manual_budget_dialog import ManualBudgetDialog
from app.ui.collection_due_report import CollectionDueReportDialog
from app.ui.branding import femag_icon, load_brand_pixmap
from app.ui.ui_assets import ui_asset_url
from app.ui.theme import (
    Theme,
    apply_dark_overrides,
    load_theme,
    save_theme,
    stylesheet_for,
    toggle_theme,
)
from app.ui.customer_payment_dialog import ClientPaymentDialog
from app.ui.client_manual_debit_dialog import ClientManualDebitDialog
from app.ui.client_manual_credit_dialog import ClientManualCreditDialog
from app.ui.combo_autocomplete import (
    SEARCH_COLUMNS_ROLE,
    SearchableComboBox,
    enable_combo_autocomplete,
    matching_combo_index,
)
from app.ui.money import configure_money_input
from app.services.aviso_service import AvisoService
from app.services.audit_service import AuditService
from app.ui.aviso_dropdown import AvisoDropdown
from app.ui.aviso_center import AvisoCenterPage
from app.ui.audit_history_dialog import LoadOrderHistoryDialog
from app.ui.audit_query_page import AuditQueryPage
from app.ui.commercial_agent_pilot import CommercialAgentPilotPage
from app.ui.audit_reason_dialog import AuditReasonDialog
from app.ui.load_order_annul_dialog import LoadOrderAnnulDialog
from app.ui.load_order_ledger_repair_dialog import LoadOrderLedgerRepairDialog
from app.ui.load_order_stock_shortfall_dialog import emit_order_with_stock_check
from app.ui.load_order_traceability_dialog import LoadOrderTraceabilityDialog
from app.services.load_order_ledger_repair_service import (
    LoadOrderLedgerRepairService,
)
from app.ui.dashboard import DashboardService, future_module_message
from app.ui.load_orders import ai_capture_url, build_load_order_workspace_spec
from app.ui.load_order_closure_dialog import LoadOrderClosureDialog
from app.ui.login_window import LoginWindow
from app.ui.main_window import MainWindow as ShellBuilder
from app.ui.menu import filtrar_sidebar
from app.ui.sidebar_delegate import SidebarItemDelegate
from app.ui.master_abm import (
    ClientAddressEntryDialog,
    build_client_abm_page,
    build_master_abm_page,
    master_abm_configs,
    normalize_master_text,
)
from app.ui.pallet_composition import PalletCompositionWidget
from app.ui.product_price_bulk import build_product_price_bulk_page
from app.ui.user_management import ChangePasswordDialog, UserManagementPage
from app.ui.whatsapp_send import WhatsAppSendDialog, WhatsAppSendWorker
from app.ui.whatsapp_contact_load_dialog import WhatsAppContactLoadDialog
from app.ui.raw_material_receipt_import import RawMaterialReceiptImportPage
from app.ui.raw_material_intake import RawMaterialIntakePage
from app.ui.production_parts import ProductionPartPage
from app.ui.production_contrast import ProductionContrastPage
from app.ui.stock_count import StockCountPage
from app.ui.stock_initial_inventory import StockInitialInventoryPage
from app.ui.parameters_page import ParametersPage


LOAD_ORDER_PRINTS_DIR = Path("outputs") / "load_orders"
logger = logging.getLogger("femag.desktop")


class _AccountStatementMailSignals(QObject):
    succeeded = pyqtSignal(str)
    failed = pyqtSignal(str)
    finished = pyqtSignal()


class _AccountStatementMailWorker(QRunnable):
    def __init__(
        self,
        *,
        client_name: str,
        recipients: tuple[str, ...],
        subject: str,
        pdf_path: Path,
        body: str | None = None,
    ):
        super().__init__()
        self.client_name = client_name
        self.recipients = recipients
        self.subject = subject
        self.pdf_path = pdf_path
        self.body = body
        self.signals = _AccountStatementMailSignals()

    def run(self) -> None:
        try:
            account_statement_mail_service.send_account_statement(
                client_name=self.client_name,
                recipients=self.recipients,
                subject=self.subject,
                pdf_path=self.pdf_path,
                body=self.body,
            )
        except Exception as exc:
            self.signals.failed.emit(str(exc))
        else:
            self.signals.succeeded.emit(", ".join(self.recipients))
        finally:
            self.signals.finished.emit()


def _start_mail_worker(worker: QRunnable) -> None:
    QThreadPool.globalInstance().start(worker)


class _AccountStatementRecipientsDialog(QDialog):
    def __init__(self, *, client_name: str, options: list[tuple[str, str, bool]], parent=None):
        super().__init__(parent)
        self.setObjectName("accountStatementRecipientsDialog")
        self.setWindowTitle("Confirmar envio de extracto")
        self.resize(620, 420)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(f"Destinatarios activos de {client_name}"))
        self.recipients_list = QListWidget()
        self.recipients_list.setObjectName("accountStatementRecipientsList")
        has_primary = any(primary for _email, _label, primary in options)
        for index, (email, label, primary) in enumerate(options):
            suffix = f" - {label}" if label else ""
            if primary:
                suffix += " (principal)"
            item = QListWidgetItem(f"{email}{suffix}")
            item.setData(Qt.UserRole, email)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(
                Qt.Checked if primary or (index == 0 and not has_primary) else Qt.Unchecked
            )
            self.recipients_list.addItem(item)
        layout.addWidget(self.recipients_list, 1)
        layout.addWidget(QLabel("Asunto"))
        self.subject_input = QLineEdit(f"Extracto de cuenta corriente - {client_name}")
        self.subject_input.setObjectName("accountStatementEmailSubjectInput")
        layout.addWidget(self.subject_input)
        self.feedback = FormFeedback("accountStatementRecipientsFeedback")
        layout.addWidget(self.feedback)
        actions = QHBoxLayout()
        actions.addStretch(1)
        cancel = QPushButton("Cancelar")
        send = QPushButton("Enviar")
        send.setObjectName("confirmAccountStatementEmailButton")
        cancel.clicked.connect(self.reject)
        send.clicked.connect(self._confirm)
        actions.addWidget(cancel)
        actions.addWidget(send)
        layout.addLayout(actions)

    def selected_recipients(self) -> tuple[str, ...]:
        return tuple(
            self.recipients_list.item(index).data(Qt.UserRole)
            for index in range(self.recipients_list.count())
            if self.recipients_list.item(index).checkState() == Qt.Checked
        )

    def subject(self) -> str:
        return self.subject_input.text().strip()

    def _confirm(self) -> None:
        if not self.selected_recipients():
            self.feedback.show_warning(
                "Seleccione al menos un destinatario.",
                focus_widget=self.recipients_list,
            )
            return
        if not self.subject():
            self.feedback.show_warning(
                "El asunto es obligatorio.",
                focus_widget=self.subject_input,
            )
            return
        self.accept()


def _active_client_email_options(client) -> list[tuple[str, str, bool]]:
    try:
        contacts = ClientEmailService.active_for_client(client)
    except Exception:
        contacts = []
    if contacts:
        return [(row.email, row.label or "", row.is_primary) for row in contacts]
    legacy = (getattr(client, "email", None) or "").strip()
    return [(legacy, "", True)] if legacy else []


def _current_client_phone(client) -> str:
    """El numero que se precarga en el dialogo de envio (#923).

    Con el flag apagado es el telefono de siempre, tal cual esta escrito: el
    dialogo lo muestra y avisa si no sirve, como pasa hoy. Con el flag
    encendido es el numero de WhatsApp dedicado, en forma internacional.

    El prefill no valida: la validacion sigue en el dialogo, al confirmar.
    """
    client_id = getattr(client, "id", None)
    current_client = Client.get_or_none(Client.id == client_id) if client_id is not None else None
    return prefill_cliente(current_client or client)


class SchemaTooNewAtStartup(RuntimeError):
    """La base compartida esta mas nueva que este build: el puesto va atrasado.

    Se distingue de un error de conexion porque la accion que lo resuelve no es
    preparar la base sino actualizar la aplicacion.
    """


def _recover_from_outdated_app(error: Exception) -> None:
    """Un puesto atrasado se actualiza en el momento o avisa a soporte.

    Decir "actualizate" sin dejarte actualizar es otro callejon sin salida, y aca
    el puesto queda sin poder trabajar. Si hay una version publicada mas nueva se
    abre el mismo flujo de descarga del actualizador; si no hay, se muestra el
    detalle con la version instalada para que el operador pueda avisar a alguien.
    """
    from app.services.update_service import fetch_update_info, get_update_channel

    logger.error("Puesto desactualizado, no puede abrir: %s", error)
    info = None
    try:
        info = fetch_update_info(BUILD_VERSION, channel=get_update_channel())
    except Exception:
        logger.exception("No se pudo consultar el manifest para recuperar el puesto")

    if info is None:
        _explain_outdated_app(error)
        return

    try:
        from app.ui.update_extension import _show_update_dialog

        launched = _show_update_dialog(None, info, mandatory=True)
    except Exception:
        logger.exception("No se pudo lanzar la actualizacion del puesto atrasado")
        _explain_outdated_app(error)
        return

    if not launched:
        logger.info("El instalador no se lanzo desde el puesto atrasado")


def _explain_outdated_app(error: Exception) -> None:
    """Sin actualizacion disponible: deja el dato listo para avisar a soporte."""
    detail = (
        f"FEMAG instalado: {BUILD_VERSION}\n"
        f"Detalle: {error}\n"
        "Este puesto no puede trabajar hasta que se instale la version que espera "
        "la base de datos."
    )
    box = QMessageBox(QMessageBox.Critical, "FEMAG Desktop - Actualización necesaria")
    box.setText(
        "La base de datos de FEMAG está actualizada a una versión más nueva que "
        "este programa.\n\nEste puesto no puede entrar hasta que se instale la "
        "versión actual. No hay una versión publicada para descargar en este "
        "momento, o no se pudo consultar."
    )
    box.setInformativeText(
        "Copie el detalle y avise a soporte o a un administrador para que instale "
        "la versión actual en este equipo.\n\n"
        "No se debe preparar ni revertir el esquema de la base: eso dejaría fuera "
        "de servicio a los puestos que ya están actualizados."
    )
    box.setDetailedText(detail)
    box.setTextInteractionFlags(Qt.TextSelectableByMouse)
    box.setStandardButtons(QMessageBox.Ok)
    box.exec_()
    clipboard = QApplication.clipboard()
    if clipboard is not None:
        clipboard.setText(detail)
        logger.info("Detalle del puesto atrasado copiado al portapapeles")


def _destroy_desktop_window(window) -> None:
    """Libera la ventana principal mientras la QApplication sigue viva (#674).

    En Qt, ``close()`` sólo oculta la ventana: el ``QMainWindow`` y todo su
    árbol de widgets siguen existiendo hasta que se libera su wrapper de
    Python. Si eso recién ocurre cuando el intérprete se apaga, entonces
    ``Py_FinalizeEx`` ya está desmontando la ``QApplication`` y el estado de
    QtWidgets, y el destructor de la ventana toca memoria liberada: el
    proceso cierra con ``0xC0000005`` (access violation).

    Destruirla acá mantiene el orden que Qt espera: la ventana muere primero,
    con la aplicación y el event loop todavía en pie.
    """
    try:
        window.deleteLater()
        QApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    except Exception:  # pragma: no cover - el cierre nunca debe tapar la salida.
        logger.exception("No se pudo destruir la ventana principal al cerrar")


def run_desktop_app(*, demo_mode: bool = False) -> int:
    app = QApplication.instance() or QApplication([])
    app.setWindowIcon(femag_icon())
    # El login conserva su diseño propio (incluida la imagen institucional).
    # El tema V2 global se aplica recién después de autenticar.
    try:
        database = _prepare_database(demo_mode=demo_mode)
    except SchemaTooNewAtStartup as exc:
        _recover_from_outdated_app(exc)
        return 1
    except RuntimeError as exc:
        QMessageBox.critical(None, "FEMAG Desktop - Base de datos", str(exc))
        return 1

    PermissionService().seed_defaults()
    _ensure_demo_user(demo_mode=demo_mode)
    if demo_mode:
        _seed_demo_masters()
    while True:
        app.setStyleSheet("")
        login = LoginWindow(demo_mode=demo_mode)
        if login.show() != QDialog.Accepted:
            return 0
        user = login.authenticated_user
        _record_workstation_version()
        app.setStyleSheet(stylesheet_for(load_theme()))
        window = FemagDesktopWindow(user=user, demo_mode=demo_mode or database is None)
        window.show()
        result = app.exec_()
        session_closed = window.session_closed
        _destroy_desktop_window(window)
        if not session_closed:
            break
    if database is not None and not database.is_closed():
        database.close()
    return result


def _record_workstation_version() -> None:
    """Deja registrada que version esta corriendo en este puesto (#664).

    Va despues del login, no antes: asi solo se registra cuando alguien abrio la
    aplicacion de verdad. Y nunca puede tirar el puesto: registrar la version no
    puede ser un motivo mas de que la app no abra.
    """
    try:
        AuditService().record_workstation_version(BUILD_VERSION)
    except Exception:
        logger.exception("No se pudo registrar la version del puesto")


def _prepare_database(*, demo_mode: bool):
    if demo_mode:
        database = initialize_demo_database()
        database.connect(reuse_if_open=True)
        ensure_runtime_schema(database)
        return database
    try:
        database = initialize_runtime_database()
        database.connect(reuse_if_open=True)
    except Exception as exc:
        raise RuntimeError(
            "No se pudo conectar a la base de datos de FEMAG. "
            "Revise la configuracion, la red y que el servidor MySQL este disponible."
        ) from exc

    try:
        validate_runtime_schema(database)
    except SchemaTooNewError as exc:
        if not database.is_closed():
            database.close()
        # La base no esta incompleta: otro puesto la migro a una version mas nueva.
        # Preparar el esquema no lo arregla (misma version, mismo resultado) y
        # ademas dejaria fuera de servicio a los puestos ya actualizados. Lo
        # resuelve `run_desktop_app`, que abre el flujo de actualizacion.
        raise SchemaTooNewAtStartup(
            f"La base de datos de FEMAG esta actualizada a una version mas nueva que "
            f"este programa (version {BUILD_VERSION}). Hay que actualizar la aplicacion "
            f"a la ultima version; volver a preparar las tablas no lo soluciona y "
            f"dejaria fuera de servicio a los puestos que ya estan actualizados. "
            f"Detalle: {exc}"
        ) from exc
    except SchemaValidationError as exc:
        if not database.is_closed():
            database.close()
        # La base esta atrasada, no rota. Antes esto era un callejon sin salida
        # para el operador con la conexion ya guardada: el unico camino a la
        # migracion estaba en el asistente de conexion, que solo aparece en la
        # primera configuracion. Desde #717 se ofrece aqui, con la credencial
        # administrativa que el mismo operador ingresa.
        if _offer_schema_preparation(exc):
            return _prepare_database(demo_mode=demo_mode)
        raise RuntimeError(
            f"La base de datos de FEMAG esta una version atrasada y hay que "
            f"actualizarla antes de entrar.\n\n{exc}\n\n"
            "Para hacerlo hace falta un usuario MySQL administrador. Puede "
            "aplicarla desde otro puesto del mismo cliente, en el asistente de "
            "conexion, con 'Crear o actualizar ahora las tablas de FEMAG'."
        ) from exc
    except Exception as exc:
        if not database.is_closed():
            database.close()
        raise RuntimeError(
            "No se pudo validar el esquema de la base de datos de FEMAG. "
            "Revise los permisos del usuario operativo y la disponibilidad de MySQL."
        ) from exc
    return database


def _offer_schema_preparation(exc: SchemaValidationError) -> bool:
    """Ofrece actualizar el esquema con una credencial administrativa.

    Devuelve ``True`` cuando el esquema quedo preparado y el puesto puede
    reintentar entrar. La credencial que se ingresa **no se guarda**: el dialogo
    corre con ``save_connection=False`` justamente para eso, porque la
    administrativa sirve para un ``ALTER`` y no debe quedar en disco como la
    credencial de todos los dias.

    La garantia de #660 sigue intacta: esto no altera el arranque diario. Solo
    corre cuando el esquema ya no valida y el operador lo acepta.
    """
    answer = QMessageBox.question(
        None,
        "Actualizar base de datos de FEMAG",
        "La base de datos de FEMAG esta una version atrasada y hay que "
        "actualizarla antes de entrar.\n\n"
        f"{exc}\n\n"
        "¿Actualizarla ahora? Necesita un usuario MySQL administrador. Esa "
        "credencial no se guarda: el puesto sigue usando la de operacion.",
        QMessageBox.Yes | QMessageBox.No,
        QMessageBox.Yes,
    )
    if answer != QMessageBox.Yes:
        return False
    try:
        current = load_runtime_connection()
    except SecureConfigurationError:
        current = None
    dialog = ConnectionDialog(current=current, save_connection=False)
    return dialog.exec_() == QDialog.Accepted


class FemagDesktopWindow(QMainWindow):
    def __init__(self, *, user, demo_mode: bool):
        super().__init__()
        self.user = user
        self.session_closed = False
        self.theme = load_theme()
        self.theme_button = None
        self.shell = ShellBuilder(user=user, demo_mode=demo_mode).shell_spec
        version_label = BUILD_DEMO_VERSION if demo_mode and BUILD_DEMO_VERSION else BUILD_VERSION
        self.setWindowTitle(f"FEMAG Desktop {version_label}")
        self.setWindowIcon(femag_icon())
        app = QApplication.instance()
        if app is not None:
            app.setWindowIcon(femag_icon())
        self.resize(1440, 900)
        self.setStyleSheet(stylesheet_for(self.theme))
        self.stack = QStackedWidget()
        self.stack.setObjectName("mainStack")
        self.nav = QListWidget()
        self._route_indexes: dict[str, int] = {}
        self._expanded_sidebar_groups: set[str] = set()
        # Texto del buscador del menu. Vive aca, y no en el QLineEdit, porque
        # `_populate_sidebar` lo necesita para repoblar el menu despues de que el
        # operador colapse un grupo o vuelva a una ruta: si solo existiera en el
        # widget, cada repoblado perderia el filtro.
        self._sidebar_query = ""
        self._current_route = "dashboard"
        self._build()

    def _build(self) -> None:
        root = QWidget()
        root.setObjectName("femagV2Root")
        outer = QVBoxLayout(root)
        outer.setContentsMargins(18, 18, 18, 14)
        outer.setSpacing(0)

        shell = QFrame()
        shell.setObjectName("femagV2Shell")
        shell_layout = QHBoxLayout(shell)
        shell_layout.setContentsMargins(12, 12, 12, 12)
        shell_layout.setSpacing(14)

        shell_layout.addWidget(self._sidebar(), 0)

        content = QVBoxLayout()
        content.setContentsMargins(0, 0, 0, 0)
        content.setSpacing(4)
        content.addWidget(self._topbar())
        content.addWidget(self.stack, 1)
        content.addWidget(self._statusbar())
        shell_layout.addLayout(content, 1)

        outer.addWidget(shell, 1)
        self.setCentralWidget(root)
        self._add_page("dashboard", self._dashboard_page())
        self._add_master_pages()
        self._add_page(
            "suppliers",
            build_supplier_master_page(
                user=self.user, current_user=self.shell.username, parent=self
            ),
        )
        self._add_page("load_orders", self._load_order_page())
        self._add_page("customer_ledger", self._customer_ledger_page())
        self._add_page("legacy_dbf_import", self._legacy_dbf_import_page())
        self._add_page("raw_material_receipts", RawMaterialReceiptImportPage(parent=self))
        # Issue #749: estas dos paginas son mas altas que una pantalla baja y
        # sin area desplazable Qt las comprime y sus widgets se superponen.
        self._add_page(
            "raw_material_intake",
            _scrollable_page(
                RawMaterialIntakePage(current_username=self.shell.username, parent=self),
                "rawMaterialIntakeScrollArea",
            ),
        )
        self._add_page(
            "production_parts",
            _scrollable_page(
                ProductionPartPage(current_username=self.shell.username, parent=self),
                "productionPartsScrollArea",
            ),
        )
        self._add_page("production_contrast", ProductionContrastPage(parent=self))
        self._add_page(
            "supplier_ledger",
            SupplierLedgerPage(
                user=self.user, current_username=self.shell.username, parent=self
            ),
        )
        self._add_page(
            "treasury",
            TreasuryPage(
                user=self.user, current_username=self.shell.username, parent=self
            ),
        )
        self._add_page(
            "stock_initial_inventory",
            StockInitialInventoryPage(current_username=self.shell.username, parent=self),
        )
        self._add_page(
            "stock_count",
            StockCountPage(current_username=self.shell.username, parent=self),
        )
        self._add_page(
            "parameters",
            ParametersPage(
                user=self.user, current_user=self.shell.username, parent=self
            ),
        )
        self._add_page("user_management", UserManagementPage(user=self.user, parent=self))
        self._add_page("audit_query", AuditQueryPage(parent=self))
        self._add_page(
            "commercial_agent_pilot",
            _scrollable_page(
                CommercialAgentPilotPage(user=self.user, parent=self),
                "commercialAgentPilotScrollArea",
            ),
        )
        self._add_page(
            "avisos",
            AvisoCenterPage(
                user=self.user,
                on_navigate=self._navigate_to_route,
                on_action=self._abrir_reparacion_cuenta_corriente,
                parent=self,
            ),
        )
        self._add_page("placeholder", self._placeholder_page())
        self.nav.currentRowChanged.connect(self._navigate)
        self.nav.setCurrentRow(0)

    def _add_master_pages(self) -> None:
        for route, config in master_abm_configs().items():
            if route == "clients":
                self._add_page(
                    route,
                    build_client_abm_page(
                        user=self.user,
                        current_user=self.shell.username,
                        view_ledger_callback=self._open_customer_ledger_for_client,
                        print_envelope_callback=self._print_envelope_for_budget,
                        parent=self,
                    ),
                )
            else:
                self._add_page(
                    route,
                    build_master_abm_page(
                        config=config,
                        user=self.user,
                        current_user=self.shell.username,
                        parent=self,
                    ),
                )
        self._add_page(
            "product_price_bulk",
            build_product_price_bulk_page(
                user=self.user,
                current_user=self.shell.username,
                parent=self,
            ),
        )

    def _topbar(self) -> QWidget:
        bar = QFrame()
        bar.setObjectName("topbar")
        layout = FlowLayout()
        bar.setLayout(layout)
        layout.setContentsMargins(8, 4, 8, 8)
        layout.setSpacing(10)

        search = QLineEdit()
        search.setObjectName("globalSearch")
        search.setPlaceholderText("Buscar orden, cliente, chofer...")
        search.setMinimumWidth(180)
        search.setMaximumWidth(520)
        search.returnPressed.connect(lambda: self._on_global_search(search))

        notifications = QPushButton("Avisos")
        more_button = QPushButton("Otros")
        help_button = QPushButton("Ayuda")
        settings = QPushButton("Config")
        change_password = QPushButton("Cambiar clave")
        theme_button = QPushButton()
        logout = QPushButton("Cerrar sesión")
        for button in (
            notifications,
            more_button,
            help_button,
            settings,
            change_password,
            theme_button,
            logout,
        ):
            button.setObjectName("topbarIconButton")
        notifications.setObjectName("avisoButton")
        more_button.setObjectName("topbarMoreButton")
        help_button.setObjectName("helpButton")
        # Comparte el estilo del resto del topbar a proposito: asi el boton del
        # tema no necesita reglas propias y hereda las claras y las oscuras.
        self.theme_button = theme_button
        self._update_theme_button(self.theme)
        theme_button.clicked.connect(self._toggle_theme)

        self.aviso_service = AvisoService()
        self.aviso_dropdown = AvisoDropdown(
            user=self.user,
            on_navigate=self._navigate_to_route,
            on_action=self._abrir_reparacion_cuenta_corriente,
            parent=self,
        )
        self.notifications = notifications
        notifications.clicked.connect(self._toggle_avisos)
        more_button.clicked.connect(lambda: self._abrir_opciones(more_button))
        help_button.clicked.connect(
            lambda: QMessageBox.information(self, "Ayuda", future_module_message())
        )
        QTimer.singleShot(60000, self._refresh_aviso_badge)

        change_password.clicked.connect(self._open_change_password)
        can_configure = PermissionService.is_administrator(self.user)
        settings.setEnabled(can_configure)
        if can_configure:
            settings.clicked.connect(lambda: self._navigate_to_route("parameters"))
        else:
            settings.setToolTip("Sólo un administrador puede configurar la numeración.")
        logout.clicked.connect(self._logout)

        user = QLabel(f"{self.shell.username}\n{self.shell.profile}")
        user.setObjectName("userBlock")
        user.setAlignment(Qt.AlignRight | Qt.AlignVCenter)

        layout.addWidget(search)
        layout.addStretch(1)
        layout.addWidget(notifications)
        layout.addWidget(more_button)
        layout.addWidget(help_button)
        layout.addWidget(settings)
        layout.addWidget(change_password)
        layout.addWidget(theme_button)
        layout.addWidget(logout)
        layout.addWidget(user)
        return bar

    def _update_theme_button(self, theme: Theme) -> None:
        """El botón muestra el tema que está puesto, no el que va a poner.

        Un botón rotulado con la acción ("Oscuro") se lee al revés la mitad de
        las veces. Decir el estado actual no se puede malinterpretar.
        """
        if self.theme_button is None:
            return
        actual = "Oscuro" if theme is Theme.DARK else "Claro"
        destino = "claro" if theme is Theme.DARK else "oscuro"
        self.theme_button.setText(f"Tema: {actual}")
        self.theme_button.setToolTip(f"Cambiar al tema {destino}")

    def _aplicar_tema(self, theme: Theme) -> None:
        """Aplica el tema a la ventana y a la aplicación.

        Hay que tocar las dos: la ventana lleva su propia hoja y pisa la de la
        aplicación para todo lo que cuelgue de ella.
        """
        qss = stylesheet_for(theme)
        app = QApplication.instance()
        if app is not None:
            app.setStyleSheet(qss)
        self.setStyleSheet(qss)
        self.theme = theme
        self._update_theme_button(theme)

    def _toggle_theme(self) -> None:
        nuevo = toggle_theme(self.theme)
        guardado = True
        try:
            save_theme(nuevo)
        except OSError:
            logger.exception("No se pudo guardar la preferencia de tema del puesto")
            guardado = False
        # Se aplica igual aunque no se haya podido guardar: el botón tiene que
        # hacer algo ahora, y el aviso dice la verdad sobre lo que va a pasar
        # la próxima vez.
        self._aplicar_tema(nuevo)
        if not guardado:
            QMessageBox.warning(
                self,
                "Tema",
                "Se cambió el tema, pero no se pudo guardar la preferencia. "
                "La próxima vez que abra la aplicación va a volver al tema claro.",
            )

    def _refresh_aviso_badge(self) -> None:
        """Actualiza el contador de avisos sin tumbar la ventana.

        Corre desde un QTimer sobre la ventana ya abierta: si la base falla, se
        registra y se deja el texto anterior en lugar de propagar la excepcion
        al bucle de Qt.
        """
        try:
            n = self.aviso_service.count_unread(self.user)
        except (InterfaceError, OperationalError):
            logger.warning("No se pudo actualizar el contador de avisos", exc_info=True)
            return
        self.notifications.setText(f"Avisos ({n})" if n else "Avisos")

    def _toggle_avisos(self):
        if self.aviso_dropdown.isVisible():
            self.aviso_dropdown.hide()
        else:
            self.aviso_dropdown.refresh()
            pos = self.notifications.mapToGlobal(self.notifications.rect().bottomLeft())
            self.aviso_dropdown.move(pos)
            self.aviso_dropdown.show()
            n = self.aviso_service.count_unread(self.user)
            self.notifications.setText(f"Avisos ({n})" if n else "Avisos")

    def _abrir_opciones(self, button: QPushButton) -> QMenu:
        """Menú "Otros": las acciones que no van siempre en la barra.

        El botón de reparar la cuenta corriente vive acá y no en la fila de
        acciones de órdenes: esa fila es más ancha que la ventana y el botón
        se caía por la derecha, justo cuando hay plata sin registrar
        (#726). Acá siempre se ve, al lado de la alarma.
        """
        menu = QMenu(self)
        es_admin = PermissionService.is_administrator(self.user)
        if es_admin:
            try:
                rotas = LoadOrderLedgerRepairService(
                    current_user=self.shell.username
                ).count_broken_orders()
            except Exception:
                rotas = 0
            accion = menu.addAction(
                f"Reparar cta. corriente ({rotas})" if rotas else "Reparar cta. corriente"
            )
            accion.triggered.connect(self._abrir_reparacion_cuenta_corriente)
            # La carga de los numeros de WhatsApp pendientes es una herramienta
            # de administracion, como la reparacion: no es una accion de la
            # pantalla principal (#923).
            carga = menu.addAction("Cargar WhatsApp de clientes")
            carga.triggered.connect(self._abrir_carga_whatsapp_clientes)
            menu.addSeparator()
        centro = menu.addAction("Centro de Avisos")
        centro.triggered.connect(lambda: self._navigate_to_route("avisos"))
        if es_admin:
            conexion = menu.addAction("Configurar conexión...")
            conexion.triggered.connect(self._abrir_configuracion_conexion)
        menu.popup(button.mapToGlobal(button.rect().bottomLeft()))
        return menu

    def _abrir_configuracion_conexion(self) -> None:
        """Reconfigura la conexión MySQL del puesto (sólo administrador)."""
        if not PermissionService.is_administrator(self.user):
            return
        try:
            current = load_runtime_connection()
        except SecureConfigurationError:
            current = None
        ConnectionDialog(current=current, parent=self).exec_()

    def _abrir_reparacion_cuenta_corriente(self, _aviso=None) -> None:
        """Abre la pantalla de reparación desde la alarma de la barra superior.

        La alarma de plata (#726) tiene que llevar al administrator al lugar
        donde se arregla, no sólo a la pantalla de órdenes: si hay que buscar
        el botón, la alarma no served de nada.
        """
        if not PermissionService.is_administrator(self.user):
            return
        dialog = LoadOrderLedgerRepairDialog(self.shell.username, self, user=self.user)
        dialog.exec_()
        if dialog.repaired:
            self._refresh_customer_ledger()
            self._navigate_to_route("load_orders")
            self._refresh_aviso_badge()

    def _abrir_carga_whatsapp_clientes(self) -> None:
        """Abre la pantalla de carga de los numeros de WhatsApp pendientes.

        Vive en el menu "Otros" y es solo del administrador: es una carga
        masiva de datos, como "Reparar cta. corriente".

        **No esta gateada por ``FEMAG_WHATSAPP_DEDICADO``**: esta pantalla es de
        **carga de datos**, no de envio (no manda ningun mensaje). El admin la
        necesita para dejar los numeros cargados *antes* de encender el flag
        (#923).
        """
        if not PermissionService.is_administrator(self.user):
            return
        dialogo = WhatsAppContactLoadDialog(current_user=self.shell.username, parent=self)
        dialogo.exec_()

    def _open_change_password(self) -> None:
        dialog = ChangePasswordDialog(title="Cambiar mi contraseña", parent=self)
        if dialog.exec_() != QDialog.Accepted:
            return
        password, confirmation = dialog.values()
        try:
            AuthService().change_password(
                self.user,
                password,
                confirmation,
                actor=self.user,
            )
        except ValueError as exc:
            QMessageBox.warning(self, "Cambiar contraseña", str(exc))
            return
        QMessageBox.information(self, "Cambiar contraseña", "La contraseña se actualizó correctamente.")

    def _logout(self) -> None:
        answer = QMessageBox.question(
            self,
            "Cerrar sesión",
            "¿Desea cerrar la sesión actual?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        self.session_closed = True
        self.close()

    def _sidebar(self) -> QWidget:
        container = QFrame()
        container.setObjectName("sidebarContainer")
        layout = QVBoxLayout(container)
        layout.setContentsMargins(10, 16, 10, 12)
        layout.setSpacing(12)

        logo = QLabel()
        logo.setObjectName("sidebarBrandLogo")
        logo.setAccessibleName("Logo FEMAG")
        logo.setAlignment(Qt.AlignCenter)
        logo.setPixmap(load_brand_pixmap("femag-logo-compact.png", width=136, height=78))
        logo.setMinimumHeight(82)
        layout.addWidget(logo)

        self.nav.setObjectName("sidebar")
        # 250 px de ancho total, con 10 px de margen a cada lado y la sangria
        # del delegado (12/24 px): los nombres entran en dos lineas sin cortar
        # palabras y la ventana sigue entrando en 1366 px.
        container.setFixedWidth(250)
        self.nav.setSpacing(2)
        self.nav.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.nav.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.nav.setUniformItemSizes(False)
        self.nav.setItemDelegate(SidebarItemDelegate(self.nav))
        layout.addWidget(self._sidebar_search_widget())
        self._populate_sidebar()
        layout.addWidget(self.nav, 1)
        return container

    def _sidebar_search_widget(self) -> QWidget:
        """El buscador del menu lateral, con el aviso de sin resultados (#694).

        Va arriba de la lista y no en el topbar a proposito: el topbar ya tiene
        `#globalSearch`, que busca datos (ordenes, clientes, choferes) y abre un
        dialogo de resultados. Este busca *menu*: escribe "ventas" y quedan a la
        vista las pantallas que tiene. Dos buscan cosas distintas y el operador
        tiene que saber cual es cual antes de escribir.
        """
        box = QWidget()
        layout = QVBoxLayout(box)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        self.sidebar_search = QLineEdit()
        self.sidebar_search.setObjectName("sidebarSearch")
        self.sidebar_search.setPlaceholderText("Buscar en el menú...")
        self.sidebar_search.setClearButtonEnabled(True)
        self.sidebar_search.textChanged.connect(self._on_sidebar_search_changed)
        self.sidebar_search.returnPressed.connect(self._ir_al_primer_resultado_menu)
        layout.addWidget(self.sidebar_search)

        escape = QShortcut(QKeySequence(Qt.Key_Escape), self.sidebar_search)
        # WidgetShortcut y no WindowShortcut: Escape limpia el buscador solo si
        # el foco esta en el. Si no, se comeria el Escape de los formularios.
        escape.setContext(Qt.WidgetShortcut)
        escape.activated.connect(self._limpiar_buscador_menu)

        self.sidebar_search_empty = QLabel("")
        self.sidebar_search_empty.setObjectName("sidebarSearchEmpty")
        self.sidebar_search_empty.setWordWrap(True)
        self.sidebar_search_empty.setVisible(False)
        layout.addWidget(self.sidebar_search_empty)

        return box

    def _on_sidebar_search_changed(self, texto: str) -> None:
        """Filtra el menu mientras se escribe.

        No navega: `_populate_sidebar` repuebla la lista dentro de un
        ``QSignalBlocker``, y la navegacion del shell sale de
        ``currentRowChanged``. Escribir "clientes" no puede cambiar de pantalla
        solo porque el indice marcado quedara en otro lado.
        """
        self._sidebar_query = texto or ""
        self._populate_sidebar()

    def _limpiar_buscador_menu(self) -> None:
        """Vuelve al menu completo con el acordeon como estaba.

        Se restaura el estado de grupos anterior en vez de dejar el que dejaria
        el filtro: si el operador busco "f150", abrio un grupo y quiere seguir
        trabajando, el menu tiene que volver a como estaba antes de buscar.
        """
        if not self._sidebar_query:
            return
        # clear() dispara textChanged con "" y por lo tanto vuelve a poblar; se
        # deja que lo haga esa via y no se llama dos veces a _populate_sidebar.
        self.sidebar_search.clear()

    def _ir_al_primer_resultado_menu(self) -> None:
        """Enter lleva al primer resultado, para no tener que usar el mouse.

        Salta los titulos de grupo: son carpeta, no una pantalla a la que entrar.
        """
        for row in range(self.nav.count()):
            item = self.nav.item(row)
            if not item:
                continue
            route = item.data(Qt.UserRole)
            if isinstance(route, str) and route.startswith("group:"):
                continue
            # El setCurrentRow emite currentRowChanged, que ya llama a _navigate.
            # Se bloquea para no recorrer la pagina dos veces por un solo Enter.
            with QSignalBlocker(self.nav):
                self.nav.setCurrentRow(row)
            self._navigate(row)
            expand_group = getattr(self, "_expand_group_for_route", None)
            if callable(expand_group) and isinstance(route, str):
                # Si el resultado vive en un grupo, ese grupo queda abierto al
                # navegar (y sigue abierto cuando se limpia el buscador).
                expand_group(route)
            return

    def _populate_sidebar(self) -> None:
        secciones = self.shell.sidebar.sections if self.shell.sidebar else []
        resultado = filtrar_sidebar(secciones, self._sidebar_query)
        buscando = bool(resultado.query)

        with QSignalBlocker(self.nav):
            self.nav.clear()
            # Buscando, la fila 0 es casi siempre el titulo de un grupo: marcarlo
            # hace creer al operador que esta dentro de ese grupo. Con el menu
            # entero, en cambio, siempre hay algo marcado, que es como venía antes.
            current_row = -1 if buscando else 0
            for section in resultado.sections:
                for item in section.items:
                    row_index = self.nav.count()
                    row = QListWidgetItem(item.title)
                    if item.children:
                        group_key = f"group:{item.title}"
                        # Buscando, todos los grupos se despliegan. El filtro ya
                        # decidio que hijos mostrar, y colapsar el grupo que
                        # coincide taparia justo el resultado que se buscó.
                        expanded = buscando or item.title in self._expanded_sidebar_groups
                        row.setData(Qt.UserRole, group_key)
                        row.setData(Qt.UserRole + 1, expanded)
                        row.setToolTip("Mostrar u ocultar opciones relacionadas.")
                        self.nav.addItem(row)
                        if expanded:
                            for child in item.children:
                                child_row_index = self.nav.count()
                                child_row = QListWidgetItem(child.title)
                                child_row.setData(Qt.UserRole + 2, True)
                                route = child.route_key or "placeholder"
                                child_row.setData(Qt.UserRole, route)
                                if child.placeholder:
                                    child_row.setForeground(Qt.gray)
                                    child_row.setToolTip(child.disabled_reason or future_module_message())
                                self.nav.addItem(child_row)
                                if route == self._current_route:
                                    current_row = child_row_index
                        continue
                    route = item.route_key or "placeholder"
                    row.setData(Qt.UserRole, route)
                    if item.placeholder:
                        row.setForeground(Qt.gray)
                        row.setToolTip(item.disabled_reason or future_module_message())
                    self.nav.addItem(row)
                    if route == self._current_route:
                        current_row = row_index
            if self.nav.count() and current_row >= 0:
                self.nav.setCurrentRow(current_row)

        # El aviso se escribe siempre, y solo se muestra cuando no quedo nada:
        # borrarlo al primer caracter es como parpadea el sidebar.
        self.sidebar_search_empty.setText(f"Sin resultados para «{resultado.query}»")
        self.sidebar_search_empty.setVisible(resultado.empty)

    def _toggle_sidebar_group(self, group_title: str) -> None:
        # Con el buscador puesto, un titulo de grupo es solo una carpeta de
        # resultados: colapsarla esconderia lo que el operador acaba de buscar.
        if self._sidebar_query:
            return
        if group_title in self._expanded_sidebar_groups:
            self._expanded_sidebar_groups.remove(group_title)
        else:
            self._expanded_sidebar_groups = {group_title}
        self._populate_sidebar()

    def _statusbar(self) -> QWidget:
        bar = QFrame()
        bar.setObjectName("statusbar")
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(20, 6, 20, 6)
        layout.addWidget(
            QLabel(
                f"{self.shell.status_bar.version} · {self.shell.status_bar.state} · "
                f"Último backup {self.shell.status_bar.last_backup}"
            )
        )
        return bar

    def _add_page(self, route: str, widget: QWidget) -> None:
        self._route_indexes[route] = self.stack.addWidget(widget)

    def _navigate(self, row: int) -> None:
        item = self.nav.item(row)
        if not item:
            return
        route = item.data(Qt.UserRole)
        if isinstance(route, str) and route.startswith("group:"):
            self._toggle_sidebar_group(route.removeprefix("group:"))
            return
        if route in self._route_indexes:
            self._current_route = route
            self.stack.setCurrentIndex(self._route_indexes[route])
            self._refresh_route(route)

    def _navigate_to_route(self, route: str) -> None:
        # Llegar aca con un filtro puesto significa que el operador quiere ir a
        # una pantalla puntual (un aviso, por ejemplo). Si esa pantalla esta
        # filtrada fuera, la fila no existe y la navegacion se pierde en
        # silencio: primero se levanta el filtro.
        if self._sidebar_query:
            self.sidebar_search.clear()
        for i in range(self.nav.count()):
            item = self.nav.item(i)
            if item and item.data(Qt.UserRole) == route:
                self.nav.setCurrentRow(i)
                return
        self._expand_group_for_route(route)
        for i in range(self.nav.count()):
            item = self.nav.item(i)
            if item and item.data(Qt.UserRole) == route:
                self.nav.setCurrentRow(i)
                return

    def _expand_group_for_route(self, route: str) -> None:
        if not self.shell or not self.shell.sidebar:
            return
        for section in self.shell.sidebar.sections:
            for item in section.items:
                if not item.children:
                    continue
                for child in item.children:
                    if child.route_key == route and self._expanded_sidebar_groups != {item.title}:
                        self._expanded_sidebar_groups = {item.title}
                        self._populate_sidebar()
                        return

    def _refresh_route(self, route: str) -> None:
        page_index = self._route_indexes.get(route)
        if page_index is None:
            return
        page = self.stack.widget(page_index)
        refresh = getattr(page, "refresh", None)
        if callable(refresh):
            refresh()

    def _refresh_master_routes(self) -> None:
        for route in ("clients", "salespeople", "addresses", "products", "vat_types", "carriers", "drivers", "trucks"):
            self._refresh_route(route)

    def _handle_dashboard_new_load_order(self) -> None:
        self._navigate_to_route("load_orders")
        page = self.stack.currentWidget()
        if page is None:
            return
        btn = page.findChild(QPushButton, "newLoadOrderButton")
        if btn and btn.isEnabled():
            btn.click()

    def _handle_dashboard_search_load_order(self) -> None:
        self._navigate_to_route("load_orders")
        page = self.stack.currentWidget()
        if page is None:
            return
        search_input = page.findChild(QLineEdit, "loadOrderSearchInput")
        if search_input:
            search_input.setFocus()
            search_input.selectAll()

    def _handle_dashboard_new_client(self) -> None:
        self._navigate_to_route("clients")
        page = self.stack.currentWidget()
        if page is None:
            return
        btn = page.findChild(QPushButton, "newClientButton")
        if btn and btn.isEnabled():
            btn.click()

    def _handle_dashboard_new_remittance(self) -> None:
        self._navigate_to_route("remittances")
        page = self.stack.currentWidget()
        if page is None:
            return
        btn = page.findChild(QPushButton, "newRemittanceButton")
        if btn and btn.isEnabled():
            btn.click()

    def _handle_dashboard_open_customer_ledger(self) -> None:
        self._navigate_to_route("customer_ledger")

    def _open_customer_ledger_for_client(self, client) -> None:
        self._navigate_to_route("customer_ledger")
        page = self.stack.currentWidget()
        if isinstance(page, CustomerLedgerPage):
            page.select_client(client)

    def _handle_dashboard_register_payment(self) -> None:
        self._open_payment_dialog(preset_client=None)

    def _handle_dashboard_due_report(self, preset: str | None = None) -> None:
        if (
            self.user is None
            or not self.user.active
            or not PermissionService().has_permission(
                self.user, "Inicio", "ver", "Pendientes"
            )
        ):
            QMessageBox.warning(
                self,
                "Vencimientos de cobranzas",
                "El usuario actual no tiene permiso para ver este informe.",
            )
            return
        dialog = CollectionDueReportDialog(self)
        dialog.apply_dashboard_preset(preset)
        dialog.exec_()

    def _on_global_search(self, search_input: QLineEdit) -> None:
        query = search_input.text().strip()
        if not query:
            return
        results = global_search_service.global_search(query)
        total = sum(len(v) for v in results.values())
        if total == 0:
            search_input.setStyleSheet("")
            search_input.setText("")
            search_input.setPlaceholderText("Sin resultados. Presione Escape para limpiar.")
            return
        dialog = _SearchResultsDialog(results, parent=self)
        if dialog.exec_() == QDialog.Accepted:
            result = dialog.selected_result()
            if result:
                self._navigate_to_search_result(result)

    def _navigate_to_search_result(self, result: dict) -> None:
        route = result.get("route")
        if route == "load_orders":
            self._navigate_to_route("load_orders")
        elif route in ("clients", "drivers", "carriers", "trucks"):
            self._navigate_to_route(route)

    def _customer_ledger_page(self) -> QWidget:
        return CustomerLedgerPage(
            current_user=self.shell.username,
            register_payment_callback=self._open_payment_dialog,
            create_manual_budget_callback=self._open_manual_budget_dialog,
            register_manual_debit_callback=self._open_manual_debit_dialog,
            register_manual_credit_callback=self._open_manual_credit_dialog,
            print_statement_callback=self._print_account_statement,
            whatsapp_statement_callback=self._share_account_statement_whatsapp,
            whatsapp_budget_callback=self._share_budget_whatsapp,
            print_budget_callback=self._print_budget_for_movement,
            print_envelope_callback=self._print_envelope_for_movement,
            email_statement_callback=self._email_account_statement,
            portfolio_print_callback=self._print_salesperson_portfolio,
            portfolio_whatsapp_callback=self._share_salesperson_portfolio_whatsapp,
            portfolio_email_callback=self._email_salesperson_portfolio,
            print_receipt_callback=(
                self._print_payment_receipt
                if _can_print_payment_receipts(self.user)
                else None
            ),
            annul_payment_callback=self._annul_payment,
            reverse_manual_debit_callback=self._reverse_manual_debit,
            reverse_manual_credit_callback=self._reverse_manual_credit,
            can_annul_payments=_can_annul_payments(self.user),
            parent=self,
        )

    def _print_account_statement(self, client) -> None:
        if not hasattr(self, "_print_output_dir"):
            self._print_output_dir = Path.cwd()
        try:
            pdf_path = account_statement_print_service.export_account_statement(client, self._print_output_dir)
        except Exception as exc:
            QMessageBox.warning(self, "Extracto", f"No se pudo generar el extracto: {exc}")
            return
        _open_print_output(pdf_path)

    def _export_salesperson_portfolio(self, summary: dict) -> Path | None:
        """Genera el PDF del resumen y lo deja en la carpeta de impresión."""
        if not hasattr(self, "_print_output_dir"):
            self._print_output_dir = Path.cwd()
        try:
            return salesperson_portfolio_print_service.export_salesperson_portfolio_report(
                report_type=summary.get("report_type"),
                salesperson=summary.get("salesperson"),
                rows=summary.get("rows") or [],
                output_dir=self._print_output_dir,
                label=summary.get("label"),
                slug=summary.get("slug"),
            )
        except Exception as exc:
            QMessageBox.warning(
                self, "Resumen de cartera", f"No se pudo generar el resumen: {exc}"
            )
            return None

    def _print_salesperson_portfolio(self, summary: dict) -> None:
        pdf_path = self._export_salesperson_portfolio(summary)
        if pdf_path is not None:
            _open_print_output(pdf_path)

    def _share_salesperson_portfolio_whatsapp(self, summary: dict) -> None:
        salesperson = summary.get("salesperson")
        if salesperson is None:
            return
        # Con el flag apagado es el telefono de siempre; con el flag encendido
        # es el WhatsApp dedicado del vendedor (#923).
        telefono_destino = prefill_vendedor(salesperson)
        if not telefono_destino:
            QMessageBox.warning(
                self,
                "WhatsApp",
                f"El vendedor {salesperson.name} no tiene un telefono cargado. "
                "Completelo en Maestros > Vendedores.",
            )
            return

        dialog = WhatsAppSendDialog(
            client_name=salesperson.name,
            phone=telefono_destino,
            parent=self,
        )
        if dialog.exec_() != QDialog.Accepted:
            return

        try:
            service = WhatsAppEnvioService()
            pdf_path = self._export_salesperson_portfolio(summary)
            if pdf_path is None:
                return
            envio = service.create_attempt(
                tipo_documento="resumen_cuenta_vendedor",
                documento_id=str(salesperson.id),
                destinatario=dialog.phone(),
                caption=dialog.caption(),
                pdf_path=pdf_path,
                usuario=self.user,
            )
        except Exception as exc:
            QMessageBox.warning(self, "WhatsApp", str(exc))
            return

        workers = getattr(self, "_account_statement_whatsapp_workers", set())
        self._account_statement_whatsapp_workers = workers
        worker = WhatsAppSendWorker(
            envio_id=envio.id,
            pdf_path=pdf_path,
            service=service,
        )
        workers.add(worker)
        worker.signals.succeeded.connect(
            lambda result: QMessageBox.information(
                self, "WhatsApp", f"El resumen fue enviado correctamente a {result}."
            )
        )
        worker.signals.failed.connect(
            lambda message: QMessageBox.warning(
                self, "WhatsApp", f"No se pudo enviar el resumen: {message}"
            )
        )
        worker.signals.finished.connect(lambda: workers.discard(worker))
        QThreadPool.globalInstance().start(worker)

    def _email_salesperson_portfolio(self, summary: dict) -> None:
        salesperson = summary.get("salesperson")
        if salesperson is None:
            return
        if not (salesperson.email or "").strip():
            QMessageBox.warning(
                self,
                "Correo",
                f"El vendedor {salesperson.name} no tiene un correo cargado. "
                "Completelo en Maestros > Vendedores.",
            )
            return

        pdf_path = self._export_salesperson_portfolio(summary)
        if pdf_path is None:
            return

        label = summary.get("label") or salesperson.name
        totals = salesperson_portfolio_print_service.portfolio_totals(
            summary.get("rows") or []
        )
        is_detailed = (
            summary.get("report_type")
            == salesperson_portfolio_print_service.REPORT_TYPE_DETAIL
        )
        # El resumen conserva el asunto actual; el detallado lo aclara.
        kind = " (detallado)" if is_detailed else ""
        subject = (
            f"Resumen de cuenta corriente{kind} - {label} - {date.today():%d/%m/%Y}"
        )
        body = (
            f"Hola {salesperson.name},\n\n"
            f"Adjuntamos el resumen de cuenta corriente de {label}: "
            f"{totals['clients_with_balance']} clientes con saldo sobre "
            f"{totals['clients']} de la cartera.\n\n"
            "Saludos.\nGRAEF HERMANOS S.R.L."
        )
        recipients = (salesperson.email.strip().lower(),)
        worker = _AccountStatementMailWorker(
            client_name=salesperson.name,
            recipients=recipients,
            subject=subject,
            pdf_path=pdf_path,
            body=body,
        )
        workers = getattr(self, "_account_statement_mail_workers", set())
        self._account_statement_mail_workers = workers
        workers.add(worker)
        worker.signals.succeeded.connect(
            lambda address: QMessageBox.information(
                self, "Correo", f"El resumen fue enviado correctamente a {address}."
            )
        )
        worker.signals.failed.connect(
            lambda message: QMessageBox.warning(self, "Correo", message)
        )
        worker.signals.finished.connect(lambda: workers.discard(worker))
        _start_mail_worker(worker)

    def _share_account_statement_whatsapp(self, client) -> None:
        if not hasattr(self, "_print_output_dir"):
            self._print_output_dir = Path.cwd()

        dialog = WhatsAppSendDialog(
            client_name=client.name,
            phone=_current_client_phone(client),
            parent=self,
        )
        if dialog.exec_() != QDialog.Accepted:
            return

        try:
            service = WhatsAppEnvioService()
            pdf_path = account_statement_print_service.export_account_statement(
                client, self._print_output_dir
            )
            envio = service.create_attempt(
                tipo_documento="extracto_cuenta",
                documento_id=str(client.id),
                destinatario=dialog.phone(),
                caption=dialog.caption(),
                pdf_path=pdf_path,
                usuario=self.user,
            )
        except Exception as exc:
            QMessageBox.warning(self, "WhatsApp", str(exc))
            return

        page = self.stack.currentWidget()
        button = (
            page.whatsapp_statement_button
            if isinstance(page, CustomerLedgerPage)
            else None
        )
        if button is not None:
            button.setEnabled(False)
            button.setText("Enviando...")

        worker = WhatsAppSendWorker(
            envio_id=envio.id,
            pdf_path=pdf_path,
            service=service,
        )
        workers = getattr(self, "_account_statement_whatsapp_workers", set())
        self._account_statement_whatsapp_workers = workers
        workers.add(worker)

        def _success(result) -> None:
            labels = {
                "queued": "encolado",
                "processing": "procesando",
                "accepted": "aceptado por WhatsApp",
                "delivered": "entregado",
                "read": "leído",
                "failed": "fallido",
            }
            status = labels.get(result.estado, result.estado)
            QMessageBox.information(
                self,
                "WhatsApp",
                f"PDF enviado al gateway. Estado: {status}.\n"
                f"Message ID: {result.message_id or '-'}",
            )

        def _failed(message: str) -> None:
            QMessageBox.warning(
                self,
                "WhatsApp",
                f"No se pudo completar el envío: {message}",
            )

        def _finished() -> None:
            workers.discard(worker)
            if button is not None:
                button.setText("Enviar por WhatsApp")
                button.setEnabled(True)

        worker.signals.succeeded.connect(_success)
        worker.signals.failed.connect(_failed)
        worker.signals.finished.connect(_finished)
        QThreadPool.globalInstance().start(worker)

    def _budget_for_movement(self, movement):
        if movement.budget_id is not None:
            return Budget.get_by_id(movement.budget_id)

        source_ref = str(movement.source_ref or "")
        if source_ref.startswith("Budget:"):
            try:
                budget_id = int(source_ref.split(":", 1)[1])
            except (TypeError, ValueError):
                budget_id = None
            if budget_id is not None:
                budget = Budget.get_or_none(Budget.id == budget_id)
                if budget is not None:
                    return budget

        if movement.load_order_id is not None:
            budget = Budget.get_or_none(
                (Budget.load_order == movement.load_order_id)
                & (Budget.client == movement.client_id)
                & (Budget.origin == Budget.ORIGIN_LOAD_ORDER)
            )
            if budget is not None:
                return budget
            return BudgetPrintService(
                current_user=self.shell.username
            ).budget_service.ensure_for_load_order_client(
                movement.load_order, movement.client
            )

        raise ValueError("El movimiento seleccionado no tiene un presupuesto asociado.")

    def _share_budget_whatsapp(self, movement) -> None:
        if not hasattr(self, "_print_output_dir"):
            self._print_output_dir = Path.cwd()

        try:
            budget = self._budget_for_movement(movement)
        except Exception as exc:
            QMessageBox.warning(self, "Presupuesto", str(exc))
            return

        client = budget.client
        dialog = WhatsAppSendDialog(
            client_name=client.name,
            phone=_current_client_phone(client),
            default_message=(
                f"Hola {client.name}. Le enviamos adjunto el presupuesto "
                f"{budget.display_number} de FEMAG con el detalle correspondiente. "
                "Ante cualquier consulta, quedamos a disposición."
            ),
            window_title="Enviar presupuesto por WhatsApp",
            parent=self,
        )
        if dialog.exec_() != QDialog.Accepted:
            return

        try:
            service = WhatsAppEnvioService()
            pdf_path = BudgetPrintService(
                current_user=self.shell.username
            ).export_pdf(budget, self._print_output_dir)
            envio = service.create_attempt(
                tipo_documento="presupuesto",
                documento_id=str(budget.id),
                destinatario=dialog.phone(),
                caption=dialog.caption(),
                pdf_path=pdf_path,
                usuario=self.user,
            )
        except Exception as exc:
            QMessageBox.warning(self, "WhatsApp", str(exc))
            return

        page = self.stack.currentWidget()
        action = (
            page.whatsapp_budget_action
            if isinstance(page, CustomerLedgerPage)
            else None
        )
        if action is not None:
            action.setEnabled(False)

        worker = WhatsAppSendWorker(
            envio_id=envio.id,
            pdf_path=pdf_path,
            service=service,
        )
        workers = getattr(self, "_budget_whatsapp_workers", set())
        self._budget_whatsapp_workers = workers
        workers.add(worker)

        def _success(result) -> None:
            labels = {
                "queued": "encolado",
                "processing": "procesando",
                "accepted": "aceptado por WhatsApp",
                "delivered": "entregado",
                "read": "leído",
                "failed": "fallido",
            }
            status = labels.get(result.estado, result.estado)
            QMessageBox.information(
                self,
                "WhatsApp",
                f"Presupuesto {budget.display_number} enviado. Estado: {status}.\n"
                f"Message ID: {result.message_id or '-'}",
            )

        def _failed(message: str) -> None:
            QMessageBox.warning(
                self,
                "WhatsApp",
                f"No se pudo enviar el presupuesto: {message}",
            )

        def _finished() -> None:
            workers.discard(worker)
            if isinstance(page, CustomerLedgerPage):
                page._sync_more_actions()

        worker.signals.succeeded.connect(_success)
        worker.signals.failed.connect(_failed)
        worker.signals.finished.connect(_finished)
        QThreadPool.globalInstance().start(worker)

    def _print_budget_for_movement(self, movement) -> None:
        """Reimprime el presupuesto ya persistido del movimiento, sin volver a
        impactar la cuenta corriente (#452)."""
        if not hasattr(self, "_print_output_dir"):
            self._print_output_dir = Path.cwd()

        try:
            budget = self._budget_for_movement(movement)
        except Exception as exc:
            QMessageBox.warning(self, "Presupuesto", str(exc))
            return

        try:
            pdf_path = BudgetPrintService(
                current_user=self.shell.username
            ).export_pdf(budget, self._print_output_dir)
        except Exception as exc:
            QMessageBox.warning(
                self, "Presupuesto", f"No se pudo generar el presupuesto: {exc}"
            )
            return
        _open_print_output(pdf_path)

    def _print_envelope_for_budget(self, budget) -> None:
        if not hasattr(self, "_print_output_dir"):
            self._print_output_dir = Path.cwd()
        try:
            pdf_path = EnvelopePrintService(
                current_user=self.shell.username
            ).export_envelope(budget, self._print_output_dir)
        except Exception as exc:
            QMessageBox.warning(
                self, "Sobre", f"No se pudo generar el sobre: {exc}"
            )
            return
        _open_print_output(pdf_path)

    def _print_envelope_for_movement(self, movement) -> None:
        """Genera el PDF del sobre del presupuesto guardado del movimiento (#740).

        No altera el presupuesto, ni el stock, ni la cuenta corriente: solo
        escribe el archivo del sobre y lo abre.
        """
        try:
            budget = self._budget_for_movement(movement)
        except Exception as exc:
            QMessageBox.warning(self, "Sobre", str(exc))
            return
        self._print_envelope_for_budget(budget)

    def _email_account_statement(self, client) -> None:
        if not hasattr(self, "_print_output_dir"):
            self._print_output_dir = Path.cwd()
        options = _active_client_email_options(client)
        if not options:
            QMessageBox.warning(
                self, "Correo", "El cliente no tiene un correo electronico configurado."
            )
            return
        dialog = _AccountStatementRecipientsDialog(
            client_name=client.name,
            options=options,
            parent=self,
        )
        if dialog.exec_() != QDialog.Accepted:
            return
        recipients = dialog.selected_recipients()
        subject = dialog.subject()
        try:
            pdf_path = account_statement_print_service.export_account_statement(
                client, self._print_output_dir
            )
        except Exception as exc:
            QMessageBox.warning(self, "Correo", str(exc))
            return
        worker = _AccountStatementMailWorker(
            client_name=client.name,
            recipients=recipients,
            subject=subject,
            pdf_path=pdf_path,
        )
        workers = getattr(self, "_account_statement_mail_workers", set())
        self._account_statement_mail_workers = workers
        workers.add(worker)
        worker.signals.succeeded.connect(
            lambda address: QMessageBox.information(
                self, "Correo", f"El extracto fue enviado correctamente a {address}."
            )
        )
        worker.signals.failed.connect(
            lambda message: QMessageBox.warning(self, "Correo", message)
        )
        worker.signals.finished.connect(lambda: workers.discard(worker))
        _start_mail_worker(worker)

    def _open_manual_budget_dialog(self, preset_client=None) -> None:
        if preset_client is None:
            return
        try:
            dialog = ManualBudgetDialog(
                client=preset_client,
                current_user=self.shell.username,
                parent=self,
            )
        except Exception as exc:
            QMessageBox.warning(
                self,
                "Presupuesto manual",
                f"No se pudo abrir el formulario: {exc}",
            )
            return
        if dialog.exec_() != QDialog.Accepted:
            return
        budget = dialog.budget()
        if budget is None:
            return
        if not hasattr(self, "_print_output_dir"):
            self._print_output_dir = Path.cwd()
        try:
            pdf_path = BudgetPrintService(
                current_user=self.shell.username
            ).export_pdf(budget, self._print_output_dir)
        except Exception:
            return
        _open_print_output(pdf_path)

    def _open_payment_dialog(self, preset_client=None) -> None:
        try:
            dialog = ClientPaymentDialog(
                current_user=self.shell.username,
                preset_client=preset_client,
                parent=self,
            )
        except Exception as exc:
            QMessageBox.warning(self, "Pago", f"No se pudo abrir el formulario: {exc}")
            return
        if dialog.exec_() == QDialog.Accepted:
            payment = dialog.registered_payment()
            if payment is not None:
                self._refresh_customer_ledger_after_payment()

    def _open_manual_debit_dialog(self, preset_client=None) -> None:
        try:
            dialog = ClientManualDebitDialog(
                current_user=self.shell.username,
                preset_client=preset_client,
                parent=self,
            )
        except Exception as exc:
            QMessageBox.warning(
                self, "Débito manual", f"No se pudo abrir el formulario: {exc}"
            )
            return
        if dialog.exec_() == QDialog.Accepted and dialog.registered_debit() is not None:
            self._refresh_customer_ledger_after_payment()

    def _open_manual_credit_dialog(self, preset_client=None) -> None:
        try:
            dialog = ClientManualCreditDialog(
                current_user=self.shell.username,
                preset_client=preset_client,
                parent=self,
            )
        except Exception as exc:
            QMessageBox.warning(
                self, "Crédito manual", f"No se pudo abrir el formulario: {exc}"
            )
            return
        if dialog.exec_() == QDialog.Accepted and dialog.registered_credit() is not None:
            self._refresh_customer_ledger_after_payment()

    def _print_payment_receipt(self, payment: ClientPayment) -> None:
        if not hasattr(self, "_print_output_dir"):
            self._print_output_dir = Path.cwd()
        try:
            pdf_path = PaymentReceiptPrintService(
                current_user=self.shell.username
            ).export_pdf(payment, self._print_output_dir)
        except Exception as exc:
            QMessageBox.warning(self, "Recibo", f"No se pudo generar el recibo: {exc}")
            return
        _open_print_output(pdf_path)

    def _annul_payment(self, payment: ClientPayment) -> None:
        if not _can_annul_payments(self.user):
            QMessageBox.warning(
                self,
                "Anular recibo",
                "Su usuario no tiene permiso para anular recibos.",
            )
            return

        dialog = AuditReasonDialog(
            title=f"Anular recibo {payment.receipt_number}",
            prompt=(
                "Indique el motivo de la anulación. Se generará un contra-asiento "
                "y el recibo original quedará conservado en la auditoría."
            ),
            confirm_text="Anular recibo",
            parent=self,
        )
        if dialog.exec_() != QDialog.Accepted:
            return

        try:
            ClientPaymentService(current_user=self.user.username).annul_payment(
                payment,
                authorized_by=self.user,
                reason=dialog.reason(),
            )
        except Exception as exc:
            QMessageBox.warning(self, "Anular recibo", str(exc))
            return
        QMessageBox.information(
            self,
            "Anular recibo",
            f"El recibo {payment.receipt_number} fue anulado y revertido.",
        )

    def _reverse_manual_debit(self, movement) -> None:
        dialog = AuditReasonDialog(
            title="Reversar débito manual",
            prompt=(
                "Indique el motivo del reverso. Se generará un movimiento inverso "
                "y el movimiento original permanecerá en el historial."
            ),
            confirm_text="Reversar débito",
            parent=self,
        )
        if dialog.exec_() != QDialog.Accepted:
            return
        try:
            ClientManualDebitService(
                current_user=self.shell.username
            ).reverse_manual_debit(
                movement,
                reason=dialog.reason(),
            )
        except Exception as exc:
            QMessageBox.warning(self, "Reversar débito", str(exc))
            return
        QMessageBox.information(
            self,
            "Reversar débito",
            "El débito manual fue reversado correctamente.",
        )

    def _reverse_manual_credit(self, movement) -> None:
        dialog = AuditReasonDialog(
            title="Reversar crédito manual",
            prompt=(
                "Indique el motivo del reverso. Se generará un movimiento inverso "
                "y el movimiento original permanecerá en el historial."
            ),
            confirm_text="Reversar crédito",
            parent=self,
        )
        if dialog.exec_() != QDialog.Accepted:
            return
        try:
            ClientManualCreditService(
                current_user=self.shell.username
            ).reverse_manual_credit(
                movement,
                reason=dialog.reason(),
            )
        except Exception as exc:
            QMessageBox.warning(self, "Reversar crédito", str(exc))
            return
        QMessageBox.information(
            self,
            "Reversar crédito",
            "El crédito manual fue reversado correctamente.",
        )

    def _refresh_customer_ledger(self) -> None:
        page = self.stack.widget(self._route_indexes.get("customer_ledger", -1))
        if isinstance(page, CustomerLedgerPage):
            page.refresh()

    def _refresh_customer_ledger_after_payment(self) -> None:
        self._refresh_customer_ledger()

    def _dashboard_page(self) -> QWidget:
        demo_mode = self.shell.connection_state == "Modo demo"
        spec = DashboardService().view_spec(demo_mode=demo_mode)
        page = _page(spec.title, "Vista general de actividad y accesos frecuentes")
        page.setObjectName("dashboardPage")
        page.layout().setContentsMargins(28, 26, 28, 28)
        page.layout().setSpacing(16)
        layout = page.layout()

        eyebrow = QLabel("OPERACIÓN EN TIEMPO REAL")
        eyebrow.setObjectName("dashboardEyebrow")
        layout.insertWidget(0, eyebrow)
        page.findChild(QLabel, "heading").setObjectName("dashboardHeading")
        page.findChild(QLabel, "subheading").setObjectName("dashboardSubheading")

        quick_actions_panel = QFrame()
        quick_actions_panel.setObjectName("dashboardQuickActions")
        quick_actions_layout = QVBoxLayout(quick_actions_panel)
        quick_actions_layout.setContentsMargins(16, 14, 16, 16)
        quick_actions_layout.setSpacing(10)
        quick_actions_heading = QLabel("Accesos rápidos")
        quick_actions_heading.setObjectName("dashboardQuickActionsTitle")
        quick_actions_layout.addWidget(quick_actions_heading)
        actions = QGridLayout()
        actions.setHorizontalSpacing(8)
        actions.setVerticalSpacing(8)
        for column in range(4):
            actions.setColumnStretch(column, 1)
        secondary_positions = ((0, 2), (0, 3), (1, 0), (1, 1), (1, 2), (1, 3))
        for index, action in enumerate(spec.quick_actions):
            button = QPushButton(action.title)
            button.setObjectName(f"dashboard{action.title.replace(' ', '')}")
            button.setProperty(
                "uiRole",
                "primary" if action.route_key == "load_orders.new" else "secondary",
            )
            button.setEnabled(action.enabled)
            button.setMinimumHeight(38)
            if not action.enabled:
                button.setProperty("dashboardState", "planned")
            if action.enabled and action.route_key:
                if action.route_key == "load_orders.new":
                    button.clicked.connect(self._handle_dashboard_new_load_order)
                elif action.route_key == "load_orders.search":
                    button.clicked.connect(self._handle_dashboard_search_load_order)
                elif action.route_key == "clients.new":
                    button.clicked.connect(self._handle_dashboard_new_client)
                elif action.route_key == "remittances.new":
                    button.clicked.connect(self._handle_dashboard_new_remittance)
                elif action.route_key == "customer_ledger.view":
                    button.clicked.connect(self._handle_dashboard_open_customer_ledger)
                elif action.route_key == "customer_ledger.register_payment":
                    button.clicked.connect(self._handle_dashboard_register_payment)
            if index == 0:
                actions.addWidget(button, 0, 0, 1, 2)
            else:
                row, column = secondary_positions[index - 1]
                actions.addWidget(button, row, column)
        quick_actions_layout.addLayout(actions)
        layout.addWidget(quick_actions_panel)

        cards = QGridLayout()
        cards.setHorizontalSpacing(10)
        cards.setVerticalSpacing(10)
        for index, (title, value) in enumerate(spec.summary_cards.items()):
            cards.setColumnStretch(index, 1)
            cards.addWidget(_dashboard_metric_card(title, str(value)), 0, index)
        layout.addLayout(cards)

        collection_title = QLabel("Cobranzas y cuentas corrientes")
        collection_title.setObjectName("dashboardCollectionsTitle")
        layout.addWidget(collection_title)

        collection_cards = QGridLayout()
        collection_cards.setHorizontalSpacing(10)
        preset_by_title = {
            "Deuda vencida": "overdue",
            "Vence hoy": "today",
            "Próximos 7 días": "next_7",
            "Próximos 30 días": "next_30",
        }

        def _money(value: float) -> str:
            return f"$ {value:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")

        for index, card in enumerate(spec.collection_cards):
            unit = card.unit if card.count == 1 else card.unit_plural
            button = QPushButton(
                f"{card.title}\n{_money(card.amount)}\n{card.count} {unit}"
            )
            if card.tooltip:
                button.setToolTip(card.tooltip)
            button.setObjectName(
                {
                    "Deuda vencida": "dashboardOverdueBudgetsCard",
                    "Vence hoy": "dashboardDueTodayCard",
                    "Próximos 7 días": "dashboardNext7Card",
                    "Próximos 30 días": "dashboardNext30Card",
                    "Saldo deudor clientes": "dashboardDebtorBalanceCard",
                }[card.title]
            )

            button.setMinimumHeight(92)
            button.setCursor(Qt.PointingHandCursor)
            if card.route_key == "customer_ledger":
                button.clicked.connect(self._handle_dashboard_open_customer_ledger)
            else:
                preset = preset_by_title.get(card.title)
                button.clicked.connect(
                    lambda _checked=False, selected=preset: self._handle_dashboard_due_report(selected)
                )
            collection_cards.addWidget(button, index // 5, index % 5)
        layout.addLayout(collection_cards)

        details = QHBoxLayout()
        details.setSpacing(12)

        def _build_due_panel(
            title: str,
            rows,
            *,
            overdue: bool,
            client_mode: bool = False,
        ) -> QFrame:
            panel = QFrame()
            panel.setObjectName(
                "dashboardOverduePanel" if overdue else "dashboardUpcomingPanel"
            )
            panel_layout = QVBoxLayout(panel)
            panel_layout.setContentsMargins(16, 15, 16, 15)
            panel_layout.setSpacing(10)
            heading = QLabel(title)
            heading.setObjectName("dashboardPanelTitle")
            panel_layout.addWidget(heading)
            caption = QLabel(
                "Vista rápida · top 5 clientes por saldo exigible vencido (neto de pagos)"
                if client_mode
                else "Vista rápida · últimos 5 documentos (importe del documento)"
            )
            caption.setObjectName("dashboardPanelCaption")
            panel_layout.addWidget(caption)

            headers = (
                ["Cliente", "Saldo vencido", "Días atraso", "Documentos"]
                if client_mode
                else ["Cliente", "Presupuesto", "Vencimiento", "Días", "Importe"]
            )
            table = QTableWidget(0, len(headers))
            table.setObjectName(
                "dashboardOverdueTable" if overdue else "dashboardUpcomingTable"
            )
            table.setHorizontalHeaderLabels(headers)
            table.verticalHeader().setVisible(False)
            table.setEditTriggers(QTableWidget.NoEditTriggers)
            table.setSelectionBehavior(QTableWidget.SelectRows)
            table.setSelectionMode(QTableWidget.SingleSelection)
            table.setAlternatingRowColors(True)
            table.setShowGrid(False)
            table.verticalHeader().setDefaultSectionSize(30)
            table.setMinimumHeight(210)
            table.setMaximumHeight(230)
            table.setRowCount(len(rows))
            for row_index, row in enumerate(rows):
                if client_mode:
                    days = int(row.get("max_days_overdue") or 0)
                    values = (
                        row.get("client_name") or "-",
                        _money(float(row.get("overdue_amount") or 0)),
                        "1 día" if days == 1 else f"{days} días",
                        str(int(row.get("document_count") or 0)),
                    )
                    right_aligned = (1, 3)
                else:
                    order_number = row.get("order_number")
                    order_text = (
                        f"OC-{order_number:06d}" if order_number is not None else "-"
                    )
                    delta = int(row.get("delta_days") or 0)
                    days_text = (
                        f"{abs(delta)} vencido(s)"
                        if delta < 0
                        else ("Hoy" if delta == 0 else f"{delta} día(s)")
                    )
                    values = (
                        row.get("client_name") or "-",
                        order_text,
                        row["due_date"].strftime("%d/%m/%Y"),
                        days_text,
                        _money(float(row.get("total_amount") or 0)),
                    )
                    right_aligned = (4,)
                for col, value in enumerate(values):
                    item = QTableWidgetItem(str(value))
                    if col in right_aligned:
                        item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                    table.setItem(row_index, col, item)
            header = table.horizontalHeader()
            header.setSectionResizeMode(0, QHeaderView.Stretch)
            for col in range(1, len(headers)):
                header.setSectionResizeMode(col, QHeaderView.ResizeToContents)
            panel_layout.addWidget(table)

            if not rows:
                empty = QLabel(
                    "No hay clientes con deuda vencida."
                    if client_mode
                    else (
                        "No hay presupuestos vencidos."
                        if overdue
                        else "No hay vencimientos próximos."
                    )
                )
                empty.setStyleSheet("color:#64748b;border:none;")
                panel_layout.addWidget(empty)

            buttons = QHBoxLayout()
            buttons.setSpacing(8)

            if client_mode:
                open_client = QPushButton("Ver cuenta del cliente")
                open_client.setProperty("uiRole", "secondary")
                open_client.setObjectName("dashboardOpenClientLedgerButton")
                open_client.setEnabled(False)

                def _open_client_row(row_index: int) -> None:
                    if not 0 <= row_index < len(rows):
                        return
                    client_id = rows[row_index].get("client_id")
                    if client_id is None:
                        return
                    client = Client.get_or_none(Client.id == client_id)
                    if client is not None:
                        self._open_customer_ledger_for_client(client)

                def _sync_open_client_button() -> None:
                    row_index = table.currentRow()
                    open_client.setEnabled(0 <= row_index < len(rows))

                table.itemSelectionChanged.connect(_sync_open_client_button)
                table.cellDoubleClicked.connect(
                    lambda row_index, _col: _open_client_row(row_index)
                )
                open_client.clicked.connect(
                    lambda _checked=False: _open_client_row(table.currentRow())
                )
                buttons.addWidget(open_client)

            open_report = QPushButton("Ver todos los vencimientos")
            open_report.setProperty("uiRole", "secondary")
            open_report.setObjectName(
                "dashboardOpenOverdueReportButton"
                if overdue
                else "dashboardOpenUpcomingReportButton"
            )
            open_report.clicked.connect(
                lambda _checked=False, selected=("overdue" if overdue else None):
                    self._handle_dashboard_due_report(selected)
            )
            buttons.addWidget(open_report)
            panel_layout.addLayout(buttons)
            return panel

        details.addWidget(
            _build_due_panel(
                "Deuda vencida por cliente",
                spec.overdue_client_rows,
                overdue=True,
                client_mode=True,
            ),
            1,
        )
        details.addWidget(
            _build_due_panel("Próximos vencimientos", spec.upcoming_rows, overdue=False),
            1,
        )
        layout.addLayout(details)

        layout.addStretch(1)

        scroll = QScrollArea()
        scroll.setObjectName("dashboardScrollArea")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setWidget(page)
        return scroll

    def _table_page(self, title: str, columns: list[str], rows: list[list[str]]) -> QWidget:
        page = _page(title, "Listado maestro de consulta rápida")
        layout = page.layout()
        layout.addWidget(QLabel(f"Buscar en {title.lower()}..."))
        table = QTableWidget(len(rows), len(columns))
        table.setHorizontalHeaderLabels(columns)
        for r, row in enumerate(rows):
            for c, value in enumerate(row):
                table.setItem(r, c, QTableWidgetItem(value))
        layout.addWidget(table)
        layout.addStretch(1)
        return page

    def _load_order_page(self) -> QWidget:
        spec = build_load_order_workspace_spec()
        page = _page(spec.title, spec.subtitle)
        page.setObjectName("loadOrdersPage")
        layout = page.layout()
        service = LoadOrderService(current_user=self.shell.username)
        closure_service = LoadOrderClosureService(current_user=self.shell.username)
        traceability_service = LoadOrderTraceabilityService(
            current_user=self.shell.username
        )
        operation_service = LoadOrderOperationService(
            current_user=self.shell.username,
            prints_dir=LOAD_ORDER_PRINTS_DIR,
        )
        repair_service = LoadOrderLedgerRepairService(
            current_user=self.shell.username
        )
        selected_order_id: dict[str, int | None] = {"value": None}
        refreshing_selection: dict[str, bool] = {"value": False}

        layout.addWidget(_load_order_metrics_strip(service))

        feedback = FormFeedback("loadOrderFeedback")

        left_panel = QFrame()
        left_panel.setObjectName("contentPanel")
        left_layout = QVBoxLayout(left_panel)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(0)

        actions = FlowLayout()
        actions.setContentsMargins(10, 10, 10, 6)
        actions.setSpacing(8)
        new_button = _action_button("newLoadOrderButton", "Nuevo")
        edit_button = _action_button("editLoadOrderButton", "Editar", secondary=True)
        history_button = _action_button("historyLoadOrderButton", "Historial", secondary=True)
        issue_button = _action_button("issueLoadOrderButton", "Emitir")
        close_button = _action_button("closeLoadOrderButton", "Cerrar")
        annul_button = _action_button("annulLoadOrderButton", "Anular")
        print_button = _action_button("printLoadOrderButton", "Imprimir")
        reprint_button = _action_button("reprintLoadOrderButton", "Reimprimir", secondary=True)
        budget_button = _action_button("budgetLoadOrderButton", "Presupuesto", secondary=True)
        traceability_button = _action_button(
            "editLoadOrderTraceabilityButton", "Lote / fecha", secondary=True
        )
        capture_button = _action_button(
            "aiCaptureLoadOrderButton", "Importar foto/PDF", secondary=True
        )
        _set_button_icon(new_button, QStyle.SP_FileIcon)
        _set_button_icon(edit_button, QStyle.SP_FileDialogDetailedView)
        _set_button_icon(issue_button, QStyle.SP_DialogApplyButton)
        _set_button_icon(close_button, QStyle.SP_DialogCloseButton)
        _set_button_icon(print_button, QStyle.SP_FileDialogContentsView)
        _set_button_icon(reprint_button, QStyle.SP_BrowserReload)
        _set_button_icon(budget_button, QStyle.SP_FileDialogInfoView)
        _set_button_icon(traceability_button, QStyle.SP_DialogSaveButton)
        _set_button_icon(capture_button, QStyle.SP_FileDialogStart)
        _set_button_icon(annul_button, QStyle.SP_TrashIcon)
        can_reprint = _can_reprint_load_orders(self.user)
        reprint_button.setVisible(can_reprint)
        can_edit_traceability = _can_edit_load_order_traceability(self.user)
        traceability_button.setVisible(can_edit_traceability)
        capture_button.setVisible(can_edit_traceability)
        search_input = QLineEdit()
        search_input.setObjectName("loadOrderSearchInput")
        search_input.setPlaceholderText("Buscar orden, cliente, destino, producto, chofer...")
        search_input.setMinimumWidth(220)
        search_button = _action_button("searchLoadOrderButton", "Buscar", secondary=True)
        _set_button_icon(search_button, QStyle.SP_FileDialogContentsView)
        # El botón de administración va PRIMERO: al final de la fila quedaba
        # fuera de pantalla en ventanas angostas (esa fila es más ancha que la
        # ventana y el botón se caía por la derecha), y justo cuando hay plata
        # sin registrar es cuando hay que llegar rápido.
        repair_button, refresh_repair_count = _ledger_repair_button(self, actions)
        for button in (
            new_button,
            edit_button,
            history_button,
            issue_button,
            close_button,
            print_button,
            reprint_button,
            budget_button,
            traceability_button,
            capture_button,
            annul_button,
        ):
            actions.addWidget(button)
        actions.addStretch(1)

        search_row = QHBoxLayout()
        search_row.setContentsMargins(10, 0, 10, 10)
        search_row.setSpacing(8)
        search_row.addWidget(search_input, 1)
        search_row.addWidget(search_button)
        agenda_button = _action_button("ordersClientAgendaButton", "Agenda del cliente", secondary=True)
        search_row.addWidget(agenda_button)

        pagination_row = QHBoxLayout()
        pagination_row.setContentsMargins(10, 0, 10, 10)
        pagination_row.setSpacing(8)
        previous_page_button = _action_button(
            "previousLoadOrderPageButton", "Anterior", secondary=True
        )
        next_page_button = _action_button(
            "nextLoadOrderPageButton", "Siguiente", secondary=True
        )
        page_label = QLabel("Página 1 de 1 · 0 órdenes")
        page_label.setObjectName("loadOrderPageLabel")
        pagination_row.addWidget(previous_page_button)
        pagination_row.addWidget(next_page_button)
        pagination_row.addStretch(1)
        pagination_row.addWidget(page_label)

        left_layout.addLayout(actions)
        left_layout.addLayout(search_row)
        left_layout.addWidget(feedback)

        table = QTableWidget(0, len(spec.table_columns))
        table.setObjectName("loadOrdersTable")
        table.setHorizontalHeaderLabels(spec.table_columns)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        for column, width in enumerate((105, 90, 135, 135, 135, 190, 105, 145)):
            table.setColumnWidth(column, width)
        table.verticalHeader().setVisible(False)
        table.setShowGrid(False)
        table.setSelectionBehavior(QTableWidget.SelectRows)
        table.setAlternatingRowColors(True)
        left_layout.addWidget(table, 1)
        left_layout.addLayout(pagination_row)
        layout.addWidget(left_panel, 1)

        page_state = {"page": 1, "page_size": 50, "total": 0, "pages": 1}

        def refresh(*, query: str | None = None, page_number: int | None = None) -> None:
            query = (query if query is not None else search_input.text()).strip()
            if page_number is not None:
                page_state["page"] = max(1, int(page_number))

            if hasattr(service, "list_orders_page"):
                rows, total = service.list_orders_page(
                    page=page_state["page"],
                    page_size=page_state["page_size"],
                    search=query,
                )
            else:
                rows = service.list_orders(limit=page_state["page_size"]) if hasattr(service, "list_orders") else []
                total = len(rows)

            page_state["total"] = total
            page_state["pages"] = max(
                1,
                (total + page_state["page_size"] - 1) // page_state["page_size"],
            )
            if page_state["page"] > page_state["pages"]:
                page_state["page"] = page_state["pages"]
                if hasattr(service, "list_orders_page"):
                    rows, total = service.list_orders_page(
                        page=page_state["page"],
                        page_size=page_state["page_size"],
                        search=query,
                    )
                    page_state["total"] = total

            if not hasattr(service, "list_orders"):
                feedback.show_info("Listado operativo pendiente de la capa funcional correspondiente.")

            snapshots = (
                service.build_grid_snapshots(rows)
                if hasattr(service, "build_grid_snapshots")
                else {}
            )
            page_label.setText(
                f"Página {page_state['page']} de {page_state['pages']} · "
                f"{page_state['total']} orden(es)"
            )
            # El número de órdenes sin cuenta corriente va EN el botón: es la
            # señal de que hay plata que no está registrada, sin que nadie
            # tenga que abrir el diálogo para enterarse.
            refresh_repair_count()
            previous_page_button.setEnabled(page_state["page"] > 1)
            next_page_button.setEnabled(page_state["page"] < page_state["pages"])
            selected_id = selected_order_id["value"] if selected_order_id["value"] is not None else None
            if rows and not any(order.id == selected_id for order in rows):
                selected_id = rows[0].id
                selected_order_id["value"] = selected_id
            selected_ids = {selected_id} if selected_id is not None else set()
            refreshing_selection["value"] = True
            try:
                table.clearSpans()
                table.setRowCount(0)
                table.setRowCount(len(rows) + len(selected_ids))
                visual_row = 0
                selected_row = 0
                for order in rows:
                    snapshot = snapshots.get(order.id) or {}
                    composition = snapshot.get("composition")
                    if composition is None:
                        composition = service.composition(order)
                    values = (
                        _format_order_number(order.order_number),
                        order.date.strftime("%d/%m/%Y"),
                        snapshot.get("clients_summary", ""),
                        snapshot.get("deliveries_summary", ""),
                        snapshot.get("products_summary", ""),
                        _load_order_pallet_progress_from_composition(composition),
                        _display_status(order.status),
                        "",
                    )
                    for column, value in enumerate(values):
                        table.setItem(visual_row, column, QTableWidgetItem(value))
                    table.item(visual_row, 0).setData(Qt.UserRole, order.id)
                    table.item(visual_row, 6).setForeground(
                        _status_color(order.status, self.theme)
                    )
                    has_pallets = bool(composition.pallets)
                    pallet_action = _action_button(
                        f"prepareLoadOrderPalletsButton{order.id}",
                        _load_order_pallet_action_text_from_composition(order, composition),
                        secondary=has_pallets,
                    )
                    pallet_action.setEnabled(order.is_unissued or has_pallets)
                    pallet_action.clicked.connect(
                        lambda _checked=False, order_id=order.id: open_pallets_for_order(order_id)
                    )
                    table.setCellWidget(visual_row, 7, pallet_action)
                    if order.id == selected_id:
                        selected_row = visual_row
                        visual_row += 1
                        _add_load_order_detail_row(
                            table,
                            visual_row,
                            order,
                            open_detail_dialog,
                            snapshot=snapshot,
                        )
                    visual_row += 1
                if rows:
                    table.setCurrentCell(selected_row, 0)
                else:
                    selected_order_id["value"] = None
                    clear_detail()
            finally:
                refreshing_selection["value"] = False
            if rows:
                load_selected(selected_row, rebuild_detail=False)

        def selected_order() -> LoadOrder | None:
            if selected_order_id["value"] is None:
                return None
            return LoadOrder.get_by_id(selected_order_id["value"])

        def open_order_agenda():
            order = selected_order()
            if order is None:
                feedback.show_warning("Seleccione una orden para consultar la agenda.")
                return
            clients = {destination.client_id: destination.client for destination in order.destinations}
            if not clients:
                feedback.show_info("La orden no tiene clientes.")
                return
            options = {f"{client.name} (ID {client.id})": client.id for client in clients.values()}
            if len(options) == 1:
                client_id = next(iter(options.values()))
            else:
                label, accepted = QInputDialog.getItem(self, "Agenda", "Seleccione el cliente:", list(options), 0, False)
                if not accepted:
                    return
                client_id = options[label]
            from app.ui.client_agenda_dialog import ClientAgendaDialog
            ClientAgendaDialog(client_id, self.user.username, self).exec_()

        agenda_button.clicked.connect(open_order_agenda)

        def load_selected(row: int, *, rebuild_detail: bool = True) -> None:
            if refreshing_selection["value"]:
                return
            if row < 0:
                return
            item = table.item(row, 0)
            if item is None:
                return
            order = LoadOrder.get_by_id(item.data(Qt.UserRole))
            previous_id = selected_order_id["value"]
            selected_order_id["value"] = order.id
            if rebuild_detail and previous_id != order.id:
                refresh()
                return
            set_action_state(order)

        def clear_detail() -> None:
            issue_button.setEnabled(False)
            issue_button.setToolTip("Seleccione una orden pendiente para emitir.")
            edit_button.setEnabled(False)
            edit_button.setToolTip("Seleccione una orden pendiente para editar.")
            history_button.setEnabled(False)
            history_button.setToolTip("Seleccione una orden para ver su historial.")
            close_button.setEnabled(False)
            close_button.setToolTip("Seleccione una orden emitida para cerrar.")
            reprint_button.setEnabled(False)
            reprint_button.setToolTip("Seleccione una orden con impresión original.")
            traceability_button.setEnabled(False)
            traceability_button.setToolTip(
                "Seleccione una orden para corregir lote y fechas."
            )
            capture_button.setEnabled(False)
            capture_button.setToolTip(
                "Seleccione una orden para importar lote y fechas desde una foto o PDF."
            )

        def set_action_state(order: LoadOrder) -> None:
            is_pending = order.is_unissued
            is_issued = order.status == LoadOrder.STATUS_ISSUED
            is_annulled = order.status == LoadOrder.STATUS_ANNULLED
            issue_button.setEnabled(is_pending)
            edit_button.setEnabled(is_pending)
            history_button.setEnabled(True)
            history_button.setToolTip("Ver la trazabilidad completa de la orden seleccionada.")
            close_button.setEnabled(is_issued)
            has_original_print = _has_printed_load_order(order)
            reprint_button.setEnabled(can_reprint and has_original_print)
            traceability_button.setEnabled(can_edit_traceability and not is_annulled)
            capture_button.setEnabled(can_edit_traceability and not is_annulled)
            if is_annulled:
                traceability_button.setToolTip(
                    "No se puede editar la trazabilidad de una orden anulada."
                )
                capture_button.setToolTip(
                    "No se puede importar lote y fechas en una orden anulada."
                )
            else:
                traceability_button.setToolTip(
                    "Corregir lote y fechas de cada contenido de la orden."
                )
                capture_button.setToolTip(
                    "Importar lote y fechas desde una foto o PDF de la orden."
                )
            if has_original_print:
                reprint_button.setToolTip("Generar una copia marcada de la impresión original.")
            else:
                reprint_button.setToolTip("Primero imprima la orden original.")
            if is_pending:
                issue_button.setToolTip("Emitir la orden seleccionada.")
                edit_button.setToolTip("Editar la orden pendiente seleccionada.")
                close_button.setToolTip("Primero emita la orden para poder cerrarla.")
            elif order.status == LoadOrder.STATUS_ISSUED:
                issue_button.setToolTip("La orden ya esta emitida.")
                edit_button.setToolTip("Solo se pueden editar ordenes pendientes.")
                close_button.setToolTip("Cerrar la orden y liberar el chofer si no tiene otra carga activa.")
            else:
                issue_button.setToolTip("Solo se pueden emitir ordenes pendientes.")
                edit_button.setToolTip("Solo se pueden editar ordenes pendientes.")
                close_button.setToolTip("Solo se pueden cerrar ordenes emitidas.")

        def open_detail_dialog() -> None:
            order = selected_order()
            if order is None:
                feedback.show_warning("Seleccione una orden para ver el detalle.", focus_widget=table)
                return
            LoadOrderDetailDialog(order, self).exec_()

        def open_history_dialog() -> None:
            order = selected_order()
            if order is None:
                feedback.show_warning("Seleccione una orden para ver su historial.", focus_widget=table)
                return
            LoadOrderHistoryDialog(order, self).exec_()

        def open_traceability_dialog() -> None:
            order = selected_order()
            if order is None:
                feedback.show_warning(
                    "Seleccione una orden para corregir lote y fechas.",
                    focus_widget=table,
                )
                return
            if not can_edit_traceability:
                feedback.show_error(
                    "No tiene permiso para cargar lote y fechas en ordenes de carga.",
                    focus_widget=table,
                )
                return
            if order.status == LoadOrder.STATUS_ANNULLED:
                feedback.show_warning(
                    "No se puede editar la trazabilidad de una orden anulada.",
                    focus_widget=table,
                )
                return
            dialog = LoadOrderTraceabilityDialog(traceability_service, order, self)
            if dialog.exec_() != QDialog.Accepted:
                return
            if dialog.updated_count:
                feedback.show_success(
                    "Lote y fecha actualizados. Pendiente de sincronización con la nube."
                )
            else:
                feedback.show_info("No hubo cambios en lote o fechas.")
            refresh()

        def open_capture() -> None:
            order = selected_order()
            if order is None:
                feedback.show_warning(
                    "Seleccione una orden para importar lote y fechas.",
                    focus_widget=table,
                )
                return
            if not can_edit_traceability:
                feedback.show_error(
                    "No tiene permiso para cargar lote y fechas en ordenes de carga.",
                    focus_widget=table,
                )
                return
            if order.status == LoadOrder.STATUS_ANNULLED:
                feedback.show_warning(
                    "No se puede importar lote y fechas en una orden anulada.",
                    focus_widget=table,
                )
                return
            url = ai_capture_url(order)
            if not url:
                feedback.show_warning(
                    "Configure la URL del servidor web en Configuración > Parámetros > Servidor web "
                    "antes de importar desde foto o PDF.",
                    focus_widget=table,
                )
                return
            webbrowser.open(url)

        def open_new_order_dialog() -> None:
            dialog = LoadOrderEntryDialog(service, self.shell.username, self)
            if dialog.exec_() == QDialog.Accepted and dialog.created_order is not None:
                selected_order_id["value"] = dialog.created_order.id
                refresh()
                feedback.show_success(
                    f"Orden {_format_order_number(dialog.created_order.order_number)} guardada."
                )

        def open_edit_order_dialog() -> None:
            order = selected_order()
            if order is None:
                feedback.show_warning("Seleccione una orden para editar.", focus_widget=table)
                return
            if not order.is_unissued:
                feedback.show_warning("Solo se pueden editar ordenes pendientes.", focus_widget=table)
                return
            dialog = LoadOrderEntryDialog(service, self.shell.username, self, order=order)
            if dialog.exec_() == QDialog.Accepted and dialog.created_order is not None:
                selected_order_id["value"] = dialog.created_order.id
                refresh()
                feedback.show_success(
                    f"Orden {_format_order_number(dialog.created_order.order_number)} actualizada."
                )

        def open_pallets_dialog() -> None:
            order = selected_order()
            if order is None:
                feedback.show_warning(
                    "Seleccione una orden para preparar sus pallets.", focus_widget=table
                )
                return
            if order.is_unissued:
                try:
                    service.validate_merchandise_uniqueness(order)
                except ValueError as exc:
                    feedback.show_error(
                        f"No se pueden armar los pallets: {exc} Edite la orden para corregirla."
                    )
                    return
            if not order.is_unissued and not order.pallets.exists():
                feedback.show_warning(
                    "La orden seleccionada no tiene pallets para consultar.", focus_widget=table
                )
                return
            read_only = not order.is_unissued
            dialog = LoadOrderPalletDialog(service, order, self, read_only=read_only)
            if dialog.exec_() == QDialog.Accepted:
                selected_order_id["value"] = order.id
                refresh()
                feedback.show_success(
                    f"Pallets de la orden {_format_order_number(order.order_number)} guardados."
                )

        def open_pallets_for_order(order_id: int) -> None:
            selected_order_id["value"] = order_id
            open_pallets_dialog()

        def issue() -> None:
            order = selected_order()
            if order is None:
                feedback.show_warning("Seleccione una orden para emitir.", focus_widget=table)
                return
            try:
                issued = emit_order_with_stock_check(
                    operation_service, order, parent=page
                )
            except Exception as exc:
                feedback.show_error(str(exc), focus_widget=table)
                return
            if issued is None:
                # El operador cancelo el aviso de stock insuficiente: la orden
                # queda como estaba, sin tocar ningun libro.
                return
            feedback.show_success(
                f"Orden {_format_order_number(issued.order_number)} emitida."
            )
            selected_order_id["value"] = issued.id
            refresh()

        def annul() -> None:
            order = selected_order()
            if order is None:
                feedback.show_warning("Seleccione una orden para anular.", focus_widget=table)
                return
            if not _can_annul_load_orders(self.user):
                feedback.show_error("No tiene permiso para anular ordenes de carga.", focus_widget=table)
                return
            dialog = LoadOrderAnnulDialog(order, self)
            if dialog.exec_() != QDialog.Accepted:
                return
            try:
                annulled = operation_service.annul(
                    order,
                    reason=dialog.reason(),
                )
                feedback.show_success(
                    f"Orden {_format_order_number(annulled.order_number)} anulada."
                )
                selected_order_id["value"] = annulled.id
                refresh()
            except Exception as exc:
                feedback.show_error(str(exc), focus_widget=table)

        def close_order() -> None:
            order = selected_order()
            if order is None:
                feedback.show_warning("Seleccione una orden para cerrar.", focus_widget=table)
                return
            if order.status != LoadOrder.STATUS_ISSUED:
                feedback.show_warning("Solo se pueden cerrar ordenes emitidas.", focus_widget=table)
                return
            dialog = LoadOrderClosureDialog(
                order=order,
                current_user=self.shell.username,
                service=closure_service,
                parent=self,
            )
            if dialog.exec_() == QDialog.Accepted and dialog.closure() is not None:
                closure = dialog.closure()
                closed = LoadOrder.get_by_id(closure.order.id)
                payment_status = closure_service.payment_status(closure).replace("_", " ")
                feedback.show_success(
                    f"Orden {_format_order_number(closed.order_number)} cerrada: {payment_status}."
                )
                selected_order_id["value"] = closed.id
                refresh()

        def print_order() -> None:
            order = selected_order()
            if order is None:
                feedback.show_warning("Seleccione una orden para imprimir.", focus_widget=table)
                return
            try:
                path = operation_service.print_order(order)
                resolved_path = Path(path).resolve()
                feedback.show_success(f"PDF generado correctamente: {resolved_path}")

                # Preguntar antes de abrir el visor externo del PDF. En Windows el visor
                # toma el foco inmediatamente y el diálogo modal de Qt puede quedar detrás,
                # dando la impresión de que la pregunta nunca apareció.
                export_excel = QMessageBox.question(
                    page,
                    "Exportar armado de pallets",
                    "¿Desea exportar el armado de pallets a Excel para editarlo fuera de FEMAG?",
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.No,
                )

                excel_path = None
                if export_excel == QMessageBox.Yes:
                    excel_path = operation_service.export_pallet_layout_xlsx(order).resolve()
                    feedback.show_success(
                        f"PDF generado correctamente: {resolved_path}\n"
                        f"Excel de armado de pallets generado: {excel_path}"
                    )

                try:
                    _open_print_output(resolved_path)
                except Exception as open_exc:
                    feedback.show_warning(
                        f"PDF generado correctamente: {resolved_path}. "
                        f"No se pudo abrir automaticamente: {open_exc}"
                    )

                if excel_path is not None:
                    try:
                        _open_print_output(excel_path)
                    except Exception as open_exc:
                        feedback.show_warning(
                            f"Excel generado correctamente: {excel_path}. "
                            f"No se pudo abrir automaticamente: {open_exc}"
                        )
                set_action_state(order)
            except Exception as exc:
                feedback.show_error(str(exc), focus_widget=table)

        def reprint_order() -> None:
            order = selected_order()
            if order is None:
                feedback.show_warning("Seleccione una orden para reimprimir.", focus_widget=table)
                return
            try:
                path = operation_service.reprint_order(order, can_reprint=can_reprint)
                resolved_path = Path(path).resolve()
                feedback.show_success(f"Reimpresión generada correctamente: {resolved_path}")
                try:
                    _open_print_output(resolved_path)
                except Exception as open_exc:
                    feedback.show_warning(
                        f"Reimpresión generada correctamente: {resolved_path}. "
                        f"No se pudo abrir automaticamente: {open_exc}"
                    )
                set_action_state(order)
            except Exception as exc:
                feedback.show_error(str(exc), focus_widget=table)

        def print_budget() -> None:
            order = selected_order()
            if order is None:
                feedback.show_warning("Seleccione una orden para presupuestar.", focus_widget=table)
                return
            try:
                # Los presupuestos y los sobres salen en la misma operacion
                # (#740). La llamada de presupuestos queda tal cual estaba.
                paths = operation_service.export_budgets(order)
                envelopes = operation_service.export_envelopes(order)
                if not paths:
                    feedback.show_warning(
                        "La orden no tiene presupuestos para generar.", focus_widget=table
                    )
                    return
                resolved_paths = [Path(path).resolve() for path in paths]
                mensaje = (
                    f"Se generaron {len(resolved_paths)} presupuesto(s) separados, "
                    "uno por presupuesto."
                )
                if envelopes.paths:
                    mensaje += (
                        f" Se generaron {len(envelopes.paths)} sobre(s), "
                        "uno por presupuesto."
                    )
                if envelopes.failures:
                    feedback.show_warning(
                        mensaje
                        + " Sobres que no se pudieron generar: "
                        + "; ".join(
                            f"{fallo.client_name} ({fallo.reason})"
                            for fallo in envelopes.failures
                        ),
                        focus_widget=table,
                    )
                else:
                    feedback.show_success(mensaje)
                for resolved in resolved_paths:
                    try:
                        _open_print_output(resolved)
                    except Exception:
                        pass
                # Los sobres se abren tambien: son los papelitos que hay que
                # rotular y imprimir en la Epson.
                for envelope in envelopes.paths:
                    try:
                        _open_print_output(Path(envelope).resolve())
                    except Exception:
                        pass
            except Exception as exc:
                feedback.show_error(str(exc), focus_widget=table)

        def search_orders() -> None:
            query = search_input.text().strip()
            page_state["page"] = 1
            refresh(query=query, page_number=1)
            if query:
                feedback.show_info(
                    f"Buscar '{query}': {page_state['total']} resultado(s)."
                )
            else:
                feedback.show_info(
                    f"Buscar: {page_state['total']} orden(es)."
                )

        def previous_page() -> None:
            if page_state["page"] <= 1:
                return
            refresh(page_number=page_state["page"] - 1)

        def next_page() -> None:
            if page_state["page"] >= page_state["pages"]:
                return
            refresh(page_number=page_state["page"] + 1)

        def repair_ledger() -> None:
            """Reparación de órdenes emitidas sin cuenta corriente (sólo admin)."""
            if not PermissionService.is_administrator(self.user):
                feedback.show_error(
                    "Sólo un administrador puede reparar órdenes emitidas.",
                    focus_widget=table,
                )
                return
            dialog = LoadOrderLedgerRepairDialog(self.shell.username, self, user=self.user)
            dialog.exec_()
            if dialog.repaired:
                self._refresh_customer_ledger()
                refresh()
                feedback.show_success(
                    "Orden(es) reparada(s): " + ", ".join(dialog.repaired) + "."
                )

        table.currentCellChanged.connect(lambda row, _column, _previous_row, _previous_column: load_selected(row))
        new_button.clicked.connect(open_new_order_dialog)
        edit_button.clicked.connect(open_edit_order_dialog)
        history_button.clicked.connect(open_history_dialog)
        search_button.clicked.connect(search_orders)
        search_input.returnPressed.connect(search_orders)
        previous_page_button.clicked.connect(previous_page)
        next_page_button.clicked.connect(next_page)
        issue_button.clicked.connect(issue)
        close_button.clicked.connect(close_order)
        annul_button.clicked.connect(annul)
        print_button.clicked.connect(print_order)
        reprint_button.clicked.connect(reprint_order)
        budget_button.clicked.connect(print_budget)
        traceability_button.clicked.connect(open_traceability_dialog)
        capture_button.clicked.connect(open_capture)
        repair_button.clicked.connect(repair_ledger)
        refresh()
        return page

    def _placeholder_page(self) -> QWidget:
        page = _page("Módulo futuro")
        page.layout().addWidget(QLabel(future_module_message()))
        page.layout().addStretch(1)
        return page

    def _legacy_dbf_import_page(self) -> QWidget:
        page = _page("Importación DBF", "Carga de maestros desde el sistema anterior")
        layout = page.layout()
        title = QLabel("Maestros habilitados: clientes, transportistas, choferes, camiones y productos")
        title.setObjectName("legacyDbfImportTitle")
        title.setWordWrap(True)
        layout.addWidget(title)

        form = QFrame()
        form.setObjectName("formSection")
        form_layout = QGridLayout(form)
        form_layout.setContentsMargins(12, 12, 12, 12)
        form_layout.setHorizontalSpacing(10)
        form_layout.setVerticalSpacing(8)

        path_inputs: dict[str, QLineEdit] = {}
        for row, (entity, label, object_name) in enumerate(_legacy_dbf_entities()):
            form_layout.addWidget(QLabel(label), row, 0)
            path_input = QLineEdit()
            path_input.setObjectName(object_name)
            path_input.setPlaceholderText(r"C:\legacy\archivo.dbf")
            browse = _action_button(f"{object_name}BrowseButton", "Examinar", secondary=True)
            browse.clicked.connect(lambda _checked=False, target=path_input: _select_dbf_file(target, self))
            form_layout.addWidget(path_input, row, 1)
            form_layout.addWidget(browse, row, 2)
            path_inputs[entity] = path_input

        encoding_row = len(path_inputs)
        form_layout.addWidget(QLabel("Encoding"), encoding_row, 0)
        encoding_input = QLineEdit("cp1252")
        encoding_input.setObjectName("dbfEncodingInput")
        form_layout.addWidget(encoding_input, encoding_row, 1)

        source_row = encoding_row + 1
        form_layout.addWidget(QLabel("Sistema origen"), source_row, 0)
        source_input = QLineEdit("legacy_dbf")
        source_input.setObjectName("dbfSourceSystemInput")
        form_layout.addWidget(source_input, source_row, 1)
        layout.addWidget(form)

        actions = QHBoxLayout()
        run_button = _action_button("runLegacyDbfImportButton", "Importar DBF")
        actions.addWidget(run_button)
        actions.addStretch(1)
        layout.addLayout(actions)

        feedback = FormFeedback("legacyDbfImportFeedback")
        feedback.show_info("Seleccione uno o más DBF para ejecutar la importación.")
        layout.addWidget(feedback)

        table = QTableWidget(0, 6)
        table.setObjectName("legacyDbfImportSummaryTable")
        table.setHorizontalHeaderLabels(
            ["Entidad", "Creados", "Actualizados", "Omitidos", "Advertencias", "Errores"]
        )
        table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        # Alto minimo util: dentro del area desplazable la tabla se lleva el
        # espacio sobrante, pero nunca debe quedar como una franja de 26 px.
        table.setMinimumHeight(150)
        layout.addWidget(table, 1)

        dgr_group = QGroupBox("Referencia DGR (archivo F150)")
        dgr_layout = QGridLayout(dgr_group)
        dgr_layout.setContentsMargins(12, 12, 12, 12)
        dgr_layout.setHorizontalSpacing(10)
        dgr_layout.setVerticalSpacing(8)
        dgr_inputs: dict[str, QLineEdit] = {}
        for row, (entity, label, object_name) in enumerate(_dgr_reference_entities()):
            dgr_layout.addWidget(QLabel(label), row, 0)
            path_input = QLineEdit()
            path_input.setObjectName(object_name)
            path_input.setPlaceholderText(r"C:\legacy\archivo.dbf")
            browse = _action_button(f"{object_name}BrowseButton", "Examinar", secondary=True)
            browse.clicked.connect(lambda _checked=False, target=path_input: _select_dbf_file(target, self))
            dgr_layout.addWidget(path_input, row, 1)
            dgr_layout.addWidget(browse, row, 2)
            dgr_inputs[entity] = path_input
        layout.addWidget(dgr_group)

        dgr_actions = QHBoxLayout()
        dgr_button = _action_button("runDgrImportButton", "Importar referencia DGR")
        dgr_actions.addWidget(dgr_button)
        dgr_actions.addStretch(1)
        layout.addLayout(dgr_actions)

        dgr_feedback = FormFeedback("dgrReferenceFeedback")
        dgr_feedback.show_info(
            "Seleccione los DBF de referencia DGR (países, provincias, localidades y códigos) "
            "para habilitar el F150."
        )
        layout.addWidget(dgr_feedback)

        dgr_table = QTableWidget(0, 6)
        dgr_table.setObjectName("dgrReferenceSummaryTable")
        dgr_table.setHorizontalHeaderLabels(
            ["Entidad", "Creados", "Actualizados", "Omitidos", "Advertencias", "Errores"]
        )
        dgr_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        dgr_table.setMinimumHeight(150)
        layout.addWidget(dgr_table, 1)

        def run_dgr_import() -> None:
            paths = {entity: field.text().strip() for entity, field in dgr_inputs.items() if field.text().strip()}
            if not paths:
                dgr_feedback.show_warning(
                    "Indicar al menos un archivo DBF de referencia DGR.",
                    focus_widget=next(iter(dgr_inputs.values())),
                )
                dgr_table.setRowCount(0)
                return
            try:
                summary = DgrReferenceImporter().import_dbf_files(
                    paths,
                    source_system=source_input.text().strip() or "legacy_dbf",
                    encoding=encoding_input.text().strip() or "cp1252",
                )
            except Exception as exc:
                dgr_feedback.show_error(f"No se pudo importar la referencia DGR: {exc}")
                return
            _fill_legacy_import_summary(dgr_table, summary)
            self._refresh_master_routes()
            warning_count = sum(
                len(values.get("warnings", []))
                for values in summary.values()
                if isinstance(values, dict)
            )
            warning_label = "advertencia" if warning_count == 1 else "advertencias"
            message = (
                f"Referencia DGR importada con {warning_count} {warning_label}. "
                "Revise el resumen y configure el origen del F150."
            )
            if warning_count:
                dgr_feedback.show_warning(message)
            else:
                dgr_feedback.show_success(message)

        dgr_button.clicked.connect(run_dgr_import)

        def run_import() -> None:
            paths = {entity: field.text().strip() for entity, field in path_inputs.items() if field.text().strip()}
            if not paths:
                feedback.show_warning(
                    "Indicar al menos un archivo DBF para importar.",
                    focus_widget=next(iter(path_inputs.values())),
                )
                table.setRowCount(0)
                return
            try:
                summary = LegacyDbfMasterImporter().import_dbf_files(
                    paths,
                    source_system=source_input.text().strip() or "legacy_dbf",
                    encoding=encoding_input.text().strip() or "cp1252",
                )
            except Exception as exc:
                feedback.show_error(f"No se pudo importar: {exc}")
                return
            _fill_legacy_import_summary(table, summary)
            self._refresh_master_routes()
            warning_count = sum(
                len(values.get("warnings", []))
                for values in summary.values()
                if isinstance(values, dict)
            )
            warning_label = "advertencia" if warning_count == 1 else "advertencias"
            warning_summary = summary.get("warning_summary", {})
            if warning_summary:
                expected = warning_summary.get("by_classification", {}).get("expected", 0)
                review = warning_summary.get("by_classification", {}).get("review", 0)
                error_count = warning_summary.get("total_errors", 0)
                message = (
                    f"Importación finalizada: {warning_count} {warning_label} "
                    f"({expected} esperadas, {review} para revisar) y "
                    f"{error_count} errores."
                )
            else:
                message = (
                    f"Importación finalizada con {warning_count} {warning_label}. "
                    "Revise el resumen, las advertencias y los errores por entidad."
                )
            if warning_count:
                feedback.show_warning(message)
            else:
                feedback.show_success(message)

        run_button.clicked.connect(run_import)
        # Issue #748: la pagina es mas alta que una pantalla baja. Sin scroll
        # Qt la comprime y las filas del formulario quedan superpuestas.
        return _scrollable_page(page)


def _page(title: str, subtitle: str | None = None) -> QWidget:
    page = QWidget()
    layout = QVBoxLayout(page)
    layout.setContentsMargins(28, 24, 28, 24)
    layout.setSpacing(16)
    heading = QLabel(title)
    heading.setObjectName("heading")
    layout.addWidget(heading)
    if subtitle:
        subheading = QLabel(subtitle)
        subheading.setObjectName("subheading")
        layout.addWidget(subheading)
    return page


def _scrollable_page(page: QWidget, object_name: str = "pageScrollArea") -> QScrollArea:
    """Envuelve una pagina en un area desplazable.

    Las paginas se agregan al ``QStackedWidget`` de la ventana. Si la ventana
    es mas baja que el minimo de la pagina, Qt comprime los layouts hijos y
    los widgets se superponen: en la pantalla de Importacion DBF las filas del
    formulario quedaban pisadas y no se podia elegir ningun archivo (issue
    #748). Con el area desplazable el contenido conserva su alto y el operador
    lo recorre con la barra vertical.

    Cada area lleva su propio nombre de objeto: con el mismo nombre, un
    ``findChild`` devuelve la primera y las pruebas miden la pantalla
    equivocada.
    """
    scroll = QScrollArea()
    scroll.setObjectName(object_name)
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.NoFrame)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    scroll.setWidget(page)
    return scroll


def _card(title: str, value: str) -> QFrame:
    frame = QFrame()
    frame.setObjectName("card")
    layout = QVBoxLayout(frame)
    layout.addWidget(QLabel(title))
    value_label = QLabel(value)
    value_label.setObjectName("cardValue")
    layout.addWidget(value_label)
    return frame


def _dashboard_metric_card(title: str, value: str) -> QFrame:
    frame = QFrame()
    frame.setObjectName("dashboardMetricCard")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(14, 13, 14, 14)
    layout.setSpacing(5)
    title_label = QLabel(title)
    title_label.setObjectName("dashboardMetricLabel")
    title_label.setWordWrap(True)
    layout.addWidget(title_label)
    value_label = QLabel(value)
    value_label.setObjectName("dashboardMetricValue")
    value_label.setWordWrap(True)
    layout.addWidget(value_label)
    layout.addStretch(1)
    return frame


def _kpi_card(title: str, value: str, helper: str) -> QFrame:
    frame = QFrame()
    frame.setObjectName("kpiCard")
    layout = QVBoxLayout(frame)
    layout.addWidget(QLabel(title))
    value_label = QLabel(value)
    value_label.setObjectName("kpiValue")
    layout.addWidget(value_label)
    helper_label = QLabel(helper)
    helper_label.setObjectName("kpiHelper")
    layout.addWidget(helper_label)
    return frame


def _load_order_metrics_strip(service: LoadOrderService) -> QLabel:
    metrics = QLabel("   ".join(f"{label}: {value}" for label, value, _helper in _load_order_kpis(service)))
    metrics.setObjectName("loadOrderMetricsStrip")
    return metrics


def _load_order_pallet_progress_from_composition(composition) -> str:
    pallet_count = len(composition.pallets)
    if pallet_count == 0:
        return "Sin preparar"
    if composition.can_issue:
        return f"{pallet_count} pallet" + ("s · Completo" if pallet_count != 1 else " · Completo")
    if any(issue.code == "excess" for issue in composition.issues):
        return f"{pallet_count} pallet" + ("s · Revisar exceso" if pallet_count != 1 else " · Revisar exceso")
    if composition.pending_quantity > 0:
        return f"{pallet_count} pallet" + (
            f"s · Faltan {composition.pending_quantity:g}" if pallet_count != 1 else f" · Faltan {composition.pending_quantity:g}"
        )
    return f"{pallet_count} pallet" + ("s · Revisar pesos" if pallet_count != 1 else " · Revisar pesos")


def _load_order_pallet_action_text_from_composition(order: LoadOrder, composition) -> str:
    if not composition.pallets:
        return "Armar pallets" if order.is_unissued else "Sin pallets"
    if not order.is_unissued:
        return "Ver pallets"
    if composition.can_issue:
        return "Editar pallets"
    return "Continuar"


def _load_order_pallet_progress(service: LoadOrderService, order: LoadOrder) -> str:
    return _load_order_pallet_progress_from_composition(service.composition(order))


def _load_order_pallet_action_text(service: LoadOrderService, order: LoadOrder) -> str:
    return _load_order_pallet_action_text_from_composition(order, service.composition(order))


def _set_button_icon(button: QPushButton, standard_icon: QStyle.StandardPixmap) -> None:
    button.setIcon(QApplication.style().standardIcon(standard_icon))


def _action_button(object_name: str, text: str, *, secondary: bool = False) -> QPushButton:
    button = QPushButton(text)
    button.setObjectName(object_name)
    role = "secondary" if secondary else "primary"
    button.setProperty("uiRole", role)
    if secondary:
        button.setProperty("secondary", True)
    return button


def _ledger_repair_button(window, actions_layout) -> tuple[QPushButton, object]:
    """Botón de reparación de órdenes sin cuenta corriente (sólo administrador).

    Fuente única para las DOS pantallas de órdenes: la del código base y la
    que arma la extensión ``load_order_workspace_restore_extension`` (que es
    la que se ve en runtime, porque reemplaza a la otra). Antes cada una
    tenía su propia fila de botones y el botón de reparación quedó en la que
    no se usa: el administrador nunca lo vio aunque el build estuviera
    instalado (#726).

    El botón se agrega **primero** a la fila de acciones y se muestra recién
    después de estar en el layout: un botón sin padre al que se le hace
    visible se vuelve una ventana propia, y al final de la fila se caía fuera
    de pantalla en ventanas angostas.

    Devuelve el botón y la función que actualiza su contador.
    """
    from app.services.load_order_ledger_repair_service import LoadOrderLedgerRepairService

    button = _action_button(
        "repairLedgerLoadOrderButton", "Reparar cta. corriente", secondary=True
    )
    can_repair = PermissionService.is_administrator(window.user)
    actions_layout.addWidget(button)
    button.setVisible(can_repair)

    def refresh_count() -> None:
        if not can_repair:
            return
        try:
            rotas = LoadOrderLedgerRepairService(
                current_user=window.shell.username
            ).count_broken_orders()
        except Exception:
            rotas = 0
        button.setText(
            f"Reparar cta. corriente ({rotas})" if rotas else "Reparar cta. corriente"
        )

    def open_repair() -> None:
        if not PermissionService.is_administrator(window.user):
            return
        dialog = LoadOrderLedgerRepairDialog(
            window.shell.username, window, user=window.user
        )
        dialog.exec_()
        if dialog.repaired:
            window._refresh_customer_ledger()
        refresh_count()

    button.clicked.connect(open_repair)
    return button, refresh_count


class _FieldFocusNavigation(QObject):
    """Keep Tab and Enter navigation consistent across one-line fields."""

    def __init__(self, owner: QWidget, controls: tuple[QWidget, ...]):
        super().__init__(owner)
        self.owner = owner
        for control in controls:
            control.installEventFilter(self)
            line_edit_getter = getattr(control, "lineEdit", None)
            line_edit = line_edit_getter() if callable(line_edit_getter) else None
            if line_edit is not None and line_edit is not control:
                line_edit.installEventFilter(self)

    def eventFilter(self, watched, event) -> bool:
        if event.type() != QEvent.KeyPress:
            return False
        if event.key() in (Qt.Key_Tab, Qt.Key_Backtab):
            if event.key() == Qt.Key_Backtab or event.modifiers() & Qt.ShiftModifier:
                self.owner.focusPreviousChild()
            else:
                self.owner.focusNextChild()
            return True
        if event.key() not in (Qt.Key_Return, Qt.Key_Enter):
            return False
        combo = watched if isinstance(watched, QComboBox) else watched.parentWidget()
        if isinstance(combo, QComboBox):
            completer = combo.completer()
            if completer is not None and completer.popup().isVisible():
                return False
        self.owner.focusNextChild()
        return True


def _add_load_order_detail_row(
    table: QTableWidget,
    row: int,
    order: LoadOrder,
    open_detail_dialog,
    *,
    snapshot: dict | None = None,
) -> None:
    item = QTableWidgetItem("")
    item.setData(Qt.UserRole, order.id)
    table.setItem(row, 0, item)
    table.setSpan(row, 0, 1, table.columnCount())
    detail = _inline_load_order_detail_panel()
    labels: dict[str, QLabel] = detail.property("detailLabels")
    view_button: QPushButton = detail.property("viewDetailButton")
    _set_inline_load_order_detail(labels, order, snapshot=snapshot)
    view_button.setEnabled(True)
    view_button.clicked.connect(open_detail_dialog)
    table.setCellWidget(row, 0, detail)
    table.setRowHeight(row, 86)


def _load_order_table_order_count(table: QTableWidget) -> int:
    count = 0
    for row in range(table.rowCount()):
        item = table.item(row, 0)
        if item is not None and item.data(Qt.UserRole) is not None and table.cellWidget(row, 0) is None:
            count += 1
    return count


def _inline_load_order_detail_panel() -> QFrame:
    panel = QFrame()
    panel.setObjectName("loadOrderInlineDetailPanel")
    panel.setMinimumHeight(58)
    layout = QVBoxLayout(panel)
    layout.setContentsMargins(14, 10, 14, 10)
    layout.setSpacing(6)
    header = QHBoxLayout()
    title = QLabel("Detalle seleccionado")
    title.setObjectName("inlineDetailTitle")
    number = QLabel("OC-000000")
    number.setObjectName("inlineDetailOrderNumber")
    status = QLabel("-")
    status.setObjectName("inlineDetailOrderStatus")
    view_button = _action_button("viewLoadOrderDetailButton", "Ver detalle", secondary=True)
    _set_button_icon(view_button, QStyle.SP_FileDialogDetailedView)
    view_button.setEnabled(False)
    header.addWidget(title)
    header.addWidget(number)
    header.addWidget(status)
    header.addStretch(1)
    header.addWidget(view_button)
    layout.addLayout(header)
    summary = QLabel("Seleccione una orden para ver el resumen operativo.")
    summary.setObjectName("inlineDetailSummary")
    summary.setWordWrap(True)
    transport = QLabel("-")
    transport.setObjectName("inlineDetailTransport")
    transport.setWordWrap(True)
    observations = QLabel("")
    observations.setObjectName("inlineDetailObservations")
    observations.setWordWrap(True)
    layout.addWidget(summary)
    layout.addWidget(transport)
    layout.addWidget(observations)
    labels = {
        "number": number,
        "status": status,
        "summary": summary,
        "transport": transport,
        "observations": observations,
    }
    panel.setProperty("detailLabels", labels)
    panel.setProperty("viewDetailButton", view_button)
    return panel


def _legacy_dbf_entities() -> list[tuple[str, str, str]]:
    return [
        ("clients", "Clientes", "dbfClientsPathInput"),
        ("carriers", "Transportistas", "dbfCarriersPathInput"),
        ("drivers", "Choferes", "dbfDriversPathInput"),
        ("trucks", "Camiones", "dbfTrucksPathInput"),
        ("products", "Productos", "dbfProductsPathInput"),
    ]


def _dgr_reference_entities() -> list[tuple[str, str, str]]:
    return [
        ("paises", "Países", "dgrPaisesPathInput"),
        ("provincias", "Provincias", "dgrProvinciasPathInput"),
        ("localidades", "Localidades", "dgrLocalidadesPathInput"),
        ("locdgr", "Códigos DGR", "dgrLocdgrPathInput"),
    ]


def _select_dbf_file(target: QLineEdit, parent=None) -> None:
    file_path, _ = QFileDialog.getOpenFileName(parent, "Seleccionar DBF", "", "DBF (*.dbf);;Todos (*.*)")
    if file_path:
        target.setText(file_path)


_IMPORT_SUMMARY_LABELS = {
    "clients": "Clientes",
    "carriers": "Transportistas",
    "drivers": "Choferes",
    "trucks": "Camiones",
    "products": "Productos",
    "paises": "Países",
    "provincias": "Provincias",
    "localidades": "Localidades",
}


def _fill_legacy_import_summary(table: QTableWidget, summary: dict) -> None:
    labels = {
        entity: label for entity, label in _IMPORT_SUMMARY_LABELS.items() if entity in summary
    }
    table.setRowCount(len(labels))
    for row, (entity, label) in enumerate(labels.items()):
        values = summary.get(entity, {})
        errors = values.get("errors", [])
        warnings = values.get("warnings", [])
        cells = [
            label,
            str(values.get("created", 0)),
            str(values.get("updated", 0)),
            str(values.get("skipped", 0)),
            str(len(warnings)),
            str(len(errors)),
        ]
        for column, value in enumerate(cells):
            table.setItem(row, column, QTableWidgetItem(value))
        if warnings:
            table.item(row, 4).setToolTip(
                "; ".join(
                    f"{warning.get('code', 'warning')} ({warning.get('source_id', '-')})"
                    for warning in warnings
                )
            )
        if errors:
            table.item(row, 5).setToolTip("; ".join(str(error.get("message", error)) for error in errors))


def _detail_panel(spec) -> QFrame:
    panel = QFrame()
    panel.setObjectName("detailPanel")
    panel.setMinimumWidth(220)
    panel.setMaximumWidth(480)
    layout = QVBoxLayout(panel)
    layout.setContentsMargins(16, 16, 16, 12)
    title = QLabel("Detalle de la orden")
    title.setObjectName("detailTitle")
    number = QLabel("OC-000000")
    number.setObjectName("detailOrderNumber")
    status = QLabel("Pendiente")
    status.setObjectName("detailOrderStatus")
    layout.addWidget(title)
    layout.addWidget(number)
    layout.addWidget(status)
    labels = {"number": number, "status": status}
    for field in spec.detail_fields:
        label, value = _detail_row(field)
        layout.addWidget(label)
        layout.addWidget(value)
        labels[field] = value
    layout.addStretch(1)
    panel.setProperty("detailLabels", labels)
    return panel


def _set_inline_load_order_detail(
    labels: dict[str, QLabel],
    order: LoadOrder,
    *,
    snapshot: dict | None = None,
) -> None:
    snapshot = snapshot or {}
    if snapshot:
        clients_summary = snapshot.get("clients_summary", "")
        deliveries_summary = snapshot.get("deliveries_summary", "")
        products_summary = snapshot.get("products_summary", "")
        driver_name = snapshot.get("driver_name", "")
        carrier_name = snapshot.get("carrier_name", "")
        truck_domain = snapshot.get("truck_domain", "")
        pallet_quantity = snapshot.get("first_pallet_quantity", 0)
        pallet_weight = snapshot.get("first_pallet_weight", "-")
    else:
        first_pallet = _first_related(order.pallets)
        clients_summary = _summarize_order_clients(order)
        deliveries_summary = _summarize_order_deliveries(order)
        products_summary = _summarize_order_products(order)
        driver_name = order.driver.name
        carrier_name = order.carrier.name
        truck_domain = order.truck.domain
        pallet_quantity = first_pallet.quantity if first_pallet else 0
        pallet_weight = _estimated_weight(first_pallet)

    labels["number"].setText(_format_order_number(order.order_number))
    labels["status"].setText(_display_status(order.status))
    labels["status"].setProperty("statusKey", _status_key(order.status))
    labels["summary"].setText(
        f"{clients_summary} | {deliveries_summary} | {products_summary}"
    )
    labels["transport"].setText(
        f"{order.date.strftime('%d/%m/%Y')} | {driver_name} | "
        f"{carrier_name} | {truck_domain} | "
        f"Pallets: {pallet_quantity} | Peso: {pallet_weight}"
    )
    labels["observations"].setText(f"Obs: {order.observations}" if order.observations else "")


def _clear_inline_load_order_detail(labels: dict[str, QLabel]) -> None:
    labels["number"].setText("OC-000000")
    labels["status"].setText("-")
    labels["summary"].setText("Seleccione una orden para ver el resumen operativo.")
    labels["transport"].setText("-")
    labels["observations"].setText("")


class LoadOrderDetailDialog(QDialog):
    def __init__(self, order: LoadOrder, parent=None):
        super().__init__(parent)
        self.order = LoadOrder.get_by_id(order.id)
        self.setObjectName("loadOrderDetailDialog")
        self.setWindowTitle(f"Detalle {_format_order_number(self.order.order_number)}")
        self.setMinimumSize(820, 460)
        self._build()

    def _build(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(12)

        header = QHBoxLayout()
        title = QLabel("Detalle de la orden")
        title.setObjectName("dialogTitle")
        number = QLabel(_format_order_number(self.order.order_number))
        number.setObjectName("detailOrderNumber")
        status = QLabel(_display_status(self.order.status))
        status.setObjectName("detailOrderStatus")
        header.addWidget(title)
        header.addStretch(1)
        header.addWidget(number)
        header.addWidget(status)
        layout.addLayout(header)

        orders_title = QLabel("Pedidos / productos")
        orders_title.setObjectName("sectionTitle")
        layout.addWidget(orders_title)

        detail_table = QTableWidget(0, 5)
        detail_table.setObjectName("loadOrderDetailItemsTable")
        detail_table.setHorizontalHeaderLabels(("Cliente", "Destino", "Producto", "Cantidad", "Unidad"))
        detail_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        detail_table.verticalHeader().setVisible(False)
        detail_table.setShowGrid(False)
        detail_table.setAlternatingRowColors(True)
        detail_table.setSelectionBehavior(QTableWidget.SelectRows)
        detail_table.setMinimumHeight(150)
        detail_table.setRowCount(len(_load_order_detail_item_rows(self.order)))
        for row, values in enumerate(_load_order_detail_item_rows(self.order)):
            for column, value in enumerate(values):
                detail_table.setItem(row, column, QTableWidgetItem(value))
        layout.addWidget(detail_table, 1)

        transport_title = QLabel("Transporte y observaciones")
        transport_title.setObjectName("sectionTitle")
        layout.addWidget(transport_title)
        fields = QGridLayout()
        fields.setHorizontalSpacing(16)
        fields.setVerticalSpacing(8)
        for row, (label_text, value_text) in enumerate(_load_order_transport_rows(self.order)):
            label = QLabel(label_text)
            label.setObjectName("detailLabel")
            value = QLabel(value_text)
            value.setObjectName("detailValue")
            value.setWordWrap(True)
            fields.addWidget(label, row, 0, Qt.AlignTop)
            fields.addWidget(value, row, 1)
        fields.setColumnStretch(0, 0)
        fields.setColumnStretch(1, 1)
        layout.addLayout(fields)

        close_button = _action_button("closeLoadOrderDetailButton", "Cerrar", secondary=True)
        close_button.clicked.connect(self.accept)
        footer = QHBoxLayout()
        footer.addStretch(1)
        footer.addWidget(close_button)
        layout.addStretch(1)
        layout.addLayout(footer)


def _load_order_detail_item_rows(order: LoadOrder) -> list[tuple[str, str, str, str, str]]:
    rows = []
    for item in order.products:
        destination = item.destination
        client_name = destination.client.name if destination is not None else _summarize_order_clients(order)
        destination_text = (
            f"{destination.delivery_address.address}, {destination.delivery_address.city}"
            if destination is not None
            else _summarize_order_deliveries(order)
        )
        rows.append((client_name, destination_text, item.product.name, f"{item.quantity:g}", item.unit))
    if rows:
        return rows
    for destination in order.destinations:
        rows.append((destination.client.name, f"{destination.delivery_address.address}, {destination.delivery_address.city}", "-", "-", "-"))
    return rows or [("-", "-", "-", "-", "-")]


def _load_order_transport_rows(order: LoadOrder) -> list[tuple[str, str]]:
    first_pallet = order.pallets.first()
    return [
        ("Fecha de orden", order.date.strftime("%d/%m/%Y")),
        ("Cantidad (Pallets)", str(first_pallet.quantity if first_pallet else 0)),
        ("Peso estimado", _estimated_weight(first_pallet)),
        ("Chofer asignado", order.driver.name),
        ("Transportista", order.carrier.name),
        ("Camion / Acoplado", order.truck.domain),
        ("Observaciones", order.observations or "Sin observaciones."),
    ]


class LoadOrderPalletDialog(QDialog):
    """Composes pallets only after the commercial order already exists."""

    def __init__(
        self,
        service: LoadOrderService,
        order: LoadOrder,
        parent=None,
        *,
        read_only: bool = False,
    ):
        super().__init__(parent)
        self.service = service
        self.order = LoadOrder.get_by_id(order.id)
        self.read_only = read_only
        self.setObjectName("loadOrderPalletDialog")
        self.setWindowTitle("Detalle de pallets" if read_only else "Preparacion de pallets")
        self.setMinimumSize(980, 600)
        self.resize(1100, 660)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 18, 18, 14)
        root.setSpacing(12)
        title = QLabel("Detalle de pallets" if read_only else "Preparacion de pallets")
        title.setObjectName("dialogTitle")
        root.addWidget(title)
        if read_only:
            subtitle_text = (
                f"Orden {_format_order_number(self.order.order_number)}. "
                "Composicion guardada disponible solo para consulta."
            )
        else:
            subtitle_text = (
                f"Orden {_format_order_number(self.order.order_number)} guardada. "
                "Distribuya ahora la mercaderia entre los pallets."
            )
        subtitle = QLabel(subtitle_text)
        subtitle.setObjectName("formHint")
        subtitle.setWordWrap(True)
        root.addWidget(subtitle)

        self.pallet_widget = PalletCompositionWidget(destinations=self._destination_drafts())
        self.pallet_widget.load_pallets(self._pallet_drafts(), loose=self._loose_drafts())
        self.pallet_widget.setEnabled(not read_only)
        root.addWidget(self.pallet_widget, 1)

        self.feedback = FormFeedback("loadOrderPalletDialogFeedback")
        root.addWidget(self.feedback)

        footer = QHBoxLayout()
        footer.addStretch(1)
        if read_only:
            close_button = _action_button("closeLoadOrderPalletsButton", "Cerrar", secondary=True)
            footer.addWidget(close_button)
            close_button.clicked.connect(self.reject)
        else:
            cancel_button = _action_button("cancelLoadOrderPalletsButton", "Cancelar", secondary=True)
            self.save_button = _action_button("saveLoadOrderPalletsButton", "Guardar pallets")
            self.save_button.setEnabled(False)
            footer.addWidget(cancel_button)
            footer.addWidget(self.save_button)
            cancel_button.clicked.connect(self.reject)
            self.save_button.clicked.connect(self._save)
            self.pallet_widget.composition_changed.connect(lambda: self.save_button.setEnabled(True))
        root.addLayout(footer)

    def _destination_drafts(self) -> list[dict]:
        return [
            {
                "client_id": destination.client.id,
                "address_id": destination.delivery_address.id,
                "client_label": destination.client.name,
                "address_label": (
                    f"{destination.delivery_address.client.name} - "
                    f"{destination.delivery_address.address}, {destination.delivery_address.city}"
                ),
                "products": [
                    {
                        "product_id": line.product.id,
                        "product_label": line.product.name,
                        "quantity": line.quantity,
                        "unit": line.unit,
                    }
                    for line in destination.products
                ],
            }
            for destination in self.order.destinations.order_by()
        ]

    def _pallet_drafts(self) -> list[dict]:
        return [
            {
                "sequence": pallet.sequence,
                "pallet_type_id": pallet.pallet_type_id,
                "allocations": [
                    {
                        "client_id": allocation.destination.client.id,
                        "address_id": allocation.destination.delivery_address.id,
                        "product_id": allocation.product.id,
                        "product_label": allocation.product.name,
                        "quantity": float(allocation.quantity),
                        "peso_unitario_kg": allocation.peso_unitario_kg,
                        "lote": allocation.lote,
                        "fecha_elaboracion": allocation.fecha_elaboracion,
                        "fecha_envasado": allocation.fecha_envasado,
                    }
                    for allocation in pallet.allocations
                ],
            }
            for pallet in self.order.pallets.order_by()
        ]

    def _loose_drafts(self) -> list[dict]:
        return [
            {
                "client_id": allocation.destination.client.id,
                "address_id": allocation.destination.delivery_address.id,
                "product_id": allocation.product.id,
                "product_label": allocation.product.name,
                "quantity": float(allocation.quantity),
                "peso_unitario_kg": allocation.peso_unitario_kg,
                "lote": allocation.lote,
                "fecha_elaboracion": allocation.fecha_elaboracion,
                "fecha_envasado": allocation.fecha_envasado,
            }
            for allocation in self.order.loose_allocations.order_by()
        ]

    def _save(self) -> None:
        try:
            pallets = []
            for pallet in self.pallet_widget.pallet_drafts():
                allocations = []
                for allocation in pallet.get("allocations") or []:
                    address = ClientAddress.get_by_id(allocation["address_id"])
                    allocations.append(
                        {
                            "client": address.client,
                            "delivery_address": address,
                            "product": Product.get_by_id(allocation["product_id"]),
                            "quantity": allocation["quantity"],
                            "peso_unitario_kg": allocation.get("peso_unitario_kg"),
                            "lote": allocation.get("lote"),
                            "fecha_elaboracion": allocation.get("fecha_elaboracion"),
                            "fecha_envasado": allocation.get("fecha_envasado"),
                        }
                    )
                pallet_type_id = pallet.get("pallet_type_id")
                pallets.append(
                    {
                        "sequence": pallet["sequence"],
                        "pallet_type": PalletType.get_by_id(pallet_type_id) if pallet_type_id else None,
                        "allocations": allocations,
                    }
                )
            loose_allocations = []
            for allocation in self.pallet_widget.loose_drafts():
                address = ClientAddress.get_by_id(allocation["address_id"])
                loose_allocations.append(
                    {
                        "client": address.client,
                        "delivery_address": address,
                        "product": Product.get_by_id(allocation["product_id"]),
                        "quantity": allocation["quantity"],
                        "peso_unitario_kg": allocation.get("peso_unitario_kg"),
                        "lote": allocation.get("lote"),
                        "fecha_elaboracion": allocation.get("fecha_elaboracion"),
                        "fecha_envasado": allocation.get("fecha_envasado"),
                    }
                )
            self.order = self.service.update_order(
                self.order, pallets=pallets, loose_allocations=loose_allocations
            )
            self.accept()
        except Exception as exc:
            self.feedback.show_error(str(exc), focus_widget=self.pallet_widget)


class LoadOrderEntryDialog(QDialog):
    def __init__(self, service: LoadOrderService, current_user: str, parent=None, *, order: LoadOrder | None = None):
        super().__init__(parent)
        self.service = service
        self.current_user = current_user
        self.order = LoadOrder.get_by_id(order.id) if order is not None else None
        self.created_order: LoadOrder | None = None
        self.destinations: list[dict] = []
        self.setObjectName("loadOrderEntryDialog")
        self.setWindowTitle("Editar orden de carga" if self.order is not None else "Nueva orden de carga")
        # Issue #131: el alto minimo anterior (760) excedia la altura util en laptops
        # con barra de tareas visible (~720px) y dejaba los botones Guardar/Cancelar
        # cortados debajo del borde inferior. Bajamos el minimo a 600 para que el
        # QScrollArea central absorba el overflow y el footer quede siempre visible.
        self.setMinimumSize(980, 600)
        self.resize(1100, 660)
        self.setSizeGripEnabled(True)
        self._loading_order = False
        self._build()
        self._populate_options()
        self._load_order()

    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 18, 18, 14)
        root.setSpacing(12)
        title = QLabel("Editar orden de carga" if self.order is not None else "Nueva orden de carga")
        title.setObjectName("dialogTitle")
        root.addWidget(title)
        hint = QLabel(
            "Seleccione el chofer. El transportista se cargara automaticamente. "
            "Use Tab o Enter para avanzar por los campos; luego complete los destinos."
        )
        hint.setObjectName("formHint")
        hint.setWordWrap(True)
        root.addWidget(hint)

        body = QWidget()
        body_layout = QHBoxLayout(body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(12)

        self.step_list = QFrame()
        self.step_list.setObjectName("loadOrderEntryStepList")
        self.step_list.setMaximumWidth(180)
        self.step_list.setMinimumWidth(162)
        self.step_list.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Preferred)
        step_layout = QVBoxLayout(self.step_list)
        step_layout.setContentsMargins(8, 8, 8, 8)
        step_layout.setSpacing(6)
        step_title = QLabel("Pasos")
        step_title.setObjectName("loadOrderStepTitle")
        step_layout.addWidget(step_title)
        self.step_buttons: list[QPushButton] = []
        for index, label in enumerate(("Transporte", "Destinos", "Productos", "Revisar")):
            button = QPushButton(f"{index + 1}  {label}")
            button.setObjectName(f"loadOrderStepButton{index}")
            button.setProperty("stepNav", True)
            button.setCheckable(True)
            button.setCursor(Qt.PointingHandCursor)
            button.setFocusPolicy(Qt.NoFocus)
            button.clicked.connect(lambda _checked=False, row=index: self._go_to_step(row))
            self.step_buttons.append(button)
            step_layout.addWidget(button)
        step_layout.addStretch(1)

        self.step_stack = QStackedWidget()
        self.step_stack.setObjectName("loadOrderEntryStepStack")
        body_layout.addWidget(self.step_list)
        body_layout.addWidget(self.step_stack, 1)

        header = QFrame()
        header.setObjectName("formSection")
        header_layout = QGridLayout(header)
        header_layout.setContentsMargins(12, 12, 12, 12)
        header_layout.setHorizontalSpacing(10)
        header_layout.setVerticalSpacing(8)
        # Mantener las filas compactas arriba del QFrame; el stacked widget
        # heredaba el alto y las dejaba repartidas en huecos grandes.
        header_layout.setAlignment(Qt.AlignTop)
        for row in range(3):
            header_layout.setRowStretch(row, 0)
        self.order_date = QDateEdit()
        self.order_date.setObjectName("loadOrderDateInput")
        self.order_date.setCalendarPopup(True)
        self.order_date.setDisplayFormat("dd/MM/yyyy")
        self.order_date.setDate(QDate.currentDate())
        self.carrier_combo = SearchableComboBox(
            placeholder="Buscar transportista...",
            search_headers=("Transportista", "CUIT"),
        )
        self.carrier_combo.setObjectName("loadOrderCarrierInput")
        self.truck_combo = SearchableComboBox(
            placeholder="Buscar camion...",
            search_headers=("Camión", "Transportista"),
        )
        self.truck_combo.setObjectName("loadOrderTruckInput")
        self.trailer_combo = SearchableComboBox(
            placeholder="Sin semi / acoplado",
            search_headers=("Acoplado",),
        )
        self.trailer_combo.setObjectName("loadOrderTrailerInput")
        self.driver_combo = SearchableComboBox(
            placeholder="Buscar chofer...",
            search_headers=("Chofer", "Documento", "Transportista"),
        )
        self.driver_combo.setObjectName("loadOrderDriverInput")
        self.observations_input = QLineEdit()
        self.observations_input.setObjectName("loadOrderObservationsInput")
        self.observations_input.setPlaceholderText("Observaciones generales")
        # 6 columnas: tres pares label/field. Trailer queda al lado del
        # camion, en la misma fila; observaciones baja a su propia fila.
        header_layout.addWidget(QLabel("Fecha"), 0, 0)
        header_layout.addWidget(self.order_date, 0, 1)
        header_layout.addWidget(QLabel("Chofer"), 0, 2)
        header_layout.addWidget(self.driver_combo, 0, 3, 1, 3)
        header_layout.addWidget(QLabel("Transportista"), 1, 0)
        header_layout.addWidget(self.carrier_combo, 1, 1)
        header_layout.addWidget(QLabel("Camion / patente"), 1, 2)
        header_layout.addWidget(self.truck_combo, 1, 3)
        header_layout.addWidget(QLabel("Semi / Acoplado"), 1, 4)
        header_layout.addWidget(self.trailer_combo, 1, 5)
        header_layout.addWidget(QLabel("Observaciones"), 2, 0)
        header_layout.addWidget(self.observations_input, 2, 1, 1, 5)
        self.step_stack.addWidget(header)

        destination = QFrame()
        destination.setObjectName("formSection")
        destination_layout = QVBoxLayout(destination)
        destination_layout.setContentsMargins(12, 12, 12, 12)
        destination_layout.setSpacing(8)
        destination_title = QLabel("Clientes y destinos")
        destination_title.setObjectName("sectionTitle")
        destination_layout.addWidget(destination_title)
        destination_inputs = QGridLayout()
        self.client_combo = SearchableComboBox(
            placeholder="Buscar cliente...",
            search_headers=("Cliente", "CUIT"),
        )
        self.client_combo.setObjectName("loadOrderClientInput")
        self.address_combo = SearchableComboBox(
            placeholder="Buscar destino...",
            search_headers=("Domicilio", "Ciudad", "Provincia"),
            preserve_unmatched=True,
        )
        self.address_combo.setObjectName("loadOrderAddressInput")
        self._keep_typed_destination()
        self.add_destination_button = _action_button(
            "addLoadOrderClientButton", "Agregar cliente/destino"
        )
        remove_destination_button = _action_button("removeLoadOrderClientButton", "Quitar seleccionado", secondary=True)
        remove_destination_button.setFocusPolicy(Qt.NoFocus)
        destination_inputs.addWidget(QLabel("Cliente"), 0, 0)
        destination_inputs.addWidget(self.client_combo, 0, 1)
        destination_inputs.addWidget(QLabel("Destino"), 1, 0)
        destination_inputs.addWidget(self.address_combo, 1, 1)
        destination_inputs.addWidget(self.add_destination_button, 2, 0)
        destination_inputs.addWidget(remove_destination_button, 2, 1)
        agenda_button = _action_button("loadOrderClientAgendaButton", "Agenda del cliente", secondary=True)
        agenda_button.clicked.connect(self._open_client_agenda)
        destination_inputs.addWidget(agenda_button, 0, 2)
        destination_layout.addLayout(destination_inputs)
        self.fiscal_notices_label = QLabel("")
        self.fiscal_notices_label.setObjectName("loadOrderFiscalNotices")
        self.fiscal_notices_label.setWordWrap(True)
        self.fiscal_notices_label.setTextFormat(Qt.RichText)
        self.fiscal_notices_label.hide()
        destination_layout.addWidget(self.fiscal_notices_label)
        self.destination_table = QTableWidget(0, 5)
        self.destination_table.setObjectName("loadOrderDestinationDraftTable")
        self.destination_table.setHorizontalHeaderLabels(
            ("Cliente", "Destino", "Descripción", "Productos", "Total $")
        )
        self.destination_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.destination_table.verticalHeader().setVisible(False)
        self.destination_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.destination_table.setTabKeyNavigation(False)
        self.destination_table.setMinimumHeight(180)
        destination_layout.addWidget(self.destination_table)
        destination_description_label = QLabel("Descripción del presupuesto del cliente/destino seleccionado")
        destination_description_label.setObjectName("loadOrderDestinationBudgetDescriptionLabel")
        destination_layout.addWidget(destination_description_label)
        self.destination_budget_description_input = QTextEdit()
        self.destination_budget_description_input.setObjectName("loadOrderDestinationBudgetDescriptionInput")
        self.destination_budget_description_input.setPlaceholderText(
            "Condiciones comerciales o aclaraciones exclusivas para este cliente."
        )
        self.destination_budget_description_input.setMaximumHeight(90)
        self.destination_budget_description_input.setEnabled(False)
        self.destination_budget_description_input.setTabChangesFocus(True)
        destination_layout.addWidget(self.destination_budget_description_input)
        self.step_stack.addWidget(destination)

        product = QFrame()
        product.setObjectName("formSection")
        product_layout = QVBoxLayout(product)
        product_layout.setContentsMargins(12, 12, 12, 12)
        product_layout.setSpacing(8)
        product_title = QLabel("Productos del cliente/destino seleccionado")
        product_title.setObjectName("sectionTitle")
        product_layout.addWidget(product_title)
        product_actions = QHBoxLayout()
        self.add_product_button = _action_button(
            "addLoadOrderProductButton", "Agregar producto"
        )
        self.edit_product_button = _action_button(
            "editLoadOrderProductButton", "Editar producto", secondary=True
        )
        self.edit_product_button.setFocusPolicy(Qt.NoFocus)
        remove_product_button = _action_button("removeLoadOrderProductButton", "Quitar producto", secondary=True)
        remove_product_button.setFocusPolicy(Qt.NoFocus)
        product_actions.addWidget(self.add_product_button)
        product_actions.addWidget(self.edit_product_button)
        product_actions.addWidget(remove_product_button)
        product_actions.addStretch(1)
        product_layout.addLayout(product_actions)
        self.product_table = QTableWidget(0, 8)
        self.product_table.setObjectName("loadOrderProductDraftTable")
        self.product_table.setHorizontalHeaderLabels(
            (
                "Producto",
                "Cantidad",
                "A facturar ahora",
                "A facturar después",
                "Unidad",
                "P.Unit",
                "Dto%",
                "Total",
            )
        )
        self.product_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.product_table.verticalHeader().setVisible(False)
        self.product_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.product_table.setTabKeyNavigation(False)
        self.product_table.setMinimumHeight(160)
        product_layout.addWidget(self.product_table)
        self.step_stack.addWidget(product)

        review = QFrame()
        review.setObjectName("formSection")
        review_layout = QVBoxLayout(review)
        review_layout.setContentsMargins(12, 12, 12, 12)
        review_layout.setSpacing(8)
        review_title = QLabel("Revisar orden")
        review_title.setObjectName("sectionTitle")
        review_layout.addWidget(review_title)
        preparation_hint = QLabel(
            "La orden se guarda primero. Luego use 'Armar pallets' desde el listado de ordenes."
        )
        preparation_hint.setObjectName("loadOrderPalletPreparationHint")
        preparation_hint.setWordWrap(True)
        review_layout.addWidget(preparation_hint)
        self.review_table = QTableWidget(0, 9)
        self.review_table.setObjectName("loadOrderReviewTable")
        self.review_table.setHorizontalHeaderLabels(
            (
                "Cliente",
                "Destino",
                "Producto",
                "Cantidad",
                "A facturar ahora",
                "A facturar después",
                "Unidad",
                "Total",
                "Descripción",
            )
        )
        self.review_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.review_table.verticalHeader().setVisible(False)
        self.review_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.review_table.setFocusPolicy(Qt.NoFocus)
        self.review_table.setMinimumHeight(260)
        review_layout.addWidget(self.review_table)
        self.review_totals_label = QLabel("")
        self.review_totals_label.setObjectName("loadOrderReviewTotals")
        self.review_totals_label.setWordWrap(True)
        review_layout.addWidget(self.review_totals_label)
        self.step_stack.addWidget(review)

        root.addWidget(body, 1)

        self.feedback = FormFeedback("loadOrderDialogFeedback")
        root.addWidget(self.feedback)
        # El toast de FormFeedback se oculta a los pocos segundos. El motivo de
        # bloqueo del guardado tiene que seguir visible mientras exista (#788).
        self.save_hint = QLabel("")
        self.save_hint.setObjectName("loadOrderSaveHint")
        self.save_hint.setWordWrap(True)
        self.save_hint.setStyleSheet(
            "QLabel { color: #92400e; font-size: 12px; font-weight: 600; padding: 0 2px; }"
        )
        self.save_hint.hide()
        root.addWidget(self.save_hint)

        footer = QHBoxLayout()
        self.previous_step_button = _action_button("previousLoadOrderStepButton", "Anterior", secondary=True)
        self.next_step_button = _action_button("nextLoadOrderStepButton", "Siguiente", secondary=True)
        self.previous_step_button.setFocusPolicy(Qt.NoFocus)
        footer.addStretch(1)
        cancel_button = _action_button("cancelLoadOrderButton", "Cancelar", secondary=True)
        cancel_button.setFocusPolicy(Qt.NoFocus)
        self.save_button = _action_button("saveLoadOrderButton", "Guardar orden")
        footer.addWidget(self.previous_step_button)
        footer.addWidget(self.next_step_button)
        footer.addWidget(cancel_button)
        footer.addWidget(self.save_button)
        root.addLayout(footer)

        self.previous_step_button.clicked.connect(self._previous_step)
        self.next_step_button.clicked.connect(self._next_step)
        self.add_destination_button.clicked.connect(self._add_destination)
        remove_destination_button.clicked.connect(self._remove_destination)
        self.add_product_button.clicked.connect(self._open_product_dialog)
        self.edit_product_button.clicked.connect(self._edit_product)
        self.product_table.cellDoubleClicked.connect(
            lambda _row, _column: self._edit_product()
        )
        remove_product_button.clicked.connect(self._remove_product)
        self.save_button.clicked.connect(self._save)
        cancel_button.clicked.connect(self.reject)
        self.destination_table.currentCellChanged.connect(
            lambda row, _column, _previous_row, _previous_column: self._select_destination(row)
        )
        self.destination_budget_description_input.textChanged.connect(self._update_destination_observations)
        self.driver_combo.currentIndexChanged.connect(lambda _index: self._refresh_from_driver())
        self.carrier_combo.currentIndexChanged.connect(lambda _index: self._update_save_button_state())
        self.truck_combo.currentIndexChanged.connect(lambda _index: self._update_save_button_state())
        self.client_combo.currentIndexChanged.connect(
            lambda _index: self._client_selection_changed()
        )
        self._configure_keyboard_navigation()
        self._go_to_step(0)
        self._update_save_button_state()

    def _go_to_step(self, index: int) -> None:
        if index < 0:
            index = 0
        if index >= self.step_stack.count():
            index = self.step_stack.count() - 1
        self.step_stack.setCurrentIndex(index)
        for button_index, button in enumerate(self.step_buttons):
            button.setChecked(button_index == index)
        self.previous_step_button.setEnabled(index > 0)
        self.next_step_button.setEnabled(index < self.step_stack.count() - 1)
        self._focus_step(index)

    def _configure_keyboard_navigation(self) -> None:
        focus_chain = (
            self.order_date,
            self.driver_combo,
            self.truck_combo,
            self.trailer_combo,
            self.observations_input,
            self.client_combo,
            self.address_combo,
            self.add_destination_button,
            self.destination_table,
            self.destination_budget_description_input,
            self.add_product_button,
            self.product_table,
            self.next_step_button,
            self.save_button,
        )
        for current, following in zip(focus_chain, focus_chain[1:]):
            QWidget.setTabOrder(current, following)
        self._field_focus_filter = _FieldFocusNavigation(
            self,
            (
                self.order_date,
                self.driver_combo,
                self.truck_combo,
                self.trailer_combo,
                self.observations_input,
                self.client_combo,
                self.address_combo,
            ),
        )

    def _focus_step(self, index: int) -> None:
        first_control = {
            0: self.order_date,
            1: self.client_combo,
            2: self.add_product_button,
            3: self.save_button,
        }[index]
        if first_control.isEnabled():
            first_control.setFocus(Qt.TabFocusReason)

    def _previous_step(self) -> None:
        self._go_to_step(self.step_stack.currentIndex() - 1)

    def _next_step(self) -> None:
        self._go_to_step(self.step_stack.currentIndex() + 1)

    def _populate_options(self) -> None:
        _fill_combo(self.driver_combo, _driver_options(with_columns=True))
        _fill_combo(self.carrier_combo, _carrier_options(with_columns=True))
        self.carrier_combo.setEnabled(False)
        _fill_combo(self.client_combo, _client_options(with_columns=True))
        self._refresh_address_options()

    def _load_order(self) -> None:
        if self.order is None:
            return
        # Al abrir una orden guardada se preservan sus patentes (#1094):
        # mientras dura la carga, _refresh_from_driver no aplica sugerencias.
        self._loading_order = True
        try:
            self.order_date.setDate(QDate(self.order.date.year, self.order.date.month, self.order.date.day))
            _set_combo(self.driver_combo, self.order.driver.id)
            self._refresh_from_driver()
            _set_combo(self.truck_combo, self.order.truck.id)
            self._populate_trailer_options(
                carrier_id=self.order.carrier.id,
                preferred=(
                    LoadOrderService._normalize_trailer_domain(self.order.trailer_domain)
                    if self.order.trailer_domain
                    else None
                ),
                autoselect_single=False,
            )
            self.observations_input.setText(self.order.observations or "")
            self.destinations = [
                {
                    "client_id": destination.client.id,
                    "address_id": destination.delivery_address.id,
                    "client_label": destination.client.name,
                    "address_label": f"{destination.delivery_address.client.name} - {destination.delivery_address.address}, {destination.delivery_address.city}",
                    "observations": destination.observations,
                    "products": [
                        {
                            "product_id": product.product.id,
                            "product_label": product.product.name,
                            "quantity": product.quantity,
                            "cantidad_facturar_ahora": product.cantidad_facturar_ahora,
                            "cantidad_segundo_precio": product.cantidad_segundo_precio,
                            "segundo_precio_neto_unitario": product.segundo_precio_neto_unitario,
                            "unit": product.unit,
                            "precio_neto_unitario": product.precio_neto_unitario,
                            "descuento_porcentaje": product.descuento_porcentaje,
                            "iva_porcentaje": product.iva_porcentaje,
                            "total": product.total,
                        }
                        for product in destination.products
                    ],
                }
                for destination in self.order.destinations.order_by()
            ]
            self._render_destinations()
            self._render_review()
            self._update_save_button_state()
            duplicate_message = self._duplicate_merchandise_message()
            if duplicate_message:
                self.feedback.show_error(
                    f"La orden contiene mercaderia duplicada: {duplicate_message} "
                    "Quite el duplicado antes de guardar o armar pallets.",
                    focus_widget=self.product_table,
                )
        finally:
            self._loading_order = False

    def _refresh_from_driver(self) -> None:
        driver_id = self.driver_combo.currentData()
        if driver_id is None:
            self.carrier_combo.setCurrentIndex(-1)
            _fill_combo(self.truck_combo, [])
            _fill_combo(self.trailer_combo, [])
            self._update_save_button_state()
            return
        try:
            driver = Driver.get_by_id(driver_id)
        except Driver.DoesNotExist:
            self.carrier_combo.setCurrentIndex(-1)
            _fill_combo(self.truck_combo, [])
            _fill_combo(self.trailer_combo, [])
            self._update_save_button_state()
            return
        try:
            carrier = driver.carrier
        except Carrier.DoesNotExist:
            carrier = None
        if carrier is None or not carrier.active:
            self.carrier_combo.setCurrentIndex(-1)
            _fill_combo(self.truck_combo, [])
            _fill_combo(self.trailer_combo, [])
            if carrier is None:
                self.feedback.show_warning(
                    "El chofer seleccionado no tiene transportista asociado.",
                    focus_widget=self.driver_combo,
                )
            else:
                self.feedback.show_warning(
                    "El transportista asociado al chofer esta inactivo.",
                    focus_widget=self.driver_combo,
                )
            self._update_save_button_state()
            return
        carrier_id = carrier.id
        if self.carrier_combo.findData(carrier_id) < 0:
            _fill_combo(self.carrier_combo, _carrier_options(with_columns=True))
        _set_combo(self.carrier_combo, carrier_id)
        truck_options = _truck_options(carrier_id=carrier_id, with_columns=True)
        _fill_combo(self.truck_combo, truck_options)
        if not truck_options:
            self.feedback.show_warning(
                "No hay camiones activos para el transportista seleccionado.",
                focus_widget=self.truck_combo,
            )
        if getattr(self, "_loading_order", False):
            # Carga de una orden guardada: solo cargar opciones; las
            # patentes guardadas se seleccionan en _load_order (#1094).
            self._populate_trailer_options(
                carrier_id=carrier_id, preferred=None, autoselect_single=False
            )
            self._update_save_button_state()
            return
        suggestion = TransportSuggestionService().suggest_for_driver(driver)
        if suggestion.truck is not None and self.truck_combo.findData(suggestion.truck.id) >= 0:
            _set_combo(self.truck_combo, suggestion.truck.id)
        self._populate_trailer_options(
            carrier_id=carrier_id, preferred=suggestion.trailer_domain
        )
        self._update_save_button_state()

    def _populate_trailer_options(
        self, *, carrier_id: int | None, preferred: str | None = None, autoselect_single: bool = True
    ) -> None:
        options = _trailer_options(carrier_id=carrier_id, with_columns=True)
        _fill_combo(self.trailer_combo, options)
        if preferred and any(option[1] == preferred for option in options):
            self.trailer_combo.setCurrentIndex(self.trailer_combo.findData(preferred))
        elif autoselect_single and len(options) == 1:
            self.trailer_combo.setCurrentIndex(1)

    def _keep_typed_destination(self) -> None:
        """El destino escrito a mano no se borra al perder el foco (#658).

        `commit_combo_text` descarta todo lo que no coincide exactamente con una
        opcion del combo, y como el destino se elige escribiendo, Enter borraba lo
        que el operador acababa de tipear. Aca el texto sin coincidencia se
        conserva: es el alta pendiente, no basura.
        """
        line_edit = self.address_combo.lineEdit()
        if line_edit is None:
            return
        try:
            line_edit.editingFinished.disconnect()
        except (RuntimeError, TypeError):
            pass
        line_edit.editingFinished.connect(self._commit_address_text)

    def _commit_address_text(self) -> None:
        """Solo confirma el texto que SI es un domicilio del combo.

        No se toca el indice cuando no hay coincidencia: en un combo editable,
        `setCurrentIndex(-1)` borra el texto de la pantalla, que es justamente lo
        que hay que conservar para ofrecer el alta.
        """
        combo = self.address_combo
        index = matching_combo_index(combo, combo.lineEdit().text())
        if index >= 0:
            combo.setCurrentIndex(index)

    def _pending_destination_text(self) -> str:
        """Texto escrito que todavia no identifica un domicilio del combo.

        El combo auto-selecciona el destino cuando el cliente tiene uno solo, asi que
        el indice actual no dice si el operador eligio ese destino o escribio otro.
        Manda lo que esta escrito en pantalla.
        """
        combo = self.address_combo
        line_edit = combo.lineEdit()
        if line_edit is None:
            return ""
        text = line_edit.text().strip()
        if not text:
            return ""
        current = combo.currentIndex()
        if current >= 0 and combo.itemText(current).strip().casefold() == text.casefold():
            return ""
        return text

    def _refresh_address_options(self, *, preferred: int | None = None) -> None:
        client_id = self.client_combo.currentData()
        addresses = (
            _ordered_client_addresses(client_id) if client_id is not None else []
        )
        options = _address_combo_options(addresses, with_columns=True)
        _fill_combo(self.address_combo, options)
        if preferred is not None and self.address_combo.findData(preferred) >= 0:
            _set_combo(self.address_combo, preferred)
        elif preferred is None:
            delivery = [
                address
                for address in addresses
                if client_address_has_delivery_function(address.address_type)
            ]
            fiscal = [
                address
                for address in addresses
                if address.address_type == CLIENT_ADDRESS_TYPE_FISCAL
            ]
            if len(delivery) == 1:
                _set_combo(self.address_combo, delivery[0].id)
            elif not delivery and len(fiscal) == 1:
                _set_combo(self.address_combo, fiscal[0].id)
        if client_id is not None and not addresses:
            self.feedback.show_warning(
                "El cliente seleccionado no tiene lugares de entrega activos.",
                focus_widget=self.client_combo,
            )

    def _open_client_agenda(self):
        client_id = self.client_combo.currentData()
        if client_id is None:
            QMessageBox.information(self, "Agenda", "Seleccione un cliente en el buscador.")
            return
        from app.ui.client_agenda_dialog import ClientAgendaDialog
        ClientAgendaDialog(client_id, self.current_user, self).exec_()

    def _offer_new_delivery_address(self, client_id: int, typed: str) -> int | None:
        """Pregunta siempre si el destino escrito se da de alta, y lo crea si dice que si.

        El alta es decision del operador, no una heuristica: un cliente que entrega en
        un lugar nuevo es el caso normal de la operacion. El domicilio nuevo queda
        asociado al cliente seleccionado y la orden sigue sin cerrarse.
        """
        if not typed:
            return None
        client = Client.get_by_id(client_id)
        existing = _find_client_delivery_address(client_id, typed)
        if existing is not None:
            self._refresh_address_options(preferred=existing.id)
            self.feedback.show_warning(
                f"El lugar de entrega {existing.address}, {existing.city} ya estaba "
                f"cargado para {client.name}: se selecciono ese destino.",
                focus_widget=self.address_combo,
            )
            return existing.id
        answer = QMessageBox.question(
            self,
            "Nuevo lugar de entrega",
            f'"{typed}" no es un lugar de entrega de {client.name}.\n\n'
            "¿Quiere darlo de alta ahora, asociado a ese cliente?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.Yes,
        )
        if answer != QMessageBox.Yes:
            self.feedback.show_warning(
                "No se dio de alta el lugar de entrega. Seleccione uno existente.",
                focus_widget=self.address_combo,
            )
            return None
        as_primary = self._ask_primary_delivery_address(client)
        dialog = ClientAddressEntryDialog(
            current_user=self.current_user,
            client_id=client_id,
            prefill_address=typed,
            is_primary=as_primary,
            parent=self,
        )
        if dialog.exec_() != QDialog.Accepted or dialog.saved_record is None:
            self.feedback.show_warning(
                "No se dio de alta el lugar de entrega. Seleccione uno existente.",
                focus_widget=self.address_combo,
            )
            return None
        self._refresh_address_options(preferred=dialog.saved_record.id)
        return dialog.saved_record.id

    def _ask_primary_delivery_address(self, client) -> bool:
        """El destino principal del cliente lo decide el operador, no el alta (#665).

        El alta manual desde el ABM deja el domicilio nuevo como principal porque ahi
        el operador esta de ese modo. Desde la orden de carga no: se esta cargando un destino
        puntual para una carga y eso no dice nada sobre cual es el domicilio de siempre.
        """
        existing = ClientAddress.select().where(
            (ClientAddress.client == client.id)
            & (ClientAddress.active == True)  # noqa: E712
            & (ClientAddress.address_type.in_((CLIENT_ADDRESS_TYPE_DELIVERY, CLIENT_ADDRESS_TYPE_SHARED)))
        )
        if not existing.exists():
            # El cliente no tenia ningun domicilio de entrega: no hay a que sacarle
            # el principal, asi que este pasa a serlo.
            return True
        answer = QMessageBox.question(
            self,
            "Domicilio principal",
            f"{client.name} ya tiene lugares de entrega cargados.\n\n"
            "¿Querés que este nuevo sea el domicilio principal del cliente?\n\n"
            'Si decís "No", el domicilio principal sigue siendo el que ya estaba.',
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        return answer == QMessageBox.Yes

    def _add_destination(self) -> None:
        client_id = self.client_combo.currentData()
        if client_id is None:
            self.feedback.show_warning(
                "Seleccione cliente y destino.", focus_widget=self.client_combo
            )
            return
        address_id = self.address_combo.currentData()
        typed = self._pending_destination_text()
        if typed:
            # El operador escribio un destino: el indice auto-seleccionado no manda.
            address_id = None
        if address_id is None:
            asked = bool(typed)
            address_id = self._offer_new_delivery_address(client_id, typed)
            if address_id is None:
                # Si se pregunto, el aviso especifico ya esta en pantalla y el
                # generico lo taparia.
                if not asked:
                    self.feedback.show_warning(
                        "Seleccione cliente y destino.", focus_widget=self.address_combo
                    )
                return
        try:
            address = ClientAddress.get_by_id(address_id)
        except ClientAddress.DoesNotExist:
            self.feedback.show_error(
                "El lugar de entrega recien creado ya no existe. Vuelva a cargarlo.",
                focus_widget=self.address_combo,
            )
            return
        if not address.active or address.client.id != client_id:
            self.feedback.show_error(
                "El destino seleccionado no pertenece al cliente o ya no esta activo.",
                focus_widget=self.address_combo,
            )
            return
        for row, destination in enumerate(self.destinations):
            if destination.get("client_id") == client_id and destination.get("address_id") == address_id:
                self.destination_table.setCurrentCell(row, 0)
                self._go_to_step(2)
                self.feedback.show_warning(
                    f"El cliente y lugar de entrega {destination['client_label']} / "
                    f"{destination['address_label']} ya estan cargados. "
                    "Agregue los articulos en el destino existente.",
                    focus_widget=self.destination_table,
                )
                return
        self.destinations.append(
            {
                "client_id": client_id,
                "address_id": address_id,
                # La etiqueta sale del domicilio recien persistido, no del texto
                # que quedo en el combo: asi no se guarda un destino con el
                # nombre de otro cliente o de otro domicilio (#788).
                "client_label": address.client.name,
                "address_label": f"{address.client.name} - {address.address}, {address.city}",
                "observations": None,
                "products": [],
            }
        )
        new_row = len(self.destinations) - 1
        self._render_destinations()
        self.destination_table.setCurrentCell(new_row, 0)
        self._go_to_step(2)
        self.feedback.show_success("Cliente/destino agregado. Ahora agregue productos.")
        self._update_save_button_state()

    def _remove_destination(self) -> None:
        row = self.destination_table.currentRow()
        if row < 0 or row >= len(self.destinations):
            self.feedback.show_warning(
                "Seleccione un cliente/destino.", focus_widget=self.destination_table
            )
            return
        self.destinations.pop(row)
        self._render_destinations()
        self.feedback.show_success("Cliente/destino quitado.")
        self._update_save_button_state()

    def _open_product_dialog(self) -> None:
        row = self.destination_table.currentRow()
        if row < 0 or row >= len(self.destinations):
            self.feedback.show_warning(
                "Seleccione un cliente/destino antes de agregar productos.",
                focus_widget=self.destination_table,
            )
            return
        dest = self.destinations[row]
        client = None
        if dest.get("client_id"):
            try:
                client = Client.get_by_id(dest["client_id"])
            except Client.DoesNotExist:
                pass
        dialog = LoadOrderProductDialog(self, client=client)
        if dialog.exec_() != QDialog.Accepted or dialog.product is None:
            return
        product_id = dialog.product.get("product_id")
        for product_row, product in enumerate(dest["products"]):
            if product.get("product_id") == product_id:
                self.product_table.setCurrentCell(product_row, 0)
                self.feedback.show_error(
                    f"El articulo {product['product_label']} ya esta cargado para "
                    f"{dest['client_label']} / {dest['address_label']}. "
                    "Quite el duplicado o edite la linea existente.",
                    focus_widget=self.product_table,
                )
                return
        self.destinations[row]["products"].append(dialog.product)
        self._render_products(row)
        self._render_destinations()
        self.destination_table.setCurrentCell(row, 0)
        self.feedback.show_success("Producto agregado.")
        self.add_product_button.setFocus(Qt.TabFocusReason)
        self._update_save_button_state()

    def _edit_product(self) -> None:
        destination_row = self.destination_table.currentRow()
        product_row = self.product_table.currentRow()
        if destination_row < 0 or destination_row >= len(self.destinations):
            self.feedback.show_warning(
                "Seleccione un cliente/destino.", focus_widget=self.destination_table
            )
            return
        products = self.destinations[destination_row]["products"]
        if product_row < 0 or product_row >= len(products):
            self.feedback.show_warning(
                "Seleccione un producto para editar.", focus_widget=self.product_table
            )
            return

        dest = self.destinations[destination_row]
        client = None
        if dest.get("client_id"):
            try:
                client = Client.get_by_id(dest["client_id"])
            except Client.DoesNotExist:
                pass

        dialog = LoadOrderProductDialog(
            self,
            client=client,
            product=products[product_row],
        )
        if dialog.exec_() != QDialog.Accepted or dialog.product is None:
            return

        edited_product_id = dialog.product.get("product_id")
        for index, product in enumerate(products):
            if index != product_row and product.get("product_id") == edited_product_id:
                self.feedback.show_error(
                    f"El articulo {product['product_label']} ya esta cargado para "
                    f"{dest['client_label']} / {dest['address_label']}.",
                    focus_widget=self.product_table,
                )
                return

        products[product_row] = dialog.product
        self._render_products(destination_row)
        self._render_destinations()
        self.destination_table.setCurrentCell(destination_row, 0)
        self.product_table.setCurrentCell(product_row, 0)
        self.feedback.show_success("Producto actualizado.")
        self._update_save_button_state()

    def _remove_product(self) -> None:
        destination_row = self.destination_table.currentRow()
        product_row = self.product_table.currentRow()
        if destination_row < 0 or destination_row >= len(self.destinations):
            self.feedback.show_warning(
                "Seleccione un cliente/destino.", focus_widget=self.destination_table
            )
            return
        products = self.destinations[destination_row]["products"]
        if product_row < 0 or product_row >= len(products):
            self.feedback.show_warning(
                "Seleccione un producto.", focus_widget=self.product_table
            )
            return
        products.pop(product_row)
        self._render_products(destination_row)
        self._render_destinations()
        self.destination_table.setCurrentCell(destination_row, 0)
        self.feedback.show_success("Producto quitado.")
        self._update_save_button_state()

    def _render_destinations(self) -> None:
        self.destination_table.setRowCount(len(self.destinations))
        for row_index, destination in enumerate(self.destinations):
            total = sum(p.get("total", 0.0) for p in destination["products"])
            values = (
                destination["client_label"],
                destination["address_label"],
                destination.get("observations") or "-",
                str(len(destination["products"])),
                f"$ {total:,.2f}",
            )
            for column, value in enumerate(values):
                self.destination_table.setItem(row_index, column, QTableWidgetItem(value))
        if self.destinations and self.destination_table.currentRow() < 0:
            self.destination_table.setCurrentCell(0, 0)
        self._select_destination(self.destination_table.currentRow())
        self._render_review()
        self._update_save_button_state()
        self._update_fiscal_notices()

    def _client_selection_changed(self) -> None:
        self._refresh_address_options()
        self._update_fiscal_notices()

    def _update_fiscal_notices(self) -> None:
        if not hasattr(self, "fiscal_notices_label"):
            return
        client_ids = {
            destination.get("client_id")
            for destination in self.destinations
            if destination.get("client_id")
        }
        selected = self.client_combo.currentData()
        if selected is not None:
            client_ids.add(selected)
        if not client_ids:
            self.fiscal_notices_label.hide()
            return
        clients = list(Client.select().where(Client.id.in_(client_ids)))
        try:
            notices = ClientFiscalService(
                current_user=self.current_user
            ).fiscal_notices_for_clients(clients)
        except Exception:
            self.fiscal_notices_label.hide()
            return
        if not notices:
            self.fiscal_notices_label.hide()
            return
        lines = []
        for notice in notices:
            color = "#991b1b" if notice["has_expired"] else "#92400e"
            lines.append(
                f"<span style='color:{color}; font-weight:700;'>"
                f"{notice['client_name']}: {', '.join(notice['messages'])}</span>"
            )
        self.fiscal_notices_label.setText("<br>".join(lines))
        self.fiscal_notices_label.show()

    def _select_destination(self, destination_index: int) -> None:
        self._render_products(destination_index)
        valid = 0 <= destination_index < len(self.destinations)
        with QSignalBlocker(self.destination_budget_description_input):
            value = self.destinations[destination_index].get("observations") if valid else ""
            self.destination_budget_description_input.setPlainText(value or "")
        self.destination_budget_description_input.setEnabled(valid)

    def _update_destination_observations(self) -> None:
        row = self.destination_table.currentRow()
        if row < 0 or row >= len(self.destinations):
            return
        value = self.destination_budget_description_input.toPlainText().strip() or None
        self.destinations[row]["observations"] = value
        self.destination_table.setItem(row, 2, QTableWidgetItem(value or "-"))
        self._render_review()

    def _render_products(self, destination_index: int) -> None:
        products = []
        if 0 <= destination_index < len(self.destinations):
            products = self.destinations[destination_index]["products"]
        self.product_table.setRowCount(len(products))
        for row_index, prod in enumerate(products):
            precio = prod.get("precio_neto_unitario", 0.0)
            dto_pct = prod.get("descuento_porcentaje", 0.0)
            total = prod.get("total", 0.0)
            segundo_precio = prod.get("segundo_precio_neto_unitario")
            cantidad_segundo = prod.get("cantidad_segundo_precio")
            if segundo_precio is not None and cantidad_segundo is not None:
                precio_texto = (
                    f"$ {precio:,.2f} / {cantidad_segundo:g} a $ {segundo_precio:,.2f}"
                )
            else:
                precio_texto = f"$ {precio:,.2f}"
            ahora, despues = _billing_split_values(prod)
            values = (
                prod["product_label"],
                f"{prod['quantity']:g}",
                f"{ahora:g}",
                f"{despues:g}",
                prod["unit"],
                precio_texto,
                f"{dto_pct:g}%",
                f"$ {total:,.2f}",
            )
            for column, value in enumerate(values):
                self.product_table.setItem(row_index, column, QTableWidgetItem(value))
        self._render_review()

    def _render_review(self) -> None:
        rows = []
        total_pedido = 0.0
        total_facturado = 0.0
        for destination in self.destinations:
            for product in destination["products"]:
                total = float(product.get("total") or 0.0)
                total_pedido += total
                ahora, despues = _billing_split_values(product)
                cantidad = float(product.get("quantity") or 0.0)
                if cantidad:
                    total_facturado += total * (ahora / cantidad)
                rows.append(
                    (
                        destination["client_label"],
                        destination["address_label"],
                        product.get("product_label", "-"),
                        f"{cantidad:g}" if cantidad else "-",
                        f"{ahora:g}",
                        f"{despues:g}",
                        product.get("unit", "-"),
                        f"$ {total:,.2f}" if total else "-",
                        destination.get("observations") or "-",
                    )
                )
        self.review_table.setRowCount(len(rows))
        for row_index, values in enumerate(rows):
            for column, value in enumerate(values):
                self.review_table.setItem(row_index, column, QTableWidgetItem(value))
        self.review_totals_label.setText(
            f"Total pedido: $ {total_pedido:,.2f}    "
            f"Facturado ahora: $ {total_facturado:,.2f}    "
            f"A facturar después: $ {total_pedido - total_facturado:,.2f}"
        )
        self._update_save_button_state()

    def _save_blocking_issue(
        self,
    ) -> tuple[str | None, QWidget | None, int | None, int | None]:
        """Motivo de bloqueo, control a enfocar, paso y renglon involucrados (#788).

        El operador tiene que saber que falta y adonde ir. Devolver solo un booleano
        dejaba el boton Guardar sin respuesta visible.
        """
        if self.driver_combo.currentData() is None:
            return "Seleccione un chofer.", self.driver_combo, 0, None
        if self.carrier_combo.currentData() is None:
            return (
                "El chofer no tiene un transportista válido.",
                self.driver_combo,
                0,
                None,
            )
        if self.truck_combo.currentData() is None:
            return "Seleccione un camión / patente.", self.truck_combo, 0, None
        if not self.destinations:
            return (
                "Agregue al menos un cliente y destino.",
                self.client_combo,
                1,
                None,
            )
        for row, destination in enumerate(self.destinations):
            name = destination.get("client_label") or "el cliente"
            if destination.get("client_id") is None:
                return f"Revise el cliente de {name}.", self.client_combo, 1, row
            address_id = destination.get("address_id")
            if address_id is None:
                return (
                    f"El destino de {name} no quedó seleccionado. Vuelva a agregarlo.",
                    self.address_combo,
                    1,
                    row,
                )
            # Los domicilios nuevos se persisten antes que la orden. Confirmar que
            # el ID todavía existe y sigue asociado al cliente original.
            address = ClientAddress.get_or_none(ClientAddress.id == address_id)
            if address is None or address.client_id != destination["client_id"] or not address.active:
                return (
                    f"El domicilio de entrega de {name} ya no es válido. Revise el destino.",
                    self.destination_table,
                    1,
                    row,
                )
            products = destination.get("products") or []
            if not products:
                return (
                    f"Agregue al menos un producto para {name}.",
                    self.add_product_button,
                    2,
                    row,
                )
            for product in products:
                if product.get("product_id") is None:
                    return (
                        f"Revise el producto sin seleccionar de {name}.",
                        self.add_product_button,
                        2,
                        row,
                    )
                if product.get("quantity") is None or product.get("quantity") <= 0:
                    return (
                        f"Revise la cantidad del producto de {name}.",
                        self.add_product_button,
                        2,
                        row,
                    )
        duplicate = self._duplicate_merchandise_message()
        if duplicate:
            return (
                f"No se puede guardar: {duplicate} Quite el duplicado.",
                self.product_table,
                2,
                None,
            )
        return None, None, None, None

    def _save_blocking_reason(self) -> str | None:
        return self._save_blocking_issue()[0]

    def _is_ready_to_save(self) -> bool:
        return self._save_blocking_reason() is None

    def _duplicate_merchandise_message(self) -> str | None:
        seen_destinations: set[tuple[int, int]] = set()
        seen_lines: set[tuple[int, int, int]] = set()
        for destination in self.destinations:
            client_id = destination.get("client_id")
            address_id = destination.get("address_id")
            if client_id is None or address_id is None:
                continue
            destination_key = (client_id, address_id)
            destination_label = f"{destination['client_label']} / {destination['address_label']}"
            if destination_key in seen_destinations:
                return f"el cliente y lugar de entrega {destination_label} estan repetidos."
            seen_destinations.add(destination_key)
            for product in destination.get("products") or []:
                product_id = product.get("product_id")
                if product_id is None:
                    continue
                line_key = (*destination_key, product_id)
                if line_key in seen_lines:
                    return (
                        f"el articulo {product['product_label']} esta repetido para "
                        f"{destination_label}."
                    )
                seen_lines.add(line_key)
        return None

    def _update_save_button_state(self) -> None:
        if not hasattr(self, "save_button"):
            return
        reason = self._save_blocking_reason()
        # El botón permanece accionable para que el operador conozca el motivo
        # exacto del bloqueo al hacer clic. No se guarda si hay errores.
        self.save_button.setEnabled(True)
        self.save_button.setToolTip(reason or "Guardar orden.")
        if hasattr(self, "save_hint"):
            if reason:
                self.save_hint.setText(f"Para guardar: {reason}")
                self.save_hint.show()
            else:
                self.save_hint.clear()
                self.save_hint.hide()

    def _selected_trailer_domain(self) -> str | None:
        if not hasattr(self, "trailer_combo"):
            return None
        data = self.trailer_combo.currentData()
        if not data:
            return None
        if not isinstance(data, str):
            return None
        cleaned = "".join(ch for ch in data.strip().upper() if ch.isalnum())
        return cleaned or None

    def _show_driver_blocked(self, exc: DriverBlockedError) -> None:
        """Muestra la OC que bloquea al chofer y permite abrir su detalle (#987)."""
        message = str(exc)
        if not exc.blocking_orders:
            self.feedback.show_error(message, focus_widget=self.driver_combo)
            return
        box = QMessageBox(self)
        box.setObjectName("driverBlockedDialog")
        box.setWindowTitle("Chofer bloqueado")
        box.setIcon(QMessageBox.Warning)
        box.setText(message)
        detail = "\n".join(
            f"OC-{order.order_number:06d} · {_display_status(order.status)} · "
            f"{order.date.strftime('%d/%m/%Y')}"
            for order in exc.blocking_orders
        )
        box.setInformativeText("Órdenes activas que bloquean al chofer:\n" + detail)
        view_button = box.addButton("Ver orden bloqueante", QMessageBox.ActionRole)
        box.addButton("Cerrar", QMessageBox.RejectRole)
        box.exec_()
        if box.clickedButton() is view_button:
            LoadOrderDetailDialog(exc.blocking_orders[0], self).exec_()

    def _save(self) -> None:
        reason, focus_widget, step, destination_row = self._save_blocking_issue()
        if reason:
            if destination_row is not None and 0 <= destination_row < len(self.destinations):
                self.destination_table.setCurrentCell(destination_row, 0)
            if step is not None:
                self._go_to_step(step)
            self.feedback.show_warning(reason, focus_widget=focus_widget)
            # Diagnostico seguro: cantidades y estados, sin nombres ni domicilios.
            logger.warning(
                "Guardar orden bloqueado: %s (destinos=%s, paso=%s, renglon=%s)",
                reason,
                len(self.destinations),
                step,
                destination_row,
            )
            self._update_save_button_state()
            return
        if self.driver_combo.currentData() is None:
            self.feedback.show_warning("Seleccione chofer.", focus_widget=self.driver_combo)
            return
        if self.carrier_combo.currentData() is None:
            self.feedback.show_warning(
                "El chofer seleccionado no tiene transportista asignado.",
                focus_widget=self.driver_combo,
            )
            return
        if self.truck_combo.currentData() is None:
            self.feedback.show_warning(
                "Seleccione camion / patente.", focus_widget=self.truck_combo
            )
            return
        try:
            destinations = []
            for destination in self.destinations:
                destinations.append(
                    {
                        "client": Client.get_by_id(destination["client_id"]),
                        "delivery_address": ClientAddress.get_by_id(destination["address_id"]),
                        "observations": destination.get("observations"),
                        "products": [
                            {
                                "product": Product.get_by_id(product["product_id"]),
                                "quantity": product["quantity"],
                                "cantidad_facturar_ahora": product.get(
                                    "cantidad_facturar_ahora"
                                ),
                                "cantidad_segundo_precio": product.get(
                                    "cantidad_segundo_precio"
                                ),
                                "segundo_precio_neto_unitario": product.get(
                                    "segundo_precio_neto_unitario"
                                ),
                                "precio_neto_unitario": product.get("precio_neto_unitario"),
                                "descuento_porcentaje": product.get("descuento_porcentaje"),
                                "iva_porcentaje": product.get("iva_porcentaje"),
                            }
                            for product in destination["products"]
                        ],
                    }
                )
            if self.order is None:
                self.created_order = self.service.create_order(
                    carrier=Carrier.get_by_id(self.carrier_combo.currentData()),
                    driver=Driver.get_by_id(self.driver_combo.currentData()),
                    truck=Truck.get_by_id(self.truck_combo.currentData()),
                    destinations=destinations,
                    pallets=[],
                    observations=self.observations_input.text().strip() or None,
                    order_date=self.order_date.date().toPyDate(),
                    trailer_domain=self._selected_trailer_domain(),
                )
            else:
                self.created_order = self.service.update_order(
                    self.order,
                    carrier=Carrier.get_by_id(self.carrier_combo.currentData()),
                    driver=Driver.get_by_id(self.driver_combo.currentData()),
                    truck=Truck.get_by_id(self.truck_combo.currentData()),
                    destinations=destinations,
                    observations=self.observations_input.text().strip() or None,
                    date=self.order_date.date().toPyDate(),
                    trailer_domain=self._selected_trailer_domain(),
                )
            self.accept()
        except DriverBlockedError as exc:
            logger.warning("Guardar orden bloqueado por disponibilidad del chofer: %s", exc)
            self._show_driver_blocked(exc)
            self._update_save_button_state()
        except Exception as exc:
            logger.exception("No se pudo guardar la orden de carga")
            message = str(exc).strip()
            if not message:
                message = (
                    f"No se pudo guardar la orden ({type(exc).__name__}). "
                    "El borrador se conserva; puede reintentar."
                )
            self.feedback.show_error(message)
            self._update_save_button_state()


def _billing_split_values(product: dict) -> tuple[float, float]:
    """Devuelve (a facturar ahora, a facturar despues) de un renglon en pantalla.

    Sin reparto explicito toda la cantidad se factura de una vez, que es el
    comportamiento historico de las ordenes ya emitidas.
    """
    quantity = float(product.get("quantity") or 0.0)
    split = product.get("cantidad_facturar_ahora")
    if split is None:
        return quantity, 0.0
    ahora = max(min(float(split), quantity), 0.0)
    return ahora, max(quantity - ahora, 0.0)


class LoadOrderProductDialog(QDialog):
    def __init__(
        self,
        parent=None,
        *,
        client: Client | None = None,
        product: dict | None = None,
    ):
        super().__init__(parent)
        self.product: dict | None = None
        self.client = client
        self._initial_product = product
        self.setObjectName("loadOrderProductDialog")
        self.setWindowTitle("Editar producto" if product is not None else "Agregar producto")
        self.resize(500, 500)
        # El operador todavia no toco el reparto de cantidades.
        self._split_editado = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 14)
        layout.setSpacing(10)
        title = QLabel("Editar producto" if product is not None else "Agregar producto")
        title.setObjectName("dialogTitle")
        layout.addWidget(title)

        form = QGridLayout()
        form.setHorizontalSpacing(10)
        form.setVerticalSpacing(6)

        self.product_combo = SearchableComboBox(
            placeholder="Buscar producto...",
            search_headers=("Código", "Producto"),
        )
        self.product_combo.setObjectName("productDialogProductInput")
        self.quantity_input = QDoubleSpinBox()
        self.quantity_input.setObjectName("productDialogQuantityInput")
        self.quantity_input.setRange(0, 999999)
        self.quantity_input.setDecimals(2)
        # El operador carga la cantidad total y cuanto queda para facturar despues.
        # La parte que se factura hoy se deriva de esas dos.
        self.cantidad_despues_input = QDoubleSpinBox()
        self.cantidad_despues_input.setObjectName("productDialogCantidadFacturarDespuesInput")
        self.cantidad_despues_input.setRange(0, 999999)
        self.cantidad_despues_input.setDecimals(2)
        self.cantidad_ahora_label = QLabel("0.00")
        self.cantidad_ahora_label.setObjectName("productDialogCantidadFacturarAhora")
        self.precio_input = QDoubleSpinBox()
        self.precio_input.setObjectName("productDialogPrecioInput")
        configure_money_input(self.precio_input)
        self.descuento_input = QDoubleSpinBox()
        self.descuento_input.setObjectName("productDialogDescuentoInput")
        self.descuento_input.setRange(0, 100)
        self.descuento_input.setDecimals(2)
        self.descuento_input.setSuffix(" %")
        self.iva_input = QDoubleSpinBox()
        self.iva_input.setObjectName("productDialogIvaInput")
        self.iva_input.setRange(0, 100)
        self.iva_input.setDecimals(2)
        self.iva_input.setSuffix(" %")
        self.iva_input.setEnabled(False)
        # Segundo precio opcional: parte de la cantidad va a otro precio neto.
        self.segundo_precio_check = QCheckBox("Segundo precio")
        self.segundo_precio_check.setObjectName("productDialogSegundoPrecioCheck")
        self.cantidad_segundo_input = QDoubleSpinBox()
        self.cantidad_segundo_input.setObjectName("productDialogCantidadSegundoPrecioInput")
        self.cantidad_segundo_input.setRange(0, 999999)
        self.cantidad_segundo_input.setDecimals(2)
        self.segundo_precio_input = QDoubleSpinBox()
        self.segundo_precio_input.setObjectName("productDialogSegundoPrecioInput")
        configure_money_input(self.segundo_precio_input)
        self._set_second_price_fields_enabled(False)

        form.addWidget(QLabel("Producto"), 0, 0)
        form.addWidget(self.product_combo, 0, 1, 1, 2)
        form.addWidget(QLabel("Cantidad total"), 1, 0)
        form.addWidget(self.quantity_input, 1, 1, 1, 2)
        form.addWidget(QLabel("Cantidad a facturar después"), 2, 0)
        form.addWidget(self.cantidad_despues_input, 2, 1, 1, 2)
        form.addWidget(QLabel("Cantidad a facturar ahora"), 3, 0)
        form.addWidget(self.cantidad_ahora_label, 3, 1, 1, 2)
        form.addWidget(QLabel("Precio neto unitario"), 4, 0)
        form.addWidget(self.precio_input, 4, 1, 1, 2)
        form.addWidget(QLabel("Descuento"), 5, 0)
        form.addWidget(self.descuento_input, 5, 1)
        form.addWidget(QLabel("IVA"), 5, 2)
        form.addWidget(self.iva_input, 5, 3)
        form.addWidget(self.segundo_precio_check, 6, 0, 1, 3)
        form.addWidget(QLabel("Cantidad a otro precio"), 7, 0)
        form.addWidget(self.cantidad_segundo_input, 7, 1, 1, 2)
        form.addWidget(QLabel("Otro precio neto unitario"), 8, 0)
        form.addWidget(self.segundo_precio_input, 8, 1, 1, 2)
        layout.addLayout(form)

        totals_grid = QGridLayout()
        totals_grid.setVerticalSpacing(4)
        self.neto_subtotal_label = QLabel("$ 0.00")
        self.neto_subtotal_label.setObjectName("productDialogNetoSubtotal")
        self.descuento_importe_label = QLabel("$ 0.00")
        self.descuento_importe_label.setObjectName("productDialogDescuentoImporte")
        self.neto_gravado_label = QLabel("$ 0.00")
        self.neto_gravado_label.setObjectName("productDialogNetoGravado")
        self.iva_importe_label = QLabel("$ 0.00")
        self.iva_importe_label.setObjectName("productDialogIvaImporte")
        self.total_label = QLabel("$ 0.00")
        self.total_label.setObjectName("productDialogTotal")
        self.total_label.setStyleSheet("font-weight: bold; font-size: 16px;")
        self.total_facturado_label = QLabel("$ 0.00")
        self.total_facturado_label.setObjectName("productDialogTotalFacturadoAhora")
        self.total_diferido_label = QLabel("$ 0.00")
        self.total_diferido_label.setObjectName("productDialogTotalFacturarDespues")

        totals_grid.addWidget(QLabel("Neto subtotal:"), 0, 0)
        totals_grid.addWidget(self.neto_subtotal_label, 0, 1)
        totals_grid.addWidget(QLabel("Descuento:"), 1, 0)
        totals_grid.addWidget(self.descuento_importe_label, 1, 1)
        totals_grid.addWidget(QLabel("Neto gravado:"), 2, 0)
        totals_grid.addWidget(self.neto_gravado_label, 2, 1)
        totals_grid.addWidget(QLabel("IVA:"), 3, 0)
        totals_grid.addWidget(self.iva_importe_label, 3, 1)
        totals_grid.addWidget(QLabel("Total:"), 4, 0)
        totals_grid.addWidget(self.total_label, 4, 1)
        totals_grid.addWidget(QLabel("Total facturado ahora:"), 5, 0)
        totals_grid.addWidget(self.total_facturado_label, 5, 1)
        totals_grid.addWidget(QLabel("Total a facturar después:"), 6, 0)
        totals_grid.addWidget(self.total_diferido_label, 6, 1)
        layout.addLayout(totals_grid)

        self.feedback = FormFeedback("productDialogFeedback")
        layout.addWidget(self.feedback)

        footer = QHBoxLayout()
        footer.addStretch(1)
        cancel_button = _action_button("cancelProductButton", "Cancelar", secondary=True)
        cancel_button.setFocusPolicy(Qt.NoFocus)
        self.add_button = _action_button(
            "confirmProductButton",
            "Guardar cambios" if product is not None else "Agregar",
        )
        footer.addWidget(cancel_button)
        footer.addWidget(self.add_button)
        layout.addLayout(footer)

        _fill_combo(self.product_combo, _product_search_options())
        self.product_combo.currentIndexChanged.connect(self._on_product_changed)
        self.quantity_input.valueChanged.connect(self._on_total_changed)
        self.cantidad_despues_input.valueChanged.connect(self._on_split_changed)
        self.precio_input.valueChanged.connect(self._recalculate)
        self.descuento_input.valueChanged.connect(self._recalculate)
        self.segundo_precio_check.toggled.connect(self._on_segundo_precio_toggled)
        self.cantidad_segundo_input.valueChanged.connect(self._recalculate)
        self.segundo_precio_input.valueChanged.connect(self._recalculate)
        cancel_button.clicked.connect(self.reject)
        self.add_button.clicked.connect(self._accept_product)
        focus_chain = (
            self.product_combo,
            self.quantity_input,
            self.cantidad_despues_input,
            self.precio_input,
            self.descuento_input,
            self.add_button,
            self.segundo_precio_check,
            self.cantidad_segundo_input,
            self.segundo_precio_input,
        )
        for current, following in zip(focus_chain, focus_chain[1:]):
            QWidget.setTabOrder(current, following)
        self._field_focus_filter = _FieldFocusNavigation(
            self,
            (
                self.product_combo,
                self.quantity_input,
                self.cantidad_despues_input,
                self.precio_input,
                self.descuento_input,
                self.segundo_precio_check,
                self.cantidad_segundo_input,
                self.segundo_precio_input,
            ),
        )
        if product is not None:
            self._load_product(product)
        self.product_combo.setFocus(Qt.TabFocusReason)

    def _load_product(self, product: dict) -> None:
        product_id = product.get("product_id")
        index = self.product_combo.findData(product_id)
        if index >= 0:
            with QSignalBlocker(self.product_combo):
                self.product_combo.setCurrentIndex(index)
        cantidad = float(product.get("quantity") or 0.0)
        split = product.get("cantidad_facturar_ahora")
        self._split_editado = split is not None
        despues = 0.0 if split is None else cantidad - float(split)
        with QSignalBlocker(self.quantity_input), QSignalBlocker(self.cantidad_despues_input):
            self.quantity_input.setValue(cantidad)
            self.cantidad_despues_input.setValue(despues)
        self.precio_input.setValue(float(product.get("precio_neto_unitario") or 0.0))
        self.descuento_input.setValue(float(product.get("descuento_porcentaje") or 0.0))
        self.iva_input.setValue(float(product.get("iva_porcentaje") or 0.0))
        self.segundo_precio_check.setChecked(
            product.get("cantidad_segundo_precio") is not None
            and product.get("segundo_precio_neto_unitario") is not None
        )
        with QSignalBlocker(self.cantidad_segundo_input), QSignalBlocker(self.segundo_precio_input):
            self.cantidad_segundo_input.setValue(
                float(product.get("cantidad_segundo_precio") or 0.0)
            )
            self.segundo_precio_input.setValue(
                float(product.get("segundo_precio_neto_unitario") or 0.0)
            )
        self.segundo_precio_check.setEnabled(despues <= 0)
        self._recalculate()

    def _on_product_changed(self) -> None:
        product_id = self.product_combo.currentData()
        if product_id is None:
            return
        try:
            product = Product.get_by_id(product_id)
        except Product.DoesNotExist:
            return
        self.precio_input.setValue(_product_price_for_client(product, self.client))
        if product.tipo_iva:
            self.iva_input.setValue(product.tipo_iva.porcentaje)
        elif self.iva_input.value() == 0:
            self.iva_input.setValue(21.0)
        if self.client and self.descuento_input.value() == 0:
            self.descuento_input.setValue(self.client.descuento_porcentaje or 0.0)
        self._recalculate()

    def _on_split_changed(self, value: float) -> None:
        self._split_editado = True
        if value > 0 and self.segundo_precio_check.isChecked():
            # Los dos repartos no se combinan: al cargar la parte diferida se
            # apaga el segundo precio.
            self.segundo_precio_check.setChecked(False)
        self.segundo_precio_check.setEnabled(value <= 0)
        self._recalculate()

    def _set_second_price_fields_enabled(self, enabled: bool) -> None:
        self.cantidad_segundo_input.setEnabled(enabled)
        self.segundo_precio_input.setEnabled(enabled)

    def _on_segundo_precio_toggled(self, checked: bool) -> None:
        self._set_second_price_fields_enabled(checked)
        if checked:
            # Mientras hay segundo precio no se reparte facturacion.
            with QSignalBlocker(self.cantidad_despues_input):
                self.cantidad_despues_input.setValue(0.0)
            self._split_editado = False
            self.cantidad_despues_input.setEnabled(False)
        else:
            self.cantidad_despues_input.setEnabled(True)
        self._recalculate()

    def _on_total_changed(self, value: float) -> None:
        """Mantiene la parte pendiente coherente con la cantidad total.

        Mientras el operador no haya repartido, no queda nada pendiente y toda la
        mercaderia se factura de una vez, que es el comportamiento historico. Si ya
        repartio, lo pendiente solo se recorta cuando la nueva total le queda por
        debajo, para no dejar mas mercaderia pendiente que la que sale del camion.
        """
        if not self._split_editado:
            with QSignalBlocker(self.cantidad_despues_input):
                self.cantidad_despues_input.setValue(0.0)
        elif self.cantidad_despues_input.value() > value:
            with QSignalBlocker(self.cantidad_despues_input):
                self.cantidad_despues_input.setValue(value)
        self._recalculate()

    def _line_segments(self) -> list[tuple[float, float]]:
        """``(cantidad, precio)`` de cada tramo que muestra el diálogo."""
        quantity = self.quantity_input.value()
        precio = self.precio_input.value()
        if self.segundo_precio_check.isChecked():
            cantidad_segundo = self.cantidad_segundo_input.value()
            segundo_precio = self.segundo_precio_input.value()
            if 0 < cantidad_segundo < quantity and segundo_precio > 0:
                return [
                    (quantity - cantidad_segundo, precio),
                    (cantidad_segundo, segundo_precio),
                ]
        return [(quantity, precio)]

    def _computed_amounts(self):
        return [
            compute_line_amounts(
                quantity=cantidad,
                unit_price=precio,
                discount_percentage=self.descuento_input.value(),
                vat_percentage=self.iva_input.value(),
            )
            for cantidad, precio in self._line_segments()
        ]

    def _recalculate(self) -> None:
        quantity = self.quantity_input.value()
        despues = min(self.cantidad_despues_input.value(), quantity)
        ahora = max(quantity - despues, 0.0)
        self.cantidad_ahora_label.setText(f"{ahora:g}")
        amounts = self._computed_amounts()
        neto_subtotal = sum(amount.net_subtotal for amount in amounts)
        descuento_importe = sum(amount.discount_amount for amount in amounts)
        neto_gravado = sum(amount.net_taxable for amount in amounts)
        iva_importe = sum(amount.vat_amount for amount in amounts)
        total = sum(amount.total for amount in amounts)
        self.neto_subtotal_label.setText(f"$ {neto_subtotal:,.2f}")
        self.descuento_importe_label.setText(f"$ {descuento_importe:,.2f}")
        self.neto_gravado_label.setText(f"$ {neto_gravado:,.2f}")
        self.iva_importe_label.setText(f"$ {iva_importe:,.2f}")
        self.total_label.setText(f"$ {total:,.2f}")
        # Las dos partes del reparto comparten precio, asi que el importe se
        # reparte proporcional a la cantidad y suma exactamente el total.
        factor = (ahora / quantity) if quantity else 0.0
        self.total_facturado_label.setText(f"$ {float(total) * factor:,.2f}")
        self.total_diferido_label.setText(f"$ {float(total) * (1.0 - factor):,.2f}")

    def _accept_product(self) -> None:
        product_id = self.product_combo.currentData()
        quantity = self.quantity_input.value()
        if product_id is None:
            self.feedback.show_warning(
                "Seleccione un producto.", focus_widget=self.product_combo
            )
            return
        if quantity <= 0:
            self.feedback.show_warning(
                "La cantidad debe ser mayor a cero.", focus_widget=self.quantity_input
            )
            return
        cantidad_despues = self.cantidad_despues_input.value()
        if cantidad_despues > quantity:
            self.feedback.show_warning(
                "La cantidad a facturar después no puede superar la cantidad total.",
                focus_widget=self.cantidad_despues_input,
            )
            return
        cantidad_segundo = None
        segundo_precio = None
        if self.segundo_precio_check.isChecked():
            if cantidad_despues > 0:
                self.feedback.show_warning(
                    "El segundo precio no se puede combinar con la cantidad a "
                    "facturar después.",
                    focus_widget=self.cantidad_despues_input,
                )
                return
            cantidad_segundo = self.cantidad_segundo_input.value()
            segundo_precio = self.segundo_precio_input.value()
            if cantidad_segundo <= 0 or cantidad_segundo >= quantity:
                self.feedback.show_warning(
                    "La cantidad a otro precio debe ser mayor a cero y menor que "
                    "la cantidad total.",
                    focus_widget=self.cantidad_segundo_input,
                )
                return
            if segundo_precio <= 0:
                self.feedback.show_warning(
                    "El otro precio neto unitario debe ser mayor a cero.",
                    focus_widget=self.segundo_precio_input,
                )
                return
        product = Product.get_by_id(product_id)
        amounts = self._computed_amounts()
        self.product = {
            "product_id": product_id,
            "product_label": product.name,
            "quantity": quantity,
            "cantidad_facturar_ahora": (
                None if cantidad_despues <= 0 else quantity - cantidad_despues
            ),
            "cantidad_segundo_precio": cantidad_segundo,
            "segundo_precio_neto_unitario": segundo_precio,
            "unit": product.unit,
            "precio_neto_unitario": self.precio_input.value(),
            "descuento_porcentaje": self.descuento_input.value(),
            "iva_porcentaje": self.iva_input.value(),
            "neto_subtotal": float(sum(amount.net_subtotal for amount in amounts)),
            "descuento_importe": float(sum(amount.discount_amount for amount in amounts)),
            "neto_gravado": float(sum(amount.net_taxable for amount in amounts)),
            "iva_importe": float(sum(amount.vat_amount for amount in amounts)),
            "total": float(sum(amount.total for amount in amounts)),
        }
        self.accept()


def _detail_row(label_text: str) -> tuple[QLabel, QLabel]:
    label = QLabel(label_text)
    label.setObjectName("detailLabel")
    value = QLabel("-")
    value.setObjectName("detailValue")
    value.setWordWrap(True)
    return label, value


def _load_order_kpis(service: LoadOrderService) -> list[tuple[str, str, str]]:
    try:
        issued_today = (
            LoadOrder.select()
            .where((LoadOrder.date == QDate.currentDate().toPyDate()) & (LoadOrder.status == LoadOrder.STATUS_ISSUED))
            .count()
        )
    except (InterfaceError, OperationalError):
        issued_today = 0
    return [
        ("Pendientes", str(service.pending_count()), "Órdenes sin emitir"),
        ("Emitidas hoy", str(issued_today), "Órdenes emitidas"),
        ("Camiones en carga", str(service.blocked_driver_count()), "En proceso"),
        ("Entregas del día", str(service.today_count()), "Programadas hoy"),
    ]


def _format_order_number(number: int) -> str:
    return f"OC-{number:06d}"


def _display_status(status: str) -> str:
    return {"Borrador": "Pendiente", "Preparacion": "Pendiente", "Cerrada": "Entregada"}.get(status, status)


def _status_key(status: str) -> str:
    return _display_status(status).replace(" ", "")


def _status_color(status: str, theme: Theme | None = None):
    """Color de estado legible sobre la fila en tema claro y oscuro.

    Los colores cumplen contraste WCAG AA (>= 4,5:1) contra los fondos de
    fila de cada tema (blanco/#fbfdff en claro y #1b222c/#232b36 en oscuro).
    """
    if theme is None:
        theme = load_theme()
    if theme is Theme.DARK:
        colors = {
            "Pendiente": "#fbbf24",
            "Borrador": "#fbbf24",
            "Preparacion": "#fbbf24",
            "Emitida": "#86efac",
            "Cerrada": "#cbd5e1",
            "Entregada": "#cbd5e1",
            "Anulada": "#fca5a5",
        }
        default = "#93c5fd"
    else:
        colors = {
            "Pendiente": "#92400e",
            "Borrador": "#92400e",
            "Preparacion": "#92400e",
            "Emitida": "#166534",
            "Cerrada": "#475569",
            "Entregada": "#475569",
            "Anulada": "#b91c1c",
        }
        default = "#1d4ed8"
    return QColor(colors.get(status, default))


def _estimated_weight(pallet) -> str:
    if pallet is None:
        return "-"
    return f"{pallet.weight * pallet.quantity:g} kg"


def _can_annul_load_orders(user) -> bool:
    if user is None:
        return False
    try:
        return can_annul_load_orders(user)
    except (InterfaceError, OperationalError):
        return False


def _can_edit_load_order_traceability(user) -> bool:
    if user is None:
        return False
    try:
        return PermissionService().has_permission(
            user,
            "Operaciones",
            "cargar lote",
            "Órdenes de carga",
        )
    except (InterfaceError, OperationalError):
        return False


def _can_annul_payments(user) -> bool:
    if user is None:
        return False
    try:
        return PermissionService().has_permission(
            user,
            "Cuenta corriente",
            "anular",
            "Anulación de pagos",
        )
    except (InterfaceError, OperationalError):
        return False


def _can_print_payment_receipts(user) -> bool:
    if user is None:
        return False
    try:
        permissions = PermissionService()
        return permissions.has_permission(
            user,
            "Cuenta corriente",
            "imprimir",
            "Recibos",
        ) or permissions.has_permission(
            user,
            "Cuenta corriente",
            "reimprimir",
            "Recibos",
        )
    except (InterfaceError, OperationalError):
        return False


def _can_reprint_load_orders(user) -> bool:
    if user is None:
        return False
    try:
        return PermissionService().has_permission(
            user,
            "Operaciones",
            "reimprimir",
            "Órdenes de carga",
        )
    except (InterfaceError, OperationalError):
        return False


def _has_printed_load_order(order: LoadOrder) -> bool:
    try:
        return (
            AuditLog.select()
            .where(
                AuditLog.module == "Ordenes de carga",
                AuditLog.action == "imprimir",
                AuditLog.record_ref == f"LoadOrder:{order.id}",
            )
            .exists()
        )
    except (InterfaceError, OperationalError):
        return False


class _SearchResultsDialog(QDialog):
    def __init__(self, results: dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Resultados de busqueda")
        self.setMinimumWidth(520)
        self.setMaximumWidth(640)
        self._selected = None
        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        _group_labels = {
            "ordenes": "Ordenes de carga",
            "clientes": "Clientes",
            "choferes": "Choferes",
            "transportistas": "Transportistas",
            "camiones": "Camiones",
        }
        for group_key in ("ordenes", "clientes", "choferes", "transportistas", "camiones"):
            items = results.get(group_key, [])
            if not items:
                continue
            group_label = QLabel(_group_labels[group_key])
            group_label.setStyleSheet("font-weight: bold; font-size: 10pt; color: #1e293b;")
            layout.addWidget(group_label)
            for item in items:
                btn = QPushButton(item["label"])
                btn.setObjectName("searchResultItem")
                btn.setCursor(Qt.PointingHandCursor)
                btn.clicked.connect(lambda checked, r=item: self._select(r))
                layout.addWidget(btn)

        if not any(results.values()):
            layout.addWidget(QLabel("Sin resultados."))

    def _select(self, result: dict) -> None:
        self._selected = result
        self.accept()

    def selected_result(self) -> dict | None:
        return self._selected


def _open_print_output(path: Path) -> None:
    target = Path(path).resolve()
    startfile = getattr(os, "startfile", None)
    if startfile is not None:
        startfile(str(target))
        return
    webbrowser.open(target.as_uri())


def _matches_load_order_grid_snapshot(
    order: LoadOrder,
    snapshot: dict | None,
    query: str,
) -> bool:
    snapshot = snapshot or {}
    text = " ".join(
        (
            _format_order_number(order.order_number),
            str(order.order_number),
            order.date.strftime("%d/%m/%Y"),
            order.status,
            snapshot.get("carrier_name", ""),
            snapshot.get("driver_name", ""),
            snapshot.get("truck_domain", ""),
            snapshot.get("clients_summary", ""),
            snapshot.get("deliveries_summary", ""),
            snapshot.get("products_summary", ""),
            snapshot.get("destinations_text", ""),
            snapshot.get("products_text", ""),
            order.observations or "",
        )
    )
    return query.lower() in text.lower()


def _matches_load_order_query(order: LoadOrder, query: str) -> bool:
    text = " ".join(
        (
            _format_order_number(order.order_number),
            str(order.order_number),
            order.date.strftime("%d/%m/%Y"),
            order.status,
            order.carrier.name,
            order.driver.name,
            order.truck.domain,
            _summarize_order_clients(order),
            _summarize_order_deliveries(order),
            _summarize_order_products(order),
            _order_destinations_text(order),
            _order_products_text(order),
            order.observations or "",
        )
    )
    return query.lower() in text.lower()


def _can_use_menu_action(user, section: str, action: str, title: str) -> bool:
    if user is None:
        return False
    try:
        return PermissionService().has_permission(user, section, action, title)
    except (InterfaceError, OperationalError):
        return False


def _first_related(rows):
    return next(iter(rows), None)


def _summarize_order_clients(order: LoadOrder) -> str:
    names = []
    for destination in order.destinations:
        if destination.client.name not in names:
            names.append(destination.client.name)
    if not names and order.client is not None:
        names.append(order.client.name)
    if len(names) > 1:
        return f"VARIOS ({len(names)})"
    return names[0] if names else ""


def _summarize_order_deliveries(order: LoadOrder) -> str:
    cities = []
    for destination in order.destinations:
        if destination.delivery_address.city not in cities:
            cities.append(destination.delivery_address.city)
    if not cities and order.delivery_address is not None:
        cities.append(order.delivery_address.city)
    return "; ".join(cities)


def _summarize_order_products(order: LoadOrder) -> str:
    products = list(order.products)
    if not products:
        return ""
    if len(products) == 1:
        return products[0].product.name
    return f"{len(products)} productos"


def _order_destinations_text(order: LoadOrder) -> str:
    parts = [
        f"{destination.client.name}: {destination.delivery_address.address}, {destination.delivery_address.city}"
        for destination in order.destinations
    ]
    if not parts and order.client is not None and order.delivery_address is not None:
        parts.append(f"{order.client.name}: {order.delivery_address.address}, {order.delivery_address.city}")
    return "\n".join(parts) or "-"


def _order_products_text(order: LoadOrder) -> str:
    parts = [
        f"{item.destination.client.name if item.destination else ''}: {item.product.name} x {item.quantity:g} {item.unit}"
        for item in order.products
    ]
    return "\n".join(parts) or "-"


def _combo(object_name: str, options: list[tuple[object, str]], *, include_empty: bool = False) -> QComboBox:
    combo = QComboBox()
    combo.setObjectName(object_name)
    enable_combo_autocomplete(combo)
    _fill_combo(combo, options, include_empty=include_empty)
    return combo


def _fill_combo(combo: QComboBox, options: list[tuple], *, include_empty: bool = True) -> None:
    combo.clear()
    if include_empty:
        combo.addItem("", None)
    for option in options:
        value, label = option[0], option[1]
        combo.addItem(label, value)
        if len(option) > 2 and option[2] is not None:
            combo.setItemData(combo.count() - 1, tuple(option[2]), SEARCH_COLUMNS_ROLE)


def _set_combo(combo: QComboBox, value: object) -> None:
    index = combo.findData(value)
    if index >= 0:
        combo.setCurrentIndex(index)


def _client_options(*, with_columns: bool = False) -> list[tuple]:
    try:
        clients = list(
            Client.select().where(Client.active == True).order_by(Client.name)  # noqa: E712
        )
    except (InterfaceError, OperationalError):
        return []
    if with_columns:
        return [(client.id, client.name, (client.name, client.cuit or "")) for client in clients]
    return [(client.id, client.name) for client in clients]


def _ordered_client_addresses(client_id: int | None = None) -> list[ClientAddress]:
    """Domicilios activos del cliente: primero los de funcion de entrega y luego los fiscales."""
    try:
        query = ClientAddress.select().join(Client).where(
            (ClientAddress.active == True)  # noqa: E712
            & ClientAddress.address_type.in_(
                (
                    CLIENT_ADDRESS_TYPE_DELIVERY,
                    CLIENT_ADDRESS_TYPE_SHARED,
                    CLIENT_ADDRESS_TYPE_FISCAL,
                )
            )
        )
        if client_id is not None:
            query = query.where(ClientAddress.client == client_id)
        addresses = list(query.order_by(Client.name, ClientAddress.city))
    except (InterfaceError, OperationalError):
        return []
    delivery = [
        address
        for address in addresses
        if client_address_has_delivery_function(address.address_type)
    ]
    fiscal = [
        address
        for address in addresses
        if address.address_type == CLIENT_ADDRESS_TYPE_FISCAL
    ]
    return [*delivery, *fiscal]


def _address_combo_options(
    addresses: list[ClientAddress], *, with_columns: bool = False
) -> list[tuple]:
    options = []
    for address in addresses:
        label = f"{address.client.name} - {address.address}, {address.city}"
        if address.address_type == CLIENT_ADDRESS_TYPE_FISCAL:
            label = f"{label} (Fiscal)"
        if with_columns:
            options.append(
                (
                    address.id,
                    label,
                    (address.address, address.city, address.province),
                )
            )
        else:
            options.append((address.id, label))
    return options


def _address_options(client_id: int | None = None, *, with_columns: bool = False) -> list[tuple]:
    return _address_combo_options(
        _ordered_client_addresses(client_id), with_columns=with_columns
    )


def _find_client_delivery_address(client_id: int, typed: str) -> ClientAddress | None:
    """Domicilio de entrega del cliente al que corresponde el texto escrito, si existe.

    El combo muestra `Cliente - calle, ciudad`, asi que escribir `Ruta A` nunca
    coincide con la etiqueta completa. Sin esta comparacion, "siempre preguntar si se
    da de alta" terminaria creando un domicilio duplicado de uno que el cliente ya
    tiene. Se comparan calle, ciudad y launion de ambas, sin tildes ni mayusculas.
    Tambien reconoce el domicilio fiscal activo; si coinciden uno de entrega y uno
    fiscal, gana el de entrega.
    """
    key = normalize_master_text(typed)
    if not key:
        return None
    query = ClientAddress.select().where(
        (ClientAddress.client == client_id)
        & (ClientAddress.active == True)  # noqa: E712
        & ClientAddress.address_type.in_(
            (
                CLIENT_ADDRESS_TYPE_DELIVERY,
                CLIENT_ADDRESS_TYPE_SHARED,
                CLIENT_ADDRESS_TYPE_FISCAL,
            )
        )
    ).order_by(ClientAddress.id)
    addresses = list(query)
    ordered = [
        address
        for address in addresses
        if client_address_has_delivery_function(address.address_type)
    ] + [
        address
        for address in addresses
        if address.address_type == CLIENT_ADDRESS_TYPE_FISCAL
    ]
    for address in ordered:
        street = normalize_master_text(address.address)
        city = normalize_master_text(address.city)
        if key in {street, city, f"{street}{city}"}:
            return address
    return None


def _product_options() -> list[tuple[int, str]]:
    try:
        return [(product.id, product.name) for product in Product.select().where((Product.active == True) & (Product.product_kind == "producto")).order_by(Product.name)]  # noqa: E712
    except (InterfaceError, OperationalError):
        return []


def _carrier_options(*, with_columns: bool = False) -> list[tuple]:
    try:
        carriers = list(
            Carrier.select().where(Carrier.active == True).order_by(Carrier.name)  # noqa: E712
        )
    except (InterfaceError, OperationalError):
        return []
    if with_columns:
        return [
            (carrier.id, carrier.name, (carrier.name, carrier.cuit or ""))
            for carrier in carriers
        ]
    return [(carrier.id, carrier.name) for carrier in carriers]


def _truck_options(carrier_id: int | None = None, *, with_columns: bool = False) -> list[tuple]:
    try:
        if carrier_id is None:
            return []
        trucks = list(
            Truck.select()
            .where((Truck.active == True) & (Truck.carrier == carrier_id))  # noqa: E712
            .order_by(Truck.domain)
        )
    except (InterfaceError, OperationalError):
        return []
    if with_columns:
        carrier = Carrier.get_or_none(carrier_id)
        carrier_name = carrier.name if carrier is not None else ""
        return [
            (truck.id, truck.domain, (truck.domain, carrier_name))
            for truck in trucks
        ]
    return [(truck.id, truck.domain) for truck in trucks]


def _driver_options(carrier_id: int | None = None, *, with_columns: bool = False) -> list[tuple]:
    try:
        query = Driver.select().where(Driver.active == True)  # noqa: E712
        if carrier_id is not None:
            query = query.where(Driver.carrier == carrier_id)
        drivers = list(query.order_by(Driver.name))
    except (InterfaceError, OperationalError):
        return []
    if with_columns:
        carrier_names = {carrier.id: carrier.name for carrier in Carrier.select()}
        return [
            (
                driver.id,
                driver.name,
                (
                    driver.name,
                    driver.cuit or driver.document or "",
                    carrier_names.get(driver.carrier_id, ""),
                ),
            )
            for driver in drivers
        ]
    return [(driver.id, driver.name) for driver in drivers]


def _trailer_options(carrier_id: int | None = None, *, with_columns: bool = False) -> list[tuple]:
    try:
        if carrier_id is None:
            return []
        seen: dict[str, None] = {}
        for truck in (
            Truck.select(Truck.trailer_domain)
            .where(
                (Truck.active == True)  # noqa: E712
                & (Truck.carrier == carrier_id)
                & (Truck.trailer_domain.is_null(False))
            )
            .order_by(Truck.trailer_domain)
        ):
            domain = LoadOrderService._normalize_trailer_domain(truck.trailer_domain or "")
            if domain and domain not in seen:
                seen[domain] = None
        domains = sorted(seen)
    except (InterfaceError, OperationalError):
        return []
    if with_columns:
        return [(domain, domain, (domain,)) for domain in domains]
    return [(domain, domain) for domain in domains]


def _product_search_options() -> list[tuple]:
    try:
        products = {product.id: product for product in Product.select()}
        return [
            (value, label, (products[value].codigo or "", products[value].name))
            for value, label in _product_options()
            if value in products
        ]
    except (InterfaceError, OperationalError):
        return []


def _pallet_options() -> list[tuple[int, str]]:
    try:
        return [(pallet.id, pallet.type) for pallet in PalletType.select().where(PalletType.active == True).order_by(PalletType.type)]  # noqa: E712
    except (InterfaceError, OperationalError):
        return []


def _ensure_demo_user(*, demo_mode: bool = False):
    if not demo_mode:
        return
    service = AuthService()
    if service.authenticate("demo", "demo"):
        return
    service.create_user("demo", "demo", "Administrador")


def _seed_demo_masters():
    RemittanceSeries.get_or_create(
        name="Talonario demo",
        defaults={
            "document_type": "Remito R",
            "point_of_sale": "0001",
            "next_number": 10678,
            "end_number": 10999,
            "active": True,
            "is_default": True,
            "created_by": "demo",
            "updated_by": "demo",
        },
    )
    # Productores, tickets, pagos y cotizaciones demo (#1021). Es idempotente
    # y se corre tambien en una base demo que ya existe, para que la cuenta
    # corriente de productores no quede vacia.
    from app.services.demo_supplier_seed_service import seed_demo_suppliers

    seed_demo_suppliers()
    if _demo_data_exists():
        return
    carrier = Carrier.get_or_create(
        name="Transportista Demo SRL",
        defaults={"cuit": "30777777771", "phone": "3764-111111"},
    )[0]
    driver = Driver.get_or_create(
        name="Chofer Demo",
        defaults={"carrier": carrier, "document": "DNI12345678", "phone": "3764-111112"},
    )[0]
    driver.carrier = carrier
    driver.available = True
    driver.save()
    Truck.get_or_create(domain="ABC123", defaults={"carrier": carrier})

    client_1 = Client.get_or_create(
        cuit="30777777772",
        defaults={
            "name": "Demo 1",
            "iva_condition": "RI",
            "contact": "Demo Principal",
            "descuento_porcentaje": 10.0,
            "lista_precios": 1,
        },
    )[0]
    client_1.lista_precios = 1
    client_1.save()
    _ensure_address(client_1, "Entrega Posadas", "Posadas", active=True)
    _ensure_address(client_1, "Entrega Eldorado", "Eldorado", active=True)

    client_2 = Client.get_or_create(
        cuit="30777777773",
        defaults={"name": "Demo 2", "iva_condition": "RI", "contact": "Demo Secundario", "lista_precios": 2},
    )[0]
    client_2.lista_precios = 2
    client_2.save()
    _ensure_address(client_2, "Entrega Garuhape", "Garuhape", active=True)

    client_inactive = Client.get_or_create(
        cuit="30777777774",
        defaults={"name": "Sin Entregas Activas", "iva_condition": "RI"},
    )[0]
    _ensure_address(client_inactive, "Direccion inactiva", "Posadas", active=False)

    iva_default = TipoIVA.iva_default()
    _ensure_demo_product("Fecula de mandioca", "kg", iva_default, (18000.0, 19000.0, 20000.0, 21000.0))
    _ensure_demo_product("Fecula de maiz", "kg", iva_default, (9500.0, 10000.0, 10500.0, 11000.0))


def _ensure_address(client: Client, label: str, city: str, *, active: bool):
    existing = ClientAddress.get_or_none(
        (ClientAddress.client == client)
        & (ClientAddress.address_type == "entrega")
        & (ClientAddress.province == "Misiones")
        & (ClientAddress.city == city)
        & (ClientAddress.address == label)
    )
    if existing is not None:
        if existing.active != active:
            existing.active = active
        existing.save()
        return existing
    return ClientAddress.create(
        client=client,
        address_type="entrega",
        province="Misiones",
        city=city,
        address=label,
        is_primary=active,
        active=active,
    )


def _ensure_demo_product(
    name: str,
    unit: str,
    iva_default: TipoIVA,
    prices: tuple[float, float, float, float],
    *,
    peso_bolsa: str = "25.000",
) -> Product:
    """Producto de demo, contado en bolsas como el deposito real.

    ``peso_bolsa`` importa mas de lo que parece: Conteo fisico e Inventario
    inicial cuentan **bolsas** y derivan los kilos del peso de bolsa (#651). Un
    producto demo sin peso queda bloqueado en las dos pantallas, o sea que el
    demo no puede ejercitar el camino de bolsas. 25 kg es el formato de bolsa
    que usa la fabrica.
    """
    peso = Decimal(peso_bolsa)
    product, _ = Product.get_or_create(
        name=name,
        defaults={
            "unit": unit,
            "peso_unitario_kg": peso,
            "precio_neto_base": prices[0],
            "precio_lista_1": prices[0],
            "precio_lista_2": prices[1],
            "precio_lista_3": prices[2],
            "precio_lista_4": prices[3],
            "tipo_iva": iva_default,
        },
    )
    changed = False
    for field, value in {
        "precio_neto_base": prices[0],
        "precio_lista_1": prices[0],
        "precio_lista_2": prices[1],
        "precio_lista_3": prices[2],
        "precio_lista_4": prices[3],
        "tipo_iva": iva_default,
    }.items():
        if getattr(product, field) != value:
            setattr(product, field, value)
            changed = True
    # Solo se completa si falta. Si el operador cargo un peso distinto en la
    # demo, el seed no se lo pisa encima.
    if not product.peso_unitario_kg and product.peso_unitario_kg != peso:
        product.peso_unitario_kg = peso
        changed = True
    if changed:
        product.save()
    return product


def _product_price_for_client(product: Product, client: Client | None) -> float:
    price_list = client.lista_precios if client is not None else 1
    if price_list not in (1, 2, 3, 4):
        price_list = 1
    value = getattr(product, f"precio_lista_{price_list}") or 0.0
    if value:
        return value
    return product.precio_neto_base or 0.0


def _demo_data_exists() -> bool:
    try:
        return Carrier.select().count() > 0
    except (InterfaceError, OperationalError):
        return False


STYLES = """
QWidget { background: #f6f8fb; color: #172033; font-family: Arial; font-size: 14px; }
#topbar { background: #ffffff; border-bottom: 1px solid #d9e1ec; min-height: 68px; }
#topbarBrandLogo { background: transparent; }
#sidebarContainer { background: #0f172a; }
#sidebarBrandLogo { background: transparent; }
#globalSearch { background: #ffffff; border: 1px solid #d9e1ec; border-radius: 8px; padding: 10px 14px; color: #334155; }
#topbarIconButton { background: #ffffff; color: #516174; border: 1px solid transparent; padding: 8px 10px; }
#topbarIconButton:hover { border: 1px solid #d9e1ec; background: #f8fafc; }
#userBlock { color: #172033; font-weight: 600; }
#sidebar { background: #ffffff; border-right: 1px solid #d9e1ec; padding: 0px; }
#sidebar::item { min-height: 42px; padding-left: 0px; border-radius: 6px; color: #334155; }
#sidebar::item:selected { background: #e8f1ff; color: #0b6fdc; border-left: 3px solid #0b6fdc; font-weight: 700; }
#sidebar::item:disabled { color: #94a3b8; }
#sidebar QScrollBar:vertical { background: transparent; width: 4px; margin: 0; }
#sidebar QScrollBar::handle:vertical { background: rgba(116,143,171,125); border-radius: 2px; min-height: 24px; }
#sidebar QScrollBar::add-line:vertical, #sidebar QScrollBar::sub-line:vertical,
#sidebar QScrollBar::add-page:vertical, #sidebar QScrollBar::sub-page:vertical { background: transparent; height: 0; }
#sidebar QScrollBar:horizontal { background: transparent; height: 0; }
#statusbar { background: #ffffff; color: #64748b; border-top: 1px solid #d9e1ec; }
#heading { font-size: 25px; font-weight: 700; margin-bottom: 0; color: #111827; }
#subheading { color: #526174; margin-bottom: 6px; }
#loadOrderMetricsStrip {
    color: #334155;
    font-size: 12px;
    font-weight: 600;
    padding: 0 2px 4px 2px;
}
#card, #kpiCard, #contentPanel, #detailPanel, #loadOrderInlineDetailPanel, #formSection {
    background: #ffffff; border: 1px solid #d9e1ec; border-radius: 8px;
}
#card { min-height: 88px; }
#cardValue, #kpiValue { font-size: 28px; font-weight: 700; color: #111827; }
#kpiCard { min-height: 96px; }
#kpiHelper { color: #64748b; font-size: 12px; }
#loadOrderInlineDetailPanel {
    background: #fbfdff;
    border-top: 1px solid #d9e1ec;
    border-left: 0;
    border-right: 0;
    border-bottom: 0;
    border-radius: 0;
}
#formSection { margin-top: 2px; }
#formHint { color: #526174; font-size: 12px; }
#dialogTitle { font-size: 20px; font-weight: 700; color: #111827; }
#sectionTitle { font-size: 14px; font-weight: 700; color: #111827; }
#loadOrderEntryStepList {
    background: #ffffff;
    border: 1px solid #d9e1ec;
    border-radius: 8px;
}
#loadOrderStepTitle {
    color: #64748b;
    font-size: 11px;
    font-weight: 700;
    padding: 2px 6px 6px 6px;
}
QPushButton[stepNav="true"] {
    background: #ffffff;
    color: #334155;
    border: 1px solid transparent;
    border-left: 3px solid transparent;
    border-radius: 6px;
    min-height: 34px;
    padding: 7px 8px;
    text-align: left;
    font-weight: 700;
}
QPushButton[stepNav="true"]:hover {
    background: #f8fafc;
    border: 1px solid #d9e1ec;
    border-left: 3px solid #94a3b8;
}
QPushButton[stepNav="true"]:checked {
    background: #e8f1ff;
    color: #0b6fdc;
    border: 1px solid #b7d3f6;
    border-left: 3px solid #0b6fdc;
}
#detailTitle { font-size: 16px; font-weight: 700; color: #111827; }
#detailOrderNumber { color: #0b6fdc; font-size: 20px; font-weight: 700; margin-top: 6px; }
#detailLabel { color: #64748b; font-size: 12px; margin-top: 7px; }
#detailValue { color: #172033; font-size: 13px; }
#inlineDetailTitle { color: #334155; font-size: 13px; font-weight: 700; }
#inlineDetailOrderNumber { color: #0b6fdc; font-size: 15px; font-weight: 700; }
#inlineDetailOrderStatus { color: #64748b; font-size: 13px; font-weight: 700; }
#inlineDetailSummary { color: #172033; font-size: 12px; font-weight: 600; }
#inlineDetailTransport, #inlineDetailObservations { color: #526174; font-size: 12px; }
#badgePendiente, #badgeEmitida, #badgeEncarga, #badgeEntregada, #badgeAnulada {
    border-radius: 8px; padding: 4px 8px; font-weight: 700; max-width: 120px;
}
#badgePendiente { background: #fff7d6; color: #b45309; border: 1px solid #f6c453; }
#badgeEmitida { background: #dcfce7; color: #15803d; border: 1px solid #86efac; }
#badgeEncarga { background: #dbeafe; color: #0b6fdc; border: 1px solid #93c5fd; }
#badgeEntregada { background: #e5e7eb; color: #475569; border: 1px solid #cbd5e1; }
#badgeAnulada { background: #fee2e2; color: #b91c1c; border: 1px solid #fecaca; }
QPushButton { background: #0b6fdc; color: #ffffff; border: 0; border-radius: 6px; padding: 9px 14px; font-weight: 600; }
QPushButton[secondary="true"] { background: #ffffff; color: #334155; border: 1px solid #d9e1ec; }
QPushButton:disabled { background: #e2e8f0; color: #64748b; }
QLineEdit, QTextEdit, QPlainTextEdit, QSpinBox, QDoubleSpinBox {
    background: #ffffff;
    color: #172033;
    border: 1px solid #cbd5e1;
    border-radius: 6px;
    min-height: 34px;
    padding: 6px 10px;
    selection-background-color: #e8f1ff;
    selection-color: #0f172a;
}
QLineEdit:hover, QTextEdit:hover, QPlainTextEdit:hover, QSpinBox:hover, QDoubleSpinBox:hover {
    border: 1px solid #94a3b8;
}
QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus {
    border: 1px solid #0b6fdc;
    background: #fbfdff;
}
QLineEdit:disabled, QTextEdit:disabled, QPlainTextEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled {
    background: #f1f5f9;
    color: #94a3b8;
    border: 1px solid #e2e8f0;
}
QLineEdit::placeholder {
    color: #94a3b8;
}
QSpinBox, QDoubleSpinBox {
    padding-right: 30px;
}
QSpinBox::up-button, QDoubleSpinBox::up-button {
    subcontrol-origin: border;
    subcontrol-position: top right;
    width: 24px;
    border-left: 1px solid #d9e1ec;
    border-bottom: 1px solid #d9e1ec;
    border-top-right-radius: 6px;
    background: #f8fafc;
}
QSpinBox::down-button, QDoubleSpinBox::down-button {
    subcontrol-origin: border;
    subcontrol-position: bottom right;
    width: 24px;
    border-left: 1px solid #d9e1ec;
    border-bottom-right-radius: 6px;
    background: #f8fafc;
}
/* Sin estas reglas el boton queda como un bloque vacio: el subcontrol existe
   pero no tiene glifo. Las URLs se resuelven en styles_for(). */
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {
    image: url(__FEMAG_CHEVRON_UP__);
    width: 12px;
    height: 8px;
}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {
    image: url(__FEMAG_CHEVRON_DOWN__);
    width: 12px;
    height: 8px;
}
QComboBox, QDateEdit {
    background: #ffffff;
    color: #172033;
    border: 1px solid #cbd5e1;
    border-radius: 6px;
    min-height: 34px;
    padding: 6px 34px 6px 10px;
}
QComboBox:hover, QDateEdit:hover { border: 1px solid #94a3b8; }
QComboBox:focus, QDateEdit:focus { border: 1px solid #0b6fdc; background: #fbfdff; }
QComboBox:disabled, QDateEdit:disabled { background: #f1f5f9; color: #94a3b8; border: 1px solid #e2e8f0; }
QComboBox::drop-down, QDateEdit::drop-down {
    subcontrol-origin: padding;
    subcontrol-position: top right;
    width: 28px;
    border-left: 1px solid #d9e1ec;
    border-top-right-radius: 6px;
    border-bottom-right-radius: 6px;
    background: #f8fafc;
}
QComboBox::down-arrow, QDateEdit::down-arrow {
    image: url(__FEMAG_COMBO_CHEVRON__);
    width: 12px;
    height: 8px;
}
QComboBox::drop-down:hover, QDateEdit::drop-down:hover { background: #eef2f7; }
QComboBox QAbstractItemView {
    background: #ffffff;
    color: #172033;
    border: 1px solid #cbd5e1;
    selection-background-color: #e8f1ff;
    selection-color: #0f172a;
    padding: 4px;
    outline: 0;
}
#addLoadOrderClientButton { min-width: 178px; }
#removeLoadOrderClientButton { min-width: 150px; }
#addLoadOrderProductButton, #removeLoadOrderProductButton { min-width: 132px; }
#saveLoadOrderButton { min-width: 132px; }
QTableWidget { background: #ffffff; alternate-background-color: #fbfdff; gridline-color: #edf2f7; border: 0; selection-background-color: #e8f1ff; selection-color: #0f172a; }
QHeaderView::section { background: #ffffff; color: #334155; border: 0; border-bottom: 1px solid #d9e1ec; padding: 10px; font-weight: 700; }
QProgressBar { background: #f1f5f9; border: 1px solid #e2e8f0; border-radius: 6px; min-height: 20px; color: #334155; font-weight: 700; text-align: center; }
QProgressBar::chunk { background: #1473e6; border-radius: 5px; }
"""


#: Tokens del QSS base que se reemplazan por la URL real del asset.
#:
#: El QSS se escribe una sola vez y las imagenes se resuelven al construir el
#: stylesheet: en la app instalada la ruta relativa no existe (el entrypoint
#: cambia el directorio de trabajo) y el tema oscuro necesita su propia variante
#: del chevron para que se vea sobre el fondo oscuro.
_ASSET_URL_TOKENS = {
    "__FEMAG_CHEVRON_UP__": "chevron-up.svg",
    "__FEMAG_CHEVRON_DOWN__": "chevron-down.svg",
    "__FEMAG_COMBO_CHEVRON__": "chevron-down.svg",
}

_DARK_ASSET_VARIANTS = {
    "chevron-up.svg": "chevron-up-dark.svg",
    "chevron-down.svg": "chevron-down-dark.svg",
}


def _resolve_asset_urls(qss: str, theme: Theme) -> str:
    """Reemplaza los tokens de assets por la URL absoluta del archivo."""
    for token, name in _ASSET_URL_TOKENS.items():
        if theme is Theme.DARK:
            name = _DARK_ASSET_VARIANTS.get(name, name)
        qss = qss.replace(token, ui_asset_url(name))
    return qss


def styles_for(theme: Theme) -> str:
    """Base de estilos del tema pedido.

    ``STYLES`` queda como esta para no romper a los llamadores actuales; el tema
    oscuro es el mismo texto con la paleta invertida (``theme.DARK_OVERRIDES``).
    Las URLs de las imagenes se resuelven aca, contra la ruta real del asset.
    """
    qss = STYLES if theme is Theme.LIGHT else apply_dark_overrides(STYLES)
    return _resolve_asset_urls(qss, theme)
