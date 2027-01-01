# #1125 — Etapa 3: agente comercial en Windows (EXE de consola + tarea programada)

## Instalación y actualización desde #1151

El EXE de consola y la tarea programada usan la conexión compartida de la webapp
en C:\ProgramData\FEMAG\webapp.env. El instalador no crea un archivo de parámetros
del agente. El administrador MySQL se usa sólo durante init-schema para crear
las tablas propias. La tarea corre como SYSTEM cada cinco minutos. El log está
en C:\ProgramData\FEMAG\logs\commercial_agent.log.

1. Detener la versión anterior y verificar la base de la webapp y los permisos
   de lectura sobre los parámetros de FEMAG. No habilitar dos tareas en paralelo.
2. Instalar el escritorio y el agente de la misma versión. El instalador registra
   la tarea sin ejecutar un envío. Si la BD ya está configurada en pilot,
   ponerla en off antes de actualizar.
3. En Informes → Agente comercial → Configurar agente, cargar la instancia,
   URL HTTPS y clave de WhatsApp. Reingresar los parámetros previos. Las claves
   antiguas no se importan. Retirar el antiguo archivo del agente de forma segura
   al completar la transición.
4. Elegir el proveedor de conversación y el identificador exacto del modelo.
   OpenCode usa [modelos Chat Completions](https://opencode.ai/docs/console/models/)
   y la clave de OpenCode Console. Responses y Messages no son compatibles.
   La transcripción tiene proveedor y clave independientes.
5. Seleccionar clientes autorizados, marcar la consulta mensual, mantener
   aprobación manual y probar con dry_run. Ejecutar el comando run --dry-run
   para ver el texto. Antes del primer envío validar el descifrado en el servidor.
   El modo pilot requiere aprobación operativa previa. Con aprobación manual
   los borradores aprobados pasan a pendientes y salen en la próxima corrida
   que cumpla las restricciones. Para detener todo el ciclo usar Detener el agente.

## Seguridad y datos

El registro commercial_agent.settings.v1 de AppParameter guarda parámetros por
base de FEMAG. Los pilotos se leen de commercial_pilot_client. Sin configuración
los envíos y la planificación quedan apagados. El mecanismo de cifrado existente
de WhatsApp usa la contraseña de conexión MySQL. La carga de claves y la tarea
deben usar la misma contraseña. Si difieren o se rota, volver a cargarlas desde
una conexión compatible. No se muestran en la pantalla ni en la auditoría.
Al cambiar de proveedor o URL se debe reingresar la clave correspondiente.

## Planificación mensual

El ciclo evalúa los pilotos activos con WhatsApp válido. Se excluyen pedidos
pendientes de cualquier fecha y órdenes del mes sin anular, tanto por cabecera
como por destino. Se respetan bajas, pausas, cierres, escalamiento y agenda.
La primera corrida elegible prepara un texto fijo preguntando por el pedido de
compra del mes. Se usa la hora argentina. Una oportunidad única por cliente y mes
evita repetir la pregunta y permite descartar borradores vencidos. El envío
revalida cliente, teléfono, mes, piloto, pedido, horario y límites. Las respuestas
usan el modelo de conversación seleccionado. Nunca se crea una orden.

## Cobertura Agentic First

La pantalla y el job comparten servicios de configuración, conversación y outbox.
La consulta de estado es R0. La configuración R4 requiere permiso de modificación
de Pendientes, confirmación administrativa y auditoría. La escritura por lenguaje
natural queda como deuda de cobertura de #1125 hasta disponer del doble control
R4 en el orquestador. No exponer claves a los modelos.

## Verificación

Probar init-schema y agenda --days 1 con SQLite aislado, luego el ciclo con
gateway simulado. El build de consola usa installer/FEMAG_Commercial_Agent.spec
y el instalador installer/FEMAG_Commercial_Agent.iss. Verificar en planta los
permisos de MySQL, la tarea, la instancia y la aprobación antes de habilitar
contacto real.
