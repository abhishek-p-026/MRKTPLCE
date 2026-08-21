"""Shared constants for the NLP chat package.

Centralizing the key-name / verb / noise maps keeps the parsing and name-
resolution modules (``routing``, ``manifest``) in sync and lint-clean.
"""

# Key names Gemini/OpenAI emit for the tool-call params container.
_PARAM_KEYS = ("tool_params", "params", "args", "input", "parameters", "arguments")
# Key names LLMs use for the owning MCP/integration.
_MCP_KEYS = ("mcp_name", "mcp", "integration", "server", "provider", "service")

# Verb normalization for fuzzy tool-name matching (see manifest._norm_tool_tokens).
_VERB_MAP = {
    "retrieve": "get", "update": "patch", "create": "post",
    "list": "get", "query": "get", "move": "patch",
    "append": "patch", "new": "post", "add": "patch",
}
_NORM_NOISE = {"api", "a", "an", "the", "by", "for", "of", "to", "in", "on", "and", "with", "id"}

# Excalidraw MCP tool that turns a drawn scene into a shareable URL.
EXCALIDRAW_EXPORT_TOOL = "export_to_excalidraw"