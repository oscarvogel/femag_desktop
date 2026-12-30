"""
Regresion del issue #1133: las tarjetas del dialogo "Vencimientos de cobranzas"
muestran la exposicion neta por cliente (igual que el dashboard desde #952) y
no la suma bruta de los documentos. El listado y su total siguen mostrando el
importe bruto de cada documento.
"""

from datetime import date, timedelta

_APP = None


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


def _dialog():
    global _APP
    from PyQt5.QtWidgets import QApplication

    from app.ui.collection_due_report import CollectionDueReportDialog

    _APP = QApplication.instance() or QApplication([])
    return CollectionDueReportDialog()


def _cards(dialog) -> dict[str, str]:
    return {
        label.text().split(":")[0]: label.text()
        for label in dialog.summary_labels
    }


def test_issue_1133_vencido_neta_y_listado_bruto(db):
    from app.models.accounting import ClientAccountMovement

    today = date.today()
    client = _client("30999000101", "Cliente pago parcial 1133")
    _movement(client, amount=1000, due_date=today - timedelta(days=10), source_ref="1133-vencido")
    _movement(
        client,
        amount=-600,
        due_date=None,
        source_ref="1133-pago",
        movement_type=ClientAccountMovement.TYPE_PAYMENT,
    )

    dialog = _dialog()
    dialog.apply_dashboard_preset("overdue")

    assert dialog.summary_labels[0].text() == "Vencido: $ 400,00"
    assert dialog.table.rowCount() == 1
    assert dialog.table.item(0, 4).text() == "$ 1.000,00"
    assert dialog.summary_labels[4].text() == "Total listado (bruto): $ 1.000,00"
    dialog.close()


def test_issue_1133_cliente_pagado_o_con_credito_aporta_cero(db):
    from app.models.accounting import ClientAccountMovement

    today = date.today()
    pagado = _client("30999000102", "Cliente al dia 1133")
    _movement(pagado, amount=900, due_date=today - timedelta(days=1), source_ref="1133-pagado")
    _movement(
        pagado,
        amount=-900,
        due_date=None,
        source_ref="1133-pago-total",
        movement_type=ClientAccountMovement.TYPE_PAYMENT,
    )

    con_credito = _client("30999000103", "Cliente con credito 1133")
    _movement(con_credito, amount=500, due_date=today - timedelta(days=3), source_ref="1133-credito-doc")
    _movement(
        con_credito,
        amount=-800,
        due_date=None,
        source_ref="1133-credito",
        movement_type=ClientAccountMovement.TYPE_MANUAL_CREDIT,
    )

    dialog = _dialog()
    dialog.apply_dashboard_preset("overdue")

    assert dialog.summary_labels[0].text() == "Vencido: $ 0,00"
    # Los documentos siguen en el listado por su importe bruto.
    assert dialog.table.rowCount() == 2
    assert dialog.summary_labels[4].text() == "Total listado (bruto): $ 1.400,00"
    dialog.close()


def test_issue_1133_ventanas_en_cascada_igual_que_dashboard(db):
    from app.models.accounting import ClientAccountMovement
    from app.services.collection_exposure_service import CollectionExposureService
    from app.ui.dashboard import DashboardService

    today = date.today()
    client = _client("30999000104", "Cliente cascada 1133")
    _movement(client, amount=400, due_date=today - timedelta(days=5), source_ref="1133-cascada-vencido")
    _movement(client, amount=300, due_date=today, source_ref="1133-cascada-hoy")
    _movement(client, amount=200, due_date=today + timedelta(days=3), source_ref="1133-cascada-7")
    _movement(client, amount=500, due_date=today + timedelta(days=20), source_ref="1133-cascada-30")
    _movement(
        client,
        amount=-200,
        due_date=None,
        source_ref="1133-cascada-pago",
        movement_type=ClientAccountMovement.TYPE_PAYMENT,
    )
    # Documentos por 1400 menos pago 200 = saldo 1200. Vencido 400, remanente 800;
    # hoy 300, remanente 500; 7 dias 200; 30 dias (700 brutos) tope 500.

    dialog = _dialog()
    cards = _cards(dialog)
    assert cards["Vencido"] == "Vencido: $ 400,00"
    assert cards["Vence hoy"] == "Vence hoy: $ 300,00"
    assert cards["Próx. 7 días"] == "Próx. 7 días: $ 200,00"
    assert cards["Próx. 30 días"] == "Próx. 30 días: $ 500,00"

    exposure = CollectionExposureService().snapshot(today=today)
    snapshot = DashboardService().collection_snapshot(today=today)
    assert exposure.overdue_amount == snapshot["overdue_amount"] == 400
    assert exposure.due_today_amount == snapshot["due_today_amount"] == 300
    assert exposure.next_7_amount == snapshot["next_7_amount"] == 200
    assert exposure.next_30_amount == snapshot["next_30_amount"] == 500
    dialog.close()


def test_issue_1133_filtro_de_cliente_acota_las_tarjetas(db):
    today = date.today()
    cliente_a = _client("30999000105", "Cliente A 1133")
    _movement(cliente_a, amount=1000, due_date=today - timedelta(days=10), source_ref="1133-a")
    cliente_b = _client("30999000106", "Cliente B 1133")
    _movement(cliente_b, amount=500, due_date=today - timedelta(days=4), source_ref="1133-b")

    dialog = _dialog()
    assert dialog.summary_labels[0].text() == "Vencido: $ 1.500,00"

    index = dialog.client_combo.findData(cliente_a.id)
    assert index >= 0
    dialog.client_combo.setCurrentIndex(index)
    dialog.refresh()

    assert dialog.summary_labels[0].text() == "Vencido: $ 1.000,00"
    assert dialog.table.rowCount() == 1
    dialog.close()


def test_issue_1133_filtros_de_fecha_y_estado_no_cambian_las_tarjetas(db):
    today = date.today()
    client = _client("30999000107", "Cliente filtros 1133")
    _movement(client, amount=1000, due_date=today - timedelta(days=10), source_ref="1133-filtros-vencido")
    _movement(client, amount=300, due_date=today + timedelta(days=2), source_ref="1133-filtros-7")

    dialog = _dialog()
    dialog._set_range(today + timedelta(days=1), today + timedelta(days=7))
    dialog.status_combo.setCurrentIndex(0)
    dialog.refresh()

    cards = _cards(dialog)
    assert cards["Vencido"] == "Vencido: $ 1.000,00"
    assert cards["Próx. 7 días"] == "Próx. 7 días: $ 300,00"
    assert dialog.table.rowCount() == 1
    assert dialog.summary_labels[4].text() == "Total listado (bruto): $ 300,00"
    dialog.close()


def test_issue_1133_snapshot_por_cliente(db):
    from app.services.collection_exposure_service import CollectionExposureService

    today = date.today()
    cliente_a = _client("30999000108", "Cliente snapshot A 1133")
    _movement(cliente_a, amount=1000, due_date=today - timedelta(days=2), source_ref="1133-snap-a")
    cliente_b = _client("30999000109", "Cliente snapshot B 1133")
    _movement(cliente_b, amount=500, due_date=today - timedelta(days=2), source_ref="1133-snap-b")

    service = CollectionExposureService()
    assert service.snapshot(today=today).overdue_amount == 1500
    assert service.snapshot(today=today, client_id=cliente_a.id).overdue_amount == 1000
    assert service.snapshot(today=today, client_id=cliente_b.id).overdue_amount == 500


def test_issue_1133_dialogo_aclara_que_es_neto_y_que_es_bruto(db):
    from PyQt5.QtWidgets import QLabel

    dialog = _dialog()
    texts = [label.text() for label in dialog.findChildren(QLabel)]
    assert any("exposición neta por cliente" in text for text in texts)
    assert any("importe bruto" in text for text in texts)
    assert "exposición" in dialog.summary_labels[0].toolTip().lower()
    assert "bruta" in dialog.summary_labels[4].toolTip().lower()
    dialog.close()
