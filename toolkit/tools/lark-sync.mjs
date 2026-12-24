#!/usr/bin/env node
// lark-sync.mjs — 把飞书知识库的方法论文档落地成本地 Markdown + 指纹
// 用途：bot 的"全文层"（按需 grep），避免每次检索都打 API，也避免 RAG 的模糊命中。
// 设计要点：
//   ① 一次 fetch 拿全文（Feishu docx 单次返回整篇 HTML，无分页）
//   ② HTML → Markdown 自建转换器（不引外部依赖；表格/标题/锚点必须保真）
//   ③ 指纹用内容 sha256：每次都拉，内容没变就不写盘
//   ④ manifest.json 记录 每篇的 obj_token / sha / 字符数 / 表格数 / 标题数
//
// 用法：
//   node lark-sync.mjs --out <目录> [--space <spaceId>] [--branches 01,02,06] [--depth 2]
//   node lark-sync.mjs --out <目录> --doc <objToken>:<名字>   # 单篇调试
import { execFileSync } from "node:child_process";
import { mkdirSync, writeFileSync, readFileSync, existsSync } from "node:fs";
import { join, dirname } from "node:path";
import { createHash } from "node:crypto";

// ---------- lark-cli 定位（Windows 下 .cmd 不能直接 execFile，改为调 run.js） ----------
const LARK_RUN_CANDIDATES = [
  process.env.LARK_CLI_RUN,
  join(process.env.LOCALAPPDATA ?? "", "Microsoft", "WinGet", "Packages",
    "OpenJS.NodeJS.LTS_Microsoft.Winget.Source_8wekyb3d8bbwe",
    "node-v24.20.0-win-x64", "node_modules", "@larksuite", "cli", "scripts", "run.js"),
].filter(Boolean);

function larkRun(argv) {
  const run = LARK_RUN_CANDIDATES.find((p) => existsSync(p));
  const raw = run
    ? execFileSync(process.execPath, [run, ...argv], { maxBuffer: 64 * 1024 * 1024 })
    : execFileSync("lark-cli", argv, { shell: true, maxBuffer: 64 * 1024 * 1024 });
  const text = raw.toString("utf8");
  const start = text.indexOf("{");
  const json = JSON.parse(start >= 0 ? text.slice(start) : text);
  if (!json.ok) throw new Error(`lark-cli 失败：${JSON.stringify(json.error ?? json)}`);
  return json.data;
}

// ---------- HTML → Markdown ----------
const VOID = new Set(["br", "hr", "img", "col", "input", "meta", "link"]);

function parseHTML(html) {
  const root = { tag: "#root", attrs: "", children: [] };
  const stack = [root];
  const re = /<(\/?)([a-zA-Z][\w:-]*)([^>]*?)(\/?)>/g;
  let last = 0, m;
  const pushText = (t) => {
    if (!t) return;
    const raw = t.replace(/&lt;/g, "<").replace(/&gt;/g, ">")
      .replace(/&quot;/g, '"').replace(/&#39;/g, "'").replace(/&nbsp;/g, " ")
      .replace(/&amp;/g, "&");
    stack[stack.length - 1].children.push({ tag: "#text", text: raw });
  };
  while ((m = re.exec(html))) {
    pushText(html.slice(last, m.index));
    last = re.lastIndex;
    const [, closing, tag, attrs, selfClose] = m;
    const name = tag.toLowerCase();
    if (closing) {
      for (let i = stack.length - 1; i > 0; i--) {
        if (stack[i].tag === name) { stack.length = i; break; }
      }
      continue;
    }
    if (name === "colgroup" || name === "col") continue; // 表格列宽无用
    const node = { tag: name, attrs, children: [] };
    stack[stack.length - 1].children.push(node);
    if (!selfClose && !VOID.has(name)) stack.push(node);
  }
  pushText(html.slice(last));
  return root;
}

const txt = (n) => (n.tag === "#text" ? n.text : (n.children ?? []).map(txt).join(""));

function inline(n) {
  if (n.tag === "#text") return n.text.replace(/\s+/g, " ");
  const inner = (n.children ?? []).map(inline).join("");
  switch (n.tag) {
    case "b": case "strong": return `**${inner}**`;
    case "i": case "em": return `*${inner}*`;
    case "del": case "s": return `~~${inner}~~`;
    case "code": return inner.includes("`") ? `\`\`${inner}\`\`` : `\`${inner}\``;
    case "a": {
      const href = /href="([^"]*)"/.exec(n.attrs)?.[1];
      return href ? `[${inner}](${href})` : inner;
    }
    case "br": return "  \n";
    default: return inner;
  }
}

function renderTable(node) {
  const rows = [];
  const walk = (n) => {
    for (const c of n.children ?? []) {
      if (c.tag === "tr") {
        const cells = [];
        for (const td of c.children ?? []) {
          if (td.tag !== "td" && td.tag !== "th") continue;
          // 单元格内的 <p>/<b>/<code>/<a> 必须走 inline 渲染，不能压平成 txt()
          // （曾把 `ROUND(...)` 的反引号与 **加粗** 一起吃掉，2026-12-11 修）
          const cell = (td.children ?? [])
            .map((x) => ((x.tag === "p" || x.tag === "div")
              ? (x.children ?? []).map(inline).join("")
              : inline(x)))
            .join(" ")
            .replace(/\s*\n\s*/g, " ").replace(/\|/g, "\\|").trim();
          cells.push(cell);
        }
        if (cells.length) rows.push(cells);
      } else if (c.children) walk(c);
    }
  };
  walk(node);
  if (!rows.length) return "";
  const width = Math.max(...rows.map((r) => r.length));
  const pad = (r) => [...r, ...Array(width - r.length).fill("")];
  const out = [];
  out.push(`| ${pad(rows[0]).join(" | ")} |`);
  out.push(`|${Array(width).fill("---").join("|")}|`);
  for (const r of rows.slice(1)) out.push(`| ${pad(r).join(" | ")} |`);
  return out.join("\n") + "\n\n";
}

const HEADING = { h1: "#", h2: "##", h3: "###", h4: "####", h5: "#####", h6: "######" };

function renderBlocks(nodes, depth = 0) {
  const out = [];
  for (const n of nodes) {
    const t = n.tag;
    if (t === "#text") {
      const s = n.text.replace(/\s+/g, " ").trim();
      if (s) out.push(s + "\n\n");
      continue;
    }
    if (t === "title") continue;
    if (t === "colgroup" || t === "col") continue;
    if (HEADING[t]) { out.push(`${HEADING[t]} ${txt(n).replace(/\s+/g, " ").trim()}\n\n`); continue; }
    if (t === "p") {
      const s = (n.children ?? []).map(inline).join("").trim();
      if (s) out.push(s + "\n\n");
      continue;
    }
    if (t === "hr") { out.push("---\n\n"); continue; }
    if (t === "table") { out.push(renderTable(n)); continue; }
    if (t === "blockquote") {
      const body = renderBlocks(n.children ?? [], depth).trimEnd();
      out.push(body.split("\n").map((l) => (l ? `> ${l}` : ">")).join("\n") + "\n\n");
      continue;
    }
    if (t === "ul" || t === "ol") {
      let i = 0;
      const lines = [];
      for (const li of n.children ?? []) {
        if (li.tag !== "li") continue;
        i++;
        const marker = t === "ol" ? `${i}.` : "-";
        const head = [];
        const sub = [];
        for (const c of li.children ?? []) {
          if (c.tag === "ul" || c.tag === "ol") sub.push(c);
          else head.push(c);
        }
        const headText = head.map((c) => (c.tag === "#text" ? c.text.replace(/\s+/g, " ") : inline(c))).join("").trim();
        lines.push(`${"  ".repeat(depth)}${marker} ${headText}`);
        for (const s of sub) {
          const inner = renderBlocks([s], depth + 1).trimEnd();
          if (inner) lines.push(inner);
        }
      }
      out.push(lines.join("\n") + "\n\n");
      continue;
    }
    if (n.children) out.push(renderBlocks(n.children, depth));
  }
  return out.join("");
}

function htmlToMarkdown(html) {
  const tree = parseHTML(html);
  let md = renderBlocks(tree.children ?? []);
  md = md.replace(/[ \t]+\n/g, "\n").replace(/\n{3,}/g, "\n\n").trim() + "\n";
  return md;
}

// ---------- 同步 ----------
const sha = (s) => createHash("sha256").update(s, "utf8").digest("hex");
const arg = (argv, k) => { const i = argv.indexOf(`--${k}`); return i >= 0 ? argv[i + 1] : undefined; };
const safeName = (s) => String(s).replace(/[\\/:*?"<>|]/g, "_").replace(/\.\.+/g, ".").slice(0, 80);

function fetchDoc(token) {
  const data = larkRun(["docs", "+fetch", "--doc", token]);
  const doc = data?.document ?? data;
  return { html: doc.content ?? "", title: doc.title ?? "" };
}

function listNodes(spaceId, parentToken) {
  const argv = ["wiki", "+node-list", "--space-id", spaceId, "--page-size", "50", "--page-all", "--page-limit", "0"];
  if (parentToken) argv.push("--parent-node-token", parentToken);
  const data = larkRun(argv);
  return data?.nodes ?? [];
}

async function main() {
  const argv = process.argv.slice(2);
  const out = arg(argv, "out") ?? ".";
  const space = arg(argv, "space") ?? "7699463727153761283";
  const depth = Number(arg(argv, "depth") ?? 2);
  const only = (arg(argv, "branches") ?? "").split(",").filter(Boolean);
  const single = arg(argv, "doc");

  const manifestPath = join(out, "manifest.json");
  const manifest = existsSync(manifestPath) ? JSON.parse(readFileSync(manifestPath, "utf8")) : { docs: [] };
  const byToken = new Map(manifest.docs.map((d) => [d.obj_token, d]));

  const jobs = [];
  function planBranch(node, branchPath, level) {
    if (level > depth) return;
    for (const child of node.children ?? []) {
      const rel = branchPath ? `${branchPath}/${child.title}` : child.title;
      if (child.obj_type === "docx" && child.obj_token) jobs.push({ token: child.obj_token, rel, branch: branchPath });
      if (child.has_child && level < depth) {
        const kids = listNodes(space, child.node_token);
        planBranch({ children: kids }, rel, level + 1);
      }
    }
  }

  if (single) {
    const [token, name = token] = single.split(":");
    jobs.push({ token, rel: name, branch: "" });
  } else {
    const roots = listNodes(space, null);
    for (const r of roots) {
      if (only.length && !only.some((p) => r.title.startsWith(p))) continue;
      if (r.obj_type === "docx" && r.obj_token) jobs.push({ token: r.obj_token, rel: r.title, branch: "" });
      if (r.has_child) planBranch({ children: listNodes(space, r.node_token) }, r.title, 1);
    }
  }

  console.log(`[lark-sync] 计划 ${jobs.length} 篇`);
  const stats = { total: jobs.length, written: 0, unchanged: 0, skipped: 0, failed: 0 };
  for (const job of jobs) {
    try {
      const { html, title } = fetchDoc(job.token);
      if (!html) { console.log(`  跳过（空）  ${job.rel}`); stats.skipped++; continue; }
      const md = htmlToMarkdown(html);
      // 容器节点（有子节点但自身无正文）不落盘，避免一堆 1 字符空壳
      if (md.trim().length < 20) { console.log(`  跳过（容器）${job.rel}`); stats.skipped++; continue; }
      const hash = sha(md);
      const prev = byToken.get(job.token);
      const fileRel = `${job.rel}.md`;
      const abs = join(out, "docs", fileRel);
      const tables = (html.match(/<table>/g) ?? []).length;
      const heads = (html.match(/<h[1-6]>/g) ?? []).length;
      const rec = {
        obj_token: job.token, branch: job.branch, title: title || job.rel.split("/").pop(),
        file: `docs/${fileRel}`, sha256: hash, chars: md.length,
        tables, headings: heads, fetched_at: new Date().toISOString(),
      };
      byToken.set(job.token, rec);
      if (prev && prev.sha256 === hash && existsSync(abs)) { stats.unchanged++; continue; }
      mkdirSync(dirname(abs), { recursive: true });
      writeFileSync(abs, md, "utf8");
      stats.written++;
      console.log(`  写入  ${String(md.length).padStart(7)} chars  T${tables} H${heads}  ${fileRel}`);
    } catch (e) {
      stats.failed++;
      console.log(`  失败  ${job.rel}  ${e.message.slice(0, 120)}`);
    }
  }
  manifest.docs = [...byToken.values()].sort((a, b) => a.file.localeCompare(b.file));
  manifest.updated_at = new Date().toISOString();
  manifest.space_id = space;
  mkdirSync(out, { recursive: true });
  writeFileSync(manifestPath, JSON.stringify(manifest, null, 2), "utf8");
  console.log(`[lark-sync] 完成：写入 ${stats.written}，未变 ${stats.unchanged}，跳过 ${stats.skipped}，失败 ${stats.failed}`);
}

main().catch((e) => { console.error(e); process.exit(1); });
