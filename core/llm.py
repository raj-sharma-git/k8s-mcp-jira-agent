"""
LLM provider abstraction — OpenRouter, Ollama, or Anthropic.

Provider is selected via LLM_PROVIDER in .env:

  openrouter  – OpenRouter API (OpenAI-compatible, 200+ models)
                Needs: OPENROUTER_API_KEY, LLM_MODEL
  ollama      – Local Ollama server (OpenAI-compatible /v1 endpoint)
                Needs: OLLAMA_BASE_URL, OLLAMA_MODEL  (no key)
  anthropic   – Anthropic API directly
                Needs: ANTHROPIC_API_KEY, LLM_MODEL

Token usage is accumulated per workflow run via a contextvars tracker
and surfaced in the dashboard's performance metrics.
"""

import contextvars
import json
import logging
import re

from config.settings import settings
from core import log_stream

logger = logging.getLogger(__name__)

# Per-workflow token accumulator — set once at the start of each run
_token_tracker: contextvars.ContextVar[dict | None] = contextvars.ContextVar(
    "_token_tracker", default=None
)


# ── Token tracking ────────────────────────────────────────────────────────────

def start_token_tracking() -> dict:
    """
    Create a fresh token accumulator for the current async context.
    Call once at the start of each workflow run.
    """
    tracker = {"input_tokens": 0, "output_tokens": 0, "calls": 0}
    _token_tracker.set(tracker)
    return tracker


def _record_tokens(input_t: int, output_t: int) -> None:
    tracker = _token_tracker.get()
    if tracker is not None:
        tracker["input_tokens"]  += input_t
        tracker["output_tokens"] += output_t
        tracker["calls"]         += 1
        logger.debug(
            "[LLM] call tokens: in=%d out=%d  running total: in=%d out=%d",
            input_t, output_t, tracker["input_tokens"], tracker["output_tokens"],
        )
        log_stream.emit("token_update", {
            "input_tokens":  tracker["input_tokens"],
            "output_tokens": tracker["output_tokens"],
            "total_tokens":  tracker["input_tokens"] + tracker["output_tokens"],
            "calls":         tracker["calls"],
        })


# ── Provider implementations ──────────────────────────────────────────────────

async def _call_openai_compat(
    prompt: str,
    system: str,
    model: str,
    base_url: str,
    api_key: str,
    max_tokens: int | None = None,
    extra_headers: dict | None = None,
    extra_body: dict | None = None,
) -> str:
    """
    Shared implementation for any OpenAI-compatible endpoint.
    Used for both OpenRouter and Ollama.
    """
    try:
        from openai import AsyncOpenAI
    except ImportError:
        raise RuntimeError(
            "openai package is required for OpenRouter/Ollama. "
            "Run: pip install openai"
        )

    client = AsyncOpenAI(
        base_url=base_url,
        api_key=api_key or "none",
        default_headers=extra_headers or {},
    )

    messages: list[dict] = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})

    node = log_stream.current_node.get()
    log_stream.emit("llm_call", {
        "node":           node,
        "model":          model,
        "prompt":         prompt,           # full prompt — frontend decides how much to show
        "system":         system or "",
        "prompt_preview": prompt[:600],
        "system_preview": system[:200] if system else "",
        "prompt_len":     len(prompt),
    })

    kwargs: dict = dict(
        model=model,
        messages=messages,
        temperature=settings.llm_temperature,
        max_tokens=max_tokens or settings.llm_max_tokens,
    )
    if extra_body:
        kwargs["extra_body"] = extra_body

    response = await client.chat.completions.create(**kwargs)

    text = response.choices[0].message.content or ""
    logger.debug("[LLM] raw response (first 300 chars): %r", text[:300])

    in_t  = response.usage.prompt_tokens     if response.usage else 0
    out_t = response.usage.completion_tokens if response.usage else 0
    _record_tokens(in_t, out_t)

    log_stream.emit("llm_response", {
        "node":             node,
        "model":            model,
        "response":         text,           # full response
        "response_preview": text[:600],
        "input_tokens":     in_t,
        "output_tokens":    out_t,
    })

    return text


async def _call_openrouter(prompt: str, system: str) -> str:
    if not settings.openrouter_api_key:
        raise RuntimeError(
            "OPENROUTER_API_KEY is not set. "
            "Get a key at https://openrouter.ai/keys"
        )
    return await _call_openai_compat(
        prompt, system,
        model=settings.llm_model,
        base_url=settings.openrouter_api_url,
        api_key=settings.openrouter_api_key,
        extra_headers={
            "HTTP-Referer": "https://github.com/aks-incident-automation",
            "X-Title":      "AKS Incident Automation",
        },
    )


def _is_thinking_model(model: str) -> bool:
    """Return True for models known to produce <think> blocks."""
    m = model.lower()
    return any(k in m for k in ("qwen3", "deepseek-r1", "deepseek-r2", "qwq"))


async def _call_ollama(prompt: str, system: str) -> str:
    base  = settings.ollama_base_url.rstrip("/")
    model = settings.ollama_model

    # Thinking models (Qwen3, DeepSeek-R1) use a large chunk of their token
    # budget on <think> blocks.  Two mitigations:
    #   1. Use ollama_max_tokens (default 16384) instead of llm_max_tokens.
    #   2. Pass think=false so the model skips the reasoning phase entirely —
    #      this produces valid JSON much faster and avoids truncation.
    extra_body = None
    if _is_thinking_model(model):
        extra_body = {"options": {"think": False}}
        logger.debug("[LLM] Ollama thinking disabled for model %r", model)

    return await _call_openai_compat(
        prompt, system,
        model=model,
        base_url=f"{base}/v1",
        api_key="ollama",
        max_tokens=settings.ollama_max_tokens,
        extra_body=extra_body,
    )


async def _call_anthropic(prompt: str, system: str) -> str:
    try:
        import anthropic as _sdk
    except ImportError:
        raise RuntimeError(
            "anthropic package is required for the Anthropic provider. "
            "Run: pip install anthropic"
        )

    if not settings.anthropic_api_key:
        raise RuntimeError(
            "ANTHROPIC_API_KEY is not set. "
            "Get a key at https://console.anthropic.com/settings/keys"
        )

    client = _sdk.AsyncAnthropic(api_key=settings.anthropic_api_key)
    kwargs: dict = {
        "model":       settings.llm_model,
        "max_tokens":  settings.llm_max_tokens,
        "temperature": settings.llm_temperature,
        "messages":    [{"role": "user", "content": prompt}],
    }
    if system:
        kwargs["system"] = system

    response = await client.messages.create(**kwargs)
    text = response.content[0].text
    _record_tokens(response.usage.input_tokens, response.usage.output_tokens)
    return text


# ── Public API ────────────────────────────────────────────────────────────────

async def call_llm(prompt: str, system: str = "") -> str:
    """
    Route the prompt to the configured LLM provider and return the response.

    Provider is read from settings.llm_provider (env: LLM_PROVIDER).
    Token usage is recorded automatically in the active tracker.
    """
    provider = settings.llm_provider.strip().lower()
    logger.debug(
        "[LLM] provider=%s  model=%s  prompt_len=%d",
        provider,
        settings.ollama_model if provider == "ollama" else settings.llm_model,
        len(prompt),
    )

    if provider == "openrouter":
        return await _call_openrouter(prompt, system)
    elif provider == "ollama":
        return await _call_ollama(prompt, system)
    elif provider == "anthropic":
        return await _call_anthropic(prompt, system)
    else:
        raise ValueError(
            f"Unknown LLM_PROVIDER '{settings.llm_provider}'. "
            "Must be one of: openrouter | ollama | anthropic"
        )


def _repair_truncated_json(text: str) -> str:
    """
    Best-effort repair of a JSON object truncated by a token-budget cut-off.

    Walks the string tracking open braces, brackets, and string state.
    Closes any open string and then closes all open structures in reverse order.
    This handles the most common truncation patterns from LLMs.
    """
    open_stack: list[str] = []
    in_string = False
    escape    = False

    for ch in text:
        if escape:
            escape = False
            continue
        if ch == "\\" and in_string:
            escape = True
            continue
        if ch == '"':
            in_string = not in_string
            continue
        if not in_string:
            if   ch == "{": open_stack.append("}")
            elif ch == "[": open_stack.append("]")
            elif ch in "}]" and open_stack:
                open_stack.pop()

    suffix = ""
    if in_string:
        suffix += '"'            # close the unterminated string value
    suffix += "".join(reversed(open_stack))   # close open {[ in LIFO order
    return text + suffix


def parse_json(text: str) -> dict:
    """
    Extract and parse a JSON object from LLM output.

    Handles:
      • <think>…</think> blocks (DeepSeek-R1, Qwen3, etc.)
      • ```json … ``` fences
      • Leading / trailing prose
      • Truncated JSON (token-budget cut-off) — repaired automatically
    """
    if not text or not text.strip():
        raise ValueError("LLM returned an empty response")

    # Strip thinking blocks before any other processing
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL | re.IGNORECASE)
    # Strip markdown fences
    text = re.sub(r"^```(?:json)?\s*", "", text.strip(), flags=re.MULTILINE)
    text = re.sub(r"```\s*$",          "", text.strip(), flags=re.MULTILINE)
    text = text.strip()

    if not text:
        raise ValueError("LLM response was empty after stripping thinking blocks / fences")

    match = re.search(r"\{.*\}", text, re.DOTALL)
    if match:
        text = match.group(0)

    # First attempt — parse as-is
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    # Second attempt — repair truncated JSON then parse
    repaired = _repair_truncated_json(text)
    logger.warning("[LLM] Repaired truncated JSON (%d → %d chars)", len(text), len(repaired))
    return json.loads(repaired)


async def call_llm_json(
    prompt: str,
    required_keys: list[str],
    system: str = "",
) -> dict:
    """
    Call the LLM and return a validated JSON dict.

    Retries up to settings.llm_retry_attempts times on parse/validation failure.
    """
    last_error: Exception | None = None

    for attempt in range(1, settings.llm_retry_attempts + 1):
        try:
            text   = await call_llm(prompt, system=system)
            result = parse_json(text)

            missing = [k for k in required_keys if k not in result]
            if missing:
                raise ValueError(f"Response missing required keys: {missing}")

            logger.debug("[LLM] JSON validated on attempt %d", attempt)
            return result

        except (json.JSONDecodeError, ValueError) as exc:
            last_error = exc
            logger.warning(
                "[LLM] Attempt %d/%d failed (%s): %s",
                attempt, settings.llm_retry_attempts, type(exc).__name__, exc,
            )

    raise ValueError(
        f"LLM did not return valid JSON after {settings.llm_retry_attempts} attempts. "
        f"Last error: {last_error}"
    )
