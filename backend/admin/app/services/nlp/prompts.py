"""Prompt templates for the NLP chat planner."""
import functools
from pathlib import Path

import yaml

@functools.lru_cache(maxsize=1)
def _load_prompt_data() -> dict:
    path = Path(__file__).parent / "prompt.yaml"
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)

def render_system_prompt(connected_manifest: str, unconnected_list: str) -> str:
    """Hydrates the YAML prompt template with connected/unconnected MCPs."""
    template = _load_prompt_data()["system_prompt"]
    # Using simple replace to avoid Jinja dependency and brace escaping issues in format()
    rendered = template.replace("{connected_manifest_json}", connected_manifest)
    rendered = rendered.replace("{unconnected_list}", unconnected_list)
    return rendered

def render_mcp_select_prompt(mcp_index_json: str) -> str:
    """Hydrates the stage-A integration-selector template."""
    template = _load_prompt_data()["mcp_select_prompt"]
    return template.replace("{mcp_index_json}", mcp_index_json)


def render_tool_select_prompt(
    mcp_name: str, mcp_id, tools_json: str, user_message: str, other_tools_json: str = "[]"
) -> str:
    """Hydrates the per-integration tool-selector template."""
    template = _load_prompt_data()["tool_select_prompt"]
    rendered = template.replace("{mcp_name}", mcp_name)
    rendered = rendered.replace("{mcp_id}", str(mcp_id))
    rendered = rendered.replace("{tools_json}", tools_json)
    rendered = rendered.replace("{other_tools_json}", other_tools_json)
    rendered = rendered.replace("{user_message}", user_message)
    return rendered


def render_orchestration_generation_prompt(server_name: str, server_description: str, capabilities_json: str) -> str:
    """Hydrates the generation prompt with server details."""
    template = _load_prompt_data()["orchestration_generation_prompt"]
    rendered = template.replace("{server_name}", server_name or "")
    rendered = rendered.replace("{server_description}", server_description or "")
    rendered = rendered.replace("{capabilities_json}", capabilities_json)
    return rendered
