from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class NodeKind(StrEnum):
    HUMAN = "human"
    DOMAIN = "domain"
    PROJECT = "project"
    CATEGORY = "category"


class WorkspaceAnswer(StrEnum):
    TRUE = "true"
    FALSE = "false"
    UNANSWERED = "unanswered"


class AttributeClass(StrEnum):
    PERSONAL_DISPOSITION = "personal_disposition"
    OPERATING_CAPACITY = "operating_capacity"
    PROJECT_HEALTH = "project_health"
    PORTFOLIO_FIT = "portfolio_fit"
    RELATIONSHIP_FIT = "relationship_fit"
    LEGACY_MIXED = "legacy_mixed"


class SubjectScope(StrEnum):
    PERSON = "person"
    PROJECT = "project"
    PORTFOLIO = "portfolio"
    RELATIONSHIP = "relationship"
    LEGACY = "legacy"


class TemporalClass(StrEnum):
    PERSISTENT_TENDENCY = "persistent_tendency"
    CURRENT_HABIT = "current_habit"
    CURRENT_STATE = "current_state"
    MILESTONE = "milestone"
    PERIODIC_REVIEW = "periodic_review"
    EVENT_OBSERVATION = "event_observation"
    LEGACY_UNSPECIFIED = "legacy_unspecified"


class ContributionRole(StrEnum):
    PRIMARY = "primary"
    SECONDARY = "secondary"
    LEGACY_UNSPECIFIED = "legacy_unspecified"


class ResponseEventKind(StrEnum):
    CHANGED = "changed"
    REAFFIRMED = "reaffirmed"
    CLEARED = "cleared"


class ResponseOrigin(StrEnum):
    BROWSER = "browser"
    CLI = "cli"
    API = "api"
    LEGACY_UNTRACKED = "legacy_untracked"


class ReviewQuestionStatus(StrEnum):
    UNANSWERED = "unanswered"
    UNTRACKED = "untracked"
    CURRENT = "current"
    DUE = "due"
    UNSCHEDULED = "unscheduled"
    INACTIVE = "inactive"


class ReviewMode(StrEnum):
    DUE = "due"
    UNANSWERED = "unanswered"
    DUE_OR_UNANSWERED = "due_or_unanswered"
    ALL = "all"


class ReviewSessionStatus(StrEnum):
    ACTIVE = "active"
    COMPLETED = "completed"
    ABANDONED = "abandoned"


class InsightKind(StrEnum):
    SIGNAL = "signal"
    CONSTRAINT = "constraint"
    MISSING_EVIDENCE = "missing_evidence"
    TENSION = "tension"
    CONCENTRATION = "concentration"
    REVIEW_DUE = "review_due"
    UNTRACKED_EVIDENCE = "untracked_evidence"
    RECENT_CHANGE = "recent_change"


@dataclass(frozen=True)
class WorkspaceNode:
    id: str
    kind: NodeKind
    title: str
    parent_id: str | None = None
    description: str = ""
    order: int = 0
    archived: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind.value,
            "title": self.title,
            "parent_id": self.parent_id,
            "description": self.description,
            "order": self.order,
            "archived": self.archived,
        }


@dataclass(frozen=True)
class AttributeDefinition:
    id: str
    title: str
    group: str
    description: str = ""
    order: int = 0
    concept_id: str = ""
    attribute_class: AttributeClass = AttributeClass.LEGACY_MIXED
    subject_scope: SubjectScope = SubjectScope.LEGACY
    low_label: str = "lower current signal"
    high_label: str = "higher current signal"
    archived: bool = False

    @property
    def resolved_concept_id(self) -> str:
        return self.concept_id or self.id

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "group": self.group,
            "description": self.description,
            "order": self.order,
            "concept_id": self.resolved_concept_id,
            "attribute_class": self.attribute_class.value,
            "subject_scope": self.subject_scope.value,
            "low_label": self.low_label,
            "high_label": self.high_label,
            "archived": self.archived,
        }


@dataclass(frozen=True)
class AttributeContribution:
    attribute_id: str
    true_points: float
    false_points: float
    role: ContributionRole = ContributionRole.LEGACY_UNSPECIFIED
    rationale: str = ""
    true_explanation: str = ""
    false_explanation: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "attribute_id": self.attribute_id,
            "true_points": self.true_points,
            "false_points": self.false_points,
            "role": self.role.value,
            "rationale": self.rationale,
            "true_explanation": self.true_explanation,
            "false_explanation": self.false_explanation,
        }


@dataclass(frozen=True)
class WorkspaceQuestion:
    id: str
    node_id: str
    text: str
    contributions: tuple[AttributeContribution, ...]
    description: str = ""
    order: int = 0
    active: bool = True
    tags: tuple[str, ...] = ()
    subject_scope: SubjectScope = SubjectScope.LEGACY
    temporal_class: TemporalClass = TemporalClass.LEGACY_UNSPECIFIED
    review_cadence_days: int | None = None
    true_answer_text: str = ""
    false_answer_text: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "node_id": self.node_id,
            "text": self.text,
            "description": self.description,
            "order": self.order,
            "active": self.active,
            "tags": list(self.tags),
            "subject_scope": self.subject_scope.value,
            "temporal_class": self.temporal_class.value,
            "review_cadence_days": self.review_cadence_days,
            "true_answer_text": self.true_answer_text,
            "false_answer_text": self.false_answer_text,
            "contributions": [item.to_dict() for item in self.contributions],
        }


@dataclass(frozen=True)
class DefinitionFingerprint:
    """A definition-only checksum retained with a local pack installation."""

    kind: str
    id: str
    content_sha256: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "id": self.id,
            "content_sha256": self.content_sha256,
        }


@dataclass(frozen=True)
class InstalledPackRecord:
    """Local provenance for definitions introduced by one assessment-pack install.

    This intentionally contains hashes and definition identifiers only. Answers,
    response events, review sessions, snapshots, scorecards, and paths belong to
    their own local artifacts and are never captured here.
    """

    installation_id: str
    pack_id: str
    pack_version: str
    content_sha256: str
    installed_at: str
    component_ids: tuple[str, ...]
    root_node_ids: tuple[str, ...]
    source_kind: str
    source_package_version: str
    definition_sha256: str
    component_definition_hashes: tuple[tuple[str, str], ...] = ()
    definition_fingerprints: tuple[DefinitionFingerprint, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "installation_id": self.installation_id,
            "pack_id": self.pack_id,
            "pack_version": self.pack_version,
            "content_sha256": self.content_sha256,
            "installed_at": self.installed_at,
            "component_ids": list(self.component_ids),
            "root_node_ids": list(self.root_node_ids),
            "source_kind": self.source_kind,
            "source_package_version": self.source_package_version,
            "definition_sha256": self.definition_sha256,
            "component_definition_hashes": {
                component_id: content_sha256
                for component_id, content_sha256 in self.component_definition_hashes
            },
            "definition_fingerprints": [item.to_dict() for item in self.definition_fingerprints],
        }


@dataclass(frozen=True)
class MeaningWorkspace:
    id: str
    title: str
    human_id: str
    nodes: tuple[WorkspaceNode, ...]
    attributes: tuple[AttributeDefinition, ...]
    questions: tuple[WorkspaceQuestion, ...]
    created_at: str
    updated_at: str
    revision: int = 1
    description: str = ""
    installed_packs: tuple[InstalledPackRecord, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": "1.0",
            "id": self.id,
            "title": self.title,
            "description": self.description,
            "human_id": self.human_id,
            "revision": self.revision,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "nodes": [item.to_dict() for item in self.nodes],
            "attributes": [item.to_dict() for item in self.attributes],
            "questions": [item.to_dict() for item in self.questions],
            "installed_packs": [
                item.to_dict()
                for item in sorted(
                    self.installed_packs,
                    key=lambda item: (item.installation_id, item.pack_id),
                )
            ],
        }


@dataclass(frozen=True)
class ResponseEvent:
    id: str
    question_id: str
    previous_value: WorkspaceAnswer
    value: WorkspaceAnswer
    kind: ResponseEventKind
    reviewed_at: str
    response_revision: int
    origin: ResponseOrigin
    session_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "question_id": self.question_id,
            "previous_value": self.previous_value.value,
            "value": self.value.value,
            "kind": self.kind.value,
            "reviewed_at": self.reviewed_at,
            "response_revision": self.response_revision,
            "origin": self.origin.value,
            "session_id": self.session_id,
        }


@dataclass(frozen=True)
class ReviewSession:
    id: str
    node_id: str
    node_path: tuple[str, ...]
    mode: ReviewMode
    question_ids: tuple[str, ...]
    started_at: str
    start_response_revision: int
    status: ReviewSessionStatus = ReviewSessionStatus.ACTIVE
    completed_at: str | None = None
    end_response_revision: int | None = None
    reviewed_question_ids: tuple[str, ...] = ()
    changed_count: int = 0
    reaffirmed_count: int = 0
    cleared_count: int = 0
    unanswered_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "node_id": self.node_id,
            "node_path": list(self.node_path),
            "mode": self.mode.value,
            "question_ids": list(self.question_ids),
            "started_at": self.started_at,
            "start_response_revision": self.start_response_revision,
            "status": self.status.value,
            "completed_at": self.completed_at,
            "end_response_revision": self.end_response_revision,
            "reviewed_question_ids": list(self.reviewed_question_ids),
            "changed_count": self.changed_count,
            "reaffirmed_count": self.reaffirmed_count,
            "cleared_count": self.cleared_count,
            "unanswered_count": self.unanswered_count,
        }


@dataclass(frozen=True)
class WorkspaceResponses:
    workspace_id: str
    workspace_revision: int
    revision: int
    updated_at: str
    values: dict[str, WorkspaceAnswer] = field(default_factory=dict)
    events: tuple[ResponseEvent, ...] = ()
    review_sessions: tuple[ReviewSession, ...] = ()
    event_history_start_revision: int | None = 1

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": "1.0",
            "workspace_id": self.workspace_id,
            "workspace_revision": self.workspace_revision,
            "revision": self.revision,
            "updated_at": self.updated_at,
            "values": {key: value.value for key, value in sorted(self.values.items())},
            "events": [item.to_dict() for item in self.events],
            "review_sessions": [item.to_dict() for item in self.review_sessions],
            "event_history_start_revision": self.event_history_start_revision,
        }


@dataclass(frozen=True)
class QuestionReviewState:
    question_id: str
    question_text: str
    node_id: str
    node_title: str
    node_path: tuple[str, ...]
    active: bool
    answer: WorkspaceAnswer
    status: ReviewQuestionStatus
    subject_scope: SubjectScope
    temporal_class: TemporalClass
    review_cadence_days: int | None
    latest_event_id: str | None = None
    latest_event_kind: ResponseEventKind | None = None
    last_reviewed_at: str | None = None
    due_at: str | None = None
    days_until_due: int | None = None
    days_overdue: int | None = None
    session_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "question_id": self.question_id,
            "question_text": self.question_text,
            "node_id": self.node_id,
            "node_title": self.node_title,
            "node_path": list(self.node_path),
            "active": self.active,
            "answer": self.answer.value,
            "status": self.status.value,
            "subject_scope": self.subject_scope.value,
            "temporal_class": self.temporal_class.value,
            "review_cadence_days": self.review_cadence_days,
            "latest_event_id": self.latest_event_id,
            "latest_event_kind": self.latest_event_kind.value if self.latest_event_kind else None,
            "last_reviewed_at": self.last_reviewed_at,
            "due_at": self.due_at,
            "days_until_due": self.days_until_due,
            "days_overdue": self.days_overdue,
            "session_id": self.session_id,
        }


@dataclass(frozen=True)
class ReviewSummary:
    current_count: int = 0
    due_count: int = 0
    unanswered_count: int = 0
    untracked_count: int = 0
    unscheduled_count: int = 0
    inactive_count: int = 0
    earliest_due_at: str | None = None
    most_overdue_days: int | None = None

    @property
    def tracked_scheduled_count(self) -> int:
        return self.current_count + self.due_count

    @property
    def freshness(self) -> float | None:
        total = self.tracked_scheduled_count
        if not total:
            return None
        return round(self.current_count / total * 100, 2)

    def to_dict(self) -> dict[str, Any]:
        return {
            "current_count": self.current_count,
            "due_count": self.due_count,
            "unanswered_count": self.unanswered_count,
            "untracked_count": self.untracked_count,
            "unscheduled_count": self.unscheduled_count,
            "inactive_count": self.inactive_count,
            "tracked_scheduled_count": self.tracked_scheduled_count,
            "freshness": self.freshness,
            "earliest_due_at": self.earliest_due_at,
            "most_overdue_days": self.most_overdue_days,
        }


@dataclass(frozen=True)
class ScoreEvidence:
    question_id: str
    question_text: str
    node_id: str
    node_title: str
    answer: WorkspaceAnswer
    contribution: float
    minimum: float
    maximum: float
    role: ContributionRole = ContributionRole.LEGACY_UNSPECIFIED
    rationale: str = ""
    answer_explanation: str = ""
    subject_scope: SubjectScope = SubjectScope.LEGACY
    temporal_class: TemporalClass = TemporalClass.LEGACY_UNSPECIFIED
    review_status: ReviewQuestionStatus = ReviewQuestionStatus.UNTRACKED
    latest_event_id: str | None = None
    latest_event_kind: ResponseEventKind | None = None
    last_reviewed_at: str | None = None
    due_at: str | None = None
    session_id: str | None = None
    question_description: str = ""
    true_points: float = 0.0
    false_points: float = 0.0
    true_answer_text: str = ""
    false_answer_text: str = ""
    true_explanation: str = ""
    false_explanation: str = ""
    review_cadence_days: int | None = None

    @property
    def impact(self) -> float:
        if self.answer is WorkspaceAnswer.UNANSWERED:
            return 0.0
        return round(self.contribution - ((self.minimum + self.maximum) / 2), 4)

    def to_dict(self) -> dict[str, Any]:
        return {
            "question_id": self.question_id,
            "question_text": self.question_text,
            "question_description": self.question_description,
            "node_id": self.node_id,
            "node_title": self.node_title,
            "answer": self.answer.value,
            "contribution": self.contribution,
            "minimum": self.minimum,
            "maximum": self.maximum,
            "impact": self.impact,
            "role": self.role.value,
            "rationale": self.rationale,
            "true_points": self.true_points,
            "false_points": self.false_points,
            "true_answer_text": self.true_answer_text,
            "false_answer_text": self.false_answer_text,
            "true_explanation": self.true_explanation,
            "false_explanation": self.false_explanation,
            "review_cadence_days": self.review_cadence_days,
            "answer_explanation": self.answer_explanation,
            "subject_scope": self.subject_scope.value,
            "temporal_class": self.temporal_class.value,
            "review_status": self.review_status.value,
            "latest_event_id": self.latest_event_id,
            "latest_event_kind": self.latest_event_kind.value if self.latest_event_kind else None,
            "last_reviewed_at": self.last_reviewed_at,
            "due_at": self.due_at,
            "session_id": self.session_id,
        }


@dataclass(frozen=True)
class SourceBreakdown:
    node_id: str
    node_title: str
    raw_score: float
    answered_minimum: float
    answered_maximum: float
    normalized_score: float | None
    completeness: float
    answered_count: int
    question_count: int
    evidence_count: int
    review_summary: ReviewSummary = field(default_factory=ReviewSummary)

    def to_dict(self) -> dict[str, Any]:
        return {
            "node_id": self.node_id,
            "node_title": self.node_title,
            "raw_score": self.raw_score,
            "answered_minimum": self.answered_minimum,
            "answered_maximum": self.answered_maximum,
            "normalized_score": self.normalized_score,
            "completeness": self.completeness,
            "answered_count": self.answered_count,
            "question_count": self.question_count,
            "evidence_count": self.evidence_count,
            "review_summary": self.review_summary.to_dict(),
        }


@dataclass(frozen=True)
class AttributeScore:
    attribute_id: str
    title: str
    group: str
    raw_score: float
    answered_minimum: float
    answered_maximum: float
    normalized_score: float | None
    centered_score: float | None
    completeness: float
    answered_count: int
    question_count: int
    evidence: tuple[ScoreEvidence, ...]
    concept_id: str = ""
    attribute_class: AttributeClass = AttributeClass.LEGACY_MIXED
    subject_scope: SubjectScope = SubjectScope.LEGACY
    low_label: str = "lower current signal"
    high_label: str = "higher current signal"
    interpretation: str = ""
    source_breakdown: tuple[SourceBreakdown, ...] = ()
    supporting_evidence: tuple[ScoreEvidence, ...] = ()
    limiting_evidence: tuple[ScoreEvidence, ...] = ()
    unanswered_evidence: tuple[ScoreEvidence, ...] = ()
    primary_evidence_count: int = 0
    secondary_evidence_count: int = 0
    review_summary: ReviewSummary = field(default_factory=ReviewSummary)
    description: str = ""

    @property
    def resolved_concept_id(self) -> str:
        return self.concept_id or self.attribute_id

    def to_dict(self) -> dict[str, Any]:
        return {
            "attribute_id": self.attribute_id,
            "concept_id": self.resolved_concept_id,
            "title": self.title,
            "group": self.group,
            "description": self.description,
            "attribute_class": self.attribute_class.value,
            "subject_scope": self.subject_scope.value,
            "low_label": self.low_label,
            "high_label": self.high_label,
            "raw_score": self.raw_score,
            "answered_minimum": self.answered_minimum,
            "answered_maximum": self.answered_maximum,
            "normalized_score": self.normalized_score,
            "centered_score": self.centered_score,
            "completeness": self.completeness,
            "answered_count": self.answered_count,
            "question_count": self.question_count,
            "primary_evidence_count": self.primary_evidence_count,
            "secondary_evidence_count": self.secondary_evidence_count,
            "interpretation": self.interpretation,
            "review_summary": self.review_summary.to_dict(),
            "source_breakdown": [item.to_dict() for item in self.source_breakdown],
            "supporting_evidence": [item.to_dict() for item in self.supporting_evidence],
            "limiting_evidence": [item.to_dict() for item in self.limiting_evidence],
            "unanswered_evidence": [item.to_dict() for item in self.unanswered_evidence],
            "evidence": [item.to_dict() for item in self.evidence],
        }


@dataclass(frozen=True)
class ConceptScoreGroup:
    concept_id: str
    title: str
    measure_ids: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "concept_id": self.concept_id,
            "title": self.title,
            "measure_ids": list(self.measure_ids),
        }


@dataclass(frozen=True)
class MeaningInsight:
    kind: InsightKind
    title: str
    summary: str
    attribute_ids: tuple[str, ...] = ()
    evidence_ids: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind.value,
            "title": self.title,
            "summary": self.summary,
            "attribute_ids": list(self.attribute_ids),
            "evidence_ids": list(self.evidence_ids),
        }


@dataclass(frozen=True)
class WorkspaceScorecard:
    workspace_id: str
    workspace_revision: int
    responses_revision: int
    node_id: str
    node_path: tuple[str, ...]
    generated_at: str
    attribute_scores: tuple[AttributeScore, ...]
    answered_question_count: int
    question_count: int
    concept_groups: tuple[ConceptScoreGroup, ...] = ()
    insights: tuple[MeaningInsight, ...] = ()
    review_summary: ReviewSummary = field(default_factory=ReviewSummary)

    @property
    def completeness(self) -> float:
        if not self.question_count:
            return 0.0
        return round(self.answered_question_count / self.question_count * 100, 2)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": "1.0",
            "workspace_id": self.workspace_id,
            "workspace_revision": self.workspace_revision,
            "responses_revision": self.responses_revision,
            "node_id": self.node_id,
            "node_path": list(self.node_path),
            "generated_at": self.generated_at,
            "summary": {
                "question_count": self.question_count,
                "answered_question_count": self.answered_question_count,
                "completeness": self.completeness,
                "review": self.review_summary.to_dict(),
            },
            "concept_groups": [item.to_dict() for item in self.concept_groups],
            "insights": [item.to_dict() for item in self.insights],
            "attributes": [item.to_dict() for item in self.attribute_scores],
            "graph_series": [
                {
                    "id": item.attribute_id,
                    "concept_id": item.resolved_concept_id,
                    "label": item.title,
                    "group": item.group,
                    "attribute_class": item.attribute_class.value,
                    "subject_scope": item.subject_scope.value,
                    "score": item.normalized_score,
                    "centered": item.centered_score,
                    "completeness": item.completeness,
                    "freshness": item.review_summary.freshness,
                    "due_count": item.review_summary.due_count,
                    "untracked_count": item.review_summary.untracked_count,
                }
                for item in self.attribute_scores
            ],
            "notice": (
                "Scores are transparent self-reported decision support. Review freshness "
                "describes how recently scheduled evidence was revisited; it does not establish "
                "truth. Scores describe explicitly scoped measures, not diagnoses, objective "
                "personality facts, certifications, or authorizations for consequential action."
            ),
        }
