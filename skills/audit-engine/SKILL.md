---
name: audit-engine
description: 审计引擎取数与门禁入口（工作台 HTTP API + 22 个 MCP 工具 + engine.mjs / gates.mjs 命令行）。当需要看某账套的科目余额表/总账/明细账/凭证/分月余额/三大报表/勾稽/错报/重要性/底稿索引，或要判断"能不能开工、能不能出结论、能不能签"时用。触发词：账套、余额表、试算平衡、明细账、凭证、分月、资产负债表、利润表、现金流量表、勾稽、错报、重要性、底稿索引、门禁、握手、覆盖率、体检、制度。
---

# audit-engine：取数只走引擎，结论只认退出码

## 0. 三条路，先选对

| 场景 | 用什么 | 说明 |
|---|---|---|
| 要"结构化取数 + 转述" | **MCP 工具**（22 个） | 已在 Orca/dsh 注册为 `rea-workbench`；参数与返回见 [references/tools.md](./references/tools.md) |
| 要"一条命令给我结论" | **`engine.mjs`** | 折叠噪声、强制握手、不猜科目 |
| 要"能不能往下走" | **`gates.mjs`** | 退出码即结论，`0` 才许继续 |

两条命令都在 `{{TOOLKIT}}\tools\`，本 bot 家目录另有 `bin\engine.cmd`、`bin\gates.cmd` 包装。

```bat
bin\engine.cmd ping
bin\gates.cmd all --source "<账套路径>"
```

### 本机路径约定（.cmd 里只能用 ASCII，原因见下）

| 别名 | 指向 | 用途 |
|---|---|---|
| `{{REA_HOME}}` | 工作区根目录（工作台 / 工具链 / 项目的上级目录） | 工作台与工具链 |
| `{{REA_HOME}}\mcp` | MCP server 所在目录 | MCP server |
| `<项目根>` | `<测试项目根>` | 测试项目（示例） |

> cmd.exe 按**控制台代码页**解析 `.cmd` 内容，路径含中文时 `The system cannot find the path specified`。
> 所以：`.cmd` 内一律用 ASCII 别名；中文路径只放在**参数**里（PowerShell/JSON 传参没问题）。

## 1. 开工三件事（顺序不能换）

1. **握手**：`engine ping` → 拿到 `api_version` / `source` / `code_fingerprint`。
2. **校源**：`source` 必须**逐字符等于**本项目的账套文件。不等 → 停，报"引擎连的是 A，本项目是 B"，**不许"先跑跑看"**。
3. **体检**：`engine health` → `ledger_ready` / `input_kind` / `registry_total` / `out_root`。

> `engine.mjs` 任何子命令加 `--source <路径>` 都会自动做第 2 步；不一致直接 exit 2。

**实测过的坑**：本机某个端口的引擎连的是**另一个项目**的账套。只看"ping 通了"就干活，会把 A 公司的数写进 B 公司的底稿。

## 2. 命令表

| 命令 | 作用 | 关键参数 |
|---|---|---|
| `ping` | 版本 + 账套 + 代码指纹 | `--port` `--expect-version` |
| `health` | 折叠健康态（含 `out_root`、`truncated`） | `--source` |
| `accounts` | 科目表（可按前缀/末级过滤） | `--code 1122` `--level leaf` `--limit` |
| `detail` | 科目明细账 | `--code`（必填）`--period 2025-12` |
| `statements` | 三大报表 + 勾稽 | `--system 企业会计准则` `--basis` |
| `recon` | 勾稽/错报汇总 | — |
| `wp-index` | 底稿索引 | — |
| `wp-item` | 单张底稿 | `--id 1122` 或 `--id A6-2` |
| `raw` | 逃生舱：任意 GET | `--path /api/ledger/periods` |

统一选项：`--port`（默认取环境变量 `REA_WB_PORT`，本项目 8790）、`--source`、`--expect-version`（默认 `2026-11-20.5`）。

### `gates.mjs` 的 8 道门（`all` 按此顺序）

`handshake` 版本+账套一致 · `ledger` 试算平衡 · **`period` 期间完整性** · `statements` 三表勾稽（含空表假通过）
· `coverage` 映射覆盖率 ≥95% · `workpaper` 底稿非空壳 · `readable` 人读机扫 · `signoff` 人工待办已清

## 3. MCP 27 工具

- 只读取数 14：`audit_overview` `audit_trial_balance` `audit_account_ledger` `audit_vouchers` `audit_monthly_balance` `audit_statements` `audit_recon` `audit_materiality` `audit_aux` `audit_analysis` `audit_report` `audit_workpapers` `audit_evidence` `audit_delivery_status`
- **会话/资料 5（本地，不经引擎）**：`audit_session_create` `audit_session_state` `audit_file_classify` `audit_data_load` `audit_data_query`
- 写入 8（**默认关闭**，须 `REA_WB_WRITE_TOOLS=1`）：`audit_state_save` `audit_materiality_confirm` `audit_cell_write` `audit_export` `audit_evidence_write` `audit_adjustments_write` `audit_workpaper_generate` `audit_project_profile_set`

> 会话这 5 个是**本地能力**：只写 `<out_dir>/sessions/`，不读账套、不写客户原件。
> `audit_data_query` 只收单条 SELECT/WITH；`audit_data_load` 读空表会直接报错（不建空数据集）。
> `meta.read_only` 与 `meta.writes` 会如实标出这一次有没有落盘。

**任何取数前先 `audit_overview`**：确认 `source`、`input_kind`、`ledger_ready`、`workpaper_registry_total`、`evidence_level`、`data_limitations`。

写入只在 `输出/` 目录，绝不回写 `.ecpa/.eadt/.xlsx` 原件；流程固定为 `dry_run=true` → 人确认 → `dry_run=false` → 回读 → 出错用 `snapshot_id` 回滚。

## 4. 转述硬约束（写进任何结论前自查）

- `meta.truncated=true` → 必须写"结果未取全"并给 `meta.total`。
- `rows=[]` → 连同 `note`/`reason` 一起转述；**禁止改写成 0 / "余额为零"**。
- `source_compare.summary.结论="不可比"` → **不得**表述为"勾稽通过"。
- `audit_materiality.gate.formal_execution_allowed=false` → 不得说"报告可正式出具"。
- `workpaper_registry_total=0` → 说"该账套无底稿层"（`.ecpa` 常态），**不是**数据错、也不是"底稿齐全"。
- `audit_workpapers` 的 `底稿ID` 是浮点（`13.0`）→ 先取整再传，否则 400。
- 工具 `isError=true` → 原样转述 `error` + `hint`，不重试、不换工具"凑"一个数。

## 5. 六个已知陷阱（都是实测踩过的）

| 陷阱 | 现象 | 判据 |
|---|---|---|
| **期间不完整** | 账套只有 2025-01～06，却出 2025-12-31 的报表 | `gate:period`（年度须 1–12 月）；只到 6 月即 fail |
| **空表假通过** | 某制度勾稽 `0.00 / 0.00 / 通过=True`，但资产总计 = 0 | 必须同时看"资产总计 > 0"；`gates statements` 已内置该断言 |
| **制度猜错** | 引擎默认猜"小企业会计准则"，期末差异 1.68 亿 | 35 套制度全扫，报差异最小的 3 套，**不默许第一套** |
| **科目编码体系不匹配** | 客户 `4xxx` 是收入（模板当权益）、`1101` 是银行存款（模板当短期投资） | 看 `coverage` 的 `catch_all` 分组，不看"总额对不对" |
| **映射覆盖率不足** | 89/399 科目被兜底归集 → 77.69% | 阈值 **95%**（作业规范值，`--min-coverage` 可改）；低于阈值先补映射，不进底稿阶段 |
| **无底稿层** | `.ecpa`/国标 XML 无 `TrialBalance` 层 | `wp-index` 空是预期，不伪造、不当缺陷 |

> 前两条是"静默降级"的两副面孔：**没数据**冒充有数据、**半年**冒充全年。bot 一律按 fail 停。

## 6. 退出码（bot 只转述，不解释成"大概行"）

| 码 | 含义 | 该做什么 |
|---|---|---|
| `0` | 通过 | 继续 |
| `1` | 用法错 | 改参数，别重试同一参数 |
| `2` | 连不上 / 账套不一致 | 停，报"引擎连的是谁、本项目是谁" |
| `3` | 引擎 `ok=false` | 停，转述引擎原话 |
| `4` | 断言失败（如空表假通过） | 停，按断言文字定位 |
| `5` | 门禁未过（`gates all`） | 停，逐条转述 `fail` 明细 |

## 7. 起自己的引擎（端口被占/源不对时）

**首选：不用自己起。** dsh 会话一加载 `rea-workbench` MCP，就会按配置的 `REA_WB_SOURCE` 自动拉起引擎
（本机本项目固定 `127.0.0.1:8790`，写入关闭）。启动行在会话日志里：

```
[rea-workbench] started v0.1.0, protocol=2024-11-05, target=127.0.0.1:8790,
                source=E:/…/<账套文件>.ecpa, write_tools=off
```

`bin\engine.cmd` / `bin\gates.cmd` 已内置 `set REA_WB_PORT=8790`，所以**不加参数就是本项目**。
**引擎不在时，一条命令起（脱离进程树，会话结束也不掉）：**

```bat
bin\engine-up.cmd            :: 读 _toolkit\config\engine.json，已在监听则什么都不做
bin\engine-up.cmd -WaitSeconds 180   :: 起完等就绪
```

**手工起（调试用）：**

```bat
cd /d "{{WORKBENCH}}"
.venv\Scripts\python.exe scripts\serve_web.py --no-browser --port 8790 --source "<本项目 .ecpa 绝对路径>"
bin\engine.cmd ping --source "<同一路径>"
```

> 用 `Start-Process` 起的引擎会随调用方会话被回收（实测：ping 通过几分钟后再 ping 就没了）。
> 要常驻必须走 WMI 创建进程 —— `bin\engine-up.cmd` 已经这么做了。

**端口约定（一项目一端口，防串账）**：

| 端口 | 归属 |
|---|---|
| **8790** | 本项目（示例项目 2025 年审） |
| 8785 | 另一个项目（别的账套），**不要杀、不要连** |

> `--source` 里的路径**含空格必须整体加引号**（`…2025-12 (2).ecpa`），否则引擎把 `(2).ecpa` 当成第二个参数。
> 引擎自启的进程随会话结束而退出；长任务要么在同一会话内跑完，要么自己起常驻引擎（上面第二段）。
