# Instala el agente comercial de FEMAG (#1125) como tarea programada.
#
# Usa la conexion existente de la webapp. El agente se configura desde FEMAG.
# No necesita Python en la maquina: el agente es un EXE congelado.
#
# El instalador no ejecuta ningun ciclo ni envio: registra la tarea programada
# y (salvo -SkipSchemaInit) crea las tablas propias del agente.

[CmdletBinding()]
param(
    [string]$InstallRoot = "C:\FEMAG\commercial",
    [string]$WebappEnvPath = "C:\ProgramData\FEMAG\webapp.env",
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

$values = [ordered]@{}
$values["FEMAG_DB_ENGINE"] = "mysql"
$values["FEMAG_SECURE_CONFIG"] = "0"
$values["FEMAG_DEMO"] = "0"
$values["APP_ENV"] = "production"
$values["DB_HOST"] = $webapp["DB_HOST"]
$values["DB_PORT"] = $webapp["DB_PORT"]
$values["DB_NAME"] = $webapp["DB_NAME"]
$values["DB_USER"] = $webapp["DB_USER"]
$values["DB_PASSWORD"] = $webapp["DB_PASSWORD"]

if (-not $SkipSchemaInit) {
    Write-Host "Preparando esquema del agente comercial..." -ForegroundColor Cyan
    $initEnvPath = ""
    $previousEnvFile = $env:FEMAG_ENV_FILE
    try {
        $env:FEMAG_ENV_FILE = $WebappEnvPath
        if (-not [string]::IsNullOrWhiteSpace($initDbUser)) {
            $initValues = [ordered]@{}
            foreach ($key in $values.Keys) {
                $initValues[$key] = $values[$key]
            }
            $initValues["DB_USER"] = $initDbUser
            $initValues["DB_PASSWORD"] = $initDbPassword
            $initEnvPath = Join-Path $env:TEMP ("femag-commercial-init-" + [guid]::NewGuid().ToString("N") + ".env")
            $initValues["FEMAG_ENV_FILE"] = $initEnvPath
            Write-EnvFile -Path $initEnvPath -Values $initValues
            if (-not $SkipTask) {
                Protect-ConfigFile -Path $initEnvPath
            }
            $env:FEMAG_ENV_FILE = $initEnvPath
        }
        $initOutput = & $exe init-schema 2>&1
        if ($LASTEXITCODE -ne 0) {
            throw "No se pudo preparar el esquema del agente comercial. Detalle: $initOutput"
        }
    } finally {
        $env:FEMAG_ENV_FILE = $previousEnvFile
        if ($initEnvPath -and (Test-Path -LiteralPath $initEnvPath)) {
            Remove-Item -LiteralPath $initEnvPath -Force
        }
    }
}

if (-not $SkipTask) {
    if ($WebappEnvPath -ne "C:\ProgramData\FEMAG\webapp.env") {
        throw "La tarea requiere la conexion estandar de la webapp."
    }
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
    Write-Host "Tarea iniciada. Revise C:\ProgramData\FEMAG\logs\commercial_agent.log." -ForegroundColor Yellow
}

Write-Host "Agente comercial instalado. Configure el agente en FEMAG." -ForegroundColor Green
