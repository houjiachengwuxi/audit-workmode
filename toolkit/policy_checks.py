"""制度化取数复核。仅使用已保存结果，遇到缺失不推定为零。"""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
import json,re
from zipfile import ZipFile
from xml.etree import ElementTree as ET
from workpaper_check import manifest

POLICIES={
'CAS':('BC','EF',46,'CD',29,'J','I','一般非金融企业。复核金融工具分类、预期信用损失、合同资产负债、租赁及权益变动。'),
'EAS':('PQ','ST',46,'PQ',25,'K','J','核实执行制度依据。核对短期投资、应收及坏账、待摊预提、利润分配，禁止同时套用企业会计准则。'),
'SCAS':(('AE','AF'),('AH','AI'),37,('AC','AD'),37,'L','K','先核主体资格。按成本和实际损失检查，不计提减值准备。单独检查现金流量表与附注。')}
REVIEW={'CAS':{'A2','A15','A16','B2'},'EAS':{'A7','A11','A28','B8','B17','D10'},'SCAS':{'A7','A11','A23','A28','A33','B8','B17','B21','D10','ZK3.4','ZK3.5'}}
def scope(code,t):
    main=t.split('-')[0]
    tip=POLICIES[code][-1]
    group=next((g for g,ts in {
        '往来':'A5 A6 A7 A8 A9 B5 B6 B7 B11','存货':'A10','长期资产':'A23 A24 A25 A28 A29 B17',
        '收入':'D1 D2 A11 B8','税':'A33 B21 D17','列报':'ZK3.1 ZK3.2 ZK3.3 ZK3.4 ZK3.5 ZK4'
    }.items() if main in ts.split()),None)
    tips={
    'CAS':['按金融资产分类复核信用风险和预期信用损失；预付项目先判断性质。','复核可变现净值、跌价准备及转回上限。','核对使用权资产与租赁负债；检查减值迹象及后续摊折。','核对履约义务、控制权转移、合同余额及截止。','检查暂时性差异、递延税项及可实现性。','核实执行版本和行业范围，权益变动接上期，附注对表。'],
    'EAS':['核对坏账政策、可收回性、账龄和核销依据。','核对成本与可变现净值、跌价准备和转销。','区分融资与经营租赁，核对原值、折旧及减值准备。','核查风险报酬转移、劳务进度和预收款项。','核对所得税核算方法与递延税款，不直接套用准则表式。','核对利润分配、待摊和预提、短期投资及对应附表。'],
    'SCAS':['逐项取得实际坏账损失证据；不将准备计提作为损失。','检查实际盘亏、毁损、处置凭据和成本结转。','核对成本、折旧、处置和实际损失，排查误套减值模型。','按业务类型核实发货、收款权利和收入时点，检查预收款。','核对应纳税所得额、当期所得税及误列递延税项。','现金流量表上年数按上期核实；附注查实际损失和担保事项。']}
    if group:tip+=tips[code][['往来','存货','长期资产','收入','税','列报'].index(group)]
    caution=main in REVIEW[code] or (code!='CAS' and main in ('D11','D12')) or (code=='SCAS' and main=='D13')
    return dict(policy=code,rule=tip,status='先复核制度适用及重分类，不直接套用' if caution else '按实际业务选择程序')
def readbook(path,tabs):
    parts=manifest(path)[0];data={}
    with ZipFile(path) as z:
        ss=[''.join(i.itertext())for i in ET.fromstring(z.read('xl/sharedStrings.xml'))]
        for t in tabs:
            v=data[t]={}
            for c in ET.fromstring(z.read(parts[t])).iterfind('.//{*}c'):
                raw=c.findtext('{*}v') or '';kind=c.get('t','n')
                if kind=='s':raw=ss[int(raw)]
                elif kind=='inlineStr':raw=''.join(c.itertext())
                elif kind=='n' and raw:raw=Decimal(raw)
                elif kind=='e':raw='错误'+raw
                if raw!='' or c.find('{*}f') is not None:v[c.get('r')]=raw
    return data
TABS='Z9.1 Z9.2 Z6.1 Z6.2 ZK3.1 ZK3.2 A1 A6 A7 B11 A8 B1 B5 B6 A19 D1 Z0 Z1'.split()+['D'+str(i) for i in range(2,18)]
def calculate(code,data):
    left,right,total,profit,net,cur,prior,_=POLICIES[code]
    rows=[]
    def val(k):
        t,a=k.split('!')
        n=data[t].get(a)
        if not isinstance(n,Decimal) or not n.is_finite():raise ValueError(k)
        return n
    def eq(label,actual,*terms):
        r=dict(test=label,cell=actual,source=list(terms))
        try:
            got=val(actual)
            want=sum((-1 if k.startswith('-') else 1)*val(k.lstrip('-'))for k in terms)
            delta=(got-want).quantize(Decimal('.01'),rounding=ROUND_HALF_UP)
            r.update(actual=str(got),expected=str(want),delta=str(delta),status='差异' if delta else '相符')
        except ValueError as e:r.update(status='缺数或未重算',missing=str(e))
        rows.append(r)
    for i,(tb,col,mapping) in enumerate([('Z9.1','F',cur),('Z9.2','E',prior)]):
        prefix=tb+'!'+col;bs='ZK3.1!'
        eq('报表平衡',bs+left[i]+str(total),bs+right[i]+str(total))
        eq('资产对试算表',bs+left[i]+str(total),prefix+'68')
        eq('负债权益对试算表',bs+right[i]+str(total),prefix+'111')
        eq('净利润对试算表','ZK3.2!'+profit[i]+str(net),prefix+'131')
        eq('资产构成',prefix+'68',prefix+'29',prefix+'67')
        eq('负债权益构成',prefix+'111',prefix+'98',prefix+'110')
        eq('应收账款净额',prefix+'16',prefix+'14','-'+prefix+'15')
        eq('存货净额',prefix+'24',prefix+'22','-'+prefix+'23')
        adj='Z6.'+str(i+1)+'!'
        eq('调整借贷平衡',adj+'E133',adj+'F133')
        if code=='SCAS':
            for j in [15,20,23,37,44,49,60,65,95,123,124]:
                eq('小企业减值或递延税项复核',prefix+str(j))
        for j in range(9,132):
            tag=data[tb].get(mapping+str(j))
            if tag=='不应涉及' and j not in (14,19,22,36,46,47,48,57,58,59):
                v=data[tb].get(col+str(j))
                if v not in (Decimal(0),None,''):eq('映射标为不应涉及，核实净额或重分类',prefix+str(j))
    for f,j in [('A1!G14',9),('A6!G14',16),('A8!G17',18),('B1!G14',70),('B5!G14',74),('B6!G19',75),('D1!E23',112)]:
        eq('审定表对试算表',f,'Z9.1!F'+str(j))
    for t,j,sign in [('A6',14,1),('A19',23,1),('B1',14,-1),('B5',14,-1)]:
        k=t+'!';eq('调整方向',k+'G'+str(j),k+'D'+str(j),k+'E'+str(j) if sign==1 else k+'F'+str(j),'-'+k+('F' if sign==1 else 'E')+str(j))
    for a,b in [('C44','D38'),('E44','E38')]:eq('账龄对分类','A8!'+a,'A8!'+b)
    for c in 'DF':
        if data['B11'].get(c+'79') and any(data['B11'].get(c+str(j)) for j in (76,77,78)):
            rows.append(dict(test='超过三年总档与分档混填',cell='B11!'+c+'79',status='差异'))
    for i in range(1,18):
        t='D'+str(i)
        if data[t].get('A8')=='账面数':
            for c in 'BCDE':eq('控制数与明细',t+'!'+c+('38' if i==5 else '23'),t+'!'+c+'8')
    if 'ZK3.3' in data:
        if code=='SCAS':
            for dest,origin in [('AC12','B15'),('AC19','B28'),('AC26','B38'),('AC29','B42')]:
                eq('小企业现金流与原取数底表差异须解释','ZK3.3!'+dest,'ZK3.3!'+origin)
            for j in (6,7,8,9,10,11,14,15,16,17,18,21,22,23,24,25,28):
                if not isinstance(data['ZK3.3'].get('AD'+str(j)),Decimal):
                    rows.append(dict(test='上年现金流未填，核对比较期间或说明不适用',cell='ZK3.3!AD'+str(j),status='待判断'))
        else:
            c='B' if code=='CAS' else 'P'
            eq('现金滚动','ZK3.3!'+c+'42','ZK3.3!'+c+'40','ZK3.3!'+c+'41')
    if '试算平衡表' in data:
        aux=data['试算平衡表']
        for j in [9,14,22,70,75,100,112]:
            name=data['Z9.1'].get('A'+str(j))
            hits=[a[1:] for a,v in aux.items() if re.fullmatch('A[0-9]+',a) and v==name]
            if len(hits)==1:
                eq('主辅未审数 '+str(name),'Z9.1!C'+str(j),'试算平衡表!C'+hits[0])
            else:rows.append(dict(test='主辅映射非唯一，人工匹配',cell='Z9.1!A'+str(j),status='待判断'))
        bal=data['科目余额表']
        detail=[a[1:] for a,v in bal.items() if re.fullmatch('A[0-9]+',a) and a!='A1' and v!='']
        if not detail:rows.append(dict(test='未导入辅助余额表',cell='科目余额表!A2',status='缺数或未重算'))
        for j in detail:
            eq('科目余额滚动（无金额需明确填0）','科目余额表!G'+j,*[sign+'科目余额表!'+col+j for col,sign in zip('CDEFH',['','-','','-',''])])
    return rows
def inspect_project(folder):
    import layout
    from donglin import masters,digest
    info=json.loads(layout.locate(folder)[0].read_text('utf8'));code=info['policy']
    if not info.get('edition'):raise ValueError('旧副本未按独立版初始化')
    src=next(masters(code));p=layout.book(folder,info,0,src)
    if digest(src)!=info['books'][0]['source']:raise ValueError('版本不符')
    aux=layout.book(folder,info,1,list(masters(code))[1])
    data=readbook(p,TABS+['ZK3.3'])
    data.update(readbook(aux,['试算平衡表','科目余额表']))
    rows=calculate(code,data)
    for t,a in [('A7','B21'),('B11','B19')]:
        if not data[t].get(a) or '待核验' in str(data[t][a]):
            rows.append(dict(test='错报事项须据实填写或说明不适用',cell=t+'!'+a,status='待判断'))
    if data['Z0'].get('F9')!=info['company']:rows.append(dict(test='客户身份不符',cell='Z0!F9',status='差异'))
    from datetime import date
    for a,k in [('F11','start'),('G11','end')]:
        if data['Z0'].get(a)!=(date.fromisoformat(info[k])-date(1899,12,30)).days:
            rows.append(dict(test='报告期间不符',cell='Z0!'+a,status='差异'))
    if info['start'][5:]!='01-01' or info['end'][5:]!='12-31' or info['start'][:4]!=info['end'][:4]:
        rows.append(dict(test='非完整自然年度，须另核期间表头及比较口径',cell='ZK3.2',status='待判断'))
    if code=='CAS' and info['end']>='2026-01-01':
        rows.append(dict(test='核实解释19、20涉及的企业合并、金融资产及汇率事项和衔接要求',cell='ZK4',status='待判断'))
    if digest(p)==info['books'][0]['created']:rows.append(dict(test='尚未填数或重算',cell='Z0',status='待判断'))
    return dict(policy=code,sha=digest(p),basis='已保存值，须在 WPS 全量重算保存。空白和相符均不能证明程序已执行。',checks=rows,review=sum(x['status']!='相符' for x in rows))
