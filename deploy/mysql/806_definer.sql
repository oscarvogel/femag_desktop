-- Ejecutar antes de instalar vistas. Cuenta local bloqueada preexistente.
GRANT SELECT (resource_uid, resource_type, source_updated_at, published_at, payload)
ON femag_web.syncprojection TO 'mcp_femag_view'@'localhost';
GRANT SELECT (stream, last_synced_at)
ON femag_web.synccursor TO 'mcp_femag_view'@'localhost';
