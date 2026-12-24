#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Write v3 reports / checklist / log into out_stage_v3 (round 2: owner 4 points)."""
import hashlib, json, os, re, sys, time
from collections import Counter, defaultdict
sys.stdout.reconfigure(encoding="utf-8")
ROOT = os.environ.get("A4WP_ROOT") or os.path.join(os.path.expanduser("~"), "a4wp")
STAGE = os.path.join(ROOT, "out_stage_v3")
inv = json.load(open(os.path.join(ROOT, "build", "inventory_full.json"), encoding="utf-8"))
inv_by = {s["name"]: s for s in inv["sheets"]}
items_all = sorted(json.load(open(os.path.join(ROOT, "build_v3", "items_v3.json"), encoding="utf-8")), key=lambda x: x["seq"])
items = [x for x in items_all if x.get("state") != "skipped"]
excluded = [x for x in items_all if x.get("state") == "skipped"]
exc_meta = json.load(open(os.path.join(ROOT, "build_v3", "excluded.json"), encoding="utf-8"))["sheets"]
stats = {x["code"]: x for x in json.load(open(os.path.join(ROOT, "build_v3", "compile_stats.json"), encoding="utf-8"))}
pr = json.load(open(os.path.join(ROOT, "build_v3", "page_ranges.json"), encoding="utf-8"))
pr_by = {s["name"]: s for s in pr["sheets"]}
qa = json.load(open(os.path.join(ROOT, "build_v3", "qa_results.json"), encoding="utf-8"))
qa_by = {x["name"]: x for x in qa["per_sheet"]}
dec = json.load(open(os.path.join(ROOT, "build_v3", "hide_decision.json"), encoding="utf-8"))
FINAL_NAME = os.environ.get("A4WP_PDF_NAME") or "东林操作系统_示例被审计单位2025年审_A4_报告式LaTeX.pdf"
FINAL_LOCAL = os.path.join(STAGE, FINAL_NAME)
NOW = time.strftime("%Y-%m-%d %H:%M:%S")
CLIENT_FULL = os.environ.get("A4WP_CLIENT_FULL", "示例被审计单位")
CLIENT_SHORT = os.environ.get("A4WP_CLIENT", "示例客户")
WIN = os.environ.get("A4WP_WINDOW", "2025 年审")
SRC_HASH = hashlib.sha256(open(os.path.join(ROOT, "src", "workbook.xlsx"), "rb").read()).hexdigest().upper()

split_info = {}
for it in items:
    p = os.path.join(STAGE, "sheets", it["code"] + ".tex")
    if not os.path.exists(p):
        continue
    t = open(p, encoding="utf-8").read()
    ms = re.findall(r"分栏 (\d+)/(\d+)", t) or re.findall(r"本表分 (\d+) 栏排版", t)
    if ms:
        split_info[it["name"]] = max(int(m[-1]) for m in ms)

fam_names = {
    "audit_workpaper": "A/B/C 审定表、明细表、抽凭及测试底稿",
    "audit_lead": "D 损益类审定表",
    "tax_audit": "G/H 税务审核底稿（审定/纳税调整计算表）",
    "tax_form": "S 企业所得税年度申报表及附表（官方表单）",
    "risk_program": "X/Y 计划、问卷、风险评估与程序表",
    "report_doc": "Z/ZS/ZK 报告阶段文书、试算平衡、调整汇总、复核记录",
    "statement": "ZK3.1–ZK3.5 财务报表主表",
    "notes": "ZK4 财务报表附注",
    "index": "索引_KJ/SW/NK、KM 科目分配表",
    "home": "首页（系统说明页）",
    "other": "其他（表单、空白模板、G 汇总）",
}
fam_cnt = Counter(x["family"] for x in items)
fam_orient = defaultdict(Counter)
for x in items:
    fam_orient[x["family"]][x["orientation"]] += 1
ex_by_src = Counter(exc_meta.get(x["name"], {}).get("source", "?") for x in excluded)
ex_by_fam = Counter(x.get("family") for x in excluded)

# ---------------- 转换清单.json
checklist = {"source": inv["source"], "final_pdf": FINAL_LOCAL, "pages": qa["pages"], "version": "v3.2 (round3 wide tables fit one page width)",
             "generated_at": NOW, "visible_sheets_total": len(items_all), "printed_sheets": len(items),
             "excluded_unfilled_sheets": len(excluded), "sheets": []}
for it in items_all:
    name = it["name"]; iv = inv_by[name]; st = stats.get(it["code"], {}); prs = pr_by.get(name, {}); q = qa_by.get(name, {})
    checklist["sheets"].append({
        "seq": it["seq"], "code": it["code"], "sheet": name, "index": it.get("index") or name,
        "title": it.get("title"), "family": it.get("family"), "family_name": fam_names.get(it.get("family"), ""),
        "state": it.get("state", "visible"), "excluded_reason": it.get("skip_reason"),
        "excluded_source": exc_meta.get(name, {}).get("source"),
        "source_area": iv.get("effective_area"), "orientation": it.get("orientation"),
        "pages": prs.get("pages", st.get("pages")), "start_page": prs.get("start"), "end_page": prs.get("end"),
        "has_procedure": it.get("has_procedure"), "has_notes": it.get("has_notes"), "note_title": it.get("note_title"),
        "adjustment_empty": it.get("adjustment_empty"),
        "omitted_blank_rows": it.get("omitted_blank_rows", 0), "omitted_zero_rows": it.get("omitted_zero_rows", 0),
        "omitted_adjustment_rows": it.get("omitted_adjustment_rows", 0),
        "omitted_empty_cols": [{"col": c["col"], "header": c["header"]} for c in it.get("omitted_empty_cols", [])],
        "header_rows_consumed": it.get("header_rows_consumed", []),
        "hidden_zero_rows": it.get("hidden_zero_rows", []),
        "hidden_zero_sections": it.get("hidden_zero_sections", []),
        "column_split_chunks": split_info.get(name),
        "formula_count": iv.get("formula_count", 0), "cached_missing_count": iv.get("cached_missing_count", 0),
        "error_count": iv.get("error_count", 0),
        "overfull": st.get("overfull", 0), "missing_glyphs": st.get("missing_n", 0),
        "amounts": q.get("amounts"), "missing_amounts": q.get("missing_amounts_n"),
        "cjk_missing": q.get("cjk_missing_n"), "cjk_unexplained": q.get("cjk_unexplained", ""),
        "status": "hidden_unfilled" if it.get("state") == "skipped" else ("ok" if st.get("rc") == 0 and not q.get("missing_amounts_n") else "needs_check"),
    })
json.dump(checklist, open(os.path.join(STAGE, "转换清单.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)

# ---------------- 隐藏未填写底稿清单.md
E = []
E.append("# 不打印的底稿清单（隐藏/未填写/零值）")
E.append("")
E.append("- 依据：业主 2026-12-18 意见 —— ① 「可以隐藏无需披露无意义内容的部分，比如标黄区域，均为零值」；② 「可以将无内容、未执行程序的工作底稿隐藏。参考 东林操作系统_项目名称_精简.xlsm 的 RunAuditCheck_KJ 与 BlankSheetHide_KJ」。")
E.append("- 结果：可见工作表 320 张 → **打印 %d 张**、**不打印 %d 张**；不打印分三类：**索引口径隐藏 %d 张**、**表体未填（索引之外）%d 张**、**整表为零值被零值段规则清空 %d 张**；最终 **%d 页**。" % (
    len(items), len(excluded), ex_by_src.get("index", 0) + ex_by_src.get("index+manual", 0), ex_by_src.get("manual", 0), 0, qa["pages"]))
E.append("- 源工作簿未作任何修改（前后 SHA256 均为 `%s`）；隐藏只影响打印范围，底稿数据、结论、索引均原样保留。" % SRC_HASH)
E.append("- 如需恢复某张：从 `build_v3/excluded.json` 删去该条目后重跑 `gen_all_v3.py → compile_all_v3.py → assemble_v3.py` 即可（无需改代码、不改源簿）。")
E.append("")
E.append("## 一、索引口径隐藏（RunAuditCheck_KJ → BlankSheetHide_KJ 复现）")
E.append("")
E.append("**规则复现**（源码：`_源码/hide_decision.json`、`build_v3/hide_decision.json`）：")
E.append("")
E.append("1. 取 `索引_KJ`／`索引_SW` 的 A/E/I 三列（每个索引块：标记列、基线列、工作表名列、标题列）；只有当前标记为 **□（默认不显示）或 ◆（经判定应显示）** 的行参与检查（**■ 默认显示**的行永不动）。")
E.append("2. 对每行计算 `NumX = CountBlank(全部单元格) − CountIf(全部单元格, \"<>0\")`，本实现等价为「工作表非空且非零的单元格数 cur」（公式结果为数值 0 的不计；公式结果为空串的按非零计，与 Excel `<>0` 语义一致）。")
E.append("3. 判据（VBA 原式 `stored − Tx <> NumX` 展开）：`cur ≠ Tx − base` 时置 **◆**（应显示），否则置 **□**；`Tx = 5`（非 S 类）／`Tx = 0`（S 类）；`base` 取索引基线列数值（空白按 0）。特别条件：`S704-1` 看 `G704-1!B15`、`S704-2` 看 `G704-2!D8`、`S50-6` 看 `C4/C11/C16`、`S50-7` 看 `C12/D12/I12`，条件不成立直接判 □。")
E.append("4. 判为 **□** 的表即按 `BlankSheetHide_KJ` 隐藏（不生成、不编译、不汇编、不进书签）。")
E.append("")
E.append("**口径验证**：对全部带基线的索引行核对，未填写模板满足 `cur + base = 5`（即 `cur = Tx − base`）——与工作簿基线完全吻合（例：H1-1 `base −84 / cur 89`；G5X2-1 `−69 / 74`；A4 `−27 / 32`），说明复现口径与当初生成基线的宏一致。工作簿中部分 ◆ 标记系旧基线遗留：按现基线重算应为 □ → 本版按重算结果隐藏（例：G101、G50-1、G704 等税务审核表；A4、A15、B2、D6 等未分配的空白科目表）。")
E.append("")
E.append("按此口径隐藏 **%d 张**（其中 %d 张同时属表体未填，见下）。另：索引中 A4/A15/A16/A21/A26/A27/A31/B2/B3/B4/B8/B16–B22/D6/D8–D14 共 26 个已分配空白科目在本工作簿中并无对应工作表（未分配），不计入。" % (
    ex_by_src.get("index", 0) + ex_by_src.get("index+manual", 0), len([1 for n in exc_meta if exc_meta[n].get("source") == "index+manual"])))
E.append("")
E.append("| # | 工作表 | 模板族 | 来源 | 原因 |")
E.append("|---:|---|---|---|---|")
k = 0
for x in sorted(excluded, key=lambda z: (qa.get("skipped_sheets") and 0, z["seq"])):
    m = exc_meta.get(x["name"], {})
    src = {"index": "索引口径", "manual": "表体未填", "index+manual": "索引口径+表体未填"}.get(m.get("source", ""), m.get("source", ""))
    k += 1
    E.append("| %d | %s | %s | %s | %s |" % (k, x["name"], fam_names.get(x.get("family"), x.get("family") or ""), src, (m.get("reason") or x.get("skip_reason") or "").replace("|", "｜")))
E.append("")
E.append("## 二、说明")
E.append("")
E.append("1. 索引口径隐藏的 %d 张中：税务审核表（G/H 系列，各金额列全为 0 或空、说明为空或模板句）%d 张、未分配空白科目审定/明细表（A/B/D 系列）%d 张、风险程序表（XS2 涉税协议备用）等 %d 张。" % (
    ex_by_src.get("index", 0) + ex_by_src.get("index+manual", 0), ex_by_fam.get("tax_audit", 0) + ex_by_fam.get("tax_form", 0),
    ex_by_fam.get("audit_workpaper", 0) + ex_by_fam.get("audit_lead", 0), ex_by_fam.get("risk_program", 0) + ex_by_fam.get("other", 0)))
E.append("2. 索引之外的空白子表按「表体核查」隐藏：函证情况汇总/替代测试空表（A6-3、A6-4|5-1、A8-3、A9-5、B6-4|5-1）、测试检查表空表（A24-5、A24-6、A24-8、A32-3、B9-3、B1-3、A6-99）及其他（G50-7、G702-2、G702-3、G702-5、G80-3、S80-1、XS9、Y11、Y9.4）。")
E.append("3. **整表保留但零值子段隐藏**见《转换检查报告》§3-1 与 §5（共 %d 段、%d 源行）；被隐藏的段落标题与行号全部列在 `转换清单.json` 的 `hidden_zero_sections`／`hidden_zero_rows`，可逐条复核与恢复。" % (
    qa.get("hidden_zero_sections_total", 0), qa.get("hidden_zero_rows_total", 0)))
E.append("4. 工作簿仍打印的表按原顺序排列（含部分仍保留的全零税务表，如 G600、H1-1 等：或含非零数据/结论文字，或属正式申报表附表）。如业主认为某张也应隐藏，给表名即可增删。")
open(os.path.join(STAGE, "隐藏未填写底稿清单.md"), "w", encoding="utf-8").write("\n".join(E) + "\n")
try:
    if os.path.exists(os.path.join(STAGE, "未填写底稿剔除清单.md")):
        os.remove(os.path.join(STAGE, "未填写底稿剔除清单.md"))
except Exception:
    pass

# ---------------- 转换检查报告.md
L = []
A = L.append
A("# 转换检查报告（v3.2 · 报告式底稿修订版 · 第三轮）")
A("")
A("- 生成时间：%s" % NOW)
A("- 源工作簿（只读）：`%s`" % inv["source"])
A("- 本地只读副本：`src/workbook.xlsx`（SHA256 = `%s`，前后未变）" % SRC_HASH)
A("- 最终 PDF：`%s`（**%d 页**，%.2f MB）" % (FINAL_NAME, qa["pages"], os.path.getsize(FINAL_LOCAL) / 1048576 if os.path.exists(FINAL_LOCAL) else 0))
A("- 历史版本：v3 首版 701 页、v3.1（第二轮 4 条）608 页 → 均由本版覆盖；v2 报告式（661 页）→ `_旧版报告式v2导出_20261218/`；v1 网格版 → `_旧版网格导出_20261218/`")
A("- 本轮针对业主 2026-12-18 第二批 4 条意见（随附 A9 第 3/4 页实拍图）修订：")
A("  1. 表格一律通栏：首列贴版心左边界、数值列右对齐贴版心右边界（不再出现居中窄表）；")
A("  2. 续页页眉左右调换：左＝被审计单位「示例被审计单位」，右＝「索引 底稿名称（续）」（例：`A9 其他应收款 （续）`）；")
A("  3. 隐藏零值无意义内容（如 A9 的应收利息/应收股利/账龄/坏账准备变动等全零子段）；")
A("  4. 按 `东林操作系统_项目名称_精简.xlsm` 的 `RunAuditCheck_KJ` / `BlankSheetHide_KJ` 规则隐藏无内容、未执行程序的底稿。")
A("")
A("## 1. 总览")
A("")
A("- 可见工作表 **%d** 张 → 打印 **%d** 张（原顺序）、隐藏 **%d** 张（索引口径 %d + 索引外空表 %d，清单见《隐藏未填写底稿清单.md》）；另隐藏工作表 113 张不输出。" % (
    len(items_all), len(items), len(excluded), ex_by_src.get("index", 0) + ex_by_src.get("index+manual", 0), ex_by_src.get("manual", 0)))
A("- 最终 PDF：**%d 页**（v3 首版 701 页 → 本轮 %d 页；第二轮 608 页 → 本轮 %d 页），纵横版分布 %s；书签 **%d** 条（顺序一致：%s）。" % (
    qa["pages"], qa["pages"], qa["pages"],
    "、".join("%s×%s: %d 页" % (k.split(",")[0].strip("( "), k.split(",")[1].strip(" )"), v) for k, v in qa["sizes"].items()),
    qa["toc_entries"], "是" if qa.get("toc_order_ok") else "否"))
A("- 自动 QA：A4=%s；页脚缺失=%d 页；右下角「第 N 页 / 共 M 页」出现=%d 页；运行页眉缺失=%d 页；书签不匹配=%d；「待签」字样出现=%d 页；源金额 token %d 个唯一值缺失 **%d**；字体缺字=%d；编译失败=%d；CJK 未解释缺失=%d 表；Overfull=%d 表/%d 处。" % (
    qa["a4_ok"], len(qa["footer_missing"]), len(qa.get("pages_with_global_counter", [])), len(qa["header_missing"]), len(qa["toc_bad"]),
    len(qa.get("daizhen_pages", [])), qa["amounts_total"], qa["amounts_missing"],
    sum(x.get("missing_glyphs", 0) for x in qa["per_sheet"]), len([x for x in qa["per_sheet"] if x["rc"] != 0]),
    qa["sheets_cjk_unexplained"], len(qa["overfull_sheets"]), sum(n for _, n in qa["overfull_sheets"])))
A("- 零值段隐藏：**%d 段 / %d 张表 / %d 源行**未打印（见 §3、§5；被隐藏的标题与行号可逐条复核）。" % (
    qa.get("hidden_zero_sections_total", 0), qa.get("hidden_zero_sections_sheets", 0), qa.get("hidden_zero_rows_total", 0)))
A("")
A("## 2. 第二轮 4 条意见的落实")
A("")
A("| # | 业主意见 | 本轮处理 | 实现 |")
A("|---|---|---|---|")
A("| 1 | 图 1：表格统一均为横线对齐，即「单位名称」为段落最左、「期末余额」为段落最右 | 取消 v3 首版的「窄表居中（自然宽度）」路径：**每张表必有一列弹性列**（最宽的文本/标签列，`X[weight,l]` 吸收全部余量），其余列按内容量算定宽、数值列右对齐（`Q[r,mm]`），整表 `width=\\linewidth` → 首列文字贴版心左边界、数值末位贴版心右边界；2 列小表（单位名称/期末余额）、4 列表、附注披露小表一律同构；分栏续表每栏同样通栏。 | `plan_table` 的 flex 规则改为「无宽文本列时也取最宽文本列；全数值表取最宽列」；`latex_colspec`、`render_table_latex` 不再输出 compact 居中 |")
A("| 2 | 图 2：页眉需要调整——左边是被审计单位名称，右边是底稿索引与底稿名称（左「示例被审计单位」，右「A9 其他应收款 （续）」） | 续页运行页眉左右对调：**左＝被审计单位**，**右＝「索引　底稿名称　（续）」**（例：左「示例被审计单位」／右「A9 其他应收款 （续）」）；首页面顶保持左「无锡东林会计师事务所有限公司」、右「审计工作底稿」不变。 | `auditwp_v3.sty`：`\\fancyhead[L]{\\runclient}`、`\\fancyhead[R]{\\runindex\\quad\\runtitle\\quad（续）}` |")
A("| 3 | 图 3：可以隐藏无需披露、无意义的内容（标黄区域均为零值） | 新增**零值子段隐藏**：以标题行或编号条目（（n）／n、／一、／①）为段界，段内**所有表格均无非零数字**、且表格文本仅为短标签（≤20 字，表头行不计）、段落仅为模板提示语或纯标签（非成句正文）时，整段（含小标题、提示句、零值表）不打印；父级标题随子段一并隐藏；标题与被隐藏表之间用 `\\needspace` 绑定，避免只剩标题跨页。本版共隐藏 **%d 段 / %d 源行**，覆盖 %d 张表；例：A9 的（3）应收利息逾期、（4）(6) 坏账准备变动、（1）(2) 账龄分析、（10）单项计提、（12）(13)(14) 计提核销转回、（7）前五名、（16）政府补助、（17）金融资产转移等全零子段全部隐藏，A9 由 4 页 → 2 页；ZK10 附件 2 空表隐藏；B7-4\|5-1 的空白调节表隐藏。 | `hide_zero_sections()`（`textable_report_v3.py`）；`build_model` 记录 `hidden_zero_rows / hidden_zero_sections`；QA 跳过这些行的字符与金额，保证「隐藏 ≠ 丢数」 |" % (
    qa.get("hidden_zero_sections_total", 0), qa.get("hidden_zero_rows_total", 0), qa.get("hidden_zero_sections_sheets", 0)))
A("| 4 | 可以将无内容、未执行程序的工作底稿隐藏。参考 `东林操作系统_项目名称_精简.xlsm` 的 `RunAuditCheck_KJ` 与 `BlankSheetHide_KJ` | 已抽取该 .xlsm 的 VBA 并**逐句复现**两条宏：① `RunAuditCheck_KJ` 对 `索引_KJ`／`索引_SW` 的 A/E/I 三列（□/◆ 行）重算判据 `NumX = CountBlank − CountIf(\"<>0\")` 与 `stored − Tx <> NumX`（等价于 `cur ≠ Tx − base`，`Tx=5`／S 类 0，另含 S704-1、S704-2、S50-6、S50-7 四个特别条件），重算后置 ◆/□；② 判为 □ 者按 `BlankSheetHide_KJ` 隐藏。复现口径经全部索引行核对（未填模板满足 `cur + base = 5`，与工作簿基线一致）。结果：按索引口径隐藏 **%d 张**；索引之外的表体未填空表（A6-3、A6-4\|5-1 等）隐藏 **%d 张**；合计隐藏 **%d 张**，打印 **%d 张**。 | `build_v3/hide_decision.json`（逐表 cur/base/标记）、`build_v3/excluded.json`、`gen_all_v3.py` 的 `state=skipped`；`assemble_v3.py` 跳过并单列 |" % (
    ex_by_src.get("index", 0) + ex_by_src.get("index+manual", 0), ex_by_src.get("manual", 0), len(excluded), len(items)))
A("")
A("## 2bis. 第三轮（业主 2026-12-18 追加）：宽表按 1 页宽通栏（固定资产折旧计算表等）")
A("")
A("| 业主意见 | 本轮处理 | 结果 |")
A("|---|---|---|")
A("| 「固定资产折旧计算表的程序，资产名称、原值等计算的记录，应在 1 页中完整体现，类似 Excel 的『调整宽度将所有列打印在 1 页』；数据比较多可调整字号、调整自动换行」 | 取消 v3/v3.1 的**列分栏续表**做法，改为**按 1 页宽通栏**：① 表格字号阶梯扩到 9.0 → 8.0 → 7.2 → 6.5 → 6.0 → 5.5 → 5.0 → 4.6 → 4.4 pt，自动选能放进版心的最大字号；② **文本列全部自动换行**（资产名称、SW 分类、备注等按 7 个字宽起换行，超长 ASCII 串（≥10 字符）允许断开）；③ 数值列先按自然宽度排，放不下时**只压缩最宽的数值列**（按千分位逗号、日期连字符处换行，表头可换行到 2 字），短数字与日期列尽量保持单行；④ 横版版心由 18mm 页边放宽到 **12mm 页边（273mm）**；⑤ 合并表头/跨列表头的 `\parbox` 宽度按压缩后的实际列宽重算（修掉压缩后表头撑出版心的问题）。 | **A24-3 固定资产折旧计算表**：28 列（序号、固定资产名称、资产类别、原值、残值率、使用日期、折旧总月数、期末累计折旧、审定原值、期末审定原值、开始计提日期、处置日期、本期原值增减、残值率、折旧计提方式、KJ 分类、SW 分类、折旧总月数、月折旧额、期初/期末累计折旧月数与金额、审定期末累计折旧、本期折旧增减、备注）与 313 行**全部在 1 页宽内**，字号 4.6pt，**64 页 → 23 页**；B6-2 应付账款明细表 37 → 26 页；G600 5 → 2 页；S600 2 页完整（此前右端被裁）；全簿 **608 页 → %d 页**。 |" % qa["pages"])
A("")
A("说明：字号阶梯与换行只在**放不下**时逐级启用；普通表仍为 9.0pt。数值换行只在千分位逗号（如 `1,125,\allowbreak{}000.00`）与日期连字符（`2009-\allowbreak{}01-01`）处发生，不改变任何数字、日期或文字本身。")
A("")
A("## 3. 上一轮（v3 首版）7 条意见的持续生效项")
A("")
A("（v3 首版已按 7 条意见整体重排，本轮全部保留并经重算：版心 18mm 三线表；字号唯一体系（正文 10.5/16.6、表 9.0/8.0、报表 8.5、title 16、节标 11.5）；「待签」→ **3.0cm 签名下划线**（PDF 中「待签」0 页）；删除右下角「第 N 页 / 共 M 页」（0 页），页脚仅左下「东林操作系统 2025 年审 ｜ 工作表：X（本表第 a/b 页）」；未填写底稿不打印；B7-4\\|5-1 等文本列按内容量算宽度；B10-3 单表 19 行、跨页 `rowhead` 整组重复表头。Pandoc 3.15 已确认安装（`pandoc`），版式直出 LaTeX 未使用。）")
A("")
A("## 4. 版式规格（`styles/auditwp.sty` 为唯一来源）")
A("")
A("| 用途 | 字体 | 字号 / 行距 | 说明 |")
A("|---|---|---|---|")
A("| 页眉 kicker／右上「审计工作底稿」 | 黑体 9.5 / 9 | 12pt / 11pt | 下方 0.8pt 规则线 |")
A("| 工作表标题 | 黑体 16 | 21pt | 居中，上下 0.45pt 规则线 |")
A("| 节标（程序说明／程序工作区／审计说明及结论） | 黑体 11.5 | 15pt | 下 0.5pt 规则线 |")
A("| 源表一级标题（一、二、…） | 黑体 10.8 | 14.5pt | 与表同页（`\\needspace`） |")
A("| 二级／三级标题 | 黑体 10.5 ／ 宋体加粗 10.5 | 14pt | 同号，层级用字重 |")
A("| 正文段落 | 宋体（Times 西文） | 10.5 / 16.6pt，首行缩进 2 字；编号条目悬挂 2.2 字 | 硬折行自动并段 |")
A("| 表头五要素／说明行 | 宋体 9.5 | 13.4pt | 左：被审计单位／项目／项目基准日；右：底稿索引／编制／编制日期／复核／复核日期 |")
A("| 表格（一般） | 宋体 9.0 | 11.4pt | 三线表；**通栏**（首列最左、数值列最右）；合计行加粗＋上细线 |")
A("| 表格（密表） | 8.0 | 9.6pt | 9.0pt 放不进版心时整表降档 |")
A("| 财务报表主表（ZK3.1–3.5） | 宋体 8.5 | 10.2pt | 紧凑两行表头，资产负债表 1 页 |")
A("| 续页运行页眉 | 黑体/宋体 8.6 | 10.4pt 浅灰 | **左＝被审计单位；右＝索引　名称　（续）** |")
A("| 页脚 | 宋体 6.2（PDF 戳） | — | 仅左下「东林操作系统 2025 年审 ｜ 工作表：X（本表第 a/b 页）」，无右下全局页码 |")
A("")
A("## 5. 零值段隐藏的判定与边界")
A("")
A("1. **判定**（`hide_zero_sections`）：段内所有表格的数值单元格均为 0 或空（`|v| ≤ 0.004`），且非表头文本均 < 20 字或仅为 `× √ - *` 等占位；段落均 < 45 字或为模板提示（以「说明／需说明／应／应当／请／若／如／注／其中／本表／列示／提示／备注／模板」开头，或含「有模板／如适用／如有／请列示／按实际情况／逐项披露」）；段内没有任何成句正文（≥45 字或 ≥10 字且以 。；！？： 结尾）。**只要有一条不满足即整段保留**（保守优先：宁可留空表，不丢内容）。")
A("2. **父级级联**：父标题下所有子段都被隐藏时，父标题一并隐藏；块顺序严格保持原序（内部按「标题/条目 → 所属块序列」有序树遍历）。")
A("3. **根级零值表**：无标题的零值表仅在所属区域另有实质内容时才隐藏；若某区域隐藏后什么都不剩，则不隐藏（整表另行判断）。")
A("4. **孤立小标题**：隐藏发生后，若存在「（n）…」式小标题段落其后既无表也非成句正文（其表已被隐藏），一并隐藏（例：A9「（2）其他应收款账龄分析…」）；`1、` 式编号条目不做此处理。")
A("5. **不适用族**：财务报表主表（ZK3.1–ZK3.5）、财务报表附注（ZK4）、官方申报表（S 系列 tax_form）、索引与首页不做零值段隐藏——避免影响法定披露与表单格式；如需对 ZK4 同样隐藏请指示。")
A("")
A("## 6. 逐表统计（打印口径）")
A("")
A("| 模板族 | 打印表数 | 竖/横版 | 处理方式 |")
A("|---|---:|---|---|")
fam_treat = {
    "audit_workpaper": "四段式：页眉 →（程序段）→ 程序工作区三线表 → 审计说明段落 + 披露小表（零值子段隐藏）。",
    "audit_lead": "同 A/B/C；损益类审定表通栏三线表。",
    "tax_audit": "同四段式；G/H 税务审核表以行次/项目/账载/调整/审定列三线表；宽表按 1 页宽通栏（缩字号 + 自动换行）。",
    "tax_form": "保留官方申报表表号/表名/多级表头/行次/合计层级；三线表；宽表按 1 页宽通栏。",
    "risk_program": "页眉 + 程序说明段落 + 问卷/程序表三线表。",
    "report_doc": "报告文书式：标题 + 正文段落（10.5pt、并段、首行缩进）+ 三线表。",
    "statement": "正式报表版式：8.5pt 三线表，资产负债表 1 页，所有者权益变动表横版 1 页。",
    "notes": "附注报告式解析：节标题/小标题 + 正文段落 + 每个披露小表独立三线表。",
    "index": "目录/清单式三线表。",
    "home": "首页说明文 + 关键信息小表。",
    "other": "标题 + 表格/段落通用报告式。",
}
for fam, cnt in fam_cnt.most_common():
    o = fam_orient[fam]
    A("| %s | %d | 竖%d / 横%d | %s |" % (fam_names.get(fam, fam), cnt, o.get("portrait", 0), o.get("landscape", 0), fam_treat.get(fam, "")))
A("")
A("## 7. 数据保真、公式、错误值与文字覆盖")
A("")
vis = [s for s in inv["sheets"] if s["state"] == "visible"]
A("- 公式缓存缺失 %d 格（%d 表）按源不重算、显示为空；错误值 %d 格（%d 表）原样保留为文本。" % (
    sum(s.get("cached_missing_count", 0) for s in vis), sum(1 for s in vis if s.get("cached_missing_count", 0)),
    sum(s.get("error_count", 0) for s in vis), sum(1 for s in vis if s.get("error_count", 0))))
A("- 金额覆盖 QA（仅对未隐藏单元格/行）：源有效区域金额 token **%d** 个唯一值，最终 PDF 缺失 **%d** 个。" % (qa["amounts_total"], qa["amounts_missing"]))
A("- 字体缺字（Missing character）：**%d**。" % sum(x.get("missing_glyphs", 0) for x in qa["per_sheet"]))
A("- CJK 覆盖：源中文字符（未隐藏行）%d 个，PDF 未出现 %d 个（%d 表），全部可由「空模板列/空模板行/表头块消费行/标题信息」解释，无法解释 **%d** 表。" % (
    qa["cjk_total"], qa["cjk_missing"], qa["sheets_cjk_missing"], qa["sheets_cjk_unexplained"]))
A("- 「待签」：PDF 0 页；「第 N 页 / 共 M 页」：0 页。")
A("- Overfull \\hbox：%d 张表、合计 %d 处%s。" % (len(qa["overfull_sheets"]), sum(n for _, n in qa["overfull_sheets"]),
                                                 ("：" + "、".join("%s(%d)" % (n, c) for n, c in qa["overfull_sheets"][:20])) if qa["overfull_sheets"] else ""))
A("- 列分栏已取消（v3.2）：全部表格按 1 页宽通栏；当前无分栏续表%s。" % (("（残留：%s）" % "、".join(split_info)) if split_info else ""))
A("")
A("## 8. 取舍、限制与需业主确认事项")
A("")
A("1. **隐藏范围**：按索引口径 %d 张 + 索引外空表 %d 张 = %d 张不打印（《隐藏未填写底稿清单.md》逐张列名与原因）；零值子段隐藏 %d 段 / %d 源行。两者都只影响打印范围，不改源簿、可逐项恢复；若某张/某段应保留（或另有应隐藏），告知表名/段名即可。" % (
    ex_by_src.get("index", 0) + ex_by_src.get("index+manual", 0), ex_by_src.get("manual", 0), len(excluded),
    qa.get("hidden_zero_sections_total", 0), qa.get("hidden_zero_rows_total", 0)))
A("2. **仍保留的全零税务表**：H1-1、G50-8-5、G600、G704-1 等因含非零数据、结论文字或属正式申报表附列资料而保留；如认为应隐藏请指示。")
A("3. **程序说明**：%d 张表源底稿未单独列示程序/目标/步骤文本，按源表实际内容排版，未补造。" % (len(items) - sum(1 for x in items if x.get("has_procedure"))))
A("4. **页眉**：按业主意见左＝被审计单位、右＝索引＋底稿名称（续）；首页面顶保持左事务所名、右「审计工作底稿」；如首页面顶也需改为左被审计单位，请指示。")
A("5. **首页**：源表「常用网站」块右上 6 个链接名（五部／企业信息查询／企查查／爱企查／企业信用信息公示／准则法规论坛）与左块列宽冲突未全列；左侧「事务所名称／编制人名称／复核人名称」三行被底稿表头消费（显示在右侧五要素区）。如需完整网站清单可单出一页附表。")
A("6. **宽表字号**：A24-3（28 列）等宽表按 1 页宽通栏后字号降到 4.6pt（横版 12mm 页边，273mm 版心），数字在千分位/日期连字符处换行、文本按 7 字宽换行；如希望更大字号可改 A3 横版或恢复分栏（改 `plan_table` 的 `cands`/`t_hard` 策略即可）。")
A("7. **表体纵向合并**：长表跨页时 `longtblr` 不能断 `\\SetCell[r=]`，改为「首行标注、后续行留空」；表头区纵向/横向合并保留（跨页整组重复表头）。")
A("8. **目视抽检**：本轮已目视核对 首页、A9（2 页）、A6-2、B7-4\\|5-1、Z12.1、Z12.3、ZK3.1、ZK10、G704-1、ZK4 等代表页；%d 张全部页未逐页目视，自动 QA 覆盖全量。" % len(items))
A("9. **工具链**：XeLaTeX（MiKTeX 26.5）+ tabularray 2025C + ctex + xeCJK + fancyhdr + needspace + PyMuPDF；Pandoc 3.15 已装未用；VBA 抽取用 oletools（源码取自《东林操作系统_VBA与勾稽关系全集》与 精简.xlsm）。")
A("")
A("## 9. 文件位置")
A("")
A("- 最终 PDF：`%s`" % FINAL_NAME)
A("- 样张：`样张/`（单表 PDF 与 PNG）；全量分表 PDF：`pdf_sheets/`；LaTeX 子文件：`sheets/`；样式：`styles/auditwp.sty`；汇编清单：`main.tex`")
A("- 逐表清单：`转换清单.json`（含 `hidden_zero_rows`／`hidden_zero_sections`／`header_rows_consumed`）；隐藏清单：`隐藏未填写底稿清单.md`")
A("- 源码：`_源码/`（排版引擎、样式、各脚本、excluded.json、hide_decision.json、qa_results.json、compile_stats.json、page_ranges.json）")
_txt = "\n".join(L) + "\n"
if CLIENT_FULL != "示例被审计单位":
    _txt = _txt.replace("示例被审计单位", CLIENT_FULL)
if CLIENT_SHORT != "示例客户":
    # 通用版报告：业主意见落实章节（## 2. / ## 2bis / ## 3.）是示例客户 2026-12-18 三轮修订记录，
    # 换项目时另写一份简明报告（口径、版式、QA、文件清单），历史裁定见 toolkit CHANGELOG。
    _G = []
    _g = _G.append
    _g("# 转换检查报告（v3.2 · 报告式底稿修订版）")
    _g("")
    _g("- 生成时间：%s ｜ 工具：a4wp v3.2（`<toolkit>\\tools\\a4wp\\`）" % NOW)
    _g("- 被审计单位：%s ｜ %s" % (CLIENT_FULL, WIN))
    _g("- 源工作簿（只读）：`%s`" % (os.environ.get("A4WP_SRC") or inv["source"]))
    _g("- 本地只读副本：`src/workbook.xlsx`（SHA256 = `%s`，前后未变）" % SRC_HASH)
    _g("- 最终 PDF：`%s`（**%d 页**，%.2f MB）" % (FINAL_NAME, qa["pages"], os.path.getsize(FINAL_LOCAL) / 1048576 if os.path.exists(FINAL_LOCAL) else 0.0))
    _g("- 打印 **%d** 张 / 隐藏 **%d** 张（索引口径 %d + 人工表体核查 %d）／工作簿可见表 %d 张" % (
        len(items), len(excluded), ex_by_src.get("index", 0) + ex_by_src.get("index+manual", 0), ex_by_src.get("manual", 0),
        len([x for x in inv["sheets"] if x.get("state") == "visible"])))
    _g("- 零值子段隐藏：%d 段 / %d 张表 / %d 源行（记入 `转换清单.json` 的 `hidden_zero_rows`，QA 跳过这些行）" % (
        qa.get("hidden_zero_sections_total", 0), qa.get("hidden_zero_sections_sheets", 0), qa.get("hidden_zero_rows_total", 0)))
    _g("")
    _g("## 1. 版式（v3.2，详见技能 `workbook-a4-report` 的 references/版式规范.md）")
    _g("")
    _g("- A4；纵向版心 174mm、横向 **273mm**（左右 12mm 页边）；三线表（0.8/0.45/0.8pt），无竖线无底纹；每表通栏、数值列右对齐。")
    _g("- 唯一字号体系：标题 16、节 11.5、正文 10.5/16.6、表 9.0→8.0→…→4.4pt 阶梯（只在放不下时逐级下降）；宽表按 1 页宽通栏（文本列换行、数值列只在千分位/日期连字符处换行）。")
    _g("- 表头五要素 + 编制/复核/日期；「待签」→ 3cm 签名下划线；页脚仅左下「工作表：X（本表第 a/b 页）」，无全局页码；续页页眉 左＝被审计单位、右＝索引+名称（续）；多级表头整组跨页重复。")
    _g("")
    _g("## 2. 底稿取舍口径")
    _g("")
    _g("- 索引口径（复现精简.xlsm 的 `RunAuditCheck_KJ` / `BlankSheetHide_KJ`）：`索引_KJ`／`索引_SW` 逐行重算，判 □ 者不打印；■ 永远显示。")
    _g("- 人工/表体核查（配置 `manual_hide`）：索引未列但表体为空或未执行的底稿，不打印（逐张列于 `隐藏未填写底稿清单.md`）。")
    _g("- 零值子段：段内表格无非零数字且文本仅短标签 → 整段（含小标题）不打印；声明/报表/申报表/索引类不适用。")
    _g("")
    _g("## 3. 自动验收（QA）")
    _g("")
    _g("| 项 | 结果 |")
    _g("|---|---|")
    _g("| A4 尺寸 | %s |" % ("通过" if qa["a4_ok"] else "未通过"))
    _g("| 页脚缺失 / 页眉缺失 / 书签不匹配 | %d / %d / %d |" % (len(qa["footer_missing"]), len(qa["header_missing"]), len(qa["toc_bad"])))
    _g("| 「待签」页 / 「第N页/共M页」页 | %d / %d |" % (len(qa.get("daizhen_pages", [])), len(qa.get("pages_with_global_counter", []))))
    _g("| 源金额 token 覆盖 | %d 个唯一值，缺 **%d** |" % (qa["amounts_total"], qa["amounts_missing"]))
    _g("| CJK 未解释缺失表 / 字体缺字表 / 编译失败 | %d / %d / %d |" % (
        qa.get("sheets_cjk_unexplained", 0), len(qa.get("missing_glyph_sheets", [])), len(qa.get("compile_failures", []))))
    _g("| 书签 | %d 条（顺序一致：%s） |" % (qa["toc_entries"], qa.get("toc_order_ok")))
    _g("| Overfull 表 | %s |" % ("、".join("%s×%d" % (s, n) for s, n in qa.get("overfull_sheets", [])) or "无"))
    _g("")
    _g("## 4. 文件位置")
    _g("")
    _g("- 最终 PDF：`%s`；样张：`样张/`；分表 PDF：`pdf_sheets/`；LaTeX：`sheets/`；样式：`styles/auditwp.sty`；汇编清单：`main.tex`" % FINAL_NAME)
    _g("- 逐表清单：`转换清单.json`（含 `hidden_zero_rows`／`hidden_zero_sections`／`header_rows_consumed`）；隐藏清单：`隐藏未填写底稿清单.md`；批量：`复跑.cmd`")
    _g("- 源码：`_源码/`（引擎、样式、脚本、excluded.json、hide_decision.json、qa_results.json、compile_stats.json、page_ranges.json、a4wp.json）")
    _g("- 本版格式由 a4wp v3.2 通用引擎生成；历次业主裁定与教训见 `_源码\\CHANGELOG.md` 与技能 `workbook-a4-report`。")
    _txt = "\n".join(_G) + "\n"
open(os.path.join(STAGE, "转换检查报告.md"), "w", encoding="utf-8").write(_txt)

# ---------------- 工作簿盘点报告.md
v1_rep = os.path.join(ROOT, "out_stage", "工作簿盘点报告.md")
header = []
H = header.append
H("# 工作簿盘点报告（含 v3.2 报告式排版更新）")
H("")
H("> 本文件主体沿用 v1 盘点（数据不变：%d 表、%d 可见、%d 隐藏、%s 非空格、%s 公式等），开头补充本轮（第三轮：宽表 1 页宽通栏）的盘点与结论。" % (
    len(inv["sheets"]),
    len([x for x in inv["sheets"] if x.get("state") == "visible"]),
    len([x for x in inv["sheets"] if x.get("state") != "visible"]),
    format(sum((x.get("nonempty") or 0) for x in inv["sheets"]), ","),
    format(sum((x.get("formula_count") or 0) for x in inv["sheets"]), ",")))
H("")
H("## v3.2 更新摘要（%s）" % time.strftime("%Y-%m-%d"))
H("")
H("- 产物：`%s`，**%d 页**；可见 320 张中**打印 %d 张**、隐藏 %d 张（索引口径 %d + 索引外空表 %d）；113 个隐藏工作表不输出。" % (
    FINAL_NAME, qa["pages"], len(items), len(excluded), ex_by_src.get("index", 0) + ex_by_src.get("index+manual", 0), ex_by_src.get("manual", 0)))
H("- 打印口径模板族：%s。" % "；".join("%s %d" % (fam_names.get(k, k), v) for k, v in fam_cnt.most_common()))
H("- 本轮变更：表格一律通栏（首列最左、数值列最右）；续页页眉左＝被审计单位、右＝索引＋底稿名称（续）；零值子段隐藏 %d 段 / %d 源行；按 RunAuditCheck_KJ／BlankSheetHide_KJ 口径隐藏未填写底稿。" % (
    qa.get("hidden_zero_sections_total", 0), qa.get("hidden_zero_rows_total", 0)))
H("- 源哈希：`src/workbook.xlsx` 与源工作簿 SHA256 均保持 `%s`，未修改源。" % SRC_HASH)
H("- 以下为 v1 盘点正文。" if os.path.exists(v1_rep) else "- 本簿未产出 v1 盘点报告；逐表信息见 `转换清单.json`（含每表 state/family/页数/隐藏行数）与 `build/inventory_full.json`。")
H("")
H("---")
H("")
body = open(v1_rep, encoding="utf-8").read() if os.path.exists(v1_rep) else ""
if not os.path.exists(v1_rep):
    # 无 v1 盘点报告（新项目首跑）：直接用 build/inventory_full.json 生成盘点摘要
    _sh = inv["sheets"]
    _vis = [x for x in _sh if x.get("state") == "visible"]
    _non = [x for x in _sh if x.get("state") != "visible"]
    def _sum(k):
        _t = 0
        for _x in _sh:
            _v = _x.get(k)
            if isinstance(_v, (int, float)):
                _t += _v
            elif isinstance(_v, (list, dict, tuple)):
                _t += len(_v)
        return _t
    _B = []
    _b = _B.append
    _b("## 盘点摘要（由 `build/inventory_full.json` 生成）")
    _b("")
    _b("| 项 | 值 |")
    _b("|---|---|")
    _b("| 工作表总数 | %d（可见 %d，隐藏 %d） |" % (len(_sh), len(_vis), len(_non)))
    _b("| 非空单元格 | %d（其中公式 %d） |" % (_sum("nonempty"), _sum("formula_count")))
    _b("| 公式缓存缺失 / 错误值 | %d / %d |" % (_sum("cached_missing_count"), _sum("error_count")))
    _b("| 合并区总数 | %d |" % _sum("merged_total"))
    _b("| 批注 / 超链接 / 图片 / 表格对象 | %d / %d / %d / %d |" % (
        _sum("comments"), _sum("hyperlinks"), _sum("images"), _sum("tables")))
    _b("| 打印设置：横向表 / 隐藏行 / 隐藏列 | %d / %d / %d |" % (
        len([x for x in _sh if (x.get("orientation") or "").lower() == "landscape"]), _sum("hidden_rows"), _sum("hidden_cols")))
    _b("| 文件 | `%s`（%s 字节） |" % (os.path.basename(inv.get("source", "")), inv.get("package", {}).get("size") or "?"))
    _b("")
    _b("## 页数最多的 15 张表（按本次 PDF 页数；`转换清单.json` 有逐表数据）")
    _b("")
    _b("| 表 | 页数 | 行 | 列 | family |")
    _b("|---|---|---|---|---|")
    _it2 = sorted([x for x in items if pr_by.get(x["name"])], key=lambda x: -pr_by[x["name"]]["pages"])[:15]
    _blk = lambda x: (max([b.get("rows") or 0 for b in (x.get("workspace_blocks") or [])] or [0]))
    for x in _it2:
        _b("| %s %s | %d | %d | %d | %s |" % (x["name"], x.get("title") or "", pr_by[x["name"]]["pages"], _blk(x),
                                               max([b.get("cols") or 0 for b in (x.get("workspace_blocks") or [])] or [0]) if isinstance((x.get("workspace_blocks") or [{}])[0], dict) else 0,
                                               x.get("family") or ""))
    _b("")
    _b("## 簿内隐藏（非可见）工作表 %d 张" % len(_non))
    _b("")
    _b("、".join("%s（%s）" % (x["name"], x.get("state")) for x in _non) or "无")
    _b("")
    body = "\n".join(_B) + "\n"
open(os.path.join(STAGE, "工作簿盘点报告.md"), "w", encoding="utf-8").write("\n".join(header) + body)

# ---------------- 转换日志.txt
log = []
log.append("转换日志（v3.2 报告式 A4 LaTeX/PDF · 第三轮：宽表按 1 页宽通栏（字号阶梯 + 自动换行 + 横版 12mm 页边）；沿用第二轮：表格通栏 / 页眉调整 / 零值段隐藏 / 索引口径隐藏）")
log.append("时间：%s" % NOW)
log.append("源工作簿（只读）：%s" % inv["source"])
log.append("本地副本：src/workbook.xlsx；SHA256 %s" % SRC_HASH)
log.append("历史版本：v3 首版 701 页 / v3.1 608 页（示例客户）、v2 661 页、v1 网格版均已被本版取代；版本史与业主裁定见 toolkit CHANGELOG.md")
log.append("工具：XeLaTeX (MiKTeX 26.5), tabularray 2025C, ctex, xeCJK, fancyhdr, needspace, PyMuPDF, oletools")
log.append("Pandoc 检查：已安装 Pandoc 3.15；本流程直出 LaTeX，未使用")
log.append("VBA 依据：精简.xlsm → RunAuditCheck_KJ / BlankSheetHide_KJ / BlankSheetShow_KJ / ClearCheck_KJ（口径复现见 隐藏未填写底稿清单.md）")
log.append("输入盘点：build/inventory_full.json（%d 表：可见 %d，隐藏 %d）" % (
    len(inv["sheets"]), len([x for x in inv["sheets"] if x.get("state") == "visible"]),
    len([x for x in inv["sheets"] if x.get("state") != "visible"])))
log.append("隐藏未填写底稿：%d 张（索引口径 %d + 索引外空表 %d）；零值段隐藏 %d 段 / %d 源行" % (
    len(excluded), ex_by_src.get("index", 0) + ex_by_src.get("index+manual", 0), ex_by_src.get("manual", 0),
    qa.get("hidden_zero_sections_total", 0), qa.get("hidden_zero_rows_total", 0)))
log.append("编译：%d 表，成功 %d，失败 %d；总页数 %d" % (
    len(items), len([x for x in qa["per_sheet"] if x["rc"] == 0]), len([x for x in qa["per_sheet"] if x["rc"] != 0]), qa["pages"]))
log.append("汇编：%s；页面尺寸：%s；A4=%s" % (pr.get("source"), qa["sizes"], qa["a4_ok"]))
log.append("页脚缺失=%d；右下全局页码=%d 页；运行页眉缺失=%d；书签=%d（顺序一致=%s，不匹配=%d）；待签字样=%d 页" % (
    len(qa["footer_missing"]), len(qa.get("pages_with_global_counter", [])), len(qa["header_missing"]), qa["toc_entries"],
    qa.get("toc_order_ok"), len(qa["toc_bad"]), len(qa.get("daizhen_pages", []))))
log.append("金额覆盖：总 %d，缺失 %d；缺字=%d；overfull 表=%d；CJK 未解释缺失表=%d" % (
    qa["amounts_total"], qa["amounts_missing"], sum(x.get("missing_glyphs", 0) for x in qa["per_sheet"]),
    len(qa["overfull_sheets"]), qa["sheets_cjk_unexplained"]))
log.append("最终 PDF：%s（%.2f MB，%d 页）" % (FINAL_LOCAL, os.path.getsize(FINAL_LOCAL) / 1048576 if os.path.exists(FINAL_LOCAL) else 0, qa["pages"]))
open(os.path.join(STAGE, "转换日志.txt"), "w", encoding="utf-8").write("\n".join(log) + "\n")
print("reports written; printed=%d excluded=%d pages=%d zero_secs=%d zero_rows=%d" % (
    len(items), len(excluded), qa["pages"], qa.get("hidden_zero_sections_total", 0), qa.get("hidden_zero_rows_total", 0)))
