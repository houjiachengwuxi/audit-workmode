#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""真伪辨别 + 资料库 + 回单 的编排层。

recon.py 只管「逐笔比对」，本模块管「文件级真伪辨别」与「样本库」：

  1. 表格类（Excel/CSV）：扫公式——银行导出件是数据快照，不应含任何公式，
     含公式 = 人工编辑/拼接过 = 红级异常。
  2. PDF 类：读 PDF 属性时间（与流水截止日比偏差）+ 文字形态（矢量/扫描）+
     印章颜色（矢量文字 + 黑白章 = 高伪造可能）。
  3. 账户关联度：流水覆盖 ≥3 个账户时，与其它账户零往来的账户属异常，
     账户数越多零往来越可疑。
  4. 资料库：全部文件入库（内容寻址去重），与同银行同格式类历史样本做结构指纹
     对比；跨用户提供时按权限三级判定。
  5. 回单：识别回单 → 同批结构两两对比 → 资料库同银行同类型（企业/个人）样本对比。

用法：
    from auth_pipeline import analyze_files
    res = analyze_files(files, cur_user=..., cur_tenant=..., library_dir=...)
"""
from __future__ import annotations

import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import auth_check          # noqa: E402
import library as lib_mod  # noqa: E402
import receipt_check       # noqa: E402

# ---------------------------------------------------------------- 账户归集

def _norm_acct(s):
    return re.sub(r"\s+", "", str(s or "")).strip()


def _collect_accounts(files):
    """返回 [(账户键, 账户名, 开户行, 文件)]，账户键优先取互转识别的账号。
    回单/文档类文件不是「账户流水」，不计入账户数（否则会虚增账户关联度分母）。"""
    out = []
    for f in files:
        if f.get("is_doc"):
            continue
        d = f.get("ident") or {}
        acct = _norm_acct(d.get("账号"))
        if not acct:
            acct = _norm_acct(f.get("account"))
        name = d.get("账户名") or f.get("account") or "未识别"
        bank = d.get("开户行") or (f.get("own", {}).get("开户行", {}) or {}).get("值", "") \
            or (f.get("title", {}) or {}).get("银行", "") or ""
        out.append((acct or "__unknown", name, bank, f))
    return out


def _linkage(files, accounts):
    """账户级互转判定：一个账户（含其名下多份文件）与其他账户有没有互转。

    判断是二值的，不看笔数多少：有互转 = 正常；整个账户与其他账户零互转 = 可疑。
    互转双方指向对不上（甲认乙 ≠ 乙认甲）属更严重的形态，由 recon 的闭环校验判定。
    返回 {id(file): {...}}，同一账户的多份文件共享同一结果。
    """
    known = {a for a, _, _, _ in accounts if a and not str(a).startswith("__")}
    n_acc = len(known) if known else 0

    # 同一账户的多份文件合并计算：账户名下的对方账号取并集
    peers_by_acct, files_by_acct = {}, {}
    for acct, name, bank, f in accounts:
        if not acct or str(acct).startswith("__"):
            continue
        files_by_acct.setdefault(acct, []).append(f)
        bucket = peers_by_acct.setdefault(acct, set())
        for r in f.get("records") or []:
            peer = _norm_acct(r.get("对方账号"))
            if peer and peer != acct and peer in known:
                bucket.add(peer)

    res = {}
    for acct, name, bank, f in accounts:
        applicable = bool(acct) and not str(acct).startswith("__")
        peers = peers_by_acct.get(acct, set()) if applicable else set()
        res[id(f)] = {"linked": peers, "cnt": 0, "n_acc": n_acc,
                      "applicable": applicable,
                      "已核对文件数": len(files_by_acct.get(acct, []))}
    return res


def _linkage_text(info, acct_name):
    """互转结论只用「有 / 无」两种，不写笔数。"""
    if not info.get("applicable", True):
        return "账户身份未识别（无互转记录），本项无法判定", None, []
    n = info["n_acc"]
    if n < 2:
        return "本批仅 1 个账户，无互转可判", None, []
    if not info["linked"]:
        sev = "中"
        txt = f"⚠ 整个账户与其余 {n - 1} 个账户无任何一笔互转"
        sig = [f"【{sev}】该账户（{info.get('已核对文件数', 1)} 份文件合并）与其余 {n - 1} "
               "个账户无任何一笔交易往来，存在账户拼凑/造假的可能"]
        return txt, "警示", sig
    return "有互转，账户关系正常", None, []


# ---------------------------------------------------------------- 账户性质（资料库可比性）

_CO_HINTS = ("公司", "厂", "店", "部", "中心", "经营", "商行", "合作社", "事务所",
             "工作室", "集团", "银行", "企业", "有限", "实业", "贸易", "经贸", "工贸",
             "商贸", "建材", "门市", "家具", "家私", "木业", "石业", "砂石", "钢化",
             "玻璃", "纺织", "服饰", "服装", "鞋业", "箱包", "食品", "茶业", "酒业",
             "五金", "机电", "机械", "电子", "电器", "汽配", "汽贸", "车业", "塑业",
             "包装", "印刷", "化工", "环保", "能源", "物流", "运输", "仓储", "工程",
             "建设", "装饰", "装潢", "设计", "劳务", "人力", "咨询", "服务", "科技",
             "网络", "信息", "文化", "传媒", "教育", "培训", "医疗", "农业", "养殖",
             "种植", "苗木", "花木", "物资", "设备", "材料", "超市", "酒店", "餐饮",
             "农场", "协会", "学校", "医院", "研究院", "管理局", "管委会")


def _acct_type(name: str) -> str:
    """账户性质：公账 / 私账 / 未判定（按户名形态判断）。

    只给出有把握的判断：命中经营主体特征词 → 公账；纯 2~4 字中文人名 → 私账；
    其余（5~6 字的短名、含数字或境外形态）一律「未判定」，宁可不比对也不错配。
    """
    n = (name or "").strip()
    if not n or n.startswith("未识别") or n.startswith("未判定"):
        return ""
    if n in ("未知", "无", "匿名", "空白", "空", "N/A", "NA"):
        return ""
    if any(k in n for k in _CO_HINTS):
        return "公账"
    core = n.replace("·", "")
    if re.fullmatch(r"[\u4e00-\u9fa5]{2,4}", core):
        return "私账"
    return ""


# ---------------------------------------------------------------- 主入口

def analyze_files(files, cur_user="", cur_tenant="", library_dir="",
                  owner_user="", owner_tenant="", enable_library=True):
    """为每个文件补齐真伪辨别信息，并把文件纳入资料库。"""
    accounts = _collect_accounts(files)
    linkage = _linkage(files, accounts)
    lib = lib_mod.Library(library_dir or lib_mod.DEFAULT_ROOT)

    receipts = []
    for f in files:
        path = f["path"]
        au = {}
        signals = []
        kind = auth_check.file_kind(path)
        au["类别"] = kind

        # ---- 表格类：先定「这件是什么」，再决定要不要判真伪 ----
        # 判据按证据来源拆开：视觉/文件逻辑类（电子章、矢量文字、属性时间、生成工具、公式）
        # 只能基于原件；数据类（互转识别、逐笔比对）原件与解析件都可以用。
        if kind == "表格类":
            creator = auth_check.table_creator(path)
            au["生成器"] = creator or "无记录"
            parsed = auth_check.is_program_table(creator)
            props = auth_check.scan_formulas(path)
            au["公式检查"] = f"{props['结论']}（{props['说明']}）"
            if parsed:
                # 内部转表件：原件上的真伪特征已全部丢失，不做真伪判定
                au["文件角色"] = "内部转表件"
                au["真伪判定"] = "不判定（需核原件）"
                note = (f"该表由程序生成（文件作者 {creator}），不具备银行直出件的电子印章与属性时间特征，"
                        "真伪须以银行出具的原件为准；本件按数据来源使用，不评分")
                if props["结论"].startswith("含"):
                    note += (f"；另检出 {props['公式数']} 处公式，多为程序生成的小计/"
                             "合计行，不作伪造判据")
                au["转表提示"] = note
                signals.append(note)
            else:
                au["文件角色"] = "原件（表格）"
                au["真伪判定"] = "已判定"
                if props["结论"].startswith("含"):
                    au["公式异常"] = True
                    au["公式信号"] = (f"【高】表格内检出 {props['公式数']} 处公式："
                                      f"{'；'.join(props['样例'][:3])}——银行导出件应为数据快照，"
                                      "含公式说明文件被人工编辑或拼接过")
                    signals.append(au["公式信号"])
                elif props["结论"] == "不可检测":
                    au["公式待核"] = True
                    au["公式信号"] = f"【提示】{props['说明']}"
                    signals.append(au["公式信号"])
                else:
                    au["公式通过"] = True
        else:
            au["公式检查"] = "不适用（非表格类文件，无公式概念）"

        # ---- PDF 类：属性时间 + 文字形态 + 印章颜色 ----
        if kind == "PDF照片类" and path.lower().endswith(".pdf"):
            au["文件角色"] = "原件（PDF）"
            au["真伪判定"] = "已判定"
            info = auth_check.analyze_pdf(path, period_end=fmt_end(f))
            au["印章检查"] = _pdf_text(info)
            au["印章级别"] = _pdf_level(info)
            au["印章信号"] = list(info.get("信号") or [])
            signals.extend(au["印章信号"])
            au["pdf_info"] = info
        elif kind == "PDF照片类":
            au["印章检查"] = "照片类文件：矢量文字 / 电子章判据不适用，需人工查看印章颜色与版式"
            au["印章级别"] = ""
        else:
            au["印章检查"] = "不适用（非 PDF 文件）"
            au["印章级别"] = ""

        # ---- 账户关联度 ----
        bank = ""
        if f.get("is_doc"):
            au["关联度"] = "不适用（回单/文档类文件，无逐笔交易可做账户互证）"
            au["关联警示"] = False
            au["关联提示"] = False
            bank = ((f.get("own") or {}).get("开户行") or {}).get("值", "") \
                or (f.get("title") or {}).get("银行", "")
        else:
            info = linkage.get(id(f)) or {"linked": set(), "cnt": 0,
                                          "n_acc": len(accounts)}
            acct_key, acct_name, bank, _f = next((a for a in accounts if a[3] is f),
                                                  ("", "", "", None))
            ltxt, lflag, lsig = _linkage_text(info, acct_name)
            au["关联度"] = ltxt
            au["关联警示"] = (lflag == "警示")
            au["关联提示"] = (lflag == "提示")
            au["关联信号"] = list(lsig)
            signals.extend(au["关联信号"])

        # ---- 验真路径 ----
        paths = auth_check.verify_paths_for(bank, limit=2)
        au["核验路径"] = "\n".join(paths) if paths else ""
        au["银行"] = bank

        # ---- 回单识别 ----
        if receipt_check.looks_like_receipt(path):
            receipts.append(f)

        au["信号"] = signals
        f["auth"] = au

    # ---- 第二遍：全部文件先入库，再做同源样本对比 ----
    # （必须两遍：先入库后比对，否则第一个入库的文件永远找不到样本可比）
    for f in files:
        au = f.get("auth") or {}
        au["库差异"] = False
        path = f["path"]
        kind = au.get("类别", "")
        bank = au.get("银行", "")
        acct_key, acct_name, bank2, _f = next(
            (a for a in accounts if a[3] is f), ("", "", "", None))
        atype = _acct_type(acct_name) or _acct_type(
            ((f.get("own") or {}).get("户名") or {}).get("值", ""))
        if not enable_library:
            au["库对比"] = "资料库入库已关闭（--no-library）"
            continue
        if au.get("文件角色") == "内部转表件":
            au["库对比"] = "程序生成的表格不入库：结构指纹无意义，同源样本应取自银行原件"
            continue
        try:
            fp = lib_mod.build_fingerprint(path)
        except Exception:
            fp = {}
        doc_type = "回单" if f in receipts else "流水"
        subject = receipt_check.detect_subject(path) if doc_type == "回单" else ""
        # 入库记录的期间与笔数以逐笔交易为准：
        # 表格类取逐笔解析结果；文档类取正文抽取的逐笔交易日期行（参考值），
        # 抽不出逐笔日期时才退回正文期间，并明确标注来源，不拿打印日期冒充流水期间
        ts, te = f.get("txn_start") or "", f.get("txn_end") or ""
        if ts and te:
            period = f"{_fmt_day(ts)}~{_fmt_day(te)}"
            n_rows = f.get("txn_rows_est") or 0
        else:
            ds, de = _fmt_day(f.get("start") or ""), _fmt_day(f.get("end") or "")
            period = f"{ds}~{de}" if (ds and de) else (de or ds or "")
            n_rows = f.get("n", 0)
        try:
            rec = lib.add_file(path, {
                "归属用户": owner_user or cur_user,
                "归属人邮箱": "",
                "归属租户": owner_tenant or cur_tenant,
                "银行": bank,
                "账户": acct_name,
                "账户类型": atype,
                "文件类型": doc_type,
                "用户类型": subject or "未判定",
                "起止日期": period,
                "笔数": n_rows,
                "结构指纹": fp,
                "真实性信号": au.get("信号") or [],
            })
            au["库记录"] = rec
            samples = lib.find(bank=bank, kind=kind, doc_type=doc_type,
                               exclude_sha1=rec.get("sha1", ""), acct_type=atype)
            au["库样本数"] = len(samples)
            if not atype:
                # 公账 / 私账性质不明，与任何历史样本都不具可比性，不强行比对
                au["库对比"] = ("账户性质未判定，本次不与历史样本比对"
                                "（只比同银行、同账户性质、同格式的文件）")
            elif not samples:
                au["库对比"] = ("资料库暂无同银行同类样本（本次已入库，"
                                "后续同类文件可直接与此件比对）")
            else:
                diffs = lib_mod.Library.compare_fingerprint(fp, samples)
                lines = []
                for d in diffs[:3]:
                    perm = lib_mod.permission_level(
                        d.get("归属用户", ""), d.get("归属租户", ""),
                        cur_user, cur_tenant)
                    lines.append(f"《{d['样本']}》（{d['归属']} / {d['等级']} {d['评分']}分 / "
                                 f"{perm}）：" + "；".join(d["差异"]))
                    if d["差异"] != ["结构一致，未见差异"]:
                        au["库差异"] = True
                au["库对比"] = f"同银行同类样本 {len(diffs)} 份：" + "\n".join(lines)
                au["库样本"] = samples
        except Exception as e:
            au["库对比"] = f"资料库入库/对比未完成：{e}"

    # ---- 真实度评分（入库后再算，信号此时已齐全）----
    for f in files:
        au = f.get("auth") or {}
        if str(au.get("真伪判定") or "").startswith("不判定"):
            au["评分"] = None
            au["等级"] = "不判定"
            au["评级"] = "不判定（真伪须核原件）"
            continue
        score, level = lib_mod.Library.score(au.get("信号") or [])
        au["评分"] = score
        au["等级"] = level
        au["评级"] = f"{level}（{score} 分）"

    return {"receipts": receipts, "library": lib,
            "library_records": (lib.records() if lib else []),
            "linkage": linkage}


def _fmt_day(x):
    """日期归一为 'YYYY-MM-DD'：支持 datetime 与 8 位 YYYYMMDD 字符串。"""
    if x is None:
        return ""
    if isinstance(x, str):
        s = x.strip()
        if len(s) == 8 and s.isdigit():
            return f"{s[:4]}-{s[4:6]}-{s[6:]}"
        return s
    try:
        return x.strftime("%Y-%m-%d")
    except Exception:
        return ""


def fmt_end(f):
    """流水截止日（YYYY-MM-DD），用于与 PDF 属性时间比偏差。
    表格类流水返回 datetime；回单/文档类返回 'YYYY-MM-DD' 字符串。
    文档类优先取逐笔交易结束日——打印日期晚于末笔交易是常态，拿打印日期比会失真。"""
    e = f.get("txn_end") or f.get("end")
    if isinstance(e, str):
        return e
    try:
        return e.strftime("%Y-%m-%d")
    except Exception:
        return ""


def _pdf_level(info):
    sigs = info.get("信号") or []
    for s in sigs:
        if s.startswith("【高】"):
            return "高"
    for s in sigs:
        if s.startswith("【中】"):
            return "中"
    for s in sigs:
        if s.startswith("【低】"):
            return "低"
    if sigs:
        return "通过"
    return ""


def _pdf_text(info):
    parts = []
    parts.append(f"{info.get('文字形态', '无记录')}文字")
    parts.append(f"印章：{info.get('印章判断', '无记录')}")
    if info.get("时间偏差") and info["时间偏差"] != "无记录":
        parts.append(info["时间偏差"])
    parts.append(f"PDF创建 {info.get('PDF创建时间', '无记录')} / 修改 {info.get('PDF修改时间', '无记录')}")
    sigs = info.get("信号") or []
    if sigs:
        parts.append("；".join(sigs))
    return " | ".join(parts)


# ---------------------------------------------------------------- 回单

def analyze_receipts(receipts, files, cur_user="", cur_tenant="", library_dir="",
                     owner_user="", owner_tenant=""):
    """回单核验：同批结构对比 + 资料库同银行同类型样本对比 + 补充流水建议。"""
    if not receipts:
        return None
    paths = [f["path"] for f in receipts]
    same_batch = receipt_check.compare_receipts(paths)
    lib = lib_mod.Library(library_dir or lib_mod.DEFAULT_ROOT)
    rows = []
    for f in receipts:
        fp = receipt_check.receipt_fingerprint(f["path"])
        subject = receipt_check.detect_subject(f["path"])
        d = f.get("ident") or {}
        bank = d.get("开户行") or (f.get("own", {}).get("开户行", {}) or {}).get("值", "") \
            or (f.get("title", {}) or {}).get("银行", "") or ""
        # 资料库同银行回单样本（区分企业/个人用户）
        samples = lib.find(bank=bank, kind=lib_mod.auth_check.file_kind(f["path"]),
                            doc_type="回单")
        same_kind = [s for s in samples
                     if (s.get("用户类型") or "未判定") == subject]
        cross_kind = [s for s in samples if s not in same_kind]
        cmp_same = lib_mod.Library.compare_fingerprint(fp, same_kind) if same_kind else []
        cmp_cross = lib_mod.Library.compare_fingerprint(fp, cross_kind) if cross_kind else []
        rows.append({
            "file": f,
            "指纹": fp,
            "用户类型": subject,
            "银行": bank,
            "同批对比": same_batch,
            "库同类型样本": cmp_same,
            "库跨类型样本": cmp_cross,
            "核验路径": auth_check.verify_paths_for(bank, limit=2),
            "补充流水建议": receipt_check.cross_check_hint(receipt_check.extract_period(
                receipt_check.read_text(f["path"]))),
        })
    return {"rows": rows, "same_batch": same_batch}
