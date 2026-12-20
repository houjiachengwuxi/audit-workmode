# mcp/ — MCP 连接模板

`rea-workbench.template.json` 是安装后写入 Orca bot 的 `<bot home>\.orca\bot-tools.json` 的模板，形状与现有可用的 `bot-tools.json` 一致：

```json
{ "servers": [ { "name": "rea-workbench", "command": "...\\bin\\mcp-workbench.cmd", "args": [] } ] }
```

- 占位符 `{{BOT_HOME}}` 由 `install/orca.ps1` 按目标 bot 家目录渲染；模板是 JSON，渲染在解析之后对字段值做，避免 Windows 反斜杠破坏 JSON 转义。
- 安装脚本是**合并**而不是覆盖：同名 server（`rea-workbench`）原地替换，`bot-tools.json` 里其它 server 保留；有变更时先备份为 `bot-tools.json.bak-<时间戳>`。
- 依赖 `WORKMODE_PYTHON` 与 `WORKMODE_MCP_SERVER`：两者缺一时不会生成 `mcp-workbench.cmd`，也就不会写 MCP 配置（避免指向一个不存在的启动器）。
- `mcp-workbench.cmd` 默认 `REA_WB_WRITE_TOOLS=0`（只读工具）；需要写工具时由人显式改环境，不靠模板悄悄打开。
- DSH 侧的 MCP 注册方式尚未确认，`install/dsh.ps1` **不自动改** DSH 的 cordis / profile 配置，见 `docs/onboarding.md` 的待办。
