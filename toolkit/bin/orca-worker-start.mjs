#!/usr/bin/env node
// orca-worker-start.mjs —— 派发 Orca worker 时：模型/API 继承 bot，思考强度由 bot 自己写
//
// 用法（其余参数原样传给 `orca orchestration worker-start`）：
//   node orca-worker-start.mjs --agent dsh --worktree current --spec-file <file> --json
//   node orca-worker-start.mjs --agent dsh ... --effort max        # bot 自行指定 worker 的思考强度
//   node orca-worker-start.mjs --print-only --agent dsh ...        # 只打印将执行的命令
//
// 规则：
//   - 调用方显式给了 --model 时不覆盖（尊重显式选择）；
//   - 否则自动补 --model = 该 bot 的 launch.model（模型+provider，即 API 通道一起继承）；
//   - 思考强度（--effort）**不由本脚本注入**：调用方写了就原样带过去（--effort 会被一并传给
//     worker-start；如果调用方只写了 --effort 没写 --model，脚本会补上 --model，保证合法）；
//     没写则交给 Orca/dsh 用模型默认值。
//
// 模型解析顺序（只读，不改任何配置）：
//   1) ORCA_AGENT_SESSION_ID 属于某个 bot 的 chat → 该 bot 的 launch.model（profile-state.db botsNewerAgents）
//   2) 否则 → 当前 Orca 会话记录的 options.model（agent_session_records）
//   3) 否则 → cwd 落在 ~/.orca/bots/bot-N → 该 bot 的 launch.model
import { spawnSync } from 'node:child_process'
import { DatabaseSync } from 'node:sqlite'
import { homedir } from 'node:os'
import { join } from 'node:path'

const argv = process.argv.slice(2)
const printOnly = argv.includes('--print-only')
const rest = argv.filter((a) => a !== '--print-only')

let hasModel = false
let hasEffort = false
for (const a of rest) {
  if (a === '--model' || a.startsWith('--model=')) hasModel = true
  if (a === '--effort' || a.startsWith('--effort=')) hasEffort = true
}

const CLI = process.env.ORCA_CLI_COMMAND || 'orca'
const APPDATA = process.env.APPDATA || join(homedir(), 'AppData', 'Roaming')
const PROFILE_DB = process.env.ORCA_PROFILE_DB || join(APPDATA, 'orca', 'profiles', 'local-default', 'profile-state.db')
const SESSION_DB = process.env.ORCA_SESSION_DB || join(APPDATA, 'orca', 'agent-session-domain.db')

function loadBots() {
  try {
    const db = new DatabaseSync(PROFILE_DB, { readOnly: true })
    const r = db.prepare("select payload from profile_state_documents where domain='botsNewerAgents'").get()
    db.close()
    return r ? JSON.parse(r.payload) : []
  } catch { return [] }
}
function botChats(name) {
  const res = spawnSync(CLI, ['bot', 'chats', '--bot', name, '--json'], { encoding: 'utf8', timeout: 20000 })
  if (res.status !== 0 || !res.stdout) return []
  try {
    const j = JSON.parse(res.stdout.replace(/^\uFEFF/, ''))
    const arr = j.result?.chats || j.chats || []
    return arr.map((c) => c.id).filter(Boolean)
  } catch { return [] }
}

let model = null
let source = null
const sid = process.env.ORCA_AGENT_SESSION_ID

// 1) sessionId → bot → bot 的 launch.model
if (sid) {
  const bots = loadBots()
  for (const b of bots) {
    const chats = botChats(b.name)
    if (chats.includes(sid)) {
      model = b.launch?.model || null
      source = `bot-launch:${b.folder || b.name}`
      break
    }
  }
}

// 2) 当前 Orca 会话记录的 options.model
if (!model && sid) {
  try {
    const db = new DatabaseSync(SESSION_DB, { readOnly: true })
    const row = db.prepare('select record_json from agent_session_records where session_id = ?').get(sid)
    db.close()
    if (row) {
      const rec = JSON.parse(row.record_json)
      const o = rec.options || {}
      if (o.model) { model = o.model; source = 'session-record:' + rec.sessionId.slice(0, 8) }
    }
  } catch (e) { console.error('[orca-worker-start] warn: read session record failed:', String(e).slice(0, 160)) }
}

// 3) cwd 落在 ~/.orca/bots/bot-N → 该 bot 的 launch.model
if (!model) {
  try {
    const bots = loadBots()
    const cwd = process.cwd().replace(/\\+$/, '').toLowerCase()
    const hit = bots.find((b) => b.folder && cwd.endsWith('\\' + b.folder.toLowerCase()))
    if (hit?.launch?.model) { model = hit.launch.model; source = 'bot-launch-by-cwd:' + hit.folder }
  } catch {}
}

const finalArgs = ['orchestration', 'worker-start', ...rest]
const injected = []
if (!hasModel && model) {
  finalArgs.push('--model', model)
  injected.push('--model', model)
}

if (printOnly) {
  console.log('[orca-worker-start] resolved model source:', source, '| model:', model)
  console.log('[orca-worker-start] injected:', JSON.stringify(injected), '| caller effort:', hasEffort ? '(as passed)' : '(none: model default)')
  console.log('[orca-worker-start] command:', JSON.stringify([CLI, ...finalArgs]))
  process.exit(0)
}

const res = spawnSync(CLI, finalArgs, { stdio: 'inherit', shell: false })
process.exit(res.status ?? 1)
