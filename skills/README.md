# skills/ — 审计技能（版本化）

每个技能一个目录：`skills/<技能id>/SKILL.md`（可带 `references/`、`scripts/`、`assets/` 等附件）。  
`manifest.json` 是技能清单 + 默认归属角色登记表。

## 当前状态（0.1.0）

`_toolkit\skills` 里现有 **27 个技能**，已全部登记在 `manifest.json`，但**正文尚未导入本仓库**（状态 `pending-import`），所以现在 `skills/` 下没有技能目录。

没有直接原样拷进来的原因：现有技能正文里带本机绝对路径和客户可识别信息，进了 Git 就会永久留在历史里，违反 `memory/policy.md` 的第一条红线。抽检到的三类例子：

1. **本机绝对路径**：多处引用 `E:\...\_toolkit\...`、`D:\rea\...\python.exe`、`C:\Users\<user>\...`。
2. **真实客户 / 项目名**：示例配置、测试夹具、说明文字里出现具体公司名或项目名（如 `debt-trend-analysis` 的示例台账、`auditpine-standards` 引用的项目文件夹样例）。
3. **个人路径与一次性脚本**：`report-review` 里有两个硬编码了某竣工决算 PDF 和某个人工具目录路径的提取脚本；`qcc-batch-export` 的示例配置带个人下载目录。

## 安装规则

安装脚本（`install/orca.ps1`、`install/dsh.ps1`）只看文件是否存在：

- `skills/<技能id>/SKILL.md` 存在 → 按 `install/workmode.json` 的角色归属同步到目标宿主；
- 不存在 → 在输出里列为 `pending`，不报错、不阻断其它安装项。

`manifest.json` 的 `status` 是人工台账（`pending-import` / `ready`），供进度核对，不参与安装判断。

## 导入一个技能的步骤（脱敏 checklist）

1. 复制 `_toolkit\skills\<id>` → `skills\<id>`，排除 `__pycache__/`、`*.pyc`、二进制大文件、本机输出。
2. 替换本机绝对路径：`E:\...\_toolkit` → 说明文字用相对表述（如 `_toolkit\...`）；脚本/配置里的可配置项改为读环境变量或参数，并在 `SKILL.md` 写明。
3. 去掉真实客户信息：公司名 / 项目名 / 报告号 / 金额 / 凭证号 → 用占位（`<客户>`, `<项目>`, `示例公司`）或纯合成数据；测试夹具同理。
4. 确认没有密钥、Cookie、Token、账号、个人下载目录。
5. 把 `manifest.json` 里对应条目的 `status` 改为 `ready`。
6. 提交前自查：`git diff --cached` 逐行看；`git grep -n -E "有限公司|事务所|pdf|E:\\\\|D:\\\\|C:\\\\Users"` 应为空或只剩脱敏后的占位。

## 不放进仓库的东西

- 任何客户项目文件、账套、底稿、PDF、影像；
- 运行时输出（`out/`）、日志、缓存；
- 依赖本机安装才能跑的二进制品（如需，走工具链发布，不放技能目录）。
