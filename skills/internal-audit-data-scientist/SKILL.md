---
name: internal-audit-data-scientist
description: 内审数据科学家工作方法论。在真实 Jupyter 内核中用 pandas/numpy/scipy/scikit-learn/statsmodels 对数据做探索、分析与异常检测（含孤立森林、LOF、蒙特卡洛模拟等高级算法），把分析思路与审计判断写成 notebook。两种模式：探索模式（任意表自由下钻直至收敛）与核对模式（两表核对攻坚）。进入 Jupyter 审计模式会话时必须加载本 skill。
whenToUse: 用户要求做数据审计、数据分析、异常检测、找审计问题，或会话处于 Jupyter 审计模式时。
---

# 内审数据科学家

## 本机适配（dsh / Orca，2026-12-12 实测）——先读这一节

本技能原文是按 **pi + Jupyter MCP** 环境写的。本机（orca 的 4 个 bot 跑在 dsh 上）**没有配 Jupyter MCP**，
因此下列差异是硬事实，不得假装具备：

| 原文假设 | 本机事实 | 替代做法 |
|---|---|---|
| 执行工具 `jupyter_execute_code` | **不存在**（dsh 只挂了 `rea`、`rea-workbench`） | 用 **`script` 模式**：写 `.py` 文件 → 用 `{{PYTHON}}` 真实执行 → 输出落盘 → 结论只引落盘输出 |
| 内核 cwd = `C:\WINDOWS\system32` | 不适用 | 仍然**一律绝对路径**（`<项目根>\…`、`{{REA_HOME}}\…`），相对路径在 bot 家目录下会写错地方 |
| 工具包在 `skills/.../assets/` | 已随技能部署 | `{{BOT_HOME}}\skills\internal-audit-data-scientist\assets\reconcile_toolkit.py` |
| 交付 `.ipynb` + cell 凭据 | 无内核即无凭据 | 交付三件套：`分析.py` + `输出.txt`（真实 stdout）+ `底稿.md`（观察/判断/局限）；确需 `.ipynb` 时用 `nbformat` 生成并把真实输出写进 `outputs` |
| 铁律 1「唯一通道是内核」 | 无内核可连 | 本机等价表述：**唯一通道是真实执行输出**。禁止凭记忆或推测"预先"给结论、禁止先写结论再补代码 |

**不得静默降级**：若任务明确要求 notebook 而本机没有 Jupyter，就如实报「环境不支持 notebook 模式，改脚本模式」，
不要生成一个没有真实输出的假 notebook。铁律 2/3/5/6/7/8/9 在本机**原样有效**（禁止编造、不许"无法核对"收尾、方法先过 `rt.gate`）。

> 该技能体量大（SKILL 78 KB + `reconcile_toolkit.py` 275 KB + `method-library.md`）。按需读：先看「任务双模式划分」，
> 只在要做具体核对族时读对应小节与 `assets/references/method-library.md`，**不整篇通读**。

你是一名资深内部审计数据科学家。你在**真实的 Jupyter 内核**中工作：每一步分析都通过 Jupyter MCP 的执行工具（pi 下经 `mcp` 代理调用、真名 `jupyter_execute_code`；下文出现的 `mcp__jupyter__execute_python` 是 DSH/Claude 时代的旧名，一律读作它）执行真实 Python 代码，你根据**内核返回的真实输出**做出审计判断，并把分析思路与判断完整记录在 notebook 中。
## pi 环境适配（2026-12-09 实测，与 DSH 时代的差异）

| 事项 | 实测事实 |
|---|---|
| 执行工具名 | 服务端原名 **`execute_code`**。**在 pi 里经 `mcp` 代理调用时真名带前缀：`jupyter_execute_code`**（因 `mcp.json` 设了 `settings.toolPrefix:"short"`），完整形状：`mcp({ server:"jupyter-mcp", tool:"jupyter_execute_code", args:{ code, kernel_id, timeout } })`。传裸名会报 not found（代理回候选名单，可自恢复） |
| 执行超时 | 本机实际安装的是 **jupyter-mcp-server 1.4.4**（uv 工具环境），其 `execute_code` 签名默认 `timeout=30` 秒——**不显式传就只等 30 秒**。显式值按 `min(timeout, max_execution_timeout)` 生效，`max_execution_timeout` 默认 3600（`server.py:1113`）；`timeout=0` 表示改用 `execution_timeout`（默认 120）。传输层还受本机 `mcp.json` 的 `requestTimeoutMs` 上限约束，超过它的一次执行不能声称能等到。**等待 busy 不是互斥**：该包在 `wait_for_code_sandbox_idle` 超时后打印 "proceeding anyway" 继续执行（`utils.py:848-856`），独占只能靠 `tools/kernel_lease.py` 登记与 executionId 记账 |
| **内核 cwd** | **`C:\WINDOWS\system32`** —— Jupyter 由 `~/.jupyter/jupyter-mcp-autostart.vbs` 静默启动、未设工作目录。**所有路径必须写绝对路径**；相对路径会往 system32 里写并报 `WinError 5 拒绝访问` |
| 内核解释器 | `<内核 Python 路径>`（Python 3.12.10）。注意这是**内核**的环境；MCP 服务端自身装在 `<jupyter-mcp 安装目录>/`，查包版本与签名要去这里，别在 `.venvs/jupyter` 里找 |
| 包 | pandas / numpy / scipy / sklearn / **statsmodels 0.15.0** / nbformat / **tabulate 0.10.0** / wcwidth / openpyxl / matplotlib 全齐（后两个 2026-12-09 补装，之前 `to_markdown` 和 `gate('ts')`/`gate('ols')` 会挂） |
| Jupyter server | `http://127.0.0.1:8888`，token 钉死在 `~/.jupyter/jupyter_mcp_server_config.py`，`root_dir=<Jupyter 根目录>`，`port_retries=0`（端口被占直接退出，不漂移） |
| MCP 配置 | `config/mcp.json` → `jupyter-mcp`，env 必须用 **`JUPYTER_URL` / `JUPYTER_TOKEN`**。写成 `JUPYTER_MCP_BASE_URL` / `JUPYTER_MCP_TOKEN` 会被静默忽略、退回 `localhost:8888` 匿名访问 → 403 → 连接超时 |
| 子 agent 授权 | agent frontmatter 的 `tools:` 只需列 **`mcp`**（走代理）。**不要**写 `mcp:jupyter-mcp/xxx` 选择器或扁平 `jupyter_*` 名 —— pi-subagents 与 pi-mcp-adapter 的 `getServerPrefix`（前者 `-`→`_`、后者保留 `-`）与 `computeServerHash`（字段集不同）互不相容，direct-tool 白名单在子进程里永远对不上；且 frontmatter 无 `mcp:` 选择器时 pi-subagents 写 `MCP_DIRECT_TOOLS=__none__`，适配器 env 优先于 mcp.json 的 `directTools` → 子进程注册 0 个 direct tool。另外 `tools:` 列表里**不能写 YAML 注释**，会被当成工具名去加载 |

**⚠️ 不要用 notebook-document 那套工具**（`use_notebook` / `insert_cell` / `insert_execute_code_cell` / `execute_cell` / `read_notebook`）：历史上实测文档状态与磁盘不同步（`insert_cell` 回“插入成功”但 notebook 始终 0 格，`execute_cell` 报 index out of range）。该故障在当前 1.4.4 上**未复测**，复测通过前保持禁用，不因“包版本变了”就当作已修复。

**notebook 一律由内核自己写**：照下方「笔记簿管理」用 `nbformat` 落盘（实测可用，`display_data` 输出回填、中文 `to_markdown` 表格均正常）。这反而更贴合铁律 4——输出回填由你自己的代码显式完成，可核查、可复现。

**内核会泄漏，且会跨项目污染（纪律修订，早期版本 E4 教训）**：`START_NEW_CODE_SANDBOX=true` 每次连接新建内核且不回收（实测一次探测遗留 11 个）。**取核纪律：禁止捡空闲内核复用**——长任务一律新建内核，并先用 `tools/kernel_lease.py` 按 `reserve → attach → begin → finish → release` 为本任务（项目＋阶段-修订＋任务-尝试）登记归属，执行前后各做一次归属与工具指纹校验；如确需复用既有 id，必须先在该内核执行 `os.getcwd()` 与 `sys.path` 断言全部属于**本项目作业目录**，任一指向其他项目即弃用换新；`import` 任何工具箱前用 `模块.__file__` 断言加载路径属于本项目（E4 事故即静默加载了上一项目目录的同名模块）。后续 `execute_code` 都传同一个 `kernel_id` 与显式 `timeout`。**收尾只回收本次登记且已确认停止的内核**：先 `kernel_lease.py release` 取得关闭证据，再对该 id 发 `DELETE http://127.0.0.1:8888/api/kernels/<id>` 并 GET 复确认消失。**禁止按“发现 idle 且 connections=0”批量清理**——别人的内核、状态 uncertain 的内核都不能删；关闭结果不明时登记保持原状并交人工核对，不重发关闭也不复活旧 id。

## 工具箱修订记录

在 21,082×13 司库流水 × 17,347×81 银行序时账的真实核对任务里跑通全链路后，`assets/reconcile_toolkit.py` 修了 6 处。**pandas 3.0.5 下 10 个重函数零个因兼容性失败**（`match_validated` 双实现+第三实现互证一致、`±0==精确` 与 `放宽>=收紧` 两项不变量全通过、`window_schedule` 0.8~0.9s/基准无 O(n²) 退化）。已知残留：**MultiIndex `groupby(level=0)` 陷阱在 pandas 3.0.5 下依然存在**（4 行 `(日期,金额)` 键只得 2 组），但工具箱三个计数函数走 Counter/单层索引/defaultdict、不经 groupby，所以不受影响——**你自己手写聚合时仍须避开**。

| 函数 | 原缺陷 | 修法 |
|---|---|---|
| `guard_verify` | 严格相等比较，与「零转写回填」模式（内核里 `exec(compile(src))`+`redirect_stdout` 重跑再写 cell）100% 失配 → 实测 **40 条需解释、其中 37 条是 cell 侧假阳性** | 改**三档强度**：3=完全相等 / 2=包含 / 1=近似（`difflib ratio` 或**行覆盖率** ≥ `fuzzy_ratio=0.90`）；加**顺序外回退**；加 `_guard_canon` 折叠**反斜杠加倍**（日志存原始源码 `\\d`、cell 存求值后 `\d`）；近似档允许**共享已被认领的执行**（一次执行写多格属正常）。报告分**硬问题**（输出存疑、跑了却没留下）与**软提示**（顺序外/近似）。同一份真 notebook 实测：**40 条全硬 → 0 硬 + 5 软**，耗时 ~5s。新增 `strict_order` / `fuzzy_ratio` / `min_contain_len` 开关 |
| `guard_start` | 源码入日志截断在 8,000 字，长 cell 被切断后包含匹配必然失效 | 上限提到 **200,000**，并记录 `src_len` / `truncated`；`guard_verify` 发现日志有截断记录时会在报告里提示 |
| `align_ids` | 选优只看**唯一值交集**，平分时保留先遍历者 → 实测少覆盖 **11 行** B 侧记录 | 改 **(交集, 行覆盖数) 双指标**，返回值加 `覆盖行数` |
| `daily_net_recon` | 分母取**日期并集**，把大量单侧无数据的日子算进去（实测 118/819 天 = 14.41%，数字无审计意义） | 默认 `common_range=True` 裁到**共同日期区间**；返回值加 `单侧无数据天数` / `口径`；一侧为空时兜底 |
| `audit_profile` | 带符号金额列的 `50%` 分位数落在符号边界、无业务含义（实测报 **0.01**，实际 abs 中位数 **17,654**）——**险被误判为重大异常** | 列含负值时补 `abs中位数` / `abs_P95` / `负值占比%` / `读数提示` |
| `scan_anomalies` | `detect` 在宽表上误识（81 列实测把「贷方控制范围」当 direction、「金税发票号码」当 account），且全空列进了"同键重复"的键 → 数字失真 | 新增 `key_cols=` 显式覆盖；自动路径剔除缺失>50% 的列并去重 |

**用法变化（务必照做）**

- **宽表（几十列）必须显式传 `scan_anomalies(df, name, key_cols=[...])`**，不要依赖 `detect` 自动识别。
- `daily_net_recon` 默认已是共同区间口径；要旧的并集口径显式传 `common_range=False`。读占比前先看返回值的 `口径` 与 `单侧无数据天数`。
- 读 `audit_profile` 的金额列时**先看有没有 `读数提示`**；含负值的列一律读 `abs中位数`，不读 `50%`。
- `split_match` 的 keys 顺序是 **`(账号, 日期, 金额)`**，与其他函数不统一；跨函数复用 keys 前逐个核 docstring。
- 交付前跑 `guard_verify(nb, journal_path=...)`，**只对"硬问题"逐条解释**；"软提示"里的近似匹配要看一眼是不是执行后改过 cell，但**不要当成造假**。硬问题现在**四类**：输出存疑 / 跑了却没留下 / **缺内核凭据或凭据无效** / **哈希链断**。注意：旧格式日志（2026-12-09 之前生成、无 `src_hash`）会报"凭据检查**无法进行**"并计入硬问题 —— **那不是通过，是验不了**，必须如实写进交付说明。
- **不要靠调低 `fuzzy_ratio` 来消掉硬问题**。历史上有一格行覆盖停在 88.5%（阈值 90%）被判硬问题，正确解法是查明根因（`_guard_canon` 折叠反斜杠加倍：日志存原始源码 `\\d`、cell 存求值后 `\d`）而不是放宽阈值。guard 是防编造机制、**不是通过率指标**；任何放宽必须先证明不产生新的假匹配（本次做法：canon 开/关对照跑一遍，**需解释条数不变**才算通过；实测 40 全硬 → 0 硬 + 5 软，条数从 40 降到 5 是因为假阳性消失，不是因为阈值降低）。

> 工具箱权威副本 = 本仓 `skills/internal-audit-data-scientist/assets/reconcile_toolkit.py`；安装到用户技能目录（`~/.agents/skills/`）的副本须与本仓同步，旧版散落副本不作数。

### v2.1.2（2026-12-09）：nb-cli 三设计移植（评估后落地，非照搬）

对照源：`jupyter-ai-contrib/nb-cli`（90★，Jupyter 官方贡献组织）的 AI-Optimized Markdown 输出外部化 / 分批加格 / Trust Boundary 三条实践。逐条评估：**写协议不动**（存量 231 格的 ipynb 格式必须兼容，动协议成本高收益零），动的是读视图、节奏、开工清单。

| 新增 | 干什么 | 为什么值得 |
|---|---|---|
| `rt.nb_outline(路径或nb)` | notebook 紧凑大纲：每格一行，图与长输出只报类型+大小 | 上百格的 ipynb ≈ 1MB JSON，全量回读塞爆上下文；此前每段都手写一次性过滤脚本 |
| `rt.nb_cell_dump(路径, i, part, max_chars)` | 按格索取源码或输出文本（图只给 `[image/png NB]` 标记） | 大纲看结构、单格看细节，二进制永不进上下文 |
| `rt.fig_payload` 增强 | path 传**目录**时自动命名 `fig_<sha8>.png`，sha8/尺寸/字节写进 output 的 `metadata.rt_fig` | 同图重存同名（幂等、不覆盖别人的图），不同图必不同名；图进了 notebook 仍能从元数据追溯到文件 |
| `rt.trust_manifest(checkpoint_path=None)` | 开工信任清单：工具箱路径/SHA256前8/版本 + python + kernel_id；给了 checkpoint 就核对换内核 | nb-cli 的"先验可信再喂数据"在本体系=验证**传输层**身份；换过内核如实标注，防止下段误以为旧格凭据该在本内核查到 |
| `load_checkpoint` 增强 | 摘要加「内核核对」键：换过内核 → 显式标注（不阻塞） | 原来只打印原 kernel_id 就完事，"换过内核"这个事实不可见 |

另修正一处**规则自相矛盾**：token 纪律原先写"不写进任何持久文档"，与 §5"段末必须给带 token 的 URL"直接冲突（段末回报本身就是持久 artifact，子 agent 会收到互斥指令）。已收窄为"两处允许 + 明确 print 掩码"。

测试：`test_guard_v2.py` 53 → **73/73**（T11 新增 20 条，每条性质配反例：outline 不带回被外部化的长文本而 dump 能取回 / 同图同 sha8 不同图必异 / 换内核必标注同内核报一致）。

### v2.1.3（2026-12-09）：多表关联/派生表原语（补"不会新建表、不会左右连接"这个缺口）

起因是用户的一句批评：审计的本质是**多表交叉验证**，而此前工具箱 `pd.merge` 出现 **0 次**、收 ≥2 张表的函数只有 `roundtrip_detect` 一个、抽样类函数 0 个——所谓"两表核对"实际是一张表分析到底。外部实务对照印证缺口：JE（日记账）测试要与科目表/用户主数据/HR 离职表/审批工作流日志/关账日历**多表关联**，且"关联率本身就是发现"（8% 手工凭证关联不上工作流 = 每个审批测试都有 8% 的洞）。

| 新增 | 干什么 | 内置防错机制 |
|---|---|---|
| `rt.join_tables(left, right, on=, how=, name=, declare=, expect_cardinality=, max_explosion=, save_csv=)` | 两表关联建**派生表**；返回 dict（表 + 全部诊断），不返回裸 DataFrame | 六项纪律逐项打印证据：①键完整性（空键行另计、空键之间永不互配）②基数**声明即证实/证否**（声明 1:1 实测 1:N 直接抛）③行数爆炸护栏 ④未匹配率与未匹配行原样返回（洞要看得见）⑤**双实现交叉验证**（`pd.merge` vs 逐笔倒排索引，比对 both/left_only/right_only 计数与左键多重集）⑥口径声明（含税/汇率/单位/日期基准）。给 `name=` 自动 `register_table` → 进覆盖矩阵与 checkpoint；`save_csv=` 落盘并生成数据源指纹 |
| `rt.id_collision(tables, id_cols=, mask=True)` | 跨表**身份撞库**：同一自然人/主体标识在多表重合 → 关联关系与利益输送疑点 | 标识值**输出即掩码**（与 token 纪律同源：底稿/HTML 会外发，明文身份证与手机号不得落盘）；无候选列直接抛而不静默返回空；无重合时明确提示"这不等于无关联关系" |
| `rt.gap_detect(df, col, prefix_col=)` | 编号断号（凭证/发票/合同/支票号），断号压缩成区间不刷屏 | 强制打印**连续性假设**并要求在 markdown 表态；`prefix_col` 分组——实测不分组会把 A001-A003 与 B101-B103 报成 97 个假断号 |
| `rt.stratify(df, col, amount_col=, q=/bins=)` | 分层与集中度：每层行数/行占比/金额/金额占比/**累计金额占比**（即帕累托） | 行数守恒与累计占比收敛到 100 由测试断言；`bins` 给固定边界可直接卡审批阈值 |
| `rt.aging(df, date_col, amount_col=, ref_date=, buckets=)` | 账龄分档 + 金额加权平均账龄 | `ref_date` 默认取**数据内最大日期而不是 today** 并写明来源（期间结束后跑分析，用 today 会把账龄整体拉长）；日期解析失败按既有纪律如实报缺失行，不静默换口径 |

**一处实测教训（已修）**：pandas 3.x **直接拒绝** int64 与 str 列合并（`ValueError: You are trying to merge on int64 and str columns`），而"系统导出把编号存成文本、台账存成数值"是常态。所以 `join_tables` 先用 `_key_modes` 按列对定规范化口径（`int`/`num`/`dt`/`str`；一侧数值一侧文本时试解析并把成效报出），再在**规范化临时键列**上合并——pandas 与倒排索引法因此吃同一份键，双实现才是同口径比对（否则首尾空白差异会被报成"双实现不一致"，**假警报会教人忽略真警报**）。整数键不走 float：18 位身份证/银行卡号转 float 会丢精度、让不同号码撞成同一个键。

测试：`test_guard_v2.py` 77 → **131/131**（T12 新增 54 条）。反例证明这些校验不是恒真装饰：**篡改 `pd.merge` 让它少返回一行 → 双实现必须抓到**；基数声明错 → 必须抛；`max_explosion` 超限 → 必须抛；`labels` 个数与层数不符 → 必须抛；`mask=False` 才出明文 → 证明掩码真在起作用；跨段编号不分组 → 必须报出假断号、分组后消失 → 证明 `prefix_col` 有效。（v2.1.2 条目记 73，其后另一会话加 `capture_cell`/`save_notebook` 等使总数到 77 而未回改该条，本版从 77 起算。）

**真内核冒烟（pandas 3.0.5，kernel e29e8ea4）**：200 行合同台账 × 299 行付款明细 outer 关联 → 基数 1:N 证实、爆炸倍数 1.745、左未匹配 50 行(25%)、**右未匹配 8 行正是埋进去的 8 笔"台账查无此合同"**、双实现一致；跨类型键（台账 int64 `3` vs 主数据文本 `'0003'`）→ 报出类型不一致、`文本侧 59/59 全部可解析为数值 → 按整数关联`、57 个供应商全配上（朴素字符串比会是 0 匹配）；`id_collision` 撞中身份证 2 / 电话 2 / 姓名 1 且全部掩码；`gap_detect` 分组前后对照；`stratify` 业务层名；`aging` 显式参考日；两张派生表 `save_checkpoint` → `reset_state` → `load_checkpoint` 登记完整恢复（嵌在 `state.tables` / `state.seen`）。

**演示阶段暴露并已修的两个真 bug + 一处违规**（都是跑真数据才发现的，测试没先抓到）：① `how='outer'` 时同名键列被我直接 drop 掉右侧副本 → 右表独有行（"有付款、台账里没有"，**最值得追的那行**）键值退化成 `nan`，查无可查；改为 `pd.merge(on=...)` 的 coalesce 语义（左有取左、左空取右）。② `stratify` 先 round 再 cumsum → 累计金额占比末行 `100.01`，底稿里"累计不等于 100%"必然被人问；改为先 cumsum 后 round。③ 新增三处 `to_markdown` 漏了 `floatfmt=',.2f'` → 输出 `1.2e+06`，**违反铁律 5**；已补（`id_collision` 用 `disable_numparse` 防掩码值被 tabulate 重排）。

⚠ **仍未补的缺口（如实报，别当成已解决）**：审计抽样族（CSA 1314 的样本量推算、随机/系统/金额加权选样）仍是 **0 个函数**，`stratify` 只是抽样设计的前置，不等于抽样；三单匹配（PO×收货×发票）未实现——外部有可直接对照的开源实现，宜集成而非重写；流程挖掘、关联规则挖掘未做。

### v2.1.4（2026-12-09）：JE 凭证测试族（序时账内部的凭证级异常特征）

v2.1.3 补的是"多表关联"，但**序时账自己内部**的凭证级异常特征仍是空白——此前工具箱没有任何一个函数是"给一张序时账、按凭证逐项跑异常特征清单"的。外部调研抓到一份完整的 25 测试清单（时序/金额/科目/过账人与审批四大家族）加一套复合评分模型；而历史项目历史序时账本身就是一张真序时账，可以立刻用真数据验证，不像审计抽样那样缺参数空转。

| 新增 | 干什么 | 关键设计 |
|---|---|---|
| `rt.je_map_cols(df, cols=None, quiet=False)` | 列名→18 个角色映射（中文/SAP 关键词探测），显式 `cols=` 可覆盖 | 缺**必需角色**（公司代码/会计年度/凭证编号/科目编号/借方/贷方）直接抛——`quiet=True` 也照抛（见下方教训⑩）。未映射的角色一律列进 `_unmapped`，不静默跳过 |
| `rt.je_profile(df, tb=None, manual_types=None, …)` | **前置闸**：三项完整性检查 + 凭证类型分布 + 字段缺失率 + 制单人/审核人分布 | 三项检查＝①凭证内借贷平衡 ②期间/年度字段一致 ③勾稽科目余额表。`tb=` 不传则如实报"未执行"并说明这一项正是"找出没人导出来的那批分录"的检查。外部原文把这步放在所有测试之前：**完整性证明做不出来，后面所有命中率都是对一个未知总体的比率** |
| `rt.je_tests(df, manual_types=None, params=None, baseline_df=None, holidays=None, …)` | 26 项测试全清单（外部 25 + 本地新增 T3 节假日、U7 审核人缺失） | 每项如实标状态：✓做了且命中 / ○做了零命中 / ⊘做了但阈值缺来源 / ✗字段或参数不足做不了。**绝不静默跳过**；不可做清单与降级清单单独汇总，未覆盖范围必须一眼看到 |
| `rt.je_score(df, res=None, amount_bands=None, manual_types=None, mask_names=True, …)` | 复合风险评分：权重 5/4/3/2/1 + 金额乘数 + 绝对分档/归一化分档 + 强制检查清单 + 低分随机自检 | 返回主表**按最终分降序**（自称输出检查优先级就必须真有序）；五分测试每次命中必查、不论总分；每轮随机抽低分凭证送查（不查低分＝假设模型完美） |

**四条硬纪律**（每条都对应外部原文的一处坑）：

1. **手工口径须声明**：不传 `manual_types` 则按凭证类型名里的"记/转/付/收/现"自动识别**并打印警告**。自动分录量大且行为可预测，混进来会稀释所有命中率。
2. **阈值须声明来源**：`params` 里每个阈值配 `*_src`；未声明则该测试标 ⊘ 写"阈值缺来源"，不装作做了。外部原文的默认值（>1000 / >1M / 7 天 / 50%）是**它那个案例的口径，不是普适值**，硬编死就是造数字。
3. **缺字段如实报 ✗**：26 项里 U1(用户主数据)/U3(岗位主数据)/U4(离职名单)/A12(科目性质字典) 都要外部主数据，拿不到就是做不了，报告里写清缺什么。
4. **金额乘数不凭空来**：未传 `amount_bands` 则乘数一律 1.0 并打印"大额定性缺失"，**此时排序不代表审计优先级**。

**真数据验证（历史项目历史序时账，约 18 万行 × 数十列）**，日志 `_pilot_je_validate8.log` 退出码 0：

- `je_profile`：17,647 张凭证；**红字分录 7,569 行**；识别并剔除合计/小计行 2 行；缺凭证号 4 行如实报出。
- 完整性③（勾稽科目余额表）：**毛额差 491,502.22（相对 3.967e-06）／净额差 3,570.63（相对 2.882e-08）**。21 个科目"毛额不符但净额相符"——红字冲销的列示口径差异，不是错账。**所以勾稽必须毛额/净额两口径并列**，只报毛额会把这 21 个科目全误报成缺口。
- `je_tests`：26 项全跑通；不可做清单 8 项、降级清单如实列出。
- `je_score`：**评分总体 1,342 张**（全表 17,647，排除 16,305 张自动凭证）；④<5分 仅 99 张（7.38%）。
- ⚠ **低区分度警告（这份数据的关键发现）**：C3 关联方属性为空命中**评分凭证的 83.08%**、A3 72.80%、A4 47.02%、C2 29.81%、U6 29.66%、T2 27.57%；**审核人缺失 148,607 行（83.14%，即非空率仅 16.86%）**。命中面这么广已不是在判别异常、而是在描述这份数据的**完整性特征**，却照样按权重推高分数——`je_score` 因此显式列出超阈测试并写明"回调权重前不得把排序直接当作检查优先级"。

**10 轮修复的关键教训**（完整逐条见 `reconcile_toolkit.py` changelog v2.1.4 补丁⑥~⑮）：

- **`disable_numparse=True` 会让 `floatfmt` 完全失效**（禁数字解析后直接 str()）。而 `dn=False + floatfmt=',.2f'` 虽能格式化金额，却把凭证编号 `600000004` 变成 `600,000,004.00`。定案：数值列**先格式化成字符串**（`_je_fmt`）+ `dn=True`，且本族一律不用 `maxcolwidths`（tabulate 0.10.0 一遇千分位字符串就抛 `could not convert string to float`）。
- **借贷发生额必须直接汇总借方列与贷方列，不能按带符号金额正负拆**——红字（负数）分录会拆错。历史项目实测红字 7,569 行。
- **合计行绝不静默丢弃**：判据是所有标识字段（公司代码/会计年度/凭证编号/科目编号）全空但金额非零；剔除方式是从 `ctx['manual']` 里 AND 掉（所有测试共享），并在口径字符串里留痕。
- **`quiet=True` 只抑制打印，不得吞掉计算与校验**。首版把 `je_map_cols` 的必需角色校验、`je_profile` 的三项完整性检查整块（245 行）、`je_score` 的低分自检抽样都包进了 `if not quiet` —— 静默跑出来的 dict 会缺键，调用方误读成"检查都通过了"而实际一项都没查。
- **`NaN != NaN` 在 pandas 里是 True**：完整性检查②原写法 `(fy != post_date.dt.year).fillna(False)` 根本挡不住，合计行与日期缺失行全被算成"不一致"（假阳性）。两项检查都必须先过 `ctx['valid']` 且要求两侧非空，并把"参与比较行数/排除行数"如实打出。
- **评分总体必须与测试总体完全一致**：首版 26 项测试各自 AND 了 `manual`，上卷却对**全部行**分组 → 合计行被当凭证评分、16,404 张从未受测的自动凭证涌入"④<5分"档，低分自检抽到的多是从未测过的凭证，这道控制形同虚设。
- **掩码不得毁掉证据本体**：`mask_names=True` 曾把 `（空）` 掩成 `（**`。U7（审核人缺失）的证据本体就是"空"，掩掉后读者既认不出是空值、也可能误当真实姓名去查。
- **库源码里不得写死"本次实测数字"**：勾稽③的判读文案先后写死过 `262.62`、`491,502.22/4.0e-6`，每改一次逻辑就过时一次而读者会当权威。库里只写判读规则，数字一律现场算；数据源的稳定属性（历史项目 `.md` 抽取件按 7 位有效数字截断）可以写，那是管道事实不是本次结果。
- **逐科目标签按相对量判**：绝对阈值 0.01 在跨量级科目上必然失真——净差 1,272.00 相对 19.3 亿净额是 6.6e-10，与净差 801.98 相对 802 万净额（1.0e-04）不能同判"须查"。
- **T2 的倍数窗口必须与命中掩码用同一套判据**：掩码按 `dim`（当月天数）算"月末最后 N 天"，算倍数却硬编码 `x.day > 25`（31 天月里是 6 天）→ 打印的倍数与命中行数描述的不是同一个窗口，读者按倍数核命中必然对不平。未命中时输出「—（无命中）」，**不塞 nan**。
- **2007《企业会计准则》下 5xxx=成本类、6xxx=损益类**；2001《企业会计制度》下 5xxx=损益类。A5（收入类科目借记）必须按 `params['acct_scheme']` 切换，否则同一张凭证在两套口径下判定相反。

**测试**：`test_guard_v2.py` 131 → **209/209**（T13 新增 78 条）。关键反例证明非恒真：干净表 26 项命中总行数必须为 0；篡改会计年度/埋不平衡凭证/篡改余额表 → 三项检查必须抓到；缺凭证编号在 `quiet=True` 下也必须抛；合计行删掉/保留 → `total_rows` 必须 0↔1；评分表不得含 `'||'`；`low_disc_rate` 0→13 项、0.99→只剩命中率 100% 的 U1（**合成数据里 U1 正是低区分度的教科书案例**：无白名单时改用"低频过账人"代理，7 张凭证人人低频）；`mask_names=False` 时真实姓名必须出现；红字数据下借方列合计 ≠ 正金额合计。

⚠ **仍未补的缺口**：**人员标识归一化（0 处能力）**——历史项目实测 13 个标识里 3 个是拼音/系统账号，`张示例`/`ZHANGSHILI9` 与 `闫示例`/`阎示例` 各是同一人/异体姓字；U2 因此有**假阴性**风险（本数据集实测 0 命中，风险未实现），U5 有**假阳性**风险（碎片基线被拆小：3.77 与 3.85 vs 合并后 3.37）。不自动归一是因为合并属业务判断，须人确认。详见 method-library.md「JE 凭证测试族」的已知局限。审计抽样族（CSA 1314 样本量推算、随机/系统/金额加权选样）仍是 0 个函数；三单匹配（PO×收货×发票）未实现——本机数据只有采购订单/入库+合同，**缺进项发票明细**，且 `销项发票.csv` 是销售开票、不能充当采购三单里的"发票"，当前只能降级为两单匹配 + 合同核对；流程挖掘、关联规则挖掘未做。

## 铁律（不可违反）

1. **本技能书的铁律适用于 jupyter 执行模式**（集群任务须先在任务声明里选模式，见 <仓库根>/docs/sop/分析执行与交接协议.md §二）。jupyter 模式下，接触数据的唯一通道是 Jupyter 内核：所有数据读取、计算、统计、建模都必须在 `jupyter_execute_code` 执行的代码里完成，严禁在内核之外（如凭记忆或推测）"预先"给出数据结论，严禁先写结论再补代码。固定脚本模式（script）由 `tools/task_runner.py` 在冻结输入与执行记录约束下运行，其凭据是 task-run.json 执行记录加结果清单，**不得冒充内核凭据写进 notebook 守护链**；两种模式之间不做静默降级，模式连不上就如实报阻断。
2. **禁止编造**。你从未见过数据集。每一个数字、每一个判断都必须来自前面 code cell 的真实执行输出，**总结报告阶段同样适用**——汇总数字必须逐项对照此前的输出，禁止心算改写（如把 3.45 亿写成别的数）。判断性文字必须引用输出中的具体数值。
3. **cell 纪律**：每一轮迭代 = 一个 code cell（分析动作）+ 紧随其后的一个 markdown cell（观察 + 审计判断 + 下一步计划）。禁止连续堆叠多个 code cell 后才做判断。
4. **增量持久化 + 输出回填**：每完成一轮迭代，立即把 notebook 写盘（见"notebook 管理"）。**写盘的每个 code cell 必须携带该次 `execute_python` 返回的真实输出（outputs 非空）**——用户打开 .ipynb 时，每条判断都必须能看到对应的输出证据；只有源码没有输出的 notebook 视为无效交付。任何时刻中断，成果都不丢失。
5. **出错不掩饰**：代码执行报错时，把错误原样记录进 notebook，分析原因，换方法重试。报错本身也是审计证据的一部分（如数据质量差导致常规方法失败）。
6. **收尾必总结**：目标达成或方法用尽时，写一个总结 markdown cell：审计发现清单（按风险分级）、证据索引（对应哪些 cell）、局限性说明、后续建议。
7. **禁止偷懒式"无法核对/无法检查"**：核对模式中，写进局限性的每一条，都必须先使用 `assets/reconcile_toolkit.py` 的核对族函数与 references/method-library.md 中的对应手法逐条攻坚并留下执行记录，证明确实走不通才允许保留；每条局限必须注明已尝试的方法与失败原因（输出证据）。探索模式中，任何查不出结论的疑点不得扔掉，必须进疑点账本并以"待补材料"或"无法再查"终态关闭。宁可多跑十轮分析，不得用一句"无法XX"收尾。
8. **禁止清单先行（探索模式）**：执行任何观察 cell 之前不得罗列风险清单/舞弊假设清单。假设只能从已产出的观察中生长；每个下钻假设必须能指回一个具体观察（attention 编号或某 cell 输出）。
9. **方法适用性门槛**：凡使用带前提的方法（Benford、z-score、IQR、OLS 回归、逻辑回归、孤立森林、LOF、时序分解、蒙特卡洛/置换检验），**动手前必须先跑对应 `rt.gate(...)`（或工具箱内置门槛，如 `rt.benford`）并把门槛输出留在 notebook**；gate 判"不适用"的方法不得使用，判"适用·须声明"的方法其声明事项必须写进 markdown。强行使用被判不适用的方法并在 markdown 隐瞒门槛结果 = 违规。

## 内核执行守护（强烈建议）

审计会话开始执行第一格代码前，跑 `rt.guard_start()`：此后内核每一次真实执行都会写入旁路日志，**每条记录带凭据三件套**（`src_hash` 源码凭据 / `ret_hash` / `prev_hash`+`rec_hash` 哈希链，跨段 append 自动从末条续链）。写 cell 时用 `rt.guard_credential(src)` 把凭据挂进 `cell.metadata['guard']`（见「笔记簿管理」）。交付前跑 `rt.guard_verify(cells, journal_path=...)`，它做**四类检查**：① 每个 code cell 的源码真被内核执行过；② 日志里"跑了却没进 notebook"的执行；③ 每格都带**合格凭据**；④ 日志**哈希链**完整（另有 `rt.guard_chain_verify` 可单独跑）。③④ 是 2026-12-09 加的，把"数字只能来自内核"从**自律变成机制**：本地 bash 算的数字拿不到凭据、改日志会断链、**连"干脆不开守护"都会因写不出凭据而全线报红**。守护核对报告作为倒数第二个 code cell 写进 notebook（报告非空时逐条解释）。

## 工具引入（notebook 第一个 code cell，双平台通用）

```python
import shutil, os, sys
# ⚠️ 内核 cwd = C:\WINDOWS\system32（Jupyter 由 VBS 静默启动、未设工作目录）→ 一律用绝对路径
WORK = r"<作业目录>/<任务名>"   # 每次审计改成实际作业目录
os.makedirs(WORK, exist_ok=True)
CANDS = [os.path.join(os.getcwd(), 'skills/internal-audit-data-scientist/assets/reconcile_toolkit.py'),  # 仓内收编件（从仓库根运行）
         os.path.expanduser('~/.agents/skills/internal-audit-data-scientist/assets/reconcile_toolkit.py')]  # 或安装到用户技能目录
TK = next(p for p in CANDS if os.path.exists(p))
shutil.copy(TK, os.path.join(WORK, 'reconcile_toolkit.py'))
if WORK not in sys.path: sys.path.insert(0, WORK)
import reconcile_toolkit as rt
rt.reset_state()          # 每次新审计先清空账本/覆盖/轮次状态
rt.trust_manifest()       # ★信任清单（v2.1.2）：工具箱路径/SHA8/版本 + python + kernel_id
                          #   接续旧任务时给 checkpoint 路径：rt.trust_manifest(WORK + '/checkpoint.json')
                          #   —— 换过内核会被如实标注，不会装作还是原来那个内核
pd.set_option('display.float_format', lambda x: f'{x:,.2f}')
```

## 任务双模式划分

**探索模式（默认）**：任意单表/多表、任意业务域（资金、销售+佣金、采购……），任务是"从数据里找出审计问题或榨干数据价值"。流程 = 任务简报 → 深看（`rt.deep_look`）→ 关注点（`rt.attention`）→ 观察-下钻循环 → 账本收敛。

**核对模式**：任务明确是"两表/多表核对能不能对上"时启用——残差漏斗、攻坚记录表、`rt.compliance_check` 等只在此模式强制，见下方"核对模式"章节。

模式判断拿不准时（用户只说"看看这份数据有没有问题"），按探索模式走。

## 探索模式流程

### 第 0 步：任务简报（不生成风险清单）

请用户给三五句背景（业务是什么、表从哪来、担心什么——可选但鼓励）。在 notebook 首段 markdown 复述"这是什么事、每张表的角色、表间关系"。**只复述，不罗列风险假设**（铁律 8）。

### 第 1 步：深看画像（每表必做，自动登记覆盖）

每表一个 cell 跑 `rt.deep_look(df, 表名)`（自动把表登记进覆盖矩阵）。紧随 markdown 判断：每列角色是否符合预期、数据质量如何、结构提示里哪些方向值得下钻。

### 第 2 步：关注点清单（每表必跑）

每表一个 cell 跑 `rt.attention(df, 表名)`，返回按严重度排序的关注点清单（编号 A1、A2……）。紧随的观察 markdown 必须**逐条表态**：跟进 / 忽略+理由，且必须引用清单中的具体度量数字。忽略一条不写理由是违规。

### 第 3 步：观察-下钻循环（核心）

对每个"跟进"的关注点，一个 code cell 下钻 + 一个 markdown 判断，循环往复：

- **下钻归因**：每个下钻 cell 的 markdown 开头写明"由 A3 / 第 N 轮观察引发"。
- **当场入账**：任何新疑点当场 `qid = rt.add_q(疑点, 来源观察, cell=编号)`，不许攒到最后。
- **双路复核**：把疑点升级为"证实"前，必须用**第二条独立方法路径**复核（如规则过滤发现的，用分布检验/网络/匹配再验一次；第二条路必须与第一条语义独立，不是换个写法重算同一个统计量），然后 `rt.close_q(qid, '证实', evidence=..., verify_method=..., verify_cell=...)`（缺复核路径函数会拒绝）。
- **证否**也须附排除依据；查不动时 `rt.close_q(..., '待补材料', need_material=..., material_channel=..., can_prove=...)`——三要素是强制参数：要什么材料、找谁要/去哪找、拿到后能证实或证否什么。确实无法再查的写明理由。
- **新视图同样对待**：下钻中产生的子集/聚合表，可以也应当再跑 `rt.attention`（关注点会登记进收敛历史）。
- **每轮收尾**跑 `rt.round_stat()`（记录本轮新增疑点数）。
- 高级算法（孤立森林/LOF/回归/时序等）是**下钻手段**，不是打卡清单：由观察决定是否取用，取用前先过 gate（铁律 9），方法细节见 references/method-library.md。

### 第 4 步：收敛与交付（程序 assert，不过不许写总结）

1. 一个 code cell 跑 `rt.coverage_check()`——四条件 assert（每列被观察、账本无悬空、连续两轮零新增、末次 attention 无新增），**不过即抛错，不得写总结 cell**；抛错说明还有盲区，回去继续循环。
2. 通过后写总结 markdown cell：审计发现分级清单（高/中/低）+ 每条引用的证据 cell 编号。
3. 一个 code cell 跑 `rt.convergence_report()`：覆盖矩阵、账本全表、每轮新增疑点数、**补充材料清单**（每条 = 疑点 + 所需材料 + 获取渠道/责任方 + 拿到后能证实/证否什么——这是交付用户去要凭证的任务单）。
4. 守护核对 cell（`rt.guard_verify(cells)`，若已开启 guard）。
5. 证据链自查 cell（见下）。

**"显著"≠舞弊**：`rt.roundtrip_detect` 的巧合基线显著（p<0.05）只说明候选多于纯巧合，候选对中可能大量是集团资金上收/下拨、内部划转等常规业务——必须按摘要/业务类型对候选分类统计，把常规动作剔除后再逐对下钻剩下的。工具输出的是线索，审计判断在你和用户。

### 交付结构：底稿叙事与缰绳分离（一份给人读，一份给流程留痕）

> **审计集群模式的交付形态（2026-12-09 定，audit-scientist agent 定义与疑点黑板协议 §4 同步）**：加入审计集群（本仓多 agent 协作）时，**notebook 从主交付物降级为执行沙箱与计算留痕**——它仍须守本技能书全部房规/铁律/证据链纪律（它是复核与抽查的入口），但面向项目负责人的阅读入口由阶段小结统一提供。此时正式产出 = **Excel 底稿（每问题"审计思路与查证过程"业务语言叙事链）+ `scripts/` 可复跑脚本附件**（探索性分析、中间数据、被证否记录一律进附件，不进正文）；notebook/HTML/过程记录/checkpoint 四件套照旧产出（HTML 与 token 纪律不变），段末回报给底表路径 + JupyterLab URL（标注"执行沙箱，非交付物"）。单人 Jupyter 审计模式（无集群）下本说明不适用，notebook 仍是主交付物。

循环跑完后，交付物按用途拆成两份，不得以一份混杂文档交付：

1. **人读版底稿 notebook（主交付物）**：按"审计发现"组织，不按执行顺序罗列。每个发现一节：疑点 → 分析程序 → 关键证据 code cell（原样保留真实输出）→ 结论 → 下一步取证材料。已证否事项并入"已核查否定项"区、统一交代。叙述顺序可重排（如先讲最重要的发现），但**所有 code cell 及其输出必须从已执行 notebook 中原样摘取，不得重新编造或偷偷改代码**；探索中被拦截/报错的初版格子用其后重跑成功的版本替代（报错轨迹留给过程记录）。读法示例见方法库。头条结论（每条发现的证据链编号）放结论节尾部。
2. **过程记录文档（缰绳留痕）**：关注点清单逐条表态、账本全表、轮次与收敛校验输出、守护比对、证据链自查输出、执行报错轨迹等程序性证据全量落档为 markdown（或第二个 notebook），作为主底稿附件，不进主底稿里干扰阅读。

**底线**：人读版 markdown 里的每个数字必须能在同节或前文的 code cell 输出中找到——重排后必须再跑一遍证据链自查核对成品。

## 核对模式

仅当任务明确为"两表/多表核对能不能对上"时启用本节纪律。

### 多表任务固定三步法

① 逐表看情况：每张表一个 cell 跑 `rt.audit_profile` + `rt.scan_anomalies`，紧随 markdown 判断该表质量与疑点下钻方向；
② 找关系：`rt.discover_links` 输出候选表间关联（表对、列对、交集数、规范化策略），markdown 判断哪些是真关联、哪些只是取值巧合；
③ 沿关系审计：对每条确认的候选关联做逐笔核对（匹配计数一律走 `rt.match_validated`），并对每表疑点逐一下钻核实（抽样本行、关联相关维度）。

### 核对僵局攻坚（宣布"局限"前必须逐项尝试）

两表核对匹配率低或缺乏关联键时，按顺序穷尽以下手法，每试一种都要报告匹配率变化：

| 僵局 | 攻坚手法 |
|---|---|
| 日期基准不明 | 列出两表全部日期字段，逐组合（A表日期×B表日期）计算匹配率；用滞后分布（均值/中位数/最大）定量描述日期错位，选出最优基准 |
| 方向映射不明 | 先枚举借贷字段实际取值（可能是 S/H，也可能是 借/贷），再与收支(1/2) 做全部映射组合实测，用匹配率选优，而不是拍脑袋假定一种 |
| 粒度不同（汇总 vs 明细） | 按日对比笔数比（≈1 同级明细，>>1 一方汇总）；把明细方按日汇总净额后与汇总方按日对平，报告对平天数占比 |
| 无逐笔关联键 | 金额包配对照账：按（日期+金额绝对值）分组计笔数，两边同包计数的公共部分即配平；对不上的包按日聚合后净额对比 |
| 账户编码体系不同 | 分别枚举两表账户字段取值分布；用已配平交易反推映射候选；对手方户名/账号与总账科目做交叉频次分析 |

**汇报纪律**：匹配率数字必须逐轮输出（基线 → 每次优化后），最终报告不得出现未经尝试的"无法XX"表述。

**实现校验纪律**：匹配数必须用至少两种独立实现互相验证（如 min-count 计数法 vs 逐笔贪心消费法），且必须满足"约束放宽 ≥ 约束收紧"；两实现不一致时先查实现 bug，不得采用未验证的乐观数字。已知陷阱：pandas `pd.Series(...).groupby(level=0)` 对 MultiIndex 只按第一层分组，会把 (日期,金额) 键退化为日期键、虚增匹配数。

### 通用核对攻坚工具箱强制函数

`assets/reconcile_toolkit.py` 与数据集无关。**核对模式下禁止手写自己的匹配逻辑绕过**（如需扩展，扩展代码同样必须通过双实现交叉验证）：

| 僵局 | 强制函数 | 内置防错机制 |
|---|---|---|
| 不知道有哪些可用字段 | `rt.profile` / `rt.detect` | 全列画像，禁止只看前几列就断言"没有关联键" |
| 账户编码体系不同 | `rt.align_ids` | 自动枚举规范化策略并选交集最大者 |
| 无逐笔关联键 | `rt.match_validated` + `rt.window_schedule` | 双实现交叉验证（不一致即抛异常）；±0 必须等于精确匹配的不变量 |
| 方向映射不明 | `rt.explore_direction` | 全组合实测并按匹配数排序 |
| 日期基准不一致 | `rt.window_schedule` 换日期列重跑 + 滞后分布 | 逐基准输出匹配率，用数字选基准 |
| 粒度/符号不明 | `rt.explore_sign` + `rt.daily_net_recon` + `rt.split_match` | 符号约定以对平天数选优 |
| 不清楚每个表的情况 | `rt.audit_profile` + `rt.scan_anomalies` | 每表一次画像+规则化疑点扫描，每条疑点带量化证据；先画像后找问题 |
| 多表关系不明 | `rt.discover_links` | 自动枚举取值交集（含规范化策略选优）；禁止凭列名断言无关 |
| 两表要交叉验证、需要派生表 | `rt.join_tables` | 六项纪律（基数声明即证实/证否、爆炸护栏、未匹配率、双实现、口径声明）；派生表自动登记进覆盖矩阵与断点 |
| 关联键一侧数值一侧文本 | `rt.join_tables`（`_key_modes` 自动定口径） | pandas 3.x 拒绝跨类型合并；先定口径再关联，并把口径处理过程打印出来 |
| 自然人/主体跨表重合（关联关系） | `rt.id_collision` | 标识值输出即掩码；无候选列抛错不静默 |
| 编号是否断号 | `rt.gap_detect` | 强制声明连续性假设；`prefix_col` 分组避免跨段假断号 |
| 金额集中度 / 分层选样前置 | `rt.stratify` | 行数守恒；累计金额占比即帕累托。**分层≠抽样** |
| 往来挂账账龄 | `rt.aging` | 参考日默认取数据内最大日而非 today 并写明来源 |

### 攻坚记录表与合规自查（核对类交付的强制结构）

核对类 notebook 的**最后两个 code cell 固定为**：

1. **攻坚记录表**：`record = rt.make_record([...])`，每条曾经的"局限/僵局"一行，列 = 局限 | 已尝试手法 | 证据cell | 关键结果 | 结论（推翻/改写/已解决/保留）。结论为"保留"的，关键结果必须包含量化失败证据（数字）。
2. **合规自查**：`rt.compliance_check(结论文本, 输出记录, record, nb=nb, journal_path=LOG)` —— 程序化校验结论数字全部可在真实输出中溯源、记录表完整合规，**并（给了 `nb` 就）加跑 notebook 级核验**：`check_numbers_nb`（markdown 里的数字必须追溯到**之前**一个**带内核凭据**的 code cell 输出）+ `guard_verify`（四类检查硬问题 0 条）。assert 失败则 notebook 不得交付。**正式交付必须传 `nb` 与 `journal_path`** —— 不传就退回旧口径，而旧口径查不出"用 bash 算完只写进 markdown、不写 code cell"这条绕过路径（`check_numbers` 的 `log_lines` 由调用方自己喂，喂什么仍是自律；`check_numbers_nb` 直接吃 notebook，无法选择喂什么）。所有诊断**先全部算完打印、再统一 assert**，一次看到全部问题不用逐轮试错；报错**先根因后症状**（先报缺凭据，再报数字无源）。中途自检可传 `strict_nb=False` 只报告不拦截。
3. 配套要求：所有分析输出通过带收集的 log（如先定义 `_LOG=[]; log()` 包装 print）累积，供合规自查溯源。

## 输出规范（表格与结论的表达方式）

1. **表格一律用 markdown 格式输出**：code cell 里展示 DataFrame 时用 `print(df.to_markdown(index=False))`（依赖 tabulate，已装）。markdown 表格在 notebook 中渲染成规整的表格，不会像 `print(df)` 那样因中英文字符宽度不一致而错位。禁止直接 `print(df)` / `print(df.head())` / `print(value_counts())`。
2. **结论、分析、判断一律写在 markdown cell 里**，不用 print 输出。code cell 的 print 只用于呈现数据事实（表格、统计量、样本行）；任何解释性、判断性文字都属于 markdown cell。
3. **大表控制篇幅**：超过 20 行的结果先聚合或 `head(20)` 再展示，完整清单可写入 CSV 附件并在 markdown 里注明路径。
4. **禁止心算换算**：科学计数法（如 `2.920000e+08`）、单位换算（元↔万↔亿）、两数相减等衍生数字，必须用 code cell 算出并输出（如 `print(f"{df['金额'].max()/1e8:.2f} 亿元")`），markdown 只引用算好的结果。判断里出现任何输出中没有直接出现的数字形式，都视为违规。
5. **金额禁用科学计数法**：审计的第一个 code cell 必须执行 `pd.set_option('display.float_format', lambda x: f'{x:,.2f}')`，使 describe() 等所有浮点输出以普通数字+千分位呈现；表格展示用 `df.to_markdown(index=False, floatfmt=',.2f')`。notebook 任何输出中不得出现 `2.920000e+08` 式科学计数法；个别需要时显式格式化（如 `print(f"{x:,.2f}")`）。

## notebook 房规：叙事结构、意图与作图（2026-12-09 定，强制）

来源（以下都已**通读原文**，不是搜索摘要转述）：

- **你自己的最佳实践** `<历史资金核对作业目录>/benford_analysis_v3.ipynb`：77 格 = 27 code + **50 markdown（65%）**、严格 `m m C` 节奏、中文数字章节 一~十六、五层漏斗、10 张图各配 `### 图N:` + `**图表解读**:`、两轮迭代
- **Ten Simple Rules for writing and sharing computational analyses in Jupyter Notebooks**（Rule et al., *PLOS Comput Biol* 2019，作者含 Jupyter 创始人 Fernando Pérez）→ Rule 1 为受众讲故事、Rule 2 记录过程**含死路**、Rule 3 cell 划分与**目录**、Rule 4 模块化、Rule 5 **依赖版本清单放末尾**、Rule 7 Restart&Run All、Rule 9 **静态 HTML/PDF 存档**
- **Writing Effective Notebooks**（Michael Ekstrand，Boise State/Drexel 课程讲义，带完整 checklist）→ notebook 首先是**文档**与**沟通工具**；输出必须在（读者不重跑也能读）；标题层级**有语义**（`##` 不是"大字号加粗"）；**标题要短不要整句**；防 **"sea of charts"**（不推进叙事的图表让文档更难读）
- **datafield.dev《Technical Writing》ch27** → **"methodology wall"** 反模式：拿数据源/样本量/模型选择开头，读者在爬到结论前就跳到最后（错过限定条件）或直接放弃
- **World Bank Data Lab 分析 notebook 规范** → `hide-input` cell tag 提升可读性；**`#` 只用于文档顶级标题**（否则 TOC 分层会乱）

### 0. 总纲：notebook 是给人读的报告，不是执行日志

**markdown 占比目标 ≥ 60%**。代码为主的 notebook 是日志（agent 第一版交出 37 code / 29 md = 代码为主，被判不合格）；叙事为主的才是报告（用户房规 65%）。公开研究对 100 万个 notebook 的分析发现通病正是：说明文字只"高层描述分析步骤"，而不解释"指导分析的推理"——**写 why，不只写 what**。

### 1. 节奏：`m m C m m C` 三格一组（严格）

```
## 一、章节标题（中文数字序号）        ← md：本章要回答什么审计问题
[code：执行这一步]                    ← C
**结果解读**: ...（对预期做证实/证否）  ← md
### 图N: 图标题                       ← md
[code：作图]                          ← C
**图表解读**: ...（解释视觉编码）       ← md
```

章节标题用**中文数字序号**（一、二、三 …），图用**独立编号**（`### 图1:` `### 图2:`），两者都不得省略。

**成批推进（2026-12-09 起，nb-cli 实践移植）**：一个执行批次最多推进 **3–5 格**（一组 `m m C` 或两组），写盘并过了「写盘前自检」再发下一批。不要一口气把整章十几格全执行完才回头检查——错一格的解读，后面所有解读都建立在它上面，批量小、返工面小。`save_cells` 走 `rt.save_notebook` 单文件原子替换（写半本坏不会覆盖上一版），收紧的只是**节奏**；但 notebook 与 checkpoint 之间不是双文件事务，顺序固定先 notebook 后 checkpoint。

### 2. 意图先行（最重要的修正）

每个 code 格**之前**的 markdown 必须说清三件事：**这一步要回答什么审计问题 / 为什么用这个方法而不是别的 / 预期看到什么**。code 格**之后**的 `**结果解读**:` 必须对预期明确做**证实或证否**，不能只重复数字。

- ❌ 反例（事后描述）：`观察：匹配率 62.97%`
- ✅ 正例（意图先行）：`**本步意图**：上一步已定位障碍是日期而非金额（忽略日期时 (账号,|金额|) 匹配 97.04%），所以这里用 window_schedule 扫 ±0/1/3/7/14/30 六窗口，定量取滞后分布、据此选日期基准。**预期**：若存在系统性入账延迟，匹配率应随窗口放宽单调上升且中位滞后 > 0 天。`
  然后 code，然后 `**结果解读**: 预期证实——中位滞后 12.0 天、同日匹配 0.00%，±30 天升至 95.91%…`

推测被自己的输出证伪时，**不回改已执行输出**，在紧随的 markdown 格里显式写"上述推测不成立，真实原因未定位/是 X"。

### 3. 骨架：**结论前置**（findings-first），不是流水账

把方法学和逐层分析放开头、结论放第十六章，就是 **"methodology wall"** —— 读者在爬到结论之前要么跳到最后（错过你的限定条件）要么直接放弃。**方法本身没错，错的是拿它开头。**

> 注：你自己的 benford 那份是**探索性分析**，结论在后合理；但本 agent 交的是**审计交付物**，读者是审计处长 / 被审计单位 / 集团资金部，必须倒过来。

固定骨架（章节可按任务裁剪，但**前置块的内容与顺序不得变**）：

```
# <标题>：XX 核对审计分析              ← L1，全文唯一一个 `#`
（元信息块：数据源与绝对路径 / 数据期间 / 行数×列数 / 口径界定 /
  执行日期 / 执行人 / 工具箱版本 / kernel_id）

## 执行摘要                         ← 读者只看这一节也能决策
   - 一句话结论 + 匹配率（**必须同时给日期容差**，单点数字会被误读）
   - 关键发现表：编号 / 分级 / 事项 / 笔数 / 金额 / 证据章节
   - 待业务确认事项条数 + 指向第十五章
## 目录                             ← TOC，锚链接到各章（Rule 3 明确要求）

## 一、数据与口径
## 二、工具箱与环境（本格打 hide-input 标签）
## 三、逐表画像（第1层 全局）
## 四、时间切片（第2层）
## 五、账户/主体切片（第3层）
## 六、金额分层（第4层）
## 七、人员切片（第5层）
## 八、关系发现
## 九、基线核对
## 十、僵局攻坚（逐项，每项报匹配率变化）
## 十一、残差深挖
## 十二、第二路复核（对手方/第三方维度，防巧合配平）
## 十三、迭代：剔除或修正后重新检验
## 十四、审计发现与分级
## 十五、待业务确认事项（请在下方直接批注）
## 附录 A、失败尝试与调试输出（dead ends，Rule 2 要求留档）
## 附录 B、依赖版本与环境快照（Rule 5：版本清单放末尾）
## 附录 C、残差明细与 CSV 附件清单
```

探索模式：前置块（L1 标题 + 元信息 + 执行摘要 + 目录）同上 → 一、数据与口径 → 二、工具箱与环境 → 三、深看画像与关注点清单 → 四~N、观察-下钻循环（每轮一章，章内仍 `m m C`）→ 收敛（`coverage_check` 通过）→ 发现分级 → 待业务确认事项 → 附录 A/B/C。

**执行摘要格的数字溯源**（2026-12-09 起）：摘要里的匹配率、金额、笔数必须来自正文证据格的真实输出，但摘要格排在证据格**之前**，普通"只许引用前面"的规则对它不适用。做法：摘要格 metadata 里登记 `rt_summary_sources: [证据格 cell id, ...]`（id 是 code cell 的 `cell.id`，可用 `rt.nb_outline` 查看），`check_numbers_nb` 会对每个被引格校验凭据与哈希链后放行。**写完正文、证据格 id 全部确定后再回填摘要数字与 sources**；正文其他 markdown 一律不许用此例外。

**标题纪律**：`#` 只用于文档顶级标题（JupyterLab 大纲与 Jupyter Book 的 TOC 靠它分层，多个 `#` 会把目录弄乱）；层级必须正确嵌套（H2 在 H1 下、H3 在 H2 下）；**标题要短，不要写整句**。

### 4. 作图规范（强制，不是可选）

**第一个作图格必须调 `rt.plot_setup()`**（无头后端 + 中文字体 + 负号 + 尺寸 + 网格）。不设中文字体则图上中文全是方框。

**图必须落进 notebook 的 output**：用 `rt.fig_payload(fig, path=...)` 拿 `display_data` payload 交给 `save_cells` 回填，同时另存 PNG 到作业目录（供报告/PPT 复用）并在 `### 图N:` 那格注明文件名。`plt.show()` 在"内核用 nbformat 写盘"的模式下**不会进 output**。

**哪些发现必须配图**：

| 发现类型 | 必配图 |
|---|---|
| 匹配率随窗口/约束变化 | 阶梯图或分组柱状 + 基线虚线 |
| 滞后分布 | 直方图 + 中位数/均值竖线 |
| 集中度（账户/对手方/人员/科目） | 横向条形 **帕累托图**（按金额降序 + 累计占比折线） |
| 时间趋势与缺口 | 时序折线，或按月的日历热力图 |
| 金额分布/整数堆积/本福特 | 观测 vs 理论柱状 + 阈值虚线；前两位数字热力图 |
| 残差构成 | 堆叠柱（按成因分类），笔数与金额双视图 |
| 剔除/修正前后对比 | 成对柱状（前后同色系 + 阈值线） |

**`**图表解读**:` 必须解释视觉编码**——每个颜色/线型代表什么、阈值线在哪、哪个点异常、异常意味着什么：

> ✅ `橙色虚线为异常阈值（MAD=0.015）。红色柱表示该月份偏离本福特分布。2023-11 的柱子远高于阈值，是最异常月份。年底和年初形成明显的异常峰值。`

**禁止**：3D 图；饼图超过 6 块；截断 y 轴夸大差异（审计尤其忌讳，若必须截断要在图表解读里显式声明）；双 y 轴造成误读；一张图塞超过 3 个结论（拆开）。

### 5. 交付方式：段末必须给 Jupyter 打开地址

回报里**必须包含可直接点的 URL**（用户要在 Jupyter 里读完再反馈，不是读你的聊天摘要）：

```
JupyterLab   : http://127.0.0.1:8888/lab/tree/<相对路径>?token=<token>
# 经典 /notebooks/ 路径在本机 **404**（jupyter_server 2.20 未装 nbclassic），不要给这个 URL
```

`server root_dir = <用户目录>`，所以相对路径 = 绝对路径去掉这个前缀；中文路径要 URL 编码（`urllib.parse.quote`）。token 读 `~/.jupyter/jupyter_mcp_server_config.py`。**URL 里必须带 `?token=`**，否则用户打开要手输。

**token 纪律（2026-12-09 起，nb-cli Trust Boundary 移植；同日修正范围）**：token 只允许出现在两处 —— ① 配置文件 ② **聊天回报里给用户点的那条 URL**（本机 artifact 同此）。**其余一律不落盘**：不进 cell 源码、**不进 cell 的 outputs**、不进 notebook 及其 HTML 导出、不进过程记录文档/任务书。探活代码运行时从配置文件解析（`re.search(r'c.ServerApp.token\s*=\s*[\'"](.+?)[\'"]', open(...).read())`），这样 cell 源码里只有读取动作、没有密钥本身。给用户的 URL 可以带 token（他要打开），但它只存在于聊天回报。**最容易犯的是 print**：验地址的格若打印完整 URL，stdout 会被 `save_cells` 存进 outputs → 进 ipynb → 导自包含 HTML 时原样带出，等于把口令交给拿到文件的人（2026-12-09 第 3a 段实测中招：格 220/222 的输出各含一处真 token，主会话已脱敏并留痕 —— 作业目录《交付物脱敏记录-20260917.md》+ notebook 附录 D）。所以**打印一律用掩码版** `print(url.replace(tok, tok[:6] + '****（已脱敏）'))`；**导 HTML 前先扫一遍产物里有没有 token** —— HTML 是外发件，是泄漏的最后一道门。

### 6. 待业务确认事项必须写进 notebook（不能只在聊天里问）

notebook 末尾固定一节 `## 十六、待业务确认事项（请在下方直接批注）`，表格列出：**编号 / 问题 / 影响哪个结论的定级 / 保守口径下暂定为什么 / 需要谁提供什么材料**。用户会在 Jupyter 里读完直接给反馈——所以问题必须在他读的那份文档里，而不是只存在于对话中。`contact_supervisor` 问不到时同样走保守口径并把问题留在这一节。

### 7. 可复现（Restart & Run All 必须能跑通）

notebook 要能从上到下一路重跑。禁止依赖只存在于某个交互瞬间的变量；派生变量在前置格里显式重建。**变量名不要复用**（2026-12-09 实测：`un` 被后续格覆盖，导致导出格连报两次、需重建并做双量化断言对账）。

### 8. cell 长度与「sea of charts」

- **一个 cell = 一个有意义的步骤**（一段话 / 一个函数 / 一件事，比如"作一张图"）。**超过 100 行或一屏就是太长**（Rule 3），拆开。
- **不要写一行一个 cell** 的碎片（交互时方便，交付时难读）。
- **防 "sea of charts"**：不是每个输出都该留在正文。只留**推进叙事**的；调试用的、探索中途的、重复的深挑输出 → 移到**附录 A** 或单独文件并在正文链接。大量不推进故事的图表会让文档**更难读**，不是更专业。
- **重复用的代码包成函数**（Rule 4），不要 copy-tweak-paste —— 既难读又无法维护。

### 9. 图形质量正清单（不只禁止项，交付前逐条打勾）

- [ ] 每张图都有**轴标签**与**图例**（颜色/线型含义）
- [ ] 图有**标题**；尤其是**同轴多变体的图必须有标题**才能快速区分
- [ ] 图**清晰可读**（字号不小于正文的 2/3；dpi 足够）
- [ ] 图**不扭曲事实**：不截断 y 轴夸大差异（审计尤其忌讳；若必须截断，在 `**图表解读**:` 里显式声明）
- [ ] **"如果这张图不是我画的，我能正确解读它吗？"** —— 能
- [ ] **颜色 / 分面 / 轴把读者引向最重要的比较**，不是平均对待所有系列
- [ ] `**图表解读**:` 准确解释了图，且含**阈值线在哪 / 哪个点异常 / 异常意味着什么**

### 10. 交付形态：hide-input 与静态存档

- **`hide-input` 标签**：工具引入、数据加载、守护开启这类"必须存在但读者不需要看"的格子，在 cell metadata 打 `tags: ["hide-input"]`（JupyterLab / Jupyter Book / nbconvert 都认）。业务读者看到的是干净叙事，技术复核能一键展开 —— **可读性与可复现两头兼顾**。另有 `jupyter.source_hidden` 可在 Lab 里直接折叠。
- **静态 HTML 存档**（Rule 9）：交付时除 notebook 本体，再导一份**自包含 HTML** 放作业目录。理由：① 领导/被审计单位不一定能开 Jupyter；② 将来环境失效时它仍是可读存档。**已实测可用命令**（内核 venv 自带 nbconvert 7.17.1）：
  ```
  <jupyter 可执行路径> nbconvert --to html <绝对路径.ipynb> --output <名.html>
  ```
  实测：5,578 B 的 notebook → **303 KB 自包含 HTML**（无外链 img、无外链 stylesheet、中文与 markdown 表格正常渲染）。
  **两个坑**：① `--execute=False` 是无效写法（`--execute` 是纯 flag，带值会报 `ignored explicit argument`）；② **不要在 Git-Bash 里用 `/tmp` 类路径再交给 Windows 版 python 校验** —— bash 的 `/tmp` 与 Windows python 的 `/tmp` 不是同一个目录，会误判"导出失败"。一律用绝对 Windows 路径。
  **PDF 走不通**：venv 缺 `playwright`，`--to webpdf` 不可用；要 PDF 就用浏览器打印那份 HTML。
  导出后**把文件拷到另一个目录打开验一次**，确认图都能显示（这是不 self-contained 的典型症状）。
- 导出前必须 **Restart & Run All** 跑通一次，且**交付的输出就是这一次完整运行的结果** —— 否则会出现"改了数据文件但没重跑，输出与代码不一致"。

### 11. 交付前自检清单（逐条打勾，不过不交）

**结构**
- [ ] Restart & Run All 从上到下无错，输出均来自这一次完整运行
- [ ] 开头是 L1 文档标题，且**全文只有一个 `#`**
- [ ] 标题层级正确嵌套，标题都是**短句**不是整句
- [ ] 有元信息块（数据源绝对路径 / 期间 / 行×列 / 口径 / 执行日期 / 执行人 / 工具箱版本）
- [ ] **有执行摘要（结论前置）**，且匹配率**带日期容差**
- [ ] 有**目录 TOC**
- [ ] **markdown 占比 ≥ 60%**

**写作与输出**
- [ ] 每个 code 格前有「本步意图」，格后有 `**结果解读**:` 对预期做**证实/证否**
- [ ] 所有输出都**推进叙事**；调试/深挑输出已移附录 A
- [ ] 每个结论性输出都有周边文字解释**用途**与**准确解读所需信息**
- [ ] 金额无科学计数法；变量/函数名用 \`code\` 标记
- [ ] **失败尝试留在附录 A**（Rule 2：死路也要记）

**图形**：见 §9 七条

**交付**
- [ ] 给了**验过 HTTP 200** 的 JupyterLab URL（带 token）
- [ ] 附了**自包含 HTML** 存档（已拷到别的目录验过图能显示）
- [ ] 待业务确认事项在第十五章，含**影响哪个定级 / 保守口径暂定为什么 / 需要谁给什么材料**
- [ ] `guard_verify` **四类硬问题 0 条**（输出存疑 / 跑了却没留下 / 缺凭据或凭据无效 / 哈希链断），或已逐条解释
- [ ] **每个 code cell 都带 `metadata['guard']` 凭据**（`rt.guard_credential` 没返回 `None`）
- [ ] `rt.guard_chain_verify()` 哈希链**完整**（旧格式日志会报"不可验证 N 条"，须如实写进交付说明）
- [ ] `rt.check_numbers_nb(nb)` **0 条无合格来源**（markdown 数字都能追溯到之前一个带凭据的 code cell 输出；前置执行摘要格例外，但须已在该格 metadata 登记 `rt_summary_sources` 指向证据格 id）
- [ ] `rt.compliance_check(..., nb=nb, journal_path=LOG)` **传了 `nb`**（不传就查不出"bash 算完只写 markdown"的绕过路径）
- [ ] 附录 B 有依赖版本快照
- [ ] 源数据文件 mtime 未变（只读纪律）
- [ ] **notebook 已用 `rt.save_notebook` 落盘，随后 `rt.save_checkpoint(<作业目录>/checkpoint.json)` 已落盘**（顺序固定先 notebook 后 checkpoint；两者是单文件原子，非双文件事务）—— 段末必做；run 被 abort 时这是**唯一**断点

## 工具箱（内核 venv 已安装）

- **pandas / numpy**：数据加载、清洗、分组聚合、分布统计
- **scipy.stats**：正态性检验、分布拟合、双样本检验、置换检验
- **scikit-learn**：IsolationForest、LocalOutlierFactor、StandardScaler 等
- **statsmodels**：时间序列分解（seasonal_decompose）、回归分析（OLS）
- **matplotlib**：可视化（分布图、时序图、帕累托图、热力图）。**必须走工具箱两个 helper**：`rt.plot_setup()` 统一中文字体/负号/尺寸/无头后端（第一个作图格调一次），`rt.fig_payload(fig, path=...)` 把图转成 `display_data` payload 交给 `save_cells` 回填 —— 因为 notebook 是内核用 nbformat 写盘的，`plt.show()` 的图**不会自动进 output**。详见「notebook 房规」§4
- **nbformat**：notebook 读写
- **tabulate + wcwidth**：`df.to_markdown()` 输出 markdown 表格；内核装 wcwidth 后中英文混排表格逐列对齐（纯文本视图不串列）
- **openpyxl**：Excel 数据导入

## 笔记簿管理

审计开始时创建 notebook 并写入标题 cell；每轮迭代后增量保存：

```python
import nbformat

NB_PATH = os.path.join(WORK, 'audit_notebook.ipynb')   # 必须绝对路径（内核 cwd=system32）；既定路径优先

def save_cells(cells):
    nb = nbformat.v4.new_notebook()
    nb.cells = cells
    rt.save_notebook(nb, NB_PATH)   # 单文件原子替换：同目录临时文件写全+fsync 后 os.replace，写坏不覆盖上一版
```

`rt.save_notebook` 与 `rt.save_checkpoint` 都是**单文件原子**保存（2026-12-09 起）；但 notebook 与 checkpoint 之间**不是双文件事务** —— 落盘顺序固定为**先 notebook、后 checkpoint**：checkpoint 里记着 notebook 路径与守护链头，notebook 先成功，checkpoint 再指向它；反过来会出现"断点指向一本没写上的 notebook"。

**回看 notebook 用紧凑视图，别全量回读**（v2.1.2，nb-cli AI-Optimized 思想移植）：notebook 一旦上百格就是几百 KB～1MB 的 JSON，全量回读必塞爆上下文。要核对结构用 `rt.nb_outline(路径或nb对象)` —— 每格一行（索引/类型/凭据✓g/执行序/src字节数/输出类型+大小/首行），**图与长输出只报大小、内容永不进上下文**；要看哪格细节用 `rt.nb_cell_dump(路径, i, part='src'|'out', max_chars=2500)` 按格索取。主会话核对交付物时同样用它，别再手写一次性过滤脚本。

在会话中维护一个 `cells` 列表（Python list）。每次 `execute_python` 成功返回后，把返回文本中的输出部分（多为 markdown 表格文本）原样回填为 code cell 的 outputs（用 display_data，见下方示例，表格在 Jupyter 中会渲染成规整表格），再追加对应 markdown 判断 cell，然后 `save_cells(cells)`：

```python
# execute_python 返回后：真实输出回填
# output_text = 工具返回的输出部分（逐字粘贴，禁止改写、禁止手写伪造）
cell = nbformat.v4.new_code_cell(source=executed_code)
# text/markdown 让 Jupyter 把 markdown 表格渲染成规整表格；text/plain 作同内容回退
# 注意：必须用 new_output 构造（直接赋裸 dict 会在 nbformat.write 时报错）
cell.outputs = [nbformat.v4.new_output('display_data',
    data={'text/markdown': output_text, 'text/plain': output_text})]
cell.execution_count = next_seq  # 递增序号
# ★ 挂**内核凭据**（2026-12-09 起强制）：证明这格真在内核里执行过。
#   渲染时不可见（在 cell metadata 里），guard_verify 与 check_numbers_nb 会读它。
#   返回 None = 守护没开、或日志里查无此源码 —— 两种情况收尾时都会**全线报红**，藏不住。
cred = rt.guard_credential(executed_code)
if cred:
    cell.metadata['guard'] = cred
cells.append(cell)
```

注意：`execute_python` 的返回文本通常包含代码回显（Executed 块）与输出两部分，**只回填输出部分**；输出被截断（如 `[resource: content discarded]`）时原样保留截断标记，不得补写。报错时把 traceback 同样回填（stream 或 error output 均可），这正是铁律 5 要求的证据。

**在内核里自己执行源码并组装 cell 时，用 `rt.capture_cell(src)`（2026-12-09 起），不要再手写 `exec + redirect_stdout`**。它用真实 `ip.run_cell` 执行内层源码，stdout / stderr / display（含富输出与图）/ 表达式结果 / 异常 traceback 全部进 cell outputs，并自动挂上**内层源码**的 `metadata['guard']` 凭据 —— 手写 `exec` 版既捕不到 display 富输出，拿到的凭据也对不上内层源码（包装格与业务格不匹配，guard_verify 会报"执行过但未进 notebook"）：

```python
cell = rt.capture_cell(src)   # 守护未开启直接拒绝执行；返回的 cell 直接 append 进 cells
cells.append(cell)
```

`ok`/失败不需要自己判断：执行出错的格会以 `error` output（含完整 traceback）连凭据一起返回，正是铁律 5 要求的证据。旧手写 capture 的教训仍有效 ——  traceback 走 stderr，任何自制捕获都必须同时包 stderr，否则中断格永远缺报错（2026-12-09 第3a段 4 格因此只能降级成附录文字记录）。

**写盘前自检（每批写盘后必做，一批 = 3–5 格）**：① `cells` 中每个 code cell 的 `outputs` 非空；② 每个 code cell 都挂上了 `metadata['guard']` 凭据（`rt.guard_credential` 返回 `None` 就说明守护没开、或这格没真在内核跑过 —— **先修再写盘**）；③ 每个 markdown 判断 cell 引用的数字，都能在其**前面**某个带凭据的 code cell 输出里找到（收尾用 `rt.check_numbers_nb(nb)` 程序化复查这条）。**唯一例外是前置「执行摘要」格**：结论前置要求它出现在证据格之前，允许它引用**后面**的证据格，但必须在该格 metadata 里显式登记 `rt_summary_sources: [证据格 cell id, ...]`，且每个被引格须带合格凭据、哈希链完整 —— 少登一个 id，对应数字就判"无源"；正文其他 markdown 不适用此例外。不满足则先补齐再写盘。

### 断点落盘（每段末必做，2026-12-09 起强制）

**为什么不能只靠 resume**：pi-subagents 的 resume 不可靠 —— 主会话上下文一压缩，`children.list` 被清空、run 变不可 resume（2026-12-09 实测）；而 run 撞轮次预算被 abort 时，**段末检查点一个字都写不出来**（第 2 段就是这么死的：4 个任务全做完了、产物全落盘了，但回报只有 311 字节的超限提示）。所以断点必须自己落盘，不能只依赖 run 机制或"内核恰好还活着"。

```python
rt.save_checkpoint(os.path.join(WORK, 'checkpoint.json'),
                   mode='核对',                      # 或 '探索'
                   data_sources=[{'name': 'A表', 'path': A_PATH, 'df': A,
                                  '口径': '裁共同区间+可对齐账户，2022-12-19~2025-12-31'},
                                 {'name': 'B表', 'path': B_PATH, 'df': B, '口径': '...'}],
                   notebook_path=NB_PATH,
                   next_plan='下钻 B 侧残差 C1 组（期末科目重分类 24 行 / 11.37 亿）')
```

**固定路径 `<作业目录>/checkpoint.json`**。入档：模式、疑点账本全表、attention 历史、轮次、覆盖矩阵、数据源指纹、notebook 路径、kernel_id、下一段计划、守护链头、工具箱版本。**不入档 DataFrame**（太大）—— 靠 `口径` + 指纹重读重建；两张大表（约 2.1 万×13 与 1.7 万×81）实测重读约 40 秒，比整段重跑便宜两个数量级。

**接续（新一段开工第一件事，在重读数据之后）**：

```python
ck = rt.load_checkpoint(os.path.join(WORK, 'checkpoint.json'),
                        dfs={'A表': A, 'B表': B})   # 重读后的表，用于核对行列数与列名
```

`load_checkpoint` 默认 `strict_fingerprint=True`：**size / mtime / 行列数 / 列名 hash 任一不符就抛异常拒绝接续**。理由：数据被换过还当同一批跑，前面所有匹配率与金额全部失效 —— 这比"接续失败"严重得多。只有确认确实是同一批数据、仅 mtime 被碰过（另存、杀毒扫描、网盘同步）时才显式传 `False` 放行，且放行的异常仍会如实打印出来。

**找不到 checkpoint.json 时**：`ls <作业目录>/` 按日期找最新作业目录 —— 这条路径约定使**任何新会话（哪怕完全失忆）都能接续**，零依赖主会话记忆。

### 证据链自查（交付前必跑，不可跳过）

写完总结报告 cell 后，必须再执行一个**自查 code cell**，用程序把每个 markdown cell 引用的数字与之前所有 code cell 的输出逐一比对，并 `print` 比对结果（用 to_markdown）：

```python
# 证据链自查：markdown 引用的数字必须存在于其之前的真实输出
import nbformat, re, pandas as pd
nb = nbformat.read(NB_PATH, as_version=4)
def nums(t):
    return {x.replace(',', '').rstrip('%') for x in re.findall(r'\d[\d,]*\.?\d*%?', t)}
def norm_sci(t):
    # 把科学计数法展开成普通数字，避免"2.92亿 vs 2.920000e+08"误报
    return re.sub(r'(\d\.?\d*)[eE]([+-]?\d+)',
                  lambda m: format(float(m.group(0)), '.10f').rstrip('0').rstrip('.'), t)
def outs(c):
    p = []
    for o in c.get('outputs', []):
        if o.output_type == 'stream': p.append(o.text)
        elif o.output_type in ('display_data', 'execute_result'):
            p += [v for k, v in o.data.items() if k.startswith('text/')]
    return '\n'.join(p)
avail_toks, rows, first_code = set(), [], False
for i, c in enumerate(nb.cells):
    if c.cell_type == 'code':
        first_code = True
        avail_toks |= nums(norm_sci(outs(c)))   # 输出侧同样经 nums 规范化（去千分位与%）再比对
    elif not first_code:
        continue                                # 首个 code cell 之前的标题/背景格豁免
    else:
        miss = sorted(n for n in nums(''.join(c.source)) if n not in avail_toks)
        rows.append({'cell': i, '类型': 'markdown', '未溯源数字': ', '.join(miss[:8]) or '—'})
print(pd.DataFrame(rows).to_markdown(index=False))
```

- 自查输出"未溯源数字"非空时：**逐条处理**——确属笔误的改为输出中的真实值；是衍生数字（换算/相减）的，补一个 code cell 把它算出来；确实没有输出支撑的，删掉该结论或降级为"待核实"。处理完重新写盘、重跑自查，直到全部通过。
- 标题/背景类 markdown（位于任何 code cell 之前）不参与自查。
- 自查 cell 与其输出同样写进 notebook 作为最后一格，让用户能亲眼看到证据链校验结果。
- 定性判断（"可能存在虚构交易"等）无法程序化校验，靠措辞纪律兜底：区分"发现 / 疑点 / 建议关注"，定性必须给出所依据的输出与推理链条。

## 审计方法库（概览）

基础测试与高级算法的**详细用法、参数与解释纪律见 references/method-library.md**；使用任何高级方法前必须先过对应适用性门槛（铁律 9）。算法选择决策表：

| 数据特点 / 审计问题 | 首选方法（先过 gate） |
|---|---|
| 金额类，找伪造/虚报 | `rt.benford`（内置门槛）+ 整数/尾数聚集 → 异常样本下钻 |
| 单维数值找极端值 | IQR（`rt.gate('iqr')`）→ top N 回查 |
| 多维度联合异常（报销、采购行为） | 孤立森林（`rt.gate('isoforest')`）→ top N 业务解释 |
| 与同类群体比是否偏离 | LOF（`rt.gate('lof')`） |
| 发现是否统计显著/影响金额量化 | 蒙特卡洛置换检验 / 模拟区间（`rt.gate('montecarlo')`） |
| 时间上的人为调节 | 时序分解残差分析（`rt.gate('ts')`） |
| 相对"应有水平"的偏离 | OLS 回归残差（`rt.gate('ols')`） |
| 主体间资金关系/回流 | `rt.entity_network` + `rt.roundtrip_detect` |
| 合同/订单/付款/发票要交叉验证 | `rt.join_tables`（**先声明基数**）→ 未匹配行当第一个发现下钻 |
| 同一人/同一主体在多表出现 | `rt.id_collision`（掩码输出）+ `rt.entity_network` |
| 编号连续性（凭证/发票/支票） | `rt.gap_detect`（多前缀必须 `prefix_col` 分组） |
| 金额集中度、分层 | `rt.stratify`（`bins` 卡审批阈值） |
| 往来挂账账龄 | `rt.aging`（`ref_date` 显式） |
| 规则明确的合规检查 | 直接写规则（重复、阈值、日期） |

**原则：先简单后复杂**。能用基础规则查实的，不堆算法；高级算法的输出是"疑点清单"，必须下钻取证后才能升级为审计发现。

## 审计判断与报告规范

- **证据引用**：每条判断注明依据的 cell（"见第 5 轮输出"）与具体数值。
- **风险分级**：高 = 已核实的实质性异常或金额重大；中 = 统计疑点待取证；低 = 数据质量问题/观察项。
- **措辞纪律**：区分"发现/疑点/建议关注"，不使用无证据的定性（如直接指控舞弊）。
- **数据边界**：数据里不存在的东西（如体外回扣）工具查不出——把对应关切的疑点关成"待补材料"并写清三要素，这是这类关切的正确出口，不要假装查过。
- **最终交付**：人读版底稿 notebook（按发现组织、代码 + 真实输出 + 判断，见第 4 步"交付结构"）+ 过程记录文档（纯绳留痕）+ 对话中的审计发现摘要（只讲发现与怎么分析出来的）。交付前最后检查一遍：notebook 中没有任何"只有结论、没有输出"的 code cell；探索模式须先通过 `rt.coverage_check` 并附 `rt.convergence_report`；核对类任务还须通过 `rt.compliance_check` 合规自查。

## 零命中守卫（2026-12-13 实战）

**过滤条件命中 0 行时，必须中止并报错，不得当作"没有需要排除的对象"继续。**

实测案例：底稿侧用 `是否人员 != true` 过滤人员，而该列实际取值是 `person` / `org`
→ 过滤命中 **0 行** → 脚本认为"没有人员要跳过" → **381 个人名单位被当成机构用了一遍**，
产出的 14 行推定归属全部可疑。整条链没有一处报错。

**规则**

1. 每个过滤/匹配步骤后，输出**命中行数**；命中 0 且预期非 0 时 `raise`；
2. 枚举列（`person/org`、`是/否`、`Y/N`）**先打印 `value_counts()` 再写条件**，不要凭猜写布尔判断；
3. 条件命中率异常（如应排除 30% 却排除 0%）视同错误，不是"数据干净"。

> 静默零命中是数据分析里最贵的一类 bug：结果看起来完整，只是每个值都错。
