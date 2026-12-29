from pathlib import Path


def test_remittance_page_exposes_operational_actions(db, tmp_path):
    from PyQt5.QtWidgets import QApplication, QPushButton

    from app.ui.remittances import RemittancesPage

    app = QApplication.instance() or QApplication([])
    page = RemittancesPage(current_user="ui_remittances", output_dir=tmp_path)
    app.processEvents()

    for object_name in (
        "newRemittanceButton",
        "newRemittanceFromOrderButton",
        "editRemittanceButton",
        "issueRemittanceButton",
        "previewRemittanceButton",
        "printRemittanceButton",
        "annulRemittanceButton",
        "remittanceCalibrationButton",
    ):
        button = page.findChild(QPushButton, object_name)
        assert button is not None
        assert button.isEnabled()

    assert page.table.columnCount() == 7


def _f150_ready_draft(current_user: str):
    """Remito en borrador con todos los datos que exige el F150."""
    from datetime import date
    from decimal import Decimal

    from app.models.dgr import DgrCountry, DgrLocality
    from app.models.masters import Carrier, Client, ClientAddress, Driver, Product, Truck
    from app.models.system import AppParameter
    from app.services.remittance_service import RemittanceService

    country = DgrCountry.create(legacy_id=200, name="ARGENTINA", abbr="ARG")
    locality = DgrLocality.create(
        code="0061",
        name="PUERTO RICO",
        dgr_id=61,
        dgr_code=61,
        department_code=10,
        province_code=14,
        country=country,
    )
    AppParameter.create(key="f150.origin", value='{"locality_code": "0002"}')
    client = Client.create(name="Cliente F150", cuit="30712345678", iva_condition="RI")
    address = ClientAddress.create(
        client=client,
        address_type="entrega",
        province="Misiones",
        city="Posadas",
        address="Ruta 12 km 8",
        locality=locality,
    )
    carrier = Carrier.create(
        name="Transporte F150",
        cuit="30777777770",
        codigo="0001",
        tipo="DIR",
        locality=locality,
        address="Ruta 12 km 8",
    )
    truck = Truck.create(
        domain="AB123CD",
        trailer_domain="AC456EF",
        carrier=carrier,
        chassis_type="1",
        trailer_type="1",
    )
    driver = Driver.create(
        name="Chofer F150",
        carrier=carrier,
        usual_truck=truck,
        cuit="20123456789",
        document="12345678",
        locality=locality,
        address="Posadas",
    )
    product = Product.create(
        codigo="ALM",
        name="Almidon F150",
        unit="KG",
        precio_neto_base=12.5,
        rh1="2",
        rh2="2",
        rh3="19",
        rh4="0",
        unidad_dgr="KG",
    )
    return RemittanceService(current_user).create_manual(
        client=client,
        delivery_address=address,
        carrier=carrier,
        truck=truck,
        driver=driver,
        physical_point_of_sale="0001",
        physical_number="1068",
        remittance_date=date(2026, 8, 23),
        items=[{"product": product, "quantity": Decimal("1250")}],
    )


def test_issue_action_offers_f150_after_emit(db, tmp_path, monkeypatch):
    from PyQt5.QtWidgets import QApplication, QMessageBox

    from app.models.remittances import Remittance
    from app.services.remittance_service import RemittanceService
    from app.ui import remittances as remittances_ui
    from tests.conftest import _f150_ready_master_data

    data = _f150_ready_master_data()
    remittance = RemittanceService("ui_issue_f150").create_manual(
        client=data["client"],
        delivery_address=data["address"],
        carrier=data["carrier"],
        truck=data["truck"],
        driver=data["driver"],
        physical_point_of_sale="0001",
        physical_number="1068",
        items=[{"product": data["product"], "quantity": 1}],
    )
    app = QApplication.instance() or QApplication([])
    page = remittances_ui.RemittancesPage(
        current_user="ui_issue_f150", output_dir=tmp_path, f150_output_dir=tmp_path
    )
    page.table.selectRow(0)
    monkeypatch.setattr(QMessageBox, "information", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(page, "_confirm_emit_remittance", lambda _remittance: True)
    generated = []
    monkeypatch.setattr(page, "_generate_f150_after_emit", generated.append)

    page._issue()

    assert Remittance.get_by_id(remittance.id).status == Remittance.STATUS_ISSUED
    assert [row.id for row in generated] == [remittance.id]


def test_emitir_guarda_f150_en_destino_elegido(db, tmp_path, monkeypatch):
    """El operador elige la ruta sin una confirmacion previa adicional."""
    from PyQt5.QtWidgets import QApplication, QFileDialog, QMessageBox

    from app.services.f150_batch_service import F150BatchService
    from app.services.remittance_service import RemittanceService
    from app.ui.remittances import RemittancesPage

    remittance = RemittanceService("ui_f150_auto").issue(_f150_ready_draft("ui_f150_auto"))
    app = QApplication.instance() or QApplication([])
    page = RemittancesPage(
        current_user="ui_f150_auto", output_dir=tmp_path, f150_output_dir=tmp_path
    )
    asked = []
    monkeypatch.setattr(QMessageBox, "question", lambda *_a, **_k: asked.append(True))
    monkeypatch.setattr(QMessageBox, "information", lambda *_a, **_k: None)
    warnings = []
    monkeypatch.setattr(
        QMessageBox, "warning", lambda *_a, **_k: warnings.append(_a[2])
    )

    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_a, **_k: (str(tmp_path / "elegido" / "rentas.txt"), ""))
    page._generate_f150_after_emit(remittance)

    assert asked == [], "no debe preguntar al operador"
    assert warnings == []
    expected = tmp_path / "elegido" / "rentas.txt"
    assert expected.exists()
    assert F150BatchService.is_included(remittance) is True


def test_f150_pendiente_no_cae_la_emision(db, tmp_path, monkeypatch):
    """Con un dato F150 faltante, emitir procede y el F150 queda pendiente en silencio."""
    from PyQt5.QtWidgets import QApplication, QFileDialog, QMessageBox

    from app.models.remittances import Remittance
    from app.services.f150_batch_service import F150BatchService
    from app.services.remittance_service import RemittanceService
    from app.ui.remittances import RemittancesPage

    # #1088: el domicilio del transportista es un dato del F150, no del remito.
    draft = _f150_ready_draft("ui_f150_pending")
    draft.carrier.address = None
    draft.carrier.save()
    remittance = RemittanceService("ui_f150_pending").issue(draft)
    assert remittance.status == Remittance.STATUS_ISSUED
    app = QApplication.instance() or QApplication([])
    page = RemittancesPage(
        current_user="ui_f150_pending", output_dir=tmp_path, f150_output_dir=tmp_path
    )
    infos = []
    monkeypatch.setattr(
        QMessageBox, "information", lambda *_a, **_k: infos.append(_a[2])
    )
    warnings = []
    monkeypatch.setattr(
        QMessageBox, "warning", lambda *_a, **_k: warnings.append(_a[2])
    )

    asked_paths = []
    monkeypatch.setattr(
        QFileDialog,
        "getSaveFileName",
        lambda *_a, **_k: (asked_paths.append(True) or str(tmp_path / "elegido" / "rentas.txt"), ""),
    )
    page._generate_f150_after_emit(remittance)

    # Retorno silencioso: ni aviso, ni dialogo de guardado, ni archivo.
    assert warnings == []
    assert infos == []
    assert asked_paths == []
    assert list(tmp_path.glob("F150-*")) == []
    # El remito sigue emitido y pendiente: se genera desde la pantalla de F150.
    assert Remittance.get_by_id(remittance.id).status == Remittance.STATUS_ISSUED
    assert F150BatchService.is_included(remittance) is False
    issues = F150BatchService.validation_issues(remittance)
    assert issues
    assert any(issue.startswith("transportista: falta domicilio") for issue in issues)


def test_offer_f150_saves_file_named_by_physical_number(db, tmp_path, monkeypatch):
    from PyQt5.QtWidgets import QApplication, QFileDialog, QMessageBox

    from app.services.f150_batch_service import F150BatchService
    from app.services.remittance_service import RemittanceService
    from app.ui.remittances import RemittancesPage

    remittance = RemittanceService("ui_f150_save").issue(_f150_ready_draft("ui_f150_save"))
    app = QApplication.instance() or QApplication([])
    page = RemittancesPage(
        current_user="ui_f150_save", output_dir=tmp_path, f150_output_dir=tmp_path
    )
    monkeypatch.setattr(QMessageBox, "information", lambda *_args, **_kwargs: None)
    warnings = []
    monkeypatch.setattr(
        QMessageBox, "warning", lambda *_args, **_kwargs: warnings.append(_args[2])
    )

    def save_suggested(_parent, _title, suggested, _filter):
        assert suggested == str((tmp_path / "F150-0001-00001068.txt").resolve())
        return suggested, ""

    monkeypatch.setattr(QFileDialog, "getSaveFileName", save_suggested)
    page._generate_f150_after_emit(remittance)

    assert warnings == []
    expected = tmp_path / "F150-0001-00001068.txt"
    assert expected.exists()
    content = expected.read_bytes().decode("cp1252")
    assert content.startswith("C1F15023082026@1@12@0001@")
    inclusion = F150BatchService.is_included(remittance)
    assert inclusion is True



def test_manual_dialog_exposes_transport_and_observations(db):
    from PyQt5.QtWidgets import QApplication, QComboBox, QDialogButtonBox, QGroupBox, QLineEdit

    from app.ui.remittances import RemittanceDialog
    from tests.conftest import _master_data

    data = _master_data()
    app = QApplication.instance() or QApplication([])
    dialog = RemittanceDialog(current_user="ui_remittances")
    app.processEvents()

    assert dialog.findChild(QComboBox, "remittanceCarrierInput").findData(data["carrier"].id) >= 0
    assert dialog.findChild(QComboBox, "remittanceTruckInput").findData(data["truck"].id) >= 0
    assert dialog.findChild(QComboBox, "remittanceDriverInput").findData(data["driver"].id) >= 0
    assert dialog.findChild(QLineEdit, "remittanceObservationsInput") is not None
    assert dialog.findChild(QGroupBox, "remittanceHeaderGroup") is not None
    assert dialog.items.minimumHeight() == 280
    buttons = dialog.findChild(QDialogButtonBox)
    assert buttons.button(QDialogButtonBox.Save).text() == "Guardar"
    assert buttons.button(QDialogButtonBox.Cancel).text() == "Cancelar"


def test_manual_dialog_accepts_free_number_without_series(db):
    from PyQt5.QtWidgets import QApplication, QLineEdit

    from app.models.remittances import Remittance, RemittanceSeries
    from app.services.remittance_service import RemittanceSeriesService
    from app.ui.remittances import RemittanceDialog
    from tests.conftest import _master_data

    _master_data()
    series = RemittanceSeriesService("ui_series").save(
        name="Talonario UI",
        point_of_sale="1",
        next_number=10678,
        is_default=True,
    )
    app = QApplication.instance() or QApplication([])
    dialog = RemittanceDialog(current_user="ui_series")
    app.processEvents()

    point = dialog.findChild(QLineEdit, "remittancePointInput")
    number = dialog.findChild(QLineEdit, "remittanceNumberInput")
    assert point is not None and not point.isReadOnly()
    assert number is not None and not number.isReadOnly()
    # El numero manual es libre: se puede cargar cualquiera, no el del talonario.
    point.setText("0002")
    number.setText("00005555")
    assert dialog.findChild(QLineEdit, "remittanceSeriesInput") is None
    assert dialog.findChild(QLineEdit, "remittanceNumberPreview") is None
    assert RemittanceSeries.get_by_id(series.id).next_number == 10678
    assert Remittance.select().count() == 0


def test_series_configuration_page_lists_numbering_and_actions(db):
    from PyQt5.QtWidgets import QApplication, QPushButton

    from app.services.remittance_service import RemittanceSeriesService
    from app.ui.remittances import RemittanceSeriesPage

    RemittanceSeriesService("ui_series").save(
        name="Talonario configuración",
        point_of_sale="0003",
        next_number=45,
        end_number=100,
        is_default=True,
    )
    app = QApplication.instance() or QApplication([])
    page = RemittanceSeriesPage(current_user="ui_series")
    app.processEvents()

    for object_name in (
        "newRemittanceSeriesButton",
        "editRemittanceSeriesButton",
        "skipRemittanceSeriesNumberButton",
    ):
        assert page.findChild(QPushButton, object_name) is not None
    assert page.table.rowCount() == 1
    assert page.table.item(0, 2).text() == "0003"
    assert page.table.item(0, 3).text() == "00000045"


def test_manual_dialog_persists_manual_number_and_trailer(db):
    from PyQt5.QtWidgets import QApplication, QLineEdit

    from app.models.remittances import Remittance
    from app.ui.remittances import RemittanceDialog
    from tests.conftest import _master_data

    data = _master_data()
    app = QApplication.instance() or QApplication([])
    dialog = RemittanceDialog(current_user="ui_remittances")
    dialog.client_combo.setCurrentIndex(dialog.client_combo.findData(data["client"].id))
    dialog.address_combo.setCurrentIndex(dialog.address_combo.findData(data["address"].id))
    dialog.carrier_combo.setCurrentIndex(dialog.carrier_combo.findData(data["carrier"].id))
    dialog.truck_combo.setCurrentIndex(dialog.truck_combo.findData(data["truck"].id))
    dialog.driver_combo.setCurrentIndex(dialog.driver_combo.findData(data["driver"].id))
    dialog.findChild(QLineEdit, "remittancePointInput").setText("0007")
    dialog.findChild(QLineEdit, "remittanceNumberInput").setText("12345678")
    dialog.findChild(QLineEdit, "remittanceTrailerInput").setText("ac 789 xy")
    dialog.items.cellWidget(0, 0).setCurrentIndex(
        dialog.items.cellWidget(0, 0).findData(data["product"].id)
    )
    dialog.items.cellWidget(0, 1).setText("25")
    dialog.items.cellWidget(0, 3).setText("Producto de prueba")
    dialog.observations_input.setText("Entregar por portón lateral")

    dialog._save()
    app.processEvents()

    remittance = Remittance.get()
    assert remittance.carrier_id == data["carrier"].id
    assert remittance.truck_id == data["truck"].id
    assert remittance.driver_id == data["driver"].id
    assert remittance.observations == "Entregar por portón lateral"
    assert remittance.physical_point_of_sale == "0007"
    assert remittance.physical_number == "12345678"
    assert remittance.trailer_domain == "AC789XY"


def test_manual_dialog_warns_when_number_is_already_used(db):
    from PyQt5.QtWidgets import QApplication, QLineEdit

    from app.services.remittance_service import RemittanceService
    from app.ui.remittances import RemittanceDialog
    from tests.conftest import _master_data

    data = _master_data()
    RemittanceService("ui_dup").create_manual(
        client=data["client"],
        delivery_address=data["address"],
        items=[{"product": data["product"], "quantity": 1}],
        physical_point_of_sale="0007",
        physical_number="00007777",
    )
    app = QApplication.instance() or QApplication([])
    dialog = RemittanceDialog(current_user="ui_dup")
    dialog.findChild(QLineEdit, "remittancePointInput").setText("0007")
    dialog.findChild(QLineEdit, "remittanceNumberInput").setText("7777")

    dialog._refresh_number_availability()

    number = dialog.findChild(QLineEdit, "remittanceNumberInput")
    assert number.styleSheet() != ""
    assert "ya fue utilizado" in number.toolTip()


def test_manual_dialog_transport_labels_expose_searchable_data(db):
    from PyQt5.QtWidgets import QApplication, QComboBox

    from app.ui.remittances import RemittanceDialog
    from tests.conftest import _master_data

    data = _master_data()
    data["truck"].trailer_domain = "AC456EF"
    data["truck"].save()
    app = QApplication.instance() or QApplication([])
    dialog = RemittanceDialog(current_user="ui_labels")
    app.processEvents()

    truck_combo = dialog.findChild(QComboBox, "remittanceTruckInput")
    truck_texts = [truck_combo.itemText(i) for i in range(truck_combo.count())]
    assert any("AB123CD" in text and "AC456EF" in text for text in truck_texts)
    carrier_combo = dialog.findChild(QComboBox, "remittanceCarrierInput")
    carrier_texts = [carrier_combo.itemText(i) for i in range(carrier_combo.count())]
    assert any("30777777770" in text for text in carrier_texts)


def _transport_cascade_data():
    """Maestros de transporte para probar la cascada desde el chofer (#756)."""
    from app.models.masters import Carrier, Driver, Truck

    carrier = Carrier.create(name="Transporte Cascada", cuit="30777777771")
    truck = Truck.create(domain="CD234EF", trailer_domain="GH567IJ", carrier=carrier)
    driver = Driver.create(
        name="Chofer Cascada",
        carrier=carrier,
        usual_truck=truck,
        document="12345678",
    )
    return {"carrier": carrier, "truck": truck, "driver": driver}


def _remittance_dialog_parts(dialog):
    from PyQt5.QtWidgets import QComboBox, QLineEdit

    return {
        "carrier": dialog.findChild(QComboBox, "remittanceCarrierInput"),
        "truck": dialog.findChild(QComboBox, "remittanceTruckInput"),
        "driver": dialog.findChild(QComboBox, "remittanceDriverInput"),
        "trailer": dialog.findChild(QLineEdit, "remittanceTrailerInput"),
    }


def test_manual_dialog_fills_transport_from_driver(db):
    """Elegir el chofer completa transportista, camion y acoplado (#756)."""
    from PyQt5.QtWidgets import QApplication

    from app.ui.remittances import RemittanceDialog

    app = QApplication.instance() or QApplication([])
    data = _transport_cascade_data()

    dialog = RemittanceDialog(current_user="ui_remittance_cascade")
    app.processEvents()
    parts = _remittance_dialog_parts(dialog)

    parts["driver"].setCurrentIndex(parts["driver"].findData(data["driver"].id))
    app.processEvents()

    assert parts["carrier"].currentData() == data["carrier"].id
    assert parts["truck"].currentData() == data["truck"].id
    assert parts["trailer"].text() == "GH567IJ"


def test_manual_dialog_uses_the_only_truck_of_the_driver_carrier(db):
    """Sin camion habitual, se toma el unico camion del transportista (#756)."""
    from PyQt5.QtWidgets import QApplication

    from app.models.masters import Carrier, Driver, Truck
    from app.ui.remittances import RemittanceDialog

    app = QApplication.instance() or QApplication([])
    carrier = Carrier.create(name="Transporte Unico", cuit="30777777772")
    truck = Truck.create(domain="UN123AB", trailer_domain="UN456CD", carrier=carrier)
    driver = Driver.create(name="Chofer Sin Habitual", carrier=carrier, document="12345679")

    dialog = RemittanceDialog(current_user="ui_remittance_cascade")
    app.processEvents()
    parts = _remittance_dialog_parts(dialog)

    parts["driver"].setCurrentIndex(parts["driver"].findData(driver.id))
    app.processEvents()

    assert parts["carrier"].currentData() == carrier.id
    assert parts["truck"].currentData() == truck.id
    assert parts["trailer"].text() == "UN456CD"


def test_manual_dialog_explains_when_the_driver_has_no_carrier(db):
    """Un chofer sin transportista no completa nada y la ayuda lo dice (#756)."""
    from PyQt5.QtWidgets import QApplication

    from app.models.masters import Driver
    from app.ui.remittances import RemittanceDialog

    app = QApplication.instance() or QApplication([])
    driver = Driver.create(name="Chofer Sin Transporte", carrier=None, document="12345680")

    dialog = RemittanceDialog(current_user="ui_remittance_cascade")
    app.processEvents()
    parts = _remittance_dialog_parts(dialog)

    parts["driver"].setCurrentIndex(parts["driver"].findData(driver.id))
    app.processEvents()

    assert parts["carrier"].currentData() is None
    assert parts["truck"].currentData() is None
    assert parts["trailer"].text() == ""
    assert "no tiene transportista" in parts["driver"].lineEdit().toolTip()


def test_manual_dialog_keeps_the_trailer_written_by_hand(db):
    """La patente escrita a mano manda sobre el autocompletado (#756)."""
    from PyQt5.QtTest import QTest
    from PyQt5.QtWidgets import QApplication

    from app.models.masters import Truck
    from app.ui.remittances import RemittanceDialog

    app = QApplication.instance() or QApplication([])
    data = _transport_cascade_data()

    dialog = RemittanceDialog(current_user="ui_remittance_cascade")
    app.processEvents()
    parts = _remittance_dialog_parts(dialog)

    parts["driver"].setCurrentIndex(parts["driver"].findData(data["driver"].id))
    app.processEvents()
    assert parts["trailer"].text() == "GH567IJ"

    parts["trailer"].clear()
    QTest.keyClicks(parts["trailer"], "ZZ999XX")
    app.processEvents()

    # El camion cambia: el acoplado no se pisa porque el operador lo escribio.
    other_truck = Truck.create(domain="OT111AA", trailer_domain="OT222BB", carrier=data["carrier"])
    parts["truck"].setCurrentIndex(parts["truck"].findData(other_truck.id))
    app.processEvents()

    assert parts["trailer"].text() == "ZZ999XX"


def test_manual_dialog_keeps_the_transport_when_the_driver_is_unassigned(db):
    """"Sin asignar" en el chofer no borra el transporte cargado a mano (#756)."""
    from PyQt5.QtWidgets import QApplication

    from app.ui.remittances import RemittanceDialog

    app = QApplication.instance() or QApplication([])
    data = _transport_cascade_data()

    dialog = RemittanceDialog(current_user="ui_remittance_cascade")
    app.processEvents()
    parts = _remittance_dialog_parts(dialog)

    parts["carrier"].setCurrentIndex(parts["carrier"].findData(data["carrier"].id))
    parts["truck"].setCurrentIndex(parts["truck"].findData(data["truck"].id))
    parts["driver"].setCurrentIndex(0)
    app.processEvents()

    assert parts["carrier"].currentData() == data["carrier"].id
    assert parts["truck"].currentData() == data["truck"].id


def test_manual_dialog_editing_a_draft_keeps_the_saved_transport(db):
    """Editar un remito en borrador no cambia el transporte ya guardado (#756)."""
    from datetime import date
    from decimal import Decimal

    from PyQt5.QtWidgets import QApplication

    from app.models.masters import Client, ClientAddress, Product, Truck
    from app.services.remittance_service import RemittanceService
    from app.ui.remittances import RemittanceDialog

    app = QApplication.instance() or QApplication([])
    data = _transport_cascade_data()
    other_truck = Truck.create(
        domain="OT333CC",
        trailer_domain="OT444DD",
        carrier=data["carrier"],
    )
    client = Client.create(name="Cliente Cascada", cuit="30712345678", iva_condition="RI")
    address = ClientAddress.create(
        client=client,
        address_type="entrega",
        province="Misiones",
        city="Posadas",
        address="Ruta 12",
        is_primary=True,
    )
    product = Product.create(name="Producto Cascada", unit="kg")
    remittance = RemittanceService("ui_remittance_cascade").create_manual(
        client=client,
        delivery_address=address,
        carrier=data["carrier"],
        truck=other_truck,
        trailer_domain="OT444DD",
        driver=data["driver"],
        physical_point_of_sale="0001",
        physical_number="1234",
        remittance_date=date(2026, 10, 21),
        items=[{"product": product, "quantity": Decimal("10")}],
    )

    dialog = RemittanceDialog(current_user="ui_remittance_cascade", remittance=remittance)
    app.processEvents()
    parts = _remittance_dialog_parts(dialog)

    # El chofer tiene otro camion habitual: el guardado manda.
    assert parts["carrier"].currentData() == data["carrier"].id
    assert parts["truck"].currentData() == other_truck.id
    assert parts["trailer"].text() == "OT444DD"


def test_manual_dialog_saves_the_transport_filled_from_the_driver(db):
    """Lo autocompletado desde el chofer se guarda con el remito (#756)."""
    from PyQt5.QtWidgets import QApplication

    from app.models.remittances import Remittance
    from app.ui.remittances import RemittanceDialog
    from tests.conftest import _master_data

    app = QApplication.instance() or QApplication([])
    base = _master_data()
    data = _transport_cascade_data()

    dialog = RemittanceDialog(current_user="ui_remittance_cascade")
    app.processEvents()
    parts = _remittance_dialog_parts(dialog)

    dialog.client_combo.setCurrentIndex(dialog.client_combo.findData(base["client"].id))
    dialog.address_combo.setCurrentIndex(dialog.address_combo.findData(base["address"].id))
    parts["driver"].setCurrentIndex(parts["driver"].findData(data["driver"].id))
    dialog.items.cellWidget(0, 0).setCurrentIndex(
        dialog.items.cellWidget(0, 0).findData(base["product"].id)
    )
    dialog.items.cellWidget(0, 1).setText("25")
    dialog._save()
    app.processEvents()

    remittance = Remittance.get()
    assert remittance.driver_id == data["driver"].id
    assert remittance.carrier_id == data["carrier"].id
    assert remittance.truck_id == data["truck"].id
    assert remittance.trailer_domain == "GH567IJ"


def _header_layout(dialog):
    from PyQt5.QtWidgets import QGroupBox

    group = dialog.findChild(QGroupBox, "remittanceHeaderGroup")
    return group.layout()


def _widget_grid_position(layout, widget):
    for index in range(layout.count()):
        if layout.itemAt(index).widget() is widget:
            row, column, _row_span, _column_span = layout.getItemPosition(index)
            return row, column
    raise AssertionError("El control no esta en la cabecera del remito")


def _label_grid_position(layout, text):
    from PyQt5.QtWidgets import QLabel

    for index in range(layout.count()):
        widget = layout.itemAt(index).widget()
        if isinstance(widget, QLabel) and widget.text() == text:
            row, column, _row_span, _column_span = layout.getItemPosition(index)
            return row, column
    raise AssertionError(f"No se encontro la etiqueta {text!r}")


def test_manual_dialog_shows_driver_before_the_rest_of_the_transport(db):
    """El orden visual del transporte es Chofer, Transportista, Camion y Acoplado (#795)."""
    from PyQt5.QtWidgets import QApplication

    from app.ui.remittances import RemittanceDialog
    from tests.conftest import _master_data

    _master_data()
    app = QApplication.instance() or QApplication([])
    dialog = RemittanceDialog(current_user="ui_remittance_order")
    app.processEvents()
    layout = _header_layout(dialog)

    driver = _widget_grid_position(layout, dialog.driver_combo)
    carrier = _widget_grid_position(layout, dialog.carrier_combo)
    truck = _widget_grid_position(layout, dialog.truck_combo)
    trailer = _widget_grid_position(layout, dialog.trailer_input)

    assert driver < carrier < truck < trailer
    # El acoplado ya no comparte la fila de Fecha / N. remito.
    assert trailer[0] > driver[0]
    assert _label_grid_position(layout, "Acoplado") == (trailer[0], trailer[1] - 1)

    labels = [
        _label_grid_position(layout, text)
        for text in ("Chofer", "Transportista", "Camión", "Acoplado")
    ]
    assert labels == sorted(labels)


def test_manual_dialog_tab_moves_from_driver_to_carrier_truck_and_trailer(db):
    """La navegacion con Tab respeta el orden del transporte (#795)."""
    from PyQt5.QtCore import Qt
    from PyQt5.QtTest import QTest
    from PyQt5.QtWidgets import QApplication

    from app.ui.remittances import RemittanceDialog
    from tests.conftest import _master_data

    def assert_focus_inside(control):
        focused = app.focusWidget()
        assert focused is control or control.isAncestorOf(focused)

    _master_data()
    app = QApplication.instance() or QApplication([])
    dialog = RemittanceDialog(current_user="ui_remittance_tab_order")
    dialog.show()
    app.processEvents()

    dialog.driver_combo.setFocus()
    QTest.keyClick(dialog.driver_combo, Qt.Key_Tab)
    assert_focus_inside(dialog.carrier_combo)

    QTest.keyClick(app.focusWidget(), Qt.Key_Tab)
    assert_focus_inside(dialog.truck_combo)

    QTest.keyClick(app.focusWidget(), Qt.Key_Tab)
    assert_focus_inside(dialog.trailer_input)


def test_manual_dialog_address_has_autocomplete(db):
    from PyQt5.QtCore import Qt
    from PyQt5.QtWidgets import QApplication

    from app.ui.remittances import RemittanceDialog
    from tests.conftest import _master_data

    _master_data()
    app = QApplication.instance() or QApplication([])
    dialog = RemittanceDialog(current_user="ui_remittance_address_autocomplete")
    app.processEvents()

    assert dialog.address_combo.isEditable()
    assert dialog.address_combo.completer() is not None
    assert dialog.address_combo.completer().filterMode() == Qt.MatchContains


def test_detail_quantity_and_description_are_direct_editors(db):
    from PyQt5.QtWidgets import QApplication, QLineEdit

    from app.ui.remittances import RemittanceDialog
    from tests.conftest import _master_data

    _master_data()
    app = QApplication.instance() or QApplication([])
    dialog = RemittanceDialog(current_user="ui_direct_detail")
    app.processEvents()

    quantity = dialog.items.cellWidget(0, 1)
    price = dialog.items.cellWidget(0, 2)
    description = dialog.items.cellWidget(0, 3)
    assert isinstance(quantity, QLineEdit)
    assert isinstance(price, QLineEdit)
    assert isinstance(description, QLineEdit)
    assert quantity.validator() is not None
    assert price.validator() is not None
    quantity.setText("12,5")
    price.setText("2500.00")
    description.setText("Producto cargado con un clic")
    assert quantity.text() == "12,5"
    assert price.text() == "2500.00"
    assert description.text() == "Producto cargado con un clic"


def test_page_preview_action_generates_selected_draft_pdf(db, tmp_path, monkeypatch):
    from PyQt5.QtWidgets import QApplication

    from app.services.remittance_service import RemittanceService
    from app.ui.remittances import RemittancesPage
    from tests.conftest import _master_data

    data = _master_data()
    remittance = RemittanceService("ui_preview_action").create_manual(
        client=data["client"],
        delivery_address=data["address"],
        items=[{"product": data["product"], "quantity": 1, "printed_description": "Producto"}],
    )
    app = QApplication.instance() or QApplication([])
    page = RemittancesPage(current_user="ui_preview_action", output_dir=tmp_path)
    page.table.selectRow(0)
    opened = []
    monkeypatch.setattr(page, "_open_pdf", opened.append)

    page._preview_selected()

    expected = tmp_path / f"vista_previa_{remittance.remittance_number.replace('-', '_')}.pdf"
    assert opened == [expected]
    assert expected.exists()


def test_page_annul_action_requires_reason_and_refreshes_state(db, tmp_path, monkeypatch):
    from PyQt5.QtWidgets import QApplication, QDialog, QMessageBox

    from app.models.remittances import Remittance
    from app.services.auth_service import AuthService
    from app.services.permission_service import PermissionService
    from app.services.remittance_service import RemittanceService
    from app.ui import remittances as remittances_ui
    from tests.conftest import _master_data

    data = _master_data()
    PermissionService().seed_defaults()
    AuthService().create_user("ui_annul_action", "clave", "Administrador")
    remittance = RemittanceService("ui_annul_action").create_manual(
        client=data["client"],
        delivery_address=data["address"],
        items=[{"product": data["product"], "quantity": 1, "printed_description": "Producto"}],
    )
    app = QApplication.instance() or QApplication([])
    page = remittances_ui.RemittancesPage(current_user="ui_annul_action", output_dir=tmp_path)
    page.table.selectRow(0)
    monkeypatch.setattr(
        remittances_ui.AuditReasonDialog,
        "exec_",
        lambda _dialog: QDialog.Accepted,
    )
    monkeypatch.setattr(
        remittances_ui.AuditReasonDialog,
        "reason",
        lambda _dialog: "Formulario dañado",
    )
    monkeypatch.setattr(QMessageBox, "information", lambda *_args, **_kwargs: None)

    page._annul_selected()

    updated = Remittance.get_by_id(remittance.id)
    assert updated.status == Remittance.STATUS_ANNULLED
    assert updated.annulment_reason == "Formulario dañado"


def test_calibration_pdf_is_generated(db, tmp_path):
    from app.services.remittance_print_service import RemittancePrintService

    output = tmp_path / "calibracion.pdf"
    result = RemittancePrintService(current_user="ui_remittances").export_calibration(output)

    assert result == output
    assert output.exists()
    assert output.stat().st_size > 0


def test_print_fields_move_up_five_points_except_date_and_include_both_domains(db):
    from app.services.remittance_print_service import MM, RemittancePrintService
    from app.services.remittance_service import RemittanceService
    from tests.conftest import _master_data

    class RecordingPdf:
        def __init__(self):
            self.calls = []
            self.fonts = []

        def drawString(self, x, y, value):
            self.calls.append((x, y, value))

        def setFont(self, *args, **kwargs):
            self.fonts.append(args)
            return None

    data = _master_data()
    data["truck"].trailer_domain = "AC456EF"
    data["truck"].save()
    remittance = RemittanceService(current_user="ui_print_alignment").create_manual(
        client=data["client"],
        delivery_address=data["address"],
        carrier=data["carrier"],
        truck=data["truck"],
        driver=data["driver"],
        items=[{"product": data["product"], "quantity": 760}],
    )
    pdf = RecordingPdf()
    printer = RemittancePrintService(current_user="ui_print_alignment")

    printer._draw_variable_fields(pdf, remittance, list(remittance.items))

    calls_by_value = {value: (x, y) for x, y, value in pdf.calls}
    assert calls_by_value[remittance.date.strftime("%d/%m/%Y")][1] == printer.template.date_y * MM
    assert calls_by_value[remittance.client_name][1] == printer.template.client_y * MM + 5
    assert calls_by_value["760"][1] == printer.template.first_detail_y * MM + 5
    assert calls_by_value["AB123CD / AC456EF"][1] == printer.template.truck_y * MM + 5


def test_remittance_print_template_matches_requested_layout(db):
    from app.services.remittance_print_service import RemittancePrintTemplate

    template = RemittancePrintTemplate()

    # 1) fecha 12mm mas arriba y mas grande.
    assert template.date_y == 264
    assert template.date_font_size == 12
    # 2) bloque cliente 5mm arriba y 25mm a la derecha.
    assert (template.client_x, template.client_y) == (45, 234)
    # 3) domicilio 5mm mas arriba (direccion, ciudad y provincia comparten linea).
    assert (template.address_x, template.address_y) == (45, 228)
    assert (template.city_x, template.city_y) == (120, 228)
    assert (template.province_x, template.province_y) == (173, 228)
    # CUIT e IVA 10mm mas arriba.
    assert (template.cuit_x, template.cuit_y) == (45, 222)
    assert (template.iva_x, template.iva_y) == (45, 212)
    # 4) detalle 10mm mas arriba (el inicio; el resto de los renglones mantiene el paso).
    assert template.first_detail_y == 196
    # Transportista 5mm arriba y 10mm a la derecha.
    assert (template.carrier_x, template.carrier_y) == (57, 58)
    assert (template.carrier_cuit_x, template.carrier_cuit_y) == (128, 58)
    # Patente del camion 5mm mas arriba.
    assert (template.truck_x, template.truck_y) == (160, 58)
    # 5) chofer 5mm arriba y 10mm a la izquierda.
    assert (template.driver_x, template.driver_y) == (37, 47)
    assert (template.driver_document_x, template.driver_document_y) == (155, 47)


def test_remittance_print_layout_applies_the_shifts_requested_by_the_operator(db):
    """Guarda el desplazamiento pedido: domicilio 5mm, CUIT 10mm, IVA 10mm y detalle 10mm.

    Las posiciones de referencia son las publicadas antes de este pedido, para que
    un movimiento futuro de las coordenadas se note como una regresion.
    """
    from app.services.remittance_print_service import RemittancePrintTemplate

    template = RemittancePrintTemplate()

    previous = {
        "address": 223,
        "cuit": 212,
        "iva": 202,
        "first_detail": 186,
    }

    assert template.address_y - previous["address"] == 5
    assert template.cuit_y - previous["cuit"] == 10
    assert template.iva_y - previous["iva"] == 10
    assert template.first_detail_y - previous["first_detail"] == 10

    # El resto del formulario no se movio.
    assert template.date_y == 264
    assert template.client_y == 234
    assert template.document_y == 207
    assert template.carrier_y == 58
    assert template.driver_y == 47

    # La linea del domicilio sube completa: direccion, ciudad y provincia.
    assert template.address_y == template.city_y == template.province_y

    # El bloque de detalle no se pisa con el bloque de cliente ni con el transporte.
    assert template.first_detail_y < template.iva_y
    assert template.first_detail_y - (template.max_detail_rows - 1) * template.detail_step > 60


def test_print_draws_date_bigger_than_body(db):
    from app.services.remittance_print_service import RemittancePrintService
    from app.services.remittance_service import RemittanceService
    from tests.conftest import _master_data

    class RecordingPdf:
        def __init__(self):
            self.calls = []
            self.fonts = []

        def drawString(self, x, y, value):
            self.calls.append((x, y, value))

        def setFont(self, *args, **kwargs):
            self.fonts.append(args)
            return None

    data = _master_data()
    remittance = RemittanceService(current_user="ui_print_date").create_manual(
        client=data["client"],
        delivery_address=data["address"],
        items=[{"product": data["product"], "quantity": 1}],
    )
    pdf = RecordingPdf()
    printer = RemittancePrintService(current_user="ui_print_date")

    printer._draw_variable_fields(pdf, remittance, list(remittance.items))

    assert ("Helvetica", 12) in [tuple(font) for font in pdf.fonts]


def test_print_shows_full_iva_description(db):
    from app.services.remittance_print_service import RemittancePrintService
    from app.services.remittance_service import RemittanceService
    from tests.conftest import _master_data

    class RecordingPdf:
        def __init__(self):
            self.calls = []

        def drawString(self, x, y, value):
            self.calls.append((x, y, value))

        def setFont(self, *args, **kwargs):
            return None

    data = _master_data()
    data["client"].iva_condition = "RI"
    data["client"].save()
    remittance = RemittanceService(current_user="ui_print_iva").create_manual(
        client=data["client"],
        delivery_address=data["address"],
        items=[{"product": data["product"], "quantity": 1}],
    )
    pdf = RecordingPdf()
    printer = RemittancePrintService(current_user="ui_print_iva")

    printer._draw_variable_fields(pdf, remittance, list(remittance.items))

    values = [value for _, _, value in pdf.calls]
    assert "Responsable Inscripto" in values
    assert "RI" not in values
    assert printer._iva_condition_text("MT") == "Responsable Monotributo"
    assert printer._iva_condition_text("Responsable Inscripto") == "Responsable Inscripto"
    assert printer._iva_condition_text(None) == ""


def test_print_leaves_unspecified_address_blank(db):
    from app.models.masters import ClientAddress
    from app.services.remittance_print_service import RemittancePrintService
    from app.services.remittance_service import RemittanceService
    from tests.conftest import _master_data

    class RecordingPdf:
        def __init__(self):
            self.calls = []

        def drawString(self, x, y, value):
            self.calls.append((x, y, value))

        def setFont(self, *args, **kwargs):
            return None

    data = _master_data()
    address = ClientAddress.create(
        client=data["client"],
        address_type="entrega",
        province="Sin especificar",
        city="Sin especificar",
        address="Ruta 12",
    )
    remittance = RemittanceService(current_user="ui_print_blank").create_manual(
        client=data["client"],
        delivery_address=address,
        items=[{"product": data["product"], "quantity": 1}],
    )
    pdf = RecordingPdf()
    printer = RemittancePrintService(current_user="ui_print_blank")

    printer._draw_variable_fields(pdf, remittance, list(remittance.items))

    values = [value for _, _, value in pdf.calls]
    assert not any("Sin especificar" in value for value in values)
    assert "Ruta 12" in values


def test_print_driver_document_falls_back_to_live_driver(db):
    from app.services.remittance_print_service import RemittancePrintService
    from app.services.remittance_service import RemittanceService
    from tests.conftest import _master_data

    class RecordingPdf:
        def __init__(self):
            self.calls = []

        def drawString(self, x, y, value):
            self.calls.append((x, y, value))

        def setFont(self, *args, **kwargs):
            return None

    data = _master_data()
    data["driver"].document = "30123456"
    data["driver"].save()
    remittance = RemittanceService(current_user="ui_print_driver").create_manual(
        client=data["client"],
        delivery_address=data["address"],
        driver=data["driver"],
        items=[{"product": data["product"], "quantity": 1}],
    )
    # Snapshot viejo/vacio: igual debe salir el DNI del maestro.
    remittance.driver_document = ""
    remittance.save()
    pdf = RecordingPdf()
    printer = RemittancePrintService(current_user="ui_print_driver")

    printer._draw_variable_fields(pdf, remittance, list(remittance.items))

    values = [value for _, _, value in pdf.calls]
    assert "30123456" in values


def test_preview_summary_exposes_transport_cuits_and_domains(db):
    from app.services.remittance_print_service import RemittancePrintService
    from app.services.remittance_service import RemittanceService
    from tests.conftest import _master_data

    class RecordingPdf:
        def __init__(self):
            self.calls = []

        def drawString(self, x, y, value):
            self.calls.append((x, y, value))

        def setFont(self, *args, **kwargs):
            return None

    data = _master_data()
    data["truck"].trailer_domain = "AC456EF"
    data["truck"].save()
    data["driver"].cuit = "20123456789"
    data["driver"].save()
    remittance = RemittanceService(current_user="ui_preview_summary").create_manual(
        client=data["client"],
        delivery_address=data["address"],
        carrier=data["carrier"],
        truck=data["truck"],
        driver=data["driver"],
        items=[{"product": data["product"], "quantity": 760}],
    )
    pdf = RecordingPdf()
    printer = RemittancePrintService(current_user="ui_preview_summary")

    printer._draw_preview_summary(pdf, remittance)

    values = " ".join(value for _, _, value in pdf.calls)
    assert "30777777770" in values
    assert "20123456789" in values
    assert "AB123CD" in values
    assert "AC456EF" in values


def test_preview_pdf_is_generated_for_draft_and_is_audited(db, tmp_path):
    from app.models.audit import AuditLog
    from app.services.remittance_print_service import RemittancePrintService
    from app.services.remittance_service import RemittanceService
    from tests.conftest import _master_data

    data = _master_data()
    remittance = RemittanceService(current_user="ui_preview").create_manual(
        client=data["client"],
        delivery_address=data["address"],
        carrier=data["carrier"],
        truck=data["truck"],
        driver=data["driver"],
        items=[
            {
                "product": data["product"],
                "quantity": 760,
                "printed_description": "BOL FECULA 2° CALIDAD",
            }
        ],
    )

    output = tmp_path / "preview_no_fiscal.pdf"
    result = RemittancePrintService(current_user="ui_preview").export_preview(remittance, output)

    assert result == output
    assert output.exists()
    assert output.stat().st_size > 0
    audit = AuditLog.select().where(AuditLog.record_ref == f"Remittance:{remittance.id}").order_by(AuditLog.id.desc()).first()
    assert audit.action == "vista previa"
    assert audit.new_value["mode"] == "preview_no_fiscal"


def test_preprinted_pdf_only_requires_issued_remittance(db, tmp_path):
    import pytest

    from app.services.remittance_print_service import RemittancePrintService
    from app.services.remittance_service import RemittanceService
    from tests.conftest import _f150_ready_master_data

    data = _f150_ready_master_data()
    service = RemittanceService(current_user="ui_remittances")
    remittance = service.create_manual(
        client=data["client"],
        delivery_address=data["address"],
        carrier=data["carrier"],
        truck=data["truck"],
        driver=data["driver"],
        physical_point_of_sale="0001",
        physical_number="00010678",
        items=[
            {
                "product": data["product"],
                "quantity": 760,
                "printed_description": "BOL FECULA 2° CALIDAD",
            }
        ],
    )
    printer = RemittancePrintService(current_user="ui_remittances")

    with pytest.raises(ValueError, match="emitidos"):
        printer.export_preprinted(remittance, tmp_path / "draft.pdf")

    emitted = service.issue(remittance)
    output = printer.export_preprinted(emitted, tmp_path / "emitido.pdf")

    assert isinstance(output, Path)
    assert output.exists()
    assert output.stat().st_size > 0


def test_sidebar_opens_real_remittances_page(db):
    from PyQt5.QtCore import Qt
    from PyQt5.QtWidgets import QApplication

    from app.models.security import User, UserProfile
    from app.services.permission_service import PermissionService
    from app.ui.desktop_app import FemagDesktopWindow
    from app.ui.remittances import RemittancesPage

    app = QApplication.instance() or QApplication([])
    PermissionService().seed_defaults()
    profile = UserProfile.get(UserProfile.name == "Administrador")
    user = User.create(username="ui_remittance_sidebar", password_hash="x", profile=profile)

    window = FemagDesktopWindow(user=user, demo_mode=True)
    app.processEvents()

    assert "remittances" in window._route_indexes
    window._navigate_to_route("remittances")
    app.processEvents()
    remittance_row = next(
        row
        for row in range(window.nav.count())
        if window.nav.item(row).text().strip() == "Remitos"
    )
    item = window.nav.item(remittance_row)
    assert item.data(Qt.UserRole) == "remittances"

    window.nav.setCurrentRow(remittance_row)
    app.processEvents()

    assert window._current_route == "remittances"
    assert isinstance(window.stack.currentWidget(), RemittancesPage)


def test_manual_dialog_transport_combos_have_autocomplete(db):
    from PyQt5.QtCore import Qt
    from PyQt5.QtWidgets import QApplication, QComboBox

    from app.ui.remittances import RemittanceDialog
    from tests.conftest import _master_data

    _master_data()
    app = QApplication.instance() or QApplication([])
    dialog = RemittanceDialog(current_user="ui_remittance_transport_autocomplete")
    app.processEvents()

    for object_name in (
        "remittanceCarrierInput",
        "remittanceTruckInput",
        "remittanceDriverInput",
    ):
        combo = dialog.findChild(QComboBox, object_name)
        assert combo is not None
        assert combo.isEditable()
        assert combo.completer() is not None
        assert combo.completer().filterMode() == Qt.MatchContains
        assert combo.completer().caseSensitivity() == Qt.CaseInsensitive


def test_manual_dialog_client_has_autocomplete(db):
    from PyQt5.QtCore import Qt
    from PyQt5.QtWidgets import QApplication

    from app.ui.remittances import RemittanceDialog
    from tests.conftest import _master_data

    _master_data()
    app = QApplication.instance() or QApplication([])
    dialog = RemittanceDialog(current_user="ui_remittance_client_autocomplete")
    app.processEvents()

    combo = dialog.client_combo
    assert combo.isEditable()
    assert combo.completer() is not None
    assert combo.completer().filterMode() == Qt.MatchContains
    assert combo.completer().caseSensitivity() == Qt.CaseInsensitive


def test_manual_dialog_product_rows_have_autocomplete(db):
    from PyQt5.QtCore import Qt
    from PyQt5.QtWidgets import QApplication, QComboBox

    from app.ui.remittances import RemittanceDialog
    from tests.conftest import _master_data

    _master_data()
    app = QApplication.instance() or QApplication([])
    dialog = RemittanceDialog(current_user="ui_remittance_product_autocomplete")
    app.processEvents()

    combo = dialog.items.cellWidget(0, 0)
    assert isinstance(combo, QComboBox)
    assert combo.isEditable()
    assert combo.completer() is not None
    assert combo.completer().filterMode() == Qt.MatchContains
    assert combo.completer().caseSensitivity() == Qt.CaseInsensitive


def test_cancelar_guardado_f150_conserva_emision_sin_lote(db, tmp_path, monkeypatch):
    from PyQt5.QtWidgets import QApplication, QFileDialog, QMessageBox
    from app.services.f150_batch_service import F150BatchService
    from app.services.remittance_service import RemittanceService
    from app.ui.remittances import RemittancesPage

    remittance = RemittanceService("ui_f150_cancel").issue(_f150_ready_draft("ui_f150_cancel"))
    app = QApplication.instance() or QApplication([])
    page = RemittancesPage(current_user="ui_f150_cancel", f150_output_dir=tmp_path)
    messages = []
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_a, **_k: ("", ""))
    monkeypatch.setattr(QMessageBox, "information", lambda *_a, **_k: messages.append(_a[2]))
    page._generate_f150_after_emit(remittance)
    assert not list(tmp_path.iterdir())
    assert not F150BatchService.is_included(remittance)
    assert remittance.status == remittance.STATUS_ISSUED
    assert "pendiente" in messages[-1].lower()


def test_f150_destino_existente_informa_error_y_conserva_archivo(db, tmp_path, monkeypatch):
    from PyQt5.QtWidgets import QApplication, QFileDialog, QMessageBox
    from app.services.f150_batch_service import F150BatchService
    from app.services.remittance_service import RemittanceService
    from app.ui.remittances import RemittancesPage

    remittance = RemittanceService("ui_f150_exists").issue(_f150_ready_draft("ui_f150_exists"))
    app = QApplication.instance() or QApplication([])
    page = RemittancesPage(current_user="ui_f150_exists", f150_output_dir=tmp_path)
    target = tmp_path / "existente.txt"
    target.write_bytes(b"contenido anterior")
    warnings = []
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_a, **_k: (str(target), ""))
    monkeypatch.setattr(QMessageBox, "warning", lambda *_a, **_k: warnings.append(_a[2]))
    page._generate_f150_after_emit(remittance)
    assert target.read_bytes() == b"contenido anterior"
    assert not F150BatchService.is_included(remittance)
    assert remittance.status == remittance.STATUS_ISSUED
    assert "ya existe" in warnings[0]
