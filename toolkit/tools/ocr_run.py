#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""按文档类型路由的本地 OCR / 版面提取（全离线，客户资料不出机）。

为什么需要它
------------
审计资料里两类文件混在一起，用同一套处理必然有一边吃亏：

* **数字版 PDF**（银行对账单、报表、合同电子签）：有文本层，直接抽，秒级；
* **扫描件**（发票、回单、验收单、盖章件）：没有文本层，必须 OCR。

实测（2026-12-13，本机 CPU）：

| 样本 | 引擎 | 结果 |
|---|---|---|
| 对账单（数字版，4 页） | pymupdf4llm | 7.8 s / 3,711 字符 / 36 行 Markdown 表格 |
| 验收单（扫描件，1 页） | rapidocr-onnxruntime | 5.8–8.3 s / 36 行 / **置信度 0.997+** |
| 扫描件走 find_tables | PyMuPDF | 无效（无文本层，识别不出表格） |

所以路由规则是：**按页判文本层，页内有字就用文本层，没字才 OCR**——不是整份文件二选一。

用法::

    python ocr_run.py "<文件>" [--out <输出目录>] [--max-pages 50] [--dpi 180]

产物（写 `<输出目录>`，默认与被处理文件同级的 `_ocr/`）：

* `<stem>.md`   —— 逐页 Markdown（文本层保留版面，OCR 页按行输出）
* `<stem>.json` —— 证据：每页用的引擎、耗时、字符数、平均置信度、是否需复核

退出码：0 成功；2 文件不存在/不支持；3 引擎不可用（如实报，不返回占位文本）。
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time
from pathlib import Path

TEXT_MIN_CHARS = 20          # 一页文本层少于这个字数 → 视为扫描页
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp", ".gif"}


def _engine():
    wb = os.environ.get("WORKMODE_WORKBENCH") or str(Path(__file__).resolve().parents[2] / "workbench")
    if wb not in sys.path:
        sys.path.insert(0, wb)
    from workbench import ocr
    return ocr


def process_pdf(path: Path, out_dir: Path, max_pages: int, dpi: int) -> dict:
    import pymupdf

    ocr = _engine()
    t_all = time.time()
    doc = pymupdf.open(path)
    pages_report: list[dict] = []
    md_parts: list[str] = []

    for i in range(min(max_pages, doc.page_count)):
        page = doc[i]
        text = (page.get_text("text") or "").strip()
        if len(text) >= TEXT_MIN_CHARS:
            pages_report.append({
                "page": i + 1, "engine": "pymupdf-text", "chars": len(text),
                "elapsed_ms": 0, "needs_review": False,
            })
            md_parts.append(f"### 第 {i + 1} 页（文本层）\n\n{text}")
            continue

        # 扫描页：渲染后跑本地 OCR
        t0 = time.time()
        pix = page.get_pixmap(dpi=dpi)
        img = pix.tobytes("png")
        res = ocr.ocr_image(img)
        scores = list(getattr(res, "scores", []) or [])
        pages_report.append({
            "page": i + 1, "engine": getattr(res, "engine", "rapidocr"),
            "chars": len(getattr(res, "text", "") or ""),
            "elapsed_ms": int((time.time() - t0) * 1000),
            "mean_score": round(statistics.fmean(scores), 4) if scores else None,
            "lines": len(getattr(res, "lines", []) or []),
            "empty": not (getattr(res, "text", "") or "").strip(),
            "needs_review": True,
        })
        md_parts.append(f"### 第 {i + 1} 页（OCR）\n\n{getattr(res, 'text', '')}")

    total = doc.page_count
    doc.close()
    return _write(path, out_dir, md_parts, pages_report, total, max_pages,
                  round(time.time() - t_all, 2))


def process_image(path: Path, out_dir: Path) -> dict:
    ocr = _engine()
    t0 = time.time()
    res = ocr.ocr_image(str(path))
    scores = list(getattr(res, "scores", []) or [])
    rep = [{
        "page": 1, "engine": getattr(res, "engine", "rapidocr"),
        "chars": len(getattr(res, "text", "") or ""),
        "elapsed_ms": int((time.time() - t0) * 1000),
        "mean_score": round(statistics.fmean(scores), 4) if scores else None,
        "lines": len(getattr(res, "lines", []) or []),
        "empty": not (getattr(res, "text", "") or "").strip(),
        "needs_review": True,
    }]
    return _write(path, out_dir, [f"### 图像（OCR）\n\n{getattr(res, 'text', '')}"],
                  rep, 1, 1, round(time.time() - t0, 2))


def _write(src: Path, out_dir: Path, parts: list[str], pages: list[dict],
           total_pages: int, processed: int, elapsed: float) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    md_path = out_dir / f"{src.stem}.md"
    js_path = out_dir / f"{src.stem}.json"

    scanned = [p for p in pages if p["engine"] != "pymupdf-text"]
    engines = sorted({p["engine"] for p in pages})
    empty_pages = [p["page"] for p in pages if not p["chars"]]
    # 顶层 engine：单一引擎时给名字，混用给 "mixed"。下游按这个字段判"这份是怎么来的"，
    # 不必再遍历 pages（2026-12-13 实测：缺这个字段会让调用方以为引擎是 null）。
    engine_top = engines[0] if len(engines) == 1 else ("mixed" if engines else None)
    md_path.write_text("\n\n".join(parts) + "\n", encoding="utf-8")
    report = {
        "schema": "auditpine.ocr-run/1",
        "source": str(src),
        "engine": engine_top,
        "pages_total": total_pages,
        "pages_processed": processed,
        "pages_truncated": total_pages > processed,
        "pages_scanned": len(scanned),
        "empty_pages": empty_pages,
        "elapsed_s": elapsed,
        "chars": sum(p["chars"] for p in pages),
        "engines": engines,
        "mean_score": (round(statistics.fmean([p["mean_score"] for p in scanned if p.get("mean_score")]), 4)
                       if any(p.get("mean_score") for p in scanned) else None),
        "markdown": str(md_path),
        "pages": pages,
        "review_required": bool(scanned),
        "note": ("OCR 页字段默认「未复核」，必须人工逐项确认后才能进底稿；"
                 "文本层页也需核对页码与断列。" if scanned else
                 "全部来自文本层，未做 OCR；表格断列仍需核对。")
        + (f" 有 {len(empty_pages)} 页 OCR 返回 0 字符（页 {empty_pages}）——可能是空白页/图章页/纯图形，"
           "引用前必须目视原件；不得当作「该页无内容」。" if empty_pages else ""),
    }
    js_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def main() -> int:
    ap = argparse.ArgumentParser(description="按类型路由的本地 OCR / 版面提取")
    ap.add_argument("path")
    ap.add_argument("--out", default="")
    ap.add_argument("--max-pages", type=int, default=50)
    ap.add_argument("--dpi", type=int, default=180)
    a = ap.parse_args()

    src = Path(a.path).expanduser()
    if not src.exists():
        print(f"文件不存在：{src}", file=sys.stderr)
        return 2
    out_dir = Path(a.out) if a.out else src.parent / "_ocr"

    try:
        if src.suffix.lower() == ".pdf":
            rep = process_pdf(src, out_dir, a.max_pages, a.dpi)
        elif src.suffix.lower() in IMAGE_EXT:
            rep = process_image(src, out_dir)
        else:
            print(f"不支持的类型：{src.suffix}（只支持 pdf 与图片）", file=sys.stderr)
            return 2
    except Exception as exc:  # 引擎不可用要如实报，不能返回占位
        print(f"OCR 失败：{type(exc).__name__}: {exc}", file=sys.stderr)
        return 3

    if rep["pages_total"] < 1 or not Path(rep["markdown"]).exists():
        print(f"没有产出：pages_total={rep['pages_total']} markdown_exists="
              f"{Path(rep['markdown']).exists()}（不放行空结果）", file=sys.stderr)
        return 3

    print(json.dumps({k: rep[k] for k in
                      ("source", "engine", "pages_total", "pages_scanned", "empty_pages",
                       "elapsed_s", "chars", "engines", "mean_score", "markdown", "review_required")},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
