from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest
import yaml

from true_false_processor.authoring import (
    GENERATED_FILENAMES,
    answers_template,
    initialize_project,
    package_version,
    questionnaire_summary,
    starter_questionnaire_document,
)
from true_false_processor.cli import main
from true_false_processor.loader import load_questionnaire, parse_questionnaire
from true_false_processor.schema import SchemaError


def test_starter_questionnaire_is_valid_low_stakes_and_non_sensitive() -> None:
    document = starter_questionnaire_document()
    questionnaire = parse_questionnaire(document)

    assert questionnaire.high_stakes is False
    assert questionnaire.governance_review is None
    assert questionnaire.purpose
    assert questionnaire_summary(questionnaire)["question_count"] == 3

    rendered = yaml.safe_dump(document).lower()
    for prohibited in (
        "race",
        "religion",
        "gender",
        "medical diagnosis",
        "automatic consequential action",
    ):
        assert prohibited not in rendered


def test_answers_template_matches_declared_question_order() -> None:
    questionnaire = parse_questionnaire(starter_questionnaire_document())

    template = answers_template(questionnaire)

    assert list(template) == [question.id for question in questionnaire.questions]
    assert all(value is None for value in template.values())


def test_authoring_helpers_revalidate_programmatic_questionnaires() -> None:
    questionnaire = parse_questionnaire(starter_questionnaire_document())
    invalid = replace(
        questionnaire,
        questions=(questionnaire.questions[0], questionnaire.questions[0]),
    )

    with pytest.raises(SchemaError, match="duplicate question id"):
        answers_template(invalid)
    with pytest.raises(SchemaError, match="duplicate question id"):
        questionnaire_summary(invalid)


def test_initialize_project_creates_valid_owned_files(tmp_path: Path) -> None:
    project = tmp_path / "starter"

    created = initialize_project(project)

    assert tuple(path.name for path in created) == GENERATED_FILENAMES
    assert all(path.is_file() for path in created)

    questionnaire = load_questionnaire(project / "questionnaire.yaml")
    answers = json.loads((project / "answers.json").read_text(encoding="utf-8"))
    decisions = json.loads((project / "human-review-decisions.json").read_text(encoding="utf-8"))

    assert answers == answers_template(questionnaire)
    assert decisions == []
    assert "--retain-raw-answers" not in (project / "README.md").read_text(encoding="utf-8")
    assert list(project.glob(".*.tmp")) == []


def test_initialize_project_refuses_collisions_and_force_preserves_unrelated_files(
    tmp_path: Path,
) -> None:
    project = tmp_path / "starter"
    initialize_project(project)
    unrelated = project / "owner-notes.txt"
    unrelated.write_text("preserve me", encoding="utf-8")
    (project / "answers.json").write_text('{"custom": true}\n', encoding="utf-8")

    with pytest.raises(FileExistsError, match="refusing to overwrite"):
        initialize_project(project)

    initialize_project(project, force=True)

    assert unrelated.read_text(encoding="utf-8") == "preserve me"
    answers = json.loads((project / "answers.json").read_text(encoding="utf-8"))
    assert "custom" not in answers
    assert set(answers) == {
        "requirements_defined",
        "evidence_available",
        "owner_assigned",
    }


def test_questionnaire_summary_is_deterministic_and_contains_no_answers() -> None:
    questionnaire = parse_questionnaire(starter_questionnaire_document())

    first = questionnaire_summary(questionnaire)
    second = questionnaire_summary(questionnaire)

    assert first == second
    assert first["required_question_count"] == 3
    assert first["optional_question_count"] == 0
    assert first["rule_count"] == 2
    assert first["outcome_count"] == 2
    assert first["declared_contradiction_pairs"] == []
    assert "answers" not in first
    assert "raw_value" not in json.dumps(first)


def test_cli_version_reports_installed_package_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as error:
        main(["--version"])

    assert error.value.code == 0
    assert capsys.readouterr().out.strip() == f"true-false-processor {package_version()}"


def test_cli_init_inspect_and_answers_template(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    project = tmp_path / "starter"

    assert main(["init", str(project)]) == 0
    init_result = json.loads(capsys.readouterr().out)
    assert Path(init_result["directory"]) == project
    assert len(init_result["files"]) == len(GENERATED_FILENAMES)

    questionnaire_path = project / "questionnaire.yaml"
    assert main(["inspect", str(questionnaire_path)]) == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["id"] == "starter-readiness-review"
    assert summary["question_ids"] == [
        "requirements_defined",
        "evidence_available",
        "owner_assigned",
    ]

    inspection_output = tmp_path / "inspection.json"
    assert main(["inspect", str(questionnaire_path), "--output", str(inspection_output)]) == 0
    assert capsys.readouterr().out == ""
    assert json.loads(inspection_output.read_text(encoding="utf-8")) == summary
    assert list(tmp_path.glob(f".{inspection_output.name}.*.tmp")) == []

    output = tmp_path / "answers-template.json"
    assert main(["answers-template", str(questionnaire_path), "--output", str(output)]) == 0
    assert capsys.readouterr().out == ""
    assert json.loads(output.read_text(encoding="utf-8")) == {
        "requirements_defined": None,
        "evidence_available": None,
        "owner_assigned": None,
    }
    assert list(tmp_path.glob(f".{output.name}.*.tmp")) == []


def test_cli_init_collision_exits_with_usage_error(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    project = tmp_path / "starter"
    assert main(["init", str(project)]) == 0
    capsys.readouterr()

    with pytest.raises(SystemExit) as error:
        main(["init", str(project)])

    assert error.value.code == 2
    assert "refusing to overwrite" in capsys.readouterr().err
