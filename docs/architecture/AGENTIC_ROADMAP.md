# Roadmap de implementación — FEMAG Desktop Agentic First

Estado: **propuesta de Fase 0** (diciembre de 2026), derivada de la auditoría de [`AGENTIC_SYSTEM_AUDIT.md`](AGENTIC_SYSTEM_AUDIT.md), la arquitectura de [`AGENTIC_ARCHITECTURE.md`](AGENTIC_ARCHITECTURE.md), la política de [`AGENTIC_SECURITY_POLICY.md`](AGENTIC_SECURITY_POLICY.md) y la UX de [`AGENTIC_WORKSPACE_UX.md`](AGENTIC_WORKSPACE_UX.md). El dueño aprobó la visión el 17/12/2026 (D-2026-12-17-07 en la memoria Vogel). Las decisiones de §6 siguen abiertas.

Tracking: [#1074](https://github.com/oscarvogel/femag_desktop/issues/1074) · Issue documental: [#1075](https://github.com/oscarvogel/femag_desktop/issues/1075)

## 1. Principio de orden y por qué se reordena

El pedido original proponía fases por dominio (leer, escribir, remitos, F150, tesorería, etc.). La auditoría cambia el orden por evidencia:

1. **La seguridad no está en los servicios, está en la UI.** Exponer cualquier escritura antes de revalidar permisos dentro de los servicios y de cablear la autorización administrativa (hoy definida pero sin call sites en producción) crea un bypass del control de perfil.
2. **La auditoría no es automática.** Un agente que invoque servicios sin wrapper de ejecución puede ejecutar operaciones sin traza completa.
3. **La concurrencia no es homogénea.** Las secuencias de órdenes, presupuestos, remito interno y F150 usan lectura-modificación-escritura; hay una carrera potencial en la numeración de recibos de cliente. El agente agrega un actor más concurrente.
4. **La UX y la lectura no requieren permisos de escritura.** Primero se arma el centro de operaciones, luego lecturas R0 con permiso revalidado y resolución de entidades; recién después escrituras.
5. **Hay circuitos incompletos en el mundo real:** la cuenta corriente multimoneda no está operativa (#959–#962), tesorería no tiene permiso/auditoría internos, el épico #1042 sigue abierto y FEMAGFAB/DBF son áreas protegidas. El agente **no puede ser más amplio que el circuito real**.
6. **Las features nuevas van apagadas por defecto** hasta que el administrador las autorice (preferencia operativa vigente): cada fase entra con flag en OFF, habilitable por proceso/puesto, y la decisión del admin sobrevive a los despliegues.

## 2. Resumen de fases

| Fase | Objetivo | Depende de | Riesgo principal | Cobertura esperada al cerrar |
|---|---|---|---|---|
| **0** | Visión, auditoría, arquitectura, seguridad, UX, roadmap (este PR) | — | Dirección no aprobada | 0 operaciones expuestas (inventario de 121 auditadas) |
| **1** | Fundaciones: actor/permisos/admin auth, puerto IA, catálogo de capacidades, persistencia, política/confirmación, hardening | Fase 0 aprobada | Doble implementación de permisos o romper flujos existentes | 0 operaciones expuestas; 1 capacidad técnica interna (smoke) |
| **2** | Centro de operaciones y asistente contextual (shell UX) | Fase 1 | UI comprimida a 1638x969/1366x768; bloqueo del hilo UI | 1 capacidad R0 piloto detrás de flag |
| **3** | Lecturas R0 y resolución de entidades | Fases 1–2 | Fuga de datos por permisos o búsqueda sin filtro | Lecturas de maestros, órdenes, remitos, stock, cartera ARS, tesorería ARS, informes |
| **4** | Lectura gerencial y sensible (permisos reforzados) | Fase 3 | Exposición de rentabilidad/cartera a perfiles sin permiso | Dashboard gerencial y rentabilidad con control de visibilidad |
| **5** | Borradores R1 y escrituras comerciales R2 | Fases 1–3 + refactors de permiso/auditoría | Duplicados, estados inconsistentes, secuencias RMW | Presupuestos y órdenes en borrador/edición, trazabilidad de lote/fechas |
| **6** | Remitos y F150 (R3/R4; área protegida) | Fase 5 + aprobación explícita | Documento fiscal, numeración, anulaciones | Emisión de remito con revalidación; F150 solo preflight salvo aprobación |
| **7** | Cuenta corriente de clientes (R3/R4, solo ARS) | Fase 5 + fix concurrencia + multimoneda (#959–#962) para moneda extranjera | Duplicar pagos o alterar saldos | Pagos/anulaciones ARS con idempotencia y doble control |
| **8** | Productores y tesorería (R3/R4) | Fase 5 + cierre #1042 + #1068 + refactor tesorería | Impacto financiero, conciliación legacy | Pagos/compensaciones/pagarés y tesorería con permiso+auditoría |
| **9** | Producción y stock (R2/R3/R4) | Fase 5 + refactor permisos/auditoría + acceso a pantalla | Inventario y costos | Conteo, ingreso de materia prima, partes de producción |
| **10** | Proactividad, operaciones compuestas, métricas y controles de cobertura/CI | Fases 3–9 estables | Autonomía excesiva, costo, regresiones | Cobertura medida y controlada; avisos proactivos opt-in |

**Regla de avance (LOOP FEMAG regla 8):** no se abre una fase si la anterior tiene acciones básicas rotas o criterios de aceptación sin cumplir. Cada fase se divide en issues chicos; no se avanza a la siguiente feature si el flujo actual no está validado de punta a punta.

## 3. Fases en detalle

### Fase 0 — Visión, auditoría y diseño (este entregable)

- **Entregables:** `VISION.md`; actualización de `AGENTS.md` (regla Agentic First + Definition of Done, sin debilitar el LOOP), `README.md`, índices (`docs/README.md`, `docs/architecture/README.md`), `plan_implementacion.md`, `VALIDATION.md`; `AGENTIC_SYSTEM_AUDIT.md`, `AGENTIC_ARCHITECTURE.md`, `AGENTIC_SECURITY_POLICY.md`, `AGENTIC_WORKSPACE_UX.md`, `AGENTIC_ROADMAP.md`; issues #1074/#1075; PR documental; registro en memoria Vogel.
- **Sin código, sin UI, sin migraciones, sin datos, sin cambios en áreas protegidas.**
- **Validaciones:** `git diff --check`, suite completa `pytest`, `compileall app webapp`, `app.main --smoke`; sin capturas (no hay cambio UI). Resultados en §8 de la auditoría y en el PR.
- **Criterios de aceptación:** los 5 documentos de arquitectura existen y son coherentes entre sí; `VISION.md` y `AGENTS.md` se referencian; la auditoría declara commit/árbol/fecha, cobertura real (0/121), brechas y limitaciones; no se tocó código ni áreas protegidas; PR sin auto-merge.
- **Salida:** aprobación del dueño sobre alcance, orden de fases y decisiones abiertas (§6). Hasta entonces no se inicia Fase 1.

### Fase 1 — Fundaciones técnicas y de seguridad (sin exponer escrituras)

**Objetivo:** tener un orquestador mínimo, seguro y observable, capaz de ejecutar **una capacidad interna de prueba** sin habilitar operaciones de negocio al usuario final.

**Dependencias:** Fase 0 aprobada. Decisiones de §6 resueltas al menos para proveedor inicial, selección de herramientas (JSON estricto vs function calling), retención y límites de consumo.

**Entregables (issues sugeridos, no creados):**

1. **1A — Actor, permisos y autorización administrativa en servicios priorizados.**
   - Contexto de actor explícito (`ActorContext` con `user_id`, perfil, `workstation`, sesión) que viaje a los servicios sin romper firmas actuales (adaptador compatible).
   - Revalidación de permiso dentro de los servicios de escritura priorizados de Fases 5–7: `LoadOrderService`, `LoadOrderOperationService`, `LoadOrderClosureService`, `LoadOrderTraceabilityService`, `BudgetService`/`BudgetStockService`, `RemittanceService` (incluida anulación), `ClientPaymentService`, `ClientManualDebitService`, `ClientManualCreditService`, `ClientOpeningBalanceService`.
   - Cablear `requires_admin_password`/`AuthService.authorize_administrator`/diálogo de autorización para las acciones sensibles (`SENSITIVE_ACTIONS`) y definir el doble control R4; tests de autorización otorgada/denegada.
   - Tests negativos por rol ("sin permiso", usuario inactivo, perfil cambiado entre propuesta y confirmación).
2. **1B — Puerto `AIProvider`, catálogo de capacidades y persistencia.**
   - Extraer de `order_capture_ai_service` la llamada al proveedor detrás de `AIProvider` (protocolo compatible OpenAI como primera implementación, sin imponer proveedor único al dominio); conservar contrato JSON estricto y validación determinística; añadir versionado de prompt y registro de uso (tokens/duración/modelo/proveedor, sin contenido).
   - `CapabilityRegistry` y `CapabilityDescriptor` tipados; `ToolSchemaValidator`; `PolicyEngine` con matriz R0–R4; `EntityResolver` inicial (normalización de acentos, permisos, paginación).
   - Tablas `agent_conversation`, `agent_message`, `agent_draft`, `agent_operation`, `agent_confirmation`, `agent_usage` (nombres propuestos; definir en 1B) creadas con el patrón idempotente de `schema.py` + tests de creación/ rollback; **sin migraciones destructivas**.
   - `OperationService`: propuesta inmutable (`proposal_json`, `proposal_hash`, `expires_at`), máquina de estados (`preparada → confirmada → ejecutada/fallida/expirada/descartada`), idempotencia, revalidación y auditoría antes/después vía `AuditService`.
3. **1C — Hardening de concurrencia y base.**
   - Corregir numeración de recibos de cliente (`_next_receipt_number`: eliminar `save()` incondicional post-CAS), llevar `NumberSequence` RMW de órdenes/presupuestos/remito interno/F150 a CAS o `FOR UPDATE`, y unificar transacción de `LoadOrderOperationService.annul` (estado + reverso contable + reverso de stock).
   - Timeouts de conexión/lectura/escritura en MySQL; cierre explícito de conexión en workers; revisar reversión de stock de devoluciones al reabrir cierre.
   - Job/tests MySQL reales para concurrencia (documentar cómo se ejecutan; no necesariamente en cada PR, sí como validación obligatoria de 1C).
4. **1D — Carga diferida y ejecución asíncrona.**
   - Diferir importaciones pesadas de `desktop_app` (arranque ~1,5 s) sin romper extensiones; worker genérico para capacidades del asistente (`QRunnable`/cola con señal) que nunca corre en el hilo UI ni dentro de transacción de negocio.

**Riesgos:** romper flujos existentes al mover permisos a servicios (mitigación: adaptador compatible, tests existentes + nuevos, feature flag); doble fuente de permisos (mitigación: una sola función `PermissionService` y un solo contexto); introducir abstracción de proveedor demasiado pronto (mitigación: implementación fina, sin framework de agentes).

**Pruebas y validaciones:** suite completa; `compileall`; `--smoke`; tests unitarios de política/confirmación/expiración/idempotencia/revalidación; tests negativos de permisos; tests de concurrencia MySQL reales (WSL/MariaDB o MySQL de prueba con `FEMAG_TEST_MYSQL_*`); prueba manual/CLI de una capacidad interna R0 con proveedor deshabilitado (degradación) y habilitado.

**Criterios de aceptación:** ninguna operación de negocio queda expuesta al usuario; toda capacidad interna registrada exige permiso, riesgo, auditoría y tests; `requires_admin_password` deja de ser código sin call sites; la suite y el smoke pasan; la memoria y la documentación se actualizan.

### Fase 2 — Centro de operaciones y asistente contextual (shell UX)

**Objetivo:** construir la interfaz del [`AGENTIC_WORKSPACE_UX.md`](AGENTIC_WORKSPACE_UX.md): centro de operaciones, bandeja de pendientes, compositor, vistas previas dinámicas, adjuntos y estados — **sin habilitar todavía escrituras reales**, salvo una lectura piloto R0 detrás de flag OFF.

**Dependencias:** Fase 1 completa; decisión sobre panel contextual vs diálogo; decisión de voz/adjuntos aprobada para esta fase.

**Entregables:**

- Página/panel "Centro de operaciones" integrado al sidebar (ruta y permiso propio; flag `FEMAG_AGENT_ENABLED`/equivalente en OFF por defecto) y acceso desde el asistente contextual en pantallas seleccionadas.
- Bandeja de operaciones pendientes, conversación, vista previa de resultados, confirmación explícita con resumen de riesgo R0–R4 (R0 sin confirmación; R1+ con vista previa), estados vacío/cargando/error/sin proveedor, adjuntos (imagen/PDF) con aviso de envío externo.
- Accesibilidad y layout validado a 1638x969 y 1366x768 con `QScrollArea` donde corresponda; no comprimir layouts.
- Registro de degradación: sin proveedor configurado, el flujo manual existente no se afecta y el asistente informa.

**Riesgos:** congestión visual; hilo UI bloqueado; agrandar el alcance a escrituras. **Pruebas:** UI tests offscreen, smoke manual, capturas a ambas resoluciones, prueba de caída/ausencia de proveedor, revisión de textos/tono.

**Aceptación:** el centro de operaciones funciona con proveedor deshabilitado y con proveedor habilitado; una consulta R0 piloto (p. ej. consulta de cliente/orden con permiso) devuelve resultados reales trazados y auditados; ninguna escritura de negocio disponible; sin regresiones visuales en pantallas existentes.

### Fase 3 — Operaciones de lectura (R0) y resolución de entidades

**Objetivo:** cubrir el catálogo de lecturas con permisos revalidados, sin escrituras.

**Dependencias:** Fases 1–2; refactor de `GlobalSearchService` (paginación SQL, permisos, acentos) — puede ser issue previo.

**Entregables:**

- Capacidades R0: clientes/productos (maestros básicos), órdenes de carga (listar/consultar), remitos (listar/estado), stock y movimientos, cartera y extracto ARS, saldos/movimientos de tesorería ARS, posición de productores, informes operativos de §6.10 de la auditoría (`I01`, `I04`, `I06`), preflight F150 de solo lectura (`F01`), disponibilidad de choferes, crédito de cliente, planificación de pallets.
- Resolución de entidades: match único → propone; ambiguo → pregunta; no encontrado → informa; nunca inventa. Normalización de acentos, permisos por resultado.
- Respuestas con vista previa/tabla y "abrir pantalla" (`route_key` + selección).

**Fuera de alcance:** cualquier `E`; informes gerenciales sensibles (Fase 4); datos multimoneda (no existe).

**Riesgos:** fuga por `MenuService`/permisos de sección (mitigación: permiso evaluado en el servicio/handler, no solo en sidebar); rendimiento por cargas en memoria. **Pruebas:** matriz de permisos por capacidad (permitido/denegado por perfil), entidades ambiguas/inexistentes, paginación, cifras contra servicios reales (no contra el texto del modelo), ausencia de escrituras en los handlers.

**Aceptación:** ≥ 90 % de las operaciones `REUSABLE_USE_CASE` de lectura del inventario expuestas con audit y permiso; cero capacidades de escritura habilitadas; cobertura reportada en el mecanismo de §7.

### Fase 4 — Lectura gerencial y sensible

**Objetivo:** exponer informes gerenciales respetando visibilidad por perfil.

**Dependencias:** Fase 3; revisión de permisos de `ManagerialDashboardService`, `ProductProfitabilityService` (admin), cobranzas/riesgo/descuentos.

**Entregables:** dashboard gerencial, rentabilidad (solo admin), cobranzas diarias, riesgo de cuentas, clientes gerenciales, recompra, exportaciones Excel/PDF/HTML existentes, resumen gerencial solo como lectura (el envío queda para fase de comunicaciones). Metadatos de sensibilidad y minimización de datos.

**Riesgos:** exposición de márgenes/cartera a perfiles no autorizados; prompts con datos reales. **Pruebas:** tests de acceso por rol (Gerencia/Administrador/Solo consulta), revisión de contenido enviado al proveedor (minimización), auditoría de consultas sensibles.

**Aceptación:** cada capacidad verifica permiso en el servicio/handler; sin acceso para perfiles sin permiso; datos mostrados coinciden con el servicio (test de paridad); costo/uso medido.

### Fase 5 — Borradores R1 y escrituras comerciales R2

**Objetivo:** primeras escrituras reales, reversibles y de bajo riesgo.

**Dependencias:** Fase 1A (permisos en servicios), Fase 3, refactor de `BudgetService`/`BudgetStockService`/`LoadOrderService`/`LoadOrderTraceabilityService` (permiso, auditoría, numeración CAS), definición de previews.

**Entregables:**

- Borradores R1: presupuesto manual, propuesta de orden de carga, propuesta de trazabilidad lote/fechas; extracción IA de pedido integrada al workspace (ya existente en webapp, adaptada al puerto).
- Escrituras R2: crear/editar orden no emitida (con revalidación de chofer y reglas), cambio de estado permitido, crear presupuesto manual/stock, editar lote/fechas de trazabilidad; **sin emisión ni anulación** (R3/R4).
- Confirmación explícita; revalidación dentro de transacción; idempotencia; auditoría; UI refresca vista.

**Riesgos:** duplicados por doble confirmación (idempotencia + operación confirmada no reejecutable); secuencias RMW (resueltas en 1C); permisos. **Pruebas:** contrato de capacidad (descriptor completo), idempotencia, conflicto entre propuesta y confirmación, permisos negativos, tests de servicios existentes + nuevos, smoke manual con datos demo.

**Aceptación:** todas las capacidades R2 con confirmación y auditoría probadas; ninguna R3/R4 habilitada; paridad con la pantalla tradicional.

### Fase 6 — Remitos y F150 (R3/R4, área protegida)

**Objetivo:** emisión de remitos desde el asistente; F150 solo preflight/lectura salvo aprobación explícita del dueño (área protegida real).

**Dependencias:** Fase 5; Fase 1A aplicada a `RemittanceService` (permiso interno + anulación con autorización administrativa); decisión explícita sobre tocar F150 real (issue separado con riesgo de negocio); validación contra MySQL real de concurrencia (FOR UPDATE + expected_version) en WSL/MariaDB.

**Entregables:** crear borrador de remito (desde orden/manual) en R2 con preview; emisión R3 con las validaciones propias del remito dentro de la transacción (sin bloquear por datos F150: se valida al generar), confirmación reforzada (importes, numeración, punto de venta), revalidación de versión; anulación R4 solo tras cablear clave admin; series solo lectura. F150: preflight de lectura (`F01`) y explicación de inconsistencias; generación de lote queda **LEGACY_OWNED** hasta issue explícito aprobado.

**Riesgos:** documento fiscal, numeración duplicada, anulación indebida; F150 toca información fiscal real. **Pruebas:** tests de concurrencia MySQL reales (dos sesiones), validaciones de emisión del remito, CAS de serie, anulaciones con doble control, regresión completa de remitos/F150; smoke manual.

**Aceptación:** emisión y anulación probadas con revalidación y auditoría; F150 real no se modifica sin aprobación; ningún dato fiscal inventado; validaciones MySQL documentadas.

### Fase 7 — Cuenta corriente de clientes (R3/R4, solo ARS)

**Objetivo:** registrar y anular pagos/recibos, débitos/créditos manuales y saldo inicial, con controles financieros.

**Dependencias:** Fase 5; fix de `_next_receipt_number` (Fase 1C); **multimoneda:** el agente solo opera ARS hasta que #959–#962 estén cerrados y validados; validar contra MySQL real la idempotencia y concurrencia de pagos.

**Entregables:** pago compuesto con imputación propuesta y confirmación R3 (mostrar cotización aplicada si existe; en ARS no hay moneda); débito/crédito manual R3 con permiso revalidado; anulación de pago R4 con doble control; saldo inicial R4 con doble control; envío de estado de cuenta (email/WhatsApp) como R3 con confirmación y opt-in.

**Riesgos:** duplicación de pagos, alteración de saldos, datos personales en envíos. **Pruebas:** idempotencia (misma clave → mismo resultado), doble confirmación, conflicto entre propuesta y ejecución, permiso denegado, doble control admin, reversos auditados, paridad de saldos con el servicio; tests MySQL reales de numeración concurrente.

**Aceptación:** operaciones ARS con permiso+auditoría+idempotencia probadas; multimoneda no expuesta y documentada como bloqueada; saldos verificados contra servicio; doble control en R4.

### Fase 8 — Productores y tesorería (R3/R4)

**Objetivo:** pagos a productores, compensaciones, pagarés y movimientos de tesorería con controles completos.

**Dependencias:** Fase 5; **#1042 cerrado** (épico de productores/tesorería en curso) y **#1068** (primera importación) resueltos; refactor de `TreasuryService` (permiso y auditoría internos, atomic en `register_movement`); sincronización FEMAGFAB y reconciliación legacy **no se exponen** (LEGACY_OWNED; la importación o sincronización con FEMAGFAB disparada por el agente es R4 con clave de administrador, mientras el botón «Importar desde femagfab», la sincronización automática al abrir Cuenta corriente productores (D-2026-12-17-03) y el ajuste de saldos al reimportar (D-2026-12-17-05) conservan sus permisos actuales); validación del circuito de tesorería (la política prohíbe exponer capacidades financieras antes de verificar que el circuito está completo).

**Entregables:** pago a productor R3 (imputación, retenciones, descuentos) con idempotencia; anulaciones R4 con doble control; pagaré R3 con numeración CAS; compensación R3 y anulación R4; cancelación de tickets FIFO R3; movimientos/transferencias de tesorería R3 y anulaciones/reversos R4; todo con auditoría (hoy ausente en tesorería).

**Riesgos:** impacto financiero alto, diferencias de conciliación legacy, acoplamiento con tesorería. **Pruebas:** tests de idempotencia, doble control, revalidación de saldos dentro de transacción, cuadre contra libros, MySQL real; pruebas con datos demo y luego con copia controlada.

**Aceptación:** tesorería con permiso/auditoría internos verificados; R3/R4 según política; FEMAGFAB/legacy sin exposición; #1042/#1068 evidenciados; validaciones registradas.

### Fase 9 — Producción y stock (R2/R3/R4)

**Objetivo:** conteo físico, ingreso de materia prima, partes de producción, inventario inicial.

**Dependencias:** Fase 5; refactor de `RawMaterialIntakeService`, `ProductionPartService`, `StockInventoryService`, `StockCountService` (permiso, auditoría, atomic); corregir acceso a `raw_material_intake` en sidebar; validar importación de recepciones (R4, no exponer sin aprobación).

**Entregables:** conteo físico abrir/agregar/cerrar R2/R3 con auditoría; ingreso de materia prima crear/confirmar R2/R3 (anular R4 con doble control); partes de producción crear/confirmar R2/R3 y anular R4; inventario inicial R4 solo con doble control; importación de recepciones R4 fuera del agente en esta fase.

**Riesgos:** descuadre de stock, costos, impactos en producción; pantalla hoy inaccesible. **Pruebas:** idempotencia por `source_ref`, ajustes por diferencias, reversos, permisos, MySQL real; smoke con demo.

**Aceptación:** asientos de stock idempotentes y auditados; diferencias de inventario explicadas; R4 con doble control; sin acceso desde pantallas no expuestas corregido.

### Fase 10 — Proactividad, operaciones compuestas, métricas y controles de cobertura/CI

**Objetivo:** consolidar la plataforma: avisos proactivos limitados, operaciones compuestas, medición de costo/uso, evaluación de calidad y control de cobertura en CI.

**Dependencias:** Fases 3–9 estables (sin acciones básicas rotas); definición de política de proactividad y presupuesto de costo.

**Entregables:**

- Proactividad opt-in (avisos de pendientes/vencimientos/trabajos fallidos) integrada al Centro de Avisos, nunca con escritura automática.
- Operaciones compuestas de lectura + borrador (p. ej. "prepará el pago y mostrame la vista previa") sin ejecución automática de pasos R3/R4.
- Reporte de cobertura agéntica generado por script/CI (`docs/architecture` o artefacto) y umbrales progresivos de CI (ver §7).
- Panel de uso/costo, límites por usuario/instalación, versionado de prompts, set de evaluación con casos sintéticos y revisión de calidad.
- Revisión de excepciones documentadas (§8 de auditoría) y actualización de `VISION.md`, roadmap y política.

**Riesgos:** exceso de proactividad, costo, falsos positivos. **Pruebas:** simulación de avisos con datos demo, presupuesto de costo, evaluación de casos, CI con checks nuevos, revisión trimestral.

**Aceptación:** reporte de cobertura exitoso con umbral acordado; proactividad OFF por defecto; costo medido y limitado; documentación actualizada.

## 4. Coexistencia con el LOOP FEMAG

La plataforma agéntica **no reemplaza** el LOOP FEMAG; lo extiende:

- **Un issue por cambio, una rama, un PR.** Los issues sugeridos de §3 (1A, 1B, …) son candidatos; no se abren todos juntos. Cada fase se propone por PR chico, revisable y con una sola intención. No mezclar bug, feature, refactor y documentación salvo que el issue lo pida.
- **Tracking #1074:** cada PR de fase comenta el cierre operativo (qué cambió, validaciones, comandos, capturas, pendientes, próximo paso). No se abren líneas paralelas sin justificar.
- **Áreas protegidas:** remitos reales, F150 real, importación DBF/MySQL, liquidaciones, legacy, datos demo, modelos/migraciones y pantallas fuera de alcance requieren issue explícito, riesgo de negocio documentado y validación concreta. Fase 6/9 tienen gate explícito.
- **Validaciones por PR:** según `VALIDATION.md` (se agregaron filas para documentación estratégica y para funcionalidad agentica desde Fase 1). Mínimo: `git diff --check`, suite completa, `compileall app webapp`, `--smoke`; UI: capturas a 1638x969 y 1366x768; funcionalidad agentica: tests de capacidad (permiso, riesgo, confirmación, idempotencia, auditoría) y cobertura actualizada.
- **Definition of Done Agentic First (`AGENTS.md`):** toda operación nueva o modificada debe tener caso de uso en servicio, permiso revalidado, auditoría, tests, descriptor de capacidad cuando aplique, y paridad con la pantalla o excepción documentada. Ningún botón visible sin acción real.
- **Features OFF por defecto:** el flag del asistente y cada proceso nuevo entran apagados; el administrador los habilita por proceso/puesto; la migración que los crea no pisa decisiones previas del admin.
- **Prohibido avanzar si el flujo actual está roto** (regla 8); primero reparar, validar, luego mejorar UX o agregar features.
- **Release candidate local** tras merge de cada PR según `AGENTS.md`; este PR documental no genera RC ni usa `release.ps1`.
- **Memoria compartida Vogel:** cada cierre de fase registra una nota exclusiva en `sessions/` y actualiza `CURRENT_STATE.md`/`DECISIONS.md` según protocolo, sin secretos ni datos personales.

## 5. Matriz de validaciones por fase (resumen)

| Fase | Pruebas automáticas | MySQL real | UI / capturas | Smoke | Medición de cobertura |
|---|---|---|---|---|---|
| 0 | `pytest`, `compileall`, `git diff --check` | No aplica | No aplica | `--smoke` | Línea base fija: 0/121 |
| 1 | Unitarias de política, confirmación, idempotencia, permisos negativos | Concurrencia (1C) obligatoria | No | Sí (degradación + capacidad interna) | Reporte aún sin capacidades de negocio |
| 2 | UI offscreen, estados, sin proveedor | No | Sí, 1638x969 y 1366x768 | Sí | 1 R0 piloto |
| 3 | Matriz permiso/entidad/paridad | No | Opcional (tabla en workspace) | Sí | Reporte de lecturas R0 |
| 4 | Permisos gerenciales, minimización | No | Sí | Sí | Reporte de lecturas sensibles |
| 5 | Contrato R2, idempotencia, conflicto | Numeración (si no se cerró en 1C) | Sí | Sí con demo | Reporte R1/R2 |
| 6 | Concurrencia remitos, preflight, doble control | **Obligatoria** | Sí | Sí | Reporte R3/R4 remitos |
| 7 | Idempotencia pagos, doble control, cuadre | **Obligatoria** (numeración concurrente) | Sí | Sí | Reporte cartera ARS |
| 8 | Idempotencia, doble control, cuadre, tesorería | **Obligatoria** | Sí | Sí | Reporte productores/tesorería |
| 9 | Idempotencia `source_ref`, diferencias, permisos | **Obligatoria** | Sí | Sí | Reporte producción/stock |
| 10 | Evaluación, costo, proactividad | Periódica | Sí | Sí | Gate de CI con umbral |

## 6. Decisiones pendientes de aprobación

Antes de iniciar Fase 1:

1. **Proveedor(es) iniciales de IA** (¿se mantiene MiniMax como primer proveedor del puerto? ¿se admite uno local/on-premise?) y forma de configuración: por `.env` por puesto, configuración centralizada segura en el servidor de la fábrica, o mixta (evaluar en 1B).
2. **Selección de herramientas:** JSON estructurado validado (antecedente #913, recomendado para empezar) vs. function calling nativo; el puerto debe permitir ambos.
3. **Retención y expurgo** de conversaciones, adjuntos y textos extraídos; qué se guarda, dónde y por cuánto tiempo.
4. **Límites de consumo y costos:** tope por usuario/instalación/día, tarifas para costo estimado, política de aviso y corte.
5. **Voz:** dictado del sistema operativo vs. proveedor externo de transcripción; ¿entra en Fase 2/3 o se posterga?
6. **Gráficos en el centro de operaciones:** Qt nativo vs. HTML embebido (reutilizar experiencia de impresión HTML A4 sin dependencias pesadas).
7. **Asistente contextual:** panel lateral persistente vs. diálogo acoplado por pantalla.
8. **Alcance del doble control R4:** confirmar que se exige clave de administrador aun si el usuario que conversa es administrador; qué acciones R4 se habilitan primero (recomendación: ninguna hasta 1A probado).
9. **Bloqueo multimoneda:** confirmar que las escrituras de cuenta corriente quedan limitadas a ARS hasta cerrar #959–#962.
10. **Prerrequisitos de Fases 8–9:** confirmar que no se abre Fase 8 hasta cerrar #1042 y #1068, y Fase 9 hasta corregir acceso/auditoría.
11. **Cobertura y umbrales:** qué porcentaje de operaciones se exige por fase y qué gate de CI se activa en Fase 10.
12. **Proactividad:** confirmar que los avisos proactivos son opt-in, sin escritura automática, y qué eventos se notifican primero.

Estado: **visión aprobada (D-2026-12-17-07); estas decisiones siguen pendientes**. La Fase 1A (permisos en servicios) puede avanzar en issues chicos porque no depende de ellas. No se implementan 1B ni las fases siguientes sin resolver las que correspondan.

## 7. Control de cobertura y CI progresivo

**Definición de "operación cubierta":** una operación del inventario (§6 de la auditoría) cuenta como cubierta por el agente solo si cumple **todo**:

1. Capacidad registrada en `CapabilityRegistry` con `CapabilityDescriptor` completo (nombre, descripción, parámetros, riesgo, permiso, canal, previsualización, mensajes).
2. Handler que invoca un caso de uso de servicio (sin SQL libre, sin escritura directa a modelos, sin clics).
3. Permiso revalidado en el servicio/handler y, si es R4, autorización administrativa vigente.
4. Auditoría de la operación con actor, resultado y valores relevantes.
5. Tests: permiso permitido/denegado, confirmación por riesgo, idempotencia/expiración donde aplique, conflicto de revalidación, paridad con la pantalla.
6. Estado del flag (OFF por defecto o habilitado por el admin) y fila actualizada en el reporte de cobertura.

**Mecanismo (a construir en Fase 1/10):**

- `CapabilityRegistry` como fuente única de verdad; el reporte se genera desde ahí (script `scripts/agentic_coverage_report.py` o equivalente) y contrasta con la tabla de auditoría; las diferencias se listan como deuda.
- Test de contrato (`tests/test_agentic_coverage_contract.py`): falla si una capacidad registrada no tiene descriptor completo, riesgo, permiso, handler de servicio, tests de auditoría/permiso o si una capacidad R3/R4 no tiene confirmación/doble control probados.
- `docs/architecture/COBERTURA_AGENTICA.md` (o artefacto del script) con: total por módulo/clasificación, capacidades habilitadas vs. piloto vs. bloqueadas, excepciones documentadas con aprobación y fecha de revisión.
- Excepciones: solo `DOCUMENTED_EXCEPTION` aprobadas por el dueño, con motivo, responsable y condición de revisión (política §11); no se aceptan implícitas.

**Progresión de CI:**

| Momento | Control en CI |
|---|---|
| Fase 1 | Tests de política/confirmación/idempotencia/permisos; check de que no existe capacidad de negocio habilitada; suite existente intacta |
| Fase 3 | Test de contrato de capacidades R0; matriz de permisos por perfil; verificación de que todos los handlers de lectura llaman a servicios |
| Fase 5 | Contrato de R2: confirmación, revalidación, auditoría, idempotencia; sin operaciones R3/R4 registradas como habilitadas |
| Fase 6+ | Gate por nivel: R3/R4 solo con doble control, tests de concurrencia MySQL reales y aprobación registrada; auxiliar CI `agentic-validate` o job equivalente |
| Fase 10 | Reporte de cobertura generado en CI, umbral de capacidades habilitadas y bloqueo de merge si baja la cobertura o falla una evaluación |

**Línea base (de la auditoría):** 121 operaciones inventariadas; cobertura agéntica real **0/121**; 28 `REUSABLE_USE_CASE`, 15 `REQUIRES_ADAPTER`, 41 `REQUIRES_REFACTOR`, 15 `SECURITY_BLOCKED`, 7 `LEGACY_OWNED`, 2 `NOT_IMPLEMENTED`, 13 `DOCUMENTED_EXCEPTION`. El reporte de cada fase se compara contra esta base y contra la fase anterior; la cobertura nunca se declara sin las 6 condiciones.

## 8. Próximo issue recomendado (no creado)

**Título sugerido:** `Fase 1A — Contexto de actor, revalidación de permisos y autorización administrativa en servicios de escritura priorizados`

**Alcance (chico y revisable):**

- `ActorContext` y adaptador compatible para que los servicios de escritura priorizados reciban siempre el usuario autenticado (sin romper llamadores actuales).
- Revalidación de permiso dentro de `LoadOrderService`, `LoadOrderOperationService`, `LoadOrderClosureService`, `LoadOrderTraceabilityService`, `BudgetService`, `BudgetStockService`, `RemittanceService` (incluida anulación) y servicios de pago de cliente priorizados.
- Cableado de `requires_admin_password`/`AuthService.authorize_administrator`/diálogo de autorización para `SENSITIVE_ACTIONS` y un camino R4 de prueba (sin exponer agente).
- Tests negativos y positivos por perfil, usuario inactivo, autorización administrativa otorgada/denegada; suite completa, `compileall`, `--smoke`; validación de concurrencia MySQL real documentada.

**Fuera de alcance:** proveedor de IA, catálogo de capacidades, UI del asistente, esquema `agent_*` (van en 1B), cambios de UX.

**Criterio de aceptación resumido:** ningún servicio de escritura priorizado puede ejecutar sin usuario/perfil válido; las acciones sensibles exigen autorización administrativa verificada y auditada; todos los tests existentes y nuevos pasan; sin cambios en áreas protegidas ni en datos; PR con validaciones y riesgos; comentario de cierre en #1074.

**Por qué este primero:** elimina el riesgo de seguridad que bloquearía todas las escrituras posteriores y produce valor inmediato en el producto (protección real de anulaciones/saldos), independientemente de la IA.

## 9. Registro de cambios de esta Fase 0

- Documentos nuevos: `VISION.md`, `docs/README.md`, `docs/architecture/README.md`, `AGENTIC_SYSTEM_AUDIT.md`, `AGENTIC_ARCHITECTURE.md`, `AGENTIC_SECURITY_POLICY.md`, `AGENTIC_WORKSPACE_UX.md`, `AGENTIC_ROADMAP.md`.
- Documentos actualizados: `AGENTS.md`, `README.md`, `plan_implementacion.md`, `VALIDATION.md`.
- Issues: #1074 (tracking), #1075 (documental). PR: uno solo, documental, sin auto-merge.
- Sin cambios de código, UI, modelos, migraciones ni datos; sin tocar áreas protegidas.
