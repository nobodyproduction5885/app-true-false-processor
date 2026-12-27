from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import yaml

from .governance import parse_governance_review
from .models import (
    AnswerOption,
    AnswerValue,
    Condition,
    Outcome,
    Question,
    Questionnaire,
    Rule,
)
from .schema import SchemaError, validate_questionnaire_document


def _required_text(data: dict[str, Any], key: str, path: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        raise SchemaError(f"{path}.{key} must be a non-empty string")
    return value.strip()


def _list(data: dict[str, Any], key: str, path: str) -> list[Any]:
    value = data.get(key)
    if not isinstance(value, list):
        raise SchemaError(f"{path}.{key} must be a list")
    return value


def load_questionnaire(path: str | Path) -> Questionnaire:
    source = Path(path)
    if source.suffix.lower() in {".yaml", ".yml"}:
        raw = yaml.safe_load(source.read_text(encoding="utf-8"))
    elif source.suffix.lower() == ".json":
        raw = json.loads(source.read_text(encoding="utf-8"))
    else:
        raise SchemaError("questionnaire file must use .json, .yaml, or .yml")
    if not isinstance(raw, dict):
        raise SchemaError("questionnaire root must be an object")
    return parse_questionnaire(raw)


def parse_questionnaire(raw: dict[str, Any]) -> Questionnaire:
    validate_questionnaire_document(raw)

    questionnaire_id = _required_text(raw, "id", "questionnaire")
    version = _required_text(raw, "version", "questionnaire")
    rules_version = _required_text(raw, "rules_version", "questionnaire")
    title = _required_text(raw, "title", "questionnaire")
    purpose = _required_text(raw, "purpose", "questionnaire")

    questions: list[Question] = []
    question_ids: set[str] = set()
    for index, item in enumerate(_list(raw, "questions", "questionnaire")):
        path = f"questionnaire.questions[{index}]"
        if not isinstance(item, dict):
            raise SchemaError(f"{path} must be an object")
        question_id = _required_text(item, "id", path)
        if question_id in question_ids:
            raise SchemaError(f"duplicate question id: {question_id}")
        question_ids.add(question_id)
        text = _required_text(item, "text", path)
        required = item.get("required", True)
        if not isinstance(required, bool):
            raise SchemaError(f"{path}.required must be boolean")

        options_raw = item.get(
            "options",
            [
                {"value": "true", "label": "Yes"},
                {"value": "false", "label": "No"},
            ],
        )
        if not isinstance(options_raw, list) or not options_raw:
            raise SchemaError(f"{path}.options must be a non-empty list")
        options: list[AnswerOption] = []
        option_values: set[AnswerValue] = set()
        for option_index, option in enumerate(options_raw):
            option_path = f"{path}.options[{option_index}]"
            if not isinstance(option, dict):
                raise SchemaError(f"{option_path} must be an object")
            try:
                value = AnswerValue(_required_text(option, "value", option_path))
            except ValueError as exc:
                raise SchemaError(
                    f"{option_path}.value must be true, false, unanswered, or invalid"
                ) from exc
            if value in option_values:
                raise SchemaError(f"{path}.options contains duplicate value: {value.value}")
            option_values.add(value)
            options.append(
                AnswerOption(value=value, label=_required_text(option, "label", option_path))
            )

        contradictions = item.get("contradicts_with", [])
        if not isinstance(contradictions, list) or not all(
            isinstance(value, str) for value in contradictions
        ):
            raise SchemaError(f"{path}.contradicts_with must be a list of question ids")
        if question_id in contradictions:
            raise SchemaError(f"question {question_id} cannot contradict itself")
        metadata = item.get("metadata", {})
        if not isinstance(metadata, dict):
            raise SchemaError(f"{path}.metadata must be an object")
        questions.append(
            Question(
                id=question_id,
                text=text,
                required=required,
                options=tuple(options),
                contradicts_with=tuple(contradictions),
                metadata=metadata,
            )
        )

    outcomes: list[Outcome] = []
    outcome_ids: set[str] = set()
    for index, item in enumerate(_list(raw, "outcomes", "questionnaire")):
        path = f"questionnaire.outcomes[{index}]"
        if not isinstance(item, dict):
            raise SchemaError(f"{path} must be an object")
        outcome_id = _required_text(item, "id", path)
        if outcome_id in outcome_ids:
            raise SchemaError(f"duplicate outcome id: {outcome_id}")
        outcome_ids.add(outcome_id)
        severity = item.get("severity", "info")
        if severity not in {"info", "low", "medium", "high"}:
            raise SchemaError(f"{path}.severity is invalid")
        outcomes.append(
            Outcome(
                id=outcome_id,
                title=_required_text(item, "title", path),
                summary=_required_text(item, "summary", path),
                status=str(item.get("status", "informational")),
                severity=severity,
            )
        )

    rules: list[Rule] = []
    rule_ids: set[str] = set()
    for index, item in enumerate(_list(raw, "rules", "questionnaire")):
        path = f"questionnaire.rules[{index}]"
        if not isinstance(item, dict):
            raise SchemaError(f"{path} must be an object")
        rule_id = _required_text(item, "id", path)
        if rule_id in rule_ids:
            raise SchemaError(f"duplicate rule id: {rule_id}")
        rule_ids.add(rule_id)
        match = item.get("match", "all")
        if match not in {"all", "any"}:
            raise SchemaError(f"{path}.match must be 'all' or 'any'")
        outcome_id = _required_text(item, "outcome_id", path)
        if outcome_id not in outcome_ids:
            raise SchemaError(f"{path}.outcome_id references unknown outcome {outcome_id}")
        priority = item.get("priority", 100)
        if not isinstance(priority, int):
            raise SchemaError(f"{path}.priority must be an integer")

        conditions: list[Condition] = []
        condition_question_ids: set[str] = set()
        for condition_index, condition in enumerate(_list(item, "conditions", path)):
            condition_path = f"{path}.conditions[{condition_index}]"
            if not isinstance(condition, dict):
                raise SchemaError(f"{condition_path} must be an object")
            question_id = _required_text(condition, "question_id", condition_path)
            if question_id not in question_ids:
                raise SchemaError(
                    f"{condition_path}.question_id references unknown question {question_id}"
                )
            if question_id in condition_question_ids:
                raise SchemaError(
                    f"rule {rule_id} contains repeated condition for question {question_id}"
                )
            condition_question_ids.add(question_id)
            try:
                equals = AnswerValue(_required_text(condition, "equals", condition_path))
            except ValueError as exc:
                raise SchemaError(f"{condition_path}.equals is invalid") from exc
            conditions.append(Condition(question_id=question_id, equals=equals))
        if not conditions:
            raise SchemaError(f"{path}.conditions must not be empty")
        rules.append(
            Rule(
                id=rule_id,
                description=_required_text(item, "description", path),
                conditions=tuple(conditions),
                outcome_id=outcome_id,
                match=match,
                priority=priority,
            )
        )

    for question in questions:
        unknown = sorted(set(question.contradicts_with) - question_ids)
        if unknown:
            raise SchemaError(
                f"question {question.id} contradicts unknown question ids: {', '.join(unknown)}"
            )

    high_stakes = raw.get("high_stakes", False)
    if not isinstance(high_stakes, bool):
        raise SchemaError("questionnaire.high_stakes must be boolean")
    notice = raw.get(
        "decision_support_notice",
        "Results are decision support only and require human review before "
        "any consequential action.",
    )
    governance_review = parse_governance_review(raw.get("governance_review"))

    return Questionnaire(
        id=questionnaire_id,
        version=version,
        rules_version=rules_version,
        title=title,
        purpose=purpose,
        description=str(raw.get("description", "")),
        high_stakes=high_stakes,
        decision_support_notice=str(notice),
        governance_review=governance_review,
        questions=tuple(questions),
        rules=tuple(sorted(rules, key=lambda rule: (rule.priority, rule.id))),
        outcomes=tuple(outcomes),
    )
