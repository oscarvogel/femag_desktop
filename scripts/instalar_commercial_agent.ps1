# Instala el agente comercial de FEMAG (#1125) como tarea programada.
#
# Toma los datos de MySQL del webapp.env que ya usa el servidor de la webapp y
# los combina con la configuracion del agente (commercial_agent.env), que el
# responsable prepara con las claves del gateway, la IA y la allowlist.
# No necesita Python en la maquina: el agente es un EXE congelado.
#
# El instalador no ejecuta ningun ciclo ni envio: registra la tarea programada
# y (salvo -SkipSchemaInit) crea las tablas propias del agente.

[CmdletBinding()]
param(
    [string]$InstallRoot = "C:\FEMAG\commercial",
    [string]$ConfigPath = "C:\ProgramData\FEMAG\commercial_agent.env",
    [string]$WebappEnvPath = "C:\ProgramData\FEMAG\webapp.env",
    [string]$AgentEnvSource = "",
    [string]$ParamsFile = "",
    [string]$TaskName = "FEMAG Commercial Agent",
    [int]$IntervalMinutes = 5,
    [switch]$SkipTask,
    [switch]$SkipSchemaInit,
    [switch]$RunNow
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

function Assert-Administrator {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($identity)
    if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw "Ejecute PowerShell como administrador."
    }
}

function Read-EnvFile {
    param([string]$Path)
    $values = [ordered]@{}
    if (-not (Test-Path -LiteralPath $Path)) {
        return $values
    }
    foreach ($line in Get-Content -LiteralPath $Path -Encoding UTF8) {
        $trimmed = $line.Trim()
        if (-not $trimmed -or $trimmed.StartsWith("#")) { continue }
        $index = $trimmed.IndexOf("=")
        if ($index -lt 1) { continue }
        $key = $trimmed.Substring(0, $index).Trim()
        $value = $trimmed.Substring($index + 1).Trim()
        if ($value.Length -ge 2 -and $value.StartsWith('"') -and $value.EndsWith('"')) {
            $value = $value.Substring(1, $value.Length - 2)
        }
        $values[$key] = $value
    }
    return $values
}

function Write-EnvFile {
    param([string]$Path, $Values)
    $parent = Split-Path -Parent $Path
    if (-not (Test-Path -LiteralPath $parent)) {
        New-Item -ItemType Directory -Force -Path $parent | Out-Null
    }
    $lines = @($Values.Keys | ForEach-Object { "$_=$($Values[$_])" })
    [System.IO.File]::WriteAllLines(
        $Path,
        $lines,
        (New-Object System.Text.UTF8Encoding($false))
    )
}

function Protect-ConfigFile {
    param([string]$Path)
    & icacls $Path /inheritance:r /grant:r "*S-1-5-18:(R)" "*S-1-5-32-544:(F)" | Out-Null
    if ($LASTEXITCODE -ne 0) {
        throw "No se pudieron proteger los permisos de $Path."
    }
}

if (-not $SkipTask) {
    Assert-Administrator
}

$exe = Join-Path $InstallRoot "FEMAG Commercial Agent.exe"
if (-not (Test-Path -LiteralPath $exe)) {
    throw "No se encontro el agente en $exe."
}
if (-not (Test-Path -LiteralPath $WebappEnvPath)) {
    throw "No se encontro $WebappEnvPath. El agente necesita la configuracion MySQL del servidor webapp."
}

$webapp = Read-EnvFile -Path $WebappEnvPath
foreach ($required in @("DB_HOST", "DB_PORT", "DB_NAME", "DB_USER", "DB_PASSWORD")) {
    if (-not $webapp.Contains($required) -or [string]::IsNullOrWhiteSpace($webapp[$required])) {
        throw "Falta $required en $WebappEnvPath."
    }
}

$installParams = @{}
if (-not [string]::IsNullOrWhiteSpace($ParamsFile)) {
    $installParams = Read-EnvFile -Path $ParamsFile
}
$initDbUser = $installParams["InitDbUser"]
$initDbPassword = $installParams["InitDbPassword"]

$sourcePath = $AgentEnvSource
if ([string]::IsNullOrWhiteSpace($sourcePath) -and (Test-Path -LiteralPath $ConfigPath)) {
    $sourcePath = $ConfigPath
}
$agentValues = [ordered]@{}
if (-not [string]::IsNullOrWhiteSpace($sourcePath)) {
    if (-not (Test-Path -LiteralPath $sourcePath)) {
        throw "No existe el archivo de configuracion del agente: $sourcePath."
    }
    $agentValues = Read-EnvFile -Path $sourcePath
}

$pilotSource = "env"
if ($agentValues.Contains("FEMAG_COMMERCIAL_AGENT_PILOT_SOURCE") -and -not [string]::IsNullOrWhiteSpace($agentValues["FEMAG_COMMERCIAL_AGENT_PILOT_SOURCE"])) {
    $pilotSource = $agentValues["FEMAG_COMMERCIAL_AGENT_PILOT_SOURCE"].Trim().ToLowerInvariant()
}
if (@("env", "db") -notcontains $pilotSource) {
    throw "FEMAG_COMMERCIAL_AGENT_PILOT_SOURCE invalido: '$pilotSource'. Use env o db."
}

$approvalRequired = "true"
if ($agentValues.Contains("FEMAG_COMMERCIAL_AGENT_APPROVAL_REQUIRED") -and -not [string]::IsNullOrWhiteSpace($agentValues["FEMAG_COMMERCIAL_AGENT_APPROVAL_REQUIRED"])) {
    $approvalRequired = $agentValues["FEMAG_COMMERCIAL_AGENT_APPROVAL_REQUIRED"].Trim().ToLowerInvariant()
}
if (@("true", "false") -notcontains $approvalRequired) {
    throw "FEMAG_COMMERCIAL_AGENT_APPROVAL_REQUIRED invalido: '$approvalRequired'. Use true o false."
}

$requiredKeys = @(
    "FEMAG_COMMERCIAL_AGENT_INSTANCE_ID",
    "FEMAG_COMMERCIAL_AGENT_GATEWAY_BASE_URL",
    "FEMAG_COMMERCIAL_AGENT_GATEWAY_API_KEY",
    "FEMAG_COMMERCIAL_AGENT_AI_API_KEY"
)
if ($pilotSource -eq "env") {
    $requiredKeys += "FEMAG_COMMERCIAL_AGENT_ALLOWLIST"
}
foreach ($required in $requiredKeys) {
    if (-not $agentValues.Contains($required) -or [string]::IsNullOrWhiteSpace($agentValues[$required])) {
        throw "Falta $required en la configuracion del agente ($sourcePath)."
    }
}

$gatewayUrl = $agentValues["FEMAG_COMMERCIAL_AGENT_GATEWAY_BASE_URL"]
if ($gatewayUrl -notmatch "^https://") {
    throw "FEMAG_COMMERCIAL_AGENT_GATEWAY_BASE_URL debe usar HTTPS."
}

$sendMode = "off"
if ($agentValues.Contains("FEMAG_COMMERCIAL_AGENT_SEND_MODE") -and -not [string]::IsNullOrWhiteSpace($agentValues["FEMAG_COMMERCIAL_AGENT_SEND_MODE"])) {
    $sendMode = $agentValues["FEMAG_COMMERCIAL_AGENT_SEND_MODE"].Trim().ToLowerInvariant()
}
if (@("off", "dry_run", "pilot") -notcontains $sendMode) {
    throw "FEMAG_COMMERCIAL_AGENT_SEND_MODE invalido: '$sendMode'. Use off, dry_run o pilot."
}

$values = [ordered]@{}
foreach ($key in $agentValues.Keys) {
    $values[$key] = $agentValues[$key]
}
$values["FEMAG_COMMERCIAL_AGENT_GATEWAY_BASE_URL"] = $gatewayUrl.TrimEnd("/")
$values["FEMAG_COMMERCIAL_AGENT_SEND_MODE"] = $sendMode
$values["FEMAG_COMMERCIAL_AGENT_PILOT_SOURCE"] = $pilotSource
$values["FEMAG_COMMERCIAL_AGENT_APPROVAL_REQUIRED"] = $approvalRequired
if (-not $values.Contains("FEMAG_COMMERCIAL_AGENT_LOG_FILE") -or [string]::IsNullOrWhiteSpace($values["FEMAG_COMMERCIAL_AGENT_LOG_FILE"])) {
    $values["FEMAG_COMMERCIAL_AGENT_LOG_FILE"] = "C:\ProgramData\FEMAG\logs\commercial_agent.log"
}
$values["FEMAG_DB_ENGINE"] = "mysql"
$values["FEMAG_SECURE_CONFIG"] = "0"
$values["FEMAG_DEMO"] = "0"
$values["APP_ENV"] = "production"
$values["FEMAG_ENV_FILE"] = $ConfigPath
$values["FEMAG_COMMERCIAL_AGENT_ENV_FILE"] = $ConfigPath
$values["DB_HOST"] = $webapp["DB_HOST"]
$values["DB_PORT"] = $webapp["DB_PORT"]
$values["DB_NAME"] = $webapp["DB_NAME"]
$values["DB_USER"] = $webapp["DB_USER"]
$values["DB_PASSWORD"] = $webapp["DB_PASSWORD"]

Write-EnvFile -Path $ConfigPath -Values $values
if ($SkipTask) {
    # Sin la tarea no hay una cuenta de servicio que lea el archivo: queda
    # legible para quien lo escribe (mismo criterio que el instalador webapp).
    Write-Host "Modo sin tarea: configuracion escrita sin proteger: $ConfigPath" -ForegroundColor Yellow
} else {
    Protect-ConfigFile -Path $ConfigPath
}

$logDir = Split-Path -Parent $values["FEMAG_COMMERCIAL_AGENT_LOG_FILE"]
if (-not (Test-Path -LiteralPath $logDir)) {
    New-Item -ItemType Directory -Force -Path $logDir | Out-Null
}

if (-not $SkipSchemaInit) {
    Write-Host "Preparando esquema del agente comercial..." -ForegroundColor Cyan
    $initEnvPath = ""
    $previousAgentEnvFile = $env:FEMAG_COMMERCIAL_AGENT_ENV_FILE
    $previousEnvFile = $env:FEMAG_ENV_FILE
    try {
        $env:FEMAG_COMMERCIAL_AGENT_ENV_FILE = $ConfigPath
        $env:FEMAG_ENV_FILE = $ConfigPath
        if (-not [string]::IsNullOrWhiteSpace($initDbUser)) {
            $initValues = [ordered]@{}
            foreach ($key in $values.Keys) {
                $initValues[$key] = $values[$key]
            }
            $initValues["DB_USER"] = $initDbUser
            $initValues["DB_PASSWORD"] = $initDbPassword
            $initEnvPath = Join-Path $env:TEMP ("femag-commercial-init-" + [guid]::NewGuid().ToString("N") + ".env")
            $initValues["FEMAG_ENV_FILE"] = $initEnvPath
            $initValues["FEMAG_COMMERCIAL_AGENT_ENV_FILE"] = $initEnvPath
            Write-EnvFile -Path $initEnvPath -Values $initValues
            if (-not $SkipTask) {
                Protect-ConfigFile -Path $initEnvPath
            }
            $env:FEMAG_COMMERCIAL_AGENT_ENV_FILE = $initEnvPath
            $env:FEMAG_ENV_FILE = $initEnvPath
        }
        $initOutput = & $exe init-schema 2>&1
        if ($LASTEXITCODE -ne 0) {
            throw "No se pudo preparar el esquema del agente comercial. Detalle: $initOutput"
        }
    } finally {
        $env:FEMAG_COMMERCIAL_AGENT_ENV_FILE = $previousAgentEnvFile
        $env:FEMAG_ENV_FILE = $previousEnvFile
        if ($initEnvPath -and (Test-Path -LiteralPath $initEnvPath)) {
            Remove-Item -LiteralPath $initEnvPath -Force
        }
    }
}

if (-not $SkipTask) {
    $action = New-ScheduledTaskAction `
        -Execute $exe `
        -Argument "run" `
        -WorkingDirectory $InstallRoot
    $trigger = New-ScheduledTaskTrigger `
        -Once `
        -At (Get-Date).AddMinutes(1) `
        -RepetitionInterval (New-TimeSpan -Minutes $IntervalMinutes) `
        -RepetitionDuration (New-TimeSpan -Days 3650)
    $principal = New-ScheduledTaskPrincipal `
        -UserId "SYSTEM" `
        -LogonType ServiceAccount `
        -RunLevel Highest
    $settings = New-ScheduledTaskSettingsSet `
        -StartWhenAvailable `
        -MultipleInstances IgnoreNew `
        -ExecutionTimeLimit (New-TimeSpan -Hours 1)
    Register-ScheduledTask `
        -TaskName $TaskName `
        -Action $action `
        -Trigger $trigger `
        -Principal $principal `
        -Settings $settings `
        -Force | Out-Null
    Write-Host "Tarea programada '$TaskName' registrada cada $IntervalMinutes minutos." -ForegroundColor Green
}

if ($RunNow) {
    Start-ScheduledTask -TaskName $TaskName
    Write-Host "Tarea iniciada. Revise $($values['FEMAG_COMMERCIAL_AGENT_LOG_FILE'])." -ForegroundColor Yellow
}

Write-Host "Agente comercial instalado. Configuracion: $ConfigPath" -ForegroundColor Green
