# env.example.ps1 - local environment variables for install scripts (NOT secrets).
#
# Usage:
#   Copy-Item install\env.example.ps1 install\env.local.ps1
#   . .\install\env.local.ps1
#   powershell -NoProfile -ExecutionPolicy Bypass -File install\orca.ps1 -Check
#
# This repository is self-contained for the audit runtime: toolkit, workbench
# engine and MCP server all live under the clone root. The values below are
# derived from this checkout's location, so no machine-specific edit is needed
# unless you keep workbench/.venv or Orca/DSH somewhere else.
# Never put real secrets / tokens / passwords in this file.

$repoRoot = Split-Path -Parent $PSScriptRoot
$nodeCmd = Get-Command node -ErrorAction SilentlyContinue

$env:ORCA_HOME            = Join-Path $env:USERPROFILE ".orca"
$env:WORKMODE_TOOLKIT     = Join-Path $repoRoot "toolkit"
$env:WORKMODE_NODE        = if ($nodeCmd) { $nodeCmd.Source } else { "" }
$env:WORKMODE_PYTHON      = Join-Path $repoRoot "workbench\.venv\Scripts\python.exe"
$env:WORKMODE_MCP_SERVER  = Join-Path $repoRoot "mcp\server.py"
$env:WORKMODE_ENGINE_PORT = "8790"
$env:WORKMODE_WORKBENCH   = Join-Path $repoRoot "workbench"
$env:WORKMODE_REA_HOME    = $repoRoot

$env:DSH_HOME             = Join-Path $env:USERPROFILE ".dsh"
$env:DSH_SKILLS_DIR       = Join-Path $env:USERPROFILE ".agents\skills"
