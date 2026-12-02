"""Contraste de la compensacion contra la base real (issue #1005).

Igual que el script de #1004, esto **no** usa SQLite: se conecta a un
MariaDB/MySQL real con el legacy importado y comprueba las invariantes de la
compensacion:

1. El pendiente del pagaré y el del ticket bajan ambos por el importe.
2. El **neto del productor no cambia**.
3. Quedan dos movimientos de igual magnitud y signo opuesto.
4. La posicion y el libro cuadran.
5. Al anular la compensacion, el pendiente vuelve a los dos documentos.

Uso::

    python scripts/validate_issue_1005_compensacion_base_real.py \
        --host 127.0.0.1 --port 3307 --legacy-db femagfab \
        --target-db femag_pagare_test --user femagtest --password femagtest

Sale con codigo 0 si todas las invariantes se cumplen.
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config.database import bind_database, build_mysql_database  # noqa: E402
from app.config.schema import ensure_runtime_schema  # noqa: E402
from app.models import ALL_MODELS, SYNC_MODELS  # noqa: E402
from app.models.security import User  # noqa: E402
from app.models.suppliers import (  # noqa: E402
    SupplierAccountMovement,
    SupplierCompensation,
    SupplierDocument,
)
from app.services.auth_service import AuthService  # noqa: E402
from app.services.permission_service import PermissionService  # noqa: E402
from app.services.supplier_compensation_service import (  # noqa: E402
    SupplierCompensationService,
)
from app.services.supplier_ledger_service import SupplierLedgerService  # noqa: E402
from app.services.supplier_position_service import (  # noqa: E402
    SupplierPositionFilters,
    SupplierPositionService,
)

CENT = Decimal("0.01")


def _settings(host: str, port: int, database: str, user: str, password: str):
    from app.config.settings import Settings

    return Settings(
        app_env="validacion",
        db_engine="mysql",
        db_host=host,
        db_port=port,
        db_name=database,
        db_user=user,
        db_password=password,
        sqlite_path=Path("outputs") / "validacion.db",
        demo=False,
        backup_dir=Path("outputs") / "backups",
        backup_extra_dir=None,
        log_level="WARNING",
    )


def _fail(mensaje: str) -> None:
    print(f"  FALLA: {mensaje}")
    raise SystemExit(1)


def _posicion(supplier_id: int):
    resultado = SupplierPositionService().position(
        SupplierPositionFilters(supplier_id=supplier_id)
    )
    return next(
        (row for row in resultado.rows if row.supplier_id == supplier_id), None
    )


def _saldo_libro(supplier_id: int) -> Decimal:
    total = Decimal("0.00")
    for movimiento in SupplierAccountMovement.select().where(
        SupplierAccountMovement.supplier == supplier_id
    ):
        total += Decimal(str(movimiento.amount))
    return total.quantize(CENT)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=3307)
    parser.add_argument("--target-db", default="femag_pagare_test")
    parser.add_argument("--legacy-db", default="femagfab")
    parser.add_argument("--user", default="femagtest")
    parser.add_argument("--password", default="femagtest")
    args = parser.parse_args(argv)

    settings = _settings(
        args.host, args.port, args.target_db, args.user, args.password
    )
    database = build_mysql_database(settings)
    bind_database(database)
    database.connect(reuse_if_open=True)
    print(f"Base de FEMAG de prueba: {args.host}:{args.port}/{args.target_db}")
    database.create_tables([*ALL_MODELS, *SYNC_MODELS])
    ensure_runtime_schema(database)

    PermissionService().seed_defaults()
    usuario = User.get_or_none(User.username == "validador_compensacion")
    if usuario is None:
        usuario = AuthService().create_user(
            "validador_compensacion", "clave-de-prueba", "Administrador"
        )

    from app.importers.femagfab import FemagFabSource
    from app.services.supplier_femagfab_sync_service import (
        FemagFabSupplierSyncService,
    )

    origen = FemagFabSource(
        host=args.host,
        port=args.port,
        database=args.legacy_db,
        user=args.user,
        password=args.password,
    )
    print("Importando el legacy con el importador de la aplicacion...")
    resultado = FemagFabSupplierSyncService(source=origen).run(user=usuario)
    for linea in resultado.summary_lines():
        print(f"  {linea}")

    # --- Un productor con pagaré y ticket pendientes --------------------
    documentos = list(
        SupplierDocument.select().where(
            SupplierDocument.status == SupplierDocument.STATUS_ACTIVE
        )
    )
    pendientes: dict[int, dict[str, list]] = {}
    for documento in documentos:
        pendiente = SupplierLedgerService.document_pending(documento)
        if pendiente <= 0:
            continue
        grupo = pendientes.setdefault(
            documento.supplier_id, {"notes": [], "tickets": []}
        )
        if documento.kind == SupplierDocument.KIND_PROMISSORY_NOTE:
            grupo["notes"].append((documento, pendiente))
        elif documento.kind == SupplierDocument.KIND_TICKET:
            grupo["tickets"].append((documento, pendiente))

    compensables = {
        proveedor: grupo
        for proveedor, grupo in pendientes.items()
        if grupo["notes"] and grupo["tickets"]
    }
    print(
        f"\nProductores con pagaré y ticket pendientes: {len(compensables)}"
    )
    if not compensables:
        _fail("no hay ningun productor con pagaré y ticket pendientes")
    proveedor_id = sorted(compensables)[0]
    grupo = compensables[proveedor_id]
    pagaré, pendiente_pagaré = grupo["notes"][0]
    ticket, pendiente_ticket = grupo["tickets"][0]
    importe = min(pendiente_pagaré, pendiente_ticket)
    print(
        f"  productor {proveedor_id}: pagaré {pagaré.source_code} "
        f"({pendiente_pagaré:,.2f}) contra ticket {ticket.source_code} "
        f"({pendiente_ticket:,.2f}) -> se compensa {importe:,.2f}"
    )

    # --- 1..4. Compensar y medir ---------------------------------------
    antes = _posicion(proveedor_id)
    saldo_antes = _saldo_libro(proveedor_id)
    print(
        f"  antes   -> a pagar {antes.payable} | a cobrar {antes.receivable} | "
        f"neto {antes.net} | libro {saldo_antes}"
    )

    servicio = SupplierCompensationService(usuario.username)
    compensacion = servicio.compensate(
        supplier=pagaré.supplier,
        promissory_note=pagaré,
        ticket=ticket,
        amount=importe,
        compensation_date=date.today(),
        observations="VALIDACION #1005",
    )
    print(f"  compensacion registrada: {compensacion.id}")

    despues = _posicion(proveedor_id)
    saldo_despues = _saldo_libro(proveedor_id)
    print(
        f"  despues -> a pagar {despues.payable} | a cobrar {despues.receivable} | "
        f"neto {despues.net} | libro {saldo_despues}"
    )

    if despues.payable - antes.payable != -importe:
        _fail(f"«A pagar» cambio {despues.payable - antes.payable} y no -{importe}")
    if despues.receivable - antes.receivable != -importe:
        _fail(
            f"«A cobrar» cambio {despues.receivable - antes.receivable} y no "
            f"-{importe}"
        )
    if despues.net != antes.net:
        _fail(
            f"el neto cambio ({antes.net} -> {despues.net}): la compensacion "
            "no puede cambiar el neto del productor"
        )
    if SupplierLedgerService.document_pending(pagaré) != pendiente_pagaré - importe:
        _fail("el pendiente del pagaré no bajo por el importe compensado")
    if SupplierLedgerService.document_pending(ticket) != pendiente_ticket - importe:
        _fail("el pendiente del ticket no bajo por el importe compensado")
    if saldo_despues != saldo_antes:
        _fail(
            f"el saldo del libro cambio {saldo_despues - saldo_antes} y no 0: la "
            "compensacion no puede cambiar el saldo del productor"
        )
    if saldo_despues != despues.net:
        _fail(
            f"la posicion y el libro no cuadran: posicion {despues.net} | "
            f"libro {saldo_despues}"
        )

    movimientos = list(
        SupplierAccountMovement.select().where(
            SupplierAccountMovement.compensation == compensacion
        )
    )
    if len(movimientos) != 2:
        _fail(f"se esperaban 2 movimientos y hay {len(movimientos)}")
    importes = sorted(Decimal(str(movimiento.amount)) for movimiento in movimientos)
    if importes != [-importe, importe]:
        _fail(f"los movimientos no son opuestos: {importes}")

    # --- 5. Anular: el pendiente vuelve --------------------------------
    servicio.annull(compensacion, authorized_by=usuario, reason="VALIDACION")
    anulada = _posicion(proveedor_id)
    if anulada.net != antes.net:
        _fail(f"tras anular, el neto quedo en {anulada.net} y no {antes.net}")
    if SupplierLedgerService.document_pending(pagaré) != pendiente_pagaré:
        _fail("tras anular, el pendiente del pagaré no volvio")
    if SupplierLedgerService.document_pending(ticket) != pendiente_ticket:
        _fail("tras anular, el pendiente del ticket no volvio")

    print("\nOK: todas las invariantes se cumplen contra la base real.")
    print("  los dos pendientes bajaron por el importe")
    print("  el neto del productor no cambio")
    print("  quedan dos movimientos opuestos")
    print("  la posicion y el libro cuadran")
    print("  al anular, el pendiente vuelve a los dos documentos")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
