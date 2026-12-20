// 04 下载记录取件：进下载记录→接口定位最新 status=2 记录→勾选行→批量下载（文件落 Downloads）。
import { loadConfig, openSpace, saveConfig } from './_lib.mjs'
const cfg = loadConfig()
const task = await openSpace(cfg)
const page = task.page("p1") || (await task.pages())[0]
const since = new Date(Date.now() - 60_000).toISOString()
await page.goto("https://www.qcc.com/web/user/download?type=1", { waitUntil: "domcontentloaded", timeout: 60000 }).catch(() => {})
await page.waitForTimeout(3000)
// 接口定位最新生成成功的“批量查询”记录
const rec = await page.evaluate(async () => {
  const r = await fetch("/api/userCenter/getDownloadList?type=1&page=1&pageSize=20", { headers: { accept: "application/json", "x-requested-with": "XMLHttpRequest" } }).then(x => x.json()).catch(() => null)
  const list = (r && r.data && r.data.list) || []
  const hit = list.find(x => x.status === 2 && /批量查询/.test(x.searchkey || "")) || list.find(x => x.status === 2)
  return hit ? { id: hit.id, searchkey: hit.searchkey, createdate: hit.createdate, companynumber: hit.companynumber } : null
})
console.log("RECORD:", JSON.stringify(rec))
if (!rec) { console.log("下载记录里暂无生成成功项，稍后重跑本脚本"); }
else {
  // 按 createdate 定位行，勾选 → 批量下载
  const date = (rec.createdate || "").slice(11, 19)
  await page.evaluate((d) => {
    const rows = [...document.querySelectorAll("tr,[class*='row'],li")]
    const row = rows.find(r => d && (r.innerText || "").includes(d) && /批量查询/.test(r.innerText || ""))
    const cb = row && row.querySelector("input[type=checkbox]"); if (cb && !cb.checked) cb.click()
  }, date)
  await page.waitForTimeout(600)
  const bpos = await page.evaluate(() => {
    const b = [...document.querySelectorAll("a,button,span,div")].find(e => e.textContent.trim() === "批量下载" && e.offsetParent !== null)
    if (!b) return null; const r = b.getBoundingClientRect(); return { x: Math.round(r.x + r.width / 2), y: Math.round(r.y + r.height / 2) }
  })
  if (bpos) { await page.mouse.click(bpos.x, bpos.y, { label: "批量下载" }); console.log("已点批量下载") }
  else {
    // 回退：点行内 ↓ 图标
    const ipos = await page.evaluate((d) => {
      const rows = [...document.querySelectorAll("tr,[class*='row'],li")]
      const row = rows.find(r => d && (r.innerText || "").includes(d) && /批量查询/.test(r.innerText || ""))
      const ic = row && row.querySelector("[class*='icon_xiazai']"); const a = ic && (ic.closest("a") || ic)
      if (!a) return null; const r = a.getBoundingClientRect(); return { x: Math.round(r.x + r.width / 2), y: Math.round(r.y + r.height / 2) }
    }, date)
    if (ipos) await page.mouse.click(ipos.x, ipos.y, { label: "点下载图标" })
    else console.log("未定位到下载控件，请在页面上手动点该记录下载")
  }
  saveConfig({ downloadedSince: since })
  console.log("运行 wait_download.mjs 轮询 Downloads 落盘")
}