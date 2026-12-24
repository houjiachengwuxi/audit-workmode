#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""a4wp —— 东林底稿 → A4 报告式 LaTeX/PDF 导出（共享 toolkit 入口）

用法：
    a4wp.py --project <项目根> [--stage all|inventory|hide|gen|compile|assemble|qa|reports|samples|deliver]
            [--workers 12] [--only A24-3,...] [--init] [--config <a4wp.json>] [--workdir DIR]

项目差异全部在 <项目>\\0_协同工作区\\4_工具\\a4wp.json（首次可 --init 生成模板）：
    workbook         工作簿路径（绝对或相对项目根）
    client / client_full  简称 / 全称（被审计单位）
    pdf_name         最终 PDF 文件名
    target_dir       交付目录（默认 4.1_项目承做-财务报表审计\\2_实质性底稿\\_LaTeX导出）
    workdir          中间产物目录（默认 0_协同工作区\\4_工具\\a4wp_work）
    index_sheets     索引表名（默认 ["索引_KJ","索引_SW"]）
    manual_hide      人工/表体核查后要隐藏的表 {表名: 原因}
    keep_visible     强制显示（覆盖索引判定）
    samples          样张 [(表名, 页号, 标签), ...]；缺省自动挑（≥3 页的表各取 1–2 页，上限 40）
    workers          编译并行进程数（默认 12）

产物：<target_dir>/…_A4_报告式LaTeX.pdf + 转换检查报告.md / 转换清单.json / 隐藏未填写底稿清单.md /
      工作簿盘点报告.md / 转换日志.txt / 样张 / 复跑.cmd / _源码
QA 门槛（qa 阶段失败返回 5）：见 GATE_KEYS。
"""
import argparse, hashlib, json, os, shutil, subprocess, sys, time

sys.stdout.reconfigure(encoding="utf-8")
HERE = os.path.dirname(os.path.abspath(__file__))
TOOLKIT = os.path.dirname(os.path.dirname(HERE))  # <toolkit>
PY = sys.executable
DEFAULT_CFG_NAME = "a4wp.json"

GATE = [
    ("a4_ok", True, "A4 尺寸全部正确"),
    ("footer_missing", 0, "左下页脚「工作表：X（本表第 a/b 页）」缺失页数"),
    ("header_missing", 0, "运行页眉缺失页数"),
    ("toc_bad", 0, "书签/TOC 不匹配数"),
    ("daizhen_pages", 0, "出现「待签」字样的页数"),
    ("pages_with_global_counter", 0, "出现「第 N 页 / 共 M 页」的页数"),
    ("amounts_missing", 0, "源金额 token 缺失数"),
    ("unexplained_cjk_sheets", 0, "CJK 缺失未解释的表数"),
    ("missing_glyph_sheets", 0, "字体缺字的表数"),
]


def die(msg, code=3):
    print("[a4wp] " + msg, flush=True)
    sys.exit(code)


def find_project(arg):
    if arg:
        return os.path.abspath(arg)
    cur = os.getcwd()
    for p in [cur] + [os.path.dirname(cur)]:
        pass
    d = cur
    for _ in range(6):
        if os.path.exists(os.path.join(d, "项目.json")):
            return d
        d = os.path.dirname(d)
        if d in ("", os.path.dirname(d)):
            break
    die("找不到项目根：请传 --project <项目根>（含 项目.json）")


def find_config(project, arg):
    cands = [arg] if arg else []
    cands += [os.path.join(project, "0_协同工作区", "4_工具", DEFAULT_CFG_NAME),
              os.path.join(project, DEFAULT_CFG_NAME)]
    for c in cands:
        if c and os.path.exists(c):
            return os.path.abspath(c)
    return None


def discover_workbook(project):
    """只在几个已知位置找主工作簿（不做全盘 walk：客户资料目录可达数 GB）。"""
    cand_dirs = [project]
    try:
        for d in os.listdir(project):
            full = os.path.join(project, d)
            if os.path.isdir(full) and (d.startswith("4_") or d.startswith("4.1") or d in ("底稿", "3_项目承揽")):
                cand_dirs.append(full)
                try:
                    for d2 in os.listdir(full):
                        f2 = os.path.join(full, d2)
                        if os.path.isdir(f2):
                            cand_dirs.append(f2)
                except Exception:
                    pass
    except Exception:
        pass
    best = []
    for root in cand_dirs:
        try:
            files = os.listdir(root)
        except Exception:
            continue
        for f in files:
            if f.startswith("东林操作系统") and f.endswith(".xlsx") and not f.startswith("~$"):
                p = os.path.join(root, f)
                score = 0
                if "4_项目承做" in p or "4.1_项目承做" in p:
                    score += 3
                if "备份" in f or "原始" in f or "辅" in f:
                    score -= 5
                best.append((score, os.path.getmtime(p), p))
    if not best:
        return None
    best.sort(reverse=True)
    return best[0][2]


def init_config(project):
    wb = discover_workbook(project)
    if not wb:
        die("没找到 东林操作系统*.xlsx，请在 a4wp.json 里写 workbook")
    base = os.path.basename(wb)
    name = base.replace("东林操作系统_", "").replace(".xlsx", "")
    # 形如 示例被审计单位2025年审
    year = ""
    for i in range(len(name)):
        if name[i:i + 2] == "年审" or name[i:i + 2] == "年":
            pass
    client_full = name
    for suf in ("2025年审", "2026年审", "2024年审", "年审"):
        if client_full.endswith(suf):
            client_full = client_full[: -len(suf)]
            break
    client_short = client_full
    for suf in ("精密科技有限公司", "技术有限公司", "有限公司", "股份有限公司", "公司"):
        if client_short.endswith(suf) and len(client_short) > len(suf) + 1:
            client_short = client_short[: -len(suf)]
            break
    parent = os.path.dirname(wb)
    target = os.path.join(project, "4.1_项目承做-财务报表审计", "2_实质性底稿", "_LaTeX导出")
    if not os.path.isdir(os.path.dirname(target)):
        target = os.path.join(parent, "_LaTeX导出")
    cfg = {
        "_comment": "a4wp 项目配置：改这里即可，不用改工具代码。--init 生成的只是初值，请人工核对。",
        "_project_root": project,
        "client": client_short,
        "client_full": client_full,
        "window": "2025 年审",
        "workbook": wb,
        "pdf_name": "东林操作系统_%s_A4_报告式LaTeX.pdf" % name,
        "target_dir": target,
        "workdir": os.path.join(project, "0_协同工作区", "4_工具", "a4wp_work"),
        "index_sheets": ["索引_KJ", "索引_SW"],
        "manual_hide": {},
        "keep_visible": [],
        "samples": [],
        "workers": 12,
    }
    cp = os.path.join(project, "0_协同工作区", "4_工具", DEFAULT_CFG_NAME)
    os.makedirs(os.path.dirname(cp), exist_ok=True)
    json.dump(cfg, open(cp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("[a4wp] 已生成配置模板：%s\n  请核对 workbook / client / target_dir 后重跑。" % cp)
    return cp, cfg


def run(script, env, args=(), cwd=None, check=True):
    cmd = [PY, os.path.join(HERE, script)] + [str(a) for a in args]
    t0 = time.time()
    print("[a4wp] >> %s %s" % (script, " ".join(str(a) for a in args)), flush=True)
    r = subprocess.run(cmd, env=env, cwd=cwd or env["A4WP_ROOT"])
    print("[a4wp] << %s rc=%d %.1fs" % (script, r.returncode, time.time() - t0), flush=True)
    if check and r.returncode != 0:
        die("阶段失败：%s rc=%d（已停止）" % (script, r.returncode), 3)
    return r.returncode


def prepare(project, cfg, env):
    wd = env["A4WP_ROOT"]
    src = env["A4WP_SRC"]
    os.makedirs(os.path.join(wd, "src"), exist_ok=True)
    os.makedirs(os.path.join(wd, "tools"), exist_ok=True)
    os.makedirs(os.path.join(wd, "build_v3"), exist_ok=True)
    os.makedirs(os.path.join(wd, "build"), exist_ok=True)
    if not os.path.exists(src):
        die("工作簿不存在：%s" % src)
    dst = os.path.join(wd, "src", "workbook.xlsx")
    need = (not os.path.exists(dst)) or os.path.getsize(dst) != os.path.getsize(src) or \
           int(os.path.getmtime(dst)) < int(os.path.getmtime(src))
    if need:
        shutil.copyfile(src, dst)
        print("[a4wp] 复制只读副本 → %s" % dst)
    for f in os.listdir(HERE):
        if f.endswith((".py", ".sty")):
            shutil.copyfile(os.path.join(HERE, f), os.path.join(wd, "tools", f))
    shutil.copyfile(env["A4WP_CFG"], os.path.join(wd, DEFAULT_CFG_NAME))
    sha = hashlib.sha256(open(src, "rb").read()).hexdigest().upper()
    print("[a4wp] 工作簿 %s  %d B  sha256=%s" % (os.path.basename(src), os.path.getsize(src), sha[:16] + "…"))


def qa_gate(env):
    qp = os.path.join(env["A4WP_ROOT"], "build_v3", "qa_results.json")
    if not os.path.exists(qp):
        return False, ["qa_results.json 不存在"]
    q = json.load(open(qp, encoding="utf-8"))
    fails = []
    for k, want, desc in GATE:
        v = q.get(k)
        if isinstance(v, list):
            v = len(v)
        if k == "unexplained_cjk_sheets":
            raw = q.get("sheets_cjk_unexplained")
            v = raw if isinstance(raw, int) else len(raw or [])
        elif k == "missing_glyph_sheets":
            raw = q.get("missing_glyph_sheets")
            v = len(raw or [])
        if v != want:
            fails.append("%s=%r（应 %r）：%s" % (k, v, want, desc))
    if q.get("compile_failures"):
        fails.append("compile_failures=%r" % (q["compile_failures"],))
    ok = not fails
    print("[a4wp] QA 门槛：%s" % ("PASS" if ok else "FAIL"))
    for f in fails:
        print("   ✗ " + f)
    if ok:
        print("   pages=%s printed=%s hidden=%s | 金额 token %s 缺 %s | 待签 0 页 | 全局页码 0 页 | 缺字 0 | 编译失败 0" % (
            q.get("pages"), q.get("printed_sheets", q.get("printed")), q.get("excluded_count", q.get("hidden_sheets")),
            q.get("amounts_total"), q.get("amounts_missing")))
    return ok, fails


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", "-p")
    ap.add_argument("--config", "-c")
    ap.add_argument("--stage", default="all")
    ap.add_argument("--workers", type=int)
    ap.add_argument("--only")
    ap.add_argument("--init", action="store_true")
    ap.add_argument("--workdir")
    a = ap.parse_args()

    project = find_project(a.project)
    cf = find_config(project, a.config)
    if a.init or cf is None:
        cf, cfg = init_config(project)
        return  # 只生成/刷新配置模板并退出；核对配置后去掉 --init 再跑
    cfg = json.load(open(cf, encoding="utf-8"))
    wb = cfg.get("workbook")
    if wb and not os.path.isabs(wb):
        wb = os.path.normpath(os.path.join(project, wb))
    if not wb or not os.path.exists(wb):
        wb = discover_workbook(project)
        if not wb:
            die("配置里的 workbook 不存在，且未自动找到 东林操作系统*.xlsx")
    target = cfg.get("target_dir") or os.path.join(project, "4.1_项目承做-财务报表审计", "2_实质性底稿", "_LaTeX导出")
    if not os.path.isabs(target):
        target = os.path.join(project, target)
    base = cfg.get("base_dir") or os.path.dirname(target.rstrip("\\/"))
    wd = a.workdir or cfg.get("workdir") or os.path.join(project, "0_协同工作区", "4_工具", "a4wp_work")
    if not os.path.isabs(wd):
        wd = os.path.join(project, wd)
    os.makedirs(wd, exist_ok=True)
    env = dict(os.environ)
    env.update({
        "A4WP_ROOT": wd, "A4WP_SRC": wb, "A4WP_PROJECT": project, "A4WP_KIT": HERE,
        "A4WP_CFG": cf, "A4WP_BASE": base, "A4WP_TARGET": target,
        "A4WP_PDF_NAME": cfg.get("pdf_name") or "东林操作系统_%s_A4_报告式LaTeX.pdf" % cfg.get("client_full", ""),
        "A4WP_CLIENT": cfg.get("client") or "示例客户",
        "A4WP_CLIENT_FULL": cfg.get("client_full") or "",
        "A4WP_WINDOW": cfg.get("window") or "2025 年审",
        "A4WP_SAMPLES": json.dumps(cfg.get("samples") or [], ensure_ascii=False) if cfg.get("samples") else "",
        "PYTHONIOENCODING": "utf-8",
    })
    workers = a.workers or int(cfg.get("workers") or 12)
    stages = [s.strip() for s in a.stage.split(",") if s.strip()]
    if "all" in stages:
        stages = ["inventory", "hide", "gen", "compile", "assemble", "qa", "reports", "samples", "deliver"]
    print("[a4wp] project=%s\n        workbook=%s\n        workdir=%s\n        target=%s\n        stages=%s" % (
        project, wb, wd, target, ",".join(stages)), flush=True)
    prepare(project, cfg, env)
    only = [x.strip() for x in a.only.split(",") if x.strip()] if a.only else []
    for st in stages:
        if st == "inventory":
            run("inventory_full.py", env)
        elif st == "hide":
            run("hide_index.py", env)
        elif st == "gen":
            run("gen_all_v3.py", env, only)
        elif st == "compile":
            run("compile_all_v3.py", env, [workers] + only)
        elif st == "assemble":
            run("assemble_v3.py", env)
        elif st == "qa":
            rc = run("qa_check_v3.py", env, check=False)
            ok, fails = qa_gate(env)
            if not ok:
                die("QA 门槛未通过（%d 项）" % len(fails), 5)
        elif st == "reports":
            run("write_reports_v3.py", env)
        elif st == "samples":
            run("make_samples_v3.py", env)
        elif st == "deliver":
            run("deliver_v3.py", env)
        else:
            die("未知阶段：%s" % st)
    final = os.path.join(target, env["A4WP_PDF_NAME"])
    if os.path.exists(final):
        print("[a4wp] 完成：%s  %.2f MB" % (final, os.path.getsize(final) / 1048576))
    else:
        print("[a4wp] 完成（未交付；PDF 在 %s）" % os.path.join(wd, "out_stage_v3", env["A4WP_PDF_NAME"]))


if __name__ == "__main__":
    main()
