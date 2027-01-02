# Bitácora 2027-01-02 — Agente comercial: probar la conversación por WhatsApp de prueba real (#1155)

Continúa a #1153 (PR #1154) y forma parte de la épica #1125.

## Qué se hizo

- `CommercialTrial` (`app/services/commercial_trial.py`):
  - Acepta un `gateway` inyectable; por defecto construye
    `CommercialAgentGateway(settings)` con la configuración de la BD del
    agente (`Configurar agente → WhatsApp`).
  - `start_whatsapp()/stop_whatsapp()`: validan permisos de ver y modificar
    Pendientes, prueba no cerrada, gateway configurado, proveedor de IA
    configurado y celular válido con `clasificar_canonico`
    (`ESTADO_CELULAR`, normalizado `549...`); guardan número, inicio UTC y
    token de prueba.
  - `new_whatsapp_ref()`: referencia idempotente
    `commercial:trial:<token>:<secuencia>` por mensaje.
  - `prepare_whatsapp_send()/finish_whatsapp_send()`: envían por
    `gateway.send_text(phone, message, external_ref)` y auditan el éxito
    (`envío WhatsApp de prueba`) o el fallo (`envío WhatsApp de prueba
    fallido`) en el módulo Agente comercial. El reintento manual reutiliza la
    misma referencia.
  - `prepare_whatsapp_inbound()/finish_whatsapp_inbound()`: leen
    `gateway.list_inbound(from_iso=<inicio>, limit=50)` y filtran grupos,
    mensajes salientes, otros números, anteriores al inicio y duplicados por
    id. Usan `message` o `caption` como texto; si no hay texto clasifican
    `multimedia`.
  - El cierre por opt-out, escalamiento o respuesta inválida corta el modo
    WhatsApp y deja de aceptar envíos y entrantes.
- `CommercialTrialDialog` (`app/ui/commercial_trial.py`):
  - Fila «WhatsApp de prueba» con campo de celular, botón
    «Probar por WhatsApp»/«Detener WhatsApp» y estado de escucha.
  - Confirmación explícita con `QMessageBox.question` (default No) mostrando
    el número normalizado y advirtiendo envío real y posible doble respuesta
    si el número es un piloto. No se precarga el teléfono del cliente.
  - En modo WhatsApp la apertura y cada borrador se envían automáticamente
    por WhatsApp; el botón de simulación se oculta.
  - Polling cada 4 s en un hilo `_Call` mientras el diálogo está abierto; los
    entrantes de texto se procesan con `_start_reply(origin="whatsapp")` en
    cola secuencial; multimedia se avisa sin consultar a la IA.
  - Escribir como cliente en la ventana sigue funcionando y la respuesta del
    bot también se envía al número de prueba.
  - Error de envío: se muestra en `FormFeedback` y en la charla, bloquea el
    avance y ofrece «Reintentar envío por WhatsApp» o detener la prueba.
  - Error de lectura: aviso «Sin conexión con el gateway; reintentando…» sin
    romper el diálogo.
  - Cierre/Detener cortan el timer; `reject()`/`closeEvent()` no cierran
    mientras hay hilos trabajando.
  - Alto del diálogo 765x640, compatible con 1638x969 y 1366x768.
- Documentación: sección «WhatsApp de prueba real (#1155)» y deuda Agentic
  First en `docs/issue-1125-etapa3-agente-windows.md`.

## Decisiones tomadas

- El modo WhatsApp vive dentro del mismo diálogo del probador y usa el
  gateway/instancia configurados en la BD del agente, no la configuración
  central de WhatsApp del puesto.
- La sesión sigue siendo efímera: no escribe conversaciones, mensajes,
  oportunidades, señales, pilotos, pedidos ni outbox. Sólo registra la
  métrica técnica de consumo existente y auditoría de inicio y envíos reales.
- Se reutilizan `normalize_phone`, `_format_gateway_dt`, `_parse_gateway_dt`,
  `clasificar_canonico`, `CommercialAgentGateway` y `AuditService`, sin
  duplicar reglas.
- La lectura de respuestas se hace por polling en la ventana abierta (4 s,
  límite 50) y no por webhook; el diálogo debe permanecer abierto.
- Las validaciones previas (permisos, gateway, proveedor de IA y número) se
  aplican en el servicio y el diálogo evita pedir confirmación si algo falta.

## Bugs e inconvenientes encontrados

- En la primera pasada `start_whatsapp()` no validaba que el proveedor de IA
  estuviera configurado, aunque el issue lo exige como validación previa. Se
  agregó la comprobación en el servicio y en el diálogo antes de la
  confirmación, con test de proveedor deshabilitado.
- Los tests nuevos no cubrían permiso faltante ni confirmación negativa; se
  agregaron al test de validaciones.
- Sin bugs funcionales adicionales en la suite focalizada.

## Pruebas ejecutadas (resultados reales)

Comandos corridos desde `C:\Programacion\dante\wt-issue-1155` con
`C:\Programacion\dante\femag_desktop\.venv\Scripts\python.exe`:

- `pytest tests/test_issue_1155_trial_whatsapp.py -q`:
  **8 passed in 35.02s** (primera corrida, antes de sumar las validaciones de
  proveedor/permiso/confirmación negativa).
- `pytest tests/test_issue_1155_trial_whatsapp.py tests/test_issue_1153_trial.py
  tests/test_form_feedback.py -q`: **18 passed in 59.00s** (corrida posterior
  a los ajustes).
- `pytest` focalizado ampliado (`test_issue_1155_trial_whatsapp.py`,
  `test_issue_1153_trial.py`, `test_form_feedback.py`,
  `test_issue_1125_etapa2_whatsapp_controlado.py`,
  `test_issue_416_whatsapp_central_config.py`,
  `test_issue_412_whatsapp_api.py`, `test_ui_smoke.py`):
  **92 passed in 107.32s**.
- `python -m compileall -q app`: **OK** (exit 0).
- `git diff --check`: **OK** (exit 0).
- `QT_QPA_PLATFORM=offscreen python -m app.main --smoke`: **FEMAG smoke OK**.
- Render con plataforma Windows y fuentes reales a 765x640 (entra en
  1638x969 y 1366x768): diálogo inicial, respuesta simulada y modo WhatsApp
  activo con envío real simulado; sin recortes ni superposiciones.
- `git diff --check`: **OK**.

## Cobertura de tests nuevos

`tests/test_issue_1155_trial_whatsapp.py`:

1. `test_whatsapp_requires_gateway_valid_number_and_starts`: gateway
   deshabilitado, proveedor de IA deshabilitado, números inválidos, inicio
   válido, auditoría de inicio y permiso faltante.
2. `test_send_whatsapp_uses_phone_ref_and_audits`: envío por el gateway con
   número y `external_ref`, auditoría de éxito y de fallo.
3. `test_poll_filters_by_test_number_window_groups_and_dedupes`: filtros de
   número, ventana, grupos, salientes, duplicados y multimedia; errores de
   lectura.
4. `test_closed_trial_blocks_whatsapp_and_inbound`: opt-out cierra la sesión
   y bloquea envíos y escucha.
5. `test_dialog_whatsapp_interaction_typed_and_from_phone`: confirmación con
   número, envío de apertura, entrante desde el número de prueba que genera
   respuesta y envío, y mensaje escrito en la ventana que también se envía
   por WhatsApp.
6. `test_dialog_without_gateway_or_invalid_number_does_not_send`: sin
   gateway, número inválido, proveedor deshabilitado y confirmación negativa
   no envían ni inician.
7. `test_dialog_send_failure_retry_stop_and_poll_error`: error de envío,
   reintento con la misma referencia, error de lectura y detención.
8. `test_dialog_multimedia_and_other_numbers_are_ignored`: multimedia y otros
   números no consultan a la IA.

## Pendientes

- Prueba manual contra WhatsApp real y gateway/instancia de producción: no se
  ejecutó envío real desde este entorno; los tests usan gateway simulado.
- Generar un RC de escritorio para que la función llegue al puesto, si el
  dueño lo requiere.
- Cobertura Agentic First: exponer el ensayo y el envío real de prueba como
  herramienta del orquestador agéntico (R3/R4, doble control y confirmación
  con número destino) queda como deuda de #1125.
- El modo WhatsApp no valida horario comercial, entrega ni acuse de lectura
  del gateway; sólo prueba envío y recepción por polling.
