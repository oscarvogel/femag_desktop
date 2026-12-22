"""Issue #1092: al guardar el remito, ofrecer emitir y abrir el PDF para imprimir."""


def _crear_borrador(user):
    from app.services.remittance_service import RemittanceService
    from tests.conftest import _f150_ready_master_data

    data = _f150_ready_master_data()
    remittance = RemittanceService(user).create_manual(
        client=data["client"],
        delivery_address=data["address"],
        carrier=data["carrier"],
        truck=data["truck"],
        driver=data["driver"],
        physical_point_of_sale="0001",
        physical_number="00001068",
        items=[{"product": data["product"], "quantity": 1}],
    )
    return data, remittance


def _crear_pagina(user, tmp_path):
    from PyQt5.QtWidgets import QApplication

    from app.ui.remittances import RemittancesPage

    app = QApplication.instance() or QApplication([])
    app.processEvents()
    page = RemittancesPage(current_user=user, output_dir=tmp_path, f150_output_dir=tmp_path)
    # Sin esta referencia, el wrapper de QApplication se libera al salir del
    # helper y Qt borra los widgets de nivel superior (incluida la pagina).
    page._qapplication_ref = app
    return page


def _capturar_avisos(monkeypatch):
    from PyQt5.QtWidgets import QMessageBox

    infos = []
    warnings = []
    monkeypatch.setattr(
        QMessageBox,
        "information",
        lambda *args, **kwargs: infos.append((args[1], args[2])),
    )
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        lambda *args, **kwargs: warnings.append((args[1], args[2])),
    )
    return infos, warnings


def _instalar_confirmacion(monkeypatch, respuesta):
    """Simula la caja modal sin dejarla abierta: captura su configuracion real."""
    from PyQt5.QtWidgets import QDialog, QMessageBox

    capturado = {}
    elegidos = {}

    def fake_exec(box):
        capturado["title"] = box.windowTitle()
        capturado["text"] = box.text()
        capturado["object_name"] = box.objectName()
        capturado["icon"] = box.icon()
        default = box.defaultButton()
        capturado["default_text"] = default.text() if default is not None else None
        capturado["buttons"] = {
            button.text(): box.buttonRole(button) for button in box.buttons()
        }
        if respuesta is not None:
            elegidos[id(box)] = next(
                (button for button in box.buttons() if button.text() == respuesta), None
            )
        return QDialog.Accepted

    monkeypatch.setattr(QMessageBox, "exec_", fake_exec)
    monkeypatch.setattr(
        QMessageBox, "clickedButton", lambda box: elegidos.get(id(box))
    )
    return capturado


def _instalar_dialogo_falso(monkeypatch, resultado, remittance_expuesto=None):
    from app.ui import remittances as remittances_ui

    class FakeDialog:
        def __init__(self, *args, **kwargs):
            self.remittance = kwargs.get("remittance", remittance_expuesto)

        def exec_(self):
            return resultado

    monkeypatch.setattr(remittances_ui, "RemittanceDialog", FakeDialog)


def _auditorias_emitir(remittance_id):
    from app.models.audit import AuditLog

    return list(
        AuditLog.select().where(
            (AuditLog.record_ref == f"Remittance:{remittance_id}")
            & (AuditLog.action == "emitir")
        )
    )


def _preparar_capturas(monkeypatch, page):
    opened = []
    generated = []
    monkeypatch.setattr(page, "_open_pdf", opened.append)
    monkeypatch.setattr(page, "_generate_f150_after_emit", generated.append)
    return opened, generated


def test_guardar_nuevo_y_emitir_e_imprimir_abre_pdf_al_guardar(db, tmp_path, monkeypatch):
    from PyQt5.QtWidgets import QDialog

    from app.models.remittances import Remittance

    _, draft = _crear_borrador("issue1092_new_emit")
    page = _crear_pagina("issue1092_new_emit", tmp_path)
    infos, warnings = _capturar_avisos(monkeypatch)
    opened, generated = _preparar_capturas(monkeypatch, page)
    _instalar_dialogo_falso(monkeypatch, QDialog.Accepted, draft)
    capturado = _instalar_confirmacion(monkeypatch, "Emitir e imprimir")

    page._new()

    emitted = Remittance.get_by_id(draft.id)
    assert emitted.status == Remittance.STATUS_ISSUED
    assert len(_auditorias_emitir(draft.id)) == 1
    expected_pdf = tmp_path / "remito_0001_00001068.pdf"
    assert (
        expected_pdf
        == tmp_path
        / f"remito_{emitted.physical_point_of_sale}_{emitted.physical_number}.pdf"
    )
    assert expected_pdf.exists()
    assert opened == [expected_pdf]
    assert [remittance.id for remittance in generated] == [draft.id]
    assert "Remito emitido" not in [title for title, _text in infos]
    assert warnings == []
    assert capturado["title"] == "Emitir remito"
    assert draft.remittance_number in capturado["text"]


def test_guardar_nuevo_solo_guardar_no_emite_ni_imprime(db, tmp_path, monkeypatch):
    from PyQt5.QtWidgets import QDialog

    from app.models.remittances import Remittance

    _, draft = _crear_borrador("issue1092_new_only_save")
    page = _crear_pagina("issue1092_new_only_save", tmp_path)
    infos, warnings = _capturar_avisos(monkeypatch)
    opened, generated = _preparar_capturas(monkeypatch, page)
    _instalar_dialogo_falso(monkeypatch, QDialog.Accepted, draft)
    capturado = _instalar_confirmacion(monkeypatch, "Solo guardar")

    page._new()

    assert Remittance.get_by_id(draft.id).status == Remittance.STATUS_DRAFT
    assert _auditorias_emitir(draft.id) == []
    assert opened == []
    assert generated == []
    assert not (tmp_path / "remito_0001_00001068.pdf").exists()
    assert list(tmp_path.glob("*.pdf")) == []
    assert capturado["title"] == "Emitir remito"
    assert warnings == []
    assert "Remito emitido" not in [title for title, _text in infos]


def test_editar_borrador_y_emitir_e_imprimir_al_guardar(db, tmp_path, monkeypatch):
    from PyQt5.QtWidgets import QDialog

    from app.models.remittances import Remittance

    _, draft = _crear_borrador("issue1092_edit_emit")
    page = _crear_pagina("issue1092_edit_emit", tmp_path)
    page.table.selectRow(0)
    infos, warnings = _capturar_avisos(monkeypatch)
    opened, generated = _preparar_capturas(monkeypatch, page)
    _instalar_dialogo_falso(monkeypatch, QDialog.Accepted)
    _instalar_confirmacion(monkeypatch, "Emitir e imprimir")

    page._edit()

    assert Remittance.get_by_id(draft.id).status == Remittance.STATUS_ISSUED
    assert len(_auditorias_emitir(draft.id)) == 1
    expected_pdf = tmp_path / "remito_0001_00001068.pdf"
    assert expected_pdf.exists()
    assert opened == [expected_pdf]
    assert [remittance.id for remittance in generated] == [draft.id]
    assert "Remito emitido" not in [title for title, _text in infos]
    assert warnings == []


def test_dialogo_cancelado_no_pide_confirmacion_ni_emite(db, tmp_path, monkeypatch):
    from PyQt5.QtWidgets import QDialog

    from app.models.remittances import Remittance

    _, draft = _crear_borrador("issue1092_cancel")
    page = _crear_pagina("issue1092_cancel", tmp_path)
    _capturar_avisos(monkeypatch)
    opened, generated = _preparar_capturas(monkeypatch, page)
    _instalar_dialogo_falso(monkeypatch, QDialog.Rejected, draft)
    capturado = _instalar_confirmacion(monkeypatch, "Emitir e imprimir")

    page._new()

    assert capturado == {}
    assert Remittance.get_by_id(draft.id).status == Remittance.STATUS_DRAFT
    assert _auditorias_emitir(draft.id) == []
    assert opened == []
    assert generated == []


def test_emision_rechazada_por_validacion_avisa_y_queda_borrador(
    db, tmp_path, monkeypatch
):
    from PyQt5.QtWidgets import QDialog

    from app.models.remittances import Remittance

    data, draft = _crear_borrador("issue1092_invalid")
    # Dato guardado en el maestro despues de guardar el borrador: la emision
    # refresca snapshots desde el maestro y debe rechazar.
    data["client"].cuit = None
    data["client"].save()
    page = _crear_pagina("issue1092_invalid", tmp_path)
    _infos, warnings = _capturar_avisos(monkeypatch)
    opened, generated = _preparar_capturas(monkeypatch, page)
    _instalar_dialogo_falso(monkeypatch, QDialog.Accepted, draft)
    _instalar_confirmacion(monkeypatch, "Emitir e imprimir")

    page._new()

    assert [title for title, _text in warnings] == ["Emitir remito"]
    assert "CUIT" in warnings[0][1]
    assert Remittance.get_by_id(draft.id).status == Remittance.STATUS_DRAFT
    assert _auditorias_emitir(draft.id) == []
    assert opened == []
    assert generated == []
    assert not (tmp_path / "remito_0001_00001068.pdf").exists()


def test_fallo_de_impresion_tras_emitir_avisa_y_no_abre_pdf(
    db, tmp_path, monkeypatch
):
    from PyQt5.QtWidgets import QDialog

    from app.models.remittances import Remittance
    from app.services.remittance_print_service import RemittancePrintService

    _, draft = _crear_borrador("issue1092_print_fail")
    page = _crear_pagina("issue1092_print_fail", tmp_path)
    _infos, warnings = _capturar_avisos(monkeypatch)
    opened, generated = _preparar_capturas(monkeypatch, page)
    _instalar_dialogo_falso(monkeypatch, QDialog.Accepted, draft)
    _instalar_confirmacion(monkeypatch, "Emitir e imprimir")

    def export_failing(_self, _remittance, _output):
        raise RuntimeError("fallo de impresora de prueba")

    monkeypatch.setattr(RemittancePrintService, "export_preprinted", export_failing)

    page._new()

    assert Remittance.get_by_id(draft.id).status == Remittance.STATUS_ISSUED
    assert len(_auditorias_emitir(draft.id)) == 1
    assert warnings == [("Imprimir remito", "fallo de impresora de prueba")]
    assert opened == []
    assert [remittance.id for remittance in generated] == [draft.id]


def test_confirmacion_real_defecto_solo_guardar_y_cierre_sin_click_no_emite(
    db, tmp_path, monkeypatch
):
    from PyQt5.QtWidgets import QMessageBox

    from app.models.remittances import Remittance

    _, draft = _crear_borrador("issue1092_confirm_config")
    page = _crear_pagina("issue1092_confirm_config", tmp_path)
    _capturar_avisos(monkeypatch)
    opened, generated = _preparar_capturas(monkeypatch, page)
    capturado = _instalar_confirmacion(monkeypatch, None)

    page._offer_emit_after_save(None)
    assert capturado == {}

    page._offer_emit_after_save(draft)

    assert capturado["object_name"] == "emitRemittanceAfterSaveDialog"
    assert capturado["title"] == "Emitir remito"
    assert capturado["icon"] == QMessageBox.Question
    assert capturado["text"] == (
        f"El remito {draft.remittance_number} quedó guardado. "
        "¿Emitirlo ahora y dejarlo listo para imprimir?"
    )
    assert capturado["buttons"] == {
        "Emitir e imprimir": QMessageBox.AcceptRole,
        "Solo guardar": QMessageBox.RejectRole,
    }
    assert capturado["default_text"] == "Solo guardar"
    # Sin clickear "Emitir e imprimir" (cierre/Escape): no emite.
    assert Remittance.get_by_id(draft.id).status == Remittance.STATUS_DRAFT
    assert _auditorias_emitir(draft.id) == []
    assert opened == []
    assert generated == []
