from __future__ import annotations

from datetime import date

from PyQt5.QtCore import QDate, Qt
from PyQt5.QtWidgets import (
    QComboBox,
    QDateEdit,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.reports.managerial_dashboard import ManagerialDashboardService, ReportPeriod
from app.reports.managerial_dashboard_html import ManagerialDashboardHtmlReport
from app.ui.flow_layout import FlowLayout
from app.ui.managerial_repurchase_dialog import ManagerialRepurchaseDialog
from app.ui.managerial_summary_send import ManagerialSummarySendDialog


PERIOD_PRESETS = (
    ("Hoy", "hoy"),
    ("Este mes", "este mes"),
    ("Mes anterior", "mes anterior"),
    ("Este año", "este año"),
    ("Personalizado", "personalizado"),
)


def _money(value: float) -> str:
    return f"$ {value:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _number(value: float, decimals: int = 2) -> str:
    return f"{value:,.{decimals}f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _variation_text(current: float, variation: float | None, compared_range: str) -> str:
    if variation is None:
        return "Sin base comparable" if current else f"0,0% vs {compared_range}"
    prefix = "+" if variation > 0 else ""
    return f"{prefix}{_number(variation, 1)}% vs {compared_range}"


def _variation_short(current: float, variation: float | None) -> str:
    if variation is None:
        return "Nuevo" if current else "—"
    prefix = "+" if variation > 0 else ""
    return f"{prefix}{_number(variation, 1)}%"


class _KpiCard(QFrame):
    def __init__(self, title: str, object_name: str, parent=None):
        super().__init__(parent)
        self.setObjectName(object_name)
        self.setFrameShape(QFrame.StyledPanel)
        self.setMinimumHeight(108)
        layout = QVBoxLayout(self)
        title_label = QLabel(title)
        title_label.setObjectName("managerialKpiTitle")
        self.value_label = QLabel("-")
        self.value_label.setObjectName("managerialKpiValue")
        self.comparison_label = QLabel("")
        self.comparison_label.setObjectName("managerialKpiComparison")
        self.comparison_label.setWordWrap(True)
        layout.addWidget(title_label)
        layout.addWidget(self.value_label)
        layout.addWidget(self.comparison_label)

    def set_metric(self, value: str, comparison: str = "") -> None:
        self.value_label.setText(value)
        self.comparison_label.setText(comparison)


class ManagerialDashboardPage(QWidget):
    """Read-only executive dashboard backed by ManagerialDashboardService."""

    def __init__(self, *, service: ManagerialDashboardService | None = None, parent=None):
        super().__init__(parent)
        self.setObjectName("managerialDashboardPage")
        self.service = service or ManagerialDashboardService()
        self._loaded = False
        self._build_ui()
        self._apply_preset("este mes")

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self._loaded:
            self._loaded = True
            self.refresh()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        scroll = QScrollArea()
        scroll.setObjectName("managerialDashboardScrollArea")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        outer.addWidget(scroll)

        content = QWidget()
        content.setObjectName("managerialDashboardContent")
        root = QVBoxLayout(content)
        root.setContentsMargins(22, 18, 22, 18)
        root.setSpacing(14)

        header = FlowLayout()
        header.setSpacing(8)
        title_box = QVBoxLayout()
        title = QLabel("Dashboard gerencial")
        title.setObjectName("pageTitle")
        subtitle = QLabel("Indicadores ejecutivos de despachos, volumen y exposición de clientes")
        subtitle.setObjectName("pageSubtitle")
        title_box.addWidget(title)
        title_box.addWidget(subtitle)
        header.addLayout(title_box)

        self.period_combo = QComboBox()
        self.period_combo.setObjectName("managerialPeriodPreset")
        for label, key in PERIOD_PRESETS:
            self.period_combo.addItem(label, key)
        self.period_combo.currentIndexChanged.connect(self._period_changed)
        header.addWidget(QLabel("Período"))
        header.addWidget(self.period_combo)

        self.date_from = QDateEdit()
        self.date_from.setObjectName("managerialDateFrom")
        self.date_from.setCalendarPopup(True)
        self.date_from.setDisplayFormat("dd/MM/yyyy")
        self.date_to = QDateEdit()
        self.date_to.setObjectName("managerialDateTo")
        self.date_to.setCalendarPopup(True)
        self.date_to.setDisplayFormat("dd/MM/yyyy")
        header.addWidget(self.date_from)
        header.addWidget(QLabel("a"))
        header.addWidget(self.date_to)

        refresh = QPushButton("Actualizar")
        refresh.setObjectName("managerialRefreshButton")
        refresh.clicked.connect(self.refresh)
        header.addWidget(refresh)

        open_html = QPushButton("Abrir dashboard web")
        open_html.setObjectName("managerialOpenHtmlButton")
        open_html.clicked.connect(lambda: ManagerialDashboardHtmlReport().open())
        header.addWidget(open_html)

        send_summary = QPushButton("Enviar resumen gerencial")
        send_summary.setObjectName("managerialSendSummaryButton")
        send_summary.clicked.connect(self._open_send_summary)
        header.addWidget(send_summary)

        export_excel = QPushButton("Exportar Excel IA")
        export_excel.setObjectName("managerialExportExcelButton")
        export_excel.setToolTip("Exporta KPIs, tops, todos los clientes/artículos y detalle por cliente, carga y transportista")
        export_excel.clicked.connect(self._export_excel)
        header.addWidget(export_excel)

        repurchase = QPushButton("Comparar recompra")
        repurchase.setObjectName("managerialRepurchaseButton")
        repurchase.setToolTip("Compara cliente x artículo entre dos períodos equivalentes por kilos")
        repurchase.clicked.connect(self._open_repurchase)
        header.addWidget(repurchase)

        budget_usd = QPushButton("Comparación USD")
        budget_usd.setObjectName("managerialBudgetUsdButton")
        budget_usd.setToolTip(
            "Convierte los presupuestos a USD por tipo de dólar, con fecha efectiva y cobertura"
        )
        budget_usd.clicked.connect(self._open_budget_usd)
        header.addWidget(budget_usd)
        root.addLayout(header)

        self.policy_label = QLabel()
        self.policy_label.setObjectName("managerialPolicyLabel")
        self.policy_label.setWordWrap(True)
        root.addWidget(self.policy_label)

        kpis = QGridLayout()
        kpis.setHorizontalSpacing(12)
        kpis.setVerticalSpacing(12)
        self.valued_card = _KpiCard("Despachos valorizados", "managerialKpiValued")
        self.tonnes_card = _KpiCard("Toneladas", "managerialKpiTonnes")
        self.orders_card = _KpiCard("Órdenes / cargas", "managerialKpiOrders")
        self.receivables_card = _KpiCard("Saldo clientes", "managerialKpiReceivables")
        self.overdue_card = _KpiCard("Saldo vencido", "managerialKpiOverdue")
        self.ticket_card = _KpiCard("Ticket promedio", "managerialKpiTicket")
        for index, card in enumerate(
            (
                self.valued_card,
                self.tonnes_card,
                self.orders_card,
                self.receivables_card,
                self.overdue_card,
                self.ticket_card,
            )
        ):
            kpis.addWidget(card, index // 3, index % 3)
        root.addLayout(kpis)
        self._add_budget_usd_card(root)

        detail_grid = QGridLayout()
        self.monthly_table = self._table(
            "managerialMonthlyEvolution",
            ("Mes", "Despachos valorizados", "Mes ant. mismo corte", "Var %", "TN", "Órdenes"),
        )
        self.clients_table = self._table(
            "managerialTopClients",
            ("Cliente", "Despachos valorizados", "Mes ant. mismo corte", "Var %", "TN"),
        )
        self.products_table = self._table(
            "managerialTopProducts",
            ("Producto", "Despachos valorizados", "Mes ant. mismo corte", "Var %", "TN"),
        )
        self.status_table = self._table(
            "managerialOrderStatuses",
            ("Estado", "Órdenes"),
        )
        detail_grid.addWidget(self._section("Evolución mensual (vs mes anterior, mismo día)", self.monthly_table), 0, 0)
        detail_grid.addWidget(self._section("Top clientes (vs mes anterior, mismo corte)", self.clients_table), 0, 1)
        detail_grid.addWidget(self._section("Top productos (vs mes anterior, mismo corte)", self.products_table), 1, 0)
        detail_grid.addWidget(self._section("Estado de órdenes", self.status_table), 1, 1)
        detail_grid.setColumnStretch(0, 1)
        detail_grid.setColumnStretch(1, 1)
        root.addLayout(detail_grid, 1)

        hint = QLabel(
            "Tip: doble clic en un producto para ver a quién se le vendió en el período; "
            "doble clic en un cliente para ver qué productos compró."
        )
        hint.setObjectName("managerialDrilldownHint")
        hint.setWordWrap(True)
        root.addWidget(hint)

        self.products_table.setToolTip("Doble clic en un producto para ver a quién se le vendió en el período")
        self.clients_table.setToolTip("Doble clic en un cliente para ver qué productos compró en el período")
        self.products_table.cellDoubleClicked.connect(self._open_product_buyers)
        self.clients_table.cellDoubleClicked.connect(self._open_client_products)

        scroll.setWidget(content)
        self.scroll_area = scroll
        self.content_widget = content

    def _add_budget_usd_card(self, root: QVBoxLayout) -> None:
        frame = QFrame()
        frame.setObjectName("managerialBudgetUsdCard")
        frame.setFrameShape(QFrame.StyledPanel)
        layout = QHBoxLayout(frame)
        layout.setContentsMargins(14, 10, 14, 10)
        text = QVBoxLayout()
        title = QLabel("Presupuestos convertidos a USD (blue)")
        title.setObjectName("managerialBudgetUsdTitle")
        title.setStyleSheet("font-weight: 600;")
        self.budget_usd_value = QLabel("-")
        self.budget_usd_value.setObjectName("managerialBudgetUsdValue")
        self.budget_usd_value.setStyleSheet("font-size: 20px; font-weight: 700;")
        self.budget_usd_detail = QLabel(
            "Historico de presupuestos activos; abre el detalle por tipo y fuente."
        )
        self.budget_usd_detail.setObjectName("managerialBudgetUsdDetail")
        self.budget_usd_detail.setWordWrap(True)
        text.addWidget(title)
        text.addWidget(self.budget_usd_value)
        text.addWidget(self.budget_usd_detail)
        layout.addLayout(text, 1)
        open_button = QPushButton("Abrir comparacion USD")
        open_button.setObjectName("managerialBudgetUsdOpen")
        open_button.clicked.connect(self._open_budget_usd)
        layout.addWidget(open_button)
        root.addWidget(frame)

    @staticmethod
    def _section(title: str, child: QWidget) -> QWidget:
        frame = QFrame()
        frame.setFrameShape(QFrame.StyledPanel)
        layout = QVBoxLayout(frame)
        label = QLabel(title)
        label.setObjectName("managerialSectionTitle")
        layout.addWidget(label)
        layout.addWidget(child, 1)
        return frame

    @staticmethod
    def _table(object_name: str, headers: tuple[str, ...]) -> QTableWidget:
        table = QTableWidget(0, len(headers))
        table.setObjectName(object_name)
        table.setHorizontalHeaderLabels(headers)
        table.setEditTriggers(QTableWidget.NoEditTriggers)
        table.setSelectionBehavior(QTableWidget.SelectRows)
        table.setAlternatingRowColors(True)
        table.verticalHeader().setVisible(False)
        table.horizontalHeader().setStretchLastSection(True)
        table.setMinimumHeight(180)
        return table

    def _period_changed(self) -> None:
        key = self.period_combo.currentData()
        custom = key == "personalizado"
        self.date_from.setEnabled(custom)
        self.date_to.setEnabled(custom)
        if not custom:
            self._apply_preset(key)
            self.refresh()

    def _apply_preset(self, key: str) -> None:
        if key == "personalizado":
            return
        period = ReportPeriod.preset(key)
        self.date_from.setDate(QDate(period.start.year, period.start.month, period.start.day))
        self.date_to.setDate(QDate(period.end.year, period.end.month, period.end.day))
        self.date_from.setEnabled(False)
        self.date_to.setEnabled(False)
        index = self.period_combo.findData(key)
        if index >= 0 and self.period_combo.currentIndex() != index:
            self.period_combo.blockSignals(True)
            self.period_combo.setCurrentIndex(index)
            self.period_combo.blockSignals(False)

    def selected_period(self) -> ReportPeriod:
        start_qdate = self.date_from.date()
        end_qdate = self.date_to.date()
        return ReportPeriod(
            date(start_qdate.year(), start_qdate.month(), start_qdate.day()),
            date(end_qdate.year(), end_qdate.month(), end_qdate.day()),
            self.period_combo.currentText(),
        )

    def _open_send_summary(self) -> None:
        dialog = ManagerialSummarySendDialog(parent=self)
        dialog.exec_()

    def _open_repurchase(self) -> None:
        dialog = ManagerialRepurchaseDialog(service=self.service, current=self.selected_period(), parent=self)
        dialog.exec_()

    def _open_budget_usd(self) -> None:
        from app.ui.budget_usd_comparison import BudgetUsdComparisonDialog

        BudgetUsdComparisonDialog(parent=self).exec_()

    def _open_product_buyers(self, row: int, _column: int) -> None:
        """Drill-down pedido por Dante: a quién se le vendió el producto en el rango."""
        item = self.products_table.item(row, 0)
        if item is None:
            return
        product_id = item.data(Qt.UserRole)
        if product_id is None:
            return
        dialog = ManagerialRepurchaseDialog(
            service=self.service,
            current=self.selected_period(),
            parent=self,
            initial_product_id=int(product_id),
            initial_order_by="current_tonnes",
        )
        dialog.setWindowTitle(f"A quién se le vendió: {item.text()} (período seleccionado)")
        dialog.exec_()

    def _open_client_products(self, row: int, _column: int) -> None:
        """Drill-down inverso: qué productos compró el cliente en el rango."""
        item = self.clients_table.item(row, 0)
        if item is None:
            return
        client_name = item.text().strip()
        if not client_name:
            return
        dialog = ManagerialRepurchaseDialog(
            service=self.service,
            current=self.selected_period(),
            parent=self,
            initial_client_query=client_name,
            initial_order_by="current_tonnes",
        )
        dialog.setWindowTitle(f"Qué compró: {client_name} (período seleccionado)")
        dialog.exec_()

    def _export_excel(self) -> None:
        from datetime import datetime
        from pathlib import Path

        from app.reports.managerial_dashboard_export import ALL_SHEETS, export_dashboard_xlsx

        period = self.selected_period()
        default_name = f"dashboard_gerencial_{period.start:%Y%m%d}_{period.end:%Y%m%d}.xlsx"
        path, _ = QFileDialog.getSaveFileName(
            self, "Exportar dashboard para análisis IA", default_name, "Excel (*.xlsx)"
        )
        if not path:
            return
        try:
            out = export_dashboard_xlsx(self.service, period, Path(path))
        except Exception as exc:  # noqa: BLE001 - mostrar error amable en UI
            QMessageBox.warning(self, "Exportar Excel IA", f"No se pudo exportar:\n{exc}")
            return
        QMessageBox.information(
            self,
            "Exportar Excel IA",
            f"Exportado:\n{out}\n\nHojas: {', '.join(ALL_SHEETS)}\nPeríodo: {period.describe_range()}",
        )

    def _refresh_budget_usd_card(self) -> None:
        try:
            from app.reports.budget_usd_comparison import (
                BudgetUsdComparisonService,
                BudgetUsdFilters,
                monthly_evolution,
            )

            service = BudgetUsdComparisonService()
            first, last = service.budget_date_range()
            if first is None or last is None:
                self.budget_usd_value.setText("Sin presupuestos")
                self.budget_usd_detail.setText(
                    "No hay presupuestos activos para comparar."
                )
                return
            result = service.compare(
                BudgetUsdFilters(
                    start_date=first,
                    end_date=last,
                    rate_type="blue",
                    source="argentinadatos",
                    side="sell",
                )
            )
        except Exception:  # noqa: BLE001 - el dashboard no debe romperse por esto
            self.budget_usd_value.setText("-")
            self.budget_usd_detail.setText(
                "No se pudo calcular la comparacion USD."
            )
            return

        summary = result.summary
        self.budget_usd_value.setText(
            f"ARS {_money(summary.total_ars)} · USD {_number(summary.total_usd, 2)}"
        )
        months = monthly_evolution(result.rows)
        variation = ""
        if months:
            current = months[-1]
            variation = (
                f" · Var. {current.label}: "
                f"ARS {_variation_short(current.total_ars, current.variation_ars)}"
                f" / USD {_variation_short(current.total_usd, current.variation_usd)}"
            )
        self.budget_usd_detail.setText(
            f"{_number(summary.coverage_percent, 1)}% de cobertura "
            f"({summary.covered_budgets}/{summary.total_budgets} presupuestos) · "
            f"blue / ArgentinaDatos / venta · {first:%d/%m/%Y} a {last:%d/%m/%Y}"
            f"{variation}"
        )

    def refresh(self) -> None:
        snapshot = self.service.snapshot(self.selected_period())
        compared = snapshot.previous_period.describe_range()
        self.policy_label.setText(
            "Criterio V1: se consideran despachos efectivos las órdenes en estado "
            + ", ".join(snapshot.effective_statuses)
            + ". Las devoluciones se muestran en su circuito operativo y no se descuentan todavía del KPI valorizado. "
            + f"Comparaciones contra el período equivalente anterior ({compared}): mismo corte día por día "
            + "(ej. 12/10 vs 01/09 → 12/09) en KPIs, evolución mensual, top clientes y top productos."
        )
        self.valued_card.set_metric(
            _money(snapshot.valued_dispatches.current),
            _variation_text(
                snapshot.valued_dispatches.current,
                snapshot.valued_dispatches.variation_percent,
                compared,
            ),
        )
        self.tonnes_card.set_metric(
            f"{_number(snapshot.tonnes.current, 3)} TN",
            _variation_text(snapshot.tonnes.current, snapshot.tonnes.variation_percent, compared),
        )
        self.orders_card.set_metric(
            str(int(snapshot.orders.current)),
            _variation_text(snapshot.orders.current, snapshot.orders.variation_percent, compared),
        )
        self.receivables_card.set_metric(_money(snapshot.total_receivables), "Saldo consolidado actual")
        self.overdue_card.set_metric(_money(snapshot.overdue_receivables), f"Vencido al {snapshot.period.end:%d/%m/%Y}")
        self.ticket_card.set_metric(
            _money(snapshot.average_ticket.current),
            _variation_text(
                snapshot.average_ticket.current,
                snapshot.average_ticket.variation_percent,
                compared,
            ),
        )
        self._refresh_budget_usd_card()

        self._fill_table(
            self.monthly_table,
            [
                (
                    row["label"],
                    _money(row["total"]),
                    _money(row.get("previous_total", 0.0)),
                    _variation_short(row["total"], row.get("variation_percent")),
                    _number(row["tonnes"], 3),
                    str(row["orders"]),
                )
                for row in snapshot.monthly_evolution
            ],
            tooltips=[
                [
                    "",
                    "",
                    f"Rango comparable: {row.get('previous_range', compared)}",
                    f"Rango comparable: {row.get('previous_range', compared)}",
                    "",
                    "",
                ]
                for row in snapshot.monthly_evolution
            ],
        )
        self._fill_table(
            self.clients_table,
            [
                (
                    row["name"],
                    _money(row["total"]),
                    _money(row.get("previous_total", 0.0)),
                    _variation_short(row["total"], row.get("variation_percent")),
                    _number(row["tonnes"], 3),
                )
                for row in snapshot.top_clients
            ],
            tooltips=[
                ["", "", f"Rango comparable: {compared}", f"Rango comparable: {compared}", ""]
                for _ in snapshot.top_clients
            ],
        )
        self._fill_table(
            self.products_table,
            [
                (
                    row["name"],
                    _money(row["total"]),
                    _money(row.get("previous_total", 0.0)),
                    _variation_short(row["total"], row.get("variation_percent")),
                    _number(row["tonnes"], 3),
                )
                for row in snapshot.top_products
            ],
            tooltips=[
                ["", "", f"Rango comparable: {compared}", f"Rango comparable: {compared}", ""]
                for _ in snapshot.top_products
            ],
        )
        self._fill_table(
            self.status_table,
            [(row["status"], str(row["count"])) for row in snapshot.order_statuses],
        )
        for row_index, row in enumerate(snapshot.top_clients):
            item = self.clients_table.item(row_index, 0)
            if item is not None:
                item.setData(Qt.UserRole, int(row["client_id"]))
        for row_index, row in enumerate(snapshot.top_products):
            item = self.products_table.item(row_index, 0)
            if item is not None:
                item.setData(Qt.UserRole, int(row["product_id"]))

    @staticmethod
    def _fill_table(
        table: QTableWidget,
        rows: list[tuple[str, ...]],
        *,
        tooltips: list[list[str]] | None = None,
    ) -> None:
        table.setRowCount(len(rows))
        for row_index, values in enumerate(rows):
            for column_index, value in enumerate(values):
                item = QTableWidgetItem(str(value))
                if column_index > 0:
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                if tooltips and row_index < len(tooltips):
                    tip = tooltips[row_index][column_index] if column_index < len(tooltips[row_index]) else ""
                    if tip:
                        item.setToolTip(tip)
                table.setItem(row_index, column_index, item)
        table.resizeColumnsToContents()
