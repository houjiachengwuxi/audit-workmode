# audit-workmode

同事部署底稿和函证请使用[空白模板快速部署](templates/README.md)。当前仓库已开源：<https://github.com/houjiachengwuxi/audit-workmode>（Gitee 同步镜像）。

> 审计工作模式仓库（做法 3 · vendor-neutral）：把「怎么审」——**角色提示词、技能、工具入口、任务/验收/复核模板、记忆规则**——当作方法资产统一版本化。Orca、DSH 只是运行时，换宿主只改 `install\` 脚本，方法资产不丢。

| | |
|---|---|
| 位置 | GitHub 公开仓库：<https://github.com/houjiachengwuxi/audit-workmode>（Gitee 同步镜像；本地 clone 路径任意） |
| 当前版本 | 见 `VERSION` 与 `CHANGELOG.md` |
| 性质 | **公开开源**。客户数据、密钥、本机路径仍然严禁进仓库（见 §2/§3）；所有示例/模板已脱敏 |
| 包含 | 角色提示词、37 个技能、模板、安装/维护脚本，以及随仓库分发的审计运行时：`toolkit/`（工具链）、`workbench/`（年审引擎 + 规则）、`mcp/`（MCP server） |
| 不包含 | Orca / DSH 应用本体与账号、Python venv 二进制、客户账套/项目数据、`wp_corpus` 第三方模板语料（约 200 MB，可按需另放） |

---

## 0. 同事新机器：一键配置（0.4.0 起，0.5.0 增角色记忆种子）

> 前置：安装 Orca 并登录；在 Orca 里创建 7 个 Bot（名称与 `install\workmode.json` 一致，默认 Agent 选 DSH／DeepSeek Harness）：
> `财务报表审计的负责人`、`文档处理`、`底稿编制人`、`总审`、`计划与风险分析`、`底稿排版与交付`、`项目承揽`。

```powershell
git clone https://github.com/houjiachengwuxi/audit-workmode.git <本地目录>\audit-workmode
cd <本地目录>\audit-workmode
powershell -NoProfile -ExecutionPolicy Bypass -File install\bootstrap.ps1 -Check   # 先看检查与计划，不写入
powershell -NoProfile -ExecutionPolicy Bypass -File install\bootstrap.ps1           # 一键安装
```

`bootstrap.ps1` 依次完成：

1. 检查 Node.js ≥ 24.9（缺失时尝试 `winget` 安装 LTS），确认/安装 `@deepseek-ai/dsh@0.2.2-rc.5`；
2. 在 `workbench\.venv` 建 venv，安装 `requirements.lock.txt` 并 editable 安装工作台包；
3. 扫描 `%USERPROFILE%\.orca\bots\*\bot.json`，按 Bot 显示名生成 `install\targets.local.json`（角色→真实目录名，并带岗位导航链接）；
4. 生成 `install\env.local.ps1`（指向仓库内 `toolkit/`、`workbench/`、`mcp/`）与 `toolkit\config\engine.json` 模板；
5. 运行 `install\orca.ps1 -Check` → `install\orca.ps1` → `install\status.ps1`。

其中 `orca.ps1` 还会把 `memory/roles/<role>/` 里的**角色层通用方法种子**写入 Bot：仅当该 Bot 的 `MEMORY.md` 与 `memory/` 都还没有实际内容（新 Bot 或记忆为空）时才复制；已有任何记忆就整体跳过，绝不覆盖或删改。需要禁用时给 `orca.ps1`（或 `bootstrap.ps1`）加 `-NoMemory`。

完成后设置项目账套：编辑 `toolkit\config\engine.json` 的 `source`（也可重跑 bootstrap 加 `-Source "<账套路径>"`），再启动引擎 `bin\engine-up.cmd`（或 `bin\wb.cmd` 相关技能会按需拉起）。

可选项：只在同事本机用文件/模板类技能时不需要 `wp_corpus`；要模板原型匹配时把原机器的 `workbench\workbench\rules\wp_corpus`（约 200 MB）放到同路径即可，已被 `.gitignore` 忽略。

> 凭据（Orca 账号、模型 API key）永远只放本机/环境变量/被忽略的 `.env` 或 `.credentials.yaml`，不要发到仓库或聊天记录。模型配置在 DSH/Orca 侧完成。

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
│   ├── reviewer/SOUL.md        #   总审
│   ├── planner/SOUL.md         #   计划与风险分析
│   ├── delivery/SOUL.md        #   底稿排版与交付
│   └── engagement/SOUL.md      #   项目承揽（业务约定书/报价函，2026-12-23 新增）
├── skills/                     # 审计技能（每个 <id>/SKILL.md），37 个已脱敏入仓
│   ├── README.md               #   脱敏记录 + 新增/修改技能自查清单
│   └── manifest.json           #   37 个技能登记（status 全部 ready）+ 默认归属角色
├── toolkit/                    # 随仓库分发的审计工具链与启动器源
│   ├── README.md               #   工具链说明 / 本地专用文件 / 编码坑
│   ├── tools/ standards/ contracts/  # 引擎/门禁/导出/标准资料/契约
│   ├── config/engine.example.json    # 项目引擎配置模板（engine.json 本地忽略）
│   ├── engagement.py           #   项目承揽：模板校验、字段校验、渲染、PDF、关键词分类
│   ├── test_engagement.py      #   项目承揽虚构数据测试
│   └── bin/*.cmd.tmpl          #   启动器模板（占位符版）
├── workbench/                  # 年审智能工作台引擎 + 规则 + 锁定依赖
├── mcp/                        # rea-workbench MCP server 源码 + 模板
│   ├── server.py service.py ...      # MCP stdio server / schema / tools / client
│   ├── rea-workbench.template.json   # Orca .orca\bot-tools.json 形态的 MCP 配置模板
│   └── README.md
├── tasks/                      # 母版：任务模板、验收标准、复核清单
│   ├── dispatch-envelope.template.json   # 9 字段派单信封
│   ├── unit.template.json                # 作业单元 unit
│   ├── engagement-intake.template.json   # 项目承揽《委托信息确认单》模板
│   ├── acceptance-criteria.md            # 门禁 / 通用验收 / 角色验收 / 必须停
│   ├── review-checklist.md               # 一级复核 + 二三級/终审清单 + 一票否决
│   ├── workmode-record.template.json     # 每个项目的“所用 workmode 版本”记录
│   └── README.md
├── memory/                     # 规则、模板与角色层种子（不放客户数据/真实项目记忆）
│   ├── policy.md               # 什么能记 / 不能记 / 保留多久（先读）
│   ├── MEMORY.template.md
│   ├── roles/<role>/           # 7 个角色的脱敏通用经验种子（MEMORY.md + 专题 .md）
│   ├── README.md
│   └── .gitignore              # 除上述文件与 roles 种子外全部挡在 Git 外
├── templates/                  # 空白模板（已脱敏、参数化）
│   ├── README.md               # 空白模板快速部署
│   ├── donglin/                # 东林底稿系统三套母版、空白模板与函证模板
│   └── engagement/             # 项目承揽约定书/报价函参数化模板 + manifest（含 reference 先例稿）
├── install/
│   ├── workmode.json           # 角色 → 提示词 → 默认技能集合
│   ├── targets.example.json    # 角色 → Orca bot 目录映射示例（复制为 targets.local.json）
│   ├── env.example.ps1         # 本机环境变量示例（复制为 env.local.ps1，已被忽略）
│   ├── _common.ps1             # 安装 / 维护脚本共用函数
│   ├── bootstrap.ps1           # 新机器一键配置（0.4.0 起）
│   ├── orca.ps1                # Orca 安装脚本（0.2.0 起已对真实 bot 执行）
│   ├── dsh.ps1                 # DSH 安装脚本【草案】
│   ├── update.ps1              # 一键更新：pull → 安装（§4.4）
│   ├── preflight.ps1           # 提交前自查：客户/机构词、邮箱、密钥、本机盘符路径、敏感/二进制文件
│   ├── preflight.rules.json    # 自查规则（本机追加放 preflight.rules.local.json，已被忽略）
│   ├── release.ps1             # 发版：校验 → 打 tag → 推 main 与 tag
│   └── status.ps1              # 对账：各 bot 已装版本 vs 仓库版本
├── .githooks/
│   └── pre-commit              # 调 install\preflight.ps1；启用：git config core.hooksPath .githooks
├── docs/
│   ├── onboarding.md           # 给非技术同事的一页上手说明
│   └── engagement.md           # 项目承揽 Bot（业务约定书/报价函）操作手册
├── .gitignore                  # 密钥 / 客户文件 / 本机配置兜底
└── .gitattributes              # LF 入库，.cmd 成品 CRLF
```

---

## 2. 三条红线

1. **客户数据不进仓库**：客户名、金额、账套、底稿、影像、报告、项目路径、结论——统统只在项目本地。真实记忆按项目本地生成，政策见 `memory/policy.md`。
2. **密钥不进仓库**：API Key、密码、Cookie、Token、私钥。模板只留环境变量占位；`*.local.ps1` / `*.local.json` 已被忽略。**示例文件里也不写真实密钥。**
3. **公开但绝不泄露**：GitHub 仓库为 Public（开源，便于同事 clone）；Gitee 同步镜像可保持私有或受控。推送前仍必须做 `memory/policy.md` §7 的 30 秒自查与 preflight；客户数据、密钥、个人路径一律不得提交。

---

## 3. 占位符约定

模板里只写占位符，安装脚本在渲染时替换；**渲染只发生在目标机器上**，仓库里永远没有真实本机路径。

| 占位符 | 含义 | 取值来源 | 缺值时的行为 |
|---|---|---|---|
| `{{TOOLKIT}}` | 仓库内 `toolkit` 绝对路径 | `WORKMODE_TOOLKIT`；未设时取仓库 `toolkit\`（无则回退同级 `..\_toolkit`） | 若仍为空/不存在 → 脚本直接报错退出 |
| `{{NODE}}` | `node.exe` 绝对路径 | `WORKMODE_NODE`；未设则取 PATH 里的 `node` | 跳过需要 node 的启动器 |
| `{{PYTHON}}` | 工作台 venv 的 `python.exe` | `WORKMODE_PYTHON`（默认仓库内 `workbench\.venv\Scripts\python.exe`，由 bootstrap 建） | 跳过需要 Python 的启动器；技能文档里保留原样并告警 |
| `{{MCP_SERVER}}` | MCP `server.py` 绝对路径 | `WORKMODE_MCP_SERVER`（默认仓库内 `mcp\server.py`） | 跳过 MCP 启动器与 MCP 配置 |
| `{{ENGINE_PORT}}` | 引擎端口（默认 `8790`） | `WORKMODE_ENGINE_PORT` | 用默认值 |
| `{{BOT_HOME}}` | 目标 bot 家目录（DSH 安装时为 `DSH_SKILLS_DIR` 的上级，若该目录叫 `skills`） | 安装脚本计算 | 仅用于 `mcp/rea-workbench.template.json` 与技能文档 |
| `{{WORKBENCH}}` | 工作台工程目录绝对路径 | `WORKMODE_WORKBENCH`（默认仓库内 `workbench`） | 仅用于技能文档；缺值保留原样并告警 |
| `{{REA_HOME}}` | 工作区根目录绝对路径 | `WORKMODE_REA_HOME`（默认仓库根目录；其下含 `mcp\`、`workbench\`） | 仅用于技能文档；缺值保留原样并告警 |

约定：安装用占位符是 `{{UPPER_SNAKE}}`；给人填的模板槽位用 `<说明>`，两套不要混用。

已知机器相关点：`roles/*/SOUL.md`、`toolkit/bin/*.cmd.tmpl`、`mcp/rea-workbench.template.json` 以及 `skills/` 下的文档/脚本里原本写死的本机路径（`E:\...\_toolkit`、`D:\...`、`C:\Users\<user>\...` 等）都已统一写成占位符；安装时渲染回真实路径，**仓库里没有真实机器路径**。技能文档里的占位符若因对应环境变量没设而未解析，安装输出会打印 `! skills\<id>: unresolved placeholders ...` 并计入 `placeholder_warnings`。

---

## 4. 安装脚本（草案，先 `-Check`）

> **状态**：两个脚本已用合成临时目录验证过 `-Check` 与完整写入路径；0.2.0 起对 4 个真实 Orca bot 执行安装（结果见 `workmode-installed.json`）。正式跑之前仍建议先看 `-Check` 的计划输出，并保留好备份（脚本自动留 `.bak-<时间戳>`）。

准备本机环境：新机器直接运行 §0 的 `install\bootstrap.ps1` 即可；也可手工 `Copy-Item install\env.example.ps1 install\env.local.ps1`（默认已指向仓库内运行时，无需改路径）后 `. .\install\env.local.ps1`。

### 4.1 Orca：`install\orca.ps1`

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File install\orca.ps1 -Check                 # 只看计划，不写任何文件
powershell -NoProfile -ExecutionPolicy Bypass -File install\orca.ps1 -Roles lead -Check     # 只看某个角色
powershell -NoProfile -ExecutionPolicy Bypass -File install\orca.ps1 -Roles lead            # 正式安装单个角色（建议第一个先这样）
powershell -NoProfile -ExecutionPolicy Bypass -File install\orca.ps1                        # 按 targets 装全部已映射角色
```

按 `install\targets.local.json`（没有则用 `targets.example.json`）找到 `<bot home>` = `%ORCA_HOME%\bots\<bot-id>`，对每个角色做 6 件事：

| 步骤 | 目标 | 行为 | 已有文件 |
|---|---|---|---|
| 1 | `<bot home>\SOUL.md` | 渲染 `roles\<role>\SOUL.md` | 内容不同则先备份为 `SOUL.md.bak-<时间戳>` 再写 |
| 2 | `<bot home>\skills\<id>\` | 同步 `install\workmode.json` 里该角色归属的技能（37 个已全部入仓）；**复制时渲染技能文本里的占位符**；未解析占位符告警 | 整个技能夹删除后重拷（安全删除 junction 本身，不跟进目标） |
| 3 | `<bot home>\.agents\skills`、`.claude\skills` | 每个文件夹一个整目录 junction → `..\skills`（沿用 `deploy-bots.ps1` 验证过的布局） | 已是指向同处的 junction 则跳过 |
| 4 | `<bot home>\bin\<name>.cmd` | 从 `toolkit\bin\*.cmd.tmpl` 渲染；缺占位符值的启动器跳过并提示 | 内容相同不重写；`.cmd` 用 ANSI（936/GBK）写 |
| 5 | `<bot home>\.orca\bot-tools.json` | **合并** `rea-workbench` 这一个 server，保留其它 server；变更前备份 `bot-tools.json.bak-<时间戳>` | 只在 `mcp-workbench.cmd` 可生成（有 python + MCP server）时做 |
| 6 | `<bot home>\MEMORY.md` + `memory\*.md` | 仅当 Bot 的 `MEMORY.md` 与 `memory\` 都没有实际内容时，复制 `memory\roles\<role>\` 种子（`MEMORY.md` 落根目录，其余落 `memory\`）；已有内容整体跳过 | 有实际记忆跳过不覆盖；空脚手架覆盖前也留 `.bak-<时间戳>`；`-NoMemory` 可禁用 |

另外写 `<bot home>\.orca\workmode-installed.json`：记录本次安装的 `workmode_version`、`workmode_commit`、时间、已装技能、启动器清单、MCP 是否更新、记忆种子状态（`memory_seed` 与文件清单）。  
**记忆**：只在空记忆 Bot 上种入通用经验；已有 `MEMORY.md` 或 `memory\` 实际内容的 Bot 一律不动（不覆盖、不合并、不删除）。  
**不碰**：`AGENTS.md`、`CLAUDE.md`、`bot.json`、Orca 自己的会话与设置；也不会替你创建 bot（bot 家目录不存在时跳过并提示）。

### 4.2 DSH：`install\dsh.ps1`

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File install\dsh.ps1 -Check
powershell -NoProfile -ExecutionPolicy Bypass -File install\dsh.ps1
```

DSH 没有 Orca 那种每 bot 一个家目录，所以草案只做三件稳的事：

| 目标 | 行为 |
|---|---|
| `<DSH_HOME>\workmode\roles\<role>\SOUL.md` | 渲染角色提示词供 preset / 自定义 agent 引用（旧文件备份 `*.bak-<时间戳>`） |
| `<DSH_SKILLS_DIR>\<id>\`（默认 `%USERPROFILE%\.agents\skills`） | 同步该目录下已入仓的技能（复制时渲染占位符）；已存在的普通目录先备份到 `<DSH_HOME>\workmode\backup-<时间戳>\skills\`；**遇到已有 junction/symlink 直接跳过**，不冒险跟随 |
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
| `WORKMODE_TOOLKIT` | 仓库内 `toolkit`（回退同级 `..\_toolkit`） | 工具链根目录 |
| `WORKMODE_NODE` | PATH 里的 `node` | node.exe |
| `WORKMODE_PYTHON` | 仓库内 `workbench\.venv\Scripts\python.exe` | 工作台 venv 的 python.exe |
| `WORKMODE_MCP_SERVER` | 仓库内 `mcp\server.py` | MCP server.py |
| `WORKMODE_ENGINE_PORT` | `8790` | 引擎端口 |
| `WORKMODE_WORKBENCH` | 仓库内 `workbench` | 工作台工程目录（渲染 `{{WORKBENCH}}`） |
| `WORKMODE_REA_HOME` | 仓库根目录 | 工作区根目录（渲染 `{{REA_HOME}}`，其下含 `mcp\`） |

换机器 = 只改 `env.local.ps1`（和必要时的 `targets.local.json`），不改脚本、不改模板。

### 4.4 维护脚本（0.3.0 起）

§4.1 / §4.2 的手工步骤可被下面 4 个脚本代替；都在 `install\` 下，都支持 `-Check`（只看计划，不写不改）。

| 脚本 | 做什么 | 常用命令 |
|---|---|---|
| `update.ps1` | 载入 `env.local.ps1` → `git fetch` + `git pull --ff-only` → `orca.ps1 -Check` → 正式安装；有未提交改动且确实需要拉取时拒绝拉取，fetch 失败（离线）时跳过拉取直接安装当前检出 | `powershell -NoProfile -ExecutionPolicy Bypass -File install\update.ps1 -Check`（去掉 `-Check` 执行；可选 `-Roles lead`、`-NoPull`） |
| `preflight.ps1` | 扫已暂存的新增行与变更文件名：客户/机构词、邮箱、密钥、本机盘符路径、敏感/二进制新文件；命中即拦截 | 每台机器启用一次：`git config core.hooksPath .githooks`；手工全量：`... -File install\preflight.ps1 -All` |
| `release.ps1` | 校验：`main` 分支、工作区干净、tag 尚不存在、`VERSION` 大于上一 tag、`CHANGELOG.md` 含本版且 `[Unreleased]` 为空 → 打注解 tag → 推 `main` 与 tag | `... -File install\release.ps1 -Check`（去掉 `-Check` 执行；`-NoPush` 只打 tag） |
| `status.ps1` | 读每个 bot 的 `.orca\workmode-installed.json` 与仓库 `VERSION`/HEAD 对比，列出 CURRENT / STALE / NOT-INSTALLED / NO-BOT | `... -File install\status.ps1` |

- 规则在 `install\preflight.rules.json`（可改）；本机追加的客户名黑名单放 `install\preflight.rules.local.json`（同结构，`rules` 与 `allow_files` 追加，已被忽略）。
- 被拦截时逐条看命中行；确属通用措辞（如准则原文的机构用词）或规则文档示例，才可 `git commit --no-verify` 一次性绕过。
- `release.ps1` 只做“打 tag + 推送”；改 `VERSION` 与 `CHANGELOG.md` 并提交到 `main` 仍由人做（见 §7）。

---

## 5. 当前状态

| 项 | 状态 | 说明 |
|---|---|---|
| 四个角色提示词 | ✅ 已入仓 | 取自四个 bot 家目录 2026-12-20 现行 `SOUL.md`；机器路径改 `{{TOOLKIT}}`，本所模板名改 `所内底稿模板`（3 处）；其余同现行版 |
| 角色提示词（7 个） | ✅ 已入仓 | 2026-12-23 新增 `engagement`（项目承揽，业务约定书/报价函） |
| 技能（37 个） | ✅ 已脱敏入仓 | 27 个原有 + 2026-12-23 新增 `audit-engagement` + 2026-12-24 新增 `audit-wanglai-binghu`、`letter-dual-block-sop` + 2026-12-25 新增 `judicial-accounting-appraisal`；详见 `skills\README.md` |
| 启动器模板 12 个 | ✅ 已入仓 | `toolkit\bin\*.cmd.tmpl` |
| MCP 模板 | ✅ 已入仓 | `mcp\rea-workbench.template.json` |
| 任务 / 验收 / 复核 / 版本记录模板 | ✅ 已入仓 | `tasks\` |
| 记忆规则、模板与角色种子 | ✅ 已入仓（种子 0.5.0 起） | `memory\` 只含政策/模板与脱敏种子；7 个角色种子在 `memory\roles\<role>\`，仅空记忆 Bot 安装时种入，不覆盖已有记忆 |
| 安装脚本 | ✅ 已对真实 bot 执行（0.2.0 起） | 安装脚本已扩展：技能复制时渲染 `{{占位符}}` |
| 维护脚本（update / preflight / release / status） | ✅ 已入仓（0.3.0 起） | 见 §4.4；`.githooks/pre-commit` 需每台机器 `git config core.hooksPath .githooks` 启用 |
| 工具与运行时（toolkit/workbench/mcp） | ✅ 已入仓（0.4.0 起） | `toolkit/`（tools/standards/contracts/bin）、`workbench/`（引擎+规则+锁定依赖）、`mcp/`（server 源码）随公开仓库分发；`wp_corpus` 200MB 第三方模板语料除外 |
| 新机器一键配置 | ✅ `install\bootstrap.ps1`（0.4.0 起） | `-Check` 预览；自动检查 Node/DSH、建 venv、装依赖、识别 7 个 Bot、生成 targets/env、执行 orca.ps1 → status |
| 远端仓库 | ✅ GitHub **Public** + Gitee 同步 | GitHub: <https://github.com/houjiachengwuxi/audit-workmode>；新机器 clone 后跑 `bootstrap.ps1` 即可 |

下一步待办（建议顺序）：

1. 同事机器：`git clone` → 安装/登录 Orca 并创建 7 个 Bot → 跑 `install\bootstrap.ps1 -Check` 再正式；之后每次更新只需 `install\update.ps1`（或 `git pull` 后重跑 `bootstrap.ps1`）。
2. 新项目开工时写 `workmode-record.json`（见 §6）；已开的项目补记。
3. 如需要模板原型匹配，把原 `workbench\workbench\rules\wp_corpus` 另行拷到新机同路径（不入公开仓库）。
4. 确认 DSH 的 MCP 注册格式后补 `dsh.ps1`；如要在 DSH 全局技能目录也装一份技能，跑 `dsh.ps1 -Check` 确认后正式执行。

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
git show v0.2.0 --stat             # 某版本包含什么
```

> 0.3.0 起：提交前自查由 `.githooks/pre-commit` 自动调 `install\preflight.ps1`（先 `git config core.hooksPath .githooks` 启用一次）；拉取 + 安装用 `install\update.ps1`（§4.4）。

发版（每次改变方法口径时）：

1. 在 `main` 上改 `VERSION` 与 `CHANGELOG.md`（按 `CHANGELOG.md` 顶部的版本号规则；把 `[Unreleased]` 的内容移到新版本标题下并清空它）。
2. `git commit -m "release: workmode x.y.z"`。
3. `install\release.ps1 -Check` → 去掉 `-Check` 执行：校验通过后打注解 tag `vx.y.z`，推 `origin main` 与 tag（等价于手工 `git tag -a` + `git push origin main --tags`）。
4. 通知全员：各机器跑 `install\update.ps1`（先 `-Check`）；用 `install\status.ps1` 看谁还没更新；新项目开工记录新版本（§6）。

回滚：首选 `git revert <sha>`（保留历史）；或从旧 tag 重新安装。**不要对已经共享的 `main` 强推重写历史**（清理泄露数据是唯一例外，按 `memory/policy.md` §6 由维护者执行）。

远端已公开（GitHub `origin` = <https://github.com/houjiachengwuxi/audit-workmode>，Public；Gitee 同步镜像）。新机器首次取用：

```powershell
git clone https://github.com/houjiachengwuxi/audit-workmode.git <本地目录>\audit-workmode
cd <本地目录>\audit-workmode
git config core.hooksPath .githooks                               # 启用提交前自查
powershell -NoProfile -ExecutionPolicy Bypass -File install\bootstrap.ps1 -Check
powershell -NoProfile -ExecutionPolicy Bypass -File install\bootstrap.ps1
```

## 8. 去哪看什么

| 想知道 | 看 |
|---|---|
| 同事怎么上手 | `docs/onboarding.md` |
| 什么能记、什么不能记、保留多久 | `memory/policy.md` |
| 技能怎么脱敏导入、改技能自查清单 | `skills/README.md` |
| 启动器模板 / 工具链发布条件 | `toolkit/README.md` |
| MCP 模板与合并规则 | `mcp/README.md` |
| 派单 / 验收 / 复核怎么用 | `tasks/README.md`、`tasks/acceptance-criteria.md`、`tasks/review-checklist.md` |
| 每个角色干什么 | `roles/<role>/SOUL.md` |
| 日常更新 / 发版 / 提交前自查 / 看谁没更新 | `install\update.ps1`、`release.ps1`、`preflight.ps1`、`status.ps1`（§4.4） |
| 项目承揽 Bot（业务约定书/报价函）怎么用 | `docs/engagement.md`、`skills/audit-engagement/SKILL.md`、`templates/engagement/README.md` |
