from __future__ import annotations

import json
import re
from typing import Any, cast

from .workspace_studio import StudioOperation, StudioOperationKind
from .workspace_studio_service import WorkspaceStudioService

_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,127}$")
_FINGERPRINT = re.compile(r"^[A-F0-9]{64}$")


class StudioRequestError(ValueError):
    """A fixed client diagnostic safe to map to an HTTP 4xx response."""


def _reject_unknown_fields(payload: dict[str, Any], allowed: set[str]) -> None:
    unknown = sorted(set(payload) - allowed)
    if unknown:
        raise StudioRequestError("Studio request contains unsupported fields")


def _structured_id(value: Any, *, label: str) -> str:
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise StudioRequestError(f"{label} must be a path-free structured identifier")
    return value


def _target_ids(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list):
        raise StudioRequestError("target_ids must be an array of structured identifiers")
    normalized = tuple(_structured_id(item, label="target_ids") for item in value)
    if len(normalized) != len(set(normalized)):
        raise StudioRequestError("target_ids must not contain duplicates")
    return normalized


def _object(value: Any, *, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise StudioRequestError(f"{label} must be a JSON object")
    try:
        return cast(dict[str, Any], json.loads(json.dumps(value, allow_nan=False)))
    except (TypeError, ValueError) as exc:
        raise StudioRequestError(f"{label} must contain finite JSON-compatible values") from exc


def _operation(payload: dict[str, Any]) -> StudioOperation:
    _reject_unknown_fields(payload, {"kind", "target_ids", "payload", "options"})
    kind_value = payload.get("kind")
    if not isinstance(kind_value, str):
        raise StudioRequestError("kind must be a supported Studio operation")
    try:
        kind = StudioOperationKind(kind_value)
    except ValueError:
        raise StudioRequestError("kind must be a supported Studio operation") from None
    return StudioOperation(
        kind=kind,
        target_ids=_target_ids(payload.get("target_ids")),
        payload=_object(payload.get("payload", {}), label="payload"),
        options=_object(payload.get("options", {}), label="options"),
    )


def _revision(value: Any) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise StudioRequestError("expected_revision must be a positive integer")
    return value


def _fingerprint(value: Any) -> str:
    if not isinstance(value, str) or not _FINGERPRINT.fullmatch(value):
        raise StudioRequestError("preview_fingerprint must be an uppercase SHA-256 digest")
    return value


class WorkspaceStudioApi:
    """Path-free browser/API adapter for Studio draft preview and apply."""

    def __init__(self, service: WorkspaceStudioService) -> None:
        self.service = service

    def state(self) -> dict[str, Any]:
        return self.service.state()

    def audit(self) -> dict[str, Any]:
        return self.service.audit().to_dict()

    def preview(self, payload: dict[str, Any]) -> dict[str, Any]:
        _reject_unknown_fields(payload, {"operation"})
        operation = _object(payload.get("operation"), label="operation")
        return self.service.preview(_operation(operation)).to_dict()

    def apply(self, payload: dict[str, Any]) -> dict[str, Any]:
        _reject_unknown_fields(
            payload,
            {"operation", "expected_revision", "preview_fingerprint"},
        )
        operation = _object(payload.get("operation"), label="operation")
        result = self.service.apply(
            _operation(operation),
            expected_revision=_revision(payload.get("expected_revision")),
            preview_fingerprint=_fingerprint(payload.get("preview_fingerprint")),
        )
        return result.to_dict()
