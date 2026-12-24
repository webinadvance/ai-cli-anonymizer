"""Read-only adapter for the installed local Gmail MCP, run by its own Python."""
import os
import runpy
from pathlib import Path

from mcp.server.mcpserver import MCPServer

SOURCE = Path.home() / ".local/share/gmail-readonly-mcp/server.py"
READ = ("gmail_list_labels", "gmail_search_messages", "gmail_get_message", "gmail_get_thread")


def main():
    mcp = MCPServer("gmail-local")
    if os.environ.get("ZYTTO_GMAIL") == "1":
        # agy blocks direct model traffic. Only this connector needs the Gmail API.
        for key in ("NO_PROXY", "no_proxy"):
            os.environ[key] = "gmail.googleapis.com,www.googleapis.com,oauth2.googleapis.com"
        functions = runpy.run_path(str(SOURCE))
        for name in READ:
            mcp.tool()(functions[name])
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
