// ego 脚本共享库：定位配置、读取名单、写回 spaceId。
// 用 import.meta.url 解析同包路径，避免硬编码机器绝对路径。
import { readFileSync, writeFileSync, existsSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { dirname, join } from 'node:path'

export const SCRIPTS_DIR = dirname(dirname(fileURLToPath(import.meta.url))) // .../scripts
export const ROOT_DIR = dirname(SCRIPTS_DIR) // .../qcc-batch-export

function configPath() {
  // 优先 scripts/qcc.config.json，回退 example
  const p = join(SCRIPTS_DIR, 'qcc.config.json')
  return existsSync(p) ? p : join(SCRIPTS_DIR, 'qcc.config.example.json')
}

export function loadConfig() {
  return JSON.parse(readFileSync(configPath(), 'utf8'))
}

export function saveConfig(patch) {
  const p = join(SCRIPTS_DIR, 'qcc.config.json')
  const cur = existsSync(p) ? JSON.parse(readFileSync(p, 'utf8')) : {}
  writeFileSync(p, JSON.stringify({ ...cur, ...patch }, null, 2), 'utf8')
}

export function readNames(cfg) {
  const f = cfg.namesFile
  if (!f || !existsSync(f)) throw new Error('namesFile 不存在：' + f)
  if (f.toLowerCase().endsWith('.json')) {
    const j = JSON.parse(readFileSync(f, 'utf8'))
    const arr = Array.isArray(j) ? j : j[cfg.namesKey || 'companies'] || j.names || j.companies || []
    return arr.map(String).filter(Boolean)
  }
  return readFileSync(f, 'utf8').split(/\r?\n/).map(s => s.trim()).filter(Boolean)
}

// 统一入口：接管或新建空间。cfg.spaceId 为 null 时新建并写回。
export async function openSpace(cfg) {
  if (cfg.spaceId) {
    try { return await takeOverTaskSpace(cfg.spaceId) } catch (e) {
      // 空间可能仍归 agent
      try { return await taskSpace(cfg.spaceId) } catch { throw e }
    }
  }
  const task = await taskSpace(cfg.spaceName || '企查查批量查询')
  saveConfig({ spaceId: task.spaceId })
  return task
}