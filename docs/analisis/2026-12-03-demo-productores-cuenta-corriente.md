# Demo de productores para cuenta corriente y recibo (#1021)

Fecha: **03/12/2026**. Qué datos demo se agregaron y cómo probarlos.

## Problema

El demo creaba clientes, chofer, transportista, camión y productos, pero no
productores. La pantalla «Cuenta corriente productores» quedaba vacía y el
diálogo «Emitir pagaré» no tenía opciones. Sin productores no se podía probar
el recibo de pago (#1019) ni el pagaré (#1004) sin importar datos reales.

## Datos que crea el seed

| Productor | Códigos legacy | Caso |
|---|---|---|
| LOPEZ OSCAR | 0725, 0752 | 9 tickets, pago **OPP-00000001** con retención, saldo 35.080,00 |
| PRODUCTOR DEMO | 0202 | 1 ticket y pago simple **OPP-00000002** |
| COOP DEMO | 0101 | 1 ticket, pagaré nativo **0900** por 80.000,00 y pago anulado **OPP-00000003** |

El pago de LOPEZ OSCAR reproduce el caso real usado en las validaciones:

- 5 tickets imputados por **690.200,00**;
- retención de **500.000,00** sobre 4 tickets previos;
- total aplicado **1.190.200,00**;
- saldo pendiente **35.080,00** en el ticket 000000044752.

COOP DEMO tiene además el pagaré nativo **0900** por **80.000,00**, para probar
la reimpresión y la anulación de un pagaré. Su posición queda en 100.000,00 a
pagar, 80.000,00 a cobrar y 20.000,00 de neto.

También deja 6 cotizaciones de dólar **demo** (fuente `DEMO`) para las fechas
del caso y para el 03/12/2026, para poder probar la comparación histórica sin
usar valores reales.

## Cómo se carga

En una base demo existente:

```powershell
python scripts/seed_supplier_receipt_demo.py
```

El script solo acepta SQLite y es idempotente: correrlo dos veces no duplica
productores, tickets, pagos ni cotizaciones.

Además, `_seed_demo_masters()` llama al seed en cada arranque del demo, así que
una base demo nueva o reseteada también queda con productores.

## Cómo probar

1. Abrir o reiniciar FEMAG Desktop en modo demo.
2. Ir a **Producción → Cuenta corriente productores → Consultar**.
3. Elegir **LOPEZ OSCAR** y abrir la pestaña **Pagos**.
4. Seleccionar **OPP-00000001** y usar **Imprimir recibo**.
5. Repetir con **COOP DEMO → OPP-00000003** para ver el recibo **ANULADO**.
6. En **COOP DEMO → Documentos**, seleccionar el pagaré **0900**.
7. Abrir **Emitir pagaré** y comprobar que el combo ya lista productores.

## Validaciones ejecutadas

- `python -m pytest -q`: **2981 passed, 44 skipped, 5 xfailed** (15:03).
- `python -m compileall app`: limpio.
- `python -m app.main --smoke`: `FEMAG smoke OK`.
- `git diff --check`: limpio.
- Seed corrido dos veces sobre `femag_demo.sqlite3`: mismas cantidades.
- Recibo demo de LOPEZ OSCAR generado y verificado por texto.

Capturas en `docs/screenshots/issue_1021/`:

- `01_cuenta_productores_demo_1638x969.png`
- `01_cuenta_productores_demo_1366x768.png`
- `02_emitir_pagare_con_productores_demo.png`

## Fuera de alcance

- Datos reales de productores.
- Cotizaciones reales: las del seed son demo y están marcadas con fuente `DEMO`.
- Rebuild del candidate: primero se valida desde el repo.
