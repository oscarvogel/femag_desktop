# #1125 — Etapa 1: detección de oportunidades comerciales (sin envío)

> Desde #1151, las instrucciones de entorno de esta etapa quedan reemplazadas por la [configuración en base de datos](issue-1125-etapa3-agente-windows.md).

Primer tramo del agente comercial proactivo (issue #1125). Es un proceso
**headless** (sin PyQt) que detecta oportunidades con datos reales del ERP y
las puede guardar en una bandeja propia del agente. **No envía mensajes, no
toca WhatsApp y no modifica pedidos, clientes, stock, precios ni cartera.**

## Qué detecta

| Motivo (`reason`) | Criterio | Evidencia principal |
| --- | --- | --- |
| `sin_recompra` | El cliente-producto compró en el mismo tramo del mes anterior y no compró nada en el mes en curso. Reutiliza `ManagerialDashboardService.product_client_repurchase`. | Última compra, TN antes/ahora, órdenes, período equivalente, vendedor actual |
| `caida_volumen` | Compró menos que el tramo equivalente anterior: variación ≤ −`min_drop_percent` y pérdida ≥ `min_lost_tonnes`. | Variación %, TN perdidas, TN antes/ahora |
| `recompra_vencida` | La última compra se pasó de la frecuencia habitual (promedio de días entre pedidos efectivos) × `frequency_overdue_factor`, con historial suficiente (`frequency_min_orders` y `frequency_min_span_days`). | Última compra, días transcurridos, frecuencia habitual, órdenes del historial |
| `pedido_sin_seguimiento` | Pedido en estado `Pendiente`/`Borrador` con antigüedad ≥ `pending_order_min_age_days`. | Nº y fecha del pedido, estado, antigüedad, ítems y TN estimadas. `document_kind=pedido`, `is_dispatch=false`, `is_invoice=false` |

Reglas transversales:

- Sólo cuentan como compra las órdenes **efectivas** (`Emitida`/`Cerrada`); las
  anuladas y los pendientes no son compras.
- Se excluyen **clientes inactivos**.
- Si existe un **pedido pendiente** del mismo cliente-producto, la oportunidad
  de recompra queda explicada y se registra en `excluded` (`excluded_by = pedido_pendiente`)
  en lugar de abrir una alerta.
- `sin_recompra` es una **alerta comercial, no una pérdida confirmada** (queda
  escrito en la evidencia).
- El vendedor informado es la asignación actual del cliente
  (`salesperson_is_current_assignment = true`), igual que en el informe de
  recompra.
- Orden: prioridad (toneladas estimadas/perdidas) descendente y, a igualdad,
  antigüedad descendente.

## Bandeja persistente

Tabla propia `commercial_opportunity` (modelo `CommercialOpportunity`, creada
con `ensure_agent_schema`; no se exige en el arranque de puestos viejos).

- `opportunity_key` única: `motivo:cliente:producto:primer-día-del-mes` para
  recompra/frecuencia y `pedido_sin_seguimiento:pedido:cliente` para pedidos.
  Re-ejecutar el detector actualiza la fila; no duplica.
- Campos de seguimiento: `status` (`nueva`, `en_revision`, `contactada`,
  `descartada`, `cerrada`), `responsible`, `next_contact_date`.
- El detector **no pisa** el seguimiento humano. Una fila `cerrada`/`descartada`
  no se reabre sola.
- Con `full_scan`, las oportunidades que quedaron en `nueva` y ya no se
  detectan se cierran automáticamente (`closed_reason = ya_no_detectada`); las
  que un humano tomó (`en_revision`, `contactada`, `descartada`, `cerrada`) no
  se tocan.
- Los cambios de seguimiento se auditan en `AuditLog` (`module = "Agente comercial"`,
  `action = "actualizar seguimiento"`).
- Compromisos vencidos: `list_inbox(followup_due_on=...)` devuelve las
  oportunidades abiertas con `next_contact_date <= fecha` y marca
  `followup_overdue`.

## Comandos

```bash
# Simulación manual y reproducible de un cliente (sólo lee; no escribe ni envía)
python -m app.jobs.commercial_agent simulate --client-id 123 --as-of 2026-12-29

# Detecta sobre todos y actualiza la bandeja persistente
python -m app.jobs.commercial_agent snapshot --as-of 2026-12-29

# Lista la bandeja (por defecto sólo abiertas)
python -m app.jobs.commercial_agent inbox --status nueva
python -m app.jobs.commercial_agent inbox --due-on 2026-12-29
```

`simulate` no ejecuta `ensure_agent_schema`: no crea tablas ni escribe nada.
La salida es JSON con el corte, los períodos comparados, los parámetros usados,
las oportunidades y los candidatos excluidos.

## Configuración

| Variable | Defecto | Uso |
| --- | --- | --- |
| `FEMAG_MANAGERIAL_REPURCHASE_MIN_DROP_PCT` | 15 | Caída mínima (%) para `caida_volumen` (compartida con el resumen gerencial) |
| `FEMAG_MANAGERIAL_REPURCHASE_MIN_LOST_TN` | 1.0 | Pérdida mínima (TN) para `caida_volumen` |
| `FEMAG_COMMERCIAL_AGENT_MIN_PREVIOUS_TN` | 1.0 | Compra previa mínima para `sin_recompra` |
| `FEMAG_COMMERCIAL_AGENT_FREQUENCY_LOOKBACK_DAYS` | 365 | Ventana del historial para frecuencia |
| `FEMAG_COMMERCIAL_AGENT_FREQUENCY_MIN_ORDERS` | 3 | Mínimo de órdenes para estimar frecuencia |
| `FEMAG_COMMERCIAL_AGENT_FREQUENCY_MIN_SPAN_DAYS` | 30 | Antigüedad mínima del historial |
| `FEMAG_COMMERCIAL_AGENT_FREQUENCY_OVERDUE_FACTOR` | 1.5 | Días sin compra > frecuencia habitual × factor |
| `FEMAG_COMMERCIAL_AGENT_PENDING_MIN_AGE_DAYS` | 7 | Antigüedad mínima del pedido pendiente |

Los mismos valores se pueden pisar por CLI (`--frequency-min-orders`,
`--pending-min-age-days`, `--min-drop-percent`, etc.) para una simulación
puntual.

## Fuera de alcance de esta etapa

Sin mensajes de WhatsApp, sin IA, sin servicio Windows, sin envío a clientes,
sin interfaz PyQt. Eso corresponde a los tramos B y C del issue #1125.
