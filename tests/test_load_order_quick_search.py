import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtWidgets import QApplication, QComboBox, QLineEdit, QPushButton

from app.models.load_orders import LoadOrder
from app.ui.load_order_workspace_restore_extension import (
    install_load_order_workspace_restore_extension,
)


def _demo_user(username):
    from app.models.security import User, UserProfile
    from app.services.permission_service import PermissionService

    PermissionService().seed_defaults()
    profile = UserProfile.get(UserProfile.name == "Administrador")
    return User.create(username=username, password_hash="x", profile=profile)


def test_quick_search_and_status_filters_are_on_the_real_page(db):
    from app.ui.desktop_app import FemagDesktopWindow

    app = QApplication.instance() or QApplication([])
    user = _demo_user("quick_search_widget")
    install_load_order_workspace_restore_extension()
    window = FemagDesktopWindow(user=user, demo_mode=True)
    app.processEvents()

    quick = window.findChild(QLineEdit, "loadOrderQuickSearchInput")
    status = window.findChild(QComboBox, "loadOrderStatusFilter")

    assert quick is not None
    for field in ("cliente", "transportista", "chofer", "patente", "artículo"):
        assert field in quick.placeholderText().lower()
    assert quick.isClearButtonEnabled()

    assert status is not None
    values = [status.itemData(index) for index in range(status.count())]
    assert values[0] is None
    for expected in (*LoadOrder.ACTIVE_STATUSES, *LoadOrder.FINAL_STATUSES):
        assert expected in values

    window.close()


def test_quick_search_finds_pending_order_outside_first_page(db):
    """Reproduce el incidente #987 desde la pantalla real."""
    from datetime import date, timedelta

    from PyQt5.QtTest import QTest
    from PyQt5.QtWidgets import QTableWidget

    from app.models.masters import Carrier, Driver, Truck
    from app.ui.desktop_app import FemagDesktopWindow

    app = QApplication.instance() or QApplication([])
    user = _demo_user("quick_search_incident")

    carrier = Carrier.create(name="Incidente Carrier")
    target_driver = Driver.create(
        name="PIEDAD JONATAN OMAR",
        carrier=carrier,
        document="135",
    )
    other_driver = Driver.create(name="Otro Chofer", carrier=carrier)
    truck = Truck.create(domain="INC987", carrier=carrier)

    driver_numbers = {20, 40, 60, 80, 100, 120, 140, 150}
    for number in range(1, 151):
        LoadOrder.create(
            order_number=number,
            date=date(2026, 1, 1) + timedelta(days=number),
            carrier=carrier,
            driver=target_driver if number in driver_numbers else other_driver,
            truck=truck,
            status=(
                LoadOrder.STATUS_PENDING
                if number == 60
                else LoadOrder.STATUS_CLOSED
            ),
        )

    install_load_order_workspace_restore_extension()
    window = FemagDesktopWindow(user=user, demo_mode=True)
    app.processEvents()

    table = window.findChild(QTableWidget, "loadOrdersTable")
    quick = window.findChild(QLineEdit, "loadOrderQuickSearchInput")
    status = window.findChild(QComboBox, "loadOrderStatusFilter")
    assert table.rowCount() == 50

    quick.setText("piedad")
    QTest.qWait(400)
    app.processEvents()
    assert table.rowCount() == 8
    assert {
        table.item(row, 0).text() for row in range(table.rowCount())
    } >= {"OC-000020", "OC-000060", "OC-000150"}

    quick.setText("OC-000060")
    QTest.qWait(400)
    app.processEvents()
    assert table.rowCount() == 1
    assert table.item(0, 0).text() == "OC-000060"

    quick.setText("piedad")
    QTest.qWait(400)
    status.setCurrentIndex(status.findData(LoadOrder.STATUS_PENDING))
    app.processEvents()
    assert table.rowCount() == 1
    assert table.item(0, 0).text() == "OC-000060"

    quick.setText("pied")
    QTest.qWait(400)
    status.setCurrentIndex(0)
    app.processEvents()
    assert table.rowCount() == 8

    quick.setText("sin coincidencias")
    QTest.qWait(400)
    app.processEvents()
    assert table.rowCount() == 0

    window.findChild(QPushButton, "clearLoadOrderFiltersButton").click()
    app.processEvents()
    assert table.rowCount() == 50

    window.close()
