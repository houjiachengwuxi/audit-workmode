// 02 批量查询：进批量页→填企业名单→提交→读匹配结果（含“曾用名匹配”证据）。
import { loadConfig, openSpace, readNames } from './_lib.mjs'
const cfg = loadConfig()
const names = readNames(cfg)
if (!names.length) throw new Error("名单为空，检查 namesFile")
const task = await openSpace(cfg)
const page = task.page("p1") || (await task.pages())[0]
await page.goto("https://www.qcc.com/web/project/batchSearch", { waitUntil: "domcontentloaded", timeout: 60000 })
await page.waitForTimeout(2500)
// 文本框（占位含“企业名称/统一社会信用代码”）
const ta = await page.evaluate(() => {
  const box = [...document.querySelectorAll("textarea")].find(e => e.offsetParent !== null)
  if (!box) return null
  box.focus(); return true
})
if (!ta) throw new Error("未找到批量输入 textarea，页面结构可能变化")
await page.evaluate((txt) => {
  const box = [...document.querySelectorAll("textarea")].find(e => e.offsetParent !== null)
  const setter = Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype, "value").set
  setter.call(box, txt)
  box.dispatchEvent(new Event("input", { bubbles: true }))
}, names.join("\n"))
await page.waitForTimeout(800)
// 点“开始查询”
const started = await page.evaluate(() => {
  const b = [...document.querySelectorAll("button,div,span")].find(e => e.textContent.trim() === "开始查询" && e.offsetParent !== null)
  if (b) { b.click(); return true } return false
})
console.log({ count: names.length, started })
await page.waitForTimeout(4000)
// 读匹配结果
const res = await page.evaluate(() => {
  const t = (document.body.innerText || "").replace(/\s+/g, " ")
  const ok = (t.match(/匹配成功\D*(\d+)/) || [])[1]
  const fail = (t.match(/匹配失败\D*(\d+)/) || [])[1]
  const dup = (t.match(/其中\D*(\d+)\D*重复/) || [])[1]
  const former = [...document.querySelectorAll("a,div,span")].map(e => e.textContent.trim()).filter(x => /曾用名匹配/.test(x)).slice(0, 20)
  const failed = [...document.querySelectorAll("a,div,span")].map(e => e.textContent.trim()).filter(x => /未匹配到相关境内企业/.test(x)).slice(0, 20)
  return { url: location.href, ok, fail, dup, former, failed }
})
console.log("MATCH:", JSON.stringify(res, null, 2))
console.log(res.url.includes("batch/list") ? "已进入结果页，可运行 03_submit_export.mjs" : "可能未提交，检查页面")