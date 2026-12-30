# Personal Agent Core v0.1

本地优先的个人记忆内核与 MCP 服务，为日常对话提供可追溯的记忆与思考工具。

项目理念与长期方向见 [VISION.md](./VISION.md)。

## 模块

- **M1 记忆内核**：JSONL 事件账本与 SQLite 查询索引，支持历史追溯、提案审批与记忆投影。
- **M2 思维画布**：围绕念头生成分支、质疑和记忆关联，支持后台生长与节点折起。
- **M3 MCP 服务**：通过 stdio 提供记忆读取、检索、提议和审批工具。

## 本地运行

需要 Python 3.11 或更新版本。在项目根目录运行（Windows PowerShell）：

```powershell
python -m venv .venv
& .\.venv\Scripts\python.exe -m pip install -e .
& .\.venv\Scripts\python.exe -m pytest
```

启动 MCP 服务：

```powershell
& .\.venv\Scripts\python.exe run_mcp.py
```

服务等待客户端发送 stdio 协议消息。客户端配置见 [MCP 挂载指南](docs/MCP_SETUP.md)。

启动本地工作台：

```powershell
& .\.venv\Scripts\python.exe run_workbench.py
```

默认访问 http://127.0.0.1:8765。使用 `--port` 修改端口，使用 `--no-open` 禁止自动打开浏览器。
