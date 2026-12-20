# update.ps1 - audit-workmode updater (ASCII-only: PowerShell 5.1 reads BOM-less .ps1 as ANSI).
#
# One command for a maintainer or a colleague's machine:
#   1. loads install\env.local.ps1 (machine-local paths, git-ignored) if present
#   2. pulls the current branch fast-forward only (when it tracks an upstream)
#   3. runs install\orca.ps1 (-Check is passed through; roles are passed through)
#
# It never commits, never stashes, and refuses to pull over uncommitted changes.
#
# Usage:
#   powershell -NoProfile -ExecutionPolicy Bypass -File install\update.ps1 -Check
#   powershell -NoProfile -ExecutionPolicy Bypass -File install\update.ps1
#   powershell -NoProfile -ExecutionPolicy Bypass -File install\update.ps1 -Roles lead
#   powershell -NoProfile -ExecutionPolicy Bypass -File install\update.ps1 -NoPull
param(
  [switch]$Check,
  [string[]]$Roles = @(),
  [switch]$NoPull
)
$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "_common.ps1")

$Root = Get-WorkmodeRoot
$envLocal = Join-Path $PSScriptRoot "env.local.ps1"
if (Test-Path -LiteralPath $envLocal) {
  . $envLocal
} else {
  Write-Host ("! {0} not found - copy env.example.ps1 to env.local.ps1 and set this machine's paths." -f $envLocal)
}

Push-Location $Root
try {
  $beforeVer = Get-WorkmodeVersion $Root
  $beforeSha = Get-WorkmodeCommit $Root
  Write-Host ("audit-workmode updater - {0}" -f $(if ($Check) { "CHECK (no pull, no files written)" } else { "UPDATE" }))
  Write-Host ("  repo    : {0}" -f $Root)
  Write-Host ("  version : {0} ({1})" -f $beforeVer, $(if ($beforeSha) { $beforeSha } else { "no-git" }))

  & git rev-parse --is-inside-work-tree 2>$null | Out-Null
  if ($LASTEXITCODE -ne 0) { throw ("not a git checkout: {0}" -f $Root) }

  $branch = ([string](& git rev-parse --abbrev-ref HEAD 2>$null)).Trim()
  $dirty = @(& git status --porcelain 2>$null | Where-Object { $_ -and ([string]$_).Trim() -ne "" })
  $upstream = ""
  $up = @(& git rev-parse --abbrev-ref --symbolic-full-name "@{u}" 2>$null)
  if ($LASTEXITCODE -eq 0 -and $up.Count -gt 0) { $upstream = ([string]$up[0]).Trim() }
  Write-Host ("  branch  : {0}{1}" -f $branch, $(if ($upstream) { " -> " + $upstream } else { " (no upstream)" }))
  if ($dirty.Count -gt 0) {
    Write-Host ("  ! uncommitted changes: {0} file(s)" -f $dirty.Count)
    $dirty | Select-Object -First 10 | ForEach-Object { Write-Host ("      {0}" -f $_) }
  }

  $behind = -1
  $ahead = -1
  $fetched = $false
  if ($upstream) {
    if (-not $Check -and -not $NoPull) {
      $prevEap = $ErrorActionPreference
      $ErrorActionPreference = "Continue"
      & git fetch --quiet 2>$null
      $fetchCode = $LASTEXITCODE
      $ErrorActionPreference = $prevEap
      $fetched = ($fetchCode -eq 0)
      if (-not $fetched) { Write-Host "  ! git fetch failed (offline?); counts below are from the last fetch" }
    }
    $b = & git rev-list --count ("HEAD.." + $upstream) 2>$null
    $a = & git rev-list --count ($upstream + "..HEAD") 2>$null
    if ($LASTEXITCODE -eq 0) { $behind = [int]([string]$b).Trim(); $ahead = [int]([string]$a).Trim() }
    Write-Host ("  vs upstream ({0}): behind {1}, ahead {2}" -f $(if ($fetched) { "fetched now" } else { "as of last fetch" }), $behind, $ahead)
  } else {
    Write-Host "  . no upstream tracked - pull skipped (install from this checkout only)"
  }

  # ---- pull ----------------------------------------------------------------
  if ($Check) {
    if ($upstream -and $behind -gt 0) {
      Write-Host ("  . would pull {0} commit(s) from {1}" -f $behind, $upstream)
    } elseif ($upstream) {
      Write-Host "  . no incoming commits known from the last fetch"
    }
  } elseif ($NoPull) {
    Write-Host ""
    Write-Host "pull skipped (-NoPull): installing from the current checkout."
  } elseif ($upstream -and (-not $fetched)) {
    Write-Host ""
    Write-Host "pull skipped (git fetch failed - offline or remote unreachable): installing the current checkout."
  } elseif ($upstream -and $behind -le 0) {
    Write-Host ""
    Write-Host "already up to date with upstream: installing."
  } elseif ($upstream) {
    if ($dirty.Count -gt 0) {
      throw "uncommitted changes present; commit or discard them first (or pass -NoPull to install as-is)."
    }
    Write-Host ""
    Write-Host "pulling (fast-forward only) ..."
    # git writes progress to stderr; relax Stop around the redirected call.
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    & git pull --ff-only 2>&1 | ForEach-Object { Write-Host ("  {0}" -f $_) }
    $pullCode = $LASTEXITCODE
    $ErrorActionPreference = $prevEap
    if ($pullCode -ne 0) {
      throw "git pull --ff-only failed (local commits or conflicts?); resolve the branch first (README section 7), or pass -NoPull to install the current checkout."
    }
    $afterVer = Get-WorkmodeVersion $Root
    $afterSha = Get-WorkmodeCommit $Root
    Write-Host ("  now at workmode {0} ({1})" -f $afterVer, $afterSha)
  }

  # ---- installer -----------------------------------------------------------
  Write-Host ""
  $orca = Join-Path $PSScriptRoot "orca.ps1"
  $psArgs = @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", $orca)
  if ($Check) { $psArgs += "-Check" }
  if ($Roles.Count -gt 0) { $psArgs += @("-Roles", ($Roles -join ",")) }
  & powershell @psArgs
  if ($LASTEXITCODE -ne 0) { throw ("installer failed with exit code {0}" -f $LASTEXITCODE) }

  Write-Host ""
  if ($Check) {
    Write-Host "check only: nothing was pulled or written. Run again without -Check to update."
  } else {
    $endVer = Get-WorkmodeVersion $Root
    $endSha = Get-WorkmodeCommit $Root
    Write-Host ("updated: workmode {0} ({1}) -> {2} ({3})." -f $beforeVer, $beforeSha, $endVer, $endSha)
    Write-Host "colleagues run the same command on their machines; new projects record this version."
  }
} finally {
  Pop-Location
}
