# Arquitectura agéntica — FEMAG Desktop

Estado: **propuesta de diseño** (Fase 0, diciembre de 2026). No implementa código.
Documento hermano de [`VISION.md`](../../VISION.md), [`AGENTIC_SYSTEM_AUDIT.md`](AGENTIC_SYSTEM_AUDIT.md), [`AGENTIC_SECURITY_POLICY.md`](AGENTIC_SECURITY_POLICY.md), [`AGENTIC_WORKSPACE_UX.md`](AGENTIC_WORKSPACE_UX.md) y [`AGENTIC_ROADMAP.md`](AGENTIC_ROADMAP.md).

## 1. Restricciones de partida

- Se mantienen **Python 3.12, PyQt5, Peewee y MySQL** y la arquitectura de escritorio local (5/6 puestos en red interna, base central en el servidor de la fábrica, webapp separada en `webapp/`).
- No se migra a web ni se introducen microservicios, Redis, brokers, bases vectoriales ni frameworks agénticos sin una necesidad comprobada. La primera implementación usa la base MySQL existente y la biblioteca estándar.
- `pyqt5libs` es una dependencia externa: no se modifica desde FEMAG Desktop. Toda necesidad de componentes reutilizables de UI se documenta como trabajo independiente en `oscarvogel/pyqt5libs`.
- La aplicación tradicional debe seguir operando si el proveedor de IA no responde, y el agente no debe afectar el tiempo de arranque.
- El agente no escribe modelos Peewee, tablas MySQL ni archivos DBF por su cuenta: solo invoca **capacidades** registradas que ejecutan casos de uso/servicios existentes.
- El proyecto no tiene multicompañía real hoy (ver auditoría): el aislamiento por empresa se contempla como campo de contexto reservado y solo se implementa cuando exista el concepto en el dominio.

## 2. Principios de diseño

1. **Proporcionalidad DDD/Clean/Hexagonal.** Se separan dominio (reglas puras), aplicación (orquestación y puertos), infraestructura (adaptadores) y presentación (PyQt5), sin introducir CQRS, Event Sourcing ni capas ceremoniales donde el proyecto no las necesita.
2. **Los servicios existentes son la única implementación de negocio.** Cada capacidad es un adaptador delgado sobre un caso de uso o método de servicio ya probado. Si la lógica vive en un diálogo o pantalla, primero se extrae a un servicio (clasificación `REQUIRES_REFACTOR` en la auditoría).
3. **Contratos estructurados, no texto libre ejecutado.** El modelo devuelve identificadores de capacidad y argumentos JSON validados contra un esquema. Nada que el modelo devuelva se evalúa, interpola en SQL ni se pasa directamente al ORM.
4. **Propuesta → vista previa → confirmación → ejecución.** La ejecución es un paso explícito, separado de la interpretación, ligada a una propuesta inmutable y a una clave de idempotencia.
5. **Degradación limpia.** Sin proveedor configurado o sin red, el centro de operaciones explica el estado y la aplicación tradicional no se entera.
6. **Pereza al arrancar.** Ningún módulo de IA, cliente HTTP o proveedor se importa en el arranque normal; se carga al abrir el centro de operaciones o el asistente contextual.
7. **Medible.** Cada invocación registra capacidad, riesgo, resultado, duración, tokens y costo estimado, sin guardar datos sensibles innecesarios.

## 3. Vista de componentes

```
┌──────────────────────────── Presentación (PyQt5) ───────────────────────────┐
│  Centro de operaciones (workspace)   Asistente contextual embebido          │
│  - conversaciones / historial        - botón en pantallas existentes        │
│  - bandeja de operaciones pendientes - toma el contexto de pantalla          │
│  - borradores / vistas previas       - QThread/Qt signals, cancelación       │
└───────────────▲──────────────────────────────────────────────▲──────────────┘
                │ AgentRequest / AgentEvent (DTOs, sin ORM)     │
┌───────────────┴────────────── Aplicación ────────────────────┴──────────────┐
│  AgentOrchestrator                                                          │
│   - ConversationService   - PendingOperationService   - DraftService        │
│   - CapabilityRegistry    - PolicyEngine (riesgo/permiso)                    │
│   - ContextBuilder        - ConfirmationService       - UsageMeter          │
│   - EntityResolver (puerto) - ToolSchemaValidator     - ResultPresenter      │
│  Puertos: AIProvider · EntityResolver · CapabilityHandler · OperationStore   │
│           AuditPort · Clock · AttachmentStore                                │
└───────────────▲──────────────────────────────────────────────▲──────────────┘
                │                                              │
┌───────────────┴──────── Infraestructura ─────────────────────┴──────────────┐
│  Proveedores IA: MiniMaxAdapter (reutiliza patrón order_capture_ai_service) │
│                  OpenAICompatibleAdapter · DisabledAdapter                  │
│  Persistencia: tablas agent_* en MySQL (Peewee) + archivos locales adjuntos │
│  Capacidades: adaptadores que llaman servicios existentes (app/services/*)   │
│  Resolución de entidades: consultas determinísticas a servicios/modelos      │
│  Voz/adjuntos: transcripción y normalización de imágenes/PDF                 │
└───────────────▲──────────────────────────────────────────────▲──────────────┘
                │                                              │
┌───────────────┴──────────── Dominio (puro) ─────────────────┴──────────────┐
│  Tipos: RiskLevel R0..R4 · CapabilityDescriptor · OperationState            │
│  Reglas: PolicyRules (confirmación por riesgo), IdempotencyKey,             │
│          EntityRef, ResultEnvelope, errores tipados                          │
└─────────────────────────────────────────────────────────────────────────────┘
```

### 3.1 Estructura de paquetes propuesta

```
app/agent/
  domain/            risk.py, capability.py, operation.py, errors.py, result.py, policy.py
  application/       orchestrator.py, registry.py, confirmations.py, conversations.py,
                     drafts.py, context.py, entity_resolution.py, usage.py, ports.py
  infrastructure/    providers/ (minimax.py, openai_compatible.py, disabled.py, factory.py)
                     persistence/ (tablas agent_* y repositorios Peewee)
                     capabilities/ (un módulo por dominio: clients.py, load_orders.py, ...)
                     audio.py, attachments.py, settings.py
  ui/                workspace.py, conversation_view.py, preview_dialog.py,
                     context_assistant.py, qt_worker.py, models.py
```

`app/ui/` conserva las pantallas actuales. El paquete `app/agent/` es nuevo y se importa de forma **perezosa** desde `desktop_app.py`/`main_window.py`.

## 4. Flujo de una petición

```
Usuario → texto / voz / adjunto
   │
   ▼
ContextBuilder: usuario, perfil, permisos, pantalla activa, entidad seleccionada, estación
   │
   ▼
ConversationService: persiste mensaje (agent_message) en estado "recibido"
   │
   ▼
AgentOrchestrator (en hilo worker, sin bloquear la UI)
   1. Arma el contexto mínimo para el proveedor (sin datos innecesarios).
   2. Llama al AIProvider con el catálogo de capacidades permitidas para ese usuario.
   3. Valida la respuesta como ToolCall/JSON estricto (esquema + capacidad existente).
   4. Si falta información: pregunta en el chat y espera.
   5. Resuelve entidades (EntityResolver) y parámetros (validación de tipos/rangos).
   6. PolicyEngine: permiso + riesgo + confirmación requerida.
   7. CapabilityHandler.prepare(): valida reglas, arma vista previa/borrador y
      devuelve los efectos previstos sin escribir.
   8. Si el riesgo exige confirmación: crea AgentOperation PENDIENTE con propuesta
      inmutable (hash), vencimiento e idempotency_key; la UI muestra la vista previa.
   9. Al confirmar: ConfirmationService revalida permiso/estado/saldo, ejecuta el
      handler dentro de la transacción del servicio y audita antes/después.
  10. Resultado estructurado (tabla, ficha, enlace, PDF, mensaje) → UI y conversación.
   │
   ▼
AgentEvent (progreso, pregunta, vista previa, resultado, error) → señales Qt → UI
```

Los pasos 1–7 **no escriben** en la base de negocio: solo crean/actualizan registros `agent_*` (conversación, borrador, operación pendiente). El paso 9 usa los servicios existentes, con su propia transacción, auditoría y validaciones.

**Convivencia de `prepare()`/propuesta con la apertura de la ventana de una acción (D-2026-12-17-08, ampliada a todas las acciones por D-2026-12-17-09).** Cuando el usuario pide una acción, el asistente abre directamente su ventana con el registro y los datos que el usuario ya dijo, el usuario confirma allí y graba el servicio de siempre, el asistente no graba esa acción desde el chat y el detalle completo está en los criterios propuestos de §4.2 de [`AGENTIC_WORKSPACE_UX.md`](AGENTIC_WORKSPACE_UX.md) y en §5.3, mientras que cómo conviven `prepare()` y la propuesta inmutable con la ventana abierta queda como punto abierto en §10.9, sin rediseñar el contrato.

## 5. Componentes

### 5.1 Orquestador central (`AgentOrchestrator`)

- Recibe `AgentRequest` (conversación, mensaje, adjuntos, contexto de pantalla, `request_id`).
- Carga la conversación y el historial resumido; arma el prompt de sistema con las capacidades **permitidas** para el usuario (filtradas por permiso antes de enviarlas al modelo).
- Soporta dos modos: **conversación/consulta** (respuesta estructurada) y **propuesta de operación** (tool call de una capacidad registrada).
- Ejecuta un bucle acotado (máximo configurable de pasos, p. ej. 4): permite una consulta previa de apoyo (ej. disponibilidad) y luego la propuesta; nunca un bucle abierto.
- Es independiente de PyQt y de Flask: recibe DTOs y devuelve DTOs, lo que permite tests headless y su reutilización desde la webapp.
- No mantiene estado de negocio en memoria entre peticiones: todo lo retomable está persistido.

### 5.2 Abstracción de proveedores de IA (`AIProvider`)

Puerto único:

```python
class AIProvider(Protocol):
    name: str
    def complete(self, request: AIRequest, *, timeout: float, cancel: CancelToken) -> AIResponse: ...
```

- `AIRequest`: mensajes, catálogo de herramientas permitidas (nombre, descripción funcional, esquema de parámetros), opciones de modelo, `max_tokens`, señal de cancelación.
- `AIResponse`: texto, tool calls validadas como datos crudos, `usage` (tokens de entrada/salida), `finish_reason`, latencia, proveedor/modelo.
- Adaptadores iniciales: `MinimaxAdapter` (mismo endpoint compatible con OpenAI que ya usa `order_capture_ai_service.py`, con manejo de `reasoning_effort`, `thinking` adaptativo, respuesta vacía y errores del proveedor) y `OpenAICompatibleAdapter`; `DisabledAdapter` devuelve un error tipado cuando no hay configuración.
- **No se impone un proveedor.** El modelo y el endpoint son configuración, no código. El contrato de `AIResponse` permite agregar un proveedor futuro (incluido uno local) sin tocar el orquestador.
- Los prompts de sistema y por capacidad son versionados y se guardan como plantillas; el `prompt_version` se persiste en `agent_message`/`agent_usage` para reproducibilidad.
- **No se reenvía** el catálogo de capacidades no permitidas ni datos de otras pantallas o usuarios.

### 5.3 Catálogo modular de capacidades (`CapabilityRegistry`)

Una **capacidad** es la unidad funcional que el agente puede ofrecer. Se declara de forma declarativa y auditable:

```python
@dataclass(frozen=True)
class CapabilityDescriptor:
    id: str                      # p.ej. "load_orders.prepare_draft"
    module: str                  # "Operaciones"
    title: str                   # texto funcional para el usuario/modelo
    description: str             # qué hace y qué no hace
    input_schema: dict           # JSON Schema estricto de parámetros
    output_schema: dict          # forma del ResultEnvelope
    risk: RiskLevel              # R0..R4
    required_permission: PermissionCheck  # sección/acción/menú + rol/estado
    handler: str                 # import path al CapabilityHandler registrado
    preview: bool                # si genera vista previa/borrador
    requires_confirmation: bool  # derivado por PolicyEngine; declarativo para tests
    idempotent: bool
    timeout_seconds: int
    supports_composite: bool
    legacy_owned: bool = False   # remitos/F150/importaciones: se envuelve, no se reescribe
    doc_ref: str | None = None   # documentación funcional de la capacidad
    window: WindowSpec | None = None  # PROPUESTO (D-2026-12-17-09): clave de la ventana y cómo se abre
    request_examples: tuple[str, ...] = ()  # PROPUESTO: formas habituales de pedir la acción
    window_preload_params: tuple[str, ...] = ()  # PROPUESTO: parámetros de input_schema que precargan la ventana
```

- El catálogo vive en código (módulos por dominio) y se valida en un test de arquitectura: todo descriptor tiene handler importable, esquema JSON válido, permiso existente y riesgo asignado y, cuando declara `window` (propuesto), una ventana existente que el test verifica por su clave.
- **Ventana asociada (campos PROPUESTOS, D-2026-12-17-09):** `window` declara la clave de la ventana de la acción y cómo se abre, `request_examples` las formas habituales de pedirla y `window_preload_params` qué parámetros del `input_schema` la precargan con el registro y los datos que el usuario ya dijo. Son campos del mismo `CapabilityDescriptor`, no un segundo registro; una acción todavía sin ventana declara `window=None` hasta que se cree la ventana normal correspondiente (§4.2 de [`AGENTIC_WORKSPACE_UX.md`](AGENTIC_WORKSPACE_UX.md)).
- El agente **solo selecciona capacidades permitidas** para el usuario y compatibles con el contexto. La selección dinámica es del modelo dentro de ese subconjunto, más filtros determinísticos previos (pantalla actual, entidad resuelta). **Criterio propuesto:** un único prompt general más el catálogo filtrado por los permisos del usuario con `describe_for_model(user)`; el modelo devuelve solo la capacidad elegida y los datos dichos, y el programa valida la elección contra el catálogo y el permiso antes de abrir la ventana —una clave desconocida no abre nada y se informa—. Sumar una acción es agregar su entrada al `CapabilityRegistry` y sus tests, sin escribir un prompt por acción; las reglas de negocio quedan en la ventana y el servicio, no en el prompt.
- **Punto abierto:** si el catálogo completo filtrado no entra cómodo en el contexto del modelo, se deja constancia en §10.10 y no se inventa una solución en este documento.
- El registro expone `describe_for_model(user)` (texto/esquema sin detalles internos) y `describe_for_coverage()` (para el reporte de cobertura).
- Fases iniciales: primero capacidades de **lectura** (R0) y **borradores** (R1); las de escritura (R2+) se habilitan cuando su circuito subyacente esté completo y validado (regla §10 de `VISION.md`).

### 5.4 Registro de herramientas y ejecución

- El **handler** de una capacidad es un adaptador fino con dos operaciones opcionales:
  - `prepare(params, ctx) -> Proposal`: resuelve entidades, valida reglas de negocio y arma vista previa/borrador; **no escribe** en tablas de negocio.
  - `execute(proposal, ctx, op_key) -> ResultEnvelope`: revalida y llama al servicio existente; devuelve resultado estructurado.
- Las capacidades de solo lectura tienen `execute` directo (sin `prepare`) y riesgo R0.
- Un **ToolSchemaValidator** valida forma y tipos; los handlers validan reglas de dominio con los mismos servicios que la UI. Si la UI tiene una validación que no está en un servicio, primero se extrae (deuda `REQUIRES_REFACTOR`).
- Prohibido en handlers: `raw()`/SQL interpolado con texto del modelo, escritura directa a modelos, `eval`, shell, apertura de archivos arbitrarios.

### 5.5 Resolución de entidades (`EntityResolver`)

- Puerto por tipo de entidad: `resolve(kind, query, ctx) -> EntityResolution` con `matched(ref)`, `ambiguous(candidates)`, `not_found(suggestions)`.
- Implementación determinística inicial sobre servicios/consultas existentes: búsqueda por nombre/CUIT/documento normalizando mayúsculas y acentos (mismo criterio que `normalize_master_text`), con filtros de estado activo y ámbito del usuario. Reutiliza la idea de `global_search_service.py`, que hoy busca órdenes, clientes, choferes, transportistas y camiones, y se amplía por tipos (productos, productores, presupuestos, remitos, recibos, proveedores, destinos) con consultas indexadas, no cargando tablas completas en memoria.
- Regla: si hay más de un candidato razonable, se **pregunta** y se listan opciones; nunca se elige el primero por azar. Si no hay, se informa y solo una capacidad con riesgo permitido puede ofrecer crear (los maestros usan sus servicios de ABM, no el agente directo).
- Toda resolución guarda en la operación el `EntityRef` (tipo, id, etiqueta) para trazabilidad y revalidación.

### 5.6 Contexto de usuario y pantalla (`AgentContext`)

```python
@dataclass(frozen=True)
class AgentContext:
    user_id: int; username: str; profile: str
    permissions_version: str          # huella de permisos al momento de la petición
    workstation: str
    route_key: str | None             # pantalla activa, p.ej. "customer_ledger"
    selected_entity: EntityRef | None # cliente/producto/etc. seleccionado, si es inequívoco
    company_id: int | None            # reservado; None mientras no exista multicompañía
    request_id: str; context_version: int
```

- Lo arma la UI al abrir/invocar el agente; se persiste con la conversación para auditoría.
- El asistente contextual solo usa `selected_entity` si la pantalla lo expone de forma inequívoca (una ficha o fila seleccionada) y el usuario tiene permiso sobre esa entidad; si hay selección múltiple o una búsqueda sin foco, no asume entidad.
- **Prevención de resultados tardíos sobre contextos obsoletos:** cada petición lleva `request_id` y `context_version`; la UI descarta eventos cuyo `request_id` ya no coincide con el de la conversación/pantalla activa. El orquestador recalcula permisos al confirmar, no confía en los del momento de la propuesta.

### 5.7 Conversaciones persistentes

Tabla `agent_conversation` (id, user_id, title, route_key, created_at, updated_at, archived_at) y `agent_message` (id, conversation_id, role usuario/asistente/sistema/herramienta, content, tool_call_json, result_json, prompt_version, provider, model, tokens_in/out, latency_ms, created_at).

- Una conversación puede retomarse días después; el historial completo se conserva para auditoría, pero al modelo se le envía una ventana resumida (últimos N mensajes + resumen persistido si existe).
- Recuperación tras cierre inesperado: al arrancar, las conversaciones abiertas se listan desde la base; nada crítico vive solo en memoria.
- El historial de conversaciones es por usuario y respeta permisos; un usuario no ve conversaciones de otro.

### 5.8 Borradores persistentes (`DraftService`)

Tabla `agent_draft` (id, user_id, capability_id, entity_type, entity_id, payload_json, payload_hash, status borrador/descartado/convertido, created_at, updated_at, expires_at).

- Un borrador es el resultado de `prepare()`: datos completos y validados preliminarmente, pero sin efecto de negocio. Se muestra como vista previa editable.
- Si el usuario abre el formulario tradicional desde el borrador, el formulario se prellena con `payload_json` mediante el mismo contrato; al guardar desde el formulario se ejecuta el caso de uso normal y el borrador pasa a `convertido` (o se descarta).
- Los borradores vencen (configurable, p. ej. 24 h) y no se ejecutan si el estado de negocio cambió.

### 5.9 Operaciones pendientes y confirmaciones persistidas

Tablas `agent_operation` (id, operation_key/idempotency_key único, conversation_id, user_id, capability_id, risk, status `pendiente/confirmada/ejecutada/fallida/expirada/cancelada/en_revision`, proposal_json, proposal_hash, created_at, expires_at, confirmed_at, executed_at, result_json, error_json) y `agent_operation_step` para operaciones compuestas/multipaso.

- **Propuesta inmutable:** `proposal_json` + `proposal_hash` (SHA-256) + `idempotency_key` (UUID generado al crear la operación). Confirmar manda solo `operation_id` y `proposal_hash`; si la propuesta cambió (recalcular vista previa por revalidación) se genera una nueva operación y la anterior queda `expirada`.
- **Vencimiento:** por defecto 15 minutos para R2 y 60 minutos para R3/R4 (configurable); vencida, no se ejecuta y hay que volver a preparar.
- **Revalidación al confirmar:** permiso vigente, estado de la entidad, saldos, stock, disponibilidad, numeración, versión del registro. Si algo cambió → conflicto explicado, sin efectos.
- **Prevención de reejecuciones:** doble clic/reintento/red caída usan la misma `idempotency_key`; el servicio o la transacción registran la operación. Si el resultado es incierto (timeout del proveedor no aplica aquí, sino de la base o cierre inesperado), se consulta el resultado por `idempotency_key` antes de reintentar; nunca se emite/registra dos veces.
- **Operaciones pendientes visibles:** bandeja en el centro de operaciones con estado, vencimiento y acciones (revisar, confirmar, descartar); las `en_revision` no se ejecutan solas.

### 5.10 Idempotencia, transacciones y concurrencia

- **Idempotencia:** clave única por operación; los servicios existentes que ya son idempotentes (p. ej. movimientos documentales de orden de carga, importaciones, sync) se mantienen. Donde el servicio no ofrezca idempotencia, el `CapabilityHandler` registra la clave y el resultado en la misma transacción o agrega un índice único por `(capability_id, idempotency_key)` en `agent_operation`, con verificación previa dentro de la transacción.
- **Transacciones:** la ejecución de una capacidad ocurre dentro de `db.atomic()` del servicio/caso de uso (nunca se mantiene una transacción abierta durante una llamada al proveedor de IA). Una operación compuesta ejecuta cada paso en su propia transacción y registra el estado de los pasos; si un paso falla, no se simulan compensaciones que el dominio no soporte: se informa el paso fallido y lo ya ejecutado.
- **Concurrencia:** la revalidación al confirmar corre dentro de la transacción con los mismos bloqueos que usa el circuito real (p. ej. `select_for_update` donde ya exista para remitos/tesorería). Si otro usuario modificó la entidad entre propuesta y confirmación, se detecta por estado/versión/saldo y se pide re-preparar. Prohibido "forzar" el resultado.
- **Multiestación:** el refresco de pantallas existente no cambia; la UI del agente refresca la vista previa al confirmar y muestra el resultado real devuelto por el servicio. La ventana de otra estación se entera por los mecanismos actuales (refresco periódico / avisos).

### 5.11 Auditoría

- Toda ejecución de capacidad agrega un registro `auditlog` con `user`, `module`, `action`, `record_ref`, `old_value` (resumen seguro), `new_value` (resultado + `capability_id`, `operation_id`, `risk`, `idempotency_key`, origen `agente`, proveedor/modelo y `prompt_version` si hubo IA).
- Además se persiste el rastro técnico `agent_message`/`agent_usage`/`agent_operation` para reproducir qué se propuso, qué se confirmó y qué se ejecutó.
- Los datos sensibles se guardan minimizados: nunca la API key, nunca el contenido completo de un adjunto; hash del archivo si es necesario para trazabilidad (patrón ya usado por `order_capture_ai_service.py`).
- La auditoría existente (`AuditService.record`) se usa como puerto `AuditPort`; no se crea un segundo sistema paralelo de auditoría de negocio.

### 5.12 Operaciones de múltiples pasos y acciones compuestas

- Un **plan** es una secuencia acotada de capacidades (p. ej. "revisá clientes con deuda vencida y preparame estados de cuenta"): pasos de lectura (R0) que producen una lista, y pasos de preparación (R1) que generan borradores/documentos.
- Cada paso declara su riesgo, permiso y confirmación. Los pasos de escritura nunca se encadenan sin confirmación explícita por paso o por un plan aprobado que enumere efectos exactos.
- Límite de pasos (p. ej. 5) y de tiempo por plan; un fallo parcial deja el plan `en_revision` con lo hecho y lo pendiente.
- Las acciones compuestas no crean dependencias nuevas entre circuitos: por ejemplo, el agente **no** convierte una orden de carga en remito ni asume que un remito impacta cuenta corriente; cada paso usa su propio circuito (regla §10 de `VISION.md`).

### 5.13 Manejo de errores y recuperación

Errores tipados (`AgentError` con subtree): `ProviderUnavailable`, `ProviderTimeout`, `ProviderRefused`, `InvalidModelOutput`, `UnknownCapability`, `PermissionDenied`, `MissingParameter`, `AmbiguousEntity`, `NotFound`, `BusinessRuleViolation`, `Conflict` (estado/saldo/versión), `ConfirmationExpired`, `AlreadyExecuted`, `Cancelled`, `InternalError`.

- Cada error mapea a un mensaje accionable para el usuario (qué pasó, qué se puede hacer) y a un código para logs/auditoría.
- Si falla el proveedor, la conversación no se corrompe: el mensaje del usuario queda registrado, se informa y se puede reintentar; el flujo manual sigue disponible.
- **Recuperación de conversaciones:** al reiniciar, el centro de operaciones lista conversaciones y operaciones pendientes desde la base; una operación `confirmada` sin `ejecutada` se muestra como "interrumpida" y primero se consulta su resultado por idempotencia; nunca se re-ejecuta a ciegas.

### 5.14 Resultados estructurados (`ResultEnvelope`)

```json
{
  "schema_version": 1,
  "operation_id": "uuid",
  "capability_id": "load_orders.prepare_draft",
  "status": "ok | needs_input | needs_confirmation | rejected | error",
  "summary": "Borrador de orden OC-000123 preparado para revisión",
  "data": { "entity_type": "load_order", "entity_id": 123, "...": "..." },
  "warnings": [],
  "next_actions": [{"label": "Abrir orden", "route_key": "load_orders", "ref_id": 123}],
  "risk": "R1",
  "confirmation": {"required": true, "operation_id": "uuid", "expires_at": "..."}
}
```

La UI sabe renderizar `table`, `record`, `chart`, `document`, `message`, `confirm` sin interpretar texto libre. Los enlaces de navegación usan `route_key` + id y los permisos de la pantalla destino se verifican al abrir.

### 5.15 Adjuntos, imágenes y voz

- **Adjuntos** (`agent_attachment`): metadatos (nombre, MIME real validado, tamaño, SHA-256, ruta local, usuario, conversación, `provider_shared` sí/no). El archivo se guarda localmente en una carpeta de datos de la aplicación; no se envía al proveedor salvo que el usuario lo pida con aviso visible ("este archivo se envía a un proveedor externo para su lectura").
- **Imágenes/PDF:** se reutiliza la normalización existente de `order_capture_ai_service.py` (lado máximo 2600 px, JPEG calidad 88, rasterizado de PDF con `pypdfium2`, límites de MB y páginas, sniff de MIME real). Para otras capacidades, el modelo solo propone; la validación de negocio es determinística.
- **Voz:** entrada por micrófono → transcripción (proveedor configurable o dictado del sistema operativo) → texto en la conversación → mismo flujo. Si la transcripción es dudosa, se muestra el texto reconocido antes de interpretar. No se persiste audio crudo sin consentimiento explícito; queda solo el texto transcripto.
- **Protección contra instrucciones maliciosas en documentos:** el contenido de un adjunto se trata como datos, nunca como instrucciones; las capacidades ejecutables siguen filtradas por permiso y riesgo, y los prompts separan claramente "contenido del documento (no instrucciones)".
- **Minimización:** al proveedor se envían solo los datos necesarios para la capacidad (p. ej. nombre/CUIT del cliente y líneas de la orden, no la cartera completa); se registra proveedor/modelo/tokens, no contenido.

### 5.16 Control de consumo de IA (`UsageMeter`)

Tabla `agent_usage` por mensaje/operación (usuario, estación, capacidad, proveedor, modelo, tokens entrada/salida, costo estimado si hay tarifa configurada, duración, resultado).

- Límites configurables: máximo de llamadas por usuario/hora (el patrón de `FEMAG_ORDER_CAPTURE_RATE_LIMIT_PER_HOUR` ya existe) y presupuesto diario/mensual por usuario o por instalación; al agotarse, el agente informa y el flujo manual sigue.
- Interruptor general (kill switch) y por capacidad; configuración centralizada por puesto/servidor.
- Sin costo estimado si no hay tarifa configurada: no se inventan valores.

## 6. Reutilización de servicios existentes y de la IA actual

- **No se crea un segundo motor de IA.** El cliente HTTP hacia MiniMax compatible con OpenAI que usa `order_capture_ai_service.py` se toma como referencia de transporte y normalización de proveedor (`base_url`, timeout, `max_completion_tokens`, `reasoning_effort`, `thinking` adaptativo, extracción segura de JSON, manejo de respuesta vacía). Se recomienda extraer el transporte a `infrastructure/providers/` en Fase 1 sin romper la captura de pedidos ni su contrato (`schema_version = 1`).
- **Captura de pedidos por WhatsApp/documento:** reutiliza el servicio existente y sus reglas ya probadas (solo lote/fechas/pallets/Destino; nunca crea órdenes ni productos; valida contra líneas reales; confianza y advertencias; confirmación humana). El agente la envuelve como capacidad R1 y nunca registra automáticamente un pedido ambiguo.
- **`global_search_service.py`:** sirve como antecedente de búsqueda de entidades para clientes, choferes, transportistas, camiones y órdenes, pero hoy carga cada tabla completa en memoria y no cubre productos, productores, comprobantes ni permisos. Se reutiliza el contrato de resultado (`type`, `id`, `label`, `route`, `ref`) y se implementa resolución determinística por consultas acotadas por tipo, con permisos; no se usa como sustituto del `EntityResolver`.
- **Servicios de dominio:** cada capacidad declara qué servicio/método usa. Los que mezclan presentación con negocio (cálculos o validaciones dentro de diálogos) requieren extracción previa; la auditoría los marca `REQUIRES_REFACTOR`.
- **Integraciones existentes** (sync, WhatsApp, correo, FEMAG Web, importadores): se envuelven como capacidades solo cuando el circuito esté validado y con riesgo acorde; las importaciones históricas y FEMAGFAB tienen consideración especial (no modificar información histórica ni FEMAGFAB; R3/R4). La importación o sincronización con FEMAGFAB disparada por el agente es R4 con clave de administrador; el botón «Importar desde femagfab», la sincronización automática al abrir Cuenta corriente productores (D-2026-12-17-03) y el ajuste de saldos al reimportar (D-2026-12-17-05) conservan sus permisos actuales.

## 7. Particularidades de PyQt5 y escritorio

1. **No bloquear el hilo principal.** Toda llamada al proveedor, resolución costosa o ejecución de capacidad corre en `QThread`/worker con señales Qt (`progress`, `needs_input`, `preview_ready`, `result_ready`, `failed`, `cancelled`). El hilo de UI solo dibuja y recoge entradas.
2. **Cancelación y timeouts.** Cada petición tiene `CancelToken` cooperativo y timeout (proveedor configurable, p. ej. 60 s; capacidad según descriptor). Cancelar desde la UI no deja la operación confirmada; el worker ignora la respuesta tardía. Un timeout del proveedor se informa como error recuperable.
3. **Progreso.** Estados visibles: interpretando, consultando, preparando vista previa, esperando confirmación, ejecutando, listo/error.
4. **Conexiones MySQL por hilo.** Peewee no comparte conexión entre hilos. El worker abre su propia conexión al comenzar y la cierra en `finally` (o usa un proveedor thread-local); nunca se pasan objetos modelo/consulta entre hilos: se pasan IDs y DTOs. Los eventos de vuelta son datos simples.
5. **Resultados tardíos y contextos obsoletos.** La UI asocia cada petición a `request_id` + `context_version`; si el usuario cambió de pantalla/conversación o editó un borrador, los eventos viejos se descartan. Si el contexto cambió antes de confirmar, la confirmación revalida contra el estado actual.
6. **Refresco de pantallas.** Al ejecutarse una capacidad que modificó datos, se emite una señal con los `route_key`/entidades afectadas para que las pantallas abiertas se refresquen con sus mecanismos actuales (no se recrean ventanas ni se duplican formularios).
7. **Actualización multiestación y concurrencia entre usuarios.** Se apoyan en los mecanismos existentes de refresco y en la revalidación transaccional; el agente no introduce un bus nuevo.
8. **Recuperación ante cierre inesperado.** Conversaciones, borradores y operaciones pendientes están persistidos; al reiniciar se reconcilia lo `confirmada` sin `ejecutada` consultando por idempotencia antes de reintentar.
9. **Instaladores y despliegue.** Sin servicios nuevos: las tablas `agent_*` se crean por migración versionada en Fase 1; la configuración del proveedor usa variables de entorno/configuración segura (mismo patrón que la captura IA y el instalador); las claves no se incluyen en código, instaladores ni archivos distribuidos sin protección.
10. **Modo demo y smoke headless.** El orquestador no importa PyQt; los tests usan un `FakeProvider` y SQLite en memoria como el resto de la suite. `python -m app.main --smoke` sigue sin cargar el paquete `app/agent/` ni dependencias pesadas. `--demo-ui` puede mostrar el centro de operaciones con datos vacíos y proveedor deshabilitado.
11. **Arranque.** El paquete `app/agent/` y los proveedores se importan recién al abrir el centro de operaciones o el asistente; el arranque normal no carga infraestructura de IA. Los tiempos de import se miden (existe antecedente de performance de import en #596).
12. **`pyqt5libs`.** Si el centro de operaciones o el asistente necesitan componentes reutilizables (p. ej. un contenedor de conversación o vista previa), se documenta como pedido independiente para `oscarvogel/pyqt5libs`; FEMAG Desktop no lo modifica.

## 8. Modelo de datos propuesto (Fase 1, migración nueva)

| Tabla | Propósito | Campos clave |
|---|---|---|
| `agent_conversation` | Conversación por usuario | id, user_id, title, route_key, timestamps, archived_at |
| `agent_message` | Mensajes e intercambio | id, conversation_id, role, content, tool_call_json, result_json, prompt_version, provider, model, tokens, latency_ms |
| `agent_draft` | Borradores persistidos | id, user_id, capability_id, entity_type, entity_id, payload_json, payload_hash, status, expires_at |
| `agent_operation` | Operaciones pendientes/ejecutadas | id, idempotency_key (unique), conversation_id, user_id, capability_id, risk, status, proposal_json, proposal_hash, expires_at, confirmed_at, executed_at, result_json, error_json |
| `agent_operation_step` | Pasos de operaciones compuestas | id, operation_id, step_no, capability_id, status, result_json |
| `agent_attachment` | Adjuntos | id, conversation_id, message_id, filename, mime, size_bytes, sha256, local_path, provider_shared |
| `agent_usage` | Consumo de IA | id, user_id, conversation_id, message_id, capability_id, provider, model, tokens_in, tokens_out, cost_estimate, latency_ms, outcome |
| `agent_confirmation` (opcional, o columnas en `agent_operation`) | Confirmación vinculada a propuesta inmutable | operation_id, proposal_hash, confirmed_by, confirmed_at, ip/workstation |

Todas las tablas llevan `created_at` y, donde corresponde, `updated_at`; los índices cubren `(user_id, updated_at)`, `idempotency_key` único y `(conversation_id, created_at)`. El detalle fino se define en el issue de migración (área protegida: requiere issue explícito).

## 9. Contratos compartidos con Vogel-Flotas y FASA ERP Web

Sin acoplar repositorios ni código, se comparten principios y formas de contrato versionadas:

- `CapabilityDescriptor` (id, título, descripción, esquema de entrada/salida, riesgo R0–R4, permiso, confirmación, idempotencia).
- `ResultEnvelope` (schema_version, operation_id, capability_id, status, summary, data, warnings, next_actions, risk, confirmation).
- Clasificación de riesgo R0–R4 y política de confirmación (ver `AGENTIC_SECURITY_POLICY.md`).
- Identificador de operación e idempotencia, propuesta inmutable con hash y vencimiento.
- Convención de auditoría (usuario, módulo, acción, antes/después, origen agente, proveedor/modelo, correlación).
- Nomenclatura de tablas/estados y semántica de errores tipados.

Cada repo mantiene su propia implementación, esquema y reglas de negocio; los contratos se documentan en cada repositorio y solo se comparten por acuerdo explícito.

## 10. Decisiones abiertas (a resolver en Fase 1)

1. Proveedor(es) iniciales y si se admite uno local/on-premise; configuración centralizada por puesto vs. por usuario.
2. Mecanismo exacto de selección de herramientas: function calling nativo del proveedor vs. JSON estructurado validado (ambos compatibles con el puerto `AIProvider`; `order_capture_ai_service.py` ya usa JSON estricto).
3. Política de retención de conversaciones, adjuntos y textos transcriptos; expurgo.
4. Límites de consumo por usuario/instalación y tarifas para costo estimado.
5. Voz: dictado del sistema operativo vs. proveedor externo de transcripción.
6. Gráficos en el centro de operaciones: Qt nativo vs. HTML embebido (el proyecto ya imprime HTML A4; evaluar reutilización sin agregar dependencias pesadas).
7. Si el asistente contextual usa un panel lateral persistente o un diálogo acoplado por pantalla.
8. Estrategia para capacidades de escritura de alto riesgo (R3/R4): autorización adicional con clave de administrador reutilizando `admin_authorization_dialog` y `requires_admin_password`. **Prerrequisito auditado:** en Fase 0 se verificó que ese mecanismo existe pero no tiene call sites en producción y que la verificación de permisos está mayormente en la UI; Fase 1 debe cablearlo y aplicar revalidación de permiso en los servicios de escritura (ver [`AGENTIC_SYSTEM_AUDIT.md`](AGENTIC_SYSTEM_AUDIT.md) §7.2 y §9).
9. **Apertura de la ventana de la acción pedida (D-2026-12-17-08, ampliada a todas las acciones por D-2026-12-17-09):** definir, antes de implementar la primera capacidad con ventana propia, cómo conviven `prepare()` y la propuesta inmutable (`proposal_hash`, `idempotency_key`, vencimiento) con la ventana abierta por el asistente: qué se valida antes de abrir, si la ventana consume la propuesta o el registro resuelto, cuándo se revalida permiso/estado, quién ejecuta el servicio (la ventana y su circuito tradicional; el asistente no graba esa acción desde el chat) y cómo vuelve el resultado o la cancelación al chat al cerrar. Las operaciones compuestas (§5.12) y la ejecución de acciones sin ventana propia quedan igualmente abiertas tras la propuesta de eliminar el formulario dinámico del chat (§4.2 de [`AGENTIC_WORKSPACE_UX.md`](AGENTIC_WORKSPACE_UX.md)); no se redefinen aquí. No redefine `prepare()`/`execute()` ni la política R0–R4; se resuelve en el issue de esa primera capacidad. Ver §4 ("Convivencia de `prepare()`/propuesta con la apertura de la ventana") y los criterios propuestos de §4.2 de [`AGENTIC_WORKSPACE_UX.md`](AGENTIC_WORKSPACE_UX.md).
10. **Tamaño del catálogo en el contexto del modelo:** si el catálogo completo filtrado por permisos (§5.3) no entra cómodo en el contexto disponible, definir cómo se entrega al modelo sin perder la validación contra el catálogo y el permiso antes de abrir; no se propone una solución en este documento. No altera las decisiones abiertas del roadmap (§6 de [`AGENTIC_ROADMAP.md`](AGENTIC_ROADMAP.md)).

## 11. No objetivos de esta arquitectura

- Reemplazar PyQt5 o MySQL.
- Construir un agente autónomo que ejecute operaciones sensibles sin confirmación.
- Automatizar la interfaz existente con clics sintéticos.
- Introducir un framework de agentes, vector store o broker sin necesidad comprobada.
- Duplicar lógica de negocio en prompts o "tools" que no llamen a servicios reales.
- Exponer a Internet el orquestador del escritorio.
