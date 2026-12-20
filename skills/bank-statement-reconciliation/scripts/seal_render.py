#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""印章像素实测 + 渲染取图（原件层专用，PDF 专用）

为什么需要这个脚本
------------------
1) 「引擎说只有黑白灰像素」常常是**抽样口径**问题：PDF 里的红章常以**矢量闭合图形**绘制，
   而嵌入位图是银行 logo（红像素 0）。只查位图会把 logo 当印章、把矢量红章漏掉。
   本脚本不做「猜哪块是章」，而是把页面上所有**红色连通区域**客观列出来（位置、面积、长宽比），
   由人/模型据此识别印章区。
2) 红像素数值**必须带口径**（dpi + 统计区域 + 像素来源）。本脚本同时给三种口径：
       seal_red_px_page72   印章区在 72dpi 页面渲染下的红像素数
       seal_red_px_native   印章位图原生像素中的红像素数（嵌入图章才有）
       red_px_full_72/300   全页红像素（72dpi / 300dpi）
   三种口径不可互相替代，也不可与别处的数值混用。
3) 章文与章验证码**必须逐字核对**：脚本导出 600dpi 印章区裁图，由人/模型读出章文与验证码，
   不能凭文件名、抬头或对账单名称推断，也不能拿一份的验证码代表同批全部。

用法
----
    python3 seal_render.py --file "A.pdf" --file "B.pdf" \
        --out-dir ./seal_out --json ./seal_audit.json

输出
----
每份 PDF 一条记录：
    pages[].red_regions            页面上每个红色连通区（bbox / 面积 / 长宽比 / 分类）
    pages[].seal_red_px_page72     印章区红像素（72dpi 页面渲染）
    pages[].seal_red_px_native     印章位图原生红像素（无嵌入图章则 0）
    pages[].seal_bbox              印章区 bbox（页面坐标）
    pages[].crop                   600dpi 印章区裁图路径 → 用于逐字核对章文/验证码
    summary.*                      合计与区间
"""

import argparse
import json
import os

try:
    import fitz  # PyMuPDF
except ImportError:  # pragma: no cover
    raise SystemExit("需要 PyMuPDF：pip install pymupdf")

try:
    import numpy as np
    from scipy import ndimage
except ImportError:  # pragma: no cover
    raise SystemExit("需要 numpy / scipy：pip install numpy scipy")

RED_MIN = 110          # r 阈值
RED_DIFF = 50          # r-g / r-b 阈值
MIN_AREA = 20          # 小于该面积的红色噪点不计
BAND_ASPECT = 3.0      # 长宽比 ≥ 该值视为横幅/页眉色带，不计入印章区


def _red_mask(pix):
    arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
    rgb = arr[:, :, :3].astype(np.int16)
    r, g, b = rgb[:, :, 0], rgb[:, :, 1], rgb[:, :, 2]
    return ((r > RED_MIN) & ((r - g) > RED_DIFF) & ((r - b) > RED_DIFF))


def _render(page, dpi, clip=None):
    zoom = dpi / 72.0
    mat = fitz.Matrix(zoom, zoom)
    if clip is not None:
        return page.get_pixmap(matrix=mat, clip=fitz.Rect(clip), colorspace=fitz.csRGB, alpha=False)
    return page.get_pixmap(matrix=mat, colorspace=fitz.csRGB, alpha=False)


def _native_image_red(page, box):
    """印章区若是嵌入位图，数一数该位图原生像素里的红像素（另一种口径）。"""
    if box is None:
        return 0, None
    for img in page.get_images(full=True):
        xref = img[0]
        try:
            rects = page.get_image_rects(xref)
        except Exception:
            continue
        for r in rects:
            if r is None or r.is_empty:
                continue
            if not (r.x0 < box.x1 and r.x1 > box.x0 and r.y0 < box.y1 and r.y1 > box.y0):
                continue
            try:
                d = doc_extract_image(page, xref)
            except Exception:
                continue
            if not d:
                continue
            import io
            from PIL import Image
            im = Image.open(io.BytesIO(d["image"])).convert("RGB")
            a = np.asarray(im).astype(np.int16)
            rr, gg, bb = a[:, :, 0], a[:, :, 1], a[:, :, 2]
            mask = (rr > RED_MIN) & ((rr - gg) > RED_DIFF) & ((rr - bb) > RED_DIFF)
            return int(mask.sum()), "%dx%d" % (im.width, im.height)
    return 0, None


def doc_extract_image(page, xref):
    return page.parent.extract_image(xref)


def analyze_page(page, pno):
    pix72 = _render(page, 72)
    mask = _red_mask(pix72)
    labels, n = ndimage.label(mask, structure=np.ones((3, 3), dtype=int))
    regions = []
    objs = ndimage.find_objects(labels)
    for idx, sl in enumerate(objs, start=1):
        if sl is None:
            continue
        area = int((labels[sl] == idx).sum())
        if area < MIN_AREA:
            continue
        y0, y1 = sl[0].start, sl[0].stop
        x0, x1 = sl[1].start, sl[1].stop
        w, h = x1 - x0, y1 - y0
        aspect = (w / h) if h else 0
        kind = "横幅/页眉色带" if aspect >= BAND_ASPECT else "印章候选"
        regions.append({
            "bbox_px72": [x0, y0, x1, y1],
            "area_px72": area,
            "aspect": round(aspect, 2),
            "kind": kind,
            "pos": "页眉右上" if (x0 > pix72.width * 0.5 and y1 < pix72.height * 0.25) else
                   ("页眉左上" if (x1 < pix72.width * 0.5 and y1 < pix72.height * 0.25) else "其他"),
        })
    regions.sort(key=lambda x: -x["area_px72"])
    seal_regions = [r for r in regions if r["kind"] == "印章候选"]
    full72 = int(mask.sum())
    pix300 = _render(page, 300)
    full300 = int(_red_mask(pix300).sum())

    seal_box = None
    seal_px = 0
    if seal_regions:
        x0 = min(r["bbox_px72"][0] for r in seal_regions)
        y0 = min(r["bbox_px72"][1] for r in seal_regions)
        x1 = max(r["bbox_px72"][2] for r in seal_regions)
        y1 = max(r["bbox_px72"][3] for r in seal_regions)
        seal_px = sum(r["area_px72"] for r in seal_regions)
        # 72dpi 像素坐标 → 页面坐标
        z = 72.0 / 72.0
        seal_box = fitz.Rect(x0 / z, y0 / z, x1 / z, y1 / z)
    native, native_size = _native_image_red(page, seal_box)

    return {
        "page": pno,
        "red_px_full_72": full72,
        "red_px_full_300": full300,
        "red_regions": regions,
        "seal_red_px_page72": seal_px,
        "seal_red_px_native": native,
        "seal_native_size": native_size,
        "seal_bbox_page": [round(v, 1) for v in (seal_box or fitz.Rect())] if seal_box else None,
    }


def analyze(path, out_dir, dpi_full=72, dpi_full2=300, dpi_crop=600):
    base = os.path.splitext(os.path.basename(path))[0]
    doc = fitz.open(path)
    pages = []
    for pno, page in enumerate(doc, start=1):
        rec = analyze_page(page, pno)
        if rec["seal_bbox_page"]:
            box = fitz.Rect(rec["seal_bbox_page"])
            pad = 5
            box = fitz.Rect(max(page.rect.x0, box.x0 - pad), max(page.rect.y0, box.y0 - pad),
                            min(page.rect.x1, box.x1 + pad), min(page.rect.y1, box.y1 + pad))
            os.makedirs(out_dir, exist_ok=True)
            crop = os.path.join(out_dir, "%s_p%d_seal.png" % (base, pno))
            _render(page, dpi_crop, box).save(crop)
            rec["crop"] = crop
        else:
            rec["crop"] = ""
        pages.append(rec)
    doc.close()

    seal_vals = [p["seal_red_px_page72"] for p in pages if p["seal_red_px_page72"] > 0]
    native_vals = [p["seal_red_px_native"] for p in pages if p["seal_red_px_native"] > 0]
    return {
        "file": os.path.basename(path),
        "pages": pages,
        "summary": {
            "full_red_72_total": sum(p["red_px_full_72"] for p in pages),
            "full_red_300_total": sum(p["red_px_full_300"] for p in pages),
            "seal_red_page72_total": sum(seal_vals),
            "seal_red_page72_min": min(seal_vals) if seal_vals else 0,
            "seal_red_page72_max": max(seal_vals) if seal_vals else 0,
            "seal_red_native_total": sum(native_vals),
            "seal_red_native_min": min(native_vals) if native_vals else 0,
            "seal_red_native_max": max(native_vals) if native_vals else 0,
            "note": "全页 / 印章区 / 位图原生三种口径不可混用；章文与章验证码须读 crop 图逐字核对",
        },
    }


def main():
    ap = argparse.ArgumentParser(description="PDF 印章像素实测与高清渲染取图（原件层）")
    ap.add_argument("--file", action="append", required=True, help="PDF 原件，可重复")
    ap.add_argument("--out-dir", default="./seal_out", help="印章区裁图输出目录")
    ap.add_argument("--json", default="./seal_audit.json", help="结果 JSON 输出路径")
    ap.add_argument("--dpi-full", type=int, default=72)
    ap.add_argument("--dpi-full2", type=int, default=300)
    ap.add_argument("--dpi-crop", type=int, default=600)
    args = ap.parse_args()

    out = []
    for f in args.file:
        out.append(analyze(f, args.out_dir, args.dpi_full, args.dpi_full2, args.dpi_crop))
    with open(args.json, "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False, indent=1)
    for rec in out:
        s = rec["summary"]
        print("%s | 72dpi全页红像素 %d | 300dpi全页红像素 %d | 印章区红像素(72dpi页面) 合计%d 每页%d~%d | 位图原生红像素 合计%d 每页%d~%d"
              % (rec["file"], s["full_red_72_total"], s["full_red_300_total"],
                 s["seal_red_page72_total"], s["seal_red_page72_min"], s["seal_red_page72_max"],
                 s["seal_red_native_total"], s["seal_red_native_min"], s["seal_red_native_max"]))
    print("裁图目录: %s" % os.path.abspath(args.out_dir))


if __name__ == "__main__":
    main()
