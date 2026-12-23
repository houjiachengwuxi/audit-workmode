"""核对草稿字段后生成未发送台账。"""
import argparse,json,hashlib
from pathlib import Path
from letters import generate
import tempfile
from zipfile import ZipFile
def create(spec,folder,dest):
    data=json.loads(spec.read_text('utf-8-sig'));rows=[]
    with tempfile.TemporaryDirectory() as tmp:
        expected=Path(tmp)/'expected'
        generate(data,expected)
        for row in data:
            party=row['类型']=='往来'
            name='待复核-'+row['编号']+('.xlsx' if party else '.docx')
            actual=folder/name
            with ZipFile(actual) as z,ZipFile(expected/name) as ref:
                if z.namelist()!=ref.namelist() or any(z.read(k)!=ref.read(k) for k in ref.namelist()):
                    raise ValueError(name+' 与输入不一致，核查修改记录')
            rows.append(dict(编号=row['编号'],对象=row['对方' if party else '银行'],单位=row['单位'],类型=row['类型'],
                 截止日=row['截止日'] if party else row['年度']+'-12-31',文件=name,指纹=hashlib.sha256(actual.read_bytes()).hexdigest(),
                 状态='待复核，未发送',选取依据='',独立核址='',核对金额={k:row[k] for k in ('贵公司欠','欠贵公司')} if party else '分账户核验',
                 发送记录='',回函日期='',可靠性='',差异及原因='',替代程序='',证据索引='',下次跟进='',复核人=''))
    with dest.open('x',encoding='utf8') as f:json.dump(rows,f,ensure_ascii=False,indent=2)
if __name__=='__main__':
    p=argparse.ArgumentParser()
    for k in ['spec','folder','dest']:p.add_argument(k,type=Path)
    a=p.parse_args();create(**vars(a))
