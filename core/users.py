"""
Jira team member registry.

Persists a list of users (name, jira_account_id, team, email) to
data/users.json.  The assign node uses get_assignee_for_team() to pick
the right person based on LLM classification output.

Teams: DEV | DEVOPS | INFRA
"""

import json
import uuid
from pathlib import Path
from typing import Optional

_USERS_FILE = Path("data/users.json")
_VALID_TEAMS = {"DEV", "DEVOPS", "INFRA"}


# ── Persistence ───────────────────────────────────────────────────────────────

def _load() -> list[dict]:
    if not _USERS_FILE.exists():
        return []
    try:
        return json.loads(_USERS_FILE.read_text())
    except (json.JSONDecodeError, OSError):
        return []


def _save(users: list[dict]) -> None:
    _USERS_FILE.parent.mkdir(parents=True, exist_ok=True)
    _USERS_FILE.write_text(json.dumps(users, indent=2))


# ── Public API ────────────────────────────────────────────────────────────────

def load_users() -> list[dict]:
    return _load()


def add_user(name: str, jira_account_id: str, team: str, email: str = "") -> dict:
    team = team.strip().upper()
    if team not in _VALID_TEAMS:
        raise ValueError(f"Invalid team '{team}'. Must be DEV, DEVOPS, or INFRA.")

    users = _load()

    # Prevent duplicate Jira account IDs
    if any(u["jira_account_id"] == jira_account_id for u in users):
        raise ValueError(f"A user with jira_account_id '{jira_account_id}' already exists.")

    user = {
        "id":               str(uuid.uuid4())[:8],
        "name":             name.strip(),
        "jira_account_id":  jira_account_id.strip(),
        "email":            email.strip(),
        "team":             team,
        "tickets_assigned": 0,
    }
    users.append(user)
    _save(users)
    return user


def update_user(user_id: str, name: str, jira_account_id: str, team: str, email: str = "") -> Optional[dict]:
    team = team.strip().upper()
    if team not in _VALID_TEAMS:
        raise ValueError(f"Invalid team '{team}'.")

    users = _load()
    for u in users:
        if u["id"] == user_id:
            u["name"]            = name.strip()
            u["jira_account_id"] = jira_account_id.strip()
            u["email"]           = email.strip()
            u["team"]            = team
            _save(users)
            return u
    return None


def delete_user(user_id: str) -> bool:
    users = _load()
    filtered = [u for u in users if u["id"] != user_id]
    if len(filtered) == len(users):
        return False
    _save(filtered)
    return True


def get_assignee_for_team(team: str) -> Optional[str]:
    """
    Return the Jira account ID of the best user for the given team.

    Strategy: pick the team member with the fewest tickets assigned
    (load-balance). Falls back to None if no users are registered for
    the team (caller should then fall back to settings).
    """
    team = team.strip().upper()
    users = _load()
    candidates = [u for u in users if u.get("team") == team]
    if not candidates:
        return None

    # Load-balance: assign to whoever has the fewest tickets
    best = min(candidates, key=lambda u: u.get("tickets_assigned", 0))

    # Increment the counter
    for u in users:
        if u["id"] == best["id"]:
            u["tickets_assigned"] = u.get("tickets_assigned", 0) + 1
    _save(users)

    return best["jira_account_id"]
