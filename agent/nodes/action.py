"""
ActionNode — creates the Jira ticket and assigns it to the right team.

Calls two MCP tools in sequence:
  1. create_jira_ticket  →  gets ticket_id
  2. assign_ticket       →  routes to DEV / DEVOPS / INFRA

State consumed:  issue_summary, severity, key_indicators,
                 recommended_action, classification,
                 classification_reasoning, raw_logs
State produced:  ticket_id, ticket_url, ticket_duplicate, assignment_result
"""

import logging

from agent.state import IncidentState
from core import jira_mcp_client

logger = logging.getLogger(__name__)


def _build_description(state: IncidentState) -> str:
    """Compose the Jira ticket body from incident state."""
    indicators = "\n".join(f"  • {i}" for i in state.get("key_indicators", []))
    log_excerpt = state.get("raw_logs", "")
    if len(log_excerpt) > 2000:
        log_excerpt = log_excerpt[:2000] + "\n... [truncated]"

    return (
        f"*Severity:* {state.get('severity', 'UNKNOWN')}\n"
        f"*Classification:* {state.get('classification', 'UNKNOWN')}\n"
        f"*Confidence:* {state.get('classification_confidence', 0.0):.0%}\n"
        f"*Reasoning:* {state.get('classification_reasoning', '')}\n\n"
        f"*Key Indicators:*\n{indicators}\n\n"
        f"*Recommended Action:*\n{state.get('recommended_action', '')}\n\n"
        f"*Log Excerpt:*\n{{code}}\n{log_excerpt}\n{{code}}"
    )


async def action_node(state: IncidentState) -> dict:
    logger.info("[ActionNode] START  category=%s", state.get("classification"))

    summary     = state["issue_summary"]
    category    = state["classification"]
    description = _build_description(state)

    # ── Step 1: Create ticket ─────────────────────────────────────────────────
    ticket_result = await jira_mcp_client.create_jira_ticket(
        summary=summary,
        category=category,
        description=description,
    )

    if not ticket_result.get("success"):
        error_msg = ticket_result.get("error", "Unknown error from create_jira_ticket")
        logger.error("[ActionNode] Ticket creation failed: %s", error_msg)
        return {
            "error":        f"ActionNode (create): {error_msg}",
            "node_history": ["action"],
        }

    ticket_id  = ticket_result["ticket_id"]
    ticket_url = ticket_result.get("url", "")
    duplicate  = ticket_result.get("duplicate", False)

    logger.info(
        "[ActionNode] Ticket %s  duplicate=%s  url=%s",
        ticket_id, duplicate, ticket_url,
    )

    # ── Step 2: Assign ticket ─────────────────────────────────────────────────
    assign_result = await jira_mcp_client.assign_ticket(
        ticket_id=ticket_id,
        team=category,
    )

    if not assign_result.get("success"):
        # Ticket exists but assignment failed — partial success
        logger.warning(
            "[ActionNode] Assignment failed for %s: %s",
            ticket_id, assign_result.get("error"),
        )
    else:
        logger.info(
            "[ActionNode] Assigned %s to team=%s", ticket_id, category
        )

    logger.info("[ActionNode] DONE  ticket=%s", ticket_id)
    return {
        "ticket_id":         ticket_id,
        "ticket_url":        ticket_url,
        "ticket_duplicate":  duplicate,
        "assignment_result": assign_result,
        "node_history":      ["action"],
    }
