from __future__ import annotations

import copy
import json
import re
from dataclasses import dataclass
from typing import Any

from .truth_models import TruthLedger
from .truth_operations import TruthOperation, TruthOperationError, parse_truth_operation

MAX_PLAN_OPERATIONS = 100
MAX_PLAN_BYTES = 256 * 1024
_ID = re.compile(r"[a-z0-9][a-z0-9._-]{0,127}\Z")
_PAYLOAD_FIELDS = {
    "create_scope": {"kind", "parent_id", "title", "order", "repository", "ref"},
    "update_scope": {"title", "order", "repository", "ref"},
    "rescope": {"parent_id"},
    "create_truth": {"statement", "context", "domain_path", "order", "default_change_control"},
    "update_truth": {"statement", "context", "domain_path", "order", "default_change_control"},
    "reorder": {"order"},
    "change_control": {"change_control"},
}


@dataclass(frozen=True)
class TruthOperationPlan:
    """An ephemeral exact request, never a new canonical document or authority."""

    plan_id: str
    expected_revision: int
    operations: tuple[TruthOperation, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "plan_id": self.plan_id,
            "expected_revision": self.expected_revision,
            "operations": [operation.to_dict() for operation in self.operations],
        }


@dataclass(frozen=True)
class TruthPlanPreview:
    plan: TruthOperationPlan
    candidate: TruthLedger
    fingerprint: str
    requires_owner_authorization: bool
    impact: dict[str, Any]

    @property
    def expected_revision(self) -> int:
        return self.plan.expected_revision

    def to_dict(self, *, include_candidate: bool = False) -> dict[str, Any]:
        document = {
            **copy.deepcopy(self.impact),
            "ledger_id": self.candidate.id,
            "expected_revision": self.expected_revision,
            "candidate_revision": self.candidate.revision,
            "plan": self.plan.to_dict(),
            "fingerprint": self.fingerprint,
            "requires_owner_authorization": self.requires_owner_authorization,
        }
        if include_candidate:
            document["candidate"] = self.candidate.to_dict()
        return document


def _identifier(value: Any) -> bool:
    return isinstance(value, str) and _ID.fullmatch(value) is not None


def parse_truth_plan(raw: dict[str, Any]) -> TruthOperationPlan:
    """Reject ambiguous, duplicate, excessive or caller-authorized requests."""
    if set(raw) != {"plan_id", "expected_revision", "operations"}:
        raise TruthOperationError("truth plan contains missing or unsupported fields")
    revision, operations = raw["expected_revision"], raw["operations"]
    if not _identifier(raw["plan_id"]) or type(revision) is not int or revision < 1:
        raise TruthOperationError("truth plan identity or starting revision is invalid")
    if not isinstance(operations, list) or not 1 <= len(operations) <= MAX_PLAN_OPERATIONS:
        raise TruthOperationError("truth plan must contain between 1 and 100 operations")
    try:
        encoded = json.dumps(raw, ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (TypeError, ValueError, OverflowError) as exc:
        raise TruthOperationError("truth plan is not finite JSON") from exc
    if len(encoded) > MAX_PLAN_BYTES:
        raise TruthOperationError("truth plan is outside the supported size limit")
    parsed = []
    ids: set[str] = set()
    changes: set[str] = set()
    for item in operations:
        if (
            not isinstance(item, dict)
            or not _identifier(item.get("operation_id"))
            or len(item["operation_id"]) > 122
        ):
            raise TruthOperationError("truth plan operation identity is invalid")
        for key in ("truth_id", "scope_id", "target_event_id"):
            if item.get(key) is not None and not _identifier(item[key]):
                raise TruthOperationError("truth plan operation target is invalid")
        payload = item.get("payload")
        if payload is not None and not isinstance(payload, dict):
            raise TruthOperationError("truth plan operation payload must be an object")
        operation = parse_truth_operation(item)
        kind = operation.kind.value
        if set(payload or {}) - _PAYLOAD_FIELDS.get(kind, set()):
            raise TruthOperationError("truth plan operation payload contains unsupported fields")
        scope_operation = kind.endswith("scope")
        assignment = kind in {
            "assign_true",
            "assign_false",
            "unset_assignment",
            "change_control",
            "reaffirm",
        }
        targets = {
            "truth_id": assignment or (not scope_operation and kind != "revert"),
            "scope_id": scope_operation or assignment,
            "target_event_id": kind == "revert",
        }
        if any(
            (getattr(operation, key) is not None) != required for key, required in targets.items()
        ):
            raise TruthOperationError("truth plan operation targets do not match its kind")
        change = operation.to_dict()
        change.pop("operation_id")
        # Null and empty payloads have identical primitive semantics.
        change["payload"] = change["payload"] or {}
        key = json.dumps(change, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        if operation.operation_id in ids or key in changes:
            raise TruthOperationError("truth plan contains duplicate operations")
        ids.add(operation.operation_id)
        changes.add(key)
        parsed.append(operation)
    return TruthOperationPlan(raw["plan_id"], revision, tuple(parsed))
