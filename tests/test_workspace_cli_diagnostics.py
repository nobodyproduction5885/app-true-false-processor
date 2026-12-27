from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from true_false_processor import io_utils
from true_false_processor.cli import main
from true_false_processor.schema import SchemaError
from true_false_processor.workspace_diagnostics import (
    audit_workspace,
    audit_workspace_responses,
)
from true_false_processor.workspace_models import (
    AttributeClass,
    AttributeContribution,
    ContributionRole,
    ReviewMode,
    ReviewSession,
    ReviewSessionStatus,
    SubjectScope,
    TemporalClass,
    WorkspaceAnswer,
    WorkspaceQuestion,
)
from true_false_processor.workspace_service import WorkspaceService
from true_false_processor.workspace_store import WorkspaceStore
from true_false_processor.workspace_validation import parse_workspace


def test_workspace_cli_init_validate_scorecard_and_export(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    directory = tmp_path / "meaning"
    assert main(["workspace", "init", str(directory), "--title", "My Meaning Map"]) == 0
    init_result = json.loads(capsys.readouterr().out)
    assert len(init_result["files"]) == 3
    assert init_result["files"][-1].endswith("follow-through.json")
    assert "workspace serve" in init_result["next"]

    assert main(["workspace", "validate", str(directory)]) == 0
    validation = json.loads(capsys.readouterr().out)
    assert validation["valid"] is True
    assert validation["questions"] == 36
    assert validation["attributes"] == 16
    assert validation["snapshots"] == 0
    assert validation["follow_through_revision"] == 1
    assert validation["follow_through_records"] == 0
    assert validation["follow_through_events"] == 0

    scorecard_path = tmp_path / "scorecard.json"
    assert (
        main(
            [
                "workspace",
                "scorecard",
                str(directory),
                "--node",
                "human",
                "--output",
                str(scorecard_path),
            ]
        )
        == 0
    )
    assert capsys.readouterr().out == ""
    scorecard = json.loads(scorecard_path.read_text(encoding="utf-8"))
    assert scorecard["node_id"] == "human"
    assert scorecard["graph_series"]
    assert scorecard["concept_groups"]
    assert scorecard["insights"]

    html_path = tmp_path / "scorecard.html"
    assert (
        main(
            [
                "workspace",
                "export",
                str(directory),
                "--format",
                "html",
                "--output",
                str(html_path),
            ]
        )
        == 0
    )
    export_result = json.loads(capsys.readouterr().out)
    html_text = html_path.read_text(encoding="utf-8")
    assert export_result["format"] == "html"
    assert "Meaning summary" in html_text
    assert "Scoped measures" in html_text
    assert "<script" not in html_text


def test_workspace_cli_schema_exports_are_valid_json(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    for kind in (
        "workspace",
        "workspace-responses",
        "workspace-scorecard",
        "workspace-snapshot",
    ):
        output = tmp_path / f"{kind}.json"
        assert main(["schema", kind, "--output", str(output)]) == 0
        assert capsys.readouterr().out == ""
        document = json.loads(output.read_text(encoding="utf-8"))
        assert document["$schema"].endswith("2020-12/schema")


def test_workspace_snapshot_history_and_compare_cli(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    store = WorkspaceStore(tmp_path / "meaning")
    store.initialize()
    service = WorkspaceService(store)
    _, responses = store.load()
    service.set_response(
        question_id="personal_plan",
        value="false",
        expected_revision=responses.revision,
    )

    assert (
        main(
            [
                "workspace",
                "snapshot",
                str(store.directory),
                "--node",
                "personal_profile",
                "--label",
                "Planning baseline",
            ]
        )
        == 0
    )
    snapshot_result = json.loads(capsys.readouterr().out)
    snapshot_path = snapshot_result["path"]
    assert snapshot_result["snapshot"]["label"] == "Planning baseline"

    assert main(["workspace", "history", str(store.directory)]) == 0
    history = json.loads(capsys.readouterr().out)["snapshots"]
    assert len(history) == 1
    assert history[0]["label"] == "Planning baseline"

    _, responses = store.load()
    service.set_response(
        question_id="personal_plan",
        value="true",
        expected_revision=responses.revision,
    )
    comparison_path = tmp_path / "comparison.json"
    assert (
        main(
            [
                "workspace",
                "compare-snapshot",
                str(store.directory),
                snapshot_path,
                "--output",
                str(comparison_path),
            ]
        )
        == 0
    )
    assert capsys.readouterr().out == ""
    comparison = json.loads(comparison_path.read_text(encoding="utf-8"))
    structure = next(
        item
        for item in comparison["measure_deltas"]
        if item["attribute_id"] == "personal_structure_capacity"
    )
    assert structure["score_delta"] == 100.0


def test_default_workspace_audits_cleanly(tmp_path: Path) -> None:
    store = WorkspaceStore(tmp_path / "meaning")
    store.initialize()
    workspace, _ = store.load()
    audit = audit_workspace(workspace)
    assert audit.status == "clean"
    assert audit.findings == ()
    assert audit.to_dict()["workspace_audit_version"] == "2.0"


def test_distinct_questions_may_share_a_scoped_measure_signature(tmp_path: Path) -> None:
    store = WorkspaceStore(tmp_path / "meaning")
    store.initialize()
    workspace, _ = store.load()
    question_by_id = {question.id: question for question in workspace.questions}
    planning = question_by_id["personal_plan"]
    systems = question_by_id["personal_systems"]
    planning_signature = tuple(
        (item.attribute_id, item.true_points, item.false_points, item.role)
        for item in planning.contributions
    )
    systems_signature = tuple(
        (item.attribute_id, item.true_points, item.false_points, item.role)
        for item in systems.contributions
    )

    assert planning.text != systems.text
    assert planning_signature == systems_signature
    assert audit_workspace(workspace).findings == ()


def test_workspace_diagnostics_are_sorted_and_strict_gate_is_explicit(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    store = WorkspaceStore(tmp_path / "meaning")
    store.initialize()
    workspace, _ = store.load()
    unused_attribute = replace(
        workspace.attributes[0],
        id="unused_custom",
        concept_id="unused",
        title="Unused Custom",
        order=999,
    )
    empty_category = replace(
        workspace.nodes[-1],
        id="empty_category",
        title="Empty Category",
        parent_id="first_project",
        order=999,
    )
    duplicate = replace(
        workspace.questions[0],
        id="duplicate_question",
        order=999,
    )
    identical = WorkspaceQuestion(
        id="identical_question",
        node_id="empty_category",
        text="This question has identical points.",
        order=1000,
        subject_scope=SubjectScope.PROJECT,
        temporal_class=TemporalClass.CURRENT_STATE,
        contributions=(
            AttributeContribution(
                "project_clarity",
                1,
                1,
                role=ContributionRole.PRIMARY,
                rationale="Tests the identical-contribution diagnostic.",
            ),
        ),
    )
    dominant_secondary = WorkspaceQuestion(
        id="dominant_secondary",
        node_id="first_project_clarity",
        text="This secondary signal dominates a zero-magnitude primary.",
        order=1005,
        subject_scope=SubjectScope.PROJECT,
        temporal_class=TemporalClass.CURRENT_STATE,
        contributions=(
            AttributeContribution(
                "project_clarity",
                0,
                0,
                role=ContributionRole.PRIMARY,
                rationale="Provides an intentionally neutral primary for this diagnostic fixture.",
            ),
            AttributeContribution(
                "project_structural_readiness",
                1,
                -1,
                role=ContributionRole.SECONDARY,
                rationale="Exercises dominance over a zero-magnitude primary.",
            ),
        ),
    )
    mismatch = WorkspaceQuestion(
        id="scope_mismatch_question",
        node_id="first_project_clarity",
        text="This project state improperly targets personal structure.",
        order=1010,
        subject_scope=SubjectScope.PROJECT,
        temporal_class=TemporalClass.CURRENT_STATE,
        contributions=(
            AttributeContribution(
                "personal_structure_capacity",
                2,
                -1,
                role=ContributionRole.PRIMARY,
                rationale="",
            ),
        ),
    )
    class_scope_mismatch = replace(
        workspace.attributes[0],
        id="class_scope_mismatch",
        concept_id="class_scope_mismatch",
        title="Class Scope Mismatch",
        attribute_class=AttributeClass.PROJECT_HEALTH,
        order=1010,
    )
    temporal_attribute = replace(
        workspace.attributes[0],
        id="temporal_custom",
        concept_id="temporal_custom",
        title="Temporal Custom",
        order=1020,
    )
    archived_category = replace(
        workspace.nodes[-1],
        id="archived_category",
        title="Archived Category",
        parent_id="personal_profile",
        archived=True,
        order=1010,
    )
    without_contributions = WorkspaceQuestion(
        id="without_contributions",
        node_id="personal_profile",
        text="This question has no contributions.",
        order=1020,
        subject_scope=SubjectScope.PERSON,
        temporal_class=TemporalClass.CURRENT_STATE,
        contributions=(),
    )
    without_primary = WorkspaceQuestion(
        id="without_primary",
        node_id="personal_profile",
        text="This question has only a secondary contribution.",
        order=1030,
        subject_scope=SubjectScope.PERSON,
        temporal_class=TemporalClass.CURRENT_STATE,
        contributions=(
            AttributeContribution(
                "personal_curiosity_tendency",
                1,
                -1,
                role=ContributionRole.SECONDARY,
                rationale="Exercises the missing-primary warning.",
            ),
        ),
    )
    multiple_primary = WorkspaceQuestion(
        id="multiple_primary",
        node_id="personal_profile",
        text="This question declares two primary measures.",
        order=1040,
        subject_scope=SubjectScope.PERSON,
        temporal_class=TemporalClass.CURRENT_STATE,
        contributions=(
            AttributeContribution(
                "personal_curiosity_tendency",
                1,
                -1,
                role=ContributionRole.PRIMARY,
                rationale="First primary fixture contribution.",
            ),
            AttributeContribution(
                "personal_structure_capacity",
                1,
                -1,
                role=ContributionRole.PRIMARY,
                rationale="Second primary fixture contribution.",
            ),
        ),
    )
    excessive_influence = WorkspaceQuestion(
        id="excessive_influence",
        node_id="personal_profile",
        text="This question has excessive total influence and cross-loading.",
        order=1050,
        subject_scope=SubjectScope.PERSON,
        temporal_class=TemporalClass.CURRENT_STATE,
        contributions=(
            AttributeContribution(
                "personal_curiosity_tendency",
                3,
                -3,
                role=ContributionRole.PRIMARY,
                rationale="Primary fixture contribution.",
            ),
            AttributeContribution(
                "personal_structure_capacity",
                2,
                -2,
                role=ContributionRole.SECONDARY,
                rationale="First secondary fixture contribution.",
            ),
            AttributeContribution(
                "personal_agency_capacity",
                2,
                -2,
                role=ContributionRole.SECONDARY,
                rationale="Second secondary fixture contribution.",
            ),
        ),
    )
    personal_targets_project = WorkspaceQuestion(
        id="personal_targets_project",
        node_id="personal_profile",
        text="This personal evidence improperly targets project health.",
        order=1060,
        subject_scope=SubjectScope.PERSON,
        temporal_class=TemporalClass.CURRENT_STATE,
        contributions=(
            AttributeContribution(
                "project_clarity",
                2,
                -1,
                role=ContributionRole.PRIMARY,
                rationale="Exercises the personal-to-project warning.",
            ),
        ),
    )
    temporal_questions = tuple(
        WorkspaceQuestion(
            id=f"temporal_{temporal.value}",
            node_id="personal_profile",
            text=f"Temporal fixture for {temporal.value}.",
            order=1070 + index,
            subject_scope=SubjectScope.PERSON,
            temporal_class=temporal,
            contributions=(
                AttributeContribution(
                    "temporal_custom",
                    1,
                    -1,
                    role=ContributionRole.PRIMARY,
                    rationale="Exercises temporal-mixing diagnostics.",
                ),
            ),
        )
        for index, temporal in enumerate(
            (
                TemporalClass.PERSISTENT_TENDENCY,
                TemporalClass.CURRENT_HABIT,
                TemporalClass.CURRENT_STATE,
            )
        )
    )
    active_in_archived = WorkspaceQuestion(
        id="active_in_archived",
        node_id="archived_category",
        text="This active question is inside an archived node.",
        order=1080,
        subject_scope=SubjectScope.PERSON,
        temporal_class=TemporalClass.CURRENT_STATE,
        contributions=(
            AttributeContribution(
                "personal_curiosity_tendency",
                1,
                -1,
                role=ContributionRole.PRIMARY,
                rationale="Exercises archived-node diagnostics.",
            ),
        ),
    )
    warning_workspace = parse_workspace(
        replace(
            workspace,
            attributes=workspace.attributes
            + (unused_attribute, class_scope_mismatch, temporal_attribute),
            nodes=workspace.nodes + (empty_category, archived_category),
            questions=workspace.questions
            + (
                duplicate,
                identical,
                dominant_secondary,
                mismatch,
                without_contributions,
                without_primary,
                multiple_primary,
                excessive_influence,
                personal_targets_project,
                *temporal_questions,
                active_in_archived,
            ),
        ).to_dict()
    )
    store.workspace_path.write_text(
        json.dumps(warning_workspace.to_dict(), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    assert main(["workspace", "audit", str(store.directory)]) == 0
    advisory = json.loads(capsys.readouterr().out)
    codes = {item["code"] for item in advisory["findings"]}
    assert {
        "active-question-in-archived-node",
        "attribute-class-scope-mismatch",
        "duplicate-question-text",
        "excessive-cross-loading",
        "excessive-temporal-mixing",
        "excessive-total-influence",
        "identical-answer-contributions",
        "missing-contribution-rationale",
        "multiple-primary-contributions",
        "personal-evidence-targets-project-health",
        "project-evidence-targets-personal-measure",
        "question-attribute-scope-mismatch",
        "question-without-contributions",
        "question-without-primary-contribution",
        "scoreless-node",
        "secondary-dominates-primary",
        "unused-attribute",
    } <= codes
    keys = [
        (item["code"], item["subject_type"], item["subject_id"], item["related_ids"])
        for item in advisory["findings"]
    ]
    assert keys == sorted(keys)

    output = tmp_path / "workspace-audit.json"
    assert main(["workspace", "audit", str(store.directory), "--output", str(output)]) == 0
    assert capsys.readouterr().out == ""
    file_audit = json.loads(output.read_text(encoding="utf-8"))
    assert file_audit == advisory
    assert set(file_audit) == {
        "findings",
        "status",
        "warning_count",
        "workspace_audit_version",
        "workspace_id",
        "workspace_revision",
    }
    assert {key for finding in file_audit["findings"] for key in finding} == {
        "code",
        "level",
        "message",
        "related_ids",
        "subject_id",
        "subject_type",
    }

    assert (
        main(
            [
                "workspace",
                "audit",
                str(store.directory),
                "--fail-on-warning",
            ]
        )
        == 2
    )
    strict = json.loads(capsys.readouterr().out)
    assert strict == advisory


def test_workspace_audit_output_failure_is_atomic(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = WorkspaceStore(tmp_path / "meaning")
    store.initialize()
    output = tmp_path / "workspace-audit.json"
    output.write_text("preserve existing audit", encoding="utf-8")

    def fail_replace(_source: object, _destination: object) -> None:
        raise OSError("simulated workspace audit replace failure")

    monkeypatch.setattr(io_utils.os, "replace", fail_replace)
    with pytest.raises(SystemExit) as exc_info:
        main(["workspace", "audit", str(store.directory), "--output", str(output)])
    assert exc_info.value.code == 2

    assert output.read_text(encoding="utf-8") == "preserve existing audit"
    assert not list(tmp_path.glob(".workspace-audit.json.*.tmp"))


def test_workspace_definition_audit_enforces_cadence_policy_boundaries(
    tmp_path: Path,
) -> None:
    store = WorkspaceStore(tmp_path / "meaning")
    store.initialize()
    workspace, _ = store.load()
    target = next(
        question
        for question in workspace.questions
        if question.id == "first_project_q_clarity_next"
    )

    missing = parse_workspace(
        replace(
            workspace,
            questions=tuple(
                replace(question, review_cadence_days=None)
                if question.id == target.id
                else question
                for question in workspace.questions
            ),
        ).to_dict()
    )
    assert any(
        finding.code == "missing-review-cadence" and finding.subject_id == target.id
        for finding in audit_workspace(missing).findings
    )

    recurring_observation = parse_workspace(
        replace(
            workspace,
            questions=tuple(
                replace(
                    question,
                    temporal_class=TemporalClass.EVENT_OBSERVATION,
                    review_cadence_days=7,
                    description="",
                )
                if question.id == target.id
                else question
                for question in workspace.questions
            ),
        ).to_dict()
    )
    assert any(
        finding.code == "recurring-event-observation-cadence" and finding.subject_id == target.id
        for finding in audit_workspace(recurring_observation).findings
    )

    justified_observation = parse_workspace(
        replace(
            recurring_observation,
            questions=tuple(
                replace(
                    question,
                    description="Weekly recurrence is intentional for this observation.",
                )
                if question.id == target.id
                else question
                for question in recurring_observation.questions
            ),
        ).to_dict()
    )
    assert not any(
        finding.code == "recurring-event-observation-cadence" and finding.subject_id == target.id
        for finding in audit_workspace(justified_observation).findings
    )

    invalid = replace(
        workspace,
        questions=tuple(
            replace(question, review_cadence_days=0) if question.id == target.id else question
            for question in workspace.questions
        ),
    )
    with pytest.raises(SchemaError, match="review_cadence_days"):
        audit_workspace(invalid)


def test_response_audit_is_value_redacted_and_cli_strictness_is_explicit(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    store = WorkspaceStore(tmp_path / "meaning")
    store.initialize()
    service = WorkspaceService(store)
    workspace, responses = store.load()
    untracked = store.save_responses(
        replace(
            responses,
            values={"personal_explore": WorkspaceAnswer.TRUE},
        ),
        expected_revision=responses.revision,
    )
    first = service.set_response(
        question_id="personal_plan",
        value="true",
        expected_revision=untracked.revision,
        reviewed_at="2026-08-02T12:00:00+00:00",
    )
    second = service.set_response(
        question_id="personal_systems",
        value="false",
        expected_revision=first.revision,
        reviewed_at="2026-08-01T12:00:00+00:00",
    )

    report = audit_workspace_responses(workspace, second)
    codes = {finding.code for finding in report.findings}
    assert {"response-event-time-order", "untracked-current-answer"} <= codes
    report_text = json.dumps(report.to_dict(), sort_keys=True)
    assert '"value"' not in report_text
    assert '"true"' not in report_text
    assert '"false"' not in report_text
    assert report.to_dict()["workspace_response_audit_version"] == "1.0"

    assert main(["workspace", "response-audit", str(store.directory)]) == 0
    advisory = json.loads(capsys.readouterr().out)
    assert {item["code"] for item in advisory["findings"]} == codes
    assert '"value"' not in json.dumps(advisory, sort_keys=True)

    assert (
        main(
            [
                "workspace",
                "response-audit",
                str(store.directory),
                "--fail-on-warning",
            ]
        )
        == 2
    )
    assert json.loads(capsys.readouterr().out) == advisory


def test_response_audit_preserves_closed_session_history_with_findings(
    tmp_path: Path,
) -> None:
    store = WorkspaceStore(tmp_path / "meaning")
    store.initialize()
    workspace, responses = store.load()
    session = ReviewSession(
        id="review_closed_history",
        node_id="personal_profile",
        node_path=("My Human Profile", "Personal Profile"),
        mode=ReviewMode.ALL,
        question_ids=("historical_deleted_question", "first_project_q_clarity_next"),
        started_at="2026-07-01T12:00:00+00:00",
        start_response_revision=1,
        status=ReviewSessionStatus.COMPLETED,
        completed_at="2026-07-01T12:10:00+00:00",
        end_response_revision=2,
        unanswered_count=2,
    )
    historical = replace(
        responses,
        revision=2,
        updated_at="2026-07-01T12:10:00+00:00",
        review_sessions=(session,),
    )

    report = audit_workspace_responses(workspace, historical)
    findings = {finding.code: finding for finding in report.findings}
    assert findings["closed-session-unresolved-question"].related_ids == (
        "historical_deleted_question",
    )
    assert findings["closed-session-scope-drift"].related_ids == ("first_project_q_clarity_next",)


def test_questionnaire_cli_remains_available_after_workspace_addition(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["validate", "examples/readiness-questionnaire.yaml"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["valid"] is True
    assert result["id"] == "audit-readiness"
