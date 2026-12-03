"""Carga productores demo en una base SQLite para probar cuenta corriente (#1021).

Uso::

    python scripts/seed_supplier_receipt_demo.py
    python scripts/seed_supplier_receipt_demo.py --database-path otra_demo.sqlite3

Solo acepta archivos SQLite. No toca MySQL ni datos de produccion. Es
idempotente: se puede correr varias veces sin duplicar el caso.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config.database import bind_database, build_sqlite_database  # noqa: E402
from app.config.schema import ensure_runtime_schema  # noqa: E402
from app.config.settings import Settings  # noqa: E402
from app.services.demo_supplier_seed_service import seed_demo_suppliers  # noqa: E402
from app.services.permission_service import PermissionService  # noqa: E402


def _settings(path: Path) -> Settings:
    return Settings(
        app_env="demo",
        db_engine="sqlite",
        db_host="127.0.0.1",
        db_port=3306,
        db_name="femag_demo",
        db_user="",
        db_password="",
        sqlite_path=path,
        demo=True,
        backup_dir=Path("backups"),
        backup_extra_dir=None,
        log_level="WARNING",
    )


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--database-path",
        type=Path,
        default=Path("femag_demo.sqlite3"),
    )
    args = parser.parse_args(argv)

    path = args.database_path
    if path.suffix.lower() not in {".sqlite3", ".sqlite", ".db"}:
        print(
            f"FALLA: {path} no parece una base SQLite. Este seed no toca MySQL.",
            file=sys.stderr,
        )
        return 1
    path.parent.mkdir(parents=True, exist_ok=True)

    database = build_sqlite_database(_settings(path))
    bind_database(database)
    database.connect(reuse_if_open=True)
    ensure_runtime_schema(database)
    PermissionService().seed_defaults()

    summary = seed_demo_suppliers()
    print(f"Base demo: {path.resolve()}")
    print(
        "Productores demo: "
        f"{summary['suppliers']} ({summary['suppliers_codes']} codigos legacy)"
    )
    print(
        f"Documentos: {summary['documents']} | "
        f"Pagaré demo: {summary['promissory_notes']} | "
        f"Pagos: {summary['payments']} | "
        f"Cotizaciones DEMO: {summary['exchange_rates']}"
    )
    print("Usuario: demo / demo")
    print("")
    print("Para probar:")
    print("  1. Abrir o reiniciar FEMAG Desktop en modo demo.")
    print("  2. Produccion -> Cuenta corriente productores -> Consultar.")
    print("  3. Elegir LOPEZ OSCAR y abrir la pestana Pagos.")
    print("  4. Seleccionar OPP-00000001 y usar Imprimir recibo.")
    print("  5. El pago de COOP DEMO esta anulado para probar el estado ANULADO.")
    database.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
