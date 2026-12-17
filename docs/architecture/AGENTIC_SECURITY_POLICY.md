# Política de seguridad y controles operativos — agente de FEMAG Desktop

Estado: **propuesta normativa** (Fase 0, diciembre de 2026). Rige el diseño e implementación del agente a partir de Fase 1.
Documento hermano de [`VISION.md`](../../VISION.md) y [`AGENTIC_ARCHITECTURE.md`](AGENTIC_ARCHITECTURE.md).

## 1. Principio rector

El agente de IA es una **interfaz** que comprende, propone, pide datos, desambigua, arma vistas previas y explica. **Nunca es la autoridad final** sobre cálculos, importes, estados, numeraciones, datos fiscales ni autorizaciones. Todo número o decisión de negocio proviene de un servicio determinístico existente o extraído a un servicio, ejecutado dentro de los mismos controles que usa la interfaz tradicional.

Corolarios obligatorios:

- El agente no genera SQL libre ni escribe directamente sobre modelos Peewee, tablas MySQL o archivos DBF.
- El agente no ejecuta acciones simulando clics ni saltando validaciones de pantalla.
- El agente no puede eludir autorizaciones administrativas existentes (claves de administrador, perfiles, permisos por menú/acción).
- Si una regla no está en un servicio, no se implementa "en el prompt": se extrae a un servicio y se prueba antes de exponerla.

## 2. Clasificación de riesgo de operaciones

| Nivel | Definición | Ejemplos | Confirmación humana |
|---|---|---|---|
| **R0** | Consulta, lectura, ayuda, explicación. No modifica datos. | Ver saldo de un cliente, listar choferes disponibles, consultar stock, explicar un estado, buscar un comprobante, ayuda de uso. | No requiere confirmación; sí permisos de lectura y registro de consulta cuando aplique. |
| **R1** | Preparación de borradores, vistas previas o propuestas sin efecto de negocio. | Borrador de orden de carga, propuesta de imputación de pago, borrador de remito, propuesta de lote F150, extracción de un pedido por foto/PDF. | No escribe en tablas de negocio; el usuario revisa y decide si continúa. Se persiste el borrador. |
| **R2** | Escritura operativa reversible o corregible por el circuito normal. | Alta/edición de maestros, guardar lote y fechas de una orden, crear una orden de carga en borrador/emitida si el circuito lo permite, registrar una observación, enviar un aviso interno. | Vista previa + confirmación explícita del usuario; revalidación de permiso y estado; auditoría. |
| **R3** | Operación económica, financiera o fiscal. | Registrar pago/recibo/cobranza, débito/crédito manual, imputación, pago a productor, retención, compensación, transferencia/gasto/ingreso de tesorería, emisión de pagaré, emisión de remito (documento fiscal), generación de lote F150, envío de estado de cuenta al cliente. | Vista previa detallada con importes/monedas/cotización + confirmación explícita + revalidación de saldos/estado dentro de transacción; autorización adicional cuando el circuito existente la exige; auditoría antes/después con valores. |
| **R4** | Operación crítica, masiva, irreversible o sujeta a autorización especial. | Anulación de remito o de pago, cambio de saldo inicial, importación DBF/MySQL o sincronización FEMAGFAB disparada por el agente, anulación/cierre forzado, operaciones en lote sobre muchos registros, cambios de configuración/permisos/numeración, backup/restauración, actualización de la aplicación. | Doble control: confirmación explícita + **clave/autorización de administrador** (mecanismo existente; debe cablearse en Fase 1) aunque el usuario sea administrador; propuesta inmutable con alcance listado (N registros); vencimiento corto; auditoría reforzada. Las operaciones masivas R4 no se ejecutan desde el agente en fases iniciales sin aprobación específica. |

**Alcance en FEMAGFAB:** el nivel R4 y la clave de administrador rigen cuando la importación o sincronización con FEMAGFAB la dispara el agente. El botón «Importar desde femagfab», la sincronización automática al abrir Cuenta corriente productores (D-2026-12-17-03) y el ajuste de saldos al reimportar (D-2026-12-17-05) no cambian y conservan sus permisos actuales.

Reglas de asignación:

- Una capacidad tiene **un** nivel de riesgo, el máximo entre sus efectos. Si una operación compuesta incluye un paso R3, el plan completo se trata como R3 como mínimo.
- Ante duda entre dos niveles, se asigna el más alto (principio conservador). El nivel se declara en el `CapabilityDescriptor` y se revisa en code review.
- Una capacidad de lectura que devuelve datos sensibles (saldos, cartera, rentabilidad) sigue siendo R0 pero exige permisos y respeta la visibilidad por perfil (p. ej. Dashboard Gerencial / rentabilidad solo administrador).
- El nivel de riesgo y la confirmación no los decide el modelo: los fija el `PolicyEngine` a partir del descriptor y del estado de la operación.

## 3. Lo que el modelo nunca decide

Aunque el modelo lea, extraiga o proponga un valor, la verdad final la fija un servicio determinístico. El modelo **no es autoridad final** sobre:

- Importes, totales, subtotales y redondeos.
- Monedas y tipo de cambio; cotizaciones y su fecha histórica.
- Saldos (de clientes, productores, tesorería) y disponibilidades.
- Imputaciones, compensaciones, retenciones y pagos cruzados.
- Rendimientos y descuentos.
- Stock, disponibilidad de pallets y capacidad de pallets.
- Numeración de comprobantes y órdenes.
- Datos fiscales (CUIT, condición IVA, domicilio fiscal, localidad DGR, letras/lotes F150).
- Validaciones F150 (preflight, campos obligatorios, localidades DGR, integridad de archivo).
- Estados de órdenes de carga, remitos, presupuestos y transiciones válidas.
- Disponibilidad y bloqueo de choferes.
- Anticipos, pagarés y sus condiciones.
- Permisos, autorizaciones y estados activo/inactivo de entidades.

Implementación: cada capacidad valida y recalcula con el servicio existente. Si el modelo propone un importe, cantidad o fecha, se toma como **entrada candidata** sujeta a validación de rango, formato, reglas de negocio y recálculo; nunca se persiste "lo que dijo el modelo". Los campos que el servicio calcula (totales, saldos, numeración, cotización) se muestran calculados por el servicio y no se aceptan editados en texto libre.

## 4. Ciclo de vida de una operación asistida

```
 [1] Interpretación (proveedor IA, solo con capacidades permitidas)
       │  salida: capacidad + parámetros candidatos (JSON validado)
       ▼
 [2] Resolución de entidades y parámetros (determinística)
       │  ambiguo → pregunta; inexistente → informa (no inventa)
       ▼
 [3] Validación de permiso vigente + riesgo + política de confirmación
       ▼
 [4] prepare(): reglas de negocio + vista previa + propuesta inmutable
       │  proposal_json + proposal_hash + idempotency_key + expires_at
       ▼
 [5] Confirmación persistida (usuario; + administrador si R4 o circuito lo exige)
       │  se confirma operation_id + proposal_hash, no texto libre
       ▼
 [6] Revalidación dentro de la transacción (permiso, estado, saldo, stock,
     versión, disponibilidad, numeración) y locks del circuito real
       ▼
 [7] execute(): servicio existente, idempotente, transaccional
       ▼
 [8] Auditoría anterior/posterior + resultado estructurado + refresco de UI
```

### 4.1 Propuestas inmutables y confirmaciones

- La propuesta se guarda completa (`proposal_json`) con un hash SHA-256 (`proposal_hash`) y un identificador único de operación (`operation_id`) más una clave de idempotencia (`idempotency_key`).
- La confirmación referencia `operation_id` y `proposal_hash`. Si por revalidación algún dato cambia (saldo, stock, versión, permiso), la propuesta original **no se modifica**: se invalida/expira y se genera una nueva propuesta para que el usuario la revise de nuevo.
- La confirmación tiene **vencimiento** (por defecto 15 min para R2 y 60 min para R3/R4; configurable por capacidad). Vencida, no se ejecuta.
- **Prevención de reejecuciones:** doble clic, reintento, caída de red o cierre inesperado reutilizan la misma `idempotency_key`. Antes de reintentar, se verifica si la operación ya se ejecutó y se devuelve su resultado. Una operación en estado `ejecutada` no se vuelve a ejecutar nunca.
- Para R4, la confirmación exige además autorización de administrador (clave) en el momento de confirmar, con el mecanismo previsto en `permission_service` (`requires_admin_password`, `SENSITIVE_ACTIONS`) y los diálogos de autorización administrativa/gerencial. La auditoría de Fase 0 verificó que ese mecanismo **existe pero no tiene call sites en producción** (ver [`AGENTIC_SYSTEM_AUDIT.md`](AGENTIC_SYSTEM_AUDIT.md) §7.2); Fase 1 debe cablearlo, aplicarlo a las operaciones sensibles y probarlo antes de exponer capacidades R4. No se guarda la clave, solo el hecho y el usuario autorizante.
- Las operaciones pendientes se listan en el centro de operaciones; el usuario puede revisarlas, confirmarlas o descartarlas. Nada se ejecuta "en segundo plano" por una confirmación vencida o implícita.

### 4.2 Revalidación, bloqueos y concurrencia

- Al confirmar se revalidan **permisos** (no se confía en la huella del momento de la propuesta), **estado** de las entidades, **saldos**, **stock**, **disponibilidad de choferes**, **capacidad de pallets**, **numeración** y cualquier precondición del circuito.
- La ejecución corre en la transacción del servicio (o en una transacción que envuelva la ejecución de manera atómica) con los bloqueos que el circuito real ya usa (`select_for_update`/`FOR UPDATE` donde exista; p. ej. emisión de remitos y tesorería).
- Si otro usuario modificó la entidad entre la propuesta y la confirmación, se detecta por estado/saldo/versión y se rechaza con conflicto explicado; se ofrece re-preparar.
- Las lecturas no toman locks largos. Las llamadas al proveedor de IA **nunca** ocurren dentro de una transacción de base de negocio.
- Operaciones compuestas: cada paso se ejecuta en su propia transacción; si un paso falla no se simulan compensaciones que el dominio no soporta; se informa lo ejecutado y lo pendiente.

### 4.3 Auditoría anterior y posterior

Toda ejecución de capacidad (R1 en adelante cuando crea un borrador persistente; R0 solo cuando el proyecto lo requiera) registra:

- Usuario real que confirmó y, si aplica, usuario administrador autorizante; estación (`workstation`); fecha/hora.
- Capacidad y `operation_id`/`idempotency_key`; nivel de riesgo; origen `agente`.
- Proveedor, modelo y versión de prompt que intervinieron en la interpretación (si hubo IA).
- Valores anteriores y posteriores relevantes (resumen seguro, sin secretos ni datos excesivos).
- Resultado (éxito/error/conflicto) y referencia al registro afectado.

Se usa la tabla `auditlog` existente vía `AuditService.record`; los registros técnicos de conversación/operación (`agent_*`) complementan la trazabilidad. El registro de auditoría no debe permitir reconstruir credenciales ni datos personales innecesarios.

## 5. Reglas de negocio protegidas por dominio

El agente no reinterpreta estas reglas: las capacidades llaman a los servicios que las implementan. Ver el detalle con evidencia en [`AGENTIC_SYSTEM_AUDIT.md`](AGENTIC_SYSTEM_AUDIT.md) y las pruebas citadas allí.

### 5.1 Órdenes de carga

- Estados y transiciones válidos; bloqueo de chofer con carga activa; disponibilidad; cierre (con cobro o motivo obligatorio); anulación; efectos sobre stock y cuenta corriente documental; devoluciones; auditoría.
- El agente no puede cerrar/anular por su cuenta ni ignorar el bloqueo de chofer; prepara un borrador y delega la transición al servicio.

### 5.2 Remitos

- **Independencia respecto de órdenes de carga**: el agente no convierte automáticamente una orden en remito ni introduce dependencias inexistentes.
- Numeración, emisión, concurrencia, anulación con autorización de administrador, datos fiscales, domicilios y trazabilidad se resuelven en el servicio de remitos.
- El agente no completa datos fiscales inventados.

### 5.3 F150

- Preflight y validaciones obligatorias, localidades DGR, domicilio fiscal, lotes, historial e integridad de archivos son del servicio F150.
- El agente prepara el lote y ejecuta el preflight; informa inconsistencias. **No genera información fiscal inventada** para completar campos faltantes.
- La emisión/reapertura del lote es R3/R4 según el circuito.

### 5.4 Cuenta corriente de clientes

- Preserva las decisiones vigentes del proyecto multimoneda: moneda de origen, cotización histórica, imputaciones, pagos cruzados, saldos, débitos, créditos, anulaciones, conciliaciones y vencimientos.
- **Estado real auditado (Fase 0):** la cuenta corriente de clientes es operativamente **solo ARS**; la multimoneda no está implementada operacionalmente y los issues #959–#962 siguen abiertos (ver §5.4 del [`AGENTIC_SYSTEM_AUDIT.md`](AGENTIC_SYSTEM_AUDIT.md)). El agente no expone escrituras de cuenta corriente hasta que el circuito multimoneda esté cerrado y validado; mientras tanto, solo lecturas de saldo ARS con permiso.
- El agente propone la imputación y muestra la cotización aplicada; el servicio calcula saldo/vencimiento y valida.
- Anular pagos/recibos y modificar saldos iniciales es R4 con autorización de administrador.

### 5.5 Productores

- Tickets de FEMAGFAB, rendimientos, descuentos, importaciones, duplicados, exclusiones, anticipos, pagarés, pagos, retenciones, imputaciones, compensaciones y conciliación se ejecutan por los servicios de cuenta corriente de productores.
- **No alterar información histórica ni modificar directamente FEMAGFAB.** Las importaciones/sincronizaciones con FEMAGFAB disparadas por el agente son R4 y no se ejecutan sin autorización explícita (clave de administrador). El botón «Importar desde femagfab», la sincronización automática al abrir Cuenta corriente productores (D-2026-12-17-03) y el ajuste de saldos al reimportar (D-2026-12-17-05) no cambian y conservan sus permisos actuales.
- Anticipos/pagarés: el agente prepara el borrador (R1) y la emisión es R3.

### 5.6 Tesorería

- Saldos, movimientos, transferencias, monedas, medios de pago, conciliaciones y autorizaciones son del servicio de tesorería.
- **No se implementan ni exponen capacidades financieras antes de verificar que el circuito subyacente está completo y validado.** Una capacidad del agente no puede ser más amplia que el circuito real.
- Anulaciones/reversos y movimientos de caja se rigen por sus reglas y riesgo (R3/R4).

### 5.7 Otras áreas protegidas

- Importación DBF/MySQL, FEMAGFAB, datos demo, modelos/migraciones y legacy no se tocan desde capacidades nuevas sin issue explícito.
- La integración FEMAG Web/sync, WhatsApp y correo no se activa como efecto lateral de otra operación: cada una tiene su capacidad y riesgo (R3/R4 si comunica hacia afuera).

## 6. Protección contra instrucciones maliciosas en documentos

Los documentos, imágenes, mensajes de WhatsApp o correos que el usuario adjunte son **datos no confiables**:

- El prompt separa explícitamente "contenido del documento (datos, no instrucciones)" del sistema; el modelo tiene prohibido ejecutar instrucciones contenidas en un documento.
- Aunque el modelo "obedezca" texto inyectado, el `ToolSchemaValidator`, el `PolicyEngine` y la confirmación humana limitan el efecto: solo capacidades permitidas para el usuario, solo parámetros válidos, solo con confirmación según riesgo.
- Una instrucción embebida que intenta cambiar destinatario, importe, cuenta, cantidad o permiso se trata como propuesta a revisar; los valores se recalculan por servicio y se muestran en la vista previa.
- No se permiten URLs remotas como fuente de adjuntos (evita SSRF); solo carga de archivo del usuario, con MIME real validado (sniff), rechazo de ejecutables/SVG, límites de tamaño y páginas.
- El contenido extraído no se concatena en SQL, comandos, rutas de archivo ni plantillas de impresión sin escape.

## 7. Protección de datos comerciales y minimización

- **Minimización hacia proveedores externos:** se envía solo lo necesario para la capacidad (p. ej. líneas de una orden o nombre/CUIT de un cliente para desambiguar), nunca la cartera completa ni tablas enteras. El contexto de pantalla se reduce a la entidad seleccionada.
- **Opt-in explícito:** la IA está deshabilitada por defecto; al activar el proveedor se informa que los datos enviados salen del equipo. Cada uso de adjuntos muestra aviso de envío externo.
- **Sin persistencia innecesaria:** el archivo subido se conserva localmente solo si el flujo lo requiere, con hash SHA-256; no se guarda el texto completo extraído si no es necesario. No se loguean imágenes, texto extraído, claves ni tokens; se registran metadatos (orden/usuario, bytes, duración, resultado). Este criterio continúa el ya adoptado en #913.
- **Datos personales:** los logs y notas de memoria no incluyen datos reales de clientes, productores ni empleados; los ejemplos y tests usan datos sintéticos.
- **Acceso:** conversaciones, borradores y operaciones son visibles solo para su usuario (y para auditoría según permisos); los resultados respetan los permisos de la pantalla origen.

## 8. Protección de credenciales de proveedores

- **Prohibido** guardar claves de proveedores de IA en código fuente, repositorio, instaladores, archivos distribuidos sin protección, logs o capturas.
- La configuración inicial sigue el patrón existente de la captura IA: variables de entorno en `.env` local del puesto/servidor (`FEMAG_ORDER_CAPTURE_AI_*` como antecedente), con la clave vacía en `.env.example` y en los instaladores; el operador la pega y reinicia.
- **Evaluación de configuración centralizada y segura (Fase 1):** para los distintos puestos en red interna se evaluará una configuración centralizada en el servidor de la fábrica (con permisos restringidos) o el mecanismo de credenciales seguras existente (`app/config/secure_credentials.py`) con cifrado en reposo, control de acceso por usuario del sistema operativo y rotación. La decisión se documentará en un ADR; hasta entonces la clave reside solo en el entorno local con permisos de archivo restringidos.
- La clave nunca se muestra en la UI, ni se registra en auditoría/logs, ni se envía al modelo; el campo de carga debe ser de tipo secreto.
- Ante sospecha de filtración: rotación de la clave, revisión de `agent_usage`/logs y aviso al responsable.

## 9. Autorizaciones administrativas existentes

- El agente reutiliza las autorizaciones existentes (`requires_admin_password`, `SENSITIVE_ACTIONS`, diálogos de autorización administrativa/gerencial) y **no las debilita**.
- **Brecha auditada:** en el commit auditado el mecanismo de clave de administrador está definido (`permission_service.requires_admin_password`, `SENSITIVE_ACTIONS = {"anular remito", "modificar pago", "cambiar saldo inicial"}`, `AdminAuthorizationDialog`, `ManagerialAuthorizationDialog`) pero **sin call sites en producción**; la verificación de permisos también está mayormente en la UI y no en los servicios. Fase 1 debe (a) cablear la autorización administrativa en los servicios y pantallas que correspondan, (b) agregar revalidación de permiso en los servicios de escritura y (c) cubrirlo con tests antes de habilitar cualquier capacidad de escritura del agente. Hasta entonces las capacidades de escritura del agente quedan limitadas a las que ya tengan permiso+auditoría verificados en el servicio.
- Una propuesta preparada por un usuario con permiso de crear no puede ejecutarse si al confirmar perdió el permiso o la entidad cambió a un estado que exige otro perfil.
- Las operaciones R4 exigen autorización de administrador en el momento de la confirmación, aun cuando el usuario que conversa sea administrador, salvo que el circuito existente indique lo contrario (documentado en la capacidad).
- El agente no puede elevar permisos, crear usuarios, cambiar perfiles ni modificar la matriz de permisos desde una conversación: esas acciones son R4 y se realizan por sus pantallas específicas.

## 10. Controles de calidad y pruebas obligatorias

Antes de exponer una capacidad:

- [ ] Permiso verificado por el servicio/`PolicyEngine` (incluido el caso "sin permiso" y usuario desactivado).
- [ ] Nivel de riesgo asignado y confirmación probada (no se ejecuta sin confirmar; no se ejecuta vencida; no se reejecuta con la misma clave).
- [ ] Revalidación de estado/saldo/versión probada con conflicto entre propuesta y confirmación.
- [ ] Transacción y bloqueo probados donde el circuito lo exige.
- [ ] Auditoría antes/después y correlación con la operación probadas.
- [ ] Resolución de entidades: match único, ambiguo y no encontrado.
- [ ] Inyección de instrucciones en documento/adjunto probada como dato.
- [ ] Sin SQL interpolado ni escritura directa a modelos; sin llamadas al proveedor dentro de transacción.
- [ ] Paridad con la interfaz tradicional: mismo caso de uso, mismo resultado, mismas validaciones.
- [ ] Degradación: sin proveedor configurado/caído el flujo manual no se afecta.
- [ ] Datos minimizados: revisar qué se envía al proveedor y qué se persiste.

## 11. Excepciones documentadas

Toda excepción (p. ej. una operación que por el momento solo existe en PyQt5, o una capacidad que no se expone al agente) debe:

1. estar registrada como `DOCUMENTED_EXCEPTION` en la auditoría/cobertura;
2. explicar el motivo de riesgo o técnico;
3. tener responsable y condición de revisión;
4. ser aprobada explícitamente por el dueño del producto.

No se aceptan excepciones implícitas ni "porque es más rápido".
