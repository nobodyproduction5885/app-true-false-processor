from __future__ import annotations

from dataclasses import replace

from true_false_processor.workspace_defaults import default_responses, default_workspace
from true_false_processor.workspace_models import WorkspaceAnswer
from true_false_processor.workspace_scoring import build_workspace_scorecard
from true_false_processor.workspace_studio import (
    StudioOperation,
    StudioOperationKind,
    apply_studio_operation,
    preview_studio_operation,
)


def _apply(workspace, responses, operation):
    preview = preview_studio_operation(workspace, responses, operation)
    return apply_studio_operation(
        workspace,
        responses,
        operation,
        expected_revision=workspace.revision,
        preview_fingerprint=preview.fingerprint,
    ).workspace


def _measure_operation() -> StudioOperation:
    return StudioOperation(
        kind=StudioOperationKind.CREATE_MEASURE,
        target_ids=(),
        payload={
            "id": "studio_scoring_signal",
            "title": "Studio Scoring Signal",
            "description": "A transparent project-scoped Studio scoring contract.",
            "concept_id": "studio_scoring",
            "group": "Studio",
            "order": 990,
            "attribute_class": "project_health",
            "subject_scope": "project",
            "low_label": "lower Studio scoring signal",
            "high_label": "higher Studio scoring signal",
        },
        options={},
    )


def _question_operation(*, true_points: float, false_points: float) -> StudioOperation:
    return StudioOperation(
        kind=StudioOperationKind.CREATE_QUESTION,
        target_ids=(),
        payload={
            "id": "studio_scoring_question",
            "node_id": "first_project_clarity",
            "text": "The Studio scoring contract is explicit.",
            "description": "A deterministic Studio-authored scorecard acceptance question.",
            "order": 990,
            "active": True,
            "tags": ["studio", "scoring"],
            "subject_scope": "project",
            "temporal_class": "current_state",
            "review_cadence_days": 30,
            "true_answer_text": "Yes, the contract is explicit",
            "false_answer_text": "No, the contract remains unclear",
            "contributions": [
                {
                    "attribute_id": "studio_scoring_signal",
                    "true_points": true_points,
                    "false_points": false_points,
                    "role": "primary",
                    "rationale": (
                        "The authored question directly defines the Studio scoring signal."
                    ),
                    "true_explanation": "A True answer supports the Studio scoring signal.",
                    "false_explanation": "A False answer constrains the Studio scoring signal.",
                }
            ],
        },
        options={},
    )


def _workspace_with_studio_scoring(*, true_points: float = 2, false_points: float = -2):
    workspace = default_workspace()
    responses = default_responses(workspace)
    workspace = _apply(workspace, responses, _measure_operation())
    responses = default_responses(workspace)
    workspace = _apply(
        workspace,
        responses,
        _question_operation(true_points=true_points, false_points=false_points),
    )
    responses = default_responses(workspace)
    return workspace, responses


def _score(workspace, responses):
    scorecard = build_workspace_scorecard(
        workspace,
        responses,
        node_id="first_project",
        generated_at="2026-08-14T00:00:00Z",
    ).to_dict()
    return next(
        item for item in scorecard["attributes"] if item["attribute_id"] == "studio_scoring_signal"
    )


def test_studio_authored_question_is_unanswered_not_false_before_response() -> None:
    workspace, responses = _workspace_with_studio_scoring()

    attribute = _score(workspace, responses)

    assert attribute["normalized_score"] is None
    assert attribute["completeness"] == 0
    evidence = next(
        item for item in attribute["evidence"] if item["question_id"] == "studio_scoring_question"
    )
    assert evidence["answer"] == "unanswered"
    assert evidence["contribution"] == 0


def test_studio_authored_true_and_false_answers_use_explicit_points() -> None:
    workspace, responses = _workspace_with_studio_scoring()

    true_responses = replace(
        responses,
        values={**responses.values, "studio_scoring_question": WorkspaceAnswer.TRUE},
    )
    false_responses = replace(
        responses,
        values={**responses.values, "studio_scoring_question": WorkspaceAnswer.FALSE},
    )

    true_attribute = _score(workspace, true_responses)
    false_attribute = _score(workspace, false_responses)

    assert true_attribute["normalized_score"] == 100
    assert false_attribute["normalized_score"] == 0
    true_evidence = next(
        item
        for item in true_attribute["evidence"]
        if item["question_id"] == "studio_scoring_question"
    )
    false_evidence = next(
        item
        for item in false_attribute["evidence"]
        if item["question_id"] == "studio_scoring_question"
    )
    assert true_evidence["contribution"] == 2
    assert false_evidence["contribution"] == -2
    assert "supports" in true_evidence["answer_explanation"].casefold()
    assert "constrains" in false_evidence["answer_explanation"].casefold()


def test_studio_reverse_scoring_remains_explicit_and_deterministic() -> None:
    workspace, responses = _workspace_with_studio_scoring(true_points=-2, false_points=2)
    true_responses = replace(
        responses,
        values={**responses.values, "studio_scoring_question": WorkspaceAnswer.TRUE},
    )
    false_responses = replace(
        responses,
        values={**responses.values, "studio_scoring_question": WorkspaceAnswer.FALSE},
    )

    true_attribute = _score(workspace, true_responses)
    false_attribute = _score(workspace, false_responses)

    assert true_attribute["normalized_score"] == 0
    assert false_attribute["normalized_score"] == 100
    true_evidence = next(
        item
        for item in true_attribute["evidence"]
        if item["question_id"] == "studio_scoring_question"
    )
    false_evidence = next(
        item
        for item in false_attribute["evidence"]
        if item["question_id"] == "studio_scoring_question"
    )
    assert true_evidence["contribution"] == -2
    assert false_evidence["contribution"] == 2


def test_studio_scoring_does_not_create_a_concept_family_total() -> None:
    workspace, responses = _workspace_with_studio_scoring()
    responses = replace(
        responses,
        values={**responses.values, "studio_scoring_question": WorkspaceAnswer.TRUE},
    )
    scorecard = build_workspace_scorecard(
        workspace,
        responses,
        node_id="first_project",
        generated_at="2026-08-14T00:00:00Z",
    ).to_dict()

    concept = next(
        item for item in scorecard["concept_groups"] if item["concept_id"] == "studio_scoring"
    )
    assert concept["measure_ids"] == ["studio_scoring_signal"]
    assert concept.get("combined_score") is None
    assert concept.get("normalized_score") is None
