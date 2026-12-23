"""比较独立母版。批改仅限同名同位、同公式、同标签的普通公式，输出独立候选包。"""
import argparse, json, re, hashlib
from xml.etree import ElementTree as E
from zipfile import ZipFile
from xml.sax.saxutils import escape
from pathlib import Path
from donglin import masters,staging,digest
from policy_checks import POLICIES
from workpaper_check import manifest,tab

def diff(dest):
    books={c:next(masters(c)) for c in POLICIES}
    tabs={c:manifest(p)[0] for c,p in books.items()}
    stats={}
    for c,p in books.items():
        with ZipFile(p) as z:
            for t,k in tabs[c].items():
                raw=z.read(k)
                row=stats.setdefault(t,{})
                row[c]=dict(xml=hashlib.sha256(raw).hexdigest(),formulas=raw.count(b'<f>')+raw.count(b'<f '))
    for t,r in stats.items():
        r['identical']=len(r)==3 and len({x['xml'] for x in r.values()})==1
    with dest.open('x',encoding='utf8') as f:json.dump(stats,f,ensure_ascii=False,indent=1)
    print('同名表总数',len(stats),'XML相同',sum(r['identical'] for r in stats.values()),'不代表会计政策相同')
def apply(plan,dest):
    if dest.exists() or not plan:raise ValueError('需要新目录和变更清单')
    with staging(dest.parent) as temp:
        d=temp/'changes';d.mkdir()
        changes=[];labels={}
        for policy in POLICIES:
            p=next(masters(policy));tabs=manifest(p)[0];dst=d/p.name
            with ZipFile(p) as z,ZipFile(dst,'x') as out:
                ss=[''.join(i.itertext()) for i in E.fromstring(z.read('xl/sharedStrings.xml'))]
                parts={}
                for r in plan:
                    t,a,old,new,label=[r[k] for k in ('sheet','cell','old','new','label')]
                    if not re.fullmatch('[ABCD][0-9]+(?:-\\d+)*',t) or not re.fullmatch('[A-Z]{1,3}[1-9][0-9]*',a):raise ValueError('限通用科目格')
                    if not old or not new or old==new or re.search(r'[\[\]!<>#:@|]|(?:WEBSERVICE|HYPERLINK|INDIRECT|RTD|DDE|CALL|EXEC)\s*\(',new,re.I) or new.startswith('='):raise ValueError('仅限本表普通公式')
                    k=tabs[t];b=parts.get(k,z.read(k)).decode()
                    root=E.fromstring(b)
                    title=root.find('.//{*}c[@r="A6"]')
                    if title is None or title.get('t')!='s' or ss[int(title.findtext('{*}v'))]!=label:raise ValueError(t+' 标题不符')
                    m=re.search(r'<c r="'+a+r'"[^>]*?(?:/>|>.*?</c>)',b,re.S)
                    if not m:raise ValueError(t+a)
                    c=E.fromstring(m[0]);f=c.find('f')
                    if f is None or f.text!=old or f.get('t') or c.get('t','n')!='n':raise ValueError(t+a+' 不是预期普通数值公式')
                    body=re.sub(r'(<f[^>]*>).*?</f>',lambda x:x[1]+escape(new)+'</f>',m[0],flags=re.S)
                    body=re.sub(r'<v>.*?</v>','',body)
                    parts[k]=(b[:m.start()]+body+b[m.end():]).encode()
                    E.fromstring(parts[k])
                for it in z.infolist():out.writestr(it,parts.get(it.filename,z.read(it.filename)))
            with ZipFile(dst) as z:
                if z.testzip():raise ValueError('候选校验失败')
            changes.append(dict(code=policy,before=digest(p),candidate=digest(dst)))
        (d/'待复核.json').write_text(json.dumps(dict(plan=plan,changes=changes),ensure_ascii=False,indent=2),'utf8')
        d.rename(dest)
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('out',type=Path);p.add_argument('--plan',type=Path);a=p.parse_args()
    if a.plan:apply(json.loads(a.plan.read_text('utf-8-sig')),a.out)
    else:diff(a.out)
