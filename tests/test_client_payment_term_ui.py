import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _client_dialog(record_id=None):
    """Abre el dialogo real de Cliente (con la extension de plazo instalada).

    El dialogo se muestra porque sin ventana activa Qt no entrega el foco y
    los tests de edicion no podrian ejercitar el foco del campo.
    """
    from PyQt5.QtWidgets import QApplication

    from app.ui.master_abm import ClientEntryDialog

    app = QApplication.instance() or QApplication([])
    dialog = ClientEntryDialog(current_user="issue1016", record_id=record_id)
    dialog.show()
    app.processEvents()
    return app, dialog


def _payment_term(dialog):
    from PyQt5.QtWidgets import QSpinBox

    return dialog.findChild(QSpinBox, "clientPaymentTermDaysInput")


def _pending_dispatch_limit(dialog):
    from PyQt5.QtWidgets import QSpinBox

    return dialog.findChild(QSpinBox, "clientPendingDispatchLimitInput")


def test_client_editor_creates_payment_term_days(db):
    from PyQt5.QtWidgets import QApplication, QLineEdit, QPushButton, QSpinBox

    from app.models.masters import Client
    from app.ui.master_abm import ClientEntryDialog

    app = QApplication.instance() or QApplication([])
    dialog = ClientEntryDialog(current_user="issue256")
    dialog.findChild(QLineEdit, "clientNameInput").setText("Cliente plazo UI")
    dialog.findChild(QLineEdit, "clientCuitInput").setText("30700000256")
    dialog.findChild(QLineEdit, "clientIvaInput").setText("RI")
    term = dialog.findChild(QSpinBox, "clientPaymentTermDaysInput")

    assert term is not None
    assert term.minimum() == 0
    assert term.value() == 0

    term.setValue(15)
    dialog.findChild(QPushButton, "saveClientButton").click()
    app.processEvents()

    client = Client.get(Client.cuit == "30700000256")
    assert client.dias_plazo_pago == 15


def test_client_editor_loads_and_updates_payment_term_days(db):
    from PyQt5.QtWidgets import QApplication, QPushButton, QSpinBox

    from app.models.masters import Client
    from app.ui.master_abm import ClientEntryDialog

    app = QApplication.instance() or QApplication([])
    client = Client.create(
        name="Cliente edición plazo",
        cuit="30700010256",
        iva_condition="RI",
        dias_plazo_pago=7,
    )

    dialog = ClientEntryDialog(current_user="issue256", record_id=client.id)
    term = dialog.findChild(QSpinBox, "clientPaymentTermDaysInput")
    assert term is not None
    assert term.value() == 7

    term.setValue(30)
    dialog.findChild(QPushButton, "saveClientButton").click()
    app.processEvents()

    assert Client.get_by_id(client.id).dias_plazo_pago == 30


def test_client_editor_payment_term_selects_its_text_on_focus(db):
    """El operador no tiene que seleccionar el texto a mano para escribir."""
    from app.ui.special_value_spinbox import SpecialValueSpinBox

    app, dialog = _client_dialog()
    term = _payment_term(dialog)

    assert isinstance(term, SpecialValueSpinBox)
    assert term.lineEdit().text() == "Contado"

    term.setFocus()
    app.processEvents()

    assert term.lineEdit().selectedText() == "Contado"
    dialog.close()


def test_client_editor_payment_term_accepts_typed_days(db):
    """Escribir el numero encima de 'Contado' reemplaza el valor."""
    from PyQt5.QtTest import QTest

    app, dialog = _client_dialog()
    term = _payment_term(dialog)

    term.setFocus()
    app.processEvents()
    QTest.keyClicks(term.lineEdit(), "45")

    assert term.value() == 45
    dialog.close()


def test_client_editor_payment_term_click_selects_text_so_typing_replaces(db):
    from PyQt5.QtCore import QPoint, Qt
    from PyQt5.QtTest import QTest

    app, dialog = _client_dialog()
    term = _payment_term(dialog)
    term.setValue(30)
    dialog.show()
    app.processEvents()

    QTest.mouseClick(term.lineEdit(), Qt.LeftButton, pos=QPoint(5, 5))
    app.processEvents()
    assert term.lineEdit().selectedText() == "30 dias"

    QTest.keyClicks(term.lineEdit(), "60")
    assert term.value() == 60
    dialog.close()


def test_client_editor_clearing_payment_term_returns_to_contado(db):
    """Borrar el contenido devuelve el campo a 'Contado' (0 dias)."""
    from PyQt5.QtCore import Qt
    from PyQt5.QtTest import QTest

    app, dialog = _client_dialog()
    term = _payment_term(dialog)
    term.setValue(30)

    term.setFocus()
    app.processEvents()
    QTest.keyClick(term.lineEdit(), Qt.Key_Delete)

    assert term.value() == 0
    assert term.lineEdit().text() == "Contado"
    dialog.close()


def test_client_editor_clearing_pending_dispatch_limit_returns_to_sin_limite(db):
    from PyQt5.QtCore import Qt
    from PyQt5.QtTest import QTest

    app, dialog = _client_dialog()
    limit = _pending_dispatch_limit(dialog)
    limit.setValue(7)

    limit.setFocus()
    app.processEvents()
    QTest.keyClick(limit.lineEdit(), Qt.Key_Delete)

    assert limit.value() == 0
    assert limit.lineEdit().text() == "Sin limite"
    dialog.close()


def test_client_editor_keeps_any_payment_term_days(db):
    """El plazo sigue siendo un entero libre: no hay catalogo cerrado."""
    from PyQt5.QtWidgets import QPushButton

    from app.models.masters import Client

    client = Client.create(
        name="Cliente plazo libre",
        cuit="30700020256",
        iva_condition="RI",
        dias_plazo_pago=7,
    )
    app, dialog = _client_dialog(record_id=client.id)
    term = _payment_term(dialog)

    assert term.value() == 7

    term.setValue(45)
    dialog.findChild(QPushButton, "saveClientButton").click()
    app.processEvents()

    assert Client.get_by_id(client.id).dias_plazo_pago == 45
    dialog.close()
