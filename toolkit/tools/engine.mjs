#!/usr/bin/env node
// engine.mjs — 审计引擎（workbench 本地 API）唯一调用入口
//
// 存在理由：bot 不该直接 curl。这里统一三件事——
//   ① 握手：每次先 /api/ping，校验 api_version + source 与预期一致（防串公司账套）
//   ② 折叠：把 {ok,data} 信封摊平，truncated 显式报「未取全」
//   ③ 断言：勾稽"通过"但资产总计=0 属空表假通过，直接判失败（AGENTS.md 硬约束 16：静默降级即缺陷）
//
// 用法：
//   node engine.mjs ping     [--port 8785]
//   node engine.mjs health   [--port] [--source <账套路径>]
//   node engine.mjs accounts [--port] [--source] [--code 1122] [--level leaf] [--limit 50]
//   node engine.mjs detail   --code 1122 --period 2025-12 [--port] [--source]
//   node engine.mjs statements [--system 企业会计准则] [--port] [--source]
//   node engine.mjs recon    [--port] [--source]
//   node engine.mjs wp-index [--port] [--source]
//   node engine.mjs wp-item  --id 1122 [--port] [--source]
//   node engine.mjs raw      --path /api/ledger/periods [--port] [--source]
//
// 退出码：0 正常 / 2 参数或网络错 / 3 信封 ok=false / 4 断言失败（含空表假通过）
import { argv, exit } from "node:process";

const A = argv.slice(2);
const cmd = A[0];
const arg = (k, d = null) => { const i = A.indexOf(`--${k}`); return i >= 0 ? A[i + 1] : d; };
const has = (k) => A.includes(`--${k}`);
// 端口可由环境变量指定：同一台机器上不同项目各占一个端口，避免"连错账套"
const PORT = arg("port", process.env.REA_WB_PORT || "8785");
const BASE = `http://127.0.0.1:${PORT}`;
const EXPECT_VERSION = arg("expect-version", "2026-11-20.5");

const fail = (msg, code = 2) => { console.error(`[engine] ${msg}`); exit(code); };
const num = (v) => (typeof v === "number" ? v : Number(v) || 0);

async function call(path, { source = null, timeout = 120000 } = {}) {
  const u = new URL(BASE + path);
  if (source) u.searchParams.set("source", source);
  let res;
  try {
    res = await fetch(u, { signal: AbortSignal.timeout(timeout) });
  } catch (e) { fail(`请求失败 ${u.pathname}: ${e.message}`); }
  const txt = await res.text();
  let j;
  try { j = JSON.parse(txt); } catch { fail(`非 JSON 响应 (${res.status}): ${txt.slice(0, 200)}`); }
  if (!j.ok) fail(`引擎拒绝（${res.status}）: ${j.error ?? ""} ${j.hint ?? ""}`, 3);
  return { data: j.data ?? j, status: res.status };
}

// ① 握手：版本 + 账套一致性
async function handshake(source) {
  const { data } = await call("/api/ping", { timeout: 8000 });
  if (!data.pong) fail("ping 无 pong：端口上不是审计引擎，或服务异常");
  if (EXPECT_VERSION && data.api_version !== EXPECT_VERSION)
    fail(`api_version 不符：期望 ${EXPECT_VERSION}，实际 ${data.api_version}（换端口起新实例，不要凑合复用）`);
  if (source) {
    const norm = (s) => String(s).replace(/\\/g, "/").toLowerCase();
    if (norm(data.source) !== norm(source))
      fail(`账套不符！引擎连的是\n  ${data.source}\n而你要的是\n  ${source}\n（防串账，拒绝继续）`);
  }
  return data;
}

const printJson = (o) => console.log(JSON.stringify(o, null, 2));

// ③ 空表假通过断言
function assertStatementsUsable(d) {
  const chk = d.check ?? {};
  const bs = chk["资产负债表-期末"] ?? null;
  const bsY = chk["资产负债表-年初"] ?? null;
  const zero = (x) => !x || (num(x["资产总计"]) === 0 && num(x["负债和所有者权益总计"]) === 0);
  const rows = Array.isArray(d.rows) ? d.rows.length : 0;
  if (bs && bs["通过"] === true && zero(bs)) {
    fail(`空表假通过：制度「${chk["制度"] ?? "?"}」下资产负债表期末 资产总计=0、负债权益=0，"通过"无意义。\n` +
         `  这类账套需先确认科目体系与制度模板的映射；不要据此出任何金额结论。`, 4);
  }
  if (bs && bs["通过"] === false) {
    console.error(`[engine] ⚠ 勾稽未通过：期末差异 ${num(bs["差异"]).toLocaleString()}，年初差异 ${num(bsY?.["差异"]).toLocaleString()}`);
    console.error(`[engine]   先看 attrs.catch_all_accounts 里被兜底归集的科目，再试 --system 换制度。`);
  }
  return { rows, passed: bs?.["通过"] ?? null, diff: num(bs?.["差异"]) };
}

const handlers = {
  async ping() {
    const d = await handshake(arg("source"));
    printJson({ port: PORT, api_version: d.api_version, source: d.source, code_fingerprint: d.code_fingerprint });
  },

  async health() {
    const src = arg("source");
    await handshake(src);
    const { data } = await call("/api/health", { source: src });
    printJson({
      service: data.service, api_version: data.api_version, input_kind: data.input_kind,
      ledger_ready: data.ledger_ready, workpaper_registry_total: data.workpaper_registry_total,
      out_root: data.out_root, source: data.source, snapshot: data.snapshot,
    });
  },

  async accounts() {
    const src = arg("source"); await handshake(src);
    const q = new URLSearchParams();
    for (const k of ["code", "level", "limit", "period"]) if (arg(k)) q.set(k, arg(k));
    const { data } = await call(`/api/ledger/accounts?${q}`, { source: src });
    printJson({ total: data.total, returned: data.returned, truncated: data.truncated,
      note: data.truncated ? "⚠ 未取全，请收窄 code/limit 后重取" : undefined,
      columns: data.columns, rows: data.rows });
  },

  async detail() {
    const src = arg("source"); await handshake(src);
    if (!arg("code")) fail("缺 --code（不猜科目）");
    const q = new URLSearchParams({ code: arg("code") });
    if (arg("period")) q.set("period", arg("period"));
    if (arg("limit")) q.set("limit", arg("limit"));
    const { data } = await call(`/api/ledger/detail?${q}`, { source: src });
    printJson({ total: data.total, returned: data.returned, truncated: data.truncated,
      note: data.truncated ? "⚠ 未取全" : undefined, columns: data.columns, rows: data.rows });
  },

  async statements() {
    const src = arg("source"); await handshake(src);
    const q = new URLSearchParams();
    if (arg("system")) q.set("system", arg("system"));
    if (arg("basis")) q.set("basis", arg("basis"));
    const { data } = await call(`/api/statements?${q}`, { source: src });
    const verdict = assertStatementsUsable(data);
    printJson({ system: data.check?.["制度"], rows: verdict.rows, passed: verdict.passed, diff: verdict.diff,
      check: data.check, attrs: data.attrs });
  },

  async recon() {
    const src = arg("source"); await handshake(src);
    const { data } = await call("/api/recon/checklist", { source: src });
    const f = data.findings ?? [];
    const by = f.reduce((m, x) => (m[x.status ?? x.severity ?? "?"] = (m[x.status ?? x.severity ?? "?"] ?? 0) + 1, m), {});
    printJson({ system: data.system, findings_total: f.length, by_status: by, findings: f.slice(0, 30) });
  },

  async "wp-index"() {
    const src = arg("source"); await handshake(src);
    const { data } = await call("/api/workpaper/index", { source: src });
    const n = (data.items ?? []).length;
    printJson({ registry_total: data.registry_total ?? 0, items: n,
      note: n === 0 ? "⚠ 该账套无底稿层（.ecpa/.xml 常见）——底稿须走东林模板体系，不是缺陷" : undefined,
      first: (data.items ?? []).slice(0, 10) });
  },

  async "wp-item"() {
    const src = arg("source"); await handshake(src);
    if (!arg("id")) fail("缺 --id（底稿索引号，如 1122 或 A6-2）");
    const { data } = await call(`/api/workpaper/item?id=${encodeURIComponent(arg("id"))}`, { source: src });
    printJson(data);
  },

  async raw() {
    const src = arg("source"); await handshake(src);
    if (!arg("path")) fail("缺 --path（如 /api/ledger/periods）");
    const { data } = await call(arg("path"), { source: src });
    printJson(data);
  },

  help() {
    console.log(`engine.mjs — 审计引擎调用入口（握手 + 折叠 + 断言）

  node engine.mjs ping       [--port 8785] [--expect-version 2026-11-20.5]
  node engine.mjs health     [--source <账套绝对路径>]
  node engine.mjs accounts   [--code 1122] [--level leaf] [--limit 50]
  node engine.mjs detail     --code 1122 [--period 2025-12] [--limit 100]
  node engine.mjs statements [--system 企业会计准则] [--basis audited]
  node engine.mjs recon
  node engine.mjs wp-index
  node engine.mjs wp-item    --id 1122
  node engine.mjs raw        --path /api/ledger/periods

  统一选项：--port（默认 8785）、--source（传则强制校验账套一致）、--expect-version
  退出码：0 正常 · 2 参数/网络 · 3 引擎 ok=false · 4 断言失败（含"空表假通过"）`);
  },
};

const fn = handlers[cmd];
if (!fn) { handlers.help(); exit(cmd ? 1 : 0); }
fn().catch((e) => fail(e?.stack ?? String(e), 2));
