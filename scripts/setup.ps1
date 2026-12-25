<#
.SYNOPSIS
Creates a dedicated Python .venv for the google-drive skill and installs dependencies.
#>
[CmdletBinding()]
param(
    [string]$PythonExe = ""
)

$ErrorActionPreference = "Stop"

$SkillDir = Split-Path -Parent $PSScriptRoot
$VenvDir = Join-Path $SkillDir ".venv"
$ReqFile = Join-Path $SkillDir "requirements.txt"

$PreferredConfigDir = Join-Path $HOME ".config\gdrive-cli"
$LegacyConfigDir = Join-Path $HOME ".config\antigravity-gdrive"
if ($env:GDRIVE_CONFIG_DIR) {
    $ConfigDir = $env:GDRIVE_CONFIG_DIR
} elseif (Test-Path -LiteralPath $PreferredConfigDir) {
    $ConfigDir = $PreferredConfigDir
} elseif (Test-Path -LiteralPath $LegacyConfigDir) {
    $ConfigDir = $LegacyConfigDir
} else {
    $ConfigDir = $PreferredConfigDir
}

function Resolve-Python {
    param([string]$Requested)
    if ($Requested -and (Test-Path $Requested)) {
        return $Requested
    }

    $candidates = @()
    # Prefer real Python installs over Microsoft Store WindowsApps aliases
    $localPythons = Get-ChildItem -Path "$env:LOCALAPPDATA\Programs\Python\Python*\python.exe" -ErrorAction SilentlyContinue |
        Sort-Object FullName -Descending
    foreach ($p in $localPythons) { $candidates += $p.FullName }

    $sysPythons = Get-ChildItem -Path "C:\Python*\python.exe" -ErrorAction SilentlyContinue |
        Sort-Object FullName -Descending
    foreach ($p in $sysPythons) { $candidates += $p.FullName }

    foreach ($cmd in @("py", "python3", "python")) {
        $found = Get-Command $cmd -ErrorAction SilentlyContinue
        if ($found -and $found.Source -notlike "*\Microsoft\WindowsApps\*") {
            $candidates += $found.Source
        }
    }

    foreach ($cand in $candidates) {
        try {
            $ver = & $cand --version 2>&1
            if ($LASTEXITCODE -eq 0 -and $ver -match "Python 3\.") {
                return $cand
            }
        } catch {
            continue
        }
    }
    throw "No working Python 3 interpreter found. Install Python 3.10+ or pass -PythonExe <path>."
}

$Python = Resolve-Python -Requested $PythonExe
Write-Host "Using Python: $Python"

if (-not (Test-Path $VenvDir)) {
    Write-Host "Creating virtual environment at $VenvDir ..."
    & $Python -m venv $VenvDir
    if ($LASTEXITCODE -ne 0) { throw "Failed to create venv." }
}

$VenvPython = Join-Path $VenvDir "Scripts\python.exe"
if (-not (Test-Path $VenvPython)) {
    throw "Expected venv Python not found at $VenvPython"
}

Write-Host "Installing dependencies from $ReqFile ..."
& $VenvPython -m pip install --upgrade pip
if ($LASTEXITCODE -ne 0) { throw "Failed to upgrade pip." }

& $VenvPython -m pip install -r $ReqFile
if ($LASTEXITCODE -ne 0) { throw "Failed to install requirements." }

if (-not (Test-Path $ConfigDir)) {
    New-Item -ItemType Directory -Path $ConfigDir -Force | Out-Null
    Write-Host "Created config directory: $ConfigDir"
}

Write-Host ""
Write-Host "Setup complete!"
Write-Host "Venv Python: $VenvPython"
Write-Host "CLI Wrapper: $(Join-Path $PSScriptRoot 'gdrive.ps1')"
Write-Host "Config Dir : $ConfigDir"
Write-Host "Next step  : Place OAuth Desktop credentials at $ConfigDir\credentials.json and set GDRIVE_ROOT_FOLDER_ID."
