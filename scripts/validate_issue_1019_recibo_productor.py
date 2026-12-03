"""Validacion del recibo de pago a productor contra el caso real (#1019).

Genera el recibo del pago **OPP-00000003** del productor **0725 (LOPEZ
OSCAR)** sobre la base de validacion ``femag_pagare_test`` y comprueba que el
PDF tenga los datos del caso:

- cinco tickets imputados por **690.200,00**;
- retencion de **500.000,00** sobre tickets previos;
- total aplicado **1.190.200,00**;
- importe en letras y leyenda de que la retencion no sale de la caja.

El caso se crea con ``scripts/validate_issue_1006_retencion_base_real.py``. Si
no existe, este script lo indica y sale con codigo 1.

Uso::

    python scripts/validate_issue_1019_recibo_productor.py

Sale con codigo 0 si el recibo contiene todo lo esperado.
"""

from __future__ import annotations

import argparse
import sys
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pypdf import PdfReader  # noqa: E402

from app.config.database import bind_database, build_mysql_database  # noqa: E402
from app.config.settings import Settings  # noqa: E402

PAYMENT_NUMBER = "OPP-00000003"
SUPPLIER_CODE = "0725"


def _settings(host: str, port: int, database: str, user: str, password: str) -> Settings:
    return Settings(
        app_env="validacion",
        db_engine="mysql",
        db_host=host,
        db_port=port,
        db_name=database,
        db_user=user,
        db_password=password,
        sqlite_path=Path("outputs") / "validacion_recibo.db",
        demo=False,
        backup_dir=Path("outputs") / "backups",
        backup_extra_dir=None,
        log_level="WARNING",
    )


def _text(path: Path) -> str:
    return "\n".join(
        (page.extract_text() or "") for page in PdfReader(str(path)).pages
    )


def _money(value) -> str:
    text = f"{Decimal(str(value)):,.2f}"
    return text.replace(",", "_").replace(".", ",").replace("_", ".")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=3307)
    parser.add_argument("--database", default="femag_pagare_test")
    parser.add_argument("--user", default="femagtest")
    parser.add_argument("--password", default="femagtest")
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("outputs") / "validacion_cuenta_0725",
    )
    args = parser.parse_args(argv)

    database = build_mysql_database(
        _settings(args.host, args.port, args.database, args.user, args.password)
    )
    bind_database(database)
    database.connect(reuse_if_open=True)

    from app.models.suppliers import SupplierPayment
    from app.services.supplier_payment_receipt_print_service import (
        SupplierPaymentReceiptPrintService,
    )

    payment = SupplierPayment.get_or_none(
        SupplierPayment.number == PAYMENT_NUMBER
    )
    if payment is None:
        print(
            f"No esta el pago {PAYMENT_NUMBER}. Corra primero "
            "scripts/validate_issue_1006_retencion_base_real.py."
        )
        database.close()
        return 1
    if SUPPLIER_CODE not in payment.supplier.legacy_code_list:
        print(
            f"El pago {PAYMENT_NUMBER} no es del productor {SUPPLIER_CODE}: "
            f"{payment.supplier.legacy_code_list}."
        )
        database.close()
        return 1

    path = SupplierPaymentReceiptPrintService(
        current_user="validador_retencion"
    ).export_pdf(payment, args.output_dir)
    text = _text(path)

    expected = {
        "titulo": "RECIBO DE PAGO",
        "numero": PAYMENT_NUMBER,
        "productor": "LOPEZ OSCAR",
        "codigos": "0725, 0752",
        "ticket 1": "000000045048",
        "ticket 2": "000000045052",
        "ticket 3": "000000045059",
        "ticket 4": "000000045066",
        "ticket 5": "000000045072",
        "ticket retenido": "000000044752",
        "efectivo": "690.200,00",
        "retencion": "500.000,00",
        "total aplicado": "1.190.200,00",
        "letras": "SEISCIENTOS NOVENTA MIL DOSCIENTOS CON CERO CENTAVOS",
        "retencion no caja": "no salen de la caja",
        "firma": "Firma del productor",
    }
    missing = [label for label, value in expected.items() if value not in text]
    if missing:
        print(f"FALLA: faltan en el PDF: {', '.join(missing)}")
        print(path)
        database.close()
        return 1

    sum_tickets = sum(
        (Decimal(str(allocation.amount)) for allocation in payment.allocations),
        Decimal("0.00"),
    )
    if sum_tickets != Decimal(str(payment.amount)):
        print(
            f"FALLA: los tickets suman {sum_tickets} y el pago es "
            f"{payment.amount}."
        )
        database.close()
        return 1

    print(f"OK: recibo {PAYMENT_NUMBER} generado en {path}")
    print(f"  productor {SUPPLIER_CODE} - {payment.supplier.name}")
    print(f"  pagado en caja {_money(payment.amount)}")
    print(f"  tickets imputados {_money(sum_tickets)}")
    print("  retencion y total aplicado presentes en el PDF")
    print("  importe en letras y firma presentes")
    database.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
