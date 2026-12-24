# engine-up.ps1 - start this project's audit engine as a DETACHED process.
# Config: <toolkit>\config\engine.json (UTF-8). Env overrides:
#   WORKMODE_PYTHON, WORKMODE_WORKBENCH, REA_WB_SOURCE, WORKMODE_ENGINE_PORT
param(
  [switch]$Force,
  [int]$WaitSeconds = 0
)
$ErrorActionPreference = "Stop"
$tkRoot = Split-Path -Parent $PSScriptRoot
$cfgPath = Join-Path $tkRoot "config\engine.json"
$cfg = $null
if (Test-Path -LiteralPath $cfgPath) {
  $cfg = Get-Content -LiteralPath $cfgPath -Raw -Encoding UTF8 | ConvertFrom-Json
}
function Pick($envName, $cfgValue, $defaultValue) {
  if ($envName -and (Test-Path "env:$envName")) {
    $v = [string](Get-Item "env:$envName").Value
    if ($v.Trim()) { return $v.Trim() }
  }
  if ($null -ne $cfgValue -and ([string]$cfgValue).Trim()) { return ([string]$cfgValue).Trim() }
  return $defaultValue
}
$port = [int](Pick "WORKMODE_ENGINE_PORT" $(if ($cfg) { $cfg.port } else { $null }) "8790")
$py   = Pick "WORKMODE_PYTHON" $(if ($cfg) { $cfg.python } else { $null }) ""
$wd   = Pick "WORKMODE_WORKBENCH" $(if ($cfg) { $cfg.workbench } else { $null }) ""
$src  = Pick "REA_WB_SOURCE" $(if ($cfg) { $cfg.source } else { $null }) ""
if (-not $py -or -not $wd -or -not $src) {
  Write-Host "missing engine config: set WORKMODE_PYTHON / WORKMODE_WORKBENCH / REA_WB_SOURCE or edit $cfgPath"
  exit 2
}
if (-not (Test-Path -LiteralPath $py)) { Write-Host "python not found: $py"; exit 2 }
if (-not (Test-Path -LiteralPath (Join-Path $wd "scripts\serve_web.py"))) { Write-Host "serve_web.py not found under: $wd"; exit 2 }
$listen = Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue
if ($listen -and -not $Force) {
  Write-Host "port $port already listening (pid=$($listen.OwningProcess)); nothing to do"
  exit 0
}
if ($listen -and $Force) {
  Write-Host "port $port busy (pid=$($listen.OwningProcess)); reuse existing process instead of killing it"
  exit 0
}
$cmdLine = '"' + $py + '" scripts\serve_web.py --no-browser --port ' + $port + ' --source "' + $src + '"'
$r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{ CommandLine = $cmdLine; CurrentDirectory = $wd }
if ($r.ReturnValue -ne 0) { Write-Host "WMI create failed: $($r.ReturnValue)"; exit 3 }
Write-Host "started pid=$($r.ProcessId) port=$port"
if ($WaitSeconds -gt 0) {
  $deadline = (Get-Date).AddSeconds($WaitSeconds)
  while ((Get-Date) -lt $deadline) {
    try {
      $p = Invoke-RestMethod "http://127.0.0.1:$port/api/ping" -TimeoutSec 3
      if ($p.ok) { Write-Host ("ready: " + ($p | ConvertTo-Json -Compress -Depth 4)); exit 0 }
    } catch { Start-Sleep -Seconds 3 }
  }
  Write-Host "not ready within $WaitSeconds s"
  exit 4
}
exit 0
