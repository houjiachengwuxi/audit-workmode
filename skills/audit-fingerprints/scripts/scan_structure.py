# -*- coding: utf-8 -*-
"""scan_structure.py — 送审工作簿结构卫生扫描（audit-fingerprints 技能自带）

只读；不改任何文件。用法:
    python scan_structure.py <book.xlsx | 文件夹> [--json out.json]

扫 9 类形态：DUP_SHEET_NAME / ANON_SHEET / PHANTOM_COLS / SEQ_FORMULA_CHAIN /
JUNK_DEFINED_NAMES / EXTERNAL_LINKS / STRAY_SERIAL / 隐藏统计。
high = 必须退回补元数据；low = 记录在案。
"""
import argparse
import io
import json
import os
import re
import sys
import time
import warnings
import zipfile
from collections import Counter

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
warnings.filterwarnings('ignore', message='Print area cannot be set.*')

try:
    import openpyxl
except ImportError:
    sys.exit('需要 openpyxl: pip install openpyxl')

XLSX = ('.xlsx', '.xlsm', '.xltx', '.xltm')
ANON_RE = re.compile(r'^[-—\s]*(?:(?:内审|外审|专审|核审)|(?:高品|研发)[-—](?:专审|专项))\d*$')
JUNK_DN_RE = re.compile(r'^_\d')


def scan_book(path):
    out = {'book': os.path.basename(path), 'sheets': 0, 'hidden': 0, 'visible': 0, 'findings': []}

    def add(level, code, detail):
        out['findings'].append({'level': level, 'code': code, 'detail': detail})

    last_err = None
    wb = None
    for attempt in (1, 2):
        try:
            wb = openpyxl.load_workbook(path, data_only=False, read_only=False)
            last_err = None
            break
        except Exception as e:
            last_err = e
            if attempt == 1:
                time.sleep(2)  # 编制方可能正在写入（torn read），等 2 秒重试一次
    if last_err is not None or wb is None:
        add('error', 'OPEN_FAIL', '%s（注：簿正被写入时并发读取即报此错，待停笔复扫）' % str(last_err)[:130])
        return out
    names = wb.sheetnames
    out['sheets'] = len(names)
    out['sheet_names'] = names

    dups = {k: v for k, v in Counter(names).items() if v > 1}
    if dups:
        add('high', 'DUP_SHEET_NAME', '；'.join('%s×%d' % (k, v) for k, v in dups.items()))
    anon = [n for n in names if ANON_RE.match(n.strip())]
    if anon:
        add('high', 'ANON_SHEET', '；'.join(anon) + '（需人工确认客户名是否在表内）')

    for n in names:
        try:
            ws = wb[n]
        except Exception:
            continue
        if ws.sheet_state != 'visible':
            out['hidden'] += 1
        else:
            out['visible'] += 1
        try:
            if ws.max_column and ws.max_column > 50:
                add('high', 'PHANTOM_COLS', '%s: 声称%d列' % (n, ws.max_column))
        except Exception:
            pass
        try:
            af = 0
            for row in ws.iter_rows(min_row=1, max_row=min(ws.max_row or 1, 200), min_col=1, max_col=1):
                c = row[0]
                if c.data_type == 'f' or (isinstance(c.value, str) and c.value.startswith('=')):
                    af += 1
            if af:
                add('low', 'SEQ_FORMULA_CHAIN', '%s: A列公式串号%d个（插行即断号）' % (n, af))
        except Exception:
            pass
        try:
            stray = 0
            mc = min(ws.max_column or 1, 60)
            for row in ws.iter_rows(min_row=1, max_row=min(ws.max_row or 1, 200), min_col=13, max_col=mc):
                for c in row:
                    if isinstance(c.value, (int, float)) and 40000 <= c.value <= 50000:
                        stray += 1
            if stray:
                add('low', 'STRAY_SERIAL', '%s: 远端疑似残留串行日期%d个' % (n, stray))
        except Exception:
            pass

    try:
        dn = list(wb.defined_names.keys()) if hasattr(wb.defined_names, 'keys') else list(wb.defined_names)
        junk = [d for d in dn if JUNK_DN_RE.match(str(d))]
        if junk:
            add('low', 'JUNK_DEFINED_NAMES', '%d个粘贴残留，如 %s' % (len(junk), '、'.join(str(x) for x in junk[:5])))
    except Exception:
        pass
    try:
        links = getattr(wb, '_external_links', []) or []
        if links:
            tg = []
            for l in links:
                t = getattr(getattr(l, 'file_link', None), 'Target', None)
                if t:
                    tg.append(t.replace('\\', '/').split('/')[-1])
            add('low', 'EXTERNAL_LINKS', '%d个外部链接: %s%s' % (len(links), '、'.join(tg[:4]), '…' if len(tg) > 4 else ''))
    except Exception:
        pass
    try:
        wb.close()
    except Exception:
        pass
    return out


def main():
    ap = argparse.ArgumentParser(description='送审工作簿结构卫生扫描（只读）')
    ap.add_argument('path', help='xlsx/xlsm/xltx/xltm 文件或其所在文件夹')
    ap.add_argument('--json', default=None, help='把完整结果写入该 JSON 文件')
    args = ap.parse_args()
    p = args.path
    if os.path.isdir(p):
        books = [os.path.join(p, f) for f in sorted(os.listdir(p))
                 if f.lower().endswith(XLSX) and not f.startswith('~')]
    elif p.lower().endswith(XLSX):
        books = [p]
    else:
        sys.exit('仅支持 xlsx/xlsm/xltx/xltm 或其所在文件夹')
    if not books:
        sys.exit('未找到工作簿')
    results = [scan_book(b) for b in books]
    folder_findings = []
    if len(books) > 1:
        name_map = {}
        for r in results:
            for s in r.get('sheet_names', []):
                name_map.setdefault(s, []).append(r['book'])
        for s, bs in sorted(name_map.items()):
            if len(bs) > 1:
                folder_findings.append({'level': 'high', 'code': 'XBOOK_DUP_SHEET',
                                        'detail': '%s 出现在 %d 个簿: %s' % (s, len(bs), '、'.join(bs))})
                print('   [high] XBOOK_DUP_SHEET: %s 出现在 %d 个簿: %s' % (s, len(bs), '、'.join(bs)))
    hi = lo = 0
    for r in results:
        hi += sum(1 for f in r['findings'] if f['level'] == 'high')
        lo += sum(1 for f in r['findings'] if f['level'] == 'low')
        print('== %s: %d sheets (hidden %d / visible %d)' % (r['book'], r['sheets'], r['hidden'], r['visible']))
        for f in r['findings']:
            print('   [%s] %s: %s' % (f['level'], f['code'], f['detail'][:160]))
    print('---- 合计: books=%d, high=%d, low=%d ----' % (len(results), hi, lo))
    if hi:
        print('high 命中 → 先退回编制方补元数据，再开始实质复核')
    if args.json:
        with open(args.json, 'w', encoding='utf-8') as fh:
            json.dump({'books': results, 'folder_findings': folder_findings, 'high': hi, 'low': lo},
                      fh, ensure_ascii=False, indent=1)
        print('JSON 已写入: ' + args.json)


if __name__ == '__main__':
    main()
