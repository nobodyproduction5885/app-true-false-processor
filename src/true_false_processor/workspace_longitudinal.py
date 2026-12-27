from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, cast

from .workspace_follow_through import (
    NON_CAUSALITY_NOTICE,
    FollowThroughEvent,
    FollowThroughEventKind,
    FollowThroughRecord,
    LongitudinalDirection,
    LongitudinalMeasureComparison,
    compare_longitudinal_measure,
    measure_definition_sha256,
    measure_semantic_sha256,
)


class LongitudinalOverlayType(StrEnum):
    RECORD_CREATION = "record_creation"
    ACTIVATION = "activation"
    OBSERVATION = "observation"
    COMPLETION = "completion"
    ABANDONMENT = "abandonment"
    BASELINE_SNAPSHOT = "baseline_snapshot"
    FOLLOW_UP_SNAPSHOT = "follow_up_snapshot"


@dataclass(frozen=True)
class LongitudinalFollowThroughOverlay:
    overlay_type: LongitudinalOverlayType
    event_id: str
    record_id: str
    occurred_at: str
    follow_through_revision: int
    note: str
    snapshot_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "overlay_type": self.overlay_type.value,
            "event_id": self.event_id,
            "record_id": self.record_id,
            "occurred_at": self.occurred_at,
            "follow_through_revision": self.follow_through_revision,
            "note": self.note,
            "snapshot_id": self.snapshot_id,
        }


@dataclass(frozen=True)
class LongitudinalMeasurePoint:
    snapshot_id: str
    snapshot_label: str
    created_at: str
    node_id: str
    node_path: tuple[str, ...]
    attribute_id: str
    title: str
    subject_scope: str
    normalized_score: float | None
    completeness: float
    freshness: float | None
    due_count: int
    unanswered_count: int
    evidence_count: int
    definition_sha256: str
    workspace_id: str | None = None
    untracked_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "snapshot_id": self.snapshot_id,
            "snapshot_label": self.snapshot_label,
            "created_at": self.created_at,
            "workspace_id": self.workspace_id,
            "node_id": self.node_id,
            "node_path": list(self.node_path),
            "attribute_id": self.attribute_id,
            "title": self.title,
            "subject_scope": self.subject_scope,
            "normalized_score": self.normalized_score,
            "completeness": self.completeness,
            "freshness": self.freshness,
            "due_count": self.due_count,
            "unanswered_count": self.unanswered_count,
            "untracked_count": self.untracked_count,
            "evidence_count": self.evidence_count,
            "definition_sha256": self.definition_sha256,
        }


@dataclass(frozen=True)
class LongitudinalMeasureSeries:
    attribute_id: str
    title: str
    subject_scope: str
    points: tuple[LongitudinalMeasurePoint, ...]
    comparisons: tuple[LongitudinalMeasureComparison, ...]
    overall_direction: LongitudinalDirection
    comparable_point_count: int
    follow_through_record_ids: tuple[str, ...] = ()
    overlays: tuple[LongitudinalFollowThroughOverlay, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "series_version": "1.0",
            "attribute_id": self.attribute_id,
            "title": self.title,
            "subject_scope": self.subject_scope,
            "point_count": len(self.points),
            "comparable_point_count": self.comparable_point_count,
            "overall_direction": self.overall_direction.value,
            "follow_through_record_ids": list(self.follow_through_record_ids),
            "overlays": [item.to_dict() for item in self.overlays],
            "points": [item.to_dict() for item in self.points],
            "comparisons": [item.to_dict() for item in self.comparisons],
            "notice": (
                NON_CAUSALITY_NOTICE
                if self.comparisons and (self.follow_through_record_ids or self.overlays)
                else None
            ),
        }


@dataclass(frozen=True)
class ProjectComparisonCell:
    node_id: str
    node_title: str
    attribute_id: str
    title: str
    normalized_score: float | None
    completeness: float
    freshness: float | None
    due_count: int
    unanswered_count: int
    evidence_count: int
    untracked_count: int = 0
    definition_sha256: str = ""
    comparable: bool = True
    incompatibility_reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "node_id": self.node_id,
            "node_title": self.node_title,
            "attribute_id": self.attribute_id,
            "title": self.title,
            "normalized_score": self.normalized_score,
            "completeness": self.completeness,
            "freshness": self.freshness,
            "due_count": self.due_count,
            "unanswered_count": self.unanswered_count,
            "untracked_count": self.untracked_count,
            "evidence_count": self.evidence_count,
            "definition_sha256": self.definition_sha256,
            "comparable": self.comparable,
            "incompatibility_reason": self.incompatibility_reason,
        }


@dataclass(frozen=True)
class ProjectComparisonRow:
    attribute_id: str
    title: str
    subject_scope: str
    cells: tuple[ProjectComparisonCell, ...]
    comparable: bool = True
    definition_sha256: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "attribute_id": self.attribute_id,
            "title": self.title,
            "subject_scope": self.subject_scope,
            "comparable": self.comparable,
            "definition_sha256": self.definition_sha256,
            "cells": [item.to_dict() for item in self.cells],
        }


@dataclass(frozen=True)
class ProjectComparisonMatrix:
    node_ids: tuple[str, ...]
    rows: tuple[ProjectComparisonRow, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "matrix_version": "1.0",
            "node_ids": list(self.node_ids),
            "rows": [item.to_dict() for item in self.rows],
            "combined_scores": None,
            "notice": (
                "Project measures remain source-preserving scoped values. "
                "The matrix does not average projects or create a personal score."
            ),
        }


def _timestamp(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _attribute_map(scorecard: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        str(item["attribute_id"]): cast(dict[str, Any], item)
        for item in scorecard.get("attributes", [])
        if isinstance(item, dict) and "attribute_id" in item
    }


def _review(attribute: dict[str, Any]) -> tuple[float | None, int, int, int]:
    value = attribute.get("review_summary", {})
    if not isinstance(value, dict):
        return None, 0, 0, 0
    freshness = value.get("freshness")
    return (
        float(freshness) if freshness is not None else None,
        int(value.get("due_count", 0)),
        int(value.get("unanswered_count", 0)),
        int(value.get("untracked_count", 0)),
    )


def _point(snapshot: dict[str, Any], attribute_id: str) -> LongitudinalMeasurePoint | None:
    attribute = _attribute_map(cast(dict[str, Any], snapshot["scorecard"])).get(attribute_id)
    if attribute is None:
        return None
    freshness, due_count, unanswered_count, untracked_count = _review(attribute)
    score = attribute.get("normalized_score")
    return LongitudinalMeasurePoint(
        snapshot_id=str(snapshot["snapshot_id"]),
        snapshot_label=str(snapshot.get("label", snapshot["snapshot_id"])),
        created_at=str(snapshot["created_at"]),
        workspace_id=(str(snapshot["workspace_id"]) if "workspace_id" in snapshot else None),
        node_id=str(snapshot["node_id"]),
        node_path=tuple(str(item) for item in snapshot.get("node_path", [])),
        attribute_id=attribute_id,
        title=str(attribute.get("title", attribute_id)),
        subject_scope=str(attribute.get("subject_scope", "legacy")),
        normalized_score=float(score) if score is not None else None,
        completeness=float(attribute.get("completeness", 0)),
        freshness=freshness,
        due_count=due_count,
        unanswered_count=unanswered_count,
        untracked_count=untracked_count,
        evidence_count=len(attribute.get("evidence", [])),
        definition_sha256=measure_definition_sha256(attribute),
    )


def _linked_records_for_pair(
    records: tuple[FollowThroughRecord, ...],
    attribute_id: str,
    previous_snapshot_id: str,
    current_snapshot_id: str,
) -> tuple[str, ...]:
    return tuple(
        sorted(
            record.id
            for record in records
            if attribute_id in record.linked_attribute_ids
            and record.baseline_snapshot_id == previous_snapshot_id
            and record.follow_up_snapshot_id == current_snapshot_id
        )
    )


def _follow_through_overlays(
    events: tuple[FollowThroughEvent, ...],
    record_ids: tuple[str, ...],
) -> tuple[LongitudinalFollowThroughOverlay, ...]:
    relevant_records = set(record_ids)
    overlays: list[LongitudinalFollowThroughOverlay] = []
    for event in events:
        if event.record_id not in relevant_records:
            continue
        overlay_type: LongitudinalOverlayType | None = {
            FollowThroughEventKind.CREATED: LongitudinalOverlayType.RECORD_CREATION,
            FollowThroughEventKind.ACTIVATED: LongitudinalOverlayType.ACTIVATION,
            FollowThroughEventKind.OBSERVATION_ADDED: LongitudinalOverlayType.OBSERVATION,
            FollowThroughEventKind.COMPLETED: LongitudinalOverlayType.COMPLETION,
            FollowThroughEventKind.ABANDONED: LongitudinalOverlayType.ABANDONMENT,
        }.get(event.kind)
        if event.kind is FollowThroughEventKind.SNAPSHOT_LINKED:
            if event.changed_fields == ("baseline_snapshot_id",):
                overlay_type = LongitudinalOverlayType.BASELINE_SNAPSHOT
            elif event.changed_fields == ("follow_up_snapshot_id",):
                overlay_type = LongitudinalOverlayType.FOLLOW_UP_SNAPSHOT
        if overlay_type is None:
            continue
        overlays.append(
            LongitudinalFollowThroughOverlay(
                overlay_type=overlay_type,
                event_id=event.id,
                record_id=event.record_id,
                occurred_at=event.occurred_at,
                follow_through_revision=event.follow_through_revision,
                note=event.note,
                snapshot_id=event.snapshot_id,
            )
        )
    return tuple(
        sorted(
            overlays,
            key=lambda item: (
                _timestamp(item.occurred_at),
                item.follow_through_revision,
                item.event_id,
                item.overlay_type.value,
            ),
        )
    )


def build_longitudinal_measure_series(
    snapshots: tuple[dict[str, Any], ...],
    *,
    attribute_id: str,
    follow_through_records: tuple[FollowThroughRecord, ...] = (),
    follow_through_events: tuple[FollowThroughEvent, ...] = (),
    response_events: tuple[dict[str, Any], ...] | None = None,
    event_history_start_revision: int | None = None,
) -> LongitudinalMeasureSeries:
    overlay_record_ids = tuple(
        sorted(
            record.id
            for record in follow_through_records
            if attribute_id in record.linked_attribute_ids
        )
    )
    overlays = _follow_through_overlays(follow_through_events, overlay_record_ids)
    ordered = tuple(
        sorted(
            snapshots,
            key=lambda item: (_timestamp(str(item["created_at"])), str(item["snapshot_id"])),
        )
    )
    retained = tuple(
        (snapshot, point)
        for snapshot in ordered
        if (point := _point(snapshot, attribute_id)) is not None
    )
    points = tuple(point for _snapshot_value, point in retained)
    if not points:
        return LongitudinalMeasureSeries(
            attribute_id=attribute_id,
            title=attribute_id,
            subject_scope="legacy",
            points=(),
            comparisons=(),
            overall_direction=LongitudinalDirection.INSUFFICIENT_COMPARABLE_EVIDENCE,
            comparable_point_count=0,
            overlays=overlays,
        )
    if (
        len({point.workspace_id for point in points}) > 1
        or len({point.node_id for point in points}) > 1
        or len({point.subject_scope for point in points}) > 1
    ):
        return LongitudinalMeasureSeries(
            attribute_id=attribute_id,
            title=points[-1].title,
            subject_scope=points[-1].subject_scope,
            points=points,
            comparisons=(),
            overall_direction=LongitudinalDirection.INSUFFICIENT_COMPARABLE_EVIDENCE,
            comparable_point_count=0,
            overlays=overlays,
        )

    comparisons = tuple(
        compare_longitudinal_measure(
            previous,
            current,
            attribute_id=attribute_id,
            follow_through_record_ids=_linked_records_for_pair(
                follow_through_records,
                attribute_id,
                str(previous["snapshot_id"]),
                str(current["snapshot_id"]),
            ),
            response_events=response_events,
            event_history_start_revision=event_history_start_revision,
        )
        for (previous, _previous_point), (current, _current_point) in zip(
            retained, retained[1:], strict=False
        )
    )
    comparable = tuple(item for item in comparisons if item.comparable)
    if len(points) < 2 or not comparable:
        direction = LongitudinalDirection.INSUFFICIENT_COMPARABLE_EVIDENCE
    else:
        first_score = points[0].normalized_score
        last_score = points[-1].normalized_score
        one_definition = len({point.definition_sha256 for point in points}) == 1
        one_workspace = len({point.workspace_id for point in points}) == 1
        one_node = len({point.node_id for point in points}) == 1
        one_scope = len({point.subject_scope for point in points}) == 1
        continuous = len(comparable) == len(comparisons)
        if (
            first_score is None
            or last_score is None
            or not one_definition
            or not one_workspace
            or not one_node
            or not one_scope
            or not continuous
        ):
            direction = LongitudinalDirection.INSUFFICIENT_COMPARABLE_EVIDENCE
        elif last_score > first_score:
            direction = LongitudinalDirection.RISING
        elif last_score < first_score:
            direction = LongitudinalDirection.FALLING
        else:
            direction = LongitudinalDirection.STABLE

    records = tuple(
        sorted(
            {
                record_id
                for comparison in comparisons
                for record_id in comparison.follow_through_record_ids
            }
        )
    )
    comparable_point_count = (
        len(points) if comparisons and len(comparable) == len(comparisons) else 0
    )
    return LongitudinalMeasureSeries(
        attribute_id=attribute_id,
        title=points[-1].title,
        subject_scope=points[-1].subject_scope,
        points=points,
        comparisons=comparisons,
        overall_direction=direction,
        comparable_point_count=comparable_point_count,
        follow_through_record_ids=records,
        overlays=overlays,
    )


def build_project_comparison_matrix(
    scorecards: tuple[dict[str, Any], ...],
    *,
    attribute_ids: tuple[str, ...] | None = None,
) -> ProjectComparisonMatrix:
    ordered = tuple(
        sorted(
            scorecards,
            key=lambda item: (str(item.get("node_path", [])), str(item["node_id"])),
        )
    )
    selected_ids = set(attribute_ids or ())
    raw_cells_by_attribute: dict[str, list[tuple[dict[str, Any], ProjectComparisonCell]]] = {}
    scope_by_attribute: dict[str, str] = {}
    title_by_attribute: dict[str, str] = {}

    for scorecard in ordered:
        node_id = str(scorecard["node_id"])
        node_path = tuple(str(item) for item in scorecard.get("node_path", []))
        node_title = node_path[-1] if node_path else node_id
        for attribute_id, attribute in _attribute_map(scorecard).items():
            if selected_ids and attribute_id not in selected_ids:
                continue
            subject_scope = str(attribute.get("subject_scope", "legacy"))
            if subject_scope != "project":
                continue
            freshness, due_count, unanswered_count, untracked_count = _review(attribute)
            score = attribute.get("normalized_score")
            definition_sha256 = measure_semantic_sha256(attribute)
            cell = ProjectComparisonCell(
                node_id=node_id,
                node_title=node_title,
                attribute_id=attribute_id,
                title=str(attribute.get("title", attribute_id)),
                normalized_score=float(score) if score is not None else None,
                completeness=float(attribute.get("completeness", 0)),
                freshness=freshness,
                due_count=due_count,
                unanswered_count=unanswered_count,
                untracked_count=untracked_count,
                evidence_count=len(attribute.get("evidence", [])),
                definition_sha256=definition_sha256,
                comparable=True,
            )
            raw_cells_by_attribute.setdefault(attribute_id, []).append((attribute, cell))
            scope_by_attribute[attribute_id] = subject_scope
            title_by_attribute[attribute_id] = cell.title

    rows: list[ProjectComparisonRow] = []
    node_context = {
        str(scorecard["node_id"]): (
            tuple(str(item) for item in scorecard.get("node_path", []))[-1]
            if scorecard.get("node_path")
            else str(scorecard["node_id"])
        )
        for scorecard in ordered
    }
    for attribute_id, raw_cells in sorted(raw_cells_by_attribute.items()):
        definitions = {cell.definition_sha256 for _attribute, cell in raw_cells}
        cell_by_node_id = {cell.node_id: cell for _attribute, cell in raw_cells}
        complete = len(cell_by_node_id) == len(ordered)
        comparable = complete and len(definitions) == 1
        reason = (
            None
            if comparable
            else (
                "The measure is not present for every project."
                if not complete
                else "The measure definition differs across projects."
            )
        )
        cells: list[ProjectComparisonCell] = []
        for scorecard in ordered:
            node_id = str(scorecard["node_id"])
            selected_cell = cell_by_node_id.get(node_id)
            if selected_cell is None:
                cells.append(
                    ProjectComparisonCell(
                        node_id=node_id,
                        node_title=node_context[node_id],
                        attribute_id=attribute_id,
                        title=title_by_attribute[attribute_id],
                        normalized_score=None,
                        completeness=0.0,
                        freshness=None,
                        due_count=0,
                        unanswered_count=0,
                        evidence_count=0,
                        untracked_count=0,
                        definition_sha256="",
                        comparable=False,
                        incompatibility_reason="Measure is not available for this project",
                    )
                )
                continue
            cell = selected_cell
            cells.append(
                ProjectComparisonCell(
                    node_id=cell.node_id,
                    node_title=cell.node_title,
                    attribute_id=cell.attribute_id,
                    title=cell.title,
                    normalized_score=cell.normalized_score,
                    completeness=cell.completeness,
                    freshness=cell.freshness,
                    due_count=cell.due_count,
                    unanswered_count=cell.unanswered_count,
                    untracked_count=cell.untracked_count,
                    evidence_count=cell.evidence_count,
                    definition_sha256=cell.definition_sha256,
                    comparable=comparable,
                    incompatibility_reason=reason,
                )
            )
        rows.append(
            ProjectComparisonRow(
                attribute_id=attribute_id,
                title=title_by_attribute[attribute_id],
                subject_scope=scope_by_attribute[attribute_id],
                comparable=comparable,
                definition_sha256=next(iter(definitions)) if comparable else None,
                cells=tuple(cells),
            )
        )
    return ProjectComparisonMatrix(
        node_ids=tuple(str(item["node_id"]) for item in ordered),
        rows=tuple(rows),
    )
