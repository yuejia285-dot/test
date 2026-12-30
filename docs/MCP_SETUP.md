# 挂载人生伴侣记忆

以下用 `C:/path/to/companion-core` 作为示例，请替换为你的项目绝对路径。先在 PowerShell 安装依赖：

```powershell
& "C:/path/to/companion-core/.venv/Scripts/python.exe" -m pip install -e "C:/path/to/companion-core"
```

## Codex

将以下内容合并到 `~/.codex/config.toml`，保留已有配置：

```toml
[mcp_servers.companion-memory]
command = "C:/path/to/companion-core/.venv/Scripts/python.exe"
args = ["C:/path/to/companion-core/run_mcp.py"]
env = { COMPANION_DATA_DIR = "C:/path/to/companion-core/data" }
```

重启或重新加载 Codex 后运行 `codex mcp list`，也可在 Codex 中输入 `/mcp` 查看连接。试着说：

> 用人生伴侣的 get_memory_context 获取当前记忆，再告诉我有哪些与今天问题相关的边界。

挂载后客户端按需调用工具。若希望每次讨论前读取，可在客户端的个人指令中加入上面这项要求。

## 通用 MCP JSON

适用于使用 `mcpServers` 格式的客户端；将此项合并到其 MCP 配置：

```json
{
  "mcpServers": {
    "companion-memory": {
      "command": "C:/path/to/companion-core/.venv/Scripts/python.exe",
      "args": ["C:/path/to/companion-core/run_mcp.py"],
      "env": {
        "COMPANION_DATA_DIR": "C:/path/to/companion-core/data"
      }
    }
  }
}
```

未设置 `COMPANION_DATA_DIR` 时默认使用工程的 `data/`。首次启动会初始化空账本。服务使用 stdio；直接启动后等待协议消息属于正常现象。

## 对话中的记忆变更

让模型调用 `propose_memory_update`，查看返回的提案编号，再用 `list_pending_proposals` 审阅。只有本人明确同意或拒绝后，才让模型调用 `review_proposal`。提案本身不改变生效记忆。

协议参考：[Codex MCP 配置](https://learn.chatgpt.com/docs/extend/mcp?surface=cli) · [Python SDK v1](https://py.sdk.modelcontextprotocol.io/v1/)。
