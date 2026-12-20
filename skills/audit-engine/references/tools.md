# rea-workbench 工具参考（14 个只读 + 8 个写入）

统一返回外壳：

```json
{
  "meta": {"tool": "…", "source": "…", "service_source": "…", "api_version": "2026-10-22.2",
           "snapshot": {"source_mtime": "…", "generated_at": "…", "cached": true},
           "truncated": false, "returned": 445, "total": 445,
           "notes": ["…"], "dry_run": false, "read_only": true},
  "data": {}
}
```

失败：`isError=true`，正文为
`{"ok": false, "tool": "...", "error": "...", "hint": "...", "http_status": 400,
"endpoint": "/api/ledger/gl", "error_type": "http|invalid_parameter|service_unavailable|ledger_unavailable|timeout|connection|protocol|internal_error|write_disabled|write_locked|write_verify_failed|snapshot_failed|snapshot_missing|snapshot_mismatch|rollback_verify_failed|gate_blocked"}`。

---

## 1. audit_overview

- 入参：`source?`、`include_projects?`（默认 true）
- 端点：`/api/health`（严格）+ `/api/ledger/summary` + `/api/project/profile` + `/api/projects`
- 关键返回：`api_version`、`input_kind`（gbxml/ecpa/eadt）、`ledger_ready`、
  `workpaper_registry_total`、`evidence_level`、`evidence_definitions`、
  `data_limitations[]`、`summary{accounts,balances,vouchers,trial_balance,adjustments,workpapers,…}`、
  `project`、`projects[]`、`partial_errors[]`
- 失败：账套不可用时 `error_type=ledger_unavailable`，`error` 内含路径与服务端原因。

## 2. audit_trial_balance

- 入参：`source?`、`code?`（前缀）、`level?`（all/leaf/top）、`hide_zero?`、`limit?`
- 端点：`/api/ledger/accounts`
- 返回：`rows[]`（科目编码/名称/余额方向/期初借贷/本期发生/期末借贷）、`total`、`returned`、
  `truncated`、`balance_check{…,balanced}`、`limits[]`、`columns[]`
- 注意：`balance_check` 是**全账套**口径，不随 `code` 过滤变化。

## 3. audit_account_ledger

- 入参：`source?`、`code`（必填）、`mode?`（gl/detail，默认 gl）、`period?`（仅 detail，YYYY-MM）、`limit?`
- 端点：`/api/ledger/gl` 或 `/api/ledger/detail`
- 返回：`account{code,name,direction}`、`rows[]`、`opening`、`closing`、`total`、`note`
- 失败：缺 `code` → 服务端 400（`error_type=http`），工具不补默认科目。

## 4. audit_vouchers

- 入参：`source?`、`code?`、`voucher_id?`、`period?`、`limit?`（默认 200）
- 端点：`/api/ledger/periods`（严格，用于校验期间）+ `/api/ledger/vouchers`
- 返回：`periods[]`、`period_min/max`、`rows[]`（凭证头 + `行[]`）、`total`（凭证张数）
- 校验：期间格式非 `YYYY-MM` 或不在 `periods` 内 → 400（不回落成全量凭证）。

## 5. audit_monthly_balance

- 入参：`source?`、`code?`（一级科目前缀）、`year?`、`limit?`
- 端点：`/api/ledger/monthly`
- 返回：`rows[]`（科目编码/名称/期间/期初/本期借贷/期末/方向）、`year`、`total`、`note`
- 空态：`rows=[]` + `note`（如"XXXX 年无凭证发生额"），不补 0。

## 6. audit_statements

- 入参：`source?`、`basis?`（audited/unaudited）、`system?`、`view?`（summary/full，默认 summary）
- 端点：`/api/statements`
- summary：`summary{balance_sheet,income_statement,cash_flow_statement,cash_flow_detail}`
  各含 `total`/`note`/`columns`，保留 `check`；
- full：余额表/利润表/现金流量表/现金流量明细的完整 `rows[]`。
- 返回含 `system`、`detected_by`、`basis`、`basis_note`、`check`、`limits[]`。

## 7. audit_recon

- 入参：`source?`、`scope?`（checklist/misstatement/source_compare/all）、`limit?`
- 端点：`/api/recon/checklist`、`/api/misstatement`、`/api/checkerrmsg`
- 返回：对应 `checklist` / `misstatement` / `source_compare` 三个块，失败块进 `partial_errors[]`
- 注意：`source_compare.summary.结论="不可比（底稿库无 CheckErrMsg）"` 表示**未对账**。

## 8. audit_materiality

- 入参：`source?`、`pm?`（仅测算）、`tier?`（L1/L2/L3，仅测算）
- 端点：`/api/materiality`
- 返回：`confirmed`、`config`、`gate{formal_execution_allowed,reason}`、`benchmarks[]`、
  `tiers{L1,L2,L3}`、`suggested`、`snapshot`
- 注意：本工具**不落库**；gbxml 账套 `benchmarks=[]` 属预期空态。

## 9. audit_aux

- 入参：`source?`、`action?`（dimensions/objects/object/ledger）、`dim?`、`code?`、`account?`、`period?`、`q?`、`limit?`
- 端点：`/api/aux/dimensions`、`/api/aux/objects`、`/api/aux/object`、`/api/aux/ledger`
- 必填：objects/object/ledger 需 `dim`；object/ledger 还需 `code`
- 返回：`dimensions[]`（dim/count）或 `rows[]`、`total`、`object{}`、`opening/closing`、`empty_reason`
- 空态：`empty_reason` 会同时进入 `meta.notes`；无 auxiliary 数据时**不补 0**。

## 10. audit_analysis

- 入参：`source?`、`action?`（catalog/run）、`kind?`、`params?{...}`、`limit?`
- 端点：`/api/analysis/catalog`、`/api/analysis?kind=…&<params>`
- catalog 返回：`items[]`、`total`、`unavailable[]`
- run 返回：`name`、`columns`、`rows[]`、`total`、`attrs`、`empty_reason`、`notes[]`
- 参数：`params` 的键必须来自 catalog 声明（服务端严格校验，未知参数 → 400）。

## 11. audit_report

- 入参：`source?`、`part?`（draft/notes/both）、`is_test?`
- 端点：`/api/report`、`/api/notes`
- 返回：`report{gate,opinion,materiality,misstatement,markdown,…}`、`notes{markdown,unresolved,warnings,…}`、
  `markdown_chars`、`notes_markdown_chars`
- 门禁：`gate.ready=false` 时 `meta.notes` 转述 reasons；本工具**只出草稿**，不出具、不落盘。

## 12. audit_workpapers

- 入参：`source?`、`action?`（index/summary/detail/item/refs/workspace/coverage/gaps/masters/edit_log/state/editable）、
  `id?`（item/refs/workspace/edit_log/editable 必填）、`kind?`（masters）、`limit?`
- 端点：`/api/workpaper/<action>`（edit_log → `/api/workpaper/edit-log`）
- 返回：`rows[]`/`sheets{}`/`cells[]`/`item{}`/`refs{}`/`stats{}`、`attrs.reason`、`total`
- 空态：gbxml 下 `attrs.reason` 形如"当前入口是 gbxml（目录）…不含底稿模块"，
  不可解读为"底稿齐全"；不存在的 `id` → 404（不返回示例底稿）。
- `.eadt` 实测（华泰 514 张）：`index.底稿ID` 为浮点（`13.0`），`item` 必须传整数 `13`，
  否则 400"须为整数底稿 ID"。

## 13. audit_evidence

- 入参：`source?`、`action?`（list/item/attachments）、`id?`、`workpaper_id?`、`max_chars?`（默认 4000）
- 端点：`/api/docs`、`/api/docs/item`、`/api/docs/attachments`
- 返回：`documents[]`、`stats{}`；item 返回 `text`（按 `max_chars` 截断并置 `text_truncated`/`text_total_chars`）、`chars`
- 空态：`documents=[]` 时 `meta.notes` 提示"尚未摄取任何证据文档"。
- `.eadt` 实测：`documents` 用 `doc_id`（12 位十六进制）而非 `id`；`item` 返回正文 `text`
  与 `chars`；`attachments` 按 `workpaper_id` 查，未挂接时返回空数组 + note。

## 14. audit_delivery_status

- 入参：`source?`
- 端点：`/api/workpaper/pack`、`/api/workpaper/archive`、`/api/archive/manifest`
- 返回：`pack`、`archive{archived,…}`、`manifest{available,…}`、`available`
- 空态：`pack=null`、`archived=false`、`manifest.available=false` 时原样转述，
  不得表述为"已交付归档"。

---

# 写入工具（8 个，默认关闭）

公共约定：

- 必须设 `REA_WB_WRITE_TOOLS=1`；否则一律 `isError=true / error_type=write_disabled`，不产生文件。
- 固定顺序：`dry_run=true`（将改什么 + 影响行/格/文件）→ 用户确认 → `dry_run=false` → 只读回读 → 必要时回滚。
- 写入返回 `snapshot.snapshot_id`；快照在 `<WORKBENCH_OUT_DIR>\_mcp_snapshots\<账套指纹>\<UTC>\`（与数据同侧）。
- `action=rollback + snapshot_id` 恢复并输出前后哈希；`dry_run=true` 只给回滚计划。
- 409 / `write_locked` / `write_verify_failed` 原样转述，不自动重试、不自动合并。

## 15. audit_state_save

- 入参：`source?`、`action`（save|rollback，默认 save）、`items`（整表覆盖 `{索引号: {conclusion, preparer, …}}`）、`snapshot_id?`、`dry_run?`
- 端点：`POST /api/workpaper/state`（回读 `GET /api/workpaper/state`）
- 返回：`diff{before_count, after_count, added[], removed[], changed[], affected}`、`snapshot{}`、`verify.items_equal`、`idempotent_replay`
- 幂等：同一 `items` 重复提交返回首次结果 + `idempotent_replay=true`，不重复写；回滚后自动作废该幂等记录。
- 实测：干跑/落盘/重放/回滚 7/7 PASS（`_verify\13_p2_state_after_writes.json`）。

## 16. audit_materiality_confirm

- 入参：`source?`、`action`（save|rollback）、`pm`、`te`、`trivial_threshold`、`complexity_tier?`（L1/L2/L3）、`confirmed_by`、`snapshot_id?`、`dry_run?`
- 端点：`POST /api/materiality`；回读 `GET /api/materiality`
- 返回：`before`、`would_write`、`verify{ok, after, gate_ready, confirmed_at}`
- 必填：`pm/te/trivial_threshold/confirmed_by` 四项缺一即 `invalid_parameter`，不设默认值。
- 回滚后会以 `?fresh=1` 主动刷新服务端缓存，避免门禁仍显示已确认。
- 实测：落盘后 `gate.formal_execution_allowed=true`，回滚后恢复 false。

## 17. audit_cell_write

- 入参：`source?`、`action`（write|rollback）、`id`（整数底稿 ID）、`base_revision`（首次传空串）、`edits[{row,col,value,reason}]`、`user?`、`snapshot_id?`、`dry_run?`
- 端点：`GET /api/workpaper/editable`（干跑白名单/revision）+ `PUT /api/workpaper/cell`
- 返回：`current_revision`、`cells_sample`、`verify{applied, revision, revision_after}`
- 非幂等：旧 `base_revision` 返回 409，原样告知；不自动重试、不合并。
- 实测：华泰 `.eadt` 无 `.exl` 白名单（`cells=0`），仅完成干跑，真实写入待带 `.exl` 的底稿库。

## 18. audit_export

- 入参：`source?`、`action`（report_docx|pack|archive）、`is_test?`、`scope?`、`ids?`、`archive_by?`、`note?`、`pack_id?`、`snapshot_id?`、`dry_run?`
- 端点：`POST /api/report/docx`、`POST /api/workpaper/pack`、`POST /api/workpaper/archive`
- 返回：DOCX `{path, bytes, gate, blocked}`；pack `{pack{pack_id, path, sha256}}`；archive 回读 `archived`
- 门禁：`report_docx` 门禁未过 → `error_type=gate_blocked`，不落盘（不绕过）；`archive` 需归档人 + 重要性已确认 + 包 sha256 一致。
- 快照目录：`审计报告\<指纹>`、`底稿包`、`归档`。
- 实测：pack/archive 落盘+回读+回滚 PASS；report_docx 门禁 blocked PASS。

## 19. audit_evidence_write

- 入参：`source?`、`action`（ingest|attach|detach）、`path?`（优先）、`content_base64?`（二选一）、`filename?`、`extract_facts?`、`doc_id?`、`workpaper_id?`、`snapshot_id?`、`dry_run?`
- 端点：`POST /api/docs/ingest|attach|detach`；回读 `GET /api/docs`、`/api/docs/attachments`
- 返回：`verify{doc_id, documents}` 或 `verify{attached[]}`；`duplicate_doc_id` 表示同内容已去重。
- 实测：ingest → attach → detach → 逐级回滚 PASS，文档与挂接恢复写前。

## 20. audit_adjustments_write

- 入参：`source?`、`action`（confirm|edit_entries|restore）、`base_revision?`、`decisions?[{adjust_no, decision, by, note}]`、`entries?`、`actor?`、`snapshot_id?`、`dry_run?`
- 端点：`POST /api/comm/confirmation|entries|entries/restore`；回读 `GET /api/comm/confirmation`
- 返回：`current_revision`、`groups_sample[]`、`would_write`、`verify{revision_before, revision_after}`
- 非幂等：`base_revision` 乐观锁，409 原样返回；保存后服务端清缓存，报表/报告/底稿同口径重算。
- 实测：confirm 落盘+回读+回滚 PASS；`edit_entries/restore` 因样本无人工分录仅干跑。

## 21. audit_workpaper_generate

- 入参：`source?`、`action`（generate|rollback）、`master_id`、`account?`、`index_no?`、`max_rows?`、`snapshot_id?`、`dry_run?`
- 端点：`GET /api/workpaper/masters`（干跑校验母版）+ `POST /api/workpaper/generate`
- 返回：`master_known`、`existing_files[]`、`verify{path, out_dir, target_files}`
- 产物目录：`底稿生成\<指纹>`；回滚删除本次新增文件。
- 实测：母版 `ecpa__函证清单及函证结果汇总表(中注协)` 实写+回读+回滚 PASS。

## 22. audit_project_profile_set

- 入参：`source?`、`action`（save|rollback）、`period_end`（YYYY-MM-DD）、`standard`（企业会计准则/小企业会计准则/企业会计制度）、`variant?`、`confirmed_by`（服务端必填）、`note?`、`snapshot_id?`、`dry_run?`
- 端点：`GET/POST /api/project/profile`
- 返回：`before`（已保存设置）、`would_write`、`catalog[{key, variants[{key, available}]}]`、`warnings[]`
- 注意：会改变报表口径与模板套件，建议人工在界面复核；回滚恢复 `项目设置`。
- 实测：实写+只读回读+回滚 PASS。
