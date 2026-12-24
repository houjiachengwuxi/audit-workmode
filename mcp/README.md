# mcp/ — rea-workbench MCP Server 与模板

本目录既是 Orca 的 MCP 模板目录，也直接包含可运行的 `rea-workbench` MCP server 源码（从原工作区迁入），克隆后由 `install\orca.ps1` 直接指向 `mcp\server.py`。

## 文件

| 路径 | 说明 |
|---|---|
| `server.py`、`service.py`、`schemas.py`、`tools_read.py`、`tools_write.py`、`tools_session.py`、`workbench_client.py` | MCP stdio 服务与其 HTTP 代理客户端 |
| `rea-workbench.template.json` | 写入各 bot `<bot home>\.orca\bot-tools.json` 的模板 |
| `README.md` | 本文件 |

## 连接关系

```text
Orca bot -> bin\mcp-workbench.cmd -> workbench\.venv python + mcp\server.py
         -> HTTP 127.0.0.1:<WORKMODE_ENGINE_PORT> -> workbench process (serve_web.py)
```

- 只读工具默认开启；写入工具需显式设置 `REA_WB_WRITE_TOOLS=1`。
- `mcp/server.py` 默认按仓库根定位 `workbench/`；可用 `WORKMODE_WORKBENCH` / `REA_WB_WORKBENCH` 覆盖。
- 运行时状态目录 `mcp\_runtime\` 与各 bot 的 `bot-tools.json` 备份不入 Git。
- 安装脚本会合并 `rea-workbench` 到 `.orca\bot-tools.json`，保留其它 server，并在变更前备份。
- DSH 侧不自动改 `cordis` / profile 配置；Orca bot 的 MCP 配置由 `install\orca.ps1` 完成。
