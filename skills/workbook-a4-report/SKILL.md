---
name: workbook-a4-report
description: 把所内底稿系统（主系统/辅系统 xlsx）导出为可打印/可归档的 A4 报告式 LaTeX/PDF——共享工具链 a4wp。当业主要求「底稿导出 PDF / 报告式打印 / A4 LaTeX 版 / 按报告体例排版 / 重新出 PDF」或要改版式（字号、表头、页眉页脚、隐藏空表、宽表通栏、样张）时用。触发词：A4、报告式、LaTeX、PDF、打印、导出、排版、表头、页眉、待签、分栏、通栏、隐藏空表、样张、a4wp、底稿成册。
---

# workbook-a4-report：底稿 → A4 报告式 LaTeX/PDF（a4wp）

> 工具链唯一来源：`{{TOOLKIT}}\tools\a4wp\`（含 `CHANGELOG.md` 版本史）
> 入口：`{{TOOLKIT}}\bin\a4wp.cmd --project "<项目根>" --stage all`
> 本 skill 讲：**什么时候用、怎么跑、怎么改、什么算通过、哪些坑别再踩**。

## 1. 一条命令跑全流程

```cmd
:: 首次：在项目里生成配置模板（只生成 a4wp.json 并退出）
{{TOOLKIT}}\bin\a4wp.cmd --project "<项目根>" --init
:: 核对 <项目>\0_协同工作区\4_工具\a4wp.json（workbook / client / client_full / target_dir）
:: 全流程（约 4–6 分钟；12 并行）
{{TOOLKIT}}\bin\a4wp.cmd --project "<项目根>" --stage all
```

阶段可单跑/拼接：`--stage inventory,hide,gen,compile,assemble,qa,reports,samples,deliver`；
`--only A24-3,B6-2` 只重出指定表（gen/compile）；`--workers 12` 改并行度。

| 阶段 | 脚本 | 作用 |
|---|---|---|
| inventory | `inventory_full.py` | 只读盘点簿：每表 state/维度/有效区/公式/合并/打印设置 → `build/inventory_full.json` |
| hide | `hide_index.py` | 复现精简.xlsm `RunAuditCheck_KJ` 口径判未填写表 + `manual_hide` 人工名单 → `excluded.json` / `hide_decision.json` |
| gen | `gen_all_v3.py` | 读只读副本 `src/workbook.xlsx` → 每表 `sheets/sNNN.tex`、wrapper、`items_v3.json`（含零值段/空行/空列隐藏记录） |
| compile | `compile_all_v3.py` | 并行 XeLaTeX 编译 → `build_v3/pdf/*.pdf` + `compile_stats.json`（页数/overfull/缺字） |
| assemble | `assemble_v3.py` | PyMuPDF 合并、左下角页脚「工作表：X（本表第 a/b 页）」、书签与目录 → 最终 PDF |
| qa | `qa_check_v3.py` | **门槛**（失败退出 5）：A4、页脚/页眉、书签、待签 0 页、全局页码 0 页、金额 token 缺 0、CJK 未解释 0、缺字 0、编译失败 0 → `qa_results.json` |
| reports | `write_reports_v3.py` | 转换检查报告、转换清单、隐藏未填写底稿清单、工作簿盘点报告、转换日志 |
| samples | `make_samples_v3.py` | 抽 1–2 页出样张 PDF+PNG（`samples` 可指定；缺省自动挑 ≥3 页的表） |
| deliver | `deliver_v3.py` | 旧版改名备份 → 复制成品包 + `_源码`（工具快照、excluded、qa）+ `复跑.cmd` 到 `target_dir` |

中间产物全在 `<项目>\0_协同工作区\4_工具\a4wp_work\`（只读副本、build、build_v3、out_stage_v3），**不碰客户原件**；源工作簿 SHA256 前后一致（deliver 会打印两遍哈希）。

## 2. 项目差异只在 `a4wp.json`

```json
{ "client": "<客户简称>", "client_full": "<被审计单位全称>", "window": "2025 年审",
  "workbook": "4.1_项目承做-财务报表审计\\所内底稿系统_….xlsx",
  "pdf_name": "所内底稿系统_<被审计单位全称>2025年审_A4_报告式LaTeX.pdf",
  "target_dir": "4.1_项目承做-财务报表审计\\2_实质性底稿\\_LaTeX导出",
  "workdir": "0_协同工作区\\4_工具\\a4wp_work",
  "index_sheets": ["索引_KJ", "索引_SW"],
  "manual_hide": {"A6-3": "表体为空、无实质数据（表体核查）"},
  "keep_visible": [],
  "samples": [["A24-3",1,""],["A24-3",2,"续页"]], "workers": 12 }
```

- 隐藏口径有两条腿：**索引口径**（自动，`索引_KJ/索引_SW` 判 □）＋**人工/表体核查**（`manual_hide`，索引里没有但确实空或未做的表；**要人看过才写**）。
- 想强制显示某表 → `keep_visible`。
- 换客户不用改代码；报告里的被审计单位名、PDF 名、目录都由配置来。

## 3. 版式规则（**改版式先读 `references/版式规范.md`**）

- 三线表（0.8/0.45/0.8pt，无竖线无底纹）；每表**通栏**：左侧标签列最左、数值列最右对齐；`width=\linewidth`。
- 唯一字号体系：正文 10.5/16.6、表 9.0/8.0（报表 8.5/7.5）、节 11.5、标题 16；表内字号阶梯 9.0→8.0→7.2→6.5→6.0→5.5→5.0→4.6→4.4pt **只在放不下时逐级下降**。
- **宽表按 1 页宽通栏**（v3.2）：文本列自动换行（约 7 字宽；≥10 字符的 ASCII 串可在 8 字符处断）；数值列只在必要时压缩最宽的列（千分位逗号 / 日期连字符处 `\allowbreak`，表头可换到 2 字）；横版 12mm 页边（版心 273mm）。
- 表头：多级表头整组 `rowhead` 跨页重复；**表体不做纵向 `\SetCell[r=]`**（longtblr 会挂）；跨列表头文字用 `\parbox`，宽度取压缩后的 `collen`（不是自然宽）。
- 其余：`待签` → 3cm 签名下划线；无「第 N 页 / 共 M 页」；页脚仅左下「所内底稿系统 2025 年审 ｜ 工作表：X（本表第 a/b 页）」；续页页眉 **左＝被审计单位、右＝索引+底稿名（续）**；零值段整段隐藏（`hidden_zero_rows` 记入 items，QA 跳过这些行）。

## 4. 什么算通过（QA 门槛，exit 5 = 未过）

`a4_ok`；页脚缺失 0；页眉缺失 0；书签不匹配 0；「待签」0 页；「第N页/共M页」0 页；金额 token 缺失 0；CJK 未解释 0 表；缺字 0 表；编译失败 0。另外看 overfull 清单（少量 ≤3mm 且目视不压字可接受，记入报告）。
**不要为了让门禁过而放宽断言**——每次放宽都要在 `CHANGELOG.md` 写清原因（业主同意）。

## 5. 常见改法 → 改哪里

| 要改什么 | 位置 |
|---|---|
| 字号阶梯 / 换行策略 / 数值压缩 | `textable_report_v3.py` → `plan_table()`（`cands`、`_text_min_w`、`_num_wrap_min`、`_shrink_to`） |
| 页边 / 版心 | `gen_all_v3.py` 的 `geo` 与 `textable_report_v3.py` 的 `PORTRAIT_MM` / `LANDSCAPE_MM`（两者要一致！） |
| 页眉页脚 / 待签下划线 / 三线表线宽 / 标题字号 | `auditwp_v3.sty`；页脚文字在 `assemble_v3.py` |
| 零值段隐藏判据 | `textable_report_v3.py` → `hide_zero_sections()` / `_table_substantive()` / `_text_substantive()` |
| 索引口径隐藏 | `hide_index.py`（`SPECIAL` 特别条件在 config `special_checks`） |
| 排除/保留某表 | `a4wp.json` 的 `manual_hide` / `keep_visible` |
| 报告文字 | `write_reports_v3.py`（项目专属章节只对配置里指定的 `client` 输出，其他客户自动省略并加生成说明） |

改完引擎：先 `--stage gen,compile --only <黄金样张>` 抽检，再全量；**改完必须更新 `CHANGELOG.md` 并跑一次全量 QA**。

## 6. 黄金样张（回归抽检清单，10 张就够抓大部分坑）

| 表 | 抓什么 |
|---|---|
| A24-3 固定资产折旧计算表 | 28 列×313 行 1 页宽（4.6pt）、数值换行、跨列表头 |
| A9 其他应收款 | 零值子段隐藏、通栏对齐 |
| B7-4\|5-1 | 合并表头 + 多块并段（曾「太丑」） |
| B10-3 | 表头整组跨页重复 |
| ZK10 | 附件空表隐藏（曾整表被误藏） |
| 首页/封面（首张） | 首个 `firstpage` 样式、署名区 |
| ZK3.1 | 报表勾稽/报表行（8.5pt） |
| S600 / G600 | 税务申报表多级表头、跨列表头 parbox、宽表压缩 |
| Z12.1 | 错报汇总（符号列/34mm、借贷配平） |

## 7. 坑（详见 `references/业主裁定与教训.md`）

1. **不要整簿 openpyxl 往返**（丢 drawings/ActiveX/图片）；只读 `src/workbook.xlsx` 副本。
2. `re.sub` 替换串里的 `\a` 是 BEL（`\allowbreak` 会变成 `^^G`）→ 用 `lambda` 或双反斜杠。
3. `tex_escape` 已经会插 `\allowbreak{}`（`_ / + =` 后）——再对整串按 ASCII 词切会把 `\textbackslash` 切坏 → 正则要 `(?<![\\A-Za-z0-9])`。
4. `\SetCell[r=]` 只能在表头行；表体纵向合并会让 longtblr 跨页挂死。
5. longtblr 的跨列表头 `\parbox` 宽度必须用**压缩后 collen**（否则表头把表撑出 57mm，行尾被裁、字被吞）。
6. 改 `colspec` / 宽度后，`_est_flex_widths` 必须按 collen 估算 X 列实际宽，不能还拿自然宽。
7. 隐藏/零值：`build_model` 记 `hidden_zero_rows`，QA 必须跳过这些行，否则「隐藏 ≠ 丢数」的账对不上。
8. 报告数字（页数、隐藏数、零值段）都从 `qa_results.json` / `items_v3.json` 读，不手抄。
9. 大目录别全盘 `os.walk`（客户资料数 GB）：`discover_workbook` 只扫 `4_*`／`底稿` 两层。
10. 沙箱 shell 引号：中文/正则一律写 patch 脚本文件再跑，不要内联 `python -c` 拼长串。

## 8. 交付包长什么样

```
<target_dir>\
  <pdf_name>                        最终 A4 报告式 PDF
  转换检查报告.md / 转换清单.json / 隐藏未填写底稿清单.md / 工作簿盘点报告.md / 转换日志.txt
  复跑.cmd                          → a4wp.cmd --project <项目根> --stage all
  sheets/  styles/  pdf_sheets/  样张\{PDF,PNG}\
  _源码\  a4wp 工具快照 + excluded.json / hide_decision.json / qa_results.json / a4wp.json / README.txt
```

## 9. 参考

- `references/版式规范.md`：字号/线宽/页边/表头/页眉页脚一览（改版式的唯一依据）
- `references/业主裁定与教训.md`：三轮 12 条业主意见 → 做法 → 代价，及踩坑记录
- `{{TOOLKIT}}\tools\a4wp\CHANGELOG.md`：版本史（只追加）
- `{{TOOLKIT}}\skills\audit-xlsx\SKILL.md`：底稿簿安全写读（上游）
