from __future__ import annotations

from copy import deepcopy
from pathlib import Path

import pytest

from true_false_processor.workspace_defaults import default_responses, default_workspace
from true_false_processor.workspace_follow_through import (
    measure_definition_sha256,
    measure_semantic_sha256,
)
from true_false_processor.workspace_lifecycle_service import WorkspaceLifecycleService
from true_false_processor.workspace_longitudinal import (
    build_longitudinal_measure_series,
    build_project_comparison_matrix,
)
from true_false_processor.workspace_packs import (
    apply_pack_install,
    builtin_pack,
    preview_pack_install,
)
from true_false_processor.workspace_scoring import build_workspace_scorecard
from true_false_processor.workspace_store import WorkspaceStore


def _real_cloned_project_scorecards(tmp_path: Path) -> tuple[dict, dict]:
    store = WorkspaceStore(tmp_path / "workspace")
    store.initialize()
    workspace, _responses = store.load()

    clone = WorkspaceLifecycleService(store).clone(
        node_id="first_project",
        parent_id="projects",
        title="Second Meaningful Project",
        expected_revision=workspace.revision,
    )

    workspace, responses = store.load()
    first = build_workspace_scorecard(
        workspace,
        responses,
        node_id="first_project",
    ).to_dict()
    second = build_workspace_scorecard(
        workspace,
        responses,
        node_id=clone.root_node_id,
    ).to_dict()
    return first, second


def _project_clarity_row(first: dict, second: dict):
    matrix = build_project_comparison_matrix(
        (first, second),
        attribute_ids=("project_clarity",),
    )
    return matrix, next(row for row in matrix.rows if row.attribute_id == "project_clarity")


def _project_clarity_attribute(scorecard: dict) -> dict:
    return next(
        item for item in scorecard["attributes"] if item["attribute_id"] == "project_clarity"
    )


def _real_parameterized_pack_scorecards() -> tuple[dict, dict]:
    workspace = default_workspace()
    responses = default_responses(workspace)
    pack = builtin_pack("project_health")
    bindings = {
        "project_health": {
            "parent_id": "projects",
            "root_title": "Second Packed Project",
        }
    }
    preview = preview_pack_install(
        workspace,
        responses,
        pack,
        bindings=bindings,
        source_kind="builtin",
    )
    installed = apply_pack_install(
        workspace,
        responses,
        pack,
        expected_workspace_revision=workspace.revision,
        expected_responses_revision=responses.revision,
        preview_fingerprint=preview.fingerprint,
        bindings=bindings,
        source_kind="builtin",
        installed_at="2026-08-12T00:00:00Z",
    )
    installed_responses = default_responses(installed.workspace)
    first = build_workspace_scorecard(
        installed.workspace,
        installed_responses,
        node_id="first_project",
    ).to_dict()
    second = build_workspace_scorecard(
        installed.workspace,
        installed_responses,
        node_id=preview.created_root_ids[0],
    ).to_dict()
    return first, second


@pytest.fixture(scope="module")
def real_clone_scorecards(tmp_path_factory: pytest.TempPathFactory) -> tuple[dict, dict]:
    return _real_cloned_project_scorecards(tmp_path_factory.mktemp("semantic-clone"))


@pytest.fixture(scope="module")
def real_pack_scorecards() -> tuple[dict, dict]:
    return _real_parameterized_pack_scorecards()


def _assert_distinct_sources_with_equal_semantics(first: dict, second: dict) -> None:
    first_attribute = _project_clarity_attribute(first)
    second_attribute = _project_clarity_attribute(second)
    first_question_ids = {item["question_id"] for item in first_attribute["evidence"]}
    second_question_ids = {item["question_id"] for item in second_attribute["evidence"]}
    first_source_ids = {item["node_id"] for item in first_attribute["evidence"]}
    second_source_ids = {item["node_id"] for item in second_attribute["evidence"]}

    assert first["node_id"] != second["node_id"]
    assert first_question_ids.isdisjoint(second_question_ids)
    assert first_source_ids.isdisjoint(second_source_ids)
    assert measure_definition_sha256(first_attribute) != measure_definition_sha256(second_attribute)
    assert measure_semantic_sha256(first_attribute) == measure_semantic_sha256(second_attribute)


def _one_evidence_semantic_sha256(attribute: dict, evidence: dict) -> str:
    candidate = deepcopy(attribute)
    candidate["evidence"] = [deepcopy(evidence)]
    return measure_semantic_sha256(candidate)


def test_real_cloned_projects_compare_by_semantics_not_source_ids(tmp_path: Path) -> None:
    first, second = _real_cloned_project_scorecards(tmp_path)

    matrix, row = _project_clarity_row(first, second)

    assert matrix.node_ids == tuple(sorted((first["node_id"], second["node_id"])))
    assert row.subject_scope == "project"
    assert row.comparable is True
    assert row.definition_sha256
    assert len(row.cells) == 2
    assert all(cell.comparable is True for cell in row.cells)
    assert {cell.node_id for cell in row.cells} == {first["node_id"], second["node_id"]}
    assert len({cell.definition_sha256 for cell in row.cells}) == 1
    assert len({cell.normalized_score for cell in row.cells}) == 1


def test_real_cloned_projects_reject_material_semantic_difference(tmp_path: Path) -> None:
    first, second = _real_cloned_project_scorecards(tmp_path)
    changed = deepcopy(second)
    attribute = next(
        item for item in changed["attributes"] if item["attribute_id"] == "project_clarity"
    )
    attribute["evidence"][0]["question_text"] += " Materially changed meaning."

    _matrix, row = _project_clarity_row(first, changed)

    assert row.comparable is False
    assert row.definition_sha256 is None
    assert all(cell.comparable is False for cell in row.cells)
    assert all(
        cell.incompatibility_reason == "The measure definition differs across projects."
        for cell in row.cells
    )


def test_real_clone_preserves_source_identity_but_uses_semantic_fingerprint(
    real_clone_scorecards: tuple[dict, dict],
) -> None:
    first, second = real_clone_scorecards

    _assert_distinct_sources_with_equal_semantics(first, second)
    matrix, row = _project_clarity_row(first, second)

    assert row.comparable is True
    assert row.definition_sha256 == measure_semantic_sha256(_project_clarity_attribute(first))
    assert [cell.normalized_score for cell in row.cells] == [None, None]
    assert matrix.to_dict()["combined_scores"] is None


def test_parameterized_project_health_pack_compares_by_semantics(
    real_pack_scorecards: tuple[dict, dict],
) -> None:
    first, second = real_pack_scorecards

    _assert_distinct_sources_with_equal_semantics(first, second)
    matrix, row = _project_clarity_row(first, second)

    assert row.comparable is True
    assert all(cell.comparable is True for cell in row.cells)
    assert [cell.normalized_score for cell in row.cells] == [None, None]
    assert {cell.node_title for cell in row.cells} == {
        first["node_path"][-1],
        second["node_path"][-1],
    }
    assert second["node_path"][-1] == "Second Packed Project"
    assert matrix.to_dict()["combined_scores"] is None


@pytest.mark.parametrize(
    ("location", "field_name", "changed_value"),
    (
        ("attribute", "concept_id", "materially_changed_concept"),
        ("attribute", "description", "Materially changed measure meaning."),
        ("attribute", "attribute_class", "operating_capacity"),
        ("attribute", "subject_scope", "person"),
        ("attribute", "low_label", "Materially changed low interpretation."),
        ("attribute", "high_label", "Materially changed high interpretation."),
        ("evidence", "question_text", "Materially changed question wording."),
        ("evidence", "question_description", "Materially changed question context."),
        ("evidence", "true_answer_text", "Materially changed true label."),
        ("evidence", "false_answer_text", "Materially changed false label."),
        ("evidence", "true_points", 101),
        ("evidence", "false_points", -101),
        ("evidence", "role", "secondary"),
        ("evidence", "rationale", "Materially changed contribution rationale."),
        ("evidence", "true_explanation", "Materially changed true explanation."),
        ("evidence", "false_explanation", "Materially changed false explanation."),
        ("evidence", "subject_scope", "portfolio"),
        ("evidence", "temporal_class", "historical"),
        ("evidence", "review_cadence_days", 365),
    ),
)
def test_project_matrix_rejects_each_material_semantic_change(
    real_clone_scorecards: tuple[dict, dict],
    location: str,
    field_name: str,
    changed_value: object,
) -> None:
    first, second = real_clone_scorecards
    changed = deepcopy(second)
    first_attribute = _project_clarity_attribute(first)
    changed_attribute = _project_clarity_attribute(changed)
    target = changed_attribute if location == "attribute" else changed_attribute["evidence"][0]
    target[field_name] = changed_value

    assert measure_semantic_sha256(changed_attribute) != measure_semantic_sha256(first_attribute)

    matrix, row = _project_clarity_row(first, changed)

    assert row.comparable is False
    assert row.definition_sha256 is None
    assert len(row.cells) == 2
    assert all(cell.comparable is False for cell in row.cells)
    assert all(cell.incompatibility_reason for cell in row.cells)
    assert matrix.to_dict()["combined_scores"] is None


def test_project_matrix_rejects_swapped_score_polarity(
    real_clone_scorecards: tuple[dict, dict],
) -> None:
    first, second = real_clone_scorecards
    changed = deepcopy(second)
    changed_attribute = _project_clarity_attribute(changed)
    changed_evidence = changed_attribute["evidence"][0]
    changed_evidence["true_points"], changed_evidence["false_points"] = (
        changed_evidence["false_points"],
        changed_evidence["true_points"],
    )

    assert measure_semantic_sha256(changed_attribute) != measure_semantic_sha256(
        _project_clarity_attribute(first)
    )
    matrix, row = _project_clarity_row(first, changed)
    assert row.comparable is False
    assert row.definition_sha256 is None
    assert matrix.to_dict()["combined_scores"] is None


def test_semantic_evidence_is_an_order_independent_multiset_with_duplicates(
    real_clone_scorecards: tuple[dict, dict],
) -> None:
    first, second = deepcopy(real_clone_scorecards)
    first_attribute = _project_clarity_attribute(first)
    second_attribute = _project_clarity_attribute(second)
    first_source = first_attribute["evidence"][0]
    first_source_hash = _one_evidence_semantic_sha256(first_attribute, first_source)
    second_source = next(
        item
        for item in second_attribute["evidence"]
        if _one_evidence_semantic_sha256(second_attribute, item) == first_source_hash
    )
    first_duplicate = deepcopy(first_source)
    first_duplicate["question_id"] = "first_semantic_duplicate"
    second_duplicate = deepcopy(second_source)
    second_duplicate["question_id"] = "second_semantic_duplicate"
    assert first_duplicate["question_id"] != second_duplicate["question_id"]
    assert first_duplicate["node_id"] != second_duplicate["node_id"]
    first_attribute["evidence"].append(first_duplicate)
    second_attribute["evidence"].append(second_duplicate)
    second_attribute["evidence"].reverse()

    assert len(first_attribute["evidence"]) == len(second_attribute["evidence"])
    assert measure_definition_sha256(first_attribute) != measure_definition_sha256(second_attribute)
    assert measure_semantic_sha256(first_attribute) == measure_semantic_sha256(second_attribute)
    matrix, row = _project_clarity_row(second, first)
    assert row.comparable is True
    assert matrix.to_dict()["combined_scores"] is None

    missing_duplicate = deepcopy(second)
    missing_attribute = _project_clarity_attribute(missing_duplicate)
    missing_attribute["evidence"] = [
        item
        for item in missing_attribute["evidence"]
        if item["question_id"] != "second_semantic_duplicate"
    ]

    assert len(missing_attribute["evidence"]) + 1 == len(first_attribute["evidence"])
    assert measure_semantic_sha256(first_attribute) != measure_semantic_sha256(missing_attribute)
    _matrix, missing_row = _project_clarity_row(first, missing_duplicate)
    assert missing_row.comparable is False
    assert missing_row.definition_sha256 is None


def test_runtime_and_source_state_do_not_change_semantic_equivalence(
    real_clone_scorecards: tuple[dict, dict],
) -> None:
    first, second = deepcopy(real_clone_scorecards)
    first_attribute = _project_clarity_attribute(first)
    second_attribute = _project_clarity_attribute(second)
    first_attribute.update(
        {
            "normalized_score": None,
            "completeness": 12.5,
            "title": "First display-only measure title",
            "group": "First display group",
            "interpretation": "First current interpretation",
            "review_summary": {
                "freshness": 25.0,
                "due_count": 3,
                "unanswered_count": 2,
                "untracked_count": 1,
            },
        }
    )
    second_attribute.update(
        {
            "normalized_score": 73.5,
            "completeness": 87.5,
            "title": "Second display-only measure title",
            "group": "Second display group",
            "interpretation": "Second current interpretation",
            "review_summary": {
                "freshness": 75.0,
                "due_count": 1,
                "unanswered_count": 0,
                "untracked_count": 4,
            },
        }
    )
    for index, evidence in enumerate(second_attribute["evidence"]):
        evidence.update(
            {
                "answer": "true" if index % 2 else "false",
                "contribution": 999 + index,
                "impact": 999 + index,
                "answer_explanation": f"Current answer explanation {index}",
                "review_status": "due",
                "latest_event_id": f"event_{index}",
                "latest_event_kind": "changed",
                "last_reviewed_at": "2026-08-12T00:00:00Z",
                "due_at": "2026-08-13T00:00:00Z",
                "session_id": f"session_{index}",
                "node_title": f"Second source display title {index}",
            }
        )

    assert measure_definition_sha256(first_attribute) != measure_definition_sha256(second_attribute)
    assert measure_semantic_sha256(first_attribute) == measure_semantic_sha256(second_attribute)
    matrix, row = _project_clarity_row(second, first)
    cell_by_node_id = {cell.node_id: cell for cell in row.cells}

    assert row.comparable is True
    assert matrix.node_ids == tuple(cell.node_id for cell in row.cells)
    assert cell_by_node_id[first["node_id"]].normalized_score is None
    assert cell_by_node_id[second["node_id"]].normalized_score == 73.5
    assert cell_by_node_id[first["node_id"]].completeness == 12.5
    assert cell_by_node_id[second["node_id"]].completeness == 87.5
    assert cell_by_node_id[first["node_id"]].freshness == 25.0
    assert cell_by_node_id[second["node_id"]].freshness == 75.0
    assert matrix.to_dict()["combined_scores"] is None


def test_project_matrix_order_is_deterministic_and_never_combines_scores(
    real_clone_scorecards: tuple[dict, dict],
) -> None:
    first, second = real_clone_scorecards
    forward = build_project_comparison_matrix((first, second))
    reversed_input = build_project_comparison_matrix((second, first))

    assert forward.to_dict() == reversed_input.to_dict()
    assert [row.attribute_id for row in forward.rows] == sorted(
        row.attribute_id for row in forward.rows
    )
    assert all(
        tuple(cell.node_id for cell in row.cells) == forward.node_ids for row in forward.rows
    )
    assert all(row.comparable is True for row in forward.rows)
    assert forward.to_dict()["combined_scores"] is None


def test_longitudinal_comparison_remains_source_bound_when_semantics_match(
    real_clone_scorecards: tuple[dict, dict],
) -> None:
    first, _second = real_clone_scorecards
    before_attribute = deepcopy(_project_clarity_attribute(first))
    after_attribute = deepcopy(before_attribute)
    for index, evidence in enumerate(after_attribute["evidence"]):
        evidence["question_id"] = f"historically_different_question_{index}"

    assert measure_semantic_sha256(before_attribute) == measure_semantic_sha256(after_attribute)
    assert measure_definition_sha256(before_attribute) != measure_definition_sha256(after_attribute)
    before = {
        "snapshot_id": "snapshot_before",
        "label": "Before",
        "created_at": "2026-08-12T01:00:00Z",
        "workspace_id": "workspace_same",
        "node_id": first["node_id"],
        "node_path": first["node_path"],
        "scorecard": {"attributes": [before_attribute]},
    }
    after = {
        "snapshot_id": "snapshot_after",
        "label": "After",
        "created_at": "2026-08-12T02:00:00Z",
        "workspace_id": "workspace_same",
        "node_id": first["node_id"],
        "node_path": first["node_path"],
        "scorecard": {"attributes": [after_attribute]},
    }

    series = build_longitudinal_measure_series(
        (before, after),
        attribute_id="project_clarity",
    )

    assert series.comparable_point_count == 0
    assert len(series.comparisons) == 1
    assert series.comparisons[0].comparable is False
    assert series.comparisons[0].score_delta is None
    assert "definition changed" in series.comparisons[0].reason
