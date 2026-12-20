# Changelog

本仓库的变更记录。格式参考 Keep a Changelog；版本号用 `主.次.修订`。

- **主版本**：角色 / 技能 / 清单体系有不兼容调整（全员必须重装并重读）。
- **次版本**：新增角色、技能、模板或脚本能力（向后兼容）。
- **修订号**：措辞、错别字、排版等不改变行为的修改。

发版时：改 `VERSION` → 在本文顶部加一节 → `git commit` → `git tag -a v<版本> -m "workmode <版本>"`。
每个审计项目在开工时记录所用版本（见 `tasks/workmode-record.template.json`）。

## [Unreleased]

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
