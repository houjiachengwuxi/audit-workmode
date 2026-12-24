# 任务池契约 v1（todos.json 扩展 + 派单信封 + jobs.jsonl）

> 服务对象：`财务报表审计的负责人`（业务线）、`文档处理` / `底稿编制人` / `复核`（职能岗，跨线共享）。
> 一句话：**职能岗不看人脸色领活，看任务池领活；负责人不逐条派单，只定方案、验收、卡门禁。**

## 1. 派单信封（Project Envelope）

任何跨 bot 的指令都必须带这 9 个字段。**缺 `project_root` 一律拒执**——共享岗最怕"顺手在错的项目里写了一笔"。

```json
{
  "project_root": "<repo>",
  "project_id": "KJ20260172",
  "business_line": "财务报表审计",
  "period": "2025-01-01..2025-12-31",
  "task_id": "TD-0012",
  "scope": "循环五 销售与收款 / 科目 1122",
  "inputs": ["9_资料交接与客户配合\\2_文档处理结果\\_索引.json"],
  "landing": [{ "sheet": "A6-2", "cell": "F23", "idx": "ZD-05" }],
  "acceptance": "三表勾稽 + 结论枚举合法 + 锚点命中",
  "receipt": "0.6"
}
```

| 字段 | 必填 | 说明 |
|---|---|---|
| `project_root` | ✅ | 绝对路径。**没有它，职能岗必须停下来问，不得猜测** |
| `project_id` | ✅ | 与 `_toolkit\projects.json` 对齐 |
| `business_line` | ✅ | 财务报表审计 / 专项审计 / … |
| `period` | ✅ | 审计期间，防跨期串数 |
| `task_id` | ✅ | 对应 `todos.json` 的 `id` |
| `scope` | ✅ | 循环 or 科目 or 资料条目，二选一的措辞要具体 |
| `inputs` | ✅ | 相对 `project_root` 的路径列表 |
| `landing` | ✅ | 产物落点，**优先给 cell 坐标**（`sheet/cell/idx`） |
| `acceptance` | ✅ | 验收判据，可机器判 |
| `receipt` | ✅ | 固定 `0.6`（白皮书 §0.6 工作记录格式） |

## 2. `todos.json` 扩展（`pine.todo-ledger@1` 向后兼容）

新增 5 个字段，**只加不改**，旧读取方忽略即可：

| 字段 | 类型 | 用途 |
|---|---|---|
| `project_id` | string | 多项目共用一个任务池时的归属 |
| `owner_role` | string | `文档处理` \| `底稿编制人` \| `复核` \| `人`。领单依据 |
| `acceptance` | string | 验收判据 |
| `landing` | array | `[{sheet, cell, idx}]` 或 `[{dir}]` |
| `claimed_by` / `claimed_at` | string/null | 乐观锁：谁在什么时候领走 |

完整示例：

```json
{
  "id": "TD-0012",
  "title": "向工商银行补充索取 2025-12-31 余额回函",
  "detail": "首次发函退回，需走电子函证平台重新发起",
  "status": "待处理",
  "priority": "高",
  "owner": "张三",
  "owner_role": "文档处理",
  "project_id": "KJ20260172",
  "due_date": "2026-12-15",
  "acceptance": "回函原件落 2_回函；登记表来源/日期/金额三列齐",
  "landing": [{ "dir": "4_项目承做\\5_银行询证函\\2_回函" }],
  "claimed_by": null,
  "claimed_at": null,
  "workpaper": { "sheet": "A1-2", "cell": "F23", "idx": "ZD-05" },
  "human_required": true,
  "source": "函证",
  "report_no": "锡东林内审[2026]172号",
  "evidence": "4_项目承做\\5_银行询证函\\3_未回函与替代程序",
  "created_at": "2026-12-09T06:00:00.000Z",
  "updated_at": "2026-12-09T06:00:00.000Z",
  "updated_by": "AI"
}
```

## 3. 领单状态机（乐观锁）

```
待处理 ──claim──> 进行中 ──done──> 已完成
   │                  │
   │                  ├──blocked（缺资料/依赖未就绪）──> 待人工
   │                  └──fail（做不了）──> 待人工
   └──(human_required)──> 只能到 待人工，永不由 bot 标完成
```

认领规则（**写前重读，已变就跳过，不抢**）：

```
1. 读 todos.json
2. 筛 owner_role === 我 && status === "待处理"
3. 选定一条，重读该条：status 仍为"待处理"？
     是 → 写 status="进行中" + claimed_by/claimed_at（原子替换 + 写锁）
     否 → 跳过，换下一条
4. 完成后回写 status + receipt + 产物路径
```

并发写用 `.todos.lock` + 临时文件原子替换；JSON 损坏时**拒写**并要求人工检查（沿用 v0.9 §1.1）。

## 4. `dispatch/jobs.jsonl`（派单账，追加写）

位置：`<project_root>\dispatch\jobs.jsonl`

```json
{"jobId":"flow2-01","task_id":"TD-0012","project_id":"KJ20260172","owner_role":"文档处理","scope":"…","spec_sha256":"…","dispatched_at":"…","settled_at":null,"status":"running","receipt_path":null,"attempt":1}
```

| 字段 | 说明 |
|---|---|
| `jobId` | 稳定 jobId；**同号同参复用、同号异参拒绝** |
| `spec_sha256` | 信封内容的哈希，防"重放时改了参数" |
| `status` | `queued / running / done / failed / blocked / superseded` |
| `receipt_path` | 0.6 回执落点 |
| `attempt` | 重派次数；>2 进 `待人工` |

`jobs.jsonl` 是**事件流**，不是状态表：同一个 `jobId` 会因状态变更出现多行（`running` → `done`/`blocked`/`failed`）。**读取时取该 `jobId` 的最后一行作为当前状态**；`dispatched_at` 取第一行，`settled_at` 取末行。同一个信封（`spec_sha256` 相同）复用同一个 `jobId`，这是"同号同参复用"的落地方式。

`jobs.jsonl` 是**旁记账**，权威状态仍在 `todos.json` 与 `session_state.json`；两者不一致时以 `todos.json` 为准并落一条对账记录。

## 5. 谁写什么

| 文件 | 唯一写者 |
|---|---|
| `_toolkit\projects.json` | 人（新增项目时） |
| `<root>\待办台账\todos.json` | **spine**（bot 只提交请求） |
| `<root>\待办台账\待办台账.md` | spine 由 JSON 生成，禁手改 |
| `<root>\dispatch\jobs.jsonl` | spine（追加） |
| `<root>\0_协同工作区\0_交接\HANDOFF.md` | spine |
| `<root>\session_state.json` | spine |
