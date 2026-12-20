# env.example.ps1 - local environment variables for install scripts (NOT secrets).
#
# Usage:
#   Copy-Item install\env.example.ps1 install\env.local.ps1    # edit env.local.ps1 (git-ignored)
#   . .\install\env.local.ps1
#   powershell -NoProfile -ExecutionPolicy Bypass -File install\orca.ps1 -Check
#
# The values below are this machine's current layout. On another machine only
# env.local.ps1 changes; repo scripts and templates stay untouched.
# Never put real secrets / tokens / passwords in this file.

$env:ORCA_HOME            = Join-Path $env:USERPROFILE ".orca"
$env:WORKMODE_TOOLKIT     = "E:\5_auditpine\_toolkit"
$env:WORKMODE_NODE        = Join-Path $env:USERPROFILE ".local\node-v24.23.0-win-x64\node.exe"
$env:WORKMODE_PYTHON      = "D:\rea\projects\03_workbench\.venv\Scripts\python.exe"
$env:WORKMODE_MCP_SERVER  = "D:\rea\mcp\server.py"
$env:WORKMODE_ENGINE_PORT = "8790"
$env:WORKMODE_WORKBENCH   = "D:\rea\projects\03_workbench"
$env:WORKMODE_REA_HOME    = "D:\rea"

$env:DSH_HOME             = Join-Path $env:USERPROFILE ".dsh"
$env:DSH_SKILLS_DIR       = Join-Path $env:USERPROFILE ".agents\skills"
