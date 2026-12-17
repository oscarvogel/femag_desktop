# AGENTS.md - FEMAG Desktop

Este archivo define como deben trabajar Codex y otros agentes en FEMAG Desktop. Loop Engineering es una metodologia de trabajo para ordenar issues, ramas, PRs y validaciones; no es una feature productiva del sistema.

## Principios de trabajo

- Antes de modificar archivos, entender el pedido, el issue y el area afectada.
- Todo cambio debe entrar por un issue con alcance, contexto y criterio de aceptacion.
- Cada issue debe tener una rama propia. No reutilizar ramas para trabajos no relacionados.
- Cada rama debe abrir un PR, aunque el cambio sea chico.
- No mezclar bugs, features, refactors y documentacion en el mismo PR salvo que el issue lo pida explicitamente.
- Mantener PRs chicos, revisables y con una sola intencion.
- No modificar archivos no relacionados con la tarea.
- No borrar codigo, pantallas, modelos, migraciones, scripts o datos demo sin justificarlo en el issue y en el PR.
- Preferir soluciones simples, explicitas y faciles de validar.

## Referencia estrategica obligatoria

Esta referencia, la regla Agentic First y la Definition of Done - Agentic First rigen desde la aprobacion del dueño del producto (P-2026-12-17-01 en la memoria Vogel). Hasta entonces son orientativas.

- Antes de disenar o modificar funcionalidades de negocio nuevas o modificadas, leer `VISION.md` y los documentos de `docs/architecture/AGENTIC_*.md` que apliquen.
- La vision Agentic First orienta las decisiones de producto, arquitectura, desarrollo y experiencia de usuario. Si una propuesta se aparta de la vision, documentar la justificacion y obtener aprobacion antes de avanzar.
- El detalle de arquitectura, seguridad, UX, auditoria y roadmap vive en `docs/architecture/`.

## Regla Agentic First

Toda funcionalidad de negocio nueva o modificada debera disenarse contemplando dos interfaces:

1. Interfaz tradicional PyQt5.
2. Interfaz agentica.

Ambas deberan utilizar los mismos casos de uso, reglas de negocio, permisos y validaciones.

Principios obligatorios:

- Una unica logica de negocio.
- Servicios reutilizables.
- Separacion entre presentacion y negocio.
- Contratos estructurados.
- Permisos por usuario, perfil, menu y accion.
- Aislamiento por empresa cuando corresponda.
- Resolucion de entidades.
- Validacion de parametros.
- Vistas previas.
- Confirmaciones segun riesgo.
- Transacciones.
- Idempotencia.
- Concurrencia.
- Auditoria.
- Resultados estructurados.
- Pruebas de paridad.
- Documentacion funcional.
- Contexto de pantalla.

Prohibiciones:

- No permitir SQL arbitrario generado por IA.
- No permitir que el agente escriba directamente sobre modelos Peewee, tablas MySQL o archivos DBF.
- No utilizar automatizacion de clics como arquitectura principal.
- No duplicar servicios existentes.
- No introducir refactors masivos sin justificacion.

La clasificacion de riesgo R0-R4, las confirmaciones y los controles operativos se rigen por `docs/architecture/AGENTIC_SECURITY_POLICY.md`. La cobertura agentica se registra segun `docs/architecture/AGENTIC_SYSTEM_AUDIT.md`.

## Skills de trabajo obligatorias

- Antes de abordar cambios en FEMAG, leer y aplicar `clean-ddd-hexagonal` de `https://github.com/ccheney/robust-skills`, instalada para Codex. Revisar limites entre presentacion, casos de uso, dominio y adaptadores; mantener decisiones de negocio fuera de la UI y dependencias hacia el dominio.
- Aplicar sus criterios proporcionalmente al issue y a la arquitectura existente: no introducir capas, CQRS, Event Sourcing ni refactors ajenos al alcance sin necesidad concreta.
- Usar `find-skills` de `https://github.com/vercel-labs/skills` para buscar skills adicionales cuando la tarea lo necesite. Leer la skill elegida antes de aplicarla.
- Las skills complementan este workflow: no reemplazan diagnostico de causa, pruebas de regresion, validacion funcional ni trazabilidad de issues y PRs.

## Loop base de trabajo

Antes de iniciar cualquier tarea, el agente debe auditar el estado real del repositorio.

### Regla 1 - No crear trabajo duplicado

Antes de crear issue, rama, PR o implementacion:

- revisar issues abiertos relacionados;
- revisar PRs abiertos relacionados;
- revisar PRs recientes mergeados;
- revisar commits recientes;
- identificar si existe issue padre, milestone o tracking issue;
- continuar el hilo existente si corresponde.

No crear issues nuevos si el trabajo ya esta representado por un issue abierto o por un tracking issue.

### Regla 2 - Estado real antes de planificacion

El agente debe informar:

- repo;
- rama base;
- rama de trabajo si existe;
- issue relacionado;
- PR relacionado si existe;
- estado de main;
- que esta hecho;
- que esta roto;
- que falta validar.

No proponer nuevas tareas sin esta auditoria.

### Regla 3 - Bug/regresion antes que feature

Si una funcionalidad ya fue implementada pero no funciona, debe tratarse como bug o reparacion funcional, no como feature nueva.

Ejemplos:

- boton existente que no ejecuta accion;
- pantalla que muestra datos demo pero no opera;
- impresion declarada como lista pero no imprime;
- busqueda visual sin filtros reales;
- anulacion sin persistencia;
- tests OK pero smoke manual fallido.

### Regla 4 - Un solo hilo vivo por funcionalidad

Cada funcionalidad importante debe tener un issue padre o tracking issue.

Todo PR relacionado debe vincularse a ese issue.
Todo estado debe comentarse ahi.
No abrir lineas paralelas sin justificarlo.

### Regla 5 - Validacion obligatoria

Antes de marcar una tarea como lista:

- ejecutar tests del proyecto;
- ejecutar compile/build correspondiente;
- ejecutar smoke funcional;
- si hay UI, validar la pantalla manualmente o con evidencia visual;
- documentar comandos y resultado;
- declarar explicitamente que no se pudo validar.

### Regla 6 - PR chico, pero completo

Los PRs deben ser chicos, pero no incompletos.

Un PR no puede dejar botones visibles sin accion real.
Un PR no puede declarar un flujo terminado si no se valido de punta a punta.
Un PR no puede cerrar un issue si quedan criterios de aceptacion sin cumplir.

### Regla 7 - Comentario de cierre operativo

Al terminar un PR, comentar en el issue padre:

- que cambio;
- que se valido;
- comandos ejecutados;
- screenshots/evidencia si aplica;
- pendientes reales;
- proximo paso recomendado.

### Regla 8 - Prohibido avanzar a la siguiente feature si el flujo actual esta roto

Si el flujo actual tiene acciones basicas rotas, se debe reparar antes de avanzar.

Prioridad:

1. reparar roto;
2. validar flujo;
3. recien despues mejorar UX o agregar features.

## Flujo obligatorio

1. Leer el issue o pedido completo.
2. Auditar el estado real del repositorio segun el Loop base de trabajo.
3. Identificar archivos y modulos involucrados.
4. Proponer un plan breve antes de tocar archivos.
5. Crear o cambiar a una rama propia del issue.
6. Implementar el cambio minimo necesario.
7. Agregar o actualizar tests solo cuando correspondan al alcance.
8. Ejecutar validaciones antes de cerrar el trabajo.
9. Revisar `git diff` y archivos no trackeados.
10. Abrir o actualizar un PR chico con resumen, validaciones y riesgos.
11. Comentar el estado operativo en el issue padre o tracking issue.

## Como usar este workflow en FEMAG

- Cada cambio debe partir de un issue chico y revisable.
- Cada issue debe elegir un loop principal: bug, tests, documentacion, revision de PR, UX o release futuro.
- Cada PR debe incluir validaciones ejecutadas y resultados reales.
- Cada PR debe elegir validaciones desde la matriz de `VALIDATION.md` segun el tipo de cambio.
- Cada pantalla nueva debe pasar por el checklist UX previo antes de codificarse.
- Cada PR debe diferenciar alcance incluido y fuera de alcance.
- Cada merge debe cerrar el issue relacionado o dejar trazabilidad clara.
- No avanzar a features pesadas sin dividirlas en etapas chicas.
- No avanzar a la siguiente feature si el flujo actual tiene acciones basicas rotas.

## Areas protegidas

No tocar estas areas si el issue no lo pide de forma explicita:

- Remitos reales.
- F150 real.
- Importacion DBF/MySQL.
- Logica pesada de liquidaciones.
- Integracion con sistemas legacy o sistema anterior.
- Datos demo usados para validacion.
- Modelos, migraciones o estructura de base de datos.
- Pantallas existentes fuera del flujo pedido.

Si un issue toca una de estas areas, documentar el riesgo de negocio, definir validaciones concretas y evitar cambios colaterales.

## Issues

Cada issue debe incluir:

- Contexto del problema o necesidad.
- Comportamiento actual.
- Comportamiento esperado.
- Archivos o areas probablemente involucradas.
- Criterios de aceptacion.
- Validaciones requeridas.
- Riesgos o dependencias.
- Prioridad.

Antes de abrir un issue nuevo, revisar si el trabajo ya esta cubierto por un issue abierto, un issue padre, un milestone, un tracking issue o un PR existente.

## Pull requests

Todo PR debe incluir:

- Resumen claro del cambio.
- Issue relacionado.
- Alcance incluido.
- Fuera de alcance.
- Archivos agregados o modificados.
- Validaciones ejecutadas.
- Riesgos conocidos.
- Capturas si cambia UX.
- Nota explicita si no se pudieron ejecutar tests o smoke checks.
- Comentario final de revision antes de mergear.
- Limpieza post-merge: rama remota, rama local, `git fetch --prune origin` y `git status -sb`.

El PR debe ser chico, pero completo: no debe dejar acciones visibles sin comportamiento real, ni cerrar criterios de aceptacion pendientes.

## Validacion minima

Antes de cerrar un PR, intentar ejecutar lo que aplique:

```bash
git diff --check
python -m pytest
python -m compileall app
python -m app.main --smoke
python scripts/generate_ux_screenshots.py
```

Si un comando no existe o falla por una causa conocida, documentarlo como TODO o riesgo en el PR. No inventar resultados. Validaciones futuras, como un smoke demo, solo deben agregarse cuando exista soporte explicito en el proyecto.

## Release candidate local

Cuando el PR ya esta mergeado a `main` y los tests locales pasan, el candidate se puede generar **localmente** sin esperar la CI de GitHub:

1. Actualizar el worktree de `main` (`femag_release`): `git pull --ff-only origin main`.
2. Ejecutar `.\release.ps1 candidate`.
3. El script verifica que este en `main`, corre la suite completa, `compileall`, build del EXE, instalador, smoke/health-check y publica el candidate en `oscarvogel/vogel-releases`.
4. El RC local no reemplaza la CI del PR: el PR se mergea con los checks en verde; el RC se genera despues del merge, desde `main`.
5. Registrar version, SHA256, `source_sha` y URL en el issue/PR y en la memoria Vogel.

Si los tests locales fallan, no se genera el RC: se corrige y se vuelve a validar.

## Definition of Done - Agentic First

Toda funcionalidad de negocio nueva o modificada debera poder utilizarse desde ambas interfaces (PyQt5 y agentica), salvo excepcion explicita, justificada, documentada y aprobada.

Mientras se construye la infraestructura agentica, exigir:

- Casos de uso reutilizables.
- Contratos definidos.
- Separacion de logica de negocio.
- Permisos verificables.
- Registro de deuda de cobertura agentica.

No bloquear correcciones urgentes, regresiones ni la continuidad operativa por la ausencia temporal de infraestructura agentica.

Cuando la infraestructura este disponible, exigir progresivamente cobertura agentica efectiva.

Una excepcion se registra como `DOCUMENTED_EXCEPTION` en la auditoria/cobertura con motivo, responsable y condicion de revision (ver `docs/architecture/AGENTIC_SECURITY_POLICY.md`).

## Criterio de listo

Un cambio esta listo cuando:

- Resuelve el issue.
- Mantiene el alcance chico.
- No toca areas protegidas sin permiso.
- Tiene validacion automatica o manual razonable.
- Si habia un flujo roto, queda reparado o se declara como pendiente real.
- El PR deja claro que se cambio, como se valido y que riesgo queda.
- El issue padre o tracking issue queda actualizado con el cierre operativo.
- Si es una funcionalidad de negocio nueva o modificada, declara su cumplimiento de la regla Agentic First: cobertura en ambas interfaces o deuda de cobertura agentica registrada (y excepcion documentada si corresponde). Este item no aplica a correcciones de bugs, regresiones, documentacion, tests ni tareas operativas.

<!-- BEGIN VOGEL SHARED MEMORY -->
## Memoria compartida Vogel

Proyecto: `femag_desktop`.

Buscá la bóveda por `VOGEL_KNOWLEDGE_PATH`, luego por el archivo local
`~/.vogel-knowledge-path` y luego por el directorio hermano
`vogel-conocimientos` (o su subcarpeta `Vogel Conocimientos`).
Verificá `AGENTS.md` y `00-General/PROTOCOLO_MEMORIA.md` en la raíz de la bóveda.
Leé ambos, los estándares y `01-Proyectos/femag_desktop/README.md` y
`CURRENT_STATE.md` si existe. Consultá reglas y decisiones pertinentes.
Al cerrar, registrá resultados en una nota exclusiva de `sessions/`.
Excluí secretos y datos personales. Si la bóveda no está disponible,
seguí las reglas de este repositorio y registrá la indisponibilidad.
<!-- END VOGEL SHARED MEMORY -->
