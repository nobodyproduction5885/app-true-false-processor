from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from pathlib import Path

import pytest

from true_false_processor.schema import SchemaError
from true_false_processor.workspace_defaults import default_responses, default_workspace
from true_false_processor.workspace_diagnostics import audit_workspace
from true_false_processor.workspace_models import (
    AttributeClass,
    InsightKind,
    SubjectScope,
    TemporalClass,
    WorkspaceAnswer,
)
from true_false_processor.workspace_scoring import (
    build_workspace_scorecard,
    descendant_node_ids,
)
from true_false_processor.workspace_store import WorkspaceStore
from true_false_processor.workspace_validation import (
    parse_workspace,
    parse_workspace_responses,
)


def _responses_with(values: dict[str, WorkspaceAnswer]):
    workspace = default_workspace()
    responses = default_responses(workspace)
    return workspace, parse_workspace_responses(
        replace(responses, values=values).to_dict(), workspace
    )


def test_default_workspace_is_scoped_meaningful_and_non_sensitive() -> None:
    workspace = default_workspace()
    responses = default_responses(workspace)

    assert workspace.human_id == "human"
    assert len(workspace.nodes) == 10
    assert len(workspace.attributes) == 16
    assert len(workspace.questions) == 36
    assert responses.values == {}
    assert audit_workspace(workspace).findings == ()

    assert {
        AttributeClass.PERSONAL_DISPOSITION,
        AttributeClass.OPERATING_CAPACITY,
        AttributeClass.PROJECT_HEALTH,
        AttributeClass.PORTFOLIO_FIT,
    } <= {attribute.attribute_class for attribute in workspace.attributes}
    assert {SubjectScope.PERSON, SubjectScope.PROJECT, SubjectScope.PORTFOLIO} <= {
        attribute.subject_scope for attribute in workspace.attributes
    }
    assert all(attribute.concept_id for attribute in workspace.attributes)
    assert all(
        question.subject_scope is not SubjectScope.LEGACY for question in workspace.questions
    )
    assert all(
        question.temporal_class is not TemporalClass.LEGACY_UNSPECIFIED
        for question in workspace.questions
    )
    assert all(
        contribution.rationale
        for question in workspace.questions
        for contribution in question.contributions
    )
    assert all(len(question.contributions) <= 2 for question in workspace.questions)
    for question in workspace.questions:
        primary = [item for item in question.contributions if item.role.value == "primary"]
        assert len(primary) == 1
        primary_magnitude = max(
            abs(primary[0].true_points),
            abs(primary[0].false_points),
        )
        assert all(
            max(abs(item.true_points), abs(item.false_points)) <= primary_magnitude
            for item in question.contributions
            if item.role.value == "secondary"
        )

    rendered = str(workspace.to_dict()).casefold()
    for prohibited in (
        "race",
        "religion",
        "clinical",
        "medical diagnosis",
        "creditworthiness",
        "credit score",
        "housing eligibility",
        "employment screening",
        "citizenship",
        "political affiliation",
        "automatic consequential action",
    ):
        assert prohibited not in rendered


def test_project_state_never_masquerades_as_personal_capacity() -> None:
    workspace = default_workspace()
    values = {
        question.id: WorkspaceAnswer.TRUE
        for question in workspace.questions
        if question.subject_scope is SubjectScope.PROJECT
    }
    responses = parse_workspace_responses(
        replace(default_responses(workspace), values=values).to_dict(),
        workspace,
    )

    project = build_workspace_scorecard(
        workspace,
        responses,
        node_id="first_project",
        generated_at="2026-08-01T00:00:00+00:00",
    )
    human = build_workspace_scorecard(
        workspace,
        responses,
        node_id="human",
        generated_at="2026-08-01T00:00:00+00:00",
    )

    project_ids = {item.attribute_id for item in project.attribute_scores}
    assert project_ids == {
        "project_purpose_alignment",
        "project_clarity",
        "project_readiness",
        "project_momentum",
        "project_sustainability",
        "project_risk_awareness",
        "project_structural_readiness",
    }
    assert all(item.subject_scope is SubjectScope.PROJECT for item in project.attribute_scores)
    assert (
        not {
            "personal_structure_capacity",
            "personal_agency_capacity",
            "reflective_practice",
            "personal_adaptability_capacity",
        }
        & project_ids
    )

    human_by_id = {item.attribute_id: item for item in human.attribute_scores}
    assert human_by_id["personal_structure_capacity"].answered_count == 0
    assert human_by_id["personal_agency_capacity"].answered_count == 0
    assert human_by_id["project_structural_readiness"].answered_count > 0
    assert project.answered_question_count == 15
    assert human.answered_question_count == 15


def test_person_project_portfolio_and_human_scorecards_keep_scopes_separate() -> None:
    workspace = default_workspace()
    responses = default_responses(workspace)
    personal = build_workspace_scorecard(workspace, responses, node_id="personal_profile")
    project = build_workspace_scorecard(workspace, responses, node_id="first_project")
    portfolio = build_workspace_scorecard(workspace, responses, node_id="portfolio_review")
    human = build_workspace_scorecard(workspace, responses, node_id="human")

    assert {item.subject_scope for item in personal.attribute_scores} == {SubjectScope.PERSON}
    assert {item.subject_scope for item in project.attribute_scores} == {SubjectScope.PROJECT}
    assert {item.subject_scope for item in portfolio.attribute_scores} == {SubjectScope.PORTFOLIO}
    assert {item.subject_scope for item in human.attribute_scores} == {
        SubjectScope.PERSON,
        SubjectScope.PROJECT,
        SubjectScope.PORTFOLIO,
    }


def test_scoring_rejects_modern_cross_scope_evidence() -> None:
    workspace = default_workspace()
    project_question = next(
        question
        for question in workspace.questions
        if question.id == "first_project_q_clarity_next"
    )
    mismatched_question = replace(
        project_question,
        contributions=(
            replace(
                project_question.contributions[0],
                attribute_id="personal_agency_capacity",
            ),
        ),
    )
    mismatched_workspace = parse_workspace(
        replace(
            workspace,
            questions=tuple(
                mismatched_question if item.id == project_question.id else item
                for item in workspace.questions
            ),
        ).to_dict()
    )

    with pytest.raises(SchemaError, match="cannot apply project evidence"):
        build_workspace_scorecard(
            mismatched_workspace,
            default_responses(mismatched_workspace),
            node_id="first_project",
        )


def test_scoring_rejects_legacy_scope_relabeling_for_modern_measure() -> None:
    workspace = default_workspace()
    project_question = next(
        question
        for question in workspace.questions
        if question.id == "first_project_q_clarity_next"
    )
    relabeled_question = replace(
        project_question,
        subject_scope=SubjectScope.LEGACY,
        contributions=(
            replace(
                project_question.contributions[0],
                attribute_id="personal_agency_capacity",
            ),
        ),
    )
    relabeled_workspace = parse_workspace(
        replace(
            workspace,
            questions=tuple(
                relabeled_question if item.id == project_question.id else item
                for item in workspace.questions
            ),
        ).to_dict()
    )

    with pytest.raises(
        SchemaError,
        match="legacy scope with modern measure personal_agency_capacity",
    ):
        build_workspace_scorecard(
            relabeled_workspace,
            default_responses(relabeled_workspace),
            node_id="first_project",
        )


@pytest.mark.parametrize(
    "attribute_update",
    (
        {"subject_scope": SubjectScope.LEGACY},
        {"attribute_class": AttributeClass.LEGACY_MIXED},
    ),
)
def test_scoring_rejects_modern_question_targeting_relabeled_legacy_measure(
    attribute_update: dict[str, object],
) -> None:
    workspace = default_workspace()
    project_question = next(
        question
        for question in workspace.questions
        if question.id == "first_project_q_clarity_next"
    )
    personal_measure = next(
        attribute
        for attribute in workspace.attributes
        if attribute.id == "personal_agency_capacity"
    )
    mismatched_question = replace(
        project_question,
        contributions=(
            replace(
                project_question.contributions[0],
                attribute_id=personal_measure.id,
            ),
        ),
    )
    mismatched_measure = replace(personal_measure, **attribute_update)
    mismatched_workspace = parse_workspace(
        replace(
            workspace,
            attributes=tuple(
                mismatched_measure if item.id == personal_measure.id else item
                for item in workspace.attributes
            ),
            questions=tuple(
                mismatched_question if item.id == project_question.id else item
                for item in workspace.questions
            ),
        ).to_dict()
    )

    with pytest.raises(
        SchemaError,
        match="modern scope with legacy measure personal_agency_capacity",
    ):
        build_workspace_scorecard(
            mismatched_workspace,
            default_responses(mismatched_workspace),
            node_id="first_project",
        )


def test_human_concept_groups_preserve_incompatible_scopes_without_averaging() -> None:
    workspace = default_workspace()
    scorecard = build_workspace_scorecard(
        workspace,
        default_responses(workspace),
        node_id="human",
        generated_at="2026-08-01T00:00:00+00:00",
    )
    structure = next(group for group in scorecard.concept_groups if group.concept_id == "structure")

    assert structure.measure_ids == (
        "personal_structure_capacity",
        "project_structural_readiness",
    )
    by_id = {item.attribute_id: item for item in scorecard.attribute_scores}
    assert by_id["personal_structure_capacity"].subject_scope is SubjectScope.PERSON
    assert by_id["project_structural_readiness"].subject_scope is SubjectScope.PROJECT
    for numeric_field in (
        "normalized_score",
        "centered_score",
        "raw_score",
        "aggregate_score",
    ):
        assert not hasattr(structure, numeric_field)
        assert numeric_field not in structure.to_dict()


def test_unanswered_is_not_false_and_reduces_completeness() -> None:
    workspace = default_workspace()
    responses = default_responses(workspace)
    question_id = "personal_explore"

    unanswered = build_workspace_scorecard(
        workspace,
        responses,
        node_id="personal_profile",
        generated_at="2026-08-01T00:00:00+00:00",
    )
    false_responses = parse_workspace_responses(
        replace(responses, values={question_id: WorkspaceAnswer.FALSE}).to_dict(),
        workspace,
    )
    answered = build_workspace_scorecard(
        workspace,
        false_responses,
        node_id="personal_profile",
        generated_at="2026-08-01T00:00:00+00:00",
    )

    curiosity_unanswered = next(
        item
        for item in unanswered.attribute_scores
        if item.attribute_id == "personal_curiosity_tendency"
    )
    curiosity_false = next(
        item
        for item in answered.attribute_scores
        if item.attribute_id == "personal_curiosity_tendency"
    )
    assert curiosity_unanswered.normalized_score is None
    assert curiosity_unanswered.centered_score is None
    assert curiosity_unanswered.answered_count == 0
    assert "provisional" in curiosity_unanswered.interpretation
    unanswered_evidence = next(
        item for item in curiosity_unanswered.evidence if item.question_id == question_id
    )
    false_evidence = next(
        item for item in curiosity_false.evidence if item.question_id == question_id
    )
    assert unanswered_evidence.answer is WorkspaceAnswer.UNANSWERED
    assert unanswered_evidence.contribution == 0
    assert unanswered_evidence.impact == 0
    assert false_evidence.contribution == -1
    assert false_evidence.impact < 0
    assert curiosity_false.normalized_score == 0.0
    assert curiosity_false.answered_count == 1
    assert curiosity_false.completeness > curiosity_unanswered.completeness


def test_reverse_scored_evidence_has_natural_language_explanation() -> None:
    workspace, responses = _responses_with({"personal_permission": WorkspaceAnswer.FALSE})
    scorecard = build_workspace_scorecard(
        workspace,
        responses,
        node_id="personal_profile",
        generated_at="2026-08-01T00:00:00+00:00",
    )
    agency = next(
        item
        for item in scorecard.attribute_scores
        if item.attribute_id == "personal_agency_capacity"
    )

    assert agency.normalized_score == 100.0
    assert agency.supporting_evidence[0].contribution == 1
    assert (
        agency.supporting_evidence[0].answer_explanation
        == "You indicate that you generally act without unnecessary permission-seeking."
    )
    assert agency.supporting_evidence[0].rationale
    assert agency.primary_evidence_count == 1


def test_source_breakdown_preserves_originating_nodes() -> None:
    workspace = default_workspace()
    values = {
        "first_project_q_clarity_success": WorkspaceAnswer.TRUE,
        "first_project_q_readiness_resources": WorkspaceAnswer.FALSE,
        "first_project_q_momentum_cadence": WorkspaceAnswer.TRUE,
    }
    responses = parse_workspace_responses(
        replace(default_responses(workspace), values=values).to_dict(),
        workspace,
    )
    scorecard = build_workspace_scorecard(
        workspace,
        responses,
        node_id="first_project",
        generated_at="2026-08-01T00:00:00+00:00",
    )
    structure = next(
        item
        for item in scorecard.attribute_scores
        if item.attribute_id == "project_structural_readiness"
    )

    assert {source.node_id for source in structure.source_breakdown} == {
        "first_project_clarity",
        "first_project_readiness",
        "first_project_momentum",
    }
    assert sum(source.evidence_count for source in structure.source_breakdown) == 3
    assert structure.primary_evidence_count == 0
    assert structure.secondary_evidence_count == 3
    assert {item.node_id for item in structure.evidence} == {
        "first_project_clarity",
        "first_project_readiness",
        "first_project_momentum",
    }
    assert all(item.subject_scope is SubjectScope.PROJECT for item in structure.evidence)
    assert all(
        item.temporal_class is not TemporalClass.LEGACY_UNSPECIFIED
        and item.rationale
        and item.minimum <= item.maximum
        and item.impact == item.contribution - ((item.minimum + item.maximum) / 2)
        for item in structure.evidence
    )


def test_high_and_low_interpretations_use_configured_labels_without_objective_claims() -> None:
    question_ids = ("personal_explore", "personal_questions", "personal_novelty")
    workspace, high_responses = _responses_with(
        {question_id: WorkspaceAnswer.TRUE for question_id in question_ids}
    )
    _, low_responses = _responses_with(
        {question_id: WorkspaceAnswer.FALSE for question_id in question_ids}
    )
    high = build_workspace_scorecard(workspace, high_responses, node_id="personal_profile")
    low = build_workspace_scorecard(workspace, low_responses, node_id="personal_profile")
    attribute = next(
        item for item in workspace.attributes if item.id == "personal_curiosity_tendency"
    )
    high_score = next(item for item in high.attribute_scores if item.attribute_id == attribute.id)
    low_score = next(item for item in low.attribute_scores if item.attribute_id == attribute.id)

    assert attribute.high_label in high_score.interpretation
    assert attribute.low_label in low_score.interpretation
    rendered = " ".join(
        item.interpretation for scorecard in (high, low) for item in scorecard.attribute_scores
    ).casefold()
    for prohibited in ("population norm", "personality type", "diagnosis", "objective fact"):
        assert prohibited not in rendered


def test_meaning_insights_identify_agency_clarity_tension() -> None:
    workspace = default_workspace()
    values = {
        "personal_start": WorkspaceAnswer.TRUE,
        "personal_ownership": WorkspaceAnswer.TRUE,
        "personal_permission": WorkspaceAnswer.FALSE,
        "first_project_q_purpose_explain": WorkspaceAnswer.FALSE,
        "first_project_q_clarity_next": WorkspaceAnswer.FALSE,
        "first_project_q_clarity_success": WorkspaceAnswer.FALSE,
        "first_project_q_clarity_assumptions": WorkspaceAnswer.TRUE,
    }
    responses = parse_workspace_responses(
        replace(default_responses(workspace), values=values).to_dict(),
        workspace,
    )
    scorecard = build_workspace_scorecard(
        workspace,
        responses,
        node_id="human",
        generated_at="2026-08-01T00:00:00+00:00",
    )

    tension = next(
        insight
        for insight in scorecard.insights
        if insight.kind is InsightKind.TENSION and "agency" in insight.title.casefold()
    )
    assert tension.attribute_ids == (
        "personal_agency_capacity",
        "project_clarity",
    )
    assert tension.evidence_ids
    assert "project" in tension.summary.casefold()
    assert "personal" in tension.summary.casefold()


def test_meaning_insights_are_evidence_linked_and_deterministic() -> None:
    workspace, responses = _responses_with(
        {
            "personal_plan": WorkspaceAnswer.TRUE,
            "personal_systems": WorkspaceAnswer.TRUE,
            "personal_flexible_only": WorkspaceAnswer.FALSE,
            "first_project_q_readiness_resources": WorkspaceAnswer.FALSE,
            "first_project_q_clarity_success": WorkspaceAnswer.FALSE,
            "first_project_q_momentum_cadence": WorkspaceAnswer.FALSE,
        }
    )
    first = build_workspace_scorecard(
        workspace,
        responses,
        node_id="human",
        generated_at="2026-08-01T00:00:00+00:00",
    )
    second = build_workspace_scorecard(
        workspace,
        responses,
        node_id="human",
        generated_at="2026-08-01T00:00:00+00:00",
    )

    assert first.insights == second.insights
    kinds = {insight.kind for insight in first.insights}
    assert {
        InsightKind.SIGNAL,
        InsightKind.CONSTRAINT,
        InsightKind.MISSING_EVIDENCE,
        InsightKind.TENSION,
        InsightKind.CONCENTRATION,
    } <= kinds
    structure_tension = next(
        insight
        for insight in first.insights
        if insight.kind is InsightKind.TENSION and "structure" in insight.title.casefold()
    )
    assert structure_tension.attribute_ids == (
        "personal_structure_capacity",
        "project_structural_readiness",
    )
    assert all(insight.attribute_ids for insight in first.insights)
    assert all(insight.evidence_ids for insight in first.insights)


def test_scorecard_is_graph_ready_and_schema_validated() -> None:
    workspace = default_workspace()
    scorecard = build_workspace_scorecard(
        workspace,
        default_responses(workspace),
        generated_at="2026-08-01T00:00:00+00:00",
    )
    document = scorecard.to_dict()

    assert document["schema_version"] == "1.0"
    assert document["node_id"] == "human"
    assert document["node_path"] == ["My Human Profile"]
    assert len(document["graph_series"]) == len(document["attributes"])
    assert document["concept_groups"]
    assert document["insights"]
    assert "objective personality facts" in document["notice"]


def test_real_v020_workspace_loads_without_writes_or_invented_semantics(
    tmp_path: Path,
) -> None:
    fixture = Path(__file__).parent / "fixtures" / "workspace-v020.json"
    fixture_bytes = fixture.read_bytes()
    directory = tmp_path / "legacy-workspace"
    directory.mkdir()
    store = WorkspaceStore(directory)
    store.workspace_path.write_bytes(fixture_bytes)
    parsed_fixture = parse_workspace(json.loads(fixture_bytes))
    legacy_responses = default_responses(parsed_fixture)
    store.responses_path.write_text(
        json.dumps(legacy_responses.to_dict(), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    workspace_hash = hashlib.sha256(store.workspace_path.read_bytes()).hexdigest()
    responses_hash = hashlib.sha256(store.responses_path.read_bytes()).hexdigest()
    files_before = sorted(path.name for path in directory.iterdir())

    legacy, loaded_responses = store.load()
    audit = audit_workspace(legacy)

    assert (len(legacy.nodes), len(legacy.attributes), len(legacy.questions)) == (9, 10, 33)
    assert all(
        attribute.attribute_class is AttributeClass.LEGACY_MIXED for attribute in legacy.attributes
    )
    assert all(attribute.subject_scope is SubjectScope.LEGACY for attribute in legacy.attributes)
    assert all(question.subject_scope is SubjectScope.LEGACY for question in legacy.questions)
    assert all(
        question.temporal_class is TemporalClass.LEGACY_UNSPECIFIED for question in legacy.questions
    )
    assert all(
        contribution.role.value == "legacy_unspecified"
        and contribution.rationale == ""
        and contribution.true_explanation == ""
        and contribution.false_explanation == ""
        for question in legacy.questions
        for contribution in question.contributions
    )
    assert all(
        question.true_answer_text == "" and question.false_answer_text == ""
        for question in legacy.questions
    )
    codes = {finding.code for finding in audit.findings}
    assert {
        "legacy-mixed-attribute",
        "legacy-attribute-scope",
        "legacy-question-scope",
        "legacy-temporal-class",
        "legacy-contribution-role",
        "missing-contribution-rationale",
    } <= codes

    first_question = legacy.questions[0]
    answered_responses = parse_workspace_responses(
        replace(
            loaded_responses,
            values={first_question.id: WorkspaceAnswer.TRUE},
        ).to_dict(),
        legacy,
    )
    scorecard = build_workspace_scorecard(
        legacy,
        answered_responses,
        generated_at="2026-08-01T00:00:00+00:00",
    )
    evidence = next(
        item
        for attribute in scorecard.attribute_scores
        for item in attribute.evidence
        if item.question_id == first_question.id
    )
    assert all(
        attribute.attribute_class is AttributeClass.LEGACY_MIXED
        and attribute.subject_scope is SubjectScope.LEGACY
        for attribute in scorecard.attribute_scores
    )
    assert evidence.answer_explanation == ""
    assert scorecard.to_dict()["schema_version"] == "1.0"
    assert store.workspace_path.read_bytes() == fixture_bytes
    assert hashlib.sha256(store.workspace_path.read_bytes()).hexdigest() == workspace_hash
    assert hashlib.sha256(store.responses_path.read_bytes()).hexdigest() == responses_hash
    assert sorted(path.name for path in directory.iterdir()) == files_before


def test_hierarchy_cycles_and_illegal_parents_are_rejected() -> None:
    document = default_workspace().to_dict()
    personal = next(node for node in document["nodes"] if node["id"] == "personal_profile")
    projects = next(node for node in document["nodes"] if node["id"] == "projects")
    personal["parent_id"] = "projects"
    projects["parent_id"] = "personal_profile"

    with pytest.raises(SchemaError, match="cycle"):
        parse_workspace(document)

    document = default_workspace().to_dict()
    project = next(node for node in document["nodes"] if node["id"] == "first_project")
    category = next(node for node in document["nodes"] if node["id"] == "first_project_purpose")
    project["parent_id"] = category["id"]
    with pytest.raises(SchemaError, match="cannot be a child"):
        parse_workspace(document)


def test_descendants_are_deterministic_and_exclude_archived_subtrees() -> None:
    workspace = default_workspace()
    document = workspace.to_dict()
    project = next(node for node in document["nodes"] if node["id"] == "first_project")
    project["archived"] = True
    archived = parse_workspace(document)

    root_ids = descendant_node_ids(archived, "human")
    assert "first_project" not in root_ids
    assert "first_project_purpose" not in root_ids
    direct_ids = descendant_node_ids(archived, "first_project")
    assert direct_ids[0] == "first_project"
