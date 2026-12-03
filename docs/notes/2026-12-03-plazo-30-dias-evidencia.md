# Evidencia · Plazo de pago 30 días y vencimiento de presupuestos

- **Fecha:** 2026-12-03 (UTC)
- **Base:** `femag_desktop` (MySQL/MariaDB)
- **Issue:** [#1027](https://github.com/oscarvogel/femag_desktop/issues/1027)
- **Origen:** pedido operativo ejecutado por el operador contra la base real.
- **Nota de validación:** la MySQL de planta no responde desde la máquina de desarrollo (`127.0.0.1:3308` rechaza la conexión). Los resultados son los devueltos por el cliente SQL del operador sobre la base `femag_desktop`.

## 1. Clientes a 30 días

`client.dias_plazo_pago` es un entero: `0` = contado, `30` = treinta días.

```sql
UPDATE `client`
SET dias_plazo_pago = 30,
    updated_at = NOW()
WHERE dias_plazo_pago IS NULL
   OR dias_plazo_pago <> 30;
```

Los movimientos ya emitidos conservan su fecha de vencimiento original; el plazo nuevo aplica a los movimientos que se generen desde el cambio.

## 2. Vencimiento de presupuestos emitidos

El presupuesto (`budget`) **no tiene columna de vencimiento**. La fecha vive en la cuenta corriente, en `clientaccountmovement.due_date`, vinculada por `budget_id`.

Se usó `budget.issue_date + 30 días` para los movimientos con presupuesto vinculado y `movement_date + 30 días` para los históricos sin `budget_id`.

```sql
START TRANSACTION;

UPDATE `clientaccountmovement`
SET `due_date` = (
        SELECT DATE_ADD(b.`issue_date`, INTERVAL 30 DAY)
        FROM `budget` b
        WHERE b.`id` = `clientaccountmovement`.`budget_id`
    ),
    `updated_at` = NOW()
WHERE `budget_id` IS NOT NULL
  AND `is_reversal` = 0
  AND `movement_type` IN ('load_order_documental',
                          'load_order_documental_deferred',
                          'budget_manual')
  AND `due_date` <> (
        SELECT DATE_ADD(b.`issue_date`, INTERVAL 30 DAY)
        FROM `budget` b
        WHERE b.`id` = `clientaccountmovement`.`budget_id`
    );

UPDATE `clientaccountmovement`
SET `due_date` = DATE_ADD(`movement_date`, INTERVAL 30 DAY),
    `updated_at` = NOW()
WHERE `budget_id` IS NULL
  AND `is_reversal` = 0
  AND `movement_type` IN ('load_order_documental',
                          'load_order_documental_deferred',
                          'budget_manual')
  AND `movement_date` IS NOT NULL
  AND (`due_date` IS NULL
       OR `due_date` <> DATE_ADD(`movement_date`, INTERVAL 30 DAY));

COMMIT;
```

## 3. Resultados verificados

Consulta de verificación:

```sql
SELECT
    SUM(DATEDIFF(m.due_date, COALESCE(b.issue_date, m.movement_date)) = 30)  AS a_30_dias,
    SUM(DATEDIFF(m.due_date, COALESCE(b.issue_date, m.movement_date)) <> 30) AS pendientes
FROM `clientaccountmovement` m
LEFT JOIN `budget` b ON b.id = m.budget_id
WHERE m.is_reversal = 0
  AND m.movement_type IN ('load_order_documental',
                          'load_order_documental_deferred',
                          'budget_manual');
```

| Métrica | Valor |
| --- | --- |
| Candidatos | 586 |
| Movimientos a 30 días | 586 |
| Pendientes | 0 |
| Vencimiento mínimo | 2026-10-01 |
| Vencimiento máximo | 2027-01-02 |

Distribución de los 586 movimientos normalizados:

| Tipo | Total | Con `budget_id` |
| --- | ---: | ---: |
| `load_order_documental` | 537 | 433 |
| `budget_manual` | 39 | 39 |
| `load_order_documental_deferred` | 10 | 10 |

Los 104 movimientos `load_order_documental` sin `budget_id` son históricos y se normalizaron con `movement_date`.

## 4. Observaciones

- `ROW_COUNT()` devolvió `0` aunque el `UPDATE` había cambiado las 586 filas. La verificación se hizo por datos (`a_30_dias` / `pendientes`), no por `ROW_COUNT()`.
- Presupuestos sin movimiento en cuenta corriente no tienen vencimiento que actualizar; se generan al emitir la orden.
- El `UPDATE` directo por SQL **no genera registros en la auditoría de la aplicación**. La evidencia de este documento y el respaldo previo de las tablas son el registro de la operación.
- No se modificaron modelos, migraciones, remitos, F150 ni la importación legacy.
