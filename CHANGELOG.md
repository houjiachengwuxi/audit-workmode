# Changelog

本仓库的变更记录。格式参考 Keep a Changelog；版本号用 `主.次.修订`。

- **主版本**：角色 / 技能 / 清单体系有不兼容调整（全员必须重装并重读）。
- **次版本**：新增角色、技能、模板或脚本能力（向后兼容）。
- **修订号**：措辞、错别字、排版等不改变行为的修改。

发版时：改 `VERSION` → 在本文顶部加一节 → `git commit` → `git tag -a v<版本> -m "workmode <版本>"`。
每个审计项目在开工时记录所用版本（见 `tasks/workmode-record.template.json`）。

## [0.6.0] - 2026-12-25

### Added
- **新增技能 `skills/judicial-accounting-appraisal/`**（归属 `planner` 计划与风险分析）：由三本司法会计鉴定著作（白岱恩《会计鉴定意见民事司法适用实证研究》、章宣静《司法会计鉴定意见审查实务》、杨为忠《司法会计鉴定简明读本》）经 book-to-skill 流程提炼的审查知识库；含 `SKILL.md`、12 个章节（证据属性与活动边界、民事实证统计、比较法与制度完善、典型案例采信、活动类型与质量图谱、鉴定事项/材料/过程/论证/意见审查、刑民诉讼应用、基础理论、技术方法、技术规范草案）、`glossary.md`、`patterns.md`（12 种审查模式）、`cheatsheet.md`（统计数据与六原则四假定速查）及 `provenance.json`（3 份源文本 SHA-256）。已通过 grounding check 与安全扫描；内容只用于审计计划/风险评估的风险识别与程序建议，不代行负责人判断或签发。
- **`install/workmode.json`**：`planner.skills` 增加 `judicial-accounting-appraisal`。
- **`roles/planner/SOUL.md`**：「成果及依据」补充：涉及司法会计鉴定意见、涉案财务会计问题或诉讼、舞弊线索时，参考 `judicial-accounting-appraisal`，只提出风险与程序建议。
- **`skills/manifest.json`、`skills/README.md`、根 `README.md`**：技能总数更新为 37，登记新技能归属与来源说明。

## [0.5.0] - 2026-12-24

### Added
- **角色层通用记忆种子**：新增 `memory/roles/<role>/`（lead 4 个文件、docs 4 个、preparer 3 个、reviewer 2 个、planner/delivery/engagement 各 1 个；共 17 个 Markdown），从现有 Orca Bot 的 `MEMORY.md` / `memory/` 抽取并重写为换项目仍成立的方法经验；不含客户名称/金额/账套/报告编号/人员姓名/本机路径/密钥。`memory/roles/README.md` 说明布局与维护规则。
- **`install/orca.ps1` 记忆种子安装（仅空记忆）**：安装时先判断 `<bot home>\MEMORY.md` 与 `memory\` 是否有实际内容（忽略空行、标题与默认脚手架句）；**仅当记忆为空时**复制种子（`MEMORY.md` 到 Bot 根，其余到 `memory\`），并在 `workmode-installed.json` 记录 `memory_seed`（seeded/kept/no_seed/disabled）与文件清单；**已有任何实际记忆一律整体跳过，不覆盖、不合并、不删除**；空脚手架覆盖前也备份 `.bak-<时间戳>`。新增 `-NoMemory` 开关，`bootstrap.ps1` 同步透传。
- **文档与政策更新**：`memory/policy.md` 记录“仓库放脱敏种子、本机真实记忆不入库、已有记忆不覆盖”，并把公开仓库说明改为 Public/开源口径；`memory/README.md`、根 `README.md`、`docs/onboarding.md` 同步一键安装说明与 `-NoMemory`。

## [0.4.0] - 2026-12-24

### Added (0.4.0)
- **审计运行时入仓**：`toolkit/` 纳入 `tools/`、`standards/`、`contracts/`、`orca-worker-start.mjs`、`ocr.ps1`、`config/engine.example.json`；`workbench/` 纳入工作台 Python 包与 `rules/`（不含 200MB 第三方 `wp_corpus` 模板语料）及启动/自检脚本、锁定依赖；`mcp/` 纳入 `rea-workbench` MCP server 源码。所有脚本已参数化/脱敏，去掉本机盘符路径、个人/客户名称与真实凭据；`wp_reports` 与 `workpaper_templates` 二进制模板仅保留 6 个并清理作者元数据。
- **`install/bootstrap.ps1`**：新机器一键配置——检查 Node ≥24.9 与 DSH `0.2.2-rc.5`、创建 `workbench/.venv` 并安装锁定依赖、按 `bot.json` 显示名自动生成 `targets.local.json`（含 7 个岗位导航链接）、生成 `env.local.ps1` / `toolkit/config/engine.json`、执行 `orca.ps1 -Check` → 安装 → `status.ps1`；支持 `-Check`/`-SkipDeps`/`-SkipPip`/`-Source`。
- **`env.example.ps1` 改为仓库相对路径**：`WORKMODE_TOOLKIT=<repo>/toolkit`、`WORKMODE_PYTHON=<repo>/workbench/.venv/...`、`WORKMODE_MCP_SERVER=<repo>/mcp/server.py`、`WORKMODE_WORKBENCH=<repo>/workbench`、`WORKMODE_REA_HOME=<repo>`；复制到 `env.local.ps1` 即用，无需手改路径。
- **GitHub 仓库公开开源**（Public，Gitee 同步镜像）；README/onboarding 增加一键配置说明；`preflight` 增加按前缀豁免实体词/路径规则（仅对随仓标准文档与规则资产）并放行 6 个模板二进制；`.gitignore` 增加运行时本地状态忽略。

### Changed
- 明确专项审计/审核约定书的起草原则：只写乙方实际执行的有限程序、不主动扩大乙方责任与压力，同时写清甲乙双方责任划分与乙方责任边界；同步写入 `skills/audit-engagement/references/template-map.md` 与 `review-checklist.md`。
- 项目承揽模板 `special-audit-reference` 页眉统一为“无锡东林事务所业务约定书”（去掉 `■` 装饰符号与旧称），同步更新 `manifest.json`（v1.1、SHA256）、`templates/engagement/README.md`、技能检查清单与字段映射说明。
- `roles/lead/SOUL.md`、`docs/audit-runbook.md`：新增「规则更新后的复核」——团队 bot 配置/文件管理规则更新后，须按新规重新向文档处理、底稿编制人、总审三岗派单复核，更新前那一轮的回执不作数。
- `skills/audit-xlsx/SKILL.md`：补 XML 转义与落盘四验、`print_area` 保留双块子区间；新增 `references/逐表审阅与对照参考底稿.md`（2026-12-24 通用方法：对照参考底稿、去噪、逐 sheet 读懂、复核提醒）。
- `skills/audit-letters/SKILL.md`、`skills/qcc-batch-export/SKILL.md`：补新技能交叉引用；`roles/lead/SOUL.md`、`roles/preparer/SOUL.md` 的「去查」表补新技能/参考入口。

### Added
- 新增技能 `skills/audit-wanglai-binghu/`：往来并户核查（A6-99 类）通用 SOP（名单全量、QCC 工商核验、同码归户、按表净额判真假双向、min 与判性、落底稿往来汇总/核销小表）；归属 `lead`。
- 新增技能 `skills/letter-dual-block-sop/`：往来函证双块底稿 SOP（汇总表一行一单位、一单位一张 `<科目>-4|5-i` 双块 sheet、`print_area` 定身份、回填汇总表、各往来科目同构）；归属 `preparer`。
- 新增 Orca 角色「项目承揽」：`roles/engagement/SOUL.md`、技能 `skills/audit-engagement/`（业务类型判定、模板映射、检查清单、飞书知识入口）、`docs/engagement.md`、`tasks/engagement-intake.template.json`。
- 新增 `templates/engagement/` 参数化模板库（8 个 docx + `manifest.json`）：财务报表审计、高企专审、验资（变更/新设）、税所企业所得税与研发加计、报价函；另含 `special-audit-reference` 参考先例稿（须复核）。
- 新增 `toolkit/engagement.py`（模板 SHA256 校验、字段/金额/日期校验、渲染、PDF 预览、关键词业务分类）与 `toolkit/test_engagement.py`；`audit_ops.py` 增加 `engagement` 子命令代理。
- `install/workmode.json` 增加 `engagement` 角色；`install/targets.example.json` 预留 `engagement -> bot-8`；`orca.ps1` 对 `engagement` 校验 Bot 身份名。

### Changed
- `README.md`、`skills/manifest.json`、`install/workmode.json` 登记新角色/技能；技能总数 36。

## [0.3.1] - 2026-12-20

### Fixed
- `install\update.ps1`：`git fetch` 失败（离线或远端暂时不可达）时不再中止或误报；跳过拉取、直接安装当前检出并提示原因。`git pull --ff-only` 只在 fetch 成功且确认落后时执行；已是最新时直接安装。

## [0.3.0] - 2026-12-20

### Added
- 维护脚本（`install\`）：
  - `preflight.ps1` + `preflight.rules.json` + `.githooks\pre-commit`：提交前自动扫已暂存的新增行与变更文件名——客户/机构词、邮箱、密钥、本机盘符路径、敏感/二进制新文件；命中即拦截。`memory\policy.md` §7 的自查由“人工逐行看”变成“默认拦截、看过后才可 `--no-verify` 绕过”。
  - `update.ps1`：一键更新（载入 `env.local.ps1` → `git fetch` + `git pull --ff-only` → `orca.ps1 -Check` → 正式安装）；有未提交改动时拒绝拉取。
  - `release.ps1`：发版校验（`main` 分支、工作区干净、tag 尚不存在、`VERSION` 大于上一 tag、`CHANGELOG.md` 含本版且 `[Unreleased]` 为空）→ 打注解 tag → 推 `main` 与 tag。
  - `status.ps1`：对账各 bot 的 `.orca\workmode-installed.json` 与仓库 `VERSION`/HEAD，列出 CURRENT / STALE / NOT-INSTALLED / NO-BOT。
- `install\preflight.rules.local.json`：本机追加的规则与白名单（同结构，`rules` / `allow_files` 追加；已被 `.gitignore` 忽略）。

### Changed
- `README.md`：§1 目录地图补维护脚本与 `.githooks`；新增 §4.4 维护脚本；§5 当前状态更新为“远端私有仓库已建、维护脚本入仓”；§7 发版与远端改为脚本化流程；§8 索引补一行。
- `docs\onboarding.md`：维护者流程补 hook 启用与拦截处理；安装/更新改为 `update.ps1` 一键（分步命令保留）；发版改为 `release.ps1`。
- `memory\policy.md` §7：注明提交时 hook 已自动执行同一套检查。

## [0.2.1] - 2026-12-20

### Fixed
- README 顶部的“当前版本”不再写死旧版本号，改为指向 `VERSION` 与 `CHANGELOG.md`。
- 对齐各处版本示例/说明：`docs/onboarding.md` 与 `tasks/workmode-record.template.json` 示例改为 `0.2.x`；`install/orca.ps1`、`install/dsh.ps1` 头注释去掉旧版本号；`roles/README.md`、`toolkit/README.md` 版本说明更新。

## [0.2.0] - 2026-12-20

### Added
- 27 个审计技能脱敏入仓（`skills/` 27 个目录、248 个文件；`skills/manifest.json` 全部 `ready`）。脱敏清单与自查规则见 `skills/README.md`。

### Changed
- 安装脚本（`install/orca.ps1`、`install/dsh.ps1`）：复制技能时渲染文本文件里的 `{{占位符}}`；新增 `{{WORKBENCH}}`、`{{REA_HOME}}`（环境变量 `WORKMODE_WORKBENCH`、`WORKMODE_REA_HOME`）；未解析的占位符保留原样并在输出里告警（`placeholder_warnings`）。
- `install/_common.ps1`：新增 `Copy-SkillTree`；`Resolve-Placeholders` 对空值不替换（避免把路径打空）；`New-PlaceholderMap` 增加两个占位符。
- `install/env.example.ps1`：补 `WORKMODE_WORKBENCH`、`WORKMODE_REA_HOME`。
- `skills/qcc-batch-export/scripts/parse_qcc_export.mjs`：去掉写死的本机 `DEFAULT_CORE`，改为必须设 `PINE_CORE`。
- `skills/debt-trend-analysis/scripts/tb_audit.py`：租赁关键词去掉往来方名称，保留通用词。
- `skills/report-review/SKILL.md`：删除外部网盘收集链接上传步骤，改为本地归档说明。
- `skills/auditpine-standards/SKILL.md`：引用改为 2026-12-09 新版文档。

### Removed
- `report-review` 中 5 个含客户内容的文件未导入（文件名不在此列出）：两份硬编码客户报告路径的一次性 PDF 抽取脚本、两份从客户报告 PDF 抽取的正文文本、一份专项报告复核结果样例。
- `auditpine-standards/references/` 两份被新版取代的无日期旧文档未导入。
- `__pycache__/`、`*.pyc`。

### Security
- 技能正文不含真实公司名、客户数据、个人联系方式、私有链接或本机绝对路径；客户/往来方/同行/上市公司/银行网点名称统一改为中性别名，客户数据改为虚构示例或删除，机器路径改为占位符。
- `roles/lead/SOUL.md`、`roles/preparer/SOUL.md`：本所模板的旧名称改为中性词 `所内底稿模板`（共 3 处）。
- 保留的功能性公共名称：`bank-statement-reconciliation` 的银行识别/验真字典与官方验真网址、`invoice-recognize` 的云 OCR 接口名、`qcc-batch-export` 的企查查/天眼查平台名、官方会计准则原文中的通用表述。

## [0.1.0] - 2026-12-20

### Added
- 仓库骨架与三条红线（`README.md`、`.gitignore`、`memory/policy.md`）。
- 四个角色提示词导入并参数化：`roles/lead`（bot-2 财务报表审计的负责人）、`roles/docs`（bot-3 文档处理）、`roles/preparer`（bot-4 底稿编制人）、`roles/reviewer`（bot-5 总审）。内容取自四个 bot 家目录 2026-12-20 的现行 `SOUL.md`（比 `_toolkit\bots` 的 12-12 旧副本新：含 2026-12-20 worker 模型/思考强度规则、文档处理三级流水线、总审知识沉淀“三源进料”）。唯一改动：机器路径 `E:\5_auditpine\_toolkit` → `{{TOOLKIT}}`，渲染回原路径后与原文件逐字节一致。
- `skills/manifest.json`：登记 `_toolkit\skills` 现有 27 个技能及默认归属角色。技能正文暂未导入，原因见 `skills/README.md`。
- `toolkit/bin/*.cmd.tmpl`：12 个启动器模板（engine / engine-up / gates / spine / orca-worker / wb / ocr / xlsx-fp / tb / a4wp / mcp-doctor / mcp-workbench），路径全部用占位符。
- `mcp/rea-workbench.template.json`：Orca `bot-tools.json` 形态的 MCP 配置模板。
- `tasks/`：派单信封、作业单元、验收标准、复核清单、workmode 版本记录模板。
- `memory/policy.md`、`memory/MEMORY.template.md`：记忆边界与保留策略（只给结构，不含客户数据）。
- `install/workmode.json`、`install/targets.example.json`、`install/env.example.ps1`、`install/_common.ps1`、`install/orca.ps1`（草案）、`install/dsh.ps1`（草案）。
- `docs/onboarding.md`：给非技术同事的一页上手说明。

### Known limitations
- 安装脚本是草案，尚未对真实 bot 执行；先跑 `-Check` 看计划。
- `skills/` 为空（仅清单），安装脚本会跳过未入仓技能并在输出里列为 pending。
- DSH 侧 MCP 注册未自动化（宿主配置格式各版本不同）。
