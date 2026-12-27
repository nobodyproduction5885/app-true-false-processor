from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Final, Literal

from .loader import parse_questionnaire
from .models import AnswerValue, Questionnaire

AUDIT_REPORT_VERSION: Final = "1.0"
AuditSubject = Literal["questionnaire", "question", "rule", "outcome"]


class AuditLevel(StrEnum):
    """Severity for deterministic authoring findings."""

    WARNING = "warning"
    INFO = "info"


@dataclass(frozen=True)
class AuditFinding:
    """One deterministic questionnaire-authoring diagnostic."""

    code: str
    level: AuditLevel
    subject_type: AuditSubject
    subject_id: str
    message: str
    related_ids: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "level": self.level.value,
            "subject_type": self.subject_type,
            "subject_id": self.subject_id,
            "related_ids": list(self.related_ids),
            "message": self.message,
        }


@dataclass(frozen=True)
class AuditCoverage:
    """Deterministic question, outcome, rule, and contradiction coverage."""

    referenced_question_ids: tuple[str, ...]
    unreferenced_question_ids: tuple[str, ...]
    referenced_outcome_ids: tuple[str, ...]
    unreferenced_outcome_ids: tuple[str, ...]
    rules_by_outcome: tuple[tuple[str, tuple[str, ...]], ...]
    contradiction_pairs: tuple[tuple[str, str], ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "referenced_question_ids": list(self.referenced_question_ids),
            "unreferenced_question_ids": list(self.unreferenced_question_ids),
            "referenced_outcome_ids": list(self.referenced_outcome_ids),
            "unreferenced_outcome_ids": list(self.unreferenced_outcome_ids),
            "rules_by_outcome": {
                outcome_id: list(rule_ids) for outcome_id, rule_ids in self.rules_by_outcome
            },
            "contradiction_pairs": [list(pair) for pair in self.contradiction_pairs],
        }


@dataclass(frozen=True)
class QuestionnaireAudit:
    """Versioned, read-only authoring audit for one validated questionnaire."""

    questionnaire_id: str
    questionnaire_version: str
    rules_version: str
    question_count: int
    rule_count: int
    outcome_count: int
    coverage: AuditCoverage
    findings: tuple[AuditFinding, ...]

    @property
    def warning_count(self) -> int:
        return sum(1 for finding in self.findings if finding.level is AuditLevel.WARNING)

    @property
    def info_count(self) -> int:
        return sum(1 for finding in self.findings if finding.level is AuditLevel.INFO)

    @property
    def status(self) -> str:
        return "warnings" if self.warning_count else "clean"

    def to_dict(self) -> dict[str, Any]:
        return {
            "audit_report_version": AUDIT_REPORT_VERSION,
            "status": self.status,
            "questionnaire": {
                "id": self.questionnaire_id,
                "version": self.questionnaire_version,
                "rules_version": self.rules_version,
            },
            "summary": {
                "question_count": self.question_count,
                "rule_count": self.rule_count,
                "outcome_count": self.outcome_count,
                "finding_count": len(self.findings),
                "warning_count": self.warning_count,
                "info_count": self.info_count,
            },
            "coverage": self.coverage.to_dict(),
            "findings": [finding.to_dict() for finding in self.findings],
        }


def _validated_questionnaire(questionnaire: Questionnaire) -> Questionnaire:
    """Apply the same structural and semantic checks used for file-loaded questionnaires."""

    return parse_questionnaire(questionnaire.to_dict())


def _normalized_pair(left: str, right: str) -> tuple[str, str]:
    return (left, right) if left <= right else (right, left)


def _finding_sort_key(
    finding: AuditFinding,
) -> tuple[str, str, str, str, tuple[str, ...]]:
    return (
        finding.level.value,
        finding.code,
        finding.subject_type,
        finding.subject_id,
        finding.related_ids,
    )


def audit_questionnaire(questionnaire: Questionnaire) -> QuestionnaireAudit:
    """Return deterministic authoring diagnostics without loading answers or runs."""

    questionnaire = _validated_questionnaire(questionnaire)
    question_by_id = {question.id: question for question in questionnaire.questions}
    referenced_question_ids = {
        condition.question_id for rule in questionnaire.rules for condition in rule.conditions
    }
    referenced_outcome_ids = {rule.outcome_id for rule in questionnaire.rules}
    directed_contradictions = {
        (question.id, other_id)
        for question in questionnaire.questions
        for other_id in question.contradicts_with
    }
    contradiction_pairs = tuple(
        sorted({_normalized_pair(left, right) for left, right in directed_contradictions})
    )

    findings: list[AuditFinding] = []

    for question in questionnaire.questions:
        if question.id not in referenced_question_ids:
            findings.append(
                AuditFinding(
                    code="unused-question",
                    level=AuditLevel.WARNING,
                    subject_type="question",
                    subject_id=question.id,
                    message=(
                        "Question is not referenced by any rule condition; it may still affect "
                        "contradiction reporting."
                    ),
                )
            )

    for outcome in questionnaire.outcomes:
        if outcome.id not in referenced_outcome_ids:
            findings.append(
                AuditFinding(
                    code="unreferenced-outcome",
                    level=AuditLevel.WARNING,
                    subject_type="outcome",
                    subject_id=outcome.id,
                    message="Outcome is not referenced by any rule.",
                )
            )

    for left, right in sorted(directed_contradictions):
        if (right, left) not in directed_contradictions:
            findings.append(
                AuditFinding(
                    code="asymmetric-contradiction",
                    level=AuditLevel.WARNING,
                    subject_type="question",
                    subject_id=left,
                    related_ids=(right,),
                    message=(
                        f"Question {left} declares {right} contradictory, but the reverse "
                        "declaration is absent."
                    ),
                )
            )

    semantic_groups: dict[tuple[str, str, tuple[tuple[str, str], ...]], list[str]] = defaultdict(
        list
    )

    for rule in questionnaire.rules:
        signature = (
            rule.match,
            rule.outcome_id,
            tuple(
                sorted(
                    (condition.question_id, condition.equals.value) for condition in rule.conditions
                )
            ),
        )
        semantic_groups[signature].append(rule.id)

        unavailable_conditions: list[str] = []
        unavailable_question_ids: set[str] = set()
        for condition in rule.conditions:
            question = question_by_id[condition.question_id]
            allowed_values = {option.value for option in question.options}
            if (
                condition.equals in {AnswerValue.TRUE, AnswerValue.FALSE}
                and condition.equals not in allowed_values
            ):
                unavailable_conditions.append(f"{condition.question_id}={condition.equals.value}")
                unavailable_question_ids.add(condition.question_id)
            if condition.equals in {AnswerValue.UNANSWERED, AnswerValue.INVALID}:
                findings.append(
                    AuditFinding(
                        code="data-quality-condition",
                        level=AuditLevel.WARNING,
                        subject_type="rule",
                        subject_id=rule.id,
                        related_ids=(condition.question_id,),
                        message=(
                            "Rule explicitly matches the data-quality state "
                            f"{condition.equals.value} for question {condition.question_id}."
                        ),
                    )
                )

        if unavailable_conditions:
            findings.append(
                AuditFinding(
                    code="condition-value-unavailable",
                    level=AuditLevel.WARNING,
                    subject_type="rule",
                    subject_id=rule.id,
                    related_ids=tuple(sorted(unavailable_question_ids)),
                    message=(
                        "Rule contains condition values that the referenced questions do not "
                        "offer: " + ", ".join(sorted(unavailable_conditions))
                    ),
                )
            )

        if rule.match == "all":
            true_condition_ids = {
                condition.question_id
                for condition in rule.conditions
                if condition.equals is AnswerValue.TRUE
            }
            conflicting_pairs = tuple(
                pair
                for pair in contradiction_pairs
                if pair[0] in true_condition_ids and pair[1] in true_condition_ids
            )
            if conflicting_pairs:
                rendered_pairs = ", ".join(f"{left}/{right}" for left, right in conflicting_pairs)
                findings.append(
                    AuditFinding(
                        code="contradictory-all-rule",
                        level=AuditLevel.WARNING,
                        subject_type="rule",
                        subject_id=rule.id,
                        related_ids=tuple(
                            sorted({item for pair in conflicting_pairs for item in pair})
                        ),
                        message=(
                            "All-match rule requires declared contradictory questions to both "
                            f"be true: {rendered_pairs}."
                        ),
                    )
                )

    for rule_ids in sorted(semantic_groups.values(), key=lambda values: tuple(values)):
        if len(rule_ids) > 1:
            findings.append(
                AuditFinding(
                    code="duplicate-rule-semantics",
                    level=AuditLevel.WARNING,
                    subject_type="rule",
                    subject_id=rule_ids[0],
                    related_ids=tuple(rule_ids[1:]),
                    message=(
                        "Rules have the same match mode, outcome, and normalized conditions: "
                        + ", ".join(rule_ids)
                    ),
                )
            )

    rules_by_outcome = tuple(
        (
            outcome.id,
            tuple(rule.id for rule in questionnaire.rules if rule.outcome_id == outcome.id),
        )
        for outcome in questionnaire.outcomes
    )
    coverage = AuditCoverage(
        referenced_question_ids=tuple(sorted(referenced_question_ids)),
        unreferenced_question_ids=tuple(
            question.id
            for question in questionnaire.questions
            if question.id not in referenced_question_ids
        ),
        referenced_outcome_ids=tuple(sorted(referenced_outcome_ids)),
        unreferenced_outcome_ids=tuple(
            outcome.id
            for outcome in questionnaire.outcomes
            if outcome.id not in referenced_outcome_ids
        ),
        rules_by_outcome=rules_by_outcome,
        contradiction_pairs=contradiction_pairs,
    )

    return QuestionnaireAudit(
        questionnaire_id=questionnaire.id,
        questionnaire_version=questionnaire.version,
        rules_version=questionnaire.rules_version,
        question_count=len(questionnaire.questions),
        rule_count=len(questionnaire.rules),
        outcome_count=len(questionnaire.outcomes),
        coverage=coverage,
        findings=tuple(sorted(findings, key=_finding_sort_key)),
    )
