<#
.SYNOPSIS
Portable PowerShell wrapper for gdrive.py using the skill's own .venv.
Works regardless of which AI CLI skills directory this skill is installed in.
#>
$ErrorActionPreference = "Stop"

$SkillDir = Split-Path -Parent $PSScriptRoot
$VenvPython = Join-Path $SkillDir ".venv\Scripts\python.exe"
$CliScript = Join-Path $PSScriptRoot "gdrive.py"

if (-not (Test-Path -LiteralPath $VenvPython)) {
    Write-Error "Skill virtual environment not found at $VenvPython. Run `"$PSScriptRoot\setup.ps1`" first."
    exit 2
}

& $VenvPython $CliScript @args
exit $LASTEXITCODE
