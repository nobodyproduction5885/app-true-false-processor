from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any
from uuid import uuid4

from .governance import parse_overrides
from .loader import parse_questionnaire
from .models import (
    Answer,
    AnswerValue,
    EvaluationRun,
    Evidence,
    Explanation,
    HumanOverride,
    Questionnaire,
    utc_now,
)


def evaluate(
    questionnaire: Questionnaire,
    raw_answers: dict[str, Any],
    *,
    overrides: Sequence[HumanOverride | Mapping[str, Any]] | None = None,
    retain_raw_answers: bool = False,
) -> EvaluationRun:
    questionnaire = parse_questionnaire(questionnaire.to_dict())
    started_at = utc_now()
    issues: list[str] = []
    answers: list[Answer] = []
    by_question: dict[str, AnswerValue] = {}
    question_ids = {question.id for question in questionnaire.questions}

    for unknown_id in sorted(set(raw_answers) - question_ids):
        issues.append(f"Unknown answer key: {unknown_id}")

    for question in questionnaire.questions:
        raw_value = raw_answers.get(question.id)
        value = AnswerValue.parse(raw_value)
        allowed_values = {option.value for option in question.options}
        if value in {AnswerValue.TRUE, AnswerValue.FALSE} and value not in allowed_values:
            value = AnswerValue.INVALID
        answer = Answer(
            question_id=question.id,
            value=value,
            raw_value=raw_value if retain_raw_answers else None,
        )
        answers.append(answer)
        by_question[question.id] = value
        if value is AnswerValue.INVALID:
            issues.append(f"Invalid answer for {question.id}")
        elif question.required and value is AnswerValue.UNANSWERED:
            issues.append(f"Required question unanswered: {question.id}")

    contradiction_pairs: set[tuple[str, str]] = set()
    for question in questionnaire.questions:
        if by_question[question.id] is not AnswerValue.TRUE:
            continue
        for other_id in question.contradicts_with:
            if by_question.get(other_id) is AnswerValue.TRUE:
                left, right = sorted((question.id, other_id))
                contradiction_pairs.add((left, right))
    for left, right in sorted(contradiction_pairs):
        issues.append(f"Contradictory answers: {left}=true and {right}=true")

    outcome_by_id = {outcome.id: outcome for outcome in questionnaire.outcomes}
    selected_outcomes = []
    selected_ids: set[str] = set()
    explanations: list[Explanation] = []

    for rule in questionnaire.rules:
        evidence = tuple(
            Evidence(
                question_id=condition.question_id,
                actual=by_question[condition.question_id],
                expected=condition.equals,
                matched=by_question[condition.question_id] is condition.equals,
            )
            for condition in rule.conditions
        )
        matched = (
            all(item.matched for item in evidence)
            if rule.match == "all"
            else any(item.matched for item in evidence)
        )
        unavailable = [
            item.question_id
            for item in evidence
            if item.actual in {AnswerValue.UNANSWERED, AnswerValue.INVALID}
        ]
        if matched:
            summary = f"Rule {rule.id} matched and produced outcome {rule.outcome_id}."
            if unavailable:
                summary += " Other condition answers were unavailable: " + ", ".join(unavailable)
        elif unavailable:
            summary = f"Rule {rule.id} was not satisfied; unavailable answers: " + ", ".join(
                unavailable
            )
        else:
            summary = f"Rule {rule.id} did not match the supplied answers."
        explanations.append(
            Explanation(
                rule_id=rule.id,
                outcome_id=rule.outcome_id,
                matched=matched,
                summary=summary,
                evidence=evidence,
            )
        )
        if matched and rule.outcome_id not in selected_ids:
            selected_outcomes.append(outcome_by_id[rule.outcome_id])
            selected_ids.add(rule.outcome_id)

    normalized_overrides = parse_overrides(
        overrides or (),
        allowed_outcome_ids=selected_ids,
    )
    completed_at = utc_now()
    return EvaluationRun(
        id=str(uuid4()),
        questionnaire_id=questionnaire.id,
        questionnaire_version=questionnaire.version,
        rules_version=questionnaire.rules_version,
        started_at=started_at,
        completed_at=completed_at,
        answers=tuple(answers),
        outcomes=tuple(selected_outcomes),
        explanations=tuple(explanations),
        questionnaire_purpose=questionnaire.purpose,
        high_stakes=questionnaire.high_stakes,
        governance_review=questionnaire.governance_review,
        raw_answers_retained=retain_raw_answers,
        issues=tuple(issues),
        overrides=normalized_overrides,
        decision_support_notice=questionnaire.decision_support_notice,
    )
