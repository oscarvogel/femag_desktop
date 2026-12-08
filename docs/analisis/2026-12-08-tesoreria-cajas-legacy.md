# Cajas del legacy `femagfab` y saldos de apertura — 08/12/2026

**Base:** `femagfab` (legacy de fábrica) · **Dump:** `Downloads/femag_fab.sql` (corte 08/12/2026, 4,7 MB) · **Script:** `scripts/audit_legacy_cajas.py` · **Epic:** #1042

> **Resumen.** El legacy tiene cuatro cajas, pero solo dos son cajas de efectivo con un saldo que se pueda proponer como apertura: **Caja 1 por $ 3.496.650,13** y **Caja 2 por $ 4.305.892,61** al 08/12/2026. La **Caja 3** acumula **−$ 4.444.829.278,21** porque registra los cheques emitidos sin el movimiento bancario del otro lado: no es un saldo de caja y no se debe cargar como apertura. La **Caja 0** es un cajón de operaciones sueltas (16 filas) y no se usa para cancelar tickets. **El histórico completo de `movcaja` queda fuera de alcance**: #1042 arranca con las cuentas y los saldos de apertura, no importando las 39.918 filas vivas (44.629 ids).

---

## 1. Qué es `movcaja`

`femagfab.movcaja` es el **libro de cajas** del legacy: una fila por ingreso o egreso de dinero, con la caja donde se asentó. No es contabilidad de doble partida: no tiene cuenta contable, ni documento asociado, ni contrapartida. La tabla `femagfab.movimientos` existe pero está **vacía**; el saldo no se guarda en ningún lado, se recalcula sumando el libro.

| Columna | Tipo | Qué significa |
|---|---|---|
| `idmovcaja` | int unsigned, autoincrement | Identificador de la fila. |
| `tipomov` | char(1) | `I` = ingreso, `E` = egreso. |
| `caja` | int(1) | Caja donde se asentó: `0`, `1`, `2` o `3`. |
| `importe` | decimal(12,4) | Importe en pesos. El legacy guarda cuatro decimales. |
| `proveedor` | varchar(4) | Código de productor del legacy, o vacío. `0000` es el cajón de saldos iniciales, no una persona. |
| `fecha` | timestamp | Fecha y hora del movimiento. |
| `detalle` | text | Texto libre: número de ticket, `INGRESO`, `PASE A CAJA...`, `Descuento aplicado`, un nombre, un gasto, etc. |
| `carga` | char(1) | Marca de carga: `A` (28.786 filas) o `M` (11.132). No cambia el signo ni el saldo. |

### Los dos tipos de movimiento

- **`I` (ingreso)**: entra dinero a la caja. Son 5.001 filas.
- **`E` (egreso)**: sale dinero de la caja. Son 34.912 filas.
- Hay **5 filas con `tipomov` vacío**, cuatro por $ 0 y una por $ 1.520.000 (`FLETE BLAHA MARCELO`, caja 0). No suman al neto porque el legacy no las clasifica como ingreso ni egreso.

### Las cuatro cajas

`movcaja.caja` es un número suelto, sin foreign key. El dump trae además la tabla `cuenta` con **cuatro cuentas** —`CAJA GENERAL`, `CAJA 2`, `BANCO MACRO` y `Efectivo N`— pero **sin saldo y sin vínculo explícito** con `movcaja`: no hay una columna `idcuenta`. La relación entre `caja = 1/2/3` y esas cuentas se deduce del uso, no del esquema.

### La `carga` A/M

`carga` es una marca de carga del legacy, no un estado contable:

- **A**: 28.786 filas (cajas 1, 2 y 3).
- **M**: 11.132 filas (cajas 0, 1 y 2). La caja 0 es **toda M** y la caja 3 es **toda A**.

No hay una regla documentada de qué significa A o M, y el saldo se calcula igual con ambas. Por el patrón —la caja 3 es toda A y la caja 0 toda M— parece una marca de **origen de la carga** (alta vs. modificación o migración), pero el dump no la documenta. Para #1042 no hace falta importarla: no aporta al saldo.

---

## 2. Método y límites

El script `scripts/audit_legacy_cajas.py`:

1. Recorre **todos** los bloques `INSERT INTO movcaja` del dump. Este dump parte la tabla en **5 bloques**; leer solo el primero dejaría afuera la mayor parte del libro (el mismo error que documentó la auditoría de anticipos).
2. Parsea las tuplas respetando comillas y escapes, y valida que las columnas sean las esperadas. Si el dump no tiene `movcaja` o cambia el formato, **falla con un mensaje claro**.
3. Calcula totales por caja, clasifica el `detalle` por patrón, detecta transferencias por importe y cercanía de fecha, y acumula el neto hasta el corte.
4. No se conecta a ninguna base ni escribe nada: solo lee el archivo.

### Ficha del dump

| Dato | Valor |
|---|---:|
| Filas de `movcaja` | 39.918 |
| Rango de fechas | 21/08/2019 03:00:00 a 27/12/2026 21:02:33 |
| Filas de caja 0 | 16 |
| Filas de caja 1 | 18.344 |
| Filas de caja 2 | 14.242 |
| Filas de caja 3 | 7.316 |
| Ingresos (`I`) | 5.001 filas |
| Egresos (`E`) | 34.912 filas |
| `carga = A` / `M` | 28.786 / 11.132 |

> El `AUTO_INCREMENT` de `movcaja` es **44.629**: el dump tiene 39.918 filas, así que hay ~4.700 ids que no están (filas borradas o no exportadas). No afecta el saldo, pero explica por qué se habla de "44.000 movimientos": son los ids, no las filas vivas.

### Anomalías que el análisis no maquilla

| Anomalía | Filas | Tratamiento |
|---|---:|---|
| Fecha `0000-00-00 00:00:00` | 1 | Es un egreso de caja 2 por $ 170.000 (`10 PACKS 10 X 1 KG`, id 44057). Se incluye en los totales y en la apertura, pero no en el rango ni en la ventana de transferencias. |
| Fecha posterior al corte | 1 | Egreso de caja 2 por $ 703.079 (`CANOVA MARIO`, id 44685) con fecha 27/12/2026. El corte del 08/12 lo excluye. Si la fecha es un error y el pago corresponde antes del corte, la caja 2 baja a $ 3.602.813,61. |
| `tipomov` vacío | 5 | No suman al neto. La única con importe es un egreso de caja 0 por $ 1.520.000. |
| Detalle con varios tickets | 2.941 | Egresos por **$ 2.560.591.382,60** con detalles como `48732/48764/48817/`. No matchean el patrón `^\d+/?$` y quedan en `otros`; la categoría `ticket` es un **piso**, no el total de pagos de ticket. |
| `INGRESO` mal escrito | ~15 | Variantes como `INGRSO`, `IMGRESO`, `INGREASO`, `IINGRESO`, `INGRES0` quedan en `otros` porque la clasificación es literal. Son 0,5 % de los ingresos. |
| `PASE` de $ 99.999.999,9999 | 1 | Egreso de caja 1 del 18/08/2026 (`PASE A CAJA DE GABRIELA`) sin contrapartida visible. Los demás PASE van de $ 300.000 a $ 20.000.000. Queda **sin resolver**: si es un error de carga, el saldo de caja 1 cambia en casi $ 100 millones. |

---

## 3. Los roles de las cajas

Totales sobre **todo el dump** (no solo hasta el corte):

| Caja | Filas | Ingresos (I) | Egresos (E) | Neto | Período | Rol |
|---:|---:|---:|---:|---:|---|---|
| 0 | 16 | 6.050.000,00 | 7.154.750,00 | −1.104.750,00 | 14/07/2022 – 27/05/2026 | Otros / remanente |
| 1 | 18.344 | 5.788.463.237,03 | 5.784.966.586,90 | **3.496.650,13** | 21/08/2019 – 07/12/2026 | Caja principal |
| 2 | 14.242 | 7.875.002.981,77 | 7.871.400.168,16 | **3.602.813,61** | 24/04/2023 – 27/12/2026 | Caja de Gabriela / Cristina / Dante |
| 3 | 7.316 | 1.082.700,00 | 4.445.911.978,21 | **−4.444.829.278,21** | 22/08/2019 – 24/11/2026 | Cheques / banco |

> La caja 2 incluye el egreso del 27/12/2026. Por eso su neto sobre todo el dump ($ 3.602.813,61) difiere del neto al corte del 08/12 ($ 4.305.892,61, en la sección 7).

### Caja 1 — la caja principal

Es la caja histórica, abierta en 2019. Arranca con su asiento `INICIAL`: **$ 118.480** el 21/08/2019. Concentra:

- **8.188 pagos de ticket** con detalle de número simple, más 1.106 egresos con varios tickets (incluidos en `otros`).
- **2.216 filas de `INGRESO`** (2.205 ingresos y 11 egresos, estos últimos probablemente correcciones).
- **849 filas de `Descuento...`**.
- **51 filas de `ANTICIPO` / `DOCUMENTO`**.
- **153 filas `PASE`** (152 egresos y un ingreso cargado por error).
- **6.887 filas en `otros`**: pagos a productores identificados solo por nombre (`AGUIRRE DANI`, `FERREYRA JUNIOR`, `VIER MARCELO`…), gastos (`CHOFER VOGT...`, `FLETE...`, `PALLET...`, `ALQUILER TINGLADO`, `SUELDO`, `LIMPIEZA`) y correcciones.

Es la caja que recibe los ingresos de la operación y desde la que se paga a los productores, se cubren gastos y se pasa dinero a la caja 2.

### Caja 2 — la caja de Gabriela / Cristina / Dante

Empieza el **24/04/2023** con un `MOVIMIENTO INICIAL` de **$ 1.000.000**. Desde entonces es la caja con **más pagos de ticket**: 10.081 filas simples, más que la caja 1, y 904 egresos con varios tickets (incluidos en `otros`). También tiene 571 filas de `INGRESO`, 163 de `Descuento...`, 64 de `ANTICIPO`/`DOCUMENTO` y 2 `PASE` de salida.

Lo que la identifica es el **detalle de los ingresos**: `INGRESO DE CAJA`, `INGRESO DE CAJA CRISTINA`, `INGRESO DE CAJA DANTE`, `DANTE`, `CRISTINA`, `SILVERIO`, etc. Los nombres cambian con la época. Los `PASE` que salen de la caja 1 también muestran ese cambio: **Angela** (2023–2024), **Mayra** (2025), **Gabriela** y **Viviana** (2026).

Recibe los `PASE` de la caja 1: en la ventana estricta de 5 segundos se detectan **19 pares exactos por $ 60.400.000** (sección 5). No todos los `PASE` tienen su contrapartida en el libro: el legacy anota el pase como un texto, no como una transferencia de doble entrada.

### Caja 3 — cheques, no efectivo

Tiene **7.316 filas, todas con `carga = A`**, y casi todo son egresos:

- **6.376 pagos de ticket** con número simple, más **931** filas en `otros` (todas con varios tickets en el detalle).
- **9 ingresos** por `Descuento aplicado` ($ 1.082.700): es el **único** ingreso de la caja.
- **Ningún `INGRESO` de caja, ningún `PASE`, ningún saldo inicial.**
- Total: **$ 4.445.911.978,21 de egresos** contra **$ 1.082.700 de ingresos** → **−$ 4.444.829.278,21**.

La prueba de que es la pata de los cheques está en los tickets partidos: de los 49 tickets con número simple que tienen más de un pago, **47 involucran la caja 3** (42 con la caja 1 y 5 con la caja 2). Ejemplo real, ticket `9006/` del 24/04/2020:

| Fecha | Caja | Tipo | Importe | Proveedor |
|---|---:|---|---:|---|
| 24/04/2020 12:02:41 | 1 | E | 44.300,00 | 0672 |
| 24/04/2020 12:02:41 | 3 | E | 31.622,50 | 0672 |

El mismo ticket se pagó en parte con efectivo de la caja 1 y en parte con un cheque de la caja 3, en el mismo segundo. La caja 3 no es una caja con plata guardada: es el **lugar donde el legacy asienta la parte pagada con cheque**. El banco no está en `movcaja`; la cuenta `BANCO MACRO` de la tabla `cuenta` no tiene libro ni saldo.

### Caja 0 — otros / remanente

Tiene **16 filas** y **ningún pago de ticket**. Son operaciones sueltas:

- Ingresos: `ingreso` ($ 900.000, 2022), `INGRESO DE CAJA CRISTINA` ($ 4.000.000, 2024), `INGRESO` ($ 1.150.000, 2026).
- Egresos: `SANTOS RAMON DIFERENCIA TICKET` ($ 19.750), `compras limpieza` ($ 35.000), `JURAKOZKI RUBEN` ($ 2.320.000), `FLETE BLAHA MARCELO` ($ 1.520.000, con `tipomov` vacío), `FERREYRA - TORALES` ($ 1.820.000), `pallet 120 neumann` y `pago pallet 120 neumann` ($ 480.000 cada uno), `ALQUILER TINGLADO` ($ 1.000.000 dos veces).

Neto: **−$ 1.104.750,00**. No la usa la cancelación de tickets; es un cajón de gastos y ajustes sin criterio uniforme. No conviene cargarla como apertura sin que la planta la reconozca.

---

## 4. Cómo se calcula el saldo

El legacy no guarda un saldo: lo recalcula cada vez que se consulta la caja. Es lo que hace la consulta de caja del legacy (`consulta_caja`). La fórmula es la del saldo corrido:

```
saldo(caja, fecha) =
      saldo_inicial(caja)
    + Σ importe de las filas I con caja = caja y fecha <= fecha
    − Σ importe de las filas E con caja = caja y fecha <= fecha
```

En el dump solo hay dos asientos iniciales:

| Caja | Fecha | Detalle | Importe |
|---:|---|---|---:|
| 1 | 21/08/2019 | `INICIAL` | 118.480,00 |
| 2 | 24/04/2023 | `MOVIMIENTO INICIAL` | 1.000.000,00 |

Las cajas 0 y 3 no tienen saldo inicial: arrancan en cero y acumulan solo movimientos. Por eso el neto de la caja 3 es una **suma de egresos desde 2019**, no un saldo.

Para #1042 la apertura es, justamente, ese saldo corrido al 08/12/2026. A partir del 09/12/2026 el módulo nuevo registra sus propios movimientos y no vuelve a leer `movcaja`.

---

## 5. Transferencias entre cajas

El legacy no tiene una operación de transferencia: tiene un egreso con detalle `PASE A CAJA...` en una caja y, a veces, un ingreso con otro texto en la otra. El script busca el par `E`/`I` de **distinto `caja`**, **mismo importe** y **fecha dentro de la ventana** (5 segundos por defecto), y empareja uno a uno eligiendo el más cercano en el tiempo.

### Resultado con la ventana de 5 segundos

| Dato | Valor |
|---|---:|
| Pares detectados | **19** |
| Importe total | **$ 60.400.000,00** |
| Pares con `PASE` en alguno de los dos detalles | **19 de 19** |
| Pares caja 1 → caja 2 | **19** |
| Pares en otra dirección | 0 |

Los 19 pares, del más reciente al más viejo:

| Fecha | Importe | Origen (caja 1) | Destino (caja 2) | Δ |
|---|---:|---|---|---:|
| 03/11/2026 19:11:47 | 4.000.000,00 | #44511 `PASE A CAJA DE GABRIELA` | #44512 `CRISTINA` | 1 s |
| 10/09/2026 18:57:04 | 5.000.000,00 | #43746 `PASE A CAJA DE GABRIELA` | #43747 `CRISTINA` | 2 s |
| 31/07/2026 16:40:12 | 7.200.000,00 | #42678 `PASE A CAJA DE GABRIELA` | #42677 `DANTE` | 3 s |
| 20/05/2026 19:17:09 | 5.000.000,00 | #40175 `PASE A CAJA DE GABRIELA` | #40176 `CRISTINA` | 0 s |
| 06/05/2026 14:20:14 | 4.000.000,00 | #39593 `PASE A CAJA GABRIELA` | #39594 `CRISTINA` | 3 s |
| 15/05/2025 16:43:26 | 2.000.000,00 | #32782 `PASE A CAJA MAYRA` | #32781 `INGRESO POR CAJA CRISTINA` | 3 s |
| 19/09/2024 14:43:04 | 2.000.000,00 | #28781 `PASE A CAJA DE ANGELA` | #28782 `CRISTINA` | 5 s |
| 05/09/2024 18:09:33 | 3.000.000,00 | #28263 `PASE A CAJA DE ANGELA` | #28264 `cristina` | 5 s |
| 04/09/2024 14:27:36 | 4.000.000,00 | #28183 `PASE A CAJA DE ANGELA` | #28182 `CRISTINA` | 0 s |
| 20/08/2024 18:39:19 | 3.000.000,00 | #27547 `PASE A CAJA ANGELA` | #27548 `INGRESO DE CAJA CRISTINA` | 5 s |
| 29/07/2024 17:28:34 | 2.000.000,00 | #26661 `PASE A CAJA DE ANGELA` | #26662 `ingreso de caja CRISTINA` | 2 s |
| 19/07/2024 15:18:24 | 4.000.000,00 | #26284 `PASE A CAJA ANGELA` | #26285 `INGRESO DE CAJA CRISTINA` | 4 s |
| 11/07/2024 19:04:06 | 4.000.000,00 | #25935 `PASE A CAJA ANGELA` | #25934 `INGRESO DE CAJA CRISTINA` | 2 s |
| 13/06/2024 17:18:45 | 2.000.000,00 | #24914 `PASE A CAJA DE ANGELA` | #24913 `INGRESO DE CAJA CRISTINA` | 2 s |
| 31/05/2024 18:01:51 | 500.000,00 | #24383 `PASE A CAJA DE ANGELA` | #24384 `INGRESO DE CAJA CRISTINA` | 1 s |
| 27/05/2024 17:43:15 | 2.500.000,00 | #24154 `PASE A CAJA DE ANGELA` | #24155 `INGRESO DE CAJA CRISTINA` | 1 s |
| 02/05/2024 18:56:15 | 3.000.000,00 | #23256 `PASE A CAJA ANGELA` | #23257 `ingreso de caja CRISTINA` | 2 s |
| 01/09/2023 17:37:40 | 1.200.000,00 | #20457 `PASE A CAJA ANGELA` | #20458 `INGRESO DE CAJA CRISTINA` | 1 s |
| 31/08/2023 16:12:16 | 2.000.000,00 | #20403 `PASE A CAJA DE ANGELA` | #20404 `INGRESO DE CAJA CRISTINA` | 0 s |

El ejemplo que pidió la tarea es el primero: el 03/11/2026 salieron **$ 4.000.000** de la caja 1 con `PASE A CAJA DE GABRIELA` y entraron a la caja 2 como `CRISTINA` **un segundo después**. El par es inequívoco.

### Pero los `PASE` no son una transferencia de doble entrada

Hay **154 egresos con `PASE`** por **$ 626.125.000** en todo el dump, y solo 19 tienen su ingreso espejo dentro de 5 segundos. Al ensanchar la ventana aparecen más:

| Ventana | Pares | Importe | Pares con `PASE` |
|---|---:|---:|---:|
| 5 s (default) | 19 | 60.400.000,00 | 19 |
| 60 s | 96 | 332.505.000,00 | 95 |
| 1 h | 148 | 507.025.000,00 | 145 |
| 1 día | 164 | 534.720.500,00 | 149 |

Con 1 día ya hay **15 pares sin `PASE`**: son coincidencias de importe, no transferencias. La ventana de 5 segundos es la única que da **19 pares y los 19 con `PASE`**, por eso es el default.

Los `PASE` se reparten por destinatario así:

| Destinatario en el detalle | Egresos | Importe | Período |
|---|---:|---:|---|
| Angela | 88 | 252.120.000,00 | 22/06/2023 – 14/11/2024 |
| Mayra | 25 | 47.705.000,00 | 06/05/2025 – 09/02/2026 |
| Gabriela | 34 | 313.700.000,00 | 26/03/2026 – 18/11/2026 |
| Cristina | 2 | 2.000.000,00 | 15/09/2025 – 05/02/2026 |
| Viviana | 4 | 9.600.000,00 | 06/05/2026 – 12/05/2026 |

Los dos `PASE A CAJA DE CRISTINA` son egresos de la **caja 2**, no de la caja 1: parecen movimientos internos que no tienen una caja destino separada. El egreso restante es un `PASE DE CAJA` sin destinatario. Salvo esos dos de Cristina, todos los `PASE` del cuadro salen de la caja 1.

**Conclusión para #1042:** la transferencia tiene que ser una operación propia, con origen, destino, importe y fecha, y con las dos patas generadas juntas. El texto `PASE` del legacy sirve como pista, no como fuente confiable para reconstruir transferencias históricas.

---

## 6. Gastos e ingresos: qué se puede clasificar

Clasificación del `detalle` sobre las 39.918 filas:

| Categoría | Filas | Ingresos (I) | Egresos (E) | Neto |
|---|---:|---:|---:|---:|
| Número de ticket simple | 24.645 | 0,00 | 11.283.996.978,97 | −11.283.996.978,97 |
| `Descuento` | 1.021 | 26.951.647,28 | 1.400,00 | 26.950.247,28 |
| `INGRESO` | 2.790 | 7.687.161.069,00 | 62.162.340,00 | 7.624.998.729,00 |
| `PASE` / transferencia | 155 | 1.000.000,00 | 626.125.000,00 | −625.125.000,00 |
| `ANTICIPO` / `DOCUMENTO` | 115 | 686.000,00 | 26.686.500,00 | −26.000.500,00 |
| `otros` | 11.192 | 5.954.800.202,52 | 6.110.461.264,30 | −155.661.061,78 |

Conteo por caja y categoría:

| Caja | ticket | descuento | INGRESO | PASE | ANTICIPO | otros |
|---:|---:|---:|---:|---:|---:|---:|
| 0 | 0 | 0 | 3 | 0 | 0 | 13 |
| 1 | 8.188 | 849 | 2.216 | 153 | 51 | 6.887 |
| 2 | 10.081 | 163 | 571 | 2 | 64 | 3.361 |
| 3 | 6.376 | 9 | 0 | 0 | 0 | 931 |

Qué se puede leer de acá:

- **El pago de tickets es el grueso del libro**: 24.645 filas simples por $ 11.283.996.978,97, más 2.941 egresos con varios tickets por $ 2.560.591.382,60 que caen en `otros`. En total, **$ 13.844.588.361,57** de egresos por pago a productores.
- **`INGRESO`** son los ingresos de caja: 2.779 ingresos y 11 egresos (correcciones). La caja 1 y la caja 2 son las que reciben.
- **`Descuento...`** es una retención sobre el pago del ticket, no una salida de caja. La auditoría de anticipos ya demostró que no es la compensación pagaré↔ticket. Acá aparece con 1.021 filas y un neto de **$ 26.950.247,28** (ver `docs/analisis/2026-12-02-auditoria-anticipos-legacy-vfp.md`).
- **`PASE`** son las transferencias entre cajas, con los problemas de la sección 5.
- **`ANTICIPO` / `DOCUMENTO`** son adelantos y documentos: 115 filas, casi todas egresos ($ 26.686.500,00).
- **`otros`** es la bolsa donde cae todo lo que el legacy no tipificó: **260 filas con detalle vacío**, **2.941 egresos con varios tickets**, nombres de productores sin número de ticket, y gastos. Algunos gastos tienen patrones reconocibles:
  - `FLETE`, `PAGO FLETE`, `CHOFER VOGT...`, `PEAJE`
  - `PALLET`, `BOLSA`, `1 BOLSA X 25 KG`
  - `ALQUILER TINGLADO`, `SUELDO`, `LIMPIEZA`, `COMPRAS LIMPIEZA`
  - `IVA`, `IMPUESTO`, `CLARO`, `DIRECTV`, `INTERNET`
  - `ANTICIPO SUELDO`

No hay una categoría contable ni un plan de cuentas detrás del detalle: es texto libre. Para #1042 hay que **tipificar** los movimientos (ingreso, pago a productor, retención, transferencia, gasto por rubro) y no heredar el texto del legacy como categoría.

---

## 7. Saldos de apertura al 08/12/2026

Neto acumulado por caja hasta el corte (incluye el movimiento sin fecha de $ 170.000; excluye el del 27/12/2026):

| Caja | Filas al corte | Ingresos (I) | Egresos (E) | Neto |
|---:|---:|---:|---:|---:|
| 0 | 16 | 6.050.000,00 | 7.154.750,00 | −1.104.750,00 |
| 1 | 18.344 | 5.788.463.237,03 | 5.784.966.586,90 | **3.496.650,13** |
| 2 | 14.241 | 7.875.002.981,77 | 7.870.697.089,16 | **4.305.892,61** |
| 3 | 7.316 | 1.082.700,00 | 4.445.911.978,21 | −4.444.829.278,21 |
| **Total** | **39.917** | **13.670.598.918,80** | **18.108.730.404,27** | **−4.438.131.485,47** |

> El total **no es un total de caja**: incluye la caja 3, que no es un saldo de efectivo. El total de las cajas operativas 1 + 2 es **$ 7.802.542,74**.

### Propuesta de apertura

| Cuenta | Saldo propuesto | Origen | Acción |
|---|---:|---|---|
| **Caja 1** | **3.496.650,13** | Neto del dump al 08/12 | Cargar. Confirmar antes el `PASE` de $ 99.999.999,9999 del 18/08/2026. |
| **Caja 2** | **4.305.892,61** | Neto del dump al 08/12 | Cargar. Confirmar el egreso del 27/12/2026 ($ 703.079) y el movimiento sin fecha ($ 170.000). |
| **Otros (caja 0)** | **−1.104.750,00** | Neto del dump | No cargar sin que la planta reconozca el cajón. |
| **Banco / chequera (caja 3)** | **No se propone** | No es un saldo | Cargar la apertura desde el extracto bancario y la chequera, a mano. |
| **Total cajas 1 + 2** | **7.802.542,74** | | |

### Sensibilidad de la apertura

La apertura es el neto literal del dump. Tres movimientos pueden cambiarla de forma material y **tienen que confirmarse con la planta antes de cargarla**:

| Movimiento | Efecto si se corrige |
|---|---:|
| `PASE A CAJA DE GABRIELA` del 18/08/2026 por $ 99.999.999,9999 (id 43126) | Si se anula por error de carga, la caja 1 pasa a **$ 103.496.650,13** y el total 1+2 a **$ 107.802.542,74**. Si es una transferencia real registrada en partes en la caja 2, el neto actual es correcto. |
| Egreso del 27/12/2026 por $ 703.079 (id 44685) | Si la fecha es un error y corresponde antes del corte, la caja 2 pasa a **$ 3.602.813,61** y el total 1+2 a **$ 7.099.463,74**. |
| Egreso sin fecha por $ 170.000 (id 44057) | Si se descarta, la caja 2 pasa a **$ 4.135.892,61**. |

También cambia el resultado según el dump. El dump local `docs/femag_fab.sql` es del **20/11/2026** (18 días antes) y da caja 1 = **$ 17.146.550,13** y caja 2 = **$ 12.604.814,61**. La diferencia no es un error: en 18 días el libro movió varios millones. Para cargar la apertura hay que usar un dump tomado en la fecha exacta del corte y confirmarlo con la planta.

---

## 8. La Caja 3 negativa: por qué no se "arregla"

La caja 3 tiene **−$ 4.444.829.278,21** y no es una deuda ni un descubierto: es el resultado de acumular **cheques emitidos** desde 2019 sin registrar nunca el movimiento bancario que los respalda.

Evidencia:

1. **6.376 pagos de ticket** con número simple y **931** egresos con varios tickets. El último, el 24/11/2026, es un solo egreso de **$ 25.293.548,31** con **41 números de ticket** en el detalle (`47980/47985/47988/...`).
2. **Solo 9 ingresos**, todos por `Descuento aplicado`, por $ 1.082.700. No hay `INGRESO` de caja, ni `PASE`, ni saldo inicial.
3. **47 de los 49 tickets con número simple que tienen más de un pago** tienen una pata en caja 3: 42 con caja 1 y 5 con caja 2. El ejemplo del ticket `9006/` (sección 3) muestra el mismo ticket pagado en efectivo y con cheque en el mismo segundo.
4. La tabla `cuenta` tiene `BANCO MACRO` (banco 285, sucursal 12), pero **no hay un libro de banco**: `movcaja` no tiene cuenta ni contrapartida bancaria, y `movimientos` está vacía.

Si se cargara la caja 3 como apertura, FEMAG arrancaría con un pasivo inventado de **$ 4.444.829.278,21**. Lo correcto es:

- **No importar** los movimientos de la caja 3.
- Crear en #1042 una cuenta de **banco / chequera** y cargar su saldo de apertura **desde el extracto bancario y la chequera física**, no desde `movcaja`.
- Si se quiere conciliar el histórico de cheques, hacerlo como una conciliación aparte, con el extracto, y no como un saldo de caja.

No se "arregla" importando el histórico completo ni inventando el movimiento bancario que falta: el dump no lo tiene.

---

## 9. Qué implica para #1042

| Hallazgo | Consecuencia en el módulo de tesorería |
|---|---|
| El legacy tiene 4 cajas, pero solo 1 y 2 son efectivo; la 3 es cheques y la 0 es otros | Modelar **cuentas** con tipo (`efectivo`, `banco`, `otros`), no solo un número de caja. |
| La caja 1 y la caja 2 tienen saldo al corte | Cargar **apertura**: caja 1 $ 3.496.650,13 y caja 2 $ 4.305.892,61, con fecha 08/12/2026. |
| La caja 3 acumula cheques sin banco | **No cargar** su neto. La apertura del banco/chequera se carga a mano desde el extracto. |
| La caja 0 es un cajón sin criterio | No cargarla sin confirmación de la planta; si se usa, que sea una cuenta `otros` explícita. |
| Los `PASE` son texto, no una transferencia de doble entrada | Crear la **transferencia entre cuentas** como operación propia, con origen, destino y ambas patas. No reconstruirla desde `movcaja`. |
| El `detalle` es texto libre y mezcla pagos, gastos, retenciones y cheques | Tipificar los movimientos en el módulo nuevo; no importar el texto como categoría. |
| 1.021 filas de `Descuento...` por $ 26.950.247,28 | La retención ya tiene su lugar en #1006; en tesorería no es una salida de caja. |
| 39.918 filas históricas (44.629 ids), 2.941 con varios tickets y ~15 `INGRESO` mal escritos | **El histórico completo queda fuera de alcance.** Importarlo obligaría a reconstruir imputaciones que el legacy nunca guardó. |

**Alcance de la primera etapa de #1042:** cuentas (caja 1, caja 2, banco/chequera), saldos de apertura al 08/12/2026 y movimientos nuevos desde el 09/12/2026. El libro histórico de `movcaja` se conserva como fuente de consulta, no se migra.

---

## 10. Cómo reproducirlo

Desde el repositorio, con el venv del proyecto:

```bash
C:\Programacion\dante\femag_desktop\.venv\Scripts\python.exe scripts/audit_legacy_cajas.py docs/femag_fab.sql
C:\Programacion\dante\femag_desktop\.venv\Scripts\python.exe scripts/audit_legacy_cajas.py "C:\Users\Usuario\Downloads\femag_fab.sql" --corte 2026-12-08
C:\Programacion\dante\femag_desktop\.venv\Scripts\python.exe -m compileall scripts
git diff --check
```

Opciones:

- `--corte YYYY-MM-DD`: fecha de corte. Default: la fecha máxima del dump.
- `--ventana-segundos N`: ventana para detectar transferencias. Default: `5`.

Para ver la sensibilidad de las transferencias:

```bash
C:\Programacion\dante\femag_desktop\.venv\Scripts\python.exe scripts/audit_legacy_cajas.py "C:\Users\Usuario\Downloads\femag_fab.sql" --corte 2026-12-08 --ventana-segundos 60
C:\Programacion\dante\femag_desktop\.venv\Scripts\python.exe scripts/audit_legacy_cajas.py "C:\Users\Usuario\Downloads\femag_fab.sql" --corte 2026-12-08 --ventana-segundos 3600
```

El script solo lee el archivo. No se conecta a ninguna base ni escribe nada.

---

## 11. Pendientes

1. **Confirmar la apertura con la planta/contador**, especialmente el `PASE` de $ 99.999.999,9999 del 18/08/2026, el egreso del 27/12/2026 y el movimiento sin fecha de $ 170.000.
2. **Tomar un dump en la fecha exacta del corte** y volver a correr el script: el libro mueve millones por semana y el dump del 20/11 da otros saldos.
3. **Apertura del banco/chequera desde el extracto**, no desde `movcaja`. La caja 3 no es un saldo.
4. **Definir qué es la caja 0** y si la planta la reconoce como cuenta. Su neto es negativo y tiene solo 16 filas.
5. **Mapear las cuentas del legacy**: `cuenta` tiene `CAJA GENERAL`, `CAJA 2`, `BANCO MACRO` y `Efectivo N`, pero no hay vínculo explícito con `movcaja.caja`. La correspondencia caja 3 = banco/cheques es una inferencia por uso, no un dato del esquema.
6. **Los `PASE` sin contrapartida**: de 154 egresos con `PASE`, solo 19 tienen su ingreso espejo dentro de 5 segundos. El legacy no registra las dos patas de la transferencia; no se pueden reconstruir todas con certeza y quedan como texto histórico.
7. **Revisar los ~15 `INGRESO` mal escritos** y los 2.941 detalles con varios tickets si alguna vez se quiere conciliar el histórico. No son necesarios para la apertura.

---

## Referencias

- `docs/BASES_LEGACY.md` — estado general de la base legacy.
- `docs/analisis/2026-12-02-auditoria-anticipos-legacy-vfp.md` — qué es el `Descuento aplicado`.
- `app/importers/femagfab.py` — importador de tickets y productores del legacy.
- `app/models/suppliers.py` — cajas 1, 2 y otros en el modelo actual (`SupplierPayment.CASH_BOX_*`).
- Epic **#1042** — módulo de tesorería.
