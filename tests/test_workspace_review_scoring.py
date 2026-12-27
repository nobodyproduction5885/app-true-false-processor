from __future__ import annotations

from dataclasses import replace

import pytest

from true_false_processor.workspace_defaults import default_responses, default_workspace
from true_false_processor.workspace_models import (
    AttributeScore,
    InsightKind,
    ResponseEvent,
    ResponseEventKind,
    ResponseOrigin,
    ReviewMode,
    ReviewQuestionStatus,
    ReviewSession,
    ReviewSessionStatus,
    WorkspaceAnswer,
    WorkspaceResponses,
    WorkspaceScorecard,
)
from true_false_processor.workspace_review import build_question_review_states
from true_false_processor.workspace_scoring import build_workspace_scorecard, node_path
from true_false_processor.workspace_validation import parse_workspace, parse_workspace_responses

AS_OF = "2026-08-01T00:00:00+00:00"


def _event(
    event_id: str,
    question_id: str,
    value: WorkspaceAnswer,
    *,
    reviewed_at: str,
    response_revision: int,
    previous_value: WorkspaceAnswer = WorkspaceAnswer.UNANSWERED,
    session_id: str | None = None,
) -> ResponseEvent:
    if previous_value is value:
        kind = ResponseEventKind.REAFFIRMED
    elif value is WorkspaceAnswer.UNANSWERED:
        kind = ResponseEventKind.CLEARED
    else:
        kind = ResponseEventKind.CHANGED
    return ResponseEvent(
        id=event_id,
        question_id=question_id,
        previous_value=previous_value,
        value=value,
        kind=kind,
        reviewed_at=reviewed_at,
        response_revision=response_revision,
        origin=ResponseOrigin.API,
        session_id=session_id,
    )


def _responses(
    values: dict[str, WorkspaceAnswer],
    *,
    events: tuple[ResponseEvent, ...] = (),
    sessions: tuple[ReviewSession, ...] = (),
) -> WorkspaceResponses:
    workspace = default_workspace()
    revision = max((1, *(event.response_revision for event in events)))
    candidate = replace(
        default_responses(workspace),
        revision=revision,
        updated_at=AS_OF,
        values=values,
        events=events,
        review_sessions=sessions,
    )
    return parse_workspace_responses(candidate.to_dict(), workspace)


def _numeric_projection(scorecard: WorkspaceScorecard) -> tuple[object, ...]:
    return tuple(
        (
            item.attribute_id,
            item.raw_score,
            item.answered_minimum,
            item.answered_maximum,
            item.normalized_score,
            item.centered_score,
            item.completeness,
            item.answered_count,
            item.question_count,
            tuple(
                (
                    evidence.node_id,
                    evidence.question_id,
                    evidence.answer,
                    evidence.contribution,
                    evidence.minimum,
                    evidence.maximum,
                )
                for evidence in item.evidence
            ),
        )
        for item in scorecard.attribute_scores
    )


def _attribute(scorecard: WorkspaceScorecard, attribute_id: str) -> AttributeScore:
    return next(item for item in scorecard.attribute_scores if item.attribute_id == attribute_id)


def test_explicit_blank_review_timestamps_are_not_treated_as_omitted() -> None:
    workspace = default_workspace()
    responses = default_responses(workspace)

    with pytest.raises(ValueError):
        build_question_review_states(workspace, responses, as_of="")
    with pytest.raises(ValueError):
        build_workspace_scorecard(workspace, responses, generated_at="")


def test_due_true_and_false_keep_identical_score_math_and_gain_event_metadata() -> None:
    workspace = default_workspace()
    values = {
        "first_project_q_clarity_next": WorkspaceAnswer.TRUE,
        "first_project_q_clarity_assumptions": WorkspaceAnswer.FALSE,
    }
    untracked = _responses(values)
    tracked = _responses(
        values,
        events=(
            _event(
                "evt_due_true",
                "first_project_q_clarity_next",
                WorkspaceAnswer.TRUE,
                reviewed_at="2026-01-01T00:00:00+00:00",
                response_revision=2,
            ),
            _event(
                "evt_due_false",
                "first_project_q_clarity_assumptions",
                WorkspaceAnswer.FALSE,
                reviewed_at="2026-01-02T00:00:00+00:00",
                response_revision=3,
            ),
        ),
    )

    legacy_scorecard = build_workspace_scorecard(
        workspace,
        untracked,
        node_id="first_project",
        generated_at=AS_OF,
    )
    due_scorecard = build_workspace_scorecard(
        workspace,
        tracked,
        node_id="first_project",
        generated_at=AS_OF,
    )

    assert _numeric_projection(due_scorecard) == _numeric_projection(legacy_scorecard)
    clarity = _attribute(due_scorecard, "project_clarity")
    evidence = {item.question_id: item for item in clarity.evidence}
    true_item = evidence["first_project_q_clarity_next"]
    false_item = evidence["first_project_q_clarity_assumptions"]
    assert (true_item.answer, true_item.contribution) == (WorkspaceAnswer.TRUE, 2.0)
    assert (false_item.answer, false_item.contribution) == (WorkspaceAnswer.FALSE, 1.0)
    assert true_item.review_status is ReviewQuestionStatus.DUE
    assert false_item.review_status is ReviewQuestionStatus.DUE
    assert true_item.latest_event_id == "evt_due_true"
    assert false_item.latest_event_kind is ResponseEventKind.CHANGED
    assert true_item.last_reviewed_at == "2026-01-01T00:00:00+00:00"
    assert true_item.due_at == "2026-01-15T00:00:00Z"
    assert true_item.session_id is None


def test_source_measure_and_scorecard_summaries_use_unique_contributing_questions() -> None:
    base = default_workspace()
    workspace = parse_workspace(
        replace(
            base,
            questions=tuple(
                replace(question, review_cadence_days=None)
                if question.id == "first_project_q_purpose_explain"
                else question
                for question in base.questions
            ),
        ).to_dict()
    )
    values = {
        "first_project_q_clarity_next": WorkspaceAnswer.TRUE,
        "first_project_q_clarity_success": WorkspaceAnswer.TRUE,
        "first_project_q_clarity_assumptions": WorkspaceAnswer.FALSE,
        "first_project_q_purpose_explain": WorkspaceAnswer.TRUE,
    }
    responses = parse_workspace_responses(
        replace(
            default_responses(workspace),
            revision=4,
            updated_at=AS_OF,
            values=values,
            events=(
                _event(
                    "evt_due",
                    "first_project_q_clarity_success",
                    WorkspaceAnswer.TRUE,
                    reviewed_at="2026-01-01T00:00:00+00:00",
                    response_revision=2,
                ),
                _event(
                    "evt_unscheduled",
                    "first_project_q_purpose_explain",
                    WorkspaceAnswer.TRUE,
                    reviewed_at="2026-07-15T00:00:00+00:00",
                    response_revision=3,
                ),
                _event(
                    "evt_current",
                    "first_project_q_clarity_next",
                    WorkspaceAnswer.TRUE,
                    reviewed_at="2026-07-25T00:00:00+00:00",
                    response_revision=4,
                ),
            ),
        ).to_dict(),
        workspace,
    )

    scorecard = build_workspace_scorecard(
        workspace,
        responses,
        node_id="first_project",
        generated_at=AS_OF,
    )
    clarity = _attribute(scorecard, "project_clarity")
    summary = clarity.review_summary
    assert summary.to_dict() == {
        "current_count": 1,
        "due_count": 1,
        "unanswered_count": 0,
        "untracked_count": 1,
        "unscheduled_count": 1,
        "inactive_count": 0,
        "tracked_scheduled_count": 2,
        "freshness": 50.0,
        "earliest_due_at": "2026-01-15T00:00:00Z",
        "most_overdue_days": 198,
    }
    sources = {item.node_id: item for item in clarity.source_breakdown}
    clarity_source = sources["first_project_clarity"].review_summary
    purpose_source = sources["first_project_purpose"].review_summary
    assert (clarity_source.current_count, clarity_source.due_count) == (1, 1)
    assert clarity_source.untracked_count == 1
    assert clarity_source.freshness == 50.0
    assert purpose_source.unscheduled_count == 1
    assert purpose_source.freshness is None
    assert scorecard.review_summary.current_count == 1
    assert scorecard.review_summary.due_count == 1
    assert scorecard.review_summary.untracked_count == 1
    assert scorecard.review_summary.unscheduled_count == 1
    assert scorecard.review_summary.unanswered_count == 11
    assert scorecard.review_summary.freshness == 50.0


def test_scorecard_review_summary_includes_inactive_scope_without_scoring_it() -> None:
    base = default_workspace()
    inactive_question_id = "first_project_q_sustainability_continue"
    workspace = parse_workspace(
        replace(
            base,
            questions=tuple(
                replace(question, active=False) if question.id == inactive_question_id else question
                for question in base.questions
            ),
        ).to_dict()
    )
    scorecard = build_workspace_scorecard(
        workspace,
        default_responses(workspace),
        node_id="first_project",
        generated_at=AS_OF,
    )

    scored_evidence_ids = {
        evidence.question_id
        for attribute in scorecard.attribute_scores
        for evidence in attribute.evidence
    }
    assert inactive_question_id not in scored_evidence_ids
    assert scorecard.question_count == 14
    assert scorecard.answered_question_count == 0
    assert scorecard.review_summary.inactive_count == 1
    assert scorecard.review_summary.unanswered_count == 14
    assert all(
        attribute.review_summary.inactive_count == 0
        and all(source.review_summary.inactive_count == 0 for source in attribute.source_breakdown)
        for attribute in scorecard.attribute_scores
    )


@pytest.mark.parametrize(
    ("event_times", "expected_freshness"),
    (
        ({}, None),
        ({"first_project_q_clarity_next": "2026-01-01T00:00:00+00:00"}, 0.0),
        ({"first_project_q_clarity_next": "2026-07-25T00:00:00+00:00"}, 100.0),
        (
            {
                "first_project_q_clarity_next": "2026-01-01T00:00:00+00:00",
                "first_project_q_clarity_success": "2026-07-25T00:00:00+00:00",
            },
            50.0,
        ),
    ),
)
def test_freshness_null_zero_partial_and_full_excludes_unanswered_and_untracked(
    event_times: dict[str, str],
    expected_freshness: float | None,
) -> None:
    workspace = default_workspace()
    question_ids = tuple(event_times) or ("first_project_q_clarity_next",)
    values = {question_id: WorkspaceAnswer.TRUE for question_id in question_ids}
    events = tuple(
        _event(
            f"evt_{index}",
            question_id,
            WorkspaceAnswer.TRUE,
            reviewed_at=reviewed_at,
            response_revision=index + 2,
        )
        for index, (question_id, reviewed_at) in enumerate(event_times.items())
    )
    scorecard = build_workspace_scorecard(
        workspace,
        _responses(values, events=events),
        node_id="first_project",
        generated_at=AS_OF,
    )
    clarity = _attribute(scorecard, "project_clarity")

    assert clarity.review_summary.freshness == expected_freshness
    assert scorecard.review_summary.freshness == expected_freshness


def test_review_insights_are_cautious_linked_bounded_and_deterministic() -> None:
    workspace = default_workspace()
    session_id = "review_recent_change"
    recent_question = "first_project_q_purpose_explain"
    events = (
        _event(
            "evt_due_next",
            "first_project_q_clarity_next",
            WorkspaceAnswer.TRUE,
            reviewed_at="2026-01-01T00:00:00+00:00",
            response_revision=2,
        ),
        _event(
            "evt_due_success",
            "first_project_q_clarity_success",
            WorkspaceAnswer.TRUE,
            reviewed_at="2026-01-02T00:00:00+00:00",
            response_revision=3,
        ),
        _event(
            "evt_recent_change",
            recent_question,
            WorkspaceAnswer.TRUE,
            reviewed_at="2026-07-25T00:00:00+00:00",
            response_revision=4,
            session_id=session_id,
        ),
    )
    session = ReviewSession(
        id=session_id,
        node_id="first_project",
        node_path=node_path(workspace, "first_project"),
        mode=ReviewMode.ALL,
        question_ids=(recent_question,),
        started_at="2026-07-24T00:00:00+00:00",
        start_response_revision=3,
        status=ReviewSessionStatus.ACTIVE,
        reviewed_question_ids=(recent_question,),
        changed_count=1,
        unanswered_count=0,
    )
    responses = _responses(
        {
            "first_project_q_clarity_next": WorkspaceAnswer.TRUE,
            "first_project_q_clarity_success": WorkspaceAnswer.TRUE,
            "first_project_q_clarity_assumptions": WorkspaceAnswer.FALSE,
            recent_question: WorkspaceAnswer.TRUE,
        },
        events=events,
        sessions=(session,),
    )

    first = build_workspace_scorecard(
        workspace,
        responses,
        node_id="first_project",
        generated_at=AS_OF,
    )
    second = build_workspace_scorecard(
        workspace,
        responses,
        node_id="first_project",
        generated_at=AS_OF,
    )
    assert first.to_dict() == second.to_dict()

    review_insights = tuple(
        item
        for item in first.insights
        if item.kind
        in {InsightKind.REVIEW_DUE, InsightKind.UNTRACKED_EVIDENCE, InsightKind.RECENT_CHANGE}
    )
    by_title = {item.title: item for item in review_insights}
    assert "Review due: Project Clarity" in by_title
    assert "Review timing unknown: Project Clarity" in by_title
    assert "High score with low freshness: Project Clarity" in by_title
    assert "Recently changed evidence: Project Clarity" in by_title
    assert len(review_insights) <= 8
    assert len(
        {(item.kind, item.title, item.attribute_ids, item.evidence_ids) for item in review_insights}
    ) == len(review_insights)
    for title in (
        "Review due: Project Clarity",
        "Review timing unknown: Project Clarity",
        "High score with low freshness: Project Clarity",
        "Recently changed evidence: Project Clarity",
    ):
        insight = by_title[title]
        assert insight.attribute_ids == ("project_clarity",)
        assert insight.evidence_ids
    assert (
        "not truth, accuracy, or validity"
        in by_title["High score with low freshness: Project Clarity"].summary
    )

    clarity = _attribute(first, "project_clarity")
    recent = next(item for item in clarity.evidence if item.question_id == recent_question)
    assert recent.latest_event_kind is ResponseEventKind.CHANGED
    assert recent.session_id == session_id


def test_recent_change_insight_survives_a_later_reaffirmation() -> None:
    workspace = default_workspace()
    question_id = "first_project_q_purpose_explain"
    responses = _responses(
        {question_id: WorkspaceAnswer.TRUE},
        events=(
            _event(
                "evt_recent_change",
                question_id,
                WorkspaceAnswer.TRUE,
                reviewed_at="2026-07-25T00:00:00+00:00",
                response_revision=2,
            ),
            _event(
                "evt_later_reaffirmation",
                question_id,
                WorkspaceAnswer.TRUE,
                previous_value=WorkspaceAnswer.TRUE,
                reviewed_at="2026-07-26T00:00:00+00:00",
                response_revision=3,
            ),
        ),
    )

    scorecard = build_workspace_scorecard(
        workspace,
        responses,
        node_id="first_project",
        generated_at=AS_OF,
    )
    evidence = next(
        item
        for score in scorecard.attribute_scores
        for item in score.evidence
        if item.question_id == question_id
    )
    recent_change_insights = tuple(
        item
        for item in scorecard.insights
        if item.kind is InsightKind.RECENT_CHANGE and question_id in item.evidence_ids
    )

    assert evidence.latest_event_kind is ResponseEventKind.REAFFIRMED
    assert recent_change_insights
