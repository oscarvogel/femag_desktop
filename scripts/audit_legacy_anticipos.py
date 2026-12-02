"""Auditoria de los adelantos (pagares) del legacy `femagfab` sobre un dump.

Responde, con numeros, las preguntas que el legacy no contesta solo:

1. Cuanto anticipo esta pendiente y cuanto se ya consumio sin rastro.
2. Que es el `Descuento aplicado` de la caja: una retencion sobre el pago de
   un ticket, o la compensacion de un pagare contra un ticket.
3. Que producers tienen hoy anticipo pendiente y ticket pendiente (a quien le
   aplica una compensacion).
4. Como viene la numeracion de los pagares.

Uso:

    python scripts/audit_legacy_anticipos.py [ruta/al/dump.sql]

El dump es el de `femagfab` (`Downloads/femagfab.sql`). Solo lee el archivo:
no escribe ni se conecta a ninguna base.

Salida: un informe por pantalla, con los numeros que van al documento de
auditoria. Es el script que produce `docs/analisis/2026-12-02-auditoria-
anticipos-legacy-vfp.md`.
"""

from __future__ import annotations

import sys
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

CENTS = Decimal("0.01")
ZERO = Decimal("0")


# ----------------------------------------------------------------------
# Lectura del dump
# ----------------------------------------------------------------------
def _clean(raw: str) -> str | None:
    """Un valor del dump: texto entre comillas, NULL, o numero."""
    value = raw.strip()
    if value.upper() == "NULL":
        return None
    if len(value) >= 2 and value[0] == "'" and value[-1] == "'":
        return value[1:-1].replace("\\'", "'").replace("\\\\", "\\")
    return value


def _parse_values_block(text: str, i: int) -> list[list[str | None]]:
    """Lee las filas de un bloque ``INSERT ... VALUES`` desde la posicion i."""
    n = len(text)
    rows: list[list[str | None]] = []
    while i < n:
        ch = text[i]
        if ch == "(":
            depth = 1
            i += 1
            fields: list[str | None] = []
            buf: list[str] = []
            in_str = False
            while i < n and depth > 0:
                c = text[i]
                if in_str:
                    if c == "\\":
                        buf.append(text[i : i + 2])
                        i += 2
                        continue
                    if c == "'":
                        in_str = False
                        i += 1
                        continue
                    buf.append(c)
                    i += 1
                    continue
                if c == "'":
                    in_str = True
                    i += 1
                    continue
                if c == "(":
                    depth += 1
                    buf.append(c)
                    i += 1
                    continue
                if c == ")":
                    depth -= 1
                    if depth == 0:
                        i += 1
                        break
                    buf.append(c)
                    i += 1
                    continue
                if c == "," and depth == 1:
                    fields.append(_clean("".join(buf)))
                    buf = []
                    i += 1
                    continue
                buf.append(c)
                i += 1
            fields.append(_clean("".join(buf)))
            rows.append(fields)
            continue
        if ch == ";":
            break
        i += 1
    return rows


def parse_table(text: str, table: str) -> list[list[str | None]]:
    """Parsea TODOS los bloques INSERT de una tabla.

    Un dump de MySQL parte cada tabla en varios INSERT: hay que recorrerlos
    todos. Con solo el primero, `movcaja` se leia con 9.009 de 39.829 filas y
    el analisis daba una conclusion falsa (que el descuento estaba en desuso).
    """
    rows: list[list[str | None]] = []
    marker = f"INSERT INTO `{table}`"
    pos = 0
    while True:
        start = text.find(marker, pos)
        if start < 0:
            break
        vpos = text.find("VALUES", start)
        if vpos < 0:
            break
        pos = vpos
        rows.extend(_parse_values_block(text, vpos + len("VALUES")))
    return rows


def dec(value: str | None) -> Decimal:
    if value is None:
        return ZERO
    try:
        return Decimal(str(value))
    except Exception:  # noqa: BLE001 - el dump puede traer basura
        return ZERO


# ----------------------------------------------------------------------
# El legacy
# ----------------------------------------------------------------------
# femagfab.documentos: CODIGO, PROVEEDOR, FECHA, IMPORTE, CONCEPTO, SALDO
# femagfab.movcaja: idmovcaja, tipomov, caja, importe, proveedor, fecha, detalle, carga
# femagfab.movi: COMP, PROVEEDOR, FECHA, PRODUCTO, BRUTO, TARA, TOTALK, RINDE1,
#   RINDE2, RINDE3, PROMEDIO, FECULA, SALDO, TIPO, CLASE, DESCT, DESCC, NETO,
#   VARIEDAD, PRECIO, FECHAPAGO
# femagfab.proveedo: CODIGO, NOMBRE, DOMICILIO, LOCALIDAD, CODPOS, TELEFONO, TIPO, CUIT

TICKET_COLS = {
    "comp": 0,
    "proveedor": 1,
    "fecha": 2,
    "total_kilos": 6,
    "saldo": 12,
    "neto": 17,
    "precio": 19,
    "fecha_pago": 20,
}


def ticket_amount(row: list[str | None]) -> Decimal:
    """Importe del ticket con la formula del legacy: kilos x precio / 1000.

    Los kilos son ``TOTALK`` (netos a pagar), igual que usa el importador de
    FEMAG Desktop (``app/importers/femagfab.py``).
    """
    kilos = dec(row[TICKET_COLS["total_kilos"]])
    precio = dec(row[TICKET_COLS["precio"]])
    return (kilos * precio / Decimal("1000")).quantize(CENTS)


def main() -> None:
    dump = Path(sys.argv[1] if len(sys.argv) > 1 else "docs/femag_fab.sql")
    if not dump.exists():
        raise SystemExit(f"No existe el dump: {dump}")
    text = dump.read_text(encoding="utf-8", errors="replace")

    documentos = parse_table(text, "documentos")
    movcaja = parse_table(text, "movcaja")
    movi = parse_table(text, "movi")
    proveedo = parse_table(text, "proveedo")

    nombres = {row[0].strip(): (row[1] or "") for row in proveedo if row and row[0]}

    print(f"dump: {dump}")
    print(
        f"documentos={len(documentos)}  movcaja={len(movcaja)}  "
        f"movi={len(movi)}  proveedo={len(proveedo)}"
    )
    print()

    # --------------------------------------------------------------
    # 1. Anticipos
    # --------------------------------------------------------------
    pendientes: dict[str, Decimal] = defaultdict(Decimal)
    consumidos: dict[str, Decimal] = defaultdict(Decimal)
    pagar_por_proveedor: dict[str, list] = defaultdict(list)
    por_anio: dict[str, int] = defaultdict(int)
    total_pendiente = ZERO
    total_consumido = ZERO
    for codigo, proveedor, fecha, importe, concepto, saldo in documentos:
        proveedor = (proveedor or "").strip()
        imp = dec(importe)
        sal = dec(saldo)
        if sal > 0:
            pendientes[proveedor] += sal
            total_pendiente += sal
            por_anio[(fecha or "")[:4]] += 1
        consumido = imp - sal
        if consumido != 0:
            consumidos[proveedor] += consumido
            total_consumido += consumido
        pagar_por_proveedor[proveedor].append((codigo, fecha, imp, sal, concepto))

    print("== Anticipos (pagares) ==")
    print(f"pagares con saldo pendiente : {sum(por_anio.values())}")
    print(f"saldo pendiente              : {total_pendiente:,.2f}")
    print(f"productores con anticipo     : {len(pendientes)}")
    print(f"pagares con saldo consumido   : {sum(1 for v in pagar_por_proveedor.values() for _ in v if _[3] != _[2])}")
    print(f"importe consumido sin rastro : {total_consumido:,.2f}")
    print("emitidos por anio:")
    for anio in sorted(por_anio):
        print(f"   {anio}: {por_anio[anio]}")
    ultimos = sorted(documentos, key=lambda r: (r[2] or "", r[0] or ""))[-5:]
    print("ultimos pagarés:")
    for codigo, proveedor, fecha, importe, concepto, saldo in ultimos:
        print(
            f"   {codigo} {fecha} prov={proveedor} "
            f"({nombres.get((proveedor or '').strip(), '?')[:26]:26}) "
            f"importe={dec(importe):>14,.2f} saldo={dec(saldo):>14,.2f} "
            f"concepto={(concepto or '').strip()!r}"
        )
    print()

    # --------------------------------------------------------------
    # 2. La retencion de la caja
    # --------------------------------------------------------------
    retenciones = [
        r
        for r in movcaja
        if (r[6] or "").strip().lower().startswith("descuento") and r[1] == "I"
    ]
    print("== La retencion del legacy ('Descuento aplicado' en la caja) ==")
    print(f"movimientos: {len(retenciones)}   importe: {sum(dec(r[3]) for r in retenciones):,.2f}")
    if retenciones:
        fechas = sorted((r[5] or "")[:10] for r in retenciones)
        print(f"periodo: {fechas[0]} .. {fechas[-1]}")
    proveedores_con_retencion = {(r[4] or "").strip() for r in retenciones}
    sin_pagare = sum(
        1 for p in proveedores_con_retencion if p and not pagar_por_proveedor.get(p)
    )
    print(
        f"productores con retencion: {len(proveedores_con_retencion)} | "
        f"de ellos, SIN ningun pagare: {sin_pagare}"
    )
    print()

    # --------------------------------------------------------------
    # 3. Que reduce la deuda de un ticket
    # --------------------------------------------------------------
    tickets: dict[str, dict] = {}
    por_ultimos4: dict[str, list[str]] = defaultdict(list)
    tickets_por_proveedor: dict[str, Decimal] = defaultdict(Decimal)
    for row in movi:
        comp = (row[TICKET_COLS["comp"]] or "").strip()
        proveedor = (row[TICKET_COLS["proveedor"]] or "").strip()
        saldo = dec(row[TICKET_COLS["saldo"]])
        tickets[comp] = {
            "proveedor": proveedor,
            "fecha": (row[TICKET_COLS["fecha"]] or "")[:10],
            "saldo": saldo,
            "original": ticket_amount(row),
            "fecha_pago": row[TICKET_COLS["fecha_pago"]],
        }
        por_ultimos4[comp[-4:]].append(comp)
        if saldo > 0:
            tickets_por_proveedor[proveedor] += saldo

    grupos: dict[tuple[str, str], list] = defaultdict(list)
    for r in movcaja:
        proveedor = (r[4] or "").strip()
        if proveedor and r[5]:
            grupos[(r[5][:10], proveedor)].append(r)

    con_retencion = 0
    retencion_cubre_diferencia = 0
    sin_certeza = 0
    sin_tickets = 0
    for (fecha, proveedor), rows in sorted(grupos.items()):
        egresos = [r for r in rows if r[1] == "E"]
        desc = [
            r for r in rows if (r[6] or "").strip().lower().startswith("descuento")
        ]
        if not egresos or not desc:
            continue
        tokens = [
            t.strip()
            for r in egresos
            for t in str(r[6] or "").replace(",", "/").split("/")
            if t.strip().isdigit()
        ]
        comps: list[str] = []
        faltantes = 0
        for token in tokens:
            encontrados = [
                c
                for c in por_ultimos4.get(token.zfill(4)[-4:], [])
                if tickets[c]["proveedor"] == proveedor
            ]
            if not encontrados:
                faltantes += 1
                continue
            comps.extend(encontrados)
        if faltantes or not comps:
            sin_tickets += 1
            continue
        con_retencion += 1
        deuda_baja = sum(
            (tickets[c]["original"] - tickets[c]["saldo"]) for c in comps
        )
        efectivo = sum(dec(r[3]) for r in egresos)
        retencion = sum(dec(r[3]) for r in desc)
        if abs(deuda_baja - (efectivo + retencion)) <= Decimal("1"):
            retencion_cubre_diferencia += 1
        elif abs(deuda_baja - efectivo) <= Decimal("1"):
            pass  # el efectivo cubrio todo: la retencion no toca ese ticket
        else:
            sin_certeza += 1

    print("== Que reduce la deuda de un ticket ==")
    print(f"grupos con egreso de caja + retencion, con todos sus tickets en el dump: {con_retencion}")
    print(f"   la deuda baja con efectivo + retencion: {retencion_cubre_diferencia}")
    print(f"   no cierra con ninguno de los dos     : {sin_certeza}")
    print(f"   descartados (tickets ausentes del dump): {sin_tickets}")
    print()

    parciales = {
        comp: d
        for comp, d in tickets.items()
        if ZERO < d["saldo"] < d["original"]
    }
    print("== Tickets con pago parcial (0 < SALDO < importe) ==")
    print(f"tickets: {len(parciales)} de {len(tickets)}")
    for comp, d in sorted(parciales.items()):
        print(
            f"   {comp} {d['fecha']} prov={d['proveedor']} "
            f"original={d['original']:>14,.2f} saldo={d['saldo']:>13,.2f} "
            f"diferencia={d['original'] - d['saldo']:>14,.2f}"
        )
    print()

    # --------------------------------------------------------------
    # 4. A quien le aplica una compensacion hoy
    # --------------------------------------------------------------
    print("== Productores con anticipo pendiente y ticket pendiente ==")
    comunes = sorted(set(pendientes) & set(tickets_por_proveedor))
    print(
        f"con pagaré pendiente: {len(pendientes)} | "
        f"con ticket pendiente: {len(tickets_por_proveedor)} | "
        f"con ambos: {len(comunes)}"
    )
    total_compensable = ZERO
    for proveedor in comunes:
        compensable = min(pendientes[proveedor], tickets_por_proveedor[proveedor])
        total_compensable += compensable
        print(
            f"   {proveedor} ({nombres.get(proveedor, '?')[:26]:26}) "
            f"pagare={pendientes[proveedor]:>13,.2f} "
            f"ticket={tickets_por_proveedor[proveedor]:>15,.2f} "
            f"compensable={compensable:>13,.2f}"
        )
    print(f"   compensable total: {total_compensable:,.2f}")


if __name__ == "__main__":
    main()
