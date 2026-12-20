// 01 登录检测：新建/复用空间，打开企查查首页，判断会员登录态。
// 运行：ego-browser nodejs -e "await import('file:///<abs>/scripts/ego/01_login_check.mjs')"
import { loadConfig, openSpace, saveConfig } from './_lib.mjs'
const cfg = loadConfig()
const task = await openSpace(cfg)
const page = task.page("p1") || (await task.pages())[0] || await task.adopt((await task.tabs())[0].page)
await page.goto("https://www.qcc.com/", { waitUntil: "domcontentloaded", timeout: 60000 })
await page.waitForTimeout(2500)
const login = await page.evaluate(() => {
  const t = (document.body.innerText || "").slice(0, 5000)
  const loggedIn = /天后到期|个人中心|我的关注|会员|VIP|去续费/.test(t) && !/扫码登录|手机号登录/.test(t)
  const user = (t.match(/([\u4e00-\u9fa5]{2,4})\s*已陪伴/) || [])[1] || ""
  return { loggedIn, user, url: location.href }
})
console.log("SPACE_ID:", task.spaceId)
console.log("LOGIN:", JSON.stringify(login))
if (!login.loggedIn) {
  console.log("未检测到登录态。请在 ego-lite 里登录企查查会员后回复 continue，脚本将 handOff。")
  await task.handOff()
} else {
  console.log("已登录，可运行 02_batch_query.mjs")
}