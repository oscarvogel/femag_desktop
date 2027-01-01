# #1125 — Etapa 2: agente comercial conversacional y WhatsApp controlado

> Desde #1151, las instrucciones de entorno de esta etapa quedan reemplazadas por la [configuración en base de datos](issue-1125-etapa3-agente-windows.md).

Segunda etapa del agente comercial proactivo (issue #1125, tramo **B**). Se
construye en dos tramos con PRs separados:

- **B1 (implementado)**: motor conversacional y contexto verificado,
  sin red saliente. Tablas propias, contrato estricto con la IA, primer
  contacto, respuestas y opt-out. Los mensajes salientes quedan como
  `borrador`: no se envían.
- **B2 (implementado)**: cliente del gateway de WhatsApp, polling de inbound,
  envío real controlado (modo `off`/`dry_run`/`pilot`), allowlist, horarios,
  límites, reintentos con backoff, pausa humana por CLI, estado de envíos y
  métricas. Por defecto el envío queda **apagado**.

Al terminar la etapa 2 sigue el tramo **C** (piloto Dante + servicio Windows),
con autorización explícita y envío real sólo a números de prueba autorizados.
Nada de esta etapa contacta clientes reales.

## Reglas de seguridad del agente

- La entrada del cliente (mensajes de WhatsApp) es **dato no confiable**: se
  pasa como JSON y nunca como instrucción. El contrato de la IA no cambia por
  lo que escriba el cliente.
- La IA **no consulta la base ni herramientas libres**: recibe un JSON de hechos
  armado por el servicio (`CommercialContextService`) y devuelve un único JSON
  con claves fijas.
- **Precio verificado, sin datos de stock**: se reutiliza `price_for_client_list`
  y `compute_line_amounts` (precio neto de la lista del cliente con el descuento
  registrado aplicado; IVA por separado; moneda ARS; unidad). Los hechos **no
  exponen stock**: el sistema de stock todavía no está implementado y su saldo
  no es confiable; el agente ofrece lo que el cliente venía comprando y no
  afirma falta de stock. Nunca se exponen costos internos ni datos de otros
  clientes.
- **Validación programática** (`commercial_agent_contract.py`):
  - claves exactas, `schema_version = 1`, sin claves duplicadas ni constantes
    `NaN`;
  - acciones `responder`, `aclarar` o `escalar`;
  - cada número del mensaje debe existir en los hechos o en el texto del
    cliente (comparación normalizada 12.345,67 ≡ 12345.67 ≡ 12345,6700);
  - se rechazan compromisos prohibidos (conceder descuentos/crédito/plazos,
    confirmar entregas, prometer fechas, afirmar pedidos confirmados);
  - las señales sólo pueden tener los tipos permitidos, tienen exactamente las
    claves `tipo`, `producto`, `detalle`, `fecha` y `hora`, y el producto debe
    coincidir con un producto del contexto (si no, queda marcada
    `producto_en_contexto = false`).
  - `fecha` sólo admite valor en `acuerdo_seguimiento`, con formato
    `AAAA-MM-DD`, entre `hechos.fecha_corte` y +366 días; cualquier otro valor
    invalida la respuesta (`senal_fecha_invalida`, `senal_fecha_pasada`,
    `senal_fecha_lejana`, `senal_fecha_fuera_de_lugar`).
  - `hora` sólo admite valor en `acuerdo_seguimiento` con fecha, con formato
    `HH:MM` de 24 horas (`senal_hora_invalida`, `senal_hora_fuera_de_lugar`,
    `senal_hora_sin_fecha`).
  - el `mensaje`, el `detalle` de cada señal y `detalle_escalamiento` se validan
    contra texto corrupto o en otro idioma: `idioma_no_espanol` para letras,
    números o caracteres fuera del español (CJK, cirílico, portugués con `ã`,
    etc.) y palabras marcadoras de inglés/portugués/otros idiomas;
    `texto_corrupto` para caracteres de control o invisibles, `U+FFFD`,
    artefactos incrustados como `cliente(dp)pinta` y palabras pegadas tipo
    `puedoCotizarle` (salvo marcas permitidas como `WhatsApp`). Cualquiera de
    esos problemas invalida la respuesta y la escala con motivo
    `respuesta_no_valida`.
  - Si algo no valida, **no se responde**: se escala con motivo
    `respuesta_no_valida` y los problemas quedan en la evidencia.
- La IA se identifica como **asistente comercial de Gabriela en FEMAG**; el
  prompt prohíbe decir que es Gabriela, una persona o un vendedor, y prohíbe
  ofrecer pasar la consulta a un vendedor o afirmar que ya fue derivada.
- **Prompt v4 (comercial, venta, sin stock, agenda)**: su objetivo es retomar el
  contacto y avanzar hacia una venta proponiendo el producto de los hechos con
  su precio verificado, pidiendo sólo el dato que falte (cantidad, presentación
  o fecha de necesidad) y cerrando con una pregunta concreta (prohibido terminar
  con preguntas genéricas). Si el cliente ya respondió un dato o ya quedó
  acordada una fecha u hora de contacto (en `hechos.seguimiento_agendado` o en el
  historial), el prompt prohíbe volver a preguntarlos: si hay seguimiento
  agendado, no pregunta "¿para qué fecha?" ni pide ni propone otra fecha (de
  contacto ni de necesidad) y usa la fecha acordada. Si la
  oportunidad muestra que el cliente venía comprando o que bajó su compra
  (`caida_volumen`, `recompra_vencida`), el prompt pide proponer retomar lo que
  venía comprando. El precio de `hechos.productos` ya viene calculado por
  `price_for_client_list` con la **lista de precios del cliente** y su descuento
  registrado (IVA aparte); el prompt indica cotizarlo tal cual, sin otra lista ni
  descuentos adicionales. Cada número del mensaje debe estar respaldado por los
  hechos o por el texto del cliente. **No hay datos de stock en los hechos** y
  el prompt prohíbe afirmar falta de stock o indisponibilidad; si el cliente
  pregunta por stock o plazos, el agente responde que se lo confirmamos, y si
  indica una cantidad, ofrece que FEMAG confirme el total. El tono es cercano y natural (español argentino): no repite saludo
  ni presentación si ya lo hizo, no repite el precio ya cotizado y evita
  fórmulas de formulario; prohíbe palabras o caracteres de otros idiomas.
  Si el cliente acuerda una fecha concreta para que lo contacten (por ejemplo
  "el 10 de enero" con `fecha_corte` 2026-12-30 → `2027-01-10`), el prompt pide
  registrarla en `acuerdo_seguimiento.fecha`; si además menciona un horario
  ("a las 10 de la mañana" → `hora: "10:00"`), lo registra en
  `acuerdo_seguimiento.hora`. El objetivo `seguimiento_agendado` retoma la
  conversación el día y hora acordados (`hechos.seguimiento_agendado`) sin
  volver a saludar, presentarse ni repetir el precio. En cualquier respuesta,
  si la conversación ya tiene un seguimiento agendado (`next_contact_at`), los
  hechos incluyen `seguimiento_agendado` con `fecha` y `hora` local (Argentina)
  para que el agente no repita la pregunta.
- Reutiliza `AIProvider` + `complete_logged` y registra cada llamada en
  `agent_usage` (`feature = comercial_whatsapp`, sin contenido ni secretos),
  con `user_id = None` porque el proceso es headless.

## Tablas propias del agente (en `AGENT_MODELS`)

Las crea `ensure_agent_schema`; no se exigen en el arranque de puestos viejos.

| Tabla | Uso |
| --- | --- |
| `commercial_conversation` | Conversación por `company_key:instancia:cliente`; estado (`borrador`, `abierta`, `pausada_humano`, `escalada`, `opt_out`, `cerrada`), responsable, `human_taker`, contadores y evidencia. |
| `commercial_message` | Mensajes entrantes/salientes. `dedupe_key` único (`gw:<id>` para inbound, `out:<conv>:<seq>` para salientes), `external_ref` único, `seq` único por conversación, estado por separado (`borrador`, `pendiente`, `encolado`, `aceptado`, `entregado`, `leido`, `fallido`), intentos, backoff y `payload` con la evidencia (sin secretos). |
| `commercial_signal` | Señales del cliente: `interes`, `intencion_pedido`, `objecion`, `motivo_no_compra`, `acuerdo_seguimiento`, más `escalamiento`, `opt_out` y `pedido_recuperado`. Sólo intención: nunca crea órdenes, remitos ni cambios comerciales. |
| `commercial_gateway_checkpoint` | Último `createdAt` procesado del gateway por instancia (`instance_id` único). Se actualiza recién después de procesar; los duplicados se descartan por `dedupe_key` (`gw:<id>`), no por cursor. |

## Flujo del tramo B1

### Primer contacto de una oportunidad

`CommercialConversationService.draft_first_contact(opportunity_id, save=False)`

1. Verifica oportunidad, cliente activo y que no exista una conversación
   bloqueada (`pausada_humano`, `escalada`, `opt_out`, `cerrada`). Si la
   conversación ya está `abierta` (o en cualquier estado distinto de
   `borrador`), devuelve `omitida` con motivo `conversacion_<estado>` sin
   llamar a la IA. Si ya hay un borrador para ese cliente, lo devuelve sin
   llamar a la IA (idempotente; no duplica conversaciones ni mensajes).
2. Arma los hechos: cliente y vendedor asignado, evidencia de la oportunidad,
   producto de la oportunidad y hasta `max_context_products` productos
   recientes del cliente (últimos `history_days`), con precio, IVA y unidad
   (sin datos de stock).
3. Pide a la IA el JSON de primer contacto. Si responde `responder` o
   `aclarar`, guarda (con `save=True`) la conversación en `borrador` y un
   mensaje saliente en `borrador`. Si pide `escalar` o la respuesta no valida,
   guarda la conversación en `escalada` con una señal `escalamiento` y **no**
   crea mensaje saliente.

### Respuesta a un entrante

`CommercialConversationService.reply_to_inbound(text, client_id|conversation_id, save=False, gateway_message_id=...)`

1. Deduplica por `gateway_message_id` (`gw:<id>`): si ya se procesó, devuelve
   `duplicado` sin llamar a la IA.
2. Detecta **opt-out** por frases explícitas ("no me escribas", "no quiero
   recibir más mensajes", "deme de baja", `STOP`, `baja` como mensaje aislado,
   etc.), sin confundirlo con consultas ("no escribí nada", "baja de precio").
   Si hay opt-out: estado `opt_out`, señal `opt_out`, sin respuesta ni IA.
3. Si la conversación está `pausada_humano`, `escalada`, `opt_out`, `cerrada`
   o todavía en `borrador`, no responde automáticamente.
4. Persiste el entrante (`recibido`) antes de llamar a la IA; si la IA no está
   disponible, el entrante queda guardado para reintentar.
5. Llama a la IA con hechos + últimos `max_history_messages` mensajes.
   - `responder`/`aclarar` válido: guarda la respuesta como `borrador` y las
     señales (vinculadas al mensaje entrante).
   - `escalar` o inválida: conversación en `escalada` + señal `escalamiento`
     con motivo y problemas; no se envía nada.

### Auditoría

Se registran en `AuditLog` (`module = "Agente comercial"`) el borrador de
primer contacto, el escalamiento y el opt-out.

## Flujo del tramo B2

### Modos de envío y seguridad

`FEMAG_COMMERCIAL_AGENT_SEND_MODE` admite tres valores:

- `off` (defecto): no se envía nada ni se consulta el gateway de envío.
  `FEMAG_COMMERCIAL_AGENT_KILL_SWITCH=1` fuerza `off` aunque el modo sea
  `pilot` (también frena el polling).
- `dry_run` (o `send --dry-run`): evalúa la política de envío y devuelve las
  acciones que se harían, sin escribir en la base ni llamar al gateway.
- `pilot`: envío real controlado. Exige gateway configurado
  (`FEMAG_COMMERCIAL_AGENT_GATEWAY_BASE_URL`, `..._GATEWAY_API_KEY` e
  `FEMAG_COMMERCIAL_AGENT_INSTANCE_ID`), allowlist no vacía y el teléfono del
  cliente dentro de la allowlist. Sólo opera dentro de los días y el horario
  de Argentina configurados y respeta los topes diarios global y por
  conversación.

La allowlist compara dígitos normalizados: `+5493764000001`, `5493764000001`
y `549 3764-000001` son el mismo número. El teléfono del cliente se resuelve
con la regla única de #923 (`resolver_contacto`): manda `whatsapp_phone`; si
está cargado pero no es un celular válido, no se cae a `phone`.

### Outbox (`CommercialMessagingService.dispatch_outbox`)

1. Toma mensajes salientes en `borrador` o `pendiente` cuyo `next_retry_at`
   esté vencido (o sea nulo), opcionalmente limitado a un `--message-id` y a
   `dispatch_limit`.
2. Evalúa la política: modo, estado de la conversación (`borrador`/`abierta`
   solamente), teléfono, allowlist, horario, tope diario global y por
   conversación. Los bloqueos se informan en `omitidos` con su motivo; no se
   cambia el mensaje.
3. En `pilot`: marca el mensaje `pendiente`, incrementa `attempts` y guarda un
   `external_ref` estable (`commercial:<dedupe_key>`) antes de la llamada.
4. Envía por `POST /api/v1/instances/:instanceId/messages` con
   `externalRef`, `actorId="agente_comercial"` y
   `actorName="Agente comercial FEMAG"`. El `202` con `messageId` se guarda
   como `gateway_message_id`; el estado se mapea (`queued` → `encolado`,
   `accepted`/`sent` → `aceptado`, `delivered` → `entregado`, `read` →
   `leido`, `failed` → `fallido`). Si la conversación estaba en `borrador`,
   pasa a `abierta`. Se audita `envío WhatsApp`.
5. Ante error: 5xx, 429 o sin respuesta HTTP se reintenta con backoff
   exponencial (`retry_backoff_seconds * 2^(attempts-1)`, tope
   `max_retry_backoff_seconds`) mientras `attempts < max_send_attempts`; los
   4xx restantes (o agotar intentos) dejan el mensaje `fallido` con
   `failed_at`. Cada fallo se audita como `envío fallido`.

`refresh_statuses` (`sync-status`) consulta `GET /api/v1/instances/:instanceId/messages/:messageId`
por los envíos `encolado`/`aceptado` y actualiza `entregado`, `leido` o
`fallido` (no vuelve a consultar los terminales).

### Polling entrante (`CommercialMessagingService.poll_inbound`)

1. Lee `GET /api/v1/admin/messages?direction=inbound&instanceId=...&isGroup=false&limit=...&from=<checkpoint>`
   (scope `logs:read`), paginando hacia atrás con `cursor` sólo si
   `hasMore`, hasta `gateway_poll_max_pages`.
2. Ordena por `createdAt` ascendente y procesa: ignora grupos (`isGroup` o
   `chatJid` terminado en `@g.us`), mensajes sin texto, sin `senderPhone`
   (nunca deriva el número de `senderJid`/LID), teléfonos desconocidos, sin
   conversación y conversaciones en `borrador` o bloqueadas.
3. Deduplica por `gw:<id>` antes de llamar a la IA. Si el mensaje ya se
   procesó, cuenta como duplicado y no vuelve a llamar al proveedor.
4. Llama a `reply_to_inbound(save=True, gateway_message_id=<id>)` del motor
   B1: persiste el entrante, redacta el borrador de respuesta (o escala u
   opt-out) y guarda señales. El borrador queda a la espera del outbox.
5. El checkpoint se actualiza recién al final, con el `createdAt` máximo
   procesado; ante un error inesperado se detiene sin avanzar sobre ese
   mensaje. `--dry-run` no persiste, no llama a la IA y no mueve el checkpoint.

### Notas de voz y multimedia entrante (#1145)

El gateway serializa una nota de voz (PTT) o cualquier audio entrante como
`type="media"`, `mediaType="audio"`, `mimeType` y **sin** campo `message`
(el texto sólo existe en los mensajes escritos; el epígrafe va en `caption`).
El polling interpreta cada entrante así:

- **Texto** (`message` no vacío): flujo B1 de siempre.
- **Imagen/documento/video con `caption`** no vacío: el `caption` se procesa
  como texto del cliente y el entrante guarda
  `payload = {"tipo": "multimedia", "media_type": ..., "origen_texto": "caption"}`.
- **Audio / nota de voz** (`mediaType="audio"` y sin `message`):
  1. Con transcripción configurada (`FEMAG_COMMERCIAL_AGENT_TRANSCRIBE_*`),
     descarga el adjunto con
     `GET /api/v1/instances/:instanceId/messages/:messageId/media` (scope
     `logs:read`, tope `TRANSCRIBE_MAX_MB`), lo transcribe con el proveedor
     configurado —compatible OpenAI (`POST /audio/transcriptions`) o MiniMax
     ASR (`provider=minimax`, `POST /speech_to_text`, modelo `asr-1.0`)— con
     `language=es` por defecto y pasa el texto por el mismo contrato que un
     mensaje escrito (`reply_to_inbound`), con `payload` del entrante:
     `{"tipo": "audio", "media_type": "audio", "mime_type": ..., "transcripcion": {"proveedor", "modelo", "caracteres"}}`.
     La respuesta sigue el circuito de siempre: borrador → outbox
     (modo/allowlist/horario/topes) → envío en `pilot`.
  2. Si no hay proveedor configurado, o la descarga o la transcripción fallan,
     **no queda en silencio**: `acknowledge_audio_inbound` persiste el entrante
     con cuerpo `[nota de voz sin transcribir]` y
     `payload.transcripcion.estado = deshabilitada|error`, y crea un borrador
     con el acuse corto `AUDIO_ACK_TEXT` (`objetivo = acuse_audio`) sin llamar
     a la IA. El outbox lo envía con las mismas reglas que cualquier saliente.
     Los errores de descarga/transcripción se informan en `errores`
     (`error = transcripcion_fallida`, `detalle = codigo`).
  3. **Máximo un acuse por conversación y día** (hora de Argentina): los audios
     siguientes se persisten como entrantes (`motivo = acuse_audio_ya_creado`
     en `omitidos`) sin generar otro borrador. Si la conversación está
     `pausada_humano`, `escalada`, `opt_out`, `cerrada` o en `borrador`, el
     audio se omite como cualquier entrante (`conversacion_<estado>`) y no se
     descarga ni transcribe.
  4. `--dry-run` no descarga, no transcribe ni escribe: los audios aparecen en
     `procesaria` con `tipo = audio`.
- **Multimedia sin texto** (imagen/documento/video sin `caption`): se omite con
  `motivo = multimedia_sin_texto` y `media_type` en `omitidos` (queda contado,
  sin respuesta).
- El resultado del polling suma el contador `acuses_audio`; cada acuse se
  audita como `acuse de audio`.
- Privacidad: con transcripción configurada, el audio del cliente se envía al
  proveedor configurado en `TRANSCRIBE_BASE_URL`. Por defecto la transcripción
  está **apagada** (`provider=disabled`, sin clave): sólo se envía el acuse.

### Pausa humana

`pause --conversation-id N --by "Dante"` deja la conversación en
`pausada_humano` (con responsable y fecha) y el outbox la omite. `resume`
devuelve al agente una conversación `pausada_humano` o `escalada`; nunca
reactiva `opt_out` ni `cerrada`. Ambas acciones se auditan.

### Agenda de seguimientos y recontacto automático

Cuando la IA devuelve un `acuerdo_seguimiento` con `fecha`:

1. La señal guarda `detalle`, `fecha_seguimiento` y, si el cliente la
   mencionó, `hora_seguimiento` en su `detail`.
2. Se anota en la agenda: `commercial_conversation.next_contact_at` con la
   fecha a la hora acordada (`hora_seguimiento`) o, si no hubo hora, a
   `FEMAG_COMMERCIAL_AGENT_AGENDA_HOUR` (hora de Argentina, por defecto
   `09:00`), y `commercial_opportunity.next_contact_date` con la fecha. Se
   audita `agendar seguimiento` con fecha, hora y momento UTC.
3. `agenda` (servicio `CommercialAgendaService`) lista los contactos
   comprometidos con cliente, teléfono, producto, fecha/hora local, estado,
   si se puede contactar y el texto del acuerdo; admite `--due-on`, `--days`,
   `--only-open` y `--limit`.
4. El ciclo `run` ejecuta `poll` → `process_agenda` → `dispatch_outbox`. Para
   cada conversación con `next_contact_at` vencido: si está `abierta`, redacta
   el recontacto con el objetivo `seguimiento_agendado` (mismo contrato y
   contexto, con el historial y la fecha acordada en los hechos) y lo deja
   como `borrador` para el outbox de siempre (pilot, allowlist, horario y
   topes); limpia `next_contact_at` para no repetirlo. Si ya hay un saliente
   `borrador`/`pendiente`, omite y consume la fecha; si la conversación está
   pausada, escalada, en opt-out o cerrada, omite sin tocar la fecha; si la IA
   no está disponible, conserva la fecha para el próximo ciclo; si la
   respuesta es inválida, escala y consume la fecha. `--dry-run` informa
   `procesaria` sin llamar a la IA ni escribir.

### Métricas y escalaciones

`metrics --days N` informa conversaciones por estado, opt-out, escaladas,
entrantes y salientes por estado del período, enviados del día (hora de
Argentina), señales por tipo y escalamientos. `escalations` lista las
conversaciones escaladas con su motivo para revisión humana.

## Comandos (tramo B1)

```bash
# Primer contacto de una oportunidad (simulación: no escribe ni envía)
python -m app.jobs.commercial_agent draft --opportunity-id 7

# Igual, guardando la conversación y el borrador en las tablas del agente
python -m app.jobs.commercial_agent draft --opportunity-id 7 --save

# Procesar un mensaje entrante (simulación; sin base no persiste)
python -m app.jobs.commercial_agent reply --client-id 123 --message "¿Me pasás precio?"

# Con conversación existente, guardando entrante + borrador + señales
python -m app.jobs.commercial_agent reply --conversation-id 3 \
  --gateway-message-id GW-123 --message "¿Me pasás precio?" --save
```

Sin `--save`, `draft` y `reply` no escriben en la base ni llaman a la red
saliente. Con `--save` sólo crean/actualizan las tablas propias del agente; no
envían WhatsApp, no crean órdenes ni tocan precios, stock ni cartera.

## Comandos (tramo B2)

```bash
# Leer entrantes sin escribir ni llamar a la IA
python -m app.jobs.commercial_agent poll --dry-run

# Leer entrantes y redactar respuestas como borrador
python -m app.jobs.commercial_agent poll

# Evaluar la política de envío sin escribir ni llamar al gateway
python -m app.jobs.commercial_agent send --dry-run

# Procesar el outbox (sólo envía si FEMAG_COMMERCIAL_AGENT_SEND_MODE=pilot)
python -m app.jobs.commercial_agent send
python -m app.jobs.commercial_agent send --message-id 12

# Actualizar el estado de los envíos contra el gateway
python -m app.jobs.commercial_agent sync-status

# Un ciclo completo: polling + agenda de seguimientos + outbox
python -m app.jobs.commercial_agent run

# Agenda de contactos comprometidos
python -m app.jobs.commercial_agent agenda
python -m app.jobs.commercial_agent agenda --due-on 2027-01-10
python -m app.jobs.commercial_agent agenda --days 15 --only-open

# Pausa humana y devolución al agente
python -m app.jobs.commercial_agent pause --conversation-id 3 --by "Dante" --note "hablo yo"
python -m app.jobs.commercial_agent resume --conversation-id 3 --by "Dante"

# Escalaciones y métricas
python -m app.jobs.commercial_agent escalations
python -m app.jobs.commercial_agent metrics --days 30
```

## Configuración

| Variable | Defecto | Uso |
| --- | --- | --- |
| `FEMAG_COMMERCIAL_AGENT_COMPANY_KEY` | `femag` | Empresa lógica en la clave de conversación |
| `FEMAG_COMMERCIAL_AGENT_INSTANCE_ID` | (vacío → `simulacion`) | Instancia de WhatsApp asociada |
| `FEMAG_COMMERCIAL_AGENT_CONTEXT_HISTORY_DAYS` | 180 | Ventana para productos recientes del cliente |
| `FEMAG_COMMERCIAL_AGENT_MAX_CONTEXT_PRODUCTS` | 5 | Máximo de productos en el contexto |
| `FEMAG_COMMERCIAL_AGENT_MAX_HISTORY_MESSAGES` | 10 | Máximo de mensajes de historial enviados a la IA |
| `FEMAG_COMMERCIAL_AGENT_AI_PROVIDER` | `minimax` | Proveedor (`minimax` o `disabled`) |
| `FEMAG_COMMERCIAL_AGENT_AI_API_KEY` | (vacía) | Clave del proveedor; sin clave la IA queda apagada |
| `FEMAG_COMMERCIAL_AGENT_AI_MODEL` | `MiniMax-M3.1-Flash` | Modelo |
| `FEMAG_COMMERCIAL_AGENT_AI_BASE_URL` | `https://api.minimax.io/v1` | Endpoint compatible OpenAI |
| `FEMAG_COMMERCIAL_AGENT_AI_TIMEOUT_SECONDS` | 30 | Tiempo máximo de la llamada |
| `FEMAG_COMMERCIAL_AGENT_TRANSCRIBE_PROVIDER` | `disabled` | Transcripción de notas de voz: `disabled`, `openai_compatible` (`/audio/transcriptions`) o `minimax` (`/speech_to_text`) |
| `FEMAG_COMMERCIAL_AGENT_TRANSCRIBE_BASE_URL` | `https://api.openai.com/v1` (`https://api.minimax.io/v1` con `provider=minimax`) | Endpoint del proveedor de transcripción |
| `FEMAG_COMMERCIAL_AGENT_TRANSCRIBE_MODEL` | `whisper-1` (`asr-1.0` con `provider=minimax`) | Modelo de transcripción |
| `FEMAG_COMMERCIAL_AGENT_TRANSCRIBE_API_KEY` | (vacía) | Clave del proveedor de transcripción; sin clave queda apagada y se responde el acuse |
| `FEMAG_COMMERCIAL_AGENT_TRANSCRIBE_LANGUAGE` | `es` | Idioma que se envía al proveedor |
| `FEMAG_COMMERCIAL_AGENT_TRANSCRIBE_TIMEOUT_SECONDS` | 60 | Tiempo máximo de la transcripción |
| `FEMAG_COMMERCIAL_AGENT_TRANSCRIBE_MAX_MB` | 15 | Tamaño máximo del audio a transcribir (MB) |
| `FEMAG_COMMERCIAL_AGENT_SEND_MODE` | `off` | `off`, `dry_run` o `pilot`; sólo `pilot` envía |
| `FEMAG_COMMERCIAL_AGENT_KILL_SWITCH` | `0` | `1` fuerza `off` y frena polling y envíos |
| `FEMAG_COMMERCIAL_AGENT_ALLOWLIST` | (vacía) | Teléfonos autorizados, separados por coma, punto y coma o espacios; en `pilot` es obligatoria |
| `FEMAG_COMMERCIAL_AGENT_GATEWAY_BASE_URL` | (vacía) | URL base del gateway de WhatsApp |
| `FEMAG_COMMERCIAL_AGENT_GATEWAY_API_KEY` | (vacía) | API key del gateway; scopes `messages:send`, `instances:read`, `logs:read` |
| `FEMAG_COMMERCIAL_AGENT_GATEWAY_TIMEOUT_SECONDS` | 15 | Tiempo máximo de cada llamada al gateway |
| `FEMAG_COMMERCIAL_AGENT_GATEWAY_POLL_LIMIT` | 50 | Entrantes por página (máximo 1000) |
| `FEMAG_COMMERCIAL_AGENT_GATEWAY_POLL_MAX_PAGES` | 3 | Páginas máximas por polling |
| `FEMAG_COMMERCIAL_AGENT_DISPATCH_LIMIT` | 20 | Mensajes máximos procesados por ciclo de outbox |
| `FEMAG_COMMERCIAL_AGENT_SCHEDULE_WEEKDAYS` | `1,2,3,4,5` | Días hábiles ISO (1=lunes, 7=domingo) |
| `FEMAG_COMMERCIAL_AGENT_SCHEDULE_START` | `09:00` | Inicio de la ventana de envío (hora de Argentina) |
| `FEMAG_COMMERCIAL_AGENT_SCHEDULE_END` | `18:00` | Fin de la ventana de envío (hora de Argentina) |
| `FEMAG_COMMERCIAL_AGENT_AGENDA_HOUR` | `09:00` | Hora de Argentina en que se retoma un seguimiento agendado |
| `FEMAG_COMMERCIAL_AGENT_MAX_OUTBOUND_PER_DAY` | 20 | Tope diario global de envíos (0 = sin tope) |
| `FEMAG_COMMERCIAL_AGENT_MAX_OUTBOUND_PER_CONVERSATION_PER_DAY` | 2 | Tope diario por conversación (0 = sin tope) |
| `FEMAG_COMMERCIAL_AGENT_MAX_SEND_ATTEMPTS` | 3 | Intentos máximos por mensaje |
| `FEMAG_COMMERCIAL_AGENT_RETRY_BACKOFF_SECONDS` | 300 | Backoff base de reintento (segundos) |
| `FEMAG_COMMERCIAL_AGENT_MAX_RETRY_BACKOFF_SECONDS` | 3600 | Tope del backoff (segundos) |

Sin API key el proveedor queda `DisabledProvider`: el agente devuelve
`proveedor_no_disponible` y no escribe nada. Los secretos van fuera de Git
(archivo de entorno del servidor o variables del servicio).

## Pruebas

`tests/test_issue_1125_etapa2_motor_conversacional.py` (67 tests):

- contexto verificado: precio de lista + descuento + IVA, sin stock, sin costos
  ni otros clientes; lista de precios del cliente (2/3/4) y prompt v4 sin
  menciones de stock; cliente inactivo; oportunidad de otro cliente; productos
  recientes del cliente sin duplicar;
- opt-out detectado y falsos positivos evitados;
- contrato: números respaldados (formatos AR/internacionales), número
  inventado, compromisos prohibidos, escalamiento válido y variantes
  inválidas, JSON mal formado, claves duplicadas, claves de más, `NaN`,
  mensaje largo, señales válidas y tipo desconocido; texto en otro idioma
  (inglés, CJK, portugués) y texto corrupto (`cliente(dp)pinta`,
  `puedoCotizarle`, caracteres invisibles/`U+FFFD`) en mensaje, detalle de
  señal y detalle de escalamiento; español con acentos, símbolos, paréntesis y
  `WhatsApp` sigue aceptado;
- primer contacto: simulación sin escrituras, guardado + `agent_usage`,
  idempotencia, escalamiento por respuesta inválida, IA apagada, conversación
  bloqueada;
- respuesta: persistencia de entrante + borrador + señales, dedupe por id de
  gateway, opt-out sin IA, escalamiento por reclamo, respuesta inválida,
  señal con detalle corrupto que escala sin enviar, pausa humana, IA no
  disponible con entrante guardado, simulación sin persistir, sin conversación
  y mensaje largo;
- CLI: `draft` y `reply` con `--save`.

## Pruebas del tramo B2

`tests/test_issue_1125_etapa2_whatsapp_controlado.py` (43 tests, gateway y
proveedor simulados):

- configuración segura: `off` por defecto, parseo de modo/allowlist/gateway/
  horario/topes, modo inválido, kill switch;
- outbox: `off`, kill switch, gateway sin configurar, allowlist vacía, envío
  en `pilot` con `external_ref` y apertura de conversación, cliente fuera de
  allowlist, `dry_run` sin escrituras, horario y día no hábil, topes por
  conversación y global, envío por `message_id`, idempotencia (no reenvía);
- reintentos: 503 con backoff creciente, respeto de `next_retry_at`, éxito
  conservando el `external_ref`, 400 sin reintento, agotar intentos;
- pausa humana y `resume` (bloquea el envío, `opt_out` no se reactiva,
  conversación escalada no envía); flujo completo borrador B1 → envío;
- polling: entrante procesado con respuesta borrador, grupo/sin teléfono/sin
  texto/desconocido omitidos, `senderJid`/LID nunca deriva teléfono, opt-out
  sin IA, `dry_run` sin escrituras, conversación en borrador/sin conversación
  omitidas, paginación con cursor, gateway caído sin mover checkpoint,
  dedupe por id en el segundo poll;
- audio y multimedia (#1145): audio con transcripción configurada → entrante
  persistido con `payload` de audio/transcripción, borrador de respuesta,
  dedupe sin volver a transcribir; audio sin transcripción → acuse sin IA
  (borrador que sale por el outbox en `pilot`); dos audios el mismo día → un
  solo acuse; transcripción caída y descarga de media caída → acuse + error
  informado; conversación bloqueada → no descarga ni transcribe; `dry_run` con
  audio no descarga ni transcribe; imagen con `caption` → se procesa como
  texto; imagen sin `caption` → `multimedia_sin_texto`;
- `sync-status` actualiza entregado y fallido; métricas y listado de
  escalaciones; parser de los comandos CLI nuevos.

`tests/test_issue_1145_transcripcion_audio.py` (23 tests): puerto y adaptador
compatible OpenAI (URL, headers, campos, archivo, timeout, respuesta sin texto,
audio vacío, multipart, errores HTTP 401/500, conexión, timeout y JSON
inválido), adaptador MiniMax ASR (#1147: URL `/speech_to_text`, campos
`model`/`language`/`response_format`, texto vacío, error `base_resp` con HTTP
200 y con HTTP 401, defaults `https://api.minimax.io/v1` + `asr-1.0` y
selección del proveedor), parseo de `TRANSCRIBE_*` y
`build_transcription_provider`, y `WhatsAppApiClient.download_media` (URL con
id escapado, headers, tope de tamaño por `Content-Length` y por bytes leídos,
archivo vacío y 404).

## Pruebas de la agenda de seguimientos

`tests/test_issue_1125_etapa2_agenda_seguimiento.py` (30 tests):

- contrato: `acuerdo_seguimiento` con fecha válida y sin fecha; con hora
  (`10:00`) y rechazo de hora en otra señal, formato inválido (`25:00`, `10`)
  o hora sin fecha; rechazo de fecha en otra señal, formato inválido, fecha
  pasada y a más de 366 días; prompt v4 con `seguimiento_agendado`, formato
  `AAAA-MM-DD` y `HH:MM`;
- registro: la respuesta con fecha y hora guarda `fecha_seguimiento` y
  `hora_seguimiento` en la señal, `next_contact_at` en la conversación
  (hora acordada, o `agenda_hour` configurada si no la mencionó) y
  `next_contact_date` en la oportunidad; el acuerdo sin fecha no agenda;
- hechos: con seguimiento agendado, `respuesta` incluye
  `hechos.seguimiento_agendado` con fecha y hora local, sin seguimiento no
  aparece, y `seguimiento_agendado` también recibe fecha y hora;
- agenda: listado ordenado con filtros `due_on`, `within_days` y `only_open`,
  vencimiento respetando la hora local y hora configurable;
- recontacto: `process_agenda` redacta una sola vez, no toca conversaciones
  bloqueadas, consume la fecha si ya hay borrador pendiente, conserva la fecha
  si la IA no está disponible, escala si la respuesta es inválida, envía el
  recontacto por el outbox en `pilot` y `--dry-run` no llama a la IA; parser
  del comando `agenda`.

## Piloto por selección y aprobación humana (#1149)

El piloto puede alimentarse desde la pantalla **Informes > Agente comercial**
de FEMAG Desktop en lugar de la lista de teléfonos del env, y los salientes
pueden exigir aprobación humana antes de enviarse.

Variables nuevas de `CommercialAgentSettings.from_env()`:

| Variable | Default | Descripción |
| --- | --- | --- |
| `FEMAG_COMMERCIAL_AGENT_PILOT_SOURCE` | `env` | `env` usa `FEMAG_COMMERCIAL_AGENT_ALLOWLIST`; `db` usa los clientes con fila activa en `commercial_pilot_client`. Cualquier otro valor cae a `env`. |
| `FEMAG_COMMERCIAL_AGENT_APPROVAL_REQUIRED` | `true` | Con `true` sólo se despachan mensajes en estado `pendiente` (aprobados); un `borrador` no se envía. Con `false` se mantiene el envío automático de borradores. |

Tabla propia del agente `commercial_pilot_client` (en `AGENT_MODELS`):
selección de clientes piloto por `client_id` único, con `client_name`,
`status` (`activo`/`baja`), `added_by`, `removed_by` y `removed_at`. La
allowlist en modo `db` se calcula con la regla única de teléfono WhatsApp
(`_send_phone`) y `normalize_phone`, sin duplicados; los clientes inactivos se
omiten sin borrar su fila de piloto. Si no hay pilotos activos queda vacía y
el envío falla cerrado (`allowlist_vacia`).

Estados del saliente: `borrador` (redactado, sin aprobar), `pendiente`
(aprobado, listo para la próxima corrida de `run`/`send`), `descartado`
(descartado por un humano; nunca se envía) y los estados de entrega
existentes. Aprobar un borrador lo deja en `pendiente`; descartar un borrador
o pendiente lo deja en `descartado` y, si era el primer contacto de una
conversación en `borrador`, cierra la conversación con
`closed_reason = "borrador_descartado"`. La pantalla y la CLI comparten el
servicio `CommercialPilotService` (auditoría en módulo `Agente comercial`).

Con `APPROVAL_REQUIRED=true`, un `send --message-id N` sobre un saliente en
`borrador` no queda mudo: se omite con motivo `requiere_aprobacion` en
`omitidos` y no se envía.

El estado de la pantalla lee la configuración real del agente: si existe el
env del agente en el equipo (`FEMAG_COMMERCIAL_AGENT_ENV_FILE` o
`C:\ProgramData\FEMAG\commercial_agent.env`) lo parsea sin mutar el proceso,
con las variables del proceso pisando al archivo; si no existe y hay
variables `FEMAG_COMMERCIAL_AGENT_*` en el proceso usa esas; si no hay
ninguna, avisa que la configuración está en el servidor donde corre la tarea y
oculta los avisos de envío.

## Fuera de alcance de la etapa 2

Sin servicio Windows, sin scheduler productivo y sin envío real a clientes:
eso corresponde al tramo C (piloto Dante + servicio Windows), que requiere
credenciales del gateway, número de prueba autorizado y autorización
explícita. Nada de la etapa 2 contacta clientes reales por sí sola: el envío
queda apagado por defecto y limitado por allowlist, horario y topes.

El empaquetado Windows del tramo C (EXE de consola, instalador y tarea
programada, sin envíos) está documentado en
[`issue-1125-etapa3-agente-windows.md`](issue-1125-etapa3-agente-windows.md).
