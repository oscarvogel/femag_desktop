"""
Regresion del issue #1029: el Dashboard operativo muestra la deuda vencida por
cliente (neta de pagos y creditos) y permite abrir la cuenta corriente.
"""

import os
from datetime import date, timedelta

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _movement(client, *, amount: float, due_date=None, source_ref: str, movement_type=None):
    from app.models.accounting import ClientAccountMovement

    return ClientAccountMovement.create(
        client=client,
        movement_type=movement_type or ClientAccountMovement.TYPE_LOAD_ORDER,
        amount=amount,
        net_amount=amount,
        discount_amount=0,
        vat_amount=0,
        total_amount=amount,
        currency="ARS",
        movement_date=date.today(),
        due_date=due_date,
        description=source_ref,
        source_ref=source_ref,
        is_reversal=False,
    )


def _client(cuit: str, name: str):
    from app.models.masters import Client

    return Client.create(name=name, cuit=cuit, iva_condition="RI")


def test_issue_1029_agrupa_vencido_por_cliente_y_descuenta_pagos(db):
    from app.models.accounting import ClientAccountMovement
    from app.ui.dashboard import DashboardService

    today = date.today()
    cliente = _client("30999000001", "Cliente con deuda neta")

    _movement(cliente, amount=1000, due_date=today - timedelta(days=10), source_ref="1029-a")
    _movement(cliente, amount=500, due_date=today - timedelta(days=3), source_ref="1029-b")
    _movement(
        cliente,
        amount=-600,
        due_date=None,
        source_ref="1029-pago",
        movement_type=ClientAccountMovement.TYPE_PAYMENT,
    )

    pagado = _client("30999000002", "Cliente con credito")
    _movement(pagado, amount=300, due_date=today - timedelta(days=1), source_ref="1029-c")
    _movement(
        pagado,
        amount=-500,
        due_date=None,
        source_ref="1029-credito",
        movement_type=ClientAccountMovement.TYPE_MANUAL_CREDIT,
    )

    snapshot = DashboardService().collection_snapshot(today=today)
    filas = snapshot["overdue_client_rows"]

    assert len(filas) == 1
    fila = filas[0]
    assert fila["client_id"] == cliente.id
    assert fila["overdue_amount"] == 900
    assert fila["overdue_gross"] == 1500
    assert fila["max_days_overdue"] == 10
    assert fila["document_count"] == 2
    assert fila["oldest_due_date"] == today - timedelta(days=10)
    # La fila nunca supera el saldo neto y suma lo mismo que la tarjeta.
    assert fila["overdue_amount"] <= snapshot["debtor_balance"]
    assert sum(f["overdue_amount"] for f in filas) == snapshot["overdue_amount"]


def test_issue_1029_el_servicio_devuelve_todos_los_clientes_ordenados(db):
    from app.services.collection_exposure_service import (
        ClientOverdueExposure,
        CollectionExposureService,
    )

    today = date.today()
    for indice, importe in enumerate((300, 100, 500, 200), start=1):
        cliente = _client(f"3099900040{indice}", f"Cliente servicio {indice}")
        _movement(
            cliente,
            amount=importe,
            due_date=today - timedelta(days=4),
            source_ref=f"1029-servicio-{indice}",
        )

    filas = CollectionExposureService().overdue_by_client(today=today)

    assert len(filas) == 4
    assert all(isinstance(fila, ClientOverdueExposure) for fila in filas)
    assert [fila.overdue_amount for fila in filas] == [500, 300, 200, 100]


def test_issue_1029_ordena_por_saldo_y_limita_a_cinco(db):
    from app.ui.dashboard import DashboardService

    today = date.today()
    esperados = []
    for indice, importe in enumerate((600, 500, 400, 300, 200, 100), start=1):
        cliente = _client(f"3099900010{indice}", f"Cliente orden {indice}")
        _movement(
            cliente,
            amount=importe,
            due_date=today - timedelta(days=5),
            source_ref=f"1029-orden-{indice}",
        )
        esperados.append((importe, cliente.name))

    filas = DashboardService().collection_snapshot(today=today)["overdue_client_rows"]

    assert len(filas) == 5
    assert [fila["overdue_amount"] for fila in filas] == [600, 500, 400, 300, 200]
    assert [fila["client_name"] for fila in filas] == [nombre for _, nombre in esperados[:5]]


def test_issue_1029_view_spec_expone_las_filas_por_cliente(db):
    from app.ui.dashboard import DashboardService

    today = date.today()
    cliente = _client("30999000201", "Cliente view spec")
    _movement(cliente, amount=250, due_date=today - timedelta(days=2), source_ref="1029-spec")

    spec = DashboardService().view_spec()

    assert len(spec.overdue_client_rows) == 1
    assert spec.overdue_client_rows[0]["client_id"] == cliente.id
    assert spec.overdue_client_rows[0]["overdue_amount"] == 250
    # El detalle documento a documento se conserva para el informe de vencimientos.
    assert spec.overdue_rows


def test_issue_1029_panel_ui_muestra_clientes_y_abre_cuenta_corriente(db):
    from PyQt5.QtWidgets import QApplication, QPushButton, QTableWidget

    from app.models.accounting import ClientAccountMovement
    from app.models.security import User, UserProfile
    from app.services.permission_service import PermissionService
    from app.ui.customer_ledger import CustomerLedgerPage
    from app.ui.desktop_app import FemagDesktopWindow

    app = QApplication.instance() or QApplication([])
    today = date.today()
    cliente = _client("30999000301", "Cliente panel clientes")
    _movement(cliente, amount=1000, due_date=today - timedelta(days=7), source_ref="1029-ui")
    _movement(
        cliente,
        amount=-400,
        due_date=None,
        source_ref="1029-ui-pago",
        movement_type=ClientAccountMovement.TYPE_PAYMENT,
    )

    PermissionService().seed_defaults()
    profile = UserProfile.get(UserProfile.name == "Administrador")
    user = User.create(username="admin_issue_1029", password_hash="x", profile=profile)
    window = FemagDesktopWindow(user=user, demo_mode=True)
    app.processEvents()

    tabla = window.findChild(QTableWidget, "dashboardOverdueTable")
    boton = window.findChild(QPushButton, "dashboardOpenClientLedgerButton")

    assert tabla is not None
    assert tabla.columnCount() == 4
    assert tabla.horizontalHeaderItem(1).text() == "Saldo vencido"
    assert tabla.rowCount() == 1
    assert tabla.item(0, 0).text() == cliente.name
    assert tabla.item(0, 1).text() == "$ 600,00"
    assert tabla.item(0, 2).text() == "7 días"
    assert tabla.item(0, 3).text() == "1"

    assert boton is not None
    assert not boton.isEnabled()

    tabla.setCurrentCell(0, 0)
    app.processEvents()
    assert boton.isEnabled()

    boton.click()
    app.processEvents()

    assert window._current_route == "customer_ledger"
    pagina = window.stack.currentWidget()
    assert isinstance(pagina, CustomerLedgerPage)
    assert pagina._current_client_id() == cliente.id

    window.close()
