# Validación del recibo de pago a productor (#1019)

Fecha: **03/12/2026**. Qué se validó, cómo y qué queda pendiente.

## Qué se probó

El recibo de pago a productor contra el **caso real** que ya usa la validación
de la retención (#1006):

- productor **0725 (LOPEZ OSCAR)**;
- pago **OPP-00000003**, del **07/05/2026**, efectivo **690.200,00**;
- cinco tickets imputados: 45048, 45052, 45059, 45066 y 45072;
- retención de **500.000,00** sobre cuatro tickets previos;
- total aplicado a la cuenta: **1.190.200,00**.

El PDF tiene que mostrar el pago, los tickets, la retención, el importe en
letras y la firma. La retención se muestra aparte porque **no sale de la caja**.

## Entorno

El mismo de las validaciones de #1004, #1005 y #1006: dump del legacy
`femagfab` importado en la base de prueba `femag_pagare_test` (MariaDB en
WSL, proxy en el puerto 3307). **La base de producción no se tocó.**

El caso se crea con:

```powershell
python scripts/validate_issue_1006_retencion_base_real.py
```

## Comando

```powershell
python scripts/validate_issue_1019_recibo_productor.py
```

## Resultado

```text
OK: recibo OPP-00000003 generado en outputs\validacion_cuenta_0725\recibo_productor_OPP-00000003.pdf
  productor 0725 - LOPEZ OSCAR
  pagado en caja 690.200,00
  tickets imputados 690.200,00
  retencion y total aplicado presentes en el PDF
  importe en letras y firma presentes
```

El PDF de evidencia quedó en
`docs/analisis/recibo_productor/recibo_OPP-00000003.pdf` y la imagen en
`docs/analisis/recibo_productor/recibo_OPP-00000003.png`.

## Contenido del recibo

| Sección | Qué muestra |
|---|---|
| Cabecera | Empresa, «RECIBO DE PAGO», orden de pago, estado, productor, CUIT/DNI, código/s legacy, localidad, fecha y usuario |
| Detalle del pago | Medio, referencia e importe pagado en caja |
| Importe en letras | `SON PESOS: SEISCIENTOS NOVENTA MIL DOSCIENTOS CON CERO CENTAVOS` |
| Documentos imputados | Los cinco tickets, su fecha y el importe imputado |
| Retenciones | Los cuatro tickets retenidos, motivo e importe |
| Resumen | Pagado en caja, retenciones (no salen de la caja) y total aplicado |
| Cierre | Observaciones, «Recibí conforme», firma y aclaración/DNI |

El caso real no tiene CUIT/DNI del productor en el legacy: el recibo imprime
`-` y **no inventa** un número.

## Validaciones ejecutadas

- `python -m pytest` completo: **2978 passed, 44 skipped, 5 xfailed** (13:57).
- `python -m compileall app`: limpio.
- `python -m app.main --smoke`: `FEMAG smoke OK`.
- `git diff --check`: limpio.
- Capturas de la pantalla a **1638×969** y **1366×768**:
  - `docs/screenshots/issue_1019/01_pagos_imprimir_recibo_1638x969.png`
  - `docs/screenshots/issue_1019/01_pagos_imprimir_recibo_1366x768.png`

## Lo que esta validación NO cubre

- **El formulario exacto del legacy.** Los archivos `recibo.frx`, `opago.frx`
  y los PDF históricos de `recibos/` y `opago/` están corruptos; no hay una
  muestra confiable para replicar el diseño. El formato actual se armó con los
  datos del modelo y el recibo de clientes.
- **Una serie propia de recibos.** En esta etapa el recibo usa el número de la
  orden de pago (`OPP-...`). Si Administración necesita un talonario o una
  serie separada, se define en un issue posterior.
- **El texto legal definitivo.** Administración tiene que revisar la leyenda
  «Recibí conforme el importe pagado indicado en este recibo» y el tratamiento
  de la retención.
- **Pagos con muchos documentos.** El caso real entra en una página; un pago
  con decenas de tickets puede ocupar dos. La tabla de documentos repite el
  encabezado en cada página y la firma se mantiene junta.
