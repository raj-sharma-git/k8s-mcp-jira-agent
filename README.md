# AKS Incident Automation Agent

<img width="1512" height="862" alt="image" src="https://github.com/user-attachments/assets/56248c69-35f8-4313-8a1d-45a2d3a58ad0" />


Autonomous incident detection and response system for Azure Kubernetes Service (AKS) clusters. Monitors container logs, detects issues with LLM analysis, automatically classifies incidents, and creates Jira tickets without manual intervention.

## Features

- **Automated Log Monitoring** — Fetches and ingests container logs from AKS clusters
- **Intelligent Issue Detection** — Uses LLMs (Anthropic, OpenRouter, Ollama) to analyze logs and identify problems
- **Smart Classification** — Routes incidents to the correct team (DEV / DEVOPS / INFRA)
- **Automatic Ticketing** — Creates prioritized Jira tickets with context and assignments
- **Live Dashboard** — Web UI for monitoring runs, statistics, and team management
- **MCP Integration** — Exposes tools via Model Context Protocol for LLM tool use
- **Flexible LLM Support** — Works with Anthropic Claude, OpenRouter, or local Ollama models
- **Configurable Thresholds** — Minimum severity levels to trigger ticket creation

## Architecture

The system uses **LangGraph** to orchestrate a deterministic workflow:

```
START
  ↓
fetch_logs          ← MCP: fetch AKS logs from Azure Monitor
  ↓
analyze_logs        ← LLM: detect issues and assess severity
  ↓
classify            ← LLM: route to DEV / DEVOPS / INFRA
  ↓
decision            ← logic: should we create a ticket?
  ├→ action         ← create Jira ticket and assign
  │   ↓
  │  END
  └→ END (no ticket needed)
```

**Components:**
- `agent/` — LangGraph workflow orchestration and nodes
- `core/` — LLM, Jira, Kubernetes clients, and state management
- `mcp_server/` — MCP server exposing AKS tools
- `frontend/` — FastAPI dashboard and REST API
- `config/` — Settings management via Pydantic

## Quick Start

### Prerequisites
- Python 3.9+
- AKS cluster access (for production) or Minikube (for testing)
- Jira instance with API access
- LLM API credentials (Anthropic, OpenRouter, or Ollama)

### Installation

1. **Clone and install dependencies:**
   ```bash
   pip install -r requirements.txt
   ```

2. **Set up environment:**
   ```bash
   cp env.example .env
   ```
   Edit `.env` with your credentials (see [Configuration](#configuration) below)

### Running Locally (Minikube)

**Terminal 1 — MCP Server:**
```bash
python main.py server
```

**Terminal 2 — Dashboard (http://localhost:8501):**
```bash
python main.py dashboard
```

**Terminal 3 — Single Analysis:**
```bash
python main.py agent --pod my-api --minutes 30
```

### Running Against Azure AKS

**Terminal 1 — MCP Server:**
```bash
python main.py server
```

**Terminal 2 — Trigger Workflow:**
```bash
python main.py agent --pod my-prod-pod --minutes 60
```

The agent will:
1. Fetch container logs from the last 60 minutes via Azure Monitor
2. Analyze for issues with your configured LLM
3. Create a Jira ticket if severity meets threshold
4. Output a summary report

## Configuration

Create a `.env` file (see `env.example` for full reference):

### LLM Provider (choose one)

**OpenRouter (recommended, free tier available):**
```bash
LLM_PROVIDER=openrouter
OPENROUTER_API_KEY=sk-or-v1-...
LLM_MODEL=qwen/qwen3.6-plus:free  # or any model from openrouter.ai/models
```

**Anthropic (Claude):**
```bash
LLM_PROVIDER=anthropic
ANTHROPIC_API_KEY=sk-ant-...
```

**Ollama (local):**
```bash
LLM_PROVIDER=ollama
OLLAMA_BASE_URL=http://localhost:11434
OLLAMA_MODEL=qwen3.5:9b
```

### Kubernetes

```bash
K8S_NAMESPACE=default
K8S_CONTEXT=minikube              # or your AKS context
K8S_KUBECONFIG=~/.kube/config     # leave blank for default
```

### Jira

```bash
JIRA_SERVER=https://myorg.atlassian.net
JIRA_EMAIL=user@example.com
JIRA_API_TOKEN=<generate via https://id.atlassian.com/manage-profile/security/api-tokens>
JIRA_PROJECT_KEY=SCRUM

# Fallback accounts if no users configured in dashboard:
DEV_TEAM_JIRA_ACCOUNT=dev-team-id
DEVOPS_TEAM_JIRA_ACCOUNT=devops-team-id
INFRA_TEAM_JIRA_ACCOUNT=infra-team-id
```

### MCP Server & Dashboard

```bash
MCP_SERVER_HOST=localhost
MCP_SERVER_PORT=8080
DASHBOARD_HOST=localhost
DASHBOARD_PORT=8501
```

### LLM Tuning

```bash
LLM_TEMPERATURE=0.0              # 0=deterministic, 1=creative
LLM_MAX_TOKENS=2048
LLM_RETRY_ATTEMPTS=3
```

### Workflow Thresholds

```bash
MIN_SEVERITY_FOR_TICKET=MEDIUM   # LOW | MEDIUM | HIGH | CRITICAL
```

## Command Reference

| Command | Purpose |
|---------|---------|
| `python main.py server` | Start MCP server on port 8080 |
| `python main.py dashboard` | Start dashboard on port 8501 |
| `python main.py agent --pod <name> [--minutes N]` | Run one-shot analysis |

## Dashboard API

### GET `/api/stats`
Cluster statistics (total runs, issues detected, tickets created)

### GET `/api/runs`
Run history with filtering and pagination

### POST `/api/runs`
Trigger a new workflow run:
```json
{
  "pod_name": "my-api-prod",
  "minutes": 30
}
```

### GET `/api/users`
List configured team members

### POST/PUT/DELETE `/api/users/{id}`
Manage Jira team assignments

### GET `/api/events`
Server-Sent Events stream for live run updates

## Workflow Output

Each run produces a report:

```
════════════════════════════════════════════════════════════════
  AKS INCIDENT REPORT
════════════════════════════════════════════════════════════════
  Pod            : my-api-prod-123abc
  Look-back      : 60 minutes
  Duration       : 4.2s
  Nodes executed : fetch_logs → analyze_logs → classify → decision → action
  Tokens used    : 1,234  (in=456  out=778)  calls=3
════════════════════════════════════════════════════════════════
  Issue detected : YES
  Summary        : Multiple OOM killer events detected
  Severity       : HIGH
  Classification : DEVOPS
  Ticket created : INFRA-1234
════════════════════════════════════════════════════════════════
```

## Development

### State Management
The workflow state is defined in `agent/state.py` and passed through all nodes:

```python
class IncidentState(TypedDict):
    pod_name: str
    minutes: int
    issue_detected: bool
    severity: str  # LOW | MEDIUM | HIGH | CRITICAL
    classification: str  # DEV | DEVOPS | INFRA
    needs_ticket: bool
    # ... and more
```

### Adding a Custom Node
1. Create a new file in `agent/nodes/`
2. Define an async function that takes `IncidentState` and returns a dict with state updates
3. Register in `agent/orchestrator.py`

### Data Persistence
- Run history: `data/runs.json` (via `core/store.py`)
- Team accounts: `data/users.json` (via `core/users.py`)
- Token tracking: per-run LLM token usage (via `core/llm.py`)

## Troubleshooting

**Issue: "Could not find pod logs"**
- Verify pod name and namespace in `.env`
- Check Azure Monitor connectivity if using AKS
- Try increasing `--minutes` to expand search window

**Issue: "LLM call failed"**
- Verify LLM provider settings in `.env`
- Check API key validity and rate limits
- See `LLM_RETRY_ATTEMPTS` in config

**Issue: "Jira ticket creation failed"**
- Verify JIRA_SERVER, JIRA_EMAIL, JIRA_API_TOKEN
- Ensure JIRA_PROJECT_KEY exists
- Check that user has permission to create issues

**Issue: "Dashboard won't start"**
- Ensure port 8501 is available
- Check FastAPI logs in terminal
- Verify Uvicorn is installed

## License

See [LICENSE](LICENSE)                                        
                        
