"""Remitos: conservar el remito elegido al refrescar y confirmar antes de emitir."""

from datetime import date, timedelta
from decimal import Decimal

import pytest

_APP = None


def _app():
    global _APP
    from PyQt5.QtWidgets import QApplication

    _APP = QApplication.instance() or QApplication([])
    _APP.processEvents()
    return _APP


def _maestros():
    from tests.conftest import _f150_ready_master_data

    return _f150_ready_master_data()


def _crear_remito(data, user, *, fecha=date(2026, 6, 1), numero=None, emitir=False):
    from app.services.remittance_service import RemittanceService

    service = RemittanceService(user)
    kwargs = {
        "client": data["client"],
        "delivery_address": data["address"],
        "carrier": data["carrier"],
        "truck": data["truck"],
        "driver": data["driver"],
        "remittance_date": fecha,
        "items": [{"product": data["product"], "quantity": Decimal("1")}],
    }
    if numero is not None:
        kwargs["physical_point_of_sale"] = "0001"
        kwargs["physical_number"] = numero
    remittance = service.create_manual(**kwargs)
    if emitir:
        remittance = service.issue(remittance)
    return remittance


def _pagina(user, tmp_path):
    app = _app()
    from app.ui.remittances import RemittancesPage

    page = RemittancesPage(
        current_user=user, output_dir=tmp_path, f150_output_dir=tmp_path
    )
    # Sin esta referencia el wrapper de QApplication se libera y Qt borra la pagina.
    page._qapplication_ref = app
    app.processEvents()
    return page


def _fila_de(page, remittance_id):
    from PyQt5.QtCore import Qt

    for row in range(page.table.rowCount()):
        item = page.table.item(row, 0)
        if item is not None and item.data(Qt.UserRole) == remittance_id:
            return row
    raise AssertionError(f"Remito {remittance_id} no esta en la lista")


def _seleccionar(page, remittance_id):
    row = _fila_de(page, remittance_id)
    page.table.setCurrentCell(row, 0)
    page.table.selectRow(row)
    return row


def _capturar_cuadros(monkeypatch, *, respuestas=None, al_abrir=None):
    """Simula los QMessageBox modales capturando su configuracion real."""
    from PyQt5.QtWidgets import QDialog, QMessageBox

    respuestas = respuestas or {}
    cuadros = []
    elegidos = {}

    def fake_exec(box):
        default = box.defaultButton()
        escape = box.escapeButton()
        cuadros.append(
            {
                "object_name": box.objectName(),
                "title": box.windowTitle(),
                "text": box.text(),
                "icon": box.icon(),
                "buttons": {
                    button.text(): box.buttonRole(button) for button in box.buttons()
                },
                "default_text": default.text() if default is not None else None,
                "escape_text": escape.text() if escape is not None else None,
            }
        )
        if al_abrir is not None:
            al_abrir(box)
        texto = respuestas.get(box.objectName())
        if texto is not None:
            elegidos[id(box)] = next(
                (button for button in box.buttons() if button.text() == texto), None
            )
        return QDialog.Accepted

    monkeypatch.setattr(QMessageBox, "exec_", fake_exec)
    monkeypatch.setattr(
        QMessageBox, "clickedButton", lambda box: elegidos.get(id(box))
    )
    return cuadros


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


def _auditorias_emitir(remittance_id):
    from app.models.audit import AuditLog

    return list(
        AuditLog.select().where(
            (AuditLog.record_ref == f"Remittance:{remittance_id}")
            & (AuditLog.action == "emitir")
        )
    )


def test_refresh_conserva_seleccion_tras_insertar_borrador_mas_antiguo(
    db, tmp_path
):
    from PyQt5.QtCore import Qt

    data = _maestros()
    elegido = _crear_remito(data, "ui_sel_ins", fecha=date(2026, 6, 1))
    page = _pagina("ui_sel_ins", tmp_path)
    fila_inicial = _seleccionar(page, elegido.id)
    assert page._selected().id == elegido.id

    _crear_remito(data, "ui_sel_ins", fecha=date(2026, 1, 1))
    page.refresh()

    fila_nueva = _fila_de(page, elegido.id)
    assert fila_nueva != fila_inicial
    assert page.table.currentRow() == fila_nueva
    assert page.table.item(fila_nueva, 0).data(Qt.UserRole) == elegido.id
    assert page._selected().id == elegido.id


def test_refresh_conserva_seleccion_tras_cambiar_de_estado(db, tmp_path):
    from app.models.remittances import Remittance
    from app.services.remittance_service import RemittanceService

    data = _maestros()
    elegido = _crear_remito(
        data, "ui_sel_estado", fecha=date(2026, 6, 1), numero="00001001"
    )
    _crear_remito(data, "ui_sel_estado", fecha=date(2026, 5, 1), numero="00001002")
    _crear_remito(
        data,
        "ui_sel_estado",
        fecha=date(2026, 7, 1),
        numero="00001003",
        emitir=True,
    )
    page = _pagina("ui_sel_estado", tmp_path)
    fila_inicial = _seleccionar(page, elegido.id)
    assert page._selected().id == elegido.id

    RemittanceService("ui_sel_estado").issue(Remittance.get_by_id(elegido.id))
    page.refresh()

    fila_nueva = _fila_de(page, elegido.id)
    assert fila_nueva != fila_inicial
    assert page.table.currentRow() == fila_nueva
    assert page._selected().id == elegido.id
    assert page._selected().status == Remittance.STATUS_ISSUED


def test_refresh_conserva_seleccion_tras_ordenar_por_encabezado(db, tmp_path):
    data = _maestros()
    primero = _crear_remito(
        data, "ui_sel_orden", fecha=date(2026, 1, 1), numero="00001011"
    )
    _crear_remito(data, "ui_sel_orden", fecha=date(2026, 2, 1), numero="00001012")
    _crear_remito(data, "ui_sel_orden", fecha=date(2026, 3, 1), numero="00001013")
    page = _pagina("ui_sel_orden", tmp_path)
    fila_inicial = _seleccionar(page, primero.id)
    assert fila_inicial == 0

    header = page.table.horizontalHeader()
    header.sectionClicked.emit(2)
    assert page._selected().id == primero.id
    assert page.table.currentRow() == 0

    header.sectionClicked.emit(2)
    fila_nueva = _fila_de(page, primero.id)
    assert fila_nueva != fila_inicial
    assert page.table.currentRow() == fila_nueva
    assert page._selected().id == primero.id


def test_refresh_deja_sin_seleccion_si_el_remito_seleccionado_ya_no_existe(
    db, tmp_path
):
    from app.models.remittances import Remittance, RemittanceItem

    data = _maestros()
    borrado = _crear_remito(data, "ui_sel_borrado", fecha=date(2026, 6, 1))
    _crear_remito(data, "ui_sel_borrado", fecha=date(2026, 5, 1))
    page = _pagina("ui_sel_borrado", tmp_path)
    _seleccionar(page, borrado.id)

    RemittanceItem.delete().where(
        RemittanceItem.remittance == borrado.id
    ).execute()
    Remittance.delete().where(Remittance.id == borrado.id).execute()
    page.refresh()

    assert page.table.rowCount() == 1
    assert page._selected() is None
    assert page.table.currentRow() == -1
    assert not page.table.selectionModel().hasSelection()


def test_refresh_sin_seleccion_previa_sigue_sin_seleccion(db, tmp_path):
    data = _maestros()
    _crear_remito(data, "ui_sel_none", fecha=date(2026, 6, 1))
    page = _pagina("ui_sel_none", tmp_path)
    assert page._selected() is None
    assert page.table.currentRow() == -1

    page.refresh()

    assert page._selected() is None
    assert page.table.currentRow() == -1
    assert not page.table.selectionModel().hasSelection()


def test_refresh_conserva_posicion_del_scroll(db, tmp_path):
    data = _maestros()
    remitos = [
        _crear_remito(
            data, "ui_scroll", fecha=date(2026, 1, 1) + timedelta(days=indice)
        )
        for indice in range(40)
    ]
    page = _pagina("ui_scroll", tmp_path)
    page.resize(640, 320)
    page.show()
    app = _app()
    app.processEvents()
    _seleccionar(page, remitos[0].id)

    barra = page.table.verticalScrollBar()
    assert barra.maximum() > 0
    objetivo = max(1, barra.maximum() // 2)
    barra.setValue(objetivo)
    app.processEvents()
    assert barra.value() == objetivo

    page.refresh()
    app.processEvents()

    assert barra.value() == objetivo
    assert page._selected().id == remitos[0].id
    page.close()


@pytest.mark.parametrize(
    ("numero", "formulario_esperado"),
    [
        ("00001068", "0001-00001068"),
        (None, "sin numerar"),
    ],
)
def test_cuadro_confirmacion_muestra_datos_y_cancelar_por_defecto(
    db, tmp_path, monkeypatch, numero, formulario_esperado
):
    from PyQt5.QtWidgets import QMessageBox

    data = _maestros()
    draft = _crear_remito(
        data, "ui_confirm_dialog", fecha=date(2026, 6, 1), numero=numero
    )
    page = _pagina("ui_confirm_dialog", tmp_path)
    _seleccionar(page, draft.id)
    _capturar_avisos(monkeypatch)
    cuadros = _capturar_cuadros(monkeypatch)

    page._issue()

    assert len(cuadros) == 1
    cuadro = cuadros[0]
    assert cuadro["object_name"] == "confirmEmitRemittanceDialog"
    assert cuadro["title"] == "Emitir remito"
    assert cuadro["icon"] == QMessageBox.Warning
    texto = cuadro["text"]
    assert draft.remittance_number in texto
    assert f"Formulario: {formulario_esperado}" in texto
    assert f"Cliente: {draft.client_name}" in texto
    assert "Emitir es irreversible" in texto
    assert "no se puede deshacer" in texto
    assert cuadro["buttons"] == {
        "Emitir": QMessageBox.AcceptRole,
        "Cancelar": QMessageBox.RejectRole,
    }
    assert cuadro["default_text"] == "Cancelar"
    assert cuadro["escape_text"] == "Cancelar"


def test_cancelar_no_cambia_nada(db, tmp_path, monkeypatch):
    from app.models.remittances import Remittance

    data = _maestros()
    draft = _crear_remito(
        data, "ui_cancel", fecha=date(2026, 6, 1), numero="00001068"
    )
    page = _pagina("ui_cancel", tmp_path)
    _seleccionar(page, draft.id)
    infos, warnings = _capturar_avisos(monkeypatch)
    cuadros = _capturar_cuadros(
        monkeypatch, respuestas={"confirmEmitRemittanceDialog": "Cancelar"}
    )
    printed = []
    generated = []
    monkeypatch.setattr(page, "_print_remittance", printed.append)
    monkeypatch.setattr(page, "_generate_f150_after_emit", generated.append)

    page._issue()

    assert [c["object_name"] for c in cuadros] == ["confirmEmitRemittanceDialog"]
    assert Remittance.get_by_id(draft.id).status == Remittance.STATUS_DRAFT
    assert _auditorias_emitir(draft.id) == []
    assert infos == []
    assert warnings == []
    assert printed == []
    assert generated == []
    assert page._selected().id == draft.id


def test_cerrar_el_cuadro_sin_click_no_emite(db, tmp_path, monkeypatch):
    from app.models.remittances import Remittance

    data = _maestros()
    draft = _crear_remito(
        data, "ui_close_dialog", fecha=date(2026, 6, 1), numero="00001068"
    )
    page = _pagina("ui_close_dialog", tmp_path)
    _seleccionar(page, draft.id)
    infos, warnings = _capturar_avisos(monkeypatch)
    cuadros = _capturar_cuadros(monkeypatch)

    page._issue()

    assert [c["object_name"] for c in cuadros] == ["confirmEmitRemittanceDialog"]
    assert Remittance.get_by_id(draft.id).status == Remittance.STATUS_DRAFT
    assert _auditorias_emitir(draft.id) == []
    assert infos == []
    assert warnings == []


def test_confirmar_emite_el_remito_y_la_version_capturados_aunque_el_refresco_cambie_la_fila(
    db, tmp_path, monkeypatch
):
    from app.models.remittances import Remittance

    data = _maestros()
    draft = _crear_remito(
        data, "ui_confirm_ok", fecha=date(2026, 6, 1), numero="00001068"
    )
    page = _pagina("ui_confirm_ok", tmp_path)
    _seleccionar(page, draft.id)
    version_antes = page._selected_version()
    assert version_antes is not None
    infos, warnings = _capturar_avisos(monkeypatch)
    printed = []
    generated = []
    monkeypatch.setattr(page, "_print_remittance", printed.append)
    monkeypatch.setattr(page, "_generate_f150_after_emit", generated.append)

    capturado = {}
    original_emit = page._emit_remittance

    def spy_emit(remittance, expected_version):
        capturado["id"] = remittance.id
        capturado["version"] = expected_version
        return original_emit(remittance, expected_version)

    monkeypatch.setattr(page, "_emit_remittance", spy_emit)
    intermedio = {}

    def insertar_y_refrescar(_box):
        nuevo = _crear_remito(
            data, "ui_confirm_ok", fecha=date(2026, 1, 1), numero="00001000"
        )
        intermedio["nuevo_id"] = nuevo.id
        page.refresh()
        intermedio["seleccionado"] = page._selected().id

    cuadros = _capturar_cuadros(
        monkeypatch,
        respuestas={"confirmEmitRemittanceDialog": "Emitir"},
        al_abrir=insertar_y_refrescar,
    )

    page._issue()

    assert [c["object_name"] for c in cuadros] == ["confirmEmitRemittanceDialog"]
    assert intermedio["seleccionado"] == draft.id
    assert capturado == {"id": draft.id, "version": version_antes}
    assert Remittance.get_by_id(draft.id).status == Remittance.STATUS_ISSUED
    assert (
        Remittance.get_by_id(intermedio["nuevo_id"]).status
        == Remittance.STATUS_DRAFT
    )
    assert len(_auditorias_emitir(draft.id)) == 1
    assert _auditorias_emitir(intermedio["nuevo_id"]) == []
    assert [title for title, _text in infos] == ["Remito emitido"]
    assert warnings == []
    assert [remittance.id for remittance in generated] == [draft.id]
    assert printed == []
    assert page._selected().id == draft.id


def test_si_editan_el_remito_con_el_cuadro_abierto_avisa_cambios_en_otro_puesto(
    db, tmp_path, monkeypatch
):
    from app.models.remittances import Remittance
    from app.services.remittance_service import RemittanceService

    data = _maestros()
    draft = _crear_remito(
        data, "ui_confirm_edit", fecha=date(2026, 6, 1), numero="00001068"
    )
    page = _pagina("ui_confirm_edit", tmp_path)
    _seleccionar(page, draft.id)
    infos, warnings = _capturar_avisos(monkeypatch)
    printed = []
    generated = []
    monkeypatch.setattr(page, "_print_remittance", printed.append)
    monkeypatch.setattr(page, "_generate_f150_after_emit", generated.append)

    def editar_y_refrescar(_box):
        RemittanceService("admin").update_draft(
            Remittance.get_by_id(draft.id),
            observations="editado mientras el cuadro estaba abierto",
        )
        page.refresh()

    cuadros = _capturar_cuadros(
        monkeypatch,
        respuestas={"confirmEmitRemittanceDialog": "Emitir"},
        al_abrir=editar_y_refrescar,
    )

    page._issue()

    assert [c["object_name"] for c in cuadros] == ["confirmEmitRemittanceDialog"]
    assert len(warnings) == 1
    assert warnings[0][0] == "Remito desactualizado"
    assert "fue modificado desde otro puesto" in warnings[0][1]
    actual = Remittance.get_by_id(draft.id)
    assert actual.status == Remittance.STATUS_DRAFT
    assert actual.observations == "editado mientras el cuadro estaba abierto"
    assert _auditorias_emitir(draft.id) == []
    assert infos == []
    assert generated == []
    assert printed == []


@pytest.mark.parametrize(
    ("estado", "titulo_esperado", "estado_esperado"),
    [
        ("emitido", "Remito ya emitido", "Emitido"),
        ("anulado", "Remito no disponible", "Anulado"),
    ],
)
def test_remito_no_borrador_avisa_sin_pedir_confirmacion(
    db, tmp_path, monkeypatch, estado, titulo_esperado, estado_esperado
):
    from app.models.remittances import Remittance
    from app.services.remittance_service import RemittanceService

    data = _maestros()
    draft = _crear_remito(
        data, "ui_no_draft", fecha=date(2026, 6, 1), numero="00001068"
    )
    if estado == "emitido":
        RemittanceService("ui_no_draft").issue(Remittance.get_by_id(draft.id))
    else:
        actual = Remittance.get_by_id(draft.id)
        actual.status = Remittance.STATUS_ANNULLED
        actual.save()
    page = _pagina("ui_no_draft", tmp_path)
    _seleccionar(page, draft.id)
    infos, warnings = _capturar_avisos(monkeypatch)
    cuadros = _capturar_cuadros(monkeypatch)

    page._issue()

    assert cuadros == []
    assert warnings == []
    assert [title for title, _text in infos] == [titulo_esperado]
    assert Remittance.get_by_id(draft.id).status == estado_esperado


def test_emitir_no_imprime(db, tmp_path, monkeypatch):
    from app.models.remittances import Remittance

    data = _maestros()
    draft = _crear_remito(
        data, "ui_emit_no_print", fecha=date(2026, 6, 1), numero="00001068"
    )
    page = _pagina("ui_emit_no_print", tmp_path)
    _seleccionar(page, draft.id)
    infos, warnings = _capturar_avisos(monkeypatch)
    _capturar_cuadros(
        monkeypatch, respuestas={"confirmEmitRemittanceDialog": "Emitir"}
    )
    printed = []
    opened = []
    generated = []
    monkeypatch.setattr(page, "_print_remittance", printed.append)
    monkeypatch.setattr(page, "_open_pdf", opened.append)
    monkeypatch.setattr(page, "_generate_f150_after_emit", generated.append)

    page._issue()

    assert Remittance.get_by_id(draft.id).status == Remittance.STATUS_ISSUED
    assert [title for title, _text in infos] == ["Remito emitido"]
    assert warnings == []
    assert printed == []
    assert opened == []
    assert [remittance.id for remittance in generated] == [draft.id]
    assert list(tmp_path.glob("*.pdf")) == []


def test_emitir_e_imprimir_al_guardar_no_pide_segunda_confirmacion(
    db, tmp_path, monkeypatch
):
    from app.models.remittances import Remittance

    data = _maestros()
    draft = _crear_remito(
        data, "ui_after_save", fecha=date(2026, 6, 1), numero="00001068"
    )
    page = _pagina("ui_after_save", tmp_path)
    infos, warnings = _capturar_avisos(monkeypatch)
    cuadros = _capturar_cuadros(
        monkeypatch,
        respuestas={"emitRemittanceAfterSaveDialog": "Emitir e imprimir"},
    )
    printed = []
    opened = []
    generated = []
    monkeypatch.setattr(page, "_print_remittance", printed.append)
    monkeypatch.setattr(page, "_open_pdf", opened.append)
    monkeypatch.setattr(page, "_generate_f150_after_emit", generated.append)

    page._offer_emit_after_save(Remittance.get_by_id(draft.id))

    assert [c["object_name"] for c in cuadros] == [
        "emitRemittanceAfterSaveDialog"
    ]
    assert all(
        c["object_name"] != "confirmEmitRemittanceDialog" for c in cuadros
    )
    assert Remittance.get_by_id(draft.id).status == Remittance.STATUS_ISSUED
    assert len(_auditorias_emitir(draft.id)) == 1
    assert [remittance.id for remittance in printed] == [draft.id]
    assert [remittance.id for remittance in generated] == [draft.id]
    assert opened == []
    assert infos == []
    assert warnings == []
