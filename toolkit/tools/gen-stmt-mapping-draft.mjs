#!/usr/bin/env node
// gen-stmt-mapping-draft.mjs — 生成"科目→报表项目"映射草案
//
// 为什么是这个形态：照 9.3_REA 既有约定，不新造 schema——
//   · `mapping.draft.json`（06_test\43_…\03_outputs）给的是 draft + 逐格重算复核 + writable:false
//   · `reclass_suggestions.json` 给的是 adjust_or_not:false + requires_human_review:true + evidence
//   · `statement_patches.json` 给的是 catch_all_scopes（按类别+代码区间兜底）
// 本脚本只产「草案」：confidence=draft、requires_human_review=true、writable=false。
// 未经人工确认前，任何一条都不得用于出表或填底稿（AGENTS.md 硬约束 6）。
//
// 用法：node gen-stmt-mapping-draft.mjs --port 8785 --out <dir> [--system <制度>]
import { writeFileSync, mkdirSync } from "node:fs";
import { join } from "node:path";
import { argv, exit } from "node:process";

const A = argv.slice(2);
const arg = (k, d = null) => { const i = A.indexOf(`--${k}`); return i >= 0 ? A[i + 1] : d; };
const PORT = arg("port", "8785");
const OUT = arg("out", ".");
const SYSTEM = arg("system") ?? null;
const BASE = `http://127.0.0.1:${PORT}`;

const num = (v) => (typeof v === "number" ? v : Number(v) || 0);

async function j(path) {
  const u = new URL(BASE + path);
  const r = await fetch(u, { signal: AbortSignal.timeout(120000) });
  const t = await r.json();
  if (!t.ok) { console.error(`[draft] 引擎拒绝：${t.error}`); exit(3); }
  return t.data ?? t;
}

// 按科目名关键词给候选报表项目（只给候选，不替人拍板）
const HINTS = [
  [/银行存款|库存现金|现金|其他货币资金/, "货币资金"],
  [/应收票据/, "应收票据"],
  [/应收账款/, "应收账款"],
  [/预付/, "预付款项"],
  [/其他应收/, "其他应收款"],
  [/存货|原材料|库存商品|在产品|周转材料|发出商品|委托加工/, "存货"],
  [/长期股权投资/, "长期股权投资"],
  [/固定资产|累计折旧|固定资产清理/, "固定资产"],
  [/使用权资产/, "使用权资产"],
  [/累计摊销/, "无形资产"],
  [/无形资产/, "无形资产"],
  [/长期待摊/, "长期待摊费用"],
  [/递延所得税资产/, "递延所得税资产"],
  [/应付票据/, "应付票据"],
  [/应付账款/, "应付账款"],
  [/预收|合同负债/, "预收款项"],
  [/应付职工薪酬/, "应付职工薪酬"],
  [/应交税费|应交税金/, "应交税费"],
  [/其他应付款/, "其他应付款"],
  [/短期借款/, "短期借款"],
  [/长期借款/, "长期借款"],
  [/租赁负债/, "租赁负债"],
  [/递延所得税负债/, "递延所得税负债"],
  [/实收资本|股本/, "实收资本（或股本）"],
  [/资本公积/, "资本公积"],
  [/盈余公积/, "盈余公积"],
  [/未分配利润|本年利润/, "未分配利润"],
];
const suggest = (name) => (HINTS.find(([re]) => re.test(name ?? "")) ?? [null, null])[1];

const acc = await j("/api/ledger/accounts");
const rows = acc.rows ?? [];
const byCode = new Map(rows.map((r) => [String(r["科目编码"]), r]));

const q = SYSTEM ? `?system=${encodeURIComponent(SYSTEM)}` : "";
const st = await j(`/api/statements${q}`);
const bs = st.balance_sheet ?? {};
const catchAll = bs.catch_all ?? {};

const items = [];
for (const [bucket, codes] of Object.entries(catchAll)) {
  for (const code of (Array.isArray(codes) ? codes : [codes])) {
    const c = String(code);
    const r = byCode.get(c);
    const name = r?.["科目名称"] ?? "(账套中无此科目)";
    const net = r ? num(r["期末借方"]) - num(r["期末贷方"]) : 0;
    items.push({
      account_code: c,
      account_name: name,
      current_bucket: bucket,                    // 现在被兜底归到哪个"
      suggested_item: suggest(name),             // 候选标准报表项目（可能为 null）
      amount_ending: +net.toFixed(2),
      confidence: "draft",
      writable: false,
      requires_human_review: true,
      adjust_or_not: false,
      reason: `科目 ${c} ${name} 未命中「${bs.system ?? SYSTEM ?? "当前制度"}」模板，被兜底归入「${bucket}」；按名称给出候选报表项目，待人工确认`,
      evidence: `账套 balances 叶子科目期末余额（借-贷）；来源 /api/ledger/accounts + /api/statements.catch_all`,
    });
  }
}

const doc = {
  schema: "auditpine.stmt-mapping-draft@1",
  note: "草案；writable=false / adjust_or_not=false / requires_human_review=true。未经人工逐条确认，不得用于出表或填底稿。",
  generated_at: new Date().toISOString(),
  engine: { port: PORT, system: bs.system ?? SYSTEM ?? "(引擎默认)", source: acc.source ?? null },
  stats: {
    科目总数: rows.length,
    兜底科目数: items.length,
    有候选: items.filter((x) => x.suggested_item).length,
    无候选: items.filter((x) => !x.suggested_item).length,
    兜底分组: Object.fromEntries(Object.entries(catchAll).map(([k, v]) => [k, (Array.isArray(v) ? v : [v]).length])),
  },
  items,
};
mkdirSync(OUT, { recursive: true });
const f = join(OUT, "stmt_mapping.draft.json");
writeFileSync(f, JSON.stringify(doc, null, 2) + "\n", "utf8");
console.log(JSON.stringify({ written: f, ...doc.stats, system: doc.engine.system }, null, 2));
