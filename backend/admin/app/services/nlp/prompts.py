"""Prompt templates for the NLP chat planner."""
import functools
from pathlib import Path

import yaml

@functools.lru_cache(maxsize=1)
def _load_prompt_template() -> str:
    path = Path(__file__).parent / "prompt.yaml"
    with open(path, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f)
    return data["system_prompt"]

def render_system_prompt(connected_manifest: str, unconnected_list: str) -> str:
    """Hydrates the YAML prompt template with connected/unconnected MCPs."""
    template = _load_prompt_template()
    # Using simple replace to avoid Jinja dependency and brace escaping issues in format()
    rendered = template.replace("{connected_manifest_json}", connected_manifest)
    rendered = rendered.replace("{unconnected_list}", unconnected_list)
    return rendered
