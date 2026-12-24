# 附录 A.8：标准数据结构参考

> **定位**：第 2.2.2 章"标准数据结构定义"的技术支撑文档。AI 在数据格式转换时按需查阅。
> **读者**：AI Agent
> **加载提示**：按需查阅具体字段定义，不需要预加载。

---

## A.8.1 标准科目余额表（Trial Balance）

### 完整表头

科目编码, 科目名称, 辅助核算类型, 期初借方, 期初贷方, 本期借方, 本期贷方, 期末借方, 期末贷方

### 字段说明

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `科目编码` | string | ✅ | 客户原始科目编码（映射前的编码） |
| `科目名称` | string | ✅ | 客户原始科目名称（映射前的名称） |
| `辅助核算类型` | string | — | `客户` / `供应商` / `部门` / `项目` / `null` |
| `期初借方` | number | ✅ | 期初余额在借方的金额，无则为 `0.00` |
| `期初贷方` | number | ✅ | 期初余额在贷方的金额，无则为 `0.00` |
| `本期借方` | number | ✅ | 本期累计借方发生额 |
| `本期贷方` | number | ✅ | 本期累计贷方发生额 |
| `期末借方` | number | ✅ | 期末余额在借方的金额 |
| `期末贷方` | number | ✅ | 期末余额在贷方的金额 |

### 各来源软件的列映射

#### 金蝶 KIS → 标准

| 金蝶字段 | 标准字段 | 转换规则 |
|---|---|---|
| `t_Account.FNumber` | `科目编码` | 直接复制 |
| `t_Account.FName` | `科目名称` | 直接复制 |
| `t_Balance.FBeginBalance` | `期初借方` | `> 0` 取值，`< 0` 取 `0` |
| `t_Balance.FBeginBalance` | `期初贷方` | `< 0` 取绝对值，`> 0` 取 `0` |
| `t_Balance.FDebit` | `本期借方` | 直接复制 |
| `t_Balance.FCredit` | `本期贷方` | 直接复制 |
| `t_Balance.FEndBalance` | `期末借方` | `> 0` 取值，`< 0` 取 `0` |
| `t_Balance.FEndBalance` | `期末贷方` | `< 0` 取绝对值，`> 0` 取 `0` |

#### 用友 GL_accsum → 标准

| 用友字段 | 标准字段 | 说明 |
|---|---|---|
| `ccode` | 科目编码 | 用友科目编码 |
| `mb` | 期初借方 | `> 0` 时 |
| `mc` | 期初贷方 | `> 0` 时 |
| `md` | 本期借方 | 累计发生额 |
| `mc` (period) | 本期贷方 | 累计发生额 |
| `me` | 期末余额 | 需拆分借贷方 |

### 转换逻辑伪代码（金蝶）

def convert_kingdee_balance(row):

"""金蝶 t_Balance 行 → 标准科目余额表行"""

return {

'科目编码': row['FNumber'],

'科目名称': row['FName'],

'辅助核算类型': None, # t_Balance 不直接包含辅助核算信息

'期初借方': max(row['FBeginBalance'], 0),

'期初贷方': max(-row['FBeginBalance'], 0),

'本期借方': row['FDebit'],

'本期贷方': row['FCredit'],

'期末借方': max(row['FEndBalance'], 0),

'期末贷方': max(-row['FEndBalance'], 0),

}

### 示例数据

| 科目编码 | 科目名称 | 辅助核算类型 | 期初借方 | 期初贷方 | 本期借方 | 本期贷方 | 期末借方 | 期末贷方 |
|---|---|---|---|---|---|---|---|---|
| 1001 | 库存现金 | null | 0.00 | 0.00 | 50000.00 | 48000.00 | 2000.00 | 0.00 |
| 1002 | 银行存款 | null | 744355.79 | 0.00 | 6139558.00 | 6167932.32 | 715981.47 | 0.00 |
| 1131 | 应收账款 | 客户 | 0.00 | 48782770.00 | 11145162.42 | 13408702.42 | 0.00 | 46493657.04 |
| 2121 | 应付账款 | 供应商 | 0.00 | 53198253.64 | 14108396.52 | 11920074.04 | 0.00 | 51009931.16 |

### 平衡验证

# 期初平衡验证

期初借方合计 = sum(row['期初借方'] for row in tb_data)

期初贷方合计 = sum(row['期初贷方'] for row in tb_data)

assert abs(期初借方合计 - 期初贷方合计) < 0.01, f"期初不平衡: 差额={abs(期初借方合计-期初贷方合计):.2f}"

# 期末平衡验证

期末借方合计 = sum(row['期末借方'] for row in tb_data)

期末贷方合计 = sum(row['期末贷方'] for row in tb_data)

assert abs(期末借方合计 - 期末贷方合计) < 0.01, f"期末不平衡: 差额={abs(期末借方合计-期末贷方合计):.2f}"

---

## A.8.2 标准序时账（Journal Entries）

### 基础表头

年, 月, 日, 凭证号, 凭证类型, 摘要, 科目编码, 科目名称, 借方发生额, 贷方发生额

### 扩展表头（含辅助核算）

年, 月, 日, 凭证号, 凭证类型, 摘要, 科目编码, 科目名称, 辅助核算类型, 辅助核算编码, 辅助核算名称, 借方发生额, 贷方发生额

### 字段说明

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `年` | int | ✅ | 会计年度（如 `2025`） |
| `月` | int | ✅ | 会计月份（1-12） |
| `日` | int | ✅ | 记账日期 |
| `凭证号` | string | ✅ | 如 `记-0001` |
| `凭证类型` | string | — | `记`（记账）/ `转`（转账）/ `收`（收款）/ `付`（付款） |
| `摘要` | string | ✅ | 凭证摘要 |
| `科目编码` | string | ✅ | 客户原始科目编码 |
| `科目名称` | string | ✅ | 客户原始科目名称 |
| `辅助核算类型` | string | — | `客户`/`供应商`/`部门`/`项目`/`null` |
| `辅助核算编码` | string | — | 辅助核算对象编码 |
| `辅助核算名称` | string | — | 辅助核算对象名称 |
| `借方发生额` | number | ✅ | 本行借方金额，无则为 `0.00` |
| `贷方发生额` | number | ✅ | 本行贷方金额，无则为 `0.00` |

### 生成逻辑（金蝶）

# 从金蝶 t_Voucher + t_VoucherEntry 关联生成序时账

SELECT

v.FYear AS 年,

v.FPeriod AS 月,

DAY(v.FDate) AS 日,

CONCAT('记-', FORMAT(v.FVoucherID, '0000')) AS 凭证号,

'记' AS 凭证类型,

e.FExplanation AS 摘要,

a.FNumber AS 科目编码,

a.FName AS 科目名称,

e.FDebit AS 借方发生额,

e.FCredit AS 贷方发生额

FROM t_Voucher v

JOIN t_VoucherEntry e ON v.FVoucherID = e.FVoucherID

JOIN t_Account a ON e.FAccountID = a.FAccountID

WHERE v.FYear = 2025

ORDER BY v.FPeriod, v.FDate, v.FVoucherID

### 示例数据

| 年 | 月 | 日 | 凭证号 | 摘要 | 科目编码 | 科目名称 | 借方发生额 | 贷方发生额 |
|---|---|---|---|---|---|---|---|---|
| 2025 | 1 | 5 | 记-0001 | 收到货款 | 1002 | 银行存款 | 100000.00 | 0.00 |
| 2025 | 1 | 5 | 记-0001 | 收到货款 | 1131 | 应收账款 | 0.00 | 100000.00 |

---

## A.8.3 辅助核算明细结构

### 客商辅助核算

用于应收/应付/预收/预付等往来科目。

| 凭证号 | 科目编码 | 科目名称 | 辅助核算类型 | 辅助核算编码 | 辅助核算名称 | 借方发生额 | 贷方发生额 |
|---|---|---|---|---|---|---|---|
| 记-001 | 1131 | 应收账款 | 客户 | C001 | XX公司 | 50000.00 | 0.00 |

### 部门辅助核算

用于费用/成本等科目。

| 凭证号 | 科目编码 | 科目名称 | 辅助核算类型 | 辅助核算编码 | 辅助核算名称 | 借方发生额 | 贷方发生额 |
|---|---|---|---|---|---|---|---|
| 记-002 | 5502 | 管理费用 | 部门 | D01 | 管理部 | 5000.00 | 0.00 |

### 提取逻辑（金蝶）

# 通过 t_Item 表关联获取辅助核算名称

# t_Item.FItemClassID 区分：1=客户, 2=供应商, 3=部门, 4=项目 等

SELECT

e.FVoucherID,

a.FNumber AS 科目编码,

a.FName AS 科目名称,

CASE i.FItemClassID

WHEN 1 THEN '客户'

WHEN 2 THEN '供应商'

WHEN 3 THEN '部门'

WHEN 4 THEN '项目'

END AS 辅助核算类型,

i.FNumber AS 辅助核算编码,

i.FName AS 辅助核算名称,

e.FDebit AS 借方发生额,

e.FCredit AS 贷方发生额

FROM t_VoucherEntry e

JOIN t_Account a ON e.FAccountID = a.FAccountID

LEFT JOIN t_Item i ON e.FItemID = i.FItemID

WHERE e.FItemID IS NOT NULL

---

## A.8.4 金额列转换规则

### 总则

1. **金额字段必须为数字**，不能包含逗号、货币符号、空格
2. **空值统一填充为 ****`0.00`**，不能留 `null` 或空字符串
3. **精度**：保留两位小数（`Decimal(18, 2)`）
4. **负数处理**：余额负数应拆分为借贷方（如 `FEndBalance = -5000` → 期末贷方 = 5000）

### 常见数据清洗场景

| 场景 | 原始值 | 标准值 | 处理方式 |
|---|---|---|---|
| 千分位逗号 | `"10,000.00"` | `10000.00` | `replace(',', '')` |
| 空字符串 | `""` | `0.00` | 填充 |
| null | `null` | `0.00` | 填充 |
| 人民币符号 | `"¥50,000"` | `50000.00` | 去除 `¥` 和 `,` |
| 负余额 | `-5000.00` | 期末贷方 `5000.00` | 拆分借贷方 |

---

## A.8.5 金蝶 K3（GRASP20）→ 标准结构列映射（2026-12 实测）

> 来源：示例企业 2026 年度审计金蝶 K3（GRASP20）账套还原实测；表名/字段名见附录 A.7.9。标准表头沿用 A.8.1 / A.8.2 / A.8.3。

### A.8.5.1 科目余额表（T_CW_AccountSum + atypecw → 标准 A.8.1）

| 标准字段 | 金蝶 K3 字段 | 转换规则 |
|---|---|---|
| `科目编码` | `atypecw.UserCode` | 直接复制（如 1001、100200001）；不要用内部码 `typeId` |
| `科目名称` | `atypecw.FullName` | 直接复制 |
| `辅助核算类型` | `atypecw.CheckBtype` / `CheckClient` / `CheckDep` / `CheckEtype` / `CheckMtype` | CheckBtype=1 → 往来单位（再按 `Btype.isclient` 判客户/供应商）；CheckClient=1 → 客户；其余标志按需映射；本客户仅启用往来/客户 |
| `期初借方` | 上年 12 月 `DebitTTLTotal`（首年派生） | 借/贷分列拆分。K3 的 AccountSum 无期初字段：首年非损益类 `signed_open = (DebitTTLTotal−LendTTLTotal) − (DebitTotal−LendTotal)`；损益类与 4103 置 0。以后年度取上年 12 月期末 |
| `期初贷方` | 上年 12 月 `LendTTLTotal` | 同上 |
| `本期借方` | `SUM(T_CW_AccountSum.DebitTotal)`（该年度各月） | 注意：该列**不含「结转损益」凭证** |
| `本期贷方` | `SUM(T_CW_AccountSum.LendTotal)` | 同上 |
| `期末借方` | 末月 `DebitTTLTotal` | 含结转后的余额 |
| `期末贷方` | 末月 `LendTTLTotal` | 同上 |

- 级次：`atypecw.leveal−1`（K3 leveal 0=根、1=类别（资产类等，不是科目）、2=一级科目、3=二级…）；父科目=`parid` 的 `UserCode`；是否末级=无未删除子科目。
- 全级次含父级，不能整表求和；试算平衡用末级与一级两套口径（见 A.7.9.5）。
- 三张余额表：全级次（leveal≥2 全部有余额科目）、1 级（leveal=2）、按月（科目×Period，期初=上期期末，首月=年度期初）。

### A.8.5.2 序时账（T_CW_Dlyndx + T_CW_Dly → 标准 A.8.2）

| 标准字段 | 金蝶 K3 字段 | 转换规则 |
|---|---|---|
| `年` / `月` / `日` | `T_CW_Dlyndx.Date`（nvarchar `YYYY-MM-DD`） / `period`（YYYYMM） | 拆年/月/日；期间写 `YYYY-MM` |
| `凭证号` | `'记-' + VoucherNo` | VoucherNo 期内唯一；VchType 0 与 125 共用序列 |
| `凭证类型` | `VchType` | 0=记账凭证；125=会计凭证（机制：固定资产增加/折旧/结转损益）；不是 1..9 |
| `摘要` | `T_CW_Dlyndx.summary` | 直接复制 |
| `科目编码` / `科目名称` | `T_CW_Dly.atypeid` → `atypecw.UserCode / FullName` | 用映射表，避免漏科目 |
| `辅助核算类型` | `T_CW_Dly.btypeid` → `Btype.isclient` | 1=客户，0=供应商；空则空 |
| `辅助核算编码` / `辅助核算名称` | `T_CW_Dly.btypeid` → `Btype.FullName` | 空值写空 |
| `借方发生额` | `T_CW_Dly.debittotal` | **原符号保留（红字为负）**，不取绝对值 |
| `贷方发生额` | `T_CW_Dly.lendtotal` | 同上 |
| `制单人` / `审核人` | `InputNo` / `checke` → `Employee.FullName` | 有则取，可附编码 |
| `记账状态` | `draft` | 2=已记账；0/1=未记账（本次两库全部为 2） |

- 行排序：`period, VoucherNo, dlyorder`；可加 `Vchcode`（凭证内部号）、`dlyorder`（行号）留痕。
- `VchType=125` 的凭证同样以 `记-N` 编号显示（与历史 2025年账套.xlsx / ecpa 一致）。
- 凭证行合计必须借贷相等（A 校验）；与余额表逐科目勾稽时**剔除 ****`summary='结转损益'`**** 的凭证**（A.7.9.5）。

### A.8.5.3 辅助核算（T_CW_Atodini + T_CW_Dly → 标准 A.8.3）

| 标准字段 | 金蝶 K3 字段 | 转换规则 |
|---|---|---|
| `辅助核算类型` | 科目 `CheckBtype=1` → 往来单位（Btype.isclient 1 客户/0 供应商）；`CheckClient=1` → 客户 | 两套标志都指向 Btype 档案 |
| `辅助核算编码` | `T_CW_Atodini.btypeid`（CheckBtype 科目）或 `clientid`（CheckClient 科目）；发生额取 `T_CW_Dly.btypeid` | 直接复制（如 00103） |
| `辅助核算名称` | `Btype.FullName` | 直接复制 |
| `期初借方` / `期初贷方` | `T_CW_Atodini.debitttl00 / lendttl00` | 原始两列可为负数，按“借−贷”符号拆分为借/贷；不要用 `debitttl/lendttl` |
| `本期借方` / `本期贷方` | `T_CW_Dly` 按 `atypeid + btypeid` 汇总 `debittotal / lendtotal`（年度） | 直接 |
| `期末借方` / `期末贷方` | 期初 + 本期借 − 本期贷 | 应与科目余额表期末一致（本次 4 个有明细往来科目 4/4 差 0.00） |

- 明细账：`T_CW_Dly` 按 `atypeid + btypeid` 分组，按 `period, Date, VoucherNo, dlyorder` 排序，滚动余额 = 期初（有符号）+ 累计（借−贷）；余额方向按正借/负贷。
- 2026 年初 = 2025 年末（= 2025 年 Atodini 期初 + 2025 年 Dly 借−贷）。
- 无 `btypeid` 的行（如数量金额期初）不入往来辅助账；无往来明细的 CheckBtype 科目（预付账款等）在说明中注明余额为 0。

### A.8.5.4 固定资产（T_GD_* → 标准外延表，供参考）

| 标准字段 | 金蝶 K3 字段 | 转换规则 |
|---|---|---|
| 资产编码 | `T_GD_FixDetail.usercode` | IsBaseInfo=0 一行/卡 |
| 资产名称 / 规格 | `Fullname` / `Stand` | 直接 |
| 类别 | `FixTypeID` → `T_GD_FixBasic`（mode=1）的 Fullname | 直接 |
| 使用部门 | `DepartmentID` → `Department.rec` 的 FullName | **注意是 rec 不是 typeId** |
| 原值 | `oriTotal` | IsBaseInfo=0 |
| 累计折旧（年末） | `Hisdep`（最新）− Σ `T_GD_FixDepDetail.Total`（年末后至最新） | 最新状态倒推，不是年末快照 |
| 净值 | `oriTotal − 累计折旧(年末)` | 计算 |
| 残值率 / 残值 / 月折旧额 | `Pvalrate` / `pvalue` / `monthdep` | 直接 |
| 使用年限 / 已提期数 | `pmonth` / `Amonth`（年末倒推） | 月数 |
| 本期折旧 | `T_GD_FixDepDetail.Total` 按 `fixCode`（= 卡片 `IsBaseInfo=0` 的 `vchcode`）与 `period` 年度汇总 | 与总账 `T_CW_Dly 0000100602` 贷方比对，差异单列 |
| 购入/开始使用日期 | `date` | 直接 |
| 变动方式 / 状态 | `Addminus` / `StateID` → `T_GD_FixBasic`（mode=2 / 3） | 直接 |
| 数量 | 无字段（`Debitqty/Lendqty` 全 0） | 置空；附属设备见 `T_GD_FixSide` |
| 折旧费用科目 | `depatypeid` → `atypecw.typeId` | 映射为科目编码+名称 |

---
