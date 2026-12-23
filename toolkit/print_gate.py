"""Gate the local A4 compiler before assembly, independently of its exit code."""
import argparse,json,hashlib,re
from pathlib import Path
import fitz

def check(base, names, standalone=False):
    base=Path(base)
    meta=json.loads((base/'items_v3.json').read_text(encoding='utf8'))
    stats={} if standalone else {s['code']:s for s in json.loads((base/'compile_stats.json').read_text(encoding='utf8'))}
    report=[]
    for name in names:
        sources=[r for r in meta if r['name']==name and r['state']!='skipped']
        if len(sources)!=1:raise ValueError('试印工作表缺失或重复 '+name)
        key=sources[0]['code']
        if not re.fullmatch('s[0-9]+',key):raise ValueError('未知的编译代号')
        aux=base/'pdf_aux'
        pdf=(aux if standalone else base/'pdf')/(key+'.pdf')
        log=aux/(key+'.log')
        source=base.parent/'out_stage_v3/sheets'/(key+'.tex')
        wrapper=base/'wrappers'/(key+'.tex')
        failures=[]
        if not standalone and stats.get(key,{}).get('rc')!=0:failures.append('子表编译失败')
        stamp=max(source.stat().st_mtime,wrapper.stat().st_mtime)
        if min(log.stat().st_mtime,pdf.stat().st_mtime)<stamp:failures.append('过期产物')
        raw=log.read_text(encoding='utf8',errors='replace')
        if 'Missing character:' in raw or 'Overfull' in raw or 'Output written on' not in raw:failures.append('缺字、溢出或日志不完整')
        with fitz.open(pdf) as file:
            pages=len(file)
            if pages==0:failures.append('无页面')
            if not standalone and stats.get(key,{}).get('pages')!=pages:failures.append('实际页数与记录不符')
            for n,page in enumerate(file,1):
                w,h=sorted([page.rect.width,page.rect.height])
                text=page.get_text()
                if abs(w-595)>2 or abs(h-842)>2:failures.append(f'第{n}页非A4')
                if not text.strip() or re.search('#####|#REF!|#VALUE!|#DIV/0!|�',text):failures.append(f'第{n}页空白或错误值')
        report.append(dict(sheet=name,pages=pages,issues=failures,sha256=hashlib.sha256(pdf.read_bytes()).hexdigest()))
    return report

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('build',type=Path)
    p.add_argument('sheets',nargs='+')
    p.add_argument('--standalone',action='store_true',help='独立重新编译的试样，仅核验 pdf_aux，不批准正式交付')
    args=p.parse_args()
    rows=check(args.build,args.sheets,args.standalone)
    print(json.dumps(dict(sample_only=args.standalone,results=rows),ensure_ascii=False))
    if any(r['issues'] for r in rows):raise SystemExit(2)
