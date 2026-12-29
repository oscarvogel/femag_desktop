"""#1088: emitir el remito sin exigir los datos del F150.

La emision valida solo los datos propios del remito. Los faltantes del F150
(CUIT con formato invalido, tipos de chasis/acoplado, domicilios fiscales,
rubros DGR, etc.) quedan pendientes y se detectan al generar el TXT.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from app.models.audit import AuditLog
from app.models.remittances import Remittance, RemittanceSeries
from app.services.f150_batch_service import F150BatchService, F150ValidationError
from app.services.remittance_service import RemittanceSeriesService, RemittanceService
from tests.conftest import _f150_ready_master_data


def _audit_emitir_count(remittance_id: int) -> int:
    return (
        AuditLog.select()
        .where(
            (AuditLog.record_ref == f"Remittance:{remittance_id}")
            & (AuditLog.action == "emitir")
        )
        .count()
    )


def test_real_case_consumidor_final_without_truck_types_emits(db, tmp_path):
    """Factura B real: CUIT de relleno y camion con acoplado sin tipos."""
    data = _f150_ready_master_data()
    client = data["client"]
    client.name = "CONSUMIDOR FINAL"
    client.cuit = "0"
    client.save()
    truck = data["truck"]
    truck.trailer_domain = "AC456EF"
    truck.chassis_type = None
    truck.trailer_type = None
    truck.save()
    series = RemittanceSeriesService("admin").save(
        name="Talonario 1088",
        point_of_sale="0001",
        next_number=10865,
        is_default=True,
    )
    draft = RemittanceService("admin").create_manual(
        client=client,
        delivery_address=data["address"],
        carrier=data["carrier"],
        truck=truck,
        trailer_domain="AC456EF",
        driver=data["driver"],
        series=series,
        remittance_date=date(2026, 12, 21),
        items=[{"product": data["product"], "quantity": Decimal("10")}],
    )

    emitted = RemittanceService("admin").issue(draft)

    assert emitted.status == Remittance.STATUS_ISSUED
    assert emitted.physical_point_of_sale == "0001"
    assert emitted.physical_number == "00010865"
    assert RemittanceSeries.get_by_id(series.id).next_number == 10866
    assert _audit_emitir_count(draft.id) == 1
    assert emitted.items[0].unit_price is not None

    issues = F150BatchService.validation_issues(emitted, require_issued=False)
    assert issues == [
        "CUIT del cliente inválido (se esperan 11 dígitos)",
        "camión: falta tipo de chasis",
        "camión: falta tipo de acoplado",
    ]

    output = tmp_path / "f150-1088.TXT"
    with pytest.raises(F150ValidationError) as error:
        F150BatchService("admin").generate([emitted], output)
    assert "camión: falta tipo de chasis" in str(error.value)
    assert "camión: falta tipo de acoplado" in str(error.value)
    assert not output.exists()


def test_own_validation_rejection_consumes_no_number_and_audits_nothing(db):
    data = _f150_ready_master_data()
    series = RemittanceSeriesService("admin").save(
        name="Talonario 1088 rechazo",
        point_of_sale="0001",
        next_number=42,
        is_default=True,
    )
    service = RemittanceService("admin")
    draft = service.create_manual(
        client=data["client"],
        delivery_address=data["address"],
        carrier=data["carrier"],
        truck=data["truck"],
        driver=data["driver"],
        series=series,
        items=[{"product": data["product"], "quantity": Decimal("1")}],
    )

    data["client"].cuit = None
    data["client"].save()
    with pytest.raises(
        ValueError, match="El cliente debe tener CUIT antes de emitir el remito"
    ):
        service.issue(draft)

    current = Remittance.get_by_id(draft.id)
    assert current.status == Remittance.STATUS_DRAFT
    assert current.physical_point_of_sale is None
    assert current.physical_number is None
    assert current.issued_by is None
    assert RemittanceSeries.get_by_id(series.id).next_number == 42
    assert _audit_emitir_count(draft.id) == 0

    # Corregido el cliente, un camion sin dominio tambien rechaza sin consumir.
    data["client"].cuit = "30712345678"
    data["client"].save()
    data["truck"].domain = ""
    data["truck"].save()
    with pytest.raises(
        ValueError, match="Debe asignar un camión antes de emitir el remito"
    ):
        service.issue(Remittance.get_by_id(draft.id))

    current = Remittance.get_by_id(draft.id)
    assert current.status == Remittance.STATUS_DRAFT
    assert current.physical_number is None
    assert RemittanceSeries.get_by_id(series.id).next_number == 42
    assert _audit_emitir_count(draft.id) == 0


def test_ui_issue_with_incomplete_f150_emits_printable_and_no_f150_dialog(
    db, tmp_path, monkeypatch
):
    from PyQt5.QtWidgets import QApplication, QFileDialog, QMessageBox

    from app.services.remittance_print_service import RemittancePrintService
    from app.ui.remittances import RemittancesPage

    data = _f150_ready_master_data()
    service = RemittanceService("admin")
    draft = service.create_manual(
        client=data["client"],
        delivery_address=data["address"],
        carrier=data["carrier"],
        truck=data["truck"],
        driver=data["driver"],
        physical_point_of_sale="0001",
        physical_number="00001088",
        items=[{"product": data["product"], "quantity": Decimal("1")}],
    )
    data["carrier"].address = None
    data["carrier"].save()
    data["driver"].locality = None
    data["driver"].save()

    app = QApplication.instance() or QApplication([])
    page = RemittancesPage(
        current_user="admin", output_dir=tmp_path, f150_output_dir=tmp_path
    )
    monkeypatch.setattr(page, "_selected", lambda: Remittance.get_by_id(draft.id))
    monkeypatch.setattr(page, "_confirm_emit_remittance", lambda _remittance: True)
    warnings = []
    infos = []
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        lambda _parent, title, text: warnings.append((title, text)),
    )
    monkeypatch.setattr(
        QMessageBox,
        "information",
        lambda _parent, title, text: infos.append((title, text)),
    )
    asked_paths = []
    monkeypatch.setattr(
        QFileDialog,
        "getSaveFileName",
        lambda *_args, **_kwargs: (asked_paths.append(True) or ("", "")),
    )

    page._issue()
    app.processEvents()

    assert warnings == []
    assert [title for title, _text in infos] == ["Remito emitido"]
    assert asked_paths == []
    emitted = Remittance.get_by_id(draft.id)
    assert emitted.status == Remittance.STATUS_ISSUED
    assert F150BatchService.validation_issues(emitted)

    output = tmp_path / "remito_0001_00001088.pdf"
    result = RemittancePrintService(current_user="admin").export_preprinted(
        emitted, output
    )
    assert result.exists()
