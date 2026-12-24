---
name: qcc-batch-export
description: >
  企查查（qcc.com）批量查询工商信息并导出 Excel 的可复用工程化流程，用 ego-browser(ego-lite)
  复用用户已登录的会员会话执行。适用年审中“往来并户核查 / 关联方识别 / 企业身份核验 / 函证主体核实”：
  给一份企业名单，批量查现名、曾用名、统一社会信用代码、法定代表人、登记状态、注册地址等并导出表格，
  再回写底稿并户核查表（A6-99 类）。当用户提到“企查查批量查询/工商核查导出/并户或关联方核验/
  用 ego-lite 查企查查”，或提供企业名单要求联网核验时使用。需要用户已在 ego-lite 登录企查查会员
  （VIP 足够，SVIP 字段不取）。附可运行 ego 脚本模板与下载轮询，避免重复试错。
allowed-tools: Bash(ego-browser:*)
license: Proprietary
metadata:
  version: "2.0"
  updated: "2026-12-11"
  domain: audit
  depends-on: "ego-browser skill; pine-dsh core/src/tb-import.mjs (xlsx 解析)"
---

# 企查查批量工商核查导出（工程化版）

把一份企业名单在企查查做批量工商核验并导出 Excel，用于年审往来并户、关联方识别、函证主体核实。
本 skill 提供**可直接运行的 ego 脚本模板**（登录检测→批量查询→提交导出→下载记录取件）、
**下载轮询**、**导出解析与核对**、**回写映射**与**验收标准**，无需重演试错。

## 何时用 / 不用

- 用：年审现场需对一批往来/关联方企业核验现名、曾用名、统一社会信用代码、法人、登记状态、地址。
- 不用：单家企业即时查询（直接 `tianyancha-cn`/`tyc-mcp` 更快）；需要 SVIP 维度（营业收入/科创分等，本账号无权限）。

## 前置条件（先自检）

1. 用户已用 **ego-lite** 登录企查查会员（VIP）。脚本会探测登录态；未登录则 `handOff()` 交用户登录。
2. 本机装有 `ego-browser`（`ego-browser skill` 能输出指南）。
3. 解析导出件依赖 pine-dsh `core/src/tb-import.mjs`（纯 Node，无第三方包）；路径用环境变量 `PINE_CORE` 覆盖，默认见脚本。
4. 合规：仅在用户自有会员额度内查询/导出（页面显示“今日已导出 x/10 次”）；不绕过计费/配额/反爬。

## 五条关键事实（踩过坑，必须遵守）

1. **导出文件落到浏览器默认下载目录 `C:\Users\<user>\Downloads\`，不触发 CDP `download` 事件。**
   `page.waitForEvent("download")` 永远抓不到——这是最大误区。提交导出后改为**轮询 Downloads 新 xlsx**（见 `wait_download.mjs`）。
2. **点“导出”只是提交申请**，企查查后台异步生成（状态“文档生成成功”）。真正下载在
   `个人中心 → 常用功能 → 下载记录`（`https://www.qcc.com/web/user/download?type=1`）：
   找到记录，勾选行 → 点顶部“批量下载”（或行内 ↓ 图标 `icon_xiazai`）。
3. **字段弹窗默认“VIP 全勾、SVIP 不勾”**。不要手动勾 SVIP 区（最新年报营业收入/企查分/科创分/是否小微企业），
   否则触发 SVIP 付费墙。VIP 默认字段已含曾用名、统一社会信用代码、法定代表人，足够并户/关联方核验。
4. 批量查询输入框：一行一个企业名或统一社会信用代码，上限 2 万；“移除匹配失败 / 移除重复”默认勾选。
5. 下载记录接口 `GET /api/userCenter/getDownloadList?type=1&page=1&pageSize=20`（用页面 cookie `page.fetch` 直取 JSON：
   `data.list[].{id,searchkey,filename,companynumber,status,createdate}`，`status=2`=生成成功）。
   前端列表虚拟渲染，DOM 不一定抓得到行——**优先用接口定位记录，再用 UI 触发下载**。

## 标准执行流程（每轮一个 ego 脚本，PowerShell 5.1 用 `-e import`）

> ego-lite 每个脚本是独立进程；taskSpace id 与 Page 标签跨进程保留，JS 变量不保留。
> 用 `scripts/qcc.config.json` 传参（脚本内读绝对路径；ego 不继承 shell 环境变量）。

```text
0) 准备名单 → qcc.config.json 的 namesFile（一行一个企业全称/信用代码）
1) node scripts/ego/01_login_check.mjs        # 新建/复用空间，探测登录，打印 spaceId
2) node scripts/ego/02_batch_query.mjs         # 进批量查询→填名单→提交→读匹配结果（含“曾用名匹配”证据）
3) node scripts/ego/03_submit_export.mjs       # 导出全部→保持 VIP 默认→点导出（仅提交申请）
4) node scripts/ego/04_download_records.mjs    # 去下载记录→接口定位最新记录→勾选→批量下载
5) node scripts/wait_download.mjs              # 轮询 Downloads 直到 xlsx 落盘且大小稳定
6) node scripts/parse_qcc_export.mjs <xlsx> <outdir>   # 解析为核对表 CSV + 关键列
7) 人工复核曾用名/漏字是否同一主体 → 回写底稿（见“回写映射”）
```

执行 ego 脚本的入口（PowerShell 5.1 唯一可靠形式，中文只在文件里，不进 `-e`）：

```powershell
ego-browser nodejs -e "await import('file:///C:/Users/<user>/.../scripts/ego/01_login_check.mjs')"
```

## 回写映射（导出列 → A6-99 类并户核查表）

| 导出列 | 含义 | 回写目标 | 门禁 |
|---|---|---|---|
| 原文件导入名称 | 账面名称 | A6-99 B 列 | 原样 |
| 企业名称 | 工商现名 | A6-99 C 列 | 一致才并 |
| 匹配方式 | 企业名匹配/曾用名匹配/失败 | 备注 | 曾用名匹配=并户线索 |
| 统一社会信用代码 | 唯一主体标识 | 核对键 | **同码才判同一主体** |
| 曾用名 | 历史名 | I 列审定名称依据 | 人工确认 |
| 法定代表人 | 关联判断 | 关联方线索 | 与账套法人交叉 |

## 边界条件与失败态

| 类别 | 处理 |
|---|---|
| 未登录 / 登录过期 | 01 脚本探测到“登录/注册”即 `handOff()`，请用户在 ego-lite 登录后回“continue” |
| 滑块/验证码 | 不自动破解；`handOff()` 交人工，完成后同空间续跑 |
| 匹配失败企业 | 保留为“未匹配”，不猜；多为账面漏字/错字，转人工 |
| 重复企业 | “移除重复”默认开；导出前核对去重数 |
| SVIP 付费墙 | 见关键事实 3；只点一次导出，若弹付费墙关窗、保持 VIP 默认重来 |
| 导出额度用尽 | 页面“今日已导出 x/10”，达上限次日再导或改 `tyc-mcp` 兜底 |
| 下载没出现 | 先查 Downloads（关键事实 1），再查下载记录接口 status |
| 大名单 | 分批（每批 ≤ 若干，按会员）；单批上限 2 万 |

## 验收标准（二值、可执行）

- AC-1 给定 N 家企业名单，导出 xlsx 存在且行数 = 匹配成功数（去重后），落在 `~/Downloads`。
- AC-2 解析核对表含列：企业名称、匹配方式、登记状态、法定代表人、统一社会信用代码、曾用名。
- AC-3 对“曾用名匹配/匹配失败”的记录，核对表能定位到具体企业与期望信用代码，逐条给一致/不符。
- AC-4 全流程不写入源账套、不上传客户资料；导出件与截图落项目留证目录。
- AC-5 任一 AC 不满足，明确报失败原因（未登录/额度/付费墙/无落盘），不谎报成功。

## 合规边界（硬约束）

- 载荷只允许企业全称与统一社会信用代码；禁止携带账套金额、凭证摘要、个人往来、影像（工作区 SEC-03）。
- 导出件是第三方佐证数据：曾用名/漏字**不得自动并户**，必须人工确认同一主体后才写底稿结论。
- 联网核查只在 ego-lite/Trae 侧执行；**不进 DSH 插件**（插件内 `EGRESS_POLICY` 默认关闭出域）。
- 客户数据项目结清即删；核查证据（截图/导出）按审计留痕要求保存。

## 兜底：天眼查双源

企查查额度用尽或字段不足时，改用已配置的 `tyc-mcp`（天眼查官方远程 MCP，OAuth）或 `tianyancha-cn` skill
做同一批企业的交叉核验；两源信用代码应一致，不一致转人工。本 skill 不重复实现天眼查链路。

## 关联技能

- 并户核查完整 SOP（名单全量 → 工商核验 → 同码归户 → 真假双向判定 → min 与判性 → 落底稿 A6-99）：skill `audit-wanglai-binghu`。

## 参考脚本

- `scripts/ego/01_login_check.mjs` … `04_download_records.mjs`：ego 执行模板（读 `qcc.config.json`）。
- `scripts/wait_download.mjs`：轮询 Downloads 直到目标 xlsx 落盘且大小稳定。
- `scripts/parse_qcc_export.mjs`：解析企查查导出 xlsx → 关键列 + 核对 CSV（依赖 pine-dsh core）。
- `scripts/qcc.config.example.json`：参数样例（复制为 `qcc.config.json` 后填）。
