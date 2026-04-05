"""
Run history store — persists workflow results to data/runs.json.

Each record captures the full incident outcome plus LLM token usage
and wall-clock duration so the dashboard can display performance metrics.
Keeps the last MAX_RUNS records (oldest evicted first).
"""

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

_RUNS_FILE = Path("data/runs.json")
MAX_RUNS   = 200


# ── Persistence ───────────────────────────────────────────────────────────────

def _load() -> list[dict]:
    if not _RUNS_FILE.exists():
        return []
    try:
        return json.loads(_RUNS_FILE.read_text())
    except (json.JSONDecodeError, OSError):
        return []


def _save(runs: list[dict]) -> None:
    _RUNS_FILE.parent.mkdir(parents=True, exist_ok=True)
    _RUNS_FILE.write_text(json.dumps(runs, indent=2))


# ── Public API ────────────────────────────────────────────────────────────────

def save_run(state: dict, tokens: dict, duration: float) -> str:
    """
    Persist a completed workflow run.

    Args:
        state:    Final IncidentState dict from the graph.
        tokens:   Dict from token tracker: {input_tokens, output_tokens, calls}.
        duration: Wall-clock seconds for the full workflow.

    Returns:
        The run ID (short UUID).
    """
    runs = _load()

    input_t  = tokens.get("input_tokens", 0)
    output_t = tokens.get("output_tokens", 0)

    record: dict = {
        "id":               str(uuid.uuid4())[:8],
        "timestamp":        datetime.now(timezone.utc).isoformat(),
        "pod_name":         state.get("pod_name", ""),
        "minutes":          state.get("minutes", 30),
        "duration_seconds": round(duration, 2),
        # log
        "log_fetch_success": state.get("log_fetch_success", False),
        "log_line_count":   state.get("log_line_count", 0),
        # analysis
        "issue_detected":   state.get("issue_detected", False),
        "issue_summary":    state.get("issue_summary", ""),
        "severity":         state.get("severity", ""),
        "key_indicators":   state.get("key_indicators", []),
        "recommended_action": state.get("recommended_action", ""),
        # classification
        "classification":            state.get("classification", ""),
        "classification_confidence": round(state.get("classification_confidence", 0.0), 4),
        "classification_reasoning":  state.get("classification_reasoning", ""),
        # decision + action
        "needs_ticket":    state.get("needs_ticket", False),
        "skip_reason":     state.get("skip_reason", ""),
        "ticket_id":       state.get("ticket_id"),
        "ticket_url":      state.get("ticket_url"),
        "ticket_duplicate": state.get("ticket_duplicate", False),
        # tokens
        "input_tokens":    input_t,
        "output_tokens":   output_t,
        "total_tokens":    input_t + output_t,
        "llm_calls":       tokens.get("calls", 0),
        # meta
        "node_history":    state.get("node_history", []),
        "error":           state.get("error"),
    }

    runs.insert(0, record)
    _save(runs[:MAX_RUNS])
    return record["id"]


def load_runs(limit: int = 50) -> list[dict]:
    return _load()[:limit]


def get_stats() -> dict:
    """Aggregate stats across all stored runs for the dashboard summary cards."""
    runs = _load()
    if not runs:
        return {
            "total_runs": 0, "tickets_created": 0,
            "avg_tokens": 0, "avg_confidence": 0.0,
            "avg_duration": 0.0,
        }

    tickets    = [r for r in runs if r.get("ticket_id")]
    with_issue = [r for r in runs if r.get("issue_detected")]
    total_tok  = sum(r.get("total_tokens", 0) for r in runs)
    conf_sum   = sum(r.get("classification_confidence", 0) for r in with_issue)
    dur_sum    = sum(r.get("duration_seconds", 0) for r in runs)

    return {
        "total_runs":     len(runs),
        "tickets_created": len(tickets),
        "avg_tokens":     round(total_tok / len(runs)),
        "avg_confidence": round(conf_sum / max(len(with_issue), 1) * 100, 1),
        "avg_duration":   round(dur_sum / len(runs), 1),
    }
