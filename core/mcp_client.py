"""
Async MCP client — connects to the running MCP SSE server and calls tools.

Opens a fresh SSE connection per call (stateless / connection-pool-friendly).
All public functions return plain Python dicts matching the tool's return
schema, or {"success": False, "error": "..."} on transport / parsing failure.
"""

import json
import logging
from typing import Any

from mcp import ClientSession
from mcp.client.sse import sse_client

from config.settings import settings
from core import log_stream

logger = logging.getLogger(__name__)


async def call_tool(tool_name: str, arguments: dict[str, Any]) -> dict:
    """
    Call a tool on the MCP server and return its result as a dict.

    Args:
        tool_name:  Name of the registered MCP tool.
        arguments:  Keyword arguments passed to the tool.

    Returns:
        The tool's return value (a dict), or
        {"success": False, "error": "..."} on failure.
    """
    logger.info("[MCPClient] → %s(%s)", tool_name, _fmt_args(arguments))
    log_stream.emit("mcp_call", {
        "tool":   tool_name,
        "server": settings.mcp_server_url,
        "args":   _fmt_args(arguments),
    })

    try:
        async with sse_client(settings.mcp_server_url) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                result = await session.call_tool(tool_name, arguments)

        # FastMCP serialises dict return values as JSON text content
        if not result.content:
            logger.error("[MCPClient] %s returned empty content", tool_name)
            log_stream.emit("mcp_result", {"tool": tool_name, "success": False,
                                           "preview": "empty content"})
            return {"success": False, "error": "Tool returned empty content"}

        content_item = result.content[0]

        if not hasattr(content_item, "text"):
            logger.error("[MCPClient] %s returned non-text content", tool_name)
            log_stream.emit("mcp_result", {"tool": tool_name, "success": False,
                                           "preview": "non-text content"})
            return {"success": False, "error": "Tool returned non-text content"}

        parsed = _safe_json(content_item.text)
        logger.info("[MCPClient] ← %s success=%s", tool_name, parsed.get("success"))

        # Build a short human-readable preview for the log window
        preview = _result_preview(tool_name, parsed)
        log_stream.emit("mcp_result", {
            "tool":    tool_name,
            "success": parsed.get("success", True),
            "preview": preview,
        })
        return parsed

    except Exception as exc:
        logger.exception("[MCPClient] Transport error calling %s: %s", tool_name, exc)
        log_stream.emit("mcp_result", {"tool": tool_name, "success": False,
                                       "preview": str(exc)})
        return {"success": False, "error": f"MCP transport error: {exc}"}


# ── Typed helpers (avoid raw string tool names at call sites) ─────────────────

async def get_aks_logs(pod_name: str, minutes: int = 30) -> dict:
    return await call_tool("get_aks_logs", {"pod_name": pod_name, "minutes": minutes})


async def create_jira_ticket(
    summary: str, category: str, description: str = ""
) -> dict:
    return await call_tool(
        "create_jira_ticket",
        {"summary": summary, "category": category, "description": description},
    )


async def assign_ticket(ticket_id: str, team: str) -> dict:
    return await call_tool("assign_ticket", {"ticket_id": ticket_id, "team": team})


# ── Internal helpers ──────────────────────────────────────────────────────────

def _safe_json(text: str) -> dict:
    """Parse JSON; fall back to a success wrapper for plain strings."""
    try:
        val = json.loads(text)
        if isinstance(val, dict):
            return val
        return {"success": True, "value": val}
    except json.JSONDecodeError:
        return {"success": True, "raw": text}


def _result_preview(tool_name: str, result: dict) -> str:
    """Build a single-line human-readable summary of a tool result."""
    if tool_name == "get_aks_logs":
        lc = result.get("line_count", 0)
        pf = result.get("pods_found", "?")
        return f"{lc} relevant log line(s) from {pf} pod(s)"
    if tool_name == "create_jira_ticket":
        tid = result.get("ticket_id", "?")
        dup = " (duplicate)" if result.get("duplicate") else ""
        return f"ticket={tid}{dup}  url={result.get('url','')}"
    if tool_name == "assign_ticket":
        return f"assigned {result.get('ticket_id','?')} → {result.get('assignee','?')} ({result.get('team','?')})"
    # generic fallback
    keys = [k for k in result if k not in ("success",)]
    return "  ".join(f"{k}={str(result[k])[:40]}" for k in keys[:4])


def _fmt_args(args: dict) -> str:
    """Compact single-line repr of tool arguments for log messages."""
    parts = []
    for k, v in args.items():
        if isinstance(v, str) and len(v) > 60:
            parts.append(f"{k}={v[:57]!r}...")
        else:
            parts.append(f"{k}={v!r}")
    return ", ".join(parts)
