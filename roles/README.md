# roles/ — 角色提示词

每个子目录一个角色，一个文件 `SOUL.md`。安装脚本把 `SOUL.md` 渲染后复制到目标宿主的角色目录（Orca：`~/.orca/bots/<bot>/SOUL.md`；DSH：`~/.dsh/workmode/roles/<role>/SOUL.md`）。

| 目录 | 角色 | 默认宿主机（见 `install/targets.example.json`） |
|---|---|---|
| `lead/` | 财务报表审计的负责人（业务线负责人：接单、拆解、派单、一级复核、汇总、建待办） | bot-2 |
| `docs/` | 文档处理（职能岗：L1 转语料 → L2 清洗复核 → L3 归位索引；账套与附件包） | bot-3 |
| `preparer/` | 底稿编制人（职能岗：领 unit、出 `edits.json`、交内核写盘、跑底稿门禁） | bot-4 |
| `reviewer/` | 总审（职能岗：二三级复核 + 终审、三视角、一票否决、知识沉淀三源进料） | bot-5 |
| planner/ | 计划与风险分析（风险、认定、程序及复评） | bot-6 |
| delivery/ | 底稿排版与交付（冻结副本、A4、索引与交付自检） | bot-7 |

Orca 安装会追加共享规则 spec11.md。工作说明见 [运行手册](../docs/audit-runbook.md)。

## 来源（v0.1.0 导入；v0.2.0 脱敏）

- 四个 `SOUL.md` 取自本机 Orca 四个 bot 家目录的现行版本（`~/.orca/bots/bot-2..bot-5/SOUL.md`，2026-12-20），即包含当天「派发 worker 的模型与思考强度」规则、文档处理三级流水线重写、总审知识沉淀（三源进料）的最新版。
- `..\_toolkit\bots\<角色>\SOUL.md` 是 12-12 的旧副本，已落后于 bot 家目录；**不要再以它为事实源**，以本目录为准（旧 `deploy-bots.ps1` 也不部署 SOUL）。
- 导入时改动：把机器路径 `E:\...\_toolkit` 一律换成占位符 `{{TOOLKIT}}`（`lead` / `preparer` / `reviewer` 出现在 frontmatter `engine_toolkit` 与 worker 包装器路径两处；`docs` 现行版没有 frontmatter，占位符在 `ocr.cmd` 与 worker 包装器路径两处）；0.2.0 脱敏时再把本所模板的旧名称改为中性词 `所内底稿模板`（lead 1 处、preparer 2 处）。其余文字与 2026-12-20 bot 家目录现行版一致。

## 约定

- 以后改提示词**在仓库里改**（开分支 → 评审 → 合并 → 升版本），再跑安装脚本下发；不要直接改 bot 家目录的 `SOUL.md`（重装时会被覆盖，旧文件只留 `.bak-<时间戳>`）。
- 不要在提示词里写本机绝对路径、客户名、金额、账号密钥；需要机器差异的用 `{{占位符}}`（见根目录 `README.md` 的占位符表）。
- 改动 `SOUL.md` 属于影响全员作业口径的变更：走分支 / PR，评审后再合并；合并后按 `CHANGELOG.md` 规则升版本并发版。
