# Validación de la compensación contra la base real (#1005)

Fecha: **02/12/2026**. Qué se validó, cómo y qué quedó sin validar.

## Qué se probó

La compensación de un pagaré contra un ticket, contra un **MariaDB real** (no
SQLite), con el dump vivo de `femagfab` importado:

1. El pendiente del pagaré y el del ticket bajan ambos por el importe.
2. El **neto del productor no cambia**.
3. Quedan dos movimientos de igual magnitud y signo opuesto.
4. La posición y el libro cuadran.
5. Al anular la compensación, el pendiente vuelve a los dos documentos.

## Entorno

El mismo que en la validación de #1004
(`2026-12-02-validacion-pagare-base-real.md`): dump del legacy del 02/12/2026
importado en `femagfab` (MariaDB 11.8.6 en WSL), base de FEMAG de prueba
`femag_pagare_test`, proxy `socat` en el puerto 3307 y usuario de prueba
`femagtest`. **La base de producción `femag_desktop` no se tocó.**

## Comando

```powershell
python scripts/validate_issue_1005_compensacion_base_real.py
```

## Resultado

```
Importando el legacy con el importador de la aplicacion...
  Productores: 0 nuevos, 0 unificados por nombre, 0 actualizados, 1140 sin cambios, 2 descartados.
  Documentos: 0 tickets y 0 pagarés nuevos; 241 ya estaban importados.
  Excluidos por falta de datos: 6 por $ 1.696.085,45.
  Saldos iniciales abiertos en el libro: 0.

Productores con pagaré y ticket pendientes: 3
  productor 453: pagaré 0612 (5,034,856.80) contra ticket 000000049196 (1,218,960.00)
                 -> se compensa 1,218,960.00
  antes   -> a pagar 2233560.00 | a cobrar 5034856.80 | neto -2801296.80 | libro -2801296.80
  compensacion registrada: 1
  despues -> a pagar 1014600.00 | a cobrar 3815896.80 | neto -2801296.80 | libro -2801296.80

OK: todas las invariantes se cumplen contra la base real.
```

Al anular la compensacion, el neto y los dos pendientes vuelven a los valores
de antes (tambien verificado por el script).

### Lectura de los números

La auditoría de #1007 habia anticipado **3 productores con pagaré y ticket
pendientes**: la base real da exactamente 3. El productor de la prueba tiene:

| | Antes | Después |
|---|---:|---:|
| A pagar (tickets) | 2.233.560,00 | 1.014.600,00 |
| A cobrar (pagarés) | 5.034.856,80 | 3.815.896,80 |
| **Neto a pagar** | **-2.801.296,80** | **-2.801.296,80** |
| Saldo del libro | -2.801.296,80 | -2.801.296,80 |

Los dos pendientes bajan 1.218.960,00 (el importe compensado) y **el neto no
se mueve**: es lo unico que tiene que seguir igual.

## Lo que esta validacion NO cubre

- **El legacy en vivo**: lo medido es el dump del 02/12/2026 (la app no puede
  leer el legacy real: la configuracion del puesto apunta a `127.0.0.1:3308` y
  no hay nada escuchando ahi).
- **La retencion** (#1006): todavia no existe.
- **El historial del legacy**: los 86.377.796,75 ARS de anticipos ya consumidos
  a mano **no** se reconstruyen. No hay dato de a que ticket se imputaron: la
  compensacion nueva deja rastro desde hoy, pero lo anterior queda como saldo
  inicial y sigue sin explicación. Es el pendiente grande de #937.
- **Impresion**: la compensacion no imprime nada.

## Detalle de diseno que conviene conocer

**Un pagaré con una compensación activa no se puede anular.** Si se anulara el
pagaré, el ticket quedaría con un descuento que ya no tiene respaldo: por eso
la anulacion del pagaré (#1004) rechaza el caso y hay que anular antes la
compensacion. La validacion vive en
`tests/test_supplier_compensation_service.py::test_un_pagare_con_compensacion_activa_no_se_puede_anular`.
