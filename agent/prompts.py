"""
LLM prompt templates for the incident analysis workflow.

All prompts demand a strict JSON response with no surrounding prose.
The retry logic in core/llm.py handles cases where the model deviates.
"""

# ── Analyze Logs ──────────────────────────────────────────────────────────────

ANALYZE_SYSTEM = (
    "You are an expert of Kubernetes infrastructure analyst. "
    "Your job is to read log excerpts and determine whether an incident "
    "is occurring. You MUST respond with ONLY a valid JSON object — no markdown "
    "fences, no explanation, no preamble."
)

ANALYZE_PROMPT = """\
Analyze the following kubernetes pod log excerpt and determine if an incident
requires attention.

=== LOGS START ===
{logs}
=== LOGS END ===

Respond with ONLY this JSON object (no markdown, no prose):

{{
  "issue_detected": <true | false>,
  "issue_summary": "<one-sentence description of the issue, or 'No issues detected'>",
  "severity": "<one of: LOW | MEDIUM | HIGH | CRITICAL>",
  "key_indicators": ["<log pattern or event 1>", "<log pattern or event 2>"],
  "recommended_action": "<what the on-call engineer should do first>"
}}

Severity guide:
  LOW      – isolated warnings, no user impact
  MEDIUM   – repeated errors, partial degradation
  HIGH     – service degraded, multiple pod failures, user-visible errors
  CRITICAL – complete outage, data loss risk, cascading failures
"""

ANALYZE_REQUIRED_KEYS = [
    "issue_detected",
    "issue_summary",
    "severity",
    "key_indicators",
    "recommended_action",
]


# ── Classify Team ─────────────────────────────────────────────────────────────

CLASSIFY_SYSTEM = (
    "You are an AKS incident triage classifier. "
    "Given an incident summary you decide which team owns the fix. "
    "You MUST respond with ONLY a valid JSON object — no markdown fences, "
    "no explanation, no preamble."
)

CLASSIFY_PROMPT = """\
Classify the following AKS incident to the responsible team.

Incident summary : {issue_summary}
Key indicators   : {key_indicators}
Severity         : {severity}
Recommended action: {recommended_action}

Classification rules:
  DEV    – Application bugs, unhandled exceptions, OOM from memory leaks,
            bad business logic, mis-formed API calls from the application
  DEVOPS – Deployment failures, bad Helm/Kustomize config, resource quota
            issues, ConfigMap/Secret misconfiguration, CI/CD pipeline errors,
            image pull failures caused by registry config
  INFRA  – Node failures, cluster-level resource exhaustion, networking
            issues (CNI, DNS, load-balancer), storage (PVC) failures,
            Azure platform events, AKS control-plane issues

Respond with ONLY this JSON object (no markdown, no prose):

{{
  "category": "<one of: DEV | DEVOPS | INFRA>",
  "confidence": <float 0.0 – 1.0>,
  "reasoning": "<one sentence explaining why this team owns it>"
}}
"""

CLASSIFY_REQUIRED_KEYS = ["category", "confidence", "reasoning"]
