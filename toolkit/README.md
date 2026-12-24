# toolkit/ — 审计工具链（随仓库分发）

本目录现在是 `_toolkit` 的可运行子集，克隆后即可由 `install\bootstrap.ps1` 与 `install\orca.ps1` 直接使用，不需要再额外准备 `..\_toolkit`。

## 目录

| 路径 | 用途 |
|---|---|
| `tools/engine.mjs`、`tools/gates.mjs` | 引擎命令行与门禁（连接本机审计引擎 HTTP API） |
| `tools/engine-up.ps1` | 按 `config/engine.json` 或环境变量后台拉起引擎 |
| `tools/ocr_run.py`、`tools/xlsx_fp.py`、`tools/tb_build.py` | OCR、工作簿指纹、余额表构建 |
| `tools/a4wp/` | A4 报告式底稿导出（LaTeX/PDF）工具集 |
| `standards/` | 审计方法/准则资料与 `json/` 结构化规则 |
| `contracts/task-pool.md` | 任务池/派单契约 |
| `spine.mjs`、`audit_ops.py`、`feishu_audit.py`、`layout_guard.py` 等 | 派单、审计操作、知识同步、版式守卫 |
| `bin/*.cmd.tmpl` | 启动器模板；安装脚本按机器渲染到各 bot 的 `bin\` |
| `bin/orca-worker-start.mjs`、`bin/ocr.ps1` | 运行时辅助入口 |
| `config/engine.example.json` | 项目级引擎配置模板；本机 `config/engine.json` 已被忽略 |

## 本地专用、不入 Git

- `config/engine.json`：每台机器/每个项目的账套路径与端口，由 `bootstrap.ps1` 生成或手工改；不入 Git。
- `projects.json`：项目登记表（含客户与路径），不入 Git。
- `out/`、备份文件与缓存：运行产物，不入 Git。
- 第三方底稿模板语料 `wp_corpus`（约 200 MB 的 `.xls/.xlsx/.exl` 模板库）不随公开仓库分发；如项目需要，放在 `workbench\workbench\rules\wp_corpus`，引擎按需只读。

## 编码提醒

- 启动器 `.cmd` 由安装脚本写到各 bot 的 `bin\`；模板保持 UTF-8（无 BOM）、LF，脚本写 `.cmd` 时按控制台 ANSI 代码页生成。
- `.ps1`/`.md`/`.json` 统一 UTF-8；PowerShell 脚本保持 ASCII-only，避免 Windows PowerShell 5.1 按 ANSI 解析。
- 不要把客户名、金额、账套路径、密钥写进任何模板或文档。
