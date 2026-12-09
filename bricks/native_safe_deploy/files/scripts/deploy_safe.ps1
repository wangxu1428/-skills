<#
.SYNOPSIS
    Safe, non-destructive backup/deploy/restore helper for {{mod_id}} native hybrid mod.
.DESCRIPTION
    Never silently overwrites an existing bin64\dinput8.dll. Creates a timestamped backup
    before deploying, copies only clean Lua runtime files into mods\{{mod_id}}, and supports
    -Restore to revert cleanly.
#>
param(
    [Parameter(Mandatory = $true)]
    [string]$GameHome,
    [switch]$Restore,
    [switch]$DryRun
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$ModRoot = Split-Path -Parent $PSScriptRoot
$Bin64 = Join-Path $GameHome "bin64"
$ModsDir = Join-Path $GameHome "mods"
$TargetDll = Join-Path $Bin64 "dinput8.dll"
$TargetCfg = Join-Path $Bin64 "{{mod_id}}.cfg"
$TargetMod = Join-Path $ModsDir "{{mod_id}}"
$SourceDll = Join-Path $ModRoot "dist\dinput8.dll"

if (-not (Test-Path $Bin64)) {
    throw "DST bin64 directory not found: $Bin64"
}

if ($Restore) {
    $backups = Get-ChildItem -Path $Bin64 -Filter "dinput8.dll.bak_*" -ErrorAction SilentlyContinue |
        Sort-Object LastWriteTime -Descending
    if ($backups -and $backups.Count -gt 0) {
        $latest = $backups[0].FullName
        if ($DryRun) {
            Write-Output "[DRY-RUN] Would restore $latest -> $TargetDll"
        } else {
            Copy-Item -Path $latest -Destination $TargetDll -Force
            Write-Output "[OK] Restored backup $latest -> $TargetDll"
        }
    } elseif (Test-Path $TargetDll) {
        if ($DryRun) {
            Write-Output "[DRY-RUN] No backup found; would remove $TargetDll"
        } else {
            Remove-Item -Path $TargetDll -Force
            Write-Output "[OK] Removed $TargetDll (no prior backup present)"
        }
    } else {
        Write-Output "[INFO] Nothing to restore in $Bin64"
    }
    exit 0
}

if (-not (Test-Path $SourceDll)) {
    throw "Built DLL not found at $SourceDll. Run dst.py native build first."
}

$stamp = Get-Date -Format "yyyyMMdd_HHmmss"
if (Test-Path $TargetDll) {
    $backupPath = Join-Path $Bin64 ("dinput8.dll.bak_" + $stamp)
    if ($DryRun) {
        Write-Output "[DRY-RUN] Would back up existing $TargetDll -> $backupPath"
    } else {
        Copy-Item -Path $TargetDll -Destination $backupPath -Force
        Write-Output "[BACKUP] Saved existing DLL to $backupPath"
    }
}

if ($DryRun) {
    Write-Output "[DRY-RUN] Would copy $SourceDll -> $TargetDll"
    Write-Output "[DRY-RUN] Would sync clean Lua runtime files -> $TargetMod"
    exit 0
}

Copy-Item -Path $SourceDll -Destination $TargetDll -Force
Write-Output "[OK] Deployed DLL -> $TargetDll"

if (-not (Test-Path $TargetCfg)) {
    @(
        "# {{mod_id}} native runtime config"
        "target_fps=0"
        "unlock_vsync=1"
        "unlock_60cap=1"
        "telemetry=1"
    ) | Set-Content -Path $TargetCfg -Encoding UTF8
    Write-Output "[OK] Created default config -> $TargetCfg"
}

New-Item -ItemType Directory -Path $TargetMod -Force | Out-Null
foreach ($item in @("modinfo.lua", "modmain.lua", "modicon.xml", "modicon.tex")) {
    $srcItem = Join-Path $ModRoot $item
    if (Test-Path $srcItem) {
        Copy-Item -Path $srcItem -Destination (Join-Path $TargetMod $item) -Force
    }
}

$srcScripts = Join-Path $ModRoot "scripts"
if (Test-Path $srcScripts) {
    $dstScripts = Join-Path $TargetMod "scripts"
    New-Item -ItemType Directory -Path $dstScripts -Force | Out-Null
    Get-ChildItem -Path $srcScripts -Recurse -Filter "*.lua" | ForEach-Object {
        $rel = $_.FullName.Substring($srcScripts.Length).TrimStart('\', '/')
        $destFile = Join-Path $dstScripts $rel
        New-Item -ItemType Directory -Path (Split-Path -Parent $destFile) -Force | Out-Null
        Copy-Item -Path $_.FullName -Destination $destFile -Force
    }
}

Write-Output "[OK] Deployed clean Lua client mod -> $TargetMod"
