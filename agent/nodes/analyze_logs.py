"""
AnalyzeLogsNode — sends filtered logs to Claude and extracts a structured
incident analysis.

State consumed:  raw_logs, log_fetch_success, error
State produced:  issue_detected, issue_summary, severity,
                 key_indicators, recommended_action
                 (sets error on failure; skips gracefully if no logs)
"""

import logging

from agent.prompts import (
    ANALYZE_PROMPT,
    ANALYZE_REQUIRED_KEYS,
    ANALYZE_SYSTEM,
)
from agent.state import IncidentState
from core.llm import call_llm_json

logger = logging.getLogger(__name__)


async def analyze_logs_node(state: IncidentState) -> dict:
    logger.info("[AnalyzeLogsNode] START")

    # Bail early if an upstream node already failed
    if state.get("error"):
        logger.warning("[AnalyzeLogsNode] Skipping — upstream error: %s", state["error"])
        return {"node_history": ["analyze_logs"]}

    if not state.get("log_fetch_success"):
        logger.warning("[AnalyzeLogsNode] Skipping — log fetch was not successful")
        return {
            "issue_detected":     False,
            "issue_summary":      "Log fetch failed; cannot analyse.",
            "severity":           "LOW",
            "key_indicators":     [],
            "recommended_action": "Investigate log fetching connectivity.",
            "node_history":       ["analyze_logs"],
        }

    logs = state["raw_logs"]

    if not logs.strip():
        logger.info("[AnalyzeLogsNode] No log content — marking clean")
        return {
            "issue_detected":     False,
            "issue_summary":      "No error or warning logs found.",
            "severity":           "LOW",
            "key_indicators":     [],
            "recommended_action": "No action required.",
            "node_history":       ["analyze_logs"],
        }

    prompt = ANALYZE_PROMPT.format(logs=logs)

    try:
        analysis = await call_llm_json(
            prompt,
            required_keys=ANALYZE_REQUIRED_KEYS,
            system=ANALYZE_SYSTEM,
        )
    except ValueError as exc:
        logger.error("[AnalyzeLogsNode] LLM validation failed: %s", exc)
        return {
            "error":          f"AnalyzeLogsNode: {exc}",
            "issue_detected": False,
            "node_history":   ["analyze_logs"],
        }

    # Normalise severity to uppercase
    severity = str(analysis.get("severity", "LOW")).upper()
    if severity not in ("LOW", "MEDIUM", "HIGH", "CRITICAL"):
        logger.warning("[AnalyzeLogsNode] Unknown severity %r — defaulting to MEDIUM", severity)
        severity = "MEDIUM"

    logger.info(
        "[AnalyzeLogsNode] DONE  issue_detected=%s  severity=%s",
        analysis["issue_detected"], severity,
    )
    return {
        "issue_detected":     bool(analysis["issue_detected"]),
        "issue_summary":      str(analysis["issue_summary"]),
        "severity":           severity,
        "key_indicators":     list(analysis.get("key_indicators", [])),
        "recommended_action": str(analysis.get("recommended_action", "")),
        "node_history":       ["analyze_logs"],
    }
