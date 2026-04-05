"""
Entry point for the AKS Incident Automation system.

Usage
-----
Terminal 1 — MCP tool server:
    python main.py server

Terminal 2 — web dashboard (port 8501):
    python main.py dashboard

Terminal 3 — one-shot CLI analysis:
    python main.py agent --pod <pod-name> [--minutes 30]
"""

import argparse
import asyncio
import logging
import sys

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    stream=sys.stderr,
)
logger = logging.getLogger(__name__)


# ── server ────────────────────────────────────────────────────────────────────

def cmd_server(_args) -> None:
    from config.settings import settings
    from mcp_server.server import mcp
    logger.info("Starting MCP server  %s:%d", settings.mcp_server_host, settings.mcp_server_port)
    mcp.run(transport="sse")


# ── dashboard ─────────────────────────────────────────────────────────────────

def cmd_dashboard(_args) -> None:
    import uvicorn
    from config.settings import settings
    from frontend.app import app

    logger.info(
        "Starting dashboard  http://%s:%d",
        settings.dashboard_host, settings.dashboard_port,
    )
    uvicorn.run(
        app,
        host=settings.dashboard_host,
        port=settings.dashboard_port,
        log_level="warning",   # suppress uvicorn noise; project logger handles it
    )


# ── agent (CLI one-shot) ──────────────────────────────────────────────────────

async def _run_agent(pod_name: str, minutes: int) -> dict:
    from agent.orchestrator import run_incident_workflow
    return await run_incident_workflow(pod_name, minutes)


def cmd_agent(args) -> None:
    result = asyncio.run(_run_agent(args.pod, args.minutes))
    _print_report(result)


# ── report printer ────────────────────────────────────────────────────────────

def _print_report(s: dict) -> None:
    sep = "═" * 62

    print(f"\n{sep}")
    print("  AKS INCIDENT REPORT")
    print(sep)
    print(f"  Pod            : {s.get('pod_name')}")
    print(f"  Look-back      : {s.get('minutes')} minutes")
    print(f"  Duration       : {s.get('_duration', '—')}s")
    print(f"  Nodes executed : {' → '.join(s.get('node_history', []))}")
    # token summary
    tot = s.get('_total_tokens')
    if tot is not None:
        print(f"  Tokens used    : {tot:,}  (in={s.get('_input_tokens',0):,}  out={s.get('_output_tokens',0):,})  calls={s.get('_llm_calls',0)}")
    print(sep)

    if s.get("error"):
        print(f"  ⚠  WORKFLOW ERROR: {s['error']}")
        print(sep + "\n")
        return

    issue = s.get("issue_detected", False)
    print(f"  Issue detected : {'YES' if issue else 'NO'}")

    if not issue:
        print(f"  Summary        : {s.get('issue_summary', 'N/A')}")
        if s.get("skip_reason"):
            print(f"  Skip reason    : {s['skip_reason']}")
        print(sep + "\n")
        return

    print(f"  Severity       : {s.get('severity')}")
    print(f"  Summary        : {s.get('issue_summary')}")
    print(f"  Indicators     :")
    for ind in s.get("key_indicators", []):
        print(f"    • {ind}")
    print(f"  Action needed  : {s.get('recommended_action')}")
    print()
    print(f"  Classification : {s.get('classification')}")
    print(f"  Confidence     : {s.get('classification_confidence', 0):.0%}")
    print(f"  Reasoning      : {s.get('classification_reasoning')}")
    print()

    if s.get("needs_ticket"):
        print(f"  Ticket ID      : {s.get('ticket_id', 'N/A')}")
        if s.get("ticket_url"):
            print(f"  Ticket URL     : {s['ticket_url']}")
        print(f"  Duplicate      : {s.get('ticket_duplicate', False)}")
        assign = s.get("assignment_result") or {}
        if assign.get("success"):
            print(f"  Assigned to    : {assign.get('assignee')}  [{assign.get('team')}] via {assign.get('assignee_source','?')}")
            print(f"  Transitioned   : {assign.get('transitioned', False)}")
        elif assign.get("error"):
            print(f"  Assignment err : {assign['error']}")
    else:
        print(f"  Ticket created : NO  ({s.get('skip_reason','—')})")

    print(sep + "\n")


# ── CLI wiring ────────────────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser(
        description="AKS Incident Automation — LangGraph + MCP",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            "  python main.py server\n"
            "  python main.py dashboard\n"
            "  python main.py agent --pod my-api-pod --minutes 60\n"
        ),
    )
    subs = parser.add_subparsers(dest="command", required=True)

    subs.add_parser("server",    help="Start the MCP SSE tool server (port 8080)")
    subs.add_parser("dashboard", help="Start the web dashboard (port 8501)")

    agent_p = subs.add_parser("agent", help="Run incident analysis for a pod (CLI)")
    agent_p.add_argument("--pod",     required=True, metavar="NAME",  help="Pod name (full or partial)")
    agent_p.add_argument("--minutes", type=int, default=30, metavar="N", help="Look-back window in minutes (default: 30)")

    args = parser.parse_args()

    if   args.command == "server":    cmd_server(args)
    elif args.command == "dashboard": cmd_dashboard(args)
    elif args.command == "agent":     cmd_agent(args)


if __name__ == "__main__":
    main()
