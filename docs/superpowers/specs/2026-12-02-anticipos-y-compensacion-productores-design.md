# Diseño: anticipos, compensación y retenciones en la cuenta corriente de productores

**Fecha:** 02/12/2026 · **Tracking:** #937 · **Issues:** #1004 (emitir), #1005 (compensar), #1006 (retener), #1007 (auditoría)

---

## 1. Punto de partida

La cuenta corriente de productores ya existe y funciona: maestro importado (#938), documentos importados (#939), libro con saldo inicial, pagos y anulación (#940), pantalla de posición con filtros y export (#941), botón «Importar desde femagfab» (#957) y ABM de productores con CUIT/DNI (#963). El módulo tiene 80 tests en verde.

Lo que **no** existe es lo que la planta hace todas las semanas:

1. **Emitir un pagaré** (anticipo) e imprimirlo para que el productor lo firme. El legacy lo hace — el último se emitió el 02/12/2026 — y FEMAG Desktop no tiene ninguna forma de registrarlo.
2. **Compensar ese pagaré contra los tickets** del productor. El legacy lo hace a mano, bajando el `SALDO` del documento, sin dejar rastro: 86.377.796,75 ARS ya consumidos así.
3. **Registrar la retención** que el legacy aplica al pagar un ticket (1.007 movimientos, 26,4 M acumulados). FEMAG Desktop hoy no tiene cómo: el pago tiene que cubrir el pendiente exacto.

La [auditoría del legacy](../analisis/2026-12-02-auditoria-anticipos-legacy-vfp.md) midió todo esto sobre el dump vivo y corrigió una premisa del tracking: el `Descuento aplicado` del legacy **no** es la compensación pagaré↔ticket, es una retención. Son dos operaciones distintas.

---

## 2. Decisiones tomadas (02/12/2026)

| Decisión | Valor |
|---|---|
| ¿La retención entra en este round? | **Sí**, junto con los anticipos y la compensación |
| ¿Quién numera los pagarés? | **FEMAG Desktop**, continuando la serie del legacy |
| ¿Quién emite? | **FEMAG Desktop**; el legacy queda en solo lectura para pagarés |
| ¿Quién puede registrar pagos a productores? | **Secretaría también** (permiso `crear`): no cambia, queda documentado |

---

## 3. Modelo de datos

### 3.1 Signos

Se mantiene la convención del libro (#940): **positivo es lo que la empresa le debe al proveedor**.

| Hecho | Efecto |
|---|---|
| Ticket de materia prima | `+` (deuda de la empresa) |
| Pagaré (anticipo) | `−` (el productor le debe a la empresa) |
| Pago | `−` (sale plata) |
| Anulación de pago | `+` |
| **Compensación** (pagaré ↔ ticket) | **dos** movimientos de igual magnitud y signo opuesto: el neto del productor no cambia |
| **Retención** | `−` sobre el ticket: la deuda de la empresa baja sin que salga plata |

### 3.2 Tablas

**`SupplierDocument`** (sin cambios de estructura) — el pagaré nativo se distingue por su origen:

| Campo | Valor del pagaré nativo |
|---|---|
| `kind` | `promissory_note` |
| `source_instance` | `femag_desktop` (el legacy usa `femagfab`) |
| `source_key` | `femag-desktop:documentos:<n>` (el importador usa `femagfab:documentos:<n>`) |
| `source_code` | número de 4 dígitos, `0638` |
| `amount` / `balance` | el importe / el mismo importe (nada está pagado) |
| `issued_at` | fecha de emisión |
| `description` | concepto |
| `product_code`, `quantity_kg`, `price_per_ton` | nulos (no hay kilos ni precio) |
| `date_inferred` | `False` (la fecha es la real) |

El `source_key` distinto es lo que garantiza que **el importador del legacy no pise un pagaré nativo** y que un pagaré importado y uno emitido en FEMAG no se confundan.

**`SupplierCompensation`** (nueva) — #1005:

| Campo | Tipo | Nota |
|---|---|---|
| `supplier` | FK `supplier` | el productor de los dos documentos |
| `promissory_note` | FK `supplier_document` | el pagaré |
| `ticket` | FK `supplier_document` | el ticket de materia prima |
| `amount` | decimal(14,2) | lo compensado |
| `currency` | char(8) | `ARS` |
| `compensation_date` | date | |
| `observations` | text | |
| `created_by` | char(80) | |
| `status` | char(16) | `activo` / `anulado` |
| `annulled_at`, `annulled_by`, `annulment_reason` | | como en `SupplierPayment` |

Índice `(supplier, compensation_date)`.

**`SupplierDiscount`** (nueva) — #1006:

| Campo | Tipo | Nota |
|---|---|---|
| `supplier` | FK `supplier` | |
| `ticket` | FK `supplier_document` | el ticket al que se retiene |
| `amount` | decimal(14,2) | la retención |
| `currency` | char(8) | `ARS` |
| `discount_date` | date | |
| `reason` | char(120) | el motivo que escribe el operador |
| `payment` | FK `supplier_payment`, null | la retención puede venir con un pago o sola |
| `created_by` | char(80) | |
| `status` | char(16) | `activo` / `anulado` |
| `annulled_at`, `annulled_by`, `annulment_reason` | | |

**`SupplierAccountMovement`** — dos tipos nuevos:

| Tipo | Cuántos movimientos | Importe |
|---|---:|---|
| `compensation` | 2 (pagaré `+`, ticket `−`) | opuestos, misma magnitud |
| `discount` | 1 (ticket) | `−` (la deuda de la empresa baja) |

### 3.4 Detalle por documento

`SupplierPositionService` calcula el pendiente por documento con su propia fórmula (`imported_balance − paid`). Los dos caminos tienen que usar **la misma** cuenta: la posición no puede calcular el pendiente por un lado y el libro por otro. Lo más simple es que `SupplierPositionService` llame a `SupplierLedgerService.document_pending(documento)` y no tenga su propia aritmética.

### 3.3 El pendiente de un documento

Hoy:

```
pending(documento) = saldo_importado − Σ(pagos activos imputados)
```

Queda:

```
pending(documento) = saldo − Σ(pagos activos) − Σ(compensaciones activas) − Σ(retenciones activas)
```

Las compensaciones y las retenciones se descuentan **de los dos lados** con el mismo criterio: una compensación contra un ticket baja el pendiente del ticket; una compensación contra un pagaré baja el pendiente del pagaré.

**La posición tiene dos fuentes de verdad y las dos tienen que decir lo mismo:**

| Fuente | Cómo calcula |
|---|---|
| `SupplierPositionService` (la pantalla) | `a pagar` = Σ pendientes de tickets, `a cobrar` = Σ pendientes de pagarés, `neto` = la diferencia |
| `SupplierLedgerService.balance()` (el libro) | Σ de los movimientos del proveedor |

Hoy coinciden porque pendiente = saldo − pagos y los movimientos son la apertura (±saldo) y los pagos (−imputación). Con compensación y retención hay que seguir garantizándolo:

| Hecho | `a pagar` | `a cobrar` | `neto` | movimientos |
|---|---|---|---|---|
| Compensación de 100.000 (pagaré ↔ ticket) | −100.000 | −100.000 | **no cambia** | dos, opuestos |
| Retención de 30.000 en un ticket | −30.000 | — | **baja 30.000** | uno, −30.000 |

**La comprobación que sostiene todo el diseño:** el neto del productor tiene que ser el mismo por las dos vías. Si el cálculo de pendientes y el de movimientos se separan, la pantalla muestra una posición y el libro otra: por eso el test clave de cada issue es un **cuadre** (pendientes contra movimientos) para todos los productores, no sólo para el caso de prueba.

---

## 4. Servicios

### 4.1 `SupplierPromissoryNoteService` (nuevo) — #1004

```python
next_number() -> str
    # 1) femagfab vivo: MAX(documentos.CODIGO) + 1
    # 2) sin acceso: MAX(source_code de los pagarés importados) + 1
    # 3) nunca un número ya usado en FEMAG (NumberSequence)
    #    -> el número es '0638', 4 dígitos con cero a la izquierda

issue(*, supplier, issued_at, amount, concept, current_user) -> SupplierDocument
    # valida: importe > 0, productor activo
    # crea el documento con source_instance='femag_desktop'
    # abre el saldo inicial en el libro: movement_type='opening_balance',
    #   amount = -amount (el pagaré es credito del proveedor)
    # audita

annull(document, *, reason, current_user) -> None
    # solo si no tiene pagos ni compensaciones encima
    # genera el movimiento contrario y cambia el estado
```

### 4.2 `SupplierCompensationService` (nuevo) — #1005

```python
compensate(*, supplier, promissory_note, ticket, amount, date, observations, current_user)
    # valida: mismo proveedor; kinds correctos; 0 < amount <= min(pendiente nota, pendiente ticket)
    # escribe la compensación + 2 movimientos ('compensation')
    # audita

annul(compensation, *, reason, current_user)
    # genera los 2 movimientos contrarios
```

### 4.3 `SupplierLedgerService` — #1006

```python
register_payment(..., discounts: list[DiscountRequest] = ())
    # cada retención se valida contra el pendiente del ticket DESPUÉS
    #   de las imputaciones de ese mismo pago
    # escribe la retención + su movimiento ('discount')
```

### 4.4 `SupplierPositionService`

Sin cambios de estructura: sigue sumando pendientes por documento. Lo que cambia es **de dónde sale el pendiente**: pasa a usar `SupplierLedgerService.document_pending()`, para que la pantalla y el libro no puedan separarse (ver §3.4). Se agrega la columna de retenciones en el detalle del productor.

---

## 5. Impresión del pagaré — #1004

### 5.1 Importe en letras

Nuevo `app/services/spanish_amount_to_words.py`:

```
1.500.000,00 -> "UN MILLON QUINIENTOS MIL CON CERO CENTAVOS."
1.234,56    -> "MIL DOSCIENTOS TREINTA Y CUATRO CON CINCUENTA Y SEIS CENTAVOS."
0,21        -> "VEINTIUNO CON VEINTIUN CENTAVOS."
```

Sin tildes, en mayúsculas, con «UN» antes de «MILLON» y sin «DE». Casos de prueba con miles, millones, centavos exactos y redondeos.

### 5.2 PDF

Nuevo `app/reports/promissory_note_pdf.py` (reportlab, como el resto de los reportes). Tipografía monoespaciada, como el formulario del legacy.

Elementos, en orden:

1. `Sr.: [0914] GONZALEZ OLIVERA DAMIAN` … `N°: 0636`
2. `Fecha Emision: 01/12/2026` … `Por $ 1500000.00`
3. Doble regla horizontal
4. Recuadro:
   - `Puerto Rico, Mnes.: Martes 01 de Diciembre de 2026` (día de la semana + fecha en letras)
   - `Pagare sin protesto (ART. 50 LEY 5965/63)`
   - `A GRAEF HNOS. S.R.L. o a su orden la cantidad de Pesos`
   - importe en letras
   - `En concepto de …`
   - `a entera satisfaccion, pagaremos en Puerto Rico, Mnes`
   - `DNI: …` y línea de `Firma`

El nombre del emisor (`GRAEF HNOS. S.R.L.`) y la localidad (`Puerto Rico, Mnes`) son constantes del módulo, con el legacy como fuente, y quedan en un solo lugar para poder cambiarlos.

---

## 6. Interfaz

Todo dentro de **Producción → Cuenta corriente productores**, a 1638×969 y 1366×768.

| Pieza | Permiso | Qué hace |
|---|---|---|
| Botón **Emitir pagaré** | `crear` | Diálogo: productor (combo con autocomplete), fecha, importe, concepto → emite, registra e imprime |
| Botón **Compensar** | `crear` | Diálogo: pagaré, ticket, importe (por defecto el menor de los pendientes), fecha, observación |
| Botón **Anular** (pago) | `anular` | Ya existe |
| Botón **Anular** (compensación / retención) | `anular` | Nuevo, sobre la fila seleccionada |
| Columna **Retención** en el diálogo de pago | `crear` | Retención por imputación, con su motivo |

Los catálogos usan **combo con autocomplete** (se escribe, se filtra, no se guarda texto arbitrario): es la regla del proyecto para elegir de un catálogo.

---

## 7. Errores y casos límite

| Situación | Qué hace el sistema |
|---|---|
| Emitir sin elegir productor o sin importe | Error en el diálogo, no se emite |
| El número a emitir ya existe en FEMAG | Se avisa y se propone el siguiente libre |
| El legacy no está accesible al numerar | Se usa el máximo importado + 1 y se avisa en la pantalla |
| Compensar por más del pendiente | Error con el pendiente en pesos: «el pagaré 0636 tiene 500.000,00 pendientes» |
| Compensar documentos de productores distintos | Error: «el pagaré es de GONZALEZ OLIVERA DAMIAN y el ticket de otro productor» |
| Anular un pagaré con pagos encima | Error: no se puede anular |
| Retención mayor al pendiente del ticket | Error con el pendiente en pesos |
| El producer no tiene DNI | El pagaré se imprime con la línea de DNI en blanco, como el legacy |
| Reimportar el legacy con un pagaré nativo | El importador no lo pisa (`source_key` distinto) |

---

## 8. Validación

**Cada issue por separado:**

- Suite completa (`python -m pytest`) sin regresiones. El módulo arranca en **80 tests**.
- `python -m compileall app`, `git diff --check` limpio, `python -m app.main --smoke` OK.
- Tests nuevos:
  - #1004: numeración (con y sin `femagfab` accessible), emisión idempotente, signo del saldo inicial, anulación, importe en letras (8 casos), PDF con sus textos legales, y que el importador no pise un pagaré nativo.
  - #1005: compensación válida, **el neto no cambia**, los dos pendientes bajan, las cuatro validaciones, anulación.
  - #1006: retención válida, **el neto baja**, no se puede superar el pendiente (después de las imputaciones del propio pago), anulación, y que un pago sin retención se comporte igual que antes.
- Visual: capturas a 1638×969 y 1366×768, en claro y en oscuro.

**Contraste contra la base real** (no sólo SQLite), con el dump vivo:

- Emitir un pagaré de prueba y comprobar que «A cobrar» suma exactamente el importe y que el **neto** del productor no cambia.
- Registrar una retención y comprobar que «A pagar» baja por la retención y que el **neto** también.
- Reproducir un caso del legacy: 07/05/2026, productor 0725 — efectivo 690.200,00 + retención 500.000,00 — y comprobar que el pendiente del ticket queda como en el legacy.

**Lo que no se puede validar acá** (y hay que decirlo): la base viva de `femagfab` sigue sin acceso directo (el dump es del 02/12/2026) y la prueba con un operador real en la planta sigue pendiente.

---

## 9. Orden de trabajo y trazabilidad

Cuatro issues, cuatro ramas, cuatro PRs, apilados en este orden:

| # | Issue | Rama | PR |
|---|---|---|---|
| 1 | #1007 Auditoría del legacy | `docs/issue-1007-auditoria-anticipos` | docs + script reproducible |
| 2 | #1004 Emitir pagaré e imprimir | `feat/issue-1004-emitir-pagare` | modelo, servicio, PDF, UI |
| 3 | #1005 Compensar pagaré ↔ ticket | `feat/issue-1005-compensar-pagare` | modelo, servicio, UI |
| 4 | #1006 Registrar la retención | `feat/issue-1006-retencion-pago` | modelo, servicio, diálogo de pago |

Cada PR apila sobre el anterior (`base` = rama del PR previo), para que el diff revisable muestre sólo el cambio nuevo.

Al final se comenta el estado operativo en **#937**, que sigue abierto por los pendientes que esto no cierra: fecha de corte de la deuda histórica, identidad CUIT/DNI de los productores, validación contra la base viva y prueba con operador real.

---

## 10. Fuera de alcance

- **Recalcular la deuda histórica** (los 754,6 M de tickets): la fecha de corte sigue pendiente en #937.
- **Cargar el CUIT/DNI** de los 68 productores importados.
- **Reconstruir los 86,4 M** de anticipos ya consumidos a mano: no hay dato de a qué se imputaron.
- **Conciliación con caja** y **módulo de retenciones** (retenciones de IVA, no la retención del pago).
- **Escribir sobre `femagfab`**: es solo lectura, en todas las direcciones.
- **Cambiar el texto legal** del pagaré: se copia el del legacy; si legal lo cambia, se ajusta el módulo.
