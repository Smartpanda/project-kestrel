#Requires -Version 5.1
<#
.SYNOPSIS
  Windows installer for the Portable Skill Stack (Antigravity & skills-only modes).
  Compatible with Windows PowerShell 5.1+ and PowerShell 7+.
#>
param(
  [switch]$DryRun,
  [switch]$Antigravity,
  [string]$SkillsOnly = '',
  [switch]$WithDomainPacks,
  [string]$PythonPath = '',
  [switch]$ForceReplaceSouls,
  [switch]$Help,
  [Parameter(ValueFromRemainingArguments = $true)]
  [string[]]$RemainingArgs
)

$ErrorActionPreference = 'Stop'
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path

function Show-Usage {
  Write-Output @"
Usage:
  .\install.ps1 -DryRun [-Antigravity | -SkillsOnly <DEST_DIR>] [-WithDomainPacks]
  .\install.ps1 -Antigravity [-DryRun] [-PythonPath <PYTHON_EXE>] [-ForceReplaceSouls]
  .\install.ps1 -SkillsOnly <DEST_DIR> [-WithDomainPacks] [-DryRun]

Also accepts GNU-style flags: --dry-run, --antigravity, --skills-only <DIR>,
--with-domain-packs, --python-path <EXE>, --force-replace-souls, -h, --help.

Modes:
  -Antigravity         Install plugin, core skills, domain packs, souls (preserving live
                       junctions/logs unless -ForceReplaceSouls), agents, and audit script
                       into ~/.gemini/config/. Backs up existing targets to
                       ~/.gemini/backups/portable-stack-<timestamp>/.
  -SkillsOnly <DIR>    Copy portable core skills (and optional domain packs) to <DIR>.
  -WithDomainPacks     Include skills-disabled/{game-dev,web-dev}/* with -SkillsOnly.
  -DryRun              Print planned actions without writing files.
"@
}

# Parse GNU-style flags passed via RemainingArgs for parity with install.sh
if ($RemainingArgs) {
  $i = 0
  while ($i -lt $RemainingArgs.Count) {
    $arg = $RemainingArgs[$i]
    switch ($arg) {
      '--dry-run' { $DryRun = $true }
      '--antigravity' { $Antigravity = $true }
      '--with-domain-packs' { $WithDomainPacks = $true }
      '--force-replace-souls' { $ForceReplaceSouls = $true }
      '--skills-only' {
        $i++
        if ($i -ge $RemainingArgs.Count) {
          Write-Error 'ERROR: --skills-only requires a destination directory'
          exit 2
        }
        $SkillsOnly = $RemainingArgs[$i]
      }
      '--python-path' {
        $i++
        if ($i -ge $RemainingArgs.Count) {
          Write-Error 'ERROR: --python-path requires an executable path'
          exit 2
        }
        $PythonPath = $RemainingArgs[$i]
      }
      '--help' { $Help = $true }
      '-h' { $Help = $true }
      default {
        Write-Error "ERROR: unknown argument: $arg"
        Show-Usage
        exit 2
      }
    }
    $i++
  }
}

if ($Help) {
  Show-Usage
  exit 0
}

$Mode = ''
if ($SkillsOnly) {
  $Mode = 'skills-only'
} elseif ($Antigravity) {
  $Mode = 'antigravity'
} elseif ($DryRun) {
  $Mode = 'antigravity'
} else {
  Show-Usage
  exit 2
}

function To-PosixPath([string]$p) {
  return ($p -replace '\\', '/')
}

function Quote-IfSpaces([string]$p) {
  if ($p -match '\s') { return "`"$p`"" }
  return $p
}

function Test-IsReparsePoint([string]$Path) {
  if (-not (Test-Path -LiteralPath $Path)) { return $false }
  $item = Get-Item -LiteralPath $Path -Force
  return (($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0)
}

function Remove-SafeTarget([string]$Path) {
  if (-not (Test-Path -LiteralPath $Path)) { return }
  $item = Get-Item -LiteralPath $Path -Force
  if (($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) {
    if ($item.PSIsContainer) {
      [System.IO.Directory]::Delete($Path)
    } else {
      $item.Delete()
    }
  } elseif ($item.PSIsContainer) {
    Remove-Item -LiteralPath $Path -Recurse -Force
  } else {
    Remove-Item -LiteralPath $Path -Force
  }
}

function Copy-SafeTree([string]$Source, [string]$Dest) {
  $destParent = Split-Path -Parent $Dest
  if ($destParent -and -not (Test-Path -LiteralPath $destParent)) {
    New-Item -ItemType Directory -Path $destParent -Force | Out-Null
  }
  Copy-Item -LiteralPath $Source -Destination $Dest -Recurse -Force
}

function Backup-IfExists([string]$Target, [string]$BackupRoot, [string]$Rel) {
  if (-not (Test-Path -LiteralPath $Target)) { return }
  $dest = Join-Path $BackupRoot $Rel
  if ($DryRun) {
    Write-Output "[dry-run] backup $Target -> $dest"
    return
  }
  $destParent = Split-Path -Parent $dest
  if (-not (Test-Path -LiteralPath $destParent)) {
    New-Item -ItemType Directory -Path $destParent -Force | Out-Null
  }
  if (Test-IsReparsePoint $Target) {
    $linkTarget = (Get-Item -LiteralPath $Target -Force).Target
    $note = "reparse_point: $Target -> $linkTarget`n"
    [System.IO.File]::WriteAllText("$dest.link.txt", $note, $utf8NoBom)
  } else {
    Copy-Item -LiteralPath $Target -Destination $dest -Recurse -Force
  }
}

function Test-ValidPython([string]$Exe) {
  if (-not $Exe) { return $false }
  if ($Exe -match 'WindowsApps') { return $false }
  if (-not (Test-Path -LiteralPath $Exe -PathType Leaf)) { return $false }
  try {
    & $Exe -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" 2>$null | Out-Null
    return ($LASTEXITCODE -eq 0)
  } catch {
    return $false
  }
}

function Resolve-PythonExe([string]$Explicit) {
  if ($Explicit) {
    if (Test-ValidPython $Explicit) { return (Resolve-Path -LiteralPath $Explicit).Path }
    throw "Specified -PythonPath is invalid or < 3.10: $Explicit"
  }
  $cands = New-Object System.Collections.Generic.List[string]
  foreach ($cmdName in @('python', 'python3')) {
    $cmd = Get-Command $cmdName -ErrorAction SilentlyContinue
    if ($cmd -and $cmd.Source) { $cands.Add($cmd.Source) }
  }
  $pyLauncher = Get-Command py -ErrorAction SilentlyContinue
  if ($pyLauncher -and $pyLauncher.Source) {
    try {
      $resolved = (& $pyLauncher.Source -3 -c "import sys; print(sys.executable)" 2>$null | Select-Object -First 1)
      if ($resolved) { $cands.Add($resolved.Trim()) }
    } catch {}
  }
  foreach ($root in @(
    (Join-Path $env:LOCALAPPDATA 'Programs\Python'),
    $env:ProgramFiles
  )) {
    if ($root -and (Test-Path -LiteralPath $root)) {
      Get-ChildItem -LiteralPath $root -Filter 'python.exe' -Recurse -ErrorAction SilentlyContinue |
        Where-Object { $_.FullName -match 'Python3\d+\\python\.exe$' -and $_.FullName -notmatch 'WindowsApps' } |
        Sort-Object FullName -Descending |
        ForEach-Object { $cands.Add($_.FullName) }
    }
  }
  foreach ($cand in $cands) {
    if (Test-ValidPython $cand) { return $cand }
  }
  return ''
}

function Expand-HomeToken([string]$FilePath, [string]$HomePosix) {
  if (-not (Test-Path -LiteralPath $FilePath -PathType Leaf)) { return }
  $txt = [System.IO.File]::ReadAllText($FilePath, $utf8NoBom)
  if ($txt.Contains('__HOME__')) {
    $updated = $txt.Replace('__HOME__', $HomePosix)
    [System.IO.File]::WriteAllText($FilePath, $updated, $utf8NoBom)
  }
}

# Skills-only mode
if ($Mode -eq 'skills-only') {
  if ($DryRun) {
    Write-Output "[dry-run] mkdir $SkillsOnly"
    Write-Output "[dry-run] copy $ScriptDir\skills\* -> $SkillsOnly\"
    if ($WithDomainPacks) {
      Write-Output "[dry-run] copy $ScriptDir\skills-disabled\{game-dev,web-dev}\* -> $SkillsOnly\"
    }
    exit 0
  }
  if (-not (Test-Path -LiteralPath $SkillsOnly)) {
    New-Item -ItemType Directory -Path $SkillsOnly -Force | Out-Null
  }
  Get-ChildItem -LiteralPath (Join-Path $ScriptDir 'skills') -Directory | ForEach-Object {
    $dst = Join-Path $SkillsOnly $_.Name
    if (Test-Path -LiteralPath $dst) { Remove-SafeTarget $dst }
    Copy-SafeTree $_.FullName $dst
  }
  if ($WithDomainPacks) {
    foreach ($pack in @('game-dev', 'web-dev')) {
      $packSrc = Join-Path $ScriptDir "skills-disabled\$pack"
      if (Test-Path -LiteralPath $packSrc) {
        Get-ChildItem -LiteralPath $packSrc -Directory | ForEach-Object {
          $dst = Join-Path $SkillsOnly $_.Name
          if (Test-Path -LiteralPath $dst) { Remove-SafeTarget $dst }
          Copy-SafeTree $_.FullName $dst
        }
      }
    }
  }
  Write-Output "Installed skills to $SkillsOnly"
  exit 0
}

# Antigravity mode
$CfgDir = Join-Path $env:USERPROFILE '.gemini\config'
$Ts = (Get-Date).ToUniversalTime().ToString('yyyyMMddTHHmmssZ')
$BackupDir = Join-Path $env:USERPROFILE ".gemini\backups\portable-stack-$Ts"
$HomePosix = To-PosixPath $env:USERPROFILE

$ResolvedPython = Resolve-PythonExe $PythonPath
if (-not $ResolvedPython) {
  if ($DryRun) {
    Write-Output '[dry-run] WARNING: No Python >= 3.10 executable found (would fail in live install).'
  } else {
    throw 'No usable Python >= 3.10 executable found (WindowsApps stubs are ignored). Install Python 3.12+ or pass -PythonPath.'
  }
}
$PythonPosix = if ($ResolvedPython) { To-PosixPath $ResolvedPython } else { 'python' }

$SoulsDest = Join-Path $CfgDir 'souls'
$PreserveSouls = $false
if ((Test-Path -LiteralPath $SoulsDest) -and -not $ForceReplaceSouls) {
  $hasLiveLog = Test-Path -LiteralPath (Join-Path $SoulsDest 'anansi\OPS_LOG.md')
  if ((Test-IsReparsePoint $SoulsDest) -or $hasLiveLog) {
    $PreserveSouls = $true
  }
}

$LegacySoulsPlugin = Join-Path $CfgDir 'plugins\souls'

if ($DryRun) {
  Write-Output "[dry-run] target config root: $CfgDir"
  Write-Output "[dry-run] backup root (if conflicts exist): $BackupDir"
  Write-Output "[dry-run] resolved python: $PythonPosix"
  if (Test-Path -LiteralPath $LegacySoulsPlugin) {
    Write-Output "[dry-run] backup & retire legacy plugin shim: $LegacySoulsPlugin"
  }
  Write-Output "[dry-run] install plugins/execution-director -> $CfgDir\plugins\execution-director"
  Write-Output "[dry-run] install skills/* -> $CfgDir\skills\ (preserving live reparse points)"
  Write-Output "[dry-run] install skills-disabled/{game-dev,web-dev} -> $CfgDir\skills-disabled\"
  if ($PreserveSouls) {
    Write-Output "[dry-run] preserve existing live souls directory/junction at $SoulsDest"
  } else {
    Write-Output "[dry-run] install souls -> $SoulsDest"
  }
  Write-Output "[dry-run] install agents/*.md -> $CfgDir\agents\"
  Write-Output "[dry-run] install scripts/audit_context_efficiency.py -> $CfgDir\scripts\audit_context_efficiency.py"
  Write-Output "[dry-run] expand __HOME__ -> $HomePosix in hooks.json, agents/*.md, plugins/execution-director/agents/*.md$(if (-not $PreserveSouls) { ', souls/REGISTRY.yaml' })"
  exit 0
}

foreach ($sub in @('plugins', 'skills', 'skills-disabled', 'agents', 'scripts')) {
  $p = Join-Path $CfgDir $sub
  if (-not (Test-Path -LiteralPath $p)) {
    New-Item -ItemType Directory -Path $p -Force | Out-Null
  }
}

# Retire legacy Windows PowerShell souls plugin shim if present
if (Test-Path -LiteralPath $LegacySoulsPlugin) {
  Backup-IfExists $LegacySoulsPlugin $BackupDir 'plugins\souls'
  Remove-SafeTarget $LegacySoulsPlugin
  Write-Output "[retire] Backed up and removed legacy plugin shim: $LegacySoulsPlugin"
}

# 1. Plugin: execution-director
$pluginDest = Join-Path $CfgDir 'plugins\execution-director'
Backup-IfExists $pluginDest $BackupDir 'plugins\execution-director'
Remove-SafeTarget $pluginDest
Copy-SafeTree (Join-Path $ScriptDir 'plugins\execution-director') $pluginDest

# 2. Core skills (preserve existing live reparse points/junctions)
Get-ChildItem -LiteralPath (Join-Path $ScriptDir 'skills') -Directory | ForEach-Object {
  $dst = Join-Path (Join-Path $CfgDir 'skills') $_.Name
  if (Test-IsReparsePoint $dst) {
    Write-Output "[preserve] Keeping live skill junction: $dst"
    return
  }
  Backup-IfExists $dst $BackupDir ("skills\" + $_.Name)
  Remove-SafeTarget $dst
  Copy-SafeTree $_.FullName $dst
}

# 3. Domain packs (skills-disabled)
foreach ($pack in @('game-dev', 'web-dev')) {
  $packSrc = Join-Path $ScriptDir "skills-disabled\$pack"
  if (Test-Path -LiteralPath $packSrc) {
    $packDst = Join-Path $CfgDir "skills-disabled\$pack"
    if (Test-IsReparsePoint $packDst) {
      Write-Output "[preserve] Keeping live domain-pack junction: $packDst"
      continue
    }
    Backup-IfExists $packDst $BackupDir "skills-disabled\$pack"
    Remove-SafeTarget $packDst
    Copy-SafeTree $packSrc $packDst
  }
}

# 4. Souls (preserve existing live junction or populated OPS_LOG unless -ForceReplaceSouls)
if ($PreserveSouls) {
  Write-Output "[preserve] Keeping existing live souls directory/junction at $SoulsDest"
} else {
  Backup-IfExists $SoulsDest $BackupDir 'souls'
  Remove-SafeTarget $SoulsDest
  Copy-SafeTree (Join-Path $ScriptDir 'souls') $SoulsDest
  Expand-HomeToken (Join-Path $SoulsDest 'REGISTRY.yaml') $HomePosix
}

# 5. Agents
Get-ChildItem -LiteralPath (Join-Path $ScriptDir 'agents') -Filter '*.md' -File | ForEach-Object {
  $dst = Join-Path (Join-Path $CfgDir 'agents') $_.Name
  Backup-IfExists $dst $BackupDir ("agents\" + $_.Name)
  Copy-Item -LiteralPath $_.FullName -Destination $dst -Force
  Expand-HomeToken $dst $HomePosix
}

# 6. Audit script
$auditDst = Join-Path $CfgDir 'scripts\audit_context_efficiency.py'
Backup-IfExists $auditDst $BackupDir 'scripts\audit_context_efficiency.py'
Copy-Item -LiteralPath (Join-Path $ScriptDir 'scripts\audit_context_efficiency.py') -Destination $auditDst -Force

# 7. Expand __HOME__ and Windows Python path in hooks.json and plugin agents
$hooksPath = Join-Path $pluginDest 'hooks.json'
if (Test-Path -LiteralPath $hooksPath -PathType Leaf) {
  $hooksTxt = [System.IO.File]::ReadAllText($hooksPath, $utf8NoBom)
  $pyCmd = Quote-IfSpaces $PythonPosix
  $hookScript = Quote-IfSpaces "$HomePosix/.gemini/config/plugins/execution-director/hooks/expertise_circuit_breaker.py"
  $hooksTxt = $hooksTxt.Replace('python3 __HOME__/.gemini/config/plugins/execution-director/hooks/expertise_circuit_breaker.py', "$pyCmd $hookScript")
  $hooksTxt = $hooksTxt.Replace('__HOME__', $HomePosix)
  [System.IO.File]::WriteAllText($hooksPath, $hooksTxt, $utf8NoBom)
}

Get-ChildItem -LiteralPath (Join-Path $pluginDest 'agents') -Filter '*.md' -File -ErrorAction SilentlyContinue | ForEach-Object {
  Expand-HomeToken $_.FullName $HomePosix
}

Write-Output "Installed portable skill stack to $CfgDir"
Write-Output "Python hook runtime: $PythonPosix"
if (Test-Path -LiteralPath $BackupDir) {
  Write-Output "Backup saved to $BackupDir"
}
