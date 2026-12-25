<#
.SYNOPSIS
Installs or links the google-drive skill into one or more AI CLI tools on Windows.

.EXAMPLE
# Auto-detect installed AI CLIs and link the skill (uses NTFS junctions, no admin needed)
.\scripts\install.ps1

.EXAMPLE
# Install for specific AI CLIs
.\scripts\install.ps1 -Targets antigravity,claude,codex,gemini,copilot,agents

.EXAMPLE
# Copy instead of linking
.\scripts\install.ps1 -Targets claude,codex -Mode copy
#>
[CmdletBinding()]
param(
    [string[]]$Targets = @("auto"),
    [ValidateSet("link", "copy")]
    [string]$Mode = "link",
    [string]$SourceDir = "",
    [switch]$SkipSetup,
    [switch]$Force
)

$ErrorActionPreference = "Stop"

$SkillName = "google-drive"
$CanonicalSource = if ($SourceDir) {
    (Resolve-Path -LiteralPath $SourceDir).Path
} else {
    (Split-Path -Parent $PSScriptRoot)
}

$ToolMap = [ordered]@{
    agents      = @{ Base = Join-Path $HOME ".agents";               Skills = Join-Path $HOME ".agents\skills" }
    antigravity = @{ Base = Join-Path $HOME ".gemini\config";        Skills = Join-Path $HOME ".gemini\config\skills" }
    gemini      = @{ Base = Join-Path $HOME ".gemini";               Skills = Join-Path $HOME ".gemini\skills" }
    claude      = @{ Base = Join-Path $HOME ".claude";               Skills = Join-Path $HOME ".claude\skills" }
    codex       = @{ Base = Join-Path $HOME ".codex";                Skills = Join-Path $HOME ".codex\skills" }
    copilot     = @{ Base = Join-Path $HOME ".copilot";              Skills = Join-Path $HOME ".copilot\skills" }
    cursor      = @{ Base = Join-Path $HOME ".cursor";               Skills = Join-Path $HOME ".cursor\skills" }
    windsurf    = @{ Base = Join-Path $HOME ".codeium\windsurf";     Skills = Join-Path $HOME ".codeium\windsurf\skills" }
    opencode    = @{ Base = Join-Path $HOME ".config\opencode";      Skills = Join-Path $HOME ".config\opencode\skills" }
}

# Support comma-separated strings like "claude,codex"
$ExpandedTargets = @()
foreach ($t in $Targets) {
    foreach ($part in ($t -split ",")) {
        $clean = $part.Trim().ToLowerInvariant()
        if ($clean) { $ExpandedTargets += $clean }
    }
}

$Selected = @()
if ($ExpandedTargets -contains "all") {
    $Selected = @($ToolMap.Keys)
} elseif ($ExpandedTargets -contains "auto") {
    $Selected += "agents"
    foreach ($k in $ToolMap.Keys) {
        if ($k -eq "agents") { continue }
        if (Test-Path -LiteralPath $ToolMap[$k].Base) {
            $Selected += $k
        }
    }
} else {
    foreach ($k in $ExpandedTargets) {
        if (-not $ToolMap.Contains($k)) {
            throw "Unknown target '$k'. Valid targets: auto, all, $($ToolMap.Keys -join ', ')"
        }
        if ($Selected -notcontains $k) { $Selected += $k }
    }
}

if (-not $SkipSetup -and $Mode -eq "link") {
    $VenvPy = Join-Path $CanonicalSource ".venv\Scripts\python.exe"
    if (-not (Test-Path -LiteralPath $VenvPy)) {
        Write-Host "Bootstrapping .venv in $CanonicalSource ..."
        & (Join-Path $CanonicalSource "scripts\setup.ps1")
    }
}

foreach ($tool in $Selected) {
    $SkillsRoot = $ToolMap[$tool].Skills
    $Dest = Join-Path $SkillsRoot $SkillName

    if ((Test-Path -LiteralPath $Dest) -and ((Resolve-Path -LiteralPath $Dest).Path -ieq $CanonicalSource)) {
        Write-Host "[OK]   $tool -> $Dest (already canonical source)"
        continue
    }

    if (-not (Test-Path -LiteralPath $SkillsRoot)) {
        New-Item -ItemType Directory -Path $SkillsRoot -Force | Out-Null
    }

    if (Test-Path -LiteralPath $Dest) {
        $item = Get-Item -LiteralPath $Dest -Force
        $isReparse = [bool]($item.Attributes -band [IO.FileAttributes]::ReparsePoint)
        if ($isReparse) {
            # Remove existing junction/symlink before recreating
            cmd /c rmdir "$Dest" | Out-Null
        } elseif ($Force) {
            Remove-Item -LiteralPath $Dest -Recurse -Force
        } else {
            Write-Host "[SKIP] $tool -> $Dest already exists (re-run with -Force to replace)"
            continue
        }
    }

    if ($Mode -eq "link") {
        # NTFS directory junction works without Administrator privileges on Windows
        $out = cmd /c mklink /J "$Dest" "$CanonicalSource" 2>&1
        if ($LASTEXITCODE -ne 0) {
            throw "Failed to create junction for $tool at $Dest`: $out"
        }
        Write-Host "[LINK] $tool -> $Dest => $CanonicalSource"
    } else {
        New-Item -ItemType Directory -Path $Dest -Force | Out-Null
        Get-ChildItem -LiteralPath $CanonicalSource -Force |
            Where-Object { $_.Name -notin @(".venv", ".git", "__pycache__") } |
            Copy-Item -Destination $Dest -Recurse -Force
        if (-not $SkipSetup) {
            & (Join-Path $Dest "scripts\setup.ps1")
        }
        Write-Host "[COPY] $tool -> $Dest"
    }
}

Write-Host ""
Write-Host "Installed google-drive skill for: $($Selected -join ', ')"
