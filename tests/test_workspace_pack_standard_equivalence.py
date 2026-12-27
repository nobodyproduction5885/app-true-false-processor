from __future__ import annotations

from dataclasses import replace

from true_false_processor.workspace_defaults import default_responses, default_workspace
from true_false_processor.workspace_models import WorkspaceAnswer
from true_false_processor.workspace_packs import (
    apply_pack_install,
    builtin_pack,
    minimal_workspace,
    preview_pack_install,
)
from true_false_processor.workspace_review import build_question_review_states
from true_false_processor.workspace_scoring import build_workspace_scorecard


def _answer_values() -> dict[str, WorkspaceAnswer]:
    return {
        "personal_explore": WorkspaceAnswer.TRUE,
        "personal_plan": WorkspaceAnswer.TRUE,
        "personal_systems": WorkspaceAnswer.FALSE,
        "personal_permission": WorkspaceAnswer.FALSE,
        "portfolio_capacity_fit": WorkspaceAnswer.FALSE,
        "first_project_q_readiness_resources": WorkspaceAnswer.TRUE,
        "first_project_q_clarity_next": WorkspaceAnswer.FALSE,
        "first_project_q_momentum_progress": WorkspaceAnswer.TRUE,
        "first_project_q_sustainability_pace": WorkspaceAnswer.TRUE,
    }


def _normalized_scorecard(document: dict[str, object]) -> dict[str, object]:
    result = dict(document)
    result.pop("generated_at", None)
    result.pop("workspace_revision", None)
    result.pop("responses_revision", None)
    return result


def test_core_pack_preserves_score_math_evidence_and_review_state() -> None:
    expected_workspace = default_workspace()
    expected_responses = replace(
        default_responses(expected_workspace),
        values=_answer_values(),
    )

    minimal = minimal_workspace(created_at=expected_workspace.created_at)
    minimal_responses = default_responses(minimal)
    pack = builtin_pack("core_meaning_workspace")
    preview = preview_pack_install(minimal, minimal_responses, pack, source_kind="builtin")
    installed = apply_pack_install(
        minimal,
        minimal_responses,
        pack,
        expected_workspace_revision=minimal.revision,
        expected_responses_revision=minimal_responses.revision,
        preview_fingerprint=preview.fingerprint,
        source_kind="builtin",
        installed_at="2026-08-10T00:05:00Z",
    ).workspace
    installed_responses = replace(
        default_responses(installed),
        values=_answer_values(),
    )

    expected_scorecard = build_workspace_scorecard(
        expected_workspace,
        expected_responses,
        generated_at="2026-08-10T12:00:00Z",
    ).to_dict()
    installed_scorecard = build_workspace_scorecard(
        installed,
        installed_responses,
        generated_at="2026-08-10T12:00:00Z",
    ).to_dict()

    assert _normalized_scorecard(installed_scorecard) == _normalized_scorecard(expected_scorecard)

    expected_review = [
        item.to_dict()
        for item in build_question_review_states(
            expected_workspace,
            expected_responses,
            as_of="2026-08-10T12:00:00Z",
        )
    ]
    installed_review = [
        item.to_dict()
        for item in build_question_review_states(
            installed,
            installed_responses,
            as_of="2026-08-10T12:00:00Z",
        )
    ]
    assert installed_review == expected_review


def test_installing_new_pack_does_not_change_existing_answer_values() -> None:
    workspace = default_workspace()
    original_values = _answer_values()
    responses = replace(default_responses(workspace), values=original_values)
    pack = builtin_pack("project_health")
    preview = preview_pack_install(
        workspace,
        responses,
        pack,
        source_kind="builtin",
        bindings={"project_health": {"parent_id": "projects", "root_title": "Another Project"}},
    )
    result = apply_pack_install(
        workspace,
        responses,
        pack,
        expected_workspace_revision=workspace.revision,
        expected_responses_revision=responses.revision,
        preview_fingerprint=preview.fingerprint,
        source_kind="builtin",
        bindings={"project_health": {"parent_id": "projects", "root_title": "Another Project"}},
    )

    assert responses.values == original_values
    assert {question.id for question in result.workspace.questions} >= set(original_values)
    assert result.preview.new_question_count > 0
