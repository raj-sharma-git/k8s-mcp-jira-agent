"""
MCP Server — AKS Incident Automation

Exposes one tool over SSE transport:
  • get_aks_logs  – fetch filtered Kubernetes container logs

Jira operations are handled directly by the agent via mcp-atlassian (stdio).

Run with:
    python main.py server
"""

import logging
import sys

from mcp.server.fastmcp import FastMCP

import mcp_server.aks_logs as _aks
from config.settings import settings

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    stream=sys.stderr,
)
logger = logging.getLogger(__name__)

mcp = FastMCP(
    "AKS Incident Automation",
    host=settings.mcp_server_host,
    port=settings.mcp_server_port,
)


# ── Tool: get_aks_logs ────────────────────────────────────────────────────────

@mcp.tool()
def get_aks_logs(pod_name: str, minutes: int = 30) -> dict:
    """
    Fetch AKS container logs from Azure Monitor Log Analytics.

    Queries ContainerLogV2, pre-filters to error/warning lines, and
    truncates the result to a safe size for downstream LLM consumption.

    Args:
        pod_name: Full or partial Kubernetes pod name to search for.
        minutes:  Number of minutes to look back from now (default: 30).

    Returns a dict with keys:
        success    (bool)  – whether the query succeeded
        logs       (str)   – filtered log text
        line_count (int)   – number of relevant lines returned
        pod_name   (str)
        minutes    (int)
        error      (str)   – present only on failure
    """
    logger.info("[MCP:get_aks_logs] pod=%r minutes=%d", pod_name, minutes)
    return _aks.fetch_aks_logs(pod_name, minutes)


# ── Entry point ───────────────────────────────────────────────────────────────

if __name__ == "__main__":
    logger.info(
        "Starting AKS MCP server on %s:%d",
        settings.mcp_server_host,
        settings.mcp_server_port,
    )
    mcp.run(transport="sse")
