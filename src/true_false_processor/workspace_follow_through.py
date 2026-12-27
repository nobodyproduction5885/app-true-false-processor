from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Final, Protocol, cast

from .schema import SchemaError, validate_workspace_follow_through_document
from .workspace_models import MeaningWorkspace, WorkspaceResponses

FOLLOW_THROUGH_SCHEMA_VERSION: Final = "1.0"
NON_CAUSALITY_NOTICE: Final = (
    "The measure changed after this follow-through record was created. "
    "This observational comparison does not establish causation."
)


class FollowThroughRecordType(StrEnum):
    GOAL = "goal"
    ACTION = "action"
    EXPERIMENT = "experiment"
    OBSERVATION = "observation"


class FollowThroughStatus(StrEnum):
    PLANNED = "planned"
    ACTIVE = "active"
    COMPLETED = "completed"
    ABANDONED = "abandoned"


class FollowThroughEventKind(StrEnum):
    CREATED = "created"
    ACTIVATED = "activated"
    UPDATED = "updated"
    COMPLETED = "completed"
    ABANDONED = "abandoned"
    OBSERVATION_ADDED = "observation_added"
    SNAPSHOT_LINKED = "snapshot_linked"


class FollowThroughOrigin(StrEnum):
    BROWSER = "browser"
    CLI = "cli"
    API = "api"


class LongitudinalDirection(StrEnum):
    RISING = "rising"
    FALLING = "falling"
    STABLE = "stable"
    INSUFFICIENT_COMPARABLE_EVIDENCE = "insufficient_comparable_evidence"


class _SnapshotContext(Protocol):
    @property
    def snapshot_id(self) -> str: ...

    @property
    def created_at(self) -> str: ...

    @property
    def workspace_id(self) -> str: ...

    @property
    def node_id(self) -> str: ...

    @property
    def scorecard(self) -> dict[str, Any]: ...


@dataclass(frozen=True)
class FollowThroughRecord:
    id: str
    record_type: FollowThroughRecordType
    node_id: str
    title: str
    description: str
    status: FollowThroughStatus
    created_at: str
    updated_at: str
    target_date: str | None = None
    linked_attribute_ids: tuple[str, ...] = ()
    linked_question_ids: tuple[str, ...] = ()
    linked_insight_id: str | None = None
    linked_review_session_id: str | None = None
    baseline_snapshot_id: str | None = None
    follow_up_snapshot_id: str | None = None
    rationale: str = ""
    resolution_note: str = ""
    tags: tuple[str, ...] = ()
    linked_review_session_ids: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        normalized = tuple(dict.fromkeys(self.linked_review_session_ids))
        if self.linked_review_session_id is not None:
            if normalized and normalized[0] != self.linked_review_session_id:
                raise ValueError(
                    "linked_review_session_id must match the first plural review-session link"
                )
            if not normalized:
                normalized = (self.linked_review_session_id,)
        object.__setattr__(self, "linked_review_session_ids", normalized)
        object.__setattr__(
            self,
            "linked_review_session_id",
            normalized[0] if len(normalized) == 1 else None,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "record_type": self.record_type.value,
            "node_id": self.node_id,
            "title": self.title,
            "description": self.description,
            "status": self.status.value,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "target_date": self.target_date,
            "linked_attribute_ids": list(self.linked_attribute_ids),
            "linked_question_ids": list(self.linked_question_ids),
            "linked_insight_id": self.linked_insight_id,
            "linked_review_session_ids": list(self.linked_review_session_ids),
            "baseline_snapshot_id": self.baseline_snapshot_id,
            "follow_up_snapshot_id": self.follow_up_snapshot_id,
            "rationale": self.rationale,
            "resolution_note": self.resolution_note,
            "tags": list(self.tags),
        }


@dataclass(frozen=True)
class FollowThroughEvent:
    id: str
    record_id: str
    kind: FollowThroughEventKind
    occurred_at: str
    follow_through_revision: int
    origin: FollowThroughOrigin
    note: str = ""
    previous_status: FollowThroughStatus | None = None
    current_status: FollowThroughStatus | None = None
    snapshot_id: str | None = None
    changed_fields: tuple[str, ...] = ()
    snapshot_scope_node_ids: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        document = {
            "id": self.id,
            "record_id": self.record_id,
            "kind": self.kind.value,
            "occurred_at": self.occurred_at,
            "follow_through_revision": self.follow_through_revision,
            "origin": self.origin.value,
            "note": self.note,
            "previous_status": self.previous_status.value if self.previous_status else None,
            "current_status": self.current_status.value if self.current_status else None,
            "snapshot_id": self.snapshot_id,
            "changed_fields": list(self.changed_fields),
        }
        if self.snapshot_scope_node_ids:
            document["snapshot_scope_node_ids"] = list(self.snapshot_scope_node_ids)
        return document


@dataclass(frozen=True)
class WorkspaceFollowThrough:
    workspace_id: str
    workspace_revision: int
    revision: int
    updated_at: str
    records: tuple[FollowThroughRecord, ...] = ()
    events: tuple[FollowThroughEvent, ...] = ()
    event_history_start_revision: int | None = 1

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": FOLLOW_THROUGH_SCHEMA_VERSION,
            "workspace_id": self.workspace_id,
            "workspace_revision": self.workspace_revision,
            "revision": self.revision,
            "updated_at": self.updated_at,
            "records": [item.to_dict() for item in self.records],
            "events": [item.to_dict() for item in self.events],
            "event_history_start_revision": self.event_history_start_revision,
        }


@dataclass(frozen=True)
class LongitudinalMeasureComparison:
    attribute_id: str
    title: str
    subject_scope: str
    previous_snapshot_id: str
    current_snapshot_id: str
    previous_score: float | None
    current_score: float | None
    score_delta: float | None
    previous_completeness: float
    current_completeness: float
    completeness_delta: float
    previous_freshness: float | None
    current_freshness: float | None
    freshness_delta: float | None
    previous_due_count: int
    current_due_count: int
    due_count_delta: int
    previous_unanswered_count: int
    current_unanswered_count: int
    unanswered_count_delta: int
    previous_evidence_count: int
    current_evidence_count: int
    evidence_count_delta: int
    previous_definition_sha256: str
    current_definition_sha256: str
    comparable: bool
    direction: LongitudinalDirection
    reason: str
    follow_through_record_ids: tuple[str, ...] = ()
    notice: str | None = NON_CAUSALITY_NOTICE
    previous_untracked_count: int = 0
    current_untracked_count: int = 0
    untracked_count_delta: int = 0
    response_events_available: bool = False
    changed_event_count: int | None = None
    reaffirmed_event_count: int | None = None
    cleared_event_count: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "comparison_version": "1.0",
            "attribute_id": self.attribute_id,
            "title": self.title,
            "subject_scope": self.subject_scope,
            "previous_snapshot_id": self.previous_snapshot_id,
            "current_snapshot_id": self.current_snapshot_id,
            "previous_score": self.previous_score,
            "current_score": self.current_score,
            "score_delta": self.score_delta,
            "previous_completeness": self.previous_completeness,
            "current_completeness": self.current_completeness,
            "completeness_delta": self.completeness_delta,
            "previous_freshness": self.previous_freshness,
            "current_freshness": self.current_freshness,
            "freshness_delta": self.freshness_delta,
            "previous_due_count": self.previous_due_count,
            "current_due_count": self.current_due_count,
            "due_count_delta": self.due_count_delta,
            "previous_unanswered_count": self.previous_unanswered_count,
            "current_unanswered_count": self.current_unanswered_count,
            "unanswered_count_delta": self.unanswered_count_delta,
            "previous_untracked_count": self.previous_untracked_count,
            "current_untracked_count": self.current_untracked_count,
            "untracked_count_delta": self.untracked_count_delta,
            "previous_evidence_count": self.previous_evidence_count,
            "current_evidence_count": self.current_evidence_count,
            "evidence_count_delta": self.evidence_count_delta,
            "response_events_available": self.response_events_available,
            "changed_event_count": self.changed_event_count,
            "reaffirmed_event_count": self.reaffirmed_event_count,
            "cleared_event_count": self.cleared_event_count,
            "previous_definition_sha256": self.previous_definition_sha256,
            "current_definition_sha256": self.current_definition_sha256,
            "comparable": self.comparable,
            "direction": self.direction.value,
            "reason": self.reason,
            "follow_through_record_ids": list(self.follow_through_record_ids),
            "notice": self.notice,
        }


def _parse_timestamp(value: str, *, label: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise SchemaError(f"{label} must be a valid ISO 8601 timestamp") from exc
    if parsed.tzinfo is None:
        raise SchemaError(f"{label} must include a timezone")
    return parsed.astimezone(UTC)


def _optional_status(value: Any) -> FollowThroughStatus | None:
    return FollowThroughStatus(str(value)) if value is not None else None


def _validate_event_transition(event: FollowThroughEvent) -> None:
    if event.kind is FollowThroughEventKind.CREATED:
        if (
            event.previous_status is not None
            or event.current_status is not FollowThroughStatus.PLANNED
        ):
            raise SchemaError(f"follow-through event {event.id} has an invalid created transition")
        return

    if event.kind is FollowThroughEventKind.ACTIVATED:
        if (
            event.previous_status is not FollowThroughStatus.PLANNED
            or event.current_status is not FollowThroughStatus.ACTIVE
        ):
            raise SchemaError(
                f"follow-through event {event.id} has an invalid activated transition"
            )
        return

    if event.kind is FollowThroughEventKind.COMPLETED:
        if (
            event.previous_status
            not in {
                FollowThroughStatus.PLANNED,
                FollowThroughStatus.ACTIVE,
            }
            or event.current_status is not FollowThroughStatus.COMPLETED
        ):
            raise SchemaError(
                f"follow-through event {event.id} has an invalid completed transition"
            )
        return

    if event.kind is FollowThroughEventKind.ABANDONED:
        if (
            event.previous_status
            not in {
                FollowThroughStatus.PLANNED,
                FollowThroughStatus.ACTIVE,
            }
            or event.current_status is not FollowThroughStatus.ABANDONED
        ):
            raise SchemaError(
                f"follow-through event {event.id} has an invalid abandoned transition"
            )
        return

    if event.previous_status is None or event.current_status is None:
        raise SchemaError(f"follow-through event {event.id} must preserve its current status")
    if event.previous_status is not event.current_status:
        raise SchemaError(
            f"follow-through event {event.id} changes status through {event.kind.value}"
        )
    if event.kind is FollowThroughEventKind.OBSERVATION_ADDED and not event.note.strip():
        raise SchemaError(f"follow-through event {event.id} observation note must not be empty")
    if event.kind is FollowThroughEventKind.SNAPSHOT_LINKED and event.snapshot_id is None:
        raise SchemaError(f"follow-through event {event.id} must identify a snapshot")


def empty_workspace_follow_through(
    workspace: MeaningWorkspace,
    *,
    updated_at: str,
) -> WorkspaceFollowThrough:
    _parse_timestamp(updated_at, label="follow-through updated_at")
    return WorkspaceFollowThrough(
        workspace_id=workspace.id,
        workspace_revision=workspace.revision,
        revision=1,
        updated_at=updated_at,
    )


def validate_follow_through_snapshot_links(
    follow_through: WorkspaceFollowThrough,
    workspace: MeaningWorkspace,
    snapshots_by_id: Mapping[str, _SnapshotContext],
) -> None:
    """Validate persisted snapshot links against their immutable snapshot context."""

    node_ids = {item.id for item in workspace.nodes}
    link_events = {
        (event.record_id, event.changed_fields[0]): event
        for event in follow_through.events
        if event.kind is FollowThroughEventKind.SNAPSHOT_LINKED and event.changed_fields
    }

    for record in follow_through.records:
        if record.follow_up_snapshot_id is not None and record.baseline_snapshot_id is None:
            raise SchemaError(
                f"follow-through record {record.id} links a follow-up without a baseline"
            )

        linked: list[tuple[str, _SnapshotContext]] = []
        for slot, snapshot_id in (
            ("baseline", record.baseline_snapshot_id),
            ("follow-up", record.follow_up_snapshot_id),
        ):
            if snapshot_id is None:
                continue
            snapshot = snapshots_by_id.get(snapshot_id)
            if snapshot is None:
                raise SchemaError(
                    f"follow-through record {record.id} references unknown {slot} "
                    f"snapshot {snapshot_id}"
                )
            if snapshot.workspace_id != workspace.id:
                raise SchemaError(
                    f"follow-through record {record.id} {slot} snapshot belongs to "
                    "a different workspace"
                )
            field_name = "baseline_snapshot_id" if slot == "baseline" else "follow_up_snapshot_id"
            event = link_events[(record.id, field_name)]
            proof = event.snapshot_scope_node_ids
            if (
                not proof
                or proof[0] != record.node_id
                or snapshot.node_id not in proof
                or workspace.human_id not in proof
                or len(proof) != len(set(proof))
                or not set(proof) <= node_ids
            ):
                raise SchemaError(
                    f"follow-through record {record.id} {slot} snapshot has invalid "
                    "link-time scope provenance"
                )
            linked.append((slot, snapshot))

            snapshot_attribute_ids = {
                str(item["attribute_id"])
                for item in snapshot.scorecard.get("attributes", [])
                if isinstance(item, dict) and "attribute_id" in item
            }
            missing_attributes = sorted(set(record.linked_attribute_ids) - snapshot_attribute_ids)
            if missing_attributes:
                raise SchemaError(
                    f"follow-through record {record.id} {slot} snapshot does not contain "
                    "linked measures: " + ", ".join(missing_attributes)
                )
            snapshot_question_ids = {
                str(evidence["question_id"])
                for attribute in snapshot.scorecard.get("attributes", [])
                if isinstance(attribute, dict)
                for evidence in attribute.get("evidence", [])
                if isinstance(evidence, dict) and "question_id" in evidence
            }
            missing_questions = sorted(set(record.linked_question_ids) - snapshot_question_ids)
            if missing_questions:
                raise SchemaError(
                    f"follow-through record {record.id} {slot} snapshot does not contain "
                    "linked questions: " + ", ".join(missing_questions)
                )

        if len(linked) == 2:
            baseline = linked[0][1]
            follow_up = linked[1][1]
            if baseline.node_id != follow_up.node_id:
                raise SchemaError(
                    f"follow-through record {record.id} baseline and follow-up snapshots "
                    "use different source nodes"
                )
            if _parse_timestamp(
                follow_up.created_at,
                label="follow-up snapshot created_at",
            ) < _parse_timestamp(
                baseline.created_at,
                label="baseline snapshot created_at",
            ):
                raise SchemaError(
                    f"follow-through record {record.id} follow-up snapshot precedes baseline"
                )

    for event in follow_through.events:
        if event.snapshot_id is None:
            continue
        snapshot = snapshots_by_id.get(event.snapshot_id)
        if snapshot is None:
            raise SchemaError(
                f"follow-through event {event.id} references unknown snapshot {event.snapshot_id}"
            )
        if _parse_timestamp(
            event.occurred_at,
            label=f"event {event.id} occurred_at",
        ) < _parse_timestamp(
            snapshot.created_at,
            label=f"snapshot {event.snapshot_id} created_at",
        ):
            raise SchemaError(
                f"follow-through event {event.id} cannot precede snapshot creation "
                f"({event.snapshot_id})"
            )


def snapshot_link_scope_node_ids(
    workspace: MeaningWorkspace,
    *,
    record_node_id: str,
    snapshot_node_id: str,
) -> tuple[str, ...]:
    """Return the deterministic record-to-root ancestry proof for a new link."""

    node_by_id = {item.id: item for item in workspace.nodes}
    result: list[str] = []
    current_id: str | None = record_node_id
    while current_id is not None and current_id not in result:
        result.append(current_id)
        node = node_by_id.get(current_id)
        if node is None:
            raise SchemaError(f"unknown follow-through record node: {current_id}")
        current_id = node.parent_id
    if snapshot_node_id not in result:
        raise SchemaError("snapshot scope does not cover the follow-through record node")
    return tuple(result)


def parse_workspace_follow_through(
    raw: dict[str, Any],
    workspace: MeaningWorkspace,
    *,
    responses: WorkspaceResponses | None = None,
    snapshot_ids: set[str] | frozenset[str] | None = None,
    snapshot_created_at_by_id: Mapping[str, str] | None = None,
    snapshots_by_id: Mapping[str, _SnapshotContext] | None = None,
) -> WorkspaceFollowThrough:
    normalized_raw = dict(raw)
    raw_records = raw.get("records")
    if isinstance(raw_records, list):
        normalized_records: list[Any] = []
        for value in raw_records:
            if not isinstance(value, dict):
                normalized_records.append(value)
                continue
            item = dict(value)
            has_legacy_session_id = "linked_review_session_id" in item
            legacy_session_id = item.pop("linked_review_session_id", None)
            has_plural_session_ids = "linked_review_session_ids" in item
            plural_session_ids = item.get("linked_review_session_ids")
            if has_legacy_session_id and not has_plural_session_ids:
                item["linked_review_session_ids"] = (
                    [legacy_session_id] if legacy_session_id is not None else []
                )
            elif (
                legacy_session_id is not None
                and isinstance(plural_session_ids, list)
                and (not plural_session_ids or plural_session_ids[0] != legacy_session_id)
            ):
                raise SchemaError("singular and plural review-session links conflict")
            normalized_records.append(item)
        normalized_raw["records"] = normalized_records
    raw_events = raw.get("events")
    if isinstance(raw_events, list):
        normalized_events: list[Any] = []
        for value in raw_events:
            if not isinstance(value, dict):
                normalized_events.append(value)
                continue
            item = dict(value)
            changed_fields = item.get("changed_fields")
            if isinstance(changed_fields, list):
                item["changed_fields"] = [
                    "linked_review_session_ids" if field == "linked_review_session_id" else field
                    for field in changed_fields
                ]
            normalized_events.append(item)
        normalized_raw["events"] = normalized_events
    validate_workspace_follow_through_document(normalized_raw)
    raw = normalized_raw
    if raw["workspace_id"] != workspace.id:
        raise SchemaError("follow-through workspace_id does not match workspace")
    if int(raw["workspace_revision"]) > workspace.revision:
        raise SchemaError("follow-through references a future workspace revision")

    node_ids = {item.id for item in workspace.nodes}
    attribute_ids = {item.id for item in workspace.attributes}
    question_ids = {item.id for item in workspace.questions}
    review_session_ids = (
        {item.id for item in responses.review_sessions} if responses is not None else set()
    )
    has_snapshot_context = (
        snapshot_ids is not None
        or snapshot_created_at_by_id is not None
        or snapshots_by_id is not None
    )
    known_snapshot_ids = set(snapshot_ids or ())
    if snapshot_created_at_by_id is not None:
        known_snapshot_ids.update(snapshot_created_at_by_id)
    if snapshots_by_id is not None:
        known_snapshot_ids.update(snapshots_by_id)

    records: list[FollowThroughRecord] = []
    record_ids: set[str] = set()
    for item in raw["records"]:
        record_id = str(item["id"])
        if record_id in record_ids:
            raise SchemaError(f"duplicate follow-through record id: {record_id}")
        record_ids.add(record_id)
        node_id = str(item["node_id"])
        if node_id not in node_ids:
            raise SchemaError(
                f"follow-through record {record_id} references unknown node {node_id}"
            )
        linked_attributes = tuple(str(value) for value in item["linked_attribute_ids"])
        unknown_attributes = sorted(set(linked_attributes) - attribute_ids)
        if unknown_attributes:
            raise SchemaError(
                f"follow-through record {record_id} references unknown measures: "
                + ", ".join(unknown_attributes)
            )
        linked_questions = tuple(str(value) for value in item["linked_question_ids"])
        unknown_questions = sorted(set(linked_questions) - question_ids)
        if unknown_questions:
            raise SchemaError(
                f"follow-through record {record_id} references unknown questions: "
                + ", ".join(unknown_questions)
            )
        linked_review_sessions = tuple(str(value) for value in item["linked_review_session_ids"])
        if responses is not None:
            unknown_review_sessions = sorted(set(linked_review_sessions) - review_session_ids)
            if unknown_review_sessions:
                raise SchemaError(
                    f"follow-through record {record_id} references unknown review sessions: "
                    + ", ".join(unknown_review_sessions)
                )
        baseline_snapshot_id = item["baseline_snapshot_id"]
        follow_up_snapshot_id = item["follow_up_snapshot_id"]
        if has_snapshot_context:
            for label, value in (
                ("baseline", baseline_snapshot_id),
                ("follow-up", follow_up_snapshot_id),
            ):
                if value is not None and str(value) not in known_snapshot_ids:
                    raise SchemaError(
                        f"follow-through record {record_id} references unknown {label} "
                        f"snapshot {value}"
                    )
        created_at = str(item["created_at"])
        updated_at = str(item["updated_at"])
        if _parse_timestamp(updated_at, label=f"record {record_id} updated_at") < _parse_timestamp(
            created_at,
            label=f"record {record_id} created_at",
        ):
            raise SchemaError(f"follow-through record {record_id} updated_at precedes created_at")
        title = str(item["title"]).strip()
        if not title:
            raise SchemaError(f"follow-through record {record_id} title must not be blank")
        records.append(
            FollowThroughRecord(
                id=record_id,
                record_type=FollowThroughRecordType(item["record_type"]),
                node_id=node_id,
                title=title,
                description=str(item["description"]),
                status=FollowThroughStatus(item["status"]),
                created_at=created_at,
                updated_at=updated_at,
                target_date=str(item["target_date"]) if item["target_date"] is not None else None,
                linked_attribute_ids=linked_attributes,
                linked_question_ids=linked_questions,
                linked_insight_id=(
                    str(item["linked_insight_id"])
                    if item["linked_insight_id"] is not None
                    else None
                ),
                linked_review_session_ids=linked_review_sessions,
                baseline_snapshot_id=(
                    str(baseline_snapshot_id) if baseline_snapshot_id is not None else None
                ),
                follow_up_snapshot_id=(
                    str(follow_up_snapshot_id) if follow_up_snapshot_id is not None else None
                ),
                rationale=str(item["rationale"]),
                resolution_note=str(item["resolution_note"]),
                tags=tuple(str(value) for value in item["tags"]),
            )
        )

    event_history_start = raw["event_history_start_revision"]
    event_history_start_revision = (
        int(event_history_start) if event_history_start is not None else None
    )
    revision = int(raw["revision"])
    if event_history_start_revision is not None and event_history_start_revision > revision:
        raise SchemaError("follow-through event history starts at a future revision")

    events: list[FollowThroughEvent] = []
    event_ids: set[str] = set()
    previous_revision = event_history_start_revision or 1
    previous_occurred_at: datetime | None = None
    latest_status_by_record: dict[str, FollowThroughStatus] = {}
    created_records: set[str] = set()
    record_by_id = {item.id: item for item in records}
    snapshot_links: dict[str, dict[str, str]] = {}
    latest_mutation_at: dict[str, str] = {}
    for item in raw["events"]:
        event_id = str(item["id"])
        if event_id in event_ids:
            raise SchemaError(f"duplicate follow-through event id: {event_id}")
        event_ids.add(event_id)
        record_id = str(item["record_id"])
        if record_id not in record_ids:
            raise SchemaError(
                f"follow-through event {event_id} references unknown record {record_id}"
            )
        event_revision = int(item["follow_through_revision"])
        if event_revision <= previous_revision:
            raise SchemaError("follow-through event revisions must be strictly increasing")
        if event_revision > revision:
            raise SchemaError(f"follow-through event {event_id} references a future revision")
        previous_revision = event_revision
        event = FollowThroughEvent(
            id=event_id,
            record_id=record_id,
            kind=FollowThroughEventKind(item["kind"]),
            occurred_at=str(item["occurred_at"]),
            follow_through_revision=event_revision,
            origin=FollowThroughOrigin(item["origin"]),
            note=str(item["note"]),
            previous_status=_optional_status(item["previous_status"]),
            current_status=_optional_status(item["current_status"]),
            snapshot_id=str(item["snapshot_id"]) if item["snapshot_id"] is not None else None,
            changed_fields=tuple(str(value) for value in item["changed_fields"]),
            snapshot_scope_node_ids=tuple(
                str(value) for value in item.get("snapshot_scope_node_ids", [])
            ),
        )
        occurred_at = _parse_timestamp(event.occurred_at, label=f"event {event_id} occurred_at")
        if previous_occurred_at is not None and occurred_at < previous_occurred_at:
            raise SchemaError("follow-through event timestamps must be chronological")
        previous_occurred_at = occurred_at
        _validate_event_transition(event)
        if event.kind is not FollowThroughEventKind.SNAPSHOT_LINKED:
            if event.snapshot_id is not None:
                raise SchemaError(f"follow-through event {event_id} may not identify a snapshot")
            if event.snapshot_scope_node_ids:
                raise SchemaError(
                    f"follow-through event {event_id} may not carry snapshot scope provenance"
                )
        if (
            event.kind
            in {
                FollowThroughEventKind.CREATED,
                FollowThroughEventKind.ACTIVATED,
                FollowThroughEventKind.OBSERVATION_ADDED,
            }
            and event.changed_fields
        ):
            raise SchemaError(f"follow-through event {event_id} has unexpected changed fields")
        if event.kind is FollowThroughEventKind.UPDATED:
            if not event.changed_fields:
                raise SchemaError(f"follow-through event {event_id} must identify changed fields")
            if {"baseline_snapshot_id", "follow_up_snapshot_id"} & set(event.changed_fields):
                raise SchemaError(f"follow-through event {event_id} must link snapshots explicitly")
        if event.kind in {
            FollowThroughEventKind.COMPLETED,
            FollowThroughEventKind.ABANDONED,
        }:
            if not event.note.strip():
                raise SchemaError(
                    f"follow-through event {event_id} resolution note must not be empty"
                )
            if event.changed_fields != ("resolution_note",):
                raise SchemaError(
                    f"follow-through event {event_id} must change the resolution note"
                )
        if event.kind is FollowThroughEventKind.OBSERVATION_ADDED:
            if event.snapshot_id is not None:
                raise SchemaError(
                    f"follow-through event {event_id} observation may not link a snapshot"
                )
        if event.kind is FollowThroughEventKind.SNAPSHOT_LINKED:
            if event.changed_fields not in {
                ("baseline_snapshot_id",),
                ("follow_up_snapshot_id",),
            }:
                raise SchemaError(
                    f"follow-through event {event_id} must identify one snapshot slot"
                )
            slot = event.changed_fields[0]
            links = snapshot_links.setdefault(record_id, {})
            if slot in links:
                raise SchemaError(f"follow-through record {record_id} links {slot} more than once")
            if slot == "follow_up_snapshot_id" and "baseline_snapshot_id" not in links:
                raise SchemaError(
                    f"follow-through record {record_id} links a follow-up before its baseline"
                )
            assert event.snapshot_id is not None
            links[slot] = event.snapshot_id
        if event.kind is FollowThroughEventKind.CREATED:
            if record_id in created_records:
                raise SchemaError(f"follow-through record {record_id} has multiple created events")
            record = record_by_id[record_id]
            if event.occurred_at != record.created_at:
                raise SchemaError(
                    f"follow-through record {record_id} creation timestamp does not match its event"
                )
            created_records.add(record_id)
        elif record_id not in created_records:
            raise SchemaError(f"follow-through event {event_id} precedes its record creation")
        prior_status = latest_status_by_record.get(record_id)
        if prior_status is not None and event.previous_status is not prior_status:
            raise SchemaError(
                f"follow-through event {event_id} previous status does not continue prior history"
            )
        if event.current_status is not None:
            latest_status_by_record[record_id] = event.current_status
        if event.kind is not FollowThroughEventKind.OBSERVATION_ADDED:
            latest_mutation_at[record_id] = event.occurred_at
        if has_snapshot_context and event.snapshot_id is not None:
            if event.snapshot_id not in known_snapshot_ids:
                raise SchemaError(
                    f"follow-through event {event_id} references unknown snapshot "
                    f"{event.snapshot_id}"
                )
        if snapshot_created_at_by_id is not None and event.snapshot_id is not None:
            snapshot_created_at = snapshot_created_at_by_id.get(event.snapshot_id)
            if snapshot_created_at is not None and occurred_at < _parse_timestamp(
                snapshot_created_at,
                label=f"snapshot {event.snapshot_id} created_at",
            ):
                raise SchemaError(
                    f"follow-through event {event_id} precedes snapshot "
                    f"{event.snapshot_id} creation"
                )
        events.append(event)

    if created_records != record_ids:
        missing = sorted(record_ids - created_records)
        raise SchemaError(
            "follow-through records are missing created events: " + ", ".join(missing)
        )
    for record_id, final_status in latest_status_by_record.items():
        if record_by_id[record_id].status is not final_status:
            raise SchemaError(
                f"follow-through record {record_id} status does not match its latest event"
            )
    for record in records:
        if latest_mutation_at.get(record.id) != record.updated_at:
            raise SchemaError(
                f"follow-through record {record.id} updated_at does not match event history"
            )
        links = snapshot_links.get(record.id, {})
        for field_name in ("baseline_snapshot_id", "follow_up_snapshot_id"):
            if getattr(record, field_name) != links.get(field_name):
                raise SchemaError(
                    f"follow-through record {record.id} {field_name} does not match event history"
                )

    parsed = WorkspaceFollowThrough(
        workspace_id=str(raw["workspace_id"]),
        workspace_revision=int(raw["workspace_revision"]),
        revision=revision,
        updated_at=str(raw["updated_at"]),
        records=tuple(records),
        events=tuple(events),
        event_history_start_revision=event_history_start_revision,
    )
    _parse_timestamp(parsed.updated_at, label="follow-through updated_at")
    if snapshots_by_id is not None:
        validate_follow_through_snapshot_links(parsed, workspace, snapshots_by_id)
    return parsed


def _canonical_json(value: Any) -> str:
    return json.dumps(value, separators=(",", ":"), sort_keys=True, ensure_ascii=False)


def deterministic_insight_reference(insight: dict[str, Any]) -> str:
    """Return a path-free stable reference for one deterministic scorecard insight."""

    kind = str(insight.get("kind", "")).casefold()
    attribute_ids = sorted(str(item).casefold() for item in insight.get("attribute_ids", []))
    evidence_ids = sorted(str(item).casefold() for item in insight.get("evidence_ids", []))
    attribute = attribute_ids[0] if len(attribute_ids) == 1 else "none"
    evidence = ",".join(evidence_ids) if evidence_ids else "none"
    reference = f"insight:{kind}:{attribute}:{evidence}"
    if len(reference) > 256:
        digest = hashlib.sha256(reference.encode("utf-8")).hexdigest()
        reference = f"insight:{kind}:{attribute}:sha256_{digest}"
    return reference


def measure_definition_sha256(attribute: dict[str, Any]) -> str:
    evidence_rows = []
    for item in attribute.get("evidence", []):
        if not isinstance(item, dict):
            continue
        evidence_rows.append(
            {
                "question_id": item.get("question_id"),
                "node_id": item.get("node_id"),
                "question_text": item.get("question_text"),
                "question_description": item.get("question_description", ""),
                "true_answer_text": item.get("true_answer_text", ""),
                "false_answer_text": item.get("false_answer_text", ""),
                "minimum": item.get("minimum"),
                "maximum": item.get("maximum"),
                "true_points": item.get("true_points"),
                "false_points": item.get("false_points"),
                "role": item.get("role"),
                "rationale": item.get("rationale"),
                "true_explanation": item.get("true_explanation", ""),
                "false_explanation": item.get("false_explanation", ""),
                "subject_scope": item.get("subject_scope"),
                "temporal_class": item.get("temporal_class"),
                "review_cadence_days": item.get("review_cadence_days"),
            }
        )
    payload = {
        "attribute_id": attribute.get("attribute_id"),
        "concept_id": attribute.get("concept_id"),
        "description": attribute.get("description", ""),
        "attribute_class": attribute.get("attribute_class"),
        "subject_scope": attribute.get("subject_scope"),
        "low_label": attribute.get("low_label"),
        "high_label": attribute.get("high_label"),
        "evidence": sorted(evidence_rows, key=lambda item: str(item["question_id"])),
    }
    return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest().upper()


def measure_semantic_sha256(attribute: dict[str, Any]) -> str:
    """Return a source-independent digest of one measure's semantic contract."""

    evidence_rows: list[dict[str, Any]] = []
    for item in attribute.get("evidence", []):
        if not isinstance(item, dict):
            continue
        evidence_rows.append(
            {
                "question_text": item.get("question_text"),
                "question_description": item.get("question_description", ""),
                "true_answer_text": item.get("true_answer_text", ""),
                "false_answer_text": item.get("false_answer_text", ""),
                "minimum": item.get("minimum"),
                "maximum": item.get("maximum"),
                "true_points": item.get("true_points"),
                "false_points": item.get("false_points"),
                "role": item.get("role"),
                "rationale": item.get("rationale"),
                "true_explanation": item.get("true_explanation", ""),
                "false_explanation": item.get("false_explanation", ""),
                "subject_scope": item.get("subject_scope"),
                "temporal_class": item.get("temporal_class"),
                "review_cadence_days": item.get("review_cadence_days"),
            }
        )
    payload = {
        "attribute_id": attribute.get("attribute_id"),
        "concept_id": attribute.get("concept_id"),
        "description": attribute.get("description", ""),
        "attribute_class": attribute.get("attribute_class"),
        "subject_scope": attribute.get("subject_scope"),
        "low_label": attribute.get("low_label"),
        "high_label": attribute.get("high_label"),
        "evidence": sorted(evidence_rows, key=_canonical_json),
    }
    return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest().upper()


def _review_values(attribute: dict[str, Any]) -> tuple[float | None, int, int, int]:
    review = attribute.get("review_summary", {})
    if not isinstance(review, dict):
        return None, 0, 0, 0
    freshness = review.get("freshness")
    return (
        float(freshness) if freshness is not None else None,
        int(review.get("due_count", 0)),
        int(review.get("unanswered_count", 0)),
        int(review.get("untracked_count", 0)),
    )


def _nullable_delta(current: float | None, previous: float | None) -> float | None:
    if current is None or previous is None:
        return None
    return round(current - previous, 2)


def _response_event_counts(
    previous_snapshot: dict[str, Any],
    current_snapshot: dict[str, Any],
    attribute: dict[str, Any],
    *,
    response_events: tuple[dict[str, Any], ...] | None,
    event_history_start_revision: int | None,
) -> tuple[bool, int | None, int | None, int | None]:
    previous_revision = previous_snapshot.get("responses_revision")
    current_revision = current_snapshot.get("responses_revision")
    if (
        response_events is None
        or event_history_start_revision is None
        or not isinstance(previous_revision, int)
        or isinstance(previous_revision, bool)
        or not isinstance(current_revision, int)
        or isinstance(current_revision, bool)
        or previous_revision < event_history_start_revision
        or current_revision < previous_revision
    ):
        return False, None, None, None
    question_ids = {
        str(item["question_id"])
        for item in attribute.get("evidence", [])
        if isinstance(item, dict) and "question_id" in item
    }
    counts = {"changed": 0, "reaffirmed": 0, "cleared": 0}
    for event in response_events:
        revision = event.get("response_revision")
        question_id = event.get("question_id")
        kind = event.get("kind")
        if (
            isinstance(revision, int)
            and not isinstance(revision, bool)
            and previous_revision < revision <= current_revision
            and str(question_id) in question_ids
            and kind in counts
        ):
            counts[str(kind)] += 1
    return True, counts["changed"], counts["reaffirmed"], counts["cleared"]


def compare_longitudinal_measure(
    previous_snapshot: dict[str, Any],
    current_snapshot: dict[str, Any],
    *,
    attribute_id: str,
    follow_through_record_ids: tuple[str, ...] = (),
    response_events: tuple[dict[str, Any], ...] | None = None,
    event_history_start_revision: int | None = None,
) -> LongitudinalMeasureComparison:
    previous_workspace_id = previous_snapshot.get("workspace_id")
    current_workspace_id = current_snapshot.get("workspace_id")
    if (
        previous_workspace_id is not None
        and current_workspace_id is not None
        and previous_workspace_id != current_workspace_id
    ):
        raise ValueError("longitudinal snapshots belong to different workspaces")
    previous_node_id = previous_snapshot.get("node_id")
    current_node_id = current_snapshot.get("node_id")
    if (
        previous_node_id is not None
        and current_node_id is not None
        and previous_node_id != current_node_id
    ):
        raise ValueError("longitudinal snapshots belong to different source nodes")
    if "created_at" in previous_snapshot and "created_at" in current_snapshot:
        if _parse_timestamp(
            str(current_snapshot["created_at"]), label="current snapshot created_at"
        ) < _parse_timestamp(
            str(previous_snapshot["created_at"]), label="previous snapshot created_at"
        ):
            raise ValueError("current longitudinal snapshot precedes previous snapshot")

    linked_record_ids = tuple(sorted(set(follow_through_record_ids)))
    notice = NON_CAUSALITY_NOTICE if linked_record_ids else None
    previous_attributes = {
        str(item["attribute_id"]): cast(dict[str, Any], item)
        for item in previous_snapshot["scorecard"].get("attributes", [])
        if isinstance(item, dict) and "attribute_id" in item
    }
    current_attributes = {
        str(item["attribute_id"]): cast(dict[str, Any], item)
        for item in current_snapshot["scorecard"].get("attributes", [])
        if isinstance(item, dict) and "attribute_id" in item
    }
    previous = previous_attributes.get(attribute_id)
    current = current_attributes.get(attribute_id)
    if previous is None or current is None:
        previous_hash = measure_definition_sha256(previous) if previous is not None else ""
        current_hash = measure_definition_sha256(current) if current is not None else ""
        return LongitudinalMeasureComparison(
            attribute_id=attribute_id,
            title=str((current or previous or {}).get("title", attribute_id)),
            subject_scope=str((current or previous or {}).get("subject_scope", "legacy")),
            previous_snapshot_id=str(previous_snapshot["snapshot_id"]),
            current_snapshot_id=str(current_snapshot["snapshot_id"]),
            previous_score=(
                float(previous["normalized_score"])
                if previous is not None and previous.get("normalized_score") is not None
                else None
            ),
            current_score=(
                float(current["normalized_score"])
                if current is not None and current.get("normalized_score") is not None
                else None
            ),
            score_delta=None,
            previous_completeness=float(previous.get("completeness", 0)) if previous else 0.0,
            current_completeness=float(current.get("completeness", 0)) if current else 0.0,
            completeness_delta=round(
                (float(current.get("completeness", 0)) if current else 0.0)
                - (float(previous.get("completeness", 0)) if previous else 0.0),
                2,
            ),
            previous_freshness=_review_values(previous or {})[0],
            current_freshness=_review_values(current or {})[0],
            freshness_delta=None,
            previous_due_count=_review_values(previous or {})[1],
            current_due_count=_review_values(current or {})[1],
            due_count_delta=_review_values(current or {})[1] - _review_values(previous or {})[1],
            previous_unanswered_count=_review_values(previous or {})[2],
            current_unanswered_count=_review_values(current or {})[2],
            unanswered_count_delta=_review_values(current or {})[2]
            - _review_values(previous or {})[2],
            previous_untracked_count=_review_values(previous or {})[3],
            current_untracked_count=_review_values(current or {})[3],
            untracked_count_delta=_review_values(current or {})[3]
            - _review_values(previous or {})[3],
            previous_evidence_count=len(previous.get("evidence", [])) if previous else 0,
            current_evidence_count=len(current.get("evidence", [])) if current else 0,
            evidence_count_delta=(len(current.get("evidence", [])) if current else 0)
            - (len(previous.get("evidence", [])) if previous else 0),
            response_events_available=False,
            changed_event_count=None,
            reaffirmed_event_count=None,
            cleared_event_count=None,
            previous_definition_sha256=previous_hash,
            current_definition_sha256=current_hash,
            comparable=False,
            direction=LongitudinalDirection.INSUFFICIENT_COMPARABLE_EVIDENCE,
            reason="The scoped measure is not present in both snapshots.",
            follow_through_record_ids=linked_record_ids,
            notice=notice,
        )

    previous_hash = measure_definition_sha256(previous)
    current_hash = measure_definition_sha256(current)
    previous_score = (
        float(previous["normalized_score"])
        if previous.get("normalized_score") is not None
        else None
    )
    current_score = (
        float(current["normalized_score"]) if current.get("normalized_score") is not None else None
    )
    previous_freshness, previous_due, previous_unanswered, previous_untracked = _review_values(
        previous
    )
    current_freshness, current_due, current_unanswered, current_untracked = _review_values(current)
    comparable = (
        previous_hash == current_hash and previous_score is not None and current_score is not None
    )
    if not comparable:
        reason = (
            "The scoped measure definition changed between snapshots."
            if previous_hash != current_hash
            else "One or both snapshots do not contain a comparable normalized score."
        )
        direction = LongitudinalDirection.INSUFFICIENT_COMPARABLE_EVIDENCE
        score_delta = None
    else:
        assert previous_score is not None
        assert current_score is not None
        score_delta = round(current_score - previous_score, 2)
        if score_delta > 0:
            direction = LongitudinalDirection.RISING
        elif score_delta < 0:
            direction = LongitudinalDirection.FALLING
        else:
            direction = LongitudinalDirection.STABLE
        reason = "The scoped measure definition is comparable across both snapshots."
    events_available, changed_count, reaffirmed_count, cleared_count = _response_event_counts(
        previous_snapshot,
        current_snapshot,
        current,
        response_events=response_events,
        event_history_start_revision=event_history_start_revision,
    )

    return LongitudinalMeasureComparison(
        attribute_id=attribute_id,
        title=str(current.get("title", attribute_id)),
        subject_scope=str(current.get("subject_scope", "legacy")),
        previous_snapshot_id=str(previous_snapshot["snapshot_id"]),
        current_snapshot_id=str(current_snapshot["snapshot_id"]),
        previous_score=previous_score,
        current_score=current_score,
        score_delta=score_delta,
        previous_completeness=float(previous.get("completeness", 0)),
        current_completeness=float(current.get("completeness", 0)),
        completeness_delta=round(
            float(current.get("completeness", 0)) - float(previous.get("completeness", 0)),
            2,
        ),
        previous_freshness=previous_freshness,
        current_freshness=current_freshness,
        freshness_delta=_nullable_delta(current_freshness, previous_freshness),
        previous_due_count=previous_due,
        current_due_count=current_due,
        due_count_delta=current_due - previous_due,
        previous_unanswered_count=previous_unanswered,
        current_unanswered_count=current_unanswered,
        unanswered_count_delta=current_unanswered - previous_unanswered,
        previous_untracked_count=previous_untracked,
        current_untracked_count=current_untracked,
        untracked_count_delta=current_untracked - previous_untracked,
        previous_evidence_count=len(previous.get("evidence", [])),
        current_evidence_count=len(current.get("evidence", [])),
        evidence_count_delta=len(current.get("evidence", [])) - len(previous.get("evidence", [])),
        response_events_available=events_available,
        changed_event_count=changed_count,
        reaffirmed_event_count=reaffirmed_count,
        cleared_event_count=cleared_count,
        previous_definition_sha256=previous_hash,
        current_definition_sha256=current_hash,
        comparable=comparable,
        direction=direction,
        reason=reason,
        follow_through_record_ids=linked_record_ids,
        notice=notice,
    )
