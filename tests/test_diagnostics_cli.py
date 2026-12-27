from __future__ import annotations

import json
from copy import deepcopy
from dataclasses import replace
from pathlib import Path

import pytest
import yaml

from true_false_processor import io_utils
from true_false_processor.authoring import starter_questionnaire_document
from true_false_processor.cli import main
from true_false_processor.diagnostics import AUDIT_REPORT_VERSION, audit_questionnaire
from true_false_processor.loader import load_questionnaire, parse_questionnaire
from true_false_processor.schema import SchemaError

ROOT = Path(__file__).parents[1]


def warning_questionnaire_document() -> dict:
    document = starter_questionnaire_document()
    document["questions"][0]["contradicts_with"] = ["evidence_available"]
    document["questions"][1]["options"] = [{"value": "true", "label": "Yes"}]
    document["questions"].append(
        {
            "id": "unused_note",
            "text": "Is an optional author note available?",
            "required": False,
        }
    )
    document["outcomes"].append(
        {
            "id": "unused_outcome",
            "title": "Unused outcome",
            "summary": ("This outcome is intentionally not referenced for diagnostics coverage."),
            "status": "informational",
            "severity": "low",
        }
    )

    duplicate = deepcopy(document["rules"][1])
    duplicate["id"] = "R-EVIDENCE-GAP-DUPLICATE"
    duplicate["priority"] = 30
    document["rules"].append(duplicate)
    document["rules"].extend(
        [
            {
                "id": "R-INVALID-DATA",
                "description": "Invalid ownership data is present.",
                "match": "all",
                "priority": 40,
                "outcome_id": "evidence_gap",
                "conditions": [{"question_id": "owner_assigned", "equals": "invalid"}],
            },
            {
                "id": "R-CONTRADICTORY-READY",
                "description": "Contradictory readiness facts are both asserted.",
                "match": "all",
                "priority": 50,
                "outcome_id": "ready_for_review",
                "conditions": [
                    {"question_id": "requirements_defined", "equals": "true"},
                    {"question_id": "evidence_available", "equals": "true"},
                ],
            },
        ]
    )
    return document


def test_clean_starter_and_repository_example_have_no_warnings() -> None:
    starter = parse_questionnaire(starter_questionnaire_document())
    example = load_questionnaire(ROOT / "examples/readiness-questionnaire.yaml")

    for questionnaire in (starter, example):
        audit = audit_questionnaire(questionnaire)
        assert audit.status == "clean"
        assert audit.warning_count == 0
        assert audit.findings == ()
        assert audit.to_dict()["audit_report_version"] == AUDIT_REPORT_VERSION


def test_warning_matrix_and_coverage_are_deterministic() -> None:
    questionnaire = parse_questionnaire(warning_questionnaire_document())

    first = audit_questionnaire(questionnaire)
    second = audit_questionnaire(questionnaire)

    assert first.to_dict() == second.to_dict()
    assert first.status == "warnings"
    codes = {finding.code for finding in first.findings}
    assert {
        "asymmetric-contradiction",
        "condition-value-unavailable",
        "contradictory-all-rule",
        "data-quality-condition",
        "duplicate-rule-semantics",
        "unreferenced-outcome",
        "unused-question",
    } <= codes

    unavailable_findings = [
        finding for finding in first.findings if finding.code == "condition-value-unavailable"
    ]
    assert unavailable_findings
    assert all(finding.related_ids == ("evidence_available",) for finding in unavailable_findings)

    coverage = first.coverage.to_dict()
    assert coverage["unreferenced_question_ids"] == ["unused_note"]
    assert coverage["unreferenced_outcome_ids"] == ["unused_outcome"]
    assert coverage["contradiction_pairs"] == [["evidence_available", "requirements_defined"]]
    assert coverage["rules_by_outcome"]["unused_outcome"] == []

    finding_keys = [
        (
            finding.level.value,
            finding.code,
            finding.subject_type,
            finding.subject_id,
            finding.related_ids,
        )
        for finding in first.findings
    ]
    assert finding_keys == sorted(finding_keys)


def test_programmatic_invalid_questionnaire_is_rejected_before_audit() -> None:
    questionnaire = parse_questionnaire(starter_questionnaire_document())
    invalid = replace(
        questionnaire,
        questions=(questionnaire.questions[0], questionnaire.questions[0]),
    )

    with pytest.raises(SchemaError, match="duplicate question id"):
        audit_questionnaire(invalid)


def test_cli_audit_stdout_output_and_warning_exit_modes(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    questionnaire_path = tmp_path / "warnings.yaml"
    questionnaire_path.write_text(
        yaml.safe_dump(warning_questionnaire_document(), sort_keys=False),
        encoding="utf-8",
    )

    assert main(["audit", str(questionnaire_path)]) == 0
    stdout = capsys.readouterr().out
    report = json.loads(stdout)
    assert report["status"] == "warnings"
    assert report["summary"]["warning_count"] > 0

    output = tmp_path / "audit.json"
    assert main(["audit", str(questionnaire_path), "--output", str(output)]) == 0
    assert capsys.readouterr().out == ""
    assert output.read_text(encoding="utf-8") == stdout
    assert list(tmp_path.glob(f".{output.name}.*.tmp")) == []

    assert main(["audit", str(questionnaire_path), "--fail-on-warning"]) == 2
    strict_report = json.loads(capsys.readouterr().out)
    assert strict_report == report

    rendered = json.dumps(report, sort_keys=True)
    for prohibited in (
        '"answers"',
        '"raw_value"',
        '"run_id"',
        '"human_review_decisions"',
    ):
        assert prohibited not in rendered


def test_cli_fail_on_warning_stays_zero_for_clean_questionnaire(
    capsys: pytest.CaptureFixture[str],
) -> None:
    questionnaire_path = ROOT / "examples/readiness-questionnaire.yaml"

    assert main(["audit", str(questionnaire_path), "--fail-on-warning"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["status"] == "clean"
    assert report["summary"]["warning_count"] == 0


@pytest.mark.parametrize("destination_exists", [False, True])
def test_cli_audit_output_failure_is_atomic(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    destination_exists: bool,
) -> None:
    questionnaire_path = tmp_path / "questionnaire.yaml"
    questionnaire_path.write_text(
        yaml.safe_dump(starter_questionnaire_document(), sort_keys=False),
        encoding="utf-8",
    )
    output = tmp_path / "audit.json"
    if destination_exists:
        output.write_text("stable", encoding="utf-8")

    def fail_replace(_source: object, _destination: object) -> None:
        raise OSError("simulated diagnostic replace failure")

    monkeypatch.setattr(io_utils.os, "replace", fail_replace)
    with pytest.raises(SystemExit) as raised:
        main(["audit", str(questionnaire_path), "--output", str(output)])
    assert raised.value.code == 2
    assert "simulated diagnostic replace failure" in capsys.readouterr().err

    if destination_exists:
        assert output.read_text(encoding="utf-8") == "stable"
    else:
        assert not output.exists()
    assert list(tmp_path.glob(f".{output.name}.*.tmp")) == []
