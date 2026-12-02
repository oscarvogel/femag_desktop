from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from app.models.budgets import Budget
from app.models.load_orders import LoadOrder
from app.services.audit_service import AuditService
from app.services.budget_service import BudgetService
from app.services.money import (
    BudgetTotals,
    MonetaryIntegrityError,
    quantize_money,
    to_decimal,
    totals_from_persisted_items,
)

AVISO_HISTORICO_INCONSISTENTE = (
    "Presupuesto histórico inconsistente impreso usando totales derivados del detalle"
)


class BudgetPrintService:
    def __init__(self, current_user: str, audit_service: AuditService | None = None):
        self.current_user = current_user
        self.audit_service = audit_service or AuditService()
        self.budget_service = BudgetService(current_user, self.audit_service)
        self.styles = getSampleStyleSheet()

    def _totals_for_document(self, budget: Budget) -> BudgetTotals:
        """Totales del documento, derivados de los items que se van a imprimir.

        Para impresión la fuente de verdad son exactamente los ``BudgetItem``
        que se muestran: el PDF debe ser internamente coherente aunque la
        cabecera almacenada de un presupuesto histórico no lo sea.

        Se mantiene el guard de integridad del dominio
        (``assert_monetary_integrity``) para creación y emisión de datos
        nuevos. Acá solo se degrada a warning: se registra la inconsistencia
        y se continúa, sin modificar Budget, BudgetItem ni cuenta corriente.
        """
        items = list(budget.items)
        detail_totals = totals_from_persisted_items(items)
        if not items:
            return detail_totals
        try:
            self.budget_service.assert_monetary_integrity(budget)
        except MonetaryIntegrityError:
            self._record_historical_inconsistency(budget, detail_totals)
        return detail_totals

    def _record_historical_inconsistency(
        self, budget: Budget, detail_totals: BudgetTotals
    ) -> None:
        stored_total = to_decimal(budget.total_amount)
        self.audit_service.record(
            user=self.current_user,
            module="Presupuestos",
            action="imprimir_historico_inconsistente",
            record_ref=f"Budget:{budget.id}",
            new_value={
                "budget_number": budget.budget_number,
                "order_number": budget.load_order.order_number if budget.load_order_id else None,
                "order_reference": budget.load_order_reference,
                "stored_total": float(stored_total),
                "detail_total": float(detail_totals.total_amount),
                "difference": float(detail_totals.total_amount - stored_total),
            },
            observation=AVISO_HISTORICO_INCONSISTENTE,
        )

    def export_for_load_order(
        self,
        order: LoadOrder,
        output_dir: str | Path,
        timing: str | None = None,
    ) -> list[Path]:
        """Genera un PDF numerado por presupuesto.

        ``timing`` filtra por la parte de facturacion, para poder enviar solo la
        que el cliente recibio hoy y dejar la diferida para despues. Sin filtro
        genera las dos.
        """
        budgets = self.budget_service.ensure_for_load_order(order)
        if timing is not None:
            budgets = [budget for budget in budgets if budget.timing == timing]
        return [self.export_pdf(budget, output_dir) for budget in budgets]

    def export_bundle_for_load_order(self, order: LoadOrder, output_dir: str | Path) -> Path:
        """Genera un archivo imprimible con un presupuesto independiente por cliente/página."""
        order = LoadOrder.get_by_id(order.id)
        budgets = self.budget_service.ensure_for_load_order(order)
        if not budgets:
            raise ValueError("La orden no tiene clientes para presupuestar.")
        directory = Path(output_dir)
        directory.mkdir(parents=True, exist_ok=True)
        target = directory / f"presupuestos_OC-{order.order_number:06d}.pdf"
        doc = self._document(target, title=f"Presupuestos OC-{order.order_number:06d}")
        story = []
        totals_by_budget = {}
        for index, budget in enumerate(budgets):
            # Un histórico inconsistente no bloquea el lote: se avisa y se
            # imprime con los totales de su propio detalle.
            totals_by_budget[budget.id] = self._totals_for_document(budget)
            if index:
                story.append(PageBreak())
            story.extend(self._story(budget, totals_by_budget[budget.id]))
        doc.build(story)
        self.audit_service.record(
            user=self.current_user,
            module="Presupuestos",
            action="imprimir_lote_orden",
            record_ref=f"LoadOrder:{order.id}",
            new_value={
                "file_path": str(target),
                "budget_ids": [budget.id for budget in budgets],
                "budget_numbers": [budget.budget_number for budget in budgets],
            },
        )
        return target

    def export_pdf(
        self,
        budget: Budget,
        output_dir: str | Path,
        *,
        audit_action: str = "imprimir",
    ) -> Path:
        budget = Budget.get_by_id(budget.id)
        # Un histórico inconsistente no bloquea la impresión: se avisa por
        # auditoría y el PDF se arma con los totales de su propio detalle.
        totals = self._totals_for_document(budget)
        directory = Path(output_dir)
        directory.mkdir(parents=True, exist_ok=True)
        target = directory / f"presupuesto_{budget.budget_number:06d}.pdf"
        doc = self._document(target, title=f"Presupuesto {budget.display_number}")
        doc.build(self._story(budget, totals))
        self.audit_service.record(
            user=self.current_user,
            module="Presupuestos",
            action=audit_action,
            record_ref=f"Budget:{budget.id}",
            new_value={
                "budget_number": budget.budget_number,
                "client_id": budget.client_id,
                "load_order_id": budget.load_order_id,
                "file_path": str(target),
            },
        )
        return target

    @staticmethod
    def _document(target: Path, *, title: str) -> SimpleDocTemplate:
        return SimpleDocTemplate(
            str(target),
            pagesize=A4,
            rightMargin=14 * mm,
            leftMargin=14 * mm,
            topMargin=14 * mm,
            bottomMargin=14 * mm,
            title=title,
        )

    def _story(self, budget: Budget, totals: BudgetTotals | None = None) -> list:
        totals = totals if totals is not None else self._totals_for_document(budget)
        story = [
            Paragraph("PRESUPUESTO", self.styles["Title"]),
            Spacer(1, 3 * mm),
            self._header_table(budget),
            Spacer(1, 6 * mm),
            self._client_table(budget),
            Spacer(1, 6 * mm),
            self._items_table(budget),
            Spacer(1, 5 * mm),
            self._totals_table(totals),
        ]
        if budget.observations:
            story.extend(
                [
                    Spacer(1, 6 * mm),
                    Paragraph(
                        f"<b>Observaciones:</b> {budget.observations}",
                        self.styles["BodyText"],
                    ),
                ]
            )
        return story

    def _header_table(self, budget: Budget) -> Table:
        reference = budget.load_order_reference or "Presupuesto manual"
        data = [[
            f"Presupuesto N° {budget.budget_number:06d}",
            f"Fecha: {budget.issue_date:%d/%m/%Y}",
            (
                f"Orden de carga asociada: {reference}"
                if budget.load_order_id
                else reference
            ),
        ]]
        table = Table(data, colWidths=[58 * mm, 43 * mm, 77 * mm])
        table.setStyle(
            TableStyle(
                [
                    ("FONTNAME", (0, 0), (-1, -1), "Helvetica-Bold"),
                    ("FONTSIZE", (0, 0), (-1, -1), 9),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ]
            )
        )
        return table

    def _client_table(self, budget: Budget) -> Table:
        client = budget.client
        rows = [
            ["Cliente", client.name],
            ["CUIT", client.cuit or "-"],
        ]
        delivery = self._delivery_address_text(budget)
        if delivery:
            # Un cliente con varias direcciones en la orden tiene un presupuesto
            # por cada una (#1009): sin esta fila no se distinguen entre sí.
            rows.append(["Lugar de entrega", Paragraph(delivery, self._cell_style())])
        table = Table(rows, colWidths=[30 * mm, 148 * mm])
        table.setStyle(
            TableStyle(
                [
                    ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
                    ("GRID", (0, 0), (-1, -1), 0.4, colors.lightgrey),
                    ("FONTSIZE", (0, 0), (-1, -1), 9),
                    ("TOPPADDING", (0, 0), (-1, -1), 4),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ]
            )
        )
        return table

    @staticmethod
    def _delivery_address_text(budget: Budget) -> str:
        address = budget.delivery_address
        if address is None:
            return ""
        street = (address.address or "").strip()
        locality = " - ".join(
            part
            for part in ((address.city or "").strip(), (address.province or "").strip())
            if part
        )
        return escape(", ".join(part for part in (street, locality) if part))

    @staticmethod
    def _cell_style() -> ParagraphStyle:
        return ParagraphStyle("budgetCell", fontName="Helvetica", fontSize=9, leading=11)

    def _items_table(self, budget: Budget) -> Table:
        rows = [["Producto", "Cantidad", "Unidad", "P. unitario", "Desc.", "IVA", "Total"]]
        for item in budget.items.order_by():
            rows.append(
                [
                    item.product.name,
                    self._quantity(item.quantity),
                    item.unit,
                    self._money(item.unit_price),
                    f"{item.discount_percentage:.2f}%",
                    f"{item.vat_percentage:.2f}%",
                    self._money(item.total),
                ]
            )
        table = Table(
            rows,
            colWidths=[58 * mm, 22 * mm, 17 * mm, 27 * mm, 18 * mm, 16 * mm, 26 * mm],
            repeatRows=1,
        )
        table.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), colors.whitesmoke),
                    ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                    ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
                    ("FONTSIZE", (0, 0), (-1, -1), 8),
                    ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                    ("ALIGN", (1, 1), (-1, -1), "RIGHT"),
                    ("TOPPADDING", (0, 0), (-1, -1), 4),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ]
            )
        )
        return table

    def _totals_table(self, totals: BudgetTotals) -> Table:
        """Neto / Descuentos / IVA / TOTAL del documento.

        Muestran los importes derivados de los BudgetItem impresos, de modo
        que el bloque de totales siempre sume exactamente lo que se ve en el
        detalle, aun cuando la cabecera almacenada de un histórico sea
        inconsistente.
        """
        rows = [
            ["Neto", self._money(totals.net_amount)],
            ["Descuentos", self._money(totals.discount_amount)],
            ["IVA", self._money(totals.vat_amount)],
            ["TOTAL", self._money(totals.total_amount)],
        ]
        table = Table(rows, colWidths=[45 * mm, 35 * mm], hAlign="RIGHT")
        table.setStyle(
            TableStyle(
                [
                    ("FONTNAME", (0, 0), (-1, -1), "Helvetica-Bold"),
                    ("ALIGN", (1, 0), (1, -1), "RIGHT"),
                    ("LINEABOVE", (0, -1), (-1, -1), 0.8, colors.black),
                    ("FONTSIZE", (0, 0), (-1, -1), 9),
                ]
            )
        )
        return table

    @staticmethod
    def _money(value: float) -> str:
        """Formatea un importe ya redondeado sin reintroducir error de float."""
        return f"$ {quantize_money(value):,.2f}"

    @staticmethod
    def _quantity(value: float) -> str:
        value = to_decimal(value)
        if value == value.to_integral_value():
            return f"{int(value)}"
        return f"{value.normalize():f}"
