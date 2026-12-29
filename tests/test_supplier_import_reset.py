"""Tests de la limpieza de la importacion de productores (#1123)."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import date
from decimal import Decimal

import pytest

_QT_APP = None


def _app():
    global _QT_APP
    from PyQt5.QtWidgets import QApplication

    _QT_APP = QApplication.instance() or QApplication([])
    return _QT_APP


def _user(username, profile):
    from app.services.auth_service import AuthService

    return AuthService().create_user(username, "clave", profile)


def _supplier(name="COOP NUEVA ARGENTINA", code="0656"):
    from app.models.suppliers import Supplier, SupplierLegacyCode

    persona = Supplier.create(name=name, normalized_name=name)
    SupplierLegacyCode.create(
        supplier=persona,
        code=code,
        source_instance="femagfab",
        source_key=f"femagfab:proveedo:{code}",
        name=name,
    )
    return persona


def _document(
    supplier,
    kind,
    code,
    balance,
    *,
    amount=None,
    source_instance="femagfab",
    source_key=None,
    status="activo",
):
    from app.models.suppliers import SupplierDocument

    prefix = "movi" if kind == SupplierDocument.KIND_TICKET else "documentos"
    return SupplierDocument.create(
        supplier=supplier,
        kind=kind,
        source_key=source_key or f"femagfab:femagfab:{prefix}:{code}",
        source_instance=source_instance,
        source_code=code,
        issued_at=date(2026, 5, 1),
        amount=Decimal(str(amount if amount is not None else balance)),
        balance=Decimal(str(balance)),
        currency="ARS",
        source_hash=f"x-{code}",
        status=status,
    )


def _exclusion(amount="1234.50", code="x"):
    from app.models.suppliers import SupplierDocument, SupplierDocumentExclusion

    return SupplierDocumentExclusion.create(
        kind=SupplierDocument.KIND_TICKET,
        source_key=f"femagfab:femagfab:movi:{code}",
        source_code=code,
        supplier_code="0656",
        amount=Decimal(amount),
        reason=SupplierDocumentExclusion.REASON_NO_QUANTITY,
    )


@pytest.fixture()
def importado(db):
    """Lo que dejo el import del 17/12/2026: documentos, exclusion y libro."""
    from app.models.suppliers import SupplierDocument
    from app.services.permission_service import PermissionService
    from app.services.supplier_ledger_service import SupplierLedgerService

    PermissionService().seed_defaults()
    T = SupplierDocument.KIND_TICKET
    P = SupplierDocument.KIND_PROMISSORY_NOTE
    coop = _supplier()
    ticket = _document(coop, T, "000000044143", "300000.00")
    _document(coop, T, "000000044150", "100000.00")
    note = _document(coop, P, "0616", "50000.00")
    _exclusion()
    SupplierLedgerService("sistema").open_ledger_from_imports()
    return {
        "supplier": coop,
        "ticket": ticket,
        "note": note,
        "admin": _user("admin_reset", "Administrador"),
        "secretaria": _user("secretaria_reset", "Secretaría"),
        "db": db,
    }


# ------------------------------------------------------------- servicio
def test_la_vista_previa_cuenta_documentos_exclusiones_y_movimientos(importado):
    from app.services.supplier_import_reset_service import (
        SupplierImportResetService,
    )

    report = SupplierImportResetService().preview()

    assert report.documents == 3
    assert report.tickets == 2
    assert report.notes == 1
    assert report.payable == Decimal("400000.00")
    assert report.receivable == Decimal("50000.00")
    assert report.net == Decimal("350000.00")
    assert report.exclusions == 1
    assert report.exclusions_amount == Decimal("1234.50")
    assert report.movements == 3
    assert report.blockers == []


def test_la_limpieza_borra_documentos_exclusiones_y_movimientos_y_conserva_el_maestro(
    importado,
):
    from app.models.audit import AuditLog
    from app.models.suppliers import (
        Supplier,
        SupplierAccountMovement,
        SupplierDocument,
        SupplierDocumentExclusion,
        SupplierLegacyCode,
    )
    from app.services.supplier_import_reset_service import (
        AUDIT_ACTION,
        SupplierImportResetService,
    )
    from app.services.supplier_ledger_service import AUDIT_MODULE

    admin = importado["admin"]
    report = SupplierImportResetService().reset(user=admin)

    assert report.documents == 3
    assert report.movements == 3
    assert report.exclusions == 1
    assert SupplierDocument.select().count() == 0
    assert SupplierDocumentExclusion.select().count() == 0
    assert SupplierAccountMovement.select().count() == 0
    # El maestro de productores queda intacto.
    assert Supplier.select().count() == 1
    assert SupplierLegacyCode.select().count() == 1
    assert Supplier.get().legacy_code_list == ["0656"]

    auditoria = AuditLog.select().where(AuditLog.action == AUDIT_ACTION).get()
    assert auditoria.user == admin.username
    assert auditoria.module == AUDIT_MODULE
    assert auditoria.record_ref == "femagfab:proveedores"
    assert auditoria.old_value["documents"] == 3
    assert auditoria.old_value["tickets"] == 2
    assert auditoria.old_value["notes"] == 1
    assert auditoria.old_value["exclusions"] == 1
    assert auditoria.old_value["movements"] == 3
    assert auditoria.old_value["payable"] == "400000.00"
    assert auditoria.old_value["receivable"] == "50000.00"
    assert auditoria.new_value["documents"] == 0
    assert auditoria.new_value["exclusions"] == 0
    assert auditoria.new_value["movements"] == 0


def test_sin_documentos_importados_no_borra_ni_audita(importado):
    from app.models.audit import AuditLog
    from app.services.supplier_import_reset_service import (
        AUDIT_ACTION,
        SupplierImportResetService,
    )

    service = SupplierImportResetService()
    service.reset(user=importado["admin"])
    segundo = service.reset(user=importado["admin"])

    assert segundo.documents == 0
    assert segundo.movements == 0
    assert segundo.exclusions == 0
    assert AuditLog.select().where(AuditLog.action == AUDIT_ACTION).count() == 1


def test_solo_un_administrador_puede_limpiar(importado):
    from app.models.suppliers import SupplierDocument
    from app.services.supplier_import_reset_service import (
        SupplierImportResetService,
        can_reset_supplier_import,
    )

    assert can_reset_supplier_import(importado["admin"]) is True
    assert can_reset_supplier_import(importado["secretaria"]) is False
    assert can_reset_supplier_import(None) is False
    with pytest.raises(PermissionError, match="administrador"):
        SupplierImportResetService().reset(user=importado["secretaria"])
    assert SupplierDocument.select().count() == 3


def test_un_documento_nativo_bloquea_la_limpieza(importado):
    from app.models.suppliers import SupplierDocument
    from app.services.supplier_import_reset_service import (
        SupplierImportResetBlocked,
        SupplierImportResetService,
    )

    _document(
        importado["supplier"],
        SupplierDocument.KIND_PROMISSORY_NOTE,
        "0638",
        "1500000.00",
        source_instance=SupplierDocument.SOURCE_INSTANCE_NATIVE,
        source_key="femag_desktop:documentos:0638",
    )
    service = SupplierImportResetService()
    report = service.preview()
    assert any("FEMAG Desktop" in blocker for blocker in report.blockers)
    with pytest.raises(SupplierImportResetBlocked, match="FEMAG Desktop"):
        service.reset(user=importado["admin"])
    assert SupplierDocument.select().count() == 4
    assert (
        SupplierDocument.select()
        .where(
            SupplierDocument.source_instance
            == SupplierDocument.SOURCE_INSTANCE_NATIVE
        )
        .count()
        == 1
    )


def test_un_pago_registrado_bloquea_la_limpieza(importado):
    from app.models.suppliers import SupplierDocument
    from app.services.supplier_import_reset_service import (
        SupplierImportResetBlocked,
        SupplierImportResetService,
    )
    from app.services.supplier_ledger_service import (
        AllocationRequest,
        SupplierLedgerService,
    )

    ticket = importado["ticket"]
    SupplierLedgerService(importado["admin"].username).register_payment(
        supplier=ticket.supplier,
        amount=Decimal("1000"),
        method="efectivo",
        allocations=[AllocationRequest(ticket, Decimal("1000"))],
    )
    service = SupplierImportResetService()
    assert any("pago(s)" in blocker for blocker in service.blockers())
    with pytest.raises(SupplierImportResetBlocked, match="pago"):
        service.reset(user=importado["admin"])
    # No se borro nada.
    assert SupplierDocument.select().count() == 3


def test_una_compensacion_o_retencion_bloquea_la_limpieza(importado):
    from app.models.suppliers import SupplierCompensation, SupplierDocument
    from app.services.supplier_import_reset_service import (
        SupplierImportResetBlocked,
        SupplierImportResetService,
    )
    from app.services.supplier_ledger_service import (
        AllocationRequest,
        SupplierLedgerService,
    )

    ticket = importado["ticket"]
    note = importado["note"]
    SupplierCompensation.create(
        supplier=ticket.supplier,
        promissory_note=note,
        ticket=ticket,
        amount=Decimal("1000"),
        compensation_date=date.today(),
        created_by=importado["admin"].username,
    )
    service = SupplierImportResetService()
    assert any("compensación" in blocker for blocker in service.blockers())
    with pytest.raises(SupplierImportResetBlocked):
        service.reset(user=importado["admin"])
    assert SupplierDocument.select().count() == 3


def test_un_movimiento_que_no_es_de_la_importacion_bloquea_la_limpieza(importado):
    from app.models.suppliers import SupplierAccountMovement, SupplierDocument
    from app.services.supplier_import_reset_service import (
        SupplierImportResetBlocked,
        SupplierImportResetService,
    )

    ticket = importado["ticket"]
    SupplierAccountMovement.create(
        supplier=ticket.supplier,
        document=ticket,
        movement_type=SupplierAccountMovement.TYPE_DISCOUNT,
        amount=Decimal("1000"),
        currency="ARS",
        movement_date=date.today(),
        description="Retencion manual",
        observations="prueba",
        source_ref="SupplierDocument:1:discount:1",
        created_by=importado["admin"].username,
    )
    service = SupplierImportResetService()
    assert any("movimiento(s)" in blocker for blocker in service.blockers())
    with pytest.raises(SupplierImportResetBlocked):
        service.reset(user=importado["admin"])
    assert SupplierDocument.select().count() == 3


# ------------------------------------------------------------------- UI
def test_el_boton_de_limpiar_aparece_solo_con_documentos_importados(importado):
    from app.ui.supplier_ledger import SupplierLedgerPage

    _app()
    admin = importado["admin"]
    page = SupplierLedgerPage(user=admin, current_username=admin.username)
    assert not page.reset_import_button.isHidden()

    secretaria = importado["secretaria"]
    page_secretaria = SupplierLedgerPage(
        user=secretaria, current_username=secretaria.username
    )
    assert page_secretaria.reset_import_button.isHidden()


def test_el_boton_de_limpiar_borra_y_refresca_la_pantalla(importado, monkeypatch):
    from PyQt5.QtWidgets import QMessageBox

    from app.models.suppliers import SupplierDocument
    from app.ui.supplier_ledger import SupplierLedgerPage

    _app()
    admin = importado["admin"]
    shown = {}
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: shown.setdefault("info", a[2]))
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: pytest.fail(a[2]))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    page = SupplierLedgerPage(user=admin, current_username=admin.username)
    assert page.position_table.rowCount() == 1

    result = page.reset_import_data()

    assert result is not None
    assert SupplierDocument.select().count() == 0
    assert page.position_table.rowCount() == 0
    assert page.payable_label.text() == "A pagar: $ 0,00"
    assert "No hay documentos importados" in page.exclusion_label.text()
    assert page.reset_import_button.isHidden()
    assert "Se borraron 3 documentos importados" in shown["info"]


def test_cancelar_la_confirmacion_no_borra(importado, monkeypatch):
    from PyQt5.QtWidgets import QMessageBox

    from app.models.suppliers import SupplierDocument
    from app.ui.supplier_ledger import SupplierLedgerPage

    _app()
    admin = importado["admin"]
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.No)
    page = SupplierLedgerPage(user=admin, current_username=admin.username)
    assert page.reset_import_data() is None
    assert SupplierDocument.select().count() == 3


def test_la_limpieza_bloqueada_avisa_sin_borrar(importado, monkeypatch):
    from PyQt5.QtWidgets import QMessageBox

    from app.models.suppliers import SupplierDocument
    from app.services.supplier_ledger_service import (
        AllocationRequest,
        SupplierLedgerService,
    )
    from app.ui.supplier_ledger import SupplierLedgerPage

    _app()
    reply = {}
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: reply.setdefault("warn", a[2]))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: pytest.fail("no debe preguntar"))
    ticket = importado["ticket"]
    SupplierLedgerService(importado["admin"].username).register_payment(
        supplier=ticket.supplier,
        amount=Decimal("1000"),
        method="efectivo",
        allocations=[AllocationRequest(ticket, Decimal("1000"))],
    )
    page = SupplierLedgerPage(
        user=importado["admin"], current_username=importado["admin"].username
    )
    assert page.reset_import_data() is None
    assert "No se borró nada" in reply["warn"]
    assert "pago" in reply["warn"]
    assert SupplierDocument.select().count() == 3


def test_sin_permiso_no_limpia_aunque_llame_al_metodo(importado, monkeypatch):
    from PyQt5.QtWidgets import QMessageBox

    from app.models.suppliers import SupplierDocument
    from app.ui.supplier_ledger import SupplierLedgerPage

    _app()
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: None)
    secretaria = importado["secretaria"]
    page = SupplierLedgerPage(
        user=secretaria, current_username=secretaria.username
    )
    assert page.reset_import_data() is None
    assert SupplierDocument.select().count() == 3


# --------------------------------------------------------------- script
def test_el_script_sin_apply_solo_muestra_la_vista_previa(importado, capsys):
    from app.models.suppliers import SupplierDocument
    from scripts.reset_supplier_import import main

    codigo = main([], database=importado["db"])

    assert codigo == 0
    salida = capsys.readouterr().out
    assert "VISTA PREVIA" in salida
    assert "Documentos importados: 3" in salida
    assert SupplierDocument.select().count() == 3


def test_el_script_apply_exige_usuario(importado, capsys):
    from app.models.suppliers import SupplierDocument
    from scripts.reset_supplier_import import main

    assert main(["--apply"], database=importado["db"]) == 2
    assert "Falta --usuario" in capsys.readouterr().err
    assert SupplierDocument.select().count() == 3


def test_el_script_apply_limpia_y_audita(importado, capsys):
    from app.models.audit import AuditLog
    from app.models.suppliers import Supplier, SupplierDocument
    from scripts.reset_supplier_import import main
    from app.services.supplier_import_reset_service import AUDIT_ACTION

    codigo = main(
        ["--apply", "--usuario", importado["admin"].username],
        database=importado["db"],
    )

    assert codigo == 0
    assert "APLICADO" in capsys.readouterr().out
    assert SupplierDocument.select().count() == 0
    assert Supplier.select().count() == 1
    auditoria = AuditLog.select().where(AuditLog.action == AUDIT_ACTION).get()
    assert auditoria.user == importado["admin"].username


def test_el_script_rechaza_un_usuario_que_no_es_administrador(importado, capsys):
    from app.models.suppliers import SupplierDocument
    from scripts.reset_supplier_import import main

    codigo = main(
        ["--apply", "--usuario", importado["secretaria"].username],
        database=importado["db"],
    )

    assert codigo == 1
    assert "administrador" in capsys.readouterr().err
    assert SupplierDocument.select().count() == 3
