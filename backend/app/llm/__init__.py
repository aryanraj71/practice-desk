"""Optional LLM / vision client for any OpenAI-compatible chat-completions endpoint.

Used only server-side. When not configured, callers must fall back to deterministic logic;
``LLMUnavailable`` is raised so the fallback path is explicit and logged.
"""
from __future__ import annotations

import base64
import logging
import time

import httpx

from app.config import get_settings

log = logging.getLogger("pd.llm")


class LLMUnavailable(RuntimeError):
    """LLM not configured, timed out, rate-limited or returned an unusable response."""


def _post(payload: dict) -> dict:
    s = get_settings()
    if not (s.llm_base_url and s.llm_api_key):
        raise LLMUnavailable("llm_not_configured")
    url = s.llm_base_url.rstrip("/") + "/chat/completions"
    started = time.monotonic()
    try:
        with httpx.Client(timeout=s.llm_timeout_seconds) as client:
            r = client.post(url, json=payload, headers={"Authorization": f"Bearer {s.llm_api_key}"})
    except httpx.HTTPError as exc:
        raise LLMUnavailable(f"llm_transport_error:{type(exc).__name__}") from exc
    elapsed = time.monotonic() - started
    if r.status_code >= 400:
        log.warning("llm http %s in %.2fs", r.status_code, elapsed)
        raise LLMUnavailable(f"llm_http_{r.status_code}")
    log.info("llm call ok in %.2fs", elapsed)
    return r.json()


def chat(messages: list[dict], *, model: str | None = None, temperature: float = 0.0,
         max_tokens: int = 900, json_mode: bool = False) -> str:
    s = get_settings()
    payload: dict = {
        "model": model or s.llm_model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    data = _post(payload)
    try:
        return data["choices"][0]["message"]["content"] or ""
    except (KeyError, IndexError, TypeError) as exc:
        raise LLMUnavailable("llm_bad_response") from exc


def vision(prompt: str, png_bytes: bytes, *, max_tokens: int = 1200) -> str:
    s = get_settings()
    if not s.vision_enabled:
        raise LLMUnavailable("vision_not_configured")
    b64 = base64.b64encode(png_bytes).decode()
    messages = [{
        "role": "user",
        "content": [
            {"type": "text", "text": prompt},
            {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}},
        ],
    }]
    return chat(messages, model=s.llm_vision_model or s.llm_model, max_tokens=max_tokens)
