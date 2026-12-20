---
name: auditpine-workflow
description: 审计工作台接入工作流（dsh/Orca 版）：调用顺序、账套归属判定、审计纪律、常见问法→工具映射。当任务涉及查账套、科目余额、凭证、底稿、报表、分析、重要性、勾稽核查或"还有什么事等人确认"时使用。触发词：工作台、连上了吗、当前账套、余额、凭证、底稿、报表、分析、重要性、勾稽、待办、能不能开工。
---

# auditpine 工作台工作流（Orca/dsh 版）

原版是 pi 环境（工具名 `ap_*`）。本机 dsh 挂的是 `rea-workbench`，工具名 **`audit_*`**。
两者语义一一对应，下表是**唯一权威映射**；照原版写 `ap_*` 会 not found。

## 一、调用顺序（三步，不能跳）

1. **`audit_overview`** —— 确认 `source`、`input_kind`、`ledger_ready`、`registry_total`、`evidence_level`。
2. **账套归属**：`source` 必须**逐字符等于**本项目账套。引擎是**一项目一端口**：
   本项目 `8790`（`.cmd` 已内置），另一个项目在 `8785`——连错端口 = 拿别家的数写这家的底稿。
   命令行等价：`bin\engine.cmd ping`（含 `--source` 时不一致直接 exit 2）。
3. **期间**：`bin\engine.cmd raw --path /api/ledger/periods`。
   年度审计必须 1–12 月齐全；**半年账不得冒充年度数**（`gates period` 专抓这条）。

## 二、工具映射（`ap_*` → 本机）

| 原版（pi） | 本机（dsh/orca） | 备注 |
|---|---|---|
| `ap_status` | `audit_overview` / `bin\engine.cmd ping` | 版本 + 账套 + 指纹 |
| `ap_ledger` view=summary | `bin\engine.cmd health` | 折叠健康态 |
| `ap_ledger` view=accounts | `audit_trial_balance` | 可按 `code` 前缀 |
| `ap_ledger` view=monthly | `audit_monthly_balance` | 分月发生/余额 |
| `ap_ledger` view=gl / detail | `audit_account_ledger` | 须先拿到真实科目编码 |
| `ap_ledger` view=vouchers | `audit_vouchers` | `total` 是**凭证张数**，与分录行数不同 |
| `ap_ledger` view=aux | `audit_aux` | 无辅助层时回 `empty_reason` |
| `ap_ledger` view=periods | `bin\engine.cmd raw --path /api/ledger/periods` | 无专用 MCP 工具 |
| `ap_statements` | `audit_statements` | 勾稽不通过时**不得**引用金额 |
| `ap_workpapers` / `ap_workpaper` | `audit_workpapers`（action=index/item） | ID 是浮点，先取整 |
| `ap_analysis` | `audit_analysis`（先 `action=catalog`） | 不带 kind 先看目录 |
| `ap_materiality` | `audit_materiality` | `formal_execution_allowed=false` 时不得说可出具 |
| `ap_recon` | `audit_recon` | `不可比` ≠ 勾稽通过 |
| `ap_cell_write` | `audit_cell_write` | 默认关闭，须 `REA_WB_WRITE_TOOLS=1` + 人确认 |
| **`ap_todo`** | **`bin\spine.cmd add … --human`** | 本机没有 todo MCP 工具；人工待办走 spine（见 `audit-dispatch`） |

## 三、审计纪律（硬性，原样保留）

- **数字只来自工具**：余额、发生额、凭证号、底稿索引号一律引用返回值，禁止估算或补全。
- **不猜**：返回空表、`truncated:true`、`reason`/`empty_reason` 时，如实说明口径与截断，不推断缺失值。
- **只读优先**：写工具默认关闭；未开启时引导用户到界面手工改，不循环重试。
- **结论留给人**：涉及调整分录、风险矩阵、差异超重要性，停下请人裁决。
- **人工待办只能人关**：用 `spine add --human` 建单，bot 只有 create/claim/block 的能力，**不能标「已完成」**（spine 会 `die`）。
- **脱敏**：对外汇报只给汇总口径，不粘贴客户名称、人名与完整凭证流水。

## 四、常见问法 → 本机调用

| 问法 | 调用 |
|---|---|
| 工作台连上了吗？哪个账套？ | `audit_overview`（或 `bin\engine.cmd ping`） |
| 货币资金余额多少？ | `audit_trial_balance`，`code="1101"`（先查真实编码，别照标准码猜） |
| 12 月凭证看看 | `audit_vouchers`，`period="2025-12"` |
| 有哪些底稿？找 A6-2 | `audit_workpapers` `action=index`；再 `action=item` `id="A6-2"` |
| 做一下账龄分析 | `audit_analysis` `action=catalog` → 选 kind |
| 重要性定了吗？ | `audit_materiality` |
| 勾稽有没有失败项？ | `audit_recon` `scope=checklist` |
| 还有哪些事等人确认？ | `bin\spine.cmd status --project <id>`；建单用 `spine add --human` |
| 能不能往下做？ | `bin\gates.cmd all --project "<项目根>"` — **退出码即结论** |

## 五、本项目已知事实（别重新发现一遍）

| 事实 | 值 | 出处 |
|---|---|---|
| 本项目引擎端口 | `8790` | 一项目一端口 |
| 本项目 `.ecpa` 期间 | **仅 2025-01～06** | `periods`；年度数在客户 xlsx（F-01/F-03） |
| 全年数据在哪 | `2_电子账套\甲公司序时账2025.xlsx`、`序时账及科目余额表企业提供（未处理）\GL 2025.xlsx`、`Trial balance-2025.xlsx` | 需受控导入，不手抄 |
| 勾稽差不等于账错 | 168,607,065.97 是**映射假象**（科目编码体系自定义） | F-02 |
