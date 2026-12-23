"""Shared audit checks. Local reads only except explicit handover and private pilot output."""
from pathlib import Path
import json,sys,hashlib,re,datetime,os,runpy
HOME=Path(__file__).resolve().parents[1]
TK=HOME.parent/'_toolkit'
def read(f):return json.loads(f.read_text(encoding='utf-8-sig'))
def projects():
 return [p for p in read(TK/'projects.json')['projects'] if p['status']!='归档' and p['business_line']=='财务报表审计' and '{{' not in p['period']]
def scope(p):
 root=Path(p['root']).resolve(strict=True)
 year=p['period'][:4]
 resolve=runpy.run_path(str(HOME/'toolkit/check-project-memory.py'))['resolve']
 resolve(root,p['project_id'],year,p['business_line'])
 m=read(root/'0_协同工作区/3_记忆/scope.json')
 k=m['periods'][year]['identity_period']
 if m['project_key']!=p['project_id'] or m['business_line']!=p['business_line'] or (k if isinstance(k,str) else k['from']+'..'+k['to'])!=p['period']:raise ValueError('登记表与项目记忆冲突')
 return root,year
def project(pid):
 rows=[p for p in projects() if p['project_id']==pid]
 if len(rows)!=1:raise ValueError('项目缺失或重名')
 return rows[0]
def match_receipts(root,missing):
 # File-name matches are leads only. Do not follow symlinks or modify historical jobs.
 hits={k:[] for k in missing}
 for folder,dirs,files in os.walk(root,followlinks=False):
  dirs[:]=[n for n in dirs if not re.search('归档|备份|原件|历史版本|回收站|^\\.',n)
           and not (Path(folder)/n).is_symlink() and not getattr(os.path,'isjunction',lambda x:False)(Path(folder)/n)]
  for name in files:
   if '回执' not in name or not name.lower().endswith(('.md','.json','.txt')):continue
   path=Path(folder)/name
   if path.is_symlink() or not path.is_file() or not path.stat().st_size:continue
   for k in set(re.findall(r'TD-[0-9]+[a-z]?(?![0-9A-Za-z])',name)):
    if k in hits:hits[k].append(str(path.relative_to(root)))
 return hits
def monitor(p,trace=False):
 root,year=scope(p)
 if p.get('layout')=='1.0':
  from layout import verify
  verify(root)
 ledger=read(root/'待办台账/todos.json')
 jobs={}
 f=root/'dispatch/jobs.jsonl'
 if f.exists():
  for line in f.read_text(encoding='utf-8-sig').splitlines():
   if line.strip():
    job=json.loads(line);jobs[job['task_id']]=job
 out={'项目':p['project_id'],'年度':year,'待领取':[],'进行中':[],'待人工':[],'外部资料线索':[],'待复核':[],'运行异常':[],'历史完成未核到回执数':0}
 missing=[]
 out['待领取岗位']={}
 out['逾期未结']=[]
 out['回执内容变化']=[]
 today=datetime.date.today().isoformat()
 for t in ledger['todos']:
  id=t['id'];j=jobs.get(id,{})
  if t.get('project_id',p['project_id'])!=p['project_id']:out['运行异常'].append(id);continue
  if t['status']=='已取消':continue
  if t['status']=='已完成':
   ref=t.get('receipt_path') or j.get('receipt_path')
   if not isinstance(ref,str) or not ref or not (root/ref).resolve().is_relative_to(root) or not (root/ref).is_file() or not (root/ref).stat().st_size:
    out['历史完成未核到回执数']+=1
    missing.append(id)
   elif t.get('receipt_sha256'):
    data=(root/ref).read_bytes().decode('utf-8-sig').strip().encode('utf8')
    if hashlib.sha256(data).hexdigest()!=t['receipt_sha256']:out['回执内容变化'].append(id)
   continue
  due=str(t.get('due_date') or '')[:10]
  if re.fullmatch('[0-9]{4}-[0-9]{2}-[0-9]{2}',due) and due<today:out['逾期未结'].append(id)
  if t.get('human_required') or t['status']=='待人工' or t['owner_role']=='人':out['待人工'].append(id)
  elif t['status']=='待处理':
   out['待领取'].append(id)
   out['待领取岗位'].setdefault(t['owner_role'],[]).append(id)
  elif t['status']=='进行中':
   out['进行中'].append(id)
   if j.get('status')!='running' or not t.get('claimed_by'):out['运行异常'].append(id)
  else:out['运行异常'].append(id)
  if re.search('缺件|缺资料|待客户|待回函|等待客户|催收资料',str(t.get('title'))+str(t.get('detail'))):out['外部资料线索'].append(id)
  if t['owner_role'] in ('复核','总审') or '待复核' in t['title']:out['待复核'].append(id)
 if trace:out['未直接定位的回执线索']=match_receipts(root,missing)
 return out
def scan():
 result=[]
 for p in projects():
  try:result.append(monitor(p))
  except (OSError,ValueError,KeyError,TypeError) as e:result.append({'项目':p['project_id'],'核验失败':type(e).__name__})
 return result
def pressure(used,window,reserve):
 if min(used,reserve)<0 or window<=reserve:raise ValueError('无效容量')
 r=used/(window-reserve)
 return ['正常','核对关键事实','保存阶段交接','核对证据并准备接续','完成当前小任务后安全接续'][sum(r>=t for t in (.5,.7,.8,.9))]
required='确认事实 人工决定 禁止事项 待核事项 证据 已完成 下一步 适用制度'.split()
def handover(pid,task,src=None):
 p=project(pid);root,year=scope(p)
 if not re.fullmatch('TD-[0-9]+[a-z]?',task):raise ValueError('单号不符')
 ledger=read(root/'待办台账/todos.json')
 if not any(t['id']==task and t.get('project_id',pid)==pid for t in ledger['todos']):raise ValueError('单号不属于该项目')
 key={'项目':pid,'年度':year,'业务':p['business_line'],'任务':task}
 d=root/'0_协同工作区/3_记忆'/year/'交接'
 if not d.resolve().is_relative_to(root):raise ValueError('项目外路径')
 if src:
  f=Path(src).resolve(strict=True)
  if not f.is_relative_to(root):raise ValueError('禁止跨项目交接')
  v=read(f)
  if any(v.get(k)!=x for k,x in key.items()) or any(not v.get(k) or not str(v[k]).strip() for k in required):raise ValueError('交接身份或必填项缺失')
  d.mkdir(parents=True,exist_ok=True)
  out=d/(task+'-'+datetime.datetime.now().strftime('%Y%m%d%H%M%S%f')+'.json')
  with out.open('x',encoding='utf8') as stream: json.dump(v,stream,ensure_ascii=False,indent=2)
  return str(out)
 files=sorted(d.glob(task+'-*.json'))
 if not files:return dict(key,**dict.fromkeys(required,''))
 if not files[-1].resolve().is_relative_to(root):raise ValueError('交接路径异常')
 v=read(files[-1])
 if any(v.get(k)!=x for k,x in key.items()) or any(not v.get(k) or not str(v[k]).strip() for k in required):raise ValueError('交接身份冲突或内容缺失')
 return v
if __name__=='__main__':
 a=sys.argv[1:]
 if a and a[0] in ('donglin','letters','layout','engagement'):
  sys.argv=sys.argv[1:]
  runpy.run_path(str(HOME/'toolkit'/(a[0]+'.py')),run_name='__main__')
  sys.exit(0)
 if a and a[0] in ('print-check','book-check'):
  sys.argv=sys.argv[1:]
  check='print_gate.py' if a[0]=='print-check' else 'workpaper_check.py'
  runpy.run_path(str(HOME/'toolkit'/check),run_name='__main__')
  sys.exit(0)
 if a==['scan']:v=scan()
 elif a[:1]==['trace']:v=monitor(project(a[1]),True)
 elif a==['precheck']:
  rows=scan()
  sys.exit(0 if any(r.get('核验失败') or any(r.get(k) for k in ['待领取','运行异常','待人工','进行中','待复核']) for r in rows) else 1)
 elif a[:1]==['pressure']:v=pressure(*map(int,a[1:]))
 elif a[:1]==['handover']:v=handover(*a[1:])
 elif a[:1]==['scope']:v=list(map(str,scope(project(a[1]))))
 else:raise SystemExit('scan | precheck | scope ID | trace ID | pressure USED WINDOW RESERVED | handover PROJECT TASK [JSON]')
 print(json.dumps(v,ensure_ascii=False,indent=2))
