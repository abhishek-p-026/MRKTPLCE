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

def render_orchestration_generation_prompt(server_name: str, server_description: str, capabilities_json: str) -> str:
    """Hydrates the generation prompt with server details."""
    template = _load_prompt_data()["orchestration_generation_prompt"]
    rendered = template.replace("{server_name}", server_name or "")
    rendered = rendered.replace("{server_description}", server_description or "")
    rendered = rendered.replace("{capabilities_json}", capabilities_json)
    return rendered
