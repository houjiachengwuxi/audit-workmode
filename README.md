# audit-workmode

> 审计工作模式仓库（做法 3 · vendor-neutral）：把「怎么审」——**角色提示词、技能、工具入口、任务/验收/复核模板、记忆规则**——当作方法资产统一版本化。Orca、DSH 只是运行时，换宿主只改 `install\` 脚本，方法资产不丢。

| | |
|---|---|
| 位置 | `E:\5_auditpine\audit-workmode`（独立 Git 仓库，与 `..\_toolkit`、`..\pine-orca` 等并列） |
| 当前版本 | 见 `VERSION`（当前 `0.1.0`）与 `CHANGELOG.md` |
| 性质 | **私有**。客户数据、密钥、本机路径不进仓库（见 §3） |
| 不包含 | 运行时功能：Orca / DSH 的 Items、Asks、Look around、会话等仍由各自宿主提供；引擎与工具代码仍在同级 `..\_toolkit` 与工作台工程目录（本机路径只写在各机器的 `install\env.local.ps1`） |

---

## 1. 目录地图

```text
audit-workmode/
├── VERSION                     # 当前版本号（安装记录与项目记录引用它）
├── CHANGELOG.md                # 每版改了什么
├── README.md                   # 本文件
├── roles/                      # 角色提示词（SOUL.md），2026-12-20 从 bot 家目录现行版导入并参数化
│   ├── lead/SOUL.md            #   财务报表审计的负责人
│   ├── docs/SOUL.md            #   文档处理
│   ├── preparer/SOUL.md        #   底稿编制人
│   └── reviewer/SOUL.md        #   总审
├── skills/                     # 审计技能（每个 <id>/SKILL.md）
│   ├── README.md               #   导入规则 + 脱敏 checklist
│   └── manifest.json           #   27 个技能登记（当前 pending-import，正文未入仓，见 skills/README.md）
├── toolkit/                    # _toolkit 的可移植发布落点
│   ├── README.md               #   发布条件 / 永不入库清单 / 编码坑
│   └── bin/*.cmd.tmpl          #   12 个启动器模板（占位符版）
├── mcp/
│   ├── rea-workbench.template.json   # Orca .orca\bot-tools.json 形态的 MCP 配置模板
│   └── README.md
├── tasks/                      # 母版：任务模板、验收标准、复核清单
│   ├── dispatch-envelope.template.json   # 9 字段派单信封
│   ├── unit.template.json                # 作业单元 unit
│   ├── acceptance-criteria.md            # 门禁 / 通用验收 / 角色验收 / 必须停
│   ├── review-checklist.md               # 一级复核 + 二三級/终审清单 + 一票否决
│   ├── workmode-record.template.json     # 每个项目的“所用 workmode 版本”记录
│   └── README.md
├── memory/                     # 只放规则与模板，不放任何客户数据
│   ├── policy.md               # 什么能记 / 不能记 / 保留多久（先读）
│   ├── MEMORY.template.md
│   ├── README.md
│   └── .gitignore              # 除上述文件外全部挡在 Git 外
├── install/
│   ├── workmode.json           # 角色 → 提示词 → 默认技能集合
│   ├── targets.example.json    # 角色 → Orca bot 目录映射示例（复制为 targets.local.json）
│   ├── env.example.ps1         # 本机环境变量示例（复制为 env.local.ps1，已被忽略）
│   ├── _common.ps1             # 两个安装脚本共用函数
│   ├── orca.ps1                # Orca 安装脚本【草案】
│   └── dsh.ps1                 # DSH 安装脚本【草案】
├── docs/
│   └── onboarding.md           # 给非技术同事的一页上手说明
├── .gitignore                  # 密钥 / 客户文件 / 本机配置兜底
└── .gitattributes              # LF 入库，.cmd 成品 CRLF
```

---

## 2. 三条红线

1. **客户数据不进仓库**：客户名、金额、账套、底稿、影像、报告、项目路径、结论——统统只在项目本地。真实记忆按项目本地生成，政策见 `memory/policy.md`。
2. **密钥不进仓库**：API Key、密码、Cookie、Token、私钥。模板只留环境变量占位；`*.local.ps1` / `*.local.json` 已被忽略。**示例文件里也不写真实密钥。**
3. **保持私有**：远端只建私有仓库（GitHub Private / 所内 GitLab）；推送前做 `memory/policy.md` §7 的 30 秒自查。

---

## 3. 占位符约定

模板里只写占位符，安装脚本在渲染时替换；**渲染只发生在目标机器上**，仓库里永远没有真实本机路径。

| 占位符 | 含义 | 取值来源 | 缺值时的行为 |
|---|---|---|---|
| `{{TOOLKIT}}` | 本机 `_toolkit` 绝对路径 | `WORKMODE_TOOLKIT`；未设则默认取仓库同级 `..\_toolkit`（存在时） | 若仍为空/不存在 → 脚本直接报错退出 |
| `{{NODE}}` | `node.exe` 绝对路径 | `WORKMODE_NODE`；未设则取 PATH 里的 `node` | 跳过需要 node 的启动器 |
| `{{PYTHON}}` | 工作台 venv 的 `python.exe` | `WORKMODE_PYTHON`（无默认） | 跳过需要 Python 的启动器 |
| `{{MCP_SERVER}}` | MCP `server.py` 绝对路径 | `WORKMODE_MCP_SERVER`（无默认） | 跳过 MCP 启动器与 MCP 配置 |
| `{{ENGINE_PORT}}` | 引擎端口（默认 `8790`） | `WORKMODE_ENGINE_PORT` | 用默认值 |
| `{{BOT_HOME}}` | 目标 bot 家目录 | 安装脚本计算 | 仅用于 `mcp/rea-workbench.template.json` |

约定：安装用占位符是 `{{UPPER_SNAKE}}`；给人填的模板槽位用 `<说明>`，两套不要混用。

已知机器相关点：`roles/*/SOUL.md` 里原本写死 `E:\5_auditpine\_toolkit` 的位置——三份角色的 frontmatter `engine_toolkit` 与正文 worker 包装器路径（`orca-worker.cmd` 说明里的 `node "E:\...\orca-worker-start.mjs"`），以及 `docs` 现行版的 `ocr.cmd` 与 worker 包装器路径——已统一写成 `{{TOOLKIT}}`，安装时渲染回真实路径；正文里的 `_toolkit\...` 都是相对表述，无需渲染。

---

## 4. 安装脚本（草案，先 `-Check`）

> **状态**：两个脚本是 0.1.0 草案。**尚未对真实的 Orca bot / DSH 执行过**；只用合成的临时目录验证过 `-Check` 与完整写入路径（技能安装分支在临时副本里验证）。正式跑之前先看 `-Check` 的计划输出，并保留好备份。

准备本机环境（每个新终端一次，或写进你的 PowerShell profile）：

```powershell
Copy-Item install\env.example.ps1 install\env.local.ps1   # 按机器改；env.local.ps1 已被忽略
. .\install\env.local.ps1
```

### 4.1 Orca：`install\orca.ps1`

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File install\orca.ps1 -Check                 # 只看计划，不写任何文件
powershell -NoProfile -ExecutionPolicy Bypass -File install\orca.ps1 -Roles lead -Check     # 只看某个角色
powershell -NoProfile -ExecutionPolicy Bypass -File install\orca.ps1 -Roles lead            # 正式安装单个角色（建议第一个先这样）
powershell -NoProfile -ExecutionPolicy Bypass -File install\orca.ps1                        # 按 targets 装全部已映射角色
```

按 `install\targets.local.json`（没有则用 `targets.example.json`）找到 `<bot home>` = `%ORCA_HOME%\bots\<bot-id>`，对每个角色做 5 件事：

| 步骤 | 目标 | 行为 | 已有文件 |
|---|---|---|---|
| 1 | `<bot home>\SOUL.md` | 渲染 `roles\<role>\SOUL.md` | 内容不同则先备份为 `SOUL.md.bak-<时间戳>` 再写 |
| 2 | `<bot home>\skills\<id>\` | 仅同步**仓库里存在 `SKILL.md`** 的技能；未入仓的列为 `pending` | 整个技能夹删除后重拷（安全删除 junction 本身，不跟进目标） |
| 3 | `<bot home>\.agents\skills`、`.claude\skills` | 每个文件夹一个整目录 junction → `..\skills`（沿用 `deploy-bots.ps1` 验证过的布局） | 已是指向同处的 junction 则跳过 |
| 4 | `<bot home>\bin\<name>.cmd` | 从 `toolkit\bin\*.cmd.tmpl` 渲染；缺占位符值的启动器跳过并提示 | 内容相同不重写；`.cmd` 用 ANSI（936/GBK）写 |
| 5 | `<bot home>\.orca\bot-tools.json` | **合并** `rea-workbench` 这一个 server，保留其它 server；变更前备份 `bot-tools.json.bak-<时间戳>` | 只在 `mcp-workbench.cmd` 可生成（有 python + MCP server）时做 |

另外写 `<bot home>\.orca\workmode-installed.json`：记录本次安装的 `workmode_version`、`workmode_commit`、时间、已装/待导入技能、启动器清单。  
**不碰**：`MEMORY.md`、`memory\`、`AGENTS.md`、`CLAUDE.md`、`bot.json`、Orca 自己的会话与设置；也不会替你创建 bot（bot 家目录不存在时跳过并提示）。

### 4.2 DSH：`install\dsh.ps1`

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File install\dsh.ps1 -Check
powershell -NoProfile -ExecutionPolicy Bypass -File install\dsh.ps1
```

DSH 没有 Orca 那种每 bot 一个家目录，所以草案只做三件稳的事：

| 目标 | 行为 |
|---|---|
| `<DSH_HOME>\workmode\roles\<role>\SOUL.md` | 渲染角色提示词供 preset / 自定义 agent 引用（旧文件备份 `*.bak-<时间戳>`） |
| `<DSH_SKILLS_DIR>\<id>\`（默认 `%USERPROFILE%\.agents\skills`） | 同步仓库里已有的技能；已存在的普通目录先备份到 `<DSH_HOME>\workmode\backup-<时间戳>\skills\`；**遇到已有 junction/symlink 直接跳过**，不冒险跟随 |
| `<DSH_HOME>\workmode\INSTALLED.json` | 安装记录 |

**刻意不做**（留待确认后再补）：

- 不改 DSH 的 `cordis.yml` / `cordis.patch.yml` / `.agent-presets\*`（各版本 DSH 配置格式不同，改坏会影响整个宿主）。
- 不自动注册 DSH 的 MCP server；`mcp-workbench.cmd` 已装到各 bot 的 `bin\`，DSH 侧请在确认格式后手动配置，或后续补进 `dsh.ps1`。
- DSH 侧要不要像 Orca 一样有“角色提示词自动注入”，取决于你用哪个 preset；`workmode\roles\*.md` 是原料。

### 4.3 环境变量一览（全部可选；显式参数优先）

| 变量 | 默认 | 说明 |
|---|---|---|
| `ORCA_HOME` | `%USERPROFILE%\.orca` | Orca 数据目录 |
| `DSH_HOME` | `%USERPROFILE%\.dsh` | DSH 数据目录 |
| `DSH_SKILLS_DIR` | `%USERPROFILE%\.agents\skills` | DSH 读取技能的目录（也可指向某 preset 的 `skillsDir`） |
| `WORKMODE_TARGETS` | `install\targets.local.json` → 否则 `targets.example.json` | 角色→bot 映射文件 |
| `WORKMODE_TOOLKIT` | 仓库同级 `..\_toolkit` | 工具链根目录 |
| `WORKMODE_NODE` | PATH 里的 `node` | node.exe |
| `WORKMODE_PYTHON` | 无 | 工作台 venv 的 python.exe |
| `WORKMODE_MCP_SERVER` | 无 | MCP `server.py` |
| `WORKMODE_ENGINE_PORT` | `8790` | 引擎端口 |

换机器 = 只改 `env.local.ps1`（和必要时的 `targets.local.json`），不改脚本、不改模板。

---

## 5. 当前状态（0.1.0）

| 项 | 状态 | 说明 |
|---|---|---|
| 四个角色提示词 | ✅ 已入仓 | 取自四个 bot 家目录 2026-12-20 现行 `SOUL.md`（非 `_toolkit\bots` 的 12-12 旧副本）；机器路径改 `{{TOOLKIT}}`，渲染回原文逐字节一致 |
| 技能（27 个） | ⏳ 已登记、未导入 | 正文含客户名/本机路径；按 `skills/README.md` 脱敏后再进仓库 |
| 启动器模板 12 个 | ✅ 已入仓 | `toolkit\bin\*.cmd.tmpl` |
| MCP 模板 | ✅ 已入仓 | `mcp\rea-workbench.template.json` |
| 任务 / 验收 / 复核 / 版本记录模板 | ✅ 已入仓 | `tasks\` |
| 记忆规则与模板 | ✅ 已入仓 | `memory\`（无客户数据） |
| 安装脚本 | 🟡 草案，已用合成目录测试 | 尚未对真实 bot 执行 |
| 工具代码本体（tools/spine/standards） | ⏳ 未发布 | 仍在 `_toolkit` 开发；发布条件见 `toolkit/README.md` |
| 远端私有仓库 | ⏳ 未建 | `git remote add origin <私有仓库URL>` 后 `git push -u origin main --tags` |

下一步待办（建议顺序）：

1. 建私有远端并首次推送（推前确认仓库是 Private、看一眼 `git log --stat`）。
2. `-Check` 后对 4 个 bot 逐个正式安装（先 `-Roles lead` 试一个，确认没问题再其余）。
3. 按 `skills/README.md` 脱敏导入技能（一次一两个，`manifest.json` 改 `ready`）。
4. 单独立项发布 `toolkit\tools`（先参数化、自检、脱敏）。
5. 确认 DSH 的 MCP 注册格式后补 `dsh.ps1`。

---

## 6. 每个项目记录 workmode 版本（质控证据）

开工时复制 `tasks\workmode-record.template.json` → `<项目根>\0_协同工作区\workmode-record.json`，填 `workmode_version`（本仓 `VERSION`）与 `workmode_commit`（`git rev-parse --short HEAD`）。  
中途升级另追加一条并写原因；历史项目不追改。这样每个项目当时用的提示词、清单、技能都能从 Git 历史原样还原——这本身就是一份可追溯的质量控制记录。

## 7. 日常 Git 与发版

```powershell
git status --short                 # 我改了哪些文件
git diff                           # 改了什么（逐行）
git switch -c change/<主题>        # 为一次改动开分支
git add <文件> ; git commit -m "<动词> <做了什么、为什么>"
git switch main ; git merge change/<主题>   # 团队协作推荐走私有远端 PR 评审后再合并
git log --oneline -10              # 最近改了什么
git show v0.1.0 --stat             # 某版本包含什么
```

发版（每次改变方法口径时）：

1. 改 `VERSION` 与 `CHANGELOG.md`（按 `CHANGELOG.md` 顶部的版本号规则）。
2. `git commit -m "release: workmode x.y.z"`。
3. `git tag -a vx.y.z -m "workmode x.y.z"`。
4. 推送（含 tag）：`git push origin main --tags`。
5. 通知全员：各机器拉取后重跑安装脚本（`-Check` → 正式）；新项目开工记录新版本。

回滚：首选 `git revert <sha>`（保留历史）；或从旧 tag 重新安装。**不要对已经共享的 `main` 强推重写历史**（清理泄露数据是唯一例外，按 `memory/policy.md` §6 由维护者执行）。

接远端（建好私有仓库后）：

```powershell
git remote add origin <私有仓库URL>
git push -u origin main
git push origin --tags
```

## 8. 去哪看什么

| 想知道 | 看 |
|---|---|
| 同事怎么上手 | `docs/onboarding.md` |
| 什么能记、什么不能记、保留多久 | `memory/policy.md` |
| 技能为什么还没进仓库、怎么脱敏导入 | `skills/README.md` |
| 启动器模板 / 工具链发布条件 | `toolkit/README.md` |
| MCP 模板与合并规则 | `mcp/README.md` |
| 派单 / 验收 / 复核怎么用 | `tasks/README.md`、`tasks/acceptance-criteria.md`、`tasks/review-checklist.md` |
| 每个角色干什么 | `roles/<role>/SOUL.md` |
