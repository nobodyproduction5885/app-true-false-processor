from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Any, Final

from .workspace_models import (
    AttributeClass,
    ContributionRole,
    MeaningWorkspace,
    ResponseEvent,
    ReviewSessionStatus,
    SubjectScope,
    TemporalClass,
    WorkspaceAnswer,
    WorkspaceResponses,
)
from .workspace_packs import installed_definition_report
from .workspace_review import latest_events_by_question, parse_timestamp
from .workspace_scoring import descendant_node_ids
from .workspace_validation import parse_workspace, parse_workspace_responses

WORKSPACE_AUDIT_VERSION: Final = "2.0"
WORKSPACE_RESPONSE_AUDIT_VERSION: Final = "1.0"
_QUESTION_WORDS: Final = re.compile(r"[a-z0-9]+")


@dataclass(frozen=True)
class WorkspaceAuditFinding:
    code: str
    subject_type: str
    subject_id: str
    message: str
    related_ids: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "level": "warning",
            "subject_type": self.subject_type,
            "subject_id": self.subject_id,
            "related_ids": list(self.related_ids),
            "message": self.message,
        }


@dataclass(frozen=True)
class WorkspaceAuditReport:
    workspace_id: str
    workspace_revision: int
    findings: tuple[WorkspaceAuditFinding, ...]

    @property
    def status(self) -> str:
        return "warnings" if self.findings else "clean"

    def to_dict(self) -> dict[str, Any]:
        return {
            "workspace_audit_version": WORKSPACE_AUDIT_VERSION,
            "status": self.status,
            "workspace_id": self.workspace_id,
            "workspace_revision": self.workspace_revision,
            "warning_count": len(self.findings),
            "findings": [item.to_dict() for item in self.findings],
        }


@dataclass(frozen=True)
class WorkspaceResponseAuditReport:
    workspace_id: str
    workspace_revision: int
    responses_revision: int
    node_id: str
    findings: tuple[WorkspaceAuditFinding, ...]

    @property
    def status(self) -> str:
        return "warnings" if self.findings else "clean"

    def to_dict(self) -> dict[str, Any]:
        return {
            "workspace_response_audit_version": WORKSPACE_RESPONSE_AUDIT_VERSION,
            "status": self.status,
            "workspace_id": self.workspace_id,
            "workspace_revision": self.workspace_revision,
            "responses_revision": self.responses_revision,
            "node_id": self.node_id,
            "warning_count": len(self.findings),
            "findings": [item.to_dict() for item in self.findings],
        }


def _finding_key(item: WorkspaceAuditFinding) -> tuple[str, str, str, tuple[str, ...]]:
    return item.code, item.subject_type, item.subject_id, item.related_ids


def _expected_scope(attribute_class: AttributeClass) -> SubjectScope | None:
    if attribute_class in {
        AttributeClass.PERSONAL_DISPOSITION,
        AttributeClass.OPERATING_CAPACITY,
    }:
        return SubjectScope.PERSON
    if attribute_class is AttributeClass.PROJECT_HEALTH:
        return SubjectScope.PROJECT
    if attribute_class is AttributeClass.PORTFOLIO_FIT:
        return SubjectScope.PORTFOLIO
    if attribute_class is AttributeClass.RELATIONSHIP_FIT:
        return SubjectScope.RELATIONSHIP
    return None


def _prompt_words(value: str) -> str:
    return " ".join(_QUESTION_WORDS.findall(value.casefold()))


def _near_duplicate_prompt(left: str, right: str) -> bool:
    left_words = _prompt_words(left)
    right_words = _prompt_words(right)
    if min(len(left_words.split()), len(right_words.split())) < 4:
        return False
    if left_words == right_words:
        return True
    return SequenceMatcher(None, left_words, right_words, autojunk=False).ratio() >= 0.9


def audit_workspace(workspace: MeaningWorkspace) -> WorkspaceAuditReport:
    workspace = parse_workspace(workspace.to_dict())
    findings: list[WorkspaceAuditFinding] = []
    node_by_id = {node.id: node for node in workspace.nodes}
    attribute_by_id = {attribute.id: attribute for attribute in workspace.attributes}
    contributions_by_attribute: dict[str, list[str]] = defaultdict(list)
    temporal_by_attribute: dict[str, set[TemporalClass]] = defaultdict(set)
    normalized_questions: dict[tuple[str, str], list[str]] = defaultdict(list)

    for attribute in workspace.attributes:
        if attribute.attribute_class is AttributeClass.LEGACY_MIXED:
            findings.append(
                WorkspaceAuditFinding(
                    code="legacy-mixed-attribute",
                    subject_type="attribute",
                    subject_id=attribute.id,
                    message=(
                        "Attribute has no explicit scoped meaning classification. It remains "
                        "readable for compatibility but should not be presented as fully scoped."
                    ),
                )
            )
        if attribute.subject_scope is SubjectScope.LEGACY:
            findings.append(
                WorkspaceAuditFinding(
                    code="legacy-attribute-scope",
                    subject_type="attribute",
                    subject_id=attribute.id,
                    message=(
                        "Attribute has no explicit person, project, portfolio, or relationship "
                        "scope."
                    ),
                )
            )
        expected = _expected_scope(attribute.attribute_class)
        if expected is not None and attribute.subject_scope is not expected:
            findings.append(
                WorkspaceAuditFinding(
                    code="attribute-class-scope-mismatch",
                    subject_type="attribute",
                    subject_id=attribute.id,
                    message=(
                        f"Attribute class {attribute.attribute_class.value} normally requires "
                        f"subject scope {expected.value}, not {attribute.subject_scope.value}."
                    ),
                )
            )

    for question in workspace.questions:
        normalized = " ".join(question.text.casefold().split())
        normalized_questions[(question.node_id, normalized)].append(question.id)

        if question.subject_scope is SubjectScope.LEGACY:
            findings.append(
                WorkspaceAuditFinding(
                    code="legacy-question-scope",
                    subject_type="question",
                    subject_id=question.id,
                    message="Question does not declare whose or what state it describes.",
                )
            )
        if question.temporal_class is TemporalClass.LEGACY_UNSPECIFIED:
            findings.append(
                WorkspaceAuditFinding(
                    code="legacy-temporal-class",
                    subject_type="question",
                    subject_id=question.id,
                    message=(
                        "Question does not declare whether it measures a tendency, habit, or state."
                    ),
                )
            )
        if (
            question.temporal_class in {TemporalClass.CURRENT_STATE, TemporalClass.PERIODIC_REVIEW}
            and question.review_cadence_days is None
        ):
            findings.append(
                WorkspaceAuditFinding(
                    code="missing-review-cadence",
                    subject_type="question",
                    subject_id=question.id,
                    message=(
                        "Current-state and periodic-review questions should declare an explicit "
                        "review cadence."
                    ),
                )
            )
        if (
            question.temporal_class is TemporalClass.EVENT_OBSERVATION
            and question.review_cadence_days is not None
            and not question.description.strip()
        ):
            findings.append(
                WorkspaceAuditFinding(
                    code="recurring-event-observation-cadence",
                    subject_type="question",
                    subject_id=question.id,
                    message=(
                        "Event-observation evidence has a recurring cadence without an explicit "
                        "description explaining why recurrence is appropriate."
                    ),
                )
            )
        if not question.contributions:
            findings.append(
                WorkspaceAuditFinding(
                    code="question-without-contributions",
                    subject_type="question",
                    subject_id=question.id,
                    message="Question does not contribute to any scoped measure.",
                )
            )

        primary = [
            contribution
            for contribution in question.contributions
            if contribution.role is ContributionRole.PRIMARY
        ]
        if question.contributions and not primary:
            findings.append(
                WorkspaceAuditFinding(
                    code="question-without-primary-contribution",
                    subject_type="question",
                    subject_id=question.id,
                    related_ids=tuple(sorted(c.attribute_id for c in question.contributions)),
                    message="Question has contributions but no explicitly primary construct.",
                )
            )
        if len(primary) > 1:
            findings.append(
                WorkspaceAuditFinding(
                    code="multiple-primary-contributions",
                    subject_type="question",
                    subject_id=question.id,
                    related_ids=tuple(sorted(c.attribute_id for c in primary)),
                    message=(
                        "Question declares more than one primary construct and may be "
                        "double-barreled."
                    ),
                )
            )
        if len(question.contributions) > 2:
            findings.append(
                WorkspaceAuditFinding(
                    code="excessive-cross-loading",
                    subject_type="question",
                    subject_id=question.id,
                    related_ids=tuple(sorted(c.attribute_id for c in question.contributions)),
                    message=(
                        "Question contributes to more than two measures and may dominate the "
                        "profile."
                    ),
                )
            )

        primary_magnitude = max(
            (max(abs(item.true_points), abs(item.false_points)) for item in primary),
            default=0.0,
        )
        total_influence = sum(
            max(abs(item.true_points), abs(item.false_points)) for item in question.contributions
        )
        if total_influence > 5:
            findings.append(
                WorkspaceAuditFinding(
                    code="excessive-total-influence",
                    subject_type="question",
                    subject_id=question.id,
                    message=(
                        f"Question has total maximum influence {total_influence:g}, above the "
                        "recommended limit of 5."
                    ),
                )
            )

        for contribution in question.contributions:
            contributions_by_attribute[contribution.attribute_id].append(question.id)
            temporal_by_attribute[contribution.attribute_id].add(question.temporal_class)
            attribute = attribute_by_id[contribution.attribute_id]
            if question.active and attribute.archived:
                findings.append(
                    WorkspaceAuditFinding(
                        code="live-question-targets-archived-measure",
                        subject_type="question",
                        subject_id=question.id,
                        related_ids=(attribute.id,),
                        message="Live question targets an archived scoped measure.",
                    )
                )
            if contribution.true_points == contribution.false_points:
                findings.append(
                    WorkspaceAuditFinding(
                        code="identical-answer-contributions",
                        subject_type="question",
                        subject_id=question.id,
                        related_ids=(contribution.attribute_id,),
                        message=(
                            "True and False contribute the same points, so this question cannot "
                            "differentiate the measure."
                        ),
                    )
                )
            if contribution.role is ContributionRole.LEGACY_UNSPECIFIED:
                findings.append(
                    WorkspaceAuditFinding(
                        code="legacy-contribution-role",
                        subject_type="question",
                        subject_id=question.id,
                        related_ids=(contribution.attribute_id,),
                        message="Contribution does not declare whether it is primary or secondary.",
                    )
                )
            if not contribution.rationale:
                findings.append(
                    WorkspaceAuditFinding(
                        code="missing-contribution-rationale",
                        subject_type="question",
                        subject_id=question.id,
                        related_ids=(contribution.attribute_id,),
                        message=(
                            "Contribution does not explain why this question measures the target."
                        ),
                    )
                )
            if (
                contribution.role is ContributionRole.SECONDARY
                and primary
                and max(abs(contribution.true_points), abs(contribution.false_points))
                > primary_magnitude
            ):
                findings.append(
                    WorkspaceAuditFinding(
                        code="secondary-dominates-primary",
                        subject_type="question",
                        subject_id=question.id,
                        related_ids=(contribution.attribute_id,),
                        message=(
                            "Secondary contribution has greater magnitude than the primary "
                            "contribution."
                        ),
                    )
                )
            if (
                question.subject_scope is not SubjectScope.LEGACY
                and attribute.subject_scope is not SubjectScope.LEGACY
                and question.subject_scope is not attribute.subject_scope
            ):
                findings.append(
                    WorkspaceAuditFinding(
                        code="question-attribute-scope-mismatch",
                        subject_type="question",
                        subject_id=question.id,
                        related_ids=(contribution.attribute_id,),
                        message=(
                            f"Question describes {question.subject_scope.value} evidence but "
                            "targets "
                            f"a {attribute.subject_scope.value} measure."
                        ),
                    )
                )
            if question.subject_scope is SubjectScope.PROJECT and attribute.attribute_class in {
                AttributeClass.PERSONAL_DISPOSITION,
                AttributeClass.OPERATING_CAPACITY,
            }:
                findings.append(
                    WorkspaceAuditFinding(
                        code="project-evidence-targets-personal-measure",
                        subject_type="question",
                        subject_id=question.id,
                        related_ids=(contribution.attribute_id,),
                        message=(
                            "Project-state evidence must not masquerade as personal capacity "
                            "or disposition."
                        ),
                    )
                )
            if (
                question.subject_scope is SubjectScope.PERSON
                and attribute.attribute_class is AttributeClass.PROJECT_HEALTH
            ):
                findings.append(
                    WorkspaceAuditFinding(
                        code="personal-evidence-targets-project-health",
                        subject_type="question",
                        subject_id=question.id,
                        related_ids=(contribution.attribute_id,),
                        message="Personal evidence must not silently define project-health state.",
                    )
                )

        if question.active and node_by_id[question.node_id].archived:
            findings.append(
                WorkspaceAuditFinding(
                    code="active-question-in-archived-node",
                    subject_type="question",
                    subject_id=question.id,
                    related_ids=(question.node_id,),
                    message="Active question belongs to an archived hierarchy node.",
                )
            )

    for attribute in workspace.attributes:
        if attribute.id not in contributions_by_attribute:
            findings.append(
                WorkspaceAuditFinding(
                    code="unused-attribute",
                    subject_type="attribute",
                    subject_id=attribute.id,
                    message="Scoped measure is not referenced by any question contribution.",
                )
            )
        temporal_classes = temporal_by_attribute.get(attribute.id, set())
        non_legacy_temporal = {
            item for item in temporal_classes if item is not TemporalClass.LEGACY_UNSPECIFIED
        }
        if len(non_legacy_temporal) > 2:
            findings.append(
                WorkspaceAuditFinding(
                    code="excessive-temporal-mixing",
                    subject_type="attribute",
                    subject_id=attribute.id,
                    related_ids=tuple(sorted(item.value for item in non_legacy_temporal)),
                    message=(
                        "Measure combines more than two temporal classes and may lack one clear "
                        "meaning."
                    ),
                )
            )

    for (node_id, _normalized), question_ids in normalized_questions.items():
        if len(question_ids) > 1:
            findings.append(
                WorkspaceAuditFinding(
                    code="duplicate-question-text",
                    subject_type="node",
                    subject_id=node_id,
                    related_ids=tuple(sorted(question_ids)),
                    message="Multiple questions in this node have the same normalized text.",
                )
            )

    questions_by_node: dict[str, list[tuple[str, str, str]]] = defaultdict(list)
    for question in workspace.questions:
        normalized = " ".join(question.text.casefold().split())
        questions_by_node[question.node_id].append((question.id, question.text, normalized))
    for node_id, questions in questions_by_node.items():
        for index, (left_id, left_text, left_normalized) in enumerate(questions):
            for right_id, right_text, right_normalized in questions[index + 1 :]:
                if left_normalized == right_normalized:
                    continue
                if _near_duplicate_prompt(left_text, right_text):
                    findings.append(
                        WorkspaceAuditFinding(
                            code="near-duplicate-question-text",
                            subject_type="node",
                            subject_id=node_id,
                            related_ids=tuple(sorted((left_id, right_id))),
                            message=(
                                "Questions in this node have highly similar prompt text; review "
                                "whether both are intentional."
                            ),
                        )
                    )

    for record in workspace.installed_packs:
        divergence = installed_definition_report(workspace, record)
        if divergence["status"] == "current":
            continue
        changed_ids = tuple(str(item) for item in divergence["changed_definition_ids"])
        findings.append(
            WorkspaceAuditFinding(
                code="installed-pack-divergence",
                subject_type="installed_pack",
                subject_id=record.installation_id,
                related_ids=changed_ids,
                message=(
                    f"Installed pack {record.pack_id} {record.pack_version} has local definition "
                    "changes relative to its recorded installation provenance."
                ),
            )
        )

    for node in workspace.nodes:
        if node.archived or node.id == workspace.human_id:
            continue
        scope = set(descendant_node_ids(workspace, node.id))
        active_questions = [
            question
            for question in workspace.questions
            if question.active
            and question.node_id in scope
            and any(
                contribution.true_points != contribution.false_points
                for contribution in question.contributions
            )
        ]
        if not active_questions:
            findings.append(
                WorkspaceAuditFinding(
                    code="scoreless-node",
                    subject_type="node",
                    subject_id=node.id,
                    message="Node and its descendants contain no active scoreable questions.",
                )
            )

    return WorkspaceAuditReport(
        workspace_id=workspace.id,
        workspace_revision=workspace.revision,
        findings=tuple(sorted(findings, key=_finding_key)),
    )


def audit_workspace_responses(
    workspace: MeaningWorkspace,
    responses: WorkspaceResponses,
    *,
    node_id: str | None = None,
) -> WorkspaceResponseAuditReport:
    """Audit review/history semantics without exposing current answer values."""

    workspace = parse_workspace(workspace.to_dict())
    responses = parse_workspace_responses(responses.to_dict(), workspace)
    selected_node_id = node_id or workspace.human_id
    scope_ids = set(
        descendant_node_ids(
            workspace,
            selected_node_id,
            include_archived=True,
        )
    )
    node_by_id = {node.id: node for node in workspace.nodes}
    question_by_id = {question.id: question for question in workspace.questions}
    latest_by_question = latest_events_by_question(responses)
    findings: list[WorkspaceAuditFinding] = []

    for question_id, answer in sorted(responses.values.items()):
        question = question_by_id[question_id]
        if (
            question.node_id in scope_ids
            and answer is not WorkspaceAnswer.UNANSWERED
            and question_id not in latest_by_question
        ):
            findings.append(
                WorkspaceAuditFinding(
                    code="untracked-current-answer",
                    subject_type="question",
                    subject_id=question_id,
                    message=(
                        "A current answer has no tracking event or review timestamp. Its value is "
                        "intentionally omitted from this audit."
                    ),
                )
            )

    previous_event: ResponseEvent | None = None
    for event in responses.events:
        if previous_event is not None and parse_timestamp(event.reviewed_at) < parse_timestamp(
            previous_event.reviewed_at
        ):
            findings.append(
                WorkspaceAuditFinding(
                    code="response-event-time-order",
                    subject_type="response_event",
                    subject_id=event.id,
                    related_ids=(previous_event.id,),
                    message=(
                        "Event review timestamps move backward while response revisions move "
                        "forward. Revision order remains authoritative."
                    ),
                )
            )
        previous_event = event

    for session in responses.review_sessions:
        session_node = node_by_id.get(session.node_id)
        if session_node is not None and session.node_id not in scope_ids:
            continue
        if session_node is None:
            findings.append(
                WorkspaceAuditFinding(
                    code=(
                        "active-session-missing-node"
                        if session.status is ReviewSessionStatus.ACTIVE
                        else "closed-session-missing-node"
                    ),
                    subject_type="review_session",
                    subject_id=session.id,
                    related_ids=(session.node_id,),
                    message=(
                        "Review session scope no longer resolves in the current workspace. "
                        "Historical session data remains preserved."
                    ),
                )
            )
            continue

        current_session_scope = set(
            descendant_node_ids(
                workspace,
                session.node_id,
                include_archived=False,
            )
        )
        eligible_question_ids = {
            question.id
            for question in workspace.questions
            if question.active
            and question.node_id in current_session_scope
            and not node_by_id[question.node_id].archived
        }
        outside_scope = tuple(sorted(set(session.question_ids) - eligible_question_ids))
        if session.status is ReviewSessionStatus.ACTIVE and outside_scope:
            findings.append(
                WorkspaceAuditFinding(
                    code="active-session-queue-outside-scope",
                    subject_type="review_session",
                    subject_id=session.id,
                    related_ids=outside_scope,
                    message=(
                        "The active session queue contains questions that are not currently "
                        "active, non-archived members of its selected scope."
                    ),
                )
            )
        elif session.status is not ReviewSessionStatus.ACTIVE:
            unresolved = tuple(
                sorted(
                    question_id
                    for question_id in session.question_ids
                    if question_id not in question_by_id
                )
            )
            if unresolved:
                findings.append(
                    WorkspaceAuditFinding(
                        code="closed-session-unresolved-question",
                        subject_type="review_session",
                        subject_id=session.id,
                        related_ids=unresolved,
                        message=(
                            "Closed session references no longer resolve in the current workspace. "
                            "This can be expected after explicit question deletion; retain the "
                            "historical session and event record."
                        ),
                    )
                )
            current_outside_scope = tuple(
                question_id for question_id in outside_scope if question_id in question_by_id
            )
            if current_outside_scope:
                findings.append(
                    WorkspaceAuditFinding(
                        code="closed-session-scope-drift",
                        subject_type="review_session",
                        subject_id=session.id,
                        related_ids=current_outside_scope,
                        message=(
                            "Closed session questions no longer belong to the session's current "
                            "hierarchy scope. The captured historical queue remains unchanged."
                        ),
                    )
                )

    return WorkspaceResponseAuditReport(
        workspace_id=workspace.id,
        workspace_revision=workspace.revision,
        responses_revision=responses.revision,
        node_id=selected_node_id,
        findings=tuple(sorted(findings, key=_finding_key)),
    )
