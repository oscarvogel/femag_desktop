"""Tests del issue #1065: sincronizacion con femagfab y alarma de cambios legacy.

La deteccion es de solo lectura: avisa si un documento importado cambio de
saldo en el legacy despues del import, sin escribir nada en FEMAG.
"""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace
import threading
import time

import pytest

from app.importers.femagfab import (
    LegacySupplier,
    LegacySupplierPromissoryNote,
    LegacySupplierTicket,
)
from app.services.supplier_document_import_service import (
    LegacyDocumentChange,
    SupplierDocumentImportReport,
)
from app.services.supplier_import_service import SupplierImportReport

_QT_APP = None


def _app():
    global _QT_APP
    from PyQt5.QtWidgets import QApplication

    _QT_APP = QApplication.instance() or QApplication([])
    return _QT_APP


class _FakeSource:
    instance = "femagfab"
    configured = True

    def __init__(self, *, tickets=None, notes=None, fail=False):
        self.tickets = list(tickets or [])
        self.notes = list(notes or [])
        self.fail = fail

    def fetch_suppliers(self):
        if self.fail:
            raise ConnectionError("Can't connect to MySQL server")
        return [
            LegacySupplier(code="0656", name="COOP NUEVA ARGENTINA", locality="", phone=""),
            LegacySupplier(code="0123", name="KLEM JORGE", locality="", phone=""),
        ]

    def fetch_supplier_tickets(self):
        if self.fail:
            raise ConnectionError("Can't connect to MySQL server")
        return list(self.tickets)

    def fetch_supplier_promissory_notes(self):
        if self.fail:
            raise ConnectionError("Can't connect to MySQL server")
        return list(self.notes)

    def supplier_source_key(self, code):
        return f"femagfab:femagfab:proveedo:{code}"

    def document_source_key(self, kind, code):
        return f"femagfab:femagfab:{kind}:{code}"


def _ticket(comp="000000044143", supplier="0656", kg="1000", price="100000", balance=None):
    payable = Decimal(kg)
    precio = Decimal(price)
    if balance is None:
        balance = payable * precio / Decimal("1000")
    return LegacySupplierTicket(
        comp=comp,
        received_at=datetime(2026, 6, 2, 10, 0),
        supplier_code=supplier,
        product_code="01",
        payable_kg=payable,
        price_per_ton=precio,
        legacy_balance=Decimal(str(balance)),
    )


def _note(code="0616", supplier="0656", amount="80000", balance="50000"):
    return LegacySupplierPromissoryNote(
        code=code,
        supplier_code=supplier,
        issued_on="2026-04-28",
        amount=Decimal(amount),
        balance=Decimal(balance),
        concept="",
    )


def _user(username, profile):
    from app.services.auth_service import AuthService

    return AuthService().create_user(username, "clave", profile)


@pytest.fixture()
def admin(db):
    from app.services.permission_service import PermissionService

    PermissionService().seed_defaults()
    return _user("admin_legacy", "Administrador")


def _sync(source, user):
    from app.services.supplier_femagfab_sync_service import FemagFabSupplierSyncService

    return FemagFabSupplierSyncService(source=source).run(user=user)


def _replace_ticket_balance(source, comp, balance):
    source.tickets = [
        replace(ticket, legacy_balance=Decimal(str(balance)))
        if ticket.comp == comp
        else ticket
        for ticket in source.tickets
    ]


def _replace_note_balance(source, code, balance):
    source.notes = [
        replace(note, balance=Decimal(str(balance))) if note.code == code else note
        for note in source.notes
    ]


def test_detecta_cambios_de_saldo_sin_modificar_femag(admin):
    from app.models.suppliers import SupplierAccountMovement, SupplierDocument

    source = _FakeSource(
        tickets=[
            _ticket(comp="000000044143", kg="1000", price="100000"),
            _ticket(comp="000000044144", kg="1000", price="100000"),
            _ticket(comp="000000044145", kg="1000", price="100000"),
            _ticket(comp="000000044146", kg="1000", price="100000"),
            # SALDO = PRECIO: vicio conocido, al importarse se corrige el saldo.
            _ticket(comp="000000044147", kg="1500", price="100000", balance="100000"),
        ],
        notes=[
            _note(code="0616", amount="80000", balance="50000"),
            _note(code="0617", amount="80000", balance="50000"),
            _note(code="0618", amount="80000", balance="50000"),
        ],
    )
    _sync(source, admin)
    corregido = SupplierDocument.get(
        SupplierDocument.source_code == "000000044147"
    )
    assert corregido.balance_corrected is True

    # Cambios posteriores al import: a 0, baja y sube. Los demas no cambian,
    # incluido el ticket corregido que sigue con SALDO = precio.
    _replace_ticket_balance(source, "000000044143", 0)
    _replace_ticket_balance(source, "000000044144", 40000)
    _replace_ticket_balance(source, "000000044145", 120000)
    _replace_note_balance(source, "0616", 0)
    _replace_note_balance(source, "0618", 70000)
    movimientos_antes = SupplierAccountMovement.select().count()

    result = _sync(source, admin)

    cambios = {item.code: item for item in result.legacy_changes}
    assert set(cambios) == {
        "000000044143",
        "000000044144",
        "000000044145",
        "0616",
        "0618",
    }
    assert cambios["000000044143"].balance_at_import == Decimal("100000.00")
    assert cambios["000000044143"].current_balance == Decimal("0.00")
    assert cambios["000000044143"].difference == Decimal("-100000.00")
    assert cambios["000000044144"].difference == Decimal("-60000.00")
    assert cambios["000000044145"].difference == Decimal("20000.00")
    assert cambios["0616"].difference == Decimal("-50000.00")
    assert cambios["0618"].difference == Decimal("20000.00")
    assert "000000044146" not in cambios
    assert "0617" not in cambios
    assert "000000044147" not in cambios
    assert "Cambios en el legacy después del import: 5." in "\n".join(
        result.summary_lines()
    )
    assert SupplierAccountMovement.select().count() == movimientos_antes


def test_los_documentos_nativos_nunca_se_marcan(admin):
    from app.models.suppliers import Supplier, SupplierDocument

    source = _FakeSource(
        tickets=[_ticket(comp="000000044143", kg="1000", price="100000")]
    )
    _sync(source, admin)
    proveedor = Supplier.get()
    nativo = SupplierDocument.create(
        supplier=proveedor,
        kind=SupplierDocument.KIND_PROMISSORY_NOTE,
        source_key=source.document_source_key("documentos", "9999"),
        source_instance=SupplierDocument.SOURCE_INSTANCE_NATIVE,
        source_code="9999",
        issued_at=date(2026, 5, 1),
        amount=Decimal("25000"),
        balance=Decimal("25000"),
        source_hash="nativo",
    )
    source.notes = [_note(code="9999", amount="25000", balance="10000")]
    assert _sync(source, admin).legacy_changes == []

    # Aunque el legacy cambie el SALDO del pagare con el mismo numero, el
    # documento nativo de FEMAG no se alerta.
    _replace_note_balance(source, "9999", 0)
    result = _sync(source, admin)
    assert result.legacy_changes == []
    assert all(item.document_id != nativo.id for item in result.legacy_changes)


def test_un_cambio_baja_y_sube_en_pagares_es_alerta(admin):
    source = _FakeSource(notes=[_note(code="0616", amount="80000", balance="50000")])
    _sync(source, admin)
    _replace_note_balance(source, "0616", 60000)
    cambios = _sync(source, admin).legacy_changes
    assert len(cambios) == 1
    assert cambios[0].code == "0616"
    assert cambios[0].difference == Decimal("10000.00")
    assert cambios[0].kind == "promissory_note"


# --------------------------------------------------------------- UI sync
class _FakeSyncService:
    def __init__(self, *, result=None, error=None, delay=0.0, configured=True):
        self.result = result
        self.error = error
        self.delay = delay
        self.calls = 0
        self.source = SimpleNamespace(configured=configured)

    def run(self, *, user):
        self.calls += 1
        if self.delay:
            time.sleep(self.delay)
        if self.error is not None:
            raise self.error
        return self.result


def _fake_result(changes=None):
    from app.services.supplier_femagfab_sync_service import SupplierSyncResult

    return SupplierSyncResult(
        suppliers=SupplierImportReport(),
        documents=SupplierDocumentImportReport(),
        openings_created=0,
        legacy_changes=list(changes or []),
    )


def _change(document_id=1):
    return LegacyDocumentChange(
        document_id=document_id,
        supplier_id=1,
        supplier_name="COOP NUEVA ARGENTINA",
        kind="raw_material_ticket",
        kind_label="Ticket de materia prima",
        code="000000044143",
        issued_at=date(2026, 6, 2),
        balance_at_import=Decimal("100000.00"),
        current_balance=Decimal("0.00"),
        difference=Decimal("-100000.00"),
    )


def _wait(predicate, timeout=3.0):
    app = _app()
    deadline = time.time() + timeout
    while time.time() < deadline:
        app.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    app.processEvents()
    return predicate()


def test_al_abrir_con_permiso_sincroniza_en_segundo_plano_y_avisa(admin, monkeypatch):
    from app.ui.supplier_ledger import SupplierLedgerPage

    _app()
    service = _FakeSyncService(result=_fake_result([_change()]), delay=0.05)
    page = SupplierLedgerPage(user=admin, current_username=admin.username)
    monkeypatch.setattr(page, "_make_sync_service", lambda: service)
    page.show()
    _app().processEvents()

    assert page.sync_status_label.text() == "Sincronizando con femagfab…"
    assert _wait(lambda: not page.sync_status_label.isVisible())
    assert service.calls == 1
    assert page.legacy_notice_button.isVisible()
    assert "1 documento(s) cambiaron de saldo" in page.legacy_notice_button.text()
    assert "revisar" in page.legacy_notice_button.text()
    page.close()


def test_al_abrir_sin_permiso_no_intenta_sincronizar(admin, monkeypatch):
    from app.models.suppliers import Supplier
    from app.ui.supplier_ledger import SupplierLedgerPage

    _app()
    secretaria = _user("secretaria_sync_1065", "Secretaría")
    service = _FakeSyncService(result=_fake_result([_change()]))
    page = SupplierLedgerPage(user=secretaria, current_username=secretaria.username)
    monkeypatch.setattr(page, "_make_sync_service", lambda: service)
    page.show()
    _app().processEvents()
    assert service.calls == 0
    assert page.sync_status_label.isHidden()
    assert not page.legacy_notice_button.isVisible()
    assert Supplier.select().count() == 0
    page.close()


def test_sin_femagfab_configurado_no_intenta_sincronizar(admin, monkeypatch):
    from app.ui.supplier_ledger import SupplierLedgerPage

    _app()
    service = _FakeSyncService(result=_fake_result(), configured=False)
    page = SupplierLedgerPage(user=admin, current_username=admin.username)
    monkeypatch.setattr(page, "_make_sync_service", lambda: service)
    page.show()
    _app().processEvents()
    assert service.calls == 0
    assert page.sync_status_label.isHidden()
    page.close()


def test_si_femagfab_falla_la_pantalla_abre_con_aviso(admin, monkeypatch):
    from app.services.supplier_femagfab_sync_service import SupplierSyncError
    from app.ui.supplier_ledger import SupplierLedgerPage

    _app()
    service = _FakeSyncService(error=SupplierSyncError("No se pudo leer femagfab: caida"))
    page = SupplierLedgerPage(user=admin, current_username=admin.username)
    monkeypatch.setattr(page, "_make_sync_service", lambda: service)
    page.show()
    assert _wait(
        lambda: "No se pudo sincronizar con femagfab" in page.sync_feedback.message
    )
    assert service.calls == 1
    assert page.sync_status_label.isHidden()
    assert not page.legacy_notice_button.isVisible()
    assert page.position_table.rowCount() == 0
    assert page._last_auto_sync_success_at is None
    page.close()


def test_si_femagfab_tarda_mas_del_timeout_avisa_sin_bloquear(admin, monkeypatch):
    from app.ui import supplier_ledger
    from app.ui.supplier_ledger import SupplierLedgerPage

    _app()
    monkeypatch.setattr(supplier_ledger, "AUTO_SYNC_TIMEOUT_MS", 40)
    service = _FakeSyncService(result=_fake_result(), delay=0.25)
    page = SupplierLedgerPage(user=admin, current_username=admin.username)
    monkeypatch.setattr(page, "_make_sync_service", lambda: service)
    page.show()
    assert _wait(lambda: "no respondió a tiempo" in page.sync_feedback.message)
    assert page.sync_status_label.isHidden()
    # El trabajador termina despues del timeout sin pisar la pantalla.
    assert _wait(lambda: page._auto_sync_worker is None, timeout=2.0)
    assert "no respondió a tiempo" in page.sync_feedback.message
    assert page._last_auto_sync_success_at is None
    page.close()


def test_intervalo_minimo_entre_sincronizaciones_automaticas(admin, monkeypatch):
    from app.ui import supplier_ledger
    from app.ui.supplier_ledger import SupplierLedgerPage

    _app()
    reloj = [1000.0]
    monkeypatch.setattr(supplier_ledger, "_monotonic_now", lambda: reloj[0])
    service = _FakeSyncService(result=_fake_result())
    page = SupplierLedgerPage(user=admin, current_username=admin.username)
    monkeypatch.setattr(page, "_make_sync_service", lambda: service)

    page.show()
    assert _wait(lambda: service.calls == 1 and page._auto_sync_worker is None)
    page.hide()
    page.show()
    _app().processEvents()
    assert service.calls == 1
    assert page._auto_sync_worker is None

    reloj[0] += supplier_ledger.AUTO_SYNC_MIN_INTERVAL_S + 1
    page.hide()
    page.show()
    assert _wait(lambda: service.calls == 2 and page._auto_sync_worker is None)
    page.close()


def test_una_falla_no_cuenta_para_el_intervalo_minimo(admin, monkeypatch):
    from app.services.supplier_femagfab_sync_service import SupplierSyncError
    from app.ui import supplier_ledger
    from app.ui.supplier_ledger import SupplierLedgerPage

    _app()
    reloj = [2000.0]
    monkeypatch.setattr(supplier_ledger, "_monotonic_now", lambda: reloj[0])
    service = _FakeSyncService(error=SupplierSyncError("caida"))
    page = SupplierLedgerPage(user=admin, current_username=admin.username)
    monkeypatch.setattr(page, "_make_sync_service", lambda: service)

    page.show()
    assert _wait(lambda: service.calls == 1 and page._auto_sync_worker is None)
    page.hide()
    page.show()
    assert _wait(lambda: service.calls == 2 and page._auto_sync_worker is None)
    page.close()


def test_aviso_abre_dialogo_de_solo_lectura(admin, monkeypatch):
    from PyQt5.QtWidgets import (
        QAbstractItemView,
        QDialog,
        QLabel,
        QPushButton,
    )
    from app.ui.supplier_ledger import SupplierLedgerPage
    from app.ui.supplier_legacy_changes_dialog import SupplierLegacyChangesDialog

    _app()
    page = SupplierLedgerPage(user=admin, current_username=admin.username)
    page.auto_sync_enabled = False
    page._apply_sync_result(_fake_result([_change()]))
    assert not page.legacy_notice_button.isHidden()
    assert (
        page.legacy_notice_button.text()
        == "Se operó en el legacy después del import: "
        "1 documento(s) cambiaron de saldo — revisar"
    )

    dialog = SupplierLegacyChangesDialog([_change()])
    assert dialog.changes_table.rowCount() == 1
    assert dialog.changes_table.item(0, 0).text() == "COOP NUEVA ARGENTINA"
    assert dialog.changes_table.editTriggers() == QAbstractItemView.NoEditTriggers
    buttons = dialog.findChildren(QPushButton)
    assert [button.text() for button in buttons] == ["Cerrar"]
    textos = " ".join(label.text() for label in dialog.findChildren(QLabel))
    assert "no se paga, no se cancela y no se emiten pagarés" in textos

    monkeypatch.setattr(dialog, "exec_", lambda: QDialog.Accepted)
    recibidos = []

    def fake_make(changes):
        recibidos.extend(changes)
        return dialog

    monkeypatch.setattr(page, "_make_legacy_dialog", fake_make)
    abierto = page.open_legacy_dialog()
    assert abierto is dialog
    assert len(recibidos) == 1
    assert recibidos[0].code == "000000044143"
    page.close()
    dialog.close()


def test_el_dialogo_explica_la_regla_del_corte(db):
    from PyQt5.QtWidgets import QLabel
    from app.ui.supplier_legacy_changes_dialog import SupplierLegacyChangesDialog

    _app()
    dialog = SupplierLegacyChangesDialog([_change()])
    textos = " ".join(label.text() for label in dialog.findChildren(QLabel))
    assert "no se paga, no se cancela y no se emiten pagarés" in textos
    assert "se corrige con Administración" in textos
    assert "solo informativa" in textos
    dialog.close()


def test_el_dialogo_muestra_los_encabezados_completos_al_tamano_por_defecto(db):
    from app.ui.supplier_legacy_changes_dialog import SupplierLegacyChangesDialog

    from app.ui import theme as theme_module

    app = _app()
    # Se mide como lo ve el operador: con la hoja de estilos de la aplicacion
    # (encabezados en negrita y con padding) y el dialogo ya mostrado. Medir
    # sin estilo daba anchos que en pantalla cortaban los encabezados.
    for theme in (theme_module.Theme.LIGHT, theme_module.Theme.DARK):
        dialog = SupplierLegacyChangesDialog([_change()])
        dialog.setStyleSheet(theme_module.stylesheet_for(theme))
        dialog.show()
        app.processEvents()
        table = dialog.changes_table
        header = table.horizontalHeader()
        # Tipo, Numero, Fecha y los importes nunca se recortan: Qt los ajusta a
        # encabezado y contenido. (En la plataforma offscreen de los tests las
        # fuentes son mas anchas que en Windows, por eso no se exige que todo
        # entre sin scroll: eso se valida con capturas reales.)
        for column, title in enumerate(dialog.HEADERS[1:], start=1):
            needed = max(header.sectionSizeHint(column), table.sizeHintForColumn(column))
            assert table.columnWidth(column) >= needed, (theme, title)
        # Productor toma el resto y nunca queda por debajo del minimo; el
        # nombre completo queda en el tooltip.
        assert table.columnWidth(0) >= header.minimumSectionSize(), theme
        assert table.item(0, 0).toolTip() == "COOP NUEVA ARGENTINA"
        # El tamaño inicial sigue entrando en una pantalla de 1366x768.
        assert dialog.width() <= 1366
        assert dialog.height() <= 768
        dialog.close()


def test_el_worker_cierra_la_conexion_peewee_del_hilo(db):
    from app.models.suppliers import SupplierDocument
    from app.ui import supplier_ledger

    database = SupplierDocument._meta.database
    resultado = {}

    def trabajo():
        database.connect(reuse_if_open=True)
        database.execute_sql("SELECT 1")
        resultado["antes"] = not database.is_closed()
        supplier_ledger._close_worker_database_connection()
        resultado["despues"] = database.is_closed()

    hilo = threading.Thread(target=trabajo)
    hilo.start()
    hilo.join(timeout=5)

    assert not hilo.is_alive()
    assert resultado == {"antes": True, "despues": True}
    # La conexion del hilo principal no se toca.
    assert not database.is_closed()
