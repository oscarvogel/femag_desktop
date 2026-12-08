"""Tests del dialogo de gasto/ingreso de tesoreria (#1042)."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import date
from decimal import Decimal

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
    from app.ui.treasury_movement_dialog import TreasuryMovementDialog

    return TreasuryMovementDialog(**kwargs)


def _cuenta(nombre="Caja 1", **extra):
    return _servicio().create_account(
        name=nombre,
        kind=extra.pop("kind", "caja"),
        opening_balance=extra.pop("opening_balance", "100.00"),
        opening_date=extra.pop("opening_date", date(2026, 1, 1)),
        **extra,
    )


def test_registra_un_gasto_y_baja_el_saldo(db):
    from PyQt5.QtCore import QDate
    from PyQt5.QtWidgets import QDialog

    from app.models.treasury import CashMovement

    _app()
    cuenta = _cuenta(opening_balance="1000.00")
    service = _servicio("maria")
    dialog = _dialog(
        accounts=[cuenta],
        save_callback=lambda values: service.register_movement(**values),
    )

    dialog.date_input.setDate(QDate(2026, 1, 10))
    dialog.direction_combo.setCurrentIndex(
        dialog.direction_combo.findData(CashMovement.DIRECTION_OUT)
    )
    dialog.amount_input.setValue(150.25)
    dialog.concept_input.setText("  Pago de luz  ")
    dialog.detail_input.setPlainText("  Factura 123  ")
    assert dialog.values()["source"] == CashMovement.SOURCE_EXPENSE
    dialog.accept()

    assert dialog.result() == QDialog.Accepted
    movimiento = dialog.saved_movement
    assert movimiento is not None
    assert movimiento.account_id == cuenta.id
    assert movimiento.movement_date == date(2026, 1, 10)
    assert movimiento.direction == CashMovement.DIRECTION_OUT
    assert movimiento.source == CashMovement.SOURCE_EXPENSE
    assert movimiento.amount == Decimal("150.25")
    assert movimiento.concept == "Pago de luz"
    assert movimiento.detail == "Factura 123"
    assert movimiento.created_by == "maria"
    assert service.balance(cuenta, at=date(2026, 2, 1)) == Decimal("849.75")


def test_registra_un_ingreso_y_sube_el_saldo(db):
    from PyQt5.QtCore import QDate
    from PyQt5.QtWidgets import QDialog

    from app.models.treasury import CashMovement

    _app()
    cuenta = _cuenta(opening_balance="100.00")
    service = _servicio()
    dialog = _dialog(
        accounts=[cuenta],
        save_callback=lambda values: service.register_movement(**values),
    )
    dialog.date_input.setDate(QDate(2026, 1, 12))
    dialog.direction_combo.setCurrentIndex(
        dialog.direction_combo.findData(CashMovement.DIRECTION_IN)
    )
    dialog.amount_input.setValue(50.00)
    dialog.concept_input.setText("Cobranza")
    assert dialog.values()["source"] == CashMovement.SOURCE_INCOME

    dialog.accept()

    assert dialog.result() == QDialog.Accepted
    assert dialog.saved_movement.source == CashMovement.SOURCE_INCOME
    assert dialog.saved_movement.direction == CashMovement.DIRECTION_IN
    assert service.balance(cuenta, at=date(2026, 2, 1)) == Decimal("150.00")


def test_el_dialogo_no_tiene_combo_de_origen(db):
    from PyQt5.QtWidgets import QComboBox

    _app()
    cuenta = _cuenta()
    dialog = _dialog(accounts=[cuenta])

    assert not hasattr(dialog, "source_combo")
    assert dialog.findChild(QComboBox, "treasuryMovementSource") is None


def test_values_deriva_el_origen_de_la_direccion(db):
    from app.models.treasury import CashMovement

    _app()
    cuenta = _cuenta()
    dialog = _dialog(accounts=[cuenta])
    dialog.amount_input.setValue(10.00)
    dialog.concept_input.setText("Movimiento")

    dialog.direction_combo.setCurrentIndex(
        dialog.direction_combo.findData(CashMovement.DIRECTION_OUT)
    )
    assert dialog.values()["source"] == CashMovement.SOURCE_EXPENSE

    dialog.direction_combo.setCurrentIndex(
        dialog.direction_combo.findData(CashMovement.DIRECTION_IN)
    )
    assert dialog.values()["source"] == CashMovement.SOURCE_INCOME


def test_solo_ofrece_cuentas_activas(db):
    _app()
    activa = _cuenta("Caja 1")
    inactiva = _cuenta("Caja 2", active=False)
    dialog = _dialog(accounts=[activa, inactiva])

    assert dialog.account_combo.count() == 1
    assert dialog.account_combo.findData(inactiva.id) == -1


def test_concepto_vacio_muestra_error_y_no_registra(db):
    from PyQt5.QtWidgets import QDialog

    from app.models.treasury import CashMovement

    _app()
    cuenta = _cuenta()
    service = _servicio()
    dialog = _dialog(
        accounts=[cuenta],
        save_callback=lambda values: service.register_movement(**values),
    )
    dialog.amount_input.setValue(10.00)
    dialog.concept_input.setText("   ")

    dialog.accept()

    assert dialog.result() != QDialog.Accepted
    assert "concepto" in dialog.error_label.text().lower()
    assert CashMovement.select().count() == 0


def test_importe_cero_muestra_error_y_no_registra(db):
    from PyQt5.QtWidgets import QDialog

    from app.models.treasury import CashMovement

    _app()
    cuenta = _cuenta()
    service = _servicio()
    dialog = _dialog(
        accounts=[cuenta],
        save_callback=lambda values: service.register_movement(**values),
    )
    dialog.amount_input.setValue(0)
    dialog.concept_input.setText("Gasto")

    dialog.accept()

    assert dialog.result() != QDialog.Accepted
    assert "importe" in dialog.error_label.text().lower()
    assert CashMovement.select().count() == 0


def test_fecha_anterior_a_la_apertura_muestra_error_del_servicio(db):
    from PyQt5.QtCore import QDate
    from PyQt5.QtWidgets import QDialog

    from app.models.treasury import CashMovement

    _app()
    cuenta = _cuenta(opening_date=date(2026, 1, 10))
    service = _servicio()
    dialog = _dialog(
        accounts=[cuenta],
        save_callback=lambda values: service.register_movement(**values),
    )
    dialog.date_input.setDate(QDate(2026, 1, 5))
    dialog.amount_input.setValue(10.00)
    dialog.concept_input.setText("Gasto")

    dialog.accept()

    assert dialog.result() != QDialog.Accepted
    assert "apertura" in dialog.error_label.text().lower()
    assert CashMovement.select().count() == 0
