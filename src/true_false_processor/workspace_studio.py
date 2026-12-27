from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import TYPE_CHECKING, Any, Final

from .workspace_diagnostics import audit_workspace
from .workspace_follow_through import WorkspaceFollowThrough
from .workspace_lifecycle import (
    InstalledPackImpact,
    collect_definition_impact,
    collect_installed_pack_impact,
    collect_relevant_snapshot_bindings,
)
from .workspace_models import (
    AttributeClass,
    AttributeContribution,
    AttributeDefinition,
    ContributionRole,
    MeaningWorkspace,
    NodeKind,
    SubjectScope,
    TemporalClass,
    WorkspaceNode,
    WorkspaceQuestion,
    WorkspaceResponses,
)
from .workspace_studio_ids import next_available_studio_id, validate_studio_id
from .workspace_validation import (
    parse_workspace,
    required_scope_for_node,
    scope_for_attribute_class,
)

if TYPE_CHECKING:
    from .workspace_snapshots import WorkspaceSnapshot

STUDIO_OPERATION_VERSION: Final = "1.0"
STUDIO_AUDIT_VERSION: Final = "1.0"
_STRUCTURED_ID: Final = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


class StudioOperationKind(StrEnum):
    CREATE_NODE = "create_node"
    CREATE_MEASURE = "create_measure"
    CREATE_QUESTION = "create_question"
    BULK_QUESTIONS_MOVE = "bulk_questions_move"
    BULK_QUESTIONS_ACTIVE = "bulk_questions_active"
    BULK_QUESTIONS_TAGS = "bulk_questions_tags"
    DUPLICATE_QUESTIONS = "duplicate_questions"


class StudioSeverity(StrEnum):
    ERROR = "error"
    WARNING = "warning"
    INFO = "info"


class StudioConflictError(ValueError):
    """A stale Studio revision or preview binding that maps to HTTP conflict."""


class StudioValidationError(ValueError):
    """A domain rejection with one bounded browser-safe diagnostic."""

    def __init__(
        self,
        *,
        code: str,
        field: str,
        message: str,
        internal_message: str | None = None,
    ) -> None:
        super().__init__(internal_message or message)
        self.code = code
        self.field = field
        self.message = message

    def to_dict(self) -> dict[str, str]:
        return {
            "error": "Studio request is invalid.",
            "code": self.code,
            "field": self.field,
            "message": self.message,
            "classification": "blocker",
        }


@dataclass(frozen=True)
class StudioOperation:
    kind: StudioOperationKind
    target_ids: tuple[str, ...]
    payload: dict[str, Any]
    options: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "operation_version": STUDIO_OPERATION_VERSION,
            "kind": self.kind.value,
            "target_ids": list(self.target_ids),
            "payload": json.loads(json.dumps(self.payload)),
            "options": json.loads(json.dumps(self.options)),
        }

    def to_preview_dict(self) -> dict[str, Any]:
        """Return the operation shape without echoing author-supplied content."""

        document = {
            "operation_version": STUDIO_OPERATION_VERSION,
            "kind": self.kind.value,
            "target_ids": list(self.target_ids),
            "payload_keys": sorted(self.payload),
            "option_keys": sorted(self.options),
        }
        id_mode = self.options.get("id_mode")
        if id_mode in {"automatic", "manual"}:
            document["id_mode"] = id_mode
        return document


@dataclass(frozen=True)
class StudioDiagnostic:
    severity: StudioSeverity
    code: str
    subject_type: str
    subject_id: str
    message: str
    related_ids: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "severity": self.severity.value,
            "code": self.code,
            "subject_type": self.subject_type,
            "subject_id": self.subject_id,
            "related_ids": list(self.related_ids),
            "message": self.message,
        }


@dataclass(frozen=True)
class StudioAuditReport:
    workspace_id: str
    workspace_revision: int
    diagnostics: tuple[StudioDiagnostic, ...]

    @property
    def status(self) -> str:
        if any(item.severity is StudioSeverity.ERROR for item in self.diagnostics):
            return "errors"
        if any(item.severity is StudioSeverity.WARNING for item in self.diagnostics):
            return "warnings"
        return "clean"

    def to_dict(self) -> dict[str, Any]:
        return {
            "audit_version": STUDIO_AUDIT_VERSION,
            "status": self.status,
            "workspace_id": self.workspace_id,
            "workspace_revision": self.workspace_revision,
            "diagnostic_count": len(self.diagnostics),
            "diagnostics": [item.to_dict() for item in self.diagnostics],
            "psychometric_validation": False,
            "scientific_validity": False,
            "population_norms": False,
        }


StudioInstalledPackImpact = InstalledPackImpact


@dataclass(frozen=True)
class StudioPreview:
    workspace_id: str
    workspace_revision: int
    responses_revision: int
    operation: StudioOperation
    created_node_ids: tuple[str, ...]
    created_measure_ids: tuple[str, ...]
    created_question_ids: tuple[str, ...]
    affected_node_ids: tuple[str, ...]
    affected_measure_ids: tuple[str, ...]
    affected_question_ids: tuple[str, ...]
    diagnostics: tuple[StudioDiagnostic, ...]
    fingerprint: str
    id_mode: str | None = None
    hypothetical: bool = True
    current_answered_question_ids: tuple[str, ...] = ()
    historical_event_count: int = 0
    historical_session_count: int = 0
    affected_scorecard_node_ids: tuple[str, ...] = ()
    affected_review_question_ids: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    backup_recommended: bool = False
    reversible_by_restore: bool = False
    follow_through_revision: int | None = None
    affected_follow_through_record_ids: tuple[str, ...] = ()
    affected_follow_through_event_count: int = 0
    linked_baseline_snapshot_ids: tuple[str, ...] = ()
    linked_follow_up_snapshot_ids: tuple[str, ...] = ()
    affected_snapshot_ids: tuple[str, ...] = ()
    snapshot_inventory_fingerprint: str = ""
    affected_review_queues: tuple[str, ...] = ()
    installed_pack_impacts: tuple[StudioInstalledPackImpact, ...] = ()
    changed_definition_ids: tuple[str, ...] = ()
    structural_warning_codes: tuple[str, ...] = ()
    structural_blocker_codes: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        operation_document = self.operation.to_preview_dict()
        if self.id_mode in {"automatic", "manual"}:
            operation_document["id_mode"] = self.id_mode
        return {
            "studio_preview_version": "1.0",
            "workspace_id": self.workspace_id,
            "workspace_revision": self.workspace_revision,
            "responses_revision": self.responses_revision,
            "operation": operation_document,
            "created_node_ids": list(self.created_node_ids),
            "created_measure_ids": list(self.created_measure_ids),
            "created_question_ids": list(self.created_question_ids),
            "affected_node_ids": list(self.affected_node_ids),
            "affected_measure_ids": list(self.affected_measure_ids),
            "affected_question_ids": list(self.affected_question_ids),
            "current_answered_question_ids": list(self.current_answered_question_ids),
            "historical_event_count": self.historical_event_count,
            "answer_event_count": self.historical_event_count,
            "historical_session_count": self.historical_session_count,
            "review_session_count": self.historical_session_count,
            "affected_scorecard_node_ids": list(self.affected_scorecard_node_ids),
            "affected_scorecard_scope_ids": list(self.affected_scorecard_node_ids),
            "affected_review_question_ids": list(self.affected_review_question_ids),
            "affected_review_queues": list(self.affected_review_queues),
            "follow_through_revision": self.follow_through_revision,
            "affected_follow_through_record_ids": list(self.affected_follow_through_record_ids),
            "affected_follow_through_event_count": self.affected_follow_through_event_count,
            "linked_baseline_snapshot_ids": list(self.linked_baseline_snapshot_ids),
            "linked_follow_up_snapshot_ids": list(self.linked_follow_up_snapshot_ids),
            "affected_snapshot_ids": list(self.affected_snapshot_ids),
            "snapshot_inventory_fingerprint": self.snapshot_inventory_fingerprint,
            "affected_installed_pack_installation_ids": [
                item.installation_id for item in self.installed_pack_impacts
            ],
            "affected_installed_pack_ids": [item.pack_id for item in self.installed_pack_impacts],
            "installed_pack_impacts": [item.to_dict() for item in self.installed_pack_impacts],
            "changed_definition_ids": list(self.changed_definition_ids),
            "warnings": list(self.warnings),
            "structural_warning_codes": list(self.structural_warning_codes),
            "structural_blocker_codes": list(self.structural_blocker_codes),
            "backup_recommended": self.backup_recommended,
            "reversible_by_restore": self.reversible_by_restore,
            "diagnostics": [item.to_dict() for item in self.diagnostics],
            "fingerprint": self.fingerprint,
            "hypothetical": self.hypothetical,
        }


@dataclass(frozen=True)
class StudioApplyResult:
    workspace: MeaningWorkspace
    preview: StudioPreview

    def to_dict(self) -> dict[str, Any]:
        return {
            "workspace_revision": self.workspace.revision,
            "preview": self.preview.to_dict(),
        }


def _canonical_json(value: Any) -> str:
    return json.dumps(value, separators=(",", ":"), sort_keys=True, ensure_ascii=False)


def _normalized_strings(values: Any, *, label: str) -> tuple[str, ...]:
    if not isinstance(values, list):
        raise ValueError(f"{label} must be an array")
    if any(not isinstance(item, str) for item in values):
        raise ValueError(f"{label} must contain only strings")
    normalized = tuple(item.strip() for item in values)
    if any(not item for item in normalized):
        raise ValueError(f"{label} must not contain blank values")
    return tuple(dict.fromkeys(normalized))


def _non_empty(value: Any, *, label: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{label} must be a non-empty string")
    rendered = value.strip()
    if not rendered:
        raise ValueError(f"{label} must be a non-empty string")
    return rendered


def _optional_text(payload: dict[str, Any], key: str, *, label: str) -> str:
    value = payload.get(key, "")
    if not isinstance(value, str):
        raise ValueError(f"{label} must be a string")
    return value.strip()


def _structured_id(value: Any, *, label: str) -> str:
    rendered = _non_empty(value, label=label)
    if not _STRUCTURED_ID.fullmatch(rendered):
        raise ValueError(f"{label} must be a path-free structured identifier")
    return rendered


def _enum_value(value: Any, enum_type: type[StrEnum], *, label: str) -> StrEnum:
    if not isinstance(value, str):
        raise ValueError(f"{label} must be a string")
    try:
        return enum_type(value)
    except ValueError:
        raise ValueError(f"{label} is not supported") from None


def _integer(
    value: Any,
    *,
    label: str,
    minimum: int | None = None,
) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise ValueError(f"{label} must be an integer")
    if minimum is not None and value < minimum:
        raise ValueError(f"{label} must be at least {minimum}")
    return value


def _finite_number(value: Any, *, label: str) -> float:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        raise ValueError(f"{label} must be a finite number")
    rendered = float(value)
    if not math.isfinite(rendered):
        raise ValueError(f"{label} must be a finite number")
    return rendered


def _reject_unknown_fields(payload: dict[str, Any], allowed: set[str], *, label: str) -> None:
    if set(payload) - allowed:
        raise ValueError(f"{label} contains unsupported fields")


def _assert_new_id(value: Any, existing: set[str], *, label: str) -> str:
    rendered = _structured_id(value, label=label)
    if rendered in existing:
        raise ValueError(f"{label} already exists: {rendered}")
    return rendered


def _safe_validation_error(
    exc: ValueError,
    *,
    code: str,
    field: str,
    message: str,
) -> StudioValidationError:
    return StudioValidationError(
        code=code,
        field=field,
        message=message,
        internal_message=str(exc),
    )


def _resolve_create_operation(
    workspace: MeaningWorkspace,
    operation: StudioOperation,
) -> StudioOperation:
    """Resolve an omitted create ID against the current type-specific namespace."""

    if operation.kind not in {
        StudioOperationKind.CREATE_NODE,
        StudioOperationKind.CREATE_MEASURE,
        StudioOperationKind.CREATE_QUESTION,
    }:
        return operation
    if operation.options:
        raise ValueError("Studio operation options contains unsupported fields")

    if operation.kind is StudioOperationKind.CREATE_NODE:
        existing = {item.id for item in workspace.nodes}
        source_key = "title"
        fallback = "node"
        field = "node.id"
        label = "node id"
    elif operation.kind is StudioOperationKind.CREATE_MEASURE:
        existing = {item.id for item in workspace.attributes}
        source_key = "title"
        fallback = "measure"
        field = "measure.id"
        label = "measure id"
    else:
        existing = {item.id for item in workspace.questions}
        source_key = "text"
        fallback = "question"
        field = "question.id"
        label = "question id"

    supplied = operation.payload.get("id")
    if supplied is None or (isinstance(supplied, str) and not supplied.strip()):
        source = operation.payload.get(source_key)
        generated = next_available_studio_id(
            source if isinstance(source, str) else "",
            existing,
            fallback=fallback,
        )
        id_mode = "automatic"
        selected_id = generated
    else:
        if not isinstance(supplied, str):
            raise StudioValidationError(
                code="studio_field_invalid",
                field=field,
                message=(
                    "Use 1-64 lowercase letters, numbers, underscores, or hyphens; start "
                    "with a letter or number."
                ),
                internal_message=f"{label} must be a non-empty string",
            )
        try:
            selected_id = validate_studio_id(supplied)
        except ValueError as exc:
            raise _safe_validation_error(
                exc,
                code="studio_field_invalid",
                field=field,
                message=(
                    "Use 1-64 lowercase letters, numbers, underscores, or hyphens; start "
                    "with a letter or number."
                ),
            ) from exc
        if selected_id in existing:
            conflict_error = ValueError(f"{label} already exists: {selected_id}")
            raise _safe_validation_error(
                conflict_error,
                code="studio_id_conflict",
                field=field,
                message="Choose another advanced ID or clear it to generate one automatically.",
            ) from conflict_error
        id_mode = "manual"

    return StudioOperation(
        kind=operation.kind,
        target_ids=operation.target_ids,
        payload={**operation.payload, "id": selected_id},
        options={"id_mode": id_mode},
    )


def _map_create_validation_error(
    operation: StudioOperation,
    exc: ValueError,
) -> StudioValidationError | None:
    """Map known create failures to fixed diagnostics without echoing authored values."""

    message = str(exc)
    mappings: dict[StudioOperationKind, tuple[tuple[tuple[str, ...], str, str, str], ...]] = {
        StudioOperationKind.CREATE_NODE: (
            (
                ("node id",),
                "studio_field_invalid",
                "node.id",
                "Choose a valid advanced ID.",
            ),
            (
                ("node kind", "another human root"),
                "studio_field_invalid",
                "node.kind",
                "Choose a supported structure kind.",
            ),
            (
                ("node title",),
                "studio_field_required",
                "node.title",
                "Enter a title.",
            ),
            (
                (
                    "node parent",
                    "archived parent",
                    "cannot be a child",
                    "must have a parent",
                    "unknown parent",
                ),
                "studio_field_invalid",
                "node.parent_id",
                "Choose a legal parent.",
            ),
            (
                ("node order",),
                "studio_field_invalid",
                "node.order",
                "Enter a whole-number order.",
            ),
        ),
        StudioOperationKind.CREATE_MEASURE: (
            (
                ("measure id",),
                "studio_field_invalid",
                "measure.id",
                "Choose a valid advanced ID.",
            ),
            (
                ("measure title",),
                "studio_field_required",
                "measure.title",
                "Enter a title.",
            ),
            (
                ("measure concept_id",),
                "studio_field_required",
                "measure.concept_id",
                "Enter a valid concept family ID.",
            ),
            (
                ("measure group",),
                "studio_field_required",
                "measure.group",
                "Enter a display group.",
            ),
            (
                ("measure order",),
                "studio_field_invalid",
                "measure.order",
                "Enter a whole-number order.",
            ),
            (
                ("measure attribute_class", "non-legacy scoped meaning"),
                "studio_field_invalid",
                "measure.attribute_class",
                "Choose a supported measure class.",
            ),
            (
                ("measure subject_scope", "class does not match subject scope"),
                "studio_field_incompatible",
                "measure.subject_scope",
                "Choose the subject scope that matches the measure class.",
            ),
            (
                ("measure low_label",),
                "studio_field_required",
                "measure.low_label",
                "Enter the low-end meaning.",
            ),
            (
                ("measure high_label",),
                "studio_field_required",
                "measure.high_label",
                "Enter the high-end meaning.",
            ),
        ),
        StudioOperationKind.CREATE_QUESTION: (
            (
                ("question id",),
                "studio_field_invalid",
                "question.id",
                "Choose a valid advanced ID.",
            ),
            (
                ("question node_id", "unknown question node", "archived node"),
                "studio_field_invalid",
                "question.node_id",
                "Choose a destination node.",
            ),
            (
                ("question text",),
                "studio_field_required",
                "question.text",
                "Enter a question.",
            ),
            (
                ("question order",),
                "studio_field_invalid",
                "question.order",
                "Enter a whole-number order.",
            ),
            (
                (
                    "question subject_scope",
                    "non-legacy subject scope",
                    "scope does not match",
                ),
                "studio_field_incompatible",
                "question.subject_scope",
                "Choose the subject scope that matches the destination and measures.",
            ),
            (
                ("question temporal_class",),
                "studio_field_invalid",
                "question.temporal_class",
                "Choose a temporal class.",
            ),
            (
                ("question review_cadence_days",),
                "studio_field_invalid",
                "question.review_cadence_days",
                "Enter a positive whole-number cadence or leave it blank.",
            ),
            (
                (
                    "question contributions",
                    "question contribution",
                    "contribution ",
                    "same measure more than once",
                    "scoped measure",
                    "target measure",
                ),
                "studio_field_invalid",
                "question.contributions",
                "Complete each contribution with a compatible measure, role, and finite points.",
            ),
            (
                ("question tags",),
                "studio_field_invalid",
                "question.tags",
                "Enter tags as plain comma-separated text.",
            ),
            (
                ("question active",),
                "studio_field_invalid",
                "question.active",
                "Choose a valid question state.",
            ),
        ),
    }
    for fragments, code, field, safe_message in mappings.get(operation.kind, ()):
        if any(fragment in message for fragment in fragments):
            return _safe_validation_error(
                exc,
                code=code,
                field=field,
                message=safe_message,
            )
    return None


def _parse_contributions(raw: Any) -> tuple[AttributeContribution, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list):
        raise ValueError("question contributions must be an array")
    contributions: list[AttributeContribution] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError("every question contribution must be an object")
        _reject_unknown_fields(
            item,
            {
                "attribute_id",
                "true_points",
                "false_points",
                "role",
                "rationale",
                "true_explanation",
                "false_explanation",
            },
            label="question contribution",
        )
        attribute_id = _structured_id(item.get("attribute_id"), label="contribution attribute_id")
        if attribute_id in seen:
            raise ValueError("one question cannot target the same measure more than once")
        seen.add(attribute_id)
        if "true_points" not in item:
            raise ValueError("contribution true_points is required")
        if "false_points" not in item:
            raise ValueError("contribution false_points is required")
        contributions.append(
            AttributeContribution(
                attribute_id=attribute_id,
                true_points=_finite_number(item["true_points"], label="contribution true_points"),
                false_points=_finite_number(
                    item["false_points"], label="contribution false_points"
                ),
                role=ContributionRole(
                    _enum_value(
                        item.get("role", ContributionRole.PRIMARY.value),
                        ContributionRole,
                        label="contribution role",
                    )
                ),
                rationale=_optional_text(item, "rationale", label="contribution rationale"),
                true_explanation=_optional_text(
                    item,
                    "true_explanation",
                    label="contribution true_explanation",
                ),
                false_explanation=_optional_text(
                    item,
                    "false_explanation",
                    label="contribution false_explanation",
                ),
            )
        )
    return tuple(contributions)


def _validate_question_semantics(
    workspace: MeaningWorkspace,
    question: WorkspaceQuestion,
) -> None:
    nodes = {item.id: item for item in workspace.nodes}
    if question.node_id not in nodes:
        raise ValueError(f"unknown question node: {question.node_id}")
    if nodes[question.node_id].archived:
        raise ValueError("new or moved questions cannot target an archived node")
    required_scope = required_scope_for_node(workspace, question.node_id)
    if required_scope is not None and question.subject_scope is not required_scope:
        raise ValueError("question scope does not match its destination node")
    attributes = {item.id: item for item in workspace.attributes}
    for contribution in question.contributions:
        attribute = attributes.get(contribution.attribute_id)
        if attribute is None:
            raise ValueError(f"unknown scoped measure: {contribution.attribute_id}")
        if attribute.archived:
            raise ValueError("new or moved questions cannot target an archived scoped measure")
        expected_scope = scope_for_attribute_class(attribute.attribute_class)
        if (
            attribute.subject_scope is not question.subject_scope
            or expected_scope is not question.subject_scope
        ):
            raise ValueError("question contribution scope does not match the target measure")


def _create_node(workspace: MeaningWorkspace, payload: dict[str, Any]) -> MeaningWorkspace:
    node_id = _assert_new_id(
        payload.get("id"),
        {item.id for item in workspace.nodes},
        label="node id",
    )
    kind = NodeKind(_enum_value(payload.get("kind"), NodeKind, label="node kind"))
    if kind is NodeKind.HUMAN:
        raise ValueError("Studio cannot create another human root")
    parent_id = _structured_id(payload.get("parent_id"), label="node parent_id")
    nodes = {item.id: item for item in workspace.nodes}
    if parent_id not in nodes:
        raise ValueError(f"unknown node parent: {parent_id}")
    if nodes[parent_id].archived:
        raise ValueError("Studio cannot create a node under an archived parent")
    node = WorkspaceNode(
        id=node_id,
        kind=kind,
        title=_non_empty(payload.get("title"), label="node title"),
        parent_id=parent_id,
        description=_optional_text(payload, "description", label="node description"),
        order=_integer(payload.get("order", 0), label="node order"),
        archived=False,
    )
    return parse_workspace(replace(workspace, nodes=(*workspace.nodes, node)).to_dict())


def _create_measure(workspace: MeaningWorkspace, payload: dict[str, Any]) -> MeaningWorkspace:
    measure_id = _assert_new_id(
        payload.get("id"),
        {item.id for item in workspace.attributes},
        label="measure id",
    )
    subject_scope = SubjectScope(
        _enum_value(payload.get("subject_scope"), SubjectScope, label="measure subject_scope")
    )
    attribute_class = AttributeClass(
        _enum_value(
            payload.get("attribute_class"),
            AttributeClass,
            label="measure attribute_class",
        )
    )
    if subject_scope is SubjectScope.LEGACY or attribute_class is AttributeClass.LEGACY_MIXED:
        raise ValueError("Studio-created measures require explicit non-legacy scoped meaning")
    expected_scope = scope_for_attribute_class(attribute_class)
    if expected_scope is not subject_scope:
        raise ValueError("measure class does not match subject scope")
    measure = AttributeDefinition(
        id=measure_id,
        title=_non_empty(payload.get("title"), label="measure title"),
        group=_non_empty(payload.get("group"), label="measure group"),
        description=_optional_text(payload, "description", label="measure description"),
        order=_integer(payload.get("order", 0), label="measure order"),
        concept_id=_structured_id(payload.get("concept_id"), label="measure concept_id"),
        attribute_class=attribute_class,
        subject_scope=subject_scope,
        low_label=_non_empty(payload.get("low_label"), label="measure low_label"),
        high_label=_non_empty(payload.get("high_label"), label="measure high_label"),
        archived=False,
    )
    return parse_workspace(
        replace(workspace, attributes=(*workspace.attributes, measure)).to_dict()
    )


def _create_question(workspace: MeaningWorkspace, payload: dict[str, Any]) -> MeaningWorkspace:
    question_id = _assert_new_id(
        payload.get("id"),
        {item.id for item in workspace.questions},
        label="question id",
    )
    node_id = _structured_id(payload.get("node_id"), label="question node_id")
    scope = SubjectScope(
        _enum_value(payload.get("subject_scope"), SubjectScope, label="question subject_scope")
    )
    if scope is SubjectScope.LEGACY:
        raise ValueError("Studio-created questions require explicit non-legacy subject scope")
    cadence = payload.get("review_cadence_days")
    active = payload.get("active", True)
    if not isinstance(active, bool):
        raise ValueError("question active must be a boolean")
    question = WorkspaceQuestion(
        id=question_id,
        node_id=node_id,
        text=_non_empty(payload.get("text"), label="question text"),
        description=_optional_text(payload, "description", label="question description"),
        order=_integer(payload.get("order", 0), label="question order"),
        active=active,
        tags=tuple(
            sorted(set(_normalized_strings(payload.get("tags", []), label="question tags")))
        ),
        subject_scope=scope,
        temporal_class=TemporalClass(
            _enum_value(
                payload.get("temporal_class"),
                TemporalClass,
                label="question temporal_class",
            )
        ),
        review_cadence_days=(
            _integer(cadence, label="question review_cadence_days", minimum=1)
            if cadence is not None
            else None
        ),
        true_answer_text=_optional_text(
            payload, "true_answer_text", label="question true_answer_text"
        ),
        false_answer_text=_optional_text(
            payload, "false_answer_text", label="question false_answer_text"
        ),
        contributions=_parse_contributions(payload.get("contributions", [])),
    )
    _validate_question_semantics(workspace, question)
    return parse_workspace(replace(workspace, questions=(*workspace.questions, question)).to_dict())


def _selected_questions(
    workspace: MeaningWorkspace,
    target_ids: tuple[str, ...],
) -> dict[str, WorkspaceQuestion]:
    if not target_ids:
        raise ValueError("Studio bulk operation requires at least one question")
    normalized = tuple(
        _structured_id(item, label="Studio target question id") for item in target_ids
    )
    if len(normalized) != len(set(normalized)):
        raise ValueError("Studio target question ids must not contain duplicates")
    by_id = {item.id: item for item in workspace.questions}
    missing = sorted(set(normalized) - set(by_id))
    if missing:
        raise ValueError("unknown Studio question ids: " + ", ".join(missing))
    return {item: by_id[item] for item in normalized}


def _bulk_move(
    workspace: MeaningWorkspace,
    target_ids: tuple[str, ...],
    payload: dict[str, Any],
) -> MeaningWorkspace:
    selected = _selected_questions(workspace, target_ids)
    destination = _structured_id(payload.get("node_id"), label="bulk destination node_id")
    if destination not in {item.id for item in workspace.nodes}:
        raise ValueError(f"unknown bulk destination node: {destination}")
    replacements: dict[str, WorkspaceQuestion] = {}
    for question_id, question in selected.items():
        moved = replace(question, node_id=destination)
        _validate_question_semantics(workspace, moved)
        replacements[question_id] = moved
    candidate = replace(
        workspace,
        questions=tuple(replacements.get(item.id, item) for item in workspace.questions),
    )
    return parse_workspace(candidate.to_dict())


def _bulk_active(
    workspace: MeaningWorkspace,
    target_ids: tuple[str, ...],
    payload: dict[str, Any],
) -> MeaningWorkspace:
    selected = _selected_questions(workspace, target_ids)
    active = payload.get("active")
    if not isinstance(active, bool):
        raise ValueError("bulk active payload must contain a boolean active field")
    candidate = replace(
        workspace,
        questions=tuple(
            replace(item, active=active) if item.id in selected else item
            for item in workspace.questions
        ),
    )
    return parse_workspace(candidate.to_dict())


def _bulk_tags(
    workspace: MeaningWorkspace,
    target_ids: tuple[str, ...],
    payload: dict[str, Any],
) -> MeaningWorkspace:
    selected = _selected_questions(workspace, target_ids)
    add = set(_normalized_strings(payload.get("add", []), label="bulk add tags"))
    remove = set(_normalized_strings(payload.get("remove", []), label="bulk remove tags"))
    if add & remove:
        raise ValueError("the same tag cannot be added and removed in one operation")
    replacements: dict[str, WorkspaceQuestion] = {}
    for question_id, question in selected.items():
        tags = (set(question.tags) | add) - remove
        replacements[question_id] = replace(question, tags=tuple(sorted(tags)))
    candidate = replace(
        workspace,
        questions=tuple(replacements.get(item.id, item) for item in workspace.questions),
    )
    return parse_workspace(candidate.to_dict())


def _duplicate_questions(
    workspace: MeaningWorkspace,
    target_ids: tuple[str, ...],
    payload: dict[str, Any],
) -> MeaningWorkspace:
    selected = _selected_questions(workspace, target_ids)
    id_map_raw = payload.get("id_map")
    if not isinstance(id_map_raw, dict):
        raise ValueError("duplicate_questions requires an explicit id_map")
    destination = payload.get("node_id")
    if destination is not None:
        destination = _structured_id(destination, label="duplicate destination node_id")
        if destination not in {item.id for item in workspace.nodes}:
            raise ValueError(f"unknown duplicate destination node: {destination}")
    existing = {item.id for item in workspace.questions}
    expected_map_keys = set(target_ids)
    if set(id_map_raw) != expected_map_keys:
        raise ValueError("duplicate_questions id_map must exactly match target_ids")
    duplicates: list[WorkspaceQuestion] = []
    seen_new: set[str] = set()
    for source_id in target_ids:
        new_id = _structured_id(id_map_raw.get(source_id), label=f"duplicate id for {source_id}")
        if new_id in existing or new_id in seen_new:
            raise ValueError(f"duplicate target question id already exists: {new_id}")
        seen_new.add(new_id)
        source = selected[source_id]
        duplicate = replace(
            source,
            id=new_id,
            node_id=destination or source.node_id,
        )
        _validate_question_semantics(workspace, duplicate)
        duplicates.append(duplicate)
    return parse_workspace(
        replace(workspace, questions=(*workspace.questions, *duplicates)).to_dict()
    )


def _candidate_workspace(
    workspace: MeaningWorkspace,
    operation: StudioOperation,
) -> MeaningWorkspace:
    if not isinstance(operation.kind, StudioOperationKind):
        raise ValueError("Studio operation kind must use StudioOperationKind")
    if not isinstance(operation.target_ids, tuple):
        raise ValueError("Studio operation target_ids must be a tuple")
    normalized_targets = tuple(
        _structured_id(item, label="Studio target id") for item in operation.target_ids
    )
    if len(normalized_targets) != len(set(normalized_targets)):
        raise ValueError("Studio target ids must not contain duplicates")
    if not isinstance(operation.payload, dict):
        raise ValueError("Studio operation payload must be an object")
    if not isinstance(operation.options, dict):
        raise ValueError("Studio operation options must be an object")
    resolved_create = operation.kind in {
        StudioOperationKind.CREATE_NODE,
        StudioOperationKind.CREATE_MEASURE,
        StudioOperationKind.CREATE_QUESTION,
    }
    if operation.options and not (
        resolved_create
        and set(operation.options) == {"id_mode"}
        and operation.options["id_mode"] in {"automatic", "manual"}
    ):
        raise ValueError("Studio operation options contains unsupported fields")
    allowed_payloads = {
        StudioOperationKind.CREATE_NODE: {
            "id",
            "kind",
            "title",
            "parent_id",
            "description",
            "order",
        },
        StudioOperationKind.CREATE_MEASURE: {
            "id",
            "title",
            "group",
            "description",
            "order",
            "concept_id",
            "attribute_class",
            "subject_scope",
            "low_label",
            "high_label",
        },
        StudioOperationKind.CREATE_QUESTION: {
            "id",
            "node_id",
            "text",
            "description",
            "order",
            "active",
            "tags",
            "subject_scope",
            "temporal_class",
            "review_cadence_days",
            "true_answer_text",
            "false_answer_text",
            "contributions",
        },
        StudioOperationKind.BULK_QUESTIONS_MOVE: {"node_id"},
        StudioOperationKind.BULK_QUESTIONS_ACTIVE: {"active"},
        StudioOperationKind.BULK_QUESTIONS_TAGS: {"add", "remove"},
        StudioOperationKind.DUPLICATE_QUESTIONS: {"id_map", "node_id"},
    }
    _reject_unknown_fields(
        operation.payload,
        allowed_payloads[operation.kind],
        label="Studio operation payload",
    )
    if operation.kind is StudioOperationKind.CREATE_NODE:
        return _create_node(workspace, operation.payload)
    if operation.kind is StudioOperationKind.CREATE_MEASURE:
        return _create_measure(workspace, operation.payload)
    if operation.kind is StudioOperationKind.CREATE_QUESTION:
        return _create_question(workspace, operation.payload)
    if operation.kind is StudioOperationKind.BULK_QUESTIONS_MOVE:
        return _bulk_move(workspace, operation.target_ids, operation.payload)
    if operation.kind is StudioOperationKind.BULK_QUESTIONS_ACTIVE:
        return _bulk_active(workspace, operation.target_ids, operation.payload)
    if operation.kind is StudioOperationKind.BULK_QUESTIONS_TAGS:
        return _bulk_tags(workspace, operation.target_ids, operation.payload)
    if operation.kind is StudioOperationKind.DUPLICATE_QUESTIONS:
        return _duplicate_questions(workspace, operation.target_ids, operation.payload)
    raise ValueError(f"unsupported Studio operation: {operation.kind.value}")


def audit_studio_workspace(workspace: MeaningWorkspace) -> StudioAuditReport:
    validated = parse_workspace(workspace.to_dict())
    base = audit_workspace(validated)
    diagnostics = tuple(
        StudioDiagnostic(
            severity=StudioSeverity.WARNING,
            code=item.code,
            subject_type=item.subject_type,
            subject_id=item.subject_id,
            related_ids=item.related_ids,
            message=item.message,
        )
        for item in base.findings
    )
    return StudioAuditReport(
        workspace_id=validated.id,
        workspace_revision=validated.revision,
        diagnostics=diagnostics,
    )


def _preview_fingerprint(
    workspace: MeaningWorkspace,
    responses: WorkspaceResponses,
    operation: StudioOperation,
    *,
    candidate: MeaningWorkspace,
    affected_question_ids: set[str],
    follow_through: WorkspaceFollowThrough | None,
    bind_follow_through_revision: bool,
    affected_follow_through_record_ids: set[str],
    snapshot_bindings: tuple[tuple[str, str], ...],
    pack_bindings: tuple[dict[str, Any], ...],
) -> str:
    response_impact = {
        "response_revision": responses.revision,
        "values": {
            question_id: value.value
            for question_id, value in sorted(responses.values.items())
            if question_id in affected_question_ids
        },
        "events": [
            (event.id, event.question_id, event.kind.value, event.response_revision)
            for event in responses.events
            if event.question_id in affected_question_ids
        ],
        "sessions": [
            (
                session.id,
                session.status.value,
                tuple(session.question_ids),
                session.end_response_revision,
            )
            for session in responses.review_sessions
            if set(session.question_ids) & affected_question_ids
        ],
    }
    follow_through_impact: dict[str, Any] | None = None
    if follow_through is not None and bind_follow_through_revision:
        follow_through_impact = {
            "revision": follow_through.revision,
            "records": [
                record.to_dict()
                for record in follow_through.records
                if record.id in affected_follow_through_record_ids
            ],
            "events": [
                event.to_dict()
                for event in follow_through.events
                if event.record_id in affected_follow_through_record_ids
            ],
        }
    payload = {
        "workspace_id": workspace.id,
        "workspace_revision": workspace.revision,
        "candidate_workspace": candidate.to_dict(),
        "response_impact": response_impact,
        "follow_through_impact": follow_through_impact,
        "snapshot_bindings": snapshot_bindings,
        "pack_bindings": pack_bindings,
        "operation": operation.to_dict(),
    }
    return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest().upper()


def preview_studio_operation(
    workspace: MeaningWorkspace,
    responses: WorkspaceResponses,
    operation: StudioOperation,
    *,
    follow_through: WorkspaceFollowThrough | None = None,
    snapshots: tuple[tuple[WorkspaceSnapshot, str], ...] = (),
) -> StudioPreview:
    validated = parse_workspace(workspace.to_dict())
    resolved_operation = _resolve_create_operation(validated, operation)
    try:
        candidate = _candidate_workspace(validated, resolved_operation)
    except StudioValidationError:
        raise
    except ValueError as exc:
        mapped = _map_create_validation_error(resolved_operation, exc)
        if mapped is not None:
            raise mapped from exc
        raise
    audit = audit_studio_workspace(candidate)
    diagnostics = (
        StudioDiagnostic(
            severity=StudioSeverity.INFO,
            code="hypothetical-draft-preview",
            subject_type="studio_operation",
            subject_id=resolved_operation.kind.value,
            message=(
                "This is a hypothetical Studio draft preview. Persisted workspace truth is "
                "unchanged until an explicit revision-bound apply succeeds."
            ),
        ),
        *audit.diagnostics,
    )
    created_node_ids = tuple(
        sorted({item.id for item in candidate.nodes} - {item.id for item in validated.nodes})
    )
    created_measure_ids = tuple(
        sorted(
            {item.id for item in candidate.attributes} - {item.id for item in validated.attributes}
        )
    )
    created_question_ids = tuple(
        sorted(
            {item.id for item in candidate.questions} - {item.id for item in validated.questions}
        )
    )
    affected_question_ids = tuple(
        sorted(set(resolved_operation.target_ids) | set(created_question_ids))
    )
    affected_node_ids = set(created_node_ids)
    affected_measure_ids = set(created_measure_ids)
    current_question_by_id = {item.id: item for item in validated.questions}
    question_by_id = {item.id: item for item in candidate.questions}
    for question_id in affected_question_ids:
        for question in (current_question_by_id.get(question_id), question_by_id.get(question_id)):
            if question is None:
                continue
            affected_node_ids.add(question.node_id)
            affected_measure_ids.update(item.attribute_id for item in question.contributions)
    affected_set = set(affected_question_ids)
    impact = collect_definition_impact(
        validated,
        responses,
        node_ids=affected_node_ids,
        question_ids=affected_set,
        measure_ids=affected_measure_ids,
        follow_through=follow_through,
    )
    affected_follow_record_ids = set(impact.affected_follow_through_record_ids)
    baseline_snapshot_ids = impact.linked_baseline_snapshot_ids
    follow_up_snapshot_ids = impact.linked_follow_up_snapshot_ids
    relevant_snapshots = collect_relevant_snapshot_bindings(impact, snapshots)
    snapshot_bindings = tuple(
        (snapshot.snapshot_id, content_sha256) for snapshot, content_sha256 in relevant_snapshots
    )
    snapshot_inventory_fingerprint = (
        hashlib.sha256(_canonical_json(snapshot_bindings).encode("utf-8")).hexdigest().upper()
    )
    pack_impacts, pack_bindings, changed_definition_ids = collect_installed_pack_impact(
        validated,
        candidate,
        affected_node_ids=affected_node_ids,
        affected_measure_ids=affected_measure_ids,
        affected_question_ids=affected_set,
    )
    warning_messages = {
        item.message for item in diagnostics if item.severity is StudioSeverity.WARNING
    }
    if impact.current_answered_question_ids:
        warning_messages.add(
            f"{len(impact.current_answered_question_ids)} currently answered question(s) "
            "are affected."
        )
    if impact.answer_event_count:
        warning_messages.add(
            f"{impact.answer_event_count} historical answer event(s) remain attributed "
            "to stable IDs."
        )
    if impact.review_session_count:
        warning_messages.add(
            f"{impact.review_session_count} historical review session(s) remain preserved."
        )
    if impact.affected_follow_through_record_ids:
        warning_messages.add(
            f"{len(impact.affected_follow_through_record_ids)} linked follow-through "
            "record(s) remain preserved."
        )
    if relevant_snapshots:
        warning_messages.add(
            f"{len(relevant_snapshots)} relevant immutable snapshot(s) remain preserved."
        )
    if pack_impacts:
        warning_messages.add(
            f"{len(pack_impacts)} installed-pack provenance record(s) may be affected."
        )
    structural_warning_codes = tuple(
        sorted({item.code for item in diagnostics if item.severity is StudioSeverity.WARNING})
    )
    structural_blocker_codes = tuple(
        sorted({item.code for item in diagnostics if item.severity is StudioSeverity.ERROR})
    )
    return StudioPreview(
        workspace_id=validated.id,
        workspace_revision=validated.revision,
        responses_revision=responses.revision,
        operation=operation,
        created_node_ids=created_node_ids,
        created_measure_ids=created_measure_ids,
        created_question_ids=created_question_ids,
        affected_node_ids=tuple(sorted(affected_node_ids)),
        affected_measure_ids=tuple(sorted(affected_measure_ids)),
        affected_question_ids=affected_question_ids,
        current_answered_question_ids=impact.current_answered_question_ids,
        historical_event_count=impact.answer_event_count,
        historical_session_count=impact.review_session_count,
        affected_scorecard_node_ids=impact.affected_scorecard_node_ids,
        affected_review_question_ids=impact.affected_review_question_ids,
        warnings=tuple(sorted(warning_messages)),
        backup_recommended=resolved_operation.kind
        in {
            StudioOperationKind.BULK_QUESTIONS_MOVE,
            StudioOperationKind.BULK_QUESTIONS_ACTIVE,
            StudioOperationKind.BULK_QUESTIONS_TAGS,
        },
        reversible_by_restore=(
            resolved_operation.kind is StudioOperationKind.BULK_QUESTIONS_ACTIVE
            and isinstance(resolved_operation.payload.get("active"), bool)
        ),
        follow_through_revision=(follow_through.revision if follow_through is not None else None),
        affected_follow_through_record_ids=impact.affected_follow_through_record_ids,
        affected_follow_through_event_count=impact.affected_follow_through_event_count,
        linked_baseline_snapshot_ids=baseline_snapshot_ids,
        linked_follow_up_snapshot_ids=follow_up_snapshot_ids,
        affected_snapshot_ids=tuple(
            snapshot.snapshot_id for snapshot, _content_sha256 in relevant_snapshots
        ),
        snapshot_inventory_fingerprint=snapshot_inventory_fingerprint,
        affected_review_queues=impact.affected_review_queues,
        installed_pack_impacts=pack_impacts,
        changed_definition_ids=changed_definition_ids,
        structural_warning_codes=structural_warning_codes,
        structural_blocker_codes=structural_blocker_codes,
        diagnostics=diagnostics,
        id_mode=resolved_operation.options.get("id_mode"),
        fingerprint=_preview_fingerprint(
            validated,
            responses,
            resolved_operation,
            candidate=candidate,
            affected_question_ids=affected_set,
            follow_through=follow_through,
            bind_follow_through_revision=bool(operation.target_ids),
            affected_follow_through_record_ids=affected_follow_record_ids,
            snapshot_bindings=snapshot_bindings,
            pack_bindings=pack_bindings,
        ),
    )


def apply_studio_operation(
    workspace: MeaningWorkspace,
    responses: WorkspaceResponses,
    operation: StudioOperation,
    *,
    expected_revision: int,
    preview_fingerprint: str,
    follow_through: WorkspaceFollowThrough | None = None,
    snapshots: tuple[tuple[WorkspaceSnapshot, str], ...] = (),
) -> StudioApplyResult:
    validated = parse_workspace(workspace.to_dict())
    if validated.revision != expected_revision:
        raise StudioConflictError(
            f"workspace revision conflict: expected {expected_revision}, found {validated.revision}"
        )
    preview = preview_studio_operation(
        validated,
        responses,
        operation,
        follow_through=follow_through,
        snapshots=snapshots,
    )
    if preview.fingerprint != preview_fingerprint:
        raise StudioConflictError("Studio preview is stale or does not match this operation")
    candidate = _candidate_workspace(validated, _resolve_create_operation(validated, operation))
    return StudioApplyResult(workspace=candidate, preview=preview)
