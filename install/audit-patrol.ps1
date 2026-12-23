# Workday audit digest. Inspect by default. Explicit registration is idempotent.
[CmdletBinding()]
param([switch]$Register)
$ErrorActionPreference = 'Stop'
$name='财审工作日督办与异常汇总'
$bot='财务报表审计的负责人'
$root=Split-Path -Parent $PSScriptRoot
$script=Join-Path $root 'toolkit\audit_ops.py'
if (!(Test-Path -LiteralPath $script -PathType Leaf)) { throw '巡检程序不存在' }
function Get-AuditSchedule {
  $reply=orca automations list --json | ConvertFrom-Json
  if (!$reply.ok -or $null -eq $reply.result.automations) {throw '读取自动化列表失败'}
  @($reply.result.automations | Where-Object name -eq $name)
}
python -B -X utf8 $script scan
if ($LASTEXITCODE -ne 0) {throw '本地巡检未通过'}
$existing=@(Get-AuditSchedule)
if ($existing.Count) {$existing | Select-Object id,name,enabled; return}
if (!$Register) {Write-Output '只读试跑，未登记';return}
$prompt="只读运行 python -B -X utf8 ""$script"" scan。按项目和年度合并待领、待人工、资料及复核编号，列出职责和下一步。历史回执不重开。周五提醒审核知识候选。禁止改文件、外发、代签或派客户任务。"
$r=orca automations create --name $name --trigger weekdays --time 09:15 --bot $bot --runs-in new --results-to chat --prompt $prompt --json | ConvertFrom-Json
if (!$r.ok) {throw $r.error.message}
$verified=@(Get-AuditSchedule)
if ($verified.Count -ne 1) {throw '登记结果未确认，请先检查清单，勿重复注册'}
$verified | Select-Object id,name,enabled
