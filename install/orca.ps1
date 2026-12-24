<#
.SYNOPSIS
  audit-workmode installer for Orca bot homes.

.DESCRIPTION
  Installs role prompts, skills, launcher wrappers and the MCP server entry from
  this repository into <OrcaHome>\bots\<bot-id>\ for every role mapped in the
  targets file.

  * Nothing machine-specific is hard-coded: paths come from environment
    variables (see install\env.example.ps1) or from parameters.
  * Existing files are backed up as *.bak-<timestamp> before being replaced.
  * Use -Check to print the plan without writing anything.
  * The script never creates Orca bots. It seeds role memory from
    memory\roles\<role>\ only when the bot has no real memory content yet;
    any existing non-empty MEMORY.md or memory\ files are left untouched.

  Environment variables (all optional, explicit parameters win):
    ORCA_HOME             default %USERPROFILE%\.orca
    WORKMODE_TARGETS      targets json; default install\targets.local.json,
                          falling back to install\targets.example.json
    WORKMODE_TOOLKIT      _toolkit folder; default ..\_toolkit next to this repo
    WORKMODE_NODE         node.exe; default: node on PATH
    WORKMODE_PYTHON       workbench venv python.exe; unset => python launchers skipped
    WORKMODE_MCP_SERVER   MCP server.py;           unset => MCP launchers/config skipped
    WORKMODE_ENGINE_PORT  default 8790
    WORKMODE_WORKBENCH    workbench project dir;  used for {{WORKBENCH}} in skill docs
    WORKMODE_REA_HOME     workspace root dir;     used for {{REA_HOME}} in skill docs

.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File install\orca.ps1 -Check

.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File install\orca.ps1 -Roles lead,reviewer
#>
param(
  [string]$OrcaHome = $(if ($env:ORCA_HOME) { $env:ORCA_HOME } else { Join-Path $env:USERPROFILE ".orca" }),
  [string]$Targets = $(if ($env:WORKMODE_TARGETS) { $env:WORKMODE_TARGETS } else { "" }),
  [string[]]$Roles = @(),
  [string]$Toolkit = $(if ($env:WORKMODE_TOOLKIT) { $env:WORKMODE_TOOLKIT } else { "" }),
  [string]$NodeExe = $(if ($env:WORKMODE_NODE) { $env:WORKMODE_NODE } else { "" }),
  [string]$PythonExe = $(if ($env:WORKMODE_PYTHON) { $env:WORKMODE_PYTHON } else { "" }),
  [string]$McpServer = $(if ($env:WORKMODE_MCP_SERVER) { $env:WORKMODE_MCP_SERVER } else { "" }),
  [int]$EnginePort = $(if ($env:WORKMODE_ENGINE_PORT) { [int]$env:WORKMODE_ENGINE_PORT } else { 8790 }),
  [string]$Workbench = $(if ($env:WORKMODE_WORKBENCH) { $env:WORKMODE_WORKBENCH } else { "" }),
  [string]$ReaHome = $(if ($env:WORKMODE_REA_HOME) { $env:WORKMODE_REA_HOME } else { "" }),
  [switch]$Check,
  [switch]$NoSkills,
  [switch]$NoLaunchers,
  [switch]$NoMcp,
  [switch]$NoMemory
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "_common.ps1")

$Root    = Get-WorkmodeRoot
$Version = Get-WorkmodeVersion $Root
$Commit  = Get-WorkmodeCommit $Root
if (-not $Commit) { $Commit = "uncommitted" }
$Stamp   = Get-Date -Format "yyyyMMdd_HHmmss"
$wf      = Read-JsonFile (Join-Path $Root "install\workmode.json")
$allRoles = @($wf.roles.PSObject.Properties | ForEach-Object { $_.Name })

# --- resolve toolkit / node -------------------------------------------------
if (-not $Toolkit) {
  foreach ($candidate in @(
    (Join-Path $Root "toolkit"),
    (Join-Path (Split-Path -Parent $Root) "_toolkit")
  )) {
    if (Test-Path -LiteralPath (Join-Path $candidate "tools\engine.mjs")) { $Toolkit = $candidate; break }
  }
}
if (-not $Toolkit -or -not (Test-Path -LiteralPath $Toolkit)) {
  throw "Cannot locate toolkit. Set WORKMODE_TOOLKIT (or pass -Toolkit) to the toolkit folder."
}
if (-not $NodeExe) {
  $nodeCmd = Get-Command node -ErrorAction SilentlyContinue
  if ($nodeCmd) { $NodeExe = $nodeCmd.Source }
}

# --- resolve targets ---------------------------------------------------------
$targetsPath = $Targets
if (-not $targetsPath) {
  $localTargets = Join-Path $Root "install\targets.local.json"
  if (Test-Path -LiteralPath $localTargets) { $targetsPath = $localTargets }
  else { $targetsPath = Join-Path $Root "install\targets.example.json" }
}
if (-not (Test-Path -LiteralPath $targetsPath)) { throw "targets file not found: $targetsPath" }
$targetsDoc = Read-JsonFile $targetsPath
# NB: do not reuse the name $Targets here - typed param variables coerce later assignments.
$orcaMap = Get-Prop $targetsDoc "orca"
if ($null -eq $orcaMap) { throw "targets file has no 'orca' mapping: $targetsPath" }

if ($Roles.Count -gt 0) {
  foreach ($r in $Roles) {
    if ($allRoles -notcontains $r) { throw "unknown role '$r' (known: $($allRoles -join ', '))" }
  }
  $selected = @($Roles)
} else {
  $selected = @($allRoles)
}

Write-Host ("audit-workmode {0} ({1}) - orca installer - {2}" -f $Version, $Commit, $(if ($Check) { "CHECK (no files written)" } else { "INSTALL" }))
Write-Host ("  repo       : {0}" -f $Root)
Write-Host ("  orca home  : {0}" -f $OrcaHome)
Write-Host ("  targets    : {0}" -f $targetsPath)
Write-Host ("  toolkit    : {0}" -f $Toolkit)
Write-Host ("  node       : {0}" -f $(if ($NodeExe) { $NodeExe } else { "(not found - node launchers skipped)" }))
Write-Host ("  python     : {0}" -f $(if ($PythonExe) { $PythonExe } else { "(not set - python launchers skipped)" }))
Write-Host ("  mcp server : {0}" -f $(if ($McpServer) { $McpServer } else { "(not set - mcp launchers/config skipped)" }))
Write-Host ("  workbench  : {0}" -f $(if ($Workbench) { $Workbench } else { "(not set - {{WORKBENCH}} stays unrendered in skills)" }))
Write-Host ("  rea home   : {0}" -f $(if ($ReaHome) { $ReaHome } else { "(not set - {{REA_HOME}} stays unrendered in skills)" }))
Write-Host ""

# Placeholders each launcher template needs. Unknown templates default to no requirements.
$launcherNeeds = @{
  "engine"        = @("{{TOOLKIT}}", "{{NODE}}")
  "gates"         = @("{{TOOLKIT}}", "{{NODE}}")
  "spine"         = @("{{TOOLKIT}}", "{{NODE}}")
  "orca-worker"   = @("{{TOOLKIT}}", "{{NODE}}")
  "engine-up"     = @("{{TOOLKIT}}")
  "wb"            = @("{{PYTHON}}")
  "ocr"           = @("{{TOOLKIT}}", "{{PYTHON}}")
  "xlsx-fp"       = @("{{TOOLKIT}}", "{{PYTHON}}")
  "tb"            = @("{{TOOLKIT}}", "{{PYTHON}}")
  "a4wp"          = @("{{TOOLKIT}}", "{{PYTHON}}")
  "mcp-doctor"    = @("{{PYTHON}}", "{{MCP_SERVER}}")
  "mcp-workbench" = @("{{PYTHON}}", "{{MCP_SERVER}}")
  "audit"         = @("{{PYTHON}}")
  "knowledge"     = @("{{PYTHON}}")
  "audit-worker"  = @("{{NODE}}")
}
$tmplDir = Join-Path $Root "toolkit\bin"
$templates = @(Get-ChildItem -LiteralPath $tmplDir -Filter "*.cmd.tmpl" -File | Sort-Object Name)
$mcpTemplatePath = Join-Path $Root "mcp\rea-workbench.template.json"

$total = [ordered]@{
  bots              = 0
  soul_updated      = 0
  skills_installed  = 0
  skills_pending    = 0
  launchers_written = 0
  launchers_skipped = 0
  mcp_updated       = 0
  memory_seeded     = 0
  memory_kept       = 0
  warnings          = 0
  placeholder_warn  = 0
}

function Test-TextHasRealContent {
  param([string]$Path)
  if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { return $false }
  $fi = Get-Item -LiteralPath $Path -Force
  if ($fi.Length -le 0) { return $false }
  try { $txt = Read-TextFile $Path } catch { return $true }
  foreach ($line in ($txt -split "`r?`n")) {
    $s = $line.Trim()
    if (-not $s) { continue }
    if ($s.StartsWith("#")) { continue }
    if ($s -match '^One line per fact, newest first\. Longer notes go in memory/<topic>\.md\.$') { continue }
    return $true
  }
  return $false
}

function Test-BotHasMemory {
  param([string]$BotHome)
  if (Test-TextHasRealContent (Join-Path $BotHome "MEMORY.md")) { return $true }
  $md = Join-Path $BotHome "memory"
  if (Test-Path -LiteralPath $md -PathType Container) {
    foreach ($f in @(Get-ChildItem -LiteralPath $md -Recurse -File -Force -ErrorAction SilentlyContinue)) {
      if ($f.Length -le 0) { continue }
      try { $t = Read-TextFile $f.FullName } catch { return $true }
      if (($t -replace '\s', '').Length -gt 0) { return $true }
    }
  }
  return $false
}

foreach ($role in $selected) {
  $botId = [string](Get-Prop $orcaMap $role)
  if (-not $botId) {
    Write-Host ("[{0}] skipped: role not mapped in targets" -f $role)
    $total.warnings++
    continue
  }
  $botHome = Join-Path (Join-Path $OrcaHome "bots") $botId
  $roleDef = $wf.roles.PSObject.Properties[$role].Value
  $roleTitle = [string](Get-Prop $roleDef "title")
  Write-Host ("=== {0} ({1}) -> {2} ===" -f $role, $roleTitle, $botId)

  if (-not (Test-Path -LiteralPath $botHome)) {
    Write-Host ("  ! bot home not found: {0}" -f $botHome)
    Write-Host "    (create the bot in Orca first; nothing installed for this role)"
    $total.warnings++
    continue
  }
  if ($role -in @('planner','delivery','engagement')) {
    $identityPath = Join-Path $botHome "bot.json"
    if (!(Test-Path -LiteralPath $identityPath) -or
        (Get-Prop (Read-JsonFile $identityPath) "name") -ne $roleTitle) {
      throw "Bot identity does not match role $role, check targets.local.json"
    }
  }
  $total.bots++

  $map = New-PlaceholderMap -Toolkit $Toolkit -NodeExe $NodeExe -PythonExe $PythonExe `
    -McpServer $McpServer -BotHome $botHome -EnginePort ([string]$EnginePort) `
    -Workbench $Workbench -ReaHome $ReaHome

  # ---------- 1. role prompt ----------
  $soulRel = [string](Get-Prop $roleDef "soul")
  $soulSrc = Join-Path $Root ($soulRel -replace "/", "\")
  if (-not (Test-Path -LiteralPath $soulSrc)) { throw "missing role prompt: $soulSrc" }
  $map["{{REPO}}"] = $Root
  $soulText = Read-TextFile $soulSrc
  $soulText = Resolve-Placeholders ($soulText.TrimEnd() + "`n`n" + (Read-TextFile (Join-Path $Root "roles\spec11.md"))) $map
  $localNav = Get-Prop $targetsDoc "navigation"
  if ($null -ne $localNav) {
    $page = [string](Get-Prop $localNav $role)
    if ($page -match '^https://[A-Za-z0-9-]+\.feishu\.cn/wiki/[A-Za-z0-9]+$') {
      $soulText = $soulText.TrimEnd() + "`n`nWiki " + $page + "`n"
    }
  }
  $soulDst  = Join-Path $botHome "SOUL.md"
  if (Test-FileText $soulDst $soulText $script:WorkmodeUtf8NoBom) {
    Write-Host "  = SOUL.md unchanged"
  } else {
    if (Test-Path -LiteralPath $soulDst) {
      if (-not $Check) { Copy-Item -LiteralPath $soulDst -Destination ("$soulDst.bak-$Stamp") -Force }
      Write-Host ("  ~ SOUL.md updated (backup: SOUL.md.bak-{0})" -f $Stamp)
    } else {
      Write-Host "  + SOUL.md"
    }
    if (-not $Check) { Write-Utf8File $soulDst $soulText }
    $total.soul_updated++
  }

  # ---------- 2. skills ----------
  $installed = @()
  $pending   = @()
  if (-not $NoSkills) {
    $skillsDir = Join-Path $botHome "skills"
    if (-not (Test-Path -LiteralPath $skillsDir)) {
      if (-not $Check) { New-Item -ItemType Directory -Force -Path $skillsDir | Out-Null }
    }
    foreach ($sid in @(Get-Prop $roleDef "skills")) {
      $skillSrc = Join-Path (Join-Path $Root "skills") $sid
      if (-not (Test-Path -LiteralPath (Join-Path $skillSrc "SKILL.md"))) {
        $pending += $sid
        continue
      }
      $skillDst = Join-Path $skillsDir $sid
      if (-not $Check) {
        Remove-SafeItem $skillDst
        $unresolved = @(Copy-SkillTree -Source $skillSrc -Dest $skillDst -Map $map)
        if ($unresolved.Count -gt 0) {
          $total.placeholder_warn++
          Write-Host ("  ! skills\{0}: unresolved placeholders {1}" -f $sid, ($unresolved -join ", "))
        }
      }
      $installed += $sid
      Write-Host ("  + skills\{0}" -f $sid)
    }
    $total.skills_installed += $installed.Count
    $total.skills_pending   += $pending.Count
    if ($pending.Count -gt 0) {
      Write-Host ("  . skills pending import (not in repo yet): {0}" -f ($pending -join ", "))
    }

    # one junction per folder: <bot home>\.agents\skills -> ..\skills, same for .claude
    foreach ($linkRel in @(".agents\skills", ".claude\skills")) {
      $linkPath = Join-Path $botHome $linkRel
      $existing = Get-Item -LiteralPath $linkPath -Force -ErrorAction SilentlyContinue
      if ($null -ne $existing) {
        if (Test-IsReparsePoint $linkPath) { continue }
        if (-not $Check) { Ensure-FolderLink $linkPath $skillsDir }
        Write-Host ("  ~ {0} replaced by junction -> skills" -f $linkRel)
      } else {
        if (-not $Check) { Ensure-FolderLink $linkPath $skillsDir }
        Write-Host ("  + {0} -> skills (junction)" -f $linkRel)
      }
    }
  }

  # ---------- 3. launcher wrappers ----------
  $launchersWritten = @()
  $binDir = Join-Path $botHome "bin"
  if (-not $NoLaunchers) {
    if (-not $Check -and -not (Test-Path -LiteralPath $binDir)) {
      New-Item -ItemType Directory -Force -Path $binDir | Out-Null
    }
    foreach ($t in $templates) {
      $name = $t.Name -replace '\.cmd\.tmpl$', ''
      $needs = @()
      if ($launcherNeeds.ContainsKey($name)) { $needs = $launcherNeeds[$name] }
      $missing = @($needs | Where-Object { -not $map[$_] })
      if ($missing.Count -gt 0) {
        Write-Host ("  . bin\{0}.cmd skipped (needs {1})" -f $name, ($missing -join ", "))
        $total.launchers_skipped++
        continue
      }
      $text = Resolve-Placeholders (Read-TextFile $t.FullName) $map
      $text = ($text -replace "`r`n", "`n") -replace "`n", "`r`n"
      if (-not $text.EndsWith("`r`n")) { $text += "`r`n" }
      $dst = Join-Path $binDir ($name + ".cmd")
      if (Test-FileText $dst $text $script:WorkmodeAnsi) {
        $launchersWritten += $name
        continue
      }
      if (-not $Check) { Write-CmdFile $dst $text }
      Write-Host ("  + bin\{0}.cmd" -f $name)
      $launchersWritten += $name
      $total.launchers_written++
    }
  }

  # ---------- 4. MCP config (.orca\bot-tools.json, merged) ----------
  $mcpUpdated = $false
  if (-not $NoMcp) {
    $canMcp = (-not $NoLaunchers) -and $PythonExe -and $McpServer
    if (-not $canMcp) {
      Write-Host "  . .orca\bot-tools.json skipped (needs WORKMODE_PYTHON + WORKMODE_MCP_SERVER and launchers enabled)"
    } else {
      $desired = Read-JsonFile $mcpTemplatePath
      $newServer = @($desired.servers)[0]
      $newServer.name    = [string](Resolve-Placeholders ([string]$newServer.name) $map)
      $newServer.command = [string](Resolve-Placeholders ([string]$newServer.command) $map)
      $resolvedArgs = @()
      foreach ($a in @($newServer.args)) { $resolvedArgs += [string](Resolve-Placeholders ([string]$a) $map) }
      $newServer.args = $resolvedArgs

      $toolsPath = Join-Path (Join-Path $botHome ".orca") "bot-tools.json"
      $servers = New-Object System.Collections.ArrayList
      if (Test-Path -LiteralPath $toolsPath) {
        $existingTools = Read-JsonFile $toolsPath
        foreach ($s in @(Get-Prop $existingTools "servers")) {
          if ($null -ne $s) { [void]$servers.Add($s) }
        }
      }
      $replaced = $false
      for ($i = 0; $i -lt $servers.Count; $i++) {
        if ([string](Get-Prop $servers[$i] "name") -eq [string]$newServer.name) {
          $servers[$i] = $newServer
          $replaced = $true
          break
        }
      }
      if (-not $replaced) { [void]$servers.Add($newServer) }

      $outObj = [ordered]@{ servers = @($servers.ToArray()) }
      $outText = (($outObj | ConvertTo-Json -Depth 8) -replace "`r`n", "`n") + "`n"
      if (Test-FileText $toolsPath $outText $script:WorkmodeUtf8NoBom) {
        Write-Host "  = .orca\bot-tools.json unchanged"
      } else {
        if ((Test-Path -LiteralPath $toolsPath) -and -not $Check) {
          Copy-Item -LiteralPath $toolsPath -Destination ("$toolsPath.bak-$Stamp") -Force
        }
        if (-not $Check) { Write-Utf8File $toolsPath $outText }
        $mcpUpdated = $true
        $total.mcp_updated++
        Write-Host ("  {0} .orca\bot-tools.json (rea-workbench -> {1})" -f $(if ($Check) { "~" } else { "+" }), $newServer.command)
      }
    }
  }

  # ---------- 5. role memory seed (only when bot memory is empty) ----------
  $memorySeedFiles = @()
  $memoryState = "none"
  if ($NoMemory) {
    $memoryState = "disabled"
    Write-Host "  . memory seed skipped (-NoMemory)"
  } else {
    $seedDir = Join-Path $Root (Join-Path "memory\roles" $role)
    if (-not (Test-Path -LiteralPath $seedDir -PathType Container)) {
      $memoryState = "no_seed"
    } elseif (Test-BotHasMemory -BotHome $botHome) {
      $memoryState = "kept"
      $total.memory_kept++
      Write-Host "  = memory kept (existing MEMORY.md or memory\ has content; seed not applied)"
    } else {
      $seedFiles = @(Get-ChildItem -LiteralPath $seedDir -Recurse -File | Sort-Object FullName)
      if ($seedFiles.Count -eq 0) {
        $memoryState = "no_seed"
      } else {
        foreach ($sf in $seedFiles) {
          $rel = $sf.FullName.Substring($seedDir.Length).TrimStart([char[]]@('\', '/'))
          if ($rel -ieq "MEMORY.md") {
            $dst = Join-Path $botHome "MEMORY.md"
            $label = "MEMORY.md"
          } else {
            $dst = Join-Path (Join-Path $botHome "memory") ($rel -replace '/', '\')
            $label = "memory\" + ($rel -replace '/', '\')
          }
          $memorySeedFiles += $label
          if (-not $Check) {
            $parent = Split-Path -Parent $dst
            if (-not (Test-Path -LiteralPath $parent)) { New-Item -ItemType Directory -Force -Path $parent | Out-Null }
            if (Test-Path -LiteralPath $dst) {
              Copy-Item -LiteralPath $dst -Destination ("$dst.bak-$Stamp") -Force
            }
            Copy-Item -LiteralPath $sf.FullName -Destination $dst -Force
          }
          Write-Host ("  + {0} (seed)" -f $label)
        }
        $memoryState = "seeded"
        $total.memory_seeded++
      }
    }
  }

  # ---------- 6. install record ----------
  $record = [ordered]@{
    schema           = "audit-workmode.installed@1"
    workmode_version = $Version
    workmode_commit  = $Commit
    installed_at     = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")
    installed_by     = "install/orca.ps1"
    role             = $role
    role_title       = $roleTitle
    bot_id           = $botId
    skills_installed = @($installed)
    skills_pending   = @($pending)
    launchers        = @($launchersWritten)
    mcp_updated      = $mcpUpdated
    memory_seed      = $memoryState
    memory_seed_files = @($memorySeedFiles)
  }
  $recordPath = Join-Path (Join-Path $botHome ".orca") "workmode-installed.json"
  if (-not $Check) {
    Write-Utf8File $recordPath ((($record | ConvertTo-Json -Depth 6) -replace "`r`n", "`n") + "`n")
    Write-Host ("  + .orca\workmode-installed.json (workmode {0})" -f $Version)
  } else {
    Write-Host ("  . would write .orca\workmode-installed.json (workmode {0})" -f $Version)
  }
  Write-Host ""
}

Write-Host ("done. bots={0} soul_updated={1} skills_installed={2} skills_pending={3} launchers_written={4} launchers_skipped={5} mcp_updated={6} memory_seeded={7} memory_kept={8} warnings={9} placeholder_warnings={10}" -f `
  $total.bots, $total.soul_updated, $total.skills_installed, $total.skills_pending, `
  $total.launchers_written, $total.launchers_skipped, $total.mcp_updated, $total.memory_seeded, $total.memory_kept, $total.warnings, $total.placeholder_warn)
if ($Check) { Write-Host "dry run only: nothing was written." }
