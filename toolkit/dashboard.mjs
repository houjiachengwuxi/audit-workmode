import {Workbook,SpreadsheetFile} from '@oai/artifact-tool'
import fs from 'node:fs'
const [input,out]=process.argv.slice(2)
const {meta,links,tasks,counts}=JSON.parse(fs.readFileSync(input,'utf8'))
const wb=Workbook.create()
const titles=['首页','待办','资料','进度','银行函证','往来函证','审计调整','检查异常','复核整改','重大事项','文件导航']
const paths=[null,null,5,null,3,4,1,1,6,5,null]
for(const [i,title] of titles.entries()){
 const sheet=wb.worksheets.add(title)
 const k=paths[i]
 const rows=i===0?meta:i===1?tasks:i===3?counts:i===10?links.map(([n,p])=>[n,p]):[['关联目录',links[k][0]],['明细','未接入，请核对原始记录'],['打开目录',links[k][1]]]
 sheet.getRange('A1:B1').values=[[title,'东林  /  财务报表审计    ·    目录 v1.0']]
 sheet.getRange('A:A').format.columnWidth=30
 sheet.getRange('B:B').format.columnWidth=76
 sheet.getRange('A1:B1').format={fill:'#163554',font:{bold:true,color:'#FFFFFF',size:13},rowHeight:32}
 const body=sheet.getRange('A2:B'+(rows.length+1))
 body.values=rows
 body.format.rowHeight=26
 sheet.getRange('A2:A'+(rows.length+1)).format={fill:'#DFEFF3',font:{bold:true,color:'#155469'}}
 for(const [j,row] of rows.entries())if(i===10||(k!==null&&j===2)){
 const c=sheet.getRange('B'+(j+2))
 c.formulas=[['=HYPERLINK("'+row[1]+'","'+row[1]+'")']]
 c.format.font={color:'#1565AC',underline:true}
 }
 sheet.freezePanes.freezeRows(1)
}
await (await SpreadsheetFile.exportXlsx(wb)).save(out)
