# 项目承揽 Bot（业务约定书与报价函）操作手册

## 1. 定位

「项目承揽」是跨业务线的承揽阶段岗位：读项目材料 → 判断业务类型 → 匹配经批准模板 → 起草业务约定书/报价函草稿 → 程序校验/PDF 预览 → 交用户或业务负责人复核。不签发、不盖章、不对外发送、不参与项目承做。

- Orca 角色目录：`roles/engagement/SOUL.md`（Bot 名「项目承揽」）
- 技能：`skills/audit-engagement/SKILL.md` 及 `references/`
- 模板：`templates/engagement/`（`manifest.json` 管字段、版本、SHA256、状态）
- 工具：`toolkit/engagement.py`（经 `toolkit/audit_ops.py` 以 `audit.cmd engagement ...` 调用）
- 测试：`toolkit/test_engagement.py`（全部使用虚构数据）
- 委托信息确认单模板：`tasks/engagement-intake.template.json`

## 2. 安装

先创建 Orca Bot「项目承揽」（目录名按本机实际，如 `bot-8`/`bot-9`），在 `install/targets.local.json` 的 `orca` 增加 `"engagement": "<实际目录>"`，然后：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File install\orca.ps1 -Roles engagement -Check
powershell -NoProfile -ExecutionPolicy Bypass -File install\orca.ps1 -Roles engagement
```

安装脚本会把角色提示词、技能、启动器与 MCP 配置写入该 Bot 家目录，并记录 `workmode-installed.json`。Bot 名称须与 `install/workmode.json` 的 title「项目承揽」一致（安装脚本会校验）。

## 3. 使用流程

1. 用户直接找「项目承揽」Bot，或在项目中由业务负责人调用；说明项目文件夹/委托背景。
2. Bot 只读学习项目材料并生成《委托信息确认单》；遇到歧义或收费/日期等未确认项，列明并询问。
3. 选择模板（`templates/engagement/manifest.json`）；已批准模板直接填字段，参考先例模板（`special-audit-reference`）只能起草待复核参考稿并明确提示。
4. 在项目 `3_项目承揽\` 下新建草稿目录，保存 `spec.json`，运行：

```powershell
bin\audit.cmd engagement check  <spec.json>
bin\audit.cmd engagement render <spec.json> <不存在的输出目录> --pdf
```

5. Bot 核对输出 docx/PDF 与校验结果，按固定格式汇报。正式对外前由用户/负责人（必要时法务）复核；正式输出放入项目 `3_项目承揽\`。

## 4. 业务范围

| 首期已配置正式模板 | 说明 |
|---|---|
| 财务报表审计（企业会计准则/企业会计制度/小企业会计准则等） | `financial-audit` |
| 高企专审（研发费用结构明细表+高新技术产品收入） | `high-tech-special`；如需同时做年报，按组合场景另出一份 `financial-audit` |
| 验资（变更验资、新设验资） | `capital-verification-change` / `capital-verification-new` |
| 税所-企业所得税汇算清缴 | `tax-cit`（主体：无锡东林税务师事务所有限公司） |
| 税所-研发费用加计扣除 | `tax-rd`（主体：无锡东林税务师事务所有限公司） |
| 报价函 | `quotation`（不替代正式约定书） |

**参考先例**：`special-audit-reference` 来自本所同类专项审计项目已用先例，仅为起草参考稿；不得视为经法务确认的通用模板。其他专项审计、司法鉴定、财务尽调、竣工决算、政府购买服务合同等暂未入正式模板库，只做识别与分流（如用户明确要求且找到本所同类先例，可按 reference 方式起草待复核稿）。

## 5. 字段与校验

- 模板字段、默认值、可空项见 `manifest.json`；业务规则见 `skills/audit-engagement/references/template-map.md`。
- `engagement check` 校验：必填、未知字段、日期/年度格式与一致性、金额格式、大小写金额一致、高企分项合计、模板 SHA256。
- `engagement render` 只替换 `{{字段}}` 占位符，不改条款；自动清除作者/修改人等个人信息为 `audit-workmode`；输出目录必须不存在，防覆盖。
- 未确认收费/日期/份数时允许留空，工具在结果 `blanks` 列出；不得沿用模板历史值或编造。

## 6. 数据与安全

- 客户数据只留在项目 `3_项目承揽\`；不写入仓库、共享知识库、长期记忆或其它项目。
- 模板与示例已脱敏；`templates/engagement/*.docx` 不含客户名、金额样例、个人联系方式或历史年份。
- 飞书知识库链接见 `skills/audit-engagement/references/feishu-knowledge.md`，只读参考，不写客户信息。

## 7. 模板维护

1. 先改源模板（或由法务/负责人确认新文本），用虚构字段渲染并转 PDF 检查分页和签章栏。
2. 更新 `templates/engagement/<file>`、`manifest.json`（版本、SHA256、字段）与 `skills/audit-engagement/references/template-map.md`。
3. 运行 `python -X utf8 -B toolkit\test_engagement.py`；提交前跑 `install\preflight.ps1`（模板二进制属敏感文件，核对后按仓库规则处理）。
4. 变更涉及法律条款或全员作业口径时走分支/评审并更新 `CHANGELOG.md`、`VERSION`。

## 8. 已知边界

- 模板中的争议解决、付款、违约等条款沿用本所现行模板/先例；未做法务逐条重审。
- `special-audit-reference` 仅参考先例，不覆盖所有专项审计类型；更多业务类型待后续逐类调研后入库。
- 当前无单文件合并版约定书；组合使用多份独立文件输出。
- 不自动识别扫描件 PDF 全文；Bot 可借助已有 PDF/OCR 技能读取材料，但关键字段须回到来源核对。
