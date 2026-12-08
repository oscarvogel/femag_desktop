"""Tests del dialogo de alta y edicion de cuentas de tesoreria (#1042)."""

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
    from app.ui.treasury_account_dialog import TreasuryAccountDialog

    return TreasuryAccountDialog(**kwargs)


def _cuenta(nombre="Caja 1", **extra):
    return _servicio().create_account(
        name=nombre,
        kind=extra.pop("kind", "caja"),
        opening_balance=extra.pop("opening_balance", "100.00"),
        opening_date=extra.pop("opening_date", date(2026, 1, 1)),
        **extra,
    )


def test_crea_una_cuenta_con_tipo_apertura_y_notas(db):
    from PyQt5.QtCore import QDate
    from PyQt5.QtWidgets import QDialog

    from app.models.treasury import CashAccount

    _app()
    service = _servicio()
    dialog = _dialog(save_callback=lambda values: service.create_account(**values))

    assert dialog.windowTitle() == "Nueva cuenta"
    assert dialog.currency_input.text() == "ARS"
    assert dialog.active_check.isChecked()
    dialog.name_input.setText("  Banco Galicia  ")
    dialog.kind_combo.setCurrentIndex(
        dialog.kind_combo.findData(CashAccount.KIND_BANK)
    )
    dialog.opening_balance_input.setValue(250.75)
    dialog.opening_date_input.setDate(QDate(2026, 1, 15))
    dialog.notes_input.setPlainText("  Cuenta corriente  ")
    dialog.accept()

    assert dialog.result() == QDialog.Accepted
    cuenta = CashAccount.get(CashAccount.name == "Banco Galicia")
    assert cuenta.kind == CashAccount.KIND_BANK
    assert cuenta.currency == "ARS"
    assert cuenta.opening_balance == Decimal("250.75")
    assert cuenta.opening_date == date(2026, 1, 15)
    assert cuenta.active is True
    assert cuenta.notes == "Cuenta corriente"
    assert dialog.saved_account.id == cuenta.id


def test_nombre_vacio_muestra_error_y_no_cierra(db):
    from PyQt5.QtWidgets import QDialog

    from app.models.treasury import CashAccount

    _app()
    service = _servicio()
    dialog = _dialog(save_callback=lambda values: service.create_account(**values))

    dialog.name_input.setText("   ")
    dialog.accept()

    assert dialog.result() != QDialog.Accepted
    assert "nombre" in dialog.error_label.text().lower()
    assert CashAccount.select().count() == 0


def test_nombre_duplicado_muestra_error_y_no_cierra(db):
    from PyQt5.QtWidgets import QDialog

    from app.models.treasury import CashAccount

    _app()
    _cuenta("Caja 1")
    service = _servicio()
    dialog = _dialog(save_callback=lambda values: service.create_account(**values))

    dialog.name_input.setText(" caja 1 ")
    dialog.accept()

    assert dialog.result() != QDialog.Accepted
    assert "existe" in dialog.error_label.text().lower()
    assert CashAccount.select().count() == 1


def test_edita_nombre_tipo_apertura_y_estado(db):
    from PyQt5.QtCore import QDate
    from PyQt5.QtWidgets import QDialog

    from app.models.treasury import CashAccount

    _app()
    cuenta = _cuenta()
    service = _servicio()
    dialog = _dialog(
        account=cuenta,
        current_balance=Decimal("0.00"),
        has_movements=False,
        save_callback=lambda values: service.update_account(cuenta, **values),
    )

    assert dialog.windowTitle() == "Editar cuenta"
    assert dialog.name_input.text() == "Caja 1"
    assert dialog.opening_balance_input.value() == 100.0

    dialog.name_input.setText("Banco Central")
    dialog.kind_combo.setCurrentIndex(
        dialog.kind_combo.findData(CashAccount.KIND_BANK)
    )
    dialog.opening_balance_input.setValue(320.10)
    dialog.opening_date_input.setDate(QDate(2026, 2, 1))
    dialog.active_check.setChecked(False)
    dialog.notes_input.setPlainText("Cambio de tipo")
    dialog.accept()

    assert dialog.result() == QDialog.Accepted
    cuenta = CashAccount.get_by_id(cuenta.id)
    assert cuenta.name == "Banco Central"
    assert cuenta.kind == CashAccount.KIND_BANK
    assert cuenta.opening_balance == Decimal("320.10")
    assert cuenta.opening_date == date(2026, 2, 1)
    assert cuenta.active is False
    assert cuenta.notes == "Cambio de tipo"


def test_avisa_antes_de_desactivar_una_cuenta_con_saldo(db, monkeypatch):
    from PyQt5.QtWidgets import QDialog, QMessageBox

    from app.models.treasury import CashAccount
    from app.ui import treasury_account_dialog

    _app()
    cuenta = _cuenta()
    service = _servicio()
    respuestas = []

    def preguntar(*_args, **_kwargs):
        respuestas.append(True)
        return QMessageBox.No

    monkeypatch.setattr(treasury_account_dialog.QMessageBox, "question", preguntar)
    dialog = _dialog(
        account=cuenta,
        current_balance=Decimal("150.00"),
        has_movements=False,
        save_callback=lambda values: service.update_account(cuenta, **values),
    )
    dialog.active_check.setChecked(False)
    dialog.accept()

    assert dialog.result() != QDialog.Accepted
    assert respuestas == [True]
    assert CashAccount.get_by_id(cuenta.id).active is True


def test_avisa_antes_de_cambiar_la_apertura_con_movimientos(db, monkeypatch):
    from PyQt5.QtWidgets import QDialog, QMessageBox

    from app.models.treasury import CashAccount
    from app.ui import treasury_account_dialog

    _app()
    cuenta = _cuenta()
    service = _servicio()
    monkeypatch.setattr(
        treasury_account_dialog.QMessageBox,
        "question",
        lambda *_args, **_kwargs: QMessageBox.No,
    )
    dialog = _dialog(
        account=cuenta,
        current_balance=Decimal("100.00"),
        has_movements=True,
        save_callback=lambda values: service.update_account(cuenta, **values),
    )
    dialog.opening_balance_input.setValue(999.00)
    dialog.accept()

    assert dialog.result() != QDialog.Accepted
    assert CashAccount.get_by_id(cuenta.id).opening_balance == Decimal("100.00")


@pytest.mark.parametrize("kind", ["caja", "banco"])
def test_el_tipo_se_guarda_tal_como_lo_define_el_modelo(db, kind):
    from app.models.treasury import CashAccount

    _app()
    service = _servicio()
    dialog = _dialog(save_callback=lambda values: service.create_account(**values))
    dialog.name_input.setText(f"Cuenta {kind}")
    dialog.kind_combo.setCurrentIndex(dialog.kind_combo.findData(kind))
    dialog.accept()

    cuenta = CashAccount.get(CashAccount.name == f"Cuenta {kind}")
    assert cuenta.kind == kind
