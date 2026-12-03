# Pagaré con letras más grandes (#1031)

Fecha: **03/12/2026**. Ajuste de tipografía del formulario A5.

## Problema

El pagaré se dibujaba en coordenadas A4 y se escalaba a A5 con un factor de
0,705. Eso dejaba la cabecera y el texto legal alrededor de 9 pt, más chicos
que el formulario del legacy.

## Qué se cambió

- El formulario se dibuja ahora **directamente en A5 apaisado** (210 × 148 mm),
  sin escalar el diseño A4.
- Tipografías nuevas:
  - cabecera, número y texto legal: **12 pt**;
  - fecha, importe y letras: **11,5 pt**;
  - datos, concepto y frase final: **11 pt**;
  - DNI y firma: **10,5 pt**.
- Los textos largos se ajustan: la cabecera baja el cuerpo si no entra, el
  importe en letras se envuelve y el concepto se recorta con `...`.
- La hoja A4 con un A5 en la mitad superior y la línea **CORTAR** sigue igual.
- El pagaré sigue siendo A5 apaisado.

## Evidencia

- `docs/analisis/pagare_reimpresion/pagare_0900_reimpresion.pdf` (A5)
- `docs/analisis/pagare_reimpresion/pagare_0900_reimpresion.png`
- `docs/analisis/pagare_reimpresion/pagare_0900_a4.pdf` (A4 con un A5 arriba)
- `docs/analisis/pagare_reimpresion/pagare_0900_a4.png`

## Validaciones ejecutadas

- `python -m pytest` del módulo de pagarés: **26 passed**.
- `python -m compileall app`: limpio.
- `python -m app.main --smoke`: `FEMAG smoke OK`.
- PDF A5 verificado: `MediaBox 595,3 × 419,5 pt = 210 × 148 mm`.
- PDF A4 con un A5 verificado: `MediaBox 595,3 × 841,9 pt = 210 × 297 mm`,
  con línea `CORTAR`.

## Lo que NO cubre

- No cambia datos, numeración, emisión ni anulación.
- No cambia el recibo de pago.
- Si un nombre o concepto es excepcionalmente largo, se reduce o recorta para
  entrar en la hoja.
