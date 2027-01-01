# #1125 — Etapa 3: agente comercial en Windows (EXE de consola + tarea programada)

Tercera etapa del agente comercial proactivo (#1125, tramo **C**). El agente
deja de depender de Python en la máquina de la fábrica: se empaqueta como un
**EXE de consola** propio (`FEMAG Commercial Agent.exe`), se instala con un
**instalador Inno Setup** (`FEMAG_Commercial_Agent_Setup.exe`) y queda
ejecutándose como **tarea programada de Windows** cada 5 minutos (configurable).

Esta etapa **no autoriza envíos ni contacta clientes**: el instalador no corre
ningún ciclo, la tarea ejecuta `run` y el envío queda en `off` por defecto
(salvo que el archivo de configuración diga `dry_run` o `pilot`). El piloto
real con Dante sigue requiriendo credenciales del gateway, número autorizado y
autorización explícita.

## Artefactos

| Archivo | Qué hace |
| --- | --- |
| `app/jobs/commercial_agent.py` | Carga el env de producción, escribe log a archivo, agrega `init-schema` y reporta errores con exit code 1. |
| `installer/FEMAG_Commercial_Agent.spec` | PyInstaller, `console=True`, sin PyQt, salida `dist\FEMAG Commercial Agent\FEMAG Commercial Agent.exe`. |
| `scripts/build_commercial_agent_installer.ps1` | Compila el EXE congelado y el instalador Inno Setup. |
| `installer/FEMAG_Commercial_Agent.iss` | Instalador Windows: AppId propio, requiere administrador, wizard de MySQL admin, paso `[Run]` al script de instalación. |
| `scripts/instalar_commercial_agent.ps1` | Combina `webapp.env` + env del agente, escribe `commercial_agent.env` protegido, crea tablas y registra la tarea programada. |
| `installer/commercial_agent.env.example` | Plantilla del env del agente, sin secretos y con `SEND_MODE=off`. |
| `tests/test_issue_1125_etapa3_agente_windows.py` | 23 pruebas de carga de config, log, `init-schema`, contrato del instalador e instalación real en Windows. |

## Comportamiento del ejecutable

El job ahora:

- Carga `C:\ProgramData\FEMAG\commercial_agent.env` (o el archivo indicado en
  `FEMAG_COMMERCIAL_AGENT_ENV_FILE`) antes de leer la base y las variables del
  agente. Si el archivo se indicó explícitamente y no existe, corta con
  `SystemExit`; si es la ruta por defecto y no existe, sigue con el entorno
  actual (permite desarrollo y pruebas).
- Define `FEMAG_ENV_FILE` y `FEMAG_COMMERCIAL_AGENT_ENV_FILE` con `setdefault`
  para que la base use el mismo archivo.
- Escribe log a archivo si `FEMAG_COMMERCIAL_AGENT_LOG_FILE` está definido
  (formato `fecha nivel logger mensaje`, UTF-8), creando el directorio si falta.
- Agrega el subcomando `init-schema`: abre conexión de escritura y crea las
  tablas propias del agente (`AGENT_MODELS`). No toca tablas comerciales ni
  ejecuta migraciones generales.
- Envuelve el despacho de comandos en `try/except`: un error queda en el log y
  como `ERROR: <detalle>` en stderr con exit code 1 (sin traceback a stdout),
  para que el administrador mire el log de la tarea programada.

## Instalación en la fábrica

1. Copiar `FEMAG_Commercial_Agent_Setup.exe` y un `commercial_agent.env`
   (preparado desde `installer/commercial_agent.env.example`, con las claves
   reales del gateway, la IA y la allowlist) a la misma carpeta. También se
   puede pasar con `/AGENTENV=C:\ruta\commercial_agent.env`.
2. Ejecutar el instalador como administrador. Pide una vez el usuario MySQL
   administrador (para crear las tablas si el usuario de la webapp no tiene
   permiso DDL).
3. El instalador:
   - verifica que exista `C:\ProgramData\FEMAG\webapp.env` y toma de ahí
     `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`;
   - valida la configuración del agente: `INSTANCE_ID`, gateway HTTPS + clave,
     clave de IA, `PILOT_SOURCE` (`env` o `db`) y `APPROVAL_REQUIRED` (`true` o
     `false`); la allowlist es obligatoria y no vacía salvo con
     `PILOT_SOURCE=db`, donde puede quedar vacía porque sale de los clientes
     seleccionados en la pantalla; `SEND_MODE` solo `off`, `dry_run` o `pilot`
     (si falta, queda `off`);
   - escribe `C:\ProgramData\FEMAG\commercial_agent.env` (UTF-8 sin BOM) y lo
     protege con `icacls` (solo SYSTEM lectura, Administradores control total);
   - ejecuta `FEMAG Commercial Agent.exe init-schema` con el usuario MySQL
     administrador en un env temporal que se borra al terminar (restaura la
     config definitiva con el usuario de la webapp);
   - registra la tarea programada `FEMAG Commercial Agent`: ejecuta
     `FEMAG Commercial Agent.exe run` en `C:\FEMAG\commercial`, como SYSTEM con
     nivel más alto, repitiendo cada 5 minutos (`-IntervalMinutes`), inicio al
     estar disponible, instancias en paralelo ignoradas y límite de 1 hora.
4. La tarea no se inicia durante la instalación. Para probar a mano:
   `FEMAG Commercial Agent.exe agenda --days 7` con
   `FEMAG_COMMERCIAL_AGENT_ENV_FILE` apuntando al env instalado.

Desinstalar quita la tarea programada (`Unregister-ScheduledTask`) y los
archivos de `C:\FEMAG\commercial`; **no** borra `commercial_agent.env` para no
perder las claves cargadas.

## Configuración del agente

Claves usadas por `CommercialAgentSettings.from_env()` y fijadas por el
instalador:

| Variable | Valor |
| --- | --- |
| `FEMAG_COMMERCIAL_AGENT_INSTANCE_ID` | Instancia del gateway (obligatoria). |
| `FEMAG_COMMERCIAL_AGENT_GATEWAY_BASE_URL` | URL HTTPS del gateway. |
| `FEMAG_COMMERCIAL_AGENT_GATEWAY_API_KEY` | Clave del gateway. |
| `FEMAG_COMMERCIAL_AGENT_AI_PROVIDER` / `_AI_API_KEY` / `_AI_MODEL` | Proveedor de IA (`minimax` por defecto) y clave obligatoria. |
| `FEMAG_COMMERCIAL_AGENT_TRANSCRIBE_*` | Opcionales para transcribir notas de voz (`disabled` por defecto; `openai_compatible` o `minimax`; ver etapa 2, #1145/#1147). |
| `FEMAG_COMMERCIAL_AGENT_SEND_MODE` | `off` por defecto; `dry_run` o `pilot` solo si se pide. |
| `FEMAG_COMMERCIAL_AGENT_ALLOWLIST` | Números autorizados; obligatoria y no vacía con `PILOT_SOURCE=env`; con `db` puede quedar vacía (la allowlist sale de la selección de pilotos). |
| `FEMAG_COMMERCIAL_AGENT_PILOT_SOURCE` | `env` por defecto (usa la allowlist del env); `db` usa los clientes seleccionados en la pantalla "Agente comercial" de FEMAG (#1149). |
| `FEMAG_COMMERCIAL_AGENT_APPROVAL_REQUIRED` | `true` por defecto: los borradores no se envían hasta que un humano los apruebe; `false` = envío automático (#1149). |
| `FEMAG_COMMERCIAL_AGENT_LOG_FILE` | `C:\ProgramData\FEMAG\logs\commercial_agent.log` por defecto. |
| `FEMAG_ENV_FILE`, `FEMAG_COMMERCIAL_AGENT_ENV_FILE` | Apuntan al env instalado. |
| `FEMAG_DB_ENGINE`, `FEMAG_SECURE_CONFIG`, `FEMAG_DEMO`, `APP_ENV` | Forzados a `mysql`, `0`, `0`, `production`. |
| `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASSWORD` | Copiados de `webapp.env`. |

## Seguridad

- La clave de MySQL administrador nunca viaja por la línea de comandos: el
  instalador la escribe en `{tmp}\femag-commercial-params.txt` en
  `PrepareToInstall`, el script lo lee y el instalador lo borra en `ssDone`.
- El env instalado se protege con `icacls` cuando se registra la tarea
  (SYSTEM lectura, Administradores control total). Con `-SkipTask` (modo de
  prueba/preparación sin tarea) se escribe sin proteger, igual que el
  instalador de la webapp con `-SkipServiceSetup`.
- El instalador no ejecuta `run` ni `send` ni `init-schema` sobre tablas
  comerciales: solo `init-schema`, que llama a `ensure_agent_schema` sobre las
  tablas propias del agente.
- El envío sigue apagado por defecto y la allowlist sigue siendo obligatoria
  en el runtime; la tarea no envía nada fuera de `pilot`.

## Build y smoke local

```powershell
.\.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean installer\FEMAG_Commercial_Agent.spec
.\dist\FEMAG Commercial Agent\FEMAG Commercial Agent.exe init-schema
.\dist\FEMAG Commercial Agent\FEMAG Commercial Agent.exe agenda --days 1
.\scripts\build_commercial_agent_installer.ps1 -IsccPath C:\InnoSetup6\ISCC.exe
```

El smoke congelado usa un `commercial_agent.env` temporal con
`FEMAG_DB_ENGINE=sqlite`, `FEMAG_SQLITE_PATH`, `FEMAG_DEMO=1`,
`FEMAG_SECURE_CONFIG=0` y `FEMAG_COMMERCIAL_AGENT_SEND_MODE=off`, y verifica
que en `dist\FEMAG Commercial Agent` no haya archivos de PyQt. La CI
(`.github/workflows/ci.yml`, job `frozen-windows`) repite estos pasos y además
compila el instalador con Inno Setup.

## Pruebas

`tests/test_issue_1125_etapa3_agente_windows.py` (23 tests):

- **Config/log/CLI**: carga del env configurado y falla si falta el archivo
  indicado; log a archivo con directorio inexistente; ruteo de `init-schema`;
  `run_init_schema` abre conexión de escritura y la cierra; error de comando
  reportado por stderr con exit code 1 y stdout vacío.
- **Contrato de artefactos**: spec de consola sin PyQt; instalador con AppId
  propio (distinto de sync y webapp), administrador y ruta de instalación;
  params fuera de la línea de comandos, `PrepareToInstall` con
  `SaveStringsToUTF8File` y borrado posterior; desinstalación con
  `Unregister-ScheduledTask` y `RunOnceId`; BOM UTF-8 y parseo en PowerShell
  5.1; build script apunta al spec/.iss/setup; env example seguro por defecto
  (`SEND_MODE=off`, listas vacías); CI compila, hace smoke y empaqueta.
- **Instalación real en Windows** (ejecutando el script): escribe la config que
  lee el agente (`_load_config` + `CommercialAgentSettings.from_env`, con
  allowlist y `send_mode=off`); rechaza clave de IA faltante, `SEND_MODE`
  inválido y gateway sin HTTPS; exige `webapp.env`; `init-schema` usa el
  usuario administrador solo en un env temporal que se borra y la config final
  conserva el usuario de la webapp.

## Fuera de alcance de la etapa 3

- Habilitar el envío real: requiere autorización explícita y se hace editando
  `FEMAG_COMMERCIAL_AGENT_SEND_MODE=pilot` y la allowlist en el env instalado.
- Servicio Windows nativo, rotación de logs y panel de monitoreo del agente.
- Programar tareas de mantenimiento de la base (limpieza de checkpoints,
  retención de mensajes) o migrar el instalador a MSI.
- Prueba completa del `.exe` instalador Inno Setup en la máquina de la fábrica
  (en esta etapa se valida la compilación del `.iss`, el smoke del EXE
  congelado y la ejecución del script de instalación con `-SkipTask`).
