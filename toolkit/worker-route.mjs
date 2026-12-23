import {spawnSync} from 'node:child_process'
import {readFileSync,writeFileSync,mkdtempSync,rmSync} from 'node:fs'
import {tmpdir} from 'node:os'
import {join} from 'node:path'
import {fileURLToPath} from 'node:url'
const routes = {
  '分类':['hy4-flash','off'], '整理':['deepseek-v4.1-flash','low'],
  '函证':['deepseek-v4.1-flash','high'], '编制':['deepseek-v4.1-flash','high'],
  '分析':['deepseek-v4.1-flash','high'], '复核':['deepseek-v4.1-flash','max'],
  '交叉检查':['glm-5.3-flash','high'], '排版':['deepseek-v4.1-flash','high']
}
const args=process.argv.slice(2)
const i=args.indexOf('--audit-task')
const task=i<0?'编制':args.splice(i,2)[1]
if(!Object.hasOwn(routes,task)) throw Error('未知任务或图像通道未验证')
const [id,effort]=routes[task]
if(args.some(x=>/^--(model|effort|agent)(=|$)/.test(x))) throw Error('岗位模型由 --audit-task 决定，禁止重复提供模型参数')
const envIndex=args.indexOf('--environment')
if(envIndex!==-1 && args[envIndex+1]==='local')args.splice(envIndex,2)
if(args.some(x=>/^--(environment|on|pairing-code|terminal)(=|$)/.test(x)))throw Error('仅允许本机 DSH')
const si=args.indexOf('--audit-sheets')
const sheets=si<0?[]:(args.splice(si,2)[1]||'').split(',')
const pi=args.indexOf('--audit-policy')
const policy=pi<0?'':args.splice(pi,2)[1]
if(pi>=0&&!['CAS','EAS','SCAS'].includes(policy))throw Error('制度代码错误')
if(!args.includes('--print-only')&&task==='编制'&&!policy)throw Error('编制必须指定 --audit-policy CAS/EAS/SCAS')
let instruction=''
if(sheets.length){
 const check=spawnSync('python',['-X','utf8','-B',fileURLToPath(new URL('./donglin.py',import.meta.url)),'check',...sheets,...(policy?['--policy',policy]:[])],{encoding:'utf8'})
 if(check.status!==0)throw Error(check.stdout||check.stderr||'逐表检查失败')
 instruction='\n按下列范围只读取数，只交差异、证据索引、待核验事项及拟写单元格，禁止直接写母版或共享项目簿。\n'+check.stdout
}
if(task==='编制'&&!instruction&&!args.includes('--print-only'))throw Error('编制任务缺少工作表')
instruction+='\nOPS-FOLDER-001 '+"新项目以 项目.json 的 layout=1.0 为准，按 https://lcnk1cczwgvp.feishu.cn/wiki/H47IwnQDJi0NcukuO6wcjlKdn1g 执行。旧项目保留原映射。历史记忆中的旧目录仅用于原项目追溯，不可套用到新项目。三簿在 4_项目承做/02_实质性底稿；草稿及回执在 0_协同工作区/8_协作草稿/实际任务号/。冲突停止写入，报负责人。"+' 只提交差异与引用，不直接修改共享簿。\n'
if(task==='函证')instruction+='\n读取 '+fileURLToPath(new URL('../skills/audit-letters/SKILL.md',import.meta.url))+'，按证据提取字段并复核，不得发函。'
const cmd=['orchestration','worker-start','--environment','local','--agent','dsh','--model',JSON.stringify(['opencode-go',id]),'--effort',effort,...args]
if(args.includes('--print-only')&&instruction)console.error(instruction)
if(args.includes('--print-only'))console.log(JSON.stringify(cmd.filter(x=>x!=='--print-only')))
else {
 if(!args.includes('--spec-file')||!args.includes('--worktree'))throw Error('需指定 --worktree 与 --spec-file')
 if(task==='编制'&&!instruction)throw Error('编制任务需要 --audit-sheets 主/A6,主/D1')
 let dir
 try{
 if(instruction){
  if(args.filter(x=>/^--spec-file(=|$)/.test(x)).length!==1)throw Error('只能指定一份作业单')
  const index=cmd.indexOf('--spec-file')+1
  const text=readFileSync(cmd[index],'utf8')
  dir=mkdtempSync(join(tmpdir(),'audit-spec-'))
  cmd[index]=join(dir,'task.md')
  writeFileSync(cmd[index],text+instruction,{flag:'wx'})
 }
 const r=spawnSync(process.env.ORCA_CLI_COMMAND||'orca',cmd,{stdio:'inherit',shell:false})
 if(r.error)throw r.error
 process.exitCode=r.status??1
 }finally{if(dir)rmSync(join(dir,'task.md'),{force:true})}
}
