# templates/engagement — 项目承揽文书模板

本目录只存**清洗、参数化后的空白模板**，不放任何客户名称、金额、联系人、日期或项目文件。运行时由 `toolkit/engagement.py` 按 `manifest.json` 校验模板 SHA256 并替换 `{{字段}}` 占位符。

## 模板清单

| id | 用途 | 主体 | 状态 |
|---|---|---|---|
| financial-audit | 财务报表审计（三种制度） | 会计师事务所 | approved |
| high-tech-special | 高新技术企业认定专项审计 | 会计师事务所 | approved |
| capital-verification-change | 验资（变更验资） | 会计师事务所 | approved |
| capital-verification-new | 验资（新设验资） | 会计师事务所 | approved |
| tax-cit | 企业所得税年度纳税申报准备咨询 | 税务师事务所 | approved |
| tax-rd | 研发费用企业所得税税前加计扣除申报准备咨询 | 税务师事务所 | approved |
| quotation | 报价函（承揽报价，不替代正式约定书） | 会计师事务所 | approved |
| special-audit-reference | 专项审计/专项审核参考先例稿 | 会计师事务所 | **reference** |

> `special-audit-reference` 来自本所同类专项审计项目已用先例，仅作起草参考；不得当作已经法务确认的通用模板。正式对外前须由项目负责人/法务复核。

## 版式与抬头

- 约定书页眉统一使用**“无锡东林事务所业务约定书”**，不加“■”等装饰符号或旧称“无锡东林业务约定书”。
- 其他页眉（如仅“业务约定书”）按模板原样保留，不擅自改动版式。

## 维护规则

1. 先改源模板并在本机用虚构字段渲染、转 PDF 检查分页；再更新本目录文件与 `manifest.json`（重新计算 `sha256`、`version`）。
2. 不把客户数据、金额样例、手机号、个人姓名、历史年份或“空白”占位残留带入模板。
3. `python -X utf8 -B toolkit/audit_ops.py engagement list` 查看模板；`engagement check <spec.json>` 校验；`engagement render <spec.json> <新目录> [--pdf]` 生成草稿。
4. 字段说明见 `manifest.json` 的 `fields` 与 `skills/audit-engagement/references/template-map.md`。
