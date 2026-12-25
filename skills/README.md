# skills/ — 审计技能（版本化）

每个技能一个目录：`skills/<技能id>/SKILL.md`（可带 `references/`、`scripts/`、`assets/` 等附件）。`manifest.json` 是技能清单 + 默认归属角色登记表。安装脚本按 `install/workmode.json` 的角色归属把技能同步到目标宿主，并渲染文本文件里的 `{{占位符}}`。

## 当前状态（2026-12-25）

当前 `skills/` 共 **37 个技能**：`_toolkit\skills` 脱敏导入的 27 个 + 5 个 Orca 技能（`audit-fingerprints`、`docx`、`pdf`、`pptx`、`skill-creator`）+ `audit-letters`、2026-12-23 新增 `audit-engagement`、2026-12-24 新增 `audit-wanglai-binghu` 与 `letter-dual-block-sop`、2026-12-25 新增 `judicial-accounting-appraisal`。`manifest.json` 全部为 `ready`。仓库里没有真实客户/同行/上市公司名称、没有客户数据、没有本机绝对路径、没有个人联系方式。

### 2026-12-25 新增 judicial-accounting-appraisal（计划与风险分析）

- `judicial-accounting-appraisal`（计划与风险分析）：由三本司法会计鉴定著作（白岱恩《会计鉴定意见民事司法适用实证研究》、章宣静《司法会计鉴定意见审查实务》、杨为忠《司法会计鉴定简明读本》）经 book-to-skill 提炼而成的审查知识库；含 12 个章节、术语表、12 种审查模式与速查表，附 `provenance.json`（三份源文本 SHA-256）。用于财报审计计划/风险评估中识别司法会计鉴定风险并形成程序建议；只提建议、不代行判断或签发。已通过 grounding check 与安全扫描；注：知识基于书籍公开案例与统计，引用具体条文、案号、金额前核对原书/现行规定。

### 2026-12-24 从 Orca bot 同步

- `audit-wanglai-binghu`（负责人）：往来并户核查（A6-99 类）通用 SOP。由 bot 记忆/项目经验入仓；去掉客户名称、具体户数统计与本机路径（`_toolkit` 改 `{{TOOLKIT}}`）；归入 `lead`。
- `letter-dual-block-sop`（底稿编制人）：往来函证双块底稿 SOP（`<科目>-4|5-i`、`print_area` 定身份、回填汇总表、其他往来科目同构）。bot 技能原引用 `memory/` 全文，入仓改为技能内 `references/SOP.md` 并补通用踩坑；归入 `preparer`。
- 同日两份通用方法（对照参考底稿、逐 sheet 读懂）脱敏为 `skills/audit-xlsx/references/逐表审阅与对照参考底稿.md`；`audit-letters`、`qcc-batch-export`、`audit-xlsx` 补交叉引用。

### 脱敏时做了什么

1. **删掉 5 个含客户/项目内容的文件（不导入）**：
   - 两份一次性 PDF 抽取脚本（硬编码某客户报告路径与个人工具目录，文件名含项目拼音，此处不列）；
   - 两份从某客户报告 PDF 抽取的正文文本；
   - 一份某专项报告复核结果样例。
   这些文件仍留在 `_toolkit\skills\report-review\` 原处，只是不进入本仓库。
2. **去重 2 份被新版取代的文档**：`auditpine-standards/references/` 只保留新版——`2026-12-09_REPORT_审计项目文件夹管理方案.md`（v0.9）与 `2026-12-09_REPORT_OCR能力与插件形态选型方案.md`（v0.2 通用版）；无日期的旧副本未导入，`auditpine-standards/SKILL.md` 的引用已指向新版。
3. **公司/机构名称统一中性化**：真实客户、往来单位、股东姓名、同行事务所、上市公司、银行网点、本所名称与产品名 → `甲公司/乙公司/丙公司…`、`股东甲/乙/丙`、`某会计师事务所`、`某上市公司A…`、`所内底稿系统` 等；不保留任何真实公司名。
4. **客户数据不保留**：示例配置/台账/案例里的真实余额、放款额、登记号、日期 → 改为虚构数值（如 500,000 / 400,000）或删去；案例实证段改写为不含具体主体/日期/金额的「脱敏经验」。真实报告号、项目号、调查表编号 → `某会审[2026]xxx号`、`KJ2026xxxx`、`XWPH-XXXXXXXX-XXX`。
5. **个人信息与私有链接移除**：研究资料里的个人邮箱/手机号、生日/体重、具体办公地点等删除；个人网盘收集链接、飞书应用链接、个人电脑主目录绝对路径等删除或改占位；`report-review` 原来的「上传至外部网盘」步骤改为仅本地归档。
6. **本机绝对路径 → 占位符**：`{{TOOLKIT}}`、`{{PYTHON}}`、`{{WORKBENCH}}`、`{{REA_HOME}}`、`{{BOT_HOME}}`（取值见根目录 `README.md` §3），安装时渲染进目标副本；仓库内不再有 `E:\`、`D:\`、`C:\Users\...` 这类真实机器路径。
7. **保留的公共技术名称（非客户数据，删除会破坏功能）**：`bank-statement-reconciliation` 的银行名称识别/验真字典与官方验真网址；`invoice-recognize` 的阿里云 OCR 接口；`qcc-batch-export` 的企查查/天眼查平台；官方会计准则原文中的通用机构表述；`chen-yiwei-perspective` / `report-review` 的公开人物视角研究资料（已去公司名与联系方式）。
8. 清理 `__pycache__/` 与 `.pyc`。

### 除名称/路径外动过的脚本与文档

- `qcc-batch-export/scripts/parse_qcc_export.mjs`：去掉写死的 `DEFAULT_CORE`，改为必须设环境变量 `PINE_CORE`（指向 `tb-import.mjs`）。
- `qcc-batch-export/scripts/qcc.config.example.json`：改为占位/相对路径示例。
- `debt-trend-analysis/scripts/tb_audit.py`：关键词去掉客户往来方名称，保留通用租赁/保理/信托词。
- `report-review/SKILL.md`：删除外部收集链接上传步骤，改为本地归档说明。
- 其余脚本只改注释、文档字符串或示例里的名称；Python 语法、Node 语法、JSON 解析均已校验。

### 占位符渲染

安装脚本复制技能后，对 `.md / .txt / .json / .py / .mjs / .js / .sh / .yaml / .yml / .ps1 / .cmd / .csv` 渲染 `{{占位符}}`；若某占位符的变量没设，会保留原样并在输出里打印 `! skills\<id>: unresolved placeholders ...`，计入 `placeholder_warnings`。

## 以后新增 / 修改技能

1. 在 `_toolkit\skills\<id>` 或本仓 `skills\<id>` 改。入仓前逐条自查：
   - 只放方法、模板、脚本；客户原件、项目报告、实测输出不进；
   - 真实公司名/人名/金额/日期/报告号 → 中性占位或虚构示例；
   - 本机路径 → `{{TOOLKIT}}` / `{{PYTHON}}` / `{{WORKBENCH}}` / `{{REA_HOME}}` / `{{BOT_HOME}}`；
   - 无密钥 / Cookie / Token / 个人邮箱手机号 / 私有链接；
   - 脚本自检：`ast.parse`（Python）、`node --check`（mjs）、JSON 能解析。
2. 在 `manifest.json` 登记新技能（`status: ready`），需要的话改 `install/workmode.json` 的角色归属。
3. 提交前跑一遍 `memory/policy.md` §7 的 30 秒自查。
