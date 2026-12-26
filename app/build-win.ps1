<#
.SYNOPSIS
    Build, package, install, or uninstall Project Kestrel for Windows (x64).

.DESCRIPTION
    Packages app/kestrel.py and runtime assets via PyInstaller into a single
    windowless executable (Project Kestrel.exe), archives it as
    dist/ProjectKestrel-Windows-x64.zip, and writes dist/SHA256SUMS.txt.

.PARAMETER LocalOnly
    Also install Project Kestrel.exe into %LOCALAPPDATA%\ProjectKestrel and
    create Start Menu and Desktop shortcuts.

.PARAMETER Uninstall
    Remove Start Menu shortcut, Desktop shortcut, and installed executable.
    Preserves the user .run/ telemetry/config data directory.

.PARAMETER DryRun
    Print planned actions and commands without modifying files or shortcuts.
#>
[CmdletBinding()]
param(
    [switch]$LocalOnly,
    [switch]$Uninstall,
    [switch]$DryRun,
    [switch]$Force
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$AppDir = $PSScriptRoot
$RepoRoot = Split-Path -Parent $AppDir
if ($RepoRoot -like "*;*" -or $AppDir -like "*;*") {
    throw "Repository path contains ';', which breaks PyInstaller Windows --add-data delimiter: $RepoRoot"
}
$EntryScript = Join-Path $AppDir "kestrel.py"
$IconPath = Join-Path $AppDir "icons\kestrel.ico"
$AppName = "Project Kestrel"
$ExeName = "$AppName.exe"
$ZipName = "ProjectKestrel-Windows-x64.zip"

$DistDir = Join-Path $RepoRoot "dist"
$BuildDir = Join-Path $RepoRoot "build\pyinstaller-win"
$WorkDir = Join-Path $BuildDir "work"
$StageDir = Join-Path $BuildDir "assets"
$BuiltExe = Join-Path $DistDir $ExeName
$ZipPath = Join-Path $DistDir $ZipName
$SumsPath = Join-Path $DistDir "SHA256SUMS.txt"

$LocalAppData = if ($env:LOCALAPPDATA) { $env:LOCALAPPDATA } else { Join-Path ([Environment]::GetFolderPath("UserProfile")) "AppData\Local" }
$InstallDir = Join-Path $LocalAppData "ProjectKestrel"
$InstalledExe = Join-Path $InstallDir $ExeName

$ProgramsDir = [Environment]::GetFolderPath("Programs")
$DesktopDir = [Environment]::GetFolderPath("Desktop")
$StartMenuShortcut = if ($ProgramsDir) { Join-Path $ProgramsDir "$AppName.lnk" } else { "<Programs>\$AppName.lnk" }
$DesktopShortcut = if ($DesktopDir) { Join-Path $DesktopDir "$AppName.lnk" } else { "<Desktop>\$AppName.lnk" }
$UserRunDir = if ($env:KESTREL_RUN_DIR) { $env:KESTREL_RUN_DIR } else { Join-Path $InstallDir ".run" }

$StaticFiles = @(
    "index.html",
    "manifest.webmanifest",
    "sw.js",
    "token-lab-ui.css",
    "token-lab-ui.js",
    "model_catalog.json"
)

$StaticDirs = @(
    "icons",
    "sfx",
    "toys",
    "adapters"
)

$HiddenImports = @(
    "server",
    "proxy",
    "updater",
    "dyad",
    "dyad_mcp",
    "dyad_prescriptions",
    "alerts",
    "security",
    "model_catalog",
    "token_lab_engine",
    "hook_bridge",
    "push_client",
    "adapters"
)

function Write-Step {
    param([string]$Message)
    Write-Host "[build-win] $Message"
}

function Copy-CleanDirectory {
    param(
        [Parameter(Mandatory = $true)][string]$Source,
        [Parameter(Mandatory = $true)][string]$Destination
    )
    if (Test-Path -LiteralPath $Destination) {
        Remove-Item -LiteralPath $Destination -Recurse -Force
    }
    New-Item -ItemType Directory -Path $Destination -Force | Out-Null
    Get-ChildItem -LiteralPath $Source -Force | ForEach-Object {
        if ($_.Name -in @("__pycache__", ".run", "Project Kestrel.app", ".DS_Store")) {
            return
        }
        if (-not $_.PSIsContainer -and ($_.Extension -in @(".pyc", ".pyo"))) {
            return
        }
        $target = Join-Path $Destination $_.Name
        if ($_.PSIsContainer) {
            Copy-CleanDirectory -Source $_.FullName -Destination $target
        } else {
            Copy-Item -LiteralPath $_.FullName -Destination $target -Force
        }
    }
}

function New-AppShortcut {
    param(
        [Parameter(Mandatory = $true)][string]$ShortcutPath,
        [Parameter(Mandatory = $true)][string]$TargetPath,
        [Parameter(Mandatory = $true)][string]$WorkingDirectory,
        [string]$IconLocation
    )
    $parent = Split-Path -Parent $ShortcutPath
    if ($parent -and -not (Test-Path -LiteralPath $parent)) {
        New-Item -ItemType Directory -Path $parent -Force | Out-Null
    }
    $shell = New-Object -ComObject WScript.Shell
    $shortcut = $shell.CreateShortcut($ShortcutPath)
    $shortcut.TargetPath = $TargetPath
    $shortcut.WorkingDirectory = $WorkingDirectory
    $shortcut.Description = "Project Kestrel Telemetry Console"
    if ($IconLocation) {
        $shortcut.IconLocation = $IconLocation
    }
    $shortcut.Save()
}

function Invoke-Uninstall {
    Write-Step "Uninstall requested (preserving user data at $UserRunDir)"
    $targets = @(
        @{ Label = "Start Menu shortcut"; Path = $StartMenuShortcut },
        @{ Label = "Desktop shortcut"; Path = $DesktopShortcut },
        @{ Label = "Installed executable"; Path = $InstalledExe }
    )
    foreach ($item in $targets) {
        if ($DryRun) {
            Write-Step "[dry-run] Remove $($item.Label): $($item.Path)"
            continue
        }
        if ($item.Path -and (Test-Path -LiteralPath $item.Path)) {
            Remove-Item -LiteralPath $item.Path -Force
            Write-Step "Removed $($item.Label): $($item.Path)"
        } else {
            Write-Step "Not present ($($item.Label)): $($item.Path)"
        }
    }
    if ($DryRun) {
        Write-Step "[dry-run] Remove install dir if empty: $InstallDir"
    } elseif ((Test-Path -LiteralPath $InstallDir) -and -not (Get-ChildItem -LiteralPath $InstallDir -Force)) {
        Remove-Item -LiteralPath $InstallDir -Force
        Write-Step "Removed empty install dir: $InstallDir"
    }
    Write-Step "Preserved user .run/ data directory: $UserRunDir"
}

if ($Uninstall) {
    Invoke-Uninstall
    exit 0
}

# Verify required inputs exist before staging or invoking PyInstaller.
if (-not (Test-Path -LiteralPath $EntryScript)) {
    throw "Missing entry script: $EntryScript"
}
if (-not (Test-Path -LiteralPath $IconPath)) {
    throw "Missing Windows icon: $IconPath (run python tools/make_icons.py)"
}
foreach ($relFile in $StaticFiles) {
    $src = Join-Path $AppDir $relFile
    if (-not (Test-Path -LiteralPath $src)) {
        throw "Missing required static asset: $src"
    }
}
foreach ($relDir in $StaticDirs) {
    $src = Join-Path $AppDir $relDir
    if (-not (Test-Path -LiteralPath $src)) {
        throw "Missing required asset directory: $src"
    }
}

$AddDataArgs = [System.Collections.Generic.List[string]]::new()
foreach ($relFile in $StaticFiles) {
    $src = Join-Path $AppDir $relFile
    $AddDataArgs.Add("--add-data")
    $AddDataArgs.Add("$src;.")
}
foreach ($relDir in $StaticDirs) {
    $staged = Join-Path $StageDir $relDir
    $AddDataArgs.Add("--add-data")
    $AddDataArgs.Add("$staged;$relDir")
}

$HiddenImportArgs = [System.Collections.Generic.List[string]]::new()
foreach ($mod in $HiddenImports) {
    $HiddenImportArgs.Add("--hidden-import")
    $HiddenImportArgs.Add($mod)
}

$PyInstallerArgs = @(
    "-m", "PyInstaller",
    "--noconfirm",
    "--clean",
    "--onefile",
    "--noconsole",
    "--name", $AppName,
    "--icon", $IconPath,
    "--paths", $AppDir,
    "--distpath", $DistDir,
    "--workpath", $WorkDir,
    "--specpath", $BuildDir
) + $AddDataArgs + $HiddenImportArgs + @($EntryScript)

$PythonCmd = Get-Command python -ErrorAction SilentlyContinue
if (-not $PythonCmd) {
    $PythonCmd = Get-Command python3 -ErrorAction SilentlyContinue
}
$PythonExe = if ($PythonCmd) { $PythonCmd.Source } else { "python" }

if ($DryRun) {
    Write-Step "[dry-run] Stage clean directories (excluding .run/, Project Kestrel.app, __pycache__, *.pyc): $($StaticDirs -join ', ') -> $StageDir"
    Write-Step "[dry-run] Command: $PythonExe $($PyInstallerArgs -join ' ')"
    Write-Step "[dry-run] Archive: $BuiltExe -> $ZipPath"
    Write-Step "[dry-run] Write SHA-256 checksums: $SumsPath ($ZipName, $ExeName)"
    if ($LocalOnly) {
        Write-Step "[dry-run] Install: $BuiltExe -> $InstalledExe"
        Write-Step "[dry-run] Create Start Menu shortcut: $StartMenuShortcut"
        Write-Step "[dry-run] Create Desktop shortcut: $DesktopShortcut"
    }
    exit 0
}

if (-not $PythonCmd) {
    throw "Python interpreter not found in PATH."
}

Write-Step "Preparing clean staging directory: $BuildDir"
if (Test-Path -LiteralPath $BuildDir) {
    Remove-Item -LiteralPath $BuildDir -Recurse -Force
}
New-Item -ItemType Directory -Path $StageDir, $WorkDir, $DistDir -Force | Out-Null

foreach ($relDir in $StaticDirs) {
    $src = Join-Path $AppDir $relDir
    $dst = Join-Path $StageDir $relDir
    Copy-CleanDirectory -Source $src -Destination $dst
}

Write-Step "Running PyInstaller..."
& $PythonExe @PyInstallerArgs
if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller failed with exit code $LASTEXITCODE"
}
if (-not (Test-Path -LiteralPath $BuiltExe)) {
    throw "Expected built executable not found: $BuiltExe"
}

Write-Step "Creating portable archive: $ZipPath"
if (Test-Path -LiteralPath $ZipPath) {
    Remove-Item -LiteralPath $ZipPath -Force
}
Compress-Archive -LiteralPath $BuiltExe -DestinationPath $ZipPath -Force

Write-Step "Writing SHA-256 checksums: $SumsPath"
$ZipHash = (Get-FileHash -Algorithm SHA256 -LiteralPath $ZipPath).Hash.ToLowerInvariant()
$ExeHash = (Get-FileHash -Algorithm SHA256 -LiteralPath $BuiltExe).Hash.ToLowerInvariant()
$SumsContent = "$ZipHash  $ZipName`n$ExeHash  $ExeName`n"
[System.IO.File]::WriteAllText($SumsPath, $SumsContent, (New-Object System.Text.UTF8Encoding($false)))

Write-Step "Built: $BuiltExe"
Write-Step "Built: $ZipPath"
Write-Step "Checksums: $SumsPath"

if ($LocalOnly) {
    Write-Step "Installing locally to $InstalledExe"
    $TargetPaths = @($InstalledExe, $BuiltExe) | ForEach-Object { $_.ToLowerInvariant() }
    $RunningProcs = Get-Process -Name "Kestrel", "Project Kestrel" -ErrorAction SilentlyContinue | Where-Object {
        $_.Path -and ($TargetPaths -contains $_.Path.ToLowerInvariant())
    }
    if ($RunningProcs) {
        if ($Force) {
            foreach ($proc in $RunningProcs) {
                Write-Step "Stopping running process $($proc.ProcessName) (PID $($proc.Id)) due to -Force"
                Stop-Process -Id $proc.Id -Force -ErrorAction Stop
            }
            Start-Sleep -Milliseconds 500
        } else {
            $pids = ($RunningProcs | ForEach-Object { $_.Id }) -join ", "
            throw "Project Kestrel is currently running (PID: $pids). Close it first or re-run with -Force before installing to $InstalledExe (or dist\Kestrel.exe)."
        }
    }
    if (-not (Test-Path -LiteralPath $InstallDir)) {
        New-Item -ItemType Directory -Path $InstallDir -Force | Out-Null
    }
    Copy-Item -LiteralPath $BuiltExe -Destination $InstalledExe -Force

    $IconRef = "$InstalledExe,0"
    New-AppShortcut -ShortcutPath $StartMenuShortcut -TargetPath $InstalledExe -WorkingDirectory $InstallDir -IconLocation $IconRef
    Write-Step "Created Start Menu shortcut: $StartMenuShortcut"

    New-AppShortcut -ShortcutPath $DesktopShortcut -TargetPath $InstalledExe -WorkingDirectory $InstallDir -IconLocation $IconRef
    Write-Step "Created Desktop shortcut: $DesktopShortcut"
}

exit 0
