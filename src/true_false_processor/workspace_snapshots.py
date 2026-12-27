from __future__ import annotations

import json
import re
from copy import deepcopy
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from .io_utils import atomic_create_text
from .models import utc_now
from .schema import (
    SchemaError,
    validate_workspace_scorecard_document,
    validate_workspace_snapshot_document,
)
from .workspace_models import MeaningWorkspace, ResponseEventKind, WorkspaceResponses
from .workspace_scoring import build_workspace_scorecard
from .workspace_store import WorkspaceStore

SNAPSHOTS_DIRECTORY = "snapshots"
_SNAPSHOT_PATTERN = re.compile(r"[^a-z0-9_-]+")


@dataclass(frozen=True)
class WorkspaceSnapshot:
    snapshot_id: str
    label: str
    created_at: str
    workspace_id: str
    workspace_revision: int
    responses_revision: int
    node_id: str
    node_path: tuple[str, ...]
    scorecard: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": "1.0",
            "snapshot_id": self.snapshot_id,
            "label": self.label,
            "created_at": self.created_at,
            "workspace_id": self.workspace_id,
            "workspace_revision": self.workspace_revision,
            "responses_revision": self.responses_revision,
            "node_id": self.node_id,
            "node_path": list(self.node_path),
            "scorecard": self.scorecard,
        }


def validate_workspace_snapshot_context(
    snapshot: WorkspaceSnapshot,
    workspace: MeaningWorkspace,
    responses: WorkspaceResponses,
    *,
    storage_name: str | None = None,
    storage_prefix: str = "",
) -> None:
    """Validate one immutable snapshot against its owning live/archive context."""

    if storage_name is not None:
        expected_name = f"{storage_prefix}{snapshot.snapshot_id}.json"
        if storage_name != expected_name:
            raise SchemaError(
                "snapshot filename does not match embedded snapshot_id: " + storage_name
            )
    if snapshot.workspace_id != workspace.id:
        raise SchemaError("snapshot belongs to a different workspace")
    if snapshot.workspace_revision > workspace.revision:
        raise SchemaError("snapshot references a future workspace revision")
    if snapshot.responses_revision > responses.revision:
        raise SchemaError("snapshot references a future responses revision")
    if snapshot.node_id not in {node.id for node in workspace.nodes}:
        raise SchemaError("snapshot references an unknown node")


@dataclass(frozen=True)
class MeasureDelta:
    attribute_id: str
    title: str
    subject_scope: str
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
    previous_untracked_count: int
    current_untracked_count: int
    untracked_count_delta: int
    previous_evidence_count: int
    current_evidence_count: int
    evidence_count_delta: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "attribute_id": self.attribute_id,
            "title": self.title,
            "subject_scope": self.subject_scope,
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
        }


@dataclass(frozen=True)
class SnapshotComparison:
    snapshot_id: str
    snapshot_label: str
    snapshot_created_at: str
    compared_at: str
    node_id: str
    node_path: tuple[str, ...]
    previous_workspace_revision: int
    current_workspace_revision: int
    previous_responses_revision: int
    current_responses_revision: int
    events_since_snapshot_available: bool
    changed_events_since_snapshot: int | None
    reaffirmed_events_since_snapshot: int | None
    cleared_events_since_snapshot: int | None
    measure_deltas: tuple[MeasureDelta, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "comparison_version": "1.0",
            "snapshot_id": self.snapshot_id,
            "snapshot_label": self.snapshot_label,
            "snapshot_created_at": self.snapshot_created_at,
            "compared_at": self.compared_at,
            "node_id": self.node_id,
            "node_path": list(self.node_path),
            "previous_workspace_revision": self.previous_workspace_revision,
            "current_workspace_revision": self.current_workspace_revision,
            "previous_responses_revision": self.previous_responses_revision,
            "current_responses_revision": self.current_responses_revision,
            "events_since_snapshot_available": self.events_since_snapshot_available,
            "changed_events_since_snapshot": self.changed_events_since_snapshot,
            "reaffirmed_events_since_snapshot": self.reaffirmed_events_since_snapshot,
            "cleared_events_since_snapshot": self.cleared_events_since_snapshot,
            "measure_deltas": [item.to_dict() for item in self.measure_deltas],
        }


def _snapshot_directory(store: WorkspaceStore) -> Path:
    return store.directory / SNAPSHOTS_DIRECTORY


def _snapshot_id(created_at: str, node_id: str) -> str:
    try:
        parsed = datetime.fromisoformat(created_at.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("snapshot created_at must be a valid ISO 8601 timestamp") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    timestamp = parsed.astimezone(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    node = _SNAPSHOT_PATTERN.sub("_", node_id.casefold()).strip("_") or "node"
    return f"{timestamp}_{node}_{uuid4().hex[:8]}".casefold()


def _legacy_review_summary(question_count: int, answered_count: int) -> dict[str, Any]:
    return {
        "current_count": 0,
        "due_count": 0,
        "unanswered_count": max(0, question_count - answered_count),
        "untracked_count": answered_count,
        "unscheduled_count": 0,
        "inactive_count": 0,
        "tracked_scheduled_count": 0,
        "freshness": None,
        "earliest_due_at": None,
        "most_overdue_days": None,
    }


def _normalize_snapshot_scorecard(scorecard: dict[str, Any]) -> dict[str, Any]:
    """Add review-only defaults to a pre-0.4 scorecard without changing its file."""
    normalized = deepcopy(scorecard)
    summary = normalized.get("summary")
    if isinstance(summary, dict) and "review" not in summary:
        summary["review"] = _legacy_review_summary(
            int(summary.get("question_count", 0)),
            int(summary.get("answered_question_count", 0)),
        )

    untracked_by_attribute: dict[str, int] = {}
    for attribute in normalized.get("attributes", []):
        if not isinstance(attribute, dict):
            continue
        answered_count = int(attribute.get("answered_count", 0))
        attribute.setdefault(
            "review_summary",
            _legacy_review_summary(
                int(attribute.get("question_count", 0)),
                answered_count,
            ),
        )
        untracked_by_attribute[str(attribute.get("attribute_id", ""))] = answered_count
        for source in attribute.get("source_breakdown", []):
            if isinstance(source, dict):
                source.setdefault(
                    "review_summary",
                    _legacy_review_summary(
                        int(source.get("question_count", 0)),
                        int(source.get("answered_count", 0)),
                    ),
                )
        for collection in (
            "supporting_evidence",
            "limiting_evidence",
            "unanswered_evidence",
            "evidence",
        ):
            for evidence in attribute.get(collection, []):
                if not isinstance(evidence, dict):
                    continue
                evidence.setdefault(
                    "review_status",
                    "unanswered" if evidence.get("answer") == "unanswered" else "untracked",
                )
                evidence.setdefault("latest_event_id", None)
                evidence.setdefault("latest_event_kind", None)
                evidence.setdefault("last_reviewed_at", None)
                evidence.setdefault("due_at", None)
                evidence.setdefault("session_id", None)

    for point in normalized.get("graph_series", []):
        if not isinstance(point, dict):
            continue
        point.setdefault("freshness", None)
        point.setdefault("due_count", 0)
        point.setdefault("untracked_count", untracked_by_attribute.get(str(point.get("id")), 0))
    return normalized


def parse_workspace_snapshot(raw: dict[str, Any]) -> WorkspaceSnapshot:
    validate_workspace_snapshot_document(raw)
    scorecard = _normalize_snapshot_scorecard(dict(raw["scorecard"]))
    validate_workspace_scorecard_document(scorecard)
    if scorecard["workspace_id"] != raw["workspace_id"]:
        raise SchemaError("snapshot scorecard workspace_id does not match snapshot")
    if scorecard["node_id"] != raw["node_id"]:
        raise SchemaError("snapshot scorecard node_id does not match snapshot")
    if int(scorecard["workspace_revision"]) != int(raw["workspace_revision"]):
        raise SchemaError("snapshot scorecard workspace_revision does not match snapshot")
    if int(scorecard["responses_revision"]) != int(raw["responses_revision"]):
        raise SchemaError("snapshot scorecard responses_revision does not match snapshot")
    if tuple(scorecard["node_path"]) != tuple(raw["node_path"]):
        raise SchemaError("snapshot scorecard node_path does not match snapshot")
    if scorecard["generated_at"] != raw["created_at"]:
        raise SchemaError("snapshot scorecard generated_at does not match snapshot")
    return WorkspaceSnapshot(
        snapshot_id=str(raw["snapshot_id"]),
        label=str(raw["label"]),
        created_at=str(raw["created_at"]),
        workspace_id=str(raw["workspace_id"]),
        workspace_revision=int(raw["workspace_revision"]),
        responses_revision=int(raw["responses_revision"]),
        node_id=str(raw["node_id"]),
        node_path=tuple(str(item) for item in raw["node_path"]),
        scorecard=dict(scorecard),
    )


def load_workspace_snapshot(path: str | Path) -> WorkspaceSnapshot:
    source = Path(path)
    raw = json.loads(source.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise SchemaError(f"{source} must contain a JSON object")
    return parse_workspace_snapshot(raw)


def save_workspace_snapshot(
    store: WorkspaceStore,
    *,
    node_id: str | None = None,
    label: str | None = None,
    created_at: str | None = None,
) -> tuple[WorkspaceSnapshot, Path]:
    workspace, responses = store.load()
    timestamp = created_at or utc_now()
    scorecard = build_workspace_scorecard(
        workspace,
        responses,
        node_id=node_id,
        generated_at=timestamp,
    )
    resolved_label = (label or f"Snapshot of {' / '.join(scorecard.node_path)}").strip()
    if not resolved_label:
        raise ValueError("snapshot label must not be empty")
    snapshot = WorkspaceSnapshot(
        snapshot_id=_snapshot_id(timestamp, scorecard.node_id),
        label=resolved_label,
        created_at=timestamp,
        workspace_id=workspace.id,
        workspace_revision=workspace.revision,
        responses_revision=responses.revision,
        node_id=scorecard.node_id,
        node_path=scorecard.node_path,
        scorecard=scorecard.to_dict(),
    )
    validated = parse_workspace_snapshot(snapshot.to_dict())
    directory = _snapshot_directory(store)
    path = directory / f"{validated.snapshot_id}.json"
    try:
        atomic_create_text(
            path,
            json.dumps(validated.to_dict(), indent=2, sort_keys=True) + "\n",
        )
    except FileExistsError as exc:
        raise FileExistsError(f"snapshot already exists: {path}") from exc
    return validated, path


def list_workspace_snapshots(
    store: WorkspaceStore,
    *,
    node_id: str | None = None,
    workspace: MeaningWorkspace | None = None,
    responses: WorkspaceResponses | None = None,
) -> tuple[tuple[WorkspaceSnapshot, Path], ...]:
    directory = _snapshot_directory(store)
    if not directory.exists():
        return ()
    if (workspace is None) != (responses is None):
        raise ValueError("workspace and responses snapshot context must be supplied together")
    if workspace is None or responses is None:
        workspace, responses = store.load()
    snapshots: list[tuple[WorkspaceSnapshot, Path]] = []
    for path in sorted(directory.glob("*.json")):
        snapshot = load_workspace_snapshot(path)
        validate_workspace_snapshot_context(
            snapshot,
            workspace,
            responses,
            storage_name=path.name,
        )
        if node_id is None or snapshot.node_id == node_id:
            snapshots.append((snapshot, path))
    snapshots.sort(
        key=lambda item: (
            datetime.fromisoformat(item[0].created_at.replace("Z", "+00:00")).astimezone(UTC),
            item[0].snapshot_id,
        ),
        reverse=True,
    )
    return tuple(snapshots)


def _attribute_map(scorecard: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        str(item["attribute_id"]): item
        for item in scorecard.get("attributes", [])
        if isinstance(item, dict) and "attribute_id" in item
    }


def _review_values(attribute: dict[str, Any] | None) -> tuple[float | None, int, int, int]:
    if attribute is None:
        return None, 0, 0, 0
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


def compare_workspace_snapshot(
    store: WorkspaceStore,
    snapshot_path: str | Path,
    *,
    compared_at: str | None = None,
) -> SnapshotComparison:
    snapshot = load_workspace_snapshot(snapshot_path)
    workspace, responses = store.load()
    if snapshot.workspace_id != workspace.id:
        raise SchemaError("snapshot belongs to a different workspace")
    if snapshot.workspace_revision > workspace.revision:
        raise SchemaError("snapshot references a future workspace revision")
    if snapshot.responses_revision > responses.revision:
        raise SchemaError("snapshot references a future response revision")
    current = build_workspace_scorecard(
        workspace,
        responses,
        node_id=snapshot.node_id,
        generated_at=compared_at,
    ).to_dict()
    previous_by_id = _attribute_map(snapshot.scorecard)
    current_by_id = _attribute_map(current)
    deltas: list[MeasureDelta] = []
    for attribute_id in sorted(set(previous_by_id) | set(current_by_id)):
        previous = previous_by_id.get(attribute_id)
        present = current_by_id.get(attribute_id)
        title = str((present or previous or {}).get("title", attribute_id))
        scope = str((present or previous or {}).get("subject_scope", "legacy"))
        previous_score = previous.get("normalized_score") if previous else None
        current_score = present.get("normalized_score") if present else None
        score_delta = (
            round(float(current_score) - float(previous_score), 2)
            if current_score is not None and previous_score is not None
            else None
        )
        previous_completeness = float(previous.get("completeness", 0)) if previous else 0.0
        current_completeness = float(present.get("completeness", 0)) if present else 0.0
        previous_evidence = len(previous.get("evidence", [])) if previous else 0
        current_evidence = len(present.get("evidence", [])) if present else 0
        previous_freshness, previous_due, previous_unanswered, previous_untracked = _review_values(
            previous
        )
        current_freshness, current_due, current_unanswered, current_untracked = _review_values(
            present
        )
        deltas.append(
            MeasureDelta(
                attribute_id=attribute_id,
                title=title,
                subject_scope=scope,
                previous_score=float(previous_score) if previous_score is not None else None,
                current_score=float(current_score) if current_score is not None else None,
                score_delta=score_delta,
                previous_completeness=previous_completeness,
                current_completeness=current_completeness,
                completeness_delta=round(current_completeness - previous_completeness, 2),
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
                previous_evidence_count=previous_evidence,
                current_evidence_count=current_evidence,
                evidence_count_delta=current_evidence - previous_evidence,
            )
        )
    history_start = responses.event_history_start_revision
    events_available = history_start is not None and snapshot.responses_revision >= history_start
    events_since_snapshot = (
        tuple(
            event
            for event in responses.events
            if event.response_revision > snapshot.responses_revision
        )
        if events_available
        else ()
    )

    def event_count(kind: ResponseEventKind) -> int | None:
        if not events_available:
            return None
        return sum(event.kind is kind for event in events_since_snapshot)

    return SnapshotComparison(
        snapshot_id=snapshot.snapshot_id,
        snapshot_label=snapshot.label,
        snapshot_created_at=snapshot.created_at,
        compared_at=str(current["generated_at"]),
        node_id=snapshot.node_id,
        node_path=snapshot.node_path,
        previous_workspace_revision=snapshot.workspace_revision,
        current_workspace_revision=workspace.revision,
        previous_responses_revision=snapshot.responses_revision,
        current_responses_revision=responses.revision,
        events_since_snapshot_available=events_available,
        changed_events_since_snapshot=event_count(ResponseEventKind.CHANGED),
        reaffirmed_events_since_snapshot=event_count(ResponseEventKind.REAFFIRMED),
        cleared_events_since_snapshot=event_count(ResponseEventKind.CLEARED),
        measure_deltas=tuple(deltas),
    )
