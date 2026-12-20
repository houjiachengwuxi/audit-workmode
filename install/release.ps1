# release.ps1 - audit-workmode release (ASCII-only: PowerShell 5.1 reads BOM-less .ps1 as ANSI).
#
# What you do first (committed on main, working tree clean):
#   * VERSION holds the new x.y.z
#   * CHANGELOG.md has "## [x.y.z] - YYYY-MM-DD" and an empty [Unreleased] section
# Then this script verifies the release preconditions, creates the annotated tag
# vX.Y.Z and pushes main + the tag to origin (when origin exists).
#
# Refuses: dirty tree, branch other than main, existing tag, VERSION not greater
# than the newest v* tag, missing CHANGELOG section, non-empty [Unreleased].
#
# Usage:
#   powershell -NoProfile -ExecutionPolicy Bypass -File install\release.ps1 -Check
#   powershell -NoProfile -ExecutionPolicy Bypass -File install\release.ps1
#   powershell -NoProfile -ExecutionPolicy Bypass -File install\release.ps1 -NoPush
param(
  [switch]$Check,
  [switch]$NoPush
)
$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "_common.ps1")

$Root = Get-WorkmodeRoot
Push-Location $Root
try {
  $ver = (Get-WorkmodeVersion $Root).Trim()
  Write-Host ("audit-workmode release - {0}" -f $(if ($Check) { "CHECK (nothing tagged or pushed)" } else { "RELEASE" }))
  Write-Host ("  repo    : {0}" -f $Root)
  Write-Host ("  version : {0}" -f $ver)

  if ($ver -notmatch '^\d+\.\d+\.\d+$') { throw ("VERSION must be x.y.z, found '{0}'." -f $ver) }

  & git rev-parse --is-inside-work-tree 2>$null | Out-Null
  if ($LASTEXITCODE -ne 0) { throw ("not a git checkout: {0}" -f $Root) }

  $branch = ([string](& git rev-parse --abbrev-ref HEAD 2>$null)).Trim()
  if ($branch -ne "main") {
    throw ("releases are tagged on main; current branch is '{0}'. Switch to main (or run from the main checkout) and retry." -f $branch)
  }

  $dirty = @(& git status --porcelain 2>$null | Where-Object { $_ -and ([string]$_).Trim() -ne "" })
  if ($dirty.Count -gt 0) {
    $dirty | Select-Object -First 10 | ForEach-Object { Write-Host ("  ! {0}" -f $_) }
    throw ("working tree is not clean ({0} change(s)); commit VERSION and CHANGELOG first." -f $dirty.Count)
  }

  $tag = "v" + $ver
  $existing = @(& git tag --list $tag 2>$null | Where-Object { $_ -and ([string]$_).Trim() -ne "" })
  if ($existing.Count -gt 0) { throw ("tag {0} already exists - bump VERSION to the next version first." -f $tag) }

  $lastTag = ""
  $lt = @(& git describe --tags --abbrev=0 --match "v*" 2>$null)
  if ($LASTEXITCODE -eq 0 -and $lt.Count -gt 0) { $lastTag = ([string]$lt[0]).Trim() }
  if ($lastTag) {
    $lastVer = $lastTag.Substring(1)
    if ([version]$lastVer -ge [version]$ver) { throw ("VERSION {0} must be greater than the newest tag {1}." -f $ver, $lastTag) }
    Write-Host ("  previous: {0}" -f $lastTag)
  }

  # ---- CHANGELOG checks ----------------------------------------------------
  $chg = Read-TextFile (Join-Path $Root "CHANGELOG.md")
  if ($chg -notmatch ('(?m)^## \[' + [regex]::Escape($ver) + '\]')) {
    throw ("CHANGELOG.md has no '## [{0}]' section - add the entries under this version first." -f $ver)
  }
  $m = [regex]::Match($chg, '(?s)## \[Unreleased\](?<body>.*?)(?=\r?\n## \[|\z)')
  if ($m.Success -and $m.Groups["body"].Value.Trim() -ne "") {
    throw ("CHANGELOG [Unreleased] still has entries - move them under [{0}] before releasing." -f $ver)
  }

  # ---- remote / push plan --------------------------------------------------
  $origin = ""
  $ou = @(& git remote get-url origin 2>$null)
  if ($LASTEXITCODE -eq 0 -and $ou.Count -gt 0) { $origin = ([string]$ou[0]).Trim() }
  if ($origin) { Write-Host ("  remote  : origin = {0}" -f $origin) } else { Write-Host "  remote  : (no origin - tag will stay local)" }
  $willPush = ($origin -ne "") -and (-not $NoPush)

  $head = ([string](& git rev-parse --short HEAD 2>$null)).Trim()
  Write-Host ("  commit  : {0}" -f $head)
  if ($origin) {
    $aheadRaw = & git rev-list --count "origin/main..HEAD" 2>$null
    if ($LASTEXITCODE -eq 0) { Write-Host ("  vs origin/main (last fetch): ahead {0} commit(s)" -f ([string]$aheadRaw).Trim()) }
  }

  Write-Host ""
  Write-Host ("plan: git tag -a {0} -m ""workmode {1}""" -f $tag, $ver)
  if ($willPush) {
    Write-Host "      git push origin main"
    Write-Host ("      git push origin {0}" -f $tag)
  } elseif ($NoPush) {
    Write-Host "      (push skipped: -NoPush)"
  } else {
    Write-Host "      (push skipped: no origin remote configured)"
  }

  if ($Check) {
    Write-Host ""
    Write-Host "check only: nothing was tagged or pushed."
    return
  }

  # ---- tag and push --------------------------------------------------------
  & git tag -a $tag -m ("workmode {0}" -f $ver)
  if ($LASTEXITCODE -ne 0) { throw ("git tag {0} failed." -f $tag) }
  Write-Host ("tagged {0} at {1}." -f $tag, $head)

  if ($willPush) {
    # git writes progress to stderr; with ErrorActionPreference=Stop a redirected
    # stderr line would abort the script, so relax it around these two calls.
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    & git push origin main 2>&1 | ForEach-Object { Write-Host ("  {0}" -f $_) }
    $pushMain = $LASTEXITCODE
    $ErrorActionPreference = $prevEap
    if ($pushMain -ne 0) {
      throw ("git push origin main failed; tag {0} is kept locally. Push later: git push origin main ; git push origin {0}" -f $tag)
    }
    $ErrorActionPreference = "Continue"
    & git push origin $tag 2>&1 | ForEach-Object { Write-Host ("  {0}" -f $_) }
    $pushTag = $LASTEXITCODE
    $ErrorActionPreference = $prevEap
    if ($pushTag -ne 0) {
      throw ("git push origin {0} failed; the tag is local. Retry: git push origin {0}" -f $tag)
    }
    Write-Host ("pushed main and {0} to origin." -f $tag)
  }

  Write-Host ""
  Write-Host ("next: tell the team to run install\update.ps1 (workmode {0}); new projects record version {0} + commit {1}." -f $ver, $head)
} finally {
  Pop-Location
}
