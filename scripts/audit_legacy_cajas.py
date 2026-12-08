"""Auditoría de las cajas del legacy `femagfab` (`movcaja`) sobre un dump.

Responde, con números y de forma reproducible, qué son las cajas del legacy y
cuánto dinero tiene cada una al momento del corte, para poder cargar los
**saldos de apertura** del módulo de tesorería (#1042) sin importar los ~40.000
movimientos históricos.

Salida:

1. Totales por caja: filas, ingresos (`I`), egresos (`E`), neto y rango de
   fechas.
2. Clasificación del `detalle`: números de ticket, `Descuento aplicado`,
   `INGRESO`, `PASE`/transferencias, `ANTICIPO`/`DOCUMENTO` y otros.
3. Transferencias entre cajas: par `E` (origen) + `I` (destino) con el mismo
   importe y fecha dentro de una ventana.
4. Saldo de apertura propuesto al corte: neto acumulado por caja.

Uso:

    python scripts/audit_legacy_cajas.py [ruta/al/dump.sql]
        [--corte YYYY-MM-DD] [--ventana-segundos 5]

El dump es el de `femagfab` (`docs/femag_fab.sql` o
`Downloads/femag_fab.sql`). El script solo lee el archivo: no se conecta a
ninguna base ni escribe nada. Es el que produce
`docs/analisis/2026-12-08-tesoreria-cajas-legacy.md`.
"""

from __future__ import annotations

import argparse
import bisect
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path

ZERO = Decimal("0")
FECHA_FORMAT = "%Y-%m-%d %H:%M:%S"
TICKET_RE = re.compile(r"^\d+/?$")
MULTI_TICKET_RE = re.compile(r"^\d+(?:/\d+)+/?$")

# Columnas de femagfab.movcaja:
# idmovcaja, tipomov, caja, importe, proveedor, fecha, detalle, carga
COLUMNAS = (
    "idmovcaja",
    "tipomov",
    "caja",
    "importe",
    "proveedor",
    "fecha",
    "detalle",
    "carga",
)


@dataclass(frozen=True)
class Movimiento:
    id: str
    tipo: str
    caja: int
    importe: Decimal
    proveedor: str
    fecha: datetime | None
    detalle: str
    carga: str


# ----------------------------------------------------------------------
# Lectura del dump
# ----------------------------------------------------------------------
def _clean(raw: str) -> str | None:
    """Un valor del dump: texto entre comillas, NULL, o número."""
    value = raw.strip()
    if value.upper() == "NULL":
        return None
    if len(value) >= 2 and value[0] == "'" and value[-1] == "'":
        return value[1:-1].replace("\\'", "'").replace("\\\\", "\\")
    return value


def _parse_values_block(text: str, i: int) -> list[list[str | None]]:
    """Lee las filas de un bloque ``INSERT ... VALUES`` desde la posición i."""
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


def _parse_columnas(text: str, start: int) -> list[str]:
    """Columnas declaradas en el ``INSERT INTO` tabla` (...) VALUES``."""
    open_pos = text.find("(", start)
    if open_pos < 0:
        return []
    close_pos = text.find(")", open_pos)
    if close_pos < 0:
        return []
    return [c.strip().strip("`") for c in text[open_pos + 1 : close_pos].split(",")]


def leer_movcaja(dump: Path) -> list[Movimiento]:
    """Parsea TODOS los bloques ``INSERT INTO `movcaja``` del dump.

    Un dump de MySQL parte cada tabla en varios INSERT: hay que recorrerlos
    todos. Con solo el primero el análisis queda incompleto y las conclusiones
    son falsas.
    """
    if not dump.exists():
        raise SystemExit(f"No existe el dump: {dump}")

    text = dump.read_text(encoding="utf-8", errors="replace")
    marker = "INSERT INTO `movcaja`"
    columnas: list[str] | None = None
    filas: list[list[str | None]] = []
    bloques = 0
    pos = 0
    while True:
        start = text.find(marker, pos)
        if start < 0:
            break
        cols = _parse_columnas(text, start)
        if columnas is None:
            columnas = cols
        elif cols != columnas:
            raise SystemExit(
                "El dump cambió las columnas de `movcaja` entre bloques: "
                f"{columnas} != {cols}. Revisar el formato antes de confiar en "
                "este análisis."
            )
        vpos = text.find("VALUES", start)
        if vpos < 0:
            raise SystemExit(
                f"El bloque INSERT de `movcaja` en la posición {start} no tiene VALUES."
            )
        filas.extend(_parse_values_block(text, vpos + len("VALUES")))
        bloques += 1
        pos = vpos + len("VALUES")

    if not bloques or not filas:
        raise SystemExit(
            f"El dump {dump} no tiene datos de `femagfab.movcaja`. "
            "¿Es un dump de la base femagfab? Revisar el archivo antes de seguir."
        )

    index = {nombre: i for i, nombre in enumerate(columnas or [])}
    faltantes = [nombre for nombre in COLUMNAS if nombre not in index]
    if faltantes:
        raise SystemExit(
            f"`movcaja` no tiene las columnas esperadas {COLUMNAS}; "
            f"faltan {faltantes}. El formato del dump cambió."
        )

    movimientos: list[Movimiento] = []
    for numero, fila in enumerate(filas, start=1):
        if len(fila) != len(columnas or []):
            raise SystemExit(
                f"La fila {numero} de `movcaja` tiene {len(fila)} valores y se "
                f"esperaban {len(columnas)}. El parser o el dump están corruptos."
            )
        movimientos.append(_movimiento(fila, index))
    return movimientos


def _movimiento(fila: list[str | None], index: dict[str, int]) -> Movimiento:
    idmov = (fila[index["idmovcaja"]] or "").strip()
    try:
        caja = int((fila[index["caja"]] or "").strip())
    except ValueError as exc:
        raise SystemExit(f"movcaja id={idmov}: caja inválida {fila[index['caja']]!r}") from exc
    try:
        importe = Decimal((fila[index["importe"]] or "0").strip())
    except InvalidOperation as exc:
        raise SystemExit(
            f"movcaja id={idmov}: importe inválido {fila[index['importe']]!r}"
        ) from exc
    raw_fecha = (fila[index["fecha"]] or "").strip()
    if raw_fecha.startswith("0000-00-00"):
        fecha = None
    else:
        try:
            fecha = datetime.strptime(raw_fecha, FECHA_FORMAT)
        except ValueError as exc:
            raise SystemExit(
                f"movcaja id={idmov}: fecha inválida {raw_fecha!r}; "
                f"se esperaba {FECHA_FORMAT}."
            ) from exc
    return Movimiento(
        id=idmov,
        tipo=(fila[index["tipomov"]] or "").strip().upper(),
        caja=caja,
        importe=importe,
        proveedor=(fila[index["proveedor"]] or "").strip(),
        fecha=fecha,
        detalle=(fila[index["detalle"]] or "").strip(),
        carga=(fila[index["carga"]] or "").strip().upper(),
    )


# ----------------------------------------------------------------------
# Clasificación del detalle
# ----------------------------------------------------------------------
CATEGORIAS = (
    "ticket",
    "descuento",
    "INGRESO",
    "PASE / transferencia",
    "ANTICIPO / DOCUMENTO",
    "otros",
)
ABREVIATURAS = {
    "ticket": "ticket",
    "descuento": "descuento",
    "INGRESO": "INGRESO",
    "PASE / transferencia": "PASE",
    "ANTICIPO / DOCUMENTO": "ANTICIPO",
    "otros": "otros",
}


def clasificar(detalle: str) -> str:
    """Clasifica el texto libre de `detalle` con los patrones del legacy."""
    texto = detalle.strip()
    upper = texto.upper()
    if TICKET_RE.match(texto):
        return "ticket"
    if upper.startswith("DESCUENTO"):
        return "descuento"
    if upper.startswith("INGRESO"):
        return "INGRESO"
    if "PASE" in upper:
        return "PASE / transferencia"
    if "ANTICIPO" in upper or "DOCUMENTO" in upper:
        return "ANTICIPO / DOCUMENTO"
    return "otros"


# ----------------------------------------------------------------------
# Informe
# ----------------------------------------------------------------------
def _money(valor: Decimal) -> str:
    return f"{valor:,.2f}"


def _fecha_texto(fecha: datetime | None) -> str:
    return fecha.strftime("%Y-%m-%d %H:%M:%S") if fecha else "sin fecha"


def _totales_por_caja(movimientos: list[Movimiento]) -> dict[int, dict]:
    totales: dict[int, dict] = {}
    for mov in movimientos:
        datos = totales.setdefault(
            mov.caja,
            {
                "filas": 0,
                "ingresos": ZERO,
                "egresos": ZERO,
                "desde": None,
                "hasta": None,
            },
        )
        datos["filas"] += 1
        if mov.tipo == "I":
            datos["ingresos"] += mov.importe
        elif mov.tipo == "E":
            datos["egresos"] += mov.importe
        if mov.fecha is not None:
            if datos["desde"] is None or mov.fecha < datos["desde"]:
                datos["desde"] = mov.fecha
            if datos["hasta"] is None or mov.fecha > datos["hasta"]:
                datos["hasta"] = mov.fecha
    return totales


def _detectar_transferencias(
    movimientos: list[Movimiento], ventana: int
) -> list[tuple[Movimiento, Movimiento]]:
    """Pares E (origen) + I (destino) del mismo importe y fecha cercana.

    Se empareja uno a uno, eligiendo primero el par más cercano en el tiempo.
    Es una heurística: el legacy no guarda un identificador de transferencia,
    así que el detalle es la única pista adicional.
    """
    tolerancia = timedelta(seconds=ventana)
    egresos_por_importe: dict[Decimal, list[Movimiento]] = defaultdict(list)
    for mov in movimientos:
        if mov.tipo == "E" and mov.fecha is not None:
            egresos_por_importe[mov.importe].append(mov)
    for lista in egresos_por_importe.values():
        lista.sort(key=lambda m: m.fecha)

    usados: set[str] = set()
    pares: list[tuple[Movimiento, Movimiento]] = []
    ingresos = sorted(
        (m for m in movimientos if m.tipo == "I" and m.fecha is not None),
        key=lambda m: m.fecha,
    )
    for ingreso in ingresos:
        candidatos = egresos_por_importe.get(ingreso.importe)
        if not candidatos:
            continue
        fechas = [m.fecha for m in candidatos]
        desde = bisect.bisect_left(fechas, ingreso.fecha - tolerancia)
        hasta = bisect.bisect_right(fechas, ingreso.fecha + tolerancia)
        cercano = None
        clave = None
        for egreso in candidatos[desde:hasta]:
            if egreso.id in usados or egreso.caja == ingreso.caja:
                continue
            delta = abs((egreso.fecha - ingreso.fecha).total_seconds())
            con_pase = "PASE" in (egreso.detalle + " " + ingreso.detalle).upper()
            candidato_clave = (delta, 0 if con_pase else 1)
            if clave is None or candidato_clave < clave:
                clave = candidato_clave
                cercano = egreso
        if cercano is None:
            continue
        usados.add(cercano.id)
        usados.add(ingreso.id)
        pares.append((cercano, ingreso))
    return pares


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Audita femagfab.movcaja: cajas, transferencias y saldos de apertura."
    )
    parser.add_argument(
        "dump",
        nargs="?",
        default="docs/femag_fab.sql",
        help="ruta al dump de femagfab (default: docs/femag_fab.sql)",
    )
    parser.add_argument(
        "--corte",
        type=_fecha_arg,
        default=None,
        help="fecha de corte YYYY-MM-DD (default: la fecha máxima del dump)",
    )
    parser.add_argument(
        "--ventana-segundos",
        type=int,
        default=5,
        help="ventana máxima entre el E y el I de una transferencia (default: 5)",
    )
    args = parser.parse_args()
    if args.ventana_segundos < 0:
        parser.error("--ventana-segundos no puede ser negativo")

    dump = Path(args.dump)
    movimientos = leer_movcaja(dump)
    fechas = [m.fecha for m in movimientos if m.fecha is not None]
    if not fechas:
        raise SystemExit(f"El dump {dump} no tiene movimientos de `movcaja` con fecha válida.")
    corte = args.corte or max(fechas).date()

    print(f"dump: {dump}")
    print(
        f"movcaja: {len(movimientos):,} filas | "
        f"rango: {_fecha_texto(min(fechas))} .. {_fecha_texto(max(fechas))}"
    )
    print(f"corte: {corte.isoformat()} | ventana transferencias: {args.ventana_segundos} s")
    sin_fecha = sum(1 for m in movimientos if m.fecha is None)
    if sin_fecha:
        print(
            f"aviso: {sin_fecha} movimiento(s) con fecha '0000-00-00'; "
            "se incluyen en los totales pero no en el rango ni en la ventana temporal."
        )
    print()

    # --------------------------------------------------------------
    # 1. Por caja
    # --------------------------------------------------------------
    totales = _totales_por_caja(movimientos)
    print("== 1. Totales por caja (todo el dump) ==")
    print(
        f"{'caja':>4} {'filas':>8} {'ingresos (I)':>18} {'egresos (E)':>18} "
        f"{'neto':>18}  {'desde':>19}  {'hasta':>19}"
    )
    for caja in sorted(totales):
        datos = totales[caja]
        neto = datos["ingresos"] - datos["egresos"]
        desde = datos["desde"].strftime("%Y-%m-%d %H:%M:%S") if datos["desde"] else "-"
        hasta = datos["hasta"].strftime("%Y-%m-%d %H:%M:%S") if datos["hasta"] else "-"
        print(
            f"{caja:>4} {datos['filas']:>8,} {_money(datos['ingresos']):>18} "
            f"{_money(datos['egresos']):>18} {_money(neto):>18}  {desde:>19}  {hasta:>19}"
        )
    sin_tipo = [m for m in movimientos if m.tipo not in ("I", "E")]
    if sin_tipo:
        print(
            f"aviso: {len(sin_tipo)} movimiento(s) con tipomov distinto de I/E "
            f"por {_money(sum((m.importe for m in sin_tipo), ZERO))}; no suman al neto."
        )
    cargas = Counter(m.carga for m in movimientos)
    print(
        "carga: "
        + " | ".join(
            f"{valor or '(vacía)'}={cantidad:,}" for valor, cantidad in sorted(cargas.items())
        )
        + " (marca de carga del legacy; no cambia el signo ni el saldo)"
    )
    print()

    # --------------------------------------------------------------
    # 2. Clasificación del detalle
    # --------------------------------------------------------------
    resumen: dict[str, dict] = {
        categoria: {"cantidad": 0, "ingresos": ZERO, "egresos": ZERO}
        for categoria in CATEGORIAS
    }
    matriz: dict[int, Counter] = defaultdict(Counter)
    for mov in movimientos:
        categoria = clasificar(mov.detalle)
        datos = resumen[categoria]
        datos["cantidad"] += 1
        matriz[mov.caja][categoria] += 1
        if mov.tipo == "I":
            datos["ingresos"] += mov.importe
        elif mov.tipo == "E":
            datos["egresos"] += mov.importe

    print("== 2. Clasificación del detalle (todo el dump) ==")
    print(
        f"{'categoría':<24} {'cantidad':>9} {'ingresos (I)':>18} "
        f"{'egresos (E)':>18} {'neto':>18}"
    )
    for categoria in CATEGORIAS:
        datos = resumen[categoria]
        neto = datos["ingresos"] - datos["egresos"]
        print(
            f"{categoria:<24} {datos['cantidad']:>9,} {_money(datos['ingresos']):>18} "
            f"{_money(datos['egresos']):>18} {_money(neto):>18}"
        )
    print(
        "nota: 'otros' incluye detalle vacío, saldo INICIAL, nombres de personas, "
        "gastos (combustible, flete, limpieza) y cheques."
    )
    vacios = sum(1 for m in movimientos if not m.detalle)
    multi = [m for m in movimientos if MULTI_TICKET_RE.match(m.detalle)]
    print(
        f"nota: 'otros' incluye {vacios:,} filas con detalle vacío y "
        f"{len(multi):,} egresos con varios tickets en el mismo detalle "
        f"({_money(sum((m.importe for m in multi), ZERO))}); el patrón `^\\d+/?$` "
        "solo cubre los tickets simples."
    )
    print()
    print("cantidad de filas por caja y categoría:")
    print(f"{'caja':>4} " + " ".join(f"{ABREVIATURAS[categoria]:>10}" for categoria in CATEGORIAS))
    for caja in sorted(matriz):
        print(
            f"{caja:>4} "
            + " ".join(f"{matriz[caja][categoria]:>10,}" for categoria in CATEGORIAS)
        )
    print()

    # --------------------------------------------------------------
    # 3. Transferencias entre cajas
    # --------------------------------------------------------------
    pares = _detectar_transferencias(movimientos, args.ventana_segundos)
    pares.sort(key=lambda par: (par[0].fecha, par[0].id))
    por_par_cajas: dict[tuple[int, int], dict] = {}
    con_pase = 0
    for egreso, ingreso in pares:
        clave = (egreso.caja, ingreso.caja)
        datos = por_par_cajas.setdefault(clave, {"cantidad": 0, "importe": ZERO})
        datos["cantidad"] += 1
        datos["importe"] += egreso.importe
        if "PASE" in (egreso.detalle + " " + ingreso.detalle).upper():
            con_pase += 1

    print(
        "== 3. Transferencias detectadas "
        f"(E origen + I destino, mismo importe, ±{args.ventana_segundos} s) =="
    )
    print(f"pares: {len(pares):,} | importe: {_money(sum((e.importe for e, _ in pares), ZERO))}")
    print(f"pares con 'PASE' en alguno de los dos detalles: {con_pase:,}")
    print("por par de cajas (origen -> destino):")
    for (origen, destino), datos in sorted(por_par_cajas.items()):
        print(
            f"   caja {origen} -> caja {destino}: {datos['cantidad']:>4} "
            f"pares por {_money(datos['importe']):>16}"
        )
    print("últimas 20 transferencias (más recientes primero):")
    print(
        f"   {'fecha':<19} {'importe':>15}  {'origen':<34} -> {'destino':<34} {'seg':>4}"
    )
    for egreso, ingreso in reversed(pares[-20:]):
        delta = abs((egreso.fecha - ingreso.fecha).total_seconds())
        origen = f"caja {egreso.caja} #{egreso.id} {egreso.detalle or '(vacío)'}"
        destino = f"caja {ingreso.caja} #{ingreso.id} {ingreso.detalle or '(vacío)'}"
        print(
            f"   {_fecha_texto(egreso.fecha):<19} {_money(egreso.importe):>15}  "
            f"{origen[:34]:<34} -> {destino[:34]:<34} {delta:>4.0f}"
        )
    print()

    # --------------------------------------------------------------
    # 4. Saldo de apertura propuesto al corte
    # --------------------------------------------------------------
    al_corte = [m for m in movimientos if m.fecha is None or m.fecha.date() <= corte]
    totales_corte = _totales_por_caja(al_corte)
    print(f"== 4. Saldo de apertura propuesto al {corte.isoformat()} ==")
    print(
        f"{'caja':>4} {'filas':>8} {'ingresos (I)':>18} {'egresos (E)':>18} "
        f"{'neto = apertura':>18}"
    )
    total_ingresos = ZERO
    total_egresos = ZERO
    for caja in sorted(totales_corte):
        datos = totales_corte[caja]
        neto = datos["ingresos"] - datos["egresos"]
        total_ingresos += datos["ingresos"]
        total_egresos += datos["egresos"]
        print(
            f"{caja:>4} {datos['filas']:>8,} {_money(datos['ingresos']):>18} "
            f"{_money(datos['egresos']):>18} {_money(neto):>18}"
        )
    print(
        f"{'total':>4} {'':>8} {_money(total_ingresos):>18} "
        f"{_money(total_egresos):>18} {_money(total_ingresos - total_egresos):>18}"
    )
    print(
        "nota: el neto es el del dump (I - E acumulados), NO un saldo conciliado "
        "contra bancos, cheques en cartera ni arqueos. Sirve como apertura si la "
        "planta lo confirma."
    )
    sin_fecha_corte = [m for m in al_corte if m.fecha is None]
    if sin_fecha_corte:
        print(
            f"aviso: el neto incluye {len(sin_fecha_corte)} movimiento(s) sin fecha "
            f"por {_money(sum((m.importe for m in sin_fecha_corte), ZERO))}."
        )


def _fecha_arg(valor: str) -> date:
    try:
        return datetime.strptime(valor, "%Y-%m-%d").date()
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            f"fecha inválida {valor!r}; usar YYYY-MM-DD"
        ) from exc


if __name__ == "__main__":
    main()
