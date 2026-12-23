"""Offline regression tests, no real project access or model requests."""
import json,os,subprocess,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import fitz
import audit_ops as op
import feishu_audit as kb
import print_gate as gate

class Pilot(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.p=dict(project_id='DEMO',period='2025-01-01..2025-12-31',root=str(self.root),business_line='财务报表审计')
        self.mem=self.root/'0_协同工作区/3_记忆'
        self.mem.mkdir(parents=True)
        (self.mem/'index.md').write_text('demo','utf8')
        self.write('0_协同工作区/3_记忆/scope.json',dict(project_key='DEMO',business_line='财务报表审计',periods={'2025':dict(identity_period=self.p['period'],index='index.md')}))
        self.write('待办台账/todos.json',dict(todos=[dict(id='TD-0001',status='待处理',owner_role='人',title='待回函'),dict(id='TD-0002',status='已完成',owner_role='文档处理',title='整理')]))
        mock=patch.object(op,'projects',return_value=[self.p])
        mock.start()
        self.addCleanup(mock.stop)

    def write(self,name,data):
        f=self.root/name
        f.parent.mkdir(parents=True,exist_ok=True)
        f.write_text(json.dumps(data,ensure_ascii=False),'utf8')
        return f

    def test_scope_and_trace(self):
        self.write('回执_TD-0002.md','编号有效')
        self.write('回执_TD-00021.md','不同编号')
        out=op.monitor(self.p,True)
        self.assertEqual(out['待人工'],['TD-0001'])
        self.assertEqual(out['外部资料线索'],['TD-0001'])
        self.assertEqual(len(out['未直接定位的回执线索']['TD-0002']),1)
        self.assertEqual(out['历史完成未核到回执数'],1)
        with self.assertRaises(ValueError):op.scope(dict(self.p,project_id='OTHER'))

    def test_handover(self):
        args=['DEMO','TD-0001']
        h=op.handover(*args)
        with self.assertRaises(ValueError):op.handover(*args,self.write('handover.json',h))
        h.update({k:k+'原记录' for k in op.required})
        op.handover(*args,self.write('handover.json',h))
        self.assertEqual(op.handover(*args),h)
        with self.assertRaises(ValueError):op.handover(*args,self.write('handover.json',dict(h,年度='2024')))
        with self.assertRaises(ValueError):op.handover('DEMO','TD-0099')
        with self.assertRaises(ValueError):op.handover(*args,__file__)

    def test_limits(self):
        self.assertEqual(len({op.pressure(x,110,10) for x in (49,50,70,80,90)}),5)
        with self.assertRaises(ValueError):op.pressure(1,100,100)

    def test_release(self):
        v=dict(编号='1',审核人='审核人',适用业务='财务报表审计',审核状态=['已发布'],版本='1',起始年度='2024',截止年度='2025',适用制度='CAS',专业依据='已核验原文',适用行业='通用',适用岗位='通用',所属循环='通用',涉及科目='通用')
        release=dict(v,编号='2',经验编号='1',新版本='1',发布日期='2025-01-01')
        records={1:[v],6:[release]}
        with patch.object(kb,'records',side_effect=lambda n:records[n]):
            q=lambda:kb.lookup('T01','CAS','2025')
            self.assertEqual(q(),[v])
            self.assertFalse(kb.lookup('T01','SCAS','2025'))
            self.assertFalse(kb.lookup('T01','CAS','2026'))
            for k,value in [('审核人',''),('审核状态',['候选']),('专业依据',None)]:
                with patch.dict(v,{k:value}):self.assertFalse(q())
            for k,value in [('废止日期','2025-03-01'),('新版本','2'),('发布日期','2099-01-01')]:
                with patch.dict(release,{k:value}):self.assertFalse(q())
            records[6]=[]
            self.assertFalse(q())

    def test_print(self):
        base=self.root/'build_v3'
        self.write('build_v3/items_v3.json',[dict(code='s1',name='DEMO',state='visible')])
        self.write('build_v3/compile_stats.json',[dict(code='s1',pages=1,rc=0)])
        self.write('out_stage_v3/sheets/s1.tex','test')
        wrapper=self.write('build_v3/wrappers/s1.tex','test')
        self.write('build_v3/pdf_aux/s1.log','Output written on')
        (base/'pdf').mkdir()
        verify=lambda:gate.check(base,['DEMO'])[0]['issues']
        with self.assertRaises(FileNotFoundError):verify()
        pdf=base/'pdf/s1.pdf'
        with fitz.open() as doc:
            doc.new_page(width=595,height=842).insert_text((72,72),'SAMPLE')
            doc.save(pdf)
        self.assertFalse(verify())
        self.write('build_v3/compile_stats.json',[dict(code='s1',pages=2,rc=0)])
        self.assertIn('实际页数与记录不符',verify())
        os.utime(wrapper,(2000000000,2000000000))
        self.assertIn('过期产物',verify())
        self.write('build_v3/compile_stats.json',[dict(code='s1',pages=1,rc=1)])
        self.assertIn('子表编译失败',verify())

    def test_route(self):
        cmd=['node',str(Path(__file__).with_name('worker-route.mjs')),'--print-only']
        for tag,model,effort in [('函证','deepseek-v4.1-flash','high'),('整理','deepseek-v4.1-flash','low'),('复核','deepseek-v4.1-flash','max'),('分类','hy4-flash','off'),('交叉检查','glm-5.3-flash','high')]:
            args=json.loads(subprocess.check_output(cmd+['--audit-task',tag]))
            self.assertEqual(json.loads(args[args.index('--model')+1]),['opencode-go',model])
            self.assertEqual(args[args.index('--effort')+1],effort)
        for bad in [['--agent','codex'],['--environment','remote'],['--model','other'],['--audit-task','图片']]:
            self.assertNotEqual(subprocess.run(cmd+bad,capture_output=True).returncode,0)

if __name__=='__main__':unittest.main()
