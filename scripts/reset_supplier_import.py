"""Limpia la importacion de la cuenta corriente de productores (#1123).

Borra los documentos importados de femagfab, sus exclusiones y los movimientos
del libro de la importacion, conservando el maestro de productores. Equivale
al boton «Limpiar importación» de la pantalla: el boton es la via normal y
este script sirve para operar por consola o en un puesto sin interfaz.

Uso:

- ``python scripts/reset_supplier_import.py``: vista previa, no escribe.
- ``python scripts/reset_supplier_import.py --apply --usuario <admin>``:
  borra y deja la auditoria a nombre del administrador indicado.

Si hay pagos, compensaciones, retenciones, pagares nativos o movimientos que
no sean de la importacion, no borra nada y lo informa. Codigos de salida:
``0`` todo bien, ``1`` bloqueado o error, ``2`` falta ``--usuario``.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.models.security import User
from app.services.supplier_import_reset_service import (
    SupplierImportResetBlocked,
    SupplierImportResetReport,
    SupplierImportResetService,
)


def _money(value) -> str:
    """Importe con el formato de la pantalla: 1.696.085,45."""
    text = f"{value:,.2f}"
    return text.replace(",", "_").replace(".", ",").replace("_", ".")


def _resumen(
    report: SupplierImportResetReport,
    *,
    applied: bool,
    username: str | None = None,
) -> str:
    lineas = []
    modo = "APLICADO" if applied else "VISTA PREVIA"
    lineas.append(f"Limpieza de la importacion de productores (#1123) - {modo}")
    if not applied:
        lineas.append("No se escribe nada: esto es solo lo que se borraria.")
    if applied and username:
        lineas.append(f"Responsable en la auditoria: {username}")
    lineas.append("")
    lineas.append(f"Documentos importados: {report.documents} "
                  f"({report.tickets} tickets y {report.notes} pagarés)")
    lineas.append(f"  A pagar: $ {_money(report.payable)}")
    lineas.append(f"  A cobrar: $ {_money(report.receivable)}")
    lineas.append(f"  Neto a pagar: $ {_money(report.net)}")
    lineas.append(
        f"Exclusiones: {report.exclusions} por $ {_money(report.exclusions_amount)}"
    )
    lineas.append(f"Movimientos del libro de la importacion: {report.movements}")
    if report.blockers:
        lineas.append("")
        lineas.append("BLOQUEADO: primero hay que resolver:")
        for blocker in report.blockers:
            lineas.append(f"- {blocker}")
    elif not report.has_data:
        lineas.append("")
        lineas.append("No hay documentos importados de femagfab para limpiar.")
    elif not applied:
        lineas.append("")
        lineas.append(
            "Para aplicar esta limpieza, ejecute con --apply --usuario <administrador>."
        )
    else:
        lineas.append("")
        lineas.append("Listo: la cuenta corriente quedó en cero.")
    return "\n".join(lineas)


def main(argv: list[str] | None = None, database=None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Borra los documentos importados de femagfab, sus exclusiones y los "
            "movimientos del libro, conservando el maestro de productores."
        )
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Borra los datos. Sin esta opcion solo muestra la vista previa.",
    )
    parser.add_argument(
        "--usuario",
        help="Usuario administrador responsable (obligatorio con --apply).",
    )
    args = parser.parse_args(argv)
    if args.apply and not args.usuario:
        print(
            "Falta --usuario: indique el administrador responsable de la limpieza.",
            file=sys.stderr,
        )
        return 2

    propia_base = database is None
    if database is None:
        from app.config.database import initialize_runtime_database

        database = initialize_runtime_database()
    database.connect(reuse_if_open=True)
    try:
        service = SupplierImportResetService()
        if not args.apply:
            report = service.preview()
            print(_resumen(report, applied=False))
            return 1 if report.blockers else 0
        user = User.get_or_none(User.username == args.usuario)
        if user is None:
            print(f"No existe el usuario {args.usuario}.", file=sys.stderr)
            return 1
        report = service.reset(user=user)
        print(_resumen(report, applied=True, username=user.username))
        return 0
    except SupplierImportResetBlocked as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001 - el error se le avisa al operador
        print(f"No se pudo limpiar la importación: {exc}", file=sys.stderr)
        return 1
    finally:
        if propia_base and not database.is_closed():
            database.close()


if __name__ == "__main__":
    raise SystemExit(main())
