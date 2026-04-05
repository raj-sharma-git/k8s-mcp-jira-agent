"""
Live event bus for the dashboard log stream.

Any part of the backend calls emit() with a typed event dict.
The SSE endpoint in frontend/app.py subscribes a queue per client,
pre-seeded with recent history, and forwards events as Server-Sent Events.

Event types:
  run_start     – workflow began
  run_end       – workflow finished (or errored)
  node_start    – a LangGraph node began executing
  node_end      – a LangGraph node finished
  llm_call      – LLM request sent (shows node, model, prompt preview)
  llm_response  – LLM response received (shows snippet + token counts)
  token_update  – running token totals for the active run
  log           – generic INFO/WARNING/ERROR log line
"""

import asyncio
import contextvars
import time
from collections import deque

# Recent-event buffer — shown to clients that connect mid-run
_buffer: deque = deque(maxlen=300)

# Active SSE subscriber queues
_listeners: list[asyncio.Queue] = []

# Current node name, set by the orchestrator wrapper so LLM events are labelled
current_node: contextvars.ContextVar[str] = contextvars.ContextVar(
    "current_node", default=""
)


def emit(event_type: str, data: dict) -> None:
    """Broadcast a structured event to all connected SSE clients."""
    event = {"type": event_type, "ts": round(time.time() * 1000), **data}
    _buffer.append(event)
    dead = []
    for q in _listeners:
        try:
            q.put_nowait(event)
        except asyncio.QueueFull:
            dead.append(q)
    for q in dead:
        _safe_remove(q)


def subscribe() -> asyncio.Queue:
    """Open a new SSE subscription, pre-seeded with recent history."""
    q: asyncio.Queue = asyncio.Queue(maxsize=500)
    for event in _buffer:
        try:
            q.put_nowait(event)
        except asyncio.QueueFull:
            break
    _listeners.append(q)
    return q


def unsubscribe(q: asyncio.Queue) -> None:
    _safe_remove(q)


def _safe_remove(q: asyncio.Queue) -> None:
    try:
        _listeners.remove(q)
    except ValueError:
        pass


def clear() -> None:
    """Clear the event buffer (called at run start)."""
    _buffer.clear()
