# preflight.ps1 - audit-workmode pre-commit guard (ASCII-only on purpose:
# Windows PowerShell 5.1 reads BOM-less .ps1 files as ANSI).
#
# Scans *added* lines and changed file names of the staged diff (or the whole
# worktree diff against HEAD with -All) for the red lines in memory\policy.md
# section 3: client/entity names, e-mail addresses, secrets, machine absolute
# paths, and sensitive/binary files. Exit 0 = clean, 1 = blocked.
#
# Rules live in install\preflight.rules.json (UTF-8, editable). Local additions
# go to install\preflight.rules.local.json (git-ignored, same shape; rules and
# allow_files are appended):
#   { "rules": [ { "id": "clients", "note": "...", "patterns": ["..."] } ],
#     "allow_files": ["skills/foo/bar.md"] }
#
# Override once (only after reading every hit): git commit --no-verify
#
# Usage:
#   powershell -NoProfile -ExecutionPolicy Bypass -File install\preflight.ps1
#   powershell -NoProfile -ExecutionPolicy Bypass -File install\preflight.ps1 -All
param(
  [switch]$All,
  [string]$Rules = ""
)
$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "_common.ps1")

# git prints UTF-8; make sure it is decoded as UTF-8 before regex matching.
$utf8 = New-Object System.Text.UTF8Encoding($false)
try { $OutputEncoding = $utf8; [Console]::OutputEncoding = $utf8 } catch { }

function Add-RulesFromConfig {
  param($Cfg, $RuleSet, $AllowFiles, $Exts, $Exempt)
  foreach ($r in @(Get-Prop $Cfg "rules")) {
    if ($null -eq $r) { continue }
    $pats = @()
    foreach ($p in @(Get-Prop $r "patterns")) { if ($null -ne $p -and [string]$p -ne "") { $pats += [string]$p } }
    if ($pats.Count -eq 0) { continue }
    [void]$RuleSet.Add(@{ id = [string](Get-Prop $r "id"); note = [string](Get-Prop $r "note"); patterns = $pats })
  }
  foreach ($a in @(Get-Prop $Cfg "allow_files")) {
    if ($null -ne $a -and [string]$a -ne "") { [void]$AllowFiles.Add(([string]$a).Replace("\", "/").ToLowerInvariant()) }
  }
  foreach ($e in @(Get-Prop $Cfg "sensitive_extensions")) {
    if ($null -ne $e -and [string]$e -ne "") { [void]$Exts.Add(([string]$e).ToLowerInvariant()) }
  }
  $exmap = Get-Prop $Cfg "exempt_prefix_rules"
  if ($null -ne $exmap) {
    foreach ($prop in $exmap.PSObject.Properties) {
      $pfx = ([string]$prop.Name).Replace("\", "/").ToLowerInvariant()
      foreach ($rid in @($prop.Value)) {
        if ($null -ne $rid -and [string]$rid -ne "") { [void]$Exempt.Add(@{ prefix = $pfx; rule = [string]$rid }) }
      }
    }
  }
}
function Test-RuleExempt {
  param($Exempt, [string]$File, [string]$RuleId)
  foreach ($e in $Exempt) {
    if ($File.StartsWith($e.prefix) -and $e.rule -eq $RuleId) { return $true }
  }
  return $false
}

$Root = Get-WorkmodeRoot
Push-Location $Root
try {
  & git rev-parse --is-inside-work-tree 2>$null | Out-Null
  if ($LASTEXITCODE -ne 0) { throw ("not a git checkout: {0}" -f $Root) }

  $rulesPath = if ($Rules) { $Rules } else { Join-Path $Root "install\preflight.rules.json" }
  $cfg = Read-JsonFile $rulesPath

  $ruleSet    = New-Object System.Collections.ArrayList
  $allowFiles = New-Object System.Collections.ArrayList
  $exts       = New-Object System.Collections.ArrayList
  $exempt = New-Object System.Collections.ArrayList
  Add-RulesFromConfig -Cfg $cfg -RuleSet $ruleSet -AllowFiles $allowFiles -Exts $exts -Exempt $exempt

  $localPath = Join-Path $Root "install\preflight.rules.local.json"
  if (-not $Rules -and (Test-Path -LiteralPath $localPath)) {
    Add-RulesFromConfig -Cfg (Read-JsonFile $localPath) -RuleSet $ruleSet -AllowFiles $allowFiles -Exts $exts -Exempt $exempt
  }

  $diffArgs = if ($All) { @("diff", "HEAD") } else { @("diff", "--cached") }
  $diffLines = @(& git -c core.quotepath=false @diffArgs --unified=0 --no-color --no-ext-diff 2>$null)
  if (@($diffLines).Count -eq 0 -or ($diffLines -join "") -eq "") {
    Write-Host "[preflight] passed: no changes in scope."
    exit 0
  }

  $nameList = @(& git -c core.quotepath=false @diffArgs --name-only --diff-filter=ACMR 2>$null)
  $statList = @(& git -c core.quotepath=false @diffArgs --numstat 2>$null)

  # ---- collect added lines with their file and new line number -------------
  $added = New-Object System.Collections.ArrayList
  $curFile = ""
  $newLine = 0
  $inHunk = $false
  foreach ($line in $diffLines) {
    if ($line -match '^\+\+\+ (?:b/|a/)(.+)$') {
      $curFile = $Matches[1].Trim('"')
      $inHunk = $false
      continue
    }
    if ($line -match '^\+\+\+ /dev/null') { $curFile = ""; $inHunk = $false; continue }
    if ($line -match '^\+\+\+ ') { continue }
    if ($line -match '^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@') { $newLine = [int]$Matches[1]; $inHunk = $true; continue }
    if ($line -match '^--- ') { continue }
    if ($line -match '^diff --git ') { continue }
    if (-not $inHunk) { continue }
    if ($line -match '^\+') {
      [void]$added.Add(@{ file = $curFile; line = $newLine; text = $line.Substring(1) })
      $newLine++
      continue
    }
    if ($line -match '^ ') { $newLine++ }
  }

  $findings = New-Object System.Collections.ArrayList
  $checkedFiles = New-Object System.Collections.Generic.HashSet[string]

  # ---- scan added lines ----------------------------------------------------
  foreach ($entry in $added) {
    $f = ([string]$entry.file).Replace("\", "/").ToLowerInvariant()
    if ($allowFiles.Contains($f)) { continue }
    [void]$checkedFiles.Add($f)
    foreach ($rule in $ruleSet) {
      if (Test-RuleExempt -Exempt $exempt -File $f -RuleId $rule.id) { continue }
      foreach ($pat in $rule.patterns) {
        try { $hit = [regex]::IsMatch([string]$entry.text, $pat) } catch { throw ("bad preflight pattern in [{0}]: {1}" -f $rule.id, $pat) }
        if ($hit) {
          [void]$findings.Add(@{ rule = $rule.id; file = [string]$entry.file; line = $entry.line; text = [string]$entry.text })
        }
      }
    }
  }

  # ---- scan changed file names and extensions ------------------------------
  foreach ($nm in $nameList) {
    if ($null -eq $nm -or [string]$nm -eq "") { continue }
    $name = ([string]$nm).Trim('"')
    $f = $name.Replace("\", "/").ToLowerInvariant()
    if ($allowFiles.Contains($f)) { continue }
    foreach ($rule in $ruleSet) {
      if (Test-RuleExempt -Exempt $exempt -File $f -RuleId $rule.id) { continue }
      foreach ($pat in $rule.patterns) {
        if ([regex]::IsMatch($name, $pat)) {
          [void]$findings.Add(@{ rule = ($rule.id + "/name"); file = $name; line = 0; text = "(file name)" })
        }
      }
    }
    foreach ($ext in $exts) {
      if ($f.EndsWith($ext)) {
        [void]$findings.Add(@{ rule = "sensitive-file"; file = $name; line = 0; text = ("extension " + $ext) })
      }
    }
  }

  # ---- scan binary changes (numstat "- - path") ----------------------------
  foreach ($st in $statList) {
    if ($st -match '^-\t-\t(.+)$') {
      $name = ([string]$Matches[1]).Trim('"')
      $f = $name.Replace("\", "/").ToLowerInvariant()
      if ($allowFiles.Contains($f)) { continue }
      $already = @($findings | Where-Object { $_.rule -eq "sensitive-file" -and $_.file -eq $name })
      if ($already.Count -eq 0) {
        [void]$findings.Add(@{ rule = "binary"; file = $name; line = 0; text = "binary change (numstat has no line counts)" })
      }
    }
  }

  if ($findings.Count -eq 0) {
    Write-Host ("[preflight] passed: {0} added line(s) in {1} file(s) scanned." -f $added.Count, $checkedFiles.Count)
    exit 0
  }

  Write-Host ("[preflight] BLOCKED - {0} hit(s):" -f $findings.Count)
  $shown = 0
  foreach ($fd in $findings) {
    if ($shown -ge 40) { break }
    $text = ([string]$fd.text) -replace "`t", " "
    if ($text.Length -gt 160) { $text = $text.Substring(0, 160) + " ..." }
    if ([int]$fd.line -gt 0) {
      Write-Host ("  ! [{0}] {1}:{2}: {3}" -f $fd.rule, $fd.file, $fd.line, $text)
    } else {
      Write-Host ("  ! [{0}] {1}: {2}" -f $fd.rule, $fd.file, $text)
    }
    $shown++
  }
  if ($findings.Count -gt $shown) { Write-Host ("  ... and {0} more" -f ($findings.Count - $shown)) }
  Write-Host ""
  Write-Host "[preflight] client data, secrets and machine paths must not enter this repo (memory\policy.md section 3)."
  Write-Host "[preflight] review every hit; only for generic wording or allowed examples, bypass once with:"
  Write-Host "             git commit --no-verify"
  exit 1
} finally {
  Pop-Location
}
