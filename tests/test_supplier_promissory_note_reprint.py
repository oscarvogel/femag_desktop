"""Tests de reimpresión de pagarés (#1023)."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import date, datetime
from decimal import Decimal

from PyQt5.QtCore import Qt
from pypdf import PdfReader

_QT_APP = None


def _app():
    global _QT_APP
    from PyQt5.QtWidgets import QApplication

    _QT_APP = QApplication.instance() or QApplication([])
    return _QT_APP


def _pdf_text(path) -> str:
    return "\n".join(page.extract_text() or "" for page in PdfReader(str(path)).pages)


def _supplier(name="GONZALEZ OLIVERA DAMIAN", codes=("0914",), tax_id="30973565"):
    from app.models.suppliers import Supplier, SupplierLegacyCode

    supplier = Supplier.create(
        name=name, normalized_name=name, locality="PUERTO RICO", tax_id=tax_id
    )
    for code in codes:
        SupplierLegacyCode.create(
            supplier=supplier,
            code=code,
            source_key=f"femagfab:proveedo:{code}",
            name=name,
        )
    return supplier


def _user(username, profile):
    from app.services.auth_service import AuthService

    return AuthService().create_user(username, "clave", profile)


def _pagare(supplier, *, number="0636", amount="1500000.00"):
    from app.services.supplier_promissory_note_service import (
        SupplierPromissoryNoteService,
    )

    return SupplierPromissoryNoteService("admin_pagare").issue(
        supplier=supplier,
        issued_at=date(2026, 12, 1),
        amount=Decimal(amount),
        concept="ANTICIPO",
        number=number,
    )


def _select_document(page, document_id: int) -> None:
    table = page.document_table
    for row in range(table.rowCount()):
        item = table.item(row, 0)
        if item is not None and item.data(Qt.UserRole) == document_id:
            table.selectRow(row)
            return
    raise AssertionError(f"No se encontro el documento {document_id} en la tabla")


def test_el_pdf_del_pagare_es_a5_apaisado(db, tmp_path):
    from reportlab.lib.pagesizes import A5, landscape

    from app.reports.promissory_note_pdf import export_promissory_note_pdf

    supplier = _supplier()
    pagare = _pagare(supplier)
    destino = tmp_path / "pagare_a5.pdf"

    export_promissory_note_pdf(pagare, supplier, str(destino), legacy_code="0914")

    width, height = landscape(A5)
    page = PdfReader(str(destino)).pages[0]
    assert abs(float(page.mediabox.width) - width) < 1
    assert abs(float(page.mediabox.height) - height) < 1


def test_el_pdf_a4_2up_tiene_dos_pagares_y_es_a4(db, tmp_path):
    from reportlab.lib.pagesizes import A4

    from app.reports.promissory_note_pdf import (
        export_promissory_note_pdf_a4_two_up,
    )

    supplier = _supplier()
    pagare = _pagare(supplier)
    destino = tmp_path / "pagare_a4_2up.pdf"

    export_promissory_note_pdf_a4_two_up(
        pagare,
        supplier,
        str(destino),
        legacy_code="0914",
        reprint=True,
    )

    reader = PdfReader(str(destino))
    assert len(reader.pages) == 1
    page = reader.pages[0]
    assert abs(float(page.mediabox.width) - A4[0]) < 1
    assert abs(float(page.mediabox.height) - A4[1]) < 1

    text = _pdf_text(destino)
    assert text.count("0636") >= 2
    assert text.count("REIMPRESIÓN") >= 2
    assert "CORTAR" in text


def test_el_pdf_de_reimpresion_y_anulado_lleva_las_marcas(db, tmp_path):
    from app.reports.promissory_note_pdf import export_promissory_note_pdf

    supplier = _supplier()
    pagare = _pagare(supplier)
    destino = tmp_path / "pagare_reimpreso.pdf"

    export_promissory_note_pdf(
        pagare,
        supplier,
        str(destino),
        legacy_code="0914",
        reprint=True,
        reprinted_at=datetime(2026, 12, 3, 10, 30),
        annulled=True,
    )
    text = _pdf_text(destino)

    assert "REIMPRESIÓN" in text
    assert "03/12/2026 10:30" in text
    assert "ANULADO" in text
    assert "0636" in text
    assert "GONZALEZ OLIVERA DAMIAN" in text


def test_el_boton_reimprime_un_pagare_nativo_y_audita(
    db, tmp_path, monkeypatch
):
    from app.models.audit import AuditLog
    from app.services.permission_service import PermissionService
    from app.ui import supplier_ledger

    _app()
    PermissionService().seed_defaults()
    admin = _user("admin_reimpresion", "Administrador")
    supplier = _supplier()
    pagare = _pagare(supplier)
    monkeypatch.setattr(supplier_ledger, "PROMISSORY_NOTES_DIR", tmp_path)
    monkeypatch.setattr(
        supplier_ledger.QDesktopServices,
        "openUrl",
        staticmethod(lambda url: True),
    )

    page = supplier_ledger.SupplierLedgerPage(
        user=admin, current_username=admin.username
    )
    page.refresh()
    page._select_supplier(supplier.id)
    _select_document(page, pagare.id)
    assert page.reprint_note_button.isEnabled()

    path = page.reprint_selected_promissory_note()

    assert path is not None and path.exists()
    text = _pdf_text(path)
    assert "REIMPRESIÓN" in text
    assert "ANULADO" not in text
    audit = AuditLog.get(
        AuditLog.action == "reimprimir_pagare_proveedor",
        AuditLog.record_ref == f"SupplierDocument:{pagare.id}",
    )
    assert audit.new_value["number"] == "0636"
    assert audit.new_value["status"] == "activo"
    assert audit.new_value["mode"] == "a5"
    page.close()


def test_el_boton_imprime_dos_pagares_en_a4(db, tmp_path, monkeypatch):
    from app.models.audit import AuditLog
    from app.services.permission_service import PermissionService
    from app.ui import supplier_ledger

    _app()
    PermissionService().seed_defaults()
    admin = _user("admin_2up", "Administrador")
    supplier = _supplier()
    pagare = _pagare(supplier)
    monkeypatch.setattr(supplier_ledger, "PROMISSORY_NOTES_DIR", tmp_path)
    monkeypatch.setattr(
        supplier_ledger.QDesktopServices,
        "openUrl",
        staticmethod(lambda url: True),
    )

    page = supplier_ledger.SupplierLedgerPage(
        user=admin, current_username=admin.username
    )
    page.refresh()
    page._select_supplier(supplier.id)
    _select_document(page, pagare.id)
    assert page.print_a4_button.isEnabled()

    path = page.print_selected_promissory_note_a4_two_up()

    assert path is not None and path.exists()
    assert path.name.endswith("_a4_2up.pdf")
    text = _pdf_text(path)
    assert text.count("0636") >= 2
    assert "CORTAR" in text
    audit = AuditLog.get(
        AuditLog.action == "reimprimir_pagare_proveedor",
        AuditLog.record_ref == f"SupplierDocument:{pagare.id}",
    )
    assert audit.new_value["mode"] == "a4_2up"
    page.close()


def test_el_boton_no_reimprime_un_pagare_importado(db):
    from app.models.suppliers import SupplierDocument
    from app.services.permission_service import PermissionService
    from app.ui.supplier_ledger import SupplierLedgerPage

    _app()
    PermissionService().seed_defaults()
    admin = _user("admin_reimpresion_importado", "Administrador")
    supplier = _supplier()
    importado = SupplierDocument.create(
        supplier=supplier,
        kind=SupplierDocument.KIND_PROMISSORY_NOTE,
        source_key="femagfab:documentos:0630",
        source_instance="femagfab",
        source_code="0630",
        issued_at=date(2026, 11, 13),
        amount=Decimal("1000000.00"),
        balance=Decimal("1000000.00"),
        source_hash="x",
    )

    page = SupplierLedgerPage(user=admin, current_username=admin.username)
    page.refresh()
    page._select_supplier(supplier.id)
    _select_document(page, importado.id)

    assert not page.reprint_note_button.isEnabled()
    page.close()


def test_el_permiso_de_reimpresion_es_el_de_reimprimir(db):
    from app.services.auth_service import AuthService
    from app.services.permission_service import PermissionService
    from app.services.supplier_promissory_note_service import (
        can_reprint_promissory_notes,
    )

    PermissionService().seed_defaults()
    auth = AuthService()
    admin = auth.create_user("admin_permiso_reimprimir", "clave", "Administrador")
    inactivo = auth.create_user("inactivo_permiso_reimprimir", "clave", "Administrador")
    inactivo.active = False
    inactivo.save()

    assert can_reprint_promissory_notes(admin) is True
    assert can_reprint_promissory_notes(inactivo) is False
    assert can_reprint_promissory_notes(None) is False
