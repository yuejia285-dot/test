"""Run the local memory MCP server over stdio."""
from companion_core.mcp.server import create_mcp_server


if __name__ == "__main__":
    create_mcp_server().run(transport="stdio")
