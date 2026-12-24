<#
.SYNOPSIS
  audit-workmode installer for DSH.

.DESCRIPTION
  DSH has no per-bot home like Orca, so this draft installs:

    * role prompts  -> <DshHome>\workmode\roles\<role>\SOUL.md
    * repo skills   -> <SkillsDir>\<skill-id>\          (only skills present in this repo)
    * install record-> <DshHome>\workmode\INSTALLED.json

  It intentionally does NOT edit DSH cordis/profile/preset yml files and does
  NOT register MCP servers: those formats belong to the DSH host and differ
  across versions. Reference the installed files from your preset instead.

  Existing normal folders in <SkillsDir> are backed up to
  <DshHome>\workmode\backup-<timestamp>\skills\ before being replaced; existing
  junctions/symlinks are never followed or removed silently (skipped instead).

  Environment variables (all optional, explicit parameters win):
    DSH_HOME            default %USERPROFILE%\.dsh
    DSH_SKILLS_DIR      default %USERPROFILE%\.agents\skills
    WORKMODE_TOOLKIT   _toolkit folder; default ..\_toolkit next to this repo
    WORKMODE_WORKBENCH workbench project dir;  used for {{WORKBENCH}} in skill docs
    WORKMODE_REA_HOME  workspace root dir;     used for {{REA_HOME}} in skill docs
    WORKMODE_PYTHON    workbench venv python;  used for {{PYTHON}} in skill docs (optional)

.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File install\dsh.ps1 -Check
#>
param(
  [string]$DshHome = $(if ($env:DSH_HOME) { $env:DSH_HOME } else { Join-Path $env:USERPROFILE ".dsh" }),
  [string]$SkillsDir = $(if ($env:DSH_SKILLS_DIR) { $env:DSH_SKILLS_DIR } else { Join-Path $env:USERPROFILE ".agents\skills" }),
  [string]$Toolkit = $(if ($env:WORKMODE_TOOLKIT) { $env:WORKMODE_TOOLKIT } else { "" }),
  [string]$Workbench = $(if ($env:WORKMODE_WORKBENCH) { $env:WORKMODE_WORKBENCH } else { "" }),
  [string]$ReaHome = $(if ($env:WORKMODE_REA_HOME) { $env:WORKMODE_REA_HOME } else { "" }),
  [string]$PythonExe = $(if ($env:WORKMODE_PYTHON) { $env:WORKMODE_PYTHON } else { "" }),
  [switch]$Check,
  [switch]$NoSkills
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "_common.ps1")

$Root    = Get-WorkmodeRoot
$Version = Get-WorkmodeVersion $Root
$Commit  = Get-WorkmodeCommit $Root
if (-not $Commit) { $Commit = "uncommitted" }
$Stamp   = Get-Date -Format "yyyyMMdd_HHmmss"
$wf      = Read-JsonFile (Join-Path $Root "install\workmode.json")
$roles   = @($wf.roles.PSObject.Properties | ForEach-Object { $_.Name })
$port    = $(if ($env:WORKMODE_ENGINE_PORT) { $env:WORKMODE_ENGINE_PORT } else { "8790" })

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

# {{BOT_HOME}}\skills\... in skill docs resolves when SkillsDir itself is a folder named "skills".
$botHomeForMap = ""
if ((Split-Path -Leaf $SkillsDir) -eq "skills") { $botHomeForMap = Split-Path -Parent $SkillsDir }
$map = New-PlaceholderMap -Toolkit $Toolkit -NodeExe "" -PythonExe $PythonExe -McpServer "" -BotHome $botHomeForMap -EnginePort $port -Workbench $Workbench -ReaHome $ReaHome
$workmodeDir = Join-Path $DshHome "workmode"
$rolesOut    = Join-Path $workmodeDir "roles"

Write-Host ("audit-workmode {0} ({1}) - dsh installer - {2}" -f $Version, $Commit, $(if ($Check) { "CHECK (no files written)" } else { "INSTALL" }))
Write-Host ("  repo       : {0}" -f $Root)
Write-Host ("  dsh home   : {0}" -f $DshHome)
Write-Host ("  skills dir : {0}" -f $SkillsDir)
Write-Host ("  toolkit    : {0}" -f $Toolkit)
Write-Host ""

# ---------- 1. role prompts ----------
$rolesChanged = @()
foreach ($role in $roles) {
  $roleDef = $wf.roles.PSObject.Properties[$role].Value
  $soulRel = [string](Get-Prop $roleDef "soul")
  $soulSrc = Join-Path $Root ($soulRel -replace "/", "\")
  if (-not (Test-Path -LiteralPath $soulSrc)) { throw "missing role prompt: $soulSrc" }
  $soulText = Resolve-Placeholders (Read-TextFile $soulSrc) $map
  $dst = Join-Path (Join-Path $rolesOut $role) "SOUL.md"
  if (Test-FileText $dst $soulText $script:WorkmodeUtf8NoBom) {
    Write-Host ("  = roles\{0}\SOUL.md unchanged" -f $role)
    continue
  }
  if (Test-Path -LiteralPath $dst) {
    if (-not $Check) { Copy-Item -LiteralPath $dst -Destination ("$dst.bak-$Stamp") -Force }
    Write-Host ("  ~ roles\{0}\SOUL.md updated (backup: SOUL.md.bak-{1})" -f $role, $Stamp)
  } else {
    Write-Host ("  + roles\{0}\SOUL.md" -f $role)
  }
  if (-not $Check) { Write-Utf8File $dst $soulText }
  $rolesChanged += $role
}

# ---------- 2. skills (union of all roles, repo-present only) ----------
$installedSkills = @()
$pendingSkills   = @()
$skippedLinks    = @()
$placeholderWarnings = @()
if (-not $NoSkills) {
  $candidates = @()
  foreach ($role in $roles) {
    $roleDef = $wf.roles.PSObject.Properties[$role].Value
    foreach ($sid in @(Get-Prop $roleDef "skills")) {
      if ($candidates -notcontains $sid) { $candidates += $sid }
    }
  }
  $candidates = @($candidates | Sort-Object)
  $skillsDirExists = Test-Path -LiteralPath $SkillsDir
  if (-not $skillsDirExists -and -not $Check) {
    New-Item -ItemType Directory -Force -Path $SkillsDir | Out-Null
  }
  foreach ($sid in $candidates) {
    $skillSrc = Join-Path (Join-Path $Root "skills") $sid
    if (-not (Test-Path -LiteralPath (Join-Path $skillSrc "SKILL.md"))) {
      $pendingSkills += $sid
      continue
    }
    $dst = Join-Path $SkillsDir $sid
    $existing = Get-Item -LiteralPath $dst -Force -ErrorAction SilentlyContinue
    if ($null -ne $existing) {
      if (Test-IsReparsePoint $dst) {
        Write-Host ("  ! {0}: existing entry is a junction/symlink - skipped (remove it manually first)" -f $dst)
        $skippedLinks += $sid
        continue
      }
      if (-not $Check) {
        $backupDir = Join-Path (Join-Path (Join-Path $workmodeDir ("backup-" + $Stamp)) "skills") $sid
        New-Item -ItemType Directory -Force -Path (Split-Path -Parent $backupDir) | Out-Null
        Copy-Item -LiteralPath $dst -Destination $backupDir -Recurse -Force
        Remove-SafeItem $dst
      }
    }
    if (-not $Check) {
      $unresolved = @(Copy-SkillTree -Source $skillSrc -Dest $dst -Map $map)
      if ($unresolved.Count -gt 0) {
        foreach ($u in $unresolved) { if ($placeholderWarnings -notcontains $u) { $placeholderWarnings += $u } }
        Write-Host ("  ! {0}: unresolved placeholders {1}" -f $sid, ($unresolved -join ", "))
      }
    }
    $installedSkills += $sid
    Write-Host ("  + {0}\{1}" -f $SkillsDir, $sid)
  }
  if ($pendingSkills.Count -gt 0) {
    Write-Host ("  . skills pending import (not in repo yet): {0}" -f ($pendingSkills -join ", "))
  }
}

# ---------- 3. install record ----------
$record = [ordered]@{
  schema           = "audit-workmode.installed@1"
  workmode_version = $Version
  workmode_commit  = $Commit
  installed_at     = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")
  installed_by     = "install/dsh.ps1"
  dsh_home         = $DshHome
  skills_dir       = $SkillsDir
  roles            = @($roles)
  roles_updated    = @($rolesChanged)
  skills_installed = @($installedSkills)
  skills_pending   = @($pendingSkills)
  skills_skipped   = @($skippedLinks)
  placeholder_warnings = @($placeholderWarnings)
  note             = "DSH cordis/profile/preset yml and MCP registration are not edited by this draft."
}
$recordPath = Join-Path $workmodeDir "INSTALLED.json"
if (-not $Check) {
  Write-Utf8File $recordPath ((($record | ConvertTo-Json -Depth 6) -replace "`r`n", "`n") + "`n")
  Write-Host ("  + {0}" -f $recordPath)
} else {
  Write-Host ("  . would write {0}" -f $recordPath)
}

Write-Host ""
Write-Host ("done. roles={0} roles_updated={1} skills_installed={2} skills_pending={3} skills_skipped={4} placeholder_warnings={5}" -f `
  $roles.Count, $rolesChanged.Count, $installedSkills.Count, $pendingSkills.Count, $skippedLinks.Count, $placeholderWarnings.Count)
Write-Host "note: DSH MCP registration is not automated; see docs\onboarding.md."
if ($Check) { Write-Host "dry run only: nothing was written." }
