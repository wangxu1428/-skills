param(
    [ValidateSet("antigravity", "claude", "codex", "cursor", "project")]
    [string]$Target = "project",
    [string]$Destination = "",
    [switch]$BuildGraph
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path

function Copy-Tree($Src, $Dst) {
    if (-not (Test-Path $Dst)) { New-Item -ItemType Directory -Path $Dst -Force | Out-Null }
    Copy-Item -Path (Join-Path $Src "*") -Destination $Dst -Recurse -Force
}

switch ($Target) {
    "antigravity" {
        if (-not $Destination) { $Destination = Join-Path $HOME ".gemini\config\plugins\dst-mod-studio" }
        Copy-Tree $RepoRoot $Destination
        Write-Host "[OK] Installed Antigravity plugin to $Destination"
    }
    "claude" {
        if (-not $Destination) { $Destination = Join-Path $HOME ".claude\skills\dst-mod-studio" }
        Copy-Tree $RepoRoot $Destination
        Write-Host "[OK] Installed Claude Code skills bundle to $Destination"
    }
    "codex" {
        if (-not $Destination) { $Destination = Join-Path $HOME ".codex\skills\dst-mod-studio" }
        Copy-Tree $RepoRoot $Destination
        Write-Host "[OK] Installed Codex skills bundle to $Destination"
    }
    "cursor" {
        if (-not $Destination) { $Destination = (Get-Location).Path }
        $RuleDst = Join-Path $Destination ".cursor\rules"
        if (-not (Test-Path $RuleDst)) { New-Item -ItemType Directory -Path $RuleDst -Force | Out-Null }
        Copy-Item -Path (Join-Path $RepoRoot ".cursor\rules\dst-mod-studio.mdc") -Destination $RuleDst -Force
        Write-Host "[OK] Installed Cursor rule to $RuleDst"
    }
    "project" {
        if (-not $Destination) { $Destination = Join-Path (Get-Location).Path ".dst-mod-studio" }
        Copy-Tree $RepoRoot $Destination
        Write-Host "[OK] Installed project-local bundle to $Destination"
    }
}

if ($BuildGraph) {
    Write-Host "[INFO] Detecting local DST installation and building SQLite+FTS5 source graph..."
    python (Join-Path $RepoRoot "scripts\dst_graph.py") build --json
}
