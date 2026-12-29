-- Solo para un lector gerencial exclusivo ya autorizado. Aplicar tras validar las vistas.
GRANT SELECT ON femag_web.mcp_alertas_comerciales TO 'mcp_femag_reader'@'%';
GRANT SELECT ON femag_web.mcp_tablero TO 'mcp_femag_reader'@'%';
GRANT SELECT ON femag_web.mcp_tablero_actual TO 'mcp_femag_reader'@'%';
GRANT SELECT ON femag_web.mcp_ordenes TO 'mcp_femag_reader'@'%';
GRANT SELECT ON femag_web.mcp_ordenes_productos TO 'mcp_femag_reader'@'%';
GRANT SELECT ON femag_web.mcp_recompra_clientes TO 'mcp_femag_reader'@'%';
GRANT SELECT ON femag_web.mcp_evolucion_mensual TO 'mcp_femag_reader'@'%';
GRANT SELECT ON femag_web.mcp_top_clientes TO 'mcp_femag_reader'@'%';
GRANT SELECT ON femag_web.mcp_top_productos TO 'mcp_femag_reader'@'%';
GRANT SELECT ON femag_web.mcp_estado_sincronizacion TO 'mcp_femag_reader'@'%';
GRANT SELECT ON femag_web.mcp_resumen_diario TO 'mcp_femag_reader'@'%';
GRANT SELECT ON femag_web.mcp_cartera_diaria TO 'mcp_femag_reader'@'%';
GRANT SELECT ON femag_web.mcp_recompra_producto TO 'mcp_femag_reader'@'%';
