"""Read-only OOXML checks. No workbook save or formula recalculation."""
import argparse,json,hashlib,posixpath,zipfile,re,sys
from pathlib import Path
from xml.etree import ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
def digest(data):return hashlib.sha256(data).hexdigest()
def manifest(file):
 with zipfile.ZipFile(file) as z:
  wb=ET.fromstring(z.read('xl/workbook.xml'))
  rel={r.get('Id'):posixpath.normpath(posixpath.join('xl',r.get('Target'))).lstrip('/') for r in ET.fromstring(z.read('xl/_rels/workbook.xml.rels'))}
  sheets={s.get('name'):rel[next(v for k,v in s.items() if k.endswith('}id'))] for s in wb.findall('.//{*}sheet')}
  external=sum(k.startswith('xl/externalLinks/externalLink') and k.endswith('.xml') for k in z.namelist())
  return sheets,external,'xl/vbaProject.bin' in z.namelist()
def tab(z,path):
 root=ET.fromstring(z.read(path));forms={};err=[];bad=[];missing=[];n=0
 anchors={c.find('{*}f').get('si'):(c.get('r'),c.find('{*}f').text) for c in root.iterfind('.//{*}c')
          if c.find('{*}f') is not None and c.find('{*}f').get('t')=='shared' and c.find('{*}f').text}
 for c in root.iterfind('.//{*}c'):
  addr=c.get('r');f=c.find('{*}f');v=c.findtext('{*}v')
  if v is not None:n+=1
  if c.get('t')=='e':err.append(addr)
  if f is not None:
   attrs=dict(f.attrib)
   attrs.pop('{http://www.w3.org/XML/1998/namespace}space',None)
   expr=f.text
   if attrs.get('t')=='shared' and attrs.get('si') in anchors:
    origin,source=anchors[attrs['si']]
    try:
     from openpyxl.formula.translate import Translator
     expr=expr or Translator('='+source,origin=origin).translate_formula(addr)[1:]
     for k in ('t','si','ref'):attrs.pop(k,None)
    except Exception:
     attrs['si']=(origin,source)
   forms[addr]=digest(str([expr,sorted(attrs.items())]).encode())
   if '#REF!' in (f.text or '').upper():bad.append(addr)
   if v is None or v=='':missing.append(addr)
 return dict(formulas=forms,errors=err,broken=bad,uncached=missing,cells=n)
def inspect(file):
 sheets,links,vba=manifest(file)
 with zipfile.ZipFile(file) as z:
  rows={}
  for k,p in sheets.items():
   x=tab(z,p);x['formulas']=len(x['formulas']);rows[k]=x
 return dict(sha256=digest(file.read_bytes()),external_links=links,vba=vba,sheets=rows)
def compare(a,b,tabname):
 def fetch(file):
  sheets,_,_=manifest(file)
  with zipfile.ZipFile(file) as z:return tab(z,sheets[tabname])
 x,y=fetch(a),fetch(b)
 f=x['formulas'];g=y.pop('formulas')
 return dict(sheet=tabname,formulas=len(g),removed=sorted(f.keys()-g.keys()),changed=sorted(k for k in f.keys()&g.keys() if f[k]!=g[k]),added=sorted(g.keys()-f.keys()),**y)
def blocked(r):return any(r[k] for k in ('errors','broken','uncached','removed','changed','added'))
def main():
 p=argparse.ArgumentParser()
 p.add_argument('file',type=Path);p.add_argument('--baseline',type=Path);p.add_argument('--sheets',nargs='+');p.add_argument('--out',type=Path)
 a=p.parse_args()
 if a.out and (a.out.suffix!='.json' or a.out.exists()):p.error('仅新建 json 检查记录')
 if a.baseline:
  if not a.sheets:p.error('指定 --sheets 及对应的冻结基线')
  with ThreadPoolExecutor(max_workers=3) as ex:
   results=list(ex.map(lambda k:compare(a.baseline,a.file,k),a.sheets))
  result=dict(source=digest(a.file.read_bytes()),baseline=digest(a.baseline.read_bytes()),checks=results,review=[x['sheet'] for x in results if blocked(x)])
 else:result=inspect(a.file)
 body=json.dumps(result,ensure_ascii=False,indent=2)
 if a.out:
  with a.out.open('x',encoding='utf8') as f:f.write(body)
  print('sheets',len(result.get('sheets',result.get('checks',[]))),'review',result.get('review'))
 else:print(body)
 if result.get('review'):sys.exit(2)
if __name__=='__main__':main()
