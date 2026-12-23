import json,unittest,tempfile,subprocess,sys
from pathlib import Path
from decimal import Decimal
from donglin import ROOT,masters,rules,digest
from policy_checks import calculate,readbook,TABS
from master_review import apply
from letters import generate
from letter_log import create
class Checks(unittest.TestCase):
 def test_missing_is_not_zero(self):
    d={t:{} for t in TABS}
    self.assertTrue(all(x['status']=='缺数或未重算' for x in calculate('CAS',d)))
 def test_scope(self):
    self.assertTrue(rules(['主/A7'],'SCAS')[0]['blocked'])
    self.assertFalse(rules(['主/A7'],'CAS')[0]['blocked'])
    self.assertTrue(rules(['主/A7'])[0]['blocked'])
    self.assertTrue(rules(['主/B11'],'SCAS')[0]['pending'])
 @unittest.skipUnless((ROOT/'masters').exists(),'需要本机母版')
 def test_differences(self):
    for c,key in [('CAS','B46'),('EAS','P46'),('SCAS','AE37')]:
        d=readbook(next(masters(c)),TABS)
        d['ZK3.1'][key]=Decimal('23.45')
        d['ZK3.1'][dict(CAS='E46',EAS='S46',SCAS='AH37')[c]]=Decimal(0)
        d['B11'].update(D79=5,D76=5)
        d['试算平衡表']={};d['科目余额表']={'A2':'1001','C2':Decimal(1),'D2':Decimal(0),'E2':Decimal(2),'F2':Decimal(0),'G2':Decimal(4),'H2':Decimal(0)}
        r=calculate(c,d)
        self.assertEqual(r[0]['delta'],'23.45')
        self.assertEqual(r[-1]['delta'],'1.00')
        self.assertTrue(any(x['cell']=='B11!D79' for x in r))
 @unittest.skipUnless((ROOT/'masters').exists(),'需要本机母版')
 def test_batch(self):
    with tempfile.TemporaryDirectory() as td:
        before=[digest(next(masters(c))) for c in ('CAS','EAS','SCAS')]
        plan=[dict(sheet='A6',cell='G12',label='应收账款',old='ROUND(D12-E12+F12,2)',new='ROUND(D12+F12-E12,2)')]
        out=Path(td)/'candidates';apply(plan,out)
        self.assertEqual(len(list(out.glob('*.xlsx'))),3)
        plan[0]['old']='X1'
        with self.assertRaises(ValueError):apply(plan,Path(td)/'bad')
        self.assertEqual(before,[digest(next(masters(c))) for c in ('CAS','EAS','SCAS')])
 @unittest.skipUnless((ROOT/'虚构输入.json').exists(),'需要本机模拟数据')
 def test_letters(self):
    with tempfile.TemporaryDirectory() as td:
        p=Path(td);spec=ROOT/'虚构输入.json'
        data=json.loads(spec.read_text('utf8'));generate(data,p/'docs');create(spec,p/'docs',p/'log.json')
        self.assertEqual(len(json.loads((p/'log.json').read_text('utf8'))),3)
        with self.assertRaises(ValueError):generate(data+data,p/'bad')
        data[1]['明细']={}
        with self.assertRaises(ValueError):generate(data,p/'bad')
        self.assertFalse((p/'bad').exists())
if __name__=='__main__':unittest.main()
