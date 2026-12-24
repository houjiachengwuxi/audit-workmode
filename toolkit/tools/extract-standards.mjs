#!/usr/bin/env node
// extract-standards.mjs — 把方法论文档里的"表"抽成 JSON，让 bot 查表而不是读长文
// 输入：_toolkit\standards\feishu\docs\**\*.md（lark-sync 落地的镜像）
// 输出：_toolkit\standards\json\{qc_rules,engines,workpaper_modules,legends,material_checks,meta}.json
// 原则：能结构化的绝不让 LLM 读（附录A.3 有 22 条 × 5 字段；白皮书 §1.6.1 有 15 引擎）
import { readFileSync, writeFileSync, mkdirSync, existsSync } from "node:fs";
import { join, dirname } from "node:path";
import { fileURLToPath } from "node:url";
import { createHash } from "node:crypto";

const TOOLKIT = dirname(fileURLToPath(import.meta.url));           // _toolkit\tools
const ROOT = join(TOOLKIT, "..");                                  // _toolkit
const SRC = join(ROOT, "standards", "feishu", "docs");
const OUT = join(ROOT, "standards", "json");
const sha = (s) => createHash("sha256").update(s, "utf8").digest("hex").slice(0, 16);

const read = (rel) => {
  const p = join(SRC, rel);
  if (!existsSync(p)) throw new Error(`缺文件：${p}（先跑 lark-sync）`);
  return readFileSync(p, "utf8");
};

// ---------- 通用：Markdown 表格解析 ----------
const splitRow = (line) => {
  const cells = [];
  let cur = "", esc = false;
  for (const ch of line.trim().replace(/^\|/, "").replace(/\|$/, "")) {
    if (esc) { cur += ch; esc = false; continue; }
    if (ch === "\\") { esc = true; continue; }
    if (ch === "|") { cells.push(cur.trim()); cur = ""; continue; }
    cur += ch;
  }
  cells.push(cur.trim());
  return cells.map((c) => c.replace(/\*\*/g, "").replace(/`/g, "").trim());
};

/** 收集全部表格：[{ header:[...], rows:[[...]], line }] */
function tables(md) {
  const lines = md.split(/\r?\n/);
  const out = [];
  for (let i = 0; i < lines.length; i++) {
    if (!lines[i].startsWith("|")) continue;
    const block = [];
    let j = i;
    while (j < lines.length && lines[j].startsWith("|")) { block.push(lines[j]); j++; }
    if (block.length >= 2 && /^\|[\s:|-]+\|?$/.test(block[1])) {
      out.push({ header: splitRow(block[0]), rows: block.slice(2).map(splitRow), line: i + 1 });
    }
    i = j - 1;
  }
  return out;
}

/** 找表头包含全部关键字的表 */
const findTable = (md, keys) => tables(md).find((t) => keys.every((k) => t.header.some((h) => h.includes(k))));

// ---------- 1. QC-01~22（附录A.3） ----------
function extractQC() {
  const md = read("02_审计知识库·附录A/附录A.3_22项勾稽校验规则.md");
  const sections = [];
  const re = /^###\s+(QC-(\d{2}))[：:]\s*(.+)$/gm;
  let m, cursor = 0, name = null, id = null;
  const marks = [];
  while ((m = re.exec(md))) marks.push({ idx: m.index, id: m[1], num: m[2], name: m[3].trim(), end: re.lastIndex });
  for (let i = 0; i < marks.length; i++) {
    const body = md.slice(marks[i].end, marks[i + 1]?.idx ?? md.length);
    const t = tables(body)[0];
    const kv = {};
    for (const r of t?.rows ?? []) if (r.length >= 2) kv[r[0]] = r[1];
    sections.push({
      id: marks[i].id,
      no: Number(marks[i].num),
      name: marks[i].name,
      check: kv["校验项"] ?? null,
      formula: kv["校验公式"] ?? null,
      source: kv["数据来源"] ?? null,
      severity: kv["严重程度"] ?? null,
      onFail: kv["不通过时"] ?? null,
    });
  }
  // 分组（表内/表间/程序）从标题取
  const groups = [...md.matchAll(/^##\s+(QC组[：:].+)$/gm)].map((x) => x[1].trim());
  return { $schema: "audit.qc-rules@1", count: sections.length, groups, rules: sections };
}

// ---------- 2. 15 引擎（白皮书 §1.6.1） ----------
function extractEngines() {
  const md = read("01_白皮书与总览/AuditPine_白皮书_v5.0.md");
  const t = findTable(md, ["编号", "引擎"]);
  if (!t) throw new Error("找不到 15 引擎表");
  const engines = t.rows
    .filter((r) => /^E\d{2}$/.test(r[0]))
    .map((r) => ({ id: r[0], name: r[1], standard: r[2], automation: r[3], accounts: r[4] }));
  return { $schema: "audit.engines@1", count: engines.length, engines };
}

// ---------- 3. 12 模块工作表（§1.6.3） ----------
function extractModules() {
  const md = read("01_白皮书与总览/AuditPine_白皮书_v5.0.md");
  const t = findTable(md, ["标准模块", "适用范围"]);
  if (!t) throw new Error("找不到 12 模块表");
  const modules = t.rows
    .filter((r) => /^\d+$/.test(r[0]))
    .map((r) => ({ seq: Number(r[0]), module: r[1], scope: r[2], engines: r[3], fields: r[4] }));
  return { $schema: "audit.workpaper-modules@1", count: modules.length, modules };
}

// ---------- 4. 审计标识图例（§1.6.4） ----------
function extractLegends() {
  const md = read("01_白皮书与总览/AuditPine_白皮书_v5.0.md");
  const t = findTable(md, ["标识", "含义"]);
  if (!t) throw new Error("找不到标识图例表");
  const items = [];
  for (const r of t.rows) {
    if (r.length >= 4) {
      if (r[0]) items.push({ mark: r[0], meaning: r[1] });
      if (r[2]) items.push({ mark: r[2], meaning: r[3] });
    } else if (r.length === 2) items.push({ mark: r[0], meaning: r[1] });
  }
  return { $schema: "audit.legends@1", count: items.length, legends: items };
}

// ---------- 5. 资料核查指令包（附录A.2，当前 20 项） ----------
function extractMaterialChecks() {
  const md = read("02_审计知识库·附录A/附录A.2_资料核查指令库.md");
  const KEYS = ["材料", "关联科目", "核查目标", "核查步骤", "数据来源", "异常判定", "严重程度", "追溯程序", "输出底稿", "审计结论模板", "底稿索引"];
  const marks = [...md.matchAll(/^####\s+(\d+)\.\s*(.+)$/gm)];
  const packages = [];
  let category = null;
  for (let i = 0; i < marks.length; i++) {
    const m = marks[i];
    const head = md.slice(0, m.index);
    const cat = [...head.matchAll(/^###\s+(（.+?）.+)$/gm)].pop();
    category = cat ? cat[1].trim() : category;
    const body = md.slice(m.index + m[0].length, marks[i + 1]?.index ?? md.length); // 从标题行之后开始，否则首行 # 就 break
    const rec = { no: Number(m[1]), name: m[2].trim(), category };
    const lines = body.split(/\r?\n/);
    let cur = null;
    for (const line of lines) {
      const km = line.match(/^([^\s:：][^:：]{0,14})[:：]\s*(.*)$/);
      if (km && KEYS.includes(km[1].trim())) { cur = km[1].trim(); rec[cur] = km[2].trim(); continue; }
      if (/^([-*]|\d+[.)])\s+/.test(line) && cur) { rec[cur] = `${rec[cur] ?? ""}\n${line}`.trim(); continue; } // 兼容 `- ` 与 `1. `（飞书有序列表会转成 1.）
      if (line.startsWith("#")) break;
    }
    packages.push(rec);
  }
  return {
    $schema: "audit.material-checks@1",
    designed_total: 164,
    coded_total: packages.length,
    gap: 164 - packages.length,
    priority_index: (tables(md).find((t) => t.header.includes("优先级"))?.rows ?? []).map((r) => ({ priority: r[0], material: r[1], reason: r[2], sla: r[3] })),
    packages,
  };
}

// ---------- 主 ----------
mkdirSync(OUT, { recursive: true });
const meta = { $schema: "audit.standards-meta@1", built_at: new Date().toISOString(), source_root: SRC, files: {} };
const jobs = [
  ["qc_rules.json", extractQC],
  ["engines.json", extractEngines],
  ["workpaper_modules.json", extractModules],
  ["legends.json", extractLegends],
  ["material_checks.json", extractMaterialChecks],
];
for (const [file, fn] of jobs) {
  try {
    const data = fn();
    writeFileSync(join(OUT, file), JSON.stringify(data, null, 2) + "\n", "utf8");
    const n = data.count ?? data.coded_total ?? data.modules?.length ?? 0;
    meta.files[file] = { count: n, sha256_16: sha(JSON.stringify(data)) };
    console.log(`  ✓ ${file.padEnd(24)} ${String(n).padStart(3)} 条`);
  } catch (e) {
    console.log(`  ✗ ${file.padEnd(24)} ${e.message}`);
    meta.files[file] = { error: e.message };
  }
}
writeFileSync(join(OUT, "meta.json"), JSON.stringify(meta, null, 2) + "\n", "utf8");
console.log(`\n输出目录：${OUT}`);
