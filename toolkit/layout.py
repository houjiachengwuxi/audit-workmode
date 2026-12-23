"""Directory v1.0. Never infer migration from the company name."""
from pathlib import Path
import json,datetime,subprocess,tempfile,os,shutil,sys
WORK='4_项目承做'
CO='0_协同工作区'
DIRS='01_业务报告底稿 02_实质性底稿 03_抽凭及索引资料 04_银行询证函 05_往来询证函 06_沟通声明与资料交接 07_质量复核 08_打印与交付'.split()
BOOKS=['01_审计工作底稿.xlsx','02_辅助系统.xlsx','00_项目工作台.xlsx']
def read(p):return json.loads(p.read_text('utf-8-sig'))
def save(p,obj):p.write_text(json.dumps(obj,ensure_ascii=False,indent=2),'utf8')
def setup(root,a):
    key=a.project_id or a.dest.name
    year=str(a.start.year)
    period=f'{a.start}..{a.end}'
    for d in DIRS:(root/WORK/d).mkdir(parents=True)
    for d in ['1_盖章报告、约定书、审批单、底稿目录','2_电子账套','3_项目承揽','5_客户提供资料_原件勿改动','6_其他文件、参考资料','待办台账']:
        (root/d).mkdir()
    for d in ['0_交接','1_需求与范围','2_分析结论','3_记忆','4_工具','5_临时/runs','6_归档','7_文档处理/2_文档处理结果','7_文档处理/3_处理日志','7_文档处理/沟通索引','8_协作草稿']:
        (root/CO/d).mkdir(parents=True)
    for i,names in [(0,['LaTeX工作记录','历史版本']),(3,['01_制函','02_发函记录','03_回函原件','04_差异及替代程序']),(4,['01_制函','02_发函记录','03_回函原件','04_差异及替代程序']),(5,['原始记录'])]:
        for n in names:(root/WORK/DIRS[i]/n).mkdir()
    info=dict(layout='1.0',project_id=key,business_line='财务报表审计',period=period,policy=a.policy,company=a.company)
    save(root/'项目.json',info)
    save(root/'待办台账/todos.json',dict(schema='pine.todo-ledger@1',project_id=key,seq=0,todos=[]))
    save(root/CO/'3_记忆/scope.json',dict(project_key=key,business_line=info['business_line'],identity_file='项目.json',periods={year:dict(index='MEMORY.md',identity_period=period,work_folder=WORK)}))
    for name in ['3_记忆/MEMORY.md','AGENTS.md','INDEX.md','0_交接/HANDOFF.md']:
        (root/CO/name).write_text(f"# {key} · {period} · {a.policy}\n目录 v1.0。工作簿位于 {WORK}/{DIRS[1]}。客户原件只读，人工事项不得代办。\nhttps://lcnk1cczwgvp.feishu.cn/wiki/H47IwnQDJi0NcukuO6wcjlKdn1g\n",'utf8')
def verify(root,complete=True):
    root=root.resolve(strict=True)
    w=root/WORK
    if read(root/'项目.json').get('layout')!='1.0':raise ValueError('未登记 v1.0，停止写入')
    if w.resolve()!=w or {x.name for x in w.iterdir()}!=set(DIRS):raise ValueError('承做区目录冲突或有散件')
    for d in DIRS:
        f=w/d
        if not f.is_dir() or f.resolve()!=f:raise ValueError(d)
    for f in w.rglob('*'):
        if f.resolve()!=f or (f.name in BOOKS and f.parent!=w/DIRS[1]):raise ValueError(f'落点冲突 {f}')
    if any((root/n).exists() for n in BOOKS):raise ValueError('根目录重复工作簿')
    for n in BOOKS[:3 if complete else 2]:
        if not (w/DIRS[1]/n).is_file():raise ValueError('工作簿缺失 '+n)
    return w/DIRS[1]
def render_dashboard(template,dest,sections):
    from zipfile import ZipFile,ZIP_DEFLATED
    from xml.etree import ElementTree as ET
    ns='{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
    with ZipFile(template) as src,ZipFile(dest,'x',ZIP_DEFLATED) as dst:
        for n in src.namelist():
            b=src.read(n)
            if n in sections:
                sheet=ET.fromstring(b)
                data=sheet.find(ns+'sheetData')
                for row in list(data)[1:]:data.remove(row)
                for j,values in enumerate(sections[n],2):
                    row=ET.SubElement(data,ns+'row',r=str(j),ht='26',customHeight='1')
                    for col,value in zip('AB',values):
                        cell=ET.SubElement(row,ns+'c',r=col+str(j),t='inlineStr')
                        if col=='A':cell.set('s','4')
                        ET.SubElement(ET.SubElement(cell,ns+'is'),ns+'t').text=str(value)
                b=ET.tostring(sheet,encoding='UTF-8',xml_declaration=True)
            dst.writestr(n,b)

def dashboard(root,initial=False):
    folder=verify(root,not initial)
    target=folder/BOOKS[2]
    if any((folder/(p+target.name)).exists() for p in ('~$','.~')):raise ValueError('工作台使用中')
    m=read(root/'项目.json')
    ledger=read(root/'待办台账/todos.json')
    if ledger['project_id']!=m['project_id']:raise ValueError('台账不匹配')
    tasks=[[t['id'],t['status']+' · '+t['title']] for t in ledger['todos']]
    links=[[d,'..\\'+d+'\\'] for d in DIRS]+[[n,n] for n in BOOKS[:2]]
    from collections import Counter
    data=dict(meta=[['项目',m['company']],['编号',m['project_id']],['期间',m['period']],['制度',m['policy']],['刷新',datetime.datetime.now().isoformat(timespec='seconds')],['数据来源','待办台账快照，详见待办、进度和文件导航']],links=links,tasks=tasks or [['待办','暂无登记，不代表完成']],counts=list(map(list,Counter(t['status'] for t in ledger['todos']).items())) or [['状态','暂无登记']])
    from donglin import staging
    template=Path(__file__).resolve().parents[1]/'templates/donglin/00_项目工作台.xlsx'
    with staging(folder.parent.parent.parent) as tmp:
        base=Path(tmp)
        render_dashboard(template,base/'out.xlsx',{f'xl/worksheets/sheet{i}.xml':data[key] for i,key in [(1,'meta'),(2,'tasks'),(4,'counts')]})
        os.replace(base/'out.xlsx',target)
def locate(root):
    if (root/'初始化.json').is_file() and not (root/CO/'初始化.json').exists() and not (root/WORK/DIRS[1]/BOOKS[2]).exists():return root/'初始化.json',root
    if (root/WORK).exists() or (root/'项目.json').exists():
        folder=verify(root)
        return root/CO/'初始化.json',folder
    return root/'初始化.json',root
def book(root,info,i,src):
    f,folder=locate(root)
    expected=BOOKS[i] if folder!=root else src.name
    if info['books'][i]['file']!=expected:raise ValueError('文件名冲突')
    return folder/expected
def register(root,registry):
    root=root.resolve(strict=True)
    verify(root)
    m=read(root/'项目.json')
    if not m['project_id'].strip() or m['business_line']!='财务报表审计':raise ValueError('项目标识错误')
    record=dict(project_id=m['project_id'],root=str(root),business_line=m['business_line'],period=m['period'],client=m['company'],status='在建',layout='1.0')
    from audit_ops import scope
    scope(record)
    raw=registry.read_bytes()
    data=json.loads(raw.decode('utf-8-sig'))
    for old in data['projects']:
        if old['project_id'].casefold()==record['project_id'].casefold() or Path(old['root']).resolve()==root:raise ValueError('编号或目录已登记，不重复注册')
    data['projects'].append(record)
    from donglin import staging
    with staging(registry.parent) as d:
        f=Path(d)/'projects.json'
        save(f,data)
        if registry.read_bytes()!=raw:raise ValueError('登记表并发更新')
        with registry.with_name(registry.name+'.bak-'+datetime.datetime.now().strftime('%Y%m%d%H%M%S%f')).open('xb') as b:b.write(raw)
        os.replace(f,registry)
if __name__=='__main__':
    action,path=sys.argv[1:]
    root=Path(path)
    if action=='refresh':dashboard(root)
    elif action=='register':register(root,Path(__file__).resolve().parents[2]/'_toolkit/projects.json')
    elif action!='check':raise ValueError(action)
    print(verify(root))
