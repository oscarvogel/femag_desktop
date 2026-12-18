"""El CUIT del chofer se puede cargar, corregir y quitar desde el ABM.

Cristina reporto (18/12/2026) que un chofer tenia el CUIT erroneo, que la
ficha lo mostraba asi al verificar los datos y que ninguna pantalla le
permitia corregirlo: el ABM de choferes solo editaba el Documento, mientras
que el CUIT solo lo traia la importacion legacy. Como el remito y el F150
toman el CUIT del maestro antes que el Documento, el dato malo quedaba
congelado en cada remito nuevo.

Estos tests cubren el alta con CUIT, la correccion de un CUIT cargado y la
limpieza del campo (vacio vuelve a NULL, sin tocar el Documento).
"""

from app.models.masters import Carrier, Driver
from app.services.remittance_service import RemittanceService

CUIT_ERRONEO = "23228404659"
CUIT_CORRECTO = "20371600788"
DOCUMENTO = "20-37.160.078 - 8"


def _set_carrier(dialog, carrier):
    from PyQt5.QtWidgets import QComboBox

    combo = dialog.findChild(QComboBox, "driverCarrierInput")
    combo.setCurrentIndex(combo.findData(carrier.id))


def test_abm_chofer_guarda_y_relee_el_cuit(db):
    from PyQt5.QtWidgets import QApplication, QLineEdit, QPushButton

    from app.ui.master_abm import DriverEntryDialog

    app = QApplication.instance() or QApplication([])
    carrier = Carrier.create(name="Transporte Cuit Alta")

    dialog = DriverEntryDialog(current_user="admin")
    _set_carrier(dialog, carrier)
    dialog.findChild(QLineEdit, "driverNameInput").setText("Chofer Cuit Alta")
    dialog.findChild(QLineEdit, "driverCuitInput").setText(CUIT_CORRECTO)
    dialog.findChild(QLineEdit, "driverDocumentInput").setText(DOCUMENTO)
    dialog.findChild(QPushButton, "saveDriverButton").click()

    driver = Driver.get(Driver.name == "Chofer Cuit Alta")
    assert driver.cuit == CUIT_CORRECTO
    assert driver.document == DOCUMENTO

    # Al editar de nuevo, el CUIT vuelve cargado en su celda.
    edit = DriverEntryDialog(current_user="admin", record_id=driver.id)
    assert edit.findChild(QLineEdit, "driverCuitInput").text() == CUIT_CORRECTO


def test_abm_chofer_permite_corregir_un_cuit_erroneo(db):
    """El caso reportado: el CUIT estaba mal y no habia donde corregirlo."""
    from PyQt5.QtWidgets import QApplication, QLineEdit, QPushButton

    from app.ui.master_abm import DriverEntryDialog

    app = QApplication.instance() or QApplication([])
    carrier = Carrier.create(name="Transporte Cuit Erroneo")
    driver = Driver.create(
        name="Chofer Cuit Erroneo",
        carrier=carrier,
        cuit=CUIT_ERRONEO,
        document=DOCUMENTO,
    )

    edit = DriverEntryDialog(current_user="admin", record_id=driver.id)
    cuit_input = edit.findChild(QLineEdit, "driverCuitInput")
    assert cuit_input.text() == CUIT_ERRONEO
    cuit_input.setText(CUIT_CORRECTO)
    edit.findChild(QPushButton, "saveDriverButton").click()

    driver = Driver.get_by_id(driver.id)
    assert driver.cuit == CUIT_CORRECTO
    assert driver.document == DOCUMENTO


def test_abm_chofer_permite_quitar_el_cuit(db):
    """Vaciar la celda guarda NULL y el remito vuelve al Documento."""
    from PyQt5.QtWidgets import QApplication, QLineEdit, QPushButton

    from app.ui.master_abm import DriverEntryDialog

    app = QApplication.instance() or QApplication([])
    carrier = Carrier.create(name="Transporte Cuit Vacio")
    driver = Driver.create(
        name="Chofer Cuit Vacio",
        carrier=carrier,
        cuit=CUIT_ERRONEO,
        document=DOCUMENTO,
    )

    edit = DriverEntryDialog(current_user="admin", record_id=driver.id)
    edit.findChild(QLineEdit, "driverCuitInput").clear()
    edit.findChild(QPushButton, "saveDriverButton").click()

    driver = Driver.get_by_id(driver.id)
    assert driver.cuit is None
    assert driver.document == DOCUMENTO
    # El snapshot del remito cae al Documento, que es el dato correcto.
    assert RemittanceService._driver_snapshot_document(driver) == DOCUMENTO
