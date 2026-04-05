"""
LangGraph orchestrator — wires nodes into a deterministic incident workflow.

Graph topology:

    START
      │
      ▼
  fetch_logs          ← MCP: get_aks_logs
      │
      ▼
  analyze_logs        ← LLM: is there an issue? what severity?
      │
      ▼
  classify            ← LLM: DEV / DEVOPS / INFRA
      │
      ▼
  decision            ← pure logic: should we open a ticket?
      │
    ┌─┴──────────────┐
    │ needs_ticket   │ !needs_ticket
    ▼                ▼
  action            END
  (create + assign)
    │
    ▼
   END

Token usage is tracked per run via core.llm.start_token_tracking().
Each completed run is persisted to data/runs.json via core.store.
"""

import logging
import time

from langgraph.graph import END, START, StateGraph

from agent.nodes.action import action_node
from agent.nodes.analyze_logs import analyze_logs_node
from agent.nodes.classify import classify_node
from agent.nodes.decision import decision_node
from agent.nodes.fetch_logs import fetch_logs_node
from agent.state import IncidentState, initial_state
from core import log_stream, store
from core.llm import start_token_tracking

logger = logging.getLogger(__name__)


# ── Conditional router ────────────────────────────────────────────────────────

def _route_after_decision(state: IncidentState) -> str:
    if state.get("error"):
        logger.warning("[Router] Hard stop due to error — skipping action node")
        return END

    if state.get("needs_ticket"):
        logger.info("[Router] Routing → action")
        return "action"

    logger.info(
        "[Router] No ticket needed (%s) — ending workflow",
        state.get("skip_reason", "reason unknown"),
    )
    return END


# ── Node wrapper for state-transition logging ─────────────────────────────────

def _logged(name: str, fn):
    """Wrap a node function to log state and emit live events."""
    async def _wrapper(state: IncidentState) -> dict:
        history = state.get("node_history", [])
        logger.info(
            "── Node %-15s  history=%s",
            name,
            " → ".join(history) if history else "(start)",
        )
        log_stream.emit("node_start", {"node": name})
        # Tag current node so LLM events are labelled correctly
        token = log_stream.current_node.set(name)
        try:
            updates = await fn(state)
        finally:
            log_stream.current_node.reset(token)
        logger.info(
            "── Node %-15s  updates=%s",
            name,
            list(updates.keys()),
        )
        log_stream.emit("node_end", {"node": name, "keys": list(updates.keys())})
        return updates
    _wrapper.__name__ = name
    return _wrapper


# ── Graph construction ────────────────────────────────────────────────────────

def _build_graph() -> StateGraph:
    graph = StateGraph(IncidentState)

    graph.add_node("fetch_logs",   _logged("fetch_logs",   fetch_logs_node))
    graph.add_node("analyze_logs", _logged("analyze_logs", analyze_logs_node))
    graph.add_node("classify",     _logged("classify",     classify_node))
    graph.add_node("decision",     _logged("decision",     decision_node))
    graph.add_node("action",       _logged("action",       action_node))

    graph.add_edge(START,          "fetch_logs")
    graph.add_edge("fetch_logs",   "analyze_logs")
    graph.add_edge("analyze_logs", "classify")
    graph.add_edge("classify",     "decision")

    graph.add_conditional_edges(
        "decision",
        _route_after_decision,
        {"action": "action", END: END},
    )

    graph.add_edge("action", END)

    return graph.compile()


# Compile once at import time — the compiled graph is thread/task-safe
_graph = _build_graph()


# ── Public API ────────────────────────────────────────────────────────────────

async def run_incident_workflow(pod_name: str, minutes: int = 30) -> dict:
    """
    Execute the full incident analysis workflow for the given pod.

    Tracks token usage and wall-clock duration, then persists the run
    to data/runs.json for the dashboard.

    Args:
        pod_name: Full or partial Kubernetes pod name.
        minutes:  Log look-back window in minutes.

    Returns:
        Final state dict augmented with performance metadata:
          _input_tokens, _output_tokens, _total_tokens, _llm_calls, _duration
    """
    token_tracker = start_token_tracking()
    start_time    = time.monotonic()

    log_stream.clear()
    log_stream.emit("run_start", {"pod_name": pod_name, "minutes": minutes})

    state = initial_state(pod_name, minutes)

    logger.info("═══ Workflow START  pod=%r  minutes=%d ═══", pod_name, minutes)

    final: IncidentState = await _graph.ainvoke(state)  # type: ignore[assignment]

    duration = time.monotonic() - start_time

    total_tokens = token_tracker["input_tokens"] + token_tracker["output_tokens"]
    logger.info(
        "═══ Workflow END  %.2fs  tokens=%d  nodes=%s ═══",
        duration,
        total_tokens,
        " → ".join(final.get("node_history", [])),
    )
    log_stream.emit("run_end", {
        "pod_name":     pod_name,
        "duration":     round(duration, 2),
        "total_tokens": total_tokens,
        "error":        final.get("error") or "",
    })

    # Persist to run history (non-blocking — runs in the same thread, file I/O)
    store.save_run(dict(final), token_tracker, duration)

    # Return state augmented with performance metadata for CLI display
    result = dict(final)
    result["_input_tokens"]  = token_tracker["input_tokens"]
    result["_output_tokens"] = token_tracker["output_tokens"]
    result["_total_tokens"]  = token_tracker["input_tokens"] + token_tracker["output_tokens"]
    result["_llm_calls"]     = token_tracker["calls"]
    result["_duration"]      = round(duration, 2)
    return result
