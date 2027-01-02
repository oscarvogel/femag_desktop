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

## Probar la conversación en FEMAG (#1153)

En Informes → Agente comercial, configurar la IA y dejar el envío apagado.
OpenCode usa la API por saldo. Para el ensayo interactivo de la integración
se puede marcar «Usar OpenCode Go en Probar conversación» y guardar en la BD.
El chat identifica FEMAG y mantiene una sesión por prueba. No cambia de plan
automáticamente. La suscripción [Go](https://opencode.ai/docs/go/) está orientada
a herramientas de desarrollo y no se aplica a campañas ni al job automático.

Buscar un cliente activo y seleccionar su fila en los resultados de búsqueda.
El botón Probar conversación funciona sin teléfono y sin dar de alta un piloto.

1. Revisar los productos de compras recientes y sus precios netos al abrir la prueba.
2. Leer la pregunta mensual y pulsar Simular envío al cliente. La apertura se
   puede ensayar aunque no correspondiera iniciar ese contacto en el ciclo real.
3. Escribir como comprador y pulsar Responder como cliente. Se consulta al
   modelo configurado con productos, precios e historial de esta sesión. Se
   omiten identificación personal, CUIT y teléfono del cliente. Evitar incluir
   datos personales al escribir. Se puede generar consumo de IA.
4. Revisar las señales y el borrador antes de continuar. Si se necesita una
   persona, la IA se pausa en el mismo chat del vendedor. Un pedido de baja
   termina la prueba sin consultar al modelo. Cerrar y volver a abrir para reiniciar.

El servicio CommercialTrial comparte el contexto, el texto de apertura, el
prompt y la validación del motor. Requiere ver y modificar Pendientes. La sesión
es transitoria y sólo se registra la métrica técnica de consumo cuando está
disponible. No escribe conversaciones, agenda, pedidos, pilotos ni outbox.

### WhatsApp de prueba real (#1155)

En la misma ventana se puede cargar un número de celular de prueba para que la
apertura y las respuestas del bot se envíen de verdad por WhatsApp desde la
línea del agente, usando el gateway y la instancia configurados en
Configurar agente → WhatsApp.

1. Escribir el celular con código de área (por ejemplo `5491153088679` o
   `+54 9 11 5308-8679`) y pulsar Probar por WhatsApp. Se exige un celular
   válido (`clasificar_canonico`, estado `ESTADO_CELULAR`) y no se precarga el
   teléfono del cliente seleccionado.
2. Confirmar en el diálogo, que muestra el número destino normalizado y advierte
   que se enviarán mensajes reales y que, si el número pertenece a un piloto, el
   agente automático del servidor también podría responderle.
3. Al iniciar se envía la apertura al número cargado. Cada borrador del bot se
   envía automáticamente con una referencia idempotente
   `commercial:trial:<token>:<secuencia>`; un reintento manual reutiliza la
   misma referencia.
4. Mientras la ventana esté abierta se consultan los entrantes del gateway cada
   4 segundos (`list_inbound` desde el inicio de la prueba, límite 50). Se
   procesan sólo mensajes de texto del número de prueba, fuera de grupos, no
   salientes, posteriores al inicio y sin duplicados por id. Los mensajes
   multimedia se informan en el chat y no se procesan.
5. También se puede seguir escribiendo como cliente en la ventana: la respuesta
   del bot se envía al número de prueba. Estado `opt_out`, escalamiento o
   respuesta inválida cierran la prueba y detienen el envío y la escucha.
6. Detener WhatsApp vuelve al modo de simulación sin borrar la conversación.
   Si un envío falla, se muestra el error y se ofrece Reintentar envío por
   WhatsApp o detener la prueba.

Al iniciar y en cada envío real se registra auditoría en el módulo Agente
comercial (`iniciar prueba WhatsApp`, `envío WhatsApp de prueba`,
`envío WhatsApp de prueba fallido`). La ventana y la sesión siguen siendo
transitorias: no escriben conversaciones, agenda, pedidos, pilotos ni outbox.
No se prueba horario comercial, entrega ni acuse de lectura del gateway.

Deuda Agentic First: el ensayo sin WhatsApp y el ensayo con WhatsApp real quedan
pendientes de exponer como herramientas del orquestador agéntico. El envío real
externo es R3/R4 y requiere doble control y confirmación mostrando el número
destino; no debe habilitarse hasta disponer de esa infraestructura (#1125).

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
