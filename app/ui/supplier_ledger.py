"""Pantalla "Cuenta corriente productores" (#941).

Muestra la posicion con cada productor (lo que la empresa le debe por tickets
de materia prima y lo que el productor le debe por pagares), el detalle de sus
documentos y sus pagos, y permite registrar y anular pagos sobre el libro de
#940. Lo excluido de la importacion queda a la vista en la misma pantalla.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path
import time

from PyQt5.QtCore import (
    QDate,
    QObject,
    QRunnable,
    QThreadPool,
    QTimer,
    Qt,
    QUrl,
    pyqtSignal,
)
from PyQt5.QtGui import QColor, QCursor, QDesktopServices
from PyQt5.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDateEdit,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QMessageBox,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from app.models.security import User
from app.models.suppliers import (
    Supplier,
    SupplierCompensation,
    SupplierDiscount,
    SupplierDocument,
    SupplierPayment,
)
from app.models.treasury import CashAccount
from app.reports.promissory_note_pdf import (
    export_promissory_note_pdf,
    export_promissory_note_pdf_a4_one_up,
)
from app.reports.supplier_position_export import (
    export_supplier_position_pdf,
    export_supplier_position_xlsx,
)
from app.services.supplier_femagfab_sync_service import (
    FemagFabSupplierSyncService,
    SupplierSyncError,
    SupplierSyncResult,
    can_import_from_femagfab,
)
from app.services.audit_service import AuditService
from app.services.supplier_document_import_service import LegacyDocumentChange
from app.services.supplier_import_reset_service import (
    SupplierImportResetBlocked,
    SupplierImportResetService,
    can_reset_supplier_import,
)
from app.services.supplier_ledger_service import (
    AUDIT_MODULE,
    AllocationRequest,
    DiscountRequest,
    SupplierLedgerError,
    SupplierLedgerService,
    can_annul_payments,
    can_print_payment_receipts,
    can_register_payments,
)
from app.services.supplier_payment_receipt_print_service import (
    PAYMENT_RECEIPTS_DIR,
    SupplierPaymentReceiptPrintService,
)
from app.services.supplier_compensation_service import (
    SupplierCompensationError,
    SupplierCompensationService,
    can_compensate,
)
from app.services.supplier_cancellation_service import (
    SupplierCancellationError,
    SupplierCancellationService,
)
from app.services.supplier_position_service import (
    SupplierDocumentRow,
    SupplierPositionFilters,
    SupplierPositionResult,
    SupplierPositionService,
)
from app.services.supplier_promissory_note_service import (
    SupplierPromissoryNoteError,
    SupplierPromissoryNoteService,
    can_issue_promissory_notes,
    can_reprint_promissory_notes,
)
from app.services.treasury_service import TreasuryService
from app.ui.combo_autocomplete import SearchableComboBox
from app.ui.flow_layout import FlowLayout
from app.ui.form_feedback import FormFeedback
from app.ui.supplier_cancellation_dialog import SupplierCancellationDialog
from app.ui.supplier_compensation_dialog import SupplierCompensationDialog
from app.ui.supplier_legacy_changes_dialog import (
    SupplierLegacyChangesDialog,
)
from app.ui.supplier_payment_dialog import METHOD_LABELS, SupplierPaymentDialog, format_money
from app.ui.supplier_promissory_note_dialog import SupplierPromissoryNoteDialog

#: Donde se guardan los pagarés impressos para que el operador los imprima.
PROMISSORY_NOTES_DIR = Path("outputs") / "promissory_notes"

#: Tiempo maximo de espera de la sincronizacion automatica al abrir (#1065).
AUTO_SYNC_TIMEOUT_MS = 20000

#: Intervalo minimo entre sincronizaciones automaticas exitosas al abrir (#1065).
AUTO_SYNC_MIN_INTERVAL_S = 300

#: Aviso cuando la espera de la sincronizacion automatica vence (#1070).
AUTO_SYNC_TIMEOUT_MESSAGE = (
    "femagfab está tardando; la sincronización sigue en segundo plano y la "
    "pantalla se actualiza cuando termine."
)

#: Aviso cuando ya hay una sincronizacion en curso (#1070).
AUTO_SYNC_IN_PROGRESS_MESSAGE = (
    "Ya hay una sincronización con femagfab en curso; espere a que termine."
)

#: Los workers viven hasta que terminan: si se libera el QRunnable antes de
#: que Qt entregue la senal, la pantalla no recibe el resultado.
_ACTIVE_SYNC_WORKERS: list["_SupplierSyncWorker"] = []


def _monotonic_now() -> float:
    """Reloj monotono reemplazable con monkeypatch en tests."""
    return time.monotonic()


def _widget_is_deleted(widget) -> bool:
    """True cuando Qt ya destruyo el widget (la senal llego tarde)."""
    try:
        from PyQt5 import sip

        return bool(sip.isdeleted(widget))
    except Exception:  # noqa: BLE001 - sin sip disponible se sigue normal
        return False


def _close_worker_database_connection() -> None:
    """Cierra la conexion peewee del hilo actual (el del worker)."""
    database = SupplierDocument._meta.database
    if database is not None and not database.is_closed():
        database.close()


class _SupplierSyncSignals(QObject):
    succeeded = pyqtSignal(object)
    failed = pyqtSignal(str)


class _SupplierSyncWorker(QRunnable):
    """Corre la sincronizacion con femagfab fuera del hilo de la pantalla."""

    def __init__(self, service, user):
        super().__init__()
        self.service = service
        self.user = user
        self.signals = _SupplierSyncSignals()
        self.setAutoDelete(False)

    def run(self) -> None:  # pragma: no cover - corre en otro hilo
        try:
            result = self.service.run(user=self.user)
        except Exception as exc:  # noqa: BLE001 - se avisa sin romper la pantalla
            self.signals.failed.emit(str(exc))
        else:
            self.signals.succeeded.emit(result)
        finally:
            _close_worker_database_connection()

# Rojo: la empresa le debe al productor. Verde: el productor le debe a la
# empresa. En oscuro se usan los mismos tonos que ``theme.DARK_OVERRIDES``
# asigna a esos colores, para que se lean sobre fondo oscuro.
_BALANCE_COLORS = {
    False: (QColor("#b91c1c"), QColor("#15803d")),
    True: (QColor("#f07a8c"), QColor("#5fbf7a")),
}


def _is_dark_theme() -> bool:
    try:
        from app.ui.theme import Theme, load_theme

        return load_theme() is Theme.DARK
    except Exception:  # noqa: BLE001 - sin preferencia legible queda el claro
        return False


class _SortableItem(QTableWidgetItem):
    """Celda que ordena por valor y muestra el texto formateado."""

    def __init__(self, text: str, value):
        super().__init__(text)
        self._value = value

    def __lt__(self, other):
        if isinstance(other, _SortableItem):
            left = self._value if self._value is not None else Decimal("-1e18")
            right = other._value if other._value is not None else Decimal("-1e18")
            return left < right
        return super().__lt__(other)


def _money_item(value: Decimal, *, colored: bool = False) -> QTableWidgetItem:
    item = _SortableItem(format_money(value), Decimal(value))
    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
    if colored and value != 0:
        payable, receivable = _BALANCE_COLORS[_is_dark_theme()]
        item.setForeground(payable if value > 0 else receivable)
    return item


def _date_text(value: date | None) -> str:
    return value.strftime("%d/%m/%Y") if value else ""


def _date_item(value: date | None, *, inferred: bool = False) -> QTableWidgetItem:
    text = _date_text(value) + (" *" if inferred else "")
    item = _SortableItem(text, value.toordinal() if value else None)
    if inferred:
        item.setToolTip("Fecha inferida de los tickets vecinos: el legacy no la tenía confiable.")
    return item


def _table(headers: tuple[str, ...], object_name: str) -> QTableWidget:
    table = QTableWidget(0, len(headers))
    table.setObjectName(object_name)
    table.setHorizontalHeaderLabels(headers)
    table.setAlternatingRowColors(True)
    table.setSelectionBehavior(QTableWidget.SelectRows)
    table.setSelectionMode(QTableWidget.SingleSelection)
    table.setEditTriggers(QTableWidget.NoEditTriggers)
    table.verticalHeader().setVisible(False)
    table.horizontalHeader().setStretchLastSection(True)
    return table


class SupplierLedgerPage(QWidget):
    POSITION_HEADERS = (
        "Productor",
        "Códigos",
        "A pagar",
        "A cobrar",
        "Neto a pagar",
        "Más antiguo",
        "Días",
    )
    DOCUMENT_HEADERS = (
        "Tipo",
        "Número",
        "Fecha",
        "Importe",
        "Saldo importado",
        "Pagado en FEMAG",
        "Pendiente",
    )
    PAYMENT_HEADERS = (
        "Número",
        "Fecha",
        "Medio",
        "Caja",
        "Referencia",
        "Importe",
        "Estado",
        "Registró",
    )
    COMPENSATION_HEADERS = (
        "Fecha",
        "Pagaré",
        "Ticket",
        "Importe",
        "Estado",
        "Observación",
        "Registró",
    )
    DISCOUNT_HEADERS = (
        "Fecha",
        "Ticket",
        "Importe",
        "Motivo",
        "Estado",
        "Pago",
        "Registró",
    )

    KIND_FILTERS = (
        ("Todos los documentos", None),
        ("Tickets de materia prima (a pagar)", SupplierDocument.KIND_TICKET),
        ("Pagarés (a cobrar)", SupplierDocument.KIND_PROMISSORY_NOTE),
    )

    def __init__(
        self,
        *,
        user: User | None,
        current_username: str,
        parent=None,
        service: SupplierPositionService | None = None,
    ):
        super().__init__(parent)
        self.setObjectName("supplierLedgerPage")
        self.user = user
        self.current_username = current_username
        self.service = service or SupplierPositionService()
        self._result = SupplierPositionResult()
        self._documents: list[SupplierDocumentRow] = []
        self._all_documents: list[SupplierDocumentRow] = []
        self._payments: list[SupplierPayment] = []
        self._compensations: list[SupplierCompensation] = []
        self._discounts: list[SupplierDiscount] = []
        self.auto_sync_enabled = True
        self._auto_sync_sequence = 0
        self._auto_sync_token: int | None = None
        self._auto_sync_worker: _SupplierSyncWorker | None = None
        self._auto_sync_timer: QTimer | None = None
        self._auto_sync_timed_out = False
        self._last_sync_result: SupplierSyncResult | None = None
        self._legacy_changes: list[LegacyDocumentChange] = []
        self._last_auto_sync_success_at: float | None = None
        self._build_ui()
        self.refresh()

    # ------------------------------------------------------------------ UI
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)

        header = FlowLayout()
        header.setSpacing(8)
        titles = QVBoxLayout()
        title = QLabel("Cuenta corriente productores")
        title.setStyleSheet("font-size:22px;font-weight:700;")
        subtitle = QLabel(
            "Lo que la empresa le debe a cada productor por tickets de materia prima, "
            "lo que el productor debe por pagarés, y los pagos registrados en FEMAG."
        )
        subtitle.setStyleSheet("color:#64748b;")
        subtitle.setWordWrap(True)
        titles.addWidget(title)
        titles.addWidget(subtitle)
        self.sync_status_label = QLabel("")
        self.sync_status_label.setObjectName("supplierLedgerSyncStatus")
        self.sync_status_label.setStyleSheet("color:#64748b;font-size:12px;")
        self.sync_status_label.hide()
        titles.addWidget(self.sync_status_label)
        header.addLayout(titles)
        self.export_excel_button = QPushButton("Exportar Excel")
        self.export_excel_button.setObjectName("supplierLedgerExportExcel")
        self.export_excel_button.clicked.connect(self.export_excel)
        self.export_pdf_button = QPushButton("Exportar PDF")
        self.export_pdf_button.setObjectName("supplierLedgerExportPdf")
        self.export_pdf_button.clicked.connect(self.export_pdf)
        self.import_button = QPushButton("Importar desde femagfab")
        self.import_button.setObjectName("supplierLedgerImportFemagfab")
        self.import_button.clicked.connect(self.import_from_femagfab)
        self.reset_import_button = QPushButton("Limpiar importación")
        self.reset_import_button.setObjectName("supplierLedgerResetImport")
        self.reset_import_button.clicked.connect(self.reset_import_data)
        self.reset_import_button.setVisible(False)
        self.promissory_note_button = QPushButton("Emitir pagaré")
        self.promissory_note_button.setObjectName("supplierLedgerEmitPromissoryNote")
        self.promissory_note_button.clicked.connect(self.emit_promissory_note)
        header.addWidget(self.promissory_note_button)
        header.addWidget(self.import_button)
        header.addWidget(self.reset_import_button)
        header.addWidget(self.export_excel_button)
        header.addWidget(self.export_pdf_button)
        root.addLayout(header)

        self.sync_feedback = FormFeedback("supplierLedgerSyncFeedback")
        root.addWidget(self.sync_feedback)

        self.legacy_notice_button = QPushButton("")
        self.legacy_notice_button.setObjectName("supplierLedgerLegacyNotice")
        self.legacy_notice_button.setMinimumHeight(34)
        self.legacy_notice_button.setStyleSheet(
            "font-weight:700;text-align:left;padding:6px 12px;"
            "background-color:#fffbeb;border:1px solid #f59e0b;"
            "color:#92400e;border-radius:4px;"
        )
        self.legacy_notice_button.setVisible(False)
        self.legacy_notice_button.clicked.connect(self.open_legacy_dialog)
        root.addWidget(self.legacy_notice_button)

        filters = FlowLayout(horizontal_spacing=10, vertical_spacing=14)
        self.supplier_combo = SearchableComboBox(placeholder="Buscar productor...")
        self.supplier_combo.setObjectName("supplierLedgerSupplierCombo")
        self.supplier_combo.setMinimumWidth(280)
        self.kind_combo = QComboBox()
        self.kind_combo.setObjectName("supplierLedgerKindCombo")
        for label, value in self.KIND_FILTERS:
            self.kind_combo.addItem(label, value)
        self.date_filter_check = QCheckBox("Filtrar por fecha")
        self.date_from = QDateEdit(calendarPopup=True)
        self.date_to = QDateEdit(calendarPopup=True)
        for widget in (self.date_from, self.date_to):
            widget.setDisplayFormat("dd/MM/yyyy")
            widget.setMinimumWidth(150)
            widget.setEnabled(False)
        self.date_from.setDate(QDate(QDate.currentDate().year(), 1, 1))
        self.date_to.setDate(QDate.currentDate())
        self.date_filter_check.toggled.connect(self._on_date_filter_toggled)
        self.only_balance_check = QCheckBox("Solo con saldo")
        self.only_balance_check.setChecked(True)
        consult = QPushButton("Consultar")
        consult.setObjectName("supplierLedgerConsult")
        consult.clicked.connect(self.refresh)
        clear = QPushButton("Limpiar filtros")
        clear.clicked.connect(self.clear_filters)

        def filter_field(label_text: str, widget) -> QWidget:
            field = QWidget()
            field_layout = QVBoxLayout(field)
            field_layout.setContentsMargins(0, 0, 0, 0)
            field_layout.setSpacing(2)
            field_layout.addWidget(QLabel(label_text))
            field_layout.addWidget(widget)
            return field

        for label_text, widget in (
            ("Productor", self.supplier_combo),
            ("Documento", self.kind_combo),
            ("Desde", self.date_from),
            ("Hasta", self.date_to),
        ):
            filters.addWidget(filter_field(label_text, widget))
        filters.addWidget(self.date_filter_check)
        filters.addWidget(self.only_balance_check)
        filters.addWidget(consult)
        filters.addWidget(clear)
        root.addLayout(filters)

        kpis = QHBoxLayout()
        self.payable_label = QLabel()
        self.receivable_label = QLabel()
        self.net_label = QLabel()
        self.suppliers_label = QLabel()
        for label in (self.payable_label, self.receivable_label, self.net_label, self.suppliers_label):
            # El estilo de la tarjeta esta en el stylesheet global
            # (``glass_v2``): asi el tema oscuro lo invierte.
            label.setProperty("uiRole", "kpi")
            kpis.addWidget(label)
        kpis.addStretch(1)
        root.addLayout(kpis)

        self.exclusion_label = QLabel()
        self.exclusion_label.setObjectName("supplierLedgerExclusions")
        self.exclusion_label.setWordWrap(True)
        self.exclusion_label.setProperty("uiRole", "notice")
        root.addWidget(self.exclusion_label)

        splitter = QSplitter(Qt.Vertical)
        self.position_table = _table(self.POSITION_HEADERS, "supplierLedgerPositionTable")
        # Orden inicial: neto a pagar, de mayor a menor. El operador puede
        # reordenar por cualquier columna y ese orden se respeta al refrescar.
        self.position_table.horizontalHeader().setSortIndicator(4, Qt.DescendingOrder)
        self.position_table.setSortingEnabled(True)
        self.position_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.position_table.horizontalHeader().setStretchLastSection(False)
        for column, width in ((1, 110), (2, 140), (3, 140), (4, 150), (5, 100), (6, 60)):
            self.position_table.setColumnWidth(column, width)
        self.position_table.itemSelectionChanged.connect(self._on_supplier_selected)
        splitter.addWidget(self.position_table)

        detail = QWidget()
        detail_layout = QVBoxLayout(detail)
        detail_layout.setContentsMargins(0, 0, 0, 0)
        detail_header = FlowLayout()
        detail_header.setSpacing(8)
        self.detail_title = QLabel()
        self.detail_title.setStyleSheet("font-size:15px;font-weight:700;")
        detail_header.addWidget(self.detail_title)
        self.register_button = QPushButton("Registrar pago")
        self.register_button.setObjectName("supplierLedgerRegisterPayment")
        self.register_button.setStyleSheet("font-weight:700;")
        self.register_button.clicked.connect(self.register_payment)
        self.cancel_tickets_button = QPushButton("Cancelación de tickets")
        self.cancel_tickets_button.setObjectName("supplierLedgerCancelTickets")
        self.cancel_tickets_button.setStyleSheet("font-weight:700;")
        self.cancel_tickets_button.clicked.connect(self.cancel_tickets)
        self.annul_button = QPushButton("Anular pago")
        self.annul_button.setObjectName("supplierLedgerAnnulPayment")
        self.annul_button.clicked.connect(self.annul_selected_payment)
        self.print_receipt_button = QPushButton("Imprimir recibo")
        self.print_receipt_button.setObjectName("supplierLedgerPrintPaymentReceipt")
        self.print_receipt_button.clicked.connect(self.print_selected_payment_receipt)
        self.annul_note_button = QPushButton("Anular pagaré")
        self.annul_note_button.setObjectName("supplierLedgerAnnulPromissoryNote")
        self.annul_note_button.clicked.connect(self.annul_selected_promissory_note)
        self.reprint_note_button = QPushButton("Reimprimir")
        self.reprint_note_button.setObjectName("supplierLedgerReprintPromissoryNote")
        self.reprint_note_button.clicked.connect(self.reprint_selected_promissory_note)
        self.compensate_button = QPushButton("Compensar")
        self.compensate_button.setObjectName("supplierLedgerCompensate")
        self.compensate_button.clicked.connect(self.compensate_promissory_note)
        self.annul_compensation_button = QPushButton("Anular compensación")
        self.annul_compensation_button.setObjectName("supplierLedgerAnnulCompensation")
        self.annul_compensation_button.clicked.connect(
            self.annul_selected_compensation
        )
        self.annul_discount_button = QPushButton("Anular retención")
        self.annul_discount_button.setObjectName("supplierLedgerAnnulDiscount")
        self.annul_discount_button.clicked.connect(self.annul_selected_discount)
        detail_header.addWidget(self.register_button)
        detail_header.addWidget(self.cancel_tickets_button)
        detail_header.addWidget(self.annul_button)
        detail_header.addWidget(self.annul_note_button)
        detail_header.addWidget(self.compensate_button)
        detail_header.addWidget(self.annul_compensation_button)
        detail_header.addWidget(self.annul_discount_button)
        detail_layout.addLayout(detail_header)

        self.detail_tabs = QTabWidget()
        self.document_table = _table(self.DOCUMENT_HEADERS, "supplierLedgerDocumentTable")
        self.document_table.horizontalHeader().setSortIndicator(2, Qt.AscendingOrder)
        self.document_table.setSortingEnabled(True)
        self.document_table.itemSelectionChanged.connect(self._sync_actions)
        self.payment_table = _table(self.PAYMENT_HEADERS, "supplierLedgerPaymentTable")
        self.payment_table.itemSelectionChanged.connect(self._sync_actions)
        self.compensation_table = _table(
            self.COMPENSATION_HEADERS, "supplierLedgerCompensationTable"
        )
        self.compensation_table.itemSelectionChanged.connect(self._sync_actions)
        self.discount_table = _table(
            self.DISCOUNT_HEADERS, "supplierLedgerDiscountTable"
        )
        self.discount_table.itemSelectionChanged.connect(self._sync_actions)
        documents_tab = QWidget()
        documents_layout = QVBoxLayout(documents_tab)
        documents_layout.setContentsMargins(0, 0, 0, 0)
        documents_actions = QHBoxLayout()
        documents_actions.addStretch(1)
        documents_actions.addWidget(self.reprint_note_button)
        documents_layout.addLayout(documents_actions)
        documents_layout.addWidget(self.document_table, 1)

        payments_tab = QWidget()
        payments_layout = QVBoxLayout(payments_tab)
        payments_layout.setContentsMargins(0, 0, 0, 0)
        payments_actions = QHBoxLayout()
        payments_actions.addWidget(QLabel("Cuenta:"))
        self.cash_account_filter = QComboBox()
        self.cash_account_filter.setObjectName("supplierLedgerCashAccountFilter")
        self.cash_account_filter.addItem("Todas", None)
        self.cash_account_filter.currentIndexChanged.connect(self._render_payments)
        payments_actions.addWidget(self.cash_account_filter)
        payments_actions.addStretch(1)
        payments_actions.addWidget(self.print_receipt_button)
        payments_layout.addLayout(payments_actions)
        payments_layout.addWidget(self.payment_table, 1)

        self.detail_tabs.addTab(documents_tab, "Documentos")
        self.detail_tabs.addTab(payments_tab, "Pagos")
        self.detail_tabs.addTab(self.compensation_table, "Compensaciones")
        self.detail_tabs.addTab(self.discount_table, "Retenciones")
        self.detail_tabs.currentChanged.connect(self._sync_actions)
        detail_layout.addWidget(self.detail_tabs, 1)
        splitter.addWidget(detail)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        root.addWidget(splitter, 1)

    # ------------------------------------------------------------ filtros
    def _on_date_filter_toggled(self, checked: bool) -> None:
        self.date_from.setEnabled(checked)
        self.date_to.setEnabled(checked)

    def _load_supplier_combo(self) -> None:
        previous = self.supplier_combo.currentData()
        self.supplier_combo.blockSignals(True)
        self.supplier_combo.clear()
        self.supplier_combo.addItem("Todos los productores", None)
        for supplier in self.service.suppliers_with_documents():
            self.supplier_combo.addItem(supplier.name, supplier.id)
        index = self.supplier_combo.findData(previous) if previous is not None else 0
        self.supplier_combo.setCurrentIndex(max(index, 0))
        self.supplier_combo.blockSignals(False)

    def current_filters(self) -> SupplierPositionFilters:
        use_dates = self.date_filter_check.isChecked()
        return SupplierPositionFilters(
            supplier_id=self.supplier_combo.currentData(),
            kind=self.kind_combo.currentData(),
            date_from=self.date_from.date().toPyDate() if use_dates else None,
            date_to=self.date_to.date().toPyDate() if use_dates else None,
            only_with_balance=self.only_balance_check.isChecked(),
        )

    def filters_label(self) -> str:
        filters = self.current_filters()
        parts = []
        if filters.supplier_id is not None:
            parts.append(f"Productor: {self.supplier_combo.currentText()}")
        if filters.kind:
            parts.append(self.kind_combo.currentText())
        if filters.date_from or filters.date_to:
            parts.append(f"Fechas {_date_text(filters.date_from)} a {_date_text(filters.date_to)}")
        if filters.only_with_balance:
            parts.append("Solo con saldo")
        return " · ".join(parts) or "Sin filtros"

    def clear_filters(self) -> None:
        self.supplier_combo.setCurrentIndex(0)
        self.kind_combo.setCurrentIndex(0)
        self.date_filter_check.setChecked(False)
        self.only_balance_check.setChecked(True)
        self.refresh()

    # ------------------------------------------------------------ datos
    def refresh(self) -> None:
        selected = self._selected_supplier_id()
        self._load_supplier_combo()
        self._load_account_filter()
        filters = self.current_filters()
        self._all_documents = self.service.documents(filters)
        self._result = self.service.position(filters, documents=self._all_documents)
        self._render_kpis()
        self._render_position()
        self._select_supplier(selected)
        self._sync_actions()
        self._update_legacy_notice()

    def _load_account_filter(self) -> None:
        """Recarga «Todas» + cuentas activas de tesoreria (#1042).

        Los pagos historicos, que no tienen ``cash_account``, quedan visibles
        bajo «Todas»: el backfill los completa cuando la cuenta existe.
        """
        previous = self.cash_account_filter.currentData()
        accounts = list(
            CashAccount.select()
            .where(CashAccount.active == True)  # noqa: E712 - peewee
            .order_by(CashAccount.name)
        )
        combo = self.cash_account_filter
        combo.blockSignals(True)
        combo.clear()
        combo.addItem("Todas", None)
        for account in accounts:
            combo.addItem(account.name, account.id)
        index = combo.findData(previous) if previous is not None else 0
        combo.setCurrentIndex(index if index >= 0 else 0)
        combo.blockSignals(False)

    def _render_kpis(self) -> None:
        result = self._result
        self.payable_label.setText(f"A pagar: $ {format_money(result.payable)}")
        self.receivable_label.setText(f"A cobrar: $ {format_money(result.receivable)}")
        self.net_label.setText(f"Neto a pagar: $ {format_money(result.net)}")
        self.suppliers_label.setText(f"Productores: {len(result.rows)}")
        if result.imported_documents == 0:
            self.exclusion_label.setText(
                "No hay documentos importados de productores. «Importar desde "
                "femagfab» trae solo el maestro de productores; los tickets y los "
                "pagarés no se importan."
            )
        elif result.excluded_count > 0:
            self.exclusion_label.setText(
                f"Excluido de la importación por falta de datos: {result.excluded_count} "
                f"documentos por $ {format_money(result.excluded_amount)}. "
                "No forman parte de estos totales."
            )
        elif result.legacy_documents > 0:
            self.exclusion_label.setText(
                f"Documentos importados de femagfab: {result.legacy_documents}. La "
                "sincronización ya no importa tickets ni pagarés; un administrador "
                "puede limpiarlos con «Limpiar importación»."
            )
        else:
            self.exclusion_label.setText(
                f"Documentos emitidos en FEMAG Desktop: {result.imported_documents}. "
                "No hay documentos importados de femagfab."
            )

    def _render_position(self) -> None:
        table = self.position_table
        table.setSortingEnabled(False)
        table.setRowCount(len(self._result.rows))
        today = date.today()
        for row_index, row in enumerate(self._result.rows):
            name = QTableWidgetItem(row.name)
            name.setData(Qt.UserRole, row.supplier_id)
            table.setItem(row_index, 0, name)
            table.setItem(row_index, 1, QTableWidgetItem(row.codes))
            table.setItem(row_index, 2, _money_item(row.payable))
            table.setItem(row_index, 3, _money_item(row.receivable))
            table.setItem(row_index, 4, _money_item(row.net, colored=True))
            table.setItem(row_index, 5, _date_item(row.oldest_date))
            days = row.age_days(today)
            days_item = _SortableItem("" if days is None else str(days), days)
            days_item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            table.setItem(row_index, 6, days_item)
        table.setSortingEnabled(True)

    def _selected_supplier_id(self) -> int | None:
        rows = self.position_table.selectionModel().selectedRows() if self.position_table.selectionModel() else []
        if not rows:
            return None
        item = self.position_table.item(rows[0].row(), 0)
        return item.data(Qt.UserRole) if item else None

    def _select_supplier(self, supplier_id: int | None) -> None:
        if supplier_id is None and self.current_filters().supplier_id is not None:
            supplier_id = self.current_filters().supplier_id
        target = 0 if self.position_table.rowCount() else -1
        for row in range(self.position_table.rowCount()):
            item = self.position_table.item(row, 0)
            if item is not None and item.data(Qt.UserRole) == supplier_id:
                target = row
                break
        # La seleccion se fija sin senales y el detalle se dibuja a mano: si la
        # fila ya estaba elegida, Qt no avisa y el detalle quedaria viejo.
        self.position_table.blockSignals(True)
        self.position_table.clearSelection()
        if target >= 0:
            self.position_table.selectRow(target)
        self.position_table.blockSignals(False)
        self._render_detail(self._selected_supplier_id())

    def _supplier_name(self, supplier_id: int | None) -> str:
        for row in self._result.rows:
            if row.supplier_id == supplier_id:
                return row.name
        return ""

    def _on_supplier_selected(self) -> None:
        self._render_detail(self._selected_supplier_id())

    def _render_detail(self, supplier_id: int | None) -> None:
        if supplier_id is None:
            self.detail_title.setText("Seleccione un productor para ver sus documentos y pagos.")
            self._documents = []
            self._payments = []
            self._compensations = []
            self._discounts = []
        else:
            self.detail_title.setText(self._supplier_name(supplier_id))
            self._documents = [row for row in self._all_documents if row.supplier_id == supplier_id]
            self._payments = self.service.payments(supplier_id)
            self._compensations = self.service.compensations(supplier_id)
            self._discounts = self.service.discounts(supplier_id)
        self._render_documents()
        self._render_payments()
        self._render_compensations()
        self._render_discounts()
        self._sync_actions()

    def _render_documents(self) -> None:
        table = self.document_table
        table.setSortingEnabled(False)
        table.setRowCount(len(self._documents))
        for row_index, document in enumerate(self._documents):
            kind = QTableWidgetItem(document.kind_label)
            kind.setData(Qt.UserRole, document.document_id)
            table.setItem(row_index, 0, kind)
            table.setItem(row_index, 1, QTableWidgetItem(document.code))
            table.setItem(row_index, 2, _date_item(document.issued_at, inferred=document.date_inferred))
            table.setItem(row_index, 3, _money_item(document.amount))
            table.setItem(row_index, 4, _money_item(document.imported_balance))
            table.setItem(row_index, 5, _money_item(document.paid))
            table.setItem(row_index, 6, _money_item(document.signed_pending, colored=True))
        table.resizeColumnsToContents()
        table.setSortingEnabled(True)

    def _render_compensations(self) -> None:
        table = self.compensation_table
        table.setSortingEnabled(False)
        table.setRowCount(len(self._compensations))
        for row_index, compensacion in enumerate(self._compensations):
            fecha = QTableWidgetItem(_date_text(compensacion.compensation_date))
            fecha.setData(Qt.UserRole, compensacion.id)
            table.setItem(row_index, 0, fecha)
            table.setItem(row_index, 1, QTableWidgetItem(compensacion.promissory_note.source_code))
            table.setItem(row_index, 2, QTableWidgetItem(compensacion.ticket.source_code))
            table.setItem(row_index, 3, _money_item(Decimal(str(compensacion.amount))))
            estado = QTableWidgetItem("Activa" if compensacion.is_active else "Anulada")
            if not compensacion.is_active:
                estado.setForeground(QColor("#94a3b8"))
                estado.setToolTip(compensacion.annulment_reason or "")
            table.setItem(row_index, 4, estado)
            table.setItem(row_index, 5, QTableWidgetItem(compensacion.observations or ""))
            table.setItem(row_index, 6, QTableWidgetItem(compensacion.created_by))
        table.resizeColumnsToContents()
        table.setSortingEnabled(True)
        self.detail_tabs.setTabText(2, f"Compensaciones ({len(self._compensations)})")

    def _render_discounts(self) -> None:
        table = self.discount_table
        table.setSortingEnabled(False)
        table.setRowCount(len(self._discounts))
        for row_index, retencion in enumerate(self._discounts):
            fecha = QTableWidgetItem(_date_text(retencion.discount_date))
            fecha.setData(Qt.UserRole, retencion.id)
            table.setItem(row_index, 0, fecha)
            table.setItem(row_index, 1, QTableWidgetItem(retencion.ticket.source_code))
            table.setItem(row_index, 2, _money_item(Decimal(str(retencion.amount))))
            table.setItem(row_index, 3, QTableWidgetItem(retencion.reason or ""))
            estado = QTableWidgetItem("Activa" if retencion.is_active else "Anulada")
            if not retencion.is_active:
                estado.setForeground(QColor("#94a3b8"))
                estado.setToolTip(retencion.annulment_reason or "")
            table.setItem(row_index, 4, estado)
            table.setItem(
                row_index, 5, QTableWidgetItem(retencion.payment.number if retencion.payment_id else "")
            )
            table.setItem(row_index, 6, QTableWidgetItem(retencion.created_by))
        table.resizeColumnsToContents()
        table.setSortingEnabled(True)
        self.detail_tabs.setTabText(3, f"Retenciones ({len(self._discounts)})")

    def _render_payments(self) -> None:
        table = self.payment_table
        selected_account = self.cash_account_filter.currentData()
        payments = [
            payment
            for payment in self._payments
            if selected_account is None
            or payment.cash_account_id == selected_account
        ]
        table.setRowCount(len(payments))
        for row_index, payment in enumerate(payments):
            number = QTableWidgetItem(payment.number)
            number.setData(Qt.UserRole, payment.id)
            table.setItem(row_index, 0, number)
            table.setItem(row_index, 1, QTableWidgetItem(_date_text(payment.payment_date)))
            table.setItem(row_index, 2, QTableWidgetItem(METHOD_LABELS.get(payment.method, payment.method)))
            # La cuenta de tesoreria manda (#1042). Los pagos historicos, que
            # solo tienen la caja del legacy, siguen mostrando su etiqueta.
            if payment.cash_account_id:
                caja = payment.cash_account.name
            else:
                caja = SupplierPayment.CASH_BOX_LABELS.get(payment.cash_box, "")
            table.setItem(row_index, 3, QTableWidgetItem(caja))
            table.setItem(row_index, 4, QTableWidgetItem(payment.reference or ""))
            table.setItem(row_index, 5, _money_item(Decimal(str(payment.amount))))
            status = QTableWidgetItem("Activo" if payment.is_active else "Anulado")
            if not payment.is_active:
                status.setForeground(QColor("#94a3b8"))
                status.setToolTip(payment.annulment_reason or "")
            table.setItem(row_index, 6, status)
            table.setItem(row_index, 7, QTableWidgetItem(payment.created_by))
        table.resizeColumnsToContents()
        self.detail_tabs.setTabText(1, f"Pagos ({len(self._payments)})")

    # ------------------------------------------------------------ acciones
    def _selected_payment(self) -> SupplierPayment | None:
        rows = self.payment_table.selectionModel().selectedRows()
        if not rows:
            return None
        item = self.payment_table.item(rows[0].row(), 0)
        payment_id = item.data(Qt.UserRole) if item else None
        return next((payment for payment in self._payments if payment.id == payment_id), None)

    def _select_payment(self, payment_id: int) -> None:
        """Deja seleccionado el pago recien registrado, listo para imprimir."""
        for row in range(self.payment_table.rowCount()):
            item = self.payment_table.item(row, 0)
            if item is not None and item.data(Qt.UserRole) == payment_id:
                self.payment_table.selectRow(row)
                return

    def _pending_tickets(self) -> list[SupplierDocumentRow]:
        return [
            row
            for row in self._documents
            if row.kind == SupplierDocument.KIND_TICKET and row.pending > 0
        ]

    def _pending_notes(self) -> list[SupplierDocumentRow]:
        """Los pagarés con saldo pendiente del productor seleccionado."""
        return [
            row
            for row in self._documents
            if row.kind == SupplierDocument.KIND_PROMISSORY_NOTE and row.pending > 0
        ]

    def _selected_compensation(self) -> SupplierCompensation | None:
        rows = self.compensation_table.selectionModel().selectedRows()
        if not rows:
            return None
        item = self.compensation_table.item(rows[0].row(), 0)
        compensation_id = item.data(Qt.UserRole) if item else None
        if compensation_id is None:
            return None
        return next(
            (
                compensacion
                for compensacion in self._compensations
                if compensacion.id == compensation_id
            ),
            None,
        )

    def _selected_discount(self) -> SupplierDiscount | None:
        rows = self.discount_table.selectionModel().selectedRows()
        if not rows:
            return None
        item = self.discount_table.item(rows[0].row(), 0)
        discount_id = item.data(Qt.UserRole) if item else None
        if discount_id is None:
            return None
        return next(
            (
                retencion
                for retencion in self._discounts
                if retencion.id == discount_id
            ),
            None,
        )

    def _sync_actions(self, *_args) -> None:
        can_register = can_register_payments(self.user)
        has_tickets = bool(self._pending_tickets())
        self.register_button.setEnabled(can_register and has_tickets)
        if not can_register:
            self.register_button.setToolTip("No tiene permiso para registrar pagos a productores.")
        elif not has_tickets:
            self.register_button.setToolTip("El productor no tiene tickets con saldo pendiente.")
        else:
            self.register_button.setToolTip("Registrar un pago imputado a los tickets pendientes.")

        self.cancel_tickets_button.setEnabled(can_register and has_tickets)
        if not can_register:
            self.cancel_tickets_button.setToolTip(
                "No tiene permiso para registrar pagos a productores."
            )
        elif not has_tickets:
            self.cancel_tickets_button.setToolTip(
                "El productor no tiene tickets con saldo pendiente."
            )
        else:
            self.cancel_tickets_button.setToolTip(
                "Cancela tickets aplicando pagarés, retencion y cuentas de "
                "tesorería."
            )

        can_annul = can_annul_payments(self.user)
        payment = self._selected_payment()
        self.annul_button.setEnabled(can_annul and payment is not None and payment.is_active)
        if not can_annul:
            self.annul_button.setToolTip("No tiene permiso para anular pagos a productores.")
        else:
            self.annul_button.setToolTip("Seleccione un pago activo en la pestaña Pagos.")

        can_print = can_print_payment_receipts(self.user)
        self.print_receipt_button.setEnabled(can_print and payment is not None)
        if not can_print:
            self.print_receipt_button.setToolTip(
                "No tiene permiso para imprimir recibos de pago."
            )
        elif payment is None:
            self.print_receipt_button.setToolTip(
                "Seleccione un pago en la pestaña Pagos."
            )
        else:
            self.print_receipt_button.setToolTip(
                f"Genera el recibo del pago {payment.number} para el productor."
            )

        can_import = can_import_from_femagfab(self.user)
        self.import_button.setEnabled(can_import)
        self.import_button.setToolTip(
            "Trae el maestro de productores desde femagfab y abre el libro. No importa "
            "tickets ni pagarés. Se puede repetir: lo ya existente no se duplica."
            if can_import
            else "Solo un usuario con permiso de importación puede traer datos de femagfab."
        )

        can_reset = can_reset_supplier_import(self.user)
        hay_importados = bool(
            self._result.legacy_documents > 0 or self._result.excluded_count > 0
        )
        self.reset_import_button.setVisible(can_reset and hay_importados)
        self.reset_import_button.setEnabled(can_reset and hay_importados)
        self.reset_import_button.setToolTip(
            "Borra los documentos importados de femagfab, sus exclusiones y los "
            "movimientos del libro de la importación. Conserva el maestro de "
            "productores. Solo un administrador puede hacerlo."
            if can_reset
            else "Solo un administrador puede limpiar la importación de productores."
        )

        can_issue = can_issue_promissory_notes(self.user)
        self.promissory_note_button.setEnabled(can_issue)
        self.promissory_note_button.setToolTip(
            "Emite un pagaré (anticipo) y abre el PDF para que lo firme el productor."
            if can_issue
            else "No tiene permiso para emitir pagarés a productores."
        )

        # Anular un pagaré emitido es lo mismo que anular un pago: mismo
        # permiso. Solo se habilita con un pagaré nativo seleccionado.
        note = self._selected_native_promissory_note()
        self.annul_note_button.setEnabled(can_annul and note is not None)
        if not can_annul:
            self.annul_note_button.setToolTip(
                "No tiene permiso para anular pagos a productores."
            )
        elif note is None:
            self.annul_note_button.setToolTip(
                "Seleccione un pagaré emitido en FEMAG Desktop en la pestaña Documentos."
            )
        else:
            self.annul_note_button.setToolTip(
                f"Anula el pagaré {note.source_code} por $ {format_money(note.amount)}."
            )

        can_reprint = can_reprint_promissory_notes(self.user)
        reprint_note = self._selected_native_promissory_note()
        self.reprint_note_button.setEnabled(
            can_reprint and reprint_note is not None
        )
        if not can_reprint:
            self.reprint_note_button.setToolTip(
                "No tiene permiso para reimprimir pagarés."
            )
        elif reprint_note is None:
            self.reprint_note_button.setToolTip(
                "Seleccione un pagaré emitido en FEMAG Desktop en la pestaña Documentos."
            )
        else:
            self.reprint_note_button.setToolTip(
                f"Reimprime el pagaré {reprint_note.source_code} en la mitad "
                "superior de una hoja A4; se corta por la línea."
            )

        # Compensar un pagaré contra un ticket: hace falta uno de cada uno con
        # saldo en el productor seleccionado.
        can_compensar = can_compensate(self.user)
        hay_pendientes = bool(self._pending_notes()) and bool(self._pending_tickets())
        self.compensate_button.setEnabled(can_compensar and hay_pendientes)
        if not can_compensar:
            self.compensate_button.setToolTip(
                "No tiene permiso para registrar pagos a productores."
            )
        elif not hay_pendientes:
            self.compensate_button.setToolTip(
                "El productor no tiene un pagaré y un ticket con saldo a compensar."
            )
        else:
            self.compensate_button.setToolTip(
                "Compensa un pagaré del productor contra uno de sus tickets."
            )

        compensacion = self._selected_compensation()
        self.annul_compensation_button.setEnabled(
            can_annul and compensacion is not None and compensacion.is_active
        )
        if not can_annul:
            self.annul_compensation_button.setToolTip(
                "No tiene permiso para anular pagos a productores."
            )
        elif compensacion is None:
            self.annul_compensation_button.setToolTip(
                "Seleccione una compensacion activa en la pestaña Compensaciones."
            )
        else:
            self.annul_compensation_button.setToolTip(
                "Anula la compensacion y devuelve el pendiente a los dos documentos."
            )

        retencion = self._selected_discount()
        self.annul_discount_button.setEnabled(
            can_annul and retencion is not None and retencion.is_active
        )
        if not can_annul:
            self.annul_discount_button.setToolTip(
                "No tiene permiso para anular pagos a productores."
            )
        elif retencion is None:
            self.annul_discount_button.setToolTip(
                "Seleccione una retencion activa en la pestana Retenciones."
            )
        else:
            self.annul_discount_button.setToolTip(
                "Anula la retencion y devuelve el pendiente del ticket."
            )

        has_rows = bool(self._result.rows)
        self.export_excel_button.setEnabled(has_rows)
        self.export_pdf_button.setEnabled(has_rows)

    def _ledger(self) -> SupplierLedgerService:
        return SupplierLedgerService(self.current_username)

    def _make_payment_dialog(
        self,
        supplier_name: str,
        tickets,
        accounts: list[CashAccount] | None = None,
        balances: dict[int, Decimal] | None = None,
    ) -> SupplierPaymentDialog:
        return SupplierPaymentDialog(
            supplier_name,
            tickets,
            parent=self,
            accounts=accounts,
            balances=balances,
        )

    def register_payment(self) -> SupplierPayment | None:
        supplier_id = self._selected_supplier_id()
        tickets = self._pending_tickets()
        if supplier_id is None or not tickets:
            return None
        supplier = SupplierDocument.get_by_id(tickets[0].document_id).supplier
        # Las cuentas y sus saldos alimentan el combo "Cuenta" del dialogo; el
        # pago asienta el egreso en la cuenta elegida (#1042).
        accounts = list(
            CashAccount.select()
            .where(CashAccount.active == True)  # noqa: E712 - expresion de peewee
            .order_by(CashAccount.name)
        )
        balances = TreasuryService(self.current_username).balances()
        dialog = self._make_payment_dialog(
            supplier.name, tickets, accounts=accounts, balances=balances
        )
        while dialog.exec_() == QDialog.Accepted:
            allocations = dialog.allocations()
            discounts = dialog.discounts()
            try:
                payment = self._ledger().register_payment(
                    supplier=supplier,
                    amount=dialog.total(),
                    method=dialog.method(),
                    allocations=[
                        AllocationRequest(
                            document=SupplierDocument.get_by_id(row.document_id),
                            amount=amount,
                        )
                        for row, amount in allocations
                    ],
                    payment_date=dialog.payment_date(),
                    reference=dialog.reference(),
                    observations=dialog.observations(),
                    idempotency_key=dialog.idempotency_key,
                    cash_account=dialog.cash_account(),
                    discounts=[
                        DiscountRequest(
                            document=SupplierDocument.get_by_id(row.document_id),
                            amount=amount,
                            reason=reason,
                        )
                        for row, amount, reason in discounts
                    ],
                )
            except (SupplierLedgerError, PermissionError) as exc:
                QMessageBox.warning(self, "No se pudo registrar el pago", str(exc))
                continue
            mensaje = (
                f"Se registró el pago {payment.number} por "
                f"$ {format_money(payment.amount)}."
            )
            if discounts:
                mensaje += (
                    f"\n\nRetenciones: $ {format_money(dialog.total_discounts())} "
                    "que no salen de la caja."
                )
            QMessageBox.information(self, "Pago registrado", mensaje)
            self.refresh()
            self.detail_tabs.setCurrentIndex(1)
            self._select_payment(payment.id)
            return payment
        return None

    def _make_cancellation_dialog(
        self,
        supplier_name: str,
        notes,
        tickets,
        accounts: list[CashAccount] | None = None,
        balances: dict[int, Decimal] | None = None,
    ):
        return SupplierCancellationDialog(
            supplier_name,
            notes,
            tickets,
            parent=self,
            accounts=accounts,
            balances=balances,
            current_user=self.current_username,
        )

    def cancel_tickets(self):
        """Abre la cancelacion de tickets y la ejecuta con el servicio."""
        supplier_id = self._selected_supplier_id()
        tickets = self._pending_tickets()
        if supplier_id is None or not tickets:
            return None
        supplier = SupplierDocument.get_by_id(tickets[0].document_id).supplier
        # Las cuentas activas y sus saldos alimentan la grilla del dialogo; el
        # egreso de cada pago se asienta en la cuenta elegida (#1042).
        accounts = list(
            CashAccount.select()
            .where(CashAccount.active == True)  # noqa: E712 - expresion de peewee
            .order_by(CashAccount.name)
        )
        balances = TreasuryService(self.current_username).balances()
        dialog = self._make_cancellation_dialog(
            supplier.name,
            self._pending_notes(),
            tickets,
            accounts=accounts,
            balances=balances,
        )
        if dialog.exec_() != QDialog.Accepted:
            return None
        try:
            datos = dialog.values()
        except ValueError as exc:
            QMessageBox.warning(self, "Cancelación de tickets", str(exc))
            return None
        try:
            resultado = SupplierCancellationService(self.current_username).cancel(
                supplier=supplier,
                notes=datos["notes"],
                tickets=datos["tickets"],
                discount=datos["discount"],
                cajas=datos["cajas"],
                cancellation_date=datos["cancellation_date"],
            )
        except (SupplierCancellationError, SupplierLedgerError, PermissionError) as exc:
            QMessageBox.warning(
                self, "No se pudo cancelar los tickets", str(exc)
            )
            return None
        self.refresh()
        self.detail_tabs.setCurrentIndex(1)
        pagos = ", ".join(payment.number for payment in resultado.payments) or "sin cuenta"
        cuentas = ", ".join(
            f"{item.account.name} $ {format_money(item.amount)}"
            for item in resultado.cajas
        ) or "sin cuentas"
        mensaje = (
            f"Se cancelaron {len(resultado.tickets)} tickets.\n\n"
            f"Pagarés aplicados: $ {format_money(sum((amount for _note, amount in resultado.note_applications), Decimal('0.00')))}\n"
            f"Descuento: $ {format_money(resultado.discount)} (no sale de la caja)\n"
            f"Cuentas: {cuentas}\n"
            f"Pagos: {pagos}"
        )
        QMessageBox.information(self, "Tickets cancelados", mensaje)
        return resultado

    def _ask_annulment_reason(self, payment: SupplierPayment) -> str | None:
        reason, accepted = QInputDialog.getText(
            self,
            "Anular pago",
            f"Motivo de la anulación del pago {payment.number} por $ {format_money(payment.amount)}:",
        )
        return reason if accepted else None

    def annul_selected_payment(self) -> SupplierPayment | None:
        payment = self._selected_payment()
        if payment is None or not payment.is_active:
            return None
        reason = self._ask_annulment_reason(payment)
        if reason is None:
            return None
        try:
            annulled = self._ledger().annul_payment(
                payment, authorized_by=self.user, reason=reason
            )
        except (SupplierLedgerError, PermissionError) as exc:
            QMessageBox.warning(self, "No se pudo anular el pago", str(exc))
            return None
        self.refresh()
        self.detail_tabs.setCurrentIndex(1)
        return annulled

    def print_selected_payment_receipt(self) -> Path | None:
        """Genera el recibo del pago seleccionado y lo abre para imprimir."""
        payment = self._selected_payment()
        if payment is None:
            return None
        if not can_print_payment_receipts(self.user):
            QMessageBox.warning(
                self,
                "Imprimir recibo",
                "No tiene permiso para imprimir recibos de pago a productores.",
            )
            return None
        try:
            path = SupplierPaymentReceiptPrintService(
                current_user=self.current_username
            ).export_pdf(payment, PAYMENT_RECEIPTS_DIR)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(
                self,
                "No se pudo imprimir el recibo",
                f"No se pudo generar el PDF:\n{exc}",
            )
            return None
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.resolve()))):
            QMessageBox.information(
                self,
                "Imprimir recibo",
                f"El PDF se generó correctamente en:\n{path}",
            )
        return path

    # ------------------------------------------------------------ importar
    def _make_sync_service(self) -> FemagFabSupplierSyncService:
        return FemagFabSupplierSyncService()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self.auto_sync_enabled:
            self._maybe_start_auto_sync()

    def _maybe_start_auto_sync(self) -> None:
        """Sincroniza al abrir solo con permiso, femagfab configurado y sin otro sync."""
        if self._auto_sync_worker is not None:
            return
        if self._last_auto_sync_success_at is not None:
            elapsed = _monotonic_now() - self._last_auto_sync_success_at
            if elapsed < AUTO_SYNC_MIN_INTERVAL_S:
                return
        if not can_import_from_femagfab(self.user):
            return
        try:
            service = self._make_sync_service()
        except Exception as exc:  # noqa: BLE001 - la pantalla abre igual
            self.sync_feedback.show_warning(
                f"No se pudo preparar la sincronización con femagfab: {exc}"
            )
            return
        source = getattr(service, "source", None)
        if source is not None and getattr(source, "configured", True) is False:
            return
        self._start_auto_sync(service)

    def _start_auto_sync(self, service) -> None:
        self._auto_sync_sequence += 1
        token = self._auto_sync_sequence
        self._auto_sync_token = token
        self._auto_sync_timed_out = False
        worker = _SupplierSyncWorker(service, self.user)
        self._auto_sync_worker = worker
        _ACTIVE_SYNC_WORKERS.append(worker)
        self.sync_status_label.setText("Sincronizando con femagfab…")
        self.sync_status_label.show()
        worker.signals.succeeded.connect(
            lambda result, w=worker, t=token: self._on_auto_sync_succeeded(t, result, w)
        )
        worker.signals.failed.connect(
            lambda message, w=worker, t=token: self._on_auto_sync_failed(t, message, w)
        )
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.setInterval(AUTO_SYNC_TIMEOUT_MS)
        timer.timeout.connect(lambda t=token: self._on_auto_sync_timeout(t))
        self._auto_sync_timer = timer
        timer.start()
        QThreadPool.globalInstance().start(worker)

    def _release_sync_worker(self, worker: _SupplierSyncWorker) -> None:
        if worker in _ACTIVE_SYNC_WORKERS:
            _ACTIVE_SYNC_WORKERS.remove(worker)
        if self._auto_sync_worker is worker:
            self._auto_sync_worker = None

    def _finish_auto_sync_ui(self) -> None:
        if self._auto_sync_timer is not None:
            self._auto_sync_timer.stop()
            self._auto_sync_timer = None
        self.sync_status_label.hide()

    def _on_auto_sync_succeeded(self, token, result, worker) -> None:
        self._release_sync_worker(worker)
        if _widget_is_deleted(self):
            return
        if token != self._auto_sync_token:
            return
        self._auto_sync_token = None
        self._finish_auto_sync_ui()
        if self._auto_sync_timed_out:
            self._auto_sync_timed_out = False
            self.sync_feedback.clear_message()
        self._last_auto_sync_success_at = _monotonic_now()
        self._apply_sync_result(result)

    def _on_auto_sync_failed(self, token, message, worker) -> None:
        self._release_sync_worker(worker)
        if _widget_is_deleted(self):
            return
        if token != self._auto_sync_token:
            return
        self._auto_sync_token = None
        self._auto_sync_timed_out = False
        self._finish_auto_sync_ui()
        self.sync_feedback.show_warning(
            f"No se pudo sincronizar con femagfab: {message}. La pantalla quedó "
            "abierta; puede reintentar con «Importar desde femagfab»."
        )

    def _on_auto_sync_timeout(self, token) -> None:
        if _widget_is_deleted(self):
            return
        if token != self._auto_sync_token:
            return
        # El worker sigue vivo y el token sigue vigente: el resultado que
        # llegue tarde se aplica igual (#1070).
        self._auto_sync_timed_out = True
        self._finish_auto_sync_ui()
        self.sync_feedback.show_warning(AUTO_SYNC_TIMEOUT_MESSAGE)

    def _apply_sync_result(self, result) -> None:
        self._last_sync_result = result
        self._legacy_changes = list(getattr(result, "legacy_changes", []) or [])
        self.refresh()

    def _update_legacy_notice(self) -> None:
        if not can_import_from_femagfab(self.user):
            self.legacy_notice_button.setVisible(False)
            return
        adjustments = [
            change for change in self._legacy_changes if change.is_adjusted
        ]
        conflicts = [change for change in self._legacy_changes if change.is_conflict]
        if not adjustments and not conflicts:
            self.legacy_notice_button.setVisible(False)
            return
        parts: list[str] = []
        if adjustments:
            parts.append(
                f"se ajustaron {len(adjustments)} saldo(s) por cambios en el legacy"
            )
        if conflicts:
            parts.append(
                f"{len(conflicts)} documento(s) con conflicto para revisar"
            )
        self.legacy_notice_button.setText("Reimportación: " + "; ".join(parts))
        self.legacy_notice_button.setToolTip(
            "Abre la lista de documentos con cambios de saldo detectados en el "
            "legacy: ajustes aplicados y conflictos para revisar."
        )
        self.legacy_notice_button.setVisible(True)

    def _make_legacy_dialog(
        self, changes: list[LegacyDocumentChange]
    ) -> SupplierLegacyChangesDialog:
        return SupplierLegacyChangesDialog(changes, parent=self)

    def open_legacy_dialog(self):
        if not can_import_from_femagfab(self.user):
            QMessageBox.warning(
                self,
                "Cambios en el legacy",
                "No tiene permiso para ver los cambios del legacy.",
            )
            return None
        dialog = self._make_legacy_dialog(list(self._legacy_changes))
        dialog.exec_()
        return dialog

    def _confirm_import(self) -> bool:
        answer = QMessageBox.question(
            self,
            "Importar desde femagfab",
            "Se va a traer de femagfab el maestro de productores y se abrirá el "
            "libro con su saldo inicial.\n\n"
            "Los tickets y los pagarés de femagfab no se importan: los pagarés se "
            "cargan manualmente en FEMAG Desktop.\n\n"
            "femagfab solo se lee. Lo que ya existe no se duplica.\n\n"
            "¿Continuar?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        return answer == QMessageBox.Yes

    def _confirm_reset_import(self, report) -> bool:
        answer = QMessageBox.question(
            self,
            "Limpiar importación de productores",
            "Se van a borrar de la cuenta corriente los documentos importados de "
            f"femagfab: {report.tickets} tickets y {report.notes} pagarés "
            f"(a pagar $ {format_money(report.payable)}; a cobrar "
            f"$ {format_money(report.receivable)}), {report.exclusions} exclusiones "
            f"por $ {format_money(report.exclusions_amount)} y {report.movements} "
            "movimientos del libro.\n\n"
            "Se conserva el maestro de productores y los documentos emitidos en "
            "FEMAG Desktop no se tocan.\n\n"
            "Esta acción no se puede deshacer.\n\n"
            "¿Continuar?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        return answer == QMessageBox.Yes

    def reset_import_data(self):
        """Borra lo importado de femagfab y deja la cuenta corriente en cero."""
        if not can_reset_supplier_import(self.user):
            QMessageBox.warning(
                self,
                "Limpiar importación",
                "Solo un administrador puede limpiar la importación de productores.",
            )
            return None
        if self._auto_sync_worker is not None:
            self.sync_feedback.show_warning(AUTO_SYNC_IN_PROGRESS_MESSAGE)
            return None
        service = SupplierImportResetService()
        report = service.preview()
        if report.blockers:
            QMessageBox.warning(
                self,
                "No se puede limpiar la importación",
                "No se borró nada. Primero hay que resolver:\n\n- "
                + "\n- ".join(report.blockers),
            )
            return None
        if not report.has_data:
            QMessageBox.information(
                self,
                "Limpiar importación",
                "No hay documentos importados de femagfab para limpiar.",
            )
            return None
        if not self._confirm_reset_import(report):
            return None
        try:
            result = service.reset(user=self.user)
        except (SupplierImportResetBlocked, PermissionError) as exc:
            QMessageBox.warning(self, "No se pudo limpiar la importación", str(exc))
            return None
        self.refresh()
        QMessageBox.information(
            self,
            "Importación limpiada",
            f"Se borraron {result.documents} documentos importados "
            f"({result.tickets} tickets y {result.notes} pagarés), "
            f"{result.exclusions} exclusiones y {result.movements} movimientos "
            "del libro. La cuenta corriente quedó en cero y se conserva el maestro "
            "de productores.",
        )
        return result

    def import_from_femagfab(self):
        if not can_import_from_femagfab(self.user):
            QMessageBox.warning(
                self, "Importar desde femagfab", "No tiene permiso para importar productores."
            )
            return None
        if self._auto_sync_worker is not None:
            self.sync_feedback.show_warning(AUTO_SYNC_IN_PROGRESS_MESSAGE)
            return None
        if not self._confirm_import():
            return None
        QApplication.setOverrideCursor(QCursor(Qt.WaitCursor))
        try:
            result = self._make_sync_service().run(user=self.user)
        except (SupplierSyncError, PermissionError) as exc:
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "No se pudo importar", str(exc))
            return None
        QApplication.restoreOverrideCursor()
        self._apply_sync_result(result)
        QMessageBox.information(
            self, "Importación terminada", "\n".join(result.summary_lines())
        )
        return result

    # ------------------------------------------------------------ pagarés
    def _selected_native_promissory_note(self) -> SupplierDocument | None:
        """El pagaré nativo activo seleccionado en la tabla de documentos.

        Solo se pueden anular o reimprimir los pagarés que emitió FEMAG
        Desktop: los que vienen del legacy se corrigen en el legacy.
        """
        rows = self.document_table.selectionModel().selectedRows()
        if not rows:
            return None
        item = self.document_table.item(rows[0].row(), 0)
        document_id = item.data(Qt.UserRole) if item else None
        if document_id is None:
            return None
        document = SupplierDocument.get_or_none(SupplierDocument.id == document_id)
        if document is None:
            return None
        if document.kind != SupplierDocument.KIND_PROMISSORY_NOTE:
            return None
        if not document.is_native or not document.is_active:
            return None
        return document

    def _ask_note_annulment_reason(self, document: SupplierDocument) -> str | None:
        reason, accepted = QInputDialog.getText(
            self,
            "Anular pagaré",
            f"Motivo de la anulación del pagaré {document.source_code} "
            f"por $ {format_money(document.amount)}:",
        )
        return reason if accepted else None

    def annul_selected_promissory_note(self) -> SupplierDocument | None:
        """Anula el pagaré emitido que está seleccionado."""
        document = self._selected_native_promissory_note()
        if document is None:
            return None
        if not can_annul_payments(self.user):
            QMessageBox.warning(
                self,
                "Anular pagaré",
                "No tiene permiso para anular pagos a productores.",
            )
            return None
        reason = self._ask_note_annulment_reason(document)
        if reason is None:
            return None
        try:
            anulado = self._make_promissory_note_service().annull(
                document, authorized_by=self.user, reason=reason
            )
        except (SupplierPromissoryNoteError, PermissionError) as exc:
            QMessageBox.warning(self, "No se pudo anular el pagaré", str(exc))
            return None
        self.refresh()
        return anulado

    def reprint_selected_promissory_note(self) -> Path | None:
        """Reimprime un pagaré nativo activo."""
        document = self._selected_native_promissory_note()
        if document is None:
            return None
        if not can_reprint_promissory_notes(self.user):
            QMessageBox.warning(
                self,
                "Reimprimir",
                "No tiene permiso para reimprimir pagarés.",
            )
            return None
        ruta = self._print_promissory_note(
            document, document.supplier, reprint=True, a4_one_up=True
        )
        return Path(ruta) if ruta else None

    def _ask_discount_annulment_reason(self, retencion) -> str | None:
        reason, accepted = QInputDialog.getText(
            self,
            "Anular retención",
            f"Motivo de la anulación de la retención de "
            f"$ {format_money(retencion.amount)} sobre el ticket "
            f"{retencion.ticket.source_code}:",
        )
        return reason if accepted else None

    def annul_selected_discount(self) -> SupplierDiscount | None:
        """Anula la retencion seleccionada: el pendiente del ticket vuelve."""
        retencion = self._selected_discount()
        if retencion is None or not retencion.is_active:
            return None
        if not can_annul_payments(self.user):
            QMessageBox.warning(
                self,
                "Anular retención",
                "No tiene permiso para anular pagos a productores.",
            )
            return None
        reason = self._ask_discount_annulment_reason(retencion)
        if reason is None:
            return None
        try:
            anulada = self._ledger().annul_discount(
                retencion, authorized_by=self.user, reason=reason
            )
        except (SupplierLedgerError, PermissionError) as exc:
            QMessageBox.warning(self, "No se pudo anular la retención", str(exc))
            return None
        self.refresh()
        self.detail_tabs.setCurrentIndex(3)
        return anulada

    # -------------------------------------------------------- compensacion
    def compensate_promissory_note(self) -> SupplierCompensation | None:
        """Compensa un pagaré del productor contra uno de sus tickets."""
        if not can_compensate(self.user):
            QMessageBox.warning(
                self,
                "Compensar",
                "No tiene permiso para registrar pagos a productores.",
            )
            return None
        notes = self._pending_notes()
        tickets = self._pending_tickets()
        if not notes or not tickets:
            QMessageBox.information(
                self,
                "Compensar",
                "El productor necesita un pagaré con saldo y un ticket con "
                "saldo para compensar.",
            )
            return None
        dialog = SupplierCompensationDialog(
            self.detail_title.text(), notes, tickets, parent=self
        )
        if dialog.exec_() != QDialog.Accepted:
            return None
        try:
            datos = dialog.values()
        except ValueError as exc:
            QMessageBox.warning(self, "Compensar", str(exc))
            return None
        pagaré, ticket = dialog.selected_documents()
        if pagaré is None or ticket is None:
            QMessageBox.warning(self, "Compensar", "Los documentos ya no existen.")
            return None
        try:
            compensacion = SupplierCompensationService(
                self.current_username
            ).compensate(
                supplier=ticket.supplier,
                promissory_note=pagaré,
                ticket=ticket,
                amount=datos["amount"],
                compensation_date=datos["compensation_date"],
                observations=datos["observations"],
            )
        except (SupplierCompensationError, PermissionError) as exc:
            QMessageBox.warning(self, "No se pudo compensar", str(exc))
            return None
        self.refresh()
        self.detail_tabs.setCurrentIndex(2)
        QMessageBox.information(
            self,
            "Compensación registrada",
            f"Se compensaron $ {format_money(compensacion.amount)} del pagaré "
            f"{pagaré.source_code} contra el ticket {ticket.source_code}.\n\n"
            "El neto del productor no cambia.",
        )
        return compensacion

    def _ask_compensation_annulment_reason(self, compensacion) -> str | None:
        reason, accepted = QInputDialog.getText(
            self,
            "Anular compensación",
            f"Motivo de la anulación de la compensación de "
            f"$ {format_money(compensacion.amount)}:",
        )
        return reason if accepted else None

    def annul_selected_compensation(self) -> SupplierCompensation | None:
        """Anula la compensacion seleccionada: el pendiente vuelve."""
        compensacion = self._selected_compensation()
        if compensacion is None or not compensacion.is_active:
            return None
        if not can_annul_payments(self.user):
            QMessageBox.warning(
                self,
                "Anular compensación",
                "No tiene permiso para anular pagos a productores.",
            )
            return None
        reason = self._ask_compensation_annulment_reason(compensacion)
        if reason is None:
            return None
        try:
            anulada = SupplierCompensationService(
                self.current_username
            ).annull(compensacion, authorized_by=self.user, reason=reason)
        except (SupplierCompensationError, PermissionError) as exc:
            QMessageBox.warning(self, "No se pudo anular la compensación", str(exc))
            return None
        self.refresh()
        self.detail_tabs.setCurrentIndex(2)
        return anulada

    def _make_promissory_note_service(self) -> SupplierPromissoryNoteService:
        return SupplierPromissoryNoteService(self.current_username)

    def _make_promissory_note_dialog(self, suggested_number: str):
        proveedores = list(
            Supplier.select().where(Supplier.active == True).order_by(Supplier.name)  # noqa: E712
        )
        return SupplierPromissoryNoteDialog(
            proveedores,
            suggested_number=suggested_number,
            selected_supplier_id=self._selected_supplier_id(),
            parent=self,
        )

    def emit_promissory_note(self):
        """Emite un pagaré, lo registra en el libro y abre el PDF para imprimir."""
        if not can_issue_promissory_notes(self.user):
            QMessageBox.warning(
                self,
                "Emitir pagaré",
                "No tiene permiso para emitir pagarés a productores.",
            )
            return None
        servicio = self._make_promissory_note_service()
        try:
            sugerido = servicio.next_number().number
        except SupplierPromissoryNoteError as exc:
            QMessageBox.warning(self, "Emitir pagaré", str(exc))
            return None

        dialog = self._make_promissory_note_dialog(sugerido)
        if dialog.exec_() != QDialog.Accepted:
            return None
        try:
            datos = dialog.values()
        except ValueError as exc:
            QMessageBox.warning(self, "Emitir pagaré", str(exc))
            return None

        supplier = Supplier.get_or_none(Supplier.id == datos["supplier_id"])
        if supplier is None:
            QMessageBox.warning(self, "Emitir pagaré", "El productor no existe.")
            return None

        try:
            pagare = servicio.issue(
                supplier=supplier,
                issued_at=datos["issued_at"],
                amount=datos["amount"],
                concept=datos["concept"],
                number=datos["number"],
            )
        except (SupplierPromissoryNoteError, PermissionError) as exc:
            QMessageBox.warning(self, "No se pudo emitir el pagaré", str(exc))
            return None

        pdf_path = self._print_promissory_note(pagare, supplier)
        self.refresh()
        if pdf_path:
            QMessageBox.information(
                self,
                "Pagaré emitido",
                f"Pagaré {pagare.source_code} por $ {format_money(pagare.amount)}.\n\n"
                f"PDF: {pdf_path}",
            )
        return pagare

    def _print_promissory_note(
        self, pagare, supplier, *, reprint=False, a4_one_up=False
    ) -> str | None:
        """Genera el PDF del pagaré y lo abre para que el operador lo imprima."""
        codigos = supplier.legacy_code_list
        codigo = codigos[0] if codigos else None
        nombre = supplier.name.strip().replace(" ", "_")
        sufijo = "_a4" if a4_one_up else ""
        destino = (
            PROMISSORY_NOTES_DIR
            / f"pagare_{pagare.source_code}_{nombre}{sufijo}.pdf"
        )
        try:
            if a4_one_up:
                ruta = export_promissory_note_pdf_a4_one_up(
                    pagare,
                    supplier,
                    str(destino),
                    legacy_code=codigo,
                    reprint=reprint,
                    annulled=not pagare.is_active,
                )
            else:
                ruta = export_promissory_note_pdf(
                    pagare,
                    supplier,
                    str(destino),
                    legacy_code=codigo,
                    reprint=reprint,
                    annulled=not pagare.is_active,
                )
        except OSError as exc:
            QMessageBox.warning(
                self, "No se pudo imprimir el pagaré", f"No se pudo generar el PDF:\n{exc}"
            )
            return None
        if reprint:
            AuditService().record(
                user=self.current_username,
                module=AUDIT_MODULE,
                action="reimprimir_pagare_proveedor",
                record_ref=f"SupplierDocument:{pagare.id}",
                new_value={
                    "number": pagare.source_code,
                    "supplier_id": supplier.id,
                    "status": pagare.status,
                    "file_path": str(ruta),
                    "mode": "a4" if a4_one_up else "a5",
                },
            )
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(ruta).resolve()))):
            titulo = (
                "Reimprimir"
                if a4_one_up
                else ("Reimprimir pagaré" if reprint else "Emitir pagaré")
            )
            QMessageBox.information(
                self,
                titulo,
                f"El PDF se generó correctamente en:\n{ruta}",
            )
        return ruta

    # ------------------------------------------------------------ exportar
    def _ask_destination(self, suffix: str, label: str) -> str | None:
        default = f"cuenta_corriente_productores_{date.today().isoformat()}.{suffix}"
        path, _ = QFileDialog.getSaveFileName(self, f"Exportar a {label}", default, f"{label} (*.{suffix})")
        if not path:
            return None
        if not path.lower().endswith(f".{suffix}"):
            path += f".{suffix}"
        return path

    def export_excel(self, path: str | None = None):
        path = path or self._ask_destination("xlsx", "Excel")
        if not path:
            return None
        return self._export(export_supplier_position_xlsx, path)

    def export_pdf(self, path: str | None = None):
        path = path or self._ask_destination("pdf", "PDF")
        if not path:
            return None
        return self._export(export_supplier_position_pdf, path)

    def _export(self, exporter, path: str):
        try:
            exported = exporter(
                self._result,
                self._all_documents,
                path,
                filters_label=self.filters_label(),
            )
        except OSError as exc:
            QMessageBox.warning(self, "No se pudo exportar", str(exc))
            return None
        QMessageBox.information(self, "Exportación lista", f"Archivo generado:\n{exported}")
        return exported
