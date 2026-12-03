"""Recibo de pago a productor (#1019).

El pago a un productor queda registrado en :class:`SupplierPayment` con su
numero de orden (``OPP-...``), su imputacion a tickets y sus retenciones. Este
modulo genera el comprobante imprimible que firma el productor y que
Administracion archiva.

El recibo separa dos cosas que el legacy mezclaba:

- la **plata que sale de la caja** (``payment.amount``), que es la que el
  productor recibe y la que va en letras;
- las **retenciones** (``SupplierDiscount``), que reducen la deuda del ticket
  pero **no salen de la caja**.

En esta primera etapa el recibo usa el numero de la orden de pago. Una serie
propia de recibos queda para una etapa posterior, cuando Administracion defina
el talonario.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from html import escape
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    KeepTogether,
    LongTable,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from app.models.suppliers import (
    SupplierDiscount,
    SupplierPayment,
    SupplierPaymentAllocation,
)
from app.services.audit_service import AuditService
from app.services.supplier_ledger_service import AUDIT_MODULE
from app.services.spanish_amount_to_words import amount_to_words
from app.utils.datetime_utils import as_datetime

COMPANY = "GRAEF HERMANOS S.R.L."
PAYMENT_RECEIPTS_DIR = Path("outputs") / "payment_receipts"
METHOD_LABELS = {
    SupplierPayment.METHOD_CASH: "Efectivo",
    SupplierPayment.METHOD_TRANSFER: "Transferencia",
    SupplierPayment.METHOD_CHECK: "Cheque",
    SupplierPayment.METHOD_OTHER: "Otros",
}


class SupplierPaymentReceiptError(ValueError):
    pass


def _money(value) -> str:
    text = f"{Decimal(str(value)):,.2f}"
    return "$ " + text.replace(",", "_").replace(".", ",").replace("_", ".")


def _date(value) -> str:
    return value.strftime("%d/%m/%Y") if value else "-"


def _datetime_text(value) -> str:
    value = as_datetime(value)
    if value is None:
        return "-"
    if value.tzinfo is not None:
        value = value.astimezone()
    return value.strftime("%d/%m/%Y %H:%M")


class SupplierPaymentReceiptPrintService:
    def __init__(
        self,
        *,
        current_user: str,
        audit_service: AuditService | None = None,
    ):
        self.current_user = current_user
        self.audit_service = audit_service or AuditService()

    def export_pdf(
        self,
        payment: SupplierPayment,
        output_dir: str | Path = PAYMENT_RECEIPTS_DIR,
    ) -> Path:
        if payment is None or not isinstance(payment, SupplierPayment):
            raise SupplierPaymentReceiptError(
                "El recibo necesita un pago a productor."
            )
        payment = SupplierPayment.get_by_id(payment.id)
        path = Path(output_dir)
        path.mkdir(parents=True, exist_ok=True)
        target = path / f"recibo_productor_{payment.number}.pdf"
        self._build_pdf(payment, target)
        retained = sum(
            (
                Decimal(str(discount.amount))
                for discount in payment.discounts
                if discount.status == SupplierDiscount.STATUS_ACTIVE
            ),
            Decimal("0.00"),
        )
        self.audit_service.record(
            user=self.current_user,
            module=AUDIT_MODULE,
            action="imprimir_recibo_proveedor",
            record_ref=f"SupplierPayment:{payment.id}",
            new_value={
                "file_path": str(target),
                "number": payment.number,
                "status": payment.status,
                "amount": str(payment.amount),
                "retained": str(retained),
            },
        )
        return target

    def _build_pdf(self, payment: SupplierPayment, target: Path) -> None:
        styles = _styles()
        supplier = payment.supplier
        cash = Decimal(str(payment.amount))
        allocations = list(
            SupplierPaymentAllocation.select()
            .where(SupplierPaymentAllocation.payment == payment)
            .order_by(
                SupplierPaymentAllocation.sequence,
                SupplierPaymentAllocation.id,
            )
        )
        discounts = list(
            SupplierDiscount.select()
            .where(
                (SupplierDiscount.payment == payment)
                & (SupplierDiscount.status == SupplierDiscount.STATUS_ACTIVE)
            )
            .order_by(SupplierDiscount.id)
        )
        retained = sum(
            (Decimal(str(discount.amount)) for discount in discounts),
            Decimal("0.00"),
        )
        applied = cash + retained

        doc = SimpleDocTemplate(
            str(target),
            pagesize=A4,
            rightMargin=18 * mm,
            leftMargin=18 * mm,
            topMargin=14 * mm,
            bottomMargin=14 * mm,
            title=f"Recibo de pago {payment.number}",
        )
        story = [
            Paragraph(COMPANY, styles["company"]),
            Paragraph("RECIBO DE PAGO", styles["title"]),
            Spacer(1, 2 * mm),
        ]
        if not payment.is_active:
            story.extend(
                [
                    Paragraph("ANULADO", styles["annulled"]),
                    Spacer(1, 2 * mm),
                ]
            )
        story.extend(
            [
                _header_table(payment, styles),
                Spacer(1, 4 * mm),
                Paragraph("DETALLE DEL PAGO", styles["section"]),
                Spacer(1, 2 * mm),
                _payment_table(payment, cash, styles),
                Spacer(1, 3 * mm),
                _amount_words_table(cash, styles),
                Spacer(1, 4 * mm),
                Paragraph("DOCUMENTOS IMPUTADOS", styles["section"]),
                Spacer(1, 2 * mm),
                _allocations_table(allocations, styles),
                Spacer(1, 4 * mm),
                Paragraph("RETENCIONES", styles["section"]),
                Spacer(1, 2 * mm),
                _discounts_table(discounts, styles),
                Spacer(1, 4 * mm),
                _summary_table(cash, retained, applied, styles),
            ]
        )
        if payment.observations:
            story.extend(
                [
                    Spacer(1, 4 * mm),
                    Paragraph(
                        f"<b>Observaciones:</b> {escape(payment.observations)}",
                        styles["normal"],
                    ),
                ]
            )
        if not payment.is_active:
            story.extend(
                [
                    Spacer(1, 4 * mm),
                    _annulment_table(payment, styles),
                ]
            )
        story.append(
            KeepTogether(
                [
                    Spacer(1, 4 * mm),
                    Paragraph(
                        "Recibí conforme el importe pagado indicado en este recibo.",
                        styles["normal"],
                    ),
                    Spacer(1, 6 * mm),
                    _signature_table(styles),
                    Spacer(1, 3 * mm),
                    Paragraph(
                        "Documento generado el "
                        f"{datetime.now():%d/%m/%Y %H:%M} por "
                        f"{escape(self.current_user)}",
                        styles["footer"],
                    ),
                ]
            )
        )
        doc.build(story)


def _label(value: str, styles: dict) -> Paragraph:
    return Paragraph(escape(value), styles["cell_bold"])


def _cell(value: object, styles: dict) -> Paragraph:
    return Paragraph(escape(str(value)), styles["cell"])


def _header_table(payment: SupplierPayment, styles: dict) -> Table:
    supplier = payment.supplier
    codes = ", ".join(supplier.legacy_code_list) or "-"
    status = "ACTIVO" if payment.is_active else "ANULADO"
    data = [
        [
            _label("Orden de pago:", styles),
            _cell(payment.number, styles),
            _label("Estado:", styles),
            _cell(status, styles),
        ],
        [
            _label("Productor:", styles),
            _cell(supplier.name, styles),
            _label("CUIT/DNI:", styles),
            _cell(supplier.tax_id or "-", styles),
        ],
        [
            _label("Código/s legacy:", styles),
            _cell(codes, styles),
            _label("Localidad:", styles),
            _cell(supplier.locality or "-", styles),
        ],
        [
            _label("Fecha de pago:", styles),
            _cell(_date(payment.payment_date), styles),
            _label("Registrado por:", styles),
            _cell(payment.created_by or "-", styles),
        ],
    ]
    table = Table(data, colWidths=[31 * mm, 60 * mm, 29 * mm, 48 * mm])
    table.setStyle(
        TableStyle(
            [
                ("GRID", (0, 0), (-1, -1), 0.55, colors.black),
                ("BACKGROUND", (0, 0), (0, -1), colors.whitesmoke),
                ("BACKGROUND", (2, 0), (2, -1), colors.whitesmoke),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 3),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
            ]
        )
    )
    return table


def _payment_table(payment: SupplierPayment, cash: Decimal, styles: dict) -> Table:
    data = [
        [
            _label("Medio de pago", styles),
            _label("Referencia", styles),
            _label("Importe pagado", styles),
        ],
        [
            _cell(METHOD_LABELS.get(payment.method, payment.method), styles),
            _cell(payment.reference or "-", styles),
            Paragraph(_money(cash), styles["amount_small"]),
        ],
    ]
    table = Table(data, colWidths=[45 * mm, 85 * mm, 38 * mm])
    table.setStyle(
        TableStyle(
            [
                ("GRID", (0, 0), (-1, -1), 0.55, colors.black),
                ("BACKGROUND", (0, 0), (-1, 0), colors.whitesmoke),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    return table


def _amount_words_table(cash: Decimal, styles: dict) -> Table:
    text = (
        f"<b>SON PESOS:</b> {escape(amount_to_words(cash))}."
    )
    table = Table(
        [[Paragraph(text, styles["normal"])]],
        colWidths=[168 * mm],
    )
    table.setStyle(
        TableStyle(
            [
                ("BOX", (0, 0), (-1, -1), 0.55, colors.black),
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f8fafc")),
                ("LEFTPADDING", (0, 0), (-1, -1), 6),
                ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    return table


def _allocations_table(allocations, styles: dict) -> LongTable:
    rows = [
        [
            _label("Tipo", styles),
            _label("Número", styles),
            _label("Fecha", styles),
            _label("Importe imputado", styles),
        ]
    ]
    total = Decimal("0.00")
    for allocation in allocations:
        document = allocation.document
        amount = Decimal(str(allocation.amount))
        total += amount
        rows.append(
            [
                _cell(document.kind_label, styles),
                _cell(document.source_code, styles),
                _cell(_date(document.issued_at), styles),
                Paragraph(_money(amount), styles["amount_small"]),
            ]
        )
    if not allocations:
        rows.append(
            [
                _cell("Sin documentos imputados.", styles),
                "",
                "",
                Paragraph(_money(total), styles["amount_small"]),
            ]
        )
        spans = [("SPAN", (0, len(rows) - 1), (2, len(rows) - 1))]
    else:
        rows.append(
            [
                _label("TOTAL IMPUTADO", styles),
                "",
                "",
                Paragraph(_money(total), styles["amount_small"]),
            ]
        )
        spans = [("SPAN", (0, len(rows) - 1), (2, len(rows) - 1))]
    table = LongTable(rows, colWidths=[48 * mm, 45 * mm, 30 * mm, 45 * mm], repeatRows=1)
    table.setStyle(
        TableStyle(
            [
                ("GRID", (0, 0), (-1, -1), 0.55, colors.black),
                ("BACKGROUND", (0, 0), (-1, 0), colors.whitesmoke),
                ("BACKGROUND", (0, -1), (-1, -1), colors.whitesmoke),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 3),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                *spans,
            ]
        )
    )
    return table


def _discounts_table(discounts, styles: dict) -> LongTable:
    rows = [
        [
            _label("Ticket", styles),
            _label("Motivo", styles),
            _label("Importe retenido", styles),
        ]
    ]
    total = Decimal("0.00")
    for discount in discounts:
        amount = Decimal(str(discount.amount))
        total += amount
        rows.append(
            [
                _cell(discount.ticket.source_code, styles),
                _cell(discount.reason or "-", styles),
                Paragraph(_money(amount), styles["amount_small"]),
            ]
        )
    if not discounts:
        rows.append(
            [
                _cell("Sin retenciones.", styles),
                "",
                Paragraph(_money(total), styles["amount_small"]),
            ]
        )
        spans = [("SPAN", (0, len(rows) - 1), (1, len(rows) - 1))]
    else:
        rows.append(
            [
                _label("TOTAL RETENIDO", styles),
                "",
                Paragraph(_money(total), styles["amount_small"]),
            ]
        )
        spans = [("SPAN", (0, len(rows) - 1), (1, len(rows) - 1))]
    table = LongTable(rows, colWidths=[50 * mm, 78 * mm, 40 * mm], repeatRows=1)
    table.setStyle(
        TableStyle(
            [
                ("GRID", (0, 0), (-1, -1), 0.55, colors.black),
                ("BACKGROUND", (0, 0), (-1, 0), colors.whitesmoke),
                ("BACKGROUND", (0, -1), (-1, -1), colors.whitesmoke),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 3),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                *spans,
            ]
        )
    )
    return table


def _summary_table(
    cash: Decimal, retained: Decimal, applied: Decimal, styles: dict
) -> Table:
    data = [
        [
            _label("Importe pagado (caja)", styles),
            Paragraph(_money(cash), styles["amount_small"]),
        ],
        [
            _label("Retenciones (no salen de la caja)", styles),
            Paragraph(_money(retained), styles["amount_small"]),
        ],
        [
            _label("Total aplicado a la cuenta", styles),
            Paragraph(_money(applied), styles["amount"]),
        ],
    ]
    table = Table(data, colWidths=[120 * mm, 48 * mm])
    table.setStyle(
        TableStyle(
            [
                ("GRID", (0, 0), (-1, -1), 0.55, colors.black),
                ("BACKGROUND", (0, 0), (0, -1), colors.whitesmoke),
                ("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#f1f5f9")),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    return table


def _annulment_table(payment: SupplierPayment, styles: dict) -> Table:
    data = [
        [_label("Anulado por", styles), _cell(payment.annulled_by or "-", styles)],
        [
            _label("Fecha de anulación", styles),
            _cell(_datetime_text(payment.annulled_at), styles),
        ],
        [
            _label("Motivo", styles),
            _cell(payment.annulment_reason or "-", styles),
        ],
    ]
    table = Table(data, colWidths=[42 * mm, 126 * mm])
    table.setStyle(
        TableStyle(
            [
                ("GRID", (0, 0), (-1, -1), 0.55, colors.black),
                ("BACKGROUND", (0, 0), (0, -1), colors.whitesmoke),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 3),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
            ]
        )
    )
    return table


def _signature_table(styles: dict) -> Table:
    data = [
        [
            Paragraph("Firma del productor:", styles["cell_bold"]),
            Paragraph("Aclaración / DNI:", styles["cell_bold"]),
        ],
        ["", ""],
    ]
    table = Table(data, colWidths=[84 * mm, 84 * mm], rowHeights=[5 * mm, 10 * mm])
    table.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "BOTTOM"),
                ("LINEBELOW", (0, 1), (0, 1), 0.7, colors.black),
                ("LINEBELOW", (1, 1), (1, 1), 0.7, colors.black),
                ("TOPPADDING", (0, 0), (-1, -1), 3),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
            ]
        )
    )
    return table


def _styles() -> dict[str, ParagraphStyle]:
    base = getSampleStyleSheet()
    return {
        "company": ParagraphStyle(
            "company",
            parent=base["Normal"],
            fontName="Helvetica-Bold",
            fontSize=13,
            alignment=TA_CENTER,
            leading=16,
        ),
        "title": ParagraphStyle(
            "title",
            parent=base["Normal"],
            fontName="Helvetica-Bold",
            fontSize=16,
            alignment=TA_CENTER,
            leading=20,
        ),
        "annulled": ParagraphStyle(
            "annulled",
            parent=base["Normal"],
            fontName="Helvetica-Bold",
            fontSize=22,
            textColor=colors.HexColor("#b91c1c"),
            alignment=TA_CENTER,
            leading=26,
        ),
        "section": ParagraphStyle(
            "section",
            parent=base["Normal"],
            fontName="Helvetica-Bold",
            fontSize=10,
            alignment=TA_LEFT,
            leading=13,
        ),
        "normal": ParagraphStyle(
            "normal",
            parent=base["Normal"],
            fontSize=9,
            leading=12,
        ),
        "cell": ParagraphStyle(
            "cell",
            parent=base["Normal"],
            fontSize=9,
            leading=12,
        ),
        "cell_bold": ParagraphStyle(
            "cell_bold",
            parent=base["Normal"],
            fontName="Helvetica-Bold",
            fontSize=9,
            leading=12,
        ),
        "amount": ParagraphStyle(
            "amount",
            parent=base["Normal"],
            fontName="Helvetica-Bold",
            fontSize=12,
            alignment=TA_RIGHT,
            leading=15,
        ),
        "amount_small": ParagraphStyle(
            "amount_small",
            parent=base["Normal"],
            fontName="Helvetica-Bold",
            fontSize=9,
            alignment=TA_RIGHT,
            leading=12,
        ),
        "footer": ParagraphStyle(
            "footer",
            parent=base["Normal"],
            fontSize=7,
            textColor=colors.HexColor("#64748b"),
            alignment=TA_RIGHT,
            leading=9,
        ),
    }
