"""Impresion del pagaré con el formato del legacy (#1004).

El legacy imprime un formulario con un texto legal fijo y los datos del
pagare. La planta lo tiene impreso y firmado en la planta: este modulo
reproduce ese formulario para que FEMAG Desktop pueda emitir el pagaré sin
depender del legacy.

La referencia es el pagaré 0636 del 01/12/2026, que la planta tiene firmado
(`docs/analisis/pagare_legacy/pagare_legacy_firmado_0914_0636_20261201.jpg`).
El texto legal se copia tal cual: si legal lo cambia, se cambia acá.

Formato (A5 apaisado, monoespaciado como el formulario del legacy)::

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

import tempfile
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from pypdf import PdfReader, PdfWriter, Transformation
from reportlab.lib.pagesizes import A4, A5, landscape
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
    min_size: float = 7.0,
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
    # Formulario A5 apaisado, dibujado directamente con letras grandes.
    ancho, alto = landscape(A5)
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
    y = alto - 10 * mm
    izquierda = f"Sr.: [{legacy_code}] {nombre}" if legacy_code else f"Sr.: {nombre}"
    size = _fit_font(
        pdf, izquierda, "Courier-Bold", 12, ancho - 2 * margen - 38 * mm
    )
    pdf.setFont("Courier-Bold", size)
    pdf.drawString(margen, y, izquierda)
    pdf.setFont("Courier-Bold", 12)
    pdf.drawRightString(ancho - margen, y, f"N°: {numero}")

    y -= 6 * mm
    fecha = f"Fecha Emision: {emitido.strftime('%d/%m/%Y')}"
    size = _fit_font(pdf, fecha, "Courier-Bold", 11.5, ancho - 2 * margen - 45 * mm)
    pdf.setFont("Courier-Bold", size)
    pdf.drawString(margen, y, fecha)
    pdf.setFont("Courier-Bold", 11.5)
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
    borde_sup = alto - 23 * mm
    borde_inf = 8 * mm
    pdf.setLineWidth(1.2)
    pdf.roundRect(
        margen,
        borde_inf,
        ancho - 2 * margen,
        borde_sup - borde_inf,
        3 * mm,
    )

    x = margen + 4 * mm
    right = ancho - margen - 4 * mm
    max_body = right - x
    y = borde_sup - 8 * mm

    # En el formulario del legacy "Puerto Rico, Mnes." va en negrita y la
    # fecha en cursiva: el papel esta pre-impreso.
    lugar = f"{LOCALIDAD}.:"
    pdf.setFont("Courier-Bold", 12)
    pdf.drawString(x, y, lugar)
    ancho_lugar = pdf.stringWidth(lugar, "Courier-Bold", 12)
    pdf.setFont("Courier-BoldOblique", 12)
    pdf.drawString(x + ancho_lugar, y, fecha_en_letras(emitido))

    y -= 7 * mm
    pdf.setFont("Courier-BoldOblique", 12)
    pdf.drawString(x, y, TEXTO_LEGAL)

    y -= 7 * mm
    linea_empresa = f"A {EMPRESA} o a su orden la cantidad de Pesos"
    size = _fit_font(pdf, linea_empresa, "Courier-Bold", 11, max_body)
    pdf.setFont("Courier-Bold", size)
    pdf.drawString(x, y, linea_empresa)

    y -= 7 * mm
    y = _draw_wrapped(
        pdf,
        x,
        y,
        f"{amount_to_words(importe)}.",
        "Courier-Bold",
        11.5,
        max_body,
        5 * mm,
    )

    y -= 6 * mm
    concepto = str(document.description or "").strip()
    pdf.setFont("Courier-Bold", 11)
    pdf.drawString(x, y, "En concepto de ")
    ancho_concepto = pdf.stringWidth("En concepto de ", "Courier-Bold", 11)
    disponible = max_body - ancho_concepto - 5 * mm
    concepto = _truncate(pdf, concepto, "Courier", 11, disponible)
    pdf.setFont("Courier", 11)
    pdf.drawString(x + ancho_concepto, y, concepto)
    fin = x + ancho_concepto + pdf.stringWidth(concepto, "Courier", 11)
    pdf.setDash(1, 2)
    pdf.line(fin + 2 * mm, y, right, y)
    pdf.setDash()

    y -= 8 * mm
    pdf.setFont("Courier", 11)
    pdf.drawString(x, y, "a")
    frase = "entera satisfaccion, pagaremos en"
    pdf.setFont("Courier-BoldOblique", 11)
    pdf.drawString(x + 8 * mm, y, frase)
    ancho_frase = pdf.stringWidth(frase, "Courier-BoldOblique", 11)
    pdf.drawString(x + 8 * mm + ancho_frase, y, f" {LOCALIDAD}")

    # ------------------------------------------------------------------
    # DNI y firma
    # ------------------------------------------------------------------
    y_firma = borde_inf + 18 * mm
    pdf.setFont("Courier", 10.5)
    pdf.drawString(x + 85 * mm, y_firma, "DNI:")
    if dni:
        pdf.setFont("Courier-Bold", 10.5)
        pdf.drawString(x + 97 * mm, y_firma, dni)

    # Linea de firma con la etiqueta debajo, como en el formulario del legacy.
    firma_x = ancho - margen - 50 * mm
    firma_ancho = 36 * mm
    pdf.setLineWidth(0.6)
    pdf.line(firma_x, y_firma + 4 * mm, firma_x + firma_ancho, y_firma + 4 * mm)
    pdf.setFont("Courier", 10.5)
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


def export_promissory_note_pdf_a4_one_up(
    document,
    supplier,
    path: str,
    *,
    legacy_code: str | None = None,
    reprint: bool = True,
    reprinted_at: datetime | None = None,
    annulled: bool = False,
) -> str:
    """Un pagaré A5 apaisado en la mitad superior de una hoja A4 vertical.

    Pensado para impresoras que solo tienen A4: se imprime en A4 vertical,
    se corta por la línea del medio y la mitad superior es el pagaré A5.
    """
    destino = Path(path)
    destino.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        single = Path(tmp) / "pagare_a5.pdf"
        overlay = Path(tmp) / "corte.pdf"
        export_promissory_note_pdf(
            document,
            supplier,
            str(single),
            legacy_code=legacy_code,
            reprint=reprint,
            reprinted_at=reprinted_at,
            annulled=annulled,
        )
        _build_cut_overlay(overlay)

        a5_page = PdfReader(str(single)).pages[0]
        cut_page = PdfReader(str(overlay)).pages[0]
        a4_width, a4_height = A4
        _, a5_height = landscape(A5)

        writer = PdfWriter()
        page = writer.add_blank_page(width=a4_width, height=a4_height)
        # La mitad superior es el pagaré A5; la inferior queda en blanco para
        # cortar y descartar.
        page.merge_transformed_page(
            a5_page, Transformation().translate(0, a5_height)
        )
        page.merge_transformed_page(cut_page, Transformation().translate(0, 0))
        with destino.open("wb") as handle:
            writer.write(handle)
    return str(destino)


def _build_cut_overlay(path: Path) -> None:
    """Linea punteada y leyenda CORTAR entre el pagaré y la mitad inferior."""
    a4_width, _ = A4
    _, a5_height = landscape(A5)
    overlay = canvas.Canvas(str(path), pagesize=A4)
    overlay.setDash(3, 2)
    overlay.setLineWidth(0.5)
    overlay.line(8 * mm, a5_height, a4_width - 8 * mm, a5_height)
    overlay.setDash()
    overlay.setFont("Helvetica", 6)
    overlay.drawCentredString(a4_width / 2, a5_height + 2 * mm, "CORTAR")
    overlay.save()


def _draw_annulled(pdf, ancho: float, alto: float) -> None:
    """Marca un pagaré anulado: banner y agua, sin tapar los datos."""
    pdf.saveState()
    pdf.setFillColorRGB(0.75, 0.05, 0.05)
    pdf.setFont("Helvetica-Bold", 14)
    pdf.drawCentredString(ancho / 2, alto - 5 * mm, "ANULADO")
    pdf.setFillAlpha(0.16)
    pdf.translate(ancho / 2, alto / 2)
    pdf.rotate(30)
    pdf.setFont("Helvetica-Bold", 60)
    pdf.drawCentredString(0, 0, "ANULADO")
    pdf.restoreState()


def _draw_reprint(pdf, ancho: float, reprinted_at: datetime | None) -> None:
    """Leyenda de copia: distingue una reimpresión del original."""
    stamp = (reprinted_at or datetime.now()).strftime("%d/%m/%Y %H:%M")
    pdf.saveState()
    pdf.setFillColorRGB(0.35, 0.35, 0.35)
    pdf.setFont("Helvetica-Bold", 8.5)
    pdf.drawCentredString(
        ancho / 2, 5 * mm, f"REIMPRESIÓN - copia generada el {stamp}"
    )
    pdf.restoreState()
