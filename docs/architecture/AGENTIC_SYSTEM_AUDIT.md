# Auditoría funcional y técnica — FEMAG Desktop hacia Agentic First (Fase 0)

Estado: **documento de auditoría de Fase 0** (diciembre de 2026). Solo lectura sobre el código; no modificó código, UI, modelos, migraciones ni datos.
Documentos relacionados: [`VISION.md`](../../VISION.md) · [`AGENTIC_ARCHITECTURE.md`](AGENTIC_ARCHITECTURE.md) · [`AGENTIC_SECURITY_POLICY.md`](AGENTIC_SECURITY_POLICY.md) · [`AGENTIC_WORKSPACE_UX.md`](AGENTIC_WORKSPACE_UX.md) · [`AGENTIC_ROADMAP.md`](AGENTIC_ROADMAP.md)

Actualización 17/12/2026: después del commit auditado (`b55f9a7`) se mergeó #1073 (`19508d1`) y se cerró #1070. Los conteos y estados de este documento corresponden al commit auditado.

## 0. Datos de la auditoría

| Dato | Valor verificado |
|---|---|
| Repositorio | `oscarvogel/femag_desktop` |
| Rama base auditada | `origin/main` |
| Commit auditado | `b55f9a7a7cccadf365b1239faed3a8f4bbe60bc6` (merge del PR #1069) |
| Árbol (tree) del commit | `88ce23dfa73141789b7ae15868070cddebf43a0d` |
| Fecha del commit | 2026-12-17 13:10:19 -0300 |
| Historial | 1717 commits |
| Entradas del árbol | 1374 (incluye directorios); 1254 blobs (archivos) |
| Rama de trabajo | `docs/issue-1075-agentic-fase0` (creada desde `origin/main`) |
| Issue de seguimiento | [#1074](https://github.com/oscarvogel/femag_desktop/issues/1074) |
| Issue documental | [#1075](https://github.com/oscarvogel/femag_desktop/issues/1075) |
| Fecha de auditoría | 17/12/2026 |
| Método | lectura estática de código, inventario AST de servicios, conteo de archivos/git, consulta `gh` de issues/PRs, subagentes de exploración read-only y suite completa de tests ejecutada sobre el commit |

**Límites de esta auditoría (declarados):**

- No se ejecutó la aplicación de escritorio ni el webapp de forma interactiva; no se validó contra MySQL real (la suite usa SQLite `:memory:` y los tests de concurrencia MySQL se saltan sin `FEMAG_TEST_MYSQL_*`).
- El inventario de pantallas/acciones es estático: no se abrieron íntegramente los 123 archivos de `app/ui`; se leyeron orquestadores, páginas, extensiones y se hizo búsqueda dirigida. Puede haber botones muertos en módulos auxiliares no leídos.
- Las columnas de permiso, auditoría y transacción del inventario (§6) reflejan lo verificado en el relevamiento. `N` o `—` significan "sin evidencia específica en este relevamiento", **no** ausencia probada.
- Los tiempos de arranque son mediciones puntuales de esta máquina (proceso Python frío); pueden variar.

---

## 1. Resumen ejecutivo y veredicto

1. **La plataforma hoy no es agéntica: cobertura agéntica real = 0 operaciones (`AGENT_READY` = 0).** No existe orquestador, catálogo de capacidades, puerto de proveedor, propuestas inmutables, confirmaciones, ni tabla de conversaciones/operaciones. Ninguna operación es ejecutable por un agente en el commit auditado.
2. **Existe una única integración de IA productiva:** la captura asistida de órdenes desde foto/PDF (#913, proveedor MiniMax, R1, no escribe en la base). Está integrada en el webapp y en el diálogo de trazabilidad del escritorio, con contrato JSON estricto, validación determinística y 38 funciones de test. Ver §4.
3. **La base reutilizable es amplia pero no está lista para invocación directa por un agente:** 118 archivos de servicios (~802 métodos públicos), 78 tablas (72 de negocio + 6 de sync), 346 archivos de tests y CI con 4 jobs. Hay piezas sólidas (idempotencia de pagos, bloqueo/versión de remitos, numeración CAS de proveedores, auditoría explícita en los flujos principales).
4. **Brecha de seguridad estructural antes de exponer escrituras:** la verificación de permisos vive mayormente en la UI y no en los servicios; `requires_admin_password`, `AdminAuthorizationDialog` y `ManagerialAuthorizationDialog` **existen pero no tienen call sites en producción**; la auditoría es explícita por llamada (154 usos en 52 archivos, sin decorador global) y hay servicios de escritura sin auditoría ni permiso interno (p. ej. tesorería).
5. **Brechas de concurrencia y datos:** `FOR UPDATE` solo en remitos y cotizaciones; versionado optimista solo en remitos; secuencias `NumberSequence` con incremento leído-modificado-escrito en órdenes, presupuestos, remito interno y F150; `client_payment_service._next_receipt_number` hace un `save()` incondicional después del CAS; la cuenta corriente multimoneda **no está operativa** (ARS only; #959–#962 abiertos).
6. **Veredicto de secuencia:** antes de cualquier capacidad de escritura del agente se debe cerrar la Fase 1 (infraestructura + seguridad: contexto de actor, permiso y autorización administrativa aplicados en servicios, puerto de proveedor, registro de capacidades, persistencia y política de confirmación). Recién después habilitar lecturas (Fase 3), luego escrituras comerciales (Fase 5), y dejar remitos/F150, productores, tesorería y producción en fases posteriores y condicionadas por el estado real de cada circuito.
7. **Propuesta de próximo issue recomendado:** **Fase 1A — Contexto de actor, revalidación de permisos y autorización administrativa en servicios de escritura priorizados** (sin exponer escrituras ni tocar IA). Le siguen, como issues separados, 1B (puerto `AIProvider`, catálogo de capacidades, persistencia `agent_*`), 1C (hardening de concurrencia/DB) y 1D (carga diferida y ejecución asíncrona). Ver §12 y [`AGENTIC_ROADMAP.md`](AGENTIC_ROADMAP.md).

---

## 2. Estado real del repositorio y del LOOP FEMAG

### 2.1 Ramas, PRs e issues (verificado con `gh` al 17/12/2026)

- **PRs abiertos:** [#1073](https://github.com/oscarvogel/femag_desktop/pull/1073) (`fix/issue-1070-sync-timeout`) y [#1036](https://github.com/oscarvogel/femag_desktop/pull/1036) (`chore/issue-1035-limpieza-working-tree`), ambos MERGEABLE y no draft.
- **PRs recientes mergeados a main:** #1069 (2026-12-17, merge `b55f9a7`), #1064, #1062, #1061, #1058, #1056, #1054, #1052, #1050, #1048.
- **Issues abiertos:** 76 al inicio de la auditoría. Se verificó el estado de los relacionados con IA/agentes y con el orden del repositorio: no existía un tracking issue de transformación agéntica previo; #913 (captura IA) está cerrado desde 2026-11-10 y es una capacidad puntual. Los épicos #808, #937, #1042 y #967 corresponden a otros temas y no se reutilizaron. Por eso se abrió #1074 (tracking) y #1075 (documental).

### 2.2 Correspondencia issue ↔ código (puntos que el LOOP debe corregir)

El LOOP FEMAG exige no crear trabajo duplicado y reflejar el estado real. La auditoría detectó issues **abiertos cuya implementación ya está mergeada en `main`**, y otros correctamente abiertos:

| Issue | Estado `gh` | Evidencia en código / commits | Lectura real |
|---|---|---|---|
| #975 | OPEN | PR #976 mergeado (`682564c`) | Implementado; issue pendiente de cierre/verificación |
| #980 | OPEN | PR #982 mergeado (`2932095`) | Implementado; tests de concurrencia MySQL reales opcionales |
| #981 | OPEN | PR #984 mergeado (`0b8a573`/`160c9e0`) | Implementado |
| #983 | OPEN | PR #985 mergeado (`bdf6eba`/`fd916d1`) | Implementado |
| #1000 | OPEN | PRs #1001/#1003 mergeados (`dc57aba`, `5ba892f`) | Implementado |
| #1004 | OPEN | PR #1010 mergeado (`85d5755`/`8da0d26`) | Implementado |
| #1042 | OPEN (épico) | PRs #1043–#1048, #1050, #1052 mergeados | Épico con avance parcial; faltan criterios |
| #959–#962 | OPEN | No hay implementación operativa multimoneda en cliente | **No implementado** (ver §5.4) |
| #937 | OPEN (tracking) | Mayoría de mejoras mergeadas | Tracking con pendientes parciales |
| #1070–#1072 | OPEN | PR #1073 abierto y ramas locales | En curso |
| #913 | CLOSED (2026-11-10) | `order_capture_ai_service`, `webapp/capture_service.py`, 38 tests | Cerrado e integrado |

**Conclusión LOOP:** el circuito issue → rama → PR → merge funciona y es trazable, pero la higiene de estado tiene deuda: issues abiertos ya resueltos, épico #1042 abierto con PRs mergeados, y ramas locales/PRs pendientes (#1073, #1036). Esta auditoría **no cierra ni modifica esos issues** (fuera de alcance); quedan listados como deuda operativa en §10 para el seguimiento de #1074.

### 2.3 LOOP FEMAG como metodología

`AGENTS.md` define el LOOP FEMAG (reglas 1–8, flujo obligatorio, áreas protegidas, validaciones, criterios de PR y release candidate local). No es una funcionalidad del producto; es la metodología de trabajo. La actualización de Fase 0 **conservó todo el LOOP** y agregó la regla Agentic First, la Definition of Done agentica y la referencia a `VISION.md` y a los documentos de arquitectura. Esta entrega siguió el loop: tracking #1074, issue documental #1075, rama propia `docs/issue-1075-agentic-fase0`, un único PR documental (sin auto-merge) y validaciones reales registradas en §8 y en el PR.

---

## 3. Inventario estructural verificado

| Área | Cantidad | Observación |
|---|---|---|
| `app/ui/*.py` | 123 archivos (122 módulos + `__init__.py`) | 83 clases `QDialog` en 57 archivos |
| `app/services/*.py` | 118 archivos | 286 clases, 802 métodos públicos (inventario AST) |
| `app/models/*.py` | 23 archivos | 78 tablas: 72 de negocio + 6 de sync |
| `app/reports/*.py` | 26 archivos | Impresión y exportaciones |
| `app/importers/*.py` | 5 archivos | DBF legacy, referencia DGR, FEMAGFAB (solo SELECT) |
| `app/jobs/*.py` | 5 archivos | Sync, cotizaciones, resumen gerencial, histórico |
| `app/config/*.py` | 9 archivos | Esquema, DB, settings, credenciales seguras |
| `app/utils/*.py` | 2 archivos | Utilidades |
| `webapp/*.py` | 18 archivos | Flask, captura de órdenes, gerencia, producción, sync API |
| `scripts/*.py` | 82 archivos | Automatización y auditorías legacy |
| `tests/test_*.py` | 346 archivos | 348 `.py` en `tests/`; suite base SQLite `:memory:` |

### 3.1 Pantallas, rutas y navegación real

- **Rutas reales `route_key`: 42** — 31 páginas en el `QStackedWidget` + 11 rutas que abren diálogos/informes por navegación. Existe además la ruta técnica `placeholder`.
- **`MENU`: 40 entradas** (`app/services/permission_service.py:24-53`); **`ACTIONS`: 12**; **`REAL_MODULES`: 38** (`menu_service.py:10-49`); **perfiles por defecto: 5** (Administrador, Gerencia, Secretaría, Administración, Solo consulta).
- **Clasificación del MENU vs sidebar real** (`app/ui/menu.py`):
  - 6 entradas `placeholder=True` sin `route_key`: "Hoja resumen / sobre de carga", "Clientes con saldo", "Movimientos", "Registrar pago", "Recibos", "Anulación de pagos".
  - 4 entradas mapeadas a rutas no registradas: "Pendientes" → `pending`, "Accesos rápidos" → `quick_actions`, "Pallets / tipos de pallet" → `pallet_types`, "Backups" → `backups`.
  - 3 entradas resueltas por override del sidebar: "Importación" → `legacy_dbf_import`, "Parámetros" → `parameters`, "Auditoría" → `audit_query`.
  - 27 entradas mapean directo a rutas reales.
- **Extensiones que cambian el runtime:** 5 de UI (`app/ui/__init__.py`) + 14 de aplicación (`app/main.py`). En particular `load_order_workspace_restore_extension` reemplaza la página de órdenes de carga base; el inventario efectivo corresponde a la versión extendida.
- **Páginas registradas no alcanzables desde el sidebar:** `raw_material_intake` (en `REAL_MODULES` y registrada, pero ausente de `production_children` en `menu.py`; sin otro `_navigate_to_route` en `app/`) y `addresses` (gestión inline dentro de Clientes).
- **Entradas del sidebar agregadas sin control de permiso en el menú:** "Cuenta corriente" (`menu.py:175`) y "Avisos" (`menu.py:191`); "Precios por lista" se agrega siempre (`menu.py:87`) aunque falte permiso de Productos (la pantalla solo valida al guardar).
- **Botones sin acción real:** quick action "F150" del Dashboard deshabilitada (`route_key=None`, mensaje "Próximo módulo: F150.") aunque la página F150 existe y está registrada; botón "Ayuda" del topbar solo muestra `future_module_message()`; ruta `placeholder` / página "Módulo futuro".
- **Pantallas sin chequeo de permiso interno detectado:** `legacy_dbf_import`, `raw_material_receipts`, `price_list_send_page` (el gate puede estar en sidebar/servicio; no verificado en la página).
- **Dashboard Gerencial:** oculto por defecto (`_MANAGERIAL_DASHBOARD_MENU_ENABLED = False`) y habilitado en runtime por `managerial_dashboard_extension`. "Rentabilidad por producto" es solo administrador (`require_administrator`).

### 3.2 Modelo de datos

- **78 tablas** (`ALL_MODELS` + `SYNC_MODELS`), **single-tenant**: ninguna tabla tiene `company_id`, `empresa_id` ni `tenant_id`. Es una instalación de una sola empresa; no hay aislamiento multiempresa listo.
- Todos los modelos heredan `BaseModel` con `created_at`/`updated_at` UTC. 16 modelos tienen `created_by`/`updated_by`/`issued_by`; otros tienen campos de actor con nombres propios (`closed_by`, `annulled_by`, `confirmed_by`, etc.).
- **`AuditLog`** (`app/models/audit.py:22-32`): `user`, `user_id`, `occurred_at`, `module`, `action`, `record_ref`, `old_value`/`new_value` (JSON en `TextField`), `observation`, `workstation`. **No tiene IP**; `AuditService.record` usa `workstation` o `socket.gethostname()` (`audit_service.py:12-34`). En el webapp la IP del celular puede quedar como `workstation`.
- **Esquema y migraciones:** `app/migrations/` no tiene archivos fuente trackeados; la gestión de esquema está en `app/config/schema.py` (`validate_runtime_schema`, `ensure_sync_schema`, `ensure_runtime_schema` con backfills idempotentes). El arranque MySQL es read-only por defecto: solo auto-migra si `FEMAG_AUTO_MIGRATE_SCHEMA != 0` (`database.py:48-61`).
- **Auditoría:** explícita con `AuditService.record`, sin decorador global ni hook ORM; 154 usos en 52 archivos. Los servicios suelen inyectar `AuditService` y registrar dentro de la misma transacción (hay test de rollback por fallo de auditoría en `tests/test_issue_983_remittance_edit_issue_concurrency.py`).

### 3.3 Infraestructura transversal

- **Transacciones:** `atomic()` 77 veces en 36 archivos; no hay middleware transaccional global.
- **Bloqueos y versionado:** `FOR UPDATE` solo en `RemittanceSeriesService.allocate`, `RemittanceService.lock_remittance` y `ExchangeRateService._locked_history`. Versionado optimista (`edit_version`/`expected_version`) solo en remitos. Tests reales de concurrencia MySQL (2 conexiones) en `test_issue_980` y `test_issue_983`, **saltados** si faltan `FEMAG_TEST_MYSQL_*`.
- **Secuencias `NumberSequence`:** incremento leído-modificado-escrito en órdenes de carga, presupuestos, remito interno y F150; CAS en pagos a proveedores, pagarés y recibo de cliente (con un `save()` incondicional posterior al CAS en `client_payment_service._next_receipt_number:400-402`, posible carrera a revisar). Remitos usa su propia serie con `FOR UPDATE` + CAS.
- **Idempotencia:** `ClientPayment.idempotency_key` (unique), `SupplierPayment.idempotency_key` (unique), `WhatsAppEnvio.external_ref` (unique); únicos en `StockMovement (source_ref, product, movement_type, is_reversal)`, `ClientAccountMovement`, `SupplierAccountMovement.source_ref`, `CashMovement.source_ref`; claves `source_key` en importaciones; unicidad y outbox/inbox en sync.
- **Multiestación:** `QTimer` de 10 s que refresca solo la ruta visible (`app/ui/multi_station_refresh_extension.py`); sin push ni invalidación distribuida.
- **DB e hilos:** proxy global `database_proxy`; MySQL sin `connect_timeout`/`read_timeout`/`write_timeout` (`database.py:99-108`); reintento de conexión perdida solo fuera de transacción (códigos 2003/2006/2013/2055); Peewee con `thread_safe=True` por defecto; workers `QRunnable` no cierran explícitamente la conexión del hilo.
- **UI e hilos:** patrón `QRunnable` + `QThreadPool` + `pyqtSignal` para mail, autoenvío, lista de precios, importación de recepciones, captura IA, sync de proveedores, updater y WhatsApp. El resto de las operaciones de servicios corre síncrono en el hilo de UI.
- **Arranque:** `app/main.py` importa `app.ui.desktop_app` en top-level (carga eager de decenas de módulos). Mediciones de esta máquina: `import app.models` 0,227 s; `import app.ui.desktop_app` 1,457 s; `import app.main` 1,484 s; `python -m app.main --smoke` ≈ 1,88 s.
- **Credenciales:** contraseña MySQL cifrada con DPAPI Windows (`connection.credential`, `%LOCALAPPDATA%\FEMAG Desktop`), WhatsApp local DPAPI, WhatsApp central en `AppParameter` con Fernet y clave derivada de `db_password` (PBKDF2-HMAC-SHA256 200.000 iteraciones, salt fijo), usuarios PBKDF2 120.000 con salt. Las claves de IA (captura) y SMTP viven en `.env` en texto plano.
- **CI (`.github/workflows/ci.yml`):** 4 jobs — `validate` (`git diff --check`, `compileall app webapp`, `pytest`, `--smoke`), `webapp-only` (verifica que no importe PyQt5 y corre tests `test_webapp_*`), `webapp-container` (build Docker + healthcheck), `frozen-windows` (tests Windows, build instalador, smoke EXE/webapp/sync agent, rechazo de secretos en artefactos).

---

## 4. Auditoría de la IA existente

### 4.1 Captura asistida de órdenes por foto/PDF (#913) — única integración LLM del repositorio

| Aspecto | Implementación verificada |
|---|---|
| Archivo/servicio | `app/services/order_capture_ai_service.py` (~1000 líneas) |
| Proveedor y protocolo | MiniMax, API compatible OpenAI: `POST {base_url}/chat/completions`; por defecto base `https://api.minimax.io/v1`, modelo `MiniMax-M3.1-Flash` |
| Configuración | Variables `FEMAG_ORDER_CAPTURE_AI_PROVIDER` (default `minimax`), `_API_KEY` (obligatoria para habilitar), `_MODEL`, `_BASE_URL`, `_TIMEOUT_SECONDS` (60), `_DETAIL` (`low`/`default`/`high`, default `high`), más límites `FEMAG_ORDER_CAPTURE_MAX_MB` (10), `_MAX_PAGES` (3), `_RATE_LIMIT_PER_HOUR` (10). Si el proveedor está en `disabled/none/off` o falta la clave, la capacidad se deshabilita con mensaje explícito |
| Payload de la llamada | `max_completion_tokens: 32768`, `reasoning_effort: low`, `thinking: adaptive`, `stream: False`; mensajes con prompt de sistema + contrato de usuario + imágenes/PDF en base64 |
| Contrato de salida | JSON estricto `schema_version: 1` con `order_number`, `date`, `client`, `lineas` (`line_key`, `producto_texto`, `cliente_destino_texto`, `match_status` `matched/ambiguous/unmatched`, `confianza`, `lotes[{lote, fecha_elaboracion, fecha_envasado, pallets, confianza, advertencias}]`, `advertencias`), `transporte`, `advertencias` |
| Validación determinística | Rechaza `schema_version` incorrecta; valida `line_key` contra líneas reales de la orden; match determinístico de producto/destino; descarta TOTALES/subtotales; normaliza lote a mayúsculas máx. 255; fechas en rango 2000..hoy+1; confianza acotada 0..1; pallets > 0 |
| Medios aceptados | Sniff real de MIME: jpeg/png/gif/webp/pdf; imágenes redimensionadas al lado máx. 2600 y JPEG calidad 88; PDF rasterizado con `pypdfium2` hasta `max_pages`; límites de tamaño y páginas; PIL |
| Errores | Jerarquía `CaptureError` (`Disabled`/`Input`/`Provider`); `HTTPError` con detalle truncado a 500; mensajes de timeout/URL; JSON inválido; contenido vacío con `finish_reason`; fallback a `reasoning_content` si contiene `"lineas"`; chequeo de `base_resp.status_code` |
| Escritura | `extract_capture` devuelve una `CaptureProposal`; **no escribe en la base**. La propuesta se aplica en webapp al guardar el formulario, con auditoría de origen IA (`origen ia`, proveedor, `archivo_sha256`) en `webapp/app.py:95-98` y `:794-814` |
| Integración | Webapp: `/orden/<token>/importar` (`webapp/app.py:643`), `webapp/capture_service.py`; escritorio: `load_order_traceability_dialog.py` (`_CaptureTask`, abre el navegador del webapp). Rate limit en `webapp/capture_rate_limit.py` (app.py:703-740) |
| Tests | `tests/test_issue_913_captura_ia.py` con 38 funciones de test |
| Estado | Issue #913 cerrado el 2026-11-10 |

**Deuda/riesgos de la IA existente (relevante para la plataforma agéntica):**

- Proveedor y protocolo están acoplados a MiniMax/OpenAI-compatible dentro del servicio; **no hay puerto `AIProvider`** ni catálogo de capacidades. Reutilizar su experiencia (contrato JSON estricto, validación determinística, límites, error tipado) es el antecedente directo para Fase 1.
- La **API key vive en `.env` en texto plano**, sin DPAPI/Fernet, y solo se puede configurar por variables de entorno del puesto/servidor (no hay UI de configuración). El servidor web la inyecta en su `.env`; el escritorio solo lanza el navegador.
- **Privacidad:** las imágenes/PDF de la orden y el contexto de la orden salen del equipo hacia el proveedor externo. Es opt-in por configuración (sin clave no corre), pero no hay aviso de envío externo en el flujo.
- **Límite por hora** implementado solo en el webapp (`capture_rate_limit`), no en el servicio/escritorio.
- No se persiste uso/costo (tokens/usage) ni conversaciones; el registro de auditoría guarda origen y hash del archivo, no el texto extraído.
- El prompt de sistema/contrato está embebido como texto en el servicio (líneas ~739–788); no hay versionado de prompt.

### 4.2 Búsqueda global (`GlobalSearchService`)

- `app/services/global_search_service.py`: `search_orders`, `search_clients`, `search_drivers`, `search_carriers`, `search_trucks`, `global_search`; devuelve `{type, id, label, route, ref}`; tests en `tests/test_global_search.py`.
- **Limitaciones verificadas:** carga todas las filas de cada tabla en memoria (`.select()`), búsqueda por subcadena en minúsculas sin normalización de acentos, **sin filtro de permisos**, sin productos ni proveedores ni comprobantes, sin paginación.
- **Valor para el agente:** su contrato de resultado (`type/id/label/route/ref`) es el antecedente natural para la resolución de entidades del orquestador; debe refactorizarse (consulta SQL paginada, permisos, normalización) antes de usarse como capacidad.

### 4.3 Exportación "Excel IA" (dashboard gerencial)

- `app/reports/managerial_dashboard_export.py` y el botón "Exportar Excel IA" (`app/ui/managerial_dashboard.py:149,372-388`) generan un `.xlsx` con hojas `00_LEEME_IA` y `Lineas` descriptas como material para análisis con IA. **No llama a ningún proveedor**: es exportación determinística para consumo humano/herramientas de análisis. Es un insumo útil para capacidades de lectura gerencial, no una integración de IA.

### 4.4 Otras integraciones externas (no IA)

Sync FEMAG Web (HTTP Bearer, snapshots/events), WhatsApp (gateway `X-API-Key`, Fernet/DPAPI), SMTP (env), updater HTTPS + SHA-256, importadores DBF (solo lectura, `dbfread`), FEMAGFAB (solo `SELECT` con `pymysql`, timeouts 15 s). Todas son determinísticas y no deben confundirse con capacidades del agente; se rigen por [`AGENTIC_SECURITY_POLICY.md`](AGENTIC_SECURITY_POLICY.md).

---

## 5. Reglas de negocio protegidas relevantes

El agente no reinterpreta estas reglas: las capacidades deben llamar a los servicios que las implementan. Detalle por dominio:

### 5.1 Órdenes de carga

- Estados: `Pending`/Borrador/Emitida/Cerrada/Anulada; `change_status` prohíbe `Cerrada` y reapertura directa.
- Validaciones al crear; bloqueo de chofer con carga activa (`DriverAvailabilityService`); edición solo si no está emitida.
- Emisión en `LoadOrderOperationService.issue` con chequeo de crédito y stock; despacho de stock idempotente.
- Cierre (`LoadOrderClosureService`) con cobro o motivo obligatorio, devoluciones y créditos por devolución; reapertura a `Emitida` solo si no hay pagos activos.
- Anulación en `LoadOrderService.annul_order`: **recibe del llamador un booleano `can_annul`** y solo falla si es falso (`load_order_service.py:287-298`); la decisión de permiso no está en el servicio.
- Trazabilidad de lote/fechas por línea; auditoría en creación, cambio de estado y anulación (evidencia: `load_order_service.py:103-109`, `:209`, `:291-297`).

### 5.2 Remitos

- Independientes de la orden (snapshot propio); numeración interna `REM-xxxxxxxx` + punto/número físico único con `FOR UPDATE` + CAS.
- `create_manual` / `create_from_order`; `update_draft` con `expected_version`; `issue` con validaciones propias del remito dentro de la transacción (sin preflight F150: el F150 se valida al generar); `annul` con bloqueo `FOR UPDATE`.
- Permiso de anulación: **no se detectó chequeo en el servicio ni en la UI** (`RemittancePage._annul_selected` tampoco verifica permisos; se corrige en #1077). Auditoría verificada en emisión (`remittance_service.py:857-864`).

### 5.3 F150

- Preflight de validaciones obligatorias, localidades DGR, domicilio fiscal, lotes, historial e integridad de archivos; encoder cp1252; recuperación de TXT con SHA-256; origen DGR en `AppParameter`.
- **Riesgo inferido:** F150 usa `truck.trailer_domain` del maestro actual y no una copia snapshot (no verificado con test específico).
- `F150DgrCorrectionService.require_permission` sí revalida admin o `Operaciones:configurar:Generar F150` (`f150_dgr_service.py:54-75`).
- Secuencia del lote F150 con `NumberSequence` leído-modificado-escrito.

### 5.4 Cuenta corriente de clientes — estado multimoneda

- Movimientos ARS operativos; saldos, extractos, impresión y envío disponibles sobre ARS.
- **Multimoneda NO operativa:** solo el saldo inicial acepta moneda; `ClientPayment` no tiene moneda; `ledger_query_service` suma sin agrupar por moneda. Los issues **#959–#962 siguen abiertos**. La política del agente preserva las decisiones multimoneda, pero **no puede exponer escrituras de cuenta corriente hasta que el circuito esté cerrado y validado**.
- `register_compound_payment` con `idempotency_key` única, transacción y auditoría; anulación con permiso revalidado en servicio y `authorized_by` (`client_payment_service.py:253-272`).
- Numeración de recibo: CAS en bucle seguido de `sequence.save()` incondicional (`:387-405`) — carrera a revisar.
- Débitos/créditos manuales sin permiso interno en servicio; saldo inicial sin enforcement de clave de administrador; presupuesto manual documental con importe 0; no hay imputación recibo→factura.

### 5.5 Cuenta corriente de proveedores

- Importación/sincronización desde FEMAGFAB solo lectura e idempotente (`source_key`), con permiso admin o `importar` y auditoría `importar_femagfab`.
- Convenios de signo: ticket + a pagar, pagaré − a cobrar; exclusión de documentos; apertura de libro; conciliación de cambios legacy.
- Pago a productor con números únicos, imputación cuya suma debe igualar el importe y solo sobre tickets/retenciones; `idempotency_key`; anulación con permiso revalidado en servicio (`supplier_ledger_service.py:754-765`).
- Pagaré propio con numeración CAS; compensación pagaré↔ticket; anulaciones con permiso revalidado en servicio; cancelación de tickets FIFO; posición y antigüedad.
- **La clave de administrador no está cableada** para anulaciones R4 (solo permiso del perfil).

### 5.6 Tesorería

- Cuentas, movimientos, transferencias, reversos y anulaciones **solo ARS**; integridad monetaria con `Decimal`; `atomic()` en escrituras.
- **Brecha:** `TreasuryService` define helpers `can_view_treasury`, `can_create_treasury_accounts`, `can_edit_treasury_accounts`, `can_annul_treasury` pero sus call sites están en la UI (`treasury_page.py:502-596`), sin revalidación interna en las mutaciones ni auditoría interna verificada.
- No implementar capacidades financieras antes de verificar que el circuito subyacente está completo y validado (regla de la política).

### 5.7 Producción y stock

- Stock como libro inmutable con `source_ref` único; inventario inicial y reverso; conteo físico; ingreso de materia prima (confirmar/anular con compra); partes de producción (confirmar/anular); rendimiento estimado por defecto 22,33; contraste de producción lee kg recibidos (`BORDER_DAYS=3`).
- La pantalla `raw_material_intake` está registrada pero **no es alcanzable desde el sidebar**; `raw_material_receipts` y `production_parts` no muestran chequeo de permiso interno en la página (relevamiento).

### 5.8 Presupuestos

- Por destino/timing, integridad monetaria `Decimal`, presupuesto manual y con stock, anulación; autoenvío **OFF por defecto** (`FEMAG_PRESUPUESTOS_AUTOENVIO`).

### 5.9 Áreas protegidas (AGENTS.md)

Remitos reales, F150 real, importación DBF/MySQL, lógica pesada de liquidaciones, integración con sistemas legacy, datos demo usados para validación, modelos/migraciones/estructura de BD y pantallas existentes fuera del flujo pedido. Cualquier capacidad del agente que las toque requiere issue explícito, análisis de riesgo y validación específica.

---

## 6. Inventario de operaciones y clasificación de cobertura

**Leyenda**

- **T** (tipo): `L` lectura/consulta; `E` escritura o efecto externo; `L/E` mixto.
- **Permiso**: `UI` = gate en pantalla/sidebar/llamador; `SERV` = revalidado dentro del servicio; `ADMIN` = exige administrador en servicio; `SERV+ADMIN`; `—` = sin control verificado en el relevamiento.
- **Auditoría**: `S` = llamada a `AuditService`/`AuditLog` verificada en el servicio/método; `N` = sin llamada verificada en el relevamiento (no implica ausencia).
- **TX / idemp.**: `TX` transacción `atomic()`; `IDEM` clave única/idempotencia; `CAS`; `FOR UPDATE`; `VER` versionado optimista; `RMW` secuencia leída-modificada-escrita; `—` sin evidencia.
- **R**: nivel de riesgo propuesto R0–R4 ([`AGENTIC_SECURITY_POLICY.md`](AGENTIC_SECURITY_POLICY.md) §2).
- **Clasificación**: `REUSABLE_USE_CASE` (servicio seguro para exponer con handler mínimo), `REQUIRES_ADAPTER` (servicio existe; falta wrapper de capacidad sin tocar internos), `REQUIRES_REFACTOR` (hay que corregir/extraer lógica en el servicio antes de exponer), `SECURITY_BLOCKED` (bloqueado por prerrequisito de seguridad), `LEGACY_OWNED` (área protegida/legacy), `NOT_IMPLEMENTED` (capacidad inexistente), `DOCUMENTED_EXCEPTION` (excluida del alcance del agente por decisión documentada).

### 6.1 Maestros y búsqueda

| ID | Operación | Superficie actual | Servicio / caso de uso | T | Permiso | Aud. | TX / idemp. | R | Clasificación | Brecha principal |
|---|---|---|---|---|---|---|---|---|---|---|
| M01 | Consultar/listar clientes | ABM Clientes (`clients`) | `MasterService` / `ClientService` | L | UI | N | — | R0 | REUSABLE_USE_CASE | Permiso delegado a UI; sin paginación verificada |
| M02 | Alta/edición de cliente | ABM Clientes | `MasterService` / `ClientService` | E | UI | S | — | R2 | REQUIRES_REFACTOR | Permiso no revalidado en servicio |
| M03 | Domicilios de cliente | Inline en ABM Clientes | `ClientService` / `MasterService` | E | UI | S | — | R2 | REQUIRES_ADAPTER | Necesita wrapper y validación de campos |
| M04 | Certificado fiscal de cliente | Diálogo fiscal | `ClientFiscalService` | E | UI | S | — | R2 | REQUIRES_ADAPTER | Depende de datos fiscales; validar adjuntos |
| M05 | Emails de cliente | Diálogo emails | `ClientEmailService` | E | UI | S | — | R2 | REQUIRES_ADAPTER | Audita crear/editar; permiso en UI |
| M06 | Saldo inicial de cliente | Diálogo saldo inicial | `ClientOpeningBalanceService` | E | UI | S | — | R4 | SECURITY_BLOCKED | Acción sensible "cambiar saldo inicial" sin clave admin cableada; permiso en UI |
| M07 | Agenda de cliente | Diálogo agenda | `ClientAgendaService` | E | — | N | — | R2 | REQUIRES_ADAPTER | Sin permiso ni auditoría internos verificados |
| M08 | ABM de productos | ABM Productos (`products`) | `MasterService` | E | UI | S | — | R2 | REQUIRES_REFACTOR | Permiso en UI |
| M09 | Costo e historial de producto | ABM Productos | `MasterService.update_product_cost` | E | SERV+ADMIN | S | TX | R3 | REQUIRES_ADAPTER | `require_administrator` verificado; auditar costo |
| M10 | Precios por lista (masivo) | `product_price_bulk` | `MasterService.bulk_update_product_prices` | E | UI | S | TX | R2 | REQUIRES_REFACTOR | Permiso solo al guardar en pantalla; cambio masivo |
| M11 | Vendedores (ABM) | ABM Maestros | `MasterService` | E | UI | S | — | R2 | REQUIRES_REFACTOR | Permiso en UI |
| M12 | Tipos de IVA (ABM) | ABM Maestros | `MasterService` | E | UI | S | — | R2 | REQUIRES_REFACTOR | Permiso en UI |
| M13 | Choferes (ABM) | ABM Maestros | `MasterService` | E | UI | S | — | R2 | REQUIRES_REFACTOR | Permiso en UI |
| M14 | Transportistas (ABM) | ABM Maestros | `MasterService` | E | UI | S | — | R2 | REQUIRES_REFACTOR | Permiso en UI |
| M15 | Camiones (ABM) | ABM Maestros | `MasterService` | E | UI | S | — | R2 | REQUIRES_REFACTOR | Permiso en UI |
| M16 | Domicilios (pantalla `addresses`) | `addresses` (no accesible en sidebar) | `MasterService` | E | — | N | — | R2 | DOCUMENTED_EXCEPTION | Ruta registrada no expuesta; gestión inline en Clientes |
| M17 | Productores (ABM) | `suppliers` | `SupplierMasterService` | E | UI | S | — | R2 | REQUIRES_REFACTOR | Permiso en UI; datos fiscales/CUIT |
| M18 | Búsqueda global | Topbar / búsqueda | `GlobalSearchService` | L | — | N | — | R0 | REQUIRES_REFACTOR | Carga tablas en memoria, sin permisos ni acentos |

### 6.2 Órdenes de carga

| ID | Operación | Superficie actual | Servicio / caso de uso | T | Permiso | Aud. | TX / idemp. | R | Clasificación | Brecha principal |
|---|---|---|---|---|---|---|---|---|---|---|
| O01 | Listar/buscar órdenes | `load_orders` | `LoadOrderService` | L | UI | N | — | R0 | REUSABLE_USE_CASE | Solo lectura |
| O02 | Crear orden de carga | `LoadOrderEntryDialog` | `LoadOrderService.create_order` | E | UI | S | TX + RMW | R2 | REQUIRES_REFACTOR | Secuencia sin CAS; permiso en UI |
| O03 | Editar orden no emitida | `LoadOrderEntryDialog` | `LoadOrderService.update_order` | E | UI | N | TX | R2 | REQUIRES_REFACTOR | Sin versionado optimista; permiso en UI |
| O04 | Emitir orden con control de crédito/stock | Órdenes de carga | `LoadOrderOperationService.issue` | E | UI | S | TX + IDEM (stock) | R3 | REQUIRES_REFACTOR | Reglas sólidas; permiso/revalidación en servicio |
| O05 | Cambiar estado de orden | Órdenes de carga | `LoadOrderService.change_status` | E | UI | S | — | R2 | REQUIRES_REFACTOR | Transiciones en servicio; permiso en UI |
| O06 | Editar lote/fechas (trazabilidad) | Diálogo trazabilidad | `LoadOrderTraceabilityService` | E | UI | S | TX | R2 | REQUIRES_REFACTOR | Permiso `_can_edit_load_order_traceability` en UI |
| O07 | Cerrar orden | `LoadOrderClosureDialog` | `LoadOrderClosureService.close_order` | E | UI | S | TX | R3 | REQUIRES_REFACTOR | Cobro/motivo y devoluciones en servicio; permiso en UI |
| O08 | Reabrir orden | Órdenes de carga | `LoadOrderClosureService` | E | UI | S | TX | R3 | REQUIRES_REFACTOR | Solo si no hay pagos activos; permiso en UI |
| O09 | Anular orden | `LoadOrderAnnulDialog` | `LoadOrderService.annul_order` | E | UI | S | — (3 ops. sin atomic único) | R4 | SECURITY_BLOCKED | Recibe can_annul booleano del llamador; annul_order + reverso contable + stock sin atomic único; sin clave admin |
| O10 | Evaluar crédito/bloqueo de cliente | Emisión de orden | `ClientCreditService` | L | UI | N | — | R0 | REUSABLE_USE_CASE | Chequeo determinístico reutilizable |
| O11 | Disponibilidad/bloqueo de chofer | Edición/emisión | `DriverAvailabilityService` | L | UI | N | — | R0 | REUSABLE_USE_CASE | Lectura de disponibilidad |
| O12 | Imprimir/reimprimir orden; exportar presupuestos/sobres | Órdenes de carga | `LoadOrderPrintService`, `ConsolidatedLoadOrderPrintService`, `EnvelopePrintService` | L | UI | N | — | R0 | REUSABLE_USE_CASE | Genera archivos; sin efecto de negocio |
| O13 | Captura de orden por foto/PDF (IA) | Webapp `/orden/<token>/importar`; diálogo trazabilidad | `order_capture_ai_service` | L/E (R1, sin escritura) | — (token de orden) | S (webapp) | — | R1 | REUSABLE_USE_CASE | Ya productivo; extender a puerto de proveedor en Fase 1 |
| O14 | Reparar cuenta corriente de orden (admin) | Órdenes de carga (admin) | `LoadOrderLedgerRepairService` | E | UI (admin) | S | TX | R4 | SECURITY_BLOCKED | Operación de reparación crítica; sin doble control |
| O15 | Envío automático de presupuestos de orden | Órdenes de carga (OFF por defecto) | `BudgetAutoSendService` | E externo | UI | S | — | R3 | REQUIRES_ADAPTER | Mantener OFF; canal externo; silencia excepciones de envío/auditoría |

### 6.3 Presupuestos

| ID | Operación | Superficie actual | Servicio / caso de uso | T | Permiso | Aud. | TX / idemp. | R | Clasificación | Brecha principal |
|---|---|---|---|---|---|---|---|---|---|---|
| P01 | Crear presupuesto manual | `ManualBudgetDialog` | `BudgetService.create_manual` | E | UI | S | TX + RMW | R2 | REQUIRES_REFACTOR | Importe documental 0; secuencia RMW; permiso en UI |
| P02 | Presupuesto con stock / stock manual | Cuenta corriente / órdenes | `BudgetStockService` | E | UI | S | TX | R2 | REQUIRES_REFACTOR | Permiso en UI |
| P03 | Anular presupuesto | Cuenta corriente | `BudgetService` / `BudgetStockService` | E | UI | S | TX | R3 | REQUIRES_REFACTOR | Permiso en UI |
| P04 | Imprimir/exportar presupuesto | Presupuestos | `BudgetPrintService` | L | UI | N | — | R0 | REUSABLE_USE_CASE | Solo lectura/archivo |
| P05 | Autoenvío de presupuestos | Pantalla/autoenvío | `BudgetAutoSendService`, `BudgetAutoSendWorker` | E externo | UI | S | — | R3 | REQUIRES_ADAPTER | OFF por defecto; requiere configuración explícita |
| P06 | Enviar presupuesto por WhatsApp | Órdenes/cuenta | `WhatsAppEnvioService.send_pdf` | E externo | UI | N | IDEM (external_ref) | R3 | REQUIRES_ADAPTER | Efecto externo; confirmación explícita |

### 6.4 Remitos

| ID | Operación | Superficie actual | Servicio / caso de uso | T | Permiso | Aud. | TX / idemp. | R | Clasificación | Brecha principal |
|---|---|---|---|---|---|---|---|---|---|---|
| R01 | Crear remito desde orden | `RemittanceDialog` | `RemittanceService.create_from_order` | E | UI | S | TX | R3 | REQUIRES_REFACTOR | Snapshot independiente; permiso en UI |
| R02 | Crear remito manual | `RemittanceDialog` | `RemittanceService.create_manual` | E | UI | S | TX | R3 | REQUIRES_REFACTOR | Permiso en UI |
| R03 | Editar borrador de remito | `RemittanceDialog` | `RemittanceService.update_draft` | E | UI | S | TX + VER | R3 | REQUIRES_REFACTOR | Concurrencia robusta; permiso en UI |
| R04 | Emitir remito | Remitos | `RemittanceService.issue` | E | UI | S | TX + FOR UPDATE + VER | R3 | REQUIRES_REFACTOR | Sin preflight F150 al emitir (se valida al generar); permiso en UI |
| R05 | Anular remito | Remitos | `RemittanceService.annul` | E | — | S | TX + FOR UPDATE | R4 | SECURITY_BLOCKED | Sin chequeo de permiso en el servicio ni en la UI (#1077); sin clave admin |
| R06 | Imprimir/previsualizar/calibrar remito | Remitos | `RemittancePrintService` | L | UI | S | — | R0 | REUSABLE_USE_CASE | Genera archivo; sin efecto de negocio |
| R07 | Series y numeración de remitos | Parámetros (pestaña Numeración) | `RemittanceSeriesService` | E | UI | N | FOR UPDATE + CAS | R4 | SECURITY_BLOCKED | Configuración crítica de numeración |

### 6.5 F150 (área protegida)

| ID | Operación | Superficie actual | Servicio / caso de uso | T | Permiso | Aud. | TX / idemp. | R | Clasificación | Brecha principal |
|---|---|---|---|---|---|---|---|---|---|---|
| F01 | Consultar remitos elegibles y preflight F150 | `f150` | `F150BatchService.validation_issues`, `eligible_remittances` | L | UI | N | — | R0 | REUSABLE_USE_CASE | Lectura/validación; útil como preview |
| F02 | Generar lote F150 | `f150` | `F150BatchService.generate` | E | UI | S | TX + RMW | R3/R4 | LEGACY_OWNED | Área protegida; secuencia RMW; datos fiscales |
| F03 | Recuperar TXT / corregir origen DGR | `f150` | `F150BatchService.recover_txt`, `set_origin_by_id`; `F150DgrCorrectionService` | E | SERV (corrección) | S | — | R4 | LEGACY_OWNED | Área protegida; permiso solo en corrección DGR |
| F04 | Importar referencia DGR (DBF) | Importación / F150 | `DgrReferenceImporter` | E | — | N | IDEM | R4 | LEGACY_OWNED | Importador sin permiso interno; área protegida |
| F05 | Configuración fiscal / origen DGR | Parámetros (Documentos fiscales) | `FiscalConfigurationService`, `F150SetupService` | E | UI | N | — | R4 | DOCUMENTED_EXCEPTION | Configuración fiscal excluida del agente |

### 6.6 Cuenta corriente de clientes

| ID | Operación | Superficie actual | Servicio / caso de uso | T | Permiso | Aud. | TX / idemp. | R | Clasificación | Brecha principal |
|---|---|---|---|---|---|---|---|---|---|---|
| C01 | Consultar saldo/extracto/cartera (ARS) | `customer_ledger` | `AccountLedgerService`, `LedgerQueryService` | L | UI | N | — | R0 | REUSABLE_USE_CASE | Solo ARS; multimoneda no operativa |
| C02 | Vencimientos/agenda de cuenta | `customer_ledger` (extensión) | `ClientAgendaService` | E | UI | N | — | R2 | REQUIRES_REFACTOR | Permiso en UI |
| C03 | Registrar pago compuesto (con imputación) | `ClientPaymentDialog` | `ClientPaymentService.register_compound_payment` | E | UI | S | TX + IDEM | R3 | REQUIRES_REFACTOR | Permiso en UI; bug potencial en `_next_receipt_number` (CAS + `save()` incondicional) |
| C04 | Anular pago/recibo | Cuenta corriente | `ClientPaymentService.annul_payment` | E | SERV | S | TX | R4 | SECURITY_BLOCKED | Permiso y `authorized_by` en servicio, pero sin clave admin |
| C05 | Débito manual | Cuenta corriente | `ClientManualDebitService` | E | UI | S | TX | R3 | REQUIRES_REFACTOR | Permiso solo en UI; sin revalidación interna |
| C06 | Crédito manual | Cuenta corriente | `ClientManualCreditService` | E | UI | S | TX | R3 | REQUIRES_REFACTOR | Permiso solo en UI; sin revalidación interna |
| C07 | Saldo inicial de cliente | Cuenta corriente | `ClientOpeningBalanceService` | E | UI | S | TX | R4 | SECURITY_BLOCKED | Acción sensible sin clave admin cableada; permiso en UI |
| C08 | Importar lista de precios de cliente | ABM/extensión | `ClientPriceListImportService` | E | UI | S | — | R2 | REQUIRES_REFACTOR | Permiso en UI |
| C09 | Imprimir/exportar extracto | Cuenta corriente | `AccountStatementPrintService`, `LedgerStatementDetail` | L | UI | N | — | R0 | REUSABLE_USE_CASE | Sin efecto de negocio |
| C10 | Enviar estado de cuenta (email/WhatsApp) | Cuenta corriente | `AccountStatementMailService`, `AccountStatementShareService`, `WhatsAppEnvioService` | E externo | UI | N | IDEM (WhatsApp) | R3 | REQUIRES_ADAPTER | Efecto externo y datos personales |
| C11 | Multimoneda operativa de cuenta corriente | — | — | — | — | — | — | — | NOT_IMPLEMENTED | Issues #959–#962 abiertos; no hay moneda en pagos ni agrupación en saldos |

### 6.7 Cuenta corriente de productores

| ID | Operación | Superficie actual | Servicio / caso de uso | T | Permiso | Aud. | TX / idemp. | R | Clasificación | Brecha principal |
|---|---|---|---|---|---|---|---|---|---|---|
| S01 | Consultar posición/saldos/documentos | `supplier_ledger` | `SupplierPositionService`, `SupplierLedgerService.balance` | L | UI | N | — | R0 | REUSABLE_USE_CASE | Lectura |
| S02 | Sincronizar/importar FEMAGFAB | `supplier_ledger` | `FemagFabSupplierSyncService` | E (origen solo SELECT) | SERV+ADMIN | S | IDEM | R4 | LEGACY_OWNED | Área protegida; integración externa; no exponer sin aprobación |
| S03 | Registrar pago a productor | `SupplierPaymentDialog` | `SupplierLedgerService.register_payment` | E | SERV? (helpers) | S | TX + IDEM | R3 | REQUIRES_REFACTOR | register_payment no aplica el helper de permiso internamente; idempotente y auditado |
| S04 | Anular pago/recibo de productor | Cuenta corriente productores | `SupplierLedgerService.annul_payment` | E | SERV | N | TX | R4 | SECURITY_BLOCKED | Permiso en servicio; falta clave admin |
| S05 | Registrar descuentos/retenciones | Cuenta corriente productores | `SupplierLedgerService.register_discounts` | E | UI | S | TX | R3 | REQUIRES_REFACTOR | Permiso en UI |
| S06 | Anular descuento/retención | Cuenta corriente productores | `SupplierLedgerService.annul_discount` | E | SERV | S | TX | R4 | SECURITY_BLOCKED | Permiso en servicio; falta clave admin |
| S07 | Emitir pagaré de productor | `SupplierPromissoryNoteDialog` | `SupplierPromissoryNoteService.issue` | E | SERV | S | TX + CAS | R3 | REQUIRES_ADAPTER | Permiso y numeración CAS; auditar |
| S08 | Anular pagaré | Cuenta corriente productores | `SupplierPromissoryNoteService.annul` | E | SERV | S | TX | R4 | SECURITY_BLOCKED | Permiso en servicio; falta clave admin |
| S09 | Compensar pagaré↔ticket | `SupplierCompensationDialog` | `SupplierCompensationService` | E | SERV? | S | TX | R3 | REQUIRES_ADAPTER | Wrapper y auditoría |
| S10 | Anular compensación | Cuenta corriente productores | `SupplierCompensationService` | E | SERV | S | TX | R4 | SECURITY_BLOCKED | Permiso en servicio; falta clave admin |
| S11 | Cancelar tickets FIFO | `SupplierCancellationDialog` | `SupplierCancellationService` | E | UI | S | TX | R3 | REQUIRES_REFACTOR | Permiso en UI |
| S12 | Excluir documentos de cuenta | Cuenta corriente productores | `SupplierDocumentExclusion` (servicio de importación) | E | UI | S | IDEM | R3 | REQUIRES_REFACTOR | Permiso en UI; impacto en saldo |
| S13 | Abrir libro desde importaciones | Cuenta corriente productores | `SupplierLedgerService.open_ledger_from_imports` | E | UI | S | TX | R3 | REQUIRES_REFACTOR | Permiso en UI |
| S14 | Reconciliar cambios legacy | `SupplierLegacyChangesDialog` | Reconciliación de cuenta corriente | E | UI | S | — | R4 | LEGACY_OWNED | Datos legacy; requiere validación específica |
| S15 | Importar maestros de proveedores | Cuenta corriente / importación | `SupplierImportService` | E | UI | N | IDEM | R4 | LEGACY_OWNED | Origen FEMAGFAB/legacy |
| S16 | Imprimir recibo de pago de productor / exportar | Cuenta corriente productores | `SupplierPaymentReceiptPrintService`, reportes | L | UI | S | — | R0 | REUSABLE_USE_CASE | Sin efecto de negocio |

Nota sobre S02 y S15: la clasificación R4 aplica cuando la importación o sincronización con FEMAGFAB la dispara el agente. El botón «Importar desde femagfab», la sincronización automática al abrir Cuenta corriente productores (D-2026-12-17-03) y el ajuste de saldos al reimportar (D-2026-12-17-05) conservan sus permisos actuales.

### 6.8 Tesorería (solo ARS)

| ID | Operación | Superficie actual | Servicio / caso de uso | T | Permiso | Aud. | TX / idemp. | R | Clasificación | Brecha principal |
|---|---|---|---|---|---|---|---|---|---|---|
| T01 | Consultar cuentas/saldos/movimientos (ARS) | `treasury` | `TreasuryService` | L | UI | N | — | R0 | REUSABLE_USE_CASE | Solo ARS |
| T02 | Crear/editar cuenta de tesorería | `treasury` | `TreasuryService.create_account`, `update_account` | E | UI | N | — | R3 | REQUIRES_REFACTOR | Permiso/auditoría no internos en servicio |
| T03 | Registrar movimiento (ingreso/gasto) | `TreasuryMovementDialog` | `TreasuryService.register_movement` | E | UI | N | IDEM (source_ref) | R3 | REQUIRES_REFACTOR | Permiso/auditoría no internos en servicio |
| T04 | Reversar movimiento | `treasury` | `TreasuryService.reverse_movement` | E | UI | N | TX | R4 | SECURITY_BLOCKED | Operación financiera sensible sin control interno |
| T05 | Registrar transferencia | `TreasuryTransferDialog` | `TreasuryService.register_transfer` | E | UI | N | TX | R3 | REQUIRES_REFACTOR | Permiso/auditoría no internos en servicio |
| T06 | Anular transferencia | `treasury` | `TreasuryService.annul_transfer` | E | UI | N | TX | R4 | SECURITY_BLOCKED | Sin permiso/auditoría interna; falta clave admin |
| T07 | Sembrar cuentas por defecto | `treasury` | `TreasuryService.seed_default_accounts` | E | UI | N | — | R4 | DOCUMENTED_EXCEPTION | Configuración inicial; no exponer al agente |
| T08 | Multimoneda de tesorería | — | — | — | — | — | — | — | NOT_IMPLEMENTED | Solo ARS en cuentas/movimientos |

### 6.9 Producción y stock

| ID | Operación | Superficie actual | Servicio / caso de uso | T | Permiso | Aud. | TX / idemp. | R | Clasificación | Brecha principal |
|---|---|---|---|---|---|---|---|---|---|---|
| PR01 | Consultar stock y movimientos | Stock | `StockService` | L | UI | N | — | R0 | REUSABLE_USE_CASE | Lectura |
| PR02 | Inventario inicial / reverso | `stock_initial_inventory` | `StockInventoryService` | E | UI | N | TX (load) | R4 | SECURITY_BLOCKED | Crítico de inventario; sin permiso ni auditoría internos; falta clave admin |
| PR03 | Conteo físico (abrir/líneas/cerrar) | `stock_count` | `StockCountService` | E | UI | S (cierre) | TX (cierre) | R2 | REQUIRES_REFACTOR | Permiso en UI |
| PR04 | Ingreso de materia prima (crear/confirmar/anular) | `raw_material_intake` (no accesible en sidebar) | `RawMaterialIntakeService` | E | UI | N | TX | R2 | REQUIRES_REFACTOR | Página no expuesta en sidebar; sin permiso ni auditoría internos |
| PR05 | Importar recepciones de materia prima | `raw_material_receipts` | `RawMaterialReceiptImportService` | E | — | N | IDEM (`source_key`) | R4 | REQUIRES_REFACTOR | Sin chequeo de permiso detectado en la página; sin auditoría interna |
| PR06 | Partes de producción (crear/confirmar/anular) | `production_parts` | `ProductionPartService` | E | UI | N | TX | R2 | REQUIRES_REFACTOR | Permiso solo en UI; sin auditoría interna verificada |
| PR07 | Contraste de producción | `production_contrast` | `ProductionContrastService` | L | UI | N | — | R0 | REUSABLE_USE_CASE | Solo lectura |
| PR08 | Rendimiento estimado | Producción | `EstimatedYieldService` | L | UI | N | — | R0 | REUSABLE_USE_CASE | Cálculo determinístico (default 22,33 %) |
| PR09 | Simulación/planificación de pallets | Órdenes de carga | `PalletCompositionService`, `PalletDistributionService`, `PalletPreparationPlanner` | L | UI | N | — | R0/R1 | REUSABLE_USE_CASE | Cálculo sin persistencia |
| PR10 | Configurar capacidad máxima (pallet/camión) | Parámetros / UI | `PalletCapacityService.set_*` | E | UI | N | — | R3 | SECURITY_BLOCKED | Configuración sin control interno verificado |
| PR11 | Stock faltante / alertas | Stock | `StockShortfall` | L | UI | N | — | R0 | REUSABLE_USE_CASE | Lectura |

### 6.10 Informes, gerencial y consultas

| ID | Operación | Superficie actual | Servicio / caso de uso | T | Permiso | Aud. | TX / idemp. | R | Clasificación | Brecha principal |
|---|---|---|---|---|---|---|---|---|---|---|
| I01 | Dashboard operativo | `dashboard` | Servicios de cartera/vencimientos | L | UI | N | — | R0 | REUSABLE_USE_CASE | Botón F150 deshabilitado sin destino |
| I02 | Dashboard gerencial | `managerial_dashboard` (extensión) | `ManagerialDashboardService` | L | UI/flag | N | — | R0 | REUSABLE_USE_CASE | Dato sensible de gestión; permiso gerencial |
| I03 | Rentabilidad por producto | `product_profitability` | `ProductProfitabilityService` | L | SERV+ADMIN | N | — | R0 | REUSABLE_USE_CASE | `require_administrator` verificado |
| I04 | Informes operativos (diarias, pendientes, vencimientos, trazabilidad, devoluciones, ventas por producto) | Rutas de informes (11 diálogos) | Servicios de informes | L | UI | N | — | R0 | REUSABLE_USE_CASE | Solo lectura; filtros |
| I05 | Informes gerenciales (cobranzas, despacho, riesgo, clientes, recompra) | Rutas de informes | Servicios gerenciales | L | UI | N | — | R0 | REUSABLE_USE_CASE | Solo lectura; permisos gerenciales |
| I06 | Exportar informes (Excel/PDF/HTML) | Informes | Servicios de reportes | L | UI | N | — | R0 | REUSABLE_USE_CASE | Generación de archivos |
| I07 | Exportación Excel para análisis IA | Dashboard gerencial | `export_dashboard_xlsx` | L | UI | N | — | R0 | REUSABLE_USE_CASE | Exporta datos; sin llamada LLM |
| I08 | Enviar resumen gerencial (WhatsApp/email) | Dashboard gerencial / job | `ManagerialSummaryService`, `send_managerial_summary` | E externo | UI/config | N | — | R3 | REQUIRES_ADAPTER | Efecto externo; credenciales por env |
| I09 | Publicar snapshots gerenciales/recompra a FEMAG Web | Job/sync | `ManagerialSnapshotPublisher`, `ManagerialRepurchasePublisher` | E externo | — | N | — | R3 | DOCUMENTED_EXCEPTION | Integración de sincronización; no es objetivo del agente |
| I10 | Consultar auditoría | `audit_query` | `AuditQueryService` | L | UI | N | — | R0 | REUSABLE_USE_CASE | Dato sensible; permiso de sistema |
| I11 | Centro de avisos | `avisos` | `AvisoService` | L/E | UI | N | — | R0 | REUSABLE_USE_CASE | Marcas de lectura por usuario |

### 6.11 Sistema, comunicaciones e integraciones

| ID | Operación | Superficie actual | Servicio / caso de uso | T | Permiso | Aud. | TX / idemp. | R | Clasificación | Brecha principal |
|---|---|---|---|---|---|---|---|---|---|---|
| X01 | Parámetros de numeración de remitos | Parámetros | `RemittanceSeriesService` | E | UI | N | FOR UPDATE + CAS | R4 | DOCUMENTED_EXCEPTION | Configuración crítica; no exponer al agente |
| X02 | Parámetros de WhatsApp | Parámetros | `WhatsAppCentralConfigurationService` | E | UI | S (UI) | — | R4 | DOCUMENTED_EXCEPTION | Configuración con secreto cifrado |
| X03 | Parámetros de autoenvío de presupuestos | Parámetros | `BudgetAutoSendConfigurationService` | E | UI | S (UI) | — | R4 | DOCUMENTED_EXCEPTION | Feature debe permanecer OFF hasta autorización |
| X04 | Parámetros de servidor web / URL pública | Parámetros | `WebappConfigurationService` | E | UI | S (UI) | — | R4 | DOCUMENTED_EXCEPTION | Configuración de infraestructura |
| X05 | Parámetros de documentos fiscales | Parámetros | `FiscalConfigurationService` | E | UI | S (UI) | — | R4 | DOCUMENTED_EXCEPTION | Configuración fiscal |
| X06 | Usuarios, perfiles y permisos | `user_management` | `AuthService`, `PermissionService` | E | SERV+ADMIN | S | TX | R4 | DOCUMENTED_EXCEPTION | Prohibido para el agente por política |
| X07 | Backup MySQL | Backups (ruta no registrada) | `BackupService` | E | UI | S | — | R4 | DOCUMENTED_EXCEPTION | Operación de infraestructura |
| X08 | Actualización de la aplicación | Updater | `update_service` | E | UI | N | — | R4 | DOCUMENTED_EXCEPTION | Descarga e instala binarios; fuera de alcance |
| X09 | Sync FEMAG Web (snapshots/eventos) | Job/sync | `SyncOrderPublisher`, `SyncEventConsumer`, `SyncService` | E externo | token Bearer | S (consumo eventos) | IDEM (outbox/inbox) | R3/R4 | DOCUMENTED_EXCEPTION | Infraestructura de sincronización, no capacidad de usuario |
| X10 | Importación DBF de maestros (legacy) | `legacy_dbf_import` | `LegacyDbfMasterImporter` | E | — | N | IDEM parcial | R4 | LEGACY_OWNED | Área protegida; sin permiso interno |
| X11 | Enviar WhatsApp (texto/documento) | Varias pantallas | `WhatsAppEnvioService` | E externo | UI | N | IDEM | R3 | REQUIRES_ADAPTER | Efecto externo; confirmación explícita |
| X12 | Enviar correo SMTP (extractos/presupuestos) | Cuenta corriente / presupuestos | `AccountStatementMailService` | E externo | UI | N | — | R3 | REQUIRES_ADAPTER | Efecto externo; config por env |
| X13 | Actualizar/importar cotizaciones | Job/cotizaciones | `ExchangeRateService`, `ExchangeRateUpdateService`, `ExchangeRateHistoryImportService` | E | — | S | TX + FOR UPDATE + IDEM | R3 | REQUIRES_ADAPTER | Proveedor BNA/externo; auditar; no inicial |

**Actualización de X02 · #705**. En Parámetros → WhatsApp, un administrador activo con permiso de configuración puede guardar el límite diario de listas por línea. El valor central inicial es 100. Cada inicio o reanudación lee el valor vigente y conserva el consumo de la línea durante el día argentino. Cambiar el límite no reinicia la cuenta. Al alcanzar el tope, el operador puede retomar con «Continuar envío» al día siguiente o al ampliarse el cupo.

El servicio `price_list_daily_limit.guardar_limite` revalida permisos y valor previo, y audita en la misma transacción. El cambio de este parámetro tiene deuda de cobertura `SECURITY_BLOCKED` (R4). La interfaz agéntica queda pendiente del doble control y las pruebas de paridad de #1074. La excepción de credenciales de X02 se mantiene separada.

**Envío diurno de listas · #705**. Operación masiva R4 con deuda de cobertura `SECURITY_BLOCKED` pendiente del doble control y la paridad de #1074. La confirmación se realiza en el escritorio. El motor agrupa por teléfono normalizado y usa «equipo» para el marcador de cliente de un número compartido. El modo diurno admite solo celulares seleccionados y descuenta los intentos previos del mismo usuario, línea, lista y nombre de archivo, incluso sin entrega confirmada. Revisar el total antes de enviar.

Al confirmar en horario argentino, el envío diurno opera de 08 a 20 ese día y de 08 a 12 el siguiente, cada 120 a 132 segundos sin pausa de lote inicial. Si llega al cupo o al cierre del primer día, espera hasta las 08 con FEMAG abierto y el equipo encendido. Revalida usuario, línea, cola, teléfonos y PDF al despertar. Tras cerrar el escritorio hay que retomar manualmente. Al vencer la segunda ventana se conservan los pendientes sin extender las fechas. El horario regula el inicio de las solicitudes, no la entrega del proveedor.

---

## 7. Hallazgos de seguridad, auditoría y consistencia

### 7.1 Permisos concentrados en la UI

El modelo es perfil → ítem de menú → acción (`Permission`), con `PermissionService.has_permission`. No hay contexto global de usuario: las páginas reciben `user`, los servicios reciben `current_user: str` o un `User` según el caso. La UI concentra el gate (`_can_annul_load_orders`, `_can_edit_load_order_traceability`, `_can_annul_payments`, `_can_reprint_load_orders`, `_can_use_menu_action`, helpers de tesorería, `master_abm`, etc.).

Servicios que **sí** revalidan permiso/identidad (verificado):
- `client_payment_service.annul_payment` (usuario activo, `authorized_by`, permiso "Cuenta corriente:anular:Anulación de pagos").
- `f150_dgr_service.F150DgrCorrectionService.require_permission` (admin o `Operaciones:configurar:Generar F150`).
- `master_service.update_product_cost` (`require_administrator`).
- `supplier_ledger_service`, `supplier_compensation_service`, `supplier_promissory_note_service` (anulaciones revalidan `can_annul_payments`/helpers).
- `supplier_femagfab_sync_service.run` (admin o `importar`).
- `auth_service` y `permission_service` (gestión de usuarios/permisos).

Servicios sin revalidación interna verificada (el control queda en UI o llamador): `load_order_service.annul_order` (recibe `can_annul` del llamador), `treasury_service` (mutaciones sin permiso interno), `remittance_service.annul` (sin chequeo de permiso interno), `supplier_ledger_service.register_payment`/`register_discounts` (tienen helpers `can_register_payments`/`can_annul_payments`, pero solo se aplican en las anulaciones), `supplier_promissory_note_service.issue` y `supplier_compensation_service.compensate` (helpers no invocados dentro del método), `client_service`, `master_service` (salvo `update_product_cost`), `raw_material_intake_service`, `production_part_service`, `stock_inventory_service`, presupuestos (`budget_service`) e importadores.

Consecuencia para el agente: una capacidad que invoque un método de escritura de estos servicios **no hereda la autorización del perfil** salvo que la Fase 1 agregue revalidación explícita. La UI no es un límite de seguridad confiable para un segundo consumidor (el orquestador).

### 7.2 Autorización administrativa: existe pero no está cableada

- `SENSITIVE_ACTIONS = {"anular remito", "modificar pago", "cambiar saldo inicial"}` y `requires_admin_password(action)` (`permission_service.py:95,313-314`).
- `AuthService.authorize_administrator(username, password)` valida usuario activo + contraseña + perfil administrador y audita autorización/rechazo (`auth_service.py:339-365`).
- `AdminAuthorizationDialog` (`ui/admin_authorization_dialog.py`) y `ManagerialAuthorizationDialog` (`ui/managerial_authorization_dialog.py`) existen.
- **Hallazgo:** `requires_admin_password` solo aparece en su definición y en `tests/test_permissions.py`; `AdminAuthorizationDialog` solo se usa en tests; no se encontraron call sites en `app/`. Los flujos de anulación usan el `User` logueado + `has_permission` (y `AuditReasonDialog`), no una clave adicional.
- **Matiz verificado en `AuthService.create_user`:** la verificación de administrador solo corre si `actor` es un objeto `User`; si se pasa un string auxiliar (uso de bootstrap `actor="bootstrap"`) no la aplica. Es intencional para el alta inicial, pero un wrapper agéntico debe exigir siempre un `User` autenticado.
- **Implicancia:** la política agentica R4 exige doble control; Fase 1 debe cablear la autorización administrativa y cubrirla con tests antes de exponer cualquier operación R4.

### 7.3 Auditoría explícita y no uniforme

- 154 llamadas en 52 archivos; usualmente dentro de la transacción del servicio y con rollback si falla la auditoría (test en `test_issue_983`).
- No hay IP en `AuditLog`; `workstation` puede contener IP del webapp.
- No hay interceptor/decorador global: una capacidad del agente debe invocar el caso de uso correcto y verificar que audite; los servicios con `N` en §6 requieren agregar auditoría antes de exponerse.
- `AuditService.record` relee todos los usuarios para resolver `user_id` (alias históricos), coste despreciable pero a tener en cuenta en lotes.

### 7.4 Concurrencia e idempotencia

- Fortalezas: remitos con `FOR UPDATE` + `expected_version` + CAS de serie; pagos de cliente/proveedor con `idempotency_key` única y validaciones; stock/cuenta con `source_ref` único; sync con outbox/inbox; pagarés con CAS.
- Debilidades:
  - `NumberSequence` RMW en órdenes, presupuestos, remito interno y F150 (colisiones/incrementos perdidos bajo concurrencia).
  - `client_payment_service._next_receipt_number`: CAS en bucle pero luego `sequence.save()` incondicional → posible carrera.
  - Sin versionado optimista fuera de remitos; el refresco de otras estaciones es polling 10 s.
  - Tests de concurrencia MySQL reales se saltan sin `FEMAG_TEST_MYSQL_*`; el CI no los ejecuta contra MySQL.
  - MySQL sin timeouts de conexión/lectura/escritura; workers no cierran conexión de hilo explícitamente.
  - Mantenimiento de esquema no versionado en `app/migrations`; cambios en `schema.py` idempotentes pero sin trazabilidad de migración.

### 7.5 Consistencia transaccional y trazabilidad (hallazgos del inventario de servicios)

- **Anulación de orden de carga sin atomic único:** `LoadOrderOperationService.annul` ejecuta `annul_order` → `account_ledger.reverse_for_load_order` → `stock.reverse_dispatch` sin un único `atomic` (`load_order_operation_service.py:155-169`); un fallo intermedio puede dejar el estado anulado sin reverso contable o de stock. La emisión (`issue`) sí envuelve todo en `atomic` (`:103`).
- **Reapertura de cierre:** `LoadOrderClosureService.reopen_order` revierte créditos pero no se observó reversión del stock de devoluciones registrado al cerrar (`load_order_closure_service.py:156-190`); confirmar si es intencional.
- **Tesorería sin auditoría:** `TreasuryService` no referencia `AuditService`/`AuditLog` (0 referencias); `register_movement` no abre atomic propio (reverso, transferencia y anulación sí). La trazabilidad queda en el libro (`created_by`, `source_ref`).
- **Sync con estados parciales:** `SyncEventConsumer.pull_and_apply` no muestra una transacción única que cubra aplicación del evento + inbox + auditoría + cursor; `SyncOrderPublisher.build_order`/`build_snapshot` tienen efecto lateral de escritura en `SyncEntityMap` (`ensure_entity_uid`) aunque el nombre sugiera solo construcción.
- **Autoenvío de presupuestos:** `BudgetAutoSendService` silencia excepciones de envío/auditoría y no abre atomic; un fallo no aborta el lote.
- **`RemittanceService.annul`:** solo cambia estado/motivo y audita; no revierte stock ni cuenta corriente (coherente con que la emisión del remito tampoco mueve stock/libro, pero debe quedar como regla explícita de la capacidad).

### 7.6 Datos y privacidad

- Instalación single-tenant sin aislamiento por empresa; una futura capa agéntica no debe asumir multiempresa.
- Documentos/imágenes de captura IA salen hacia el proveedor externo; solo opt-in por clave. Para la plataforma agéntica se requiere minimización, aviso y registro de metadatos (propuesto en la política).
- Credenciales de IA/SMTP en `.env` texto plano; MySQL/WhatsApp con DPAPI/Fernet. La política propone evaluar configuración centralizada segura para las claves de IA en Fase 1.

---

## 8. Validaciones ejecutadas en la Fase 0

Esta entrega es documental; se ejecutaron las validaciones mínimas del proyecto sobre el commit auditado + los documentos agregados:

| Validación | Resultado |
|---|---|
| `git diff --check` / `git diff --cached --check` | OK — sin errores de espacios (exit 0) |
| `python -m pytest` (suite completa, SQLite `:memory:`, `QT_QPA_PLATFORM=offscreen`) | **3217 passed, 44 skipped, 5 xfailed**, 170 warnings — 1365,32 s (22m45s), exit 0 |
| `python -m compileall app webapp` | OK — exit 0 |
| `python -m app.main --smoke` | OK — `FEMAG smoke OK`, exit 0 |
| Revisión visual / screenshots | No aplica: no se modificó UI ni código |

Nota: la suite se ejecutó con `TEMP`/`TMP` redirigidos a un directorio temporal dentro del workspace (`.pytest_tmp_agentic`, eliminado antes del commit) para evitar residuos; los resultados exactos y la salida se registran en el cuerpo del PR documental. (Si algún comando no pudo ejecutarse o devolvió un artefacto de limpieza conocido de Windows, se documenta explícitamente en el PR.)

---

## 9. Métricas de cobertura

### 9.1 Totales por clasificación

| Clasificación | Operaciones | % |
|---|---:|---:|
| `REUSABLE_USE_CASE` | 28 | 23.1 % |
| `REQUIRES_ADAPTER` | 15 | 12.4 % |
| `REQUIRES_REFACTOR` | 41 | 33.9 % |
| `SECURITY_BLOCKED` | 15 | 12.4 % |
| `LEGACY_OWNED` | 7 | 5.8 % |
| `NOT_IMPLEMENTED` | 2 | 1.7 % |
| `DOCUMENTED_EXCEPTION` | 13 | 10.7 % |
| `REQUIRES_NEW_USE_CASE` | 0 | 0.0 % |
| **Total** | **121** | **100,0 %** |

### 9.2 Cobertura por módulo

| Módulo | Total | REUSABLE | ADAPTER | REFACTOR | SECURITY_BLOCKED | LEGACY_OWNED | NOT_IMPLEMENTED | DOCUMENTED_EXCEPTION |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Maestros y búsqueda | 18 | 1 | 5 | 10 | 1 | 0 | 0 | 1 |
| Órdenes de carga | 15 | 5 | 1 | 7 | 2 | 0 | 0 | 0 |
| Presupuestos | 6 | 1 | 2 | 3 | 0 | 0 | 0 | 0 |
| Remitos | 7 | 1 | 0 | 4 | 2 | 0 | 0 | 0 |
| F150 | 5 | 1 | 0 | 0 | 0 | 3 | 0 | 1 |
| Cuenta corriente clientes | 11 | 2 | 1 | 5 | 2 | 0 | 1 | 0 |
| Cuenta corriente productores | 16 | 2 | 2 | 5 | 4 | 3 | 0 | 0 |
| Tesorería | 8 | 1 | 0 | 3 | 2 | 0 | 1 | 1 |
| Producción y stock | 11 | 5 | 0 | 4 | 2 | 0 | 0 | 0 |
| Informes y gerencial | 11 | 9 | 1 | 0 | 0 | 0 | 0 | 1 |
| Sistema, comunicaciones e integraciones | 13 | 0 | 3 | 0 | 0 | 1 | 0 | 9 |
| **Total** | **121** | **28** | **15** | **41** | **15** | **7** | **2** | **13** |

### 9.3 Distribución por nivel de riesgo

| Riesgo | Operaciones |
|---|---:|
| — | 2 |
| R0 | 27 |
| R1 | 1 |
| R2 | 25 |
| R3 | 32 |
| R4 | 31 |
| R0/R1 | 1 |
| R3/R4 | 2 |

### 9.4 Lecturas vs. escrituras

| Tipo | Operaciones |
|---|---:|
| Lectura (L) | 29 |
| Escritura / efecto externo (E) | 89 |
| Mixta (L/E) | 3 |

### 9.5 Lectura de las métricas

- **Cobertura agéntica real hoy: 0 de 121 operaciones (0,0 %).** Ninguna operación está expuesta a un orquestador porque el orquestador, el catálogo de capacidades y el registro de operaciones no existen en el commit auditado. Las clasificaciones describen la *preparación* de cada operación, no cobertura entregada.
- **28 operaciones `REUSABLE_USE_CASE`** (26 lecturas/exportaciones y 2 mixtas: la captura IA R1 y las marcas de lectura del centro de avisos). Son el punto de partida natural de las fases de lectura y de la capacidad IA ya existente; igualmente requieren el handler, la resolución de entidades y el control de permiso de la Fase 1/3 antes de exponerse.
- **41 `REQUIRES_REFACTOR` + 15 `REQUIRES_ADAPTER` = 56 operaciones** con lógica de negocio ya existente que necesita, respectivamente, corrección interna (permisos, concurrencia, auditoría, multimoneda) o un wrapper de capacidad. Es el grueso de las escrituras comerciales y financieras.
- **15 operaciones `SECURITY_BLOCKED`** (R4 en su mayoría: anulaciones, saldos iniciales, inventario, tesorería sensible) dependen de cablear la autorización administrativa y de revalidar permisos en servicios. No deben exponerse antes de Fase 1.
- **7 `LEGACY_OWNED`** (F150, importación DBF, FEMAGFAB, reconciliación legacy) y **13 `DOCUMENTED_EXCEPTION`** (usuarios/permisos, backup, updater, configuración, sync) quedan explícitamente fuera del alcance inicial del agente.
- **2 `NOT_IMPLEMENTED`**: multimoneda operativa de cuenta corriente de clientes y de tesorería (#959–#962 y ARS-only). El agente no puede ofrecer lo que el circuito real no tiene.
- La distribución por riesgo y tipo se calcula sobre las 11 tablas de §6 (121 filas) y se recalcula con el mismo criterio si se agregan/quitan operaciones.

---

## 10. Riesgos, deuda técnica y dependencias

| # | Riesgo / deuda | Impacto en la plataforma agéntica | Mitigación propuesta |
|---|---|---|---|
| 1 | Permisos en UI y no en servicios | Un agente que llame servicios podría saltar el control de perfil | Fase 1: `ActorContext`/política en servicios; tests negativos por capacidad |
| 2 | Autorización administrativa sin cablear | Operaciones R4 expuestas sin doble control | Fase 1: cablear `requires_admin_password` + diálogos y tests; bloquear R4 hasta entonces |
| 3 | Auditoría no uniforme | Operaciones del agente sin traza completa | Fase 1: auditoría obligatoria en el wrapper de ejecución + completar servicios faltantes |
| 4 | Concurrencia desigual / secuencias RMW | Duplicados o saltos de numeración con uso simultáneo (agente + operadores) | Fase 1: CAS/FOR UPDATE en secuencias; corregir `_next_receipt_number`; tests MySQL en CI o job dedicado |
| 5 | Multimoneda no operativa (#959–#962) | El agente no puede operar cuenta corriente en moneda extranjera | Bloquear escrituras de cuenta corriente hasta cierre del multimoneda |
| 6 | Tesorería sin permiso/auditoría interna | Riesgo financiero | No exponer hasta refactor + validación del circuito |
| 7 | Pantallas no accesibles (`raw_material_intake`, `addresses`) y botones muertos (F150 en dashboard, Ayuda) | El agente no puede confiar en la navegación como espejo de capacidades | Corregir navegación en issue aparte; la cobertura se define por servicio, no por pantalla |
| 8 | Arranque eager ~1,5 s; operaciones DB en hilo UI | El asistente debe ser asíncrono y no bloquear la UI | Fase 1: carga diferida y workers para capacidades |
| 9 | Sin timeouts MySQL y cierre de conexiones en workers | Bloqueos o conexiones colgadas | Configurar timeouts y cierre en workers |
| 10 | IA existente acoplada a MiniMax y clave en `.env` | Difícil cambiar de proveedor o centralizar configuración | Puerto `AIProvider` + config centralizada evaluada en Fase 1 |
| 11 | Issues abiertos con implementación mergeada | Ruido de seguimiento y riesgo de retrabajo | Higiene de issues en tracking #1074 (no en este PR) |
| 12 | Mantenimiento de esquema en `schema.py` sin migraciones versionadas | Riesgo al agregar tablas agenticas | Documentar patrón y agregar `ensure_*` idempotente + tests; no tocar en Fase 0 |
| 13 | Dependencia externa: proveedor IA (disponibilidad, costo, cambios de API) | Caída del asistente | Degradación: sin proveedor el flujo manual no se afecta; límites y registro de uso |
| 14 | Dependencia de datos reales sensibles | Exposición en logs/adjuntos | Minimización, opt-in, no loguear contenido, tests con datos sintéticos |

**Dependencias funcionales para fases siguientes (no son bloqueo de Fase 0):** cierre de #959–#962 (multimoneda), #1042 (épico en curso), #1068 (primera importación), #1070–#1073 (sync/timeout), definición de proveedor inicial, retención de conversaciones y política de configuración centralizada.

---

## 11. Excepciones documentadas propuestas (Fase 0)

Se proponen como `DOCUMENTED_EXCEPTION` para el alcance del agente (sujetas a aprobación del dueño en la revisión de esta Fase 0):

1. Gestión de usuarios, perfiles y permisos — nunca desde el agente (R4).
2. Backup/restauración y actualización de la aplicación — operaciones de infraestructura (R4).
3. Configuración fiscal, numeración de remitos, WhatsApp, servidor web y autoenvío — por pantallas de Parámetros (R4).
4. Sync FEMAG Web y publicación de snapshots — infraestructura (R3/R4).
5. Importación DBF legacy y sincronización FEMAGFAB — áreas protegidas (LEGACY_OWNED/R4).
6. Generación/reapertura F150 y referencia DGR — áreas protegidas (LEGACY_OWNED), salvo el preflight de solo lectura.
7. Pantallas `addresses` y `raw_material_intake` — sin acceso en sidebar actual; se documenta su estado y se corrige en issue aparte si se quiere exponer.

No se propone excluir: lecturas de maestros/órdenes/remitos/stock/cartera ARS/tesorería ARS/informes; borradores R1; y escrituras comerciales R2/R3 que, tras la Fase 1 y los refactors por dominio, cumplan permiso+auditoría+idempotencia.

---

## 12. Próximos pasos recomendados

1. **Revisar y aprobar esta Fase 0** (PR documental, sin merge automático) y las decisiones abiertas de [`AGENTIC_ARCHITECTURE.md`](AGENTIC_ARCHITECTURE.md) §10.
2. **Abrir el primer issue chico de Fase 1 (1A)** — contexto de actor, revalidación de permisos en servicios de escritura priorizados y cableado/prueba de la autorización administrativa R4 — y, por separado, los issues 1B (puerto `AIProvider` extrayendo la llamada de `order_capture_ai_service`, registro de capacidades, tablas `agent_*`, política de confirmación/idempotencia y auditoría de operaciones), 1C (hardening de concurrencia/DB) y 1D (carga diferida y worker asíncrono). Ver detalle y criterios en [`AGENTIC_ROADMAP.md`](AGENTIC_ROADMAP.md) §3 y §8.
3. En paralelo (issues aparte, no de agente): higiene de issues abiertos con implementación mergeada; corrección de `_next_receipt_number` y secuencias RMW; cierre de multimoneda #959–#962.
4. Recién con Fase 1 mergeada y validada contra MySQL real (incluidos tests de concurrencia), iniciar Fase 2 (centro de operaciones UX) y Fase 3 (lecturas).
5. Registrar en el tracking #1074 el cierre operativo de esta Fase 0: qué cambió, validaciones, riesgos, pendientes y próximo paso.

---

*Documento generado en la Fase 0 del tracking #1074 (issue documental #1075). Rama `docs/issue-1075-agentic-fase0`. No modifica código ni datos.*
