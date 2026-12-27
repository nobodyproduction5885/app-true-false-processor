from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from true_false_processor.schema import SchemaError
from true_false_processor.workspace_defaults import default_responses, default_workspace
from true_false_processor.workspace_models import (
    ResponseEventKind,
    ReviewQuestionStatus,
    ReviewSessionStatus,
    WorkspaceAnswer,
)
from true_false_processor.workspace_review import (
    build_question_review_states,
    summarize_review_states,
)
from true_false_processor.workspace_service import WorkspaceService
from true_false_processor.workspace_store import RevisionConflict, WorkspaceStore
from true_false_processor.workspace_validation import parse_workspace_responses

MOMENT = "2026-08-01T12:00:00+00:00"


def _service(tmp_path: Path) -> tuple[WorkspaceStore, WorkspaceService]:
    store = WorkspaceStore(tmp_path / "workspace")
    store.initialize()
    return store, WorkspaceService(store)


def test_identical_changed_and_cleared_answers_append_exact_events(tmp_path: Path) -> None:
    store, service = _service(tmp_path)
    _, responses = store.load()

    first = service.set_response(
        question_id="personal_explore",
        value="true",
        expected_revision=responses.revision,
        origin="cli",
        reviewed_at="2026-08-01T12:00:00+00:00",
    )
    second = service.set_response(
        question_id="personal_explore",
        value="true",
        expected_revision=first.revision,
        origin="cli",
        reviewed_at="2026-08-02T12:00:00+00:00",
    )
    third = service.set_response(
        question_id="personal_explore",
        value="false",
        expected_revision=second.revision,
        origin="browser",
        reviewed_at="2026-08-03T12:00:00+00:00",
    )
    fourth = service.set_response(
        question_id="personal_explore",
        value="unanswered",
        expected_revision=third.revision,
        origin="api",
        reviewed_at="2026-08-04T12:00:00+00:00",
    )

    assert [item.kind for item in fourth.events] == [
        ResponseEventKind.CHANGED,
        ResponseEventKind.REAFFIRMED,
        ResponseEventKind.CHANGED,
        ResponseEventKind.CLEARED,
    ]
    assert [item.response_revision for item in fourth.events] == [2, 3, 4, 5]
    assert fourth.values["personal_explore"] is WorkspaceAnswer.UNANSWERED
    assert fourth.events[1].previous_value is WorkspaceAnswer.TRUE
    assert fourth.events[1].value is WorkspaceAnswer.TRUE


def test_stale_write_creates_neither_value_change_nor_event(tmp_path: Path) -> None:
    store, service = _service(tmp_path)
    _, responses = store.load()
    saved = service.set_response(
        question_id="personal_explore",
        value="true",
        expected_revision=responses.revision,
        reviewed_at=MOMENT,
    )
    before = store.responses_path.read_bytes()

    with pytest.raises(RevisionConflict):
        service.set_response(
            question_id="personal_questions",
            value="false",
            expected_revision=responses.revision,
            reviewed_at="2026-08-02T12:00:00+00:00",
        )

    assert store.responses_path.read_bytes() == before
    _, reloaded = store.load()
    assert reloaded == saved


def test_old_answer_without_history_is_explicitly_untracked() -> None:
    workspace = default_workspace()
    responses = default_responses(workspace)
    legacy = parse_workspace_responses(
        replace(
            responses,
            values={"personal_explore": WorkspaceAnswer.TRUE},
        ).to_dict(),
        workspace,
    )

    state = next(
        item
        for item in build_question_review_states(
            workspace,
            legacy,
            node_id="personal_profile",
            as_of=MOMENT,
        )
        if item.question_id == "personal_explore"
    )
    assert state.status is ReviewQuestionStatus.UNTRACKED
    assert state.last_reviewed_at is None
    assert state.due_at is None


def test_due_status_is_deterministic_for_explicit_as_of(tmp_path: Path) -> None:
    store, service = _service(tmp_path)
    workspace, responses = store.load()
    question = next(item for item in workspace.questions if item.id == "personal_explore")
    assert question.review_cadence_days is not None
    saved = service.set_response(
        question_id=question.id,
        value="true",
        expected_revision=responses.revision,
        reviewed_at="2026-01-01T00:00:00+00:00",
    )

    current = next(
        item
        for item in build_question_review_states(
            workspace,
            saved,
            node_id="personal_profile",
            as_of="2026-01-02T00:00:00+00:00",
        )
        if item.question_id == question.id
    )
    due = next(
        item
        for item in build_question_review_states(
            workspace,
            saved,
            node_id="personal_profile",
            as_of="2027-01-01T00:00:00+00:00",
        )
        if item.question_id == question.id
    )
    assert current.status is ReviewQuestionStatus.CURRENT
    assert current.days_until_due is not None
    assert due.status is ReviewQuestionStatus.DUE
    assert due.days_overdue is not None


def test_review_summary_does_not_treat_due_as_false(tmp_path: Path) -> None:
    store, service = _service(tmp_path)
    workspace, responses = store.load()
    saved = service.set_response(
        question_id="personal_explore",
        value="true",
        expected_revision=responses.revision,
        reviewed_at="2025-01-01T00:00:00+00:00",
    )
    states = build_question_review_states(
        workspace,
        saved,
        node_id="personal_profile",
        as_of=MOMENT,
    )
    summary = summarize_review_states(states)
    answer = next(item for item in states if item.question_id == "personal_explore")

    assert answer.status is ReviewQuestionStatus.DUE
    assert answer.answer is WorkspaceAnswer.TRUE
    assert summary.due_count >= 1
    assert summary.freshness == 0.0


def test_review_session_captures_queue_and_records_session_events(tmp_path: Path) -> None:
    store, service = _service(tmp_path)
    _workspace, responses = store.load()
    session = service.start_review(
        node_id="personal_profile",
        mode="unanswered",
        expected_revision=responses.revision,
        as_of=MOMENT,
    )
    assert session.status is ReviewSessionStatus.ACTIVE
    assert session.question_ids
    assert session.unanswered_count == len(session.question_ids)

    _, after_start = store.load()
    question_id = session.question_ids[0]
    saved = service.set_response(
        question_id=question_id,
        value="true",
        expected_revision=after_start.revision,
        session_id=session.id,
        origin="browser",
        reviewed_at="2026-08-01T12:05:00+00:00",
    )
    updated = next(item for item in saved.review_sessions if item.id == session.id)
    assert updated.reviewed_question_ids == (question_id,)
    assert updated.changed_count == 1
    assert saved.events[-1].session_id == session.id


def test_review_state_and_session_queues_follow_hierarchy_order_for_all_modes(
    tmp_path: Path,
) -> None:
    store, service = _service(tmp_path)
    workspace, responses = store.load()
    due = service.set_response(
        question_id="first_project_q_purpose_meaning",
        value="true",
        expected_revision=responses.revision,
        reviewed_at="2026-01-01T00:00:00+00:00",
    )
    current = service.set_response(
        question_id="first_project_q_clarity_next",
        value="true",
        expected_revision=due.revision,
        reviewed_at="2026-07-25T00:00:00+00:00",
    )
    values = dict(current.values)
    values["first_project_q_readiness_resources"] = WorkspaceAnswer.TRUE
    seeded = store.save_responses(
        replace(current, values=values),
        expected_revision=current.revision,
    )

    all_questions = (
        "first_project_q_purpose_meaning",
        "first_project_q_purpose_explain",
        "first_project_q_purpose_intrinsic",
        "first_project_q_clarity_next",
        "first_project_q_clarity_success",
        "first_project_q_clarity_assumptions",
        "first_project_q_readiness_resources",
        "first_project_q_readiness_owner",
        "first_project_q_readiness_obstacles",
        "first_project_q_momentum_progress",
        "first_project_q_momentum_cadence",
        "first_project_q_momentum_restart",
        "first_project_q_sustainability_pace",
        "first_project_q_sustainability_capacity",
        "first_project_q_sustainability_continue",
    )
    unanswered = tuple(
        question_id
        for question_id in all_questions
        if question_id
        not in {
            "first_project_q_purpose_meaning",
            "first_project_q_clarity_next",
            "first_project_q_readiness_resources",
        }
    )
    due_or_unanswered = tuple(
        question_id
        for question_id in all_questions
        if question_id != "first_project_q_clarity_next"
    )
    expected_by_mode = {
        "due": (
            "first_project_q_purpose_meaning",
            "first_project_q_readiness_resources",
        ),
        "unanswered": unanswered,
        "due_or_unanswered": due_or_unanswered,
        "all": all_questions,
    }

    states = build_question_review_states(
        workspace,
        seeded,
        node_id="first_project",
        as_of=MOMENT,
    )
    assert tuple(state.question_id for state in states) == all_questions

    for mode, expected_queue in expected_by_mode.items():
        _, before_start = store.load()
        session = service.start_review(
            node_id="first_project",
            mode=mode,
            expected_revision=before_start.revision,
            as_of=MOMENT,
        )
        assert session.question_ids == expected_queue
        _, started = store.load()
        service.abandon_review(
            session_id=session.id,
            expected_revision=started.revision,
            completed_at="2026-08-01T12:01:00+00:00",
        )


def test_only_one_active_review_session_is_allowed(tmp_path: Path) -> None:
    store, service = _service(tmp_path)
    _, responses = store.load()
    service.start_review(
        node_id="personal_profile",
        mode="unanswered",
        expected_revision=responses.revision,
        as_of=MOMENT,
    )
    _, saved = store.load()
    with pytest.raises(ValueError, match="active review session"):
        service.start_review(
            node_id="first_project",
            mode="all",
            expected_revision=saved.revision,
            as_of="2026-08-01T13:00:00+00:00",
        )


def test_review_answer_must_belong_to_captured_queue(tmp_path: Path) -> None:
    store, service = _service(tmp_path)
    _, responses = store.load()
    session = service.start_review(
        node_id="personal_profile",
        mode="unanswered",
        expected_revision=responses.revision,
        as_of=MOMENT,
    )
    _, saved = store.load()
    with pytest.raises(ValueError, match="not part of review session"):
        service.set_response(
            question_id="first_project_q_purpose_meaning",
            value="true",
            expected_revision=saved.revision,
            session_id=session.id,
            reviewed_at="2026-08-01T12:10:00+00:00",
        )


def test_partial_review_can_complete_without_losing_remaining_count(tmp_path: Path) -> None:
    store, service = _service(tmp_path)
    _, responses = store.load()
    session = service.start_review(
        node_id="personal_profile",
        mode="unanswered",
        expected_revision=responses.revision,
        as_of=MOMENT,
    )
    _, saved = store.load()
    answered = service.set_response(
        question_id=session.question_ids[0],
        value="true",
        expected_revision=saved.revision,
        session_id=session.id,
        reviewed_at="2026-08-01T12:05:00+00:00",
    )
    closed = service.complete_review(
        session_id=session.id,
        expected_revision=answered.revision,
        completed_at="2026-08-01T12:30:00+00:00",
    )
    assert closed.status is ReviewSessionStatus.COMPLETED
    assert closed.end_response_revision == answered.revision + 1
    assert closed.unanswered_count == len(session.question_ids) - 1


def test_abandon_preserves_answer_events(tmp_path: Path) -> None:
    store, service = _service(tmp_path)
    _, responses = store.load()
    session = service.start_review(
        node_id="personal_profile",
        mode="unanswered",
        expected_revision=responses.revision,
        as_of=MOMENT,
    )
    _, saved = store.load()
    answered = service.set_response(
        question_id=session.question_ids[0],
        value="false",
        expected_revision=saved.revision,
        session_id=session.id,
        reviewed_at="2026-08-01T12:05:00+00:00",
    )
    event_id = answered.events[-1].id
    abandoned = service.abandon_review(
        session_id=session.id,
        expected_revision=answered.revision,
        completed_at="2026-08-01T12:10:00+00:00",
    )
    _, final = store.load()
    assert abandoned.status is ReviewSessionStatus.ABANDONED
    assert any(event.id == event_id for event in final.events)


def test_response_parser_rejects_inconsistent_event_kind() -> None:
    workspace = default_workspace()
    responses = default_responses(workspace).to_dict()
    responses["revision"] = 2
    responses["values"] = {"personal_explore": "true"}
    responses["events"] = [
        {
            "id": "evt_bad",
            "question_id": "personal_explore",
            "previous_value": "unanswered",
            "value": "true",
            "kind": "reaffirmed",
            "reviewed_at": MOMENT,
            "response_revision": 2,
            "origin": "api",
            "session_id": None,
        }
    ]

    with pytest.raises(SchemaError, match="kind reaffirmed does not match"):
        parse_workspace_responses(responses, workspace)


def test_response_parser_rejects_discontinuous_event_chain(tmp_path: Path) -> None:
    store, service = _service(tmp_path)
    workspace, responses = store.load()
    first = service.set_response(
        question_id="personal_explore",
        value="true",
        expected_revision=responses.revision,
        reviewed_at=MOMENT,
    )
    second = service.set_response(
        question_id="personal_explore",
        value="true",
        expected_revision=first.revision,
        reviewed_at="2026-08-01T12:05:00+00:00",
    ).to_dict()
    second["events"][1]["previous_value"] = "false"
    second["events"][1]["kind"] = "changed"

    with pytest.raises(SchemaError, match="previous value does not continue"):
        parse_workspace_responses(second, workspace)


def test_response_parser_rejects_current_value_that_disagrees_with_history(
    tmp_path: Path,
) -> None:
    store, service = _service(tmp_path)
    workspace, responses = store.load()
    document = service.set_response(
        question_id="personal_explore",
        value="true",
        expected_revision=responses.revision,
        reviewed_at=MOMENT,
    ).to_dict()
    document["values"]["personal_explore"] = "false"

    with pytest.raises(SchemaError, match="does not match its latest event"):
        parse_workspace_responses(document, workspace)


def test_response_parser_rejects_active_session_queue_outside_scope(
    tmp_path: Path,
) -> None:
    store, service = _service(tmp_path)
    workspace, responses = store.load()
    service.start_review(
        node_id="personal_profile",
        mode="unanswered",
        expected_revision=responses.revision,
        as_of=MOMENT,
    )
    _, started = store.load()
    document = started.to_dict()
    document["review_sessions"][0]["question_ids"] = ["first_project_q_purpose_meaning"]
    document["review_sessions"][0]["unanswered_count"] = 1

    with pytest.raises(SchemaError, match="contains unavailable questions"):
        parse_workspace_responses(document, workspace)


def test_response_parser_rejects_inconsistent_active_unanswered_count(
    tmp_path: Path,
) -> None:
    store, service = _service(tmp_path)
    workspace, responses = store.load()
    service.start_review(
        node_id="personal_profile",
        mode="unanswered",
        expected_revision=responses.revision,
        as_of=MOMENT,
    )
    _, started = store.load()
    document = started.to_dict()
    document["review_sessions"][0]["unanswered_count"] += 1

    with pytest.raises(SchemaError, match="unanswered_count is inconsistent"):
        parse_workspace_responses(document, workspace)


def test_response_parser_rejects_event_after_closed_session(tmp_path: Path) -> None:
    store, service = _service(tmp_path)
    workspace, responses = store.load()
    session = service.start_review(
        node_id="personal_profile",
        mode="unanswered",
        expected_revision=responses.revision,
        as_of=MOMENT,
    )
    _, started = store.load()
    answered = service.set_response(
        question_id=session.question_ids[0],
        value="true",
        session_id=session.id,
        expected_revision=started.revision,
        reviewed_at="2026-08-01T12:05:00+00:00",
    )
    service.complete_review(
        session_id=session.id,
        expected_revision=answered.revision,
        completed_at="2026-08-01T12:10:00+00:00",
    )
    _, closed = store.load()
    document = closed.to_dict()
    document["revision"] += 1
    document["events"][0]["response_revision"] = document["revision"]

    with pytest.raises(SchemaError, match="follows closed review session"):
        parse_workspace_responses(document, workspace)


def test_default_workspace_has_intentional_cadence_for_all_36_questions() -> None:
    expected = {
        **dict.fromkeys(
            (
                "first_project_q_clarity_next",
                "first_project_q_clarity_success",
                "first_project_q_clarity_assumptions",
                "first_project_q_readiness_resources",
                "first_project_q_readiness_owner",
                "first_project_q_readiness_obstacles",
                "first_project_q_momentum_progress",
                "first_project_q_momentum_cadence",
                "first_project_q_momentum_restart",
                "portfolio_capacity_fit",
                "portfolio_attention_balance",
            ),
            14,
        ),
        **dict.fromkeys(
            (
                "first_project_q_purpose_meaning",
                "first_project_q_purpose_explain",
                "first_project_q_purpose_intrinsic",
                "first_project_q_sustainability_pace",
                "first_project_q_sustainability_capacity",
                "first_project_q_sustainability_continue",
                "personal_questions",
                "personal_novelty",
                "personal_plan",
                "personal_systems",
                "personal_flexible_only",
                "personal_start",
                "personal_ownership",
                "personal_permission",
                "personal_review",
                "personal_name_reason",
                "personal_rush",
                "personal_adjust",
                "personal_failure",
                "personal_feedback",
                "personal_maintain",
                "personal_help",
                "portfolio_commitments_fit",
            ),
            30,
        ),
        "personal_explore": 90,
        "personal_change": 90,
    }
    workspace = default_workspace()

    assert len(expected) == 36
    assert {
        question.id: question.review_cadence_days for question in workspace.questions
    } == expected
