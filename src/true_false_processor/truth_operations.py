from __future__ import annotations

import copy
import hashlib
import json
import uuid
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from enum import StrEnum
from typing import TYPE_CHECKING, Any, cast

from .truth_models import (
    TruthAssignment,
    TruthChangeControl,
    TruthEvent,
    TruthEventKind,
    TruthLedger,
    TruthProposalOperation,
    TruthScopeKind,
)
from .truth_resolution import resolve_truths, truth_scope_chain
from .truth_store import TruthLedgerStore, TruthRevisionConflict
from .truth_validation import compute_truth_event_hash, parse_truth_ledger

if TYPE_CHECKING:
    from .truth_plans import TruthPlanPreview


class TruthOperationKind(StrEnum):
    CREATE_SCOPE = "create_scope"
    UPDATE_SCOPE = "update_scope"
    ARCHIVE_SCOPE = "archive_scope"
    CREATE_TRUTH = "create_truth"
    UPDATE_TRUTH = "update_truth"
    ARCHIVE_TRUTH = "archive_truth"
    ASSIGN_TRUE = "assign_true"
    ASSIGN_FALSE = "assign_false"
    UNSET_ASSIGNMENT = "unset_assignment"
    CHANGE_CONTROL = "change_control"
    RESCOPE = "rescope"
    REORDER = "reorder"
    REAFFIRM = "reaffirm"
    REVERT = "revert"


class TruthOperationError(ValueError):
    """A safe, content-free logical operation error."""


class TruthOwnerOnlyConflict(TruthOperationError):
    """A mutation would bypass an effective owner-controlled assignment."""


class TruthPreviewConflict(TruthRevisionConflict):
    """An apply no longer matches its exact preview fingerprint."""


@dataclass(frozen=True)
class TruthOperation:
    kind: TruthOperationKind
    operation_id: str
    occurred_at: str
    truth_id: str | None = None
    scope_id: str | None = None
    target_event_id: str | None = None
    payload: dict[str, Any] | None = None

    @classmethod
    def create(
        cls,
        kind: TruthOperationKind | str,
        *,
        truth_id: str | None = None,
        scope_id: str | None = None,
        target_event_id: str | None = None,
        payload: dict[str, Any] | None = None,
        operation_id: str | None = None,
        occurred_at: str | None = None,
    ) -> TruthOperation:
        return cls(
            kind=TruthOperationKind(kind),
            operation_id=operation_id or uuid.uuid4().hex,
            occurred_at=occurred_at
            or datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z"),
            truth_id=truth_id,
            scope_id=scope_id,
            target_event_id=target_event_id,
            payload=copy.deepcopy(payload),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind.value,
            "operation_id": self.operation_id,
            "truth_id": self.truth_id,
            "scope_id": self.scope_id,
            "target_event_id": self.target_event_id,
            "payload": copy.deepcopy(self.payload),
        }


@dataclass(frozen=True)
class TruthMutationPreview:
    ledger_id: str
    expected_revision: int
    candidate_revision: int
    fingerprint: str
    operation: TruthOperation
    candidate: TruthLedger
    affected_scope_ids: tuple[str, ...]
    affected_truth_ids: tuple[str, ...]
    active_assignment_changes: tuple[str, ...]
    effective_context_additions: tuple[str, ...]
    effective_context_removals: tuple[str, ...]
    blocked_owner_only_changes: tuple[str, ...]
    requires_owner_authorization: bool
    projection_scope_ids: tuple[str, ...]
    backup_recommended: bool
    reversible: bool
    warnings: tuple[str, ...]

    def to_dict(self, *, include_candidate: bool = False) -> dict[str, Any]:
        document: dict[str, Any] = {
            "ledger_id": self.ledger_id,
            "expected_revision": self.expected_revision,
            "candidate_revision": self.candidate_revision,
            "fingerprint": self.fingerprint,
            "operation": self.operation.to_dict(),
            "affected_scope_ids": list(self.affected_scope_ids),
            "affected_truth_ids": list(self.affected_truth_ids),
            "active_assignment_changes": list(self.active_assignment_changes),
            "effective_context_additions": list(self.effective_context_additions),
            "effective_context_removals": list(self.effective_context_removals),
            "blocked_owner_only_changes": list(self.blocked_owner_only_changes),
            "requires_owner_authorization": self.requires_owner_authorization,
            "projection_scope_ids": list(self.projection_scope_ids),
            "backup_recommended": self.backup_recommended,
            "reversible": self.reversible,
            "warnings": list(self.warnings),
        }
        if include_candidate:
            document["candidate"] = self.candidate.to_dict()
        return document


@dataclass(frozen=True)
class TruthApplyResult:
    ledger: TruthLedger
    preview: TruthMutationPreview | TruthPlanPreview
    materialization_errors: tuple[str, ...] = ()
    materialization_status: str = "not_configured"

    def to_dict(self) -> dict[str, Any]:
        return {
            "ledger_id": self.ledger.id,
            "revision": self.ledger.revision,
            "fingerprint": self.preview.fingerprint,
            "materialization": self.materialization_status,
            "materialization_errors": list(self.materialization_errors),
        }


_EVENT_KIND = {
    TruthOperationKind.CREATE_SCOPE: TruthEventKind.SCOPE_CREATED,
    TruthOperationKind.UPDATE_SCOPE: TruthEventKind.SCOPE_UPDATED,
    TruthOperationKind.ARCHIVE_SCOPE: TruthEventKind.SCOPE_ARCHIVED,
    TruthOperationKind.CREATE_TRUTH: TruthEventKind.TRUTH_CREATED,
    TruthOperationKind.UPDATE_TRUTH: TruthEventKind.TRUTH_UPDATED,
    TruthOperationKind.ARCHIVE_TRUTH: TruthEventKind.TRUTH_ARCHIVED,
    TruthOperationKind.ASSIGN_TRUE: TruthEventKind.ASSIGNED_TRUE,
    TruthOperationKind.ASSIGN_FALSE: TruthEventKind.ASSIGNED_FALSE,
    TruthOperationKind.UNSET_ASSIGNMENT: TruthEventKind.ASSIGNMENT_UNSET,
    TruthOperationKind.CHANGE_CONTROL: TruthEventKind.CHANGE_CONTROL_CHANGED,
    TruthOperationKind.RESCOPE: TruthEventKind.SCOPE_UPDATED,
    TruthOperationKind.REORDER: TruthEventKind.TRUTH_UPDATED,
    TruthOperationKind.REAFFIRM: TruthEventKind.TRUTH_REAFFIRMED,
    TruthOperationKind.REVERT: TruthEventKind.TRUTH_REVERTED,
}
_ENTITY_LIST = {"scope": "scopes", "truth": "truths", "assignment": "assignments"}
_PRIVATE_PAYLOAD_KEYS = {
    "path",
    "local_path",
    "repository_path",
    "directory",
    "credential",
    "credentials",
    "password",
    "token",
    "secret",
}


def _stable_timestamp(value: str) -> str:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise TruthOperationError("truth operation timestamp is invalid") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise TruthOperationError("truth operation timestamp is invalid")
    return value


def _normalized_payload(operation: TruthOperation) -> dict[str, Any]:
    payload = copy.deepcopy(operation.payload or {})
    encoded = json.dumps(payload, separators=(",", ":"), sort_keys=True, allow_nan=False)
    if len(encoded.encode("utf-8")) > 64 * 1024:
        raise TruthOperationError("truth operation payload is outside the supported size limit")
    _reject_private_payload(payload)
    return payload


def _reject_private_payload(value: Any) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            if str(key).casefold() in _PRIVATE_PAYLOAD_KEYS:
                raise TruthOperationError("truth operation payload contains an unsupported field")
            _reject_private_payload(item)
    elif isinstance(value, list):
        for item in value:
            _reject_private_payload(item)


def _entity_state(entity: str, record: dict[str, Any] | None) -> dict[str, Any] | None:
    if record is None:
        return None
    return {"entity": entity, "record": copy.deepcopy(record)}


def _find_record(
    document: dict[str, Any], entity: str, *, truth_id: str | None, scope_id: str | None
) -> tuple[int, dict[str, Any]] | None:
    values = cast(list[dict[str, Any]], document[_ENTITY_LIST[entity]])
    for index, record in enumerate(values):
        if entity == "scope" and record["id"] == scope_id:
            return index, record
        if entity == "truth" and record["id"] == truth_id:
            return index, record
        if (
            entity == "assignment"
            and record["truth_id"] == truth_id
            and record["scope_id"] == scope_id
        ):
            return index, record
    return None


def _require_id(value: str | None, label: str) -> str:
    if value is None:
        raise TruthOperationError(f"truth operation requires {label}")
    return value


def _broader_assignment(
    ledger: TruthLedger, truth_id: str, scope_id: str
) -> TruthAssignment | None:
    chain = truth_scope_chain(ledger, scope_id)
    assignment_by_scope = {
        item.scope_id: item for item in ledger.assignments if item.truth_id == truth_id
    }
    active: TruthAssignment | None = None
    for scope in chain:
        if scope.id == scope_id:
            break
        candidate = assignment_by_scope.get(scope.id)
        if candidate is not None:
            active = candidate
    return active


def _assignment_mutation(
    ledger: TruthLedger,
    document: dict[str, Any],
    operation: TruthOperation,
    value: bool | None,
    *,
    owner_authorized: bool,
) -> tuple[str, dict[str, Any] | None, dict[str, Any] | None, TruthEventKind]:
    truth_id = _require_id(operation.truth_id, "truth_id")
    scope_id = _require_id(operation.scope_id, "scope_id")
    existing = _find_record(document, "assignment", truth_id=truth_id, scope_id=scope_id)
    before = copy.deepcopy(existing[1]) if existing is not None else None
    if value is None:
        if existing is None:
            raise TruthOperationError("truth assignment is already unset")
        if (
            TruthChangeControl(str(existing[1]["change_control"])) is TruthChangeControl.OWNER_ONLY
            and not owner_authorized
        ):
            raise TruthOwnerOnlyConflict("owner confirmation is required")
        cast(list[dict[str, Any]], document["assignments"]).pop(existing[0])
        return "assignment", before, None, TruthEventKind.ASSIGNMENT_UNSET

    broader = _broader_assignment(ledger, truth_id, scope_id)
    if broader is not None and broader.change_control is TruthChangeControl.OWNER_ONLY:
        if broader.value != value:
            raise TruthOwnerOnlyConflict("owner-controlled truth blocks narrower contradiction")
        if existing is None:
            return "assignment", None, None, TruthEventKind.TRUTH_REAFFIRMED
    if existing is not None:
        current_control = TruthChangeControl(str(existing[1]["change_control"]))
        if current_control is TruthChangeControl.OWNER_ONLY and not owner_authorized:
            if bool(existing[1]["value"]) != value:
                raise TruthOwnerOnlyConflict("owner confirmation is required")
        cast(list[dict[str, Any]], document["assignments"]).pop(existing[0])

    definition = next((item for item in ledger.truths if item.id == truth_id), None)
    if definition is None or definition.archived:
        raise TruthOperationError("truth operation references an unavailable truth")
    scope = next((item for item in ledger.scopes if item.id == scope_id), None)
    if scope is None or scope.archived:
        raise TruthOperationError("truth operation references an unavailable scope")
    control = (
        str(existing[1]["change_control"])
        if existing is not None
        else definition.default_change_control.value
    )
    if TruthChangeControl(control) is TruthChangeControl.OWNER_ONLY and not owner_authorized:
        raise TruthOwnerOnlyConflict("owner confirmation is required")
    after = {
        "truth_id": truth_id,
        "scope_id": scope_id,
        "value": value,
        "change_control": control,
        "established_revision": ledger.revision + 1,
        "reason": "",
    }
    cast(list[dict[str, Any]], document["assignments"]).append(after)
    event_kind = TruthEventKind.ASSIGNED_TRUE if value else TruthEventKind.ASSIGNED_FALSE
    return "assignment", before, after, event_kind


def _replace_from_state(document: dict[str, Any], state: dict[str, Any], replacement: bool) -> None:
    entity = str(state["entity"])
    record = cast(dict[str, Any], copy.deepcopy(state["record"]))
    if entity == "scope_bundle":
        scope_records = cast(list[dict[str, Any]], record.get("scopes", []))
        scope_ids = {str(item["id"]) for item in scope_records}
        document["scopes"] = [
            item for item in document["scopes"] if str(item["id"]) not in scope_ids
        ]
        document["assignments"] = [
            item for item in document["assignments"] if str(item["scope_id"]) not in scope_ids
        ]
        if replacement:
            document["scopes"].extend(scope_records)
            document["assignments"].extend(copy.deepcopy(record.get("assignments", [])))
        return
    if entity == "truth_bundle":
        truth_record = cast(dict[str, Any], record["truth"])
        truth_id_value = str(truth_record["id"])
        document["truths"] = [
            item for item in document["truths"] if str(item["id"]) != truth_id_value
        ]
        document["assignments"] = [
            item for item in document["assignments"] if str(item["truth_id"]) != truth_id_value
        ]
        if replacement:
            document["truths"].append(truth_record)
            document["assignments"].extend(copy.deepcopy(record.get("assignments", [])))
        return
    truth_id = cast(str | None, record.get("truth_id") or record.get("id"))
    scope_id = cast(str | None, record.get("scope_id") or record.get("id"))
    existing = _find_record(document, entity, truth_id=truth_id, scope_id=scope_id)
    values = cast(list[dict[str, Any]], document[_ENTITY_LIST[entity]])
    if existing is not None:
        values.pop(existing[0])
    if replacement:
        values.append(record)


def _apply_revert(
    ledger: TruthLedger,
    document: dict[str, Any],
    operation: TruthOperation,
    *,
    owner_authorized: bool,
) -> tuple[str, dict[str, Any] | None, dict[str, Any] | None, TruthEventKind]:
    target_id = _require_id(operation.target_event_id, "target_event_id")
    target = next((event for event in ledger.events if event.id == target_id), None)
    if target is None or target.operation is None:
        raise TruthOperationError("truth revert target is unavailable")
    if target.before is None and target.after is None:
        raise TruthOperationError("truth revert target is not reversible")
    states = tuple(state for state in (target.before, target.after) if state is not None)
    protected = any(_contains_owner_only(state) for state in states)
    if protected and not owner_authorized:
        raise TruthOwnerOnlyConflict("owner confirmation is required")
    if target.after is not None and not _state_matches(document, target.after):
        raise TruthPreviewConflict("truth revert conflicts with newer canonical state")
    if target.after is not None:
        _replace_from_state(document, target.after, replacement=False)
    if target.before is not None:
        _replace_from_state(document, target.before, replacement=True)
    entity = str((target.before or target.after or {})["entity"])
    return entity, target.after, target.before, TruthEventKind.TRUTH_REVERTED


def _contains_owner_only(value: Any) -> bool:
    if isinstance(value, dict):
        return value.get("change_control") == "owner_only" or any(
            _contains_owner_only(item) for item in value.values()
        )
    if isinstance(value, list):
        return any(_contains_owner_only(item) for item in value)
    return False


def _state_matches(document: dict[str, Any], state: dict[str, Any]) -> bool:
    entity = str(state.get("entity", ""))
    record = state.get("record")
    if not isinstance(record, dict):
        return False
    if entity == "scope_bundle":
        expected_scopes = cast(list[dict[str, Any]], record.get("scopes", []))
        scope_ids = {str(item.get("id")) for item in expected_scopes}
        actual_scopes = [
            item
            for item in cast(list[dict[str, Any]], document["scopes"])
            if str(item.get("id")) in scope_ids
        ]
        expected_assignments = cast(list[dict[str, Any]], record.get("assignments", []))
        actual_assignments = [
            item
            for item in cast(list[dict[str, Any]], document["assignments"])
            if str(item.get("scope_id")) in scope_ids
        ]
        return actual_scopes == expected_scopes and actual_assignments == expected_assignments
    if entity == "truth_bundle":
        expected_truth = record.get("truth")
        if not isinstance(expected_truth, dict):
            return False
        truth_id = str(expected_truth.get("id"))
        found = _find_record(document, "truth", truth_id=truth_id, scope_id=None)
        assignments = [
            item
            for item in cast(list[dict[str, Any]], document["assignments"])
            if str(item.get("truth_id")) == truth_id
        ]
        return (
            found is not None
            and found[1] == expected_truth
            and assignments == record.get("assignments", [])
        )
    current_truth_id = cast(str | None, record.get("truth_id") or record.get("id"))
    current_scope_id = cast(str | None, record.get("scope_id") or record.get("id"))
    found = _find_record(document, entity, truth_id=current_truth_id, scope_id=current_scope_id)
    return found is not None and found[1] == record


def _mutate_document(
    ledger: TruthLedger, operation: TruthOperation, *, owner_authorized: bool = False
) -> tuple[dict[str, Any], str, dict[str, Any] | None, dict[str, Any] | None, TruthEventKind]:
    _stable_timestamp(operation.occurred_at)
    payload = _normalized_payload(operation)
    document = ledger.to_dict()
    kind = operation.kind

    if kind in {TruthOperationKind.ASSIGN_TRUE, TruthOperationKind.ASSIGN_FALSE}:
        entity, before, after, event_kind = _assignment_mutation(
            ledger,
            document,
            operation,
            kind is TruthOperationKind.ASSIGN_TRUE,
            owner_authorized=owner_authorized,
        )
    elif kind is TruthOperationKind.UNSET_ASSIGNMENT:
        entity, before, after, event_kind = _assignment_mutation(
            ledger, document, operation, None, owner_authorized=owner_authorized
        )
    elif kind is TruthOperationKind.CREATE_SCOPE:
        scope_id = _require_id(operation.scope_id, "scope_id")
        if _find_record(document, "scope", truth_id=None, scope_id=scope_id):
            raise TruthOperationError("truth scope already exists")
        after = {
            "id": scope_id,
            "kind": str(payload.get("kind", "project")),
            "parent_id": payload.get("parent_id", "global"),
            "title": str(payload.get("title", "Scope")),
            "order": payload.get("order", 0),
            "archived": False,
        }
        if "repository" in payload:
            after["repository"] = copy.deepcopy(payload["repository"])
        if "ref" in payload:
            after["ref"] = payload["ref"]
        cast(list[dict[str, Any]], document["scopes"]).append(after)
        entity, before, event_kind = "scope", None, TruthEventKind.SCOPE_CREATED
    elif kind is TruthOperationKind.CREATE_TRUTH:
        truth_id = _require_id(operation.truth_id, "truth_id")
        if _find_record(document, "truth", truth_id=truth_id, scope_id=None):
            raise TruthOperationError("truth definition already exists")
        after = {
            "id": truth_id,
            "statement": payload.get("statement", ""),
            "context": copy.deepcopy(payload.get("context", [])),
            "domain_path": copy.deepcopy(payload.get("domain_path", ["general"])),
            "order": payload.get("order", 0),
            "default_change_control": payload.get("default_change_control", "editable"),
            "archived": False,
        }
        cast(list[dict[str, Any]], document["truths"]).append(after)
        entity, before, event_kind = "truth", None, TruthEventKind.TRUTH_CREATED
    elif kind in {
        TruthOperationKind.UPDATE_SCOPE,
        TruthOperationKind.ARCHIVE_SCOPE,
        TruthOperationKind.RESCOPE,
    }:
        scope_id = _require_id(operation.scope_id, "scope_id")
        found = _find_record(document, "scope", truth_id=None, scope_id=scope_id)
        if found is None or found[1]["kind"] == TruthScopeKind.GLOBAL.value:
            raise TruthOperationError("truth scope cannot be changed")
        before = copy.deepcopy(found[1])
        descendant_ids = {scope_id}
        changed = True
        while changed:
            changed = False
            for scope in cast(list[dict[str, Any]], document["scopes"]):
                if scope.get("parent_id") in descendant_ids and scope["id"] not in descendant_ids:
                    descendant_ids.add(str(scope["id"]))
                    changed = True
        protected = any(
            item.scope_id in descendant_ids and item.change_control is TruthChangeControl.OWNER_ONLY
            for item in ledger.assignments
        )
        if protected and not owner_authorized:
            raise TruthOwnerOnlyConflict("owner confirmation is required")
        allowed = {"title", "order", "repository", "ref"}
        if kind is TruthOperationKind.RESCOPE:
            allowed = {"parent_id"}
        for key in allowed & payload.keys():
            found[1][key] = copy.deepcopy(payload[key])
        if kind is TruthOperationKind.ARCHIVE_SCOPE:
            scoped_before = [
                copy.deepcopy(scope)
                for scope in cast(list[dict[str, Any]], document["scopes"])
                if str(scope["id"]) in descendant_ids
            ]
            assignments_before = [
                copy.deepcopy(item)
                for item in cast(list[dict[str, Any]], document["assignments"])
                if str(item["scope_id"]) in descendant_ids
            ]
            before = {"scopes": scoped_before, "assignments": assignments_before}
            for scope in cast(list[dict[str, Any]], document["scopes"]):
                if str(scope["id"]) in descendant_ids:
                    scope["archived"] = True
            document["assignments"] = [
                item for item in document["assignments"] if item["scope_id"] not in descendant_ids
            ]
            after = {
                "scopes": [
                    copy.deepcopy(scope)
                    for scope in cast(list[dict[str, Any]], document["scopes"])
                    if str(scope["id"]) in descendant_ids
                ],
                "assignments": [],
            }
            entity = "scope_bundle"
        else:
            after, entity = copy.deepcopy(found[1]), "scope"
        event_kind = _EVENT_KIND[kind]
    elif kind in {
        TruthOperationKind.UPDATE_TRUTH,
        TruthOperationKind.ARCHIVE_TRUTH,
        TruthOperationKind.REORDER,
    }:
        truth_id = _require_id(operation.truth_id, "truth_id")
        found = _find_record(document, "truth", truth_id=truth_id, scope_id=None)
        if found is None:
            raise TruthOperationError("truth definition is unavailable")
        before = copy.deepcopy(found[1])
        protected = any(
            item.truth_id == truth_id and item.change_control is TruthChangeControl.OWNER_ONLY
            for item in ledger.assignments
        )
        if protected and not owner_authorized:
            raise TruthOwnerOnlyConflict("owner confirmation is required")
        allowed = {
            "statement",
            "context",
            "domain_path",
            "order",
            "default_change_control",
        }
        if kind is TruthOperationKind.REORDER:
            allowed = {"order"}
        for key in allowed & payload.keys():
            found[1][key] = copy.deepcopy(payload[key])
        if kind is TruthOperationKind.ARCHIVE_TRUTH:
            assignments_before = [
                copy.deepcopy(item)
                for item in cast(list[dict[str, Any]], document["assignments"])
                if str(item["truth_id"]) == truth_id
            ]
            before = {"truth": before, "assignments": assignments_before}
            found[1]["archived"] = True
            document["assignments"] = [
                item for item in document["assignments"] if item["truth_id"] != truth_id
            ]
            after = {"truth": copy.deepcopy(found[1]), "assignments": []}
            entity = "truth_bundle"
        else:
            after, entity = copy.deepcopy(found[1]), "truth"
        event_kind = _EVENT_KIND[kind]
    elif kind is TruthOperationKind.CHANGE_CONTROL:
        truth_id = _require_id(operation.truth_id, "truth_id")
        scope_id = _require_id(operation.scope_id, "scope_id")
        found = _find_record(document, "assignment", truth_id=truth_id, scope_id=scope_id)
        if found is None:
            raise TruthOperationError("truth assignment is unavailable")
        if (
            found[1]["change_control"] == "owner_only"
            or payload.get("change_control") == "owner_only"
        ) and not owner_authorized:
            raise TruthOwnerOnlyConflict("owner confirmation is required")
        before = copy.deepcopy(found[1])
        found[1]["change_control"] = payload.get("change_control", "editable")
        found[1]["established_revision"] = ledger.revision + 1
        after, entity, event_kind = (
            copy.deepcopy(found[1]),
            "assignment",
            TruthEventKind.CHANGE_CONTROL_CHANGED,
        )
    elif kind is TruthOperationKind.REAFFIRM:
        truth_id = _require_id(operation.truth_id, "truth_id")
        scope_id = _require_id(operation.scope_id, "scope_id")
        found = _find_record(document, "assignment", truth_id=truth_id, scope_id=scope_id)
        if found is None:
            raise TruthOperationError("truth assignment is unavailable")
        if found[1]["change_control"] == "owner_only" and not owner_authorized:
            raise TruthOwnerOnlyConflict("owner confirmation is required")
        before = copy.deepcopy(found[1])
        found[1]["established_revision"] = ledger.revision + 1
        after, entity, event_kind = (
            copy.deepcopy(found[1]),
            "assignment",
            TruthEventKind.TRUTH_REAFFIRMED,
        )
    elif kind is TruthOperationKind.REVERT:
        entity, before, after, event_kind = _apply_revert(
            ledger, document, operation, owner_authorized=owner_authorized
        )
    else:
        raise TruthOperationError("truth operation kind is unsupported")

    document["revision"] = ledger.revision + 1
    document["updated_at"] = operation.occurred_at
    event = TruthEvent(
        id=f"event.{operation.operation_id}",
        kind=event_kind,
        revision=ledger.revision + 1,
        occurred_at=operation.occurred_at,
        truth_id=operation.truth_id,
        scope_id=operation.scope_id,
        operation=TruthProposalOperation(operation.kind.value),
        before=_entity_state(entity, before),
        after=_entity_state(entity, after),
        reason="",
        metadata={"operation_id": operation.operation_id},
    )
    event = replace(event, content_hash=compute_truth_event_hash(event))
    cast(list[dict[str, Any]], document["events"]).append(event.to_dict())
    return document, entity, before, after, event_kind


def _fingerprint(
    ledger: TruthLedger,
    operation: TruthOperation,
    candidate: TruthLedger,
    relevant_state: dict[str, Any] | None,
) -> str:
    document = {
        "ledger_id": ledger.id,
        "ledger_revision": ledger.revision,
        "operation": operation.to_dict(),
        "candidate": candidate.to_dict(),
        "relevant_state": copy.deepcopy(relevant_state or {}),
    }
    encoded = json.dumps(
        document, separators=(",", ":"), sort_keys=True, ensure_ascii=False, allow_nan=False
    ).encode("utf-8")
    return "sha256:" + hashlib.sha256(encoded).hexdigest().upper()


def _effective_ids(ledger: TruthLedger) -> set[tuple[str, str]]:
    result: set[tuple[str, str]] = set()
    for scope in ledger.scopes:
        if scope.archived:
            continue
        resolution = resolve_truths(ledger, scope.id)
        result.update((scope.id, item.truth_id) for item in resolution.effective_true_truths)
    return result


def preview_truth_operation(
    ledger: TruthLedger,
    operation: TruthOperation,
    *,
    relevant_state: dict[str, Any] | None = None,
    owner_authorized: bool = False,
) -> TruthMutationPreview:
    before_effective = _effective_ids(ledger)
    document, entity, before, after, event_kind = _mutate_document(
        ledger, operation, owner_authorized=owner_authorized
    )
    del event_kind
    candidate = parse_truth_ledger(document)
    after_effective = _effective_ids(candidate)
    additions = tuple(
        sorted(f"{scope}:{truth}" for scope, truth in after_effective - before_effective)
    )
    removals = tuple(
        sorted(f"{scope}:{truth}" for scope, truth in before_effective - after_effective)
    )
    scope_ids = tuple(sorted({value for value in (operation.scope_id,) if value is not None}))
    truth_ids = tuple(sorted({value for value in (operation.truth_id,) if value is not None}))
    assignment_changes: tuple[str, ...] = ()
    if entity == "assignment":
        assignment_changes = (
            "reaffirmed" if before == after else "unset" if after is None else "set",
        )
    projection_scopes = tuple(
        sorted(
            scope.id
            for scope in candidate.scopes
            if not scope.archived and scope.kind != TruthScopeKind.GLOBAL
        )
    )
    return TruthMutationPreview(
        ledger_id=ledger.id,
        expected_revision=ledger.revision,
        candidate_revision=candidate.revision,
        fingerprint=_fingerprint(ledger, operation, candidate, relevant_state),
        operation=operation,
        candidate=candidate,
        affected_scope_ids=scope_ids,
        affected_truth_ids=truth_ids,
        active_assignment_changes=assignment_changes,
        effective_context_additions=additions,
        effective_context_removals=removals,
        blocked_owner_only_changes=(),
        requires_owner_authorization=owner_authorized,
        projection_scope_ids=projection_scopes,
        backup_recommended=operation.kind
        in {
            TruthOperationKind.ARCHIVE_SCOPE,
            TruthOperationKind.ARCHIVE_TRUTH,
            TruthOperationKind.REVERT,
        },
        reversible=before is not None or after is not None,
        warnings=("canonical commit precedes derived projection refresh",),
    )


def apply_truth_operation(
    store: TruthLedgerStore,
    operation: TruthOperation,
    *,
    expected_revision: int,
    fingerprint: str,
    relevant_state: dict[str, Any] | None = None,
    owner_authorized: bool = False,
) -> TruthApplyResult:
    current = store.load()
    if current.revision != expected_revision:
        raise TruthPreviewConflict("truth operation preview is stale")
    preview = preview_truth_operation(
        current,
        operation,
        relevant_state=relevant_state,
        owner_authorized=owner_authorized,
    )
    if preview.fingerprint != fingerprint:
        raise TruthPreviewConflict("truth operation fingerprint does not match")
    committed = store.commit(preview.candidate, expected_revision=expected_revision)
    return TruthApplyResult(ledger=committed, preview=preview)


def parse_truth_operation(raw: dict[str, Any]) -> TruthOperation:
    allowed = {
        "kind",
        "operation_id",
        "truth_id",
        "scope_id",
        "target_event_id",
        "payload",
    }
    if set(raw) - allowed:
        raise TruthOperationError("truth operation contains unsupported fields")
    try:
        operation = TruthOperation(
            kind=TruthOperationKind(str(raw["kind"])),
            operation_id=str(raw["operation_id"]),
            occurred_at="1970-01-01T00:00:00Z",
            truth_id=str(raw["truth_id"]) if raw.get("truth_id") is not None else None,
            scope_id=str(raw["scope_id"]) if raw.get("scope_id") is not None else None,
            target_event_id=(
                str(raw["target_event_id"]) if raw.get("target_event_id") is not None else None
            ),
            payload=(
                copy.deepcopy(raw["payload"]) if isinstance(raw.get("payload"), dict) else None
            ),
        )
    except (KeyError, ValueError, TypeError) as exc:
        raise TruthOperationError("truth operation is invalid") from exc
    _normalized_payload(operation)
    return operation
