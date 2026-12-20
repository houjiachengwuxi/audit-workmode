# qcc-batch-export 设计说明（dev-grill-docs 产出）

> Status: ALIGNED ｜ Last updated: 2026-12-11 ｜ 由 v1（纯文字 SOP）升级

## Background
v1 只写清“怎么做”，但未来 agent 仍需重演本次 20+ 轮试错（下载不触发 CDP、SVIP 付费墙、下载记录取件）。
v2 目标：把一手跑通的流程固化成**可直接运行的脚本模板 + 轮询 + 回写映射 + 验收标准**。

## In scope
- 企查查单源批量工商核查 → 导出 xlsx → 解析核对 → 回写 A6-99 类并户表（人工确认门禁）。
- 4 个 ego 脚本模板（登录检测 / 批量查询 / 提交导出 / 下载记录取件）+ wait_download 轮询 + parse 解析。
- 失败态与合规边界、二值验收标准。

## Out of scope
- 天眼查链路实现（仅引用 `tyc-mcp`/`tianyancha-cn` 作兜底，不重复实现）。
- 绕过会员配额/反爬/验证码破解。
- 把联网核查写进 DSH 插件（出域隔离，插件 `EGRESS_POLICY` 默认关闭）。
- 自动并户判定（曾用名/漏字须人工确认同一主体）。

## Assumptions
- 用户已在 ego-lite 登录企查查 VIP；本机有 pine-dsh core（可用 PINE_CORE 覆盖路径）。
- 下载走浏览器默认目录 `~/Downloads`，非 CDP download 事件。

## Solution（最小可用）
配置驱动（`qcc.config.json`）+ 分轮 ego 脚本；spaceId 跨进程持久化；下载记录优先用接口 `getDownloadList` 定位、UI 触发“批量下载”；`wait_download.mjs` 轮询大小稳定；`parse_qcc_export.mjs` 出核对表 CSV 并高亮并户线索。

## Edge cases & risks
| 类别 | 说明 |
|---|---|
| 边界 | 名单空/超 2 万分批；匹配失败/重复保留标注 |
| 失败态 | 未登录、验证码、SVIP 付费墙、额度 10/日用尽、下载未落盘 |
| 风险 | 把“点导出”当完成；手动勾 SVIP；自动并户误判 |
| 缓解 | 关键事实 1–5；03 脚本自动取消 SVIP 勾选；回写门禁“同信用代码才判同一主体” |

## Acceptance criteria
- AC-1 N 家名单 → 导出 xlsx 落 `~/Downloads`，行数 = 去重匹配成功数。
- AC-2 核对表含：企业名称/匹配方式/登记状态/法定代表人/统一社会信用代码/曾用名。
- AC-3 曾用名匹配/失败记录被高亮为并户线索，逐条给期望信用代码。
- AC-4 全程不写源账套、不外传客户资料；导出件+截图落项目留证目录。
- AC-5 任一失败给明确原因，不谎报成功。

## Core entities (ontology)
| Entity | 关键字段 | 关系 |
|---|---|---|
| 企业名单项 | 账面名/信用代码 | 输入 |
| 批量查询任务 | spaceId, 匹配成功/失败/重复 | 产出结果页 |
| 导出记录 | id, searchkey, status=2, createdate | 下载记录接口 |
| 工商核对表 | 现名/曾用名/信用代码/法人/状态 | 回写 A6-99 |

## 实测证据（示例，已脱敏）
- 12 家输入 → 匹配成功 11（含 2 重复）、失败 1（名称少字导致未命中）。
- 并户线索逐条核验：信用代码一致才判定为同一主体；涉及法定代表人的关联关系一律标"待人工确认"。
- v2 脚本自检：parse 正常解析导出文件并高亮并户线索；wait_download 命中落盘文件。

## Interview metadata
- Mode: --quick（用户跳过追问，采纳推荐范围：企查查单源 + 工程化）
- Status: ALIGNED