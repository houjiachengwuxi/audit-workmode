# 附录 A.7：账套获取技术参考

> **定位**：第 2.2.1 章"账套获取与格式识别"的技术支撑文档。AI 在执行账套还原和数据导出时按需查阅。
> **读者**：AI Agent
> **加载提示**：仅当遇到具体技术问题时查阅，不需要预加载。

---

## A.7.1 常见财务软件格式识别

| 财务软件 | 备份格式 | 数据库类型 | 处理方法 |
|---|---|---|---|
| 金蝶 KIS Pro | `.bak` | SQL Server | 还原到 SQL Server → 导出 CSV |
| 金蝶 K3 | `.bak` | SQL Server | 同上 |
| 用友 U8 | `.bak` / `.mdf` | SQL Server | 同上 |
| 用友 T3/T6 | `.bak` | SQL Server Express | 同上 |
| 管家婆 | `.mdb` / `.accdb` | Access | 直接用 pandas 读取 |
| 用友畅捷通 T3 普及版 | `.ZTT`（实为 Access/Jet） | Access (Jet) | pyodbc + Microsoft Access Driver 读取（见 A.7.7） |
| 小型软件 | `.xls` / `.xlsx` / `.csv` | 无 | 直接读取 |

**识别决策树**：

文件扩展名？

├── .bak → SQL Server 备份（金蝶/用友）

│ └── 需确认本地 SQL Server 是否可用

├── .mdb / .accdb → Access 数据库（管家婆等）

│ └── 可直接用 pandas 读取

├── .ztt（或自定义扩展名，但 `file` 识别为 Microsoft Access Database / 头部含 "Standard Jet DB"）→ 用友畅捷通 T3 普及版 Access 后台账套

│ └── 复制为 .mdb 后用 pyodbc + Microsoft Access Driver 读取（见 A.7.7）

├── .xlsx / .xls → Excel 直接导出

│ └── 检查是否为多个 sheet（需指定工作表名）

└── .csv → CSV 直接读取

└── 检查编码（UTF-8 / GBK / UTF-8-BOM）

---

## A.7.2 SQL Server 备份还原完整流程

### 前置条件

- 本地安装 SQL Server（Express 版即可）
- 安装 ODBC Driver 17 for SQL Server
- 安装 pyodbc（`pip install pyodbc`）

### 步骤 1：复制备份文件到无中文路径

import shutil

# SQL Server 不支持中文路径！必须先复制到纯英文路径

src = '用户提供的路径/账套.bak'

dst = 'C:/temp_sql/kingdee.bak'

import os

os.makedirs('C:/temp_sql', exist_ok=True)

shutil.copy2(src, dst)

print(f'已复制到: {dst}')

### 步骤 2：连接 SQL Server

import pyodbc

conn = pyodbc.connect(

r'DRIVER={ODBC Driver 17 for SQL Server};'

r'SERVER=.\SQLEXPRESS;'

r'DATABASE=master;'

r'Trusted_Connection=yes;',

autocommit=True # RESTORE 需要 autocommit

)

cursor = conn.cursor()

### 步骤 3：查看备份文件的逻辑名

cursor.execute("RESTORE FILELISTONLY FROM DISK = 'C:/temp_sql/kingdee.bak'")

rows = cursor.fetchall()

for row in rows:

print(f'逻辑名: {row[0]}, 类型: {row[2]}')

# row[0] = LogicalName（如 KingdeeKIS_Data、KingdeeKIS_Log）

# row[1] = PhysicalName

# row[2] = Type（D=数据, L=日志）

### 步骤 4：还原数据库

# 获取 SQL Server 数据目录

cursor.execute("SELECT physical_name FROM sys.master_files WHERE database_id = DB_ID('master')")

master_path = cursor.fetchone()[0]

data_dir = os.path.dirname(master_path) # 如 E:\MSSQL\DATA

# 从步骤 3 的输出中获取逻辑名

data_logical = 'KingdeeKIS_Data' # 从步骤3获取

log_logical = 'KingdeeKIS_Log' # 从步骤3获取

db_name = 'KingdeeKIS_Audit'

cursor.execute(f"""

RESTORE DATABASE [{db_name}]

FROM DISK = 'C:/temp_sql/kingdee.bak'

WITH REPLACE, RECOVERY,

MOVE '{data_logical}' TO '{data_dir}\\{db_name}.mdf',

MOVE '{log_logical}' TO '{data_dir}\\{db_name}_log.ldf'

""")

print(f'数据库 {db_name} 还原成功')

### 常见错误处理

| 错误 | 原因 | 解决方法 |
|---|---|---|
| "无法打开备份设备" | 中文路径 | 复制到 `C:\temp_sql\` |
| "操作系统错误 5（拒绝访问）" | 权限不足 | 以管理员运行 |
| "RESTORE 无法处理数据库" | 数据库正在使用 | 先执行 `ALTER DATABASE [xxx] SET SINGLE_USER WITH ROLLBACK IMMEDIATE` |
| "ODBC Driver 17 not found" | 未安装驱动 | 下载安装 [ODBC Driver 17 for SQL Server](https://aka.ms/downloadmsodbcsql) |

---

## A.7.3 金蝶 KIS 数据库表结构

### 核心表

| 表名 | 说明 | 关键字段 |
|---|---|---|
| `t_Account` | 科目表 | `FAccountID`, `FNumber`（编码）, `FName`（名称）, `FDC`（0=借/1=贷）, `FGroupID`（类别） |
| `t_Voucher` | 凭证主表 | `FVoucherID`, `FYear`, `FPeriod`, `FDate`, `FExplanation`（摘要） |
| `t_VoucherEntry` | 凭证明细 | `FVoucherID`, `FAccountID`, `FDebit`, `FCredit`, `FExplanation`, `FDC` |
| `t_Balance` | 科目余额表 | `FYear`, `FPeriod`, `FAccountID`, `FBeginBalance`, `FEndBalance`, `FDebit`, `FCredit` |
| `t_Supplier` | 供应商 | `FItemID`, `FNumber`, `FName` |
| `t_Customer` | 客户 | `FItemID`, `FNumber`, `FName` |
| `t_Department` | 部门 | `FItemID`, `FNumber`, `FName` |
| `t_Item` | 核算项目 | `FItemID`, `FNumber`, `FName`, `FItemClassID` |

### 表关系

t_Voucher (FVoucherID) ──1:N── t_VoucherEntry (FVoucherID)

t_Account (FAccountID) ──1:N── t_VoucherEntry (FAccountID)

t_Account (FAccountID) ──1:N── t_Balance (FAccountID)

### 科目余额说明

金蝶 `t_Balance` 表中：

- `FBeginBalance` 正数 = 期初借方余额，负数 = 期初贷方余额
- `FEndBalance` 正数 = 期末借方余额，负数 = 期末贷方余额
- `FDebit` = 本期借方累计发生额
- `FCredit` = 本期贷方累计发生额

---

## A.7.4 用友数据库表结构（简要）

| 表名 | 说明 | 对应金蝶 |
|---|---|---|
| `GL_accsum` | 科目余额汇总表 | `t_Balance` |
| `GL_accvouch` | 凭证及明细 | `t_Voucher` + `t_VoucherEntry` |
| `code` | 科目表 | `t_Account` |
| `Vendor` | 供应商 | `t_Supplier` |
| `Customer` | 客户 | `t_Customer` |
| `Department` | 部门 | `t_Department` |

---

## A.7.5 数据导出为 CSV

import csv

KEY_TABLES = {

't_Account': '科目表',

't_Voucher': '凭证表',

't_VoucherEntry': '凭证明细表',

't_Balance': '科目余额表',

}

for table_name, desc in KEY_TABLES.items():

cursor.execute(f"SELECT * FROM {table_name}")

rows = cursor.fetchall()

columns = [col[0] for col in cursor.description]

output_path = f'data/raw/{table_name}.csv'

with open(output_path, 'w', encoding='utf-8-sig', newline='') as f:

writer = csv.writer(f)

writer.writerow(columns)

writer.writerows(rows)

print(f'{desc} ({table_name}): {len(rows)} 行 → {output_path}')

### CSV 编码说明

- 使用 `utf-8-sig` 编码（带 BOM），确保 Excel 打开时中文不乱码
- 不要使用 `utf-8`（Excel 可能不识别中文）
- 不要使用 `gbk`（可能在非中文系统上乱码）

---

## A.7.6 连接清理

处理完毕后，清理临时数据库和文件：

# 1. 删除还原的数据库

cursor.execute(f"ALTER DATABASE [{db_name}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE")

cursor.execute(f"DROP DATABASE [{db_name}]")

# 2. 关闭连接

conn.close()

# 3. 删除临时备份文件（可选）

# os.remove('C:/temp_sql/kingdee.bak')

# 4. 删除导出的 CSV（可选——如果不保留在本地）

> **注意**：通常保留导出的 CSV 文件以便后续审计程序使用，仅删除 SQL Server 数据库和临时备份文件。

---

## A.7.7 用友畅捷通 T3 普及版（.ZTT / Access Jet 后台）账套获取

### A.7.7.1 识别

- **文件本质**：扩展名 `.ZTT`（亦可能是其他自定义扩展名），但本质是 **Microsoft Access (Jet) 数据库**。`file` 命令识别为 `Microsoft Access Database`，文件头含 `Standard Jet DB`。
- **背景**：用友畅捷通 T3 普及版（用友通普及版）以 **Access** 作为后台数据库，区别于 T3 标准版 / T6 / U8 的 SQL Server。`.ZTT` 是其账套备份，数据表名带统一前缀（如本例 `ID0015_`）。
- `.ZTT` 与 `.mdb` / `.accdb` 同属 Access 家族；因扩展名非标准，建议复制为 `.mdb` 后由 Access ODBC 驱动按文件头识别（驱动看的是文件头，不是扩展名）。

### A.7.7.2 读取方式

前置条件：

- 本机已安装 **Microsoft Access Driver (*.mdb, *.accdb)**（通常随 Office 安装；注册表 `HKLM\SOFTWARE\ODBC\ODBCINST.INI\Microsoft Access Driver (*.mdb, *.accdb)` 存在即可用，ACEODBC.DLL 在 Office 的 VFS 目录）。
- 工具：`pyodbc`（Python）。**驱动为 64 位时需 64 位 Python + 64 位 pyodbc**（架构必须一致）。

连接与读取：

import pyodbc, shutil, os

# 1) 复制到无中文短路径并改扩展名 .mdb（规避扩展名/路径识别问题）

src = r'原始路径/账套.ZTT'

dst = r'C:\temp_ztt\kuang.mdb'

os.makedirs(r'C:\temp_ztt', exist_ok=True)

shutil.copy2(src, dst)

# 2) 连接（按文件头识别为 Jet MDB）

conn = pyodbc.connect(r'Driver={Microsoft Access Driver (*.mdb, *.accdb)};Dbq=' + dst + ';')

cur = conn.cursor()

# 3) 枚举表（注意表名带前缀，如 ID0015_）

tables = [r.table_name for r in cur.tables(tableType='TABLE')]

print(len(tables), 'tables')

# 4) 整表读入 Python 内存后处理（数据量小，推荐；规避 Access SQL 方言限制）

cur.execute('SELECT * FROM [ID0015_PZGL_D]')

cols = [c[0] for c in cur.description]

rows = [dict(zip(cols, r)) for r in cur.fetchall()]

### A.7.7.3 ⚠ Access Jet SQL 限制（易踩坑）

- **不支持 ****`COUNT(DISTINCT col)`**：用子查询 `SELECT COUNT(*) FROM (SELECT DISTINCT col FROM t) t` 替代，或直接在 Python 用 `set()` 去重。
- 文本空值比较用 `IS NOT NULL`；不要用 `col <> ''`（易触发“参数不足，期待是 1”错误）。
- 表名/列名含特殊字符时用方括号 `[...]`；`TOP n` 可用，但 `SELECT DISTINCT TOP 8 ...` 会截断，注意别误判取值范围。

### A.7.7.4 核心数据表（T3 普及版，前缀 ID0015_）

| 表名 | 说明 | 关键字段 |
|---|---|---|
| `PZGL_M` | 凭证主表 | `KJN`(会计年) `KJY`(会计月) `PZH`(凭证号) `PZRQ`(日期,`YYYY.MM.DD`) `PZZT`(状态:`3`已记账/`2`已审核未记账/`0`未审核) `ZZR`(制单) `SHR`(审核) `DZR`(对账) |
| `PZGL_D` | 凭证明细（序时账来源） | `KJN` `KJY` `PZH` `KMDM`(科目代码) `KMMC`(名称,常空) `ZY`(摘要) `JDBZ`(`0`借/`1`贷) `JE`(金额,可为负=红字) `FZBM`(辅助编码,常空) |
| `YE` | 科目余额表 | `KJN` `KJY` `KMDM` `KMMC` `KMJB`(级次1~4) `KMFL`(类别) `JDFX`(`0`借/`1`贷) `SFMJ`(末级) `NC_`(年初) `NJ_`(年借) `ND_`(年贷) `YC_`(月初/期初) `YJ_`(月借) `YD_`(月贷) `QM_`(期末)；后缀 `_J`=金额 `_S`=数量 `_W`=外币 |
| `ZZK` | 总账（按科目/期汇总） | `KJN` `KJY` `KMDM` `ZY` `PZRQ` `PZH` `JFJE` `DFJE` |
| `KMSM` | 科目设置（含 LONGBINARY 科目树） | `f_KMDM`；科目主档建议由 `YE` 派生（见下），无需解析二进制 |

### A.7.7.5 关键口径

- **年度拆分键 = ****`KJN`****（会计年）**，同时存在于 `PZGL_M` / `PZGL_D` / `YE` / `ZZK`。
- **借贷方向**：`JDBZ` / `JDFX` = `0` 借、`1` 贷。`JE` 可为负（红字/冲销），按方向列示并保留符号。
- **科目余额表金额**：`YE` 各金额列按 `JDFX` 拆分借/贷列；满足“期初 + 本期借 − 本期贷 = 期末”勾稽（已验证）。
- **科目主档**：`YE` 含完整科目（`KMDM`/`KMMC`/`KMJB`/`KMFL`/`JDFX`/`SFMJ`），可直接派生“会计科目档案”；`KMSM` 的 `f_KMSM` 为二进制科目树，无需解析。
- **层级展示**：`YE` 同时列示父科目与末级科目（父科目余额 = 其子目合计），故余额表全表借合计约为序时账的 2 倍，属正常层级展示，非数据错误。
- **未记账凭证**：`PZGL_D` 含全部凭证（含未记账 `PZZT≠3`）；`YE` 仅含已记账(`PZZT=3`)凭证的余额。勾稽时应以**末级科目 + 已记账凭证**为基准。

### A.7.7.6 输出（按年拆分 Excel 数据表账套）

- 命名：`无锡XX学校食堂_账套_YYYY.xlsx`，存于该校 `2-电子账套/`（与本项目 U8 / 畅捷通 TPlus 账套结构一致）。
- **9 个工作表**：`说明` / `科目余额表(按月)` / `科目余额表(年度)` / `序时账` / `往来明细(应收应付)` / `往来辅助核算(辅助项)` / `往来余额表` / `会计科目档案` / `往来单位档案`。
- 若账套未启用辅助核算（`FZ*` 表空、`FZBM` 空），`往来辅助核算(辅助项)` / `往来单位档案` 仅置说明行；`往来明细` / `往来余额表` 由应收/应付类科目（如 `1101`/`1102`/`1103`/`2001`/`2002`/`2003`）的凭证行与余额派生。
- **校验**：①序时账各年借合计 = 贷合计（强制通过）；②末级科目序时账借贷累计 = 科目余额表“本年借/贷”（已记账年度应完全相符；含未记账凭证的年度会存在差异，属正常并需在说明中标注）。

参考实现脚本（本项目实例）：`C:\temp_ztt\build_kuangyuan.py`（无锡市匡园双语学校 `.ZTT` → 7 本按年账套，2020–2026）。

---

## A.7.8 金蝶 KIS 专业版实战补遗（SQL Server 2019 还原 + "双重双计"彻底去重）

> **来源**：2026-07 无锡务达机械 2025 年度审计 · KIS 专业版账套穿透实测。
> **重要级**：★★★ 本节揭示一个**会直接导致资产/收入虚高 2~3 倍**的系统性陷阱——KIS `t_Balance` **三维双计**（币种 / 明细汇总 / 父子科目）。该陷阱原 §0.9 陷阱一的去重 SQL 仅覆盖前两维、缺失父子维，现已于 **白皮书 §0.9 陷阱一同步升级为"三维双计"完整表述（含权威 SQL 与三重验收门禁）**。执行 KIS 取数前必读本节与 §0.9。

### A.7.8.1 还原实战：版本兼容 + 命名实例 + SQL 账号

本次 `.bak` 为 **KIS 专业版（底层 MS SQL Server 2008，备份版本号 v655）**，还原到 **SQL Server 2019 Express** 成功。要点：

| 项 | 本次实测值 | 说明 |
|---|---|---|
| 目标实例 | **命名实例** `localhost\SQL2019` | 不是默认实例 `.\SQLEXPRESS`；命名实例必须带实例名 |
| 认证方式 | **SQL 账号** `sa` / `<SQL_PASSWORD>` | 用 `UID=;PWD=` 而非 `Trusted_Connection=yes`（跨账户跑脚本更稳） |
| 驱动 | ODBC Driver 17 for SQL Server | 与 A.7.2 一致 |
| 版本兼容 | SQL 2008 备份 → SQL 2019 还原 **可直接 RESTORE** | SQL Server 向后兼容 N-4 个大版本；2008 备份可被 2019 还原。还原后 `compatibility_level` 可能停留在 100（2008），一般不影响取数，如需新语法可 `ALTER DATABASE [db] SET COMPATIBILITY_LEVEL = 150` |

连接串（供 pyodbc 复用）：

CONNECTION_STRING = (

"DRIVER={ODBC Driver 17 for SQL Server};"

"SERVER=localhost\\SQL2019;" # 命名实例：反斜杠在 py 字符串里要转义

"DATABASE=WudaKIS;"

"UID=sa;PWD=<SQL_PASSWORD>"

)

> **升级还原提示**：若备份版本过老（如 SQL 2000/2005，v539 以下），SQL 2019 可能拒绝还原，需先用中间版本（2014/2016）还原再备份升级，或换用兼容的 SQL 实例。本次 v655 无此问题。

### A.7.8.2 ⚠ 核心陷阱：KIS t_Balance 的"三维双计"

KIS 专业版 `t_Balance` 表存在**三个正交的重复维度**，任意维度不去重都会使合计翻倍/翻三倍。这是本次审计最隐蔽、代价最大的陷阱（曾产出总资产 **1.81 亿 / 0.78 亿 / 0.65 亿** 等多个虚高数，正确值仅 **0.39 亿**）：

| 维度 | 字段 | 重复表现 | 去重口径 |
|---|---|---|---|
| ① **币种双计** | `FCurrencyID` | `0`（综合本位币）与 `1`（原币副本）两行**本币金额完全相同**；相加即翻倍。`1001+` 为外币行的本币额 | **只取 ****`FCurrencyID=0`** |
| ② **明细+汇总双计** | `FDetailID` | 含核算项目的科目：`FDetailID=0` 是**汇总行**，`FDetailID<>0` 是**各核算项目明细行**，两者金额相等；父+子相加即翻倍 | **明细/汇总二选一**：有明细行(`<>0`)就只汇总明细；否则用汇总行(`=0`)。**切勿同时取** |
| ③ **父子科目双计** | `t_Account.FDetail` | `t_Balance` 同时存**父科目汇总行**与**末级子科目行**，父科目余额 = 子目之和；全科目求和即父子叠加翻倍 | **只取末级科目** `t_Account.FDetail = 1` |

**定案唯一权威口径（三维全去重，缺一不可）**：

> `FCurrencyID = 0` **且** 仅末级科目(`FDetail=1`) **且** 明细/汇总二选一 **且** 绝不并入父科目汇总行。

### A.7.8.3 权威取数验收门禁（三重校验，全过才算去重正确）

去重是否正确，**不能靠肉眼**，必须用三条恒等式做验收（本次全部通过）：

1. **试算平衡**：Σ期初借 = Σ期初贷、Σ本期借 = Σ本期贷、Σ期末借 = Σ期末贷（本次期末借=贷 = **77,143,897.93**）
2. **会计恒等式**：资产 = 负债 + 权益（本次 **38,992,102.46 = 20,133,610.06 + 18,858,492.40**）
3. **序时账勾稽**：末级科目 Σ本期借/贷 = 凭证明细(`t_VoucherEntry`)对应科目借/贷累计

> **反面识别**：若合计约为正确数的 **2 倍**（多为币种或明细/汇总未去重）或 **~3 倍以上**（叠加了父子科目），几乎可断定某一维度未去重。本次"应收 GL 断裂 6.84M"即为**币种双计幻觉**——`13,679,886.88 ÷ 2 = 6,839,943.44`，去重后勾稽一致、无断裂。

### A.7.8.4 ❗ 对现有 §0.9 陷阱一去重 SQL 的修正

白皮书 §0.9「陷阱一」的去重 SQL **只处理了币种(①)与明细/汇总(②)两维，遗漏了父子科目维(③)**，直接对其结果 `SUM` 仍会因父子叠加而虚高。**必须补 JOIN ****`t_Account`**** 并过滤 ****`FDetail=1`**：

-- 修正后：三维全去重的末级科目年末余额

SELECT b.FAccountID, b.FDetailID, b.FEndBalance

FROM t_Balance b

JOIN t_Account a ON a.FAccountID = b.FAccountID

WHERE b.FYear = 2025 AND b.FPeriod = 12

AND b.FCurrencyID = 0 -- ① 币种去重

AND a.FDetail = 1 -- ③ 只取末级科目（原 SQL 缺失！）

-- ② 明细/汇总：在应用层按"有明细则弃汇总行(FDetailID=0)"聚合，

-- 或对往来科目仅取 FDetailID<>0 明细行；不可对同一科目把 =0 与 <>0 相加。

> ✅ 已落地：白皮书 §0.9 陷阱一已升级为"三维双计"完整表述——含三维去重权威 SQL、父子维 `JOIN t_Account AND FDetail=1` 修正，以及三重验收门禁（试算平衡 / 资产=负债+权益 / 序时账勾稽）。本附录与正文现已一致。

### A.7.8.5 KIS 专业版关键数据模型补充（本次已验证）

补充 A.7.3 未覆盖的字段：

| 表.字段 | 含义 | 实战要点 |
|---|---|---|
| `t_Account.FDetail` | 是否末级科目（1=末级） | **去重维度③的判定字段**，取数必用 |
| `t_Account.FParentID` / `FLevel` | 父科目 / 层级 | 构造科目树、回溯一级科目 |
| `t_Account.FDC` | 科目余额方向 | ⚠ 与 `t_VoucherEntry.FDC`（0=借/1=贷）**编码不同**；本次未依赖它，改用**期末余额正负号**判断借贷方向更稳（正=借余、负=贷余），规避版本差异 |
| `t_Balance.FDetailID` | 核算项目 ID（0=科目汇总行） | 去重维度②；`<>0` 时指向 `t_ItemDetail` |
| `t_Balance.FBeginBalance/FDebit/FCredit/FEndBalance` | 期初/本期借/本期贷/期末（均**本币**，FCurrencyID=0 时） | 期初取 P1 的 FBeginBalance、期末取 P12 的 FEndBalance、本期借贷 ΣP1–P12 |
| **往来单位映射链** | `t_Balance.FDetailID → t_ItemDetail.FDetailID → F1 → t_Item.FItemID → FName`；`t_Item.FItemClassID` 标类别（1=客户/8=供应商/3=职员/2=部门） | 应收/应付按客户/供应商拆分明细即走此链 |

### A.7.8.6 复用建议：封装唯一权威取数模块

**教训**：多个子任务/子 Agent 各自写 SQL，极易在某一维度漏去重，产生互相矛盾的数字（本次一度出现 46.49M/23.25M、181M/77.98M/65.15M/38.99M 并存）。

**做法**：把去重逻辑封装成**唯一权威取数模块**（本项目 `kis_extract.py`），所有循环 `import` 复用，禁止各自直连写 SQL。核心函数：`get_trial_balance()`（三维去重试算平衡）、`classify_balances()`（资产/负债/权益分类勾稽）、`get_account_detail()`（往来科目按核算项目拆分）、`get_contact_map()`（往来单位名称映射）。模块自带 `self_test()` 跑 A.7.8.3 三重校验，改动后先自测再供调用。这样"单一真相源"可从架构上杜绝口径分裂。

---

## A.7.9 金蝶 K3（GRASP20）账套获取（2026-12 示例企业实测）

> **来源**：2026-12 示例企业 2026 年度财务报表审计（账套截至 2026-10-31）· 两份金蝶 K3 备份账套还原实测。
> **适用**：金蝶 K3 的 SQL Server 备份设备文件（TAPE 头、无扩展名），库结构 GRASP20（`T_CW_*` / `T_GD_*`）。

### A.7.9.1 识别：TAPE 头，不要按扩展名判断

- 文件首 4 字节 = `54 41 50 45`（ASCII `TAPE`），是 **SQL Server 备份设备（tape device）格式**；金蝶 K3 导出的账套备份常无扩展名。
- 直接 `RESTORE HEADERONLY FROM DISK = N'<文件>'` 可读（本次返回 `DatabaseName=示例企业2024 / 示例企业2025`、`DatabaseVersion=661`、`BackupType=1(Database)`、`BackupStartDate/FinishDate`、`ServerName/MachineName`）。
- 两份备份可能是：a) 不同年度账套；b) 同一账套不同时点。**必须还原后实测**：`T_CW_AccountSum` 的 `Period` 范围、`T_CW_Dlyndx` 各年凭证张数/行数（`T_CW_Dly` 行数），并做重叠年度逐科目比对；不能按文件名推断。

### A.7.9.2 还原步骤（SQL Server 2022 实测）

1. 确认本地 SQL Server 服务在运行（`Get-Service MSSQLSERVER`）。连接 `SERVER=.`、`Trusted_Connection=yes`、`DATABASE=master`。
2. `RESTORE FILELISTONLY FROM DISK = N'<文件>'`：K3 GRASP20 的逻辑名固定为 `GRASP20_Data` / `GRASP20_Log`（物理名是导出机上的 `D:\CMSQGL\Data\<库名>.mdf`）。
3. 取 SQL Server 默认数据目录（`SERVERPROPERTY('InstanceDefaultDataPath')`），用**新库名**还原，避免覆盖已有库：

RESTORE DATABASE [示例企业2024_20261216]

FROM DISK = N'D:\...\示例企业20242026-12-16@14-54-07-18'

WITH MOVE N'GRASP20_Data' TO N'E:\...\DATA\示例企业2024_20261216.mdf',

MOVE N'GRASP20_Log' TO N'E:\...\DATA\示例企业2024_20261216.ldf',

RECOVERY;

- 本次 160 MB / 190 MB 两库均在数秒内 RESTORE 成功（exit 0）。**旧版 SQL Server 的“中文路径不支持”在本机 SQL Server 2022 未复现**（直接中文路径 RESTORE 成功）；如遇“无法打开备份设备”，再按 A.7.2 复制到纯英文路径。
- 同名库（如本机已有上次还原的 `示例企业2025`）不要用 REPLACE 覆盖：用 `<原库名>_<备份日>` 之类新名；否则会冲掉历史还原库。

### A.7.9.3 关键表与字段（GRASP20）

| 表名 | 说明 | 关键字段 |
|---|---|---|
| `T_CW_Dlyndx` | 凭证索引（一凭证一行） | `Vchcode`（内部凭证号）、`Date`（nvarchar `YYYY-MM-DD`）、`period`（int `YYYYMM`）、`VchType`、`VoucherNo`（期内凭证号）、`summary`、`draft`、`InputNo`（制单）、`checke`（审核）、`accounte`（记账） |
| `T_CW_Dly` | 凭证明细 | `vchcode`→`T_CW_Dlyndx.Vchcode`、`atypeid`→`atypecw.typeId`、`btypeid`→`Btype.typeId`、`debittotal`、`lendtotal`、`dlyorder`、`date`、`period`、`redword`、`comment` |
| `atypecw` | 科目表 | `typeId`（内部码）、`UserCode`（显示科目编码，如 1001 / 100200001）、`FullName`、`Name`、`leveal`（0 根 / 1 类别 / 2 一级科目 / 3 二级…）、`parid`、`direction`（d 借 / l 贷）、`deleted`、`CheckBtype / CheckClient / CheckDep / CheckEtype / CheckQty / CheckMtype / CheckWaiBi` |
| `T_CW_AccountSum` | 科目余额**月度**汇总 | `AtypeId`、`Period`、`DebitTotal`、`LendTotal`、`DebitTTLTotal`、`LendTTLTotal`（月度一行；无期初字段） |
| `T_CW_Atodini` | 辅助核算**期初**余额 | `atypeid`、`btypeid`（往来）、`clientid`（客户）、`etypeid`、`dept/dtypeid`、`mtypeid`、`debitttl00`、`lendttl00`（期初）；`debitttl/lendttl` 不是期初 |
| `Btype` | 往来单位档案 | `typeId`、`UserCode`、`FullName`、`isclient`（1 客户 / 0 供应商）、`deleted` |
| `Employee` | 职员（操作员姓名） | `typeId`、`FullName`（把 `InputNo`/`checke` 解成姓名） |
| `Department` | 部门 | `rec`（**卡片 DepartmentID 映射 rec，不是 typeId**）、`FullName` |
| `T_GD_FixBasic` | 固定资产类别/增加方式/使用状态 | `orderno`、`Fullname`、`mode`（1 类别 / 2 增加方式 / 3 使用状态） |
| `T_GD_FixDetail` | 固定资产卡片 | `vchcode`、`usercode`（资产编码）、`Fullname`、`FixTypeID`、`Stand`、`DepartmentID`、`Addminus`、`StateID`、`oriTotal`、`Hisdep`、`netvalue`、`Pvalrate`、`pvalue`、`deptype`、`pmonth`、`Amonth`、`monthdep`、`depatypeid`、`period`、`Deleted`、`IsBaseInfo` |
| `T_GD_FixDepDetail` | 固定资产折旧明细 | `Vchcode`、`fixCode`（= `T_GD_FixDetail` 中 `IsBaseInfo=0` 的 `vchcode`）、`Total`、`period`、`acountid`（= `T_GD_Dlyndx.Vchcode` 折旧凭证号）、`Draft` |
| `T_GD_FixSide` | 卡片附属设备 | `vchcode`、`Fullname`、`stand`、`unite`、`Qty`、`total`、`userdate` |
| `T_GD_Dly` / `T_GD_Dlyndx` | 固定资产模块凭证/索引（与 `T_CW` 平行、vchcode 各自编号） | 用于和总账折旧/增加对账 |
| `T_CW_MoneyStreamDly` / `T_CW_MoneyStreamType` | 现金流量项目明细 / 项目档案 | `VoucherID`→`T_CW_Dlyndx.Vchcode`、`TypeID`→`T_CW_MoneyStreamType.ID`、`Total` |
| `T_GBL_Vchtype` | 单据/凭证类型字典（含 125） | `vchtype`、`name`（125=「会计凭证」） |

### A.7.9.4 draft 凭证状态口径

- `T_CW_Dlyndx.draft = 2` = **已记账**；本次两库全部凭证均为 2（2024 库 4,713 张 / 2025 库 14,481 张），无 0/1 凭证。
- 若遇 `draft=0/1`（未记账），序时账与余额表必须**同凭证状态口径**（余额表只含已记账）；差异要在“说明”中注明。
- 凭证字号 = `'记-' + VoucherNo`；`VchType=0`（记账凭证）与 `VchType=125`（会计凭证，金蝶子模块/期末机制凭证：固定资产增加 / 固定资产折旧 / 结转损益）**共用期内 ****`VoucherNo`**** 序列**（本次每期 (period, VoucherNo) 0 重复），与历史 2025年账套.xlsx / ecpa 的“记-N”一致。

### A.7.9.5 T_CW_AccountSum 的两条关键口径（最易错）

1. **本期发生额不含「结转损益」凭证**：`DebitTotal / LendTotal` 逐科目等于 `T_CW_Dly`**剔除 ****`summary='结转损益'`** 后的借/贷（本次 3 年 100% 匹配、0 差异）；而 `DebitTTLTotal / LendTTLTotal`（期末余额）**包含**结转。做校验 D 必须剔除结转损益凭证，否则差额就是结转凭证金额（本次 2024 47.6M / 2025 67.4M / 2026 至 10 月 117.1M）。
2. **期末余额可能不随结转清零（异常）**：新增明细科目 `660300001 利息收入`、`66020000201 汽车保险费` 的结转损益凭证已在 `T_CW_Dly` 贷记同额，但 `T_CW_AccountSum` 期末仍挂借方 249,933.68 + 54,120.36 = **304,054.04**，导致末级与 1 级试算均不平。遇 B 不平，用“期初 + 本期借 − 本期贷 ≠ 期末”筛科目，区分：正常损益类月度结转（期末=0）与异常未结转（只报告、不手调）。

- `T_CW_AccountSum` 无期初字段：`期初 = 上期期末`；首月派生 `signed_open = (DebitTTLTotal − LendTTLTotal) − (DebitTotal − LendTotal)`，**仅对非损益类科目有效**（损益类月结后期末=0，派生=当月发生额，不是期初）；首年 `4103 本年利润` 期初置 0。跨年直接 “上年 12 月期末 vs 下年 1 月期初”。
- 全级次（父级 + 类别行）不能整表求和（父=子合计，约 2.2 倍）；试算平衡用**末级科目**与 **1 级科目**两套口径。`leveal=1` 是类别（资产类/负债类…），`leveal=2` 才是一级科目。
- 2024 年库的 `T_CW_AccountSum` 会有下一年度 12 个月**零发生额结转行**（本次 66×12=792 行，期末=2024-12），不是下一年数据，不能拿去出 2025 年数。

### A.7.9.6 辅助核算关联链

- 科目标志：`atypecw.CheckBtype=1`（往来单位，2025 库 8 个）+ `CheckClient=1`（客户，3 个：1122 应收账款 / 1221 其他应收款 / 2203 预收账款）。
- 凭证明细：`T_CW_Dly.btypeid`（= `Btype.typeId`，如 00103）；CheckBtype 与 CheckClient 科目共用 `Btype` 档案；`Btype.isclient` 1=客户 / 0=供应商。
- 期初：`T_CW_Atodini`（一科目×对象一行）：`btypeid` 用于 CheckBtype 科目、`clientid` 用于 CheckClient 科目；`debitttl00 / lendttl00` 是**年初**余额（借/贷分列，原始可为负数）。**`debitttl/lendttl`**** 另有值，不是期初**。
- 本期：`T_CW_Dly` 按 `atypeid + btypeid` 汇总 `debittotal/lendtotal`；期末 = 期初 + 借 − 贷。本次有明细的 4 个科目（1122、1221、220200001、2241）**期末合计 = 科目余额表期末（4/4，差 0.00）**；`btypeid` 为空行 0。
- 其他维度：`T_CW_Dly` 的 `etypeid / ktypeid / MtypeID / projectid` 全表为空 → 职员/部门/数量/项目辅助未启用；部门仅出现在固定资产卡片 `DepartmentID`（→ `Department.rec`）。

### A.7.9.7 固定资产卡片与折旧（T_GD_*）

- **卡片三态多行**：`T_GD_FixDetail` 每张卡片通常 3 行：`IsBaseInfo=0` 最新（期末）状态（最新 Hisdep/Amonth/净值）、`1` 新增原始（Hisdep=0/Amonth=0）、`2` 副本（仅部分卡片有，值同 1）。**取卡片清单用 IsBaseInfo=0，每 usercode 一行**（本次 190 张）；`period=0` 为系统启用期初卡片，`period=YYYYMM` 为当年新增。
- **最新≠年末**：`IsBaseInfo=0` 的 `Hisdep` 是库最新状态（本次 2026-10），不是各年末快照。求某年末卡片累计折旧：`Hisdep_年末 = Hisdep_最新 − Σ FixDepDetail(年末后至最新)`；`Amonth_年末 = Amonth_最新 − 年末后有折旧的月份数`；原值按 `period` 归集新增。
- **折旧明细**：`T_GD_FixDepDetail.fixCode` = `T_GD_FixDetail` 中 `IsBaseInfo=0` 的 `vchcode`（不是 BaseFixCode）；`acountid` = `T_GD_Dlyndx.Vchcode`；`Total` = 当月折旧。
- **字典映射**：`FixTypeID / Addminus / StateID` 都查 `T_GD_FixBasic`（按 `mode` 区分 1/2/3）；`DepartmentID → Department.rec`；`depatypeid → 折旧费用科目 typeId`；`deptype` 折旧方法、`pmonth` 使用月数、`Pvalrate` 残值率(%)、`pvalue` 残值、`monthdep` 月折旧额、`date` 开始使用日期。
- **卡片 vs 总账不一定相等**：新增卡片原值应=固定资产科目本期借方；但 `T_GD_FixDepDetail` 的年折旧与 `T_CW_Dly 0000100602` 贷方**可以不同**。本次：2024 卡片 238,808.97 vs 总账 3,895.44；2025 132,598.93 vs 2,819.49；2026 至 10 月 121,200.63 vs 73,082.82（累计折旧卡账 2024 差 −177,897.25、2025 差 −48,117.81、2026-10 追平为 0；原值 2025/2026 差 −0.14）。校验 E 必须逐项列差，不得静默。
- **基准日后**：2026-11 有 4 张新增卡片（原值 22,725.67），`T_CW_Dly` 202611 有 614 张凭证 44,223,929.39，但 `T_CW_AccountSum` 202611/202612 未汇总（发生额 0、余额同 202610）——**序时账与余额表期间不同步**；主表截至 2026-10，11 月另附表。

### A.7.9.8 踩坑清单

1. 无扩展名 + `TAPE` 头；`RESTORE HEADERONLY FROM DISK` 可读；返回 `DatabaseName` 才是库名。
2. 两备份可能同账套不同时点/不同年度；必须还原后比对（本次 2024 库=2024 凭证；2025 库=2025-01~2026-11；重叠仅“2024-12 期末 vs 2025-01 期初”，一致）。
3. 已有同名还原库时不要覆盖：新库名 + `MOVE`；本次中文路径直接 RESTORE 成功（SQL Server 2022）。
4. `T_CW_AccountSum.DebitTotal/LendTotal` 不含结转损益、`DebitTTLTotal/LendTTLTotal` 含；D 校验须剔除 `summary='结转损益'`；全级次不能直接求和。
5. `leveal=1` 是类别不是一级科目；显示科目编码用 `UserCode`（`typeId` 是内部码：`0000100002` ↔ `1002`）。
6. `VchType=125` 是“会计凭证”不是 1..9 凭证类型；凭证字号统一 `记-N`。
7. 操作员姓名查 `Employee.typeId/FullName`（本次 00001=会计主管、00003=王依凡）。
8. 固定资产 `IsBaseInfo` 多行、`period=0` 期初卡、`fixCode→vchcode`、`DepartmentID→Department.rec`、折旧子台账与总账不同步。
9. 辅助期初是 `T_CW_Atodini`（`debitttl00/lendttl00`），`btypeid`/`clientid` 按科目标志二选一；无 aux 的行不入往来辅助账。
10. 2026-11 已入序时账但 AccountSum 未汇总；2024 库 2025 年为零发生额结转行。

---
