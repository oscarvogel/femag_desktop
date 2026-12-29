"""#981/#1088: el preflight F150 estricto detecta campos invalidos o ficticios.

La emision ya no exige los datos del F150 (#1088): el remito emite y el
preflight estricto (``require_issued=False``) sobre el remito emitido sigue
reportando los campos vacios, solo espacios o con relleno "Sin especificar".
El borrador se sigue creando, guardando y editando con las validaciones
normales de borrador. Los remitos ya emitidos conservan su validacion
historica al generar: no se reescriben ni se les agregan restricciones nuevas.
"""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal

import pytest

from app.models.audit import AuditLog
from app.models.remittances import Remittance, RemittanceSeries
from app.models.system import AppParameter
from app.services.f150_batch_service import F150BatchService
from app.services.remittance_service import RemittanceSeriesService, RemittanceService
from tests.conftest import _f150_ready_master_data


def _series(next_number: int = 500) -> RemittanceSeries:
    return RemittanceSeriesService("admin").save(
        name=f"Talonario 981 {next_number}",
        point_of_sale="0001",
        next_number=next_number,
        is_default=True,
    )


def _draft(data, series: RemittanceSeries) -> Remittance:
    return RemittanceService("admin").create_manual(
        client=data["client"],
        delivery_address=data["address"],
        carrier=data["carrier"],
        truck=data["truck"],
        driver=data["driver"],
        series=series,
        remittance_date=date(2026, 11, 26),
        items=[{"product": data["product"], "quantity": Decimal("10")}],
    )


def _emitted_issues(draft, series, *expected: str) -> list[str]:
    """Emite el borrador (#1088) y devuelve los faltantes del preflight estricto."""
    initial_number = RemittanceSeries.get_by_id(series.id).next_number
    emitted = RemittanceService("admin").issue(draft)
    assert emitted.status == Remittance.STATUS_ISSUED
    assert RemittanceSeries.get_by_id(series.id).next_number == initial_number + 1
    assert (
        AuditLog.select()
        .where(
            (AuditLog.record_ref == f"Remittance:{draft.id}")
            & (AuditLog.action == "emitir")
        )
        .count()
        == 1
    )
    issues = F150BatchService.validation_issues(emitted, require_issued=False)
    for text in expected:
        assert any(text in issue for issue in issues), issues
    return issues


def test_whitespace_client_cuit_is_reported(db):
    data = _f150_ready_master_data()
    data["client"].cuit = " \t\n "
    data["client"].save()
    series = _series()

    issues = _emitted_issues(_draft(data, series), series, "falta CUIT del cliente")

    assert not any("inválido" in issue for issue in issues)


def test_letter_client_cuit_is_reported(db):
    data = _f150_ready_master_data()
    data["client"].cuit = "20-ABC-12345678-9"
    data["client"].save()
    series = _series()

    _emitted_issues(
        _draft(data, series),
        series,
        "CUIT del cliente inválido (se esperan 11 dígitos)",
    )


def test_whitespace_carrier_cuit_is_reported(db):
    data = _f150_ready_master_data()
    data["carrier"].cuit = "\t \n"
    data["carrier"].save()
    series = _series()

    _emitted_issues(
        _draft(data, series), series, "falta transportista con CUIT"
    )


def test_invalid_carrier_cuit_is_reported(db):
    data = _f150_ready_master_data()
    data["carrier"].cuit = "ABC"
    data["carrier"].save()
    series = _series()

    _emitted_issues(
        _draft(data, series),
        series,
        "CUIT del transportista inválido (se esperan 11 dígitos)",
    )


@pytest.mark.parametrize("domain", [" \t\n", "Sin especificar", "---"])
def test_missing_or_fictitious_truck_domain_is_reported(db, domain):
    data = _f150_ready_master_data()
    data["truck"].domain = domain
    data["truck"].save()
    series = _series()

    _emitted_issues(_draft(data, series), series, "falta camion")


def test_whitespace_carrier_codes_is_reported(db):
    data = _f150_ready_master_data()
    data["carrier"].tipo = " \t"
    data["carrier"].codigo = "Sin especificar"
    data["carrier"].save()
    series = _series()

    _emitted_issues(
        _draft(data, series),
        series,
        "transportista: falta tipo",
        "transportista: falta código",
    )


def test_placeholder_carrier_and_driver_fiscal_address_is_reported(db):
    data = _f150_ready_master_data()
    data["carrier"].fiscal_address = None
    data["carrier"].address = "Sin especificar"
    data["carrier"].save()
    data["driver"].fiscal_address = None
    data["driver"].address = " \t\n"
    data["driver"].save()
    series = _series()

    _emitted_issues(
        _draft(data, series),
        series,
        "transportista: falta domicilio fiscal",
        "chofer: falta domicilio fiscal",
    )


def test_whitespace_truck_types_is_reported(db):
    data = _f150_ready_master_data()
    data["truck"].trailer_domain = "AC456EF"
    data["truck"].chassis_type = " \t"
    data["truck"].trailer_type = "Sin especificar"
    data["truck"].save()
    series = _series()

    _emitted_issues(
        _draft(data, series),
        series,
        "camión: falta tipo de chasis",
        "camión: falta tipo de acoplado",
    )


def test_whitespace_product_rubros_and_unit_is_reported(db):
    data = _f150_ready_master_data()
    data["product"].rh1 = " \t"
    data["product"].rh2 = "Sin especificar"
    data["product"].unidad_dgr = "\n"
    data["product"].save()
    series = _series()

    _emitted_issues(
        _draft(data, series),
        series,
        "sin rubros DGR",
        "sin unidad DGR",
    )


def test_whitespace_names_is_reported(db):
    data = _f150_ready_master_data()
    data["client"].name = " \t\n"
    data["client"].save()
    data["carrier"].name = "Sin especificar"
    data["carrier"].save()
    data["driver"].name = "\n"
    data["driver"].save()
    series = _series()

    _emitted_issues(
        _draft(data, series),
        series,
        "falta nombre del cliente",
        "transportista: falta nombre",
        "chofer: falta nombre",
    )


def test_whitespace_origin_parameter_is_reported(db):
    data = _f150_ready_master_data()
    AppParameter.update(
        value=json.dumps({"locality_code": " \t\n "})
    ).where(AppParameter.key == "f150.origin").execute()
    series = _series()

    _emitted_issues(
        _draft(data, series),
        series,
        "falta origen DGR (parámetro f150.origin)",
    )


def test_valid_legacy_values_still_emit(db):
    data = _f150_ready_master_data()
    data["client"].cuit = "30-71234567-8"
    data["client"].save()
    data["carrier"].cuit = "30 777 777 770"
    data["carrier"].save()
    data["truck"].domain = "AB 123 CD"
    data["truck"].save()
    data["product"].rh4 = "0"
    data["product"].save()
    series = _series()

    issued = RemittanceService("admin").issue(_draft(data, series))

    assert issued.status == Remittance.STATUS_ISSUED
    assert RemittanceSeries.get_by_id(series.id).next_number == 501
    assert F150BatchService.validation_issues(issued) == []


def test_draft_with_invalid_fields_saves_and_edits(db):
    data = _f150_ready_master_data()
    data["client"].cuit = " \t"
    data["client"].save()
    data["carrier"].codigo = "Sin especificar"
    data["carrier"].save()
    data["product"].rh1 = " \t"
    data["product"].save()
    series = _series()

    service = RemittanceService("admin")
    draft = _draft(data, series)
    reopened = Remittance.get_by_id(draft.id)
    updated = service.update_draft(reopened, observations="Sigue en borrador")

    assert updated.observations == "Sigue en borrador"
    assert updated.client_cuit == " \t"
    assert updated.carrier.codigo == "Sin especificar"
    _emitted_issues(updated, series, "falta CUIT del cliente")


def test_all_missing_reported_together(db):
    data = _f150_ready_master_data()
    data["client"].cuit = " \t"
    data["client"].save()
    data["carrier"].cuit = "Sin especificar"
    data["carrier"].codigo = " \t"
    data["carrier"].save()
    data["truck"].domain = " \t"
    data["truck"].chassis_type = "Sin especificar"
    data["truck"].save()
    data["product"].rh2 = " \t"
    data["product"].unidad_dgr = "Sin especificar"
    data["product"].save()
    series = _series()

    issues = _emitted_issues(
        _draft(data, series),
        series,
        "falta CUIT del cliente",
        "falta transportista con CUIT",
        "falta camion",
        "transportista: falta código",
        "camión: falta tipo de chasis",
        "sin rubros DGR",
        "sin unidad DGR",
    )

    assert len(issues) >= 7


def test_ui_emits_with_whitespace_fields_without_warning(db, tmp_path, monkeypatch):
    from PyQt5.QtWidgets import QApplication, QFileDialog, QMessageBox

    from app.ui.remittances import RemittancesPage

    data = _f150_ready_master_data()
    data["client"].cuit = " \t"
    data["client"].save()
    data["carrier"].codigo = "Sin especificar"
    data["carrier"].save()
    series = _series()
    draft = _draft(data, series)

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
    # Los valores ficticios solo los detecta el preflight estricto, asi que
    # el modo emitido ofrece guardar el F150: se cancela el selector.
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_a, **_k: ("", ""))

    page._issue()
    app.processEvents()

    assert warnings == []
    assert infos and infos[0][0] == "Remito emitido"
    emitted = Remittance.get_by_id(draft.id)
    assert emitted.status == Remittance.STATUS_ISSUED
    issues = F150BatchService.validation_issues(emitted, require_issued=False)
    assert "falta CUIT del cliente" in issues
    assert "transportista: falta código" in issues
    assert list(tmp_path.iterdir()) == []
