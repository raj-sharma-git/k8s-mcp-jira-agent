"""
Central configuration loaded from environment variables or a .env file.
Copy .env.example to .env and fill in your values before running.
"""

from pydantic import computed_field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ── Kubernetes / Minikube ─────────────────────────────────────────────────
    k8s_namespace: str = "default"
    k8s_context:   str = "minikube"
    k8s_kubeconfig: str = ""

    # ── LLM Provider ─────────────────────────────────────────────────────────
    # Options: openrouter | ollama | anthropic
    llm_provider: str = "openrouter"

    # OpenRouter — https://openrouter.ai/keys
    openrouter_api_key: str = ""
    openrouter_api_url: str = "https://openrouter.ai/api/v1"

    # Anthropic direct — https://console.anthropic.com/settings/keys
    anthropic_api_key: str = ""

    # Ollama local — https://ollama.com  (no key needed)
    ollama_base_url:   str = "http://localhost:11434"
    ollama_model:      str = "llama3.2"
    # Thinking models (Qwen3, DeepSeek-R1) burn thousands of tokens on <think>
    # blocks before outputting JSON — give them a large budget.
    ollama_max_tokens: int = 16384

    # Shared LLM params
    # For openrouter use model slugs like: anthropic/claude-opus-4-6
    #   openai/gpt-4o  •  meta-llama/llama-3.3-70b-instruct  •  google/gemini-2.0-flash
    # For anthropic use: claude-opus-4-6  •  claude-sonnet-4-6  •  claude-haiku-4-5
    # For ollama this is ignored — set OLLAMA_MODEL instead
    llm_model:       str   = "anthropic/claude-opus-4-6"
    llm_temperature: float = 0.0
    llm_max_tokens:  int   = 2048

    # ── Jira ──────────────────────────────────────────────────────────────────
    jira_server:    str = ""
    jira_email:     str = ""
    jira_api_token: str = ""
    jira_project_key: str = "OPS"

    # ── Team Jira fallback accounts (used when users list is empty) ───────────
    dev_team_jira_account:    str = "dev-team"
    devops_team_jira_account: str = "devops-team"
    infra_team_jira_account:  str = "infra-team"

    # ── MCP Server ────────────────────────────────────────────────────────────
    mcp_server_host: str = "localhost"
    mcp_server_port: int = 8080

    # ── Dashboard ─────────────────────────────────────────────────────────────
    dashboard_host: str = "localhost"
    dashboard_port: int = 8501

    # ── Log processing ────────────────────────────────────────────────────────
    max_log_lines:      int = 100
    max_log_chars:      int = 4000
    log_fetch_minutes:  int = 30

    # ── Workflow ──────────────────────────────────────────────────────────────
    llm_retry_attempts:       int = 3
    min_severity_for_ticket:  str = "MEDIUM"

    @computed_field
    @property
    def mcp_server_url(self) -> str:
        return f"http://{self.mcp_server_host}:{self.mcp_server_port}/sse"


settings = Settings()
