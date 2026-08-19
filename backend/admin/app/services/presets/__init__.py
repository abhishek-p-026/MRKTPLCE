"""Bundled provider presets (JSON).

A preset is a complete provider config (the same shape stored on
``MCPServer.config``) shipped as data — **not code**. The admin UI can load a
preset to prefill the structured form, then edit anything before saving.

Presets are discovered from the JSON files in this directory. To add a new
preset, drop a ``<name>.json`` file here; it appears in ``list_presets()``
automatically.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

_PRESETS_DIR = Path(__file__).resolve().parent


def list_presets() -> list[str]:
    """Return preset names (file stems, sorted) available in this directory."""
    if not _PRESETS_DIR.is_dir():
        return []
    names = sorted(p.stem for p in _PRESETS_DIR.glob("*.json"))
    return names


def load_preset(name: str) -> dict:
    """Load and return a preset's config JSON by name (file stem)."""
    safe = os.path.basename(name)
    path = _PRESETS_DIR / f"{safe}.json"
    if not path.is_file():
        raise FileNotFoundError(f"Unknown provider preset: {name}")
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)