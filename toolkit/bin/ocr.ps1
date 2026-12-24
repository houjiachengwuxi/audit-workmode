# ocr.ps1 - generic entry point; requires WORKMODE_PYTHON (or repo workbench/.venv).
$py = $env:WORKMODE_PYTHON
if (-not $py) { $py = Join-Path $PSScriptRoot '..\..\workbench\.venv\Scripts\python.exe' }
if (-not (Test-Path -LiteralPath $py)) { Write-Error "WORKMODE_PYTHON not found: $py"; exit 2 }
& $py (Join-Path $PSScriptRoot '..\tools\ocr_run.py') @args
exit $LASTEXITCODE
