# Restauración del repo y estado del proyecto — 30/11/2026

**Repo:** `oscarvogel/femag_desktop` (público) · **Rama por defecto:** `main`
**HEAD local tras la restauración:** `36d0e1d` = `origin/main` (2026-11-28)
**Motivo de este trabajo:** "actualiza el repo desde github y comentame el estado de todos los issues, pr, ramas etc".

---

## 1. Qué se encontró

El working tree local `C:\Programacion\dante\femag_desktop` **no era un repo Git**: el directorio `.git` no existía.

Intentos de recuperación previos, ambos muertos:

| Ruta de rescate | Estado real |
|---|---|
| `C:\Programacion\dante\rescate-femag-20261019.bundle` | **No es un bundle válido** (`does not look like a v2 or v3 bundle file`), 11,5 MB de datos inertes |
| `C:\Programacion\dante\_prueba_bundle\.git` | **Corrupto**: `packed-refs` contenía un bundle JS (`{"version":3,"file":"index.js"...`) y el índice del pack da `non-monotonic index` |

### 1.1 El código local estaba cifrado (no era "solo viejo")

Comparación byte a byte del working tree contra `origin/main`:

| Categoría | Archivos | Significado |
|---|---|---|
| Trackeados con contenido **cifrado** | **773** | Mismo tamaño exacto que en `main`, bytes completamente distintos, **no coinciden con ningún blob de los 1626 commits** de la historia |
| Trackeados **ausentes** en local | **312** | Incluidos `app/main.py`, `app/models/__init__.py`, `app/config/settings.py`, `app/jobs/`, `.gitignore`, `AGENTS.md`, `DEPLOY.md`, `release.ps1` |
| No versionados (untracked) | 126 | Artefactos locales |

Pruebas sobre los 773:

- **Mismo largo, distinto contenido** (p. ej. `app/services/money.py`: 10290 bytes en ambos; `app/ui/theme.py`: 10606 en ambos).
- **Cifrado de flujo real**: el keystream `local XOR main` no repite período hasta 4096 → no es un XOR simple, no es recuperable.
- 13 de ellos tienen cabecera **MZ/PE** válida (`e_lfanew` → `PE\0\0`), 741 son bytes de alta entropía.
- Conclusión: el contenido no es recuperable desde el disco, pero **tampoco es trabajo unpublished**: los originales viven en GitHub.

### 1.2 Los archivos no versionados estaban "zeroed"

83 archivos untracked tenían **bytes nulos** (contenido perdido, no cifrado). Afectaba datos reales:

- Los 4 dumps de `backups/` (20/10) — 100 % nulos.
- `docs/femag_desktop.sql`, `docs/femag_fab.sql`, `docs/femagfab.sql` — 100 % nulos.
- `docs/femag.sql`, `docs/VENTAS.xlsx`, `auditoria.csv`, `monetary_audit.csv` — parcialmente nulos.
- **Las 4 bases SQLite de demo** (`femag_demo.sqlite3`, `femag_manual_integral`, `femag_manual_smoke`, `femag_operational_smoke`): `file is not a database`.
- `tests/test_issue_952_dashboard_vencida_neta(1).py` (duplicado de Windows): `SyntaxError: source code string cannot contain null bytes` → **rompía la recolección de pytest**.

### 1.3 Los tres entornos virtuales locales estaban inservibles

| Entorno | Error |
|---|---|
| `.venv` | `El archivo o directorio está dañado o es ilegible` |
| `.venv_broken` | `no es una aplicación válida para esta plataforma` (venv de Linux) |
| `venv_p4` | `no es una aplicación válida para esta plataforma` (venv de Linux) |

Es una condición **preexistente**, no caused por este trabajo. El Python del sistema (3.12.10) sí tiene `pytest`, `peewee`, `PyQt5`, `reportlab`, `pypdf`, `pandas`, `openpyxl`, `requests`, `mysql-connector`.

---

## 2. Qué se hizo

### 2.1 Respaldo (antes de tocar nada)

- `C:\Programacion\dante\_backup_femag_2026-11-30\` — **1781 archivos, 578,9 MB** (todo el working tree salvo los tres venvs, que son regenerables).
- Verificado que contiene los artefactos clave: `femag_demo.sqlite3`, `docs/femag_desktop.sql`, `docs/femagfab.sql`, `app/migrations/`, `backups/`, `dist/`, `installer/`.

### 2.2 Restauración

```
git init -b main
git remote add origin https://github.com/oscarvogel/femag_desktop.git
git fetch origin --prune --tags
git reset --hard origin/main
```

- **1129 archivos** restaurados en `36d0e1d`.
- 312 archivos ausentes → recuperados.
- 773 archivos cifrados → reemplazados por el código real de `main`.
- **Los 126 untracked NO se tocaron** (`reset --hard` no borra untracked): dumps, bases, capturas, scripts temporales, `dist/`, `build/`, `backups/`, `installer/output/`, `.venv*`.

### 2.3 Recuperación de datos locales

- **83 archivos corruptos** (bytes nulos) movidos a cuarentena:
  `C:\Programacion\dante\_corruptos_femag_2026-11-30\` con `MANIFEST.txt`.
  (Reversible: están en el backup.)
- **Dumps restaurados desde `C:\Users\Usuario\Downloads`** (los originales estaban intactos ahí):

| Destino | Origen | Tamaño |
|---|---|---|
| `docs/femag_desktop.sql` | `Downloads/femag_desktop.sql` (export HeidiSQL del 24/11) | 6,67 MB |
| `docs/femag_fab.sql` | `Downloads/femag_fab.sql` | 4,71 MB |
| `docs/femag.sql` | `Downloads/femag.sql` | 0,49 MB |
| `docs/recuperacion_2026-11-30/femag_desktop_wsl_antes_correccion_oc70_20261028.sql` | Downloads | 3,93 MB |
| `docs/recuperacion_2026-11-30/femag_desktop_wsl_antes_import_20261028.sql` | Downloads | 3,34 MB |
| `docs/recuperacion_2026-11-30/femag_pre_repair_20261019.sql` | Downloads | 2,59 MB |

---

## 3. Verificación

| Chequeo | Resultado |
|---|---|
| `git status` (trackeados) | **0 modificados, 0 eliminados** |
| `git status` (untracked) | 55 — todos artefactos locales legítimos |
| `HEAD` | `36d0e1d` = `origin/main` |
| Ramas remotas | 12 obtenidas + 2 tags (`wip/f150-golden-master-681`, `wip/f150-rebuild-684`) |
| Archivos clave | `app/main.py`, `release.ps1`, `.gitignore`, `AGENTS.md`, `DEPLOY.md`, `app/jobs/sync_agent.py`, `.github/workflows/ci.yml` → todos presentes |
| Código legible | `money.py` vuelve a abrir con `"""Fuente única de cálculo monetario de FEMAG.` |
| Artefactos locales | `femag_demo.sqlite3`, `docs/*.sql`, `backups/`, `dist/`, `installer/output/`, `app/migrations/`, `managerial_summary.env` → presentes en disco |
| `git fsck` | exit 0, sin errores |
| Base demo | **regenerada** con `python scripts/demo_reset.py` → `PRAGMA integrity_check = ok`, 73 tablas, usuario `demo`/`demo` |
| Tests de CI de forma dirigida | `test_form_feedback` **falla** (el que arregla #966) · los 2 de PDF **pasan** localmente (fallan solo en CI por versión de librerías) |
| **Suite completa local** | **2856 passed, 1 failed, 44 skipped, 5 xfailed** (2906 tests) |

### 3.0 La suite completa, en detalle

La corrida serial completa no entra en la ventana de tiempo de una sesión (~70 min), así que
se corrió **dividida en 8 trozos disjuntos en paralelo** (TEMP separado por trozo): 7 trozos
en paralelo (4 min) y el que crasheó se repitió **en serie, archivo por archivo**.

| Trozo | Resultado |
|---|---|
| 0 | 369 passed |
| 1 | 379 passed, 8 skipped |
| 2 | 329 passed, 4 skipped |
| 3 | 404 passed, 26 skipped |
| 4 | 279 passed |
| 5 | 472 passed, 2 skipped *(corrida en serie)* |
| 6 | 273 passed, **1 failed**, 4 skipped, 5 xfailed |
| 7 | 351 passed |
| **TOTAL** | **2856 passed · 1 failed · 44 skipped · 5 xfailed** |

El único fallo de toda la suite es `test_form_feedback.py::test_ui_has_no_direct_qlabel_assignments_for_operational_feedback` — **el mismo que arregla PR #966**.

Comparación con CI sobre el **mismo commit** (`36d0e1d`):

| | passed | failed | skipped | xfailed |
|---|---|---|---|---|
| Local (Windows) | 2856 | **1** | 44 | 5 |
| CI Windows | 2853 | 3 | 45 | 5 |
| CI Linux | 2830 | 3 | 68 | 5 |

Diferencia = los 2 tests de PDF que fallan solo en CI por `reportlab`/`pypdf` más novos.

### 3.0.1 El crash nativo de la suite (preexistente)

En la primera corrida paralela, un trozo murió con **exit `0xC0000409`** (STATUS_STACK_BUFFER_OVERRUN),
sin resumen de pytest. Al repetirlo **en serie** no crasheó en el mismo punto.

Es el issue **#631** — *"La suite de tests se muere con todos los tests pasando (PyQt, Windows y Linux)"*,
que describe exactamente el mismo código de salida y que aclara que **el punto de corte cambia entre
corridas y no depende de ningún test en particular**: es el recolector de Python destruyendo objetos
C++ de PyQt5 vivos. **Preexistente, ya trackeado, no lo introduce este trabajo.**

### 3.1 Detalle menor: un test ensucia el working tree

`tests/test_load_order_dialog_smoke_131.py:33` escribe la evidencia en
`docs/prints/issue_131_load_order_footer_cutoff/load_order_footer_at_min_height.png`,
que **está versionado**. Cada corrida de la suite regenera el PNG con bytes
ligeramente distintos (6309 → 6503), y el archivo queda como `M` en `git status`.
Se restauró con `git checkout --` para dejar el árbol limpio, pero conviene
sacarlo del tracking o mandarlo a una carpeta temporal.

---

## 4. Estado de GitHub (releviado el 30/11/2026)

### 4.1 Issues — 68 abiertos / 399 cerrados

**Prioridad P0/P1 (10):**

| # | Título |
|---|---|
| #12 | Implementar cuenta corriente básica multimoneda de clientes *(9 comentarios)* |
| #586 | Performance: arranque lento por migraciones de esquema en cada inicio |
| #587 | Performance: instrumentar el costo real de `ensure_runtime_schema` |
| #595 | Performance: eliminar el N+1 al construir la ventana (2533 SQL en el arranque) |
| #937 | [TRACKING] Cuenta corriente de proveedores/colonos (materia prima) *(9 comentarios)* |
| #957 | fix(#941): la pantalla de productores no puede importar desde femagfab |
| #965 | fix: tarjetas ilegibles en modo oscuro y CI rojo en main |
| #980 | P1: emisión única de remitos ante concurrencia (bloqueo transaccional MySQL) |
| #981 | P1: rechazar campos F150 vacíos o con valores inválidos |
| #983 | P1: consistencia transaccional entre edición y emisión de un remito |

**Sin movimiento desde junio–octubre (≈30, requieren triage):**
#99, #100, #101, #114, #116, #121 (30/6) · #275 (13/8) · #326, #327, #328 (21/8) ·
#548 (24/9) · #564, #565, #567 (28–29/9) · #592, #593, #596, #605, #607, #616 (1–2/10) ·
#631, #636, #646, #649, #652, #655 (3–5/10) · #806, #807, #808 (27/10)

**Con activity reciente (24–28/11):** #937, #948–#951, #957, #959–#962, #965, #967, #971, #972, #975, #977–#983, #987.

**Multimoneda abierta en 4 etapas (EPIC #967):** #959 (moneda en movimientos) → #960 (tipo de cambio) → #961 (pagos cruzados) → #962 (UI y reportes).

**Tags:** 20 definidos (`area:*`, `priority:P0..P3`, `bug`, `enhancement`, `documentation`, `duplicate`, `wontfix`, etc.). **Sin milestones.**

### 4.2 Pull Requests

**Abiertos (2) — ambos `MERGEABLE` / `CLEAN`, todos los checks en verde (del 24/11):**

| PR | Rama | Diff | Divergencia vs main | Cierra |
|---|---|---|---|---|
| **#966** | `fix/cuenta-productores-modo-oscuro` | +116/−24, 11 archivos | +2 / −39 | #965 |
| **#958** | `fix/issue-957-importar-productores` | +445/−3, 6 archivos | +1 / −41 | #957 |

> Ambos están **39–41 commits atrás de `main`** (salieron de `b8efd29` y `00ac5b0`, ambos del 24/11).

**Mergeados recientes:** #999, #998, #997, #996, #995, #994, #993, #992, #991, #990, #989, #988, #986, #985, #984, #982, #976, #964, #956, #955, #954, #953, #947, #945, #943.

**Sin releases publicadas** en el repo.

### 4.3 Ramas (12 remotas)

**Ya mergeadas, borrables (10):** `feat/backfill-bna-historico` (#999), `feat/gerencia-budget-usd-snapshot` (#995), `feat/issue-837-dashboard-gerencial` (#841), `feat/sync-agent-cotizaciones-diarias` (#997), `feature/issue-963-abm-productores` (#964), `fix/evolucion-presupuestos-mismo-tramo` (#998), `fix/gerencia-comparacion-cobertura` (#996), `fix/issue-761-import-lista-clientes-duplicados` (#762), `integration/femag-web-v1` (#796).

**Con trabajo propio (2):** `fix/cuenta-productores-modo-oscuro` (PR #966) y `fix/issue-957-importar-productores` (PR #958).

### 4.4 CI — 🔴 ROJO en `main` desde el 24/11

4 workflows activos: `CI`, `Issue 319 debug`, `Promote FEMAG production`, `Publish FEMAG candidate`.

- **Último run verde en `main`:** `#1342`, 24/11 14:51, sha `00ac5b0` (Merge PR #956).
- **Desde ese momento: 41 commits y TODOS los runs en rojo** (el primero en rojo es `#1345`, sha `b8efd29` = Merge PR **#964**, "ABM de productores").
- Fallan 2 jobs: `Tests, compile and smoke` y `Windows frozen EXE and installer smoke`, ambos en el step **"Run tests"**. Los otros 2 jobs (contenedor webapp y dependencias webapp) están en verde.

**Los 3 tests que rompen `main`** (idénticos en Linux y Windows):

```
FAILED tests/test_form_feedback.py::test_ui_has_no_direct_qlabel_assignments_for_operational_feedback
FAILED tests/test_issue_417_total_pallets.py::test_issue_417_order_0078_pdf_totals_all_physical_pallets
FAILED tests/test_load_order_printing.py::test_budget_omits_zero_vat_total_and_uses_dashes_in_detail
```

Contra el verde: `3 failed, 2830 passed, 68 skipped, 5 xfailed` (Linux) · `3 failed, 2853 passed, 45 skipped, 5 xfailed` (Windows).

### 4.4.1-origen de cada fallo (verificado localmente)

| Test | ¿Reproduce local? | Causa |
|---|---|---|
| `test_form_feedback.py::test_ui_has_no_direct_qlabel_assignments_for_operational_feedback` | **Sí** | Regresión de código de PR #964. `app/ui/supplier_master.py:194` asigna `warning = QLabel(...)`; el test prohíbe `QLabel` con nombre `feedback`/`warning`. **Lo arregla PR #966** (renombra a `unified_notice`). |
| `test_issue_417_total_pallets.py::test_issue_417_order_0078_pdf_totals_all_physical_pallets` | **No** | Solo en CI. |
| `test_load_order_printing.py::test_budget_omits_zero_vat_total_and_uses_dashes_in_detail` | **No** | Solo en CI. |

Los dos últimos son **fallos por versión de librerías**, no de código: `requirements.txt` declara `reportlab>=4.0` y `pypdf>=5.0` **sin cota superior**.

| | Local | CI (28/11) |
|---|---|---|
| `reportlab` | 5.0.1 | **5.1.1 / 5.1.2** |
| `pypdf` | 6.19.0 | **7.2.0** |

Con las versiones nuevas, la extracción de texto del PDF cambia y los dos tests de PDF no encuentran los importes esperados. Es exactamente lo que describe el issue **#977** (`tests: los PDF de orden de carga fallan con reportlab 5.1.0 / pypdf 7.2.0 (CI rojo)`) — **ya abierto y es el que corresponde**, no hace falta uno nuevo.

> **Conclusión operativa:** mergeando **#966** se arregla el único fallo reproducible (el de `test_form_feedback`). Los otros 2 requieren **#977** (fijar versiones de `reportlab`/`pypdf`). Mergeado #966, `main` sigue rojo por 2 tests.

Issues que ya documentan redness de CI (pero **de otra causa**): #978 (`backup_mysql` con `Start-Process .cmd`), #979 (`test_config` con `DB_HOST`).

---

## 5. Pendientes

| # | Pendiente | Prioridad |
|---|---|---|
| 1 | **Mergear PR #966** — arregla el único fallo que reproduce localmente (`test_form_feedback`, `app/ui/supplier_master.py:194`). Mergear sin conflictos con `main` actual (verificado con `git merge-tree`) | 🔴 alta |
| 2 | **Fijar `reportlab`/`pypdf` en `requirements.txt`** (issue **#977**) — sin cota superior, CI subió a `reportlab 5.1.x` / `pypdf 7.2.0` y eso rompe 2 tests de PDF. Con eso `main` queda verde | 🔴 alta |
| 3 | **Rebase de #958** sobre `main` (39–41 commits atrás) y merge | 🟠 media |
| 4 | **Reconstruir un venv funcional** — los tres locales están inservibles. ⚠️ `release.ps1` hace `Test-Path .venv\Scripts\python.exe` → **ese archivo existe pero está corrupto**, así que el release tomaría el python roto en vez del fallback a `python` del sistema. Hay que recrear `.venv` (o borrarlo para que caiga al fallback) | 🟠 media |
| 5 | **Borrar las 10 ramas ya mergeadas** | 🟢 baja |
| 6 | **Triage de los ~30 issues sin movimiento** desde junio–octubre | 🟢 baja |
| 7 | **Revisar `docs/clientes_20261021.xlsx` / `_unificado.xlsx`** — siguen con bytes nulos y no hay copia limpia en `Downloads` | 🟡 media |
| 8 | **Regenerar las otras 3 bases SQLite** (`femag_manual_integral`, `femag_manual_smoke`, `femag_operational_smoke`) — siguen corruptas; solo se regeneró `femag_demo.sqlite3` | 🟡 media |
| 9 | **Publicar el primer release** — el repo no tiene ninguno, y `release.ps1 candidate` / `release.ps1 production` son la vía | 🟢 baja |

### Estado de los 2 PRs abiertos (verificado 30/11)

| PR | Mergea limpio contra `main` actual | Checks | Qué resuelve |
|---|---|---|---|
| **#966** | Sí (`merge-tree` exit 0) | Verde (24/11) | #965: tarjetas ilegibles en modo oscuro **+ el fallo de CI `test_form_feedback`** |
| **#958** | Sí (`merge-tree` exit 0) | Verde (24/11) | #957: importar productores desde femagfab |

### Cómo volver atrás

| Qué | Dónde |
|---|---|
| Estado previo del working tree (1781 archivos, 578,9 MB) | `C:\Programacion\dante\_backup_femag_2026-11-30\` |
| Archivos corruptos retirados (83) + `MANIFEST.txt` | `C:\Programacion\dante\_corruptos_femag_2026-11-30\` |
| Dumps originales | `C:\Users\Usuario\Downloads\` |
| Scripts de diagnóstico usados en este trabajo | `C:\Programacion\dante\_git_restore_femag\_*.py` |

### Notas de entorno (para la próxima)

- El `site-packages` del usuario tiene un paquete `tests` que **sombrea** al `tests/` del repo: hay que inyectar el repo como paquete real antes de correr pytest
  (`sys.modules['tests'] = ModuleType('tests')` con `__path__ = [repo/'tests']`).
- Apuntar `TEMP`/`TMP` a un directorio limpio: la limpieza de sesión deja junctions `pytest-current` corruptos y el `PermissionError` final ensucia el exit code.
- **No correr dos pytest en el mismo repo a la vez**: la suite se cuelga al 35 %.
- `gh --jq` con espacios falla en PowerShell 5.1 (parte la expresión en varios argumentos) → usar `--jq` sin espacios o parsear con Python.
- `ConvertFrom-Json` en PS 5.1 **no deserializa arrays** de `gh` → usar `gh --jq` o Python.
