# status.ps1 - audit-workmode status (ASCII-only: PowerShell 5.1 reads BOM-less .ps1 as ANSI).
#
# Read-only. Compares every mapped bot's .orca\workmode-installed.json with the
# repo VERSION and HEAD commit, so you know who is behind before sending an
# "please update" notice. Run it from the repo checkout.
#
# States: CURRENT (version + commit match) / STALE / NOT-INSTALLED / NO-BOT / UNMAPPED
#
# Usage:
#   powershell -NoProfile -ExecutionPolicy Bypass -File install\status.ps1
param()
$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "_common.ps1")

$Root = Get-WorkmodeRoot
$envLocal = Join-Path $PSScriptRoot "env.local.ps1"
if (Test-Path -LiteralPath $envLocal) { . $envLocal }

$orcaHome = if ($env:ORCA_HOME) { $env:ORCA_HOME } else { Join-Path $env:USERPROFILE ".orca" }
$repoVer = Get-WorkmodeVersion $Root
$repoSha = Get-WorkmodeCommit $Root
if (-not $repoSha) { $repoSha = "uncommitted" }

$wf = Read-JsonFile (Join-Path $Root "install\workmode.json")
$targetsPath = if ($env:WORKMODE_TARGETS) { $env:WORKMODE_TARGETS } else {
  $lt = Join-Path $Root "install\targets.local.json"
  if (Test-Path -LiteralPath $lt) { $lt } else { Join-Path $Root "install\targets.example.json" }
}
$targets = Read-JsonFile $targetsPath
$orcaMap = Get-Prop $targets "orca"

Write-Host ("audit-workmode status - repo workmode {0} ({1})" -f $repoVer, $repoSha)
Write-Host ("  orca home : {0}" -f $orcaHome)
Write-Host ("  targets   : {0}" -f $targetsPath)
Write-Host ""

$cur = 0; $stale = 0; $missing = 0
foreach ($p in $wf.roles.PSObject.Properties) {
  $role = [string]$p.Name
  $botId = [string](Get-Prop $orcaMap $role)
  $instVer = "-"
  $instSha = "-"
  $instAt  = "-"
  $state = "UNMAPPED"
  if ($botId) {
    $botHome = Join-Path (Join-Path $orcaHome "bots") $botId
    if (-not (Test-Path -LiteralPath $botHome)) {
      $state = "NO-BOT"
      $missing++
    } else {
      $recPath = Join-Path (Join-Path $botHome ".orca") "workmode-installed.json"
      if (-not (Test-Path -LiteralPath $recPath)) {
        $state = "NOT-INSTALLED"
        $missing++
      } else {
        $rec = Read-JsonFile $recPath
        $instVer = [string](Get-Prop $rec "workmode_version")
        $instSha = [string](Get-Prop $rec "workmode_commit")
        $instAt  = [string](Get-Prop $rec "installed_at")
        if ($instVer -eq $repoVer -and $instSha -eq $repoSha) { $state = "CURRENT"; $cur++ }
        else { $state = "STALE"; $stale++ }
      }
    }
  } else {
    $missing++
  }
  Write-Host ("{0,-10} {1,-8} installed {2} ({3}) {4}  ->  {5}" -f $role, $(if ($botId) { $botId } else { "-" }), $instVer, $instSha, $instAt, $state)
}

Write-Host ""
Write-Host ("summary: current={0} stale={1} not-installed/no-bot={2}" -f $cur, $stale, $missing)
if ($stale -gt 0 -or $missing -gt 0) {
  Write-Host "next: run install\update.ps1 on the machines that are behind (or ask their owners to)."
}
