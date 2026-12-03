"""Tests del recibo de pago a productor (#1019)."""

import re
from datetime import date
from decimal import Decimal

from pypdf import PdfReader


def _pdf_text(path) -> str:
    return "\n".join(page.extract_text() or "" for page in PdfReader(str(path)).pages)


def _supplier(*, tax_id="20-12345678-9", codes=("0725", "0752"), name="LOPEZ OSCAR"):
    from app.models.suppliers import Supplier, SupplierLegacyCode

    supplier = Supplier.create(
        name=name,
        normalized_name=name,
        tax_id=tax_id,
        locality="Puerto Rico",
    )
    for code in codes:
        SupplierLegacyCode.create(
            supplier=supplier,
            code=code,
            source_key=f"femagfab:proveedo:{code}",
            name=name,
        )
    return supplier


def _ticket(supplier, code, amount, issued=date(2026, 5, 6)):
    from app.models.suppliers import SupplierDocument

    return SupplierDocument.create(
        supplier=supplier,
        kind=SupplierDocument.KIND_TICKET,
        source_key=f"femagfab:movi:{code}",
        source_code=code,
        issued_at=issued,
        amount=Decimal(amount),
        balance=Decimal(amount),
        source_hash="x",
    )


def _payment(*, with_discount=True, with_tax_id=True):
    from app.services.supplier_ledger_service import (
        AllocationRequest,
        DiscountRequest,
        SupplierLedgerService,
    )

    supplier = _supplier(tax_id="20-12345678-9" if with_tax_id else None)
    tickets = [
        _ticket(supplier, "000000045048", "135800.00"),
        _ticket(supplier, "000000045052", "140000.00"),
        _ticket(supplier, "000000045059", "130340.00"),
        _ticket(supplier, "000000045066", "138600.00"),
        _ticket(supplier, "000000045072", "145460.00"),
    ]
    previous = _ticket(supplier, "000000044752", "127540.00", issued=date(2026, 4, 24))
    discounts = []
    if with_discount:
        discounts = [
            DiscountRequest(previous, Decimal("92460.00"), "Descuento aplicado")
        ]
    payment = SupplierLedgerService("caja").register_payment(
        supplier=supplier,
        amount=Decimal("690200.00"),
        method="efectivo",
        allocations=[
            AllocationRequest(ticket, ticket.balance) for ticket in tickets
        ],
        payment_date=date(2026, 5, 7),
        reference="Movimiento de caja 39638",
        discounts=discounts,
    )
    return supplier, payment


def test_el_recibo_muestra_el_pago_los_tickets_y_la_retencion(db, tmp_path):
    from app.services.supplier_payment_receipt_print_service import (
        SupplierPaymentReceiptPrintService,
    )

    _, payment = _payment()
    path = SupplierPaymentReceiptPrintService(current_user="caja").export_pdf(
        payment, tmp_path
    )
    text = _pdf_text(path)

    assert path.name == f"recibo_productor_{payment.number}.pdf"
    assert "RECIBO DE PAGO" in text
    assert payment.number in text
    assert "LOPEZ OSCAR" in text
    assert "0725, 0752" in text
    assert "20-12345678-9" in text
    assert "Efectivo" in text
    assert "Movimiento de caja 39638" in text
    assert "690.200,00" in text
    assert "SEISCIENTOS NOVENTA MIL DOSCIENTOS CON CERO CENTAVOS" in text
    assert "000000045048" in text
    assert "000000044752" in text
    assert "92.460,00" in text
    assert "Descuento aplicado" in text
    assert "no salen de la caja" in text
    assert "Firma del productor" in text


def test_el_recibo_anulado_conserva_el_numero_y_muestra_el_motivo(db, tmp_path):
    from app.models.audit import AuditLog
    from app.services.auth_service import AuthService
    from app.services.permission_service import PermissionService
    from app.services.supplier_ledger_service import SupplierLedgerService
    from app.services.supplier_payment_receipt_print_service import (
        SupplierPaymentReceiptPrintService,
    )

    PermissionService().seed_defaults()
    admin = AuthService().create_user("admin_recibo", "clave", "Administrador")
    _, payment = _payment()
    SupplierLedgerService("admin_recibo").annul_payment(
        payment,
        authorized_by=admin,
        reason="Comprobante duplicado",
    )

    path = SupplierPaymentReceiptPrintService(current_user="admin_recibo").export_pdf(
        payment, tmp_path
    )
    text = _pdf_text(path)

    assert "ANULADO" in text
    assert payment.number in text
    assert "Comprobante duplicado" in text
    assert "admin_recibo" in text
    assert "Fecha de anulación" in text
    assert AuditLog.select().where(
        AuditLog.action == "imprimir_recibo_proveedor"
    ).count() == 1


def test_si_falta_el_cuit_el_recibo_no_inventa_uno(db, tmp_path):
    from app.services.supplier_payment_receipt_print_service import (
        SupplierPaymentReceiptPrintService,
    )

    _, payment = _payment(with_tax_id=False, with_discount=False)
    text = _pdf_text(
        SupplierPaymentReceiptPrintService(current_user="caja").export_pdf(
            payment, tmp_path
        )
    )

    match = re.search(r"CUIT/DNI:\s*(\S+)", text)
    assert match is not None
    assert match.group(1) == "-"
    assert not re.search(r"\b\d{2}-\d{8}-\d\b", text)


def test_el_permiso_de_impresion_es_el_de_imprimir_del_menu(db):
    from app.services.auth_service import AuthService
    from app.services.permission_service import PermissionService
    from app.services.supplier_ledger_service import can_print_payment_receipts

    PermissionService().seed_defaults()
    auth = AuthService()
    admin = auth.create_user("admin_permiso_recibo", "clave", "Administrador")
    gerente = auth.create_user("gerente_permiso_recibo", "clave", "Gerencia")
    secretaria = auth.create_user("secretaria_permiso_recibo", "clave", "Secretaria")

    assert can_print_payment_receipts(admin) is True
    assert can_print_payment_receipts(gerente) is False
    assert can_print_payment_receipts(secretaria) is True


def test_la_impresion_queda_auditada(db, tmp_path):
    from app.models.audit import AuditLog
    from app.services.supplier_payment_receipt_print_service import (
        SupplierPaymentReceiptPrintService,
    )

    _, payment = _payment()
    path = SupplierPaymentReceiptPrintService(current_user="caja").export_pdf(
        payment, tmp_path
    )

    audit = AuditLog.get(
        AuditLog.action == "imprimir_recibo_proveedor",
        AuditLog.record_ref == f"SupplierPayment:{payment.id}",
    )
    assert audit.new_value["number"] == payment.number
    assert audit.new_value["status"] == "activo"
    assert audit.new_value["file_path"] == str(path)
