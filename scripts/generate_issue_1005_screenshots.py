"""Capturas de la compensacion pagaré <-> ticket (#1005).

Arma una base en memoria con productores **ficticios** que tengan pagaré y
ticket pendientes, compensa uno y captura la pantalla (pestaña
Compensaciones) y el diálogo de compensacion, a la resolucion del cliente
(1638x969) y a 1366x768, en tema claro y oscuro.

Uso: python scripts/generate_issue_1005_screenshots.py [--output-dir DIR]
"""

import argparse
import os
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "windows" if os.name == "nt" else "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from peewee import SqliteDatabase  # noqa: E402
from PyQt5.QtWidgets import QApplication  # noqa: E402

from app.config.database import bind_database  # noqa: E402
from app.models import ALL_MODELS, SYNC_MODELS  # noqa: E402
from app.models.security import User, UserProfile  # noqa: E402
from app.models.suppliers import (  # noqa: E402
    Supplier,
    SupplierDocument,
    SupplierLegacyCode,
)
from app.services.permission_service import PermissionService  # noqa: E402
from app.services.supplier_compensation_service import (  # noqa: E402
    SupplierCompensationService,
)
from app.services.supplier_ledger_service import SupplierLedgerService  # noqa: E402
from app.services.supplier_promissory_note_service import (  # noqa: E402
    SupplierPromissoryNoteService,
)
from generate_ux_screenshots import _capture  # noqa: E402

DEFAULT_OUTPUT = Path("docs") / "screenshots" / "issue_1005"
T = SupplierDocument.KIND_TICKET

# Productores ficticios: nombres y montos inventados para la captura.
DEMO = [
    ("COOPERATIVA YERBATERA DEMO", ("0101", "0102"), [(T, "250000.00", 40), (T, "180000.00", 25)]),
    ("ACOPIO LOS PINOS DEMO", ("0201",), [(T, "310000.00", 70)]),
    ("PRODUCTOR EJEMPLO UNO", ("0301",), [(T, "88000.50", 15)]),
]


class _FakeLegacy:
    """El legacy no esta disponible: la numeracion usa lo ya conocido."""

    configured = False


def _seed() -> User:
    PermissionService().seed_defaults()
    today = date.today()
    counter = 44000
    for name, codes, tickets in DEMO:
        supplier = Supplier.create(name=name, normalized_name=name)
        for code in codes:
            SupplierLegacyCode.create(
                supplier=supplier, code=code, source_key=f"demo:proveedo:{code}", name=name
            )
        for kind, amount, age in tickets:
            counter += 1
            SupplierDocument.create(
                supplier=supplier,
                kind=kind,
                source_key=f"demo:{kind}:{counter}",
                source_code=f"{counter:012d}",
                issued_at=date.fromordinal(today.toordinal() - age),
                amount=Decimal(amount),
                balance=Decimal(amount),
                source_hash="demo",
            )
    profile = UserProfile.get(UserProfile.name == "Administrador")
    user = User.create(username="captura1005", password_hash="x", profile=profile)

    ledger = SupplierLedgerService(user.username)
    ledger.open_ledger_from_imports(cutoff=today)

    # Un pagaré emitido y una compensacion: tiene que verse el rastro.
    productor = Supplier.get(Supplier.name == DEMO[0][0])
    pagaré = SupplierPromissoryNoteService(user.username, source=_FakeLegacy()).issue(
        supplier=productor,
        issued_at=today,
        amount=Decimal("600000.00"),
        concept="ANTICIPO",
        number="0638",
    )
    ticket = (
        productor.documents.where(SupplierDocument.kind == T)
        .order_by(SupplierDocument.id)
        .first()
    )
    SupplierCompensationService(user.username).compensate(
        supplier=productor,
        promissory_note=pagaré,
        ticket=ticket,
        amount=Decimal("180000.00"),
        compensation_date=today,
        observations="Anticipo de diciembre",
    )
    return user


def generate(output_dir: Path) -> list[Path]:
    from app.ui.desktop_app import FemagDesktopWindow
    from app.ui.supplier_compensation_dialog import SupplierCompensationDialog

    output_dir.mkdir(parents=True, exist_ok=True)
    database = SqliteDatabase(":memory:")
    bind_database(database)
    database.connect(reuse_if_open=True)
    database.create_tables([*ALL_MODELS, *SYNC_MODELS])
    app = QApplication.instance() or QApplication([])
    user = _seed()

    window = FemagDesktopWindow(user=user, demo_mode=True)
    window._navigate_to_route("supplier_ledger")
    app.processEvents()
    page = window.stack.currentWidget()
    page.setParent(None)

    from app.ui import theme as theme_module

    theme_module.load_theme = lambda *_a, **_k: theme_module.Theme.LIGHT
    page.refresh()
    page.setStyleSheet(theme_module.stylesheet_for(theme_module.Theme.LIGHT))
    page.show()

    # La pestaña de compensaciones, con el rastro de la compensacion.
    page._select_supplier(Supplier.get(Supplier.name == DEMO[0][0]).id)
    page.detail_tabs.setCurrentIndex(2)

    targets = []
    for width, height in ((1638, 969), (1366, 768)):
        page.resize(width, height)
        app.processEvents()
        target = output_dir / f"01_compensaciones_{width}x{height}.png"
        _capture(page, target)
        targets.append(target)

    # El dialogo de compensacion.
    dialog = SupplierCompensationDialog(
        page.detail_title.text(),
        page._pending_notes(),
        page._pending_tickets(),
        parent=page,
    )
    dialog.note_combo.setCurrentIndex(0)
    dialog.ticket_combo.setCurrentIndex(0)
    dialog.observations_input.setText("Anticipo de diciembre")
    for width, height in ((1638, 969), (1366, 768)):
        if width == 1638:
            dialog.resize(width, height)
        else:
            dialog.adjustSize()
        app.processEvents()
        target = output_dir / f"02_compensar_pagare_contra_ticket_{width}x{height}.png"
        _capture(dialog, target)
        targets.append(target)
    dialog.close()

    # Tema oscuro: la app real, con la pagina dentro de la ventana.
    theme_module.load_theme = lambda *_a, **_k: theme_module.Theme.DARK
    try:
        window.stack.addWidget(page)
        window.stack.setCurrentWidget(page)
        window.setStyleSheet(theme_module.stylesheet_for(theme_module.Theme.DARK))
        page.setStyleSheet(theme_module.stylesheet_for(theme_module.Theme.DARK))
        window.show()
        window.resize(1638, 969)
        app.processEvents()
        page.refresh()
        page._select_supplier(Supplier.get(Supplier.name == DEMO[0][0]).id)
        page.detail_tabs.setCurrentIndex(2)
        app.processEvents()
        target = output_dir / "03_compensaciones_oscuro_1638x969.png"
        _capture(window, target)
        targets.append(target)

        dialog = SupplierCompensationDialog(
            page.detail_title.text(),
            page._pending_notes(),
            page._pending_tickets(),
            parent=page,
        )
        dialog.note_combo.setCurrentIndex(0)
        dialog.ticket_combo.setCurrentIndex(0)
        dialog.adjustSize()
        dialog.show()
        app.processEvents()
        target = output_dir / "04_compensar_pagare_contra_ticket_oscuro_1366x768.png"
        _capture(dialog, target)
        targets.append(target)
        dialog.close()
    finally:
        theme_module.load_theme = lambda *_a, **_k: theme_module.Theme.LIGHT
        page.setStyleSheet(theme_module.stylesheet_for(theme_module.Theme.LIGHT))
        page.refresh()

    page.close()
    window.close()
    return targets


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args(argv)
    for target in generate(args.output_dir):
        print(target)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
