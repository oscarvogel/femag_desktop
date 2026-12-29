# #1125 — Etapa 2: agente comercial conversacional y WhatsApp controlado

Segunda etapa del agente comercial proactivo (issue #1125, tramo **B**). Se
construye en dos tramos con PRs separados:

- **B1 (este tramo, implementado)**: motor conversacional y contexto verificado,
  sin red saliente. Tablas propias, contrato estricto con la IA, primer
  contacto, respuestas y opt-out. Los mensajes salientes quedan como
  `borrador`: no se envían.
- **B2 (pendiente)**: cliente del gateway de WhatsApp, polling de inbound,
  envío real controlado (modo `off`/`dry_run`/`pilot`), allowlist, horarios,
  límites, reintentos con backoff, pausa humana por CLI y métricas.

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
- **Precio y stock verificados**: se reutiliza `price_for_client_list` y
  `compute_line_amounts` (precio neto de la lista del cliente con el descuento
  registrado aplicado; IVA por separado; moneda ARS; unidad) y
  `StockService.balance_for` para el saldo real. Nunca se exponen costos
  internos ni datos de otros clientes.
- **Validación programática** (`commercial_agent_contract.py`):
  - claves exactas, `schema_version = 1`, sin claves duplicadas ni constantes
    `NaN`;
  - acciones `responder`, `aclarar` o `escalar`;
  - cada número del mensaje debe existir en los hechos o en el texto del
    cliente (comparación normalizada 12.345,67 ≡ 12345.67 ≡ 12345,6700);
  - se rechazan compromisos prohibidos (conceder descuentos/crédito/plazos,
    confirmar entregas, prometer fechas, afirmar pedidos confirmados);
  - las señales sólo pueden tener los tipos permitidos y el producto debe
    coincidir con un producto del contexto (si no, queda marcada
    `producto_en_contexto = false`).
  - Si algo no valida, **no se responde**: se escala con motivo
    `respuesta_no_valida` y los problemas quedan en la evidencia.
- La IA se identifica como **asistente comercial de FEMAG**; el prompt prohíbe
  decir que es una persona o Gabriela.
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

## Flujo del tramo B1

### Primer contacto de una oportunidad

`CommercialConversationService.draft_first_contact(opportunity_id, save=False)`

1. Verifica oportunidad, cliente activo y que no exista una conversación
   bloqueada (`pausada_humano`, `escalada`, `opt_out`, `cerrada`). Si ya hay
   un borrador para ese cliente, lo devuelve sin llamar a la IA
   (idempotente; no duplica conversaciones ni mensajes).
2. Arma los hechos: cliente y vendedor asignado, evidencia de la oportunidad,
   producto de la oportunidad y hasta `max_context_products` productos
   recientes del cliente (últimos `history_days`), con precio, IVA, unidad,
   stock y disponibilidad.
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

Sin API key el proveedor queda `DisabledProvider`: el agente devuelve
`proveedor_no_disponible` y no escribe nada. Los secretos van fuera de Git
(archivo de entorno del servidor o variables del servicio).

## Pruebas

`tests/test_issue_1125_etapa2_motor_conversacional.py` (47 tests):

- contexto verificado: precio de lista + descuento + IVA + stock, sin costos ni
  otros clientes; cliente inactivo; oportunidad de otro cliente; productos
  recientes del cliente sin duplicar;
- opt-out detectado y falsos positivos evitados;
- contrato: números respaldados (formatos AR/internacionales), número
  inventado, compromisos prohibidos, escalamiento válido y variantes
  inválidas, JSON mal formado, claves duplicadas, claves de más, `NaN`,
  mensaje largo, señales válidas y tipo desconocido;
- primer contacto: simulación sin escrituras, guardado + `agent_usage`,
  idempotencia, escalamiento por respuesta inválida, IA apagada, conversación
  bloqueada;
- respuesta: persistencia de entrante + borrador + señales, dedupe por id de
  gateway, opt-out sin IA, escalamiento por reclamo, respuesta inválida,
  pausa humana, IA no disponible con entrante guardado, simulación sin
  persistir, sin conversación y mensaje largo;
- CLI: `draft` y `reply` con `--save`.

## Fuera de alcance del tramo B1

Sin gateway de WhatsApp, sin envío, sin polling de inbound, sin allowlist, sin
horarios/límites de envío, sin pausa humana por CLI, sin métricas y sin
servicio Windows. Eso corresponde al tramo B2 y al tramo C.
