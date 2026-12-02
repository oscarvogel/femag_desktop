"""Contraste de la retencion contra la base real (issue #1006).

Reproduce en FEMAG Desktop un caso **real** del legacy y comprueba que el
resultado es el mismo:

- Productor: **0725**.
- Fecha: **07/05/2026**, caja 1.
- Efectivo: **690.200,00** (movimiento de caja E, detalle con 5 COMP).
- Retencion: **500.000,00** (movimiento de caja I, detalle ``Descuento
  aplicado``), del mismo dia y de la misma caja.
- Los 5 tickets del pago: 45048, 45052, 45059, 45066 y 45072, del 06/05/2026,
  a 140.000 la tonelada. Sus importes suman **exactamente 690.200,00**: el
  efectivo cubrio los cinco tickets.

Lo que se comprueba:

1. Los cinco tickets quedan con pendiente **0**, igual que el ``SALDO`` del
   legacy.
2. El pago registrado es de 690.200,00 (la caja) y la retencion de 500.000,00
   va aparte: **no sale plata de la caja**.
3. El **neto cambia** por la retencion (a diferencia de la compensacion).
4. La posicion y el libro cuadran.

Que la retencion del legacy **no** es la suma de ningun conjunto de tickets
del productor: para sumar 500.000 a 140.000 la tonelada harian falta
3.571.428,57 kg, que no son kilos enteros. La retencion del legacy es una
**quita parcial** de la deuda, no un documento que se liquida: por eso aca es
un importe que reduce el pendiente de un ticket.

Uso::

    python scripts/validate_issue_1006_retencion_base_real.py \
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

import pymysql  # noqa: E402

from app.config.database import bind_database, build_mysql_database  # noqa: E402
from app.config.schema import ensure_runtime_schema  # noqa: E402
from app.models import ALL_MODELS, SYNC_MODELS  # noqa: E402
from app.models.security import User  # noqa: E402
from app.models.suppliers import (  # noqa: E402
    SupplierAccountMovement,
    SupplierDiscount,
    SupplierDocument,
    SupplierLegacyCode,
    SupplierPayment,
    SupplierPaymentAllocation,
)
from app.services.auth_service import AuthService  # noqa: E402
from app.services.permission_service import PermissionService  # noqa: E402
from app.services.supplier_ledger_service import (  # noqa: E402
    AllocationRequest,
    DiscountRequest,
    SupplierLedgerService,
)
from app.services.supplier_position_service import (  # noqa: E402
    SupplierPositionFilters,
    SupplierPositionService,
)

CENT = Decimal("0.01")
PROVEEDOR = "0725"
FECHA_CASO = date(2026, 5, 7)
EFECTIVO = Decimal("690200.00")
RETENCION = Decimal("500000.00")
#: Los cinco tickets que el legacy pagó el 07/05/2026.
TICKS_PAGADOS = (
    "000000045048",
    "000000045052",
    "000000045059",
    "000000045066",
    "000000045072",
)
#: Tickets anteriores del mismo productor: su deuda previa es la que cubrio la
#: retencion (el legacy no guarda a cuales tickets se aplico).
TICKS_DEUDA_PREVIA = (
    "000000044874",
    "000000044868",
    "000000044860",
    "000000044752",
)
#: Como se reparte la retencion de 500.000 entre esos cuatro tickets.
REPARTO_RETENCION = {
    "000000044874": Decimal("169120.00"),
    "000000044868": Decimal("130340.00"),
    "000000044860": Decimal("108080.00"),
    "000000044752": Decimal("92460.00"),
}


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


def _legacy_tickets(args) -> dict[str, Decimal]:
    """Los importes reales de los tickets, tal como los guarda el legacy."""
    conexion = pymysql.connect(
        host=args.host,
        port=args.port,
        user=args.user,
        password=args.password,
        database=args.legacy_db,
        charset="utf8mb4",
    )
    try:
        with conexion.cursor() as cursor:
            tickets = {}
            for comp in TICKS_PAGADOS + TICKS_DEUDA_PREVIA:
                cursor.execute(
                    "SELECT COMP, TOTALK, PRECIO, SALDO FROM movi WHERE COMP = %s",
                    (comp,),
                )
                fila = cursor.fetchone()
                if fila is None:
                    _fail(f"el legacy no tiene el ticket {comp}")
                total_k, precio, saldo = fila[1], fila[2], fila[3]
                importe = (Decimal(str(total_k)) * Decimal(str(precio)) / 1000).quantize(
                    CENT
                )
                tickets[comp] = {
                    "importe": importe,
                    "saldo_legacy": Decimal(str(saldo)),
                }
            return tickets
    finally:
        conexion.close()


CASO_HASH = "caso-0725-07052026"


def _limpiar_caso() -> int:
    """Borra el caso de la corrida anterior, para poder repetirla.

    Los documentos del caso se crean a mano (el legacy ya los liquido y no los
    importa), asi que se pueden borrar y volver a crear con su saldo previo.
    """
    documentos = list(
        SupplierDocument.select().where(SupplierDocument.source_hash == CASO_HASH)
    )
    if not documentos:
        return 0
    ids = [documento.id for documento in documentos]
    movimientos = list(
        SupplierAccountMovement.select().where(
            SupplierAccountMovement.document << ids
        )
    )
    pagos = {movimiento.payment_id for movimiento in movimientos if movimiento.payment_id}
    # Primero los reversos: tienen una FK al movimiento que revierten.
    SupplierAccountMovement.delete().where(
        SupplierAccountMovement.is_reversal == True  # noqa: E712
    ).where(SupplierAccountMovement.document << ids).execute()
    SupplierAccountMovement.delete().where(
        SupplierAccountMovement.document << ids
    ).execute()
    SupplierDiscount.delete().where(SupplierDiscount.ticket << ids).execute()
    SupplierPaymentAllocation.delete().where(
        SupplierPaymentAllocation.document << ids
    ).execute()
    if pagos:
        SupplierPayment.delete().where(SupplierPayment.id << list(pagos)).execute()
    SupplierDocument.delete().where(SupplierDocument.id << ids).execute()
    return len(documentos)


def _crear_documentos(supplier, tickets: dict[str, Decimal]):
    """Crea en FEMAG los documentos del caso, con su saldo previo al pago."""
    documentos = {}
    for comp, datos in tickets.items():
        existente = SupplierDocument.get_or_none(
            SupplierDocument.source_key == f"femagfab:femagfab:movi:{comp}"
        )
        if existente is not None:
            documentos[comp] = existente
            continue
        documento = SupplierDocument.create(
            supplier=supplier,
            kind=SupplierDocument.KIND_TICKET,
            source_key=f"femagfab:femagfab:movi:{comp}",
            source_instance="femagfab",
            source_code=comp,
            issued_at=date(2026, 5, 6) if comp in TICKS_PAGADOS else date(2026, 4, 24),
            amount=datos["importe"],
            balance=datos["importe"],
            source_hash=CASO_HASH,
        )
        documentos[comp] = documento
    return documentos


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
    usuario = User.get_or_none(User.username == "validador_retencion")
    if usuario is None:
        usuario = AuthService().create_user(
            "validador_retencion", "clave-de-prueba", "Administrador"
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

    # --- El caso real del legacy ---------------------------------------
    tickets = _legacy_tickets(args)
    suma_pagados = sum(
        (tickets[comp]["importe"] for comp in TICKS_PAGADOS), Decimal("0.00")
    )
    print(f"\nCaso real: productor {PROVEEDOR}, {FECHA_CASO:%d/%m/%Y}")
    print(f"  efectivo {EFECTIVO:,.2f} | retencion {RETENCION:,.2f}")
    for comp in TICKS_PAGADOS:
        print(
            f"  ticket {comp}: {tickets[comp]['importe']:,.2f} "
            f"(saldo del legacy: {tickets[comp]['saldo_legacy']:,.2f})"
        )
    print(f"  la suma de los cinco tickets es {suma_pagados:,.2f}")
    if suma_pagados != EFECTIVO:
        _fail(
            f"los cinco tickets suman {suma_pagados:,.2f} y el efectivo del "
            f"legacy es {EFECTIVO:,.2f}"
        )
    if sum(REPARTO_RETENCION.values()) != RETENCION:
        _fail("el reparto de la retencion no suma 500.000")

    ficha = SupplierLegacyCode.get_or_none(SupplierLegacyCode.code == PROVEEDOR)
    if ficha is None:
        _fail(f"el productor {PROVEEDOR} no esta en el maestro importado")
    supplier = ficha.supplier

    borrados = _limpiar_caso()
    if borrados:
        print(f"  (se limpiaron {borrados} documentos del caso anterior)")

    documentos = _crear_documentos(supplier, tickets)
    libro = SupplierLedgerService(usuario.username)
    libro.open_ledger_from_imports(cutoff=FECHA_CASO)
    antes = _posicion(supplier.id)
    saldo_antes = _saldo_libro(supplier.id)
    print(
        f"  antes   -> a pagar {antes.payable} | a cobrar {antes.receivable} | "
        f"neto {antes.net} | libro {saldo_antes}"
    )

    pago = libro.register_payment(
        supplier=supplier,
        amount=EFECTIVO,
        method="efectivo",
        allocations=[
            AllocationRequest(
                document=documentos[comp], amount=tickets[comp]["importe"]
            )
            for comp in TICKS_PAGADOS
        ],
        payment_date=FECHA_CASO,
        reference=f"Movimiento de caja {39638} del legacy",
        observations=(
            "Reproduccion del caso del legacy: efectivo de 690.200 y "
            "retencion de 500.000."
        ),
        discounts=[
            DiscountRequest(
                document=documentos[comp], amount=importe, reason="Descuento aplicado"
            )
            for comp, importe in REPARTO_RETENCION.items()
        ],
    )
    print(f"  pago registrado: {pago.number} por {pago.amount:,.2f}")

    # --- 1. Los cinco tickets quedan igual que en el legacy -------------
    for comp in TICKS_PAGADOS:
        pendiente = libro.document_pending(documentos[comp])
        if pendiente != tickets[comp]["saldo_legacy"]:
            _fail(
                f"el pendiente del ticket {comp} quedo en {pendiente:,.2f} y el "
                f"SALDO del legacy es {tickets[comp]['saldo_legacy']:,.2f}"
            )
    # La deuda previa que cubrio la retencion quedo con lo que sobra.
    for comp, importe in REPARTO_RETENCION.items():
        pendiente = libro.document_pending(documentos[comp])
        esperado = tickets[comp]["importe"] - importe
        if pendiente != esperado:
            _fail(
                f"el pendiente del ticket {comp} quedo en {pendiente:,.2f} y "
                f"deberia ser {esperado:,.2f}"
            )

    # --- 2. La retencion no sale de la caja ----------------------------
    if pago.amount != EFECTIVO:
        _fail(f"el pago quedo en {pago.amount:,.2f} y deberia ser {EFECTIVO:,.2f}")
    retenciones = list(
        SupplierAccountMovement.select().where(
            SupplierAccountMovement.movement_type
            == SupplierAccountMovement.TYPE_DISCOUNT
        )
    )
    total_retenido = sum(
        (Decimal(str(movimiento.amount)) for movimiento in retenciones),
        Decimal("0.00"),
    )
    if abs(total_retenido) != RETENCION:
        _fail(
            f"las retenciones suman {abs(total_retenido):,.2f} y deberian "
            f"sumar {RETENCION:,.2f}"
        )

    # --- 3. El neto cambia por la retencion ----------------------------
    despues = _posicion(supplier.id)
    saldo_despues = _saldo_libro(supplier.id)
    print(
        f"  despues -> a pagar {despues.payable} | a cobrar {despues.receivable} | "
        f"neto {despues.net} | libro {saldo_despues}"
    )
    if despues.net - antes.net != -(EFECTIVO + RETENCION):
        _fail(
            f"el neto cambio {despues.net - antes.net} y deberia cambiar "
            f"-{(EFECTIVO + RETENCION)}"
        )
    if saldo_despues - saldo_antes != -(EFECTIVO + RETENCION):
        _fail(
            f"el saldo del libro cambio {saldo_despues - saldo_antes} y deberia "
            f"cambiar -{(EFECTIVO + RETENCION)}"
        )
    if saldo_despues != despues.net:
        _fail(
            f"la posicion y el libro no cuadran: posicion {despues.net} | "
            f"libro {saldo_despues}"
        )
    # El pendiente total del productor baja exactamente lo que se pago mas lo
    # que se retuvo: no queda deuda fantasma.
    if despues.payable != antes.payable - (EFECTIVO + RETENCION):
        _fail(
            f"«A pagar» quedo en {despues.payable:,.2f} y deberia quedar en "
            f"{antes.payable - (EFECTIVO + RETENCION):,.2f}"
        )

    print("\nOK: el caso real del legacy queda igual en FEMAG Desktop.")
    print("  los cinco tickets quedan con saldo 0, como en el legacy")
    print("  el pago es de 690.200 y la retencion de 500.000 va aparte")
    print("  el neto cambia (a diferencia de la compensacion)")
    print("  la posicion y el libro cuadran")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
