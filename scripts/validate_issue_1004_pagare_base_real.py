"""Contraste del pagaré nativo contra la base real (issue #1004).

Este script **no** usa SQLite: se conecta a un MariaDB/MySQL real, crea la base
de FEMAG Desktop de prueba, importa el legacy `femagfab` con el importador de
la aplicación, emite un pagaré y comprueba las invariantes:

1. El número propuesto sigue la serie viva del legacy (el siguiente al mayor
   ``documentos.CODIGO``).
2. Emitir el pagaré suma **exactamente** el importe en «A cobrar» del
   productor.
3. Emitir el pagaré **no** suma en «A pagar»: el pagaré es crédito del
   productor, no deuda de la empresa.
4. El pendiente del pagaré es exactamente el importe emitido.
5. La posición y el libro cuadran: el saldo del libro del productor es el
   mismo que el neto de la posición.

Uso (los defaults apuntan al dump local importado en WSL)::

    python scripts/validate_issue_1004_pagare_base_real.py \
        --legacy-host 127.0.0.1 --legacy-port 3307 --legacy-db femagfab \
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
from app.models.suppliers import Supplier, SupplierDocument  # noqa: E402
from app.services.auth_service import AuthService  # noqa: E402
from app.services.permission_service import PermissionService  # noqa: E402
from app.services.supplier_ledger_service import SupplierLedgerService  # noqa: E402
from app.services.supplier_position_service import (  # noqa: E402
    SupplierPositionFilters,
    SupplierPositionService,
)
from app.services.supplier_promissory_note_service import (  # noqa: E402
    SupplierPromissoryNoteService,
)

CENT = Decimal("0.01")
IMPORTE_PRUEBA = Decimal("1500000.00")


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
    servicio = SupplierPositionService()
    resultado = servicio.position(SupplierPositionFilters(supplier_id=supplier_id))
    return next(
        (row for row in resultado.rows if row.supplier_id == supplier_id), None
    )


def _saldo_libro(supplier_id: int) -> Decimal:
    """El saldo del libro: lo que la empresa le debe al productor."""
    from app.models.suppliers import SupplierAccountMovement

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
    usuario = User.get_or_none(User.username == "validador_pagare")
    if usuario is None:
        usuario = AuthService().create_user(
            "validador_pagare", "clave-de-prueba", "Administrador"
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

    # --- 1. La serie numerica sigue al legacy vivo ----------------------
    pagares_vivos = origen.fetch_supplier_promissory_notes()
    maximo_vivo = max(int(nota.code) for nota in pagares_vivos)
    print(f"\nPagarés vivos en {args.legacy_db}.documentos: {len(pagares_vivos)}")
    print(f"MAX(documentos.CODIGO) vivo: {maximo_vivo}")

    servicio = SupplierPromissoryNoteService(usuario.username, source=origen)
    propuesta = servicio.next_number()
    print(f"Número propuesto por FEMAG Desktop: {propuesta.number}")
    if int(propuesta.number) <= maximo_vivo:
        _fail(
            f"el número propuesto ({propuesta.number}) no sigue al legacy vivo "
            f"(máximo {maximo_vivo})"
        )
    ya_usados = {str(nota.code).strip() for nota in pagares_vivos}
    ya_usados |= {
        str(codigo)
        for codigo in SupplierDocument.select(SupplierDocument.source_code).where(
            SupplierDocument.kind == SupplierDocument.KIND_PROMISSORY_NOTE
        )
    }
    if propuesta.number in ya_usados:
        _fail(f"el número propuesto ({propuesta.number}) ya fue usado")

    # --- 2..5. Emitir un pagaré de prueba y medir ----------------------
    from app.models.suppliers import SupplierLegacyCode

    ficha = SupplierLegacyCode.get_or_none(
        SupplierLegacyCode.code == _codigo_del_ultimo_pagare(pagares_vivos)
    )
    productor = ficha.supplier if ficha is not None else None
    if productor is None:
        productor = (
            Supplier.select()
            .join(Supplier.documents)
            .where(SupplierDocument.kind == SupplierDocument.KIND_PROMISSORY_NOTE)
            .order_by(Supplier.id)
            .first()
        )
    if productor is None:
        _fail("no hay ningun productor con pagarés importados")
    print(f"\nProductor de prueba: {productor.name} (id {productor.id})")

    antes = _posicion(productor.id)
    saldo_antes = _saldo_libro(productor.id)
    if antes is None:
        _fail("el productor no aparece en la posición")
    print(f"  antes -> a pagar {antes.payable} | a cobrar {antes.receivable} | "
          f"neto {antes.net} | libro {saldo_antes}")

    pagare = servicio.issue(
        supplier=productor,
        issued_at=date.today(),
        amount=IMPORTE_PRUEBA,
        concept="VALIDACION #1004",
        number=propuesta.number,
    )
    print(f"  pagaré emitido: {pagare.source_code} por {pagare.amount}")

    despues = _posicion(productor.id)
    saldo_despues = _saldo_libro(productor.id)
    print(f"  despues -> a pagar {despues.payable} | a cobrar {despues.receivable} | "
          f"neto {despues.net} | libro {saldo_despues}")

    if despues.receivable - antes.receivable != IMPORTE_PRUEBA:
        _fail(
            f"«A cobrar» sumo {despues.receivable - antes.receivable} y no "
            f"{IMPORTE_PRUEBA}"
        )
    if despues.payable != antes.payable:
        _fail(
            f"«A pagar» cambio ({antes.payable} -> {despues.payable}): el pagaré "
            "es crédito del productor, no deuda de la empresa"
        )
    if despues.net - antes.net != -IMPORTE_PRUEBA:
        _fail(
            f"el neto a pagar cambio {despues.net - antes.net} y no "
            f"-{IMPORTE_PRUEBA}"
        )
    pendiente = SupplierLedgerService.document_pending(pagare)
    if pendiente != IMPORTE_PRUEBA:
        _fail(f"el pendiente del pagaré es {pendiente} y no {IMPORTE_PRUEBA}")
    if saldo_despues != saldo_antes - IMPORTE_PRUEBA:
        _fail(
            f"el saldo del libro cambio {saldo_despues - saldo_antes} y no "
            f"-{IMPORTE_PRUEBA}"
        )
    if saldo_despues != despues.net:
        _fail(
            f"la posicion y el libro no cuadran: posicion {despues.net} | "
            f"libro {saldo_despues}"
        )

    print("\nOK: todas las invariantes se cumplen contra la base real.")
    print(f"  numero {pagare.source_code} sigue al legacy vivo ({maximo_vivo})")
    print("  «A cobrar» sumo exactamente el importe")
    print("  «A pagar» no cambio")
    print("  el pendiente del pagaré es el importe emitido")
    print("  la posicion y el libro cuadran")
    return 0


def _codigo_del_ultimo_pagare(notas) -> str:
    return max(notas, key=lambda nota: int(nota.code)).supplier_code


if __name__ == "__main__":
    raise SystemExit(main())
