"""Windows only. Isolated WPS, trusted frozen copies only, never save a source."""
import json,sys,shutil,tempfile
from pathlib import Path
import win32com.client as win
from donglin import ROOT, digest, masters
from zipfile import ZipFile
from workpaper_check import manifest
def verify(dest):
    dest.mkdir(parents=True,exist_ok=False)
    app=win.DispatchEx('Excel.Application')
    if app.Workbooks.Count:raise RuntimeError('未获得独立实例')
    try:
        if 'wps' not in app.Path.lower():raise RuntimeError('未识别 WPS')
        print(app.Path,flush=True)
        app.Visible=False;app.DisplayAlerts=False;app.EnableEvents=False;app.AskToUpdateLinks=False;app.AutomationSecurity=3
        scratch=app.Workbooks.Add();app.Calculation=-4135
        cases=[('base',p,{}) for p in masters()]
        for c in ['CAS','EAS','SCAS']:
            folder=ROOT/'masters'/c
            meta=json.loads((folder/'version.json').read_text('utf8'))
            src=folder/meta['file']
            if digest(src)!=meta['hash']:raise ValueError(c)
            cases.append((c,src,meta['areas']))
        for j,(code,p,areas) in enumerate(cases):
            with tempfile.TemporaryDirectory(dir=dest) as tmp:
                f=Path(tmp)/p.name;shutil.copyfile(p,f)
                b=app.Workbooks.Open(str(f),UpdateLinks=0,ReadOnly=False,IgnoreReadOnlyRecommended=True,Notify=False,AddToMru=False)
                try:
                    report=dict(engine=app.Path,code=code,sheets=b.Sheets.Count,sha=digest(p),areas={})
                    assert b.Sheets.Count==len(manifest(p)[0])
                    print(code,b.Sheets.Count,flush=True)
                    for t in (areas or (['往来函证'] if j==1 else ['ZK3.1','ZK3.2'])):
                        sh=b.Sheets(t);area=sh.PageSetup.PrintArea.replace('$','')
                        report['areas'][t]=area
                        assert area==(areas.get(t) or ('A1:F54' if j==1 else area))
                    app.CalculateFull()
                    if j!=1:
                        report['index']=[b.Sheets('索引_KJ').Range('T'+str(i)).Text for i in range(12,26)]
                        report['errors']={a:b.Sheets(t).Range(k).Text for t,k in [('A7','B21'),('B11','B19'),('ZK3.2','Q24')] for a in [t+'!'+k]}
                        report['dates']=[b.Sheets('ZK3.2').Range(k).Text for k in ['A3','O3','AA3']]
                        assert b.Sheets('A6').Range('D14').HasFormula
                    else:assert '$J$10' in b.Sheets('往来函证').Range('A9').Formula
                    (dest/f'{j}.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),'utf8')
                    if areas:
                        for t in areas:
                            b.Sheets(t).ExportAsFixedFormat(0,str(dest/(code+'-'+t+'.pdf')))
                    b.Save()
                finally:b.Close(False)
                with ZipFile(f) as z:assert not z.testzip()
                b=app.Workbooks.Open(str(f),UpdateLinks=0,ReadOnly=True,AddToMru=False)
                try:
                    assert b.Sheets.Count==report['sheets']
                    for t in areas:assert b.Sheets(t).PageSetup.PrintArea.replace('$','')==areas[t]
                    report['reopen']=True
                    (dest/f'{j}.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),'utf8')
                finally:b.Close(False)
        scratch.Close(False)
    finally:app.Quit()
if __name__=='__main__':verify((ROOT/sys.argv[1]).resolve())
