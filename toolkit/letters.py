"""按已核验的东林模板生成内部草稿。无 Office、无宏、无网络。"""
from pathlib import Path
from zipfile import ZipFile,ZIP_DEFLATED
from lxml import etree as E
from datetime import date
from decimal import Decimal
import argparse,json,re,copy,tempfile,hashlib
ROOT=Path(__file__).resolve().parents[1]/'clients/donglin/letters'
if not (ROOT/'sources.json').exists():ROOT=Path(__file__).resolve().parents[1]/'templates/donglin/letters'
KEYS='存款 借款 销户 委托贷款委托人 委托贷款借款人 对外担保 银行担保 银行承兑 已贴现 托收 信用证 外汇 托管 理财 其他 资金池'.split()
def check(ok,msg):
    if not ok:raise ValueError(msg)
def text(v):
    check(isinstance(v,str) and v.strip() and not re.search(r'[\x00-\x1f]|数据[1-5]',v),'字段须为非空文本')
    return v
def xml(t):return E.tostring(t,encoding='UTF-8',xml_declaration=True,standalone=True)
def wtext(nodes,value):
    check(len(nodes)>0,'模板缺文本节点')
    nodes[0].text=value
    nodes[0].set('{http://www.w3.org/XML/1998/namespace}space','preserve')
    for n in nodes[1:]:n.text=''
def bank(z,out,r,kind):
    t=E.fromstring(z.read('word/document.xml'))
    fields=[text(r[k]) for k in ('编号','银行','扣费账号','单位','年度')]
    check(re.fullmatch(r'20\d\d',fields[-1]),'仅支持自然年度')
    seen=set()
    for p in t.findall('.//{*}p'):
        nodes=p.findall('.//{*}t');s=''.join(i.text or '' for i in nodes)
        if s.strip().startswith('回函地址：'):
            wtext(nodes,'回函地址：'+text(r['地址'])+'  邮编：'+text(r['邮编']))
        elif s.strip().startswith(('函证联系人：','联系人：')):
            wtext(nodes,'联系人：'+text(r['联系人'])+'  电话：'+text(r['电话'])+'  传真：'+text(r['传真'])+('  邮箱：'+text(r['邮箱']) if kind==1 else ''))
        elif s.strip().startswith('邮编：') and kind==2:wtext(nodes,'电子邮箱：'+text(r['邮箱']))
        else:
            offsets=[];i=0
            for n in nodes:
                offsets.extend((n,j) for j in range(len(n.text or '')))
            for m in reversed(list(re.finditer('数据([1-5])',s))):
                idx=int(m[1]);seen.add(idx)
                for j in reversed(range(m.start(),m.end())):
                    n,k=offsets[j];n.text=n.text[:k]+(fields[idx-1] if j==m.start() else '')+n.text[k+1:]
    check(len(seen)==5,'模板字段不匹配')
    # 避免第14项与空白填列框分离，保留签章区及银行结论区。
    ns='{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
    body=t.find(ns+'body')
    for i,p in enumerate(list(body)):
        if any(x.get(ns+'type')=='page' for x in p.findall('.//{*}br')) and not ''.join(p.itertext()).strip() and kind==2:
            body.remove(p)
        elif (kind==2 or r.get('明细',{}).get('其他')!='无') and p.tag==ns+'p' and ''.join(p.itertext()).strip().startswith('14．其他'):
            prop=p.find(ns+'pPr')
            if prop is None:prop=E.Element(ns+'pPr');p.insert(0,prop)
            for x in prop.findall(ns+'pageBreakBefore'):prop.remove(x)
            prop.insert(0,E.Element(ns+'pageBreakBefore'))
    for row in body.findall(ns+'tbl')[14].findall(ns+'tr'):
        if kind==1 and r.get('明细',{}).get('其他')=='无':
            for ht in row.findall('.//{*}trHeight'):ht.getparent().remove(ht)
        prop=row.find(ns+'trPr')
        if prop is not None and prop.find(ns+'cantSplit') is None:E.SubElement(prop,ns+'cantSplit')
    if kind==1:
        tables=t.findall('.//{*}tbl')
        check(len(tables)==18 and set(r['明细'])==set(KEYS),'格式一必须逐项确认16个分表')
        for name,table in zip(KEYS,tables):
            row=table.findall('{*}tr')[-1];values=r['明细'][name]
            check(all(''.join(n.text or '' for n in c.findall('.//{*}t'))=='无' for c in row.findall('{*}tc')),name+' 模板变化')
            if values=='无':continue
            check(isinstance(values,list) and values,name+' 缺明细')
            for line in values:
                new=copy.deepcopy(row);cells=new.findall('{*}tc')
                check(isinstance(line,list) and len(line)==len(cells),name+' 列数错误')
                for c,v in zip(cells,line):wtext(c.findall('.//{*}t'),text(v))
                row.addprevious(new)
            table.remove(row)
    else:check('明细' not in r,'格式二不接受预填明细')
    for item in z.infolist():
        b=xml(t) if item.filename=='word/document.xml' else z.read(item.filename)
        if item.filename=='docProps/core.xml':
            props=E.fromstring(b)
            for el in props:
                if E.QName(el).localname in ('creator','lastModifiedBy'):el.text=''
            b=xml(props)
        if item.filename.endswith('.rels'):
            rel=E.fromstring(b)
            for el in rel:
                if el.get('Target','').lower().startswith('mailto:'):el.set('Target','mailto:'+text(r['邮箱']))
            b=xml(rel)
        out.writestr(item,b)
def party(z,out,r):
    portable='xl/worksheets/sheet2.xml' not in z.namelist()
    t=E.fromstring(z.read('xl/worksheets/sheet1.xml' if portable else 'xl/worksheets/sheet2.xml'))
    ss=[] if portable else [''.join(i.itertext()) for i in E.fromstring(z.read('xl/sharedStrings.xml'))]
    ns='{'+E.QName(t).namespace+'}'
    d=date.fromisoformat(r['截止日']);issued=date.fromisoformat(r['发函日'])
    check(issued>=d,'发函日早于截止日')
    vals={'D3':text(r['对方'])+'：','G3':'编号：'+text(r['编号']),'D6':'回函地址：'+text(r['地址']),'G6':'联系人：'+text(r['联系人']),'D7':'电话：'+text(r['电话']),'G7':'邮编：'+text(r['邮编']),'D8':'1、至截止日期，本公司与贵公司在本年度期间的已开票往来账项列示如下：','D11':d.isoformat(),'G11':text(r['备注']),'D14':text(r['其他事项']),'D18':text(r['单位'])+'（公章）','D19':issued.strftime('%Y年%m月%d日')}
    for k,name in [('E11','贵公司欠'),('F11','欠贵公司')]:
        v=text(r[name]);check(re.fullmatch(r'\d{1,12}(\.\d{1,2})?',v),'金额须为非负数字，最多两位小数')
        vals[k]=Decimal(v)
    for row in t.findall('.//{*}row'):
        for c in list(row.findall('{*}c')):
            a=c.get('r')
            if not re.fullmatch('[D-G][0-9]+',a) or int(a[1:])>27:row.remove(c);continue
            v=ss[int(c.findtext(ns+'v'))] if c.get('t')=='s' else None
            if portable and c.get('t')=='inlineStr':v=''.join(c.itertext())
            if a=='D5':v=v.replace('〔截止日〕' if portable else '2024年12月31日',d.strftime('%Y年%m月%d日'))
            v=vals.pop(a,v)
            if v is None:continue
            for child in list(c):c.remove(child)
            if isinstance(v,Decimal):c.set('t','n');E.SubElement(c,ns+'v').text=str(v)
            else:c.set('t','inlineStr');E.SubElement(E.SubElement(c,ns+'is'),ns+'t').text=v
    check(not vals and not t.findall('.//{*}f'),'有未处理的数据或公式')
    merges=t.find(ns+'mergeCells')
    for child in list(merges):
        if child.get('ref').startswith('C') or int(re.findall(r'\d+',child.get('ref'))[-1])>27:merges.remove(child)
    merges.set('count',str(len(merges)))
    for col in t.findall('.//{*}col'):
        if int(col.get('max'))<=3:col.set('hidden','1')
    t.find(ns+'pageSetup').set('fitToHeight','1')
    t.find(ns+'pageSetup').set('fitToWidth','1')
    t.find(ns+'dimension').set('ref','D1:G27')
    for el in t.findall('.//{*}sheetView'):el.set('workbookViewId','0')
    off='http://schemas.openxmlformats.org/officeDocument/2006/relationships'
    pkg='http://schemas.openxmlformats.org/package/2006/relationships'
    main='http://schemas.openxmlformats.org/spreadsheetml/2006/main'
    out.writestr('_rels/.rels',f'<Relationships xmlns="{pkg}"><Relationship Id="rId1" Type="{off}/officeDocument" Target="xl/workbook.xml"/></Relationships>')
    out.writestr('xl/workbook.xml',f'<workbook xmlns="{main}" xmlns:r="{off}"><bookViews><workbookView/></bookViews><sheets><sheet name="往来函" sheetId="1" r:id="rId1"/></sheets><definedNames><definedName name="_xlnm.Print_Area" localSheetId="0">往来函!$D$1:$G$27</definedName></definedNames></workbook>')
    rels=[('worksheet','worksheets/sheet1.xml'),('styles','styles.xml'),('theme','theme/theme1.xml')]
    out.writestr('xl/_rels/workbook.xml.rels',f'<Relationships xmlns="{pkg}">'+''.join(f'<Relationship Id="rId{i}" Type="{off}/{k}" Target="{p}"/>' for i,(k,p) in enumerate(rels,1))+'</Relationships>')
    ct=E.fromstring(z.read('[Content_Types].xml'))
    for it in list(ct):
        path=it.get('PartName','')
        if path=='/xl/workbook.xml':it.set('ContentType','application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml')
        elif path not in ['/xl/'+p for k,p in rels] and it.get('Extension') not in ('rels','xml'):ct.remove(it)
    out.writestr('[Content_Types].xml',xml(ct))
    out.writestr('xl/worksheets/sheet1.xml',xml(t))
    for _,p in rels[1:]:out.writestr('xl/'+p,z.read('xl/'+p))
def generate(rows,dest,pdf=False):
    check(isinstance(rows,list) and rows and not dest.exists(),'请输入非空列表，目标目录须不存在')
    ids=set();hashes=json.loads((ROOT/'sources.json').read_text('utf8'))
    from donglin import staging
    with staging(dest.parent) as tmp:
        base=Path(tmp)/'草稿';base.mkdir()
        for r in rows:
            kind=['往来','格式一','格式二'].index(r['类型']);id=text(r['编号'])
            check(re.fullmatch(r'[\w-]{1,60}',id) and id.casefold() not in ids,'编号非法或重复')
            ids.add(id.casefold())
            src=next(ROOT.glob('1.'+str(kind)+'_*/*.docx' if kind else ('*.xlsx' if '往来询证函.xlsx' in hashes else '*.xlsm')))
            check(hashlib.sha256(src.read_bytes()).hexdigest()==hashes[src.relative_to(ROOT).as_posix()],'模板已变更')
            path=base/('待复核-'+id+('.docx' if kind else '.xlsx'))
            with ZipFile(src) as z,ZipFile(path,'x',compression=ZIP_DEFLATED) as out:
                if kind:bank(z,out,r,kind)
                else:party(z,out,r)
            with ZipFile(path) as z:
                check(z.testzip() is None and not any('vba' in k.lower() for k in z.namelist()),'输出异常')
                for k in z.namelist():
                    if k.endswith(('.xml','.rels')):E.fromstring(z.read(k))
        if pdf:
            import subprocess,shutil
            exe=shutil.which('soffice.com') or shutil.which('soffice') or 'C:/Program Files/LibreOffice/program/soffice.com'
            profile=(Path(tmp)/'office').resolve().as_uri()
            for file in list(base.iterdir()):
                subprocess.run([exe,'-env:UserInstallation='+profile,'--headless','--norestore','--convert-to','pdf','--outdir',str(base.resolve()),str(file.resolve())],check=True,timeout=120)
                check(file.with_suffix('.pdf').read_bytes().startswith(b'%PDF-'),'预览未生成')
        base.rename(dest)
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('spec',type=Path);p.add_argument('output',type=Path)
    p.add_argument('--pdf',action='store_true')
    a=p.parse_args()
    rows=json.loads(a.spec.read_text('utf-8-sig'))
    from layout import WORK,DIRS,verify
    for ancestor in a.output.absolute().parents:
        if (ancestor/'项目.json').is_file():
            from layout import read
            if read(ancestor/'项目.json').get('layout'):
                verify(ancestor)
                expected={ancestor/WORK/DIRS[4 if r['类型']=='往来' else 3]/'01_制函' for r in rows}
                if expected!={a.output.absolute().parent}:raise ValueError('须分银行、往来两批，输出到对应01_制函下新批次')
            break
    generate(rows,a.output,a.pdf)


