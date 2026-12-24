#!/usr/bin/env node
// gates.mjs — 机器门禁：每条一个判定，退出码即结论
//
// 设计原则（来自 9.3_REA\AGENTS.md 硬约束 16「静默降级即缺陷」）：
//   bot 不能"觉得"通过。通过 = 某条命令退出码为 0，且证据字段有值。
//   "看起来对但其实是空表/空值"必须判 FAIL，不判 PASS。
//
// 用法：
//   node gates.mjs all   --source <账套> [--port 8785] [--workbook <xlsx>] [--master <xlsx>] [--min-coverage 0.95]
//   node gates.mjs handshake|ledger|statements|coverage|workpaper|readable|signoff ...
//
// 退出码：0 全过 / 5 有门禁未过 / 2 参数或网络错 / 3 引擎拒绝 / 6 前置缺失（skip 也算未过，用于 all）
import { existsSync, readFileSync } from "node:fs";
import { readFileSync as rf } from "node:fs";
import { basename } from "node:path";
import { argv, exit } from "node:process";

const A = argv.slice(2);
const cmd = A[0] ?? "all";
const arg = (k, d = null) => { const i = A.indexOf(`--${k}`); return i >= 0 ? A[i + 1] : d; };
const has = (k) => A.includes(`--${k}`);
// 端口可由环境变量指定（与 engine.mjs 同一约定）
const PORT = arg("port", process.env.REA_WB_PORT || "8785");
const BASE = `http://127.0.0.1:${PORT}`;
const SOURCE = arg("source");
const EXPECT_VERSION = arg("expect-version", "2026-11-20.5");
// 覆盖率阈值对齐工作区既有口径：`worklogs\2026-11-20\audit-prompt\…提示词.md` L219
// 「报表映射覆盖率（*.note，形如 `映射覆盖：99/185`）：低于 80% → 提示'报表项目可能不完整，需人工复核映射'」
// 需要更严时用 --min-coverage 上调，不要改这里。
// S-01：作业规范要求映射覆盖率 ≥95%。此前默认 80%，会让 85% 的映射被判"过"——
// 即 15% 的科目被兜底归集仍放行。默认取规范值，要放宽必须显式 --min-coverage 并留痕。
const MIN_COVERAGE = Number(arg("min-coverage", "0.95"));
const LEDGER_TOL = Number(arg("ledger-tol", "0.05"));

const num = (v) => (typeof v === "number" ? v : Number(v) || 0);
const norm = (s) => String(s ?? "").replace(/\\/g, "/").toLowerCase();

async function api(path, { timeout = 120000 } = {}) {
  const u = new URL(BASE + path);
  if (SOURCE) u.searchParams.set("source", SOURCE);
  let res;
  try { res = await fetch(u, { signal: AbortSignal.timeout(timeout) }); }
  catch (e) { return { ok: false, code: 2, error: `请求失败 ${u.pathname}: ${e.message}` }; }
  const txt = await res.text();
  let j; try { j = JSON.parse(txt); } catch { return { ok: false, code: 3, error: `非 JSON (${res.status})` }; }
  if (!j.ok) return { ok: false, code: 3, error: `引擎拒绝 ${res.status}: ${j.error ?? ""}` };
  return { ok: true, data: j.data ?? j };
}

// ---------- 各门禁 ----------
async function gHandshake() {
  const r = await api("/api/ping", { timeout: 8000 });
  if (!r.ok) return fail("handshake", r.error);
  const d = r.data;
  if (!d.pong) return fail("handshake", "端口上不是审计引擎（无 pong）");
  if (EXPECT_VERSION && d.api_version !== EXPECT_VERSION)
    return fail("handshake", `api_version 不符：期望 ${EXPECT_VERSION}，实际 ${d.api_version}`);
  if (SOURCE && norm(d.source) !== norm(SOURCE))
    return fail("handshake", `账套不符：引擎连的是 ${d.source}`);
  return pass("handshake", { api_version: d.api_version, source: d.source, code_fingerprint: d.code_fingerprint });
}

async function gLedger() {
  const r = await api("/api/ledger/accounts");
  if (!r.ok) return fail("ledger", r.error);
  const rows = r.data.rows ?? [];
  if (!rows.length) return fail("ledger", "科目余额表为空");
  const s = { qcj: 0, qcd: 0, fsj: 0, fsd: 0, qmj: 0, qmd: 0 };
  for (const x of rows) {
    s.qcj += num(x["期初借方"]); s.qcd += num(x["期初贷方"]);
    s.fsj += num(x["本期借方发生"]); s.fsd += num(x["本期贷方发生"]);
    s.qmj += num(x["期末借方"]); s.qmd += num(x["期末贷方"]);
  }
  const d = { 期初: +(s.qcj - s.qcd).toFixed(2), 发生: +(s.fsj - s.fsd).toFixed(2), 期末: +(s.qmj - s.qmd).toFixed(2) };
  const worst = Math.max(...Object.values(d).map(Math.abs));
  const ev = { accounts: rows.length, diffs: d, tolerance: LEDGER_TOL, 期初合计: s.qcj, 期末合计: s.qmj };
  if (worst > LEDGER_TOL) return fail("ledger", `借贷差 ${worst} > 容差 ${LEDGER_TOL}`, ev);
  return pass("ledger", ev);
}

async function gStatements() {
  const q = new URLSearchParams();
  if (arg("system")) q.set("system", arg("system"));
  if (arg("basis")) q.set("basis", arg("basis"));
  const r = await api(`/api/statements?${q}`);
  if (!r.ok) return fail("statements", r.error);
  const d = r.data, chk = d.check ?? {};
  const bs = chk["资产负债表-期末"], bsY = chk["资产负债表-年初"];
  if (!bs) return fail("statements", "无资产负债表结查结果");
  const ev = { system: chk["制度"] ?? arg("system") ?? "(默认)", 期末: bs, 年初: bsY,
               资产总计: num(bs["资产总计"]), 期末差异: num(bs["差异"]) };
  // 空表假通过：通过 且 两侧都是 0
  if (bs["通过"] === true && num(bs["资产总计"]) === 0 && num(bs["负债和所有者权益总计"]) === 0)
    return fail("statements", `空表假通过：制度「${ev.system}」下 资产总计=0、负债权益=0，"通过"无意义`, ev);
  if (bs["通过"] !== true) return fail("statements", `勾稽未通过：期末差 ${num(bs["差异"]).toLocaleString()}`, ev);
  if (num(bs["资产总计"]) === 0) return fail("statements", "资产总计为 0，视为空表", ev);
  return pass("statements", ev);
}

async function gCoverage() {
  const q = new URLSearchParams();
  if (arg("system")) q.set("system", arg("system"));
  const [st, acc] = await Promise.all([api(`/api/statements?${q}`), api("/api/ledger/accounts")]);
  if (!st.ok) return fail("coverage", st.error);
  if (!acc.ok) return fail("coverage", acc.error);
  const bsData = st.data.balance_sheet ?? {};
  // 引擎实际结构：data.balance_sheet.catch_all = { 报表项目: [科目编码...] }
  const catchAllObj = bsData.catch_all ?? st.data.attrs?.catch_all_accounts ?? null;
  const total = (acc.data.rows ?? []).length;
  if (!catchAllObj || typeof catchAllObj !== "object")
    return skipG("coverage", "引擎未返回 balance_sheet.catch_all，无法计算覆盖率（不臆造）", { total, bsKeys: Object.keys(bsData) });
  const codes = new Set();
  const byBucket = {};
  for (const [proj, arr] of Object.entries(catchAllObj)) {
    const list = Array.isArray(arr) ? arr : [arr];
    const clean = list.map((x) => (typeof x === "string" ? x : x?.code ?? x?.科目编码 ?? JSON.stringify(x)));
    clean.forEach((c) => codes.add(String(c)));
    byBucket[proj] = clean.length;
  }
  const n = codes.size;
  const coverage = total ? 1 - n / total : 0;
  const ev = {
    system: bsData.system ?? arg("system") ?? "(默认)",
    科目总数: total, 被兜底归集: n,
    覆盖率: +(coverage * 100).toFixed(2), 阈值: +(MIN_COVERAGE * 100).toFixed(0),
    兜底分布: byBucket, limits: st.data.limits ?? [],
    样例: [...codes].slice(0, 10),
  };
  if (coverage < MIN_COVERAGE) return fail("coverage", `映射覆盖率 ${ev.覆盖率}% < ${ev.阈值}%（${n}/${total} 个科目被兜底归集）`, ev);
  return pass("coverage", ev);
}

// ---------- xlsx 指纹与扫描（不依赖第三方库） ----------
function xlsxStats(path) {
  const buf = readFileSync(path);
  // 手工扫 ZIP 中央目录太脆；改用 inflate 计数不现实 → 只统计「未压缩可识别」指标：
  // 公式/合并的可靠计数需要解压，交给调用方用 Python；此处只做"大小 + 关键串"扫描。
  return { bytes: buf.length, path, name: basename(path) };
}

function scanMarkers(path) {
  const txt = readFileSync(path).toString("utf8");
  const markers = ["尚未编制", "待补", "TODO", "undefined", "NaN", "####", "（略）"];
  const hits = {};
  for (const m of markers) {
    const c = txt.split(m).length - 1;
    if (c) hits[m] = c;
  }
  return hits;
}

async function gWorkpaper() {
  const wb = arg("workbook");
  if (!wb) return skipG("workpaper", "未提供 --workbook，跳过（不算通过）");
  if (!existsSync(wb)) return fail("workpaper", `底稿不存在：${wb}`);
  const s = xlsxStats(wb);
  const hits = scanMarkers(wb);
  const ev = { ...s, markers: hits };
  if (hits["尚未编制"]) return fail("workpaper", `底稿首行仍为「尚未编制」（空壳）`, ev);
  if (!s.bytes || s.bytes < 20000) return fail("workpaper", `文件过小（${s.bytes} B），疑似空壳`, ev);
  const master = arg("master");
  if (master) {
    if (!existsSync(master)) return fail("workpaper", `母版不存在：${master}`);
    const m = xlsxStats(master);
    ev.master_bytes = m.bytes;
    // 体积偏离 >60% 视为结构可能被破坏（粗判，精确比对用 xlsx-fingerprint）
    if (s.bytes < m.bytes * 0.4 || s.bytes > m.bytes * 1.6)
      return fail("workpaper", `体积偏离母版过大：${s.bytes} vs ${m.bytes}`, ev);
  }
  return pass("workpaper", ev);
}

async function gReadable() {
  const wb = arg("workbook");
  if (!wb) return skipG("readable", "未提供 --workbook，跳过（不算通过）");
  if (!existsSync(wb)) return fail("readable", `文件不存在：${wb}`);
  const hits = scanMarkers(wb);
  const ev = { markers: hits };
  const hard = ["undefined", "NaN", "####"];
  const found = hard.filter((m) => hits[m]);
  if (found.length) return fail("readable", `人读机扫命中：${found.join("、")}`, ev);
  return pass("readable", ev);
}

async function gSignoff() {
  const root = arg("project");
  if (!root) return skipG("signoff", "未提供 --project，跳过（不算通过）");
  const p = `${root}\\待办台账\\todos.json`;
  if (!existsSync(p)) return skipG("signoff", `未见待办台账：${p}`);
  let j; try { j = JSON.parse(rf(p, "utf8").replace(/^\uFEFF/, "")); }
  catch (e) { return fail("signoff", `todos.json 无法解析：${e.message}`); }
  const todos = j.todos ?? [];
  const open = todos.filter((t) => t.human_required === true && !["已完成", "已取消", "已答复"].includes(t.status));
  const ev = { todos: todos.length, human_open: open.length, ids: open.slice(0, 10).map((t) => t.id ?? t.TodoId ?? "?") };
  if (open.length) return fail("signoff", `${open.length} 条人工待办未关闭，不得推进门禁`, ev);
  return pass("signoff", ev);
}

// S-02：期间完整性。上半年账 / 部分主体账若不加这一门，会静默通过 ledger 并冒充年度数。
async function gPeriod() {
  const r = await api("/api/ledger/periods");
  if (!r.ok) return fail("period", r.error);
  const periods = (r.data.periods ?? []).slice().sort();
  if (!periods.length) return fail("period", "账套无任何期间");

  let annual = true, project = null;
  const root = arg("project");
  if (root) {
    const pj = `${root}\\项目.json`;
    if (existsSync(pj)) {
      try {
        project = JSON.parse(rf(pj, "utf8").replace(/^\uFEFF/, ""));
        if (project.engagement_type && project.engagement_type !== "annual") annual = false;
      } catch { /* 项目.json 损坏不阻断，按 annual 处理并在证据里说明 */ }
    }
  }
  if (has(arg("non-annual"))) annual = false;

  const year = periods[periods.length - 1].slice(0, 4);
  const expect = annual
    ? Array.from({ length: 12 }, (_, i) => `${year}-${String(i + 1).padStart(2, "0")}`)
    : periods;
  const missing = expect.filter((m) => !periods.includes(m));
  const ev = {
    periods, min: periods[0], max: periods[periods.length - 1],
    口径: annual ? "年度（要求 1–12 月）" : "非年度（不校验月数）",
    年份: year, 期望月数: expect.length, 实有月数: periods.length, 缺: missing,
    project_engagement_type: project?.engagement_type ?? null,
  };
  if (annual && missing.length)
    return fail("period", `账套只到 ${ev.max}，缺 ${missing.length} 个月（${missing[0]}…${missing[missing.length - 1]}）——半年账/部分账不得冒充年度数`, ev);
  return pass("period", ev);
}

// ---------- 结果 ----------
const pass = (gate, evidence = {}) => ({ gate, status: "pass", evidence });
const skipG = (gate, reason, evidence = {}) => ({ gate, status: "skip", reason, evidence });
const fail = (gate, reason, evidence = {}) => ({ gate, status: "fail", reason, evidence });

const GATES = {
  handshake: gHandshake, ledger: gLedger, period: gPeriod, statements: gStatements,
  coverage: gCoverage, workpaper: gWorkpaper, readable: gReadable, signoff: gSignoff,
};

if (cmd === "help" || (!GATES[cmd] && cmd !== "all")) {
  console.log(`gates.mjs — 机器门禁（退出码即结论）

  node gates.mjs all --source <账套> [--system <制度>] [--project <项目根>] [--workbook <xlsx>] [--master <xlsx>]
  node gates.mjs <handshake|ledger|period|statements|coverage|workpaper|readable|signoff> [同上]

  门禁：handshake 握手/账套 · ledger 试算平衡 · period 期间完整性（年度须 1–12 月）
        statements 三表勾稽(含空表假通过) · coverage 映射覆盖率
        workpaper 底稿空壳 · readable 人读机扫 · signoff 人工待办已清

  退出码：0 全过 / 5 有未过(含 skip) / 2 参数网络 / 3 引擎拒绝`);
  exit(cmd === "help" ? 0 : 1);
}

const order = ["handshake", "ledger", "period", "statements", "coverage", "workpaper", "readable", "signoff"];
const run = cmd === "all" ? order : [cmd];
const results = [];
for (const g of run) results.push(await GATES[g]());

console.log(JSON.stringify({
  at: new Date().toISOString(), port: PORT, source: SOURCE ?? "(引擎当前账套)",
  verdict: results.every((r) => r.status === "pass") ? "pass" : "fail", results,
}, null, 2));

const bad = results.filter((r) => r.status !== "pass");
exit(bad.length === 0 ? 0 : 5);
