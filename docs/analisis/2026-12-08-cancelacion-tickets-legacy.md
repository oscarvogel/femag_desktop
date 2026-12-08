# Cancelación de Ticket: reconstrucción del formulario legacy — 08/12/2026

**Origen:** `C:\Programacion\dante\sistema\fabrica\fabrica.exe` (1.622.209 bytes,
cabecera `MZ`, SHA-256 `43ECD3F023EC30B007A2C34360A7E3571F155466116AE3506BC316A49BF984EA`)
· **Issues:** #1007 (auditoría), #1037 (implementación en FEMAG Desktop)

---

## 1. Por qué existe este documento

La [auditoría de anticipos del 02/12/2026](2026-12-02-auditoria-anticipos-legacy-vfp.md)
concluyó que el legacy **no tenía** compensación pagaré↔ticket y que los pagarés se
consumían a mano en la pantalla `Documentos`. Esa conclusión es incompleta: el
formulario `Cancelacion de Ticket` **sí hace la compensación**. El operador elige
cuánto aplicar de cada pagaré y el formulario baja el saldo del pagaré y cierra el
ticket. Lo que el legacy no guarda es **qué pagaré se aplicó a qué ticket**.

Este documento deja la especificación del formulario tal como se recuperó del
`fabrica.exe` sano, la corrección de la auditoría y lo que significa para FEMAG
Desktop.

### Cómo se recuperó

La copia local de los fuentes está rota: los `C:\Programacion\dante\sistema\fabrica\FORMS\*.scx`
tienen contenido de otros archivos y **no se pueden leer**. El `fabrica.exe` que
trajo el dueño sí es válido. Visual FoxPro guarda el texto de los métodos y de las
propiedades dentro del EXE: buscando las cadenas del formulario se recuperaron los
procedimientos `Click`, `Valid`, `When` y `expsuma`, y las consultas SQL completas.

Esto es **reconstrucción de evidencia**, no una copia del fuente: el EXE es un
binario compilado y no se puede ejecutar como código legible. Todo lo que sigue
está respaldado por el texto recuperado; lo que no se pudo verificar se dice.

---

## 2. La pantalla

El formulario se llama `Cancelacion de Ticket`. Se elige un productor, una fecha
(por defecto la del día) y se presiona **Consultar datos**. La pantalla tiene dos
grillas y un bloque de caja.

### 2.1 Grilla superior `docs` — los pagarés

```sql
Select documentos.fecha, documentos.codigo,
       documentos.saldo as importe, 0000000000.00 as asaldar
  from documentos
 Where documentos.proveedor = <productor>
   AND documentos.saldo != 0
```

- Muestra **todos** los pagarés del productor con saldo distinto de cero.
- Columnas visibles: `Fecha`, `Comprobante`, `Importe`, `A Saldar`.
- `Importe` es el `saldo` actual del pagaré y es de solo lectura.
- `A Saldar` es **editable**: es la parte del pagaré que el operador decide aplicar
  en esta operación. Arranca en 0 y la columna solo se habilita cuando el importe
  no es cero.
- La suma de la columna `A Saldar` alimenta el total `documentos` del formulario.

### 2.2 Grilla inferior `datos` — los tickets

```sql
Select movi.fecha, movi.comp, productos.nombre, movi.totalk,
       movi.precio, movi.promedio, movi.saldo,
       000000000000.00 as pagos, .F. as paga, productos.codigo as producto
  from movi
    inner join productos on movi.producto = productos.codigo
 Where movi.proveedor = <productor>
   AND movi.saldo > 0
```

- Muestra **todos** los tickets del productor con saldo mayor que cero.
- Columnas visibles: `Fecha`, `Comprobante`, `Producto`, `Total KG`, `Precio`,
  `Rinde`, `Saldos`, `Pagos`, `Paga`.
- `Saldos` y `Pagos` son de solo lectura. `Paga` es una casilla.
- **Marcar `Paga`** copia el saldo del ticket a `pagos`; desmarcarla lo vuelve a 0.
  No hay forma de escribir un pago parcial desde la grilla: el ticket se paga
  entero o no se paga.
- La casilla `Paga` recalcula los totales (`expsuma`) después de cada cambio.

### 2.3 Los totales y el descuento

En la parte inferior:

```
pagos       = suma(datos.pagos)        (tickets marcados como pagos)
documentos  = suma(docs.asaldar)       (pagarés que se aplican)
pagar       = pagos - documentos       ("Total a Pagar")
descuento   = importe editable         ("Descuento")
total       = pagar - descuento        ("Total a Pagar - Descuentos")
```

`pagar` es lo que queda por cubrir con caja y cheques después de aplicar los
pagarés. `descuento` es la retención que se resta de ese total.

### 2.4 Los tres botones `Compensar`

Cada botón completa una de las tres formas de pago con lo que falta:

| Botón | Fórmula |
|---|---|
| `Compensar` de Caja 1 | `caja1 = pagar - descuento - caja2 - cheques` |
| `Compensar` de Caja 2 | `caja2 = pagar - descuento - caja1 - cheques` |
| `Compensar` de Otros (cheques) | `cheques = pagar - descuento - caja2 - caja1` |

Son ayudas para no hacer la resta a mano: el operador puede escribir cualquier
importe en cada caja. Después de cada botón se recalculan los totales.

### 2.5 Cuándo se habilita `Aceptar`

El botón `Aceptar` arranca deshabilitado y se habilita solo cuando se cumple la
igualdad exacta:

```
caja1 + caja2 + cheques + descuento == pagar
```

Si sobra o falta un peso, no se puede aceptar. No hay tolerancia ni redondeo
especial.

---

## 3. `Consultar datos`: el re-precio

Además de cargar las dos grillas, `Consultar datos` actualiza el precio y el saldo
de los tickets **del día** del productor seleccionado:

```sql
UPDATE movi
  JOIN productos ON movi.producto = productos.codigo
  LEFT JOIN producto_proveedor pp
    ON productos.codigo = pp.producto_id
   AND movi.proveedor = pp.proveedor_id
   SET
     movi.precio = CASE
       WHEN pp.precio_proveedor IS NOT NULL THEN pp.precio_proveedor
       WHEN movi.promedio * productos.minimo_kg * 10 > movi.precio
         THEN movi.promedio * productos.minimo_kg * 10
       ELSE movi.precio
     END,
     movi.saldo = CASE
       WHEN pp.precio_proveedor IS NOT NULL
         THEN (movi.totalk * pp.precio_proveedor) / 1000
       WHEN movi.promedio * productos.minimo_kg * 10 > movi.precio
         THEN (movi.totalk * (movi.promedio * productos.minimo_kg * 10)) / 1000
       ELSE (movi.totalk * movi.precio) / 1000
     END
 WHERE movi.proveedor = <productor>
   AND movi.fecha >= curdate()
   AND movi.saldo > 0
```

En palabras:

1. Si existe un precio del productor en `producto_proveedor.precio_proveedor`, se
   usa ese precio y se recalcula `saldo = totalk * precio / 1000`.
2. Si no, cuando `promedio * productos.minimo_kg * 10` supera el precio actual, se
   usa ese valor calculado por rinde. Si no lo supera, se mantiene el precio que
   ya tenía el ticket.
3. El saldo se recalcula siempre como `totalk * precio / 1000`.
4. **Solo se tocan los tickets con `fecha >= curdate()`**: los tickets de días
   anteriores no se re-precian al abrir el formulario.

> En el dump del 08/12/2026 la tabla `producto_proveedor` está **vacía**. En ese
> corte el camino 1 no se usa y el re-precio solo puede darse por la regla del
> rinde.

Además, cada vez que el formulario recalcula los totales (`expsuma`), vuelve a
calcular el saldo **mostrado** de todos los tickets de la grilla como
`totalk * precio / 1000`. No cambia el precio guardado ni el `movi.saldo` de la
base: cambia el valor del cursor que se usa para mostrar y para copiar a `pagos`.

---

## 4. El `Aceptar`

Al aceptar, el formulario procesa primero los tickets, después los pagarés y
finalmente escribe la caja. El ticket se **cierra entero**; el pagaré sí admite
aplicación parcial.

### 4.1 Pseudo-código

```text
fecha = thisform.fecha.Value
comprobantes = ""

por cada fila de datos:
    si datos.pagos > 0:
        UPDATE movi
           SET saldo = 0,
               precio = datos.precio,
               fechapago = fecha
         WHERE Comp = datos.Comp

        * Segundo UPDATE del formulario: deja en 0 cualquier saldo
        * negativo del mismo comprobante. Está activo en el EXE, pero
        * después de saldo = 0 no tiene efecto práctico.
        UPDATE movi
           SET saldo = 0
         WHERE saldo < 0
           AND Comp = datos.Comp

        comprobantes += numero(datos.Comp) + "/"

por cada fila de docs:
    si docs.asaldar > 0:
        UPDATE documentos
           SET saldo = saldo - docs.asaldar
         WHERE codigo = docs.codigo

lCargoDescuento = falso

si caja1 > 0:
    INSERT INTO movcaja
        (tipomov, caja, importe, proveedor, detalle, carga)
    VALUES
        ('E', 1, caja1 + descuento, productor, comprobantes, 'A')
    lCargoDescuento = verdadero

si caja2 > 0:
    INSERT INTO movcaja (...)
    VALUES ('E', 2, caja2, productor, comprobantes, 'A')

si cheques > 0:
    INSERT INTO movcaja (...)
    VALUES ('E', 3,
            cheques + (0 si lCargoDescuento, descuento si no),
            productor, comprobantes, 'A')

si descuento > 0:
    cajaDescuento = 1 si caja1 > 0, 2 si no
    INSERT INTO movcaja (...)
    VALUES ('I', cajaDescuento, descuento, productor,
            'Descuento aplicado', 'A')
```

### 4.2 Qué queda guardado

| Tabla | Efecto |
|---|---|
| `movi` | `saldo = 0`, `precio = datos.precio`, `fechapago = fecha` por cada ticket con `pagos > 0` |
| `documentos` | `saldo = saldo - asaldar` por cada pagaré con `asaldar > 0` |
| `movcaja` tipo `E` | egreso de caja 1, 2 o 3 según corresponda |
| `movcaja` tipo `I` | ingreso de la retención, detalle `Descuento aplicado` |

Detalles que importan:

- **El ticket no admite parciales.** Si `pagos > 0`, el `UPDATE` lo deja en
  `saldo = 0`. La casilla `Paga` copia el saldo completo; no hay un importe de
  pago editable por ticket. Después hay un segundo `UPDATE` del formulario
  que deja en 0 un saldo negativo del mismo comprobante; está activo en el EXE,
  pero con el `saldo = 0` actual no tiene efecto práctico.
- **El pagaré sí admite parciales.** `asaldar` puede ser menor que el saldo del
  pagaré; el formulario no exige aplicarlo entero. No escribe un estado de
  cancelación: solo resta el saldo.
- **El detalle del egreso son los números de ticket** (`comprobantes`). El número
  de pagaré aplicado **no** se guarda: la línea que lo agregaba está comentada en
  el código recuperado. Por eso no se puede reconstruir qué pagaré cubrió qué
  ticket.
- **La retención se registra aparte.** El `descuento` entra en el egreso de caja 1
  (o de cheques si no hay caja 1 **y** hay cheques) para que la caja cuadre, y
  además se inserta como ingreso `Descuento aplicado`. Es una retención sobre el
  pago, no la aplicación de un pagaré. La conclusión de la auditoría se mantiene.
- **Con solo Caja 2, el neto de esa caja baja dos veces.** Si el operador no usa
  Caja 1 ni Otros y todo el efectivo va a Caja 2, el descuento no se suma al
  egreso (solo se suma al de Caja 1 o al de cheques) pero igual se asienta como
  ingreso `Descuento aplicado` en Caja 2: el egreso queda por `pagar - descuento`
  y además entra un ingreso por el descuento, así que el neto de Caja 2 baja dos
  veces. Es una inconsistencia del legacy y FEMAG **no** debe copiarla (ver #1037).
- **El operador decide los importes.** Marca qué tickets paga y escribe cuánto
  aplica de cada pagaré: puede aplicar 0, el total o una parte. No hay una
  aplicación automática ni un criterio FIFO en el legacy.

### 4.3 El registro en `movcaja`

| Campo | Uso |
|---|---|
| `tipomov` | `E` egreso, `I` ingreso |
| `caja` | `1` caja 1, `2` caja 2, `3` cheques/otros, `0` usado por otras operaciones, no por este formulario |
| `importe` | el importe del movimiento |
| `proveedor` | código del productor |
| `fecha` | timestamp de carga (el `INSERT` no la envía: usa el default) |
| `detalle` | números de ticket en los egresos; `Descuento aplicado` en el ingreso |
| `carga` | `A` automático, `M` manual |

El formulario de cancelación solo inserta en las cajas 1, 2 y 3; los movimientos
con caja 0 vienen de otras operaciones (16 filas en el dump del 08/12/2026).

---

## 5. La pantalla de revisión: `consulta_caja`

El formulario `frmConsultaCaja` (y el reporte `consulta_caja`) lee `movcaja`
filtrando por **caja** y rango de fechas, con un filtro opcional por texto del
detalle:

```sql
Select importe, tipomov, detalle, fecha, proveedor, idmovcaja, carga
  from movcaja
 where Date(fecha) between <desde> and <hasta>
   and caja = <caja>
   [and movcaja.detalle like '%<texto>%']
 order by fecha
```

- Arma un **saldo inicial** con todos los movimientos anteriores a la fecha desde
  y después recorre el rango.
- Cada movimiento `E` (egreso) resta del saldo y se muestra en la columna de
  egreso; cada `I` (ingreso) suma y se muestra en la de ingreso.
- En la grilla se ven fecha, detalle, proveedor, ingreso/egreso y saldo. Los
  egresos de `Cancelacion de Ticket` muestran los números de ticket en el detalle;
  los ingresos muestran el importe de la retención.
- La columna `carga` distingue los movimientos automáticos (`A`, fondo blanco) de
  los manuales (`M`, fondo amarillo).

Es la pantalla que permite ver el efecto de la operación, pero **no** el vínculo
pagaré→ticket: el detalle del egreso solo tiene tickets.

---

## 6. Qué significa para FEMAG Desktop

| Hallazgo del legacy | Consecuencia en FEMAG Desktop |
|---|---|
| La compensación pagaré↔ticket **existe** y la hace el operador | La operación no hay que inventarla: hay que reproducirla con rastro |
| El operador decide cuánto aplicar de cada pagaré; puede ser 0 o parcial | La pantalla nueva (#1037) deja elegir los importes; no aplica nada que el operador no haya indicado |
| El legacy no guarda qué pagaré se aplicó a qué ticket | FEMAG resuelve el vínculo **FIFO** (decisión del issue #1037) al registrar la aplicación, para poder auditarla |
| El ticket se paga entero; el pagaré admite parciales | Se mantiene: no hay pago parcial de ticket, sí aplicación parcial de pagaré |
| El `Descuento aplicado` es una retención, no la compensación | Sigue siendo una operación separada (#1006) |
| El re-precio de los tickets del día es una función del legacy | Queda **fuera de alcance** de #1037: el precio del ticket pertenece al flujo de tickets, no a la cancelación |
| `producto_proveedor` está vacía en el corte del 08/12/2026 | No hay precios por productor para importar: el re-precio no aporta datos hoy |

El modelo de compensación con rastro ya está definido en
[`2026-12-02-anticipos-y-compensacion-productores-design.md`](../superpowers/specs/2026-12-02-anticipos-y-compensacion-productores-design.md)
(#1005). La pantalla que reproduce este formulario, con la decisión FIFO, es
**#1037**.

---

## 7. Correcciones que deja este documento

| Afirmación anterior | Lo que muestra el EXE |
|---|---|
| “La compensación hay que crearla: en el legacy no existe” | Existe, en `Cancelacion de Ticket` |
| “Los pagarés se consumen a mano en la pantalla `Documentos`” | Se aplican en `Cancelacion de Ticket`, con la columna `A Saldar` |
| “La compensación es una operación distinta que el legacy no tiene” | La operación existe; lo que no existe es el **vínculo** pagaré→ticket |
| “La compensación no existe en el legacy” (auditoría) | El legacy la hace, pero no deja rastro de la imputación |
| “El `Descuento aplicado` es la compensación” | Se mantiene la corrección: es una **retención** sobre el pago |

Las correcciones están aplicadas en
[`2026-12-02-auditoria-anticipos-legacy-vfp.md`](2026-12-02-auditoria-anticipos-legacy-vfp.md)
y en [`docs/BASES_LEGACY.md`](../BASES_LEGACY.md).

---

## 8. Límites de esta reconstrucción

1. **El fuente no está disponible.** La reconstrucción sale del texto de los
   métodos y las propiedades guardadas en el EXE; no se pudo leer el `.scx` local
   porque está corrupto.
2. **El formulario no se ejecutó.** El EXE sano no se corrió: la lógica se leyó del
   binario. Las consultas y los `UPDATE` son los del formulario, pero no hay una
   prueba de ejecución contra una base viva en este documento.
3. **`producto_proveedor` está vacía** en el dump del 08/12/2026: el camino de
   precio por productor no se pudo observar con datos.
4. **El vínculo pagaré→ticket no se puede reconstruir.** El formulario nunca lo
   guardó. Los 86.377.796,75 ARS de anticipos ya consumidos siguen sin imputación
   histórica.
5. **Los 5 tickets con `0 < SALDO < importe`** que detectó la auditoría **no** se
   explican por este formulario: cuando un ticket tiene `pagos > 0`, el `Aceptar`
   lo deja en `saldo = 0`. Esos casos siguen abiertos.

---

## 9. Referencias

- Auditoría de anticipos del legacy: [`2026-12-02-auditoria-anticipos-legacy-vfp.md`](2026-12-02-auditoria-anticipos-legacy-vfp.md)
- Bases legacy y cuenta de proveedores: [`docs/BASES_LEGACY.md`](../BASES_LEGACY.md)
- Diseño de anticipos, compensación y retenciones: [`2026-12-02-anticipos-y-compensacion-productores-design.md`](../superpowers/specs/2026-12-02-anticipos-y-compensacion-productores-design.md)
- Issue de la auditoría: **#1007**
- Issue de la pantalla de cancelación en FEMAG: **#1037**
