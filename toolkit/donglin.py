"""东林母版项目副本、派工检查。仅处理冻结版本。"""
import csv, json, re, hashlib, argparse, datetime, os, tempfile
from contextlib import contextmanager
from uuid import uuid4
from pathlib import Path
from zipfile import ZipFile
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape
from workpaper_check import manifest, compare
import layout
from policy_checks import POLICIES,scope,inspect_project
ROOT=Path(__file__).resolve().parents[1]/'clients/donglin'
if not (ROOT/'masters').exists():ROOT=Path(__file__).resolve().parents[1]/'templates/donglin'
REC=ROOT/'record'
def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def masters(policy=None):
    items=json.loads((REC/'结构与哈希.json').read_text('utf8'))
    if policy:
        if policy not in POLICIES:raise ValueError('未知制度')
        folder=ROOT/'masters'/policy
        meta=json.loads((folder/'version.json').read_text('utf8'))
        p=folder/meta['file']
        aux=folder.parent/'common'/items[1]['file']
        if meta['policy']!=policy or digest(p)!=meta['hash'] or digest(aux)!=items[1]['after']:raise ValueError('独立母版指纹异常')
        yield p
        yield aux
        return
    if not (ROOT/'final').exists():raise ValueError('分发版须选择 CAS、EAS 或 SCAS')
    for item in items:
        p=ROOT/'final'/item['file']
        if digest(p)!=item['after']:raise ValueError('冻结母版已变更')
        yield p
def rules(keys,policy=None):
    with (REC/'逐表检查.csv').open(encoding='utf-8-sig',newline='') as f:
        rows={r[0]+'/'+r[1]:r for r in list(csv.reader(f))[1:]}
    if not keys or len(keys)!=len(set(keys)):raise ValueError('缺少或重复工作表')
    result=[]
    for k in keys:
        if k not in rows:raise ValueError('未登记工作表 '+k)
        r=rows[k]
        item=dict(sheet=k,check=r[-1],pending=r[7],blocked=' '.join(filter(None,r[4:6])))
        if policy:
            t=k.split('/',1)[1]
            item.update(scope(policy,t))
            if policy=='SCAS' and t=='A6':
                item['check']='核对 G14 与 Z9.1 F16，C14 与 Z9.2 E16。第12行准备出现余额即暂停，追查实际坏账损失及冲销证据。'
            if policy=='SCAS' and t=='ZK3.3':
                item['check']='打印 AA1:AD30。核 AD 上年数、AC24 利息和 AC25 分红。原底表其他投资、筹资、汇率项目逐笔复核。'
            if t in ('A7','B11','ZK3.2'):
                item['blocked']=''
                item['check']={'A7':'B21:F25 依据错报记录手填原因、项目、明细及借贷额。核对 Z6.1，D16 仅取明细。','B11':'B19:F24 依据错报记录手填。核对 Z6.1，76至78行与79行不可重复。','ZK3.2':'按本版取净利润，对本期和上期试算表。Q24 为空隔行，不作取数。'}[t]
                if t!='ZK3.2':item['pending']+=' '+('B21' if t=='A7' else 'B19')
            if item['status'].startswith('先复核'):item['blocked']+=item['status']
        result.append(item)
    return result
def serial(d):return (d-datetime.date(1899,12,30)).days
def patch(src,dst,aux,company,start,end,firm):
    tabs=manifest(src)[0]
    parts={v:k for k,v in tabs.items()}
    log={}
    with ZipFile(src) as z,ZipFile(dst,'x') as out:
        strings=[''.join(i.itertext()) for i in ET.fromstring(z.read('xl/sharedStrings.xml'))]
        def val(c):
            v=c.findtext('{*}v') or ''
            return strings[int(v)] if c.get('t')=='s' else v
        ref={c.get('r'):val(c) for c in ET.fromstring(z.read(tabs['函证生成' if aux else 'Z0'])).iterfind('.//{*}c')}
        names=set() if aux else {ref.get(k) for k in ['H1','H3','D11','F13']}
        dates=set() if aux else {ref.get(k) for k in ['H2','H4','H13']}
        names.discard(None);names.discard('');dates.discard(None);dates.discard('')
        manual={'Z0':dict.fromkeys('F7 B9 C11 D11 E11 H11 A13 B13 C13 F13 A15'.split()),
                '首页':dict.fromkeys('F17 H21'.split()),
                '函证生成':dict.fromkeys('J5 J6 J7 J8 J9 J10'.split())}
        manual['Z0'].update(F9=company,F11=serial(start),G11=serial(end))
        manual['函证生成'].update(J2=firm,J3=company,J4=serial(end))
        for it in z.infolist():
            b=z.read(it.filename)
            t=parts.get(it.filename)
            if t:
                changes={}
                for c in ET.fromstring(b).iterfind('.//{*}c'):
                    a=c.get('r');f=c.find('{*}f');v=val(c)
                    if not v and f is None:continue
                    if a in manual.get(t,{}):
                        if f is not None:raise ValueError(t+a+' 预期为输入格')
                        changes[a]=manual[t][a]
                    elif f is not None:
                        if t=='Z0' and a in ('D13','H13'):
                            changes[a]=None
                        elif (aux and t in ('银行函证','往来函证')) or v in names|dates or any(i in v for i in ('江苏ABC有限公司','项目基准日：2025-12-31','XYZ有限公司')) or (t=='Z0' and a in ('B8','I13')) or (t=='首页' and a in ('F9','H9')):
                            changes[a]=('cache',)
                    elif not aux:
                        if v in names or v in dates:changes[a]=None
                        elif v in ('被审计单位：江苏ABC有限公司','被审计单位：〔项目名称〕'):changes[a]='被审计单位：'+company
                        elif v=='项目基准日：2025-12-31':changes[a]='项目基准日：'+end.isoformat()
                        elif v=='江苏ABC有限公司':changes[a]=company
                if changes:
                    used=set()
                    def sub(m):
                        k=m[1].decode()
                        if k not in changes:return m[0]
                        used.add(k);v=changes[k];raw=m[0]
                        if isinstance(v,tuple) and v[0]=='cache':
                            return re.sub(rb'<v(?:/>|>.*?</v>)',b'',raw,flags=re.S)
                        head=re.sub(rb' t="[^"]+"',b'',raw.split(b'>',1)[0])
                        if v is None:return head+b'/>'
                        if isinstance(v,int):return head+f'><v>{v}</v></c>'.encode()
                        return head+b' t="inlineStr"><is><t>'+escape(v).encode()+b'</t></is></c>'
                    b=re.sub(rb'<c r="([A-Z]+[0-9]+)"[^>]*?(?:/>|>.*?</c>)',sub,b,flags=re.S)
                    if used!=changes.keys():raise ValueError(t+' 未能定位全部目标')
                    ET.fromstring(b);log[t]=sorted(used)
            elif it.filename=='xl/workbook.xml':
                b=re.sub(rb'<calcPr\b[^>]*',lambda m:re.sub(rb' (?:fullCalcOnLoad|forceFullCalc)="[^"]*"',b'',m[0].rstrip(b'/'))+b' fullCalcOnLoad="1" forceFullCalc="1"'+(b'/' if m[0].endswith(b'/') else b''),b)
                ET.fromstring(b)
            out.writestr(it,b)
    with ZipFile(dst) as new,ZipFile(src) as old:
        if new.testzip() or old.namelist()!=new.namelist():raise ValueError('结构异常')
    return log
@contextmanager
def staging(parent):
    # Inherit the destination ACL on Windows. TemporaryDirectory(0700)
    # otherwise leaves renamed outputs accessible only to the creator.
    import shutil
    tmp=parent/('.building-'+uuid4().hex)
    tmp.mkdir()
    try:yield tmp
    finally:
        if tmp.exists():shutil.rmtree(tmp)
def initialize(a):
    if a.dest.exists() or a.start>a.end or a.start.year<1901:raise ValueError('必须使用新目录和有效起止日期')
    for v in (a.company,a.firm):
        if not v.strip() or re.search(r'[\x00-\x1f]',v):raise ValueError('单位名无效')
    result=dict(company=a.company,start=str(a.start),end=str(a.end),policy=a.policy,edition='independent',books=[])
    a.dest.parent.mkdir(parents=True,exist_ok=True)
    with staging(a.dest.parent) as tmp:
        folder=Path(tmp)/'new';folder.mkdir()
        layout.setup(folder,a)
        for i,p in enumerate(masters(a.policy)):
            dst=folder/layout.WORK/layout.DIRS[1]/layout.BOOKS[i]
            log=patch(p,dst,i,a.company,a.start,a.end,a.firm)
            result['books'].append(dict(file=dst.name,source=digest(p),created=digest(dst),cells=log))
        layout.dashboard(folder,True)
        (folder/layout.CO/'初始化.json').write_text(json.dumps(result,ensure_ascii=False,indent=1),'utf8')
        if a.dest.exists():raise FileExistsError(a.dest)
        folder.rename(a.dest)
    print('已建副本。须在项目副本重算并核实委托方、报告期间、制度适用性及签署栏。')
def main():
    p=argparse.ArgumentParser()
    sub=p.add_subparsers(dest='action',required=True)
    q=sub.add_parser('init');q.add_argument('dest',type=Path);q.add_argument('--project-id')
    for k in ['company','firm']:q.add_argument('--'+k,required=True)
    for k in ['start','end']:q.add_argument('--'+k,type=datetime.date.fromisoformat,required=True)
    q.add_argument('--policy',choices=['CAS','EAS','SCAS'],required=True)
    q=sub.add_parser('check');q.add_argument('sheets',nargs='+');q.add_argument('--project',type=Path)
    q.add_argument('--policy',choices=POLICIES)
    q=sub.add_parser('balance');q.add_argument('project',type=Path);q.add_argument('--out',type=Path)
    a=p.parse_args()
    if a.action=='init':return initialize(a)
    if a.action=='balance':
        result=inspect_project(a.project)
        body=json.dumps(result,ensure_ascii=False,indent=2)
        if a.out:
            with a.out.open('x',encoding='utf8') as f:f.write(body)
        else:print(body)
        if result['review']:raise SystemExit(2)
        return
    policy=a.policy
    if a.project:
        info=json.loads(layout.locate(a.project)[0].read_text('utf8'))
        if policy and policy!=info['policy']:raise ValueError('制度不一致')
        policy=info['policy'] if info.get('edition') else None
    items=rules(a.sheets,policy)
    if a.project:
        files=list(masters(policy))
        info=json.loads(layout.locate(a.project)[0].read_text('utf8'))
        for r in items:
            kind,t=r['sheet'].split('/',1);i='主辅'.index(kind);src=files[i]
            if info['books'][i]['source']!=digest(src):raise ValueError('母版版本不符')
            dest=layout.book(a.project,info,i,src)
            diff=compare(src,dest,t)
            if t=='Z0':
                with ZipFile(dest) as z:
                    root=ET.fromstring(z.read(manifest(dest)[0][t]))
                    for k in ('D13','H13'):
                        if k in diff['removed'] and root.find(f'.//{{*}}c[@r="{k}"]') is not None:
                            diff['removed'].remove(k)
                        else:r['blocked']+=' 复核日期必须按实际手填 '+k
            r['review']={k:v for k,v in diff.items() if v and k in ('added','removed','changed','errors','broken')}
            r['blank_cache_count']=len(diff['uncached'])
    print(json.dumps(items,ensure_ascii=False,indent=1))
    if any(r['blocked'] or r.get('review') for r in items):raise SystemExit(2)
if __name__=='__main__':main()
