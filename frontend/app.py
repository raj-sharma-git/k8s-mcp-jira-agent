"""
FastAPI dashboard for AKS Incident Automation.

Serves the single-page HTML dashboard and exposes REST endpoints for:
  • Run history + stats
  • Triggering new workflow runs
  • CRUD for Jira team members

Run with:
    python main.py dashboard
"""

import asyncio
import json
import logging
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from sse_starlette.sse import EventSourceResponse

from config.settings import settings
from core import log_stream, store, users as users_store
from mcp_server.aks_logs import _load_kubeconfig

logger = logging.getLogger(__name__)

_BASE = Path(__file__).parent

app = FastAPI(title="AKS Incident Automation Dashboard", docs_url=None, redoc_url=None)
app.mount("/static", StaticFiles(directory=str(_BASE / "static")), name="static")

_templates = Jinja2Templates(directory=str(_BASE / "templates"))


# ── HTML ──────────────────────────────────────────────────────────────────────

@app.get("/", response_class=HTMLResponse)
async def dashboard(request: Request):
    return _templates.TemplateResponse(request, "index.html")


# ── Stats ─────────────────────────────────────────────────────────────────────

@app.get("/api/stats")
async def get_stats():
    return store.get_stats()


@app.get("/api/server-status")
async def server_status():
    """
    TCP-level probe — checks the MCP server port is accepting connections
    without making any HTTP request (avoids 404 log noise on the MCP side).
    """
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(
                settings.mcp_server_host, settings.mcp_server_port
            ),
            timeout=2.0,
        )
        writer.close()
        await writer.wait_closed()
        return {"online": True}
    except Exception:
        return {"online": False}


# ── Runs ──────────────────────────────────────────────────────────────────────

@app.get("/api/runs")
async def get_runs(limit: int = 50):
    return store.load_runs(limit=limit)


class RunRequest(BaseModel):
    pod_name:  str
    namespace: str = ""
    seconds:   int = 60


# Track in-flight runs so the UI can show a spinner / stop button
_active_run:  dict             = {}
_active_task: asyncio.Task | None = None


async def _execute_run(pod_name: str, namespace: str, seconds: int) -> None:
    global _active_run, _active_task
    _active_run = {"pod_name": pod_name, "namespace": namespace,
                   "seconds": seconds, "status": "running"}
    try:
        from agent.orchestrator import run_incident_workflow
        minutes = max(1, seconds // 60)
        if namespace:
            settings.k8s_namespace = namespace
        await run_incident_workflow(pod_name, minutes)
        _active_run = {}
    except asyncio.CancelledError:
        logger.info("[Dashboard] Run cancelled by user")
        _active_run = {"status": "stopped"}
        log_stream.emit("run_end", {
            "pod_name": pod_name, "duration": 0,
            "total_tokens": 0, "error": "Stopped by user",
        })
    except Exception as exc:
        logger.error("[Dashboard] Background run failed: %s", exc)
        _active_run = {"error": str(exc), "status": "failed"}
    finally:
        _active_task = None


@app.post("/api/runs")
async def trigger_run(body: RunRequest):
    global _active_task
    if _active_run.get("status") == "running":
        raise HTTPException(status_code=409, detail="A run is already in progress.")
    _active_task = asyncio.create_task(
        _execute_run(body.pod_name, body.namespace, body.seconds)
    )
    return {"status": "started", "pod_name": body.pod_name, "seconds": body.seconds}


@app.delete("/api/runs/active")
async def stop_run():
    global _active_task, _active_run
    if not _active_task or _active_task.done():
        raise HTTPException(status_code=404, detail="No active run to stop.")
    _active_task.cancel()
    _active_run = {"status": "stopped"}
    return {"stopped": True}


@app.get("/api/runs/active")
async def get_active_run():
    return _active_run


# ── Kubernetes discovery ───────────────────────────────────────────────────────

@app.get("/api/k8s/namespaces")
def get_namespaces():
    """List all namespaces in the configured cluster."""
    try:
        from kubernetes import client as k8s_client
        _load_kubeconfig()
        v1 = k8s_client.CoreV1Api()
        ns_list = v1.list_namespace()
        names = sorted(ns.metadata.name for ns in ns_list.items)
        return {"namespaces": names}
    except Exception as exc:
        logger.warning("[Dashboard] Namespace list failed: %s", exc)
        return {"namespaces": [settings.k8s_namespace], "error": str(exc)}


@app.get("/api/k8s/pods")
def get_pods(namespace: str = ""):
    """List all pods in a namespace (defaults to configured namespace)."""
    ns = namespace or settings.k8s_namespace
    try:
        from kubernetes import client as k8s_client
        _load_kubeconfig()
        v1 = k8s_client.CoreV1Api()
        pod_list = v1.list_namespaced_pod(namespace=ns)
        pods = sorted(
            [
                {
                    "name":   p.metadata.name,
                    "status": (p.status.phase or "Unknown"),
                    "ready":  _pod_ready(p),
                }
                for p in pod_list.items
            ],
            key=lambda x: x["name"],
        )
        return {"namespace": ns, "pods": pods}
    except Exception as exc:
        logger.warning("[Dashboard] Pod list failed for ns=%r: %s", ns, exc)
        return {"namespace": ns, "pods": [], "error": str(exc)}


def _pod_ready(pod) -> bool:
    """Return True if all containers in the pod are ready."""
    for cs in (pod.status.container_statuses or []):
        if not cs.ready:
            return False
    return bool(pod.status.container_statuses)


# ── Live log stream (SSE) ──────────────────────────────────────────────────────

@app.get("/api/logs/stream")
async def stream_logs(request: Request):
    """
    Server-Sent Events endpoint — streams live workflow events to the dashboard.
    Clients receive recent history on connect, then live updates in real time.
    """
    q = log_stream.subscribe()

    async def generate():
        try:
            while True:
                if await request.is_disconnected():
                    break
                try:
                    event = await asyncio.wait_for(q.get(), timeout=20.0)
                    yield {"event": event["type"], "data": json.dumps(event)}
                except asyncio.TimeoutError:
                    # keepalive ping — prevents proxy/browser from closing idle SSE
                    yield {"event": "ping", "data": "{}"}
        finally:
            log_stream.unsubscribe(q)

    return EventSourceResponse(generate())


# ── Users ─────────────────────────────────────────────────────────────────────

@app.get("/api/users")
async def get_users():
    return users_store.load_users()


class UserPayload(BaseModel):
    name: str
    jira_account_id: str
    team: str
    email: str = ""


@app.post("/api/users", status_code=201)
async def create_user(body: UserPayload):
    try:
        return users_store.add_user(
            body.name, body.jira_account_id, body.team, body.email
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.put("/api/users/{user_id}")
async def update_user(user_id: str, body: UserPayload):
    try:
        result = users_store.update_user(
            user_id, body.name, body.jira_account_id, body.team, body.email
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if result is None:
        raise HTTPException(status_code=404, detail="User not found.")
    return result


@app.delete("/api/users/{user_id}")
async def delete_user(user_id: str):
    if not users_store.delete_user(user_id):
        raise HTTPException(status_code=404, detail="User not found.")
    return {"deleted": True}
