"""Tests de la retencion en el dialogo de pago y en la pantalla (#1006)."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import date
from decimal import Decimal

import pytest

_QT_APP = None


def _app():
    global _QT_APP
    from PyQt5.QtWidgets import QApplication

    _QT_APP = QApplication.instance() or QApplication([])
    return _QT_APP


def _supplier(name="GONZALEZ OLIVERA DAMIAN"):
    from app.models.suppliers import Supplier

    return Supplier.create(name=name, normalized_name=name)


def _ticket(supplier, amount="500000.00", code="000000044003"):
    from app.models.suppliers import SupplierDocument

    return SupplierDocument.create(
        supplier=supplier,
        kind=SupplierDocument.KIND_TICKET,
        source_key=f"femagfab:femagfab:movi:{code}",
        source_instance="femagfab",
        source_code=code,
        issued_at=date(2026, 11, 20),
        amount=Decimal(amount),
        balance=Decimal(amount),
        source_hash="x",
    )


def _user(username, profile):
    from app.services.auth_service import AuthService

    return AuthService().create_user(username, "clave", profile)


@pytest.fixture()
def pagina(db):
    from app.services.permission_service import PermissionService
    from app.ui.supplier_ledger import SupplierLedgerPage

    _app()
    PermissionService().seed_defaults()
    admin = _user("admin_retencion", "Administrador")
    return SupplierLedgerPage(user=admin, current_username="admin_retencion")


def _dialogo(pagina, proveedor):
    from app.ui.supplier_payment_dialog import SupplierPaymentDialog

    pagina.refresh()
    pagina._select_supplier(proveedor.id)
    return SupplierPaymentDialog(
        pagina.detail_title.text(), pagina._pending_tickets(), parent=pagina
    )


def test_el_dialogo_admite_retencion_con_su_motivo(pagina, db):
    proveedor = _supplier()
    _ticket(proveedor, "500000.00")
    dialogo = _dialogo(pagina, proveedor)

    dialogo.set_allocation(0, 300000.0)
    dialogo._discount_spins[0].setValue(100000.0)
    dialogo._reason_edits[0].setText("Retencion por calidad")

    retenciones = dialogo.discounts()
    assert len(retenciones) == 1
    _ticket_row, importe, motivo = retenciones[0]
    assert importe == Decimal("100000.00")
    assert motivo == "Retencion por calidad"
    # El pago es solo la caja: la retencion va aparte.
    assert dialogo.total() == Decimal("300000.00")
    assert dialogo.total_discounts() == Decimal("100000.00")
    assert "100.000,00" in dialogo.discount_total_label.text()


def test_el_tope_de_la_retencion_es_lo_que_queda_del_pendiente(pagina, db):
    """El ticket nunca puede quedar en negativo: el tope se ajusta solo."""
    proveedor = _supplier()
    _ticket(proveedor, "500000.00")
    dialogo = _dialogo(pagina, proveedor)

    dialogo._discount_spins[0].setValue(400000.0)
    # Si se imputa todo el pendiente, no queda lugar para retener.
    dialogo.set_allocation(0, 500000.0)

    assert dialogo._discount_spins[0].maximum() == 0.0
    assert dialogo._discount_spins[0].value() == 0.0


def test_el_pago_con_retencion_desde_la_pantalla(pagina, db, monkeypatch):
    from app.models.suppliers import SupplierDiscount
    from app.services.supplier_ledger_service import SupplierLedgerService

    proveedor = _supplier()
    ticket = _ticket(proveedor, "500000.00")
    SupplierLedgerService("admin_retencion").open_ledger_from_imports()
    pagina.refresh()
    pagina._select_supplier(proveedor.id)

    # El dialogo se acepta con una retencion de 100.000 en la primera fila.
    def _aceptar(self):
        self._spins[0].setValue(300000.0)
        self._discount_spins[0].setValue(100000.0)
        self._reason_edits[0].setText("Retencion por calidad")
        return 1

    monkeypatch.setattr(
        "app.ui.supplier_ledger.SupplierPaymentDialog.exec_", _aceptar
    )
    monkeypatch.setattr(
        "app.ui.supplier_ledger.QMessageBox.information",
        staticmethod(lambda *args, **kwargs: None),
    )

    pago = pagina.register_payment()

    assert pago is not None
    assert pago.amount == Decimal("300000.00")
    retencion = SupplierDiscount.get()
    assert retencion.amount == Decimal("100000.00")
    assert retencion.reason == "Retencion por calidad"
    assert SupplierLedgerService.document_pending(ticket) == Decimal("100000.00")


def test_la_pestana_retenciones_muestra_el_rastro(pagina, db):
    from app.models.suppliers import SupplierDiscount
    from app.services.supplier_ledger_service import (
        AllocationRequest,
        DiscountRequest,
        SupplierLedgerService,
    )

    proveedor = _supplier()
    ticket = _ticket(proveedor, "500000.00")
    libro = SupplierLedgerService("admin_retencion")
    libro.open_ledger_from_imports()
    libro.register_payment(
        supplier=proveedor,
        amount=Decimal("300000.00"),
        method="efectivo",
        allocations=[
            AllocationRequest(document=ticket, amount=Decimal("300000.00"))
        ],
        payment_date=date(2026, 12, 3),
        discounts=[
            DiscountRequest(
                document=ticket, amount=Decimal("100000.00"), reason="Retencion 5%"
            )
        ],
    )
    pagina.refresh()
    pagina._select_supplier(proveedor.id)
    pagina.detail_tabs.setCurrentIndex(3)

    assert pagina.discount_table.rowCount() == 1
    assert pagina.detail_tabs.tabText(3) == "Retenciones (1)"
    assert pagina.discount_table.item(0, 3).text() == "Retencion 5%"
    assert SupplierDiscount.select().count() == 1
