"""Test-only provider preset loader (JSON fixture data).

The shipped "Start from a preset" admin feature was removed, along with the
runtime ``app.services.presets`` package and the ``/api/v1/presets`` router.
The preset JSON survives only as fixture data for tests that need a known-good
provider config (QuickBooks / api_key_example / whatsapp) to seed
``MCPServer.config`` — so tests keep calling ``load_preset(name)`` unchanged.

Preset configs are discovered from the JSON files in ``tests/fixtures/presets/``.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

_PRESETS_DIR = Path(__file__).resolve().parent / "presets"


def list_presets() -> list[str]:
    """Return preset names (file stems, sorted) available in this directory."""
    if not _PRESETS_DIR.is_dir():
        return []
    return sorted(p.stem for p in _PRESETS_DIR.glob("*.json"))


def load_preset(name: str) -> dict:
    """Load and return a preset's config JSON by name (file stem)."""
    safe = os.path.basename(name)
    path = _PRESETS_DIR / f"{safe}.json"
    if not path.is_file():
        raise FileNotFoundError(f"Unknown provider preset: {name}")
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)