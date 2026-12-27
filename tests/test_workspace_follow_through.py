from __future__ import annotations

import copy

import pytest
from jsonschema import Draft202012Validator

from true_false_processor.schema import SchemaError, load_workspace_follow_through_schema
from true_false_processor.workspace_defaults import default_responses, default_workspace
from true_false_processor.workspace_follow_through import (
    FOLLOW_THROUGH_SCHEMA_VERSION,
    NON_CAUSALITY_NOTICE,
    FollowThroughEventKind,
    FollowThroughRecord,
    FollowThroughRecordType,
    FollowThroughStatus,
    LongitudinalDirection,
    compare_longitudinal_measure,
    deterministic_insight_reference,
    empty_workspace_follow_through,
    parse_workspace_follow_through,
)


def _valid_document() -> dict[str, object]:
    workspace = default_workspace()
    node = next(item for item in workspace.nodes if item.id != workspace.human_id)
    measure = workspace.attributes[0]
    question = workspace.questions[0]
    return {
        "schema_version": "1.0",
        "workspace_id": workspace.id,
        "workspace_revision": workspace.revision,
        "revision": 2,
        "updated_at": "2026-08-12T01:00:00Z",
        "records": [
            {
                "id": "follow_001",
                "record_type": "action",
                "node_id": node.id,
                "title": "Clarify the next decision",
                "description": "Write the decision and its immediate evidence needs.",
                "status": "planned",
                "created_at": "2026-08-12T01:00:00Z",
                "updated_at": "2026-08-12T01:00:00Z",
                "target_date": "2026-08-19",
                "linked_attribute_ids": [measure.id],
                "linked_question_ids": [question.id],
                "linked_insight_id": None,
                "linked_review_session_id": None,
                "baseline_snapshot_id": None,
                "follow_up_snapshot_id": None,
                "rationale": "The linked evidence indicates that clarity is currently constrained.",
                "resolution_note": "",
                "tags": ["clarity"],
            }
        ],
        "events": [
            {
                "id": "follow_evt_001",
                "record_id": "follow_001",
                "kind": "created",
                "occurred_at": "2026-08-12T01:00:00Z",
                "follow_through_revision": 2,
                "origin": "cli",
                "note": "Created deliberately from reviewed evidence.",
                "previous_status": None,
                "current_status": "planned",
                "snapshot_id": None,
                "changed_fields": [],
            }
        ],
        "event_history_start_revision": 1,
    }


def _snapshot(snapshot_id: str, score: float, *, question_text: str = "Evidence prompt") -> dict:
    return {
        "snapshot_id": snapshot_id,
        "scorecard": {
            "attributes": [
                {
                    "attribute_id": "project_clarity",
                    "concept_id": "clarity",
                    "title": "Project Clarity",
                    "attribute_class": "project_health",
                    "subject_scope": "project",
                    "low_label": "less clear",
                    "high_label": "more clear",
                    "normalized_score": score,
                    "completeness": 100.0,
                    "review_summary": {
                        "freshness": 100.0,
                        "due_count": 0,
                        "unanswered_count": 0,
                    },
                    "evidence": [
                        {
                            "question_id": "clarity_question",
                            "question_text": question_text,
                            "minimum": -2,
                            "maximum": 2,
                            "role": "primary",
                            "rationale": "Direct evidence of project clarity.",
                            "subject_scope": "project",
                            "temporal_class": "current_state",
                        }
                    ],
                }
            ]
        },
    }


def test_follow_through_schema_is_draft_2020_12() -> None:
    schema = load_workspace_follow_through_schema()

    Draft202012Validator.check_schema(schema)
    assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    assert FOLLOW_THROUGH_SCHEMA_VERSION == "1.0"


def test_empty_document_is_separate_and_deterministic() -> None:
    workspace = default_workspace()

    document = empty_workspace_follow_through(
        workspace,
        updated_at="2026-08-12T00:00:00Z",
    )

    assert document.workspace_id == workspace.id
    assert document.workspace_revision == workspace.revision
    assert document.revision == 1
    assert document.records == ()
    assert document.events == ()
    assert parse_workspace_follow_through(document.to_dict(), workspace) == document


def test_record_types_and_statuses_are_narrow() -> None:
    assert {item.value for item in FollowThroughRecordType} == {
        "goal",
        "action",
        "experiment",
        "observation",
    }


def test_insight_reference_is_deterministic_and_path_free() -> None:
    reference = deterministic_insight_reference(
        {
            "kind": "constraint",
            "attribute_ids": ["project_clarity"],
            "evidence_ids": ["question_b", "question_a"],
        }
    )

    assert reference == ("insight:constraint:project_clarity:question_a,question_b")

    long_insight = {
        "kind": "constraint",
        "attribute_ids": ["project_clarity"],
        "evidence_ids": [f"question_{index:03d}_{'x' * 50}" for index in range(16)],
    }
    long_reference = deterministic_insight_reference(long_insight)
    assert long_reference == (
        "insight:constraint:project_clarity:"
        "sha256_d9366694482e78a54d7c4d093d539d31af3727a4d24d3a5d6b4996833a02ab68"
    )
    assert len(long_reference) <= 256

    workspace = default_workspace()
    bounded = _valid_document()
    bounded["records"][0]["linked_insight_id"] = long_reference
    assert parse_workspace_follow_through(bounded, workspace).records[0].linked_insight_id == (
        long_reference
    )
    raw = _valid_document()
    raw["records"][0]["linked_insight_id"] = "..\\private\\insight.json"
    with pytest.raises(SchemaError, match="linked_insight_id"):
        parse_workspace_follow_through(raw, workspace)
    assert {item.value for item in FollowThroughStatus} == {
        "planned",
        "active",
        "completed",
        "abandoned",
    }


def test_valid_record_and_created_event_round_trip() -> None:
    workspace = default_workspace()
    responses = default_responses(workspace)
    raw = _valid_document()

    parsed = parse_workspace_follow_through(raw, workspace, responses=responses)

    assert parsed.records[0].record_type is FollowThroughRecordType.ACTION
    assert parsed.records[0].status is FollowThroughStatus.PLANNED
    assert parsed.events[0].kind is FollowThroughEventKind.CREATED
    canonical = copy.deepcopy(raw)
    record = canonical["records"][0]
    record.pop("linked_review_session_id")
    record["linked_review_session_ids"] = []
    assert parsed.to_dict() == canonical


def test_review_session_links_preserve_old_constructor_and_normalize_plural() -> None:
    old_positional = FollowThroughRecord(
        "follow_legacy",
        FollowThroughRecordType.ACTION,
        "portfolio_review",
        "Legacy constructor",
        "",
        FollowThroughStatus.PLANNED,
        "2026-08-12T01:00:00Z",
        "2026-08-12T01:00:00Z",
        None,
        (),
        (),
        None,
        "review_one",
        None,
        None,
        "",
        "",
        (),
    )
    assert old_positional.linked_review_session_id == "review_one"
    assert old_positional.linked_review_session_ids == ("review_one",)
    assert old_positional.to_dict()["linked_review_session_ids"] == ["review_one"]
    assert "linked_review_session_id" not in old_positional.to_dict()

    plural = FollowThroughRecord(
        "follow_plural",
        FollowThroughRecordType.ACTION,
        "portfolio_review",
        "Plural links",
        "",
        FollowThroughStatus.PLANNED,
        "2026-08-12T01:00:00Z",
        "2026-08-12T01:00:00Z",
        linked_review_session_ids=("review_one", "review_two", "review_one"),
    )
    assert plural.linked_review_session_ids == ("review_one", "review_two")
    assert plural.linked_review_session_id is None


@pytest.mark.parametrize(
    ("field", "value"),
    (
        ("records", None),
        ("records", "not-an-array"),
        ("records", ["not-an-object"]),
        ("events", None),
        ("events", "not-an-array"),
        ("events", ["not-an-object"]),
    ),
)
def test_malformed_collection_shapes_raise_schema_error(field: str, value: object) -> None:
    raw = _valid_document()
    raw[field] = value
    with pytest.raises(SchemaError):
        parse_workspace_follow_through(raw, default_workspace())


def test_missing_or_malformed_canonical_review_links_are_rejected() -> None:
    workspace = default_workspace()
    missing = _valid_document()
    missing["records"][0].pop("linked_review_session_id")
    with pytest.raises(SchemaError, match="linked_review_session_ids"):
        parse_workspace_follow_through(missing, workspace)

    malformed = _valid_document()
    malformed["records"][0]["linked_review_session_ids"] = "review_one"
    with pytest.raises(SchemaError, match="linked_review_session_ids"):
        parse_workspace_follow_through(malformed, workspace)

    missing_event_fields = _valid_document()
    missing_event_fields["events"][0].pop("changed_fields")
    with pytest.raises(SchemaError, match="changed_fields"):
        parse_workspace_follow_through(missing_event_fields, workspace)


def test_blank_title_and_nonplanned_created_status_are_rejected() -> None:
    workspace = default_workspace()
    blank = _valid_document()
    blank["records"][0]["title"] = "   "
    with pytest.raises(SchemaError, match="title must not be blank"):
        parse_workspace_follow_through(blank, workspace)

    nonplanned = _valid_document()
    nonplanned["records"][0]["status"] = "active"
    nonplanned["events"][0]["current_status"] = "active"
    with pytest.raises(SchemaError, match="invalid created transition"):
        parse_workspace_follow_through(nonplanned, workspace)


def test_records_require_created_history() -> None:
    workspace = default_workspace()
    raw = _valid_document()
    raw["events"] = []

    with pytest.raises(SchemaError, match="missing created events"):
        parse_workspace_follow_through(raw, workspace)


def test_unknown_definition_links_are_rejected() -> None:
    workspace = default_workspace()
    raw = _valid_document()
    raw["records"][0]["linked_attribute_ids"] = ["missing_measure"]

    with pytest.raises(SchemaError, match="unknown measures"):
        parse_workspace_follow_through(raw, workspace)


def test_duplicate_record_and_event_ids_are_rejected() -> None:
    workspace = default_workspace()
    duplicate_record = _valid_document()
    duplicate_record["records"].append(copy.deepcopy(duplicate_record["records"][0]))

    with pytest.raises(SchemaError, match="duplicate follow-through record id"):
        parse_workspace_follow_through(duplicate_record, workspace)

    duplicate_event = _valid_document()
    duplicate_event["events"].append(copy.deepcopy(duplicate_event["events"][0]))
    duplicate_event["revision"] = 3
    duplicate_event["events"][1]["follow_through_revision"] = 3

    with pytest.raises(SchemaError, match="duplicate follow-through event id"):
        parse_workspace_follow_through(duplicate_event, workspace)


def test_event_revisions_and_transitions_are_strict() -> None:
    workspace = default_workspace()
    raw = _valid_document()
    raw["events"].append(
        {
            "id": "follow_evt_002",
            "record_id": "follow_001",
            "kind": "activated",
            "occurred_at": "2026-08-12T02:00:00Z",
            "follow_through_revision": 3,
            "origin": "browser",
            "note": "Started deliberately.",
            "previous_status": "planned",
            "current_status": "active",
            "snapshot_id": None,
            "changed_fields": [],
        }
    )
    raw["records"][0]["status"] = "active"
    raw["records"][0]["updated_at"] = "2026-08-12T02:00:00Z"
    raw["revision"] = 3

    assert (
        parse_workspace_follow_through(raw, workspace).records[0].status
        is FollowThroughStatus.ACTIVE
    )

    invalid = copy.deepcopy(raw)
    invalid["events"][1]["previous_status"] = "active"
    with pytest.raises(SchemaError, match="invalid activated transition"):
        parse_workspace_follow_through(invalid, workspace)

    out_of_order = copy.deepcopy(raw)
    out_of_order["events"][1]["follow_through_revision"] = 2
    with pytest.raises(SchemaError, match="strictly increasing"):
        parse_workspace_follow_through(out_of_order, workspace)


def test_observation_and_snapshot_events_require_explicit_content() -> None:
    workspace = default_workspace()
    raw = _valid_document()
    raw["events"].append(
        {
            "id": "follow_evt_002",
            "record_id": "follow_001",
            "kind": "observation_added",
            "occurred_at": "2026-08-12T02:00:00Z",
            "follow_through_revision": 3,
            "origin": "browser",
            "note": "",
            "previous_status": "planned",
            "current_status": "planned",
            "snapshot_id": None,
            "changed_fields": [],
        }
    )
    raw["revision"] = 3

    with pytest.raises(SchemaError, match="observation note"):
        parse_workspace_follow_through(raw, workspace)

    snapshot_event = copy.deepcopy(raw)
    snapshot_event["events"][1]["kind"] = "snapshot_linked"
    snapshot_event["events"][1]["note"] = "Linked baseline."
    with pytest.raises(SchemaError, match="identify a snapshot"):
        parse_workspace_follow_through(snapshot_event, workspace)


def test_snapshot_links_are_resolved_by_id_not_path() -> None:
    workspace = default_workspace()
    raw = _valid_document()
    raw["records"][0]["baseline_snapshot_id"] = "snapshot_001"
    raw["records"][0]["updated_at"] = "2026-08-12T02:00:00Z"
    raw["events"].append(
        {
            "id": "follow_evt_002",
            "record_id": "follow_001",
            "kind": "snapshot_linked",
            "occurred_at": "2026-08-12T02:00:00Z",
            "follow_through_revision": 3,
            "origin": "cli",
            "note": "Linked baseline.",
            "previous_status": "planned",
            "current_status": "planned",
            "snapshot_id": "snapshot_001",
            "changed_fields": ["baseline_snapshot_id"],
        }
    )
    raw["revision"] = 3

    with pytest.raises(SchemaError, match="unknown baseline snapshot"):
        parse_workspace_follow_through(raw, workspace, snapshot_ids={"snapshot_002"})

    assert (
        parse_workspace_follow_through(
            raw,
            workspace,
            snapshot_ids={"snapshot_001"},
        )
        .records[0]
        .baseline_snapshot_id
        == "snapshot_001"
    )


def test_snapshot_links_accept_full_snapshot_id_length() -> None:
    workspace = default_workspace()
    snapshot_id = "snapshot_" + "a" * 100
    raw = _valid_document()
    raw["records"][0]["baseline_snapshot_id"] = snapshot_id
    raw["records"][0]["updated_at"] = "2026-08-12T02:00:00Z"
    raw["events"].append(
        {
            "id": "follow_evt_002",
            "record_id": "follow_001",
            "kind": "snapshot_linked",
            "occurred_at": "2026-08-12T02:00:00Z",
            "follow_through_revision": 3,
            "origin": "api",
            "note": "Linked a valid long snapshot identifier.",
            "previous_status": "planned",
            "current_status": "planned",
            "snapshot_id": snapshot_id,
            "changed_fields": ["baseline_snapshot_id"],
        }
    )
    raw["revision"] = 3

    parsed = parse_workspace_follow_through(raw, workspace, snapshot_ids={snapshot_id})

    assert parsed.records[0].baseline_snapshot_id == snapshot_id


def test_comparable_measure_reports_rising_without_causality_claim() -> None:
    comparison = compare_longitudinal_measure(
        _snapshot("snapshot_before", 40.0),
        _snapshot("snapshot_after", 65.0),
        attribute_id="project_clarity",
        follow_through_record_ids=("follow_001",),
    )

    assert comparison.comparable is True
    assert comparison.direction is LongitudinalDirection.RISING
    assert comparison.score_delta == 25.0
    assert comparison.follow_through_record_ids == ("follow_001",)
    assert comparison.notice == NON_CAUSALITY_NOTICE
    assert "does not establish causation" in comparison.to_dict()["notice"]


def test_material_definition_change_blocks_numeric_trend() -> None:
    comparison = compare_longitudinal_measure(
        _snapshot("snapshot_before", 40.0, question_text="Original evidence prompt"),
        _snapshot("snapshot_after", 65.0, question_text="Materially different evidence prompt"),
        attribute_id="project_clarity",
    )

    assert comparison.comparable is False
    assert comparison.direction is LongitudinalDirection.INSUFFICIENT_COMPARABLE_EVIDENCE
    assert comparison.score_delta is None
    assert "definition changed" in comparison.reason


def test_missing_measure_reports_insufficient_comparable_evidence() -> None:
    current = _snapshot("snapshot_after", 65.0)
    current["scorecard"]["attributes"] = []

    comparison = compare_longitudinal_measure(
        _snapshot("snapshot_before", 40.0),
        current,
        attribute_id="project_clarity",
    )

    assert comparison.comparable is False
    assert comparison.direction is LongitudinalDirection.INSUFFICIENT_COMPARABLE_EVIDENCE
    assert comparison.score_delta is None
