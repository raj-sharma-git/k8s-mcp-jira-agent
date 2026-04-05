"""
FetchLogsNode — calls the MCP get_aks_logs tool to retrieve filtered AKS logs.

State consumed:  pod_name, minutes
State produced:  raw_logs, log_fetch_success, log_line_count
                 (sets error on hard failure)
"""

import logging

from agent.state import IncidentState
from core import log_stream, mcp_client

logger = logging.getLogger(__name__)


async def fetch_logs_node(state: IncidentState) -> dict:
    pod_name = state["pod_name"]
    minutes  = state["minutes"]

    logger.info("[FetchLogsNode] START  pod=%r  minutes=%d", pod_name, minutes)

    result = await mcp_client.get_aks_logs(pod_name, minutes)

    if not result.get("success"):
        error_msg = result.get("error", "Unknown error from get_aks_logs")
        logger.error("[FetchLogsNode] FAILED  error=%r", error_msg)
        return {
            "raw_logs":          "",
            "log_fetch_success": False,
            "log_line_count":    0,
            "error":             f"FetchLogsNode: {error_msg}",
            "node_history":      ["fetch_logs"],
        }

    logs       = result.get("logs", "")
    line_count = result.get("line_count", 0)

    logger.info(
        "[FetchLogsNode] DONE  lines=%d  chars=%d",
        line_count, len(logs),
    )

    log_stream.emit("log_content", {
        "pod_name":   pod_name,
        "line_count": line_count,
        "chars":      len(logs),
        "logs":       logs,          # full text — frontend truncates for display
    })

    return {
        "raw_logs":          logs,
        "log_fetch_success": True,
        "log_line_count":    line_count,
        "node_history":      ["fetch_logs"],
    }
