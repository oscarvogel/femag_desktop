"""Tests del dialogo de transferencia entre cuentas (#1042)."""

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


def _servicio(user="admin"):
    from app.services.treasury_service import TreasuryService

    return TreasuryService(user)


def _dialog(**kwargs):
    from app.ui.treasury_transfer_dialog import TreasuryTransferDialog

    return TreasuryTransferDialog(**kwargs)


def _cuenta(nombre="Caja 1", **extra):
    return _servicio().create_account(
        name=nombre,
        kind=extra.pop("kind", "caja"),
        opening_balance=extra.pop("opening_balance", "100.00"),
        opening_date=extra.pop("opening_date", date(2026, 1, 1)),
        **extra,
    )


def test_crea_la_transferencia_y_mueve_las_dos_cuentas(db):
    from PyQt5.QtCore import QDate
    from PyQt5.QtWidgets import QDialog

    from app.models.treasury import CashTransfer

    _app()
    caja = _cuenta("Caja 1", opening_balance="1000.00")
    banco = _cuenta("Banco", kind="banco", opening_balance="500.00")
    service = _servicio()
    dialog = _dialog(
        accounts=[caja, banco],
        balances=service.balances(),
        save_callback=lambda values: service.register_transfer(**values),
    )

    dialog.from_combo.setCurrentIndex(dialog.from_combo.findData(caja.id))
    dialog.to_combo.setCurrentIndex(dialog.to_combo.findData(banco.id))
    dialog.amount_input.setValue(300.00)
    dialog.date_input.setDate(QDate(2026, 1, 10))
    dialog.concept_input.setText("  Depósito en banco  ")
    dialog.detail_input.setPlainText("  Cierre de caja  ")
    dialog.accept()

    assert dialog.result() == QDialog.Accepted
    transferencia = dialog.saved_transfer
    assert transferencia is not None
    assert CashTransfer.select().count() == 1
    assert transferencia.from_account_id == caja.id
    assert transferencia.to_account_id == banco.id
    assert transferencia.amount == Decimal("300.00")
    assert transferencia.concept == "Depósito en banco"
    assert transferencia.detail == "Cierre de caja"
    assert service.balance(caja, at=date(2026, 2, 1)) == Decimal("700.00")
    assert service.balance(banco, at=date(2026, 2, 1)) == Decimal("800.00")


def test_la_misma_cuenta_en_origen_y_destino_muestra_error_y_no_cierra(db):
    from PyQt5.QtWidgets import QDialog

    from app.models.treasury import CashTransfer

    _app()
    caja = _cuenta("Caja 1")
    banco = _cuenta("Banco", kind="banco")
    service = _servicio()
    dialog = _dialog(
        accounts=[caja, banco],
        save_callback=lambda values: service.register_transfer(**values),
    )
    dialog.from_combo.setCurrentIndex(dialog.from_combo.findData(caja.id))
    dialog.to_combo.setCurrentIndex(dialog.to_combo.findData(caja.id))
    dialog.amount_input.setValue(10.00)
    dialog.concept_input.setText("Depósito")

    dialog.accept()

    assert dialog.result() != QDialog.Accepted
    assert "distintas" in dialog.error_label.text().lower()
    assert CashTransfer.select().count() == 0


def test_no_ofrece_cuentas_inactivas(db):
    _app()
    activa = _cuenta("Caja 1")
    inactiva = _cuenta("Caja 2", active=False)
    dialog = _dialog(accounts=[activa, inactiva])

    assert dialog.from_combo.count() == 1
    assert dialog.to_combo.count() == 1
    assert dialog.from_combo.findData(inactiva.id) == -1
    assert dialog.to_combo.findData(inactiva.id) == -1


def test_importe_cero_muestra_error_y_no_registra(db):
    from PyQt5.QtWidgets import QDialog

    from app.models.treasury import CashTransfer

    _app()
    caja = _cuenta("Caja 1")
    banco = _cuenta("Banco", kind="banco")
    service = _servicio()
    dialog = _dialog(
        accounts=[caja, banco],
        save_callback=lambda values: service.register_transfer(**values),
    )
    dialog.amount_input.setValue(0)
    dialog.concept_input.setText("Depósito")

    dialog.accept()

    assert dialog.result() != QDialog.Accepted
    assert "importe" in dialog.error_label.text().lower()
    assert CashTransfer.select().count() == 0


def test_concepto_vacio_muestra_error_y_no_registra(db):
    from PyQt5.QtWidgets import QDialog

    from app.models.treasury import CashTransfer

    _app()
    caja = _cuenta("Caja 1")
    banco = _cuenta("Banco", kind="banco")
    service = _servicio()
    dialog = _dialog(
        accounts=[caja, banco],
        save_callback=lambda values: service.register_transfer(**values),
    )
    dialog.amount_input.setValue(10.00)
    dialog.concept_input.setText("   ")

    dialog.accept()

    assert dialog.result() != QDialog.Accepted
    assert "concepto" in dialog.error_label.text().lower()
    assert CashTransfer.select().count() == 0


def test_muestra_el_saldo_de_cada_cuenta(db):
    _app()
    caja = _cuenta("Caja 1", opening_balance="1000.00")
    banco = _cuenta("Banco", kind="banco", opening_balance="250.50")
    service = _servicio()
    dialog = _dialog(accounts=[caja, banco], balances=service.balances())

    dialog.from_combo.setCurrentIndex(dialog.from_combo.findData(caja.id))
    dialog.to_combo.setCurrentIndex(dialog.to_combo.findData(banco.id))

    assert dialog.from_balance_label.text() == "$ 1.000,00"
    assert dialog.to_balance_label.text() == "$ 250,50"


def test_sin_cuentas_no_hay_nada_para_elegir(db):
    from PyQt5.QtWidgets import QDialog

    _app()
    service = _servicio()
    dialog = _dialog(
        accounts=[],
        save_callback=lambda values: service.register_transfer(**values),
    )
    dialog.amount_input.setValue(10.00)
    dialog.concept_input.setText("Depósito")

    dialog.accept()

    assert dialog.result() != QDialog.Accepted
    assert "cuenta" in dialog.error_label.text().lower()
