// 轮询下载目录，直到匹配 fileMatch 且晚于 downloadedSince 的 xlsx 落盘且大小稳定。
// 用法：node wait_download.mjs [--dir <Downloads>] [--match 企查查] [--since <ISO>] [--timeout 120]
import { readFileSync, readdirSync, statSync, existsSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { dirname, join } from 'node:path'

const SCRIPTS = dirname(fileURLToPath(import.meta.url))
function cfg() { try { return JSON.parse(readFileSync(join(SCRIPTS, 'qcc.config.json'), 'utf8')) } catch { return {} } }
const c = cfg()
const arg = (k, d) => { const i = process.argv.indexOf('--' + k); return i > 0 ? process.argv[i + 1] : d }
const dir = arg('dir', c.downloadDir || (process.env.USERPROFILE + '/Downloads'))
const match = arg('match', c.fileMatch || '企查查')
const since = arg('since', c.downloadedSince || new Date(Date.now() - 5 * 60_000).toISOString())
const timeoutSec = Number(arg('timeout', 120))
const sinceMs = Date.parse(since)

function candidates() {
  if (!existsSync(dir)) return []
  return readdirSync(dir)
    .filter(n => /\.xlsx?$/i.test(n) && n.includes(match))
    .map(n => { const p = join(dir, n); const st = statSync(p); return { p, n, size: st.size, mtime: st.mtimeMs } })
    .filter(f => f.mtime >= sinceMs - 1000)
    .sort((a, b) => b.mtime - a.mtime)
}
const t0 = Date.now()
let last = null
while (Date.now() - t0 < timeoutSec * 1000) {
  const list = candidates()
  if (list.length) {
    const top = list[0]
    if (last && last.p === top.p && last.size === top.size && top.size > 0) {
      console.log("DOWNLOADED:", JSON.stringify({ path: top.p, size: top.size, name: top.n }))
      process.exit(0)
    }
    last = top
  }
  await new Promise(r => setTimeout(r, 1500))
}
console.log("TIMEOUT 未发现新落盘的企查查 xlsx。dir=" + dir + " match=" + match + " since=" + since)
console.log("现有匹配文件:", JSON.stringify(candidates().map(f => f.n)))
process.exit(1)