# workbench/ — 年审智能工作台（随仓库分发的运行引擎）

本目录是审计引擎与 `rea-workbench` MCP 的 Python 源码，和 `toolkit/`、`mcp/` 一起构成仓库自带的审计运行时。克隆后无需原机器的 原工作区。

## 组成

| 路径 | 用途 |
|---|---|
| `workbench/` | 引擎核心包：账套读取（eCPA/eadt/xlsx/XML）、科目/报表/勾稽/附注分析、底稿模型、门禁与知识库等 |
| `workbench/rules/` | 引擎使用的 JSON 规则与报表/报告模板（不含第三方模板语料 `wp_corpus`） |
| `scripts/serve_web.py` | 引擎 HTTP 服务入口；`--source <账套>` `--port 8790` |
| `scripts/preflight.py` | 引擎启动前环境自检 |
| `scripts/bootstrap_env.py`、`scripts/doctor.py`、`scripts/serve_api.py` | 环境自检 / 诊断 / API 辅助入口 |
| `pyproject.toml`、`requirements.lock.txt` | Python 包与锁定依赖 |
| `env.example` | 可选本地配置示例（复制为 `.env`，已忽略；模型密钥只放本机 `.env` 或环境变量） |

## 快速构建（由 `install\bootstrap.ps1` 自动完成）

```powershell
python -m venv workbench\.venv
workbench\.venv\Scripts\python.exe -m pip install -r workbench\requirements.lock.txt
workbench\.venv\Scripts\python.exe -m pip install --no-deps -e workbench
```

`install\bootstrap.ps1` 会完成上述虚拟环境与依赖安装，并填写 `env.local.ps1` 与 `toolkit\config\engine.json`。

## 说明

- `workbench/.venv`、`.env`、输出目录、`_runtime` 均不入 Git。
- 第三方底稿模板语料 `workbench/rules/wp_corpus`（约 200 MB，8218 个 `.xls/.xlsx/.exl` 文件）不在公开仓库中；核心引擎与 MCP 读取工具不依赖它，缺失时相关模板原型查询会按空语料降级。如需底稿模板原型匹配，把该目录放到 `workbench\workbench\rules\wp_corpus` 即可。
- 所有规则与脚本已去除客户数据、个人姓名与本机绝对路径；实际账套文件永远只放项目本地，不进入仓库。
