"""Tests de la compensacion en la pantalla (#1005)."""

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


def _pagare(supplier, amount="300000.00", number="0638"):
    from app.services.supplier_promissory_note_service import (
        SupplierPromissoryNoteService,
    )

    class _FakeLegacy:
        configured = False

    return SupplierPromissoryNoteService("admin", source=_FakeLegacy()).issue(
        supplier=supplier,
        issued_at=date(2026, 12, 2),
        amount=Decimal(amount),
        number=number,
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
    admin = _user("admin_compensacion", "Administrador")
    return SupplierLedgerPage(user=admin, current_username="admin_compensacion")


def test_el_boton_compensar_se_habilita_con_pagare_y_ticket(pagina, db):
    proveedor = _supplier()
    _ticket(proveedor)
    _pagare(proveedor)
    pagina.refresh()
    pagina._select_supplier(proveedor.id)

    assert pagina.compensate_button.isEnabled()


def test_el_boton_compensar_no_habilita_sin_los_dos_documentos(pagina, db):
    proveedor = _supplier()
    _ticket(proveedor)
    pagina.refresh()
    pagina._select_supplier(proveedor.id)

    # Solo hay ticket: no se puede compensar.
    assert not pagina.compensate_button.isEnabled()


def test_el_dialogo_propone_el_menor_de_los_dos_pendientes(pagina, db):
    from app.ui.supplier_compensation_dialog import SupplierCompensationDialog

    _app()
    proveedor = _supplier()
    _ticket(proveedor, "500000.00")
    _pagare(proveedor, "300000.00")
    pagina.refresh()
    pagina._select_supplier(proveedor.id)

    notas = pagina._pending_notes()
    tickets = pagina._pending_tickets()
    dialogo = SupplierCompensationDialog("PRODUCTOR", notas, tickets)
    dialogo.note_combo.setCurrentIndex(0)
    dialogo.ticket_combo.setCurrentIndex(0)

    # El pendiente del pagaré es el menor: ese es el importe por defecto.
    assert dialogo.amount_input.value() == 300000.0
    datos = dialogo.values()
    assert datos["amount"] == Decimal("300000.00")
    assert "neto del productor no cambia" in dialogo.preview_label.text()


def test_la_compensacion_desde_la_pantalla_no_cambia_el_neto(pagina, db, monkeypatch):
    from app.models.suppliers import SupplierCompensation
    from app.services.supplier_position_service import (
        SupplierPositionFilters,
        SupplierPositionService,
    )

    proveedor = _supplier()
    _ticket(proveedor, "500000.00")
    _pagare(proveedor, "300000.00")
    pagina.refresh()
    pagina._select_supplier(proveedor.id)

    antes = SupplierPositionService().position(
        SupplierPositionFilters(supplier_id=proveedor.id)
    ).rows[0]

    # El dialogo se acepta sin intervencion del operador.
    monkeypatch.setattr(
        "app.ui.supplier_ledger.SupplierCompensationDialog.exec_", lambda self: 1
    )
    # El aviso final es un modal: en modo offscreen no hay quien lo cierre.
    monkeypatch.setattr(
        "app.ui.supplier_ledger.QMessageBox.information",
        staticmethod(lambda *args, **kwargs: None),
    )
    compensacion = pagina.compensate_promissory_note()

    assert compensacion is not None
    assert compensacion.status == SupplierCompensation.STATUS_ACTIVE
    despues = SupplierPositionService().position(
        SupplierPositionFilters(supplier_id=proveedor.id)
    ).rows[0]
    # El neto no cambia: es lo unico que tiene que seguir igual.
    assert despues.net == antes.net


def test_anular_la_compensacion_devuelve_el_pendiente(pagina, db, monkeypatch):
    from app.services.supplier_compensation_service import (
        SupplierCompensationService,
    )
    from app.services.supplier_ledger_service import SupplierLedgerService

    proveedor = _supplier()
    ticket = _ticket(proveedor, "500000.00")
    pagaré = _pagare(proveedor, "300000.00")
    SupplierLedgerService("admin_compensacion").open_ledger_from_imports()
    compensacion = SupplierCompensationService("admin_compensacion").compensate(
        supplier=proveedor,
        promissory_note=pagaré,
        ticket=ticket,
        amount=Decimal("100000.00"),
        compensation_date=date(2026, 12, 3),
    )
    pagina.refresh()
    pagina._select_supplier(proveedor.id)
    pagina.compensation_table.selectRow(0)

    monkeypatch.setattr(
        "app.ui.supplier_ledger.QInputDialog.getText",
        staticmethod(lambda *args, **kwargs: ("Mal compensado", True)),
    )
    anulada = pagina.annul_selected_compensation()

    assert anulada is not None
    assert not anulada.is_active
    assert SupplierLedgerService.document_pending(pagaré) == Decimal("300000.00")
    assert SupplierLedgerService.document_pending(ticket) == Decimal("500000.00")
