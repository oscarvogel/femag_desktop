"""Completa la cuenta de tesoreria de los pagos historicos con ``cash_box`` (#1042).

El legacy asentaba la plata en ``movcaja`` como un texto libre (``caja_1``,
``caja_2``, ``otros``). La pantalla ya muestra el nombre de la cuenta, pero los
pagos que ya estaban registrados solo tienen la caja. Este backfill completa la
FK ``cash_account`` para que el filtro por cuenta de la pestaña Pagos los
encuentre.

Que hace y que **no** hace:

- mapea ``caja_1`` → «Caja 1», ``caja_2`` → «Caja 2» y ``otros`` →
  «Otros/Cheques», por nombre exacto;
- **no crea movimientos**: el historico ya esta incluido en el saldo de
  apertura de la cuenta. Solo completa la FK;
- si la cuenta no existe, no falla: informa y deja el pago sin cuenta;
- es idempotente: un pago ya mapeado no vuelve a entrar.

Modo ``--dry-run`` por defecto; con ``--apply`` escribe. Codigos de salida:
``0`` todo bien, ``1`` error.
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.models.suppliers import SupplierPayment
from app.services.supplier_cancellation_service import (
    LEGACY_ACCOUNT_NAME_BY_CASH_BOX,
)

#: Nombre que se le informa al operador cuando la caja no es una de las tres
#: del legacy. No deberia pasar, pero si pasa no se inventa una cuenta.
UNKNOWN_CASH_BOX = "caja desconocida"


@dataclass
class BackfillReport:
    """Resultado de la corrida, para la consola y para los tests."""

    applied: bool = False
    candidates: int = 0
    mapped: int = 0
    missing_accounts: dict[str, int] = field(default_factory=dict)

    @property
    def without_account(self) -> int:
        return self.candidates - self.mapped


def _payments_without_account() -> list[SupplierPayment]:
    return list(
        SupplierPayment.select()
        .where(
            SupplierPayment.cash_account.is_null(),
            SupplierPayment.cash_box.is_null(False),
        )
        .order_by(SupplierPayment.id)
    )


def run(*, apply: bool = False, database=None) -> BackfillReport:
    """Mapea los pagos historicos a su cuenta. Sin ``apply`` no escribe."""
    from app.models.treasury import CashAccount

    db = database or SupplierPayment._meta.database
    accounts = {account.name: account for account in CashAccount.select()}
    payments = _payments_without_account()
    report = BackfillReport(applied=apply, candidates=len(payments))

    def _process() -> None:
        for payment in payments:
            name = LEGACY_ACCOUNT_NAME_BY_CASH_BOX.get(payment.cash_box)
            if name is None:
                clave = f"{UNKNOWN_CASH_BOX} {payment.cash_box!r}"
                report.missing_accounts[clave] = (
                    report.missing_accounts.get(clave, 0) + 1
                )
                continue
            account = accounts.get(name)
            if account is None:
                report.missing_accounts[name] = (
                    report.missing_accounts.get(name, 0) + 1
                )
                continue
            if apply:
                SupplierPayment.update(cash_account=account).where(
                    SupplierPayment.id == payment.id
                ).execute()
            report.mapped += 1

    if apply:
        with db.atomic():
            _process()
    else:
        _process()
    return report


def _resumen(report: BackfillReport) -> str:
    lineas = []
    modo = "APLICADO" if report.applied else "VISTA PREVIA"
    lineas.append(f"Backfill cash_box -> cuenta de tesoreria (#1042) - {modo}")
    if not report.applied:
        lineas.append("No se escribe nada: esto es solo lo que se mapearia.")
    lineas.append("")
    lineas.append(f"Pagos historicos con caja y sin cuenta: {report.candidates}")
    if report.applied:
        lineas.append(f"Pagos mapeados a una cuenta: {report.mapped}")
    else:
        lineas.append(f"Pagos que se mapearian a una cuenta: {report.mapped}")
    lineas.append(f"Pagos que quedan sin cuenta: {report.without_account}")
    if report.missing_accounts:
        lineas.append("")
        lineas.append("Cuentas que faltan en Tesoreria:")
        for name, cantidad in sorted(report.missing_accounts.items()):
            lineas.append(f"   {name}: {cantidad} pago(s)")
    if report.applied and report.mapped == 0:
        lineas.append("")
        lineas.append("Sin cambios: no habia pagos para mapear.")
    if not report.applied and report.mapped:
        lineas.append("")
        lineas.append("Para aplicar exactamente este mapeo, ejecute con --apply.")
    return "\n".join(lineas)


def main(argv: list[str] | None = None, database=None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Completa cash_account en los pagos historicos a partir de cash_box."
        )
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Escribe los cambios. Sin esta opcion solo muestra la vista previa.",
    )
    args = parser.parse_args(argv)

    propia_base = database is None
    if database is None:
        from app.config.database import initialize_runtime_database

        database = initialize_runtime_database()
    database.connect(reuse_if_open=True)
    try:
        report = run(apply=args.apply, database=database)
    except Exception as exc:  # noqa: BLE001 - el error se le avisa al operador
        print(f"No se pudo hacer el backfill: {exc}", file=sys.stderr)
        return 1
    finally:
        if propia_base and not database.is_closed():
            database.close()

    print(_resumen(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
