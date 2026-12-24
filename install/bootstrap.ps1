<#
.SYNOPSIS
  One-command setup for a colleague's fresh audit-workmode checkout.

.DESCRIPTION
  Run from a cloned repository after Orca is installed and the seven role bots
  exist in Orca. The script:
    1. checks Node.js >= 24.9 and the DSH CLI (@deepseek-ai/dsh@0.2.2-rc.5);
    2. creates workbench\.venv, installs requirements.lock.txt and installs
       the bundled workbench package in editable mode (unless -SkipPip);
    3. finds the seven Orca bots by bot.json name and writes targets.local.json;
    4. writes env.local.ps1 and toolkit\config\engine.json when missing;
    5. runs install\orca.ps1 -Check, then install\orca.ps1, then status.ps1.
       orca.ps1 also seeds memory\roles\<role>\ into bots whose MEMORY.md and
       memory\ have no real content yet; existing bot memory is never overwritten.

  -Check only reports checks and planned actions; it writes nothing, installs
  nothing and calls orca.ps1 -Check with a temporary targets file if needed.

  This script is ASCII-only on purpose: Windows PowerShell 5.1 reads BOM-less
  .ps1 files as ANSI.

.PARAMETER Source
  Optional ledger source path to store in toolkit\config\engine.json.

.PARAMETER SkipDeps
  Do not install Node.js / DSH; only verify them.

.PARAMETER SkipPip
  Do not create the venv or install Python dependencies.

.PARAMETER OrcaHome
  Optional Orca data directory; default %USERPROFILE%\.orca.

.PARAMETER NoMemory
  Pass -NoMemory to orca.ps1 and skip seeding role memory (default: seed only
  into new/empty-memory bots).

.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File install\bootstrap.ps1 -Check
  powershell -NoProfile -ExecutionPolicy Bypass -File install\bootstrap.ps1
#>
param(
  [switch]$Check,
  [switch]$SkipDeps,
  [switch]$SkipPip,
  [switch]$NoMemory,
  [string]$Source = "",
  [string]$OrcaHome = ""
)
$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "_common.ps1")

$Root = Get-WorkmodeRoot
$Version = Get-WorkmodeVersion $Root
if (-not $OrcaHome) {
  $OrcaHome = if ($env:ORCA_HOME) { $env:ORCA_HOME } else { Join-Path $env:USERPROFILE ".orca" }
}
$ToolkitDir = Join-Path $Root "toolkit"
$WorkbenchDir = Join-Path $Root "workbench"
$VenvDir = Join-Path $WorkbenchDir ".venv"
$VenvPy = Join-Path $VenvDir "Scripts\python.exe"
$McpServer = Join-Path $Root "mcp\server.py"
$EnginePort = if ($env:WORKMODE_ENGINE_PORT) { $env:WORKMODE_ENGINE_PORT } else { "8790" }

Write-Host ("audit-workmode bootstrap {0} - {1}" -f $Version, $(if ($Check) { "CHECK (no writes)" } else { "SETUP" }))
Write-Host ("  repo     : {0}" -f $Root)
Write-Host ("  orca home: {0}" -f $OrcaHome)

$blockers = New-Object System.Collections.ArrayList
function Add-Blocker([string]$msg) {
  [void]$blockers.Add($msg)
  Write-Host ("  ! {0}" -f $msg)
}

# --- bundled runtime present? ------------------------------------------------
foreach ($p in @(
  (Join-Path $ToolkitDir "tools\engine.mjs"),
  (Join-Path $ToolkitDir "standards\json\meta.json"),
  (Join-Path $WorkbenchDir "workbench\api.py"),
  (Join-Path $WorkbenchDir "scripts\serve_web.py"),
  (Join-Path $WorkbenchDir "requirements.lock.txt"),
  $McpServer
)) {
  if (-not (Test-Path -LiteralPath $p)) { Add-Blocker ("missing bundled runtime file: {0}" -f $p) }
}
if ($blockers.Count -gt 0) {
  Write-Host "bootstrap cannot continue: bundled runtime is incomplete."
  exit 1
}
Write-Host "  runtime  : bundled toolkit / workbench / mcp found"

# --- Node.js >= 24.9 ---------------------------------------------------------
function Find-Node {
  $cmd = Get-Command node -ErrorAction SilentlyContinue
  if ($cmd) { return $cmd.Source }
  foreach ($p in @(
    (Join-Path $env:ProgramFiles "nodejs\node.exe"),
    (Join-Path ${env:ProgramFiles(x86)} "nodejs\node.exe")
  )) {
    if ($p -and (Test-Path -LiteralPath $p)) { return $p }
  }
  return ""
}
function Test-NodeOk([string]$exe) {
  if (-not $exe -or -not (Test-Path -LiteralPath $exe)) { return $false }
  try {
    $raw = ([string](& $exe -v 2>$null)).Trim()
    if ($raw -match '^v(\d+)\.(\d+)') {
      $maj = [int]$Matches[1]; $min = [int]$Matches[2]
      return ($maj -gt 24 -or ($maj -eq 24 -and $min -ge 9))
    }
  } catch { }
  return $false
}
$nodeExe = Find-Node
if (-not (Test-NodeOk $nodeExe)) {
  if ($SkipDeps -or $Check) {
    Add-Blocker "Node.js >= 24.9 not found (install OpenJS.NodeJS.LTS, reopen terminal, then rerun)"
  } else {
    $winget = Get-Command winget -ErrorAction SilentlyContinue
    if (-not $winget) { Add-Blocker "Node.js >= 24.9 not found and winget is unavailable; install Node.js LTS manually" }
    else {
      Write-Host "  installing Node.js LTS via winget ..."
      & $winget.Source install --id OpenJS.NodeJS.LTS -e --silent --accept-package-agreements --accept-source-agreements
      $env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [Environment]::GetEnvironmentVariable("Path", "User")
      $nodeExe = Find-Node
      if (-not (Test-NodeOk $nodeExe)) { Add-Blocker "Node.js installation did not expose node >= 24.9 in this session; reopen terminal and rerun" }
    }
  }
}
if ($nodeExe) { Write-Host ("  node     : {0}" -f $nodeExe) }

# --- DSH CLI -----------------------------------------------------------------
$dshExe = ""
$dshVersion = ""
if ($nodeExe -and (Test-NodeOk $nodeExe)) {
  $dshCmd = Get-Command dsh -ErrorAction SilentlyContinue
  if ($dshCmd) {
    $dshExe = $dshCmd.Source
    try { $dshVersion = ([string](& $dshExe --version 2>$null)).Trim() } catch { $dshVersion = "" }
  }
  if ($dshVersion -notmatch '^0\.2\.2-rc\.5') {
    if ($SkipDeps -or $Check) {
      Add-Blocker "DSH CLI 0.2.2-rc.5 not found (npm install -g @deepseek-ai/dsh@0.2.2-rc.5)"
    } else {
      $npm = Get-Command npm.cmd -ErrorAction SilentlyContinue
      if (-not $npm) { $npm = Get-Command npm -ErrorAction SilentlyContinue }
      if (-not $npm) { Add-Blocker "npm was not found; reinstall Node.js LTS" }
      else {
        Write-Host "  installing DSH CLI @deepseek-ai/dsh@0.2.2-rc.5 ..."
        & $npm.Source install -g "@deepseek-ai/dsh@0.2.2-rc.5"
        if ($LASTEXITCODE -ne 0) { Add-Blocker "npm install -g @deepseek-ai/dsh@0.2.2-rc.5 failed" }
        $prefix = ([string](& $npm.Source prefix -g 2>$null)).Trim()
        if ($prefix -and (Test-Path -LiteralPath $prefix) -and ($env:Path -notlike "*$prefix*")) {
          $env:Path = $prefix + ";" + $env:Path
        }
        $dshCmd = Get-Command dsh -ErrorAction SilentlyContinue
        if ($dshCmd) {
          $dshExe = $dshCmd.Source
          try { $dshVersion = ([string](& $dshExe --version 2>$null)).Trim() } catch { $dshVersion = "" }
        }
        if ($dshVersion -notmatch '^0\.2\.2-rc\.5') { Add-Blocker "DSH CLI still not runnable after install; reopen terminal and rerun" }
      }
    }
  }
}
if ($dshVersion) { Write-Host ("  dsh      : {0}" -f $dshVersion) }

# --- Orca installed? ---------------------------------------------------------
$orcaExe = Join-Path $env:LOCALAPPDATA "Programs\orca\Orca.exe"
$orcaCli = Get-Command orca -ErrorAction SilentlyContinue
if (-not (Test-Path -LiteralPath $orcaExe) -and -not $orcaCli) {
  Add-Blocker "Orca is not installed (install orca-windows-setup.exe, sign in, create the 7 bots, then rerun)"
} elseif (Test-Path -LiteralPath $orcaExe) {
  Write-Host ("  orca     : {0}" -f $orcaExe)
}

# --- Python / workbench venv -------------------------------------------------
function Find-SystemPython {
  # Prefer Python 3.12 (matches workbench/.venv lock and wheel support).
  foreach ($verDir in @("Python312", "Python313", "Python311")) {
    $cand = Join-Path $env:LOCALAPPDATA ("Programs\Python\" + $verDir + "\python.exe")
    if (Test-Path -LiteralPath $cand) {
      try {
        $v = ([string](& $cand -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null)).Trim()
        if ($v -match '^3\.(1[1-3])$') { return $cand }
      } catch { }
    }
  }
  foreach ($spec in @(
    @("py", "-3.12"), @("py", "-3.11"), @("py", "-3"),
    @("python", ""), @("python3", "")
  )) {
    $name = [string]$spec[0]; $arg = [string]$spec[1]
    $cmd = Get-Command $name -ErrorAction SilentlyContinue
    if (-not $cmd) { continue }
    try {
      if ($arg) {
        $exe = ([string](& $cmd.Source $arg -c "import sys; print(sys.executable)" 2>$null | Select-Object -First 1)).Trim()
      } else {
        $exe = ([string](& $cmd.Source -c "import sys; print(sys.executable)" 2>$null | Select-Object -First 1)).Trim()
      }
      if (-not $exe -or -not (Test-Path -LiteralPath $exe)) { continue }
      $ver = ([string](& $exe -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null)).Trim()
      if ($ver -match '^(\d+)\.(\d+)$') {
        if ([int]$Matches[1] -gt 3 -or ([int]$Matches[1] -eq 3 -and [int]$Matches[2] -ge 11)) { return $exe }
      }
    } catch { }
  }
  return ""
}
$sysPy = Find-SystemPython
if (-not $sysPy) { Add-Blocker "Python >= 3.11 not found (install Python 3.12 x64)" }
else { Write-Host ("  python   : {0}" -f $sysPy) }

if (-not (Test-Path -LiteralPath $VenvPy)) {
  if ($SkipPip -or $Check) {
    Write-Host ("  venv     : will create {0}" -f $VenvDir)
  } elseif ($sysPy) {
    Write-Host ("  creating venv: {0}" -f $VenvDir)
    & $sysPy -m venv $VenvDir
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $VenvPy)) { Add-Blocker "failed to create workbench venv" }
  }
} else {
  Write-Host ("  venv     : {0}" -f $VenvPy)
}

if (-not $SkipPip -and -not $Check -and (Test-Path -LiteralPath $VenvPy)) {
  Write-Host "  installing workbench Python dependencies (this can take several minutes) ..."
  & $VenvPy -m pip install --disable-pip-version-check -r (Join-Path $WorkbenchDir "requirements.lock.txt")
  if ($LASTEXITCODE -ne 0) { Add-Blocker "pip install requirements.lock.txt failed" }
  & $VenvPy -m pip install --disable-pip-version-check --no-deps -e $WorkbenchDir
  if ($LASTEXITCODE -ne 0) { Add-Blocker "pip install -e workbench failed" }
}

# --- locate the seven Orca bots by display name ------------------------------
$wf = Read-JsonFile (Join-Path $Root "install\workmode.json")
$botsDir = Join-Path $OrcaHome "bots"
$byTitle = @{}
$botDirs = @()
if (Test-Path -LiteralPath $botsDir) {
  foreach ($d in @(Get-ChildItem -LiteralPath $botsDir -Directory -ErrorAction SilentlyContinue)) {
    $bj = Join-Path $d.FullName "bot.json"
    if (-not (Test-Path -LiteralPath $bj)) { continue }
    try {
      $doc = Read-JsonFile $bj
      $nm = [string](Get-Prop $doc "name")
      if ($nm) {
        $botDirs += ("{0}={1}" -f $nm, $d.Name)
        if (-not $byTitle.ContainsKey($nm)) { $byTitle[$nm] = $d.Name }
        else { Add-Blocker ("duplicate Orca bot name: {0}" -f $nm) }
      }
    } catch { }
  }
}
$orcaMap = [ordered]@{}
$missingBots = @()
foreach ($p in $wf.roles.PSObject.Properties) {
  $role = [string]$p.Name
  $title = [string](Get-Prop $p.Value "title")
  if ($byTitle.ContainsKey($title)) { $orcaMap[$role] = [string]$byTitle[$title] }
  else { $missingBots += ("{0} ({1})" -f $title, $role) }
}
if ($missingBots.Count -gt 0) {
  Add-Blocker ("missing Orca bots (create them in Orca UI with default agent DSH, then rerun): " + ($missingBots -join ", "))
} else {
  Write-Host "  bots     : 7/7 role bots found"
}

# --- write env.local.ps1 -----------------------------------------------------
$envLocalPath = Join-Path $PSScriptRoot "env.local.ps1"
$envExamplePath = Join-Path $PSScriptRoot "env.example.ps1"
if (-not (Test-Path -LiteralPath $envLocalPath)) {
  if ($Check) { Write-Host ("  env.local: will create from env.example.ps1") }
  else {
    Copy-Item -LiteralPath $envExamplePath -Destination $envLocalPath
    Write-Host ("  + env.local.ps1")
  }
} else {
  Write-Host ("  env.local: {0} (kept)" -f $envLocalPath)
}

# --- write targets.local.json ------------------------------------------------
$targetsLocalPath = Join-Path $PSScriptRoot "targets.local.json"
$targetsExamplePath = Join-Path $PSScriptRoot "targets.example.json"
$targetsOutPath = $targetsLocalPath
if ($missingBots.Count -eq 0) {
  $navigation = $null
  if (Test-Path -LiteralPath $targetsLocalPath) {
    try { $navigation = Get-Prop (Read-JsonFile $targetsLocalPath) "navigation" } catch { $navigation = $null }
  }
  if ($null -eq $navigation -and (Test-Path -LiteralPath $targetsExamplePath)) {
    try { $navigation = Get-Prop (Read-JsonFile $targetsExamplePath) "navigation" } catch { $navigation = $null }
  }
  $doc = [ordered]@{
    schema = "audit-workmode.targets@1"
    _comment = "Generated by install\bootstrap.ps1 from %USERPROFILE%\.orca\bots\*\bot.json; local file, git-ignored."
    orca = $orcaMap
  }
  if ($null -ne $navigation) { $doc["navigation"] = $navigation }
  $json = (($doc | ConvertTo-Json -Depth 6) -replace "`r`n", "`n") + "`n"
  if ($Check) {
    $targetsOutPath = Join-Path $env:TEMP ("audit-workmode-targets-check-{0}.json" -f $PID)
    [IO.File]::WriteAllText($targetsOutPath, $json, (New-Object System.Text.UTF8Encoding($false)))
    Write-Host "  targets  : (check) would write targets.local.json"
  } else {
    [IO.File]::WriteAllText($targetsLocalPath, $json, (New-Object System.Text.UTF8Encoding($false)))
    Write-Host "  + targets.local.json"
  }
}

# --- write workbench/.env and toolkit/config/engine.json when missing --------
if (-not $Check) {
  $wbEnv = Join-Path $WorkbenchDir ".env"
  $wbEnvExample = Join-Path $WorkbenchDir "env.example"
  if (-not (Test-Path -LiteralPath $wbEnv) -and (Test-Path -LiteralPath $wbEnvExample)) {
    Copy-Item -LiteralPath $wbEnvExample -Destination $wbEnv
    Write-Host "  + workbench\.env (from env.example; fill LLM keys only through local env)"
  }
  $engDir = Join-Path $ToolkitDir "config"
  $engPath = Join-Path $engDir "engine.json"
  $engExample = Join-Path $engDir "engine.example.json"
  if (-not (Test-Path -LiteralPath $engDir)) { New-Item -ItemType Directory -Force -Path $engDir | Out-Null }
  if (-not (Test-Path -LiteralPath $engPath)) {
    $eng = [ordered]@{
      _comment = "Local per-project engine config (git-ignored). Edit source or pass -Source to bootstrap."
      project_id = ""
      port = [int]$EnginePort
      source = $Source
      workbench = $WorkbenchDir
      python = $VenvPy
    }
    $j = (($eng | ConvertTo-Json -Depth 5) -replace "`r`n", "`n") + "`n"
    [IO.File]::WriteAllText($engPath, $j, (New-Object System.Text.UTF8Encoding($false)))
    Write-Host "  + toolkit\config\engine.json (edit source before starting the engine)"
  } elseif ($Source) {
    try {
      $eng = Read-JsonFile $engPath
      $eng.source = $Source
      $eng.workbench = $WorkbenchDir
      $eng.python = $VenvPy
      $j = (($eng | ConvertTo-Json -Depth 5) -replace "`r`n", "`n") + "`n"
      [IO.File]::WriteAllText($engPath, $j, (New-Object System.Text.UTF8Encoding($false)))
      Write-Host "  ~ toolkit\config\engine.json (source updated)"
    } catch { Add-Blocker ("could not update engine.json: {0}" -f $_.Exception.Message) }
  }
}

if ($Check) {
  if ($blockers.Count -gt 0) {
    Write-Host ("bootstrap check: {0} blocker(s); nothing was written." -f $blockers.Count)
    exit 1
  }
  $env:WORKMODE_TOOLKIT = $ToolkitDir
  $env:WORKMODE_NODE = $nodeExe
  $env:WORKMODE_PYTHON = $VenvPy
  $env:WORKMODE_MCP_SERVER = $McpServer
  $env:WORKMODE_ENGINE_PORT = $EnginePort
  $env:WORKMODE_WORKBENCH = $WorkbenchDir
  $env:WORKMODE_REA_HOME = $Root
  $env:ORCA_HOME = $OrcaHome
  if ($NoMemory) {
    & (Join-Path $PSScriptRoot "orca.ps1") -Check -Targets $targetsOutPath -NoMemory
  } else {
    & (Join-Path $PSScriptRoot "orca.ps1") -Check -Targets $targetsOutPath
  }
  exit $LASTEXITCODE
}

if ($blockers.Count -gt 0) {
  Write-Host ("bootstrap stopped: {0} blocker(s); fix them and rerun." -f $blockers.Count)
  exit 1
}

# --- apply local env and install ---------------------------------------------
. $envLocalPath
$env:WORKMODE_TOOLKIT = $ToolkitDir
$env:WORKMODE_NODE = $nodeExe
$env:WORKMODE_PYTHON = $VenvPy
$env:WORKMODE_MCP_SERVER = $McpServer
$env:WORKMODE_ENGINE_PORT = $EnginePort
$env:WORKMODE_WORKBENCH = $WorkbenchDir
$env:WORKMODE_REA_HOME = $Root
$env:ORCA_HOME = $OrcaHome

if ($NoMemory) {
  & (Join-Path $PSScriptRoot "orca.ps1") -Check -NoMemory
} else {
  & (Join-Path $PSScriptRoot "orca.ps1") -Check
}
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

if ($NoMemory) {
  & (Join-Path $PSScriptRoot "orca.ps1") -NoMemory
} else {
  & (Join-Path $PSScriptRoot "orca.ps1")
}
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

& (Join-Path $PSScriptRoot "status.ps1")
Write-Host ""
Write-Host "bootstrap done. Next: set project ledger source in toolkit\config\engine.json, then restart the engine."
