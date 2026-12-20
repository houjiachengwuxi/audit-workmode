# toolkit/ — `_toolkit` 的可移植发布

本目录是工具链进入本仓库的**发布落点**，不等于 `_toolkit` 工作目录的镜像。

## 现在有什么（自 0.1.0 起；0.2.x 未变）

只有 `bin/*.cmd.tmpl`：12 个启动器模板。它们是 `_toolkit\bin\*.cmd` 和 `deploy-bots.ps1` 里写死的命令的“占位符版”，由安装脚本渲染后写到每个 bot 的 `<bot home>\bin\*.cmd`：

| 模板 | 用途 | 需要的占位符 |
|---|---|---|
| `engine.cmd.tmpl` | 引擎命令行（`tools\engine.mjs`），带 `REA_WB_PORT` | `{{NODE}}` `{{TOOLKIT}}` `{{ENGINE_PORT}}` |
| `engine-up.cmd.tmpl` | 拉起引擎（`tools\engine-up.ps1`） | `{{TOOLKIT}}` |
| `gates.cmd.tmpl` | 门禁（`tools\gates.mjs`），退出码即结论 | `{{NODE}}` `{{TOOLKIT}}` `{{ENGINE_PORT}}` |
| `spine.cmd.tmpl` | 任务池 / 待办（`spine.mjs`） | `{{NODE}}` `{{TOOLKIT}}` |
| `orca-worker.cmd.tmpl` | 起 worker（`bin\orca-worker-start.mjs`） | `{{NODE}}` `{{TOOLKIT}}` |
| `wb.cmd.tmpl` | 工作台 Python CLI（`-m workbench.cli`） | `{{PYTHON}}` |
| `ocr.cmd.tmpl` | OCR（`tools\ocr_run.py`） | `{{PYTHON}}` `{{TOOLKIT}}` |
| `xlsx-fp.cmd.tmpl` | 工作簿指纹（`tools\xlsx_fp.py`） | `{{PYTHON}}` `{{TOOLKIT}}` |
| `tb.cmd.tmpl` | 余额表构建（`tools\tb_build.py`） | `{{PYTHON}}` `{{TOOLKIT}}` |
| `a4wp.cmd.tmpl` | A4 报告式底稿导出（`tools\a4wp\a4wp.py`） | `{{PYTHON}}` `{{TOOLKIT}}` |
| `mcp-doctor.cmd.tmpl` | MCP 自检（`server.py --doctor`） | `{{PYTHON}}` `{{MCP_SERVER}}` |
| `mcp-workbench.cmd.tmpl` | MCP server（只读默认：`REA_WB_WRITE_TOOLS=0`） | `{{PYTHON}}` `{{MCP_SERVER}}` `{{ENGINE_PORT}}` |

渲染时占位符缺值（对应环境变量没设）的启动器会被**跳过**并在输出里说明，不会生成半截路径。

## 还没进仓库的

工具代码本体仍在仓库同级的 `..\_toolkit` 开发与运行，没有复制进来：`tools\`、`spine.mjs`、`tools\a4wp\`、`standards\` 等目前仍带本机路径或体量较大（`standards\` 约 10.5 MB）。等它们满足下面的“发布条件”后作为一次单独变更进 `toolkit/`。

### 发布条件（进 `toolkit/tools` 或 `toolkit/standards` 之前）

1. 本机绝对路径参数化（命令行参数 / 环境变量 / 相对 `_toolkit` 根），不写死 `E:\`、`D:\`、`C:\Users\...`。
2. 不含客户数据（示例、夹具、默认配置全部脱敏）。
3. 不带运行产物与缓存（`out/`、`__pycache__/`、日志、临时工作簿）。
4. 有最小自检（至少 `node --check` / `python -m py_compile` + 一条真实产物断言）。

### 永远不进仓库的 `_toolkit` 内容

| 内容 | 原因 |
|---|---|
| `out/` | OCR / 报表 / 会话测试产物（可能含客户数据） |
| `config/engine.json` | 项目级配置，含账套路径与项目号 |
| `projects.json` | 项目登记表，含客户全称与项目绝对路径（如需版本化，改为模板 + 本地 `projects.local.json`） |
| `bots/` | 12-12 的旧 SOUL 副本，已落后；角色提示词事实源在 `roles/`，此处仅留给旧 `deploy-bots.ps1` 过渡 |
| `standards/` 下含真实项目名/报告号的内容 | 先脱敏，再谈发布 |

## 编码提醒（踩过的坑）

- `.cmd` 由 `cmd.exe` 按控制台/ANSI 代码页读取，安装脚本写 `.cmd` 时用系统 ANSI（本机 936/GBK）；模板和 `.ps1`/`.md`/`.json` 一律 UTF-8（无 BOM）、LF。
- 启动器里的 `%*` 原样透传参数；需要 `& ^ % ! ( )` 等特殊字符路径时改用对应的 PowerShell 入口或 `ocr.ps1`。
- 别用逐个技能的 junction 去拼 skills 目录（会自己指向自己，deploy-bots.ps1 注释里记过这个坑）；每个 bot 只有一个 `skills\`，再由 `.agents\skills`、`.claude\skills` 两个整目录 junction 指向它。
