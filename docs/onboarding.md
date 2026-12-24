# 上手说明（onboarding）

> 给审计同事的一页纸。不需要懂 Git 命令也能用；维护者部分另见文末。

## 1. 这是什么

我们把作业方法——每个角色怎么想、怎么审、怎么复核——放在 GitHub 公开仓库 `audit-workmode` 里统一维护。仓库同时自带审计运行时（工具链、年审工作台引擎、MCP server），新电脑克隆后可以一键配置 Orca。你电脑上的 Orca / DSH 是执行宿主；仓库更新后重新安装一次即可。

**你要记住的就三件事：**

1. **干活照旧**：找对应的 bot（负责人 / 文档处理 / 底稿编制人 / 总审 等）开工。它们现在的做事口径就来自这个仓库。
2. **每个项目记一个版本号**：开工时让负责人 bot 在 `<项目根>\0_协同工作区\workmode-record.json` 记下 `workmode_version`（如 `0.5.0`）与 `workmode_commit`。收尾复核时确认它在。这是我们的质控/追溯证据。
3. **这个仓库只放“方法 + 通用运行时”，不放“客户的东西”**：任何客户名称、金额、账套、底稿、影像、账号密码，都不许放进来；也**不要直接在这里改模板**——发现模板有问题，告诉维护者。

## 2. 新电脑一键配置（Windows）

前置：

- 安装 Orca 并登录（安装包或官网链接由维护者提供）。
- 在 Orca 里创建 7 个 Bot，名称必须一致，默认 Agent 选 DSH / DeepSeek Harness：
  `财务报表审计的负责人`、`文档处理`、`底稿编制人`、`总审`、`计划与风险分析`、`底稿排版与交付`、`项目承揽`。
- 模型通道与 API key 在 DSH / Orca 侧按维护者给的凭据配置好；**不要把 key 写到仓库或聊天记录**。

```powershell
git clone https://github.com/houjiachengwuxi/audit-workmode.git <本地目录>\audit-workmode
cd <本地目录>\audit-workmode
powershell -NoProfile -ExecutionPolicy Bypass -File install\bootstrap.ps1 -Check   # 先看检查与计划
powershell -NoProfile -ExecutionPolicy Bypass -File install\bootstrap.ps1           # 一键安装
```

`bootstrap.ps1` 会：

1. 检查 Node.js ≥ 24.9，并确认/安装 DSH CLI `0.2.2-rc.5`；
2. 在 `workbench\.venv` 建虚拟环境、安装锁定 Python 依赖与工作台包；
3. 读取 `%USERPROFILE%\.orca\bots\*\bot.json`，按 Bot 名称生成 `install\targets.local.json`；
4. 生成 `install\env.local.ps1` 与 `toolkit\config\engine.json`；
5. 运行 `install\orca.ps1 -Check` → 正式安装 → `install\status.ps1`。

其中若某个 Bot 还没有任何实际记忆（新 Bot 或 `MEMORY.md`/`memory\` 为空），安装脚本会种入该角色的通用方法经验种子（`memory\roles\<role>\`，已脱敏）；已有记忆的 Bot 一律跳过、不覆盖。加 `-NoMemory` 可禁用。

配置完成后，把项目账套路径填进 `toolkit\config\engine.json` 的 `source`（也可重跑 `bootstrap.ps1 -Source "<账套路径>"`）。之后按技能说明使用 `bin\engine.cmd`、`bin\gates.cmd` 等；模型/账套数据始终只在本机。

## 3. 你可以做 / 不要做

| 可以做 | 不要做 |
|---|---|
| 向负责人 bot 提需求、收结论、按清单复核 | 把客户文件拖进这个仓库，或在文档里写客户名/金额 |
| 把模板问题、改进建议发给维护者 | 自己直接改仓库里的 `roles/`、`tasks/`、`skills/` |
| 让负责人把本项目用的版本记进 `workmode-record.json` | 改已经归档项目的记录，让它“看起来”是新版本 |

## 4. 常见问题

- **我电脑上的 bot 和新版本不一致怎么办？** 在仓库目录跑 `install\update.ps1`（先 `-Check` 看计划，再去掉 `-Check` 执行）。首次或环境缺依赖时先跑 `install\bootstrap.ps1 -Check` 看缺什么。
- **换电脑了怎么办？** 新电脑按 §2 执行一次 `bootstrap.ps1`；一般不需要手工拷旧机器的任何目录。旧机器的 `install\env.local.ps1` / `targets.local.json` 属于本机配置，不要带客户信息。
- **我可以在自己机器上写笔记/记忆吗？** 可以，但只写本机、只写换项目仍成立的方法经验；客户事实写进项目包自己的目录。参考规则：`memory/policy.md`。新 Bot 会自带一份脱敏的角色通用经验种子；已有记忆后安装脚本不会覆盖。
- **客户资料放哪里？** 永远只在项目包（你的项目文件夹 / 所内系统）里；这个仓库不会、也不能存它们。
- **离职或换电脑？** 联系维护者：项目记忆随项目归档；本机临时记忆与客户副本按 `memory/policy.md` 清理；不要私自带走到个人网盘/笔记。
- **为什么仓库公开了？** 为了同事能直接 `git clone` 并按仓库内容一键配置 Orca。仓库只放脱敏后的方法/模板/通用运行时，绝不包含客户数据、密钥或真实账套。若发现任何敏感内容，请立即通知维护者处理。

---

## 5. 维护者一页纸

### 改东西的流程

```powershell
git status --short                    # 先看工作区
git switch -c change/<主题>           # 开分支
# 改 roles / tasks / skills / ...
git diff                              # 逐行看，确认没有客户信息/密钥/本机路径
git add <文件>; git commit -m "<做了什么、为什么>"   # 提交时 hook 自动跑 preflight.ps1，命中即拦
# push 分支 → GitHub 上开 PR → 同事评审 → 合并到 main
```

- 启用一次（每台机器）：`git config core.hooksPath .githooks`。没启用也能手工跑 `install\preflight.ps1 -All`。
- 被拦截：逐条看命中行；只有通用措辞/示例才可 `git commit --no-verify` 绕过。
- 随仓运行时（`toolkit/tools`、`toolkit/standards`、`workbench/workbench/rules`）已做人工脱敏与扫描；`preflight.rules.json` 的 `exempt_prefix_rules` 仅对这些参考/规则资产豁免实体词/路径正则，密钥、邮箱等规则仍对全仓生效。修改这些目录前仍需先做脱敏扫描。

改了提示词或清单属于影响全员口径的变更：**评审后再合并**。合并后：

1. 升 `VERSION`（规则见 `CHANGELOG.md` 顶部），把 `[Unreleased]` 内容移到新版本标题下，`git commit`。
2. 在 `main` 上跑 `install\release.ps1`（先 `-Check`）：校验通过后打 tag `v<版本>` 并推 `origin main` 与 tag（Gitee 需另行同步推送）。
3. 通知大家更新（`install\update.ps1`）；新项目用新版本，在做项目不追改记录（中途升级单独追加一条并写原因）。

### 安装 / 更新到本机

```powershell
# 新机器
powershell -NoProfile -ExecutionPolicy Bypass -File install\bootstrap.ps1 -Check
powershell -NoProfile -ExecutionPolicy Bypass -File install\bootstrap.ps1

# 已配置机器（只更新方法资产）
powershell -NoProfile -ExecutionPolicy Bypass -File install\update.ps1 -Check
powershell -NoProfile -ExecutionPolicy Bypass -File install\update.ps1
```

也可以分步手工跑：

```powershell
. .\install\env.local.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File install\orca.ps1 -Check             # 先看计划
powershell -NoProfile -ExecutionPolicy Bypass -File install\orca.ps1 -Roles lead        # 先装一个角色验证
powershell -NoProfile -ExecutionPolicy Bypass -File install\orca.ps1                    # 再装其余
powershell -NoProfile -ExecutionPolicy Bypass -File install\dsh.ps1 -Check              # DSH 侧同样先看
```

- `install\targets.local.json` 由 `bootstrap.ps1` 自动生成（按 Bot 名称匹配）；如手工改角色映射，改这个文件（已被忽略）。
- 仓库内 `toolkit/`、`workbench/`、`mcp/` 是运行时；`install\env.example.ps1` 默认按 clone 目录相对定位，通常无需修改；如 venv/Orca 放在别处，复制为 `env.local.ps1` 后改路径。
- 每个 bot 家目录会留下 `.orca\workmode-installed.json`，写着你装的版本与 commit；核对“这台机器用的哪版”看它。
- `SOUL.md`、`bot-tools.json` 被改写前会自动留 `.bak-<时间戳>` 备份。
- 安装脚本只在 Bot 没有任何实际记忆时种入角色记忆种子；**已有记忆不会被覆盖、合并或删除**。`AGENTS.md`、`bot.json`、Orca 设置不会被改动。
- 200MB 第三方底稿模板语料 `workbench\workbench\rules\wp_corpus` 不在公开仓库；核心引擎/MCP 读取不依赖它，需要模板原型匹配时由维护者另行交付放入即可。

### 红线（维护者守则）

- 提交前自查已做成 hook（`install\preflight.ps1`）；手工全量再扫一遍用 `preflight.ps1 -All`；宁可不推，不冒险。
- 仓库是**公开开源**的；任何客户数据、账号密码、API key、本机绝对路径、内部私有文件资料都不许进入仓库或历史提交。
- 发现敏感内容已进仓库或已推送：按 `memory/policy.md` §6 处理（停推、轮换凭据、清历史、复盘），不要只删当前文件。
- 当前未完成项见根目录 `README.md` §5。
