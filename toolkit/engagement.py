"""项目承揽文书：模板校验、字段校验、渲染与本地 PDF 预览。只读模板，输出草稿，不签章、不发送。"""
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
from lxml import etree as E
from decimal import Decimal, InvalidOperation
from datetime import date
import argparse, hashlib, json, os, re, shutil, subprocess, sys, tempfile
from contextlib import contextmanager
from uuid import uuid4

HOME = Path(__file__).resolve().parents[1]
ROOT = HOME / 'templates' / 'engagement'
MANIFEST = ROOT / 'manifest.json'
W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'

def check(ok, msg):
    if not ok:
        raise ValueError(msg)

def xml_bytes(t):
    return E.tostring(t, encoding='UTF-8', xml_declaration=True, standalone=True)

def load_manifest():
    check(MANIFEST.is_file(), '缺少 templates/engagement/manifest.json')
    data = json.loads(MANIFEST.read_text(encoding='utf-8'))
    check(data.get('schema') == 'audit-workmode.engagement@1', '模板清单 schema 不符')
    templates = data.get('templates')
    check(isinstance(templates, list) and templates, '模板清单为空')
    return data

def template_by_id(tid, manifest=None):
    manifest = manifest or load_manifest()
    rows = [t for t in manifest['templates'] if t['id'] == tid]
    check(len(rows) == 1, '未知模板: ' + str(tid))
    return rows[0]

def verify_template(t):
    p = ROOT / t['file']
    check(p.is_file(), '模板缺失: ' + t['file'])
    return sha256(p) == t['sha256']

def sha256(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()

@contextmanager
def staging(parent):
    tmp = Path(parent) / ('.building-' + uuid4().hex)
    tmp.mkdir(parents=True)
    try:
        yield tmp
    finally:
        if tmp.exists():
            shutil.rmtree(tmp, ignore_errors=True)

DIGITS = '零壹贰叁肆伍陆柒捌玖'
UNITS = ['', '拾', '佰', '仟']
BIG = ['', '万', '亿', '万亿']

def rmb_upper(amount):
    """人民币金额转大写（debit/credit style）。"""
    try:
        d = Decimal(str(amount).replace(',', '').strip())
    except (InvalidOperation, ValueError):
        raise ValueError('金额格式错误')
    check(d >= 0, '金额不能为负')
    check(d.as_tuple().exponent >= -2, '金额最多两位小数')
    cents = int((d * 100).to_integral_value())
    if cents == 0:
        return '零元整'
    yuan, rem = divmod(cents, 100)
    jiao, fen = divmod(rem, 10)
    def four(n):
        s = ''
        zero = False
        for i in range(3, -1, -1):
            p = (10 ** i)
            digit = (n // p) % 10
            if digit == 0:
                if s:
                    zero = True
            else:
                if zero:
                    s += '零'
                    zero = False
                s += DIGITS[digit] + UNITS[i]
        return s
    parts = []
    groups = []
    n = yuan
    if n == 0:
        parts.append('零')
    else:
        gi = 0
        need_zero = False
        while n > 0:
            g = n % 10000
            if g == 0:
                if groups:
                    need_zero = True
            else:
                txt = four(g) + BIG[gi]
                groups.append(txt)
                if need_zero:
                    groups.append('零')
                    need_zero = False
            n //= 10000
            gi += 1
        # rebuild in correct order with zero insertion between non-adjacent sections
        ordered = []
        total_groups = len(groups)
        # easier: iterate groups from high to low
        vals = []
        n = yuan
        gi = 0
        while n > 0:
            vals.append((gi, n % 10000))
            n //= 10000
            gi += 1
        vals.reverse()
        res = ''
        prev_gi = None
        prev_zero_tail = False
        for gi, g in vals:
            if g == 0:
                continue
            if res and prev_gi is not None and (prev_gi != gi + 1 or prev_zero_tail):
                if not res.endswith('零'):
                    res += '零'
            t = four(g)
            if g < 1000 and res and not res.endswith('零'):
                # leading zeros inside section
                pass
            res += t + BIG[gi]
            prev_gi = gi
            prev_zero_tail = (g % 10 == 0)
        parts = [res]
    out = ''.join(parts) + '元'
    if jiao == 0 and fen == 0:
        return out + '整'
    if jiao > 0:
        out += DIGITS[jiao] + '角'
    elif fen > 0:
        out += '零'
    if fen > 0:
        out += DIGITS[fen] + '分'
    else:
        out += '整'
    return out

def norm_upper(s):
    s = re.sub(r'\s+', '', str(s))
    s = s.replace('人民币', '').replace('圆', '元')
    if s.endswith('元整'):
        return s
    if s.endswith('元'):
        return s + '整'
    return s

def parse_cn_date(s):
    """解析 20xx年x月x日；返回 date 或 None（仅年月）。"""
    m = re.fullmatch(r'\s*(20\d{2})年(\d{1,2})月(?:(\d{1,2})日)?\s*', str(s))
    if not m:
        return None
    y, mo, d = int(m.group(1)), int(m.group(2)), m.group(3)
    try:
        if d is None:
            date(y, mo, 1)
            return 'ym'
        date(y, mo, int(d))
        return 'ymd'
    except ValueError:
        return None

def clean_text(v):
    return str(v).replace('\x00', '').strip()

def format_money(v):
    s = str(v).strip().replace('¥', '').replace('￥', '').replace(',', '').replace('，', '')
    check(s != '', '金额不能为空')
    try:
        d = Decimal(s)
    except InvalidOperation:
        raise ValueError('金额格式错误: ' + str(v))
    check(d >= 0 and d.as_tuple().exponent >= -2, '金额须为非负数且最多两位小数')
    return f'{d:,.2f}'

def validate_and_prepare(t, spec_fields, warnings):
    """返回替换字典（字段名→替换文本）和待填字段列表。"""
    fields = spec_fields or {}
    check(isinstance(fields, dict), 'fields 须为对象')
    known = {f['name']: f for f in t['fields']}
    unknown = [k for k in fields if k not in known and not k.startswith('_')]
    check(not unknown, '未知字段: ' + '、'.join(unknown))
    out = {}
    blanks = []
    for fd in t['fields']:
        name = fd['name']
        raw = fields.get(name)
        if raw is None or (isinstance(raw, str) and raw.strip() == ''):
            if 'default' in fd:
                raw = fd['default']
            elif fd.get('allow_blank'):
                out[name] = fd.get('blank', '')
                blanks.append(name)
                continue
            else:
                raise ValueError('缺少必填字段: ' + name)
        val = clean_text(raw)
        if val == '' and fd.get('allow_blank'):
            out[name] = fd.get('blank', '')
            blanks.append(name)
            continue
        fmt = fd.get('format')
        if fmt == 'money':
            val = format_money(val)
        elif fmt == 'year':
            check(re.fullmatch(r'20\d{2}', val), name + ' 须为四位年份')
        elif fmt == 'year_cn':
            check(re.fullmatch(r'20\d{2}年度', val), name + ' 须形如 2025年度')
        elif fmt == 'cn_date':
            check(parse_cn_date(val) is not None, name + ' 须为有效的 20xx年x月x日')
        if name == '税率':
            if re.fullmatch(r'\d+(\.\d+)?', val):
                val += '%'
        if name in ('甲方', '致', '联系人'):
            check(not re.search(r'[【】\{\}<>]', val) and '待填' not in val and '待确认' not in val, name + ' 不能含占位符或待填标记')
        out[name] = val
    # 金额一致性 / 大写自动生成
    blank_now = set(blanks)
    if '费用小写' in known:
        low = '' if '费用小写' in blank_now else out.get('费用小写', '')
        up = '' if '费用大写' in blank_now else out.get('费用大写', '')
        if low and re.fullmatch(r'[0-9,]+\.\d{2}', low):
            calc = rmb_upper(low)
            if not up:
                out['费用大写'] = calc
                blanks[:] = [x for x in blanks if x != '费用大写']
            else:
                check(norm_upper(up) == norm_upper(calc), f'费用大写与费用小写不一致：{up} vs {calc}')
        elif low:
            raise ValueError('费用小写格式错误')
    if '报价小写' in known:
        low = '' if '报价小写' in blank_now else out.get('报价小写', '')
        up = '' if '报价大写' in blank_now else out.get('报价大写', '')
        if low and re.fullmatch(r'[0-9,]+\.\d{2}', low):
            calc = rmb_upper(low)
            if not up:
                out['报价大写'] = calc
                blanks[:] = [x for x in blanks if x != '报价大写']
            else:
                check(norm_upper(up) == norm_upper(calc), f'报价大写与报价小写不一致：{up} vs {calc}')
        elif low:
            raise ValueError('报价小写格式错误')
    tid = t['id']
    if tid == 'financial-audit':
        if '甲' and out.get('审计年度') and out.get('基准日'):
            check(out['审计年度'] in out['基准日'], '基准日年份与审计年度不一致')
    elif tid == 'high-tech-special':
        years = re.findall(r'20\d{2}', out.get('研发费用年度列表', ''))
        if len(years) != 3:
            warnings.append('研发费用年度列表通常为 3 个年度，请复核: ' + out.get('研发费用年度列表', ''))
        hy = re.search(r'20\d{2}', out.get('高新收入年度', '') or '')
        if hy and years and hy.group(0) not in years:
            warnings.append('高新收入年度不在研发费用年度列表中，请复核')
        vals = [out.get('研发专项费用', ''), out.get('高新收入专项费用', ''), out.get('费用小写', '')]
        nums = []
        for v in vals:
            if v and re.fullmatch(r'[0-9,]+\.\d{2}', v):
                nums.append(Decimal(v.replace(',', '')))
            else:
                nums.append(None)
        if all(x is not None for x in nums):
            check(nums[0] + nums[1] == nums[2], '研发专项费用 + 高新收入专项费用 ≠ 费用总额')
        elif any(x is not None for x in nums):
            warnings.append('高企费用拆分金额未全部填写，请复核分项合计')
    elif tid == 'capital-verification-change':
        ds = [parse_cn_date(out.get(k, '')) for k in ('审验起始日', '审验截止日', '验资截止日')]
        if all(x == 'ymd' for x in ds):
            def to_date(v):
                m = re.fullmatch(r'\s*(20\d{2})年(\d{1,2})月(\d{1,2})日\s*', v)
                return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            a, b, c = (to_date(out[k]) for k in ('审验起始日', '审验截止日', '验资截止日'))
            check(a <= b, '审验起始日不能晚于审验截止日')
            check(b <= c, '审验截止日不能晚于验资截止日')
        check(out.get('增资或减资') in ('增资', '减资'), '增资或减资 须为 增资/减资')
    return out, blanks

def replace_paragraphs(root, values, unused):
    """按段落替换占位符；只改含 {{ 的段落。"""
    for p in root.iter(W + 'p'):
        ts = p.findall('.//' + W + 't')
        if not ts:
            continue
        text = ''.join(t.text or '' for t in ts)
        if '{{' not in text:
            continue
        def repl(m):
            key = m.group(1)
            if key not in values:
                raise ValueError('模板占位符缺少字段: ' + key)
            unused.discard(key)
            return values[key]
        new = re.sub(r'\{\{([^{}]+)\}\}', repl, text)
        ts[0].text = new
        ts[0].set('{http://www.w3.org/XML/1998/namespace}space', 'preserve')
        for t in ts[1:]:
            t.text = ''

def render_one(t, spec, outdir, pdf=False):
    warnings = []
    values, blanks = validate_and_prepare(t, spec.get('fields', {}), warnings)
    src = ROOT / t['file']
    check(verify_template(t), '模板指纹异常（可能被改动）: ' + t['file'])
    fname = spec.get('文件名') or (t.get('output_prefix', t['id']) + '_待复核.docx')
    check(isinstance(fname, str) and fname.endswith('.docx') and not re.search(r'[\\/:*?"<>|]', fname), '文件名非法（须为不含路径的 .docx）')
    outpath = outdir / fname
    check(not outpath.exists(), '输出文件已存在: ' + fname)
    unused = {f['name'] for f in t['fields']}
    with ZipFile(src) as z:
        infos = z.infolist()
        # find xml parts needing processing
        with ZipFile(outpath, 'w', ZIP_DEFLATED) as out:
            for item in infos:
                b = z.read(item.filename)
                nm = item.filename
                if nm in ('word/document.xml',) or re.fullmatch(r'word/(header|footer)\d*\.xml', nm):
                    root = E.fromstring(b)
                    replace_paragraphs(root, values, unused)
                    b = xml_bytes(root)
                elif nm == 'docProps/core.xml':
                    props = E.fromstring(b)
                    for el in props:
                        ln = E.QName(el).localname
                        if ln in ('creator', 'lastModifiedBy'):
                            el.text = 'audit-workmode'
                        elif ln == 'title':
                            el.text = t['title']
                    b = xml_bytes(props)
                out.writestr(item, b)
    # final check on document text
    with ZipFile(outpath) as z:
        check(z.testzip() is None, '输出 docx 结构异常')
        txt = ''
        for nm in z.namelist():
            if nm == 'word/document.xml' or re.fullmatch(r'word/(header|footer)\d*\.xml', nm):
                root = E.fromstring(z.read(nm))
                txt += ''.join(n.text or '' for n in root.iter(W + 't'))
        check('{{' not in txt and '}}' not in txt, '输出仍有未解析占位符')
        for bad in ('【甲方】', '【基准日】', '【审计收费】', '【审计收费】'):
            check(bad not in txt, '输出残留旧占位符: ' + bad)
    if pdf:
        exe = shutil.which('soffice.com') or shutil.which('soffice')
        if not exe:
            for cand in (r'C:\Program Files\LibreOffice\program\soffice.com', r'C:\Program Files (x86)\LibreOffice\program\soffice.com'):
                if os.path.exists(cand):
                    exe = cand; break
        check(exe, '未找到 LibreOffice，无法生成 PDF 预览')
        profile = (outdir / '.lo-profile').resolve().as_uri()
        r = subprocess.run([exe, '-env:UserInstallation=' + profile, '--headless', '--norestore', '--convert-to', 'pdf', '--outdir', str(outdir.resolve()), str(outpath.resolve())], capture_output=True, timeout=180)
        pdfp = outpath.with_suffix('.pdf')
        check(r.returncode == 0 and pdfp.is_file() and pdfp.read_bytes().startswith(b'%PDF-'), 'PDF 预览生成失败')
        # clean profile after conversion
        shutil.rmtree(outdir / '.lo-profile', ignore_errors=True)
    return {
        'template': t['id'], 'title': t['title'], 'status': t.get('status'),
        'file': str(outpath), 'pdf': str(outpath.with_suffix('.pdf')) if pdf else None,
        'sha256': sha256(outpath), 'template_sha256': t['sha256'],
        'blanks': blanks, 'warnings': warnings,
    }

def load_spec(path):
    data = json.loads(Path(path).read_text(encoding='utf-8-sig'))
    check(isinstance(data, dict), 'spec 须为 JSON 对象')
    return data

def do_render(spec_path, outdir, pdf=False):
    spec = load_spec(spec_path)
    manifest = load_manifest()
    outdir = Path(outdir)
    check(not outdir.exists(), '输出目录须不存在: ' + str(outdir))
    items = spec.get('items')
    if items is None:
        items = [spec]
    check(isinstance(items, list) and items, '没有要生成的项目')
    results = []
    with staging(outdir.parent) as tmp:
        base = tmp / 'out'
        base.mkdir()
        for it in items:
            tid = it.get('template')
            t = template_by_id(tid, manifest)
            merged = dict(spec.get('fields') or {})
            merged.update(it.get('fields') or {})
            sub = dict(it)
            sub['fields'] = merged
            res = render_one(t, sub, base, pdf=pdf)
            results.append(res)
        base.rename(outdir)
    for r in results:
        r['file'] = str(outdir / Path(r['file']).name)
        r['pdf'] = str(outdir / Path(r['pdf']).name) if r.get('pdf') else None
    return {'ok': True, 'output_dir': str(outdir), 'items': results}

def do_check(spec_path):
    spec = load_spec(spec_path)
    manifest = load_manifest()
    items = spec.get('items') or [spec]
    out = []
    ok = True
    for it in items:
        try:
            t = template_by_id(it.get('template'), manifest)
            check(verify_template(t), '模板指纹异常: ' + t['file'])
            merged = dict(spec.get('fields') or {})
            merged.update(it.get('fields') or {})
            warnings = []
            values, blanks = validate_and_prepare(t, merged, warnings)
            out.append({'template': t['id'], 'ok': True, 'status': t.get('status'), 'blanks': blanks, 'warnings': warnings, 'fields': values})
        except Exception as e:
            ok = False
            out.append({'template': it.get('template'), 'ok': False, 'error': str(e)})
    return {'ok': ok, 'items': out}

# ---------- classify helper ----------
RULES = [
    ('财务报表审计', ['财务报表审计', '年度财务报表', '年审', 'FSR', '审计报告', '资产负债表']),
    ('高企专审', ['高新技术企业认定', '研发费用结构明细表', '高新技术产品（服务）收入', '高企专审', '高新收入专审', 'RDS', 'HPS']),
    ('验资-变更验资', ['变更验资', '注册资本及实收资本', '增资', '减资', '变更登记']),
    ('验资-新设验资', ['新设验资', '设立登记', '首次出资', '分期出资']),
    ('税所-企业所得税汇算清缴', ['企业所得税年度纳税申报', '企业所得税汇算清缴', '汇算清缴', 'CIT']),
    ('税所-研发费用加计扣除', ['研发费用企业所得税税前加计扣除', '研发费用加计扣除', '加计扣除', 'R&D加计']),
    ('报价函', ['报价函', '投标报价', '询价', '报价单']),
    ('专项审计/专项审核', ['专项审计', '专项审核', '工作经费', '科技镇长团', '经费支出', '专项资金', '竣工决算', '清产核资', '离任审计', '经济责任审计', '内部控制审计', '绩效评价', '资产清查', '尽职调查', '财务尽调']),
    ('司法鉴定', ['司法鉴定', '鉴定意见', '鉴定事项', '司法会计鉴定']),
]

def _read_text_sample(p, limit=4000):
    try:
        suf = p.suffix.lower()
        if suf in ('.md', '.txt', '.json', '.csv', '.jsonl'):
            return p.read_text(encoding='utf-8-sig', errors='ignore')[:limit]
        if suf == '.docx':
            from docx import Document
            d = Document(p)
            parts = [x.text for x in d.paragraphs[:120]]
            for t in d.tables[:3]:
                for r in t.rows[:8]:
                    parts.append(' | '.join(c.text for c in r.cells))
            return '\n'.join(parts)[:limit]
    except Exception:
        return ''
    return ''

def do_classify(path):
    p = Path(path)
    check(p.exists(), '路径不存在: ' + str(path))
    files = []
    if p.is_file():
        files = [p]
    else:
        for dp, dn, fn in os.walk(p):
            dn[:] = [d for d in dn if not d.startswith('.') and d not in ('node_modules', '__pycache__')]
            for f in fn:
                fp = Path(dp) / f
                if '空白' in fp.name or fp.name.startswith('~$') or fp.name.startswith('.'):
                    continue
                if fp.suffix.lower() in ('.md', '.txt', '.json', '.csv', '.jsonl', '.docx', '.doc', '.pdf', '.xlsx'):
                    files.append(fp)
                    if len(files) >= 300:
                        break
            if len(files) >= 300:
                break
    hits = {name: {'score': 0, 'evidence': []} for name, _ in RULES}
    texts = []
    for fp in files:
        nm = fp.name
        txt = _read_text_sample(fp)
        for rname, kws in RULES:
            for kw in kws:
                if kw.lower() in nm.lower():
                    hits[rname]['score'] += 3
                    hits[rname]['evidence'].append({'file': str(fp), 'where': 'filename', 'term': kw})
                if kw.lower() in txt.lower():
                    hits[rname]['score'] += 1
                    if len(hits[rname]['evidence']) < 6:
                        idx = txt.lower().find(kw.lower())
                        hits[rname]['evidence'].append({'file': str(fp), 'where': 'content', 'term': kw, 'snippet': txt[max(0, idx-30):idx+len(kw)+40].replace('\n', ' ')})
    # project folder name carries strong signal
    if p.is_dir():
        nm = p.name
        for rname, kws in RULES:
            for kw in kws:
                if kw in nm:
                    hits[rname]['score'] += 5
                    hits[rname]['evidence'].insert(0, {'file': str(p), 'where': 'folder', 'term': kw})
    cands = [{'business_type': k, **v} for k, v in hits.items() if v['score'] > 0]
    cands.sort(key=lambda x: -x['score'])
    return {'path': str(p), 'files_scanned': len(files), 'candidates': cands[:8]}

def main(argv=None):
    ap = argparse.ArgumentParser(description='项目承揽（业务约定书/报价函）工具')
    sub = ap.add_subparsers(dest='cmd', required=True)
    sub.add_parser('list', help='列出模板')
    p = sub.add_parser('fields', help='查看模板字段'); p.add_argument('template')
    p = sub.add_parser('check', help='校验 spec.json'); p.add_argument('spec', type=Path)
    p = sub.add_parser('render', help='渲染草稿'); p.add_argument('spec', type=Path); p.add_argument('outdir', type=Path); p.add_argument('--pdf', action='store_true')
    p = sub.add_parser('classify', help='只读扫描目录/文件，按关键词给出业务类型候选'); p.add_argument('path', type=Path)
    a = ap.parse_args(argv)
    if a.cmd == 'list':
        m = load_manifest()
        rows = [{'id': t['id'], 'title': t['title'], 'business_type': t['business_type'], 'entity': t['entity'], 'status': t.get('status'), 'fields': len(t['fields'])} for t in m['templates']]
        v = rows
    elif a.cmd == 'fields':
        t = template_by_id(a.template)
        v = {k: t.get(k) for k in ('id', 'title', 'business_type', 'entity', 'status', 'source')}
        v['fields'] = t['fields']
    elif a.cmd == 'check':
        v = do_check(a.spec)
        print(json.dumps(v, ensure_ascii=False, indent=2)); sys.exit(0 if v['ok'] else 1)
    elif a.cmd == 'render':
        v = do_render(a.spec, a.outdir, a.pdf)
    elif a.cmd == 'classify':
        v = do_classify(a.path)
    print(json.dumps(v, ensure_ascii=False, indent=2))

if __name__ == '__main__':
    main()
