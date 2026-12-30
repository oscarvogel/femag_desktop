# Compila el agente comercial FEMAG y su instalador.
#
#   .\scripts\build_commercial_agent_installer.ps1
#   .\scripts\build_commercial_agent_installer.ps1 -SkipFrozenBuild
#
# Salida:
#   dist\FEMAG Commercial Agent\FEMAG Commercial Agent.exe
#   installer\output\FEMAG_Commercial_Agent_Setup.exe

[CmdletBinding()]
param(
    [switch]$SkipInstallDependencies,
    [switch]$SkipFrozenBuild,
    [string]$BuildVersion,
    [string]$PythonPath,
    [string]$IsccPath,
    [switch]$NoAutoInstall
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $PSScriptRoot
. (Join-Path $PSScriptRoot "Invoke-Native.ps1")
. (Join-Path $PSScriptRoot "Resolve-InnoSetup.ps1")

$Python = if ($PythonPath) { $PythonPath } else { Join-Path $RepoRoot ".venv\Scripts\python.exe" }
if ((-not (Test-Path -LiteralPath $Python)) -and (Get-Command python -ErrorAction SilentlyContinue)) {
    $Python = (Get-Command python).Source
}
if (-not $BuildVersion) {
    $BuildVersion = (Get-Date).ToUniversalTime().ToString("yyyy.MM.dd.HH.mm.ss")
}
$InstallerOutputDir = Join-Path $RepoRoot "installer\output"
$FrozenDir = Join-Path $RepoRoot "dist\FEMAG Commercial Agent"

if (-not (Test-Path -LiteralPath $Python)) {
    throw "No existe $Python. Cree el entorno de desarrollo o indique -PythonPath."
}

$resolveParams = @{}
if ($IsccPath) { $resolveParams["IsccPath"] = $IsccPath }
if ($NoAutoInstall) { $resolveParams["NoAutoInstall"] = $true }
$Iscc = Resolve-InnoSetup @resolveParams

Push-Location $RepoRoot
try {
    if (-not $SkipInstallDependencies) {
        Invoke-Native -Command $Python `
            -Arguments @("-m", "pip", "install", "--trusted-host", "pypi.org", "--trusted-host", "files.pythonhosted.org", "-r", "requirements-build.txt") `
            -FailureMessage "No se pudieron instalar las dependencias de compilacion."
    }

    if (-not $SkipFrozenBuild) {
        Write-Host "Compilando el agente comercial congelado..." -ForegroundColor Cyan
        Invoke-Native -Command $Python `
            -Arguments @("-m", "PyInstaller", "--noconfirm", "--clean", "installer\FEMAG_Commercial_Agent.spec") `
            -FailureMessage "PyInstaller fallo."
    }

    $agentExe = Join-Path $FrozenDir "FEMAG Commercial Agent.exe"
    if (-not (Test-Path -LiteralPath $agentExe)) {
        throw "No se encuentra el agente en $agentExe. Compilalo primero."
    }

    if (-not (Test-Path -LiteralPath $InstallerOutputDir)) {
        New-Item -ItemType Directory -Force $InstallerOutputDir | Out-Null
    } else {
        Get-ChildItem -LiteralPath $InstallerOutputDir -Filter "FEMAG_Commercial_Agent_Setup*.exe" -File |
            Remove-Item -Force
    }

    Write-Host "Compilando el instalador de Inno Setup..." -ForegroundColor Cyan
    Invoke-Native -Command $Iscc `
        -Arguments @("/DMyAppVersion=$BuildVersion", "installer\FEMAG_Commercial_Agent.iss") `
        -FailureMessage "Inno Setup fallo."

    $setup = Join-Path $InstallerOutputDir "FEMAG_Commercial_Agent_Setup.exe"
    if (-not (Test-Path -LiteralPath $setup)) {
        throw "Inno Setup no genero $setup."
    }

    Write-Host "Instalador generado: $setup" -ForegroundColor Green
} finally {
    Pop-Location
}
