# Centro de operaciones IA y experiencia de usuario — FEMAG Desktop

Estado: **propuesta de diseño** (Fase 0, diciembre de 2026). No implementa pantallas.
Documento hermano de [`VISION.md`](../../VISION.md), [`AGENTIC_ARCHITECTURE.md`](AGENTIC_ARCHITECTURE.md) y [`AGENTIC_SECURITY_POLICY.md`](AGENTIC_SECURITY_POLICY.md).

## 1. Propósito

Diseñar el espacio de trabajo desde el cual un usuario puede realizar toda su jornada laboral: el **Centro de operaciones IA**, integrado al menú lateral existente, más un **asistente contextual** disponible desde las pantallas tradicionales.

No es una ventana de chat: es un puesto de trabajo con conversaciones, operaciones pendientes, borradores, actividad, alertas, acciones sugeridas, tablas, gráficos, confirmaciones, reportes, impresión y navegación a registros relacionados.

Principios de UX:

- El usuario expresa qué necesita en su lenguaje; el sistema pregunta lo que falta y no lo obliga a conocer la estructura interna ni a memorizar procedimientos.
- **La acción abre su ventana (D-2026-12-17-08, ampliada a todas las acciones por D-2026-12-17-09).** Cuando el usuario pide una acción, el asistente abre directamente la ventana de esa acción con el registro y los datos que el usuario ya dijo, en lugar de pedir esos datos en el chat; los criterios de implementación completos están en §4.2 (propuestos, a validar antes de implementar).
- **No se duplican formularios ni validaciones.** Lo que se muestra en el centro de operaciones son los mismos datos, reglas y servicios que la pantalla tradicional; la vista previa delega la validación en los casos de uso.
- Se respetan los componentes, branding, tokens visuales y el checklist UX previo de `docs/LOOP_ENGINEERING.md`.
- La pantalla del cliente es de **1638x969** y también debe verse bien a **1366x768**: la vista principal va dentro de un `QScrollArea` cuando supere la altura; nada de comprimir layouts ni superponer widgets.
- La IA se presenta como una capacidad disponible según permisos; cuando no está configurada o falla, se explica y el resto de la aplicación sigue igual.

## 2. Integración con la aplicación existente

- **Menú lateral:** nueva entrada principal **"Centro de operaciones"** (ícono y etiqueta claros) cerca de Dashboard, habilitada por permiso (`Inicio` o sección propia `Asistente IA` con acciones `ver`, `crear`, `configurar`). El menú se construye con `MenuService`/`permission_service`; un usuario sin permiso no ve la entrada.
- **Teclado:** atajo global configurable (p. ej. `Ctrl+K`) para abrir el centro de operaciones o enfocar la conversación; no reemplaza la búsqueda rápida existente.
- **Asistente contextual:** botón discreto en la barra superior o lateral de las pantallas existentes ("Preguntar a FEMAG" / ícono) que abre un panel lateral acoplado (o diálogo) con el contexto de la pantalla actual. No cubre ni reemplaza los botones existentes.
- **Navegación bidireccional:**
  - Desde un resultado del agente: enlaces/botones "Abrir orden", "Abrir cliente", "Ver cuenta corriente", "Imprimir" que navegan a la pantalla/registro con `route_key` + id, respetando permisos.
  - Desde una pantalla tradicional: "Continuar en el agente" cuando hay un borrador o consulta en curso de esa entidad.
  - **Pedido de una acción:** el asistente abre directamente la ventana de la acción pedida con el registro y los datos que el usuario ya dijo (D-2026-12-17-08, ampliada por D-2026-12-17-09); si falta saber cuál es el registro o hay varios candidatos, pregunta antes de abrirla. Los criterios completos y su estado están en §4.2.
  - Un borrador generado en conversación puede abrirse en el formulario tradicional (prellenado) y guardarse desde allí con las validaciones normales; al guardar, la operación en el agente queda convertida.
  - Una operación iniciada en el formulario tradicional puede continuar en el agente (p. ej. "revisá este borrador" o "completá lo que falta") tomando la entidad como contexto.

## 3. Layout propuesto del Centro de operaciones

```
┌─────────────────────────────────────────────────────────────────────────────┐
│ Barra superior FEMAG (marca, búsqueda rápida existente, usuario, estación)  │
├──────────────┬──────────────────────────────────────────────┬───────────────┤
│ Menú lateral │  Panel central: conversación activa           │  Panel derecho│
│ existente    │  ┌────────────────────────────────────────┐  │  contextual   │
│              │  │ encabezado: título, contexto, estado   │  │  • Operaciones│
│ ▸ Dashboard  │  ├────────────────────────────────────────┤  │    pendientes │
│ ▸ Centro de  │  │ mensajes del usuario / agente           │  │  • Borradores │
│   operaciones│  │ resultados: tablas, fichas, gráficos,  │  │  • Actividad  │
│ ▸ Producción │  │ documentos, botones de acción          │  │  • Alertas    │
│ ▸ Operaciones│  │ vista previa / resultado de la ventana │  │  • Acciones   │
│ ▸ Informes   │  │ confirmación según riesgo              │  │    sugeridas  │
│ ▸ Maestros   │  ├────────────────────────────────────────┤  │               │
│ ▸ Cuenta cte.│  │ compositor: texto, voz, adjuntar,      │  │               │
│ ▸ Sistema    │  │ enviar / cancelar                      │  │               │
│ ▸ Avisos     │  └────────────────────────────────────────┘  │               │
└──────────────┴──────────────────────────────────────────────┴───────────────┘
```

- **Ancho adaptable:** en 1366x768 el panel derecho puede colapsar a una bandeja de íconos/pestañas; el menú lateral ya existe y se mantiene. El panel central scrollea dentro de un `QScrollArea` sin comprimir la burbuja ni el compositor.
- **Encabezado:** título editable de la conversación, selector de conversación/historial, chip de contexto ("Cliente: …", "Orden OC-000123"), estado del proveedor (activo/deshabilitado) y botón "Nueva conversación".
- **Estados de la conversación:** vacío (sugerencias iniciales), interpretando (spinner + texto "entendiendo tu pedido"), esperando respuesta del usuario (pregunta), esperando confirmación, ejecutando, resultado, error recuperable, cancelado, proveedor no disponible.
- **Bandeja de operaciones pendientes:** lista con capacidad, resumen, riesgo (R1–R4 con color/etiqueta textual, no solo color), vencimiento, estado y acciones (Revisar, Confirmar, Descartar). Las R4 muestran "Requiere autorización de administrador".
- **Borradores:** lista de borradores por entidad con estado (borrador, convertido, descartado) y acceso a la vista previa o al formulario tradicional.
- **Actividad:** historial de operaciones ejecutadas y sus resultados, enlazado a auditoría.
- **Alertas y acciones sugeridas:** ver §6 (proactividad).
- **Permisos:** todo lo que se muestra en el panel derecho (pendientes, borradores, alertas, acciones sugeridas) ya está filtrado por permisos; un ítem no permitido no se muestra ni se sugiere.

## 4. Comportamiento por tipo de contenido

### 4.1 Conversación

- Mensajes del usuario y del agente con texto claro, sin jerga técnica innecesaria.
- Las preguntas de desambiguación listan opciones seleccionables (combos con autocomplete cuando hay catálogos: clientes, productos, productores, choferes), no obligan a tipear el nombre exacto.
- El agente muestra qué entendió antes de operaciones R2+ ("Vas a registrar un pago…") y qué datos usó (cotización, fecha, medio de pago).
- Cancelar una generación en curso detiene el indicador y descarta la respuesta tardía; el mensaje del usuario queda registrado.

### 4.2 Apertura de la ventana de la acción pedida

**Decisión del dueño (D-2026-12-17-08, ampliada a todas las acciones por D-2026-12-17-09, 17/12/2026):** cuando el usuario pide una acción, el asistente abre directamente la ventana de esa acción, con el registro y los datos que el usuario ya dijo, en lugar de pedir esos datos en el chat.

**Criterios de implementación PROPUESTOS, a validar antes de implementar (no aprobados ni implementados):**

- La ventana se abre con el registro y los datos que el usuario ya dijo. Si falta saber cuál es o hay varios, el asistente pregunta antes de abrirla.
- El usuario confirma en la ventana y graba el servicio de siempre, con su permiso, motivo y clave según el circuito de cada acción. El asistente no graba. La confirmación R2–R4 ocurre en la ventana, sin cambiar los niveles de riesgo ni la autorización de administrador vigente para cada acción.
- Al cerrar, el chat informa el resultado o que se canceló.
- El permiso se valida antes de abrir y otra vez en el servicio.
- Las consultas (R0) se responden en el chat, con enlaces para abrir la pantalla.
- Qué ventana abrir entre todas las acciones se apoya en el catálogo de capacidades de la arquitectura (§5.3 de [`AGENTIC_ARCHITECTURE.md`](AGENTIC_ARCHITECTURE.md)): el descriptor declara la ventana asociada junto a los demás datos de la capacidad, sin un segundo registro.

Nota: estos criterios propuestos no cambian la política R0–R4 ni las áreas protegidas; en particular, anular un remito sigue requiriendo autorización de administrador según la documentación vigente (§7.4).

**Eliminación del formulario dinámico en el chat — PROPUESTA de Claude (el dueño lo ve complejo; se aprueba con el PR):**

- Motivo: el formulario dinámico obliga a rehacer y mantener por duplicado buscadores, cálculos y validaciones que las ventanas ya tienen.
- Si una acción no tiene ventana, se crea una ventana normal, que también sirve sin el asistente.
- En el chat quedan la conversación, las preguntas para desambiguar, los resultados de las consultas, los enlaces y el resultado de la ventana.
- Las operaciones compuestas y la ejecución sin ventana no se redefinen aquí: el hueco que deja quitar el formulario dinámico queda como punto abierto en §10.9 de [`AGENTIC_ARCHITECTURE.md`](AGENTIC_ARCHITECTURE.md).

### 4.3 Resultados estructurados

- **Tablas:** listados con encabezados fijos, scroll horizontal si hace falta, sin apretujar columnas; doble clic/acción para navegar al registro.
- **Fichas:** datos clave de una entidad (cliente, orden, comprobante) con botones de navegación/impresión.
- **Gráficos:** solo cuando aportan (dashboard gerencial, ventas/dispacho, producción); se implementan con componente Qt nativo o HTML embebido según decisión de Fase 1, respetando los existentes.
- **Documentos e impresión:** vista previa y reimpresión reutilizan los servicios de impresión existentes (`*_print_service.py`); impresión en A4/formatos actuales.
- **Errores:** mensaje accionable, sin stack traces; con botón "Reintentar" cuando es recuperable y "Ver detalle" para soporte.

### 4.4 Entrada de texto, voz y adjuntos

- Compositor con campo de texto multlínea (Enter envía, Shift+Enter nueva línea), botón de micrófono (voz) y botón de adjuntar (imagen JPG/PNG/WEBP, PDF, documento de texto/planilla según la capacidad).
- **Voz:** al presionar micrófono se indica "escuchando"; al terminar se muestra la transcripción como texto editable antes de enviar (si el proveedor de transcripción no está configurado, se informa).
- **Adjuntos:** se muestran como chips con nombre/tipo/tamaño, con aviso si van a enviarse a un proveedor externo ("este archivo se envía a un proveedor externo para su lectura"), opción de quitar antes de enviar y límites visibles (tamaño/páginas). El archivo nunca se envía sin acción explícita del usuario.
- Los datos sensibles se muestran solo según permiso; no se muestran tokens, claves ni rutas internas.

## 5. Asistente contextual desde pantallas tradicionales

Ejemplo canónico: el usuario está en **Cuenta corriente** o **Clientes** con el cliente González seleccionado y escribe **"mostrame lo que debe"**. El agente debe usar el contexto del cliente actual, siempre que sea inequívoco y autorizado.

Reglas de contexto:

- La pantalla expone al agente un `selected_entity` (tipo + id + etiqueta) solo si hay una **selección única e inequívoca** (ficha abierta o fila seleccionada). Si no hay selección, hay selección múltiple o una búsqueda sin foco, el agente pregunta "¿de qué cliente?" en lugar de adivinar.
- Si el usuario nombra otra entidad, prevalece lo que dijo sobre la pantalla actual (se aclara: "Entendí que te referís a X, no al cliente seleccionado").
- Si el usuario no tiene permiso sobre la entidad seleccionada o sobre la consulta, se informa sin revelar datos.
- El panel muestra el contexto activo como chip ("Cliente: González") con opción de quitarlo.
- La respuesta se presenta en el panel/diálogo sin expulsar al usuario de la pantalla (salvo la apertura de la ventana de la acción pedida, según el punto siguiente); los enlaces permiten abrir el registro relacionado o continuar en el formulario tradicional.
- Si el pedido desde el asistente contextual es una acción, el asistente abre directamente su ventana con la entidad del contexto cuando es inequívoca o con la que el usuario nombró; si falta saber cuál es o hay varios candidatos, pregunta antes de abrirla (§4.2).
- Continuidad bidireccional: un borrador abierto en el formulario tradicional puede volver al asistente para completarse; una operación del asistente puede abrir la pantalla existente con los datos prellenados (nunca una copia distinta del formulario).

## 6. Proactividad (Fase 10, diseño futuro)

La proactividad se basa en **reglas y consultas determinísticas** sobre servicios existentes y datos consolidados, no en ocurrencias del modelo. El agente **propone**, pero **no ejecuta automáticamente operaciones sensibles**.

### 6.1 Señales a detectar (mínimo)

- Órdenes demoradas.
- Remitos pendientes.
- Choferes bloqueados.
- Faltantes de stock.
- Inconsistencias de pallets.
- Problemas F150.
- Deudas vencidas.
- Clientes que dejaron de comprar.
- Pagarés próximos a vencer.
- Tickets de productores pendientes.
- Diferencias de producción.
- Cotizaciones faltantes.
- Errores de sincronización.
- Backups fallidos.

### 6.2 Clasificación visible

Cada señal se presenta diferenciando explícitamente:

| Tipo | Qué es | Acción del usuario |
|---|---|---|
| **Alerta** | Hecho detectado con evidencia y enlace al registro/servicio que lo produjo (p. ej. "3 remitos sin F150"). | Revisar, silenciar, abrir. |
| **Recomendación** | Sugerencia de próximos pasos, explicable ("revisá la deuda vencida de estos 5 clientes"). | Aceptar (abre borrador/consulta) o descartar. |
| **Borrador** | Propuesta persistida para una operación concreta, sujeta a revisión y confirmación. | Revisar, confirmar, descartar. |
| **Operación ejecutada** | Resultado de una operación confirmada por el usuario, con enlace a auditoría. | Ver detalle. |

Reglas:

- Las reglas de proactividad se registran con su servicio/fuente, umbral y periodicidad; no inventan datos.
- Cada alerta respeta permisos: un perfil que no puede ver rentabilidad/tesorería no recibe alertas sobre eso.
- No hay spam: una alerta por hecho/señal, con estado vista/leída/silenciada y expiración cuando el hecho se resuelve.
- Las acciones sensibles siempre requieren confirmación humana explícita (R2+ según la política de seguridad); la proactividad nunca ejecuta R3/R4 sola.
- Las alertas no bloquean el arranque ni el trabajo normal; se calculan de forma diferida (p. ej. al abrir el centro de operaciones o por job programado existente) y nunca en el hilo de UI.

## 7. Casos de uso de referencia (experiencia objetivo)

Cada escenario se documenta como experiencia objetivo. El "estado del circuito" indica si el servicio subyacente existe y está validado al cierre de la Fase 0; el detalle con archivos está en [`AGENTIC_SYSTEM_AUDIT.md`](AGENTIC_SYSTEM_AUDIT.md). El agente no expone un circuito incompleto como terminado.

Cuando un escenario pide una acción, la vista previa y la confirmación ocurren en la ventana de esa acción, abierta directamente por el asistente (§2); los criterios completos están en §4.2.

### 7.1 Orden de carga

**Usuario:** "Prepará una carga de 28 toneladas de fécula para González."

- Agente identifica cliente (si hay varios "González", pregunta), producto (fécula de mandioca), presentación y datos faltantes (destino, chofer, transportista, camión, fecha, pallets).
- Consulta disponibilidad (stock, choferes no bloqueados, pallets) mediante los servicios existentes de stock y disponibilidad de choferes.
- Prepara un **borrador** (R1) de orden de carga con las líneas y destinos existentes; muestra vista previa y advertencias.
- El usuario confirma el borrador; la creación/emisión sigue el circuito normal de órdenes (R2/R3 según corresponda) y queda auditada.
- Resultado: enlace a la orden, opción de imprimir, y enlace a pantalla tradicional para editar.
- Circuito subyacente: implementado y con tests (ver auditoría).

### 7.2 Pedido recibido por WhatsApp

**Usuario:** adjunta un mensaje, imagen o documento.

- El agente identifica productos, cantidades y cliente; reutiliza la captura de pedidos por IA existente (hoy orientada a lotes/fechas de una orden; el pedido general por WhatsApp es una capacidad a construir sobre el mismo motor de lectura).
- Propone un pedido/borrador con confianza y advertencias; **no registra pedidos ambiguos automáticamente**.
- Si el archivo mezcla varias entidades o el cliente/producto no se resuelve con seguridad, pide desambiguación o deja la propuesta en revisión.
- Resultado: borrador + lista de faltantes; confirmación humana obligatoria.

### 7.3 Disponibilidad de choferes

**Usuario:** "¿Qué choferes tengo disponibles?"

- Consulta el servicio de disponibilidad (R0) y explica los bloqueos: chofer bloqueado por orden activa, indicando número y estado de las órdenes que bloquean.
- Resultado: tabla navegable con chofer, transportista y estado.
- Circuito subyacente: implementado (ver auditoría).

### 7.4 Remitos

**Usuario:** "Prepará un remito para el cliente Pérez."

- El agente usa el circuito **independiente** de remitos; nunca convierte una orden de carga en remito ni asume dependencias.
- Solicita datos faltantes (productos, cantidades, domicilio, transportista opcional) y ejecuta las validaciones existentes; muestra numeración y datos fiscales calculados.
- La emisión del remito es R3: vista previa + confirmación explícita + revalidación de numeración/concurrencia; anulación es R4 con clave de administrador.
- Resultado: enlace al remito, impresión/reimpresión.
- Circuito subyacente: implementado; el agente solo lo envuelve.

### 7.5 F150

**Usuario:** "Preparame el F150 de los remitos pendientes."

- El agente identifica los comprobantes pendientes (no incluidos en lotes) y ejecuta el **preflight** existente; informa inconsistencias (domicilio fiscal, localidad DGR, lotes, campos obligatorios) sin inventar datos fiscales.
- Prepara el lote/borrador mediante el servicio autorizado y muestra alcance y advertencias; la generación del archivo/lote es R3 con confirmación.
- Resultado: lote preparado, archivo listo para Rentas, historial.
- Circuito subyacente: implementado/validado según auditoría; respetar el historial y la integridad del archivo.

### 7.6 Cobranza multimoneda

**Usuario:** "Registrá USD 5.000 que pagó González."

- Agente identifica cliente, moneda (USD), medio de pago, fecha, cotización (histórica vigente para la fecha) e imputación; muestra qué se aplica al saldo general y qué queda para revisar.
- Presenta vista previa con importe, moneda de origen, cotización y efecto; solicita confirmación explícita (R3) y revalida saldo/estado dentro de transacción.
- Si el pago es cruzado o requiere imputación a documentos, usa el servicio de multimoneda existente y sus reglas.
- Resultado: recibo numerado, enlace a cuenta corriente e impresión.
- Circuito subyacente: implementado (multimoneda y recibos).

### 7.7 Cuenta corriente

**Usuario:** "Mostrame cuánto debe González en dólares y pesos."

- Consulta los saldos autorizados (R0) y distingue **moneda de origen**, conversión y **cotización aplicada**; informa fecha de cotización y vencimientos.
- Resultado: ficha/tabla con movimientos recientes y enlace a Cuenta corriente.
- Circuito subyacente: implementado.

### 7.8 Pago a productor

**Usuario:** "Pagale $2.000.000 al productor Martínez."

- Agente identifica productor, tickets pendientes, anticipos, moneda y medio de pago; propone una **imputación** (vista previa) según el servicio de cuenta corriente de productores.
- Muestra cómo se aplica el pago (tickets/anticipos/compensaciones/retenciones), saldos resultantes y advertencias.
- La confirmación es R3 con revalidación de saldos; si requiere autorización, se pide.
- Resultado: recibo/pago registrado, enlace a cuenta corriente del productor.
- Circuito subyacente: implementado (cuenta corriente de productores y tesorería).

### 7.9 Pagaré

**Usuario:** "Prepará un pagaré de $3.000.000 para Martínez."

- Agente solicita **vencimiento y condiciones**, verifica permisos y verifica que el circuito autorizado esté disponible; prepara borrador (R1) con el detalle de letras/importes calculados por el servicio.
- La emisión es R3 (registra deuda financiera): confirmación explícita, vista previa con condiciones y número; la reimpresión usa el servicio existente.
- Resultado: pagaré emitido, PDF/impresión y enlace.
- Circuito subyacente: implementado (anticipos/pagarés); no prometer emisión si el circuito no está validado en el entorno.

### 7.10 Producción

**Usuario:** "Comparame la materia prima ingresada con la fécula producida este mes."

- El agente usa los servicios de producción y rendimiento; informa unidades, períodos y datos faltantes (partes cargados, ingresos de materia prima, rendimiento estimado/contrastado).
- Resultado: tabla comparativa y navegación a partes/ingresos.
- Circuito subyacente: implementado (partes de producción, ingreso de materia prima, contraste, rendimientos).

### 7.11 Gerencia

**Usuario:** "¿Qué clientes dejaron de comprar en los últimos tres meses?"

- El agente consulta los servicios comerciales y de recompra; presenta resultados verificables (período, clientes, última compra) y permite navegar a los clientes.
- Solo disponible para perfiles con permiso (gerencia/administrador); no expone datos ajenos al permiso.
- Circuito subyacente: implementado (informe de recompra y dashboard gerencial).

### 7.12 Tesorería

**Usuario:** "¿Cuánto tenemos disponible entre cajas y bancos?"

- Consulta saldos autorizados y distingue **monedas, disponibilidades y restricciones** (cuentas, cajas, saldos por moneda).
- Resultado: tarjetas/tabla por cuenta y moneda, con enlace a Tesorería.
- Circuito subyacente: implementado (cuentas, movimientos y saldos); no habilitar en el agente movimientos que el circuito no tenga cerrados.

### 7.13 Operación compuesta

**Usuario:** "Revisá los clientes con deuda vencida y preparame los estados de cuenta para enviarles."

- El agente identifica clientes con deuda vencida mediante el servicio de exposición/cobranzas (R0), genera **propuestas de documentos** (borradores de estado de cuenta, R1) y solicita las **autorizaciones correspondientes antes de realizar comunicaciones externas** (envío por correo/WhatsApp es R3/R4 según el circuito y requiere confirmación explícita).
- Nada se envía automáticamente; el usuario ve la lista de destinatarios, documentos y canal antes de confirmar.
- Resultado: borradores/estados de cuenta listos, estado de cada envío y auditoría.
- Circuito subyacente: estados de cuenta, envío por correo/WhatsApp y cobranzas implementados; el envío masivo se rige por la política de riesgo.

### 7.14 Anular una orden de carga o un remito

**Usuario:** "Quiero anular orden de carga" o "anular remito" (con el registro que ya dijo, p. ej. su número).

- Por la decisión D-2026-12-17-08, ampliada a todas las acciones por D-2026-12-17-09, el asistente abre directamente la ventana pedida (anular orden de carga o anular remito) con el registro y los datos ya dichos.
- Los criterios de implementación completos están solo en §4.2 (propuestos, a validar antes de implementar); anular un remito sigue requiriendo autorización de administrador según la documentación vigente (§7.4).
- Circuito subyacente y deuda verificada en el código: las ventanas de anulación existen, pero el flujo está dentro de cada pantalla y depende de la fila seleccionada: `annul()` en `app/ui/desktop_app.py` y en `app/ui/load_order_workspace_restore_extension.py` para órdenes de carga, y `_annul_selected` en `app/ui/remittances.py` para remitos. Antes de que el asistente las use hay que poder abrir el flujo por registro (no solo por la fila seleccionada), con una única implementación compartida para la anulación de órdenes. Hasta entonces, este escenario describe la experiencia objetivo y no está implementado para el asistente.

## 8. Accesibilidad, ergonomía y validación visual

- Contraste y tamaños legibles (personal administrativo, uso prolongado); botones grandes para acciones frecuentes; no más de una acción primaria por bloque.
- Navegación completa por teclado en el compositor, la vista previa y las confirmaciones; foco visible; Escape cancela el diálogo sin confirmar.
- Mensajes de error claros, sin códigos técnicos como único texto; estados vacíos útiles ("Todavía no hay conversaciones. Probá: ¿qué choferes tengo disponibles?").
- Respetar branding y tema existentes (pruebas en tema claro/oscuro si el proyecto lo soporta).
- **Validación visual obligatoria** en 1638x969 y 1366x768 para cada pantalla nueva o modificada, con los estados vacío, con datos, cargando, error, sin permiso y proveedor deshabilitado; capturas con datos sintéticos (ver `VALIDATION.md`).
- Checklist UX previo de `docs/LOOP_ENGINEERING.md` completo antes de codificar cualquier pantalla de esta propuesta.

## 9. Qué no se hace en el centro de operaciones

- No se reimplementan formularios ni validaciones de las pantallas existentes.
- No se muestra SQL, nombres de tablas ni stack traces.
- No se ejecutan acciones sensibles sin confirmación explícita ni operaciones R4 sin autorización de administrador.
- No se cargan componentes de IA pesados en el arranque ni se bloquea la UI con llamadas al proveedor.
- No se envían datos a proveedores externos sin opt-in y sin aviso en el uso de adjuntos.
- No se reemplaza ni se oculta el menú, las pantallas ni la impresión tradicionales.
