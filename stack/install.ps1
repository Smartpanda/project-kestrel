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
  [string]$PythonPath = '',
  [switch]$ForceReplaceSouls,
  [switch]$WireHooks,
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
  .\install.ps1 [-Antigravity] [-DryRun] [-PythonPath <PYTHON_EXE>] [-WireHooks] [-ForceReplaceSouls]
  .\install.ps1 -SkillsOnly <DEST_DIR> [-DryRun]

Also accepts GNU-style flags: --dry-run, --antigravity, --skills-only <DIR>,
--python-path <EXE>, --wire-hooks, --force-replace-souls, -h, --help.

Modes:
  -Antigravity         (Default) Install plugin, core skills, souls (preserving live junctions
                       and existing souls\*\OPS_LOG.md / OPS_ARCHIVE.md unless
                       -ForceReplaceSouls), agents, and audit script into
                       ~/.gemini/config/. Backs up existing targets to
                       ~/.gemini/backups/portable-stack-<timestamp>/.
                       Substitutes JSON-escaped __PYTHON__ and __HOME__ in hooks.json.
  -WireHooks           Back up any existing ~/.gemini/config/hooks.json (.bak.<timestamp>)
                       and idempotently merge installed execution-director hooks into it.
  -SkillsOnly <DIR>    Copy portable core skills to <DIR>.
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
      '--wire-hooks' { $WireHooks = $true }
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
} else {
  $Mode = 'antigravity'
}

function To-PosixPath([string]$p) {
  return ($p -replace '\\', '/')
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

function Get-ValidPythonExe([string]$Exe) {
  if (-not $Exe) { return '' }
  if ($Exe -match 'WindowsApps') { return '' }
  if (-not (Test-Path -LiteralPath $Exe -PathType Leaf)) { return '' }
  try {
    $resolved = (& $Exe -c "import sys; print(sys.executable) if sys.version_info >= (3, 9) else sys.exit(1)" 2>$null | Select-Object -First 1)
    if ($LASTEXITCODE -eq 0 -and $resolved) {
      return $resolved.Trim()
    }
    return ''
  } catch {
    return ''
  }
}

function Resolve-PythonExe([string]$Explicit) {
  if ($Explicit) {
    $res = Get-ValidPythonExe $Explicit
    if ($res) { return $res }
    throw "Specified -PythonPath is invalid or < 3.9: $Explicit"
  }
  $cands = New-Object System.Collections.Generic.List[string]
  $pyLauncher = Get-Command py -ErrorAction SilentlyContinue
  if ($pyLauncher -and $pyLauncher.Source) {
    try {
      $resolved = (& $pyLauncher.Source -3 -c "import sys; print(sys.executable)" 2>$null | Select-Object -First 1)
      if ($resolved) { $cands.Add($resolved.Trim()) }
    } catch {}
  }
  foreach ($cmdName in @('python', 'python3')) {
    $cmd = Get-Command $cmdName -ErrorAction SilentlyContinue
    if ($cmd -and $cmd.Source) { $cands.Add($cmd.Source) }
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
    $res = Get-ValidPythonExe $cand
    if ($res) { return $res }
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

function Render-HooksJson([string]$HooksPath, [string]$PyExe, [string]$HomeDir) {
  $pyCode = @'
import json, sys
from pathlib import Path

p = Path(sys.argv[1])
py_exe = sys.argv[2]
home = sys.argv[3]

def q(s):
    return f'"{s}"' if any(ch.isspace() for ch in s) else s

def rewrite(obj):
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if k == "command" and isinstance(v, str) and ("__PYTHON__" in v or "__HOME__" in v):
                if v.startswith("__PYTHON__ ") and v.count(" ") == 1:
                    script = v[len("__PYTHON__ "):].replace("__HOME__", home)
                    out[k] = f"{q(py_exe)} {q(script)}"
                else:
                    out[k] = v.replace("__PYTHON__", q(py_exe)).replace("__HOME__", home)
            else:
                out[k] = rewrite(v)
        return out
    if isinstance(obj, list):
        return [rewrite(v) for v in obj]
    if isinstance(obj, str):
        return obj.replace("__PYTHON__", py_exe).replace("__HOME__", home)
    return obj

data = json.loads(p.read_text(encoding="utf-8"))
p.write_text(json.dumps(rewrite(data), indent=2) + "\n", encoding="utf-8")
'@
  & $PyExe -c $pyCode $HooksPath $PyExe $HomeDir
  if ($LASTEXITCODE -ne 0) {
    throw "Failed to render hooks.json at $HooksPath"
  }
}

function Merge-HooksJson([string]$SrcHooks, [string]$DstHooks, [string]$BackupFile, [string]$PyExe) {
  $pyCode = @'
import json, shutil, sys
from pathlib import Path

src = Path(sys.argv[1])
dst = Path(sys.argv[2])
bak = Path(sys.argv[3])

incoming = json.loads(src.read_text(encoding="utf-8"))
if dst.is_file():
    raw = dst.read_text(encoding="utf-8").strip()
    existing = json.loads(raw) if raw else {}
    if not isinstance(existing, dict):
        raise SystemExit(f"ERROR: Existing {dst} root must be a JSON object")
    shutil.copy2(dst, bak)
    merged = dict(existing)
    merged.update(incoming)
else:
    merged = incoming

dst.parent.mkdir(parents=True, exist_ok=True)
dst.write_text(json.dumps(merged, indent=2) + "\n", encoding="utf-8")
'@
  & $PyExe -c $pyCode $SrcHooks $DstHooks $BackupFile
  if ($LASTEXITCODE -ne 0) {
    throw "Failed to merge hooks into $DstHooks"
  }
}

# Skills-only mode
if ($Mode -eq 'skills-only') {
  if ($DryRun) {
    Write-Output "[dry-run] mkdir $SkillsOnly"
    Write-Output "[dry-run] copy $ScriptDir\skills\* -> $SkillsOnly\"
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
  Write-Output "Installed skills to $SkillsOnly"
  exit 0
}

# Antigravity mode
$CfgDir = Join-Path $env:USERPROFILE '.gemini\config'
$Ts = (Get-Date).ToUniversalTime().ToString('yyyyMMddTHHmmssZ')
$BackupDir = Join-Path $env:USERPROFILE ".gemini\backups\portable-stack-$Ts"
$HomePosix = To-PosixPath $env:USERPROFILE
$GlobalHooks = Join-Path $CfgDir 'hooks.json'

$ResolvedPython = Resolve-PythonExe $PythonPath
if (-not $ResolvedPython) {
  throw 'No usable Python >= 3.9 executable found (checked py -3, python, python3; WindowsApps stubs ignored). Install Python 3.9+ or pass -PythonPath.'
}

$SoulsDest = Join-Path $CfgDir 'souls'
$PreserveSoulsLink = $false
if ((Test-Path -LiteralPath $SoulsDest) -and -not $ForceReplaceSouls) {
  if (Test-IsReparsePoint $SoulsDest) {
    $PreserveSoulsLink = $true
  }
}

$LegacySoulsPlugin = Join-Path $CfgDir 'plugins\souls'

if ($DryRun) {
  Write-Output "[dry-run] resolved python (>=3.9): $ResolvedPython"
  Write-Output "[dry-run] target config root: $CfgDir"
  Write-Output "[dry-run] backup root (if conflicts exist): $BackupDir"
  if (Test-Path -LiteralPath $LegacySoulsPlugin) {
    Write-Output "[dry-run] backup & retire legacy plugin shim: $LegacySoulsPlugin"
  }
  Write-Output "[dry-run] install plugins/execution-director -> $CfgDir\plugins\execution-director"
  Write-Output "[dry-run] install skills/* -> $CfgDir\skills\ (preserving live reparse points)"
  if ($PreserveSoulsLink) {
    Write-Output "[dry-run] preserve existing live souls junction at $SoulsDest"
  } elseif (-not $ForceReplaceSouls) {
    Write-Output "[dry-run] install souls -> $SoulsDest (preserving existing *\OPS_LOG.md & *\OPS_ARCHIVE.md)"
  } else {
    Write-Output "[dry-run] install souls -> $SoulsDest (force-replace)"
  }
  Write-Output "[dry-run] install agents/*.md -> $CfgDir\agents\"
  Write-Output "[dry-run] install scripts/audit_context_efficiency.py -> $CfgDir\scripts\audit_context_efficiency.py"
  Write-Output "[dry-run] expand JSON-escaped __PYTHON__ -> $ResolvedPython and __HOME__ -> $env:USERPROFILE in plugin hooks.json"
  Write-Output "[dry-run] expand __HOME__ -> $HomePosix in agents/*.md, plugins/execution-director/agents/*.md$(if (-not $PreserveSoulsLink) { ', souls/REGISTRY.yaml' })"
  if ($WireHooks) {
    if (Test-Path -LiteralPath $GlobalHooks -PathType Leaf) {
      Write-Output "[dry-run] backup $GlobalHooks -> $GlobalHooks.bak.$Ts"
    }
    Write-Output "[dry-run] merge installed execution-director hooks into $GlobalHooks"
  }
  exit 0
}

foreach ($sub in @('plugins', 'skills', 'agents', 'scripts')) {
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

# 3. Souls (preserve live junction or existing *\OPS_LOG.md & *\OPS_ARCHIVE.md unless -ForceReplaceSouls)
if ($PreserveSoulsLink) {
  Write-Output "[preserve] Keeping existing live souls junction at $SoulsDest"
} else {
  $soulsBackup = Join-Path $BackupDir 'souls'
  Backup-IfExists $SoulsDest $BackupDir 'souls'
  Remove-SafeTarget $SoulsDest
  Copy-SafeTree (Join-Path $ScriptDir 'souls') $SoulsDest
  Expand-HomeToken (Join-Path $SoulsDest 'REGISTRY.yaml') $HomePosix
  if (-not $ForceReplaceSouls -and (Test-Path -LiteralPath $soulsBackup -PathType Container)) {
    $preservedCount = 0
    Get-ChildItem -LiteralPath $soulsBackup -Directory | ForEach-Object {
      $soulName = $_.Name
      foreach ($logName in @('OPS_LOG.md', 'OPS_ARCHIVE.md')) {
        $srcLog = Join-Path $_.FullName $logName
        if (Test-Path -LiteralPath $srcLog -PathType Leaf) {
          $dstSoulDir = Join-Path $SoulsDest $soulName
          if (-not (Test-Path -LiteralPath $dstSoulDir)) {
            New-Item -ItemType Directory -Path $dstSoulDir -Force | Out-Null
          }
          Copy-Item -LiteralPath $srcLog -Destination (Join-Path $dstSoulDir $logName) -Force
          $preservedCount++
        }
      }
    }
    if ($preservedCount -gt 0) {
      Write-Output "[preserve] Restored $preservedCount existing soul log/archive file(s)"
    }
  }
}

# 4. Agents
Get-ChildItem -LiteralPath (Join-Path $ScriptDir 'agents') -Filter '*.md' -File | ForEach-Object {
  $dst = Join-Path (Join-Path $CfgDir 'agents') $_.Name
  Backup-IfExists $dst $BackupDir ("agents\" + $_.Name)
  Copy-Item -LiteralPath $_.FullName -Destination $dst -Force
  Expand-HomeToken $dst $HomePosix
}

# 5. Audit script
$auditDst = Join-Path $CfgDir 'scripts\audit_context_efficiency.py'
Backup-IfExists $auditDst $BackupDir 'scripts\audit_context_efficiency.py'
Copy-Item -LiteralPath (Join-Path $ScriptDir 'scripts\audit_context_efficiency.py') -Destination $auditDst -Force

# 6. Expand JSON-escaped __PYTHON__ and __HOME__ in plugin hooks.json and __HOME__ in plugin agents
$hooksPath = Join-Path $pluginDest 'hooks.json'
if (Test-Path -LiteralPath $hooksPath -PathType Leaf) {
  Render-HooksJson $hooksPath $ResolvedPython $env:USERPROFILE
}
Get-ChildItem -LiteralPath $pluginDest -Directory | ForEach-Object {
  $subHooks = Join-Path $_.FullName 'hooks.json'
  if (Test-Path -LiteralPath $subHooks -PathType Leaf) {
    Render-HooksJson $subHooks $ResolvedPython $env:USERPROFILE
  }
}

Get-ChildItem -LiteralPath (Join-Path $pluginDest 'agents') -Filter '*.md' -File -ErrorAction SilentlyContinue | ForEach-Object {
  Expand-HomeToken $_.FullName $HomePosix
}

if ($WireHooks) {
  $hooksBak = "$GlobalHooks.bak.$Ts"
  Merge-HooksJson $hooksPath $GlobalHooks $hooksBak $ResolvedPython
  Write-Output "[hooks] Merged execution-director hooks into $GlobalHooks"
  if (Test-Path -LiteralPath $hooksBak -PathType Leaf) {
    Write-Output "[hooks] Backup saved to $hooksBak"
  }
}

Write-Output "Installed portable skill stack to $CfgDir"
Write-Output "Python hook runtime: $ResolvedPython"
if (Test-Path -LiteralPath $BackupDir) {
  Write-Output "Backup saved to $BackupDir"
}
