#!/usr/bin/env node
// todo-md.mjs — 由 todos.json 生成 待办台账.md（补上契约 §5 里「spine 由 JSON 生成」但未实现的那一步）
//
// 为什么要补：_toolkit\contracts\task-pool.md §5 与项目 AGENTS §4 都写明
//   「待办台账.md 由 todos.json 生成，禁手改」，但 spine.mjs 里没有生成器；
//   结果本项目的手改风险变成「人看到的是 2026-12-09 的旧台账」。
//   本脚本只读 JSON、只写那一个 md，幂等，不碰状态。
//
// 用法：node todo-md.mjs --project <project_id|root>
import { readFileSync, writeFileSync, existsSync } from "node:fs";
import { join, dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const TOOLKIT = dirname(fileURLToPath(import.meta.url));
const PROJECTS = join(TOOLKIT, "..", "projects.json");
const A = process.argv.slice(2);
const arg = (k) => { const i = A.indexOf(`--${k}`); return i >= 0 ? A[i + 1] : undefined; };

const sel = arg("project");
if (!sel) { console.error("[todo-md] 缺 --project <project_id|root>"); process.exit(2); }

const projects = JSON.parse(readFileSync(PROJECTS, "utf8")).projects ?? [];
const p = projects.find((x) => x.project_id === sel)
  ?? projects.find((x) => resolve(x.root).toLowerCase() === resolve(sel).toLowerCase());
if (!p) { console.error(`[todo-md] 未登记的项目：${sel}`); process.exit(2); }

const json = join(p.root, "待办台账", "todos.json");
const md = join(p.root, "待办台账", "待办台账.md");
if (!existsSync(json)) { console.error(`[todo-md] 任务池不存在：${json}`); process.exit(2); }

const j = JSON.parse(readFileSync(json, "utf8").replace(/^\uFEFF/, ""));
if (j.schema !== "pine.todo-ledger@1") { console.error(`[todo-md] schema 不符（${j.schema}），拒写`); process.exit(2); }
const todos = j.todos ?? [];
const by = (s) => todos.filter((t) => t.status === s).length;
const cell = (t) => {
  const w = t.workpaper;
  if (w && (w.sheet || w.cell || w.idx)) return [w.sheet, w.cell, w.idx].filter(Boolean).join(" / ");
  const l = Array.isArray(t.landing) ? t.landing[0] : null;
  return l ? (l.dir ?? [l.sheet, l.cell, l.idx].filter(Boolean).join(" / ")) : "";
};
const esc = (s) => String(s ?? "").replace(/\|/g, "\\|").replace(/\r?\n/g, " ");
const day = (s) => (s ? String(s).slice(0, 10) : "");
// 被撤回/作废的条目：在标题后加标记，避免人按标题误处理
const titleOf = (t) => `${t.title}${String(t.detail ?? "").includes("【撤回") ? "（已撤回·不必处理）" : ""}`;

const out = [];
out.push("# 项目待办台账");
out.push("");
out.push(`- 项目：${p.project_id}（${p.client}）`);
out.push(`- 更新时间：${j.updated_at ?? ""}`);
out.push(`- 合计：${todos.length} 条（待处理 ${by("待处理")} / 进行中 ${by("进行中")} / 待人工 ${by("待人工")} / 已完成 ${by("已完成")} / 已取消 ${by("已取消")}）`);
out.push("");
out.push("| 编号 | 事项 | 状态 | 优先级 | 责任人 | 截止日 | 关联底稿/单元格 | 人工必需 | 最后更新 |");
out.push("|---|---|---|---|---|---|---|---|---|");
for (const t of todos) {
  out.push(`| ${t.id} | ${esc(titleOf(t))} | ${t.status} | ${t.priority ?? ""} | ${esc(t.owner ?? t.owner_role ?? "")} | ${day(t.due_date)} | ${esc(cell(t))} | ${t.human_required ? "是" : "否"} | ${day(t.updated_at)} |`);
}
out.push("");
out.push("> 本文件由 `todos.json` 自动生成，请勿手改；修改请通过 `spine.mjs` 写入。");
out.push(`> 生成器：\`_toolkit\\tools\\todo-md.mjs\` ｜ 生成时间：${new Date().toISOString()}`);
out.push("");

writeFileSync(md, out.join("\n"), "utf8");
console.log(JSON.stringify({ written: md, todos: todos.length, counts: { 待处理: by("待处理"), 进行中: by("进行中"), 待人工: by("待人工"), 已完成: by("已完成"), 已取消: by("已取消") } }, null, 2));
