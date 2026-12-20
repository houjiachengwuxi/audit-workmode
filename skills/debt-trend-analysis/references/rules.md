# 口径声明（v2.11.1，2026-12-09）

> **本文件是早期版本的规则速查，凡与 `SKILL.md` 冲突一律以 `SKILL.md` 为准。**
> 现行口径：① 信用证 / 银行承兑汇票**按风险敞口（名义金额×(1−保证金比例)）计入负债**，且**并入所属主体**，不再单列虚拟主体行（旧文本「剔除信用证」「单列虚拟主体」均已作废）；② 明细表**无「合计」列**；③ 科目余额表条目**只有用户勾选的才计入、才呈现**；④ 中登网登记只取初始登记、放款日取登记日、登记到期日不作负债到期日；⑤ **明细表结构按用户模板：主体 × 来源（征信报告/科目余额表/中登网）× 时点 + 合计行**（`--detail-xlsx` 直出同构 xlsx）；`主体` 列按主体真合并、名称垂直居中；**科目余额表 / 中登网在该主体全期无数据时整行不显示**（每主体 1~3 行）。

# 规则详解

## 1. 时间窗口（动态推算）

默认按分析发起日（即脚本运行的"今天"或 `--analysis-date` 指定日）推算：

```
end   = 分析发起日 的 上一个月的最后一天
start = end 往前推 24 个月 的 同一月份的最后一天
```

举例：

| 分析发起日 | 起始月（start） | 结束月（end） | 时点数 |
|---|---|---|---|
| 2026/10/05 | 2024/09/30 | 2026/09/30 | 25 |
| 2026/09/29（今天） | 2024/08/31 | 2026/08/31 | 25 |
| 2026/01/15 | 2023/12/31 | 2025/12/31 | 25 |
| 2026/01/01 | 2023/12/31 | 2025/12/31 | 25 |

**为何用"上一个月月底"**：征信报告的"信贷记录明细"和"附件1"反映的是**报告日**（一般是月初或近期某天）当时的账户状态；用上一个月月底作为分析时点，能保证窗口结束时已有完整数据。

**显式覆盖**：用 `--start 2024-01-01 --end 2026-08-31` 可锁定固定区间，无需管默认推算。

**回溯分析**：用 `--analysis-date 2024-12-15` 让脚本按"2024/12/15 那天"的身份推算窗口（→ 2023/12/31 ~ 2024/11/30），便于复盘历史口径。

## 2. 业务过滤（企业版）

### 2.1 基础（v1 行为）

| 业务种类 | 处理 |
|---|---|
| 流动资金贷款、其他贷款、固定资产贷款、融资租赁 等 | **纳入**（按规则 3-5 算余额） |
| 信用证 | **剔除** |
| 贴现 | **剔除** |
| 贷款担保 | **剔除** |
| 保函 | **剔除** |
| 保理 | **剔除** |
| 银行承兑汇票 | **暂作 0 计入**（按规则敞口 = 名义金额 × (1 − 保证金比例)；当前版本未实现保证金比例解析，需扩展 `find_deposit_ratio_for_acceptance`） |

### 2.2 加固版（v2.5 行为 —— 防漏记融资租赁类负债）

v1 在实际使用中被发现会漏记融资租赁类负债，原因有 3：

| 漏洞 | 触发场景 | v1 后果 | v2.5 修复 |
|---|---|---|---|
| **A. EXCLUDED 子串误伤** | 业务名 "贷款担保项下融资租赁" 含 "贷款担保" 子串 | 整条被剔除 | EXCLUDED 改为「精确匹配」，只有完整业务名等于「贷款担保」才剔除 |
| **B. 业务名变体未识别** | "融资租赁业务" / "经营性租赁" / "为本人融资租赁担保" 等 | 不在 LOAN_BIZ 精确集合中 → 剔除 | 新增 LOAN_KEYWORDS_SUBSTR 子串包含判定；只要含 "融资租赁" / "融资性租赁" / "融资型租赁" / "经营性租赁" / "售后回租" → 优先纳入 |
| **C. 业务名前缀复合表述** | "贷款担保业务"（无融资租赁关键词，但含 "贷款担保" 前缀） | v1：含 "贷款" 字样被纳入（错）| v2.5：新增 EXCLUDED_BIZ_PREFIX = ("贷款担保", "对外担保", "对内担保")，前缀匹配剔除 |

### 2.3 过滤优先级（v2.5）

```
银行承兑汇票                          → 剔除
↓
业务名去空白后含任一 LOAN 关键词        → 纳入（如"融资租赁业务"、"售后回租"、"为本人融资租赁担保"）
↓
业务名去空白后精确等于 EXCLUDED_FULL  → 剔除（"贷款担保"/"保函"/"保理"/"信用证"/"贴现"）
↓
业务名去空白后以 EXCLUDED_PREFIX 开头  → 剔除（"贷款担保业务"、"对外担保项"、"对内担保"）
↓
业务名精确等于 LOAN_BIZ 或含"贷款"字样 → 纳入（兼容旧路径）
↓ 否则                               → 剔除
```

注：「业务名去空白」= `.replace(" ", "").replace("\u3000", "")`，兼容半角空格与全角空格。

### 2.4 单元测试

skill 仓库 `_debug/test_financing_lease_fix.py` 覆盖：
- DETAIL_ROW_RE 字符类扩展（业务名内允许含空格）
- 业务过滤 33 条新规用例（含 12 种融资租赁变体）
- EXCLUDED 复合表述不误伤回归（4 条）

跑法：

```bash
cd ~/.aily/workspace/skills/debt-trend-analysis
PYTHONPATH=scripts python3 scripts/<测试文件>.py
```

### 2.5 账户编号字符类扩展（v2.6 升级）

v2.5 之前所有账户编号正则均限定 `[LS]\d{4}-\d`（L = 未结清 loan、S = 已结清 settlement）。但部分人行报告（如湖州市供销石油的 B5363 授信机构 R0317-0 账户）使用 **R 前缀**，老规则会同时漏掉：

1. 信贷记录明细的 DETAIL_ROW_RE 主匹配 → 整条账户从 `accounts` 列表丢失
2. 附件1 快照的 SNAPSHOT_HDR_RE → 无法把账户绑到 snap，导致 snap 列表丢失

后果：报告日时点该账户余额系统性低估（典型 -36 万 / 单账户）。

**v2.6 修复**：DETAIL_ROW_RE / SNAPSHOT_HDR_RE / ACCOUNT_RE / BROKEN_ACCT_PREFIX_RE 四处字符类同步扩展为 `[LSR]`；R 账户在后续业务过滤、余额计算、机构配色上与 L/S 一视同仁。

## 3-5. 余额计算（v2.6 升级：3-priority 锚定算法）

对每个账户、每个月末时点 t：

### 优先级 A（推荐）：存量贷款的"放款日 → 最近余额变化日"线性模拟

```
若 t < 开立日                                 → 余额 = 0（贷款还没开）
若 snap.balance 与 snap.balance_change_date 均存在：
   若 t ≥ balance_change_date                  → 余额 = snap.balance（按当前快照保持到到期日）
   若 t ∈ [开立, balance_change_date]          → 余额 = amt + (snap.balance − amt) × (t − 开立)/(balance_change_date − 开立)
   若 t ≥ 到期日                               → 余额 = 0（按到期处理）
```

**原理**：征信附件1 的快照显式给出"当前余额"与"最近一次余额变化日期"——这是银行系统实际记录到的状态，比"开立日 → 到期日线性"更接近真实。t 在变化日之前用 amt → snap.balance 的线性段还原历史还款节奏；t 在变化日之后到到期日之间保持当前余额（保守：不再外推，假设到期前不额外还款）。

### 优先级 B：放款金额 = 快照余额（无变化日时退回到原 v2.5 行为）

```
若 snap.balance 存在但 balance_change_date 缺失，且 |snap.balance − amt| < 0.01
   → 余额 = amt（按还息到期还本假设；t > 到期日 → 0）
```

### 优先级 C（兜底）：snap 缺失 → "开立日 → 到期日线性"

```
若 snap 缺失 / snap.balance 缺失
   若 t ≥ 到期日                              → 余额 = 0
   若 t ∈ [开立, 到期]                        → 余额 = amt × (1 − (t − 开立)/(到期 − 开立))
```

### 已结清账户（v2.7 升级：不再以 is_closed 标志判定结算）

**v2.6 老逻辑（已废除）**：
```
if is_closed:
    if point >= last_repay_date: balance = 0
    elif last_repay_amt ≈ amt: balance = amt     # 一次性还本
    else: balance = amt × (1 − (t − 开立)/(last_repay − 开立))   # 错误：把"未结清账户"按线性归零
```

**v2.7 新逻辑（关键修复）**：
```
settlement_date = snap.last_repay_date or (is_closed and due_d)
if point >= settlement_date: balance = 0            # 真正结清 → 0
if is_closed and settlement_date is None: balance = 0   # 兜底

# 进入活动期
if is_lump_sum:                                    # |last_repay_amt - amt|/amt < 5% OR 提前结清
    balance = amt                                  # 在结算日之前保持放款金额

elif snap.balance_change_date:                     # 优先级 A
    balance = 线性 amt → snap.balance，变化日之后 = snap.balance

elif snap.balance ≈ amt:                           # 优先级 B
    balance = amt (point < settlement_date or due_d)

else:                                              # 优先级 C 兜底
    balance = 线性 amt → settlement_date/due_d
```

**v2.7 升级案例（湖州市供销石油 2025-11-08）**：脚本输出 3044 万、用户 ground truth 7358 万、偏差 -4313 万。根因是 9 笔「is_closed=True 但 last_repay_date 在 2025-11-08 之后」的账户（实际 2025-11-08 时点还在活动）被错误地按"已结清"线性归零：

| 账户 | 放款金额 | last_repay_date | v2.6 输出 | v2.7 输出 | 用户表 |
|---|---|---|---|---|---|
| L8092-0 | 500 | 2026-06-22 | 139.53 | 500 | 500 |
| L4211-0 | 350 | 2026-03-25 | 82.99 | 98.87（分期） | 109.38 |
| S2003-0 | 860 | 2026-05-14 | 397.48 | 860 | 860 |
| S7765-0 | 1540 | 2026-05-14 | 711.76 | 1540 | 1540 |
| S0271-0 | 300 | 2026-04-10 | 107.97 | 300 | 300 |
| S7086-0 | 440 | 2026-02-03 | 81.95 | 440 | 440 |
| S9641-0 | 960 | 2026-02-03 | 178.29 | 960 | 960 |
| S9066-0 | 1000 | 2025-12-01 | 2.75 | 1000 | 1000 |
| S4226-0 | 300 | 2025-12-01 | 0.92 | 300 | 300 |

**v2.7 升级后**：12 笔 active 账户中 9 笔完全对齐 ground truth；3 笔分期还本（L8064-0 / R0317-0 / L4211-0）受 snap.balance=0 + bcd=未来 限制走优先级 A 线性近似 ±10万；总偏差从 -4313 → -907 万（其中 -1000 万是用户表独有、PDF 无对应账户；+93 万是分期还本线性近似误差）。

**为何 is_lump_sum 阈值用相对误差 5%**：人行征信末笔实还常含少量利息（如 S2003-0 amt=860 万 / lra=862.64 万、相对 0.3%），用绝对值 0.5 万阈值会全部误判为非一次性、错误地走"amt→snap.balance=0 线性归零"。

**v2.7 限制**：分期还本账户仍按"amt → snap.balance 线性到 bcd"近似。若需按月精确还原，应从征信附件1 / 还款计划表取每月还本额 → 在脚本中扩展 per-month balance lookup。该优化纳入 v2.8 路线。

**v2.7 → v2.6 升级动机**：v2.6 用 balance_change_date 锚定，对 6 家湖州主体账户级偏差从 -544 万 / -36 万收敛到 0。但对「is_closed=True 但 last_repay_date 在分析时点之后」的账户仍系统性低估，v2.7 改用真实结算日 + 还本方式启发，对齐 ground truth。

### 已结清账户续贷占位识别（v2.7.1 升级：`last_repay_amt=0` 不算真结清）

v2.7 发布后用户回放第 6 页征信图，发现 `不见的 1000 万` 其实就是 **S8664-0**（流动资金贷款 · 无还本续贷 · open=2025-09-30 · last_repay_date=2025-09-30 · last_repay_amt=**0** · snap.balance=1000 · is_closed=False）。v2.7 在这种"is_closed=False 但 last_repay_date 落到分析时点之前"的边界情况下，会把 `snap.last_repay_date` 当结算日，导致 1000 万的存续负债被错误归零。

**v2.7 老逻辑缺陷**：
```
settlement_date = snap.last_repay_date or (is_closed and due_d)
# ← 当 is_closed=False 但 snap.last_repay_date 存在时仍会走到有 settlement_date
# ← 而 last_repay_amt=0 表明这是「无还本续贷」占位，不是真实结清
if point >= settlement_date: balance = 0  # 错！把 1000 万归零
```

**v2.7.1 关键修复**：
```
# 真结清条件：last_repay_date 存在 AND last_repay_amt > 0.01
is_real_repay = last_repay_amt_raw is not None and last_repay_amt_raw > 0.01
settlement_date = None
if snap and snap.get("last_repay_date") and is_real_repay:
    settlement_date = parse_date(snap["last_repay_date"])
if settlement_date is None and account["is_closed"] and due_d:
    settlement_date = due_d
# S8664-0：last_repay_amt=0 → is_real_repay=False → settlement_date=None
#       account.is_closed=False → settlement_date 仍为 None
#       分析时点 2025-10-08 ~ 2026-09-29：始终按 amt=1000 显示 ✅
```

**v2.7.1 验证（湖州市供销石油 2025-11-08 共 13 笔 active 负债）**：

| 账户 | 业务种类 | 放款金额 | 用户表余额 | v2.7 输出 | v2.7.1 输出 |
|---|---|---|---|---|---|
| L8092-0 | 流动资金 | 500 | 500 | 500 | 500 |
| L8064-0 | 流动资金 | 1000 | 1000（分期） | 1000 | 1000 |
| R0317-0 | 流动资金 | 360 | 360 | 360 | 360 |
| L4211-0 | 流动资金 | 350 | 109.38（分期） | 98.87 | 98.87 |
| S2003-0 | 流动资金 | 860 | 860 | 860 | 860 |
| S7765-0 | 流动资金 | 1540 | 1540 | 1540 | 1540 |
| S0271-0 | 流动资金 | 300 | 300 | 300 | 300 |
| S7086-0 | 流动资金 | 440 | 440 | 440 | 440 |
| S9641-0 | 流动资金 | 960 | 960 | 960 | 960 |
| S9066-0 | 流动资金 | 1000 | 1000 | 1000 | 1000 |
| **S8664-0** | **流动资金·无还本续贷** | **1000** | **1000** | **0** ❌ | **1000** ✅ |
| S4226-0 | 流动资金 | 300 | 300 | 300 | 300 |
| （其他已在 PDF 中的账户） | — | — | — | — | — |
| **合计** | — | — | **≈7361** | **3044** | **7453（与用户表偏差 +92）** |

**偏差变化**：v2.6 → v2.7 → v2.7.1 → 用户表
- v2.6: 3044 万 → -4313 万（错把 9 笔 active 归零）
- v2.7: 6454 万 → -907 万（修了 is_closed 误判，但漏 1000 万无还本续贷）
- v2.7.1: 7453 万 → **+92 万**（剩 92 万全部为 3 笔分期还本账户在 [open, bcd] 区间内的线性近似误差；用户口径"逻辑正确即可，细微差别不大"）

**v2.7.1 升级动机**：v2.7 解决了「is_closed=True 但 last_repay_date 在未来」的占位问题，但忽略了「is_closed=False 且 last_repay_amt=0」的另一种续贷占位场景。这两种占位必须区别对待：
- `is_closed=True, last_repay_amt=0` → `last_repay_date` 是最后实际日期，可能是"展示用 0"、需用 due_d 兜底
- `is_closed=False, last_repay_amt=0` → **必为无还本续贷占位**，不能当结清日

判定原则统一为：`is_real_repay = (last_repay_date 存在) AND (last_repay_amt > 0.01)` → 只有同时满足才有真实结清信号。

### 附件 1 快照表的 3 层标题 / 3 层数字结构（v2.7.2 升级：明确"倒数第二行 = 最近一次还款日期"）

用户反馈：附件 1 中每个账户的快照是 **3 行标题对应 3 行数字** 的结构：

```
┌─ 标题行 1（账户基础信息）───────────┐
│ 授信机构 / 业务种类 / 开立日期 / 到期日 / 币种 / 借款金额 / 发放形式
├─ 标题行 2（账户快照）───────────────┤
│ 担保方式 / 余额 / 余额变化日期 / 五级分类 / 五级分类认定日 / 逾期总额 / 逾期本金
│ [中间还有"最近一次还款日期"列在最右]
├─ 标题行 3（还款信息）───────────────┤
│ 逾期月数 / 最近一次约定还款日期 / 最近一次应还总额 / 最近一次实际还款日期
│ / 最近一次实还总额 / 最近一次还款形式 / 信息报告日期
└─ 数值行 3 行（按顺序与标题对应）────┘
```

**关键 3 个日期**（在 3 行数值中）：

| 数值行 | 字段 | 含义 | 重要性 |
|---|---|---|---|
| 数值行 1（top，对应标题行 1） | 开立日期 / 到期日 | 借据起止日 | 高（决定账户活动窗口）|
| **数值行 2（**倒数第二行**，对应标题行 2 末尾）** | **最近一次还款日期** | **最近一次实际还本结算日** | **高（决定账户是否已结清）** |
| 数值行 3（最下面，对应标题行 3 末尾） | 信息报告日期 | 金融机构上报人行的日期 | 低（分析时可忽略）|

**v2.7.2 修复**：之前 `extract_snapshot_latest` 把第一个 date-only 行存为 `snap["report_date"]`、把"最下面"行的第 3 个 token 存为 `snap["last_repay_date"]`，字段命名颠倒了——按用户的反馈，**第一个 date-only 行（PDF 抽取后表现为"    YYYY-MM-DD"前面带空格的独立行）才是"最近一次还款日期"**，最下面行最右列是"信息报告日期"。修正后字段映射：
- `snap["last_repay_date"]` ← 第一个 date-only 行（倒数第二行的日期）✓
- `snap["actual_repay_date"]` ← 最下面行的"最近一次实际还款日期"（通常与 last_repay_date 相同；若有 1 天差异，标识征信快照日 vs 银行实际结算日的偏差）
- `snap["info_report_date"]` ← 最下面行之后的另一个独立 date-only 行（与 last_repay_date 不同时才赋值；分析时通常不用）

**实证差异（湖州市供销石油 119 个账户中 49 个有 date-only 行的）**：
- 修复前 `snap["last_repay_date"]` 与"倒数第二行"日期不一致的账户：5 笔
  - S8664-0、S3208-0、S1160-0：lra=0（v2.7.1 加固已覆盖，不影响结清判断）
  - **S8767-0（lra=1002.35）**、**S7828-0（lra=1003.97）**：实际有真实还款的账户，最近一次还款日期被错放 1 天
- 修复后 5 笔全部对齐 → `last_repay_date` 准确指向"倒数第二行"

**对月结余额的影响**：13 笔 active 账户（湖州市供销石油 2025-11-30）结果完全一致（7434.99 万，偏差 +77 万），因为 v2.7.2 修复只动了 1 天偏差，**月结时点（每月 30/31 日）不在这 1 天窗口内**。但 v2.7.2 修复对日级分析和未来更细粒度的负债走势保留了正确语义。

### v2.7.3 升级：真结算判定收紧 + 时间窗口锚点改为最早报告日

**问题背景**：

v2.7.1 用 `is_real_repay = last_repay_amt > 0.01` 作为"真实还款"判定。问题是 5.97 万元的利息还款（lra/amt = 0.39%）也会被判为"真实还款"，导致账户在最近一次还款日之后被错误归零。

实证：6 份 PDF 中有 21 笔账户在 2026/07 月结有余额、2026/08 月结变 0。其中：
- 18 笔 lra/amt < 1%（仅利息还款）
- 2 笔 1% < lra/amt < 10%（分期还本中）
- 1 笔 10% < lra/amt < 50%（分期还本中）
- 4 笔 lra/amt = 100%+（真一次性结清）

**v2.7.3 修正 1：settlement_date 判定收紧**（`compute_balance_at` 函数中）：

```python
# 真结算的两种情况（v2.7.3）：
#   A) 一次性还本 / 到期还本：|lra - amt| / amt < 5%（最后一笔 ≈ 放款金额）
#   B) 提前结清：lrd < due_d 且 lra / amt > 0.5（提前还了至少一半本金）
# 其他情况（lra 极小、lrd 接近 due_d）→ 不算结算，账户仍在活动期
settlement_date = None
if snap:
    lrd_raw = snap.get("last_repay_date")
    lra_raw = snap.get("last_repay_amt")
    if lrd_raw and lra_raw is not None and lra_raw > 0.01 and amt > 0:
        lrd_parsed = parse_date(lrd_raw)
        if abs(lra_raw - amt) / amt < 0.05:
            settlement_date = lrd_parsed
        elif due_d and lrd_parsed < due_d and lra_raw / amt > 0.5:
            settlement_date = lrd_parsed
        # else: 仅利息还款 / 分期还本中 → 不算结算
```

**v2.7.3 修正 2：is_lump_sum 提前结清判断加 50% 本金门槛**：

```python
# v2.7.1: 提前结清判定用 settlement_date < due_d（过宽）
# v2.7.3: 必须 last_repay_amt / amt > 0.5 才认作"提前结清"
is_lump_sum = False
if last_repay_amt is not None and amt > 0 and abs(last_repay_amt - amt) / amt < 0.05:
    is_lump_sum = True
elif (
    last_repay_amt is not None
    and amt > 0
    and settlement_date is not None
    and due_d
    and settlement_date < due_d
    and last_repay_amt / amt > 0.5
):
    is_lump_sum = True
```

**v2.7.3 修正 3：时间窗口锚点改为"几份征信的最早报告日"**（用户的明确要求）：

```python
def derive_window_from_pdfs(per_pdf: dict):
    """取 per_pdf 中各 PDF 报告日（report_date）的最早一天为锚点。
    end = 锚点月份上一月底，start = end - 24 个月。
    """
    report_dates = []
    for name, val in per_pdf.items():
        _, _, rdate = accs_snapshots_report_date(val)
        if rdate:
            rd = parse_date(rdate)
            if rd: report_dates.append(rd)
    if not report_dates: return None, None
    earliest = min(report_dates)
    end_y, end_m = previous_month(earliest.year, earliest.month)
    end = last_day_of_month(end_y, end_m)
    start_y, start_m = subtract_months(end_y, end_m, 24)
    start = last_day_of_month(start_y, start_m)
    return start, end
```

例：6 份 PDF 报告日均为 2026-09-16 → earliest = 2026-09-16 → end = 2026-08-31, start = 2024-08-31（共 25 个月时点）。

**v2.7.3 修正 4：用户的"到期日已过但余额仍存"语义**：

如果 snap.balance > 0（征信报告日有未结清余额），账户视为仍在活动期；即使 due_date 已过、即使 last_repay_date < point，只要 last_repay_amt 不是 ≈ amt（即不是真结算），就用 snap.balance 锚定余额，**不归零**。

**实证对比（湖州 6 主体 2026/08 月结余额）**：

| 类别 | v2.7.1 / v2.7.2 修复前 | v2.7.3 修复后 |
|---|---|---|
| 6 主体总余额 | 8,130.00 万 | 28,744.27 万 |
| 2026/07 → 2026/08 差额 | -18,918.90 万 | -1,499.68 万 |
| 真结算账户下降 | 不区分 | 4 笔（S1057/S1270/S5568/S9533）合计 2,550 万 |
| 误杀账户 | 18 笔 lra<1% + 2 笔分期还本 | 0 笔 |

修复后 2026/08 总余额 28,744.27 万，其中 26,270 万与 2026/07 一致（snap.balance 完全保留），2,550 万为 4 笔真结算账户的合理下降，剩 76 万为分期还本的线性近似。

## 6. 明细表

- 第一列 = 主体名称
- 后续列 = `yyyy/mm` 格式的月底时点
- 最下一行 = 全部主体的合计
- 最右一列 = 该主体的合计

## 7. 双柱形图输出（详见规则 10）

## 8. 多主体并表

- N 份 PDF 各自解析 → 各自的账户 + 快照
- 跨主体的同一机构编号在图上**使用同一颜色**
- 表格按主体分行展示，合计行在最下方
- 默认按 `--names` 给定的顺序排序，否则按 PDF 路径

## 9. 征信报告出具日备注

- 自动从 PDF 首部抽取 `报告时间：YYYY-MM-DDTHH:MM:SS` 字段（如未识别则该主体不显示日期）
- **表格**：第一列单元格在主体名 + 单位下方加一行 `报告日：YYYY-MM-DD`
- **图表**：不再重复显示报告日（避免冗余）
- 用途：让审阅者一眼看到每份报告是何时出具的（不同主体可能不同时段拉取，避免数据口径混淆）

## 10. 双柱形图输出

合并图 PNG 默认从上到下三段：明细表 → 按机构堆积柱形图 → 按主体分组柱形图。

### 10.1 按机构堆积柱形图（第二段）

- 每根柱子代表一个时点（月底）
- 柱子按授信机构编号堆叠，**同机构同色**（跨主体统一配色）
- 柱子顶端标注当月总负债（万元，保留整数）
- Y 轴 = 负债余额（万元），X 轴 = yyyy/mm
- 图例（右侧）显示所有出现过的机构编号
- 适用：跨主体看某家机构的总敞口变化

### 10.2 按主体分组柱形图（第三段）

- 每个时点一组柱子，每组内按主体并排
- 不同主体用不同颜色（同一主体跨月份颜色一致）
- 柱子顶端标注当月总负债（万元，保留整数），便于与机构图横向对照
- 图例（右侧）显示所有出现过的查询主体
- 适用：直接看每个主体在某时点的负债水平，便于主体间对比

---

# 个人版专属规则

## 11. 个人版 section 状态机与业务过滤

个人版 PDF 的正文由四个并列 section 组成：

| section | 内容 | 处理 |
|---|---|---|
| **信用卡** | 贷记卡/准贷记卡账户 | **自然排除**（仅收集「贷款」和「其他业务」） |
| **贷款** | 各类贷款账户 | **纳入**（再按规则 11 过滤） |
| **其他业务** | 银行授信 / 融资租赁等 | **纳入**（再按规则 11 过滤） |
| **相关还款责任信息** | 为他人提供的担保 | **自然排除** |

实现逻辑：

```python
state = "info"
for line in lines:
    s = line.strip()
    if s == "信用卡":                state = "credit_card"; continue
    if s == "贷款":                  state = "loan";         continue
    if s == "其他业务":              state = "other_biz";    continue
    if "相关还款责任信息" in s:      state = "related_resp"; continue
    if s.startswith("非信贷交易") or s.startswith("查询记录") or s.startswith("公共记录"):
                                     state = "end";          continue
    if state in ("loan", "other_biz"):
        section_lines.append(line)
```

### 11.1 个人住房商业贷款 < 100 万元 → 跳过

```python
filtered = [a for a in accounts if not (
    a["biz_type"] == "个人住房商业贷款" and a["amount"] < PERSONAL_HOUSING_LIMIT_WAN
)]
# PERSONAL_HOUSING_LIMIT_WAN = 100  # 万元
```

**金额口径**：个人版 amount 已在提取时 ÷10000 转换为万元，因此阈值 100 万元 = 数字 100（万元）。

### 11.2 个人汽车消费贷款累计笔数判定

```python
auto_count = sum(1 for a in filtered if a["biz_type"] == "个人汽车消费贷款")
if 0 < auto_count <= PERSONAL_AUTO_THRESHOLD:
    filtered = [a for a in filtered if a["biz_type"] != "个人汽车消费贷款"]
# PERSONAL_AUTO_THRESHOLD = 5
```

| 累计笔数 | 处理 |
|---|---|
| 0 笔 | 无需处理 |
| 1 ~ 5 笔 | **全部跳过**（判定为小额日常购车，非经营性负债） |
| > 5 笔 | **全部纳入**（判定为经营性 / 商用车 / 资金周转） |

## 12. 银行授信式账户（循环授信）

个人版独有"为...授信"句式：

```
某银行 2024年05月06日 为本人消费授信，额度100,000.00元（人民币），
授信有效期至 2027年05月06日；截至 2024年05月，信用额度100,000.00元（人民币），余额...元
```

- 识别关键词 `授信` → `is_revolving=True`
- 无明确到期日（"额度有效期"非贷款到期）→ 余额按当前快照保持
- `compute_balance_at()` 中的处理：

```python
if account.get("revolving"):
    if snap and snap.get("balance") is not None:
        return snap["balance"]
    return 0.0
```

## 13. 个人版金额单位换算

个人版 PDF 中账户表述：`X元（人民币）`；脚本提取时统一执行 `÷10000`：

| 分支 | 处理 |
|---|---|
| 发放式（`发放的X元（人民币）...`） | `amount = _pamt(amount_str) / 10000` |
| 授信式（`为...授信...信用额度X元（人民币）...余额Y`） | `balance = _pamt(balance_str) / 10000` |
| 办理式（`办理的X元（人民币）...`） | `amount = _pamt(amount_str) / 10000` |

**为何 ÷10000**：与企业版（金额单位已经是「万元」）对齐，避免图表 Y 轴上个人 / 企业 数量级差 10000 倍。

## 14. 个人版解析的 3 种动词分支

个人版"贷款"和"其他业务" section 中的账户有 3 种表述动词：

| 动词 | 典型模板 | 例 |
|---|---|---|
| **发放的** | `机构名发放的X元（人民币）业务种类，截止YYYY年MM月DD日到期。截至YYYY年MM月，余额X。` | `某银行发放的X元（人民币）个人汽车消费贷款，YYYY年MM月DD日到期。` |
| **授信**（循环授信） | `机构名为本人/家庭消费授信，额度有效期至YYYY年MM月DD日；截至YYYY年MM月，信用额度X元（人民币），余额Y。` | `某银行为本人消费授信，额度有效期至2027年05月06日；截至2026年04月，信用额度100,000.00元（人民币），余额50,000.00。` |
| **办理**（其他业务） | `机构名办理的X元（人民币）业务种类，YYYY年MM月已结清。` | `远东宏信普惠融资租赁办理的100,000元（人民币）融资租赁，2025年11月已结清。` |

每种分支独立正则匹配，互不冲突。

---

# 完整规则速查表

| # | 规则 |
|---|---|
| 1 | 默认窗口 = end = 上一个月月底；start = end - 24 月；可 `--start`/`--end`/`--analysis-date` 覆盖 |
| 2 | 业务过滤（企业版）：剔除信用证/贴现/对外担保/保函/保理；银行承兑按敞口计算 |
| 3 | 余额规则 1：放款金额 = 快照余额 → 按放款金额保持 |
| 4 | 余额规则 2：不等 → 借款期间线性偿还本金 |
| 5 | 已结清 → 附件1 第一块快照的"最近一次实际还款日"作为结清日 |
| 6 | 明细表：主体 × 时点 + 合计行 + 合计列 |
| 7 | 双柱形图输出（按机构 / 按主体） |
| 8 | 多主体并表，同一机构编号跨主体同色 |
| **9** | 报告出具日显示在第一列主体名下方第三行 |
| **10** | 个人版 section 状态机：仅「贷款」+「其他业务」纳入；「信用卡」「相关还款责任信息」自然排除 |
| **11** | 个人版业务过滤：① 住房 < 100 万元 → 跳过；② 汽车消费累计 ≤ 5 笔 → 全部跳过；> 5 笔 → 全部纳入 |
| **12** | 个人版循环授信账户：按当前快照余额延续，无到期日 |
| **13** | 个人版金额单位 ÷10000 → 万元，与企业版对齐 |
| **14** | 个人版 3 种动词分支（发放的 / 授信 / 办理的）独立正则匹配 |
| **2.5** | 业务过滤加固（防漏记融资租赁）：EXCLUDED 精确匹配 + LOAN_KEYWORDS_SUBSTR 子串包含 + EXCLUDED_BIZ_PREFIX 前缀匹配，详见 §2.2 |
| **2.6** | 账户编号字符类扩展：`[LS]` → `[LSR]`，覆盖部分人行报告使用 R 前缀的未结清贷款账户；DETAIL_ROW_RE / SNAPSHOT_HDR_RE / ACCOUNT_RE / BROKEN_ACCT_PREFIX_RE 同步扩展 |