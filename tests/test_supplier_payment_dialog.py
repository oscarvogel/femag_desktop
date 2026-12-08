"""Tests del dialogo "Registrar pago": eleccion de la cuenta de tesoreria (#1042)."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import date
from decimal import Decimal

import pytest

from app.models.suppliers import SupplierPayment
from app.models.treasury import CashAccount
from app.services.supplier_position_service import SupplierDocumentRow
from app.ui.supplier_payment_dialog import SupplierPaymentDialog

_QT_APP = None


def _app():
    # La referencia se guarda: si el QApplication se libera, el primer widget
    # que se cree aborta el proceso.
    global _QT_APP
    from PyQt5.QtWidgets import QApplication

    _QT_APP = QApplication.instance() or QApplication([])
    return _QT_APP


def _row(code="000000044143", pending="1000.00"):
    return SupplierDocumentRow(
        document_id=1,
        supplier_id=1,
        kind="ticket",
        kind_label="Ticket",
        code=code,
        issued_at=date(2026, 6, 1),
        date_inferred=False,
        amount=Decimal(pending),
        imported_balance=Decimal(pending),
        paid=Decimal("0.00"),
        pending=Decimal(pending),
    )


def _cuenta(name, kind, balance="0.00"):
    return CashAccount.create(
        name=name,
        kind=kind,
        currency="ARS",
        opening_balance=Decimal(balance),
        opening_date=date(2026, 1, 1),
        active=True,
    )


def _elegir_medio(dialog, method):
    combo = dialog.method_combo
    combo.setCurrentIndex(combo.findData(method))


def _cuentas(combo):
    return [combo.itemData(index) for index in range(combo.count())]


@pytest.fixture()
def cuentas(db):
    _app()
    return {
        "caja": _cuenta("Caja 1", CashAccount.KIND_CASH, balance="3496650.13"),
        "banco": _cuenta("Banco Galicia", CashAccount.KIND_BANK),
    }


def test_el_combo_de_cuenta_filtra_segun_el_medio_de_pago(cuentas):
    dialog = SupplierPaymentDialog(
        "COOP NUEVA ARGENTINA",
        [_row()],
        accounts=[cuentas["caja"], cuentas["banco"]],
    )
    combo = dialog.cash_account_combo
    assert combo.objectName() == "supplierPaymentCashAccount"

    # El medio inicial es transferencia: solo cuentas bancarias.
    assert _cuentas(combo) == [cuentas["banco"].id]

    _elegir_medio(dialog, SupplierPayment.METHOD_CASH)
    assert _cuentas(combo) == [cuentas["caja"].id]

    _elegir_medio(dialog, SupplierPayment.METHOD_CHECK)
    assert _cuentas(combo) == [cuentas["banco"].id]

    _elegir_medio(dialog, SupplierPayment.METHOD_OTHER)
    assert _cuentas(combo) == [cuentas["caja"].id, cuentas["banco"].id]


def test_muestra_el_saldo_junto_al_nombre_de_la_cuenta(cuentas):
    dialog = SupplierPaymentDialog(
        "COOP NUEVA ARGENTINA",
        [_row()],
        accounts=[cuentas["caja"], cuentas["banco"]],
        balances={cuentas["caja"].id: Decimal("3496650.13")},
    )
    _elegir_medio(dialog, SupplierPayment.METHOD_CASH)

    assert (
        dialog.cash_account_combo.currentText()
        == "Caja 1 — $ 3.496.650,13"
    )


def test_conserva_la_cuenta_elegida_si_sigue_siendo_valida(cuentas):
    dialog = SupplierPaymentDialog(
        "COOP NUEVA ARGENTINA",
        [_row()],
        accounts=[cuentas["caja"], cuentas["banco"]],
    )
    combo = dialog.cash_account_combo

    _elegir_medio(dialog, SupplierPayment.METHOD_TRANSFER)
    assert combo.currentData() == cuentas["banco"].id

    _elegir_medio(dialog, SupplierPayment.METHOD_OTHER)
    assert combo.currentData() == cuentas["banco"].id


def test_sin_cuentas_deshabilita_el_registro_y_avisa(db):
    _app()
    dialog = SupplierPaymentDialog("COOP NUEVA ARGENTINA", [_row()], accounts=[])
    dialog.set_allocation(0, 100)

    assert dialog.cash_account() is None
    assert not dialog.buttons.button(dialog.buttons.Save).isEnabled()
    assert not dialog.account_notice.isHidden()
    assert "No hay cuentas" in dialog.account_notice.text()


def test_sin_cuentas_para_ese_medio_tambien_deshabilita(db):
    _app()
    solo_caja = _cuenta("Caja 1", CashAccount.KIND_CASH)
    dialog = SupplierPaymentDialog(
        "COOP NUEVA ARGENTINA", [_row()], accounts=[solo_caja]
    )
    dialog.set_allocation(0, 100)

    # Transferencia no tiene banco: aunque haya una caja, no se puede pagar.
    assert dialog.cash_account() is None
    assert not dialog.buttons.button(dialog.buttons.Save).isEnabled()
    assert "transferencia" in dialog.account_notice.text()


def test_cash_account_devuelve_la_cuenta_elegida(cuentas):
    dialog = SupplierPaymentDialog(
        "COOP NUEVA ARGENTINA",
        [_row()],
        accounts=[cuentas["caja"], cuentas["banco"]],
    )
    _elegir_medio(dialog, SupplierPayment.METHOD_CASH)

    assert dialog.cash_account().id == cuentas["caja"].id


def test_sin_cablear_cuentas_mantiene_el_comportamiento_anterior(db):
    _app()
    dialog = SupplierPaymentDialog("COOP NUEVA ARGENTINA", [_row()])
    dialog.set_allocation(0, 100)

    assert dialog.cash_account() is None
    assert dialog.buttons.button(dialog.buttons.Save).isEnabled()
