# VALIDATION.md - FEMAG Desktop

Comandos conocidos para validar cambios en FEMAG Desktop. Ejecutar solo lo que aplique al alcance del issue y documentar resultados reales en el PR.

## Validaciones base

```bash
git diff --check
```

Verifica espacios en blanco problematicos y errores basicos del diff.

```bash
python -m pytest
```

Ejecuta la suite de tests del proyecto. La suite incluye el modulo `webapp`, asi que las
dependencias se instalan con `requirements-web.txt` y no con `requirements.txt`:

```bash
python -m pip install -r requirements-web.txt
```

Con solo `requirements.txt` la suite **no llega a ejecutarse**: la recoleccion aborta con
`ModuleNotFoundError: No module named 'flask'` en `tests/test_webapp_qr_orders.py`.

**En PowerShell hay que exportar `QT_QPA_PLATFORM=offscreen` antes de correrla:**

```powershell
$env:QT_QPA_PLATFORM="offscreen"
python -m pytest
```

Sin esa variable, `tests/test_load_order_closure_payments.py::test_close_without_payment_requires_and_persists_reason`
abre un dialogo modal y **la suite queda colgada indefinidamente**. El CI lo define en
`env:` dentro de `.github/workflows/ci.yml`; localmente hay que setearlo a mano.

```bash
python -m compileall app webapp
```

Compila los modulos Python dentro de `app` y `webapp` para detectar errores de sintaxis o imports
basicos. Es el mismo comando que ejecuta el CI.

## Smoke checks

```bash
python -m app.main --smoke
```

Smoke check de la app en modo normal.

```bash
python scripts/femag_operational_smoke.py
```

Smoke operativo demo/local para #105. Crea una base SQLite descartable con datos sinteticos `ISSUE105`, valida maestros minimos, orden de carga, impresion PDF, cierre/liberacion de chofer, cuenta corriente y pago. No usa datos reales ni areas protegidas.

## Validaciones futuras u opcionales

No listar comandos inexistentes como obligatorios. Si en una rama futura existe soporte explicito para modo demo, documentar el comando exacto en el PR y en este archivo junto con su resultado real.

## Tests actuales detectados

**La fuente de verdad es `pytest --collect-only`, no este documento.** Los numeros de abajo son
de una corrida real y quedan fechados; si la suite cambia, se actualiza con una corrida nueva.

```bash
py -3.12 -m pytest --collect-only -q
```

Ultima corrida registrada: **05-Oct-2026**, sobre `main` en `4c6afc0`, con
`QT_QPA_PLATFORM=offscreen` y `requirements-web.txt` instalado.

| Medida | Valor |
|---|---|
| Tests recolectados | 1383 |
| Archivos de test | 188 |
| Corrida completa | 1383 passed, ~220 s |

El total depende de la rama: `fix/issue-643-backup-real` detecta 1389 porque agrega
`tests/test_backup_service_real.py` (+6). No comparar totales entre ramas como si fueran
comparables.

Archivos con mas tests (orientativo, no inventario cerrado):

| Archivo | Tests |
|---|---|
| `tests/test_monetary_audit_readonly.py` | 54 |
| `tests/test_load_orders.py` | 54 |
| `tests/test_load_order_desktop_ui.py` | 50 |
| `tests/test_master_abm_desktop_ui.py` | 30 |
| `tests/test_legacy_dbf_importer.py` | 26 |
| `tests/test_monetary_audit.py` | 25 |
| `tests/test_schema.py` | 24 |
| `tests/test_budget_monetary_integrity.py` | 24 |
| `tests/test_issue_272_load_order_trailer.py` | 23 |
| `tests/test_issue_585_billing_split_ui.py` | 20 |

Esta tabla es orientativa y va a quedar vieja. Para el inventario vigente, correr
`py -3.12 -m pytest --collect-only -q` y agrupar por archivo.

## Matriz de validaciones por tipo de cambio

Usar esta matriz para elegir validaciones antes de abrir, marcar ready o mergear un PR. Siempre registrar los comandos ejecutados y su resultado real.

### Solo documentacion

Ejecutar:

```bash
git diff --check
git diff --cached --check
python -m pytest
python -m compileall app webapp
python -m app.main --smoke
```

Screenshots: no. Dejar escrito que no se ejecutaron porque el PR solo modifica documentacion.

### Logica funcional

Ejecutar:

```bash
git diff --check
git diff --cached --check
python -m pytest
python -m compileall app webapp
python -m app.main --smoke
```

Agregar tests enfocados del modulo si existen. Screenshots solo si el cambio tambien afecta UX.

### UX / PyQt

Ejecutar:

```bash
git diff --check
git diff --cached --check
python -m pytest
python -m compileall app webapp
python -m app.main --smoke
python scripts/generate_ux_screenshots.py
```

Screenshots o evidencia visual: obligatorios cuando hay cambios de pantalla, layout, navegacion o estados visuales. Revisar estados vacio, con datos, error y sin permiso cuando apliquen.

Antes de codificar una pantalla nueva, completar el checklist UX previo de `docs/LOOP_ENGINEERING.md`. Para cambios solo documentales del loop UX, no ejecutar screenshots.

### Impresion / reportes

Ejecutar:

```bash
git diff --check
git diff --cached --check
python -m pytest
python -m compileall app webapp
```

Agregar test o smoke enfocado si existe. Adjuntar evidencia de salida A4, PDF o preview cuando aplique. Screenshots o archivos de evidencia solo si ayudan a revisar el resultado.

### Documentacion estrategica Agentic First (Fase 0)

Un PR exclusivamente documental de `VISION.md`, `docs/architecture/AGENTIC_*.md`, `AGENTS.md`, `README.md` o criterios de validacion ejecuta la matriz **Solo documentacion** (`git diff --check`, `git diff --cached --check`, `python -m pytest`, `python -m compileall app webapp`, `python -m app.main --smoke`). No ejecuta screenshots; se deja constancia escrita.

La auditoria debe declarar el SHA de commit y de arbol auditados; los conteos (pantallas, operaciones, servicios) se recalculan si `main` avanzo y se fechan. No se publican porcentajes de cobertura inventados.

### Funcionalidad agentica (desde Fase 1)

Ademas de la validacion del tipo de cambio principal (logica, UX, impresion, etc.), todo PR que agregue o modifique una capacidad agentica debe:

- declarar el `CapabilityDescriptor` (riesgo R0-R4, permiso, contrato de entrada/salida, confirmacion, idempotencia) y su deuda de cobertura si no aplica;
- probar paridad entre interfaz tradicional y agente con el mismo caso de uso, resultado y validaciones;
- probar permisos (incluido "sin permiso" y usuario desactivado), confirmacion por riesgo, vencimiento, revalidacion de estado/saldo/version, prevencion de reejecucion por idempotencia y auditoria antes/despues;
- probar la degradacion sin proveedor de IA configurado o caido y que el arranque/smoke no cargan infraestructura de IA;
- verificar que no hay SQL generado por IA ni escritura directa del agente sobre modelos/tablas/DBF y que el proveedor no se llama dentro de una transaccion de base;
- registrar en el PR que validaciones se ejecutaron y cuales no (con motivo real).

Los tests de concurrencia contra MySQL real siguen siendo opcionales y se saltan si no estan `FEMAG_TEST_MYSQL_*`; si la capacidad toca un circuito con bloqueo real, validar contra MySQL/MariaDB real antes de habilitar escritura agentica.

### Datos demo / seed

Ejecutar:

```bash
git diff --check
git diff --cached --check
python -m pytest
python -m compileall app webapp
python -m app.main --smoke
```

Agregar validacion idempotente si existe. Confirmar explicitamente que no se usaron datos reales.

### Importacion DBF/MySQL

No implementar importacion DBF/MySQL dentro de issues documentales o loops de validacion. Cuando exista un issue especifico para importacion:

- Usar fixtures demo o sinteticos.
- Nunca usar bases reales dentro del repo.
- Validar mapeos, encoding, duplicados y errores de lectura.
- Documentar riesgos de compatibilidad legacy.

## Screenshots UX

```bash
python scripts/generate_ux_screenshots.py
```

Genera capturas para revision visual cuando el PR cambia pantallas, navegacion o estados de UI.

TODO: si el script falla o no existe en una rama, documentar el resultado real y no inventar capturas.

## Regla de documentacion

Si un comando no existe, falla o no aplica:

- Registrar el comando ejecutado.
- Registrar el resultado real.
- Explicar si queda como TODO, riesgo o validacion no aplicable.
- No reemplazarlo por una validacion equivalente sin aclararlo.

## Validacion manual

Cuando un issue no quede cubierto por tests, compileall o smoke checks, documentar una validacion manual concreta:

- Que pantalla, comando o flujo se reviso.
- Con que modo se valido: normal, demo o dato controlado.
- Que resultado se esperaba.
- Que resultado se obtuvo.

No usar remitos reales, F150 real, importacion DBF/MySQL ni logica pesada como validacion manual salvo que el issue lo pida explicitamente.

## Validaciones para cierre de PR

Antes de marcar un PR como ready o mergearlo, usar resultados frescos. No reutilizar salidas antiguas si hubo commits posteriores.

Validacion documental:

```bash
git diff --check
git diff --cached --check
```

Validacion general recomendada:

```bash
python -m pytest
python -m compileall app webapp
python -m app.main --smoke
```

Screenshots:

- Ejecutar `python scripts/generate_ux_screenshots.py` solo si hay cambios UX, pantallas o estados visuales.
- No ejecutar screenshots en PRs solo documentales.
- Si no se ejecutan, dejar el motivo en la descripcion del PR y en el comentario final de revision.

Limpieza:

```bash
git status -sb
git fetch --prune origin
```

Despues del merge, confirmar que `main` esta actualizado con `origin/main` y que no quedan cambios pendientes fuera de no trackeados explicitamente informados.

## Validaciones minimas por PR

Cada PR debe informar:

- Comandos ejecutados.
- Resultado de cada comando.
- Validaciones no ejecutadas y motivo.
- Validacion automatica y validacion manual, si corresponde.
- Si hubo screenshots o por que no aplican.
- Si se uso alguna validacion futura/opcional, el soporte explicito que la habilita.
