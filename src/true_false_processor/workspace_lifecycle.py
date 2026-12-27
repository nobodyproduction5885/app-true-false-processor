from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import TYPE_CHECKING, Any, Final

from .schema import SchemaError
from .workspace_follow_through import WorkspaceFollowThrough
from .workspace_models import (
    AttributeContribution,
    ContributionRole,
    MeaningWorkspace,
    NodeKind,
    ReviewSessionStatus,
    SubjectScope,
    TemporalClass,
    WorkspaceAnswer,
    WorkspaceQuestion,
    WorkspaceResponses,
)
from .workspace_packs import installed_definition_report
from .workspace_review import build_question_review_states
from .workspace_scoring import descendant_node_ids, node_path
from .workspace_templates import TemplateApplyResult, clone_workspace_subtree
from .workspace_validation import (
    parse_workspace,
    required_scope_for_node,
    scope_for_attribute_class,
)

if TYPE_CHECKING:
    from .workspace_snapshots import WorkspaceSnapshot

LIFECYCLE_OPERATION_VERSION: Final = "1.0"
_PROTECTED_NODE_IDS: Final = frozenset(
    {"human", "personal_profile", "projects", "portfolio_review"}
)


class LifecycleOperationKind(StrEnum):
    UPDATE_NODE = "update_node"
    ARCHIVE_NODE = "archive_node"
    RESTORE_NODE = "restore_node"
    UPDATE_MEASURE = "update_measure"
    ARCHIVE_MEASURE = "archive_measure"
    RESTORE_MEASURE = "restore_measure"
    UPDATE_QUESTION = "update_question"
    ARCHIVE_QUESTION = "archive_question"
    RESTORE_QUESTION = "restore_question"
    CLONE_SUBTREE = "clone_subtree"


class LifecycleConflictError(ValueError):
    """A stale lifecycle revision or preview binding that maps to HTTP conflict."""


@dataclass(frozen=True)
class LifecycleOperation:
    kind: LifecycleOperationKind
    target_id: str
    changes: dict[str, Any]
    options: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "operation_version": LIFECYCLE_OPERATION_VERSION,
            "kind": self.kind.value,
            "target_id": self.target_id,
            "changes": self.changes,
            "options": self.options,
        }

    def to_preview_dict(self) -> dict[str, Any]:
        """Return the operation binding without echoing user-authored content."""

        return {
            "operation_version": LIFECYCLE_OPERATION_VERSION,
            "kind": self.kind.value,
            "target_id": self.target_id,
            "change_keys": sorted(self.changes),
            "option_keys": sorted(self.options),
        }


@dataclass(frozen=True)
class LifecycleMutationPreview:
    workspace_id: str
    workspace_revision: int
    operation: LifecycleOperation
    affected_node_ids: tuple[str, ...]
    affected_question_ids: tuple[str, ...]
    affected_measure_ids: tuple[str, ...]
    current_response_question_ids: tuple[str, ...]
    historical_event_count: int
    historical_session_count: int
    affected_scorecard_node_ids: tuple[str, ...]
    affected_review_question_ids: tuple[str, ...]
    warnings: tuple[str, ...]
    backup_recommended: bool
    reversible_by_restore: bool
    fingerprint: str
    responses_revision: int = 0
    follow_through_revision: int | None = None
    affected_follow_through_record_ids: tuple[str, ...] = ()
    affected_follow_through_event_count: int = 0
    linked_baseline_snapshot_ids: tuple[str, ...] = ()
    linked_follow_up_snapshot_ids: tuple[str, ...] = ()
    affected_snapshot_ids: tuple[str, ...] = ()
    snapshot_inventory_fingerprint: str = ""
    affected_review_queues: tuple[str, ...] = ()
    installed_pack_impacts: tuple[InstalledPackImpact, ...] = ()
    changed_definition_ids: tuple[str, ...] = ()
    structural_warning_codes: tuple[str, ...] = ()
    structural_blocker_codes: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "workspace_id": self.workspace_id,
            "workspace_revision": self.workspace_revision,
            "responses_revision": self.responses_revision,
            "operation": self.operation.to_preview_dict(),
            "affected_node_ids": list(self.affected_node_ids),
            "affected_question_ids": list(self.affected_question_ids),
            "affected_measure_ids": list(self.affected_measure_ids),
            "current_response_question_ids": list(self.current_response_question_ids),
            "historical_event_count": self.historical_event_count,
            "historical_session_count": self.historical_session_count,
            "affected_scorecard_node_ids": list(self.affected_scorecard_node_ids),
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
            "fingerprint": self.fingerprint,
        }


@dataclass(frozen=True)
class LifecycleApplyResult:
    workspace: MeaningWorkspace
    preview: LifecycleMutationPreview
    clone: TemplateApplyResult | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "workspace_revision": self.workspace.revision,
            "preview": self.preview.to_dict(),
            "clone": self.clone.to_dict() if self.clone else None,
        }


@dataclass(frozen=True)
class DefinitionImpact:
    """Bounded identity/count impact shared by lifecycle and Studio previews."""

    current_answered_question_ids: tuple[str, ...]
    answer_event_count: int
    review_session_count: int
    affected_review_question_ids: tuple[str, ...]
    affected_review_queues: tuple[str, ...]
    affected_scorecard_node_ids: tuple[str, ...]
    affected_follow_through_record_ids: tuple[str, ...]
    affected_follow_through_event_count: int
    linked_baseline_snapshot_ids: tuple[str, ...]
    linked_follow_up_snapshot_ids: tuple[str, ...]


@dataclass(frozen=True)
class InstalledPackImpact:
    """Privacy-safe expected provenance impact shared by lifecycle and Studio."""

    installation_id: str
    pack_id: str
    status_before: str
    expected_status_after: str
    changed_definition_ids: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "installation_id": self.installation_id,
            "pack_id": self.pack_id,
            "status_before": self.status_before,
            "expected_status_after": self.expected_status_after,
            "changed_definition_ids": list(self.changed_definition_ids),
        }


@dataclass(frozen=True)
class WorkspaceSearchResult:
    entity_type: str
    entity_id: str
    title: str
    description: str
    node_id: str | None
    node_path: tuple[str, ...]
    subject_scope: str | None
    concept_id: str | None
    temporal_class: str | None
    archived: bool
    answer: str | None
    review_status: str | None
    score: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "entity_type": self.entity_type,
            "entity_id": self.entity_id,
            "title": self.title,
            "description": self.description,
            "node_id": self.node_id,
            "node_path": list(self.node_path),
            "subject_scope": self.subject_scope,
            "concept_id": self.concept_id,
            "temporal_class": self.temporal_class,
            "archived": self.archived,
            "answer": self.answer,
            "review_status": self.review_status,
            "score": self.score,
        }


def _canonical_json(value: Any) -> str:
    return json.dumps(value, separators=(",", ":"), sort_keys=True, ensure_ascii=False)


def _fingerprint(
    workspace: MeaningWorkspace,
    responses: WorkspaceResponses,
    operation: LifecycleOperation,
    *,
    question_ids: set[str],
    follow_through: WorkspaceFollowThrough | None = None,
    affected_follow_through_record_ids: set[str] | None = None,
    snapshot_bindings: tuple[tuple[str, str], ...] = (),
    pack_bindings: tuple[dict[str, Any], ...] = (),
) -> str:
    """Bind a preview to the response/history state relevant to its impact.

    The digest intentionally carries only stable identifiers and revisions; no
    response text or other personal content is exposed by a preview.
    """
    response_impact = {
        "response_revision": responses.revision,
        "values": {
            question_id: value.value
            for question_id, value in sorted(responses.values.items())
            if question_id in question_ids
        },
        "events": [
            (event.id, event.question_id, event.response_revision)
            for event in responses.events
            if event.question_id in question_ids
        ],
        "sessions": [
            (session.id, session.status.value, session.end_response_revision)
            for session in responses.review_sessions
            if set(session.question_ids) & question_ids
        ],
    }
    affected_record_ids = affected_follow_through_record_ids or set()
    follow_through_impact: dict[str, Any] | None = None
    if follow_through is not None:
        follow_through_impact = {
            "records": [
                record.to_dict()
                for record in follow_through.records
                if record.id in affected_record_ids
            ],
            "events": [
                event.to_dict()
                for event in follow_through.events
                if event.record_id in affected_record_ids
            ],
        }
    payload = {
        "workspace_id": workspace.id,
        "workspace_revision": workspace.revision,
        "response_impact": response_impact,
        "follow_through_impact": follow_through_impact,
        "snapshot_bindings": snapshot_bindings,
        "pack_bindings": pack_bindings,
        "operation": operation.to_dict(),
    }
    return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest().upper()


def parse_lifecycle_operation(raw: dict[str, Any]) -> LifecycleOperation:
    allowed = {"operation_version", "kind", "target_id", "changes", "options"}
    unknown = sorted(set(raw) - allowed)
    if unknown:
        raise SchemaError("lifecycle operation contains unknown fields: " + ", ".join(unknown))
    if raw.get("operation_version") != LIFECYCLE_OPERATION_VERSION:
        raise SchemaError("unsupported lifecycle operation version")
    target_id = raw.get("target_id")
    if not isinstance(target_id, str) or not target_id:
        raise SchemaError("lifecycle operation target_id must be a non-empty string")
    changes = raw.get("changes", {})
    options = raw.get("options", {})
    if not isinstance(changes, dict) or not isinstance(options, dict):
        raise SchemaError("lifecycle operation changes and options must be objects")
    return LifecycleOperation(
        kind=LifecycleOperationKind(str(raw.get("kind"))),
        target_id=target_id,
        changes=json.loads(json.dumps(changes)),
        options=json.loads(json.dumps(options)),
    )


def _ancestor_ids(workspace: MeaningWorkspace, node_ids: set[str]) -> set[str]:
    node_by_id = {node.id: node for node in workspace.nodes}
    result = set(node_ids)
    for node_id in tuple(node_ids):
        current = node_by_id.get(node_id)
        if current is None:
            continue
        while current.parent_id is not None:
            result.add(current.parent_id)
            current = node_by_id[current.parent_id]
    return result


def collect_definition_impact(
    workspace: MeaningWorkspace,
    responses: WorkspaceResponses,
    *,
    node_ids: set[str],
    question_ids: set[str],
    measure_ids: set[str],
    follow_through: WorkspaceFollowThrough | None = None,
    scorecard_node_ids: set[str] | None = None,
) -> DefinitionImpact:
    """Collect stable IDs and bounded counts without exposing personal content."""

    current_answered = tuple(
        sorted(
            question_id
            for question_id in question_ids
            if responses.values.get(question_id, WorkspaceAnswer.UNANSWERED)
            is not WorkspaceAnswer.UNANSWERED
        )
    )
    answer_event_count = sum(event.question_id in question_ids for event in responses.events)
    review_sessions = tuple(
        session for session in responses.review_sessions if set(session.question_ids) & question_ids
    )
    try:
        review_states = tuple(
            item
            for item in build_question_review_states(
                workspace,
                responses,
                include_inactive=True,
            )
            if item.question_id in question_ids
        )
        review_question_ids = tuple(item.question_id for item in review_states)
        review_queues = tuple(sorted({item.status.value for item in review_states}))
    except SchemaError:
        # Some pure compatibility tests construct a pre-persistence session object.
        # Preserve bounded impact reporting without weakening store validation.
        review_question_ids = tuple(sorted(question_ids))
        review_queues = ("captured-session",) if review_sessions else ()
    follow_records = tuple(
        sorted(
            (
                record
                for record in (follow_through.records if follow_through is not None else ())
                if record.node_id in node_ids
                or bool(set(record.linked_attribute_ids) & measure_ids)
                or bool(set(record.linked_question_ids) & question_ids)
            ),
            key=lambda item: item.id,
        )
    )
    follow_record_ids = {record.id for record in follow_records}
    return DefinitionImpact(
        current_answered_question_ids=current_answered,
        answer_event_count=answer_event_count,
        review_session_count=len(review_sessions),
        affected_review_question_ids=review_question_ids,
        affected_review_queues=review_queues,
        affected_scorecard_node_ids=tuple(
            sorted(
                scorecard_node_ids
                if scorecard_node_ids is not None
                else _ancestor_ids(workspace, node_ids)
            )
        ),
        affected_follow_through_record_ids=tuple(record.id for record in follow_records),
        affected_follow_through_event_count=sum(
            event.record_id in follow_record_ids
            for event in (follow_through.events if follow_through is not None else ())
        ),
        linked_baseline_snapshot_ids=tuple(
            sorted(
                {
                    record.baseline_snapshot_id
                    for record in follow_records
                    if record.baseline_snapshot_id is not None
                }
            )
        ),
        linked_follow_up_snapshot_ids=tuple(
            sorted(
                {
                    record.follow_up_snapshot_id
                    for record in follow_records
                    if record.follow_up_snapshot_id is not None
                }
            )
        ),
    )


def collect_relevant_snapshot_bindings(
    impact: DefinitionImpact,
    snapshots: tuple[tuple[WorkspaceSnapshot, str], ...],
) -> tuple[tuple[WorkspaceSnapshot, str], ...]:
    """Select immutable snapshots relevant to a bounded definition impact."""

    linked_snapshot_ids = set(impact.linked_baseline_snapshot_ids) | set(
        impact.linked_follow_up_snapshot_ids
    )
    scorecard_node_ids = set(impact.affected_scorecard_node_ids)
    return tuple(
        sorted(
            (
                (snapshot, content_sha256)
                for snapshot, content_sha256 in snapshots
                if snapshot.snapshot_id in linked_snapshot_ids
                or snapshot.node_id in scorecard_node_ids
            ),
            key=lambda item: item[0].snapshot_id,
        )
    )


def collect_installed_pack_impact(
    workspace: MeaningWorkspace,
    candidate: MeaningWorkspace,
    *,
    affected_node_ids: set[str],
    affected_measure_ids: set[str],
    affected_question_ids: set[str],
) -> tuple[
    tuple[InstalledPackImpact, ...],
    tuple[dict[str, Any], ...],
    tuple[str, ...],
]:
    """Collect expected installed-pack divergence and its private fingerprint binding."""

    affected_keys = {
        *(("node", item) for item in affected_node_ids),
        *(("measure", item) for item in affected_measure_ids),
        *(("question", item) for item in affected_question_ids),
    }
    impacts: list[InstalledPackImpact] = []
    bindings: list[dict[str, Any]] = []
    changed_definition_ids: set[str] = set()
    for record in workspace.installed_packs:
        before = installed_definition_report(workspace, record)
        after = installed_definition_report(candidate, record)
        recorded_keys = {(item.kind, item.id) for item in record.definition_fingerprints}
        if not (affected_keys & recorded_keys) and before == after:
            continue
        changed = tuple(sorted(str(item) for item in after["changed_definition_ids"]))
        impacts.append(
            InstalledPackImpact(
                installation_id=record.installation_id,
                pack_id=record.pack_id,
                status_before=str(before["status"]),
                expected_status_after=str(after["status"]),
                changed_definition_ids=changed,
            )
        )
        changed_definition_ids.update(changed)
        bindings.append(
            {
                "provenance": record.to_dict(),
                "status_before": before,
                "expected_status_after": after,
            }
        )
    impacts.sort(key=lambda item: (item.installation_id, item.pack_id))
    bindings.sort(key=lambda item: str(item["provenance"]["installation_id"]))
    return tuple(impacts), tuple(bindings), tuple(sorted(changed_definition_ids))


def _operation_targets(
    workspace: MeaningWorkspace,
    operation: LifecycleOperation,
) -> tuple[set[str], set[str], set[str]]:
    node_by_id = {node.id: node for node in workspace.nodes}
    question_by_id = {question.id: question for question in workspace.questions}
    measure_by_id = {measure.id: measure for measure in workspace.attributes}
    nodes: set[str] = set()
    questions: set[str] = set()
    measures: set[str] = set()

    if operation.kind in {
        LifecycleOperationKind.UPDATE_NODE,
        LifecycleOperationKind.ARCHIVE_NODE,
        LifecycleOperationKind.RESTORE_NODE,
        LifecycleOperationKind.CLONE_SUBTREE,
    }:
        if operation.target_id not in node_by_id:
            raise ValueError(f"unknown workspace node: {operation.target_id}")
        if operation.kind in {
            LifecycleOperationKind.ARCHIVE_NODE,
            LifecycleOperationKind.RESTORE_NODE,
            LifecycleOperationKind.CLONE_SUBTREE,
        } or (
            operation.kind is LifecycleOperationKind.UPDATE_NODE
            and "parent_id" in operation.changes
        ):
            nodes.update(descendant_node_ids(workspace, operation.target_id, include_archived=True))
        else:
            nodes.add(operation.target_id)
        questions.update(
            question.id for question in workspace.questions if question.node_id in nodes
        )
        measures.update(
            contribution.attribute_id
            for question in workspace.questions
            if question.id in questions
            for contribution in question.contributions
        )
    elif operation.kind in {
        LifecycleOperationKind.UPDATE_MEASURE,
        LifecycleOperationKind.ARCHIVE_MEASURE,
        LifecycleOperationKind.RESTORE_MEASURE,
    }:
        if operation.target_id not in measure_by_id:
            raise ValueError(f"unknown scoped measure: {operation.target_id}")
        measures.add(operation.target_id)
        questions.update(
            question.id
            for question in workspace.questions
            if any(
                contribution.attribute_id == operation.target_id
                for contribution in question.contributions
            )
        )
        nodes.update(question_by_id[item].node_id for item in questions)
    else:
        if operation.target_id not in question_by_id:
            raise ValueError(f"unknown workspace question: {operation.target_id}")
        question = question_by_id[operation.target_id]
        questions.add(question.id)
        nodes.add(question.node_id)
        measures.update(item.attribute_id for item in question.contributions)
    return nodes, questions, measures


def _candidate_workspace(
    workspace: MeaningWorkspace,
    operation: LifecycleOperation,
) -> tuple[MeaningWorkspace, TemplateApplyResult | None]:
    clone: TemplateApplyResult | None = None
    if operation.kind is LifecycleOperationKind.UPDATE_NODE:
        candidate = _update_node(workspace, operation)
    elif operation.kind is LifecycleOperationKind.ARCHIVE_NODE:
        candidate = _archive_nodes(workspace, operation.target_id, archived=True)
    elif operation.kind is LifecycleOperationKind.RESTORE_NODE:
        candidate = _archive_nodes(workspace, operation.target_id, archived=False)
    elif operation.kind is LifecycleOperationKind.UPDATE_MEASURE:
        candidate = _update_measure(workspace, operation)
    elif operation.kind is LifecycleOperationKind.ARCHIVE_MEASURE:
        candidate = _set_measure_archived(workspace, operation.target_id, archived=True)
    elif operation.kind is LifecycleOperationKind.RESTORE_MEASURE:
        candidate = _set_measure_archived(workspace, operation.target_id, archived=False)
    elif operation.kind is LifecycleOperationKind.UPDATE_QUESTION:
        candidate = _update_question(workspace, operation)
    elif operation.kind is LifecycleOperationKind.ARCHIVE_QUESTION:
        candidate = _set_question_active(workspace, operation.target_id, active=False)
    elif operation.kind is LifecycleOperationKind.RESTORE_QUESTION:
        candidate = _set_question_active(workspace, operation.target_id, active=True)
    else:
        parent_id = operation.options.get("parent_id")
        title = operation.options.get("title")
        clone = clone_workspace_subtree(
            workspace,
            node_id=operation.target_id,
            parent_id=str(parent_id) if parent_id is not None else None,
            title=str(title) if title is not None else None,
        )
        candidate = clone.workspace
    return candidate, clone


@dataclass(frozen=True)
class _CandidateImpactTargets:
    """Separate displayed definition impact from history and pack bindings."""

    node_ids: set[str]
    question_ids: set[str]
    measure_ids: set[str]
    history_node_ids: set[str]
    history_measure_ids: set[str]
    scorecard_node_ids: set[str]
    pack_node_ids: set[str]
    pack_measure_ids: set[str]
    pack_question_ids: set[str]


def _candidate_impact_targets(
    workspace: MeaningWorkspace,
    candidate: MeaningWorkspace,
    operation: LifecycleOperation,
    clone: TemplateApplyResult | None,
    *,
    current_nodes: set[str],
    current_questions: set[str],
    current_measures: set[str],
) -> _CandidateImpactTargets:
    """Return canonical definition, personal-history, and scorecard impact IDs.

    Definition moves retain stable IDs, so their pre-operation and candidate
    locations are unioned. A clone is different: only its newly allocated
    definition IDs participate, preventing source history from being described
    as copied, while its destination ancestry still binds scorecard snapshots.
    """

    if operation.kind is LifecycleOperationKind.CLONE_SUBTREE and clone is not None:
        nodes = set(clone.preview.node_id_map.values())
        questions = set(clone.preview.question_id_map.values())
        measures = {
            contribution.attribute_id
            for question in candidate.questions
            if question.id in questions
            for contribution in question.contributions
        }
        created_measures = set(clone.preview.attribute_id_map.values()) - set(
            clone.preview.reused_attribute_ids
        )
        scorecard_nodes = _ancestor_ids(candidate, nodes)
        return _CandidateImpactTargets(
            node_ids=nodes,
            question_ids=questions,
            measure_ids=measures,
            history_node_ids=nodes,
            history_measure_ids=set(),
            scorecard_node_ids=scorecard_nodes,
            pack_node_ids=nodes,
            pack_measure_ids=created_measures,
            pack_question_ids=questions,
        )

    candidate_nodes, candidate_questions, candidate_measures = _operation_targets(
        candidate, operation
    )
    definition_nodes = current_nodes | candidate_nodes
    questions = current_questions | candidate_questions
    measures = current_measures | candidate_measures
    scorecard_nodes = _ancestor_ids(workspace, current_nodes) | _ancestor_ids(
        candidate, candidate_nodes
    )
    return _CandidateImpactTargets(
        node_ids=definition_nodes | scorecard_nodes,
        question_ids=questions,
        measure_ids=measures,
        history_node_ids=definition_nodes,
        history_measure_ids=measures,
        scorecard_node_ids=scorecard_nodes,
        pack_node_ids=definition_nodes,
        pack_measure_ids=measures,
        pack_question_ids=questions,
    )


def preview_lifecycle_operation(
    workspace: MeaningWorkspace,
    responses: WorkspaceResponses,
    operation: LifecycleOperation | dict[str, Any],
    *,
    follow_through: WorkspaceFollowThrough | None = None,
    snapshots: tuple[tuple[WorkspaceSnapshot, str], ...] = (),
) -> LifecycleMutationPreview:
    workspace = parse_workspace(workspace.to_dict())
    resolved = parse_lifecycle_operation(operation) if isinstance(operation, dict) else operation
    current_nodes, current_questions, current_measures = _operation_targets(workspace, resolved)
    clone: TemplateApplyResult | None = None
    candidate_valid = True
    try:
        candidate, clone = _candidate_workspace(workspace, resolved)
    except ValueError:
        # Preserve the existing preview-before-blocker behavior. Apply repeats
        # candidate validation after the exact state binding succeeds.
        candidate = workspace
        candidate_valid = False
    if candidate_valid:
        targets = _candidate_impact_targets(
            workspace,
            candidate,
            resolved,
            clone,
            current_nodes=current_nodes,
            current_questions=current_questions,
            current_measures=current_measures,
        )
    else:
        targets = _CandidateImpactTargets(
            node_ids=current_nodes,
            question_ids=current_questions,
            measure_ids=current_measures,
            history_node_ids=current_nodes,
            history_measure_ids=current_measures,
            scorecard_node_ids=_ancestor_ids(workspace, current_nodes),
            pack_node_ids=current_nodes,
            pack_measure_ids=current_measures,
            pack_question_ids=current_questions,
        )
    impact = collect_definition_impact(
        workspace,
        responses,
        node_ids=targets.history_node_ids,
        question_ids=targets.question_ids,
        measure_ids=targets.history_measure_ids,
        follow_through=follow_through,
        scorecard_node_ids=targets.scorecard_node_ids,
    )
    relevant_snapshots = collect_relevant_snapshot_bindings(impact, snapshots)
    snapshot_bindings = tuple(
        (snapshot.snapshot_id, content_sha256) for snapshot, content_sha256 in relevant_snapshots
    )
    snapshot_inventory_fingerprint = (
        hashlib.sha256(_canonical_json(snapshot_bindings).encode("utf-8")).hexdigest().upper()
    )
    pack_impacts, pack_bindings, changed_definition_ids = collect_installed_pack_impact(
        workspace,
        candidate,
        affected_node_ids=targets.pack_node_ids,
        affected_measure_ids=targets.pack_measure_ids,
        affected_question_ids=targets.pack_question_ids,
    )
    current_responses = impact.current_answered_question_ids
    warnings: list[str] = []
    backup_recommended = resolved.kind in {
        LifecycleOperationKind.UPDATE_MEASURE,
        LifecycleOperationKind.ARCHIVE_MEASURE,
        LifecycleOperationKind.UPDATE_QUESTION,
        LifecycleOperationKind.ARCHIVE_NODE,
        LifecycleOperationKind.ARCHIVE_QUESTION,
    }
    if current_responses:
        warnings.append(
            f"{len(current_responses)} currently answered question(s) are associated "
            "with this change."
        )
    if impact.answer_event_count:
        warnings.append(
            f"{impact.answer_event_count} historical answer event(s) will remain linked "
            "to stable question IDs."
        )
    if impact.review_session_count:
        warnings.append(
            f"{impact.review_session_count} historical review session(s) reference "
            "affected questions."
        )
    if impact.affected_follow_through_record_ids:
        warnings.append(
            f"{len(impact.affected_follow_through_record_ids)} follow-through record(s) "
            "remain linked to "
            "stable historical definition IDs."
        )
    if impact.linked_baseline_snapshot_ids or impact.linked_follow_up_snapshot_ids:
        warnings.append("Linked immutable baseline and follow-up snapshots remain preserved.")
    if relevant_snapshots:
        warnings.append(
            f"{len(relevant_snapshots)} relevant immutable snapshot(s) remain preserved."
        )
    if pack_impacts:
        warnings.append(f"{len(pack_impacts)} installed-pack provenance record(s) may be affected.")
    if resolved.kind is LifecycleOperationKind.UPDATE_MEASURE:
        semantic_fields = {"concept_id", "low_label", "high_label", "title", "group", "description"}
        if semantic_fields & set(resolved.changes):
            warnings.append(
                "This edit changes how an existing scoped measure is presented or interpreted."
            )
    if resolved.kind is LifecycleOperationKind.ARCHIVE_MEASURE:
        blockers = [
            question.id
            for question in workspace.questions
            if question.active
            and any(
                contribution.attribute_id == resolved.target_id
                for contribution in question.contributions
            )
        ]
        if blockers:
            warnings.append("Archive is blocked by live questions: " + ", ".join(sorted(blockers)))
    if resolved.kind is LifecycleOperationKind.UPDATE_QUESTION and {
        "contributions",
        "subject_scope",
        "temporal_class",
        "review_cadence_days",
    } & set(resolved.changes):
        warnings.append("This edit can change score meaning, review queues, or freshness metadata.")
    if resolved.kind is LifecycleOperationKind.CLONE_SUBTREE:
        warnings.append(
            "Cloning copies definitions only; answers, events, sessions, and snapshots "
            "are not copied."
        )
    backup_recommended = backup_recommended or bool(impact.affected_follow_through_record_ids)
    structural_warning_codes = tuple(
        code
        for code, present in (
            ("affected-current-answers", bool(current_responses)),
            ("affected-answer-history", bool(impact.answer_event_count)),
            ("affected-review-history", bool(impact.review_session_count)),
            ("affected-follow-through", bool(impact.affected_follow_through_record_ids)),
            ("affected-immutable-snapshots", bool(relevant_snapshots)),
            ("installed-pack-user-divergence", bool(pack_impacts)),
        )
        if present
    )
    structural_blocker_codes = (
        ("archive-live-question",)
        if resolved.kind is LifecycleOperationKind.ARCHIVE_MEASURE
        and any(
            question.active
            and any(
                contribution.attribute_id == resolved.target_id
                for contribution in question.contributions
            )
            for question in workspace.questions
        )
        else ()
    )
    return LifecycleMutationPreview(
        workspace_id=workspace.id,
        workspace_revision=workspace.revision,
        responses_revision=responses.revision,
        operation=resolved,
        affected_node_ids=tuple(sorted(targets.node_ids)),
        affected_question_ids=tuple(sorted(targets.question_ids)),
        affected_measure_ids=tuple(sorted(targets.measure_ids)),
        current_response_question_ids=current_responses,
        historical_event_count=impact.answer_event_count,
        historical_session_count=impact.review_session_count,
        affected_scorecard_node_ids=impact.affected_scorecard_node_ids,
        affected_review_question_ids=impact.affected_review_question_ids,
        affected_review_queues=impact.affected_review_queues,
        follow_through_revision=(follow_through.revision if follow_through is not None else None),
        affected_follow_through_record_ids=impact.affected_follow_through_record_ids,
        affected_follow_through_event_count=impact.affected_follow_through_event_count,
        linked_baseline_snapshot_ids=impact.linked_baseline_snapshot_ids,
        linked_follow_up_snapshot_ids=impact.linked_follow_up_snapshot_ids,
        affected_snapshot_ids=tuple(
            snapshot.snapshot_id for snapshot, _content_sha256 in relevant_snapshots
        ),
        snapshot_inventory_fingerprint=snapshot_inventory_fingerprint,
        installed_pack_impacts=pack_impacts,
        changed_definition_ids=changed_definition_ids,
        structural_warning_codes=structural_warning_codes,
        structural_blocker_codes=structural_blocker_codes,
        warnings=tuple(warnings),
        backup_recommended=backup_recommended,
        reversible_by_restore=resolved.kind
        in {
            LifecycleOperationKind.ARCHIVE_NODE,
            LifecycleOperationKind.RESTORE_NODE,
            LifecycleOperationKind.ARCHIVE_QUESTION,
            LifecycleOperationKind.RESTORE_QUESTION,
            LifecycleOperationKind.ARCHIVE_MEASURE,
            LifecycleOperationKind.RESTORE_MEASURE,
        },
        fingerprint=_fingerprint(
            workspace,
            responses,
            resolved,
            question_ids=targets.question_ids,
            follow_through=follow_through,
            affected_follow_through_record_ids=set(impact.affected_follow_through_record_ids),
            snapshot_bindings=snapshot_bindings,
            pack_bindings=pack_bindings,
        ),
    )


def _replace_node(workspace: MeaningWorkspace, target_id: str, **changes: Any) -> MeaningWorkspace:
    nodes = tuple(
        replace(node, **changes) if node.id == target_id else node for node in workspace.nodes
    )
    return parse_workspace(replace(workspace, nodes=nodes).to_dict())


def _update_node(workspace: MeaningWorkspace, operation: LifecycleOperation) -> MeaningWorkspace:
    allowed = {"title", "description", "order", "parent_id"}
    unknown = sorted(set(operation.changes) - allowed)
    if unknown:
        raise ValueError("unsupported node changes: " + ", ".join(unknown))
    node_by_id = {node.id: node for node in workspace.nodes}
    node = node_by_id[operation.target_id]
    if node.kind is NodeKind.HUMAN and "parent_id" in operation.changes:
        raise ValueError("the human root cannot be moved")
    if operation.target_id in _PROTECTED_NODE_IDS and "parent_id" in operation.changes:
        raise ValueError("protected system nodes cannot be moved")
    changes = dict(operation.changes)
    if "title" in changes:
        title = str(changes["title"]).strip()
        if not title:
            raise ValueError("node title must not be empty")
        changes["title"] = title
    if "description" in changes:
        changes["description"] = str(changes["description"]).strip()
    if "order" in changes:
        changes["order"] = int(changes["order"])
    if "parent_id" in changes:
        parent_id = changes["parent_id"]
        if not isinstance(parent_id, str) or parent_id not in node_by_id:
            raise ValueError("node parent_id must reference an existing node")
    candidate = _replace_node(workspace, operation.target_id, **changes)
    _validate_question_scopes(candidate)
    return candidate


def _validate_question_scopes(workspace: MeaningWorkspace) -> None:
    """Reject moves that silently make an existing question semantically invalid."""
    attributes = {attribute.id: attribute for attribute in workspace.attributes}
    for question in workspace.questions:
        required_scope = required_scope_for_node(workspace, question.node_id)
        if required_scope is not None and question.subject_scope is not required_scope:
            raise ValueError("question scope does not match its destination node")
        for contribution in question.contributions:
            attribute = attributes[contribution.attribute_id]
            class_scope = scope_for_attribute_class(attribute.attribute_class)
            if (
                attribute.subject_scope is not question.subject_scope
                or class_scope is not question.subject_scope
            ):
                raise ValueError("question contribution scope does not match the target measure")


def _archive_nodes(
    workspace: MeaningWorkspace,
    target_id: str,
    *,
    archived: bool,
) -> MeaningWorkspace:
    node_by_id = {node.id: node for node in workspace.nodes}
    target = node_by_id[target_id]
    if target.kind is NodeKind.HUMAN or target_id in _PROTECTED_NODE_IDS:
        raise ValueError("protected root and system nodes cannot be archived")
    ids = set(descendant_node_ids(workspace, target_id, include_archived=True))
    nodes = tuple(
        replace(node, archived=archived) if node.id in ids else node for node in workspace.nodes
    )
    return parse_workspace(replace(workspace, nodes=nodes).to_dict())


def _update_measure(workspace: MeaningWorkspace, operation: LifecycleOperation) -> MeaningWorkspace:
    allowed = {"title", "group", "description", "order", "concept_id", "low_label", "high_label"}
    unknown = sorted(set(operation.changes) - allowed)
    if unknown:
        raise ValueError("unsupported measure changes: " + ", ".join(unknown))
    changes = dict(operation.changes)
    for key in {"title", "group", "concept_id", "low_label", "high_label"} & set(changes):
        value = str(changes[key]).strip()
        if not value:
            raise ValueError(f"measure {key} must not be empty")
        changes[key] = value
    if "description" in changes:
        changes["description"] = str(changes["description"]).strip()
    if "order" in changes:
        changes["order"] = int(changes["order"])
    attributes = tuple(
        replace(attribute, **changes) if attribute.id == operation.target_id else attribute
        for attribute in workspace.attributes
    )
    return parse_workspace(replace(workspace, attributes=attributes).to_dict())


def _set_measure_archived(
    workspace: MeaningWorkspace,
    target_id: str,
    *,
    archived: bool,
) -> MeaningWorkspace:
    if archived:
        blockers = sorted(
            question.id
            for question in workspace.questions
            if question.active
            and any(
                contribution.attribute_id == target_id for contribution in question.contributions
            )
        )
        if blockers:
            raise ValueError(
                "cannot archive scoped measure while live questions reference it: "
                + ", ".join(blockers)
            )
    attributes = tuple(
        replace(attribute, archived=archived) if attribute.id == target_id else attribute
        for attribute in workspace.attributes
    )
    return parse_workspace(replace(workspace, attributes=attributes).to_dict())


def _parse_contributions(raw: object) -> tuple[AttributeContribution, ...]:
    if not isinstance(raw, list) or not raw:
        raise ValueError("question contributions must be a non-empty array")
    result = []
    for index, item in enumerate(raw):
        if not isinstance(item, dict):
            raise ValueError("every question contribution must be an object")
        result.append(
            AttributeContribution(
                attribute_id=str(item["attribute_id"]),
                true_points=float(item["true_points"]),
                false_points=float(item["false_points"]),
                role=ContributionRole(
                    item.get(
                        "role",
                        ContributionRole.PRIMARY.value
                        if index == 0
                        else ContributionRole.SECONDARY.value,
                    )
                ),
                rationale=str(item.get("rationale", "")).strip(),
                true_explanation=str(item.get("true_explanation", "")).strip(),
                false_explanation=str(item.get("false_explanation", "")).strip(),
            )
        )
    return tuple(result)


def _update_question(
    workspace: MeaningWorkspace, operation: LifecycleOperation
) -> MeaningWorkspace:
    allowed = {
        "node_id",
        "text",
        "description",
        "order",
        "tags",
        "subject_scope",
        "temporal_class",
        "review_cadence_days",
        "true_answer_text",
        "false_answer_text",
        "contributions",
    }
    unknown = sorted(set(operation.changes) - allowed)
    if unknown:
        raise ValueError("unsupported question changes: " + ", ".join(unknown))
    question = next(item for item in workspace.questions if item.id == operation.target_id)
    changes = dict(operation.changes)
    if "text" in changes:
        text = str(changes["text"]).strip()
        if not text:
            raise ValueError("question text must not be empty")
        changes["text"] = text
    for key in {"description", "true_answer_text", "false_answer_text"} & set(changes):
        changes[key] = str(changes[key]).strip()
    if "order" in changes:
        changes["order"] = int(changes["order"])
    if "tags" in changes:
        if not isinstance(changes["tags"], list):
            raise ValueError("question tags must be an array")
        changes["tags"] = tuple(
            sorted({str(item).strip() for item in changes["tags"] if str(item).strip()})
        )
    if "subject_scope" in changes:
        changes["subject_scope"] = SubjectScope(str(changes["subject_scope"]))
    if "temporal_class" in changes:
        changes["temporal_class"] = TemporalClass(str(changes["temporal_class"]))
    if "review_cadence_days" in changes:
        cadence = changes["review_cadence_days"]
        changes["review_cadence_days"] = int(cadence) if cadence is not None else None
    if "contributions" in changes:
        changes["contributions"] = _parse_contributions(changes["contributions"])
    candidate_question: WorkspaceQuestion = replace(question, **changes)
    required_scope = required_scope_for_node(workspace, candidate_question.node_id)
    if required_scope is not None and candidate_question.subject_scope is not required_scope:
        raise ValueError("question scope does not match its destination node")
    attribute_by_id = {attribute.id: attribute for attribute in workspace.attributes}
    for contribution in candidate_question.contributions:
        attribute = attribute_by_id.get(contribution.attribute_id)
        if attribute is None:
            raise ValueError(f"unknown scoped measure: {contribution.attribute_id}")
        if attribute.archived:
            raise ValueError(f"question cannot target archived scoped measure: {attribute.id}")
        class_scope = scope_for_attribute_class(attribute.attribute_class)
        if (
            attribute.subject_scope is not candidate_question.subject_scope
            or class_scope is not candidate_question.subject_scope
        ):
            raise ValueError("question contribution scope does not match the target measure")
    questions = tuple(
        candidate_question if item.id == question.id else item for item in workspace.questions
    )
    return parse_workspace(replace(workspace, questions=questions).to_dict())


def _set_question_active(
    workspace: MeaningWorkspace,
    target_id: str,
    *,
    active: bool,
) -> MeaningWorkspace:
    question = next(item for item in workspace.questions if item.id == target_id)
    if active:
        node = next(item for item in workspace.nodes if item.id == question.node_id)
        if node.archived:
            raise ValueError("cannot restore a question beneath an archived node")
    questions = tuple(
        replace(item, active=active) if item.id == target_id else item
        for item in workspace.questions
    )
    return parse_workspace(replace(workspace, questions=questions).to_dict())


def apply_lifecycle_operation(
    workspace: MeaningWorkspace,
    responses: WorkspaceResponses,
    operation: LifecycleOperation | dict[str, Any],
    *,
    expected_revision: int,
    preview_fingerprint: str,
    follow_through: WorkspaceFollowThrough | None = None,
    snapshots: tuple[tuple[WorkspaceSnapshot, str], ...] = (),
) -> LifecycleApplyResult:
    workspace = parse_workspace(workspace.to_dict())
    if workspace.revision != expected_revision:
        raise LifecycleConflictError(
            f"workspace revision conflict: expected {expected_revision}, found {workspace.revision}"
        )
    resolved = parse_lifecycle_operation(operation) if isinstance(operation, dict) else operation
    preview = preview_lifecycle_operation(
        workspace,
        responses,
        resolved,
        follow_through=follow_through,
        snapshots=snapshots,
    )
    if preview.fingerprint != preview_fingerprint:
        raise LifecycleConflictError("lifecycle preview is stale or does not match this operation")
    if resolved.kind in {
        LifecycleOperationKind.ARCHIVE_NODE,
        LifecycleOperationKind.ARCHIVE_QUESTION,
    }:
        active_sessions = [
            session
            for session in responses.review_sessions
            if session.status is ReviewSessionStatus.ACTIVE
            and set(session.question_ids) & set(preview.affected_question_ids)
        ]
        if active_sessions:
            raise ValueError(
                "active review session "
                f"{active_sessions[0].id} references this archive target; "
                "complete or abandon it first"
            )

    candidate, clone = _candidate_workspace(workspace, resolved)
    return LifecycleApplyResult(workspace=candidate, preview=preview, clone=clone)


def search_workspace(
    workspace: MeaningWorkspace,
    responses: WorkspaceResponses,
    *,
    query: str = "",
    entity_types: tuple[str, ...] = (),
    subject_scopes: tuple[str, ...] = (),
    archived: bool | None = None,
    answer_states: tuple[str, ...] = (),
    review_statuses: tuple[str, ...] = (),
    node_id: str | None = None,
    concept_id: str | None = None,
    as_of: str | None = None,
    follow_through: WorkspaceFollowThrough | None = None,
    follow_statuses: tuple[str, ...] = (),
    follow_record_types: tuple[str, ...] = (),
) -> tuple[WorkspaceSearchResult, ...]:
    workspace = parse_workspace(workspace.to_dict())
    normalized_query = " ".join(query.casefold().split())
    type_filter = set(entity_types)
    scope_filter = set(subject_scopes)
    answer_filter = set(answer_states)
    review_filter = set(review_statuses)
    follow_status_filter = set(follow_statuses)
    follow_type_filter = set(follow_record_types)
    scope_ids = (
        set(descendant_node_ids(workspace, node_id, include_archived=True))
        if node_id
        else {node.id for node in workspace.nodes}
    )
    review_states = {
        state.question_id: state
        for state in build_question_review_states(
            workspace,
            responses,
            node_id=node_id,
            as_of=as_of,
            include_inactive=True,
        )
    }
    node_by_id = {node.id: node for node in workspace.nodes}
    results: list[WorkspaceSearchResult] = []

    def relevance(*values: str) -> float:
        if not normalized_query:
            return 1.0
        haystack = " ".join(values).casefold()
        if normalized_query not in haystack:
            return 0.0
        return (
            2.0 if any(value.casefold().startswith(normalized_query) for value in values) else 1.0
        )

    for node in workspace.nodes:
        if node.id not in scope_ids or (type_filter and "node" not in type_filter):
            continue
        if archived is not None and node.archived is not archived:
            continue
        score = relevance(node.title, node.description, node.id, node.kind.value)
        if score:
            results.append(
                WorkspaceSearchResult(
                    entity_type="node",
                    entity_id=node.id,
                    title=node.title,
                    description=node.description,
                    node_id=node.id,
                    node_path=node_path(workspace, node.id),
                    subject_scope=None,
                    concept_id=None,
                    temporal_class=None,
                    archived=node.archived,
                    answer=None,
                    review_status=None,
                    score=score,
                )
            )

    for measure in workspace.attributes:
        if type_filter and "measure" not in type_filter:
            continue
        if archived is not None and measure.archived is not archived:
            continue
        if scope_filter and measure.subject_scope.value not in scope_filter:
            continue
        if concept_id and measure.resolved_concept_id != concept_id:
            continue
        score = relevance(
            measure.title,
            measure.description,
            measure.group,
            measure.resolved_concept_id,
            measure.id,
        )
        if score:
            results.append(
                WorkspaceSearchResult(
                    entity_type="measure",
                    entity_id=measure.id,
                    title=measure.title,
                    description=measure.description,
                    node_id=None,
                    node_path=(),
                    subject_scope=measure.subject_scope.value,
                    concept_id=measure.resolved_concept_id,
                    temporal_class=None,
                    archived=measure.archived,
                    answer=None,
                    review_status=None,
                    score=score,
                )
            )

    for question in workspace.questions:
        if question.node_id not in scope_ids or (type_filter and "question" not in type_filter):
            continue
        node = node_by_id[question.node_id]
        question_archived = node.archived or not question.active
        if archived is not None and question_archived is not archived:
            continue
        if scope_filter and question.subject_scope.value not in scope_filter:
            continue
        answer = responses.values.get(question.id, WorkspaceAnswer.UNANSWERED).value
        state = review_states.get(question.id)
        status = state.status.value if state else None
        if answer_filter and answer not in answer_filter:
            continue
        if review_filter and status not in review_filter:
            continue
        score = relevance(
            question.text,
            question.description,
            " ".join(question.tags),
            question.id,
            question.temporal_class.value,
        )
        if score:
            results.append(
                WorkspaceSearchResult(
                    entity_type="question",
                    entity_id=question.id,
                    title=question.text,
                    description=question.description,
                    node_id=question.node_id,
                    node_path=node_path(workspace, question.node_id),
                    subject_scope=question.subject_scope.value,
                    concept_id=None,
                    temporal_class=question.temporal_class.value,
                    archived=question_archived,
                    answer=answer,
                    review_status=status,
                    score=score,
                )
            )

    if not type_filter or type_filter & {"follow-through", "follow_through", "record"}:
        for record in follow_through.records if follow_through is not None else ():
            if record.node_id not in scope_ids:
                continue
            if archived is True:
                continue
            if follow_status_filter and record.status.value not in follow_status_filter:
                continue
            if follow_type_filter and record.record_type.value not in follow_type_filter:
                continue
            score = relevance(
                record.title,
                record.description,
                record.rationale,
                record.resolution_note,
                " ".join(record.tags),
                record.status.value,
                record.record_type.value,
                record.node_id,
                " ".join(record.linked_attribute_ids),
                " ".join(record.linked_question_ids),
            )
            if score:
                results.append(
                    WorkspaceSearchResult(
                        entity_type="follow-through",
                        entity_id=record.id,
                        title=record.title,
                        description=record.description or record.rationale,
                        node_id=record.node_id,
                        node_path=node_path(workspace, record.node_id),
                        subject_scope=None,
                        concept_id=None,
                        temporal_class=record.record_type.value,
                        archived=False,
                        answer=None,
                        review_status=record.status.value,
                        score=score,
                    )
                )
    return tuple(
        sorted(
            results,
            key=lambda item: (-item.score, item.entity_type, item.title.casefold(), item.entity_id),
        )
    )
