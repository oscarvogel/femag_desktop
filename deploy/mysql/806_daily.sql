CREATE OR REPLACE DEFINER=`mcp_femag_view`@`localhost` SQL SECURITY DEFINER VIEW `femag_web`.mcp_resumen_diario AS
SELECT sp.source_updated_at AS actualizado_utc, sp.published_at AS recibido_utc, jt.*
FROM femag_web.syncprojection AS sp
JOIN JSON_TABLE(
  sp.payload, '$' COLUMNS (
    fecha DATE PATH '$.as_of',
    moneda VARCHAR(3) PATH '$.currency',
    desde DATE PATH '$.period.start',
    anterior_desde DATE PATH '$.previous_period.start',
    anterior_hasta DATE PATH '$.previous_period.end',
    despachos_hoy DECIMAL(22,3) PATH '$.today.valued_dispatches',
    toneladas_hoy DECIMAL(22,3) PATH '$.today.tonnes',
    ordenes_hoy BIGINT PATH '$.today.orders',
    ticket_hoy DECIMAL(22,3) PATH '$.today.average_ticket',
    despachos_mes DECIMAL(22,3) PATH '$.month.valued_dispatches',
    toneladas_mes DECIMAL(22,3) PATH '$.month.tonnes',
    ordenes_mes BIGINT PATH '$.month.orders',
    ticket_mes DECIMAL(22,3) PATH '$.month.average_ticket',
    despachos_anterior DECIMAL(22,3) PATH '$.previous_month.valued_dispatches',
    toneladas_anterior DECIMAL(22,3) PATH '$.previous_month.tonnes',
    ordenes_anterior BIGINT PATH '$.previous_month.orders',
    ticket_anterior DECIMAL(22,3) PATH '$.previous_month.average_ticket',
    saldo DECIMAL(22,3) PATH '$.risk.balance',
    vencido DECIMAL(22,3) PATH '$.risk.overdue',
    proximos_7_dias DECIMAL(22,3) PATH '$.risk.due_7'
  )
) AS jt
WHERE sp.resource_type = 'managerial_daily';

CREATE OR REPLACE DEFINER=`mcp_femag_view`@`localhost` SQL SECURITY DEFINER VIEW femag_web.mcp_alertas_comerciales AS
SELECT sp.source_updated_at AS actualizado_utc, DATE(sp.resource_uid) AS fecha, jt.*
FROM femag_web.syncprojection AS sp
JOIN JSON_TABLE(sp.payload, '$.alerts[*]' COLUMNS (
  producto_id BIGINT PATH '$.product_id',
  producto VARCHAR(255) PATH '$.product_name',
  variacion_pct DECIMAL(18,3) PATH '$.variation_percent',
  clientes_sin_recompra INT PATH '$.lost_count',
  toneladas_referencia DECIMAL(22,3) PATH '$.lost_tonnes',
  mayor_oportunidad VARCHAR(255) PATH '$.top_client_name',
  toneladas_oportunidad DECIMAL(22,3) PATH '$.top_client_tonnes'
)) AS jt
WHERE sp.resource_type = 'managerial_daily';

CREATE OR REPLACE DEFINER=`mcp_femag_view`@`localhost` SQL SECURITY DEFINER VIEW `femag_web`.mcp_cartera_diaria AS
SELECT sp.source_updated_at AS actualizado_utc, jt.*
FROM femag_web.syncprojection AS sp
JOIN JSON_TABLE(
  sp.payload, '$' COLUMNS (
    fecha DATE PATH '$.as_of',
    NESTED PATH '$.rows[*]' COLUMNS (
      cliente_id BIGINT PATH '$.client_id',
      cliente VARCHAR(255) PATH '$.client_name',
      saldo DECIMAL(22,3) PATH '$.balance',
      vencido DECIMAL(22,3) PATH '$.overdue',
      proximos_7_dias DECIMAL(22,3) PATH '$.due_7',
      atraso_maximo INT PATH '$.max_days_overdue'
    )
  )
) AS jt
WHERE sp.resource_type = 'managerial_daily_risk' AND jt.cliente_id IS NOT NULL;

CREATE OR REPLACE DEFINER=`mcp_femag_view`@`localhost` SQL SECURITY DEFINER VIEW `femag_web`.mcp_recompra_producto AS
SELECT sp.source_updated_at AS actualizado_utc, jt.*
FROM femag_web.syncprojection AS sp
JOIN JSON_TABLE(
  sp.payload, '$' COLUMNS (
    fecha DATE PATH '$.as_of',
    NESTED PATH '$.rows[*]' COLUMNS (
      cliente_id BIGINT PATH '$.client_id',
      cliente VARCHAR(255) PATH '$.client_name',
      producto_id BIGINT PATH '$.product_id',
      producto VARCHAR(255) PATH '$.product_name',
      kilos_anteriores DECIMAL(22,3) PATH '$.previous_kilos',
      kilos_actuales DECIMAL(22,3) PATH '$.current_kilos',
      importe_anterior DECIMAL(22,3) PATH '$.previous_total',
      importe_actual DECIMAL(22,3) PATH '$.current_total',
      estado VARCHAR(40) PATH '$.status'
    )
  )
) AS jt
WHERE sp.resource_type = 'managerial_daily_products' AND jt.cliente_id IS NOT NULL;
