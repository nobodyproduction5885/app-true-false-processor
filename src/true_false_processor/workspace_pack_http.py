from __future__ import annotations

import json
from typing import Any, cast

from .workspace_pack_service import WorkspacePackService
from .workspace_packs import MAX_PACK_JSON_BYTES, parse_assessment_pack


def _required_string(payload: dict[str, Any], key: str) -> str:
    value = payload.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{key} must be a non-empty string")
    return value.strip()


def _optional_string(payload: dict[str, Any], key: str) -> str | None:
    value = payload.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{key} must be a string or null")
    return value.strip() or None


def _required_revision(payload: dict[str, Any], key: str) -> int:
    value = payload.get(key)
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise ValueError(f"{key} must be a positive integer")
    return value


def _string_array(payload: dict[str, Any], key: str, *, required: bool = False) -> tuple[str, ...]:
    value = payload.get(key)
    if value is None and not required:
        return ()
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ValueError(f"{key} must be a JSON array of strings")
    rendered = tuple(item.strip() for item in value if item.strip())
    if required and not rendered:
        raise ValueError(f"{key} must contain at least one string")
    return rendered


def _pack_document(payload: dict[str, Any]) -> dict[str, Any]:
    value = payload.get("pack")
    if not isinstance(value, dict):
        raise ValueError("pack must be a JSON object")
    encoded = json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    if len(encoded) > MAX_PACK_JSON_BYTES:
        raise ValueError(f"pack exceeds {MAX_PACK_JSON_BYTES} bytes")
    return parse_assessment_pack(cast(dict[str, Any], json.loads(encoded)))


def _bindings(payload: dict[str, Any]) -> dict[str, dict[str, Any]]:
    value = payload.get("bindings", {})
    if not isinstance(value, dict):
        raise ValueError("bindings must be a JSON object")
    result: dict[str, dict[str, Any]] = {}
    for component_id, binding in value.items():
        if not isinstance(component_id, str) or not component_id:
            raise ValueError("binding component IDs must be non-empty strings")
        if not isinstance(binding, dict):
            raise ValueError(f"binding for {component_id} must be a JSON object")
        allowed = {"parent_id", "root_title"}
        unknown = sorted(set(binding) - allowed)
        if unknown:
            raise ValueError(
                f"binding for {component_id} contains unsupported fields: " + ", ".join(unknown)
            )
        result[component_id] = cast(dict[str, Any], json.loads(json.dumps(binding)))
    return result


class WorkspacePackApi:
    """Path-free fixed-route payload adapter for local assessment packs."""

    def __init__(self, service: WorkspacePackService) -> None:
        self.service = service

    def catalog(self) -> dict[str, Any]:
        packs = []
        for summary in self.service.list_builtin():
            pack_id = str(summary["pack_id"])
            packs.append({**summary, "pack": self.service.builtin(pack_id)})
        return {"pack_count": len(packs), "packs": packs, "remote_catalog": False}

    def status(self) -> dict[str, Any]:
        return self.service.status()

    def inspect(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self.service.inspect(_pack_document(payload))

    def audit(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self.service.audit(_pack_document(payload)).to_dict()

    def preview(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self.service.preview_install(
            _pack_document(payload),
            bindings=_bindings(payload),
            source_kind=_optional_string(payload, "source_kind") or "local",
        ).to_dict()

    def install(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self.service.install(
            _pack_document(payload),
            expected_workspace_revision=_required_revision(
                payload,
                "expected_workspace_revision",
            ),
            expected_responses_revision=_required_revision(
                payload,
                "expected_responses_revision",
            ),
            preview_fingerprint=_required_string(payload, "preview_fingerprint"),
            bindings=_bindings(payload),
            source_kind=_optional_string(payload, "source_kind") or "local",
            installed_at=_optional_string(payload, "installed_at"),
        ).to_dict()

    def export(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self.service.export(
            node_ids=_string_array(payload, "node_ids", required=True),
            pack_id=_required_string(payload, "pack_id"),
            pack_version=_required_string(payload, "pack_version"),
            title=_required_string(payload, "title"),
            purpose=_required_string(payload, "purpose"),
            limitations=_string_array(payload, "limitations", required=True),
            description=_optional_string(payload, "description") or "",
            author=_optional_string(payload, "author") or "",
            tags=_string_array(payload, "tags"),
            created_at=_optional_string(payload, "created_at"),
        )
