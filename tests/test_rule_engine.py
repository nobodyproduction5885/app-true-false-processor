from __future__ import annotations

import json
from pathlib import Path

import pytest

from true_false_processor.engine import evaluate
from true_false_processor.loader import SchemaError, load_questionnaire, parse_questionnaire
from true_false_processor.models import AnswerValue
from true_false_processor.persistence import compare_runs, load_run, save_run
from true_false_processor.reporting import build_report, save_report


def questionnaire_data() -> dict:
    return {
        "schema_version": "1.0",
        "id": "readiness",
        "version": "1.2.0",
        "rules_version": "2026-07-18",
        "title": "Readiness review",
        "purpose": "Support a human review of documented controls and evidence.",
        "description": "A deterministic checklist.",
        "high_stakes": True,
        "decision_support_notice": "Decision support only; a human must review the evidence.",
        "governance_review": {
            "reviewer_id": "policy-owner",
            "reviewed_at": "2026-07-22T12:00:00Z",
            "protected_attribute_reviewed": True,
            "proxy_discrimination_reviewed": True,
            "data_minimization_reviewed": True,
            "automatic_action_prohibited": True,
            "retention_policy": "Delete run and report files after 90 days.",
            "notes": "Test fixture governance review.",
        },
        "questions": [
            {
                "id": "controls_documented",
                "text": "Are controls documented?",
                "required": True,
            },
            {
                "id": "evidence_available",
                "text": "Is evidence available?",
                "required": True,
            },
            {
                "id": "manual_only",
                "text": "Is the process manual only?",
                "required": False,
                "contradicts_with": ["fully_automated"],
            },
            {
                "id": "fully_automated",
                "text": "Is the process fully automated?",
                "required": False,
                "contradicts_with": ["manual_only"],
            },
        ],
        "outcomes": [
            {
                "id": "ready",
                "title": "Ready for review",
                "summary": "The stated readiness conditions are satisfied.",
                "status": "review_required",
                "severity": "info",
            },
            {
                "id": "evidence_gap",
                "title": "Evidence gap",
                "summary": "Evidence is not available.",
                "status": "blocked",
                "severity": "high",
            },
        ],
        "rules": [
            {
                "id": "R-READY",
                "description": "Controls and evidence are present.",
                "match": "all",
                "priority": 10,
                "outcome_id": "ready",
                "conditions": [
                    {"question_id": "controls_documented", "equals": "true"},
                    {"question_id": "evidence_available", "equals": "true"},
                ],
            },
            {
                "id": "R-EVIDENCE-GAP",
                "description": "Evidence is explicitly absent.",
                "match": "all",
                "priority": 20,
                "outcome_id": "evidence_gap",
                "conditions": [{"question_id": "evidence_available", "equals": "false"}],
            },
        ],
    }


def test_schema_rejects_duplicate_questions() -> None:
    data = questionnaire_data()
    data["questions"].append(dict(data["questions"][0]))
    with pytest.raises(SchemaError, match="duplicate question id"):
        parse_questionnaire(data)


def test_json_and_yaml_loaders(tmp_path: Path) -> None:
    data = questionnaire_data()
    json_path = tmp_path / "questionnaire.json"
    yaml_path = tmp_path / "questionnaire.yaml"
    json_path.write_text(json.dumps(data), encoding="utf-8")
    import yaml

    yaml_path.write_text(yaml.safe_dump(data), encoding="utf-8")
    assert load_questionnaire(json_path).version == "1.2.0"
    assert load_questionnaire(yaml_path).rules_version == "2026-07-18"


def test_false_unanswered_and_invalid_are_distinct() -> None:
    questionnaire = parse_questionnaire(questionnaire_data())
    run = evaluate(
        questionnaire,
        {
            "controls_documented": None,
            "evidence_available": False,
            "manual_only": "maybe",
            "fully_automated": "",
        },
    )
    values = {answer.question_id: answer.value for answer in run.answers}
    assert values["controls_documented"] is AnswerValue.UNANSWERED
    assert values["evidence_available"] is AnswerValue.FALSE
    assert values["manual_only"] is AnswerValue.INVALID
    assert values["fully_automated"] is AnswerValue.UNANSWERED
    assert all(answer.raw_value is None for answer in run.answers)
    assert run.raw_answers_retained is False
    assert {outcome.id for outcome in run.outcomes} == {"evidence_gap"}
    assert any("Required question unanswered" in issue for issue in run.issues)
    assert any("Invalid answer" in issue for issue in run.issues)
    assert all("maybe" not in issue for issue in run.issues)


def test_answer_must_be_permitted_by_question_options() -> None:
    data = questionnaire_data()
    data["questions"][0]["options"] = [{"value": "true", "label": "Yes"}]
    questionnaire = parse_questionnaire(data)
    run = evaluate(
        questionnaire,
        {
            "controls_documented": False,
            "evidence_available": True,
        },
    )
    values = {answer.question_id: answer.value for answer in run.answers}
    assert values["controls_documented"] is AnswerValue.INVALID
    assert any("Invalid answer for controls_documented" in issue for issue in run.issues)


def test_rules_are_deterministic_and_explain_evidence() -> None:
    questionnaire = parse_questionnaire(questionnaire_data())
    answers = {
        "controls_documented": "yes",
        "evidence_available": "yes",
        "manual_only": "no",
        "fully_automated": "yes",
    }
    first = evaluate(questionnaire, answers)
    second = evaluate(questionnaire, answers)
    assert [outcome.id for outcome in first.outcomes] == ["ready"]
    assert [outcome.id for outcome in second.outcomes] == ["ready"]
    matched = next(item for item in first.explanations if item.rule_id == "R-READY")
    assert matched.matched is True
    assert all(item.matched for item in matched.evidence)
    assert first.rules_version == "2026-07-18"
    assert first.questionnaire_purpose == questionnaire.purpose
    assert first.high_stakes is True
    assert first.governance_review == questionnaire.governance_review


def test_any_rule_can_match_with_other_unavailable_evidence() -> None:
    data = questionnaire_data()
    data["rules"][0]["match"] = "any"
    questionnaire = parse_questionnaire(data)
    run = evaluate(
        questionnaire,
        {
            "controls_documented": True,
            "evidence_available": None,
        },
    )
    explanation = next(item for item in run.explanations if item.rule_id == "R-READY")
    assert explanation.matched is True
    assert "ready" in {outcome.id for outcome in run.outcomes}
    assert "matched and produced outcome" in explanation.summary
    assert "evidence_available" in explanation.summary
    assert "not satisfied" not in explanation.summary


def test_contradictions_and_overrides_are_recorded() -> None:
    questionnaire = parse_questionnaire(questionnaire_data())
    override = {
        "outcome_id": "ready",
        "decision": "rejected",
        "reviewer_id": "human-reviewer",
        "reviewed_at": "2026-07-22T13:00:00Z",
        "reason": "Evidence requires independent verification.",
    }
    run = evaluate(
        questionnaire,
        {
            "controls_documented": True,
            "evidence_available": True,
            "manual_only": True,
            "fully_automated": True,
        },
        overrides=[override],
    )
    assert any("Contradictory answers" in issue for issue in run.issues)
    assert run.overrides[0].to_dict() == override
    assert {outcome.id for outcome in run.outcomes} == {"ready"}


def test_persistence_report_and_comparison(tmp_path: Path) -> None:
    questionnaire = parse_questionnaire(questionnaire_data())
    left = evaluate(
        questionnaire,
        {"controls_documented": True, "evidence_available": False},
    )
    right = evaluate(
        questionnaire,
        {"controls_documented": True, "evidence_available": True},
    )
    left_path = save_run(left, tmp_path)
    right_path = save_run(right, tmp_path)
    comparison = compare_runs(load_run(left_path), load_run(right_path))
    assert comparison["answer_changes"] == [
        {"question_id": "evidence_available", "from": "false", "to": "true"}
    ]
    assert comparison["outcomes_added"] == ["ready"]
    assert comparison["outcomes_removed"] == ["evidence_gap"]

    report = build_report(right)
    markdown_path, json_path = save_report(report, tmp_path)
    content = markdown_path.read_text(encoding="utf-8")
    assert "Engine outcomes" in content
    assert "Human review decisions" in content
    assert json.loads(json_path.read_text(encoding="utf-8"))["run_id"] == right.id
