# 东林操作系统 VBA与勾稽关系全集

> 生成日期：2026-05-06
> 覆盖范围：主系统（东林操作系统_项目名称.xlsm）+ 辅系统（【辅】东林操作系统·辅系统.xlsm）
> 主系统版本标识：2025X04A | 辅系统版本：20250211
> 工作表数量：主系统 439 个 | 辅系统 25 个

---

## 目录

- 一、系统总览
- 二、主系统标准 VBA 模块清单
- 三、主系统工作表事件模块清单
- 四、主系统核心数据流与勾稽关系
- 五、主系统关键工作表公式
- 六、"账号管理"隐藏配置表结构
- 七、SelfCheck 自检机制完整说明
- 八、辅系统 VBA 模块清单
- 九、辅系统关键工作表结构
- 十、辅→主数据传递链
- 十一、VBA ↔ 工作表联动矩阵
- 十二、行业自适应公式切换机制

---

## 一、系统总览

### 1.1 主系统定位

主系统是一套基于 Excel VBA 构建的**企业所得税汇算清缴及财务审计综合操作系统**，集成以下核心功能模块：

| 功能域 | 对应功能 | 核心工作表 |
|---|---|---|
| 财务数据录入与试算 | 科目余额表、试算平衡表 | Z9、Z9.2、TB2、TB4 |
| 审计调整 | 调整分录汇总及自动过入 | Z6、Z6.2、ZK4 |
| 财务报表自动生成 | 资产负债表、利润表、现金流量表 | ZK3.1、ZK3.2、ZK5 |
| 企业所得税纳税申报 | 主表及全部附表 | S0、S101-S500、G、G101-G500 |
| 审计底稿编制 | 全部科目审计明细表 | A系列、B系列、C系列、D系列等 |
| 索引与目录 | 底稿索引管理 | 索引、索引_SW |
| 风险自检 | SelfCheck 勾稽校验 | X9 |
| 报告生成 | 审计报告/税审报告 | F0-F4 |
| 企业信息获取 | 企查查/天眼查数据 | X1 |

### 1.2 辅系统定位

辅系统是一套**财务数据预处理工具**，用于在审计现场完成以下工作：

| 功能域 | 对应功能 | 核心工作表 |
|---|---|---|
| 数据导入 | 科目余额表、序时账、凭证导入 | 科目余额表、序时账或凭证账 |
| 数据标准化 | 科目映射、月度转年度 | 科目对照、月转年表、KM过渡表、KM科目表 |
| 凭证抽查 | 自动抽样与汇总 | 凭证抽查、抽查汇总、凭证查看器 |
| 资产测算 | 固定资产/无形资产/长期待摊折旧测算 | 固定资产、无形资产、长期待摊 |
| 函证管理 | 银行/往来函证自动生成 | 函证生成、银行函证、往来函证 |
| 文件管理 | 批量重命名、文件移动 | 批量重命名、批量移动文件 |
| 报表生成 | 试算平衡表、汇总报表 | 试算平衡表、汇总报表 |

---

## 二、主系统标准 VBA 模块清单

主系统共 15 个标准 VBA 模块（.bas）+ 1 个类模块（.cls）+ 1 个 UserForm：

### 2.1 标准模块

| 序号 | 模块名 | 关键过程 | 功能说明 |
|---|---|---|---|
| 1 | **Annoation_SetType.bas** | Annoation_SetType() | Z4 勾稽检查标注格式设置，对 Z4 全部含公式单元格设置统一的批注样式（颜色、字体、位置），用于标记勾稽关系检查结果 |
| 2 | **Calculate_Force.bas** | ForceToCalculate() | 强制重算全部公式，防止 Excel 自动计算模式下部分公式未更新；遍历所有工作表执行 Calculate |
| 3 | **CreatAuditSheet.bas** | CreateHyperlinkTable() | 从 Temp 模板创建工作底稿，根据 Z9 的行项目名称批量生成审计底稿表，并在生成的底稿中设置 `I8` 公式引用对应 G/S0 系列表 |
| 4 | **Date_Distribute.bas** | DateDistribute() | 将辅系统导出的 KM 表数据分发到各审计底稿，按科目编码匹配底稿索引号，将期初数/期末数/调整数自动填入各底稿的 C23/F23/I23 等固定单元格 |
| 5 | **Fix_Program.bas** | FontFix()、ResetEvents() | 字体样式修复工具及事件重置工具，用于修复因模板复制等原因导致的格式不统一 |
| 6 | **Function_ChoiceManage.bas** | CheckAndStoreValues()、ProcessData() | 税收优惠政策管理。CheckAndStoreValues() 检查 G701/G704 的税收优惠选择状态并存储到"账号管理"。ProcessData() 根据 G701/G704 数据自动计算并填充 S0 的相关行 |
| 7 | **Function_Public.bas** | CustomText()、ExsitText()、GetJpg()、GetInfo()、AddRowForAuditSheetNormol()、AddRowForAuditSheetPaL()、AddRowForAuditSheetAdjust()、FindErrorCell()、DoubleWindows()、CheckWorksheetsExistence() | **公共函数库**（最重要的模块），包含：(1) 超链接目标表文本格式化 CustomText/ExsitText；(2) 图片嵌入 GetJpg；(3) 底稿信息获取 GetInfo；(4) 三类底稿行添加函数（普通/损益类/调整类）；(5) Z4 勾稽错误扫描 FindErrorCell；(6) 双窗口并排比对 DoubleWindows；(7) 工作表存在性检查 |
| 8 | **GetWorkingPapersForPrint.bas** | GetWPFP() | 生成打印版工作底稿副本，将全部底稿表复制为公式值版本（去除公式），用于导出和打印 |
| 9 | **Get_IeMessage.bas** | IeMessage()、IeMessageNew() | 通过企查查（IeMessage）或天眼查（IeMessageNew）自动获取企业基本信息（统一社会信用代码、注册资本、经营范围等）并填入 X1 工作表 |
| 10 | **Get_Reports.bas** | getreport_excel()、getreport_word()、getreport_pdf() | 生成企业所得税汇算清缴审核报告（Excel/Word/PDF 三种格式） |
| 11 | **Get_Reports_New.bas** | getreport_pdf_new()、getreport_word_New() | 生成财务审计报告（PDF/Word 格式），对应 F0-F4 工作表 |
| 12 | **Index_Helper.bas** | BlankSheetHide_SW()、BlankSheetShow_SW()、ClearCheck_SW() | 索引_SW 辅助功能：(1) 隐藏空白底稿行；(2) 显示全部底稿行；(3) 清除勾选状态 |
| 13 | **InfoEXchange.bas** | BindingFsys()、ApplyFilterA()、ApplyFilterB() | (1) BindingFsys() 绑定辅系统数据文件路径，将辅系统的工作簿与主系统建立链接；(2) ApplyFilterA/B 对序时账数据执行条件筛选 |
| 14 | **Other_Underuse.bas** | HelpMessage()、PrivateInfo()、ManagerMember()、SheetMapping()、GetSheetInfo()、HideFinanceInfo()、GetOnRecord() | 辅助工具集：(1) 帮助信息；(2) 私有信息管理；(3) 成员管理；(4) 工作表名称映射（调用"账号管理"P列）；(5) 获取工作表信息；(6) 隐藏财务敏感信息；(7) 备案信息 |
| 15 | **Page_Choser.bas** | PageChoserQuick() | 快速页面导航（快捷键 Ctrl+E），弹出输入框输入目标页面索引号后直接跳转 |
| 16 | **Print_Helper.bas** | PrintHelper() | 合并打印工具，将用户选择的多个工作表合并为一个 PDF 文件输出 |
| 17 | **Renew_Title.bas** | RenewTitle() | 批量更新表头信息，将"首页"中填写的被审计单位名称、编制人、复核人、日期等信息同步到全部工作表的标准表头区域（A1:F5 或 A1:J5） |
| 18 | **ResetStandardChoices.bas** | SetValidationRules() | 重置行业选择下拉菜单的数据验证规则，基于"账号管理"中存储的行业列表更新各表的数据验证下拉选项 |
| 19 | **Self_Check.bas** | SelfCheck()、GetAdjustInfo() | **自检引擎**（详见第七节） |

### 2.2 类模块

| 模块名 | 功能 |
|---|---|
| **Button_Class.cls** | 按钮事件处理器类，封装自定义按钮的 Click 事件，用于功能菜单栏按钮交互 |

### 2.3 UserForm

| 窗体名 | 功能 |
|---|---|
| **THEDOOR** | 功能导航主菜单窗体，包含多个 ToggleButton 控件，根据"账号管理"P列的工作表映射关系控制各功能模块的可见性，通过颜色区分已配置/未配置状态 |

---

## 三、主系统工作表事件模块清单

主系统共有 235+ 个工作表事件模块（Sheet*.cls），按功能可分为以下几类：

### 3.1 核心配置型事件模块

| Sheet编号 | 对应工作表 | 关键事件 | 功能说明 |
|---|---|---|---|
| **Sheet2** | 首页 | Worksheet_Change、Worksheet_SelectionChange | (1) F17 变更时：若选择"其他税务局"则解锁 F19 区域供填写，否则锁定并清空；(2) F11 变更时：与"账号管理"G3 同步被审计单位名称；(3) 每次选区变更时：同步 G3 数据并启用工作表保护 |
| **Sheet161** | 账号管理 | Worksheet_Change | (1) **行业切换核心**："适用的会计政策"或"明细分类"变更时，动态切换 G!I8/I9/I23/I24 和 S0!E7/E8/E22/E23 的公式引用（G101↔G102↔G300、S101↔S102↔S300）；(2) 管理账户名变更时联动更新 |
| **Sheet162** | Z6 | Worksheet_Change、Worksheet_FollowHyperlink | (1) A列新增行时自动生成指向 Z9 的超链接；(2) 点击超链接时启动双窗口并排比对模式（调用 DoubleWindows） |
| **Sheet163** | 索引 | Worksheet_FollowHyperlink、Worksheet_SelectionChange | (1) 点击索引超链接时：取消隐藏目标工作表及其附属表（-1/-2/-3/-4 后缀）并跳转；(2) 选区变更到第8行前8列时自动启用筛选器 |
| **Sheet24** | 索引_SW | Worksheet_Activate、Worksheet_FollowHyperlink | (1) 激活时自动扫描全部索引条目，通过 CountBlank 和 CountIf 对比底稿填写状态与预期空白数，自动更新 □/◆ 标识（□=未完成，◆=已完成）；(2) 特殊表格判定（S704-1/S704-2/S50-6/S50-7）；(3) 点击超链接时记录当前索引页到"账号管理"G5 |
| **Sheet217** | （特定底稿） | Worksheet_Activate | 激活时自动隐藏第14-19行中 A 列为空的行，实现动态行显示控制 |
| **Sheet225** | （税收优惠相关表） | Worksheet_FollowHyperlink、Worksheet_Change | 点击超链接或 C10:J29 区域变更时调用 CheckAndStoreValues() 进行税收优惠状态检查 |
| **Sheet154** | （特定功能表） | Worksheet_Activate、Worksheet_SelectionChange | 激活和选区变更时调用 ProcessData() 进行数据处理 |

### 3.2 标准底稿事件模块（超链接点击型）

以下 Sheet 模块均仅包含 `Worksheet_FollowHyperlink` 事件，点击超链接后调用 `AddRowForAuditSheetNormol(Me, Target)` 为普通底稿添加明细行：

Sheet7、Sheet8、Sheet9、Sheet10、Sheet11、Sheet12、Sheet13、Sheet14、Sheet15、Sheet16、Sheet19、Sheet20、Sheet21、Sheet22、Sheet23、Sheet25-Sheet153（部分）、Sheet155-Sheet160、Sheet164-Sheet170、Sheet171-Sheet177（空模块）等共 **100+ 个**

### 3.3 损益类底稿事件模块

以下 Sheet 模块的 `Worksheet_FollowHyperlink` 调用 `AddRowForAuditSheetPaL(Me, Target)` 为损益类底稿添加明细行：

Sheet178、Sheet179、Sheet180、Sheet181、Sheet182、Sheet183、Sheet184、Sheet185、Sheet186、Sheet187、Sheet210、Sheet211、Sheet230 等共 **20+ 个**

### 3.4 调整类底稿事件模块

调用 `AddRowForAuditSheetAdjust(Me, Target)` 的 Sheet 模块用于调整分录类底稿。

### 3.5 空模块（无自定义事件）

Sheet17、Sheet18、Sheet20-Sheet23、Sheet164-Sheet166、Sheet171-Sheet177、Sheet189-Sheet209、Sheet212-Sheet216、Sheet218-Sheet219、Sheet220-Sheet224、Sheet226-Sheet229、Sheet231-Sheet248 等大量 Sheet 模块无自定义事件代码，仅保留标准属性。

---

## 四、主系统核心数据流与勾稽关系

### 4.1 总体数据流图

辅系统 ──→ KM表（KM过渡表/KM科目表）──→ 主系统 Date_Distribute

│

▼

各审计底稿（A/B/C/D系列）

期初/期末/调整数据

│

▼

Z9（试算平衡表）

┌─────┼─────┐

▼ ▼ ▼

ZK3.1 ZK3.2 ZK5

资产负债 利润表 现金流量

│ │

▼ ▼

G（所得税审定表）

│

▼

S0（纳税申报主表）

│

▼

S101-S500（各附表）

│

▼

X9（自检结果输出）

### 4.2 核心勾稽关系链

#### 4.2.1 底稿 → Z9（试算平衡表）

**Z9 工作表是整个系统的核心数据枢纽**，其公式结构为：

| 列 | 内容 | 公式示例 |
|---|---|---|
| A | 项目名称 | 如"货币资金"、"应收账款"等 |
| B | 年初未审数 | `='A1-2'!C23`（引用对应底稿的期初审定数） |
| C | 年末未审数 | `='A1-2'!F23`（引用对应底稿的期末审定数） |
| D | 调整数借方 | `=ROUND(SUMIF('Z6'!$B:$B,A9,'Z6'!$E:$E),2)` |
| E | 调整数贷方 | `=ROUND(SUMIF('Z6'!$B:$B,A9,'Z6'!$F:$F),2)` |
| F | 审定数 | `=ROUND(C9+D9-E9,2)` |
| G | 索引 | 底稿索引号（如"A1"） |
| H | 期初校对 | `=ROUND(B9-'A1-2'!C23,2)`（应恒为0） |
| I | 期末校对 | `=ROUND(F9-'A1-2'!I23,2)`（应恒为0） |
| J | 企业准则 | `='ZK3.1'!A7`（反向校验） |

**勾稽关系要点**：

- B/C 列直接引用各底稿的 C23（期初）和 F23（期末）单元格
- D/E 列通过 SUMIF 从 Z6（审计调整汇总表）中按项目名称汇总借贷调整
- F = C + D - E（审定数 = 未审数 + 借方调整 - 贷方调整）
- H 列 = B - 底稿期初数（应为0，用于校对）
- I 列 = F - 底稿审定数（应为0，用于校对）

#### 4.2.2 Z6（审计调整汇总表）→ Z9

Z6 是审计调整分录的汇总存储表：

| 列 | 内容 |
|---|---|
| A | 序号 |
| B | 调整及重分类分录汇总表（项目名称，Z9 的 SUMIF 匹配键） |
| C | 二级明细 |
| D | 索引号 |
| E | 借方调整 |
| F | 贷方调整 |
| G | 备注（调整说明） |

**平衡校验**：`E133 - F133 <> 0` 时显示"不平"（Z6!E5 公式）

#### 4.2.3 Z9 → ZK3.1（资产负债表）

ZK3.1 资产负债表的项目直接通过公式引用 Z9 的审定数（F列），实现报表自动生成。

#### 4.2.4 Z9 → G（企业所得税审定表）

G 表是所得税汇算的核心桥梁：

| 列 | 内容 | 公式示例（G!行8） |
|---|---|---|
| C | 类别 | "利润总额计算" |
| D | 行次 | 1 |
| E | 项目 | "一、营业收入" |
| F | 会计未审数 | `='D1'!B23` |
| G | 会计调整数 | `=ROUND('D1'!D23-'D1'!C23,2)` |
| H | 企业申报数 | `=ROUND(F8+G8,2)` |
| I | 索引表 | "D1" |
| J | 税务调整数 | "***" |
| K | 税务审定数 | `='G101'!E8`（行业自适应） |
| L | 索引表 | "G101" |

**K 列的行业自适应引用**（由 Sheet161 Worksheet_Change 控制）：

- 一般企业：引用 G101
- 银行/保险/证券：引用 G102
- 事业单位：引用 G300

#### 4.2.5 G → S0（纳税申报主表）

S0 是企业所得税年度纳税申报主表：

| 行次 | 项目 | 申报金额公式 | 审核金额公式 |
|---|---|---|---|
| 1 | 营业收入 | `=G!F8` | `='S101'!C4` |
| 2 | 营业成本 | `=G!F9` | `='S201'!C4` |
| 3 | 税金及附加 | `=G!F10` | `=G!I10` |
| 4 | 销售费用 | `=G!F11` | `=G!I11` |

**E7/E8 的行业自适应引用**（由 Sheet161 Worksheet_Change 控制）：

- 一般企业：引用 S101
- 银行/保险/证券：引用 S102
- 事业单位：引用 S300

#### 4.2.6 S0 → S101-S500（各附表）

S0 的审核金额列引用各附表数据，S101（收入明细表）、S201（成本明细表）、S500（税收优惠明细表）等附表分别计算对应项目。

#### 4.2.7 底稿内部固定单元格约定

各审计底稿遵循统一的单元格约定：

| 单元格 | 含义 |
|---|---|
| C23 | 期初审定数 |
| F23 | 期末审定数 |
| I23 | 期末审定数（复核列） |
| I8 | G/S0 交叉引用公式 |
| I9 | G/S0 交叉引用公式 |
| B23 | 期初未审数（D系列底稿） |
| D23 | 借方发生额（D系列底稿） |
| C23 | 贷方发生额（D系列底稿） |

### 4.3 完整勾稽关系图

┌─────────────────────────────────────────────────────────────────┐

│ 辅系统（数据预处理） │

│ 科目余额表 → KM过渡表/KM科目表 → 月转年表 → 科目对照 │

│ 序时账 → 凭证抽查 → 抽查汇总 │

│ 固定资产/无形资产/长期待摊 折旧测算 │

│ 函证生成 → 银行函证/往来函证 │

└───────────────────────────┬─────────────────────────────────────┘

│ BindingFsys() 绑定

▼

┌─────────────────────────────────────────────────────────────────┐

│ 主系统（核心审计） │

│ │

│ ┌─── KM表 ───┐ Date_Distribute() │

│ │ KM过渡表 │──────────────→ 各审计底稿 A/B/C/D/E/F 系列 │

│ │ KM科目表 │ C23=期初 F23=期末 │

│ └────────────┘ │ │

│ ▼ │

│ ┌── Z9 试算平衡表 ──┐ │

│ │ B=期初 C=期末 │ │

│ │ D=SUMIF(Z6,E) │ │

│ │ E=SUMIF(Z6,F) │ │

│ │ F=C+D-E │ │

│ └──┬──────┬────┬───┘ │

│ │ │ │ │

│ ┌─────────┘ │ └──────────┐ │

│ ▼ ▼ ▼ │

│ ZK3.1 资产负债表 ZK3.2 利润表 ZK5 现金流量表 │

│ │ │ │

│ ▼ ▼ │

│ ┌─ G 所得税审定表 ─┐ │

│ │ D列=未审数 │ │

│ │ F列=企业申报数 │ │

│ │ K列=G101/102/300 │ │

│ └───────┬─────────┘ │

│ ▼ │

│ ┌─ S0 纳税申报主表 ─┐ │

│ │ D列=申报金额 │ │

│ │ E列=S101/102/300 │ │

│ └───────┬──────────┘ │

│ ▼ │

│ S101-S500 各附表 │

│ │ │

│ ▼ │

│ X9 自检结果输出 │

└─────────────────────────────────────────────────────────────────┘

---

## 五、主系统关键工作表公式

### 5.1 Z9（试算平衡表工作底稿）

**表头区域（A1:F5）**：

- A1: `无锡东林会计师事务所有限公司`
- A3: `被审计单位：` + 首页!F7
- A4: `项 目：试算平衡表工作底稿`
- A5: `项目基准日：` + 首页!F9
- F1: `编 制：` + 首页!F11
- F2: `日 期：` + 首页!F13
- F3: `复 核：` + 首页!H11
- F4: `日 期：` + 首页!H13
- F5: `索 引：Z9`

**数据区域（第7行起）**：

- A7: 表头行（项目/年初未审数/年末未审数/调整数借方/调整数贷方/审定数/索引/期初校对/期末校对/企业准则）
- A9: "货币资金"
- B9: `='A1-2'!C23`（年初未审数 = A1-2底稿期初数）
- C9: `='A1-2'!F23`（年末未审数 = A1-2底稿期末数）
- D9: `=ROUND(SUMIF('Z6'!$B:$B,A9,'Z6'!$E:$E),2)`（借方调整汇总）
- E9: `=ROUND(SUMIF('Z6'!$B:$B,A9,'Z6'!$F:$F),2)`（贷方调整汇总）
- F9: `=ROUND(C9+D9-E9,2)`（审定数）
- H9: `=ROUND(B9-'A1-2'!C23,2)`（期初校对，应为0）
- I9: `=ROUND(F9-'A1-2'!I23,2)`（期末校对，应为0）
- J9: `='ZK3.1'!A7`（准则交叉校验）

### 5.2 ZK3.1（资产负债表）

**表头区域**：

- A1: `企业会计准则`
- A2: `资 产 负 债 表`
- A3: `=首页!H9`（基准日年度）
- A4: `="编制单位："&首页!F7&"(公章)"`
- A5: 列标题 = `=首页!H9`（本年）和 `=首页!F9-1`（上年）

### 5.3 S0（企业所得税年度纳税申报主表）

**表头区域**：

- A1: `A100000`（申报表编号）
- A2: `企业所得税年度纳税申报主表`
- A3: `="税款所属期"&TEXT(首页!F9,"YYYY年MM月DD日")&"至"&TEXT(首页!H9,"YYYY年MM月DD日")`
- A4: `="纳税人名称："&首页!F7`
- A5: `="纳税人社会统一信用代码（纳税人识别号）:"&'X1'!G10`

**数据区域**：

- D7（申报金额）: `=G!F8`（引用G表企业申报数）
- E7（审核金额）: `='S101'!C4`（引用S101审核金额）

### 5.4 G（企业所得税纳税申报表审定表）

**表头区域**：

- A1-A5: 事务所名称、被审计单位、项目标题、基准日、索引号（均引用首页数据）

**数据区域（以行8为例）**：

- F8（会计未审数）: `='D1'!B23`
- G8（会计调整数）: `=ROUND('D1'!D23-'D1'!C23,2)`
- H8（企业申报数）: `=ROUND(F8+G8,2)`
- K8（税务审定数）: `='G101'!E8`（一般企业）/ `='G102'!E8`（银行保险证券）/ `=Sum('G300'!E9:E13)`（事业单位）

### 5.5 Z6（审计调整及重分类分录汇总表）

- E5: `=IF(ROUND(E133-F133,2)<>0,"不平","")`（借贷平衡校验）
- 第8行起为数据行：序号 | 项目名称 | 二级明细 | 索引号 | 借方调整 | 贷方调整 | 备注

### 5.6 首页

关键单元格：

- F7: 被审计单位名称（全表引用源）
- F9: 项目基准日-开始日
- H9: 项目基准日-结束日
- F11: 编制人
- F13: 编制日期
- H11: 复核人
- H13: 复核日期
- F17: 主管税务机关（下拉选择）

---

## 六、"账号管理"隐藏配置表结构

"账号管理"工作表为 **veryHidden** 状态，无法通过 Excel 界面直接查看，需通过 VBA 解除隐藏。

### 6.1 列结构

| 列范围 | 用途 | 关键数据 |
|---|---|---|
| A-F | 账户管理基础配置 | 用户名、密码、权限级别、到期日期等 |
| G1-G20 | 全局配置参数 | G3=被审计单位名称、G5=当前索引页、G11=FindErrorCell结果 |
| J-O | 工作表名称映射表 | 主表名、附属表名、索引号等 |
| **P** | **S表名\|G表名映射** | 格式为"S101\|G101"等，用于VBA在S系列和G系列间自动转换 |
| Q | 政策参考 | 税收政策文件名称 |
| R | 政策URL | 税收政策文件链接地址 |
| **AA** | **规则编号** | A0001-A0053，共53条风险规则 |
| **AB** | **风险表单** | 对应的纳税申报表附表类型（18种） |
| AC | 风险类型 | 风险分类标签 |
| AD | 触发条件 | 规则触发的公式/条件描述 |
| AE | 风险描述 | 风险点详细说明 |
| **AF** | **触发标记** | 0或1，1表示该规则已触发 |

### 6.2 风险规则覆盖的表单类型（18种）

A101010（一般企业收入）、A101020（金融企业收入）、A102010（一般企业成本）、A102020（金融企业成本）、A103000（事业单位收支）、A104000（期间费用）、A105000（纳税调整项目）、A105070（捐赠支出）、A105080（资产折旧）、A105090（资产损失）、A106000（亏损弥补）、A107010（免税收入）、A107020（减计收入）、A107030（加计扣除）、A107040（减免所得）、A108000（境外所得抵免）、A109000（跨地区分摊）等。

### 6.3 与 VBA 的联动关系

| VBA模块 | 读取/写入 | 具体位置 | 用途 |
|---|---|---|---|
| SelfCheck() | 读取 | AA:AF | 扫描已触发的风险规则并输出到X9 |
| Sheet161(账号管理) Worksheet_Change | 读写 | G列 | 行业切换时更新配置参数 |
| Sheet2(首页) Worksheet_Change | 读取 | G3 | 同步被审计单位名称 |
| Sheet162(Z6) Worksheet_Change | 读取 | P2:P8 | 工作表名称映射 |
| Sheet163(索引) Worksheet_FollowHyperlink | 读取 | P列 | 索引跳转时的工作表映射 |
| Other_Underuse.SheetMapping() | 读取 | P列 | 获取S-G表名映射 |
| Function_ChoiceManage.CheckAndStoreValues() | 写入 | G列 | 存储税收优惠选择状态 |
| ResetStandardChoices.SetValidationRules() | 读取 | 行业列表 | 更新行业下拉菜单 |
| UserForm THEDOOR | 读取 | P列 | 功能菜单按钮状态管理 |

---

## 七、SelfCheck 自检机制完整说明

### 7.1 执行入口

Sub SelfCheck()

运行路径：VBA 编辑器 → 标准模块 → Self_Check.bas → SelfCheck

### 7.2 完整执行流程

SelfCheck()

│

├─ Step 1: 清空 X9 工作表第9行起的 A:E 列内容

│

├─ Step 2: 调用 FindErrorCell() 函数

│ │

│ └─ 扫描 Z4 工作表 UsedRange 中的全部单元格

│ ├─ 检查条件1: IsError(cell.Value) → 公式返回错误值

│ └─ 检查条件2: InStr(cell, "勾稽差异") > 0 → 含"勾稽差异"文本

│ └─ 返回第一个匹配单元格地址 → 写入"账号管理"G11

│

├─ Step 3: 统计已触发风险点总数

│ └─ Tcount = COUNTA("账号管理"!AF:AF) - 1

│

├─ Step 4: 遍历"账号管理"AA列规则库

│ └─ For Each rng In "账号管理"!AF2:AF{lastRow}

│ ├─ If rng.Value = 1 Then（该规则已触发）

│ │ └─ 将 AA:AE 共5列数据复制到 X9 下一行

│ └─ 继续下一条

│

└─ Step 5: 在 X9!A7 写入扫描摘要

└─ "[已扫描{N}个已收录或预设风险点]"

### 7.3 输出结果（X9 工作表）

| 列 | 内容 | 来源 |
|---|---|---|
| A | 规则编号 | "账号管理"AA列 |
| B | 风险表单 | "账号管理"AB列 |
| C | 风险类型 | "账号管理"AC列 |
| D | 触发条件 | "账号管理"AD列 |
| E | 风险描述 | "账号管理"AE列 |
| A7 | 扫描摘要文本 | SelfCheck 动态生成 |

---

## 八、辅系统 VBA 模块清单

辅系统仅有 1 个标准 VBA 模块：

### 8.1 显示抽凭格式表（标准模块）

| 过程名 | 功能 |
|---|---|
| `显示抽凭格式表()` | 将 veryHidden 的"抽凭格式"工作表设为可见并选中，提示用户修改后记得重新隐藏 |
| `隐藏抽凭格式表()` | 将"抽凭格式"工作表重新设为 veryHidden，防止误操作修改工具模板 |

辅系统的绝大部分功能通过**工作表公式 + 数据验证 + 条件格式**实现，而非 VBA 代码。其核心数据处理逻辑嵌入在各工作表的 Excel 公式中。

---

## 九、辅系统关键工作表结构

### 9.1 主页（唯一可见工作表）

- 提供系统介绍和功能菜单栏（右侧按钮区域）
- 当前版本：20250211
- 推荐分辨率：1366×768

### 9.2 KM科目表（KM科目表）

| 列 | 内容 | 示例 |
|---|---|---|
| A | 科目码 | 1001、1101、1102 等 |
| B | 性质 | D（借方）/ C（贷方） |
| C | 科目名称 | 库存现金、交易性金融资产等 |
| D | 底稿索引 | A1-a、A2-a、A3-a 等 |

共 228 行，覆盖全部一级会计科目及其底稿索引映射。

### 9.3 KM过渡表

| 列 | 内容 |
|---|---|
| A | 报表科目 |
| B | DC（借贷方向） |
| C | 编码 |
| D | 原科目码 |
| E | 科目名称 |
| F | 期初数 |
| G | 本期累计发生借方 |
| H | 本期累计发生贷方 |
| I | 期末未审数 |
| J | 判断 |

共 274 行，作为辅系统原始科目余额数据到主系统标准科目的过渡转换层。

### 9.4 科目对照（科目抽查反馈控制表）

分为左右两个区域：

- **左侧（A:G）**：科目抽查反馈控制 — 原科目编码、科目名称、索引号、对应科目实存数/始存数、抽查反馈、科目控制
- **右侧（I:Q）**：底稿标准科目表 — 科目码、一级科目名称、底稿索引、预设抽取偏向

### 9.5 凭证抽查

| 列 | 内容 |
|---|---|
| A | 日期 |
| B | 凭证号 |
| C | 摘要 |
| D | 科目编码 |
| E | 科目名称 |
| F | 借方 |
| G | 贷方 |

右侧控制区域（J:L）：

- 抽样方式：大额抽样
- 抽样数量：5
- 抽样控制：允许重复

共 23,114 行数据，支持大数据量凭证抽样。

### 9.6 试算平衡表

- B9: `=ROUND(B10+B11,2)`（应收账款 = 应收账款净额 + 坏账准备）
- C9: `=ROUND(C10+C11,2)`
- H列：项目名称辅助列（如 P货币资金、P应收账款等，用于与 KM 过渡表匹配）

### 9.7 汇总报表（各月份职工薪酬分析表）

- E5 起：`=SUMIFS(序时账定表!$F:$F,序时账定表!$D:$D,汇总报表!$I$2,...)` 按月统计工资/福利费
- 参考科目列表：工资类=2211、收入类=6001、成本类=6401

### 9.8 其他关键工作表

| 工作表 | 行数 | 功能 |
|---|---|---|
| 序时账定表 | 23,113 | 标准化序时账（日期/凭证号/摘要/科目代码/科目名称/借方/贷方） |
| 月转年表 | 729 | 月度数据转年度汇总（科目代码/名称/币别/期初余额/累计发生额/期末余额） |
| 科目余额表 | - | 原始数据导入区（科目代码/名称/期初借方/贷方/本期借方/贷方/期末借方/贷方） |
| 固定资产 | 5,000 | 固定资产折旧测算（含当年折旧明细按月列示、税法差异相关列） |
| 无形资产 | 5,000 | 无形资产摊销测算 |
| 长期待摊 | 5,000 | 长期待摊费用摊销测算 |
| 银行函证 | 136 | 银行询证函数据 |
| 往来函证 | 54 | 往来询证函数据 |
| 函证生成 | 10 | 询证函生成器配置（事务所名称/被审计单位/截止时间/收件人信息等） |
| 凭证查看器 | 23,113 | 凭证数据浏览视图 |

---

## 十、辅→主数据传递链

### 10.1 传递路径

辅系统 主系统

────── ──────

科目余额表（原始数据）

│

▼

KM过渡表 ──────────────────────→ Date_Distribute()

│ │

▼ ▼

KM科目表 ←→ 科目对照 各审计底稿（A1-2、A2-2 等）

│

▼

Z9（试算平衡表）

### 10.2 传递方式

1. **BindingFsys()**（InfoEXchange.bas）：建立辅系统工作簿与主系统的链接路径
2. **Date_Distribute()**（Date_Distribute.bas）：读取 KM 表数据，按科目编码匹配底稿索引号，批量写入各底稿
3. **ApplyFilterA/B()**（InfoEXchange.bas）：对导入的序时账数据执行条件筛选

### 10.3 关键数据映射

| 辅系统列 | 主系统位置 | 说明 |
|---|---|---|
| KM过渡表.I（期末未审数） | 各底稿.F23 | 期末未审数 |
| KM过渡表.F（期初数） | 各底稿.C23 | 期初审定数 |
| KM科目表.A（科目码） | 科目对照.I列 → 底稿索引 | 科目→底稿映射 |
| 月转年表（年度汇总） | 各底稿.B23/D23/C23 | 年度发生额数据 |
| 固定资产（折旧测算） | B9-1底稿（固定资产折旧） | 折旧测算结果 |

---

## 十一、VBA ↔ 工作表联动矩阵

### 11.1 标准模块 ↔ 工作表读写关系

| VBA模块 | 读取的工作表 | 写入的工作表 |
|---|---|---|
| Date_Distribute | KM过渡表、KM科目表 | 各审计底稿（A/B/C/D/E/F系列） |
| CreatAuditSheet | Z9、Temp模板 | 新创建的审计底稿 |
| RenewTitle | 首页 | 全部工作表表头（A1:F5或A1:J5） |
| SelfCheck | Z4、账号管理(AA:AF) | X9、账号管理(G11) |
| FindErrorCell | Z4 | -（仅返回值） |
| Function_ChoiceManage | G701、G704、账号管理 | G系列、S0、账号管理 |
| ProcessData | G701、G704 | S0相关行 |
| Get_IeMessage | -（外部网页） | X1 |
| GetWorkingPapersForPrint | 全部底稿表 | 打印副本表 |
| PageChoserQuick | - | -（跳转到用户指定页面） |
| Index_Helper | 索引_SW | 索引_SW |
| InfoEXchange | 辅系统工作簿 | KM过渡表、KM科目表 |
| ResetStandardChoices | 账号管理 | 各表数据验证下拉菜单 |
| Other_Underuse | 账号管理(P列) | -（返回映射信息） |
| Print_Helper | 用户选定表 | PDF输出 |
| Annoation_SetType | Z4 | Z4（批注格式） |
| Calculate_Force | 全部工作表 | 全部工作表（强制重算） |

### 11.2 工作表事件模块 ↔ 触发源 ↔ 调用目标

| Sheet模块 | 触发事件 | 触发条件 | 调用目标 |
|---|---|---|---|
| Sheet2(首页) | Worksheet_Change | F17、F11变更 | 保护设置、账号管理G3同步 |
| Sheet161(账号管理) | Worksheet_Change | 明细分类/适用会计政策变更 | G!I8/I9/I23/I24、S0!E7/E8/E22/E23公式切换 |
| Sheet162(Z6) | Worksheet_Change | A列新增行 | 自动生成Z9超链接 |
| Sheet162(Z6) | Worksheet_FollowHyperlink | 点击超链接 | DoubleWindows双窗口 |
| Sheet163(索引) | Worksheet_FollowHyperlink | 点击超链接 | 取消隐藏目标表并跳转 |
| Sheet24(索引_SW) | Worksheet_Activate | 激活工作表 | 扫描全部底稿填写状态，更新□/◆ |
| Sheet225 | Worksheet_FollowHyperlink/Change | 点击超链接或C10:J29变更 | CheckAndStoreValues |
| Sheet217 | Worksheet_Activate | 激活工作表 | 隐藏空行（14-19行） |
| 100+个Sheet | Worksheet_FollowHyperlink | 点击超链接 | AddRowForAuditSheetNormol |
| 20+个Sheet | Worksheet_FollowHyperlink | 点击超链接 | AddRowForAuditSheetPaL |

---

## 十二、行业自适应公式切换机制

### 12.1 触发条件

在"账号管理"工作表中，当用户修改以下单元格时触发 Worksheet_Change 事件：

- **"适用的会计政策"** 或 **"明细分类"** 单元格

### 12.2 切换规则

| 选择的行业/分类 | G!I8 公式 | G!I9 公式 | S0!E7 公式 | S0!E8 公式 |
|---|---|---|---|---|
| **一般企业** | `='G101'!E8` | `='G101'!E9` | `='S101'!C4` | `='S101'!C5` |
| **银行/保险/证券** | `='G102'!E8` | `='G102'!E9` | `='S102'!C4` | `='S102'!C5` |
| **事业单位** | `=Sum('G300'!E9:E13)` | `=Sum('G300'!E10:E13)` | `=Sum('S300'!C5:C9)` | `=Sum('S300'!C6:C9)` |

### 12.3 影响范围

此切换机制确保了同一套主系统模板可适用于不同类型的企业，通过动态公式引用实现：

- **G101** = 一般企业收入明细表
- **G102** = 金融企业收入明细表
- **G300** = 事业单位收支明细表
- **S101** = 一般企业收入纳税调整明细表
- **S102** = 金融企业收入纳税调整明细表
- **S300** = 事业单位收支纳税调整明细表

切换后，G 主表和 S0 主表的所有引用这些附表的公式自动更新，确保数据引用的一致性和正确性。

---

## 附录 A：快捷键

| 快捷键 | 功能 | 对应VBA |
|---|---|---|
| Ctrl+E | 快速页面导航 | PageChoserQuick() |
| - | 自检运行 | SelfCheck() |
| - | 强制重算 | ForceToCalculate() |
| - | 更新表头 | RenewTitle() |
| - | 数据分发 | DateDistribute() |
| - | 创建底稿 | CreateHyperlinkTable() |

## 附录 B：X1 工作表（企业信息）

通过 IeMessage() 或 IeMessageNew() 从企查查/天眼查自动获取：

- G10: 统一社会信用代码（被 S0!A5 引用）
- 其他字段：企业名称、注册资本、经营范围、成立日期、法定代表人等

## 附录 C：Z4 工作表（勾稽关系检查表）

Z4 是主系统内置的勾稽关系验证矩阵，各单元格包含对跨表数据一致性的校验公式。当校验不通过时：

- 单元格返回错误值（被 FindErrorCell 的 IsError 检测）
- 或包含"勾稽差异"文本（被 FindErrorCell 的 InStr 检测）

Z4 的检查结果同时驱动 SelfCheck 的风险规则触发判断。

## 附录 D：F0-F4（审计报告工作表）

由 Get_Reports_New.bas 中的 getreport_pdf_new() 和 getreport_word_New() 使用，包含财务审计报告的标准模板内容和动态数据引用。

---

---

## 附录 E：主系统 VBA 源代码全集

> 以下为 `东林操作系统_项目名称.xlsm` 的全部 VBA 源代码。
> 包含 15 个标准模块（.bas）、1 个类模块（.cls）及 235+ 个工作表事件模块（Sheet*.cls）。
> 模块按字母顺序排列，便于查阅。

## Annoation_SetType.bas

Attribute VB_Name = "Annoation_SetType"

Sub AnnoationSetType()

Attribute AnnoationSetType.VB_ProcData.VB_Invoke_Func = " \n14"

Dim Countk As Integer

Dim rng As Range

If MsgBox("是否进行Z4表的附注编排，需要时间与内容变动相关！", vbYesNo, "【提示】") = vbYes Then

Application.ScreenUpdating = False

Sheets("Z4").Select

Countk = Sheets("Z4").[Q65536].End(xlUp).Row

For Each rng In Sheets("Z4").Range("Q1:Q" & Countk)

If rng = "**" Then

If IsError(rng.Offset(0, 1)) Then

MsgBox "Z4附注中文本存在公式错误，请查看具体行次的文本取数来源是否有格式或其他错误逻辑！" & Chr(10) & "异常所在行次为:第" & rng.Row & "行！", , "【提示】"

Application.ScreenUpdating = True

Exit Sub

End If

Select Case rng.Offset(0, 1).Value

Case Is = 0

If Sheets("Z4").Rows(rng.Row & ":" & rng.Row).RowHeight <> 1 Then

Sheets("Z4").Range("A" & rng.Row & ":I" & rng.Row).VerticalAlignment = xlDistributed

Sheets("Z4").Rows(rng.Row & ":" & rng.Row).RowHeight = 1

End If

Case 1 To 81

If Sheets("Z4").Rows(rng.Row & ":" & rng.Row).RowHeight <> 18.75 Then

Sheets("Z4").Range("A" & rng.Row & ":I" & rng.Row).VerticalAlignment = xlDistributed

Sheets("Z4").Rows(rng.Row & ":" & rng.Row).RowHeight = 18.75

End If

Case 82 To 167

If Sheets("Z4").Rows(rng.Row & ":" & rng.Row).RowHeight <> 32 Then

Sheets("Z4").Range("A" & rng.Row & ":I" & rng.Row).VerticalAlignment = xlDistributed

Sheets("Z4").Rows(rng.Row & ":" & rng.Row).RowHeight = 32

End If

Case 168 To 252

If Sheets("Z4").Rows(rng.Row & ":" & rng.Row).RowHeight <> 50 Then

Sheets("Z4").Range("A" & rng.Row & ":I" & rng.Row).VerticalAlignment = xlDistributed

Sheets("Z4").Rows(rng.Row & ":" & rng.Row).RowHeight = 50

End If

Case 253 To 337

If Sheets("Z4").Rows(rng.Row & ":" & rng.Row).RowHeight <> 70 Then

Sheets("Z4").Range("A" & rng.Row & ":I" & rng.Row).VerticalAlignment = xlDistributed

Sheets("Z4").Rows(rng.Row & ":" & rng.Row).RowHeight = 70

End If

Case 338 To 414

If Sheets("Z4").Rows(rng.Row & ":" & rng.Row).RowHeight <> 90 Then

Sheets("Z4").Range("A" & rng.Row & ":I" & rng.Row).VerticalAlignment = xlDistributed

Sheets("Z4").Rows(rng.Row & ":" & rng.Row).RowHeight = 90

End If

Case 415 To 589

If Sheets("Z4").Rows(rng.Row & ":" & rng.Row).RowHeight <> 110 Then

Sheets("Z4").Range("A" & rng.Row & ":I" & rng.Row).VerticalAlignment = xlDistributed

Sheets("Z4").Rows(rng.Row & ":" & rng.Row).RowHeight = 110

End If

Case 590 To 672

If Sheets("Z4").Rows(rng.Row & ":" & rng.Row).RowHeight <> 130 Then

Sheets("Z4").Range("A" & rng.Row & ":I" & rng.Row).VerticalAlignment = xlDistributed

Sheets("Z4").Rows(rng.Row & ":" & rng.Row).RowHeight = 130

End If

Case 673 To 842

If Sheets("Z4").Rows(rng.Row & ":" & rng.Row).RowHeight <> 150 Then

Sheets("Z4").Range("A" & rng.Row & ":I" & rng.Row).VerticalAlignment = xlDistributed

Sheets("Z4").Rows(rng.Row & ":" & rng.Row).RowHeight = 150

End If

Case 843 To 922

If Sheets("Z4").Rows(rng.Row & ":" & rng.Row).RowHeight <> 170 Then

Sheets("Z4").Range("A" & rng.Row & ":I" & rng.Row).VerticalAlignment = xlDistributed

Sheets("Z4").Rows(rng.Row & ":" & rng.Row).RowHeight = 170

End If

End Select

ElseIf rng = "*" Then

Sheets("Z4").Rows(rng.Row & ":" & rng.Row).RowHeight = 5

ElseIf rng = "*1" Then

Sheets("Z4").Rows(rng.Row & ":" & rng.Row).RowHeight = 20

ElseIf rng = "[auto]" Then

Sheets("Z4").Rows(rng.Row & ":" & rng.Row).EntireRow.AutoFit

End If

Next

MsgBox "附注已完成“初步”编排！编排效果请以打印预览界面为准！", , "【提示】"

Application.ScreenUpdating = True

End If

End Sub

Sub sadf()

Dim rng As Range

For Each rng In Sheets("Z4").Range("M2:M309")

If rng.Offset(0, -2) <> "" Then

rng.Offset(0, 1).Value = Sheets("Z4").Rows(rng.Row & ":" & rng.Row).RowHeight

End If

Next

End Sub

---

## Button_Class.cls

Attribute VB_Name = "Button_Class"

Attribute VB_Base = "0{FCFB3D2A-A0FA-1068-A738-08002B3371B5}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = False

Attribute VB_Exposed = False

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = False

Public WithEvents Cmd As MSForms.CommandButton '//全局变量，指向：按钮控件

Attribute Cmd.VB_VarHelpID = -1

Private Sub cmd_Click() '//自己设置按钮单击事件

Dim sha As Object

On Error Resume Next

Set sha = ActiveWorkbook.Sheets(Cmd.Caption)

If Err.Number = 0 Then

ActiveWorkbook.Sheets(Cmd.Caption).Activate

Else

ThisWorkbook.Activate

Sheets(Cmd.Caption).Activate

End If

End Sub

---

## Calculate_Force.bas

Attribute VB_Name = "Calculate_Force"

Option Base 1

Sub ForceToCalculate()

Dim Cularr()

Dim Cx As Integer

Dim Fx As Integer

Application.ScreenUpdating = False

On Error GoTo TIP:

If MsgBox("当系统出现公式不自动重算时使用（非设置原因），重算时间花费较长，请注意左下角状态栏确定重算在进行！", vbYesNo, "【提示】") = vbYes Then

For Each sha In Worksheets

If sha.Name <> "首页" And sha.Name <> "索引" And sha.Name <> " " And sha.Name <> "账号管理" And sha.Name <> "KM" Then

Erase Cularr()

Cx = 0

If sha.UsedRange.Rows.count <= 5000 And sha.UsedRange.Columns.count <= 100 Then

For Each rng In sha.UsedRange

If rng.HasFormula = True Then

Cx = Cx + 1

ReDim Preserve Cularr(1 To 2, Cx)

Cularr(1, Cx) = rng.Address(0, 0)

Cularr(2, Cx) = rng.formula

End If

Next

Else

MsgBox "目前重算操作的表格为" & sha.Name & "；" & Chr(13) & _

"检测中发现该表格的有效范围超过5000行或超过100列；" & Chr(13) & _

"检测中该表格的使用范围为" & sha.UsedRange.Address & Chr(13) & _

"请检查该表格实际数据有效范围，并针对提示的范围内，但实际是空白数据的行列区域进行删除操作；" & Chr(13) & _

"预计重算该表格所需资源或导致底稿崩溃，因此，所提示的该表格不会进行重算，请按提示检查后再重新执行强制重算。", , "【提示】"

End If

End If

If Cx > 0 Then

For Fx = 1 To Cx

sha.Range(Cularr(1, Fx)).Value = Cularr(2, Fx)

Application.StatusBar = GetProgress(Fx, Cx, sha.Name)

Next

Application.StatusBar = False

Cx = 0

End If

Next

Else

Application.ScreenUpdating = True

Exit Sub

End If

Application.ScreenUpdating = True

MsgBox "重算已完成！", , "【提示】"

Exit Sub

TIP:

MsgBox "系统重算至表格" & sha.Name & "单元格地址" & Cularr(1, Fx) & "遭遇错误，请自行检查该单元格公式是否存在问题！" & Chr(13) & "强制重算因错误终止，请按照指示检查错误后继续使用该功能！", , "【提示】"

ThisWorkbook.Sheets(sha.Name).Activate

Sheets(sha.Name).Range(Cularr(1, Fx)).Activate

Application.StatusBar = False

Application.ScreenUpdating = True

End Sub

Function GetProgress(curValue, maxValue, ShaName)

Dim i As Single, j As Integer, s As String, n As String

If curValue > maxValue Then curValue = maxValue

n = ShaName

i = maxValue / 20

j = curValue / i

s = String(j, "■") & String(20 - j, "□")

GetProgress = n & "重算中：" & s & FormatNumber(curValue / maxValue * 100, 2) & "%"

End Function

---

## CreatAuditSheet.bas

Attribute VB_Name = "CreatAuditSheet"

Sub CreateHyperlinkTable(Target As Range)

Dim clickedCell As Range

Set clickedCell = Target

Dim clickedCellFormatted As String

clickedCellFormatted = clickedCell.Worksheet.Name & "!" & clickedCell.Address(False, False) ' 相对引用

Dim subAddressFormatted As String

subAddressFormatted = Replace(clickedCell.Hyperlinks(1).SubAddress, "'", "") ' 去掉单引号

' 判断点击的单元格地址和链接指向的对象地址是否一致

If clickedCellFormatted = subAddressFormatted Then

' 提取新表格的名称

Dim newSheetName As String

newSheetName = clickedCell.Value ' 假设链接单元格包含要创建的表格的名称

' 确定新表格的位置

Dim insertIndex As String

insertIndex = GetInsertIndex(newSheetName)

' 复制名为 "Temp" 的表格作为模板

Dim templateSheet As Worksheet

Set templateSheet = ThisWorkbook.Sheets("Temp")

' 创建新的表格，表名同 clickedCell 的值

templateSheet.Copy After:=ThisWorkbook.Sheets(insertIndex)

ActiveSheet.Name = newSheetName

' 在 clickedCell 上创建超链接，指向新表格的 A6 单元格

Dim newSheet As Worksheet

Set newSheet = ThisWorkbook.Sheets(newSheetName)

clickedCell.Hyperlinks.Add Anchor:=clickedCell, Address:="", SubAddress:=newSheet.Name & "!A6", TextToDisplay:=newSheetName

With clickedCell.Font

.Underline = xlUnderlineStyleNone ' 无下划线

.Bold = True ' 加粗

.Color = RGB(0, 0, 255) ' 浅蓝色字体

End With

' 填充新表格的内容

Dim leftCell As Range

Set leftCell = clickedCell.Offset(0, -6) ' 左侧第6个单元格

newSheet.Range("A6").Value = leftCell.Value ' A6 单元格的值等于左侧第6个单元格的值

newSheet.Range("J5").Value = newSheetName ' J5 单元格的值等于 newSheetName

' 判断 newSheetName 首位字符

Dim firstChar As String

firstChar = Left(newSheetName, 1)

Dim formula As String

' 根据首位字符设置公式

If firstChar = "A" Then

formula = "=ROUND(F8+G8-H8,2)"

Else

formula = "=ROUND(F8-G8+H8,2)"

End If

' 设置 I8 单元格的公式

newSheet.Range("I8").formula = formula

' 寻找下一个有内容的单元格，然后停止填充

Dim nextCell As Range

Set nextCell = newSheet.Range("I8").End(xlDown)

If Not nextCell Is Nothing Then

Dim fillRange As Range

Set fillRange = newSheet.Range("I8:I" & nextCell.Row - 1)

newSheet.Range("I8").AutoFill Destination:=fillRange, Type:=xlFillDefault

End If

End If

End Sub

Function GetInsertIndex(newSheetName As String) As String

Dim ws As Worksheet

Dim prefix As String

Dim num As Integer

Dim TargetSheet As String

' 提取前缀（A、B、C等）和数值部分

prefix = Left(newSheetName, 1)

num = Val(Mid(newSheetName, 2))

' 循环遍历工作簿中的表格

For Each ws In ThisWorkbook.Worksheets

If Left(ws.Name, 1) = prefix Then

If Val(Mid(ws.Name, 2)) < num Then

TargetSheet = ws.Name

Exit For

End If

End If

Next ws

' 返回要插入的位置

GetInsertIndex = TargetSheet

End Function

---

## Date_Distribute.bas

Attribute VB_Name = "Date_Distribute"

Option Base 1

Option Explicit

' ========== 模块私有工作表校验函数（改名避免和其他模块重名冲突） ==========

Private Function SheetExists_FP(sheetName As String) As Boolean

Dim ws As Object

On Error Resume Next

Set ws = ThisWorkbook.Sheets(sheetName)

On Error GoTo 0

SheetExists_FP = Not ws Is Nothing

End Function

Sub DateDistribute()

Dim IMcount As Long

Dim BMcount As Long

Dim TargetRng As Range

Dim TargetRow As Long

Dim TargetName As Range

Dim lastRow As Long

Dim Tx As Long

Dim Ty As Long

Dim Tv As Integer

Dim TargetSheet As Worksheet

If Sheets("首页").Range("B2").Value = " " Then

MsgBox "功能修订中，暂禁止重复分配！", , "【提示】"

Exit Sub

End If

If Application.WorksheetFunction.Sum(Sheets("KM").Range("L:L")) = 0 Then

MsgBox "对KM表的L列统计需分配结果为0，不执行分配，请检查确认！", , "【提示】"

Sheets("KM").Activate

Exit Sub

End If

Application.ScreenUpdating = False

Application.Calculation = xlManual

IMcount = Sheets("KM").[I65536].End(xlUp).Row '统计需要判断的科目数量

lastRow = Sheets("KM").Cells(Sheets("KM").Rows.count, "A").End(xlUp).Row

Ty = 2

For Each TargetName In Sheets("KM").Range("H2:H" & IMcount)

If TargetName.Offset(0, 4).Value > 0 And InStr(TargetName.Value, "?") = 0 Then

' 改成调用本模块独有的校验函数，避免冲突

If SheetExists_FP(TargetName.Value) Then

If Sheets(TargetName.Value).Visible = 2 Then Sheets(TargetName.Value).Visible = True '不展示多余表格

For Tv = 1 To 4

If SheetExists_FP(TargetName.Value & "-" & Tv) Then

Sheets(TargetName.Value & "-" & Tv).Visible = True

End If

Next Tv

End If

Set TargetRng = Sheets(TargetName.Value).UsedRange.Find("审核标识", LookAt:=xlWhole, LookIn:=xlFormulas)

Set TargetSheet = Sheets(TargetName.Value)

If Not TargetRng Is Nothing Then

TargetRow = TargetRng.Row '审核标识的位置

If TargetRng.Offset(-2, 0).Value = "" Then

BMcount = TargetRng.Offset(-1, 0).End(xlUp).Row + 1

TargetRow = (TargetRow - 1) - BMcount

If TargetName.Offset(0, 4).Value - TargetRow > 0 Then

Call AddRowForAuditSheetNormolNoTip(TargetSheet, TargetName.Offset(0, 4).Value - TargetRow)

End If

ElseIf TargetRng.Offset(-2, 0) <> "" Then

Call AddRowForAuditSheetNormolNoTip(TargetSheet, TargetName.Offset(0, 4).Value)

BMcount = TargetRng.Offset(-1, 0).End(xlUp).Row + 1

End If

For Tx = Ty To lastRow

If Sheets("KM").Cells(Tx, 1).Value = TargetName.Offset(0, 2).Value Then

If Mid(TargetName.Value, 1, 1) <> "D" Then

Sheets(TargetName.Value).Range("B" & BMcount).Resize(TargetName.Offset(0, 4).Value, 5).Value = Sheets("KM").Cells(Tx, 3).Resize(TargetName.Offset(0, 4).Value, 5).Value

Else

Sheets(TargetName.Value).Range("A" & BMcount).Resize(TargetName.Offset(0, 4).Value, 1).Value = Sheets("KM").Cells(Tx, 3).Resize(TargetName.Offset(0, 4).Value, 1).Value

If TargetName.Offset(0, 3).Value = "D" Then

Sheets(TargetName.Value).Range("B" & BMcount).Resize(TargetName.Offset(0, 4).Value, 1).Value = Sheets("KM").Cells(Tx, 5).Resize(TargetName.Offset(0, 4).Value, 1).Value

Else

Sheets(TargetName.Value).Range("B" & BMcount).Resize(TargetName.Offset(0, 4).Value, 1).Value = Sheets("KM").Cells(Tx, 6).Resize(TargetName.Offset(0, 4).Value, 1).Value

End If

End If

Tx = Ty

Exit For

End If

Next Tx

End If

End If

Next

Application.ScreenUpdating = True

Application.Calculation = xlAutomatic

Sheets("首页").Range("B2") = " "

MsgBox "已完成分配！", , "【提示】"

End Sub

Sub AddRowForAuditSheetNormolNoTip(ws As Worksheet, AddRow As Long)

Dim Trange As Range

Dim InputValue As Variant

Dim InsertRange As Range

Dim StartCell As Range

Dim lastRow As Long

Set Trange = ws.Cells.Find(What:="审核标识", LookIn:=xlValues, LookAt:=xlPart, MatchCase:=False).Offset(-1, 0)

If Not Trange Is Nothing Then

InputValue = AddRow

If IsNumeric(InputValue) And InputValue > 0 Then

Set InsertRange = Trange.Resize(InputValue).EntireRow

InsertRange.Insert Shift:=xlUp

If Mid(ws.Name, 1, 1) <> "D" Then

Set StartCell = ws.Range("I8")

lastRow = Trange.Row + InputValue

Trange.Offset(0, 1).formula = "=round(sum(C8:C" & Trange.Row - 1 & "),2)"

Trange.Offset(0, 1).AutoFill Destination:=Trange.Offset(0, 1).Resize(1, 7)

StartCell.AutoFill Destination:=StartCell.Resize(lastRow - StartCell.Row - InputValue), Type:=xlFillDefault

If InStr(1, "A6A8A9B6B7B11", ws.Name) > 0 Then

Trange.Offset(0, 9).formula = "=round(sum(K8:K" & Trange.Row - 1 & "),2)"

Trange.Offset(0, 9).AutoFill Destination:=Trange.Offset(0, 9).Resize(1, 6)

StartCell.Offset(0, 7).AutoFill Destination:=StartCell.Offset(0, 7).Resize(lastRow - StartCell.Row - InputValue), Type:=xlFillDefault

End If

Else

Set StartCell = ws.Range("E8")

lastRow = Trange.Row + InputValue

Trange.Offset(0, 1).formula = "=round(sum(B8:B" & Trange.Row - 1 & "),2)"

Trange.Offset(0, 1).AutoFill Destination:=Trange.Offset(0, 1).Resize(1, 4)

StartCell.AutoFill Destination:=StartCell.Resize(lastRow - StartCell.Row - InputValue), Type:=xlFillDefault

End If

End If

End If

End Sub

---

## Fix_Program.bas

Attribute VB_Name = "Fix_Program"

Sub Fix_Form()

UserForm5.Show

End Sub

Sub EventsOn()

If Application.EnableEvents = False Then

Application.EnableEvents = True

MsgBox "检测到工作表事件异常，对应【异常情况Q&A】中的第15项，已进行修复。", , "【提示】"

Else

MsgBox "未见关联Q&A的第15项异常！", , "【提示】"

End If

End Sub

Sub Fix_FontStyle()

Dim sha As Worksheet

Dim rng As Range

Dim userInput As String

Dim Target() As String

Dim ShaName As String

Dim RngName As String

Dim TargetFormat As String

Application.ScreenUpdating = False

If MsgBox("修正【异常情况Q&A】中描述的情形2所遇到的问题。(会比较久)", vbYesNo, "【提示】") = vbYes Then

userInput = InputBox("请输入您按照【异常情况Q&A】指引中的说明，提供一个异常单元格样本，目标格式如：X4的A9", "【修复序号变日期的异常】")

If userInput = "" Or InStr(userInput, "的") = 0 Then

Application.ScreenUpdating = True

MsgBox "未输入或输入格式不符合规范", , "【提示】"

Exit Sub

End If

Target = Split(userInput, "的")

ShaName = Target(0)

RngName = Target(1)

TargetFormat = Sheets(Target(0)).Range(Target(1)).NumberFormat

If Sheets("首页").Unprotect = False Then Sheets("首页").Unprotect

For Each sha In ThisWorkbook.Worksheets

If sha.Visible = xlSheetVisible Then

If sha.UsedRange.count > 50000 Then

MsgBox sha.Name & "表单中发现其单元格超过5万个，可能存在大量无意义单元格增加判断工足量，建议删除一下空白行列再执行或自行调整！修复操作跳过该表。"

Else

For Each rng In sha.UsedRange

If rng.NumberFormat = TargetFormat Then

rng.NumberFormat = "General"

End If

Next

End If

End If

Next

End If

Application.ScreenUpdating = True

MsgBox "已完成指定格式的修复，请查看！", , "【提示】"

End Sub

---

## Function_ChoiceManage.bas

Attribute VB_Name = "Function_ChoiceManage"

Sub CheckAndStoreValues()

Dim ws As Worksheet

Dim wsS50 As Worksheet

Dim JSarray() As Variant

Dim YCarray() As Variant

Dim JSindex As Long

Dim YCindex As Long

Dim i As Long, j As Long

Dim rowHasValue As Boolean

Dim lastRow As Long

Dim cell As Range

Dim foundCells As Collection

Dim deleteRows As Collection

Dim insertCount As Long

Dim rowOffset As Long

' 初始化数组索引

JSindex = 0

YCindex = 0

' 设置工作表

Set ws = ThisWorkbook.Sheets("G50-8-1")

Set wsS50 = ThisWorkbook.Sheets("S50-8")

' 遍历C10:J21范围

For i = 10 To 21

rowHasValue = False

For j = 3 To 10 ' C列到J列

If ws.Cells(i, j).Value <> "" And ws.Cells(i, j).Value <> 0 Then

rowHasValue = True

Exit For

End If

Next j

' 如果该行有不为空且不为0的值，则将B列的值存入JSarray

If rowHasValue Then

ReDim Preserve JSarray(JSindex)

JSarray(JSindex) = ws.Cells(i, 2).Value

JSindex = JSindex + 1

End If

Next i

' 遍历C23:J28范围

For i = 23 To 28

rowHasValue = False

For j = 3 To 10 ' C列到J列

If ws.Cells(i, j).Value <> "" And ws.Cells(i, j).Value <> 0 Then

rowHasValue = True

Exit For

End If

Next j

' 如果该行有不为空且不为0的值，则将B列的值存入YCarray

If rowHasValue Then

ReDim Preserve YCarray(YCindex)

YCarray(YCindex) = ws.Cells(i, 2).Value

YCindex = YCindex + 1

End If

Next i

' 显示两个数组的元素个数

'MsgBox "JSarray 元素个数: " & JSindex & vbCrLf & "YCarray 元素个数: " & YCindex

' 在表单S50-8中处理A列以"28."和"29."开头的单元格

Set foundCells = New Collection

Set deleteRows = New Collection

' 查找以"28."开头的单元格

lastRow = wsS50.Cells(wsS50.Rows.count, 1).End(xlUp).Row

For Each cell In wsS50.Range("A1:A" & lastRow)

If Left(cell.Value, 3) = "28." Then

foundCells.Add cell

End If

Next cell

' 如果以"28."开头的单元格数量大于2，则仅保留28.1和28.2

If foundCells.count > 2 Then

For Each cell In foundCells

If cell.Value <> "28.1" And cell.Value <> "28.2" Then

deleteRows.Add cell.Row

Else

' 将28.1和28.2对应的C列值覆写为“（填写优惠事项名称）”

wsS50.Cells(cell.Row, 3).Value = "（填写优惠事项名称）"

End If

Next cell

Else

' 补充逻辑：当JSarray元素个数大于0但小于等于2时，填入对应C列

If JSindex > 0 And JSindex <= 2 Then

For Each cell In foundCells

If cell.Value = "28.1" Or cell.Value = "28.2" Then

If JSindex > 0 Then

wsS50.Cells(cell.Row, 3).Value = JSarray(JSindex - 1)

JSindex = JSindex - 1

End If

End If

Next cell

ElseIf JSindex = 0 Then

For Each cell In foundCells

If cell.Value = "28.1" Or cell.Value = "28.2" Then

wsS50.Cells(cell.Row, 3).Value = "（填写优惠事项名称）"

End If

Next cell

End If

End If

' 删除不需要的行（从下往上删除，避免错位）

For i = deleteRows.count To 1 Step -1

wsS50.Rows(deleteRows(i)).Delete

Next i

' 清空集合

Set foundCells = New Collection

Set deleteRows = New Collection

' 查找以"29."开头的单元格

For Each cell In wsS50.Range("A1:A" & lastRow)

If Left(cell.Value, 3) = "29." Then

foundCells.Add cell

End If

Next cell

' 如果以"29."开头的单元格数量大于2，则仅保留29.1和29.2

If foundCells.count > 2 Then

For Each cell In foundCells

If cell.Value <> "29.1" And cell.Value <> "29.2" Then

deleteRows.Add cell.Row

Else

' 将29.1和29.2对应的C列值覆写为“（填写优惠事项名称）”

wsS50.Cells(cell.Row, 3).Value = "（填写优惠事项名称）"

End If

Next cell

Else

' 补充逻辑：当YCarray元素个数大于0但小于等于2时，填入对应C列

If YCindex > 0 And YCindex <= 2 Then

For Each cell In foundCells

If cell.Value = "29.1" Or cell.Value = "29.2" Then

If YCindex > 0 Then

wsS50.Cells(cell.Row, 3).Value = YCarray(YCindex - 1)

YCindex = YCindex - 1

End If

End If

Next cell

ElseIf YCindex = 0 Then

For Each cell In foundCells

If cell.Value = "29.1" Or cell.Value = "29.2" Then

wsS50.Cells(cell.Row, 3).Value = "（填写优惠事项名称）"

End If

Next cell

End If

End If

' 删除不需要的行（从下往上删除，避免错位）

For i = deleteRows.count To 1 Step -1

wsS50.Rows(deleteRows(i)).Delete

Next i

' 处理JSarray和YCarray的插入逻辑

Call InsertRowsAndWriteValues(wsS50, "28.", JSarray, JSindex)

Call InsertRowsAndWriteValues(wsS50, "29.", YCarray, YCindex)

End Sub

Sub InsertRowsAndWriteValues(ws As Worksheet, prefix As String, arr() As Variant, arrCount As Long)

Dim lastRow As Long

Dim startRow As Long

Dim endRow As Long

Dim i As Long

Dim rowOffset As Long

' 查找prefix开头的行

lastRow = ws.Cells(ws.Rows.count, 1).End(xlUp).Row

For i = 1 To lastRow

If Left(ws.Cells(i, 1).Value, 3) = prefix Then

If ws.Cells(i, 1).Value = prefix & "1" Then

startRow = i

ElseIf ws.Cells(i, 1).Value = prefix & "2" Then

endRow = i

Exit For

End If

End If

Next i

' 如果JSarray或YCarray的元素个数大于2，则插入行

If arrCount > 2 Then

insertCount = arrCount - 2

For i = 1 To insertCount

ws.Rows(endRow).Insert Shift:=xlDown

Next i

' 重新编号

For i = startRow To endRow + insertCount

ws.Cells(i, 1).Value = prefix & (i - startRow + 1)

Next i

' 将数组内容写入C列

For i = 0 To arrCount - 1

ws.Cells(startRow + i, 3).Value = arr(i)

Next i

' 将D至L列的信息向下填充

Dim fillRange As Range

Set fillRange = ws.Range(ws.Cells(startRow, 4), ws.Cells(startRow, 12)) ' D至L列

fillRange.AutoFill Destination:=ws.Range(ws.Cells(startRow, 4), ws.Cells(endRow + insertCount, 12)), Type:=xlFillDefault

End If

End Sub

Sub ProcessData()

Dim wsG701 As Worksheet, wsS0 As Worksheet, wsG704 As Worksheet

Dim YHarrayF() As Variant, YHarrayD() As Variant, YHarrayC() As Variant

Dim JMarrayF() As Variant, JMarrayD() As Variant, JMarrayC() As Variant

Dim i As Long, j As Long, lastRow As Long, count As Long

Dim temp As String

Dim insertRow As Long

' 初始化工作表

Set wsG701 = ThisWorkbook.Sheets("G701")

Set wsS0 = ThisWorkbook.Sheets("S0")

Set wsG704 = ThisWorkbook.Sheets("G704")

' 处理G701表单数据

count = 0

For i = 8 To 44

If (wsG701.Cells(i, 4).Value <> 0 Or wsG701.Cells(i, 3).Value <> 0) And wsG701.Cells(i, 6).Value <> "" Then ' 修改为D列和F列

count = count + 1

ReDim Preserve YHarrayF(1 To count)

ReDim Preserve YHarrayD(1 To count)

ReDim Preserve YHarrayC(1 To count)

YHarrayF(count) = wsG701.Cells(i, 6).Value ' 修改为F列

YHarrayD(count) = wsG701.Cells(i, 4).Value ' 修改为D列

YHarrayC(count) = wsG701.Cells(i, 3).Value ' 修改为C列

End If

Next i

' 删除S0表单中A列前三位为"22."的行

lastRow = wsS0.Cells(wsS0.Rows.count, 1).End(xlUp).Row

For i = lastRow To 1 Step -1

temp = Left(wsS0.Cells(i, 1).Value, 3)

If temp = "22." Then

wsS0.Rows(i).Delete

End If

Next i

' 插入新行并填充数据（从上到下按数组顺序）

If count > 0 Then ' 修改为 count > 0

lastRow = wsS0.Cells(wsS0.Rows.count, 1).End(xlUp).Row

For i = 1 To lastRow

If wsS0.Cells(i, 1).Value = "22" Then

insertRow = i + 1 ' 记录插入行的位置

For j = 1 To count

wsS0.Rows(insertRow).Insert Shift:=xlDown

wsS0.Cells(insertRow, 1).Value = "22." & j

wsS0.Cells(insertRow, 3).Value = YHarrayF(j) ' 修改为F列

wsS0.Cells(insertRow, 4).Value = YHarrayC(j) ' 修改为C列

wsS0.Cells(insertRow, 5).Value = YHarrayD(j) ' 修改为D列

insertRow = insertRow + 1 ' 更新插入行的位置

Next j

Exit For

End If

Next i

End If

' 处理G704表单数据

count = 0

For i = 8 To 62

If (wsG704.Cells(i, 4).Value <> 0 Or wsG704.Cells(i, 3).Value <> 0) And wsG704.Cells(i, 6).Value <> "" Then ' 修改为D列和F列

count = count + 1

ReDim Preserve JMarrayF(1 To count)

ReDim Preserve JMarrayD(1 To count)

ReDim Preserve JMarrayC(1 To count)

JMarrayF(count) = wsG704.Cells(i, 6).Value ' 修改为F列

JMarrayD(count) = wsG704.Cells(i, 4).Value ' 修改为D列

JMarrayC(count) = wsG704.Cells(i, 3).Value ' 修改为C列

End If

Next i

' 删除S0表单中A列前三位为"31."的行

lastRow = wsS0.Cells(wsS0.Rows.count, 1).End(xlUp).Row

For i = lastRow To 1 Step -1

temp = Left(wsS0.Cells(i, 1).Value, 3)

If temp = "31." Then

wsS0.Rows(i).Delete

End If

Next i

' 插入新行并填充数据（从上到下按数组顺序）

If count > 0 Then ' 修改为 count > 0

lastRow = wsS0.Cells(wsS0.Rows.count, 1).End(xlUp).Row

For i = 1 To lastRow

If wsS0.Cells(i, 1).Value = "31" Then

insertRow = i + 1 ' 记录插入行的位置

For j = 1 To count

wsS0.Rows(insertRow).Insert Shift:=xlDown

wsS0.Cells(insertRow, 1).Value = "31." & j

wsS0.Cells(insertRow, 3).Value = JMarrayF(j) ' 修改为F列

wsS0.Cells(insertRow, 4).Value = JMarrayC(j) ' 修改为C列

wsS0.Cells(insertRow, 5).Value = JMarrayD(j) ' 修改为D列

insertRow = insertRow + 1 ' 更新插入行的位置

Next j

Exit For

End If

Next i

End If

End Sub

---

## Function_Public.bas

Attribute VB_Name = "Function_Public"

'清空剪贴板所需的引用

Option Explicit

#If VBA7 Then

Public Declare PtrSafe Function OpenClipboard Lib "user32" (ByVal hwnd As Long) As Long

Public Declare PtrSafe Function EmptyClipboard Lib "user32" () As Long

Public Declare PtrSafe Function CloseClipboard Lib "user32" () As Long

#Else

Public Declare Function OpenClipboard Lib "user32" (ByVal hwnd As Long) As Long

Public Declare Function EmptyClipboard Lib "user32" () As Long

Public Declare Function CloseClipboard Lib "user32" () As Long

#End If

Function ClearClipboard()

OpenClipboard (0&)

EmptyClipboard

CloseClipboard

End Function

Function CustomText(StrSign As String, T_Mol As Integer, T_con As Integer, T_rng As Range, ParamArray T_StrAndRng() As Variant) As String

Dim Rng_Count As Integer

Dim T_Var As Variant

Dim rng As Range

Dim Rng1 As Range

Dim Rng2 As Range

Dim Str1 As String

Dim Str2 As String

Dim Rng0 As Double

'暂设定3个参数，1是模式，2是生成范围（数值单元格范围），该范围仅用于判断逗号数量，3数组参数不能引用区域，而是"文字描述"+一个单元格（数值单元格），交叉来；

'2018,12,26新增strsing 作为末尾设置符号，可用";"或"。"，任意字符

'增加T_con 作为判断条件，判断位移量单元格的值，可为正负

If T_Mol <> 1 Then '自定义的模式,1or非1模式

For Each Rng1 In T_rng '判断涉及元素个数，决定逗号数量

If Rng1.Value <> 0 Or Rng1.Column + T_con > 0 Then

If Rng1.Value <> 0 Or Rng1.Offset(0, T_con).Value <> 0 Then

Rng_Count = Rng_Count + 1

End If

ElseIf Rng1.Value <> 0 Then

Rng_Count = Rng_Count + 1

End If

Next

Else

Rng_Count = Application.WorksheetFunction.count(T_rng)

End If

Rng_Count = Rng_Count - 1 '最终减1，决定“，”数量

For Each T_Var In T_StrAndRng

If IsObject(T_Var) Then

Set rng = T_Var

If rng.Offset(0, T_con).Value <> 0 Or rng.Value <> 0 Or T_Mol = 1 Then

If rng.Value = "" Then

Rng0 = 0

Else

Rng0 = rng.Value

End If

Str1 = Format(Rng0, "Standard") & "元"

Else

Str1 = ""

End If

Else

Str2 = T_Var

End If

If Str1 <> "" Then

If Rng_Count > 0 Then

CustomText = CustomText & Str2 & Str1 & "，"

Rng_Count = Rng_Count - 1

Str1 = ""

Else

CustomText = CustomText & Str2 & Str1

Str1 = ""

End If

End If

Next

If Len(CustomText) > 0 Then

CustomText = CustomText & StrSign

Else

CustomText = ""

End If

End Function

Function ExsitText(TargetRngNum As Range, TargetRngStr As Range, ShowSort As Integer)

Dim Trng As Range

Dim Tcount As Integer

Dim Tx As Integer

Dim Ty As Integer

Dim TarrNum()

Dim TarrStr()

TarrNum = Application.WorksheetFunction.Transpose(TargetRngNum)

TarrStr = Application.WorksheetFunction.Transpose(TargetRngStr)

For Tx = 1 To UBound(TarrNum)

If TarrNum(Tx) <> 0 Then

Ty = Ty + 1

If Ty = ShowSort Then

ExsitText = TarrStr(Tx)

Exit For

End If

End If

Next Tx

End Function

'用于网页搜索，支持IE核心无法处理中文内容的情形

Function UTF8EncodeURI(szInput)

Dim wch, uch, szRet

Dim X

Dim nAsc, nAsc2, nAsc3

If szInput = "" Then

UTF8EncodeURI = szInput

Exit Function

End If

For X = 1 To Len(szInput)

wch = Mid(szInput, X, 1)

nAsc = AscW(wch)

If nAsc < 0 Then nAsc = nAsc + 65536

If (nAsc And &HFF80) = 0 Then

szRet = szRet & wch

Else

If (nAsc And &HF000) = 0 Then

uch = "%" & Hex(((nAsc \ 2 ^ 6)) Or &HC0) & Hex(nAsc And &H3F Or &H80)

szRet = szRet & uch

Else

uch = "%" & Hex((nAsc \ 2 ^ 12) Or &HE0) & "%" & _

Hex((nAsc \ 2 ^ 6) And &H3F Or &H80) & "%" & _

Hex(nAsc And &H3F Or &H80)

szRet = szRet & uch

End If

End If

Next

UTF8EncodeURI = szRet

End Function

'加个字符串截取功能来处理网页信息

Function GetInfo(TT As String, Tx As String, Ty As String)

'传入三个变量，TT为被分析文本，Tx为头，Ty为尾，尾可以为空

If InStr(1, TT, Tx, vbTextCompare) > 0 Then

If Ty <> "" Then

GetInfo = Mid(TT, InStr(1, TT, Tx, vbTextCompare) + Len(Tx) + 0, InStr(1, TT, Ty, vbTextCompare) - InStr(1, TT, Tx, vbTextCompare) - (Len(Tx) + 0)) '+1是对每个名称后带“；”的位数；2019.2.18网站出现更新，他们去掉了“：”，需跟踪调整；预计该功能受限制太大；

Else

GetInfo = Mid(TT, InStr(1, TT, Tx, vbTextCompare) + Len(Tx) + 0, 999)

End If

Else

GetInfo = ""

End If

End Function

'使用特定方式获取网页图片并显示在底稿中用于推广

Function GetJpg()

On Error GoTo Err:

Dim StrHtml As String '获取搜索页代码

Dim StrText As String '获取有意义正文内容

Dim Reg As Object

Dim IeA As Object

Dim Doc, Xbody As Variant

Dim CountA As Integer

Dim Urlstr As String '假设所缓存的博客地址是固定的，以后若使用到轮流变换推广信息的话，做成数组吧

Dim Urljpg As String

Dim Urltalk As String '公告文字

Dim Urlver As String

Dim Picture '不指定类型，作为图片对象

Urlstr = "https://docs.qq.com/doc/DUmxNRHp1VE1ha0pu" '特定网页地址

'Urlstr = "https://alvinpyh.lofter.com/post/320f2d54_1c972885c" 原缓存内容地址

'https://docs.qq.com/dop-api/opendoc?tab=BB08J2&id=DV3Bxb3dQdHpycWp1&outformat=1&normal=1&startrow=0&endrow=60&wb=1&nowb=0&callback=clientVarsCallback&t=1613792847904&xsrf=c4c53820bc7207a3

'这个是QQ文档的地址，以后验证下，通过该方式获取

Dim HttpReq As Object

Set HttpReq = CreateObject("MSXML2.serverXMLHTTP.3.0")

HttpReq.Open "GET", Urlstr, False

HttpReq.setRequestHeader "if-Modified-Since", "0" '用于清算访问形成的缓存，否则底稿首次访问后，在不关闭的前提下，重新访问，其仍旧会访问已缓存的结果，造成无法更新；

HttpReq.send

Do Until HttpReq.readystate = 4

DoEvents

CountA = CountA + 1

If CountA > 2500 Then '2500次还读不出来，就默认是网络有问题吧

Set HttpReq = Nothing

Exit Function

End If

Loop

'MsgBox HttpReq.responseText

' Set Reg = CreateObject("vbscript.regexp") '用于正则表达式去除无意义字符

' Set IeA = CreateObject("InternetExplorer.Application") '使用IE对象法，针对Cookies和防盗链的限制

' IeA.Visible = False

' IeA.navigate Urlstr '以后要是企查查无法用了，需要重新分析所捕捉对象的网页构成

' Do Until IeA.readystate = 4

' DoEvents

' CountA = CountA + 1

' If CountA > 2500 Then '2500次还读不出来，就默认是网络有问题吧

' IeA.Quit

' Exit Function

' End If

' Loop

StrHtml = HttpReq.responseText '获取搜索页的源代码，目的在于取得搜索页的超链接数据，以跳转至有效信息页面

' Open ThisWorkbook.Path & "\a.txt" For Output As #1 '生成TXT文件

' Print #1, StrHtml '写入TXT的内容

' Close #1 '关闭文件句柄

'MsgBox GetInfo(StrHtml, "【Picb】", "【Pice】")

StrHtml = GetInfo(StrHtml, "【Blankb】", "【Blanke】")

Urljpg = GetInfo(StrHtml, "【Picb】", "【Pice】")

Urltalk = GetInfo(StrHtml, "【Strb】", "【Stre】")

Urlver = GetInfo(StrHtml, "【Verb】", "【Vere】")

'Urljpg = "http://imglf3.nosdn0.126.net/img/dG8rVm5PM2ZTeVQ1TU05TzgvTmVWWmlvWjNsOGlpeHRyTkRZaXNIRzBJald4c0syZGM0WGN3PT0.jpg"

'Set Picture = Sheets("首页").Shapes("SetPicture")

'Set Picture = Sheets("首页").Shapes.AddShape(msoShapeRectangle, 730, 65, 200, 120) '自创图片对象，left,top,width,height；不如预设一个白色框，指定展示

' Picture.Select

' Selection.ShapeRange.Fill.UserPicture Urljpg '填充到图片对象里

' If Urljpg <> "" Then '需要外链；目前暂设定图片不再更新，就用税协的二维码

' Sheets("首页").Shapes.Range("SetPicture").Fill.UserPicture Urljpg

' If Sheets("首页").Shapes.Range("SetPicture").Fill.Visible = False Then Sheets("首页").Shapes.Range("SetPicture").Fill.Visible = True

' End If

'Sheets("首页").Shapes.Range("SetPicture").Fill.UserPicture "C:\Users\<user>\Desktop\税协.jpg" 单机时引用自己本地的，一次性永久

If Urltalk <> "" And Urlver <> "" Then

If Sheets("首页").Unprotect = False Then Sheets("首页").Unprotect

Sheets("首页").Range("N8").Value = Urltalk

If Sheets("首页").Unprotect = False Then Sheets("首页").Unprotect

Sheets("首页").Range("M2").Value = Urlver

End If

'IeA.Quit

Set HttpReq = Nothing

Exit Function

' Open ThisWorkbook.Path & "\a.txt" For Output As #1 '生成TXT文件

' Print #1, StrHtml '写入TXT的内容

' Close #1 '关闭文件句柄

Err:

If Sheets("首页").Unprotect = False Then Sheets("首页").Unprotect

Sheets("首页").Range("N8").Value = "由于网络未联通或其他错误导致无法获取信息：" & "错误代码（" & VBA.Err.Number & "）" & "错误描述（" & VBA.Err.Description & "）"

End Function

'一般审定表增加行

Sub AddRowForAuditSheetNormol(ws As Worksheet, Target As Hyperlink)

Dim Trange As Range

Dim InputValue As Variant

Dim InsertRange As Range

Dim StartCell As Range

Dim lastRow As Long

If InStr(1, Target.TextToDisplay, "[添加行]", vbTextCompare) > 0 Then

Call ClearClipboard

Set Trange = ws.Cells.Find(What:="审核标识", LookIn:=xlValues, LookAt:=xlPart, MatchCase:=False).Offset(-1, 0)

If Not Trange Is Nothing Then

InputValue = InputBox("请输入要插入的行数：", "【提示】")

If IsNumeric(InputValue) And InputValue > 0 Then

Set InsertRange = Trange.Resize(InputValue).EntireRow

InsertRange.Insert Shift:=xlUp

Set StartCell = ws.Range("I8")

lastRow = Trange.Row + InputValue

Trange.Offset(0, 1).formula = "=round(sum(C8:C" & Trange.Row - 1 & "),2)"

Trange.Offset(0, 1).AutoFill Destination:=Trange.Offset(0, 1).Resize(1, 7)

StartCell.AutoFill Destination:=StartCell.Resize(lastRow - StartCell.Row - InputValue), Type:=xlFillDefault

If InStr(1, "A6A8A9B6B7B11", ws.Name) > 0 And ws.Range("K7").Value = "1年以内" Then

Trange.Offset(0, 9).formula = "=round(sum(K8:K" & Trange.Row - 1 & "),2)"

Trange.Offset(0, 9).AutoFill Destination:=Trange.Offset(0, 9).Resize(1, 6)

StartCell.Offset(0, 7).AutoFill Destination:=StartCell.Offset(0, 7).Resize(lastRow - StartCell.Row - InputValue), Type:=xlFillDefault

End If

Else

MsgBox "请输入有效的正整数来插入行。", vbExclamation

End If

Else

MsgBox "未找到包含审核标识的单元格。", vbExclamation

End If

End If

End Sub

'损益审定表增加行

Sub AddRowForAuditSheetPaL(ws As Worksheet, Target As Hyperlink)

Dim Trange As Range

Dim InputValue As Variant

Dim InsertRange As Range

Dim StartCell As Range

Dim lastRow As Long

If InStr(1, Target.TextToDisplay, "[添加行]", vbTextCompare) > 0 Then

Call ClearClipboard

Set Trange = ws.Cells.Find(What:="审核标识", LookIn:=xlValues, LookAt:=xlPart, MatchCase:=False).Offset(-1, 0)

If Not Trange Is Nothing Then

InputValue = InputBox("请输入要插入的行数：", "【提示】")

If IsNumeric(InputValue) And InputValue > 0 Then

Set InsertRange = Trange.Resize(InputValue).EntireRow

InsertRange.Insert Shift:=xlUp

Set StartCell = ws.Range("E8")

lastRow = Trange.Row + InputValue

Trange.Offset(0, 1).formula = "=round(sum(B8:B" & Trange.Row - 1 & "),2)"

Trange.Offset(0, 1).AutoFill Destination:=Trange.Offset(0, 1).Resize(1, 4)

StartCell.AutoFill Destination:=StartCell.Resize(lastRow - StartCell.Row - InputValue), Type:=xlFillDefault

Else

MsgBox "请输入有效的正整数来插入行。", vbExclamation

End If

Else

MsgBox "未找到包含审核标识的单元格。", vbExclamation

End If

End If

End Sub

'审计调整表增加行

Sub AddRowForAuditSheetAdjust(ws As Worksheet, Target As Hyperlink)

Dim Trange As Range

Dim InputValue As Variant

Dim InsertRange As Range

Dim StartCell As Range

Dim lastRow As Long

If InStr(1, Target.TextToDisplay, "[添加行]", vbTextCompare) > 0 Then

Call ClearClipboard

Set Trange = ws.Cells.Find(What:="合 计", LookIn:=xlValues, LookAt:=xlPart, MatchCase:=False)

If Not Trange Is Nothing Then

InputValue = InputBox("请输入要插入的行数：", "【提示】")

If IsNumeric(InputValue) And InputValue > 0 Then

Set InsertRange = Trange.Resize(InputValue).EntireRow

InsertRange.Insert Shift:=xlUp

Trange.Offset(0, 3).formula = "=round(sum(E9:E" & Trange.Row - 1 & "),2)"

Trange.Offset(0, 4).formula = "=round(sum(F9:F" & Trange.Row - 1 & "),2)"

Else

MsgBox "请输入有效的正整数来插入行。", vbExclamation

End If

Else

MsgBox "未找到包含合计行的单元格，底稿疑似被修改。", vbExclamation

End If

End If

End Sub

Function SheetExists(sheetName As String) As Boolean

On Error Resume Next

SheetExists = Not ThisWorkbook.Sheets(sheetName) Is Nothing

On Error GoTo 0

End Function

Function ExtractStringBetween(sourceString As String, startString As String, endString As String) As String

Dim startPos As Long

Dim endPos As Long

' 在源字符串中查找起始字符串的位置

startPos = InStr(1, sourceString, startString, vbTextCompare)

' 如果找到了起始字符串

If startPos > 0 Then

' 如果结束字符串为空，则直接取从起始字符串到末尾的部分

If endString = "" Then

ExtractStringBetween = Mid(sourceString, startPos + Len(startString))

Else

' 在源字符串中查找结束字符串的位置

endPos = InStr(startPos + 1, sourceString, endString, vbTextCompare)

' 如果找到了结束字符串

If endPos > 0 Then

' 提取两个字符串之间的部分

ExtractStringBetween = Mid(sourceString, startPos + Len(startString), endPos - startPos - Len(startString))

Else

' 如果未找到结束字符串，返回空字符串或其他适当的值

ExtractStringBetween = ""

End If

End If

Else

' 如果未找到起始字符串，返回空字符串或其他适当的值

ExtractStringBetween = ""

End If

End Function

Function RemoveSquareBrackets(inputStr As String) As String

Dim startPos As Integer

Dim endPos As Integer

' 寻找第一个 "[" 的位置

startPos = InStr(1, inputStr, "[")

' 寻找与第一个 "[" 对应的 "]"

endPos = InStr(startPos, inputStr, "]")

' 如果找到了 "[" 和 "]"

If startPos > 0 And endPos > 0 Then

' 去除第一组 "[]" 中的内容

RemoveSquareBrackets = Mid(inputStr, 1, startPos - 1) & Mid(inputStr, endPos + 1)

Else

' 如果没有找到 "[" 或 "]"

RemoveSquareBrackets = inputStr

End If

End Function

Function ExtractRemainingText(inputString As String, keyword As String) As String

Dim keywordPosition As Long

' 查找关键词在输入字符串中的位置

keywordPosition = InStr(inputString, keyword)

If keywordPosition > 0 Then

' 如果找到关键词，返回关键词后面的部分

ExtractRemainingText = Mid(inputString, keywordPosition + Len(keyword))

Else

' 如果未找到关键词，返回空字符串或其他适当的值

ExtractRemainingText = ""

End If

End Function

Function FindErrorCell() As String

Dim ws As Worksheet

Dim cell As Range

' 指定工作表

Set ws = Worksheets("Z4") ' 请根据实际工作表名称修改

' 遍历所有已使用的单元格

For Each cell In ws.UsedRange

' 检查单元格是否包含 #DIV/0! 错误或字体颜色为红色

If IsError(cell.Value) Or InStr(cell, "勾稽差异") > 0 Then

' 返回找到的单元格地址

FindErrorCell = cell.Address

Exit Function

End If

Next cell

' 如果未找到符合条件的单元格，则返回空字符串

FindErrorCell = 0

End Function

'双窗模式提示

Sub DoubleWindows()

If Sheets("账号管理").Range("G10") = True Then

MsgBox "开启双窗模式！" & Chr(10) & "使用需注意事项：" & Chr(10) & "1.该模式下点击Z6表中的索引号会产生一个新的窗口界面，便于用户核对和引用调整数据；" & Chr(10) & "2.若不使用，注意优先关闭右侧新创建的窗口，否则新建窗口会被保留为最终底稿！", , "【提示】双窗模式"

End If

End Sub

Function CheckWorksheetsExistence() As Integer

Dim ws As Worksheet

Dim IndexSheet As Worksheet

Dim LastRowC As Long, LastRowG As Long, LastRowK As Long, MaxLastRow As Long

Dim T1() As String

Dim i As Long, j As Long

Dim MissingSheets As String

Dim SheetExists As Boolean

Set IndexSheet = ThisWorkbook.Worksheets("索引")

' 获取"索引"表C、J、K列的最后一行

LastRowC = IndexSheet.Cells(IndexSheet.Rows.count, "C").End(xlUp).Row

LastRowG = IndexSheet.Cells(IndexSheet.Rows.count, "G").End(xlUp).Row

LastRowK = IndexSheet.Cells(IndexSheet.Rows.count, "K").End(xlUp).Row

' 确定最大最后一行

MaxLastRow = Application.WorksheetFunction.Max(LastRowC, LastRowG, LastRowK)

' 定义数组T1大小并填充数据

ReDim T1(1 To MaxLastRow - 2, 1 To 3) ' 从第3行开始，1到3列

For i = 3 To MaxLastRow

T1(i - 2, 1) = IndexSheet.Cells(i, "C").Value

T1(i - 2, 2) = IndexSheet.Cells(i, "G").Value

T1(i - 2, 3) = IndexSheet.Cells(i, "K").Value

Next i

' 初始化缺失工作表的记录

MissingSheets = ""

' 遍历数组T1

For i = LBound(T1, 1) To UBound(T1, 1)

For j = LBound(T1, 2) To UBound(T1, 2)

If T1(i, j) <> "" And T1(i, j) <> "0" Then

SheetExists = False

For Each ws In ThisWorkbook.Worksheets

If ws.Name = T1(i, j) Then

SheetExists = True

Exit For

End If

Next ws

' 如果不存在，记录缺失的工作表

If Not SheetExists Then

MissingSheets = MissingSheets & T1(i, j) & vbNewLine

End If

End If

Next j

Next i

' 返回结果

If MissingSheets <> "" Then

MsgBox "以下工作表未找到，自检底稿完整性异常，请针对所列表单改名进行修正，已删除表单的按空白模板补回处理：" & vbNewLine & MissingSheets, vbExclamation, "【程序中断】"

CheckWorksheetsExistence = 1

Else

CheckWorksheetsExistence = 0

End If

End Function

---

## GetWorkingPapersForPrint.bas

Attribute VB_Name = "GetWorkingPapersForPrint"

Option Base 1

Sub GetWPFP()

Dim Rx As Integer

Dim Rarr()

Dim sha As Worksheet

Dim ADstring As String

Dim CDstring As String

Dim BDstring As String

Dim BJrng As Range

Dim BJadd As String

Dim BJNUM As Integer

Application.ScreenUpdating = False

Application.DisplayAlerts = False

ADstring = Application.ThisWorkbook.Path

CDstring = "【底稿打印】" & Sheets("首页").Range("F7") & "(" & Mid(Sheets("首页").Range("H9"), 1, 4) & ").xlsx"

BDstring = ADstring & "\" & CDstring

If MsgBox("提取底稿打印版本到底稿文件的目录下?" & Chr(10) & "点击确定后,需等待数秒!", vbQuestion + vbYesNo, "【提示】") = vbYes Then

Call BlankSheetShow

Call BlankSheetHide

For Each sha In Worksheets

If sha.Name <> "KM" And sha.Name <> "首页" And sha.Name <> "索引" And sha.Visible = xlSheetVisible Then

Rx = Rx + 1

ReDim Preserve Rarr(Rx)

Rarr(Rx) = sha.Name

End If

Next

ThisWorkbook.Sheets(Rarr()).Select

ThisWorkbook.Unprotect

Sheets(Rarr()).Copy

ThisWorkbook.Protect STRUCTURE:=True, Windows:=False

Sheets(Rarr()).Select

Cells.Copy

Cells.PasteSpecial Paste:=xlPasteValues, Operation:=xlNone, SkipBlanks:=False, Transpose:=False

ChDir ADstring

ActiveWorkbook.SaveAs Filename:=BDstring, FileFormat:=xlOpenXMLWorkbook, CreateBackup:=False

Else

Application.ScreenUpdating = True

Exit Sub

End If

For Each sha In ActiveWorkbook.Worksheets

If sha.Name = "X4" Then

BJNUM = 1

Else

BJNUM = 0

End If

Set BJrng = sha.Cells.Find("[边界]", LookAt:=xlWhole)

If Not BJrng Is Nothing Then

BJadd = BJrng.Address(0, 0)

sha.Range(BJadd).EntireColumn.ClearContents

Range(sha.Range(BJadd).Offset(0, 1).EntireColumn, sha.Range(BJadd).Offset(0, 1).EntireColumn.End(xlToRight)).Delete

Range(sha.Range(BJadd).EntireRow, sha.Range(BJadd).EntireRow.End(xlDown)).Delete

End If

Set BJrng = sha.Cells.Find("检查内容 ：", LookAt:=xlWhole)

If BJrng Is Nothing Then

Set BJrng = sha.Cells.Find("编 制：", LookAt:=xlWhole)

If Not BJrng Is Nothing Then

BJadd = BJrng.Offset(0, 2 + BJNUM).Address(0, 0)

sha.Range(BJadd).EntireColumn.ClearContents

Range(sha.Range(BJadd).Offset(0, 1).EntireColumn, sha.Range(BJadd).Offset(0, 1).EntireColumn.End(xlToRight)).Delete

End If

End If

Next

Application.ScreenUpdating = True

Application.DisplayAlerts = True

Workbooks(CDstring).Save

MsgBox "打印版本底稿获取成功！", , "【提示】"

End Sub

---

## Get_IeMessage.bas

Attribute VB_Name = "Get_IeMessage"

Option Explicit

'2019年1月3日新增功能，获取企查查网站提供的工商信息

'2019.2.18；需追踪网站进行数据爬取，但是网站更新样式后则需要重新分析，预计该功能不存在可行性

Sub IeMessage()

If MsgBox("本功能尚未完成!" & Chr(13) & "安装360浏览器则请勿使用，暂不支持；" & Chr(13) & "确认开始抓取信息后，请勿进行其他操作，稍等结果提示！（弹窗）" & Chr(13) & Chr(13) & "是否确认使用该功能获取基本工商信息？" & Chr(13) & "选否则直接打开引用来源网页！", vbYesNo + vbQuestion, "【系统提示】") = vbYes Then

On Error Resume Next

Dim StrHtml As String '获取搜索页代码

Dim StrText As String '获取有意义正文内容

Dim PartName As String ' 公司名称

Dim StrHref As String '获取超链接字符串

Dim StrHuman As String '法人名称不便在内容中取得，改为在搜索结果中获取，需要额外进行一次正则表达式清洗数据

Dim Reg As Object

Dim IeA As Object

Dim Doc, Xbody As Variant

Dim TimesA, TimesB, TimesC, TimesD As Integer

Dim Tmatch As Variant

Dim CountA, CountB, CountC As Integer '统计加载结果，如果单次超过1500，判断为存在网络问题，给予重试机会 20200103

Dim IndependentTF As Boolean '判断是否为独立法人

IndependentTF = False

If Sheets("首页").Range("F7") = "深圳市XXX有限公司" Or Sheets("首页").Range("F7") = "" Then

MsgBox "首页未录入公司名称，无法抓取目标数据！", vbExclamation, "【系统提示】"

Exit Sub '加个限制，避免无意义调用

End If

PartName = Sheets("首页").Range("F7").Value

Set Reg = CreateObject("vbscript.regexp") '用于正则表达式去除无意义字符

Set IeA = CreateObject("InternetExplorer.Application") '使用IE对象法，针对Cookies和防盗链的限制

IeA.Visible = False

IeA.navigate "https://www.qcc.com/web/search?key=" & UTF8EncodeURI(PartName) '以后要是企查查无法用了，需要重新分析所捕捉对象的网页构成

重启A001:

Do Until IeA.readystate = 4

DoEvents

CountA = CountA + 1

If CountA > 1500 Then

If MsgBox("未能加载网页[错误代码A001]，网络状态存在异常，是否重试！", vbYesNo + vbExclamation, "【系统提示】") = vbYes Then

GoTo 重启A001:

Else

IeA.Quit

Exit Sub

End If

End If

Loop

Set Doc = IeA.Document

Set Xbody = Doc.body

StrHtml = Xbody.innerhtml '获取搜索页的源代码，目的在于取得搜索页的超链接数据，以跳转至有效信息页面

StrHtml = Mid(StrHtml, InStr(1, StrHtml, "/firm"), 5000) '20200103更新，原网页元素信息太多了，截取一部分用就够了

With Reg '利用正则表达式去除一些无意义内容，便于接下来的分析

.Global = True

.MultiLine = True '多行

.Pattern = "\s" '设置条件，替换空格、制表符、换页符等乱七八糟的玩意

'Set Tmatch = .Excute(StrHtml)

StrHtml = .Replace(StrHtml, "")

End With

If InStr(1, IeA.LocationURL, "user_login", vbTextCompare) > 0 Then '通过LocationURL属性获取当前浏览地址，确认其变化成带有用户登录的界面

If MsgBox("该功能目前以“企查查”网站为源抓取工商信息，并非推荐使用；" & Chr(13) & "需打开原版IE进行登录，登录后持续一周不限制查询；" & Chr(13) & "是否继续使用该功能获取工商信息，打开原版IE进行登录？", vbOKCancel + vbQuestion, "【系统提示】") = vbOK Then

IeA.Visible = True

IeA.navigate "https://www.qichacha.com/user_login"

Do Until IeA.readystate = 4

DoEvents

CountC = CountC + 1

If CountC > 3000 Then

Exit Do

End If

Loop

MsgBox "登录后，原版IE可关闭；重新点击底稿按钮启用信息抓取！", vbInformation, "【系统提示】"

Exit Sub

Else

IeA.Quit

Exit Sub

End If

End If

With Reg '利用正则表达式去除一些无意义内容，便于接下来的分析

.Global = True

.MultiLine = True '多行

.Pattern = "<[^>]*>" '用于去除"<*>"等html网页内容的的规则

'Set Tmatch = .Excute(StrHtml)

StrHuman = .Replace(StrHtml, "") '针对法人信息清洗一次数据，单独调用

End With

Set Doc = Nothing

Set Xbody = Nothing

TimesC = InStr(1, StrHtml, "firm", vbTextCompare)

TimesD = InStr(1, StrHtml, "html", vbTextCompare)

StrHref = Mid(StrHtml, TimesC + 4, TimesD - TimesC + 4) 'C要加4是因为firm是可以抓取后关键地址的，但firm本身对回应上市公司和非上市公司，非上市公司没有cbase，但使用cbase仍旧可以关联到基本信息页面；

IeA.navigate "https://www.qcc.com/cbase" & StrHref '用已获取的超链接从IE对象处打开内容页面

'Sheets("X1").Range("J1") = StrHtml

重启A002:

Do Until IeA.readystate = 4

DoEvents

If CountB > 1500 Then

If MsgBox("未能加载网页[错误代码A002]，网络状态存在异常，是否重试！", vbYesNo + vbExclamation, "【系统提示】") = vbYes Then

GoTo 重启A002:

Else

IeA.Quit

Exit Sub

End If

End If

Loop

Set Doc = IeA.Document

Set Xbody = Doc.body

StrText = Xbody.innerText

With Reg '利用正则表达式去除一些无意义内容，便于接下来的分析

.Global = True

.MultiLine = True '多行

.Pattern = "\s" '设置条件，替换空格、制表符、换页符等乱七八糟的玩意

'Set Tmatch = .Excute(StrText)

StrText = .Replace(StrText, "")

StrText = Mid(StrText, InStr(1, StrText, "查看工商官网快照历史营业执照信息", vbTextCompare), 1000) '20200103更新

'Sheets("X1").Range("J2") = StrText

End With

Set Reg = Nothing

Set Tmatch = Nothing

TimesA = InStr(1, StrText, "通知我法定代表人", vbTextCompare) '20200103更新

If TimesA = 0 Then

TimesA = InStr(1, StrText, "通知我负责人", vbTextCompare)

IndependentTF = True

End If

TimesB = InStr(TimesA, StrText, "功能自身风险", vbTextCompare) '20200103更新

StrText = Mid(StrText, TimesA, TimesB - TimesA) '获取最终待分析的基本信息数据范围

Do While IsNumeric(Right(StrText, 1))

StrText = Left(StrText, Len(StrText) - 1)

Loop

'Sheets("X1").Range("J3") = StrText

If IndependentTF = False Then

Sheets("X1").Range("E7").Value = GetInfo(StrText, "通知我法定代表人", "关联") '20200410更新

Else

Sheets("X1").Range("E7").Value = GetInfo(StrText, "通知我负责人", "关联")

Sheets("X1").Range("D7").Value = "负责人"

End If

Sheets("X1").Range("C7").Value = GetInfo(StrText, "企业类型", "营业期限") '20200410更新

Sheets("X1").Range("C8").Value = GetInfo(StrText, "成立日期", "注册资本") '2020410更新

Sheets("X1").Range("C9").Value = GetInfo(StrText, "企业地址", "查看地图附近") '20200410更新

Sheets("X1").Range("C10").Value = GetInfo(StrText, "企业经营范围", "") '20200103更新

Sheets("X1").Range("G10").Value = GetInfo(StrText, "统一社会信用代码", "组织机构代码") '20200410更新

IeA.Quit

If (GetInfo(StrText, "通知我法定代表人", "关联") <> "" Or GetInfo(StrText, "通知我负责人", "关联") <> "") And GetInfo(StrText, "企业类型", "营业期限") <> "" Then

MsgBox "工商信息抓取完成！仅供参考使用，注意核对！", vbInformation, "【系统提示】"

Else

MsgBox "数据抓取失败！" & Chr(13) & "请检查网络状态再尝试，或按传统方式填制表格！", vbExclamation, "【系统提示】"

End If

Else

If Sheets("首页").Range("F7") = "深圳市XXX有限公司" Or Sheets("首页").Range("F7") = "" Then

MsgBox "首页未录入公司名称，无法抓取目标数据！", vbExclamation, "【系统提示】"

Exit Sub '加个限制，避免无意义调用

End If

PartName = Sheets("首页").Range("F7").Value

Set Reg = CreateObject("vbscript.regexp") '用于正则表达式去除无意义字符

Set IeA = CreateObject("InternetExplorer.Application") '使用IE对象法，针对Cookies和防盗链的限制

IeA.Visible = True

IeA.navigate "https://www.qichacha.com/search?key=" & UTF8EncodeURI(PartName) '以后要是企查查无法用了，需要重新分析所捕捉对象的网页构成

End If

End Sub

Sub IeMessageNew()

If MsgBox("本功能尚未完成!" & Chr(13) & "安装360浏览器则请勿使用，暂不支持；" & Chr(13) & "确认开始抓取信息后，请勿进行其他操作，稍等结果提示！（弹窗）" & Chr(13) & Chr(13) & "是否确认使用该功能获取基本工商信息？" & Chr(13) & "选否则直接打开引用来源网页！", vbYesNo + vbQuestion, "【系统提示】") = vbYes Then

On Error Resume Next

Dim StrHtml As String '获取搜索页代码

Dim StrText As String '获取有意义正文内容

Dim PartName As String ' 公司名称

Dim StrHref As String '获取超链接字符串

Dim StrHuman As String '法人名称不便在内容中取得，改为在搜索结果中获取，需要额外进行一次正则表达式清洗数据

Dim Reg As Object

Dim IeA As Object

Dim Doc, Xbody As Variant

Dim TimesA, TimesB, TimesC, TimesD As Integer

Dim Tmatch As Variant

Dim CountA, CountB, CountC As Integer '统计加载结果，如果单次超过1500，判断为存在网络问题，给予重试机会 20200103

Dim IndependentTF As Boolean '判断是否为独立法人

Dim Regex As Object '#01政策表达式

Dim matches As Object '#01政策表达式

Dim match As Object '#01政策表达式

Dim Lines() As String

Dim CleanedText As String

Dim Ti As Integer

Dim StrInfos() As String

Dim Tx As Integer

Dim PowerMan As String

IndependentTF = False '用于判断何时开始合并网页数据

If Sheets("首页").Range("F7") = "深圳市XXX有限公司" Or Sheets("首页").Range("F7") = "" Then

MsgBox "首页未录入公司名称，无法抓取目标数据！", vbExclamation, "【系统提示】"

Exit Sub '加个限制，避免无意义调用

End If

PartName = Sheets("首页").Range("F7").Value

Set Reg = CreateObject("vbscript.regexp") '用于正则表达式去除无意义字符

Set IeA = CreateObject("InternetExplorer.Application") '使用IE对象法，针对Cookies和防盗链的限制

IeA.Visible = False

IeA.navigate "https://www.tianyancha.com/search?key=" & UTF8EncodeURI(PartName) '以后要是企查查无法用了，需要重新分析所捕捉对象的网页构成

重启A001:

Do Until IeA.readystate = 4

DoEvents

CountA = CountA + 1

If CountA > 1500 Then

If MsgBox("未能加载网页[错误代码A001]，网络状态存在异常，是否重试！", vbYesNo + vbExclamation, "【系统提示】") = vbYes Then

GoTo 重启A001:

Else

IeA.Quit

Exit Sub

End If

End If

Loop

Set Doc = IeA.Document

Set Xbody = Doc.body

StrHtml = Xbody.innerhtml '获取搜索页的源代码，目的在于取得搜索页的超链接数据，以跳转至有效信息页面

Set Regex = CreateObject("VBScript.RegExp")

Regex.Global = True

Regex.Pattern = "href=""(.*?)"""

Set matches = Regex.Execute(StrHtml)

For Each match In matches

If InStr(match.SubMatches(0), "company/") > 0 Then

'Debug.Print ExtractStringBetween(match.SubMatches(0), "firm/", ".html")

StrHref = match.SubMatches(0)

'firm是可以抓取后关键地址的，但firm本身对回应上市公司和非上市公司，非上市公司没有cbase，但使用cbase仍旧可以关联到基本信息页面；

Exit For

End If

'Debug.Print match.SubMatches(0)

Next match

Set Doc = Nothing

Set Xbody = Nothing

' Open ThisWorkbook.Path & "\测试a.txt" For Output As #1 '生成TXT文件

' Print #1, StrHtml '写入TXT的内容

' Close #1 '关闭文件句柄

'——————————————————————

' If InStr(1, IeA.LocationURL, "user_login", vbTextCompare) > 0 Then '通过LocationURL属性获取当前浏览地址，确认其变化成带有用户登录的界面

' If MsgBox("该功能目前以“企查查”网站为源抓取工商信息，并非推荐使用；" & Chr(13) & "需打开原版IE进行登录，登录后持续一周不限制查询；" & Chr(13) & "是否继续使用该功能获取工商信息，打开原版IE进行登录？", vbOKCancel + vbQuestion, "【系统提示】") = vbOK Then

' IeA.Visible = True

' IeA.navigate "https://www.qichacha.com/user_login"

' Do Until IeA.readystate = 4

' DoEvents

' CountC = CountC + 1

' If CountC > 3000 Then

' Exit Do

' End If

' Loop

' MsgBox "登录后，原版IE可关闭；重新点击底稿按钮启用信息抓取！", vbInformation, "【系统提示】"

' Exit Sub

' Else

' IeA.Quit

' Exit Sub

' End If

' End If

'————————————————————————

IeA.navigate StrHref '用已获取的超链接从IE对象处打开内容页面

重启A002:

Do Until IeA.readystate = 4

DoEvents

If CountB > 1500 Then

If MsgBox("未能加载网页[错误代码A002]，网络状态存在异常，是否重试！", vbYesNo + vbExclamation, "【系统提示】") = vbYes Then

GoTo 重启A002:

Else

IeA.Quit

Exit Sub

End If

End If

Loop

Set Doc = IeA.Document

Set Xbody = Doc.body

StrText = Xbody.innerText

Lines = Split(StrText, Chr(10))

For Ti = 0 To UBound(Lines)

If Trim(Lines(Ti)) <> "" And Asc(Trim(Lines(Ti))) <> 13 Then

'Debug.Print Lines(Ti)

CleanedText = CleanedText & Replace(Lines(Ti), Chr(13), "") & Chr(10)

End If

Next Ti

Open ThisWorkbook.Path & "\测试a.txt" For Output As #1 '生成TXT文件

Print #1, CleanedText '写入TXT的内容

Close #1 '关闭文件句柄

CleanedText = ExtractStringBetween(CleanedText, "导出数据", "[{" & Chr(34) & "key" & Chr(34) & ":" & Chr(34) & "全部比例")

Open ThisWorkbook.Path & "\测试b.txt" For Output As #1 '生成TXT文件

Print #1, CleanedText '写入TXT的内容

Close #1 '关闭文件句柄

StrInfos = Split(CleanedText, Chr(10))

For Tx = 0 To UBound(StrInfos)

If StrInfos(Tx) = "法定代表人" Then

Sheets("X1").Range("E7").Value = StrInfos(Tx + 2)

End If

If Mid(StrInfos(Tx), 1, 4) = "成立日期" Then

Sheets("X1").Range("C8").Value = Replace(StrInfos(Tx), "成立日期", "")

End If

If StrInfos(Tx) = "统一社会信用代码" Then

Sheets("X1").Range("G10").Value = "'" & Replace(StrInfos(Tx + 3), "纳税人识别号", "")

End If

If Mid(StrInfos(Tx), 1, 4) = "营业期限" Then

Sheets("X1").Range("E12").Value = Replace(ExtractStringBetween(StrInfos(Tx), "营业期限", "纳税人资质"), " ", "")

End If

If Mid(StrInfos(Tx), 1, 4) = "企业类型" Then

Sheets("X1").Range("C7").Value = Trim(ExtractStringBetween(StrInfos(Tx), "企业类型", "行业"))

End If

If Mid(StrInfos(Tx), 1, 4) = "参保人数" And InStr(StrInfos(Tx), "登记机关") > 0 Then

Sheets("X1").Range("C12").Value = ExtractStringBetween(StrInfos(Tx), "登记机关", "")

End If

If StrInfos(Tx) = "注册地址" Then

Sheets("X1").Range("C9").Value = Replace(StrInfos(Tx + 3), "附近公司", "")

End If

If StrInfos(Tx) = "经营范围" Then

Sheets("X1").Range("C10").Value = StrInfos(Tx + 3)

End If

If InStr(Mid(StrInfos(Tx), 1, 10), "tagList") > 0 Then

PowerMan = PowerMan & Replace(RemoveSquareBrackets(StrInfos(Tx)) & "|", Chr(34), "")

End If

Next Tx

Open ThisWorkbook.Path & "\测试c.txt" For Output As #1 '生成TXT文件

Print #1, PowerMan '写入TXT的内容

Close #1 '关闭文件句柄

Dim Ty As Integer

Dim TZ As Integer

Dim DataArray() As String

Dim dataBrray() As String

Dim Tempstr As String

DataArray = Split(PowerMan, "|")

If UBound(DataArray) <= 10 Then

For Ty = LBound(DataArray) To UBound(DataArray)

' 这里可以对每个元素执行需要的操作

'Debug.Print dataArray(Ty)

dataBrray = Split(DataArray(Ty), ",")

For TZ = LBound(dataBrray) To UBound(dataBrray)

Tempstr = ExtractRemainingText(dataBrray(TZ), "name:")

If Tempstr <> "" Then

Sheets("X1").Cells(68 + Ty, 1).Value = Tempstr

End If

Tempstr = ExtractRemainingText(dataBrray(TZ), "capitalActl:[{amomon:")

If Tempstr <> "" Then

Sheets("X1").Cells(68 + Ty, 3).Value = Mid(Tempstr, InStr(Tempstr, "万") + 1, 99)

Sheets("X1").Cells(68 + Ty, 4).Value = Mid(Tempstr, 1, InStr(Tempstr, "万") - 1) * 10000

End If

Next TZ

Next Ty

End If

IeA.Quit

Else

If Sheets("首页").Range("F7") = "深圳市XXX有限公司" Or Sheets("首页").Range("F7") = "" Then

MsgBox "首页未录入公司名称，无法抓取目标数据！", vbExclamation, "【系统提示】"

Exit Sub '加个限制，避免无意义调用

End If

End If

End Sub

---

## Get_Reports.bas

Attribute VB_Name = "Get_Reports"

Option Base 1

Sub getreport_dialog()

UserForm3.Show

End Sub

Sub getreport_excel()

Dim Rx As Integer

Dim Rarr()

Dim sha As Worksheet

Dim ADstring As String

Dim CDstring As String

Dim BDstring As String

Dim BJrng As Range

Dim BJadd As String

Dim BJNUM As Integer

Dim ReTimes As Integer

Application.ScreenUpdating = False

Application.Calculation = xlCalculationManual

Application.DisplayAlerts = False

ReTimes = Sheets("首页").Range("N2").Value + 1

ADstring = Application.ThisWorkbook.Path

CDstring = "(税审报告)" & Sheets("首页").Range("F7") & "(" & Mid(Sheets("首页").Range("H9"), 1, 4) & "第" & ReTimes & "版).xlsx"

BDstring = ADstring & "\" & CDstring

If MsgBox("提取EXCEL格式报告到底稿文件的目录下?" & Chr(10) & "点击确定后,需等待数秒!", vbQuestion + vbYesNo, "【提示】") = vbYes Then

Rarr = Array("ZS2", "ZS3", "ZS4", "表单")

Call BlankSheetShow

Call BlankSheetHide

Rx = 4

For Each sha In Worksheets

If InStr(1, sha.Name, "S") And sha.Visible = xlSheetVisible Then

Rx = Rx + 1

ReDim Preserve Rarr(Rx)

Rarr(Rx) = sha.Name

If sha.Range("A1").MergeCells Then

Set BJrng = sha.Cells(WorksheetFunction.Max(sha.Cells(sha.Rows.count, sha.Range("A1").MergeArea.count).End(xlUp).Row, sha.Cells(sha.Rows.count, 1).End(xlUp).Row), sha.Range("A1").MergeArea.count).Offset(1, 1)

If BJrng Is Nothing Then

MsgBox "发现异常！运行过程中发现" & sha.Name & "表单异常，未顺利获取有效内容范围信息，提取终止，请参考原模板修复表单样式。", , "【提示】"

Application.ScreenUpdating = True

Application.Calculation = xlCalculationAutomatic

Exit Sub

End If

Else

MsgBox "发现异常！提取报告过程中发现" & sha.Name & "表单样式受到其他修订影响，第一行并非合并单元格，异常影响无法提取报告，请按原模板修复！", , "【提示】"

Application.ScreenUpdating = True

Application.Calculation = xlCalculationAutomatic

Exit Sub

End If

End If

Next

ThisWorkbook.Sheets(Rarr()).Select

ThisWorkbook.Unprotect

Sheets(Rarr()).Copy

ThisWorkbook.Protect STRUCTURE:=True, Windows:=False

Sheets(Rarr()).Select

Cells.Copy

Cells.PasteSpecial Paste:=xlPasteValues, Operation:=xlNone, SkipBlanks:=False, Transpose:=False

ChDir ADstring

ActiveWorkbook.SaveAs Filename:=BDstring, FileFormat:=xlOpenXMLWorkbook, CreateBackup:=False

Else

Application.ScreenUpdating = True

Application.Calculation = xlCalculationAutomatic

Application.DisplayAlerts = True

Exit Sub

End If

ActiveWindow.View = xlPageBreakPreview

BJNUM = Sheets("ZS4").HPageBreaks.count + 3

For Each sha In ActiveWorkbook.Worksheets

Set BJrng = sha.Cells(WorksheetFunction.Max(sha.Cells(sha.Rows.count, sha.Range("A1").MergeArea.count).End(xlUp).Row, sha.Cells(sha.Rows.count, 1).End(xlUp).Row), sha.Range("A1").MergeArea.count).Offset(1, 1)

BJadd = BJrng.Address(0, 0)

If Not BJrng Is Nothing Then

sha.Range(BJadd).EntireColumn.ClearContents

Range(sha.Range(BJadd).Offset(0, 1).EntireColumn, sha.Range(BJadd).Offset(0, 1).EntireColumn.End(xlToRight)).Delete

Range(sha.Range(BJadd).EntireRow, sha.Range(BJadd).EntireRow.End(xlDown)).Delete

If sha.Name <> "ZS2" Then

BJNUM = BJNUM + 1

sha.PageSetup.CenterFooter = "第 &P-1 页，共 &N-1 页"

End If

End If

Next

Sheets("ZS2").Range("G14").Value = "4-" & Sheets("ZS4").HPageBreaks.count + 4

Sheets("ZS2").Range("G15").Value = Sheets("ZS4").HPageBreaks.count + 5 & "-" & BJNUM - 1

Sheets("ZS2").Range("G16").Value = BJNUM - 0 & "-" & BJNUM + 1

'2019.2.17补丁，由于新增附注文字合成公式，提取报告时会失效；加入补丁部分进行文字获取；

Set BJrng = Sheets("ZS4").Cells.Find("（3）资产损失的审核", LookAt:=xlWhole, LookIn:=xlFormulas)

BJrng.Offset(1, 0).Value = ThisWorkbook.Sheets("ZS4").Cells(BJrng.Row + 1, BJrng.Column).Value

Application.ScreenUpdating = True

Application.Calculation = xlCalculationAutomatic

Application.DisplayAlerts = True

Workbooks(CDstring).Save

MsgBox "EXCEL格式报告获取成功！", , "【提示】"

ThisWorkbook.Sheets("首页").Range("N2") = ReTimes

End Sub

Sub getreport_word()

'Characters(index) 字符

'Words (Index) '单词

'Sentences (Index) '句子

'Paragraphs (Index) '段落

'Sections (Index) '选定范围

On Error Resume Next ' 允许继续执行代码，即使出现错误

Dim WordPath As String

Dim rng As Range

Dim DLs As Integer

Dim TempDls As Integer

Dim Tx As Integer

Dim Tarr As Integer

Dim TableCount As Integer

Dim StrDLs As Integer

Dim Tpage As Integer

Dim Tpagearr()

Dim ADstring As String

Dim CDstring As String

Dim BDstring As String

Dim PageCount As Integer

Dim TpageCount As Integer

Dim ReTimes As Integer

Dim BJrng As Range

Dim BJadd As String

Dim RngArr(1 To 2) As Range

Set RngArr(1) = Sheets("ZS3").Range("L1:L59")

Set RngArr(2) = Sheets("ZS4").Range("S1:S" & Sheets("ZS4").Range("A65536").End(xlUp).Row)

Dim IntArr(1 To 2) As Integer '对应OFFSET的位置

IntArr(1) = -11

IntArr(2) = -18

Dim ColArr(1 To 2) As Integer

ColArr(1) = 8

ColArr(2) = 9

Application.ScreenUpdating = False

Application.Calculation = xlCalculationManual

Application.DisplayAlerts = False

Call ClearClipboard

Dim WordApp As Object

Set WordApp = CreateObject("Word.Application")

'新建Word对象 new方法是前期绑定,create是后期绑定，后期绑定在给WORD的格式赋值时直接用数值代替，有部分不能用明确的值，原因未知；加入引用WORD后文本式赋值可以用了？

WordApp.Visible = True

'Dim WordD As Word.Document '定义word类

Dim WordD '难道word类还要做引用才行？

Set WordD = WordApp.Documents.Add

DLs = 1 '封面页记录第一段落

TableCount = 1 '封面用表格来表示

Sheets("ZS2").Range("A1:I19").Copy

WordD.Paragraphs(DLs).Range.Paste

WordD.Tables(TableCount).AutoFitBehavior (2) 'wdAutoFitWindow=2，不引用类库则不支持枚举

WordD.Tables(TableCount).Rows.Height = 30

DLs = WordD.Paragraphs.count '考虑不同sheet表衔接，不用1来表示第一段

'不使用跳页了，结合调整行距的时候会出现难以调整的结果；

WordD.Paragraphs(DLs).Range.InsertBreak Type:=7 '封面完之后跳到下一页，跳一页算一个段落；wdPageBreak=7，不引用类库则不支持枚举

DLs = WordD.Paragraphs.count '调完再统计一次，免得不是+1的结果

StrDLs = DLs '用于1.5倍行距的开始段落记录

'WordD.Paragraphs(DLs).Range.Select

For Tarr = 1 To 2

For Each rng In RngArr(Tarr)

If rng.Value <> "" Then

If Mid(rng.Value, 1, 1) = "K" And Len(rng.Value) > 1 Then

TempDls = Int(Mid(rng.Value, 2, 99))

For Tx = 1 To TempDls

WordD.Paragraphs(DLs).Range.InsertAfter (vbCrLf)

Next

DLs = DLs + TempDls - 1

ElseIf Mid(rng.Value, 1, 1) = "T" Then

WordD.Paragraphs(DLs).Range.Text = rng.Offset(0, IntArr(Tarr)).Value

WordD.Paragraphs(DLs).Range.InsertAfter (vbCrLf)

With WordD.Paragraphs(DLs).Range

If Mid(rng.Value, 2, 1) = "A" Then

.Font.Name = "方正姚体"

.Font.Size = 18

.Font.Bold = wdToggle

.Font.Underline = 3 'wdUnderlineDouble 赋值3替代,双划线

.ParagraphFormat.Alignment = 1 'wdAlignParagraphCenter 赋值1替代,对齐

ElseIf Mid(rng.Value, 2, 1) = "B" Then

.Font.Name = "方正姚体"

.Font.Size = 18

.ParagraphFormat.Alignment = 1 'wdAlignParagraphCenter 赋值1替代,对齐

ElseIf Mid(rng.Value, 2, 1) = "C" Then

.Font.Name = "方正姚体"

.Font.Size = 14

.Font.Bold = wdToggle

ElseIf Mid(rng.Value, 2, 1) = "D" Then

.Font.Name = "宋体"

.Font.Size = 12

.Font.Bold = wdToggle

ElseIf Mid(rng.Value, 2, 1) = "E" Then

.Font.Name = "宋体"

.Font.Bold = wdToggle

End If

End With

ElseIf rng.Value = "N" Then

WordD.Paragraphs(DLs).Range.Text = rng.Offset(0, IntArr(Tarr)).Value

WordD.Paragraphs(DLs).Range.InsertAfter (vbCrLf)

With WordD.Paragraphs(DLs).Range

.Font.Name = "宋体"

.Font.Size = 12

End With

ElseIf Mid(rng.Value, 1, 1) = "B" Then

TempDls = Int(Mid(rng.Value, 3, 99)) '第1位是表格，第2位是表格特征，3位起为表格的行数

'Sheets(Rng.Parent.Name).Range("A" & Rng.Row & ":H" & TempDls + Rng.Row).Copy

Sheets(rng.Parent.Name).Activate

Sheets(rng.Parent.Name).Range(Sheets(rng.Parent.Name).Cells(rng.Row, 1), Sheets(rng.Parent.Name).Cells(rng.Row + TempDls, ColArr(Tarr))).Copy

WordD.Paragraphs(DLs).Range.Paste

TableCount = TableCount + 1

WordD.Tables(TableCount).Range.Font.Name = "宋体"

WordD.Tables(TableCount).AutoFitBehavior (1) 'wdAutoFitContent=1

WordD.Tables(TableCount).AutoFitBehavior (2) 'wdAutoFitWindow=2

'WordD.Tables(TableCount).Range.Font.Name = "Arial Narrow"

If Mid(rng.Value, 2, 1) = "A" Then

'这个是厘米转磅，应该都是英文名+to+英文名的格式；会出现远程服务器错误，解决办法是直接用WORD里的标准单位，即磅数，这样就可以省略转换过程

WordD.Tables(TableCount).Columns(1).SetWidth ColumnWidth:=30, rulerstyle:=wdAdjustNone 'CentimetersToPoints(1.5)

WordD.Tables(TableCount).Columns(2).SetWidth ColumnWidth:=305, rulerstyle:=wdAdjustNone 'CentimetersToPoints(10)

WordD.Tables(TableCount).Columns(3).SetWidth ColumnWidth:=100, rulerstyle:=wdAdjustNone 'CentimetersToPoints(3.5)

WordD.Tables(TableCount).Columns(3).Borders(4).LineStyle = wdLineStyleNone 'wdBorderRight=4测试1=up;测试2=left;测试3=down；

'WordD.Paragraphs(DLs + 1).Range.InsertBreak Type:=wdPageBreak '这个表格完之后换到下一页

'DLs = WordD.Paragraphs.Count - 1 '跳页后会产生新的段落，重新获取

ElseIf Mid(rng.Value, 2, 1) = "C" Then

WordD.Tables(TableCount).Columns(3).Borders(4).LineStyle = wdLineStyleNone

ElseIf Mid(rng.Value, 2, 1) = "D" Then

WordD.Tables(TableCount).Columns(4).Borders(4).LineStyle = wdLineStyleNone

ElseIf Mid(rng.Value, 2, 1) = "E" Then

WordD.Tables(TableCount).Columns(4).Borders(4).LineStyle = wdLineStyleNone

End If

DLs = WordD.Paragraphs.count - 1 '一行表格算一个自然段，每次next还会加1DLs，故减个1；(测试中，可能是一个单元格一个段落，甚至里面有文字的时候也算，无法推算，用统计的方式得出)

End If

DLs = DLs + 1 '除了特殊段，如双空行，表格外，都自然回车加一确认一个自然段；

End If

Next

Next Tarr

'1.5倍行距

WordD.Range(WordD.Paragraphs(StrDLs).Range.Start, WordD.Paragraphs.Last.Range.End).ParagraphFormat.LineSpacingRule = 1 'wdLineSpace1pt5=1

'WordD.Range(WordD.Paragraphs.First.Range.Start, WordD.Paragraphs.Last.Range.End).ParagraphFormat.LineSpacingRule = wdLineSpace1pt5

'WordD.Paragraphs(3).Range.Select

With WordApp

.Application.ActiveWindow.ActivePane.View.SeekView = 10 'wdSeekCurrentPageFooter=10

.Selection.Paragraphs.Alignment = 1

.Selection.Fields.Add .Selection.Range, -1, "PAGE ", True 'wdFieldEmpty=-1

.Application.ActiveDocument.PageSetup.DifferentFirstPageHeaderFooter = True

With .Selection.HeaderFooter.PageNumbers

.NumberStyle = 0 'wdPageNumberStyleArabic=0

.HeadingLevelForChapter = 0

.IncludeChapterNumber = False

.ChapterPageSeparator = 0 'wdSeparatorHyphen=0

.RestartNumberingAtSection = True

.StartingNumber = 0

End With

WordD.Application.ActiveWindow.ActivePane.View.SeekView = 0 'wdSeekMainDocument=0

End With

If Err.Number <> 0 Then

Dim errorMsg As String

errorMsg = "错误：" & Err.Description & vbCrLf & "在行号：" & Erl

MsgBox errorMsg, vbExclamation, "错误信息"

Err.Clear ' 清除错误信息

End If

On Error GoTo 0 ' 恢复默认错误处理

'修改页码75是正文，81是审核事项，87申报表，93是营业执照，刚好6进制？

PageCount = WordD.ActiveWindow.ActivePane.Pages.count - 1

WordD.Paragraphs(73).Range.Text = "4-" & PageCount

'提取Excel的部分

ADstring = Application.ThisWorkbook.Path

ReTimes = Sheets("首页").Range("N2").Value + 1 '同时被WORD版引用到

CDstring = "(税审报告-Part2)" & Sheets("首页").Range("F7") & "(" & Mid(Sheets("首页").Range("H9"), 1, 4) & "第" & ReTimes & "版).xlsx"

BDstring = ADstring & "\" & CDstring

Call BlankSheetShow

Call BlankSheetHide

Tpage = 0

For Each sha In Worksheets

If InStr(1, sha.Name, "S") And sha.Visible = xlSheetVisible Then

Tpage = Tpage + 1

ReDim Preserve Tpagearr(Tpage)

Tpagearr(Tpage) = sha.Name

End If

Next

ThisWorkbook.Sheets(Tpagearr()).Select

ThisWorkbook.Unprotect

Sheets(Tpagearr()).Copy

ThisWorkbook.Protect STRUCTURE:=True, Windows:=False

Sheets(Tpagearr()).Select

Cells.Copy

Cells.PasteSpecial Paste:=xlPasteValues, Operation:=xlNone, SkipBlanks:=False, Transpose:=False

ChDir ADstring

ActiveWorkbook.SaveAs Filename:=BDstring, FileFormat:=xlOpenXMLWorkbook, CreateBackup:=False

ActiveWindow.View = xlPageBreakPreview

For Each sha In ActiveWorkbook.Worksheets

Set BJrng = sha.Cells(WorksheetFunction.Max(sha.Cells(sha.Rows.count, sha.Range("A1").MergeArea.count).End(xlUp).Row, sha.Cells(sha.Rows.count, 1).End(xlUp).Row), sha.Range("A1").MergeArea.count).Offset(1, 1)

BJadd = BJrng.Address(0, 0)

If Not BJrng Is Nothing Then

sha.Range(BJadd).EntireColumn.ClearContents

Range(sha.Range(BJadd).Offset(0, 1).EntireColumn, sha.Range(BJadd).Offset(0, 1).EntireColumn.End(xlToRight)).Delete

Range(sha.Range(BJadd).EntireRow, sha.Range(BJadd).EntireRow.End(xlDown)).Delete

TpageCount = TpageCount + 1

sha.PageSetup.CenterFooter = "&P+" & PageCount & " "

End If

Next

'补充页码

WordD.Paragraphs(79).Range.Text = PageCount + 1 & "-" & PageCount + TpageCount

WordD.Paragraphs(85).Range.Text = PageCount + TpageCount + 1 & "-" & PageCount + TpageCount + 2

WordPath = ThisWorkbook.Path & "\" & "(税审报告-Part1)" & ThisWorkbook.Sheets("首页").Range("F7").Value & "(" & Mid(ThisWorkbook.Sheets("首页").Range("H9"), 1, 4) & "第" & ReTimes & "版).docx"

WordD.SaveAs Filename:=WordPath

WordD.Close

WordApp.Quit

Workbooks(CDstring).Save

Windows(CDstring).Activate

ActiveWorkbook.Save

ActiveWindow.Close

Application.ScreenUpdating = True

Application.Calculation = xlCalculationAutomatic

Application.DisplayAlerts = True

ThisWorkbook.Activate

ThisWorkbook.Sheets("首页").Select

MsgBox "混合格式报告获取成功！", , "【提示】"

ThisWorkbook.Sheets("首页").Range("N2") = ReTimes

End Sub

Sub getreport_pdf()

Dim Rx As Integer

Dim Rarr()

Dim sha As Worksheet

Dim ADstring As String

Dim CDstring As String

Dim BDstring As String

Dim BJrng As Range

Dim BJadd As String

Dim BJNUM As Integer

Dim ReTimes As Integer

Application.ScreenUpdating = False

Application.Calculation = xlCalculationManual

ReTimes = Sheets("首页").Range("N2").Value + 1

ADstring = Application.ThisWorkbook.Path

CDstring = "(税审报告)" & Sheets("首页").Range("F7") & "(" & Mid(Sheets("首页").Range("H9"), 1, 4) & "第" & ReTimes & "版).pdf"

BDstring = ADstring & "\" & CDstring

If MsgBox("提取PDF格式报告到底稿文件的目录下?" & Chr(10) & "点击确定后,需等待数秒!", vbQuestion + vbYesNo, "【提示】") = vbYes Then

Rarr = Array("ZS2", "ZS3", "ZS4", "表单")

Call BlankSheetShow

Call BlankSheetHide

Rx = 4

For Each sha In Worksheets

If InStr(1, sha.Name, "S") And sha.Visible = xlSheetVisible Then

Rx = Rx + 1

ReDim Preserve Rarr(Rx)

Rarr(Rx) = sha.Name

End If

Next

ThisWorkbook.Sheets(Rarr()).Select

Else

Application.ScreenUpdating = True

Application.Calculation = xlCalculationAutomatic

Exit Sub

End If

ActiveWindow.View = xlPageBreakPreview

BJNUM = Sheets("ZS4").HPageBreaks.count + 3

For Each sha In ThisWorkbook.Sheets(Rarr())

If sha.Name <> "ZS2" Then

BJNUM = BJNUM + 1

sha.PageSetup.CenterFooter = "第 &P-1 页，共 &N-1 页"

End If

Next

Sheets("ZS2").Range("G14").Value = "4-" & Sheets("ZS4").HPageBreaks.count + 4

Sheets("ZS2").Range("G15").Value = Sheets("ZS4").HPageBreaks.count + 5 & "-" & BJNUM - 1

Sheets("ZS2").Range("G16").Value = BJNUM - 0 & "-" & BJNUM + 1

ChDir ADstring

ActiveSheet.ExportAsFixedFormat Type:=xlTypePDF, Filename:=BDstring, Quality:=xlQualityStandard, IncludeDocProperties:=True, IgnorePrintAreas:=False, OpenAfterPublish:=True

Application.ScreenUpdating = True

Application.Calculation = xlCalculationAutomatic

ThisWorkbook.Sheets("首页").Select

MsgBox "PDF格式报告获取成功！", , "【提示】"

ThisWorkbook.Sheets("首页").Range("N2") = ReTimes

End Sub

---

## Get_Reports_New.bas

Attribute VB_Name = "Get_Reports_New"

Sub new_TFilter()

' 开启筛选

If ActiveSheet.AutoFilterMode = True Then

ActiveSheet.AutoFilterMode = False

'Range("A:J").AutoFilter

ElseIf ActiveSheet.AutoFilterMode = False Then

' 对G列进行筛选，仅显示值为"T"的行

ActiveSheet.Range("A:J").AutoFilter Field:=7, criteria1:="T"

End If

End Sub

Sub getreport_pdf_new()

Dim Rarr()

Dim sha As Worksheet

Dim ADstring As String

Dim CDstring As String

Dim BDstring As String

Dim BJrng As Range

Dim BJadd As String

Dim BJNUM As Integer

Dim ReTimes As Integer

Application.ScreenUpdating = False

Application.Calculation = xlCalculationManual

ADstring = Application.ThisWorkbook.Path

CDstring = "【财审报告】" & Sheets("首页").Range("F7") & "(" & Mid(Sheets("首页").Range("H9"), 1, 4) & Format(Now, "yyyy年mm月dd日hh时mm分") & "版).pdf"

BDstring = ADstring & "\" & CDstring

If MsgBox("提取PDF格式报告到底稿文件的目录下?" & Chr(10) & "点击确定后,需等待数秒!", vbQuestion + vbYesNo, "【提示】") = vbYes Then

Rarr = Array("F0", "F1", "F2", "F3", "F4")

'Call new_TFilter

ThisWorkbook.Sheets(Rarr()).Select

Else

Application.ScreenUpdating = True

Application.Calculation = xlCalculationAutomatic

Exit Sub

End If

ActiveWindow.View = xlPageBreakPreview

BJNUM = Sheets("F3").HPageBreaks.count + 1 + Sheets("F4").HPageBreaks.count + 1 + 9

Sheets("F0").Range("D33").Value = "'10-" & BJNUM

ChDir ADstring

ActiveSheet.ExportAsFixedFormat Type:=xlTypePDF, Filename:=BDstring, Quality:=xlQualityStandard, IncludeDocProperties:=True, IgnorePrintAreas:=False, OpenAfterPublish:=True

Application.ScreenUpdating = True

Application.Calculation = xlCalculationAutomatic

ThisWorkbook.Sheets("F4").Select

MsgBox "PDF格式报告获取成功！", , "【提示】"

End Sub

Sub getreport_word_New()

'Characters(index) 字符

'Words (Index) '单词

'Sentences (Index) '句子

'Paragraphs (Index) '段落

'Sections (Index) '选定范围

On Error Resume Next ' 允许继续执行代码，即使出现错误

Dim WordPath As String

Dim rng As Range

Dim DLs As Integer

Dim TempDls As Integer

Dim Tx As Integer

Dim Tarr As Integer

Dim TableCount As Integer

Dim StrDLs As Integer

Dim Tpage As Integer

Dim Tpagearr()

Dim ADstring As String

Dim CDstring As String

Dim BDstring As String

Dim PageCount As Integer

Dim TpageCount As Integer

Dim ReTimes As String

Dim BJrng As Range

Dim BJadd As String

Dim RngArr As Range

Set RngArr = Sheets("F0").Range("G1:G" & Sheets("F0").Range("G65536").End(xlUp).Row)

Dim IntArr As Integer '对应OFFSET的位置

IntArr = -6

Dim ColArr(1 To 2) As Integer

ColArr(1) = 8

ColArr(2) = 9

'Application.ScreenUpdating = False

'Application.Calculation = xlCalculationManual

Call ClearClipboard

Dim WordApp As Object

Set WordApp = CreateObject("Word.Application")

'新建Word对象 new方法是前期绑定,create是后期绑定，后期绑定在给WORD的格式赋值时直接用数值代替，有部分不能用明确的值，原因未知；加入引用WORD后文本式赋值可以用了？

WordApp.Visible = True

'Dim WordD As Word.Document '定义word类

Dim WordD '难道word类还要做引用才行？

Set WordD = WordApp.Documents.Add

DLs = 1 '封面页记录第一段落

TableCount = 1 '封面用表格来表示

Sheets("F0").Range("A1:E21").Copy

WordD.Paragraphs(DLs).Range.Paste

WordD.Tables(TableCount).AutoFitBehavior (2) 'wdAutoFitWindow=2，不引用类库则不支持枚举

WordD.Tables(TableCount).Rows.Height = 30

DLs = WordD.Paragraphs.count '考虑不同sheet表衔接，不用1来表示第一段

'不使用跳页了，结合调整行距的时候会出现难以调整的结果；

WordD.Paragraphs(DLs).Range.InsertBreak Type:=7 '封面完之后跳到下一页，跳一页算一个段落；wdPageBreak=7，不引用类库则不支持枚举

DLs = WordD.Paragraphs.count '调完再统计一次，免得不是+1的结果

StrDLs = DLs '用于1.5倍行距的开始段落记录

'WordD.Paragraphs(DLs).Range.Select

For Each rng In RngArr

If rng.Value <> "" Then

If Mid(rng.Value, 1, 1) = "K" And Len(rng.Value) > 1 Then

TempDls = Int(Mid(rng.Value, 2, 99))

For Tx = 1 To TempDls

WordD.Paragraphs(DLs).Range.InsertAfter (vbCrLf)

Next

DLs = DLs + TempDls - 1

ElseIf Mid(rng.Value, 1, 1) = "T" Then

WordD.Paragraphs(DLs).Range.Text = rng.Offset(0, IntArr).Value

WordD.Paragraphs(DLs).Range.InsertAfter (vbCrLf)

With WordD.Paragraphs(DLs).Range

If Mid(rng.Value, 2, 1) = "A" Then

.Font.Name = "仿宋"

.Font.Size = 18

.Font.Bold = wdToggle

.Font.Underline = 3 'wdUnderlineDouble 赋值3替代,双划线

.ParagraphFormat.Alignment = 1 'wdAlignParagraphCenter 赋值1替代,对齐

ElseIf Mid(rng.Value, 2, 1) = "B" Then

.Font.Name = "仿宋"

.Font.Size = 18

.ParagraphFormat.Alignment = 1 'wdAlignParagraphCenter 赋值1替代,对齐

ElseIf Mid(rng.Value, 2, 1) = "C" Then

.Font.Name = "仿宋"

.Font.Size = 14

.Font.Bold = wdToggle

ElseIf Mid(rng.Value, 2, 1) = "D" Then

.Font.Name = "仿宋"

.Font.Size = 12

.Font.Bold = wdToggle

ElseIf Mid(rng.Value, 2, 1) = "E" Then

.Font.Name = "仿宋"

.Font.Bold = wdToggle

ElseIf Mid(rng.Value, 2, 1) = "N" Then

.Font.Name = "仿宋"

.Font.Size = 14

.ParagraphFormat.Alignment = 2 'wdAlignParagraphCenter 赋值1替代,对齐

End If

End With

ElseIf rng.Value = "N" Then

WordD.Paragraphs(DLs).Range.Text = rng.Offset(0, IntArr).Value

WordD.Paragraphs(DLs).Range.InsertAfter (vbCrLf)

With WordD.Paragraphs(DLs).Range

.Font.Name = "宋体"

.Font.Size = 12

End With

ElseIf Mid(rng.Value, 1, 1) = "B" Then

TempDls = Int(Mid(rng.Value, 3, 99)) '第1位是表格，第2位是表格特征，3位起为表格的行数

'Sheets(Rng.Parent.Name).Range("A" & Rng.Row & ":H" & TempDls + Rng.Row).Copy

Sheets(rng.Parent.Name).Activate

Sheets(rng.Parent.Name).Range(Sheets(rng.Parent.Name).Cells(rng.Row, 1), Sheets(rng.Parent.Name).Cells(rng.Row + TempDls, ColArr(Tarr))).Copy

WordD.Paragraphs(DLs).Range.Paste

TableCount = TableCount + 1

WordD.Tables(TableCount).Range.Font.Name = "仿宋"

WordD.Tables(TableCount).AutoFitBehavior (1) 'wdAutoFitContent=1

WordD.Tables(TableCount).AutoFitBehavior (2) 'wdAutoFitWindow=2

'WordD.Tables(TableCount).Range.Font.Name = "Arial Narrow"

If Mid(rng.Value, 2, 1) = "A" Then

'这个是厘米转磅，应该都是英文名+to+英文名的格式；会出现远程服务器错误，解决办法是直接用WORD里的标准单位，即磅数，这样就可以省略转换过程

WordD.Tables(TableCount).Columns(1).SetWidth ColumnWidth:=30, rulerstyle:=wdAdjustNone 'CentimetersToPoints(1.5)

WordD.Tables(TableCount).Columns(2).SetWidth ColumnWidth:=305, rulerstyle:=wdAdjustNone 'CentimetersToPoints(10)

WordD.Tables(TableCount).Columns(3).SetWidth ColumnWidth:=100, rulerstyle:=wdAdjustNone 'CentimetersToPoints(3.5)

WordD.Tables(TableCount).Columns(3).Borders(4).LineStyle = wdLineStyleNone 'wdBorderRight=4测试1=up;测试2=left;测试3=down；

'WordD.Paragraphs(DLs + 1).Range.InsertBreak Type:=wdPageBreak '这个表格完之后换到下一页

'DLs = WordD.Paragraphs.Count - 1 '跳页后会产生新的段落，重新获取

ElseIf Mid(rng.Value, 2, 1) = "C" Then

WordD.Tables(TableCount).Columns(3).Borders(4).LineStyle = wdLineStyleNone

ElseIf Mid(rng.Value, 2, 1) = "D" Then

WordD.Tables(TableCount).Columns(4).Borders(4).LineStyle = wdLineStyleNone

ElseIf Mid(rng.Value, 2, 1) = "E" Then

WordD.Tables(TableCount).Columns(4).Borders(4).LineStyle = wdLineStyleNone

End If

DLs = WordD.Paragraphs.count - 1 '一行表格算一个自然段，每次next还会加1DLs，故减个1；(测试中，可能是一个单元格一个段落，甚至里面有文字的时候也算，无法推算，用统计的方式得出)

End If

DLs = DLs + 1 '除了特殊段，如双空行，表格外，都自然回车加一确认一个自然段；

End If

Next

'1.5倍行距

WordD.Range(WordD.Paragraphs(StrDLs).Range.Start, WordD.Paragraphs.Last.Range.End).ParagraphFormat.LineSpacingRule = 1 'wdLineSpace1pt5=1

'WordD.Range(WordD.Paragraphs.First.Range.Start, WordD.Paragraphs.Last.Range.End).ParagraphFormat.LineSpacingRule = wdLineSpace1pt5

'WordD.Paragraphs(3).Range.Select

With WordApp

.Application.ActiveWindow.ActivePane.View.SeekView = 10 'wdSeekCurrentPageFooter=10

.Selection.Paragraphs.Alignment = 1

.Selection.Fields.Add .Selection.Range, -1, "PAGE ", True 'wdFieldEmpty=-1

.Application.ActiveDocument.PageSetup.DifferentFirstPageHeaderFooter = True

With .Selection.HeaderFooter.PageNumbers

.NumberStyle = 0 'wdPageNumberStyleArabic=0

.HeadingLevelForChapter = 0

.IncludeChapterNumber = False

.ChapterPageSeparator = 0 'wdSeparatorHyphen=0

.RestartNumberingAtSection = True

.StartingNumber = 0

End With

WordD.Application.ActiveWindow.ActivePane.View.SeekView = 0 'wdSeekMainDocument=0

End With

If Err.Number <> 0 Then

Dim errorMsg As String

errorMsg = "错误：" & Err.Description & vbCrLf & "在行号：" & Erl

MsgBox errorMsg, vbExclamation, "错误信息"

Err.Clear ' 清除错误信息

End If

On Error GoTo 0 ' 恢复默认错误处理

'修改页码75是正文，81是审核事项，87申报表，93是营业执照，刚好6进制？

'-PageCount = WordD.ActiveWindow.ActivePane.Pages.Count - 1

'-WordD.Paragraphs(73).Range.Text = "4-" & PageCount

'提取Excel的部分

ADstring = Application.ThisWorkbook.Path

ReTimes = Format(Now, "yyyy年mm月dd日hh时mm分") '同时被WORD版引用到

CDstring = "【财审报告-02报表及附注】" & Sheets("首页").Range("F7") & "(" & Mid(Sheets("首页").Range("H9"), 1, 4) & "第" & ReTimes & "版).pdf"

BDstring = ADstring & "\" & CDstring

ChDir ADstring

'补充页码

'-WordD.Paragraphs(79).Range.Text = PageCount + 1 & "-" & PageCount + TpageCount

'-WordD.Paragraphs(85).Range.Text = PageCount + TpageCount + 1 & "-" & PageCount + TpageCount + 2

WordPath = ThisWorkbook.Path & "\" & "【财审报告-01正文部分】" & ThisWorkbook.Sheets("首页").Range("F7").Value & "(" & Mid(ThisWorkbook.Sheets("首页").Range("H9"), 1, 4) & "第" & ReTimes & "版).docx"

WordD.SaveAs Filename:=WordPath

WordD.Close

WordApp.Quit

'Workbooks(CDstring).Save

'Windows(CDstring).Activate

'ActiveWorkbook.Save

'ActiveWindow.Close

'Application.ScreenUpdating = True

'Application.Calculation = xlCalculationAutomatic

ThisWorkbook.Activate

ThisWorkbook.Sheets("F4").Select

MsgBox "财审混合格式报告获取成功！", , "【提示】"

End Sub

---

## Index_Helper.bas

Attribute VB_Name = "Index_Helper"

Option Explicit

Option Base 1

Sub CleanCheck()

'-未确认目前的用途，可能是以前写的代码，已用claercheck替代；

Dim SYcount As Integer

Dim syx As Integer

On Error Resume Next

Application.DisplayAlerts = False

SYcount = Sheets("索引_SW").[S65536].End(xlUp).Row

For syx = 4 To SYcount

If Range("S" & syx) <> "" Then

Sheets(CStr(Range("S" & syx))).Delete

End If

Next syx

Sheets("索引_SW").Range("P:Q,S:T").Clear

Application.DisplayAlerts = True

End Sub

Sub BlankSheetHide_SW() '根据索引_SW页进行空表隐藏

Application.ScreenUpdating = False

ThisWorkbook.Unprotect

Dim Parr

Dim Ccount As Integer

Dim Ix As Integer

Dim Ax As Integer

Dim ash As String

Parr = Array(1, 5, 9)

Ccount = Sheets("索引_SW").Range("C65536").End(xlUp).Row

For Ax = 1 To UBound(Parr)

For Ix = 1 To Ccount

If Sheets("索引_SW").Cells(Ix, Parr(Ax)) = "□" And Sheets("索引_SW").Cells(Ix, Parr(Ax)).Interior.Color = RGB(255, 255, 255) Then

ash = Sheets("索引_SW").Cells(Ix, Parr(Ax) + 2)

If IsError(Application.Evaluate("'" & ash & "'!A1")) = True Then

MsgBox "底稿不完整！检测到表单" & ash & "丢失，请确认是否删除或改名？若不需使用，也请补一张符合命名的空表！", , "【提示】"

Application.ScreenUpdating = True

Exit Sub

End If

If Sheets(ash).Visible = True Then

Sheets(ash).Visible = False

End If

ElseIf Sheets("索引_SW").Cells(Ix, Parr(Ax)) = "□" And Sheets("索引_SW").Cells(Ix, Parr(Ax)).Interior.Color <> RGB(255, 255, 255) Then

'没想好是不是做标识

End If

Next Ix

Next Ax

Application.ScreenUpdating = True

' ThisWorkbook.Protect STRUCTURE:=True, Windows:=False 添加'改为注释暂时不加保护

End Sub

Sub BlankSheetShow_SW()

Application.ScreenUpdating = False

ThisWorkbook.Unprotect

Dim Parr

Dim Ix As Integer

Dim Ax As Integer

Dim Ccount As Integer

Dim ash As String

Ccount = Sheets("索引_SW").Range("C65536").End(xlUp).Row

Parr = Array(1, 5, 9)

For Ax = 1 To UBound(Parr)

For Ix = 1 To Ccount

If Sheets("索引_SW").Cells(Ix, Parr(Ax)) = "□" Or Sheets("索引_SW").Cells(Ix, Parr(Ax)) = "■" Or Sheets("索引_SW").Cells(Ix, Parr(Ax)) = "◆" Then

ash = Sheets("索引_SW").Cells(Ix, Parr(Ax) + 2)

If Sheets(ash).Visible = False Then

Sheets(ash).Visible = True

End If

End If

Next Ix

Next Ax

Application.ScreenUpdating = True

'ThisWorkbook.Protect STRUCTURE:=True, Windows:=False 添加'改为注释暂时不加保护

Sheets("索引_SW").Activate '2019.2.17补丁

End Sub

Sub ClearCheck_SW()

Dim sha As Worksheet

Application.ScreenUpdating = False

Application.DisplayAlerts = False

ThisWorkbook.Unprotect

For Each sha In ThisWorkbook.Worksheets

If Val(sha.Name) <> 0 Then

sha.Delete

End If

Next

ThisWorkbook.Protect STRUCTURE:=True, Windows:=False

Application.ScreenUpdating = True

Application.DisplayAlerts = True

End Sub

---

## InfoEXchange.bas

Attribute VB_Name = "InfoEXchange"

Sub BindingFsys()

Dim fileDialog As fileDialog

Dim selectedFile As Variant

Dim ws As Worksheet

Dim Filename As String

' 创建文件对话框对象

Set fileDialog = Application.fileDialog(msoFileDialogFilePicker)

' 允许用户选择单个文件

With fileDialog

.Title = "请选择要绑定的辅助系统Excel文件"

.Filters.Clear

.Filters.Add "辅助系统文件", "*.xlsb; *.xlsm"

.AllowMultiSelect = False

.InitialFileName = ThisWorkbook.Path

' 显示对话框并等待用户选择

If .Show = -1 Then

' 用户选择了文件

selectedFile = .SelectedItems(1)

Set ws = ThisWorkbook.Sheets("账号管理")

ws.Range("G12").Value = selectedFile

Filename = Mid(selectedFile, InStrRev(selectedFile, "\") + 1)

If InStr(Filename, "【辅】企业所得税汇算清缴鉴证操作系统·辅系统") > 0 Then

MsgBox "主系统已绑定“" & Filename & "”作为辅助系统，作为后续交互对象使用！如对其改名或移动位置，需重新绑定！", , "【提示】"

Else

MsgBox "主系统已绑定“" & Filename & "”作为辅助系统，作为后续交互对象使用！如对其改名或移动位置，需重新绑定！" & Chr(13) & "注意到您所选择的辅助系统文件名已修改掉预设部分，我们建议您以后对项目下的主辅系统命名如：" & Chr(13) & _

"ABC公司2023【主】企业所得税汇算清缴鉴证操作系统·主系统@yyyymmdd" & Chr(13) & "ABC公司2023【辅】企业所得税汇算清缴鉴证操作系统·辅系统@yyyymmdd" & Chr(13) & _

"即保留预设名称的命名方式有助于我们后续开发相关功能时更好识别使用场景。", , "【提示】"

End If

Else

' 用户取消了选择

MsgBox "已取消选择。", , "【提示】"

End If

.Filters.Clear

End With

' 释放文件对话框对象

Set fileDialog = Nothing

End Sub

Function IsWorkbookOpen(ByVal filepath As String) As Boolean

Dim wb As Workbook

For Each wb In Workbooks

If wb.FullName = filepath Then

IsWorkbookOpen = True

Exit Function

End If

Next wb

IsWorkbookOpen = False

End Function

Function ApplyFilterA(ByVal wb As Workbook, ByVal criteria1 As String, ByVal criteria2 As String)

Dim ws As Worksheet

Dim lastRow As Long

Dim filterRange As Range

' 获取指定的工作表

Set ws = wb.Sheets("序时账定表")

' 清除现有筛选（如果已经开启）

If ws.AutoFilterMode Then

ws.AutoFilterMode = False

End If

' 获取最后一行

lastRow = ws.Cells(ws.Rows.count, "A").End(xlUp).Row

' 开启筛选

ws.Range("A1:G" & lastRow).AutoFilter

' 设置筛选条件

Set filterRange = ws.Range("A1:G" & lastRow)

filterRange.AutoFilter Field:=4, criteria1:="*" & criteria1 & "*"

filterRange.AutoFilter Field:=5, criteria1:="*" & criteria2 & "*"

wb.Windows(1).Activate

ThisWorkbook.Windows(1).WindowState = xlMinimized

End Function

Function ApplyFilterB(ByVal wb As Workbook, ByVal criteria2 As String)

Dim ws As Worksheet

Dim lastRow As Long

Dim filterRange As Range

' 获取指定的工作表

Set ws = wb.Sheets("序时账定表")

' 清除现有筛选（如果已经开启）

If ws.AutoFilterMode Then

ws.AutoFilterMode = False

End If

' 获取最后一行

lastRow = ws.Cells(ws.Rows.count, "A").End(xlUp).Row

' 开启筛选

ws.Range("A1:G" & lastRow).AutoFilter

' 设置筛选条件

Set filterRange = ws.Range("A1:G" & lastRow)

filterRange.AutoFilter Field:=5, criteria1:="*" & criteria2 & "*"

wb.Windows(1).Activate

ThisWorkbook.Windows(1).WindowState = xlMinimized

End Function

---

## Other_Underuse.bas

Attribute VB_Name = "Other_Underuse"

Option Base 1

Sub HelpMessage()

UserForm2.Label1 = "版本:无锡东林事务所操作系统" & Left(Sheets("首页").Range("L2"), 4)

UserForm2.Show

End Sub

Sub PrivateInfo()

Sheets("首页").Range("F21") = "0510-82326523"

Sheets("首页").Range("H21") = "锡东林内审[2026] 号"

Sheets("首页").Range("F23") = "中国深圳市福田区香梅路中投国际商务中心A栋14楼"

For Each sha In Worksheets

sha.Cells.Replace What:="审核标识及说明：", Replacement:="审核说明及结论：", LookAt:=xlWhole _

, SearchOrder:=xlByRows, MatchCase:=False, SearchFormat:=False, _

ReplaceFormat:=False

sha.Cells.Replace What:="审核说明及结论：", Replacement:="审计说明及结论：未见异常可以确认", LookAt:=xlWhole _

, SearchOrder:=xlByRows, MatchCase:=False, SearchFormat:=False, _

ReplaceFormat:=False

Next

Sheets("索引_KJ").Range("A3:A4").Value = "□"

'Sheets("X9").Visible = 2

End Sub

Sub ManagerMember()

If MsgBox("确认保存并退出此管理界面？点击确定，然后等待数秒即可！", vbYesNo, "【管理员】") = vbYes Then

Sheets("首页").Visible = -1

Sheets("账号管理").Visible = 2

ThisWorkbook.Save

ThisWorkbook.Close

End If

End Sub

Sub SheetMapping()

Dim sha As Worksheet

Dim Tx As Integer

Dim Ty As Integer

Dim rng As Range

Sheets("账号管理").Range("I3:J" & Sheets("账号管理").Range("I65536").End(xlUp).Row).ClearContents

Tx = 3

For Each sha In Worksheets

If sha.Visible = True And sha.Name <> "账号管理" Then

If InStr("KM首页索引Zlx0Zlx1Zlx2Zlx3表单F0F1F2F3F4", sha.Name) = 0 Then

Sheets("账号管理").Range("I" & Tx).Value = sha.Name

Tx = Tx + 1

End If

End If

Next

For Each rng In Sheets("账号管理").Range("I3:I" & Tx - 1)

If InStr("KM首页索引Zlx0Zlx1Zlx2Zlx3表单F0F1F2F3F4", rng.Value) = 0 Or rng.Value = "Z" Then

rng.Offset(0, 1).Value = Sheets("索引").Cells.Find(rng.Value, LookAt:=xlWhole, LookIn:=xlFormulas).Offset(0, 1)

End If

Next

' For Each Sha In Worksheets

' If Sha.Name <> "首页" And Sha.Name <> " " And Sha.Name <> "账号管理" Then

' Sheets(Sha.Name).Visible = 2

' End If

' Next

End Sub

Sub SheetVisible()

For Each sha In Worksheets

If sha.Name <> "首页" And sha.Name <> " " And sha.Name <> "账号管理" Then

Sheets(sha.Name).Visible = 1

End If

Next

End Sub

Sub GetSheetInfo()

'-为KM表获取各个审定表的关键信息；模板建立过程中使用过的功能，若不重新编制KM表，该功能没有使用需求；

X = 1

For Each sha In Worksheets

If sha.Name = "I" Then

Exit For

Else

Set rng = sha.Rows(1).Find("编 制：", LookAt:=xlWhole, LookIn:=xlFormulas)

If Not rng Is Nothing Then

Sheets("KM").Cells(X, 9) = sha.Name

Sheets("KM").Cells(X, 10) = sha.Range("A6").Value

Else

Sheets("KM").Cells(X, 9) = sha.Name

Sheets("KM").Cells(X, 10) = sha.Range("A2").Value

End If

X = X + 1

End If

Next

End Sub

Sub 调整合并单元格对齐方式()

Dim ws As Worksheet

Dim cell As Range

Dim mergedRangeAddress As String

' 循环遍历所有工作表

For Each ws In ThisWorkbook.Worksheets

' 检查表名的第一个字符是否是“ABC”中的一个

If Left(ws.Name, 1) Like "[ABC]" Then

' 记录合并单元格的相对引用地址

Set cell = ws.Range("A6")

mergedRangeAddress = cell.MergeArea.Address

' 取消合并单元格

cell.UnMerge

' 对记录的地址进行跨列合并的设置

With ws.Range(mergedRangeAddress)

.HorizontalAlignment = xlCenterAcrossSelection

End With

End If

Next ws

End Sub

Sub HideFinanceInfo()

Attribute HideFinanceInfo.VB_ProcData.VB_Invoke_Func = "H\n14"

Dim wb As Workbook

Set wb = ActiveWorkbook

If wb.Sheets("Z9").Rows("148:220").EntireRow.Hidden = False Then

wb.Sheets("Z9").Rows("148:220").EntireRow.Hidden = True

Else

wb.Sheets("Z9").Rows("148:220").EntireRow.Hidden = False

End If

If wb.Sheets("A6").Columns("K:P").EntireColumn.Hidden = False Then

wb.Sheets("A6").Columns("K:P").EntireColumn.Hidden = True

Else

wb.Sheets("A6").Columns("K:P").EntireColumn.Hidden = False

End If

Dim cellAddress As Variant

Dim addresses As Variant

addresses = Array("A6", "A8", "A9", "B6", "B7", "B11")

' 循环处理每个单元格地址

For Each cellAddress In addresses

' 设置工作表对象

Set ws = wb.Sheets(cellAddress)

' 删除指定列

If ws.Columns("K:P").EntireColumn.Hidden = False Then

ws.Columns("K:P").EntireColumn.Hidden = True

Else

ws.Columns("K:P").EntireColumn.Hidden = False

End If

Next cellAddress

End Sub

Sub GetOnRecord()

Dim wb As Workbook

If MsgBox("提取备案表到底稿文件的目录下?", vbQuestion + vbYesNo, "【提示】") = vbYes Then

ThisWorkbook.Unprotect

ThisWorkbook.Sheets("Zlx0").Copy

ActiveWorkbook.Sheets("Zlx0").UsedRange.Value = ActiveWorkbook.Sheets("Zlx0").UsedRange.Value

ADstring = Application.ThisWorkbook.Path

CDstring = "(备案表-汇算清缴)" & ThisWorkbook.Sheets("首页").Range("F7") & "-" & Mid(ThisWorkbook.Sheets("首页").Range("H9"), 1, 4) & "-" & ThisWorkbook.Sheets("首页").Range("H11") & ".xlsx"

BDstring = ADstring & "\" & CDstring

ChDir ADstring

ActiveWorkbook.Sheets("Zlx0").Shapes.Range(Array("Rounded Rectangle 1")).Delete

ActiveWorkbook.SaveAs Filename:=BDstring, FileFormat:=xlOpenXMLWorkbook, CreateBackup:=False

ActiveWorkbook.Close

End If

End Sub

Sub AutoEvents()

Application.EnableEvents = False

End Sub

---

## Page_Choser.bas

Attribute VB_Name = "Page_Choser"

Sub PageChoserQuick()

Attribute PageChoserQuick.VB_ProcData.VB_Invoke_Func = "e\n14"

If Application.EnableEvents = False Then

Application.EnableEvents = True

MsgBox "检测到工作表事件异常，对应【异常情况Q&A】中的第15项，已进行修复。", , "【提示】"

End If

On Error GoTo CP:

If Selection <> "" Then

If Not Sheets(Selection.Value) Is Nothing Then

Sheets("账号管理").Range("G5") = Selection.Parent.Name

Sheets(Selection.Value).Select

Exit Sub

End If

Else

If ActiveWorkbook.Name <> ThisWorkbook.Name And InStr(ActiveWorkbook.Name, "主系统") > 0 Then

Application.Run "'" & ActiveWorkbook.Name & "'!" & "PageChoserQuick"

Exit Sub

Else

THEDOOR.Show 0

THEDOOR.TextBox1 = Sheets("账号管理").Range("G5").Value

End If

Exit Sub

End If

CP:

Dim Tstr As String

Dim Nstr As Integer

Dim Tx As Integer

Dim Sname As String

If Selection.MergeCells Then

If ActiveSheet.Range(Mid(Selection.Address(0, 0), 1, InStr(1, Selection.Address(0, 0), ":", vbTextCompare) - 1)).HasFormula = True Then

Tstr = ActiveSheet.Range(Mid(Selection.Address(0, 0), 1, InStr(1, Selection.Address(0, 0), ":", vbTextCompare) - 1)).formula

End If

End If

If Selection.HasFormula = True Then

Tstr = Selection.formula

End If

If Tstr <> "" Then

Nstr = InStr(1, Tstr, "!", 1)

If Nstr > 0 And Tstr <> "" Then

If InStr(1, Tstr, "'", 1) > 0 Then

Tstr = Replace(Tstr, "'", "", xlPart)

Nstr = InStr(1, Tstr, "!", 1)

End If

End If

For Tx = 1 To Nstr - 1

Sname = Mid(Tstr, Nstr - Tx, Tx)

If TypeName(Application.Evaluate("'" & Sname & "'!A1")) = "Error" And TypeName(Application.Evaluate(Sname & "!A1")) = "Error" Then

Else

If Sheets(Sname).Visible = True Then

Sheets("账号管理").Range("G8") = Sname

Sheets(Sname).Select

Else

MsgBox "目标表格已处于隐藏状态，无法跳转", , "【提示】"

End If

Exit Sub

End If

Next Tx

End If

End Sub

Sub PageChoseShow()

THEDOOR.Show 0

MsgBox "本窗口可以在点选空白单元格的情况下，使用Ctrl+E快速调用；" & Chr(13) & "当选择为非空单元格，且单元格名称为表名，Ctrl + E 跳页至指定表名；" & Chr(13) & "当选择为公式单元格，Ctrl + E 跳页至公式中指向的第一个表名。", , "【提示】"

End Sub

Sub PageChoseV2Show()

Attribute PageChoseV2Show.VB_ProcData.VB_Invoke_Func = "m\n14"

TheDoorV2.Show 0

End Sub

---

## Print_Helper.bas

Attribute VB_Name = "Print_Helper"

Option Base 1

Sub PrintHelper()

Dim sha As Worksheet

Dim Biao()

Dim Bx As Integer

Dim ADstring As String

Dim CDstring As String

Dim BDstring As String

ADstring = Application.ThisWorkbook.Path

CDstring = "【底稿打印】" & Sheets("首页").Range("F7") & "(" & Mid(Sheets("首页").Range("H9"), 1, 4) & ").pdf"

BDstring = ADstring & "\" & CDstring

Application.ScreenUpdating = False

Application.Calculation = xlCalculationManual

'Call BlankSheetShow

Call BlankSheetHide_KJ

Bx = 0

For Each sha In Worksheets

If sha.Name <> "KM" And sha.Name <> "首页" And sha.Name <> "索引" Then

If sha.Name = "I" Then

GoTo CP:

Else

If sha.Visible = xlSheetVisible Then

Bx = Bx + 1

ReDim Preserve Biao(Bx)

Biao(Bx) = sha.Name

End If

End If

End If

Next

CP:

Sheets(Biao()).Select

MsgBox "请选取打印机进行打印!", , "【提示】"

Sheets(Biao()).Select

If MsgBox("保存为PDF的需打印文件？" & Chr(10) & "点击确定后,需等待数秒!", vbQuestion + vbYesNo, "【提示】") = vbYes Then

ActiveSheet.ExportAsFixedFormat Type:=xlTypePDF, Filename:=BDstring, Quality:=xlQualityStandard, IncludeDocProperties:=True, IgnorePrintAreas:=False, OpenAfterPublish:=True

End If

Application.ScreenUpdating = True

Application.Calculation = xlCalculationAutomatic

End Sub

---

## Renew_Title.bas

Attribute VB_Name = "Renew_Title"

Option Base 1

Sub RenewTitle()

Dim sha As Worksheet

Dim rng As Range

Dim Rng2 As Range

Dim TargetWorksheets As Variant

Dim wsIndex As Integer

Application.ScreenUpdating = False

Application.Calculation = xlManual

' 获取所有工作表名称

ReDim TargetWorksheets(1 To Worksheets.count)

wsIndex = 1

For Each sha In Worksheets

TargetWorksheets(wsIndex) = sha.Name

wsIndex = wsIndex + 1

Next sha

For wsIndex = LBound(TargetWorksheets) To UBound(TargetWorksheets)

Set sha = Worksheets(TargetWorksheets(wsIndex))

' 查找特定单元格

Set rng = sha.Rows(1).Find("编 制：", LookAt:=xlWhole, LookIn:=xlFormulas)

If Not rng Is Nothing Then

' 一次性设置多个单元格的值

rng.Offset(0, 1).Value = Sheets("Z0").Range("A13").Value

rng.Offset(1, 1).Value = Sheets("Z0").Range("B13").Value

rng.Offset(2, 1).Value = Sheets("Z0").Range("C13").Value

rng.Offset(3, 1).Value = Sheets("Z0").Range("D13").Value

rng.Offset(4, 1).Value = sha.Name

' 设置字体样式

With rng.Offset(0, 1).Font

.Name = "宋体"

.Size = 10

.Bold = False

End With

With rng.Offset(1, 1).Font

.Name = "Arial Narrow"

.Size = 10

.Bold = False

End With

With rng.Offset(2, 1).Font

.Name = "宋体"

.Size = 10

.Bold = False

End With

With rng.Offset(3, 1).Font

.Name = "Arial Narrow"

.Size = 10

.Bold = False

End With

With rng.Offset(4, 1).Font

.Name = "Arial Black"

.Size = 12

.Bold = False

End With

' 查找另一个特定单元格

Set Rng2 = sha.Rows(3).Find("被审计单位：", LookAt:=xlPart)

If Not Rng2 Is Nothing Then

' 一次性设置多个单元格的值

With Rng2

.Value = "被审计单位：" & Sheets("Z0").Range("F9")

.Offset(1, 0).Value = "项 目：" & sha.Range("A6")

.Offset(2, 0).Value = "项目基准日：" & Sheets("Z0").Range("G11")

End With

' 设置A5单元格样式

With sha.Range("A5").Font

.Name = "Arial Narrow"

.Size = 10

.Bold = False

End With

' 设置A1单元格样式

With sha.Range("A1").Font

.Name = "方正姚体"

.Size = 12

.Bold = True

End With

sha.Range("A1").Value = Sheets("首页").Range("F11")

Else

' 如果未找到"被审计单位：", 尝试查找"项目："并更新

Set Rng2 = sha.Rows(3).Find("项目：", LookAt:=xlPart)

If Not Rng2 Is Nothing Then

With Rng2

.Offset(1, 0).Value = "项 目：" & sha.Range("A6")

.Offset(2, 0).Value = "项目基准日：" & Sheets("Z0").Range("H13")

End With

Else

Debug.Print "未找到'被审计单位：'或'项目：'在工作表: " & sha.Name

End If

End If

Else

Debug.Print "未找到'编 制：'在工作表: " & sha.Name

End If

Next wsIndex

MsgBox "已更新基本信息！", , "【提示】"

Application.ScreenUpdating = True

Application.Calculation = xlCalculationAutomatic

End Sub

Sub RenewTitleClear()

Dim sha As Worksheet

Dim rng As Range

Dim Rng2 As Range

For Each sha In Worksheets

Set rng = sha.Rows(1).Find("编 制：", LookAt:=xlWhole, LookIn:=xlFormulas)

If Not rng Is Nothing Then

rng.Offset(0, 1) = Sheets("首页").Range("F13")

rng.Offset(1, 1) = " "

rng.Offset(2, 1) = Sheets("首页").Range("F15")

rng.Offset(3, 1) = " "

rng.Offset(4, 1) = sha.Name

Set Rng2 = sha.Rows(3).Find("被审计单位：", LookAt:=xlPart)

If Not Rng2 Is Nothing Then

Rng2 = "被审计单位：" & Sheets("首页").Range("F7")

Rng2.Offset(1, 0) = "项 目：" & sha.Range("A6")

Rng2.Offset(2, 0) = "项目基准日："

End If

End If

Next

MsgBox "已更新基本信息！", , "【提示】"

End Sub

---

## ResetStandardChoices.bas

Attribute VB_Name = "ResetStandardChoices"

Sub SetValidationRules(ws As Worksheet, ctype As String)

Dim rngF7 As Range

Dim rngValidation As Range

Dim newValue As Variant

Dim findCell As Range

Dim Fstring As String

Select Case ws.Name

Case "D1"

If ctype = "银行" Or ctype = "保险" Or ctype = "证券" Then

Fstring = "='X6'!$D$31:$D$56"

ElseIf ctype = "事业单位会计准则" Then

Fstring = "='X6'!$F$31:$F$35"

ElseIf ctype = "民间非营利组织会计制度" Then

Fstring = "='X6'!$F$37:$F$41"

Else

Fstring = "销售商品收入,提供劳务收入,建造合同收入,让渡资产使用权收入,主营其他,————,销售材料收入,出租固定资产收入,出租无形资产收入,出租包装物和商品收入,其他其他"

End If

Case "D2"

If ctype = "银行" Or ctype = "保险" Or ctype = "证券" Then

Fstring = "='X6'!$E$31:$E$49"

ElseIf ctype = "事业单位会计准则" Then

Fstring = "='X6'!$G$31:$G$34"

ElseIf ctype = "民间非营利组织会计制度" Then

Fstring = "='X6'!$G$36:$g$38"

Else

Fstring = "销售商品成本,提供劳务成本,建造合同成本,让渡资产使用权成本,主营其他,————,材料销售成本,出租固定资产成本,出租无形资产成本,包装物出租成本,其他其他"

End If

Case "D15"

If ctype = "银行" Or ctype = "保险" Or ctype = "证券" Then

Fstring = "非流动资产处置利得, 非货币性资产交换利得, 债务重组利得, 政府补助利得, 盘盈利得, 捐赠利得, 其他"

Else

Fstring = "非流动资产处置利得,非货币性资产交换利得,债务重组利得,政府补助利得,盘盈利得,捐赠利得,罚没利得,确实无法偿付的应付款项,汇兑收益,其他"

End If

Case "D16"

If ctype = "银行" Or ctype = "保险" Or ctype = "证券" Then

Fstring = "非流动资产处置损失, 非货币性资产交换损失, 债务重组损失, 捐赠支出, 非常损失, 其他"

Else

Fstring = "非流动资产处置损失,非货币性资产交换损失,债务重组损失,非常损失,捐赠支出,赞助支出,罚没支出,坏账损失,无法收回的债券股权投资损失,其他"

End If

End Select

' 寻找包含"审核标识"的单元格

Set findCell = ws.Cells.Find(What:="审核标识", LookIn:=xlFormulas, LookAt:=xlWhole)

If Not findCell Is Nothing Then

' 设置要应用验证规则的范围（从F8到找到的单元格向上偏移2行）

Set rngValidation = ws.Range("F8:F" & findCell.Row - 2)

rngValidation.Validation.Delete

rngValidation.Validation.Add Type:=xlValidateList, AlertStyle:=xlValidAlertStop, Operator:= _

xlBetween, Formula1:=Fstring

End If

End Sub

---

## Self_Check.bas

Attribute VB_Name = "Self_Check"

Option Base 1

Sub SelfCheck()

Dim rng As Range

Dim Tcount As Integer

Dim lasrow As Integer

Dim X9lastrow As Integer

X9lastrow = Sheets("X9").[A65536].End(xlUp).Row

If X9lastrow > 8 Then

Sheets("X9").Range("A9:E" & X9lastrow).ClearContents

End If

Sheets("账号管理").Range("G11").Value = FindErrorCell()

Tcount = Application.CountA(Sheets("账号管理").Range("AF:AF")) - 1

lastRow = Sheets("账号管理").Range("AA65536").End(xlUp).Row

For Each rng In Sheets("账号管理").Range("AF2:AF" & lastRow)

If rng.Value = 1 Then

X9lastrow = Sheets("X9").[A65536].End(xlUp).Row + 1

Sheets("X9").Range("A" & X9lastrow).Resize(1, 5).Value = rng.Offset(0, -5).Resize(1, 5).Value

End If

Next

Sheets("X9").Range("A7").Value = Mid(Sheets("X9").Range("A7").Value, 1, InStr(Sheets("X9").Range("A7").Value, "[") - 1) & "[已扫描" & Tcount & "个已收录或预设风险点]"

End Sub

Sub GetAdjustInfo()

Dim rng As Range

Dim Regex As Object

Dim StrTemp As String

Dim Tx As Long

Dim Ty As Long

MsgBox "仅针对G500有数值部分填充信息，并不完善，暂仅作协助备查汇总纳税调整信息用。" & Chr(10) & "请手工填写必要的调整内容用于以后备查！刷新会清除原信息，需注意！", , "【提示】"

Sheets("Z7").Range("A8:D26").ClearContents

Set Regex = CreateObject("VBScript.RegExp")

Regex.Pattern = "（.*?）"

Tx = 8

For Each rng In Sheets("G500").Range("B9:B60")

If Mid(rng.Value, 1, 1) = "（" Then

For Ty = 1 To 6

If IsNumeric(rng.Offset(0, Ty).Value) And rng.Offset(0, Ty).Value <> "" And rng.Offset(0, Ty).Value <> 0 Then

StrTemp = Regex.Replace(rng.Value, "")

If InStr(StrTemp, "（") > 0 Then

StrTemp = Regex.Replace(StrTemp, "")

End If

Select Case rng.Row

Case Is = 19

StrTemp = StrTemp & "收入类"

Case Is = 38

StrTemp = StrTemp & "扣除类"

Case Is = 43

StrTemp = StrTemp & "资产类"

Case Is = 58

StrTemp = StrTemp & "特殊类"

End Select

Sheets("Z7").Cells(Tx, 1).Value = StrTemp

If rng.Offset(0, 1).Value <> "*" Then

Sheets("Z7").Cells(Tx, 3).Value = rng.Offset(0, 1).Value

End If

If rng.Offset(0, 2).Value <> "*" Then

Sheets("Z7").Cells(Tx, 4).Value = rng.Offset(0, 2).Value

End If

Tx = Tx + 1

Exit For

End If

Next Ty

End If

Next

End Sub

---

## Sheet1.cls

Attribute VB_Name = "Sheet1"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet10.cls

Attribute VB_Name = "Sheet10"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet100.cls

Attribute VB_Name = "Sheet100"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet101.cls

Attribute VB_Name = "Sheet101"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet102.cls

Attribute VB_Name = "Sheet102"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet103.cls

Attribute VB_Name = "Sheet103"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet104.cls

Attribute VB_Name = "Sheet104"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet105.cls

Attribute VB_Name = "Sheet105"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet106.cls

Attribute VB_Name = "Sheet106"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet107.cls

Attribute VB_Name = "Sheet107"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet108.cls

Attribute VB_Name = "Sheet108"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet109.cls

Attribute VB_Name = "Sheet109"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet11.cls

Attribute VB_Name = "Sheet11"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet110.cls

Attribute VB_Name = "Sheet110"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet111.cls

Attribute VB_Name = "Sheet111"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet112.cls

Attribute VB_Name = "Sheet112"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet113.cls

Attribute VB_Name = "Sheet113"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet114.cls

Attribute VB_Name = "Sheet114"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet115.cls

Attribute VB_Name = "Sheet115"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet116.cls

Attribute VB_Name = "Sheet116"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet117.cls

Attribute VB_Name = "Sheet117"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet118.cls

Attribute VB_Name = "Sheet118"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet119.cls

Attribute VB_Name = "Sheet119"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet12.cls

Attribute VB_Name = "Sheet12"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet120.cls

Attribute VB_Name = "Sheet120"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet121.cls

Attribute VB_Name = "Sheet121"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet122.cls

Attribute VB_Name = "Sheet122"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet123.cls

Attribute VB_Name = "Sheet123"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet124.cls

Attribute VB_Name = "Sheet124"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet125.cls

Attribute VB_Name = "Sheet125"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet126.cls

Attribute VB_Name = "Sheet126"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet127.cls

Attribute VB_Name = "Sheet127"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet128.cls

Attribute VB_Name = "Sheet128"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet129.cls

Attribute VB_Name = "Sheet129"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet13.cls

Attribute VB_Name = "Sheet13"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet130.cls

Attribute VB_Name = "Sheet130"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet131.cls

Attribute VB_Name = "Sheet131"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet132.cls

Attribute VB_Name = "Sheet132"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet133.cls

Attribute VB_Name = "Sheet133"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet134.cls

Attribute VB_Name = "Sheet134"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet135.cls

Attribute VB_Name = "Sheet135"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet136.cls

Attribute VB_Name = "Sheet136"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet137.cls

Attribute VB_Name = "Sheet137"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet138.cls

Attribute VB_Name = "Sheet138"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet139.cls

Attribute VB_Name = "Sheet139"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet14.cls

Attribute VB_Name = "Sheet14"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet140.cls

Attribute VB_Name = "Sheet140"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet141.cls

Attribute VB_Name = "Sheet141"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet142.cls

Attribute VB_Name = "Sheet142"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet143.cls

Attribute VB_Name = "Sheet143"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet144.cls

Attribute VB_Name = "Sheet144"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet145.cls

Attribute VB_Name = "Sheet145"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet146.cls

Attribute VB_Name = "Sheet146"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet147.cls

Attribute VB_Name = "Sheet147"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet148.cls

Attribute VB_Name = "Sheet148"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet149.cls

Attribute VB_Name = "Sheet149"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet15.cls

Attribute VB_Name = "Sheet15"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet150.cls

Attribute VB_Name = "Sheet150"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet151.cls

Attribute VB_Name = "Sheet151"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet152.cls

Attribute VB_Name = "Sheet152"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet153.cls

Attribute VB_Name = "Sheet153"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet154.cls

Attribute VB_Name = "Sheet154"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_Activate()

Call ProcessData

End Sub

Private Sub Worksheet_SelectionChange(ByVal Target As Range)

Call ProcessData

End Sub

---

## Sheet155.cls

Attribute VB_Name = "Sheet155"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet156.cls

Attribute VB_Name = "Sheet156"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet157.cls

Attribute VB_Name = "Sheet157"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet158.cls

Attribute VB_Name = "Sheet158"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet159.cls

Attribute VB_Name = "Sheet159"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet16.cls

Attribute VB_Name = "Sheet16"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet160.cls

Attribute VB_Name = "Sheet160"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet161.cls

Attribute VB_Name = "Sheet161"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_Change(ByVal Target As Range)

On Error GoTo the:

If Target.Offset(-1, 0) = "适用的会计政策" Then

Select Case Target

Case Is = "企业会计准则"

Sheets("X1").Range("B41") = ""

Sheets("X1").Range("B41").Validation.Delete

Sheets("X1").Range("B41").Validation.Add Type:=xlValidateList, AlertStyle:=xlValidAlertStop, Operator:=xlBetween, Formula1:="一般企业,银行,证券,保险,担保"

Case Is = "事业单位会计准则"

Sheets("X1").Range("B41") = ""

Sheets("X1").Range("B41").Validation.Delete

Sheets("X1").Range("B41").Validation.Add Type:=xlValidateList, AlertStyle:=xlValidAlertStop, Operator:=xlBetween, Formula1:="事业单位会计制度,科学事业单位会计制度,医院会计制度,高等学校会计制度,中小学校会计制度,彩票机构会计制度"

Case Is = ""

Sheets("X1").Range("B41").Validation.Delete

Sheets("X1").Range("B41") = "×"

Case Else

Sheets("X1").Range("B41").Validation.Delete

Sheets("X1").Range("B41") = Target.Value

End Select

ElseIf Target.Offset(-1, 0) = "明细分类" And Target.Offset(-6, 0) <> "事业单位会计准则" And Target.Offset(-6, 0) <> "民间非营利组织会计制度" Then

SetValidationRules Sheets("D1"), Target.Value

SetValidationRules Sheets("D2"), Target.Value

SetValidationRules Sheets("D15"), Target.Value

SetValidationRules Sheets("D16"), Target.Value

If Target.Value = "银行" Or Target.Value = "保险" Or Target.Value = "证券" Then

Sheets("G").Range("I8").formula = "='G102'!E8"

Sheets("G").Range("J8").Value = "G102"

Sheets("G").Range("I23").formula = "='G102'!E42"

Sheets("G").Range("J23").Value = "G102"

Sheets("G").Range("I9").formula = "='G202'!E8"

Sheets("G").Range("J9").Value = "G202"

Sheets("G").Range("I24").formula = "='G202'!E40"

Sheets("G").Range("J24").Value = "G202"

Sheets("S0").Range("E7").formula = "='S102'!C4"

Sheets("S0").Range("E8").formula = "='S202'!C4"

Sheets("S0").Range("E22").formula = "='S102'!C38"

Sheets("S0").Range("E23").formula = "='S202'!C36"

Else

Sheets("G").Range("I8").formula = "='G101'!E8"

Sheets("G").Range("J8").Value = "G101"

Sheets("G").Range("I23").formula = "='G101'!E23"

Sheets("G").Range("J23").Value = "G101"

Sheets("G").Range("I9").formula = "='G201'!E8"

Sheets("G").Range("J9").Value = "G201"

Sheets("G").Range("I24").formula = "='G201'!E23"

Sheets("G").Range("J24").Value = "G201"

Sheets("S0").Range("E7").formula = "='S101'!C4"

Sheets("S0").Range("E8").formula = "='S201'!C4"

Sheets("S0").Range("E22").formula = "='S101'!C19"

Sheets("S0").Range("E23").formula = "='S201'!C19"

End If

ElseIf Target.Offset(-1, 0) = "明细分类" And Target.Offset(-6, 0) = "事业单位会计准则" Then

SetValidationRules Sheets("D1"), "事业单位会计准则"

SetValidationRules Sheets("D2"), "事业单位会计准则"

Sheets("G").Range("I8").formula = "=Sum('G300'!E9:E13)"

Sheets("G").Range("J8").Value = "G300"

Sheets("G").Range("I23").formula = "='G300'!E16"

Sheets("G").Range("J23").Value = "G300"

Sheets("G").Range("I9").formula = "=Sum('G300'!E26:E29)"

Sheets("G").Range("J9").Value = "G300"

Sheets("G").Range("I24").formula = "='G300'!E30"

Sheets("G").Range("J24").Value = "G300"

Sheets("S0").Range("E7").formula = "=Sum('S300'!C5:C9)"

Sheets("S0").Range("E8").formula = "=Sum('S300'!C22:C25)"

Sheets("S0").Range("E22").formula = "='S300'!C12"

Sheets("S0").Range("E23").formula = "='S300'!C26"

ElseIf Target.Offset(-1, 0) = "明细分类" And Target.Offset(-6, 0) = "民间非营利组织会计制度" Then

SetValidationRules Sheets("D1"), "民间非营利组织会计制度"

SetValidationRules Sheets("D2"), "民间非营利组织会计制度"

Sheets("G").Range("I8").formula = "=Sum('G300'!E18:E22)"

Sheets("G").Range("J8").Value = "G300"

Sheets("G").Range("I23").formula = "='G300'!E24"

Sheets("G").Range("J23").Value = "G300"

Sheets("G").Range("I9").formula = "=Sum('G300'!E32:E34)"

Sheets("G").Range("J9").Value = "G300"

Sheets("G").Range("I24").formula = "='G300'!E35"

Sheets("G").Range("J24").Value = "G300"

Sheets("S0").Range("E7").formula = "=Sum('S300'!C14:C18)"

Sheets("S0").Range("E8").formula = "=Sum('S300'!C28:C30)"

Sheets("S0").Range("E22").formula = "='S300'!C20"

Sheets("S0").Range("E23").formula = "='S300'!C31"

End If

the:

Exit Sub

End Sub

---

## Sheet162.cls

Attribute VB_Name = "Sheet162"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_Change(ByVal Target As Range)

Application.EnableEvents = False

On Error GoTo LASThandle:

If Target.MergeCells Then

MsgBox "无法为批量单元格进行处理，请手动调整！", , "【提示】异常！"

Else

Dim lastRow As Long

lastRow = Sheets("Z6").Range("A65536").End(xlUp).Row

If Target.Value <> "" And Target.Column = 2 And Target.Row > 8 And Target.Row < lastRow Then

Dim rng As Range

Dim hyperlinkAddress As String

Set rng = Sheets("Z9").Columns("A:A").Find(What:=Target.Value, LookIn:=xlFormulas)

If Not rng Is Nothing Then

Dim MarkRng As Range

Set MarkRng = rng.Offset(0, 6)

If MarkRng = "·" And InStr(rng.Offset(0, 3).formula, "Z6") > 0 Then

Do While MarkRng = "·"

Set MarkRng = MarkRng.Offset(-1, 0)

Loop

hyperlinkAddress = "'Z6" & "'!" & Target.Offset(0, 2).Address(0, 0)

'Target.Offset(0, 2).Value = MarkRng.Value

Target.Offset(0, 2).Hyperlinks.Add Anchor:=Target.Offset(0, 2), Address:="", SubAddress:=hyperlinkAddress, TextToDisplay:=MarkRng.Value

ElseIf MarkRng = "利润校对：" Then

Target.Offset(0, 2).Value = "无索引"

ElseIf MarkRng <> "" And MarkRng <> "·" And InStr(rng.Offset(0, 3).formula, "Z6") Then

hyperlinkAddress = "'Z6" & "'!" & Target.Offset(0, 2).Address(0, 0)

Target.Offset(0, 2).Hyperlinks.Add Anchor:=Target.Offset(0, 2), Address:="", SubAddress:=hyperlinkAddress, TextToDisplay:=MarkRng.Value

'Target.Offset(0, 2).Value = rng.Offset(0, 6).Value

Else

Target.Offset(0, 2).Value = "不适用"

End If

Else

MsgBox "未在Z9试算平衡表中找到匹配值，请确认底稿原设置是否被改动？", , "【提示】异常！"

End If

ElseIf Target.Value = "" Then

Target.Offset(0, 2).Value = ""

Target.Offset(0, 2).Hyperlinks.Delete

End If

End If

LASThandle:

Application.EnableEvents = True

End Sub

'需要注意，问题存在于新建窗口，如果删除原主窗口的话，会导致新建窗口变成新的主窗口，内部表格的格式也都会受到影响。

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Dim WinA As Window

Dim WinB As Window

Dim WindowExists As Boolean

If Target.Name = "[添加行]" Then

Call AddRowForAuditSheetAdjust(Me, Target)

Else

If Sheets("账号管理").Range("G10").Value = True Then

' 检查窗口是否存在

For Each WinB In Windows

If WinB.Caption = ThisWorkbook.Name & ":2" Then

WindowExists = True

Exit For

End If

Next WinB

' 如果窗口不存在，则创建新窗口

If Not WindowExists Then

ActiveWindow.NewWindow

End If

Set WinA = Windows(ThisWorkbook.Name & ":1")

Set WinB = Windows(ThisWorkbook.Name & ":2")

WinA.Activate

Windows.CompareSideBySideWith ThisWorkbook.Name & ":2"

ThisWorkbook.Windows.SyncScrollingSideBySide = False

ThisWorkbook.Windows.Arrange ArrangeStyle:=xlVertical

WinB.Activate

If Target.Name <> "不适用" Or Target.Name <> "无索引" Then Sheets(Target.Name).Select

Windows(ThisWorkbook.Name & ":1").Activate

Else

If Target.Name <> "不适用" Or Target.Name <> "无索引" Then Sheets(Target.Name).Select

End If

End If

End Sub

Private Sub Worksheet_SelectionChange(ByVal Target As Range)

If Target.Row = 8 And Target.Column < 8 Then

If ActiveSheet.AutoFilterMode Then

Else

Sheets("Z6").Range("A8:G9999").AutoFilter

End If

End If

End Sub

---

## Sheet163.cls

Attribute VB_Name = "Sheet163"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Option Explicit

Option Base 1

' ========== 新增：本工作表私有校验函数，改名避免和其他模块重名冲突 ==========

Private Function SheetExists_Hyper(sheetName As String) As Boolean

Dim ws As Object

On Error Resume Next

Set ws = ThisWorkbook.Sheets(sheetName)

On Error GoTo 0

SheetExists_Hyper = Not ws Is Nothing

End Function

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Dim Tx As Integer

Dim newSheetName As String

' 获取超链接显示的文字（就是你要打开的表名）

newSheetName = Target.Range.Value

' 调用本工作表独有的校验函数，不会和其他模块冲突

If SheetExists_Hyper(newSheetName) And Sheets(newSheetName).Visible = 2 Then

Application.ScreenUpdating = False

' 取消隐藏主表

Sheets(newSheetName).Visible = True

' 批量取消隐藏对应的附表（主表名-1/2/3/4格式）

For Tx = 1 To 4

If SheetExists_Hyper(newSheetName & "-" & Tx) Then

Sheets(newSheetName & "-" & Tx).Visible = True

End If

Next Tx

' 跳转到目标表

Sheets(newSheetName).Activate

Application.ScreenUpdating = True

End If

End Sub

---

## Sheet164.cls

Attribute VB_Name = "Sheet164"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet165.cls

Attribute VB_Name = "Sheet165"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet166.cls

Attribute VB_Name = "Sheet166"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet167.cls

Attribute VB_Name = "Sheet167"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet168.cls

Attribute VB_Name = "Sheet168"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet169.cls

Attribute VB_Name = "Sheet169"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet17.cls

Attribute VB_Name = "Sheet17"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet170.cls

Attribute VB_Name = "Sheet170"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet171.cls

Attribute VB_Name = "Sheet171"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet172.cls

Attribute VB_Name = "Sheet172"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet173.cls

Attribute VB_Name = "Sheet173"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet174.cls

Attribute VB_Name = "Sheet174"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet175.cls

Attribute VB_Name = "Sheet175"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet176.cls

Attribute VB_Name = "Sheet176"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet177.cls

Attribute VB_Name = "Sheet177"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet178.cls

Attribute VB_Name = "Sheet178"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetPaL(Me, Target)

End Sub

---

## Sheet179.cls

Attribute VB_Name = "Sheet179"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetPaL(Me, Target)

End Sub

---

## Sheet18.cls

Attribute VB_Name = "Sheet18"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet180.cls

Attribute VB_Name = "Sheet180"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetPaL(Me, Target)

End Sub

---

## Sheet181.cls

Attribute VB_Name = "Sheet181"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetPaL(Me, Target)

End Sub

---

## Sheet182.cls

Attribute VB_Name = "Sheet182"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetPaL(Me, Target)

End Sub

---

## Sheet183.cls

Attribute VB_Name = "Sheet183"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetPaL(Me, Target)

End Sub

---

## Sheet184.cls

Attribute VB_Name = "Sheet184"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetPaL(Me, Target)

End Sub

---

## Sheet185.cls

Attribute VB_Name = "Sheet185"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetPaL(Me, Target)

End Sub

---

## Sheet186.cls

Attribute VB_Name = "Sheet186"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetPaL(Me, Target)

End Sub

---

## Sheet187.cls

Attribute VB_Name = "Sheet187"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetPaL(Me, Target)

End Sub

---

## Sheet188.cls

Attribute VB_Name = "Sheet188"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetPaL(Me, Target)

End Sub

---

## Sheet189.cls

Attribute VB_Name = "Sheet189"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet19.cls

Attribute VB_Name = "Sheet19"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet190.cls

Attribute VB_Name = "Sheet190"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet191.cls

Attribute VB_Name = "Sheet191"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet192.cls

Attribute VB_Name = "Sheet192"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet193.cls

Attribute VB_Name = "Sheet193"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet194.cls

Attribute VB_Name = "Sheet194"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet195.cls

Attribute VB_Name = "Sheet195"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet196.cls

Attribute VB_Name = "Sheet196"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet197.cls

Attribute VB_Name = "Sheet197"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet198.cls

Attribute VB_Name = "Sheet198"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet199.cls

Attribute VB_Name = "Sheet199"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet2.cls

Attribute VB_Name = "Sheet2"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

'内部编号：2015-3-28-20

'物是人非，再改此处已是：2019-1-9

Private Sub Worksheet_Change(ByVal Target As Range)

Dim Ccount As Integer

Dim str As String

'On Error Resume Next

'Call yc 暂时不调用该段

ThisWorkbook.Activate

If Sheets("首页").Unprotect = False Then Sheets("首页").Unprotect

If Target.Address(0, 0) = "F17" Then

If Range("F17") = "其他税务局" Then

Sheets("首页").Unprotect

Range("F19").Interior.Color = 10092543

Range("F19:H19").Locked = False

Range("F19").Select

Sheets("首页").Protect

Else

Sheets("首页").Unprotect

Range("F19:H19").Locked = False

Range("F19").Interior.ThemeColor = xlThemeColorDark1

Range("F19").Interior.TintAndShade = -0.499984740745262

Range("F19:H19").ClearContents

Range("F19:H19").Locked = True

Sheets("首页").Protect

End If

Sheets("首页").Protect DrawingObjects:=True, Contents:=True, Scenarios:=True ' 添加了'让其成为注释

Sheets("首页").EnableSelection = xlUnlockedCells ' 添加了'让其成为注释

ElseIf Target.Address(0, 0) = "F11" Then

SDname = Target.Value

If Sheets("首页").Range("F11") <> Sheets("账号管理").Range("G3") Then

Sheets("首页").Range("F11") = Sheets("账号管理").Range("G3")

End If

End If

End Sub

Private Sub Worksheet_SelectionChange(ByVal Target As Range)

Dim Rng2 As Range

Dim rng As Range

Set Rng2 = Range("F11")

If Sheets("首页").Unprotect = False Then Sheets("首页").Unprotect

If Sheets("首页").Range("B:O").EntireColumn.Hidden = True Then

Sheets("首页").Range("B:O").EntireColumn.Hidden = False

End If

If Sheets("首页").Range("F11") <> Sheets("账号管理").Range("G3") Then

Sheets("首页").Range("F11") = Sheets("账号管理").Range("G3")

End If

Sheets("首页").Protect DrawingObjects:=True, Contents:=True, Scenarios:=True ' 添加了'让其成为注释

Sheets("首页").EnableSelection = xlUnlockedCells ' 添加了'让其成为注释

End Sub

---

## Sheet20.cls

Attribute VB_Name = "Sheet20"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet200.cls

Attribute VB_Name = "Sheet200"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet201.cls

Attribute VB_Name = "Sheet201"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet202.cls

Attribute VB_Name = "Sheet202"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet203.cls

Attribute VB_Name = "Sheet203"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet204.cls

Attribute VB_Name = "Sheet204"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet205.cls

Attribute VB_Name = "Sheet205"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet206.cls

Attribute VB_Name = "Sheet206"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet207.cls

Attribute VB_Name = "Sheet207"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet208.cls

Attribute VB_Name = "Sheet208"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet209.cls

Attribute VB_Name = "Sheet209"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet21.cls

Attribute VB_Name = "Sheet21"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet210.cls

Attribute VB_Name = "Sheet210"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetPaL(Me, Target)

End Sub

---

## Sheet211.cls

Attribute VB_Name = "Sheet211"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetPaL(Me, Target)

End Sub

---

## Sheet212.cls

Attribute VB_Name = "Sheet212"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet213.cls

Attribute VB_Name = "Sheet213"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet214.cls

Attribute VB_Name = "Sheet214"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet215.cls

Attribute VB_Name = "Sheet215"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet216.cls

Attribute VB_Name = "Sheet216"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet217.cls

Attribute VB_Name = "Sheet217"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_Activate()

Dim i As Integer

' 遍历第14到19行

For i = 14 To 19

' 如果当前行没有隐藏

If Rows(i).Hidden = False Then

' 检查A列的单元格是否为空（即 =""）

If Cells(i, 1).Value = "" Then

' 如果为空，则隐藏该行

Rows(i).EntireRow.Hidden = True

End If

End If

Next i

End Sub

---

## Sheet218.cls

Attribute VB_Name = "Sheet218"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet219.cls

Attribute VB_Name = "Sheet219"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet22.cls

Attribute VB_Name = "Sheet22"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet220.cls

Attribute VB_Name = "Sheet220"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet221.cls

Attribute VB_Name = "Sheet221"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet222.cls

Attribute VB_Name = "Sheet222"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet223.cls

Attribute VB_Name = "Sheet223"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet224.cls

Attribute VB_Name = "Sheet224"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet225.cls

Attribute VB_Name = "Sheet225"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call CheckAndStoreValues

End Sub

Private Sub Worksheet_Change(ByVal Target As Range)

If Not Intersect(Target, Me.Range("C10:J29")) Is Nothing Then

Call CheckAndStoreValues

End If

End Sub

---

## Sheet226.cls

Attribute VB_Name = "Sheet226"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet227.cls

Attribute VB_Name = "Sheet227"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet228.cls

Attribute VB_Name = "Sheet228"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet229.cls

Attribute VB_Name = "Sheet229"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet23.cls

Attribute VB_Name = "Sheet23"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet230.cls

Attribute VB_Name = "Sheet230"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetPaL(Me, Target)

End Sub

---

## Sheet231.cls

Attribute VB_Name = "Sheet231"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet232.cls

Attribute VB_Name = "Sheet232"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet233.cls

Attribute VB_Name = "Sheet233"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet234.cls

Attribute VB_Name = "Sheet234"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet235.cls

Attribute VB_Name = "Sheet235"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet236.cls

Attribute VB_Name = "Sheet236"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet237.cls

Attribute VB_Name = "Sheet237"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet238.cls

Attribute VB_Name = "Sheet238"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet239.cls

Attribute VB_Name = "Sheet239"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet24.cls

Attribute VB_Name = "Sheet24"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Option Base 1

Private Sub Worksheet_Activate()

Dim Parr

Dim Ccount As Integer

Dim Ix As Integer

Dim Ax As Integer

Dim Tx As Integer '用于区分S类表和非S类表对于索引_SW的关联区别，S类表左上角没有适配事务所名称

Dim NumX As Double '用于储存公式过长的结果

Dim SpecialT As Boolean

Parr = Array(1, 5, 9)

Ccount = Sheets("索引_SW").Range("C65536").End(xlUp).Row

If Sheets("Z9").Range("A1").Value = "" Or Sheets("Z9").Range("F1").Value = "" Or Sheets("Z9").Range("F2").Value = "" Or Sheets("Z9").Range("F3").Value = "" Or Sheets("Z9").Range("F4").Value = "" Then

MsgBox "请确认已填列【首页】中的编制人及时间、复核人及时间，并通过【更新表头】功能更新各页面，否则索引_SW无法正常显示！", , "【系统提示】"

End If

For Ax = 1 To UBound(Parr)

For Ix = 1 To Ccount

If Sheets("索引_SW").Cells(Ix, Parr(Ax)) = "□" Or Sheets("索引_SW").Cells(Ix, Parr(Ax)) = "◆" Then '判定需判定对象

If Left(Sheets("索引_SW").Cells(Ix, Parr(Ax) + 2).Value, 1) <> "S" Then '判定表类

Tx = 5

Else

Tx = 0

End If

If Sheets("索引_SW").Cells(Ix, Parr(Ax) + 2).Value = "S704-1" Then '判定特殊表格

If Sheets("G704-1").Range("B15").Value <> "" Then '需有填写高新领域才能显示

SpecialT = True

Else

SpecialT = False

End If

ElseIf Sheets("索引_SW").Cells(Ix, Parr(Ax) + 2).Value = "S704-2" Then '判定特殊表格

If Sheets("G704-2").Range("D8").Value <> "" Then '需有填写减免方式才显示

SpecialT = True

Else

SpecialT = False

End If

ElseIf Sheets("索引_SW").Cells(Ix, Parr(Ax) + 2).Value = "S50-6" Then '判定特殊表格

If Sheets("S50-6").Range("C4").Value <> 0 Or Sheets("S50-6").Range("C11").Value <> 0 Or Sheets("S50-6").Range("C16").Value <> 0 Then '需有费用发生或结转才能显示

SpecialT = True

Else

SpecialT = False

End If

ElseIf Sheets("索引_SW").Cells(Ix, Parr(Ax) + 2).Value = "S50-7" Then '判定特殊表格

If Sheets("S50-7").Range("C12").Value <> 0 Or Sheets("S50-7").Range("D12").Value <> 0 Or Sheets("S50-7").Range("I12").Value <> 0 Then '需有费用发生或结转才能显示

SpecialT = True

Else

SpecialT = False

End If

Else

SpecialT = True

End If

NumX = CDbl(Application.WorksheetFunction.CountBlank(Sheets(Sheets("索引_SW").Cells(Ix, Parr(Ax) + 2).Value).Cells)) - CDbl(Application.WorksheetFunction.CountIf(Sheets(Sheets("索引_SW").Cells(Ix, Parr(Ax) + 2).Value).Cells, "<>0"))

If Sheets("索引_SW").Cells(Ix, Parr(Ax) + 1).Value - Tx <> NumX And Sheets("Z9").Range("A1") <> "" And SpecialT = True Then

If Sheets("索引_SW").Cells(Ix, Parr(Ax)) <> "◆" Then Sheets("索引_SW").Cells(Ix, Parr(Ax)) = "◆"

Else

If Sheets("索引_SW").Cells(Ix, Parr(Ax)) <> "□" Then Sheets("索引_SW").Cells(Ix, Parr(Ax)) = "□"

End If

End If

Next Ix

Next Ax

End Sub

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Sheets("账号管理").Range("G5") = "索引_SW"

End Sub

Sub x2222wzcv()

MsgBox Selection.Interior.Color = RGB(255, 255, 255)

End Sub

---

## Sheet240.cls

Attribute VB_Name = "Sheet240"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet241.cls

Attribute VB_Name = "Sheet241"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet242.cls

Attribute VB_Name = "Sheet242"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet243.cls

Attribute VB_Name = "Sheet243"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet244.cls

Attribute VB_Name = "Sheet244"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet245.cls

Attribute VB_Name = "Sheet245"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet246.cls

Attribute VB_Name = "Sheet246"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet247.cls

Attribute VB_Name = "Sheet247"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet248.cls

Attribute VB_Name = "Sheet248"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet249.cls

Attribute VB_Name = "Sheet249"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet25.cls

Attribute VB_Name = "Sheet25"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet250.cls

Attribute VB_Name = "Sheet250"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet251.cls

Attribute VB_Name = "Sheet251"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet252.cls

Attribute VB_Name = "Sheet252"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet253.cls

Attribute VB_Name = "Sheet253"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet254.cls

Attribute VB_Name = "Sheet254"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet255.cls

Attribute VB_Name = "Sheet255"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet256.cls

Attribute VB_Name = "Sheet256"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet257.cls

Attribute VB_Name = "Sheet257"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet258.cls

Attribute VB_Name = "Sheet258"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet259.cls

Attribute VB_Name = "Sheet259"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet26.cls

Attribute VB_Name = "Sheet26"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet260.cls

Attribute VB_Name = "Sheet260"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet261.cls

Attribute VB_Name = "Sheet261"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet262.cls

Attribute VB_Name = "Sheet262"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet263.cls

Attribute VB_Name = "Sheet263"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet264.cls

Attribute VB_Name = "Sheet264"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet265.cls

Attribute VB_Name = "Sheet265"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet266.cls

Attribute VB_Name = "Sheet266"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet267.cls

Attribute VB_Name = "Sheet267"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet268.cls

Attribute VB_Name = "Sheet268"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet269.cls

Attribute VB_Name = "Sheet269"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet27.cls

Attribute VB_Name = "Sheet27"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet270.cls

Attribute VB_Name = "Sheet270"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet271.cls

Attribute VB_Name = "Sheet271"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet272.cls

Attribute VB_Name = "Sheet272"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet273.cls

Attribute VB_Name = "Sheet273"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet274.cls

Attribute VB_Name = "Sheet274"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet275.cls

Attribute VB_Name = "Sheet275"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet276.cls

Attribute VB_Name = "Sheet276"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet277.cls

Attribute VB_Name = "Sheet277"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet278.cls

Attribute VB_Name = "Sheet278"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet279.cls

Attribute VB_Name = "Sheet279"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet28.cls

Attribute VB_Name = "Sheet28"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet280.cls

Attribute VB_Name = "Sheet280"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetPaL(Me, Target)

End Sub

---

## Sheet281.cls

Attribute VB_Name = "Sheet281"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetPaL(Me, Target)

End Sub

---

## Sheet282.cls

Attribute VB_Name = "Sheet282"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet283.cls

Attribute VB_Name = "Sheet283"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet284.cls

Attribute VB_Name = "Sheet284"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet285.cls

Attribute VB_Name = "Sheet285"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet286.cls

Attribute VB_Name = "Sheet286"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet287.cls

Attribute VB_Name = "Sheet287"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet288.cls

Attribute VB_Name = "Sheet288"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet289.cls

Attribute VB_Name = "Sheet289"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet29.cls

Attribute VB_Name = "Sheet29"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Option Base 1

Private Sub Worksheet_Activate_KJ()

Dim Parr

Dim Ccount As Integer

Dim Ix As Integer

Dim Ax As Integer

Dim Tx As Integer ' 用于区分 S 类表和非 S 类表对于索引_KJ 的关联区别，S 类表左上角没有适配事务所名称

Dim NumX As Double ' 用于储存公式过长的结果

Dim SpecialT As Boolean

Parr = Array(1, 5, 9)

Ccount = Sheets("索引_KJ").Range("C65536").End(xlUp).Row

If Sheets("Z9").Range("A1").Value = "" Or Sheets("Z9").Range("F1").Value = "" Or Sheets("Z9").Range("F2").Value = "" Or Sheets("Z9").Range("F3").Value = "" Or Sheets("Z9").Range("F4").Value = "" Then

MsgBox "请确认已填列【首页】中的编制人及时间、复核人及时间，并通过【更新表头】功能更新各页面，否则索引无法正常显示！", , "【系统提示】"

Exit Sub

End If

For Ax = 1 To UBound(Parr)

For Ix = 1 To Ccount

If Sheets("索引_KJ").Cells(Ix, Parr(Ax)) = "□" Or Sheets("索引_KJ").Cells(Ix, Parr(Ax)) = "◆" Then ' 判定需判定对象

If Left(Sheets("索引_KJ").Cells(Ix, Parr(Ax) + 2).Value, 1) <> "S" Then ' 判定表类

Tx = 5

Else

Tx = 0

End If

If Sheets("索引_KJ").Cells(Ix, Parr(Ax) + 2).Value = "S704-1" Then ' 判定特殊表格

If Sheets("G704-1").Range("B15").Value <> "" Then ' 需有填写高新领域才能显示

SpecialT = True

Else

SpecialT = False

End If

ElseIf Sheets("索引_KJ").Cells(Ix, Parr(Ax) + 2).Value = "S704-2" Then ' 判定特殊表格

If Sheets("G704-2").Range("D8").Value <> "" Then ' 需有填写减免方式才显示

SpecialT = True

Else

SpecialT = False

End If

ElseIf Sheets("索引_KJ").Cells(Ix, Parr(Ax) + 2).Value = "S50-6" Then ' 判定特殊表格

If Sheets("S50-6").Range("C4").Value <> 0 Or Sheets("S50-6").Range("C11").Value <> 0 Or Sheets("S50-6").Range("C16").Value <> 0 Then ' 需有费用发生或结转才能显示

SpecialT = True

Else

SpecialT = False

End If

ElseIf Sheets("索引_KJ").Cells(Ix, Parr(Ax) + 2).Value = "S50-7" Then ' 判定特殊表格

If Sheets("S50-7").Range("C12").Value <> 0 Or Sheets("S50-7").Range("D12").Value <> 0 Or Sheets("S50-7").Range("I12").Value <> 0 Then ' 需有费用发生或结转才能显示

SpecialT = True

Else

SpecialT = False

End If

Else

SpecialT = True

End If

NumX = CDbl(Application.WorksheetFunction.CountBlank(Sheets(Sheets("索引_KJ").Cells(Ix, Parr(Ax) + 2).Value).Cells)) - CDbl(Application.WorksheetFunction.CountIf(Sheets(Sheets("索引_KJ").Cells(Ix, Parr(Ax) + 2).Value).Cells, "<>0"))

If Sheets("索引_KJ").Cells(Ix, Parr(Ax) + 1).Value - Tx <> NumX And Sheets("Z9").Range("A1") <> "" And SpecialT = True Then

If Sheets("索引_KJ").Cells(Ix, Parr(Ax)) <> "◆" Then

Sheets("索引_KJ").Cells(Ix, Parr(Ax)) = "◆"

End If

Else

If Sheets("索引_KJ").Cells(Ix, Parr(Ax)) <> "□" Then

Sheets("索引_KJ").Cells(Ix, Parr(Ax)) = "□"

End If

End If

End If

Next Ix

Next Ax

End Sub

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Sheets("账号管理").Range("G5") = "索引_KJ"

End Sub

Sub x2222wzcv()

MsgBox Selection.Interior.Color = RGB(255, 255, 255)

End Sub

---

## Sheet290.cls

Attribute VB_Name = "Sheet290"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet291.cls

Attribute VB_Name = "Sheet291"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet292.cls

Attribute VB_Name = "Sheet292"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet293.cls

Attribute VB_Name = "Sheet293"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet294.cls

Attribute VB_Name = "Sheet294"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet295.cls

Attribute VB_Name = "Sheet295"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet296.cls

Attribute VB_Name = "Sheet296"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet297.cls

Attribute VB_Name = "Sheet297"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet298.cls

Attribute VB_Name = "Sheet298"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Option Base 1

Private Sub Worksheet_Activate_KJ()

Dim Parr

Dim Ccount As Integer

Dim Ix As Integer

Dim Ax As Integer

Dim Tx As Integer ' 用于区分 S 类表和非 S 类表对于索引_KJ 的关联区别，S 类表左上角没有适配事务所名称

Dim NumX As Double ' 用于储存公式过长的结果

Dim SpecialT As Boolean

Parr = Array(1, 5, 9)

Ccount = Sheets("索引_KJ").Range("C65536").End(xlUp).Row

If Sheets("Z9").Range("A1").Value = "" Or Sheets("Z9").Range("F1").Value = "" Or Sheets("Z9").Range("F2").Value = "" Or Sheets("Z9").Range("F3").Value = "" Or Sheets("Z9").Range("F4").Value = "" Then

MsgBox "请确认已填列【首页】中的编制人及时间、复核人及时间，并通过【更新表头】功能更新各页面，否则索引无法正常显示！", , "【系统提示】"

Exit Sub

End If

For Ax = 1 To UBound(Parr)

For Ix = 1 To Ccount

If Sheets("索引_KJ").Cells(Ix, Parr(Ax)) = "□" Or Sheets("索引_KJ").Cells(Ix, Parr(Ax)) = "◆" Then ' 判定需判定对象

If Left(Sheets("索引_KJ").Cells(Ix, Parr(Ax) + 2).Value, 1) <> "S" Then ' 判定表类

Tx = 5

Else

Tx = 0

End If

If Sheets("索引_KJ").Cells(Ix, Parr(Ax) + 2).Value = "S704-1" Then ' 判定特殊表格

If Sheets("G704-1").Range("B15").Value <> "" Then ' 需有填写高新领域才能显示

SpecialT = True

Else

SpecialT = False

End If

ElseIf Sheets("索引_KJ").Cells(Ix, Parr(Ax) + 2).Value = "S704-2" Then ' 判定特殊表格

If Sheets("G704-2").Range("D8").Value <> "" Then ' 需有填写减免方式才显示

SpecialT = True

Else

SpecialT = False

End If

ElseIf Sheets("索引_KJ").Cells(Ix, Parr(Ax) + 2).Value = "S50-6" Then ' 判定特殊表格

If Sheets("S50-6").Range("C4").Value <> 0 Or Sheets("S50-6").Range("C11").Value <> 0 Or Sheets("S50-6").Range("C16").Value <> 0 Then ' 需有费用发生或结转才能显示

SpecialT = True

Else

SpecialT = False

End If

ElseIf Sheets("索引_KJ").Cells(Ix, Parr(Ax) + 2).Value = "S50-7" Then ' 判定特殊表格

If Sheets("S50-7").Range("C12").Value <> 0 Or Sheets("S50-7").Range("D12").Value <> 0 Or Sheets("S50-7").Range("I12").Value <> 0 Then ' 需有费用发生或结转才能显示

SpecialT = True

Else

SpecialT = False

End If

Else

SpecialT = True

End If

NumX = CDbl(Application.WorksheetFunction.CountBlank(Sheets(Sheets("索引_KJ").Cells(Ix, Parr(Ax) + 2).Value).Cells)) - CDbl(Application.WorksheetFunction.CountIf(Sheets(Sheets("索引_KJ").Cells(Ix, Parr(Ax) + 2).Value).Cells, "<>0"))

If Sheets("索引_KJ").Cells(Ix, Parr(Ax) + 1).Value - Tx <> NumX And Sheets("Z9").Range("A1") <> "" And SpecialT = True Then

If Sheets("索引_KJ").Cells(Ix, Parr(Ax)) <> "◆" Then

Sheets("索引_KJ").Cells(Ix, Parr(Ax)) = "◆"

End If

Else

If Sheets("索引_KJ").Cells(Ix, Parr(Ax)) <> "□" Then

Sheets("索引_KJ").Cells(Ix, Parr(Ax)) = "□"

End If

End If

End If

Next Ix

Next Ax

End Sub

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Sheets("账号管理").Range("G5") = "索引_KJ"

End Sub

Sub x2222wzcv()

MsgBox Selection.Interior.Color = RGB(255, 255, 255)

End Sub

---

## Sheet299.cls

Attribute VB_Name = "Sheet299"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet3.cls

Attribute VB_Name = "Sheet3"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet30.cls

Attribute VB_Name = "Sheet30"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_Activate()

Call ProcessData

End Sub

Private Sub Worksheet_SelectionChange(ByVal Target As Range)

Call ProcessData

End Sub

---

## Sheet300.cls

Attribute VB_Name = "Sheet300"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet301.cls

Attribute VB_Name = "Sheet301"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet302.cls

Attribute VB_Name = "Sheet302"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet303.cls

Attribute VB_Name = "Sheet303"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet304.cls

Attribute VB_Name = "Sheet304"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet305.cls

Attribute VB_Name = "Sheet305"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet306.cls

Attribute VB_Name = "Sheet306"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet307.cls

Attribute VB_Name = "Sheet307"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet308.cls

Attribute VB_Name = "Sheet308"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet309.cls

Attribute VB_Name = "Sheet309"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet31.cls

Attribute VB_Name = "Sheet31"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet310.cls

Attribute VB_Name = "Sheet310"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet311.cls

Attribute VB_Name = "Sheet311"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet313.cls

Attribute VB_Name = "Sheet313"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet314.cls

Attribute VB_Name = "Sheet314"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet315.cls

Attribute VB_Name = "Sheet315"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet316.cls

Attribute VB_Name = "Sheet316"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet317.cls

Attribute VB_Name = "Sheet317"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet318.cls

Attribute VB_Name = "Sheet318"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet319.cls

Attribute VB_Name = "Sheet319"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet32.cls

Attribute VB_Name = "Sheet32"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet320.cls

Attribute VB_Name = "Sheet320"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet321.cls

Attribute VB_Name = "Sheet321"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet322.cls

Attribute VB_Name = "Sheet322"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet323.cls

Attribute VB_Name = "Sheet323"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet324.cls

Attribute VB_Name = "Sheet324"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet325.cls

Attribute VB_Name = "Sheet325"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet326.cls

Attribute VB_Name = "Sheet326"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet327.cls

Attribute VB_Name = "Sheet327"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet328.cls

Attribute VB_Name = "Sheet328"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet329.cls

Attribute VB_Name = "Sheet329"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet33.cls

Attribute VB_Name = "Sheet33"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet330.cls

Attribute VB_Name = "Sheet330"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet331.cls

Attribute VB_Name = "Sheet331"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet332.cls

Attribute VB_Name = "Sheet332"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet333.cls

Attribute VB_Name = "Sheet333"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet334.cls

Attribute VB_Name = "Sheet334"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet335.cls

Attribute VB_Name = "Sheet335"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet336.cls

Attribute VB_Name = "Sheet336"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet337.cls

Attribute VB_Name = "Sheet337"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet338.cls

Attribute VB_Name = "Sheet338"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet339.cls

Attribute VB_Name = "Sheet339"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet34.cls

Attribute VB_Name = "Sheet34"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet340.cls

Attribute VB_Name = "Sheet340"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet341.cls

Attribute VB_Name = "Sheet341"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet342.cls

Attribute VB_Name = "Sheet342"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet343.cls

Attribute VB_Name = "Sheet343"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet344.cls

Attribute VB_Name = "Sheet344"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet345.cls

Attribute VB_Name = "Sheet345"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet346.cls

Attribute VB_Name = "Sheet346"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet347.cls

Attribute VB_Name = "Sheet347"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet348.cls

Attribute VB_Name = "Sheet348"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet349.cls

Attribute VB_Name = "Sheet349"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet35.cls

Attribute VB_Name = "Sheet35"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet350.cls

Attribute VB_Name = "Sheet350"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet351.cls

Attribute VB_Name = "Sheet351"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet352.cls

Attribute VB_Name = "Sheet352"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet353.cls

Attribute VB_Name = "Sheet353"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet354.cls

Attribute VB_Name = "Sheet354"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet355.cls

Attribute VB_Name = "Sheet355"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet356.cls

Attribute VB_Name = "Sheet356"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet357.cls

Attribute VB_Name = "Sheet357"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet358.cls

Attribute VB_Name = "Sheet358"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet359.cls

Attribute VB_Name = "Sheet359"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet36.cls

Attribute VB_Name = "Sheet36"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet360.cls

Attribute VB_Name = "Sheet360"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet361.cls

Attribute VB_Name = "Sheet361"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet362.cls

Attribute VB_Name = "Sheet362"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet363.cls

Attribute VB_Name = "Sheet363"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet364.cls

Attribute VB_Name = "Sheet364"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet365.cls

Attribute VB_Name = "Sheet365"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet366.cls

Attribute VB_Name = "Sheet366"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet367.cls

Attribute VB_Name = "Sheet367"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet368.cls

Attribute VB_Name = "Sheet368"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet369.cls

Attribute VB_Name = "Sheet369"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet37.cls

Attribute VB_Name = "Sheet37"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet370.cls

Attribute VB_Name = "Sheet370"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet371.cls

Attribute VB_Name = "Sheet371"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet372.cls

Attribute VB_Name = "Sheet372"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet373.cls

Attribute VB_Name = "Sheet373"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet374.cls

Attribute VB_Name = "Sheet374"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet375.cls

Attribute VB_Name = "Sheet375"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet376.cls

Attribute VB_Name = "Sheet376"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet377.cls

Attribute VB_Name = "Sheet377"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet378.cls

Attribute VB_Name = "Sheet378"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet379.cls

Attribute VB_Name = "Sheet379"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet38.cls

Attribute VB_Name = "Sheet38"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet380.cls

Attribute VB_Name = "Sheet380"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet381.cls

Attribute VB_Name = "Sheet381"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet382.cls

Attribute VB_Name = "Sheet382"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet383.cls

Attribute VB_Name = "Sheet383"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet384.cls

Attribute VB_Name = "Sheet384"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet385.cls

Attribute VB_Name = "Sheet385"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet386.cls

Attribute VB_Name = "Sheet386"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet387.cls

Attribute VB_Name = "Sheet387"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet388.cls

Attribute VB_Name = "Sheet388"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet389.cls

Attribute VB_Name = "Sheet389"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet39.cls

Attribute VB_Name = "Sheet39"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet390.cls

Attribute VB_Name = "Sheet390"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet391.cls

Attribute VB_Name = "Sheet391"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet392.cls

Attribute VB_Name = "Sheet392"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet393.cls

Attribute VB_Name = "Sheet393"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet394.cls

Attribute VB_Name = "Sheet394"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet395.cls

Attribute VB_Name = "Sheet395"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet396.cls

Attribute VB_Name = "Sheet396"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet397.cls

Attribute VB_Name = "Sheet397"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet398.cls

Attribute VB_Name = "Sheet398"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet399.cls

Attribute VB_Name = "Sheet399"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet4.cls

Attribute VB_Name = "Sheet4"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet40.cls

Attribute VB_Name = "Sheet40"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet400.cls

Attribute VB_Name = "Sheet400"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet401.cls

Attribute VB_Name = "Sheet401"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet402.cls

Attribute VB_Name = "Sheet402"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet403.cls

Attribute VB_Name = "Sheet403"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet404.cls

Attribute VB_Name = "Sheet404"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet405.cls

Attribute VB_Name = "Sheet405"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet406.cls

Attribute VB_Name = "Sheet406"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet407.cls

Attribute VB_Name = "Sheet407"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet408.cls

Attribute VB_Name = "Sheet408"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet409.cls

Attribute VB_Name = "Sheet409"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet41.cls

Attribute VB_Name = "Sheet41"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet410.cls

Attribute VB_Name = "Sheet410"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet411.cls

Attribute VB_Name = "Sheet411"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet412.cls

Attribute VB_Name = "Sheet412"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet413.cls

Attribute VB_Name = "Sheet413"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet414.cls

Attribute VB_Name = "Sheet414"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet415.cls

Attribute VB_Name = "Sheet415"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet416.cls

Attribute VB_Name = "Sheet416"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet417.cls

Attribute VB_Name = "Sheet417"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet418.cls

Attribute VB_Name = "Sheet418"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet419.cls

Attribute VB_Name = "Sheet419"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet42.cls

Attribute VB_Name = "Sheet42"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet420.cls

Attribute VB_Name = "Sheet420"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet421.cls

Attribute VB_Name = "Sheet421"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet422.cls

Attribute VB_Name = "Sheet422"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet423.cls

Attribute VB_Name = "Sheet423"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet424.cls

Attribute VB_Name = "Sheet424"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet425.cls

Attribute VB_Name = "Sheet425"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet426.cls

Attribute VB_Name = "Sheet426"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet427.cls

Attribute VB_Name = "Sheet427"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet428.cls

Attribute VB_Name = "Sheet428"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet429.cls

Attribute VB_Name = "Sheet429"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet43.cls

Attribute VB_Name = "Sheet43"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet430.cls

Attribute VB_Name = "Sheet430"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet431.cls

Attribute VB_Name = "Sheet431"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet432.cls

Attribute VB_Name = "Sheet432"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet433.cls

Attribute VB_Name = "Sheet433"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet434.cls

Attribute VB_Name = "Sheet434"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet435.cls

Attribute VB_Name = "Sheet435"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet436.cls

Attribute VB_Name = "Sheet436"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet437.cls

Attribute VB_Name = "Sheet437"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet438.cls

Attribute VB_Name = "Sheet438"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_Change(ByVal Target As Range)

Application.EnableEvents = False

On Error GoTo LASThandle:

If Target.MergeCells Then

MsgBox "无法为批量单元格进行处理，请手动调整！", , "【提示】异常！"

Else

Dim lastRow As Long

lastRow = Sheets("Z6").Range("A65536").End(xlUp).Row

If Target.Value <> "" And Target.Column = 2 And Target.Row > 8 And Target.Row < lastRow Then

Dim rng As Range

Dim hyperlinkAddress As String

Set rng = Sheets("Z9").Columns("A:A").Find(What:=Target.Value, LookIn:=xlFormulas)

If Not rng Is Nothing Then

Dim MarkRng As Range

Set MarkRng = rng.Offset(0, 6)

If MarkRng = "·" And InStr(rng.Offset(0, 3).formula, "Z6") > 0 Then

Do While MarkRng = "·"

Set MarkRng = MarkRng.Offset(-1, 0)

Loop

hyperlinkAddress = "'Z6" & "'!" & Target.Offset(0, 2).Address(0, 0)

'Target.Offset(0, 2).Value = MarkRng.Value

Target.Offset(0, 2).Hyperlinks.Add Anchor:=Target.Offset(0, 2), Address:="", SubAddress:=hyperlinkAddress, TextToDisplay:=MarkRng.Value

ElseIf MarkRng = "利润校对：" Then

Target.Offset(0, 2).Value = "无索引"

ElseIf MarkRng <> "" And MarkRng <> "·" And InStr(rng.Offset(0, 3).formula, "Z6") Then

hyperlinkAddress = "'Z6" & "'!" & Target.Offset(0, 2).Address(0, 0)

Target.Offset(0, 2).Hyperlinks.Add Anchor:=Target.Offset(0, 2), Address:="", SubAddress:=hyperlinkAddress, TextToDisplay:=MarkRng.Value

'Target.Offset(0, 2).Value = rng.Offset(0, 6).Value

Else

Target.Offset(0, 2).Value = "不适用"

End If

Else

MsgBox "未在Z9试算平衡表中找到匹配值，请确认底稿原设置是否被改动？", , "【提示】异常！"

End If

ElseIf Target.Value = "" Then

Target.Offset(0, 2).Value = ""

Target.Offset(0, 2).Hyperlinks.Delete

End If

End If

LASThandle:

Application.EnableEvents = True

End Sub

'需要注意，问题存在于新建窗口，如果删除原主窗口的话，会导致新建窗口变成新的主窗口，内部表格的格式也都会受到影响。

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Dim WinA As Window

Dim WinB As Window

Dim WindowExists As Boolean

If Target.Name = "[添加行]" Then

Call AddRowForAuditSheetAdjust(Me, Target)

Else

If Sheets("账号管理").Range("G10").Value = True Then

' 检查窗口是否存在

For Each WinB In Windows

If WinB.Caption = ThisWorkbook.Name & ":2" Then

WindowExists = True

Exit For

End If

Next WinB

' 如果窗口不存在，则创建新窗口

If Not WindowExists Then

ActiveWindow.NewWindow

End If

Set WinA = Windows(ThisWorkbook.Name & ":1")

Set WinB = Windows(ThisWorkbook.Name & ":2")

WinA.Activate

Windows.CompareSideBySideWith ThisWorkbook.Name & ":2"

ThisWorkbook.Windows.SyncScrollingSideBySide = False

ThisWorkbook.Windows.Arrange ArrangeStyle:=xlVertical

WinB.Activate

If Target.Name <> "不适用" Or Target.Name <> "无索引" Then Sheets(Target.Name).Select

Windows(ThisWorkbook.Name & ":1").Activate

Else

If Target.Name <> "不适用" Or Target.Name <> "无索引" Then Sheets(Target.Name).Select

End If

End If

End Sub

Private Sub Worksheet_SelectionChange(ByVal Target As Range)

If Target.Row = 8 And Target.Column < 8 Then

If ActiveSheet.AutoFilterMode Then

Else

Sheets("Z6").Range("A8:G9999").AutoFilter

End If

End If

End Sub

---

## Sheet439.cls

Attribute VB_Name = "Sheet439"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Option Explicit

Option Base 1

' ========== 新增：本工作表私有校验函数，改名避免和其他模块重名冲突 ==========

Private Function SheetExists_Hyper(sheetName As String) As Boolean

Dim ws As Object

On Error Resume Next

Set ws = ThisWorkbook.Sheets(sheetName)

On Error GoTo 0

SheetExists_Hyper = Not ws Is Nothing

End Function

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Dim Tx As Integer

Dim newSheetName As String

' 获取超链接显示的文字（就是你要打开的表名）

newSheetName = Target.Range.Value

' 调用本工作表独有的校验函数，不会和其他模块冲突

If SheetExists_Hyper(newSheetName) And Sheets(newSheetName).Visible = 2 Then

Application.ScreenUpdating = False

' 取消隐藏主表

Sheets(newSheetName).Visible = True

' 批量取消隐藏对应的附表（主表名-1/2/3/4格式）

For Tx = 1 To 4

If SheetExists_Hyper(newSheetName & "-" & Tx) Then

Sheets(newSheetName & "-" & Tx).Visible = True

End If

Next Tx

' 跳转到目标表

Sheets(newSheetName).Activate

Application.ScreenUpdating = True

End If

End Sub

---

## Sheet44.cls

Attribute VB_Name = "Sheet44"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet440.cls

Attribute VB_Name = "Sheet440"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet45.cls

Attribute VB_Name = "Sheet45"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet46.cls

Attribute VB_Name = "Sheet46"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet47.cls

Attribute VB_Name = "Sheet47"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet48.cls

Attribute VB_Name = "Sheet48"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet49.cls

Attribute VB_Name = "Sheet49"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet5.cls

Attribute VB_Name = "Sheet5"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet50.cls

Attribute VB_Name = "Sheet50"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet51.cls

Attribute VB_Name = "Sheet51"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet52.cls

Attribute VB_Name = "Sheet52"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet53.cls

Attribute VB_Name = "Sheet53"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet54.cls

Attribute VB_Name = "Sheet54"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet55.cls

Attribute VB_Name = "Sheet55"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet56.cls

Attribute VB_Name = "Sheet56"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet57.cls

Attribute VB_Name = "Sheet57"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet58.cls

Attribute VB_Name = "Sheet58"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet59.cls

Attribute VB_Name = "Sheet59"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet6.cls

Attribute VB_Name = "Sheet6"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet60.cls

Attribute VB_Name = "Sheet60"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet61.cls

Attribute VB_Name = "Sheet61"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet62.cls

Attribute VB_Name = "Sheet62"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet63.cls

Attribute VB_Name = "Sheet63"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet64.cls

Attribute VB_Name = "Sheet64"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet65.cls

Attribute VB_Name = "Sheet65"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet66.cls

Attribute VB_Name = "Sheet66"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet67.cls

Attribute VB_Name = "Sheet67"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet68.cls

Attribute VB_Name = "Sheet68"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet69.cls

Attribute VB_Name = "Sheet69"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet7.cls

Attribute VB_Name = "Sheet7"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet70.cls

Attribute VB_Name = "Sheet70"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet71.cls

Attribute VB_Name = "Sheet71"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Dim Trange As Range

Dim InputValue As Variant

Dim InsertRange As Range

Dim StartCell As Range

Dim lastRow As Long

If InStr(1, Target.TextToDisplay, "[增加行]", vbTextCompare) > 0 Then

Set Trange = Target.Range.Offset(3, 0)

InputValue = InputBox("请输入要插入的行数：", "【提示】")

If IsNumeric(InputValue) And InputValue > 0 Then

Set InsertRange = Trange.Resize(InputValue).EntireRow

InsertRange.Insert Shift:=xlDown

Set Trange = Sheets("Z4").UsedRange.Find("（二）主要的税收优惠情况", LookAt:=xlWhole, LookIn:=xlFormulas).Offset(3, 0)

lastRow = Trange.Row - 1

If Not Trange Is Nothing Then

Set InsertRange = Trange.Resize(InputValue).EntireRow

InsertRange.Insert Shift:=xlDown

Set StartCell = Sheets("Z4").Cells(lastRow, 1).Resize(1, 2)

StartCell.AutoFill Destination:=StartCell.Resize(InputValue + 1), Type:=xlFillDefault

Set StartCell = Sheets("Z4").Cells(lastRow, 3).Resize(1, 2)

StartCell.AutoFill Destination:=StartCell.Resize(InputValue + 1), Type:=xlFillDefault

Set StartCell = Sheets("Z4").Cells(lastRow, 5).Resize(1, 3)

StartCell.AutoFill Destination:=StartCell.Resize(InputValue + 1), Type:=xlFillDefault

Set StartCell = Sheets("Z4").Cells(lastRow, 8).Resize(1, 2)

StartCell.AutoFill Destination:=StartCell.Resize(InputValue + 1), Type:=xlFillDefault

Set StartCell = Sheets("Z4").Cells(lastRow, 17).Resize(1, 1)

StartCell.AutoFill Destination:=StartCell.Resize(InputValue + 1), Type:=xlFillDefault

End If

Else

MsgBox "请输入有效的正整数来插入行。", vbExclamation

End If

End If

End Sub

---

## Sheet72.cls

Attribute VB_Name = "Sheet72"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet73.cls

Attribute VB_Name = "Sheet73"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet74.cls

Attribute VB_Name = "Sheet74"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet75.cls

Attribute VB_Name = "Sheet75"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet76.cls

Attribute VB_Name = "Sheet76"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet77.cls

Attribute VB_Name = "Sheet77"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet78.cls

Attribute VB_Name = "Sheet78"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet79.cls

Attribute VB_Name = "Sheet79"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet8.cls

Attribute VB_Name = "Sheet8"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet80.cls

Attribute VB_Name = "Sheet80"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet81.cls

Attribute VB_Name = "Sheet81"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet82.cls

Attribute VB_Name = "Sheet82"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet83.cls

Attribute VB_Name = "Sheet83"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet84.cls

Attribute VB_Name = "Sheet84"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet85.cls

Attribute VB_Name = "Sheet85"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet86.cls

Attribute VB_Name = "Sheet86"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet87.cls

Attribute VB_Name = "Sheet87"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Call AddRowForAuditSheetNormol(Me, Target)

End Sub

---

## Sheet88.cls

Attribute VB_Name = "Sheet88"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet89.cls

Attribute VB_Name = "Sheet89"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet9.cls

Attribute VB_Name = "Sheet9"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet90.cls

Attribute VB_Name = "Sheet90"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet91.cls

Attribute VB_Name = "Sheet91"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet92.cls

Attribute VB_Name = "Sheet92"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet93.cls

Attribute VB_Name = "Sheet93"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet94.cls

Attribute VB_Name = "Sheet94"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet95.cls

Attribute VB_Name = "Sheet95"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet96.cls

Attribute VB_Name = "Sheet96"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet97.cls

Attribute VB_Name = "Sheet97"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet98.cls

Attribute VB_Name = "Sheet98"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Sheet99.cls

Attribute VB_Name = "Sheet99"

Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

---

## Special_Paste.bas

Attribute VB_Name = "Special_Paste"

'该功能难以引导用户使用，暂时弃置2023-11-23

Sub AutoPaste()

Attribute AutoPaste.VB_ProcData.VB_Invoke_Func = "Q\n14"

Dim TRow As Integer '复制的数组行数

Dim TCol As Integer '复制的数组列数

Dim RngRow As Integer '定位相对行数 ,下标

Dim SelRow As Integer '定位相对行数 ,上标

Dim CopyArr, DealArr, OKarr()

Dim Trng As Range '定位“审核标识”的临时变量

Dim Srng As Range '定位“编制”的临时变量

Dim Mydata As String

Dim rng As Range '用于复制模式

Dim Tx As Integer '用于核算维数

Dim Ty As Integer '用于核算维数

Dim Tarr()

Dim Tint As Integer '提取临时变量

Dim Tstr As String '用于存入剪贴板

'On Error Resume Next

If Selection.count = 1 Then

SelRow = Selection.Row

If Sheets("账号管理").Range("G11") = "" Then

MsgBox "未见复制记录，请重新复制！", , "【系统提示】"

Exit Sub

End If

Set Trng = ActiveSheet.Cells.Find("审核标识", LookAt:=xlWhole, LookIn:=xlFormulas)

Set Srng = ActiveSheet.Cells.Find("编 制：", LookAt:=xlWhole, LookIn:=xlFormulas)

If (Not Trng Is Nothing) And (Not Srng Is Nothing) Then

RngRow = Trng.Row

Else

MsgBox "特殊粘贴功能无法在该表内使用！", , "【系统提示】"

Exit Sub

End If

Mydata = Sheets("账号管理").Range("G11").Value

CopyArr = Split(Mydata, ";")

TRow = UBound(CopyArr) - 1

For i = 0 To TRow

Debug.Print CopyArr(i)

DealArr = Split(CopyArr(i), ",")

TCol = UBound(DealArr)

ReDim Preserve OKarr(0 To TRow, 0 To TCol)

For X = 0 To TCol

OKarr(i, X) = DealArr(X)

Next X

Next i

Sheets("账号管理").Range("G11") = ""

'判断行数是否足够用于粘贴

If TRow + 1 - (RngRow - 3 - SelRow) > 0 Then '余5有足够的编辑空间

ActiveSheet.Rows(RngRow - 2 & ":" & RngRow - 2 + TRow + 1 - (RngRow - SelRow) + 5).Insert Shift:=xlDown, CopyOrigin:=xlFormatFromLeftOrAbove

ActiveSheet.Range("A" & RngRow - 2 - 1 & ":" & Left(Srng.Offset(0, 1).Address(0, 0), 1) & RngRow - 2 - 1).AutoFill Destination:=ActiveSheet.Range("A" & RngRow - 2 - 1 & ":" & Left(Srng.Offset(0, 1).Address(0, 0), 1) & RngRow - 2 + TRow + 1 - (RngRow - SelRow) + 5), Type:=xlFillDefault

End If

ActiveSheet.Range(Cells(Selection.Row, Selection.Column), Cells(Selection.Offset(TRow, TCol).Row, Selection.Offset(TRow, TCol).Column)).Value = OKarr()

Else

For Each rng In Selection

ReDim Preserve Tarr(0 To Selection.count - 1, 1)

Tarr(i, 0) = rng.Row

Tarr(i, 1) = rng.Column

i = i + 1

Next

For i = 0 To UBound(Tarr)

If Tarr(0, 0) = Tarr(i, 0) Then Tx = Tx + 1

If Tarr(0, 1) = Tarr(i, 1) Then Ty = Ty + 1

Next i

Debug.Print Tx & ":" & Ty

For Y = 0 To Ty

Tint = 0

For i = 0 To UBound(Tarr)

If Tarr(i, 0) <> "" And Tint = 0 Then

Tint = Tarr(i, 0)

Tstr = Tstr & ActiveSheet.Cells(Tarr(i, 0), Tarr(i, 1)).Value

Tarr(i, 0) = ""

Tarr(i, 1) = ""

X = X + 1

If X = Tx Then Exit For

ElseIf Tarr(i, 0) <> "" And Tint <> 0 Then

If Tarr(i, 0) = Tint Then

Tstr = Tstr & "," & ActiveSheet.Cells(Tarr(i, 0), Tarr(i, 1)).Value

Tarr(i, 0) = ""

Tarr(i, 1) = ""

X = X + 1

If X = Tx Then Exit For

End If

End If

Next i

If Y <> Ty Then Tstr = Tstr & ";"

Next Y

Debug.Print Tstr

ThisWorkbook.Sheets("账号管理").Range("G11").Value = Tstr

End If

End Sub

---

## THEDOOR.frm

Attribute VB_Name = "THEDOOR"

Attribute VB_Base = "0{C72CEB48-F64D-4973-B837-1F0898794DD1}{AE33D17E-125E-45B9-8CD8-0C3232DCB7C6}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = False

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = False

Option Base 1

Dim Get_Controls As New Collection

Public SmallWin As Boolean '用来缩放

Public NowPath As String '解决当前目录问题

Dim SheetOrder() As Worksheet

#If VBA7 Then

Private Declare PtrSafe Function GetSystemMetrics Lib "user32" (ByVal nIndex As Long) As Long

Const SM_CXSCREEN = 0 'Width of screen

Const SM_CYSCREEN = 1 'Height of screen

'用来打开文件

Private Declare PtrSafe Function ShellExecute Lib "shell32.dll" Alias "ShellExecuteA" _

(ByVal hwnd As Long, ByVal lpOperation As String, ByVal lpFile As String, _

ByVal lpParameters As String, ByVal lpDirectory As String, ByVal nShowCmd As Long) As Long

#Else

Private Declare Function GetSystemMetrics Lib "user32" (ByVal nIndex As Long) As Long

Const SM_CXSCREEN = 0 'Width of screen

Const SM_CYSCREEN = 1 'Height of screen

'用来打开文件

Private Declare Function ShellExecute Lib "shell32.dll" Alias "ShellExecuteA" _

(ByVal hwnd As Long, ByVal lpOperation As String, ByVal lpFile As String, _

ByVal lpParameters As String, ByVal lpDirectory As String, ByVal nShowCmd As Long) As Long

#End If

Private Sub CommandButton1_Click()

Sheets("账号管理").Range("G5") = ActiveSheet.Name

On Error GoTo CP:

If TextBox2.Value <> "" Then

Sheets(TextBox2.Value).Activate

End If

CP:

End Sub

Private Sub CommandButton180_Click()

Dim ws As Worksheet

Dim ws2 As Worksheet

Dim wb As Workbook

Dim filepath As String

Dim Filename As String

Dim sha As Worksheet

Dim AdjustName As String

Dim AdjustVersion As Long

Dim TargetShName As String '确定表号

Dim TargetSelect As String '确定被查单元格的值

Dim TargetStandarCore As String '通过表号确定标准代码

Dim TargetOldCore As String '通过标准代码锁定KM的四位代码

Dim lastRow As Long

Dim DataArrayA As Variant

Dim DataArrayB As Variant

Dim matchIndex As Variant

Dim Ti As Long

Set ws = ThisWorkbook.Sheets("账号管理")

filepath = ws.Range("G12").Value

Filename = Mid(filepath, InStrRev(filepath, "\") + 1)

If filepath = "" Then

Call BindingFsys

Else

If Dir(filepath) <> "" Then

TargetSelect = Selection.Value

If IsWorkbookOpen(filepath) Then

Set wb = Workbooks(Filename)

Else

Set wb = Workbooks.Open(filepath)

End If

'补全抽凭模块基础信息

If wb.Sheets("凭证抽查").Range("K8").Value = "ABC" And ThisWorkbook.Sheets("首页").Range("F7").Value <> "深圳市XXX有限公司" Then

With wb.Sheets("凭证抽查")

.Range("K8").Value = ThisWorkbook.Sheets("首页").Range("F7").Value

.Range("K9").Value = Year(ThisWorkbook.Sheets("首页").Range("H9").Value)

.Range("K10").Value = ThisWorkbook.Sheets("首页").Range("F13").Value

.Range("K11").Value = ThisWorkbook.Sheets("首页").Range("H13").Value

.Range("K12").Value = ThisWorkbook.Sheets("首页").Range("F15").Value

.Range("K13").Value = ThisWorkbook.Sheets("首页").Range("H15").Value

.Range("K14").Value = ThisWorkbook.Sheets("首页").Range("F11").Value

End With

End If

'————————————————

Application.Run "'" & wb.Name & "'!" & "CommandButton2_play"

If TargetSelect = "" Then

MsgBox "请选择一个有内容的单元格，建议为项目列中的科目名称！", , "【提示】"

Exit Sub

End If

'————————————————

If InStr("ABCD", Mid(ThisWorkbook.ActiveSheet.Name, 1, 1)) > 0 Then

TargetShName = ThisWorkbook.ActiveSheet.Name

Else

MsgBox "仅针对A/B/C/D审定类表单的项目单元格值进行关联查阅！", , "【提示】"

Exit Sub

End If

'————————————————

Set ws2 = ThisWorkbook.Sheets("KM")

lastRow = ws2.Cells(ws2.Rows.count, "H").End(xlUp).Row

DataArrayA = ws2.Range("H1:H" & lastRow).Value

matchIndex = Application.match(TargetShName, DataArrayA, 0)

If Not IsError(matchIndex) Then

TargetStandarCore = ws2.Cells(matchIndex, "H").Offset(0, 2).Value

Else

MsgBox "未在KM中找到该表单名字，可能KM中的内容受损，或其他异常！" & Chr(13) & "尝试在辅助系统中的序时账定表为您筛选“" & TargetSelect & "”这个科目名称！", , "【提示】"

Call ApplyFilterB(wb, TargetSelect)

Exit Sub

End If

'————————————————

lastRow = ws2.Cells(ws2.Rows.count, "A").End(xlUp).Row

If lastRow = 1 Then

MsgBox "该查阅功能比较支持有完整加工分配流程的底稿！在KM中发现无分配数据！" & Chr(13) & "尝试在辅助系统中的序时账定表为您筛选“" & TargetSelect & "”这个科目名称！", , "【提示】"

Call ApplyFilterB(wb, TargetSelect)

Exit Sub

End If

DataArrayB = ws2.Range("A1:A" & lastRow).Value

For Ti = LBound(DataArrayB) To UBound(DataArrayB)

If DataArrayB(Ti, 1) = TargetStandarCore Then

If ws2.Cells(Ti, "A").Offset(0, 2).Value = TargetSelect Then

TargetOldCore = Mid(ws2.Cells(Ti, "B").Value, 1, 4)

Exit For

End If

End If

Next Ti

If TargetOldCore = "" Then

MsgBox "并未在KM中找到所需匹配标准代码为：" & TargetStandarCore & "，" & "名称为：“" & TargetSelect & "”的项目内容；" & Chr(13) & "您所选择的项目单元格可能是经修改或自定义的内容，并非分配形成的！" & Chr(13) & "尝试在辅助系统中的序时账定表为您筛选“" & TargetSelect & "”这个科目名称！", , "【提示】"

Call ApplyFilterB(wb, TargetSelect)

Exit Sub

End If

'————————————————

For Each sha In wb.Worksheets

If sha.Name = "主页" Then

AdjustName = sha.Range("B5").Value

AdjustVersion = Val(Right(sha.Range("C22"), 8))

End If

Next

If AdjustName = "辅助系统介绍及应用" And AdjustVersion >= 20240315 Then

Application.Run "'" & wb.Name & "'!" & "CommandButton2_play"

Call ApplyFilterA(wb, TargetOldCore, TargetSelect)

Else

MsgBox "该文件未被识别为辅助系统文件！或辅助系统的版本早于20240315！", , "【提示】"

End If

Else

MsgBox "原绑定对象路径“" & filepath & "”未找到或已改名，需重新绑定！"

End If

End If

End Sub

Private Sub CommandButton181_Click()

Dim ws As Worksheet

Dim Filename As String

Dim filepath As String

Dim PdfPath As String

Set ws = ThisWorkbook.Sheets("账号管理")

filepath = ws.Range("G12").Value

Filename = Mid(filepath, InStrRev(filepath, "\") + 1)

If filepath = "" Then

Call BindingFsys

Else

If InStr("ABCD", Mid(ThisWorkbook.ActiveSheet.Name, 1, 1)) > 0 Then

TargetShName = ThisWorkbook.ActiveSheet.Name

Else

MsgBox "仅针对A/B/C/D审定类表单的项目单元格值进行关联查阅！", , "【提示】"

Exit Sub

End If

PdfPath = Left(filepath, InStrRev(filepath, "\") - 1) & "\04【凭证扫描件】\"

If Dir(filepath) <> "" Then

If Dir(PdfPath) <> "" Then

UserForm6.Show 0

Else

MsgBox "未发现路径“" & PdfPath & "”指定文件夹，该功能是对已按辅助系统的辅助模块和抽凭模块开展业务的后续支持！"

End If

Else

MsgBox "原绑定对象路径“" & filepath & "”未找到或已改名，需重新绑定！"

End If

End If

End Sub

Private Sub CommandButton182_Click()

Call BindingFsys

End Sub

Private Sub CommandButton44_Click()

If SmallWin = False Then

Me.Height = 40

SmallWin = True

End If

End Sub

Private Sub CommandButton45_Click()

On Error GoTo CP:

If TextBox3.Value <> "" Then

ThisWorkbook.Activate

Sheets(TextBox3.Value).Activate

End If

CP:

End Sub

Private Sub CommandButton46_Click()

Dim Tscount() As String

Dim Tx As Integer

Dim Ty As Integer

Dim sha As Worksheet

Tx = 0

Ty = 0

For Each sha In Worksheets

If sha.Visible = xlSheetVisible Then

Tx = Tx + 1

ReDim Preserve Tscount(1 To Tx)

Tscount(Tx) = sha.Name

If sha.Name = ActiveSheet.Name Then

Ty = Tx

End If

End If

Next

Ty = Ty - 10

If Ty < 0 Then

Sheets(Tscount(1)).Activate

Else

Sheets(Tscount(Ty)).Activate

End If

End Sub

Private Sub CommandButton47_Click()

Dim Tscount() As String

Dim Tx As Integer

Dim Ty As Integer

Dim sha As Worksheet

Tx = 0

Ty = 0

For Each sha In Worksheets

If sha.Visible = xlSheetVisible Then

Tx = Tx + 1

ReDim Preserve Tscount(1 To Tx)

Tscount(Tx) = sha.Name

If sha.Name = ActiveSheet.Name Then

Ty = Tx

End If

End If

Next

Ty = Ty + 10

If Ty > Tx Then

ThisWorkbook.Activate

Sheets(Tscount(Tx)).Activate

Else

ThisWorkbook.Activate

Sheets(Tscount(Ty)).Activate

End If

End Sub

Private Sub Label1_Page1_MouseMove(ByVal Button As Integer, ByVal Shift As Integer, ByVal X As Single, ByVal Y As Single)

If MultiPage1.Value <> 0 Then MultiPage1.Value = 0

If SmallWin = True Then

Me.Height = 322.5

SmallWin = False

End If

End Sub

Private Sub Label2_Page2_MouseMove(ByVal Button As Integer, ByVal Shift As Integer, ByVal X As Single, ByVal Y As Single)

If MultiPage1.Value <> 1 Then MultiPage1.Value = 1

If SmallWin = True Then

Me.Height = 322.5

SmallWin = False

End If

End Sub

Private Sub Label3_Page3_MouseMove(ByVal Button As Integer, ByVal Shift As Integer, ByVal X As Single, ByVal Y As Single)

If MultiPage1.Value <> 2 Then MultiPage1.Value = 2

If SmallWin = True Then

Me.Height = 322.5

SmallWin = False

End If

End Sub

Private Sub Label4_Page4_MouseMove(ByVal Button As Integer, ByVal Shift As Integer, ByVal X As Single, ByVal Y As Single)

If MultiPage1.Value <> 3 Then MultiPage1.Value = 3

If SmallWin = True Then

Me.Height = 322.5

SmallWin = False

End If

End Sub

Private Sub Label5_Page5_MouseMove(ByVal Button As Integer, ByVal Shift As Integer, ByVal X As Single, ByVal Y As Single)

If MultiPage1.Value <> 4 Then MultiPage1.Value = 4

If SmallWin = True Then

Me.Height = 322.5

SmallWin = False

End If

End Sub

Private Sub MultiPage1_Change()

If MultiPage1.Value = 4 Then

' 清空ListBox1

ListBox1.Clear

' 获取当前工作簿所在目录的路径

Dim folderPath As String

folderPath = ThisWorkbook.Path

NowPath = ThisWorkbook.Path

' 使用FileSystemObject列出目录中的文件和子文件夹

Dim FSO As Object

Set FSO = CreateObject("Scripting.FileSystemObject")

Dim Folder As Object

Set Folder = FSO.GetFolder(folderPath)

' 遍历文件夹中的子文件夹

Dim subfolder As Object

For Each subfolder In Folder.Subfolders

' 检查子文件夹是否为隐藏的

If (subfolder.Attributes And 2) = 0 Then ' 2 表示隐藏文件夹

ListBox1.AddItem "■" & subfolder.Name

End If

Next subfolder

' 遍历文件夹中的文件

Dim File As Object

For Each File In Folder.Files

' 检查文件是否为隐藏的

If (File.Attributes And 2) = 0 Then ' 2 表示隐藏文件

ListBox1.AddItem "●" & File.Name

End If

Next File

' 释放对象

Set FSO = Nothing

Set Folder = Nothing

Set subfolder = Nothing

Set File = Nothing

Else

' 清空ListBox1

ListBox1.Clear

End If

End Sub

Private Sub ListBox1_DblClick(ByVal Cancel As MSForms.ReturnBoolean)

' 处理双击ListBox1中的项

HandleSelectedItem

End Sub

Private Sub ListBox1_KeyDown(ByVal KeyCode As MSForms.ReturnInteger, ByVal Shift As Integer)

' 处理回车键按下事件

If KeyCode = 13 Then

HandleSelectedItem

End If

End Sub

Private Sub HandleSelectedItem()

' 处理双击ListBox1中的项

Dim selectedItem As String

selectedItem = ListBox1.Value

If Left(selectedItem, 1) = "●" Then

' 如果双击的是文件，则打开文件

Dim filepath As String

filepath = NowPath & "\" & Mid(selectedItem, 2, 99)

' 使用ShellExecute函数打开文件

ShellExecute 0, "open", filepath, vbNullString, vbNullString, vbNormalFocus

ElseIf Left(selectedItem, 1) = "■" Then

' 如果双击的是文件夹，则展开文件夹

Dim folderPath As String

folderPath = NowPath & "\" & Mid(selectedItem, 2, 99)

NowPath = folderPath

' 刷新ListBox1

RefreshListBox folderPath

ElseIf Left(selectedItem, 1) = "▲" Then

Dim lastIndex As Integer

lastIndex = InStrRev(NowPath, "\")

If lastIndex > 0 Then

NowPath = Left(NowPath, lastIndex - 1)

RefreshListBox NowPath

End If

End If

End Sub

' 刷新ListBox1的内容

Private Sub RefreshListBox(ByVal folderPath As String)

ListBox1.Clear

' 添加返回上级目录的项

If ThisWorkbook.Path <> NowPath Then

ListBox1.AddItem "▲返回上级目录"

End If

' 使用FileSystemObject列出目录中的文件和子文件夹

Dim FSO As Object

Set FSO = CreateObject("Scripting.FileSystemObject")

Dim Folder As Object

Set Folder = FSO.GetFolder(folderPath)

' 遍历文件夹中的子文件夹

Dim subfolder As Object

For Each subfolder In Folder.Subfolders

If (subfolder.Attributes And 2) = 0 Then ' 2 表示隐藏文件夹

ListBox1.AddItem "■" & subfolder.Name

End If

Next subfolder

' 遍历文件夹中的文件

Dim File As Object

For Each File In Folder.Files

If (File.Attributes And 2) = 0 Then ' 2 表示隐藏文件

ListBox1.AddItem "●" & File.Name

End If

Next File

' 释放对象

Set FSO = Nothing

Set Folder = Nothing

Set subfolder = Nothing

Set File = Nothing

End Sub

Private Sub ToggleButton1_Click()

Dim ws As Worksheet

Dim cellValue As String

Dim lastRow As Long

Dim DataArray() As Variant

Dim DataArrayA() As String

Dim i As Long

Dim j As Long

' 获取当前激活的工作表

Set ws = Sheets("账号管理")

' 获取P列的最后一行

lastRow = ws.Cells(ws.Rows.count, "P").End(xlUp).Row

' 将P2至P列最后一行的数据存入数组

DataArray = ws.Range("P2:P" & lastRow).Value

' 遍历数组

For i = 1 To UBound(DataArray)

Erase DataArrayA

If InStr(DataArray(i, 1), "|") > 0 Then

DataArrayA = Split(DataArray(i, 1), "|")

Else

ReDim DataArrayA(1 To 1)

DataArrayA(1) = DataArray(i, 1)

End If

For j = LBound(DataArrayA) To UBound(DataArrayA)

cellValue = DataArrayA(j)

' 检查是否与当前激活的工作表同名

If cellValue = ActiveSheet.Name Then

UserForm4.Show 0

ToggleButton1.BackColor = RGB(0, 255, 0)

Exit Sub ' 如果找到匹配，退出循环

End If

Next j

Next i

ToggleButton1.Value = 0

End Sub

Private Sub TZ_Click()

Sheets("账号管理").Range("G5") = ActiveSheet.Name

On Error GoTo CP:

If TextBox1.Value <> "" Then

ThisWorkbook.Activate

Sheets(TextBox1.Value).Activate

End If

CP:

End Sub

Sub Get_System_Metrics(ByRef XVal As Long, ByRef YVal As Long)

YVal = GetSystemMetrics(SM_CYSCREEN)

XVal = GetSystemMetrics(SM_CXSCREEN)

End Sub

Private Sub UserForm_Initialize()

Dim XVal As Long

Dim YVal As Long

SmallWin = False

Get_System_Metrics XVal, YVal

With Me

.StartUpPosition = 0

.Left = (ActiveWindow.Width - .Width) * 95 / 100

.Top = (ActiveWindow.Height / 2 + .Top / 2) * 8 / 10

End With

Dim My_Control As Button_Class

Dim T_Control As Control

Dim T_x As Integer

T_x = 1

For Each T_Control In Me.Controls '//遍历控件

If TypeName(T_Control) = "CommandButton" Then '//如果是按钮

'T_Control.Caption = "按钮" & x '//设置显示文本

If Mid(T_Control.Caption, 1, 1) <> "·" Then

T_x = T_x + 1

Set My_Control = New Button_Class '//声明类模块，见：类模块

Set My_Control.Cmd = T_Control '//将类模块内的事件赋予此控件

Get_Controls.Add My_Control '//将此控件添加到对象集合

End If

End If

Next

'记录全工作簿变量

Erase SheetOrder

Dim ws As Worksheet

Dim i As Integer

Dim p As Integer

i = 0

p = 0

ReDim SheetOrder(1 To ThisWorkbook.Sheets.count)

For Each ws In ThisWorkbook.Sheets

If ws.Visible = xlSheetVisible Then

i = i + 1

Set SheetOrder(i) = ws

If ws.Name = ActiveSheet.Name Then p = i

End If

Next ws

ScrollBar1.Max = i

ScrollBar1.Value = p

'初始化政策按钮的颜色

Dim lastRow As Long

lastRow = Sheets("账号管理").Cells(Sheets("账号管理").Rows.count, "P").End(xlUp).Row

If Application.WorksheetFunction.CountIf(Sheets("账号管理").Range("P2:P" & lastRow), "*" & ActiveSheet.Name & "*") > 0 Then

Me.ToggleButton1.BackColor = RGB(0, 255, 0)

Else

Me.ToggleButton1.BackColor = RGB(255, 0, 0)

End If

'初始化按钮的注释

Dim T_i As Integer

Dim T_j As Integer

Dim T_Str As String

Dim T_t As Long

' 遍历 MultiPage 的页面

For T_i = 0 To MultiPage1.Pages.count - 1

' 在每个页面上遍历控件

For T_j = 0 To MultiPage1.Pages(T_i).Controls.count - 1

' 检查是否是 CommandButton 控件

If TypeName(MultiPage1.Pages(T_i).Controls(T_j)) = "CommandButton" Then

' 处理 CommandButton，可以在这里执行你想要的操作

T_Str = MultiPage1.Pages(T_i).Controls(T_j).Caption

For T_t = 3 To Sheets("账号管理").Range("I65536").End(xlUp).Row

If T_Str = Sheets("账号管理").Cells(T_t, "I").Value Then

MultiPage1.Pages(T_i).Controls(T_j).ControlTipText = Sheets("账号管理").Cells(T_t, "J").Value

Exit For

End If

Next T_t

End If

Next T_j

Next T_i

End Sub

Private Sub UserForm_MouseMove(ByVal Button As Integer, ByVal Shift As Integer, ByVal X As Single, ByVal Y As Single)

If SmallWin = True Then

Me.Height = 322.5

SmallWin = False

End If

End Sub

Private Sub ScrollBar1_Scroll() '拖动过程生效

Dim targetIndex As Integer

' 获取目标工作表的索引，基于滚动条的值

targetIndex = Round(ScrollBar1.Value)

'MsgBox ScrollBar1.Max

' 检查索引是否有效

If targetIndex >= 1 And targetIndex <= UBound(SheetOrder) Then

' 激活目标工作表

SheetOrder(targetIndex).Activate

End If

End Sub

Private Sub ScrollBar1_Change() '点击拖拉到位才生效

Dim targetIndex As Integer

' 获取目标工作表的索引，基于滚动条的值

targetIndex = Round(ScrollBar1.Value)

'MsgBox ScrollBar1.Max

' 检查索引是否有效

If targetIndex >= 1 And targetIndex <= UBound(SheetOrder) Then

' 激活目标工作表

SheetOrder(targetIndex).Activate

End If

End Sub

---

## TestModel.bas

Attribute VB_Name = "TestModel"

Sub test1()

Dim St As Style

Dim Tx As Integer

Tx = 1

For Each St In ThisWorkbook.Styles

If Not St.BuiltIn Then

Tx = Tx + 1

Workbooks("格式TEST").Sheets("Sheet1").Range("A" & Tx).Value = St

End If

Next

End Sub

Sub test2()

Dim sha As Worksheet

Dim rng As Range

Dim Tx As Long

Application.ScreenUpdating = False

Tx = 1

For Each sha In Worksheets

For Each rng In sha.UsedRange

If Not rng.Comment Is Nothing Then

Tx = Tx + 1

Workbooks("格式TEST").Sheets("Sheet1").Range("C" & Tx).Value = sha.Name

Workbooks("格式TEST").Sheets("Sheet1").Range("D" & Tx).Value = rng.Address

Workbooks("格式TEST").Sheets("Sheet1").Range("E" & Tx).Value = rng.Comment.Text

End If

Next

Next

Application.ScreenUpdating = True

End Sub

Sub test3()

Dim St As Style

Dim Tx As Integer

On Error Resume Next

Tx = 1

For Each St In ThisWorkbook.Styles

If Not St.BuiltIn Then

St.Delete

End If

Next

End Sub

Sub test4()

Dim sha As Worksheet

Dim rng As Range

Dim Tx As Long

Tx = 1

For Each sha In ThisWorkbook.Worksheets

For Each rng In sha.UsedRange

If rng.formula <> "" Or rng.Interior.ColorIndex = 35 Then

Tx = Tx + 1

Workbooks("格式TEST").Sheets("Sheet1").Range("C" & Tx).Value = sha.Name

Workbooks("格式TEST").Sheets("Sheet1").Range("D" & Tx).Value = rng.Address

Workbooks("格式TEST").Sheets("Sheet1").Range("E" & Tx).Value = rng.NumberFormat

End If

Next

Next

End Sub

Sub test5()

MsgBox Range("B11").Interior.ColorIndex

End Sub

Sub test6()

For Each sha In Worksheets

If sha.Visible = True Then

With sha.PageSetup

.Zoom = False

.FitToPagesWide = 1

.FitToPagesTall = False

End With

End If

Next

End Sub

Sub test7()

Dim sha As Worksheet

Dim rng As Range

Dim Tx As Long

Application.ScreenUpdating = False

For Each sha In Worksheets

For Each rng In sha.UsedRange

If Not rng.Comment Is Nothing Then

rng.Comment.Text Text:=Replace(rng.Comment.Text, "AlvinStock", "备注")

End If

Next

Next

Application.ScreenUpdating = True

End Sub

Sub test8()

MsgBox Mid(Selection.Address(0, 0), 1, InStr(1, Selection.Address(0, 0), ":", vbTextCompare) - 1)

End Sub

Sub test9()

Call GetJpg

End Sub

Sub test10()

Selection.Name = "SetPicture"

End Sub

Sub test11()

Sheets("首页").Shapes.Range("SetPicture").Fill.Visible = False

End Sub

Sub test12()

MsgBox Sheets("Z4").UsedRange.Address

End Sub

Sub test13()

MsgBox Sheets("首页").CheckBox_Login.Value

End Sub

Sub test14()

'If Environ("username") <> "Alvin" Then Sheets("X9").Visible = 2

End Sub

Sub test15()

MsgBox UserForm1.Label5.Caption

End Sub

Sub test16()

If Sheets("首页").Unprotect = False Then Sheets("首页").Unprotect

Sheets("首页").Range("L2").Value = "2025X04A"

End Sub

Sub test17()

Dim Tscount() As String

TheDoorV2.Show 0

For Each sha In Worksheets

If sha.Visible = xlSheetVisible Then

Tx = Tx + 1

ReDim Preserve Tscount(1 To Tx)

Tscount(Tx) = sha.Name

If sha.Name = ActiveSheet.Name Then

Ty = Tx

End If

End If

Next

TheDoorV2.ListBox1.List = Tscount()

End Sub

Sub test18()

MsgBox Sheets("索引").Cells.Find("G", LookAt:=xlWhole).Row

End Sub

Sub test19()

Sheets("索引").Range("A3:A4").Value = "□"

End Sub

Sub test20()

For Each rng In Sheets("索引").Range("L93:L97")

If rng.Value <> "" Then

Sheets("索引").Hyperlinks.Add Anchor:=rng, Address:="", SubAddress:= _

"'" & rng.Offset(0, -1).Value & "'!A6", TextToDisplay:=rng.Value

End If

Next

End Sub

Sub test21()

Tx = 1

For Each sha In ThisWorkbook.Worksheets

If Mid(sha.Name, 1, 1) = "A" Or Mid(sha.Name, 1, 1) = "B" Or Mid(sha.Name, 1, 1) = "C" Or Mid(sha.Name, 1, 1) = "D" Or Mid(sha.Name, 1, 1) = "H" Then

Sheets("XXX").Range("A" & Tx) = sha.Name

Sheets("XXX").Range("B" & Tx) = sha.Range("A6").Value

Tx = Tx + 1

End If

Next

End Sub

Sub sdfa()

MsgBox Selection.Columns.count

End Sub

Sub aaawww()

Set rng = Sheets("KM").Cells(30, 1)

MsgBox rng.Resize(1, 2).Address

Set Rng2 = rng.Resize(1, 2)

MsgBox Rng2.Resize(2).Address

End Sub

---

## TheDoorV2.frm

Attribute VB_Name = "TheDoorV2"

Attribute VB_Base = "0{545A28C7-BED5-43B7-9F12-3985E6B0A1E7}{26B4C1FE-BD52-45D5-97EE-BD7E33041E5A}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = False

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = False

Option Base 1

#If VBA7 Then

Private Declare PtrSafe Function GetSystemMetrics Lib "user32" (ByVal nIndex As Long) As Long

Const SM_CXSCREEN = 0 'Width of screen

Const SM_CYSCREEN = 1 'Height of screen

#Else

Private Declare Function GetSystemMetrics Lib "user32" (ByVal nIndex As Long) As Long

Const SM_CXSCREEN = 0 'Width of screen

Const SM_CYSCREEN = 1 'Height of screen

#End If

Sub Get_System_Metrics(ByRef XVal As Long, ByRef YVal As Long)

YVal = GetSystemMetrics(SM_CYSCREEN)

XVal = GetSystemMetrics(SM_CXSCREEN)

End Sub

Sub ReNewListBox3(Tstr As String)

If ListBox3.ListCount - 1 > 3 Then

ListBox3.RemoveItem (ListBox3.ListCount - 1)

ListBox3.AddItem Tstr, 0

Else

For i = 0 To ListBox3.ListCount - 1

If ListBox3.List(i) = Tstr Then Exit Sub

Next

ListBox3.AddItem Tstr, 0

End If

End Sub

Private Sub ListBox1_Click()

For i = 0 To ListBox1.ListCount - 1

If ListBox1.Selected(i) Then

If InStr(ListBox1.List(i), "·") > 0 Then

Sheets(Mid(ListBox1.List(i), 1, InStr(ListBox1.List(i), "·") - 1)).Activate

ReNewListBox3 (ListBox1.List(i))

Else

Sheets(ListBox1.List(i)).Activate

ReNewListBox3 (ListBox1.List(i))

End If

Exit For

End If

Next

End Sub

Private Sub ListBox1_DblClick(ByVal Cancel As MSForms.ReturnBoolean)

For i = 0 To ListBox1.ListCount - 1

If ListBox1.Selected(i) Then

ListBox2.AddItem ListBox1.List(i)

Exit For

End If

Next

End Sub

Private Sub ListBox2_Click()

For i = 0 To ListBox2.ListCount - 1

If ListBox2.Selected(i) Then

If InStr(ListBox2.List(i), "·") > 0 Then

Sheets(Mid(ListBox2.List(i), 1, InStr(ListBox2.List(i), "·") - 1)).Activate

Else

Sheets(ListBox2.List(i)).Activate

End If

Exit For

End If

Next

End Sub

Private Sub ListBox2_DblClick(ByVal Cancel As MSForms.ReturnBoolean)

For i = 0 To ListBox2.ListCount - 1

If ListBox2.Selected(i) Then

ListBox2.RemoveItem i

Exit For

End If

Next

End Sub

Private Sub ListBox3_Click()

For i = 0 To ListBox3.ListCount - 1

If ListBox3.Selected(i) Then

If InStr(ListBox3.List(i), "·") > 0 Then

Sheets(Mid(ListBox3.List(i), 1, InStr(ListBox3.List(i), "·") - 1)).Activate

Else

Sheets(ListBox3.List(i)).Activate

End If

Exit For

End If

Next

End Sub

Private Sub ListBox4_Click()

For i = 0 To ListBox4.ListCount - 1

If ListBox4.Selected(i) Then

Sheets(ListBox4.List(i)).Activate

Exit For

End If

Next

End Sub

Private Sub ListBox4_DblClick(ByVal Cancel As MSForms.ReturnBoolean)

For i = 0 To ListBox4.ListCount - 1

If ListBox4.Selected(i) Then

Sheets(ListBox4.List(i)).Activate

Exit For

End If

Next

End Sub

Private Sub UserForm_Initialize()

Dim XVal As Long

Dim YVal As Long

Dim Tscount() As String

Dim Yscount() As String

Dim Tx As Integer

Dim Ty As Integer

Dim rng As Range

Get_System_Metrics XVal, YVal

With Me

.StartUpPosition = 0

.Left = (ActiveWindow.Width - .Width) * 95 / 100

.Top = (ActiveWindow.Height / 2 + .Top / 2) * 8 / 10

End With

Tx = 0

For Each rng In ThisWorkbook.Sheets("账号管理").Range("I3:I" & ThisWorkbook.Sheets("账号管理").Range("I65536").End(xlUp).Row)

If Sheets(rng.Value).Visible = xlSheetVisible Then

Tx = Tx + 1

ReDim Preserve Tscount(1 To Tx)

If rng.Offset(0, 1).Value <> "" Then

Tscount(Tx) = rng.Value & "·" & rng.Offset(0, 1).Value

Else

Tscount(Tx) = rng.Value

End If

End If

Next

TheDoorV2.ListBox1.List = Tscount()

For Ty = 1 To Tx

If InStr(Tscount(Ty), "·") > 0 Then

If ActiveSheet.Name = Mid(Tscount(Ty), 1, InStr(Tscount(Ty), "·") - 1) Then

ListBox1.Selected(Ty - 1) = True

Exit For

End If

Else

If ActiveSheet.Name = Tscount(Ty) Then

ListBox1.Selected(Ty - 1) = True

Exit For

End If

End If

Next

Tx = 0

For Each rng In ThisWorkbook.Sheets("账号管理").Range("L3:L" & ThisWorkbook.Sheets("账号管理").Range("L65536").End(xlUp).Row)

If Sheets(rng.Value).Visible = xlSheetVisible Then

Tx = Tx + 1

ReDim Preserve Yscount(1 To Tx)

Yscount(Tx) = rng.Value

End If

Next

TheDoorV2.ListBox4.List = Yscount()

End Sub

---

## ThisWorkbook.cls

Attribute VB_Name = "ThisWorkbook"

Attribute VB_Base = "0{00020819-0000-0000-C000-000000000046}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = True

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = True

Option Base 1

Private Sub Workbook_BeforeClose(Cancel As Boolean)

Sheets("首页").Activate

If Sheets("首页").Unprotect = False Then Sheets("首页").Unprotect

Sheets("首页").Range("B:O").EntireColumn.Hidden = True

End Sub

Private Sub Workbook_BeforeSave(ByVal SaveAsUI As Boolean, Cancel As Boolean)

'If Sheets("首页").Range("F11") = "" Then

'Sheets("首页").Range("B:O").EntireColumn.Hidden = True

'End If

End Sub

Private Sub Workbook_Open()

If Sheets("账号管理").Range("G9").Value = False Then

Application.DisplayFullScreen = True

ActiveWindow.DisplayHeadings = False

Application.DisplayFormulaBar = False

Sheets("首页").Select

If Sheets("首页").Range("F11") = "" Then

UserForm1.Show 0

UserForm1.Label5.Caption = "版本：" & ThisWorkbook.Sheets("首页").Range("L2").Value

Else

'Sheets("账号管理").Range("G4").NumberFormatLocal = "@"

UserForm1.TextBox1 = Sheets("账号管理").Range("G3")

UserForm1.TextBox2 = Mid(Sheets("账号管理").Range("G4"), 2, 99)

UserForm1.Show 0

UserForm1.Label5.Caption = "版本：" & ThisWorkbook.Sheets("首页").Range("L2").Value

Sheets("首页").Protect DrawingObjects:=True, Contents:=True, Scenarios:=True

Sheets("首页").EnableSelection = xlUnlockedCells

Application.WindowState = xlMaximized

If Application.DisplayFormulaBar = False Then Application.DisplayFormulaBar = True

End If

ElseIf Sheets("账号管理").Range("G9").Value = True Then

Call GetJpg '本次审计合规+禁用联网+全库优化：2026-03-03 01:32:46 (CST) 星期二

'2023-1-28修正首页点击了不显示登录框后，推送信息不执行问题；

With ThisWorkbook

.Sheets("首页").Unprotect

.Sheets("首页").Range("B:O").EntireColumn.Hidden = False

.Sheets("首页").Range("X:AC").EntireColumn.Hidden = True

.Sheets("首页").Protect DrawingObjects:=True, Contents:=True, Scenarios:=True

.Sheets("首页").EnableSelection = xlUnlockedCells

End With

'If Environ("username") = "Alvin" Then Sheets("X9").Visible = -1

End If

End Sub

Private Sub Workbook_SheetActivate(ByVal Sh As Object)

Dim lastRow As Long

On Error Resume Next

Sheets("账号管理").Range("G7") = Sheets("账号管理").Range("G6")

Sheets("账号管理").Range("G6") = Sh.Name

THEDOOR.TextBox1 = Sheets("账号管理").Range("G7").Value

THEDOOR.TextBox3 = Sheets("账号管理").Range("G8").Value ' 2018年12月28日新增用于引用跳转记录

'增加可阅读的政策引用功能，判断某表是否带有政策支持

If THEDOOR.Visible = True Then

lastRow = Sheets("账号管理").Cells(Sheets("账号管理").Rows.count, "P").End(xlUp).Row

If Application.WorksheetFunction.CountIf(Sheets("账号管理").Range("P2:P" & lastRow), "*" & Sh.Name & "*") > 0 Then

THEDOOR.ToggleButton1.BackColor = RGB(0, 255, 0)

Else

THEDOOR.ToggleButton1.BackColor = RGB(255, 0, 0)

End If

'联动滚动条至当前表格位置,重复运行逻辑太多次，暂不启用

' Dim Tx As Integer

' For Tx = 1 To UBound(SheetOrder)

' If SheetOrder(Tx).Name = ActiveSheet.Name Then THEDOOR.ScrollBar1.Value = Tx

' Next Tx

End If

' With TheDoorV2

' If TheDoorV2.Visible = True Then

' For Ti = 0 To .ListBox1.ListCount - 1

' If InStr(.ListBox1.List(Ti), "·") > 0 Then

' If Sh.Name = Mid(.ListBox1.List(Ti), 1, InStr(.ListBox1.List(Ti), "·") - 1) Then

' .ListBox1.Selected(Ti) = True

' Exit For

' End If

' Else

' If Sh.Name = .ListBox1.List(Ti) Then

' .ListBox1.Selected(Ti) = True

' Exit For

' End If

' End If

' Next

' End If

' End With

End Sub

---

## Unknow.bas

Attribute VB_Name = "Unknow"

Sub teeess()

Dim Arr8

Dim Arr9()

Dim AI As Long

Dim BI As Long

Dim Rng1 As Range

Dim Rng2 As Range

Dim RNG3 As Range

Arr9 = Array("H1", "H1-1", "H1-1-1", "H1-2", "H1-3", "H1-4", "H1-5", "H1-6", "H1-7", "H1-8", "H1-9", "H1-10", "H1-11", "H1-12", "H1-13", "H1-14")

BI = 0

Set Rng1 = Sheets("索引").Range("C62:C92") ',G62:G92,K62:K82

Set Rng2 = Sheets("索引").Range("G62:G92")

Set RNG3 = Sheets("索引").Range("K62:K82")

ReDim Arr8(1 To Rng1.count + Rng2.count + RNG3.count)

For AI = 1 To Rng1.count

Arr8(AI) = Rng1(AI)

Next

For AI = Rng1.count + 1 To (Rng1.count + Rng2.count)

BI = BI + 1

Arr8(AI) = Rng2(BI)

Next

BI = 0

For AI = Rng1.count + Rng2.count + 1 To (Rng1.count + Rng2.count + RNG3.count)

BI = BI + 1

Arr8(AI) = RNG3(BI)

Next

End Sub

Sub safsdfcccc()

Dim rng As Range

For Each rng In Sheets("F1").Range("A7:A116")

If Mid(rng.Offset(0, 2).formula, 1, 4) = "='Z9" Then

For Each Rng2 In Sheets("Z9").Range("A9:A129")

If rng.Value = Rng2.Value Then

rng.Offset(0, 2).formula = "='" & Rng2.Worksheet.Name & "'!" & Rng2.Offset(0, 5).Address(0, 0)

rng.Offset(0, 3).formula = "='" & Rng2.Worksheet.Name & "'!" & Rng2.Offset(0, 1).Address(0, 0)

End If

Next

End If

Next

End Sub

Sub safsdfccccuu()

Dim rng As Range

For Each rng In Sheets("F4").Range("I4:I926")

If Mid(rng.formula, 1, 4) = "='Z9" Then

rng.formula = rng.formula & "-" & Sheets("F4").Cells(rng.Row, "B").Address(0, 0)

rng.Offset(0, 1).formula = rng.Offset(0, 1).formula & "-" & Sheets("F4").Cells(rng.Row, "D").Address(0, 0)

End If

Next

End Sub

Sub asxcvxzvzvx()

For Each rng In Sheets("F4").Range("K7:K926")

If rng.Value <> "" Then

For Each Rng2 In Sheets("Z9").Range("A9:A129")

If rng.Value = Rng2.Value Then

rng.Offset(0, -2).formula = "='" & Rng2.Worksheet.Name & "'!" & Rng2.Offset(0, 5).Address(0, 0)

rng.Offset(0, -1).formula = "='" & Rng2.Worksheet.Name & "'!" & Rng2.Offset(0, 1).Address(0, 0)

End If

Next

End If

Next

End Sub

Sub GetCellWidth()

Dim cellWidth As Double

Dim textWidth As Double

' 获取A1单元格的列宽

cellWidth = Columns("A").ColumnWidth

Debug.Print "列宽：" & cellWidth

' 获取A1单元格中文本的宽度（以字符为单位）

textWidth = Columns("A").Characters(1, Cells(1, 1).Value).Width

Debug.Print "文本宽度：" & textWidth

End Sub

---

## UserForm1.frm

Attribute VB_Name = "UserForm1"

Attribute VB_Base = "0{35FCF615-0EAB-4F00-968D-547E86FB9E5B}{E9B1546F-78CC-45EF-AC1F-4333F58B7F92}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = False

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = False

Option Base 1

#If VBA7 Then

Private Declare PtrSafe Function GetSystemMetrics Lib "user32" (ByVal nIndex As Long) As Long

Const SM_CXSCREEN = 0 'Width of screen

Const SM_CYSCREEN = 1 'Height of screen

#Else

Private Declare Function GetSystemMetrics Lib "user32" (ByVal nIndex As Long) As Long

Const SM_CXSCREEN = 0 'Width of screen

Const SM_CYSCREEN = 1 'Height of screen

#End If

Private Sub CommandButton1_Click()

Dim Sh()

Dim SHx As Integer

Dim Lx As Double

Dim Sx As Integer

Dim Tx As Integer '用于遍历自用底稿的特殊表

Randomize '随机因子

Lx = 0

With ThisWorkbook '2019.1.3新增用于，个别电脑多开EXCEL文件，会因工作簿对象丢失而无法执行

If TextBox1 <> "" And TextBox2 <> "" Then '一层结构

.Sheets("首页").Unprotect '修正因为操作顺序，导致无法读取事务所名

.Sheets("首页").Range("X:AC").EntireColumn.Hidden = False

Set rng = .Sheets("账号管理").Range("D:D").Find(TextBox1, LookAt:=xlWhole)

If Not rng Is Nothing Then '二层结构

If str(.Sheets("账号管理").Range("D:D").Find(TextBox1, LookAt:=xlWhole).Offset(0, -1).Value) = str(Mid(TextBox2.Value, 1, 99)) Then '三层结构

If TextBox1.Value <> "维护者" Then '嵌入管理账号结构

If .Sheets("账号管理").Range("G3").Value = "" Then

For Each sha In .Worksheets

If sha.Name <> "首页" And sha.Name <> " " And sha.Name <> "TYDG" And sha.Name <> "JCB" And sha.Name <> "账号管理" And sha.Name <> "Temp" Then

.Sheets(sha.Name).Visible = -1

Lx = Lx + 1

UserForm1.Label11 = "首次登陆配置：" & Format(Lx / .Worksheets.count, "0%")

If Lx Mod 24 = 0 Then

UserForm1.Repaint

DoEvents

End If

End If

Next

End If

.Sheets("账号管理").Range("G3") = TextBox1.Value

.Sheets("首页").Range("F11") = TextBox1.Value

If .Sheets("账号管理").Range("G4") = "" Then .Sheets("账号管理").Range("G4") = "@" & TextBox2.Value

UserForm1.Label11 = "首次登陆配置：100%"

UserForm1.Repaint

MsgBox "登陆成功！您可以保存该文件作为底稿模板使用！" & Chr(13) & "本操作系统供会员参考使用，谢谢！", , "无锡东林事务所【温馨提示】"

Unload Me

.Sheets("首页").Unprotect

.Sheets("首页").Range("B:O").EntireColumn.Hidden = False

.Sheets("首页").Range("X:AC").EntireColumn.Hidden = True

.Sheets("首页").Protect DrawingObjects:=True, Contents:=True, Scenarios:=True

.Sheets("首页").EnableSelection = xlUnlockedCells

Application.DisplayFullScreen = False

Call GetJpg

'ActiveWindow.DisplayHeadings = True

'Application.DisplayFormulaBar = True

Else '管理账号结构

.Sheets("账号管理").Visible = -1

.Sheets("首页").Visible = 0

MsgBox "登陆账号管理界面成功！" & Chr(13) & "请慎重使用该页面，切勿造成编辑错误！", , "【管理员】"

Unload Me

End If

Else '三层结构

MsgBox "事务所名称与事务所团体会员号不吻合！登陆失败！", , "【提示】"

End If

Else '二层结构

MsgBox "事务所名称不在深圳市税协会员名单上！登陆失败！", , "【提示】"

End If

Else '一层结构

MsgBox "请输入税务师事务所名称及团体会员号！", , "【提示】"

End If

End With

End Sub

Private Sub CommandButton2_Click()

Unload Me

Application.DisplayFullScreen = False

ActiveWindow.DisplayHeadings = True

Application.DisplayFormulaBar = True

Application.Quit

ThisWorkbook.Close False

End Sub

Private Sub Label1_Click()

End Sub

Private Sub UserForm_Initialize()

Dim XVal As Long

Dim YVal As Long

Dim arr

Get_System_Metrics XVal, YVal

With Me

.Top = -1

.Left = -5

.Height = XVal + 5 'Application.UsableHeight

.Width = ActiveWindow.Width + 100 'Application.UsableWidth

End With

Me.Frame1.Left = (ActiveWindow.Width - Me.Frame1.Width) / 2 'ActiveWindow.Width

Me.Frame1.Top = (ActiveWindow.Height - Me.Frame1.Height) / 2 'ActiveWindow.Height

Me.Label1.Left = (ActiveWindow.Width - Me.Label1.Width) / 2

Me.Label1.Top = Me.Frame1.Top - 30

'下面是模糊匹配的代码

TextBox1.SetFocus

ComboBox1.ControlTipText = "1" '1才下拉，0不下拉，2TEXTBOX不变动

arr = Sheets("账号管理").Range("D3:D" & Sheets("账号管理").Range("D65536").End(xlUp).Row)

ComboBox1.List = arr

End Sub

Sub Get_System_Metrics(ByRef XVal As Long, ByRef YVal As Long)

YVal = GetSystemMetrics(SM_CYSCREEN)

XVal = GetSystemMetrics(SM_CXSCREEN)

End Sub

'下列是模糊匹配的代码

Private Sub ComboBox1_Click() '点击下拉列表项写到文本框

ComboBox1.ControlTipText = "2"

TextBox1 = ComboBox1.Value

ComboBox1.ControlTipText = "0"

End Sub

Private Sub ComboBox1_DropButtonClick() '下拉按钮点击优先于MOUSEUP,如果点下拉就不激活MUOUSEUP事件

ComboBox1.ControlTipText = "0"

End Sub

Private Sub ComboBox1_KeyDown(ByVal KeyCode As MSForms.ReturnInteger, ByVal Shift As Integer)

If KeyCode <> 40 And KeyCode <> 38 And KeyCode <> 13 Then '除回车,上下键外,按让一键都激活文本框,便于输入数据

TextBox1.SetFocus

End If

End Sub

Private Sub ComboBox1_MouseUp(ByVal Button As Integer, ByVal Shift As Integer, ByVal X As Single, ByVal Y As Single)

If ComboBox1.ControlTipText <> "0" Then TextBox1.SetFocus '鼠标点击后激活文本框,这样才能在文本框录入数据

ComboBox1.ControlTipText = "1"

End Sub

Private Sub TextBox1_Change()

If ComboBox1.ControlTipText <> "2" Then '2表示选择了下拉列表项，不触发文本框变动

Dim d

ww = TextBox1

arr = Sheets("账号管理").Range("D3:D" & Sheets("账号管理").Range("D65536").End(xlUp).Row)

Set d = CreateObject("Scripting.Dictionary")

For i = 1 To UBound(arr)

If (InStr(1, arr(i, 1), ww, 1) > 0 Or InStr(1, pinyin(arr(i, 1)), ww, 1) > 0) Then d(arr(i, 1)) = ""

Next

ComboBox1.SetFocus '必须让COMBOBOX先获得焦点

ComboBox1.Clear

ComboBox1.List = d.keys

ComboBox1.DropDown

TextBox1.SetFocus

ComboBox1.DropDown '切回文本框后必须再下拉才行

End If

End Sub

Private Sub TextBox1_KeyDown(ByVal KeyCode As MSForms.ReturnInteger, ByVal Shift As Integer)

If (KeyCode = 40 Or KeyCode = 38 Or KeyCode = 13) And ComboBox1.ListCount > 0 Then '回车，向下箭头，进入下拉列表

ComboBox1.SetFocus

ComboBox1.DropDown

ComboBox1.ListIndex = 0

'SendKeys "{DOWN}" '再发个向下键从组合框文本跳到下拉列表第一条

End If

End Sub

Private Sub TextBox1_Exit(ByVal Cancel As MSForms.ReturnBoolean)

ComboBox1.ControlTipText = "1" '退出文本框允许再次下拉

End Sub

Private Sub TextBox1_MouseMove(ByVal Button As Integer, ByVal Shift As Integer, ByVal X As Single, ByVal Y As Single)

If ComboBox1.ControlTipText = "1" Then '鼠标移入文本框下拉一次

ComboBox1.DropDown

ComboBox1.ControlTipText = "0" '只下拉一次，避免反复触发

TextBox1.SetFocus

ComboBox1.DropDown '切回文本框后必须再下拉才行

End If

End Sub

Private Sub UserForm_MouseMove(ByVal Button As Integer, ByVal Shift As Integer, ByVal X As Single, ByVal Y As Single)

ComboBox1.ControlTipText = "1" '鼠标移入窗体允许再次下拉

End Sub

Function pinyin(ByVal r As String) As String '查拼音函数

On Error Resume Next

Const hanzi = "啊芭擦搭蛾发噶哈击喀垃妈拿哦啪期然撒塌挖昔压匝ABCDEFGHJKLMNOPQRSTWXYZZ"

Dim i As Long, j As Byte, temp As String

For i = 1 To Len(r)

For j = 1 To 24

If Asc(Mid(r, i, 1)) >= Asc(Mid(hanzi, j, 1)) Then temp = Mid(hanzi, 23 + j, 1)

Next

pinyin = pinyin & temp

Next

End Function

Private Sub UserForm_QueryClose(Cancel As Integer, CloseMode As Integer)

If CloseMode = 0 Then

Application.Quit

ThisWorkbook.Close False

End If

End Sub

---

## UserForm2.frm

Attribute VB_Name = "UserForm2"

Attribute VB_Base = "0{320192E4-BF17-49D6-AE24-D28AAC6595B3}{93CD6A99-910F-49C2-9675-6BFA422F4C61}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = False

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = False

Private Sub Label6_Click()

End Sub

Private Sub Label7_Click()

End Sub

---

## UserForm3.frm

Attribute VB_Name = "UserForm3"

Attribute VB_Base = "0{8067478F-6A8B-4465-9AFE-7AEAB15DAEBC}{13A2991C-F973-449F-9BC7-8BD0029DFF11}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = False

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = False

Private Sub CommandButton1_Click()

If CheckWorksheetsExistence() = 1 Then

MsgBox "报告提取模块因前置自检底稿完整性未通过！", , "【提示】"

Exit Sub

End If

If Me.OptionButton_excel.Value = True Then

Unload Me

If ActiveSheet.Name = "首页" Then

Call getreport_excel

End If

ElseIf Me.OptionButton_pdf.Value = True Then

Unload Me

If ActiveSheet.Name = "首页" Then

Call getreport_pdf

ElseIf ActiveSheet.Name = "F4" Then

Call getreport_pdf_new

End If

ElseIf Me.OptionButton_word_excel.Value = True Then

Unload Me

If ActiveSheet.Name = "首页" Then

Call getreport_word

ElseIf ActiveSheet.Name = "F4" Then

Call getreport_word_New

End If

Else

MsgBox "请选择一种模式！", 48, "【提示】"

End If

End Sub

Private Sub CommandButton2_Click()

Unload Me

End Sub

---

## UserForm4.frm

Attribute VB_Name = "UserForm4"

Attribute VB_Base = "0{7BEFB4C4-BD48-4AD9-85FD-0D066AAE50DF}{F0A37DFB-682B-430D-98A2-201B9A736260}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = False

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = False

Private Sub Label2_Click()

ActiveWorkbook.FollowHyperlink "https://fgk.chinatax.gov.cn/zcfgk/c100009/c5193018/content.html"

End Sub

Private Sub Label3_Click()

ActiveWorkbook.FollowHyperlink "https://fgk.chinatax.gov.cn/zcfgk/c100010/c5194417/content.html"

End Sub

Private Sub ListBox1_DblClick(ByVal Cancel As MSForms.ReturnBoolean)

Dim selectedTag As String

' 检查是否有选中的ListBox1选项

If ListBox1.ListIndex >= 0 Then

' 获取选中选项的Tag属性

selectedTag = ListBox1.List(ListBox1.ListIndex, 1)

' 显示Tag属性

ActiveWorkbook.FollowHyperlink selectedTag

End If

End Sub

Private Sub UserForm_Initialize()

Dim ws As Worksheet

Dim lastRow As Long

Dim dataRange As Range

Dim DataArrayA() As Variant

Dim DataArrayB() As Variant

Dim dataArrayC() As Variant

Dim dataArrayD() As String

Dim i As Long

Dim j As Long

Dim matchValue As String

' 设置工作表对象

Set ws = ThisWorkbook.Worksheets("账号管理")

' 获取P列的最后一行

lastRow = ws.Cells(ws.Rows.count, "P").End(xlUp).Row

' 定义数据范围

Set dataRange = ws.Range("P2:R" & lastRow)

' 将数据范围的值存入数组A

DataArrayA = dataRange.Value

' 初始化数组B和数组C

ReDim DataArrayB(1 To UBound(DataArrayA, 1), 1 To 1)

ReDim dataArrayC(1 To UBound(DataArrayA, 1), 1 To 1)

' 遍历数组A中的P列内容

For i = 1 To UBound(DataArrayA, 1)

Erase dataArrayD

If InStr(DataArrayA(i, 1), "|") > 0 Then

dataArrayD = Split(DataArrayA(i, 1), "|")

Else

ReDim dataArrayD(1 To 1)

dataArrayD(1) = DataArrayA(i, 1)

End If

' 检查是否相符

For j = LBound(dataArrayD) To UBound(dataArrayD)

matchValue = dataArrayD(j)

If matchValue = ActiveSheet.Name Then

' 如果相符，将Q列的内容写入数组B

DataArrayB(i, 1) = DataArrayA(i, 2) ' 写入数组B

' 将R列的内容作为Tag写入ListBox1对应选项

ListBox1.AddItem DataArrayA(i, 2) ' 添加ListBox1选项

ListBox1.List(ListBox1.ListCount - 1, 1) = DataArrayA(i, 3) ' 设置Tag属性

End If

Next j

Next i

End Sub

Private Sub ListBox1_Click()

End Sub

Private Sub UserForm_Terminate()

' 设置ToggleButton1为弹起状态

THEDOOR.ToggleButton1.Value = 0

End Sub

---

## UserForm5.frm

Attribute VB_Name = "UserForm5"

Attribute VB_Base = "0{4E88F59A-EA76-47D8-BAAD-4B671A6D64ED}{2A41E853-ABC3-41E5-97CD-E5C7478CE70F}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = False

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = False

Private Sub CommandButton1_Click()

Call ForceToCalculate

End Sub

Private Sub CommandButton2_Click()

Call Fix_FontStyle

End Sub

Private Sub CommandButton3_Click()

Call EventsOn

End Sub

---

## UserForm6.frm

Attribute VB_Name = "UserForm6"

Attribute VB_Base = "0{A357F023-E594-4297-88EF-521E55DCABD3}{9A17E2E0-86BF-4540-9078-987F382755C7}"

Attribute VB_GlobalNameSpace = False

Attribute VB_Creatable = False

Attribute VB_PredeclaredId = True

Attribute VB_Exposed = False

Attribute VB_TemplateDerived = False

Attribute VB_Customizable = False

Option Base 1

#If VBA7 Then

'用来打开文件

Private Declare PtrSafe Function ShellExecute Lib "shell32.dll" Alias "ShellExecuteA" _

(ByVal hwnd As Long, ByVal lpOperation As String, ByVal lpFile As String, _

ByVal lpParameters As String, ByVal lpDirectory As String, ByVal nShowCmd As Long) As Long

#Else

'用来打开文件

Private Declare Function ShellExecute Lib "shell32.dll" Alias "ShellExecuteA" _

(ByVal hwnd As Long, ByVal lpOperation As String, ByVal lpFile As String, _

ByVal lpParameters As String, ByVal lpDirectory As String, ByVal nShowCmd As Long) As Long

#End If

Private Sub Label2_Click()

Dim PdfPath As String

Dim filepath As String

filepath = ThisWorkbook.Sheets("账号管理").Range("G12").Value

PdfPath = Left(filepath, InStrRev(filepath, "\") - 1) & "\04【凭证扫描件】\"

'Shell "explorer.exe """ & PdfPath & """", vbNormalFocus '慢

ShellExecute 0, "open", PdfPath, vbNullString, vbNullString, vbNormalFocus '快点

End Sub

Private Sub ListBox1_DblClick(ByVal Cancel As MSForms.ReturnBoolean)

HandleSelectedItem

End Sub

Private Sub UserForm_Initialize()

Dim ws As Worksheet

Dim PdfPath As String

Dim TargetName As String

Dim FSO As Object

Dim Folder As Object

Dim File As Object

Dim filepath As String

Set ws = ThisWorkbook.Worksheets("账号管理")

filepath = ws.Range("G12").Value

PdfPath = Left(filepath, InStrRev(filepath, "\") - 1) & "\04【凭证扫描件】"

TargetName = ThisWorkbook.ActiveSheet.Name

' 初始化文件系统对象

Set FSO = CreateObject("Scripting.FileSystemObject")

Set Folder = FSO.GetFolder(PdfPath)

' 遍历文件夹中的文件

For Each File In Folder.Files

' 检查文件名是否以目标名称开头

If Left(File.Name, Len(TargetName)) = TargetName Then

' 将文件名添加到ListBox1中

ListBox1.AddItem File.Name

' 添加完整路径到添加的项的Tag中

ListBox1.List(ListBox1.ListCount - 1, 1) = File.Path

End If

Next File

' 释放对象

Set FSO = Nothing

Set Folder = Nothing

Set File = Nothing

End Sub

Private Sub ListBox1_Click()

End Sub

Private Sub HandleSelectedItem()

' 处理双击ListBox1中的项

Dim selectedItem As String

selectedItem = ListBox1.Value

Dim PdfPath As String

Dim filepath As String

Dim ws As Worksheet

Set ws = ThisWorkbook.Worksheets("账号管理")

filepath = ws.Range("G12").Value

PdfPath = Left(filepath, InStrRev(filepath, "\") - 1) & "\04【凭证扫描件】\" & selectedItem

If Left(selectedItem, 1) <> "" Then

ShellExecute 0, "open", PdfPath, vbNullString, vbNullString, vbNormalFocus

End If

End Sub

---

## xl_vbaProject.bin

Attribute VB_Name = "自动调整行高"

Sub AutoFindAndAdjustRowHeight()

' 定义变量

Dim ws As Worksheet

Dim targetCell As Range

Dim targetCol As Long

Dim lastRow As Long

Dim checkCell As Range

Dim rowHeightVal As Double

' 1. 锁定当前工作表

Set ws = ActiveSheet

' 2. 在当前工作表中查找内容为"行高"的单元格

' 参数说明：LookIn:=xlValues (看单元格值), LookAt:=xlWhole (完全匹配)

Set targetCell = ws.Cells.Find(What:="行高", LookIn:=xlValues, LookAt:=xlWhole)

' 3. 如果没找到"行高"，提示并退出

If targetCell Is Nothing Then

MsgBox "在当前工作表中未找到“行高”单元格，请确认后重试。", vbExclamation, "未找到目标"

Exit Sub

End If

' 4. 找到了，开始执行行高调整

targetCol = targetCell.Column ' 获取"行高"所在的列号

lastRow = ws.Cells(ws.Rows.count, targetCol).End(xlUp).Row ' 获取该列最后一行数据

Application.ScreenUpdating = False ' 关闭屏幕刷新以提高速度

' 5. 遍历该列所有行进行调整

For Each checkCell In ws.Range(ws.Cells(1, targetCol), ws.Cells(lastRow, targetCol))

' 规则1：跳过已经隐藏的行

If Not ws.Rows(checkCell.Row).Hidden Then

' 规则2：检查单元格是否为数字且非空

If IsNumeric(checkCell.Value) And Not IsEmpty(checkCell.Value) Then

rowHeightVal = CDbl(checkCell.Value)

' 规则3：确保行高在 Excel 允许的范围内 (0-409 磅)

If rowHeightVal >= 0 And rowHeightVal <= 409 Then

ws.Rows(checkCell.Row).RowHeight = rowHeightVal

End If

End If

End If

Next checkCell

Application.ScreenUpdating = True ' 恢复屏幕刷新

MsgBox "已根据“" & targetCell.Address & "”列的数据完成行高调整！", vbInformation, "调整成功"

End Sub

---

## 一键只删掉碰网络的废弃宏.bas

Attribute VB_Name = "一键只删掉碰网络的废弃宏"

'【绝对零报错！去掉了强制声明，最新时点也预设好了！】

Sub DisableNetworkAndUpdateTimestamps_NOERROR()

'【先选3个操作（第一个必选建议选「是」）】

blnDeleteGetJpg = MsgBox("? 【必选建议！】是否永久删除碰网络的废弃宏GetJpg()？", vbQuestion + vbYesNo + vbDefaultButton1, "【审计合规：禁用联网】") = vbYes

If Not blnDeleteGetJpg Then

If MsgBox("?? 警告：保留碰网络的废弃宏GetJpg()可能不符合审计合规要求！您确定要保留吗？", vbCritical + vbYesNo + vbDefaultButton2, "【审计合规：再次确认】") = vbYes Then

blnDeleteGetJpg = False

Else

blnDeleteGetJpg = True

End If

End If

blnDeleteUTF8 = MsgBox("?? 【可选建议！】是否永久删除配合废弃宏用的、本身不联网的转中文编码函数UTF8EncodeURI()？", vbQuestion + vbYesNo + vbDefaultButton1, "【清理冗余工具】") = vbYes

blnHideButtons = MsgBox("?? 【可选建议！】是否隐藏首页原来可能有的推广公告相关形状按钮？", vbQuestion + vbYesNo + vbDefaultButton1, "【清理冗余按钮】") = vbYes

'【设置您最新的更精准的归档时点（不用懂代码，这里已经预设成2026-03-03 01:32:46了！）】

strNewTimestamp = "2026-03-03 01:32:46 (CST) 星期二"

On Error GoTo Err_Trust

Set vbProj = ThisWorkbook.VBProject

'【隐藏首页冗余按钮】

If blnHideButtons Then

If SheetExists("首页") Then

On Error Resume Next

For Each shp In Sheets("首页").Shapes

If InStr(1, shp.Name, "推广") > 0 Or InStr(1, shp.Name, "公告") > 0 Or InStr(1, shp.Name, "SetPicture") > 0 Then

shp.Visible = msoFalse

Else

If shp.TextFrame2.HasText Then

If InStr(1, shp.TextFrame2.TextRange.Text, "推广") > 0 Or InStr(1, shp.TextFrame2.TextRange.Text, "公告") > 0 Then

shp.Visible = msoFalse

End If

End If

End If

Next shp

On Error GoTo Err_Trust

End If

End If

'【遍历所有模块，删东西+换时点】

For Each vbComp In vbProj.VBComponents

vbCode = vbComp.CodeModule.Lines(1, vbComp.CodeModule.CountOfLines)

lineNum = 1

'【换时点（更全面了！）】

vbCode = Replace(vbCode, "物是人非，再改此处已是：*", "物是人非，再改此处已是：" & strNewTimestamp, 1, -1, vbTextCompare)

For i = 2015 To 2025

vbCode = Replace(vbCode, "'" & i & "-", "'本次审计合规+禁用联网+全库优化：" & strNewTimestamp & vbNewLine & "'" & i & "-", 1, -1, vbTextCompare)

Next i

vbCode = Replace(vbCode, "'本次修改：*", "'本次审计合规+禁用联网+全库优化：" & strNewTimestamp, 1, -1, vbTextCompare)

vbCode = Replace(vbCode, "'本次优化：*", "'本次审计合规+禁用联网+全库优化：" & strNewTimestamp, 1, -1, vbTextCompare)

'【删GetJpg()】

If blnDeleteGetJpg Then

startLine = 0

endLine = 0

lineNum = 1

Do While lineNum <= vbComp.CodeModule.CountOfLines

currentLine = Trim(vbComp.CodeModule.Lines(lineNum, 1))

If Left(currentLine, 10) = "Function GetJpg" Or Left(currentLine, 7) = "Sub GetJpg" Then

startLine = lineNum

End If

If (Left(currentLine, 13) = "End Function" Or Left(currentLine, 10) = "End Sub") And startLine > 0 Then

endLine = lineNum

Exit Do

End If

lineNum = lineNum + 1

Loop

If startLine > 0 And endLine > 0 Then

vbComp.CodeModule.DeleteLines startLine, endLine - startLine + 1

End If

End If

'【删UTF8EncodeURI()】

If blnDeleteUTF8 Then

startLine = 0

endLine = 0

lineNum = 1

Do While lineNum <= vbComp.CodeModule.CountOfLines

currentLine = Trim(vbComp.CodeModule.Lines(lineNum, 1))

If Left(currentLine, 20) = "Function UTF8EncodeURI" Then

startLine = lineNum

End If

If Left(currentLine, 13) = "End Function" And startLine > 0 Then

endLine = lineNum

Exit Do

End If

lineNum = lineNum + 1

Loop

If startLine > 0 And endLine > 0 Then

vbComp.CodeModule.DeleteLines startLine, endLine - startLine + 1

End If

End If

'【写回代码】

If vbComp.CodeModule.CountOfLines > 0 Then

vbComp.CodeModule.DeleteLines 1, vbComp.CodeModule.CountOfLines

vbComp.CodeModule.AddFromString vbCode

End If

Next vbComp

'【完成提示】

strFinishMsg = "? ? ? 审计合规+冗余清理+归档时点替换全部成功！" & vbNewLine & vbNewLine

If blnDeleteGetJpg Then strFinishMsg = strFinishMsg & "?? 永久删除了碰网络的废弃宏【GetJpg()】" & vbNewLine

If blnDeleteUTF8 Then strFinishMsg = strFinishMsg & "?? 永久删除了配合废弃宏用的冗余函数【UTF8EncodeURI()】" & vbNewLine

If blnHideButtons Then strFinishMsg = strFinishMsg & "?? 隐藏了首页原来可能有的推广公告相关形状按钮" & vbNewLine

strFinishMsg = strFinishMsg & "?? 全库所有模块的旧注释归档时点已替换为：" & vbNewLine & vbNewLine & strNewTimestamp

MsgBox strFinishMsg, vbInformation, "【操作成功！审计可归档】"

Exit Sub

Err_Trust:

MsgBox "? 操作失败！请先按第一步设置VBA宏安全权限！", vbCritical, "【VBA权限不足】"

End Sub

'辅助函数：判断工作表是否存在

Function SheetExists(sheetName As String) As Boolean

On Error Resume Next

SheetExists = Not ThisWorkbook.Sheets(sheetName) Is Nothing

On Error GoTo 0

End Function

---

## 模块1.bas

Attribute VB_Name = "模块1"

Option Explicit

Option Base 1

Sub CleanCheck()

'-未确认目前的用途，可能是以前写的代码，已用claercheck替代；

Dim SYcount As Integer

Dim syx As Integer

On Error Resume Next

Application.DisplayAlerts = False

SYcount = Sheets("索引_KJ").[S65536].End(xlUp).Row

For syx = 4 To SYcount

If Range("S" & syx) <> "" Then

Sheets(CStr(Range("S" & syx))).Delete

End If

Next syx

Sheets("索引_KJ").Range("P:Q,S:T").Clear

Application.DisplayAlerts = True

End Sub

Sub BlankSheetHide_KJ() '根据索引_KJ页进行空表隐藏

Application.ScreenUpdating = False

ThisWorkbook.Unprotect

Dim Parr

Dim Ccount As Integer

Dim Ix As Integer

Dim Ax As Integer

Dim ash As String

Parr = Array(1, 5, 9)

Ccount = Sheets("索引_KJ").Range("C65536").End(xlUp).Row

For Ax = 1 To UBound(Parr)

For Ix = 1 To Ccount

If Sheets("索引_KJ").Cells(Ix, Parr(Ax)) = "□" And Sheets("索引_KJ").Cells(Ix, Parr(Ax)).Interior.Color = RGB(255, 255, 255) Then

ash = Sheets("索引_KJ").Cells(Ix, Parr(Ax) + 2)

If IsError(Application.Evaluate("'" & ash & "'!A1")) = True Then

MsgBox "底稿不完整！检测到表单" & ash & "丢失，请确认是否删除或改名？若不需使用，也请补一张符合命名的空表！", , "【提示】"

Application.ScreenUpdating = True

Exit Sub

End If

If Sheets(ash).Visible = True Then

Sheets(ash).Visible = False

End If

ElseIf Sheets("索引_KJ").Cells(Ix, Parr(Ax)) = "□" And Sheets("索引_KJ").Cells(Ix, Parr(Ax)).Interior.Color <> RGB(255, 255, 255) Then

'没想好是不是做标识

End If

Next Ix

Next Ax

Application.ScreenUpdating = True

' ThisWorkbook.Protect STRUCTURE:=True, Windows:=False 添加'改为注释暂时不加保护

End Sub

Sub BlankSheetShow_KJ()

Application.ScreenUpdating = False

ThisWorkbook.Unprotect

Dim Parr

Dim Ix As Integer

Dim Ax As Integer

Dim Ccount As Integer

Dim ash As String

Ccount = Sheets("索引_KJ").Range("C65536").End(xlUp).Row

Parr = Array(1, 5, 9)

For Ax = 1 To UBound(Parr)

For Ix = 1 To Ccount

If Sheets("索引_KJ").Cells(Ix, Parr(Ax)) = "□" Or Sheets("索引_KJ").Cells(Ix, Parr(Ax)) = "■" Or Sheets("索引_KJ").Cells(Ix, Parr(Ax)) = "◆" Then

ash = Sheets("索引_KJ").Cells(Ix, Parr(Ax) + 2)

If Sheets(ash).Visible = False Then

Sheets(ash).Visible = True

End If

End If

Next Ix

Next Ax

Application.ScreenUpdating = True

'ThisWorkbook.Protect STRUCTURE:=True, Windows:=False 添加'改为注释暂时不加保护

Sheets("索引_KJ").Activate '2019.2.17补丁

End Sub

Sub ClearCheck_KJ()

Dim sha As Worksheet

Application.ScreenUpdating = False

Application.DisplayAlerts = False

ThisWorkbook.Unprotect

For Each sha In ThisWorkbook.Worksheets

If Val(sha.Name) <> 0 Then

sha.Delete

End If

Next

ThisWorkbook.Protect STRUCTURE:=True, Windows:=False

Application.ScreenUpdating = True

Application.DisplayAlerts = True

End Sub

---

## 索引_会计.bas

Attribute VB_Name = "索引_会计"

Option Base 1

Dim AutoRunEnabled As Boolean

' 新的子程序，用于运行审计检查

Sub RunAuditCheck_KJ()

Dim Parr

Dim Ccount As Integer

Dim Ix As Integer

Dim Ax As Integer

Dim Tx As Integer ' 用于区分 S 类表和非 S 类表对于索引_KJ 的关联区别，S 类表左上角没有适配事务所名称

Dim NumX As Double ' 用于储存公式过长的结果

Dim SpecialT As Boolean

Dim targetWsName As String

Dim wsIndex As Worksheet

' 初始化索引表对象

Set wsIndex = ThisWorkbook.Sheets("索引_KJ")

Parr = Array(1, 5, 9) ' 检查的列：A列、E列、I列

Ccount = wsIndex.Cells(wsIndex.Rows.count, "C").End(xlUp).Row ' 获取C列最后一行

' 首页必填项检查

With ThisWorkbook.Sheets("Z9")

If .Range("A1").Value = "" Or .Range("F1").Value = "" Or .Range("F2").Value = "" Or _

.Range("F3").Value = "" Or .Range("F4").Value = "" Then

MsgBox "请确认已填列【首页】中的编制人及时间、复核人及时间，并通过【更新表头】功能更新各页面，否则索引无法正常显示！", , "【系统提示】"

Exit Sub

End If

End With

' 主循环：遍历三列检查（A、E、I列）

For Ax = LBound(Parr) To UBound(Parr)

For Ix = 1 To Ccount

' 仅处理已标记为□或◆的行

If wsIndex.Cells(Ix, Parr(Ax)).Value = "□" Or wsIndex.Cells(Ix, Parr(Ax)).Value = "◆" Then

' 获取目标工作表名称

targetWsName = wsIndex.Cells(Ix, Parr(Ax) + 2).Value

' 1. Tx变量计算（严格还原原始逻辑）

If Left(targetWsName, 1) <> "S" Then

Tx = 5 ' 非S类表

Else

Tx = 0 ' S类表

End If

' 2. SpecialT条件判断（100%还原原始逻辑）

Select Case targetWsName

Case "S704-1"

SpecialT = (ThisWorkbook.Sheets("G704-1").Range("B15").Value <> "") ' 需填写高新领域

Case "S704-2"

SpecialT = (ThisWorkbook.Sheets("G704-2").Range("D8").Value <> "") ' 需填写减免方式

Case "S50-6"

With ThisWorkbook.Sheets("S50-6")

SpecialT = (.Range("C4").Value <> 0 Or .Range("C11").Value <> 0 Or .Range("C16").Value <> 0)

End With

Case "S50-7"

With ThisWorkbook.Sheets("S50-7")

SpecialT = (.Range("C12").Value <> 0 Or .Range("D12").Value <> 0 Or .Range("I12").Value <> 0)

End With

Case Else

SpecialT = True

End Select

' 3. NumX核心计算（严格还原原始逻辑）

' 修复WPS兼容性：使用ThisWorkbook限定工作表作用域

On Error Resume Next

NumX = CDbl(Application.WorksheetFunction.CountBlank(ThisWorkbook.Sheets(targetWsName).Cells)) - _

CDbl(Application.WorksheetFunction.CountIf(ThisWorkbook.Sheets(targetWsName).Cells, "<>0"))

On Error GoTo 0

' 4. 状态判断与更新（完全遵循原始逻辑）

With wsIndex.Cells(Ix, Parr(Ax))

If wsIndex.Cells(Ix, Parr(Ax) + 1).Value - Tx <> NumX And _

ThisWorkbook.Sheets("Z9").Range("A1").Value <> "" And _

SpecialT Then

If .Value <> "◆" Then .Value = "◆"

Else

If .Value <> "□" Then .Value = "□"

End If

End With

End If

Next Ix

Next Ax

' 重置A64-A200区域

wsIndex.Range("A64:A200").Value = "□"

MsgBox "审计检查完成！", , "【系统提示】"

Set wsIndex = Nothing

End Sub

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Sheets("账号管理").Range("G5") = "索引_KJ"

End Sub

Sub x2222wzcv()

MsgBox Selection.Interior.Color = RGB(255, 255, 255)

End Sub

Sub ToggleAutoRun()

AutoRunEnabled = Not AutoRunEnabled

If AutoRunEnabled Then

MsgBox "自动运行已启用！", , "【系统提示】"

Else

MsgBox "自动运行已禁用！", , "【系统提示】"

End If

End Sub

---

## 索引_内控.bas

Attribute VB_Name = "索引_内控"

Option Base 1

Dim AutoRunEnabled As Boolean

' 新的子程序，用于运行审计检查

Sub RunAuditCheck_NK()

Dim Parr

Dim Ccount As Integer

Dim Ix As Integer

Dim Ax As Integer

Dim Tx As Integer ' 用于区分 S 类表和非 S 类表对于索引_NK 的关联区别，S 类表左上角没有适配事务所名称

Dim NumX As Double ' 用于储存公式过长的结果

Dim SpecialT As Boolean

Dim targetWsName As String

Dim wsIndex As Worksheet

' 初始化索引表对象

Set wsIndex = ThisWorkbook.Sheets("索引_NK")

Parr = Array(1, 5, 9) ' 检查的列：A列、E列、I列

Ccount = wsIndex.Cells(wsIndex.Rows.count, "C").End(xlUp).Row ' 获取C列最后一行

' 首页必填项检查

With ThisWorkbook.Sheets("Z9")

If .Range("A1").Value = "" Or .Range("F1").Value = "" Or .Range("F2").Value = "" Or _

.Range("F3").Value = "" Or .Range("F4").Value = "" Then

MsgBox "请确认已填列【首页】中的编制人及时间、复核人及时间，并通过【更新表头】功能更新各页面，否则索引无法正常显示！", , "【系统提示】"

Exit Sub

End If

End With

' 主循环：遍历三列检查（A、E、I列）

For Ax = LBound(Parr) To UBound(Parr)

For Ix = 1 To Ccount

' 仅处理已标记为□或◆的行

If wsIndex.Cells(Ix, Parr(Ax)).Value = "□" Or wsIndex.Cells(Ix, Parr(Ax)).Value = "◆" Then

' 获取目标工作表名称

targetWsName = wsIndex.Cells(Ix, Parr(Ax) + 2).Value

' 1. Tx变量计算（严格还原原始逻辑）

If Left(targetWsName, 1) <> "S" Then

Tx = 5 ' 非S类表

Else

Tx = 0 ' S类表

End If

' 2. SpecialT条件判断（100%还原原始逻辑）

Select Case targetWsName

Case "S704-1"

SpecialT = (ThisWorkbook.Sheets("G704-1").Range("B15").Value <> "") ' 需填写高新领域

Case "S704-2"

SpecialT = (ThisWorkbook.Sheets("G704-2").Range("D8").Value <> "") ' 需填写减免方式

Case "S50-6"

With ThisWorkbook.Sheets("S50-6")

SpecialT = (.Range("C4").Value <> 0 Or .Range("C11").Value <> 0 Or .Range("C16").Value <> 0)

End With

Case "S50-7"

With ThisWorkbook.Sheets("S50-7")

SpecialT = (.Range("C12").Value <> 0 Or .Range("D12").Value <> 0 Or .Range("I12").Value <> 0)

End With

Case Else

SpecialT = True

End Select

' 3. NumX核心计算（严格还原原始逻辑）

' 修复WPS兼容性：使用ThisWorkbook限定工作表作用域

On Error Resume Next

NumX = CDbl(Application.WorksheetFunction.CountBlank(ThisWorkbook.Sheets(targetWsName).Cells)) - _

CDbl(Application.WorksheetFunction.CountIf(ThisWorkbook.Sheets(targetWsName).Cells, "<>0"))

On Error GoTo 0

' 4. 状态判断与更新（完全遵循原始逻辑）

With wsIndex.Cells(Ix, Parr(Ax))

If wsIndex.Cells(Ix, Parr(Ax) + 1).Value - Tx <> NumX And _

ThisWorkbook.Sheets("Z9").Range("A1").Value <> "" And _

SpecialT Then

If .Value <> "◆" Then .Value = "◆"

Else

If .Value <> "□" Then .Value = "□"

End If

End With

End If

Next Ix

Next Ax

' 重置A列区域基于B列内容

Dim lastRowB As Long

lastRowB = wsIndex.Cells(wsIndex.Rows.count, "B").End(xlUp).Row ' 找到B列最后有内容的行

If lastRowB >= 72 Then ' 确保B列有内容

wsIndex.Range("A72:A" & lastRowB).Value = "□" ' 从A72到B列最后有内容的行填充“□”

Else

MsgBox "B列从第72行起没有内容，无法填充A列！", vbExclamation, "提示"

End If

MsgBox "审计检查完成！", , "【系统提示】"

Set wsIndex = Nothing

End Sub

Private Sub Worksheet_FollowHyperlink(ByVal Target As Hyperlink)

Sheets("账号管理").Range("G5") = "索引_NK"

End Sub

Sub x2222wzcv()

MsgBox Selection.Interior.Color = RGB(255, 255, 255)

End Sub

Sub ToggleAutoRun()

AutoRunEnabled = Not AutoRunEnabled

If AutoRunEnabled Then

MsgBox "自动运行已启用！", , "【系统提示】"

Else

MsgBox "自动运行已禁用！", , "【系统提示】"

End If

End Sub

Option Explicit

Option Base 1

Sub CleanCheck()

'-未确认目前的用途，可能是以前写的代码，已用claercheck替代；

Dim SYcount As Integer

Dim syx As Integer

On Error Resume Next

Application.DisplayAlerts = False

SYcount = Sheets("索引_NK").[S65536].End(xlUp).Row

For syx = 4 To SYcount

If Range("S" & syx) <> "" Then

Sheets(CStr(Range("S" & syx))).Delete

End If

Next syx

Sheets("索引_NK").Range("P:Q,S:T").Clear

Application.DisplayAlerts = True

End Sub

Sub BlankSheetHide_NK() '根据索引_NK页进行空表隐藏

Application.ScreenUpdating = False

ThisWorkbook.Unprotect

Dim Parr

Dim Ccount As Integer

Dim Ix As Integer

Dim Ax As Integer

Dim ash As String

Parr = Array(1, 5, 9)

Ccount = Sheets("索引_NK").Range("C65536").End(xlUp).Row

For Ax = 1 To UBound(Parr)

For Ix = 1 To Ccount

If Sheets("索引_NK").Cells(Ix, Parr(Ax)) = "□" And Sheets("索引_NK").Cells(Ix, Parr(Ax)).Interior.Color = RGB(255, 255, 255) Then

ash = Sheets("索引_NK").Cells(Ix, Parr(Ax) + 2)

If IsError(Application.Evaluate("'" & ash & "'!A1")) = True Then

MsgBox "底稿不完整！检测到表单" & ash & "丢失，请确认是否删除或改名？若不需使用，也请补一张符合命名的空表！", , "【提示】"

Application.ScreenUpdating = True

Exit Sub

End If

If Sheets(ash).Visible = True Then

Sheets(ash).Visible = False

End If

ElseIf Sheets("索引_NK").Cells(Ix, Parr(Ax)) = "□" And Sheets("索引_NK").Cells(Ix, Parr(Ax)).Interior.Color <> RGB(255, 255, 255) Then

'没想好是不是做标识

End If

Next Ix

Next Ax

Application.ScreenUpdating = True

' ThisWorkbook.Protect STRUCTURE:=True, Windows:=False 添加'改为注释暂时不加保护

End Sub

Sub BlankSheetShow_NK()

Application.ScreenUpdating = False

ThisWorkbook.Unprotect

Dim Parr

Dim Ix As Integer

Dim Ax As Integer

Dim Ccount As Integer

Dim ash As String

Ccount = Sheets("索引_NK").Range("C65536").End(xlUp).Row

Parr = Array(1, 5, 9)

For Ax = 1 To UBound(Parr)

For Ix = 1 To Ccount

If Sheets("索引_NK").Cells(Ix, Parr(Ax)) = "□" Or Sheets("索引_NK").Cells(Ix, Parr(Ax)) = "■" Or Sheets("索引_NK").Cells(Ix, Parr(Ax)) = "◆" Then

ash = Sheets("索引_NK").Cells(Ix, Parr(Ax) + 2)

If Sheets(ash).Visible = False Then

Sheets(ash).Visible = True

End If

End If

Next Ix

Next Ax

Application.ScreenUpdating = True

'ThisWorkbook.Protect STRUCTURE:=True, Windows:=False 添加'改为注释暂时不加保护

Sheets("索引_NK").Activate '2019.2.17补丁

End Sub

Sub ClearCheck_NK()

Dim sha As Worksheet

Application.ScreenUpdating = False

Application.DisplayAlerts = False

ThisWorkbook.Unprotect

For Each sha In ThisWorkbook.Worksheets

If Val(sha.Name) <> 0 Then

sha.Delete

End If

Next

ThisWorkbook.Protect STRUCTURE:=True, Windows:=False

Application.ScreenUpdating = True

Application.DisplayAlerts = True

End Sub

---

## 自动调整行高.bas

Attribute VB_Name = "自动调整行高"

Sub AutoFindAndAdjustRowHeight()

' 定义变量

Dim ws As Worksheet

Dim targetCell As Range

Dim targetCol As Long

Dim lastRow As Long

Dim checkCell As Range

Dim rowHeightVal As Double

' 1. 锁定当前工作表

Set ws = ActiveSheet

' 2. 在当前工作表中查找内容为"行高"的单元格

' 参数说明：LookIn:=xlValues (看单元格值), LookAt:=xlWhole (完全匹配)

Set targetCell = ws.Cells.Find(What:="行高", LookIn:=xlValues, LookAt:=xlWhole)

' 3. 如果没找到"行高"，提示并退出

If targetCell Is Nothing Then

MsgBox "在当前工作表中未找到“行高”单元格，请确认后重试。", vbExclamation, "未找到目标"

Exit Sub

End If

' 4. 找到了，开始执行行高调整

targetCol = targetCell.Column ' 获取"行高"所在的列号

lastRow = ws.Cells(ws.Rows.count, targetCol).End(xlUp).Row ' 获取该列最后一行数据

Application.ScreenUpdating = False ' 关闭屏幕刷新以提高速度

' 5. 遍历该列所有行进行调整

For Each checkCell In ws.Range(ws.Cells(1, targetCol), ws.Cells(lastRow, targetCol))

' 规则1：跳过已经隐藏的行

If Not ws.Rows(checkCell.Row).Hidden Then

' 规则2：检查单元格是否为数字且非空

If IsNumeric(checkCell.Value) And Not IsEmpty(checkCell.Value) Then

rowHeightVal = CDbl(checkCell.Value)

' 规则3：确保行高在 Excel 允许的范围内 (0-409 磅)

If rowHeightVal >= 0 And rowHeightVal <= 409 Then

ws.Rows(checkCell.Row).RowHeight = rowHeightVal

End If

End If

End If

Next checkCell

Application.ScreenUpdating = True ' 恢复屏幕刷新

MsgBox "已根据“" & targetCell.Address & "”列的数据完成行高调整！", vbInformation, "调整成功"

End Sub

---

---

## 附录 F：辅系统 VBA 源代码全集

> 以下为 `【辅】东林操作系统·辅系统.xlsm` 的全部 VBA 源代码。
> 辅系统仅有 1 个标准 VBA 模块（显示抽凭格式表），其余功能通过 Excel 公式实现。

## xl_vbaProject.bin.txt

Attribute VB_Name = "显示抽凭格式表"

Sub 显示抽凭格式表()

' 显示被深度隐藏的抽凭格式表，直接选中方便修改

On Error Resume Next ' 防止表不存在报错

Sheets("抽凭格式").Visible = xlSheetVisible

If Err.Number = 0 Then

Sheets("抽凭格式").Select

MsgBox "? 已成功显示【抽凭格式】表！" & Chr(10) & "修改完后记得运行【隐藏抽凭格式表】哦～", , "【操作提示】"

Else

MsgBox "? 未找到【抽凭格式】表！请检查文件名是否正确。", 48, "【错误提示】"

End If

On Error GoTo 0

End Sub

Sub 隐藏抽凭格式表()

' 重新深度隐藏，防止误操作改坏工具

On Error Resume Next

Sheets("抽凭格式").Visible = xlSheetVeryHidden

If Err.Number = 0 Then

MsgBox "? 已成功隐藏【抽凭格式】表！", , "【操作提示】"

Else

MsgBox "? 未找到【抽凭格式】表！", 48, "【错误提示】"

End If

On Error GoTo 0

End Sub

---

---

> **免责声明**：本文档基于对工作簿 VBA 源代码及工作表公式的分析生成，仅作专业参考。工作簿在实际使用中可能存在因用户自定义修改导致的差异，请以实际工作簿内容为准。
