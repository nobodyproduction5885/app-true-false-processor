from __future__ import annotations

import copy
import hashlib
import json
import math
from collections.abc import Iterable
from datetime import datetime
from importlib.resources import files
from typing import Any, Protocol, cast

from jsonschema import Draft202012Validator, FormatChecker
from jsonschema.exceptions import ValidationError

from .schema import SchemaError
from .truth_models import (
    RepositoryIdentity,
    TruthAssignment,
    TruthChangeControl,
    TruthDefinition,
    TruthEvent,
    TruthEventKind,
    TruthExternalProposalContext,
    TruthLedger,
    TruthProposal,
    TruthProposalOperation,
    TruthProposalOrigin,
    TruthProposalPlan,
    TruthProposalPlanStep,
    TruthProposalStatus,
    TruthScope,
    TruthScopeKind,
)

TRUTH_LEDGER_SCHEMA_VERSION = "1.0"
TRUTH_EFFECTIVE_PROJECTION_SCHEMA = "nobodyworld.truth/effective-v1"
MAX_TRUTH_DOCUMENT_BYTES = 16 * 1024 * 1024
MAX_EVENT_STATE_BYTES = 64 * 1024
_PRIVATE_KEYS = {
    "path",
    "local_path",
    "repository_path",
    "directory",
    "credential",
    "credentials",
    "password",
    "token",
    "secret",
    "remote",
    "remote_url",
}


class _DocumentValidator(Protocol):
    def iter_errors(self, instance: Any) -> Iterable[ValidationError]: ...


def _load_schema(resource_name: str) -> dict[str, Any]:
    resource = files("true_false_processor.schemas").joinpath(resource_name)
    raw = json.loads(resource.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise RuntimeError(f"packaged schema {resource_name} must contain a JSON object")
    schema = cast(dict[str, Any], raw)
    Draft202012Validator.check_schema(schema)
    return schema


_TRUTH_LEDGER_SCHEMA = _load_schema("truth-ledger-v1.schema.json")
_TRUTH_PROJECTION_SCHEMA = _load_schema("truth-projection-v1.schema.json")
_FORMAT_CHECKER = FormatChecker()
_TRUTH_LEDGER_VALIDATOR = Draft202012Validator(
    _TRUTH_LEDGER_SCHEMA,
    format_checker=_FORMAT_CHECKER,
)
_TRUTH_PROJECTION_VALIDATOR = Draft202012Validator(
    _TRUTH_PROJECTION_SCHEMA,
    format_checker=_FORMAT_CHECKER,
)


def load_truth_ledger_schema() -> dict[str, Any]:
    return copy.deepcopy(_TRUTH_LEDGER_SCHEMA)


def load_truth_projection_schema() -> dict[str, Any]:
    return copy.deepcopy(_TRUTH_PROJECTION_SCHEMA)


def _error_key(error: ValidationError) -> tuple[str, ...]:
    return tuple(str(part) for part in error.absolute_path)


def _safe_path(error: ValidationError, root: str) -> str:
    """Render schema-owned fields and bounded indexes, never arbitrary map keys."""
    path = root
    schema_path = tuple(error.absolute_schema_path)
    for index, part in enumerate(schema_path):
        if isinstance(part, int):
            continue
        if index and schema_path[index - 1] == "properties" and isinstance(part, str):
            path += f".{part}"
    indexes = [part for part in error.absolute_path if isinstance(part, int)]
    for part in indexes[:3]:
        path += f"[{min(part, 999999)}]"
    return path


def _safe_message(error: ValidationError) -> str:
    validator = error.validator
    if validator == "required":
        return "is missing a required property"
    if validator == "additionalProperties":
        return "contains unsupported properties"
    if validator == "type":
        return "has an unsupported value type"
    if validator == "enum":
        return "must be one of the allowed values"
    if validator == "const":
        return "must match the required constant"
    if validator == "pattern":
        return "must match the required identifier format"
    if validator == "format":
        return "must use the required format"
    if validator == "uniqueItems":
        return "must not contain duplicate items"
    if validator in {"minItems", "minLength", "minProperties", "minimum"}:
        return "is below the allowed minimum"
    if validator in {"maxItems", "maxLength", "maxProperties", "maximum"}:
        return "is above the allowed maximum"
    if validator in {"anyOf", "oneOf", "allOf", "not"}:
        return "does not match the required schema"
    return "does not satisfy the required schema constraint"


def _validate(document: Any, validator: _DocumentValidator, *, root: str) -> None:
    errors = sorted(validator.iter_errors(document), key=_error_key)
    if errors:
        error = errors[0]
        raise SchemaError(f"{_safe_path(error, root)}: {_safe_message(error)}")


def validate_truth_ledger_document(document: Any) -> None:
    _validate(document, _TRUTH_LEDGER_VALIDATOR, root="truth_ledger")


def validate_truth_projection_document(document: Any) -> None:
    _validate(document, _TRUTH_PROJECTION_VALIDATOR, root="truth_projection")


def _unique_ids(values: Iterable[str], *, label: str) -> None:
    seen: set[str] = set()
    for value in values:
        if value in seen:
            raise SchemaError(f"truth_ledger contains duplicate {label} id")
        seen.add(value)


def _parse_timestamp(value: str, *, label: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise SchemaError(f"truth_ledger.{label} must be a valid timestamp") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise SchemaError(f"truth_ledger.{label} must include a timezone")
    return parsed


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise SchemaError("truth JSON contains a duplicate object property")
        result[key] = value
    return result


def _reject_non_finite(_value: str) -> Any:
    raise SchemaError("truth JSON contains a non-finite number")


def parse_truth_json_object(content: str | bytes, *, label: str) -> dict[str, Any]:
    raw_bytes = content.encode("utf-8") if isinstance(content, str) else content
    if len(raw_bytes) > MAX_TRUTH_DOCUMENT_BYTES:
        raise SchemaError(f"{label} is outside the supported size limit")
    try:
        text = raw_bytes.decode("utf-8", errors="strict")
    except UnicodeDecodeError as exc:
        raise SchemaError(f"{label} must use strict UTF-8") from exc
    try:
        raw = json.loads(
            text,
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_non_finite,
        )
    except SchemaError:
        raise
    except (json.JSONDecodeError, RecursionError) as exc:
        raise SchemaError(f"{label} must contain valid JSON") from exc
    if not isinstance(raw, dict):
        raise SchemaError(f"{label} must contain a JSON object")
    return cast(dict[str, Any], raw)


def _validate_finite(value: Any) -> None:
    if isinstance(value, float) and not math.isfinite(value):
        raise SchemaError("truth_ledger contains a non-finite number")
    if isinstance(value, dict):
        for item in value.values():
            _validate_finite(item)
    elif isinstance(value, list):
        for item in value:
            _validate_finite(item)


def _event_hash_payload(event: TruthEvent) -> dict[str, Any]:
    document = event.to_dict()
    document.pop("content_hash", None)
    return document


def compute_truth_event_hash(event: TruthEvent) -> str:
    payload = json.dumps(
        _event_hash_payload(event), separators=(",", ":"), sort_keys=True, ensure_ascii=False
    ).encode("utf-8")
    return "sha256:" + hashlib.sha256(payload).hexdigest().upper()


def _validate_event_state(state: dict[str, Any] | None) -> None:
    if state is None:
        return
    encoded = json.dumps(state, separators=(",", ":"), sort_keys=True).encode("utf-8")
    if len(encoded) > MAX_EVENT_STATE_BYTES:
        raise SchemaError("truth_ledger event inverse state is outside the supported size limit")
    record = state.get("record")
    if not isinstance(record, dict):
        raise SchemaError("truth_ledger event inverse state is invalid")
    _validate_private_state(record)


def _validate_private_state(value: Any) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            if str(key).casefold() in _PRIVATE_KEYS:
                raise SchemaError("truth_ledger event inverse state contains a private field")
            _validate_private_state(item)
    elif isinstance(value, list):
        for item in value:
            _validate_private_state(item)


def _parse_repository(raw: dict[str, Any] | None) -> RepositoryIdentity | None:
    if raw is None:
        return None
    repository_id = raw.get("repository_id")
    return RepositoryIdentity(
        provider=str(raw["provider"]),
        full_name=str(raw["full_name"]),
        repository_id=(cast(str | int, repository_id) if repository_id is not None else None),
        hostname=str(raw["hostname"]) if raw.get("hostname") is not None else None,
    )


def _parse_scope(raw: dict[str, Any]) -> TruthScope:
    return TruthScope(
        id=str(raw["id"]),
        kind=TruthScopeKind(str(raw["kind"])),
        parent_id=str(raw["parent_id"]) if raw["parent_id"] is not None else None,
        title=str(raw["title"]),
        order=int(raw["order"]),
        archived=bool(raw["archived"]),
        repository=_parse_repository(cast(dict[str, Any] | None, raw.get("repository"))),
        ref=str(raw["ref"]) if raw.get("ref") is not None else None,
    )


def _parse_truth(raw: dict[str, Any]) -> TruthDefinition:
    return TruthDefinition(
        id=str(raw["id"]),
        statement=str(raw["statement"]),
        context=tuple(str(item) for item in raw["context"]),
        domain_path=tuple(str(item) for item in raw["domain_path"]),
        order=int(raw["order"]),
        default_change_control=TruthChangeControl(str(raw["default_change_control"])),
        archived=bool(raw["archived"]),
    )


def _parse_assignment(raw: dict[str, Any]) -> TruthAssignment:
    return TruthAssignment(
        truth_id=str(raw["truth_id"]),
        scope_id=str(raw["scope_id"]),
        value=cast(bool, raw["value"]),
        change_control=TruthChangeControl(str(raw["change_control"])),
        established_revision=int(raw["established_revision"]),
        reason=str(raw["reason"]),
    )


def _parse_proposal(raw: dict[str, Any]) -> TruthProposal:
    plan_raw = cast(dict[str, Any], raw["plan"])
    steps = tuple(
        TruthProposalPlanStep(
            operation=TruthProposalOperation(str(step["operation"])),
            truth_id=str(step["truth_id"]) if step["truth_id"] is not None else None,
            scope_id=str(step["scope_id"]) if step["scope_id"] is not None else None,
            payload=copy.deepcopy(cast(dict[str, Any], step["payload"])),
            before=(copy.deepcopy(step["before"]) if step["before"] is not None else None),
            after=(copy.deepcopy(step["after"]) if step["after"] is not None else None),
        )
        for step in cast(list[dict[str, Any]], plan_raw["steps"])
    )
    external_raw = cast(dict[str, Any] | None, raw.get("external_context"))
    external_context = None
    if external_raw is not None:
        repository = _parse_repository(cast(dict[str, Any], external_raw["repository"]))
        if repository is None:
            raise SchemaError("truth_ledger external proposal repository is invalid")
        external_context = TruthExternalProposalContext(
            binding_id=str(external_raw["binding_id"]),
            project_scope_id=str(external_raw["project_scope_id"]),
            target_scope_id=str(external_raw["target_scope_id"]),
            repository=repository,
            branch_ref=(
                str(external_raw["branch_ref"]) if external_raw["branch_ref"] is not None else None
            ),
            detached_commit=(
                str(external_raw["detached_commit"])
                if external_raw["detached_commit"] is not None
                else None
            ),
            observed_file_sha256=str(external_raw["observed_file_sha256"]),
            base_file_sha256=str(external_raw["base_file_sha256"]),
            base_projection_hash=str(external_raw["base_projection_hash"]),
            diff_fingerprint=str(external_raw["diff_fingerprint"]),
            repository_stable_id=(
                str(external_raw["repository_stable_id"])
                if external_raw.get("repository_stable_id") is not None
                else None
            ),
        )
    return TruthProposal(
        id=str(raw["id"]),
        operation=TruthProposalOperation(str(raw["operation"])),
        truth_id=str(raw["truth_id"]) if raw["truth_id"] is not None else None,
        scope_id=str(raw["scope_id"]) if raw["scope_id"] is not None else None,
        base_revision=int(raw["base_revision"]),
        projection_hash=str(raw["projection_hash"]),
        before=(dict(raw["before"]) if raw["before"] is not None else None),
        after=(dict(raw["after"]) if raw["after"] is not None else None),
        origin=TruthProposalOrigin(str(raw["origin"])),
        created_at=str(raw["created_at"]),
        status=TruthProposalStatus(str(raw["status"])),
        plan=TruthProposalPlan(
            steps=steps,
            withdrawal_choices=tuple(str(item) for item in plan_raw["withdrawal_choices"]),
        ),
        external_context=external_context,
        reason=str(raw["reason"]),
    )


def _parse_event(raw: dict[str, Any]) -> TruthEvent:
    metadata = cast(dict[str, str | int | float | bool | None], raw["metadata"])
    return TruthEvent(
        id=str(raw["id"]),
        kind=TruthEventKind(str(raw["kind"])),
        revision=int(raw["revision"]),
        occurred_at=str(raw["occurred_at"]),
        truth_id=str(raw["truth_id"]) if raw["truth_id"] is not None else None,
        scope_id=str(raw["scope_id"]) if raw["scope_id"] is not None else None,
        proposal_id=(str(raw["proposal_id"]) if raw["proposal_id"] is not None else None),
        operation=(
            TruthProposalOperation(str(raw["operation"])) if raw["operation"] is not None else None
        ),
        before=(copy.deepcopy(raw["before"]) if raw["before"] is not None else None),
        after=(copy.deepcopy(raw["after"]) if raw["after"] is not None else None),
        content_hash=str(raw["content_hash"]),
        reason=str(raw["reason"]),
        metadata=dict(metadata),
    )


def _validate_scope_graph(scopes: tuple[TruthScope, ...]) -> None:
    scope_by_id = {scope.id: scope for scope in scopes}
    global_scopes = [scope for scope in scopes if scope.kind is TruthScopeKind.GLOBAL]
    if len(global_scopes) != 1:
        raise SchemaError("truth_ledger must contain exactly one global scope")
    global_scope = global_scopes[0]
    if global_scope.parent_id is not None:
        raise SchemaError("truth_ledger global scope must not have a parent")
    if global_scope.repository is not None or global_scope.ref is not None:
        raise SchemaError("truth_ledger global scope cannot contain repository or ref metadata")

    expected_parent = {
        TruthScopeKind.PROJECT: TruthScopeKind.GLOBAL,
        TruthScopeKind.BRANCH: TruthScopeKind.PROJECT,
    }
    for scope in scopes:
        if scope.kind is TruthScopeKind.GLOBAL:
            continue
        if scope.parent_id is None or scope.parent_id not in scope_by_id:
            raise SchemaError("truth_ledger scope references an unknown parent")
        parent = scope_by_id[scope.parent_id]
        if parent.kind is not expected_parent[scope.kind]:
            raise SchemaError("truth_ledger scope has an illegal parent kind")
        if parent.archived and not scope.archived:
            raise SchemaError("truth_ledger active scope cannot descend from an archived scope")
        if scope.kind is TruthScopeKind.PROJECT and scope.ref is not None:
            raise SchemaError("truth_ledger project scope cannot contain a branch ref")
        if scope.kind is TruthScopeKind.BRANCH and scope.repository is not None:
            raise SchemaError("truth_ledger branch scope cannot contain repository metadata")

        visited: set[str] = set()
        current = scope
        while current.parent_id is not None:
            if current.id in visited:
                raise SchemaError("truth_ledger scope hierarchy contains a cycle")
            visited.add(current.id)
            current = scope_by_id[current.parent_id]
        if current.id != global_scope.id:
            raise SchemaError("truth_ledger scope is unreachable from the global root")


def _validate_semantics(ledger: TruthLedger) -> None:
    _unique_ids((item.id for item in ledger.scopes), label="scope")
    _unique_ids((item.id for item in ledger.truths), label="truth")
    _unique_ids((item.id for item in ledger.proposals), label="proposal")
    _unique_ids((item.id for item in ledger.events), label="event")
    _validate_scope_graph(ledger.scopes)

    scope_by_id = {scope.id: scope for scope in ledger.scopes}
    truth_by_id = {truth.id: truth for truth in ledger.truths}
    proposal_by_id = {proposal.id: proposal for proposal in ledger.proposals}

    assignment_keys: set[tuple[str, str]] = set()
    for assignment in ledger.assignments:
        key = assignment.truth_id, assignment.scope_id
        if key in assignment_keys:
            raise SchemaError("truth_ledger contains duplicate active truth assignment")
        assignment_keys.add(key)
        truth = truth_by_id.get(assignment.truth_id)
        scope = scope_by_id.get(assignment.scope_id)
        if truth is None or scope is None:
            raise SchemaError("truth_ledger assignment references an unknown truth or scope")
        if truth.archived or scope.archived:
            raise SchemaError("truth_ledger active assignment targets archived content")
        if assignment.established_revision > ledger.revision:
            raise SchemaError("truth_ledger assignment references a future revision")

    for proposal in ledger.proposals:
        if proposal.base_revision > ledger.revision:
            raise SchemaError("truth_ledger proposal references a future revision")
        if proposal.before is None and proposal.after is None:
            raise SchemaError("truth_ledger proposal must retain before or after content")
        if (
            proposal.truth_id is not None
            and proposal.operation is not TruthProposalOperation.CREATE_TRUTH
            and proposal.truth_id not in truth_by_id
        ):
            raise SchemaError("truth_ledger proposal references an unknown truth")
        if (
            proposal.scope_id is not None
            and proposal.operation is not TruthProposalOperation.CREATE_SCOPE
            and proposal.scope_id not in scope_by_id
        ):
            raise SchemaError("truth_ledger proposal references an unknown scope")
        plan_truth_ids = set(truth_by_id) | {
            str(step.truth_id)
            for step in proposal.plan.steps
            if step.operation is TruthProposalOperation.CREATE_TRUTH and step.truth_id is not None
        }
        plan_scope_ids = set(scope_by_id) | {
            str(step.scope_id)
            for step in proposal.plan.steps
            if step.operation is TruthProposalOperation.CREATE_SCOPE and step.scope_id is not None
        }
        for step in proposal.plan.steps:
            if (
                step.truth_id is not None
                and step.operation is not TruthProposalOperation.CREATE_TRUTH
                and step.truth_id not in plan_truth_ids
            ):
                raise SchemaError("truth_ledger proposal plan references an unknown truth")
            if (
                step.scope_id is not None
                and step.operation is not TruthProposalOperation.CREATE_SCOPE
                and step.scope_id not in plan_scope_ids
            ):
                raise SchemaError("truth_ledger proposal plan references an unknown scope")

    previous_revision = 0
    previous_time: datetime | None = None
    for event in ledger.events:
        occurred_at = _parse_timestamp(event.occurred_at, label="events.occurred_at")
        if event.revision < previous_revision:
            raise SchemaError("truth_ledger events must be revision ordered")
        if previous_time is not None and occurred_at < previous_time:
            raise SchemaError("truth_ledger events must be chronological")
        if event.revision > ledger.revision:
            raise SchemaError("truth_ledger event references a future revision")
        # Event IDs remain attributable after a later exact revert removes a
        # created entity. They are stable references, not live foreign keys.
        if event.proposal_id is not None and event.proposal_id not in proposal_by_id:
            raise SchemaError("truth_ledger event references an unknown proposal")
        _validate_event_state(event.before)
        _validate_event_state(event.after)
        if event.content_hash != compute_truth_event_hash(event):
            raise SchemaError("truth_ledger event content hash does not match canonical content")
        previous_revision = event.revision
        previous_time = occurred_at

    created_at = _parse_timestamp(ledger.created_at, label="created_at")
    updated_at = _parse_timestamp(ledger.updated_at, label="updated_at")
    if updated_at < created_at:
        raise SchemaError("truth_ledger updated_at cannot precede created_at")


def parse_truth_ledger(raw: dict[str, Any]) -> TruthLedger:
    _validate_finite(raw)
    validate_truth_ledger_document(raw)
    ledger = TruthLedger(
        schema_version=str(raw["schema_version"]),
        id=str(raw["ledger_id"]),
        revision=int(raw["revision"]),
        created_at=str(raw["created_at"]),
        updated_at=str(raw["updated_at"]),
        scopes=tuple(_parse_scope(cast(dict[str, Any], item)) for item in raw["scopes"]),
        truths=tuple(_parse_truth(cast(dict[str, Any], item)) for item in raw["truths"]),
        assignments=tuple(
            _parse_assignment(cast(dict[str, Any], item)) for item in raw["assignments"]
        ),
        proposals=tuple(_parse_proposal(cast(dict[str, Any], item)) for item in raw["proposals"]),
        events=tuple(_parse_event(cast(dict[str, Any], item)) for item in raw["events"]),
    )
    _validate_semantics(ledger)
    return ledger


def parse_truth_ledger_json(content: str | bytes) -> TruthLedger:
    return parse_truth_ledger(parse_truth_json_object(content, label="truth ledger"))
