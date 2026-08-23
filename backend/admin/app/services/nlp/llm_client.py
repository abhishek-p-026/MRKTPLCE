"""OpenAI-compatible LLM HTTP client for the NLP chat pipeline.

Thin wrapper around ``LLM_BASE_URL``/``LLM_MODEL``/``LLM_API_KEY`` chat
completions. Centralizing it here means provider/transport changes (streaming,
SDK swap, Anthropic, …) touch only this module.
"""
from __future__ import annotations

import json
import logging
import time
from typing import Any

import httpx

from app.core.config import settings

logger = logging.getLogger(__name__)


def _llm_ident() -> str:
    """Human-readable ``<provider>/<model>`` for per-query trace logging.

    Reads the live ``settings`` values so multi-model setups (swapping
    ``LLM_PROVIDER`` / ``LLM_MODEL``) are reflected automatically on every
    query's ``flow`` line without code changes.
    """
    return f"{settings.LLM_PROVIDER}/{settings.LLM_MODEL}"


class ChatError(Exception):
    """Raised when the chat pipeline cannot complete (LLM down, no tools, etc.)."""


def _chat_headers() -> dict[str, str]:
    headers = {"Content-Type": "application/json"}
    if settings.LLM_API_KEY:
        headers["Authorization"] = f"Bearer {settings.LLM_API_KEY}"
    return headers


async def _llm_chat(
    messages: list[dict[str, str]],
    *,
    temperature: float = 0.0,
    max_tokens: int = 1500,
    json_mode: bool = False,
) -> str:
    """Call the OpenAI-compatible endpoint and return the assistant content."""
    if not settings.LLM_BASE_URL:
        raise ChatError("LLM_BASE_URL is not configured")
    if not settings.LLM_API_KEY:
        raise ChatError(
            f"No API key configured for LLM_PROVIDER={settings.LLM_PROVIDER!r}. "
            f"Set LLM_API_KEY (or the provider-specific key, e.g. GEMINI_API_KEY) "
            f"in .env / docker-compose to enable NLP Chat."
        )
    url = settings.LLM_BASE_URL.rstrip("/") + "/chat/completions"
    payload = {
        "model": settings.LLM_MODEL,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    started = time.monotonic()
    try:
        async with httpx.AsyncClient(timeout=settings.LLM_TIMEOUT) as client:
            resp = await client.post(url, headers=_chat_headers(), json=payload)
    except httpx.HTTPError as e:
        raise ChatError(f"LLM request failed: {e}") from e

    duration_ms = round((time.monotonic() - started) * 1000, 1)
    if resp.status_code >= 400:
        detail = resp.text[:500]
        raise ChatError(f"LLM returned {resp.status_code}: {detail}")

    try:
        data = resp.json()
        msg = data["choices"][0]["message"]
    except (ValueError, KeyError, IndexError) as e:
        raise ChatError(f"Unexpected LLM response: {e}") from e
    # Some OpenAI-compatible providers (notably Gemini) occasionally return a
    # message with content=null / no content key (e.g. a thinking-only turn or
    # a truncated response). Tolerate that instead of crashing the chat turn:
    # fall back to reasoning fields, then to an empty string so the caller's
    # "no content -> {}" path handles it gracefully.
    content = msg.get("content")
    if not content:
        content = msg.get("reasoning_content") or msg.get("reasoning") or ""
    logger.info(
        "llm request model=%s json_mode=%s duration_ms=%s",
        settings.LLM_MODEL, json_mode, duration_ms,
    )
    return content or ""


async def _llm_json(messages: list[dict[str, str]]) -> Any:
    """Ask the LLM for JSON; returns the parsed dict/list or {} on failure."""
    content = await _llm_chat(messages, json_mode=True)
    if not content:
        return {}
    text = content.strip()
    # Strip code fences if the model wrapped JSON in ```json ... ```.
    if text.startswith("```"):
        text = text.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
    try:
        return json.loads(text)
    except (ValueError, TypeError) as e:
        logger.warning("LLM returned non-JSON: %s", content[:200])
        raise ChatError(f"LLM did not return valid JSON: {e}") from e