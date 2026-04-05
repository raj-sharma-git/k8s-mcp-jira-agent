"""
Shared LangGraph state for the AKS incident workflow.

Every node reads from and writes back to this typed dict.
The `node_history` field uses `Annotated[list, operator.add]` so LangGraph
automatically appends node names rather than replacing the list.
"""

from __future__ import annotations

import operator
from typing import Annotated, Optional, TypedDict


class IncidentState(TypedDict):
    # ── Input ─────────────────────────────────────────────────────────────────
    pod_name: str
    minutes:  int

    # ── FetchLogsNode ─────────────────────────────────────────────────────────
    raw_logs:          str
    log_fetch_success: bool
    log_line_count:    int

    # ── AnalyzeLogsNode ───────────────────────────────────────────────────────
    issue_detected:     bool
    issue_summary:      str
    severity:           str          # LOW | MEDIUM | HIGH | CRITICAL
    key_indicators:     list[str]
    recommended_action: str

    # ── ClassifyNode ──────────────────────────────────────────────────────────
    classification:            str    # DEV | DEVOPS | INFRA
    classification_confidence: float  # 0.0 – 1.0
    classification_reasoning:  str

    # ── DecisionNode ──────────────────────────────────────────────────────────
    needs_ticket: bool
    skip_reason:  str   # human-readable explanation when needs_ticket=False

    # ── ActionNode ────────────────────────────────────────────────────────────
    ticket_id:         Optional[str]
    ticket_url:        Optional[str]
    ticket_duplicate:  bool
    assignment_result: Optional[dict]

    # ── Meta ──────────────────────────────────────────────────────────────────
    error:        Optional[str]
    node_history: Annotated[list[str], operator.add]


def initial_state(pod_name: str, minutes: int) -> IncidentState:
    """Return a zeroed-out state ready for graph invocation."""
    return IncidentState(
        pod_name=pod_name,
        minutes=minutes,
        raw_logs="",
        log_fetch_success=False,
        log_line_count=0,
        issue_detected=False,
        issue_summary="",
        severity="LOW",
        key_indicators=[],
        recommended_action="",
        classification="",
        classification_confidence=0.0,
        classification_reasoning="",
        needs_ticket=False,
        skip_reason="",
        ticket_id=None,
        ticket_url=None,
        ticket_duplicate=False,
        assignment_result=None,
        error=None,
        node_history=[],
    )
