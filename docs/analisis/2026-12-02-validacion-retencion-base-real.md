# Validación de la retención contra la base real (#1006)

Fecha: **02/12/2026**. Qué se validó, cómo y qué quedó sin validar.

## Qué se probó

La retención, contra un **MariaDB real** (no SQLite), reproduciendo un caso
**real** del legacy:

- productor **0725**, **07/05/2026**, caja 1;
- efectivo **690.200,00** (movimiento de caja E, detalle con 5 COMP);
- retención **500.000,00** (movimiento de caja I, detalle `Descuento aplicado`,
  del mismo día y de la misma caja).

Y las invariantes:

1. Los cinco tickets quedan con pendiente **0**, igual que el `SALDO` del
   legacy.
2. El pago registrado es de 690.200,00 (la caja) y la retención de 500.000,00
   va aparte: **no sale plata de la caja**.
3. El **neto cambia** por la retención (a diferencia de la compensación).
4. La posición y el libro cuadran.

## Entorno

El mismo que en las validaciones de #1004 y #1005: dump del legacy del
02/12/2026 importado en `femagfab` (MariaDB 11.8.6 en WSL), base de FEMAG de
prueba `femag_pagare_test`, proxy `socat` en el puerto 3307 y usuario de
prueba `femagtest`. **La base de producción `femag_desktop` no se tocó.**

## Comandos

```powershell
python scripts/validate_issue_1006_retencion_base_real.py
```

## Resultado

```
Caso real: productor 0725, 07/05/2026
  efectivo 690,200.00 | retencion 500,000.00
  ticket 000000045048: 135,800.00 (saldo del legacy: 0.00)
  ticket 000000045052: 140,000.00 (saldo del legacy: 0.00)
  ticket 000000045059: 130,340.00 (saldo del legacy: 0.00)
  ticket 000000045066: 138,600.00 (saldo del legacy: 0.00)
  ticket 000000045072: 145,460.00 (saldo del legacy: 0.00)
  la suma de los cinco tickets es 690,200.00
  antes   -> a pagar 1225280.00 | a cobrar 0.00 | neto 1225280.00 | libro 1225280.00
  pago registrado: OPP-00000002 por 690,200.00
  despues -> a pagar 35080.00 | a cobrar 0.00 | neto 35080.00 | libro 35080.00

OK: el caso real del legacy queda igual en FEMAG Desktop.
```

Los cinco tickets del pago quedan con saldo **0**, como en el legacy. La deuda
previa del productor que cubrió la retención queda con lo que sobra (35.080 en
el ticket 44752, el único que estaba partially retenido).

El script es **repetible**: al empezar borra el caso de la corrida anterior
(documentos, movimientos, pago y retenciones) y lo vuelve a crear.

## Hallazgo: la retención del legacy es una quita parcial

La suma de los cinco tickets del pago es **exactamente** el efectivo
(690.200,00): el efectivo cubrió los cinco tickets y la retención de 500.000
se aplicó a la deuda **previa** del productor (los tickets del 24 y 29 de
abril).

Pero la retención **no es la suma de ningún conjunto de tickets** del
productor: a 140.000 la tonelada, para sumar 500.000 harían falta
**3.571.428,57 kg**, que no son kilos enteros. O sea que el
`Descuento aplicado` del legacy **no liquida un documento**: es una **quita
parcial** de la deuda, repartida entre los tickets que el operador tuviera
pendientes.

Eso confirma el diseño de #1006: la retención es un **importe que reduce el
pendiente de un ticket**, no un documento que se cancela. Es la diferencia con
la compensación (#1005), que sí liquida un documento contra otro.

## Lo que esta validacion NO cubre

- **Que tickets concretos recibió la retención.** El legacy guarda el
  `Descuento aplicado` como un movimiento de caja sin detalle de tickets: no
  hay dato de a cuáles se aplicó. La reproducción usa tickets reales del mismo
  productor y del mismo periodo, con el reparto que hace cuadrar los 500.000,
  pero **ese reparto es una reconstrucción**, no un dato del legacy. Queda
  documentado como tal.
- **El legacy en vivo**: lo medido es el dump del 02/12/2026 (la app no puede
  leer el legacy real: la configuración del puesto apunta a `127.0.0.1:3308` y
  no hay nada escuchando ahí).
- **Los 1.007 `Descuento aplicado` históricos** (26.437.397,28 ARS entre
  06/09/2019 y 06/11/2026): no se reconstruyen. La retención nueva deja rastro
  desde hoy; lo anterior queda dentro del saldo inicial, sin explicación de
  a qué ticket se aplicó. Es el mismo pendiente de fondo que los 86,4 M de
  anticipos de #1005.
- **La compensacion** (#1005) convive con esto: las dos operaciones bajan el
  pendiente de un ticket y las dos tienen su propio movimiento y su propia
  anulación.
