"""Model routing with controlled fallback.

Tiers:
  reasoning      - complex reasoning (tailoring, matching rationale)  -> capable cloud model
  extraction     - structured extraction from documents               -> economical model
  classification - lightweight labels (email type, etc.)              -> local Ollama model

Each tier has a primary ``provider:model`` plus a shared fallback chain.
Providers without a configured key / not reachable are skipped. If every
option fails, LLMUnavailable is raised -- callers must degrade gracefully
(heuristics) and say so; they never fabricate output.
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from typing import Any, Literal

import httpx

from app.config import get_settings
from app.core.logs import log
from app.core.secrets import secrets

Tier = Literal["reasoning", "extraction", "classification"]


class LLMUnavailable(Exception):
    pass


@dataclass
class LLMResult:
    text: str
    provider: str
    model: str
    latency_ms: int

    def json(self) -> Any:
        return parse_json_block(self.text)


def parse_json_block(text: str) -> Any:
    """Parse JSON from a model reply, tolerating ```json fences / prose around it."""
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    body = m.group(1) if m else text
    start = min([i for i in (body.find("{"), body.find("[")) if i >= 0], default=-1)
    if start < 0:
        raise ValueError("no JSON found in model output")
    end = max(body.rfind("}"), body.rfind("]"))
    return json.loads(body[start:end + 1])


# ---------------------------------------------------------------- providers
def _anthropic(model: str, system: str, prompt: str, max_tokens: int) -> str:
    key = secrets().get("anthropic_api_key")
    if not key:
        raise LLMUnavailable("anthropic key not set")
    import anthropic

    client = anthropic.Anthropic(api_key=key, timeout=120)
    msg = client.messages.create(model=model, max_tokens=max_tokens, system=system,
                                 messages=[{"role": "user", "content": prompt}])
    return "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")


GEMINI_THINKING_ROOM = 16384


def _gemini(model: str, system: str, prompt: str, max_tokens: int) -> str:
    key = secrets().get("gemini_api_key")
    if not key:
        raise LLMUnavailable("gemini key not set")
    from google import genai
    from google.genai import types

    client = genai.Client(api_key=key)
    # Gemini "thinking" models count their reasoning against max_output_tokens: leave room for it,
    # otherwise long tasks (cover letters, CVs) come back empty.
    r = client.models.generate_content(
        model=model, contents=prompt,
        config=types.GenerateContentConfig(system_instruction=system,
                                           max_output_tokens=min(max_tokens + GEMINI_THINKING_ROOM, 65536)))
    text = r.text or ""
    if not text.strip():
        reason = r.candidates[0].finish_reason if r.candidates else "no candidates"
        raise LLMUnavailable(f"empty response ({reason})")
    return text


def _ollama(model: str, system: str, prompt: str, max_tokens: int) -> str:
    url = get_settings().ollama_url.rstrip("/") + "/api/chat"
    try:
        r = httpx.post(url, timeout=180, json={
            "model": model, "stream": False, "options": {"num_predict": max_tokens},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}]})
    except httpx.HTTPError as e:
        raise LLMUnavailable(f"ollama unreachable: {e}") from e
    r.raise_for_status()
    return r.json()["message"]["content"]


def _openai(model: str, system: str, prompt: str, max_tokens: int) -> str:
    key = secrets().get("openai_api_key")
    if not key:
        raise LLMUnavailable("openai key not set")
    import openai

    client = openai.OpenAI(api_key=key, timeout=120)
    r = client.chat.completions.create(model=model, max_completion_tokens=max_tokens, messages=[
        {"role": "system", "content": system}, {"role": "user", "content": prompt}])
    return r.choices[0].message.content or ""


PROVIDERS = {"anthropic": _anthropic, "gemini": _gemini, "ollama": _ollama, "openai": _openai}


def _routing() -> dict[str, Any]:
    """Settings-table overrides win over env defaults."""
    s = get_settings()
    cfg = {"reasoning": s.model_reasoning, "extraction": s.model_extraction,
           "classification": s.model_classification, "fallbacks": list(s.model_fallbacks)}
    try:
        from app.db import session_scope
        from app.models import Setting

        with session_scope() as db:
            row = db.get(Setting, "model_routing")
            if row and isinstance(row.value, dict):
                cfg.update({k: v for k, v in row.value.items() if k in cfg and v})
    except Exception:
        pass
    return cfg


def chain_for(tier: Tier) -> list[str]:
    cfg = _routing()
    chain = [cfg[tier]] + [m for m in cfg["fallbacks"] if m != cfg[tier]]
    return chain


def complete(tier: Tier, system: str, prompt: str, *, max_tokens: int = 4000,
             allow_local: bool = True, expect_json: bool = False) -> LLMResult:
    """Try each model of the tier in order. With expect_json, a reply that is not valid JSON counts as a
    failure of that model and the next one is tried (instead of giving up on the first malformed reply)."""
    errors = []
    for spec in chain_for(tier):
        provider, _, model = spec.partition(":")
        if provider == "ollama" and not allow_local:
            continue
        fn = PROVIDERS.get(provider)
        if not fn:
            errors.append(f"{spec}: unknown provider")
            continue
        t0 = time.monotonic()
        try:
            text = fn(model, system, prompt, max_tokens)
            if not text.strip():
                raise LLMUnavailable("empty response")
            if expect_json:
                try:
                    parse_json_block(text)
                except ValueError as e:
                    raise LLMUnavailable(f"reply was not valid JSON ({str(e)[:80]})") from None
            return LLMResult(text, provider, model, int((time.monotonic() - t0) * 1000))
        except LLMUnavailable as e:
            errors.append(f"{spec}: {e}")
        except Exception as e:  # provider error -> try next
            log.warning("LLM %s failed: %s", spec, e)
            errors.append(f"{spec}: {type(e).__name__}: {str(e)[:200]}")
    raise LLMUnavailable("; ".join(errors) or "no models configured")


def provider_status() -> dict[str, Any]:
    st = secrets().status()
    ollama_ok, ollama_models = False, []
    try:
        r = httpx.get(get_settings().ollama_url.rstrip("/") + "/api/tags", timeout=2)
        ollama_ok = r.status_code == 200
        ollama_models = [m["name"] for m in r.json().get("models", [])]
    except Exception:
        pass
    return {
        "routing": _routing(),
        "providers": {
            "anthropic": {"configured": st.get("anthropic_api_key", False)},
            "gemini": {"configured": st.get("gemini_api_key", False)},
            "openai": {"configured": st.get("openai_api_key", False)},
            "ollama": {"configured": ollama_ok, "models": ollama_models},
        },
    }
