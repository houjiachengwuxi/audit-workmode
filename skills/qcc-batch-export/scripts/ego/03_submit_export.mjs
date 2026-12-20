// 03 提交导出：点“导出全部”→保持默认(VIP全勾/SVIP不勾)→点“导出”。仅提交申请。
import { loadConfig, openSpace } from './_lib.mjs'
const cfg = loadConfig()
const task = await openSpace(cfg)
const page = task.page("p1") || (await task.pages())[0]
// 打开字段弹窗
await page.click("loc=role:button[name='导出全部']", { label: "打开导出弹窗" }).catch(async () => {
  await page.evaluate(() => { const b = [...document.querySelectorAll("button")].find(e => e.textContent.trim() === "导出全部"); b && b.click() })
})
await page.waitForTimeout(1500)
// 校验：SVIP 区必须未勾；若被勾则取消，避免付费墙
const guard = await page.evaluate(() => {
  const all = [...document.querySelectorAll("*")].filter(e => e.children.length === 0 && e.textContent.trim() === "SVIP权益字段")
  const hdr = all[0]; if (!hdr) return { svipHeader: false }
  const y = hdr.getBoundingClientRect().y
  let unchecked = 0
  ;[...document.querySelectorAll("input[type=checkbox]")].forEach(b => {
    if (b.offsetParent && b.getBoundingClientRect().y > y && b.checked) { b.click(); unchecked++ }
  })
  return { svipHeader: true, unchecked }
})
console.log("SVIP_GUARD:", JSON.stringify(guard))
// 点弹窗内“导出”
const clicked = await page.evaluate(() => {
  const btns = [...document.querySelectorAll("button,[class*='btn']")].filter(e => e.textContent.trim() === "导出" && e.offsetParent !== null)
  if (btns.length) { btns[btns.length - 1].click(); return btns.length }
  return 0
})
await page.waitForTimeout(2000)
const paywall = await page.evaluate(() => /成为SVIP|解锁营业收入|开通SVIP/.test(document.body.innerText || ""))
console.log({ clicked, paywall })
if (paywall) console.log("出现付费墙：关闭后重跑，勿勾 SVIP")
else console.log("导出申请已提交，后台生成中。运行 04_download_records.mjs 取件")