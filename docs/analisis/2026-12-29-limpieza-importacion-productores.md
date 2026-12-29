# Limpieza de la importación de productores (#1123) — 29/12/2026

## Decisión

El dueño decidió el 29/12/2026:

- La cuenta corriente de productores debe quedar **en cero**. Lo importado el
  17/12/2026 desde `femagfab` (249 documentos: 187 tickets y 62 pagarés) se
  borra.
- La sincronización con `femagfab` **no debe importar ni tickets ni
  documentos**: trae únicamente el maestro de productores (`proveedo`).
  Reemplaza al corte 2027 de #1068, que todavía importaba tickets desde el
  01/01/2027.
- Los pagarés siguen cargándose a mano en FEMAG Desktop (#1004).

Se conserva el maestro de productores: `supplier` (1116 personas) y
`supplier_legacy_code` (1141 fichas del legacy).

## Qué cambió

| Archivo | Cambio |
| --- | --- |
| `app/services/supplier_document_import_service.py` | `import_documents()` ya no crea documentos ni exclusiones: solo cuenta los tickets y pagarés de `femagfab` que no se importan y los que ya existen (`already_imported`, sin tocarlos). Se eliminó el corte 2027 y la inferencia de fechas del import. `reconcile_legacy_changes` (#1065) sigue igual para documentos importados que ya existan. |
| `app/services/supplier_femagfab_sync_service.py` | El informe de la sincronización dice explícitamente que no se importan documentos y cuántos tickets/pagarés quedaron afuera. La auditoría `importar_femagfab` registra las claves nuevas (`tickets_not_imported`, `notes_not_imported_manual_load`, etc.). |
| `app/services/supplier_import_reset_service.py` | Nuevo. Vista previa y limpieza todo-o-nada de documentos importados, exclusiones y movimientos del libro. Conserva el maestro. Solo administrador. Bloquea si hay documentos nativos, pagos, compensaciones, retenciones, imputaciones o movimientos ajenos a la importación. Audita `limpiar_importacion_productores`. |
| `app/services/supplier_position_service.py` | `SupplierPositionResult.legacy_documents`: cuántos documentos hay de `femagfab` (no nativos). |
| `app/ui/supplier_ledger.py` | Botón **Limpiar importación** (solo administrador, visible si hay documentos importados o exclusiones) con vista previa, confirmación y bloqueo. Aviso actualizado: la sincronización trae solo el maestro. |
| `scripts/reset_supplier_import.py` | Alternativa por consola: vista previa por defecto y `--apply --usuario <admin>` para borrar. |
| `tests/` | Nuevos `test_supplier_import_reset.py`; actualizados los tests de importación, sincronización, #1065, #1070 y pagarés. |

## Procedimiento operativo

1. **Backup completo de la base** antes de tocar nada.
2. Actualizar **todos los puestos** a la versión con este cambio antes de
   limpiar. Un puesto con una versión anterior (que todavía importaba tickets
   desde 2027) que abra Cuenta corriente productores dispara la sincronización
   automática con el criterio viejo y puede volver a importar tickets.
3. Entrar como **administrador** a *Finanzas → Cuenta corriente productores*.
   Debe verse el botón **Limpiar importación**.
4. Presionar **Limpiar importación**: muestra la vista previa (documentos,
   tickets, pagarés, a pagar, a cobrar, exclusiones y movimientos) y pide
   confirmación con **No** por defecto. Si hay pagos, compensaciones,
   retenciones, pagarés nativos o movimientos ajenos, no borra nada y lista los
   bloqueos.
5. Verificar que la pantalla quede en **A pagar $ 0,00**, **A cobrar $ 0,00**,
   **Neto $ 0,00** y que el maestro de productores siga disponible (el combo de
   productores y la sincronización de solo maestro).

Alternativa por consola (misma lógica y misma auditoría):

```bash
python scripts/reset_supplier_import.py                 # vista previa, no escribe
python scripts/reset_supplier_import.py --apply --usuario <admin>
```

Consultas de verificación:

```sql
SELECT COUNT(*) FROM supplier_document;             -- 0
SELECT COUNT(*) FROM supplier_document_exclusion;   -- 0
SELECT COUNT(*) FROM supplier_account_movement;     -- 0
SELECT COUNT(*) FROM supplier;                      -- 1116 (se conserva)
SELECT COUNT(*) FROM supplier_legacy_code;          -- 1141 (se conserva)
```

La limpieza deja auditoría `limpiar_importacion_productores` en
`auditlog` (módulo `Cuenta corriente proveedores`, `record_ref`
`femagfab:proveedores`) con los importes y cantidades borradas.

## Validación contra la base real (dump del 29/12/2026)

Dump `femag_desktop.sql` del 29/12/2026 09:18 importado en MariaDB WSL
(base temporal `femag_desktop_20261217_ensayo`, usuario `femagtest`).

Estado **antes** de la limpieza (coincide con producción):

| Concepto | Valor |
| --- | ---: |
| Productores | 1116 |
| Fichas del legacy | 1141 |
| Documentos | 249 (187 tickets, 62 pagarés) |
| Exclusiones | 6 por $ 1.696.085,45 |
| Movimientos del libro | 249 |
| Pagos / compensaciones / retenciones | 0 / 0 / 0 |
| A pagar | $ 729.265.705,41 |
| A cobrar | $ 47.629.752,60 |
| Neto a pagar | $ 681.635.952,81 |
| Productores con saldo en pantalla | 76 |

Resultado de ejecutar `SupplierImportResetService().reset(user=admin)`:

- Borrados: 249 documentos (187 tickets y 62 pagarés), 6 exclusiones y 249
  movimientos. Sin bloqueos.
- Después: 0 documentos, 0 exclusiones, 0 movimientos, A pagar $ 0,00, A
  cobrar $ 0,00, Neto $ 0,00, 0 filas en la posición.
- Maestro conservado: 1116 productores y 1141 fichas del legacy.
- Auditoría registrada con los importes borrados y el estado nuevo en cero.
- Volver a correr `import_documents()` con un ticket de prueba de `femagfab`
  lo cuenta como no importado y deja 0 documentos en la base.

## Pendientes

- Mergear el PR y generar/promover el RC para que la planta tenga la versión.
- Ejecutar la limpieza en la base de producción con el procedimiento de arriba
  (la validación se hizo sobre una copia del dump; la base de producción no es
  accesible desde este puesto).
- Actualizar los puestos antes de limpiar para que ninguno reimporte con el
  criterio anterior.
