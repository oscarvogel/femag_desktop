"""Tests del dialogo de cancelacion de tickets (#1037, #1042)."""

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


def _account(name, kind="caja", *, active=True):
    from app.models.treasury import CashAccount

    return CashAccount.create(
        name=name,
        kind=kind,
        currency="ARS",
        opening_balance=Decimal("0.00"),
        opening_date=date(2026, 1, 1),
        active=active,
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


@pytest.fixture()
def cuentas(db):
    return [
        _account("Caja 1"),
        _account("Caja 2"),
        _account("Banco Galicia", "banco"),
    ]


def _dialog(datos, *, accounts=None, balances=None, current_user="admin"):
    from app.ui.supplier_cancellation_dialog import SupplierCancellationDialog

    _app()
    supplier, notes, tickets = datos
    return SupplierCancellationDialog(
        supplier.name,
        notes,
        tickets,
        accounts=accounts if accounts is not None else cuentas_actuales(),
        balances=balances or {},
        current_user=current_user,
    )


def cuentas_actuales():
    from app.models.treasury import CashAccount

    return list(
        CashAccount.select()
        .where(CashAccount.active == True)  # noqa: E712 - peewee
        .order_by(CashAccount.name)
    )


def _check_ticket(dialog, index):
    from PyQt5.QtCore import Qt

    dialog.tickets_table.item(index, 0).setCheckState(Qt.Checked)


def _row_of(dialog, name):
    return next(
        index for index, account in enumerate(dialog.accounts) if account.name == name
    )


def _set_amount(dialog, name, value):
    dialog._account_spins[_row_of(dialog, name)].setValue(value)


def test_la_grilla_muestra_pagares_tickets_y_cuentas(datos, cuentas):
    dialog = _dialog(datos, accounts=cuentas)

    assert dialog.notes_table.objectName() == "supplierCancellationNotes"
    assert dialog.tickets_table.objectName() == "supplierCancellationTickets"
    assert dialog.accounts_table.objectName() == "supplierCancellationAccounts"
    assert dialog.notes_table.rowCount() == 1
    assert dialog.tickets_table.rowCount() == 2
    assert dialog.notes_table.item(0, 1).text() == "P1"
    assert dialog.tickets_table.item(0, 2).text() == "T1"
    assert dialog.tickets_table.item(1, 2).text() == "T2"

    headers = [
        dialog.accounts_table.horizontalHeaderItem(index).text()
        for index in range(dialog.accounts_table.columnCount())
    ]
    assert headers == ["Cuenta", "Tipo", "Saldo", "Importe", "Compensar"]
    assert dialog.accounts_table.rowCount() == 3
    assert [dialog.accounts_table.item(row, 0).text() for row in range(3)] == [
        "Banco Galicia",
        "Caja 1",
        "Caja 2",
    ]
    assert dialog.accounts_table.item(0, 1).text() == "Banco"
    assert "Pagarés" in dialog.windowTitle() or "Cancelación" in dialog.windowTitle()


def test_las_cuentas_inactivas_no_se_ofrecen(datos):
    dialog = _dialog(
        datos,
        accounts=[_account("Caja 1"), _account("Caja vieja", active=False)],
    )

    assert dialog.accounts_table.rowCount() == 1
    assert dialog.accounts_table.item(0, 0).text() == "Caja 1"


def test_totales_y_aceptar_se_habilitan_con_el_reparto_completo(datos, cuentas):
    from PyQt5.QtWidgets import QDialogButtonBox

    dialog = _dialog(datos, accounts=cuentas)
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

    _set_amount(dialog, "Caja 1", 600)
    assert not ok.isEnabled()
    assert "Faltan distribuir" in dialog.status_label.text()

    _set_amount(dialog, "Banco Galicia", 400)
    assert ok.isEnabled()
    assert "Listo" in dialog.status_label.text()

    datos_salida = dialog.values()
    assert len(datos_salida["tickets"]) == 2
    assert len(datos_salida["notes"]) == 1
    assert datos_salida["notes"][0].amount == Decimal("300.00")
    assert datos_salida["discount"] == Decimal("200.00")
    assert [
        (item.account.name, item.amount) for item in datos_salida["cajas"]
    ] == [
        ("Banco Galicia", Decimal("400.00")),
        ("Caja 1", Decimal("600.00")),
    ]
    assert datos_salida["cancellation_date"] == date.today()


def test_el_boton_compensar_llena_la_cuenta_que_falta(datos, cuentas):
    dialog = _dialog(datos, accounts=cuentas)

    _check_ticket(dialog, 0)
    _check_ticket(dialog, 1)
    dialog._note_spins[0].setValue(300)
    dialog.discount_input.setValue(100)
    # Total a pagar en cuentas: 1500 - 300 - 100 = 1100.
    _set_amount(dialog, "Caja 1", 100)

    dialog._account_buttons[_row_of(dialog, "Caja 2")].click()
    assert dialog._account_spins[_row_of(dialog, "Caja 2")].value() == 1000.0
    assert "Listo" in dialog.status_label.text()

    # Si esa cuenta se vacia, el Compensar del banco llena lo que falta.
    _set_amount(dialog, "Caja 2", 0)
    dialog._account_buttons[_row_of(dialog, "Banco Galicia")].click()
    assert (
        dialog._account_spins[_row_of(dialog, "Banco Galicia")].value() == 1000.0
    )
    assert dialog._account_spins[_row_of(dialog, "Caja 2")].value() == 0.0


def test_una_aplicacion_que_cubre_todo_acepta_sin_cuentas(datos):
    from PyQt5.QtWidgets import QDialogButtonBox

    dialog = _dialog(datos, accounts=[], current_user="admin")

    # Se cancela solo el ticket chico (500) y el pagaré lo cubre entero.
    _check_ticket(dialog, 1)
    dialog._note_spins[0].setValue(500)

    assert dialog.pagar_label.text() == "$ 0,00"
    assert dialog.buttons.button(QDialogButtonBox.Ok).isEnabled()
    valores = dialog.values()
    assert valores["discount"] == Decimal("0.00")
    assert valores["cajas"] == []


def test_sin_ticket_seleccionado_no_se_puede_aceptar(datos, cuentas):
    from PyQt5.QtWidgets import QDialogButtonBox

    dialog = _dialog(datos, accounts=cuentas)

    dialog.discount_input.setValue(0)
    assert not dialog.buttons.button(QDialogButtonBox.Ok).isEnabled()
    assert "al menos un ticket" in dialog.status_label.text()
    with pytest.raises(ValueError, match="al menos un ticket"):
        dialog.values()


def test_si_sobra_plata_en_las_cuentas_avisa_y_no_acepta(datos, cuentas):
    from PyQt5.QtWidgets import QDialogButtonBox

    dialog = _dialog(datos, accounts=cuentas)

    _check_ticket(dialog, 1)
    _set_amount(dialog, "Caja 1", 400)
    _set_amount(dialog, "Caja 2", 400)

    assert not dialog.buttons.button(QDialogButtonBox.Ok).isEnabled()
    assert "Sobran" in dialog.status_label.text()


def test_sin_cuentas_avisa_y_ofrece_las_iniciales(datos):
    from PyQt5.QtWidgets import QDialogButtonBox

    dialog = _dialog(datos, accounts=[], current_user="admin")
    _check_ticket(dialog, 0)

    assert not dialog.account_notice.isHidden()
    assert "Tesorería" in dialog.account_notice.text()
    assert "No hay cuentas" in dialog.status_label.text()
    assert not dialog.buttons.button(QDialogButtonBox.Ok).isEnabled()

    dialog.seed_accounts_button.click()

    assert dialog.accounts_table.rowCount() == 3
    assert [dialog.accounts_table.item(row, 0).text() for row in range(3)] == [
        "Caja 1",
        "Caja 2",
        "Otros/Cheques",
    ]
    assert dialog.account_notice.isHidden()
