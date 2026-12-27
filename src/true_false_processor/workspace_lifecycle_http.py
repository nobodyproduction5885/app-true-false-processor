from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any, cast

from .workspace_lifecycle import parse_lifecycle_operation
from .workspace_lifecycle_service import WorkspaceLifecycleService

MAX_TEMPLATE_JSON_BYTES = 1024 * 1024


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


def _required_revision(payload: dict[str, Any]) -> int:
    value = payload.get("expected_revision")
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise ValueError("expected_revision must be a positive integer")
    return value


def _template_document(payload: dict[str, Any]) -> dict[str, Any]:
    value = payload.get("template")
    if not isinstance(value, dict):
        raise ValueError("template must be a JSON object")
    encoded = json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    if len(encoded) > MAX_TEMPLATE_JSON_BYTES:
        raise ValueError(f"template exceeds {MAX_TEMPLATE_JSON_BYTES} bytes")
    return cast(dict[str, Any], json.loads(encoded))


class WorkspaceLifecycleApi:
    """Path-free fixed-route payload adapter for the local HTTP server."""

    def __init__(self, service: WorkspaceLifecycleService) -> None:
        self.service = service

    def search(self, query: dict[str, list[str]]) -> dict[str, Any]:
        archived_value = query.get("archived", [""])[0].casefold()
        archived: bool | None
        if archived_value in {"true", "1"}:
            archived = True
        elif archived_value in {"false", "0"}:
            archived = False
        elif archived_value:
            raise ValueError("archived must be true or false")
        else:
            archived = None
        results = self.service.search(
            query=query.get("q", [""])[0],
            entity_types=tuple(query.get("type", [])),
            subject_scopes=tuple(query.get("scope", [])),
            archived=archived,
            answer_states=tuple(query.get("answer", [])),
            review_statuses=tuple(query.get("review_status", [])),
            node_id=query.get("node_id", [None])[0],
            concept_id=query.get("concept_id", [None])[0],
            as_of=query.get("as_of", [None])[0],
        )
        return {"result_count": len(results), "results": [item.to_dict() for item in results]}

    def preview(self, payload: dict[str, Any]) -> dict[str, Any]:
        operation = payload.get("operation")
        if not isinstance(operation, dict):
            raise ValueError("operation must be a JSON object")
        return self.service.preview(parse_lifecycle_operation(operation)).to_dict()

    def apply(self, payload: dict[str, Any]) -> dict[str, Any]:
        operation = payload.get("operation")
        if not isinstance(operation, dict):
            raise ValueError("operation must be a JSON object")
        return self.service.apply(
            parse_lifecycle_operation(operation),
            expected_revision=_required_revision(payload),
            preview_fingerprint=_required_string(payload, "preview_fingerprint"),
        ).to_dict()

    def clone(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self.service.clone(
            node_id=_required_string(payload, "node_id"),
            parent_id=_optional_string(payload, "parent_id"),
            title=_optional_string(payload, "title"),
            expected_revision=_required_revision(payload),
        ).to_dict()

    def template_export(self, payload: dict[str, Any]) -> dict[str, Any]:
        raw_tags = payload.get("tags", [])
        if not isinstance(raw_tags, list) or not all(isinstance(item, str) for item in raw_tags):
            raise ValueError("tags must be a JSON array of strings")
        include_archived = payload.get("include_archived", False)
        if not isinstance(include_archived, bool):
            raise ValueError("include_archived must be a boolean")
        return self.service.export_template(
            node_id=_required_string(payload, "node_id"),
            title=_optional_string(payload, "title"),
            description=_optional_string(payload, "description") or "",
            author=_optional_string(payload, "author") or "",
            tags=tuple(item.strip() for item in raw_tags if item.strip()),
            created_at=_optional_string(payload, "created_at"),
            include_archived=include_archived,
        )

    def template_import_preview(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self.service.preview_template_import(
            _template_document(payload),
            parent_id=_required_string(payload, "parent_id"),
        ).to_dict()

    def template_import(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self.service.import_template(
            _template_document(payload),
            parent_id=_required_string(payload, "parent_id"),
            expected_revision=_required_revision(payload),
            preview_fingerprint=_required_string(payload, "preview_fingerprint"),
        ).to_dict()

    def backup_bytes(self) -> tuple[bytes, dict[str, Any]]:
        with tempfile.TemporaryDirectory(prefix="tfp-browser-backup-") as directory:
            output = Path(directory) / "workspace.tfp-backup.zip"
            inspection = self.service.backup(output)
            content = output.read_bytes()
            return content, inspection.to_dict()
