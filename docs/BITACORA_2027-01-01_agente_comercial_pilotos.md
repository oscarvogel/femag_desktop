# Bitácora 2027-01-01 — Agente comercial: pilotos por selección y aprobación humana (#1149)

## Qué se hizo

- Modelo propio `CommercialPilotClient` (tabla `commercial_pilot_client`) en
  `app/models/commercial_agent.py`, registrado en `AGENT_MODELS`.
- Configuración nueva en `CommercialAgentSettings`:
  `pilot_source` (`env` por defecto, `db` para usar la selección) y
  `approval_required` (`true` por defecto, `false` para envío automático).
- Allowlist del modo `db` en `CommercialMessagingService._allowlist()` a partir
  de los pilotos activos, con `_send_phone`, `normalize_phone`, sin duplicados
  y fail closed si queda vacía.
- Aprobación humana de salientes: estado nuevo `descartado` en
  `CommercialMessage.OUTBOUND_STATUSES`; con `approval_required=true` el
  outbox sólo despacha `pendiente`.
- Servicio `CommercialPilotService` con búsqueda de clientes, alta/baja/reactivación
  de pilotos, allowlist, bandeja de salientes, conversaciones, aprobación,
  descarte, pausa/reanudación delegada y resumen de estado. Escrituras atómicas
  y auditoría en módulo `Agente comercial`.
- CLI: `pilot-list`, `pilot-add`, `pilot-remove`, `drafts`, `approve`,
  `discard` y `pilot-status`.
- Pantalla PyQt5 `CommercialAgentPilotPage` en
  `app/ui/commercial_agent_pilot.py`, ítem “Agente comercial” en Informes y
  registro de la ruta `commercial_agent_pilot` en el escritorio, dentro de un
  área desplazable.
- Documentación: variables nuevas en `installer/commercial_agent.env.example`,
  sección de piloto/aprobación en `docs/issue-1125-etapa2-agente-whatsapp.md`
  y tabla de configuración en `docs/issue-1125-etapa3-agente-windows.md`.
- Tests nuevos `tests/test_issue_1149_pilotos_agente_comercial.py` y
  `tests/test_issue_1149_pantalla_pilotos.py`; actualización de los helpers
  `_settings` de los tests de la etapa 2 y del menú/smoke.

## Decisiones tomadas

- La allowlist `db` y `CommercialPilotService.pilot_allowlist()` comparten el
  mismo helper (`pilot_allowlist_from_db`) para no duplicar la regla de
  teléfono de #923 ni la normalización.
- `STATUS_DISCARDED` queda en `OUTBOUND_STATUSES` (para métricas/consultas)
  pero fuera de `DISPATCHABLE_STATUSES`: un descartado nunca se envía, ni con
  aprobación obligatoria ni con envío automático.
- Aprobar deja el mensaje en `pendiente` (listo para la próxima corrida); no
  envía en el momento. Descartar un borrador de una conversación en `borrador`
  cierra la conversación con `closed_reason = "borrador_descartado"`.
- La pantalla construye los widgets con todos los nombres de objeto estables y
  carga datos en `refresh()`; la carga inicial no muestra diálogos modales para
  no bloquear el armado de la ventana si faltan tablas del agente.
- Los mensajes internos/no salientes se rechazan también por rol
  (`cliente`/`sistema`/`humano`) además de dirección y estado `interno`.

## Ronda 2 — correcciones de la revisión del coordinador

- **Instalador Windows** (`scripts/instalar_commercial_agent.ps1`): lee,
  valida (`env`/`db`, `true`/`false`) y escribe normalizados
  `FEMAG_COMMERCIAL_AGENT_PILOT_SOURCE` y
  `FEMAG_COMMERCIAL_AGENT_APPROVAL_REQUIRED`. La allowlist del env sólo es
  obligatoria con `PILOT_SOURCE=env`; con `db` puede quedar vacía. Tests nuevos
  en `tests/test_issue_1125_etapa3_agente_windows.py` y doc de etapa 3
  actualizada.
- **Estado real de la pantalla**: `CommercialPilotService.status_summary()` lee
  el env del agente (`FEMAG_COMMERCIAL_AGENT_ENV_FILE` o
  `C:\ProgramData\FEMAG\commercial_agent.env`) sin mutar `os.environ`, con las
  variables del proceso pisando al archivo; devuelve `config_source`
  (`archivo`/`proceso`/`None`) y `config_path`. Si no hay archivo ni variables
  del agente, la pantalla avisa que la configuración está en el servidor y
  oculta los avisos de envío. Tests nuevos en
  `tests/test_issue_1149_pantalla_pilotos.py` y fixture determinista con
  `FEMAG_COMMERCIAL_AGENT_ENV_FILE` temporal.
- **Allowlist `db`**: `pilot_allowlist_from_db()` ignora clientes inactivos sin
  borrar la fila del piloto; test agregado.
- **Outbox con `message_id`**: un borrador con aprobación obligatoria se informa
  en `omitidos` con motivo `requiere_aprobacion`; test agregado y doc de etapa 2
  actualizada.
- **Altura de la pantalla**: se compactaron márgenes/espaciados y alturas
  máximas de tablas/texto (`candidates` 110, `pilot_clients` 90, `outbox` 110,
  texto 64, `conversations` 90). Captura offscreen: a 1638x969 entra completa
  sin barra vertical (incluso con avisos visibles) y a 1366x768 conserva el
  `QScrollArea` con barra vertical, sin recortes ni superposiciones.
- **Documentación**: `docs/issue-1125-etapa2-agente-whatsapp.md` ampliada con
  la lectura del env del agente y `requiere_aprobacion`.

### Validaciones de la ronda 2 (resultados reales)

- Suite focalizada de `TAREA.md` (incluye los tests nuevos del instalador en
  `test_issue_1125_etapa3_agente_windows.py`):
  **255 passed in 139.05s**.
- `python -m compileall app`: **OK**.
- `git diff --check`: **OK**.
- `QT_QPA_PLATFORM=offscreen python -m app.main --smoke`: **FEMAG smoke OK**.
- Render offscreen de la pantalla con datos de ejemplo a 1638x969 y 1366x768:
  sin recortes ni superposiciones; `sizeHint` de la página ~890 px.

## Ronda 3 — test no determinista por reloj real

- `test_list_outbox_y_list_conversations_solo_de_pilotos_activos` fallaba de
  forma independiente porque `_mkconversation` no fija `updated_at`: las dos
  conversaciones quedaban con el reloj real y `conv_dos` podía superar el
  último movimiento de `conv_uno`.
- Se corrigió sólo el test (sin tocar `list_conversations()`): se fijan
  explícitamente con `CommercialConversation.update(...)` los `updated_at` de
  `conv_uno` (2026-12-30 14:00 UTC) y `conv_dos` (2026-12-30 13:00 UTC), y
  `last_inbound_at` de `conv_uno` (2026-12-30 15:00 UTC), usando `UPDATE` para
  que `BaseModel.save()` no pise el valor con `utc_now()`.
- Validación de la ronda 3: test aislado
  `test_list_outbox_y_list_conversations_solo_de_pilotos_activos`:
  **1 passed in 0.77s**.

## Ronda 4 — avisos de la pantalla con FormFeedback

- **Causa**: `tests/test_form_feedback.py`
  (`test_ui_has_no_direct_qlabel_assignments_for_operational_feedback`, regla
  #296) fallaba porque `approval_warning` y `source_warning` de
  `app/ui/commercial_agent_pilot.py` se construían con `QLabel`; los nombres
  con “warning” deben usar `FormFeedback`.
- **Corrección**: ambos avisos pasaron a
  `FormFeedback("pilotApprovalWarningLabel")` y
  `FormFeedback("pilotSourceWarningLabel")`, mostrando con `show_warning(...)`
  y limpiando con `clear_message()`. Se ajustaron las aserciones del test de
  pantalla a `.message`. Sin cambios en la lógica del servicio.
- **Resultados**:
  - `pytest tests/test_form_feedback.py -q`: **5 passed in 2.58s**.
  - `pytest tests/test_form_feedback.py tests/test_issue_1149_pantalla_pilotos.py -q`:
    **14 passed in 24.98s**.
  - `pytest tests/test_issue_1149_pilotos_agente_comercial.py -q`:
    **25 passed in 3.21s**.

## Bugs e inconvenientes encontrados

- Los tests existentes de la etapa 2 (`whatsapp_controlado` y
  `agenda_seguimiento`) construían `CommercialAgentSettings` sin
  `approval_required` y esperaban despacho automático de borradores. Se pasó
  `approval_required=False` en sus helpers `_settings`, tal como pide el issue,
  para que sigan validando el camino automático.
- En el test propio de orden de conversaciones, la conversación creada después
  quedaba primera por `updated_at`; se ajustó el test para fijar explícitamente
  el último movimiento de la conversación esperada.
- No se encontraron bugs funcionales adicionales en la suite ejecutada.

## Pruebas ejecutadas (resultados reales)

Comandos corridos desde `C:\Programacion\dante\wt-issue-1149` con
`C:\Programacion\dante\femag_desktop\.venv\Scripts\python.exe`:

- `pytest` de
  `test_issue_1149_pilotos_agente_comercial.py`,
  `test_issue_1149_pantalla_pilotos.py`,
  `test_issue_1125_etapa2_whatsapp_controlado.py`,
  `test_issue_1125_etapa2_motor_conversacional.py`,
  `test_issue_1125_etapa2_agenda_seguimiento.py`,
  `test_issue_1125_etapa3_agente_windows.py`,
  `test_issue_1125_commercial_opportunities.py`,
  `test_ux_menu_por_tareas.py`, `test_ui_smoke.py`:
  **245 passed in 155.73s**.
- `python -m compileall app`: **OK** (sin errores).
- `git diff --check`: **OK** (sin salida).
- `QT_QPA_PLATFORM=offscreen python -m app.main --smoke`:
  **FEMAG smoke OK**.

## Pendientes

- Validación visual manual con el estilo/fuentes reales de la app en
  1638x969 y 1366x768 (se validó con captura offscreen y métricas de layout).
- Prueba manual contra MySQL real y con el EXE/instalador de Windows; la
  suite usó SQLite en memoria, gateway simulado e instalación de prueba con
  `-SkipTask`/`-SkipSchemaInit`.
- No se hizo commit, push ni PR: los cambios quedan en el working tree para
  revisión del coordinador.
