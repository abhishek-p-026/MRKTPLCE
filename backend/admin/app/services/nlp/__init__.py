"""NLP chat package (formerly a single ``chat.py`` service).

Owns the multi-step agent planner (``nlp_chat``) plus its prompt templates, LLM
client, tool manifest builder, route parser, tool executor, and diagram
post-processing. Exposes the public surface consumed by the client gateway:

- ``nlp_chat`` / ``ChatError`` (used by ``backend/client/app/gateway/v1/chat.py``)
- ``_norm_tool_tokens`` / ``_resolve_tool_name`` / ``_spec_from`` (used by tests)

``app/services/chat.py`` remains as a thin re-export shim so existing imports
keep working.
"""
from app.services.nlp.llm_client import ChatError
from app.services.nlp.manifest import _norm_tool_tokens, _resolve_tool_name
from app.services.nlp.planner import nlp_chat
from app.services.nlp.routing import _spec_from

__all__ = [
    "ChatError",
    "nlp_chat",
    "_norm_tool_tokens",
    "_resolve_tool_name",
    "_spec_from",
]