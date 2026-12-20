# 上手说明（onboarding）

> 给审计同事的一页纸。不需要懂 Git 命令也能用；维护者部分另见文末。

## 1. 这是什么

我们把自己的作业方法——每个角色怎么想、怎么审、怎么复核——放在一个共享仓库 `audit-workmode` 里统一维护。你电脑上的 Orca / DSH 只是执行它；仓库更新后由维护者发通知，大家重新安装一次即可。

**你要记住的就三件事：**

1. **干活照旧**：找对应的 bot（负责人 / 文档处理 / 底稿编制人 / 总审）开工。它们现在的做事口径就来自这个仓库。
2. **每个项目记一个版本号**：开工时让负责人 bot 在 `<项目根>\0_协同工作区\workmode-record.json` 记下 `workmode_version`（如 `0.2.1`）与 `workmode_commit`。收尾复核时确认它在。这是我们的质控/追溯证据。
3. **这个仓库只放“方法”，不放“客户的东西”**：任何客户名称、金额、账套、底稿、影像、账号密码，都不许放进来；也**不要直接在这里改模板**——发现模板有问题，告诉维护者。

## 2. 你可以做 / 不要做

| 可以做 | 不要做 |
|---|---|
| 向负责人 bot 提需求、收结论、按清单复核 | 把客户文件拖进这个仓库，或在文档里写客户名/金额 |
| 把模板问题、改进建议发给维护者 | 自己直接改仓库里的 `roles/`、`tasks/`、`skills/` |
| 让负责人把本项目用的版本记进 `workmode-record.json` | 改已经归档项目的记录，让它“看起来”是新版本 |

## 3. 常见问题

- **我电脑上的 bot 和新版本不一致怎么办？** 跑 `install\update.ps1`（先 `-Check` 看计划，再去掉 `-Check` 执行）；找不到命令或环境没配好就找维护者。换机时把 `install\env.local.ps1` 里那几个本机路径换成新机器路径即可。
- **我可以在自己机器上写笔记/记忆吗？** 可以，但只写本机、只写方法经验；客户事实写进项目包自己的目录。参考规则：`memory/policy.md`。
- **客户资料放哪里？** 永远只在项目包（你的项目文件夹 / 所内系统）里；这个仓库不会、也不能存它们。
- **离职或换电脑？** 联系维护者：项目记忆随项目归档；本机临时记忆与客户副本按 `memory/policy.md` 清理；不要私自带走到个人网盘/笔记。

---

## 4. 维护者一页纸

### 改东西的流程

```powershell
cd E:\5_auditpine\audit-workmode
git status --short                    # 先看工作区
git switch -c change/<主题>           # 开分支
# 改 roles / tasks / skills / ...
git diff                              # 逐行看，确认没有客户信息/密钥/本机路径
git add <文件>; git commit -m "<做了什么、为什么>"   # 提交时 hook 自动跑 preflight.ps1，命中即拦
# push 分支 → 私有远端上发 PR → 同事评审 → 合并到 main
```

- 启用一次（每台机器）：`git config core.hooksPath .githooks`。没启用也能手工跑 `install\preflight.ps1 -All`。
- 被拦截：逐条看命中行；只有通用措辞/示例才可 `git commit --no-verify` 绕过。

改了提示词或清单属于影响全员口径的变更：**评审后再合并**。合并后：

1. 升 `VERSION`（规则见 `CHANGELOG.md` 顶部），把 `[Unreleased]` 内容移到新版本标题下，`git commit`。
2. 在 `main` 上跑 `install\release.ps1`（先 `-Check`）：校验通过后打 tag `v<版本>` 并推 `origin main` 与 tag。
3. 通知大家更新（`install\update.ps1`）；新项目用新版本，在做项目不追改记录（中途升级单独追加一条并写原因）。

### 安装 / 更新到本机

```powershell
Copy-Item install\env.example.ps1 install\env.local.ps1   # 仅第一次：按本机改路径（无密钥）
powershell -NoProfile -ExecutionPolicy Bypass -File install\update.ps1 -Check   # 一键：pull + 计划
powershell -NoProfile -ExecutionPolicy Bypass -File install\update.ps1          # 一键：pull + 正式安装
```

也可以分步手工跑（`update.ps1` 内部就是这些）：

```powershell
. .\install\env.local.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File install\orca.ps1 -Check             # 先看计划
powershell -NoProfile -ExecutionPolicy Bypass -File install\orca.ps1 -Roles lead        # 先装一个角色验证
powershell -NoProfile -ExecutionPolicy Bypass -File install\orca.ps1                    # 再装其余
powershell -NoProfile -ExecutionPolicy Bypass -File install\dsh.ps1 -Check              # DSH 侧同样先看
```

- 改角色 ↔ bot 映射：复制 `install\targets.example.json` 为 `install\targets.local.json` 后改（后者不进 Git）。
- 每个 bot 家目录会留下 `.orca\workmode-installed.json`，写着你装的版本与 commit；核对“这台机器用的哪版”看它。
- `SOUL.md`、`bot-tools.json` 被改写前会自动留 `.bak-<时间戳>` 备份。
- 安装脚本**不会**动 `memory\`、`MEMORY.md`、`bot.json`、Orca 设置。

### 红线（维护者守则）

- 提交前自查已做成 hook（`install\preflight.ps1`）；手工全量再扫一遍用 `preflight.ps1 -All`；宁可不推，不冒险。
- 仓库必须保持 **Private**；不要把访问令牌写进仓库或脚本。
- 发现客户数据 / 密钥已进仓库或已推送：按 `memory/policy.md` §6 处理（停推、轮换、清历史、复盘），不要只删当前文件。
- 当前未完成项（工具链本体、DSH MCP 注册等）见根目录 `README.md` §5。
