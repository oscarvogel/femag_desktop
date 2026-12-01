from PyQt5.QtCore import QDate
from PyQt5.QtWidgets import QApplication, QDateEdit, QLabel

from app.ui.date_limits import DISABLED_DAY_COLOR, limit_to_today


def test_future_days_look_disabled_and_the_limit_is_explained():
    app = QApplication.instance() or QApplication([])
    today = QDate.currentDate()
    field = QDateEdit(today)
    field.setObjectName("fecha")
    field.setCalendarPopup(True)
    hint = limit_to_today(field, "recibo")
    calendar = field.calendarWidget()

    assert field.maximumDate() == today
    for offset in (1, 20, 42):
        day = calendar.dateTextFormat(today.addDays(offset))
        assert day.foreground().color().name() == DISABLED_DAY_COLOR
        assert day.fontStrikeOut()
    for offset in (0, -1, -20):
        assert not calendar.dateTextFormat(today.addDays(offset)).fontStrikeOut()
    assert today.toString("dd/MM/yyyy") in hint.text()
    assert "posterior a hoy" in hint.text()
    assert field.toolTip() == hint.text()
    assert app is not None


def test_payment_dialog_shows_the_limit(db):
    from app.ui.customer_payment_dialog import ClientPaymentDialog

    app = QApplication.instance() or QApplication([])
    dialog = ClientPaymentDialog(current_user="admin")
    hint = dialog.findChild(QLabel, "clientPaymentDateInputHint")
    assert hint is not None and "recibo" in hint.text()
    dialog.close()
    assert app is not None
