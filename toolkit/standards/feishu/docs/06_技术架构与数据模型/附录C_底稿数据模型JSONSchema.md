# 附录C：底稿数据模型JSON Schema

> 定义AuditPine系统的7个核心数据模型的JSON Schema结构。AI在读写底稿文件时遵循此规范。

---

## C.1 使用说明

### C.1.1 遵循原则

1. **统一格式**：所有底稿数据文件使用 `.json` 格式（非 `.csv` 或 `.xlsx`），便于AI直接读写
2. **字段命名**：使用英文驼峰命名（尊重JSON惯例），但字段值使用中文（尊重用户语言）
3. **金额处理**：所有金额以 `Number` 类型存储（单位：元），不使用字符串
4. **日期格式**：使用 `YYYY-MM-DD` 格式
5. **文件路径**：底稿存放于 `working_papers/` 目录下

### C.1.2 Schema版本

- 当前版本：v1.0
- 对应白皮书版本：v3.3

---

## C.2 Schema 1：科目余额表（TrialBalance）

**文件名**：`data/trial_balance_std.csv`（用CSV方便表格式处理）
**JSON Schema**（用于校验）：

{

"$schema": "http://json-schema.org/draft-07/schema#",

"title": "Standard Trial Balance",

"description": "标准化后的科目余额表",

"type": "object",

"properties": {

"columns": {

"type": "array",

"description": "列定义",

"items": {

"type": "object",

"properties": {

"field": { "type": "string", "description": "字段名" },

"type": { "type": "string", "enum": ["string", "number", "date"] },

"required": { "type": "boolean" }

}

}

},

"rows": {

"type": "array",

"description": "数据行",

"items": {

"type": "object",

"properties": {

"科目编码": { "type": "string", "description": "标准科目编码" },

"科目名称": { "type": "string", "description": "标准科目名称" },

"原系统编码": { "type": "string", "description": "原财务软件中的编码" },

"原系统名称": { "type": "string", "description": "原财务软件中的名称" },

"方向": { "type": "string", "enum": ["借", "贷"] },

"年初余额_借方": { "type": "number" },

"年初余额_贷方": { "type": "number" },

"本期借方_01": { "type": "number" },

"本期贷方_01": { "type": "number" },

"期末余额_借方": { "type": "number" },

"期末余额_贷方": { "type": "number" },

"所属循环": { "type": "string", "description": "对应的审计循环" },

"风险等级": { "type": "string", "enum": ["高", "中", "低", "—"] }

},

"required": ["科目编码", "科目名称", "期末余额_借方", "期末余额_贷方"]

}

},

"metadata": {

"type": "object",

"properties": {

"会计期间": { "type": "string", "pattern": "^\\d{4}$" },

"科目数": { "type": "integer" },

"有余额科目数": { "type": "integer" },

"借贷平衡": { "type": "boolean" },

"生成时间": { "type": "string", "format": "date-time" }

}

}

}

}

**JSON示例**（校验用，实际处理用CSV）：

{

"columns": [

{"field": "科目编码", "type": "string", "required": true},

{"field": "科目名称", "type": "string", "required": true},

{"field": "年初余额_借方", "type": "number", "required": false},

{"field": "年初余额_贷方", "type": "number", "required": false},

{"field": "期末余额_借方", "type": "number", "required": true},

{"field": "期末余额_贷方", "type": "number", "required": true}

],

"rows": [

{"科目编码": "1001", "科目名称": "库存现金", "年初余额_借方": 5000, "期末余额_借方": 8000},

{"科目编码": "1002", "科目名称": "银行存款", "年初余额_借方": 6202519, "期末余额_借方": 9290808}

],

"metadata": {

"会计期间": "2025",

"科目数": 68,

"有余额科目数": 45,

"借贷平衡": true,

"生成时间": "2026-06-05T09:00:00"

}

}

---

## C.3 Schema 2：序时账（JournalEntries）

**文件名**：`data/journal_entries_std.csv`

{

"$schema": "http://json-schema.org/draft-07/schema#",

"title": "Standard Journal Entries",

"description": "标准化后的序时账",

"type": "object",

"properties": {

"columns": {

"type": "array",

"items": {

"type": "object",

"properties": {

"field": { "type": "string" },

"type": { "type": "string", "enum": ["string", "number", "date"] },

"required": { "type": "boolean" }

}

}

},

"rows": {

"type": "array",

"items": {

"type": "object",

"properties": {

"凭证日期": { "type": "string", "pattern": "^\\d{4}-\\d{2}-\\d{2}$" },

"凭证类型": { "type": "string", "enum": ["记", "银", "转", "现"] },

"凭证号": { "type": "string" },

"摘要": { "type": "string" },

"科目编码": { "type": "string" },

"科目名称": { "type": "string" },

"借方金额": { "type": "number" },

"贷方金额": { "type": "number" },

"辅助核算_客户": { "type": "string" },

"辅助核算_供应商": { "type": "string" },

"辅助核算_部门": { "type": "string" },

"辅助核算_项目": { "type": "string" }

},

"required": ["凭证日期", "凭证号", "科目编码", "科目名称"]

}

},

"metadata": {

"type": "object",

"properties": {

"总笔数": { "type": "integer" },

"借贷平衡": { "type": "boolean" },

"跨年凭证": { "type": "boolean" }

}

}

}

}

---

## C.4 Schema 3：审计调整汇总（Z6Adjustment）

**文件名**：`data/Z6_adjustments.json`

{

"$schema": "http://json-schema.org/draft-07/schema#",

"title": "Z6 Adjustment Summary",

"description": "审计调整分录汇总表（对应Z6底稿）",

"type": "object",

"properties": {

"adjustments": {

"type": "array",

"items": {

"type": "object",

"properties": {

"序号": { "type": "integer" },

"调整科目": { "type": "string", "description": "会计科目名称" },

"二级明细": { "type": "string", "description": "二级明细名称（如有）" },

"索引号": { "type": "string", "description": "底稿索引" },

"借方调整": { "type": "number" },

"贷方调整": { "type": "number" },

"涉及损益": { "type": "boolean" },

"调整类型": { "type": "string", "enum": ["审计调整", "重分类调整", "核算差异"] },

"来源循环": { "type": "string", "description": "来自哪个循环" },

"用户确认": { "type": "boolean", "default": false },

"备注": { "type": "string" }

},

"required": ["调整科目", "借方调整", "贷方调整"]

}

},

"checks": {

"type": "object",

"properties": {

"借方合计": { "type": "number" },

"贷方合计": { "type": "number" },

"借贷平衡": { "type": "boolean" }

}

},

"metadata": {

"type": "object",

"properties": {

"总调整条数": { "type": "integer" },

"审计调整数": { "type": "integer" },

"重分类调整数": { "type": "integer" },

"用户全部确认": { "type": "boolean" }

}

}

}

}

---

## C.5 Schema 4：审定表（AuditedSchedule）

**文件名**：`working_papers/XX_XXX审定表.json`（各循环的审定表）

{

"$schema": "http://json-schema.org/draft-07/schema#",

"title": "Audited Schedule",

"description": "各科目审定表，记录从账面余额调整到审定数的整个过程",

"type": "object",

"properties": {

"header": {

"type": "object",

"properties": {

"科目名称": { "type": "string" },

"科目编码": { "type": "string" },

"索引号": { "type": "string", "description": "如A1, A6, B1等" },

"所属循环": { "type": "string" },

"审计截止日": { "type": "string", "pattern": "^\\d{4}-\\d{2}-\\d{2}$" }

}

},

"balances": {

"type": "object",

"properties": {

"期初余额": { "type": "number" },

"本期借方": { "type": "number" },

"本期贷方": { "type": "number" },

"期末未审余额": { "type": "number" },

"审计调整借方": { "type": "number" },

"审计调整贷方": { "type": "number" },

"审定数": { "type": "number" }

},

"required": ["期末未审余额", "审定数"]

},

"details": {

"type": "array",

"description": "明细项（如应收账款的按客户明细）",

"items": {

"type": "object",

"properties": {

"名称": { "type": "string" },

"金额": { "type": "number" },

"关联关系": { "type": "string" },

"备注": { "type": "string" }

}

}

},

"auditConclusion": {

"type": "object",

"properties": {

"结论类型": { "type": "string", "enum": ["未见异常", "已调整", "需关注", "待确认"] },

"审计说明": { "type": "string", "description": "底稿审计说明文本" },

"差异判断": { "type": "string", "description": "差异是否<TE的判断" }

}

}

}

}

---

## C.6 Schema 5：底稿结构定义（WorkingPaperStructure）

**用途**：定义每张底稿的单元格结构和数据来源，用于AI自动填写底稿。

{

"$schema": "http://json-schema.org/draft-07/schema#",

"title": "Working Paper Structure",

"description": "底稿的结构定义，标准化每张底稿的单元格位置和数据来源",

"type": "object",

"properties": {

"sheetName": { "type": "string", "description": "底稿名称" },

"indexCode": { "type": "string", "description": "索引号（如A1, A6-2）" },

"cells": {

"type": "array",

"items": {

"type": "object",

"properties": {

"cellId": { "type": "string", "description": "单元格编号（如A1!F30）" },

"fieldName": { "type": "string", "description": "字段名称" },

"dataType": { "type": "string", "enum": ["number", "string", "formula", "date"] },

"source": {

"type": "string",

"description": "数据来源：T=从TB取数，C=计算值，I=用户输入，E=外部数据"

},

"formula": { "type": "string", "description": "公式（如=data_source.A*0.05）" },

"required": { "type": "boolean" }

}

}

},

"regions": {

"type": "array",

"description": "底稿中定义的区域（五区域结构）",

"items": {

"type": "object",

"properties": {

"regionName": { "type": "string", "enum": ["标题区", "程序说明", "工作记录", "审计说明", "审计结论"] },

"startCell": { "type": "string" },

"endCell": { "type": "string" }

}

}

}

}

}

---

## C.7 Schema 6：审计结论（AuditConclusion）

**文件名**：各审定表内置的 `auditConclusion` 字段

{

"$schema": "http://json-schema.org/draft-07/schema#",

"title": "Audit Conclusion",

"description": "审计结论数据模型，存储单张底稿的审计结论信息",

"type": "object",

"properties": {

"conclusionType": {

"type": "string",

"enum": ["未见重大错报", "已调整至可接受", "需由用户进一步确认", "存在重大异常"]

},

"auditOpinion": {

"type": "string",

"description": "审计意见文本（填写到底稿审计说明栏的最终文本）"

},

"keyFindings": {

"type": "array",

"items": {

"type": "object",

"properties": {

"description": { "type": "string" },

"severity": { "type": "string", "enum": ["高", "中", "低"] },

"amount": { "type": "number" },

"resolution": { "type": "string", "description": "处理方式：已调整/建议调整/不调整" }

}

}

},

"adjustmentAmount": {

"type": "number",

"description": "需要调整的金额（如有）"

},

"effectiveTE": {

"type": "number",

"description": "实际执行重要性水平（用于判断差异是否可接受）"

},

"sigStopTriggered": {

"type": "boolean",

"description": "是否触发了铁律中的必须停"

}

},

"required": ["conclusionType", "auditOpinion"]

}

---

## C.8 Schema 7：会话状态（SessionState）

**文件名**：`session_state.json`

{

"$schema": "http://json-schema.org/draft-07/schema#",

"title": "Session State",

"description": "存储当前会话的完整状态，用于会话中断后续接",

"type": "object",

"properties": {

"projectInfo": {

"type": "object",

"properties": {

"entityName": { "type": "string" },

"auditYear": { "type": "string" },

"entityInfoLoaded": { "type": "boolean" },

"tbStandardized": { "type": "boolean" }

}

},

"currentChapter": { "type": "string", "description": "当前执行的章" },

"currentSection": { "type": "string", "description": "当前执行的节" },

"currentSubStep": { "type": "string", "description": "当前执行的子步骤" },

"chapterStatus": {

"type": "object",

"additionalProperties": {

"type": "object",

"properties": {

"status": { "type": "string", "enum": ["pending", "in_progress", "completed", "paused"] },

"lastStep": { "type": "string" },

"outputs": { "type": "array", "items": { "type": "string" } }

}

}

},

"agentStatus": {

"type": "object",

"additionalProperties": {

"type": "object",

"properties": {

"status": { "type": "string", "enum": ["pending", "active", "awaiting", "completed", "paused"] },

"chapter": { "type": "string" },

"findings": { "type": "array", "items": { "type": "string" } }

}

}

},

"materiality": {

"type": "object",

"properties": {

"PM": { "type": "number" },

"TE": { "type": "number" },

"specificTE": { "type": "number" }

}

},

"sigStopHistory": {

"type": "array",

"items": {

"type": "object",

"properties": {

"chapter": { "type": "string" },

"reason": { "type": "string" },

"resolved": { "type": "boolean" }

}

}

},

"loadedAppendix": {

"type": "array",

"items": { "type": "string" },

"description": "本次会话中已加载的附录文件列表（用于避免重复加载）"

},

"lastUpdated": { "type": "string", "format": "date-time" }

}

}

---

## C.9 JSON文件命名规范

| 用途 | 命名规则 | 示例 |
|---|---|---|
| 实体信息 | `entity_info.json` | 被审计单位基本信息 |
| 会计政策 | `accounting_policies.json` | 会计政策确认结果 |
| 工商核查 | `entity_profile.json` | 工商核查完整报告 |
| 关联方初步 | `related_parties_preliminary.json` | 关联方初步名单 |
| 分析性程序 | `preliminary_analytics.json` | 初步分析性程序报告 |
| 风险矩阵 | `risk_assessment_matrix.json` | 风险矩阵 |
| 重要性 | `materiality.json` | 三级重要性 |
| 资料清单 | `document_request_list.json` | 正式资料清单 |
| 调整汇总 | `Z6_adjustments.json` | Z6调整汇总表 |
| 试算平衡表 | `Z9_trial_balance.json` | Z9审定TB |
| 各循环审定表 | `working_papers/[索引号]_[科目名]审定表.json` | working_papers/A1_货币资金审定表.json |
| 各循环明细表 | `working_papers/[索引号]_[科目名]明细表.json` | working_papers/A6_应收账款明细表.json |
| 工作记录 | `chapter_logs/[章节]_[循环名].md` | chapter_logs/3.5_销售与收款.md |

---

## C.10 金额单位的约定

| 文件类型 | 金额单位 | 说明 |
|---|---|---|
| 科目余额表（CSV） | 元 | 精确到分 |
| 序时账（CSV） | 元 | 精确到分 |
| 各类审定表（JSON） | 元 | 精确到分 |
| 调整汇总Z6（JSON） | 元 | 精确到分 |
| 质量复核报告（JSON） | 元 | 精确到分 |
| 审计报告正文 | 万元 | 通常在报告中使用万元 |

**注意**：CSV/JSON内部使用"元"，审计报告输出时AI需要自动将元转换为万元（除以10000并保留两位小数）。
