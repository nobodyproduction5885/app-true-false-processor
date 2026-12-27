from __future__ import annotations

from dataclasses import replace

from true_false_processor.workspace_defaults import default_responses, default_workspace
from true_false_processor.workspace_follow_through import (
    NON_CAUSALITY_NOTICE,
    FollowThroughEvent,
    FollowThroughEventKind,
    FollowThroughOrigin,
    FollowThroughRecord,
    FollowThroughRecordType,
    FollowThroughStatus,
    LongitudinalDirection,
    measure_definition_sha256,
)
from true_false_processor.workspace_longitudinal import (
    build_longitudinal_measure_series,
    build_project_comparison_matrix,
)
from true_false_processor.workspace_scoring import build_workspace_scorecard


def _attribute(attribute_id: str, score: float, *, scope: str = "project") -> dict:
    return {
        "attribute_id": attribute_id,
        "concept_id": attribute_id,
        "title": attribute_id.replace("_", " ").title(),
        "attribute_class": "project_health" if scope == "project" else "operating_capacity",
        "subject_scope": scope,
        "low_label": "lower current signal",
        "high_label": "higher current signal",
        "normalized_score": score,
        "completeness": 100.0,
        "review_summary": {
            "freshness": 100.0,
            "due_count": 0,
            "unanswered_count": 0,
        },
        "evidence": [
            {
                "question_id": f"{attribute_id}_question",
                "question_text": f"Evidence for {attribute_id}.",
                "question_description": "Definition-only question context.",
                "true_answer_text": "Yes",
                "false_answer_text": "No",
                "minimum": -2,
                "maximum": 2,
                "true_points": 2,
                "false_points": -2,
                "role": "primary",
                "rationale": "Direct configured evidence.",
                "true_explanation": "A true answer raises the signal.",
                "false_explanation": "A false answer lowers the signal.",
                "subject_scope": scope,
                "temporal_class": "current_state",
                "review_cadence_days": 30,
            }
        ],
    }


def _snapshot(snapshot_id: str, created_at: str, score: float) -> dict:
    return {
        "snapshot_id": snapshot_id,
        "label": snapshot_id,
        "created_at": created_at,
        "node_id": "first_project",
        "node_path": ["My Human Profile", "Projects", "First Project"],
        "scorecard": {"attributes": [_attribute("project_clarity", score)]},
    }


def _record() -> FollowThroughRecord:
    return FollowThroughRecord(
        id="follow_001",
        record_type=FollowThroughRecordType.ACTION,
        node_id="first_project",
        title="Clarify the next decision",
        description="",
        status=FollowThroughStatus.COMPLETED,
        created_at="2026-08-12T00:30:00Z",
        updated_at="2026-08-12T03:00:00Z",
        linked_attribute_ids=("project_clarity",),
        baseline_snapshot_id="snapshot_001",
        follow_up_snapshot_id="snapshot_002",
    )


def test_longitudinal_series_is_ordered_and_non_causal() -> None:
    series = build_longitudinal_measure_series(
        (
            _snapshot("snapshot_003", "2026-08-12T03:00:00Z", 70.0),
            _snapshot("snapshot_001", "2026-08-12T01:00:00Z", 40.0),
            _snapshot("snapshot_002", "2026-08-12T02:00:00Z", 55.0),
        ),
        attribute_id="project_clarity",
        follow_through_records=(_record(),),
    )

    assert [point.snapshot_id for point in series.points] == [
        "snapshot_001",
        "snapshot_002",
        "snapshot_003",
    ]
    assert series.overall_direction is LongitudinalDirection.RISING
    assert series.follow_through_record_ids == ("follow_001",)
    assert series.to_dict()["notice"] == NON_CAUSALITY_NOTICE
    assert all(item.comparable for item in series.comparisons)


def test_definition_change_breaks_longitudinal_comparability() -> None:
    before = _snapshot("snapshot_001", "2026-08-12T01:00:00Z", 40.0)
    after = _snapshot("snapshot_002", "2026-08-12T02:00:00Z", 70.0)
    after["scorecard"]["attributes"][0]["evidence"][0]["question_text"] = (
        "Materially changed evidence wording."
    )

    series = build_longitudinal_measure_series(
        (before, after),
        attribute_id="project_clarity",
    )

    assert series.overall_direction is LongitudinalDirection.INSUFFICIENT_COMPARABLE_EVIDENCE
    assert series.comparable_point_count == 0
    assert series.comparisons[0].score_delta is None
    assert "definition changed" in series.comparisons[0].reason


def test_single_snapshot_is_insufficient_for_trend() -> None:
    series = build_longitudinal_measure_series(
        (_snapshot("snapshot_001", "2026-08-12T01:00:00Z", 40.0),),
        attribute_id="project_clarity",
    )

    assert series.overall_direction is LongitudinalDirection.INSUFFICIENT_COMPARABLE_EVIDENCE
    assert series.comparisons == ()


def test_project_matrix_preserves_sources_without_combined_score() -> None:
    first = {
        "node_id": "project_a",
        "node_path": ["Human", "Projects", "Project A"],
        "attributes": [
            _attribute("project_clarity", 45.0),
            _attribute("personal_structure_capacity", 80.0, scope="person"),
        ],
    }
    second = {
        "node_id": "project_b",
        "node_path": ["Human", "Projects", "Project B"],
        "attributes": [_attribute("project_clarity", 75.0)],
    }

    matrix = build_project_comparison_matrix((second, first))
    document = matrix.to_dict()

    assert document["combined_scores"] is None
    assert matrix.node_ids == ("project_a", "project_b")
    assert len(matrix.rows) == 1
    assert matrix.rows[0].attribute_id == "project_clarity"
    assert [cell.node_id for cell in matrix.rows[0].cells] == ["project_a", "project_b"]
    assert [cell.normalized_score for cell in matrix.rows[0].cells] == [45.0, 75.0]
    assert "does not average projects" in document["notice"]


def test_project_matrix_filter_never_imports_person_scope() -> None:
    scorecard = {
        "node_id": "project_a",
        "node_path": ["Human", "Projects", "Project A"],
        "attributes": [
            _attribute("project_clarity", 45.0),
            _attribute("personal_structure_capacity", 80.0, scope="person"),
        ],
    }

    matrix = build_project_comparison_matrix(
        (scorecard,),
        attribute_ids=("personal_structure_capacity", "project_clarity"),
    )

    assert [row.attribute_id for row in matrix.rows] == ["project_clarity"]


def test_project_matrix_emits_explicit_missing_cell_for_every_project() -> None:
    first = {
        "node_id": "project_a",
        "node_path": ["Human", "Projects", "Project A"],
        "attributes": [_attribute("custom_project_signal", 45.0)],
    }
    second = {
        "node_id": "project_b",
        "node_path": ["Human", "Projects", "Project B"],
        "attributes": [],
    }

    matrix = build_project_comparison_matrix((second, first))
    row = matrix.rows[0]

    assert matrix.node_ids == ("project_a", "project_b")
    assert [cell.node_id for cell in row.cells] == ["project_a", "project_b"]
    assert row.comparable is False
    assert row.definition_sha256 is None
    missing = row.cells[1]
    assert missing.normalized_score is None
    assert missing.evidence_count == 0
    assert missing.definition_sha256 == ""
    assert missing.incompatibility_reason == "Measure is not available for this project"


def test_falling_and_stable_directions_are_deterministic() -> None:
    falling = build_longitudinal_measure_series(
        (
            _snapshot("snapshot_001", "2026-08-12T01:00:00Z", 70.0),
            _snapshot("snapshot_002", "2026-08-12T02:00:00Z", 40.0),
        ),
        attribute_id="project_clarity",
    )
    stable = build_longitudinal_measure_series(
        (
            _snapshot("snapshot_001", "2026-08-12T01:00:00Z", 40.0),
            _snapshot("snapshot_002", "2026-08-12T02:00:00Z", 40.0),
        ),
        attribute_id="project_clarity",
    )

    assert falling.overall_direction is LongitudinalDirection.FALLING
    assert stable.overall_direction is LongitudinalDirection.STABLE


def test_missing_intermediate_measure_does_not_drop_adjacent_retained_comparison() -> None:
    missing = _snapshot("snapshot_002", "2026-08-12T02:00:00Z", 0.0)
    missing["scorecard"]["attributes"] = []
    series = build_longitudinal_measure_series(
        (
            _snapshot("snapshot_001", "2026-08-12T01:00:00Z", 40.0),
            missing,
            _snapshot("snapshot_003", "2026-08-12T03:00:00Z", 70.0),
        ),
        attribute_id="project_clarity",
    )

    assert [item.snapshot_id for item in series.points] == ["snapshot_001", "snapshot_003"]
    assert len(series.comparisons) == 1
    assert series.comparisons[0].score_delta == 30.0


def test_definition_discontinuity_cannot_be_bridged_by_matching_endpoints() -> None:
    first = _snapshot("snapshot_001", "2026-08-12T01:00:00Z", 40.0)
    changed = _snapshot("snapshot_002", "2026-08-12T02:00:00Z", 50.0)
    changed["scorecard"]["attributes"][0]["evidence"][0]["question_text"] = "Changed definition."
    restored = _snapshot("snapshot_003", "2026-08-12T03:00:00Z", 70.0)

    series = build_longitudinal_measure_series(
        (first, changed, restored),
        attribute_id="project_clarity",
    )

    assert series.overall_direction is LongitudinalDirection.INSUFFICIENT_COMPARABLE_EVIDENCE
    assert series.comparable_point_count == 0


def test_series_refuses_cross_source_nodes() -> None:
    first = _snapshot("snapshot_001", "2026-08-12T01:00:00Z", 40.0)
    second = _snapshot("snapshot_002", "2026-08-12T02:00:00Z", 70.0)
    second["node_id"] = "other_project"

    series = build_longitudinal_measure_series(
        (first, second),
        attribute_id="project_clarity",
    )

    assert series.overall_direction is LongitudinalDirection.INSUFFICIENT_COMPARABLE_EVIDENCE


def test_follow_through_overlay_applies_only_to_exact_linked_pair() -> None:
    series = build_longitudinal_measure_series(
        (
            _snapshot("snapshot_001", "2026-08-12T01:00:00Z", 40.0),
            _snapshot("snapshot_002", "2026-08-12T02:00:00Z", 55.0),
            _snapshot("snapshot_003", "2026-08-12T03:00:00Z", 70.0),
        ),
        attribute_id="project_clarity",
        follow_through_records=(_record(),),
    )

    assert series.comparisons[0].follow_through_record_ids == ("follow_001",)
    assert series.comparisons[0].notice == NON_CAUSALITY_NOTICE
    assert series.comparisons[1].follow_through_record_ids == ()
    assert series.comparisons[1].notice is None
    assert series.follow_through_record_ids == ("follow_001",)


def test_follow_through_overlays_cover_all_types_in_deterministic_order() -> None:
    def event(
        event_id: str,
        kind: FollowThroughEventKind,
        occurred_at: str,
        revision: int,
        *,
        snapshot_id: str | None = None,
        changed_fields: tuple[str, ...] = (),
    ) -> FollowThroughEvent:
        return FollowThroughEvent(
            id=event_id,
            record_id="follow_001",
            kind=kind,
            occurred_at=occurred_at,
            follow_through_revision=revision,
            origin=FollowThroughOrigin.API,
            note=f"Evidence for {kind.value}.",
            previous_status=FollowThroughStatus.ACTIVE,
            current_status=FollowThroughStatus.ACTIVE,
            snapshot_id=snapshot_id,
            changed_fields=changed_fields,
        )

    events = (
        event(
            "follow_evt_follow_up",
            FollowThroughEventKind.SNAPSHOT_LINKED,
            "2026-08-12T02:10:00Z",
            8,
            snapshot_id="snapshot_002",
            changed_fields=("follow_up_snapshot_id",),
        ),
        event(
            "follow_evt_abandonment",
            FollowThroughEventKind.ABANDONED,
            "2026-08-12T01:50:00Z",
            7,
        ),
        event(
            "follow_evt_creation",
            FollowThroughEventKind.CREATED,
            "2026-08-12T00:30:00Z",
            2,
        ),
        event(
            "follow_evt_observation",
            FollowThroughEventKind.OBSERVATION_ADDED,
            "2026-08-12T01:20:00Z",
            5,
        ),
        event(
            "follow_evt_baseline",
            FollowThroughEventKind.SNAPSHOT_LINKED,
            "2026-08-12T01:10:00Z",
            4,
            snapshot_id="snapshot_001",
            changed_fields=("baseline_snapshot_id",),
        ),
        event(
            "follow_evt_completion",
            FollowThroughEventKind.COMPLETED,
            "2026-08-12T01:30:00Z",
            6,
        ),
        event(
            "follow_evt_activation",
            FollowThroughEventKind.ACTIVATED,
            "2026-08-12T00:45:00Z",
            3,
        ),
    )

    series = build_longitudinal_measure_series(
        (
            _snapshot("snapshot_001", "2026-08-12T01:00:00Z", 40.0),
            _snapshot("snapshot_002", "2026-08-12T02:00:00Z", 55.0),
        ),
        attribute_id="project_clarity",
        follow_through_records=(_record(),),
        follow_through_events=events,
    )

    assert [item.overlay_type.value for item in series.overlays] == [
        "record_creation",
        "activation",
        "baseline_snapshot",
        "observation",
        "completion",
        "abandonment",
        "follow_up_snapshot",
    ]
    assert series.to_dict()["overlays"] == [item.to_dict() for item in series.overlays]


def test_one_point_series_preserves_unlinked_record_lifecycle_overlays() -> None:
    record = replace(
        _record(),
        status=FollowThroughStatus.ACTIVE,
        baseline_snapshot_id=None,
        follow_up_snapshot_id=None,
    )
    events = tuple(
        FollowThroughEvent(
            id=f"follow_evt_{kind.value}",
            record_id=record.id,
            kind=kind,
            occurred_at=f"2026-08-12T00:{minute}:00Z",
            follow_through_revision=revision,
            origin=FollowThroughOrigin.API,
            note=f"{kind.value} evidence",
            previous_status=FollowThroughStatus.ACTIVE,
            current_status=FollowThroughStatus.ACTIVE,
        )
        for kind, minute, revision in (
            (FollowThroughEventKind.CREATED, "30", 2),
            (FollowThroughEventKind.ACTIVATED, "40", 3),
            (FollowThroughEventKind.OBSERVATION_ADDED, "50", 4),
        )
    )

    series = build_longitudinal_measure_series(
        (_snapshot("snapshot_001", "2026-08-12T01:00:00Z", 40.0),),
        attribute_id="project_clarity",
        follow_through_records=(record,),
        follow_through_events=events,
    )

    assert series.follow_through_record_ids == ()
    assert [item.overlay_type.value for item in series.overlays] == [
        "record_creation",
        "activation",
        "observation",
    ]


def test_nonadjacent_snapshot_links_still_preserve_record_overlays() -> None:
    event = FollowThroughEvent(
        id="follow_evt_creation",
        record_id="follow_001",
        kind=FollowThroughEventKind.CREATED,
        occurred_at="2026-08-12T00:30:00Z",
        follow_through_revision=2,
        origin=FollowThroughOrigin.API,
        note="Record creation evidence.",
        previous_status=None,
        current_status=FollowThroughStatus.PLANNED,
    )

    series = build_longitudinal_measure_series(
        (
            _snapshot("snapshot_001", "2026-08-12T01:00:00Z", 40.0),
            _snapshot("snapshot_middle", "2026-08-12T01:30:00Z", 45.0),
            _snapshot("snapshot_002", "2026-08-12T02:00:00Z", 55.0),
        ),
        attribute_id="project_clarity",
        follow_through_records=(_record(),),
        follow_through_events=(event,),
    )

    assert all(not item.follow_through_record_ids for item in series.comparisons)
    assert [item.overlay_type.value for item in series.overlays] == ["record_creation"]
    assert series.to_dict()["notice"] == NON_CAUSALITY_NOTICE


def test_answer_semantics_and_review_cadence_break_definition_comparability() -> None:
    changed_values = {
        "true_answer_text": "Affirmative",
        "false_answer_text": "Negative",
        "true_explanation": "Changed true interpretation.",
        "false_explanation": "Changed false interpretation.",
        "review_cadence_days": 90,
    }
    for field_name, value in changed_values.items():
        before = _snapshot("snapshot_001", "2026-08-12T01:00:00Z", 40.0)
        after = _snapshot("snapshot_002", "2026-08-12T02:00:00Z", 55.0)
        after["scorecard"]["attributes"][0]["evidence"][0][field_name] = value

        series = build_longitudinal_measure_series(
            (before, after),
            attribute_id="project_clarity",
        )

        assert series.comparisons[0].comparable is False, field_name
        assert series.comparisons[0].score_delta is None, field_name


def test_swapped_true_false_polarity_breaks_definition_comparability() -> None:
    before = _snapshot("snapshot_001", "2026-08-12T01:00:00Z", 40.0)
    after = _snapshot("snapshot_002", "2026-08-12T02:00:00Z", 55.0)
    evidence = after["scorecard"]["attributes"][0]["evidence"][0]
    evidence["true_points"], evidence["false_points"] = (
        evidence["false_points"],
        evidence["true_points"],
    )

    comparison = build_longitudinal_measure_series(
        (before, after),
        attribute_id="project_clarity",
    ).comparisons[0]

    assert comparison.comparable is False
    assert comparison.score_delta is None


def test_question_source_node_breaks_definition_comparability() -> None:
    before = _snapshot("snapshot_001", "2026-08-12T01:00:00Z", 40.0)
    after = _snapshot("snapshot_002", "2026-08-12T02:00:00Z", 55.0)
    after["scorecard"]["attributes"][0]["evidence"][0]["node_id"] = "other_project"

    comparison = build_longitudinal_measure_series(
        (before, after),
        attribute_id="project_clarity",
    ).comparisons[0]

    assert comparison.comparable is False
    assert comparison.score_delta is None


def test_generated_scorecards_capture_all_semantic_fingerprint_inputs() -> None:
    workspace = default_workspace()
    responses = default_responses(workspace)
    question = next(item for item in workspace.questions if item.contributions)
    contribution = question.contributions[0]
    baseline = build_workspace_scorecard(
        workspace,
        responses,
        node_id=question.node_id,
    ).to_dict()
    baseline_attribute = next(
        item for item in baseline["attributes"] if item["attribute_id"] == contribution.attribute_id
    )
    baseline_fingerprint = measure_definition_sha256(baseline_attribute)

    def changed_question(field_name: str) -> object:
        if field_name == "true_answer_text":
            return replace(question, true_answer_text=f"{question.true_answer_text} changed")
        if field_name == "false_answer_text":
            return replace(question, false_answer_text=f"{question.false_answer_text} changed")
        if field_name == "review_cadence_days":
            cadence = (question.review_cadence_days or 1) + 1
            return replace(question, review_cadence_days=cadence)
        changed_contribution = replace(
            contribution,
            **{field_name: f"Changed {field_name}."},
        )
        return replace(
            question,
            contributions=(changed_contribution, *question.contributions[1:]),
        )

    for field_name in (
        "true_answer_text",
        "false_answer_text",
        "true_explanation",
        "false_explanation",
        "review_cadence_days",
    ):
        replacement = changed_question(field_name)
        changed_workspace = replace(
            workspace,
            questions=tuple(
                replacement if item.id == question.id else item for item in workspace.questions
            ),
        )
        changed = build_workspace_scorecard(
            changed_workspace,
            responses,
            node_id=question.node_id,
        ).to_dict()
        changed_attribute = next(
            item
            for item in changed["attributes"]
            if item["attribute_id"] == contribution.attribute_id
        )
        changed_evidence = next(
            item for item in changed_attribute["evidence"] if item["question_id"] == question.id
        )

        assert field_name in changed_evidence
        assert measure_definition_sha256(changed_attribute) != baseline_fingerprint

    description_question = replace(
        question,
        description=f"{question.description} changed",
    )
    description_workspace = replace(
        workspace,
        questions=tuple(
            description_question if item.id == question.id else item for item in workspace.questions
        ),
    )
    description_scorecard = build_workspace_scorecard(
        description_workspace,
        responses,
        node_id=question.node_id,
    ).to_dict()
    description_attribute = next(
        item
        for item in description_scorecard["attributes"]
        if item["attribute_id"] == contribution.attribute_id
    )
    assert measure_definition_sha256(description_attribute) != baseline_fingerprint

    attribute = next(item for item in workspace.attributes if item.id == contribution.attribute_id)
    measure_workspace = replace(
        workspace,
        attributes=tuple(
            replace(item, description=f"{item.description} changed")
            if item.id == attribute.id
            else item
            for item in workspace.attributes
        ),
    )
    measure_scorecard = build_workspace_scorecard(
        measure_workspace,
        responses,
        node_id=question.node_id,
    ).to_dict()
    measure_attribute = next(
        item
        for item in measure_scorecard["attributes"]
        if item["attribute_id"] == contribution.attribute_id
    )
    assert measure_definition_sha256(measure_attribute) != baseline_fingerprint

    swapped_contribution = replace(
        contribution,
        true_points=contribution.false_points,
        false_points=contribution.true_points,
    )
    polarity_question = replace(
        question,
        contributions=(swapped_contribution, *question.contributions[1:]),
    )
    polarity_workspace = replace(
        workspace,
        questions=tuple(
            polarity_question if item.id == question.id else item for item in workspace.questions
        ),
    )
    polarity_scorecard = build_workspace_scorecard(
        polarity_workspace,
        responses,
        node_id=question.node_id,
    ).to_dict()
    polarity_attribute = next(
        item
        for item in polarity_scorecard["attributes"]
        if item["attribute_id"] == contribution.attribute_id
    )
    assert measure_definition_sha256(polarity_attribute) != baseline_fingerprint


def test_project_matrix_marks_definition_incompatibility() -> None:
    first = {
        "node_id": "project_a",
        "node_path": ["Human", "Projects", "Project A"],
        "attributes": [_attribute("project_clarity", 45.0)],
    }
    second = {
        "node_id": "project_b",
        "node_path": ["Human", "Projects", "Project B"],
        "attributes": [_attribute("project_clarity", 75.0)],
    }
    second["attributes"][0]["evidence"][0]["question_text"] = "Changed definition."

    row = build_project_comparison_matrix((first, second)).rows[0]

    assert row.comparable is False
    assert row.definition_sha256 is None
    assert all(cell.comparable is False for cell in row.cells)
    assert all(cell.incompatibility_reason for cell in row.cells)


def test_response_event_counts_are_scoped_and_explicitly_available() -> None:
    before = _snapshot("snapshot_001", "2026-08-12T01:00:00Z", 40.0)
    after = _snapshot("snapshot_002", "2026-08-12T02:00:00Z", 55.0)
    before["responses_revision"] = 2
    after["responses_revision"] = 5
    events = (
        {
            "question_id": "project_clarity_question",
            "kind": "changed",
            "response_revision": 3,
        },
        {
            "question_id": "unrelated_question",
            "kind": "reaffirmed",
            "response_revision": 4,
        },
        {
            "question_id": "project_clarity_question",
            "kind": "cleared",
            "response_revision": 5,
        },
    )

    series = build_longitudinal_measure_series(
        (before, after),
        attribute_id="project_clarity",
        response_events=events,
        event_history_start_revision=1,
    )
    comparison = series.comparisons[0]

    assert comparison.response_events_available is True
    assert comparison.changed_event_count == 1
    assert comparison.reaffirmed_event_count == 0
    assert comparison.cleared_event_count == 1
