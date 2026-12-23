---
name: audit-dispatch
description: 派单与领单的真实契约（projects.json 项目登记表 + spine 领单器 + 待办台账 todos.json + dispatch/units 作业单元 + jobs.jsonl 派单账）。当需要确认"这是哪个项目、我能领哪张单、领到了要干什么、干完怎么结"，或要建单/领单/结单/挂回执/报人工时用。触发词：立项、项目登记、project_id、派单、领单、建单、结单、任务池、spine、todos、待办、unit、作业单元、回执、乐观锁、待人工、human_required。
---

# audit-dispatch：唯一写台账的程序是 spine

## 1. 四个文件，各有唯一职责（别互相替代）

| 文件 | schema | 谁写 | 是什么 |
|---|---|---|---|
| `_toolkit\projects.json` | `audit.projects@1` | 人（新增项目加一行） | **项目登记表**：`project_id` / `root` / `client` / `period` / 业务线 / `report_no` / 状态 |
| `<项目根>\项目.json` | `auditpine.project/1` | 人 | **立项身份**：客户全称 / 期间 / `engagement_type` |
| `<项目根>\待办台账\todos.json` | `pine.todo-ledger@1` | **只有 spine** | 任务池：人看的待办 + 机器领的单 |
| `<项目根>\dispatch\units\U-*.json` | — | 派单人 | **作业单元**：一次可独立执行的活，带落地位置与禁止项 |
| `<项目根>\dispatch\jobs.jsonl` | 追加流 | spine | 派单账：谁派给谁、什么时候结、回执在哪 |

**红线**：不经 `spine` 直接改 `todos.json` = 绕过写锁与原子替换，会写出半截 JSON。spine 检测到非法 JSON 会**拒写**，不会自愈。

## 2. spine 命令（`bin\spine.cmd`）

```bat
bin\spine.cmd list
bin\spine.cmd status  --project <project_id|root>
bin\spine.cmd next    --project <id> --role <角色>
bin\spine.cmd claim   --project <id> --role <角色> [--task TD-00xx] [--by 角色@本机]
bin\spine.cmd done    --project <id> --task TD-00xx --receipt "<回执路径>" [--reason "..."]
bin\spine.cmd block   --project <id> --task TD-00xx --reason "缺什么/等人答什么"
bin\spine.cmd unblock --project <id> --task TD-00xx --reason "依赖已解除"
bin\spine.cmd note    --project <id> --task TD-00xx --text "追加说明（只改 detail，不改状态）"
bin\spine.cmd fail    --project <id> --task TD-00xx --reason "..."
bin\spine.cmd add     --project <id> --role <角色> --title "..." [--priority 高] [--acceptance "..."] [--landing A6-2:F23:ZD-05] [--human] [--source 方案] [--evidence <路径>]
bin\spine.cmd dispatch --project <id> --task TD-00xx [--dry]
```

财务报表审计六岗为负责人、计划与风险分析、文档处理、底稿编制人、总审、底稿排版与交付。负责人统一正式派单。人是人工待办归属，复核是旧台账兼容值。仅领本岗位且已核对项目和年度的任务。

### 三条硬规则（写在代码里，不是靠自觉）

1. **乐观锁**：`claim` 只接受 `status=待处理`；别人已领 → `单 TD-xxxx 状态为「进行中」，不能领`，**立刻报，不自开干**。
2. **`human_required=true` 的单，bot 永远不能标「已完成」**：spine 直接 `die`；只能 `block` 标「待人工」，把问题写进 `--reason`。
3. **`done` 必须挂回执**：`--receipt <路径>` 仅接受项目内独立 md、txt 或 json 文件。正文写完整单号、实际证据或产物定位、执行结果。没有领单记录不能完成，不能用空白回执结单。

### 状态四态

`待处理` → （claim）→ `进行中` → （done）→ `已完成`
`进行中` → （block/fail）→ `待人工` → （unblock，需人确认依赖已解除）→ `待处理`

> `block` 曾是单向门（打回「待人工」后再无出口，阻塞单变死账）。已补 `unblock`：
> 只接受 `待人工 → 待处理`，并清空 `claimed_by/claimed_at`；其他状态调用会被拒。

> `jobs.jsonl` 是**事件流**，同一 `jobId` 会追加多行。看"在跑几单"要取每个 `jobId` 的最后一行
> （`spine status` 已按此统计，并额外给 `lines` 原始行数）。

## 3. 作业单元（领单后你实际拿到的东西）

```json
{
  "unit_id": "U-0001",
  "task_id": "TD-0010",
  "job_id": "job-4cebb25b6f3f",
  "owner_role": "文档处理",
  "state": "done",
  "scope": "银行与往来询证函回函逐份核点并补回函登记表",
  "path_prefix": ".",
  "input_snapshot": { "as_of": "2026-12-12", "paths": [ { "path": "4_项目承做/04_银行询证函", "files": 18 } ] },
  "acceptance": "回函登记表逐份可追且带文件相对路径与 SHA-256；不得以目录存在推定程序完成",
  "landing": [ { "dir": "4_项目承做/04_银行询证函\\03_回函原件" } ],
  "forbidden": ["改客户原件名 / 转码 / 覆盖", "把「目录里有文件」写成「已回函」"],
  "claimed_by": "文档处理@本机",
  "artifacts": ["…"],
  "receipt": { "format": "0.6", "path": "…\\回执_TD-0010_20261212.md", "summary": "done：13 条全部登记；偏差：未写 xlsx" }
}
```

读法：
- `scope` = **只做这件事**，多做的部分不算成绩，算超范围。
- `acceptance` = 判决书。写"可判定"的话（带路径、带 SHA-256、带门禁退出码），不是"已核对"。
- `landing` = 允许落地的目录，v1.0 从项目根计算，必须指定目录或授权单元格；**不得在项目根新建 `5_/6_/9_` 等业务目录**。
- `forbidden` = 逐条照做；触犯任一条，这次交付作废。
- `receipt` = 结单凭证；`summary` 里**必须写偏差**（没做什么、做不到什么），不许只写成绩。

## 4. 建单怎么写才算能派

| 坏单 | 好单 |
|---|---|
| "复核一下应收账款" | "按 `audit-xlsx` 复核 A6-2：①合计=明细之和 ②账龄分段合计=余额 ③抽 5 笔追到凭证号，落地 `2.2_明细表\\A6-2`" |
| "整理函证" | "逐份核点 `04_银行询证函\\03_回函原件`：每份写文件相对路径 + SHA-256 + 回函日期 + 金额；未回函单列并给替代程序" |
| 验收写"已完成" | 验收写"`gates.mjs workpaper` 退出码 0；首行非「尚未编制」" |

单里必须带：**落地位置**、**验收判据**、**禁止项**。缺一项就会被退回。

## 5. 结单与回执

```bat
bin\spine.cmd done --project KJ2026TEST01 --task TD-0010 --receipt "0_协同工作区\8_协作草稿\TD-0010\回执_TD-0010_20261212.md" --reason "13 条全部登记；未写 xlsx，偏差已记"
```

回执文件骨架（`0.6_回执_<单号>_<主题>_<日期>.md`）：

```markdown
# 回执 TD-0010

现文件状态：已成 / 未成
## 做了什么
## 依据（文件路径 + 页码/行号 + SHA-256）
## 偏差与没做的事
## 需要人决定的
```

## 6. 收到"打回/复核意见"

1. 先核盘上现文件，再动手；回复第一行写「现文件状态：已成／未成」。
2. 同一单的修订**不新开单**，出修订回执即可。
3. 上游口头编号与盘上标签不一致 → 文件里加一行「编号纯为排序」，报差异让对方选，不来回收改。

## 7. 已知的本项目数据卫生问题（照实说，不擅自改）

| 现象 | 位置 | 处理 |
|---|---|---|
| 三个 id 并存：`KJ2026TEST01`（projects.json）/ `甲公司（示例）2025年审`（项目.json）/ `某会审[2026]xxx号`（todos.json） | 三处 | spine 按 `projects.json` 解析，能跑；但**报人**，由人定唯一 id 后统一 |
| `项目.json.paths` 写的是 `底稿/账套/客户资料`，实际是 `4_项目承做/2_电子账套/5_客户提供资料_原件勿改动` | 项目.json | 报人确认后改，别自己改身份文件 |
| `项目.json.period` 为空 | 项目.json | 报人补 `2025-01-01..2025-12-31` |

> OPS-FOLDER-001 · 新项目以 项目.json 的 layout=1.0 为准，按 https://lcnk1cczwgvp.feishu.cn/wiki/H47IwnQDJi0NcukuO6wcjlKdn1g 执行。旧项目保留原映射。历史记忆中的旧目录仅用于原项目追溯，不可套用到新项目。三簿在 4_项目承做/02_实质性底稿；草稿及回执在 0_协同工作区/8_协作草稿/实际任务号/。冲突停止写入，报负责人。
