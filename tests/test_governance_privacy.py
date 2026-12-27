from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest

from true_false_processor.cli import main
from true_false_processor.engine import evaluate
from true_false_processor.governance import parse_override
from true_false_processor.loader import parse_questionnaire
from true_false_processor.persistence import load_run, validate_run_document
from true_false_processor.reporting import build_report
from true_false_processor.schema import SchemaError, validate_override_document


def questionnaire_data() -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "id": "high-stakes-review",
        "version": "1.0.0",
        "rules_version": "2026-07-22",
        "title": "High-stakes readiness review",
        "purpose": "Support a documented human decision about readiness for further review.",
        "description": "A minimal governance test questionnaire.",
        "high_stakes": True,
        "decision_support_notice": (
            "Decision support only. A human reviewer remains accountable and automatic "
            "consequential action is prohibited."
        ),
        "governance_review": {
            "reviewer_id": "policy-owner",
            "reviewed_at": "2026-07-22T12:00:00Z",
            "protected_attribute_reviewed": True,
            "proxy_discrimination_reviewed": True,
            "data_minimization_reviewed": True,
            "automatic_action_prohibited": True,
            "retention_policy": "Delete run and report files after 30 days.",
            "notes": "No protected attributes or proxy fields are collected.",
        },
        "questions": [
            {
                "id": "evidence_available",
                "text": "Is the required evidence available?",
                "required": True,
            }
        ],
        "outcomes": [
            {
                "id": "ready",
                "title": "Ready for human review",
                "summary": "Evidence is reported as available.",
                "status": "review_required",
                "severity": "info",
            }
        ],
        "rules": [
            {
                "id": "R-READY",
                "description": "Evidence is available.",
                "outcome_id": "ready",
                "conditions": [{"question_id": "evidence_available", "equals": "true"}],
            }
        ],
    }


def override_data() -> dict[str, str]:
    return {
        "outcome_id": "ready",
        "decision": "rejected",
        "reviewer_id": "human-reviewer",
        "reviewed_at": "2026-07-22T13:00:00Z",
        "reason": "Independent evidence verification is still required.",
    }


def test_source_distribution_manifest_includes_governance_resources() -> None:
    manifest = Path(__file__).parents[1] / "MANIFEST.in"
    entries = set(manifest.read_text(encoding="utf-8").splitlines())
    assert {
        "include docs/PRIVACY_AND_GOVERNANCE.md",
        "include docs/SCHEMA_AND_PERSISTENCE.md",
        "include examples/human-review-decisions.json",
        "include examples/readiness-answers.json",
        "include examples/readiness-questionnaire.yaml",
    } <= entries


def test_high_stakes_questionnaire_requires_purpose_and_completed_review() -> None:
    missing_purpose = questionnaire_data()
    missing_purpose.pop("purpose")
    with pytest.raises(SchemaError):
        parse_questionnaire(missing_purpose)

    missing_review = questionnaire_data()
    missing_review.pop("governance_review")
    with pytest.raises(SchemaError):
        parse_questionnaire(missing_review)

    incomplete_review = questionnaire_data()
    incomplete_review["governance_review"]["proxy_discrimination_reviewed"] = False
    with pytest.raises(SchemaError):
        parse_questionnaire(incomplete_review)


def test_low_stakes_questionnaire_can_omit_review_but_not_purpose() -> None:
    document = questionnaire_data()
    document["high_stakes"] = False
    document.pop("governance_review")
    questionnaire = parse_questionnaire(document)
    assert questionnaire.governance_review is None

    document.pop("purpose")
    with pytest.raises(SchemaError):
        parse_questionnaire(document)


def test_override_schema_rejects_missing_unknown_and_malformed_fields() -> None:
    valid = override_data()
    validate_override_document(valid)
    assert parse_override(valid).to_dict() == valid

    missing = deepcopy(valid)
    missing.pop("reason")
    with pytest.raises(SchemaError):
        validate_override_document(missing)

    unknown = deepcopy(valid)
    unknown["unexpected"] = "value"
    with pytest.raises(SchemaError):
        validate_override_document(unknown)

    malformed_timestamp = deepcopy(valid)
    malformed_timestamp["reviewed_at"] = "not-a-timestamp"
    with pytest.raises(SchemaError):
        validate_override_document(malformed_timestamp)

    invalid_decision = deepcopy(valid)
    invalid_decision["decision"] = "approved"
    with pytest.raises(SchemaError):
        validate_override_document(invalid_decision)


def test_override_must_reference_engine_produced_outcome() -> None:
    questionnaire = parse_questionnaire(questionnaire_data())
    unknown = override_data()
    unknown["outcome_id"] = "not-produced"
    with pytest.raises(SchemaError, match="was not produced"):
        evaluate(
            questionnaire,
            {"evidence_available": True},
            overrides=[unknown],
        )


def test_raw_answers_are_discarded_by_default_and_opt_in_is_recorded() -> None:
    questionnaire = parse_questionnaire(questionnaire_data())

    minimized = evaluate(questionnaire, {"evidence_available": "YES"})
    assert minimized.raw_answers_retained is False
    assert minimized.answers[0].raw_value is None

    retained = evaluate(
        questionnaire,
        {"evidence_available": "YES"},
        retain_raw_answers=True,
    )
    assert retained.raw_answers_retained is True
    assert retained.answers[0].raw_value == "YES"

    invalid = evaluate(questionnaire, {"evidence_available": "sensitive-secret-value"})
    assert invalid.answers[0].raw_value is None
    assert all("sensitive-secret-value" not in issue for issue in invalid.issues)


def test_persisted_run_cannot_claim_raw_answers_were_discarded_when_present() -> None:
    questionnaire = parse_questionnaire(questionnaire_data())
    run = evaluate(
        questionnaire,
        {"evidence_available": "YES"},
        retain_raw_answers=True,
    )
    document = run.to_dict()
    document["raw_answers_retained"] = False
    with pytest.raises(SchemaError, match="raw answer values are present"):
        validate_run_document(document)


def test_persisted_override_must_reference_persisted_outcome() -> None:
    questionnaire = parse_questionnaire(questionnaire_data())
    run = evaluate(
        questionnaire,
        {"evidence_available": True},
        overrides=[override_data()],
    )
    document = run.to_dict()
    document["overrides"][0]["outcome_id"] = "missing"
    with pytest.raises(SchemaError, match="was not produced"):
        validate_run_document(document)


def test_report_separates_engine_outcomes_from_human_decisions() -> None:
    questionnaire = parse_questionnaire(questionnaire_data())
    run = evaluate(
        questionnaire,
        {"evidence_available": True},
        overrides=[override_data()],
    )
    report = build_report(run)
    assert report.content.index("## Engine outcomes") < report.content.index(
        "## Human review decisions"
    )
    assert "do not rewrite the engine outcomes" in report.content
    assert "Outcome `ready`: REJECTED" in report.content
    assert "Ready for human review" in report.content
    assert run.outcomes[0].id == "ready"


def test_cli_validates_overrides_and_retains_raw_answers_only_by_flag(
    tmp_path: Path,
) -> None:
    questionnaire_path = tmp_path / "questionnaire.json"
    answers_path = tmp_path / "answers.json"
    overrides_path = tmp_path / "overrides.json"
    questionnaire_path.write_text(json.dumps(questionnaire_data()), encoding="utf-8")
    answers_path.write_text(json.dumps({"evidence_available": "YES"}), encoding="utf-8")
    overrides_path.write_text(json.dumps([override_data()]), encoding="utf-8")

    minimized_dir = tmp_path / "minimized"
    assert (
        main(
            [
                "evaluate",
                str(questionnaire_path),
                "--answers",
                str(answers_path),
                "--overrides",
                str(overrides_path),
                "--output-dir",
                str(minimized_dir),
            ]
        )
        == 0
    )
    minimized = load_run(next(minimized_dir.glob("evaluation-*.json")))
    assert minimized["raw_answers_retained"] is False
    assert minimized["answers"][0]["raw_value"] is None
    assert minimized["overrides"][0]["decision"] == "rejected"

    retained_dir = tmp_path / "retained"
    assert (
        main(
            [
                "evaluate",
                str(questionnaire_path),
                "--answers",
                str(answers_path),
                "--retain-raw-answers",
                "--output-dir",
                str(retained_dir),
            ]
        )
        == 0
    )
    retained = load_run(next(retained_dir.glob("evaluation-*.json")))
    assert retained["raw_answers_retained"] is True
    assert retained["answers"][0]["raw_value"] == "YES"

    invalid_override = override_data()
    invalid_override["unexpected"] = "value"
    invalid_path = tmp_path / "invalid-overrides.json"
    invalid_path.write_text(json.dumps([invalid_override]), encoding="utf-8")
    with pytest.raises(SystemExit) as error:
        main(
            [
                "evaluate",
                str(questionnaire_path),
                "--answers",
                str(answers_path),
                "--overrides",
                str(invalid_path),
                "--output-dir",
                str(tmp_path / "invalid"),
            ]
        )
    assert error.value.code == 2
