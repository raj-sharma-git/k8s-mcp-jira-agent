"""
DecisionNode — pure logic gate; no LLM call.

Decides whether to create a Jira ticket based on:
  1. Whether an issue was actually detected
  2. Whether the severity meets the configured threshold
  3. Whether upstream nodes reported errors

State consumed:  issue_detected, severity, classification, error
State produced:  needs_ticket, skip_reason
"""

import logging

from config.settings import settings
from agent.state import IncidentState

logger = logging.getLogger(__name__)

# Numeric rank for severity thresholds (higher = more severe)
_SEVERITY_RANK: dict[str, int] = {
    "LOW":      0,
    "MEDIUM":   1,
    "HIGH":     2,
    "CRITICAL": 3,
}


def _severity_meets_threshold(severity: str) -> bool:
    actual    = _SEVERITY_RANK.get(severity.upper(), 0)
    threshold = _SEVERITY_RANK.get(settings.min_severity_for_ticket.upper(), 1)
    return actual >= threshold


async def decision_node(state: IncidentState) -> dict:
    logger.info("[DecisionNode] START")

    # ── Hard stop on upstream error ───────────────────────────────────────────
    if state.get("error"):
        reason = f"Workflow error prevented analysis: {state['error']}"
        logger.warning("[DecisionNode] skip — %s", reason)
        return {
            "needs_ticket": False,
            "skip_reason":  reason,
            "node_history": ["decision"],
        }

    # ── No incident detected ──────────────────────────────────────────────────
    if not state.get("issue_detected"):
        reason = "No issue detected in logs."
        logger.info("[DecisionNode] skip — %s", reason)
        return {
            "needs_ticket": False,
            "skip_reason":  reason,
            "node_history": ["decision"],
        }

    # ── Severity below threshold ──────────────────────────────────────────────
    severity = state.get("severity", "LOW")
    if not _severity_meets_threshold(severity):
        reason = (
            f"Severity {severity!r} is below the ticket threshold "
            f"({settings.min_severity_for_ticket!r})."
        )
        logger.info("[DecisionNode] skip — %s", reason)
        return {
            "needs_ticket": False,
            "skip_reason":  reason,
            "node_history": ["decision"],
        }

    # ── Missing classification ─────────────────────────────────────────────────
    if not state.get("classification"):
        reason = "Issue detected but classification failed — cannot route ticket."
        logger.warning("[DecisionNode] skip — %s", reason)
        return {
            "needs_ticket": False,
            "skip_reason":  reason,
            "node_history": ["decision"],
        }

    # ── All checks pass — create ticket ───────────────────────────────────────
    logger.info(
        "[DecisionNode] TICKET REQUIRED  severity=%s  category=%s",
        severity, state["classification"],
    )
    return {
        "needs_ticket": True,
        "skip_reason":  "",
        "node_history": ["decision"],
    }
