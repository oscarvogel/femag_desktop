"""Tests del issue #1070: sync tardia y menos consultas al importar documentos.

Parte A: si la sincronizacion automatica con femagfab vence la espera, el
resultado que llega despues se aplica igual y la pantalla lo muestra.

Parte B: la importacion de documentos precarga el estado una sola vez en vez
de consultar por cada fila del legacy.
"""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace
import time

import pytest
from PyQt5.QtCore import QObject, QRunnable, pyqtSignal

from app.importers.femagfab import (
    LegacySupplierPromissoryNote,
    LegacySupplierTicket,
)

_QT_APP = None


def _app():
    global _QT_APP
    from PyQt5.QtWidgets import QApplication

    _QT_APP = QApplication.instance() or QApplication([])
    return _QT_APP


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


def _user(username, profile):
    from app.services.auth_service import AuthService

    return AuthService().create_user(username, "clave", profile)


@pytest.fixture()
def admin(db):
    from app.services.permission_service import PermissionService

    PermissionService().seed_defaults()
    return _user("admin_1070", "Administrador")


class _FakeSource:
    instance = "femagfab"
    configured = True

    def __init__(self, *, tickets=None, notes=None):
        self.tickets = list(tickets or [])
        self.notes = list(notes or [])

    def fetch_supplier_tickets(self):
        return list(self.tickets)

    def fetch_supplier_promissory_notes(self):
        return list(self.notes)

    def supplier_source_key(self, code):
        return f"femagfab:femagfab:proveedo:{code}"

    def document_source_key(self, kind, code):
        return f"femagfab:femagfab:{kind}:{code}"


def _ticket(
    comp="000000044143",
    supplier="0656",
    kg="1000",
    price="100000",
    balance=None,
    received=datetime(2027, 6, 2, 10, 0),
):
    payable = Decimal(kg)
    precio = Decimal(price)
    if balance is None:
        balance = payable * precio / Decimal("1000")
    return LegacySupplierTicket(
        comp=comp,
        received_at=received,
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


def _crear_maestro():
    from app.models.suppliers import Supplier, SupplierLegacyCode

    persona = Supplier.create(
        name="COOP NUEVA ARGENTINA",
        normalized_name="COOP NUEVA ARGENTINA",
    )
    for code in ("0656", "0999"):
        SupplierLegacyCode.create(
            supplier=persona,
            source_instance="femagfab",
            code=code,
            source_key=f"femagfab:femagfab:proveedo:{code}",
            name=persona.name,
        )
    return persona


def _documento_existente(supplier, kind, code, amount, balance):
    from app.models.suppliers import SupplierDocument

    legacy_kind = (
        "movi"
        if kind == SupplierDocument.KIND_TICKET
        else "documentos"
    )
    return SupplierDocument.create(
        supplier=supplier,
        kind=kind,
        source_key=f"femagfab:femagfab:{legacy_kind}:{code}",
        source_instance="femagfab",
        source_code=code,
        issued_at=date(2026, 5, 1),
        amount=Decimal(str(amount)),
        balance=Decimal(str(balance)),
        source_hash=f"existente-{code}",
    )


# ------------------------------------------------- Parte B: import de documentos
def test_import_documents_mismo_informe_en_todos_los_caminos(db):
    from app.models.suppliers import (
        SupplierDocument,
        SupplierDocumentExclusion,
    )
    from app.services.supplier_document_import_service import (
        SupplierDocumentImportService,
    )

    _crear_maestro()
    # Ya importados antes de esta corrida, incluido uno con saldo legacy 0:
    # ese caso sigue contando como already_imported y no como already_paid.
    existente = _documento_existente(
        _persona(), SupplierDocument.KIND_TICKET, "000000040001", "50000", "50000"
    )
    existente_cero = _documento_existente(
        _persona(), SupplierDocument.KIND_TICKET, "000000040002", "30000", "0"
    )
    existente_nota = _documento_existente(
        _persona(),
        SupplierDocument.KIND_PROMISSORY_NOTE,
        "0621",
        "70000",
        "30000",
    )
    # Pagare nativo con el mismo numero que uno del legacy (#1004).
    SupplierDocument.create(
        supplier=_persona(),
        kind=SupplierDocument.KIND_PROMISSORY_NOTE,
        source_key="femag_desktop:documentos:0618",
        source_instance=SupplierDocument.SOURCE_INSTANCE_NATIVE,
        source_code="0618",
        issued_at=date(2026, 5, 2),
        amount=Decimal("80000"),
        balance=Decimal("80000"),
        source_hash="nativo-0618",
    )

    source = _FakeSource(
        tickets=[
            # Nuevo normal.
            _ticket(comp="000000044143", kg="1000", price="100000", balance="100000"),
            # Nuevo con el precio escrito en el saldo: se corrige.
            _ticket(comp="000000044147", kg="1500", price="100000", balance="100000"),
            # Ya importado con saldo no nulo.
            _ticket(comp="000000040001", kg="500", price="100000", balance="50000"),
            # Ya importado aunque el legacy ahora diga saldo 0.
            _ticket(comp="000000040002", kg="300", price="100000", balance="0"),
            # Pagado en el legacy.
            _ticket(comp="000000044150", kg="1000", price="100000", balance="0"),
            # Excluido sin cantidad/precio utilizable.
            _ticket(comp="000000044151", kg="0", price="100000", balance="100000"),
            # Excluido sin proveedor en el maestro.
            _ticket(
                comp="000000044152",
                supplier="9999",
                kg="1000",
                price="100000",
                balance="100000",
            ),
            # Excluido con saldo fuera de rango.
            _ticket(comp="000000044153", kg="1000", price="100000", balance="50000"),
        ],
        notes=[
            # Nuevo pagare valido.
            _note(code="0616", amount="80000", balance="50000"),
            # Pagare ya pagado.
            _note(code="0617", amount="80000", balance="0"),
            # Numero ya emitido como nativo en FEMAG.
            _note(code="0618", amount="80000", balance="50000"),
            # Saldo fuera de rango (mayor al importe).
            _note(code="0619", amount="80000", balance="90000"),
            # Sin proveedor.
            _note(code="0620", supplier="9999", amount="80000", balance="50000"),
            # Ya importado antes de esta corrida.
            _note(code="0621", amount="70000", balance="30000"),
        ],
    )
    report = SupplierDocumentImportService(source=source).import_documents()

    assert report.imported_tickets == 2
    # #1068: ningun pagare se importa; los no ya importados son carga manual.
    assert report.imported_notes == 0
    assert report.skipped_notes_manual_load == 5
    assert report.skipped_notes_manual_load_amount == Decimal("240000.00")
    assert report.skipped_tickets_by_cut == 0
    assert report.corrected_balances == 1
    assert report.inferred_dates == 0
    assert report.already_imported == 3
    # Solo el ticket pagado desde 2027: el pagare pagado va a carga manual.
    assert report.already_paid == 1
    assert report.excluded_count == 3
    assert report.imported_amount == Decimal("250000.00")
    assert report.imported_balance == Decimal("250000.00")
    assert report.excluded_amount == Decimal("250000.00")
    assert report.imported == 2

    nuevo = SupplierDocument.get(
        SupplierDocument.source_key == "femagfab:femagfab:movi:000000044143"
    )
    assert nuevo.amount == Decimal("100000.00")
    assert nuevo.balance == Decimal("100000.00")
    assert nuevo.balance_corrected is False

    corregido = SupplierDocument.get(
        SupplierDocument.source_key == "femagfab:femagfab:movi:000000044147"
    )
    assert corregido.amount == Decimal("150000.00")
    assert corregido.balance == Decimal("150000.00")
    assert corregido.balance_corrected is True

    # El pagare valido tampoco se importa (#1068): queda de carga manual.
    assert (
        SupplierDocument.get_or_none(
            SupplierDocument.source_key == "femagfab:femagfab:documentos:0616"
        )
        is None
    )

    # Los ya importados conservan su saldo en FEMAG.
    assert SupplierDocument.get_by_id(existente.id).balance == Decimal("50000.00")
    assert SupplierDocument.get_by_id(existente_cero.id).balance == Decimal("0.00")
    assert SupplierDocument.get_by_id(existente_nota.id).balance == Decimal("30000.00")
    # Los pagados y excluidos no crean documento.
    for key in (
        "femagfab:femagfab:movi:000000044150",
        "femagfab:femagfab:movi:000000044151",
        "femagfab:femagfab:movi:000000044152",
        "femagfab:femagfab:movi:000000044153",
        "femagfab:femagfab:documentos:0617",
        "femagfab:femagfab:documentos:0618",
        "femagfab:femagfab:documentos:0619",
        "femagfab:femagfab:documentos:0620",
    ):
        assert SupplierDocument.get_or_none(SupplierDocument.source_key == key) is None

    razones = {
        exclusion.source_key: (exclusion.reason, exclusion.amount)
        for exclusion in SupplierDocumentExclusion.select()
    }
    assert razones["femagfab:femagfab:movi:000000044151"] == (
        SupplierDocumentExclusion.REASON_NO_QUANTITY,
        Decimal("100000.00"),
    )
    assert razones["femagfab:femagfab:movi:000000044152"] == (
        SupplierDocumentExclusion.REASON_WITHOUT_SUPPLIER,
        Decimal("100000.00"),
    )
    assert razones["femagfab:femagfab:movi:000000044153"] == (
        SupplierDocumentExclusion.REASON_BALANCE_OUT_OF_RANGE,
        Decimal("50000.00"),
    )
    # #1068: los pagares no importados tampoco se excluyen, ni el de numero
    # nativo, el fuera de rango o el sin proveedor.
    for key in (
        "femagfab:femagfab:documentos:0616",
        "femagfab:femagfab:documentos:0617",
        "femagfab:femagfab:documentos:0618",
        "femagfab:femagfab:documentos:0619",
        "femagfab:femagfab:documentos:0620",
    ):
        assert key not in razones


def _persona():
    from app.models.suppliers import Supplier

    return Supplier.get(Supplier.name == "COOP NUEVA ARGENTINA")


def test_comp_repetido_en_el_legacy_se_importa_una_vez_y_luego_es_ya_importado(db):
    from app.models.suppliers import SupplierDocument
    from app.services.supplier_document_import_service import (
        SupplierDocumentImportService,
    )

    _crear_maestro()
    source = _FakeSource(
        tickets=[
            _ticket(comp="000000044160", kg="1000", price="100000"),
            _ticket(comp="000000044160", kg="1000", price="100000"),
        ]
    )
    report = SupplierDocumentImportService(source=source).import_documents()

    assert report.imported_tickets == 1
    assert report.already_imported == 1
    assert SupplierDocument.select().count() == 1


def test_import_documents_no_crece_en_consultas_con_tickets_ya_importados(db, monkeypatch):
    from app.models.suppliers import SupplierDocument
    from app.services.supplier_document_import_service import (
        SupplierDocumentImportService,
    )

    persona = _crear_maestro()

    def comps(total, start=0):
        return [f"{8000000 + start + index:012d}" for index in range(total)]

    def preparar(total, start=0):
        codigos = comps(total, start)
        for code in codigos:
            SupplierDocument.create(
                supplier=persona,
                kind=SupplierDocument.KIND_TICKET,
                source_key=f"femagfab:femagfab:movi:{code}",
                source_instance="femagfab",
                source_code=code,
                issued_at=date(2026, 5, 1),
                amount=Decimal("100000"),
                balance=Decimal("100000"),
                source_hash=f"pre-{code}",
            )
        return codigos

    original = db.execute_sql

    def contar_consultas(codigos):
        calls = []

        def counted(sql, params=None, *args, **kwargs):
            calls.append(sql)
            return original(sql, params, *args, **kwargs)

        monkeypatch.setattr(db, "execute_sql", counted)
        try:
            source = _FakeSource(
                tickets=[
                    _ticket(comp=code, kg="1000", price="100000") for code in codigos
                ]
            )
            report = SupplierDocumentImportService(source=source).import_documents()
        finally:
            monkeypatch.setattr(db, "execute_sql", original)
        assert report.already_imported == len(codigos)
        assert report.imported_tickets == 0
        return len(calls)

    cinco = preparar(5)
    consultas_5 = contar_consultas(cinco)
    cincuenta = preparar(50, start=100)
    consultas_50 = contar_consultas(cincuenta)

    assert consultas_50 <= consultas_5 + 1
    assert consultas_50 < consultas_5 * 2


def test_import_suppliers_precarga_y_mantiene_el_resultado(db, monkeypatch):
    from app.models.suppliers import Supplier, SupplierLegacyCode
    from app.services.supplier_import_service import SupplierImportService

    class _Source:
        instance = "femagfab"

        def __init__(self, rows):
            self.rows = rows

        def fetch_suppliers(self):
            return list(self.rows)

        def supplier_source_key(self, code):
            return f"femagfab:femagfab:proveedo:{code}"

    from app.importers.femagfab import LegacySupplier

    def row(code, name):
        return LegacySupplier(code=code, name=name, locality="", phone="")

    # Primero crea dos personas y dos fichas para ver que la reimportacion
    # actualiza y fusiona con el mismo informe.
    SupplierImportService(
        source=_Source([row("0001", "PEREZ JUAN"), row("0002", "GOMEZ ANA")])
    ).import_suppliers()
    SupplierImportService(
        source=_Source(
            [
                row("0001", "GOMEZ ANA"),
                row("0002", "GOMEZ ANA"),
                row("0003", "GOMEZ ANA"),
            ]
        )
    ).import_suppliers()
    assert Supplier.select().count() == 1
    assert SupplierLegacyCode.select().count() == 3
    assert Supplier.get().legacy_code_list == ["0001", "0002", "0003"]

    # El reimportar sin cambios no consulta por fila.
    original = db.execute_sql
    calls = []

    def counted(sql, params=None, *args, **kwargs):
        calls.append(sql)
        return original(sql, params, *args, **kwargs)

    monkeypatch.setattr(db, "execute_sql", counted)
    try:
        report = SupplierImportService(
            source=_Source(
                [row("0001", "GOMEZ ANA"), row("0002", "GOMEZ ANA"), row("0003", "GOMEZ ANA")]
            )
        ).import_suppliers()
    finally:
        monkeypatch.setattr(db, "execute_sql", original)
    assert report.unchanged == 3
    assert report.updated == 0
    assert report.created == 0
    assert report.merged == 0
    # Dos precargas (fichas y personas), sin una consulta por fila.
    assert len(calls) == 2


# ------------------------------------------------------------- Parte A: UI sync
class _FakeWorkerSignals(QObject):
    succeeded = pyqtSignal(object)
    failed = pyqtSignal(str)


class _HangingWorker(QRunnable):
    """Worker falso que no termina hasta que el test emite su senal."""

    def __init__(self, service, user):
        super().__init__()
        self.service = service
        self.user = user
        self.signals = _FakeWorkerSignals()
        self.setAutoDelete(False)

    def run(self):
        return None


class _FakeSyncService:
    def __init__(self, result=None, error=None):
        self.result = result
        self.error = error
        self.calls = 0
        self.source = SimpleNamespace(configured=True)

    def run(self, *, user):
        self.calls += 1
        if self.error is not None:
            raise self.error
        return self.result


def _fake_result(changes=None):
    from app.services.supplier_femagfab_sync_service import SupplierSyncResult
    from app.services.supplier_document_import_service import (
        SupplierDocumentImportReport,
    )
    from app.services.supplier_import_service import SupplierImportReport

    return SupplierSyncResult(
        suppliers=SupplierImportReport(),
        documents=SupplierDocumentImportReport(),
        openings_created=0,
        legacy_changes=list(changes or []),
    )


def _change():
    from app.services.supplier_document_import_service import LegacyDocumentChange

    return LegacyDocumentChange(
        document_id=1,
        supplier_id=1,
        supplier_name="COOP NUEVA ARGENTINA",
        kind="raw_material_ticket",
        kind_label="Ticket de materia prima",
        code="000000044143",
        issued_at=date(2026, 6, 2),
        previous_balance=Decimal("100000.00"),
        current_balance=Decimal("0.00"),
        difference=Decimal("-100000.00"),
        status=LegacyDocumentChange.STATUS_ADJUSTED,
        detail="Saldo anterior en FEMAG $ 100000.00; saldo actual en legacy $ 0.00.",
    )


def _pagina_con_worker_colgado(admin, monkeypatch, *, timeout_ms=25):
    from app.ui import supplier_ledger
    from app.ui.supplier_ledger import SupplierLedgerPage

    _app()
    monkeypatch.setattr(supplier_ledger, "AUTO_SYNC_TIMEOUT_MS", timeout_ms)
    monkeypatch.setattr(supplier_ledger, "_SupplierSyncWorker", _HangingWorker)
    page = SupplierLedgerPage(user=admin, current_username=admin.username)
    service = _FakeSyncService(result=_fake_result())
    monkeypatch.setattr(page, "_make_sync_service", lambda: service)
    page.show()
    return page, service


def test_timeout_mantiene_el_resultado_tardio_y_aplica_aviso_ambar(admin, monkeypatch):
    from app.ui.supplier_ledger import AUTO_SYNC_TIMEOUT_MESSAGE

    page, _service = _pagina_con_worker_colgado(admin, monkeypatch)
    assert _wait(lambda: page.sync_feedback.message == AUTO_SYNC_TIMEOUT_MESSAGE)
    worker = page._auto_sync_worker
    token = page._auto_sync_token
    assert worker is not None
    assert token is not None
    assert "está tardando" in page.sync_feedback.message
    assert "sigue en segundo plano" in page.sync_feedback.message

    result = _fake_result([_change()])
    worker.signals.succeeded.emit(result)

    assert _wait(lambda: page._auto_sync_worker is None)
    assert page._auto_sync_token is None
    assert page._last_sync_result is result
    assert len(page._legacy_changes) == 1
    assert not page.legacy_notice_button.isHidden()
    assert page.legacy_notice_button.text() == (
        "Reimportación: se ajustaron 1 saldo(s) por cambios en el legacy"
    )
    assert page.sync_feedback.message == ""
    assert page._last_auto_sync_success_at is not None
    page.close()


def test_timeout_y_luego_falla_muestra_el_error(admin, monkeypatch):
    from app.ui.supplier_ledger import AUTO_SYNC_TIMEOUT_MESSAGE

    page, _service = _pagina_con_worker_colgado(admin, monkeypatch)
    assert _wait(lambda: page.sync_feedback.message == AUTO_SYNC_TIMEOUT_MESSAGE)
    worker = page._auto_sync_worker
    assert worker is not None

    worker.signals.failed.emit("caida de red")

    assert _wait(lambda: page._auto_sync_worker is None)
    assert page._auto_sync_token is None
    assert "No se pudo sincronizar con femagfab" in page.sync_feedback.message
    assert "caida de red" in page.sync_feedback.message
    page.close()


def test_importar_bloqueado_mientras_hay_sync_tardia_en_curso(admin, monkeypatch):
    from app.ui.supplier_ledger import (
        AUTO_SYNC_IN_PROGRESS_MESSAGE,
        SupplierLedgerPage,
    )

    _app()
    page = SupplierLedgerPage(user=admin, current_username=admin.username)
    page.auto_sync_enabled = False
    service = _FakeSyncService(result=_fake_result())
    monkeypatch.setattr(page, "_make_sync_service", lambda: service)
    worker = _HangingWorker(service, admin)
    page._auto_sync_worker = worker
    page._auto_sync_token = 99
    monkeypatch.setattr(
        page,
        "_confirm_import",
        lambda: pytest.fail("no debe pedir confirmacion con otra sync en curso"),
    )

    resultado = page.import_from_femagfab()

    assert resultado is None
    assert service.calls == 0
    assert page.sync_feedback.message == AUTO_SYNC_IN_PROGRESS_MESSAGE
    page._auto_sync_worker = None
    page._auto_sync_token = None
    page.close()


def test_show_event_no_arranca_otra_sync_si_sigue_en_curso(admin, monkeypatch):
    from app.ui.supplier_ledger import SupplierLedgerPage

    page, _service = _pagina_con_worker_colgado(admin, monkeypatch)
    worker = page._auto_sync_worker
    assert worker is not None
    page.hide()
    page.show()
    _app().processEvents()
    assert page._auto_sync_worker is worker
    # Termina el worker falso para no dejar la pantalla con una sync colgada.
    worker.signals.succeeded.emit(_fake_result())
    assert _wait(lambda: page._auto_sync_worker is None)
    page.close()


def test_timeout_y_pantalla_cerrada_antes_del_resultado_no_rompe(admin, monkeypatch):
    from app.ui.supplier_ledger import AUTO_SYNC_TIMEOUT_MESSAGE
    from app.ui import supplier_ledger

    page, _service = _pagina_con_worker_colgado(admin, monkeypatch)
    assert _wait(lambda: page.sync_feedback.message == AUTO_SYNC_TIMEOUT_MESSAGE)
    worker = page._auto_sync_worker
    assert worker is not None
    page.close()
    page.deleteLater()
    _app().processEvents()
    assert worker in supplier_ledger._ACTIVE_SYNC_WORKERS
    # La senal atrasada se procesa sin excepcion y libera el worker.
    worker.signals.succeeded.emit(_fake_result([_change()]))
    _app().processEvents()
    assert worker not in supplier_ledger._ACTIVE_SYNC_WORKERS


def test_import_suppliers_con_nombre_repetido_unifica_con_el_de_menor_id(db):
    """``normalized_name`` no es unico: con dos personas del mismo nombre
    (por ejemplo un alta manual del ABM), un codigo nuevo se unifica con la
    de menor id, igual que la consulta por fila de antes de la precarga."""
    from app.importers.femagfab import LegacySupplier
    from app.models.suppliers import Supplier, SupplierLegacyCode
    from app.services.supplier_import_service import SupplierImportService

    class _Source:
        instance = "femagfab"

        def fetch_suppliers(self):
            return [LegacySupplier(code="0009", name="ROJAS PEDRO", locality="", phone="")]

        def supplier_source_key(self, code):
            return f"femagfab:femagfab:proveedo:{code}"

    primera = Supplier.create(name="ROJAS PEDRO", normalized_name="ROJAS PEDRO")
    segunda = Supplier.create(name="Rojas Pedro", normalized_name="ROJAS PEDRO")
    assert primera.id < segunda.id

    report = SupplierImportService(source=_Source()).import_suppliers()

    assert report.created == 0
    assert report.merged == 1
    ficha = SupplierLegacyCode.get(SupplierLegacyCode.code == "0009")
    assert ficha.supplier_id == primera.id
