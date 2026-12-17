# VISIÓN — FEMAG Desktop

> Documento de referencia obligatorio —una vez aprobado por el dueño del producto— para cualquier agente de desarrollo, revisión o diseño que trabaje sobre FEMAG Desktop. Toda decisión de producto, arquitectura, experiencia de usuario o validación debe ser coherente con esta visión. Ante una contradicción entre un pedido puntual y este documento, se hace explícita la contradicción y se resuelve con el dueño del producto antes de implementar.

Estado: **propuesta, pendiente de aprobación del dueño** (P-2026-12-17-01 en la memoria Vogel; diciembre de 2026).
Iniciativa: **Agentic First** (tracking [#1074](https://github.com/oscarvogel/femag_desktop/issues/1074)).
Filosofía compartida conceptualmente con **Vogel-Flotas** y **FASA ERP Web**, manteniendo arquitecturas, reglas de negocio y repositorios independientes.

---

## 1. Visión oficial

Convertir FEMAG Desktop en una plataforma de gestión industrial, comercial, logística y administrativa **nativamente agéntica**, donde cada usuario pueda realizar toda su jornada laboral desde un único espacio de trabajo inteligente, interactuando mediante lenguaje natural, voz, documentos e imágenes.

El usuario no debe conocer la estructura interna del sistema, navegar por múltiples menús ni memorizar procedimientos administrativos.

Debe poder expresar qué necesita, y el sistema debe comprenderlo, solicitar la información faltante, resolver ambigüedades, presentar resultados y ejecutar las operaciones de manera segura, controlada y auditable.

La inteligencia artificial será una de las interfaces principales del sistema, sin sustituir las reglas de negocio, los controles administrativos ni las interfaces tradicionales.

La plataforma debe preservar la continuidad operativa de la fábrica, incluso cuando el proveedor de inteligencia artificial o la conexión a Internet no estén disponibles.

**El objetivo es que un usuario pueda ingresar a FEMAG Desktop por la mañana, abrir el agente y realizar toda su jornada laboral desde esa única pantalla.**

**El usuario dice qué necesita. FEMAG sabe cómo hacerlo.**

---

## 2. Misión

Hacer que la operatoria diaria de FEMAG —desde la consulta de una cuenta corriente hasta la preparación de una orden de carga, un remito o un pago a productor— sea accesible en el lenguaje del usuario, sin sacrificar ninguna regla de negocio, control administrativo, permiso, trazabilidad ni capacidad de auditoría ya construida.

La misión se cumple cuando:

- la misma lógica de negocio atiende a la interfaz tradicional PyQt5 y a la interfaz agéntica;
- cada nueva funcionalidad nace con sus casos de uso, permisos, validaciones y contratos estructurados listos para ambas interfaces;
- el agente propone, explica y ejecuta dentro de circuitos determinísticos ya validados, y nunca es la autoridad final sobre cálculos, importes, estados o numeraciones;
- la fábrica puede seguir operando con las pantallas tradicionales aunque el proveedor de IA o Internet no estén disponibles.

---

## 3. Principios

1. **Agentic First.** Toda funcionalidad de negocio nueva o modificada se diseña contemplando dos interfaces —PyQt5 y agéntica— sobre los mismos casos de uso, reglas de negocio, permisos y validaciones.
2. **Una única lógica de negocio.** El agente no duplica cálculos ni servicios: reutiliza los servicios existentes y, cuando la lógica vive en la UI, se extrae a un caso de uso reutilizable antes de exponerla.
3. **La IA es interfaz, no autoridad.** La IA comprende, propone, desambigua y explica; los cálculos, validaciones, saldos, numeraciones, estados fiscales y autorizaciones los resuelven servicios determinísticos.
4. **Seguridad y auditoría por diseño.** Ninguna operación asistida por IA elude permisos, autorizaciones administrativas, transacciones ni auditoría. El agente no ejecuta SQL arbitrario ni escribe directamente sobre modelos Peewee, tablas MySQL o archivos DBF.
5. **Continuidad operativa.** La aplicación tradicional —y sus flujos críticos— debe seguir funcionando aunque la IA falle, tarde o no esté configurada. La IA se carga de forma perezosa y no afecta el arranque.
6. **Lo simple primero.** Soluciones simples, explícitas y fáciles de validar. No se introducen microservicios, Redis, brokers, bases vectoriales ni frameworks agénticos sin una necesidad comprobada.
7. **Arquitectura existente.** Se mantienen Python, PyQt5, Peewee, MySQL y la arquitectura de escritorio. No se migra a web como consecuencia de esta iniciativa. `pyqt5libs` es una dependencia externa: no se modifica desde este repositorio.
8. **Áreas protegidas.** Remitos reales, F150 real, importación DBF/MySQL, lógica pesada de liquidaciones, legacy, datos demo, modelos/migraciones y pantallas fuera del flujo pedido no se tocan sin issue explícito, validación concreta y riesgo de negocio documentado.
9. **Evidencia y trazabilidad.** Todo cambio entra por issue chico, rama propia y PR revisable; las validaciones se ejecutan y se registran con resultados reales. No se inventan resultados ni porcentajes de cobertura.
10. **Progresión medida.** La cobertura agéntica se amplía por fases pequeñas y verificables, sin abrir decenas de issues ni prometer capacidades inexistentes.

---

## 4. Objetivos estratégicos

| Objetivo | Resultado esperado |
|---|---|
| Formalizar la dirección Agentic First | Visión, regla de trabajo, Definition of Done, auditoría, arquitectura, seguridad, UX y roadmap propuestos para aprobación del dueño. |
| Conocer la realidad antes de construir | Inventario verificado de operaciones reales del sistema y de la infraestructura de IA existente. |
| Evitar un segundo motor de IA | Reutilizar `order_capture_ai_service.py` y `global_search_service.py` según su alcance real, sin asumirlos como agente general. |
| Construir una base segura | Orquestador con contratos estructurados, permisos, contexto, confirmaciones, idempotencia, transacciones y auditoría. |
| Recuperar el tiempo del usuario | Cada vez más tareas diarias resolubles desde conversación, voz o documentos, con vistas previas y confirmaciones según riesgo. |
| Medir la cobertura sin adornos | Métricas calculadas solo sobre operaciones verificadas; brechas declaradas como deuda. |
| No romper la fábrica | La aplicación tradicional y los flujos críticos siguen operativos; las regresiones tienen prioridad. |

---

## 5. Experiencia de usuario objetivo

### 5.1 El centro de operaciones

El usuario entra a FEMAG Desktop por la mañana y abre el **centro de operaciones IA**: un espacio de trabajo único —no una simple ventana de chat— desde el que puede conversar, revisar historial, retomar operaciones pendientes, ver borradores, actividad, alertas y acciones sugeridas, y contar con formularios dinámicos, tablas, gráficos, reportes, impresión y navegación a registros relacionados.

### 5.2 El agente entiende, pregunta y propone

Ante una expresión como *"Prepará una carga de 28 toneladas de fécula para González"*, el agente:

1. identifica cliente, producto, presentación y datos faltantes;
2. consulta disponibilidad real (stock, choferes, pallets) mediante servicios existentes;
3. pide lo que falte y desambigua cuando corresponde;
4. arma un borrador o vista previa estructurada;
5. solicita la confirmación que exige el nivel de riesgo;
6. ejecuta por los mismos casos de uso que usa la pantalla tradicional;
7. devuelve un resultado estructurado navegable y auditado.

### 5.3 El asistente contextual

Desde cualquier pantalla tradicional, el usuario puede pedir por ejemplo *"mostrame lo que debe"* mientras consulta un cliente. El agente usa el contexto de pantalla —siempre que sea inequívoco y autorizado—, responde con datos reales y permite continuar una operación iniciada en conversación en el formulario tradicional, o viceversa. No se duplican formularios ni validaciones.

### 5.4 Cuándo la IA no está disponible

Si el proveedor de IA no está configurado, no responde o no hay Internet, el agente lo dice con claridad, muestra el motivo y el flujo manual sigue funcionando exactamente como hoy. La ausencia de IA nunca bloquea un circuito operativo.

### 5.5 Lo que el usuario nunca ve

- SQL generado por el modelo.
- Escrituras directas sobre la base.
- Automatización de clics simulando al operador.
- Errores técnicos sin explicación ni acción sugerida.
- Datos inventados para "completar" campos fiscales, importes o entidades.

---

## 6. Criterios de éxito

La transformación se evalúa con evidencia verificable, no con percepciones:

1. **Cobertura verificada.** Existe un inventario fechado de operaciones reales y una clasificación de cobertura agéntica (`AGENT_READY`, `REUSABLE_USE_CASE`, `REQUIRES_ADAPTER`, `REQUIRES_REFACTOR`, `REQUIRES_NEW_USE_CASE`, `LEGACY_OWNED`, `SECURITY_BLOCKED`, `NOT_IMPLEMENTED`, `DOCUMENTED_EXCEPTION`). Los porcentajes se calculan solo sobre operaciones verificadas.
2. **Paridad funcional.** Cada funcionalidad con cobertura agéntica ofrece el mismo resultado, permisos y validaciones por la pantalla tradicional y por el agente; las pruebas de paridad lo demuestran.
3. **Seguridad operativa.** Ninguna escritura del agente se ejecuta sin permiso vigente, revalidación de estado/saldo, confirmación según riesgo, transacción e idempotencia; toda operación queda auditada antes y después.
4. **Continuidad.** La suite completa, el `compileall`, el smoke y las pantallas tradicionales siguen funcionando sin el proveedor de IA configurado; el arranque no se degrada por infraestructura de IA no utilizada.
5. **Tiempo ganado.** Los casos de uso de referencia (orden de carga, pedido por WhatsApp, disponibilidad de choferes, remito, F150, cobranza multimoneda, cuenta corriente, pago a productor, pagaré, producción, gerencia, tesorería, operación compuesta) pueden completarse desde el centro de operaciones con revisión humana donde corresponda.
6. **Deuda visible.** Cada operación sin cobertura agéntica tiene una razón clasificada y una tarea concreta de refactor o caso de uso nuevo, sin maquillar métricas.
7. **Cero regresiones.** La iniciativa no desplaza la resolución de regresiones operativas; reparar lo roto y validar el flujo tiene prioridad sobre agregar capacidades.

---

## 7. Evolución progresiva

La visión se alcanza por fases chicas, verificables y compatibles con LOOP FEMAG. El detalle vive en [`docs/architecture/AGENTIC_ROADMAP.md`](docs/architecture/AGENTIC_ROADMAP.md).

| Fase | Foco | Resultado |
|---|---|---|
| 0 | Visión y auditoría | Documentación estratégica, inventario real, arquitectura, seguridad, UX y roadmap propuestos para aprobación del dueño. |
| 1 | Infraestructura y seguridad | Proveedor de IA, catálogo de capacidades, contexto, permisos, auditoría, confirmaciones e idempotencia. |
| 2 | Centro de operaciones | Pantalla principal, conversaciones, resultados estructurados, contexto de pantallas y ayuda. |
| 3 | Consultas operativas | Clientes, productos, choferes, órdenes, remitos, stock y cuenta corriente. |
| 4 | Inteligencia gerencial | Ventas, despachos, rentabilidad, producción, rendimientos, recompra y cartera. |
| 5 | Operaciones comerciales | Presupuestos, pedidos, órdenes de carga, pallets y borradores. |
| 6 | Remitos y F150 | Preparación, validaciones, emisión autorizada, lotes e impresión. |
| 7 | Cuenta corriente de clientes | Cobranzas, recibos, imputaciones, monedas y cotizaciones. |
| 8 | Productores y tesorería | Tickets, anticipos, pagarés, pagos, cajas, bancos y transferencias. |
| 9 | Producción y stock | Partes, ingreso de materia prima, inventario, conteos y rendimientos. |
| 10 | Automatización y cobertura integral | Proactividad, operaciones compuestas, cobertura restante, pruebas de paridad y controles CI. |

Reglas de evolución:

- No se avanza a una fase siguiente si el flujo de la fase actual está roto (Regla 8 de `AGENTS.md`).
- Cada fase se divide en issues chicos con alcance, criterios de aceptación y validaciones; no se abren decenas de issues simultáneamente.
- Mientras exista deuda de cobertura agéntica, toda funcionalidad nueva registra esa deuda; cuando la infraestructura esté disponible se exige cobertura efectiva de forma progresiva.
- Las correcciones urgentes y regresiones no se bloquean por la ausencia temporal de infraestructura agéntica.

---

## 8. Qué significa esto para quien desarrolla

- Antes de codificar una funcionalidad de negocio, preguntarse: ¿cuál es el caso de uso reutilizable?, ¿qué contrato estructurado devuelve?, ¿qué permiso y contexto requiere?, ¿qué riesgo tiene?, ¿cómo se confirma?, ¿cómo se audita?, ¿cómo se prueba la paridad entre PyQt5 y el agente?
- No construir atajos que salteen servicios, permisos o auditoría "porque es más rápido".
- No exponer al agente operaciones cuyo circuito de negocio subyacente no esté completo y validado (por ejemplo, capacidades financieras antes de que tesorería esté cerrada).
- Documentar la decisión cuando cambie arquitectura, dependencias, persistencia, integraciones o despliegue.
- Mantener este documento como referencia obligatoria una vez aprobado por el dueño: si una propuesta se aparta de la visión, se justifica explícitamente y se aprueba antes de avanzar.

---

## 9. Documentos relacionados

- [`AGENTS.md`](AGENTS.md) — reglas de trabajo, Agentic First y Definition of Done.
- [`docs/architecture/AGENTIC_SYSTEM_AUDIT.md`](docs/architecture/AGENTIC_SYSTEM_AUDIT.md) — auditoría funcional exhaustiva e IA existente.
- [`docs/architecture/AGENTIC_ARCHITECTURE.md`](docs/architecture/AGENTIC_ARCHITECTURE.md) — arquitectura agéntica propuesta.
- [`docs/architecture/AGENTIC_SECURITY_POLICY.md`](docs/architecture/AGENTIC_SECURITY_POLICY.md) — seguridad y controles operativos.
- [`docs/architecture/AGENTIC_WORKSPACE_UX.md`](docs/architecture/AGENTIC_WORKSPACE_UX.md) — centro de operaciones y asistente contextual.
- [`docs/architecture/AGENTIC_ROADMAP.md`](docs/architecture/AGENTIC_ROADMAP.md) — fases, dependencias y criterios de aceptación.
- [`VALIDATION.md`](VALIDATION.md) — matriz de validaciones por tipo de cambio.
- [`docs/LOOP_ENGINEERING.md`](docs/LOOP_ENGINEERING.md) — loops de trabajo vigentes.
