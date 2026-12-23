from pathlib import Path
import sys,json,re
from layout import verify,DIRS,WORK,CO,read
def guard(root,role,targets,task='',receipt=''):
    root=root.resolve(strict=True)
    meta=root/'项目.json'
    if not meta.exists() or not read(meta).get('layout'):
        if (root/WORK/DIRS[1]/'00_项目工作台.xlsx').exists() or (root/CO/'初始化.json').exists():raise ValueError('目录版本缺失')
        return
    verify(root)
    if receipt:
        f=(root/receipt).resolve(strict=True)
        expected=root/CO/'8_协作草稿'/task
        if not re.fullmatch(r'TD-[0-9]+[a-z]?',task) or f.parent!=expected:raise ValueError('回执须在协作草稿下本单编号目录')
        return
    if role=='人':return
    allowed={'文档处理':[2,3,4,5],'底稿编制人':[1,2,3,4],'总审':[6],'复核':[6],'底稿排版与交付':[0,7],'财务报表审计的负责人':[0,5],'计划与风险分析':[]}
    if role not in allowed or not isinstance(targets,list) or not targets:raise ValueError('缺少岗位或落点')
    for item in targets:
        if 'dir' not in item:
            if role!='底稿编制人' or not item.get('sheet') or not re.fullmatch('[A-Z]{1,3}[1-9][0-9]*',str(item.get('cell',''))):raise ValueError('仅底稿编制人可接收单元格任务')
            continue
        s=item['dir'].replace('\\','/').rstrip('/')
        if ':' in s or any(x in ('','.','..') or x.endswith((' ','.')) for x in s.split('/')):raise ValueError('非法落点')
        parts=s.split('/')
        if parts[0]==CO:
            if len(parts)<2 or parts[1] not in (['8_协作草稿','5_临时']+(['7_文档处理'] if role=='文档处理' else [])):raise ValueError('协同区落点未授权')
        else:
            if len(parts)<2 or parts[0]!=WORK or parts[1] not in [DIRS[i] for i in allowed[role]]:raise ValueError('岗位与落点不符')
            if parts[1] in DIRS[3:5] and (len(parts)!=3 or parts[2] not in (['01_制函'] if role=='底稿编制人' else ['02_发函记录','03_回函原件','04_差异及替代程序'])):raise ValueError('函证目录不符')
            if parts[1]==DIRS[0] and role=='底稿排版与交付' and parts[-1]!='LaTeX工作记录':raise ValueError('仅能追加排版记录')
            if '原始记录' in parts or '历史版本' in parts:raise ValueError('保护区')
        if (root/s).resolve()!=root/s:raise ValueError('目录重定向')
if __name__=='__main__':
    d=json.load(sys.stdin)
    guard(Path(d['root']),d['role'],d['landing'],d['id'],d['receipt'])
