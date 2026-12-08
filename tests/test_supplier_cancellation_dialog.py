"""Tests del dialogo de cancelacion de tickets (#1037)."""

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


def _supplier(name="COOP NUEVA ARGENTINA"):
    from app.models.suppliers import Supplier

    return Supplier.create(name=name, normalized_name=name)


def _document(supplier, kind, code, balance, issued):
    from app.models.suppliers import SupplierDocument

    return SupplierDocument.create(
        supplier=supplier,
        kind=kind,
        source_key=f"femagfab:{kind}:{code}",
        source_code=code,
        issued_at=issued,
        amount=Decimal(balance),
        balance=Decimal(balance),
        source_hash="x",
    )


def _open():
    from app.services.supplier_ledger_service import SupplierLedgerService

    SupplierLedgerService("admin").open_ledger_from_imports()


@pytest.fixture()
def datos(db):
    from app.models.suppliers import SupplierDocument
    from app.services.supplier_position_service import (
        SupplierPositionFilters,
        SupplierPositionService,
    )

    supplier = _supplier()
    T, P = SupplierDocument.KIND_TICKET, SupplierDocument.KIND_PROMISSORY_NOTE
    _document(supplier, T, "T1", "1000.00", date(2026, 5, 1))
    _document(supplier, T, "T2", "500.00", date(2026, 5, 2))
    _document(supplier, P, "P1", "800.00", date(2026, 4, 1))
    _open()
    rows = SupplierPositionService().documents(
        SupplierPositionFilters(supplier_id=supplier.id)
    )
    notes = [row for row in rows if row.kind == P]
    tickets = [row for row in rows if row.kind == T]
    return supplier, notes, tickets


def _check_ticket(dialog, index):
    from PyQt5.QtCore import Qt

    dialog.tickets_table.item(index, 0).setCheckState(Qt.Checked)


def test_la_grilla_muestra_pagares_y_tickets(datos):
    from app.ui.supplier_cancellation_dialog import SupplierCancellationDialog

    _app()
    supplier, notes, tickets = datos
    dialog = SupplierCancellationDialog(supplier.name, notes, tickets)

    assert dialog.notes_table.objectName() == "supplierCancellationNotes"
    assert dialog.tickets_table.objectName() == "supplierCancellationTickets"
    assert dialog.notes_table.rowCount() == 1
    assert dialog.tickets_table.rowCount() == 2
    assert dialog.notes_table.item(0, 1).text() == "P1"
    assert dialog.tickets_table.item(0, 2).text() == "T1"
    assert dialog.tickets_table.item(1, 2).text() == "T2"
    assert "Pagarés" in dialog.windowTitle() or "Cancelación" in dialog.windowTitle()


def test_totales_y_aceptar_se_habilitan_con_el_reparto_completo(datos):
    from PyQt5.QtWidgets import QDialogButtonBox

    from app.ui.supplier_cancellation_dialog import SupplierCancellationDialog

    _app()
    supplier, notes, tickets = datos
    dialog = SupplierCancellationDialog(supplier.name, notes, tickets)

    ok = dialog.buttons.button(QDialogButtonBox.Ok)
    assert not ok.isEnabled()

    _check_ticket(dialog, 0)
    _check_ticket(dialog, 1)
    dialog._note_spins[0].setValue(300)

    assert "1.500,00" in dialog.tickets_label.text()
    assert "300,00" in dialog.documents_label.text()
    assert "1.200,00" in dialog.pagar_label.text()

    dialog.discount_input.setValue(200)
    assert "1.000,00" in dialog.total_cash_label.text()

    dialog.caja_1_input.setValue(600)
    assert not ok.isEnabled()
    assert "Faltan distribuir" in dialog.status_label.text()

    dialog.caja_2_input.setValue(400)
    assert ok.isEnabled()
    assert "Listo" in dialog.status_label.text()

    datos_salida = dialog.values()
    assert len(datos_salida["tickets"]) == 2
    assert len(datos_salida["notes"]) == 1
    assert datos_salida["notes"][0].amount == Decimal("300.00")
    assert datos_salida["discount"] == Decimal("200.00")
    assert datos_salida["cajas"].caja_1 == Decimal("600.00")
    assert datos_salida["cajas"].caja_2 == Decimal("400.00")
    assert datos_salida["cajas"].otros == Decimal("0.00")
    assert datos_salida["cancellation_date"] == date.today()


def test_los_botones_compensar_llenan_la_caja_que_falta(datos):
    from app.ui.supplier_cancellation_dialog import SupplierCancellationDialog

    _app()
    supplier, notes, tickets = datos
    dialog = SupplierCancellationDialog(supplier.name, notes, tickets)

    _check_ticket(dialog, 0)
    _check_ticket(dialog, 1)
    dialog._note_spins[0].setValue(300)
    dialog.discount_input.setValue(100)
    # Total a pagar en cajas: 1500 - 300 - 100 = 1100.
    dialog.caja_1_input.setValue(100)

    dialog.compensate_caja_2.click()
    assert dialog.caja_2_input.value() == 1000.0
    assert "Listo" in dialog.status_label.text()

    # Si esa caja se vacia, el boton de Otros llena lo que falta.
    dialog.caja_2_input.setValue(0)
    dialog.compensate_otros.click()
    assert dialog.otros_input.value() == 1000.0
    assert dialog.caja_2_input.value() == 0.0


def test_una_aplicacion_que_cubre_todo_acepta_sin_cajas(datos):
    from PyQt5.QtWidgets import QDialogButtonBox

    from app.ui.supplier_cancellation_dialog import SupplierCancellationDialog

    _app()
    supplier, notes, tickets = datos
    dialog = SupplierCancellationDialog(supplier.name, notes, tickets)

    # Se cancela solo el ticket chico (500) y el pagaré lo cubre entero.
    _check_ticket(dialog, 1)
    dialog._note_spins[0].setValue(500)

    assert dialog.pagar_label.text() == "$ 0,00"
    assert dialog.buttons.button(QDialogButtonBox.Ok).isEnabled()
    valores = dialog.values()
    assert valores["discount"] == Decimal("0.00")
    assert valores["cajas"].total == Decimal("0.00")


def test_sin_ticket_seleccionado_no_se_puede_aceptar(datos):
    from PyQt5.QtWidgets import QDialogButtonBox

    from app.ui.supplier_cancellation_dialog import SupplierCancellationDialog

    _app()
    supplier, notes, tickets = datos
    dialog = SupplierCancellationDialog(supplier.name, notes, tickets)

    dialog.discount_input.setValue(0)
    assert not dialog.buttons.button(QDialogButtonBox.Ok).isEnabled()
    assert "al menos un ticket" in dialog.status_label.text()
    with pytest.raises(ValueError, match="al menos un ticket"):
        dialog.values()


def test_si_sobra_plata_en_las_cajas_avisa_y_no_acepta(datos):
    from PyQt5.QtWidgets import QDialogButtonBox

    from app.ui.supplier_cancellation_dialog import SupplierCancellationDialog

    _app()
    supplier, notes, tickets = datos
    dialog = SupplierCancellationDialog(supplier.name, notes, tickets)

    _check_ticket(dialog, 1)
    dialog.caja_1_input.setValue(400)
    dialog.caja_2_input.setValue(400)

    assert not dialog.buttons.button(QDialogButtonBox.Ok).isEnabled()
    assert "Sobran" in dialog.status_label.text()
