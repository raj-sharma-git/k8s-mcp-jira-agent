"""
Jira MCP client — delegates all Jira operations to mcp-atlassian (stdio).

mcp-atlassian tool names (v0.21+, all prefixed with jira_):
  jira_create_issue      — create a new issue
  jira_update_issue      — update fields including assignee
  jira_add_comment       — add a comment to an issue
  jira_get_transitions   — list available status transitions
  jira_transition_issue  — move issue to a new status (requires transition_id)
  jira_search            — JQL search

Business logic kept here (above the Jira API):
  • In-process SHA-256 + 24-hour JQL deduplication
  • Load-balanced team assignment via core/users.py
"""

import hashlib
import json
import logging
import os
import re
import sys
from datetime import datetime, timezone

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

from config.settings import settings
from core import users as users_store

logger = logging.getLogger(__name__)

# in-process dedup cache: sha256_prefix → ticket_id
_dedup_cache: dict[str, str] = {}

_ISSUE_TYPE: dict[str, str] = {"DEV": "Task", "DEVOPS": "Task", "INFRA": "Task"}

_FALLBACK_ACCOUNTS = {
    "DEV":    lambda: settings.dev_team_jira_account,
    "DEVOPS": lambda: settings.devops_team_jira_account,
    "INFRA":  lambda: settings.infra_team_jira_account,
}


def _find_mcp_atlassian() -> tuple[str, list[str]]:
    """
    Locate the mcp-atlassian entry point.

    Search order:
      1. <same-dir-as-current-python>/mcp-atlassian   (venv binary)
      2. mcp_atlassian:main via current Python          (module fallback)

    Returns (command, extra_args_prefix).
    """
    # 1. Binary sitting next to the running Python (covers both venv and homebrew)
    bin_dir  = os.path.dirname(sys.executable)
    binary   = os.path.join(bin_dir, "mcp-atlassian")
    if os.path.isfile(binary):
        logger.debug("[JiraMCP] using binary: %s", binary)
        return binary, []

    # 2. Fall back: call main() directly through the current interpreter
    #    Entry point: mcp_atlassian:main  (no __main__.py, so -m won't work)
    logger.debug("[JiraMCP] binary not found, using python -c entrypoint")
    return sys.executable, ["-c", "from mcp_atlassian import main; main()"]


def _server_params() -> StdioServerParameters:
    cmd, prefix = _find_mcp_atlassian()

    # Merge with the current process environment so the subprocess has a
    # complete runtime context (HOME, PATH, PYTHONPATH, etc.).
    # Without this, StdioServerParameters.env *replaces* the environment
    # entirely, leaving mcp-atlassian with only 3 vars — enough to crash
    # config loading and exclude all Jira tools from the tool list.
    env = {
        **os.environ,
        "JIRA_URL":       settings.jira_server.strip(),
        "JIRA_USERNAME":  settings.jira_email.strip(),
        "JIRA_API_TOKEN": settings.jira_api_token.strip(),
        # Disable Confluence (not used here) to avoid spurious warnings
        "CONFLUENCE_URL": "",
        # Ensure write mode is on
        "READ_ONLY_MODE": "false",
    }

    return StdioServerParameters(
        command=cmd,
        args=prefix + ["--transport", "stdio"],
        env=env,
    )



async def _call_tool(tool_name: str, arguments: dict) -> dict:
    """
    Spawn mcp-atlassian, call one tool, return parsed JSON result.
    Raises RuntimeError on empty or unparseable responses.
    """
    async with stdio_client(_server_params()) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            result = await session.call_tool(tool_name, arguments)

    if not result.content:
        raise RuntimeError(f"mcp-atlassian/{tool_name} returned empty content")

    item = result.content[0]
    text = item.text if hasattr(item, "text") else str(item)

    try:
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else {"value": parsed, "_raw": text}
    except json.JSONDecodeError:
        return {"_raw": text}


def _dedup_key(summary: str, category: str) -> str:
    payload = f"{category.upper()}:{summary.strip().lower()}"
    return hashlib.sha256(payload.encode()).hexdigest()[:20]


def _resolve_assignee(team: str) -> tuple[str, str]:
    """Return (jira_account_id, source) — source is 'users_list' or 'settings'."""
    account = users_store.get_assignee_for_team(team)
    if account:
        return account, "users_list"
    return _FALLBACK_ACCOUNTS[team](), "settings"


# ── Public API ────────────────────────────────────────────────────────────────

async def create_jira_ticket(summary: str, category: str, description: str = "") -> dict:
    """
    Create a Jira ticket via mcp-atlassian with deduplication.

    Returns:
        {
            "success":   bool,
            "ticket_id": str,
            "duplicate": bool,
            "url":       str,   # new tickets only
            "message":   str,
            "error":     str,   # failure only
        }
    """
    category = category.strip().upper()
    if category not in ("DEV", "DEVOPS", "INFRA"):
        return {"success": False, "error": f"Invalid category '{category}'."}

    # ── 1. in-process cache ──────────────────────────────────────────────────
    key = _dedup_key(summary, category)
    if key in _dedup_cache:
        existing = _dedup_cache[key]
        logger.info("[JiraMCP] In-process dedup hit → %s", existing)
        return {"success": True, "ticket_id": existing, "duplicate": True,
                "message": f"Duplicate of {existing} (in-process cache)."}

    try:
        # ── 2. remote dedup (last 24 h) ──────────────────────────────────────
        safe_prefix = summary[:50].replace('"', "'")
        search_resp = await _call_tool("jira_search", {
            "jql": (
                f'project = "{settings.jira_project_key}"'
                f' AND summary ~ "{safe_prefix}"'
                f' AND status != Done'
                f' AND created >= "-24h"'
            ),
            "limit": 1,
            "fields": "summary,status",
        })
        # mcp-atlassian returns {"issues": [...]} or {"total": 0, "issues": []}
        existing_issues = search_resp.get("issues", [])
        if existing_issues:
            existing_key = existing_issues[0].get("key")
            if existing_key:
                _dedup_cache[key] = existing_key
                logger.info("[JiraMCP] Remote dedup hit → %s", existing_key)
                return {"success": True, "ticket_id": existing_key, "duplicate": True,
                        "message": f"Open ticket {existing_key} already covers this incident."}

        # ── 3. create new ticket ─────────────────────────────────────────────
        now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        full_body = (
            f"**Category:** {category}\n"
            f"**Detected:** {now_utc}\n"
            f"**Source:** AKS Incident Automation (LangGraph/MCP)\n\n"
            f"---\n\n"
            f"{description or summary}"
        )

        create_resp = await _call_tool("jira_create_issue", {
            "project_key": settings.jira_project_key,
            "summary":     f"[AKS-{category}] {summary}",
            "issue_type":  _ISSUE_TYPE.get(category, "Task"),
            "description": full_body,
        })

        # Response: {"message": "Issue created successfully", "issue": {"key": "PROJ-1", ...}}
        issue_data = create_resp.get("issue", {})
        ticket_id = issue_data.get("key")

        if not ticket_id:
            # fallback: scan raw text for a Jira key pattern
            raw = create_resp.get("_raw", str(create_resp))
            match = re.search(r'\b([A-Z][A-Z0-9]+-\d+)\b', raw)
            ticket_id = match.group(1) if match else None

        if not ticket_id:
            return {"success": False,
                    "error": f"Could not parse ticket ID from: {create_resp}"}

        ticket_url = f"{settings.jira_server}/browse/{ticket_id}"
        _dedup_cache[key] = ticket_id
        logger.info("[JiraMCP] Created %s  url=%s", ticket_id, ticket_url)

        return {"success": True, "ticket_id": ticket_id, "duplicate": False,
                "url": ticket_url, "message": f"Ticket {ticket_id} created."}

    except Exception as exc:
        logger.exception("[JiraMCP] create_jira_ticket failed: %s", exc)
        return {"success": False, "error": str(exc)}


async def assign_ticket(ticket_id: str, team: str) -> dict:
    """
    Assign a ticket to the best available team member and transition to In Progress.

    Returns:
        {
            "success":          bool,
            "ticket_id":        str,
            "team":             str,
            "assignee":         str,
            "assignee_source":  str,
            "transitioned":     bool,
            "message":          str,
            "error":            str,   # failure only
        }
    """
    team = team.strip().upper()
    if team not in ("DEV", "DEVOPS", "INFRA"):
        return {"success": False, "error": f"Unknown team '{team}'."}

    assignee, source = _resolve_assignee(team)
    logger.info("[JiraMCP] Assigning %s → team=%s  account=%s  source=%s",
                ticket_id, team, assignee, source)

    try:
        # Assign via update_issue (no dedicated assign_issue tool in v0.21)
        await _call_tool("jira_update_issue", {
            "issue_key": ticket_id,
            "fields":    json.dumps({"assignee": assignee}),
        })
        logger.info("[JiraMCP] %s assigned to %s", ticket_id, assignee)

        # Audit comment
        await _call_tool("jira_add_comment", {
            "issue_key": ticket_id,
            "body": (
                f"**[Automated Assignment — AKS Incident Automation]**\n\n"
                f"- **Team:** {team}\n"
                f"- **Assignee account:** `{assignee}`\n"
                f"- **Assignment source:** {source}\n"
                f"- **Reason:** LLM classification via LangGraph/MCP workflow\n"
            ),
        })

        # Transition to In Progress — first resolve the transition ID
        transitioned = False
        try:
            transitions_resp = await _call_tool("jira_get_transitions", {"issue_key": ticket_id})
            # Response is a list of {"id": "...", "name": "...", "to": {...}}
            transitions = transitions_resp if isinstance(transitions_resp, list) \
                else transitions_resp.get("value", [])
            target = next(
                (t for t in transitions if "progress" in t.get("name", "").lower()), None
            )
            if target:
                await _call_tool("jira_transition_issue", {
                    "issue_key":     ticket_id,
                    "transition_id": str(target["id"]),
                })
                transitioned = True
                logger.info("[JiraMCP] %s transitioned → %s", ticket_id, target["name"])
            else:
                logger.warning("[JiraMCP] No 'In Progress' transition found for %s", ticket_id)
        except Exception as exc:
            logger.warning("[JiraMCP] Could not transition %s: %s", ticket_id, exc)

        return {
            "success":         True,
            "ticket_id":       ticket_id,
            "team":            team,
            "assignee":        assignee,
            "assignee_source": source,
            "transitioned":    transitioned,
            "message":         f"{ticket_id} assigned to {assignee} ({team}, via {source}).",
        }

    except Exception as exc:
        logger.exception("[JiraMCP] assign_ticket failed: %s", exc)
        return {"success": False, "error": str(exc)}
