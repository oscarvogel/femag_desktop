# Reimpresión de pagarés (#1023)

Fecha: **03/12/2026**. Qué se agregó y qué queda limitado.

## Problema

#1004 agregó la emisión del pagaré y abre el PDF al emitirlo, pero no dejaba
ninguna acción para volver a imprimirlo. Si el operador cerraba el PDF o se
trababa la impresora, no había forma de sacar otra copia desde la pantalla.

## Qué se agregó

- Botón **«Reimprimir pagaré»** en la pestaña **Documentos**.
- Se habilita con un pagaré **nativo** de FEMAG Desktop seleccionado y permiso
  `reimprimir`.
- El formulario se imprime en **A5 apaisado** (210 × 148 mm, media hoja A4),
  como el formulario del legacy, tanto al emitir como al reimprimir.
- El PDF de reimpresión lleva la leyenda:

  `REIMPRESIÓN - copia generada el dd/mm/yyyy HH:MM`

- El generador de PDF también soporta la marca **ANULADO** para un pagaré
  anulado. La grilla actual muestra solo documentos activos, así que la
  reimpresión desde la pantalla se limita a pagarés activos.
- Queda auditoría `reimprimir_pagare_proveedor` con número, estado, productor y
  ruta del archivo.
- Los pagarés importados del legacy quedan fuera de alcance: el formato
  original vive en el legacy y los archivos históricos están corruptos.

## Cómo probar en demo

1. Abrir o reiniciar FEMAG Desktop en modo demo.
2. Ir a **Producción → Cuenta corriente productores → Consultar**.
3. Elegir **COOP DEMO**.
4. En **Documentos**, seleccionar el pagaré **0900**.
5. Usar **Reimprimir pagaré**.
6. El PDF se abre con la leyenda de reimpresión.

El pagaré demo 0900 se carga con el seed de productores (#1021).

## Evidencia

- `docs/analisis/pagare_reimpresion/pagare_0900_reimpresion.pdf`
- `docs/analisis/pagare_reimpresion/pagare_0900_reimpresion.png`
- `docs/screenshots/issue_1023/01_documentos_reimprimir_pagare_1638x969.png`
- `docs/screenshots/issue_1023/01_documentos_reimprimir_pagare_1366x768.png`

## Validaciones ejecutadas

- `python -m pytest` del módulo de pagarés y recibo: **44 passed**.
- `python -m compileall app`: limpio.
- `python -m app.main --smoke`: `FEMAG smoke OK`.
- `python -m pytest -q` completo: __PYTEST_RESULT__.
- `git diff --check`: limpio.
- Reimpresión del pagaré demo 0900 generada y verificada por texto:
  `REIMPRESIÓN` presente, `ANULADO` ausente por ser un pagaré activo.

## Lo que esta validación NO cubre

- Reimprimir pagarés **importados del legacy**. Se limitan a los emitidos en
  FEMAG Desktop.
- Ver y reimprimir pagarés **anulados** desde la pantalla: la grilla muestra
  solo activos. El generador ya soporta la marca ANULADO para cuando se agregue
  esa vista.
- Cambios en la emisión, numeración o anulación.
