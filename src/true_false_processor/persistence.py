from __future__ import annotations

import json
from pathlib import Path
from typing import Any, cast

from .io_utils import atomic_write_text
from .models import EvaluationRun
from .schema import (
    EVALUATION_RUN_SCHEMA_VERSION,
    SchemaError,
    validate_evaluation_run_document,
)


def _validate_unique_run_records(document: dict[str, Any]) -> None:
    answers = cast(list[dict[str, Any]], document["answers"])
    answer_ids = [str(item["question_id"]) for item in answers]
    if len(answer_ids) != len(set(answer_ids)):
        raise SchemaError("evaluation_run.answers contains duplicate question_id values")

    outcomes = cast(list[dict[str, Any]], document["outcomes"])
    outcome_ids = [str(item["id"]) for item in outcomes]
    if len(outcome_ids) != len(set(outcome_ids)):
        raise SchemaError("evaluation_run.outcomes contains duplicate id values")

    explanations = cast(list[dict[str, Any]], document["explanations"])
    rule_ids = [str(item["rule_id"]) for item in explanations]
    if len(rule_ids) != len(set(rule_ids)):
        raise SchemaError("evaluation_run.explanations contains duplicate rule_id values")


def _validate_governance_semantics(document: dict[str, Any]) -> None:
    answers = cast(list[dict[str, Any]], document["answers"])
    if document.get("raw_answers_retained") is False and any(
        item.get("raw_value") is not None for item in answers
    ):
        raise SchemaError(
            "evaluation_run.raw_answers_retained is false but raw answer values are present"
        )

    outcomes = cast(list[dict[str, Any]], document["outcomes"])
    outcome_ids = {str(item["id"]) for item in outcomes}
    overrides = cast(list[dict[str, Any]], document["overrides"])
    for index, override in enumerate(overrides):
        outcome_id = str(override["outcome_id"])
        if outcome_id not in outcome_ids:
            raise SchemaError(
                f"evaluation_run.overrides[{index}].outcome_id references "
                f"outcome {outcome_id!r} that was not produced"
            )

    if document.get("high_stakes") is True:
        review = document.get("governance_review")
        if not isinstance(review, dict):
            raise SchemaError("high-stakes evaluation runs require governance_review")
        required_attestations = (
            "protected_attribute_reviewed",
            "proxy_discrimination_reviewed",
            "data_minimization_reviewed",
            "automatic_action_prohibited",
        )
        incomplete = [name for name in required_attestations if review.get(name) is not True]
        if incomplete:
            raise SchemaError(
                "high-stakes evaluation run governance review is incomplete: "
                + ", ".join(incomplete)
            )


def validate_run_document(document: Any) -> dict[str, Any]:
    """Validate one supported persisted run without applying implicit migrations."""

    if not isinstance(document, dict):
        raise SchemaError("evaluation_run must be a JSON object")
    version = document.get("schema_version")
    if version != EVALUATION_RUN_SCHEMA_VERSION:
        raise ValueError(
            "unsupported evaluation run schema_version "
            f"{version!r}; supported version is {EVALUATION_RUN_SCHEMA_VERSION!r}"
        )
    validate_evaluation_run_document(document)
    typed_document = cast(dict[str, Any], document)
    _validate_unique_run_records(typed_document)
    _validate_governance_semantics(typed_document)
    return typed_document


def save_run(run: EvaluationRun, output_dir: str | Path) -> Path:
    directory = Path(output_dir)
    path = directory / f"evaluation-{run.id}.json"
    document = run.to_dict()
    validate_run_document(document)
    rendered = json.dumps(document, indent=2, sort_keys=True) + "\n"
    return atomic_write_text(path, rendered)


def load_run(path: str | Path) -> dict[str, Any]:
    document = json.loads(Path(path).read_text(encoding="utf-8"))
    return validate_run_document(document)


def compare_runs(left: dict[str, Any], right: dict[str, Any]) -> dict[str, Any]:
    left = validate_run_document(left)
    right = validate_run_document(right)

    left_answers = {item["question_id"]: item["value"] for item in left["answers"]}
    right_answers = {item["question_id"]: item["value"] for item in right["answers"]}
    question_ids = sorted(set(left_answers) | set(right_answers))
    answer_changes = [
        {
            "question_id": question_id,
            "from": left_answers.get(question_id, "absent"),
            "to": right_answers.get(question_id, "absent"),
        }
        for question_id in question_ids
        if left_answers.get(question_id) != right_answers.get(question_id)
    ]

    left_outcomes = {item["id"] for item in left["outcomes"]}
    right_outcomes = {item["id"] for item in right["outcomes"]}
    return {
        "left_run_id": left["id"],
        "right_run_id": right["id"],
        "questionnaire_changed": (
            left["questionnaire_id"],
            left["questionnaire_version"],
            left["rules_version"],
        )
        != (
            right["questionnaire_id"],
            right["questionnaire_version"],
            right["rules_version"],
        ),
        "answer_changes": answer_changes,
        "outcomes_added": sorted(right_outcomes - left_outcomes),
        "outcomes_removed": sorted(left_outcomes - right_outcomes),
        "issues_added": sorted(set(right["issues"]) - set(left["issues"])),
        "issues_removed": sorted(set(left["issues"]) - set(right["issues"])),
    }
