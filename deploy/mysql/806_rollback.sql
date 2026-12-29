-- Rollback de las vistas MySQL 8 de lectura gerencial (#806).
-- Antes de revertir, revocar permisos nuevos y guardar SHOW CREATE VIEW original.
-- Conservar mcp_tablero y restaurar su definicion previa desde el respaldo.
DROP VIEW IF EXISTS femag_web.mcp_cartera_diaria;
DROP VIEW IF EXISTS femag_web.mcp_alertas_comerciales;
DROP VIEW IF EXISTS femag_web.mcp_recompra_producto;
DROP VIEW IF EXISTS femag_web.mcp_resumen_diario;

DROP VIEW IF EXISTS `femag_web`.`mcp_estado_sincronizacion`;
DROP VIEW IF EXISTS `femag_web`.`mcp_top_productos`;
DROP VIEW IF EXISTS `femag_web`.`mcp_top_clientes`;
DROP VIEW IF EXISTS `femag_web`.`mcp_evolucion_mensual`;
DROP VIEW IF EXISTS `femag_web`.`mcp_recompra_clientes`;
DROP VIEW IF EXISTS `femag_web`.`mcp_ordenes_productos`;
DROP VIEW IF EXISTS `femag_web`.`mcp_ordenes`;
DROP VIEW IF EXISTS `femag_web`.`mcp_tablero_actual`;
