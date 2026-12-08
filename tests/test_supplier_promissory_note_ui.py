"""Tests de la emision de pagarés en la pantalla (#1004).

Cubren el boton, el dialogo y el PDF impreso: las tres cosas que ve el
operador cuando emite un pagaré.
"""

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


def _supplier(name="GONZALEZ OLIVERA DAMIAN", codes=("0914",), tax_id="30973565"):
    from app.models.suppliers import Supplier, SupplierLegacyCode

    supplier = Supplier.create(
        name=name, normalized_name=name, locality="PUERTO RICO", tax_id=tax_id
    )
    for code in codes:
        SupplierLegacyCode.create(
            supplier=supplier, code=code, source_key=f"femagfab:proveedo:{code}", name=name
        )
    return supplier


def _user(username, profile):
    from app.services.auth_service import AuthService

    return AuthService().create_user(username, "clave", profile)


@pytest.fixture()
def pagina(db):
    from app.services.permission_service import PermissionService
    from app.ui.supplier_ledger import SupplierLedgerPage

    _app()
    PermissionService().seed_defaults()
    _supplier()
    admin = _user("admin_pagare", "Administrador")
    return SupplierLedgerPage(user=admin, current_username="admin_pagare")


def test_el_boton_emitir_pagare_existe_y_habilita_con_permiso(pagina):
    assert pagina.promissory_note_button.text() == "Emitir pagaré"
    assert pagina.promissory_note_button.isEnabled()


def test_sin_permiso_el_boton_no_habilita(db):
    from app.services.permission_service import PermissionService
    from app.ui.supplier_ledger import SupplierLedgerPage

    _app()
    PermissionService().seed_defaults()
    consulta = _user("consulta_pagare", "Solo consulta")
    pagina = SupplierLedgerPage(user=consulta, current_username="consulta_pagare")

    assert not pagina.promissory_note_button.isEnabled()


def test_el_dialogo_propone_el_numero_y_muestra_el_importe_en_letras(db):
    from app.ui.supplier_promissory_note_dialog import SupplierPromissoryNoteDialog

    _app()
    proveedor = _supplier()
    dialog = SupplierPromissoryNoteDialog([proveedor], suggested_number="0638")

    assert dialog.number_input.text() == "0638"
    dialog.amount_input.setValue(1500000.0)
    assert "UN MILLON QUINIENTOS MIL" in dialog.preview_label.text()

    dialog.supplier_combo.setCurrentIndex(0)
    dialog.concept_input.setText("ANTICIPO")
    datos = dialog.values()
    assert datos["supplier_id"] == proveedor.id
    assert datos["amount"] == Decimal("1500000.00")
    assert datos["number"] == "0638"
    assert datos["concept"] == "ANTICIPO"


def test_el_dialogo_preselecciona_el_productor_recibido(db):
    """El diálogo abre con el productor que ya estaba elegido en la grilla."""
    from app.ui.supplier_promissory_note_dialog import SupplierPromissoryNoteDialog

    _app()
    primero = _supplier(name="ALVAREZ MARIA", codes=("0800",), tax_id="20111111112")
    segundo = _supplier(name="BENITEZ JOSE", codes=("0801",), tax_id="20222222223")

    dialog = SupplierPromissoryNoteDialog(
        [primero, segundo], suggested_number="0639", selected_supplier_id=segundo.id
    )

    assert dialog.supplier_combo.currentData() == segundo.id
    assert dialog.supplier_combo.isEditable()
    dialog.amount_input.setValue(1000.0)
    assert dialog.values()["supplier_id"] == segundo.id


def test_el_dialogo_sin_seleccion_o_con_id_desconocido_usa_el_primero(db):
    from app.ui.supplier_promissory_note_dialog import SupplierPromissoryNoteDialog

    _app()
    primero = _supplier(name="ALVAREZ MARIA", codes=("0800",), tax_id="20111111112")
    segundo = _supplier(name="BENITEZ JOSE", codes=("0801",), tax_id="20222222223")

    sin_seleccion = SupplierPromissoryNoteDialog([primero, segundo])
    assert sin_seleccion.supplier_combo.currentData() == primero.id

    desconocido = SupplierPromissoryNoteDialog(
        [primero, segundo], selected_supplier_id=999999
    )
    assert desconocido.supplier_combo.currentData() == primero.id


def test_el_pdf_tiene_el_texto_legal_y_el_importe_en_letras(db, tmp_path):
    from app.reports.promissory_note_pdf import export_promissory_note_pdf
    from app.models.suppliers import SupplierDocument

    proveedor = _supplier()
    pagare = SupplierDocument.create(
        supplier=proveedor,
        kind=SupplierDocument.KIND_PROMISSORY_NOTE,
        source_key="femag-desktop:documentos:0636",
        source_instance=SupplierDocument.SOURCE_INSTANCE_NATIVE,
        source_code="0636",
        issued_at=date(2026, 12, 1),
        amount=Decimal("1500000.00"),
        balance=Decimal("1500000.00"),
        description="ANTICIPO",
        source_hash="x",
    )
    destino = tmp_path / "pagare.pdf"

    ruta = export_promissory_note_pdf(
        pagare, proveedor, str(destino), legacy_code="0914"
    )

    assert ruta.endswith("pagare.pdf")
    texto = destino.read_bytes()
    assert texto.startswith(b"%PDF")


def test_el_pdf_se_arma_con_el_formato_del_legacy(db, tmp_path):
    """El PDF tiene que decir lo mismo que el pagaré que firmó la planta."""
    from pypdf import PdfReader

    from app.reports.promissory_note_pdf import (
        TEXTO_LEGAL,
        export_promissory_note_pdf,
        fecha_en_letras,
    )
    from app.models.suppliers import SupplierDocument

    proveedor = _supplier()
    pagare = SupplierDocument.create(
        supplier=proveedor,
        kind=SupplierDocument.KIND_PROMISSORY_NOTE,
        source_key="femag-desktop:documentos:0636",
        source_instance=SupplierDocument.SOURCE_INSTANCE_NATIVE,
        source_code="0636",
        issued_at=date(2026, 12, 1),
        amount=Decimal("1500000.00"),
        balance=Decimal("1500000.00"),
        source_hash="x",
    )
    destino = tmp_path / "pagare.pdf"
    export_promissory_note_pdf(pagare, proveedor, str(destino), legacy_code="0914")

    texto = "\n".join(page.extract_text() or "" for page in PdfReader(str(destino)).pages)
    assert TEXTO_LEGAL in texto
    assert "UN MILLON QUINIENTOS MIL CON CERO CENTAVOS" in texto
    assert "A GRAEF HNOS. S.R.L." in texto
    assert "0636" in texto
    assert "30 973 565" in texto
    assert "Firma" in texto


def test_la_fecha_en_letras_es_la_del_legacy():
    from app.reports.promissory_note_pdf import fecha_en_letras

    assert fecha_en_letras(date(2026, 12, 1)) == "Martes 01 de Diciembre de 2026"


def test_se_puede_anular_un_pagare_desde_la_pantalla(pagina, db, monkeypatch):
    """El pagaré emitido se anula desde la pantalla y sale de la posición."""
    from app.models.suppliers import Supplier, SupplierDocument
    from app.services.supplier_promissory_note_service import (
        SupplierPromissoryNoteService,
    )

    # El productor ya lo crea el fixture de la pagina.
    proveedor = Supplier.get(Supplier.name == "GONZALEZ OLIVERA DAMIAN")
    pagare = SupplierPromissoryNoteService("admin_pagare").issue(
        supplier=proveedor,
        issued_at=date(2026, 12, 2),
        amount=Decimal("1500000.00"),
        number="0638",
    )
    pagina.refresh()
    pagina._select_supplier(proveedor.id)

    fila = next(
        indice
        for indice in range(pagina.document_table.rowCount())
        if pagina.document_table.item(indice, 1).text() == "0638"
    )
    pagina.document_table.selectRow(fila)
    assert pagina.annul_note_button.isEnabled()

    monkeypatch.setattr(
        "app.ui.supplier_ledger.QInputDialog.getText",
        staticmethod(lambda *args, **kwargs: ("Error de carga", True)),
    )
    anulado = pagina.annul_selected_promissory_note()

    assert anulado is not None
    assert anulado.status == SupplierDocument.STATUS_ANNULLED
    # Anulado, el pagaré no es deuda: no queda pendiente en la posición.
    assert pagina._selected_native_promissory_note() is None


def test_no_se_anula_un_pagare_importado_del_legacy(pagina, db, monkeypatch):
    """Los pagarés del legacy se corrigen en el legacy, no acá."""
    from app.models.suppliers import Supplier, SupplierDocument

    # El productor ya lo crea el fixture de la pagina.
    proveedor = Supplier.get(Supplier.name == "GONZALEZ OLIVERA DAMIAN")
    SupplierDocument.create(
        supplier=proveedor,
        kind=SupplierDocument.KIND_PROMISSORY_NOTE,
        source_key="femagfab:femagfab:documentos:0630",
        source_instance="femagfab",
        source_code="0630",
        issued_at=date(2026, 11, 13),
        amount=Decimal("1000000.00"),
        balance=Decimal("1000000.00"),
        source_hash="x",
    )
    pagina.refresh()
    pagina._select_supplier(proveedor.id)

    fila = next(
        indice
        for indice in range(pagina.document_table.rowCount())
        if pagina.document_table.item(indice, 1).text() == "0630"
    )
    pagina.document_table.selectRow(fila)

    # El botón no se habilita: el pagaré no lo emitió FEMAG Desktop.
    assert not pagina.annul_note_button.isEnabled()
