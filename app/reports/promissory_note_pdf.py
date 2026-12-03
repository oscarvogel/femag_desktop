"""Impresion del pagaré con el formato del legacy (#1004).

El legacy imprime un formulario con un texto legal fijo y los datos del
pagare. La planta lo tiene impreso y firmado en la planta: este modulo
reproduce ese formulario para que FEMAG Desktop pueda emitir el pagaré sin
depender del legacy.

La referencia es el pagaré 0636 del 01/12/2026, que la planta tiene firmado
(`docs/analisis/pagare_legacy/pagare_legacy_firmado_0914_0636_20261201.jpg`).
El texto legal se copia tal cual: si legal lo cambia, se cambia acá.

Formato: **A5 vertical**, monoespaciado como el formulario del legacy::

    Sr.: [0914] GONZALEZ OLIVERA DAMIAN              N°: 0636
    Fecha Emision: 01/12/2026                  Por $ 1500000.00
    ===========================================================
    | Puerto Rico, Mnes.:Martes 01 de Diciembre de 2026        |
    | Pagare sin protesto (ART. 50 LEY 5965/63)                |
    | A GRAEF HNOS. S.R.L. o a su orden la cantidad de Pesos   |
    | UN MILLON QUINIENTOS MIL CON CERO CENTAVOS.              |
    | En concepto de ........................................  |
    | a          entera satisfaccion, pagaremos en Puerto Rico, Mnes |
    |                        DNI: 30 973 565      Firma ______ |
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from reportlab.lib.pagesizes import A5
from reportlab.lib.units import mm
from reportlab.lib.utils import simpleSplit
from reportlab.pdfgen import canvas

from app.services.spanish_amount_to_words import amount_plain, amount_to_words

#: Datos de la empresa que imprime el pagaré. Salen del legacy
#: (`femagfab.param`: EMPRESA = GRAEF HNOS S.R.L.) y del formulario impreso.
EMPRESA = "GRAEF HNOS. S.R.L."
LOCALIDAD = "Puerto Rico, Mnes"
TEXTO_LEGAL = "Pagare sin protesto (ART. 50 LEY 5965/63)"

MESES = (
    "Enero",
    "Febrero",
    "Marzo",
    "Abril",
    "Mayo",
    "Junio",
    "Julio",
    "Agosto",
    "Septiembre",
    "Octubre",
    "Noviembre",
    "Diciembre",
)

DIAS = (
    "Lunes",
    "Martes",
    "Miercoles",
    "Jueves",
    "Viernes",
    "Sabado",
    "Domingo",
)


def fecha_en_letras(valor: date) -> str:
    """``Martes 01 de Diciembre de 2026``, como lo escribe el legacy."""
    return (
        f"{DIAS[valor.weekday()]} {valor.day:02d} de "
        f"{MESES[valor.month - 1]} de {valor.year}"
    )


def _dni_legible(dni: str | None) -> str:
    """El DNI se imprime como lo escribe el productor a mano: 30 973 565."""
    digitos = "".join(ch for ch in str(dni or "") if ch.isdigit())
    if not digitos:
        return ""
    grupos = []
    while len(digitos) > 3:
        grupos.insert(0, digitos[-3:])
        digitos = digitos[:-3]
    grupos.insert(0, digitos)
    return " ".join(grupos)


def _fit_font(
    pdf,
    text: str,
    font: str,
    size: float,
    max_width: float,
    min_size: float = 6.5,
) -> float:
    """Baja el cuerpo de la letra hasta que el texto entre en el ancho."""
    while size > min_size and pdf.stringWidth(text, font, size) > max_width:
        size -= 0.25
    return size


def _truncate(pdf, text: str, font: str, size: float, max_width: float) -> str:
    text = str(text or "")
    if pdf.stringWidth(text, font, size) <= max_width:
        return text
    suffix = "..."
    while text and pdf.stringWidth(text + suffix, font, size) > max_width:
        text = text[:-1]
    return text + suffix


def _draw_wrapped(
    pdf,
    x: float,
    y: float,
    text: str,
    font: str,
    size: float,
    max_width: float,
    leading: float,
) -> float:
    lines = simpleSplit(text, font, size, max_width)
    if not lines:
        return y
    pdf.setFont(font, size)
    for line in lines:
        pdf.drawString(x, y, line)
        y -= leading
    return y


def export_promissory_note_pdf(
    document,
    supplier,
    path: str,
    *,
    legacy_code: str | None = None,
    reprint: bool = False,
    reprinted_at: datetime | None = None,
    annulled: bool = False,
) -> str:
    """Escribe el pagaré en PDF y devuelve la ruta del archivo.

    ``document`` es el `SupplierDocument` emitido (#1004) y ``supplier`` el
    productor. El código del legacy y el DNI se imprimen si están conocidos:
    el legacy los deja a mano cuando no los tiene.

    ``reprint`` agrega la leyenda **REIMPRESIÓN** con fecha y hora, para que
    una copia no se confunda con el original. ``annulled`` agrega la marca
    **ANULADO** y una marca de agua, para que un pagaré anulado no circule
    como válido.
    """
    destino = Path(path)
    destino.parent.mkdir(parents=True, exist_ok=True)
    # El formulario del legacy es media hoja A4, en vertical: A5.
    ancho, alto = A5
    pdf = canvas.Canvas(str(destino), pagesize=(ancho, alto))

    margen = 10 * mm
    numero = str(document.source_code or "")
    nombre = str(getattr(supplier, "name", "") or "")
    importe = Decimal(str(document.amount or 0))
    emitido = document.issued_at or date.today()
    dni = _dni_legible(getattr(supplier, "tax_id", None))

    # ------------------------------------------------------------------
    # Cabecera
    # ------------------------------------------------------------------
    y = alto - 12 * mm
    izquierda = f"Sr.: [{legacy_code}] {nombre}" if legacy_code else f"Sr.: {nombre}"
    max_izq = ancho - 2 * margen - 35 * mm
    size = _fit_font(pdf, izquierda, "Courier-Bold", 11, max_izq)
    pdf.setFont("Courier-Bold", size)
    pdf.drawString(margen, y, izquierda)
    pdf.setFont("Courier-Bold", 11)
    pdf.drawRightString(ancho - margen, y, f"N°: {numero}")

    y -= 6 * mm
    fecha = f"Fecha Emision: {emitido.strftime('%d/%m/%Y')}"
    size = _fit_font(pdf, fecha, "Courier-Bold", 10.5, max_izq)
    pdf.setFont("Courier-Bold", size)
    pdf.drawString(margen, y, fecha)
    pdf.setFont("Courier-Bold", 10.5)
    pdf.drawRightString(ancho - margen, y, f"Por $ {amount_plain(importe)}")

    # Doble regla, como en el formulario del legacy.
    y -= 3 * mm
    pdf.setLineWidth(0.8)
    pdf.line(margen, y, ancho - margen, y)
    y -= 1.5 * mm
    pdf.setLineWidth(0.4)
    pdf.line(margen, y, ancho - margen, y)

    # ------------------------------------------------------------------
    # Recuadro
    # ------------------------------------------------------------------
    borde_sup = alto - 30 * mm
    borde_inf = 10 * mm
    pdf.setLineWidth(1.2)
    pdf.roundRect(
        margen,
        borde_inf,
        ancho - 2 * margen,
        borde_sup - borde_inf,
        3 * mm,
    )

    x = margen + 5 * mm
    right = ancho - margen - 5 * mm
    max_body = right - x
    y = borde_sup - 8 * mm

    # En el formulario del legacy "Puerto Rico, Mnes." va en negrita y la
    # fecha en cursiva: el papel esta pre-impreso.
    lugar = f"{LOCALIDAD}.:"
    pdf.setFont("Courier-Bold", 10.5)
    pdf.drawString(x, y, lugar)
    ancho_lugar = pdf.stringWidth(lugar, "Courier-Bold", 10.5)
    pdf.setFont("Courier-BoldOblique", 10.5)
    pdf.drawString(x + ancho_lugar, y, fecha_en_letras(emitido))

    y -= 7 * mm
    pdf.setFont("Courier-BoldOblique", 10.5)
    pdf.drawString(x, y, TEXTO_LEGAL)

    y -= 7 * mm
    linea_empresa = f"A {EMPRESA} o a su orden la cantidad de Pesos"
    size = _fit_font(pdf, linea_empresa, "Courier-Bold", 9.5, max_body)
    pdf.setFont("Courier-Bold", size)
    pdf.drawString(x, y, linea_empresa)

    y -= 7 * mm
    y = _draw_wrapped(
        pdf,
        x,
        y,
        f"{amount_to_words(importe)}.",
        "Courier-Bold",
        9.5,
        max_body,
        4.5 * mm,
    )

    y -= 7 * mm
    concepto = str(document.description or "").strip()
    pdf.setFont("Courier-Bold", 9.5)
    pdf.drawString(x, y, "En concepto de ")
    ancho_concepto = pdf.stringWidth("En concepto de ", "Courier-Bold", 9.5)
    disponible = max_body - ancho_concepto - 5 * mm
    concepto = _truncate(pdf, concepto, "Courier", 9.5, disponible)
    pdf.setFont("Courier", 9.5)
    pdf.drawString(x + ancho_concepto, y, concepto)
    fin = x + ancho_concepto + pdf.stringWidth(concepto, "Courier", 9.5)
    pdf.setDash(1, 2)
    pdf.line(fin + 2 * mm, y, right, y)
    pdf.setDash()

    y -= 8 * mm
    pdf.setFont("Courier", 9.5)
    pdf.drawString(x, y, "a")
    frase = "entera satisfaccion, pagaremos en"
    pdf.setFont("Courier-BoldOblique", 9.5)
    pdf.drawString(x + 6 * mm, y, frase)
    ancho_frase = pdf.stringWidth(frase, "Courier-BoldOblique", 9.5)
    pdf.drawString(x + 6 * mm + ancho_frase, y, f" {LOCALIDAD}")

    # ------------------------------------------------------------------
    # DNI y firma
    # ------------------------------------------------------------------
    y_firma = borde_inf + 22 * mm
    pdf.setFont("Courier", 9.5)
    pdf.drawString(x + 40 * mm, y_firma, "DNI:")
    if dni:
        pdf.setFont("Courier-Bold", 9.5)
        pdf.drawString(x + 52 * mm, y_firma, dni)

    # Linea de firma con la etiqueta debajo, como en el formulario del legacy.
    firma_x = ancho - margen - 38 * mm
    firma_ancho = 33 * mm
    pdf.setLineWidth(0.6)
    pdf.line(firma_x, y_firma + 4 * mm, firma_x + firma_ancho, y_firma + 4 * mm)
    pdf.setFont("Courier", 9.5)
    pdf.drawCentredString(
        firma_x + firma_ancho / 2, y_firma - 1 * mm, "Firma"
    )

    if annulled:
        _draw_annulled(pdf, ancho, alto)
    if reprint:
        _draw_reprint(pdf, ancho, reprinted_at)

    pdf.showPage()
    pdf.save()
    return str(destino)


def _draw_annulled(pdf, ancho: float, alto: float) -> None:
    """Marca un pagaré anulado: banner y agua, sin tapar los datos."""
    pdf.saveState()
    pdf.setFillColorRGB(0.75, 0.05, 0.05)
    pdf.setFont("Helvetica-Bold", 14)
    pdf.drawCentredString(ancho / 2, alto - 6 * mm, "ANULADO")
    pdf.setFillAlpha(0.16)
    pdf.translate(ancho / 2, alto / 2)
    pdf.rotate(30)
    pdf.setFont("Helvetica-Bold", 50)
    pdf.drawCentredString(0, 0, "ANULADO")
    pdf.restoreState()


def _draw_reprint(pdf, ancho: float, reprinted_at: datetime | None) -> None:
    """Leyenda de copia: distingue una reimpresión del original."""
    stamp = (reprinted_at or datetime.now()).strftime("%d/%m/%Y %H:%M")
    pdf.saveState()
    pdf.setFillColorRGB(0.35, 0.35, 0.35)
    pdf.setFont("Helvetica-Bold", 7.5)
    pdf.drawCentredString(
        ancho / 2, 5 * mm, f"REIMPRESIÓN - copia generada el {stamp}"
    )
    pdf.restoreState()
