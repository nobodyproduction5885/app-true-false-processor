from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from true_false_processor.workspace_defaults import default_responses, default_workspace
from true_false_processor.workspace_lifecycle import (
    LifecycleOperation,
    LifecycleOperationKind,
    apply_lifecycle_operation,
    preview_lifecycle_operation,
)
from true_false_processor.workspace_models import (
    ResponseEvent,
    ResponseEventKind,
    ResponseOrigin,
    ReviewMode,
    ReviewSession,
    WorkspaceAnswer,
)


def _operation(
    kind: LifecycleOperationKind,
    target_id: str,
    *,
    changes: dict[str, object] | None = None,
) -> LifecycleOperation:
    return LifecycleOperation(
        kind=kind,
        target_id=target_id,
        changes=dict(changes or {}),
        options={},
    )


def test_preview_fingerprint_changes_when_response_or_history_impact_changes() -> None:
    workspace = default_workspace()
    responses = default_responses(workspace)
    operation = _operation(LifecycleOperationKind.ARCHIVE_NODE, "first_project")
    first = preview_lifecycle_operation(workspace, responses, operation)

    question_id = next(
        question.id
        for question in workspace.questions
        if question.node_id.startswith("first_project")
    )
    changed = replace(
        responses,
        revision=responses.revision + 1,
        values={question_id: WorkspaceAnswer.TRUE},
        events=(
            ResponseEvent(
                id="evt_contract_edge",
                question_id=question_id,
                previous_value=WorkspaceAnswer.UNANSWERED,
                value=WorkspaceAnswer.TRUE,
                kind=ResponseEventKind.CHANGED,
                reviewed_at="2026-08-09T00:00:00Z",
                response_revision=responses.revision + 1,
                origin=ResponseOrigin.CLI,
            ),
        ),
        event_history_start_revision=responses.revision,
    )
    second = preview_lifecycle_operation(workspace, changed, operation)

    assert second.current_response_question_ids == (question_id,)
    assert second.historical_event_count == 1
    assert second.fingerprint != first.fingerprint

    with pytest.raises(ValueError, match="stale"):
        apply_lifecycle_operation(
            workspace,
            changed,
            operation,
            expected_revision=workspace.revision,
            preview_fingerprint=first.fingerprint,
        )


def test_archive_rejects_active_review_queue_intersection() -> None:
    workspace = default_workspace()
    responses = default_responses(workspace)
    project_question = next(
        question.id
        for question in workspace.questions
        if question.node_id.startswith("first_project")
    )
    session = ReviewSession(
        id="review_contract_edge",
        node_id="first_project",
        node_path=("My Human Profile", "Projects", "First Project"),
        mode=ReviewMode.ALL,
        question_ids=(project_question,),
        started_at="2026-08-09T00:00:00Z",
        start_response_revision=responses.revision,
        unanswered_count=1,
    )
    responses = replace(responses, review_sessions=(session,))
    operation = _operation(LifecycleOperationKind.ARCHIVE_NODE, "first_project")
    preview = preview_lifecycle_operation(workspace, responses, operation)

    assert preview.historical_session_count == 1
    with pytest.raises(ValueError, match="active review"):
        apply_lifecycle_operation(
            workspace,
            responses,
            operation,
            expected_revision=workspace.revision,
            preview_fingerprint=preview.fingerprint,
        )


def test_question_archive_rejects_active_review_queue_membership() -> None:
    workspace = default_workspace()
    responses = default_responses(workspace)
    question_id = "personal_explore"
    session = ReviewSession(
        id="review_personal_contract_edge",
        node_id="personal_profile",
        node_path=("My Human Profile", "Personal Profile"),
        mode=ReviewMode.ALL,
        question_ids=(question_id,),
        started_at="2026-08-09T00:00:00Z",
        start_response_revision=responses.revision,
        unanswered_count=1,
    )
    responses = replace(responses, review_sessions=(session,))
    operation = _operation(LifecycleOperationKind.ARCHIVE_QUESTION, question_id)
    preview = preview_lifecycle_operation(workspace, responses, operation)

    with pytest.raises(ValueError, match="active review"):
        apply_lifecycle_operation(
            workspace,
            responses,
            operation,
            expected_revision=workspace.revision,
            preview_fingerprint=preview.fingerprint,
        )


def test_category_move_cannot_change_question_subject_scope() -> None:
    workspace = default_workspace()
    responses = default_responses(workspace)
    operation = _operation(
        LifecycleOperationKind.UPDATE_NODE,
        "first_project_clarity",
        changes={"parent_id": "personal_profile"},
    )
    preview = preview_lifecycle_operation(workspace, responses, operation)

    with pytest.raises(ValueError, match="scope"):
        apply_lifecycle_operation(
            workspace,
            responses,
            operation,
            expected_revision=workspace.revision,
            preview_fingerprint=preview.fingerprint,
        )


def test_apply_keeps_response_bytes_and_history_unchanged_in_pure_layer(tmp_path: Path) -> None:
    workspace = default_workspace()
    responses = default_responses(workspace)
    operation = _operation(
        LifecycleOperationKind.UPDATE_NODE,
        "first_project",
        changes={"title": "Renamed Project"},
    )
    preview = preview_lifecycle_operation(workspace, responses, operation)
    before = responses.to_dict()

    result = apply_lifecycle_operation(
        workspace,
        responses,
        operation,
        expected_revision=workspace.revision,
        preview_fingerprint=preview.fingerprint,
    )

    assert result.workspace.id == workspace.id
    assert responses.to_dict() == before
