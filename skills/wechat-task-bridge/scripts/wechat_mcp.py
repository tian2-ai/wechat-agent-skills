#!/usr/bin/env python3
"""Expose one local WeChat archive to a trusted MCP client via stdio."""

import argparse
import json
from pathlib import Path
import subprocess
import sys

from mcp.server.fastmcp import FastMCP


def build_server(archive, agent_script, include_text=False):
    server = FastMCP("wechat-archive")
    command = [sys.executable, "-X", "utf8", str(agent_script), "--home", str(archive)]
    text_options = [] if include_text else ["--metadata-only"]

    def query(*args, limit=None, term=None):
        if limit is not None:
            if not 1 <= limit <= 30:
                raise ValueError("limit must be between 1 and 30")
            args = (*args, f"--limit={limit}")
        if term is not None:
            args = (*args, "--", term)
        try:
            result = subprocess.run(
                [*command, *args], capture_output=True, check=False, timeout=15, encoding="utf-8"
            )
            data = json.loads(result.stdout) if result.returncode == 0 else None
        except (OSError, ValueError, subprocess.TimeoutExpired):
            data = {"ok": False, "error": "Archive query failed or timed out"}
        if not isinstance(data, dict) or data.get("ok") is not True:
            return json.dumps({"ok": False, "error": "Query unavailable for this archive or filter"})
        return json.dumps(data, ensure_ascii=False)

    @server.tool()
    def wechat_status() -> str:
        """Show the bound archive's coverage, counts and last successful import."""
        return query("status")

    @server.tool()
    def wechat_chats(name: str = "", limit: int = 10) -> str:
        """Find candidate conversations by display name. Use the returned chat ID."""
        return query("chats", f"--name={name}", limit=limit)

    @server.tool()
    def wechat_messages(chat: str, since: str = "", until: str = "", cursor: str = "", limit: int = 10) -> str:
        """Read a conversation by exact ID. Dates are YYYY-MM-DD in Asia/Shanghai, until exclusive."""
        if not chat.strip():
            raise ValueError("Specify the exact chat ID")
        filters = [f"--{key}={value}" for key, value in (("since", since), ("until", until), ("cursor", cursor)) if value]
        return query("messages", f"--chat={chat}", *filters, *text_options, limit=limit)

    @server.tool()
    def wechat_search(term: str, since: str, chat: str = "", limit: int = 10) -> str:
        """Find a literal term since a date, optionally scoped to an exact chat ID."""
        if not since or not 1 <= len(term.strip()) <= 120:
            raise ValueError("Specify since (YYYY-MM-DD) and a term of 1 to 120 characters")
        options = [f"--chat={chat}"] if chat else []
        return query("search", f"--since={since}", *options, *text_options, limit=limit, term=term)

    @server.tool()
    def wechat_inbox_links(limit: int = 10, offset: int = 0) -> str:
        """List pending article links from the bound archive's File Transfer Assistant."""
        return query("inbox", "--kind=link", "--status=pending", f"--offset={offset}", limit=limit)

    @server.tool()
    def wechat_favorite_links(limit: int = 10, offset: int = 0) -> str:
        """List WeChat's native saved articles for the bound archive."""
        return query("favorites", "--links", f"--offset={offset}", limit=limit)

    return server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True, help="One existing wechat-agent --home directory")
    default_script = Path(__file__).resolve().parents[2] / "wechat-agent/scripts/wechat_agent.py"
    parser.add_argument("--agent-script", type=Path, default=default_script)
    parser.add_argument("--include-text", action="store_true", help="Return bounded message text to the MCP client")
    args = parser.parse_args()
    archive = args.archive.expanduser().resolve()
    agent_script = args.agent_script.expanduser().resolve()
    if not (archive / "archive.db").is_file() or not agent_script.is_file():
        parser.error("Specify an existing archive directory and wechat_agent.py")
    build_server(archive, agent_script, args.include_text).run(transport="stdio")


if __name__ == "__main__":
    main()
