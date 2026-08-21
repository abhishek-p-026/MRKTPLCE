"""Compatibility shim for the NLP chat service.

The chat pipeline lives in the :mod:`app.services.nlp` package (planner,
prompts, llm_client, manifest, routing, tool_executor). This module re-exports
the public surface so existing importers keep working unchanged:

- ``nlp_chat`` / ``ChatError``  → ``backend/client/app/gateway/v1/chat.py``
- ``_norm_tool_tokens`` / ``_resolve_tool_name`` / ``_spec_from`` → tests
"""
from app.services.nlp import (
    ChatError,
    nlp_chat,
    _norm_tool_tokens,
    _resolve_tool_name,
    _spec_from,
)

__all__ = ["ChatError", "nlp_chat", "_norm_tool_tokens", "_resolve_tool_name", "_spec_from"]