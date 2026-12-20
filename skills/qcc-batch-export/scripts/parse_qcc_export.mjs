#!/usr/bin/env node
// 解析企查查“批量查询-企业基础工商信息”导出 xlsx → 关键列 + 核对 CSV。
// 用法：node parse_qcc_export.mjs <导出.xlsx> [输出目录]
// 依赖 tb-import.mjs（纯 Node）：用环境变量 PINE_CORE 指向该文件的本地路径（必填）。
import { readFileSync, writeFileSync, existsSync, mkdirSync } from 'node:fs'

const corePath = process.env.PINE_CORE
if (!corePath) {
  console.error('缺少环境变量 PINE_CORE：请指向 tb-import.mjs 的本地路径')
  process.exit(2)
}
const core = 'file:///' + corePath.replace(/\\/g, '/').replace(/^\/+/, '')
const { openWorkbook, readSheetRows } = await import(core)

const [src, outDir] = process.argv.slice(2)
if (!src || !existsSync(src)) { console.error('缺少导出文件或路径不存在：' + src); process.exit(2) }

const wb = openWorkbook(src)
const rows = [...readSheetRows(wb, wb.sheetNames[0]).entries()].sort((a, b) => a[0] - b[0])
let headerRow = 0
const header = {}
for (const [rn, cells] of rows) {
  const map = Object.fromEntries([...cells.entries()].map(([k, v]) => [k, String(v.value ?? '')]))
  if (Object.values(map).includes('企业名称') && Object.values(map).some(v => /统一社会信用代码/.test(v))) {
    headerRow = rn; Object.assign(header, map); break
  }
}
if (!headerRow) { console.error('未找到表头行（需含“企业名称”“统一社会信用代码”）'); process.exit(3) }
const colOf = name => Object.entries(header).find(([, v]) => v === name)?.[0] ?? null
const want = ['原文件导入名称', '企业名称', '匹配方式', '登记状态', '法定代表人', '统一社会信用代码', '曾用名', '企业规模', '登记机关', '所属省份', '所属城市', '企业地址']
const cols = want.map(colOf)
const recs = []
for (const [rn, cells] of rows) {
  if (rn <= headerRow) continue
  const vals = cols.map(c => c ? String(cells.get(c)?.value ?? '').replace(/[",\r\n]/g, ' ') : '')
  if (!vals[0] && !vals[1]) continue
  recs.push(vals)
}
const outBase = outDir || '.'
mkdirSync(outBase, { recursive: true })
const outCsv = outBase + '/企查查核对表.csv'
writeFileSync(outCsv, '\ufeff' + [want, ...recs].map(r => r.join(',')).join('\r\n'), 'utf8')
writeFileSync(outBase + '/qcc-export-rows.json', JSON.stringify({ headerRow, want, cols, recs }, null, 2), 'utf8')

console.log(`解析 ${recs.length} 家企业 → ${outCsv}`)
console.log('列：' + want.join(' | '))
recs.forEach((r, i) => console.log(`${i + 1}. ${r.slice(0, 7).join(' / ')}`))
// 并户线索：曾用名匹配 / 匹配失败
const clues = recs.map((r, i) => ({ r, i })).filter(({ r }) => /曾用名匹配|失败|未匹配/.test(r[2] || ''))
if (clues.length) {
  console.log('\n并户/异常线索（需人工确认同一主体，勿自动并户）：')
  clues.forEach(({ r }) => console.log(` - ${r[0]} → ${r[1]}（${r[2]}；曾用名:${r[6] || '-'}）`))
}