from datetime import date


def _crear_remito(data, user, *, fecha, numero=None, emitir=False):
    from app.services.remittance_service import RemittanceService

    service = RemittanceService(user)
    remittance = service.create_manual(
        client=data["client"],
        delivery_address=data["address"],
        carrier=data["carrier"],
        truck=data["truck"],
        driver=data["driver"],
        physical_point_of_sale="0001" if numero else None,
        physical_number=numero,
        remittance_date=fecha,
        items=[{"product": data["product"], "quantity": 1}],
    )
    if emitir:
        remittance = service.issue(remittance)
    return remittance


def _ids(page):
    from PyQt5.QtCore import Qt

    return [
        page.table.item(row, 0).data(Qt.UserRole)
        for row in range(page.table.rowCount())
    ]


_APP = None


def _page(tmp_path, user):
    global _APP
    from PyQt5.QtWidgets import QApplication

    from app.ui.remittances import RemittancesPage

    _APP = QApplication.instance() or QApplication([])
    page = RemittancesPage(
        current_user=user, output_dir=tmp_path, f150_output_dir=tmp_path
    )
    _APP.processEvents()
    return page


def _escenario(db):
    """Remitos con fechas y estados mezclados, creados en orden adverso (#1090)."""
    from tests.conftest import _f150_ready_master_data

    data = _f150_ready_master_data()
    emitted_dec = _crear_remito(
        data, "ui_orden", fecha=date(2026, 12, 21), numero="11122", emitir=True
    )
    emitted_oct = _crear_remito(
        data, "ui_orden", fecha=date(2026, 10, 2), numero="10865", emitir=True
    )
    draft_oct = _crear_remito(
        data, "ui_orden", fecha=date(2026, 10, 2), numero="10866"
    )
    draft_ene = _crear_remito(data, "ui_orden", fecha=date(2026, 1, 2))
    draft_dic25 = _crear_remito(data, "ui_orden", fecha=date(2025, 12, 30))
    return {
        "emitted_dec": emitted_dec,
        "emitted_oct": emitted_oct,
        "draft_oct": draft_oct,
        "draft_ene": draft_ene,
        "draft_dic25": draft_dic25,
    }


def test_por_defecto_faltantes_primero_y_por_fecha(db, tmp_path):
    """Borradores por fecha ascendente; el resto por fecha descendente.

    El remito de octubre emitido hoy (caso Gabriela) no queda arriba de los
    de diciembre: cae en su lugar por fecha. Las fechas se ordenan por
    calendario, no por el texto dd/mm/aaaa.
    """
    from app.models.remittances import Remittance

    r = _escenario(db)
    page = _page(tmp_path, "ui_orden")

    assert page.table.rowCount() == 5
    assert _ids(page) == [
        r["draft_dic25"].id,
        r["draft_ene"].id,
        r["draft_oct"].id,
        r["emitted_dec"].id,
        r["emitted_oct"].id,
    ]
    # La columna Estado muestra el estado real de cada fila.
    estados = [page.table.item(row, 5).text() for row in range(5)]
    assert estados == [Remittance.STATUS_DRAFT] * 3 + [Remittance.STATUS_ISSUED] * 2


def test_emitir_un_borrador_lo_ubica_en_su_fecha(db, tmp_path):
    """Al emitir el remito de octubre deja de estar entre los faltantes."""
    from app.services.remittance_service import RemittanceService

    r = _escenario(db)
    RemittanceService("ui_orden").issue(r["draft_oct"])
    page = _page(tmp_path, "ui_orden")

    assert _ids(page) == [
        r["draft_dic25"].id,
        r["draft_ene"].id,
        r["emitted_dec"].id,
        r["draft_oct"].id,
        r["emitted_oct"].id,
    ]


def test_clic_en_encabezado_ordena_por_columna_y_conserva_el_orden(db, tmp_path):
    """Clic en Fecha ordena cronológicamente (asc/desc) y refresh lo conserva."""
    from PyQt5.QtCore import Qt

    r = _escenario(db)
    page = _page(tmp_path, "ui_orden")
    header = page.table.horizontalHeader()

    header.sectionClicked.emit(2)
    assert header.isSortIndicatorShown()
    assert header.sortIndicatorSection() == 2
    assert header.sortIndicatorOrder() == Qt.AscendingOrder
    assert _ids(page) == [
        r["draft_dic25"].id,
        r["draft_ene"].id,
        r["emitted_oct"].id,
        r["draft_oct"].id,
        r["emitted_dec"].id,
    ]

    page.refresh()
    assert _ids(page) == [
        r["draft_dic25"].id,
        r["draft_ene"].id,
        r["emitted_oct"].id,
        r["draft_oct"].id,
        r["emitted_dec"].id,
    ]

    header.sectionClicked.emit(2)
    assert header.sortIndicatorOrder() == Qt.DescendingOrder
    assert _ids(page) == [
        r["emitted_dec"].id,
        r["draft_oct"].id,
        r["emitted_oct"].id,
        r["draft_ene"].id,
        r["draft_dic25"].id,
    ]

    # Otra columna: Estado agrupa por Borrador primero y desempata por interno.
    header.sectionClicked.emit(5)
    assert header.sortIndicatorSection() == 5
    assert header.sortIndicatorOrder() == Qt.AscendingOrder
    assert _ids(page) == [
        r["draft_oct"].id,
        r["draft_ene"].id,
        r["draft_dic25"].id,
        r["emitted_dec"].id,
        r["emitted_oct"].id,
    ]
