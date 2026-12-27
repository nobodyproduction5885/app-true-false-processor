from __future__ import annotations

import json
from collections.abc import Callable
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator

import true_false_processor.io_utils as io_utils
from true_false_processor.cli import main
from true_false_processor.engine import evaluate
from true_false_processor.loader import parse_questionnaire
from true_false_processor.persistence import (
    compare_runs,
    load_run,
    save_run,
    validate_run_document,
)
from true_false_processor.reporting import build_report, save_report
from true_false_processor.schema import (
    EVALUATION_RUN_SCHEMA_VERSION,
    OVERRIDE_SCHEMA_VERSION,
    QUESTIONNAIRE_SCHEMA_VERSION,
    SchemaError,
    load_evaluation_run_schema,
    load_override_schema,
    load_questionnaire_schema,
    validate_questionnaire_document,
)


def questionnaire_data() -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "id": "readiness",
        "version": "1.2.0",
        "rules_version": "2026-07-18",
        "title": "Readiness review",
        "purpose": "Support a human readiness review.",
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
        ],
        "outcomes": [
            {
                "id": "ready",
                "title": "Ready for review",
                "summary": "The stated readiness conditions are satisfied.",
                "status": "review_required",
                "severity": "info",
            }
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
            }
        ],
    }


def evaluation_run() -> Any:
    questionnaire = parse_questionnaire(questionnaire_data())
    return evaluate(
        questionnaire,
        {
            "controls_documented": True,
            "evidence_available": True,
        },
    )


def _add_unknown_root(document: dict[str, Any]) -> None:
    document["unexpected"] = True


def _add_unknown_question_field(document: dict[str, Any]) -> None:
    document["questions"][0]["unexpected"] = True


def _remove_questions(document: dict[str, Any]) -> None:
    document["questions"] = []


def _set_invalid_severity(document: dict[str, Any]) -> None:
    document["outcomes"][0]["severity"] = "critical"


def _remove_conditions(document: dict[str, Any]) -> None:
    document["rules"][0]["conditions"] = []


def _remove_high_stakes_notice(document: dict[str, Any]) -> None:
    document.pop("decision_support_notice")


@pytest.mark.parametrize(
    "mutation",
    [
        _add_unknown_root,
        _add_unknown_question_field,
        _remove_questions,
        _set_invalid_severity,
        _remove_conditions,
        _remove_high_stakes_notice,
    ],
)
def test_generated_malformed_documents_fail_schema_and_parser(
    mutation: Callable[[dict[str, Any]], None],
) -> None:
    document = questionnaire_data()
    mutation(document)
    with pytest.raises(SchemaError):
        validate_questionnaire_document(document)
    with pytest.raises(SchemaError):
        parse_questionnaire(document)


def test_packaged_schemas_are_valid_and_independent() -> None:
    questionnaire_schema = load_questionnaire_schema()
    evaluation_schema = load_evaluation_run_schema()
    override_schema = load_override_schema()
    Draft202012Validator.check_schema(questionnaire_schema)
    Draft202012Validator.check_schema(evaluation_schema)
    Draft202012Validator.check_schema(override_schema)
    assert questionnaire_schema["properties"]["schema_version"]["const"] == (
        QUESTIONNAIRE_SCHEMA_VERSION
    )
    assert evaluation_schema["properties"]["schema_version"]["const"] == (
        EVALUATION_RUN_SCHEMA_VERSION
    )
    assert OVERRIDE_SCHEMA_VERSION == "1.0"

    questionnaire_schema["title"] = "mutated"
    assert load_questionnaire_schema()["title"] != "mutated"


def test_semantic_reference_and_duplicate_invariants() -> None:
    document = questionnaire_data()
    document["rules"][0]["outcome_id"] = "missing"
    with pytest.raises(SchemaError, match="unknown outcome"):
        parse_questionnaire(document)

    document = questionnaire_data()
    document["rules"][0]["conditions"][0]["question_id"] = "missing"
    with pytest.raises(SchemaError, match="unknown question"):
        parse_questionnaire(document)

    document = questionnaire_data()
    document["questions"][0]["options"] = [
        {"value": "true", "label": "Yes"},
        {"value": "true", "label": "Affirmative"},
    ]
    with pytest.raises(SchemaError, match="duplicate value"):
        parse_questionnaire(document)

    document = questionnaire_data()
    document["questions"][0]["contradicts_with"] = ["controls_documented"]
    with pytest.raises(SchemaError, match="cannot contradict itself"):
        parse_questionnaire(document)

    document = questionnaire_data()
    document["rules"][0]["conditions"].append(
        {"question_id": "controls_documented", "equals": "false"}
    )
    with pytest.raises(SchemaError, match="repeated condition"):
        parse_questionnaire(document)


def test_run_schema_rejects_unknown_versions_shapes_and_duplicates() -> None:
    document = evaluation_run().to_dict()
    assert validate_run_document(document)["schema_version"] == "1.0"

    unsupported = deepcopy(document)
    unsupported["schema_version"] = "2.0"
    with pytest.raises(ValueError, match="unsupported evaluation run schema_version"):
        validate_run_document(unsupported)

    malformed = deepcopy(document)
    malformed.pop("answers")
    with pytest.raises(SchemaError):
        validate_run_document(malformed)

    unknown = deepcopy(document)
    unknown["unexpected"] = True
    with pytest.raises(SchemaError):
        validate_run_document(unknown)

    malformed_timestamp = deepcopy(document)
    malformed_timestamp["completed_at"] = "not-a-timestamp"
    with pytest.raises(SchemaError):
        validate_run_document(malformed_timestamp)

    duplicate = deepcopy(document)
    duplicate["answers"].append(deepcopy(duplicate["answers"][0]))
    with pytest.raises(SchemaError, match="duplicate question_id"):
        validate_run_document(duplicate)


def test_load_run_rejects_unsupported_version(tmp_path: Path) -> None:
    document = evaluation_run().to_dict()
    document["schema_version"] = "0.9"
    path = tmp_path / "old-run.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(ValueError, match="supported version is '1.0'"):
        load_run(path)


def test_atomic_run_write_preserves_existing_file_on_replace_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = evaluation_run()
    destination = tmp_path / f"evaluation-{run.id}.json"
    destination.write_text("stable", encoding="utf-8")

    def fail_replace(_source: object, _destination: object) -> None:
        raise OSError("simulated replace failure")

    monkeypatch.setattr(io_utils.os, "replace", fail_replace)
    with pytest.raises(OSError, match="simulated replace failure"):
        save_run(run, tmp_path)

    assert destination.read_text(encoding="utf-8") == "stable"
    assert list(tmp_path.glob(f".{destination.name}.*.tmp")) == []


def test_atomic_report_write_cleans_temporary_file_on_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    report = build_report(evaluation_run())

    def fail_replace(_source: object, _destination: object) -> None:
        raise OSError("simulated report replace failure")

    monkeypatch.setattr(io_utils.os, "replace", fail_replace)
    with pytest.raises(OSError, match="simulated report replace failure"):
        save_report(report, tmp_path)

    assert list(tmp_path.glob("report-*")) == []
    assert list(tmp_path.glob(".*.tmp")) == []


@pytest.mark.parametrize("kind", ["questionnaire", "evaluation-run", "override"])
def test_cli_exports_supported_schema(tmp_path: Path, kind: str) -> None:
    output = tmp_path / f"{kind}.schema.json"
    assert main(["schema", kind, "--output", str(output)]) == 0
    document = json.loads(output.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(document)
    if kind != "override":
        assert document["properties"]["schema_version"]["const"] == "1.0"
    else:
        assert set(document["properties"]["decision"]["enum"]) == {
            "upheld",
            "rejected",
            "deferred",
        }


def test_cli_compare_writes_validated_output_atomically(tmp_path: Path) -> None:
    questionnaire = parse_questionnaire(questionnaire_data())
    left = evaluate(
        questionnaire,
        {"controls_documented": True, "evidence_available": False},
    )
    right = evaluate(
        questionnaire,
        {"controls_documented": True, "evidence_available": True},
    )
    left_path = save_run(left, tmp_path / "left")
    right_path = save_run(right, tmp_path / "right")
    output = tmp_path / "comparison.json"

    assert main(["compare", str(left_path), str(right_path), "--output", str(output)]) == 0
    comparison = json.loads(output.read_text(encoding="utf-8"))
    assert comparison == compare_runs(load_run(left_path), load_run(right_path))
    assert list(tmp_path.glob(f".{output.name}.*.tmp")) == []


def test_cli_rejects_unknown_questionnaire_field(tmp_path: Path) -> None:
    document = questionnaire_data()
    document["unexpected"] = True
    path = tmp_path / "invalid.json"
    path.write_text(json.dumps(document), encoding="utf-8")

    with pytest.raises(SystemExit) as error:
        main(["validate", str(path)])
    assert error.value.code == 2
