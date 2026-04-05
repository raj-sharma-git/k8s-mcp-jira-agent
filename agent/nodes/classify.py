"""
ClassifyNode — asks Claude which team (DEV / DEVOPS / INFRA) owns the incident.

State consumed:  issue_detected, issue_summary, severity,
                 key_indicators, recommended_action, error
State produced:  classification, classification_confidence,
                 classification_reasoning
"""

import logging

from agent.prompts import (
    CLASSIFY_PROMPT,
    CLASSIFY_REQUIRED_KEYS,
    CLASSIFY_SYSTEM,
)
from agent.state import IncidentState
from core.llm import call_llm_json

logger = logging.getLogger(__name__)

_VALID_CATEGORIES = {"DEV", "DEVOPS", "INFRA"}


async def classify_node(state: IncidentState) -> dict:
    logger.info("[ClassifyNode] START")

    # Propagate upstream errors without LLM round-trip
    if state.get("error"):
        logger.warning("[ClassifyNode] Skipping — upstream error: %s", state["error"])
        return {"node_history": ["classify"]}

    if not state.get("issue_detected"):
        logger.info("[ClassifyNode] No issue detected — skipping classification")
        return {
            "classification":            "",
            "classification_confidence": 0.0,
            "classification_reasoning":  "No incident to classify.",
            "node_history":              ["classify"],
        }

    prompt = CLASSIFY_PROMPT.format(
        issue_summary=state["issue_summary"],
        key_indicators=", ".join(state.get("key_indicators", [])),
        severity=state["severity"],
        recommended_action=state.get("recommended_action", ""),
    )

    try:
        result = await call_llm_json(
            prompt,
            required_keys=CLASSIFY_REQUIRED_KEYS,
            system=CLASSIFY_SYSTEM,
        )
    except ValueError as exc:
        logger.error("[ClassifyNode] LLM validation failed: %s", exc)
        return {
            "error":        f"ClassifyNode: {exc}",
            "node_history": ["classify"],
        }

    category = str(result.get("category", "")).strip().upper()
    if category not in _VALID_CATEGORIES:
        logger.warning(
            "[ClassifyNode] Invalid category %r from LLM — defaulting to DEVOPS", category
        )
        category = "DEVOPS"

    confidence = float(result.get("confidence", 0.5))
    confidence = max(0.0, min(1.0, confidence))   # clamp to [0, 1]

    logger.info(
        "[ClassifyNode] DONE  category=%s  confidence=%.2f",
        category, confidence,
    )
    return {
        "classification":            category,
        "classification_confidence": confidence,
        "classification_reasoning":  str(result.get("reasoning", "")),
        "node_history":              ["classify"],
    }
