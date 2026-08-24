"""OpenAI-compatible LLM HTTP client for the NLP chat pipeline.

Thin wrapper around ``LLM_BASE_URL``/``LLM_MODEL``/``LLM_API_KEY`` chat
completions. Centralizing it here means provider/transport changes (streaming,
SDK swap, Anthropic, …) touch only this module.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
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
    max_tokens: int = 3000,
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
    resp = None
    for attempt in range(1, 3):  # one automatic retry for transient failures
        try:
            async with httpx.AsyncClient(timeout=settings.LLM_TIMEOUT) as client:
                resp = await client.post(url, headers=_chat_headers(), json=payload)
        except httpx.TimeoutException as e:
            # Provider didn't respond in time (httpx timeout messages are often
            # EMPTY strings — always carry the exception type into the log).
            if attempt < 2:
                logger.warning(
                    "llm timeout (attempt %d/2, timeout=%ss) — retrying once",
                    attempt, settings.LLM_TIMEOUT,
                )
                await asyncio.sleep(1.5)
                continue
            raise ChatError(
                f"LLM timed out after {settings.LLM_TIMEOUT}s "
                f"({type(e).__name__}) — provider did not respond in time"
            ) from e
        except httpx.HTTPError as e:
            raise ChatError(
                f"LLM request failed: {type(e).__name__}: {str(e) or '(no message)'}"
            ) from e
        if str(resp.status_code) not in ("429", "500", "502", "503") or attempt == 2:
            break
        logger.warning(
            "llm transient status %s (attempt %d/2) — retrying once",
            resp.status_code, attempt,
        )
        await asyncio.sleep(1.5)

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


def _salvage_json(text: str) -> str | None:
    """Best-effort cleanup of near-miss LLM JSON.

    Handles the common Gemini slips: markdown fences, prose wrapped around the
    object, and trailing commas before ``}`` / ``]``. Returns a candidate JSON
    string (outermost ``{...}`` block) or None when nothing plausible remains.
    """
    t = text.strip()
    if t.startswith("```"):
        t = t.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
    start, end = t.find("{"), t.rfind("}")
    if start == -1 or end <= start:
        return None
    cand = t[start:end + 1]
    # Trailing commas: {"a": 1,,} / [1, 2,] — the single most common slip.
    cand = re.sub(r",\s*([}\]])", r"\1", cand)
    return cand


async def _llm_json(messages: list[dict[str, str]], *, attempts: int = 2) -> Any:
    """Ask the LLM for JSON; returns the parsed dict/list or {} on empty content.

    Tolerates near-miss output instead of failing the whole chat turn:
    1. Salvage pass — strips fences/prose, removes trailing commas, re-parses.
    2. Retry pass — one corrective follow-up call asking for valid JSON only
       (Gemini occasionally emits malformed JSON even in json_mode; a retry at
       temperature 0 usually emits it correctly).
    Raises ChatError only when every attempt fails to parse.
    """
    msgs = list(messages)
    last_err: Exception | None = None
    for attempt in range(1, attempts + 1):
        content = await _llm_chat(msgs, json_mode=True)
        if not content:
            return {}
        text = content.strip()
        # Strip code fences if the model wrapped JSON in ```json ... ```.
        if text.startswith("```"):
            text = text.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
        try:
            return json.loads(text)
        except (ValueError, TypeError) as e:
            last_err = e
        # Salvage pass: fences already handled; try wrapper-extraction + comma fix.
        candidate = _salvage_json(content)
        if candidate is not None:
            try:
                parsed = json.loads(candidate)
                logger.info(
                    "llm json salvaged on attempt %d/%d (%s)", attempt, attempts, last_err,
                )
                return parsed
            except (ValueError, TypeError):
                pass
        if attempt < attempts:
            logger.warning(
                "LLM returned non-JSON (attempt %d/%d): %s — retrying with correction",
                attempt, attempts, str(last_err)[:200],
            )
            msgs = list(messages) + [
                {"role": "assistant", "content": content[:1500]},
                {"role": "user", "content": (
                    f"That was not valid JSON ({last_err}). Output again: ONLY the corrected, "
                    "complete, valid JSON object — no prose, no markdown, no trailing commas."
                )},
            ]
            continue
    logger.warning("LLM returned non-JSON after %d attempts: %s", attempts, content[:200])
    raise ChatError(f"LLM did not return valid JSON: {last_err}")