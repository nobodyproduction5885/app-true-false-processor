from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Literal


class AnswerValue(StrEnum):
    TRUE = "true"
    FALSE = "false"
    UNANSWERED = "unanswered"
    INVALID = "invalid"

    @classmethod
    def parse(cls, raw: Any) -> AnswerValue:
        if isinstance(raw, bool):
            return cls.TRUE if raw else cls.FALSE
        if raw is None:
            return cls.UNANSWERED
        if isinstance(raw, str):
            value = raw.strip().lower()
            if value in {"yes", "y", "true"}:
                return cls.TRUE
            if value in {"no", "n", "false"}:
                return cls.FALSE
            if value in {"", "skip", "unanswered", "unknown"}:
                return cls.UNANSWERED
        return cls.INVALID


class OverrideDecision(StrEnum):
    UPHELD = "upheld"
    REJECTED = "rejected"
    DEFERRED = "deferred"


@dataclass(frozen=True)
class GovernanceReview:
    reviewer_id: str
    reviewed_at: str
    protected_attribute_reviewed: bool
    proxy_discrimination_reviewed: bool
    data_minimization_reviewed: bool
    automatic_action_prohibited: bool
    retention_policy: str
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "reviewer_id": self.reviewer_id,
            "reviewed_at": self.reviewed_at,
            "protected_attribute_reviewed": self.protected_attribute_reviewed,
            "proxy_discrimination_reviewed": self.proxy_discrimination_reviewed,
            "data_minimization_reviewed": self.data_minimization_reviewed,
            "automatic_action_prohibited": self.automatic_action_prohibited,
            "retention_policy": self.retention_policy,
            "notes": self.notes,
        }


@dataclass(frozen=True)
class HumanOverride:
    outcome_id: str
    decision: OverrideDecision
    reviewer_id: str
    reviewed_at: str
    reason: str

    def to_dict(self) -> dict[str, str]:
        return {
            "outcome_id": self.outcome_id,
            "decision": self.decision.value,
            "reviewer_id": self.reviewer_id,
            "reviewed_at": self.reviewed_at,
            "reason": self.reason,
        }


@dataclass(frozen=True)
class AnswerOption:
    value: AnswerValue
    label: str

    def to_dict(self) -> dict[str, str]:
        return {"value": self.value.value, "label": self.label}


@dataclass(frozen=True)
class Question:
    id: str
    text: str
    required: bool = True
    options: tuple[AnswerOption, ...] = (
        AnswerOption(AnswerValue.TRUE, "Yes"),
        AnswerOption(AnswerValue.FALSE, "No"),
    )
    contradicts_with: tuple[str, ...] = ()
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "text": self.text,
            "required": self.required,
            "options": [option.to_dict() for option in self.options],
            "contradicts_with": list(self.contradicts_with),
            "metadata": self.metadata,
        }


@dataclass(frozen=True)
class Answer:
    question_id: str
    value: AnswerValue
    raw_value: Any = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "question_id": self.question_id,
            "value": self.value.value,
            "raw_value": self.raw_value,
        }


@dataclass(frozen=True)
class Condition:
    question_id: str
    equals: AnswerValue

    def to_dict(self) -> dict[str, str]:
        return {"question_id": self.question_id, "equals": self.equals.value}


@dataclass(frozen=True)
class Outcome:
    id: str
    title: str
    summary: str
    status: str = "informational"
    severity: Literal["info", "low", "medium", "high"] = "info"

    def to_dict(self) -> dict[str, str]:
        return {
            "id": self.id,
            "title": self.title,
            "summary": self.summary,
            "status": self.status,
            "severity": self.severity,
        }


@dataclass(frozen=True)
class Rule:
    id: str
    description: str
    conditions: tuple[Condition, ...]
    outcome_id: str
    match: Literal["all", "any"] = "all"
    priority: int = 100

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "description": self.description,
            "conditions": [condition.to_dict() for condition in self.conditions],
            "outcome_id": self.outcome_id,
            "match": self.match,
            "priority": self.priority,
        }


@dataclass(frozen=True)
class Evidence:
    question_id: str
    actual: AnswerValue
    expected: AnswerValue
    matched: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "question_id": self.question_id,
            "actual": self.actual.value,
            "expected": self.expected.value,
            "matched": self.matched,
        }


@dataclass(frozen=True)
class Explanation:
    rule_id: str
    outcome_id: str
    matched: bool
    summary: str
    evidence: tuple[Evidence, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "rule_id": self.rule_id,
            "outcome_id": self.outcome_id,
            "matched": self.matched,
            "summary": self.summary,
            "evidence": [item.to_dict() for item in self.evidence],
        }


@dataclass(frozen=True)
class Questionnaire:
    id: str
    version: str
    title: str
    questions: tuple[Question, ...]
    rules: tuple[Rule, ...]
    outcomes: tuple[Outcome, ...]
    rules_version: str
    purpose: str
    description: str = ""
    high_stakes: bool = False
    decision_support_notice: str = (
        "Results are decision support only and require human review before "
        "any consequential action."
    )
    governance_review: GovernanceReview | None = None

    def to_dict(self) -> dict[str, Any]:
        document: dict[str, Any] = {
            "schema_version": "1.0",
            "id": self.id,
            "version": self.version,
            "rules_version": self.rules_version,
            "title": self.title,
            "purpose": self.purpose,
            "description": self.description,
            "high_stakes": self.high_stakes,
            "decision_support_notice": self.decision_support_notice,
            "questions": [question.to_dict() for question in self.questions],
            "rules": [rule.to_dict() for rule in self.rules],
            "outcomes": [outcome.to_dict() for outcome in self.outcomes],
        }
        if self.governance_review is not None:
            document["governance_review"] = self.governance_review.to_dict()
        return document


@dataclass(frozen=True)
class EvaluationRun:
    id: str
    questionnaire_id: str
    questionnaire_version: str
    rules_version: str
    started_at: str
    completed_at: str
    answers: tuple[Answer, ...]
    outcomes: tuple[Outcome, ...]
    explanations: tuple[Explanation, ...]
    questionnaire_purpose: str = ""
    high_stakes: bool = False
    governance_review: GovernanceReview | None = None
    raw_answers_retained: bool = False
    issues: tuple[str, ...] = ()
    overrides: tuple[HumanOverride, ...] = ()
    decision_support_notice: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": "1.0",
            "id": self.id,
            "questionnaire_id": self.questionnaire_id,
            "questionnaire_version": self.questionnaire_version,
            "rules_version": self.rules_version,
            "started_at": self.started_at,
            "completed_at": self.completed_at,
            "answers": [answer.to_dict() for answer in self.answers],
            "outcomes": [outcome.to_dict() for outcome in self.outcomes],
            "explanations": [explanation.to_dict() for explanation in self.explanations],
            "questionnaire_purpose": self.questionnaire_purpose,
            "high_stakes": self.high_stakes,
            "governance_review": (
                self.governance_review.to_dict() if self.governance_review is not None else None
            ),
            "raw_answers_retained": self.raw_answers_retained,
            "issues": list(self.issues),
            "overrides": [item.to_dict() for item in self.overrides],
            "decision_support_notice": self.decision_support_notice,
        }


@dataclass(frozen=True)
class Report:
    run_id: str
    generated_at: str
    title: str
    summary: str
    outcome_count: int
    issue_count: int
    content: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": "1.0",
            "run_id": self.run_id,
            "generated_at": self.generated_at,
            "title": self.title,
            "summary": self.summary,
            "outcome_count": self.outcome_count,
            "issue_count": self.issue_count,
            "content": self.content,
        }


def utc_now() -> str:
    return datetime.now(UTC).isoformat()
