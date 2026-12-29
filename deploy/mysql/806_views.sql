-- FEMAG Web - Vistas MySQL 8 de lectura para el tablero gerencial (#806).
--
-- Requisitos previos:
--   * Base `femag_web` con la tabla `syncprojection` de FEMAG Sync.
--   * La cuenta `mcp_femag_view`@`localhost` ya debe existir y tener permiso
--     de lectura sobre las columnas necesarias de `femag_web`.`syncprojection`.
-- Este script NO crea cuentas ni asigna permisos: las vistas se ejecutan con
-- SQL SECURITY DEFINER para que el lector solo necesite lectura sobre las
-- vistas y nunca acceda directamente a `syncprojection`.
--
-- Privacidad: solo se exponen agregados gerenciales y campos operativos
-- minimos. No se exponen datos de contacto, ubicacion detallada ni secretos.
-- Idempotente: se puede ejecutar varias veces (CREATE OR REPLACE VIEW).

-- Serie historica de snapshots gerenciales por periodo.
-- Excluye `latest` porque duplica el ultimo mes ya guardado como `period:*`.
CREATE OR REPLACE DEFINER=`mcp_femag_view`@`localhost` SQL SECURITY DEFINER VIEW `femag_web`.`mcp_tablero` AS
SELECT
  COALESCE(sp.`source_updated_at`, sp.`published_at`) AS `actualizado`,
  DATE(JSON_UNQUOTE(JSON_EXTRACT(sp.`payload`, '$.period.start'))) AS `desde`,
  DATE(JSON_UNQUOTE(JSON_EXTRACT(sp.`payload`, '$.period.end'))) AS `hasta`,
  JSON_UNQUOTE(JSON_EXTRACT(sp.`payload`, '$.currency')) AS `moneda`,
  CAST(JSON_UNQUOTE(JSON_EXTRACT(sp.`payload`, '$.kpis.valued_dispatches.current')) AS DECIMAL(18, 2)) AS `despachos_valorizados`,
  CAST(JSON_UNQUOTE(JSON_EXTRACT(sp.`payload`, '$.kpis.tonnes.current')) AS DECIMAL(18, 3)) AS `toneladas`,
  CAST(JSON_UNQUOTE(JSON_EXTRACT(sp.`payload`, '$.kpis.orders.current')) AS SIGNED) AS `ordenes`,
  CAST(JSON_UNQUOTE(JSON_EXTRACT(sp.`payload`, '$.kpis.average_ticket.current')) AS DECIMAL(18, 2)) AS `ticket_promedio`
FROM `femag_web`.`syncprojection` AS sp
WHERE sp.`resource_type` = 'managerial_dashboard'
  AND sp.`resource_uid` LIKE 'period:%'
  AND sp.`resource_uid` <> 'latest';

-- Ultimo corte gerencial publicado (`resource_uid = 'latest'`).
CREATE OR REPLACE DEFINER=`mcp_femag_view`@`localhost` SQL SECURITY DEFINER VIEW `femag_web`.`mcp_tablero_actual` AS
SELECT
  COALESCE(sp.`source_updated_at`, sp.`published_at`) AS `actualizado`,
  DATE(JSON_UNQUOTE(JSON_EXTRACT(sp.`payload`, '$.period.start'))) AS `desde`,
  DATE(JSON_UNQUOTE(JSON_EXTRACT(sp.`payload`, '$.period.end'))) AS `hasta`,
  JSON_UNQUOTE(JSON_EXTRACT(sp.`payload`, '$.currency')) AS `moneda`,
  CAST(JSON_UNQUOTE(JSON_EXTRACT(sp.`payload`, '$.kpis.valued_dispatches.current')) AS DECIMAL(18, 2)) AS `despachos_valorizados`,
  CAST(JSON_UNQUOTE(JSON_EXTRACT(sp.`payload`, '$.kpis.tonnes.current')) AS DECIMAL(18, 3)) AS `toneladas`,
  CAST(JSON_UNQUOTE(JSON_EXTRACT(sp.`payload`, '$.kpis.orders.current')) AS SIGNED) AS `ordenes`,
  CAST(JSON_UNQUOTE(JSON_EXTRACT(sp.`payload`, '$.kpis.average_ticket.current')) AS DECIMAL(18, 2)) AS `ticket_promedio`
FROM `femag_web`.`syncprojection` AS sp
WHERE sp.`resource_type` = 'managerial_dashboard'
  AND sp.`resource_uid` = 'latest';

-- Ordenes sincronizadas desde fabrica (cabecera sin datos sensibles).
CREATE OR REPLACE DEFINER=`mcp_femag_view`@`localhost` SQL SECURITY DEFINER VIEW `femag_web`.`mcp_ordenes` AS
SELECT
  jt.`order_uid`,
  jt.`order_number`,
  jt.`status`,
  jt.`version`,
  jt.`order_date`,
  jt.`updated_at`,
  jt.`cancelled_at`,
  jt.`client_uid`,
  jt.`client_name`,
  jt.`destination_city`
FROM `femag_web`.`syncprojection` AS sp
JOIN JSON_TABLE(
  sp.`payload`, '$'
  COLUMNS (
    `order_uid` VARCHAR(36) PATH '$.order_uid',
    `order_number` INT PATH '$.order_number',
    `status` VARCHAR(32) PATH '$.status',
    `version` INT PATH '$.version',
    `order_date` DATE PATH '$.order_date',
    `updated_at` VARCHAR(32) PATH '$.updated_at',
    `cancelled_at` VARCHAR(32) PATH '$.cancelled_at',
    `client_uid` VARCHAR(36) PATH '$.client.client_uid',
    `client_name` VARCHAR(255) PATH '$.client.name',
    `destination_city` VARCHAR(120) PATH '$.destination.city'
  )
) AS jt
WHERE sp.`resource_type` = 'order';

-- Renglones de producto por orden (sin datos sensibles de contacto).
CREATE OR REPLACE DEFINER=`mcp_femag_view`@`localhost` SQL SECURITY DEFINER VIEW `femag_web`.`mcp_ordenes_productos` AS
SELECT
  jt.`order_uid`,
  jt.`order_number`,
  jt.`status`,
  jt.`order_date`,
  jt.`client_uid`,
  jt.`client_name`,
  jt.`line_uid`,
  jt.`product_name`,
  jt.`quantity`,
  jt.`unit`,
  jt.`lote`,
  jt.`fecha_elaboracion`
FROM `femag_web`.`syncprojection` AS sp
JOIN JSON_TABLE(
  sp.`payload`, '$'
  COLUMNS (
    `order_uid` VARCHAR(36) PATH '$.order_uid',
    `order_number` INT PATH '$.order_number',
    `status` VARCHAR(32) PATH '$.status',
    `order_date` DATE PATH '$.order_date',
    `client_uid` VARCHAR(36) PATH '$.client.client_uid',
    `client_name` VARCHAR(255) PATH '$.client.name',
    NESTED PATH '$.lines[*]' COLUMNS (
      `line_uid` VARCHAR(36) PATH '$.line_uid',
      `product_name` VARCHAR(255) PATH '$.product_name',
      `quantity` DECIMAL(18, 3) PATH '$.quantity',
      `unit` VARCHAR(20) PATH '$.unit',
      `lote` VARCHAR(255) PATH '$.lote',
      `fecha_elaboracion` DATE PATH '$.fecha_elaboracion'
    )
  )
) AS jt
WHERE sp.`resource_type` = 'order' AND jt.line_uid IS NOT NULL;

-- Recompra por cliente, serie historica de cortes mensuales.
-- Usa solo cortes `period:*` para no duplicar el ultimo mes con `latest`.
CREATE OR REPLACE DEFINER=`mcp_femag_view`@`localhost` SQL SECURITY DEFINER VIEW `femag_web`.`mcp_recompra_clientes` AS
SELECT
  DATE(JSON_UNQUOTE(JSON_EXTRACT(sp.`payload`, '$.period.start'))) AS `desde`,
  DATE(JSON_UNQUOTE(JSON_EXTRACT(sp.`payload`, '$.period.end'))) AS `hasta`,
  jt.`client_name`,
  jt.`salesperson_name`,
  jt.`previous_last_date`,
  jt.`current_last_date`,
  jt.`previous_tonnes`,
  jt.`current_tonnes`,
  jt.`diff_tonnes`,
  jt.`variation_percent`,
  jt.`previous_total`,
  jt.`current_total`,
  jt.`status`
FROM `femag_web`.`syncprojection` AS sp
JOIN JSON_TABLE(
  sp.`payload`, '$.rows[*]'
  COLUMNS (
    `client_name` VARCHAR(255) PATH '$.client_name',
    `salesperson_name` VARCHAR(255) PATH '$.salesperson_name',
    `previous_last_date` VARCHAR(64) PATH '$.previous_last_date',
    `current_last_date` VARCHAR(64) PATH '$.current_last_date',
    `previous_tonnes` DECIMAL(18, 3) PATH '$.previous_tonnes',
    `current_tonnes` DECIMAL(18, 3) PATH '$.current_tonnes',
    `diff_tonnes` DECIMAL(18, 3) PATH '$.diff_tonnes',
    `variation_percent` DECIMAL(12, 2) PATH '$.variation_percent',
    `previous_total` DECIMAL(18, 2) PATH '$.previous_total',
    `current_total` DECIMAL(18, 2) PATH '$.current_total',
    `status` VARCHAR(32) PATH '$.status'
  )
) AS jt
WHERE sp.`resource_type` = 'managerial_repurchase'
  AND sp.`resource_uid` LIKE 'period:%'
  AND sp.`resource_uid` <> 'latest';

-- Evolucion mensual del tablero actual (`latest`).
CREATE OR REPLACE DEFINER=`mcp_femag_view`@`localhost` SQL SECURITY DEFINER VIEW `femag_web`.`mcp_evolucion_mensual` AS
SELECT
  jt.`period`,
  jt.`label`,
  jt.`total`,
  jt.`tonnes`,
  jt.`orders`,
  jt.`partial`
FROM `femag_web`.`syncprojection` AS sp
JOIN JSON_TABLE(
  sp.`payload`, '$.monthly_evolution[*]'
  COLUMNS (
    `period` VARCHAR(7) PATH '$.period',
    `label` VARCHAR(20) PATH '$.label',
    `total` DECIMAL(18, 2) PATH '$.total',
    `tonnes` DECIMAL(18, 3) PATH '$.tonnes',
    `orders` INT PATH '$.orders',
    `partial` BOOLEAN PATH '$.partial'
  )
) AS jt
WHERE sp.`resource_type` = 'managerial_dashboard'
  AND sp.`resource_uid` = 'latest';

-- Top de clientes del tablero actual (`latest`).
CREATE OR REPLACE DEFINER=`mcp_femag_view`@`localhost` SQL SECURITY DEFINER VIEW `femag_web`.`mcp_top_clientes` AS
SELECT
  jt.`name`,
  jt.`total`,
  jt.`tonnes`,
  jt.`previous_total`,
  jt.`previous_tonnes`,
  jt.`variation_percent`
FROM `femag_web`.`syncprojection` AS sp
JOIN JSON_TABLE(
  sp.`payload`, '$.top_clients[*]'
  COLUMNS (
    `name` VARCHAR(255) PATH '$.name',
    `total` DECIMAL(18, 2) PATH '$.total',
    `tonnes` DECIMAL(18, 3) PATH '$.tonnes',
    `previous_total` DECIMAL(18, 2) PATH '$.previous_total',
    `previous_tonnes` DECIMAL(18, 3) PATH '$.previous_tonnes',
    `variation_percent` DECIMAL(12, 2) PATH '$.variation_percent'
  )
) AS jt
WHERE sp.`resource_type` = 'managerial_dashboard'
  AND sp.`resource_uid` = 'latest';

-- Top de productos del tablero actual (`latest`).
CREATE OR REPLACE DEFINER=`mcp_femag_view`@`localhost` SQL SECURITY DEFINER VIEW `femag_web`.`mcp_top_productos` AS
SELECT
  jt.`name`,
  jt.`total`,
  jt.`tonnes`,
  jt.`previous_total`,
  jt.`previous_tonnes`,
  jt.`variation_percent`
FROM `femag_web`.`syncprojection` AS sp
JOIN JSON_TABLE(
  sp.`payload`, '$.top_products[*]'
  COLUMNS (
    `name` VARCHAR(255) PATH '$.name',
    `total` DECIMAL(18, 2) PATH '$.total',
    `tonnes` DECIMAL(18, 3) PATH '$.tonnes',
    `previous_total` DECIMAL(18, 2) PATH '$.previous_total',
    `previous_tonnes` DECIMAL(18, 3) PATH '$.previous_tonnes',
    `variation_percent` DECIMAL(12, 2) PATH '$.variation_percent'
  )
) AS jt
WHERE sp.`resource_type` = 'managerial_dashboard'
  AND sp.`resource_uid` = 'latest';

-- Estado de frescura y volumen de proyecciones sincronizadas.
CREATE OR REPLACE DEFINER=`mcp_femag_view`@`localhost` SQL SECURITY DEFINER VIEW `femag_web`.`mcp_estado_sincronizacion` AS
SELECT
  sp.`resource_type` AS `recurso`,
  COUNT(*) AS `registros`,
  MAX(sp.source_updated_at) AS actualizado_utc,
  CASE WHEN MAX(sp.source_updated_at) IS NULL THEN 'sin fecha'
       WHEN MAX(sp.source_updated_at) < UTC_TIMESTAMP() - INTERVAL 60 MINUTE THEN 'atrasado'
       ELSE 'vigente' END AS estado
FROM `femag_web`.`syncprojection` AS sp
WHERE sp.`resource_type` IN ('managerial_dashboard', 'managerial_repurchase', 'managerial_daily')
  AND sp.resource_uid <> 'latest'
GROUP BY sp.`resource_type`
UNION ALL
SELECT 'order', (SELECT COUNT(*) FROM femag_web.syncprojection WHERE resource_type = 'order'),
       MAX(last_synced_at),
       CASE WHEN MAX(last_synced_at) IS NULL THEN 'sin fecha'
            WHEN MAX(last_synced_at) < UTC_TIMESTAMP() - INTERVAL 10 MINUTE THEN 'atrasado'
            ELSE 'vigente' END
FROM femag_web.synccursor WHERE stream = 'factory';
