# Auditoría de los adelantos (pagarés) del legacy VFP — 02/12/2026

**Base:** `femagfab` (legacy de fábrica) · **Dump:** `Downloads/femagfab.sql` (corte 02/12/2026, 4,7 MB) · **Script:** `scripts/audit_legacy_anticipos.py`

> Este documento reemplaza a `docs/auditoria_adelantos_materia_prima_vfp.md`, que era referenciado por `docs/BASES_LEGACY.md` pero **no existía**: el archivo tenía 40 KB de un bundle de Vue (`@vue/reactivity`), no una auditoría.

> **Corrección del 08/12/2026:** el formulario legacy `Cancelacion de Ticket` **sí
> hace la compensación pagaré↔ticket**. Esta auditoría midió los efectos en
> `documentos` y `movcaja`, pero no tenía el formulario a la vista: interpretó la
> baja del saldo como un consumo fuera de toda pantalla. La conclusión sobre el
> `Descuento aplicado` como **retención** se mantiene. Lo que falta en el legacy es
> el **vínculo pagaré→ticket**, no la operación. La reconstrucción del formulario
> está en
> [`2026-12-08-cancelacion-tickets-legacy.md`](2026-12-08-cancelacion-tickets-legacy.md).

---

## 1. Por qué esta auditoría

El tracking #937 daba por sentado que el `Descuento aplicado` del legacy era la **compensación de un pagaré contra un ticket**, y que faltaba implementarla en FEMAG Desktop. Esa premisa no estaba verificada: era una lectura de un texto libre.

La operación que la planta hace todas las semanas (emitir un pagaré, firmarlo, y después descontarlo del pago de los tickets) no existía en FEMAG Desktop al momento de esta auditoría. Antes de construirla había que responder, con datos, tres preguntas:

1. ¿Cuánto anticipo está pendiente y cuánto se consumió sin rastro?
2. ¿Qué es el `Descuento aplicado` de la caja: una retención sobre el pago, o la compensación de un pagaré?
3. ¿A cuántos productores les aplica hoy una compensación?

**Respuesta corta:** el `Descuento aplicado` **no** es la compensación pagaré↔ticket. Es una **retención sobre el pago del ticket**. La compensación pagaré↔ticket **sí existe**: está en el formulario `Cancelacion de Ticket`, donde el operador decide cuánto aplicar de cada pagaré. Lo que el legacy no deja es el **rastro** de qué pagaré se aplicó a qué ticket (corrección del 08/12/2026).

---

## 2. Método

El dump de MySQL parte cada tabla en varios `INSERT` (hasta 39.877 filas en `movcaja`). El script recorre **todos** los bloques de cada tabla y parsea las tuplas respetando las comillas.

El importe original de un ticket se calcula con la fórmula del legacy y la del importador de FEMAG Desktop: `TOTALK × PRECIO / 1000` (kilos netos a pagar × precio por tonelada).

> ⚠️ Un parser que lee solo el primer `INSERT` de cada tabla ve 9.009 de 39.829 filas de `movcaja` y **concluye que el mecanismo estaba en desuso desde 2022**. Con los datos completos, la retención sigue viva hasta el 06/11/2026. La primera versión de este análisis dio ese número falso.

---

## 3. Los anticipos

| Dato | Valor |
|---|---:|
| Pagarés (`femagfab.documentos`) | 144 |
| Con saldo pendiente | **55** por **37.829.752,60 ARS** |
| Productores con anticipo pendiente | 43 |
| Con `SALDO ≠ IMPORTE` (consumidos en `Cancelacion de Ticket`) | **101** |
| Importe consumido **sin rastro** | **86.377.796,75 ARS** |

Emitidos por año: 2016: 1 · 2017: 2 · 2018: 2 · 2019: 2 · 2020: 2 · 2021: 3 · 2022: 4 · 2023: 2 · 2024: 5 · 2025: 13 · 2026: 19.

> Los conteos por año de esta tabla son **de los pagarés con saldo pendiente**; el total emitido por año es mayor (2025: 50 pagarés emitidos, 13 con saldo pendiente).

Los últimos pagarés del dump:

| N° | Fecha | Productor | Importe | Saldo | Concepto |
|---|---|---|---:|---:|---|
| 0632 | 26/11/2026 | 0293 GORALEWSKI CONRADO | 1.000.000,00 | 1.000.000,00 | |
| 0633 | 27/11/2026 | 0778 SCHMID DANIEL | 600.000,00 | 600.000,00 | `ANTICIPO - 3743 438555` |
| 0635 | 01/12/2026 | 0646 GONZALEZ OLIVERA LUIS | 3.000.000,00 | 3.000.000,00 | |
| **0636** | **01/12/2026** | **0914 GONZALEZ OLIVERA DAMIAN** | **1.500.000,00** | **1.500.000,00** | |
| 0637 | 02/12/2026 | 0323 FERNANDES VICTOR | 300.000,00 | 300.000,00 | `ANTICIPO` |

**El legacy está vivo**: el 0637 se emitió el mismo día de esta auditoría. La numeración saltea números (no existe el 0634) y no tiene relation con la fecha.

### El pagaré 0636 y el papel firmado

El pagaré firmado que entregó la planta (código legacy 0914, $ 1.500.000,00, 01/12/2026) coincide **fila por fila** con `femagfab.documentos`: mismo número, misma fecha, mismo productor, mismo importe, mismo saldo. La foto queda como evidencia en `docs/analisis/pagare_legacy/pagare_legacy_firmado_0914_0636_20261201.jpg`.

Su texto legal, que FEMAG Desktop tiene que reproducir:

> Puerto Rico, Mnes.: Martes 01 de Diciembre de 2026
> **Pagare sin protesto (ART. 50 LEY 5965/63)**
> A GRAEF HNOS. S.R.L. o a su orden la cantidad de Pesos
> UN MILLON QUINIENTOS MIL CON CERO CENTAVOS.
> En concepto de … a entera satisfaccion, pagaremos en Puerto Rico, Mnes
> DNI: … / Firma

---

## 4. La retención: qué es el `Descuento aplicado`

En `femagfab.movcaja` hay 1.021 movimientos cuyo detalle empieza con "descuento":

| Detalle | Movimientos | Importe | Tipo |
|---|---:|---:|---|
| `Descuento aplicado` | **1.007** | **26.437.397,28** | `I` (ingreso) |
| `Descuento otorgado` | 12 | 14.250,00 | `I` |
| `DESCUENTO POR ERROR GONZALEZ OLIVERA` | 1 | 500.000,00 | `I` (23/09/2026) |
| `DESCUENTO DIF. EN 200` | 1 | 1.400,00 | `E` |

`Descuento aplicado` va del **06/09/2019 al 06/11/2026**: sigue vivo. Aparece siempre en el mismo día que un egreso de caja (`E`) con los números de ticket en el detalle.

### La prueba: ¿qué reduce la deuda de un ticket?

Para cada fecha+productor con egreso de caja **y** retención, se calculó cuánta deuda bajó cada ticket citado (`importe original − SALDO`) y se comparó con el efectivo y con la retención:

| Resultado | Casos |
|---|---:|
| La deuda baja con **efectivo + retención** | **70 de 95** (74 %) |
| No cierra con ninguno de los dos | 4 |
| Descartados (el legacy rota `movi` y los tickets citados no están en el dump) | 911 |

Ejemplos verificados:

| Fecha | Productor | Deuda que baja | Efectivo | Retención |
|---|---|---:|---:|---:|
| 29/04/2026 | 0100 | 1.316.700,00 | 1.286.700,00 | 30.000,00 |
| 07/05/2026 | 0725 | 690.200,00 | 690.200,00 | 500.000,00 |
| 08/05/2026 | 0077 | 672.156,03 | 172.156,03 | 500.000,00 |
| 29/05/2026 | 0004 | 4.492.131,45 | 3.644.373,20 | 847.758,25 |
| 01/06/2026 | 0945 | 860.352,61 | 210.352,61 | 650.000,00 |

### Por qué el `Descuento aplicado` NO es la compensación pagaré↔ticket

| Comprobación | Resultado |
|---|---|
| Productores con retención | 250 |
| De ellos, **sin ningún pagaré** | **208** |
| Productores con pagaré pendiente **y** ticket pendiente (los únicos compensables) | **3** |

El `Descuento aplicado` ocurre para productores que **no tienen un solo pagaré**. Los pagarés que sí existen se consumen en el formulario `Cancelacion de Ticket`: el operador escribe cuánto aplicar de cada uno en la columna `A Saldar`, y el formulario baja el `SALDO` del pagaré. Por eso 101 de 144 pagarés tienen `SALDO ≠ IMPORTE`; lo que no queda guardado es a qué ticket se imputó cada consumo (corrección del 08/12/2026).

**Conclusión:** el `Descuento aplicado` es una **retención sobre el pago**: la empresa paga menos que la deuda y se queda esa diferencia. La compensación pagaré↔ticket es una operación **distinta**, y el legacy **sí la tiene** en `Cancelacion de Ticket`; lo que no tiene es el **vínculo** entre el pagaré y el ticket.

---

## 5. A quién le aplica una compensación hoy

| Productor | Pagaré pendiente | Ticket pendiente | Compensable |
|---|---:|---:|---:|
| 0473 TRINIDADE ANIBAL MANUEL | 5.034.856,80 | 2.233.560,00 | 2.233.560,00 |
| 0999 KLEM JORGE | 2.000.000,00 | 93.521.040,00 | 2.000.000,00 |
| 1125 DILKIN ORLANDO | 500.000,00 | 382.200,00 | 382.200,00 |
| **Total** | | | **4.615.760,00** |

El resto de los 40 productores con anticipo pendiente no tiene tickets pendientes: sus anticipos son anticipo de la cosecha siguiente.

### Los 5 tickets con pago parcial

El legacy "no tiene pagos parciales" (afirmación de `docs/BASES_LEGACY.md`), pero hay 5 tickets con `0 < SALDO < importe`:

| Ticket | Fecha | Productor | Importe | Saldo | Diferencia |
|---|---|---|---:|---:|---:|
| 000000044432 | 07/04/2026 | 1128 | 527.670,00 | 130.000,00 | 397.670,00 |
| 000000044555 | 16/04/2026 | 0406 | 2.476.500,00 | 130.000,00 | 2.346.500,00 |
| 000000045133 | 07/05/2026 | 1059 | 489.800,00 | 155.000,00 | 334.800,00 |
| 000000047124 | 02/07/2026 | 0058 | 223.975,00 | 155.000,00 | 68.975,00 |
| 000000049478 | 04/11/2026 | 0004 | 6.023.000,00 | 190.000,00 | 5.833.000,00 |

Los saldos residuales (130.000, 155.000, 190.000) son redondos y no coinciden con ningún pago de caja de los importadores. **No se pudo determinar** qué cubrió la diferencia: es el caso abierto de esta auditoría. La hipótesis más simple es que el legacy aplicó un anticipo o una retención de manera que el `SALDO` quedó con un resto, pero los datos no lo dicen. Queda registrado como pendiente, no como afirmación.

El formulario recuperado **no explica** estos casos: cuando un ticket tiene `pagos > 0`, `Cancelacion de Ticket` lo deja en `saldo = 0`. Por eso los 5 tickets con saldo residual siguen abiertos (corrección del 08/12/2026).

---

## 6. Qué implica para el diseño

| Hallazgo | Consecuencia en FEMAG Desktop |
|---|---|
| La planta emite pagarés todas las semanas y los firma a mano | Hay que **emitir** el pagaré e **imprimirlo** con el formato del legacy → issue **#1004** |
| El legacy **sí tiene** la compensación pagaré↔ticket en `Cancelacion de Ticket`, pero no guarda el vínculo pagaré→ticket | La operación se implementa con rastro (#1005); la pantalla que reproduce el formulario y resuelve el vínculo FIFO es **#1037** |
| La planta retiene parte de los pagos (26,4 M acumulados, el último hace un mes) y FEMAG no tiene cómo registrarlo | Hay que registrar la **retención** → issue **#1006** |
| El legacy emite ~10 pagarés por mes, el último de hoy | La numeración de FEMAG tiene que **continuar la del legacy** leyéndola viva, o se pisan |
| 086.377.796,75 de anticipos ya consumidos sin rastro | La deuda histórica no se puede reconstruir; queda como está (la fecha de corte sigue pendiente en #937) |

---

## 7. Cómo reproducirlo

```bash
python scripts/audit_legacy_anticipos.py "C:\Users\Usuario\Downloads\femagfab.sql"
python scripts/audit_legacy_anticipos.py docs/femag_fab.sql   # corte 20/11/2026
```

El script solo lee el archivo. No se conecta a ninguna base ni escribe nada.

---

## 8. Pendientes

1. **La base viva de `femagfab`**: este análisis es sobre un dump del 02/12/2026. Sigue faltando acceso directo a la base para validar en caliente.
2. **Los 5 tickets con pago parcial**: no se pudo determinar qué cubrió la diferencia.
3. **Qué es la retención en concreto** (comisión, quita por calidad, ajuste): el legacy solo guarda el texto `Descuento aplicado`. Lo define la planta.
4. **El consumo de los pagarés**: 86,4 millones aplicados a mano en `Cancelacion de Ticket`, sin vínculo con el ticket. El formulario reconstruido confirma la operación, no el rastro. Sólo la fecha de corte del tracking puede acotarlo.
