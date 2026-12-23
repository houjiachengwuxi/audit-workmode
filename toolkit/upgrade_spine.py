"""Patch the audited spine revision only. Run without --apply for an isolated regression test."""
import hashlib,json,os,pathlib,subprocess,tempfile,sys
P=pathlib.Path
src=P(__file__).resolve().parents[2]/'_toolkit'/'spine.mjs'
original=src.with_suffix('.mjs.before-spec11')
old=(original if original.is_file() else src).read_bytes()
if hashlib.sha256(old).hexdigest()!='f99fd9322265106ec66f22e76c2213619ebd4ec7ebc011e45a265d82cae5b275':
 raise SystemExit('未识别的原版或已经升级，停止覆盖')
s=old.decode().replace('\r\n','\n')
def edit(a,b):
 global s
 if s.count(a)!=1:raise ValueError(a)
 s=s.replace(a,b)
edit('import { readFileSync,','import { realpathSync, statSync, readFileSync,')
edit('import { join,','import { relative, isAbsolute, join,')
edit('"复核", "人"]','"复核", "人", "计划与风险分析", "底稿排版与交付", "总审", "财务报表审计的负责人"]')
edit('if (!task) {\n      task =','if (taskId && !task) die("未找到指定任务，禁止改领其他单");\n    if (!task) {\n      task =')
edit('    task.status = "进行中";','''    if (task.human_required || role === "人") die("人工单禁止机器人领取");
    const env = assertEnvelope(envelope(p, task));
    if (task.project_id && task.project_id !== p.project_id) die("项目不一致");
    task.status = "进行中";''')
edit('    writeLedger(p, j);\n    const env = assertEnvelope(envelope(p, task));','    writeLedger(p, j);')
edit('    const from = task.status;\n    task.status = status;',r'''    const from = task.status;
    if (from === "已完成" || from === "已取消") die("终态不可再次结算");
    if (task.project_id && task.project_id !== p.project_id) die("项目不一致");
    const jobs = readJobs(p);
    const last = [...jobs].reverse().find(x => x.task_id === taskId && x.status !== "queued");
    if (status === "已完成") {
      if (task.owner_role === "人" || task.human_required || from !== "进行中" || !task.claimed_by ||
          last?.status !== "running" || last.claimed_by !== task.claimed_by ||
          last.project_id !== p.project_id || last.owner_role !== task.owner_role)
        die("必须先由对应岗位领取非人工任务");
      const ref = arg(a,"receipt");
      if (!ref?.trim() || ref.startsWith("--")) die("缺少回执");
      const root = realpathSync(p.root);
      const file = realpathSync(resolve(root,ref));
      const rel = relative(root,file);
      if (isAbsolute(rel) || /^(\.\.)([\\/]|$)/.test(rel) || !/\.(md|txt|json)$/i.test(file) ||
          /^(待办台账|dispatch)[\\/](todos\.json|jobs\.jsonl)$/i.test(rel)) die("回执须为项目内独立文件");
      const st = statSync(file);
      if (!st.isFile() || st.size > 4*1024*1024) die("回执格式或长度异常");
      const body = stripBom(readFileSync(file,"utf8")).trim();
      if (!body.split(/[^A-Za-z0-9_-]+/).includes(taskId) || body.length < 20 ||
          !/(证据|产物|底稿|evidence|outputs|working_papers_generated)/i.test(body) ||
          !/(结果|结论|完成|result|summary|done)/i.test(body)) die("回执须含本单编号、证据或产物定位及执行结果");
      task.receipt_path = rel;
      task.receipt_sha256 = sha(body);
    } else if (!reason?.trim()) die("请说明阻塞原因");
    task.status = status;''')
edit('    const jobs = readJobs(p);\n    const last = [...jobs].reverse().find((x) => x.task_id === taskId && x.status === "running");\n    if (last) appendJob','    if (last?.status === "running") appendJob')
edit('    task.status = "待处理";','''    if (task.human_required || task.owner_role === "人") die("人工事项不得自动解除");
    if (!reason?.trim()) die("解除阻塞须记录依据");
    task.status = "待处理";''')
edit('  const title = arg(a, "title")','  if (!ROLES.includes(role)) die("未登记岗位");\n  const title = arg(a, "title")')
edit('[--receipt <0.6回执路径>]','--receipt <项目内0.6回执路径>')
edit('  const rec = {\n    jobId:', '  if (task.status !== "待处理" || task.human_required || task.owner_role === "人") die("仅允许派发待处理的非人工任务");\n  const rec = {\n    jobId:')
with tempfile.TemporaryDirectory() as td:
 d=P(td);p=d/'pilot';t=p/'待办台账';t.mkdir(parents=True);f=d/'spine.mjs';f.write_text(s,encoding='utf8')
 (d/'projects.json').write_text(json.dumps(dict(projects=[dict(project_id='TEST',root=str(p),period='2025',business_line='财务报表审计')])),encoding='utf8')
 role='底稿编制人'
 def row(n,**kw):return dict(id=f'TD-000{n}',title='测试',owner_role=role,status='待处理',acceptance='核对',**kw)
 rows=[row(1),row(2,human_required=True),row(3),row(4)];rows[2]['acceptance']=''
 (t/'todos.json').write_text(json.dumps(dict(schema='pine.todo-ledger@1',todos=rows)),encoding='utf8')
 tests=[]
 def check(cmd,n,ok,*rest):
  a=['node',str(f),cmd,'--project','TEST','--task',f'TD-000{n}','--role',role,*rest]
  r=subprocess.run(a,capture_output=True,encoding='utf8')
  if (r.returncode==0)!=ok:raise ValueError((a,r.stdout,r.stderr))
  tests.append(n)
 check('claim',9,False);check('claim',2,False);check('claim',3,False)
 check('done',2,False);check('claim',1,True);check('claim',1,False);check('done',1,False)
 file=p/'回执.md'
 for content,ok in [('',False),('TD-0002 底稿 abc.xlsx A1 执行结果通过',False),('TD-0001 底稿 abc.xlsx A1 执行结果通过',True)]:
  file.write_text(content,encoding='utf8')
  if ok:
   (d/'out.md').write_text(content,encoding='utf8')
   check('done',1,False,'--receipt','../out.md')
  check('done',1,ok,'--receipt',str(file))
 check('done',1,False,'--receipt',str(file));check('block',1,False,'--reason','test')
 check('block',2,True,'--reason','等待批准');check('unblock',2,False,'--reason','未经授权')
 check('claim',4,True);check('block',4,True,'--reason','缺资料');check('unblock',4,True,'--reason','资料已收')
 if json.loads((t/'todos.json').read_text(encoding='utf8'))['todos'][2]['status']!='待处理':raise ValueError('failed claim persisted')
 print('spine isolated checks passed:',len(tests)+1)
if original.is_file():
 if src.read_text(encoding='utf8')!=s:raise ValueError('部署程序与测试版本不同')
 print('deployed revision verified')
elif sys.argv[1:]==['--apply']:
 if src.read_bytes()!=old:raise ValueError('源文件已变化')
 backup=src.with_suffix('.mjs.before-spec11')
 with backup.open('xb') as f:f.write(old)
 tmp=src.with_suffix('.mjs.spec11.tmp')
 with tmp.open('x',encoding='utf8') as f:f.write(s)
 os.replace(tmp,src)
 print('installed',src)
