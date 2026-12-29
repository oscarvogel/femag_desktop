# Gerencia web y MCP · #806

Esta instalación sirve a una empresa. El agente de planta publica por HTTPS en la API existente y la API conserva cortes en syncprojection. Las vistas MySQL de la base web alimentan al lector gerencial de AskDBA. No hay conexiones entrantes a planta, procesos nuevos ni migraciones. El flujo de órdenes y el envío diario de mensajes siguen siendo independientes.

## Contrato v1.0

POST /api/sync/v1/snapshots/managerial-daily con el token de máquina de FEMAG Sync. Desactivado por defecto en ambos extremos. El agente ejecuta este paso en --sync cada 30 minutos como mínimo desde la última aceptación. --managerial fuerza la publicación junto con los informes existentes. Nunca ejecuta envíos. No activar este recurso en instalaciones que compartan esquema o credenciales entre empresas.

El cuerpo JSON solo admite los campos validados en webapp/managerial_daily_service.py. Contrato de referencia en tests/test_806_daily_publisher.py.

| Campo | Definición |
|---|---|
| schema_version, snapshot_id, generated_at | 1.0, UUID y fecha de generación ISO 8601 UTC |
| as_of, currency | Fecha de negocio local YYYY-MM-DD y moneda de tres letras |
| period, previous_period | Inicio y fin inclusivos (start y end) del mes hasta as_of y su comparable según ReportPeriod |
| today, month, previous_month | valued_dispatches, tonnes, orders y average_ticket del día, acumulado y comparable anterior |
| risk | balance, overdue y due_7 de ManagerialAccountRiskService |
| clients | Una fila por client_id con client_name, los tres saldos y max_days_overdue |
| products | Una fila por client_id y product_id con nombres, kilos e importes anteriores y actuales y estado de recompra |
| alerts | Hasta tres alertas de commercial_followup, con variación de toneladas, clientes sin recompra y mayor oportunidad |

La cabecera usa la fecha como clave. Los detalles se guardan en bloques de diez filas para respetar TEXT. La escritura es atómica y la clave única impide dos cabeceras por día. Cada publicación posterior del mismo día sustituye la anterior. No equivale a archivar el mensaje exacto enviado a las 20 h. No se reconstruyen cortes anteriores al alta. Día sin envío y día con importe cero son distintos.

Una respuesta accepted=true confirma el guardado o un reintento del mismo identificador. Una versión anterior recibe accepted=false, stale=true. El cursor factory_managerial_daily avanza solo ante aceptación. Una falla de publicación gerencial en --sync identifica el flujo en failed_streams y devuelve código 1. La tarea siguiente vuelve a intentar lo que esté vencido. Si se pierde la conexión durante todo un día no se inventa ese cierre.

## Catálogo del MCP

| Vista | Una fila representa | Uso y límites |
|---|---|---|
| mcp_tablero | Mes, sin latest | Comparar meses. El último puede ser parcial. |
| mcp_tablero_actual | Última proyección | No sumar con la serie mensual. |
| mcp_evolucion_mensual | Mes dentro del último informe | Ver partial antes de comparar. |
| mcp_top_clientes, mcp_top_productos | Integrante de un ranking | Hasta cinco por lista, no representan el total. |
| mcp_ordenes, mcp_ordenes_productos | Orden o renglón | Vincular por order_uid. Separar estados y unidades. No equivalen a ventas. |
| mcp_recompra_clientes | Cliente en corte mensual | Comparación histórica. No unir por nombre, el origen v1 no entrega ID de cliente. |
| mcp_estado_sincronizacion | Flujo con datos | UTC. Umbral de 10 minutos para órdenes según cursor y 60 para gerencia según generación. Si falta un flujo no se puede afirmar vigencia. |
| mcp_resumen_diario | Día local | Día, acumulado y período anterior. Muestra generación y recepción UTC. No sumar acumulados entre días. |
| mcp_cartera_diaria | Cliente y día | Saldos a la fecha. No sumar distintos días. |
| mcp_recompra_producto | Producto, cliente y día | Kilos e importes de períodos comparables. |
| mcp_alertas_comerciales | Producto alertado por día | Comparar umbrales de recompra entre agente y programa gerencial. |

En consultas combinadas filtrar la misma fecha y actualizado_utc del resumen y su detalle. Para períodos sin corte, responder sin información disponible. La hora de recepción no sustituye a la fecha de origen. La disponibilidad del tablero no demuestra que la cartera esté vigente.

## Despliegue controlado

1. Revisar empresa, alcance de gerencia y permisos. Guardar SHOW CREATE VIEW de mcp_tablero y los permisos previos del definidor y lector. Comprobar que el esquema sea el previsto y que no existan vistas homónimas ajenas. DDL de MySQL no revierte como una transacción.
2. Probar en MySQL 8 aislado con python scripts/smoke_806_mysql.py o agregar --wsl si Docker corre allí. Usa mysql:8.4 local, sin puertos ni datos de la organización.
3. En deploy/mysql adaptar los identificadores al entorno. Usar las cuentas ya existentes, definidor local bloqueado y lector sin acceso a tablas. Ejecutar 806_definer.sql y 806_views.sql en la web. Validar un mes por período y coincidencia con el portal. Autorizar únicamente las vistas aprobadas de la primera etapa.
4. Desplegar receptor web compatible, habilitar FEMAG_SYNC_MANAGERIAL_DAILY=1 en la web y aplicar 806_daily.sql. Actualizar el agente existente y habilitar la misma variable en su sync.env. Verificar permisos locales de lectura para informes y cursores. Mantener la programación actual y revisar la duración del ciclo. Sin cambios en la tarea de WhatsApp.
5. Comparar un mismo corte con Desktop, incluidos saldos, vencimientos a siete días, cierre de mes, anulaciones y ausencia de despachos. Validar por separado nombre y monto del principal vencido. No aceptar divergencias fuera del redondeo de presentación. Verificar que no se registren datos de clientes en logs.
6. 806_reader.sql contiene la lista máxima para gerencia. Aplicar solo los GRANT autorizados. El lector de AskDBA es una credencial técnica, no hereda perfiles PyQt. No compartirlo con operadores. Comprobar desde MCP conteos, última fecha, rechazo de acceso directo a tablas y auditoría. Si no hay aislamiento de perfiles, no otorgar vistas sensibles.

**Reversión.** Desactivar primero la variable del agente y después la de la web. Revocar los permisos nuevos antes de retirar vistas, porque MySQL puede conservar privilegios por nombre. Aplicar 806_rollback.sql y restaurar la definición y permisos respaldados. Las proyecciones se conservan. No eliminar registros operativos.

**Agentic First.** Consulta R0 bajo la excepción externa de solo lectura autorizada para vistas. Los cálculos usan los servicios de Desktop. La nueva publicación no concede permisos de escritura al MCP ni incorpora SQL libre al escritorio. El detalle nominal queda reservado a gerencia. La paridad con datos locales se prueba en tests/test_806_daily_api.py. La conciliación en planta y la UI del resto del #806 se siguen por separado.
