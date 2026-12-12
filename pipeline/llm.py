"""Provider-agnostic LLM call. Switch provider/model in config.yaml.

Supported: gemini (Google AI Studio key), anthropic (Claude API key).
Both use plain HTTPS (no SDK), so a provider change needs no new dependency.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass

import requests
from tenacity import retry, retry_if_exception, stop_after_attempt, wait_exponential

from .config import secret

log = logging.getLogger(__name__)
TIMEOUT = 180


@dataclass
class LLMResult:
    text: str
    model: str
    provider: str
    input_tokens: int = 0
    output_tokens: int = 0


class LLMError(RuntimeError):
    pass


class RetryableHTTP(LLMError):
    pass


def _check(r: requests.Response, provider: str) -> dict:
    if r.status_code == 429 or r.status_code >= 500:
        raise RetryableHTTP(f"{provider} HTTP {r.status_code}: {_short(r.text)}")
    if r.status_code >= 400:
        raise LLMError(f"{provider} HTTP {r.status_code}: {_short(r.text)}")
    return r.json()


def _short(s: str, n: int = 300) -> str:
    return " ".join(s.split())[:n]


_retry = retry(
    retry=retry_if_exception(lambda e: isinstance(e, (RetryableHTTP, requests.ConnectionError, requests.Timeout))),
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=5, min=5, max=60),
    reraise=True,
)


@_retry
def _gemini(model: str, system: str, user: str, max_tokens: int, temperature: float, json_mode: bool = False) -> LLMResult:
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    body = {
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user", "parts": [{"text": user}]}],
        "generationConfig": {"maxOutputTokens": max_tokens, "temperature": temperature},
    }
    if json_mode:
        body["generationConfig"]["responseMimeType"] = "application/json"
    r = requests.post(url, json=body, headers={"x-goog-api-key": secret("GEMINI_API_KEY")}, timeout=TIMEOUT)
    data = _check(r, "gemini")
    cands = data.get("candidates") or []
    if not cands:
        reason = (data.get("promptFeedback") or {}).get("blockReason", "no candidates")
        raise LLMError(f"gemini returned no text ({reason})")
    parts = (cands[0].get("content") or {}).get("parts") or []
    text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
    if not text.strip():
        raise LLMError(f"gemini returned empty text (finishReason={cands[0].get('finishReason')})")
    usage = data.get("usageMetadata") or {}
    return LLMResult(text.strip(), model, "gemini", usage.get("promptTokenCount", 0), usage.get("candidatesTokenCount", 0))


@_retry
def _anthropic(model: str, system: str, user: str, max_tokens: int, temperature: float, json_mode: bool = False) -> LLMResult:
    body = {
        "model": model,
        "max_tokens": max_tokens,
        "temperature": temperature,
        "system": [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
        "messages": [{"role": "user", "content": user}],
    }
    headers = {
        "x-api-key": secret("ANTHROPIC_API_KEY"),
        "anthropic-version": "2023-06-01",
        "content-type": "application/json",
    }
    r = requests.post("https://api.anthropic.com/v1/messages", json=body, headers=headers, timeout=TIMEOUT)
    data = _check(r, "anthropic")
    text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
    if not text.strip():
        raise LLMError(f"anthropic returned empty text (stop_reason={data.get('stop_reason')})")
    u = data.get("usage") or {}
    inp = u.get("input_tokens", 0) + u.get("cache_read_input_tokens", 0) + u.get("cache_creation_input_tokens", 0)
    return LLMResult(text.strip(), model, "anthropic", inp, u.get("output_tokens", 0))


PROVIDERS = {"gemini": _gemini, "anthropic": _anthropic}


def generate(llm_cfg: dict, system: str, user: str, json_mode: bool = False) -> LLMResult:
    provider = llm_cfg["provider"]
    if provider not in PROVIDERS:
        raise LLMError(f"Unknown llm.provider '{provider}'. Use one of: {', '.join(PROVIDERS)}")
    fn = PROVIDERS[provider]
    models = [llm_cfg["model"], *llm_cfg.get("fallback_models", [])]
    errors = []
    for model in models:
        try:
            return fn(model, system, user, llm_cfg.get("max_output_tokens", 2000), llm_cfg.get("temperature", 0.4), json_mode)
        except Exception as exc:  # try the next model, then fail with all errors
            log.warning("llm %s/%s failed: %s", provider, model, exc)
            errors.append(f"{model}: {exc}")
    raise LLMError("All models failed. " + " | ".join(errors))
