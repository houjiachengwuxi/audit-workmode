#!/usr/bin/env node
// spine.mjs — 任务池领单器（唯一写 todos.json 的程序）
// 契约：_toolkit\contracts\task-pool.md
// 职责：项目解析 → 领单（乐观锁）→ 信封 → 回写 → 派单账追加
// 纪律：① 无 project_root 不派单 ② human_required=true 永不由 bot 标完成
//       ③ 写 todos 走 .todos.lock + 临时文件原子替换；JSON 损坏即拒写
import { realpathSync, statSync, readFileSync, writeFileSync, existsSync, renameSync, openSync, closeSync, unlinkSync, appendFileSync, mkdirSync } from "node:fs";
import { relative, isAbsolute, join, dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { createHash } from "node:crypto";
import { hostname } from "node:os";

const TOOLKIT = process.env.WORKMODE_TOOLKIT || resolve(dirname(fileURLToPath(import.meta.url)), "../../_toolkit");
const PROJECTS_JSON = join(TOOLKIT, "projects.json");
const ROLES = ["文档处理", "底稿编制人", "复核", "人", "计划与风险分析", "底稿排版与交付", "总审", "财务报表审计的负责人"];
const TODO_STATES = ["待处理", "进行中", "待人工", "已完成", "已取消"];

const sha = (s) => createHash("sha256").update(s, "utf8").digest("hex");
const stripBom = (s) => (s.charCodeAt(0) === 0xfeff ? s.slice(1) : s);
const now = () => new Date().toISOString();
const arg = (a, k) => { const i = a.indexOf(`--${k}`); return i >= 0 ? a[i + 1] : undefined; };
const argsAll = (a, k) => a.flatMap((x, i) => (x === `--${k}` ? [a[i + 1]] : []));
const has = (a, k) => a.includes(`--${k}`);
// 注意：die 必须抛异常而不是 process.exit —— 否则 withLock 的 finally 不执行，锁会泄漏。
class SpineError extends Error { constructor(m, c = 2) { super(m); this.exitCode = c; } }
const die = (msg, code = 2) => { throw new SpineError(msg, code); };

// ---------- 项目解析 ----------
import {spawnSync} from "node:child_process";
function guardLayout(p,role,landing,id="",receipt=""){
  const meta=join(p.root,"项目.json");
  if(!existsSync(meta)&&!existsSync(join(p.root,"0_协同工作区","初始化.json"))&&!existsSync(join(p.root,"4_项目承做","02_实质性底稿","00_项目工作台.xlsx")))return;
  const result=spawnSync("python",["-X","utf8","-B",join(dirname(fileURLToPath(import.meta.url)), "layout_guard.py")],{
    input:JSON.stringify({root:p.root,role,landing,id,receipt}),encoding:"utf8"});
  if(result.status!==0)die("目录核验失败，停止写入并报告负责人 "+(result.stderr||result.error||"").toString().trim().split("\n").at(-1))
}
function loadProjects() {
  if (!existsSync(PROJECTS_JSON)) die(`项目登记表不存在：${PROJECTS_JSON}`);
  const j = JSON.parse(readFileSync(PROJECTS_JSON, "utf8"));
  return (j.projects ?? []).filter((p) => p.status !== "归档");
}

function resolveProject(sel) {
  if (!sel) die("缺 --project <project_id|root>");
  const list = loadProjects();
  const hit = list.find((p) => p.project_id === sel)
    ?? list.find((p) => resolve(p.root).toLowerCase() === resolve(sel).toLowerCase());
  if (!hit) die(`未登记的项目：${sel}（在 ${PROJECTS_JSON} 里加一行）`);
  return hit;
}

// ---------- todos 读写（锁 + 原子替换） ----------
function todoPaths(p) {
  const dir = join(p.root, "待办台账");
  return { dir, json: join(dir, "todos.json"), lock: join(dir, ".todos.lock") };
}

function withLock(p, fn) {
  const { dir, lock } = todoPaths(p);
  mkdirSync(dir, { recursive: true });
  let fd;
  for (let i = 0; i < 50; i++) {
    try { fd = openSync(lock, "wx"); break; }
    catch { if (i === 49) die(`拿不到写锁（${lock}）——另一个进程在写，稍后重试`); Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, 60); }
  }
  try { return fn(); }
  finally { try { closeSync(fd); } catch {} try { unlinkSync(lock); } catch {} }
}

function readLedger(p) {
  const { json } = todoPaths(p);
  if (!existsSync(json)) die(`任务池不存在：${json}`);
  let j;
  try { j = JSON.parse(stripBom(readFileSync(json, "utf8"))); }
  catch (e) { die(`todos.json 不是合法 JSON，拒写（需人工检查）：${e.message}`); }
  if (j.schema !== "pine.todo-ledger@1") die(`schema 不符（${j.schema}），拒写`);
  if (!Array.isArray(j.todos)) die("todos 不是数组，拒写");
  return j;
}

function writeLedger(p, j) {
  const { json } = todoPaths(p);
  j.updated_at = now();
  const tmp = `${json}.tmp-${process.pid}`;
  writeFileSync(tmp, JSON.stringify(j, null, 2) + "\n", "utf8");
  renameSync(tmp, json); // 原子替换
}

// ---------- 派单账 ----------
// S-05：jobs.jsonl 是**事件流**（同一 jobId 会追加 claim/settle 多行）。
// 统计"在跑"必须取每个 jobId 的**最后一行**，否则已 done 的单永远显示 running。
function lastByJob(jobs) {
  const m = new Map();
  for (const j of jobs) if (j.jobId) m.set(j.jobId, j);
  return [...m.values()];
}

function appendJob(p, rec) {
  const dir = join(p.root, "dispatch");
  mkdirSync(dir, { recursive: true });
  appendFileSync(join(dir, "jobs.jsonl"), JSON.stringify(rec) + "\n", "utf8");
}

function readJobs(p) {
  const f = join(p.root, "dispatch", "jobs.jsonl");
  if (!existsSync(f)) return [];
  return readFileSync(f, "utf8").split(/\r?\n/).filter(Boolean).map((l) => { try { return JSON.parse(l); } catch { return null; } }).filter(Boolean);
}

// ---------- 信封 ----------
function envelope(p, task) {
  return {
    project_root: p.root,
    project_id: p.project_id,
    business_line: p.business_line,
    period: p.period,
    task_id: task.id,
    scope: task.scope ?? task.title,
    inputs: task.inputs ?? [],
    landing: task.landing ?? (task.workpaper ? [task.workpaper] : []),
    acceptance: task.acceptance ?? "",
    receipt: "0.6",
  };
}

function assertEnvelope(env) {
  const need = ["project_root", "project_id", "business_line", "period", "task_id", "scope", "acceptance"];
  const miss = need.filter((k) => !env[k]);
  if (miss.length) die(`信封缺字段：${miss.join(", ")}——缺 project_root 一律不派单`);
  return env;
}

// ---------- 命令 ----------
function cmdList() {
  const list = loadProjects();
  if (!list.length) { console.log("（projects.json 里没有在建项目）"); return; }
  console.log("| 项目编号 | 业务线 | 客户 | 期间 | 状态 | 根目录 |");
  console.log("|---|---|---|---|---|---|");
  for (const p of list) console.log(`| ${p.project_id} | ${p.business_line} | ${p.client} | ${p.period} | ${p.status} | ${p.root} |`);
  console.log(`\n共 ${list.length} 个（读自 ${PROJECTS_JSON}）`);
}

function cmdStatus(a) {
  const p = resolveProject(arg(a, "project"));
  const j = readLedger(p);
  const jobs = readJobs(p);
  const by = (s) => j.todos.filter((t) => t.status === s).length;
  console.log(JSON.stringify({
    project_id: p.project_id, root: p.root, business_line: p.business_line,
    seq: j.seq, updated_at: j.updated_at,
    counts: { 总数: j.todos.length, 待处理: by("待处理"), 进行中: by("进行中"), 待人工: by("待人工"), 已完成: by("已完成") },
    by_role: ROLES.reduce((m, r) => (m[r] = j.todos.filter((t) => t.owner_role === r && t.status === "待处理").length, m), {}),
    jobs: { total: lastByJob(jobs).length, running: lastByJob(jobs).filter((x) => x.status === "running").length, failed: lastByJob(jobs).filter((x) => x.status === "failed").length, lines: jobs.length },
  }, null, 2));
}

function cmdNext(a) {
  const p = resolveProject(arg(a, "project"));
  const role = arg(a, "role");
  if (!role) die(`缺 --role（${ROLES.join(" / ")}）`);
  const j = readLedger(p);
  const cand = j.todos
    .filter((t) => t.owner_role === role && t.status === "待处理")
    .sort((x, y) => ("高 中 低".indexOf(x.priority ?? "中") - "高 中 低".indexOf(y.priority ?? "中")));
  if (!cand.length) { console.log(JSON.stringify({ project_id: p.project_id, role, result: "no_task" }, null, 2)); return; }
  const env = assertEnvelope(envelope(p, cand[0]));
  console.log(JSON.stringify({ project_id: p.project_id, role, result: "ready", envelope: env }, null, 2));
}

function cmdClaim(a) {
  const p = resolveProject(arg(a, "project"));
  const role = arg(a, "role") ?? die("缺 --role");
  const taskId = arg(a, "task");
  const who = arg(a, "by") ?? `${role}@${hostname()}`;
  withLock(p, () => {
    const j = readLedger(p);
    let task = taskId ? j.todos.find((t) => t.id === taskId) : null;
    if (taskId && !task) die("未找到指定任务，禁止改领其他单");
    if (!task) {
      task = j.todos.filter((t) => t.owner_role === role && t.status === "待处理")[0];
      if (!task) die(`没有可领的单（role=${role}）`, 0);
    }
    guardLayout(p,role,task.landing,task.id);
    if (task.owner_role !== role) die(`单 ${task.id} 的 owner_role 是 ${task.owner_role}，不是 ${role}`);
    if (task.status !== "待处理") die(`单 ${task.id} 状态为「${task.status}」，不能领（乐观锁：已变则跳过）`);
    if (task.human_required || role === "人") die("人工单禁止机器人领取");
    guardLayout(p,task.owner_role,task.landing,task.id);
  const env = assertEnvelope(envelope(p, task));
    if (task.project_id && task.project_id !== p.project_id) die("项目不一致");
    task.status = "进行中";
    task.claimed_by = who;
    task.claimed_at = now();
    task.updated_at = now();
    task.updated_by = "AI";
    writeLedger(p, j);
    appendJob(p, {
      jobId: `job-${sha(JSON.stringify(env)).slice(0, 12)}`,
      task_id: task.id, project_id: p.project_id, owner_role: role,
      scope: env.scope, spec_sha256: sha(JSON.stringify(env)),
      dispatched_at: now(), settled_at: null, status: "running",
      receipt_path: null, attempt: 1, claimed_by: who,
    });
    console.log(JSON.stringify({ result: "claimed", task_id: task.id, envelope: env }, null, 2));
  });
}

function cmdSettle(a, status, mode) {
  const p = resolveProject(arg(a, "project"));
  const taskId = arg(a, "task") ?? die("缺 --task");
  const reason = arg(a, "reason") ?? null;
  withLock(p, () => {
    const j = readLedger(p);
    const task = j.todos.find((t) => t.id === taskId) ?? die(`找不到单 ${taskId}`);
    if (task.human_required === true && status === "已完成") {
      die(`单 ${taskId} 标记 human_required=true —— bot 不得标「已完成」；请标「待人工」交人裁定`);
    }
    if (!TODO_STATES.includes(status)) die(`非法状态：${status}`);
    const from = task.status;
    if (from === "已完成" || from === "已取消") die("终态不可再次结算");
    if (task.project_id && task.project_id !== p.project_id) die("项目不一致");
    const jobs = readJobs(p);
    const last = [...jobs].reverse().find(x => x.task_id === taskId && x.status !== "queued");
    if (status === "已完成") {
      if (task.owner_role === "人" || task.human_required || from !== "进行中" || !task.claimed_by ||
          last?.status !== "running" || last.claimed_by !== task.claimed_by ||
          last.project_id !== p.project_id || last.owner_role !== task.owner_role)
        die("必须先由对应岗位领取非人工任务");
      const ref = arg(a,"receipt");
      if (!ref?.trim() || ref.startsWith("--")) die("缺少回执");
      const root = realpathSync(p.root);
      const file = realpathSync(resolve(root,ref));
      const rel = relative(root,file);
      guardLayout(p,task.owner_role,task.landing,taskId,rel);
      if (isAbsolute(rel) || /^(\.\.)([\\/]|$)/.test(rel) || !/\.(md|txt|json)$/i.test(file) ||
          /^(待办台账|dispatch)[\\/](todos\.json|jobs\.jsonl)$/i.test(rel)) die("回执须为项目内独立文件");
      const st = statSync(file);
      if (!st.isFile() || st.size > 4*1024*1024) die("回执格式或长度异常");
      const body = stripBom(readFileSync(file,"utf8")).trim();
      if (!body.split(/[^A-Za-z0-9_-]+/).includes(taskId) || body.length < 20 ||
          !/(证据|产物|底稿|evidence|outputs|working_papers_generated)/i.test(body) ||
          !/(结果|结论|完成|result|summary|done)/i.test(body)) die("回执须含本单编号、证据或产物定位及执行结果");
      task.receipt_path = rel;
      task.receipt_sha256 = sha(body);
    } else if (!reason?.trim()) die("请说明阻塞原因");
    task.status = status;
    task.updated_at = now();
    task.updated_by = "AI";
    if (reason) task.detail = `${task.detail ? task.detail + "；" : ""}【${status}】${reason}`;
    if (status === "已完成") task.claimed_by = task.claimed_by ?? null;
    writeLedger(p, j);
    if (last?.status === "running") appendJob(p, { ...last, status: status === "已完成" ? "done" : status === "待人工" ? "blocked" : "failed", settled_at: now(), receipt_path: arg(a, "receipt") ?? null, note: reason });
    console.log(JSON.stringify({ result: "settled", task_id: taskId, from, to: status, mode, receipt: arg(a, "receipt") ?? null }, null, 2));
  });
}

// S-08：待办正文只能由 spine 写，但没有"追加备注"的入口 —— 补一条。
// 只追加 detail，不改状态、不改 human_required，避免为一句补充说明新开一张单。
function cmdNote(a) {
  const p = resolveProject(arg(a, "project"));
  const taskId = arg(a, "task") ?? die("缺 --task");
  const text = arg(a, "text") ?? die("缺 --text");
  withLock(p, () => {
    const j = readLedger(p);
    const task = j.todos.find((t) => t.id === taskId) ?? die(`找不到单 ${taskId}`);
    const stamp = now().slice(0, 10);
    task.detail = `${task.detail ? task.detail + "；" : ""}【备注 ${stamp}】${text}`;
    task.updated_at = now();
    task.updated_by = "AI";
    writeLedger(p, j);
    console.log(JSON.stringify({ result: "noted", task_id: taskId, status: task.status,
      detail_length: task.detail.length }, null, 2));
  });
}
// S-06：block 是单向门——依赖解除后必须能回到「待处理」，否则阻塞单变死账。
function cmdUnblock(a) {
  const p = resolveProject(arg(a, "project"));
  const taskId = arg(a, "task") ?? die("缺 --task");
  const reason = arg(a, "reason") ?? null;
  withLock(p, () => {
    const j = readLedger(p);
    const task = j.todos.find((t) => t.id === taskId) ?? die(`找不到单 ${taskId}`);
    if (task.status !== "待人工")
      die(`单 ${taskId} 状态为「${task.status}」，只有「待人工」可以解除阻塞`);
    if (task.human_required || task.owner_role === "人") die("人工事项不得自动解除");
    if (!reason?.trim()) die("解除阻塞须记录依据");
    task.status = "待处理";
    task.claimed_by = null;
    task.claimed_at = null;
    task.updated_at = now();
    task.updated_by = "AI";
    if (reason) task.detail = `${task.detail ? task.detail + "；" : ""}【解除阻塞】${reason}`;
    writeLedger(p, j);
    console.log(JSON.stringify({ result: "unblocked", task_id: taskId, from: "待人工", to: "待处理", reason }, null, 2));
  });
}

function cmdDispatch(a) {
  const p = resolveProject(arg(a, "project"));
  const taskId = arg(a, "task") ?? die("缺 --task");
  const j = readLedger(p);
  const task = j.todos.find((t) => t.id === taskId) ?? die(`找不到单 ${taskId}`);
  guardLayout(p,task.owner_role,task.landing,task.id);
  const env = assertEnvelope(envelope(p, task));
  if (task.status !== "待处理" || task.human_required || task.owner_role === "人") die("仅允许派发待处理的非人工任务");
  const rec = {
    jobId: `job-${sha(JSON.stringify(env)).slice(0, 12)}`,
    task_id: task.id, project_id: p.project_id, owner_role: task.owner_role,
    scope: env.scope, spec_sha256: sha(JSON.stringify(env)),
    dispatched_at: now(), settled_at: null, status: "queued",
    receipt_path: null, attempt: 1,
  };
  if (has(a, "dry")) { console.log(JSON.stringify({ dry_run: true, envelope: env, job: rec }, null, 2)); return; }
  appendJob(p, rec);
  console.log(JSON.stringify({ result: "dispatched", job: rec, envelope: env,
    hint: `把 envelope 交给 orca orchestration send --to bot:${task.owner_role} --type dispatch` }, null, 2));
}

function cmdAdd(a) {
  const p = resolveProject(arg(a, "project"));
  const role = arg(a, "role") ?? die(`缺 --role（${ROLES.join(" / ")}）`);
  if (!ROLES.includes(role)) die("未登记岗位");
  const title = arg(a, "title") ?? die("缺 --title");
  // landing 两种写法：
  //   ① 简单式（推荐，免 shell 引号地狱）：--landing A6-2:F23:ZD-05  可重复
  //   ② 完整式：--landing-json '[{"dir":"4_项目承做\\07_质量复核"}]'
  let landing = [];
  for (const spec of argsAll(a, "landing")) {
    const [sheet, cell, idx] = String(spec).split(":");
    if (!sheet) continue;
    landing.push(cell ? { sheet, cell, idx: idx ?? null } : { dir: sheet });
  }
  const lj = arg(a, "landing-json");
  if (lj) { try { landing = JSON.parse(lj); } catch { die('--landing-json 不是合法 JSON 数组'); } }
  withLock(p, () => {
    const j = readLedger(p);
    guardLayout(p,role,landing);
    j.seq = (j.seq ?? 0) + 1;
    const id = `TD-${String(j.seq).padStart(4, "0")}`;
    const task = {
      id, title,
      detail: arg(a, "detail") ?? "",
      status: "待处理",
      priority: arg(a, "priority") ?? "中",
      owner: arg(a, "owner") ?? null,
      owner_role: role,
      project_id: p.project_id,
      due_date: arg(a, "due") ?? null,
      acceptance: arg(a, "acceptance") ?? "",
      landing,
      inputs: [],
      claimed_by: null,
      claimed_at: null,
      human_required: has(a, "human"),
      source: arg(a, "source") ?? "方案",
      report_no: arg(a, "report-no") ?? null,
      evidence: arg(a, "evidence") ?? null,
      created_at: now(), updated_at: now(), updated_by: "AI",
    };
    j.todos.push(task);
    writeLedger(p, j);
    console.log(JSON.stringify({ result: "added", task }, null, 2));
  });
}

// ---------- 入口 ----------
const [cmd, ...rest] = process.argv.slice(2);
const table = {
  list: () => cmdList(),
  status: () => cmdStatus(rest),
  add: () => cmdAdd(rest),
  next: () => cmdNext(rest),
  claim: () => cmdClaim(rest),
  done: () => cmdSettle(rest, "已完成", "done"),
  block: () => cmdSettle(rest, "待人工", "blocked"),
  fail: () => cmdSettle(rest, "待人工", "failed"),
  unblock: () => cmdUnblock(rest),
  note: () => cmdNote(rest),
  dispatch: () => cmdDispatch(rest),
  help: () => console.log(`spine.mjs — 任务池领单器\n
  node spine.mjs list
  node spine.mjs status   --project <id|root>
  node spine.mjs add      --project <id> --role <角色> --title "..." [--priority 高] [--acceptance "..."] [--landing '<json>'] [--human]
  node spine.mjs next     --project <id> --role <角色>
  node spine.mjs claim    --project <id> --role <角色> [--task TD-xxxx] [--by 谁]
  node spine.mjs done     --project <id> --task TD-xxxx --receipt <项目内0.6回执路径>
  node spine.mjs block    --project <id> --task TD-xxxx --reason "..."
  node spine.mjs unblock --project <id> --task TD-xxxx --reason "..."
  node spine.mjs note    --project <id> --task TD-xxxx --text "追加说明"
  node spine.mjs dispatch --project <id> --task TD-xxxx [--dry]
\n  角色：${ROLES.join(" / ")}`),
};
if (!table[cmd]) { table.help(); process.exit(cmd ? 1 : 0); }
try { table[cmd](); }
catch (e) { console.error(`[spine] ${e.message}`); process.exit(e.exitCode ?? 2); }
