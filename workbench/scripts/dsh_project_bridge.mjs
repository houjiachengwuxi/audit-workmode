#!/usr/bin/env node
/**
 * DeepSeek harness / Node 侧的项目包桥接。
 *
 * 依赖已经运行的项目工作台（默认 http://127.0.0.1:8767）：
 *   node scripts/dsh_project_bridge.mjs state  --project <项目根>
 *   node scripts/dsh_project_bridge.mjs list   --project <项目根>
 *   node scripts/dsh_project_bridge.mjs get 955210 --project <项目根>
 *   node scripts/dsh_project_bridge.mjs write 955210 --project <项目根> --cells-file cells.json --actor dsh
 *   node scripts/dsh_project_bridge.mjs write 955210 --project <项目根> --formulas-file formulas.json --actor dsh
 *   node scripts/dsh_project_bridge.mjs structure 955210 --project <项目根> --ops-file ops.json --dry-run
 *   node scripts/dsh_project_bridge.mjs region 955210 --project <项目根> --region-file region.json
 *
 * 说明：写入走 POST /api/project/paper/write；事件由服务端写入 events.jsonl。
 * 传 --formulas-file 时服务端会调用 Excel COM 重算并回读缓存值。
 */
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

const argv = process.argv.slice(2);
const command = argv[0] || "state";

function arg(name, fallback = "") {
  const i = argv.indexOf(name);
  return i >= 0 && argv[i + 1] ? argv[i + 1] : fallback;
}

const base = arg("--base", "http://127.0.0.1:8767").replace(/\/+$/, "");
const project = arg("--project", "");
const actor = arg("--actor", "dsh");
const source = arg("--source", "dsh");
const reason = arg("--reason", "");

async function api(path, options = {}) {
  const res = await fetch(base + path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  const body = await res.json().catch(() => ({}));
  if (!res.ok || body.ok !== true) {
    throw new Error(body.hint || body.error || `HTTP ${res.status}`);
  }
  return body.data;
}

async function ensureProject() {
  if (!project) return;
  const state = await api("/api/project/state").catch(() => null);
  const current = state && state.root ? resolve(state.root) : "";
  const wanted = resolve(project);
  if (current !== wanted) {
    await api("/api/project/open", {
      method: "POST",
      body: JSON.stringify({ path: wanted, actor, source, reason: "DSH 打开项目" }),
    });
  }
}

function jsonFromArgs(fileFlag, inlineFlag) {
  const file = arg(fileFlag, "");
  if (file) return JSON.parse(readFileSync(file, "utf8"));
  const inline = arg(inlineFlag, "");
  if (inline) return JSON.parse(inline);
  return {};
}

async function main() {
  if (command === "state") {
    await ensureProject();
    console.log(JSON.stringify(await api("/api/project/state"), null, 2));
    return;
  }
  if (command === "list") {
    await ensureProject();
    console.log(JSON.stringify(await api("/api/project/papers"), null, 2));
    return;
  }
  if (command === "get") {
    const id = argv[1];
    if (!id) throw new Error("get 需要底稿 ID");
    await ensureProject();
    console.log(JSON.stringify(await api(`/api/project/paper?id=${encodeURIComponent(id)}`), null, 2));
    return;
  }
  if (command === "write") {
    const id = argv[1];
    if (!id) throw new Error("write 需要底稿 ID");
    await ensureProject();
    const cells = jsonFromArgs("--cells-file", "--cells");
    const formulas = jsonFromArgs("--formulas-file", "--formulas");
    if (!Object.keys(cells).length && !Object.keys(formulas).length) {
      throw new Error("write 需要 --cells-file/--cells 或 --formulas-file/--formulas");
    }
    const result = await api("/api/project/paper/write", {
      method: "POST",
      body: JSON.stringify({
        id: Number(id),
        cells,
        formulas,
        recalc: argv.includes("--recalc") || Object.keys(formulas).length > 0,
        actor,
        source,
        reason,
        base_hash: arg("--base-hash", ""),
        base_structure: arg("--base-structure", ""),
      }),
    });
    console.log(JSON.stringify(result, null, 2));
    return;
  }
  if (command === "structure") {
    const id = argv[1];
    if (!id) throw new Error("structure 需要底稿 ID");
    await ensureProject();
    const ops = jsonFromArgs("--ops-file", "--ops");
    if (!Array.isArray(ops) || !ops.length) {
      throw new Error("structure 需要 --ops-file/--ops（JSON 数组）");
    }
    const result = await api("/api/project/paper/structure", {
      method: "POST",
      body: JSON.stringify({
        id: Number(id),
        ops,
        dry_run: argv.includes("--dry-run"),
        base_structure: arg("--base-structure", ""),
        allow_formula_break: argv.includes("--allow-formula-break"),
        actor,
        source,
        reason,
      }),
    });
    console.log(JSON.stringify(result, null, 2));
    return;
  }
  if (command === "region") {
    const id = argv[1];
    if (!id) throw new Error("region 需要底稿 ID");
    await ensureProject();
    const region = jsonFromArgs("--region-file", "--region");
    if (!region || !region.range) {
      throw new Error("region 需要 --region-file/--region（含 range）");
    }
    const result = await api("/api/project/paper/region", {
      method: "POST",
      body: JSON.stringify({
        id: Number(id),
        region,
        apply_mark: !argv.includes("--no-mark"),
        actor,
        source,
        reason,
      }),
    });
    console.log(JSON.stringify(result, null, 2));
    return;
  }
  throw new Error(`未知命令：${command}`);
}

main().catch((error) => {
  console.error(String(error && error.message ? error.message : error));
  process.exit(1);
});
