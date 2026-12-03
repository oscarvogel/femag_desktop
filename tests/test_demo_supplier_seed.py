"""Tests del seed demo de productores (#1021)."""

from decimal import Decimal

from pypdf import PdfReader


def _pdf_text(path) -> str:
    return "\n".join(page.extract_text() or "" for page in PdfReader(str(path)).pages)


def test_el_seed_crea_productores_tickets_pagos_y_cotizaciones(db):
    from app.models.exchange_rates import ExchangeRate
    from app.models.suppliers import Supplier, SupplierPayment
    from app.services.demo_supplier_seed_service import seed_demo_suppliers
    from app.services.supplier_position_service import (
        SupplierPositionFilters,
        SupplierPositionService,
    )

    summary = seed_demo_suppliers()

    assert summary == {
        "suppliers": 3,
        "suppliers_codes": 4,
        "documents": 11,
        "promissory_notes": 1,
        "payments": 3,
        "exchange_rates": 6,
    }
    assert set(
        Supplier.select(Supplier.name).scalars()
    ) == {"LOPEZ OSCAR", "COOP DEMO", "PRODUCTOR DEMO"}

    lopez = Supplier.get(Supplier.name == "LOPEZ OSCAR")
    position = SupplierPositionService().position(
        SupplierPositionFilters(supplier_id=lopez.id)
    )
    row = next(row for row in position.rows if row.supplier_id == lopez.id)
    assert row.payable == Decimal("35080.00")
    assert row.receivable == Decimal("0.00")

    pagos = list(SupplierPayment.select().where(SupplierPayment.supplier == lopez))
    assert len(pagos) == 1
    pago = pagos[0]
    assert pago.number == "OPP-00000001"
    assert pago.amount == Decimal("690200.00")
    assert pago.is_active is True
    assert len(list(pago.allocations)) == 5
    assert len(list(pago.discounts)) == 4
    assert sum(
        (Decimal(str(discount.amount)) for discount in pago.discounts),
        Decimal("0.00"),
    ) == Decimal("500000.00")

    anulado = SupplierPayment.get(SupplierPayment.number == "OPP-00000003")
    assert anulado.is_active is False
    assert anulado.annulment_reason == "Pago demo anulado para probar el recibo"

    from app.models.suppliers import SupplierDocument

    pagare = SupplierDocument.get(
        (SupplierDocument.kind == SupplierDocument.KIND_PROMISSORY_NOTE)
        & (SupplierDocument.source_code == "0900")
    )
    assert pagare.is_native is True
    assert pagare.is_active is True
    assert pagare.amount == Decimal("80000.00")
    assert pagare.description == "ANTICIPO DEMO"

    rates = list(ExchangeRate.select())
    assert len(rates) == 6
    assert {rate.source for rate in rates} == {"DEMO"}


def test_el_seed_es_idempotente(db):
    from app.models.exchange_rates import ExchangeRate
    from app.models.suppliers import Supplier, SupplierDocument, SupplierPayment
    from app.services.demo_supplier_seed_service import seed_demo_suppliers

    first = seed_demo_suppliers()
    second = seed_demo_suppliers()

    assert second == first
    assert Supplier.select().count() == 3
    assert SupplierDocument.select().count() == 12
    assert SupplierPayment.select().count() == 3
    assert ExchangeRate.select().count() == 6
    assert SupplierPayment.get(
        SupplierPayment.number == "OPP-00000003"
    ).is_active is False


def test_el_pago_demo_de_lopez_imprime_el_recibo(db, tmp_path):
    from app.models.suppliers import SupplierPayment
    from app.services.demo_supplier_seed_service import seed_demo_suppliers
    from app.services.supplier_payment_receipt_print_service import (
        SupplierPaymentReceiptPrintService,
    )

    seed_demo_suppliers()
    pago = SupplierPayment.get(SupplierPayment.number == "OPP-00000001")
    path = SupplierPaymentReceiptPrintService(current_user="demo").export_pdf(
        pago, tmp_path
    )
    text = _pdf_text(path)

    assert "LOPEZ OSCAR" in text
    assert "690.200,00" in text
    assert "500.000,00" in text
    assert "Firma del productor" in text
