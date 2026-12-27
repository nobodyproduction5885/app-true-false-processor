from __future__ import annotations

import json
from dataclasses import replace

import pytest

from true_false_processor.workspace_defaults import default_responses, default_workspace
from true_false_processor.workspace_lifecycle import (
    LifecycleOperation,
    LifecycleOperationKind,
    apply_lifecycle_operation,
    preview_lifecycle_operation,
    search_workspace,
)
from true_false_processor.workspace_models import (
    ResponseEvent,
    ResponseEventKind,
    ResponseOrigin,
    WorkspaceAnswer,
)
from true_false_processor.workspace_scoring import build_workspace_scorecard
from true_false_processor.workspace_templates import (
    apply_workspace_template,
    clone_workspace_subtree,
    export_workspace_template,
    parse_workspace_template,
    preview_template_import,
)
from true_false_processor.workspace_validation import parse_workspace


def _operation(
    kind: LifecycleOperationKind,
    target_id: str,
    *,
    changes: dict[str, object] | None = None,
    options: dict[str, object] | None = None,
) -> LifecycleOperation:
    return LifecycleOperation(
        kind=kind,
        target_id=target_id,
        changes=dict(changes or {}),
        options=dict(options or {}),
    )


def test_preview_is_read_only_and_rename_preserves_stable_identity() -> None:
    workspace = default_workspace()
    responses = default_responses(workspace)
    original_workspace = workspace.to_dict()
    original_responses = responses.to_dict()
    operation = _operation(
        LifecycleOperationKind.UPDATE_NODE,
        "first_project",
        changes={"title": "Long Horizon Project", "description": "Renamed safely."},
    )

    preview = preview_lifecycle_operation(workspace, responses, operation)
    result = apply_lifecycle_operation(
        workspace,
        responses,
        operation,
        expected_revision=workspace.revision,
        preview_fingerprint=preview.fingerprint,
    )

    assert workspace.to_dict() == original_workspace
    assert responses.to_dict() == original_responses
    renamed = next(node for node in result.workspace.nodes if node.id == "first_project")
    assert renamed.title == "Long Horizon Project"
    assert renamed.description == "Renamed safely."
    assert renamed.id == "first_project"
    assert result.workspace.human_id == workspace.human_id


def test_stale_or_mismatched_preview_cannot_apply() -> None:
    workspace = default_workspace()
    responses = default_responses(workspace)
    operation = _operation(
        LifecycleOperationKind.UPDATE_NODE,
        "first_project",
        changes={"title": "Renamed"},
    )
    preview = preview_lifecycle_operation(workspace, responses, operation)

    with pytest.raises(ValueError, match="stale"):
        apply_lifecycle_operation(
            workspace,
            responses,
            operation,
            expected_revision=workspace.revision,
            preview_fingerprint="0" * 64,
        )

    with pytest.raises(ValueError, match="revision conflict"):
        apply_lifecycle_operation(
            replace(workspace, revision=workspace.revision + 1),
            responses,
            operation,
            expected_revision=workspace.revision,
            preview_fingerprint=preview.fingerprint,
        )


def test_archive_and_restore_project_subtree_preserve_ids_and_history_links() -> None:
    workspace = default_workspace()
    responses = default_responses(workspace)
    question = next(q for q in workspace.questions if q.node_id.startswith("first_project"))
    responses = replace(responses, values={question.id: WorkspaceAnswer.TRUE})
    archive = _operation(LifecycleOperationKind.ARCHIVE_NODE, "first_project")
    archive_preview = preview_lifecycle_operation(workspace, responses, archive)
    archived = apply_lifecycle_operation(
        workspace,
        responses,
        archive,
        expected_revision=workspace.revision,
        preview_fingerprint=archive_preview.fingerprint,
    ).workspace

    subtree = {
        node.id
        for node in archived.nodes
        if node.id == "first_project" or node.parent_id == "first_project"
    }
    assert subtree
    assert all(
        next(item for item in archived.nodes if item.id == node_id).archived for node_id in subtree
    )
    assert responses.values[question.id] is WorkspaceAnswer.TRUE

    restore = _operation(LifecycleOperationKind.RESTORE_NODE, "first_project")
    restore_preview = preview_lifecycle_operation(archived, responses, restore)
    restored = apply_lifecycle_operation(
        archived,
        responses,
        restore,
        expected_revision=archived.revision,
        preview_fingerprint=restore_preview.fingerprint,
    ).workspace
    assert all(
        not next(item for item in restored.nodes if item.id == node_id).archived
        for node_id in subtree
    )


def test_protected_nodes_cannot_be_archived_moved_or_cloned() -> None:
    workspace = default_workspace()
    responses = default_responses(workspace)
    for operation in (
        _operation(LifecycleOperationKind.ARCHIVE_NODE, "human"),
        _operation(
            LifecycleOperationKind.UPDATE_NODE,
            "projects",
            changes={"parent_id": "personal_profile"},
        ),
        _operation(LifecycleOperationKind.CLONE_SUBTREE, "human"),
    ):
        preview = preview_lifecycle_operation(workspace, responses, operation)
        with pytest.raises(ValueError):
            apply_lifecycle_operation(
                workspace,
                responses,
                operation,
                expected_revision=workspace.revision,
                preview_fingerprint=preview.fingerprint,
            )


def test_question_archive_restore_and_semantic_edit_preserve_id() -> None:
    workspace = default_workspace()
    responses = default_responses(workspace)
    question = next(q for q in workspace.questions if q.id == "personal_explore")

    archive = _operation(LifecycleOperationKind.ARCHIVE_QUESTION, question.id)
    preview = preview_lifecycle_operation(workspace, responses, archive)
    archived = apply_lifecycle_operation(
        workspace,
        responses,
        archive,
        expected_revision=workspace.revision,
        preview_fingerprint=preview.fingerprint,
    ).workspace
    assert not next(q for q in archived.questions if q.id == question.id).active

    restore = _operation(LifecycleOperationKind.RESTORE_QUESTION, question.id)
    preview = preview_lifecycle_operation(archived, responses, restore)
    restored = apply_lifecycle_operation(
        archived,
        responses,
        restore,
        expected_revision=archived.revision,
        preview_fingerprint=preview.fingerprint,
    ).workspace
    assert next(q for q in restored.questions if q.id == question.id).active

    edit = _operation(
        LifecycleOperationKind.UPDATE_QUESTION,
        question.id,
        changes={"text": "I deliberately explore unfamiliar approaches.", "order": 15},
    )
    preview = preview_lifecycle_operation(restored, responses, edit)
    edited = apply_lifecycle_operation(
        restored,
        responses,
        edit,
        expected_revision=restored.revision,
        preview_fingerprint=preview.fingerprint,
    ).workspace
    changed = next(q for q in edited.questions if q.id == question.id)
    assert changed.id == question.id
    assert changed.text == "I deliberately explore unfamiliar approaches."


def test_definition_only_clone_remaps_nodes_and_questions_without_history() -> None:
    workspace = default_workspace()
    result = clone_workspace_subtree(
        workspace,
        node_id="first_project",
        title="Second Project",
    )
    cloned_root = next(node for node in result.workspace.nodes if node.id == result.root_node_id)

    assert cloned_root.id != "first_project"
    assert cloned_root.title == "Second Project"
    assert result.preview.new_node_count >= 6
    assert result.preview.new_question_count >= 15
    assert set(result.preview.reused_attribute_ids)
    assert not (set(result.preview.question_id_map.values()) & {q.id for q in workspace.questions})


def test_node_reparent_unions_old_and_candidate_scorecard_ancestry() -> None:
    workspace = default_workspace()
    destination = clone_workspace_subtree(
        workspace,
        node_id="first_project",
        parent_id="projects",
        title="Candidate Scope Project",
    )
    workspace = destination.workspace
    responses = default_responses(workspace)
    operation = _operation(
        LifecycleOperationKind.UPDATE_NODE,
        "first_project_clarity",
        changes={"parent_id": destination.root_node_id},
    )

    preview = preview_lifecycle_operation(workspace, responses, operation)

    expected_scopes = {
        "human",
        "projects",
        "first_project",
        "first_project_clarity",
        destination.root_node_id,
    }
    assert expected_scopes <= set(preview.affected_scorecard_node_ids)
    assert expected_scopes <= set(preview.affected_node_ids)
    assert {
        question.id
        for question in workspace.questions
        if question.node_id == "first_project_clarity"
    } <= set(preview.affected_question_ids)


def test_question_move_unions_old_and_candidate_scorecard_ancestry() -> None:
    workspace = default_workspace()
    responses = default_responses(workspace)
    question = next(
        item for item in workspace.questions if item.id == "first_project_q_clarity_next"
    )
    operation = _operation(
        LifecycleOperationKind.UPDATE_QUESTION,
        question.id,
        changes={"node_id": "first_project_momentum"},
    )

    preview = preview_lifecycle_operation(workspace, responses, operation)

    assert {
        "human",
        "projects",
        "first_project",
        "first_project_clarity",
        "first_project_momentum",
    } <= set(preview.affected_scorecard_node_ids)
    assert preview.affected_question_ids == (question.id,)
    assert set(preview.affected_measure_ids) == {
        contribution.attribute_id for contribution in question.contributions
    }


def test_explicit_clone_destination_binds_candidate_scopes_without_source_history() -> None:
    workspace = default_workspace()
    source_question = next(
        item for item in workspace.questions if item.node_id == "first_project_clarity"
    )
    responses = replace(
        default_responses(workspace),
        values={source_question.id: WorkspaceAnswer.TRUE},
        events=(
            ResponseEvent(
                id="evt_source_clone_history",
                question_id=source_question.id,
                previous_value=WorkspaceAnswer.UNANSWERED,
                value=WorkspaceAnswer.TRUE,
                kind=ResponseEventKind.CHANGED,
                reviewed_at="2026-08-24T10:00:00Z",
                response_revision=2,
                origin=ResponseOrigin.CLI,
            ),
        ),
    )
    operation = _operation(
        LifecycleOperationKind.CLONE_SUBTREE,
        "first_project_clarity",
        options={"parent_id": "first_project_momentum", "title": "Candidate clone"},
    )
    expected_clone = clone_workspace_subtree(
        workspace,
        node_id="first_project_clarity",
        parent_id="first_project_momentum",
        title="Candidate clone",
    )

    preview = preview_lifecycle_operation(workspace, responses, operation)
    cloned_question_ids = set(expected_clone.preview.question_id_map.values())
    expected_measures = {
        contribution.attribute_id
        for question in expected_clone.workspace.questions
        if question.id in cloned_question_ids
        for contribution in question.contributions
    }
    reused_measures = set(expected_clone.preview.reused_attribute_ids)

    assert set(preview.affected_question_ids) == cloned_question_ids
    assert set(preview.affected_measure_ids) == expected_measures
    assert expected_measures
    assert reused_measures
    assert reused_measures <= set(preview.affected_measure_ids)
    assert expected_clone.preview.new_attribute_count == len(
        set(expected_clone.preview.attribute_id_map.values()) - reused_measures
    )
    assert source_question.id not in preview.affected_question_ids
    assert preview.current_response_question_ids == ()
    assert preview.historical_event_count == 0
    assert preview.historical_session_count == 0
    assert preview.affected_follow_through_record_ids == ()
    assert {
        "human",
        "projects",
        "first_project",
        "first_project_momentum",
    } <= set(preview.affected_scorecard_node_ids)


def test_template_contains_definitions_only_and_import_maps_conflicts() -> None:
    workspace = default_workspace()
    template = export_workspace_template(
        workspace,
        node_id="first_project",
        title="Reusable Project Health",
        author="Synthetic test author",
        tags=("project", "health"),
        created_at="2026-08-09T00:00:00Z",
    )
    parsed = parse_workspace_template(template)

    forbidden = {"values", "events", "review_sessions", "snapshots", "scorecard", "responses"}
    assert not (forbidden & set(parsed))
    assert len(parsed["content_sha256"]) == 64
    assert parsed["root_node_id"] == "first_project"

    preview = preview_template_import(workspace, parsed, parent_id="projects")
    assert preview.reused_attribute_ids
    assert preview.node_id_map["first_project"] != "first_project"
    applied = apply_workspace_template(
        workspace,
        parsed,
        parent_id="projects",
        expected_revision=workspace.revision,
        preview_fingerprint=preview.fingerprint,
    )
    assert applied.root_node_id in {node.id for node in applied.workspace.nodes}
    assert len(applied.workspace.questions) == len(workspace.questions) + len(parsed["questions"])


def test_template_hash_tampering_is_rejected() -> None:
    workspace = default_workspace()
    template = export_workspace_template(
        workspace,
        node_id="first_project",
        created_at="2026-08-09T00:00:00Z",
    )
    template["title"] = "Tampered"
    with pytest.raises(ValueError, match="content_sha256"):
        parse_workspace_template(template)


def test_search_is_local_deterministic_and_filterable() -> None:
    workspace = default_workspace()
    responses = default_responses(workspace)
    responses = replace(responses, values={"personal_explore": WorkspaceAnswer.TRUE})

    first = search_workspace(workspace, responses, query="curiosity")
    second = search_workspace(workspace, responses, query="curiosity")
    assert [item.to_dict() for item in first] == [item.to_dict() for item in second]
    assert any(item.entity_type == "measure" for item in first)

    questions = search_workspace(
        workspace,
        responses,
        query="explore",
        entity_types=("question",),
        answer_states=("true",),
    )
    assert [item.entity_id for item in questions] == ["personal_explore"]


def test_scoped_measure_archive_requires_inactive_questions_and_restores() -> None:
    workspace = default_workspace()
    responses = default_responses(workspace)
    archive_measure = _operation(LifecycleOperationKind.ARCHIVE_MEASURE, "project_clarity")
    preview = preview_lifecycle_operation(workspace, responses, archive_measure)
    blockers = {
        question.id
        for question in workspace.questions
        if question.active
        and any(item.attribute_id == "project_clarity" for item in question.contributions)
    }

    assert blockers
    assert blockers <= set(preview.affected_question_ids)
    assert all(
        any(question_id in warning for warning in preview.warnings) for question_id in blockers
    )
    with pytest.raises(ValueError, match="live questions"):
        apply_lifecycle_operation(
            workspace,
            responses,
            archive_measure,
            expected_revision=workspace.revision,
            preview_fingerprint=preview.fingerprint,
        )

    for question_id in sorted(blockers):
        operation = _operation(LifecycleOperationKind.ARCHIVE_QUESTION, question_id)
        question_preview = preview_lifecycle_operation(workspace, responses, operation)
        workspace = apply_lifecycle_operation(
            workspace,
            responses,
            operation,
            expected_revision=workspace.revision,
            preview_fingerprint=question_preview.fingerprint,
        ).workspace

    preview = preview_lifecycle_operation(workspace, responses, archive_measure)
    archived = apply_lifecycle_operation(
        workspace,
        responses,
        archive_measure,
        expected_revision=workspace.revision,
        preview_fingerprint=preview.fingerprint,
    ).workspace
    assert next(item for item in archived.attributes if item.id == "project_clarity").archived
    assert not search_workspace(
        archived,
        responses,
        query="project clarity",
        entity_types=("measure",),
        archived=False,
    )
    assert [
        item.entity_id
        for item in search_workspace(
            archived,
            responses,
            query="project clarity",
            entity_types=("measure",),
            archived=True,
        )
    ] == ["project_clarity"]
    assert "project_clarity" not in {
        item.attribute_id
        for item in build_workspace_scorecard(archived, responses).attribute_scores
    }

    restore_measure = _operation(LifecycleOperationKind.RESTORE_MEASURE, "project_clarity")
    restore_preview = preview_lifecycle_operation(archived, responses, restore_measure)
    restored = apply_lifecycle_operation(
        archived,
        responses,
        restore_measure,
        expected_revision=archived.revision,
        preview_fingerprint=restore_preview.fingerprint,
    ).workspace
    assert not next(item for item in restored.attributes if item.id == "project_clarity").archived


def test_legacy_scoped_measures_default_unarchived_without_mutating_input() -> None:
    document = default_workspace().to_dict()
    for attribute in document["attributes"]:
        attribute.pop("archived")
    original = json.dumps(document, sort_keys=True)

    parsed = parse_workspace(document)

    assert all(not attribute.archived for attribute in parsed.attributes)
    assert json.dumps(document, sort_keys=True) == original
