# tasks/ — 任务模板、验收标准、复核清单

这里只放**母版**，不放任何项目的真实任务、真实待办或真实客户信息。真实任务由运行时落在各项目自己的目录里（`<项目根>\待办台账\todos.json`、`<项目根>\dispatch\units\U-xxxx.json`、`<项目根>\dispatch\jobs.jsonl`），由 spine / 角色 bot 读写。

| 文件 | 用途 | 谁用 |
|---|---|---|
| `dispatch-envelope.template.json` | 跨 bot 派单信封（9 个必填字段；缺 `project_root` 一律拒执） | 负责人派单 |
| `unit.template.json` | 作业单元 unit（`dispatch\units\U-xxxx.json` 的形状） | 所有角色领单/回写 |
| `acceptance-criteria.md` | 通用验收标准 + 门禁退出码 + 角色专属验收 + 必须停的情形 | 派单时抄进 `acceptance`；验收时逐条对 |
| `review-checklist.md` | 复核清单：一级复核（负责人）与二三级/终审（总审） | 负责人、总审 |
| `workmode-record.template.json` | 项目开工时记录“本项目使用的 workmode 版本” | 负责人 / 维护者 |

## 用法

1. **开工**：复制 `workmode-record.template.json` → `<项目根>\0_协同工作区\workmode-record.json`，填入实际版本号（`VERSION`）与 commit（`git rev-parse --short HEAD`）。
2. **派单**：按 `dispatch-envelope.template.json` 填 9 个字段；验收判据从 `acceptance-criteria.md` 取对应条目写具体（可机器判）。
3. **领单**：按 `unit.template.json` 建/领 unit，写回 `state` / `claimed_by` / `artifacts`。
4. **复核**：按 `review-checklist.md` 逐层过；一票否决项命中即"不得签发"。
5. **发版后**：已在做项目的 `workmode-record.json` 不追改；新项目用新版本；如中途升级，在记录里追加一条并写明原因。

## 约定

- 模板里的 `<...>` 是给人填的占位；与安装脚本用的 `{{TOOLKIT}}` 等双花括号占位符不是一套，别混用。
- 模板正文不放真实客户名、金额、路径；示例值一律用 `<项目编号>`、`<科目录>` 等占位。
