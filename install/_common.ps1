# _common.ps1 - shared helpers for audit-workmode installers.
# ASCII-only on purpose: Windows PowerShell 5.1 reads BOM-less .ps1 files as ANSI.
# Dot-sourced by install\orca.ps1 and install\dsh.ps1.

$script:WorkmodeUtf8NoBom = New-Object System.Text.UTF8Encoding($false)
$script:WorkmodeAnsi      = [System.Text.Encoding]::GetEncoding(936)

function Get-WorkmodeRoot {
  return (Split-Path -Parent $PSScriptRoot)
}

function Get-Prop {
  param($Obj, [string]$Name)
  if ($null -eq $Obj) { return $null }
  $p = $Obj.PSObject.Properties[$Name]
  if ($null -eq $p) { return $null }
  return $p.Value
}

function Read-TextFile {
  param([string]$Path)
  if (-not (Test-Path -LiteralPath $Path)) { throw "file not found: $Path" }
  return [System.IO.File]::ReadAllText($Path, [System.Text.Encoding]::UTF8)
}

function Read-JsonFile {
  param([string]$Path)
  $raw = Read-TextFile $Path
  if (-not $raw.Trim()) { throw "empty json file: $Path" }
  return ($raw | ConvertFrom-Json)
}

function Get-WorkmodeVersion {
  param([string]$Root)
  $p = Join-Path $Root "VERSION"
  if (Test-Path -LiteralPath $p) { return ((Read-TextFile $p).Trim()) }
  return "0.0.0-unknown"
}

function Get-WorkmodeCommit {
  param([string]$Root)
  try {
    if (-not (Get-Command git -ErrorAction SilentlyContinue)) { return $null }
    $sha = & git -C $Root rev-parse --short HEAD 2>$null
    if ($LASTEXITCODE -eq 0 -and $sha) { return ("$sha").Trim() }
  } catch { }
  return $null
}

function Resolve-Placeholders {
  param([string]$Text, $Map)
  if ($null -eq $Text) { return $Text }
  $out = $Text
  foreach ($k in @($Map.Keys)) {
    $v = $Map[$k]
    # Empty values are skipped on purpose: launchers are pre-filtered, and in skill
    # docs an unset variable must leave the {{TOKEN}} visible (flagged as unresolved)
    # rather than blanking part of a path.
    if ($null -ne $v -and [string]$v -ne "") { $out = $out.Replace([string]$k, [string]$v) }
  }
  return $out
}

$script:WorkmodeTextExt = @(".md", ".txt", ".json", ".py", ".mjs", ".js", ".sh", ".yaml", ".yml", ".ps1", ".cmd", ".csv")

function Copy-SkillTree {
  # Copies one skill folder and renders {{PLACEHOLDER}} tokens inside text files.
  # Returns the unique list of placeholder tokens still unresolved after rendering.
  param([string]$Source, [string]$Dest, $Map)
  Copy-Item -LiteralPath $Source -Destination $Dest -Recurse -Force
  if (-not (Test-Path -LiteralPath (Join-Path $Dest "SKILL.md"))) { throw "skill copy incomplete: $Dest" }
  $unresolved = @()
  foreach ($f in @(Get-ChildItem -LiteralPath $Dest -Recurse -File -Force)) {
    if ($script:WorkmodeTextExt -notcontains $f.Extension.ToLowerInvariant()) { continue }
    $raw = [System.IO.File]::ReadAllText($f.FullName, [System.Text.Encoding]::UTF8)
    if ($raw -notmatch '\{\{[A-Z0-9_]+\}\}') { continue }
    $rendered = Resolve-Placeholders $raw $Map
    if ($rendered -ne $raw) { [System.IO.File]::WriteAllText($f.FullName, $rendered, $script:WorkmodeUtf8NoBom) }
    foreach ($m in [regex]::Matches($rendered, '\{\{[A-Z0-9_]+\}\}')) {
      if ($unresolved -notcontains $m.Value) { $unresolved += $m.Value }
    }
  }
  return $unresolved
}

function Write-Utf8File {
  param([string]$Path, [string]$Text)
  $parent = Split-Path -Parent $Path
  if ($parent -and -not (Test-Path -LiteralPath $parent)) { New-Item -ItemType Directory -Force -Path $parent | Out-Null }
  [System.IO.File]::WriteAllText($Path, $Text, $script:WorkmodeUtf8NoBom)
}

function Write-CmdFile {
  # .cmd wrappers are read by cmd.exe under the ANSI code page (936 / GBK here).
  param([string]$Path, [string]$Text)
  $parent = Split-Path -Parent $Path
  if ($parent -and -not (Test-Path -LiteralPath $parent)) { New-Item -ItemType Directory -Force -Path $parent | Out-Null }
  [System.IO.File]::WriteAllText($Path, $Text, $script:WorkmodeAnsi)
}

function Test-FileText {
  param([string]$Path, [string]$Text, [System.Text.Encoding]$Encoding)
  if (-not (Test-Path -LiteralPath $Path)) { return $false }
  try { $old = [System.IO.File]::ReadAllText($Path, $Encoding) } catch { return $false }
  return ($old -ceq $Text)
}

function Test-IsReparsePoint {
  param([string]$Path)
  $item = Get-Item -LiteralPath $Path -Force -ErrorAction SilentlyContinue
  if ($null -eq $item) { return $false }
  return [bool]($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint)
}

function Remove-SafeItem {
  # Removes a junction/symlink itself without touching its target; normal files/dirs are deleted recursively.
  param([string]$Path)
  $item = Get-Item -LiteralPath $Path -Force -ErrorAction SilentlyContinue
  if ($null -eq $item) { return }
  if (Test-IsReparsePoint $Path) {
    if ($item.PSIsContainer) { [System.IO.Directory]::Delete($item.FullName, $false) }
    else { [System.IO.File]::Delete($item.FullName) }
  } else {
    Remove-Item -LiteralPath $Path -Recurse -Force
  }
}

function New-PlaceholderMap {
  param(
    [string]$Toolkit,
    [string]$NodeExe,
    [string]$PythonExe,
    [string]$McpServer,
    [string]$BotHome,
    [string]$EnginePort,
    [string]$Workbench = "",
    [string]$ReaHome = ""
  )
  $m = [ordered]@{
    "{{TOOLKIT}}"     = $Toolkit
    "{{NODE}}"        = $NodeExe
    "{{PYTHON}}"      = $PythonExe
    "{{MCP_SERVER}}"  = $McpServer
    "{{ENGINE_PORT}}" = $EnginePort
    "{{BOT_HOME}}"    = $BotHome
    "{{WORKBENCH}}"   = $Workbench
    "{{REA_HOME}}"    = $ReaHome
  }
  return ,$m
}

function Ensure-FolderLink {
  # One junction for a whole folder (e.g. <bot>\.agents\skills -> <bot>\skills).
  param([string]$LinkPath, [string]$Target)
  $existing = Get-Item -LiteralPath $LinkPath -Force -ErrorAction SilentlyContinue
  if ($null -ne $existing) {
    if (Test-IsReparsePoint $LinkPath) { return }
    Remove-Item -LiteralPath $LinkPath -Recurse -Force
  }
  $parent = Split-Path -Parent $LinkPath
  if ($parent -and -not (Test-Path -LiteralPath $parent)) { New-Item -ItemType Directory -Force -Path $parent | Out-Null }
  New-Item -ItemType Junction -Path $LinkPath -Target $Target | Out-Null
}
