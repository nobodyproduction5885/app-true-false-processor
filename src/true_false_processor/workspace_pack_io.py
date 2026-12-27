from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .io_utils import atomic_write_text
from .workspace_packs import MAX_PACK_JSON_BYTES, parse_assessment_pack


def render_assessment_pack(pack: dict[str, Any]) -> str:
    parsed = parse_assessment_pack(pack)
    return json.dumps(parsed, indent=2, sort_keys=True) + "\n"


def load_assessment_pack(path: str | Path) -> dict[str, Any]:
    source = Path(path)
    if not source.is_file():
        raise FileNotFoundError(source)
    if source.stat().st_size > MAX_PACK_JSON_BYTES:
        raise ValueError(f"assessment pack exceeds {MAX_PACK_JSON_BYTES} bytes")
    try:
        raw = json.loads(source.read_text(encoding="utf-8"))
    except UnicodeDecodeError as exc:
        raise ValueError("assessment pack must be valid UTF-8 JSON") from exc
    if not isinstance(raw, dict):
        raise ValueError("assessment pack must contain a JSON object")
    return parse_assessment_pack(raw)


def save_assessment_pack(pack: dict[str, Any], path: str | Path) -> Path:
    destination = Path(path)
    atomic_write_text(destination, render_assessment_pack(pack))
    return destination
